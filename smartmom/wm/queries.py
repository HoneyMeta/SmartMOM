"""查询与报表快照上的动作（数据是快照，动作落到业务单据 / 底层库存上再刷新快照）：
在途差异 / 催货、释放软预留、临期冻结、批次正向追溯 / 打印批次标签、特殊库存货主对账 / 寄售消耗结算。"""
from collections import defaultdict

import sqlalchemy as sa

from .. import crud, db
from ..crud import action
from ..i18n import _tr
from ..schema import TABLES
from . import common as K, stockops as S

SALES_RD = ('sales', 'misc_out', 'outsource_issue', 'purchase_return')


# ───────────────────────── 在途 ─────────────────────────
@action('wm_transit', 'diff')
def _transit_diff(c, r, body, user):
    """登记在途差异：调拨在途走调拨单的“在途损耗”（出在途仓、记损耗、进度转差异）；采购 / 销售在途只记差异。"""
    q = K.num(body.get('qty'))
    K.need(0 < q <= float(r['qty_transit'] or 0) + 1e-9, _tr('差异数量要在 0 和在途数量 {t:g} 之间', t=float(r['qty_transit'] or 0)))
    resp = body.get('resp') or r.get('resp') or 'carrier'
    if r.get('transfer'):
        h = db.get(c, 'wm_transfer', r['transfer'])
        ln = db.get(c, 'wm_transfer_line', r['transfer_line']) if r.get('transfer_line') else None
        res = crud.run_action(c, 'wm_transfer', h, 'loss', {'qty': q, 'reason': body.get('reason') or '', 'line': ln and ln.get('seq')}, user)
        db.update(c, 'wm_transit', r['id'], {'resp': resp}, raw=True)
        return res
    left = K.r4(float(r['qty_transit'] or 0) - q)
    db.update(c, 'wm_transit', r['id'], {'qty_loss': K.r4(float(r['qty_loss'] or 0) + q), 'qty_transit': max(0.0, left), 'resp': resp,
                                         'progress': 'diff' if left <= 1e-9 else r['progress'], 'remark': (body.get('reason') or r.get('remark') or '')[:190] or None}, raw=True)
    return {'msg': _tr('已登记在途差异 {q:g}', q=q)}


@action('wm_transit', 'chase')
def _transit_chase(c, r, body, user):
    """催货提醒：站内通知调入仓（和调出方），记最近催货时间。"""
    title = _tr('催货：{code} {m} 在途 {q:g}', code=r.get('src_code') or r['code'], m=K.mat_label(c, r['material']), q=float(r['qty_transit'] or 0))
    note = body.get('note') or _tr('已超期 {d} 天，请承运商 / 调出方尽快送达', d=int(r.get('overdue_days') or 0))
    K.notify(c, title, note, role='warehouse', link='/e/wm_transit', level='warn')
    db.update(c, 'wm_transit', r['id'], {'chased_at': K.now()}, raw=True)
    return {'msg': _tr('已发出催货提醒')}


# ───────────────────────── 可用库存 ─────────────────────────
@action('wm_avail', 'release_soft')
def _release_soft(c, r, body, user):
    """释放软预留：把这个物料的销售预留（客户与销售主题的 sd_reserve）释放掉。默认只释放已过预留到期日的，选“全部”释放全部。"""
    K.need('sd_reserve' in TABLES, _tr('没有启用销售预留（客户与销售），没有软预留可释放'))
    t = TABLES['sd_reserve']
    conds = [t.c.material == r['material'], t.c.status == 'active']
    if (body.get('scope') or 'expired') != 'all':
        conds.append(t.c.expires.isnot(None) & (t.c.expires < K.today()))
    fn = crud.ACTIONS.get(('sd_reserve', 'release'))
    n, q = 0, 0.0
    for x in db.rows(c, 'sd_reserve', *conds):
        if fn:
            crud.run_action(c, 'sd_reserve', x, 'release', {}, user, fn)
        else:
            db.update(c, 'sd_reserve', x['id'], {'status': 'released'}, raw=True)
        n += 1
        q += float(x['qty'] or 0) - float(x.get('qty_used') or 0)
    K.need(n, _tr('没有可释放的软预留（只释放已过预留到期日的；要全部释放请选“全部”）'))
    from .reports import refresh_avail
    refresh_avail(c, r['material'])
    return {'msg': _tr('已释放 {n} 条软预留，共 {q:g}', n=n, q=q)}


