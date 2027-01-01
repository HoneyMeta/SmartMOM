"""作业任务（作业层：来源指向已有单据，完成时调 move() 记账并回写来源单据，不另建平行的收货 / 发货单）：

  收货作业 wm_rcv_task   来源：采购收货（到货通知）/ 委外回货 / 销售退货 / 生产入库 / 其他入库的草稿或已审单 → 扫码清点、批次录入、挂起 → 完成后过账来源单
  上架任务 wm_putaway    没指定库位的入库（任何模块）按上架策略推荐库位 → 派工 / 下发搬运 → 确认（同仓移库到实际库位）
  波次 wm_wave           销售发货单 / 其他出库 / 委外发料 / 退供应商 合波次 → 释放：按出库策略分配并锁定库存 → 拣货任务
  拣货任务 wm_pick       实拣、短拣、补拣、边拣边扣（移到发货区）、复核
  发货作业 wm_ship_task  复核 → 装箱称重（计费重量）→ 发运登记 → 按实拣库位 / 批次过账来源单据（内置 ERP 发货过账也按计划库位扣）
  补货 wm_replen_rule / wm_replen   拣货位低于下限补到上限（整箱取整），存储位 → 拣货位
"""
import math
from collections import defaultdict
from datetime import timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import crud, db, perms
from ..crud import action
from ..i18n import _tr
from ..schema import BY_NAME, TABLES
from . import common as K, params as P, stockops as S, strategy

# ───────────────────────── 收货作业 ─────────────────────────
SRC_IN = {
    'purchase_receipt': {'type': 'purchase', 'line': 'receipt_line', 'fk': 'purchase_receipt', 'open': ('status', ('draft',)), 'post': 'post'},
    'os_receipt': {'type': 'outsource', 'line': 'os_receipt_line', 'fk': 'receipt', 'open': ('status', ('draft',)), 'post': 'post'},
    'sales_return': {'type': 'sales_return', 'line': 'return_line', 'fk': 'sales_return', 'open': ('status', ('draft',)), 'post': 'wm_judge'},
    'wm_prod_in': {'type': 'prod', 'line': 'wm_prod_in_line', 'fk': 'doc', 'open': ('status', ('approved',)), 'post': 'post'},
    'wm_misc_in': {'type': 'misc', 'line': 'wm_misc_in_line', 'fk': 'doc', 'open': ('status', ('approved',)), 'post': 'post'},
}


def _src_open(ent, h):
    f, ok = SRC_IN[ent]['open']
    if h.get(f) not in ok:
        return False
    return ent not in ('wm_prod_in', 'wm_misc_in') or h.get('exec_status') in (None, 'todo')


def _partner(c, ent, h):
    if ent == 'purchase_receipt':
        return K.code_of(c, 'supplier', h.get('supplier')) or ''
    if ent == 'sales_return':
        return K.code_of(c, 'customer', h.get('customer')) or ''
    if ent == 'os_receipt':
        return h.get('supplier') or ''
    if ent == 'wm_prod_in':
        return K.code_of(c, 'work_order', h.get('work_order'))
    return h.get('from_unit') or ''


def _need_qc(c, ent, h, ln, m, wh):
    if ent == 'purchase_receipt':
        it = {}
        try:
            from ..erp import core
            it = core.supplier_item(c, h['supplier'], ln['material']) or {}
        except Exception:   # noqa: BLE001
            pass
        return not it.get('iqc_exempt')
    if ent == 'os_receipt':
        return True
    mode = P.p(c, 'wm_flow_qc', wh=wh, doc=ent)
    if mode == 'skip':
        return False
    if mode == 'force':
        return True
    return ent == 'sales_return' or m.get('insp_mode') in ('sample', 'full') and ent == 'wm_prod_in'


def gen_rcv(c, ent, rid, user=None):
    """为来源单据没有收货待办的明细生成待办。"""
    cfg = SRC_IN[ent]
    h = db.get(c, ent, rid)
    if not h or not _src_open(ent, h):
        return 0
    wh = h.get('warehouse')
    if not P.on(c, 'wm_flow_rcv', wh=wh, doc=ent):
        return 0
    t = TABLES['wm_rcv_task']
    have = {r[0] for r in c.execute(sa.select(t.c.src_line).where((t.c.src_entity == ent) & (t.c.src_id == rid) & (t.c.task_status != 'cancelled'))).all()}
    n = 0
    for ln in K.lines(c, cfg['line'], cfg['fk'], rid):
        if ln['id'] in have or not ln.get('material'):
            continue
        m = K.mat(c, ln['material'])
        lwh = ln.get('warehouse') or wh
        q = float(ln.get('qty') or 0)
        db.insert(c, 'wm_rcv_task', {'task_status': 'todo', 'src_type': cfg['type'], 'src_entity': ent, 'src_id': rid, 'src_line': ln['id'], 'src_code': h.get('code'),
                                     'partner': _partner(c, ent, h)[:190], 'arrive_at': K.now(), 'warehouse': lwh, 'material': m['id'], 'unit': m.get('unit'),
                                     'abc': m.get('abc'), 'stage': 'arrive', 'stage_note': _tr('待扫码清点'), 'qty_notice': q, 'qty_scan': 0, 'lot': ln.get('lot'),
                                     'need_qc': _need_qc(c, ent, h, ln, m, lwh), 'in_state': 'good', 'unit_cost': ln.get('price') or ln.get('unit_cost'),
                                     'rd_type': cfg['type'], 'inv_org': (db.get(c, 'warehouse', lwh) or {}).get('inv_org') if lwh else None})
        n += 1
    return n


def gen_all_rcv(c, limit=200):
    """后台 / 工具：扫描打开的来源单据补收货待办；来源已直接过账（不经收货作业）的待办关掉。"""
    n = 0
    for ent, cfg in SRC_IN.items():
        f, ok = cfg['open']
        t = TABLES[ent]
        if not P.on(c, 'wm_flow_rcv_auto'):
            break
        for h in db.rows(c, ent, t.c[f].in_(ok), order=t.c.id.desc(), limit=limit):
            n += gen_rcv(c, ent, h['id'])
    rt = TABLES['wm_rcv_task']
    for tk in db.rows(c, 'wm_rcv_task', rt.c.task_status.in_(('todo', 'doing', 'hold')), limit=500):
        h = db.get(c, tk['src_entity'], tk['src_id']) if tk.get('src_entity') in SRC_IN else None
        if h is None or not _src_open(tk['src_entity'], h):
            db.update(c, 'wm_rcv_task', tk['id'], {'task_status': 'cancelled', 'stage_note': _tr('来源单据已直接过账 / 作废，待办关闭')}, raw=True)
    return n


def _barcode_material(c, code):
    b = db.get(c, 'wm_barcode', code=str(code).strip())
    if b and b.get('active') is not False:
        if b.get('material'):
            return b['material'], b
        m = db.get(c, 'material', code=b.get('biz_code'))
        if m:
            return m['id'], b
    m = db.get(c, 'material', code=str(code).strip())
    if m:
        return m['id'], None
    if 'barcode' in TABLES['material'].c:
        m = db.get(c, 'material', barcode=str(code).strip())
        if m:
            return m['id'], None
    return None, None


