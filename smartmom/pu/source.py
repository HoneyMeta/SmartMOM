"""寻源、价格、合同与变更：询价单（邀请供应商、发出、应答率、最低价）、供应商报价（逐行阶梯价、按含税总额排名、定标、下推订单）、
询比价（价格 / 交期 / 质量 / 服务权重评分、推荐、定标、转合同）、采购价目表（上期价、调幅、年化影响、到期续用）、采购合同（阶梯价、
履约进度、生成订单、续签、终止、取价优先级最高）、变更管理（订单 / 合同 / 价目表统一入口：审批、供应商确认、反写原单）。"""
from datetime import timedelta
from itertools import combinations

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action, view
from ..i18n import _tr
from ..schema import TABLES
from . import common as K
from .common import saved


def push(c, code, source_id, lines=None, user=None, target_id=None):
    """docflow 下推，目标是内置 ERP 单据时按 ERP 规则补默认值并重算（erpx.fix_doc）。"""
    from .. import docflow
    tid = docflow.push(c, code, source_id, lines=lines, user=user, target_id=target_id)
    r = docflow.RULES[code]
    from . import erpx
    erpx.fix_doc(c, r.target, tid, user)
    return tid


def _unit(c, mid):
    return (db.get(c, 'material', mid) or {}).get('unit') if mid else None


# ───────────────────────── 询价单 ─────────────────────────
@saved('pu_rfq_line')
def _rfql_saved(c, rid, user, op):
    x = db.get(c, 'pu_rfq_line', rid)
    K.quiet(c, 'pu_rfq_line', rid, {'unit': _unit(c, x['material']), 'budget_amt': K.r2(K.num(x['qty']) * K.num(x.get('budget_price'))) if x.get('budget_price') else None})
    rfq_recount(c, x['rfq'])


@saved('pu_rfq')
def _rfq_saved(c, rid, user, op):
    rfq_recount(c, rid)          # 从请购带明细走单据转换（PU-PR-RFQ：下推 / 选单），这里不自己建行


@saved('pu_rfq_sup')
def _rfqs_saved(c, rid, user, op):
    rfq_recount(c, db.get(c, 'pu_rfq_sup', rid)['rfq'])


def _quotes(c, rfq_id, valid=True):
    t = TABLES['pu_quote']
    conds = [t.c.rfq == rfq_id]
    if valid:
        conds += [t.c.status == 'submitted', t.c.result != 'withdrawn']
    return db.rows(c, 'pu_quote', *conds, order=t.c.amount)


def rfq_recount(c, rid):
    r = db.get(c, 'pu_rfq', rid)
    if not r:
        return
    ls = K.lines(c, 'pu_rfq_line', 'rfq', rid)
    sups = K.lines(c, 'pu_rfq_sup', 'rfq', rid)
    qs = _quotes(c, rid)
    ql = TABLES['pu_quote_line']
    for ln in ls:
        prices = []
        for q in qs:
            for x in db.rows(c, 'pu_quote_line', ql.c.quote == q['id'], (ql.c.rfq_line == ln['id']) | ((ql.c.rfq_line.is_(None)) & (ql.c.material == ln['material']))):
                prices.append((K.num(x.get('price')) or K.num(x.get('price_net')), q['supplier']))
        low = min(prices) if prices else None
        K.quiet(c, 'pu_rfq_line', ln['id'], {'n_quoted': len({s for _, s in prices}), 'lowest': low[0] if low else None, 'lowest_sup': low[1] if low else None})
    budget = K.r2(sum(K.num(x.get('budget_amt')) for x in ls)) or None
    low_amt = min((q['amount'] for q in qs if q.get('amount')), default=None)
    replied = len({q['supplier'] for q in qs})
    n_inv = max(len(sups), replied)
    vals = {'n_lines': len(ls), 'qty_total': K.r4(sum(K.num(x['qty']) for x in ls)), 'budget': budget, 'n_invited': n_inv, 'n_replied': replied,
            'reply_pct': round(replied / n_inv * 100, 1) if n_inv else None, 'lowest_amt': low_amt, 'saving': K.r2(budget - low_amt) if budget and low_amt else None}
    if r['status'] == 'sent' and replied:
        vals['status'] = 'quoting'
    K.quiet(c, 'pu_rfq', rid, vals)


@action('pu_rfq', 'send')
def _rfq_send(c, r, body, user):
    K.need(K.lines(c, 'pu_rfq_line', 'rfq', r['id']), _tr('询价单没有明细'))
    sups = K.lines(c, 'pu_rfq_sup', 'rfq', r['id'])
    if not sups and r['method'] != 'open':
        raise HTTPException(400, _tr('请先在“邀请供应商”里加供应商'))
    made = 0
    for s in sups:
        if s.get('quote') and db.get(c, 'pu_quote', s['quote']):
            continue
        from .. import docflow
        qid = docflow.push(c, 'PU-RFQ-QT', r['id'], user=user)
        db.update(c, 'pu_quote', qid, {'supplier': s['supplier']}, raw=True)
        db.update(c, 'pu_rfq_sup', s['id'], {'sent_at': db.clock.now(), 'quote': qid}, raw=True)
        K.notify_supplier(c, s['supplier'], 'rfq', _tr('询价邀请 {c}：{t}', c=r['code'], t=r['title']),
                          _tr('请在 {d} 前报价（报价口径：{b}）。{q}', d=r['deadline'], b=K.enum_label('pu_rfq', 'basis', r.get('basis')), q=r.get('requirement') or ''),
                          link=f"/e/pu_quote?id={qid}")
        made += 1
    db.update(c, 'pu_rfq', r['id'], {'status': 'sent'}, raw=True)
    rfq_recount(c, r['id'])
    return {'msg': _tr('已发给 {n} 家供应商（各生成一张待录入的报价单）', n=made)}


@action('pu_rfq', 'close')
def _rfq_close(c, r, body, user):
    db.update(c, 'pu_rfq', r['id'], {'status': 'closed'}, raw=True)
    return {'msg': _tr('已截止报价')}


@action('pu_rfq', 'compare')
def _rfq_compare(c, r, body, user):
    t = TABLES['pu_compare']
    ex = db.rows(c, 'pu_compare', t.c.rfq == r['id'], t.c.status.in_(('pending', 'rebid')), limit=1)
    if ex:
        cid = ex[0]['id']
    else:
        from .. import docflow
        cid = docflow.push(c, 'PU-RFQ-CMP', r['id'], user=user)
    score(c, cid)
    x = db.get(c, 'pu_compare', cid)
    return {'msg': _tr('比价单 {c}：有效报价 {n} 家，系统推荐 {s}', c=x['code'], n=x['n_valid'], s=K.sup_label(c, x.get('rec_sup')) or '—'), 'id': cid}


@action('pu_rfq', 'fail')
def _rfq_fail(c, r, body, user):
    db.update(c, 'pu_rfq', r['id'], {'status': 'failed', 'remark': ((r.get('remark') or '') + ' ' + _tr('流标：{v}', v=body.get('reason') or '')).strip()}, raw=True)
    for q in _quotes(c, r['id'], valid=False):
        if q['result'] in ('pending', 'shortlisted'):
            db.update(c, 'pu_quote', q['id'], {'result': 'lost'}, raw=True)
    return {'msg': _tr('已流标')}


@action('pu_rfq', 'reopen')
def _rfq_reopen(c, r, body, user):
    db.update(c, 'pu_rfq', r['id'], {'status': 'sent', 'deadline': max(r['deadline'] or K.today(), K.today()) + timedelta(days=7)}, raw=True)
    return {'msg': _tr('已重新发出，报价截止顺延 7 天')}


