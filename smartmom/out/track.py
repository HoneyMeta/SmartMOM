"""跟踪与计划：委外进度（工序投入 / 产出 / 在制，预计完工）、逾期催货（预警、催货记录、回复、升级）、齐套分析（本方可用 + 供应商持有 + 在途 → 可开工套数）、
委外需求（MRP 建议里可委外的物料 → 转委外单）、可委外物料资格、委外价目表。"""
import math
from datetime import datetime, time, timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..db import clock
from ..i18n import _tr
from ..schema import TABLES
from . import common as K
from .docs import bom_of, fill_from_bom, on_save

PRIO_N = {'urgent': 0, 'high': 1, 'mid': 2, 'low': 3, None: 2}
OPEN = ('draft', 'sent', 'partial')


def _d(v):
    return v.date() if isinstance(v, datetime) else v


# ───────────────────────── 进度 ─────────────────────────
def ensure_progress(c, o):
    have = K.by_order(c, 'os_progress', o['id'])
    if have:
        return have[0]['id']
    start = o.get('plan_start') or _d(o.get('sent_at')) or K.today()
    pid = db.insert(c, 'os_progress', {'order': o['id'], 'doc_date': K.today(), 'biz_status': 'released', 'priority': o.get('priority') or 'mid', 'supplier': o['supplier'],
                                       'product': o['material'], 'qty': o['qty'], 'plan_start': start, 'plan_finish': _d(o.get('due')) or K.add_days(start, o.get('lead_days') or 3)})
    ops = []
    rt = TABLES['route']
    routes = [r for r in db.rows(c, 'route', rt.c.product == o['material']) if r['status'] in ('active', None)]
    if o.get('mode') != 'oper' and routes:
        steps = sorted(db.rows(c, 'route_step', route=routes[0]['id']), key=lambda s: s['seq'] or 0)
        seg = [s for s in steps if s.get('outsourced')]          # 工艺路线上勾了“委外”的那一段
        if not seg and o.get('process'):                         # 否则：从委外单的工序开始往后
            i = next((k for k, s in enumerate(steps) if s['process'] == o['process']), None)
            seg = steps[i:] if i is not None else []
        for s in seg:
            pr = db.get(c, 'process', s['process']) if s['process'] else None
            if (pr or {}).get('ptype') == 'receiving' or any(w in str((pr or {}).get('ptype') or '') for w in ('stor', 'ware')) or _tr('入库') in ((pr or {}).get('name') or ''):
                continue
            ops.append((s['seq'], s['process'], (pr or {}).get('name'), K.r4((s.get('std_cycle_s') or 0) / 3600)))
    if not ops:
        pr = db.get(c, 'process', o['process']) if o.get('process') else None
        ops.append((10, o.get('process'), (pr or {}).get('name') or _tr('委外加工'), K.r4(((pr or {}).get('std_cycle_s') or 0) / 3600)))
    for seq, proc, name, hrs in ops:
        db.insert(c, 'os_progress_op', {'progress': pid, 'seq': seq, 'process': proc, 'op_name': name, 'std_hours': hrs, 'plan_start': start,
                                        'plan_finish': _d(o.get('due')), 'status': 'wait'}, raw=True)
    progress_calc(c, pid)
    return pid


def progress_calc(c, pid):
    p = db.get(c, 'os_progress', pid)
    o = db.get(c, 'outsource_order', p['order'])
    ops = K.lines(c, 'os_progress_op', 'progress', pid)
    qty = (o or {}).get('qty') or p['qty'] or 0
    for x in ops:
        wip = max(0.0, (x['qty_in'] or 0) - (x['qty_out'] or 0))
        db.update(c, 'os_progress_op', x['id'], {'qty_wip': K.r4(wip), 'qty_left': K.r4(max(0, qty - (x['qty_ok'] or 0))),
                                                 'act_loss': K.r2((x['qty_ng'] or 0) / x['qty_out'] * 100) if x['qty_out'] else None}, raw=True)
    ops = K.lines(c, 'os_progress_op', 'progress', pid)
    done = (ops[-1]['qty_ok'] or 0) if ops else 0
    back = (o or {}).get('qty_back') or 0
    done = max(done, back)
    cur = next((x for x in ops if x['status'] != 'done'), None)
    left = max(0.0, qty - done)
    est = p['plan_finish']
    if left <= 1e-9:
        est = p['est_finish'] or K.today()
    elif p['act_start'] and done > 0:
        days = max(1, (K.today() - p['act_start']).days)
        est = K.today() + timedelta(days=math.ceil(left / (done / days)))
    delay = (est - p['plan_finish']).days if est and p['plan_finish'] else 0
    vals = {'qty': qty, 'qty_done': K.r4(done), 'qty_wip': K.r4(sum(x['qty_wip'] or 0 for x in ops)), 'qty_back': K.r4(back), 'qty_left': K.r4(left),
            'pct': K.r2(done / qty * 100) if qty else 0, 'op_count': len(ops), 'current_op': (cur or {}).get('op_name') or (_tr('已完工') if ops else None),
            'est_finish': est, 'delay_days': max(0, delay), 'kit_status': (o or {}).get('kit_status')}
    if left <= 1e-9 and p['biz_status'] in ('plan', 'confirmed', 'released'):
        vals['biz_status'] = 'done'
    db.update(c, 'os_progress', pid, vals, raw=True)
    if o:
        db.update(c, 'outsource_order', o['id'], {'pct': vals['pct'], 'est_finish': est}, raw=True)


