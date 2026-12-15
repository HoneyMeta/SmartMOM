"""仓储物流（wms 主题；实体 schema_wm.py，迁移 v0790_wms.py，说明 docs/dev/wms.md）。

  stockops.py  过账底座：库位精确落点、状态库存（待检 / 不良 / 冻结 / 在途）、货主库存（寄售 / 客供）、即时库存字段刷新；挂 move() 的 MOVE_CHECKS / MOVE_AFTER
  guards.py    过账检查：仓库启用 / 初始化、库位锁定、全仓盘点冻结、负库存、冻结 / 过期批次、非良品、容量、批次管控、已月结期间
  params.py    参数页（上架 / 出库 / 作业流程 / 库存控制 / 盘点 / 库存参数 / 序列号控制 / 序列号规则 / 预警 / 设备对接）+ 按仓库 / 物料类型 / 单据覆盖
  strategy.py  上架推荐、出库分配（FIFO / FEFO / LIFO / 指定批次 + 下架库位规则）
  docs.py      通用单据引擎 + 生产入库 / 其他入库 / 其他出库 / 报废 / 调拨 / 调拨申请 / 移库 / 调整 / 状态转换 / 组装拆卸 / 属性变更 / 盘盈盘亏 / 期初 / 冻结
  count.py     盘点方案、盘点单、复盘、差异报告、循环盘点计划
  tasks.py     收货作业、上架任务、波次、拣货、发货作业、补货
  device.py    搬运任务（RCS 下发 / 回调 / 内置模拟）、设备监控、告警、区域管控、接口日志、点位映射、载具
  serial.py    序列号控制 / 规则 / 台账（扩展一件一码）
  reports.py   可用库存、呆滞、周转、ABC、在途差异、库龄、安全库存、收发存（期末结账）、效期预警、批次台账、特殊库存（快照实体）
  master.py    启用仓库 / 结束初始化、库区 / 库位 / 库存组织统计、品牌、物料赋码、物料仓储策略、销售退货判定入库、按批次冲减退货、检验判定 → 状态转换
  presets.py   标准预置（库存状态、收发类型）；seed_wm.py 演示数据；flows_wm.py 单据转换规则；ai_wm.py AI 分析；api.py 接口 + 列表工具按钮
install(app) 在 app.build_app() 里调用一次。
"""
import logging

import sqlalchemy as sa

from ..i18n import _tr

log = logging.getLogger('mes.wm')

# 报表数据集（报表设计器 / 报表中心 / 订阅推送 / 预警规则的指标源）
DATASETS = (('stock', '即时库存', '仓储物流', 'updated_at'), ('wm_avail', '可用库存', '仓储物流', 'calc_at'), ('wm_rpt_stale', '呆滞料分析', '仓储物流', 'gen_at'),
            ('wm_rpt_turnover', '库存周转率', '仓储物流', 'gen_at'), ('wm_rpt_abc', '库存分类分析', '仓储物流', 'gen_at'), ('wm_rpt_transit', '在途调拨差异', '仓储物流', 'gen_at'),
            ('wm_rpt_age', '库龄分析', '仓储物流', 'gen_at'), ('wm_rpt_safety', '安全库存统计', '仓储物流', 'gen_at'), ('wm_rpt_io', '收发存汇总表', '仓储物流', 'gen_at'),
            ('wm_expiry', '效期预警', '仓储物流', 'calc_at'), ('wm_lot_ledger', '批次台账', '仓储物流', 'calc_at'), ('wm_special', '特殊库存', '仓储物流', 'calc_at'),
            ('wm_count_report', '盘点差异报告', '仓储物流', 'gen_at'), ('wm_transit', '在途库存', '仓储物流', 'out_date'), ('wm_pick', '拣货任务', '仓储物流', 'created_at'),
            ('wm_putaway', '上架任务', '仓储物流', 'created_at'), ('wm_rcv_task', '收货作业', '仓储物流', 'created_at'), ('wm_carry', '搬运任务', '仓储物流', 'created_at'))


