"""委外单据：用料清单（订单级 BOM）、发料 / 补料 / 退料、委外入库（回货检验 → 入库 → 按用料清单倒冲组件）、不良品处置、委外退货、返工委外、
委外订单变更，以及委外单本身补的动作（生成用料清单 / 齐套分析 / 生成进度单）和资格校验。"""
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..db import clock
from ..i18n import _tr
from . import common as K

ON_SAVE: dict = {}          # 实体 → fn(c, id, user, op)


def on_save(*ents):
    def deco(fn):
        for e in ents:
            ON_SAVE.setdefault(e, []).append(fn)
        return fn
    return deco


def _st(r, *ok, what=None):
    if r['status'] not in ok:
        raise HTTPException(400, _tr('当前状态不能{w}', w=what or _tr('这样操作')))


# ───────────────────────── 委外单（已有实体补的行为） ─────────────────────────
@on_save('outsource_order')
def _order_saved(c, rid, user, op):
    o = db.get(c, 'outsource_order', rid)
    modes = [x.strip() for x in K.p(c, 'os_modes').split(',') if x.strip()]
    if o.get('mode') and o['mode'] not in modes:
        raise HTTPException(400, _tr('委外模式“{m}”没有启用（委外设置 › 委外模式）', m=_tr({'issue': '发料委外', 'buyout': '买断委外', 'direct': '直发委外', 'oper': '工序委外'}.get(o['mode'], o['mode']))))
    chk = K.p(c, 'os_qualify_check')
    if chk != 'off' and op == 'create':
        ok, msg = K.qualified(c, o['material'], o.get('supplier_id') or K.supplier_id(c, o['supplier']), o.get('process'))
        if not ok:
            if chk == 'block':
                raise HTTPException(400, msg)
            K.notify(c, _tr('委外资格提醒：{code}', code=o['code']), msg, role='planner', link='/e/os_qualify', level='warn')


@action('outsource_order', 'make_bom')
def _make_bom(c, o, body, user):
    have = K.by_order(c, 'os_bom', o['id'])
    if have:
        return {'msg': _tr('已有用料清单 {c}', c=have[0]['code']), 'id': have[0]['id']}
    bid = db.insert(c, 'os_bom', {'order': o['id'], 'product': o['material'], 'qty': o['qty'], 'process': o.get('process'), 'supplier': o['supplier'],
                                  'doc_date': K.today()})
    n = copy_std(c, db.get(c, 'os_bom', bid))
    return {'msg': _tr('已生成用料清单（{n} 个组件）', n=n), 'id': bid}


@action('outsource_order', 'kit')
def _order_kit(c, o, body, user):
    from . import track
    k = track.run_kit(c, [o['id']])
    if not k:
        return {'msg': _tr('这张委外单没有用料清单，不需要齐套')}
    r = db.get(c, 'os_kit', k[0])
    return {'msg': _tr('{s}：可开工 {n:g} 套，缺料 {m} 件', s=_tr({'ok': '已齐套', 'partial': '部分齐套', 'short': '缺料'}[r['kit_status']]), n=r['kit_sets'] or 0,
                       m=r['short_count'] or 0), 'id': k[0]}


@action('outsource_order', 'track')
def _order_track(c, o, body, user):
    from . import track
    pid = track.ensure_progress(c, o)
    return {'msg': _tr('进度单 {c}', c=db.get(c, 'os_progress', pid)['code']), 'id': pid}


# ───────────────────────── 用料清单 ─────────────────────────
def _need_of(c, qty, unit_qty, loss):
    base = (qty or 0) * (unit_qty or 0)
    return K.r4(base * (1 + (loss or 0) / 100) if K.p(c, 'os_need_formula') == 'with_loss' else base)


def copy_std(c, b):
    """从标准 BOM 复制组件（已有已发数量的清单不覆盖）。返回组件数。"""
    old = K.lines(c, 'os_bom_line', 'bom', b['id'])
    if any((x['qty_issued'] or 0) > 0 for x in old):
        raise HTTPException(409, _tr('已经发过料，不能重新复制标准 BOM（用“重算应发数量”）'))
    for x in old:
        db.delete(c, 'os_bom_line', x['id'])
    q = db.rows(c, 'os_qualify', material=b['product'])
    loss = (q[0]['std_loss_pct'] if q and q[0]['std_loss_pct'] is not None else 0.5)
    mode = 'issue' if K.p(c, 'os_bf_point') == 'issue' else 'backflush'
    n = 0
    for i, ln in enumerate(db.rows(c, 'bom', product=b['product']), 1):
        db.insert(c, 'os_bom_line', {'bom': b['id'], 'seq': i, 'material': ln['component'], 'unit_qty': ln['qty'], 'loss_pct': loss, 'issue_mode': mode, 'supply': 'ours'})
        n += 1
    recalc_bom(c, b['id'])
    return n


def recalc_bom(c, bid):
    b = db.get(c, 'os_bom', bid)
    o = db.get(c, 'outsource_order', b['order'])
    qty = b['qty'] or (o or {}).get('qty') or 0
    ls = K.lines(c, 'os_bom_line', 'bom', bid)
    tot = {'need': 0.0, 'issued': 0.0, 'amount': 0.0}
    full = some = 0
    ours = [x for x in ls if x['supply'] != 'supplier']
    for x in ls:
        need = _need_of(c, qty, x['unit_qty'], x['loss_pct']) if x['supply'] != 'supplier' else 0
        cost = K.std_cost(c, x['material'])
        pend = max(0.0, need - (x['qty_issued'] or 0))
        db.update(c, 'os_bom_line', x['id'], {'qty_need': need, 'qty_pending': K.r4(pend), 'std_cost': cost, 'amount': K.r2(need * cost)}, raw=True)
        tot['need'] += need
        tot['issued'] += x['qty_issued'] or 0
        tot['amount'] += need * cost
        if x['supply'] != 'supplier':
            if (x['qty_issued'] or 0) + 1e-9 >= need:
                full += 1
            elif (x['qty_issued'] or 0) > 0:
                some += 1
    kit = 'ok' if ours and full == len(ours) else ('partial' if full or some else 'short') if ours else 'ok'
    bf = b['bf_status'] or 'wait'
    if ours and all((x['qty_bf'] or 0) > 0 for x in ours):
        bf = 'done' if bf == 'wait' else bf
    db.update(c, 'os_bom', bid, {'line_count': len(ls), 'n_ours': len(ours), 'n_supplier': len(ls) - len(ours),
                                 'n_backflush': sum(1 for x in ls if x['issue_mode'] == 'backflush'), 'need_total': K.r4(tot['need']),
                                 'issued_total': K.r4(tot['issued']), 'amount': K.r2(tot['amount']), 'kit_status': kit, 'bf_status': bf}, raw=True)
    return kit


@on_save('os_bom')
def _bom_saved(c, rid, user, op):
    b = db.get(c, 'os_bom', rid)
    o = K.order_of(c, b['order'])
    vals = {}
    if not b['product']:
        vals['product'] = o['material']
    if not b['qty']:
        vals['qty'] = o['qty']
    if b['supplier'] != o['supplier']:
        vals['supplier'] = o['supplier']
    if not b['process'] and o.get('process'):
        vals['process'] = o['process']
    if vals:
        db.update(c, 'os_bom', rid, vals, raw=True)
    if op == 'create' and not K.lines(c, 'os_bom_line', 'bom', rid):
        copy_std(c, db.get(c, 'os_bom', rid))
    else:
        recalc_bom(c, rid)