@action('wm_rcv_task', 'scan')
def _rcv_scan(c, t, body, user):
    if body.get('reset'):          # 点错了：这一行从头再点（数量、批次、序列号回到清点之前）
        ln = db.get(c, SRC_IN[t['src_entity']]['line'], t['src_line']) or {}
        vals = {'qty_scan': 0, 'lot': ln.get('lot'), 'lot_ok': bool(ln.get('lot')), 'mfg_date': None, 'sns': None, 'task_status': 'todo', 'started_at': None, 'stage': 'arrive',
                'stage_note': _tr('待扫码清点')}
        _rcv_diff(t, vals)
        db.update(c, 'wm_rcv_task', t['id'], vals, raw=True)
        return {'msg': _tr('已清零，请重新清点')}
    q = K.num(body.get('qty'), 1)
    K.need(q > 0, _tr('扫码数量要大于 0'))
    if body.get('barcode'):
        mid, b = _barcode_material(c, body['barcode'])
        K.need(mid == t['material'], _tr('条码 {b} 不是这件货（{m}）', b=body['barcode'], m=K.mat_label(c, t['material'])), 409)
        if b and b.get('btype') == 'lot' and not body.get('lot'):
            body['lot'] = b.get('content') or b.get('code')
    vals = {'qty_scan': K.r4(float(t['qty_scan'] or 0) + q), 'task_status': 'doing', 'stage': 'count', 'stage_note': _tr('清点中'), 'worker': t.get('worker') or K.who(user)}
    if not t.get('started_at'):
        vals['started_at'] = K.now()
    if body.get('lot'):
        vals['lot'] = str(body['lot']).strip()
        K.need(vals['lot'] == t.get('lot') or not t.get('lot') or float(t['qty_scan'] or 0) <= 1e-9,          # 不然整行都会改成后扫的批次
               _tr('这一行已经按批次 {a} 清点了 {s:g}，一行只能记一个批次。两个批次一起到货：先完成这一行，剩下的再收一次。批次录错了：勾选“重新清点”，从头再点',
                   a=t.get('lot'), s=float(t['qty_scan'] or 0)), 409)
    if body.get('mfg_date'):
        vals['mfg_date'] = K.as_date(body['mfg_date'])
    if body.get('sns'):
        old = K.split_sns(t.get('sns'))
        vals['sns'] = '\n'.join(old + [x for x in K.split_sns(body['sns']) if x not in old])
    vals['lot_ok'] = bool(vals.get('lot') or t.get('lot'))
    _rcv_diff(t, vals)
    db.update(c, 'wm_rcv_task', t['id'], vals, raw=True)
    return {'msg': _tr('已扫 {s:g} / {n:g}', s=vals['qty_scan'], n=float(t['qty_notice'] or 0))}


def _rcv_diff(t, vals):
    s = float(vals.get('qty_scan', t.get('qty_scan')) or 0)
    n = float(t.get('qty_notice') or 0)
    vals['qty_diff'] = K.r4(s - n)
    vals['diff_pct'] = K.r2((s - n) / n * 100) if n else 0
    vals['amount'] = K.r2(s * float(t.get('unit_cost') or 0))


@action('wm_rcv_task', 'hold')
def _rcv_hold(c, t, body, user):
    K.need(body.get('reason'), _tr('请填挂起原因'))
    db.update(c, 'wm_rcv_task', t['id'], {'task_status': 'hold', 'hold_reason': body['reason'], 'stage_note': _tr('异常挂起：{r}', r=body['reason'])}, raw=True)
    return {'msg': _tr('已挂起')}


def _resume(ent):
    def fn(c, t, body, user):
        db.update(c, ent, t['id'], {'task_status': 'doing' if (t.get('qty_scan') or t.get('qty_act') or t.get('started_at')) else 'todo', 'hold_reason': None}, raw=True)
        return {'msg': _tr('已恢复作业')}
    return fn


for _e in ('wm_rcv_task', 'wm_putaway', 'wm_pick', 'wm_replen', 'wm_ship_task'):
    crud.ACTIONS[(_e, 'resume')] = _resume(_e)


def _hold(ent):
    def fn(c, t, body, user):
        K.need(body.get('reason'), _tr('请填挂起原因'))
        db.update(c, ent, t['id'], {'task_status': 'hold', 'hold_reason': body['reason']}, raw=True)
        return {'msg': _tr('已挂起')}
    return fn


for _e in ('wm_putaway', 'wm_pick', 'wm_replen', 'wm_ship_task'):
    crud.ACTIONS[(_e, 'hold')] = _hold(_e)


@action('wm_rcv_task', 'finish')
def _rcv_finish(c, t, body, user):
    s, n = float(t['qty_scan'] or 0), float(t['qty_notice'] or 0)
    m = K.mat(c, t['material'])
    K.need(s > 0, _tr('还没扫码清点'))
    tol = P.pf(c, 'wm_rcv_tol', wh=t.get('warehouse'), mtype=m.get('mtype'))
    if n and abs(s - n) / n * 100 > tol + 1e-9 and not body.get('accept_diff'):
        raise HTTPException(409, _tr('扫码 {s:g} 和通知 {n:g} 差异 {p:.1f}% 超过容差 {t:g}%：挂起处理，或确认按实收数量收货', s=s, n=n, p=abs(s - n) / n * 100, t=tol),
                            headers={'X-Gate': 'wm_rcv_diff'})
    if m.get('lot_ctrl') and not t.get('lot') and P.p(c, 'wm_lot_strict', wh=t.get('warehouse'), mtype=m.get('mtype')) == 'material':
        raise HTTPException(409, _tr('{m} 启用了批次管理，先录入批次', m=K.mat_label(c, m['id'])))
    _rcv_sns(c, t, m, s)
    now = K.now()
    dur = (now - t['started_at']).total_seconds() / 60 if t.get('started_at') else None
    db.update(c, 'wm_rcv_task', t['id'], {'task_status': 'done', 'done_at': now, 'dur_min': K.r2(dur) if dur is not None else None,
                                          'stage': 'qc' if t.get('need_qc') else 'putaway', 'stage_note': _tr('待检验判定') if t.get('need_qc') else _tr('待上架')},
              raw=True)
    msg = _tr('收货完成：{s:g}', s=s)
    ent, sid = t['src_entity'], t['src_id']
    rt = TABLES['wm_rcv_task']
    left = c.execute(sa.select(sa.func.count()).select_from(rt).where((rt.c.src_entity == ent) & (rt.c.src_id == sid) & rt.c.task_status.in_(('todo', 'doing', 'hold')))).scalar()
    if not left:
        msg += ' · ' + _finish_source(c, ent, sid, user)
    return {'msg': msg}


def _rcv_sns(c, t, m, qty):
    """序列号个数在完成这一行时就核对：等整张单过账才发现，前面的行已经完成，改不了了。"""
    from . import serial
    md = serial.mode(c, t['src_entity']) if serial.active(c, m, t.get('warehouse')) else 'none'
    if md not in ('must', 'optional'):
        return
    sns = K.split_sns(t.get('sns'))
    if not sns and (md == 'optional' or t['src_entity'] == 'wm_prod_in'):          # 可选；生产入库没录时按规则生成
        return
    n = (db.get(c, SRC_IN[t['src_entity']]['line'], t['src_line']) or {}).get('seq') or ''
    K.need(sns, _tr('{m} 要录序列号（序列号控制：必录），第 {n} 行数量 {q:g}', m=K.mat_label(c, m['id']), n=n, q=qty), 409)
    K.need(serial._count_ok(sns, qty, md == 'must'), _tr('第 {n} 行序列号 {k} 个，和数量 {q:g} 不一致', n=n, k=len(sns), q=qty), 409)


def _finish_source(c, ent, sid, user):
    """来源单据的待办都完成：按实收数量 / 批次 / 序列号回写来源明细，再执行来源单据的收货过账动作。"""
    cfg = SRC_IN[ent]
    h = db.get(c, ent, sid)
    if not h or not _src_open(ent, h):
        return _tr('来源单据已处理')
    lt = TABLES[cfg['line']]
    rt = TABLES['wm_rcv_task']
    from .. import docflow
    for tk in db.rows(c, 'wm_rcv_task', rt.c.src_entity == ent, rt.c.src_id == sid, rt.c.task_status == 'done'):
        ln = db.get(c, cfg['line'], tk['src_line'])
        upd = {'qty': tk['qty_scan']}
        if tk.get('lot'):
            upd['lot'] = tk['lot']
        if tk.get('sns'):
            if 'wm_sns' in lt.c:
                upd['wm_sns'] = tk['sns']
            elif 'sns' in lt.c:
                upd['sns'] = tk['sns']
        if tk.get('mfg_date') and 'mfg_date' in lt.c:
            upd['mfg_date'] = tk['mfg_date']
        c.execute(lt.update().where(lt.c.id == tk['src_line']).values(**upd))
        if ln and float(upd['qty'] or 0) < float(ln.get('qty') or 0) - 1e-9:          # 少收的部分还能再转收货
            docflow.sync_qty(c, cfg['line'], ln['id'])
        if tk.get('lot') and tk.get('mfg_date'):
            from .docs import upsert_lot
            upsert_lot(c, tk['material'], tk['lot'], tk['mfg_date'], None, shelf_days=K.mat(c, tk['material']).get('shelf_days'))
    try:
        from ..erp import core
        if ent in core.DOCS:
            core.recalc(c, ent, sid)
    except Exception:   # noqa: BLE001
        pass
    act = cfg['post']
    if ent == 'sales_return':
        need = any(tk.get('need_qc') for tk in db.rows(c, 'wm_rcv_task', rt.c.src_entity == ent, rt.c.src_id == sid))
        act = 'wm_inspect' if need else 'wm_judge'
    if (ent, act) not in crud.ACTIONS:
        return _tr('来源单据没有收货动作')
    if user is not None:
        perms.check(user, perms.entity_perm(ent, act))
    res = crud.run_action(c, ent, db.get(c, ent, sid), act, {'result': 'ok'} if act == 'wm_judge' else {}, user) or {}
    return _tr('来源单据 {code}：{m}', code=h.get('code'), m=res.get('msg') or _tr('已过账'))


