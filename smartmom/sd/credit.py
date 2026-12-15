"""信用：占用口径（发货 / 开票 / 只算应收）、额度（正式 + 临时，没有信用档案时用客户主档的信用额度）、逾期、信用检查规则与按等级的信用政策、冻结 / 解冻 / 临时额度。"""
import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..db import clock
from ..i18n import _tr
from ..schema import TABLES
from . import common as K
from .crm import on_save


def _so_open(c, cid, exclude=None, draft=False):
    so, sl = TABLES['sales_order'], TABLES['so_line']
    sts = ('confirmed', 'partial', 'credit_hold') + (('draft',) if draft else ())
    q = sa.select(sl.c.qty, sl.c.qty_shipped, sl.c.price, sl.c.tax_rate, so.c.status).join(so, so.c.id == sl.c.sales_order).where(
        (sa.func.coalesce(so.c.payer, so.c.customer) == cid) & so.c.status.in_(sts) & (sl.c.status == 'open') & (sa.func.coalesce(so.c.free, False).is_(False)))
    if exclude:
        q = q.where(so.c.id != exclude)
    tot = {'open_orders': 0.0, 'draft_orders': 0.0}
    for r in c.execute(q):
        v = max(0.0, (r.qty or 0) - (r.qty_shipped or 0)) * (r.price or 0) * (1 + (r.tax_rate or 0) / 100)
        tot['draft_orders' if r.status == 'draft' else 'open_orders'] += v
    return {k: K.r2(v) for k, v in tot.items()}


def _invoiced_open(c, cid):
    it = TABLES['ar_invoice']
    q = sa.select(sa.func.coalesce(sa.func.sum(it.c.total - sa.func.coalesce(it.c.paid, 0)), 0)).where((it.c.customer == cid) & it.c.status.in_(('open', 'partial')))
    return K.r2(c.execute(q).scalar() or 0)


def _opening_open(c, cid):
    """期初发票未收（期初应收不在发货记录里，发货口径要单独加上）。"""
    it = TABLES['ar_invoice']
    q = sa.select(sa.func.coalesce(sa.func.sum(it.c.total - sa.func.coalesce(it.c.paid, 0)), 0)).where(
        (it.c.customer == cid) & it.c.status.in_(('open', 'partial')) & it.c.opening.is_(True))
    return K.r2(c.execute(q).scalar() or 0)


def _uninvoiced(c, cid):
    d = TABLES['delivery_order']
    q = sa.select(sa.func.coalesce(sa.func.sum(d.c.total - sa.func.coalesce(d.c.invoiced, 0)), 0)).where((d.c.customer == cid) & (d.c.status == 'posted'))
    return K.r2(max(0.0, float(c.execute(q).scalar() or 0)))


def _unapplied(c, cid):
    rc = TABLES['ar_receipt']
    q = sa.select(sa.func.coalesce(sa.func.sum(rc.c.amount - sa.func.coalesce(rc.c.applied, 0)), 0)).where((rc.c.customer == cid) & (rc.c.status == 'open'))
    return K.r2(c.execute(q).scalar() or 0)


def limit_of(c, cid):
    """(额度, 来源, 信用档案|None)：正式额度以客户主档的信用额度为准（信用档案保存时同步过去，主档直接改也生效），
    信用档案再加有效期内的临时额度；主档没填额度时用信用档案的正式额度。"""
    cr = db.get(c, 'sd_credit', customer=cid)
    cu = db.get(c, 'customer', cid) or {}
    base = float(cu.get('credit_limit') or 0)
    if cr:
        temp = cr['temp_amt'] or 0 if (cr['temp_until'] is None or cr['temp_until'] >= K.today()) else 0
        return (base or float(cr['limit_amt'] or 0)) + float(temp), _tr('信用档案'), cr
    return base, _tr('客户主档'), None


