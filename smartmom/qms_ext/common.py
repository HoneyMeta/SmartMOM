"""质量体系覆盖的公共件：条件组引擎、通知、钩子 / 动作包装、状态 → 可用动作和动作参数（给通用页 /api/meta）。"""
from ..i18n import _tr
import json
from datetime import date, datetime, timedelta

from fastapi import HTTPException

from .. import crud, db
from ..db import clock

# 实体 → (状态字段, {动作: [可用的状态]})：/api/meta 的 lifecycle，通用页按它只显示当前状态能做的动作
STATES: dict = {}
# 实体 → {动作: [参数字段]}：/api/meta 的 action_forms，通用页点动作时弹出这些字段
FORMS: dict = {}


def states(entity, field='status', **acts):
    STATES[entity] = (field, acts)


def form(entity, action, *fields):
    FORMS.setdefault(entity, {})[action] = list(fields)


def fld(name, label, t='str', **k):
    return {'name': name, 'label': label, 't': t, **k}


def spec_hook(out):
    for e in out:
        st = STATES.get(e['name'])
        if st and not e.get('lifecycle'):
            field, acts = st
            e['lifecycle'] = {'field': field, 'states': {}, 'final': [], 'actions': {a: {'from': fr, 'to': None} for a, fr in acts.items()}}
        if e['name'] in FORMS:
            e['action_forms'] = {**(e.get('action_forms') or {}), **FORMS[e['name']]}


# ───────────────────────── 钩子 / 动作包装（已有实体的行为只追加） ─────────────────────────
ON_SAVE: dict = {}          # 实体 → [fn(c, id, user, op)]：通用接口新增 / 修改之后（crud.SAVE_HOOKS）
ON_ACTION: dict = {}        # (实体, 动作) → [fn(c, 行, body, user, res)]：实体动作之后（crud.ACTION_HOOKS）


def on_save(*entities):
    def deco(fn):
        for e in entities:
            ON_SAVE.setdefault(e, []).append(fn)
        return fn
    return deco


def on_action(entity, *acts):
    def deco(fn):
        for a in acts:
            ON_ACTION.setdefault((entity, a), []).append(fn)
        return fn
    return deco


def _save_dispatch(c, entity, rid, user, op):
    for fn in ON_SAVE.get(entity, ()):
        fn(c, rid, user, op)


def _action_dispatch(c, entity, row, act, body, user, res):
    for fn in ON_ACTION.get((entity, act), ()):
        fn(c, row, body or {}, user, res)


def install_hooks():
    if _save_dispatch not in crud.SAVE_HOOKS:
        crud.SAVE_HOOKS.append(_save_dispatch)
    if _action_dispatch not in crud.ACTION_HOOKS:
        crud.ACTION_HOOKS.append(_action_dispatch)


def saved(c, entity, rid, user=None, op='create'):
    """服务里直接 db.insert / update 的记录：手工触发本模块的保存钩子（和通用接口一致）。"""
    _save_dispatch(c, entity, rid, user, op)


def chain_hook(entity, fn):
    """在已有的 after_save 钩子后面接上 fn（不替换别人的钩子）。"""
    old = crud.HOOKS.get((entity, 'after_save'))

    def both(c, rid, user):
        if old:
            old(c, rid, user)
        fn(c, rid, user)
    both.__qms__ = True
    crud.HOOKS[(entity, 'after_save')] = both


def wrap_action(entity, act, before=None, after=None):
    """包住已有的实体动作：before(c, row, body, user) 返回 dict 时直接作为结果（不执行原动作）；after(c, row, body, user, res) 可改结果。"""
    old = crud.ACTIONS.get((entity, act))
    if not old:
        return

    def fn(c, row, body, user):
        if before:
            r = before(c, row, body, user)
            if r is not None:
                return r
        res = old(c, row, body, user)
        if after:
            res = after(c, row, body, user, res) or res
        return res
    crud.ACTIONS[(entity, act)] = fn


def need(row, *states_, msg=None):
    if row.get('status') not in states_:
        raise HTTPException(409, msg or _tr('当前状态不能做这一步'))


