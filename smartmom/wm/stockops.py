"""库存过账底座（所有库存变动仍走 services/warehouse.move）：

  post(...)        仓储单据的统一过账：move() + 库位精确落点（同仓移库、出库按计划库位扣）+ 状态 / 货主叠加账 + 流水扩展字段（收发类型、调入库位、状态、单据、成本）
  ctx(...)         上下文（状态、货主、收发类型、单据、出库库位计划、初始化…）：别的模块的过账（如内置 ERP 的发货过账）在这个上下文里也按计划库位扣
  状态库存         wm_stock_state：待检 / 不良 / 冻结 / 在途 的数量（良品 = 在库 − 这些）；change_state() 状态转换
  货主库存         wm_stock_owner：寄售 / 客供 / 委外在外（自有 = 在库 − 这些）；change_owner() 货主变更
  refresh()        即时库存字段（stock 扩展：良品 / 待检 / 不良 / 冻结 / 已分配 / 已预留 / 可用 / 效期 / 库龄 / 健康度 / FEFO 顺位 / 金额…）
  before_move / after_move  挂在 move() 的 MOVE_CHECKS / MOVE_AFTER：别的模块的过账也会规整库位、修剪状态账、刷新即时库存、生成上架任务
"""
import contextlib
import contextvars
from collections import defaultdict
from datetime import datetime

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..db import clock
from ..i18n import _tr
from ..schema import TABLES
from . import common as K

CTX = contextvars.ContextVar('wm_ctx', default=None)
NONGOOD = ('qc', 'ng', 'frozen', 'transit')


@contextlib.contextmanager
def ctx(**kw):
    cur = CTX.get() or {}
    tok = CTX.set({**cur, **kw})
    try:
        yield CTX.get()
    finally:
        CTX.reset(tok)


def cur() -> dict:
    return CTX.get() or {}


# 数据采集记下来的出入库（炉次倒冲、AGV 转运、立库入库和发运）：东西已经动过了，账只能跟上，不能拦。
# 拦下来的话整条采集事件会一起回滚，炉次、报工都丢；账面不够就记成负数，由盘点和库存预警去处理。
OBSERVED = ('enable', 'init', 'lock', 'lot', 'held', 'expired', 'nongood', 'neg', 'cap')


def observed():
    return ctx(bypass=OBSERVED)


def _eq(col, v):
    return col.is_(None) if v in (None, '') else col == v


def _norm_lot(lot):
    return None if lot in (None, '') else str(lot)


# ───────────────────────── 库存行（物料 × 仓库 × 批次 × 库位） ─────────────────────────
def stock_rows(c, material, wh, lot=..., loc=...):
    st = TABLES['stock']
    q = sa.select(st).where((st.c.material == material) & (st.c.warehouse == wh))
    if lot is not ...:
        q = q.where(_eq(st.c.lot, _norm_lot(lot)))
    if loc is not ...:
        q = q.where(_eq(st.c.location, loc))
    return [dict(r) for r in c.execute(q.order_by(st.c.id)).mappings()]


def loc_map(c, material, wh, lot) -> dict:
    out = defaultdict(float)
    for r in stock_rows(c, material, wh, lot):
        out[r['location']] += float(r['qty'] or 0)
    return dict(out)


def _set_rows(c, material, wh, lot, target: dict):
    """把（物料, 仓库, 批次）的各库位数量改成 target（总量不变，只修正落点）；同库位多行合并成一行，零行删除。"""
    st = TABLES['stock']
    lot = _norm_lot(lot)
    rows = stock_rows(c, material, wh, lot)
    by_loc = defaultdict(list)
    for r in rows:
        by_loc[r['location']].append(r)
    now = clock.now()
    for loc in set(by_loc) | set(target):
        q = round(float(target.get(loc, 0.0)), 6)
        rs = by_loc.get(loc, [])
        if abs(q) < 1e-9:
            for r in rs:
                c.execute(st.delete().where(st.c.id == r['id']))
            continue
        if rs:
            keep = rs[0]
            if abs(float(keep['qty'] or 0) - q) > 1e-9 or len(rs) > 1:
                c.execute(st.update().where(st.c.id == keep['id']).values(qty=q, updated_at=now))
            for r in rs[1:]:
                c.execute(st.delete().where(st.c.id == r['id']))
        else:
            c.execute(st.insert().values(material=material, warehouse=wh, location=loc, lot=lot, qty=q, created_at=now, updated_at=now))


