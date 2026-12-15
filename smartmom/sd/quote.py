"""询价 → 报价：客户询价（生成报价、未成交）、价格 BOM（按 BOM 和工艺路线带出材料 / 加工 / 后加工，费率表计价，测算单件成本和建议报价，审核）、
模拟报价（数量档 × 材料价 / 费率变动 × 一次性费用分摊）、报价版本（新建版本，旧版本“已被取代”）、报价成本测算（毛利）；
销售合同（明细金额、生效、按合同下单、执行跟踪：已下单 / 已回款 / 执行率）、回款计划（按到期先后分配已回款，逾期标记）。"""
from collections import defaultdict

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..db import clock
from ..i18n import _tr
from ..schema import TABLES
from . import common as K
from .crm import on_save


def _core():
    from ..erp import core
    return core


# ───────────────────────── 价格 BOM ─────────────────────────
def _rate_for(c, kind, group=None, process=None):
    t = TABLES['sd_rate']
    rs = db.rows(c, 'sd_rate', t.c.status == 'active', t.c.kind == kind)
    for r in rs:
        if group and r['group'] == group:
            return r
    for r in rs:
        if process and r['process'] == process:
            return r
    return rs[0] if rs and kind != 'equipment' else None


def from_bom(c, pb):
    """按 BOM（一层）带出材料行、按生效的工艺路线带出加工行（标准节拍 → 工时 × 设备费率）；已有的行先清掉。"""
    mid = pb['material']
    lt = TABLES['sd_price_bom_line']
    c.execute(lt.delete().where(lt.c.pbom == pb['id']))
    bt = TABLES['bom']
    seq = 0
    for b in db.rows(c, 'bom', bt.c.product == mid):
        seq += 10
        m = db.get(c, 'material', b['component']) or {}
        db.insert(c, 'sd_price_bom_line', {'pbom': pb['id'], 'seq': seq, 'kind': 'material', 'material': b['component'], 'item': m.get('name'), 'qty': b['qty'] or 0,
                                           'unit_cost': m.get('price') or 0})
    route = db.get(c, 'route', product=mid, status='active')
    if route:
        st = TABLES['route_step']
        for s in db.rows(c, 'route_step', st.c.route == route['id'], order=st.c.seq):
            seq += 10
            p = db.get(c, 'process', s['process']) if s['process'] else {}
            hrs = K.r4((s['std_cycle_s'] or (p or {}).get('std_cycle_s') or 0) / 3600)
            kind = 'post' if (p or {}).get('ptype') in ('cleaning', 'deburr', 'treatment') else 'process'
            r = _rate_for(c, 'post' if kind == 'post' else 'equipment', s['station_group'], s['process']) or _rate_for(c, 'labor')
            db.insert(c, 'sd_price_bom_line', {'pbom': pb['id'], 'seq': seq, 'kind': kind, 'item': (p or {}).get('name') or s['station_group'], 'qty': hrs,
                                               'rate': r['id'] if r else None, 'unit_cost': r['rate'] if r else 0,
                                               'remark': _tr('工位组 {g}，节拍 {s:g} 秒', g=s['station_group'] or '—', s=s['std_cycle_s'] or 0)})
    oh = _rate_for(c, 'overhead')
    if oh:
        seq += 10
        db.insert(c, 'sd_price_bom_line', {'pbom': pb['id'], 'seq': seq, 'kind': 'other', 'item': oh['name'], 'qty': 1, 'rate': oh['id'], 'unit_cost': oh['rate']})
    return seq // 10