def on_receipt(c, oid):
    for p in K.by_order(c, 'os_progress', oid):
        progress_calc(c, p['id'])
    o = db.get(c, 'outsource_order', oid)
    if o and (o['qty_back'] or 0) + 1e-9 >= (o['qty'] or 0):
        for ch in K.by_order(c, 'os_chase', oid):
            if ch['chase_status'] != 'closed':
                db.update(c, 'os_chase', ch['id'], {'chase_status': 'closed', 'qty_left': 0}, raw=True)


@action('os_progress', 'report')
def _prog_report(c, p, body, user):
    ops = K.lines(c, 'os_progress_op', 'progress', p['id'])
    K.need(ops, _tr('没有工序'))
    seq = K.num(body.get('seq'), None)
    x = next((o for o in ops if seq is not None and (o['seq'] or 0) == seq), None) or next((o for o in ops if o['status'] != 'done'), ops[-1])
    qi, qo, qn = K.num(body.get('qty_in')), K.num(body.get('qty_out')), K.num(body.get('qty_ng'))
    K.need(qi or qo or qn, _tr('请填本次投入 / 产出 / 不良'))
    K.need(qn <= qo + 1e-9, _tr('不良数量不能大于产出数量'))
    nin, nout = (x['qty_in'] or 0) + qi, (x['qty_out'] or 0) + qo
    K.need(nout <= nin + 1e-9 or not qi and not x['qty_in'], _tr('累计产出 {o:g} 不能超过累计投入 {i:g}', o=nout, i=nin))
    if not qi and not x['qty_in']:
        nin = nout
    qty = p['qty'] or 0
    ok = (x['qty_ok'] or 0) + qo - qn
    vals = {'qty_in': K.r4(nin), 'qty_out': K.r4(nout), 'qty_ng': K.r4((x['qty_ng'] or 0) + qn), 'qty_ok': K.r4(ok), 'act_start': x['act_start'] or K.today(),
            'status': 'done' if ok + 1e-9 >= qty else 'running'}
    if vals['status'] == 'done':
        vals['act_finish'] = K.today()
    db.update(c, 'os_progress_op', x['id'], vals, raw=True)
    if not p['act_start']:
        db.update(c, 'os_progress', p['id'], {'act_start': K.today()}, raw=True)
    progress_calc(c, p['id'])
    p = db.get(c, 'os_progress', p['id'])
    return {'msg': _tr('{op}：累计投入 {i:g}、产出 {o:g}、合格 {k:g}；整单完工 {pct:g}%，预计 {e} 完工', op=x['op_name'] or x['seq'], i=nin, o=nout, k=ok, pct=p['pct'] or 0,
                       e=p['est_finish'] or '—')}


@action('os_progress', 'chase')
def _prog_chase(c, p, body, user):
    o = K.order_of(c, p['order'])
    cid = upsert_chase(c, o, force=True)
    return {'msg': _tr('已生成催货预警 {c}', c=db.get(c, 'os_chase', cid)['code']), 'id': cid}


@action('os_progress', 'close')
def _prog_close(c, p, body, user):
    db.update(c, 'os_progress', p['id'], {'biz_status': 'closed'}, raw=True)
    return {'msg': _tr('已结案')}


