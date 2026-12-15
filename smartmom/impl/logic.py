"""声明式动作（ops）：扫码工位的步骤、行为和 NG 处理（procengine.py）用这一套。

    [{"op": "find",   "entity": "work_order", "by": {"code": "$scan"}, "as": "wo", "required": true, "ng": "没有工单 {scan}"},
     {"op": "check",  "left": "$wo.status", "cmp": "in", "right": ["released", "in_progress"], "ng": "工单 {wo.code} 不是已下达 / 生产中"},
     {"op": "create", "entity": "andon", "values": {"atype": "material", "description": "工单 {wo.code} 待料"}, "as": "log"},
     {"op": "update", "target": "wo", "values": {"remark": "已上料"}},
     {"op": "notify", "role": "leader", "title": "上料 NG：{ng_message}", "level": "warn"},
     {"op": "ng",     "message": "…"},  {"op": "behavior", "code": "<行为编码>"},  {"op": "set", "var": "x", "value": "$wo.qty"}]

值：'$变量' / '$变量.字段'（记录的引用字段可写 字段__label 取名称）取变量；文字里 '{变量.字段}' 插值；其它原样。值是一条记录时（如 "$wo"）写进引用字段就是它的 id。
内置变量：scan（刚扫的值）、user（当前用户名）、now、today、ng_message（NG 时的提示）。
NG：check 不通过、find 找不到（required）、ng → 抛 Ng；调用方决定怎么处理（扫码工位：回滚这一步、执行 on_ng、记录、红灯 + 声音）。
不能写 SQL、不能改权限、不能下发设备参数：只有这几种 op；系统、开放平台、配置中心、集成中心的资料（账号、密钥、参数、审批……）不能查也不能写（_entity）。
"""
from ..i18n import _tr
import re
from datetime import date, datetime

from fastapi import HTTPException

from .. import db, schema

REF_RE = re.compile(r'^\$([a-z][a-z0-9_]*)((?:\.[a-z0-9_]+)*)$')
TPL_RE = re.compile(r'\{([a-z][a-z0-9_]*)((?:\.[a-z0-9_]+)*)\}')


class Ng(Exception):
    """判 NG：message 是给操作工看的话（已插值）。"""

    def __init__(self, message, op=None):
        self.message = str(message or _tr('NG'))
        self.op = op
        super().__init__(self.message)


# ───────────────────────── 取值 / 插值 ─────────────────────────
def _get(vars_, name, path):
    v = vars_.get(name)
    for p in [x for x in path.split('.') if x]:
        if isinstance(v, dict):
            v = v.get(p)
        else:
            return None
    return v


def value(v, vars_):
    """'$a.b' → 变量里的值；列表 / 字典逐项；其它原样。"""
    if isinstance(v, str):
        m = REF_RE.match(v.strip())
        if m:
            return _get(vars_, m.group(1), m.group(2))
        if TPL_RE.search(v):
            return render(v, vars_)
        return v
    if isinstance(v, list):
        return [value(x, vars_) for x in v]
    if isinstance(v, dict):
        return {k: value(x, vars_) for k, x in v.items()}
    return v


def _show(v):
    if v is None or v == '':
        return '—'
    if isinstance(v, dict):
        return str(v.get('code') or v.get('name') or v.get('id') or '')
    if isinstance(v, datetime):
        return v.strftime('%Y-%m-%d %H:%M')
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def render(text, vars_) -> str:
    """'{slot.material__label}' 这类占位符换成变量里的值（没有的写 —）。"""
    if not isinstance(text, str):
        return _show(text)
    return TPL_RE.sub(lambda m: _show(_get(vars_, m.group(1), m.group(2))), text)


def _scalar(v):
    """记录 → id；其它原样（写进引用字段、比较时用）。"""
    if isinstance(v, dict) and 'id' in v:
        return v['id']
    return v