@action('wm_rcv_task', 'to_putaway')
def _rcv_to_putaway(c, t, body, user):
    pt = TABLES['wm_putaway']
    rows = db.rows(c, 'wm_putaway', pt.c.src_code == t['src_code'], pt.c.material == t['material'])
    if not rows:
        n = sweep_putaway(c, t['warehouse'], t['material'])
        rows = db.rows(c, 'wm_putaway', pt.c.src_code == t['src_code'], pt.c.material == t['material']) or db.rows(
            c, 'wm_putaway', pt.c.material == t['material'], pt.c.warehouse == t['warehouse'], pt.c.task_status == 'todo')
        K.need(rows or n, _tr('库存还没入账（检验判定 / 来源单过账后才生成上架任务），或仓库没启用库位管理'), 409)
    codes = ','.join(r['code'] for r in rows)
    db.update(c, 'wm_rcv_task', t['id'], {'putaway_codes': codes[:190]}, raw=True)
    return {'msg': _tr('上架任务：{c}', c=codes), 'url': '/e/wm_putaway?f_material=' + str(t['material'])}


# ───────────────────────── 上架任务 ─────────────────────────
def _loc_mgmt(c, wh):
    w = db.get(c, 'warehouse', wh) or {}
    if w.get('loc_mgmt') is False or w.get('code') == 'WM-TRANSIT':
        return False
    org = db.get(c, 'plant', w['inv_org']) if w.get('inv_org') else None
    if org is not None and org.get('wm_loc_on') is False:
        return False
    lt = TABLES['location']
    return bool(c.execute(sa.select(lt.c.id).where(lt.c.warehouse == wh).limit(1)).first())


def _rd_code(c, x, tid):
    if x.get('rd'):
        return x['rd']
    t = TABLES['stock_txn']
    r = c.execute(sa.select(t.c.wm_rd, t.c.reason).where(t.c.id == tid)).first() if tid else None
    rid = (r[0] if r else None) or (S.classify(c, r[1]) if r else None)
    rd = db.get(c, 'wm_rd_type', rid) if rid else None
    return (rd or {}).get('code')


def on_inbound(c, material, qty, wh, lot, tid, x):
    """没指定库位的入库：生成（或合并到）上架任务。"""
    if qty <= 1e-9 or not wh:
        return
    if not P.on(c, 'wm_pa_auto', wh=wh) or not P.on(c, 'wm_flow_putaway', wh=wh, doc=(x.get('doc') or (None,))[0]) or not _loc_mgmt(c, wh):
        return
    rd = _rd_code(c, x, tid)
    if rd not in P.plist(c, 'wm_pa_src', wh=wh):
        return
    t = TABLES['stock_txn']
    ref = x.get('ref') or (c.execute(sa.select(t.c.ref_doc).where(t.c.id == tid)).scalar() if tid else '') or ''
    state = x.get('state') or 'good'
    pt = TABLES['wm_putaway']
    cond = (pt.c.warehouse == wh) & (pt.c.material == material) & S._eq(pt.c.lot, lot) & (pt.c.task_status == 'todo') & (pt.c.src_code == ref) & (pt.c.state == state)
    r = c.execute(sa.select(pt).where(cond).limit(1)).mappings().first()
    if r:
        db.update(c, 'wm_putaway', r['id'], {'qty': K.r4(float(r['qty'] or 0) + qty)}, raw=True)
        return r['id']
    loc, area, sname, basis = strategy.recommend(c, material, qty, wh, lot, state)
    m = K.mat(c, material)
    uc = K.unit_cost(c, material)
    dev = 'device' if P.on(c, 'wm_pa_device', wh=wh) and loc and db.get(c, 'wm_point_map', location=loc, status='on') else 'manual'
    return db.insert(c, 'wm_putaway', {'task_status': 'todo', 'src_type': _tr(_rd_label(c, rd)), 'src_code': ref, 'txn': tid, 'rcv_at': K.now(), 'material': material,
                                       'unit': m.get('unit'), 'abc': m.get('abc'), 'lot': lot, 'state': state, 'mode': dev, 'warehouse': wh, 'sug_area': area, 'sug_loc': loc,
                                       'strategy': sname, 'basis': basis[:190] if basis else None, 'qty': K.r4(qty), 'qty_done': 0, 'unit_cost': K.r4(uc),
                                       'amount': K.r2(qty * uc), 'inv_org': (db.get(c, 'warehouse', wh) or {}).get('inv_org')})


def _rd_label(c, code):
    r = db.get(c, 'wm_rd_type', code=code) if code else None
    return (r or {}).get('name') or code or ''


def sweep_putaway(c, wh=None, material=None):
    """没有上架任务的未定位库存补任务（老数据 / 别的途径进来的）。"""
    st = TABLES['stock']
    q = sa.select(st).where(st.c.location.is_(None) & (st.c.qty > 0))
    if wh:
        q = q.where(st.c.warehouse == wh)
    if material:
        q = q.where(st.c.material == material)
    pt = TABLES['wm_putaway']
    n = 0
    for r in c.execute(q.limit(300)).mappings():
        if not _loc_mgmt(c, r['warehouse']):
            continue
        open_q = float(c.execute(sa.select(sa.func.coalesce(sa.func.sum(pt.c.qty - sa.func.coalesce(pt.c.qty_done, 0)), 0)).where(
            (pt.c.warehouse == r['warehouse']) & (pt.c.material == r['material']) & S._eq(pt.c.lot, r['lot']) & pt.c.task_status.in_(('todo', 'doing', 'hold')))).scalar() or 0)
        left = float(r['qty']) - open_q
        if left > 1e-9:
            st_ = 'qc' if S.states_at(c, r['material'], r['warehouse'], None, r['lot']).get('qc') else 'good'
            loc, area, sname, basis = strategy.recommend(c, r['material'], left, r['warehouse'], r['lot'], st_)
            m = K.mat(c, r['material'])
            db.insert(c, 'wm_putaway', {'task_status': 'todo', 'src_type': _tr('未定位库存'), 'src_code': '', 'rcv_at': K.now(), 'material': r['material'], 'unit': m.get('unit'),
                                        'lot': r['lot'], 'state': st_, 'mode': 'manual', 'warehouse': r['warehouse'], 'sug_area': area, 'sug_loc': loc, 'strategy': sname,
                                        'basis': basis[:190] if basis else None, 'qty': K.r4(left), 'qty_done': 0})
            n += 1
    return n


@action('wm_putaway', 'dispatch')
def _pa_dispatch(c, t, body, user):
    db.update(c, 'wm_putaway', t['id'], {'worker': body.get('worker') or K.who(user), 'dispatched_at': K.now(), 'task_status': 'doing'}, raw=True)
    return {'msg': _tr('已派工给 {w}', w=body.get('worker') or K.who(user))}


