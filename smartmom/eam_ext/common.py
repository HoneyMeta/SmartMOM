"""公用：保存 / 删除钩子分发、后台周期任务、通知、编号、状态校验、大模型润色（没配大模型时用规则版）。"""
from ..i18n import _tr
import asyncio
import json
import logging
import re
import time
from datetime import date, datetime, timedelta

from fastapi import HTTPException

from .. import db
from ..db import clock, parse_dt

log = logging.getLogger('mes.eam')
SAVE: dict = {}          # 实体 -> [fn(conn, id, user, 'create'|'update')]
DELETE: dict = {}        # 实体 -> [fn(conn, 已删除的行)]
TICKS: list = []         # [(间隔秒, fn(), 名称)]
_last: dict = {}


def on_save(c, entity, rid, user, op):
    for fn in SAVE.get(entity, ()):
        fn(c, rid, user, op)


def on_delete(c, entity, row):
    """crud.DELETE_HOOKS 在删除之前调用：有汇总要重算的实体先删掉这一行（同一事务）再重算；crud 随后的删除删 0 行。"""
    fns = DELETE.get(entity)
    if not fns:
        return
    db.delete(c, entity, row['id'])
    for fn in fns:
        fn(c, row)


def saved(*entities):
    def deco(fn):
        for e in entities:
            SAVE.setdefault(e, []).append(fn)
        return fn
    return deco


def deleted(*entities):
    def deco(fn):
        for e in entities:
            DELETE.setdefault(e, []).append(fn)
        return fn
    return deco


def tick(seconds, name=None):
    def deco(fn):
        TICKS.append((seconds, fn, name or fn.__name__))
        return fn
    return deco


def run_ticks(force=False, only=None):
    now_s = time.time()
    done = []
    for sec, fn, name in TICKS:
        if only and name not in only:
            continue
        if not force and now_s - _last.get(name, 0) < sec:
            continue
        _last[name] = now_s
        try:
            fn()
            done.append(name)
        except Exception:      # noqa: BLE001
            log.exception('eam tick %s', name)
    return done


async def loop():
    await asyncio.sleep(25)
    while True:
        try:
            await asyncio.to_thread(run_ticks)
        except Exception:      # noqa: BLE001
            log.exception('eam loop')
        await asyncio.sleep(10)


def now():
    return clock.now()


def today():
    return clock.now().date()


def who(user) -> str:
    if not user:
        return _tr('系统')
    return user.get('name') or user.get('username') or _tr('系统')


def to_date(v) -> date | None:
    d = parse_dt(v)
    return d.date() if d else None


def fnum(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def need(cond, msg, code=400):
    if not cond:
        raise HTTPException(code, msg)


def state(row, *allowed, field='status', msg=None):
    """动作前的状态校验（前端也按 lifecycle 隐藏按钮，这里防直接调接口）。"""
    if (row.get(field) or '') not in allowed:
        raise HTTPException(400, msg or _tr('当前状态不能执行这个操作'))


def label(c, entity, rid) -> str:
    if not rid:
        return ''
    from ..crud import label_of
    r = db.get(c, entity, rid)
    return label_of(r) if r else f'#{rid}'


def code_for(c, entity, pattern):
    """按格式取单号（编码规则配置了就按规则）。"""
    if db.CODE_HOOK is not None:
        x = db.CODE_HOOK(c, entity, {})
        if x:
            return x
    return db.next_code(c, entity, pattern)


def notify(c, title, content='', role=None, user=None, level='info', link='', source=''):
    """站内通知（给角色或账号）；外部通道走系统管理的消息通道（配置了“设备运维”通道就推送）。"""
    try:
        from ..sysadmin import channels
        ch = db.get(c, 'msg_channel', code='EAM')
        if ch and ch.get('status') == 'active':
            return channels.send(c, 'EAM', str(title)[:190], content, role=role, user=user, link=link, level=level)
    except Exception:          # noqa: BLE001
        log.exception('eam notify channel')
    return db.insert(c, 'notice', {'title': str(title)[:190], 'content': content, 'to_role': role, 'to_user': user, 'channel': 'inbox', 'level': level,
                                   'link': link, 'source': source or _tr('设备运维'), 'read': False, 'time': now()}, raw=True)


def user_of_employee(c, emp_id):
    return db.get(c, 'sys_user', employee=emp_id) if emp_id else None


def notify_employee(c, emp_id, title, content='', level='info', link='', role='maint'):
    u = user_of_employee(c, emp_id)
    return notify(c, title, content, role=None if u else role, user=u['username'] if u else None, level=level, link=link)


def employee_of(c, key):
    if key in (None, ''):
        return None
    if isinstance(key, int) or (str(key).isdigit() and int(key) < 10_000_000):
        r = db.get(c, 'employee', int(key))
        if r:
            return r
    return db.get(c, 'employee', code=str(key).strip()) or db.get(c, 'employee', name=str(key).strip())


def hhmm(s, default=(8, 0)):
    m = re.match(r'^\s*(\d{1,2})[:：](\d{2})', str(s or ''))
    if not m:
        return default
    return max(0, min(23, int(m.group(1)))), max(0, min(59, int(m.group(2))))


def at_time(d: date, s) -> datetime:
    h, m = hhmm(s)
    return datetime(d.year, d.month, d.day, h, m)


def jload(v, default=None):
    if v is None or v == '':
        return default
    if isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v)
    except (TypeError, ValueError):
        return default


def split_list(s) -> list[str]:
    return [x.strip() for x in re.split(r'[,，、;；\n]+', str(s or '')) if x.strip()]


def llm_on() -> bool:
    try:
        from ..services import ai
        return bool(ai.llm_available())
    except Exception:          # noqa: BLE001
        return False


def llm_json(prompt, system=None):
    """调大模型要一个 JSON（失败 / 没配返回 None，调用方用规则版）。"""
    if not llm_on():
        return None
    try:
        from ..services import ai
        msg, _ = ai.llm_chat(ai.with_lang([{'role': 'system', 'content': system or _tr('你是设备管理（EAM / 预测性维护）专家。只输出 JSON。')},
                                           {'role': 'user', 'content': prompt}]), json_mode=True, timeout=60)
        txt = msg.get('content') or ''
        m = re.search(r'\{.*\}|\[.*\]', txt, re.S)
        return json.loads(m.group(0)) if m else None
    except Exception:          # noqa: BLE001
        log.exception('eam llm')
        return None


def days_between(a, b) -> int | None:
    if not a or not b:
        return None
    a = a.date() if isinstance(a, datetime) else a
    b = b.date() if isinstance(b, datetime) else b
    return (b - a).days


def hours(td: timedelta | None) -> float:
    return round(td.total_seconds() / 3600, 2) if td else 0.0