def who(user):
    if not user:
        return _tr('系统')
    return user.get('name') or user.get('username') or _tr('系统')


def today() -> date:
    return clock.now().date()


def as_date(v):
    if v is None or v == '':
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    d = db.parse_dt(v)
    return d.date() if d else None


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + int(months or 0), 12)
    y += d.year
    m += 1
    import calendar
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def jl(v):
    """JSON 字段（可能是字符串）→ Python 对象。"""
    if isinstance(v, str):
        try:
            return json.loads(v) if v.strip() else None
        except ValueError:
            return None
    return v


# ───────────────────────── 条件组 ─────────────────────────
OPS = ('=', '!=', '>', '>=', '<', '<=', 'in', 'not_in', 'contains')
OP_ALIAS = {'==': '=', 'eq': '=', 'ne': '!=', 'gt': '>', 'ge': '>=', 'lt': '<', 'le': '<=', '≥': '>=', '≤': '<='}


def norm_conditions(conds) -> list:
    conds = jl(conds) or []
    if isinstance(conds, dict):
        conds = [{'f': k, 'op': '=', 'v': v} for k, v in conds.items()]
    out = []
    for x in conds if isinstance(conds, list) else []:
        if not isinstance(x, dict) or not (x.get('f') or x.get('field')):
            continue
        op = OP_ALIAS.get(str(x.get('op') or '='), str(x.get('op') or '='))
        if op not in OPS:
            raise ValueError(_tr('条件运算符不认识：{op}', op=x.get('op')))
        out.append({'f': x.get('f') or x.get('field'), 'op': op, 'v': x.get('v', x.get('value'))})
    return out


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def cond_ok(c, attrs: dict) -> bool:
    a = attrs.get(c['f'])
    op, v = c['op'], c['v']
    if op in ('in', 'not_in'):
        vs = v if isinstance(v, list) else [x.strip() for x in str(v or '').split(',') if x.strip()]
        hit = str(a) in [str(x) for x in vs]
        return hit if op == 'in' else not hit
    if op == 'contains':
        return a is not None and str(v) in str(a)
    if op in ('>', '>=', '<', '<='):
        x, y = _num(a), _num(v)
        if x is None or y is None:
            return False
        return {'>': x > y, '>=': x >= y, '<': x < y, '<=': x <= y}[op]
    same = str(a if a is not None else '') == str(v if v is not None else '')
    return same if op == '=' else not same


def match(conds, attrs) -> bool:
    return all(cond_ok(c, attrs) for c in norm_conditions(conds))


def cond_text(conds) -> str:
    return _tr('；').join(f"{c['f']} {c['op']} {c['v'] if not isinstance(c['v'], list) else ','.join(map(str, c['v']))}" for c in norm_conditions(conds)) or _tr('（无条件）')


def best_rule(rules: list, attrs: dict):
    """命中的规则里：强制的优先，再按优先级从高到低、条件多的优先。"""
    hits = [r for r in rules if match(r.get('conditions'), attrs)]
    hits.sort(key=lambda r: (not r.get('mandatory'), -(r.get('priority') or 0), -len(norm_conditions(r.get('conditions'))), r['id']))
    return hits[0] if hits else None, hits


def overlap(a, b) -> bool:
    """两组条件是否可能同时命中（同一字段的等值条件互相矛盾时不重叠）。"""
    ca, cb = norm_conditions(a), norm_conditions(b)
    eq_a = {c['f']: str(c['v']) for c in ca if c['op'] == '='}
    for c in cb:
        if c['op'] == '=' and c['f'] in eq_a and eq_a[c['f']] != str(c['v']):
            return False
        if c['op'] == '!=' and c['f'] in eq_a and eq_a[c['f']] == str(c['v']):
            return False
    eq_b = {c['f']: str(c['v']) for c in cb if c['op'] == '='}
    for c in ca:
        if c['op'] == '!=' and c['f'] in eq_b and eq_b[c['f']] == str(c['v']):
            return False
    return True


