"""查询与报表：可用库存（实时刷新）、呆滞料、库存周转率、ABC 分类、在途调拨差异、库龄、安全库存、收发存汇总（期末结账）、效期预警、批次台账、特殊库存。

报表是快照实体（只读，后台每 N 分钟 / 工具“重新计算”刷新），所以通用列表页的页签、筛选、导出、报表中心（数据集 / 订阅推送 / 预警规则）、
右下角助手问数都能直接用。即时库存 / 批次库存 = 库存表 stock 的扩展字段（每次过账刷新，见 stockops.refresh）。
"""
from collections import defaultdict
from datetime import date, datetime, timedelta

import sqlalchemy as sa

from .. import db
from ..i18n import _tr
from ..schema import TABLES
from . import common as K, params as P, stockops as S

DIR = {'in': 1, 'out': -1, 'adjust': 1}


def _clear(c, ent, cond=None):
    t = TABLES[ent]
    c.execute(t.delete().where(cond) if cond is not None else t.delete())


def _ins(c, ent, rows):
    if not rows:
        return
    t = TABLES[ent]
    now = K.now()
    for i in range(0, len(rows), 500):
        c.execute(t.insert(), [{**r, 'created_at': now, 'updated_at': now} for r in rows[i:i + 500]])


def _mats(c):
    return {m['id']: m for m in db.rows(c, 'material')}


def _txns(c, since=None, until=None):
    t = TABLES['stock_txn']
    q = sa.select(t.c.id, t.c.ttype, t.c.material, t.c.qty, t.c.warehouse, t.c.to_warehouse, t.c.lot, t.c.ref_doc, t.c.time, t.c.created_at, t.c.reason,
                  t.c.wm_rd, t.c.wm_amount)
    if since is not None:
        q = q.where(sa.func.coalesce(t.c.time, t.c.created_at) >= since)
    if until is not None:
        q = q.where(sa.func.coalesce(t.c.time, t.c.created_at) < until)
    return [dict(r) for r in c.execute(q.order_by(t.c.id)).mappings()]


def _legs(tx):
    """一笔流水在各仓库的数量变动：[(仓库, 带符号数量)]。"""
    q = float(tx['qty'] or 0)
    if tx['ttype'] == 'transfer':
        return [(tx['warehouse'], -q), (tx['to_warehouse'], q)] if tx['to_warehouse'] and tx['to_warehouse'] != tx['warehouse'] else []
    return [(tx['warehouse'], q * DIR.get(tx['ttype'], 0))]


def _onhand_at(c, when):
    """各（物料, 仓库）在某个时点的结存 = 现在结存 − 之后的流水。"""
    st = TABLES['stock']
    cur = defaultdict(float)
    for m, w, q in c.execute(sa.select(st.c.material, st.c.warehouse, sa.func.sum(st.c.qty)).group_by(st.c.material, st.c.warehouse)).all():
        cur[(m, w)] += float(q or 0)
    for tx in _txns(c, since=when):
        for w, d in _legs(tx):
            cur[(tx['material'], w)] -= d
    return cur


def _skip_wh(c):
    w = db.get(c, 'warehouse', code='WM-TRANSIT')
    return {w['id']} if w else set()


def _period(days=365):
    end = K.today()
    return end - timedelta(days=days), end


def _meta(start, end):
    return {'period': f'{start}~{end}', 'p_from': start, 'p_to': end, 'cutoff': end, 'gen_at': K.now(), 'currency': 'CNY'}


