"""订单执行：库存预留（确认后自动 / 手工、到期释放、发货消耗、发货时不能动别人的预留）、可承诺量试算（现货 + 在途 − 先到期的订单；不够时走产能可承诺）、
客户确认（发确认 / 登记确认或异议）、订单变更 / 取消申请（影响分析 → 审批 → 生效，走内置 ERP 的订单变更）、签收回单（发货过账自动生成，登记签收，差异 → 补发）、
补发订单（审核 → 生成发货单草稿，免费补发单价为 0）、交期预警。"""
from collections import defaultdict
from datetime import timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import crud, db
from ..crud import action
from ..db import clock
from ..i18n import _tr
from ..schema import TABLES
from . import common as K
from .crm import on_save


def _lines(c, so_id):
    from ..erp import core
    return core.lines_of(c, 'sales_order', so_id)


def _code(c, ent, rid):
    from ..erp import core
    return core.code_of(c, ent, rid) if rid else ''


def line_reserved(c, lid):
    t = TABLES['sd_reserve']
    q = sa.select(sa.func.coalesce(sa.func.sum(t.c.qty - sa.func.coalesce(t.c.qty_used, 0)), 0)).where((t.c.so_line == lid) & (t.c.status == 'active'))
    return max(0.0, float(c.execute(q).scalar() or 0))


def _sync_line(c, lid):
    if lid:
        db.update(c, 'so_line', lid, {'qty_reserved': K.r4(line_reserved(c, lid))}, raw=True)


# ───────────────────────── 库存预留 ─────────────────────────
def reserve_order(c, so, user, only=None, days=None):
    """给订单每条未发完的行预留库存：需要 = 未发 − 已预留；可用 = 在库 − 别的订单的预留 − 本单已预留。返回预留合计。"""
    if so['status'] not in ('confirmed', 'partial', 'credit_hold'):
        raise HTTPException(409, _tr('订单确认后才能预留库存'))
    days = int(days or K.pf(c, 'sd_reserve_days'))
    tot = 0.0
    for ln in _lines(c, so['id']):
        if ln['status'] != 'open' or (only and ln['id'] not in only):
            continue
        need = (ln['qty'] or 0) - (ln['qty_shipped'] or 0) - line_reserved(c, ln['id'])
        if only and only.get(ln['id']) is not None:
            need = min(need, float(only[ln['id']]))
        if need <= 1e-9:
            continue
        free = K.onhand(c, ln['material']) - K.reserved(c, ln['material'])
        take = K.r4(min(need, max(0.0, free)))
        if take <= 1e-9:
            continue
        db.insert(c, 'sd_reserve', {'sales_order': so['id'], 'so_line': ln['id'], 'material': ln['material'], 'qty': take, 'qty_used': 0,
                                    'expires': K.add_days(None, days), 'status': 'active', 'by': K.who(user)})
        _sync_line(c, ln['id'])
        tot += take
    return K.r4(tot)


@action('sales_order', 'reserve')
def _so_reserve(c, so, body, user):
    n = reserve_order(c, so, user, days=body.get('days'))
    if not n:
        return {'msg': _tr('没有可预留的：已全部预留，或者没有空闲库存')}
    short = [ln for ln in _lines(c, so['id']) if ln['status'] == 'open' and (ln['qty'] or 0) - (ln['qty_shipped'] or 0) - line_reserved(c, ln['id']) > 1e-9]
    return {'msg': _tr('已预留 {n:g}', n=n) + (_tr('；还有 {k} 行库存不够，等入库后再预留', k=len(short)) if short else '')}


@action('sd_reserve', 'release')
def _release(c, r, body, user):
    db.update(c, 'sd_reserve', r['id'], {'status': 'released'}, raw=True)
    _sync_line(c, r['so_line'])
    return {'msg': _tr('已释放')}


@on_save('sd_reserve')
def _reserve_saved(c, rid, user, op):
    r = db.get(c, 'sd_reserve', rid)
    if op == 'create':
        free = K.onhand(c, r['material']) - K.reserved(c, r['material']) + (r['qty'] or 0)
        if (r['qty'] or 0) > free + 1e-9:
            raise HTTPException(409, _tr('{m} 空闲库存只有 {f:g}，不能预留 {q:g}', m=K.mat_label(c, r['material']), f=max(0, free), q=r['qty']))
        upd = {}
        if not r['expires']:
            upd['expires'] = K.add_days(None, int(K.pf(c, 'sd_reserve_days')))
        if not r['by']:
            upd['by'] = K.who(user)
        if r['so_line'] and not r['sales_order']:
            upd['sales_order'] = (db.get(c, 'so_line', r['so_line']) or {}).get('sales_order')
        if upd:
            db.update(c, 'sd_reserve', rid, upd, raw=True)
    _sync_line(c, r['so_line'])