def _form_field(f):
    from ..i18n import _tr as tr
    return {**f, 'label': tr(f['label']), **({'hint': tr(f['hint'])} if f.get('hint') else {}),
            **({'enum': {a: tr(b) for a, b in f['enum'].items()}} if f.get('enum') else {})}


def _spec(out):
    """/api/meta：页签、默认表单分组、动作可用状态（按动作指定字段）、动作参数表单。"""
    from ..i18n import _tr as tr
    from ..schema_wm import ACTION_FORMS, DOCS, EXTRA_TABS, FORMS, LIFECYCLE, TABS
    from . import docs
    forms = {}
    for k, v in ACTION_FORMS.items():
        ent, act = k.split('.', 1)
        forms.setdefault(ent, {})[act] = [_form_field(f) for f in v]
    gen = {'reject': [{'name': 'note', 'label': tr('驳回意见'), 't': 'str'}], 'void': [{'name': 'note', 'label': tr('作废原因'), 't': 'str'}],
           'red': [{'name': 'reason', 'label': tr('冲销原因'), 't': 'str'}]}
    for e in out:
        n = e['name']
        tabs = TABS.get(n)
        if tabs and not e.get('tabs'):
            e['tabs'] = [{'key': k, 'label': tr(lab), **({'filter': x['filter']} if x.get('filter') else {}), **({'view': x['view']} if x.get('view') else {})}
                         for k, lab, x in tabs]
        if n in EXTRA_TABS:
            have = {t['key'] for t in e.get('tabs') or []}
            base = e.get('tabs') or [{'key': 'all', 'label': tr('全部')}]
            e['tabs'] = base + [{'key': k, 'label': tr(lab), **({'filter': x['filter']} if x.get('filter') else {}), **({'view': x['view']} if x.get('view') else {})}
                                for k, lab, x in EXTRA_TABS[n] if k not in have]
        groups = FORMS.get(n)
        if groups and not (e.get('form') or {}).get('groups'):
            e['form'] = {**(e.get('form') or {}), 'groups': [{'title': tr(t), 'fields': fs} for t, fs in groups]}
        if n in DOCS or n in LIFECYCLE or n == 'wm_init':
            lc = docs.lc_of(n)
            if lc:
                main = next(iter(lc.values()))[0]
                acts = {a: {'from': ok, 'field': f, 'to': None} for a, (f, ok) in lc.items()}
                for a, x in acts.items():
                    once = docs.once_of(n, a)            # 过账 / 调出：还要看执行状态 / 在途进度（界面按钮跟着隐藏）
                    if once:
                        x['also'] = {once[0]: list(once[1])}
                e['lifecycle'] = {'field': main, 'states': {}, 'final': [], 'actions': acts}
        af = {**({a: gen[a] for a in gen if a in (e.get('actions') or {})} if n in DOCS else {}), **forms.get(n, {})}
        if af:
            e['action_forms'] = {**(e.get('action_forms') or {}), **af}


def _guard(entity, op, body, user, row):
    """动作按状态流转表检查（接口直接调也拦）；删除：草稿单据连明细一起删，已生效的不能删。"""
    from fastapi import HTTPException
    from .. import db
    from ..schema import TABLES
    from ..schema_wm import CASCADE
    from . import count, docs, master
    for g in (docs.guard, count.guard_line, master.status_guard):
        r = g(entity, op, body, user, row)
        if r is not None:
            return r
    if op != 'delete' or entity not in CASCADE or not row:
        return None
    field, okst, kids = CASCADE[entity]
    if okst is not None and row.get(field) not in okst:
        raise HTTPException(400, _tr('已生效的单据不能删除，请用“作废 / 红冲 / 取消”'))
    with db.engine.begin() as c:
        for ent, fk in kids:
            t = TABLES[ent]
            c.execute(t.delete().where(t.c[fk] == row['id']))
    return None


