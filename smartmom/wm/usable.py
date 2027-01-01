"""可供库存（合格可用）的统一算法：MRP、主计划 / 可承诺 / 安全库存分析（计划管理）、排产齐套、工单备料汇总、仓储“可用库存”报表都调 usable()。

  可用 = 良品 − 已预留（拣货分配 + 销售预留）
  良品 = 在库 − 待检 − 不良 − 冻结 − 在途（状态库存 wm_stock_state）；质量冻结中的批次（lot_hold）整批不算良品，记在冻结里
  不计入：委外仓（料在供应商手里）、两步调拨的在途虚拟仓 WM-TRANSIT
  仓储参数照常生效（按仓库 / 物料类型）：可用量扣减销售预留、可用量计入待检 / 在途、质量冻结的批次不能出库

so_demand=True：调用方自己把销售订单当需求净算（MRP、主计划、可承诺），给这些订单留的库存（有效销售订单的销售预留、销售发货单的拣货分配）
就不再扣，否则同一张订单会被扣两次。
"""
from collections import defaultdict

import sqlalchemy as sa

from ..schema import TABLES

SO_OPEN = ('confirmed', 'partial', 'credit_hold')     # MRP / 主计划当需求的销售订单状态
KEYS = ('onhand', 'good', 'qc', 'ng', 'frozen', 'held', 'alloc', 'soft', 'transit', 'avail', 'unusable')


def _lot(v):
    return None if v in (None, '') else str(v)


def _params(c):
    """仓储参数（按仓库 / 物料类型取值，同一次计算里缓存）；没装仓储参数时用默认值。"""
    cache = {}
    try:
        from . import params as P
    except Exception:   # noqa: BLE001
        P = None
    dflt = {'wm_avail_soft': True, 'wm_avail_qc': False, 'wm_avail_transit': False, 'wm_block_held': True}

    def on(key, wh=None, mtype=None):
        k = (key, wh, mtype)
        if k not in cache:
            try:
                cache[k] = P.on(c, key, wh=wh, mtype=mtype) if P else dflt[key]
            except Exception:   # noqa: BLE001
                cache[k] = dflt[key]
        return cache[k]
    return on


