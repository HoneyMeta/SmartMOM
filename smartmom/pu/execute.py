"""订单执行与结算：到货通知（选单 / 下推、在途、到货、拒收、下推收货单、收货完成率）、容差策略（超收 / 提前 / 延迟到货，阻止 / 警告）、
付款申请（由采购发票下推、收款账户核验、结算策略、登记实付 → 内置 ERP 付款单核销、实付回写、逾期）、催货记录。"""
from contextvars import ContextVar
from datetime import timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action, view
from ..i18n import _tr
from ..schema import TABLES
from . import common as K
from .common import saved

TOL_ACTIVE: ContextVar = ContextVar('pu_tol_active', default=False)      # 收货已按容差策略检查过：ERP 自带的超收比例检查放行


# ───────────────────────── 到货通知 ─────────────────────────
@saved('pu_asn')
def _asn_saved(c, rid, user, op):
    a = db.get(c, 'pu_asn', rid)
    po = db.get(c, 'purchase_order', a['purchase_order']) if a.get('purchase_order') else None
    vals = {}
    if po:
        vals['supplier'] = po['supplier']
        if op == 'create' and not a.get('site'):
            from . import master
            s = master.default_site(c, po['supplier'], 'ship')
            if s:
                vals['site'] = s['id']
    K.quiet(c, 'pu_asn', rid, vals)
    asn_recount(c, rid)


@saved('pu_asn_line')
def _asnl_saved(c, rid, user, op):
    x = db.get(c, 'pu_asn_line', rid)
    a = db.get(c, 'pu_asn', x['asn'])
    pl = db.get(c, 'po_line', x['po_line']) if x.get('po_line') else None
    if pl and a.get('purchase_order') and pl['purchase_order'] != a['purchase_order']:
        raise HTTPException(400, _tr('到货通知只能对应一张采购订单：订单行不属于 {c}', c=K.label(c, 'purchase_order', a['purchase_order'])))
    m = db.get(c, 'material', x['material']) or {}
    net = K.r4(K.num(x['qty']) - K.num(x.get('qty_rejected')))
    K.quiet(c, 'pu_asn_line', rid, {'unit': m.get('unit'), 'qty_open': K.r4(K.num(pl['qty']) - K.num(pl.get('qty_received'))) if pl else None,
                                    'qty_net': net, 'qty_left': K.r4(net - K.num(x.get('qty_received'))), 'promise_date': (pl or {}).get('due')})
    asn_recount(c, x['asn'])


def asn_recount(c, rid):
    a = db.get(c, 'pu_asn', rid)
    if not a:
        return
    ls = K.lines(c, 'pu_asn_line', 'asn', rid)
    for ln in ls:
        net = K.r4(K.num(ln['qty']) - K.num(ln.get('qty_rejected')))
        K.quiet(c, 'pu_asn_line', ln['id'], {'qty_net': net, 'qty_left': K.r4(net - K.num(ln.get('qty_received')))})
    ls = K.lines(c, 'pu_asn_line', 'asn', rid)
    tot = sum(K.num(x['qty']) for x in ls)
    net = sum(K.num(x.get('qty_net')) for x in ls)
    got = sum(K.num(x.get('qty_received')) for x in ls)
    vals = {'n_lines': len(ls), 'qty_total': K.r4(tot), 'qty_received': K.r4(got), 'qty_rejected': K.r4(sum(K.num(x.get('qty_rejected')) for x in ls)),
            'qty_left': K.r4(net - got), 'recv_pct': round(got / net * 100, 1) if net else None}
    if a['status'] == 'confirmed' and ls and net - got <= 1e-9 and got > 0:
        vals['status'] = 'closed'
    K.quiet(c, 'pu_asn', rid, vals)


@action('pu_asn', 'approve')
def _asn_approve(c, a, body, user):
    K.need(K.lines(c, 'pu_asn_line', 'asn', a['id']), _tr('到货通知没有明细'))
    K.check_step(c, a['supplier'], 'delivery')
    db.update(c, 'pu_asn', a['id'], {'status': 'confirmed'}, raw=True)
    return {'msg': _tr('已审核')}