def _loc_pref(c, wh):
    """没指定库位时从哪儿扣：未定位的（收货暂存）→ 发货区 → 拣货区 → 存储区 → 其他（同类按拣货顺序）。"""
    lt, at = TABLES['location'], TABLES['storage_area']
    areas = {a[0]: a[1] for a in c.execute(sa.select(at.c.id, at.c.atype).where(at.c.warehouse == wh)).all()}
    seq = lt.c.pick_seq if 'pick_seq' in lt.c else sa.literal(0)
    area = lt.c.area if 'area' in lt.c else sa.literal(None)
    rank = {}
    for lid, aid, ps in c.execute(sa.select(lt.c.id, area, seq).where(lt.c.warehouse == wh)).all():
        rank[lid] = ({'ship': 1, 'pick': 2, 'store': 3}.get(areas.get(aid), 4), ps or 0)
    return rank


def consume_plan(c, material, wh, lot, qty, before=None, exclude=()):
    """出库没指定库位：按偏好从现有库位行扣；不够的记在未定位行（负数，允许负库存时）。"""
    before = before if before is not None else loc_map(c, material, wh, lot)
    rank = _loc_pref(c, wh)
    locked = locked_locs(c, wh) | restricted_locs(c, wh)
    order = sorted([l for l, q in before.items() if q > 1e-9 and l not in exclude and l not in locked],
                   key=lambda l: (0, 0) if l is None else rank.get(l, (5, 0)))
    left, plan = float(qty), []
    for l in order:
        if left <= 1e-9:
            break
        take = min(left, before[l])
        plan.append((l, take))
        left -= take
    if left > 1e-9:
        plan.append((None, left))
    return plan


def restricted_locs(c, wh) -> set:
    """主数据里“限制出库”的库位（库位或所在库区勾了）：不往这里推荐上架、不从这里自动分配出库。"""
    lt, at = TABLES['location'], TABLES['storage_area']
    out = set()
    if 'restrict_out' in lt.c:
        out |= {r[0] for r in c.execute(sa.select(lt.c.id).where((lt.c.warehouse == wh) & (lt.c.restrict_out.is_(True)))).all()}
    if 'restrict_out' in at.c and 'area' in lt.c:
        ra = sa.select(at.c.id).where((at.c.warehouse == wh) & (at.c.restrict_out.is_(True)))
        out |= {r[0] for r in c.execute(sa.select(lt.c.id).where(lt.c.area.in_(ra))).all()}
    return out


def locked_locs(c, wh) -> set:
    lt = TABLES['location']
    if 'wm_lock' not in lt.c:
        return set()
    return {r[0] for r in c.execute(sa.select(lt.c.id).where((lt.c.warehouse == wh) & lt.c.wm_lock.in_(('count', 'freeze', 'disabled')))).all()}


def normalize(c, material, wh, lot):
    """别的模块没指定库位的出库可能把某个库位行扣成负数（总量还够）：用其他行冲平（未定位 → 发货区 → 拣货区 → 其他）。"""
    m = loc_map(c, material, wh, lot)
    if len(m) < 2 or not any(q < -1e-9 for q in m.values()):
        return
    total = sum(m.values())
    neg = sum(-q for q in m.values() if q < 0)
    pos = {l: q for l, q in m.items() if q > 1e-9}
    tgt = {l: 0.0 for l in m}
    if total >= -1e-9:
        rank = _loc_pref(c, wh)
        left = neg
        for l in sorted(pos, key=lambda l: (0, 0) if l is None else rank.get(l, (5, 0))):
            take = min(left, pos[l])
            tgt[l] = pos[l] - take
            left -= take
        for l, q in pos.items():
            tgt.setdefault(l, q)
    else:
        key = None if None in m else next(iter(m))
        tgt[key] = total
    _set_rows(c, material, wh, lot, tgt)


# ───────────────────────── 状态库存 / 货主库存叠加账 ─────────────────────────
def _ov_row(c, ent, material, wh, loc, lot, **dims):
    t = TABLES[ent]
    q = sa.select(t).where((t.c.material == material) & (t.c.warehouse == wh) & _eq(t.c.location, loc) & _eq(t.c.lot, _norm_lot(lot)))
    for k, v in dims.items():
        q = q.where(_eq(t.c[k], v))
    r = c.execute(q.limit(1)).mappings().first()
    return dict(r) if r else None