@action('wm_putaway', 'recommend')
def _pa_recommend(c, t, body, user):
    loc, area, sname, basis = strategy.recommend(c, t['material'], float(t['qty']) - float(t['qty_done'] or 0), t['warehouse'], t.get('lot'), t.get('state') or 'good',
                                                 exclude=(t['sug_loc'],) if body.get('other') else ())
    db.update(c, 'wm_putaway', t['id'], {'sug_loc': loc, 'sug_area': area, 'strategy': sname, 'basis': (basis or '')[:190]}, raw=True)
    return {'msg': _tr('建议库位：{l}（{b}）', l=K.code_of(c, 'location', loc) or '—', b=basis)}


def putaway_confirm(c, t, loc, qty, reason, user, mode='manual'):
    left = float(t['qty']) - float(t['qty_done'] or 0)
    q = left if qty in (None, '') else float(qty)
    K.need(0 < q <= left + 1e-9, _tr('确认数量要在 0 和未上架数量 {l:g} 之间', l=left))
    K.need(loc, _tr('没有建议库位，请指定实际库位'))
    l = db.get(c, 'location', loc) or {}
    K.need(l.get('warehouse') in (None, t['warehouse']), _tr('库位 {l} 不在这个仓库', l=l.get('code')))
    diff = bool(t.get('sug_loc') and loc != t['sug_loc'])
    if diff:
        pol = P.p(c, 'wm_pa_diff', wh=t['warehouse'])
        K.need(pol != 'deny', _tr('上架策略不允许放到建议以外的库位'), 409)
        K.need(pol != 'reason' or reason, _tr('实际库位和建议库位不一致，请填差异原因'))
    S.post(c, 'transfer', t['material'], q, t['warehouse'], lot=t.get('lot'), loc=t.get('tmp_loc'), to_loc=loc, ref=t['code'], who=K.who(user),
           reason=_tr('上架 {s}', s=t.get('src_code') or ''), state=t.get('state') or 'good', rd='putaway', doc=('wm_putaway', t['id']))
    done = K.r4(float(t['qty_done'] or 0) + q)
    vals = {'qty_done': done, 'act_loc': loc, 'act_area': l.get('area'), 'loc_diff': diff or bool(t.get('loc_diff')), 'confirm_mode': mode, 'worker': t.get('worker') or K.who(user)}
    if reason:
        vals['diff_reason'] = reason
    if done >= float(t['qty']) - 1e-9:
        now = K.now()
        vals.update({'task_status': 'done', 'done_at': now, 'dur_min': K.r2((now - (t.get('dispatched_at') or t.get('rcv_at') or now)).total_seconds() / 60)})
    else:
        vals['task_status'] = 'doing'
    db.update(c, 'wm_putaway', t['id'], vals, raw=True)
    return q


@action('wm_putaway', 'confirm')
def _pa_confirm(c, t, body, user):
    loc = t.get('sug_loc')
    if body.get('loc'):
        l = K.loc_by_code(c, t['warehouse'], body['loc'])
        K.need(l, _tr('没有库位 {l}', l=body['loc']))
        loc = l['id']
    q = putaway_confirm(c, t, loc, body.get('qty'), body.get('reason'), user, 'scan' if body.get('loc') else 'manual')
    return {'msg': _tr('已上架 {q:g} 到 {l}', q=q, l=K.code_of(c, 'location', loc))}


@action('wm_putaway', 'cancel')
def _pa_cancel(c, t, body, user):
    db.update(c, 'wm_putaway', t['id'], {'task_status': 'cancelled'}, raw=True)
    return {'msg': _tr('已取消（库存留在未定位）')}


# ───────────────────────── 出库来源（波次） ─────────────────────────
SRC_OUT = {
    'delivery_order': {'line': 'delivery_line', 'fk': 'delivery_order', 'open': ('status', ('draft',)), 'post': 'post', 'wh': 'warehouse', 'label': '销售发货'},
    'wm_misc_out': {'line': 'wm_misc_out_line', 'fk': 'doc', 'open': ('status', ('approved',)), 'post': 'post', 'wh': 'warehouse', 'label': '其他出库'},
    'os_issue': {'line': 'os_issue_line', 'fk': 'issue', 'open': ('status', ('approved',)), 'post': 'post', 'wh': 'warehouse', 'label': '委外发料'},
    'supplier_return': {'line': 'supplier_return_line', 'fk': 'supplier_return', 'open': ('status', ('draft',)), 'post': 'ship', 'wh': 'warehouse', 'label': '退供应商'},
}


def _out_open(ent, h):
    f, ok = SRC_OUT[ent]['open']
    if h.get(f) not in ok:
        return False
    if ent == 'wm_misc_out' and h.get('exec_status') not in (None, 'todo'):
        return False
    if ent == 'supplier_return' and h.get('kind') != 'stock':
        return False
    return True


def _customer(c, ent, h):
    if ent == 'delivery_order':
        cu = db.get(c, 'customer', h.get('customer')) or {}
        return cu.get('short_name') or cu.get('name') or ''
    if ent == 'supplier_return':
        return K.code_of(c, 'supplier', h.get('supplier'))
    if ent == 'os_issue':
        return h.get('supplier') or ''
    return h.get('receiver') or h.get('purpose') or ''


def picks_of(c, ent, rid, done_only=True):
    t = TABLES['wm_pick']
    conds = [t.c.src_entity == ent, t.c.src_id == rid, t.c.shipped.isnot(True)]
    conds.append(t.c.task_status == 'done' if done_only else t.c.task_status != 'cancelled')
    return db.rows(c, 'wm_pick', *conds)


@action('wm_wave', 'add_docs')
def _wave_add(c, w, body, user):
    ent = body.get('entity') or 'delivery_order'
    K.need(ent in SRC_OUT, _tr('不支持的出库单据类型'))
    codes = K.split_sns(body.get('codes'))
    K.need(codes, _tr('请填单号'))
    n = 0
    for code in codes:
        h = db.get(c, ent, code=code)
        K.need(h, _tr('没有单据 {c}', c=code))
        n += add_doc(c, w, ent, h)
    refresh_wave(c, w['id'])
    return {'msg': _tr('已加入 {n} 张出库单', n=n)}


def add_doc(c, w, ent, h):
    cfg = SRC_OUT[ent]
    K.need(_out_open(ent, h), _tr('{c} 当前状态不能组波次', c=h.get('code')), 409)
    wh = h.get(cfg['wh'])
    K.need(not wh or wh == w['warehouse'], _tr('{c} 的仓库和波次的出库仓库不一致', c=h.get('code')), 409)
    wl = TABLES['wm_wave_line']
    wt = TABLES['wm_wave']
    dup = c.execute(sa.select(wt.c.code).select_from(wl.join(wt, wt.c.id == wl.c.wave)).where(
        (wl.c.src_entity == ent) & (wl.c.src_id == h['id']) & wt.c.wave_status.in_(('draft', 'released', 'picking')))).first()
    K.need(not dup, _tr('{c} 已在波次 {w} 里', c=h.get('code'), w=dup[0] if dup else ''), 409)
    seq = int(c.execute(sa.select(sa.func.coalesce(sa.func.max(wl.c.seq), 0)).where(wl.c.wave == w['id'])).scalar() or 0)
    cust = _customer(c, ent, h)
    n = 0
    for ln in K.lines(c, cfg['line'], cfg['fk'], h['id']):
        if not ln.get('material') or float(ln.get('qty') or 0) <= 0:
            continue
        seq += 10
        db.insert(c, 'wm_wave_line', {'wave': w['id'], 'seq': seq, 'src_entity': ent, 'src_id': h['id'], 'src_code': h.get('code'), 'src_line': ln['id'],
                                      'customer': cust[:190], 'material': ln['material'], 'qty': ln['qty'], 'lot': ln.get('lot'), 'qty_alloc': 0, 'qty_short': 0,
                                      'qty_picked': 0, 'qty_shipped': 0}, raw=True)
        n += 1
    if ent == 'delivery_order':
        db.update(c, 'delivery_order', h['id'], {'wm_wave': w['id']}, raw=True)
    elif ent == 'wm_misc_out':
        db.update(c, 'wm_misc_out', h['id'], {'wave': w['id']}, raw=True)
    return 1 if n else 0