@action('pu_asn', 'ship')
def _asn_ship(c, a, body, user):
    db.update(c, 'pu_asn', a['id'], {'transit': 'transit', 'ship_date': a.get('ship_date') or K.today()}, raw=True)
    K.notify(c, _tr('供应商已发运 {c}：预计 {d} 到货', c=a['code'], d=a['eta']), _tr('承运商 {v}，运单号 {w}', v=a.get('carrier') or '—', w=a.get('waybill') or '—'),
             role='warehouse', link=f"/e/pu_asn?id={a['id']}")
    return {'msg': _tr('已确认发运：在途')}


@action('pu_asn', 'arrive')
def _asn_arrive(c, a, body, user):
    db.update(c, 'pu_asn', a['id'], {'transit': 'arrived', 'arrived_date': K.today()}, raw=True)
    K.notify(c, _tr('到货 {c}：请收货', c=a['code']), K.sup_label(c, a['supplier']), role='warehouse', link=f"/e/pu_asn?id={a['id']}")
    return {'msg': _tr('已确认到货：待收货')}


@action('pu_asn', 'reject')
def _asn_reject(c, a, body, user):
    ls = K.lines(c, 'pu_asn_line', 'asn', a['id'])
    K.need(ls, _tr('到货通知没有明细'))
    ln = next((x for x in ls if body.get('seq') not in (None, '') and x['seq'] == int(K.num(body['seq']))), None) if body.get('seq') not in (None, '') else ls[0]
    K.need(ln, _tr('没有第 {s} 行', s=body.get('seq')))
    q = K.num(body.get('qty'))
    K.need(q > 0, _tr('拒收数量要大于 0'))
    K.need((body.get('reason') or '').strip(), _tr('请填写拒收原因'))
    room = K.num(ln['qty']) - K.num(ln.get('qty_rejected')) - K.num(ln.get('qty_received'))
    K.need(q <= room + 1e-9, _tr('最多还能拒收 {n:g}', n=room))
    db.update(c, 'pu_asn_line', ln['id'], {'qty_rejected': K.r4(K.num(ln.get('qty_rejected')) + q)}, raw=True)
    db.update(c, 'pu_asn', a['id'], {'reject_reason': ((a.get('reject_reason') or '') + ' ' + body['reason'].strip()).strip()[:190]}, raw=True)
    asn_recount(c, a['id'])
    K.notify_supplier(c, a['supplier'], 'asn', _tr('到货拒收 {c}', c=a['code']), _tr('第 {s} 行拒收 {q:g}：{r}', s=ln['seq'], q=q, r=body['reason']))
    return {'msg': _tr('已拒收 {q:g}（不进入采购入库）', q=q)}


@action('pu_asn', 'to_receipt')
def _asn_receipt(c, a, body, user):
    K.check_step(c, a['supplier'], 'delivery')
    from . import source
    rid = source.push(c, 'PU-ASN-RCV', a['id'], user=user)
    db.update(c, 'pu_asn', a['id'], {'receipt': rid}, raw=True)
    asn_recount(c, a['id'])
    return {'msg': _tr('已生成收货单 {c}（草稿）：收货送检后回写已收数量', c=K.label(c, 'purchase_receipt', rid)), 'id': rid}


@action('pu_asn', 'close')
def _asn_close(c, a, body, user):
    for ln in K.lines(c, 'pu_asn_line', 'asn', a['id']):
        db.update(c, 'pu_asn_line', ln['id'], {'closed': True}, raw=True)
    db.update(c, 'pu_asn', a['id'], {'status': 'closed'}, raw=True)
    return {'msg': _tr('已关闭')}


@action('pu_asn', 'void')
def _asn_void(c, a, body, user):
    K.need(not K.num(a.get('qty_received')), _tr('已经收过货的到货通知不能作废，请用“关闭”'))
    db.update(c, 'pu_asn', a['id'], {'status': 'void'}, raw=True)
    try:
        from .. import docflow
        docflow.release(c, 'pu_asn', a['id'])
    except Exception:   # noqa: BLE001
        pass
    return {'msg': _tr('已作废')}


