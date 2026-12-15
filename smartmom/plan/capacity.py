"""产能：工作中心（工位组）× 周的负荷（可用工时 = 理论 × 效率 − 计划停机；占用 = 已下达工单 + 主计划未下达 + MRP 计划生产），超负荷处置测算（加班 / 转委外）；
产能可承诺（ATP：现货 + 到期日前的在途 − 已承诺订单；CTP：缺口按关键资源每天的空闲工时排，算产能最早完工日、承诺方式和约束）。"""
from collections import defaultdict
from datetime import timedelta

import sqlalchemy as sa

from .. import db
from ..crud import action
from ..db import clock
from ..i18n import _tr
from ..schema import TABLES
from . import common as K
from .mps import on_save


def _planned(c, start, end):
    """计划占用：{工作中心: [(来源, 工时, 单号)]}——主计划未下达量（按计划日期那周）、最新 MRP 的计划生产（按建议下达日那周）。"""
    res = defaultdict(list)
    mt, lt = TABLES['mps'], TABLES['mps_line']
    q = sa.select(lt.c.open_qty, lt.c.plan_date, lt.c.week, mt.c.material, mt.c.code, mt.c.source).join(mt, mt.c.id == lt.c.mps).where(
        (lt.c.open_qty > 0) & (lt.c.plan_date >= start) & (lt.c.plan_date <= end) & (mt.c.plan_status != 'draft'))
    for qty, d, wk, mid, code, src in c.execute(q):
        if src not in ('make', None):
            continue
        for g, h in K.unit_hours(c, mid).items():
            res[g].append(('mps', qty * h, f'{code}/{wk}'))
    from ..erp.mrp import latest_run
    r = latest_run(c)
    if r:
        st = TABLES['mrp_suggestion']
        for s in db.rows(c, 'mrp_suggestion', st.c.run == r['id'], st.c.kind == 'make', st.c.status.in_(('new', 'adjusted'))):
            d = K.as_date(s['date_adj']) or K.as_date(s['release_date']) or K.today()
            d = max(d, K.today())
            if not (start <= d <= end):
                continue
            q_ = s['qty_adj'] if s['qty_adj'] not in (None, 0) else s['qty']
            for g, h in K.unit_hours(c, s['material']).items():
                res[g].append(('mrp', q_ * h, f"#{s['id']}"))
    return res


def _route_groups(c):
    """工艺路线用到的工作中心（工位组）。"""
    return {s['station_group'] for s in db.rows(c, 'route_step') if s['station_group']}


def _os_materials(c):
    if 'os_qualify' not in TABLES:
        return set()
    qt = TABLES['os_qualify']
    return {q['material'] for q in db.rows(c, 'os_qualify', qt.c.allowed.is_(True), qt.c.status == 'approved')}