@view('pu_rfq', 'pu_low_reply', '应答不足')
def _v_rfq_low(t):
    with db.engine.connect() as c:
        n = K.pf(c, 'pu_rfq_min_reply')
    return t.c.status.in_(('sent', 'quoting', 'closed')) & (sa.func.coalesce(t.c.n_replied, 0) < n)


def rfq_job(c):
    t = TABLES['pu_rfq']
    for r in db.rows(c, 'pu_rfq', t.c.status.in_(('sent', 'quoting')), t.c.deadline < K.today()):
        db.update(c, 'pu_rfq', r['id'], {'status': 'closed'}, raw=True)


# ───────────────────────── 供应商报价 ─────────────────────────
@saved('pu_quote')
def _quote_saved(c, rid, user, op):
    q = db.get(c, 'pu_quote', rid)
    if op == 'create' and q.get('rfq') and not K.lines(c, 'pu_quote_line', 'quote', rid):
        r = db.get(c, 'pu_rfq', q['rfq']) or {}
        vals = {}
        if not q.get('valid_to'):
            vals['valid_to'] = (q.get('quote_date') or K.today()) + timedelta(days=int(r.get('valid_days') or 30))
        if not q.get('quote_date'):
            vals['quote_date'] = K.today()
        if vals:
            db.update(c, 'pu_quote', rid, vals, raw=True)
        for ln in K.lines(c, 'pu_rfq_line', 'rfq', q['rfq']):
            db.insert(c, 'pu_quote_line', {'quote': rid, 'seq': ln['seq'], 'rfq_line': ln['id'], 'material': ln['material'], 'qty': ln['qty'], 'unit': ln.get('unit'),
                                           'moq': 0, 'price_net': 0, 'tax_rate': q.get('tax_rate') or 13, 'lead_days': 0}, raw=True)
    quote_recount(c, rid)


@saved('pu_quote_line')
def _ql_saved(c, rid, user, op):
    x = db.get(c, 'pu_quote_line', rid)
    q = db.get(c, 'pu_quote', x['quote'])
    tr = K.num(x.get('tax_rate'), K.num(q.get('tax_rate'), 13)) if x.get('tax_rate') is not None else K.num(q.get('tax_rate'), 13)
    pn = K.num(x.get('price_net'))
    K.quiet(c, 'pu_quote_line', rid, {'tax_rate': tr, 'price': round(pn * (1 + tr / 100), 4), 'amount_net': K.r2(K.num(x['qty']) * pn),
                                      'amount': K.r2(K.num(x['qty']) * pn * (1 + tr / 100)), 'unit': _unit(c, x['material'])})
    quote_recount(c, x['quote'])


def quote_recount(c, qid):
    q = db.get(c, 'pu_quote', qid)
    ls = K.lines(c, 'pu_quote_line', 'quote', qid)
    amt = K.r2(sum(K.num(x.get('amount')) for x in ls))
    tiers = max([sum(1 for k in ('tier1_qty', 'tier2_qty') if x.get(k)) for x in ls] or [0])
    lead = int(q.get('lead_days') or max([int(x.get('lead_days') or 0) for x in ls] or [0]))
    K.quiet(c, 'pu_quote', qid, {'amount_net': K.r2(sum(K.num(x.get('amount_net')) for x in ls)), 'amount': amt, 'amount_base': K.r2(amt * K.num(q.get('fx'), 1)),
                                 'n_lines': len(ls), 'qty_total': K.r4(sum(K.num(x['qty']) for x in ls)), 'moq': min([K.num(x.get('moq')) for x in ls] or [0]),
                                 'n_tiers': tiers, 'avail_date': (q.get('quote_date') or K.today()) + timedelta(days=lead), 'lead_days': lead or q.get('lead_days')})


def rank(c, rfq_id):
    qs = [q for q in _quotes(c, rfq_id) if q.get('amount')]
    low = min((q['amount'] for q in qs), default=None)
    for i, q in enumerate(sorted(qs, key=lambda x: x['amount'])):
        K.quiet(c, 'pu_quote', q['id'], {'rank': i + 1, 'vs_low_pct': round((q['amount'] - low) / low * 100, 2) if low else None,
                                         'price_index': round(q['amount'] / low * 100, 1) if low else None})
    rfq_recount(c, rfq_id)


def tier_price(ln, qty) -> float:
    """报价行 / 合同行按数量取阶梯价（未税）。"""
    p = K.num(ln.get('price_net'))
    for k in ('tier1', 'tier2'):
        if ln.get(k + '_qty') and ln.get(k + '_price') and qty >= K.num(ln[k + '_qty']):
            p = K.num(ln[k + '_price'])
    return p


@action('pu_quote', 'submit')
def _q_submit(c, q, body, user):
    ls = K.lines(c, 'pu_quote_line', 'quote', q['id'])
    K.need(ls, _tr('报价单没有明细'))
    K.need(q.get('supplier'), _tr('请选择供应商'))
    bad = [x['seq'] for x in ls if K.num(x.get('price_net')) <= 0]
    K.need(not bad, _tr('第 {s} 行还没有报价（未税单价）', s=', '.join(str(b) for b in bad)))
    db.update(c, 'pu_quote', q['id'], {'status': 'submitted'}, raw=True)
    if q.get('rfq'):
        t = TABLES['pu_rfq_sup']
        for s in db.rows(c, 'pu_rfq_sup', t.c.rfq == q['rfq'], t.c.supplier == q['supplier']):
            db.update(c, 'pu_rfq_sup', s['id'], {'replied': True, 'quote': q['id']}, raw=True)
        if not db.rows(c, 'pu_rfq_sup', t.c.rfq == q['rfq'], t.c.supplier == q['supplier']):
            db.insert(c, 'pu_rfq_sup', {'rfq': q['rfq'], 'supplier': q['supplier'], 'replied': True, 'quote': q['id']}, raw=True)
        rank(c, q['rfq'])
    q = db.get(c, 'pu_quote', q['id'])
    return {'msg': _tr('已提交：含税总额 {a:,.2f}，排名 {r}', a=q['amount'] or 0, r=q.get('rank') or '—')}


@action('pu_quote', 'shortlist')
def _q_short(c, q, body, user):
    db.update(c, 'pu_quote', q['id'], {'result': 'shortlisted'}, raw=True)
    return {'msg': _tr('已入围')}


def award_quote(c, q, user, reason=''):
    db.update(c, 'pu_quote', q['id'], {'result': 'won'}, raw=True)
    if q.get('rfq'):
        for o in _quotes(c, q['rfq'], valid=False):
            if o['id'] != q['id'] and o['result'] in ('pending', 'shortlisted', 'won'):
                db.update(c, 'pu_quote', o['id'], {'result': 'lost'}, raw=True)
        db.update(c, 'pu_rfq', q['rfq'], {'status': 'awarded', 'winner': q['supplier']}, raw=True)
        for s in K.lines(c, 'pu_rfq_sup', 'rfq', q['rfq']):
            if s['supplier'] != q['supplier']:
                K.notify_supplier(c, s['supplier'], 'rfq', _tr('询价结果 {c}', c=K.label(c, 'pu_rfq', q['rfq'])), _tr('感谢参与，本次未中标。'))
        K.notify_supplier(c, q['supplier'], 'rfq', _tr('中标通知 {c}', c=K.label(c, 'pu_rfq', q['rfq'])), _tr('你的报价 {q} 已中标。{r}', q=q['code'], r=reason or ''))


@action('pu_quote', 'award')
def _q_award(c, q, body, user):
    award_quote(c, q, user, body.get('reason') or '')
    if q.get('rfq'):
        t = TABLES['pu_compare']
        for cm in db.rows(c, 'pu_compare', t.c.rfq == q['rfq'], t.c.status == 'pending'):
            score(c, cm['id'])
            _apply_award(c, db.get(c, 'pu_compare', cm['id']), q, body.get('reason') or _tr('在报价单上直接定标'))
    return {'msg': _tr('已定标：{s}', s=K.sup_label(c, q['supplier']))}