# ───────────────────────── 可用库存 ─────────────────────────
def refresh_avail(c, material):
    """一个物料的可用库存（组织汇总）+ 预留来源明细。"""
    t = TABLES['wm_avail']
    old = db.get(c, 'wm_avail', material=material)
    st = TABLES['stock']
    rows = [dict(r) for r in c.execute(sa.select(st).where(st.c.material == material)).mappings()]
    skip = _skip_wh(c)
    m = K.mat(c, material)
    if not rows and not old and not K.reserved(c, material):
        return
    onhand = 0.0
    dist = defaultdict(float)
    for r in rows:
        if r['warehouse'] in skip:
            continue
        q = float(r['qty'] or 0)
        onhand += q
        dist[r['warehouse']] += q
    # 合格 / 待检 / 不良 / 冻结（含质量冻结批次）/ 已分配 / 软预留 / 可用：和 MRP、排产齐套、备料汇总同一个算法（usable.py）
    from .usable import usable
    u = usable(c, [material]).get(material) or {}
    good, qc, ng, frozen, alloc, soft, transit = (u.get(k, 0.0) for k in ('good', 'qc', 'ng', 'frozen', 'alloc', 'soft', 'transit'))
    avail = u.get('net', 0.0)          # 报表照旧显示超额预留后的负数
    safety = float(m.get('safety_stock') or 0)
    gap = max(0.0, safety - avail)
    supply = 'short' if avail <= 1e-9 and (safety or soft or alloc) else 'tight' if safety and avail < safety else 'ok'
    uc = K.unit_cost(c, material)
    srcs = []
    pt = TABLES['wm_pick']
    for p in db.rows(c, 'wm_pick', pt.c.material == material, pt.c.task_status.in_(('todo', 'doing', 'hold', 'done')), pt.c.shipped.isnot(True)):
        q = float(p['qty_act'] if p['task_status'] == 'done' else float(p['qty_plan'] or 0) - float(p['qty_act'] or 0))
        if q > 1e-9:
            srcs.append({'rtype': 'hard', 'src_type': _tr('拣货任务'), 'src_code': p['src_code'] or p['code'], 'src_line': p['code'], 'qty': K.r4(q), 'priority': 'high',
                         'by': p.get('worker'), 'at': p.get('created_at'), 'releasable': p['task_status'] == 'todo', 'note': _tr('波次 {w}', w=K.code_of(c, 'wm_wave', p.get('wave')))})
    if 'sd_reserve' in TABLES:
        rt = TABLES['sd_reserve']
        for r in db.rows(c, 'sd_reserve', rt.c.material == material, rt.c.status == 'active'):
            q = float(r['qty'] or 0) - float(r.get('qty_used') or 0)
            if q > 1e-9:
                so = db.get(c, 'sales_order', r['sales_order']) if r.get('sales_order') else {}
                srcs.append({'rtype': 'soft', 'src_type': _tr('销售订单'), 'src_code': (so or {}).get('code') or r['code'], 'src_line': r['code'], 'qty': K.r4(q),
                             'need_date': r.get('expires') or (so or {}).get('due'), 'priority': 'mid', 'by': r.get('by'), 'at': r.get('created_at'), 'releasable': True})
    vals = {'material': material, 'inv_org': None, 'wh_dist': ', '.join(f"{K.code_of(c, 'warehouse', w)} {q:g}" for w, q in sorted(dist.items(), key=lambda x: -x[1])[:6])[:190],
            'wh_n': len([w for w, q in dist.items() if abs(q) > 1e-9]), 'mtype': m.get('mtype'), 'abc': m.get('abc'), 'onhand': K.r4(onhand), 'good': K.r4(good),
            'qc': K.r4(qc), 'ng': K.r4(ng), 'alloc': K.r4(alloc), 'soft': K.r4(soft), 'reserved': K.r4(alloc + soft), 'frozen': K.r4(frozen), 'avail': K.r4(avail),
            'transit': K.r4(transit), 'safety': safety or None, 'gap': K.r4(gap), 'supply': supply, 'src_n': len(srcs),
            'hard_pct': K.r2(alloc / (alloc + soft) * 100) if alloc + soft else None, 'earliest': min([s['need_date'] for s in srcs if s.get('need_date')] or [None]) if srcs else None,
            'top_prio': 'high' if any(s['rtype'] == 'hard' for s in srcs) else 'mid' if srcs else None, 'avail_amount': K.r2(max(0, avail) * uc),
            'reserve_amount': K.r2((alloc + soft) * uc), 'avg_cost': K.r4(uc), 'currency': 'CNY', 'cutoff': K.today(), 'calc_at': K.now()}
    if old:
        db.update(c, 'wm_avail', old['id'], vals, raw=True)
        aid = old['id']
        TABLES['wm_avail_src']
        c.execute(TABLES['wm_avail_src'].delete().where(TABLES['wm_avail_src'].c.avail == aid))
    else:
        aid = db.insert(c, 'wm_avail', vals, raw=True)
    _ins(c, 'wm_avail_src', [{**s, 'avail': aid, 'seq': (i + 1) * 10} for i, s in enumerate(srcs)])


def refresh_avail_all(c):
    st = TABLES['stock']
    mats = {r[0] for r in c.execute(sa.select(st.c.material).distinct()).all()}
    if 'sd_reserve' in TABLES:
        rt = TABLES['sd_reserve']
        mats |= {r[0] for r in c.execute(sa.select(rt.c.material).where(rt.c.status == 'active').distinct()).all()}
    for m in mats:
        if m:
            refresh_avail(c, m)
    return len(mats)


# ───────────────────────── 呆滞料 / 周转率 / ABC / 库龄 / 安全库存 ─────────────────────────
def _out_stats(c, since):
    """期间出库：（物料, 仓库）→ [出库数量, 出库金额, 次数, 最后出库]；物料 → 出入库次数。"""
    out = defaultdict(lambda: [0.0, 0.0, 0, None])
    freq = defaultdict(int)
    for tx in _txns(c, since=since):
        freq[tx['material']] += 1
        if tx['ttype'] == 'out' or (tx['ttype'] == 'adjust' and float(tx['qty'] or 0) < 0):
            o = out[(tx['material'], tx['warehouse'])]
            q = abs(float(tx['qty'] or 0))
            o[0] += q
            o[1] += abs(float(tx['wm_amount'])) if tx.get('wm_amount') is not None else 0.0
            o[2] += 1
            t_ = tx['time'] or tx['created_at']
            o[3] = max(o[3], t_) if o[3] and t_ else (o[3] or t_)
    return out, freq


def _last_out_all(c):
    t = TABLES['stock_txn']
    return {(m, w): d for m, w, d in c.execute(sa.select(t.c.material, t.c.warehouse, sa.func.max(sa.func.coalesce(t.c.time, t.c.created_at))).where(
        t.c.ttype.in_(('out', 'transfer'))).group_by(t.c.material, t.c.warehouse)).all()}


