"""仓储：出入库过账、库存、盘点、零件流转带来的库存变化、AGV 任务。"""
from functools import lru_cache

from .. import i18n as _i18n
from ..i18n import _tr
import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException

from .. import db
from ..auth import current_user, require_write
from ..crud import GUARDS, SAVE_HOOKS, attach_labels, out
from ..db import clock
from ..schema import TABLES


def _stock_add(c, material, wh, qty, lot=None, loc=None):
    st = TABLES['stock']
    cond = (st.c.material == material) & (st.c.warehouse == wh) & ((st.c.lot == lot) if lot else st.c.lot.is_(None))
    if loc:
        cond = cond & (st.c.location == loc)
    r = c.execute(sa.select(st).where(cond).limit(1)).mappings().first()
    now = clock.now()
    if r:
        c.execute(st.update().where(st.c.id == r['id']).values(qty=(r['qty'] or 0) + qty, updated_at=now))
    else:
        c.execute(st.insert().values(material=material, warehouse=wh, location=loc, lot=lot, qty=qty, created_at=now, updated_at=now))


MOVE_GUARDS: list = []        # fn(conn, 类型, 仓库, 库位)：出入库前的检查（可抛 HTTPException 拦下），如主数据中心的"库区 / 库位限制出库"（smartmom/mdm/facility.py）
MOVE_CHECKS: list = []        # fn(conn, 类型, 物料, 数量, 仓库, 调入仓库, 批次, 库位)：同上，带物料 / 数量 / 批次（仓储覆盖：负库存、冻结 / 过期批次、非良品、盘点冻结、仓库未启用）
MOVE_AFTER: list = []         # fn(conn, 类型, 物料, 数量, 仓库, 调入仓库, 批次, 库位, 流水 id | None)：库存更新之后（同一事务；仓储覆盖：库位落点、状态库存、即时库存、上架任务）


def move(c, ttype, material, qty, wh, to_wh=None, lot=None, ref='', who='系统', reason='', loc=None, txn=True):
    """记一笔出入库并更新库存。返回出入库记录 id（txn=False 时 None）。"""
    for g in MOVE_GUARDS:
        g(c, ttype, wh, loc)
    for g in MOVE_CHECKS:
        g(c, ttype, material, qty, wh, to_wh, lot, loc)
    if ttype == 'in':
        _stock_add(c, material, wh, qty, lot, loc)
    elif ttype == 'out':
        _stock_add(c, material, wh, -qty, lot, loc)
    elif ttype == 'transfer':
        _stock_add(c, material, wh, -qty, lot, loc)
        _stock_add(c, material, to_wh, qty, lot)
    elif ttype == 'adjust':
        _stock_add(c, material, wh, qty, lot, loc)
    tid = None
    if txn:
        tid = db.insert(c, 'stock_txn', {'ttype': ttype, 'material': material, 'qty': qty, 'warehouse': wh, 'to_warehouse': to_wh, 'lot': lot, 'ref_doc': ref,
                                         'employee': who, 'time': clock.now(), 'reason': reason, 'location': loc}, raw=True)
    for h in MOVE_AFTER:
        h(c, ttype, material, qty, wh, to_wh, lot, loc, tid)
    return tid


def move_parts(c, ttype, material, qty, wh, lot=None, **kw) -> list:
    """出库 / 调出，没指定批次时按仓储的出库规则分到批次和库位（wm/strategy.pieces），每个批次一笔流水。返回 [(数量, 批次)]。仓储没启用时和 move 一样。"""
    from ..wm import guards, strategy
    ps = strategy.pieces(c, material, qty, wh, lot) if guards.check in MOVE_CHECKS else [(None, lot, qty)]
    for loc, b, q in ps:
        move(c, ttype, material, q, wh, lot=b, loc=loc, **kw)
    return [(q, b) for _loc, b, q in ps]


# 手工新增的出入库记录（通用接口、审批通过后新建）：新建时过账一次，之后修改不再过账。
# 以前挂在 after_save 上，靠原因里的“[已过账]”前缀判断过没过账：英文界面写进去的是译文前缀（[Posted]），系统生成的流水根本没有前缀，
# 改一次原因就重复过账一次。现在挂在 SAVE_HOOKS 上只认“新建”；前缀照旧写，只用于显示。
# 冻结批次闸门（services/gates.py）还在 after_save 上，先于这里执行。
_POSTED = '[已过账]'