@view('pu_asn', 'pu_arrived', '已抵达待收')
def _v_asn_arr(t):
    return (t.c.transit == 'arrived') & (t.c.status == 'confirmed')


@view('pu_asn', 'pu_rejected', '有拒收')
def _v_asn_rej(t):
    return sa.func.coalesce(t.c.qty_rejected, 0) > 0


def po_to_asn(c, po, body, user):
    K.check_step(c, po['supplier'], 'delivery')
    from .. import docflow
    aid = docflow.push(c, 'PU-PO-ASN', po['id'], user=user)
    asn_recount(c, aid)
    return {'msg': _tr('已生成到货通知 {c}（草稿）', c=K.label(c, 'pu_asn', aid)), 'id': aid}


action('purchase_order', 'pu_asn')(po_to_asn)


def after_receipt(c, entity, row, act, body, user, res):
    """收货单过账 / 取消后：关联的到货通知重算已收 / 未收 / 完成率（docflow 已反写到货明细的已收货）。"""
    if entity == 'purchase_receipt' and row.get('pu_asn'):
        asn_recount(c, row['pu_asn'])


# ───────────────────────── 容差策略 ─────────────────────────
def _cat_chain(c, cat):
    out, seen = [], set()
    while cat and cat not in seen:
        seen.add(cat)
        out.append(cat)
        cat = (db.get(c, 'material_category', cat) or {}).get('parent')
    return out


def tolerance_for(c, supplier, material):
    """最具体的启用规则：物料 → 供应商 → 物料类别（含上级）→ 全部；同一层按优先级。"""
    rules = [r for r in db.rows(c, 'pu_tolerance', status='active')]
    if not rules:
        return None
    m = db.get(c, 'material', int(material)) or {}
    chain = _cat_chain(c, m.get('category'))

    def rank(r):
        if r['scope'] == 'material' and r.get('material') == int(material):
            return 0
        if r['scope'] == 'supplier' and supplier and r.get('supplier') == int(supplier):
            return 1
        if r['scope'] == 'category' and r.get('category') in chain:
            return 2 + chain.index(r['category'])
        if r['scope'] == 'all':
            return 50
        return None
    hit = [(rank(r), r.get('priority') or 10, r['id'], r) for r in rules if rank(r) is not None]
    return min(hit)[3] if hit else None


def check_receipt(c, rc) -> list:
    """收货送检前按容差检查每一行：[(行, 说明, 'block'|'warn')]。"""
    out = []
    d = K.as_date(rc.get('receive_date')) or K.today()
    dates = K.on(c, 'pu_tol_dates')
    for ln in K.lines(c, 'receipt_line', 'purchase_receipt', rc['id']):
        if not ln.get('po_line'):
            continue
        pl = db.get(c, 'po_line', ln['po_line'])
        r = tolerance_for(c, rc['supplier'], ln['material'])
        if not r or not pl:
            continue
        from ..erp import core
        over = K.num(r['over_pct']) if r.get('over_pct') is not None else K.num(core.setting(c, 'erp_over_receive_pct', 5), 5)
        cap = K.num(pl['qty']) * (1 + over / 100)
        if K.num(pl.get('qty_received')) + K.num(ln['qty']) > cap + 1e-9:
            out.append((ln, _tr('订单行 {s} 订 {q:g}，已收 {r:g}，本次 {n:g}，超过超收容差 {p:g}%（{c}）', s=pl['seq'], q=pl['qty'], r=pl.get('qty_received') or 0, n=ln['qty'],
                                p=over, c=r['code']), r['mode']))
        if dates and pl.get('due'):
            if r.get('early_days') is not None and d < pl['due'] - timedelta(days=int(r['early_days'])):
                out.append((ln, _tr('订单行 {s} 要求 {due} 到货，提前 {n} 天（容差 {e} 天，{c}）', s=pl['seq'], due=pl['due'], n=(pl['due'] - d).days, e=r['early_days'], c=r['code']), r['mode']))
            if r.get('late_days') is not None and d > pl['due'] + timedelta(days=int(r['late_days'])):
                out.append((ln, _tr('订单行 {s} 要求 {due} 到货，延迟 {n} 天（容差 {e} 天，{c}）', s=pl['seq'], due=pl['due'], n=(d - pl['due']).days, e=r['late_days'], c=r['code']), 'warn'))
    return out