def rpt_stale(c):
    start, end = _period(365)
    mats = _mats(c)
    st = TABLES['stock']
    skip = _skip_wh(c)
    out, _ = _out_stats(c, datetime.combine(start, datetime.min.time()))
    last = _last_out_all(c)
    open_ = _onhand_at(c, datetime.combine(start, datetime.min.time()))
    agg = defaultdict(lambda: {'qty': 0.0, 'age': 0, 'exp': None})
    whamt = defaultdict(float)
    for r in c.execute(sa.select(st).where(st.c.qty > 0)).mappings():
        if r['warehouse'] in skip:
            continue
        a = agg[(r['material'], r['warehouse'])]
        a['qty'] += float(r['qty'])
        a['age'] = max(a['age'], int(r.get('wm_age') or 0))
        if r.get('wm_expiry') and (a['exp'] is None or r['wm_expiry'] < a['exp']):
            a['exp'] = r['wm_expiry']
        whamt[r['warehouse']] += float(r['qty']) * K.unit_cost(c, r['material'])
    rows = []
    for (mid, wh), a in agg.items():
        m = mats.get(mid, {})
        line = P.pi(c, 'wm_alert_stale_days', wh=wh, mtype=m.get('mtype'))
        tmin = P.pf(c, 'wm_alert_turn_min', wh=wh, mtype=m.get('mtype'))
        lo = last.get((mid, wh))
        idle = (end - lo.date()).days if lo else a['age']
        oq = out.get((mid, wh), [0.0])[0]
        avg = (max(0.0, open_.get((mid, wh), 0.0)) + a['qty']) / 2
        turn = K.r2(oq / avg) if avg else 0
        hit = 'expired' if a['exp'] and a['exp'] < end else 'idle' if idle >= line else 'low_turnover' if turn < tmin else None
        if not hit:
            continue
        uc = K.unit_cost(c, mid)
        amt = K.r2(a['qty'] * uc)
        sug = 'scrap' if hit == 'expired' or idle >= max(365, line * 2) else 'transfer' if hit == 'idle' and _used_elsewhere(c, mid, wh) else \
            'return' if hit == 'idle' and m.get('mtype') in ('raw', 'aux') else 'discount' if hit == 'idle' else 'watch'
        rows.append({'warehouse': wh, 'material': mid, 'mtype': m.get('mtype'), 'abc': m.get('abc'), 'owner_type': 'own', 'qty': K.r4(a['qty']), 'unit_cost': K.r4(uc),
                     'amount': amt, 'share_pct': K.r2(amt / whamt[wh] * 100) if whamt[wh] else 0, 'wh_amount': K.r2(whamt[wh]), 'last_out': lo.date() if lo else None,
                     'idle_days': idle, 'age_days': a['age'], 'turnover': turn, 'turn_days': K.r2(365 / turn) if turn else None, 'line_days': line, 'turn_min': tmin,
                     'rule_hit': hit, 'expiry': a['exp'], 'suggest': sug, **_meta(start, end)})
    _clear(c, 'wm_rpt_stale')
    _ins(c, 'wm_rpt_stale', rows)
    return len(rows)


def _used_elsewhere(c, mid, wh):
    t = TABLES['stock_txn']
    since = datetime.combine(K.today() - timedelta(days=90), datetime.min.time())
    return bool(c.execute(sa.select(t.c.id).where((t.c.material == mid) & (t.c.warehouse != wh) & (t.c.ttype == 'out')
                                                  & (sa.func.coalesce(t.c.time, t.c.created_at) >= since)).limit(1)).first())


def rpt_turnover(c):
    start, end = _period(365)
    mats = _mats(c)
    skip = _skip_wh(c)
    s0 = datetime.combine(start, datetime.min.time())
    open_ = _onhand_at(c, s0)
    close = _onhand_at(c, datetime.combine(end + timedelta(days=1), datetime.min.time()))
    out, _ = _out_stats(c, s0)
    g = defaultdict(lambda: {'oq': 0.0, 'cq': 0.0, 'outq': 0.0, 'oa': 0.0, 'ca': 0.0, 'outc': 0.0, 'items': set(), 'top': (0, None)})
    for key in set(open_) | set(close) | set(out):
        mid, wh = key
        if wh in skip or not mid:
            continue
        m = mats.get(mid, {})
        uc = K.unit_cost(c, mid)
        x = g[(wh, m.get('mtype'), m.get('abc'))]
        oq, cq, o = max(0.0, open_.get(key, 0)), max(0.0, close.get(key, 0)), out.get(key, [0.0, 0.0])
        x['oq'] += oq
        x['cq'] += cq
        x['outq'] += o[0]
        x['oa'] += oq * uc
        x['ca'] += cq * uc
        x['outc'] += o[1] or o[0] * uc
        if cq > 1e-9 or o[0] > 1e-9:
            x['items'].add(mid)
        if cq * uc > x['top'][0]:
            x['top'] = (cq * uc, mid)
    tot = sum(x['ca'] for x in g.values()) or 1
    rows = []
    for (wh, mtype, abc), x in g.items():
        avg_q, avg_a = (x['oq'] + x['cq']) / 2, (x['oa'] + x['ca']) / 2
        turn = K.r2(x['outc'] / avg_a) if avg_a else (K.r2(x['outq'] / avg_q) if avg_q else 0)
        rows.append({'warehouse': wh, 'mtype': mtype, 'abc': abc, 'owner_type': 'own', 'open_qty': K.r4(x['oq']), 'out_qty': K.r4(x['outq']), 'close_qty': K.r4(x['cq']),
                     'avg_qty': K.r4(avg_q), 'open_amount': K.r2(x['oa']), 'out_cost': K.r2(x['outc']), 'close_amount': K.r2(x['ca']), 'avg_amount': K.r2(avg_a),
                     'turnover': turn, 'turn_days': K.r2(365 / turn) if turn else None, 'cover_days': K.r2(x['cq'] / (x['outq'] / 365)) if x['outq'] else None,
                     'tie_pct': K.r2(x['ca'] / tot * 100), 'days': 365, 'items_n': len(x['items']), 'top_item': K.mat_label(c, x['top'][1]) if x['top'][1] else None,
                     **_meta(start, end)})
    _clear(c, 'wm_rpt_turnover')
    _ins(c, 'wm_rpt_turnover', rows)
    return len(rows)


