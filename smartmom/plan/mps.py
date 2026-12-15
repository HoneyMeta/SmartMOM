"""主生产计划：按周编排（订单 + 冲销后的预测 → 毛需求，需求时界内只认订单；预计可用量低于安全库存时按批量补；计划时界内已确认的冻结）、
可承诺量 ATP、负荷率；确认、下达（按周生成工单 / 委外单 / 请购，冻结期，回滚）、下推 MRP、变更（审批后生效）、计划模拟（多方案对比、采纳定版）。"""
import time as _time
from datetime import datetime, time, timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..db import clock
from ..i18n import _tr
from ..schema import TABLES
from . import common as K

ON_SAVE: dict = {}


def on_save(*ents):
    def deco(fn):
        for e in ents:
            ON_SAVE.setdefault(e, []).append(fn)
        return fn
    return deco


def _st(r, field, *ok, what=None):
    if r[field] not in ok:
        raise HTTPException(400, _tr('当前状态不能{w}', w=what or _tr('这样操作')))


# ───────────────────────── 计算 ─────────────────────────
def _fc_by_week(c, mid, start, end):
    """预测（冲销后）按周：有预测消耗结果的用剩余量，没有的按同一周订单冲减。返回 {周一: 量}。"""
    from . import mrpx
    out = {}
    for d, q in mrpx.fc_remaining(c, mid, start, end):
        wk = K.monday(d)
        out[wk] = out.get(wk, 0.0) + q
    return out


def _receipts_by_week(c, mid, start, end, own_docs):
    """已有的在制 / 在途（不含本主计划生成的单据）：未完工单、未回委外单。返回 {周一: 量}。"""
    out = {}
    wot = TABLES['work_order']
    for w in db.rows(c, 'work_order', wot.c.product == mid, wot.c.status.in_(('draft', 'released', 'in_progress'))):
        if w['code'] in own_docs:
            continue
        d = K.as_date(w['due']) or K.today()
        left = max(0.0, (w['qty'] or 0) - (w['qty_done'] or 0) - (w['qty_scrap'] or 0))
        wk = max(K.monday(d), start)
        if wk <= end and left > 0:
            out[wk] = out.get(wk, 0.0) + left
    ot = TABLES['outsource_order']
    for o in db.rows(c, 'outsource_order', ot.c.material == mid, ot.c.status.in_(('draft', 'sent', 'partial'))):
        if o['code'] in own_docs:
            continue
        d = K.as_date(o['due']) or K.today()
        left = max(0.0, (o['qty'] or 0) - (o['qty_back'] or 0))
        wk = max(K.monday(d), start)
        if wk <= end and left > 0:
            out[wk] = out.get(wk, 0.0) + left
    return out