@on_save('os_bom_line')
def _bom_line_saved(c, rid, user, op):
    recalc_bom(c, db.get(c, 'os_bom_line', rid)['bom'])


@action('os_bom', 'copy_std')
def _bom_copy(c, b, body, user):
    _st(b, 'draft', what=_tr('复制标准 BOM'))
    return {'msg': _tr('已从标准 BOM 复制 {n} 个组件', n=copy_std(c, b))}


@action('os_bom', 'recalc')
def _bom_recalc(c, b, body, user):
    kit = recalc_bom(c, b['id'])
    return {'msg': _tr('已重算应发数量（{k}）', k=_tr({'ok': '已齐套', 'partial': '部分齐套', 'short': '缺料'}[kit]))}


@action('os_bom', 'approve')
def _bom_approve(c, b, body, user):
    _st(b, 'draft', what=_tr('审核'))
    K.need(K.lines(c, 'os_bom_line', 'bom', b['id']), _tr('用料清单没有组件'))
    db.update(c, 'os_bom', b['id'], {'status': 'approved'}, raw=True)
    return {'msg': _tr('已审核')}


@action('os_bom', 'void')
def _bom_void(c, b, body, user):
    K.need(not any((x['qty_issued'] or 0) > 0 for x in K.lines(c, 'os_bom_line', 'bom', b['id'])), _tr('已经发过料，不能作废'))
    db.update(c, 'os_bom', b['id'], {'status': 'void'}, raw=True)
    return {'msg': _tr('已作废')}


def bom_of(c, oid):
    """委外单当前有效的用料清单（没有 = None）。"""
    bs = [b for b in K.by_order(c, 'os_bom', oid) if b['status'] != 'void']
    return bs[0] if bs else None


# ───────────────────────── 发料 / 补料 / 退料 ─────────────────────────
def _issue_totals(c, iid):
    ls = K.lines(c, 'os_issue_line', 'issue', iid)
    for x in ls:
        cost = x['std_cost'] or K.std_cost(c, x['material'])
        db.update(c, 'os_issue_line', x['id'], {'std_cost': cost, 'amount': K.r2((x['qty'] or 0) * cost)}, raw=True)
    ls = K.lines(c, 'os_issue_line', 'issue', iid)
    db.update(c, 'os_issue', iid, {'line_count': len(ls), 'qty_total': K.r4(sum(x['qty'] or 0 for x in ls)), 'amount': K.r2(sum(x['amount'] or 0 for x in ls)),
                                   'deduct_amount': K.r2(sum(x['deduct_amount'] or 0 for x in ls))}, raw=True)


def fill_from_bom(c, iss, kit_sets=None):
    """按用料清单带出待发数量（kit_sets 给了 = 按可开工套数发）。返回行数。"""
    b = bom_of(c, iss['order'])
    K.need(b, _tr('这张委外单还没有用料清单'))
    n = 0
    seq = len(K.lines(c, 'os_issue_line', 'issue', iss['id']))
    for x in K.lines(c, 'os_bom_line', 'bom', b['id']):
        if x['supply'] == 'supplier':
            continue
        q = x['qty_pending'] or 0
        if kit_sets is not None:
            q = min(q, K.r4(kit_sets * (x['unit_qty'] or 0) * (1 + (x['loss_pct'] or 0) / 100)))
        if q <= 1e-9:
            continue
        seq += 1
        db.insert(c, 'os_issue_line', {'issue': iss['id'], 'seq': seq, 'material': x['material'], 'qty': K.r4(q), 'warehouse': x['warehouse'] or iss['warehouse'],
                                       'ownership': 'ours'})
        n += 1
    _issue_totals(c, iss['id'])
    return n


@on_save('os_issue')
def _issue_saved(c, rid, user, op):
    iss = db.get(c, 'os_issue', rid)
    o = K.order_of(c, iss['order'])
    vals = {}
    if iss['supplier'] != o['supplier']:
        vals.update(supplier=o['supplier'], supplier_id=o.get('supplier_id') or K.supplier_id(c, o['supplier']))
    if not iss['issue_date']:
        vals['issue_date'] = K.today()
    if vals:
        db.update(c, 'os_issue', rid, vals, raw=True)
    if op == 'create' and iss['kind'] == 'issue' and not K.lines(c, 'os_issue_line', 'issue', rid) and bom_of(c, o['id']):
        fill_from_bom(c, db.get(c, 'os_issue', rid))
    _issue_totals(c, rid)


@on_save('os_issue_line')
def _issue_line_saved(c, rid, user, op):
    _issue_totals(c, db.get(c, 'os_issue_line', rid)['issue'])


@action('os_issue', 'from_bom')
def _issue_from_bom(c, iss, body, user):
    _st(iss, 'draft', what=_tr('带出'))
    return {'msg': _tr('已带出 {n} 行', n=fill_from_bom(c, iss))}


@action('os_issue', 'from_over')
def _issue_from_over(c, iss, body, user):
    """补料：按损耗台账的超耗量生成补料行（扣掉已经补过的）。"""
    _st(iss, 'draft', what=_tr('生成'))
    from . import ledger
    ledger.refresh_loss(c, iss['order'])
    done = {}
    for other in K.by_order(c, 'os_issue', iss['order'], kind='supplement'):
        if other['id'] != iss['id'] and other['status'] == 'posted':
            for x in K.lines(c, 'os_issue_line', 'issue', other['id']):
                done[x['material']] = done.get(x['material'], 0) + (x['qty'] or 0)
    n = 0
    for lo in K.by_order(c, 'os_loss', iss['order']):
        q = (lo['over_qty'] or 0) - done.get(lo['component'], 0)
        if q <= 1e-9:
            continue
        n += 1
        ded = K.r2(q * (lo['std_cost'] or 0)) if iss['deduct'] else 0
        db.insert(c, 'os_issue_line', {'issue': iss['id'], 'seq': n, 'material': lo['component'], 'qty': K.r4(q), 'qty_over': K.r4(q), 'warehouse': iss['warehouse'],
                                       'deduct_amount': ded, 'ownership': 'ours'})
    db.update(c, 'os_issue', iss['id'], {'kind': 'supplement'}, raw=True)
    _issue_totals(c, iss['id'])
    return {'msg': _tr('按超耗生成 {n} 行补料', n=n) if n else _tr('没有超耗，不需要补料')}


@action('os_issue', 'approve')
def _issue_approve(c, iss, body, user):
    _st(iss, 'draft', what=_tr('审核'))
    K.need(K.lines(c, 'os_issue_line', 'issue', iss['id']), _tr('没有明细'))
    if iss['kind'] == 'supplement':
        K.need(iss['receipt'] and iss['resp'], _tr('补料要关联来源回货单并填责任判定'))
    db.update(c, 'os_issue', iss['id'], {'status': 'approved', 'approved_by': K.who(user)}, raw=True)
    return {'msg': _tr('已审核')}


