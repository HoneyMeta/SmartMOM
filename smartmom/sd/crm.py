"""客户经营与信用：经营档案评估（生命周期 / 分级 / 业绩）、证照到期、黑名单、信用额度与占用口径、信用检查规则（订单确认 / 发货 / 报价），
价格策略（取价时叠加折扣 / 加价 / 固定价，最低限价），订单保存前的默认值与检查（伙伴功能、地址、订单类型、最小订货量、销售状态、限价）。
对内置 ERP 的接入都是包装（订单确认、发货过账、取价、保存前钩子），没装本模块时 ERP 照旧。"""
import contextvars
from collections import defaultdict
from datetime import timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..db import clock
from ..i18n import _tr
from ..schema import TABLES
from . import common as K

ON_SAVE: dict = {}
_SKIP_CREDIT = contextvars.ContextVar('sd_skip_credit', default=False)


def on_save(*ents):
    def deco(fn):
        for e in ents:
            ON_SAVE.setdefault(e, []).append(fn)
        return fn
    return deco


# ───────────────────────── 客户经营档案 ─────────────────────────
def _orders(c, cid, since=None):
    so = TABLES['sales_order']
    conds = [so.c.customer == cid, so.c.status.in_(('confirmed', 'partial', 'shipped', 'closed'))]
    if since:
        conds.append(so.c.order_date >= since)
    return db.rows(c, 'sales_order', *conds)


def evaluate(c, cid):
    """评估一个客户：首单 / 最近下单、近 12 月订单数和销售额、逾期应收、准时交付率、得分 → 等级；按下单时间推生命周期（停用的不动）。"""
    pr = K.profile(c, cid)
    if not pr:
        pid = db.insert(c, 'sd_cust_profile', {'customer': cid, 'stage': 'prospect'})
        pr = db.get(c, 'sd_cust_profile', pid)
    allo = _orders(c, cid)
    today = K.today()
    since = today - timedelta(days=365)
    recent = [o for o in allo if o['order_date'] and o['order_date'] >= since]
    rev = sum(o['total'] or 0 for o in recent)
    first = min((o['order_date'] for o in allo if o['order_date']), default=None)
    last = max((o['order_date'] for o in allo if o['order_date']), default=None)
    from .credit import overdue_of
    od_amt, od_days = overdue_of(c, cid)
    # 准时交付：近 12 月已发完的交货计划，发货日期 ≤ 交期
    sch, so = TABLES['so_schedule'], TABLES['sales_order']
    tot = ok = 0
    for due, q, sh in c.execute(sa.select(sch.c.due, sch.c.qty, sch.c.qty_shipped).join(so, so.c.id == sch.c.sales_order).where(
            (so.c.customer == cid) & (sch.c.due >= since) & (sch.c.due <= today))):
        tot += 1
        ok += 1 if (sh or 0) + 1e-9 >= (q or 0) else 0
    ontime = K.r2(ok / tot * 100) if tot else None
    a, b, c_ = K.pf(c, 'sd_grade_a'), K.pf(c, 'sd_grade_b'), K.pf(c, 'sd_grade_c')
    grade = 'A' if rev >= a else 'B' if rev >= b else 'C' if rev >= c_ else 'D'
    if od_days > 60 and grade in ('A', 'B'):
        grade = {'A': 'B', 'B': 'C'}[grade]                                   # 长期逾期降一级
    score = K.r2(min(100.0, rev / max(a, 1) * 60) + (ontime or 0) * 0.2 + (20 if od_days == 0 else max(0, 20 - od_days / 3)))
    stage = pr['stage']
    if stage != 'disabled':
        if not allo:
            stage = 'prospect'
        elif last and (today - last).days > K.pf(c, 'sd_lost_days'):
            stage = 'lost'
        elif last and (today - last).days > K.pf(c, 'sd_dormant_days'):
            stage = 'dormant'
        elif first and (today - first).days < 90 and len(allo) <= 2:
            stage = 'trial'
        elif grade == 'A':
            stage = 'key'
        else:
            stage = 'active'
    db.update(c, 'sd_cust_profile', pr['id'], {'first_order': first, 'last_order': last, 'orders_12m': len(recent), 'revenue_12m': K.r2(rev), 'overdue_amt': K.r2(od_amt),
                                               'ontime_pct': ontime, 'score': score, 'grade': grade, 'stage': stage, 'calc_at': clock.now()}, raw=True)
    return db.get(c, 'sd_cust_profile', pr['id'])