def tolerance_gate(c, rc):
    """有启用的容差策略时：阻止档 → 409；警告档 → 记在收货单“容差提示”并通知采购员。返回是否接管了超收检查。"""
    if not K.on(c, 'pu_tol_on') or not db.rows(c, 'pu_tolerance', status='active', limit=1):
        return False
    res = check_receipt(c, rc)
    blocks = [m for _, m, mode in res if mode == 'block']
    if blocks:
        raise HTTPException(409, _tr('超出容差，不能收货：{m}', m=_tr('；').join(blocks)), headers={'X-Gate': 'pu_tolerance'})
    warns = [m for _, m, mode in res if mode == 'warn']
    db.update(c, 'purchase_receipt', rc['id'], {'pu_tol_note': _tr('；').join(warns)[:190] if warns else ''}, raw=True)
    if warns:
        K.notify(c, _tr('收货超出容差（警告）：{c}', c=rc['code']), '\n'.join(warns), role='buyer', link=f"/e/purchase_receipt?id={rc['id']}", level='warn')
    return True


# ───────────────────────── 付款申请 ─────────────────────────
@saved('pu_pay_req_line')
def _prl_saved(c, rid, user, op):
    x = db.get(c, 'pu_pay_req_line', rid)
    il = db.get(c, 'ap_invoice_line', x['inv_line']) if x.get('inv_line') else None
    inv = db.get(c, 'ap_invoice', x.get('invoice') or (il or {}).get('invoice')) if (x.get('invoice') or il) else None
    if inv and inv['status'] == 'void':
        raise HTTPException(400, _tr('发票 {c} 已作废', c=inv['code']))
    req = db.get(c, 'pu_pay_req', x['pay_req'])
    if inv and req and inv['supplier'] != req['supplier']:
        raise HTTPException(400, _tr('发票 {c} 不是这个供应商的', c=inv['code']))
    vals = {}
    if inv:
        doc_amt = K.num(il['total']) if il else K.num(inv['total'])
        share = doc_amt / inv['total'] if inv.get('total') else 1
        paid_before = K.r2(K.num(inv['paid']) * share)
        src = ''
        if il and il.get('purchase_receipt'):
            src = K.label(c, 'purchase_receipt', il['purchase_receipt'])
        elif il and il.get('supplier_return'):
            src = K.label(c, 'supplier_return', il['supplier_return'])
        elif il and il.get('os_settle'):
            src = K.label(c, 'os_settle', il['os_settle'])
        left = K.r2(doc_amt - paid_before - K.num(x['amount']))
        if left < -0.01:
            raise HTTPException(400, _tr('发票 {c} 这一行还能申请 {a:,.2f}，本次 {b:,.2f}', c=inv['code'], a=doc_amt - paid_before, b=K.num(x['amount'])))
        vals = {'invoice': inv['id'], 'src_type': 'outsource' if il and il.get('os_settle') else 'invoice', 'src_code': src or inv['code'], 'doc_date': inv.get('invoice_date'),
                'invoice_no': inv.get('invoice_no'), 'doc_amount': K.r2(doc_amt), 'paid_before': paid_before, 'left_after': left, 'due_date': inv.get('due_date')}
    K.quiet(c, 'pu_pay_req_line', rid, vals)
    pay_recount(c, x['pay_req'])


@saved('pu_pay_req')
def _pr_saved(c, rid, user, op):
    r = db.get(c, 'pu_pay_req', rid)
    if op == 'create' and not r.get('bank_account') and r.get('supplier'):
        from . import master
        acc = master.default_account(c, r['supplier'])
        if acc:
            db.update(c, 'pu_pay_req', rid, {'bank_account': acc['id']}, raw=True)
    pay_recount(c, rid)