def _on_save(c, entity, rid, user, op):
    from . import device, docs, master, serial, tasks
    if not entity:
        return
    docs.on_save(c, entity, rid, user, op)
    if entity == 'wm_mat_policy':
        master.policy_saved(c, rid, user, op)
    elif entity == 'wm_point_map':
        device.pm_saved(c, rid, user, op)
    elif entity in ('supplier_return', 'supplier_return_line'):
        from .. import db
        sid = rid if entity == 'supplier_return' else (db.get(c, 'supplier_return_line', rid) or {}).get('supplier_return')
        if sid:
            master.sret_saved(c, sid, user, op)
    elif entity == 'os_return':
        master.osr_saved(c, rid, user, op)
    elif entity == 'insp_record':
        master.insp_saved(c, rid, user, op)
    elif entity == 'storage_area':
        master.area_stats(c, rid)
    elif entity in tasks.SRC_IN and op == 'create':
        from . import params as P
        if P.on(c, 'wm_flow_rcv_auto'):
            tasks.gen_rcv(c, entity, rid, user)
    if entity.endswith('_line') and entity.startswith('wm_'):
        from .. import db
        ln = db.get(c, entity, rid)
        if ln and ln.get('sns'):
            serial.check_line(c, entity[:-5], ln)


def _on_action(c, entity, row, act, body, user, res):
    from . import master, params as P, tasks
    master.on_inspection(c, entity, row, act, body, user, res)
    master.on_erp_action(c, entity, row, act, body, user, res)
    if entity in ('wm_prod_in', 'wm_misc_in') and act in ('submit', 'approve') and P.on(c, 'wm_flow_rcv_auto'):
        tasks.gen_rcv(c, entity, row['id'], user)


PRICED = ('wm_misc_in', 'wm_init', 'wm_count_adj', 'wm_assembly', 'wm_adjust', 'wm_prod_in')


def _price_hook(c, t):
    """内置 ERP 存货计价：仓储单据的入库按单据上的单位成本计价（库存参数“入库计价取价”= 单据单价优先）。"""
    if t.get('wm_doc') in PRICED and t.get('wm_cost') not in (None, 0):
        from . import params as P
        if P.p(c, 'wm_cost_basis') == 'doc':
            return float(t['wm_cost']), _tr('单据单价 {ref}', ref=t.get('ref_doc') or '')
    return None


def _ai_action(entity):
    def fn(c, row, body, user):
        from . import ai_wm
        return {'msg': _tr('AI 分析完成'), 'text': ai_wm.analyze(c, entity, row)}
    return fn