@action('os_issue', 'post')
def _issue_post(c, iss, body, user):
    _st(iss, 'approved', what=_tr('过账'))
    o = K.order_of(c, iss['order'])
    b = bom_of(c, o['id'])
    bl = {x['material']: x for x in K.lines(c, 'os_bom_line', 'bom', b['id'])} if b else {}
    consume_now = K.p(c, 'os_bf_point') == 'issue'
    for x in K.lines(c, 'os_issue_line', 'issue', iss['id']):
        q = x['qty'] or 0
        if q <= 0:
            continue
        kind = iss['kind'] if iss['kind'] in ('issue', 'supplement', 'return') else 'issue'
        K.post_stock(c, o['supplier'], x['material'], kind, q, ref=iss['code'], order=o['id'], lot=x['lot'], src_wh=x['warehouse'] or iss['warehouse'], user=user)
        if x['material'] in bl:
            bx = bl[x['material']]
            sign = -1 if kind == 'return' else 1
            vals = {'qty_issued': K.r4((bx['qty_issued'] or 0) + sign * q)}
            if consume_now and kind != 'return' and bx['issue_mode'] == 'issue':
                K.post_stock(c, o['supplier'], x['material'], 'backflush', q, ref=iss['code'], order=o['id'], remark=_tr('领用发料即耗用'), user=user)
                vals['qty_bf'] = K.r4((bx['qty_bf'] or 0) + q)
            db.update(c, 'os_bom_line', bx['id'], vals, raw=True)
            bl[x['material']] = {**bx, **vals}
    if b:
        recalc_bom(c, b['id'])
    msg = _tr('已过账：{n:g} 件{k}', n=iss['qty_total'] or 0, k=_tr({'issue': '发出', 'supplement': '补发', 'return': '退回本方'}.get(iss['kind'], '')))
    if iss['kind'] == 'supplement' and iss['deduct'] and (iss['deduct_amount'] or 0) > 0:
        from . import ledger
        did = ledger.new_deduct(c, 'supplement', o, amount=iss['deduct_amount'], resp=iss['resp'] or 'supplier',
                                remark=_tr('补料 {c}：超耗补料扣款', c=iss['code']))
        msg += _tr('；已开扣款单 {c}', c=db.get(c, 'os_deduct', did)['code'])
    db.update(c, 'os_issue', iss['id'], {'status': 'posted'}, raw=True)
    if o['status'] == 'draft' and iss['kind'] == 'issue' and o.get('mode') != 'oper':
        db.update(c, 'outsource_order', o['id'], {'status': 'sent', 'sent_at': o['sent_at'] or clock.now()}, raw=True)
    return {'msg': msg}


@action('os_issue', 'void')
def _issue_void(c, iss, body, user):
    _st(iss, 'draft', 'approved', what=_tr('作废'))
    db.update(c, 'os_issue', iss['id'], {'status': 'void'}, raw=True)
    return {'msg': _tr('已作废')}


# ───────────────────────── 委外入库 ─────────────────────────
def _fee_line(c, r, x, o):
    """回货行：取价（行上填了用填的；否则价目表；再否则委外单单价）、加工费（按合格数量）。"""
    price, tax, src = x['price'], x['tax_rate'], x['price_src']
    if price in (None, ''):
        got = K.price_for(c, r['supplier_id'] or o.get('supplier_id'), x['material'], x['process'] or o.get('process'), x['qty'] or 0, r['receipt_date'])
        if got:
            price, tax, src = got
        else:
            price, src = o.get('unit_price') or 0, _tr('委外单单价')
    tax = 13 if tax in (None, '') else tax
    ok = x['qty_ok'] if x['qty_ok'] is not None else (x['qty'] or 0) - (x['qty_ng'] or 0)
    fee = K.r2(ok * (price or 0)) if K.p(c, 'os_fee_doc') == 'receipt' else 0
    return {'price': price, 'tax_rate': tax, 'price_src': src, 'qty_ok': K.r4(ok), 'fee': fee, 'fee_tax': K.r2(fee * (1 + tax / 100))}


def receipt_totals(c, rid):
    r = db.get(c, 'os_receipt', rid)
    o = K.order_of(c, r['order'])
    ls = K.lines(c, 'os_receipt_line', 'receipt', rid)
    if r['status'] in ('draft', 'inspecting'):
        for x in ls:
            db.update(c, 'os_receipt_line', x['id'], _fee_line(c, r, x, o), raw=True)
        ls = K.lines(c, 'os_receipt_line', 'receipt', rid)
        if r['fee_basis'] == 'total' and r['fee_input']:           # 录总额分摊：按数量（或金额）分摊到行
            base = sum((x['qty_ok'] or 0) if r['alloc'] == 'qty' else (x['fee'] or 0) for x in ls) or 1
            for x in ls:
                share = ((x['qty_ok'] or 0) if r['alloc'] == 'qty' else (x['fee'] or 0)) / base
                fee = K.r2(r['fee_input'] * share)
                db.update(c, 'os_receipt_line', x['id'], {'fee': fee, 'fee_tax': K.r2(fee * (1 + (x['tax_rate'] or 0) / 100)),
                                                          'price': K.r4(fee / x['qty_ok']) if x['qty_ok'] else x['price'], 'price_src': _tr('录总额分摊')}, raw=True)
            ls = K.lines(c, 'os_receipt_line', 'receipt', rid)
        sync_use(c, r, ls)
    uses = K.lines(c, 'os_receipt_use', 'receipt', rid)
    delay = K.days_between(o.get('due'), r['receipt_date'] or K.today())
    db.update(c, 'os_receipt', rid, {'line_count': len(ls), 'qty': K.r4(sum(x['qty'] or 0 for x in ls)), 'qty_ok': K.r4(sum(x['qty_ok'] or 0 for x in ls)),
                                     'qty_ng': K.r4(sum(x['qty_ng'] or 0 for x in ls)), 'fee': K.r2(sum(x['fee'] or 0 for x in ls)),
                                     'fee_tax': K.r2(sum(x['fee_tax'] or 0 for x in ls)),
                                     'bf_total': K.r4(sum((x['act_qty'] if x['act_qty'] is not None else x['std_qty']) or 0 for x in uses)),
                                     'delay_days': max(0, delay or 0)}, raw=True)


def sync_use(c, r, ls=None):
    """回货组件耗用：每个本方提供的组件一行；标准耗用 = 合格数 × 单位用量 × (1 + 标准损耗)，实际耗用默认 = (合格 + 不合格) × 单位用量 × (1 + 标准损耗)
    （不合格品也耗了料）；供应商报了实耗就用报的。"""
    b = bom_of(c, r['order'])
    if not b:
        return
    ls = ls if ls is not None else K.lines(c, 'os_receipt_line', 'receipt', r['id'])
    ok = sum(x['qty_ok'] or 0 for x in ls)
    tot = sum(x['qty'] or 0 for x in ls)
    have = {u['material']: u for u in K.lines(c, 'os_receipt_use', 'receipt', r['id'])}
    for x in K.lines(c, 'os_bom_line', 'bom', b['id']):
        if x['supply'] == 'supplier':
            continue
        f = (x['unit_qty'] or 0) * (1 + (x['loss_pct'] or 0) / 100)
        std = K.r4(ok * f)
        u = have.get(x['material'])
        if u:
            act = u['act_qty'] if u['act_qty'] is not None and u['manual'] else K.r4(tot * f)
            db.update(c, 'os_receipt_use', u['id'], {'std_qty': std, 'act_qty': act, 'diff': K.r4((act or 0) - std), 'unit_qty': x['unit_qty'], 'loss_pct': x['loss_pct']},
                      raw=True)
        else:
            act = K.r4(tot * f)
            db.insert(c, 'os_receipt_use', {'receipt': r['id'], 'material': x['material'], 'std_qty': std, 'act_qty': act, 'diff': K.r4(act - std),
                                            'unit_qty': x['unit_qty'], 'loss_pct': x['loss_pct'], 'manual': False}, raw=True)


