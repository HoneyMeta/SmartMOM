"""数据治理：查重（规则 = 字段 + 权重 + 阈值；新建时实时查、按域批量查 → 候选对）、合并（存活档 + 字段存活选择 → 所有引用改指到存活档、
交叉引用 / 外部编码映射跟着走、被并档冻结或删除；按治理策略先审批）、治理任务（领取 / 完成 / SLA 提醒）、例外处理队列（分派 / 处置 / 忽略 / 转任务，
建议处置 = 规则版 + 大模型）、完整性检查（必填缺失率按域扫描 → 待补清单 + 治理任务，补齐后自动关闭）、数据质量评分（质量规则 = 校验规则的"数据质量"用途）。

  POST /api/mdm/tool/mdm_dup/scan {entity}          发起查重
  GET  /api/mdm/dup/{id}/compare                    候选对逐字段对比（合并工作台）
  POST /api/mdm/merge {dup, survivor_id, fields}    从候选对建合并任务并执行（要审批时返回"已提交审批"）
  POST /api/mdm/tool/mdm_completeness/run {entity}  完整性检查
  GET  /api/mdm/quality                             按域的数据质量评分
"""
from ..i18n import _tr
import difflib
import json
import re
from datetime import timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException

from .. import db, perms
from ..auth import split_roles
from ..crud import action, label_of
from ..schema import BY_NAME, TABLES
from .common import quiet, acted, count, fnum, need, notify, now, saved, tick, tool, who

router = APIRouter()
DOMAINS = ['material', 'customer', 'supplier', 'employee', 'equipment', 'tooling', 'org_unit', 'warehouse', 'work_center', 'job_post', 'project']
DEDUP_DEFAULT = {'name': 0.7, 'code': 0.3}
SUFFIX = ('股份有限公司', '有限责任公司', '有限公司', '集团', '公司', 'co.,ltd', 'coltd', 'co.ltd', 'ltd', 'inc', 'corp', 'jsc', 'tnhh', 'llc', 'gmbh')
SKIP_MERGE = {'id', 'code', 'created_at', 'updated_at', 'md_status', 'md_version', 'md_by', 'md_approved', 'md_pub_at', 'md_merged'}


# ───────────────────────── 相似度 ─────────────────────────
def norm(v) -> str:
    s = re.sub(r'[\s()\uff08\uff09.,\uff0c·\-_/]', '', str(v or '')).lower()
    for suf in SUFFIX:
        s = s.replace(suf, '')
    return s


def sim(a, b) -> float:
    x, y = norm(a), norm(b)
    if not x or not y:
        return 0.0
    if x == y:
        return 1.0
    return difflib.SequenceMatcher(None, x, y).ratio()


def rule_fields(c, entity) -> dict:
    from . import settings
    f = settings.jsonv(c, 'dedup.fields', entity) or DEDUP_DEFAULT
    names = {x.name for x in BY_NAME[entity].fields}
    out = {k: float(v) for k, v in f.items() if k in names}
    return out or {k: v for k, v in DEDUP_DEFAULT.items() if k in names}


def score(fields: dict, a: dict, b: dict) -> tuple:
    """加权相似度：只算两边都有值的字段（权重归一）；税号 / 证件号这类编码字段完全相同直接 1。"""
    tot, w, detail = 0.0, 0.0, {}
    for k, wt in fields.items():
        if a.get(k) in (None, '') or b.get(k) in (None, ''):
            continue
        s = 1.0 if (k in ('tax_no', 'reg_no', 'duns', 'phone', 'barcode') and norm(a[k]) == norm(b[k])) else (0.0 if k in ('tax_no', 'reg_no', 'duns') else sim(a[k], b[k]))
        detail[k] = round(s, 3)
        tot += s * wt
        w += wt
    return (round(tot / w, 3) if w else 0.0), detail


def candidates(c, entity, rec, exclude_id=None, limit=5000) -> list:
    t = TABLES[entity]
    q = sa.select(t).order_by(t.c.id.desc()).limit(limit)
    if 'md_status' in t.c:
        q = q.where(sa.or_(t.c.md_status.is_(None), t.c.md_status.notin_(('archived',))))
    rows = [dict(r) for r in c.execute(q).mappings() if r['id'] != exclude_id and not r.get('md_merged')]
    fs = rule_fields(c, entity)
    out = []
    for r in rows:
        s, d = score(fs, rec, r)
        if s > 0:
            out.append((s, d, r))
    out.sort(key=lambda x: -x[0])
    return out


def _pair_exists(c, entity, a, b):
    t = TABLES['mdm_dup']
    lo, hi = min(a, b), max(a, b)
    return c.execute(sa.select(t.c.id).where((t.c.entity == entity) & (t.c.a_id == lo) & (t.c.b_id == hi))).first() is not None


