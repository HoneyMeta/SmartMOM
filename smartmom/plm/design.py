"""设计特殊特性（推到 FMEA：有 DFMEA 推 DFMEA，否则 PFMEA；核对是否进了控制计划）、工艺分类、工序资源；
开模申请（提交 → 批准 / 驳回 → 建模具台账）、模具成本（合计、单件摊销、对预算）、试模验收（合格率、未关问题、验收 / 不通过 / 再试一轮）。"""
import sqlalchemy as sa

from .. import db
from ..crud import action
from ..i18n import _tr
from ..schema import TABLES
from . import common as K
from .common import on_save


# ───────────────────────── 设计特殊特性 ─────────────────────────
@on_save('plm_design_char')
def _dc_saved(c, rid, user, op):
    x = db.get(c, 'plm_design_char', rid)
    upd = {}
    if x['lib'] and (op == 'create' or not x['cls']):
        lib = db.get(c, 'plm_special_char', x['lib'])
        if lib:
            upd['cls'] = lib['cls']
    if x['lo'] is not None and x['hi'] is not None:
        K.need(x['hi'] >= x['lo'], _tr('上限不能小于下限'))
    if upd:
        db.update(c, 'plm_design_char', rid, upd, raw=True)


def _fmea_of(c, product):
    t = TABLES['pfmea']
    for typ in ('dfmea', 'pfmea'):
        r = db.rows(c, 'pfmea', t.c.product == product, t.c.fmea_type == typ, t.c.status != 'obsolete', order=t.c.id.desc(), limit=1)
        if r:
            return r[0]
    return None


@action('plm_design_char', 'to_fmea')
def _to_fmea(c, x, body, user):
    f = _fmea_of(c, x['product'])
    if not f:
        fid = db.insert(c, 'pfmea', {'title': _tr('{m} DFMEA', m=K.mat_label(c, x['product'])), 'product': x['product'], 'fmea_type': 'dfmea', 'status': 'draft', 'method': 'ap',
                                     'rev': 'A', 'fmea_date': K.today(), 'owner': K.who(user)})
        f = db.get(c, 'pfmea', fid)
    rt = TABLES['pfmea_row']
    cls = x['cls'] if x['cls'] in ('CC', 'SC') else 'none'
    old = db.rows(c, 'pfmea_row', rt.c.pfmea == f['id'], rt.c.product_char == x['name'], limit=1)
    vals = {'product_char': x['name'], 'char': x['name'], 'special': cls, 'lo': x['lo'], 'hi': x['hi'], 'unit': x['unit'], 'process': x['process']}
    if old:
        db.update(c, 'pfmea_row', old[0]['id'], vals, raw=True)
    else:
        n = len(db.rows(c, 'pfmea_row', rt.c.pfmea == f['id']))
        db.insert(c, 'pfmea_row', {**vals, 'pfmea': f['id'], 'seq': (n + 1) * 10, 'function': x['name'], 'failure_mode': _tr('{n} 超出 {lo} ~ {hi}', n=x['name'], lo=x['lo'], hi=x['hi']),
                                   'severity': 9 if cls == 'CC' else 7 if cls == 'SC' else 5, 'occurrence': 3, 'detection': 4, 'action_status': 'open'}, raw=True)
    db.update(c, 'plm_design_char', x['id'], {'pfmea': f['id']}, raw=True)
    return {'msg': _tr('已推到 {t} {c}', t=f['fmea_type'].upper(), c=f['code'])}


def sync(c, x):
    ct, cp = TABLES['cp_item'], TABLES['control_plan']
    q = sa.select(sa.func.count()).select_from(ct.join(cp, cp.c.id == ct.c.plan)).where((cp.c.product == x['product']) & (ct.c.product_char == x['name']))
    in_cp = bool(c.execute(q).scalar())
    f = _fmea_of(c, x['product'])
    in_f = None
    if f:
        rt = TABLES['pfmea_row']
        in_f = f['id'] if db.rows(c, 'pfmea_row', rt.c.pfmea == f['id'], rt.c.product_char == x['name'], limit=1) else None
    db.update(c, 'plm_design_char', x['id'], {'in_cp': in_cp, 'pfmea': in_f or x['pfmea']}, raw=True)
    return in_f, in_cp


@action('plm_design_char', 'sync')
def _sync(c, x, body, user):
    in_f, in_cp = sync(c, x)
    gaps = ([] if in_f else [_tr('FMEA 里没有')]) + ([] if in_cp else [_tr('控制计划里没有')])
    return {'msg': _tr('已核对：') + (_tr('；').join(gaps) if gaps else _tr('FMEA 和控制计划都覆盖了'))}