def rpt_abc(c, a_line=70.0, b_line=90.0):
    start, end = _period(365)
    mats = _mats(c)
    out, freq = _out_stats(c, datetime.combine(start, datetime.min.time()))
    use = defaultdict(lambda: [0.0, 0.0])
    for (mid, wh), o in out.items():
        use[mid][0] += o[1] or o[0] * K.unit_cost(c, mid)
        use[mid][1] += o[0]
    st = TABLES['stock']
    for (mid,) in c.execute(sa.select(st.c.material).distinct()).all():
        use.setdefault(mid, [0.0, 0.0])
    tot_a = sum(v[0] for v in use.values()) or 1
    tot_q = sum(v[1] for v in use.values()) or 1
    tot_f = sum(freq.get(m, 0) for m in use) or 1

    def classify(vals, total):
        out_, cum = {}, 0.0
        for k, v in sorted(vals.items(), key=lambda x: -x[1]):
            cum += v / total * 100
            out_[k] = ('A' if cum <= a_line + 1e-9 or not out_ else 'B' if cum <= b_line + 1e-9 else 'C', cum)
        return out_
    ca = classify({k: v[0] for k, v in use.items()}, tot_a)
    cq = classify({k: v[1] for k, v in use.items()}, tot_q)
    cf = classify({k: freq.get(k, 0) for k in use}, tot_f)
    rows = []
    for mid, (amt, qty) in use.items():
        if not mid or mid not in mats:
            continue
        m = mats[mid]
        cls = ca[mid][0]
        if cls == 'C' and cf[mid][0] == 'A':      # 频次很高的低值物料升一档
            cls = 'B'
        cur = m.get('abc')
        rows.append({'material': mid, 'mtype': m.get('mtype'), 'use_amount': K.r2(amt), 'amount_pct': K.r2(amt / tot_a * 100), 'amount_cum': K.r2(ca[mid][1]),
                     'amount_cls': ca[mid][0], 'use_qty': K.r4(qty), 'qty_pct': K.r2(qty / tot_q * 100), 'qty_cls': cq[mid][0], 'freq': freq.get(mid, 0),
                     'freq_pct': K.r2(freq.get(mid, 0) / tot_f * 100), 'freq_cls': cf[mid][0], 'a_line': a_line, 'b_line': b_line, 'cls': cls, 'cur_cls': cur,
                     'suggest_cls': cls, 'adjust': bool(cur and cur != cls) or not cur, 'count_freq': _tr(P.PERIOD.get(P.p(c, 'wm_cnt_freq_' + cls), '')),
                     'ctrl': {'A': _tr('重点管控：FEFO / 指定批次、每月盘点、安全库存按周复核'), 'B': _tr('常规管控：FIFO、按季盘点'), 'C': _tr('简化管控：定量补货、半年盘点')}[cls],
                     **_meta(start, end)})
    _clear(c, 'wm_rpt_abc')
    _ins(c, 'wm_rpt_abc', rows)
    return len(rows)


def apply_abc(c):
    """把 ABC 分析的建议分类写回物料（库存视图 › ABC 分类）。"""
    n = 0
    for r in db.rows(c, 'wm_rpt_abc', TABLES['wm_rpt_abc'].c.adjust.is_(True)):
        db.update(c, 'material', r['material'], {'abc': r['suggest_cls']})
        n += 1
    rpt_abc(c)
    return n


def rpt_age(c):
    mats = _mats(c)
    st = TABLES['stock']
    skip = _skip_wh(c)
    g = defaultdict(lambda: defaultdict(float))
    lots = defaultdict(set)
    for r in c.execute(sa.select(st).where(st.c.qty > 0)).mappings():
        if r['warehouse'] in skip:
            continue
        m = mats.get(r['material'], {})
        key = (r['warehouse'], m.get('mtype'), m.get('abc'))
        q = float(r['qty'])
        uc = K.unit_cost(c, r['material'])
        age = int(r.get('wm_age') or 0)
        b = '30' if age <= 30 else '60' if age <= 60 else '90' if age <= 90 else '90p'
        x = g[key]
        x['q' + b] += q
        x['a' + b] += q * uc
        x['qty'] += q
        x['amt'] += q * uc
        x['wage'] += q * age
        if r['lot']:
            lots[key].add(r['lot'])
    rows = []
    end = K.today()
    for (wh, mtype, abc), x in g.items():
        rows.append({'warehouse': wh, 'mtype': mtype, 'abc': abc, 'owner_type': 'own', 'q30': K.r4(x['q30']), 'a30': K.r2(x['a30']), 'q60': K.r4(x['q60']), 'a60': K.r2(x['a60']),
                     'q90': K.r4(x['q90']), 'a90': K.r2(x['a90']), 'q90p': K.r4(x['q90p']), 'a90p': K.r2(x['a90p']), 'qty': K.r4(x['qty']), 'amount': K.r2(x['amt']),
                     'avg_age': K.r2(x['wage'] / x['qty']) if x['qty'] else 0, 'over90_pct': K.r2(x['q90p'] / x['qty'] * 100) if x['qty'] else 0,
                     'stale_line': P.pi(c, 'wm_alert_stale_days', wh=wh, mtype=mtype), 'lot_n': len(lots[(wh, mtype, abc)]),
                     'avg_cost': K.r4(x['amt'] / x['qty']) if x['qty'] else 0, 'period': str(end), 'cutoff': end, 'gen_at': K.now(), 'currency': 'CNY'})
    _clear(c, 'wm_rpt_age')
    _ins(c, 'wm_rpt_age', rows)
    return len(rows)


def rpt_safety(c):
    mats = _mats(c)
    st = TABLES['stock']
    skip = _skip_wh(c)
    agg = defaultdict(lambda: defaultdict(float))
    for r in c.execute(sa.select(st)).mappings():
        if r['warehouse'] in skip:
            continue
        a = agg[r['material']]
        a['onhand'] += float(r['qty'] or 0)
        for k in ('good', 'qc', 'ng', 'frozen', 'avail'):
            v = r.get('wm_' + k)
            a[k] += float(v if v is not None else (r['qty'] if k in ('good', 'avail') else 0) or 0)
    out, _ = _out_stats(c, datetime.combine(K.today() - timedelta(days=90), datetime.min.time()))
    daily = defaultdict(float)
    for (mid, wh), o in out.items():
        daily[mid] += o[0] / 90
    rows = []
    end = K.today()
    for mid, m in mats.items():
        safety = float(m.get('safety_stock') or 0)
        if safety <= 0:
            continue
        a = agg.get(mid, {})
        avail = float(a.get('avail', 0.0))
        gap = max(0.0, safety - avail)
        rows.append({'warehouse': None, 'mtype': m.get('mtype'), 'abc': m.get('abc'), 'material': mid, 'safety': safety, 'max_stock': m.get('max_stock'),
                     'onhand': K.r4(a.get('onhand', 0)), 'good': K.r4(a.get('good', 0)), 'qc': K.r4(a.get('qc', 0)), 'ng': K.r4(a.get('ng', 0)),
                     'frozen': K.r4(a.get('frozen', 0)), 'avail': K.r4(avail), 'gap': K.r4(gap), 'cover_days': K.r2(avail / daily[mid]) if daily[mid] else None,
                     'supply': 'short' if avail <= 1e-9 else 'tight' if avail < safety else 'ok', 'period': str(end), 'cutoff': end, 'gen_at': K.now()})
    _clear(c, 'wm_rpt_safety')
    _ins(c, 'wm_rpt_safety', rows)
    return len(rows)


