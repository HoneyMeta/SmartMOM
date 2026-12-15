"""账：损耗台账（按委外单 × 子件算标准 / 实际损耗、判超耗）、超耗扣款（初审 + 复核，核准后在结算兑现）、委外结算（加工费 − 超耗扣款 − 其他扣款 = 应付净额，
对账确认，确认后进应付、下推供应商发票）、供应商库存对账（发起 → 对方确认 → 归档，容差内自动调账）。"""
import math

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..db import clock
from ..i18n import _tr
from ..schema import TABLES
from . import common as K

RANK = {None: 0, 'normal': 1, 'near': 2, 'deducted': 2, 'over': 3}


# ───────────────────────── 损耗台账 ─────────────────────────
def _judge(c, std_loss_qty, act_loss_qty, over_qty):
    if over_qty > 1e-9:
        return 'over'
    if std_loss_qty > 1e-9 and act_loss_qty >= std_loss_qty * K.pf(c, 'os_loss_near_pct') / 100:
        return 'near'
    return 'normal'


def refresh_loss(c, oid):
    """重算这张委外单每个本方提供子件的损耗台账（含按回货批次的明细），回写委外单 / 回货行的损耗判定。返回最差的判定。"""
    from .docs import bom_of
    o = db.get(c, 'outsource_order', oid)
    b = bom_of(c, oid) if o else None
    if not b:
        return None
    rcp = [r for r in K.by_order(c, 'os_receipt', oid) if r['status'] == 'posted']
    tol = K.pf(c, 'os_loss_tol_pct')
    base = K.p(c, 'os_deduct_base')
    lt = TABLES['os_loss']
    worst = None
    batch_judge = {}
    for x in K.lines(c, 'os_bom_line', 'bom', b['id']):
        if x['supply'] == 'supplier':
            continue
        mid = x['material']
        f_net = x['unit_qty'] or 0
        loss = x['loss_pct'] or 0
        cost = K.std_cost(c, mid) if base == 'std_cost' else float((db.get(c, 'material', mid) or {}).get('price') or 0)
        batches = []
        for r in rcp:
            good = sum(y['qty_ok'] or 0 for y in K.lines(c, 'os_receipt_line', 'receipt', r['id']))
            u = next((u for u in K.lines(c, 'os_receipt_use', 'receipt', r['id']) if u['material'] == mid), None)
            net = good * f_net
            std = net * (1 + loss / 100)
            act = (u['act_qty'] if u and u['act_qty'] is not None else (u or {}).get('std_qty')) or 0
            over = max(0.0, act - std - std * tol / 100)
            j = _judge(c, std - net, act - net, over)
            batches.append({'receipt': r['id'], 'receipt_date': r['receipt_date'], 'lot': r['batch'] or r['code'], 'qty_good': K.r4(good), 'net_use': K.r4(net),
                            'std_use': K.r4(std), 'act_use': K.r4(act), 'over_qty': K.r4(over), 'over_amt': K.r2(over * cost), 'judge': j})
            if RANK[j] > RANK.get(batch_judge.get(r['id'])):
                batch_judge[r['id']] = (j, K.r2(loss), K.r2((act - net) / net * 100) if net else 0, K.r2(max(0, (act - std) / net * 100)) if net else 0)
        good = sum(bt['qty_good'] for bt in batches)
        net = sum(bt['net_use'] for bt in batches)
        std = sum(bt['std_use'] for bt in batches)
        act = sum(bt['act_use'] for bt in batches)
        tol_q = std * tol / 100
        over = max(0.0, act - std - tol_q)
        cur = c.execute(sa.select(lt).where((lt.c.order == oid) & (lt.c.component == mid))).mappings().first()
        cur = dict(cur) if cur else None
        j = _judge(c, std - net, act - net, over)
        if cur and cur['deduct']:
            d = db.get(c, 'os_deduct', cur['deduct'])
            if d and d['progress'] in ('approved', 'settled') and j == 'over':
                j = 'deducted'
        vals = {'order': oid, 'period': K.period_of(rcp[-1]['receipt_date'] if rcp else None), 'supplier': o['supplier'], 'mode': o.get('mode'), 'product': o['material'],
                'process': o.get('process'), 'component': mid, 'unit': (db.get(c, 'material', mid) or {}).get('unit'), 'std_cost': cost, 'unit_qty': f_net,
                'issue_mode': x['issue_mode'], 'supply': x['supply'], 'qty_good': K.r4(good), 'net_use': K.r4(net), 'std_use': K.r4(std), 'act_use': K.r4(act),
                'use_diff': K.r4(act - std), 'std_loss_pct': K.r2(loss), 'act_loss_pct': K.r2((act - net) / net * 100) if net else 0,
                'std_loss_qty': K.r4(std - net), 'act_loss_qty': K.r4(act - net), 'over_qty': K.r4(over), 'over_pct': K.r2(over / std * 100) if std else 0,
                'tol_pct': tol, 'tol_qty': K.r4(tol_q), 'judge': j, 'std_loss_amt': K.r2((std - net) * cost), 'act_loss_amt': K.r2((act - net) * cost),
                'over_amt': K.r2(over * cost), 'batches': len(batches), 'over_batches': sum(1 for bt in batches if bt['judge'] == 'over'), 'calc_at': clock.now()}
        if cur:
            db.update(c, 'os_loss', cur['id'], vals, raw=True)
            lid = cur['id']
            for ln in K.lines(c, 'os_loss_line', 'loss', lid):
                db.delete(c, 'os_loss_line', ln['id'])
        else:
            lid = db.insert(c, 'os_loss', vals)
        for bt in batches:
            db.insert(c, 'os_loss_line', {'loss': lid, **bt}, raw=True)
        if RANK[j] > RANK[worst]:
            worst = j
    for rid, (j, sl, al, ol) in batch_judge.items():
        for y in K.lines(c, 'os_receipt_line', 'receipt', rid):
            db.update(c, 'os_receipt_line', y['id'], {'std_loss': sl, 'act_loss': al, 'over_loss': ol}, raw=True)
        db.update(c, 'os_receipt', rid, {'loss_judge': j}, raw=True)
    db.update(c, 'outsource_order', oid, {'loss_judge': worst}, raw=True)
    return worst