# ───────────────────────── 工序资源 ─────────────────────────
@on_save('plm_op_resource')
def _res_saved(c, rid, user, op):
    r = db.get(c, 'plm_op_resource', rid)
    ref = {'equipment': 'equipment', 'tooling': 'tooling', 'gauge': 'gauge', 'tool': 'tool', 'box': 'box'}.get(r['rtype'])
    if ref:
        K.need(r[ref], _tr('资源类型是“{t}”，请选具体的资源', t=r['rtype']))
    if r['route_step'] and not r['process']:
        db.update(c, 'plm_op_resource', rid, {'process': (db.get(c, 'route_step', r['route_step']) or {}).get('process')}, raw=True)


# ───────────────────────── 开模申请 / 模具成本 / 试模 ─────────────────────────
@on_save('plm_mold_request')
def _mr_saved(c, rid, user, op):
    if op == 'create':
        db.update(c, 'plm_mold_request', rid, {'applicant': K.who(user)}, raw=True)


@action('plm_mold_request', 'submit')
def _mr_submit(c, r, body, user):
    db.update(c, 'plm_mold_request', r['id'], {'status': 'submitted'}, raw=True)
    K.notify(c, _tr('开模申请待审批：{c}', c=r['code']), K.mat_label(c, r['product']), role='manager', link='/e/plm_mold_request')
    return {'msg': _tr('已提交')}


@action('plm_mold_request', 'approve')
def _mr_approve(c, r, body, user):
    db.update(c, 'plm_mold_request', r['id'], {'status': 'approved'}, raw=True)
    return {'msg': _tr('已批准，可以建模具台账')}


@action('plm_mold_request', 'reject')
def _mr_reject(c, r, body, user):
    db.update(c, 'plm_mold_request', r['id'], {'status': 'rejected', 'remark': ((r['remark'] or '') + _tr('\n驳回：{r}', r=body.get('reason') or '')).strip()}, raw=True)
    return {'msg': _tr('已驳回')}


@action('plm_mold_request', 'to_tooling')
def _mr_tooling(c, r, body, user):
    m = db.get(c, 'material', r['product']) or {}
    t = TABLES['tooling']
    base = 'MJ-' + (m.get('code') or str(r['product']))
    code, i = base, 1
    while db.rows(c, 'tooling', t.c.code == code, limit=1):
        i += 1
        code = f'{base}-{i:02d}'
    tid = db.insert(c, 'tooling', {'code': code, 'name': _tr('{m} 新模具', m=m.get('name') or ''), 'ttype': r['ttype'], 'product': r['product'], 'cavities': r['cavities'] or 1,
                                   'life_shots': r['life_shots'], 'shots': 0, 'status': 'accepting', 'tooling_type': r['tooling_type'], 'brand': r['maker'],
                                   'remark': _tr('开模申请 {c}', c=r['code'])}, raw=True)
    db.update(c, 'plm_mold_request', r['id'], {'status': 'done', 'tooling': tid}, raw=True)
    if not db.rows(c, 'plm_mold_cost', request=r['id'], limit=1):
        db.insert(c, 'plm_mold_cost', {'tooling': tid, 'request': r['id'], 'plan_shots': r['life_shots'], 'budget': r['budget']})
    return {'msg': _tr('已建模具台账 {c}（待验收），并建了模具成本单', c=code), 'id': tid}


def cost_calc(c, mc):
    tot = sum(float(mc[k] or 0) for k in ('design', 'material', 'machining', 'trial', 'modify', 'other'))
    budget = mc['budget']
    if budget is None and mc['request']:
        budget = (db.get(c, 'plm_mold_request', mc['request']) or {}).get('budget')
    shots = mc['plan_shots']
    if not shots and mc['tooling']:
        tl = db.get(c, 'tooling', mc['tooling']) or {}
        shots = (tl.get('life_shots') or 0) * (tl.get('cavities') or 1) or None
    db.update(c, 'plm_mold_cost', mc['id'], {'total': K.r2(tot), 'per_piece': K.r4(tot / shots) if shots else None, 'budget': budget, 'plan_shots': shots,
                                             'variance': K.r2(tot - budget) if budget else None}, raw=True)