def recalc(c, weeks=None):
    """重算负荷：清掉旧的，按工作中心 × 周重建。返回行数。"""
    lt, pt = TABLES['pl_load'], TABLES['pl_load_part']
    c.execute(pt.delete())
    c.execute(lt.delete())
    weeks = int(weeks or K.pf(c, 'plan_mps_weeks'))
    start = K.monday(K.today())
    osm = _os_materials(c)
    ot = K.pf(c, 'plan_ot_hours')
    n = 0
    rows_by_week = defaultdict(list)
    spans = []
    for i in range(weeks):
        ws = start + timedelta(days=7 * i)
        we = ws + timedelta(days=6)
        spans.append((ws, we, K.released_load(c, ws, we), _planned(c, ws, we)))
    groups = _route_groups(c) | {g for _, _, rel, plan in spans for g in list(rel) + list(plan)}      # 工艺用到的 + 有占用的（每周都列，热力图不断档）
    for ws, we, rel, plan in spans:
        for g in sorted(x for x in groups if x and x != '—'):
            cap = K.capacity(c, g, ws, we)
            rh, rn = rel.get(g, (0.0, 0))
            parts = plan.get(g, [])
            mps_h = sum(h for s, h, _ in parts if s == 'mps')
            mrp_h = sum(h for s, h, _ in parts if s == 'mrp')
            tot = rh + mps_h + mrp_h
            avail = cap['avail_h']
            pct = tot / avail * 100 if avail > 0 else (999.0 if tot else 0.0)
            over = max(0.0, tot - avail)
            ot_h = cap['machines'] * ot
            os_h = 0.0
            for s, h, ref in parts:
                mid = None
                if s == 'mrp':
                    sg = db.get(c, 'mrp_suggestion', int(ref[1:]))
                    mid = (sg or {}).get('material')
                else:
                    mid = (db.get(c, 'mps', code=ref.split('/')[0]) or {}).get('material')
                if mid in osm:
                    os_h += h
            after = tot / (avail + ot_h) * 100 if (avail + ot_h) > 0 else pct
            vals = {'center': g, 'center_name': g, 'rtype': 'group', 'week': K.week_label(ws), 'start': ws, 'end': we, **{k: cap[k] for k in (
                'machines', 'workdays', 'shift_h', 'theory_h', 'eff_pct', 'down_h', 'avail_h')}, 'released_h': K.r2(rh), 'planned_h': K.r2(mps_h + mrp_h),
                'total_h': K.r2(tot), 'load_pct': K.r2(pct), 'judge': K.load_class(pct), 'over_h': K.r2(over), 'free_h': K.r2(max(0.0, avail - tot)),
                'over_shifts': K.r2(over / cap['shift_h']) if cap['shift_h'] else 0, 'ot_h': K.r2(ot_h), 'os_h': K.r2(os_h), 'judge_ot': K.load_class(after),
                'n_released': rn, 'n_planned': len(parts), 'calc_at': clock.now()}
            lid = db.insert(c, 'pl_load', vals)
            seq = 0
            for src, h, cnt, basis in (('wo', rh, rn, _tr('工序排产区间 × 设备数；未排产的按剩余数量 × 标准节拍')), ('mps', mps_h, sum(1 for s, _, _ in parts if s == 'mps'),
                                                                                                   _tr('主计划未下达量 × 工艺工时')),
                                       ('mrp', mrp_h, sum(1 for s, _, _ in parts if s == 'mrp'), _tr('MRP 计划生产 × 工艺工时'))):
                if h <= 0 and not cnt:
                    continue
                seq += 1
                db.insert(c, 'pl_load_part', {'load': lid, 'seq': seq, 'src': src, 'basis': basis, 'n_docs': cnt, 'hours': K.r2(h),
                                              'share_pct': K.r2(h / tot * 100) if tot else 0}, raw=True)
            rows_by_week[ws].append(lid)
            n += 1
    from . import ai_plan
    for ws, ids in rows_by_week.items():
        rows = [db.get(c, 'pl_load', i) for i in ids]
        top = max(rows, key=lambda r: r['load_pct'] or 0) if rows else None
        for r in rows:
            bn = top is not None and r['id'] == top['id'] and (r['load_pct'] or 0) >= 90
            db.update(c, 'pl_load', r['id'], {'bottleneck': bn, 'advice': ai_plan.load_rule(c, {**r, 'bottleneck': bn})}, raw=True)
    return n


@action('pl_load', 'overtime')
def _ot(c, r, body, user):
    hrs = K.num(body.get('hours'), K.pf(c, 'plan_ot_hours'))
    add = (r['machines'] or 1) * hrs
    after = (r['total_h'] or 0) / ((r['avail_h'] or 0) + add) * 100 if (r['avail_h'] or 0) + add > 0 else None
    cost = max(0.0, min(r['over_h'] or 0, add)) * K.pf(c, 'plan_ot_rate')
    txt = _tr('{g} {w}：每台加班 {h:g} 工时 → 增加 {a:g} 工时，负荷 {p:g}% → {q}；覆盖超负荷 {o:g} 工时中的 {cv:g}，加班费约 {m:,.2f}', g=r['center'], w=r['week'], h=hrs, a=K.r2(add),
              p=r['load_pct'] or 0, q=(str(K.r2(after)) + '%') if after is not None else '—', o=r['over_h'] or 0, cv=K.r2(min(r['over_h'] or 0, add)), m=cost)
    return {'msg': txt, 'text': txt}


