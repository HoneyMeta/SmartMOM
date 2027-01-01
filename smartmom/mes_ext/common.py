"""公用：保存钩子分发、后台周期任务、通知 / 安灯、员工与班次、AI 文案（规则版 + 大模型润色）。"""
from ..i18n import _tr
import asyncio
import contextvars
import json
import logging
import threading
import time
from datetime import date, datetime, timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..db import clock, parse_dt
from ..schema import TABLES

log = logging.getLogger('mes.ext')
FW_COMMA = '，'         # 全角逗号（用户输入的分隔符）
SAVE: dict = {}          # 实体 -> [fn(conn, id, user, 'create'|'update')]
TICKS: list = []         # [(间隔秒, fn(), 名称)]：后台周期任务（每个在自己的事务里跑）
_last: dict = {}


DELETE: dict = {}        # 实体 -> [fn(conn, 当前行)]：通用接口删除之后（重算父记录的汇总）
_pending_del: list = []


def on_save(c, entity, rid, user, op):
    for fn in SAVE.get(entity, ()):
        fn(c, rid, user, op)


def on_delete(c, entity, row):
    """crud.DELETE_HOOKS 在删除之前调用：先删掉这一行（同一事务），再跑汇总；crud 随后的 db.delete 删 0 行，不影响。"""
    fns = DELETE.get(entity)
    if not fns:
        return
    db.delete(c, entity, row['id'])
    for fn in fns:
        fn(c, row)


def deleted(*entities):
    def deco(fn):
        for e in entities:
            DELETE.setdefault(e, []).append(fn)
        return fn
    return deco


def saved(*entities):
    """装饰器：通用接口新增 / 修改这些实体之后调用 fn(conn, id, user, op)。"""
    def deco(fn):
        for e in entities:
            SAVE.setdefault(e, []).append(fn)
        return fn
    return deco


def tick(seconds, name=None):
    def deco(fn):
        TICKS.append((seconds, fn, name or fn.__name__))
        return fn
    return deco


def run_ticks(force=False):
    """跑一遍到期的周期任务（测试里 force=True 全跑）。"""
    now = time.time()
    done = []
    for sec, fn, name in TICKS:
        if not force and now - _last.get(name, 0) < sec:
            continue
        _last[name] = now
        try:
            fn()
            done.append(name)
        except Exception:      # noqa: BLE001
            log.exception('mes tick %s', name)
    return done


async def loop():
    await asyncio.sleep(20)
    while True:
        try:
            await asyncio.to_thread(run_ticks)
        except Exception:      # noqa: BLE001
            log.exception('mes loop')
        await asyncio.sleep(15)


# ───────────────────────── 小工具 ─────────────────────────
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


def label(c, entity, rid) -> str:
    if not rid:
        return ''
    from ..crud import label_of
    r = db.get(c, entity, rid)
    return label_of(r) if r else f'#{rid}'


def employee_of(c, key) -> dict | None:
    """员工：id、工号或姓名。"""
    if key in (None, ''):
        return None
    if isinstance(key, int) or (str(key).isdigit() and int(key) < 100000):
        r = db.get(c, 'employee', int(key))
        if r:
            return r
    return db.get(c, 'employee', code=str(key).strip()) or db.get(c, 'employee', name=str(key).strip())


def user_of_employee(c, emp_id) -> dict | None:
    return db.get(c, 'sys_user', employee=emp_id) if emp_id else None


def notify(c, title, content='', role=None, user=None, level='info', link='', source=''):
    """站内通知（给角色或账号）。"""
    return db.insert(c, 'notice', {'title': str(title)[:190], 'content': content, 'to_role': role, 'to_user': user, 'channel': 'inbox', 'level': level,
                                   'link': link, 'source': source or _tr('生产执行'), 'read': False, 'time': now()}, raw=True)


def notify_employee(c, emp_id, title, content='', level='info', link='', source=''):
    u = user_of_employee(c, emp_id)
    return notify(c, title, content, role=None if u else 'leader', user=u['username'] if u else None, level=level, link=link, source=source)


def raise_andon(c, atype, description, equipment=None, station=None, by=None, source='manual'):
    """发起安灯（和工位终端 / 智能体同一张表；路由策略由 andon_route 的后台循环接手）。"""
    rid = db.insert(c, 'andon', {'atype': atype, 'equipment': equipment, 'station': station, 'description': str(description)[:190], 'raised_by': by or _tr('系统'),
                                 'raised_at': now(), 'status': 'open', 'source': source if source in ('manual', 'auto', 'agent') else 'manual'}, raw=True)
    return rid