def ov_add(c, material, wh, loc, lot, state, dq, ref=''):
    if state in (None, 'good') or abs(dq) < 1e-12:
        return 0.0
    t = TABLES['wm_stock_state']
    r = _ov_row(c, 'wm_stock_state', material, wh, loc, lot, state=state)
    cur_q = float((r or {}).get('qty') or 0)
    new = max(0.0, cur_q + dq)
    now = clock.now()
    if r:
        if new < 1e-9:
            c.execute(t.delete().where(t.c.id == r['id']))
        else:
            c.execute(t.update().where(t.c.id == r['id']).values(qty=round(new, 6), ref=ref or r['ref'], updated=now, updated_at=now))
    elif new > 1e-9:
        c.execute(t.insert().values(material=material, warehouse=wh, location=loc, lot=_norm_lot(lot), state=state, qty=round(new, 6), ref=ref, updated=now,
                                    created_at=now, updated_at=now))
    return new - cur_q


def states_at(c, material, wh, loc=..., lot=...) -> dict:
    t = TABLES['wm_stock_state']
    q = sa.select(t.c.state, sa.func.sum(t.c.qty)).where((t.c.material == material) & (t.c.warehouse == wh))
    if loc is not ...:
        q = q.where(_eq(t.c.location, loc))
    if lot is not ...:
        q = q.where(_eq(t.c.lot, _norm_lot(lot)))
    return {s: float(v or 0) for s, v in c.execute(q.group_by(t.c.state)).all()}


def good_at(c, material, wh, loc=..., lot=...) -> float:
    rows = stock_rows(c, material, wh, lot if lot is not ... else ..., loc if loc is not ... else ...)
    on = sum(float(r['qty'] or 0) for r in rows)
    return on - sum(states_at(c, material, wh, loc, lot).values())


def trim(c, material, wh, lot):
    """状态 / 货主叠加账不能超过库位行的在库数（别的模块扣了库存之后）：多的按 冻结 → 不良 → 待检 依次扣回。"""
    m = loc_map(c, material, wh, lot)
    for ent, dim in (('wm_stock_state', 'state'), ('wm_stock_owner', 'owner_type')):
        t = TABLES[ent]
        rows = [dict(r) for r in c.execute(sa.select(t).where((t.c.material == material) & (t.c.warehouse == wh) & _eq(t.c.lot, _norm_lot(lot)))).mappings()]
        by = defaultdict(list)
        for r in rows:
            by[r['location']].append(r)
        for loc, rs in by.items():
            room = max(0.0, m.get(loc, 0.0))
            tot = sum(float(r['qty'] or 0) for r in rs)
            if tot <= room + 1e-9:
                continue
            over = tot - room
            order = {'frozen': 0, 'ng': 1, 'qc': 2, 'transit': 3, 'consign': 0, 'customer': 1, 'outsource': 2}
            for r in sorted(rs, key=lambda x: order.get(x[dim], 9)):
                if over <= 1e-9:
                    break
                take = min(over, float(r['qty'] or 0))
                left = float(r['qty'] or 0) - take
                over -= take
                if left < 1e-9:
                    c.execute(t.delete().where(t.c.id == r['id']))
                else:
                    c.execute(t.update().where(t.c.id == r['id']).values(qty=round(left, 6), updated_at=clock.now()))


def own_add(c, material, wh, loc, lot, owner_type, owner, dq, owner_name='', ref=''):
    if owner_type in (None, '', 'own') or abs(dq) < 1e-12:
        return
    t = TABLES['wm_stock_owner']
    r = _ov_row(c, 'wm_stock_owner', material, wh, loc, lot, owner_type=owner_type, owner=owner or None)
    new = max(0.0, float((r or {}).get('qty') or 0) + dq)
    now = clock.now()
    if r:
        if new < 1e-9:
            c.execute(t.delete().where(t.c.id == r['id']))
        else:
            c.execute(t.update().where(t.c.id == r['id']).values(qty=round(new, 6), ref=ref or r['ref'], updated=now, updated_at=now))
    elif new > 1e-9:
        c.execute(t.insert().values(material=material, warehouse=wh, location=loc, lot=_norm_lot(lot), owner_type=owner_type, owner=owner or None,
                                    owner_name=owner_name or None, qty=round(new, 6), ref=ref, updated=now, created_at=now, updated_at=now))