@action('pl_load', 'outsource')
def _os(c, r, body, user):
    left = max(0.0, (r['over_h'] or 0) - (r['os_h'] or 0))
    txt = _tr('{g} {w}：可转委外工时 {a:g}（来自有委外资格的物料），超负荷 {o:g}；转完还超 {l:g} 工时。', g=r['center'], w=r['week'], a=r['os_h'] or 0, o=r['over_h'] or 0, l=K.r2(left))
    if (r['os_h'] or 0) <= 0:
        txt += _tr('这个工作中心的负荷里没有可委外的物料：先在“可委外物料”里建资格。')
    return {'msg': txt, 'text': txt}


@action('pl_load', 'drill')
def _drill(c, r, body, user):
    ws, we = r['start'], r['end']
    out = []
    opt, wot = TABLES['wo_op'], TABLES['work_order']
    for code, qty in c.execute(sa.select(wot.c.code, wot.c.qty).join(opt, opt.c.work_order == wot.c.id).where(
            (opt.c.station_group == r['center']) & wot.c.status.in_(('released', 'in_progress'))).distinct()):
        out.append(_tr('工单 {c} × {q:g}', c=code, q=qty or 0))
    for src, h, ref in _planned(c, ws, we).get(r['center'], []):
        out.append(_tr('{s} {r}：{h:g} 工时', s=_tr('主计划') if src == 'mps' else _tr('MRP 计划生产'), r=ref, h=K.r2(h)))
    txt = '\n'.join(out[:40]) or _tr('没有占用')
    return {'msg': _tr('{n} 项占用', n=len(out)), 'text': txt}


# ───────────────────────── 产能可承诺 ─────────────────────────
def _free_by_day(c, group, start, days):
    """关键资源每天的空闲工时（周可用 − 周已占，平摊到这周的工作日）。返回 [(日期, 工时)]。"""
    res, cache = [], {}
    for i in range(days):
        d = start + timedelta(days=i)
        if not K.is_workday(c, d):
            res.append((d, 0.0))
            continue
        ws = K.monday(d)
        if ws not in cache:
            we = ws + timedelta(days=6)
            cap = K.capacity(c, group, ws, we)
            used = K.released_load(c, ws, we).get(group, (0.0, 0))[0] + sum(h for _, h, _ in _planned(c, ws, we).get(group, []))
            wd = max(1, cap['workdays'])
            cache[ws] = max(0.0, cap['avail_h'] - used) / wd
        res.append((d, cache[ws]))
    return res