# ───────────────────────── 在途 ─────────────────────────
def refresh_transit(c):
    t = TABLES['wm_transit']
    today = K.today()
    for r in db.rows(c, 'wm_transit', t.c.qty_transit > 0):
        days = (today - r['out_date']).days if r.get('out_date') else 0
        od = max(0, (today - r['eta']).days) if r.get('eta') else 0
        band = 'd7' if days <= 7 else 'd30' if days <= 30 else 'd60' if days <= 60 else 'd60p'
        db.update(c, 'wm_transit', r['id'], {'transit_days': days, 'overdue_days': od, 'age_band': band,
                                             'amount': K.r2(float(r['qty_transit'] or 0) * float(r.get('unit_cost') or K.unit_cost(c, r['material'])))}, raw=True)


def rpt_transit(c):
    refresh_transit(c)
    mats = _mats(c)
    t = TABLES['wm_transit']
    rows = []
    end = K.today()
    for r in db.rows(c, 'wm_transit', (t.c.qty_transit > 0) | (t.c.progress == 'diff')):
        m = mats.get(r['material'], {})
        uc = float(r.get('unit_cost') or K.unit_cost(c, r['material']))
        rows.append({'from_wh': r['from_wh'], 'to_wh': r['to_wh'], 'resp': r.get('resp'), 'carrier': r.get('carrier'), 'material': r['material'], 'mtype': m.get('mtype'),
                     'abc': m.get('abc'), 'qty_out': r['qty_out'], 'qty_in': r['qty_in'], 'qty_open': r['qty_transit'],
                     'in_pct': K.r2(float(r['qty_in'] or 0) / float(r['qty_out']) * 100) if r.get('qty_out') else 0, 'progress': r['progress'], 'unit_cost': K.r4(uc),
                     'amount': K.r2(float(r['qty_transit'] or 0) * uc), 'out_date': r.get('out_date'), 'eta': r.get('eta'), 'std_days': r.get('std_days'),
                     'transit_days': r.get('transit_days'), 'overdue_days': r.get('overdue_days'), 'age_band': r.get('age_band'), 'src_code': r.get('src_code'),
                     'period': str(end), 'cutoff': end, 'gen_at': K.now(), 'currency': 'CNY'})
    _clear(c, 'wm_rpt_transit')
    _ins(c, 'wm_rpt_transit', rows)
    return len(rows)


# ───────────────────────── 收发存汇总（期末结账） ─────────────────────────
def _months(n=6):
    d = K.today().replace(day=1)
    out = []
    for _ in range(n):
        out.append(d)
        d = (d - timedelta(days=1)).replace(day=1)
    return sorted(out)


def _month_end(d):
    return (d.replace(day=28) + timedelta(days=4)).replace(day=1)


def rpt_io(c, months=6, days=7, only=None):
    """收发存：期初 + 本期入 − 本期出 = 期末（按月 / 按日，仓库 × 物料类型）。已结账的月份不重算。"""
    t = TABLES['wm_rpt_io']
    closed = {r[0] for r in c.execute(sa.select(t.c.period).where((t.c.grain == 'month') & (t.c.closed.is_(True)))).all()}
    mats = _mats(c)
    skip = _skip_wh(c)
    periods = [('month', d.strftime('%Y-%m'), d, _month_end(d)) for d in _months(months)]
    today = K.today()
    periods += [('day', (today - timedelta(days=i)).isoformat(), today - timedelta(days=i), today - timedelta(days=i - 1)) for i in range(days - 1, -1, -1)]
    if only:
        periods = [p for p in periods if p[1] == only]
    first = min(p[2] for p in periods)
    s0 = datetime.combine(first, datetime.min.time())
    base = _onhand_at(c, s0)
    txs = _txns(c, since=s0)
    rows = []
    for grain, per, a, b in periods:
        if grain == 'month' and per in closed:
            continue
        da, db_ = datetime.combine(a, datetime.min.time()), datetime.combine(b, datetime.min.time())
        open_ = defaultdict(float, base)
        g = defaultdict(lambda: defaultdict(float))
        docs = defaultdict(lambda: {'in': set(), 'out': set()})
        for tx in txs:
            tm = tx['time'] or tx['created_at']
            if tm is None or tm >= db_:
                continue
            for wh, d in _legs(tx):
                if tm < da:
                    open_[(tx['material'], wh)] += d
                    continue
                if wh in skip:
                    continue
                m = mats.get(tx['material'], {})
                key = (wh, m.get('mtype'))
                uc = abs(float(tx['wm_amount'])) / abs(float(tx['qty'])) if tx.get('wm_amount') and tx['qty'] else K.unit_cost(c, tx['material'])
                if d >= 0:
                    g[key]['in_q'] += d
                    g[key]['in_a'] += d * uc
                    docs[key]['in'].add(tx['ref_doc'])
                else:
                    g[key]['out_q'] += -d
                    g[key]['out_a'] += -d * uc
                    docs[key]['out'].add(tx['ref_doc'])
        og = defaultdict(lambda: [0.0, 0.0])
        for (mid, wh), q in open_.items():
            if wh in skip or not mid:
                continue
            m = mats.get(mid, {})
            og[(wh, m.get('mtype'))][0] += q
            og[(wh, m.get('mtype'))][1] += q * K.unit_cost(c, mid)
        for key in set(og) | set(g):
            wh, mtype = key
            oq, oa = og[key]
            x = g[key]
            cq = oq + x['in_q'] - x['out_q']
            ca = oa + x['in_a'] - x['out_a']
            if abs(oq) < 1e-9 and abs(x['in_q']) < 1e-9 and abs(x['out_q']) < 1e-9:
                continue
            chk = 0.0
            if b > today:
                st = TABLES['stock']
                ids = [k for k, v in mats.items() if v.get('mtype') == mtype]
                act = float(c.execute(sa.select(sa.func.coalesce(sa.func.sum(st.c.qty), 0)).where((st.c.warehouse == wh) & st.c.material.in_(ids or [-1]))).scalar() or 0)
                chk = K.r4(cq - act)
            rows.append({'grain': grain, 'period': per, 'warehouse': wh, 'mtype': mtype, 'owner_type': 'own', 'open_qty': K.r4(oq), 'open_amount': K.r2(oa),
                         'in_qty': K.r4(x['in_q']), 'in_amount': K.r2(x['in_a']), 'in_docs': len(docs[key]['in'] - {None, ''}), 'out_qty': K.r4(x['out_q']),
                         'out_amount': K.r2(x['out_a']), 'out_docs': len(docs[key]['out'] - {None, ''}), 'close_qty': K.r4(cq), 'close_amount': K.r2(ca),
                         'net_qty': K.r4(cq - oq), 'net_amount': K.r2(ca - oa), 'qty_check': chk, 'amount_check': 0.0, 'balanced': abs(chk) < 1e-6,
                         'avg_cost': K.r4(ca / cq) if abs(cq) > 1e-9 else None, 'method': _tr('移动平均'), 'closed': False, 'p_from': a, 'p_to': b - timedelta(days=1),
                         'cutoff': min(today, b - timedelta(days=1)), 'gen_at': K.now(), 'currency': 'CNY'})
    keep = closed if not only else closed | ({only} if only in closed else set())
    cond = ~((t.c.grain == 'month') & t.c.period.in_(keep)) if keep else None
    if only:
        cond = (t.c.period == only) & (t.c.closed.isnot(True))
    _clear(c, 'wm_rpt_io', cond)
    _ins(c, 'wm_rpt_io', rows)
    return len(rows)