def calc(c, pb, mat_chg=0.0, rate_chg=0.0):
    """单件成本 = (材料 × (1 + 损耗) + 加工 + 后加工 + 其它) × (1 + 管理费用) ÷ 计价批量；建议报价 = 成本 ÷ (1 − 目标毛利)。返回 dict（不写库）。"""
    sub = defaultdict(float)
    rows = []
    for ln in K.lines(c, 'sd_price_bom_line', 'pbom', pb['id']):
        uc = ln['unit_cost']
        if uc is None and ln['rate']:
            uc = (db.get(c, 'sd_rate', ln['rate']) or {}).get('rate') or 0
        uc = float(uc or 0) * (1 + (mat_chg if ln['kind'] == 'material' else rate_chg if ln['kind'] in ('process', 'post') else 0) / 100)
        amt = K.r4((ln['qty'] or 0) * uc)
        sub[ln['kind']] += amt
        rows.append((ln['id'], amt))
    basis = pb['qty_basis'] or 1
    mat = sub['material'] * (1 + (pb['scrap_pct'] or 0) / 100)
    unit = (mat + sub['process'] + sub['post'] + sub['other']) * (1 + (pb['overhead_pct'] or 0) / 100) / basis
    m = min(95.0, pb['margin_pct'] or 0)
    return {'mat': K.r4(sub['material']), 'proc': K.r4(sub['process']), 'post': K.r4(sub['post']), 'other': K.r4(sub['other']), 'unit': K.r4(unit),
            'price': K.r4(unit / (1 - m / 100)), 'rows': rows}


def save_calc(c, pb):
    x = calc(c, pb)
    for lid, amt in x['rows']:
        db.update(c, 'sd_price_bom_line', lid, {'amount': amt}, raw=True)
    db.update(c, 'sd_price_bom', pb['id'], {'mat_cost': x['mat'], 'proc_cost': x['proc'], 'post_cost': x['post'], 'other_cost': x['other'], 'unit_cost': x['unit'],
                                            'price': x['price']}, raw=True)
    return db.get(c, 'sd_price_bom', pb['id'])


@action('sd_price_bom', 'from_bom')
def _from_bom(c, pb, body, user):
    n = from_bom(c, pb)
    K.need(n, _tr('这个产品没有 BOM 也没有生效的工艺路线，请手工填明细'), 409)
    pb = save_calc(c, db.get(c, 'sd_price_bom', pb['id']))
    return {'msg': _tr('已带出 {n} 行；单件成本 {u:,.4f}，建议报价 {p:,.4f}', n=n, u=pb['unit_cost'] or 0, p=pb['price'] or 0)}


@action('sd_price_bom', 'calc')
def _calc(c, pb, body, user):
    pb = save_calc(c, pb)
    return {'msg': _tr('材料 {m:,.2f} · 加工 {p:,.2f} · 后加工 {q:,.2f} · 其它 {o:,.2f} → 单件成本 {u:,.4f}，建议报价 {x:,.4f}', m=pb['mat_cost'] or 0, p=pb['proc_cost'] or 0,
                       q=pb['post_cost'] or 0, o=pb['other_cost'] or 0, u=pb['unit_cost'] or 0, x=pb['price'] or 0)}


@action('sd_price_bom', 'approve')
def _pb_approve(c, pb, body, user):
    pb = save_calc(c, pb)
    t = TABLES['sd_price_bom']
    for o in db.rows(c, 'sd_price_bom', t.c.material == pb['material'], t.c.status == 'approved', t.c.id != pb['id']):
        db.update(c, 'sd_price_bom', o['id'], {'status': 'void'}, raw=True)
    db.update(c, 'sd_price_bom', pb['id'], {'status': 'approved'}, raw=True)
    ms = db.get(c, 'sd_mat_sales', material=pb['material'])
    if ms:
        db.update(c, 'sd_mat_sales', ms['id'], {'list_price': pb['price']}, raw=True)
    return {'msg': _tr('已审核：这个产品报价时按单件成本 {u:,.4f} 测算毛利', u=pb['unit_cost'] or 0)}


@on_save('sd_price_bom_line')
def _pbl_saved(c, rid, user, op):
    ln = db.get(c, 'sd_price_bom_line', rid)
    upd = {}
    if ln['unit_cost'] is None and ln['rate']:
        upd['unit_cost'] = (db.get(c, 'sd_rate', ln['rate']) or {}).get('rate')
    if ln['unit_cost'] is None and ln['material'] and ln['kind'] == 'material':
        upd['unit_cost'] = (db.get(c, 'material', ln['material']) or {}).get('price')
    if upd:
        db.update(c, 'sd_price_bom_line', rid, upd, raw=True)
    pb = db.get(c, 'sd_price_bom', ln['pbom'])
    if pb and pb['status'] == 'draft':
        save_calc(c, pb)