def ctp_calc(c, x):
    from ..erp.mrp import make_or_buy, plan_params
    mid, qty, want = x['material'], x['qty'] or 0, K.as_date(x['want_date'])
    today = K.today()
    onh = K.onhand(c, mid)
    committed = sum(q for d, q, _, lid in K.so_open(c, mid, upto=want) if lid != x['so_line'])
    receipts = []
    wot = TABLES['work_order']
    for w in db.rows(c, 'work_order', wot.c.product == mid, wot.c.status.in_(('draft', 'released', 'in_progress'))):
        left = max(0.0, (w['qty'] or 0) - (w['qty_done'] or 0) - (w['qty_scrap'] or 0))
        if left > 0:
            receipts.append((K.as_date(w['due']) or today, left, w['code']))
    pl, po = TABLES['po_line'], TABLES['purchase_order']
    for d, q, r_, code in c.execute(sa.select(pl.c.due, pl.c.qty, pl.c.qty_received, po.c.code).join(po, po.c.id == pl.c.purchase_order).where(
            (pl.c.material == mid) & (pl.c.status == 'open') & po.c.status.in_(('approved', 'sent', 'partial')))):
        if (q or 0) - (r_ or 0) > 0:
            receipts.append((K.as_date(d) or today, (q or 0) - (r_ or 0), code))
    receipts.sort()
    stock_avail = max(0.0, onh - committed)
    transit_by_want = sum(q for d, q, _ in receipts if d <= want)
    transit_avail = max(0.0, min(transit_by_want, onh + transit_by_want - committed) - stock_avail)
    atp_qty = min(qty, stock_avail + transit_avail)
    atp_date = today
    if atp_qty > stock_avail + 1e-9:
        cum = stock_avail
        for d, q, _ in receipts:
            cum += q
            if cum >= atp_qty - 1e-9:
                atp_date = max(d, today)
                break
    elif atp_qty <= 0:
        atp_date = None
    need = max(0.0, qty - atp_qty)
    mb = make_or_buy(c, mid)
    pp = plan_params(c, mid, mb)
    key, unit_h, need_h, res_h, cap_qty, cap_date = None, None, 0.0, None, 0.0, None
    lines_ = []
    if need > 1e-9:
        if mb == 'make':
            uh = K.unit_hours(c, mid)
            if uh:
                # 关键资源：单件工时 ÷ 每日可用 最大的工作中心
                horizon = 120
                frees = {g: _free_by_day(c, g, today + timedelta(days=1), horizon) for g in uh}
                key = max(uh, key=lambda g: uh[g] / max(1e-6, sum(h for _, h in frees[g]) / horizon))
                unit_h = uh[key]
                need_h = need * unit_h
                cum, cap_date = 0.0, None
                start_ok = today + timedelta(days=pp['lead'])           # 先备料（提前期），再排产
                by_want = 0.0
                for d, h in frees[key]:
                    if d < start_ok:
                        continue
                    cum += h
                    if d <= want:
                        by_want = cum
                    if cum >= need_h - 1e-9:
                        cap_date = d
                        break
                res_h = K.r2(by_want)
                cap_qty = min(need, by_want / unit_h) if unit_h else need
            else:
                cap_date = today + timedelta(days=pp['lead'])
                cap_qty = need if cap_date <= want else 0.0
                key = _tr('（没有工艺路线，按提前期）')
        else:
            cap_date = today + timedelta(days=pp['lead'])
            cap_qty = need if cap_date <= want else 0.0
            key = _tr('采购提前期 {n} 天', n=pp['lead'])
    on_time_atp = atp_qty if (atp_date and atp_date <= want) else 0.0
    ctp_qty = min(qty, on_time_atp + cap_qty)
    full_date = None
    if need <= 1e-9:
        full_date = atp_date
    elif cap_date:
        full_date = max(cap_date, atp_date or cap_date)
    promise = want if ctp_qty + 1e-9 >= qty else full_date
    mode = 'full' if ctp_qty + 1e-9 >= qty else ('batch' if full_date else ('partial' if ctp_qty > 0 else 'none'))
    # 约束：按期全量能承诺 = 无约束；否则排不进计划期 = 库存产能均不足，排得进但晚于期望 = 产能不足，其余（现货 / 在途不够、采购来不及）= 库存不足
    if ctp_qty + 1e-9 >= qty:
        constraint = 'none'
    elif need > 1e-9 and cap_date is None:
        constraint = 'both'
    elif need > 1e-9 and mb == 'make' and unit_h and cap_date > want:
        constraint = 'capacity'
    else:
        constraint = 'stock'
    seq = 0
    if min(stock_avail, qty) > 0:
        seq += 1
        lines_.append({'seq': seq, 'mode': 'stock', 'qty': K.r4(min(stock_avail, qty)), 'date': today, 'source': _tr('现货'), 'note': _tr('现有库存 {a:g} − 已承诺订单 {b:g}', a=onh, b=committed)})
    if atp_qty - min(stock_avail, qty) > 1e-9:
        seq += 1
        lines_.append({'seq': seq, 'mode': 'transit', 'qty': K.r4(atp_qty - min(stock_avail, qty)), 'date': atp_date, 'source': _tr('在途 / 在制'),
                       'note': _tr('期望交期前到货的工单 / 采购')})
    if need > 1e-9:
        seq += 1
        lines_.append({'seq': seq, 'mode': 'make' if cap_date else 'short', 'qty': K.r4(need), 'date': cap_date, 'source': key or '—',
                       'note': (_tr('需要 {h:g} 工时，关键资源 {g}', h=K.r2(need_h), g=key) if unit_h else (key or '')) if cap_date else _tr('计划期内排不下')})
    for ln in K.lines(c, 'pl_ctp_line', 'ctp', x['id']):
        db.delete(c, 'pl_ctp_line', ln['id'])
    for ln in lines_:
        db.insert(c, 'pl_ctp_line', {'ctp': x['id'], **ln}, raw=True)
    vals = {'stock_avail': K.r4(stock_avail), 'transit_avail': K.r4(transit_avail), 'atp_qty': K.r4(atp_qty), 'atp_date': atp_date, 'need_make': K.r4(need), 'key_res': key,
            'need_h': K.r2(need_h), 'res_h': res_h, 'unit_h': K.r4(unit_h) if unit_h else None, 'cap_qty': K.r4(cap_qty), 'cap_date': cap_date, 'ctp_qty': K.r4(ctp_qty),
            'fill_pct': K.r2(ctp_qty / qty * 100) if qty else 0, 'promise_date': promise, 'late_days': max(0, (promise - want).days) if promise else None, 'mode': mode,
            'constraint': constraint, 'batches': seq, 'source': 'make' if mb == 'make' else 'buy'}
    db.update(c, 'pl_ctp', x['id'], vals, raw=True)
    return db.get(c, 'pl_ctp', x['id'])


