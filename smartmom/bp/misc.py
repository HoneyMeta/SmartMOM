"""杂项：货架生成库位、通用设备组成员数、列表工具（批量生成 LPN、工艺段带出全部策略、给已下达工单补确认单）、按策略的守卫（关单要入库够、入库要先检）。"""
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
    if entity == 'wm_prod_in' and op == 'post' and row and row.get('work_order'):
        with db.engine.connect() as c:
            wo = db.get(c, 'work_order', row['work_order'])
            if not policy.on(c, 'prod.in_need_fqc', policy.phase_of_wo(c, wo)):
                return None
            t = TABLES['insp_record']
            ok = c.execute(t.select().with_only_columns(t.c.id).where((t.c.work_order == row['work_order']) & (t.c.itype.in_(('FQC', 'OQC')))
                                                                       & (t.c.result == 'OK')).limit(1)).first()
            if not ok:
                raise HTTPException(409, _tr('不能入库：工单 {w} 还没有合格的成品检验（策略：生产入库前须有合格的成品检验）', w=wo['code'] if wo else ''))
    return None