@action('pu_quote', 'withdraw')
def _q_withdraw(c, q, body, user):
    db.update(c, 'pu_quote', q['id'], {'result': 'withdrawn'}, raw=True)
    if q.get('rfq'):
        rank(c, q['rfq'])
    return {'msg': _tr('已登记供应商撤回')}


@action('pu_quote', 'compare')
def _q_compare(c, q, body, user):
    K.need(q.get('rfq'), _tr('没有关联询价单，不能横向比价'))
    rank(c, q['rfq'])
    out = [_tr('询价单 {c} 各家报价（按含税总额升序）：', c=K.label(c, 'pu_rfq', q['rfq']))]
    for x in _quotes(c, q['rfq']):
        out.append(_tr('{r}. {s}：含税 {a:,.2f}，较最低价 +{p}%，交期 {d} 天，起订量 {m:g}，{res}', r=x.get('rank') or '-', s=K.sup_label(c, x['supplier']), a=x['amount'] or 0,
                       p=x.get('vs_low_pct') or 0, d=x.get('lead_days') or 0, m=x.get('moq') or 0, res=K.enum_label('pu_quote', 'result', x['result'])))
    return {'msg': _tr('横向比价'), 'text': '\n'.join(out)}


@action('pu_quote', 'to_po')
def _q_to_po(c, q, body, user):
    if q.get('rfq') and q['result'] != 'won':
        raise HTTPException(409, _tr('报价还没中标：先定标再下推采购订单'))
    pid = push(c, 'PU-QT-PO', q['id'], user=user)
    return {'msg': _tr('已生成采购订单 {c}（草稿）', c=K.label(c, 'purchase_order', pid)), 'id': pid}


@action('pu_quote', 'void')
def _q_void(c, q, body, user):
    db.update(c, 'pu_quote', q['id'], {'status': 'void'}, raw=True)
    return {'msg': _tr('已作废')}


@view('pu_quote', 'pu_lost', '未中标 / 撤回')
def _v_q_lost(t):
    return t.c.result.in_(('lost', 'withdrawn'))


# ───────────────────────── 询比价 ─────────────────────────
@saved('pu_compare')
def _cmp_saved(c, rid, user, op):
    if op == 'create':
        score(c, rid)


def _quality_score(c, sid):
    """质量分：供应商质量绩效分；没有就取最近一次有总分的供应商绩效；都没有 → None（数据不足，不计分。以前默认 80 分）。"""
    s = db.get(c, 'supplier', sid) or {}
    if s.get('q_score') is not None:
        return K.num(s['q_score'])
    t = TABLES['supplier_perf']
    rs = db.rows(c, 'supplier_perf', t.c.supplier == sid, t.c.total.isnot(None), order=t.c.id.desc(), limit=1)
    return K.num(rs[0]['total']) if rs else None


def _service_score(c, sid):
    """服务分：最近一次有综合得分的绩效记分卡；没有 → None（数据不足，不计分。以前默认 80 分）。"""
    t = TABLES['supplier_perf']
    rs = db.rows(c, 'supplier_perf', t.c.supplier == sid, t.c.pu_score6.isnot(None), order=t.c.id.desc(), limit=1)
    return K.num(rs[0]['pu_score6']) if rs else None


def _no_data_note(missing):
    return _tr('数据不足：{x}不计分', x=_tr('、').join(missing)) if missing else None


NO_DATA_ITEMS = ('交期分', '质量分', '服务分')


def _auto_notes():
    """系统自动写的“数据不足”备注（各种缺项组合，顺序同 NO_DATA_ITEMS）：重新评分时跟着变，手填的备注不动。"""
    items = [_tr(x) for x in NO_DATA_ITEMS]
    return {_no_data_note(list(m)) for n in range(1, len(items) + 1) for m in combinations(items, n)}


def score(c, cid):
    """按权重评分：价格分 = 最低价 ÷ 报价 × 100；交期分 = 最短交期 ÷ 交期 × 100；质量分 / 服务分可手填，空的取供应商质量绩效分 / 绩效记分卡；
    最低价法只看价格。质量分 / 服务分没有数据：不打分（备注写“数据不足”），加权总分只按有分的项、权重归一（和供应商质量记分卡同一口径；以前默认 80 分）。
    报价没填交期（交期天数空或 0）同样不打交期分（以前按 100 分算）。"""
    cm = db.get(c, 'pu_compare', cid)
    rfq = db.get(c, 'pu_rfq', cm['rfq']) or {}
    allq = _quotes(c, cm['rfq'], valid=False)
    qs = [q for q in allq if q['status'] == 'submitted' and q['result'] != 'withdrawn' and q.get('amount')]
    have = {x['quote']: x for x in K.lines(c, 'pu_compare_line', 'cmp', cid)}
    low = min((q['amount'] for q in qs), default=None)
    high = max((q['amount'] for q in qs), default=None)
    min_lead = min((int(q.get('lead_days') or 0) for q in qs if q.get('lead_days')), default=0)
    w = {k: K.num(cm.get('w_' + k)) for k in ('price', 'delivery', 'quality', 'service')}
    wsum = sum(w.values()) or 1
    scored = []
    for q in qs:
        ex = have.get(q['id']) or {}
        sp = round(low / q['amount'] * 100, 1) if low else 0
        lead = int(q.get('lead_days') or 0)
        sd = round(min_lead / lead * 100, 1) if lead and min_lead else None       # 没有交期：不打分（以前 100 分）
        sq = K.num(ex.get('s_quality')) if ex.get('s_quality') is not None else _quality_score(c, q['supplier'])
        ss = K.num(ex.get('s_service')) if ex.get('s_service') is not None else _service_score(c, q['supplier'])
        if cm['method'] == 'lowest':
            tot = sp
        else:
            have_ = [(w[k], s) for k, s in (('price', sp), ('delivery', sd), ('quality', sq), ('service', ss)) if s is not None]
            tot = round(sum(a * b for a, b in have_) / (sum(a for a, _ in have_) or wsum), 2)
        scored.append((q, sp, sd, sq, ss, tot, ex))
    scored.sort(key=lambda x: (-x[5], x[0]['amount']))
    autos = _auto_notes()
    for i, (q, sp, sd, sq, ss, tot, ex) in enumerate(scored):
        vals = {'seq': i + 1, 'supplier': q['supplier'], 'quote': q['id'], 'amount': q['amount'], 'vs_low': round((q['amount'] - low) / low * 100, 2) if low else None,
                'lead_days': q.get('lead_days'), 'promise_date': q.get('avail_date'), 'moq': q.get('moq'), 'pay_text': K.label(c, 'pay_term', q.get('pay_term')) if q.get('pay_term') else '',
                's_price': sp, 's_delivery': sd, 's_quality': sq, 's_service': ss, 'total': tot, 'rank': i + 1,
                'verdict': 'rec' if i == 0 else 'ok' if tot >= 60 else 'reject'}
        note = _no_data_note([_tr(k) for k, v in zip(NO_DATA_ITEMS, (sd, sq, ss)) if v is None])
        if not ex.get('remark') or ex.get('remark') in autos:          # 自动写的“数据不足”跟着变；手填的备注不动
            vals['remark'] = note
        if ex:
            K.quiet(c, 'pu_compare_line', ex['id'], vals)
        else:
            db.insert(c, 'pu_compare_line', {'cmp': cid, **vals, 'won': False}, raw=True)
    for qid, ex in have.items():
        if qid not in {q['id'] for q in qs}:
            db.delete(c, 'pu_compare_line', ex['id'])
    ls = K.lines(c, 'pu_rfq_line', 'rfq', cm['rfq'])
    best = scored[0] if scored else None
    lowq = min(qs, key=lambda q: q['amount']) if qs else None
    vals = {'n_items': len(ls), 'qty_total': K.r4(sum(K.num(x['qty']) for x in ls)), 'n_invited': rfq.get('n_invited') or len(allq), 'n_valid': len(qs),
            'n_withdrawn': sum(1 for q in allq if q['result'] == 'withdrawn'), 'spread_pct': round((high - low) / low * 100, 2) if low else None,
            'low_sup': lowq['supplier'] if lowq else None, 'low_amt': low, 'rec_sup': best[0]['supplier'] if best else None, 'rec_score': best[5] if best else None,
            'budget': rfq.get('budget'), 'req': rfq.get('req'), 'title': cm.get('title') or rfq.get('title')}
    K.quiet(c, 'pu_compare', cid, vals)
    return db.get(c, 'pu_compare', cid)


