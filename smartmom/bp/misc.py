"""杂项：货架生成库位、通用设备组成员数、列表工具（批量生成 LPN、工艺段带出全部策略、给已下达工单补确认单）、按策略的守卫（关单要入库够、入库要先检）。"""
import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..i18n import _tr
from ..mdm.common import tool
from ..schema import TABLES
from . import labels as L, policy, prep
from .common import on_save


@action('bp_rack', 'gen_locs')
def _rack_locs(c, r, body, user):
    n = 0
    for ly in range(1, int(r['layers'] or 1) + 1):
        for co in range(1, int(r['cols'] or 1) + 1):
            code = f"{r['code']}-{ly:02d}-{co:02d}"
            if db.get(c, 'location', code=code):
                continue
            db.insert(c, 'location', {'code': code, 'name': _tr('{r} 第 {l} 层第 {c} 列', r=r['name'], l=ly, c=co), 'warehouse': r['warehouse'], 'area': r.get('area')})
            n += 1
    lt = TABLES['location']
    cnt = c.execute(lt.select().with_only_columns(lt.c.id).where(lt.c.code.like(f"{r['code']}-%"))).all()
    db.update(c, 'bp_rack', r['id'], {'locs_n': len(cnt)}, raw=True)
    return {'msg': _tr('生成 {n} 个库位（已有的跳过）', n=n)}


def _grp_recount(c, g):
    if g and db.get(c, 'bp_dev_group', g):
        db.update(c, 'bp_dev_group', g, {'members_n': len(db.rows(c, 'bp_dev_group_item', group=g))}, raw=True)


@on_save('bp_dev_group_item')
def _grp_item_saved(c, rid, user, op):
    _grp_recount(c, (db.get(c, 'bp_dev_group_item', rid) or {}).get('group'))


@on_save('bp_dev_group')
def _grp_saved(c, rid, user, op):
    _grp_recount(c, rid)


@on_save('bp_phase_param', 'mdm_setting')
def _phase_param_saved(c, rid, user, op):
    policy.refresh_org_values(c)


@tool('bp_lpn', 'batch', '批量生成 LPN', form=[{'name': 'count', 'label': '个数', 'default': '10'},
                                            {'name': 'kind', 'label': 'LPN 类型', 't': 'enum', 'enum': {'simple': '简易序列', 'pack': '容器'}, 'default': 'simple'},
                                            {'name': 'rule', 'label': '编码规则（空 = S+日期+流水）', 't': 'ref', 'ref': 'bp_lb_rule'}])
def _lpn_batch(body, user):
    with db.engine.begin() as c:
        codes = L.batch_simple(c, body.get('count') or 10, body.get('rule') or None, body.get('kind') or 'simple', user)
    return {'msg': _tr('已生成 {n} 个 LPN：{a} … {b}', n=len(codes), a=codes[0], b=codes[-1])}


@tool('bp_phase_param', 'fill', '带出全部策略', form=[{'name': 'phase', 'label': '工艺段', 't': 'ref', 'ref': 'bp_phase'}])
def _fill(body, user):
    if not body.get('phase'):
        raise HTTPException(400, _tr('请选择工艺段'))
    with db.engine.begin() as c:
        n = policy.fill_phase(c, int(body['phase']), user)
        policy.refresh_org_values(c)
    return {'msg': _tr('带出 {n} 条策略（已有的跳过）；“本工艺段取值”空着 = 沿用组织策略', n=n)}


@tool('bp_wo_prep', 'gen_open', '为已下达工单生成确认单')
def _gen_open(body, user):
    n = 0
    with db.engine.begin() as c:
        wt = TABLES['work_order']
        for wo in db.rows(c, 'work_order', wt.c.status.in_(('released', 'in_progress'))):
            if not prep.sheet_of(c, wo['id']) and prep.generate(c, wo, user).get('id'):
                n += 1
    return {'msg': _tr('新建 {n} 张产前准备确认单', n=n)}