# ───────────────────────── 逾期催货 ─────────────────────────
def upsert_chase(c, o, force=False):
    """按委外单算预警类型 / 风险，更新或新建（没关闭的）预警。返回 id 或 None（不需要预警）。"""
    left = max(0.0, (o['qty'] or 0) - (o['qty_back'] or 0))
    due = _d(o.get('due'))
    prog = K.by_order(c, 'os_progress', o['id'])
    p = prog[0] if prog else None
    est = (p or {}).get('est_finish') or due
    today = K.today()
    wtype = None
    if left > 1e-9 and due:
        if today > due:
            wtype = 'overdue'
        elif est and est > due:
            wtype = 'predicted'
        elif (due - today).days <= int(K.pf(c, 'os_chase_days')):
            wtype = 'due_soon'
    if not wtype and not force:
        return None
    late = (today - due).days if wtype == 'overdue' else ((est - due).days if est and due and est > due else 0)
    risk = 'critical' if late > 7 or (o.get('priority') == 'urgent' and late > 0) else 'high' if late > 3 else 'mid' if late > 0 or wtype == 'due_soon' else 'low'
    so = None
    if o.get('work_order'):
        wo = db.get(c, 'work_order', o['work_order'])
        so = (wo or {}).get('sales_order') or (wo or {}).get('so_code') or (wo or {}).get('order_ref')
    vals = {'warn_date': today, 'wtype': wtype or 'due_soon', 'risk': risk, 'priority': o.get('priority'), 'progress': (p or {}).get('id'), 'order': o['id'],
            'so_ref': str(so) if so else None, 'supplier': o['supplier'], 'material': o['material'], 'current_op': (p or {}).get('current_op'), 'qty': o['qty'],
            'qty_back': o['qty_back'], 'qty_left': K.r4(left), 'qty_wip': (p or {}).get('qty_wip'), 'pct': (p or {}).get('pct') or o.get('pct'),
            'kit_status': o.get('kit_status'), 'plan_finish': due, 'est_finish': est, 'days_to_due': (due - today).days if due else None, 'late_days': max(0, late)}
    cur = [x for x in K.by_order(c, 'os_chase', o['id']) if x['chase_status'] != 'closed']
    if cur:
        db.update(c, 'os_chase', cur[0]['id'], vals, raw=True)
        return cur[0]['id']
    cid = db.insert(c, 'os_chase', {**vals, 'chase_status': 'none'})
    if risk in ('high', 'critical'):
        K.notify(c, _tr('委外{t}：{c}（{s}）', t=_tr({'overdue': '已逾期', 'predicted': '预计逾期', 'due_soon': '临期'}[vals['wtype']]), c=o['code'], s=o['supplier']),
                 _tr('未交 {n:g}，{d} 天', n=left, d=max(0, late)), role='buyer', link='/e/os_chase', level='warn')
    return cid


def refresh_chase(c):
    n = 0
    ot = TABLES['outsource_order']
    for o in db.rows(c, 'outsource_order', ot.c.status.in_(OPEN)):
        if o['status'] == 'draft' and not (o.get('mode') in ('issue', 'direct') and any(i['status'] == 'posted' for i in K.by_order(c, 'os_issue', o['id']))):
            continue
        if upsert_chase(c, o):
            n += 1
    for ch in db.rows(c, 'os_chase', TABLES['os_chase'].c.chase_status != 'closed'):
        o = db.get(c, 'outsource_order', ch['order']) if ch['order'] else None
        if not o or o['status'] not in OPEN:
            db.update(c, 'os_chase', ch['id'], {'chase_status': 'closed'}, raw=True)
    return n


@action('os_chase', 'chase')
def _chase(c, ch, body, user):
    from . import ai_out
    content = body.get('content') or ai_out.chase_text(c, ch)
    method = body.get('method') or 'msg'
    db.insert(c, 'os_chase_log', {'chase': ch['id'], 'time': clock.now(), 'method': method, 'by': K.who(user), 'content': content, 'status': 'sent'}, raw=True)
    db.update(c, 'os_chase', ch['id'], {'chase_status': 'chasing', 'chase_count': (ch['chase_count'] or 0) + 1, 'last_chase': clock.now()}, raw=True)
    K.notify(c, _tr('催货：{s}', s=ch['supplier']), content, role='buyer', link='/e/os_chase')
    return {'msg': _tr('已催货（第 {n} 次）', n=(ch['chase_count'] or 0) + 1), 'text': content}


@action('os_chase', 'reply')
def _chase_reply(c, ch, body, user):
    K.need(body.get('reply'), _tr('请填供应商回复'))
    pd = K.as_date(body.get('promise_date'))
    logs = K.lines(c, 'os_chase_log', 'chase', ch['id'])
    last = max(logs, key=lambda x: x['id']) if logs else None
    if last and last['status'] == 'sent':
        db.update(c, 'os_chase_log', last['id'], {'reply_by': body.get('reply_by'), 'reply_at': clock.now(), 'reply': body['reply'], 'promise_date': pd, 'status': 'replied'}, raw=True)
    else:
        db.insert(c, 'os_chase_log', {'chase': ch['id'], 'time': clock.now(), 'method': 'phone', 'by': K.who(user), 'reply_by': body.get('reply_by'), 'reply_at': clock.now(),
                                      'reply': body['reply'], 'promise_date': pd, 'status': 'replied'}, raw=True)
    db.update(c, 'os_chase', ch['id'], {'chase_status': 'replied', 'promise_date': pd or ch['promise_date']}, raw=True)
    if pd and ch['order']:
        o = db.get(c, 'outsource_order', ch['order'])
        if o and o.get('due') and pd > _d(o['due']):
            for p in K.by_order(c, 'os_progress', o['id']):
                db.update(c, 'os_progress', p['id'], {'est_finish': pd, 'delay_days': (pd - _d(o['due'])).days}, raw=True)
    return {'msg': _tr('已记录回复') + (_tr('，承诺 {d} 交货', d=pd) if pd else '')}


@action('os_chase', 'escalate')
def _chase_escalate(c, ch, body, user):
    db.update(c, 'os_chase', ch['id'], {'chase_status': 'escalated', 'escalated': True}, raw=True)
    K.notify(c, _tr('委外交期升级：{s}', s=ch['supplier']), _tr('未交 {n:g}，逾期 / 预计晚交 {d} 天，已催 {k} 次', n=ch['qty_left'] or 0, d=ch['late_days'] or 0,
                                                              k=ch['chase_count'] or 0), role='manager', link='/e/os_chase', level='warn')
    return {'msg': _tr('已升级上报给经理')}


