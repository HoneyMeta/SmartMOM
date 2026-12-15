"""核心流程补齐：
生产：完工 → 生产入库送检（工单动作，开成品检验单）→ 生成生产入库单（工单动作，带出 完工 − 已入库 的数量）→ 提交 / 审核 / 确认入库；
      策略“生产入库前须有合格的成品检验”开着时没有合格的成品检验不能确认入库（misc.policy_guard）。
质量：在库品质确认单（到期复检 / 超期 / 质量怀疑）：送检（开检验单、批次冻结待检）→ 检验员判定 → 品质确认（合格：解冻，超期复检按保质期方案延长效期；
      不合格：保持冻结并登记不合格品）。
"""
from datetime import timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..i18n import _tr
from ..schema import TABLES
from .common import now, today, who


def _received(c, wo_id) -> float:
    h, ln = TABLES['wm_prod_in'], TABLES['wm_prod_in_line']
    q = c.execute(sa.select(sa.func.coalesce(sa.func.sum(ln.c.qty), 0)).select_from(ln.join(h, h.c.id == ln.c.doc))
                  .where((h.c.work_order == wo_id) & h.c.status.notin_(('void',)))).scalar()
    return float(q or 0)


@action('work_order', 'fqc')
def _wo_fqc(c, wo, body, user):
    if wo['status'] not in ('in_progress', 'completed'):
        raise HTTPException(409, _tr('工单还没开工，不能送检'))
    open_ = db.rows(c, 'insp_record', work_order=wo['id'], itype='FQC', result='pending', limit=1)
    if open_:
        return {'msg': _tr('已有待检的成品检验单 {c}', c=open_[0]['code']), 'id': open_[0]['id']}
    qty = max(0.0, float(wo.get('qty_done') or 0) - _received(c, wo['id']))
    rid = db.insert(c, 'insp_record', {'itype': 'FQC', 'work_order': wo['id'], 'lot': wo['code'], 'lot_qty': int(qty) or None, 'qty_sample': int(min(qty, 5)) or 1,
                                       'qty_ng': 0, 'result': 'pending', 'time': now(), 'source': 'manual', 'source_doc': wo['code'], 'station': _tr('生产入库检验'),
                                       'remark': _tr('生产入库送检：{w} 待入库 {q:g}', w=wo['code'], q=qty)}, raw=True)
    return {'msg': _tr('已送检，成品检验单 {c}', c=db.get(c, 'insp_record', rid)['code']), 'id': rid}


def _fg_warehouse(c, wo):
    mat = db.get(c, 'material', wo['product']) or {}
    for key in ('default_wh', 'wm_default_wh'):
        if mat.get(key):
            return mat[key]
    wh = db.rows(c, 'warehouse', TABLES['warehouse'].c.wtype == 'fg', limit=1) or db.rows(c, 'warehouse', limit=1)
    return wh[0]['id'] if wh else None


@action('work_order', 'to_prod_in')
def _wo_prod_in(c, wo, body, user):
    if wo['status'] not in ('in_progress', 'completed'):
        raise HTTPException(409, _tr('工单还没开工，不能入库'))
    qty = round(float(wo.get('qty_done') or 0) - _received(c, wo['id']), 4)
    if qty <= 0:
        raise HTTPException(409, _tr('完工数已全部入库'))
    wh = _fg_warehouse(c, wo)
    if not wh:
        raise HTTPException(400, _tr('没有仓库'))
    from ..schema import BY_NAME
    dtype = next(iter(next(f for f in BY_NAME['wm_prod_in'].fields if f.name == 'doc_type').enum))
    hid = db.insert(c, 'wm_prod_in', {'doc_type': dtype, 'doc_date': today(), 'warehouse': wh, 'work_order': wo['id'], 'remark': _tr('由工单 {w} 生成', w=wo['code'])})
    db.insert(c, 'wm_prod_in_line', {'doc': hid, 'seq': 10, 'material': wo['product'], 'qty': qty, 'warehouse': wh, 'state': 'good'})
    from ..wm import docs as WD
    WD.recalc(c, 'wm_prod_in', hid)
    return {'msg': _tr('已生成生产入库单 {c}（{q:g}），提交审核后确认入库', c=db.get(c, 'wm_prod_in', hid)['code'], q=qty), 'id': hid}


