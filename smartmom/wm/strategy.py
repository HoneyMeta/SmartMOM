"""策略引擎：上架推荐（上架策略：推荐算法 + 混批 / 混料 / 容量约束）、出库分配（出库策略：FIFO / FEFO / LIFO / 指定批次 + 下架库位规则 + 效期 + 锁定）。"""
from collections import defaultdict
from datetime import date, datetime

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..i18n import _tr
from ..schema import TABLES
from . import common as K, params as P, stockops as S

FAR = date(2999, 12, 31)


def _areas(c, wh):
    at = TABLES['storage_area']
    return {r['id']: dict(r) for r in c.execute(sa.select(at).where(at.c.warehouse == wh)).mappings()}


def _locs(c, wh):
    lt = TABLES['location']
    return [dict(r) for r in c.execute(sa.select(lt).where(lt.c.warehouse == wh).order_by(lt.c.id)).mappings()]


def _occupancy(c, wh):
    """库位 → {qty, materials, lots}。"""
    st = TABLES['stock']
    occ = defaultdict(lambda: {'qty': 0.0, 'mats': set(), 'lots': set()})
    for loc, m, lot, q in c.execute(sa.select(st.c.location, st.c.material, st.c.lot, st.c.qty).where((st.c.warehouse == wh) & st.c.location.isnot(None))).all():
        if (q or 0) <= 1e-9:
            continue
        o = occ[loc]
        o['qty'] += float(q)
        o['mats'].add(m)
        if lot:
            o['lots'].add(lot)
    return occ


def _mix_ok(c, wh, mtype, loc, area, occ, material, lot):
    o = occ.get(loc['id'])
    if not o:
        return True
    ml = P.p(c, 'wm_pa_mix_lot', wh=wh, mtype=mtype)
    mm = P.p(c, 'wm_pa_mix_mat', wh=wh, mtype=mtype)
    allow_lot = {'allow': True, 'deny': False}.get(ml, loc.get('mix_lot') is not False and (area or {}).get('mix_lot') is not False)
    allow_mat = {'allow': True, 'deny': False}.get(mm, (area or {}).get('wm_mix_mat') is not False)
    if o['mats'] - {material} and not allow_mat:
        return False
    if lot and (o['lots'] - {lot}) and material in o['mats'] and not allow_lot:
        return False
    return True


def _cap_ok(c, wh, loc, occ, qty):
    if P.p(c, 'wm_pa_cap', wh=wh) == 'none' or not loc.get('capacity'):
        return True
    return occ.get(loc['id'], {}).get('qty', 0.0) + qty <= float(loc['capacity']) + 1e-9


