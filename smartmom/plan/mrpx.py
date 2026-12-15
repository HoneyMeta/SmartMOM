"""MRP 扩展：预测消耗（前向 / 后向 / 双向窗口冲销，结果进 MRP 需求）、主计划和确认锁定的计划订单作为供应、委外在途 / 委外用料、
每次运算落库的供需明细和供需平衡表、例外消息扫描（按例外规则），以及计划订单（MRP 建议）的确认锁定 / 下推 / 取消。"""
from collections import defaultdict
from datetime import datetime, time, timedelta

import sqlalchemy as sa

from .. import db
from ..crud import action
from ..db import clock
from ..i18n import _tr
from ..schema import TABLES
from . import common as K
from .mps import on_save

ELEM_OF = {'so': 'so', 'forecast': 'forecast', 'wo': 'dependent', 'parent': 'dependent', 'safety': 'safety', 'os_use': 'os_use',
           'po': 'po', 'req': 'req', 'iqc': 'po', 'os': 'os', 'mps': 'mps', 'firm': 'planned', 'planned': 'planned'}


# ───────────────────────── 预测消耗 ─────────────────────────
def _rule(c, mid):
    mp = db.get(c, 'mat_plan', material=mid) or {}
    rule = mp.get('fc_rule') or K.p(c, 'plan_fc_rule')
    bwd = mp.get('fc_bwd') if mp.get('fc_bwd') is not None else int(K.pf(c, 'plan_fc_bwd'))
    fwd = mp.get('fc_fwd') if mp.get('fc_fwd') is not None else int(K.pf(c, 'plan_fc_fwd'))
    return rule, int(bwd), int(fwd)


def consume(c):
    """按物料：订单（交货计划）按交期先后冲销窗口内的预测（后向：订单日之前 bwd 天内的预测，近的先冲；前向：之后 fwd 天内；双向：先后向再前向；
    week = 同一周；none = 不冲销）。订单冲不完的记到窗口里最近的那条预测上作为超销。冻结的预测不重算。返回处理的预测条数。"""
    ft = TABLES['forecast']
    start = K.today() - timedelta(days=60)
    fcs = db.rows(c, 'forecast', ft.c.due >= start, order=ft.c.due)
    by_mat = defaultdict(list)
    for f in fcs:
        by_mat[f['material']].append(f)
    old = {r['forecast']: r for r in db.rows(c, 'pl_fc_consume')}
    n = 0
    for mid, fl in by_mat.items():
        rule, bwd, fwd = _rule(c, mid)
        rem = {f['id']: (old[f['id']]['remaining'] if old.get(f['id']) and old[f['id']]['frozen'] else float(f['qty'] or 0)) for f in fl}
        cons = defaultdict(float)
        over = defaultdict(float)
        sod = defaultdict(float)
        last = {}
        frozen = {f['id'] for f in fl if old.get(f['id']) and old[f['id']]['frozen']}
        for d, q, code, _ in K.so_open(c, mid):
            left = q
            if rule == 'none':
                break
            if rule == 'week':
                cand = [f for f in fl if K.monday(f['due']) == K.monday(d)]
            else:
                back = sorted([f for f in fl if d - timedelta(days=bwd) <= f['due'] <= d], key=lambda f: d - f['due'])
                fwdl = sorted([f for f in fl if d < f['due'] <= d + timedelta(days=fwd)], key=lambda f: f['due'] - d)
                cand = back if rule == 'backward' else fwdl if rule == 'forward' else back + fwdl
            for f in cand:
                sod[f['id']] += q if f is cand[0] else 0
                if f['id'] in frozen or left <= 1e-9:
                    continue
                take = min(left, rem[f['id']])
                if take > 0:
                    rem[f['id']] -= take
                    cons[f['id']] += take
                    left -= take
                    last[f['id']] = d
            if left > 1e-9 and cand:
                over[cand[0]['id']] += left
        for f in fl:
            fq = float(f['qty'] or 0)
            o = old.get(f['id'])
            if o and o['frozen']:
                continue
            vals = {'forecast': f['id'], 'period': K.week_label(f['due']), 'material': mid, 'fc_date': f['due'], 'rule': rule if rule in ('backward', 'forward', 'both', 'none') else 'backward',
                    'fwd_days': fwd, 'bwd_days': bwd, 'fc_qty': K.r4(fq), 'so_qty': K.r4(sod[f['id']]), 'consumed': K.r4(cons[f['id']]), 'remaining': K.r4(rem[f['id']]),
                    'rate': K.r2(cons[f['id']] / fq * 100) if fq else 0, 'over': over[f['id']] > 1e-9, 'over_qty': K.r4(over[f['id']]), 'last_date': last.get(f['id']),
                    'calc_at': clock.now(), 'version': f.get('remark') or 'V1'}
            if o:
                db.update(c, 'pl_fc_consume', o['id'], vals, raw=True)
                fid = o['id']
                for s in K.lines(c, 'pl_fc_step', 'fc', fid):
                    db.delete(c, 'pl_fc_step', s['id'])
            else:
                fid = db.insert(c, 'pl_fc_consume', vals)
            win = _tr('同一周') if rule == 'week' else _tr('不冲销') if rule == 'none' else _tr('前 {b} 天 / 后 {f} 天', b=bwd, f=fwd)
            steps = [(_tr('预测量'), fq, False, False, _tr('预测原值')), (_tr('消耗窗口'), None, False, True, win),
                     (_tr('窗口内订单'), sod[f['id']], False, True, _tr('交期落在窗口里、以这条预测为最近一条的订单')),
                     (_tr('已消耗'), cons[f['id']], False, True, _tr('被订单冲掉的部分（订单本身已计入 MRP）')),
                     (_tr('剩余预测'), rem[f['id']], True, False, _tr('计入 MRP 的需求')), (_tr('超销'), over[f['id']], False, False, _tr('订单超出预测的部分'))]
            for i, (item, v, to_mrp, in_win, note) in enumerate(steps, 1):
                db.insert(c, 'pl_fc_step', {'fc': fid, 'seq': i, 'item': item, 'value': K.r4(v) if v is not None else None, 'to_mrp': to_mrp, 'in_window': in_win,
                                            'note': note}, raw=True)
            n += 1
    return n


