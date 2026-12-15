"""销售工作台接口：总览、客户 360、信用总览、业绩（业务员 / 团队 / 区域 / 渠道）、询价报价漏斗、交期预警、库存预留、取价试算、参数、批量评估 / 重算 / 催收、AI 分析。"""
from collections import defaultdict
from datetime import timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException

from .. import db, perms
from ..crud import attach_labels, out
from ..i18n import _tr
from ..schema import TABLES
from . import ai_sd, common as K, credit as CR, crm, orders, quote, service

router = APIRouter()
R_SO = perms.require('sales.sales_order.read')
W_SO = perms.require('sales.sales_order.update')


def _count(c, ent, *conds):
    t = TABLES[ent]
    q = sa.select(sa.func.count()).select_from(t)
    if conds:
        q = q.where(sa.and_(*conds))
    return c.execute(q).scalar() or 0


@router.get('/api/sd/overview')
def overview(user=Depends(R_SO)):
    with db.engine.connect() as c:
        pt, ct, it, qt = TABLES['sd_cust_profile'], TABLES['sd_credit'], TABLES['sd_inquiry'], TABLES['quotation']
        stage, grade = defaultdict(int), defaultdict(int)
        for p in db.rows(c, 'sd_cust_profile'):
            stage[p['stage'] or 'prospect'] += 1
            grade[p['grade'] or '-'] += 1
        cm = TABLES['complaint']
        k = {'customers': _count(c, 'customer'), 'stage': dict(stage), 'grade': dict(grade),
             'credit_warn': _count(c, 'sd_credit', ct.c.status == 'warn'), 'credit_frozen': _count(c, 'sd_credit', ct.c.status == 'frozen'),
             'credit_hold': _count(c, 'sales_order', TABLES['sales_order'].c.status == 'credit_hold'),
             'inquiry_open': _count(c, 'sd_inquiry', it.c.status.in_(('new', 'quoting'))), 'quotes_sent': _count(c, 'quotation', qt.c.status == 'sent'),
             'contracts': _count(c, 'sd_contract', TABLES['sd_contract'].c.status == 'active'), 'reserves': _count(c, 'sd_reserve', TABLES['sd_reserve'].c.status == 'active'),
             'pod_pending': _count(c, 'sd_pod', TABLES['sd_pod'].c.status.in_(('pending', 'disputed'))),
             'dunning_open': _count(c, 'sd_dunning_log', TABLES['sd_dunning_log'].c.status.in_(('open', 'promised'))),
             'changes': _count(c, 'sd_order_change', TABLES['sd_order_change'].c.status.in_(('draft', 'submitted', 'approved'))),
             'complaint_overdue': _count(c, 'complaint', cm.c.overdue.is_(True), cm.c.status != 'closed'),
             'blacklist': _count(c, 'sd_blacklist', TABLES['sd_blacklist'].c.status == 'active'),
             'cert_alert': _count(c, 'sd_cust_cert', TABLES['sd_cust_cert'].c.status.in_(('expiring', 'expired')))}
        top = attach_labels(c, 'sd_cust_profile', db.rows(c, 'sd_cust_profile', order=pt.c.revenue_12m.desc(), limit=10))
        due = orders.due_warnings(c)
        for d in due:
            d['material_label'] = K.mat_label(c, d['material'])
    return {'kpi': k, 'top': out(top), 'due': due[:50]}