def expire_reserves(c):
    t = TABLES['sd_reserve']
    n = 0
    for r in db.rows(c, 'sd_reserve', t.c.status == 'active', t.c.expires < K.today()):
        db.update(c, 'sd_reserve', r['id'], {'status': 'expired'}, raw=True)
        _sync_line(c, r['so_line'])
        n += 1
    return n


def check_reserved(c, d):
    """发货过账前：本单的发货数量不能动用别的订单预留的库存。"""
    if K.p(c, 'sd_reserve_strict') != '1':
        return
    from ..erp import core
    ls = core.lines_of(c, 'delivery_order', d['id'])
    over_pct = float(core.setting(c, 'erp_over_ship_pct', 0) or 0)
    by_line = defaultdict(float)
    for ln in ls:
        if ln.get('so_line'):
            by_line[ln['so_line']] += ln['qty'] or 0
    for sid, q in by_line.items():          # 超发：交给内置 ERP 报自己的错（超发拦截）
        sl = db.get(c, 'so_line', sid) or {}
        if q > (sl.get('qty') or 0) * (1 + over_pct / 100) - (sl.get('qty_shipped') or 0) + 1e-9:
            return
    need = defaultdict(float)
    for ln in ls:
        need[ln['material']] += ln['qty'] or 0
    for mid, q in need.items():
        others = K.reserved(c, mid, exclude_so=d.get('sales_order') or -1)
        have = K.onhand(c, mid)
        if q > have + 1e-9:                 # 库存本来就不够：交给内置 ERP 报库存不足
            continue
        if others > 1e-9 and q > have - others + 1e-9:
            raise HTTPException(409, _tr('{m}：在库 {h:g}，其中 {r:g} 已被别的订单预留，本次最多能发 {x:g}', m=K.mat_label(c, mid), h=have, r=others, x=max(0, have - others)),
                                headers={'X-Gate': 'reserved'})


def after_delivery(c, d, user):
    """发货过账后：消耗本单的预留（按订单行），生成签收回单。"""
    from ..erp import core
    t = TABLES['sd_reserve']
    lines = core.lines_of(c, 'delivery_order', d['id'])
    for ln in lines:
        left = ln['qty'] or 0
        conds = [t.c.status == 'active']
        if ln.get('so_line'):
            conds.append(t.c.so_line == ln['so_line'])
        elif d.get('sales_order'):
            conds += [t.c.sales_order == d['sales_order'], t.c.material == ln['material']]
        else:
            continue
        for r in db.rows(c, 'sd_reserve', *conds, order=t.c.id):
            if left <= 1e-9:
                break
            room = (r['qty'] or 0) - (r['qty_used'] or 0)
            take = min(room, left)
            left -= take
            used = K.r4((r['qty_used'] or 0) + take)
            db.update(c, 'sd_reserve', r['id'], {'qty_used': used, 'status': 'consumed' if used >= (r['qty'] or 0) - 1e-9 else 'active'}, raw=True)
            _sync_line(c, r['so_line'])
    if not db.get(c, 'sd_pod', delivery_order=d['id']):
        db.insert(c, 'sd_pod', {'delivery_order': d['id'], 'customer': d['customer'], 'ship_date': d['ship_date'], 'qty_shipped': K.r4(sum(ln['qty'] or 0 for ln in lines)),
                                'status': 'pending'})


# ───────────────────────── 可承诺量 ─────────────────────────
def _incoming(c, mid, upto):
    """到某天为止的在途：未完工的工单（交期 ≤ upto）+ 未收完的采购行（交期 ≤ upto）。"""
    wo = TABLES['work_order']
    q = 0.0
    for w in db.rows(c, 'work_order', wo.c.product == mid, wo.c.status.in_(('draft', 'released', 'in_progress'))):
        d = K.as_date(w['due'])
        if d and d <= upto:
            q += max(0.0, (w['qty'] or 0) - (w['qty_done'] or 0))
    pl, po = TABLES['po_line'], TABLES['purchase_order']
    for due, qty, rec in c.execute(sa.select(pl.c.due, pl.c.qty, pl.c.qty_received).join(po, po.c.id == pl.c.purchase_order).where(
            (pl.c.material == mid) & (pl.c.status == 'open') & po.c.status.in_(('approved', 'sent', 'partial')))):
        d = K.as_date(due)
        if d and d <= upto:
            q += max(0.0, (qty or 0) - (rec or 0))
    return q