def cost_of(c, mid):
    """(单件成本, 来源)：已审核的价格 BOM → 物料单价 × 0.8（没有成本资料时的粗估）。"""
    t = TABLES['sd_price_bom']
    pb = db.rows(c, 'sd_price_bom', t.c.material == mid, t.c.status == 'approved', order=t.c.id.desc(), limit=1)
    if pb and pb[0]['unit_cost']:
        return float(pb[0]['unit_cost']), _tr('价格 BOM {c}', c=pb[0]['code'])
    m = db.get(c, 'material', mid) or {}
    try:
        from ..erp import cost
        v = cost.avg_cost(c, mid)
        if v:
            return float(v), _tr('移动平均成本')
    except Exception:   # noqa: BLE001
        pass
    return float(m.get('price') or 0) * 0.8, _tr('物料单价 × 0.8（粗估）')


# ───────────────────────── 模拟报价 ─────────────────────────
@action('sd_quote_sim', 'run')
def _sim_run(c, s, body, user):
    pb = db.get(c, 'sd_price_bom', s['pbom'])
    K.need(pb, _tr('价格 BOM 不存在'))
    x = calc(c, pb, s['mat_chg_pct'] or 0, s['rate_chg_pct'] or 0)
    m = min(95.0, s['margin_pct'] if s['margin_pct'] is not None else (pb['margin_pct'] or 0))
    try:
        qs = sorted({float(q) for q in str(s['qty_list'] or '').replace('，', ',').split(',') if q.strip()})
    except ValueError:
        raise HTTPException(400, _tr('数量档要是用逗号分隔的数字'))
    K.need(qs and all(q > 0 for q in qs), _tr('请填数量档'))
    t = TABLES['sd_quote_sim_line']
    c.execute(t.delete().where(t.c.sim == s['id']))
    res = []
    for i, q in enumerate(qs):
        share = (s['setup_cost'] or 0) / q
        unit = x['unit'] + share
        price = unit / (1 - m / 100)
        row = {'qty': q, 'unit_cost': K.r4(unit), 'setup_share': K.r4(share), 'price': K.r4(price), 'margin_pct': K.r2(m), 'amount': K.r2(price * q)}
        db.insert(c, 'sd_quote_sim_line', {'sim': s['id'], 'seq': (i + 1) * 10, **row})
        res.append(row)
    summ = _tr('基准单件成本 {u:,.4f}（材料 {mc:+g}%、费率 {rc:+g}%）；', u=x['unit'], mc=s['mat_chg_pct'] or 0, rc=s['rate_chg_pct'] or 0) + _tr('；').join(
        _tr('{q:g} 件 → {p:,.4f}', q=r['qty'], p=r['price']) for r in res)
    db.update(c, 'sd_quote_sim', s['id'], {'result': res, 'run_at': clock.now(), 'summary': summ}, raw=True)
    return {'msg': summ, 'rows': res}