def owners_at(c, material, wh, loc=..., lot=...) -> dict:
    t = TABLES['wm_stock_owner']
    q = sa.select(t.c.owner_type, t.c.owner, sa.func.sum(t.c.qty)).where((t.c.material == material) & (t.c.warehouse == wh))
    if loc is not ...:
        q = q.where(_eq(t.c.location, loc))
    if lot is not ...:
        q = q.where(_eq(t.c.lot, _norm_lot(lot)))
    return {(a, b): float(v or 0) for a, b, v in c.execute(q.group_by(t.c.owner_type, t.c.owner)).all()}


def log_state(c, material, wh, loc, lot, dim, a, b, qty, ref, who):
    db.insert(c, 'wm_state_log', {'time': clock.now(), 'material': material, 'warehouse': wh, 'location': loc, 'lot': _norm_lot(lot), 'dim': dim,
                                  'from_v': a, 'to_v': b, 'qty': qty, 'ref': ref, 'who': who}, raw=True)


def change_state(c, material, wh, loc, lot, from_s, to_s, qty, ref='', who=''):
    """状态转换（不改在库数）：from_s 的数量够才转。"""
    qty = float(qty)
    if from_s == to_s or qty <= 0:
        return
    lot = _norm_lot(lot)
    rows = stock_rows(c, material, wh, lot, loc)
    on = sum(float(r['qty'] or 0) for r in rows)
    st = states_at(c, material, wh, loc, lot)
    have = on - sum(st.values()) if from_s == 'good' else st.get(from_s, 0.0)
    if have < qty - 1e-6:
        raise HTTPException(409, _tr('{m} 批次 {lot} 在 {loc}“{s}”只有 {h:g}，不能转换 {q:g}', m=K.mat_label(c, material), lot=lot or '-',
                                     loc=K.code_of(c, 'location', loc) or K.wh_label(c, wh), s=_tr(_state_label(from_s)), h=have, q=qty))
    if to_s != 'good' and to_s != from_s:
        room = on - sum(v for k, v in st.items() if k != from_s) - (0 if from_s == 'good' else st.get(from_s, 0))
        if from_s == 'good' and room < qty - 1e-6:
            raise HTTPException(409, _tr('良品不够转换'))
    ov_add(c, material, wh, loc, lot, from_s, -qty, ref)
    ov_add(c, material, wh, loc, lot, to_s, qty, ref)
    log_state(c, material, wh, loc, lot, 'state', from_s, to_s, qty, ref, who)
    refresh(c, material, wh)


def change_owner(c, material, wh, loc, lot, from_t, from_o, to_t, to_o, qty, ref='', who='', to_name=''):
    qty = float(qty)
    lot = _norm_lot(lot)
    on = sum(float(r['qty'] or 0) for r in stock_rows(c, material, wh, lot, loc))
    ow = owners_at(c, material, wh, loc, lot)
    have = on - sum(ow.values()) if from_t in (None, '', 'own') else ow.get((from_t, from_o or None), 0.0)
    if have < qty - 1e-6:
        raise HTTPException(409, _tr('{m} 批次 {lot}：原货主的库存只有 {h:g}，不能变更 {q:g}', m=K.mat_label(c, material), lot=lot or '-', h=have, q=qty))
    own_add(c, material, wh, loc, lot, from_t, from_o, -qty, ref=ref)
    own_add(c, material, wh, loc, lot, to_t, to_o, qty, owner_name=to_name, ref=ref)
    log_state(c, material, wh, loc, lot, 'owner', f"{from_t or 'own'}:{from_o or ''}", f"{to_t or 'own'}:{to_o or ''}", qty, ref, who)
    refresh(c, material, wh)


def _state_label(s):
    from ..schema_wm import STATE
    return STATE.get(s, s or '')