def atp_line(c, so, ln):
    left = (ln['qty'] or 0) - (ln['qty_shipped'] or 0)
    due = K.as_date(ln['due']) or K.as_date(so['due']) or K.today()
    own = line_reserved(c, ln['id'])
    free = max(0.0, K.onhand(c, ln['material']) - K.reserved(c, ln['material']))
    so_t, sl = TABLES['sales_order'], TABLES['so_line']
    ahead = 0.0
    for q, sh, d, lid in c.execute(sa.select(sl.c.qty, sl.c.qty_shipped, sl.c.due, sl.c.id).join(so_t, so_t.c.id == sl.c.sales_order).where(
            (sl.c.material == ln['material']) & (sl.c.status == 'open') & so_t.c.status.in_(('confirmed', 'partial')) & (sl.c.id != ln['id']))):
        if K.as_date(d) and K.as_date(d) < due:
            ahead += max(0.0, (q or 0) - (sh or 0) - line_reserved(c, lid))
    inc = _incoming(c, ln['material'], due)
    atp = K.r4(own + max(0.0, free + inc - ahead))
    return {'line': ln['id'], 'seq': ln['seq'], 'material': ln['material'], 'need': K.r4(left), 'due': str(due), 'reserved': K.r4(own), 'free': K.r4(free),
            'incoming': K.r4(inc), 'ahead': K.r4(ahead), 'atp': atp, 'ok': atp + 1e-9 >= left}


@action('sales_order', 'atp')
def _so_atp(c, so, body, user):
    rows = [atp_line(c, so, ln) for ln in _lines(c, so['id']) if ln['status'] == 'open' and (ln['qty'] or 0) > (ln['qty_shipped'] or 0)]
    if not rows:
        return {'msg': _tr('没有待发的行'), 'rows': []}
    txt = []
    for r in rows:
        s = _tr('第 {s} 行 {m}：要 {n:g}（交期 {d}），已预留 {r:g} + 空闲 {f:g} + 在途 {i:g} − 先到期订单 {a:g} = 可承诺 {x:g}', s=r['seq'], m=K.mat_label(c, r['material']), n=r['need'],
                d=r['due'], r=r['reserved'], f=r['free'], i=r['incoming'], a=r['ahead'], x=r['atp'])
        if not r['ok'] and 'pl_ctp' in TABLES:
            try:
                from ..plan import capacity
                cid = db.insert(c, 'pl_ctp', {'customer': so['customer'], 'sales_order': so['id'], 'so_line': r['line'], 'material': r['material'], 'qty': r['need'],
                                              'want_date': K.as_date(r['due']), 'inquiry_no': so['code']})
                x = capacity.ctp_calc(c, db.get(c, 'pl_ctp', cid))
                r['promise_date'] = str(x['promise_date']) if x and x.get('promise_date') else None
                s += _tr('；不够 → 产能可承诺：承诺交期 {d}', d=r['promise_date'] or '—')
            except Exception:   # noqa: BLE001
                pass
        txt.append(('✓ ' if r['ok'] else '✗ ') + s)
    bad = sum(1 for r in rows if not r['ok'])
    return {'msg': _tr('{n} 行全部可以按期', n=len(rows)) if not bad else _tr('{b} / {n} 行按期不够', b=bad, n=len(rows)), 'text': '\n'.join(txt), 'rows': rows}


# ───────────────────────── 客户确认 ─────────────────────────
@action('sales_order', 'send_confirm')
def _send_confirm(c, so, body, user):
    if so['status'] in ('draft', 'cancelled'):
        raise HTTPException(409, _tr('订单确认后再发给客户确认'))
    ls = _lines(c, so['id'])
    head = _tr('订单确认书 {code}\n客户：{cu}　客户订单号：{po}\n', code=so['code'], cu=K.cust_label(c, so['customer']), po=so['customer_po'] or '—')
    body_ = '\n'.join(_tr('{s}. {m} × {q:g}，单价 {p:g}，交期 {d}', s=ln['seq'], m=K.mat_label(c, ln['material']), q=ln['qty'] or 0, p=ln['price'] or 0, d=ln['due'] or '—')
                      for ln in ls if ln['status'] != 'cancelled')
    tail = _tr('\n价税合计 {t:,.2f}；请核对后回复确认或提出异议。', t=so['total'] or 0)
    db.update(c, 'sales_order', so['id'], {'cust_confirm': 'sent', 'cust_confirm_at': clock.now()}, raw=True)
    return {'msg': _tr('已生成订单确认书'), 'text': head + body_ + tail}