# ───────────────────────── 在库品质确认 ─────────────────────────
@action('bp_stock_qc', 'send')
def _sq_send(c, r, body, user):
    if not r.get('lot'):
        raise HTTPException(400, _tr('请填写批次'))
    iid = db.insert(c, 'insp_record', {'itype': 'IQC', 'lot': r['lot'], 'qty_sample': 1, 'qty_ng': 0, 'result': 'pending', 'time': now(), 'source': 'manual',
                                       'source_doc': r['code'], 'station': _tr('在库检验'), 'remark': _tr('在库品质确认 {c}', c=r['code'])}, raw=True)
    hold = None
    if not db.get(c, 'lot_hold', lot=r['lot'], status='hold'):
        from ..services.gates import _after_hold
        hold = db.insert(c, 'lot_hold', {'lot': r['lot'], 'material': r['material'], 'reason': _tr('在库品质确认 {c} 待检', c=r['code'])}, raw=True)
        _after_hold(c, hold, user)
    db.update(c, 'bp_stock_qc', r['id'], {'status': 'inspecting', 'insp_record': iid, 'hold': hold, 'sent_by': who(user), 'sent_at': now()}, raw=True)
    return {'msg': _tr('已送检，检验单 {c}；批次已冻结待检', c=db.get(c, 'insp_record', iid)['code'])}


@action('bp_stock_qc', 'confirm')
def _sq_confirm(c, r, body, user):
    rec = db.get(c, 'insp_record', r['insp_record']) if r.get('insp_record') else None
    res = (rec or {}).get('result')
    if res not in ('OK', 'NG'):
        raise HTTPException(409, _tr('检验单还没判定'))
    upd = {'confirmed_by': who(user), 'confirmed_at': now()}
    hold = db.get(c, 'lot_hold', r['hold']) if r.get('hold') else None
    if res == 'OK':
        if hold and hold['status'] == 'hold':
            from ..services.gates import _hold_release
            _hold_release(c, hold, {'note': _tr('在库品质确认合格')}, user)
        upd['status'] = 'ok'
        lot = db.get(c, 'mat_lot', lot=r['lot'])
        mat = db.get(c, 'material', r['material']) or {}
        if r['reason'] in ('recheck', 'expired') and mat.get('bp_shelf'):
            from .quality import recheck_extend
            times = int(r.get('times') or 1)
            ext = recheck_extend(c, mat['bp_shelf'], times)
            if ext < 0:
                raise HTTPException(409, _tr('超过保质期方案允许的复检次数，不能再延期'))
            if ext and lot:
                new = max(lot['expiry'] or today(), today()) + timedelta(days=ext)
                db.update(c, 'mat_lot', lot['id'], {'expiry': new, 'status': 'ok'}, raw=True)
                upd.update({'new_expiry': new, 'status': 'extended'})
    else:
        nid = db.insert(c, 'ncr', {'lot': r['lot'], 'material': r['material'], 'qty': int(r.get('qty') or 1), 'station': _tr('在库检验'), 'found_at': now(),
                                   'found_by': who(user), 'source': 'manual', 'status': 'open', 'disposition': 'pending',
                                   'root_cause': _tr('在库品质确认 {c} 不合格', c=r['code'])})
        upd.update({'status': 'ng', 'ncr': nid})
    db.update(c, 'bp_stock_qc', r['id'], upd, raw=True)
    return {'msg': {'ok': _tr('合格，已解冻'), 'extended': _tr('合格，已解冻并延长效期'), 'ng': _tr('不合格：批次保持冻结，已登记不合格品')}[upd['status']]}