def compare(left, cmp, right) -> bool:
    a, b = _scalar(left), _scalar(right)
    if cmp == 'empty':
        return a in (None, '', [])
    if cmp == 'not_empty':
        return a not in (None, '', [])
    if cmp in ('in', 'not_in'):
        vals = b if isinstance(b, (list, tuple, set)) else [b]
        hit = str(a) in {str(_scalar(x)) for x in vals}
        return hit if cmp == 'in' else not hit
    if cmp == 'contains':
        return a is not None and b is not None and str(b) in str(a)
    if cmp == 'startswith':
        return a is not None and b is not None and str(a).startswith(str(b))
    if cmp in ('=', '!='):
        same = (a == b) or (a is not None and b is not None and str(a).strip() == str(b).strip())
        if not same and a is not None and b is not None:
            try:
                same = float(a) == float(b)
            except (TypeError, ValueError):
                pass
        return same if cmp == '=' else not same
    try:
        x, y = float(a), float(b)
    except (TypeError, ValueError):
        x, y = str(a or ''), str(b or '')
    return {'>': x > y, '>=': x >= y, '<': x < y, '<=': x <= y}[cmp]


# ───────────────────────── 记录 ─────────────────────────
def labeled(c, entity, row) -> dict:
    """记录 + 引用字段的名称（字段__label）+ __entity。"""
    if not row:
        return row
    r = {k: v for k, v in dict(row).items()}
    try:
        from ..crud import attach_labels
        attach_labels(c, entity, [r])
    except Exception:          # noqa: BLE001  名称只是给人看的
        pass
    r['__entity'] = entity
    return r


CLOSED = ('系统', '开放平台', '配置中心', '集成中心')       # 账号、密钥、参数、审批、连接：扫码动作不能查也不能写


def _entity(name):
    """动作里写的实体：要有这个实体，而且不是系统一类的资料——能改过程步骤的人不一定能管账号和权限。"""
    e = schema.BY_NAME.get(name)
    if e is None:
        raise HTTPException(400, _tr('没有实体 {e}', e=name))
    if e.module in {_tr(m) for m in CLOSED} | set(CLOSED):
        raise HTTPException(400, _tr('扫码动作不能用系统资料：{e}', e=e.label))
    return name


def _find(c, entity, by, order=None):
    import sqlalchemy as sa
    t = schema.TABLES[entity]
    q = sa.select(t)
    for k, v in by.items():
        v = _scalar(v)
        if k not in t.c:
            from . import cf
            if k in {d['key'] for d in cf.fields(entity)}:
                continue                                      # 自定义字段在 ext 里，查出来再筛
            raise HTTPException(400, _tr('{e} 没有字段 {f}', e=entity, f=k))
        if isinstance(v, (list, tuple)):
            q = q.where(t.c[k].in_([_scalar(x) for x in v]))
        elif v is None:
            q = q.where(t.c[k].is_(None))
        else:
            q = q.where(t.c[k] == _coerce(t.c[k], v))
    q = q.order_by(t.c.id.desc() if (order or '-id') == '-id' else t.c.id)
    for r in c.execute(q.limit(50)).mappings():
        r = dict(r)
        cfs = {k: v for k, v in by.items() if k not in t.c}
        if cfs:
            from . import cf
            r.update(cf.read_many(c, entity, [r['id']]).get(r['id']) or {})
            if any(not compare(r.get(k), '=', v) for k, v in cfs.items()):
                continue
        return r
    return None


def _coerce(col, v):
    import sqlalchemy as sa
    try:
        if isinstance(col.type, sa.Integer) and not isinstance(v, bool):
            return int(float(v))
        if isinstance(col.type, sa.Float):
            return float(v)
        if isinstance(col.type, sa.String) and not isinstance(v, str):
            return str(v)
    except (TypeError, ValueError):
        return v
    return v


