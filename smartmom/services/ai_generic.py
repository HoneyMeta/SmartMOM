"""通用写操作（右下角 AI 助手的 propose_create / propose_update / propose_action 和批量版）：按 schema 元数据，不为每种数据单写。

每种写都登记成 ops.OPS 里的一个操作，走现有的"起草 → 改动前后对比 → 有权限的人通过 / 驳回"（services/ai_drafts.py）：
  entity_create   新建一条（values：字段 → 值；下拉可填中文、引用可填编号 / 名称）
  entity_update   改一条（id 或编号 + values）
  entity_action   对一条执行实体动作（crud.ACTIONS 里登记的动作）
  entity_batch    批量（items：上面三种混合，最多 50 项；一个事务，任何一项失败整批不执行）
校验（v）：实体存在且不是系统表、字段存在且不是系统维护的、类型 / 下拉 / 引用能转换、必填、唯一、数据范围；
执行（x）：用审批人（context.actor()）的权限再查一遍，走通用接口同样的守卫（crud.GUARDS：审批流程、档案生命周期、只读锁…）、
保存钩子、实体动作（crud.run_action，自带审计）；db.insert / update 自动记审计（来源 = AI）。
状态指纹（s）：改 / 动作针对的记录在起草后被改过 → 审批时要求重新起草。
"""
from ..i18n import _tr
import hashlib
import json
from datetime import date, datetime

import sqlalchemy as sa

from .. import context, crud, db, perms, secretfields
from ..schema import BY_NAME, TABLES
from . import ops
from .ai_tools import GEN_HIDDEN, HIDDEN as TOOL_HIDDEN, ToolError, coerce_value

MAX_BATCH = 50
KINDS = {'create': 'entity_create', 'update': 'entity_update', 'action': 'entity_action'}


def _user():
    return context.actor()


def _entity(name, for_create=False):
    name = str(name or '').strip()
    if name not in BY_NAME or name in GEN_HIDDEN or name in TOOL_HIDDEN:
        raise ops.OpError(_tr('没有这种数据：{ent}（先用 describe_entity 查实体名）', ent=name))
    e = BY_NAME[name]
    if for_create and e.internal:
        raise ops.OpError(_tr('{label}由系统自动记录，不能手工新增', label=e.label))
    return e


def find_row(c, ent, key):
    """数字 = id；文字先按编号 / 序列号 / 账号 / 名称 / 标题找（纯数字的编号也先按编号），找不到再当 id（"#12" 也行）。"""
    t = TABLES[ent]
    if isinstance(key, int) and not isinstance(key, bool):
        return db.get(c, ent, key)
    s = str(key).strip()
    for f in ('code', 'sn', 'username', 'name', 'title'):
        if f in t.c and s:
            r = c.execute(sa.select(t).where(t.c[f] == s).limit(1)).mappings().first()
            if r:
                return dict(r)
    s2 = s[1:] if s.startswith('#') else s
    return db.get(c, ent, int(s2)) if s2.isdigit() else None


def _find_row(c, ent, key):
    if key in (None, ''):
        raise ops.OpError(_tr('请给出要改的{label}（id 或编号）', label=BY_NAME[ent].label))
    r = find_row(c, ent, key)
    if not r:
        raise ops.OpError(_tr('找不到{label}：{key}', label=BY_NAME[ent].label, key=key))
    return r


def _cf_keys(ent):
    try:
        from ..impl import cf
        return {x['key']: x for x in cf.fields(ent)}
    except Exception:
        return {}


def _js(v):
    if isinstance(v, (datetime, date)):
        return db.jsonable(v)
    return v


def clean_values(c, e, vals) -> dict:
    """{字段: 人话的值} → {字段: 存库的值（JSON 可存）}。所有错误一次报出来（给模型改正用）。"""
    if not isinstance(vals, dict) or not vals:
        raise ops.OpError(_tr('values 要是 {字段: 值} 的对象，至少一个字段'))
    by = {f.name: f for f in e.fields}
    cfk = _cf_keys(e.name)
    out, errs = {}, []
    for k, v in vals.items():
        if k in ('id', 'created_at', 'updated_at') or str(k).endswith('__label'):
            continue
        if k in cfk:
            out[k] = v
            continue
        f = by.get(k)
        try:
            if f and secretfields.keep(e.name, k, v):          # 读出来的 ****** 原样带回 = 不改
                continue
        except ValueError as ex:
            errs.append(str(ex))
            continue
        if not f or f.name in crud.HASH_FIELDS:
            errs.append(_tr('{label}没有字段 {name}', label=e.label, name=k))
            continue
        if f.ro:
            errs.append(_tr('「{label}」由系统维护，不能直接改', label=f.label))
            continue
        try:
            out[k] = _js(coerce_value(c, e, f, v))
        except ToolError as ex:
            errs.append(str(ex))
    if errs:
        raise ops.OpError(_tr('；').join(errs))
    return out