def pay_recount(c, rid):
    r = db.get(c, 'pu_pay_req', rid)
    if not r:
        return
    ls = K.lines(c, 'pu_pay_req_line', 'pay_req', rid)
    amt = K.r2(sum(K.num(x['amount']) for x in ls)) if ls else K.r2(r.get('amount'))
    net = K.r2(amt - K.num(r.get('prepay_offset')))
    acc = db.get(c, 'bank_account', r['bank_account']) if r.get('bank_account') else None
    vals = {'amount': amt, 'net': net, 'amount_base': K.r2(net * K.num(r.get('fx'), 1)), 'n_lines': len(ls), 'unpaid': K.r2(net - K.num(r.get('paid'))),
            'src_codes': ', '.join(sorted({x['src_code'] for x in ls if x.get('src_code')}))[:190], 'invoice_nos': ', '.join(sorted({x['invoice_no'] for x in ls if x.get('invoice_no')}))[:190],
            'bank_name': (K.label(c, 'bank', acc['bank']) + (' ' + acc['pu_branch'] if acc.get('pu_branch') else '')) if acc and acc.get('bank') else (acc or {}).get('pu_branch'),
            'account_no': (acc or {}).get('account_no')}
    if ls:
        vals['src_type'] = 'invoice'
        if any(x.get('src_type') == 'outsource' for x in ls) and r['biz'] == 'goods':
            vals['biz'] = 'outsource'
        dues = [x['due_date'] for x in ls if x.get('due_date')]
        if dues and not r.get('plan_date'):
            vals['plan_date'] = min(dues)
    if r['status'] == 'approved' and r.get('plan_date') and r['plan_date'] < K.today() and vals['unpaid'] > 0.005:
        vals.update(pay_status='overdue', overdue_days=(K.today() - r['plan_date']).days)
    K.quiet(c, 'pu_pay_req', rid, vals)


@action('pu_pay_req', 'submit')
def _pr_submit(c, r, body, user):
    pay_recount(c, r['id'])
    r = db.get(c, 'pu_pay_req', r['id'])
    K.need(K.num(r['net']) > 0, _tr('申请付款金额要大于 0'))
    K.check_step(c, r['supplier'], 'payment')
    if K.on(c, 'pu_pay_need_verified'):
        from . import master
        okp, why = master.payable_account(c, r.get('bank_account'))
        if not okp:
            raise HTTPException(409, _tr('收款账户不能用于付款：{w}', w=why), headers={'X-Gate': 'pu_account'})
    tol = K.pf(c, 'pu_inv_tol_pct')
    for x in K.lines(c, 'pu_pay_req_line', 'pay_req', r['id']):
        il = db.get(c, 'ap_invoice_line', x['inv_line']) if x.get('inv_line') else None
        rc = db.get(c, 'purchase_receipt', il['purchase_receipt']) if il and il.get('purchase_receipt') else None
        if rc and rc.get('total'):
            diff = abs(K.num(rc['total']) - K.num(rc.get('invoiced'))) / rc['total'] * 100
            if diff > tol + 1e-9:
                raise HTTPException(409, _tr('收货单 {c} 收货 {a:,.2f}、已开票 {b:,.2f}，差异 {d:.1f}% 超过结算容差 {t:g}%', c=rc['code'], a=rc['total'], b=rc.get('invoiced') or 0,
                                             d=diff, t=tol), headers={'X-Gate': 'pu_settle'})
    if K.on(c, 'pu_pay_need_statement'):
        st = TABLES['supplier_statement']
        ok_st = db.rows(c, 'supplier_statement', st.c.supplier == r['supplier'], st.c.status == 'confirmed', st.c.end >= K.today().replace(day=1) - timedelta(days=1), limit=1)
        K.need(ok_st, _tr('供应商当期对账单还没确认（结算策略：先对账后付款）'), 409)
    db.update(c, 'pu_pay_req', r['id'], {'status': 'submitted'}, raw=True)
    return {'msg': _tr('已提交审批')}