def recommend(c, material, qty, wh, lot=None, state='good', exclude=()):
    """上架推荐 → (库位 id | None, 库区 id | None, 策略名称, 口径说明)。"""
    m = K.mat(c, material)
    mtype = m.get('mtype')
    method = P.p(c, 'wm_pa_method', wh=wh)
    names = P.PARAMS['wm_pa_method'][5]
    areas = _areas(c, wh)
    locked = S.locked_locs(c, wh) | S.restricted_locs(c, wh)
    allow_types = set(P.plist(c, 'wm_pa_area_types', wh=wh))
    want_types = allow_types
    if state in ('qc', 'ng', 'frozen') and P.on(c, 'wm_pa_qc_area', wh=wh):
        qt = {'qc': {'qc', 'hold'}, 'ng': {'hold', 'qc', 'return'}, 'frozen': {'hold'}}[state]
        if any(a.get('atype') in qt and not a.get('restrict_out') for a in areas.values()):
            want_types = qt
    occ = _occupancy(c, wh)
    cands = []
    for l in _locs(c, wh):
        if l['id'] in locked or l['id'] in exclude:
            continue
        if l.get('md_status') in ('draft', 'frozen', 'archived'):
            continue
        a = areas.get(l.get('area'))
        if a is not None and a.get('atype') and a['atype'] not in want_types:
            continue
        if a is None and want_types != allow_types:
            continue
        if not _mix_ok(c, wh, mtype, l, a, occ, material, lot):
            continue
        if not _cap_ok(c, wh, l, occ, qty):
            continue
        cands.append((l, a))
    if not cands:
        fb = P.p(c, 'wm_pa_fallback', wh=wh)
        if fb == 'any':
            cands = [(l, areas.get(l.get('area'))) for l in _locs(c, wh) if l['id'] not in locked and l['id'] not in exclude]
        if not cands:
            return None, None, _tr(names.get(method, method)), _tr('没有满足约束的库位（容量 / 混放 / 库区类型），请人工指定')

    def seq(x):
        return (x[0].get('pick_seq') or 9999, (x[1] or {}).get('wm_pick_prio') or 5, x[0]['id'])
    pick = None
    basis = ''
    if method == 'fixed':
        rr = db.rows(c, 'wm_replen_rule', TABLES['wm_replen_rule'].c.material == material, TABLES['wm_replen_rule'].c.warehouse == wh, limit=1)
        if rr:
            pick = next((x for x in cands if x[0]['id'] == rr[0]['pick_loc']), None)
            basis = _tr('补货规则的拣货库位')
        if not pick:
            method = 'same'
    if method == 'same' and not pick:
        same = [x for x in cands if material in occ.get(x[0]['id'], {}).get('mats', set())]
        same_lot = [x for x in same if lot and lot in occ[x[0]['id']]['lots']]
        lst = same_lot or same
        if lst:
            pick = sorted(lst, key=seq)[0]
            basis = _tr('同物料同批次库位') if same_lot else _tr('同物料库位')
    if method == 'abc' and not pick:
        abc = m.get('abc') or S.policy(c, material, wh).get('abc') or 'B'
        if abc == 'A':
            pref = [x for x in cands if (x[1] or {}).get('atype') == 'pick'] or cands
            pick = sorted(pref, key=seq)[0]
        elif abc == 'C':
            pref = [x for x in cands if (x[1] or {}).get('atype') == 'store'] or cands
            pick = sorted(pref, key=seq)[-1]
        else:
            pick = sorted(cands, key=seq)[len(cands) // 2]
        basis = _tr('{a} 类物料', a=abc)
    if not pick:
        empty = [x for x in cands if x[0]['id'] not in occ]
        if method in ('empty', 'same', 'fixed') and empty:
            pick = sorted(empty, key=seq)[0]
            basis = basis or _tr('空库位（按拣货顺序）')
        else:
            pick = sorted(cands, key=seq)[0]
            basis = basis or _tr('按拣货顺序最近')
    if state in ('qc', 'ng', 'frozen') and want_types != allow_types:
        basis = _tr('{s}库存 → 待检 / 隔离区；', s=_tr(S._state_label(state))) + basis
    return pick[0]['id'], pick[0].get('area'), _tr(names.get(method, method)), basis


def issue_rule(c, material, wh, rule=None):
    pol = S.policy(c, material, wh)
    m = K.mat(c, material)
    return pol.get('issue_rule') or rule or P.p(c, 'wm_out_rule', wh=wh, mtype=m.get('mtype'))


def candidates(c, material, wh, lot=None, loc=None, state='good', skip_alloc=True):
    """可分配的库存行：良品（或指定状态）− 拣货锁定，排除锁定库位 / 过期 / 剩余效期不足 / 冻结批次。"""
    m = K.mat(c, material)
    exp_days = P.pi(c, 'wm_out_exp_days', wh=wh, mtype=m.get('mtype'))
    alloc = S.alloc_map(c, material, wh) if skip_alloc else {}
    locked = S.locked_locs(c, wh) | S.restricted_locs(c, wh)
    today = K.today()
    out = []
    held = set()
    if P.on(c, 'wm_block_held', wh=wh, mtype=m.get('mtype')):
        lh = TABLES['lot_hold']
        held = {r[0] for r in c.execute(sa.select(lh.c.lot).where((lh.c.status == 'hold') & ((lh.c.material.is_(None)) | (lh.c.material == material)))).all()}
    for r in S.stock_rows(c, material, wh):
        if lot and (r['lot'] or '') != lot:
            continue
        if loc and r['location'] != loc:
            continue
        if r['location'] in locked or (r['lot'] and r['lot'] in held):
            continue
        sv = S.states_at(c, material, wh, r['location'], r['lot'])
        q = float(r['qty'] or 0)
        have = (q - sum(sv.values())) if state == 'good' else sv.get(state, 0.0)
        have -= alloc.get((r['location'], r['lot']), 0.0)
        if have <= 1e-9:
            continue
        li = S._lot_info(c, material, r['lot'])
        exp = li.get('expiry')
        if exp and (exp - today).days < exp_days or (exp and exp < today):
            continue
        out.append({**r, 'avail': have, 'expiry': exp, 'in_date': r.get('wm_in_date') or (r['created_at'].date() if r.get('created_at') else today)})
    return out


def allocate(c, material, qty, wh, lot=None, loc=None, rule=None, state='good', doc=None, exclude_so=None):
    """出库分配 → ([(库位, 批次, 数量)], 缺货数量)。"""
    qty = float(qty)
    rule = issue_rule(c, material, wh, rule)
    if rule == 'fixed' and not lot:
        return [], qty
    rows = candidates(c, material, wh, lot, loc, state)
    reserved = K.reserved(c, material, wh, exclude_so=exclude_so) if state == 'good' and P.on(c, 'wm_avail_soft', wh=wh) else 0.0
    total = max(0.0, sum(r['avail'] for r in rows) - reserved)
    areas = _areas(c, wh)
    locs = {l['id']: l for l in _locs(c, wh)}
    lrule = P.p(c, 'wm_out_loc', wh=wh)

    def lkey(r):
        l = locs.get(r['location']) or {}
        at = (areas.get(l.get('area')) or {}).get('atype')
        if lrule == 'pick_first':
            return ({'pick': 0, 'ship': 1, 'store': 2}.get(at, 3), l.get('pick_seq') or 9999)
        if lrule == 'min_locs':
            return (-r['avail'],)
        if lrule == 'clear':
            return (r['avail'],)
        return (l.get('pick_seq') or 9999,)

    def key(r):
        if rule == 'fefo':
            k = (r['expiry'] or FAR, r['in_date'])
        elif rule == 'lifo':
            k = (-(r['in_date'].toordinal() if isinstance(r['in_date'], (date, datetime)) else 0),)
        else:
            k = (r['in_date'],)
        return k + lkey(r) + (r['id'],)
    rows.sort(key=key)
    want = min(qty, total)
    if P.p(c, 'wm_out_short', wh=wh) == 'none' and want < qty - 1e-9:
        return [], qty
    res, left = [], want
    for r in rows:
        if left <= 1e-9:
            break
        take = min(left, r['avail'])
        res.append((r['location'], r['lot'], K.r4(take)))
        left -= take
    return res, K.r4(qty - want + max(0.0, left))


def pieces(c, material, qty, wh, lot=None):
    """别的模块直接过账时用（委外发料、收回、倒冲）：没指定批次 / 库位就按出库规则分 → [(库位, 批次, 数量)]。
    仓里没有带批次或库位的库存：原样返回一笔。销售预留只影响先后，不拦。真不够时：仓库不允许负库存就报能用多少，允许就把差的记在不带批次的一行上。"""
    from . import guards
    qty = float(qty)
    if not [r for r in S.stock_rows(c, material, wh) if (r['lot'] or r['location']) and (r['qty'] or 0) > 0 and (not lot or r['lot'] == lot)]:
        return [(None, lot, qty)]
    first, left = allocate(c, material, qty, wh, lot=lot)
    got = defaultdict(float)
    for loc, b, q in first:
        got[(loc, b)] += q
    if left > 1e-9:
        for r in sorted(candidates(c, material, wh, lot), key=lambda r: (r['expiry'] or FAR, r['in_date'], r['id'])):
            k = (r['location'], r['lot'])
            take = min(left, r['avail'] - got[k])
            if take > 1e-9:
                got[k] += take
                left -= take
    if left > 1e-6:
        w = db.get(c, 'warehouse', wh)
        if not guards._allow_neg(c, w, K.mat(c, material)):
            raise HTTPException(409, _tr('库存不足：{m} 在 {w} 能用的只有 {h:g}，要出 {q:g}（冻结、待检、过期的不算）', m=K.mat_label(c, material), w=w['code'], h=K.r4(qty - left), q=qty),
                                headers={'X-Gate': 'wm_negative'})
        got[(None, lot)] += left
    return [(loc, b, K.r4(q)) for (loc, b), q in got.items() if q > 1e-9]