def refresh_wave(c, wid):
    w = db.get(c, 'wm_wave', wid)
    ls = K.lines(c, 'wm_wave_line', 'wave', wid)
    pt = TABLES['wm_pick']
    picks = db.rows(c, 'wm_pick', pt.c.wave == wid, pt.c.task_status != 'cancelled')
    docs = sorted({(x['src_entity'], x['src_code']) for x in ls})
    done = [p for p in picks if p['task_status'] == 'done']
    vals = {'doc_n': len({(x['src_entity'], x['src_id']) for x in ls}), 'line_n': len(ls), 'qty': K.r4(sum(float(x['qty'] or 0) for x in ls)),
            'cust_n': len({x['customer'] for x in ls if x.get('customer')}), 'docs_text': ','.join(x[1] for x in docs)[:190],
            'short_n': sum(1 for x in ls if float(x.get('qty_short') or 0) > 1e-9), 'task_n': len(picks), 'task_done': len(done),
            'progress': K.r2(len(done) / len(picks) * 100) if picks else 0}
    if w['wave_status'] in ('released', 'picking'):
        if picks and all(p['task_status'] == 'done' and p.get('shipped') for p in picks):
            vals['wave_status'] = 'done'
        elif any(p['task_status'] in ('doing', 'done') for p in picks):
            vals['wave_status'] = 'picking'
    if ls and w['wave_status'] != 'draft':
        al = sum(float(x.get('qty_alloc') or 0) for x in ls)
        tot = sum(float(x['qty'] or 0) for x in ls)
        vals['alloc'] = 'full' if al >= tot - 1e-9 else 'short' if al <= 1e-9 else 'partial'
    db.update(c, 'wm_wave', wid, vals, raw=True)


@action('wm_wave', 'release')
def _wave_release(c, w, body, user):
    ls = K.lines(c, 'wm_wave_line', 'wave', w['id'])
    K.need(ls, _tr('波次里还没有出库单'))
    mode = P.p(c, 'wm_out_mode', wh=w['warehouse'])
    wl = TABLES['wm_wave_line']
    n = short = 0
    for x in ls:
        src = db.get(c, x['src_entity'], x['src_id']) or {}
        K.need(_out_open(x['src_entity'], src), _tr('{c} 状态已变，不能释放', c=x['src_code']), 409)
        so = src.get('sales_order') if x['src_entity'] == 'delivery_order' else None
        alloc, sh = strategy.allocate(c, x['material'], float(x['qty']), w['warehouse'], lot=x.get('lot'), rule=src.get('pick_rule'), exclude_so=so)
        for loc, lot, q in alloc:
            m = K.mat(c, x['material'])
            li = S._lot_info(c, x['material'], lot)
            db.insert(c, 'wm_pick', {'task_status': 'todo', 'wave': w['id'], 'src_entity': x['src_entity'], 'src_id': x['src_id'], 'src_code': x['src_code'],
                                     'src_line': x['src_line'], 'wave_line': x['id'], 'customer': x.get('customer'), 'material': x['material'], 'unit': m.get('unit'),
                                     'abc': m.get('abc'), 'lot': lot, 'expiry': li.get('expiry'), 'state': 'good', 'mode': 'manual', 'warehouse': w['warehouse'],
                                     'sug_loc': loc, 'sug_area': K.loc_area(c, loc), 'strategy': _tr(P.ISSUE.get(strategy.issue_rule(c, x['material'], w['warehouse'], src.get('pick_rule')), '')),
                                     'work_mode': mode, 'mode_basis': _tr(P.PARAMS['wm_out_mode'][5][mode]), 'qty_plan': q, 'qty_act': 0, 'check_result': 'pending',
                                     'unit_cost': K.r4(K.unit_cost(c, x['material'])), 'inv_org': w.get('inv_org')})
            n += 1
        c.execute(wl.update().where(wl.c.id == x['id']).values(qty_alloc=K.r4(float(x['qty']) - sh), qty_short=K.r4(sh)))
        if sh > 1e-9:
            short += 1
    db.update(c, 'wm_wave', w['id'], {'wave_status': 'released', 'released_by': K.who(user), 'released_at': K.now()}, raw=True)
    for x in ls:
        S.refresh(c, x['material'], w['warehouse'])
    if not P.on(c, 'wm_flow_pick', wh=w['warehouse']):           # 不拣货：按建议库位自动确认
        for p in db.rows(c, 'wm_pick', TABLES['wm_pick'].c.wave == w['id'], TABLES['wm_pick'].c.task_status == 'todo'):
            pick_confirm(c, p, None, None, '', user)
    if short:
        demand_replen(c, w)
    refresh_wave(c, w['id'])
    return {'msg': _tr('已释放：{n} 个拣货任务', n=n) + (_tr('；{s} 行缺货', s=short) if short else '')}


@action('wm_wave', 'cancel')
def _wave_cancel(c, w, body, user):
    pt = TABLES['wm_pick']
    K.need(not db.rows(c, 'wm_pick', pt.c.wave == w['id'], pt.c.task_status == 'done', pt.c.shipped.isnot(True), limit=1),
           _tr('已有拣货完成的任务还没发运：先发运或把货放回库位后再取消'), 409)
    c.execute(pt.update().where((pt.c.wave == w['id']) & pt.c.task_status.in_(('todo', 'doing', 'hold'))).values(task_status='cancelled'))
    db.update(c, 'wm_wave', w['id'], {'wave_status': 'cancelled'}, raw=True)
    dt = TABLES['delivery_order']
    c.execute(dt.update().where(dt.c.wm_wave == w['id']).values(wm_wave=None))
    for x in K.lines(c, 'wm_wave_line', 'wave', w['id']):
        S.refresh(c, x['material'], w['warehouse'])
    return {'msg': _tr('波次已取消，库存锁定已释放')}


@action('wm_wave', 'picks')
def _wave_picks(c, w, body, user):
    return {'msg': _tr('拣货任务'), 'url': f"/e/wm_pick?f_wave={w['id']}"}


@action('wm_wave', 'to_device')
def _wave_to_device(c, w, body, user):
    from . import device
    pt = TABLES['wm_pick']
    n = 0
    for p in db.rows(c, 'wm_pick', pt.c.wave == w['id'], pt.c.task_status.in_(('todo', 'doing')), pt.c.carry.is_(None)):
        device.carry_for(c, 'wm_pick', p, user)
        n += 1
    return {'msg': _tr('已下发 {n} 个搬运任务', n=n)}


def demand_replen(c, w):
    """波次缺货：有补货规则的物料按需补货。"""
    rt = TABLES['wm_replen_rule']
    for x in K.lines(c, 'wm_wave_line', 'wave', w['id']):
        if float(x.get('qty_short') or 0) <= 1e-9:
            continue
        for r in db.rows(c, 'wm_replen_rule', rt.c.material == x['material'], rt.c.warehouse == w['warehouse'], rt.c.enabled.isnot(False)):
            make_replen(c, r, trigger='wave', rtype='demand', need=float(x['qty_short']))


# ───────────────────────── 拣货任务 ─────────────────────────
@action('wm_pick', 'start')
def _pick_start(c, p, body, user):
    db.update(c, 'wm_pick', p['id'], {'task_status': 'doing', 'started_at': K.now(), 'worker': p.get('worker') or K.who(user)}, raw=True)
    return {'msg': _tr('开始拣货')}


def _ship_loc(c, wh):
    at, lt = TABLES['storage_area'], TABLES['location']
    r = c.execute(sa.select(lt.c.id).select_from(lt.join(at, at.c.id == lt.c.area)).where((lt.c.warehouse == wh) & (at.c.atype == 'ship')).order_by(lt.c.id).limit(1)).first()
    return r[0] if r else None