@action('os_chase', 'close')
def _chase_close(c, ch, body, user):
    db.update(c, 'os_chase', ch['id'], {'chase_status': 'closed'}, raw=True)
    return {'msg': _tr('已关闭')}


# ───────────────────────── 齐套分析 ─────────────────────────
def _transit(c):
    """在途：未完的采购明细（数量 − 已收），按物料汇总，带最早到货日。"""
    pl, po = TABLES['po_line'], TABLES['purchase_order']
    res = {}
    q = sa.select(pl.c.material, pl.c.qty, pl.c.qty_received, pl.c.due).select_from(pl.join(po, po.c.id == pl.c.purchase_order)).where(
        (pl.c.status == 'open') & (po.c.status.notin_(('draft', 'cancelled', 'closed'))))
    for m, qty, rcv, due in c.execute(q):
        left = (qty or 0) - (rcv or 0)
        if left <= 1e-9:
            continue
        r = res.setdefault(m, {'qty': 0.0, 'eta': None})
        r['qty'] += left
        if due and (r['eta'] is None or due < r['eta']):
            r['eta'] = due
    return res


def _held(c, o, mid):
    """供应商为这张委外单持有的组件 = 发料 + 补料 − 倒冲 − 退料 − 报废（供应商库存流水里记了委外单的部分）。"""
    st, tt = TABLES['os_stock'], TABLES['os_stock_txn']
    q = sa.select(sa.func.coalesce(sa.func.sum(tt.c.qty_in - tt.c.qty_out), 0)).select_from(tt.join(st, st.c.id == tt.c.stock)).where(
        (tt.c.order == o['id']) & (st.c.material == mid) & (st.c.supplier == o['supplier']))
    return float(c.execute(q).scalar() or 0)