@action('pu_compare', 'score')
def _cmp_score(c, cm, body, user):
    cm = score(c, cm['id'])
    return {'msg': _tr('已重新评分：有效报价 {n} 家，推荐 {s}（{v} 分）', n=cm['n_valid'], s=K.sup_label(c, cm.get('rec_sup')) or '—', v=cm.get('rec_score') or 0)}


def _apply_award(c, cm, q, reason):
    ln = next((x for x in K.lines(c, 'pu_compare_line', 'cmp', cm['id']) if x['quote'] == q['id']), None)
    for x in K.lines(c, 'pu_compare_line', 'cmp', cm['id']):
        K.quiet(c, 'pu_compare_line', x['id'], {'won': x['quote'] == q['id']})
    low = cm.get('low_amt')
    win = q.get('amount') or 0
    bud = cm.get('budget')
    db.update(c, 'pu_compare', cm['id'], {'status': 'awarded', 'win_sup': q['supplier'], 'win_quote': q['id'], 'win_amt': win, 'win_score': (ln or {}).get('total'),
                                          'vs_low_amt': K.r2(win - low) if low else None, 'vs_low_pct': round((win - low) / low * 100, 2) if low else None,
                                          'award_date': K.today(), 'award_reason': reason or cm.get('award_reason'),
                                          'saving': K.r2(bud - win) if bud else None, 'saving_pct': round((bud - win) / bud * 100, 2) if bud else None}, raw=True)


@action('pu_compare', 'award')
def _cmp_award(c, cm, body, user):
    cm = score(c, cm['id'])
    ls = K.lines(c, 'pu_compare_line', 'cmp', cm['id'])
    K.need(ls, _tr('没有有效报价，不能定标'))
    pick = int(body['supplier']) if body.get('supplier') not in (None, '') else cm['rec_sup']
    ln = next((x for x in ls if x['supplier'] == pick), None)
    K.need(ln, _tr('这家供应商没有有效报价'))
    reason = (body.get('reason') or '').strip()
    if pick != cm['rec_sup'] and not reason:
        raise HTTPException(400, _tr('定标结果和系统推荐不同，请填写定标理由'))
    q = db.get(c, 'pu_quote', ln['quote'])
    award_quote(c, q, user, reason)
    _apply_award(c, cm, q, reason)
    return {'msg': _tr('已定标：{s}，金额 {a:,.2f}', s=K.sup_label(c, pick), a=q['amount'] or 0)}


@action('pu_compare', 'to_contract')
def _cmp_contract(c, cm, body, user):
    K.need(cm.get('win_quote'), _tr('还没定标'))
    if cm.get('contract') and db.get(c, 'pu_contract', cm['contract']):
        raise HTTPException(409, _tr('已经转过采购合同 {c}', c=K.label(c, 'pu_contract', cm['contract'])))
    from .. import docflow
    kid = docflow.push(c, 'PU-QT-CT', cm['win_quote'], user=user)
    db.update(c, 'pu_contract', kid, {'rfq': cm['rfq']}, raw=True)
    db.update(c, 'pu_compare', cm['id'], {'contract': kid}, raw=True)
    contract_recount(c, kid)
    return {'msg': _tr('已生成采购合同 {c}（草稿）', c=K.label(c, 'pu_contract', kid)), 'id': kid}


@action('pu_compare', 'rebid')
def _cmp_rebid(c, cm, body, user):
    db.update(c, 'pu_compare', cm['id'], {'status': 'rebid'}, raw=True)
    r = db.get(c, 'pu_rfq', cm['rfq'])
    if r and r['status'] in ('closed', 'awarded', 'quoting', 'sent'):
        db.update(c, 'pu_rfq', r['id'], {'status': 'draft', 'winner': None}, raw=True)
    return {'msg': _tr('已重新招标：询价单退回“待发出”')}


@action('pu_compare', 'abandon')
def _cmp_abandon(c, cm, body, user):
    db.update(c, 'pu_compare', cm['id'], {'status': 'abandoned'}, raw=True)
    db.update(c, 'pu_rfq', cm['rfq'], {'status': 'failed'}, raw=True)
    return {'msg': _tr('已废标')}


@view('pu_compare', 'pu_spread', '报价价差 ≥ 15%')
def _v_cmp_spread(t):
    return sa.func.coalesce(t.c.spread_pct, 0) >= 15


# ───────────────────────── 采购价目表 ─────────────────────────
def _prev_price(c, pl, mid):
    t, lt = TABLES['pu_price_list'], TABLES['pu_price_line']
    r = c.execute(sa.select(lt.c.price).join(t, t.c.id == lt.c.pl).where((t.c.supplier == pl['supplier']) & (t.c.id != pl['id']) & (lt.c.material == mid)
                                                                           & t.c.status.in_(('active', 'expired')) & (t.c.valid_from <= (pl.get('valid_from') or K.today())))
                  .order_by(t.c.valid_from.desc(), lt.c.moq).limit(1)).first()
    if r:
        return float(r.price)
    h = history_price(c, pl['supplier'], mid)
    return round(h[0] * (1 + K.num(h[1], 13) / 100), 4) if h else None


@saved('pu_price_line')
def _pll_saved(c, rid, user, op):
    x = db.get(c, 'pu_price_line', rid)
    pl = db.get(c, 'pu_price_list', x['pl'])
    prev = x.get('prev_price') if x.get('prev_price') is not None else _prev_price(c, pl, x['material'])
    p = K.num(x['price'])
    aq = K.num(x.get('annual_qty'))
    K.quiet(c, 'pu_price_line', rid, {'unit': _unit(c, x['material']), 'tax_rate': x.get('tax_rate') if x.get('tax_rate') is not None else pl.get('tax_rate'), 'prev_price': prev,
                                      'adj_pct': round((p - prev) / prev * 100, 2) if prev else None, 'annual_amt': K.r2(aq * p) if aq else None,
                                      'impact': K.r2((p - prev) * aq) if (prev and aq) else None})
    pl_recount(c, x['pl'])


@saved('pu_price_list')
def _pl_saved(c, rid, user, op):
    pl_recount(c, rid)