def pick_confirm(c, p, qty, loc, reason, user):
    q = float(p['qty_plan']) if qty in (None, '') else float(qty)
    K.need(0 <= q <= float(p['qty_plan']) * (1 + P.pf(c, 'wm_over_pct', wh=p['warehouse']) / 100) + 1e-9, _tr('实拣数量不能超过应拣数量'))
    act = loc or p.get('sug_loc')
    diff = bool(p.get('sug_loc') and act != p['sug_loc'])
    if diff:
        have = S.good_at(c, p['material'], p['warehouse'], act, p.get('lot'))
        K.need(have >= q - 1e-6, _tr('库位 {l} 的良品只有 {h:g}', l=K.code_of(c, 'location', act), h=have), 409)
    short = K.r4(float(p['qty_plan']) - q)
    vals = {'qty_act': K.r4(q), 'act_loc': act, 'act_area': K.loc_area(c, act), 'loc_diff': diff, 'qty_short': max(0.0, short),
            'short_pct': K.r2(max(0.0, short) / float(p['qty_plan']) * 100) if p['qty_plan'] else 0, 'task_status': 'done', 'done_at': K.now(),
            'worker': p.get('worker') or K.who(user), 'amount': K.r2(q * float(p.get('unit_cost') or 0))}
    if reason:
        vals['diff_reason'] = reason
    if p.get('started_at'):
        vals['dur_min'] = K.r2((K.now() - p['started_at']).total_seconds() / 60)
    if p.get('work_mode') == 'deduct' and q > 1e-9:            # 边拣边扣：拣货即从库位移到发货区
        to = _ship_loc(c, p['warehouse'])
        if to != act:
            S.post(c, 'transfer', p['material'], q, p['warehouse'], lot=p.get('lot'), loc=act, to_loc=to, ref=p['code'], who=K.who(user), reason=_tr('拣货（边拣边扣）'),
                   rd='pick', doc=('wm_pick', p['id']), no_putaway=True)
        vals['to_loc'] = to
    db.update(c, 'wm_pick', p['id'], vals, raw=True)
    wl = TABLES['wm_wave_line']
    if p.get('wave_line'):
        x = db.get(c, 'wm_wave_line', p['wave_line'])
        if x:
            c.execute(wl.update().where(wl.c.id == x['id']).values(qty_picked=K.r4(float(x['qty_picked'] or 0) + q)))
    S.refresh(c, p['material'], p['warehouse'])
    if short > 1e-9 and P.p(c, 'wm_out_short_act', wh=p['warehouse']) == 'repick':
        repick(c, db.get(c, 'wm_pick', p['id']), user)
    if p.get('wave'):
        refresh_wave(c, p['wave'])
    if P.on(c, 'wm_out_auto_ship', wh=p['warehouse']):
        to_ship(c, p['src_entity'], p['src_id'], user)
    return q


@action('wm_pick', 'confirm')
def _pick_confirm(c, p, body, user):
    loc = None
    if body.get('loc'):
        l = K.loc_by_code(c, p['warehouse'], body['loc'])
        K.need(l, _tr('没有库位 {l}', l=body['loc']))
        loc = l['id']
    q = pick_confirm(c, p, body.get('qty'), loc, body.get('reason'), user)
    return {'msg': _tr('已拣 {q:g}', q=q) + (_tr('，短拣 {s:g}', s=float(p['qty_plan']) - q) if q < float(p['qty_plan']) - 1e-9 else '')}


def repick(c, p, user):
    short = float(p.get('qty_short') or 0)
    K.need(short > 1e-9, _tr('没有短拣数量'))
    alloc, sh = strategy.allocate(c, p['material'], short, p['warehouse'], lot=None)
    n = 0
    for loc, lot, q in alloc:
        db.insert(c, 'wm_pick', {**{k: p[k] for k in ('wave', 'src_entity', 'src_id', 'src_code', 'src_line', 'wave_line', 'customer', 'material', 'unit', 'abc', 'warehouse',
                                                      'work_mode', 'mode_basis', 'unit_cost', 'inv_org', 'strategy')},
                                 'task_status': 'todo', 'lot': lot, 'sug_loc': loc, 'sug_area': K.loc_area(c, loc), 'qty_plan': q, 'qty_act': 0, 'parent': p['id'],
                                 'check_result': 'pending', 'state': 'good', 'mode': 'manual', 'remark': _tr('补拣 {c}', c=p['code'])})
        n += 1
    db.update(c, 'wm_pick', p['id'], {'qty_short': K.r4(sh), 'remark': ((p.get('remark') or '') + ' ' + _tr('已生成补拣 {n} 个', n=n)).strip()}, raw=True)
    if p.get('wave'):
        refresh_wave(c, p['wave'])
    return n


@action('wm_pick', 'repick')
def _pick_repick(c, p, body, user):
    n = repick(c, p, user)
    return {'msg': _tr('已生成 {n} 个补拣任务', n=n) if n else _tr('库存不够，没能生成补拣任务')}


@action('wm_pick', 'cancel')
def _pick_cancel(c, p, body, user):
    db.update(c, 'wm_pick', p['id'], {'task_status': 'cancelled'}, raw=True)
    S.refresh(c, p['material'], p['warehouse'])
    if p.get('wave'):
        refresh_wave(c, p['wave'])
    return {'msg': _tr('已取消，分配的库存已释放')}


# ───────────────────────── 发货作业 ─────────────────────────
def to_ship(c, ent, rid, user=None, force=False):
    """来源单据的拣货都完成了：生成发货作业待办（已有就不重复）。"""
    if not ent or not rid:
        return None
    t = TABLES['wm_pick']
    open_ = db.rows(c, 'wm_pick', t.c.src_entity == ent, t.c.src_id == rid, t.c.task_status.in_(('todo', 'doing', 'hold')), limit=1)
    if open_ and not force:
        return None
    st = TABLES['wm_ship_task']
    have = db.rows(c, 'wm_ship_task', st.c.src_entity == ent, st.c.src_id == rid, st.c.task_status != 'cancelled', limit=1)
    if have:
        return have[0]['id']
    h = db.get(c, ent, rid) or {}
    picks = picks_of(c, ent, rid)
    if not picks:
        return None
    wh = picks[0]['warehouse']
    stage = 'check' if P.on(c, 'wm_flow_check', wh=wh, doc=ent) and P.p(c, 'wm_out_check', wh=wh) != 'none' else \
        'pack' if P.on(c, 'wm_flow_pack', wh=wh, doc=ent) else 'ship'
    return db.insert(c, 'wm_ship_task', {'task_status': 'todo', 'src_entity': ent, 'src_id': rid, 'src_code': h.get('code'), 'customer': picks[0].get('customer'),
                                         'wave': picks[0].get('wave'), 'warehouse': wh, 'stage': stage, 'stage_note': _stage_note(stage),
                                         'check_result': 'pending' if stage == 'check' else 'pass', 'carrier': h.get('carrier'), 'waybill': h.get('tracking'),
                                         'rd_type': ent, 'inv_org': (db.get(c, 'warehouse', wh) or {}).get('inv_org')})


def _stage_note(stage):
    return {'check': _tr('待复核拣货结果'), 'pack': _tr('待装箱称重'), 'ship': _tr('待发运登记'), 'done': _tr('已发运')}[stage]


def _next_stage(c, t, cur):
    wh, ent = t['warehouse'], t['src_entity']
    order = ['check', 'pack', 'ship']
    for s in order[order.index(cur) + 1:]:
        if s == 'pack' and not P.on(c, 'wm_flow_pack', wh=wh, doc=ent):
            continue
        if s == 'ship' and not P.on(c, 'wm_flow_ship', wh=wh, doc=ent):
            return 'post'
        return s
    return 'post'