@on_save('os_receipt')
def _receipt_saved(c, rid, user, op):
    r = db.get(c, 'os_receipt', rid)
    o = K.order_of(c, r['order'])
    vals = {}
    if r['supplier'] != o['supplier']:
        vals.update(supplier=o['supplier'], supplier_id=o.get('supplier_id') or K.supplier_id(c, o['supplier']))
    if r['mode'] != o.get('mode'):
        vals['mode'] = o.get('mode') or 'oper'
    if not r['receipt_date']:
        vals['receipt_date'] = K.today()
    if o.get('due') and r['plan_finish'] != o['due']:
        vals['plan_finish'] = o['due']
    if not r['warehouse']:
        vals['warehouse'] = o.get('warehouse') or K.own_wh(c, o['material'])
    if vals:
        db.update(c, 'os_receipt', rid, vals, raw=True)
    if op == 'create' and not K.lines(c, 'os_receipt_line', 'receipt', rid):
        left = max(0.0, (o['qty'] or 0) - (o['qty_back'] or 0))
        if o.get('mode') == 'oper':
            left = max(0.0, (o['qty_sent'] or 0) - (o['qty_back'] or 0)) or left
        if left > 0:
            db.insert(c, 'os_receipt_line', {'receipt': rid, 'seq': 1, 'material': o['material'], 'qty': left, 'qty_ok': left, 'qty_ng': 0, 'process': o.get('process'),
                                             'lot': o['code']}, raw=True)
    receipt_totals(c, rid)


@on_save('os_receipt_line')
def _receipt_line_saved(c, rid, user, op):
    row = db.get(c, 'os_receipt_line', rid)
    if row['qty_ok'] is None:
        db.update(c, 'os_receipt_line', rid, {'qty_ok': K.r4((row['qty'] or 0) - (row['qty_ng'] or 0))}, raw=True)
    receipt_totals(c, row['receipt'])


@on_save('os_receipt_use')
def _receipt_use_saved(c, rid, user, op):
    u = db.get(c, 'os_receipt_use', rid)
    if not u['manual']:
        db.update(c, 'os_receipt_use', rid, {'manual': True}, raw=True)        # 供应商报的实耗（手工填）：以后不再按数量自动覆盖
    receipt_totals(c, u['receipt'])


@action('os_receipt', 'inspect')
def _receipt_inspect(c, r, body, user):
    _st(r, 'draft', what=_tr('转检验'))
    receipt_totals(c, r['id'])
    r = db.get(c, 'os_receipt', r['id'])
    lot = int(r['qty'] or 0)
    K.need(lot > 0, _tr('回货数量要大于 0'))
    n, plan_txt = lot, ''
    try:
        from ..qms_ext.sampling import aql_plan
        pl = aql_plan(lot, K.p(c, 'os_insp_aql'))
        n, plan_txt = pl['n'], _tr('GB/T 2828.1 字码 {l}，n={n}，Ac={a}，Re={re}', l=pl['letter'], n=pl['n'], a=pl['ac'], re=pl['re'])
    except Exception:   # noqa: BLE001 —— 没有质量包 / 查不到方案：全检
        pass
    o = K.order_of(c, r['order'])
    rec = db.insert(c, 'insp_record', {'itype': 'IQC', 'work_order': o.get('work_order'), 'lot': r['code'], 'station': _tr('委外回货 {s}', s=r['supplier']), 'qty_sample': int(n),
                                       'qty_ng': 0, 'result': 'pending', 'inspector': (user or {}).get('employee'), 'time': clock.now(), 'source': 'manual',
                                       'remark': _tr('委外回货检验 {c}', c=r['code']) + ((' · ' + plan_txt) if plan_txt else '')}, raw=True)
    db.update(c, 'os_receipt', r['id'], {'status': 'inspecting', 'insp_status': 'inspecting', 'insp_record': rec}, raw=True)
    return {'msg': _tr('已生成回货检验单（样本 {n}）', n=n) + ((' · ' + plan_txt) if plan_txt else ''), 'id': rec}


@action('os_receipt', 'judge')
def _receipt_judge(c, r, body, user):
    _st(r, 'inspecting', what=_tr('判定'))
    res = body.get('result') or 'ok'
    K.need(res in ('ok', 'concession', 'ng'), _tr('检验结论只能是合格 / 让步接收 / 不合格'))
    ls = K.lines(c, 'os_receipt_line', 'receipt', r['id'])
    ng = K.num(body.get('qty_ng'), None)
    if res == 'ng' and ng is None:
        ng = sum(x['qty'] or 0 for x in ls)
    if ng is not None:
        left = ng
        for x in ls:
            q = min(left, x['qty'] or 0)
            db.update(c, 'os_receipt_line', x['id'], {'qty_ng': K.r4(q), 'qty_ok': K.r4((x['qty'] or 0) - q)}, raw=True)
            left -= q
    for x in K.lines(c, 'os_receipt_line', 'receipt', r['id']):
        db.update(c, 'os_receipt_line', x['id'], {'insp_result': res if not (x['qty_ng'] or 0) or res != 'ok' else 'ng'}, raw=True)
    receipt_totals(c, r['id'])
    r2_ = db.get(c, 'os_receipt', r['id'])
    if r['insp_record']:
        db.update(c, 'insp_record', r['insp_record'], {'result': 'OK' if res in ('ok', 'concession') and not (r2_['qty_ng'] or 0) else 'NG', 'qty_ng': int(r2_['qty_ng'] or 0),
                                                       'remark': ((db.get(c, 'insp_record', r['insp_record']) or {}).get('remark') or '') + (
                                                           (' · ' + str(body['remark'])) if body.get('remark') else '')}, raw=True)
    db.update(c, 'os_receipt', r['id'], {'insp_status': res}, raw=True)
    return {'msg': _tr('检验结论已登记：合格 {a:g}，不合格 {b:g}', a=r2_['qty_ok'] or 0, b=r2_['qty_ng'] or 0)}