# ───────────────────────── 统一过账 ─────────────────────────
def post(c, ttype, material, qty, wh, *, to_wh=None, lot=None, loc=None, to_loc=None, ref='', who='', reason='', state='good', to_state=None,
         owner_type=None, owner=None, owner_name='', rd=None, doc=None, cost=None, plan=None, **extra):
    """仓储单据过账，返回流水 id。ttype：in / out / transfer / adjust（数量带符号）；transfer 不给 to_wh = 同仓移库（to_loc 必填）。
    出库 / 调出没指定库位时按 plan [(库位, 数量)] 或按偏好自动选库位。state：这笔库存的状态（入库进待检、报废扣不良…）。"""
    from ..services.warehouse import move
    qty = float(qty)
    lot = _norm_lot(lot)
    if ttype != 'adjust' and qty <= 1e-12:
        raise HTTPException(400, _tr('数量要大于 0'))
    if ttype == 'transfer' and to_wh is None:
        to_wh = wh
    state = state or 'good'
    before = loc_map(c, material, wh, lot)
    tgt = dict(before)
    used = []
    if ttype in ('out', 'transfer') or (ttype == 'adjust' and qty < 0):
        q = qty if ttype != 'adjust' else -qty
        if loc is not None:
            used = [(loc, q)]
        elif plan:
            used = [(l, float(x)) for l, x in plan]
        else:
            used = consume_plan(c, material, wh, lot, q, before)
        for l, x in used:
            tgt[l] = tgt.get(l, 0.0) - x
    elif ttype in ('in', 'adjust'):
        tgt[loc] = tgt.get(loc, 0.0) + qty
    tgt2 = None
    if ttype == 'transfer':
        if to_wh == wh:
            tgt[to_loc] = tgt.get(to_loc, 0.0) + qty
        else:
            tgt2 = loc_map(c, material, to_wh, lot)
            tgt2[to_loc] = tgt2.get(to_loc, 0.0) + qty
    with ctx(exact=True, state=state, rd=rd, doc=doc, init=extra.get('init') or cur().get('init'), bypass=extra.get('bypass') or cur().get('bypass') or ()):
        tid = move(c, ttype, material, qty, wh, to_wh=to_wh if ttype == 'transfer' else None, lot=lot, ref=ref, who=who or _tr('系统'), reason=reason,
                   loc=loc if loc is not None else (used[0][0] if len(used) == 1 else None))
    _set_rows(c, material, wh, lot, tgt)
    if tgt2 is not None:
        _set_rows(c, material, to_wh, lot, tgt2)
    # 状态 / 货主叠加账
    ts = to_state or state
    if ttype == 'in' or (ttype == 'adjust' and qty > 0):
        ov_add(c, material, wh, loc, lot, state, qty, ref)
        own_add(c, material, wh, loc, lot, owner_type, owner, qty, owner_name, ref)
    else:
        for l, x in used:
            ov_add(c, material, wh, l, lot, state, -x, ref)
            if owner_type not in (None, '', 'own'):
                own_add(c, material, wh, l, lot, owner_type, owner, -x, ref=ref)
        if ttype == 'transfer':
            ov_add(c, material, to_wh, to_loc, lot, ts, qty, ref)
            own_add(c, material, to_wh, to_loc, lot, owner_type, owner, qty, owner_name, ref)
    trim(c, material, wh, lot)
    if tid:
        uc = cost if cost not in (None, '') else K.unit_cost(c, material)
        vals = {'wm_rd': rd_id(c, rd) if rd else classify(c, reason), 'wm_to_loc': to_loc if ttype == 'transfer' else None, 'wm_state': state,
                'wm_doc': (doc or (None, None))[0], 'wm_doc_id': (doc or (None, None))[1], 'wm_cost': K.r4(uc), 'wm_amount': K.r2(abs(qty) * float(uc or 0)),
                'wm_owner_type': owner_type or 'own'}
        c.execute(TABLES['stock_txn'].update().where(TABLES['stock_txn'].c.id == tid).values(**vals))
    refresh(c, material, wh)
    if ttype == 'transfer' and to_wh != wh:
        refresh(c, material, to_wh)
    if not extra.get('no_putaway') and not cur().get('no_putaway'):
        from . import tasks
        x = {'rd': rd, 'state': state, 'doc': doc, 'ref': ref}
        if ttype == 'in' and loc is None:
            tasks.on_inbound(c, material, qty, wh, lot, tid, x)
        elif ttype == 'transfer' and to_wh != wh and to_loc is None:
            tasks.on_inbound(c, material, qty, to_wh, lot, tid, {**x, 'state': ts})
    return tid


# ───────────────────────── 收发类型 ─────────────────────────
_RD = {}