def add_pair(c, entity, a_row, b_row, s, d, origin='scan'):
    lo, hi = sorted((a_row, b_row), key=lambda r: r['id'])
    if _pair_exists(c, entity, lo['id'], hi['id']):
        return None
    return db.insert(c, 'mdm_dup', {'entity': entity, 'a_id': lo['id'], 'b_id': hi['id'], 'pair': f'{label_of(lo)} ↔ {label_of(hi)}'[:190], 'score': s, 'detail': d,
                                    'verdict': 'pending', 'time': now(), 'origin': origin})


def scan(c, entity, user=None) -> dict:
    from . import settings
    need(entity in BY_NAME, _tr('没有这个主数据域：{v}', v=entity))
    th = settings.number(c, 'dedup.threshold', entity, 0.85)
    t = TABLES[entity]
    q = sa.select(t)
    if 'md_status' in t.c:
        q = q.where(sa.or_(t.c.md_status.is_(None), t.c.md_status != 'archived'))
    rows = [dict(r) for r in c.execute(q.order_by(t.c.id).limit(3000)).mappings() if not r.get('md_merged')]
    fs = rule_fields(c, entity)
    keyf = next(iter(fs), 'name')
    buckets = {}
    for r in rows:          # 分块：按主匹配字段规范化后的前 2 个字，减少两两比较
        buckets.setdefault(norm(r.get(keyf))[:2], []).append(r)
    made = 0
    for grp in buckets.values():
        for i in range(len(grp)):
            for j in range(i + 1, len(grp)):
                s, d = score(fs, grp[i], grp[j])
                if s >= th and add_pair(c, entity, grp[i], grp[j], s, d):
                    made += 1
    if made:
        _task(c, 'dedup', entity, None, _tr('{e}：{n} 组疑似重复待判定', e=BY_NAME[entity].label, n=made), '/e/mdm_dup?f_verdict=pending', user)
    return {'checked': len(rows), 'pairs': made, 'threshold': th}


@tool('mdm_dup', 'scan', '发起查重', form=[{'name': 'entity', 'label': '主数据域', 't': 'enum', 'enum_from': 'domains'}])
def _scan_tool(body, user):
    ent = body.get('entity') or 'customer'
    with db.engine.begin() as c:
        r = scan(c, ent, user)
    return {'msg': _tr('{e}：检查 {n} 条，新发现 {p} 组疑似重复（阈值 {t}）', e=BY_NAME[ent].label, n=r['checked'], p=r['pairs'], t=r['threshold']), **r}


def guard(entity, op, body, user, row):
    """crud.GUARDS：新建档案时实时查重（查重规则：处置 = 阻止 → 拦下；提示 / 建任务 → 保存后记候选，见 _realtime_saved）。"""
    if op != 'create' or user is None or entity not in DOMAINS or not body:
        return None
    from . import settings
    with db.engine.connect() as c:
        mode = settings.get(c, 'dedup.realtime', entity)
        if mode != 'block':
            return None
        th = settings.number(c, 'dedup.threshold', entity, 0.85)
        cand = candidates(c, entity, body)
    if cand and cand[0][0] >= th:
        s, d, r = cand[0]
        raise HTTPException(400, _tr('疑似重复：和 {v} 相似度 {p}%（查重规则），请确认后再建', v=label_of(r), p=round(s * 100)))
    return None


def _realtime_saved(entity):
    def fn(c, rid, user, op):
        if op != 'create' or user is None:
            return
        from . import settings
        mode = settings.get(c, 'dedup.realtime', entity)
        if mode in ('off', 'block', None):
            return
        th, gray = settings.number(c, 'dedup.threshold', entity, 0.85), settings.number(c, 'dedup.gray', entity, 0.7)
        rec = db.get(c, entity, rid)
        cand = candidates(c, entity, rec, exclude_id=rid, limit=2000)
        if not cand:
            return
        s, d, r = cand[0]
        if s >= th:
            pid = add_pair(c, entity, rec, r, s, d, origin='realtime')
            if pid and mode == 'task':
                _task(c, 'dedup', entity, rid, _tr('新建的{e} {a} 疑似和 {b} 重复', e=BY_NAME[entity].label, a=label_of(rec), b=label_of(r)), f'/e/mdm_dup?id={pid}', user)
            elif pid:
                notify(c, _tr('疑似重复：{a} ↔ {b}（{p}%）', a=label_of(rec), b=label_of(r), p=round(s * 100)), user=(user or {}).get('username'), level='warn',
                       link=f'/e/mdm_dup?id={pid}')
        elif s >= gray:
            exception(c, 'dedup', entity, rid, f'{BY_NAME[entity].label} {label_of(rec)} ~ {label_of(r)}',
                      _tr('相似度 {p}%，介于人工判定下限和判重阈值之间，系统无法自动判定', p=round(s * 100)), {'other': r['id'], 'score': s, 'detail': d})
    return fn