def overdue_of(c, cid):
    """(逾期金额, 最长逾期天数)：已开票未收按发票到期日；已发货未开票按发货日 + 账期。"""
    today = K.today()
    it = TABLES['ar_invoice']
    amt, days = 0.0, 0
    for inv in db.rows(c, 'ar_invoice', it.c.customer == cid, it.c.status.in_(('open', 'partial'))):
        left = (inv['total'] or 0) - (inv['paid'] or 0)
        if left > 0.005 and inv['due_date'] and inv['due_date'] < today:
            amt += left
            days = max(days, (today - inv['due_date']).days)
    cu = db.get(c, 'customer', cid) or {}
    terms = int(cu.get('terms_days') or 30)
    dt = TABLES['delivery_order']
    for d in db.rows(c, 'delivery_order', dt.c.customer == cid, dt.c.status == 'posted'):
        left = (d['total'] or 0) - (d['invoiced'] or 0)
        if left > 0.005 and d['ship_date']:
            due = K.add_days(d['ship_date'], terms)
            if due < today:
                amt += left
                days = max(days, (today - due).days)
    return K.r2(amt), days


def credit_of(c, cid, extra=0.0, exclude=None) -> dict:
    """信用占用（和内置 ERP 的 credit() 同结构，多了口径、构成、冻结、逾期）。"""
    from ..erp import sales
    basis = K.p(c, 'sd_credit_basis')
    oo = _so_open(c, cid, exclude, K.p(c, 'sd_credit_draft') == '1')
    if basis == 'invoice':
        inv, un, pre = _invoiced_open(c, cid), _uninvoiced(c, cid), _unapplied(c, cid)
        ar = K.r2(inv + un - pre)
        parts = {'invoiced_open': inv, 'shipped_uninvoiced': un, 'unapplied': -pre}
    else:
        op = _opening_open(c, cid)
        ar = K.r2(sales.receivable(c, cid) + op)
        parts = {'receivable': K.r2(ar - op), 'opening_open': op}
    if basis != 'receivable':
        parts.update(oo)
    exp = K.r2(ar + (0 if basis == 'receivable' else oo['open_orders'] + oo['draft_orders']) + (extra or 0))
    lim, src, cr = limit_of(c, cid)
    od_amt, od_days = overdue_of(c, cid)
    return {'limit': lim, 'limit_src': src, 'receivable': ar, 'open_orders': K.r2(oo['open_orders'] + oo['draft_orders']), 'this_order': K.r2(extra or 0), 'exposure': exp,
            'available': K.r2(lim - exp) if lim else None, 'over': bool(lim and exp > lim + 0.005), 'basis': basis, 'parts': parts,
            'frozen': bool(cr and cr['status'] == 'frozen'), 'overdue_amt': od_amt, 'overdue_days': od_days, 'has_credit': bool(cr)}


def _policy(c, cid):
    pr = K.profile(c, cid) or {}
    return db.get(c, 'sd_credit_policy', grade=pr['grade']) if pr.get('grade') else None, pr.get('grade')


def decide(c, cid, point, amount=0.0, exclude=None):
    """按信用检查规则判断：[(处理, 说明)]。没有启用的规则时：订单确认超额 → 待批（内置 ERP 原规则）；冻结 → 禁止。信用政策按客户等级放宽 / 收紧超额度的处理。"""
    cr = credit_of(c, cid, amount, exclude)
    pol, grade = _policy(c, cid)
    t = TABLES['sd_credit_rule']
    rules = [r for r in db.rows(c, 'sd_credit_rule', t.c.status == 'active', t.c.point == point, order=t.c.priority) if not r['grade'] or r['grade'] == grade]
    if not rules:
        rules = [{'code': 'DEFAULT', 'cond': 'frozen', 'act': 'block', 'threshold': None}]
        if point == 'order':
            rules.append({'code': 'DEFAULT', 'cond': 'over_limit', 'act': 'hold', 'threshold': 0})
    out = []
    for r in rules:
        th = r['threshold'] or 0
        hit, why = False, ''
        if r['cond'] == 'over_limit' and cr['limit']:
            hit = cr['exposure'] > cr['limit'] * (1 + th / 100) + 0.005
            why = _tr('超信用额度：额度 {l:,.2f}（{s}），占用 {e:,.2f}（{b}）', l=cr['limit'], s=cr['limit_src'], e=cr['exposure'], b=_tr({'ship': '发货口径', 'invoice': '开票口径', 'receivable': '只算应收'}.get(cr['basis'], cr['basis'])))
        elif r['cond'] == 'overdue_days':
            hit, why = cr['overdue_days'] > th, _tr('逾期 {d} 天（规则 > {t:g} 天）', d=cr['overdue_days'], t=th)
        elif r['cond'] == 'overdue_amt':
            hit, why = cr['overdue_amt'] > th + 0.005, _tr('逾期金额 {a:,.2f}（规则 > {t:,.2f}）', a=cr['overdue_amt'], t=th)
        elif r['cond'] == 'frozen':
            hit, why = cr['frozen'], _tr('信用已冻结')
        elif r['cond'] == 'no_credit':
            hit, why = not cr['has_credit'], _tr('没有信用档案')
        if not hit:
            continue
        act = r['act']
        if r['cond'] == 'over_limit' and pol:
            act = {'loose': 'warn', 'strict': 'block'}.get(pol['level'], act)
        out.append((act, why + (f" [{r['code']}]" if r['code'] != 'DEFAULT' else '')))
    return out


