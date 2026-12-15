"""设备运维与健康（eam 主题）：实体在 schema_eam_ext.py，迁移 v0720（一期）/ v0721（二期）。

模块：
  common.py     公用：保存 / 删除钩子分发、后台周期任务、通知、大模型 JSON（没配时调用方走规则版）
  settings.py   基础设置：树形档案防环、维护团队人数、模具类型计数器、寿命策略、设备 BOM / 结构实例、运行小时累计、AI 生成部件
  inspect.py    点检 / 巡检 / 保养：检查项判定、模板、巡检点 / 路线、计划生成工单、执行 / 提交 / 复核、异常处理、整改、逾期
  repair.py     故障申报、维修申请审批与费用、领用申请审批出库、备件入库验收
  tooling.py    模具领用与归还、寿命策略匹配、模次寿命、寿命事先通知、发布到主数据中心
  safety.py     作业许可证、特种设备、LOTO、事故事件、隐患、安全培训证书
  asset.py      资产卡片、入库验收转固、调拨移交、报废处置、折旧、期间对账
  alarm.py      评估规则（测点告警）：条件 × 触发 / 降噪 × 动作，后台评估
  phm.py        PHM：特征、算法类型、预测模型 / 实例运行（退化拟合 / 威布尔）、预测结果、设备健康、劣化 / 风险 / 数据健康、模型评估、备件需求预测、价值追踪
  phm_case.py   诊断案例、维护建议（下推 EAM + 回写）、故障模式统计、关键度评估
  scada.py      组态画面（设计 / 运行 / 分享）、大屏参数配置
  iot.py        物联网（FastBee）：连接（开放平台连接器 / 内置模拟）、同步、映射、遥测拉取、实例监控、历史记录、运行看板
  reports.py    可靠性分析、维修 / 成本 / 工时统计、效能对标；报表设计器数据集
  flows_eam.py  单据转换规则（docflow）
  seed_eam.py   演示数据（只在演示库）
install(app) 在 app.build_app() 里调用一次。
"""
from ..i18n import _tr  # noqa: F401


def _spec(out):
    """/api/meta：给本主题的实体（和补了动作的已有实体）加 lifecycle（动作可用状态）与 action_forms（动作参数表单）。"""
    from ..schema_eam_ext import ACTION_FORMS, LIFECYCLE
    for e in out:
        lc = LIFECYCLE.get(e['name'])
        if lc and not e.get('lifecycle'):
            e['lifecycle'] = {'field': lc[0], 'actions': {a: {'from': fr} for a, fr in lc[1].items()}}
        if e['name'] in ACTION_FORMS:
            e['action_forms'] = {**(e.get('action_forms') or {}), **ACTION_FORMS[e['name']]}


def install(app):
    import asyncio
    from .. import crud, schema
    from . import asset, inspect, repair, safety, settings, tooling  # noqa: F401  （登记实体动作和钩子）
    from . import alarm, iot, phm, phm_case, reports, scada  # noqa: F401
    for m in (inspect, repair, tooling, asset, alarm, iot, reports, phm, scada):
        if getattr(m, 'router', None) is not None:
            app.include_router(m.router)
    if _spec not in schema.SPEC_HOOKS:
        schema.SPEC_HOOKS.append(_spec)
    from .common import on_delete, on_save
    if on_save not in crud.SAVE_HOOKS:
        crud.SAVE_HOOKS.append(on_save)
    if on_delete not in crud.DELETE_HOOKS:
        crud.DELETE_HOOKS.append(on_delete)
    repair.install_hooks()
    phm_case.install_hooks()
    from . import flows_eam
    flows_eam.register()
    reports.register_datasets()

    @app.on_event('startup')
    async def _eam_start():
        import logging
        from .. import db
        try:
            with db.engine.begin() as c:
                phm.ensure_algos(c)
        except Exception:      # noqa: BLE001
            logging.getLogger('mes.eam').exception('eam start')
        from .common import loop
        asyncio.create_task(loop())
        asyncio.create_task(alarm.loop())