# ───────────────────────── 询价 / 报价版本 / 成本测算 ─────────────────────────
@action('sd_inquiry', 'to_quote')
def _to_quote(c, iq, body, user):
    core = _core()
    K.need(iq['material'], _tr('新品询价请先建物料（和价格 BOM），再生成报价'), 409)
    try:
        tiers = [float(x) for x in str(iq['qty_tiers'] or '').replace('，', ',').split(',') if x.strip()] or [1.0]
    except ValueError:
        raise HTTPException(400, _tr('数量档要是用逗号分隔的数字'))
    t = TABLES['sd_price_bom']
    pb = db.rows(c, 'sd_price_bom', t.c.material == iq['material'], t.c.status == 'approved', order=t.c.id.desc(), limit=1)
    lines = []
    for q in tiers:
        if pb:
            x = calc(c, pb[0])
            price = x['price']
        else:
            price = core.sales_price(c, iq['customer'], iq['material'], q)[0]
        lines.append({'material': iq['material'], 'qty': q, 'price': K.r4(price), 'remark': _tr('数量档 {q:g}', q=q)})
    rep = db.get(c, 'sd_rep', iq['rep']) if iq['rep'] else None
    qid = core.save_doc(c, 'quotation', {'customer': iq['customer'], 'quote_date': K.today(), 'valid_until': K.add_days(None, 30), 'salesman': (rep or {}).get('name'),
                                         'remark': _tr('询价 {c}', c=iq['code']), 'lines': lines}, user)
    db.update(c, 'quotation', qid, {'inquiry': iq['id'], 'qversion': 1, 'latest': True}, raw=True)
    cost_check(c, db.get(c, 'quotation', qid))
    db.update(c, 'sd_inquiry', iq['id'], {'status': 'quoted', 'quotation': qid}, raw=True)
    return {'msg': _tr('已生成报价单 {c}（{n} 个数量档）', c=core.code_of(c, 'quotation', qid), n=len(lines)), 'id': qid}


@action('sd_inquiry', 'lose')
def _iq_lose(c, iq, body, user):
    db.update(c, 'sd_inquiry', iq['id'], {'status': 'lost', 'remark': ((iq['remark'] or '') + _tr('\n未成交：{r}', r=body.get('reason') or '')).strip()}, raw=True)
    return {'msg': _tr('已标记未成交')}


def cost_check(c, q):
    core = _core()
    tot_c = tot_a = 0.0
    for ln in core.lines_of(c, 'quotation', q['id']):
        uc, src = cost_of(c, ln['material'])
        m = K.r2((ln['price'] - uc) / ln['price'] * 100) if ln['price'] else None
        db.update(c, 'quotation_line', ln['id'], {'unit_cost': K.r4(uc), 'margin_pct': m, 'cost_src': src[:190]}, raw=True)
        tot_c += uc * (ln['qty'] or 0)
        tot_a += (ln['price'] or 0) * (ln['qty'] or 0)
    m = K.r2((tot_a - tot_c) / tot_a * 100) if tot_a else None
    db.update(c, 'quotation', q['id'], {'cost': K.r2(tot_c), 'margin_pct': m}, raw=True)
    return K.r2(tot_c), m


@action('quotation', 'cost_check')
def _cost_check(c, q, body, user):
    cost, m = cost_check(c, q)
    low = [ln for ln in _core().lines_of(c, 'quotation', q['id']) if ln.get('margin_pct') is not None and ln['margin_pct'] < 10]
    msg = _tr('成本 {c:,.2f}，毛利 {m}', c=cost, m='—' if m is None else f'{m:g}%')
    if low:
        msg += _tr('；{n} 行毛利低于 10%', n=len(low))
    return {'msg': msg}


@action('quotation', 'new_version')
def _new_version(c, q, body, user):
    core = _core()
    if q['status'] in ('accepted', 'superseded'):
        raise HTTPException(409, _tr('报价单已{s}，不能再出新版本', s=core.e_status('quotation', q)))
    lines = [{k: ln[k] for k in ('material', 'customer_part_no', 'qty', 'price', 'tax_rate', 'lead_days', 'remark')} for ln in core.lines_of(c, 'quotation', q['id'])]
    v = (q.get('qversion') or 1) + 1
    nid = core.save_doc(c, 'quotation', {'customer': q['customer'], 'quote_date': K.today(), 'valid_until': K.add_days(None, 30), 'salesman': q['salesman'],
                                         'remark': (q['remark'] or ''), 'lines': lines}, user)
    db.update(c, 'quotation', nid, {'inquiry': q.get('inquiry'), 'qversion': v, 'prev': q['id'], 'latest': True}, raw=True)
    db.update(c, 'quotation', q['id'], {'status': 'superseded', 'latest': False}, raw=True)
    if q.get('inquiry'):
        db.update(c, 'sd_inquiry', q['inquiry'], {'quotation': nid}, raw=True)
    return {'msg': _tr('已建第 {v} 版 {c}（草稿，可改价后发出）', v=v, c=core.code_of(c, 'quotation', nid)), 'id': nid}