def evaluate_all(c):
    n = 0
    for cu in db.rows(c, 'customer'):
        evaluate(c, cu['id'])
        n += 1
    # 业务员 / 团队业绩（近 12 月，按客户档案的业务员）
    reps = defaultdict(float)
    for pr in db.rows(c, 'sd_cust_profile'):
        if pr['rep']:
            reps[pr['rep']] += pr['revenue_12m'] or 0
    teams = defaultdict(float)
    for r in db.rows(c, 'sd_rep'):
        v = reps.get(r['id'], 0.0)
        db.update(c, 'sd_rep', r['id'], {'achieved': K.r2(v), 'rate': K.r2(v / r['quota'] * 100) if r['quota'] else None}, raw=True)
        if r['team']:
            teams[r['team']] += v
    for t in db.rows(c, 'sd_team'):
        v = teams.get(t['id'], 0.0)
        db.update(c, 'sd_team', t['id'], {'achieved': K.r2(v), 'rate': K.r2(v / t['target'] * 100) if t['target'] else None}, raw=True)
    return n


@action('sd_cust_profile', 'evaluate')
def _evaluate(c, pr, body, user):
    pr = evaluate(c, pr['customer'])
    return {'msg': _tr('{g} 级 · {s}；近 12 月 {n} 单 {r:,.2f}，逾期 {o:,.2f}', g=pr['grade'], s=_tr({'prospect': '潜在', 'trial': '试单', 'active': '正式', 'key': '重点',
                                                                                          'dormant': '休眠', 'lost': '流失', 'disabled': '停用'}[pr['stage']]),
                       n=pr['orders_12m'] or 0, r=pr['revenue_12m'] or 0, o=pr['overdue_amt'] or 0)}


@action('sd_cust_profile', 'disable')
def _disable(c, pr, body, user):
    db.update(c, 'sd_cust_profile', pr['id'], {'stage': 'disabled', 'disable_reason': body.get('reason') or pr['disable_reason']}, raw=True)
    db.update(c, 'customer', pr['customer'], {'active': False}, raw=True)
    return {'msg': _tr('已停用：这个客户不能再下订单')}


@action('sd_cust_profile', 'reactivate')
def _reactivate(c, pr, body, user):
    db.update(c, 'customer', pr['customer'], {'active': True}, raw=True)
    db.update(c, 'sd_cust_profile', pr['id'], {'stage': 'active', 'disable_reason': None}, raw=True)
    evaluate(c, pr['customer'])
    return {'msg': _tr('已恢复')}


@on_save('sd_cust_profile')
def _profile_saved(c, rid, user, op):
    pr = db.get(c, 'sd_cust_profile', rid)
    if op == 'create':
        evaluate(c, pr['customer'])


# ───────────────────────── 地址 / 伙伴功能 / 证照 / 黑名单 ─────────────────────────
@on_save('sd_address')
def _addr_saved(c, rid, user, op):
    a = db.get(c, 'sd_address', rid)
    if a['is_default']:
        t = TABLES['sd_address']
        for o in db.rows(c, 'sd_address', t.c.customer == a['customer'], t.c.id != rid, t.c.is_default.is_(True)):
            if o['kind'] == a['kind'] or 'both' in (o['kind'], a['kind']):
                db.update(c, 'sd_address', o['id'], {'is_default': False}, raw=True)


@on_save('sd_partner_fn')
def _pf_saved(c, rid, user, op):
    f = db.get(c, 'sd_partner_fn', rid)
    if f['is_default']:
        t = TABLES['sd_partner_fn']
        for o in db.rows(c, 'sd_partner_fn', t.c.customer == f['customer'], t.c.func == f['func'], t.c.id != rid, t.c.is_default.is_(True)):
            db.update(c, 'sd_partner_fn', o['id'], {'is_default': False}, raw=True)