def register_views():
    from datetime import timedelta
    from ..crud import view
    from ..db import clock
    from ..schema_wm import DOCS

    def V(ent, name, label, fn):
        view(ent, name, label)(fn)
    for ent in DOCS:
        V(ent, 'wm_todo', _tr('待执行'), lambda t: (t.c.status == 'approved') & (t.c.exec_status.in_(('todo', 'partial'))))
    V('wm_prod_in', 'wm_byproduct', _tr('副产品与返修'), lambda t: t.c.doc_type.in_(('byproduct', 'rework')))
    V('wm_prod_in', 'wm_lowpass', _tr('合格率异常'), lambda t: t.c.pass_rate < 95)
    V('wm_scrap', 'wm_big_scrap', _tr('大额待批'), lambda t: (t.c.appr_level >= 2) & (t.c.status == 'submitted'))
    V('wm_scrap', 'wm_has_ncr', _tr('挂 NCR'), lambda t: t.c.ncr.isnot(None))
    V('wm_transfer_req', 'wm_urgent_req', _tr('紧急与高优先'), lambda t: t.c.priority.in_(('high', 'urgent')) | (t.c.doc_type == 'urgent'))
    V('wm_transit', 'wm_overdue', _tr('超期未到'), lambda t: (t.c.overdue_days > 0) & (t.c.qty_transit > 0))
    V('wm_status_conv', 'wm_qc_exc', _tr('质检例外'), lambda t: t.c.exc_reason.isnot(None) & (t.c.exc_reason != ''))
    V('wm_attr_change', 'wm_lot_chg', _tr('批号变更'), lambda t: t.c.doc_type.in_(('lot', 'both')))
    V('wm_attr_change', 'wm_owner_chg', _tr('货主变更'), lambda t: t.c.doc_type.in_(('owner', 'both')))
    V('wm_init', 'wm_init_todo', _tr('待审核'), lambda t: t.c.status.in_(('draft', 'submitted')))
    V('wm_count_plan', 'wm_plan_gen', _tr('已生成盘点单'), lambda t: t.c.count_n > 0)
    V('wm_count', 'wm_has_diff', _tr('有差异'), lambda t: t.c.diff_n > 0)
    V('wm_recount', 'wm_incons', _tr('两轮不一致'), lambda t: t.c.consist_pct < 100)
    V('wm_recount', 'wm_recount_open', _tr('未完成'), lambda t: t.c.progress.in_(('todo', 'counting')))
    V('wm_cycle_plan', 'wm_cycle_soon', _tr('7 天内应盘'), lambda t: (t.c.days_to_next >= 0) & (t.c.days_to_next <= 7))
    V('wm_cycle_plan', 'wm_cycle_overdue', _tr('已逾期未盘'), lambda t: t.c.overdue_days > 0)
    V('wm_count_report', 'wm_over_threshold', _tr('超阈值差异'), lambda t: t.c.max_line_pct > t.c.threshold)
    for ent in ('wm_rcv_task', 'wm_putaway', 'wm_pick'):
        V(ent, 'wm_task_open', _tr('未完成'), lambda t: t.c.task_status.in_(('todo', 'doing', 'hold')))
    V('wm_rcv_task', 'wm_nolot', _tr('批次待录入'), lambda t: t.c.task_status.in_(('todo', 'doing', 'hold')) & ((t.c.lot.is_(None)) | (t.c.lot == '')))
    V('wm_wave', 'wm_wave_picking', _tr('拣货中'), lambda t: t.c.wave_status.in_(('released', 'picking')))
    V('wm_wave', 'wm_wave_short', _tr('有缺货'), lambda t: t.c.short_n > 0)
    V('wm_pick', 'wm_pick_short', _tr('短拣与异常'), lambda t: (t.c.qty_short > 0) | (t.c.loc_diff.is_(True)) | (t.c.task_status == 'hold'))
    V('wm_carry', 'wm_carry_timeout', _tr('回报超时'), lambda t: t.c.carry_status.in_(('sent', 'running')) & (
        sa.func.coalesce(t.c.last_report_at, t.c.sent_at) < clock.now() - timedelta(minutes=10)))
    V('wm_robot', 'wm_robot_bad', _tr('故障与离线'), lambda t: t.c.run_state.in_(('fault', 'offline')) | (t.c.network == 'offline'))
    V('wm_robot', 'wm_robot_low', _tr('电量低于 20%'), lambda t: t.c.battery < 20)
    V('wm_zone_ctrl', 'wm_zone_on', _tr('管控中'), lambda t: t.c.ctrl_status != 'normal')
    V('wm_mat_policy', 'wm_long_lead', _tr('长提前期'), lambda t: t.c.lead_max >= 30)
    V('wm_avail', 'wm_avail_short', _tr('安全库存不足'), lambda t: t.c.gap > 0)
    V('wm_avail', 'wm_avail_soft', _tr('含软预留'), lambda t: t.c.soft > 0)
    V('wm_avail', 'wm_avail_frozen', _tr('冻结占用'), lambda t: t.c.frozen > 0)
    V('wm_rpt_stale', 'wm_idle180', _tr('呆滞半年以上'), lambda t: t.c.idle_days >= 180)
    V('wm_rpt_stale', 'wm_idle365', _tr('呆滞一年以上'), lambda t: t.c.idle_days >= 365)
    V('wm_rpt_turnover', 'wm_turn_lt2', _tr('周转率 < 2 次'), lambda t: t.c.turnover < 2)
    V('wm_rpt_turnover', 'wm_turn_2_6', _tr('周转率 2 ~ 6 次'), lambda t: (t.c.turnover >= 2) & (t.c.turnover <= 6))
    V('wm_rpt_turnover', 'wm_turn_gt6', _tr('周转率 > 6 次'), lambda t: t.c.turnover > 6)
    V('wm_rpt_turnover', 'wm_turn_d120', _tr('周转天数 > 120 天'), lambda t: t.c.turn_days > 120)
    V('wm_rpt_transit', 'wm_transit30', _tr('在途超 30 天'), lambda t: t.c.transit_days > 30)
    V('wm_rpt_transit', 'wm_transit_big', _tr('大额挂账'), lambda t: t.c.amount >= 10000)
    V('wm_rpt_age', 'wm_raw_aux', _tr('原料与包材'), lambda t: t.c.mtype.in_(('raw', 'aux', 'consumable')))
    V('wm_rpt_age', 'wm_semi_fg', _tr('半成品与成品'), lambda t: t.c.mtype.in_(('semi', 'fg')))
    V('wm_rpt_age', 'wm_age_over', _tr('长库龄超标'), lambda t: t.c.over90_pct > 30)
    V('wm_rpt_safety', 'wm_has_gap', _tr('有缺口'), lambda t: t.c.gap > 0)
    V('wm_expiry', 'wm_near', _tr('临期'), lambda t: t.c.level.in_(('d7', 'd30')))
    V('wm_lot_ledger', 'wm_lot_exp', _tr('效期管控'), lambda t: t.c.expiry.isnot(None))
    V('stock', 'wm_has_avail', _tr('有可用量'), lambda t: t.c.wm_avail > 0)
    V('stock', 'wm_stale_near', _tr('呆滞与临期'), lambda t: t.c.wm_health.in_(('stale', 'near')))
    V('stock', 'wm_lotted', _tr('批次库存'), lambda t: t.c.lot.isnot(None) & (t.c.lot != ''))
    V('stock', 'wm_qc_ng', _tr('待检与不良'), lambda t: (t.c.wm_qc > 0) | (t.c.wm_ng > 0))
    V('storage_area', 'wm_area_full', _tr('占用率 ≥ 90%'), lambda t: t.c.wm_occ_pct >= 90)
    V('part', 'wm_in_warranty', _tr('保修期内'), lambda t: t.c.wm_warranty >= clock.now().date())
    V('os_issue', 'wm_os_out', _tr('在外未回货'), lambda t: (t.c.status == 'posted') & (t.c.kind != 'return'))
    V('os_receipt', 'wm_os_qc', _tr('待检未放行'), lambda t: t.c.insp_status.in_(('pending', 'inspecting')) & (t.c.status != 'posted'))
    V('os_receipt', 'wm_os_todo', _tr('待入库'), lambda t: t.c.status.in_(('draft', 'inspecting')))