# ───────────────────────── 效期 ─────────────────────────
@action('wm_expiry', 'freeze')
def _exp_freeze(c, r, body, user):
    """冻结该批次：开一张库存冻结单（批次范围、到期冻结）并生效——良品转冻结、同时开质量冻结单（lot_hold）。"""
    from .docs import _freeze_on
    fid = db.insert(c, 'wm_freeze', {'doc_date': K.today(), 'frz_type': 'expiry', 'warehouse': r['warehouse'], 'scope_type': 'lot', 'material': r['material'],
                                     'lot': r['lot'], 'reason': (body.get('reason') or _tr('临期冻结'))[:190]})
    h = db.get(c, 'wm_freeze', fid)
    _freeze_on(c, h, {}, user)
    h = db.get(c, 'wm_freeze', fid)
    for x in db.rows(c, 'wm_expiry', lot=r['lot'], material=r['material']):
        db.update(c, 'wm_expiry', x['id'], {'frozen': True, 'freeze_code': h['code']}, raw=True)
    return {'msg': _tr('已开冻结单 {code}，冻结 {q:g}', code=h['code'], q=float(h.get('qty') or 0)), 'id': fid, 'code': h['code']}


# ───────────────────────── 批次台账 ─────────────────────────
def forward_trace(c, material, lot):
    """正向追溯：批次的入库来源 → 出库去向（按单据汇总）→ 领用它的工单 → 下游成品批次 → 下游批次的发货去向。"""
    from .reports import _down_lots
    t = TABLES['stock_txn']
    rd = {x['id']: x['code'] for x in db.rows(c, 'wm_rd_type')}
    ins, outs = defaultdict(float), defaultdict(float)
    for x in c.execute(sa.select(t).where((t.c.material == material) & (t.c.lot == lot)).order_by(t.c.id)).mappings():
        key = (x['ref_doc'] or '-', x['reason'] or '', K.wh_label(c, x['warehouse']))
        if x['ttype'] == 'in':
            ins[key] += float(x['qty'] or 0)
        elif x['ttype'] == 'out':
            outs[key] += float(x['qty'] or 0)
    mi = TABLES['material_issue']
    wos = sorted({x[0] for x in c.execute(sa.select(mi.c.work_order).where((mi.c.lot == lot) & mi.c.work_order.isnot(None))).all()})
    down = _down_lots(c, lot)
    ship = defaultdict(float)
    if down:
        for x in c.execute(sa.select(t).where(t.c.lot.in_(down) & (t.c.ttype == 'out'))).mappings():
            if rd.get(x['wm_rd']) in SALES_RD or not x['wm_rd']:
                ship[(x['lot'], x['ref_doc'] or '-', x['reason'] or '')] += float(x['qty'] or 0)
    out = [_tr('批次 {lot}（{m}）正向追溯', lot=lot, m=K.mat_label(c, material)), '', _tr('一、入库来源')]
    out += [f'  {d}  {w}  {r}  +{q:g}' for (d, r, w), q in ins.items()] or ['  -']
    out += ['', _tr('二、出库去向')]
    out += [f'  {d}  {w}  {r}  -{q:g}' for (d, r, w), q in outs.items()] or ['  -']
    out += ['', _tr('三、领用它的工单')]
    out += ['  ' + ', '.join(K.code_of(c, 'work_order', w) or str(w) for w in wos)] if wos else ['  -']
    out += ['', _tr('四、下游成品批次')]
    out += ['  ' + ', '.join(down)] if down else ['  -']
    out += ['', _tr('五、下游批次发货去向')]
    out += [f'  {lt}  {d}  {r}  -{q:g}' for (lt, d, r), q in ship.items()] or ['  -']
    return '\n'.join(out), down


