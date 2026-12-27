"""制造运营基础平台补齐（bp；说明见 docs/dev/base_platform.md，实体 schema_bp.py，迁移 v0836_bp.py）。

  common.py  时间 / 操作人 / 保存与动作钩子登记
  policy.py  组织策略 + 工艺段策略（prod.prep_gate 投产前检查、prod.close_need_in、prod.in_need_fqc、prod.prep_on_release、label.lpn_print_once）
  prep.py    产前准备确认、工单“投产”、工单需求带出、产品指定工艺路线、开工预检的“产前准备”项
  labels.py  标签编码规则引擎、实物标签校验、号码池、工单标签生成、原材料二维码解析、LPN
  exc.py     异常类型 / 信息、消息通知单、安灯预解除 / 退回 / 各节点通知、手表、暂停记录确认
  quality.py 红牌、保质期方案、加急物料、SPC 样本判异与控制限
  flows.py   核心流程补齐：生产入库送检 / 生成生产入库单（工单动作）、在库品质确认
  queries.py 报表管理的查询（/bp/q/<键>）
  misc.py    货架生成库位、设备组、列表工具、按策略的守卫
  api.py     接口；seed_bp.py 预置（控制图系数、判异规则）+ 演示数据
install(app) 在 app.build_app() 里调用一次。
"""
from ..i18n import _tr

DATASETS = (('bp_wo_prep', '工单产前准备确认', '生产管理', 'confirmed_at'), ('bp_notice_doc', '消息通知单', '安灯通知', 'sent_at'),
            ('bp_spc_sample', 'SPC 样本', '质量管理', 'time'), ('bp_lpn', 'LPN 注册', '标签打印', 'created_at'), ('bp_label', '生产标签台账', '标签打印', 'at'))


def _on_save(c, entity, rid, user, op):
    from . import common
    for fn in common.ON_SAVE.get(entity, ()):
        fn(c, rid, user, op)


def _on_action(c, entity, row, act, body, user, res):
    from . import common
    for fn in common.ON_ACTION.get((entity, act), ()):
        fn(c, row, body, user, res)


def _spec(out):
    from ..schema_bp import ACTION_FORMS, LIFECYCLE
    forms = {}
    for k, v in ACTION_FORMS.items():
        ent, act = k.split('.', 1)
        forms.setdefault(ent, {})[act] = [{**f, 'label': _tr(f['label']), **({'enum': {a: _tr(b) for a, b in f['enum'].items()}} if f.get('enum') else {})} for f in v]
    for e in out:
        lc = LIFECYCLE.get(e['name'])
        if lc and not e.get('lifecycle'):
            e['lifecycle'] = {'field': lc[0], 'states': {}, 'final': [], 'actions': {a: {'from': fr, 'to': None} for a, fr in lc[1].items()}}
        if e['name'] in forms:
            e['action_forms'] = {**(e.get('action_forms') or {}), **forms[e['name']]}
    for e in out:
        if e['name'] == 'andon':
            e['action_forms'] = {**(e.get('action_forms') or {}), 'pre_close': [{'name': 'note', 'label': _tr('处理结果')}],
                                 'reopen': [{'name': 'note', 'label': _tr('退回原因')}]}


# 删除时连明细一起删：实体 -> (状态字段, 允许删除的状态 | None = 任何状态, [(明细实体, 外键)])
CASCADE = {
    'bp_wo_prep': ('status', ('pending', 'partial', 'waived', 'none'), [('bp_wo_prep_line', 'prep')]),
    'bp_lb_rule': (None, None, [('bp_lb_rule_seg', 'rule'), ('bp_lb_serial', 'rule')]), 'bp_lb_convert': (None, None, [('bp_lb_convert_line', 'convert')]),
    'bp_lb_pool': (None, None, [('bp_lb_pool_no', 'pool')]), 'bp_rm_map': (None, None, [('bp_rm_map_line', 'map')]), 'bp_rm_qr': (None, None, [('bp_rm_qr_seg', 'qr')]),
    'bp_exc_type': (None, None, [('bp_exc_notify', 'etype')]), 'bp_shelf_life': (None, None, [('bp_shelf_life_step', 'plan')]),
    'bp_red_card': ('status', ('draft', 'released'), [('bp_red_card_item', 'card')]), 'bp_stock_qc': ('status', ('draft',), []), 'bp_spec': (None, None, [('bp_spec_line', 'spec')]),
    'bp_sku_type': (None, None, [('bp_sku_value', 'stype')]), 'bp_sku': (None, None, [('bp_sku_attr', 'sku')]), 'bp_dev_group': (None, None, [('bp_dev_group_item', 'group')]),
}


