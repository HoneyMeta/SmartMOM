"""质量体系（qms）：在 SmartMOM 已有质量功能（检验、NCR、首检、冻结、返修、SPC、8D、PFMEA / 控制计划、MSA、量具、客诉、受控文件、ECN、
CSR / LPA / 4M / SCAR）之上补齐 QMS 产品的功能。实体在 smartmom/schema_qms_ext.py。

模块：
  common.py     条件组引擎、通知、钩子注册（crud.SAVE_HOOKS / ACTION_HOOKS）、/api/meta 的状态 → 动作和动作参数
  sampling.py   GB/T 2828.1 抽样查表、宽严度转换、跳检，接入采购收货的来料检验
  rules.py      严重度规则、时限与通知规则（8D 分步时限 / 升级 / 模拟 / 冲突检查）、让步会签路由 + 让步接收、处理方式、录入位置
  improve.py    CAPA（8D 扩展）、SCAR、保修、经验教训、召回、产品安全、法规符合性、CSR 文件、FMEA / 控制计划统计、LPA 得分
  audits.py     审核计划 / 不符合项 / 管理评审 / LPA 月计划 / 审核日历
  metrics.py    指标口径、质量目标、预警规则、质量成本、供应商绩效、客户记分卡、仪表板
  insp.py       检验业务组分派、领检、检验计划、测量触发规则、检验标准档案统计
  records.py    分层审核、4M 变更的状态动作
  process.py    4M 变更类型、过程能力、防错、应急计划、风险、记录控制
  training.py   培训申请 / 计划 / 记录 / 评价、资质状态、资质矩阵
  phase2.py     样品类型 / 样品管理、实验室、客户满意度
  ai_qms.py     AI 起草（规则版 + 大模型版）
  flows_qms.py  单据转换规则（docflow）
  jobs.py       后台作业
  api.py        接口
  seed_qms.py   标准预置 + 演示数据
install(app) 在 app.build_app() 里调用一次。
"""
from ..i18n import _tr  # noqa: F401


def install(app):
    import asyncio
    from .. import schema
    from . import (ai_qms, api, audits, common, flows_qms, improve, insp, jobs, metrics, phase2, process, records, rules, sampling, training)  # noqa: F401  （登记动作和钩子）
    app.include_router(api.router)
    common.install_hooks()
    rules.install()
    K = common
    K.wrap_action('purchase_receipt', 'post', after=sampling.after_post)
    K.wrap_action('purchase_receipt', 'settle', after=sampling.after_settle)
    from ..services import gates
    if process.poka_gate not in gates.REPORT_GATES:
        gates.REPORT_GATES.append(process.poka_gate)          # 防错联锁：失效的防错装置所在工位 / 工序不能报工
    for h in (common.spec_hook, rules.entry_spec):
        if h not in schema.SPEC_HOOKS:
            schema.SPEC_HOOKS.append(h)
    from ..services import ai_switch
    if not any(f[0] == ai_qms.FEATURE[0] for f in ai_switch.FEATURES):
        ai_switch.FEATURES.append(ai_qms.FEATURE)

    @app.on_event('startup')
    async def _qms_start():
        asyncio.create_task(jobs.loop())
