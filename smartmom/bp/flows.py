"""核心流程补齐：
生产：完工 → 生产入库送检（工单动作，开成品检验单）→ 生成生产入库单（工单动作，带出 完工 − 立库已直接入库 − 已入库 的数量；完工见 completed_qty）
      → 提交 / 审核 / 确认入库；
      立库入库事件已经直接记进库存的件（services/warehouse.device_stocked）不再做生产入库：过账时超出 完工 − 立库已直接入库 的拦下（prod_in_device_check）；
      策略“生产入库前须有合格的成品检验”开着时：工单有没关闭的不合格品单、合格的成品检验累计数量不够入库累计，都不能确认入库（misc.prod_in_check）。
质量：在库品质确认单（到期复检 / 超期 / 质量怀疑）：送检（开检验单、批次冻结待检）→ 检验员判定 → 品质确认（合格：解冻，超期复检按保质期方案延长效期；
      不合格：保持冻结并登记不合格品）。
"""
from datetime import timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action, view
from ..i18n import _tr
from ..schema import TABLES
from ..services.warehouse import device_stocked
from .common import now, today, who


def _received(c, wo_id) -> float:
    h, ln = TABLES['wm_prod_in'], TABLES['wm_prod_in_line']
    q = c.execute(sa.select(sa.func.coalesce(sa.func.sum(ln.c.qty), 0)).select_from(ln.join(h, h.c.id == ln.c.doc))
                  .where((h.c.work_order == wo_id) & h.c.status.notin_(('void',)))).scalar()
    return float(q or 0)


def completed_qty(c, wo) -> float:
    """工单的完工数 = max(工单“完工”, 最后一道工序的合格累计)。
    工单“完工”只有设备数据会加（立库入库事件、压铸机自动报工）；人工 / 扫码 / 手机 / 工位终端报工只记到工序上，不加工单完工。
    取两个数里大的，不相加：设备线的末道（入库）自动报工和入库事件记的是同一批件，相加会算两遍。"""
    ops = db.rows(c, 'wo_op', order=TABLES['wo_op'].c.seq.desc(), limit=1, work_order=wo['id'])
    last = float(ops[0]['qty_good'] or 0) if ops else 0.0
    return max(float(wo.get('qty_done') or 0), last)


@view('material', 'work_products', '生产工单')
def work_products(t):
    """工单选产品时只列半成品和成品（在搜索、分页之前筛）；采购、领料和以前的工单不受影响。"""
    return t.c.mtype.in_(('semi', 'fg'))


@view('work_order', 'finished', '生产完成 / 已完工')
def work_finished(t):
    """工单关单页：已完工的，加上人工报工做满计划数、还没有关单的（列表上显示“生产完成”，状态仍是生产中）。口径同 progress_labels。"""
    ot = TABLES['wo_op']
    last = sa.select(ot.c.qty_good).where(ot.c.work_order == t.c.id).order_by(ot.c.seq.desc(), ot.c.id.desc()).limit(1).scalar_subquery()
    return sa.or_(t.c.status == 'completed', t.c.status.in_(('released', 'in_progress')) & (t.c.qty > 0) & sa.or_(t.c.qty_done >= t.c.qty, last >= t.c.qty))


def progress_labels(c, entity, items):
    """crud.LABEL_HOOKS：工单列表、详情、看板、驾驶舱的“完工”和生产入库同一个口径（completed_qty）——人工、扫码、终端报工的工单取最后一道工序的合格累计。
    只改查询结果，库里的设备计数不动。production_complete = 数量已经做够、工单还没关。"""
    if entity != 'work_order' or not items:
        return
    ot = TABLES['wo_op']
    rows = [w for w in items if w.get('id') and 'qty_done' in w]
    for i in range(0, len(rows), 400):
        part = rows[i:i + 400]
        rank = sa.func.row_number().over(partition_by=ot.c.work_order, order_by=(ot.c.seq.desc(), ot.c.id.desc()))
        q = sa.select(ot.c.work_order, ot.c.qty_good, rank.label('pos')).where(ot.c.work_order.in_([w['id'] for w in part])).subquery()
        last = dict(c.execute(sa.select(q.c.work_order, q.c.qty_good).where(q.c.pos == 1)).all())
        for w in part:
            w['qty_done'] = max(w.get('qty_done') or 0, last.get(w['id']) or 0)
            w['production_complete'] = bool(w.get('qty') and w['qty_done'] >= w['qty'] and w.get('status') in ('released', 'in_progress'))


def prod_in_device_check(c, h, ls, user=None):
    """生产入库单过账前（wm.docs.PRE_POST，同一事务：单据页、手机、收货作业扫码过账、助手过账都走这里）：
    工单有立库入库事件直接记进库存的件时，生产入库累计（已确认入库的 + 这一单，只算工单产品的明细行）不能超过 完工 − 立库已直接入库，
    超出的拦下并写明数字。不是“只入剩下的”：入库单的数量、批次、序列号、成本都按单据走，过账时悄悄改数量会和单据、检验对不上账。
    没有立库直接入库的工单（人工报工、压铸）不查。"""
    wo = db.get(c, 'work_order', h['work_order']) if h.get('work_order') else None
    dev = device_stocked(c, wo)
    if dev <= 0:
        return
    mine = lambda m: not wo['product'] or m == wo['product']          # noqa: E731
    this = sum(float(x.get('qty') or 0) for x in ls if mine(x.get('material')))
    if this <= 0:
        return
    hd, ln = TABLES['wm_prod_in'], TABLES['wm_prod_in_line']
    q = c.execute(sa.select(ln.c.material, ln.c.qty).select_from(ln.join(hd, hd.c.id == ln.c.doc))
                  .where((hd.c.work_order == wo['id']) & (hd.c.exec_status == 'done') & (hd.c.id != h['id']))).all()
    got = sum(float(x[1] or 0) for x in q if mine(x[0]))
    done = completed_qty(c, wo)
    room = max(0.0, done - dev)
    if got + this > room + 1e-9:
        raise HTTPException(409, _tr('不能入库：工单 {w} 完工 {c:g} 件，其中 {d:g} 件已由立库入库事件直接入了库（库存已加），生产入库最多 {r:g} 件；'
                                     '已确认入库 {a:g} 件，这一单 {b:g} 件，超出 {x:g} 件。立库已入库的件不用再做生产入库',
                                     w=wo['code'], c=done, d=dev, r=room, a=got, b=this, x=got + this - room))


@action('work_order', 'fqc')
def _wo_fqc(c, wo, body, user):
    if wo['status'] not in ('in_progress', 'completed'):
        raise HTTPException(409, _tr('工单还没开工，不能送检'))
    open_ = db.rows(c, 'insp_record', work_order=wo['id'], itype='FQC', result='pending', limit=1)
    if open_:
        return {'msg': _tr('已有待检的成品检验单 {c}', c=open_[0]['code']), 'id': open_[0]['id']}
    qty = max(0.0, completed_qty(c, wo) - device_stocked(c, wo) - _received(c, wo['id']))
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
    done, dev = completed_qty(c, wo), device_stocked(c, wo)
    qty = round(done - dev - _received(c, wo['id']), 4)
    if qty <= 0:
        if done <= 0:
            raise HTTPException(409, _tr('还没有完工数：最后一道工序还没有合格品'))
        if dev > 0:
            raise HTTPException(409, _tr('完工 {c:g} 件都已入库：其中 {d:g} 件由立库入库事件直接入了库，其余在生产入库单上', c=done, d=dev))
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