def usable(c, mids=None, so_demand=False) -> dict:
    """物料 → {onhand 在库（计入的仓库）, good 良品, qc 待检, ng 不良, frozen 冻结（含 held 质量冻结批次）, alloc 拣货分配, soft 销售预留,
    transit 调拨在途, avail 可用, unusable 在库里不可用的 = onhand − avail}。mids 为空 = 全部物料。"""
    st, wt, mt = TABLES['stock'], TABLES['warehouse'], TABLES['material']
    ids = None if mids is None else {int(m) for m in mids if m}
    if ids is not None and not ids:
        return {}
    skip = {r[0] for r in c.execute(sa.select(wt.c.id).where((wt.c.wtype == 'outsource') | (wt.c.code == 'WM-TRANSIT'))).all()}
    q = sa.select(st.c.material, st.c.warehouse, st.c.location, st.c.lot, sa.func.sum(st.c.qty)).group_by(st.c.material, st.c.warehouse, st.c.location, st.c.lot)
    if ids is not None:
        q = q.where(st.c.material.in_(ids))
    rows = [r for r in c.execute(q).all() if r[1] not in skip]
    mats = ids if ids is not None else {r[0] for r in rows}
    mtype = {}
    if mats:
        mtype = {r[0]: r[1] for r in c.execute(sa.select(mt.c.id, mt.c.mtype).where(mt.c.id.in_(mats))).all()}
    on = _params(c)
    # 状态库存：（物料, 仓库, 库位, 批次）→ {待检 / 不良 / 冻结 / 在途}
    states = defaultdict(lambda: defaultdict(float))
    if 'wm_stock_state' in TABLES:
        ss = TABLES['wm_stock_state']
        q = sa.select(ss.c.material, ss.c.warehouse, ss.c.location, ss.c.lot, ss.c.state, ss.c.qty)
        if ids is not None:
            q = q.where(ss.c.material.in_(ids))
        for m, w, loc, lot, s, qty in c.execute(q).all():
            states[(m, w, loc, _lot(lot))][s] += float(qty or 0)
    # 质量冻结中的批次：批次 → 冻结单上的物料（空 = 这个批次号的所有物料）
    held = defaultdict(set)
    if 'lot_hold' in TABLES:
        lh = TABLES['lot_hold']
        for lot, m in c.execute(sa.select(lh.c.lot, lh.c.material).where(lh.c.status == 'hold')).all():
            if lot:
                held[str(lot).strip()].add(m)
    res = {m: dict.fromkeys(KEYS, 0.0) for m in mats}
    for m, w, loc, lot, qty in rows:
        x = res.setdefault(m, dict.fromkeys(KEYS, 0.0))
        q_ = float(qty or 0)
        sv = states.get((m, w, loc, _lot(lot)), {})
        qc, ng, fz, tr = sv.get('qc', 0.0), sv.get('ng', 0.0), sv.get('frozen', 0.0), sv.get('transit', 0.0)
        good = max(min(0.0, q_), q_ - qc - ng - fz - tr)          # 允许负库存的仓库会有负数的行：从合计里抵掉，可用不会比在库还多
        hs = held.get(str(lot).strip()) if lot not in (None, '') else None
        if hs and (None in hs or m in hs) and good > 1e-9 and on('wm_block_held', w, mtype.get(m)):
            x['held'] += good
            fz += good
            good = 0.0
        x['onhand'] += q_
        x['good'] += good
        x['qc'] += qc
        x['ng'] += ng
        x['frozen'] += fz + tr
    # 拣货分配（硬预留）：未完成的按应拣，已拣未发运的按实拣
    if 'wm_pick' in TABLES:
        pt = TABLES['wm_pick']
        q = sa.select(pt.c.material, pt.c.warehouse, pt.c.task_status, pt.c.qty_plan, pt.c.qty_act, pt.c.src_entity).where(
            (pt.c.shipped.isnot(True)) & (pt.c.task_status != 'cancelled'))
        if ids is not None:
            q = q.where(pt.c.material.in_(ids))
        for m, w, ts, qp, qa, src in c.execute(q).all():
            if w in skip or m not in res or (so_demand and src == 'delivery_order'):
                continue
            res[m]['alloc'] += float(qa or 0) if ts == 'done' else max(0.0, float(qp or 0) - float(qa or 0))
    # 销售预留（软预留）
    if 'sd_reserve' in TABLES:
        rt = TABLES['sd_reserve']
        q = sa.select(rt.c.material, rt.c.qty, rt.c.qty_used, rt.c.sales_order).where(rt.c.status == 'active')
        if ids is not None:
            q = q.where(rt.c.material.in_(ids))
        rs = c.execute(q).all()
        open_so = set()
        if so_demand and rs:
            so = TABLES['sales_order']
            sos = {r[3] for r in rs if r[3]}
            if sos:
                open_so = {r[0] for r in c.execute(sa.select(so.c.id).where(so.c.id.in_(sos) & so.c.status.in_(SO_OPEN))).all()}
        for m, qty, used, so_id in rs:
            if so_demand and so_id in open_so:
                continue
            res.setdefault(m, dict.fromkeys(KEYS, 0.0))['soft'] += max(0.0, float(qty or 0) - float(used or 0))
    # 调拨在途（参数“可用量计入在途”开着时才加）
    if 'wm_transit' in TABLES:
        tt = TABLES['wm_transit']
        q = sa.select(tt.c.material, sa.func.sum(tt.c.qty_transit)).where(tt.c.qty_transit > 0).group_by(tt.c.material)
        if ids is not None:
            q = q.where(tt.c.material.in_(ids))
        for m, qty in c.execute(q).all():
            if m in res:
                res[m]['transit'] += float(qty or 0)
    for m, x in res.items():
        mty = mtype.get(m)
        x['reserved'] = x['alloc'] + (x['soft'] if on('wm_avail_soft', None, mty) else 0.0)
        avail = x['good'] - x['reserved']
        x['qc_in_avail'] = on('wm_avail_qc', None, mty)
        if x['qc_in_avail']:
            avail += x['qc']
        if on('wm_avail_transit', None, mty):
            avail += x['transit']
        x['net'] = avail                      # 预留超过良品时为负（可用库存报表照样显示）
        x['avail'] = max(0.0, avail)
        x['onhand'] = max(0.0, x['onhand'])
        x['good'] = max(0.0, x['good'])
        x['unusable'] = max(0.0, x['onhand'] - x['avail'])
        for k in KEYS + ('reserved', 'net'):
            x[k] = round(x[k] + 0.0, 4)
    return res


def avail_of(c, mid, so_demand=False) -> float:
    return (usable(c, [mid], so_demand).get(int(mid)) or {}).get('avail', 0.0) if mid else 0.0


def why_unusable(x) -> str:
    """不可用的构成（给缺料 / 齐套提示用）：待检 3、不良 1、冻结 2、已预留 4。"""
    from ..i18n import _tr
    parts = [(_tr('待检'), 0 if x.get('qc_in_avail') else x.get('qc')), (_tr('不良'), x.get('ng')), (_tr('冻结'), x.get('frozen')), (_tr('已预留'), x.get('reserved'))]
    return _tr('、').join(f'{k} {v:g}' for k, v in parts if (v or 0) > 1e-9)


def note(x) -> str:
    """“库存 120，其中不可用 30（待检 10、冻结 20）”；没有不可用的返回空串。"""
    from ..i18n import _tr
    if not x or (x.get('unusable') or 0) <= 1e-9:
        return ''
    d = why_unusable(x)
    return _tr('库存 {t:g}，其中不可用 {u:g}', t=x['onhand'], u=x['unusable']) + (_tr('（{d}）', d=d) if d else '')