for _e in DOMAINS:
    saved(_e)(_realtime_saved(_e))


@action('mdm_dup', 'confirm')
def _dup_confirm(c, d, body, user):
    need(d['verdict'] == 'pending', _tr('已经判定过了'))
    db.update(c, 'mdm_dup', d['id'], {'verdict': 'dup', 'by': who(user)}, raw=True)
    a, b = db.get(c, d['entity'], d['a_id']), db.get(c, d['entity'], d['b_id'])
    need(a and b, _tr('候选对里的档案已经不在了'))
    surv, gone = (a, b) if (a.get('md_status') == 'published' or not b.get('md_status') == 'published') else (b, a)
    mid = db.insert(c, 'mdm_merge', {'dup': d['id'], 'entity': d['entity'], 'survivor_id': surv['id'], 'survivor': label_of(surv), 'merged_id': gone['id'],
                                     'merged': label_of(gone), 'fields': suggest_fields(c, d['entity'], surv, gone), 'status': 'draft'})
    return {'msg': _tr('已确认重复，建了合并任务'), 'id': mid}


@action('mdm_dup', 'reject')
def _dup_reject(c, d, body, user):
    need(d['verdict'] == 'pending', _tr('已经判定过了'))
    db.update(c, 'mdm_dup', d['id'], {'verdict': 'not_dup', 'by': who(user)}, raw=True)
    return {'msg': _tr('已标记为不是重复')}


def suggest_fields(c, entity, surv, gone) -> dict:
    """字段存活建议：存活档为空、被并档有值的取被并档；都有值取较新的那条（规则版；大模型建议见 merge_hint）。"""
    out = {}
    newer = gone if (gone.get('updated_at') or 0) and (surv.get('updated_at') or 0) and gone['updated_at'] > surv['updated_at'] else surv
    for f in BY_NAME[entity].fields:
        if f.name in SKIP_MERGE or f.ro:
            continue
        a, b = surv.get(f.name), gone.get(f.name)
        if a in (None, '') and b not in (None, ''):
            out[f.name] = 'b'
        elif a not in (None, '') and b not in (None, '') and a != b and newer is gone and f.t in ('str', 'text'):
            out[f.name] = 'b'
    return out


@router.get('/api/mdm/dup/{did}/compare')
def api_compare(did: int, user=Depends(perms.require('mdg.mdm_dup.read'))):
    with db.engine.connect() as c:
        d = db.get(c, 'mdm_dup', did)
        need(d, _tr('候选组不存在'), 404)
        a, b = db.get(c, d['entity'], d['a_id']), db.get(c, d['entity'], d['b_id'])
        need(a and b, _tr('候选对里的档案已经不在了'))
        from ..crud import attach_labels
        attach_labels(c, d['entity'], [a, b])
        rows = []
        for f in BY_NAME[d['entity']].fields:
            if f.name in ('ext',):
                continue
            va, vb = a.get(f.name), b.get(f.name)
            if va in (None, '') and vb in (None, ''):
                continue
            rows.append({'field': f.name, 'label': _tr(f.label), 'a': db.jsonable(a.get(f.name + '__label', va)), 'b': db.jsonable(b.get(f.name + '__label', vb)),
                         'same': va == vb, 'locked': f.name in SKIP_MERGE or f.ro})
        refs = {x['id']: ref_counts(c, d['entity'], x['id']) for x in (a, b)}
        return {'dup': {k: db.jsonable(v) for k, v in d.items()}, 'a': {'id': a['id'], 'label': label_of(a), 'refs': refs[a['id']]},
                'b': {'id': b['id'], 'label': label_of(b), 'refs': refs[b['id']]}, 'rows': rows, 'suggest': suggest_fields(c, d['entity'], a, b)}


# ───────────────────────── 合并 ─────────────────────────
def ref_fields(entity):
    for e in BY_NAME.values():
        for f in e.fields:
            if f.t == 'ref' and f.ref == entity:
                yield e.name, f.name


def ref_counts(c, entity, rid) -> dict:
    out = {}
    for ent, fld in ref_fields(entity):
        n = count(c, ent, TABLES[ent].c[fld] == rid)
        if n:
            out[f'{ent}.{fld}'] = n
    return out