@action('os_receipt', 'post')
def _receipt_post(c, r, body, user):
    """确认入库：合格（含让步）入库；不合格转不良品处置；按回货组件耗用倒冲供应商库存；回写委外单 / 用料清单 / 退货单；刷新损耗台账和进度。"""
    from ..services.exec_outsource import os_warehouse
    from ..services.warehouse import move
    _st(r, 'draft', 'inspecting', what=_tr('入库'))
    if K.p(c, 'os_insp_required') == '1':
        K.need(r['insp_status'] in ('ok', 'concession', 'ng'), _tr('还没有检验结论，先“转回货检验”并登记结论（委外参数可以关掉这个要求）'))
    receipt_totals(c, r['id'])
    r = db.get(c, 'os_receipt', r['id'])
    o = K.order_of(c, r['order'])
    K.need((r['qty'] or 0) > 0, _tr('回货数量要大于 0'))
    left = (o['qty'] or 0) * 1.0001 - (o['qty_back'] or 0)
    mode = o.get('mode') or 'oper'
    if not r['os_return']:
        K.need(r['qty'] <= left + 1e-9, _tr('回货 {q:g} 超过委外单未回数量 {l:g}', q=r['qty'], l=max(0, (o['qty'] or 0) - (o['qty_back'] or 0))))
        if mode == 'oper':
            K.need(r['qty'] <= (o['qty_sent'] or 0) - (o['qty_back'] or 0) + 1e-9,
                   _tr('工序委外：回货 {q:g} 超过在供应商处的数量 {l:g}（先“发出”）', q=r['qty'], l=max(0, (o['qty_sent'] or 0) - (o['qty_back'] or 0))))
    w = K.who(user)
    osw = os_warehouse(c, o['supplier'])
    for x in K.lines(c, 'os_receipt_line', 'receipt', r['id']):
        ok = x['qty_ok'] or 0
        wh = x['warehouse'] or r['warehouse']
        if ok > 0:
            if mode == 'oper':
                move(c, 'transfer', x['material'], ok, osw, to_wh=wh, lot=x['lot'], ref=r['code'], who=w, reason=_tr('委外回货入库 {s}', s=r['supplier']))
            else:
                move(c, 'in', x['material'], ok, wh, lot=x['lot'], ref=r['code'], who=w, reason=_tr('委外回货入库 {s}', s=r['supplier']))
        db.update(c, 'os_receipt_line', x['id'], {'qty_in': ok}, raw=True)
    # 倒冲
    bf_state = 'wait'
    b = bom_of(c, o['id'])
    if b and mode in ('issue', 'direct') and K.p(c, 'os_bf_point') == 'receipt':
        bl = {x['material']: x for x in K.lines(c, 'os_bom_line', 'bom', b['id'])}
        basis = K.p(c, 'os_bf_basis')
        bf_state = 'done'
        for u in K.lines(c, 'os_receipt_use', 'receipt', r['id']):
            q = (u['act_qty'] if basis == 'actual' and u['act_qty'] is not None else u['std_qty']) or 0
            bx = bl.get(u['material'])
            if q <= 0 or (bx and bx['issue_mode'] != 'backflush'):
                continue
            bal = K.post_stock(c, o['supplier'], u['material'], 'backflush', q, ref=r['code'], order=o['id'], user=user)
            if bal is not None and bal < -1e-6:
                bf_state = 'diff'
            if bx:
                db.update(c, 'os_bom_line', bx['id'], {'qty_bf': K.r4((bx['qty_bf'] or 0) + q)}, raw=True)
        db.update(c, 'os_bom', b['id'], {'bf_status': bf_state}, raw=True)
        recalc_bom(c, b['id'])
    # 不合格 → 不良品处置（+ NCR）
    did = None
    if (r['qty_ng'] or 0) > 0:
        ln = K.lines(c, 'os_receipt_line', 'receipt', r['id'])[0]
        ncr = db.insert(c, 'ncr', {'lot': r['code'], 'work_order': o.get('work_order'), 'material': ln['material'], 'qty': int(r['qty_ng']),
                                   'station': _tr('委外 {s}', s=r['supplier']), 'found_at': clock.now(), 'found_by': w, 'source': 'manual', 'disposition': 'pending',
                                   'status': 'open', 'root_cause': _tr('委外回货检验不合格（{s}）', s=r['supplier'])}, raw=True)
        did = db.insert(c, 'os_dispose', {'receipt': r['id'], 'order': o['id'], 'qty_ng': r['qty_ng'], 'found_date': K.today(), 'dispose_date': K.today(), 'ncr': ncr,
                                          'insp_record': r['insp_record'], 'material': ln['material'], 'lot': ln['lot'] or r['code']})
        _dispose_saved(c, did, user, 'create')
    # 回写委外单
    vals = {'qty_back': K.r4((o['qty_back'] or 0) + (0 if r['os_return'] else r['qty'])), 'qty_ok': K.r4((o['qty_ok'] or 0) + (r['qty_ok'] or 0)),
            'received_at': clock.now(), 'bf_status': bf_state if b else o.get('bf_status')}
    if not r['os_return']:
        vals['status'] = 'received' if vals['qty_back'] >= (o['qty'] or 0) - 1e-9 else 'partial'
        if o['status'] == 'draft' and mode != 'oper':
            vals['sent_at'] = o['sent_at'] or clock.now()
    db.update(c, 'outsource_order', o['id'], vals, raw=True)
    if r['os_return']:
        rt = db.get(c, 'os_return', r['os_return'])
        if rt:
            back = K.r4((rt['qty_back'] or 0) + (r['qty'] or 0))
            db.update(c, 'os_return', rt['id'], {'qty_back': back, 'qty_open': K.r4(max(0, (rt['qty_return'] or 0) - back)), 'actual_date': K.today(),
                                                 'status': 'closed' if back + 1e-9 >= (rt['qty_return'] or 0) else rt['status']}, raw=True)
    db.update(c, 'os_receipt', r['id'], {'status': 'posted', 'bf_status': bf_state}, raw=True)
    from . import ledger, track
    judge = ledger.refresh_loss(c, o['id'])
    db.update(c, 'os_receipt', r['id'], {'loss_judge': judge}, raw=True)
    track.on_receipt(c, o['id'])
    msg = _tr('已入库 {a:g}（不合格 {b:g}）', a=r['qty_ok'] or 0, b=r['qty_ng'] or 0)
    if b and mode in ('issue', 'direct'):
        msg += _tr('；组件已倒冲') if bf_state == 'done' else _tr('；倒冲有差异（供应商库存不够，请对账）') if bf_state == 'diff' else ''
    if did:
        msg += _tr('；不合格转处置单 {c}', c=db.get(c, 'os_dispose', did)['code'])
    if judge == 'over':
        msg += _tr('；有组件超标准损耗，见损耗台账')
    return {'msg': msg}


@action('os_receipt', 'void')
def _receipt_void(c, r, body, user):
    _st(r, 'draft', 'inspecting', what=_tr('作废'))
    db.update(c, 'os_receipt', r['id'], {'status': 'void'}, raw=True)
    return {'msg': _tr('已作废')}


# ───────────────────────── 不良品处置 ─────────────────────────
def _comp_cost(c, oid):
    b = bom_of(c, oid)
    if not b:
        return 0.0
    return K.r4(sum((x['unit_qty'] or 0) * K.std_cost(c, x['material']) for x in K.lines(c, 'os_bom_line', 'bom', b['id']) if x['supply'] != 'supplier'))


def _bear(amount, bearer, ratio=50):
    if bearer == 'supplier':
        return amount, 0.0
    if bearer == 'shared':
        return K.r2(amount * (100 - ratio) / 100), K.r2(amount * ratio / 100)
    if bearer == 'ours':
        return 0.0, amount
    return 0.0, 0.0


def dispose_totals(c, did):
    d = db.get(c, 'os_dispose', did)
    ls = K.lines(c, 'os_dispose_line', 'dispose', did)
    for x in ls:
        price = x['price'] if x['price'] not in (None, '') else K.r4((d['unit_price'] or 0) + (d['comp_cost'] or 0))
        amt = K.r2((x['qty'] or 0) * (price or 0)) if x['method'] in ('scrap', 'return', 'rework') else 0.0
        sb, ob = _bear(amt, x['bearer'])
        vals = {'price': price, 'amount': amt}
        if x['supplier_bear'] in (None, '') or x['progress'] == 'wait':
            vals.update(supplier_bear=sb, our_bear=ob)
        db.update(c, 'os_dispose_line', x['id'], vals, raw=True)
    ls = K.lines(c, 'os_dispose_line', 'dispose', did)
    by = {}
    for x in ls:
        by[x['method']] = by.get(x['method'], 0) + (x['qty'] or 0)
    db.update(c, 'os_dispose', did, {'qty_rework': K.r4(by.get('rework', 0)), 'qty_return': K.r4(by.get('return', 0)),
                                     'qty_concession': K.r4(by.get('concession', 0) + by.get('sort', 0)), 'qty_scrap': K.r4(by.get('scrap', 0)),
                                     'loss_total': K.r2(sum(x['amount'] or 0 for x in ls)), 'claim': K.r2(sum(x['supplier_bear'] or 0 for x in ls)),
                                     'our_loss': K.r2(sum(x['our_bear'] or 0 for x in ls)),
                                     'ng_rate': K.r2((d['qty_ng'] or 0) / d['qty_batch'] * 100) if d['qty_batch'] else None}, raw=True)