@action('sales_order', 'cust_confirm')
def _cust_confirm(c, so, body, user):
    res = body.get('result') or 'confirmed'
    K.need(res in ('confirmed', 'disputed'), _tr('结果只能是 confirmed / disputed'))
    note = (body.get('note') or '').strip()
    if res == 'disputed' and not note:
        raise HTTPException(400, _tr('客户有异议时请写客户意见'))
    db.update(c, 'sales_order', so['id'], {'cust_confirm': res, 'cust_confirm_at': clock.now(), 'cust_confirm_note': note[:190] or None}, raw=True)
    if res == 'disputed':
        K.notify(c, _tr('客户对订单 {c} 有异议', c=so['code']), note, role='sales', link='/sales/orders', level='warn')
    return {'msg': _tr('客户已确认') if res == 'confirmed' else _tr('已登记客户异议：可以发起订单变更')}


# ───────────────────────── 订单变更 / 取消申请 ─────────────────────────
def _impact(c, ch):
    so = db.get(c, 'sales_order', ch['sales_order'])
    ls = [db.get(c, 'so_line', ch['so_line'])] if ch['so_line'] else [ln for ln in _lines(c, so['id']) if ln['status'] != 'cancelled']
    out = [_tr('订单 {c}（{s}），版本 {v}', c=so['code'], s=so['status'], v=so['version'] or 1)]
    wo_t = TABLES['work_order']
    for ln in ls:
        sh = ln['qty_shipped'] or 0
        bits = [_tr('第 {s} 行 {m}：数量 {q:g}，已发 {sh:g}', s=ln['seq'], m=K.mat_label(c, ln['material']), q=ln['qty'] or 0, sh=sh)]
        if ch['kind'] == 'change' and ch['new_qty'] is not None:
            bits.append(_tr('→ 新数量 {n:g}', n=ch['new_qty']))
            if ch['new_qty'] < sh - 1e-9:
                bits.append(_tr('（低于已发，不能生效）'))
        if ch['new_due']:
            bits.append(_tr('→ 新交期 {d}', d=ch['new_due']))
        if ch['new_price'] is not None:
            bits.append(_tr('→ 新单价 {p:g}（原 {o:g}）', p=ch['new_price'], o=ln['price'] or 0))
        r = line_reserved(c, ln['id'])
        if r:
            bits.append(_tr('已预留 {r:g}', r=r))
        for w in db.rows(c, 'work_order', wo_t.c.so_line == ln['id']):
            bits.append(_tr('工单 {w}（{s}，完工 {d:g}）', w=w['code'], s=w['status'], d=w['qty_done'] or 0))
        out.append(_tr('；').join(bits))
    if ch['kind'] == 'cancel':
        if any((ln['qty_shipped'] or 0) > 0 for ln in ls):
            out.append(_tr('已有发货：只取消未发部分（关闭）'))
        out.append(_tr('取消后释放预留、草稿工单作废；已下达工单需要车间确认'))
    return '\n'.join(out)


@action('sd_order_change', 'analyze')
def _analyze(c, ch, body, user):
    txt = _impact(c, ch)
    db.update(c, 'sd_order_change', ch['id'], {'impact': txt}, raw=True)
    return {'msg': _tr('已生成影响分析'), 'text': txt}


@action('sd_order_change', 'submit')
def _submit(c, ch, body, user):
    if not ch['impact']:
        db.update(c, 'sd_order_change', ch['id'], {'impact': _impact(c, ch)}, raw=True)
    db.update(c, 'sd_order_change', ch['id'], {'status': 'submitted', 'applicant': ch['applicant'] or K.who(user)}, raw=True)
    K.notify(c, _tr('订单变更待审批：{c}', c=ch['code']), ch['reason'] or '', role='manager', link='/e/sd_order_change')
    return {'msg': _tr('已提交审批')}


@action('sd_order_change', 'approve')
def _approve(c, ch, body, user):
    db.update(c, 'sd_order_change', ch['id'], {'status': 'approved'}, raw=True)
    return {'msg': _tr('已批准，点“生效”改订单')}