def do_merge(c, m, user=None) -> dict:
    """执行合并：选中的字段从被并档拷到存活档 → 所有引用被并档的记录改指存活档 → 交叉引用 / ERP 编码映射改指 → 被并档冻结（或删除）。"""
    from . import settings
    ent = m['entity']
    surv, gone = db.get(c, ent, m['survivor_id']), db.get(c, ent, m['merged_id'])
    need(surv and gone, _tr('存活档或被并档不存在'))
    need(surv['id'] != gone['id'], _tr('存活档和被并档不能是同一条'))
    pick = {k: gone.get(k) for k, v in (m.get('fields') or {}).items() if v == 'b' and k not in SKIP_MERGE and k in TABLES[ent].c}
    if pick:
        db.update(c, ent, surv['id'], pick, raw=True)
    moved = {}
    for e2, fld in ref_fields(ent):
        t = TABLES[e2]
        n = c.execute(t.update().where(t.c[fld] == gone['id']).values(**{fld: surv['id']})).rowcount
        if n:
            moved[f'{e2}.{fld}'] = n
    xt = TABLES['mdm_xref']
    n = c.execute(xt.update().where((xt.c.entity == ent) & (xt.c.local_id == gone['id'])).values(local_id=surv['id'], local_code=surv.get('code'),
                                                                                                gid=f"{ent}:{surv.get('code')}")).rowcount
    if n:
        moved['mdm_xref'] = n
    from ..schema_erp import T_
    lt = T_['erp_link']
    have = {(r.system, r.ext_id) for r in c.execute(sa.select(lt.c.system, lt.c.ext_id).where((lt.c.entity == ent) & (lt.c.local_id == surv['id']))).all()}
    for r in c.execute(sa.select(lt.c.id, lt.c.system, lt.c.ext_id).where((lt.c.entity == ent) & (lt.c.local_id == gone['id']))).all():
        if (r.system, r.ext_id) not in have:
            c.execute(lt.update().where(lt.c.id == r.id).values(local_id=surv['id']))
            moved['erp_link'] = moved.get('erp_link', 0) + 1
    mode = settings.get(c, 'govern.merge_mode', ent)
    if mode == 'delete' and not ref_counts(c, ent, gone['id']):
        db.delete(c, ent, gone['id'])
        fate = 'deleted'
    else:
        vals = {'md_merged': surv['id'], **({'md_status': 'frozen'} if 'md_status' in TABLES[ent].c else {})}
        if 'active' in TABLES[ent].c:
            vals['active'] = False
        db.update(c, ent, gone['id'], {k: v for k, v in vals.items() if k in TABLES[ent].c}, raw=True)
        fate = 'frozen'
    if surv.get('md_status') == 'published':
        from . import dist
        dist.enqueue(c, ent, [surv['id']], 'change', user)
    return {'fields': sorted(pick), 'moved': moved, 'merged': fate}


@saved('mdm_merge')
def _merge_saved(c, rid, user, op):
    m = db.get(c, 'mdm_merge', rid)
    need(m['entity'] in BY_NAME, _tr('没有这个主数据域：{v}', v=m['entity']))
    a, b = db.get(c, m['entity'], m['survivor_id']), db.get(c, m['entity'], m['merged_id'])
    need(a and b, _tr('存活档或被并档不存在'))
    need(a['id'] != b['id'], _tr('存活档和被并档不能是同一条'))
    if isinstance(m.get('fields'), str):
        try:
            json.loads(m['fields'])
        except ValueError:
            raise HTTPException(400, _tr('字段存活选择要是 JSON'))
    quiet(c, 'mdm_merge', rid, {'survivor': label_of(a), 'merged': label_of(b)})


def merge_exec(body, user, rid):
    """审批流程的执行器（govern.merge_approval 开着时，最后一步批准后执行）。"""
    with db.engine.begin() as c:
        m = db.get(c, 'mdm_merge', rid)
        need(m and m['status'] in ('draft', 'approving'), _tr('这个合并任务不能执行了'))
        res = do_merge(c, m, user)
        db.update(c, 'mdm_merge', rid, {'status': 'done', 'done_at': now(), 'result': res}, raw=True)
        _close_tasks(c, 'mdm_merge', rid)
    return {'msg': _tr('已并入：改指 {n} 条引用', n=sum(res['moved'].values()))}


@action('mdm_merge', 'execute')
def _merge_execute(c, m, body, user):
    need(m['status'] == 'draft', _tr('只有待执行的合并任务可以执行'))
    res = do_merge(c, m, user)
    db.update(c, 'mdm_merge', m['id'], {'status': 'done', 'done_at': now(), 'result': res, 'approver': who(user)}, raw=True)
    return {'msg': _tr('已并入：{a} ← {b}，改指 {n} 条引用', a=m['survivor'], b=m['merged'], n=sum(res['moved'].values())), 'result': res}