def on_quote_action(c, ent, row, act, body, user, res):
    """报价转订单 / 未成交 → 询价单状态跟着走。"""
    if ent != 'quotation' or act not in ('accept', 'lose') or not row.get('inquiry'):
        return
    db.update(c, 'sd_inquiry', row['inquiry'], {'status': 'won' if act == 'accept' else 'lost'}, raw=True)


# ───────────────────────── 销售合同 / 回款计划 ─────────────────────────
def _contract_amount(c, kid):
    tot = 0.0
    for ln in K.lines(c, 'sd_contract_line', 'contract', kid):
        a = K.r2((ln['qty'] or 0) * (ln['price'] or 0) * (1 + (ln['tax_rate'] or 0) / 100))
        if a != (ln['amount'] or 0):
            db.update(c, 'sd_contract_line', ln['id'], {'amount': a}, raw=True)
        tot += a
    db.update(c, 'sd_contract', kid, {'amount': K.r2(tot)}, raw=True)
    return K.r2(tot)


@on_save('sd_contract_line')
def _cl_saved(c, rid, user, op):
    ln = db.get(c, 'sd_contract_line', rid)
    if ln['price'] is None:
        k = db.get(c, 'sd_contract', ln['contract'])
        db.update(c, 'sd_contract_line', rid, {'price': _core().sales_price(c, k['customer'], ln['material'], ln['qty'] or 0)[0]}, raw=True)
    _contract_amount(c, ln['contract'])


@on_save('sd_pay_plan')
def _pp_saved(c, rid, user, op):
    p = db.get(c, 'sd_pay_plan', rid)
    if p['amount'] is None and p['ratio'] is not None:
        k = db.get(c, 'sd_contract', p['contract'])
        db.update(c, 'sd_pay_plan', rid, {'amount': K.r2((k['amount'] or 0) * p['ratio'] / 100)}, raw=True)


@action('sd_contract', 'activate')
def _activate(c, k, body, user):
    K.need(K.lines(c, 'sd_contract_line', 'contract', k['id']), _tr('合同还没有明细'))
    amt = _contract_amount(c, k['id'])
    pps = K.lines(c, 'sd_pay_plan', 'contract', k['id'])
    if pps:
        tot = sum(p['amount'] or 0 for p in pps)
        if abs(tot - amt) > 0.01 and all(p['ratio'] is not None for p in pps):
            for p in pps:
                db.update(c, 'sd_pay_plan', p['id'], {'amount': K.r2(amt * p['ratio'] / 100)}, raw=True)
    db.update(c, 'sd_contract', k['id'], {'status': 'active', 'start': k['start'] or K.today(), 'sign_date': k['sign_date'] or K.today()}, raw=True)
    return {'msg': _tr('合同已生效，金额 {a:,.2f}', a=amt)}


@action('sd_contract', 'to_order')
def _to_order(c, k, body, user):
    core = _core()
    want = {int(x['line']): float(x['qty']) for x in body.get('lines') or [] if x.get('line')}
    lines = []
    for ln in K.lines(c, 'sd_contract_line', 'contract', k['id']):
        left = (ln['qty'] or 0) - (ln['qty_ordered'] or 0)
        q = min(left, want[ln['id']]) if want and ln['id'] in want else (left if not want else 0)
        if q > 1e-9:
            lines.append({'material': ln['material'], 'qty': q, 'price': ln['price'], 'tax_rate': ln['tax_rate'], 'remark': _tr('合同 {c}', c=k['code'])})
    K.need(lines, _tr('合同已全部下单'), 409)
    rep = db.get(c, 'sd_rep', k['rep']) if k['rep'] else None
    sid = core.save_doc(c, 'sales_order', {'customer': k['customer'], 'order_date': K.today(), 'contract': k['id'], 'rep': k['rep'], 'salesman': (rep or {}).get('name'),
                                           'delivery_method': k['delivery_method'], 'lines': lines}, user)
    refresh(c, db.get(c, 'sd_contract', k['id']))
    return {'msg': _tr('已按合同生成销售订单 {c}（草稿）', c=core.code_of(c, 'sales_order', sid)), 'id': sid}