@action('sd_order_change', 'reject')
def _reject(c, ch, body, user):
    db.update(c, 'sd_order_change', ch['id'], {'status': 'rejected', 'impact': ((ch['impact'] or '') + _tr('\n驳回：{r}', r=body.get('reason') or '')).strip()}, raw=True)
    return {'msg': _tr('已驳回')}


@action('sd_order_change', 'apply')
def _apply(c, ch, body, user):
    from ..erp import sales
    so = db.get(c, 'sales_order', ch['sales_order'])
    t = TABLES['sd_reserve']
    if ch['kind'] == 'cancel':
        ls = [db.get(c, 'so_line', ch['so_line'])] if ch['so_line'] else _lines(c, so['id'])
        if not ch['so_line'] and not any((ln['qty_shipped'] or 0) > 0 for ln in ls):
            crud.ACTIONS[('sales_order', 'cancel')](c, so, {'reason': ch['reason']}, user)
            msg = _tr('整单已取消')
        else:
            lines = [{'id': ln['id'], 'qty': ln['qty_shipped'] or 0} for ln in ls if ln['status'] != 'cancelled' and (ln['qty'] or 0) > (ln['qty_shipped'] or 0)]
            zero = [x['id'] for x in lines if x['qty'] <= 0]
            body_ = {'reason': ch['reason'], 'lines': [x for x in lines if x['qty'] > 0], 'remove': zero}
            sales.change_order(c, so, body_, user)
            msg = _tr('未发部分已取消')
        for r in db.rows(c, 'sd_reserve', t.c.status == 'active', *([t.c.so_line == ch['so_line']] if ch['so_line'] else [t.c.sales_order == so['id']])):
            db.update(c, 'sd_reserve', r['id'], {'status': 'released'}, raw=True)
            _sync_line(c, r['so_line'])
    else:
        K.need(ch['so_line'], _tr('变更要指定订单行'))
        ln = {'id': ch['so_line']}
        if ch['new_qty'] is not None:
            ln['qty'] = ch['new_qty']
        if ch['new_due']:
            ln['due'] = str(ch['new_due'])
        if ch['new_price'] is not None:
            ln['price'] = ch['new_price']
        r = sales.change_order(c, so, {'reason': ch['reason'], 'lines': [ln]}, user)
        msg = _tr('订单已变更到版本 {v}', v=r['version'])
        sl = db.get(c, 'so_line', ch['so_line'])
        over = line_reserved(c, sl['id']) - max(0.0, (sl['qty'] or 0) - (sl['qty_shipped'] or 0))
        for rr in db.rows(c, 'sd_reserve', t.c.status == 'active', t.c.so_line == sl['id'], order=t.c.id.desc()):     # 数量减少：多出的预留释放
            if over <= 1e-9:
                break
            room = (rr['qty'] or 0) - (rr['qty_used'] or 0)
            cut = min(room, over)
            over -= cut
            nq = K.r4((rr['qty'] or 0) - cut)
            db.update(c, 'sd_reserve', rr['id'], {'qty': nq, 'status': 'released' if nq <= (rr['qty_used'] or 0) + 1e-9 else 'active'}, raw=True)
        _sync_line(c, sl['id'])
    db.update(c, 'sd_order_change', ch['id'], {'status': 'applied', 'applied_at': clock.now()}, raw=True)
    return {'msg': msg}


@on_save('sd_order_change')
def _change_saved(c, rid, user, op):
    ch = db.get(c, 'sd_order_change', rid)
    if op == 'create':
        so = db.get(c, 'sales_order', ch['sales_order'])
        if so['status'] not in ('confirmed', 'partial', 'credit_hold'):
            raise HTTPException(409, _tr('订单是“{s}”，不需要走变更申请（草稿直接改）', s=so['status']))
        if ch['so_line'] and (db.get(c, 'so_line', ch['so_line']) or {}).get('sales_order') != so['id']:
            raise HTTPException(400, _tr('订单行不属于这张订单'))
        if not ch['applicant']:
            db.update(c, 'sd_order_change', rid, {'applicant': K.who(user)}, raw=True)