@action('mdm_merge', 'swap')
def _merge_swap(c, m, body, user):
    need(m['status'] == 'draft', _tr('只有待执行的合并任务可以交换'))
    db.update(c, 'mdm_merge', m['id'], {'survivor_id': m['merged_id'], 'merged_id': m['survivor_id'], 'survivor': m['merged'], 'merged': m['survivor'], 'fields': {}}, raw=True)
    return {'msg': _tr('已交换存活档')}


@action('mdm_merge', 'cancel')
def _merge_cancel(c, m, body, user):
    need(m['status'] in ('draft', 'approving'), _tr('这个合并任务不能取消了'))
    db.update(c, 'mdm_merge', m['id'], {'status': 'cancelled'}, raw=True)
    return {'msg': _tr('已取消')}


def merge_guard(entity, op, body, user, row):
    """治理策略：合并必须审批 → 执行合并前先走审批流程（自动建默认流程），状态改成待审批。"""
    if entity != 'mdm_merge' or op != 'execute' or user is None or not row:
        return None
    from . import settings
    from ..impl import flows
    with db.engine.connect() as c:
        on = settings.flag(c, 'govern.merge_approval', row['entity'])
    if not on and not flows.flows_for('mdm_merge', 'merge_approve'):
        return None
    need(row['status'] == 'draft', _tr('只有待执行的合并任务可以执行'))
    if not flows.flows_for('mdm_merge', 'merge_approve'):
        settings.ensure_flow('mdm_merge', 'merge_approve')
    with db.engine.begin() as c:
        db.update(c, 'mdm_merge', row['id'], {'status': 'approving'}, raw=True)
    res = flows.gate('mdm_merge', 'merge_approve', record=row, body={}, user=user, title=_tr('合并{e}：{a} ← {b}', e=BY_NAME[row['entity']].label, a=row['survivor'],
                                                                                          b=row['merged']))
    if res is not None:
        return res
    return {'ok': True, **merge_exec({}, user, row['id'])}


def _merge_rejected(c, inst):
    if inst.get('entity') == 'mdm_merge' and inst.get('action') == 'merge_approve' and inst.get('record_id'):
        db.update(c, 'mdm_merge', inst['record_id'], {'status': 'draft'}, raw=True)


def register():
    from ..impl import flows
    flows.register_action('mdm_merge', 'merge_approve', _tr('主数据合并审批'), merge_exec)
    if _merge_rejected not in flows.REJECT_HOOKS:
        flows.REJECT_HOOKS.append(_merge_rejected)


@router.post('/api/mdm/merge')
def api_merge(body: dict = Body(...), user=Depends(perms.require('mdg.mdm_merge.create'))):
    """合并工作台：从候选对建合并任务（存活档 + 字段选择）并执行。"""
    from .. import crud
    with db.engine.begin() as c:
        d = db.get(c, 'mdm_dup', int(body.get('dup') or 0))
        need(d, _tr('候选组不存在'), 404)
        surv = int(body.get('survivor_id') or d['a_id'])
        need(surv in (d['a_id'], d['b_id']), _tr('存活档要是候选对里的一条'))
        gone = d['b_id'] if surv == d['a_id'] else d['a_id']
        if d['verdict'] == 'pending':
            db.update(c, 'mdm_dup', d['id'], {'verdict': 'dup', 'by': who(user)}, raw=True)
        a, b = db.get(c, d['entity'], surv), db.get(c, d['entity'], gone)
        mid = db.insert(c, 'mdm_merge', {'dup': d['id'], 'entity': d['entity'], 'survivor_id': surv, 'survivor': label_of(a), 'merged_id': gone, 'merged': label_of(b),
                                         'fields': body.get('fields') or {}, 'status': 'draft'})
    r = crud.do_action('mdm_merge', mid, 'execute', {}, user=user)
    return {**r, 'id': mid}


# ───────────────────────── 治理任务 / 例外 ─────────────────────────
def _task(c, ttype, entity, rid, target, link='', user=None, priority='medium'):
    from . import settings
    return db.insert(c, 'mdm_task', {'ttype': ttype, 'entity': entity, 'record_id': rid, 'target': str(target)[:190], 'priority': priority, 'status': 'todo', 'link': link,
                                     'due': now() + timedelta(hours=settings.number(c, 'govern.task_sla_h', default=48))})


def _close_tasks(c, entity, rid):
    tt = TABLES['mdm_task']
    c.execute(tt.update().where((tt.c.entity == entity) & (tt.c.record_id == rid) & tt.c.status.in_(('todo', 'doing'))).values(status='done', done_at=now()))