@action('wm_ship_task', 'check')
def _ship_check(c, t, body, user):
    res = body.get('result') or 'pass'
    now = K.now()
    vals = {'check_result': res, 'checker': K.who(user), 'checked_at': now, 'task_status': 'doing', 'worker': t.get('worker') or K.who(user)}
    if not t.get('started_at'):
        vals['started_at'] = now
    pt = TABLES['wm_pick']
    c.execute(pt.update().where((pt.c.src_entity == t['src_entity']) & (pt.c.src_id == t['src_id']) & (pt.c.task_status == 'done') & pt.c.shipped.isnot(True))
              .values(checker=K.who(user), check_result=res))
    if res != 'pass':
        vals.update({'task_status': 'hold', 'hold_reason': body.get('note') or _tr('复核不通过'), 'stage_note': _tr('复核不通过：{n}', n=body.get('note') or '')})
        db.update(c, 'wm_ship_task', t['id'], vals, raw=True)
        return {'msg': _tr('复核不通过，已挂起；处理后重新复核')}
    nxt = _next_stage(c, t, 'check')
    if nxt == 'post':
        db.update(c, 'wm_ship_task', t['id'], vals, raw=True)
        return _ship_post(c, db.get(c, 'wm_ship_task', t['id']), {}, user)
    vals.update({'stage': nxt, 'stage_note': _stage_note(nxt)})
    db.update(c, 'wm_ship_task', t['id'], vals, raw=True)
    return {'msg': _tr('复核通过')}


@action('wm_ship_task', 'pack')
def _ship_pack(c, t, body, user):
    boxes = int(K.num(body.get('boxes'), 1))
    g, v = K.num(body.get('gross_kg')), K.num(body.get('volume_m3'))
    K.need(boxes > 0 and g > 0, _tr('请填箱数和实测毛重'))
    basis = P.p(c, 'wm_out_charge', wh=t['warehouse'])
    vw = v * P.pf(c, 'wm_out_vol_factor', wh=t['warehouse'])
    ck = max(g, vw) if basis == 'max' else g
    nxt = _next_stage(c, t, 'pack')
    vals = {'boxes': boxes, 'gross_kg': g, 'volume_m3': v, 'charge_kg': K.r2(ck), 'task_status': 'doing',
            'charge_basis': _tr('实重 {g:g} kg / 体积重 {v:g} kg 取大', g=g, v=K.r2(vw)) if basis == 'max' else _tr('按实测毛重')}
    if nxt != 'post':
        vals.update({'stage': nxt, 'stage_note': _stage_note(nxt)})
    db.update(c, 'wm_ship_task', t['id'], vals, raw=True)
    if nxt == 'post':
        return _ship_post(c, db.get(c, 'wm_ship_task', t['id']), {}, user)
    return {'msg': _tr('已装箱称重：{b} 箱，计费重量 {k:g} kg', b=boxes, k=K.r2(ck))}


@action('wm_ship_task', 'ship')
def _ship_reg(c, t, body, user):
    return _ship_post(c, t, body, user)


def _ship_post(c, t, body, user):
    ent, rid = t['src_entity'], t['src_id']
    h = db.get(c, ent, rid)
    K.need(h and _out_open(ent, h), _tr('来源单据 {c} 已不是待出库状态', c=t.get('src_code')), 409)
    perms.check(user, perms.entity_perm(ent, SRC_OUT[ent]['post'])) if user is not None else None
    if ent == 'delivery_order':
        upd = {k: v for k, v in (('carrier', body.get('carrier') or t.get('carrier')), ('tracking', body.get('waybill') or t.get('waybill')),
                                 ('wm_plate', body.get('plate')), ('wm_gross_kg', t.get('gross_kg')), ('wm_boxes', t.get('boxes'))) if v not in (None, '')}
        if upd:
            db.update(c, 'delivery_order', rid, upd, raw=True)
    if ent.startswith('wm_'):          # 仓储自己的单据走单据的“确认”动作（执行状态 / 审计 / 后续联动），里面按实拣过账
        res = crud.run_action(c, ent, db.get(c, ent, rid), 'post', {}, user) or {}
    else:
        res = post_by_picks(c, ent, db.get(c, ent, rid), user) or {}
    now = K.now()
    vals = {'task_status': 'done', 'stage': 'done', 'stage_note': _stage_note('done'), 'shipped_at': now, 'done_at': now,
            'carrier': body.get('carrier') or t.get('carrier'), 'waybill': body.get('waybill') or t.get('waybill'), 'plate': body.get('plate') or t.get('plate')}
    if t.get('started_at'):
        vals['dur_min'] = K.r2((now - t['started_at']).total_seconds() / 60)
    db.update(c, 'wm_ship_task', t['id'], vals, raw=True)
    if t.get('wave'):
        refresh_wave(c, t['wave'])
    return {'msg': _tr('已发运：{m}', m=res.get('msg') or '')}


def post_by_picks(c, ent, h, user):
    """按实拣库位 / 批次过账来源单据：拆分明细的批次，别的模块的过账在库位计划上下文里按实拣库位扣。"""
    from . import serial
    picks = picks_of(c, ent, h['id'])
    K.need(picks, _tr('没有拣货完成的记录'))
    by_line = defaultdict(list)
    for p in picks:
        if float(p['qty_act'] or 0) > 1e-9:
            loc = p['to_loc'] if p.get('work_mode') == 'deduct' and p.get('to_loc') else p['act_loc']
            by_line[p['src_line']].append((loc, p.get('lot'), float(p['qty_act'])))
    if ent == 'wm_misc_out':
        n = 0
        for ln in K.lines(c, 'wm_misc_out_line', 'doc', h['id']):
            m = K.mat(c, ln['material'])
            got = by_line.get(ln['id'], [])
            serial.handle(c, 'wm_misc_out', 'out', ln, m, sum(x[2] for x in got), ln.get('warehouse') or h['warehouse'], None, None, h['code'])
            for loc, lot, q in got:
                S.post(c, 'out', ln['material'], q, ln.get('warehouse') or h['warehouse'], lot=lot, loc=loc, ref=h['code'], who=K.who(user),
                       reason=_tr('其他出库（拣货）'), rd='misc_out', doc=('wm_misc_out', h['id']))
                n += 1
            db.update(c, 'wm_misc_out_line', ln['id'], {'qty_done': K.r4(sum(x[2] for x in got)), 'lot': ln.get('lot') or (got[0][1] if got else None),
                                                        'location': ln.get('location') or (got[0][0] if got else None)}, raw=True)
        _mark_shipped(c, picks)
        from .docs import _eam_back
        _eam_back(c, h, K.lines(c, 'wm_misc_out_line', 'doc', h['id']), user)
        return {'msg': _tr('已按拣货出库 {n} 笔', n=n)}
    cfg = SRC_OUT[ent]
    lt = TABLES[cfg['line']]
    plan = defaultdict(list)
    wh_head = h.get(cfg['wh'])
    for ln in K.lines(c, cfg['line'], cfg['fk'], h['id']):
        got = by_line.get(ln['id'])
        wh = ln.get('warehouse') or wh_head
        if not got:
            K.need(ent == 'delivery_order' or ln['id'] not in {p['src_line'] for p in picks},
                   _tr('{c} 的 {m} 一件都没有拣到：先在单据上改数量或去掉这一行，再发运', c=h.get('code'), m=K.mat_label(c, ln['material'])), 409)
            if ent in ('delivery_order',):        # 没拣到的行：发货数量记 0（订单剩余以后再发）
                c.execute(lt.delete().where(lt.c.id == ln['id']))
            continue
        by_lot = defaultdict(float)
        for loc, lot, q in got:
            by_lot[lot] += q
            plan[(ln['material'], wh, lot)].append((loc, q))
        lots = list(by_lot.items())
        first_lot, first_q = lots[0]
        upd = {'qty': K.r4(first_q), 'lot': first_lot}
        if 'wm_location' in lt.c:
            upd['wm_location'] = got[0][0]
        c.execute(lt.update().where(lt.c.id == ln['id']).values(**upd))
        for lot, q in lots[1:]:
            d = {k: v for k, v in ln.items() if k not in ('id', 'created_at', 'updated_at')}
            d.update({'qty': K.r4(q), 'lot': lot})
            db.insert(c, cfg['line'], d, raw=True)
        if ent == 'delivery_order' and ln.get('wm_sns'):
            serial.handle(c, 'delivery_order', 'out', {**ln, 'sns': ln['wm_sns']}, K.mat(c, ln['material']), sum(by_lot.values()), wh, None, None, h['code'],
                          extra={'customer': _customer(c, ent, h)})
    try:
        from ..erp import core
        if ent in core.DOCS:
            core.recalc(c, ent, h['id'])
    except Exception:   # noqa: BLE001
        pass
    with S.ctx(plan={k: list(v) for k, v in plan.items()}, bypass=('held', 'nongood') if ent == 'supplier_return' else ()):
        res = crud.run_action(c, ent, db.get(c, ent, h['id']), cfg['post'], {}, user) or {}
    _mark_shipped(c, picks)
    return res