def show(c, e, k, v):
    """存库的值 → 给人看的（引用显示编号名称、下拉显示中文、布尔显示是 / 否）。"""
    if v is None or v == '':
        return None
    if k in secretfields.every(e.name):          # 草稿里的改前 / 改后也会发给模型
        return secretfields.shown(k, v, e.name)
    f = next((x for x in e.fields if x.name == k), None)
    if f and f.t == 'ref' and f.ref in TABLES:
        try:
            r = db.get(c, f.ref, int(v))
        except (TypeError, ValueError):
            r = None
        return crud.label_of(r) if r else f'#{v}'
    if f and f.enum:
        return str(f.enum.get(v, v))
    if isinstance(v, bool):
        return _tr('是') if v else _tr('否')
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)[:300]
    return str(_js(v))


def _flabel(e, k):
    f = next((x for x in e.fields if x.name == k), None)
    return f.label if f else (_cf_keys(e.name).get(k) or {}).get('label', k)


def _scope_ok(ent, row):
    u = _user()
    return u is None or perms.in_scope(u, ent, row)


def _fp(row, keys):
    raw = json.dumps({k: _js(row.get(k)) for k in sorted(set(keys) | {'updated_at', 'status'}) if k in row}, ensure_ascii=False, default=str, sort_keys=True)
    return f"{row['id']}:{hashlib.sha1(raw.encode()).hexdigest()[:12]}"


# ───────────────────────── 新建 ─────────────────────────
def v_create(c, p):
    e = _entity(p.get('entity'), for_create=True)
    data = clean_values(c, e, p.get('values'))
    errs = []
    for f in e.fields:
        if f.req and not f.auto and data.get(f.name) in (None, ''):
            errs.append(_tr('请填写{label}', label=f.label))
        if f.unique and data.get(f.name) not in (None, '') and c.execute(sa.select(TABLES[e.name].c.id).where(TABLES[e.name].c[f.name] == data[f.name]).limit(1)).first():
            errs.append(_tr('{label}「{v}」已经存在', label=f.label, v=data[f.name]))
    if errs:
        raise ops.OpError(_tr('；').join(errs))
    if not _scope_ok(e.name, data):
        raise ops.OpError(_tr('不在你的数据范围内（工厂 / 车间 / 产线）'))
    return {'entity': e.name, 'values': data, 'reason': ops._txt(p.get('reason'), 300)}


def x_create(c, p, who, source):
    ent, user = p['entity'], _user()
    if user is not None:
        perms.check(user, perms.entity_perm(ent, 'create'))
    data = dict(p['values'])
    g = crud.guard(ent, 'create', dict(data), user)
    if g is not None:
        return {'entity': ent, 'id': None, 'code': '', 'link': f'/e/{ent}', 'text': str(g.get('msg') or _tr('已提交审批流程'))}
    if ent == 'report':          # 报工记录 = 正式报工（检查报工规则、累加到工序），不是只写一条记录
        from . import gates
        r = gates.submit_report(c, data, user or {'username': str(who), 'name': str(who)})
        return {'entity': ent, 'id': r['id'], 'code': r['code'], 'link': ops._link(ent, r['id']), 'ids': [r['id']], 'how': 'created', 'text': r['msg']}
    try:
        rid = db.insert_safe(c, ent, data)
    except sa.exc.IntegrityError as ex:
        raise ops.OpError(crud.integrity_msg(ent, ex))
    h = crud.HOOKS.get((ent, 'after_save'))
    if h:
        h(c, rid, user)
    for h in crud.SAVE_HOOKS:
        h(c, ent, rid, user, 'create')
    r = db.get(c, ent, rid) or {'id': rid}
    return {'entity': ent, 'id': rid, 'code': r.get('code') or r.get('sn') or '', 'link': ops._link(ent, rid), 'ids': [rid], 'how': 'created',
            'text': _tr('已新建{label} {rec}', label=BY_NAME[ent].label, rec=crud.label_of(r))}