def run_kit(c, order_ids=None):
    """齐套分析：按优先级 / 计划开工把本方可用、供应商持有、在途依次分配给各委外单，算每张单的可开工套数和缺料。返回齐套分析 id 列表。"""
    ot = TABLES['outsource_order']
    orders = [db.get(c, 'outsource_order', i) for i in order_ids] if order_ids else db.rows(c, 'outsource_order', ot.c.status.in_(OPEN))
    orders = [o for o in orders if o and bom_of(c, o['id'])]
    orders.sort(key=lambda o: (PRIO_N.get(o.get('priority')), o.get('plan_start') or _d(o.get('due')) or K.today(), o['id']))
    own_pool, sup_pool, tr = {}, {}, _transit(c)
    tr_pool = {m: v['qty'] for m, v in tr.items()}
    ids = []
    for o in orders:
        b = bom_of(c, o['id'])
        remain = max(0.0, (o['qty'] or 0) - (o['qty_back'] or 0))
        old = c.execute(sa.select(TABLES['os_kit'].c.id).where(TABLES['os_kit'].c.order == o['id'])).scalars().all()
        for kid in old:
            for ln in K.lines(c, 'os_kit_line', 'kit', kid):
                db.delete(c, 'os_kit_line', ln['id'])
            db.delete(c, 'os_kit', kid)
        kid = db.insert(c, 'os_kit', {'run_at': clock.now(), 'order': o['id'], 'mode': o.get('mode'), 'priority': o.get('priority'), 'supplier': o['supplier'],
                                      'product': o['material'], 'qty_total': remain, 'plan_start': o.get('plan_start'), 'plan_finish': _d(o.get('due')), 'base_date': K.today()})
        sets_min, short_codes, short_amt, etas, n = None, [], 0.0, [], 0
        tot = {'need': 0.0, 'own': 0.0, 'sup': 0.0, 'tr': 0.0}
        all_tr = True
        for x in K.lines(c, 'os_bom_line', 'bom', b['id']):
            n += 1
            mid = x['material']
            per = (x['unit_qty'] or 0) * (1 + (x['loss_pct'] or 0) / 100)
            if x['supply'] == 'supplier':
                db.insert(c, 'os_kit_line', {'kit': kid, 'seq': n, 'component': mid, 'unit_qty': x['unit_qty'], 'loss_pct': x['loss_pct'], 'per_set': K.r4(per), 'need': 0,
                                             'supply': 'supplier', 'judge': 'ok', 'note': _tr('供应商自备')}, raw=True)
                continue
            if mid not in own_pool:
                own_pool[mid] = K.onhand(c, mid, own=True)
            key = (o['supplier'], mid)
            if key not in sup_pool:
                srow = c.execute(sa.select(TABLES['os_stock'].c.balance).where((TABLES['os_stock'].c.supplier == o['supplier']) & (TABLES['os_stock'].c.material == mid))).scalar()
                sup_pool[key] = float(srow or 0)
            need = remain * per
            sup = min(max(0.0, sup_pool[key]), max(0.0, _held(c, o, mid)), need)     # 供应商持有：只算发给这张单、还没耗用 / 退回的
            own = min(max(0.0, own_pool[mid]), need - sup)
            trq = min(max(0.0, tr_pool.get(mid, 0.0)), need - sup - own)
            sup_pool[key] -= sup
            own_pool[mid] -= own
            tr_pool[mid] = tr_pool.get(mid, 0.0) - trq
            short = max(0.0, need - sup - own)
            sets = math.floor((sup + own) / per + 1e-9) if per > 0 else remain
            sets = min(sets, remain)
            cost = K.std_cost(c, mid)
            judge = 'ok' if short <= 1e-9 else ('partial' if sets > 0 else 'short')
            eta = tr.get(mid, {}).get('eta') if short > 1e-9 and trq + 1e-9 >= short else None
            if short > 1e-9:
                code = (db.get(c, 'material', mid) or {}).get('code') or str(mid)
                short_codes.append(code)
                short_amt += short * cost
                if eta:
                    etas.append(eta)
                else:
                    all_tr = False
            sets_min = sets if sets_min is None else min(sets_min, sets)
            for k_, v in (('need', need), ('own', own), ('sup', sup), ('tr', trq)):
                tot[k_] += v
            db.insert(c, 'os_kit_line', {'kit': kid, 'seq': n, 'component': mid, 'unit': (db.get(c, 'material', mid) or {}).get('unit'), 'unit_qty': x['unit_qty'],
                                         'loss_pct': x['loss_pct'], 'per_set': K.r4(per), 'need': K.r4(need), 'own': K.r4(own), 'sup': K.r4(sup), 'transit': K.r4(trq),
                                         'avail': K.r4(own + sup + trq), 'short': K.r4(short), 'cover_pct': K.r2((own + sup) / need * 100) if need else 100,
                                         'sets': sets, 'std_cost': cost, 'short_amt': K.r2(short * cost), 'eta': eta, 'supply': 'ours', 'judge': judge,
                                         'note': (_tr('在途可补，预计 {d} 到', d=eta) if eta else _tr('缺口没有在途，需要请购')) if short > 1e-9 else None}, raw=True)
        kit_sets = remain if sets_min is None else sets_min
        st = 'ok' if kit_sets + 1e-9 >= remain else ('partial' if kit_sets > 0 else 'short')
        earliest = K.today() if st == 'ok' else (max(etas) if etas and all_tr else None)
        ps = o.get('plan_start') or K.today()
        from . import ai_out
        vals = {'kit_sets': kit_sets, 'kit_rate': K.r2(kit_sets / remain * 100) if remain else 100, 'kit_status': st, 'short_count': len(short_codes),
                'short_list': ', '.join(short_codes)[:190] or None, 'short_amount': K.r2(short_amt), 'need_total': K.r4(tot['need']), 'own_total': K.r4(tot['own']),
                'sup_total': K.r4(tot['sup']), 'transit_total': K.r4(tot['tr']), 'line_count': n, 'earliest': earliest,
                'delay_vs_plan': max(0, (earliest - ps).days) if earliest else None, 'block': st == 'short'}
        db.update(c, 'os_kit', kid, vals, raw=True)
        db.update(c, 'os_kit', kid, {'suggestion': ai_out.kit_rule(c, db.get(c, 'os_kit', kid))}, raw=True)
        db.update(c, 'outsource_order', o['id'], {'kit_status': st, 'kit_sets': kit_sets}, raw=True)
        db.update(c, 'os_bom', b['id'], {'kit_status': st}, raw=True)
        ids.append(kid)
    return ids


@action('os_kit', 'shortage')
def _kit_shortage(c, k, body, user):
    o = K.order_of(c, k['order'])
    n = 0
    for x in K.lines(c, 'os_kit_line', 'kit', k['id']):
        q = (x['short'] or 0) - (x['transit'] or 0)
        if q <= 1e-9:
            continue
        db.insert(c, 'purchase_req', {'material': x['component'], 'qty': K.r4(q), 'need_date': o.get('plan_start') or K.today(), 'requester': K.who(user),
                                      'reason': _tr('委外缺料：{c}（{s}）', c=o['code'], s=o['supplier']), 'source': 'outsource', 'status': 'submitted'})
        n += 1
    return {'msg': _tr('已生成 {n} 张请购单', n=n) if n else _tr('缺口都有在途，不需要请购')}


@action('os_kit', 'release_kit')
def _kit_release(c, k, body, user):
    K.need((k['kit_sets'] or 0) > 0, _tr('可开工套数是 0，不能下达'))
    o = K.order_of(c, k['order'])
    iid = db.insert(c, 'os_issue', {'kind': 'issue', 'order': o['id'], 'issue_date': K.today(), 'supplier': o['supplier'], 'supplier_id': o.get('supplier_id'),
                                    'remark': _tr('按可开工 {n:g} 套下达', n=k['kit_sets'])})
    n = fill_from_bom(c, db.get(c, 'os_issue', iid), kit_sets=k['kit_sets'])
    if o['status'] == 'draft':
        db.update(c, 'outsource_order', o['id'], {'plan_start': o.get('plan_start') or K.today()}, raw=True)
    return {'msg': _tr('已按可开工 {s:g} 套生成发料单 {c}（{n} 行，审核后过账）', s=k['kit_sets'], c=db.get(c, 'os_issue', iid)['code'], n=n), 'id': iid}