_TICK = {'n': 0}


def jobs(tick=0):
    """后台作业：模拟 RCS（每轮）、收货待办 / 补货 / 循环盘点 / 到期解冻 / 在途 / 委外超期 / 自动冻结（每 5 轮）、报表快照（按参数间隔）、每天一次预警推送。"""
    from datetime import datetime
    from .. import db
    from . import common as K, count, device, docs, master, params as P, reports, tasks
    with db.engine.begin() as c:
        if not P.on(c, 'wm_jobs'):
            return
        device.sim_job(c)
        if tick % 5:
            return
        tasks.gen_all_rcv(c)
        if P.on(c, 'wm_replen_auto'):
            tasks.gen_replen(c)
        count.cycle_job(c)
        docs.auto_unfreeze(c)
        reports.refresh_transit(c)
        master.os_issue_overdue(c)
        master.rd_stats(c)
        last = db.setting(c, 'wm_rpt_at')
        due = not last or (K.now() - datetime.fromisoformat(last)).total_seconds() >= P.pi(c, 'wm_rpt_min') * 60
        if due:
            reports.refresh_all(c)
            master.area_stats(c)
            master.org_stats(c)
            master.brand_stats(c)
            if P.on(c, 'wm_exp_auto_freeze'):
                reports.exp_auto_freeze(c)
        if P.on(c, 'wm_alert_on') and db.setting(c, 'wm_alert_day') != K.today().isoformat():
            alerts(c)
            db.set_setting(c, 'wm_alert_day', K.today().isoformat(), _tr('仓储：今天已推送预警'))