def _values(entity, vals, vars_) -> dict:
    out = {}
    fs = {f.name: f for f in schema.BY_NAME[entity].fields}
    for k, v in (vals or {}).items():
        x = value(v, vars_)
        f = fs.get(k)
        if isinstance(x, dict) and 'id' in x:
            x = x['id']
        if f is not None and f.t in ('int', 'float') and x not in (None, ''):
            try:
                x = float(x) if f.t == 'float' else int(float(x))
            except (TypeError, ValueError):
                pass
        if f is not None and f.t == 'bool' and isinstance(x, str):
            x = x.strip().lower() in ('1', 'true', 'yes', 'y', 'ok')
        if f is not None and f.t in ('str', 'enum') and x is not None and not isinstance(x, str):
            x = str(x)
        out[k] = x
    return out


# ───────────────────────── 执行 ─────────────────────────
def run(c, ops, vars_, user=None, depth=0) -> list:
    """按顺序执行（调用方的事务）；判 NG 抛 Ng。返回做了什么：[{op, entity, id}]。"""
    done = []
    if depth > 3:
        raise HTTPException(400, _tr('行为嵌套太深'))
    for o in ops or []:
        op = o.get('op')
        if op == 'find':
            ent = _entity(o['entity'])
            r = _find(c, ent, value(o.get('by') or {}, vars_), o.get('order'))
            if r is None and o.get('required', True):
                raise Ng(render(o.get('ng') or _tr('找不到{e}：{v}', e=_tr(schema.BY_NAME[ent].label), v=_show(vars_.get('scan'))), vars_), o)
            vars_[o['as']] = labeled(c, ent, r) if r else None
        elif op == 'check':
            left = value(o.get('left'), vars_)
            right = value(o.get('right'), vars_)
            if not compare(left, o.get('cmp') or '=', right):
                raise Ng(render(o.get('ng') or _tr('校验不通过'), vars_), o)
        elif op == 'create':
            ent = _entity(o['entity'])
            vals = _values(ent, o.get('values'), vars_)
            rid = db.insert(c, ent, vals)
            done.append({'op': 'create', 'entity': ent, 'id': rid})
            if o.get('as'):
                vars_[o['as']] = labeled(c, ent, db.get(c, ent, rid))
        elif op == 'update':
            rec = vars_.get(o['target'])
            if not isinstance(rec, dict) or not rec.get('id') or not rec.get('__entity'):
                raise Ng(render(o.get('ng') or _tr('没有要修改的记录：{t}', t=o['target']), vars_), o)
            ent = _entity(rec['__entity'])
            vals = _values(ent, o.get('values'), vars_)
            db.update(c, ent, rec['id'], vals)
            vars_[o['target']] = labeled(c, ent, db.get(c, ent, rec['id']))
            done.append({'op': 'update', 'entity': ent, 'id': rec['id']})
        elif op == 'notify':
            db.insert(c, 'notice', {'title': render(o.get('title') or '', vars_)[:190], 'content': render(o.get('content') or '', vars_)[:1000],
                                    'to_role': o.get('role') or None, 'to_user': o.get('to_user') or None, 'channel': 'inbox', 'level': o.get('level') or 'info',
                                    'link': render(o.get('link') or '', vars_)[:300] or None, 'source': _tr('声明式动作'), 'read': False, 'time': db.clock.now()}, raw=True)
            done.append({'op': 'notify', 'role': o.get('role')})
        elif op == 'ng':
            raise Ng(render(o.get('message') or o.get('ng') or _tr('NG'), vars_), o)
        elif op == 'behavior':
            b = db.get(c, 'ps_behavior', code=o['code'])
            if not b:
                raise HTTPException(400, _tr('没有行为 {code}', code=o['code']))
            done += run(c, b.get('ops') or [], vars_, user, depth + 1)
        elif op == 'set':
            vars_[o['var']] = value(o.get('value'), vars_)
    return done


def base_vars(user=None, **kw) -> dict:
    now = db.clock.now()
    return {'user': (user or {}).get('username') if isinstance(user, dict) else user, 'now': now, 'today': now.date(), **kw}