def rd_id(c, code):
    if not code:
        return None
    if code in _RD:
        return _RD[code]
    r = db.get(c, 'wm_rd_type', code=code)
    if r:
        _RD[code] = r['id']
    return r['id'] if r else None


_CLS: dict = {}


def classify(c, reason) -> int | None:
    """别的模块的出入库记录按原因文字归到收发类型：内置类型按消息 id 识别（任一界面语言写的都认），自定义类型按“流水原因匹配”词。"""
    if not reason:
        return None
    text = str(reason)
    if text in _CLS:
        return _CLS[text]
    from ..i18n import matches
    from .presets import RD_MATCH
    hit = None
    for code, msgids in RD_MATCH.items():
        if any(matches(text, m) for m in msgids):
            hit = rd_id(c, code)
            break
    if hit is None:
        t = TABLES['wm_rd_type']
        for rid, words in c.execute(sa.select(t.c.id, t.c.match).where(t.c.enabled.isnot(False) & t.c.match.isnot(None)).order_by(t.c.id)).all():
            if any(w.strip() and w.strip() in text for w in (words or '').split(',')):
                hit = rid
                break
    if hit is not None and len(_CLS) < 2000:
        _CLS[text] = hit
    return hit


# ───────────────────────── move() 钩子 ─────────────────────────
def before_move(c, ttype, material, qty, wh, to_wh, lot, loc):
    x = cur()
    if x.get('exact'):
        return
    plan = x.get('plan')
    key = (material, wh, _norm_lot(lot))
    if plan and key in plan:
        x.setdefault('_snap', {})[key] = loc_map(c, material, wh, lot)


def after_move(c, ttype, material, qty, wh, to_wh, lot, loc, tid):
    x = cur()
    if x.get('exact'):
        return
    lot_ = _norm_lot(lot)
    key = (material, wh, lot_)
    snap = (x.get('_snap') or {}).pop(key, None)
    plan = (x.get('plan') or {}).get(key)
    if snap is not None and plan and ttype in ('out', 'transfer'):
        tgt = dict(snap)
        left = float(qty)
        while left > 1e-9 and plan:
            l, q = plan[0]
            take = min(left, q)
            tgt[l] = tgt.get(l, 0.0) - take
            left -= take
            if q - take <= 1e-9:
                plan.pop(0)
            else:
                plan[0] = (l, q - take)
        if left > 1e-9:
            tgt[None] = tgt.get(None, 0.0) - left
        if ttype == 'transfer' and to_wh == wh:
            tgt[None] = tgt.get(None, 0.0) + float(qty)
        _set_rows(c, material, wh, lot_, tgt)
    else:
        normalize(c, material, wh, lot_)
        if ttype == 'transfer' and to_wh and to_wh != wh:
            normalize(c, material, to_wh, lot_)
    st = x.get('state')
    if ttype == 'in' and st and st != 'good':
        ov_add(c, material, wh, loc, lot_, st, float(qty))
    trim(c, material, wh, lot_)
    if tid:
        vals = {'wm_rd': rd_id(c, x.get('rd')) if x.get('rd') else classify(c, reason_of(c, tid)), 'wm_state': st or 'good'}
        if x.get('doc'):
            vals.update({'wm_doc': x['doc'][0], 'wm_doc_id': x['doc'][1]})
        try:
            uc = K.unit_cost(c, material)
            vals.update({'wm_cost': K.r4(uc), 'wm_amount': K.r2(abs(float(qty)) * uc)})
        except Exception:   # noqa: BLE001
            pass
        c.execute(TABLES['stock_txn'].update().where(TABLES['stock_txn'].c.id == tid).values(**vals))
    refresh(c, material, wh)
    if ttype == 'transfer' and to_wh and to_wh != wh:
        refresh(c, material, to_wh)
    if not x.get('no_putaway'):
        from . import tasks
        if ttype == 'in' and loc is None:
            tasks.on_inbound(c, material, float(qty), wh, lot_, tid, x)
        elif ttype == 'transfer' and to_wh and to_wh != wh:
            tasks.on_inbound(c, material, float(qty), to_wh, lot_, tid, x)


def reason_of(c, tid):
    t = TABLES['stock_txn']
    return c.execute(sa.select(t.c.reason).where(t.c.id == tid)).scalar()