@action('os_kit', 'notify_buyer')
def _kit_notify(c, k, body, user):
    K.need(k['short_count'], _tr('没有缺料'))
    o = K.order_of(c, k['order'])
    K.notify(c, _tr('委外缺料催料：{c}', c=o['code']), _tr('缺料 {n} 件：{l}；缺口金额 {a:,.2f}', n=k['short_count'], l=k['short_list'] or '', a=k['short_amount'] or 0),
             role='buyer', link='/e/os_kit', level='warn')
    return {'msg': _tr('已通知采购')}


# ───────────────────────── 委外需求 ─────────────────────────
def demand(c):
    """MRP 建议里可委外的物料（有“允许委外、已认可”的资格）。"""
    qt = TABLES['os_qualify']
    qual = {}
    for q in db.rows(c, 'os_qualify', qt.c.allowed.is_(True), qt.c.status == 'approved'):
        qual.setdefault(q['material'], q)
    if not qual:
        return []
    st = TABLES['mrp_suggestion']
    out = []
    for s in db.rows(c, 'mrp_suggestion', st.c.material.in_(list(qual)), st.c.kind.in_(('make', 'buy')), order=st.c.need_date):
        q = qual[s['material']]
        m = db.get(c, 'material', s['material']) or {}
        sup = db.get(c, 'supplier', q['default_supplier']) if q['default_supplier'] else None
        rel = s['date_adj'] or s['release_date']
        orders = [o for o in db.rows(c, 'outsource_order', demand=s['id'])]
        out.append({'id': s['id'], 'material': s['material'], 'code': m.get('code'), 'name': m.get('name'), 'spec': m.get('spec'), 'unit': m.get('unit'),
                    'gross': s['qty'], 'net': s['qty_adj'] if s['qty_adj'] is not None else s['qty'],
                    'open': 0 if s['status'] == 'released' else (s['qty_adj'] if s['qty_adj'] is not None else s['qty']), 'need_date': db.jsonable(s['need_date']),
                    'release_date': db.jsonable(rel), 'lead_days': q['lead_days'], 'overdue': max(0, (K.today() - rel).days) if rel and s['status'] != 'released' else 0,
                    'supplier': (sup or {}).get('name'), 'supplier_code': (sup or {}).get('code'), 'priority': 'high' if rel and rel <= K.today() else 'mid',
                    'orders': [o['code'] for o in orders], 'status': s['status'], 'kind': s['kind'], 'reason': s['reason']})
    return out


def demand_to_order(c, sid, user=None):
    s = db.get(c, 'mrp_suggestion', sid)
    K.need(s, _tr('计划订单不存在'))
    K.need(s['status'] != 'released', _tr('这条建议已经下达过了'))
    q = next(iter(db.rows(c, 'os_qualify', TABLES['os_qualify'].c.allowed.is_(True), material=s['material'], status='approved')), None)
    K.need(q, _tr('这个物料没有有效的委外资格'))
    sup = db.get(c, 'supplier', q['default_supplier']) if q['default_supplier'] else None
    K.need(sup, _tr('委外资格里没有默认供应商'))
    qty = s['qty_adj'] if s['qty_adj'] is not None else s['qty']
    due = datetime.combine(s['need_date'], time(17, 0)) if s['need_date'] else None
    got = K.price_for(c, sup['id'], s['material'], q['process'], qty or 0)
    mode = 'issue' if bom_has(c, s['material']) else 'buyout'
    oid = db.insert(c, 'outsource_order', {'supplier': sup.get('code') or sup.get('name'), 'supplier_id': sup['id'], 'material': s['material'], 'process': q['process'],
                                           'qty': qty, 'unit_price': got[0] if got else q['default_price'], 'lead_days': q['lead_days'] or 3, 'due': due, 'mode': mode,
                                           'status': 'draft', 'demand': sid, 'plan_start': s['date_adj'] or s['release_date'],
                                           'remark': _tr('由计划订单（MRP 建议 #{i}）转来', i=sid)})
    db.update(c, 'mrp_suggestion', sid, {'status': 'released', 'ref_doc': db.get(c, 'outsource_order', oid)['code'], 'planner': K.who(user)}, raw=True)
    if mode == 'issue':
        from .docs import _make_bom
        _make_bom(c, db.get(c, 'outsource_order', oid), {}, user)
    return oid


def bom_has(c, mid):
    return bool(db.rows(c, 'bom', product=mid, limit=1))