@router.get('/api/sd/customer/{cid}')
def customer360(cid: int, user=Depends(R_SO)):
    with db.engine.connect() as c:
        cu = db.get(c, 'customer', cid)
        if not cu:
            raise HTTPException(404, _tr('客户不存在'))
        so = TABLES['sales_order']

        def lst(ent, *conds, n=20):
            t = TABLES[ent]
            return out(attach_labels(c, ent, db.rows(c, ent, *conds, order=t.c.id.desc(), limit=n)))
        from ..erp import finance
        age = finance.ageing(c, 'ar', partner=cid)['rows']
        return {'customer': out([cu])[0], 'profile': out([K.profile(c, cid)])[0] if K.profile(c, cid) else None, 'credit': CR.credit_of(c, cid),
                'blacklist': (lambda b: out([b])[0] if b else None)(crm.blacklist_hit(c, cid)),
                'addresses': lst('sd_address', TABLES['sd_address'].c.customer == cid), 'partners': lst('sd_partner_fn', TABLES['sd_partner_fn'].c.customer == cid),
                'certs': lst('sd_cust_cert', TABLES['sd_cust_cert'].c.customer == cid), 'orders': lst('sales_order', so.c.customer == cid),
                'quotes': lst('quotation', TABLES['quotation'].c.customer == cid), 'inquiries': lst('sd_inquiry', TABLES['sd_inquiry'].c.customer == cid),
                'contracts': lst('sd_contract', TABLES['sd_contract'].c.customer == cid), 'dunning': lst('sd_dunning_log', TABLES['sd_dunning_log'].c.customer == cid),
                'complaints': lst('complaint', TABLES['complaint'].c.customer.in_([x for x in (cu['name'], cu['short_name'], cu['code']) if x])),
                'ageing': age[0] if age else None}


@router.get('/api/sd/credit')
def credit_list(user=Depends(R_SO)):
    with db.engine.connect() as c:
        res = []
        ids = {r['customer'] for r in db.rows(c, 'sd_credit')} | {cu['id'] for cu in db.rows(c, 'customer') if cu['credit_limit']}
        for cid in sorted(ids):
            x = CR.credit_of(c, cid)
            x['customer'] = cid
            x['customer_label'] = K.cust_label(c, cid)
            cr = db.get(c, 'sd_credit', customer=cid)
            x['status'] = (cr or {}).get('status') or ('warn' if x['limit'] and (x['available'] or 0) < x['limit'] * K.pf(c, 'sd_credit_warn_pct') / 100 else 'normal')
            x['id'] = (cr or {}).get('id')
            x['use_pct'] = K.r2(x['exposure'] / x['limit'] * 100) if x['limit'] else None
            res.append(x)
    return sorted(res, key=lambda r: -(r['use_pct'] or 0))


@router.get('/api/sd/performance')
def performance(by: str = 'rep', days: int = 365, user=Depends(R_SO)):
    """近 N 天已确认订单的价税合计：按业务员 / 团队 / 区域 / 渠道 / 客户等级 汇总，对比指标。"""
    if by not in ('rep', 'team', 'region', 'channel', 'grade'):
        raise HTTPException(400, _tr('by 只能是 rep / team / region / channel / grade'))
    with db.engine.connect() as c:
        so = TABLES['sales_order']
        since = K.today() - timedelta(days=days)
        agg = defaultdict(lambda: {'orders': 0, 'amount': 0.0, 'customers': set()})
        for o in db.rows(c, 'sales_order', so.c.status.in_(('confirmed', 'partial', 'shipped', 'closed')), so.c.order_date >= since):
            pr = K.profile(c, o['customer']) or {}
            if by == 'team':
                rep = db.get(c, 'sd_rep', o.get('rep') or pr.get('rep')) if (o.get('rep') or pr.get('rep')) else None
                key = (rep or {}).get('team') or pr.get('team')
            elif by == 'grade':
                key = pr.get('grade')
            else:
                key = o.get(by) or pr.get(by)
            a = agg[key]
            a['orders'] += 1
            a['amount'] += o['total'] or 0
            a['customers'].add(o['customer'])
        ent = {'rep': 'sd_rep', 'team': 'sd_team', 'region': 'sd_region', 'channel': 'sd_channel'}.get(by)
        rows = []
        for k, a in agg.items():
            tgt = None
            name = k or _tr('（未分配）')
            if ent and k:
                r = db.get(c, ent, k) or {}
                name = r.get('name') or name
                tgt = r.get('quota') if by == 'rep' else r.get('target')
            rows.append({'key': k, 'name': name, 'orders': a['orders'], 'amount': K.r2(a['amount']), 'customers': len(a['customers']), 'target': tgt,
                         'rate': K.r2(a['amount'] / tgt * 100) if tgt else None})
    return sorted(rows, key=lambda r: -r['amount'])