# ───────────────────────── 即时库存字段 ─────────────────────────
def _lot_info(c, material, lot):
    if not lot:
        return {}
    r = db.get(c, 'mat_lot', lot=lot, material=material) or db.get(c, 'mat_lot', lot=lot)
    return r or {}


def policy(c, material, wh=None) -> dict:
    """物料仓储策略（物料 × 库存组织）：仓库所属库存组织的优先，没有就任意一条启用的。"""
    t = TABLES['wm_mat_policy']
    rows = [dict(r) for r in c.execute(sa.select(t).where((t.c.material == material) & (t.c.enabled.isnot(False)))).mappings()]
    if not rows:
        return {}
    org = None
    if wh:
        w = db.get(c, 'warehouse', wh) or {}
        org = w.get('inv_org')
    for r in rows:
        if org and r['inv_org'] == org:
            return r
    return rows[0]


def warn_days(c, material, wh=None) -> int:
    from . import params as P
    pol = policy(c, material, wh)
    m = K.mat(c, material)
    return int(pol.get('warn_days') or m.get('expiry_warn_days') or P.pi(c, 'wm_alert_exp_days', wh=wh, mtype=m.get('mtype')))


def alloc_map(c, material, wh) -> dict:
    """拣货分配锁定：（库位, 批次）→ 数量（未完成的按应拣，已拣未发运的按实拣）。"""
    t = TABLES['wm_pick']
    out = defaultdict(float)
    q = sa.select(t.c.task_status, t.c.sug_loc, t.c.act_loc, t.c.lot, t.c.qty_plan, t.c.qty_act, t.c.work_mode, t.c.to_loc).where(
        (t.c.material == material) & (t.c.warehouse == wh) & (t.c.shipped.isnot(True)) & (t.c.task_status != 'cancelled'))
    for st, sl, al, lot, qp, qa, wm, tl in c.execute(q).all():
        if st == 'done':
            loc = tl if wm == 'deduct' and tl else (al or sl)
            out[(loc, _norm_lot(lot))] += float(qa or 0)
        else:
            out[(sl, _norm_lot(lot))] += max(0.0, float(qp or 0) - float(qa or 0))
    return out