def fc_remaining(c, mid, start, end):
    """[(日期, 剩余预测量)]：有冲销结果用结果，没有的按同一周订单冲减。"""
    ft = TABLES['forecast']
    res = {r['forecast']: r for r in db.rows(c, 'pl_fc_consume', material=mid)}
    out = []
    so_w = defaultdict(float)
    for d, q, _, _ in K.so_open(c, mid):
        so_w[K.monday(d)] += q
    for f in db.rows(c, 'forecast', ft.c.material == mid, ft.c.due >= start, ft.c.due <= end):
        r = res.get(f['id'])
        if r:
            out.append((f['due'], r['remaining'] or 0))
        else:
            wk = K.monday(f['due'])
            used = min(so_w[wk], f['qty'] or 0)
            so_w[wk] -= used
            out.append((f['due'], max(0.0, (f['qty'] or 0) - used)))
    return out


# ───────────────────────── MRP 钩子 ─────────────────────────
def register():
    """把钩子挂到 MRP 上（可重复调用；install 和演示数据都会调，演示数据可能在 install 之前跑）。"""
    from ..erp import mrp
    if run_hook not in mrp.RUN_HOOKS:
        mrp.RUN_HOOKS.append(run_hook)
    if save_hook not in mrp.SAVE_HOOKS:
        mrp.SAVE_HOOKS.append(save_hook)