@router.get('/api/sd/funnel')
def funnel(days: int = 180, user=Depends(R_SO)):
    with db.engine.connect() as c:
        since = K.today() - timedelta(days=days)
        it, qt, so = TABLES['sd_inquiry'], TABLES['quotation'], TABLES['sales_order']
        iq = db.rows(c, 'sd_inquiry', sa.or_(it.c.inquiry_date >= since, it.c.inquiry_date.is_(None)))
        qs = db.rows(c, 'quotation', qt.c.quote_date >= since)
        latest = [q for q in qs if q.get('status') != 'superseded']
        st = defaultdict(int)
        for q in latest:
            st[q['status']] += 1
        won, lost = st['accepted'], st['lost']
        orders_n = _count(c, 'sales_order', so.c.order_date >= since, so.c.status != 'cancelled')
        reasons = defaultdict(int)
        for q in latest:
            if q['status'] == 'lost':
                r = (q['remark'] or '').split(_tr('未成交：'))[-1].strip()[:30] or _tr('（没写原因）')
                reasons[r] += 1
        return {'inquiries': len(iq), 'inquiry_status': {k: sum(1 for x in iq if x['status'] == k) for k in ('new', 'quoting', 'quoted', 'won', 'lost')},
                'quotes': len(latest), 'quote_status': dict(st), 'versions': len(qs) - len(latest), 'orders': orders_n,
                'win_rate': K.r2(won / (won + lost) * 100) if won + lost else None, 'lost_reasons': dict(reasons)}


@router.get('/api/sd/due')
def due(user=Depends(R_SO)):
    with db.engine.connect() as c:
        rows = orders.due_warnings(c)
        for d in rows:
            d['material_label'] = K.mat_label(c, d['material'])
    return rows


@router.get('/api/sd/reserves')
def reserves(user=Depends(R_SO)):
    with db.engine.connect() as c:
        t = TABLES['sd_reserve']
        agg = {}
        for r in db.rows(c, 'sd_reserve', t.c.status == 'active'):
            a = agg.setdefault(r['material'], {'material': r['material'], 'reserved': 0.0, 'orders': set()})
            a['reserved'] += (r['qty'] or 0) - (r['qty_used'] or 0)
            a['orders'].add(r['sales_order'])
        res = []
        for m, a in agg.items():
            oh = K.onhand(c, m)
            res.append({'material': m, 'material_label': K.mat_label(c, m), 'onhand': K.r4(oh), 'reserved': K.r4(a['reserved']), 'free': K.r4(oh - a['reserved']),
                        'orders': len(a['orders'])})
    return sorted(res, key=lambda r: r['free'])


@router.get('/api/sd/price')
def price(customer: int, material: int, qty: float = 1, user=Depends(R_SO)):
    """取价试算：内置 ERP 的价目 → 叠加价格策略 → 最低限价、单件成本、毛利。"""
    from ..erp import core
    with db.engine.connect() as c:
        p, tax, src = core.sales_price(c, customer, material, qty)
        _, used, minp = crm.apply_rules(c, customer, material, qty, K.today(), p)
        uc, csrc = quote.cost_of(c, material)
        return {'price': p, 'tax_rate': tax, 'source': src, 'rules': used, 'min_price': minp, 'unit_cost': K.r4(uc), 'cost_src': csrc,
                'margin_pct': K.r2((p - uc) / p * 100) if p else None}


@router.get('/api/sd/params')
def params_get(user=Depends(R_SO)):
    with db.engine.connect() as c:
        return [{'key': k, 'value': K.p(c, k), 'default': d, 'group': g, 'group_label': _tr(K.GROUPS[g]), 'label': _tr(lbl)} for k, (d, g, lbl) in K.PARAMS.items()]