def alerts(c):
    from .. import db
    from ..schema import TABLES
    from . import common as K, params as P
    n_exp = len(db.rows(c, 'wm_expiry', TABLES['wm_expiry'].c.level.in_(('expired', 'd7', 'd30'))))
    n_safe = len(db.rows(c, 'wm_rpt_safety', TABLES['wm_rpt_safety'].c.supply.in_(('short', 'tight'))))
    n_tr = len(db.rows(c, 'wm_transit', TABLES['wm_transit'].c.overdue_days > 0, TABLES['wm_transit'].c.qty_transit > 0))
    n_cy = len(db.rows(c, 'wm_cycle_plan', TABLES['wm_cycle_plan'].c.overdue_days > 0))
    n_area = len(db.rows(c, 'storage_area', TABLES['storage_area'].c.wm_occ_pct >= P.pf(c, 'wm_alert_area_pct')))
    parts = [(n_exp, _tr('临期 / 过期批次 {n} 个'), '/e/wm_expiry'), (n_safe, _tr('低于安全库存 {n} 项'), '/e/wm_rpt_safety'), (n_tr, _tr('在途超期 {n} 条'), '/e/wm_transit'),
             (n_cy, _tr('循环盘点逾期 {n} 个计划'), '/e/wm_cycle_plan'), (n_area, _tr('库区满载 {n} 个'), '/e/storage_area')]
    txt = [p[1].format(n=p[0]) for p in parts if p[0]]
    if txt:
        K.notify(c, _tr('仓储预警：{t}', t='; '.join(txt))[:190], '\n'.join(f'{t} → {p[2]}' for t, p in zip(txt, [p for p in parts if p[0]])),
                 role=P.p(c, 'wm_alert_role'), link='/wm', level='warn')
    return len(txt)


_REG = {'done': False}


def register():
    """登记实体动作 / 钩子 / 过账检查 / 单据转换规则 / 视图 / 数据集（不需要应用对象；只做一次）。
    演示数据可能在建应用之前就跑（seed.run 先于 build_app），所以种子里也先调它。"""
    if _REG['done']:
        return
    _REG['done'] = True
    from .. import crud, schema
    from ..services import warehouse
    from . import api, count, device, docs, flows_wm, guards, master, queries, serial, stockops, tasks  # noqa: F401  （登记实体动作和工具按钮）
    from .ai_wm import FEATURE, FN
    docs.register()
    for lst, fn in ((crud.SAVE_HOOKS, _on_save), (crud.ACTION_HOOKS, _on_action), (crud.GUARDS, _guard)):
        if fn not in lst:
            lst.append(fn)
    if _spec not in schema.SPEC_HOOKS:
        schema.SPEC_HOOKS.append(_spec)
    for ent in FN:
        crud.ACTIONS[(ent, 'ai')] = _ai_action(ent)
    for lst, fn in ((warehouse.MOVE_CHECKS, guards.check), (warehouse.MOVE_CHECKS, stockops.before_move), (warehouse.MOVE_AFTER, stockops.after_move)):
        if fn not in lst:
            lst.append(fn)
    flows_wm.register()
    register_views()
    from ..erp import cost
    if _price_hook not in cost.PRICE_HOOKS:
        cost.PRICE_HOOKS.append(_price_hook)
    from ..impl import reports
    for key, label, module, tf in DATASETS:
        reports.dataset(key, label, module, key, time=tf)
    from ..services import ai_switch
    if not any(f[0] == FEATURE[0] for f in ai_switch.FEATURES):
        ai_switch.FEATURES.append(FEATURE)
        ai_switch.LABEL[FEATURE[0]] = FEATURE[1]


def install(app):
    import asyncio
    from . import api
    register()
    app.include_router(api.router)

    @app.on_event('startup')
    async def _wm_start():
        from .. import db
        from . import presets
        try:
            with db.engine.begin() as c:
                presets.run(c)
        except Exception:      # noqa: BLE001
            log.exception('wm presets')

        async def loop():
            await asyncio.sleep(90)
            while True:
                _TICK['n'] += 1
                try:
                    await asyncio.to_thread(jobs, _TICK['n'])
                except Exception:   # noqa: BLE001
                    log.exception('wm jobs')
                await asyncio.sleep(60)
        asyncio.create_task(loop())