def run_hook(c, ctx):
    dem, sup, boms, now, end = ctx['demands'], ctx['supplies'], ctx['boms'], ctx['now'], ctx['end']
    # ① 预测消耗规则（不是 week 时替换 MRP 自带的同周冲减）
    if ctx.get('forecast') and K.p(c, 'plan_fc_rule') != 'week':
        consume(c)
        for mid in list(dem):
            dem[mid] = [d for d in dem[mid] if d['kind'] != 'forecast']
        for r in db.rows(c, 'pl_fc_consume'):
            if (r['remaining'] or 0) > 1e-9 and r['fc_date'] and r['fc_date'] <= end:
                lab = _tr('需求预测 {d}（冲销后剩余）', d=r['fc_date'])
                dem[r['material']].append({'date': max(r['fc_date'], now), 'qty': r['remaining'], 'kind': 'forecast', 'ref': f"FC#{r['forecast']}", 'label': lab,
                                           'top': [{'kind': 'forecast', 'ref': f"FC#{r['forecast']}", 'label': lab, 'date': str(r['fc_date']), 'qty': r['remaining']}]})

    def add_supply(mid, d, q, kind, ref, label, doc=None, explode=True, lead=0):
        sup[mid].append({'date': d, 'qty': q, 'kind': kind, 'ref': ref, 'label': label, 'doc': doc})
        if explode:
            for comp, bq in boms.get(mid, []):
                lab = _tr('{l} 用料', l=label)
                dem[comp].append({'date': max(d - timedelta(days=lead), now), 'qty': bq * q, 'kind': 'parent', 'ref': ref, 'label': lab,
                                  'top': [{'kind': kind, 'ref': ref, 'label': label, 'date': str(d), 'qty': q}]})
    from ..erp.mrp import plan_params
    # ② 主生产计划（已确认 / 已下达）的未下达量 = 主计划产出；有主计划的物料，独立需求（订单 / 预测）由主计划负责，MRP 不再单独计划它，只展开组件
    mt, lt = TABLES['mps'], TABLES['mps_line']
    mps_items = {r[0] for r in c.execute(sa.select(mt.c.material).where(mt.c.plan_status.in_(('confirmed', 'released', 'frozen'))))}
    for mid in mps_items:
        if mid in dem:
            dem[mid] = [d for d in dem[mid] if d['kind'] not in ('so', 'forecast')]
    for row in c.execute(sa.select(lt.c.id, lt.c.plan_date, lt.c.open_qty, lt.c.week, mt.c.code, mt.c.material, mt.c.source).join(mt, mt.c.id == lt.c.mps).where(
            mt.c.plan_status.in_(('confirmed', 'released', 'frozen')) & (lt.c.open_qty > 0))).mappings():
        if row['plan_date'] > end:
            continue
        add_supply(row['material'], max(row['plan_date'], now), row['open_qty'], 'mps', f"{row['code']}/{row['week']}", _tr('主计划 {c} {w}', c=row['code'], w=row['week']),
                   ('mps_line', row['id']), explode=row['source'] in ('make', 'outsource'), lead=plan_params(c, row['material'])['lead'])
    # ③ 确认锁定的计划订单（MRP 重算不覆盖）
    st = TABLES['mrp_suggestion']
    for s in db.rows(c, 'mrp_suggestion', st.c.firm.is_(True), st.c.status.in_(('new', 'adjusted'))):
        q = (s['qty_adj'] if s['qty_adj'] not in (None, 0) else s['qty']) - (s['qty_pushed'] or 0)
        if q <= 1e-9 or s['kind'] not in ('make', 'buy', 'outsource'):
            continue
        d = K.as_date(s['date_adj']) or K.as_date(s['need_date']) or now
        add_supply(s['material'], max(d, now), q, 'firm', f"#{s['id']}", _tr('确认的计划订单 #{i}', i=s['id']), ('mrp_suggestion', s['id']),
                   explode=s['kind'] == 'make', lead=plan_params(c, s['material'])['lead'])
    # ④ 委外在途（未回）和委外用料（用料清单待发）
    if 'outsource_order' in TABLES:
        ot = TABLES['outsource_order']
        for o in db.rows(c, 'outsource_order', ot.c.status.in_(('draft', 'sent', 'partial'))):
            left = max(0.0, (o['qty'] or 0) - (o['qty_back'] or 0))
            if left > 1e-9 and (o.get('mode') or 'oper') != 'oper':
                add_supply(o['material'], max(K.as_date(o['due']) or now, now), left, 'os', o['code'], _tr('委外单 {c} 在途', c=o['code']), ('outsource_order', o['id']),
                           explode=False)
        if 'os_bom_line' in TABLES:
            bt, blt = TABLES['os_bom'], TABLES['os_bom_line']
            for row in c.execute(sa.select(blt.c.material, blt.c.qty_pending, bt.c.code, ot.c.plan_start, ot.c.due).join(bt, bt.c.id == blt.c.bom).join(
                    ot, ot.c.id == bt.c.order).where((blt.c.qty_pending > 0) & (blt.c.supply != 'supplier') & ot.c.status.in_(('draft', 'sent', 'partial')))).mappings():
                d = K.as_date(row['plan_start']) or now
                lab = _tr('委外用料清单 {c} 待发', c=row['code'])
                dem[row['material']].append({'date': max(d, now), 'qty': row['qty_pending'], 'kind': 'os_use', 'ref': row['code'], 'label': lab,
                                             'top': [{'kind': 'os_use', 'ref': row['code'], 'label': lab, 'date': str(d), 'qty': row['qty_pending']}]})


def save_hook(c, rid, sugg, ids, last):
    st = TABLES['mrp_suggestion']
    # 确认锁定的计划订单：新运算把它们标成“忽略”了，恢复并挪到这次运算
    for s in db.rows(c, 'mrp_suggestion', st.c.firm.is_(True), st.c.status == 'ignored', st.c.run != rid):
        db.update(c, 'mrp_suggestion', s['id'], {'status': 'adjusted' if s['qty_adj'] not in (None, 0) else 'new', 'run': rid, 'planner': s['planner']}, raw=True)
    osm = set()
    if 'os_qualify' in TABLES:
        qt = TABLES['os_qualify']
        osm = {q['material'] for q in db.rows(c, 'os_qualify', qt.c.allowed.is_(True), qt.c.status == 'approved')}
    today = K.today()
    for i in ids:
        s = db.get(c, 'mrp_suggestion', i)
        ot = {'make': 'make', 'buy': 'buy'}.get(s['kind'])
        if s['material'] in osm and s['kind'] in ('make', 'buy'):
            ot = 'outsource'
        rel = K.as_date(s['release_date'])
        pri = 'urgent' if rel and rel < today - timedelta(days=3) else 'high' if rel and rel < today else 'mid'
        db.update(c, 'mrp_suggestion', i, {'order_type': ot, 'suggest_order': rel, 'priority': pri, 'origin': 'mrp'}, raw=True)
    save_elements(c, rid, last)
    scan(c, rid)