@router.put('/api/sd/params')
def params_put(body: dict = Body(...), user=Depends(perms.require('system.setting.update'))):
    with db.engine.begin() as c:
        for k, v in (body or {}).items():
            if k not in K.PARAMS:
                raise HTTPException(400, _tr('没有这个参数：{k}', k=k))
            db.set_setting(c, k, str(v), _tr(K.PARAMS[k][2])[:190])
    return {'ok': True, 'msg': _tr('已保存')}


@router.post('/api/sd/evaluate')
def evaluate_all(user=Depends(W_SO)):
    with db.engine.begin() as c:
        n = crm.evaluate_all(c)
    return {'msg': _tr('已评估 {n} 个客户', n=n)}


@router.post('/api/sd/credit/recalc')
def credit_recalc(user=Depends(W_SO)):
    with db.engine.begin() as c:
        n = CR.recalc_all(c)
    return {'msg': _tr('已重算 {n} 个信用档案', n=n)}


@router.post('/api/sd/dunning/run')
def dunning_run(user=Depends(W_SO)):
    with db.engine.begin() as c:
        n = service.dunning(c)
    return {'msg': _tr('新增 {n} 条催收记录', n=n)}


@router.post('/api/sd/ai/{entity}/{rid}')
def ai(entity: str, rid: int, user=Depends(R_SO)):
    if entity not in ai_sd.FN:
        raise HTTPException(404, _tr('没有这个分析'))
    with db.engine.connect() as c:
        row = db.get(c, entity, rid)
        if not row:
            raise HTTPException(404, _tr('记录不存在'))
        return {'text': ai_sd.analyze(c, entity, row)}


# ───────────────────────── 数据报表：销售收入 / 客户排名 / 产品结构 / 准时交付 / 应收回款 / 订单执行跟踪 ─────────────────────────
def _late_map(c):
    """交货计划的逾期发货数（内置 ERP 记在 erp_postback：sched_late:{id}）。"""
    from ..schema import ERP_TABLES
    t = ERP_TABLES.get('erp_postback')
    if t is None:
        return {}
    res = {}
    for k, v in c.execute(sa.select(t.c.key, t.c.value).where(t.c.key.like('sched_late:%'))):
        try:
            res[int(k.split(':', 1)[1])] = float(v or 0)
        except ValueError:
            pass
    return res


DIMS = ('month', 'customer', 'product', 'rep', 'region', 'channel', 'grade')