def cert_calc(c, cid_row):
    x = cid_row if isinstance(cid_row, dict) else db.get(c, 'sd_cust_cert', cid_row)
    days = (x['valid_to'] - K.today()).days if x['valid_to'] else None
    st = 'valid' if days is None or days > K.pf(c, 'sd_cert_warn_days') else ('expiring' if days >= 0 else 'expired')
    db.update(c, 'sd_cust_cert', x['id'], {'days_left': days, 'status': st}, raw=True)
    return st


@on_save('sd_cust_cert')
def _cert_saved(c, rid, user, op):
    cert_calc(c, rid)


def blacklist_hit(c, cid):
    """客户（或同名 / 同税号）在生效的黑名单上：返回最严的一条或 None。"""
    cu = db.get(c, 'customer', cid) or {}
    t = TABLES['sd_blacklist']
    today = K.today()
    hits = []
    for b in db.rows(c, 'sd_blacklist', t.c.status == 'active'):
        if b['date_from'] and b['date_from'] > today or b['date_to'] and b['date_to'] < today:
            continue
        if b['customer'] == cid or (b['tax_no'] and b['tax_no'] == cu.get('tax_no')) or (b['name'] and b['name'] == cu.get('name')):
            hits.append(b)
    order = {'block': 0, 'approval': 1, 'warn': 2}
    return min(hits, key=lambda b: order[b['level']]) if hits else None


@action('sd_blacklist', 'lift')
def _lift(c, b, body, user):
    db.update(c, 'sd_blacklist', b['id'], {'status': 'lifted', 'lifted_by': K.who(user), 'date_to': K.today(),
                                           'evidence': (b['evidence'] or '') + ('\n' + _tr('解除：{r}', r=body.get('reason')) if body.get('reason') else '')}, raw=True)
    return {'msg': _tr('已解除')}


# ───────────────────────── 价格策略 ─────────────────────────
def _rules_for(c, customer, material, qty, on):
    pr = K.profile(c, customer) or {}
    t = TABLES['sd_price_rule']
    out = []
    for r in db.rows(c, 'sd_price_rule', t.c.status == 'active', order=t.c.priority):
        if r['valid_from'] and r['valid_from'] > on or r['valid_to'] and r['valid_to'] < on:
            continue
        if r['customer'] and r['customer'] != customer or r['material'] and r['material'] != material:
            continue
        if r['grade'] and r['grade'] != pr.get('grade') or r['channel'] and r['channel'] != pr.get('channel') or r['region'] and r['region'] != pr.get('region'):
            continue
        if (qty or 0) + 1e-9 < (r['qty_from'] or 0):
            continue
        out.append(r)
    return out


def apply_rules(c, customer, material, qty, on, base):
    """在基础价上按价格策略算：不可叠加的取优先级最高的一条，可叠加的依次叠上。返回 (价格, [策略编码], 最低限价|None)。"""
    rs = _rules_for(c, customer, material, qty, on)
    minp = max((r['value'] for r in rs if r['kind'] == 'min_price'), default=None)
    price, used = base, []
    first = next((r for r in rs if r['kind'] != 'min_price' and not r['stack']), None)
    for r in ([first] if first else []) + [r for r in rs if r['kind'] != 'min_price' and r['stack']]:
        if r['kind'] == 'discount':
            price = price * (1 - (r['value'] or 0) / 100)
        elif r['kind'] == 'markup':
            price = price * (1 + (r['value'] or 0) / 100)
        elif r['kind'] == 'fixed':
            price = r['value'] or 0
        used.append(r['code'])
    return K.r4(price), used, minp


def wrap_price():
    from ..erp import core
    orig = core.sales_price
    if getattr(orig, '_sd', False):
        return

    def sales_price(c, customer, material, q=0, on=None):
        price, tr, src = orig(c, customer, material, q, on)
        if 'sd_price_rule' not in TABLES or not customer:
            return price, tr, src
        p2, used, _ = apply_rules(c, int(customer), int(material), float(q or 0), K.as_date(on) or K.today(), price)
        if used:
            return p2, tr, src + _tr(' + 价格策略 {c}', c=', '.join(used))
        return price, tr, src
    sales_price._sd = True
    core.sales_price = sales_price