@lru_cache(maxsize=1)
def posted_marks() -> tuple:
    """“已过账”标记在各界面语言下的写法（不带结尾空格）。"""
    marks = {_POSTED}
    try:
        v = _i18n._lookup(_POSTED + ' ', 'en')
    except Exception:
        v = None
    if v and v.strip():
        marks.add(v.strip())
    return tuple(marks)


def strip_posted(reason) -> str:
    """去掉原因前面的“已过账”标记（不管是哪种界面语言写的）。"""
    s = reason or ''
    for m in posted_marks():
        if s.startswith(m):
            return s[len(m):].lstrip(' ')
    return s


def _post_new_txn(c, entity, rid, user, op):
    if entity != 'stock_txn' or op != 'create':
        return
    t = db.get(c, 'stock_txn', rid)
    move(c, t['ttype'], t['material'], t['qty'] or 0, t['warehouse'], t['to_warehouse'], t['lot'], txn=False, loc=t['location'])
    u = user or {}
    db.update(c, 'stock_txn', rid, {'reason': _tr('[已过账] ') + strip_posted(t['reason']), 'employee': t['employee'] or u.get('name') or u.get('username') or _tr('系统'),
                                    'time': t['time'] or clock.now()}, raw=True)


if _post_new_txn not in SAVE_HOOKS:
    SAVE_HOOKS.insert(0, _post_new_txn)


# 库存余额和出入库流水只能一起变：通用接口不能单改一边，否则余额和流水对不上。
_TXN_FIXED = ('ttype', 'material', 'qty', 'warehouse', 'to_warehouse', 'lot', 'location')
_STOCK_FIXED = ('material', 'warehouse', 'location', 'lot', 'qty')


def _same(a, b) -> bool:
    if a in (None, '') and b in (None, ''):
        return True
    try:
        return abs(float(a) - float(b)) < 1e-9
    except (TypeError, ValueError):
        return str(a) == str(b)


def _changes(body, row, fields) -> bool:
    return any(k in (body or {}) and not _same(body[k], row.get(k)) for k in fields)


def _ledger_guard(entity, op, body, user, row=None):
    if row is None:
        return None
    if entity == 'stock_txn':
        if op == 'delete':
            raise HTTPException(409, _tr('出入库记录已过账，不能删除。记错了请再记一笔反向的出入库，或做库存调整'))
        if op == 'update' and _changes(body, row, _TXN_FIXED):
            raise HTTPException(409, _tr('出入库记录已过账，类型、物料、数量、仓库、库位和批次不能再改。记错了请再记一笔反向的出入库，或做库存调整'))
    elif entity == 'stock':
        if op == 'update' and _changes(body, row, _STOCK_FIXED):
            raise HTTPException(409, _tr('库存数量只能通过出入库、库存调整或盘点改变，不能直接修改'))
        if op == 'delete' and abs(float(row.get('qty') or 0)) > 1e-9:
            raise HTTPException(409, _tr('库存不为零，不能删除。请先通过出入库、库存调整或盘点把它调到零'))
    return None


if _ledger_guard not in GUARDS:
    GUARDS.append(_ledger_guard)


def _wh(c, wtype):
    r = next(iter(db.rows(c, 'warehouse', order=TABLES['warehouse'].c.id, limit=1, wtype=wtype)), None)          # 同类型有几个仓库时取最早建的（PostgreSQL 不排序时顺序会变）
    return r['id'] if r else None


def _blank_material(c, product):
    """成品对应的毛坯物料：BOM 里类型为半成品的子件。"""
    bt, mt = TABLES['bom'], TABLES['material']
    r = c.execute(sa.select(bt.c.component).join(mt, mt.c.id == bt.c.component).where((bt.c.product == product) & (mt.c.mtype == 'semi'))).scalar()
    return r or product


def on_part_move(c, part, ev, ts):
    if not part.get('product'):
        return
    from ..wm import stockops
    with stockops.observed():
        _part_move(c, part, ev)


def _part_move(c, part, ev):
    if ev == 'to_raw_store':
        wh = _wh(c, 'blank')
        if wh:
            move(c, 'in', _blank_material(c, part['product']), 1, wh, ref=part['sn'], who='AGV', reason=_tr('毛坯转储'))
    elif ev == 'stored':
        wh = _wh(c, 'fg')
        if wh:
            move(c, 'in', part['product'], 1, wh, ref=part['sn'], who=_tr('立库'), reason=_tr('成品入库'), lot=part.get('heat'))
    elif ev == 'shipped':
        wh = _wh(c, 'fg')
        if wh:
            move(c, 'out', part['product'], 1, wh, ref=part['sn'], who=_tr('立库'), reason=_tr('发运'), lot=part.get('heat'))