def period_close(c, per, user=None):
    """期末结账：重算这个月并标记已月结（之后单据日期在该月的不能再过账，参数“已月结期间禁止过账”）。"""
    t = TABLES['wm_rpt_io']
    if c.execute(sa.select(sa.func.count()).select_from(t).where((t.c.period == per) & (t.c.grain == 'month') & (t.c.closed.is_(True)))).scalar():
        return 0
    rpt_io(c, months=12, days=0, only=per)
    n = c.execute(t.update().where((t.c.period == per) & (t.c.grain == 'month')).values(closed=True, closed_at=K.now())).rowcount
    if not n:
        c.execute(t.insert().values(grain='month', period=per, closed=True, closed_at=K.now(), gen_at=K.now(), created_at=K.now(), updated_at=K.now(),
                                    open_qty=0, in_qty=0, out_qty=0, close_qty=0, balanced=True))
        n = 1
    return n


# ───────────────────────── 效期预警 / 批次台账 ─────────────────────────
def rpt_expiry(c):
    mats = _mats(c)
    st = TABLES['stock']
    skip = _skip_wh(c)
    today = K.today()
    rows = []
    frozen_codes = {}
    ft = TABLES['wm_freeze']
    for f in db.rows(c, 'wm_freeze', ft.c.exec == 'active', ft.c.scope_type == 'lot'):
        frozen_codes[f['lot']] = f['code']
    by_mat = defaultdict(list)
    recs = []
    for r in c.execute(sa.select(st).where(st.c.qty > 0)).mappings():
        if r['warehouse'] in skip or not r['lot']:
            continue
        li = S._lot_info(c, r['material'], r['lot'])
        exp = li.get('expiry')
        if not exp:
            continue
        recs.append((dict(r), li))
        by_mat[r['material']].append(exp)
    for r, li in recs:
        m = mats.get(r['material'], {})
        exp = li['expiry']
        left = (exp - today).days
        shelf = int(m.get('shelf_days') or 0) or ((exp - li['mfg_date']).days if li.get('mfg_date') else 0)
        warn = S.warn_days(c, r['material'], r['warehouse'])
        lvl = 'expired' if left < 0 else 'd7' if left <= 7 else 'd30' if left <= 30 else 'd90' if left <= 90 else 'ok'
        fz_line = P.pi(c, 'wm_exp_freeze_days', wh=r['warehouse'], mtype=m.get('mtype'))
        frz = float(r.get('wm_frozen') or 0) > 1e-9 or bool(db.get(c, 'lot_hold', lot=r['lot'], status='hold'))
        sug = {'expired': _tr('冻结并报废 / 退供应商'), 'd7': _tr('优先发出，发不完冻结'), 'd30': _tr('FEFO 优先分配，排进近期需求'), 'd90': _tr('关注，安排促销 / 调拨'),
               'ok': _tr('正常')}[lvl]
        uc = K.unit_cost(c, r['material'])
        rows.append({'lot': r['lot'], 'material': r['material'], 'mtype': m.get('mtype'), 'abc': m.get('abc'), 'warehouse': r['warehouse'], 'area': r.get('wm_area'),
                     'location': r['location'], 'mfg_date': li.get('mfg_date'), 'shelf_days': shelf or None, 'expiry': exp, 'days_left': left,
                     'left_pct': K.r2(left / shelf * 100) if shelf else None, 'level': lvl, 'basis': _tr('已过期 / 7 / 30 / 90 天'), 'warn_line': warn,
                     'auto_freeze': P.on(c, 'wm_exp_auto_freeze', wh=r['warehouse'], mtype=m.get('mtype')), 'freeze_line': fz_line, 'frozen': frz,
                     'freeze_code': frozen_codes.get(r['lot']), 'freeze_basis': _tr('剩余天数 ≤ 自动冻结线'), 'state': r.get('wm_state'), 'fefo_rank': r.get('wm_fefo'),
                     'earlier_n': sum(1 for e in by_mat[r['material']] if e < exp), 'fefo_basis': _tr('同物料按到期日排序'), 'suggest': sug, 'onhand': r['qty'],
                     'good': r.get('wm_good'), 'qc': r.get('wm_qc'), 'ng': r.get('wm_ng'), 'frozen_qty': r.get('wm_frozen'), 'unit_cost': K.r4(uc),
                     'amount': K.r2(float(r['qty']) * uc), 'currency': 'CNY', 'cutoff': today, 'calc_at': K.now()})
    _clear(c, 'wm_expiry')
    _ins(c, 'wm_expiry', rows)
    return len(rows)


