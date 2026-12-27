"""生产执行（mes 主题）：实体在 schema_mes_ext.py，迁移 v0700。

模块：
  common.py      公用：通知、安灯、员工 / 班次查找、AI 文案（规则版 + 大模型润色）
  roster.py      班组类别、排班计划（轮班 / 倒班生成、分配任务、饱和度）、排班日历（周 / 月、班组 / 个人 / 分类、批量排班、冲突检测）、技能矩阵 / 工作站授权
  people.py      计件绩效（人员 / 班组分摊 / 单价）、工时规则、我的绩效、换班交接（预填、双签、遗留事项、漏交接检测、摘要）
  floor.py       派工（下发 / 接收 / 拒收 / 开工 / 暂停 / 恢复 / 终止 / 插单 / 按计划派工 / 推荐）、开工预校验、客户遏制、生产计划、工单变更、
                 工序流转与流转卡、生产批次（拆分 / 合并 / 谱系 / 隔离）、用料清单、入库 / 退料申请（WMS）
  errorproof.py  上料防错（扫码解析、BOM / 批次 / 效期 / 合格供方 / 冻结）、防错装置验证 / 失效 / 旁路审批与到期、样品
  andon_route.py 联系组、告警人员、安灯路由（按顺序和间隔升级，多渠道）、通知模板
  masters.py     料箱（装箱 / 清空 / 移位）、主数据订阅同步（料箱类别 / 类型、物料分类）、层级、工站标签
  esop.py        作业指导发布 / 推送 / 覆盖矩阵 / 阅读确认；工艺参数包（生效、复制新版、下发、IoT 越限报警）
  boards.py      生产 / 质量 / 库存报表、班组看板、停机统计、人员绩效、SPC 监控；现场调度（指挥中心 / 收件箱 / 交接监控）；协同日志
  terminal.py    终端上岗登录（人脸 / 工牌 / PIN / 账号）、登录策略、终端注册 / 心跳 / 远程命令 / 激活码 / 版本
  envmon.py      环境监测：点位、限值、采集映射 / 网关推送、预警超限、自动安灯
  flows_mes.py   单据转换规则（docflow）：生产计划 → 生产工单、生产工单 → 入库申请
  seed_mes.py    演示数据（只在演示库）
install(app) 在 app.build_app() 里调用一次。
"""
from ..i18n import _tr  # noqa: F401


def _spec(out):
    """/api/meta：给本主题的实体（和补了动作的已有实体）加 lifecycle（动作可用状态）与 action_forms（动作参数表单）。"""
    from ..schema_mes_ext import ACTION_FORMS, LIFECYCLE
    forms = {}
    for k, v in ACTION_FORMS.items():
        ent, act = k.split('.', 1)
        forms.setdefault(ent, {})[act] = v
    for e in out:
        lc = LIFECYCLE.get(e['name'])
        if lc and not e.get('lifecycle'):
            e['lifecycle'] = {'field': lc[0], 'actions': {a: {'from': fr} for a, fr in lc[1].items()}}
        if e['name'] in forms:
            e['action_forms'] = {**(e.get('action_forms') or {}), **forms[e['name']]}


def install(app):
    import asyncio
    from .. import crud, schema
    from . import (andon_route, boards, envmon, errorproof, esop, floor, masters, people, roster, terminal)  # noqa: F401  （登记实体动作和钩子）
    for m in (roster, people, floor, errorproof, andon_route, masters, esop, boards, terminal, envmon):
        if getattr(m, 'router', None) is not None:
            app.include_router(m.router)
    if _spec not in schema.SPEC_HOOKS:
        schema.SPEC_HOOKS.append(_spec)
    from .common import on_delete, on_save
    if on_save not in crud.SAVE_HOOKS:
        crud.SAVE_HOOKS.append(on_save)
    if on_delete not in crud.DELETE_HOOKS:
        crud.DELETE_HOOKS.append(on_delete)
    # 工单工序增删改的规则（工单状态、开工后锁定、顺序不重复、调整后重排可开工 / 重新排产）
    if floor.op_before_update not in crud.BEFORE_UPDATE:
        crud.BEFORE_UPDATE.append(floor.op_before_update)
    if floor.op_saved not in crud.SAVE_HOOKS:
        crud.SAVE_HOOKS.append(floor.op_saved)
    if floor.op_before_delete not in crud.DELETE_HOOKS:
        crud.DELETE_HOOKS.append(floor.op_before_delete)
    if floor.op_deleted not in crud.AFTER_DELETE:
        crud.AFTER_DELETE.append(floor.op_deleted)
    from . import flows_mes
    flows_mes.register()

    @app.on_event('startup')
    async def _mes_start():
        from .common import loop
        asyncio.create_task(loop())