def save_elements(c, rid, last):
    """供需明细（逐笔元素 + 结存）和供需平衡表（按周）。只保留最近两次运算的。"""
    et, bt = TABLES['pl_element'], TABLES['pl_balance']
    keep = [r['id'] for r in db.rows(c, 'mrp_run', order=TABLES['mrp_run'].c.id.desc(), limit=2)]
    c.execute(et.delete().where(et.c.run.notin_(keep)))
    c.execute(bt.delete().where(bt.c.run.notin_(keep)))
    if not last:
        return
    dem, sup, onhand, now, end = last['demands'], last['supplies'], last['onhand'], last['now'], last['end']
    params = last.get('params') or {}
    st = TABLES['mrp_suggestion']
    planned = defaultdict(list)
    for s in db.rows(c, 'mrp_suggestion', st.c.run == rid, st.c.kind.in_(('make', 'buy')), st.c.status.in_(('new', 'adjusted'))):
        planned[s['material']].append(s)
    mats = (set(dem) | set(planned)) & set(params)
    seq = 0
    weeks = []
    ws = K.monday(now)
    while ws <= end:
        weeks.append(ws)
        ws += timedelta(days=7)
    for mid in sorted(mats):
        p = params.get(mid) or {}
        src = {'make': 'make', 'buy': 'buy'}.get(p.get('make_buy'), 'buy')
        els = [{'date': now, 'elem': 'onhand', 'dir': 's', 'ref': _tr('现有库存'), 'q': onhand.get(mid, 0.0), 'planned': False}]
        for s in sup.get(mid, []):
            els.append({'date': s['date'], 'elem': ELEM_OF.get(s['kind'], 'po'), 'dir': 's', 'ref': s.get('ref') or '', 'q': s['qty'], 'planned': False})
        for d in dem.get(mid, []):
            els.append({'date': d['date'], 'elem': ELEM_OF.get(d['kind'], 'dependent'), 'dir': 'd', 'ref': d.get('ref') or '', 'q': d['qty'], 'planned': False})
        for s in planned.get(mid, []):
            els.append({'date': K.as_date(s['need_date']) or now, 'elem': 'planned', 'dir': 's', 'ref': f"#{s['id']}", 'q': (s['qty_adj'] if s['qty_adj'] not in (None, 0) else s['qty']),
                        'planned': True, 'rel': K.as_date(s['release_date'])})
        els.sort(key=lambda e: (e['date'], 0 if e['elem'] == 'onhand' else 1 if e['dir'] == 's' else 2))
        bal = bal_np = 0.0
        prev_gap = 0.0
        for e in els:
            delta = e['q'] if e['dir'] == 's' else -e['q']
            bal += delta
            if not e['planned']:
                bal_np += delta
            gap = max(0.0, -bal_np)
            net = max(0.0, gap - prev_gap) if e['dir'] == 'd' else 0.0
            prev_gap = gap
            seq += 1
            if seq > 20000:
                break
            judge = 'short' if bal < -1e-9 else 'balanced'
            db.insert(c, 'pl_element', {'run': rid, 'material': mid, 'date': e['date'], 'elem': e['elem'], 'dir': e['dir'], 'ref': str(e['ref'])[:190],
                                        'qty_d': K.r4(e['q']) if e['dir'] == 'd' else 0, 'qty_s': K.r4(e['q']) if e['dir'] == 's' else 0, 'delta': K.r4(delta),
                                        'balance': K.r4(bal), 'judge': judge, 'net': K.r4(net), 'release_date': e.get('rel'),
                                        'lead_short': bool(e.get('rel') and e['rel'] < now), 'source': src, 'seq': seq}, raw=True)
        # 平衡表（按周）
        tot_d = sum(e['q'] for e in els if e['dir'] == 'd' and e['elem'] != 'safety')
        days = max(1, (end - now).days)
        avg = tot_d / days
        opening = onhand.get(mid, 0.0)
        safety = p.get('safety') or 0
        for ws in weeks:
            we = ws + timedelta(days=6)
            inw = [e for e in els if ws <= e['date'] <= we and e['elem'] != 'onhand']
            d_ = sum(e['q'] for e in inw if e['dir'] == 'd')
            s_ = sum(e['q'] for e in inw if e['dir'] == 's' and not e['planned'])
            pl_ = sum(e['q'] for e in inw if e['planned'])
            closing = opening + s_ + pl_ - d_
            short = max(0.0, d_ - (opening + s_))
            judge = 'short' if short > 1e-9 else ('excess' if (avg > 0 and closing > max(safety, avg * 28) and s_ + pl_ > 0) or (avg == 0 and s_ + pl_ > 0) else 'balanced')
            db.insert(c, 'pl_balance', {'run': rid, 'period': K.week_label(ws), 'start': ws, 'end': we, 'material': mid, 'opening': K.r4(opening), 'demand': K.r4(d_),
                                        'supply': K.r4(s_), 'planned': K.r4(pl_), 'closing': K.r4(closing), 'shortage': K.r4(short), 'judge': judge,
                                        'cover_days': K.r2(closing / avg) if avg > 0 else None, 'avg_daily': K.r4(avg), 'safety': safety, 'n_elem': len(inw), 'source': src}, raw=True)
            opening = closing