# ───────────────────────── 订单保存前：默认值与检查 ─────────────────────────
def before_so(c, h, lines, user, new):
    cid = h.get('customer')
    if not cid:
        return
    pr = K.profile(c, cid) or {}
    if pr.get('stage') == 'disabled':
        raise HTTPException(409, _tr('客户 {c} 已停用：{r}', c=K.cust_label(c, cid), r=pr.get('disable_reason') or ''))
    ot = db.get(c, 'sd_order_type', h['order_type']) if h.get('order_type') else None
    if ot and ot['kind'] in ('sample', 'reissue') or (ot and ot['free']):
        h['free'] = True
    if ot and ot['mto'] and h.get('mto') is None:
        h['mto'] = True
    for k in ('region', 'channel', 'rep'):
        if not h.get(k) and pr.get(k):
            h[k] = pr[k]
    if not h.get('bill_to'):
        h['bill_to'] = K.partner_of(c, cid, 'bill_to')
    if not h.get('payer'):
        h['payer'] = K.partner_of(c, cid, 'payer')
    if not h.get('ship_addr'):
        a = K.default_address(c, K.partner_of(c, cid, 'ship_to') or cid, 'ship') or K.default_address(c, cid, 'ship')
        if a:
            h['ship_addr'] = a['id']
            h['delivery_method'] = h.get('delivery_method') or a.get('delivery_method')
    if h.get('ship_addr') and not h.get('ship_to'):
        h['ship_to'] = K.addr_text(db.get(c, 'sd_address', h['ship_addr']))[:190]
    if not h.get('salesman') and h.get('rep'):
        h['salesman'] = (db.get(c, 'sd_rep', h['rep']) or {}).get('name')
    moq_mode, min_mode = K.p(c, 'sd_moq_mode'), K.p(c, 'sd_min_price_mode')
    warns = []
    on = K.as_date(h.get('order_date')) or K.today()
    for ln in lines:
        mid = ln.get('material')
        if not mid:
            continue
        ms = db.get(c, 'sd_mat_sales', material=int(mid))
        if ms:
            if ms['sstatus'] == 'stopped':
                raise HTTPException(409, _tr('{m} 已停止销售', m=K.mat_label(c, mid)))
            if ms['sstatus'] == 'phase_out':
                warns.append(_tr('{m} 逐步停产中', m=K.mat_label(c, mid)))
            q = float(ln.get('qty') or 0)
            bad = (ms['moq'] and q + 1e-9 < ms['moq']) or (ms['multiple'] and abs(q / ms['multiple'] - round(q / ms['multiple'])) > 1e-6)
            if bad and moq_mode != 'off':
                msg = _tr('{m} 数量 {q:g} 不满足最小订货量 {a:g} / 倍数 {b:g}', m=K.mat_label(c, mid), q=q, a=ms['moq'] or 0, b=ms['multiple'] or 0)
                if moq_mode == 'block':
                    raise HTTPException(409, msg)
                warns.append(msg)
        if h.get('free'):
            ln['price'] = 0
            continue
        _, _, minp = apply_rules(c, int(cid), int(mid), float(ln.get('qty') or 0), on, float(ln.get('price') or 0))
        if minp is not None:
            ln['min_price'] = minp
            if ln.get('price') is not None and float(ln['price']) + 1e-9 < minp and min_mode != 'off':
                msg = _tr('{m} 单价 {p:g} 低于最低限价 {mp:g}', m=K.mat_label(c, mid), p=float(ln['price']), mp=minp)
                if min_mode == 'block':
                    raise HTTPException(409, msg)
                warns.append(msg)
    if warns:
        K.notify(c, _tr('订单提醒：{c}', c=h.get('code') or K.cust_label(c, cid)), '\n'.join(warns), role='sales', link='/sales/orders', level='warn')


def wrap_before_so():
    from ..erp import core
    orig = core.BEFORE_SAVE.get('sales_order')
    if getattr(orig, '_sd', False):
        return

    def fn(c, h, lines, user, new):
        if orig:
            orig(c, h, lines, user, new)
        before_so(c, h, lines, user, new)
    fn._sd = True
    core.BEFORE_SAVE['sales_order'] = fn