def new_deduct(c, source, o, amount=None, resp='supplier', remark='', loss=None, qty=None, component=None):
    sid = o.get('supplier_id') or K.supplier_id(c, o['supplier'])
    did = db.insert(c, 'os_deduct', {'apply_date': K.today(), 'period': K.period_of(), 'source': source, 'supplier': o['supplier'], 'supplier_id': sid, 'order': o['id'],
                                     'loss': (loss or {}).get('id'), 'component': component or (loss or {}).get('component'), 'resp': resp or 'supplier',
                                     'std_cost': (loss or {}).get('std_cost'), 'qty_good': (loss or {}).get('qty_good'), 'std_use': (loss or {}).get('std_use'),
                                     'act_use': (loss or {}).get('act_use'), 'over_qty': (loss or {}).get('over_qty'), 'tol_free': (loss or {}).get('tol_qty'),
                                     'qty_deduct': qty, 'amount_apply': K.r2(amount or 0), 'progress': 'first', 'remark': remark or None,
                                     'base': K.p(c, 'os_deduct_base') if K.p(c, 'os_deduct_base') in ('std_cost', 'price') else 'std_cost'})
    return did


@action('os_loss', 'deduct')
def _loss_deduct(c, lo, body, user):
    K.need((lo['over_qty'] or 0) > 1e-9, _tr('这一项没有超耗，不用扣款'))
    if lo['deduct']:
        d = db.get(c, 'os_deduct', lo['deduct'])
        if d and d['progress'] != 'rejected':
            return {'msg': _tr('已有扣款单 {c}', c=d['code']), 'id': d['id']}
    o = K.order_of(c, lo['order'])
    did = new_deduct(c, 'loss', o, amount=lo['over_amt'], resp=body.get('resp') or 'supplier', loss=lo, qty=lo['over_qty'],
                     remark=_tr('损耗台账 {c}：超耗 {q:g}，按 {p:g} 元扣款', c=lo['code'], q=lo['over_qty'] or 0, p=lo['std_cost'] or 0))
    db.update(c, 'os_loss', lo['id'], {'deduct': did, 'resp': body.get('resp') or 'supplier'}, raw=True)
    return {'msg': _tr('已开超损耗扣款单 {c}（待初审）', c=db.get(c, 'os_deduct', did)['code']), 'id': did}