# ───────────────────────── 例外消息 ─────────────────────────
DEFAULT_RULES = [('shortage', 'urgent', 'planner', 8, None), ('lead_short', 'high', 'planner', 24, 0), ('below_safety', 'mid', 'planner', 48, None),
                 ('overdue_transit', 'high', 'buyer', 24, 0), ('no_source', 'high', 'buyer', 24, None), ('no_bom', 'high', 'engineer', 48, None),
                 ('overload', 'high', 'planner', 24, 100), ('expedite', 'mid', 'buyer', 24, None), ('defer', 'low', 'planner', 72, 14), ('cancel', 'low', 'planner', 72, None),
                 ('lot_up', 'low', 'planner', 72, 1.5), ('excess', 'low', 'planner', 168, 28)]


def seed_rules(c):
    have = {r['etype'] for r in db.rows(c, 'pl_exc_rule')}
    for et, sev, role, sla, th in DEFAULT_RULES:
        if et not in have:
            db.insert(c, 'pl_exc_rule', {'etype': et, 'severity': sev, 'role': role, 'sla_h': sla, 'threshold': th, 'enabled': True})


def scan(c, rid=None):
    """按例外规则扫描（最新一次 MRP 运算 + 在途 / 产能），同一类型 × 物料 × 单据只保留一条未闭环的。返回新增条数。"""
    seed_rules(c)
    rules = {r['etype']: r for r in db.rows(c, 'pl_exc_rule') if r['enabled']}
    if rid is None:
        from ..erp.mrp import latest_run
        r = latest_run(c)
        rid = r['id'] if r else None
    found = []

    def hit(et, mid, text, d=None, sd=None, ref='', qty=None, amt=None):
        if et in rules:
            found.append((et, mid, text, d, sd, ref, qty, amt))
    today = K.today()
    price = {}

    def pr(mid):
        if mid not in price:
            price[mid] = float((db.get(c, 'material', mid) or {}).get('price') or 0)
        return price[mid]
    if rid:
        st = TABLES['mrp_suggestion']
        for s in db.rows(c, 'mrp_suggestion', st.c.run == rid, st.c.status.in_(('new', 'adjusted'))):
            rel = K.as_date(s['release_date'])
            th = (rules.get('lead_short') or {}).get('threshold') or 0
            if s['kind'] in ('make', 'buy') and rel and (today - rel).days > th:
                hit('lead_short', s['material'], _tr('建议 {d} 下达，已经晚了 {n} 天（提前期不够）', d=rel, n=(today - rel).days), rel, today, f"#{s['id']}", s['qty'], s['qty'] * pr(s['material']))
            if s['kind'] == 'buy' and not s['supplier']:
                hit('no_source', s['material'], _tr('计划采购没有有效货源（供货清单 / 默认供应商）'), s['need_date'], None, f"#{s['id']}", s['qty'])
            if s['kind'] == 'expedite':
                hit('expedite', s['material'], s['reason'] or _tr('建议提前'), s['need_date'], s['need_date'], s['ref_doc'] or f"#{s['id']}", s['qty'])
            net = sum(float(p.get('qty') or 0) for p in (s['pegging'] or []) if p.get('kind') != 'top')
            th = (rules.get('lot_up') or {}).get('threshold') or 1.5
            if s['kind'] in ('make', 'buy') and net > 0 and s['qty'] > net * th:
                hit('lot_up', s['material'], _tr('批量放大：净需求 {a:g}，按批量规则取 {b:g}', a=net, b=s['qty']), s['need_date'], None, f"#{s['id']}", s['qty'] - net)
        bt = TABLES['pl_balance']
        first_short, first_safety = set(), set()
        for b in db.rows(c, 'pl_balance', bt.c.run == rid, order=bt.c.start):
            if b['shortage'] > 1e-9 and b['material'] not in first_short:
                first_short.add(b['material'])
                hit('shortage', b['material'], _tr('{p} 缺口 {q:g}（需求 {d:g}，期初 + 供应 {s:g}）', p=b['period'], q=b['shortage'], d=b['demand'], s=(b['opening'] or 0) + (b['supply'] or 0)),
                    b['start'], None, b['period'], b['shortage'], b['shortage'] * pr(b['material']))
            if b['safety'] and b['closing'] < b['safety'] - 1e-9 and b['material'] not in first_safety:
                first_safety.add(b['material'])
                hit('below_safety', b['material'], _tr('{p} 期末 {q:g} 低于安全库存 {s:g}', p=b['period'], q=b['closing'], s=b['safety']), b['start'], None, b['period'],
                    b['safety'] - b['closing'])
            if b['judge'] == 'excess' and b['start'] == K.monday(today):
                hit('excess', b['material'], _tr('供应过剩：期末 {q:g}，日均用量 {a:g}', q=b['closing'], a=b['avg_daily'] or 0), b['start'], None, b['period'], b['closing'],
                    b['closing'] * pr(b['material']))
        # 建议延后 / 取消：在途供应之后很久才有需求，或计划期内根本没有需求
        et = TABLES['pl_element']
        by_mat = defaultdict(list)
        for e in db.rows(c, 'pl_element', et.c.run == rid, order=et.c.seq):
            by_mat[e['material']].append(e)
        th = int((rules.get('defer') or {}).get('threshold') or 14)
        for mid, es in by_mat.items():
            for i, e in enumerate(es):
                if e['dir'] != 's' or e['elem'] not in ('po', 'wo', 'req', 'os'):
                    continue
                later = [x for x in es[i + 1:] if x['dir'] == 'd']
                if not later and (es[-1]['balance'] or 0) >= (e['qty_s'] or 0) - 1e-9:
                    hit('cancel', mid, _tr('{r} 的 {q:g} 在计划期内没有需求', r=e['ref'], q=e['qty_s']), e['date'], None, e['ref'], e['qty_s'])
                elif later and (later[0]['date'] - e['date']).days > th and (e['balance'] or 0) - (e['qty_s'] or 0) >= 0:
                    hit('defer', mid, _tr('{r} 预计 {d} 到，下一笔需求在 {n}，可以延后', r=e['ref'], d=e['date'], n=later[0]['date']), e['date'], later[0]['date'], e['ref'], e['qty_s'])
    # 在途逾期
    pl, po = TABLES['po_line'], TABLES['purchase_order']
    th = int((rules.get('overdue_transit') or {}).get('threshold') or 0)
    for mid, d, q, r_, code in c.execute(sa.select(pl.c.material, pl.c.due, pl.c.qty, pl.c.qty_received, po.c.code).join(po, po.c.id == pl.c.purchase_order).where(
            (pl.c.status == 'open') & po.c.status.in_(('approved', 'sent', 'partial')))):
        d = K.as_date(d)
        if d and (today - d).days > th and (q or 0) - (r_ or 0) > 1e-9:
            hit('overdue_transit', mid, _tr('采购 {c} 应 {d} 到货，已逾期 {n} 天，未到 {q:g}', c=code, d=d, n=(today - d).days, q=(q or 0) - (r_ or 0)), d, today, code, (q or 0) - (r_ or 0))
    # BOM 缺失：计划参数是自制但没有 BOM
    for mp in db.rows(c, 'mat_plan', make_buy='make'):
        if not db.rows(c, 'bom', product=mp['material'], limit=1):
            hit('no_bom', mp['material'], _tr('计划参数是自制，但没有 BOM'), None, None, 'BOM')
    # 产能超载
    th = (rules.get('overload') or {}).get('threshold') or 100
    for r in db.rows(c, 'pl_load'):
        if (r['load_pct'] or 0) > th:
            hit('overload', None, _tr('{g} {w} 负荷 {p:g}%（超 {h:g} 工时）', g=r['center'], w=r['week'], p=r['load_pct'], h=r['over_h'] or 0), r['start'], None, f"{r['center']}/{r['week']}",
                r['over_h'])
    # 写入（去重）
    xt = TABLES['pl_exception']
    openk = {e['key']: e for e in db.rows(c, 'pl_exception', xt.c.status.in_(('open', 'claimed')))}
    now = clock.now()
    n = 0
    seen = set()
    for et, mid, text, d, sd, ref, qty, amt in found:
        key = f'{et}|{mid}|{ref}'[:190]
        if key in seen:
            continue
        seen.add(key)
        r = rules[et]
        vals = {'etype': et, 'severity': r['severity'], 'material': mid, 'text': text, 'date': K.as_date(d), 'suggest_date': K.as_date(sd), 'ref': str(ref)[:190],
                'qty': K.r4(qty) if qty is not None else None, 'amount': K.r2(amt) if amt is not None else None, 'sla_h': r['sla_h'], 'role': r['role'], 'run': rid, 'key': key,
                'priority': {'urgent': 'urgent', 'high': 'high', 'mid': 'mid', 'low': 'low'}[r['severity']]}
        if key in openk:
            db.update(c, 'pl_exception', openk[key]['id'], vals, raw=True)
        else:
            vals.update(deadline=now + timedelta(hours=r['sla_h'] or 24), status='open')
            xid = db.insert(c, 'pl_exception', vals)
            db.insert(c, 'pl_exc_log', {'exc': xid, 'time': now, 'act': _tr('扫描发现'), 'by': _tr('系统'), 'note': text[:190]}, raw=True)
            n += 1
            if r['severity'] == 'urgent':
                K.notify(c, _tr('计划例外（紧急）：{t}', t=_tr({'shortage': '物料短缺'}.get(et, '例外'))), text, role=r['role'] or 'planner', link='/e/pl_exception', level='warn')
    # 已消失的例外自动闭环
    for k, e in openk.items():
        if k not in seen and e['etype'] not in ('overdue_transit',) and e['run'] and e['run'] != rid:
            db.update(c, 'pl_exception', e['id'], {'status': 'done'}, raw=True)
            db.insert(c, 'pl_exc_log', {'exc': e['id'], 'time': now, 'act': _tr('自动闭环'), 'by': _tr('系统'), 'note': _tr('重新运算后不再出现')}, raw=True)
    return n