def refresh(c, material, wh):
    """刷新（物料, 仓库）所有库存行的即时库存字段。"""
    st = TABLES['stock']
    if 'wm_good' not in st.c or not material or not wh:
        return
    rows = stock_rows(c, material, wh)
    if not rows:
        return
    from . import params as P
    m = K.mat(c, material)
    today = K.today()
    ov = defaultdict(lambda: defaultdict(float))
    for r in c.execute(sa.select(TABLES['wm_stock_state']).where((TABLES['wm_stock_state'].c.material == material)
                                                                    & (TABLES['wm_stock_state'].c.warehouse == wh))).mappings():
        ov[(r['location'], r['lot'])][r['state']] += float(r['qty'] or 0)
    ow = {}
    for r in c.execute(sa.select(TABLES['wm_stock_owner']).where((TABLES['wm_stock_owner'].c.material == material)
                                                                    & (TABLES['wm_stock_owner'].c.warehouse == wh))).mappings():
        ow.setdefault((r['location'], r['lot']), (r['owner_type'], r['owner_name'] or r['owner']))
    alloc = alloc_map(c, material, wh)
    reserve_left = K.reserved(c, material, wh) if P.on(c, 'wm_avail_soft', wh=wh, mtype=m.get('mtype')) else 0.0
    tt = TABLES['stock_txn']
    io = {}
    def _mn(a, b):
        return a if b is None else b if a is None else min(a, b)

    def _mx(a, b):
        return a if b is None else b if a is None else max(a, b)
    for lot, ttype, tmin, tmax in c.execute(sa.select(tt.c.lot, tt.c.ttype, sa.func.min(tt.c.time), sa.func.max(tt.c.time)).where(
            (tt.c.material == material) & ((tt.c.warehouse == wh) | (tt.c.to_warehouse == wh))).group_by(tt.c.lot, tt.c.ttype)).all():
        d = io.setdefault(lot, {})
        if ttype in ('in', 'transfer', 'adjust'):
            d['first_in'], d['last_in'] = _mn(d.get('first_in'), tmin), _mx(d.get('last_in'), tmax)
        if ttype in ('out', 'transfer'):
            d['last_out'] = _mx(d.get('last_out'), tmax)
    pol = policy(c, material, wh)
    wdays = warn_days(c, material, wh)
    stale_days = P.pi(c, 'wm_alert_stale_days', wh=wh, mtype=m.get('mtype'))
    block_exp = P.on(c, 'wm_block_expired', wh=wh, mtype=m.get('mtype'))
    locked = locked_locs(c, wh)
    total_all = float(c.execute(sa.select(sa.func.coalesce(sa.func.sum(st.c.qty), 0)).where(st.c.material == material)).scalar() or 0)
    safety, mx = float(m.get('safety_stock') or 0), float(m.get('max_stock') or 0)
    uc = K.unit_cost(c, material)
    infos = {}
    for r in rows:
        if r['lot'] not in infos:
            infos[r['lot']] = _lot_info(c, material, r['lot'])
    # FEFO 顺位：有效期早的先（没有效期按入库日期）
    def fkey(r):
        li = infos.get(r['lot']) or {}
        e = li.get('expiry')
        fi = (io.get(r['lot']) or {}).get('first_in')
        return (e or datetime(2999, 1, 1).date(), fi or datetime(2999, 1, 1), r['id'])
    order = sorted(rows, key=fkey)
    rank = {r['id']: i + 1 for i, r in enumerate(order)}
    now = clock.now()
    for r in order:
        key = (r['location'], r['lot'])
        q = float(r['qty'] or 0)
        sv = ov.get(key, {})
        qc, ng, fz = sv.get('qc', 0.0), sv.get('ng', 0.0), sv.get('frozen', 0.0) + sv.get('transit', 0.0)
        good = max(0.0, q - qc - ng - fz)
        al = alloc.get(key, 0.0)
        res = min(max(0.0, good - al), reserve_left)
        reserve_left -= res
        li = infos.get(r['lot']) or {}
        exp = li.get('expiry')
        left = (exp - today).days if exp else None
        d = io.get(r['lot']) or {}
        fi, li_in, lo = d.get('first_in'), d.get('last_in'), d.get('last_out')
        age = (today - fi.date()).days if fi else (today - r['created_at'].date()).days if r.get('created_at') else 0
        idle = (today - (lo or fi).date()).days if (lo or fi) else age
        if left is not None and left <= wdays:
            health = 'near'
        elif idle >= stale_days and q > 0:
            health = 'stale'
        elif safety and total_all < safety:
            health = 'low'
        elif mx and total_all > mx:
            health = 'over'
        else:
            health = 'ok'
        avail = max(0.0, good - al - res)
        can = avail > 1e-9 and r['location'] not in locked and not (block_exp and left is not None and left < 0)
        state = 'good' if good > 1e-9 else ('qc' if qc else 'ng' if ng else 'frozen' if fz else 'good')
        o = ow.get(key)
        vals = {'wm_good': K.r4(good), 'wm_qc': K.r4(qc), 'wm_ng': K.r4(ng), 'wm_frozen': K.r4(fz), 'wm_alloc': K.r4(al), 'wm_reserved': K.r4(res),
                'wm_avail': K.r4(avail), 'wm_state': state, 'wm_mfg': li.get('mfg_date'), 'wm_expiry': exp, 'wm_days_left': left, 'wm_health': health,
                'wm_safety': safety or None, 'wm_max': mx or None, 'wm_age': age, 'wm_last_in': li_in.date() if li_in else None,
                'wm_last_out': lo.date() if lo else None, 'wm_cost': K.r4(uc), 'wm_amount': K.r2(q * uc),
                'wm_owner_type': o[0] if o else 'own', 'wm_owner': o[1] if o else None, 'wm_abc': m.get('abc') or pol.get('abc'),
                'wm_sup_lot': li.get('supplier'), 'wm_lot_level': pol.get('lot_level') or ('must' if m.get('lot_ctrl') else 'optional'),
                'wm_in_date': fi.date() if fi else None, 'wm_fefo': rank[r['id']], 'wm_can_issue': bool(can),
                'wm_area': K.loc_area(c, r['location']) if r['location'] else None, 'wm_at': now}
        c.execute(st.update().where(st.c.id == r['id']).values(**vals))


def refresh_all(c, limit=None):
    st = TABLES['stock']
    pairs = c.execute(sa.select(st.c.material, st.c.warehouse).distinct()).all()
    for i, (m, w) in enumerate(pairs):
        if limit and i >= limit:
            break
        refresh(c, m, w)
    return len(pairs)