def exp_auto_freeze(c):
    """到期自动冻结：剩余天数 ≤ 自动冻结线的批次开库存冻结单并生效。"""
    from .docs import _freeze_on
    n = 0
    for r in db.rows(c, 'wm_expiry', TABLES['wm_expiry'].c.frozen.isnot(True)):
        if not r.get('auto_freeze') or r['days_left'] > int(r.get('freeze_line') or 0):
            continue
        fid = db.insert(c, 'wm_freeze', {'doc_date': K.today(), 'frz_type': 'expiry', 'warehouse': r['warehouse'], 'scope_type': 'lot', 'material': r['material'],
                                         'lot': r['lot'], 'reason': _tr('到期自动冻结：剩余 {d} 天', d=r['days_left'])})
        _freeze_on(c, db.get(c, 'wm_freeze', fid), {}, None)
        n += 1
    return n


def rpt_lots(c):
    mats = _mats(c)
    st = TABLES['stock']
    lots = {}
    for r in db.rows(c, 'mat_lot'):
        if r.get('material'):
            lots[(r['material'], r['lot'])] = {'ml': r}
    rows_by = defaultdict(list)
    for r in c.execute(sa.select(st).where(st.c.lot.isnot(None))).mappings():
        rows_by[(r['material'], r['lot'])].append(dict(r))
        lots.setdefault((r['material'], r['lot']), {'ml': {}})
    t = TABLES['stock_txn']
    rd = {r['id']: r['code'] for r in db.rows(c, 'wm_rd_type')}
    agg = defaultdict(lambda: defaultdict(float))
    first = {}
    for tx in c.execute(sa.select(t.c.material, t.c.lot, t.c.ttype, t.c.qty, t.c.reason, t.c.ref_doc, t.c.time, t.c.created_at, t.c.wm_rd).where(t.c.lot.isnot(None))
                        .order_by(t.c.id)).mappings():
        k = (tx['material'], tx['lot'])
        if k not in lots:
            lots[k] = {'ml': {}}
        a = agg[k]
        q = float(tx['qty'] or 0)
        tm = tx['time'] or tx['created_at']
        a['n'] += 1
        code = rd.get(tx['wm_rd']) or ''
        if tx['ttype'] == 'in':
            a['in'] += q
            if k not in first:
                first[k] = (tm, code, tx['ref_doc'])
        elif tx['ttype'] == 'out':
            a['out'] += q
            a['last_out'] = max(a.get('last_out') or 0, tm.timestamp() if tm else 0)
            if code == 'prod_issue':
                a['prod'] += q
        elif tx['ttype'] == 'adjust':
            if code in ('count_gain', 'count_loss'):
                a['cnt'] += q
                a['cnt_doc'] = tx['ref_doc']
            a['adj'] += q
        elif tx['ttype'] == 'transfer':
            a['tf'] += q
    out = []
    today = K.today()
    held = {r['lot'] for r in db.rows(c, 'lot_hold', status='hold')}
    for (mid, lot), x in lots.items():
        if mid not in mats or not lot:
            continue
        m = mats[mid]
        ml = x['ml']
        rs = rows_by.get((mid, lot), [])
        bal = sum(float(r['qty'] or 0) for r in rs)
        a = agg.get((mid, lot), {})
        main = max(rs, key=lambda r: float(r['qty'] or 0)) if rs else {}
        fi = first.get((mid, lot))
        code = (fi[1] if fi else '') or ''
        src = {'purchase': 'purchase', 'prod': 'prod', 'assembly_in': 'prod', 'auto': 'prod', 'outsource': 'outsource', 'init': 'init', 'sales_return': 'return',
               'prod_return': 'return'}.get(code, 'other')
        exp = ml.get('expiry')
        tot_in = float(a.get('in', 0))
        out_tot = float(a.get('out', 0))
        good = sum(float(r.get('wm_good') if r.get('wm_good') is not None else r['qty'] or 0) for r in rs)
        uc = K.unit_cost(c, mid)
        down = _down_lots(c, lot)
        out.append({'lot': lot, 'lot_no': ml.get('id'), 'lot_level': S.policy(c, mid).get('lot_level') or ('must' if m.get('lot_ctrl') else 'optional'), 'material': mid,
                    'mtype': m.get('mtype'), 'abc': m.get('abc'), 'src_type': src, 'src_code': fi[2] if fi else None, 'partner': ml.get('supplier'),
                    'supplier_lot': None, 'mfg_date': ml.get('mfg_date'), 'expiry': exp, 'days_left': (exp - today).days if exp else None,
                    'first_in': fi[0].date() if fi and fi[0] else None, 'last_out': datetime.fromtimestamp(a['last_out']).date() if a.get('last_out') else None,
                    'age_days': (today - fi[0].date()).days if fi and fi[0] else None, 'warehouse': main.get('warehouse'), 'area': main.get('wm_area'),
                    'location': main.get('location'), 'state': main.get('wm_state') or 'good', 'can_issue': any(r.get('wm_can_issue') for r in rs),
                    'fefo_rank': main.get('wm_fefo'), 'in_qty': K.r4(tot_in), 'count_adj_qty': K.r4(a.get('cnt', 0)), 'count_doc': a.get('cnt_doc'),
                    'prod_use': K.r4(a.get('prod', 0)), 'transfer_out': K.r4(a.get('tf', 0)), 'out_total': K.r4(out_tot), 'balance': K.r4(bal), 'good': K.r4(good),
                    'qc': K.r4(sum(float(r.get('wm_qc') or 0) for r in rs)), 'ng': K.r4(sum(float(r.get('wm_ng') or 0) for r in rs)),
                    'frozen': K.r4(sum(float(r.get('wm_frozen') or 0) for r in rs)), 'avail': K.r4(sum(float(r.get('wm_avail') if r.get('wm_avail') is not None else r['qty'] or 0) for r in rs)),
                    'use_pct': K.r2(out_tot / tot_in * 100) if tot_in else None, 'balanced': abs(tot_in - out_tot + float(a.get('adj', 0)) - bal) < 1e-6 or not a,
                    'basis': _tr('入库 − 出库 ± 调整 = 结存'), 'unit_cost': K.r4(uc), 'amount': K.r2(bal * uc), 'owner_type': 'own', 'down_n': len(down),
                    'down_lots': ','.join(down)[:190] or None, 'txn_n': int(a.get('n', 0)), 'traced': lot in held or bool(down), 'cutoff': today, 'calc_at': K.now()})
    _clear(c, 'wm_lot_ledger')
    _ins(c, 'wm_lot_ledger', out)
    return len(out)