def _log(c, x, act, user, note=''):
    logs = K.lines(c, 'pl_exc_log', 'exc', x['id'])
    last = max((l_['time'] for l_ in logs if l_['time']), default=None)
    mins = int((clock.now() - last).total_seconds() // 60) if last else None
    db.insert(c, 'pl_exc_log', {'exc': x['id'], 'time': clock.now(), 'act': act, 'by': K.who(user), 'minutes': mins, 'note': (note or '')[:190]}, raw=True)


@action('pl_exception', 'claim')
def _claim(c, x, body, user):
    db.update(c, 'pl_exception', x['id'], {'status': 'claimed', 'owner': K.who(user)}, raw=True)
    _log(c, x, _tr('认领'), user)
    return {'msg': _tr('已认领')}


@action('pl_exception', 'handle')
def _handle(c, x, body, user):
    """按建议处置：建议提前 → 按 MRP 建议改交期；提前期不足 / 批量放大 → 下推计划订单；其它给出处置说明。"""
    msg = None
    if x['ref'] and str(x['ref']).startswith('#'):
        s = db.get(c, 'mrp_suggestion', int(str(x['ref'])[1:]))
        if s and s['status'] in ('new', 'adjusted'):
            from ..erp.mrp import release
            m = release(c, [s['id']], user, 'req', False)
            msg = _tr('已按建议下推：{d}', d=', '.join(m['work_orders'] + m['reqs'] + m['expedited']) or '—')
            db.update(c, 'mrp_suggestion', s['id'], {'push_status': 'done', 'push_doc': ', '.join(m['work_orders'] + m['reqs'])[:190],
                                                     'qty_pushed': s['qty_adj'] or s['qty']}, raw=True)
    if not msg:
        from . import ai_plan
        msg = ai_plan.exception_advice(c, x)
    db.update(c, 'pl_exception', x['id'], {'status': 'done', 'owner': x['owner'] or K.who(user)}, raw=True)
    _log(c, x, _tr('按建议处置'), user, msg)
    return {'msg': msg, 'text': msg}


@action('pl_exception', 'close')
def _close(c, x, body, user):
    db.update(c, 'pl_exception', x['id'], {'status': 'done'}, raw=True)
    _log(c, x, _tr('关闭'), user, body.get('note'))
    return {'msg': _tr('已关闭')}


@action('pl_exception', 'ignore')
def _ignore(c, x, body, user):
    K.need(body.get('reason'), _tr('请填忽略原因'))
    db.update(c, 'pl_exception', x['id'], {'status': 'ignored', 'ignore_reason': body['reason'][:190]}, raw=True)
    _log(c, x, _tr('忽略'), user, body['reason'])
    return {'msg': _tr('已忽略')}


# ───────────────────────── 计划订单（MRP 建议） ─────────────────────────
def _qty(s):
    return (s['qty_adj'] if s['qty_adj'] not in (None, 0) else s['qty']) or 0


def _stub_run(c, user):
    from ..erp.mrp import latest_run
    r = latest_run(c)
    if r:
        return r['id']
    return db.insert(c, 'mrp_run', {'run_at': clock.now(), 'horizon_days': 0, 'params': {'manual': True}, 'stats': {}, 'created_by': K.who(user), 'status': 'superseded'})


@on_save('mrp_suggestion')
def _sg_saved(c, rid, user, op):
    s = db.get(c, 'mrp_suggestion', rid)
    if op == 'create':
        from ..erp.mrp import make_or_buy, plan_params
        mb = s['kind'] if s['kind'] in ('make', 'buy', 'outsource') else make_or_buy(c, s['material'])
        pp = plan_params(c, s['material'], 'buy' if mb == 'outsource' else mb)
        nd = K.as_date(s['need_date']) or K.today() + timedelta(days=pp['lead'])
        db.update(c, 'mrp_suggestion', rid, {'run': s['run'] or _stub_run(c, user), 'kind': mb, 'order_type': mb, 'origin': 'manual' if not s['run'] else (s['origin'] or 'mrp'), 'need_date': nd,
                                             'release_date': s['release_date'] or nd - timedelta(days=pp['lead']), 'suggest_order': nd - timedelta(days=pp['lead']),
                                             'supplier': s['supplier'] or (pp['supplier'] if mb == 'buy' else None), 'status': 'new', 'level': s['level'] or 0,
                                             'reason': s['reason'] or _tr('人工新建的计划订单')}, raw=True)


@action('mrp_suggestion', 'firm')
def _firm(c, s, body, user):
    db.update(c, 'mrp_suggestion', s['id'], {'firm': True, 'status': 'adjusted', 'qty_adj': s['qty_adj'] or s['qty'], 'planner': K.who(user)}, raw=True)
    return {'msg': _tr('已确认锁定：MRP 重算不再覆盖，并作为供应参与净算')}


def _pushed(c, s, docs, q):
    db.update(c, 'mrp_suggestion', s['id'], {'qty_pushed': K.r4((s['qty_pushed'] or 0) + q), 'push_status': 'done', 'push_doc': ', '.join(docs)[:190],
                                             'status': 'released'}, raw=True)


@action('mrp_suggestion', 'push_req')
def _push_req(c, s, body, user):
    K.need(s['kind'] in ('buy', 'outsource', 'make'), _tr('这条建议不能转采购申请'))
    q = _qty(s) - (s['qty_pushed'] or 0)
    K.need(q > 1e-9, _tr('已经全部下推了'))
    rid = db.insert(c, 'purchase_req', {'material': s['material'], 'qty': q, 'need_date': K.as_date(s['date_adj']) or s['need_date'], 'supplier': s['supplier'],
                                        'requester': K.who(user), 'reason': _tr('计划订单 #{i}', i=s['id']), 'source': 'mrp', 'status': 'approved', 'mrp_suggestion': s['id']})
    code = db.get(c, 'purchase_req', rid)['code']
    db.update(c, 'mrp_suggestion', s['id'], {'purchase_req': rid}, raw=True)
    _pushed(c, s, [code], q)
    return {'msg': _tr('已下推采购申请 {c}', c=code)}


@action('mrp_suggestion', 'push_wo')
def _push_wo(c, s, body, user):
    K.need(s['kind'] == 'make' or s['order_type'] == 'make', _tr('只有自制的计划订单能下推生产工单'))
    from ..erp.mrp import release
    q = _qty(s)
    m = release(c, [s['id']], user, 'req', False)
    _pushed(c, db.get(c, 'mrp_suggestion', s['id']), m['work_orders'], q)
    return {'msg': _tr('已下推生产工单 {c}', c=', '.join(m['work_orders']))}


@action('mrp_suggestion', 'push_os')
def _push_os(c, s, body, user):
    K.need('outsource_order' in TABLES, _tr('没有委外模块'))
    q = _qty(s) - (s['qty_pushed'] or 0)
    K.need(q > 1e-9, _tr('已经全部下推了'))
    qt = TABLES.get('os_qualify')
    qual = db.rows(c, 'os_qualify', qt.c.allowed.is_(True), qt.c.status == 'approved', material=s['material']) if qt is not None else []
    sup = (body.get('supplier') or '').strip()
    sid = None
    if not sup and qual and qual[0]['default_supplier']:
        sp = db.get(c, 'supplier', qual[0]['default_supplier'])
        sup, sid = sp['name'], sp['id']
    K.need(sup, _tr('没有委外供应商：填一个，或者先建可委外物料资格'))
    d = K.as_date(s['date_adj']) or K.as_date(s['need_date']) or K.today()
    mode = 'issue' if db.rows(c, 'bom', product=s['material'], limit=1) else 'buyout'
    oid = db.insert(c, 'outsource_order', {'supplier': sup, 'supplier_id': sid, 'material': s['material'], 'process': (qual[0]['process'] if qual else None), 'qty': q,
                                           'due': datetime.combine(d, time(17, 0)), 'lead_days': (qual[0]['lead_days'] if qual else 3) or 3, 'status': 'draft', 'mode': mode,
                                           'demand': s['id'], 'remark': _tr('计划订单 #{i}', i=s['id'])})
    code = db.get(c, 'outsource_order', oid)['code']
    if mode == 'issue':
        from ..crud import ACTIONS
        fn = ACTIONS.get(('outsource_order', 'make_bom'))
        if fn:
            fn(c, db.get(c, 'outsource_order', oid), {}, user)
    _pushed(c, s, [code], q)
    return {'msg': _tr('已下推委外订单 {c}（{s}）', c=code, s=sup)}


@action('mrp_suggestion', 'cancel')
def _sg_cancel(c, s, body, user):
    db.update(c, 'mrp_suggestion', s['id'], {'status': 'ignored', 'push_status': 'cancelled', 'firm': False, 'planner': K.who(user),
                                             'reason': ((s['reason'] or '') + _tr('（取消：{r}）', r=body.get('reason') or '—'))[:2000]}, raw=True)
    return {'msg': _tr('已取消')}