@router.get('/api/sd/analysis')
def analysis(dim: str = 'month', days: int = 365, user=Depends(R_SO)):
    """按维度汇总近 N 天已确认订单：订单数、数量、未税金额、价税合计、占比、排名与 ABC；同一维度的准时交付（到期的交货计划：按期发完的比例、逾期数量）。"""
    if dim not in DIMS:
        raise HTTPException(400, _tr('dim 只能是 {d}', d=' / '.join(DIMS)))
    with db.engine.connect() as c:
        so, sl, sch = TABLES['sales_order'], TABLES['so_line'], TABLES['so_schedule']
        since = K.today() - timedelta(days=days)
        prof = {p['customer']: p for p in db.rows(c, 'sd_cust_profile')}

        def key_of(o, mat):
            pr = prof.get(o['customer']) or {}
            if dim == 'month':
                return str(o['order_date'])[:7]
            if dim == 'customer':
                return o['customer']
            if dim == 'product':
                return mat
            if dim == 'grade':
                return pr.get('grade')
            return o.get(dim) or pr.get(dim)
        agg = defaultdict(lambda: {'orders': set(), 'qty': 0.0, 'amount': 0.0, 'total': 0.0, 'due_n': 0, 'ontime_n': 0, 'late_qty': 0.0})
        q = sa.select(so, sl.c.id.label('line_id'), sl.c.material, sl.c.qty.label('lq'), sl.c.price.label('lp'), sl.c.tax_rate.label('lt')).join(sl, sl.c.sales_order == so.c.id).where(
            so.c.status.in_(('confirmed', 'partial', 'shipped', 'closed')) & (so.c.order_date >= since) & (sl.c.status != 'cancelled'))
        line_key = {}
        for r in c.execute(q).mappings():
            k = key_of(r, r['material'])
            a = agg[k]
            a['orders'].add(r['id'])
            a['qty'] += r['lq'] or 0
            amt = (r['lq'] or 0) * (r['lp'] or 0)
            a['amount'] += amt
            a['total'] += amt * (1 + (r['lt'] or 0) / 100)
            line_key[r['line_id']] = k
        late = _late_map(c)
        today = K.today()
        for s in db.rows(c, 'so_schedule', sch.c.so_line.in_(list(line_key) or [-1])):
            if not s['due'] or s['due'] > today:
                continue
            a = agg[line_key[s['so_line']]]
            a['due_n'] += 1
            lq = late.get(s['id'], 0.0)
            if (s['qty_shipped'] or 0) + 1e-9 >= (s['qty'] or 0) and lq <= 1e-9:
                a['ontime_n'] += 1
            a['late_qty'] += lq + max(0.0, (s['qty'] or 0) - (s['qty_shipped'] or 0))
        ent = {'customer': 'customer', 'product': 'material', 'rep': 'sd_rep', 'region': 'sd_region', 'channel': 'sd_channel'}.get(dim)
        tot = sum(a['total'] for a in agg.values()) or 1
        rows_ = []
        for k, a in agg.items():
            if ent and k:
                name = (K.cust_label(c, k) if ent == 'customer' else K.mat_label(c, k) if ent == 'material' else (db.get(c, ent, k) or {}).get('name')) or str(k)
            else:
                name = k or _tr('（未分配）')
            rows_.append({'key': k, 'name': name, 'orders': len(a['orders']), 'qty': K.r4(a['qty']), 'amount': K.r2(a['amount']), 'total': K.r2(a['total']),
                          'share': K.r2(a['total'] / tot * 100), 'due_n': a['due_n'], 'ontime_n': a['ontime_n'],
                          'ontime_pct': K.r2(a['ontime_n'] / a['due_n'] * 100) if a['due_n'] else None, 'late_qty': K.r4(a['late_qty'])})
    rows_.sort(key=lambda r: str(r['key']) if dim == 'month' else -r['total'])
    if dim != 'month':
        cum = 0.0
        for i, r in enumerate(rows_):
            cum += r['share']
            r['rank'] = i + 1
            r['abc'] = 'A' if cum <= 80 + 1e-9 or i == 0 else 'B' if cum <= 95 else 'C'
    return rows_


@router.get('/api/sd/ar')
def ar(days: int = 90, user=Depends(R_SO)):
    """应收回款：每个客户的账龄（内置 ERP 口径）、逾期、近 N 天发货与回款、回款率、应收周转天数（DSO）、催收中的记录数。"""
    from ..erp import finance
    with db.engine.connect() as c:
        age = finance.ageing(c, 'ar')
        since = K.today() - timedelta(days=days)
        dt, rc, lt = TABLES['delivery_order'], TABLES['ar_receipt'], TABLES['sd_dunning_log']
        res = []
        for r in age['rows']:
            cid = r['partner']
            shipped = float(c.execute(sa.select(sa.func.coalesce(sa.func.sum(dt.c.total), 0)).where((dt.c.customer == cid) & (dt.c.status == 'posted') & (dt.c.ship_date >= since))).scalar() or 0)
            got = float(c.execute(sa.select(sa.func.coalesce(sa.func.sum(rc.c.amount), 0)).where((rc.c.customer == cid) & (rc.c.receipt_date >= since))).scalar() or 0)
            dun = c.execute(sa.select(sa.func.count()).select_from(lt).where((lt.c.customer == cid) & lt.c.status.in_(('open', 'promised')))).scalar() or 0
            res.append({**{k: v for k, v in r.items() if k != 'detail'}, 'shipped': K.r2(shipped), 'received': K.r2(got),
                        'collect_pct': K.r2(got / shipped * 100) if shipped else None, 'dso': K.r2(r['total'] / (shipped / days)) if shipped else None, 'dunning': dun})
    return {'as_of': age['as_of'], 'buckets': age['buckets'], 'rows': res, 'total': age['total']}