@action('wm_lot_ledger', 'trace')
def _lot_trace(c, r, body, user):
    text, down = forward_trace(c, r['material'], r['lot'])
    db.update(c, 'wm_lot_ledger', r['id'], {'traced': True, 'down_n': len(down), 'down_lots': ','.join(down)[:190] or None}, raw=True)
    return {'text': text}


@action('wm_lot_ledger', 'print_label')
def _lot_label(c, r, body, user):
    n = max(1, int(K.num(body.get('copies'), 1)))
    return {'msg': _tr('打印页已生成'), 'url': f"/api/wm/print/lots?ids={r['id']}&copies={n}"}


# ───────────────────────── 特殊库存 ─────────────────────────
@action('wm_special', 'recon')
def _recon(c, r, body, user):
    """发起货主对账：登记对方账面数量，算差异，记对账日并排下次对账日（每月）；有差异通知仓库。"""
    K.need(body.get('their_qty') not in (None, ''), _tr('请填对方账面数量'))
    their = K.num(body.get('their_qty'))
    diff = K.r4(float(r['qty'] or 0) - their)
    st = 'ok' if abs(diff) < 1e-6 else 'diff'
    db.update(c, 'wm_special', r['id'], {'their_qty': their, 'diff_qty': diff, 'recon_status': st, 'last_recon': K.today(),
                                         'next_recon': K.add_days(K.today(), 30)}, raw=True)
    if st == 'diff':
        K.notify(c, _tr('货主对账有差异：{o} {m} 差 {d:g}', o=r.get('owner_name') or r.get('owner_code') or '', m=K.mat_label(c, r['material']), d=diff),
                 body.get('note') or '', role='warehouse', link='/e/wm_special?tab=diff', level='warn')
    return {'msg': _tr('账账相符') if st == 'ok' else _tr('存在差异 {d:g}，已通知仓库核对', d=diff)}


@action('wm_special', 'consume_settle')
def _consume_settle(c, r, body, user):
    """寄售消耗结算：本期消耗的寄售库存转为本方所有（货主 寄售 → 自有，按库位 / 批次先进先出），按结算单价算结算金额，
    通知财务据此登记采购发票（采购发票挂收货单，这里不自动建票）。"""
    q = K.num(body.get('qty'))
    K.need(q > 0, _tr('请填本期消耗数量'))
    K.need(q <= float(r['qty'] or 0) + 1e-9, _tr('消耗数量不能超过寄售现存 {h:g}', h=float(r['qty'] or 0)))
    price = K.num(body.get('price')) or K.unit_cost(c, r['material'])
    t = TABLES['wm_stock_owner']
    left = q
    ref = _tr('寄售结算')
    for o in db.rows(c, 'wm_stock_owner', t.c.owner_type == 'consign', t.c.material == r['material'], t.c.owner == r.get('owner_code'), order=t.c.id):
        if left <= 1e-9:
            break
        take = min(left, float(o['qty'] or 0))
        if take <= 1e-9:
            continue
        S.change_owner(c, o['material'], o['warehouse'], o['location'], o['lot'], 'consign', o['owner'], 'own', None, take, ref=ref, who=K.who(user))
        left -= take
    done = K.r4(q - left)
    K.need(done > 1e-9, _tr('没有找到这个货主的寄售库存'))
    amt = K.r2(done * price)
    db.update(c, 'wm_special', r['id'], {'qty': K.r4(float(r['qty'] or 0) - done), 'amount': K.r2((float(r['qty'] or 0) - done) * float(r.get('unit_cost') or price))}, raw=True)
    K.notify(c, _tr('寄售消耗结算：{o} {m} {q:g} × {p:g} = {a:g}', o=r.get('owner_name') or r.get('owner_code') or '', m=K.mat_label(c, r['material']), q=done, p=price, a=amt),
             _tr('请按结算金额登记采购发票'), role='finance', link='/e/ap_invoice')
    return {'msg': _tr('已结算 {q:g}，金额 {a:g}，已通知财务登记采购发票', q=done, a=amt)}