def conflicts(rules: list) -> list:
    """同优先级、条件可能同时命中的规则对（结果会取哪条不确定）；以及完全被高优先级规则覆盖的规则。"""
    out = []
    act = [r for r in rules if (r.get('status') or 'active') == 'active']
    for i, a in enumerate(act):
        for b in act[i + 1:]:
            if not overlap(a.get('conditions'), b.get('conditions')):
                continue
            if (a.get('priority') or 0) == (b.get('priority') or 0):
                out.append({'a': a['code'], 'b': b['code'], 'kind': 'same_priority',
                            'msg': _tr('{a} 和 {b} 优先级相同（{p}），条件可能同时命中', a=a['code'], b=b['code'], p=a.get('priority') or 0)})
            else:
                hi, lo = (a, b) if (a.get('priority') or 0) > (b.get('priority') or 0) else (b, a)
                if not norm_conditions(hi.get('conditions')):
                    out.append({'a': hi['code'], 'b': lo['code'], 'kind': 'shadowed',
                                'msg': _tr('{a} 没有条件且优先级更高，{b} 永远不会命中', a=hi['code'], b=lo['code'])})
    return out


# ───────────────────────── 通知 ─────────────────────────
def notify(c, to, title, content='', level='info', link='', channel='inbox', webhook='', source=None):
    """to = "qc,manager,zhangsan"：角色发给角色，其余当账号；不是账号、是某个账号的姓名时发给那个账号（负责人这类字段存的是姓名）。
    返回发出的条数。channel=webhook 时推送到 webhook（失败不影响业务）。"""
    from ..schema import ROLES, TABLES
    from .. import perms
    import sqlalchemy as sa
    roles = set(ROLES) | set(perms.roles())
    ut = TABLES['sys_user']

    def account(t):
        if t in roles or c.execute(sa.select(ut.c.id).where(ut.c.username == t)).first():
            return t
        u = c.execute(sa.select(ut.c.username).where((ut.c.name == t) & ut.c.active.isnot(False)).order_by(ut.c.id)).first()
        return u[0] if u else t
    n = 0
    src = source or _tr('质量体系')
    if channel == 'webhook' and webhook:
        try:
            from ..services import ops
            ops.execute(c, 'notify', {'channel': 'webhook', 'title': title, 'content': content, 'webhook_url': webhook}, 'qms', 'qms')
            n += 1
        except Exception:       # noqa: BLE001 —— Webhook 失败只记站内信
            pass
    for t in [account(x.strip()) for x in str(to or '').replace(chr(0xff0c), ',').split(',') if x.strip()] or ['qc']:
        db.insert(c, 'notice', {'title': title[:190], 'content': content, 'to_role': t if t in roles else None, 'to_user': None if t in roles else t,
                                'channel': 'board' if channel == 'board' else 'inbox', 'level': level, 'link': link or None, 'source': src, 'read': False,
                                'time': clock.now()}, raw=True)
        n += 1
    return n


def days_between(a, b) -> int:
    a, b = as_date(a), as_date(b)
    return (b - a).days if a and b else 0


def period_range(period: str):
    """'2026-10' / '2026Q3' / '2026H2' / '2026' → (开始日, 结束日（不含）)。空 = 最近 30 天。"""
    p = (period or '').strip().upper()
    try:
        if len(p) == 7 and p[4] == '-':
            y, m = int(p[:4]), int(p[5:])
            s = date(y, m, 1)
            return s, add_months(s, 1)
        if len(p) == 6 and p[4] == 'Q':
            y, q = int(p[:4]), int(p[5])
            s = date(y, 3 * (q - 1) + 1, 1)
            return s, add_months(s, 3)
        if len(p) == 6 and p[4] == 'H':
            y, h = int(p[:4]), int(p[5])
            s = date(y, 1 if h == 1 else 7, 1)
            return s, add_months(s, 6)
        if len(p) == 4 and p.isdigit():
            return date(int(p), 1, 1), date(int(p) + 1, 1, 1)
    except ValueError:
        pass
    e = today() + timedelta(days=1)
    return e - timedelta(days=30), e