def d_create(c, p):
    e = BY_NAME[p['entity']]
    ch = [{'key': k, 'label': _flabel(e, k), 'before': None, 'after': show(c, e, k, v)} for k, v in p['values'].items() if v not in (None, '')]
    lab = ' '.join(str(p['values'].get(k)) for k in ('code', 'name', 'title') if p['values'].get(k))
    return 'create', {'entity': e.name, 'id': None, 'label': _tr('新建') + e.label + (' ' + lab if lab else ''), 'kind': e.label}, ch


# ───────────────────────── 修改 ─────────────────────────
def v_update(c, p):
    e = _entity(p.get('entity'))
    row = _find_row(c, e.name, p.get('id') or p.get('record') or p.get('code'))
    data = clean_values(c, e, p.get('values'))
    if not _scope_ok(e.name, row) or not _scope_ok(e.name, {**row, **data}):
        raise ops.OpError(_tr('不在你的数据范围内（工厂 / 车间 / 产线）'))
    by = {f.name: f for f in e.fields}
    for k, v in data.items():
        f = by.get(k)
        if f and f.unique and v not in (None, '') and c.execute(sa.select(TABLES[e.name].c.id).where((TABLES[e.name].c[k] == v) & (TABLES[e.name].c.id != row['id'])).limit(1)).first():
            raise ops.OpError(_tr('{label}「{v}」已经存在', label=f.label, v=v))
    return {'entity': e.name, 'id': row['id'], 'record_label': crud.label_of(row), 'values': data, 'reason': ops._txt(p.get('reason'), 300)}


def s_update(c, p):
    r = db.get(c, p.get('entity'), int(p.get('id') or 0)) if p.get('entity') in TABLES and p.get('id') else None
    return _fp(r, list((p.get('values') or {}).keys())) if r else ''


def x_update(c, p, who, source):
    ent, user = p['entity'], _user()
    if user is not None:
        perms.check(user, perms.entity_perm(ent, 'update'))
    cur = db.get(c, ent, int(p['id']))
    if not cur:
        raise ops.OpError(_tr('记录不存在'))
    data = dict(p['values'])
    if not _scope_ok(ent, cur) or not _scope_ok(ent, {**cur, **data}):
        raise ops.OpError(_tr('不在你的数据范围内（工厂 / 车间 / 产线）'))
    g = crud.guard(ent, 'update', dict(data), user, cur)
    if g is not None:
        return {'entity': ent, 'id': cur['id'], 'code': cur.get('code') or '', 'link': ops._link(ent, cur['id']), 'text': str(g.get('msg') or _tr('已提交审批流程'))}
    for h in crud.BEFORE_UPDATE:         # 和通用接口一样：如不合格品改成关闭时回写数量
        h(c, ent, cur, data, user)
    try:
        db.update(c, ent, cur['id'], data)
    except sa.exc.IntegrityError as ex:
        raise ops.OpError(crud.integrity_msg(ent, ex))
    h = crud.HOOKS.get((ent, 'after_save'))
    if h:
        h(c, cur['id'], user)
    for h in crud.SAVE_HOOKS:
        h(c, ent, cur['id'], user, 'update')
    return {'entity': ent, 'id': cur['id'], 'code': cur.get('code') or cur.get('sn') or '', 'link': ops._link(ent, cur['id']), 'ids': [cur['id']], 'how': 'updated',
            'text': _tr('已修改{label} {rec}：{fields}', label=BY_NAME[ent].label, rec=p.get('record_label') or crud.label_of(cur),
                        fields=_tr('、').join(_flabel(BY_NAME[ent], k) for k in data))}


def d_update(c, p):
    e = BY_NAME[p['entity']]
    row = db.get(c, e.name, int(p['id'])) or {}
    ch = [{'key': k, 'label': _flabel(e, k), 'before': show(c, e, k, row.get(k)) or '—', 'after': show(c, e, k, v) or '—'} for k, v in p['values'].items()]
    return 'update', {'entity': e.name, 'id': p['id'], 'label': p.get('record_label') or crud.label_of(row), 'kind': e.label}, ch