@on_save('pl_ctp')
def _ctp_saved(c, rid, user, op):
    x = db.get(c, 'pl_ctp', rid)
    vals = {}
    if x['so_line'] and not x['sales_order']:
        vals['sales_order'] = (db.get(c, 'so_line', x['so_line']) or {}).get('sales_order')
    if not x['inquiry_at']:
        vals['inquiry_at'] = clock.now()
    if vals:
        db.update(c, 'pl_ctp', rid, vals, raw=True)
    ctp_calc(c, db.get(c, 'pl_ctp', rid))


@action('pl_ctp', 'calc')
def _ctp_recalc(c, x, body, user):
    x = ctp_calc(c, x)
    return {'msg': _tr('ATP {a:g}，CTP {b:g}（满足率 {p:g}%），承诺交期 {d}', a=x['atp_qty'] or 0, b=x['ctp_qty'] or 0, p=x['fill_pct'] or 0, d=x['promise_date'] or '—')}


@action('pl_ctp', 'reply')
def _ctp_reply(c, x, body, user):
    K.need(x['status'] == 'draft', _tr('已经答复过了'))
    db.update(c, 'pl_ctp', x['id'], {'status': 'replied', 'replied_by': K.who(user), 'replied_at': clock.now()}, raw=True)
    return {'msg': _tr('已答复：{q:g} 于 {d}（{m}）', q=x['qty'] or 0, d=x['promise_date'] or '—', m=_tr({'full': '全量按期承诺', 'batch': '分批承诺', 'partial': '部分承诺',
                                                                                                  'none': '不可承诺'}.get(x['mode'] or 'none')))}


@action('pl_ctp', 'writeback')
def _ctp_writeback(c, x, body, user):
    K.need(x['so_line'], _tr('没有关联订单行，不能回写'))
    K.need(x['promise_date'], _tr('没有承诺交期'))
    db.update(c, 'so_line', x['so_line'], {'promise_date': x['promise_date']}, raw=True)
    db.update(c, 'pl_ctp', x['id'], {'status': 'written'}, raw=True)
    return {'msg': _tr('已回写订单行承诺交期 {d}', d=x['promise_date'])}


def rccp(c):
    """粗能力（主计划口径）：每个工作中心 × 周，主计划占用 vs 可用（来自最近一次负荷测算）。"""
    out = []
    for r in db.rows(c, 'pl_load', order=TABLES['pl_load'].c.start):
        parts = K.lines(c, 'pl_load_part', 'load', r['id'])
        mps_h = sum(p['hours'] or 0 for p in parts if p['src'] == 'mps')
        out.append({'center': r['center'], 'week': r['week'], 'avail_h': r['avail_h'], 'mps_h': K.r2(mps_h), 'other_h': K.r2((r['total_h'] or 0) - mps_h),
                    'pct': K.r2((r['total_h'] or 0) / r['avail_h'] * 100) if r['avail_h'] else None, 'mps_pct': K.r2(mps_h / r['avail_h'] * 100) if r['avail_h'] else None,
                    'judge': r['judge']})
    return out