@action('mdm_task', 'claim')
def _claim(c, t, body, user):
    need(t['status'] in ('todo', 'doing'), _tr('任务已经结束了'))
    need(t['status'] == 'todo' or t.get('assignee') == who(user), _tr('任务已经被 {u} 领取了', u=t.get('assignee')))
    db.update(c, 'mdm_task', t['id'], {'status': 'doing', 'assignee': who(user)}, raw=True)
    return {'msg': _tr('已领取')}


@action('mdm_task', 'finish')
def _finish(c, t, body, user):
    need(t['status'] in ('todo', 'doing'), _tr('任务已经结束了'))
    db.update(c, 'mdm_task', t['id'], {'status': 'done', 'done_at': now(), 'assignee': t.get('assignee') or who(user),
                                       **({'note': (t.get('note') or '') + '\n' + body['note']} if body.get('note') else {})}, raw=True)
    return {'msg': _tr('已完成')}


@action('mdm_task', 'cancel')
def _cancel(c, t, body, user):
    need(t['status'] in ('todo', 'doing'), _tr('任务已经结束了'))
    db.update(c, 'mdm_task', t['id'], {'status': 'cancelled'}, raw=True)
    return {'msg': _tr('已取消')}


@tick(900, 'mdm_task_sla')
def _sla():
    tt = TABLES['mdm_task']
    with db.engine.begin() as c:
        late = db.rows(c, 'mdm_task', tt.c.status.in_(('todo', 'doing')) & (tt.c.due < now()) & sa.or_(tt.c.priority != 'high', tt.c.priority.is_(None)))
        for t in late:
            db.update(c, 'mdm_task', t['id'], {'priority': 'high'}, raw=True)
            notify(c, _tr('治理任务超过 SLA：{v}', v=t['target']), role='manager', user=None, level='warn', link=f"/e/mdm_task?id={t['id']}")


SUGGEST = {'conflict': ('manager', '核对冲突的两条规则，确认以哪条为准后调整规则'), 'sync': ('admin', '核对两边的值，确认后在档案上修改或忽略'),
           'dedup': ('engineer', '在查重处理里逐字段对比，确认是否同一档案'), 'dist': ('admin', '检查订阅方地址 / 网络后在分发监控里"重试失败"'),
           'validate': ('engineer', '按校验规则的提示补正档案'), 'other': ('manager', '人工判断')}


def exception(c, etype, entity, rid, target, reason, data=None):
    role, hint = SUGGEST.get(etype, SUGGEST['other'])
    return db.insert(c, 'mdm_exception', {'etype': etype, 'entity': entity, 'record_id': rid, 'target': str(target)[:190], 'reason': reason, 'status': 'open', 'time': now(),
                                          'suggest': _tr(hint), 'data': data})


@saved('mdm_exception')
def _exc_saved(c, rid, user, op):
    x = db.get(c, 'mdm_exception', rid)
    if not x.get('suggest'):
        quiet(c, 'mdm_exception', rid, {'suggest': _tr(SUGGEST.get(x.get('etype') or 'other', SUGGEST['other'])[1])})
    if not x.get('time'):
        quiet(c, 'mdm_exception', rid, {'time': now()})


@action('mdm_exception', 'assign')
def _exc_assign(c, x, body, user):
    """分派：不填处理人时按类型建议（AI 分派建议：规则版给角色，有大模型时补一句处置建议）。"""
    who_ = (body.get('handler') or '').strip()
    role, hint = SUGGEST.get(x.get('etype') or 'other', SUGGEST['other'])
    if not who_:
        users = [u for u in db.rows(c, 'sys_user') if u.get('active') is not False and role in split_roles(u.get('roles'))]
        who_ = users[0]['username'] if users else role
    from ..mes_ext.common import polish_later
    txt = _tr(hint)
    polish_later(c, 'mdm_exception', x['id'], 'suggest', _tr('给主数据例外写一句处置建议。'), {'type': x.get('etype'), 'object': x.get('target'), 'reason': x.get('reason')}, txt)
    db.update(c, 'mdm_exception', x['id'], {'handler': who_, 'status': 'doing', 'suggest': txt}, raw=True)
    notify(c, _tr('例外待处置：{v}', v=x['target']), x.get('reason') or '', user=who_ if not who_.isalpha() or db.get(c, 'sys_user', username=who_) else None,
           role=None if db.get(c, 'sys_user', username=who_) else who_, link=f"/e/mdm_exception?id={x['id']}")
    return {'msg': _tr('已分派给 {u}', u=who_)}