def recalc(c, cr):
    x = credit_of(c, cr['customer'])
    warn = K.pf(c, 'sd_credit_warn_pct')
    if cr['status'] == 'frozen':
        st = 'frozen'
    elif x['limit'] and (x['available'] or 0) < x['limit'] * warn / 100:
        st = 'warn'
    else:
        st = 'normal'
    db.update(c, 'sd_credit', cr['id'], {'occupied': x['exposure'], 'available': x['available'], 'overdue_amt': x['overdue_amt'], 'overdue_days': x['overdue_days'],
                                         'status': st, 'breakdown': x['parts'], 'eval_at': clock.now()}, raw=True)
    return db.get(c, 'sd_credit', cr['id'])


def recalc_all(c):
    n = 0
    for cr in db.rows(c, 'sd_credit'):
        recalc(c, cr)
        n += 1
    return n


@on_save('sd_credit')
def _credit_saved(c, rid, user, op):
    cr = db.get(c, 'sd_credit', rid)
    pol, _ = _policy(c, cr['customer'])
    if not cr['limit_amt'] and pol and pol['default_limit']:
        db.update(c, 'sd_credit', rid, {'limit_amt': pol['default_limit']}, raw=True)
        cr = db.get(c, 'sd_credit', rid)
    db.update(c, 'customer', cr['customer'], {'credit_limit': cr['limit_amt']}, raw=True)      # 内置 ERP 的页面看到同一个额度
    recalc(c, cr)


@action('sd_credit', 'recalc')
def _recalc(c, cr, body, user):
    cr = recalc(c, cr)
    return {'msg': _tr('占用 {o:,.2f}，可用 {a}', o=cr['occupied'] or 0, a='—' if cr['available'] is None else f"{cr['available']:,.2f}")}


@action('sd_credit', 'freeze')
def _freeze(c, cr, body, user):
    db.update(c, 'sd_credit', cr['id'], {'status': 'frozen', 'frozen_reason': (body.get('reason') or _tr('手工冻结'))[:190]}, raw=True)
    K.notify(c, _tr('客户信用已冻结：{c}', c=K.cust_label(c, cr['customer'])), body.get('reason') or '', role='sales', link='/e/sd_credit', level='warn')
    return {'msg': _tr('已冻结：新订单不能确认、不能发货')}


@action('sd_credit', 'unfreeze')
def _unfreeze(c, cr, body, user):
    db.update(c, 'sd_credit', cr['id'], {'status': 'normal', 'frozen_reason': None}, raw=True)
    recalc(c, db.get(c, 'sd_credit', cr['id']))
    return {'msg': _tr('已解冻')}


@action('sd_credit', 'temp')
def _temp(c, cr, body, user):
    amt = K.num(body.get('amount'))
    K.need(amt > 0, _tr('临时额度要大于 0'))
    until = K.as_date(body.get('until')) or K.add_days(None, 30)
    pol, _ = _policy(c, cr['customer'])
    if pol and pol['temp_pct'] is not None and amt > (cr['limit_amt'] or 0) * pol['temp_pct'] / 100 + 0.005:
        raise HTTPException(409, _tr('临时额度不能超过正式额度的 {p:g}%（信用政策 {g} 级）', p=pol['temp_pct'], g=pol['grade']))
    db.update(c, 'sd_credit', cr['id'], {'temp_amt': amt, 'temp_until': until}, raw=True)
    recalc(c, db.get(c, 'sd_credit', cr['id']))
    return {'msg': _tr('临时额度 {a:,.2f}，到 {d}', a=amt, d=until)}