def _down_lots(c, lot):
    """下游成品批次：领用了这个批次的工单的生产入库批次。"""
    mi = TABLES['material_issue']
    wos = {r[0] for r in c.execute(sa.select(mi.c.work_order).where((mi.c.lot == lot) & mi.c.work_order.isnot(None))).all()}
    if not wos:
        return []
    pi, pl = TABLES['wm_prod_in'], TABLES['wm_prod_in_line']
    lots = {r[0] for r in c.execute(sa.select(pl.c.lot).select_from(pl.join(pi, pi.c.id == pl.c.doc)).where(pi.c.work_order.in_(wos) & pl.c.lot.isnot(None))).all()}
    lots |= {r[0] for r in c.execute(sa.select(TABLES['prod_lot'].c.code).where(TABLES['prod_lot'].c.work_order.in_(wos))).all()}
    return sorted(x for x in lots if x and x != lot)[:20]


# ───────────────────────── 特殊库存 ─────────────────────────
OWN_META = {'consign': ('供应商所有', False, True, '寄售：消耗后结算'), 'customer': ('客户所有', False, False, '客供：只用于该客户订单'),
            'outsource': ('本方所有', True, False, '委外在外：供应商处')}
OWN_DEFAULT = ('本方所有', True, True, '')


def rpt_special(c):
    mats = _mats(c)
    old = {(r['owner_type'], r['owner_code'], r['material']): r for r in db.rows(c, 'wm_special')}
    rows = []
    ot = TABLES['wm_stock_owner']
    g = defaultdict(float)
    names = {}
    for r in db.rows(c, 'wm_stock_owner'):
        g[(r['owner_type'], r['owner'], r['material'])] += float(r['qty'] or 0)
        names[(r['owner_type'], r['owner'])] = r.get('owner_name')
    if 'os_stock' in TABLES:
        for s in db.rows(c, 'os_stock', TABLES['os_stock'].c.balance != 0):
            g[('outsource', s.get('supplier'), s['material'])] += float(s['balance'] or 0)
            names[('outsource', s.get('supplier'))] = s.get('supplier')
    for (typ, owner, mid), q in g.items():
        if abs(q) < 1e-9 or mid not in mats:
            continue
        m = mats[mid]
        own, inbook, atp, note = OWN_META.get(typ, OWN_DEFAULT)
        own, note = _tr(own), _tr(note) if note else ''
        uc = K.unit_cost(c, mid)
        prev = old.get((typ, owner, mid)) or {}
        their = prev.get('their_qty')
        diff = K.r4(q - float(their)) if their is not None else None
        rows.append({'owner_type': typ, 'owner_code': owner, 'owner_name': names.get((typ, owner)) or owner, 'material': mid, 'mtype': m.get('mtype'), 'abc': m.get('abc'),
                     'ownership': own, 'in_book': inbook, 'account': _tr('委托加工物资') if typ == 'outsource' else _tr('受托代管物资（表外）') if not inbook else _tr('原材料'),
                     'method': _tr('移动平均'), 'settle_rule': note, 'in_atp': atp, 'atp_note': note, 'store_mode': _tr('供应商处') if typ == 'outsource' else _tr('本方仓库'),
                     'store_place': owner if typ == 'outsource' else _tr('本方仓库'), 'qty': K.r4(q), 'unit_cost': K.r4(uc), 'amount': K.r2(q * uc),
                     'recon_cycle': _tr('每月'), 'last_recon': prev.get('last_recon'), 'next_recon': prev.get('next_recon') or K.add_days(K.today(), 30), 'their_qty': their,
                     'diff_qty': diff, 'recon_status': 'none' if their is None else ('ok' if abs(diff or 0) < 1e-6 else 'diff'), 'currency': 'CNY', 'cutoff': K.today(),
                     'calc_at': K.now()})
    _clear(c, 'wm_special')
    _ins(c, 'wm_special', rows)
    return len(rows)


SNAPSHOTS = {'wm_rpt_stale': rpt_stale, 'wm_rpt_turnover': rpt_turnover, 'wm_rpt_abc': rpt_abc, 'wm_rpt_transit': rpt_transit, 'wm_rpt_age': rpt_age,
             'wm_rpt_safety': rpt_safety, 'wm_rpt_io': rpt_io, 'wm_expiry': rpt_expiry, 'wm_lot_ledger': rpt_lots, 'wm_special': rpt_special, 'wm_avail': refresh_avail_all}


def refresh_all(c, which=None):
    out = {}
    for k, fn in SNAPSHOTS.items():
        if which and k not in which:
            continue
        out[k] = fn(c)
    db.set_setting(c, 'wm_rpt_at', K.now().isoformat(timespec='seconds'), _tr('仓储报表快照最近刷新'))
    return out