def pl_recount(c, rid):
    pl = db.get(c, 'pu_price_list', rid)
    ls = K.lines(c, 'pu_price_line', 'pl', rid)
    ps = [K.num(x['price']) for x in ls]
    adj = [x for x in ls if x.get('adj_pct') not in (None, 0)]
    mats = [x['material'] for x in ls]
    K.quiet(c, 'pu_price_list', rid, {'n_lines': len(ls), 'min_price': min(ps) if ps else None, 'max_price': max(ps) if ps else None,
                                      'avg_price': round(sum(ps) / len(ps), 4) if ps else None, 'n_adj': len(adj),
                                      'avg_adj_pct': round(sum(x['adj_pct'] for x in adj) / len(adj), 2) if adj else None,
                                      'annual_amt': K.r2(sum(K.num(x.get('annual_amt')) for x in ls)), 'annual_impact': K.r2(sum(K.num(x.get('impact')) for x in ls)),
                                      'has_tier': len(mats) != len(set(mats)), 'days_left': (pl['valid_to'] - K.today()).days if pl.get('valid_to') else None})


@action('pu_price_list', 'submit')
def _pl_submit(c, pl, body, user):
    K.need(K.lines(c, 'pu_price_line', 'pl', pl['id']), _tr('价目表没有价格明细'))
    db.update(c, 'pu_price_list', pl['id'], {'status': 'submitted'}, raw=True)
    return {'msg': _tr('已提交审批')}


@action('pu_price_list', 'activate')
def _pl_activate(c, pl, body, user):
    K.need(K.lines(c, 'pu_price_line', 'pl', pl['id']), _tr('价目表没有价格明细'))
    K.need(pl['valid_to'] >= pl['valid_from'], _tr('失效日期早于生效日期'))
    for ln in K.lines(c, 'pu_price_line', 'pl', pl['id']):
        _pll_saved(c, ln['id'], user, 'update')
    db.update(c, 'pu_price_list', pl['id'], {'status': 'active'}, raw=True)
    if (pl.get('notice_days') or 0) > 0:
        K.notify_supplier(c, pl['supplier'], 'po', _tr('价目表 {c} 已生效', c=pl['code']), _tr('有效期 {a} ~ {b}', a=pl['valid_from'], b=pl['valid_to']))
    return {'msg': _tr('已生效：取价优先级 合同价 → 价目表 → 历史价')}


@action('pu_price_list', 'impact')
def _pl_impact(c, pl, body, user):
    pl_recount(c, pl['id'])
    pl = db.get(c, 'pu_price_list', pl['id'])
    out = [_tr('价目表 {c}：{n} 行，调价 {a} 行，平均调幅 {p}%，年度预计采购额 {m:,.2f}，调价年化影响 {i:,.2f}', c=pl['code'], n=pl['n_lines'], a=pl['n_adj'],
               p=pl.get('avg_adj_pct') or 0, m=pl.get('annual_amt') or 0, i=pl.get('annual_impact') or 0)]
    for x in sorted(K.lines(c, 'pu_price_line', 'pl', pl['id']), key=lambda z: -abs(K.num(z.get('impact')))):
        if x.get('impact'):
            out.append(_tr('- {m}：{a} → {b}（{p:+}%），年用量 {q:g}，影响 {i:,.2f}', m=K.mat_label(c, x['material']), a=x.get('prev_price'), b=x['price'], p=x.get('adj_pct') or 0,
                           q=x.get('annual_qty') or 0, i=x['impact']))
    return {'msg': _tr('调价影响测算'), 'text': '\n'.join(out)}


@action('pu_price_list', 'adjust_req')
def _pl_adjust(c, pl, body, user):
    pct = K.num(body.get('pct'))
    K.need(pct, _tr('请填写调幅 %'))
    lines = [{'src_seq': x['seq'], 'field': 'price', 'after': str(round(K.num(x['price']) * (1 + pct / 100), 4))} for x in K.lines(c, 'pu_price_line', 'pl', pl['id'])]
    cid = new_change(c, 'pu_price_list', pl, _tr('单价'), lines, body.get('reason') or _tr('调价 {p:+}%', p=pct), user)
    return {'msg': _tr('已登记调价申请 {c}', c=K.label(c, 'pu_change', cid)), 'id': cid}


@action('pu_price_list', 'expire')
def _pl_expire(c, pl, body, user):
    db.update(c, 'pu_price_list', pl['id'], {'status': 'expired'}, raw=True)
    return {'msg': _tr('已失效')}


@action('pu_price_list', 'void')
def _pl_void(c, pl, body, user):
    db.update(c, 'pu_price_list', pl['id'], {'status': 'void'}, raw=True)
    return {'msg': _tr('已作废')}


def price_from_lists(c, supplier, material, q=0, on=None):
    """价目表取价（未税）：生效中、有效期内、起订量满足的最大档；多张时取价优先级小的。返回 (未税单价, 税率, 来源) 或 None。"""
    on = K.as_date(on) or K.today()
    t, lt = TABLES['pu_price_list'], TABLES['pu_price_line']
    r = c.execute(sa.select(lt.c.price, lt.c.tax_rate, t.c.tax_rate.label('htax'), t.c.basis, t.c.code).join(t, t.c.id == lt.c.pl).where(
        (t.c.supplier == int(supplier)) & (lt.c.material == int(material)) & (t.c.status == 'active') & (t.c.valid_from <= on) & (t.c.valid_to >= on)
        & (sa.func.coalesce(lt.c.moq, 0) <= float(q or 0))).order_by(sa.func.coalesce(t.c.priority, 10), sa.func.coalesce(lt.c.moq, 0).desc()).limit(1)).first()
    if not r:
        return None
    tr = K.num(r.tax_rate if r.tax_rate is not None else r.htax, 13)
    p = float(r.price) / (1 + tr / 100) if (r.basis or 'incl') == 'incl' else float(r.price)
    return round(p, 4), tr, _tr('价目表 {c}', c=r.code)


def history_price(c, supplier, material, days=None):
    """历史价：近 N 天这个供应商这个物料最近一张（非草稿 / 取消）订单的单价。"""
    pt, lt = TABLES['purchase_order'], TABLES['po_line']
    with_days = days if days is not None else int(K.pf(c, 'pu_price_hist_days'))
    r = c.execute(sa.select(lt.c.price, lt.c.tax_rate, pt.c.code).join(pt, pt.c.id == lt.c.purchase_order).where(
        (pt.c.supplier == int(supplier)) & (lt.c.material == int(material)) & pt.c.status.notin_(('draft', 'cancelled')) & lt.c.price.isnot(None)
        & (pt.c.order_date >= K.today() - timedelta(days=with_days))).order_by(pt.c.order_date.desc(), pt.c.id.desc()).limit(1)).first()
    return (float(r.price), r.tax_rate, _tr('历史价 {c}', c=r.code)) if r else None


def pl_job(c):
    t = TABLES['pu_price_list']
    for pl in db.rows(c, 'pu_price_list', t.c.status == 'active', t.c.valid_to < K.today()):
        if pl.get('auto_renew'):
            nv = pl['valid_to'].replace(year=pl['valid_to'].year + 1)
            db.update(c, 'pu_price_list', pl['id'], {'valid_to': nv}, raw=True)
            K.notify(c, _tr('价目表 {c} 到期自动续用至 {d}', c=pl['code'], d=nv), '', role='buyer', link=f"/e/pu_price_list?id={pl['id']}")
        else:
            db.update(c, 'pu_price_list', pl['id'], {'status': 'expired'}, raw=True)
    for pl in db.rows(c, 'pu_price_list', t.c.status == 'active'):
        pl_recount(c, pl['id'])


# ───────────────────────── 采购合同 ─────────────────────────
@saved('pu_contract_line')
def _cl_saved(c, rid, user, op):
    x = db.get(c, 'pu_contract_line', rid)
    m = db.get(c, 'material', x['material']) or {}
    tr = K.num(x.get('tax_rate'), 13) if x.get('tax_rate') is not None else 13
    pn = K.num(x['price']) / (1 + tr / 100)
    K.quiet(c, 'pu_contract_line', rid, {'unit': m.get('unit'), 'spec': m.get('spec'), 'tax_rate': tr, 'price_net': round(pn, 4), 'amount_net': K.r2(K.num(x['qty']) * pn),
                                         'amount': K.r2(K.num(x['qty']) * K.num(x['price'])), 'qty_left': K.r4(K.num(x['qty']) - K.num(x.get('qty_ordered')))})
    contract_recount(c, x['contract'])


