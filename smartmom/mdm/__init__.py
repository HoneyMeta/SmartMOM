"""主数据中心（mdm 主题）：实体在 schema_mdm.py，迁移 v0730 / v0731，说明 docs/dev/mdm.md。

模块：
  common.py    钩子分发、后台任务、列表工具按钮、计数器、树形层级、档案生命周期（提交审核 / 审批 / 发布 / 冻结 / 解冻 / 归档、冻结档禁止引用）
  settings.py  应用设置（建档规则、发布 / 分发 / 冻结归档 / 查重 / 客商统一 / 同步 / 日历 / 组织管控 / ERP / 治理策略）与审批流程联动
  calendar.py  工厂日历计算（班次、班制轮转、节假日 / 调休、周期休息日、日历例外、维护窗口）+ 接到排班 / 公式 / 排产 / MRP
  org.py       组织树（全路径、职能、版本）、岗位、人员（开通账号）、班组人数、用户 ↔ 人员 ↔ 组织对账（同步日志）、结构同步
  facility.py  工厂、工作中心（日历产能）、仓库 / 库区 / 库位（批量生成、限制出库拦截）
  material.py  物料 / 产品分类、制造 BOM（版本、生效、比较、同步到 BOM）、物料替代方案（按策略分配）、标准工时库（从工艺路线生成）
  assets.py    设备 / 模具扩展、检具 / 刀具类型与分类、载具（料箱 / 托盘 / 料架 …）
  codes.py     停机原因（同步 MES、AI 归类）、文档类型（受控文件）、变更类型、客户 / 供应商分类、客商统一
  refdata.py   参考数据：证件校验、币种 / 汇率换算、付款条件到期日、语言、时区、项目、事件类型（载荷版本）
  dist.py      分发订阅 / 批次 / 投递（重试、回执、超时）、交叉引用、从 ERP 同步（集成中心作业）
  govern.py    查重（实时 / 批量）、合并（字段存活、引用改指、审批）、治理任务、例外处理、完整性检查、质量评分
  overview.py  主数据仪表板
  seed_mdm.py  标准预置（任何安装）+ 演示数据（只在演示库）
"""
from ..i18n import _tr  # noqa: F401


def _spec(out):
    """/api/meta：页签（tabs）、列表工具按钮（tools）、默认表单分组（form）、动作可用状态（lifecycle，按动作指定字段）、币别选项。"""
    from ..i18n import _tr as tr
    from ..schema_mdm import FORMS, MD_FROM, STD_TABS, TABS
    from . import common, refdata
    lc = common.lc_entities()
    cur = refdata.currency_options()
    for e in out:
        n = e['name']
        tabs = TABS.get(n) or (STD_TABS if n in lc else None)
        if tabs and not e.get('tabs'):
            e['tabs'] = [{'key': k, 'label': tr(lab), **({'filter': x['filter']} if x.get('filter') else {}), **({'view': x['view']} if x.get('view') else {})}
                         for k, lab, x in tabs]
        if n in common.TOOLS:
            e['tools'] = [{'key': k, 'label': tr(v[0]), 'form': [_form_field(f, tr) for f in v[2]], 'perm': v[3]} for k, v in common.TOOLS[n].items()]
        groups = FORMS.get(n)
        if groups and not (e.get('form') or {}).get('groups'):
            e['form'] = {**(e.get('form') or {}), 'groups': [{'title': tr(t), 'fields': fs} for t, fs in groups]}
        if n in lc:
            life = e.get('lifecycle') or {'field': 'md_status', 'actions': {}}
            for a, fr in MD_FROM.items():
                life['actions'].setdefault(a, {'from': fr, 'field': 'md_status'})
            e['lifecycle'] = life
        if cur:
            for f in e['fields']:
                if f['name'] in ('currency', 'reg_currency') and f.get('t') == 'str':
                    f['t'], f['enum'] = 'enum', dict(cur)


def _form_field(f, tr):
    from ..schema import BY_NAME
    out = {**f, 'label': tr(f['label'])}
    if f.get('enum_from') == 'domains':
        from .govern import DOMAINS
        extra = ['plant', 'location', 'material_category', 'partner_category', 'currency', 'country', 'bank']
        out['enum'] = {e: tr(BY_NAME[e].label) for e in DOMAINS + extra if e in BY_NAME}
        out.pop('enum_from', None)
    return out


def install(app):
    import asyncio
    from .. import crud, schema
    from . import api, assets, calendar, codes, common, dist, facility, govern, material, org, overview, refdata, settings  # noqa: F401  （登记钩子 / 动作）
    for m in (api, calendar, org, facility, material, assets, codes, refdata, dist, govern, overview):
        if getattr(m, 'router', None) is not None:
            app.include_router(m.router)
    if _spec not in schema.SPEC_HOOKS:
        schema.SPEC_HOOKS.append(_spec)
    common.lc_entities()
    for h, lst in ((common.on_save, crud.SAVE_HOOKS), (common.on_delete, crud.DELETE_HOOKS), (common.on_action, crud.ACTION_HOOKS), (material.base_changed, crud.BEFORE_UPDATE)):
        if h not in lst:
            lst.append(h)
    for g in (common.guard, facility.guard, material.guard, govern.guard, govern.merge_guard):
        if g not in crud.GUARDS:
            crud.GUARDS.insert(0, g)
    common.register_lifecycle()
    govern.register()
    api.register_views()
    # 工厂日历接到现有使用方
    from ..mes_ext import roster
    from ..rules import formula
    from ..services import scheduling
    from ..erp import mrp
    for lst, h in ((roster.WORKDAY_HOOKS, calendar.roster_hook), (formula.WORKDAY_HOOKS, calendar.formula_hook), (scheduling.WINDOW_HOOKS, calendar.schedule_hook),
                   (mrp.CAPACITY_HOOKS, calendar.capacity_hook)):
        if h not in lst:
            lst.append(h)
    api.register_importers()
    from ..services import warehouse
    if facility.move_guard not in warehouse.MOVE_GUARDS:
        warehouse.MOVE_GUARDS.append(facility.move_guard)

    @app.on_event('startup')
    async def _mdm_start():
        from .. import db
        from . import seed_mdm
        try:
            with db.engine.begin() as c:
                seed_mdm.presets(c)
                settings.apply_org_control(c)
        except Exception:      # noqa: BLE001
            common.log.exception('mdm presets')
        asyncio.create_task(common.loop())