# ───────────────────────── 签收回单 / 补发 ─────────────────────────
@action('sd_pod', 'sign')
def _sign(c, p, body, user):
    q = K.num(body.get('qty'), p['qty_shipped'] or 0)
    diff = K.r4((p['qty_shipped'] or 0) - q)
    st = 'signed' if abs(diff) < 1e-9 else 'disputed'
    reason = body.get('diff_reason') or (None if st == 'signed' else 'other')
    db.update(c, 'sd_pod', p['id'], {'qty_signed': q, 'qty_diff': diff, 'status': st, 'signer': body.get('signer') or p['signer'], 'diff_reason': reason,
                                     'sign_date': K.as_date(body.get('sign_date')) or K.today()}, raw=True)
    if st == 'signed':
        return {'msg': _tr('已签收')}
    from ..erp import core
    d = db.get(c, 'delivery_order', p['delivery_order'])
    ls = core.lines_of(c, 'delivery_order', d['id'])
    msg = _tr('签收差异 {d:g}', d=diff)
    if diff > 0 and reason in ('short', 'damage', 'wrong') and len({ln['material'] for ln in ls}) == 1:
        rid = db.insert(c, 'sd_reissue', {'customer': d['customer'], 'source': 'pod', 'sales_order': d['sales_order'], 'delivery_order': d['id'], 'pod': p['id'],
                                          'free': True, 'reason': _tr('签收差异：{r}', r=reason), 'warehouse': d['warehouse'], 'status': 'draft'})
        db.insert(c, 'sd_reissue_line', {'reissue': rid, 'seq': 10, 'material': ls[0]['material'], 'qty': diff, 'price': 0})
        msg += _tr('；已起草补发单 {c}', c=_code(c, 'sd_reissue', rid))
    K.notify(c, _tr('签收有差异：{c}', c=_code(c, 'delivery_order', d['id'])), msg, role='sales', link='/e/sd_pod', level='warn')
    return {'msg': msg}


@action('sd_reissue', 'approve')
def _ri_approve(c, r, body, user):
    K.need(K.lines(c, 'sd_reissue_line', 'reissue', r['id']), _tr('补发单还没有明细'))
    db.update(c, 'sd_reissue', r['id'], {'status': 'approved'}, raw=True)
    return {'msg': _tr('已审核')}


@action('sd_reissue', 'ship')
def _ri_ship(c, r, body, user):
    from ..erp import core
    so = db.get(c, 'sales_order', r['sales_order']) if r['sales_order'] else None
    link = so if so and so['status'] in ('confirmed', 'partial') else None
    lines = [{'material': ln['material'], 'qty': ln['qty'], 'price': 0 if r['free'] else (ln['price'] or 0)} for ln in K.lines(c, 'sd_reissue_line', 'reissue', r['id'])]
    did = core.save_doc(c, 'delivery_order', {'customer': r['customer'], 'sales_order': link['id'] if link else None, 'warehouse': r['warehouse'],
                                              'remark': _tr('补发 {c}：{why}', c=r['code'], why=r['reason'] or ''), 'lines': lines}, user)
    if (db.get(c, 'delivery_order', did) or {}).get('total') is None:
        db.update(c, 'delivery_order', did, {'amount': 0, 'tax': 0, 'total': 0}, raw=True)
    db.update(c, 'sd_reissue', r['id'], {'status': 'shipped', 'new_delivery': did}, raw=True)
    return {'msg': _tr('已生成发货单草稿 {c}（过账后出库）', c=_code(c, 'delivery_order', did)), 'id': did}


@action('sd_reissue', 'void')
def _ri_void(c, r, body, user):
    db.update(c, 'sd_reissue', r['id'], {'status': 'void'}, raw=True)
    return {'msg': _tr('已作废')}


# ───────────────────────── 交期预警 ─────────────────────────
def due_warnings(c):
    """距交期不到 sd_due_warn_days 天、预留 + 空闲库存不够未发数量的订单行。"""
    days = int(K.pf(c, 'sd_due_warn_days'))
    lim = K.today() + timedelta(days=days)
    so, sl = TABLES['sales_order'], TABLES['so_line']
    out = []
    q = sa.select(sl.c.id, sl.c.qty, sl.c.qty_shipped, sl.c.due, sl.c.material, sl.c.seq, so.c.code, so.c.id.label('so')).join(so, so.c.id == sl.c.sales_order).where(
        so.c.status.in_(('confirmed', 'partial')) & (sl.c.status == 'open'))
    for r in c.execute(q).mappings():
        d = K.as_date(r['due'])
        if not d or d > lim:
            continue
        left = (r['qty'] or 0) - (r['qty_shipped'] or 0)
        have = line_reserved(c, r['id']) + max(0.0, K.onhand(c, r['material']) - K.reserved(c, r['material']))
        if left > have + 1e-9:
            out.append({'so': r['so'], 'code': r['code'], 'seq': r['seq'], 'material': r['material'], 'due': str(d), 'left': K.r4(left), 'have': K.r4(have),
                        'late': d < K.today()})
    return out