@saved('pu_contract')
def _ct_saved(c, rid, user, op):
    contract_recount(c, rid)


def _status_by_date(c, k):
    if k['status'] not in ('signed', 'active', 'expiring', 'expired'):
        return k['status']
    d = K.today()
    if k.get('start') and d < k['start']:
        return 'signed'
    if k.get('end') and d > k['end']:
        return 'expired'
    if k.get('end') and (k['end'] - d).days <= K.pf(c, 'pu_contract_warn_days'):
        return 'expiring'
    return 'active'


def contract_recount(c, rid):
    k = db.get(c, 'pu_contract', rid)
    if not k:
        return
    for x in K.lines(c, 'pu_contract_line', 'contract', rid):          # 已下单数量由单据转换反写，剩余可下单跟着算
        K.quiet(c, 'pu_contract_line', x['id'], {'qty_left': K.r4(K.num(x['qty']) - K.num(x.get('qty_ordered')))})
    ls = K.lines(c, 'pu_contract_line', 'contract', rid)
    amt = K.r2(sum(K.num(x.get('amount')) for x in ls))
    prog = _progress(c, rid)
    months = (k['end'].year - k['start'].year) * 12 + k['end'].month - k['start'].month - (1 if k['end'].day < k['start'].day - 1 else 0) if k.get('start') and k.get('end') else None
    K.quiet(c, 'pu_contract', rid, {'amount_net': K.r2(sum(K.num(x.get('amount_net')) for x in ls)), 'amount': amt, 'amount_base': K.r2(amt * K.num(k.get('fx'), 1)),
                                    'months': months, 'n_lines': len(ls), 'qty_total': K.r4(sum(K.num(x['qty']) for x in ls)),
                                    'prepay_amt': K.r2(amt * K.num(k.get('prepay_pct')) / 100), 'warranty_amt': K.r2(amt * K.num(k.get('warranty_pct')) / 100),
                                    'warranty_return': (k['end'] + timedelta(days=30 * int(k.get('warranty_months') or 0))) if k.get('end') else None,
                                    **prog, 'unordered': K.r2(max(0.0, amt - prog['ordered'])), 'exec_pct': round(prog['ordered'] / amt * 100, 1) if amt else None,
                                    'status': _status_by_date(c, k)})


def _progress(c, rid):
    pt, rt, it, ivt = TABLES['purchase_order'], TABLES['purchase_receipt'], TABLES['ap_invoice_line'], TABLES['ap_invoice']
    pos = db.rows(c, 'purchase_order', pt.c.pu_contract == rid, pt.c.status != 'cancelled')
    ids = [p['id'] for p in pos] or [-1]
    rcs = db.rows(c, 'purchase_receipt', rt.c.purchase_order.in_(ids), rt.c.status == 'done')
    rids = [r['id'] for r in rcs] or [-1]
    inv_l = [dict(x) for x in c.execute(sa.select(it.c.invoice, it.c.total).join(ivt, ivt.c.id == it.c.invoice).where(it.c.purchase_receipt.in_(rids) & (ivt.c.status != 'void'))).mappings()]
    invoiced = sum(K.num(x['total']) for x in inv_l)
    paid = 0.0
    for iid in {x['invoice'] for x in inv_l}:
        inv = db.get(c, 'ap_invoice', iid)
        share = sum(K.num(x['total']) for x in inv_l if x['invoice'] == iid)
        if inv and inv['total']:
            paid += K.num(inv['paid']) * share / inv['total']
    return {'ordered': K.r2(sum(K.num(p['total']) for p in pos)), 'received': K.r2(sum(K.num(r['total']) for r in rcs)), 'invoiced': K.r2(invoiced), 'paid': K.r2(paid)}


def contract_price(c, supplier, material, q=0, on=None):
    """合同取价（未税）：执行中 / 即将到期、期间内的合同行；本次数量达到阶梯起量用阶梯单价。返回 (未税单价, 税率, 来源) 或 None。"""
    on = K.as_date(on) or K.today()
    t, lt = TABLES['pu_contract'], TABLES['pu_contract_line']
    rs = c.execute(sa.select(lt, t.c.code.label('kcode')).join(t, t.c.id == lt.c.contract).where(
        (t.c.supplier == int(supplier)) & (lt.c.material == int(material)) & t.c.status.in_(('active', 'expiring')) & (t.c.start <= on) & (t.c.end >= on))
        .order_by((sa.func.coalesce(lt.c.qty_left, 1) > 0).desc(), t.c.end.desc())).mappings().first()
    if not rs:
        return None
    tr = K.num(rs['tax_rate'], 13)
    p = K.num(rs['tier_price']) if rs.get('tier_qty') and rs.get('tier_price') and float(q or 0) >= K.num(rs['tier_qty']) else K.num(rs['price'])
    return round(p / (1 + tr / 100), 4), tr, _tr('合同 {c}', c=rs['kcode'])


@action('pu_contract', 'activate')
def _ct_activate(c, k, body, user):
    K.need(K.lines(c, 'pu_contract_line', 'contract', k['id']), _tr('合同没有明细'))
    K.need(k.get('pay_term'), _tr('请选择付款条件'))
    K.need(k['end'] >= k['start'], _tr('到期日期早于生效日期'))
    contract_recount(c, k['id'])
    k = db.get(c, 'pu_contract', k['id'])
    K.check_limit(c, user, 'contract', K.num(k['amount']), _tr('采购合同 {c}', c=k['code']))
    db.update(c, 'pu_contract', k['id'], {'status': 'signed'}, raw=True)
    contract_recount(c, k['id'])
    k = db.get(c, 'pu_contract', k['id'])
    return {'msg': _tr('已审核：{s}', s=K.enum_label('pu_contract', 'status', k['status']))}


@action('pu_contract', 'to_order')
def _ct_order(c, k, body, user):
    from .. import docflow
    pct = K.num(body.get('pct'), 100) / 100
    r = docflow.RULES['PU-CT-PO']
    picks = []
    for ln in K.lines(c, 'pu_contract_line', 'contract', k['id']):
        rem = docflow.remain(c, r, ln)
        q = K.r4(rem * pct)
        if q > 1e-9:
            picks.append({'id': ln['id'], 'qty': q})
    K.need(picks, _tr('合同已全部下单'))
    K.check_step(c, k['supplier'], 'order')
    pid = push(c, 'PU-CT-PO', k['id'], lines=picks, user=user)
    contract_recount(c, k['id'])
    return {'msg': _tr('已生成采购订单 {c}（草稿，合同价）', c=K.label(c, 'purchase_order', pid)), 'id': pid}