@action('mdm_exception', 'resolve')
def _exc_resolve(c, x, body, user):
    need(x['status'] in ('open', 'doing'), _tr('已经处理过了'))
    db.update(c, 'mdm_exception', x['id'], {'status': 'resolved', 'resolution': body.get('note') or '', 'resolved_at': now(), 'handler': x.get('handler') or who(user)}, raw=True)
    return {'msg': _tr('已处置')}


@action('mdm_exception', 'ignore')
def _exc_ignore(c, x, body, user):
    need(x['status'] in ('open', 'doing'), _tr('已经处理过了'))
    db.update(c, 'mdm_exception', x['id'], {'status': 'ignored', 'resolution': body.get('note') or '', 'resolved_at': now(), 'handler': x.get('handler') or who(user)}, raw=True)
    return {'msg': _tr('已忽略')}


@action('mdm_exception', 'to_task')
def _exc_task(c, x, body, user):
    tid = _task(c, 'exception', x.get('entity'), x.get('record_id'), x['target'], f"/e/mdm_exception?id={x['id']}", user)
    db.update(c, 'mdm_exception', x['id'], {'status': 'doing'}, raw=True)
    return {'msg': _tr('已转治理任务'), 'id': tid}


# ───────────────────────── 完整性检查 ─────────────────────────
def required_fields(c, entity) -> list:
    """必填 = 实体定义的必填 + 表单配置里按角色必填的 + 应用设置 complete.fields（{"material": ["spec", "unit"]}）。"""
    from . import settings
    e = BY_NAME[entity]
    out = [f.name for f in e.fields if f.req and not f.auto]
    cfg = settings.jsonv(c, 'complete.fields', entity) or {}
    extra = cfg.get(entity) if isinstance(cfg, dict) else cfg
    from ..schema_impl import T
    fl = c.execute(sa.select(T['form_layout'].c.config).where(T['form_layout'].c.entity == entity)).scalar()
    if fl and isinstance(fl, dict):
        out += [k for k in (fl.get('required') or {}) if k not in out]
    names = {f.name for f in e.fields}
    out += [k for k in (extra or []) if k not in out and k in names]
    return out


COMPLETE_EXTRA = {'material': ['spec', 'unit', 'mtype', 'category'], 'customer': ['tax_no', 'country', 'phone'], 'supplier': ['tax_no', 'country', 'phone'],
                  'employee': ['team', 'org', 'phone'], 'equipment': ['line', 'model'], 'warehouse': ['wtype', 'inv_org'], 'work_center': ['workshop', 'calendar']}


def run_check(c, entity, user=None) -> int:
    from . import settings
    need(entity in BY_NAME, _tr('没有这个主数据域：{v}', v=entity))
    fields = required_fields(c, entity)
    fields += [k for k in COMPLETE_EXTRA.get(entity, []) if k not in fields and k in {f.name for f in BY_NAME[entity].fields}]
    t = TABLES[entity]
    q = sa.select(t)
    if 'md_status' in t.c:
        q = q.where(sa.or_(t.c.md_status.is_(None), t.c.md_status.notin_(('archived', 'frozen'))))
    rows = [dict(r) for r in c.execute(q.limit(20000)).mappings()]
    labels = {f.name: _tr(f.label) for f in BY_NAME[entity].fields}
    bad = []
    for r in rows:
        miss = [k for k in fields if r.get(k) in (None, '')]
        if miss:
            bad.append((r, miss))
    tot_cells = max(1, len(rows) * max(1, len(fields)))
    missing_cells = sum(len(m) for _, m in bad)
    rate = round((1 - missing_cells / tot_cells) * 100, 2) if rows else 100.0
    target = settings.number(c, 'govern.complete_target', default=95)
    bid = db.insert(c, 'mdm_completeness', {'entity': entity, 'checked': len(rows), 'missing': len(bad), 'rate': rate, 'status': 'rework' if rate < target else 'ok',
                                            'fields': ', '.join(labels.get(k, k) for k in fields), 'time': now(), 'by': who(user)}, raw=True)
    for r, miss in bad[:2000]:
        db.insert(c, 'mdm_completeness_item', {'batch': bid, 'record_id': r['id'], 'record': label_of(r)[:190], 'missing_fields': ', '.join(labels.get(k, k) for k in miss),
                                               'status': 'open'}, raw=True)
    if bad and rate < target:
        _task(c, 'complete', 'mdm_completeness', bid, _tr('{e}：{n} 条缺必填（完整率 {r}%）', e=BY_NAME[entity].label, n=len(bad), r=rate), f'/e/mdm_completeness?id={bid}',
              user)
    return bid