def _mark_shipped(c, picks):
    pt = TABLES['wm_pick']
    wl = TABLES['wm_wave_line']
    for p in picks:
        c.execute(pt.update().where(pt.c.id == p['id']).values(shipped=True))
        if p.get('wave_line'):
            x = db.get(c, 'wm_wave_line', p['wave_line'])
            if x:
                c.execute(wl.update().where(wl.c.id == x['id']).values(qty_shipped=K.r4(float(x['qty_shipped'] or 0) + float(p['qty_act'] or 0))))
    for p in picks:
        S.refresh(c, p['material'], p['warehouse'])


@action('wm_ship_task', 'print_pack')
def _ship_print(c, t, body, user):
    return {'msg': _tr('装箱单'), 'url': f"/api/wm/print/pack/{t['id']}"}


# ───────────────────────── 补货 ─────────────────────────
def make_replen(c, r, trigger='job', rtype='min', need=None):
    """按补货规则生成补货任务（拣货位低于下限补到上限，整箱取整；按需补货补够需求量）。"""
    rt = TABLES['wm_replen']
    if db.rows(c, 'wm_replen', rt.c.rule == r['id'], rt.c.task_status.in_(('todo', 'doing', 'hold')), limit=1):
        return None
    have = S.good_at(c, r['material'], r['warehouse'], r['pick_loc'], ...)
    below = have < float(r['min_qty']) - 1e-9
    if rtype == 'min' and not below:
        return None
    gap = max(0.0, float(r['max_qty']) - have) if rtype == 'min' else max(float(need or 0), float(r['max_qty']) - have)
    box = float(r.get('box_qty') or K.mat(c, r['material']).get('box_qty') or 0)
    rounding = r.get('rounding') or P.p(c, 'wm_replen_round', wh=r['warehouse'])
    sug = math.ceil(gap / box - 1e-9) * box if rounding == 'box' and box > 0 else gap
    lt = TABLES['location']
    exclude = [r['pick_loc']]
    alloc = []
    if r.get('store_area'):
        for l in c.execute(sa.select(lt.c.id).where((lt.c.area == r['store_area']) & (lt.c.id != r['pick_loc']))).all():
            a, _ = strategy.allocate(c, r['material'], sug, r['warehouse'], loc=l[0])
            alloc += a
            if sum(x[2] for x in alloc) >= sug - 1e-9:
                break
    if not alloc:
        a, _ = strategy.allocate(c, r['material'], sug, r['warehouse'])
        alloc = [x for x in a if x[0] not in exclude]
    if not alloc:
        return None
    loc, lot, q = alloc[0]
    q = min(q, sug)
    m = K.mat(c, r['material'])
    return db.insert(c, 'wm_replen', {'task_status': 'todo', 'rtype': rtype, 'trigger': trigger, 'warehouse': r['warehouse'], 'material': r['material'],
                                      'unit': m.get('unit'), 'abc': m.get('abc'), 'rule': r['id'], 'pick_area': r.get('pick_area') or K.loc_area(c, r['pick_loc']),
                                      'pick_loc': r['pick_loc'], 'pick_qty': K.r4(have), 'min_qty': r['min_qty'], 'max_qty': r['max_qty'], 'below': below,
                                      'store_area': K.loc_area(c, loc), 'store_loc': loc, 'lot': lot, 'gap': K.r4(gap), 'box_qty': box or None, 'sug_qty': K.r4(q),
                                      'rounding': rounding, 'act_qty': 0, 'deadline': K.now() + timedelta(hours=4), 'mode': 'manual'})


def gen_replen(c, wh=None):
    rt = TABLES['wm_replen_rule']
    conds = [rt.c.enabled.isnot(False)]
    if wh:
        conds.append(rt.c.warehouse == wh)
    n = 0
    for r in db.rows(c, 'wm_replen_rule', *conds):
        if make_replen(c, r):
            n += 1
    return n


@action('wm_replen', 'dispatch')
def _rp_dispatch(c, t, body, user):
    db.update(c, 'wm_replen', t['id'], {'worker': body.get('worker') or K.who(user), 'dispatched_at': K.now(), 'task_status': 'doing'}, raw=True)
    return {'msg': _tr('已派工')}


def replen_confirm(c, t, qty, user):
    q = float(t['sug_qty']) if qty in (None, '') else float(qty)
    K.need(q > 0, _tr('实补数量要大于 0'))
    S.post(c, 'transfer', t['material'], q, t['warehouse'], lot=t.get('lot'), loc=t['store_loc'], to_loc=t['pick_loc'], ref=t['code'], who=K.who(user),
           reason=_tr('补货：存储位 → 拣货位'), rd='replen', doc=('wm_replen', t['id']), no_putaway=True)
    now = K.now()
    db.update(c, 'wm_replen', t['id'], {'act_qty': K.r4(q), 'task_status': 'done', 'done_at': now, 'worker': t.get('worker') or K.who(user),
                                        'dur_min': K.r2((now - (t.get('dispatched_at') or t.get('created_at') or now)).total_seconds() / 60)}, raw=True)
    return q


@action('wm_replen', 'confirm')
def _rp_confirm(c, t, body, user):
    q = replen_confirm(c, t, body.get('qty'), user)
    return {'msg': _tr('已补货 {q:g}', q=q)}


@action('wm_replen', 'cancel')
def _rp_cancel(c, t, body, user):
    db.update(c, 'wm_replen', t['id'], {'task_status': 'cancelled'}, raw=True)
    return {'msg': _tr('已取消')}


for _e, _f in (('wm_putaway', 'putaway'), ('wm_pick', 'pick'), ('wm_replen', 'replen')):
    def _mk(ent, biz):
        def fn(c, t, body, user):
            from . import device
            cid = device.carry_for(c, ent, t, user)
            return {'msg': _tr('已下发搬运任务 {c}', c=K.code_of(c, 'wm_carry', cid))}
        return fn
    crud.ACTIONS[(_e, 'to_carry')] = _mk(_e, _f)


def wave_by_rule(c, wh, rule='customer', cutoff=None, carrier=None, user=None):
    """按规则自动组波次：仓库里打开的出库单按 客户 / 承运商 / 单据类型 分组，每组一个波次。"""
    groups = defaultdict(list)
    for ent, cfg in SRC_OUT.items():
        t = TABLES[ent]
        f, ok = cfg['open']
        cond = [t.c[f].in_(ok)]
        if cfg['wh'] in t.c:
            cond.append(t.c[cfg['wh']] == wh)
        for h in db.rows(c, ent, *cond, limit=200):
            if not _out_open(ent, h):
                continue
            wl = TABLES['wm_wave_line']
            wt = TABLES['wm_wave']
            if c.execute(sa.select(wl.c.id).select_from(wl.join(wt, wt.c.id == wl.c.wave)).where((wl.c.src_entity == ent) & (wl.c.src_id == h['id'])
                                                                                               & wt.c.wave_status.in_(('draft', 'released', 'picking'))).limit(1)).first():
                continue
            if not K.lines(c, cfg['line'], cfg['fk'], h['id']):
                continue
            key = _customer(c, ent, h) if rule == 'customer' else (h.get('carrier') or '') if rule == 'carrier' else ent
            groups[key].append((ent, h))
    ids = []
    for key, docs in groups.items():
        wid = db.insert(c, 'wm_wave', {'wave_status': 'draft', 'rule': rule, 'warehouse': wh, 'cutoff': cutoff, 'carrier': carrier or (key if rule == 'carrier' else None),
                                       'inv_org': (db.get(c, 'warehouse', wh) or {}).get('inv_org'), 'remark': key[:190] if key else None})
        w = db.get(c, 'wm_wave', wid)
        for ent, h in docs:
            add_doc(c, w, ent, h)
        refresh_wave(c, wid)
        ids.append(wid)
    return ids