@action('pu_contract', 'renew')
def _ct_renew(c, k, body, user):
    m = int(K.num(body.get('months'), 12))
    st = k['end'] + timedelta(days=1)
    import calendar
    y, mo = divmod(st.month - 1 + m, 12)
    en = st.replace(year=st.year + y, month=mo + 1, day=min(st.day, calendar.monthrange(st.year + y, mo + 1)[1])) - timedelta(days=1)
    keep = ('name', 'ctype', 'supplier', 'currency', 'fx', 'tax_mode', 'customs', 'pay_term', 'prepay_pct', 'incoterm', 'warranty_pct', 'warranty_months', 'penalty',
            'pur_group', 'project', 'legal', 'pur_org', 'dept', 'owner', 'remark')
    nid = db.insert(c, 'pu_contract', {**{f: k.get(f) for f in keep}, 'sign_date': K.today(), 'start': st, 'end': en, 'prev': k['id'], 'version': (k.get('version') or 1) + 1,
                                       'status': 'draft'})
    for ln in K.lines(c, 'pu_contract_line', 'contract', k['id']):
        db.insert(c, 'pu_contract_line', {f: ln.get(f) for f in ('seq', 'material', 'qty', 'price', 'tax_rate', 'tier_qty', 'tier_price', 'lead_days', 'remark')} | {'contract': nid})
    for ln in K.lines(c, 'pu_contract_line', 'contract', nid):
        _cl_saved(c, ln['id'], user, 'create')
    return {'msg': _tr('已续签：新合同 {c}（草稿，{a} ~ {b}）', c=K.label(c, 'pu_contract', nid), a=st, b=en), 'id': nid}


@action('pu_contract', 'terminate')
def _ct_terminate(c, k, body, user):
    db.update(c, 'pu_contract', k['id'], {'status': 'terminated', 'terminate_reason': body.get('reason') or ''}, raw=True)
    return {'msg': _tr('已终止')}


@action('pu_contract', 'refresh')
def _ct_refresh(c, k, body, user):
    contract_recount(c, k['id'])
    k = db.get(c, 'pu_contract', k['id'])
    return {'msg': _tr('执行率 {p}%：已下单 {o:,.2f}，已收货 {r:,.2f}，已开票 {i:,.2f}，已付款 {pa:,.2f}', p=k.get('exec_pct') or 0, o=k['ordered'] or 0, r=k['received'] or 0,
                       i=k['invoiced'] or 0, pa=k['paid'] or 0)}


@view('pu_contract', 'pu_lag', '执行滞后')
def _v_ct_lag(t):
    return t.c.status.in_(('active', 'expiring')) & (sa.func.coalesce(t.c.exec_pct, 0) < 30)


@view('pu_contract', 'pu_warranty', '质保金未退')
def _v_ct_warranty(t):
    return (sa.func.coalesce(t.c.warranty_amt, 0) > 0) & (t.c.warranty_back.isnot(True)) & t.c.status.in_(('expired', 'terminated', 'expiring'))


def contract_job(c):
    t = TABLES['pu_contract']
    for k in db.rows(c, 'pu_contract', t.c.status.in_(('signed', 'active', 'expiring'))):
        contract_recount(c, k['id'])


# ───────────────────────── 变更管理 ─────────────────────────
DOC_FK = {'purchase_order': 'po', 'pu_contract': 'contract', 'pu_price_list': 'price_list'}
LINES = {'purchase_order': ('po_line', 'purchase_order'), 'pu_contract': ('pu_contract_line', 'contract'), 'pu_price_list': ('pu_price_line', 'pl')}
HEAD_FIELDS = {'purchase_order': {'due', 'remark'}, 'pu_contract': {'end', 'remark'}, 'pu_price_list': {'valid_to', 'remark'}}
DATE_FIELDS = {'due', 'end', 'valid_to'}


def _doc_of(c, chg):
    fk = DOC_FK[chg['doc_kind']]
    return db.get(c, chg['doc_kind'], chg[fk]) if chg.get(fk) else None


def _src_line(c, chg, seq):
    le, fk = LINES[chg['doc_kind']]
    doc = _doc_of(c, chg)
    return db.get(c, le, **{fk: doc['id'], 'seq': int(seq)}) if doc and seq not in (None, '') else None


@saved('pu_change')
def _chg_saved(c, rid, user, op):
    x = db.get(c, 'pu_change', rid)
    doc = _doc_of(c, x)
    vals = {'doc_code': (doc or {}).get('code'), 'supplier': (doc or {}).get('supplier')}
    if op == 'create':
        vals.update(applicant=x.get('applicant') or K.who(user), apply_time=db.clock.now())
    K.quiet(c, 'pu_change', rid, vals)
    change_recount(c, rid)


@saved('pu_change_line')
def _chgl_saved(c, rid, user, op):
    change_line_fill(c, rid)
    change_recount(c, db.get(c, 'pu_change_line', rid)['chg'])


def _fmt(v):
    if v is None:
        return ''
    if isinstance(v, float):
        return f'{v:g}'
    return str(v)


def change_line_fill(c, rid):
    x = db.get(c, 'pu_change_line', rid)
    chg = db.get(c, 'pu_change', x['chg'])
    doc = _doc_of(c, chg)
    if not doc:
        return
    src = _src_line(c, chg, x.get('src_seq')) if x.get('src_seq') not in (None, '') else None
    f = x['field']
    if src is None and f not in HEAD_FIELDS[chg['doc_kind']]:
        if x.get('src_seq') not in (None, ''):
            raise HTTPException(400, _tr('原单没有第 {s} 行', s=x['src_seq']))
        raise HTTPException(400, _tr('“{f}”是明细字段，请填原单行号', f=K.enum_label('pu_change_line', 'field', f)))
    base = src if src is not None else doc
    before = base.get(f)
    after = x['after']
    diff, imp = '', None
    try:
        if f in DATE_FIELDS:
            a, b = K.as_date(before), K.as_date(after)
            diff = _tr('{n:+} 天', n=(b - a).days) if a and b else ''
        elif f in ('qty', 'price', 'tax_rate'):
            a, b = K.num(before), float(after)
            diff = f'{b - a:+g}'
            if src is not None and f in ('qty', 'price'):
                price = K.num(src.get('price'))
                qty = K.num(src.get('qty'))
                imp = K.r2((b - a) * (price if f == 'qty' else qty))
    except (ValueError, TypeError, HTTPException):
        raise HTTPException(400, _tr('变更后的值格式不对：{v}', v=after))
    K.quiet(c, 'pu_change_line', rid, {'src_line': src['id'] if src else None, 'material': (src or {}).get('material'), 'unit': _unit(c, (src or {}).get('material')),
                                       'before': _fmt(before), 'diff': diff, 'amt_impact': imp})


def change_recount(c, rid):
    ls = K.lines(c, 'pu_change_line', 'chg', rid)
    x = db.get(c, 'pu_change', rid)
    vals = {'n_lines': len(ls), 'amt_impact': K.r2(sum(K.num(l_.get('amt_impact')) for l_ in ls)) if ls else None}
    if len(ls) == 1 and not x.get('before'):
        vals['before'] = ls[0].get('before')
    K.quiet(c, 'pu_change', rid, vals)


def new_change(c, kind, doc, item, lines, reason, user, need_confirm=False):
    """在单据上〔发起变更〕：起草一张变更单（草稿），lines = [{src_seq, field, after}]。"""
    cid = db.insert(c, 'pu_change', {'doc_kind': kind, DOC_FK[kind]: doc['id'], 'item': item, 'after': lines[0]['after'] if len(lines) == 1 else _tr('见变更明细'),
                                     'reason': reason, 'need_reapprove': True, 'need_confirm': need_confirm, 'status': 'draft', 'sup_confirm': 'none'})
    for i, ln in enumerate(lines):
        lid = db.insert(c, 'pu_change_line', {'chg': cid, 'seq': (i + 1) * 10, **ln}, raw=True)
        change_line_fill(c, lid)
    _chg_saved(c, cid, user, 'create')
    return cid