# ───────────────────────── 实体动作 ─────────────────────────
def v_action(c, p):
    e = _entity(p.get('entity'))
    act = str(p.get('action') or '').strip()
    if (e.name, act) not in crud.ACTIONS:
        have = [f'{k}={lab}' for k, lab in (e.actions or {}).items() if (e.name, k) in crud.ACTIONS]
        raise ops.OpError(_tr('{label}没有动作 {act}（可用：{have}）', label=e.label, act=act or '—', have=_tr('、').join(have) or '—'))
    row = _find_row(c, e.name, p.get('id') or p.get('record') or p.get('code'))
    if not _scope_ok(e.name, row):
        raise ops.OpError(_tr('不在你的数据范围内（工厂 / 车间 / 产线）'))
    params = p.get('params') or {}
    if not isinstance(params, dict):
        raise ops.OpError(_tr('params 要是对象'))
    return {'entity': e.name, 'id': row['id'], 'record_label': crud.label_of(row), 'action': act, 'action_label': (e.actions or {}).get(act, act),
            'params': params, 'reason': ops._txt(p.get('reason'), 300)}


def s_action(c, p):
    r = db.get(c, p.get('entity'), int(p.get('id') or 0)) if p.get('entity') in TABLES and p.get('id') else None
    return _fp(r, ['status']) if r else ''


def x_action(c, p, who, source):
    ent, act, user = p['entity'], p['action'], _user()
    if user is not None:
        perms.check(user, perms.entity_perm(ent, act))
    row = db.get(c, ent, int(p['id']))
    if not row:
        raise ops.OpError(_tr('记录不存在'))
    if not _scope_ok(ent, row):
        raise ops.OpError(_tr('不在你的数据范围内（工厂 / 车间 / 产线）'))
    body = dict(p.get('params') or {})
    g = crud.guard(ent, act, body, user, row)
    if g is not None:
        return {'entity': ent, 'id': row['id'], 'code': row.get('code') or '', 'link': ops._link(ent, row['id']), 'text': str(g.get('msg') or _tr('已提交审批流程'))}
    try:
        res = crud.run_action(c, ent, row, act, body, user)
    except ValueError as ex:
        raise ops.OpError(str(ex))
    msg = (res or {}).get('msg') if isinstance(res, dict) else ''
    return {'entity': ent, 'id': row['id'], 'code': row.get('code') or row.get('sn') or '', 'link': ops._link(ent, row['id']), 'ids': [row['id']], 'how': 'updated',
            'text': _tr('已对{label} {rec}执行「{act}」', label=BY_NAME[ent].label, rec=p.get('record_label') or crud.label_of(row), act=p.get('action_label') or act)
            + (_tr('：{msg}', msg=msg) if msg else '')}


def d_action(c, p):
    e = BY_NAME[p['entity']]
    row = db.get(c, e.name, int(p['id'])) or {}
    st = show(c, e, 'status', row.get('status')) if 'status' in row else None
    ch = [{'key': '__action', 'label': _tr('动作'), 'before': st or '—', 'after': p.get('action_label') or p['action']}]
    for k, v in (p.get('params') or {}).items():
        ch.append({'key': f'param.{k}', 'label': _flabel(e, k), 'before': None, 'after': show(c, e, k, v) or str(v)})
    return 'update', {'entity': e.name, 'id': p['id'], 'label': p.get('record_label') or crud.label_of(row), 'kind': e.label}, ch


# ───────────────────────── 批量 ─────────────────────────
V = {'create': v_create, 'update': v_update, 'action': v_action}
X = {'create': x_create, 'update': x_update, 'action': x_action}
D = {'create': d_create, 'update': d_update, 'action': d_action}
S = {'create': lambda c, p: '', 'update': s_update, 'action': s_action}


def _kind(it):
    k = it.get('kind') or it.get('op')
    if k in V:
        return k
    if it.get('action'):
        return 'action'
    return 'update' if it.get('id') or it.get('record') else 'create'


def v_batch(c, p):
    items = p.get('items')
    if not isinstance(items, list) or not items:
        raise ops.OpError(_tr('items 要是非空列表'))
    if len(items) > MAX_BATCH:
        raise ops.OpError(_tr('一次最多 {n} 项，请分批', n=MAX_BATCH))
    out, errs, seen = [], [], set()
    for i, it in enumerate(items, 1):
        if not isinstance(it, dict):
            errs.append(_tr('第 {i} 项格式不对', i=i))
            continue
        k = _kind(it)
        try:
            v = V[k](c, it)
        except ops.OpError as ex:
            errs.append(_tr('第 {i} 项：{ex}', i=i, ex=ex))
            continue
        if k == 'create':
            key = (v['entity'], v['values'].get('code') or v['values'].get('sn'))
            if key[1] and key in seen:
                errs.append(_tr('第 {i} 项：编号 {code} 在这批里重复', i=i, code=key[1]))
                continue
            seen.add(key)
        out.append({'kind': k, **v})
    if errs:
        raise ops.OpError(_tr('；').join(errs[:20]) + (_tr('（共 {n} 项有错）', n=len(errs)) if len(errs) > 1 else ''))
    return {'items': out, 'reason': ops._txt(p.get('reason'), 300)}