def _guard(entity, op, body, user, row):
    """动作按状态流转表检查当前状态（接口直接调也一样）；按策略的守卫（关单 / 入库）。"""
    from fastapi import HTTPException
    from ..schema_bp import LIFECYCLE
    if op == 'delete' and row and entity == 'work_order' and row.get('status') in ('draft', 'released', 'cancelled'):
        # 下达时自动带出的产前准备确认单和工单需求属于工单本身：还没投产的工单删除时一起删（已生成的标签号不删，照常拦下）
        from .. import db
        from ..schema import TABLES
        with db.engine.begin() as c:
            for sh in db.rows(c, 'bp_wo_prep', work_order=row['id']):
                c.execute(TABLES['bp_wo_prep_line'].delete().where(TABLES['bp_wo_prep_line'].c.prep == sh['id']))
            for ent in ('bp_wo_prep', 'bp_wo_tool_req', 'bp_wo_post_req', 'bp_wo_soft'):
                c.execute(TABLES[ent].delete().where(TABLES[ent].c.work_order == row['id']))
            t = TABLES['bp_wo_lbtype']
            c.execute(t.delete().where((t.c.work_order == row['id']) & ((t.c.generated == 0) | t.c.generated.is_(None))))
    if op == 'delete' and row and entity in CASCADE:
        from .. import db
        from ..schema import TABLES
        field, okst, kids = CASCADE[entity]
        if okst is not None and row.get(field) not in okst:
            raise HTTPException(400, _tr('已确认 / 已启用的单据不能删除'))
        with db.engine.begin() as c:
            for ent, fk in kids:
                c.execute(TABLES[ent].delete().where(TABLES[ent].c[fk] == row['id']))
        return None
    lc = LIFECYCLE.get(entity)
    if row and lc and op in lc[1] and row.get(lc[0]) not in lc[1][op]:
        from ..schema import BY_NAME
        f = next((x for x in BY_NAME[entity].fields if x.name == lc[0]), None)
        cur = row.get(lc[0])
        lab = _tr((f.enum or {}).get(cur, cur)) if f is not None and f.enum else cur
        raise HTTPException(409, _tr('当前状态“{s}”不能执行这个操作', s=lab))
    if entity == 'andon' and op == 'create' and body.get('bp_einfo') and not body.get('description'):          # 选了异常信息：问题描述默认用它的名称
        from .. import db
        with db.engine.connect() as c:
            body['description'] = (db.get(c, 'bp_exc_info', int(body['bp_einfo'])) or {}).get('name') or ''
    from .misc import policy_guard
    return policy_guard(entity, op, body, user, row)


def install(app):
    from .. import crud, schema
    from . import api, exc, flows, labels, misc, policy, prep, quality, queries  # noqa: F401  （登记实体动作和钩子）
    policy.install()
    app.include_router(api.router)
    for lst, fn in ((crud.SAVE_HOOKS, _on_save), (crud.ACTION_HOOKS, _on_action), (crud.GUARDS, _guard), (crud.LABEL_HOOKS, flows.progress_labels)):
        if fn not in lst:
            lst.append(fn)
    from ..wm import docs as wm_docs
    pre = wm_docs.PRE_POST.setdefault('wm_prod_in', [])
    if flows.prod_in_device_check not in pre:      # 立库已直接入库的件不再做生产入库（不受策略开关影响）
        pre.append(flows.prod_in_device_check)
    if misc.prod_in_check not in pre:              # 策略“生产入库前须有合格的成品检验”：在过账动作里查，所有过账入口都拦
        pre.append(misc.prod_in_check)
    if _spec not in schema.SPEC_HOOKS:
        schema.SPEC_HOOKS.append(_spec)
    from ..mes_ext import floor
    if prep.precheck_item not in floor.PRECHECK_HOOKS:
        floor.PRECHECK_HOOKS.append(prep.precheck_item)
    from ..impl import reports
    for key, label, module, tf in DATASETS:
        reports.dataset(key, label, module, key, time=tf)