@action('os_loss', 'review_std')
def _loss_review(c, lo, body, user):
    """标准损耗率复核：同一成品 × 子件历史各单的实际损耗率，取 75 分位作为建议值。"""
    lt = TABLES['os_loss']
    xs = sorted(float(r['act_loss_pct'] or 0) for r in db.rows(c, 'os_loss', lt.c.product == lo['product'], lt.c.component == lo['component']) if (r['net_use'] or 0) > 0)
    if len(xs) < 2:
        return {'msg': _tr('历史数据不够（至少 2 张委外单），先保持标准损耗率 {p:g}%', p=lo['std_loss_pct'] or 0)}
    k = (len(xs) - 1) * 0.75
    p75 = xs[int(math.floor(k))] + (xs[int(math.ceil(k))] - xs[int(math.floor(k))]) * (k - math.floor(k))
    txt = _tr('{n} 张委外单的实际损耗率：最低 {a:.2f}%，中位 {m:.2f}%，75 分位 {p:.2f}%，最高 {b:.2f}%；当前标准 {s:g}%。', n=len(xs), a=xs[0], m=xs[len(xs) // 2], p=p75, b=xs[-1],
              s=lo['std_loss_pct'] or 0)
    if p75 > (lo['std_loss_pct'] or 0) * 1.2:
        txt += _tr('建议把标准损耗率调到约 {p:.2f}%，或者先查供应商工艺。', p=p75)
    elif p75 < (lo['std_loss_pct'] or 0) * 0.6:
        txt += _tr('实际损耗明显低于标准，可以收紧到约 {p:.2f}%。', p=max(p75, 0.1))
    else:
        txt += _tr('标准损耗率合理，保持。')
    return {'msg': txt, 'text': txt}


# ───────────────────────── 超耗扣款 ─────────────────────────
def _mark_loss(c, d):
    if d['loss']:
        lo = db.get(c, 'os_loss', d['loss'])
        if lo:
            db.update(c, 'os_loss', lo['id'], {'judge': 'deducted' if d['progress'] in ('approved', 'settled') else lo['judge'],
                                               'deducted_amt': K.r2(d['amount_ok'] or 0) if d['progress'] in ('approved', 'settled') else lo['deducted_amt']}, raw=True)


@action('os_deduct', 'first_ok')
def _ded_first(c, d, body, user):
    K.need(d['progress'] == 'first', _tr('不是待初审状态'))
    K.need((d['amount_apply'] or 0) > 0, _tr('申请扣款金额要大于 0'))
    db.update(c, 'os_deduct', d['id'], {'progress': 'review', 'first_by': K.who(user), 'first_at': clock.now(), 'first_note': body.get('note') or d['first_note']}, raw=True)
    return {'msg': _tr('初审通过，待复核')}


def _review_ok(c, d, user):
    if K.p(c, 'os_dual_review') == '1' and d['first_by'] and d['first_by'] == K.who(user):
        raise HTTPException(403, _tr('双人复核：复核人不能是初审人（{u}）', u=d['first_by']))


@action('os_deduct', 'approve')
def _ded_approve(c, d, body, user):
    K.need(d['progress'] == 'review', _tr('不是待复核状态'))
    _review_ok(c, d, user)
    db.update(c, 'os_deduct', d['id'], {'progress': 'approved', 'review_by': K.who(user), 'review_at': clock.now(), 'review_note': body.get('note') or d['review_note'],
                                        'amount_ok': d['amount_apply'], 'amount_cut': 0}, raw=True)
    _mark_loss(c, db.get(c, 'os_deduct', d['id']))
    return {'msg': _tr('已核准 {a:,.2f}，结算时扣回', a=d['amount_apply'] or 0)}


@action('os_deduct', 'partial')
def _ded_partial(c, d, body, user):
    K.need(d['progress'] == 'review', _tr('不是待复核状态'))
    _review_ok(c, d, user)
    amt = K.num(body.get('amount'), -1)
    K.need(0 <= amt <= (d['amount_apply'] or 0) + 1e-9, _tr('核准金额要在 0 和申请金额 {a:,.2f} 之间', a=d['amount_apply'] or 0))
    K.need(body.get('reason'), _tr('请填核减理由'))
    db.update(c, 'os_deduct', d['id'], {'progress': 'approved', 'review_by': K.who(user), 'review_at': clock.now(), 'amount_ok': K.r2(amt),
                                        'amount_cut': K.r2((d['amount_apply'] or 0) - amt), 'cut_reason': body['reason']}, raw=True)
    _mark_loss(c, db.get(c, 'os_deduct', d['id']))
    return {'msg': _tr('部分核准 {a:,.2f}（核减 {b:,.2f}）', a=amt, b=(d['amount_apply'] or 0) - amt)}


@action('os_deduct', 'reject')
def _ded_reject(c, d, body, user):
    K.need(d['progress'] in ('first', 'review'), _tr('当前状态不能驳回'))
    db.update(c, 'os_deduct', d['id'], {'progress': 'rejected', 'review_by': K.who(user), 'review_at': clock.now(), 'review_note': body.get('note')}, raw=True)
    return {'msg': _tr('已驳回')}


# ───────────────────────── 委外结算 ─────────────────────────
def _sup_match(c, s, row):
    if s['supplier_id'] and row.get('supplier_id'):
        return s['supplier_id'] == row['supplier_id']
    return (row.get('supplier') or '') == (s['supplier'] or '')


def settle_totals(c, sid):
    s = db.get(c, 'os_settle', sid)
    ls = K.lines(c, 'os_settle_line', 'settle', sid)
    fee = sum(x['fee'] or 0 for x in ls if x['kind'] in ('fee', 'rework'))
    loss = sum(x['deduct'] or 0 for x in ls if x['kind'] == 'loss')
    other = sum(x['deduct'] or 0 for x in ls if x['kind'] == 'other')
    net = fee - loss - other
    tax = net * (s['tax_rate'] if s['tax_rate'] is not None else 13) / 100
    judges = [db.get(c, 'os_receipt', x['receipt'])['loss_judge'] for x in ls if x['receipt'] and db.get(c, 'os_receipt', x['receipt'])]
    worst = max(judges, key=lambda j: RANK.get(j, 0)) if judges else None
    db.update(c, 'os_settle', sid, {'line_count': len(ls), 'receipt_count': len({x['receipt'] for x in ls if x['receipt']}),
                                    'qty': K.r4(sum(x['qty'] or 0 for x in ls if x['kind'] == 'fee')), 'fee': K.r2(fee), 'loss_deduct': K.r2(loss),
                                    'other_deduct': K.r2(other), 'net': K.r2(net), 'tax': K.r2(tax), 'total': K.r2(net + tax),
                                    'uninvoiced': K.r2(net + tax - (s['invoiced'] or 0)), 'loss_judge': worst}, raw=True)


def collect(c, s):
    """生成结算明细：已入库、还没结完的回货行（加工费）+ 本方应付的返工工费 + 已核准待兑现的扣款单。"""
    for x in K.lines(c, 'os_settle_line', 'settle', s['id']):
        db.delete(c, 'os_settle_line', x['id'])
    upto = K.as_date(s['settle_date']) or K.today()
    st = TABLES['os_settle']
    busy = {}           # 别的草稿结算单已经占用的（避免两张草稿重复结同一行）
    for o in db.rows(c, 'os_settle', st.c.id != s['id'], st.c.status == 'draft'):
        for x in K.lines(c, 'os_settle_line', 'settle', o['id']):
            if x['receipt_line']:
                busy[('rl', x['receipt_line'])] = busy.get(('rl', x['receipt_line']), 0) + (x['qty'] or 0)
            if x['rework']:
                busy[('rw', x['rework'])] = 1
            if x['deduct_doc']:
                busy[('dd', x['deduct_doc'])] = 1
    seq = 0
    fee_doc = K.p(c, 'os_fee_doc')
    rt = TABLES['os_receipt']
    for r in db.rows(c, 'os_receipt', rt.c.status == 'posted', order=rt.c.receipt_date):
        if not _sup_match(c, s, r) or (r['receipt_date'] and r['receipt_date'] > upto):
            continue
        o = db.get(c, 'outsource_order', r['order'])
        for y in K.lines(c, 'os_receipt_line', 'receipt', r['id']):
            q = (y['qty_ok'] or 0) - (y['qty_settled'] or 0) - busy.get(('rl', y['id']), 0)
            if q <= 1e-9:
                continue
            price = y['price']
            if fee_doc == 'settle' or price in (None, ''):
                got = K.price_for(c, s['supplier_id'], y['material'], y['process'], q, r['receipt_date'])
                price = got[0] if got else (price or (o or {}).get('unit_price') or 0)
            fee = K.r2(q * (price or 0))
            seq += 1
            db.insert(c, 'os_settle_line', {'settle': s['id'], 'seq': seq, 'kind': 'fee', 'material': y['material'], 'qty': K.r4(q), 'qty_ng': y['qty_ng'], 'price': price,
                                            'tax_rate': y['tax_rate'], 'fee': fee, 'std_loss': y['std_loss'], 'act_loss': y['act_loss'], 'over_qty': None, 'deduct': 0,
                                            'net': fee, 'total': K.r2(fee * (1 + (y['tax_rate'] or 0) / 100)), 'process': y['process'], 'receipt': r['id'], 'receipt_line': y['id'],
                                            'order': r['order'], 'receipt_date': r['receipt_date']}, raw=True)
    used = {x['rework'] for o in db.rows(c, 'os_settle', st.c.status == 'confirmed') for x in K.lines(c, 'os_settle_line', 'settle', o['id']) if x['rework']}
    for f in db.rows(c, 'os_rework', TABLES['os_rework'].c.status.in_(('released', 'closed'))):
        if f['id'] in used or ('rw', f['id']) in busy or not _sup_match(c, s, f) or (f['our_payable'] or 0) <= 0:
            continue
        seq += 1
        db.insert(c, 'os_settle_line', {'settle': s['id'], 'seq': seq, 'kind': 'rework', 'material': f['material'], 'qty': f['qty_ok'], 'price': f['rework_price'],
                                        'fee': f['our_payable'], 'deduct': 0, 'net': f['our_payable'], 'total': K.r2((f['our_payable'] or 0) * (1 + (f['tax_rate'] or 0) / 100)),
                                        'process': f['process'], 'rework': f['id'], 'order': f['order'], 'remark': _tr('返工工费 {c}', c=f['code'])}, raw=True)
    dt = TABLES['os_deduct']
    for d in db.rows(c, 'os_deduct', dt.c.progress == 'approved', dt.c.settle.is_(None)):
        if ('dd', d['id']) in busy or not _sup_match(c, s, d):
            continue
        seq += 1
        kind = 'loss' if d['source'] in ('loss', 'supplement') else 'other'
        db.insert(c, 'os_settle_line', {'settle': s['id'], 'seq': seq, 'kind': kind, 'material': d['component'], 'over_qty': d['over_qty'], 'deduct': d['amount_ok'] or 0,
                                        'fee': 0, 'net': -(d['amount_ok'] or 0), 'total': -(d['amount_ok'] or 0), 'order': d['order'], 'deduct_doc': d['id'],
                                        'remark': _tr('扣款单 {c}', c=d['code'])}, raw=True)
    settle_totals(c, s['id'])
    return seq


@action('os_settle', 'collect')
def _settle_collect(c, s, body, user):
    K.need(s['status'] == 'draft', _tr('只有草稿能重新生成'))
    n = collect(c, s)
    s = db.get(c, 'os_settle', s['id'])
    return {'msg': _tr('已生成 {n} 行：加工费 {f:,.2f} − 超耗扣款 {l:,.2f} − 其他扣款 {o:,.2f} = 应付净额 {t:,.2f}', n=n, f=s['fee'] or 0, l=s['loss_deduct'] or 0,
                       o=s['other_deduct'] or 0, t=s['net'] or 0)}


def _settle_saved(c, sid, user, op):
    s = db.get(c, 'os_settle', sid)
    vals = {}
    if s['supplier'] and not s['supplier_id']:
        vals['supplier_id'] = K.supplier_id(c, s['supplier'])
    if not s['period']:
        vals['period'] = K.period_of(s['settle_date'])
    if not s['terms'] and (vals.get('supplier_id') or s['supplier_id']):
        sp = db.get(c, 'supplier', vals.get('supplier_id') or s['supplier_id']) or {}
        if sp.get('terms_days'):
            vals['terms'] = _tr('{n} 天', n=sp['terms_days'])
    if vals:
        db.update(c, 'os_settle', sid, vals, raw=True)
    if op == 'create' and not K.lines(c, 'os_settle_line', 'settle', sid):
        collect(c, db.get(c, 'os_settle', sid))
    else:
        settle_totals(c, sid)


def generate(c, supplier=None, settle_date=None, user=None):
    """生成结算单：给定供应商（或所有有待结算回货的供应商）各一张草稿。返回 [id]。"""
    rt = TABLES['os_receipt']
    sups = set()
    for r in db.rows(c, 'os_receipt', rt.c.status == 'posted'):
        if any((y['qty_ok'] or 0) - (y['qty_settled'] or 0) > 1e-9 for y in K.lines(c, 'os_receipt_line', 'receipt', r['id'])):
            sups.add(r['supplier'])
    if supplier:
        sups = {supplier}
    ids = []
    for sp in sorted(x for x in sups if x):
        sid = db.insert(c, 'os_settle', {'supplier': sp, 'settle_date': K.as_date(settle_date) or K.today(), 'tax_rate': 13})
        _settle_saved(c, sid, user, 'create')
        if not K.lines(c, 'os_settle_line', 'settle', sid):
            db.delete(c, 'os_settle', sid)
            continue
        ids.append(sid)
    return ids


@action('os_settle', 'send')
def _settle_send(c, s, body, user):
    K.need(K.lines(c, 'os_settle_line', 'settle', s['id']), _tr('没有结算明细'))
    db.update(c, 'os_settle', s['id'], {'recon': 'sent'}, raw=True)
    K.notify(c, _tr('委外结算待供应商确认：{c}（{s}）', c=s['code'], s=s['supplier']), _tr('应付净额 {n:,.2f}，价税合计 {t:,.2f}', n=s['net'] or 0, t=s['total'] or 0),
             role='buyer', link='/e/os_settle')
    return {'msg': _tr('已发送供应商确认')}


@action('os_settle', 'supplier_reply')
def _settle_reply(c, s, body, user):
    K.need(s['recon'] in ('sent', 'disputed'), _tr('还没发送确认'))
    res = body.get('result') or 'confirmed'
    K.need(res in ('confirmed', 'disputed'), _tr('对方意见只能是确认 / 有争议'))
    db.update(c, 'os_settle', s['id'], {'recon': res, 'dispute_note': body.get('note') or s['dispute_note']}, raw=True)
    return {'msg': _tr('供应商已确认') if res == 'confirmed' else _tr('供应商有异议：{n}', n=body.get('note') or '')}


@action('os_settle', 'add_deduct')
def _settle_add(c, s, body, user):
    amt = K.num(body.get('amount'))
    K.need(amt > 0, _tr('扣款金额要大于 0'))
    seq = len(K.lines(c, 'os_settle_line', 'settle', s['id'])) + 1
    db.insert(c, 'os_settle_line', {'settle': s['id'], 'seq': seq, 'kind': 'other', 'deduct': K.r2(amt), 'fee': 0, 'net': -K.r2(amt), 'total': -K.r2(amt),
                                    'remark': body.get('reason') or _tr('其他扣款')}, raw=True)
    settle_totals(c, s['id'])
    return {'msg': _tr('已登记扣款 {a:,.2f}', a=amt)}


@action('os_settle', 'confirm')
def _settle_confirm(c, s, body, user):
    K.need(s['status'] == 'draft', _tr('只有草稿能确认'))
    K.need(s['recon'] in ('confirmed', 'archived'), _tr('供应商还没确认对账（先“发送确认”，对方确认后再确认结算）'))
    ls = K.lines(c, 'os_settle_line', 'settle', s['id'])
    K.need(ls, _tr('没有结算明细'))
    rcp, orders = set(), set()
    for x in ls:
        if x['receipt_line']:
            y = db.get(c, 'os_receipt_line', x['receipt_line'])
            K.need((y['qty_settled'] or 0) + (x['qty'] or 0) <= (y['qty_ok'] or 0) + 1e-6, _tr('回货行已被别的结算单结过，请重新生成明细'))
            db.update(c, 'os_receipt_line', y['id'], {'qty_settled': K.r4((y['qty_settled'] or 0) + (x['qty'] or 0))}, raw=True)
            rcp.add(x['receipt'])
            if x['order']:
                orders.add(x['order'])
        if x['deduct_doc']:
            db.update(c, 'os_deduct', x['deduct_doc'], {'progress': 'settled', 'settle': s['id'], 'cash_status': 'done'}, raw=True)
    for rid in rcp:
        ys = K.lines(c, 'os_receipt_line', 'receipt', rid)
        done = all((y['qty_settled'] or 0) + 1e-6 >= (y['qty_ok'] or 0) for y in ys)
        db.update(c, 'os_receipt', rid, {'settle_status': 'done' if done else 'partial'}, raw=True)
    for oid in orders:
        q = sum((y['qty_settled'] or 0) for r in K.by_order(c, 'os_receipt', oid) if r['status'] == 'posted' for y in K.lines(c, 'os_receipt_line', 'receipt', r['id']))
        o = db.get(c, 'outsource_order', oid)
        db.update(c, 'outsource_order', oid, {'qty_settled': K.r4(q), 'settle_status': 'done' if q + 1e-6 >= (o['qty'] or 0) else 'partial'}, raw=True)
    db.update(c, 'os_settle', s['id'], {'status': 'confirmed', 'settle_status': 'done'}, raw=True)
    return {'msg': _tr('已确认结算：应付净额 {n:,.2f}，价税合计 {t:,.2f}（进应付；可下推供应商发票）', n=s['net'] or 0, t=s['total'] or 0)}


@action('os_settle', 'to_invoice')
def _settle_invoice(c, s, body, user):
    K.need(s['status'] == 'confirmed', _tr('先确认结算'))
    sid = s['supplier_id'] or K.supplier_id(c, s['supplier'])
    K.need(sid, _tr('供应商主数据里找不到“{s}”，不能下推发票', s=s['supplier']))
    left = K.r2((s['total'] or 0) - (s['invoiced'] or 0))
    K.need(left > 0.005, _tr('已经全部开票'))
    from datetime import timedelta
    d = K.as_date(body.get('invoice_date')) or K.today()
    sp = db.get(c, 'supplier', sid) or {}
    ratio = left / (s['total'] or left)
    amt, tax = K.r2((s['net'] or 0) * ratio), K.r2((s['tax'] or 0) * ratio)
    iid = db.insert(c, 'ap_invoice', {'invoice_no': body.get('invoice_no') or None, 'supplier': sid, 'invoice_date': d, 'due_date': d + timedelta(days=int(sp.get('terms_days') or 30)),
                                      'amount': amt, 'tax': tax, 'total': K.r2(amt + tax), 'status': 'open', 'remark': _tr('委外结算 {c}', c=s['code'])})
    db.insert(c, 'ap_invoice_line', {'invoice': iid, 'os_settle': s['id'], 'amount': amt, 'tax': tax, 'total': K.r2(amt + tax)}, raw=True)
    sync_invoiced(c, s['id'])
    return {'msg': _tr('已下推供应商发票 {c}（价税合计 {t:,.2f}）', c=db.get(c, 'ap_invoice', iid)['code'], t=amt + tax), 'id': iid}


def sync_invoiced(c, sid):
    it, iv = TABLES['ap_invoice_line'], TABLES['ap_invoice']
    v = c.execute(sa.select(sa.func.coalesce(sa.func.sum(it.c.total), 0)).join(iv, iv.c.id == it.c.invoice).where((it.c.os_settle == sid) & (iv.c.status != 'void'))).scalar() or 0
    s = db.get(c, 'os_settle', sid)
    db.update(c, 'os_settle', sid, {'invoiced': K.r2(v), 'uninvoiced': K.r2((s['total'] or 0) - float(v))}, raw=True)


@action('os_settle', 'void')
def _settle_void(c, s, body, user):
    K.need(s['status'] == 'draft', _tr('只有草稿能作废'))
    db.update(c, 'os_settle', s['id'], {'status': 'void'}, raw=True)
    return {'msg': _tr('已作废')}


def install_erp():
    """内置 ERP 的应付：采购发票明细可以对应委外结算单（校验金额、回写已开票）；应付余额加上已确认的委外结算。"""
    from ..erp import core, purchase
    orig_before, orig_after = core.BEFORE_SAVE.get('ap_invoice'), core.AFTER_SAVE.get('ap_invoice')
    if getattr(orig_before, '_out', False):
        return

    def before(c, h, lines, user, new):
        mine = [ln for ln in lines if ln.get('os_settle')]
        rest = [ln for ln in lines if not ln.get('os_settle')]
        for ln in mine:
            s = db.get(c, 'os_settle', int(ln['os_settle']))
            if not s or s['status'] != 'confirmed':
                raise HTTPException(400, _tr('委外结算单还没确认，不能开票'))
            if (s['supplier_id'] or K.supplier_id(c, s['supplier'])) != h.get('supplier'):
                raise HTTPException(400, _tr('{code} 不是这个供应商的', code=s['code']))
            it, iv = TABLES['ap_invoice_line'], TABLES['ap_invoice']
            done = c.execute(sa.select(sa.func.coalesce(sa.func.sum(it.c.total), 0)).join(iv, iv.c.id == it.c.invoice).where(
                (it.c.os_settle == s['id']) & (iv.c.status != 'void') & ((it.c.id != ln['_id']) if ln.get('_id') else sa.true()))).scalar() or 0
            left = K.r2((s['total'] or 0) - float(done))
            if ln.get('total') is None and ln.get('amount') is None:
                ratio = left / s['total'] if s['total'] else 0
                ln['amount'], ln['tax'] = K.r2((s['net'] or 0) * ratio), K.r2((s['tax'] or 0) * ratio)
            ln['tax'] = K.r2(ln.get('tax') or 0)
            ln['total'] = K.r2((ln.get('amount') or 0) + ln['tax'])
            if abs(ln['total']) > abs(left) + 0.01:
                raise HTTPException(409, _tr('{code} 还能开票 {left:,.2f}，本次 {total:,.2f}', code=s['code'], left=left, total=ln['total']))
        if orig_before and (rest or not mine):
            orig_before(c, h, rest, user, new)
        elif mine and not h.get('due_date'):
            from datetime import timedelta
            sp = db.get(c, 'supplier', h.get('supplier')) or {}
            h['due_date'] = (K.as_date(h.get('invoice_date')) or K.today()) + timedelta(days=int(sp.get('terms_days') or 30))

    def after(c, h, lines, user, new):
        if orig_after:
            orig_after(c, h, [ln for ln in lines if not ln.get('os_settle')], user, new)
        for sid in {int(ln['os_settle']) for ln in lines if ln.get('os_settle')}:
            sync_invoiced(c, sid)
    before._out = True
    core.BEFORE_SAVE['ap_invoice'] = before
    core.AFTER_SAVE['ap_invoice'] = after
    orig_pay = purchase.payable
    if not getattr(orig_pay, '_out', False):
        def payable(c, supplier, before=None) -> float:
            v = orig_pay(c, supplier, before)
            st = TABLES['os_settle']
            q = sa.select(sa.func.coalesce(sa.func.sum(st.c.total), 0)).where((st.c.supplier_id == supplier) & (st.c.status == 'confirmed'))
            if before:
                q = q.where(st.c.settle_date < before)
            return K.r2(v + float(c.execute(q).scalar() or 0))
        payable._out = True
        purchase.payable = payable


def on_invoice_void(c, entity, row, act, body, user, res):
    if entity == 'ap_invoice' and act == 'void':
        for ln in K.lines(c, 'ap_invoice_line', 'invoice', row['id']):
            if ln.get('os_settle'):
                sync_invoiced(c, ln['os_settle'])


# ───────────────────────── 供应商库存对账 ─────────────────────────
@action('os_stock', 'recon_start')
def _recon_start(c, s, body, user):
    K.refresh_period(c, s['id'])
    s = db.get(c, 'os_stock', s['id'])
    db.update(c, 'os_stock', s['id'], {'recon_status': 'sent', 'recon_book': s['balance'], 'recon_at': clock.now(), 'recon_qty': None, 'recon_diff': None}, raw=True)
    K.notify(c, _tr('供应商库存对账：{s} · {m}', s=s['supplier'], m=K._mat(c, s['material'])), _tr('账面结存 {b:g}，请供应商确认', b=s['balance'] or 0), role='buyer',
             link='/e/os_stock')
    return {'msg': _tr('已发起对账（账面结存 {b:g}）', b=s['balance'] or 0)}


@action('os_stock', 'recon_confirm')
def _recon_confirm(c, s, body, user):
    K.need(s['recon_status'] in ('sent', 'disputed'), _tr('先发起对账'))
    q = K.num(body.get('qty'), None)
    K.need(q is not None and q >= 0, _tr('请填对方确认的数量'))
    book = s['recon_book'] if s['recon_book'] is not None else (s['balance'] or 0)
    diff = K.r4(q - book)
    tol = abs(book) * K.pf(c, 'os_recon_tol_pct') / 100
    if abs(diff) <= tol + 1e-9:
        if abs(diff) > 1e-9:
            K.post_stock(c, s['supplier'], s['material'], 'adjust', diff, ref=s['code'], remark=_tr('对账容差内调账'), user=user)
        db.update(c, 'os_stock', s['id'], {'recon_status': 'confirmed', 'recon_qty': q, 'recon_diff': diff, 'remark': body.get('note') or s['remark']}, raw=True)
        return {'msg': _tr('对方已确认（差异 {d:g} 在容差内{a}）', d=diff, a=_tr('，已调账') if abs(diff) > 1e-9 else '')}
    db.update(c, 'os_stock', s['id'], {'recon_status': 'disputed', 'recon_qty': q, 'recon_diff': diff, 'remark': body.get('note') or s['remark']}, raw=True)
    return {'msg': _tr('存在争议：对方 {q:g}，账面 {b:g}，差异 {d:g}（超过容差，查流水后再确认）', q=q, b=book, d=diff)}


@action('os_stock', 'recon_archive')
def _recon_archive(c, s, body, user):
    K.need(s['recon_status'] == 'confirmed', _tr('对方确认后才能归档'))
    db.update(c, 'os_stock', s['id'], {'recon_status': 'archived'}, raw=True)
    return {'msg': _tr('已归档')}


@action('os_stock', 'refresh')
def _stock_refresh(c, s, body, user):
    K.refresh_period(c, s['id'], body.get('period'))
    s = db.get(c, 'os_stock', s['id'])
    return {'msg': _tr('期初 {a:g} + 入账 {b:g} − 出账 {o:g} = 期末 {e:g}', a=s['opening'] or 0, b=s['qty_in'] or 0, o=s['qty_out'] or 0, e=s['balance'] or 0)}


def aging(c):
    """账龄分析：按供应商汇总各账龄档位的结存数量和金额。"""
    res = {}
    for s in db.rows(c, 'os_stock'):
        if (s['balance'] or 0) <= 1e-9:
            continue
        K.refresh_age(c, s['id'])
        s = db.get(c, 'os_stock', s['id'])
        r = res.setdefault(s['supplier'], {'supplier': s['supplier'], 'd30': 0.0, 'd60': 0.0, 'd90': 0.0, 'd90p': 0.0, 'amount': 0.0, 'items': 0, 'max_age': 0})
        r[s['age_band']] += s['amount'] or 0
        r['amount'] += s['amount'] or 0
        r['items'] += 1
        r['max_age'] = max(r['max_age'], s['age_days'] or 0)
    return [{k: (K.r2(v) if isinstance(v, float) else v) for k, v in r.items()} for r in sorted(res.values(), key=lambda x: -x['amount'])]
