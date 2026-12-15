"""过账检查（挂在 services/warehouse.MOVE_CHECKS，所有模块的出入库都经过）：

  仓库未启用 / 初始化（期初）未封存、库位盘点冻结 / 冻结 / 停用、全仓盘点冻结、负库存（库存控制策略 × 库存组织 × 仓库 × 物料策略）、
  质量冻结批次、过期批次、待检 / 不良 / 冻结库存不能发出、库位容量、批次管控、已月结期间。
上下文 stockops.ctx(bypass=(…)) 可以跳过个别检查（报废、退供应商、状态转换、初始库存单…）。
"""
import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..i18n import _tr
from ..schema import TABLES
from . import common as K, params as P, stockops as S


def _bp(name):
    return name in (S.cur().get('bypass') or ())


def _wh(c, wid):
    return db.get(c, 'warehouse', wid) if wid else None


def check(c, ttype, material, qty, wh, to_wh, lot, loc):
    x = S.cur()
    w = _wh(c, wh)
    if not w:
        return
    m = K.mat(c, material)
    mtype = m.get('mtype')
    # 仓库启用 / 初始化
    for ww in (w, _wh(c, to_wh) if ttype == 'transfer' and to_wh and to_wh != wh else None):
        if not ww:
            continue
        if ww.get('wm_enable') == 'off' and not _bp('enable'):
            raise HTTPException(409, _tr('仓库 {w} 还没启用（基础数据 › 期初与初始化 › 启用仓库）', w=ww['code']), headers={'X-Gate': 'wm_disabled'})
        if ww.get('wm_init') == 'doing' and not x.get('init') and not _bp('init'):
            raise HTTPException(409, _tr('仓库 {w} 正在初始化（期初未封存），只能录入初始库存单；结束初始化后才能正常作业', w=ww['code']),
                                headers={'X-Gate': 'wm_init'})
    # 库位锁定（盘点冻结 / 冻结 / 停用）、全仓盘点冻结
    if not _bp('lock'):
        for lid in {loc, x.get('to_loc')} - {None}:
            l = db.get(c, 'location', lid)
            if l and l.get('wm_lock') in ('count', 'freeze', 'disabled'):
                raise HTTPException(409, _tr('库位 {l} 已锁定（{r}），不能出入库', l=l['code'], r=l.get('wm_lock_ref') or _tr('盘点 / 冻结')), headers={'X-Gate': 'wm_lock'})
        cnt = _wh_frozen(c, wh)
        if cnt and not x.get('count'):
            raise HTTPException(409, _tr('仓库 {w} 正在全仓盘点（{c}），盘点期间冻结库存', w=w['code'], c=cnt), headers={'X-Gate': 'wm_count'})
    out = ttype in ('out', 'transfer') or (ttype == 'adjust' and float(qty or 0) < 0)
    q = abs(float(qty or 0))
    lot_ = lot or None
    # 批次管控
    if P.p(c, 'wm_lot_strict', wh=wh, mtype=mtype) == 'material' and m.get('lot_ctrl') and not lot_ and not _bp('lot'):
        org = _org(c, w)
        if org is None or org.get('wm_lot_on') is not False:
            raise HTTPException(409, _tr('{m} 启用了批次管理，出入库要指定批次', m=K.mat_label(c, material)), headers={'X-Gate': 'wm_lot'})
    if not out:
        _cap(c, w, m, loc if ttype != 'transfer' else x.get('to_loc'), q)
        return
    # 质量冻结批次
    if lot_ and P.on(c, 'wm_block_held', wh=wh, mtype=mtype) and not _bp('held'):
        h = db.get(c, 'lot_hold', lot=str(lot_).strip(), status='hold')
        if h and _held_material(h, material):
            raise HTTPException(409, _tr('批次 {lot} 已质量冻结（{code}：{reason}），不能出库；质量解冻后再操作', lot=lot_, code=h['code'], reason=h['reason']),
                                headers={'X-Gate': 'hold'})
    # 过期批次
    if lot_ and P.on(c, 'wm_block_expired', wh=wh, mtype=mtype) and not _bp('expired'):
        li = S._lot_info(c, material, lot_)
        if li.get('expiry') and li['expiry'] < K.today():
            raise HTTPException(409, _tr('批次 {lot} 已过期（{d}），不能发出', lot=lot_, d=li['expiry']), headers={'X-Gate': 'wm_expired'})
    rows = S.stock_rows(c, material, wh, lot_, loc) if loc is not None else S.stock_rows(c, material, wh, lot_)
    on_hand = sum(float(r['qty'] or 0) for r in rows)
    # 非良品不能发出（按这笔过账的状态：报废扣不良、状态转换等在上下文里声明状态）
    st = x.get('state') or 'good'
    if st == 'good' and P.on(c, 'wm_block_nongood', wh=wh, mtype=mtype) and not _bp('nongood'):
        ng = sum(S.states_at(c, material, wh, loc if loc is not None else ..., lot_).values())
        if ng > 1e-9 and on_hand - ng < q - 1e-6:
            raise HTTPException(409, _tr('{m}{lot} 良品只有 {g:g}（另有待检 / 不良 / 冻结 {n:g}），不能发出 {q:g}', m=K.mat_label(c, material),
                                         lot=_tr(' 批次 ') + lot_ if lot_ else '', g=max(0, on_hand - ng), n=ng, q=q), headers={'X-Gate': 'wm_nongood'})
    # 负库存
    if not _bp('neg') and on_hand < q - 1e-6 and not _allow_neg(c, w, m):
        raise HTTPException(409, _tr('库存不足：{m} 在 {w}{lot} 只有 {h:g}，要出 {q:g}（不允许负库存）', m=K.mat_label(c, material), w=w['code'],
                                     lot=_tr(' 批次 ') + lot_ if lot_ else '', h=on_hand, q=q), headers={'X-Gate': 'wm_negative'})
    if ttype == 'transfer':
        _cap(c, _wh(c, to_wh) or w, m, x.get('to_loc'), q)