# ───────────────────────── 可委外物料资格 ─────────────────────────
def qualify_calc(c, qid):
    q = db.get(c, 'os_qualify', qid)
    sups = K.lines(c, 'os_qualify_sup', 'qualify', qid)
    days = (q['eff_to'] - K.today()).days if q['eff_to'] else None
    vals = {'alt_count': max(0, len(sups) - 1) if sups else 0, 'days_left': days, 'warn': days is not None and 0 <= days <= 30}
    if q['default_supplier'] and q['default_price'] in (None, ''):
        got = K.price_for(c, q['default_supplier'], q['material'], q['process'], q['min_qty'] or 0)
        if got:
            vals.update(default_price=got[0], price_source=got[2])
    for s in sups:
        rt = TABLES['os_receipt']
        n = sum(1 for r in db.rows(c, 'os_receipt', rt.c.status == 'posted', supplier_id=s['supplier'])
                if any(y['material'] == q['material'] for y in K.lines(c, 'os_receipt_line', 'receipt', r['id'])))
        db.update(c, 'os_qualify_sup', s['id'], {'hist_batches': n}, raw=True)
        if s['is_default'] and not q['default_supplier']:
            vals['default_supplier'] = s['supplier']
    db.update(c, 'os_qualify', qid, vals, raw=True)


@on_save('os_qualify')
def _qualify_saved(c, rid, user, op):
    qualify_calc(c, rid)


@on_save('os_qualify_sup')
def _qualify_sup_saved(c, rid, user, op):
    qualify_calc(c, db.get(c, 'os_qualify_sup', rid)['qualify'])


@action('os_qualify', 'review')
def _q_review(c, q, body, user):
    K.need(q['status'] in ('draft', 'expired'), _tr('当前状态不能发起评审'))
    db.update(c, 'os_qualify', q['id'], {'status': 'reviewing'}, raw=True)
    return {'msg': _tr('已发起认可评审')}


@action('os_qualify', 'approve')
def _q_approve(c, q, body, user):
    K.need(q['status'] == 'reviewing', _tr('先发起评审'))
    K.need(q['fa_pass'] or not q['allowed'], _tr('首件还没通过，不能认可'))
    vals = {'status': 'approved', 'eff_from': q['eff_from'] or K.today()}
    if not q['eff_to']:
        vals['eff_to'] = vals['eff_from'] + timedelta(days=365)
    db.update(c, 'os_qualify', q['id'], vals, raw=True)
    qualify_calc(c, q['id'])
    return {'msg': _tr('已认可，有效到 {d}', d=vals.get('eff_to') or q['eff_to'])}


@action('os_qualify', 'renew')
def _q_renew(c, q, body, user):
    months = int(K.num(body.get('months'), 12) or 12)
    base = max(q['eff_to'] or K.today(), K.today())
    new = base + timedelta(days=round(months * 30.44))
    db.update(c, 'os_qualify', q['id'], {'eff_to': new, 'status': 'approved' if q['status'] in ('approved', 'expired') else q['status']}, raw=True)
    for s in K.lines(c, 'os_qualify_sup', 'qualify', q['id']):
        if s['status'] == 'approved':
            db.update(c, 'os_qualify_sup', s['id'], {'eff_to': new}, raw=True)
    qualify_calc(c, q['id'])
    return {'msg': _tr('已续期到 {d}', d=new)}


@action('os_qualify', 'revoke')
def _q_revoke(c, q, body, user):
    db.update(c, 'os_qualify', q['id'], {'status': 'revoked', 'allowed': False}, raw=True)
    return {'msg': _tr('已撤销委外资格')}


def qualify_job(c):
    n = 0
    for q in db.rows(c, 'os_qualify', status='approved'):
        if q['eff_to'] and q['eff_to'] < K.today():
            db.update(c, 'os_qualify', q['id'], {'status': 'expired'}, raw=True)
            K.notify(c, _tr('委外资格已过期：{c}', c=q['code']), K._mat(c, q['material']), role='buyer', link='/e/os_qualify', level='warn')
            n += 1
        else:
            qualify_calc(c, q['id'])
    return n


# ───────────────────────── 委外价目表 ─────────────────────────
def price_calc(c, pid):
    pr = db.get(c, 'os_price', pid)
    tax = pr['tax_rate'] if pr['tax_rate'] is not None else 13
    tiers = K.lines(c, 'os_price_tier', 'price', pid)
    for t in tiers:
        tt = t['tax_rate'] if t['tax_rate'] is not None else tax
        db.update(c, 'os_price_tier', t['id'], {'price_tax': K.r4((t['unit_price'] or 0) * (1 + tt / 100)),
                                                'vs_base_pct': K.r2(((t['unit_price'] or 0) / pr['base_price'] - 1) * 100) if pr['base_price'] else None}, raw=True)
    rl = TABLES['os_receipt_line']
    refs = c.execute(sa.select(sa.func.count()).select_from(rl).where(rl.c.price_src == pr['code'])).scalar() or 0
    db.update(c, 'os_price', pid, {'price_tax': K.r4((pr['base_price'] or 0) * (1 + tax / 100)), 'tier_count': len(tiers), 'ref_count': refs,
                                   'days_left': (pr['eff_to'] - K.today()).days if pr['eff_to'] else None, 'doc_date': pr['doc_date'] or K.today()}, raw=True)