@on_save('os_dispose')
def _dispose_saved(c, rid, user, op):
    d = db.get(c, 'os_dispose', rid)
    vals = {}
    r = db.get(c, 'os_receipt', d['receipt']) if d['receipt'] else None
    oid = d['order'] or (r or {}).get('order')
    o = db.get(c, 'outsource_order', oid) if oid else None
    if o:
        vals.update(order=o['id'], supplier=o['supplier'])
        if d['unit_price'] in (None, ''):
            rl = K.lines(c, 'os_receipt_line', 'receipt', r['id']) if r else []
            vals['unit_price'] = (rl[0]['price'] if rl else None) or o.get('unit_price') or 0
        if d['comp_cost'] in (None, ''):
            vals['comp_cost'] = _comp_cost(c, o['id'])
        if not d['material']:
            vals['material'] = o['material']
    if r:
        vals.setdefault('insp_record', d['insp_record'] or r['insp_record'])
        if d['qty_batch'] in (None, ''):
            vals['qty_batch'] = r['qty']
    if vals:
        db.update(c, 'os_dispose', rid, vals, raw=True)
    if op == 'create' and not K.lines(c, 'os_dispose_line', 'dispose', rid) and (d['qty_ng'] or 0) > 0:
        db.insert(c, 'os_dispose_line', {'dispose': rid, 'seq': 1, 'method': 'return', 'qty': d['qty_ng'], 'resp': 'supplier', 'bearer': 'supplier', 'progress': 'wait'}, raw=True)
    dispose_totals(c, rid)


@on_save('os_dispose_line')
def _dispose_line_saved(c, rid, user, op):
    dispose_totals(c, db.get(c, 'os_dispose_line', rid)['dispose'])


@action('os_dispose', 'execute')
def _dispose_execute(c, d, body, user):
    from ..services.exec_outsource import os_warehouse
    from ..services.warehouse import move
    _st(d, 'draft', what=_tr('执行'))
    ls = K.lines(c, 'os_dispose_line', 'dispose', d['id'])
    K.need(ls, _tr('请先填处置分配明细'))
    tot = sum(x['qty'] or 0 for x in ls)
    K.need(abs(tot - (d['qty_ng'] or 0)) < 1e-6, _tr('处置数量合计 {a:g} 要等于不合格数量 {b:g}', a=tot, b=d['qty_ng'] or 0))
    o = K.order_of(c, d['order'])
    r = db.get(c, 'os_receipt', d['receipt']) if d['receipt'] else None
    wh = (r or {}).get('warehouse') or o.get('warehouse') or K.own_wh(c, d['material'])
    mode = o.get('mode') or 'oper'
    osw = os_warehouse(c, o['supplier'])
    w = K.who(user)
    pushed = []
    for x in ls:
        q = x['qty'] or 0
        res = {'progress': 'done', 'done_date': K.today()}
        if x['method'] in ('concession', 'sort'):
            if mode == 'oper':
                move(c, 'transfer', d['material'], q, osw, to_wh=wh, lot=d['lot'], ref=d['code'], who=w, reason=_tr('委外不良让步接收'))
            else:
                move(c, 'in', d['material'], q, wh, lot=d['lot'], ref=d['code'], who=w, reason=_tr('委外不良让步接收'))
            db.update(c, 'outsource_order', o['id'], {'qty_ok': K.r4((db.get(c, 'outsource_order', o['id'])['qty_ok'] or 0) + q)}, raw=True)
            if r:
                rl = K.lines(c, 'os_receipt_line', 'receipt', r['id'])
                if rl:
                    db.update(c, 'os_receipt_line', rl[0]['id'], {'qty_in': K.r4((rl[0]['qty_in'] or 0) + q), 'qty_ok': K.r4((rl[0]['qty_ok'] or 0) + q)}, raw=True)
            res['dest'] = (db.get(c, 'warehouse', wh) or {}).get('code')
        elif x['method'] == 'scrap':
            if mode == 'oper':
                move(c, 'out', d['material'], q, osw, lot=d['lot'], ref=d['code'], who=w, reason=_tr('委外不良报废'))
            db.update(c, 'outsource_order', o['id'], {'qty_scrap': K.r4((db.get(c, 'outsource_order', o['id'])['qty_scrap'] or 0) + q)}, raw=True)
            if (x['supplier_bear'] or 0) > 0:
                from . import ledger
                did = ledger.new_deduct(c, 'dispose', o, amount=x['supplier_bear'], resp=x['resp'], remark=_tr('处置单 {c} 报废索赔', c=d['code']))
                res['pushed'] = db.get(c, 'os_deduct', did)['code']
        elif x['method'] == 'return':
            rid = db.insert(c, 'os_return', {'return_date': K.today(), 'method': 'rework_back', 'resp': x['resp'], 'order': o['id'], 'receipt': d['receipt'],
                                             'insp_record': d['insp_record'], 'dispose': d['id'], 'material': d['material'], 'defect': d['defect']})
            db.insert(c, 'os_return_line', {'ret': rid, 'seq': 1, 'material': d['material'], 'qty_ng': q, 'qty_return': q, 'defect': d['defect'],
                                            'description': (d['description'] or '')[:190], 'price': d['unit_price']}, raw=True)
            _return_saved(c, rid, user, 'create')
            res['pushed'] = db.get(c, 'os_return', rid)['code']
        elif x['method'] == 'rework':
            fid = db.insert(c, 'os_rework', {'open_date': K.today(), 'supplier': o['supplier'], 'order': o['id'], 'dispose': d['id'], 'receipt': d['receipt'], 'lot': d['lot'],
                                             'material': d['material'], 'process': o.get('process'), 'qty': q, 'warehouse': wh, 'resp': x['resp'], 'bearer': x['bearer'],
                                             'orig_price': d['unit_price'], 'plan_start': K.today(), 'plan_finish': K.add_days(None, 3)})
            _rework_saved(c, fid, user, 'create')
            res['pushed'] = db.get(c, 'os_rework', fid)['code']
        if res.get('pushed'):
            pushed.append(res['pushed'])
        db.update(c, 'os_dispose_line', x['id'], res, raw=True)
    main = max(ls, key=lambda x: x['qty'] or 0)['method']
    if d['ncr']:
        db.update(c, 'ncr', d['ncr'], {'disposition': {'concession': 'concession', 'sort': 'concession', 'scrap': 'scrap', 'return': 'return', 'rework': 'rework'}[main],
                                       'status': 'closed', 'closed_at': clock.now()}, raw=True)
    db.update(c, 'os_dispose', d['id'], {'status': 'done'}, raw=True)
    return {'msg': _tr('已执行处置') + ((_tr('，下推：') + ', '.join(pushed)) if pushed else '')}


@action('os_dispose', 'open_scar')
def _dispose_scar(c, d, body, user):
    if d['scar']:
        return {'msg': _tr('已有 SCAR {c}', c=(db.get(c, 'scar', d['scar']) or {}).get('code'))}
    sid = db.insert(c, 'scar', {'supplier': d['supplier'] or '', 'material': d['material'], 'ncr': d['ncr'], 'qty': int(d['qty_ng'] or 0), 'issued': K.today(),
                                'due': K.add_days(None, 7), 'status': 'issued',
                                'problem': _tr('委外回货不良：{n:g} 件，{t}', n=d['qty_ng'] or 0, t=d['description'] or '')})
    db.update(c, 'os_dispose', d['id'], {'scar': sid}, raw=True)
    return {'msg': _tr('已开 SCAR {c}', c=db.get(c, 'scar', sid)['code']), 'id': sid}