def _held_material(h, material):
    return not h.get('material') or h['material'] == material


def _org(c, w):
    return db.get(c, 'plant', w['inv_org']) if w.get('inv_org') else None


def _allow_neg(c, w, m):
    mode = P.p(c, 'wm_neg', wh=w['id'], mtype=m.get('mtype'))
    if mode == 'allow':
        return True
    if mode == 'deny':
        return False
    org = _org(c, w)
    if org is not None and org.get('wm_neg_on') is False:
        return False
    if w.get('allow_neg') is False:
        return False
    pol = S.policy(c, m.get('id'), w['id']) if m.get('id') else {}
    return not (pol and pol.get('allow_neg') is False)


def _cap(c, w, m, loc, q):
    if not loc or _bp('cap'):
        return
    if P.p(c, 'wm_pa_cap', wh=w['id']) != 'block':
        return
    l = db.get(c, 'location', loc)
    if not l or not l.get('capacity'):
        return
    st = TABLES['stock']
    have = float(c.execute(sa.select(sa.func.coalesce(sa.func.sum(st.c.qty), 0)).where(st.c.location == loc)).scalar() or 0)
    if have + q > float(l['capacity']) + 1e-6:
        raise HTTPException(409, _tr('库位 {l} 容量 {cap:g}，现有 {h:g}，放不下 {q:g}', l=l['code'], cap=float(l['capacity']), h=have, q=q), headers={'X-Gate': 'wm_capacity'})


def _wh_frozen(c, wh):
    """全仓冻结的盘点单（盘点中 / 待复盘，且没有限定库区）。"""
    t = TABLES['wm_count']
    r = c.execute(sa.select(t.c.code).where((t.c.warehouse == wh) & (t.c.freeze_mode == 'warehouse') & t.c.progress.in_(('counting', 'recount')))).first()
    return r[0] if r else None


def period_check(c, d, what=''):
    """已月结期间（收发存汇总“期末结账”）不能再过账。"""
    if not P.on(c, 'wm_period_lock'):
        return
    d = K.as_date(d) or K.today()
    t = TABLES['wm_rpt_io']
    per = d.strftime('%Y-%m')
    if c.execute(sa.select(sa.func.count()).select_from(t).where((t.c.period == per) & (t.c.grain == 'month') & (t.c.closed.is_(True)))).scalar():
        raise HTTPException(409, _tr('{p} 已期末结账，{w}不能再过账（单据日期改到下一期间）', p=per, w=what or _tr('单据')), headers={'X-Gate': 'wm_period'})