@tool('mdm_completeness', 'run', '完整性检查', form=[{'name': 'entity', 'label': '主数据域（空 = 全部）', 't': 'enum', 'enum_from': 'domains'}])
def _check_tool(body, user):
    ents = [body['entity']] if body.get('entity') else [e for e in ('material', 'customer', 'supplier', 'employee', 'equipment', 'warehouse', 'work_center') if e in BY_NAME]
    out = []
    with db.engine.begin() as c:
        for e in ents:
            r = db.get(c, 'mdm_completeness', run_check(c, e, user))
            out.append(f"{BY_NAME[e].label} {r['rate']}%")
    return {'msg': _tr('完整率：{v}', v='; '.join(out))}


@tick(1800, 'mdm_complete_recheck')
def recheck():
    """待返工的批次：补齐的明细标"已补"，全部补齐 → 已返工并关闭对应治理任务。"""
    ct, it = TABLES['mdm_completeness'], TABLES['mdm_completeness_item']
    with db.engine.begin() as c:
        for b in db.rows(c, 'mdm_completeness', ct.c.status == 'rework'):
            fields = required_fields(c, b['entity']) + [k for k in COMPLETE_EXTRA.get(b['entity'], [])]
            open_ = db.rows(c, 'mdm_completeness_item', (it.c.batch == b['id']) & (it.c.status == 'open'))
            for x in open_:
                r = db.get(c, b['entity'], x['record_id'])
                if not r or all(r.get(k) not in (None, '') for k in fields if k in r):
                    db.update(c, 'mdm_completeness_item', x['id'], {'status': 'fixed'}, raw=True)
            if not count(c, 'mdm_completeness_item', (it.c.batch == b['id']) & (it.c.status == 'open')):
                db.update(c, 'mdm_completeness', b['id'], {'status': 'done'}, raw=True)
                _close_tasks(c, 'mdm_completeness', b['id'])


# ───────────────────────── 数据质量评分 ─────────────────────────
@saved('validation_rule')
def _vr_saved(c, rid, user, op):
    r = db.get(c, 'validation_rule', rid)
    if r.get('purpose') == 'quality' and r.get('trigger') == 'save' and op == 'create':
        quiet(c, 'validation_rule', rid, {'trigger': 'schedule'})      # 质量规则只巡检、不挡保存
    if r.get('last_checked'):
        quiet(c, 'validation_rule', rid, {'pass_pct': round((r['last_checked'] - (r.get('last_failed') or 0)) / r['last_checked'] * 100, 2)})


@acted('validation_rule', 'run')
def _vr_ran(c, row, body, user, res):
    r = db.get(c, 'validation_rule', row['id'])
    if r.get('last_checked'):
        db.update(c, 'validation_rule', r['id'], {'pass_pct': round((r['last_checked'] - (r.get('last_failed') or 0)) / r['last_checked'] * 100, 2)}, raw=True)


def quality(c, run=False) -> list:
    """按域评分：质量规则（用途 = 数据质量）的通过率按权重平均；run=True 先巡检一遍。"""
    from ..rules import engine
    vt = TABLES['validation_rule']
    rules = db.rows(c, 'validation_rule', (vt.c.purpose == 'quality') & (vt.c.status == 'active'), order=vt.c.entity)
    by = {}
    for r in rules:
        if run or not r.get('last_checked'):
            try:
                engine.patrol(c, r)
                r = db.get(c, 'validation_rule', r['id'])
            except HTTPException:
                continue
        p = round((r['last_checked'] - (r.get('last_failed') or 0)) / r['last_checked'] * 100, 2) if r.get('last_checked') else 100.0
        if r.get('pass_pct') != p:
            db.update(c, 'validation_rule', r['id'], {'pass_pct': p}, raw=True)
        by.setdefault(r['entity'], []).append({'code': r['code'], 'name': r['name'], 'dim': r.get('dq_dim'), 'pass_pct': p, 'weight': fnum(r.get('weight'), 1) or 1,
                                               'target': fnum(r.get('dq_target'), 95), 'failed': r.get('last_failed') or 0, 'checked': r.get('last_checked') or 0})
    out = []
    for ent, rs in by.items():
        w = sum(x['weight'] for x in rs)
        sc = round(sum(x['pass_pct'] * x['weight'] for x in rs) / w, 1) if w else None
        out.append({'entity': ent, 'label': _tr(BY_NAME[ent].label) if ent in BY_NAME else ent, 'score': sc, 'rules': rs,
                    'ok': all(x['pass_pct'] >= x['target'] for x in rs)})
    return sorted(out, key=lambda x: (x['score'] if x['score'] is not None else 101))


@router.get('/api/mdm/quality')
def api_quality(run: int = 0, user=Depends(perms.require('config.validation_rule.read'))):
    with db.engine.begin() as c:
        return {'domains': quality(c, bool(run))}