@on_save('os_price')
def _price_saved(c, rid, user, op):
    price_calc(c, rid)


@on_save('os_price_tier')
def _tier_saved(c, rid, user, op):
    price_calc(c, db.get(c, 'os_price_tier', rid)['price'])


def _same_key(c, pr):
    pt = TABLES['os_price']
    return [r for r in db.rows(c, 'os_price', pt.c.id != pr['id'], pt.c.supplier == pr['supplier'], pt.c.material == pr['material'], pt.c.status == 'active')
            if (r['process'] or None) == (pr['process'] or None)]


@action('os_price', 'activate')
def _price_activate(c, pr, body, user):
    K.need(pr['status'] == 'draft', _tr('只有草稿能生效'))
    frm = pr['eff_from'] or K.today()
    vals = {'status': 'active', 'eff_from': frm}
    for old in _same_key(c, pr):
        db.update(c, 'os_price', old['id'], {'status': 'expired', 'eff_to': frm - timedelta(days=1)}, raw=True)
        if not pr['prev_price']:
            vals.update(prev_price=old['base_price'], adj_amt=K.r4((pr['base_price'] or 0) - (old['base_price'] or 0)),
                        adj_pct=K.r2(((pr['base_price'] or 0) / old['base_price'] - 1) * 100) if old['base_price'] else None)
    db.update(c, 'os_price', pr['id'], vals, raw=True)
    price_calc(c, pr['id'])
    return {'msg': _tr('已生效') + (_tr('（上一版 {p:g} → {n:g}，{a:+.2f}%）', p=vals['prev_price'], n=pr['base_price'] or 0, a=vals.get('adj_pct') or 0) if vals.get('prev_price') else '')}


@action('os_price', 'adjust')
def _price_adjust(c, pr, body, user):
    newp = K.num(body.get('new_price'), None)
    K.need(newp is not None and newp > 0, _tr('请填新的基准单价'))
    K.need(body.get('reason'), _tr('请填调价原因'))
    frm = K.as_date(body.get('eff_from')) or K.today() + timedelta(days=1)
    data = {k: pr[k] for k in ('pricing', 'contract_no', 'priority', 'supplier', 'material', 'process', 'unit', 'tax_rate', 'eff_to')}
    nid = db.insert(c, 'os_price', {**data, 'doc_date': K.today(), 'status': 'draft', 'eff_from': frm, 'base_price': newp, 'prev_price': pr['base_price'],
                                    'adj_amt': K.r4(newp - (pr['base_price'] or 0)), 'adj_pct': K.r2((newp / pr['base_price'] - 1) * 100) if pr['base_price'] else None,
                                    'adj_reason': body['reason'], 'remark': _tr('由 {c} 调价', c=pr['code'])})
    ratio = newp / pr['base_price'] if pr['base_price'] else 1
    for t in K.lines(c, 'os_price_tier', 'price', pr['id']):
        db.insert(c, 'os_price_tier', {'price': nid, 'seq': t['seq'], 'qty_from': t['qty_from'], 'qty_to': t['qty_to'], 'unit_price': K.r4((t['unit_price'] or 0) * ratio),
                                       'tax_rate': t['tax_rate']}, raw=True)
    price_calc(c, nid)
    return {'msg': _tr('已登记调价申请 {c}（草稿，审批后点“生效”）', c=db.get(c, 'os_price', nid)['code']), 'id': nid}


@action('os_price', 'check')
def _price_check(c, pr, body, user):
    """取价核对：这个供应商 × 物料已入库回货行的单价，和当时生效的价目比。"""
    rt = TABLES['os_receipt']
    bad, n = [], 0
    for r in db.rows(c, 'os_receipt', rt.c.status == 'posted', supplier_id=pr['supplier']):
        for y in K.lines(c, 'os_receipt_line', 'receipt', r['id']):
            if y['material'] != pr['material']:
                continue
            n += 1
            got = K.price_for(c, pr['supplier'], y['material'], y['process'], y['qty'] or 0, r['receipt_date'])
            if got and abs((y['price'] or 0) - got[0]) > 0.0001:
                bad.append(_tr('{c} 单价 {a:g}，价目 {p} 应为 {b:g}', c=r['code'], a=y['price'] or 0, p=got[2], b=got[0]))
    txt =(_tr('核对 {n} 行回货：', n=n) + (_tr('全部一致') if not bad else '; '.join(bad[:10]))) if n else _tr('还没有这个物料的回货')
    return {'msg': txt, 'text': txt}


@action('os_price', 'expire')
def _price_expire(c, pr, body, user):
    db.update(c, 'os_price', pr['id'], {'status': 'expired', 'eff_to': K.today()}, raw=True)
    return {'msg': _tr('已失效')}


def price_job(c):
    for pr in db.rows(c, 'os_price', status='active'):
        if pr['eff_to'] and pr['eff_to'] < K.today():
            db.update(c, 'os_price', pr['id'], {'status': 'expired'}, raw=True)
        else:
            price_calc(c, pr['id'])