def refresh(c, k):
    """执行跟踪：已下单（关联订单的价税合计，取消的不算）、各合同行已下单数量、已回款（关联订单的发货 → 发票已核销部分），回款计划按到期先后分配。"""
    so, sl = TABLES['sales_order'], TABLES['so_line']
    orders = db.rows(c, 'sales_order', so.c.contract == k['id'], so.c.status != 'cancelled')
    ordered = sum(o['total'] or 0 for o in orders)
    by_mat = defaultdict(float)
    ids = [o['id'] for o in orders]
    if ids:
        for m, q in c.execute(sa.select(sl.c.material, sl.c.qty).where(sl.c.sales_order.in_(ids) & (sl.c.status != 'cancelled'))):
            by_mat[m] += q or 0
    for ln in K.lines(c, 'sd_contract_line', 'contract', k['id']):
        take = min(ln['qty'] or 0, by_mat.get(ln['material'], 0))
        by_mat[ln['material']] = by_mat.get(ln['material'], 0) - take
        db.update(c, 'sd_contract_line', ln['id'], {'qty_ordered': K.r4(take)}, raw=True)
    received = 0.0
    if ids:
        dt, il, it = TABLES['delivery_order'], TABLES['ar_invoice_line'], TABLES['ar_invoice']
        q = sa.select(il.c.total, it.c.total.label('itot'), it.c.paid).join(it, it.c.id == il.c.invoice).join(dt, dt.c.id == il.c.delivery_order).where(
            dt.c.sales_order.in_(ids) & (it.c.status != 'void'))
        for lt, itot, paid in c.execute(q):
            if itot:
                received += (lt or 0) * min(1.0, (paid or 0) / itot)
    received = K.r2(received)
    left = received
    today = K.today()
    for p in K.lines(c, 'sd_pay_plan', 'contract', k['id']):
        amt = p['amount'] or 0
        got = min(left, amt)
        left -= got
        st = 'received' if got >= amt - 0.005 and amt else 'partial' if got > 0.005 else ('overdue' if p['due'] and p['due'] < today else 'pending')
        if st == 'partial' and p['due'] and p['due'] < today:
            st = 'overdue'
        db.update(c, 'sd_pay_plan', p['id'], {'received': K.r2(got), 'status': st}, raw=True)
    amount = k['amount'] or 0
    upd = {'ordered': K.r2(ordered), 'received': received, 'exec_pct': K.r2(ordered / amount * 100) if amount else None}
    if k['status'] == 'active':
        if amount and ordered >= amount - 0.01 and received >= amount - 0.01:
            upd['status'] = 'done'
        elif k['end'] and k['end'] < today:
            upd['status'] = 'expired'
    db.update(c, 'sd_contract', k['id'], upd, raw=True)
    return db.get(c, 'sd_contract', k['id'])


@action('sd_contract', 'refresh')
def _refresh(c, k, body, user):
    k = refresh(c, k)
    return {'msg': _tr('已下单 {o:,.2f}（执行率 {p}），已回款 {r:,.2f}', o=k['ordered'] or 0, p='—' if k['exec_pct'] is None else f"{k['exec_pct']:g}%", r=k['received'] or 0)}


@action('sd_contract', 'terminate')
def _terminate(c, k, body, user):
    db.update(c, 'sd_contract', k['id'], {'status': 'terminated', 'terms': ((k['terms'] or '') + _tr('\n终止：{r}', r=body.get('reason') or '')).strip()}, raw=True)
    return {'msg': _tr('合同已终止')}


def refresh_all(c):
    t = TABLES['sd_contract']
    for k in db.rows(c, 'sd_contract', t.c.status.in_(('active', 'done', 'expired'))):
        refresh(c, k)