@on_save('plm_mold_cost')
def _mc_saved(c, rid, user, op):
    cost_calc(c, db.get(c, 'plm_mold_cost', rid))


def _trial_refresh(c, tid):
    t = db.get(c, 'plm_mold_trial', tid)
    it = TABLES['plm_mold_issue']
    n = len(db.rows(c, 'plm_mold_issue', it.c.trial == tid, it.c.status != 'closed'))
    y = K.r2(t['ok_qty'] / t['sample_qty'] * 100) if t['sample_qty'] else None
    db.update(c, 'plm_mold_trial', tid, {'issues_open': n, 'yield_pct': y}, raw=True)
    return db.get(c, 'plm_mold_trial', tid)


@on_save('plm_mold_trial')
def _tr_saved(c, rid, user, op):
    t = _trial_refresh(c, rid)
    if t['sample_qty'] is not None and t['ok_qty'] is not None:
        K.need(t['ok_qty'] <= t['sample_qty'], _tr('合格数不能大于样件数'))


@on_save('plm_mold_issue')
def _mi_saved(c, rid, user, op):
    _trial_refresh(c, db.get(c, 'plm_mold_issue', rid)['trial'])


@action('plm_mold_issue', 'close')
def _mi_close(c, i, body, user):
    db.update(c, 'plm_mold_issue', i['id'], {'status': 'closed'}, raw=True)
    _trial_refresh(c, i['trial'])
    return {'msg': _tr('已关闭')}


@action('plm_mold_trial', 'accept')
def _tr_accept(c, t, body, user):
    t = _trial_refresh(c, t['id'])
    cond = str(body.get('conditional') or '').lower() in ('1', 'true', 'yes')
    it = TABLES['plm_mold_issue']
    major = db.rows(c, 'plm_mold_issue', it.c.trial == t['id'], it.c.status != 'closed', it.c.severity == 'major')
    K.need(not major, _tr('还有 {n} 个严重问题没关，不能验收', n=len(major)), 409)
    K.need(cond or not t['issues_open'], _tr('还有 {n} 个问题没关：关完再验收，或选“有条件接收”', n=t['issues_open']), 409)
    db.update(c, 'plm_mold_trial', t['id'], {'result': 'conditional' if cond else 'pass', 'accepted_by': K.who(user),
                                             'remark': ((t['remark'] or '') + ('\n' + body['note'] if body.get('note') else '')).strip()}, raw=True)
    tl = db.get(c, 'tooling', t['tooling'])
    if tl and tl.get('status') == 'accepting':
        db.update(c, 'tooling', tl['id'], {'status': 'available', 'std_cycle_s': t['cycle_s'] or tl.get('std_cycle_s')}, raw=True)
    return {'msg': _tr('试模验收通过') if not cond else _tr('有条件接收'), 'tooling_status': 'available'}


@action('plm_mold_trial', 'reject')
def _tr_reject(c, t, body, user):
    db.update(c, 'plm_mold_trial', t['id'], {'result': 'fail', 'remark': ((t['remark'] or '') + ('\n' + body['note'] if body.get('note') else '')).strip()}, raw=True)
    return {'msg': _tr('判不通过：整改后再试一轮')}


@action('plm_mold_trial', 'next_round')
def _tr_next(c, t, body, user):
    nid = db.insert(c, 'plm_mold_trial', {'tooling': t['tooling'], 'round': (t['round'] or 1) + 1, 'equipment': t['equipment'], 'params': t['params'], 'result': 'pending',
                                          'trial_date': K.today()})
    it = TABLES['plm_mold_issue']
    n = 0
    for i in db.rows(c, 'plm_mold_issue', it.c.trial == t['id'], it.c.status != 'closed'):
        db.insert(c, 'plm_mold_issue', {k: i[k] for k in ('seq', 'issue', 'defect', 'severity', 'cause', 'action', 'owner', 'due', 'status')} | {'trial': nid}, raw=True)
        n += 1
    _trial_refresh(c, nid)
    return {'msg': _tr('已建第 {r} 轮试模（带过去 {n} 个未关问题）', r=(t['round'] or 1) + 1, n=n), 'id': nid}


def trial_summary(c, tooling_id):
    t = TABLES['plm_mold_trial']
    rows = db.rows(c, 'plm_mold_trial', t.c.tooling == tooling_id, order=t.c.round)
    return [{'round': r['round'], 'date': str(r['trial_date'] or ''), 'yield': r['yield_pct'], 'result': r['result'], 'open': r['issues_open']} for r in rows]
