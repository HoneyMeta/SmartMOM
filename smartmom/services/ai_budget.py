"""每天的大模型用量和上限（成本控制，见 ai_switch.py 文件头）。

- 用量：每次模型调用在 services/ai.py 的 _send() 里记一次（record：次数 +1、token += usage.total_tokens，按功能分），
  存在 ai_usage 表（一天一行，按墙上时间的日期；多进程用 SQL 自增，不会互相覆盖）。
- 上限：ai_switches.budget = {calls: 每天最多调用次数, tokens: 每天最多 token}（默认 300 次 / 40 万），管理员在"系统 → AI 功能"改。
- 到了上限：check() 抛 BudgetExceeded（消息直接给人看），llm_available() 变成 False（各功能退回规则版），
  设置页明确显示"今日额度已用完"；当天第一次拒绝时给管理员发一条站内信。第二天自动恢复。
"""
from ..i18n import _tr
import threading
import time
from datetime import date, datetime, timedelta

import sqlalchemy as sa

from .. import db

_lock = threading.Lock()
_mem = {'day': None, 'calls': 0, 'tokens': 0, 'refused': 0, 'by': {}, 't': 0.0}


class AiRefused(RuntimeError):
    """这次不调用大模型（原因直接给人看）：code = off（总开关 / 没配置）| background（后台功能没开）| budget（今日额度用完）。"""

    def __init__(self, msg, code='off'):
        super().__init__(msg)
        self.code = code


class BudgetExceeded(AiRefused):
    def __init__(self, msg):
        super().__init__(msg, 'budget')


def today() -> date:
    return datetime.now().date()


def _t():
    from ..schema import ai_usage_t
    return ai_usage_t


def _read(day=None) -> dict:
    """库里这一天的用量（多进程时以库为准）。"""
    day = day or today()
    t = _t()
    try:
        with db.engine.connect() as c:
            r = c.execute(sa.select(t).where(t.c.day == day)).mappings().first()
    except Exception:          # 表还没建（老库没迁移）：按 0 算
        r = None
    return {'day': day, 'calls': int((r or {}).get('calls') or 0), 'tokens': int((r or {}).get('tokens') or 0),
            'refused': int((r or {}).get('refused') or 0), 'by': dict((r or {}).get('by_feature') or {})}


def _cur() -> dict:
    with _lock:
        if _mem['day'] != today() or time.time() - _mem['t'] > 5:
            _mem.update(_read(), t=time.time())
        return {**_mem, 'by': {k: dict(v) for k, v in (_mem.get('by') or {}).items()}}      # 拷贝：调用方拿到的不会跟着变


def _store(day, calls, tokens, refused, feature):
    t = _t()
    with db.engine.begin() as c:
        n = c.execute(t.update().where(t.c.day == day).values(calls=sa.func.coalesce(t.c.calls, 0) + calls, tokens=sa.func.coalesce(t.c.tokens, 0) + tokens,
                                                              refused=sa.func.coalesce(t.c.refused, 0) + refused, updated_at=datetime.now())).rowcount
        if not n:
            c.execute(t.insert().values(day=day, calls=calls, tokens=tokens, refused=refused, by_feature={}, updated_at=datetime.now()))
        if feature and (calls or tokens):
            by = dict(c.execute(sa.select(t.c.by_feature).where(t.c.day == day)).scalar() or {})
            cur = dict(by.get(feature) or {})
            cur['calls'] = int(cur.get('calls') or 0) + calls
            cur['tokens'] = int(cur.get('tokens') or 0) + tokens
            by[feature] = cur
            c.execute(t.update().where(t.c.day == day).values(by_feature=by))


def _bump(calls=0, tokens=0, refused=0, feature=None):
    day = today()
    try:
        _store(day, calls, tokens, refused, feature)          # 写库在锁外面：写入要排队的时候，别人还能问今天用了多少
    except Exception:          # 用量表写不进去不能挡住业务（内存里照常累计）
        pass
    with _lock:
        if _mem['day'] != day:
            _mem.update(day=day, calls=0, tokens=0, refused=0, by={})
        _mem['calls'] += calls
        _mem['tokens'] += tokens
        _mem['refused'] += refused
        if feature and (calls or tokens):
            f = _mem['by'].setdefault(feature, {'calls': 0, 'tokens': 0})
            f['calls'] = int(f.get('calls') or 0) + calls
            f['tokens'] = int(f.get('tokens') or 0) + tokens
        _mem['t'] = time.time()


def limits() -> dict:
    from . import ai_switch
    return ai_switch.budget()


def exceeded_reason(u=None) -> str | None:
    """超了上限 → 给人看的原因；没超 → None。"""
    u = u or _cur()
    lim = limits()
    if u['calls'] >= lim['calls']:
        return _tr('今天的 AI 调用次数已到上限（{n} / {lim} 次），明天自动恢复；管理员可在 系统 → AI 功能 调高每日上限。', n=u['calls'], lim=lim['calls'])
    if u['tokens'] >= lim['tokens']:
        return _tr('今天的 AI 用量已到上限（{n} / {lim} token），明天自动恢复；管理员可在 系统 → AI 功能 调高每日上限。', n=u['tokens'], lim=lim['tokens'])
    return None


def exceeded() -> bool:
    return exceeded_reason() is not None


def check():
    """调用前：超了就拒绝（记一次被拒，当天第一次给管理员发站内信）。"""
    msg = exceeded_reason()
    if msg is None:
        return
    first = _cur()['refused'] == 0
    _bump(refused=1)
    if first:
        _notify_admins(msg)
    raise BudgetExceeded(msg)


def record(feature: str | None, tokens: int):
    _bump(calls=1, tokens=max(0, int(tokens or 0)), feature=feature or 'other')


def _notify_admins(msg):
    try:
        from ..db import clock
        with db.engine.begin() as c:
            db.insert(c, 'notice', {'title': _tr('今日 AI 额度已用完'), 'content': msg, 'to_role': 'admin', 'channel': 'inbox', 'level': 'warn',
                                    'link': '/system/ai', 'source': 'AI', 'read': False, 'time': clock.now()}, raw=True)
    except Exception:
        pass


def usage() -> dict:
    u = _cur()
    lim = limits()
    reason = exceeded_reason(u)
    return {'day': u['day'].isoformat() if u['day'] else today().isoformat(), 'calls': u['calls'], 'tokens': u['tokens'], 'refused': u['refused'],
            'by': u['by'], 'limits': lim, 'exceeded': reason is not None, 'reason': reason or '',
            'calls_pct': round(min(1.0, u['calls'] / lim['calls']), 4) if lim['calls'] else 0,
            'tokens_pct': round(min(1.0, u['tokens'] / lim['tokens']), 4) if lim['tokens'] else 0}


def history(days=14) -> list:
    t = _t()
    since = today() - timedelta(days=days - 1)
    try:
        with db.engine.connect() as c:
            rows = c.execute(sa.select(t).where(t.c.day >= since).order_by(t.c.day.desc())).mappings().all()
    except Exception:
        rows = []
    return [{'day': db.jsonable(r['day']), 'calls': r['calls'] or 0, 'tokens': r['tokens'] or 0, 'refused': r['refused'] or 0, 'by': r['by_feature'] or {}}
            for r in rows]


def reset_cache():
    with _lock:
        _mem.update(day=None, t=0.0)