def s_batch(c, p):
    return '|'.join(S[it['kind']](c, it) for it in p.get('items') or [])


def x_batch(c, p, who, source):
    recs = [X[it['kind']](c, it, who, source) for it in p['items']]
    n = {'create': 0, 'update': 0, 'action': 0}
    for it in p['items']:
        n[it['kind']] += 1
    first = next((r for r in recs if r.get('id')), recs[0])
    ids = [i for r in recs for i in (r.get('ids') or [])]
    ents = sorted({it['entity'] for it in p['items']})
    return {'entity': first.get('entity'), 'id': first.get('id'), 'code': first.get('code') or '', 'link': f"/e/{ents[0]}" if len(ents) == 1 else first.get('link'),
            'ids': ids, 'how': 'batch', 'extra': recs[:30],
            'text': _tr('已执行 {n} 项：新建 {a}、修改 {b}、动作 {d}', n=len(recs), a=n['create'], b=n['update'], d=n['action'])}


def d_batch(c, p):
    ch = []
    for i, it in enumerate(p['items'], 1):
        _, tgt, cc = D[it['kind']](c, it)
        for x in cc:
            ch.append({**x, 'key': f"{i}.{x['key']}", 'label': f"#{i} {tgt.get('label') or ''} · {x['label']}"})
            if len(ch) >= 200:
                break
    ents = sorted({BY_NAME[it['entity']].label for it in p['items']})
    mode = 'create' if all(it['kind'] == 'create' for it in p['items']) else 'update'
    return mode, {'entity': p['items'][0]['entity'], 'id': None, 'label': _tr('{n} 项：{ents}', n=len(p['items']), ents=_tr('、').join(ents)), 'kind': _tr('批量操作')}, ch


# ───────────────────────── 权限（起草 / 审批都用） ─────────────────────────
def _can_one(user, it, kind):
    ent = it.get('entity')
    if ent not in BY_NAME:
        return False
    op = {'create': 'create', 'update': 'update'}.get(kind) or it.get('action') or 'update'
    return perms.can(user, perms.entity_perm(ent, op))


def _title(kind):
    def t(p):
        if kind == 'batch':
            return _tr('批量操作：{n} 项', n=len(p.get('items') or []))
        e = BY_NAME.get(p.get('entity'))
        lab = e.label if e else ''
        if kind == 'create':
            return _tr('新建{label}：{v}', label=lab, v=' '.join(str(p['values'].get(k)) for k in ('code', 'name', 'title') if p['values'].get(k)) or '—')
        if kind == 'update':
            return _tr('修改{label}：{rec}', label=lab, rec=p.get('record_label') or '')
        return _tr('{act}{label}：{rec}', act=p.get('action_label') or p.get('action'), label=lab, rec=p.get('record_label') or '')
    return t


LABELS = {'entity_create': '新建记录', 'entity_update': '修改记录', 'entity_action': '执行动作', 'entity_batch': '批量操作'}     # 操作名（界面按目录翻译）


def register():
    meta = dict(risk='high', dynamic=True, fields=[])
    ops.OPS.setdefault('entity_create', dict(meta, label=LABELS['entity_create'], entity='*', v=v_create, x=x_create, diff=d_create, title=_title('create'),
                                             can=lambda u, p: _can_one(u, p, 'create')))
    ops.OPS.setdefault('entity_update', dict(meta, label=LABELS['entity_update'], entity='*', v=v_update, x=x_update, s=s_update, diff=d_update, title=_title('update'),
                                             can=lambda u, p: _can_one(u, p, 'update')))
    ops.OPS.setdefault('entity_action', dict(meta, label=LABELS['entity_action'], entity='*', v=v_action, x=x_action, s=s_action, diff=d_action, title=_title('action'),
                                             can=lambda u, p: _can_one(u, p, 'action')))
    ops.OPS.setdefault('entity_batch', dict(meta, label=LABELS['entity_batch'], entity='*', v=v_batch, x=x_batch, s=s_batch, diff=d_batch, title=_title('batch'),
                                            can=lambda u, p: all(_can_one(u, it, it.get('kind')) for it in p.get('items') or [])))


register()