@action('pu_pay_req', 'approve')
def _pr_approve(c, r, body, user):
    K.check_step(c, r['supplier'], 'payment')
    db.update(c, 'pu_pay_req', r['id'], {'status': 'approved'}, raw=True)
    pay_recount(c, r['id'])
    return {'msg': _tr('已审核：待付款')}


@action('pu_pay_req', 'pay')
def _pr_pay(c, r, body, user):
    K.check_step(c, r['supplier'], 'payment')
    pay_recount(c, r['id'])
    r = db.get(c, 'pu_pay_req', r['id'])
    amt = K.r2(body.get('amount')) if body.get('amount') not in (None, '') else K.r2(r['unpaid'])
    K.need(amt > 0, _tr('实付金额要大于 0'))
    K.need(amt <= K.num(r['unpaid']) + 0.005, _tr('最多还能付 {a:,.2f}', a=r['unpaid']))
    mode = body.get('mode') or 'system'
    d = K.as_date(body.get('date')) or K.today()
    pay_id = r.get('payment')
    if mode == 'manual':
        K.need(K.on(c, 'pu_pay_manual'), _tr('结算策略不允许手工登记实付：请走系统付款单'), 409)
    else:
        from ..erp import finance
        applies, left = [], amt
        for x in K.lines(c, 'pu_pay_req_line', 'pay_req', r['id']):
            inv = db.get(c, 'ap_invoice', x['invoice']) if x.get('invoice') else None
            if not inv or left <= 0.005:
                continue
            due = K.r2(K.num(inv['total']) - K.num(inv['paid']))
            take = K.r2(min(left, K.num(x['amount']), due))
            if take > 0:
                prev = next((a for a in applies if a['invoice'] == inv['id']), None)
                if prev:
                    prev['amount'] = K.r2(prev['amount'] + take)
                else:
                    applies.append({'invoice': inv['id'], 'amount': take})
                left = K.r2(left - take)
        pay_id = finance.pay(c, 'ap', {'supplier': r['supplier'], 'amount': amt, 'date': d, 'method': r.get('method') or 'bank', 'bank_ref': body.get('voucher_no') or '',
                                       'remark': _tr('付款申请 {c}', c=r['code']), 'applies': applies or None}, user)
    if pay_id and mode != 'manual':
        db.set_setting(c, f'pu_payfb:{pay_id}', r['code'], _tr('付款申请已登记的付款单'))
    paid = K.r2(K.num(r.get('paid')) + amt)
    done = paid >= K.num(r['net']) - 0.005
    db.update(c, 'pu_pay_req', r['id'], {'paid': paid, 'paid_date': d, 'voucher_no': body.get('voucher_no') or K.label(c, 'ap_payment', pay_id) if pay_id else body.get('voucher_no'),
                                         'paid_src': mode, 'payment': pay_id, 'pay_status': 'paid' if done else 'partial', 'overdue_days': 0,
                                         'status': 'done' if done else 'approved'}, raw=True)
    pay_recount(c, r['id'])
    return {'msg': (_tr('已登记实付 {a:,.2f}（系统付款单 {p}，已核销发票）', a=amt, p=K.label(c, 'ap_payment', pay_id)) if mode != 'manual'
                    else _tr('已手工登记实付 {a:,.2f}（仅作记录，不生成付款单）', a=amt))}


@action('pu_pay_req', 'void')
def _pr_void(c, r, body, user):
    db.update(c, 'pu_pay_req', r['id'], {'status': 'void', 'remark': ((r.get('remark') or '') + ' ' + _tr('[作废：{v}]', v=body.get('reason') or '')).strip()}, raw=True)
    try:
        from .. import docflow
        docflow.release(c, 'pu_pay_req', r['id'])
    except Exception:   # noqa: BLE001
        pass
    return {'msg': _tr('已作废（释放发票的已申请金额）')}