def device_stocked(c, wo) -> float:
    """工单的零件被立库入库事件（零件 stored → 上面的 _part_move）直接记进成品库存的数量：入库流水 物料 = 工单产品、关联单据 = 这张工单的零件码。
    这些件已经在库存里了：生成生产入库单 / 生产入库送检 / 生产入库过账 / 入库申请 / 关单策略都要扣掉，不然同一批件入两遍库。
    没有成品库（立库没入账）或人工报工的工单是 0。"""
    if not wo or not wo.get('product') or not wo.get('id'):
        return 0.0
    st, pt = TABLES['stock_txn'], TABLES['part']
    sns = sa.select(pt.c.sn).where(pt.c.work_order == wo['id'])
    q = sa.select(sa.func.coalesce(sa.func.sum(st.c.qty), 0)).where((st.c.ttype == 'in') & (st.c.material == wo['product']) & st.c.ref_doc.in_(sns))
    return float(c.execute(q).scalar() or 0)


def on_agv_delivery(c, agv, dest, ts):
    """同一台 AGV 同一时刻送达的零件算一趟任务。"""
    t = TABLES['agv_task']
    r = c.execute(sa.select(t.c.id).where((t.c.agv == agv) & (t.c.end == ts))).scalar()
    if r:
        c.execute(t.update().where(t.c.id == r).values(load=t.c.load + 1))
    else:
        names = {'cnc_in': _tr('机加线边库'), 'raw': _tr('毛坯暂存'), 'fg': _tr('成品待入库'), 'asrs': _tr('立库入口'), 'store': _tr('毛坯库')}
        c.execute(t.insert().values(agv=agv, task=_tr('送料到{get}', get=names.get(dest, dest)), src=_tr('毛坯暂存'), dst=names.get(dest, dest), load=1, end=ts,
                                    state='完成', created_at=ts, updated_at=ts))


router = APIRouter()


@router.get('/api/warehouse/overview')
def overview(user=Depends(current_user)):
    """按 物料 × 仓库 的在库数；avail = 这个物料的合格可用（wm/usable.py，所有计入的仓库合计），low = 合格可用低于安全库存（首页“低于安全库存”也看它）。"""
    from ..wm.usable import usable
    st, mt = TABLES['stock'], TABLES['material']
    with db.engine.connect() as c:
        rows = [dict(r) for r in c.execute(sa.select(st.c.material, st.c.warehouse, sa.func.sum(st.c.qty).label('qty')).group_by(st.c.material, st.c.warehouse)).mappings()]
        attach_labels(c, 'stock', rows)
        mats = {m['id']: m for m in db.rows(c, 'material')}
        ux = usable(c, {r['material'] for r in rows if r['material']})
        for r in rows:
            m = mats.get(r['material'], {})
            r['safety'] = m.get('safety_stock')
            r['unit'] = m.get('unit')
            r['avail'] = (ux.get(r['material']) or {}).get('avail', 0.0)
            r['low'] = bool(m.get('safety_stock') and r['avail'] < m['safety_stock'])
    return out(rows)


@router.post('/api/warehouse/count')
def count(body: dict = Body(...), user=Depends(current_user)):
    """盘点：{warehouse, lines:[{material, actual}]} → 差异生成调整单。"""
    require_write(user, 'stock_txn', 'create')
    st = TABLES['stock']
    n = 0
    with db.engine.begin() as c:
        wh = int(body['warehouse'])
        for ln in body.get('lines', []):
            m = int(ln['material'])
            cur = c.execute(sa.select(sa.func.coalesce(sa.func.sum(st.c.qty), 0)).where((st.c.material == m) & (st.c.warehouse == wh))).scalar()
            diff = float(ln['actual']) - float(cur)
            if abs(diff) > 1e-9:
                move(c, 'adjust', m, diff, wh, who=user['name'] or user['username'], reason=_tr('盘点：账面 {cur:g}，实盘 {float:g}', cur=cur, float=float(ln["actual"])))
                n += 1
    return {'ok': True, 'adjusted': n}