@router.get('/api/sd/tracking')
def tracking(customer: int | None = None, open_only: bool = True, user=Depends(R_SO)):
    """订单执行跟踪：每条订单行 → 预留 / 工单 / 发货 / 签收 / 开票，判断卡在哪一步。"""
    with db.engine.connect() as c:
        so, sl = TABLES['sales_order'], TABLES['so_line']
        sts = ('credit_hold', 'confirmed', 'partial') if open_only else ('credit_hold', 'confirmed', 'partial', 'shipped', 'closed')
        conds = [so.c.status.in_(sts), sl.c.status != 'cancelled']
        if customer:
            conds.append(so.c.customer == customer)
        q = sa.select(sl, so.c.code.label('so_code'), so.c.customer, so.c.status.label('so_status'), so.c.id.label('so_id')).join(so, so.c.id == sl.c.sales_order).where(
            sa.and_(*conds)).order_by(sl.c.due, so.c.id).limit(500)
        dl, do = TABLES['delivery_line'], TABLES['delivery_order']
        res = []
        for r in c.execute(q).mappings():
            left = (r['qty'] or 0) - (r['qty_shipped'] or 0)
            rsv = orders.line_reserved(c, r['id'])
            wo = db.get(c, 'work_order', r['work_order']) if r['work_order'] else None
            dids = [x for (x,) in c.execute(sa.select(sa.distinct(dl.c.delivery_order)).join(do, do.c.id == dl.c.delivery_order).where((dl.c.so_line == r['id']) & (do.c.status == 'posted')))]
            pods = [p for d in dids for p in db.rows(c, 'sd_pod', delivery_order=d)]
            dels = [db.get(c, 'delivery_order', d) for d in dids]
            inv = sum((d['invoiced'] or 0) for d in dels)
            tot = sum((d['total'] or 0) for d in dels)
            if r['so_status'] == 'credit_hold':
                st = 'credit_hold'
            elif left > 1e-9:
                if wo and wo['status'] in ('released', 'in_progress'):
                    st = 'making'
                elif wo and wo['status'] == 'draft':
                    st = 'to_make'
                elif rsv + 1e-9 >= left:
                    st = 'ready' if not r['qty_shipped'] else 'partial'
                else:
                    st = 'partial' if r['qty_shipped'] else 'to_stock'
            elif any(p['status'] == 'disputed' for p in pods):
                st = 'disputed'
            elif any(p['status'] == 'pending' for p in pods):
                st = 'to_sign'
            elif tot and inv + 0.01 < tot:
                st = 'to_invoice'
            else:
                st = 'invoiced'
            due = K.as_date(r['due'])
            res.append({'so': r['so_id'], 'so_code': r['so_code'], 'customer': r['customer'], 'customer_label': K.cust_label(c, r['customer']), 'line': r['id'], 'seq': r['seq'],
                        'material': r['material'], 'material_label': K.mat_label(c, r['material']), 'qty': r['qty'], 'shipped': r['qty_shipped'] or 0, 'reserved': K.r4(rsv),
                        'due': str(due) if due else None, 'late': bool(due and due < K.today() and left > 1e-9), 'wo': wo['code'] if wo else None,
                        'wo_status': wo['status'] if wo else None, 'wo_done': (wo or {}).get('qty_done'), 'deliveries': len(dids),
                        'pods_signed': sum(1 for p in pods if p['status'] == 'signed'), 'pods': len(pods), 'invoiced': K.r2(inv), 'shipped_amt': K.r2(tot), 'stage': st})
    return res