def calc(c, mid_or_row):
    """重算一张主生产计划。保留已下达 / 冻结 / 人工调整的行的计划量，其余按净需求重排。"""
    m = mid_or_row if isinstance(mid_or_row, dict) else db.get(c, 'mps', mid_or_row)
    from ..erp.mrp import plan_params
    mid = m['material']
    pp = plan_params(c, mid)
    weeks = int(K.pf(c, 'plan_mps_weeks'))
    start = K.monday(m['start'] or K.today())
    end = K.as_date(m['end']) or (start + timedelta(days=7 * weeks - 1))
    weeks = max(1, ((end - start).days // 7) + 1)
    dtf = m['dtf'] if m['dtf'] not in (None, '') else int(K.pf(c, 'plan_dtf_days'))
    ptf = m['ptf'] if m['ptf'] not in (None, '') else int(K.pf(c, 'plan_ptf_days'))
    today = K.today()
    old = {x['week']: x for x in K.lines(c, 'mps_line', 'mps', m['id'])}
    own_docs = {d.strip() for x in old.values() for d in (x['docs'] or '').split(',') if d.strip()}
    so = K.so_open(c, mid)
    fc = _fc_by_week(c, mid, start, end)
    rc = _receipts_by_week(c, mid, start, end, own_docs)
    uh = K.unit_hours(c, mid)
    h_unit = sum(uh.values())
    safety = pp['safety']
    pab = K.onhand(c, mid)
    onhand0 = pab
    confirmed = m['plan_status'] in ('confirmed', 'released', 'frozen')
    rows = []
    for i in range(weeks):
        ws = start + timedelta(days=7 * i)
        we = ws + timedelta(days=6)
        wl = K.week_label(ws)
        so_q = sum(q for d, q, _, _ in so if d <= we and (d >= ws or i == 0))       # 第一周含已逾期的订单
        fc_q = fc.get(ws, 0.0) if ws >= today + timedelta(days=dtf) else 0.0
        gross = so_q + fc_q
        rec = rc.get(ws, 0.0)
        ex = old.get(wl)
        frozen = confirmed and ws < today + timedelta(days=ptf)
        keep = ex and ((ex['released'] or 0) > 0 or ex['manual'] or (ex['frozen'] and frozen))
        avail = pab + rec - gross
        if keep:
            plan = ex['plan_qty'] or 0
        else:
            plan = K.lot(c, mid, safety - avail) if avail < safety - 1e-9 else 0.0
        pab = avail + plan
        rows.append({'week': wl, 'plan_date': ws + timedelta(days=4), 'ws': ws, 'gross': K.r4(gross), 'so_qty': K.r4(so_q), 'fc_qty': K.r4(fc_q), 'receipts': K.r4(rec),
                     'plan_qty': K.r4(plan), 'released': (ex or {}).get('released') or 0, 'pab': K.r4(pab), 'frozen': bool(frozen or (ex or {}).get('frozen') and keep),
                     'manual': bool((ex or {}).get('manual')), 'docs': (ex or {}).get('docs'), 'id': (ex or {}).get('id')})
    # ATP（离散）：每个有计划产出的周（和第一周）= 本周供应 − 到下一个产出周之前的订单
    marks = [i for i, r in enumerate(rows) if i == 0 or r['plan_qty'] > 0 or r['receipts'] > 0]
    for k, i in enumerate(marks):
        nxt = marks[k + 1] if k + 1 < len(marks) else len(rows)
        sup = rows[i]['plan_qty'] + rows[i]['receipts'] + (onhand0 if i == 0 else 0)
        rows[i]['atp'] = K.r4(max(0.0, sup - sum(rows[j]['so_qty'] for j in range(i, nxt))))
    # 负荷：本周计划产出的工时 / 关键工作中心可用工时
    max_load = 0.0
    for r in rows:
        r['hours'] = K.r2(r['plan_qty'] * h_unit)
        lp = None
        for g, h in uh.items():
            cap = K.capacity(c, g, r['ws'], r['ws'] + timedelta(days=6))
            rel = K.released_load(c, r['ws'], r['ws'] + timedelta(days=6)).get(g, (0.0, 0))[0]
            if cap['avail_h'] > 0:
                v = (rel + r['plan_qty'] * h) / cap['avail_h'] * 100
                lp = v if lp is None else max(lp, v)
        r['load_pct'] = K.r2(lp) if lp is not None else None
        max_load = max(max_load, lp or 0)
    keep_ids = set()
    for i, r in enumerate(rows, 1):
        vals = {k: r[k] for k in ('week', 'plan_date', 'gross', 'so_qty', 'fc_qty', 'receipts', 'plan_qty', 'pab', 'hours', 'load_pct', 'frozen', 'manual', 'docs')}
        vals.update(seq=i, atp=r.get('atp'), released=r['released'], open_qty=K.r4(max(0.0, r['plan_qty'] - (r['released'] or 0))))
        if r['id']:
            db.update(c, 'mps_line', r['id'], vals, raw=True)
            keep_ids.add(r['id'])
        else:
            keep_ids.add(db.insert(c, 'mps_line', {'mps': m['id'], **vals}, raw=True))
    for x in old.values():
        if x['id'] not in keep_ids and not (x['released'] or 0):
            db.delete(c, 'mps_line', x['id'])
    ls = K.lines(c, 'mps_line', 'mps', m['id'])
    mt = db.get(c, 'material', mid) or {}
    db.update(c, 'mps', m['id'], {'start': start, 'end': end, 'period': f"{K.week_label(start)} ~ {K.week_label(end)}", 'unit': mt.get('unit'), 'lead_days': pp['lead'],
                                  'gross': K.r4(sum(x['gross'] or 0 for x in ls)), 'fc_qty': K.r4(sum(x['fc_qty'] or 0 for x in ls)),
                                  'so_qty': K.r4(sum(x['so_qty'] or 0 for x in ls)), 'plan_qty': K.r4(sum(x['plan_qty'] or 0 for x in ls)),
                                  'released': K.r4(sum(x['released'] or 0 for x in ls)), 'open_qty': K.r4(sum(x['open_qty'] or 0 for x in ls)),
                                  'atp': K.r4(sum(x['atp'] or 0 for x in ls)), 'load_pct': K.r2(max_load) if uh else None, 'cap_status': K.load_class(max_load) if uh else None,
                                  'dtf': dtf, 'ptf': ptf, 'days_out': (start - today).days, 'onhand': K.r4(onhand0), 'safety': safety, 'calc_at': clock.now()}, raw=True)
    return db.get(c, 'mps', m['id'])


@on_save('mps')
def _mps_saved(c, rid, user, op):
    m = db.get(c, 'mps', rid)
    if op == 'create' and not m['source']:
        from ..erp.mrp import make_or_buy
        db.update(c, 'mps', rid, {'source': make_or_buy(c, m['material'])}, raw=True)
    if op == 'create' or not K.lines(c, 'mps_line', 'mps', rid):
        calc(c, rid)


@on_save('mps_line')
def _line_saved(c, rid, user, op):
    x = db.get(c, 'mps_line', rid)
    m = db.get(c, 'mps', x['mps'])
    if x['frozen'] and m['plan_status'] in ('confirmed', 'released', 'frozen'):
        raise HTTPException(409, _tr('{w} 在计划时界内已冻结，要改请“发起变更”', w=x['week']))
    if (x['plan_qty'] or 0) + 1e-9 < (x['released'] or 0):
        raise HTTPException(409, _tr('计划产出不能小于已下达 {n:g}', n=x['released'] or 0))
    db.update(c, 'mps_line', rid, {'manual': True, 'open_qty': K.r4(max(0.0, (x['plan_qty'] or 0) - (x['released'] or 0)))}, raw=True)
    calc(c, m)


@action('mps', 'calc')
def _calc(c, m, body, user):
    m = calc(c, m)
    return {'msg': _tr('已重算：计划产出 {p:g}，未下达 {o:g}，ATP {a:g}，最高负荷 {l}', p=m['plan_qty'] or 0, o=m['open_qty'] or 0, a=m['atp'] or 0,
                       l=(str(m['load_pct']) + '%') if m['load_pct'] is not None else '—')}


@action('mps', 'confirm')
def _confirm(c, m, body, user):
    _st(m, 'plan_status', 'draft', 'simulated', what=_tr('确认'))
    K.need((m['plan_qty'] or 0) > 0, _tr('没有计划产出'))
    db.update(c, 'mps', m['id'], {'plan_status': 'confirmed'}, raw=True)
    calc(c, db.get(c, 'mps', m['id']))
    return {'msg': _tr('已确认；计划时界内的周已冻结')}


@action('mps', 'simulate')
def _simulate(c, m, body, user):
    sid = db.insert(c, 'pl_sim', {'name': _tr('基准方案'), 'group': m['code'], 'mps': m['id'], 'adjust': 'none'})
    run_sim(c, sid)
    db.update(c, 'mps', m['id'], {'plan_status': 'simulated'}, raw=True)
    return {'msg': _tr('已生成基准模拟 {c}（可复制并调整后横向对比）', c=db.get(c, 'pl_sim', sid)['code']), 'id': sid}


@action('mps', 'release')
def _release(c, m, body, user):
    """下达：建一张下达单（默认从第一个未下达的周到计划时界）并立即按周下达。"""
    ls = [x for x in K.lines(c, 'mps_line', 'mps', m['id']) if (x['open_qty'] or 0) > 0]
    K.need(ls, _tr('没有未下达的计划量'))
    ptf_end = K.today() + timedelta(days=m['ptf'] or int(K.pf(c, 'plan_ptf_days')))
    rng = [x for x in ls if x['plan_date'] <= ptf_end] or ls[:1]
    rid = db.insert(c, 'pl_release', {'mps': m['id'], 'week_from': rng[0]['week'], 'week_to': rng[-1]['week'], 'freeze_weeks': int(K.pf(c, 'plan_freeze_weeks'))})
    res = do_release(c, db.get(c, 'pl_release', rid), user)
    return {**res, 'id': rid}


@action('mps', 'to_mrp')
def _to_mrp(c, m, body, user):
    from ..erp import mrp
    horizon = int(K.pf(c, 'plan_horizon_days'))
    opts = {'forecast': K.p(c, 'plan_include_fc') == '1', 'safety': K.p(c, 'plan_include_safety') == '1'}
    sugg, cap = mrp.run(c, user, horizon, **opts)
    rid, ids = mrp.save_run(c, sugg, cap, user, horizon, opts)
    r = db.get(c, 'mrp_run', rid)
    return {'msg': _tr('MRP 已运算（{c}）：{n} 条计划订单 / 建议', c=r['code'], n=len(ids)), 'id': rid}


@action('mps', 'change')
def _change(c, m, body, user):
    wk = (body.get('line') or '').strip()
    ls = K.lines(c, 'mps_line', 'mps', m['id'])
    x = next((y for y in ls if y['week'] == wk), None) if wk else None
    K.need(x, _tr('请填要改的周次（如 {w}）', w=ls[0]['week'] if ls else '2026-W50'))
    nq = K.num(body.get('new_qty'), None)
    K.need(nq is not None and nq >= 0, _tr('请填新数量'))
    cid = db.insert(c, 'mps_change', {'mps': m['id'], 'line': x['id'], 'week': x['week'], 'old_qty': x['plan_qty'], 'new_qty': nq, 'reason': body.get('reason'),
                                      'applicant': K.who(user)})
    return {'msg': _tr('已建变更单 {c}（提交审批后生效）', c=db.get(c, 'mps_change', cid)['code']), 'id': cid}


# ───────────────────────── 主计划变更 ─────────────────────────
@on_save('mps_change')
def _change_saved(c, rid, user, op):
    ch = db.get(c, 'mps_change', rid)
    if op == 'create' and ch['line']:
        x = db.get(c, 'mps_line', ch['line'])
        db.update(c, 'mps_change', rid, {'week': x['week'], 'old_qty': x['plan_qty'], 'applicant': ch['applicant'] or K.who(user)}, raw=True)


@action('mps_change', 'analyze')
def _ch_analyze(c, ch, body, user):
    from . import ai_plan
    txt = ai_plan.change_impact(c, ch)
    db.update(c, 'mps_change', ch['id'], {'impact': txt}, raw=True)
    return {'msg': _tr('已生成影响分析'), 'text': txt}


@action('mps_change', 'submit')
def _ch_submit(c, ch, body, user):
    _st(ch, 'status', 'draft', what=_tr('提交'))
    K.need(ch['line'], _tr('请选主计划行'))
    if not ch['impact']:
        from . import ai_plan
        db.update(c, 'mps_change', ch['id'], {'impact': ai_plan.change_impact(c, ch)}, raw=True)
    db.update(c, 'mps_change', ch['id'], {'status': 'submitted'}, raw=True)
    return {'msg': _tr('已提交审批')}


@action('mps_change', 'approve')
def _ch_approve(c, ch, body, user):
    _st(ch, 'status', 'submitted', what=_tr('批准'))
    db.update(c, 'mps_change', ch['id'], {'status': 'approved'}, raw=True)
    return {'msg': _tr('已批准，点“生效”改到主计划上')}


@action('mps_change', 'reject')
def _ch_reject(c, ch, body, user):
    _st(ch, 'status', 'submitted', what=_tr('驳回'))
    db.update(c, 'mps_change', ch['id'], {'status': 'rejected'}, raw=True)
    return {'msg': _tr('已驳回')}


@action('mps_change', 'apply')
def _ch_apply(c, ch, body, user):
    _st(ch, 'status', 'approved', what=_tr('生效'))
    x = db.get(c, 'mps_line', ch['line'])
    K.need(ch['new_qty'] + 1e-9 >= (x['released'] or 0), _tr('新数量不能小于已下达 {n:g}', n=x['released'] or 0))
    db.update(c, 'mps_line', x['id'], {'plan_qty': ch['new_qty'], 'manual': True, 'open_qty': K.r4(max(0.0, ch['new_qty'] - (x['released'] or 0)))}, raw=True)
    calc(c, db.get(c, 'mps', ch['mps']))
    db.update(c, 'mps_change', ch['id'], {'status': 'applied', 'applied_at': clock.now()}, raw=True)
    return {'msg': _tr('已生效：{w} 计划产出 {a:g} → {b:g}', w=x['week'], a=ch['old_qty'] or 0, b=ch['new_qty'])}


# ───────────────────────── 下达与冻结 ─────────────────────────
def _week_range(rel):
    a, b = K.week_of(rel['week_from']), K.week_of(rel['week_to'] or rel['week_from'])
    return a, b + timedelta(days=6)


def _mk_doc(c, m, x, qty, user):
    """按来源方式生成单据：自制 → 工单（草稿）；委外 → 委外单（草稿）；采购 → 请购。返回 (类型, 单号)。"""
    from ..erp.mrp import plan_params
    pp = plan_params(c, m['material'])
    due = datetime.combine(x['plan_date'], time(17, 0))
    rem = _tr('主计划 {c} {w}', c=m['code'], w=x['week'])
    if m['source'] == 'outsource':
        q = db.rows(c, 'os_qualify', material=m['material'], status='approved') if 'os_qualify' in TABLES else []
        sup = db.get(c, 'supplier', q[0]['default_supplier']) if q and q[0]['default_supplier'] else None
        oid = db.insert(c, 'outsource_order', {'supplier': (sup or {}).get('name') or _tr('待定供应商'), 'supplier_id': (sup or {}).get('id'), 'material': m['material'],
                                               'qty': qty, 'due': due, 'lead_days': pp['lead'], 'status': 'draft', 'remark': rem,
                                               **({'mode': 'issue' if db.rows(c, 'bom', product=m['material'], limit=1) else 'buyout'} if 'mode' in TABLES['outsource_order'].c else {})})
        return 'os', db.get(c, 'outsource_order', oid)['code']
    if m['source'] in ('buy', 'transfer'):
        rid = db.insert(c, 'purchase_req', {'material': m['material'], 'qty': qty, 'need_date': x['plan_date'], 'supplier': pp['supplier'], 'requester': K.who(user),
                                            'reason': rem, 'source': 'mrp', 'status': 'approved'})
        return 'req', db.get(c, 'purchase_req', rid)['code']
    route = db.get(c, 'route', product=m['material'], status='active')
    wid = db.insert(c, 'work_order', {'product': m['material'], 'route': (route or {}).get('id'), 'qty': K.ceil_int(qty), 'qty_done': 0, 'qty_scrap': 0,
                                      'start_plan': datetime.combine(max(x['plan_date'] - timedelta(days=pp['lead']), K.today()), time(8, 0)), 'due': due,
                                      'status': 'draft', 'priority': 5, 'remark': rem})
    return 'wo', db.get(c, 'work_order', wid)['code']


def do_release(c, rel, user):
    m = db.get(c, 'mps', rel['mps'])
    K.need(m['plan_status'] in ('confirmed', 'released', 'frozen'), _tr('主计划要先确认'))
    a, b = _week_range(rel)
    n_wo = n_os = 0
    for x in db.rows(c, 'pl_release_week', rel=rel['id']):
        db.delete(c, 'pl_release_week', x['id'])
    seq, tot_plan, tot_rel = 0, 0.0, 0.0
    fw = rel['freeze_weeks'] if rel['freeze_weeks'] not in (None, '') else int(K.pf(c, 'plan_freeze_weeks'))
    for x in K.lines(c, 'mps_line', 'mps', m['id']):
        ws = K.week_of(x['week'])
        if not (a <= ws <= b):
            continue
        seq += 1
        q = x['open_qty'] or 0
        docs = []
        if q > 1e-9:
            kind, code = _mk_doc(c, m, x, q, user)
            docs.append(code)
            n_wo += kind == 'wo'
            n_os += kind == 'os'
        frozen = ws < a + timedelta(days=7 * fw)
        alld = ','.join(d for d in [(x['docs'] or '').strip(','), *docs] if d)
        db.update(c, 'mps_line', x['id'], {'released': K.r4((x['released'] or 0) + q), 'open_qty': 0, 'docs': alld[:190], 'frozen': frozen or x['frozen']}, raw=True)
        tot_plan += x['plan_qty'] or 0
        tot_rel += (x['released'] or 0) + q
        db.insert(c, 'pl_release_week', {'rel': rel['id'], 'seq': seq, 'week': x['week'], 'start': ws, 'end': ws + timedelta(days=6), 'mps_qty': x['plan_qty'],
                                         'released': K.r4((x['released'] or 0) + q), 'open_qty': 0, 'n_docs': len(docs), 'docs': ','.join(docs)[:190], 'frozen': frozen,
                                         'note': _tr('本次下达 {q:g}', q=q) if q else _tr('之前已下达')}, raw=True)
    K.need(seq, _tr('范围内没有主计划行'))
    db.update(c, 'pl_release', rel['id'], {'date_from': a, 'date_to': b, 'weeks': seq, 'lines': seq, 'mps_qty': K.r4(tot_plan), 'released': K.r4(tot_rel),
                                           'open_qty': K.r4(max(0.0, tot_plan - tot_rel)), 'rate': K.r2(tot_rel / tot_plan * 100) if tot_plan else 100, 'n_wo': n_wo,
                                           'n_os': n_os, 'progress': 'released', 'freeze_weeks': fw, 'freeze_from': a,
                                           'freeze_to': a + timedelta(days=7 * fw - 1) if fw else None, 'released_by': K.who(user), 'released_at': clock.now(),
                                           'status': 'released'}, raw=True)
    db.update(c, 'mps', m['id'], {'plan_status': 'released'}, raw=True)
    calc(c, db.get(c, 'mps', m['id']))
    return {'msg': _tr('已下达 {w} 周：生成工单 {a} 张、委外单 {b} 张；冻结 {f} 周', w=seq, a=n_wo, b=n_os, f=fw)}


@on_save('pl_release')
def _rel_saved(c, rid, user, op):
    r = db.get(c, 'pl_release', rid)
    if not r['week_from']:
        m = db.get(c, 'mps', r['mps'])
        ls = [x for x in K.lines(c, 'mps_line', 'mps', m['id']) if (x['open_qty'] or 0) > 0]
        if ls:
            db.update(c, 'pl_release', rid, {'week_from': ls[0]['week'], 'week_to': ls[min(len(ls) - 1, 1)]['week']}, raw=True)


@action('pl_release', 'release')
def _rel_release(c, r, body, user):
    _st(r, 'status', 'draft', what=_tr('下达'))
    return do_release(c, r, user)


@action('pl_release', 'freeze')
def _rel_freeze(c, r, body, user):
    n = int(K.num(body.get('weeks'), r['freeze_weeks'] or 2))
    a, b = _week_range(r)
    for x in K.lines(c, 'mps_line', 'mps', r['mps']):
        ws = K.week_of(x['week'])
        if a <= ws < a + timedelta(days=7 * n):
            db.update(c, 'mps_line', x['id'], {'frozen': True}, raw=True)
    for w in db.rows(c, 'pl_release_week', rel=r['id']):
        db.update(c, 'pl_release_week', w['id'], {'frozen': K.week_of(w['week']) < a + timedelta(days=7 * n)}, raw=True)
    db.update(c, 'pl_release', r['id'], {'freeze_weeks': n, 'freeze_from': a, 'freeze_to': a + timedelta(days=7 * n - 1)}, raw=True)
    return {'msg': _tr('已冻结 {n} 周', n=n)}


@action('pl_release', 'unfreeze')
def _rel_unfreeze(c, r, body, user):
    wk = (body.get('week') or '').strip().upper()
    K.need(wk, _tr('请填周次'))
    hit = 0
    for x in K.lines(c, 'mps_line', 'mps', r['mps']):
        if x['week'] == wk:
            db.update(c, 'mps_line', x['id'], {'frozen': False}, raw=True)
            hit += 1
    for w in db.rows(c, 'pl_release_week', rel=r['id']):
        if w['week'] == wk:
            db.update(c, 'pl_release_week', w['id'], {'frozen': False, 'note': _tr('已解冻')}, raw=True)
    K.need(hit, _tr('主计划里没有 {w}', w=wk))
    return {'msg': _tr('{w} 已解冻', w=wk)}


@action('pl_release', 'rollback')
def _rel_rollback(c, r, body, user):
    """回滚本批次：本次生成的单据还是草稿的删除 / 取消，主计划行退回未下达。"""
    K.need(r['status'] == 'released', _tr('只能回滚已下达的批次'))
    undone = 0
    for w in db.rows(c, 'pl_release_week', rel=r['id']):
        for code in [d for d in (w['docs'] or '').split(',') if d]:
            wo = db.get(c, 'work_order', code=code)
            os_ = db.get(c, 'outsource_order', code=code)
            rq = db.get(c, 'purchase_req', code=code)
            row, ent, qty = (wo, 'work_order', (wo or {}).get('qty')) if wo else (os_, 'outsource_order', (os_ or {}).get('qty')) if os_ else (rq, 'purchase_req', (rq or {}).get('qty'))
            if not row:
                continue
            if ent == 'work_order':
                K.need(row['status'] == 'draft', _tr('工单 {c} 已下达生产，不能回滚', c=code))
                c.execute(TABLES['wo_op'].delete().where(TABLES['wo_op'].c.work_order == row['id']))
                db.delete(c, 'work_order', row['id'])
            elif ent == 'outsource_order':
                K.need(row['status'] == 'draft', _tr('委外单 {c} 已发出，不能回滚', c=code))
                db.update(c, 'outsource_order', row['id'], {'status': 'cancelled'}, raw=True)
            else:
                K.need(row['status'] in ('draft', 'submitted', 'approved') and not row.get('purchase_order'), _tr('请购 {c} 已转采购，不能回滚', c=code))
                db.update(c, 'purchase_req', row['id'], {'status': 'cancelled'}, raw=True)
            for x in K.lines(c, 'mps_line', 'mps', r['mps']):
                if code in (x['docs'] or '').split(','):
                    docs = ','.join(d for d in (x['docs'] or '').split(',') if d and d != code)
                    rel_ = max(0.0, (x['released'] or 0) - (qty or 0))
                    db.update(c, 'mps_line', x['id'], {'docs': docs, 'released': K.r4(rel_), 'open_qty': K.r4(max(0.0, (x['plan_qty'] or 0) - rel_)), 'frozen': False}, raw=True)
            undone += 1
    db.update(c, 'pl_release', r['id'], {'status': 'rolled_back', 'rolled_back': True, 'rollback_reason': body.get('reason'), 'progress': 'confirmed'}, raw=True)
    m = db.get(c, 'mps', r['mps'])
    if not any((x['released'] or 0) > 0 for x in K.lines(c, 'mps_line', 'mps', m['id'])):
        db.update(c, 'mps', m['id'], {'plan_status': 'confirmed'}, raw=True)
    calc(c, db.get(c, 'mps', m['id']))
    return {'msg': _tr('已回滚：撤销 {n} 张单据', n=undone)}


# ───────────────────────── 计划模拟 ─────────────────────────
def run_sim(c, sid):
    t0 = _time.time()
    s = db.get(c, 'pl_sim', sid)
    m = db.get(c, 'mps', s['mps'])
    ls = K.lines(c, 'mps_line', 'mps', m['id'])
    uh = K.unit_hours(c, m['material'])
    key = max(uh, key=lambda g: uh[g]) if uh else None
    h = uh.get(key, 0.0) if key else 0.0
    mach = K.group_machines(c).get(key, 1) if key else 1
    price = float((db.get(c, 'material', m['material']) or {}).get('price') or 0)
    plan = [x['plan_qty'] or 0 for x in ls]
    adj = s['adjust'] or 'none'
    shift = int((s['postpone_days'] or 0) // 7) if adj == 'postpone' else 0
    demand = [x['gross'] or 0 for x in ls]
    if adj == 'merge' and (s['merge_weeks'] or 0) > 1:
        k = int(s['merge_weeks'])
        merged = [0.0] * len(plan)
        for i, q in enumerate(plan):
            merged[(i // k) * k] += q
        plan = merged
    os_left = (s['os_qty'] or 0) if adj == 'outsource' else 0
    stock = m['onhand'] or 0
    backlog = 0.0
    tot_d = met = 0.0
    late_orders = postponed = 0
    stock_sum, cost = 0.0, 0.0
    for x in db.rows(c, 'pl_sim_week', sim=sid):
        db.delete(c, 'pl_sim_week', x['id'])
    over_weeks = 0
    for i, x in enumerate(ls):
        ws = K.week_of(x['week'])
        cap = K.capacity(c, key, ws, ws + timedelta(days=6)) if key else {'avail_h': 0}
        rel = K.released_load(c, ws, ws + timedelta(days=6)).get(key, (0.0, 0))[0] if key else 0
        avail = max(0.0, cap['avail_h'] - rel) + ((s['ot_hours'] or 0) * mach if adj == 'overtime' else 0)
        want = plan[i] + backlog
        os_now = min(os_left, want) if os_left else 0
        os_left -= os_now
        inhouse = want - os_now
        can = (avail / h) if h > 0 else inhouse
        made = min(inhouse, can)
        backlog = inhouse - made
        produced = made + os_now
        need_h = inhouse * h
        if adj == 'overtime' and need_h > max(0.0, cap['avail_h'] - rel):
            cost += min(need_h - max(0.0, cap['avail_h'] - rel), (s['ot_hours'] or 0) * mach) * K.pf(c, 'plan_ot_rate')
        if os_now:
            cost += os_now * price * K.pf(c, 'plan_os_premium_pct') / 100
        di = i - shift
        d = demand[i - shift] if 0 <= di < len(demand) and shift else demand[i]
        if shift and i < shift:
            d = 0.0
        if shift:
            postponed += sum(1 for dd, q, _, _ in K.so_open(c, m['material']) if K.monday(dd) == ws)
        stock += produced - d
        tot_d += d
        met_i = d if stock >= -1e-9 else max(0.0, d + stock)
        met += met_i
        if stock < -1e-9:
            late_orders += sum(1 for dd, q, _, _ in K.so_open(c, m['material']) if K.monday(dd) == ws) or 1
        stock_sum += max(0.0, stock)
        load = (need_h + rel) / (avail + rel) * 100 if (avail + rel) > 0 else None
        over_h = max(0.0, need_h - avail)
        over_weeks += over_h > 0
        db.insert(c, 'pl_sim_week', {'sim': sid, 'seq': i + 1, 'week': x['week'], 'start': ws, 'end': ws + timedelta(days=6), 'plan_qty': K.r4(produced), 'demand': K.r4(d),
                                     'avail_h': K.r2(avail + rel), 'need_h': K.r2(need_h + rel), 'load_pct': K.r2(load) if load is not None else None, 'over_h': K.r2(over_h),
                                     'end_stock': K.r4(stock), 'note': (_tr('超负荷 {h:g} 工时', h=K.r2(over_h)) if over_h > 0 else '') + (_tr('；缺货') if stock < -1e-9 else '')}, raw=True)
    weeks = K.lines(c, 'pl_sim_week', 'sim', sid)
    loads = [w['load_pct'] for w in weeks if w['load_pct'] is not None]
    avg_load = sum(loads) / len(loads) if loads else None
    avg_stock = stock_sum / max(1, len(weeks))
    wk_dem = tot_d / max(1, len(weeks))
    vals = {'weeks': len(weeks), 'plan_total': K.r4(sum(w['plan_qty'] or 0 for w in weeks)), 'load_pct': K.r2(avg_load) if avg_load is not None else None,
            'cap_status': K.load_class(max(loads) if loads else None), 'ontime_pct': K.r2(met / tot_d * 100) if tot_d else 100, 'late_orders': late_orders, 'postponed': postponed,
            'stock_amt': K.r2(avg_stock * price), 'turn_days': K.r2(avg_stock / (wk_dem / 7)) if wk_dem > 0 else None, 'extra_cost': K.r2(cost),
            'ms': int((_time.time() - t0) * 1000), 'run_at': clock.now()}
    from . import ai_plan
    db.update(c, 'pl_sim', sid, vals, raw=True)
    db.update(c, 'pl_sim', sid, {'summary': ai_plan.sim_rule(c, db.get(c, 'pl_sim', sid), over_weeks)}, raw=True)
    return db.get(c, 'pl_sim', sid)


@on_save('pl_sim')
def _sim_saved(c, rid, user, op):
    s = db.get(c, 'pl_sim', rid)
    if not s['group']:
        db.update(c, 'pl_sim', rid, {'group': (db.get(c, 'mps', s['mps']) or {}).get('code')}, raw=True)
    run_sim(c, rid)


@action('pl_sim', 'run')
def _sim_run(c, s, body, user):
    s = run_sim(c, s['id'])
    return {'msg': _tr('交付达成 {a:g}%，延期 {b} 单，平均负荷 {l}，额外成本 {e:,.2f}', a=s['ontime_pct'] or 0, b=s['late_orders'] or 0,
                       l=(str(s['load_pct']) + '%') if s['load_pct'] is not None else '—', e=s['extra_cost'] or 0)}


@action('pl_sim', 'copy')
def _sim_copy(c, s, body, user):
    adj = body.get('adjust') or 'overtime'
    data = {k: s[k] for k in ('group', 'mps', 'ot_hours', 'os_qty', 'postpone_days', 'merge_weeks', 'priority')}
    data.update(name=_tr('{n}（{a}）', n=s['name'], a=_tr({'none': '基准不调整', 'overtime': '加班扩产', 'outsource': '转委外', 'postpone': '交期顺延', 'merge': '批量合并'}.get(adj, adj))),
                adjust=adj)
    for k in ('ot_hours', 'os_qty', 'postpone_days'):
        if body.get(k) not in (None, ''):
            data[k] = K.num(body[k])
    nid = db.insert(c, 'pl_sim', data)
    run_sim(c, nid)
    return {'msg': _tr('已复制为 {c} 并运行', c=db.get(c, 'pl_sim', nid)['code']), 'id': nid}


@action('pl_sim', 'adopt')
def _sim_adopt(c, s, body, user):
    st = TABLES['pl_sim']
    for o in db.rows(c, 'pl_sim', st.c.mps == s['mps'], st.c.id != s['id']):
        if o['verdict'] == 'adopted':
            db.update(c, 'pl_sim', o['id'], {'verdict': 'alt'}, raw=True)
    db.update(c, 'pl_sim', s['id'], {'verdict': 'adopted'}, raw=True)
    m = db.get(c, 'mps', s['mps'])
    weeks = {w['week']: w for w in K.lines(c, 'pl_sim_week', 'sim', s['id'])}
    if s['adjust'] in ('merge', 'postpone', 'outsource'):
        for x in K.lines(c, 'mps_line', 'mps', m['id']):
            w = weeks.get(x['week'])
            if w and not x['frozen'] and (x['released'] or 0) <= (w['plan_qty'] or 0):
                db.update(c, 'mps_line', x['id'], {'plan_qty': w['plan_qty'], 'manual': True, 'open_qty': K.r4(max(0.0, (w['plan_qty'] or 0) - (x['released'] or 0)))}, raw=True)
        calc(c, db.get(c, 'mps', m['id']))
    db.update(c, 'mps', m['id'], {'plan_status': 'simulated' if m['plan_status'] == 'draft' else m['plan_status']}, raw=True)
    return {'msg': _tr('已采纳 {c} 并定版到主计划 {m}（确认后可下达）', c=s['code'], m=m['code'])}


@action('pl_sim', 'reject')
def _sim_reject(c, s, body, user):
    db.update(c, 'pl_sim', s['id'], {'verdict': 'rejected'}, raw=True)
    return {'msg': _tr('已否决')}


def compare(c, mps_id):
    """横向对比：同一主计划的各方案。"""
    st = TABLES['pl_sim']
    keys = ('code', 'name', 'adjust', 'plan_total', 'load_pct', 'cap_status', 'ontime_pct', 'late_orders', 'stock_amt', 'turn_days', 'extra_cost', 'verdict')
    return [{k: s[k] for k in keys} | {'id': s['id']} for s in db.rows(c, 'pl_sim', st.c.mps == mps_id, order=st.c.id)]