def shift_window(c, day, shift_id):
    from ..services.shopfloor import _shift_window
    return _shift_window(c, day if isinstance(day, str) else day.isoformat(), shift_id)


def current_shift(c, t=None):
    from ..services.gates import current_shift_id
    sid = current_shift_id(c, t or now())
    return db.get(c, 'shift', sid) if sid else None


def shift_hours(s) -> float:
    if not s:
        return 8.0
    try:
        h1, m1 = map(int, (s['start'] or '0:0').split(':')[:2])
        h2, m2 = map(int, (s['end'] or '0:0').split(':')[:2])
    except ValueError:
        return 8.0
    mins = (h2 * 60 + m2) - (h1 * 60 + m1)
    if mins <= 0:
        mins += 24 * 60
    return round(max(0, mins - (s.get('break_min') or 0)) / 60, 2)


def station_equipment(c, codes) -> list[dict]:
    """工位编码（逗号分隔，或设备编码）→ 设备行。"""
    out = []
    for code in [x.strip() for x in str(codes or '').split(',') if x.strip()]:
        w = db.get(c, 'workstation', code=code) or db.get(c, 'workstation', code='WS-' + code)
        eq = db.get(c, 'equipment', w['equipment']) if w and w['equipment'] else db.get(c, 'equipment', code=code)
        if eq and eq['id'] not in {e['id'] for e in out}:
            out.append(eq)
    return out


def setting_json(c, key, default):
    v = db.setting(c, key)
    if not v:
        return default
    try:
        d = json.loads(v)
        return {**default, **d} if isinstance(default, dict) and isinstance(d, dict) else d
    except ValueError:
        return default


def emit(c, event, doc_type, doc_code, payload, key=None):
    """业务事件 → 外部系统（Webhook / 对接器，见 erp/integration.py）。没有接收方时返回 None。"""
    try:
        from ..erp import integration
        integration.EVENTS.setdefault(event, (None, event))
        return integration.emit(c, event, doc_type, doc_code, payload, key=key)
    except Exception:      # noqa: BLE001
        log.exception('emit %s', event)
        return None


def ai_text(prompt_head: str, facts, rule_text: str) -> tuple[str, str]:
    """规则版文字 + 有大模型时润色（不改数字、不编造）。返回 (文字, 'ai'|'rule')。"""
    try:
        from ..services.ai import chat_once, llm_available
        if llm_available():
            txt = chat_once(prompt_head + _tr('\n只根据下面的事实，用简洁的中文写，不要编造，数字照抄。\n事实：') + json.dumps(facts, ensure_ascii=False, default=str)
                            + _tr('\n规则版草稿：') + rule_text)
            if txt and txt.strip():
                return txt.strip(), 'ai'
    except Exception:      # noqa: BLE001
        log.exception('ai_text')
    return rule_text, 'rule'


def polish_later(c, entity, rid, field, head, facts, rule_text):
    """规则版文字已经随事务写进这条记录，提交以后再请大模型改写。不在事务里等模型：SQLite 只有一个写入者，等几秒全厂的保存都跟着等。
    改写期间有人动过这段文字就不覆盖。"""
    from ..services.ai import llm_available
    if not llm_available():
        return
    ctx = contextvars.copy_context()                      # 界面语言、当前用户跟着走

    def run():
        try:
            text, by = ai_text(head, facts, rule_text)
            if by == 'ai':
                t = TABLES[entity]
                with db.engine.begin() as k:
                    k.execute(t.update().where(t.c.id == rid, t.c[field] == rule_text).values({field: text}))
        except Exception:      # noqa: BLE001
            log.exception('polish_later')
    # commit 事件在真正提交之前触发：稍等再开始
    sa.event.listen(c, 'commit', lambda *_a: _timer(1, ctx.run, run), once=True)


def _timer(sec, fn, *args):
    t = threading.Timer(sec, fn, args)
    t.daemon = True
    t.start()


def table_out(columns, rows, **extra):
    """服务端驱动的表格：columns = [(键, 中文名, 选项)]，标签按界面语言翻译。"""
    cols = []
    for col in columns:
        k, lab = col[0], col[1]
        opt = col[2] if len(col) > 2 else {}
        cols.append({'key': k, 'label': _tr(lab), **opt})
    return {'columns': cols, 'rows': [{k: db.jsonable(v) for k, v in r.items()} for r in rows], **extra}


def days_between(a: date, b: date):
    d = a
    while d <= b:
        yield d
        d += timedelta(days=1)


def dt_of(d: date) -> datetime:
    return datetime(d.year, d.month, d.day)