@action('os_dispose', 'void')
def _dispose_void(c, d, body, user):
    _st(d, 'draft', what=_tr('作废'))
    db.update(c, 'os_dispose', d['id'], {'status': 'void'}, raw=True)
    return {'msg': _tr('已作废')}


# ───────────────────────── 委外退货 ─────────────────────────
def return_totals(c, rid):
    rt = db.get(c, 'os_return', rid)
    ls = K.lines(c, 'os_return_line', 'ret', rid)
    for x in ls:
        qr = x['qty_return'] if x['qty_return'] is not None else x['qty_ng']
        db.update(c, 'os_return_line', x['id'], {'qty_return': qr, 'fee_cut': K.r2((qr or 0) * (x['price'] or 0))}, raw=True)
    ls = K.lines(c, 'os_return_line', 'ret', rid)
    qret = sum(x['qty_return'] or 0 for x in ls)
    db.update(c, 'os_return', rid, {'qty_ng': K.r4(sum(x['qty_ng'] or 0 for x in ls)), 'qty_return': K.r4(qret),
                                    'qty_open': K.r4(max(0, qret - (rt['qty_back'] or 0))) if rt['method'] in ('rework_back', 'exchange') else 0,
                                    'fee_cut': K.r2(sum(x['fee_cut'] or 0 for x in ls)),
                                    'claim_total': K.r2(max(rt['claim_total'] or 0, sum(x['deduct'] or 0 for x in ls)))}, raw=True)


@on_save('os_return')
def _return_saved(c, rid, user, op):
    rt = db.get(c, 'os_return', rid)
    r = db.get(c, 'os_receipt', rt['receipt']) if rt['receipt'] else None
    oid = rt['order'] or (r or {}).get('order')
    vals = {}
    if oid:
        o = K.order_of(c, oid)
        vals.update(order=oid, supplier=o['supplier'], supplier_id=o.get('supplier_id') or K.supplier_id(c, o['supplier']))
        if not rt['material']:
            vals['material'] = o['material']
    if r and not rt['insp_record']:
        vals['insp_record'] = r['insp_record']
    if not rt['return_date']:
        vals['return_date'] = K.today()
    if vals:
        db.update(c, 'os_return', rid, vals, raw=True)
    return_totals(c, rid)


@on_save('os_return_line')
def _return_line_saved(c, rid, user, op):
    return_totals(c, db.get(c, 'os_return_line', rid)['ret'])


@action('os_return', 'approve')
def _return_approve(c, rt, body, user):
    _st(rt, 'draft', what=_tr('审核'))
    K.need(K.lines(c, 'os_return_line', 'ret', rt['id']), _tr('没有退货明细'))
    db.update(c, 'os_return', rt['id'], {'status': 'approved'}, raw=True)
    return {'msg': _tr('已审核')}


@action('os_return', 'ship')
def _return_ship(c, rt, body, user):
    _st(rt, 'approved', what=_tr('退货出库'))
    vals = {'status': 'shipped'}
    if rt['method'] in ('refund', 'scrap_claim'):
        vals['status'] = 'closed'
    if not rt['promise_date'] and rt['method'] in ('rework_back', 'exchange'):
        vals['promise_date'] = K.add_days(None, 5)
    db.update(c, 'os_return', rt['id'], vals, raw=True)
    msg = _tr('已退出 {n:g} 件', n=rt['qty_return'] or 0)
    if rt['method'] in ('rework_back', 'exchange'):
        msg += _tr('；返回的货用“委外入库”收（来源退货单选这张）')
    return {'msg': msg}


@action('os_return', 'claim')
def _return_claim(c, rt, body, user):
    amt = K.num(body.get('amount'))
    K.need(amt > 0, _tr('索赔金额要大于 0'))
    o = K.order_of(c, rt['order'])
    from . import ledger
    did = ledger.new_deduct(c, 'return', o, amount=amt, resp=rt['resp'] or 'supplier', remark=body.get('reason') or _tr('退货单 {c} 索赔', c=rt['code']))
    db.update(c, 'os_return', rt['id'], {'claim_total': K.r2((rt['claim_total'] or 0) + amt), 'settle_deduct': True}, raw=True)
    return {'msg': _tr('已登记索赔 {a:,.2f}，扣款单 {c}（复核后在结算扣回）', a=amt, c=db.get(c, 'os_deduct', did)['code'])}


@action('os_return', 'close')
def _return_close(c, rt, body, user):
    db.update(c, 'os_return', rt['id'], {'status': 'closed'}, raw=True)
    return {'msg': _tr('已关闭')}


@action('os_return', 'void')
def _return_void(c, rt, body, user):
    _st(rt, 'draft', 'approved', what=_tr('作废'))
    db.update(c, 'os_return', rt['id'], {'status': 'void'}, raw=True)
    return {'msg': _tr('已作废')}


# ───────────────────────── 返工委外 ─────────────────────────
def rework_calc(c, fid):
    f = db.get(c, 'os_rework', fid)
    price = K.r4((f['orig_price'] or 0) * (f['coef'] if f['coef'] not in (None, '') else 1))
    fee = K.r2(price * (f['qty_ok'] or 0))
    ratio = {'ours': 100, 'supplier': 0, 'shared': f['our_ratio'] or 50, 'third': 0}.get(f['bearer'] or 'supplier', 0)
    vals = {'rework_price': price, 'rework_fee': fee, 'our_payable': K.r2(fee * ratio / 100), 'qty_open': K.r4(max(0, (f['qty'] or 0) - (f['qty_back'] or 0))),
            'ok_rate': K.r2((f['qty_ok'] or 0) / f['qty_back'] * 100) if f['qty_back'] else None}
    if f['plan_finish'] and (f['act_finish'] or K.today()) > f['plan_finish']:
        vals['delay_days'] = ((f['act_finish'] or K.today()) - f['plan_finish']).days
    db.update(c, 'os_rework', fid, vals, raw=True)


@on_save('os_rework')
def _rework_saved(c, rid, user, op):
    f = db.get(c, 'os_rework', rid)
    vals = {}
    if f['order']:
        o = K.order_of(c, f['order'])
        vals['mode'] = o.get('mode') or 'oper'
        if f['orig_price'] in (None, ''):
            vals['orig_price'] = o.get('unit_price') or 0
    if f['supplier'] and not f['supplier_id']:
        vals['supplier_id'] = K.supplier_id(c, f['supplier'])
    if not f['open_date']:
        vals['open_date'] = K.today()
    if vals:
        db.update(c, 'os_rework', rid, vals, raw=True)
    rework_calc(c, rid)


@action('os_rework', 'release')
def _rework_release(c, f, body, user):
    _st(f, 'draft', what=_tr('下达'))
    db.update(c, 'os_rework', f['id'], {'status': 'released', 'biz_status': 'released'}, raw=True)
    return {'msg': _tr('已下达返工 {n:g} 件给 {s}', n=f['qty'] or 0, s=f['supplier'])}