def doc_change_action(kind):
    def fn(c, doc, body, user):
        f = body.get('item') or ''
        after = (body.get('after') or '').strip()
        K.need(after, _tr('请填写变更后的值'))
        K.need((body.get('reason') or '').strip(), _tr('请填写变更原因'))
        le, fk = LINES[kind]
        if body.get('seq') not in (None, ''):
            lines = [{'src_seq': int(K.num(body['seq'])), 'field': f, 'after': after}]
        elif f in HEAD_FIELDS[kind] and kind != 'purchase_order':
            lines = [{'src_seq': None, 'field': f, 'after': after}]
        else:
            lines = [{'src_seq': x['seq'], 'field': f, 'after': after} for x in K.lines(c, le, fk, doc['id']) if x.get('status') != 'cancelled']
            if kind == 'purchase_order' and f == 'due':
                lines.append({'src_seq': None, 'field': 'due', 'after': after})
        cid = new_change(c, kind, doc, K.enum_label('pu_change_line', 'field', f), lines, body['reason'].strip(), user)
        return {'msg': _tr('已起草变更单 {c}：在“变更管理”里提交审批，通过后反写本单', c=K.label(c, 'pu_change', cid)), 'id': cid}
    return fn


def doc_changes_action(kind):
    def fn(c, doc, body, user):
        t = TABLES['pu_change']
        rows = db.rows(c, 'pu_change', t.c.doc_kind == kind, t.c[DOC_FK[kind]] == doc['id'], order=t.c.id)
        if not rows:
            return {'msg': _tr('本单还没有变更记录'), 'text': _tr('本单还没有变更记录')}
        out = []
        for x in rows:
            out.append(_tr('{c} {i}：{b} → {a}（{s}）{t}', c=x['code'], i=x['item'], b=x.get('before') or '', a=x['after'], s=K.enum_label('pu_change', 'status', x['status']),
                           t=x.get('applied_at') or ''))
            for ln in K.lines(c, 'pu_change_line', 'chg', x['id']):
                out.append(f"    #{ln.get('src_seq') or '-'} {K.enum_label('pu_change_line', 'field', ln['field'])}: {ln.get('before') or ''} → {ln['after']} {ln.get('diff') or ''}")
        return {'msg': _tr('变更记录'), 'text': '\n'.join(out)}
    return fn


for _k in DOC_FK:
    action(_k, 'pu_change')(doc_change_action(_k))
    action(_k, 'pu_changes')(doc_changes_action(_k))


@action('pu_change', 'fill')
def _chg_fill(c, x, body, user):
    for ln in K.lines(c, 'pu_change_line', 'chg', x['id']):
        change_line_fill(c, ln['id'])
    change_recount(c, x['id'])
    return {'msg': _tr('已带出变更前的值')}


@action('pu_change', 'submit')
def _chg_submit(c, x, body, user):
    ls = K.lines(c, 'pu_change_line', 'chg', x['id'])
    K.need(ls, _tr('请先填变更明细'))
    for ln in ls:
        change_line_fill(c, ln['id'])
    if not x.get('need_reapprove') and not x.get('need_confirm'):
        writeback(c, x, user)
        return {'msg': _tr('不需要审批：已直接生效并反写原单')}
    db.update(c, 'pu_change', x['id'], {'status': 'approving'}, raw=True)
    return {'msg': _tr('已提交审批')}


@action('pu_change', 'approve')
def _chg_approve(c, x, body, user):
    if x.get('need_confirm') and x.get('sup_confirm') != 'confirmed':
        if x.get('sup_confirm') in (None, 'none'):
            _send_confirm(c, x)
        db.update(c, 'pu_change', x['id'], {'status': 'confirming'}, raw=True)
        return {'msg': _tr('已审批：等待供应商确认后反写')}
    writeback(c, x, user)
    return {'msg': _tr('已审批通过并反写原单 {d}', d=x.get('doc_code') or '')}


@action('pu_change', 'reject')
def _chg_reject(c, x, body, user):
    db.update(c, 'pu_change', x['id'], {'status': 'rejected', 'reason': ((x.get('reason') or '') + ' ' + _tr('[驳回：{v}]', v=body.get('reason') or '')).strip()}, raw=True)
    return {'msg': _tr('已驳回')}


def _send_confirm(c, x):
    db.update(c, 'pu_change', x['id'], {'sup_confirm': 'pending'}, raw=True)
    lines = '\n'.join(f"#{ln.get('src_seq') or '-'} {K.enum_label('pu_change_line', 'field', ln['field'])}: {ln.get('before') or ''} → {ln['after']}"
                      for ln in K.lines(c, 'pu_change_line', 'chg', x['id']))
    if x.get('supplier'):
        K.notify_supplier(c, x['supplier'], 'po', _tr('变更确认 {c}（{d}）', c=x['code'], d=x.get('doc_code') or ''), _tr('变更原因：{r}', r=x.get('reason') or '') + '\n' + lines)


@action('pu_change', 'send_confirm')
def _chg_send(c, x, body, user):
    _send_confirm(c, x)
    return {'msg': _tr('已发供应商确认')}


@action('pu_change', 'confirm')
def _chg_confirm(c, x, body, user):
    res = body.get('result') or 'confirmed'
    db.update(c, 'pu_change', x['id'], {'sup_confirm': res}, raw=True)
    if res == 'refused':
        db.update(c, 'pu_change', x['id'], {'status': 'rejected', 'reason': ((x.get('reason') or '') + ' ' + _tr('[供应商拒绝：{v}]', v=body.get('note') or '')).strip()}, raw=True)
        return {'msg': _tr('供应商拒绝：变更单已驳回')}
    if x['status'] == 'confirming':
        writeback(c, db.get(c, 'pu_change', x['id']), user)
        return {'msg': _tr('供应商已确认：已反写原单')}
    return {'msg': _tr('已登记供应商确认')}


def writeback(c, x, user):
    """审批通过（和供应商确认）后反写原单：订单行数量不能少于已收、合同行数量不能少于已下单；改完重算。"""
    kind = x['doc_kind']
    doc = _doc_of(c, x)
    K.need(doc, _tr('原单不存在'))
    le, fk = LINES[kind]
    for ln in K.lines(c, 'pu_change_line', 'chg', x['id']):
        f, after = ln['field'], ln['after']
        val = K.as_date(after) if f in DATE_FIELDS else (after if f == 'remark' else float(after))
        if ln.get('src_line'):
            src = db.get(c, le, ln['src_line'])
            if f == 'qty' and kind == 'purchase_order' and val < K.num(src.get('qty_received')) - 1e-9:
                raise HTTPException(409, _tr('第 {s} 行已收 {r:g}，数量不能改成 {v:g}', s=src['seq'], r=src['qty_received'], v=val))
            if f == 'qty' and kind == 'pu_contract' and val < K.num(src.get('qty_ordered')) - 1e-9:
                raise HTTPException(409, _tr('第 {s} 行已下单 {r:g}，数量不能改成 {v:g}', s=src['seq'], r=src['qty_ordered'], v=val))
            db.update(c, le, src['id'], {f: val}, raw=True)
        else:
            db.update(c, kind, doc['id'], {f: val}, raw=True)
    if kind == 'purchase_order':
        from ..erp import core, purchase
        core.recalc(c, 'purchase_order', doc['id'])
        purchase.po_refresh(c, doc['id'])
    elif kind == 'pu_contract':
        for ln in K.lines(c, 'pu_contract_line', 'contract', doc['id']):
            _cl_saved(c, ln['id'], user, 'update')
        contract_recount(c, doc['id'])
    else:
        for ln in K.lines(c, 'pu_price_line', 'pl', doc['id']):
            _pll_saved(c, ln['id'], user, 'update')
        pl_recount(c, doc['id'])
    db.update(c, 'pu_change', x['id'], {'status': 'effective', 'applied_at': db.clock.now()}, raw=True)
    K.notify(c, _tr('变更已生效 {c}：{d}', c=x['code'], d=x.get('doc_code') or ''), x.get('reason') or '', role='buyer', link=f"/e/pu_change?id={x['id']}")