# ───────────────────────── 订单确认 / 发货：黑名单、证照、信用 ─────────────────────────
def checks(c, cid, point, amount=0.0, exclude=None, order_type=None):
    """[(处理, 说明)]：处理 = block / hold / warn。"""
    from .credit import decide
    out = []
    b = blacklist_hit(c, cid)
    if b:
        act = {'block': 'block', 'approval': 'hold', 'warn': 'warn'}[b['level']]
        out.append((act, _tr('黑名单 {c}：{r}', c=b['code'], r=b['reason'] or '')))
    t = TABLES['sd_cust_cert']
    for x in db.rows(c, 'sd_cust_cert', t.c.customer == cid):
        st = cert_calc(c, x)
        if st == 'expired':
            out.append(('block' if x['block'] else 'warn', _tr('证照已过期：{n}（{d}）', n=x['cert_no'] or x['ctype'], d=x['valid_to'])))
    if not (order_type and not order_type['credit_check']):
        payer = K.partner_of(c, cid, 'payer') or cid
        out += decide(c, payer, point, amount, exclude)
    return out


def wrap_actions():
    from .. import crud
    from ..erp import sales
    orig_conf = crud.ACTIONS.get(('sales_order', 'confirm'))
    if orig_conf and not getattr(orig_conf, '_sd', False):
        def confirm(c, so, body, user):
            ot = db.get(c, 'sd_order_type', so['order_type']) if so.get('order_type') else None
            cid = so.get('payer') or so['customer']
            res = checks(c, cid, 'order', so['total'] or 0, so['id'], ot)
            blocks = [m for a, m in res if a == 'block']
            holds = [m for a, m in res if a == 'hold']
            warns = [m for a, m in res if a == 'warn']
            if blocks:
                raise HTTPException(409, _tr('不能确认：') + _tr('；').join(blocks))
            if holds and so['status'] == 'draft':
                note = _tr('；').join(holds)
                db.update(c, 'sales_order', so['id'], {'status': 'credit_hold', 'credit_note': note[:190]}, raw=True)
                sales._log(c, so, 'confirm', {'status': ['draft', 'credit_hold']}, note, user)
                return {'msg': note + _tr('；已转“信用待批”，需要有“信用特批”权限的人批准'), 'status': 'credit_hold'}
            tok = _SKIP_CREDIT.set(True)
            try:
                r = orig_conf(c, so, body, user)
            finally:
                _SKIP_CREDIT.reset(tok)
            if warns:
                r['msg'] = (r.get('msg') or '') + _tr('（提醒：{w}）', w=_tr('；').join(warns))
            if ot and ot['reserve']:
                from .orders import reserve_order
                n = reserve_order(c, db.get(c, 'sales_order', so['id']), user)
                if n:
                    r['msg'] += _tr('；已预留库存 {n:g}', n=n)
            return r
        confirm._sd = True
        crud.ACTIONS[('sales_order', 'confirm')] = confirm
    orig_post = crud.ACTIONS.get(('delivery_order', 'post'))
    if orig_post and not getattr(orig_post, '_sd', False):
        def post(c, d, body, user):
            so = db.get(c, 'sales_order', d['sales_order']) if d.get('sales_order') else None
            ot = db.get(c, 'sd_order_type', so['order_type']) if so and so.get('order_type') else None
            if not (so and so.get('free')):
                res = checks(c, (so or {}).get('payer') or d['customer'], 'delivery', 0.0, None, ot)
                stop = [m for a, m in res if a in ('block', 'hold')]
                if stop:
                    raise HTTPException(409, _tr('不能发货：') + _tr('；').join(stop))
            from .orders import after_delivery, check_reserved
            check_reserved(c, d)
            if d.get('total') is None:            # 免费单据（样品 / 补发）金额全是 0 时表头合计还是空的
                db.update(c, 'delivery_order', d['id'], {'amount': 0, 'tax': 0, 'total': 0}, raw=True)
                d = db.get(c, 'delivery_order', d['id'])
            r = orig_post(c, d, body, user)
            after_delivery(c, db.get(c, 'delivery_order', d['id']), user)
            return r
        post._sd = True
        crud.ACTIONS[('delivery_order', 'post')] = post
    orig_credit = sales.credit
    if not getattr(orig_credit, '_sd', False):
        def credit(c, customer, extra=0.0, exclude=None):
            from .credit import credit_of
            cr = credit_of(c, customer, extra, exclude)
            if _SKIP_CREDIT.get():
                cr['over'] = False                    # 本模块已经按信用规则检查过
            return cr
        credit._sd = True
        sales.credit = credit