# ───────────────────────── 按策略的守卫 ─────────────────────────
def policy_guard(entity, op, body, user, row):
    if entity == 'work_order' and op == 'close' and row:
        with db.engine.connect() as c:
            if not policy.on(c, 'prod.close_need_in', policy.phase_of_wo(c, row)):
                return None
            h, ln = TABLES['wm_prod_in'], TABLES['wm_prod_in_line']
            q = c.execute(ln.select().with_only_columns(ln.c.qty).select_from(ln.join(h, h.c.id == ln.c.doc))
                          .where((h.c.work_order == row['id']) & (h.c.exec_status == 'done'))).scalars().all()
            got = sum(float(x or 0) for x in q)
            from .flows import completed_qty, device_stocked
            done = completed_qty(c, row)          # 人工报工的工单按最后一道工序的合格数
            got += device_stocked(c, row)         # 立库入库事件已经直接入了库的件算已入库
            if got + 1e-9 < done:
                raise HTTPException(409, _tr('不能关单：生产入库 {a:g} 少于完工 {b:g}（策略：工单关单前入库数须达到合格完工数）', a=got, b=done))
    return None


def prod_in_check(c, h, ls, user=None):
    """策略“生产入库前须有合格的成品检验”（wm.docs.PRE_POST：生产入库单过账前，同一事务）。开着时：
    1. 这张工单还有没关闭的不合格品单 → 拦下，写明是哪几张；
    2. 没有合格的成品检验（FQC / OQC）→ 拦下；
    3. 合格的成品检验累计数量要不少于入库累计（已确认入库的 + 这一单），超出的拦下。检验数量取检验单的“批量”，没填按样本数；
       只数工单产品的明细行（副产品不在成品检验里）。
    以前只看有没有任意一张合格检验（一张旧的合格单能放行后面所有批次），没关的不合格品也不拦；而且只挂在通用接口的守卫上，
    收货作业扫码过账（wm/tasks._finish_source）不经过守卫，根本不查。现在单据页、手机、收货作业、助手过账走的都是这里，拦下时是同一句话。"""
    wo = db.get(c, 'work_order', h['work_order']) if h.get('work_order') else None
    if not wo or not policy.on(c, 'prod.in_need_fqc', policy.phase_of_wo(c, wo)):
        return
    nt = TABLES['ncr']
    opn = db.rows(c, 'ncr', sa.or_(nt.c.status.is_(None), nt.c.status != 'closed'), order=nt.c.id, work_order=wo['id'])
    if opn:
        codes = _tr('、').join(n['code'] for n in opn[:3]) + (_tr(' 等 {n} 张', n=len(opn)) if len(opn) > 3 else '')
        raise HTTPException(409, _tr('不能入库：工单 {w} 还有没关闭的不合格品单 {n}，处置关闭后再入库（策略：生产入库前须有合格的成品检验）', w=wo['code'], n=codes))
    t = TABLES['insp_record']
    oks = db.rows(c, 'insp_record', t.c.itype.in_(('FQC', 'OQC')), work_order=wo['id'], result='OK')
    if not oks:
        raise HTTPException(409, _tr('不能入库：工单 {w} 还没有合格的成品检验（策略：生产入库前须有合格的成品检验）', w=wo['code']))
    passed = sum(float(r.get('lot_qty') or r.get('qty_sample') or 0) for r in oks)
    mine = lambda m: not wo['product'] or m == wo['product']          # noqa: E731
    hd, ln = TABLES['wm_prod_in'], TABLES['wm_prod_in_line']
    q = c.execute(sa.select(ln.c.material, ln.c.qty).select_from(ln.join(hd, hd.c.id == ln.c.doc))
                  .where((hd.c.work_order == wo['id']) & (hd.c.exec_status == 'done') & (hd.c.id != h['id']))).all()
    got = sum(float(x[1] or 0) for x in q if mine(x[0]))
    this = sum(float(x.get('qty') or 0) for x in ls if mine(x.get('material')))
    if got + this > passed + 1e-9:
        raise HTTPException(409, _tr('不能入库：工单 {w} 合格的成品检验累计 {p:g} 件，已入库 {a:g} 件，这一单 {b:g} 件，超出 {d:g} 件；超出的部分先送检'
                                     '（检验数量按检验单的“批量”，没填按样本数；策略：生产入库前须有合格的成品检验）',
                                     w=wo['code'], p=passed, a=got, b=this, d=got + this - passed))