@action('os_rework', 'reassign')
def _rework_reassign(c, f, body, user):
    _st(f, 'draft', 'released', what=_tr('改派'))
    sup = (body.get('supplier') or '').strip()
    K.need(sup and sup != f['supplier'], _tr('请填新的供应商'))
    vals = {'orig_supplier': f['orig_supplier'] or f['supplier'], 'supplier': sup, 'supplier_id': K.supplier_id(c, sup), 'reassigned': True,
            'reassign_reason': body.get('reason') or f['reassign_reason']}
    db.update(c, 'os_rework', f['id'], vals, raw=True)
    msg = _tr('已改派给 {s}', s=sup)
    if f['claim'] and f['order']:
        o = K.order_of(c, f['order'])
        from . import ledger
        amt = K.r2((f['qty'] or 0) * (f['orig_price'] or 0))
        did = ledger.new_deduct(c, 'rework', {**o, 'supplier': vals['orig_supplier'], 'supplier_id': K.supplier_id(c, vals['orig_supplier'])}, amount=amt,
                                resp='supplier', remark=_tr('返工单 {c} 改派，向原供应商索赔返工费', c=f['code']))
        msg += _tr('；已向原供应商开扣款单 {c}', c=db.get(c, 'os_deduct', did)['code'])
    return {'msg': msg}


@action('os_rework', 'receive')
def _rework_receive(c, f, body, user):
    from ..services.exec_outsource import os_warehouse
    from ..services.warehouse import move
    _st(f, 'released', what=_tr('收货'))
    ok, ng = K.num(body.get('qty_ok')), K.num(body.get('qty_ng'))
    K.need(ok + ng > 0, _tr('请填返工合格 / 二次不良数量'))
    K.need(ok + ng <= (f['qty'] or 0) - (f['qty_back'] or 0) + 1e-9, _tr('超过未回货数量 {n:g}', n=(f['qty'] or 0) - (f['qty_back'] or 0)))
    wh = f['warehouse'] or K.own_wh(c, f['material'])
    w = K.who(user)
    if ok > 0:
        if f['mode'] == 'oper':
            move(c, 'transfer', f['material'], ok, os_warehouse(c, (f['orig_supplier'] or f['supplier'])), to_wh=wh, lot=f['lot'], ref=f['code'], who=w, reason=_tr('返工委外回货'))
        else:
            move(c, 'in', f['material'], ok, wh, lot=f['lot'], ref=f['code'], who=w, reason=_tr('返工委外回货'))
    rec = db.insert(c, 'insp_record', {'itype': 'IQC', 'lot': f['code'], 'station': _tr('返工委外 {s}', s=f['supplier']), 'qty_sample': int(ok + ng), 'qty_ng': int(ng),
                                       'result': 'NG' if ng else 'OK', 'time': clock.now(), 'source': 'manual', 'remark': _tr('返工后检验 {c}', c=f['code'])}, raw=True)
    back = K.r4((f['qty_back'] or 0) + ok + ng)
    vals = {'qty_back': back, 'qty_ok': K.r4((f['qty_ok'] or 0) + ok), 'qty_ng2': K.r4((f['qty_ng2'] or 0) + ng), 'insp_record': rec,
            'insp_status': 'ok' if not ng else ('ng' if not ok else 'concession'), 'back_status': 'full' if back + 1e-9 >= (f['qty'] or 0) else 'partial',
            'act_finish': K.today() if back + 1e-9 >= (f['qty'] or 0) else None}
    if back + 1e-9 >= (f['qty'] or 0):
        vals['biz_status'] = 'done'
    db.update(c, 'os_rework', f['id'], vals, raw=True)
    if f['order'] and ok:
        o = K.order_of(c, f['order'])
        db.update(c, 'outsource_order', o['id'], {'qty_ok': K.r4((o['qty_ok'] or 0) + ok)}, raw=True)
    rework_calc(c, f['id'])
    return {'msg': _tr('返工回货：合格 {a:g}，二次不良 {b:g}', a=ok, b=ng)}


@action('os_rework', 'close')
def _rework_close(c, f, body, user):
    db.update(c, 'os_rework', f['id'], {'status': 'closed', 'biz_status': 'closed'}, raw=True)
    return {'msg': _tr('已关闭')}


@action('os_rework', 'void')
def _rework_void(c, f, body, user):
    _st(f, 'draft', what=_tr('作废'))
    db.update(c, 'os_rework', f['id'], {'status': 'void'}, raw=True)
    return {'msg': _tr('已作废')}


# ───────────────────────── 委外订单变更 ─────────────────────────
@on_save('os_change')
def _change_saved(c, rid, user, op):
    ch = db.get(c, 'os_change', rid)
    if op != 'create':
        return
    o = K.order_of(c, ch['order'])
    db.update(c, 'os_change', rid, {'old_qty': o['qty'], 'old_due': o.get('due'), 'old_price': o.get('unit_price'), 'old_supplier': o['supplier'],
                                    'applicant': K.who(user), 'apply_date': ch['apply_date'] or K.today()}, raw=True)


@action('os_change', 'analyze')
def _change_analyze(c, ch, body, user):
    from . import ai_out
    txt = ai_out.change_impact(c, ch)
    db.update(c, 'os_change', ch['id'], {'impact': txt}, raw=True)
    return {'msg': _tr('已生成影响分析'), 'text': txt}


@action('os_change', 'submit')
def _change_submit(c, ch, body, user):
    _st(ch, 'draft', what=_tr('提交'))
    K.need(any(ch[k] not in (None, '') for k in ('new_qty', 'new_due', 'new_price', 'new_supplier')), _tr('至少改一项：数量 / 交期 / 单价 / 供应商'))
    if not ch['impact']:
        from . import ai_out
        db.update(c, 'os_change', ch['id'], {'impact': ai_out.change_impact(c, ch)}, raw=True)
    db.update(c, 'os_change', ch['id'], {'status': 'submitted'}, raw=True)
    return {'msg': _tr('已提交审批')}


@action('os_change', 'approve')
def _change_approve(c, ch, body, user):
    _st(ch, 'submitted', what=_tr('批准'))
    db.update(c, 'os_change', ch['id'], {'status': 'approved'}, raw=True)
    return {'msg': _tr('已批准，点“生效”改到委外单上')}


@action('os_change', 'reject')
def _change_reject(c, ch, body, user):
    _st(ch, 'submitted', what=_tr('驳回'))
    db.update(c, 'os_change', ch['id'], {'status': 'rejected'}, raw=True)
    return {'msg': _tr('已驳回')}


@action('os_change', 'apply')
def _change_apply(c, ch, body, user):
    _st(ch, 'approved', what=_tr('生效'))
    o = K.order_of(c, ch['order'])
    vals = {}
    if ch['new_qty'] not in (None, ''):
        K.need(ch['new_qty'] + 1e-9 >= max(o['qty_back'] or 0, o['qty_sent'] or 0), _tr('新数量不能小于已发出 / 已回货数量'))
        vals['qty'] = ch['new_qty']
    if ch['new_due']:
        from datetime import datetime, time
        vals['due'] = datetime.combine(ch['new_due'], time(17, 0))
    if ch['new_price'] not in (None, ''):
        vals['unit_price'] = ch['new_price']
    if ch['new_supplier']:
        K.need(not (o['qty_sent'] or 0) and not K.by_order(c, 'os_issue', o['id'], status='posted'), _tr('已经发过货 / 料，不能换供应商（先退回）'))
        vals.update(supplier=ch['new_supplier'], supplier_id=K.supplier_id(c, ch['new_supplier']))
    db.update(c, 'outsource_order', o['id'], vals, raw=True)
    b = bom_of(c, o['id'])
    if b and 'qty' in vals:
        db.update(c, 'os_bom', b['id'], {'qty': vals['qty']}, raw=True)
        recalc_bom(c, b['id'])
    db.update(c, 'os_change', ch['id'], {'status': 'applied', 'applied_at': clock.now()}, raw=True)
    K.notify(c, _tr('委外订单变更生效：{c}', c=o['code']), ch['reason'] or '', role='planner', link='/e/outsource_order')
    return {'msg': _tr('已生效到委外单 {c}', c=o['code'])}