def erp_feedback(c) -> int:
    """实付回传：外部 ERP / 集成作业 / 手工录入的付款单，摘要或银行流水号里写了付款申请单号（同一供应商、待付款）→ 回写实付（来源 = ERP 回传）。"""
    t, pt = TABLES['pu_pay_req'], TABLES['ap_payment']
    n = 0
    for r in db.rows(c, 'pu_pay_req', t.c.status == 'approved'):
        for p in db.rows(c, 'ap_payment', pt.c.supplier == r['supplier'], sa.or_(pt.c.remark.like('%' + r['code'] + '%'), pt.c.bank_ref.like('%' + r['code'] + '%'))):
            if db.setting(c, f"pu_payfb:{p['id']}"):
                continue
            r = db.get(c, 'pu_pay_req', r['id'])
            amt = K.r2(min(K.num(p['amount']), K.num(r['unpaid'])))
            db.set_setting(c, f"pu_payfb:{p['id']}", r['code'], _tr('付款申请已登记的付款单'))
            if amt <= 0:
                continue
            paid = K.r2(K.num(r.get('paid')) + amt)
            done = paid >= K.num(r['net']) - 0.005
            db.update(c, 'pu_pay_req', r['id'], {'paid': paid, 'paid_date': p.get('pay_date'), 'voucher_no': p.get('bank_ref') or p['code'], 'paid_src': 'erp', 'payment': p['id'],
                                                 'pay_status': 'paid' if done else 'partial', 'overdue_days': 0, 'status': 'done' if done else 'approved'}, raw=True)
            pay_recount(c, r['id'])
            n += 1
    return n


def pay_job(c):
    t = TABLES['pu_pay_req']
    erp_feedback(c)
    for r in db.rows(c, 'pu_pay_req', t.c.status == 'approved'):
        pay_recount(c, r['id'])


# ───────────────────────── 催货 ─────────────────────────
@saved('pu_expedite')
def _exp_saved(c, rid, user, op):
    x = db.get(c, 'pu_expedite', rid)
    po = db.get(c, 'purchase_order', x['purchase_order'])
    K.quiet(c, 'pu_expedite', rid, {'supplier': (po or {}).get('supplier')})


def _po_expedite(c, po, body, user):
    opens = [ln for ln in K.lines(c, 'po_line', 'purchase_order', po['id']) if ln['status'] == 'open' and K.num(ln['qty']) > K.num(ln.get('qty_received'))]
    K.need(opens, _tr('这张订单没有未交的行'))
    txt = body.get('content') or _tr('请确认以下未交物料的发货计划：') + '\n' + '\n'.join(
        _tr('#{s} {m} 未交 {q:g}，要求 {d}', s=ln['seq'], m=K.mat_label(c, ln['material']), q=K.num(ln['qty']) - K.num(ln.get('qty_received')), d=ln.get('due') or '') for ln in opens)
    eid = db.insert(c, 'pu_expedite', {'purchase_order': po['id'], 'po_line': opens[0]['id'] if len(opens) == 1 else None, 'supplier': po['supplier'],
                                       'method': body.get('method') or 'letter', 'content': txt, 'sent_at': db.clock.now(), 'status': 'open'})
    n = K.notify_supplier(c, po['supplier'], 'po', _tr('催货函 {c}', c=po['code']), txt, link=f'/e/pu_expedite?id={eid}')
    return {'msg': _tr('已登记催货函（通知供应商联系人 {n} 人）', n=n), 'id': eid}


action('purchase_order', 'pu_expedite')(_po_expedite)


@action('pu_expedite', 'reply')
def _exp_reply(c, x, body, user):
    db.update(c, 'pu_expedite', x['id'], {'reply': (body.get('reply') or '')[:190], 'promise_date': K.as_date(body.get('promise_date')), 'status': 'replied'}, raw=True)
    return {'msg': _tr('已登记供应商回复')}


@action('pu_expedite', 'close')
def _exp_close(c, x, body, user):
    db.update(c, 'pu_expedite', x['id'], {'status': 'closed'}, raw=True)
    return {'msg': _tr('已关闭')}
