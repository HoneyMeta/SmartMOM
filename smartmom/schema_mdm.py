"""主数据中心（mdm 主题）的实体：公共档案生命周期（状态 / 来源 / 版本 / 生效失效 / 责任部门与责任人）、应用设置、班次与日历（班制、节假日、
工厂日历、休息日、日历例外）、组织与岗位、工作中心、库区、制造 BOM 与替代方案、标准工时、检具 / 刀具类型与分类、停机原因、文档类型、
客户 / 供应商分类、参考数据（国家 / 行政区划 / 证件类型 / 行业 / 时区 / 语言 / 海关编码 / 币种 / 汇率 / 税率 / 付款条件 / 金融机构 / 银行账户 /
结算方式 / 成本中心 / 项目）、分发订阅与投递、交叉引用、对账、结构同步、数据治理（查重 / 合并 / 治理任务 / 例外 / 完整性检查）。

schema.py 在建表之前调用 extend(ENTITIES)：把这里的实体加进去，给已有实体补字段（只追加，不改原定义的含义；补的公共字段都带 md_ 前缀）。
业务逻辑在 smartmom/mdm/；迁移 migrations/v0730_mdm.py（一期）、v0731_mdm2.py（二期）。说明见 docs/dev/mdm.md。
"""
from .i18n import _tr
from .schema import B, CODE, D, DT, E, EN, I, J, N, NAME, R, S, T  # noqa: F401  （schema 正在初始化：这里只取它已定义的辅助函数）

# 模块（中文名 → 权限键）：perms.MODULE_KEYS 合并这张表
MODULES = {'主数据中心': 'mdm', '班次与日历': 'calendar', '参考数据': 'refdata', '数据治理': 'mdg'}

# 默认角色的写权限（perms.DEFAULT_ROLES 合并；迁移 v0730 给已有库的内置角色补上）。所有人仍有 *.read。
ROLE_GRANTS = {
    'planner': ['calendar.*', 'mdm.work_center.*', 'mdm.std_time.*', 'mdm.mbom.*', 'mdm.mbom_line.*', 'mdm.sub_plan.*', 'mdm.sub_plan_item.*', 'master.shift.md_*'],
    'engineer': ['mdm.*', 'calendar.*', 'mdg.mdm_dup.*', 'mdg.mdm_merge.*', 'mdg.mdm_task.*', 'mdg.mdm_completeness.*', 'master.*'],
    'leader': ['calendar.calendar_exception.*', 'calendar.calendar_exception_day.*'],
    'warehouse': ['mdm.storage_area.*', 'warehouse.location.*', 'warehouse.warehouse.md_*'],
    'maint': ['mdm.gauge_type.*', 'mdm.gauge_category.*', 'mdm.tool_type.*', 'mdm.tool_category.*', 'mdm.downtime_reason.*'],
    'qc': ['mdm.gauge_type.*', 'mdm.gauge_category.*', 'mdm.doc_type.*'],
    'finance': ['refdata.*', 'mdm.cost_center.*'],
    'sales': ['mdm.partner_category.*', 'master.customer.md_*'],
    'buyer': ['mdm.partner_category.*', 'master.supplier.md_*'],
}

# ───────────────────────── 公共分组：档案生命周期 ─────────────────────────
PCS = '件'
MD_ST = {'draft': '草稿', 'review': '审核中', 'published': '已发布', 'frozen': '已冻结', 'archived': '已归档'}
MD_SRC = {'manual': '手工', 'import': '导入', 'erp': 'ERP', 'plm': 'PLM', 'eam': 'EAM', 'mes': 'MES', 'api': '接口', 'preset': '标准预置', 'merge': '合并'}
MD_ACTIONS = {'md_submit': '提交审核', 'md_publish': '发布', 'md_freeze': '冻结', 'md_unfreeze': '解冻'}
MD_FROM = {'md_submit': ['draft'], 'md_publish': ['review'], 'md_freeze': ['published'], 'md_unfreeze': ['frozen', 'archived']}
MD_FIELDS = ('md_status', 'md_source', 'md_version', 'md_from', 'md_to', 'md_dept', 'md_owner', 'md_by', 'md_approved', 'md_pub_at', 'md_merged', 'md_synced')


def md_fields(status_label=None):
    """公共分组：状态、来源、修改次数、生效 / 失效日期、责任部门、责任人、修改人（修改时间 = updated_at）。"""
    return [EN('md_status', status_label or _tr('状态'), MD_ST, default='published', ro=True), EN('md_source', _tr('来源'), MD_SRC, default='manual', list=False),
            I('md_version', _tr('修改次数'), default=1, ro=True, hint=_tr('新建为 1，发布后每修改一次加 1；BOM、工艺路线的版本号是单独的字段')), D('md_from', _tr('生效日期'), list=False), D('md_to', _tr('失效日期'), list=False),
            R('md_dept', _tr('责任部门'), 'org_unit', list=False), R('md_owner', _tr('责任人'), 'employee', list=False), S('md_by', _tr('修改人'), ro=True, list=False),
            B('md_approved', _tr('审核通过'), ro=True, list=False), DT('md_pub_at', _tr('发布时间'), ro=True, list=False), I('md_merged', _tr('并入到'), ro=True, list=False),
            DT('md_synced', _tr('同步时间'), ro=True, list=False)]


def _cat_fields(own, tname=None, kind=None):
    """分类档案的通用字段（编码、名称、英文名称、上级、分类层级、适用范围、编码前缀、关联类型数、挂接数量、备注）。"""
    fs = [CODE(), NAME(), S('en_name', _tr('英文名称'), list=False), R('parent', _tr('上级'), own), I('level', _tr('分类层级'), ro=True, default=1),
          S('scope', _tr('适用范围')), S('prefix', _tr('编码前缀'), list=False)]
    if tname:
        fs.append(I('types_n', _tr('关联类型数'), ro=True, default=0))
    fs += [I('items_n', _tr('挂接数量'), ro=True, default=0), T('remark', _tr('备注'))]
    return fs + md_fields()


LIFE_MODE = {'none': '不管控', 'count': '按次数', 'time': '按时间', 'both': '次数 + 时间', 'cal': '按校准周期'}


def _type_fields(cat, cal=False):
    fs = [CODE(), NAME(), S('en_name', _tr('英文名称'), list=False), R('category', _tr('所属分类'), cat, req=True), S('process', _tr('适用工序')), S('key_spec', _tr('关键规格'), list=False),
          B('numbered', _tr('启用编号管理'), default=True, list=False), I('items_n', _tr('实例数量'), ro=True, default=0), T('remark', _tr('备注')),
          EN('life_mode', _tr('寿命管控方式'), LIFE_MODE, default='cal' if cal else 'count')]
    if cal:
        fs.append(I('cal_days', _tr('默认校准周期 天'), default=365))
    else:
        fs += [S('life_unit', _tr('默认寿命计量单位'), default=PCS), I('default_life', _tr('默认寿命'))]
    fs.append(T('check_req', _tr('点检要求')))
    return fs + md_fields()


SETTING_DOMAIN = {'create': '建档规则', 'publish': '发布策略', 'distribute': '分发策略', 'freeze': '冻结与归档策略', 'dedup': '查重规则', 'partner': '客商统一',
                  'coderef': '编码规则引用', 'sync': '同步与告警', 'calendar': '工艺与日历', 'org': '组织管控', 'erp': 'ERP 对接', 'govern': '治理策略'}
SETTING_T = {'switch': '开关', 'enum': '选项', 'number': '数值', 'text': '文本', 'json': '结构化'}
ON = {'active': '启用', 'disabled': '停用'}
SHIFT_T = {'day': '白班', 'middle': '中班', 'night': '夜班', 'other': '其他'}
PATTERN_MODE = {'fixed': '固定班', 'two': '两班倒', 'three': '三班倒', 'four_three': '四班三运转', 'custom': '自定义'}
SCOPE_LV = {'plant': '工厂', 'workshop': '车间', 'line': '产线', 'work_center': '工作中心'}
EXC_T = {'off': '停工 / 休息', 'work': '加班 / 上班', 'shift': '改班制', 'hours': '调整工时', 'maint': '设备检修'}
CYCLE = {'none': '不循环', 'week': '每周', '2week': '每两周', 'month': '每月', 'year': '每年'}
ORG_T = {'group': '集团', 'legal': '法人', 'branch': '分公司', 'plant': '工厂', 'dept': '部门', 'workshop': '车间', 'team': '班组', 'other': '其他'}
CARRIER = {'box': '料箱', 'pallet': '托盘', 'rack': '料架', 'cart': '周转车', 'tray': '吸塑盘', 'other': '其他'}
# 员工的工种、技能等级：内置常用选项，其余在「字典」里加（employee.work_type、employee.skill_level）；以前手填的文字照样显示
WORK_TYPES = {'operator': '操作工', 'machinist': '机加工', 'welder': '焊工', 'fitter': '钳工', 'electrician': '电工', 'mechanic': '机修工', 'toolmaker': '模具工',
              'melter': '熔炼工', 'molder': '造型工', 'assembler': '装配工', 'packer': '包装工', 'forklift': '叉车工', 'inspector': '检验员', 'keeper': '仓管员', 'other': '其他'}
SKILL_LEVELS = {'apprentice': '学徒工', 'junior': '初级工', 'middle': '中级工', 'senior': '高级工', 'technician': '技师', 'senior_tech': '高级技师',
                'master_tech': '特级技师', 'chief_tech': '首席技师'}
SYNC_ST = {'none': '未同步', 'ok': '一致', 'diff': '有差异'}
PRIO = {'high': '高', 'medium': '中', 'low': '低'}

ENTITIES_MDM = [
    # ───────────────── 应用设置 ─────────────────
    E('mdm_setting', '主数据应用设置', '主数据中心', [
        CODE('配置编码'), NAME('配置名称'), EN('domain', '配置域', SETTING_DOMAIN, req=True), S('key', '配置键', req=True, hint=_tr('程序读取用，如 publish.mode')),
        EN('ctype', '配置类型', SETTING_T, default='switch'), S('default_value', '默认值'), S('value', '当前值'),
        EN('scope', '生效范围', {'global': '全局', 'entity': '指定档案'}, default='global'), S('entities', '适用单据', hint=_tr('实体名，逗号分隔；空 = 全部')),
        B('builtin', '系统内置', ro=True, default=False), B('editable', '允许修改', default=True), S('role', '责任角色'), EN('status', '状态', ON, default='active'),
        T('remark', '说明'), J('options', '可选值', hint=_tr('{"auto": "自动发布", "manual": "人工确认"}')),
        B('child_add', '下级可新增', list=False), S('override_fields', '允许覆盖字段', list=False), EN('conflict', '冲突处理', {'parent': '上级优先', 'child': '下级优先', 'manual': '人工处理'},
                                                                                              list=False)],
      order='code'),

    # ───────────────── 班次与日历 ─────────────────
    E('shift_pattern', '班制', '班次与日历', [
        CODE(), NAME(), S('shift_group', '班次分组'), S('en_name', '英文名称', list=False), EN('mode', '轮班模式', PATTERN_MODE, default='fixed'),
        S('sequence', '班次序列', req=True, hint=_tr('按天循环：每位写当天的班次编码，多个班用 + 连接，休息写 R。如 D+N,D+N,D+N,D+N,D+N,R,R')),
        I('cycle_days', '循环天数', ro=True), I('teams', '轮转班组数', default=1, hint=_tr('四班三运转写 4：每个班组错开 循环天数 ÷ 班组数 天')),
        D('anchor', '起算日期', list=False, hint=_tr('循环从这一天的第 1 位开始；空 = 2024-01-01')), S('handover', '交接班时刻', hint=_tr('如 08:00,20:00')),
        EN('midnight', '跨零点归属', {'start': '归开班日', 'end': '归下班日'}, default='start'), S('rest_rule', '排休规则'),
        EN('scope', '适用范围', {'all': '全厂', 'plant': '工厂', 'workshop': '车间', 'line': '产线', 'team': '班组'}, default='all'), T('remark', '备注')] + md_fields(),
      order='code'),
    E('holiday', '节假日', '班次与日历', [
        CODE(), NAME(), S('en_name', '英文名称', list=False), R('country', '适用国家', 'country', req=True), D('start', '开始日期', req=True), D('end', '结束日期', req=True),
        I('days', '天数', hint=_tr('空 = 按起止日期算')), EN('kind', '类型', {'holiday': '放假', 'workday': '调休上班'}, default='holiday'), I('year', '年度', ro=True)] + md_fields(),
      order='start'),
    E('factory_calendar', '工厂日历', '班次与日历', [
        CODE(), NAME(), S('shift_group', '班次分组'), S('en_name', '英文名称', list=False), S('workdays', '工作日', default='1,2,3,4,5', hint=_tr('周几上班，1–7 逗号分隔')),
        S('halfdays', '半工作日', hint=_tr('周几只上半天，如 6')), N('half_hours', '半天工时 h', default=4, list=False), R('pattern', '启用班制', 'shift_pattern'),
        S('shifts', '启用班次', hint=_tr('班次编码，逗号分隔；有班制时按班制；都空 = 所有排产启用的班次')), S('ot_rule', '加班规则', list=False),
        N('ot_max_day', '每日加班上限 h', list=False), S('maint_window', '维护窗口', hint=_tr('W6 20:00-24:00 = 每周六；M1 08:00-12:00 = 每月 1 日；MW1-7 08:00-16:00 = 每月第 1 个周日')),
        R('holiday_country', '节假日来源', 'country'), B('is_default', '默认日历', default=False)] + md_fields(),
      children=[('calendar_dayoff', 'calendar')], order='code'),
    E('calendar_dayoff', '休息日', '班次与日历', [
        CODE('休息日类型编码'), NAME('休息日类型名称'), R('calendar', '工厂日历', 'factory_calendar', hint=_tr('空 = 所有日历')), D('start', '开始日期', req=True),
        D('end', '结束日期'), EN('cycle', '循环周期', CYCLE, default='none'), D('until', '循环截止', list=False), S('remark', '备注')], order='start'),
    E('calendar_exception', '日历例外', '班次与日历', [
        CODE(), NAME(), S('en_name', '英文名称', list=False), EN('level', '适用层级', SCOPE_LV, default='workshop', req=True), R('plant', '工厂', 'plant', list=False),
        R('workshop', '车间', 'workshop', list=False), R('line', '产线', 'line', list=False), R('work_center', '工作中心', 'work_center', list=False),
        S('target', '适用对象', ro=True), R('inherit', '继承自', 'factory_calendar'), R('pattern', '默认班制', 'shift_pattern'), I('days', '例外天数', ro=True, default=0),
        EN('etype', '例外类型', EXC_T, ro=True), D('next_start', '下一例外起', ro=True), D('next_end', '下一例外止', ro=True), S('next_note', '下一例外说明', ro=True)] + md_fields(),
      children=[('calendar_exception_day', 'exception')], order='code'),
    E('calendar_exception_day', '例外明细', '班次与日历', [
        R('exception', '日历例外', 'calendar_exception', req=True), D('start', '开始日期', req=True), D('end', '结束日期'), EN('etype', '例外类型', EXC_T, default='off', req=True),
        R('pattern', '班制', 'shift_pattern'), S('shifts', '班次', hint=_tr('班次编码，逗号分隔')), N('hours', '工时 h', hint=_tr('调整工时 / 加班时数')),
        S('window', '时段', hint=_tr('检修时段，如 08:00-16:00')), S('note', '说明')], order='start', menu=False),

    # ───────────────── 组织架构 ─────────────────
    E('org_unit', '组织', '主数据中心', [
        CODE('组织编码'), NAME('组织名称'), S('en_name', '英文名称', list=False), EN('otype', '组织类型', ORG_T, default='dept', req=True), R('parent', '上级组织', 'org_unit'),
        S('path', '组织全路径', ro=True), R('cost_center', '成本中心', 'cost_center'), S('functions', '业务职能', ro=True), R('plant', '对应工厂', 'plant', list=False),
        I('sort', '排序', default=0, list=False), N('area', '面积 m²', list=False), S('site', '厂房位置', list=False),
        B('f_purchase', '采购职能', list=False), B('f_sales', '销售职能', list=False), B('f_prod', '生产职能', list=False), B('f_stock', '库存职能', list=False),
        B('f_qc', '质检职能', list=False), B('f_outsource', '委外职能', list=False), B('f_plan', '计划职能', list=False), B('f_rd', '研发职能', list=False),
        B('f_equip', '设备职能', list=False), EN('acct_type', '核算类型', {'independent': '独立核算', 'non': '非独立核算'}, list=False), S('erp_code', 'ERP 组织编码', list=False),
        S('currency', '本位币', list=False), S('tax_no', '税号（MST）', list=False), S('legal_rep', '法定代表人', list=False), S('reg_address', '注册地址', list=False),
        S('company_type', '企业类型', list=False), I('version', '结构版本', ro=True, default=1, list=False)] + md_fields(),
      children=[('org_unit', 'parent'), ('job_post', 'dept')], actions={'push_all': '下发各云'}, order='sort'),
    E('job_post', '岗位', '主数据中心', [
        CODE('岗位编码'), NAME('岗位名称'), S('en_name', '英文名称', list=False),
        EN('family', '职类', {'mgmt': '管理', 'tech': '技术', 'prod': '生产', 'qa': '质量', 'support': '支持', 'sales': '营销'}, default='prod'),
        S('grade', '职级', hint=_tr('如 P3、M1')), R('dept', '所属部门', 'org_unit', req=True), S('company', '所属企业', ro=True), R('reports_to', '汇报上级', 'job_post', list=False),
        S('role', '默认应用角色', hint=_tr('角色编码，如 operator')), I('sort', '排序', default=0, list=False), T('remark', '备注')] + md_fields(), order='sort'),
    E('cost_center', '成本中心', '主数据中心', [
        CODE('成本中心编码'), NAME('成本中心名称'), S('en_name', '英文名称', list=False), R('org', '所属组织', 'org_unit'),
        EN('ctype', '类型', {'prod': '生产', 'aux': '辅助生产', 'mgmt': '管理', 'sales': '销售', 'rd': '研发'}, default='prod'), R('manager', '成本中心负责人', 'employee'),
        I('orgs_n', '挂接组织数', ro=True, default=0), DT('synced_at', '同步时间', ro=True)] + md_fields(), order='code'),

    # ───────────────── 车间与仓储 ─────────────────
    E('work_center', '工作中心', '主数据中心', [
        CODE('工作中心编码'), NAME('工作中心名称'), S('en_name', '英文名称', list=False), R('workshop', '所属车间', 'workshop'),
        EN('wctype', '工作中心类型', {'machine': '设备', 'labor': '人工', 'line': '产线', 'cell': '单元', 'outsource': '委外'}, default='machine', req=True),
        N('capacity', '额定产能', req=True, hint=_tr('每台每小时')), S('cap_unit', '产能单位', default='件/h', list=False), I('parallel', '并行能力数', default=1, req=True),
        N('util_pct', '利用率 %', default=85), R('calendar', '工厂日历', 'factory_calendar'), R('pattern', '班制', 'shift_pattern', list=False),
        R('manager', '车间负责人', 'employee', list=False), R('plant', '所属工厂', 'plant'), R('cost_center', '成本中心', 'cost_center'), S('proc_cat', '工艺分类'),
        R('default_shift', '默认班次', 'shift', list=False), I('ops_n', '关联工序数', ro=True, default=0), I('ws_n', '工作站数', ro=True, default=0)] + md_fields(), order='code'),
    E('storage_area', '库区', '主数据中心', [
        CODE('库区编码'), NAME('库区名称'), S('en_name', '英文名称', list=False), R('warehouse', '所属仓库', 'warehouse', req=True),
        EN('atype', '库区类型', {'store': '存储区', 'pick': '拣货区', 'receive': '收货区', 'ship': '发货区', 'qc': '待检区', 'hold': '隔离区', 'return': '退货区', 'line': '线边区'},
           default='store', req=True),
        B('mix_lot', '允许混批', default=True), B('restrict_out', '限制出库', default=False), I('locs_n', '库位数', ro=True, default=0)] + md_fields(),
      children=[('location', 'area')], actions={'gen_locs': '按规则批量生成库位'}, order='code'),

    # ───────────────── 物料与工艺 ─────────────────
    E('mbom', '制造 BOM', '主数据中心', [
        CODE('BOM 编码', auto='MB{d}{n:03}'), R('product', '产品', 'material', req=True), R('plant', '所属工厂', 'plant'), N('base_qty', '基准数量', default=1, req=True),
        S('version', '版本', default='V1', req=True), EN('vstatus', '版本状态', {'draft': '草稿', 'active': '生效', 'inactive': '失效'}, default='draft', ro=True),
        D('valid_from', '生效日期'), D('valid_to', '失效日期'), N('lot_min', '批量下限', list=False), N('lot_max', '批量上限', list=False), S('alt_version', '替代版本', list=False),
        EN('usage', '用途', {'prod': '生产', 'cost': '成本', 'plan': '计划', 'repair': '维修'}, default='prod', req=True), S('ebom', '关联 EBOM', list=False),
        R('route', '工艺路线', 'route'), I('level', '制造层级', ro=True, default=1, list=False), EN('sync_status', '同步状态', {'none': '未同步', 'ok': '已同步', 'fail': '失败'},
                                                                                         default='none', list=False),
        EN('btype', 'BOM 类型', {'std': '标准', 'phantom': '虚拟', 'config': '配置', 'repair': '维修'}, default='std'), S('base_unit', '基准单位', list=False),
        I('lines_n', '子件数', ro=True, default=0)] + md_fields(),
      children=[('mbom_line', 'mbom')], actions={'activate': '生效', 'deactivate': '失效', 'copy': '复制为新版本', 'compare': '版本比较'}),
    E('mbom_line', 'BOM 明细行', '主数据中心', [
        R('mbom', '制造 BOM', 'mbom', req=True), I('seq', '行号', hint=_tr('不填按 10、20、30 往后排；同一 BOM 里不能重复')), R('component', '子件', 'material', req=True), N('qty', '用量', req=True, dec=0),
        N('per_qty', '基数', default=1, dec=0, hint=_tr('这些用量够做多少个产品：1000 个产品用 25.63 kg，用量填 25.63、基数填 1000；48 个产品用 1 个吸塑盘，用量填 1、基数填 48')),
        S('unit', '单位'), N('loss_pct', '损耗率%', default=0), EN('supply', '供应类型', {'pick': '领料', 'backflush': '倒冲', 'phantom': '虚拟', 'customer': '客供'}, default='pick'),
        EN('backflush_at', '倒冲时机', {'report': '报工时', 'op': '工序完工时', 'complete': '完工入库时'}), R('process', '分配工序', 'process'),     # 排在前 10 列里：BOM 明细表格能看到
        R('sub_plan', '替代料组', 'sub_plan'), D('valid_from', '生效日期'), D('valid_to', '失效日期'), B('phantom', '是否虚拟件')], order='seq', menu=False),
    E('sub_plan', '物料替代方案', '主数据中心', [
        CODE('方案编码'), NAME('方案名称'), R('main', '主料', 'material', req=True),
        EN('strategy', '替代策略', {'priority': '按优先级（主料用完再用替代料）', 'ratio': '按比例分配', 'mix': '混用（主料优先、不足补替代）'}, default='priority', req=True),
        EN('mode', '替代方式', {'full': '完全替代', 'partial': '部分替代'}, default='partial'), I('items_n', '替代料条数', ro=True, default=0),
        EN('scope', '适用范围', {'all': '全部 BOM', 'product': '指定产品', 'bom': '指定 BOM 行'}, default='all'), R('product', '适用产品', 'material', list=False),
        S('bom_lines', '引用 BOM 行', ro=True), T('remark', '备注')] + md_fields(),
      children=[('sub_plan_item', 'plan')]),
    E('sub_plan_item', '替代料明细', '主数据中心', [
        R('plan', '替代方案', 'sub_plan', req=True), I('priority', '优先级', default=1, req=True), R('material', '替代料', 'material', req=True),
        N('ratio', '替代比例', default=1, hint=_tr('1 个主料 = 比例 × 替代料')), N('prob_pct', '使用概率%'),
        EN('stype', '替代类型', {'equal': '等量替代', 'ratio': '按比例替代', 'emergency': '紧急替代'}, default='equal'), D('valid_from', '生效日期'), D('valid_to', '失效日期')],
      order='priority', menu=False),
    E('std_time', '标准工时', '主数据中心', [
        CODE(), NAME(), R('material', '物料 / 产品', 'material'), R('process', '工序', 'process'), R('work_center', '工作中心', 'work_center'), R('plant', '适用工厂', 'plant', list=False),
        N('setup_min', '准备 min'), N('run_s', '加工 s'), N('base_qty', '基准数量', default=1), N('wait_min', '等待 min', list=False), N('move_min', '移转 min', list=False),
        N('change_min', '换型 min'), EN('basis', '计量口径', {'piece': '按件', 'batch': '按批'}, default='piece', list=False),
        EN('tsource', '工时来源', {'route': '工艺路线', 'plm': 'PLM', 'measured': '测时', 'estimate': '估算'}, default='measured'), N('allow_pct', '宽放率 %', default=0, list=False),
        T('remark', '备注'), N('rating', '评比系数', default=1, list=False), I('obs_n', '观测次数', list=False), D('measured_on', '测定日期', list=False),
        S('measured_by', '测定人', list=False), N('std_s', '单件标准工时 s', ro=True), S('route_ref', '来源路线', ro=True, list=False)] + md_fields(), order='code'),

    # ───────────────── 设备与工装：检具 / 刀具类型与分类 ─────────────────
    E('gauge_category', '检具分类', '主数据中心', _cat_fields('gauge_category', tname='gauge_type'), order='code'),
    E('gauge_type', '检具类型', '主数据中心', _type_fields('gauge_category', cal=True), order='code'),
    E('tool_category', '刀具分类', '主数据中心', _cat_fields('tool_category', tname='tool_type'), order='code'),
    E('tool_type', '刀具类型', '主数据中心', _type_fields('tool_category'), order='code'),

    # ───────────────── 业务代码与平台字典 ─────────────────
    E('downtime_reason', '停机原因', '主数据中心', [
        CODE(), NAME(), S('en_name', '英文名称', list=False), R('parent', '上级', 'downtime_reason'), I('level', '层级', ro=True, default=1, list=False), S('example', '示例'),
        S('dept', '对策责任部门'), EN('oee', '影响 OEE', {'avail': '可用率', 'perf': '性能', 'quality': '质量', 'none': '不影响'}, default='avail', req=True),
        EN('loss', '损失类型', {'breakdown': '故障停机', 'setup': '换型调整', 'minor': '短暂停机', 'speed': '速度损失', 'material': '待料', 'people': '待人', 'plan': '计划停机',
                             'quality': '质量损失'}),
        N('typical_min', '典型时长 min'), S('keywords', '识别关键词', list=False, hint=_tr('AI 归类用，逗号分隔')), I('hits', '近 30 天次数', ro=True, default=0)] + md_fields(),
      order='code'),
    E('doc_type', '文档类型', '主数据中心', [
        CODE(), NAME(), EN('dclass', '文档类型', {'controlled': '受控文件', 'record': '质量记录', 'attachment': '附件', 'external': '外来文件', 'drawing': '图纸'}, default='controlled'),
        S('en_name', '英文名称', list=False), B('controlled', '受控', default=True), EN('secrecy', '密级', {'public': '公开', 'internal': '内部', 'secret': '秘密', 'confidential': '机密'},
                                                                                  default='internal'),
        B('need_approval', '需审批', default=True), I('retention_years', '保留期 年', default=3), S('ctrl_dtype', '对应受控文件类型', list=False,
                                                                                               hint=_tr('受控文件"类型"的值，如 wi'))] + md_fields(), order='code'),
    E('partner_category', '客商分类', '主数据中心', [
        CODE(), NAME(), EN('kind', '客商', {'customer': '客户', 'supplier': '供应商'}, req=True, default='customer'), S('en_name', '英文名称', list=False),
        R('parent', '上级', 'partner_category'), EN('dim', '维度', {'industry': '行业', 'region': '区域', 'channel': '渠道', 'category': '品类', 'scale': '规模'}, default='category'),
        S('scope', '适用范围'), I('items_n', '挂接数量', ro=True, default=0), B('is_leaf', '是否末级', ro=True, default=True), I('sort', '排序号', default=0),
        S('erp_code', '对应 ERP 分类编码', list=False), S('prefix', '编码前缀', list=False), I('level', '层级', ro=True, default=1, list=False)] + md_fields(), order='sort'),

    # ───────────────── 分发与同步 ─────────────────
    E('mdm_subscription', '分发订阅', '数据治理', [
        CODE('订阅号', auto='SUB{d}{n:02}'), S('domain', '主数据域', req=True, hint=_tr('实体名，如 material')), S('domain_label', '主数据域名称', ro=True),
        S('subscriber', '订阅方', req=True, hint=_tr('下游系统名称，如 WMS、SAP')), EN('stype', '订阅方类型', {'webhook': 'Webhook', 'job': '集成作业', 'erp': 'ERP 事件'}, default='webhook'),
        S('url', '回调地址', list=False), R('job', '集成作业', 'int_job', list=False), EN('mode', '分发方式', {'push': '实时推送', 'batch': '定时批量', 'manual': '手工下发'}, default='push', req=True),
        I('every_min', '批量间隔 min', default=60, list=False), S('filter', '筛选条件', list=False, hint=_tr('公式，如 mtype = "fg"')), B('on_change', '变更时分发', default=True, list=False),
        B('external', '外部系统', default=True), EN('status', '状态', ON, default='active'), DT('last_dist', '最近分发', ro=True), S('secret', '签名密钥', ro=True, list=False)],
      actions={'push_all': '全量下发'}),
    E('mdm_dist', '分发批次', '数据治理', [
        CODE('批次号', auto='DB{d}{n:03}'), S('domain', '主数据域'), R('subscription', '订阅', 'mdm_subscription'), S('subscriber', '订阅方'), I('total', '发布数', default=0),
        I('ok', '成功', default=0), I('failed', '失败', default=0), I('waiting', '待回执', default=0),
        EN('receipt', '回执状态', {'queued': '待发送', 'waiting': '等待回执', 'ok': '已回执', 'partial': '部分失败', 'timeout': '超时', 'failed': '失败'}, default='queued'),
        DT('time', '分发时间'), DT('done_at', '完成时间', list=False), S('reason', '触发', list=False), S('by', '执行人', list=False)],
      children=[('mdm_dist_item', 'batch')], internal=True, actions={'retry': '重试失败'}, order='-id'),
    E('mdm_dist_item', '分发明细', '数据治理', [
        R('batch', '批次', 'mdm_dist', req=True), S('entity', '实体'), I('record_id', '记录'), S('record_code', '编码'), I('version', '修改次数'),
        EN('status', '状态', {'queued': '待发送', 'sent': '已发送', 'acked': '已回执', 'failed': '失败', 'dead': '已放弃'}, default='queued'), I('attempts', '次数', default=0),
        DT('next_try', '下次重试'), I('http_code', '响应码'), S('error', '错误'), S('ext_id', '对方编码'), DT('sent_at', '发送时间'), DT('acked_at', '回执时间'), J('payload', '内容')],
      internal=True, menu=False, order='id'),
    E('mdm_xref', '交叉引用', '数据治理', [
        CODE('映射号', auto='KM{d}{n:03}'), S('gid', '全局标识', ro=True, search=True), S('entity', '实体', req=True), I('local_id', '我方主键'), S('local_code', '我方编码', req=True, search=True),
        S('system', '外部系统', req=True), S('ext_id', '外部主键'), S('ext_code', '外部编码', search=True), T('remark', '备注'), EN('status', '状态', {'active': '有效', 'obsolete': '作废'},
                                                                                                      default='active'),
        R('md_dept', '责任部门', 'org_unit', list=False), R('md_owner', '责任人', 'employee', list=False)], order='entity'),
    E('mdm_recon', '同步日志', '数据治理', [
        DT('time', '对账时间'), EN('obj', '对象', {'user_emp': '用户 ↔ 人员', 'emp_org': '人员 ↔ 组织', 'org_plant': '组织 ↔ 工厂', 'erp': 'ERP 编码对照'}),
        EN('direction', '方向', {'mdm_sys': '主数据 → 系统管理', 'sys_mdm': '系统管理 → 主数据', 'both': '双向'}, default='both'), EN('result', '结果', {'ok': '一致', 'diff': '差异'}),
        I('n_checked', '检查数'), I('n_diff', '差异数'), J('detail', '明细'), S('by', '执行人')], internal=True, order='-id'),
    E('mdm_struct_sync', '结构同步', '数据治理', [
        DT('time', '下发时间'), CODE('下发批次', auto='SS{d}{n:02}'), S('target', '下发目标'), EN('direction', '方向', {'out': '下发', 'in': '回收'}, default='out'),
        S('content', '下发内容'), I('version', '结构版本'), EN('result', '结果', {'ok': '成功', 'diff': '差异', 'pending': '未下发', 'fail': '失败'}),
        J('detail', '明细'), J('snapshot', '结构快照'), S('by', '执行人', list=False)], internal=True, actions={'replay': '重放'}, order='-id'),

    # ───────────────── 数据治理 ─────────────────
    E('mdm_task', '治理任务', '数据治理', [
        CODE('任务号', auto='GT{d}{n:03}'), EN('ttype', '任务类型', {'dedup': '查重', 'merge': '合并', 'cleanse': '清洗', 'publish': '发布', 'complete': '补全',
                                                                'partner': '客商统一', 'exception': '例外处置'}, default='cleanse'),
        S('entity', '实体', list=False), I('record_id', '记录', list=False), S('target', '任务对象'), EN('priority', '优先级', PRIO, default='medium'), S('assignee', '处理人'),
        EN('status', '状态', {'todo': '待处理', 'doing': '处理中', 'done': '已完成', 'cancelled': '已取消'}, default='todo', ro=True), DT('due', 'SLA 截止'),
        S('link', '链接', list=False), T('note', '说明'), DT('done_at', '完成时间', ro=True, list=False)],
      actions={'claim': '领取任务', 'finish': '完成', 'cancel': '取消'}),
    E('mdm_exception', '例外处理', '数据治理', [
        CODE('例外号', auto='EX{d}{n:03}'), EN('etype', '类型', {'conflict': '规则冲突', 'sync': '同步冲突', 'dedup': '查重待定', 'dist': '分发失败', 'validate': '校验不通过',
                                                              'other': '其他'}, default='other'),
        S('entity', '实体', list=False), I('record_id', '记录', list=False), S('target', '对象'), T('reason', '原因'),
        EN('status', '状态', {'open': '待处置', 'doing': '处理中', 'resolved': '已处置', 'ignored': '已忽略'}, default='open', ro=True), S('handler', '处理人'),
        S('suggest', '建议处置', ro=True), T('resolution', '处置说明'), DT('time', '发生时间', ro=True), DT('resolved_at', '处置时间', ro=True, list=False),
        J('data', '数据', ro=True)],
      actions={'assign': '分派', 'resolve': '处置', 'ignore': '忽略', 'to_task': '转治理任务'}),
    E('mdm_dup', '查重处理', '数据治理', [
        CODE('候选组', auto='DG{d}{n:03}'), S('entity', '主数据域'), I('a_id', '档案 A', list=False), I('b_id', '档案 B', list=False), S('pair', '候选对', ro=True),
        N('score', '相似度'), J('detail', '字段相似度'), EN('verdict', '判定', {'pending': '待判定', 'dup': '确认重复', 'not_dup': '不是重复'}, default='pending', ro=True),
        S('by', '判定人', ro=True), DT('time', '发现时间', ro=True), EN('origin', '来源', {'scan': '批量查重', 'realtime': '实时查重'}, default='scan', ro=True)],
      actions={'confirm': '确认重复', 'reject': '不是重复'}, internal=True, order='-score'),
    E('mdm_merge', '合并处理', '数据治理', [
        CODE('合并任务', auto='MG{d}{n:03}'), R('dup', '候选组', 'mdm_dup'), S('entity', '主数据域', req=True), I('survivor_id', '存活档 ID', req=True), S('survivor', '存活档', ro=True),
        I('merged_id', '被并档 ID', req=True), S('merged', '被并档', ro=True), J('fields', '字段存活选择', hint=_tr('{"phone": "b"}：b = 取被并档的值，其余取存活档')),
        EN('status', '状态', {'draft': '待执行', 'approving': '待审批', 'done': '已并入', 'failed': '失败', 'cancelled': '已取消'}, default='draft', ro=True),
        S('approver', '审批人', ro=True), DT('done_at', '处理时间', ro=True), J('result', '改指结果', ro=True)],
      actions={'execute': '执行合并', 'swap': '交换存活档', 'cancel': '取消'}),
    E('mdm_completeness', '完整性检查', '数据治理', [
        CODE('批次', auto='CK{d}{n:03}'), S('entity', '主数据域'), I('checked', '已检查'), I('missing', '缺失'), N('rate', '完整率 %'),
        EN('status', '状态', {'ok': '达标', 'rework': '待返工', 'done': '已返工'}, default='ok'), S('fields', '检查字段'), DT('time', '检查时间'), S('by', '执行人', list=False)],
      children=[('mdm_completeness_item', 'batch')], internal=True, order='-id'),
    E('mdm_completeness_item', '待补清单', '数据治理', [
        R('batch', '批次', 'mdm_completeness', req=True), I('record_id', '记录'), S('record', '档案'), S('missing_fields', '缺失字段'),
        EN('status', '状态', {'open': '待补', 'fixed': '已补'}, default='open')], internal=True, menu=False),
]

# ───────────────────────── 二期：参考数据 ─────────────────────────
ENTITIES_REF = [
    E('country', '国家/地区', '参考数据', [
        CODE(), NAME(), S('en_name', '英文名称'), S('iso3', 'ISO 代码', req=True, hint=_tr('ISO 3166-1 三位字母码')), S('iso_num', '数字代码', list=False),
        R('timezone', '默认时区', 'time_zone'), S('phone_code', '电话区号'), R('id_type', '默认证件类型', 'id_type'), R('language', '默认语言', 'language'),
        R('currency', '默认币别', 'currency')] + md_fields(), order='code'),
    E('admin_region', '行政区划', '参考数据', [
        CODE(), NAME(), S('en_name', '英文名称', list=False), EN('level', '层级', {'1': '省级', '2': '地级', '3': '县级', '4': '乡级'}, default='1'),
        R('country', '所属国家', 'country'), S('standard', '编码标准', default='GB/T 2260'), R('parent', '上级', 'admin_region'), S('pinyin', '拼音', list=False),
        S('abbr', '简拼')] + md_fields(), order='code'),
    E('id_type', '证件类型', '参考数据', [
        CODE(), NAME(), S('en_name', '英文名称', list=False), R('country', '适用国家 / 地区', 'country'),
        EN('subject', '主体类型', {'org': '组织', 'person': '个人', 'both': '组织 / 个人'}, default='org'), S('length', '长度', hint=_tr('如 18，或 10,13')),
        S('regex', '校验正则', list=False), EN('method', '校验方式', {'regex': '正则', 'uscc': '统一社会信用代码校验位', 'cn_id': '身份证校验位', 'vn_mst': '越南税号校验位',
                                                                'none': '不校验'}, default='regex'),
        B('unique', '是否全局唯一', default=True), B('dedup_key', '是否作为判重键', default=False)] + md_fields(), order='code'),
    E('industry', '行业分类', '参考数据', [
        CODE(), NAME(), S('en_name', '英文名称', list=False), R('parent', '上级', 'industry'), I('items_n', '挂接数量', ro=True, default=0), B('is_leaf', '是否末级', ro=True, default=True),
        I('sort', '排序号', default=0), S('erp_code', '对应 ERP 分类编码', list=False), S('standard', '分类标准', default='GB/T 4754-2017', list=False),
        S('vsic', '越南 VSIC 代码', list=False), I('level', '层级', ro=True, default=1, list=False)] + md_fields(), order='code'),
    E('time_zone', '时区', '参考数据', [
        CODE(), NAME(), S('en_name', '英文名称'), S('utc_offset', 'UTC 偏移', hint=_tr('如 +08:00')), B('dst', '夏令时'),
        S('dst_rule', '夏令时规则', list=False)] + md_fields(), order='code'),
    E('language', '语言', '参考数据', [
        CODE('语言环境代码'), NAME(), S('iso', 'ISO 639-1 代码', req=True), S('en_name', '英文名称', list=False), S('url_code', 'URL 代码', list=False),
        EN('direction', '书写方向', {'ltr': '从左到右', 'rtl': '从右到左'}, default='ltr'), B('is_default', '默认语言', default=False), B('ui', '界面可用', ro=True, default=False)]
      + md_fields(), order='code'),
    E('hs_code', '海关编码', '参考数据', [
        CODE(), NAME(), S('en_name', '英文名称', list=False), N('tariff', '参考关税 %'), S('legal_unit', '法定计量单位'), S('legal_unit2', '第二法定单位', list=False),
        N('vat', '进口增值税 %', list=False)] + md_fields(), order='code'),
    E('currency', '币种', '参考数据', [
        CODE(), NAME(), S('en_name', '英文名称'), S('symbol', '符号'), EN('role', '币别角色', {'local': '本位币', 'group': '集团币', 'trade': '交易币'}, default='trade'),
        EN('quote', '标价方式', {'direct': '直接标价', 'indirect': '间接标价'}, default='direct'), I('decimals', '金额小数位', default=2), S('report_unit', '报表显示单位'),
        S('num', '数字代码', list=False), T('remark', '备注'), DT('synced_at', '同步时间', ro=True)] + md_fields(), order='code'),
    E('fx_rate', '汇率', '参考数据', [
        EN('rtype', '汇率类型', {'M': '记账 M', 'P': '计划 P', 'G': '本位币→集团币'}, default='M', req=True), S('rtype_desc', '类型说明'), R('src', '源币别', 'currency', req=True),
        R('dst', '目标币别', 'currency', req=True), N('rate', '汇率', req=True), EN('quote', '标价', {'direct': '直接标价', 'indirect': '间接标价'}, default='direct'),
        D('valid_from', '生效日期', req=True), S('remark', '备注'), EN('source', '汇率来源', {'manual': '手工', 'erp': 'ERP', 'realtime': '实时汇率', 'bank': '银行牌价'}, default='manual',
                                                                         req=True),
        R('md_dept', '责任部门', 'org_unit', list=False), R('md_owner', '责任人', 'employee', list=False), DT('synced_at', '同步时间', ro=True)], order='-valid_from'),
    E('tax_rate', '税率', '参考数据', [
        CODE(), NAME(), S('en_name', '英文名称', list=False), N('rate', '税率%', req=True),
        EN('tax', '税种', {'vat': '增值税', 'consumption': '消费税', 'customs': '关税', 'income': '所得税', 'other': '其他'}, default='vat'),
        EN('scope', '适用范围', {'both': '销项 / 进项', 'sales': '销项', 'purchase': '进项', 'import': '进口', 'export': '出口'}, default='both'), R('country', '国家', 'country', list=False),
        DT('synced_at', '同步时间', ro=True)] + md_fields(), order='code'),
    E('settle_method', '结算方式', '参考数据', [
        CODE('结算编码'), NAME('结算方式名称'), EN('stype', '结算类型', {'cash': '现金', 'transfer': '转账', 'bill': '票据', 'credit': '信用证', 'offset': '冲抵'}, default='transfer'),
        I('days', '账期 天', default=0), N('disc_pct', '折扣率 %', default=0), N('credit_limit', '使用额度'), N('down_pct', '首付比例 %', default=0), S('scene', '适用场景'),
        S('account', '财务科目'), EN('status', '状态', ON, default='active'), S('pay_type', '对应结算方式（客商）', list=False, hint=_tr('net / cash / prepay / cod'))], order='code'),
    E('pay_term', '付款条件', '参考数据', [
        CODE(), NAME(), S('en_name', '英文名称', list=False), I('days', '账期 天', default=30),
        EN('base', '账期起算点', {'doc': '单据日期', 'invoice': '发票日期', 'receipt': '到货日期', 'eom': '月末'}, default='invoice'), S('cash_disc', '现金折扣', ro=True),
        I('fixed_day', '固定付款日', list=False), I('extra_months', '额外月份', default=0, list=False), I('day_limit', '日限', list=False, hint=_tr('起算日超过这一天顺延一个月')),
        I('disc_days1', '折扣天数 1', list=False), N('disc_pct1', '折扣率 1 %', list=False), I('disc_days2', '折扣天数 2', list=False), N('disc_pct2', '折扣率 2 %', list=False),
        EN('pay_method', '付款方式', {'tt': '电汇', 'check': '支票', 'draft': '承兑汇票', 'lc': '信用证', 'cash': '现金'}, default='tt'),
        S('installments', '分期计划', hint=_tr('如 30@0,70@60：30% 起算即付，70% 60 天后')), R('settle', '结算方式', 'settle_method'), DT('synced_at', '同步时间', ro=True)]
      + md_fields(), order='code'),
    E('bank', '金融机构', '参考数据', [
        CODE(), NAME(), S('en_name', '英文名称', list=False), EN('itype', '机构类型', {'bank': '银行', 'branch': '分支行', 'finance': '财务公司', 'other': '其他'}, default='bank'),
        R('country', '所在国家', 'country'), S('bank_code', '银行代码'), S('swift', 'SWIFT / BIC 代码'), S('branch', '分行 / 支行'), S('address', '银行地址', list=False),
        DT('synced_at', '同步时间', ro=True)] + md_fields(), order='code'),
    E('bank_account', '银行账户', '参考数据', [
        S('account_no', '账号', req=True, unique=True, search=True), S('account_name', '户名', req=True, search=True), R('org', '所属法人', 'org_unit'), R('bank', '开户行', 'bank'),
        R('currency', '币种', 'currency'), EN('atype', '账户类型', {'basic': '基本户', 'general': '一般户', 'special': '专用户', 'foreign': '外币户'}, default='basic'),
        S('swift', 'SWIFT', ro=True), S('purpose', '用途'), B('is_default', '默认账户', default=False),
        EN('status', '状态', {'active': '正常', 'frozen': '冻结', 'closed': '已销户'}, default='active'), D('opened', '启用日期')], order='account_no'),
    E('project', '项目', '参考数据', [
        CODE('项目编码'), NAME('项目名称'), S('en_name', '英文名称', list=False),
        EN('ptype', '项目类型', {'npi': '新品开发', 'tooling': '工装模具', 'capex': '技改投资', 'customer': '客户项目', 'rd': '研发', 'other': '其他'}, default='npi', req=True),
        R('customer', '客户', 'customer'), R('manager', '项目负责人', 'employee', req=True), T('remark', '备注'),
        EN('stage', '当前阶段', {'init': '立项', 'plan': '计划', 'exec': '执行', 'close': '收尾', 'done': '结项'}, default='init'), D('start', '开始日期', req=True),
        D('plan_end', '计划结束'), N('budget', '预算金额'), N('spent', '已发生金额', ro=True, default=0),
        EN('obj_type', '关联对象类型', {'none': '无', 'tooling': '工装模具', 'equipment': '设备', 'material': '物料'}, default='none', list=False), S('obj', '关联工装 / 资产', list=False)]
      + md_fields(), actions={'refresh': '重算已发生'}, order='code'),
    E('event_type_version', '事件载荷版本', '开放平台', [
        R('event_type', '事件', 'open_event_type', req=True), S('version', '版本'), J('schema', '载荷结构'), S('note', '变更说明'), S('by', '发布人'), DT('time', '时间')],
      internal=True, menu=False, order='-id'),
]

# 已有实体补的公共分组（档案生命周期），值 = 状态字段的中文名（实体已有别的"状态"时叫"档案状态"）
LC_EXISTING = {'shift': '状态', 'team': '状态', 'employee': '状态', 'plant': '状态', 'warehouse': '状态', 'location': '状态', 'material': '状态',
               'material_category': '状态', 'customer': '状态', 'supplier': '状态', 'equipment': '档案状态', 'tooling': '档案状态', 'box': '档案状态',
               'box_type': '档案状态', 'box_category': '档案状态', 'change_type_4m': '档案状态', 'open_event_type': '档案状态'}
LC_NEW = [e.name for e in ENTITIES_MDM + ENTITIES_REF if any(f.name == 'md_status' for f in e.fields)]

GRADE_ABCD = {'A': 'A', 'B': 'B', 'C': 'C', 'D': 'D'}
CERT_ST = {'none': '未认证', 'pending': '认证中', 'certified': '已认证', 'expired': '已过期'}


def _ext_fields():
    """给已有实体补的字段（只追加）：实体 → 字段列表。"""
    reg = [S('mnemonic', _tr('助记码'), list=False), S('en_name', _tr('英文名称'), list=False), R('industry', _tr('行业'), 'industry', list=False),
           S('duns', _tr('邓白氏编码'), list=False), S('reg_name', _tr('注册名称'), list=False), S('reg_no', _tr('注册编号'), list=False),
           R('reg_idtype', _tr('注册类型'), 'id_type', list=False), S('reg_org', _tr('注册机构'), list=False), D('reg_until', _tr('注册期限'), list=False),
           R('reg_country', _tr('注册国家 / 地区'), 'country', list=False), R('reg_region', _tr('注册地省 / 市'), 'admin_region', list=False),
           S('reg_zip', _tr('注册地邮编'), list=False), S('reg_address', _tr('注册地址'), list=False), N('reg_capital', _tr('注册资本'), list=False),
           S('reg_currency', _tr('注册币别'), list=False), D('founded', _tr('成立日期'), list=False), S('legal_rep', _tr('法定代表人'), list=False),
           T('biz_scope', _tr('经营范围')), S('nature', _tr('公司性质'), list=False), S('company_type', _tr('公司类型'), list=False),
           EN('size', _tr('公司规模'), {'micro': _tr('微型'), 'small': _tr('小型'), 'medium': _tr('中型'), 'large': _tr('大型')}, list=False),
           I('staff_n', _tr('员工人数'), list=False), N('revenue', _tr('年营业额'), list=False), T('intro', _tr('简介')),
           R('country', _tr('国家 / 地区'), 'country', list=False), R('region', _tr('行政区划'), 'admin_region'), S('zip', _tr('邮政编码'), list=False),
           S('website', _tr('官网'), list=False), S('tags', _tr('标签'), list=False), R('create_org', _tr('创建组织'), 'org_unit', list=False),
           R('use_org', _tr('使用组织'), 'org_unit', list=False), R('pay_term', _tr('付款条件'), 'pay_term', list=False),
           R('settle', _tr('结算方式'), 'settle_method', list=False)]
    return {
        'shift': [S('shift_group', _tr('班次分组')), S('en_name', _tr('英文名称'), list=False), N('hours', _tr('工时 h'), ro=True),
                  S('breaks', _tr('休息时段'), list=False, hint=_tr('如 12:00-12:30,17:30-18:00；和"休息 min"取较大的')),
                  EN('stype', _tr('班次类型'), SHIFT_T, default='day'), B('cross_day', _tr('是否跨天'), ro=True)],
        'team': [S('en_name', _tr('英文名称'), list=False), S('vi_name', _tr('越南语名称'), list=False), R('plant', _tr('所属工厂'), 'plant', list=False),
                 R('workshop', _tr('所属车间'), 'workshop'), R('dept', _tr('所属部门'), 'org_unit'), R('leader_emp', _tr('班组长（人员）'), 'employee', list=False),
                 R('pattern', _tr('默认班制'), 'shift_pattern'), I('members_n', _tr('人数'), ro=True, default=0), T('desc', _tr('说明'))],
        'employee': [S('en_name', _tr('英文名称'), list=False), R('org', _tr('所属组织'), 'org_unit'), R('job_post', _tr('岗位档案'), 'job_post', list=False),
                     EN('ptype', _tr('人员类型'), {'formal': _tr('正式'), 'contract': _tr('劳务'), 'temp': _tr('临时'), 'intern': _tr('实习'), 'outsource': _tr('外包')},
                        default='formal'),
                     EN('work_type', _tr('工种'), WORK_TYPES, list=False),
                     EN('skill_level', _tr('技能等级'), SKILL_LEVELS, list=False), R('reports_to', _tr('汇报线'), 'employee', list=False),
                     D('hire_date', _tr('入职日期'), list=False), S('card_no', _tr('工卡号'), list=False), D('leave_date', _tr('离职日期'), list=False),
                     S('login_user', _tr('关联登录用户'), ro=True), EN('sync_status', _tr('同步状态'), SYNC_ST, default='none', ro=True)],
        'plant': [S('en_name', _tr('英文名称'), list=False), R('legal', _tr('所属法人'), 'org_unit'), EN('ptype', _tr('工厂类型'), {'prod': _tr('生产工厂'), 'assembly': _tr('装配工厂'),
                                                                                              'warehouse': _tr('仓储中心'), 'rd': _tr('研发中心')}, default='prod'),
                  S('erp_code', _tr('ERP 工厂编码'), list=False), R('country', _tr('国家 / 地区'), 'country'), S('phone', _tr('电话'), list=False),
                  R('timezone', _tr('时区'), 'time_zone'), R('calendar', _tr('工厂日历'), 'factory_calendar'), S('erp_tax', _tr('ERP 税码'), list=False),
                  EN('bonded', _tr('保税属性'), {'none': _tr('非保税'), 'bonded': _tr('保税'), 'epe': _tr('出口加工区')}, default='none', list=False),
                  R('cost_center', _tr('成本中心'), 'cost_center', list=False)],
        'warehouse': [S('en_name', _tr('英文名称'), list=False), R('inv_org', _tr('所属库存组织'), 'plant'), R('keeper', _tr('仓管员'), 'employee'),
                      S('address', _tr('仓库地址'), list=False), EN('kind', _tr('仓库性质'), {'physical': _tr('实体仓'), 'line': _tr('线边仓'), 'consign': _tr('委外虚仓'),
                                                                                         'virtual': _tr('虚拟仓')}, default='physical'),
                      EN('bonded', _tr('保税属性'), {'none': _tr('非保税'), 'bonded': _tr('保税')}, default='none'), B('loc_mgmt', _tr('启用库位管理'), default=True),
                      B('allow_neg', _tr('允许负库存'), default=True), N('safety_days', _tr('安全库存天数'), list=False), B('consigned', _tr('是否委外寄存'), list=False),
                      S('erp_code', _tr('ERP 仓库编码')), EN('dist_result', _tr('下发结果'), {'none': _tr('未下发'), 'ok': _tr('成功'), 'fail': _tr('失败')},
                                                         default='none', ro=True)],
        'location': [S('en_name', _tr('英文名称'), list=False), R('area', _tr('所属库区'), 'storage_area'),
                     EN('ltype', _tr('库位类型'), {'shelf': _tr('货架位'), 'floor': _tr('平库位'), 'bin': _tr('料盒位'), 'line': _tr('线边位'), 'virtual': _tr('虚拟位')}, default='shelf'),
                     S('cap_unit', _tr('容量单位'), default=PCS, list=False), B('mix_lot', _tr('允许混批'), default=True), B('restrict_out', _tr('限制出库'), default=False),
                     I('pick_seq', _tr('拣货顺序'))],
        'material': [
            S('vi_name', _tr('越南语名称'), list=False), R('plant', _tr('工厂'), 'plant', list=False),
            EN('comp_type', _tr('组件类型'), {'part': _tr('零件'), 'assembly': _tr('组件'), 'raw': _tr('原料'), 'pack': _tr('包材'), 'tool': _tr('工具')}, list=False),
            I('shelf_days', _tr('保质期 天'), list=False), B('hazardous', _tr('是否危化品'), list=False),
            EN('attr', _tr('物料属性'), {'make': _tr('自制'), 'buy': _tr('外购'), 'outsource': _tr('委外'), 'virtual': _tr('虚拟')}, list=False),
            B('can_buy', _tr('允许采购'), default=True, list=False), B('can_sell', _tr('允许销售'), list=False), B('can_make', _tr('允许生产'), list=False),
            B('can_outsource', _tr('允许委外'), list=False), B('can_stock', _tr('允许库存'), default=True, list=False), S('model', _tr('型号'), list=False),
            EN('lifecycle', _tr('生命周期'), {'new': _tr('新品'), 'active': _tr('量产'), 'phase_out': _tr('停产过渡'), 'obsolete': _tr('淘汰')}, default='active', list=False),
            B('variants', _tr('启用变体'), list=False),
            S('buy_group', _tr('采购组'), list=False), R('default_supplier', _tr('默认供应商'), 'supplier', list=False), I('buy_lead_days', _tr('采购提前期 天'), list=False),
            N('moq', _tr('最小起订量'), list=False), S('buy_unit', _tr('采购单位'), list=False), N('buy_rate', _tr('换算率'), list=False),
            EN('supply_mode', _tr('供料方式'), {'stock': _tr('库存发料'), 'direct': _tr('直送工位'), 'vmi': 'VMI', 'kanban': _tr('看板拉动')}, list=False),
            EN('pref_grade', _tr('优选等级'), {'A': _tr('A 优选'), 'B': _tr('B 可选'), 'C': _tr('C 限用'), 'X': _tr('禁用')}, list=False),
            S('pref_scope', _tr('优选适用范围'), list=False), S('ban_reason', _tr('禁用原因'), list=False), S('limit_cond', _tr('限用条件'), list=False),
            S('stock_unit', _tr('库存单位'), list=False), EN('abc', _tr('ABC 分类'), {'A': 'A', 'B': 'B', 'C': 'C'}, list=False), N('reorder_point', _tr('再订货点'), list=False),
            N('max_stock', _tr('最高库存'), list=False), N('min_stock', _tr('最低库存'), list=False), S('storage_cond', _tr('存储条件'), list=False),
            N('gross_kg', _tr('毛重'), list=False), N('net_kg', _tr('净重'), list=False), S('weight_unit', _tr('重量单位'), default='kg', list=False),
            N('volume', _tr('体积'), list=False), S('volume_unit', _tr('体积单位'), list=False), S('barcode', _tr('条码'), list=False), N('min_pack', _tr('最小包装量'), list=False),
            N('box_qty', _tr('单箱标准数量'), list=False), B('lot_ctrl', _tr('批次管理'), list=False), B('sn_ctrl', _tr('序列号管理'), list=False),
            R('prod_workshop', _tr('默认生产车间'), 'workshop', list=False),
            EN('issue_mode', _tr('发料方式'), {'pick': _tr('领料'), 'backflush': _tr('倒冲'), 'line': _tr('线边直取')}, list=False),
            EN('backflush_at', _tr('倒冲时机'), {'report': _tr('报工时'), 'op': _tr('工序完工时'), 'complete': _tr('完工入库时')}, list=False),
            B('key_part', _tr('关键件'), list=False), N('over_receipt_pct', _tr('入库超收比例 %'), list=False),
            R('product_category', _tr('产品分类'), 'material_category', list=False), S('sales_unit', _tr('销售单位'), list=False), N('price_base', _tr('价格基线'), list=False),
            I('delivery_days', _tr('交付周期 天'), list=False), N('sales_moq', _tr('最小起订量(销售)'), list=False), S('pack_spec', _tr('包装规格'), list=False),
            EN('plan_strategy', _tr('计划策略'), {'mts': _tr('按库存生产'), 'mto': _tr('按订单生产'), 'ato': _tr('按订单装配'), 'eto': _tr('按订单设计')}, list=False),
            EN('lot_rule', _tr('批量规则'), {'lfl': _tr('按需'), 'fixed': _tr('固定批量'), 'eoq': _tr('经济批量'), 'period': _tr('期间批量')}, list=False),
            I('fixed_lead_days', _tr('固定提前期 天'), list=False), R('planner', _tr('计划员'), 'employee', list=False),
            EN('insp_mode', _tr('检验方式'), {'exempt': _tr('免检'), 'sample': _tr('抽检'), 'full': _tr('全检')}, list=False), S('insp_std', _tr('检验标准'), list=False),
            S('insp_stage', _tr('检验环节'), list=False), R('insp_plan', _tr('默认检验方案'), 'insp_template', list=False), I('insp_cycle', _tr('检验周期 天'), list=False),
            D('exempt_until', _tr('免检有效期至'), list=False), I('recheck_days', _tr('在库复检周期 天'), list=False), I('expiry_warn_days', _tr('临期预警 天'), list=False),
            S('docs_req', _tr('随货资料'), list=False), B('emergency_release', _tr('允许紧急放行'), list=False),
            S('erp_code', _tr('ERP 物料编码'), list=False), S('inv_type', _tr('存货类型'), list=False), N('default_tax', _tr('默认税率 %'), list=False),
            S('tax_class', _tr('税分类'), list=False), R('hs_code', _tr('海关编码'), 'hs_code', list=False), R('origin', _tr('原产国'), 'country', list=False)],
        'material_category': [S('en_name', _tr('英文名称'), list=False), I('items_n', _tr('挂接数量'), ro=True, default=0), B('is_leaf', _tr('是否末级'), ro=True, default=True),
                              S('erp_code', _tr('对应 ERP 分类编码'), list=False), S('scope', _tr('适用范围')), S('prefix', _tr('编码前缀'), list=False)],
        'customer': reg + [EN('cert', _tr('认证状态'), CERT_ST, default='none', list=False), R('category_ref', _tr('客户分类'), 'partner_category'),
                           R('parent_ref', _tr('上级客户'), 'customer', list=False), R('counterpart', _tr('对应客商（供应商）'), 'supplier', list=False),
                           EN('value_grade', _tr('价值档'), GRADE_ABCD, list=False), EN('credit_rating', _tr('信用评级'),
                                                                                    {'AAA': 'AAA', 'AA': 'AA', 'A': 'A', 'B': 'B', 'C': 'C'}, list=False)],
        'supplier': reg + [R('category_ref', _tr('供应商分类'), 'partner_category'), R('parent_ref', _tr('上级供应商'), 'supplier', list=False),
                           R('counterpart', _tr('对应客商（客户）'), 'customer', list=False), S('biz_roles', _tr('业务角色'), list=False),
                           EN('strategy', _tr('策略档'), {'strategic': _tr('战略'), 'preferred': _tr('优选'), 'approved': _tr('合格'), 'potential': _tr('潜在'),
                                                       'phase_out': _tr('淘汰')}, list=False)],
        'equipment': [S('en_name', _tr('英文名称'), list=False), S('eam_code', _tr('EAM 编码'), list=False), S('asset_owner', _tr('资产归属'), list=False),
                      S('serial_no', _tr('出厂编号'), list=False), N('rated_voltage', _tr('额定电压 V'), list=False), S('ip_rating', _tr('防护等级'), list=False),
                      S('asset_no', _tr('固定资产编号'), list=False), D('purchase_date', _tr('购置日期'), list=False), D('warranty_until', _tr('质保期至'), list=False),
                      D('commission_date', _tr('投产日期'), list=False), R('work_center', _tr('工作中心'), 'work_center', list=False), S('maint_dept', _tr('维保部门'), list=False),
                      D('last_maint', _tr('上次维保'), list=False), D('next_maint', _tr('下次维保'), list=False), N('run_hours', _tr('累计运行时长 h'), ro=True, list=False),
                      I('points_n', _tr('采集点挂载'), ro=True, default=0)],
        'tooling': [S('en_name', _tr('英文名称'), list=False), S('set_no', _tr('套号')), S('control_key', _tr('控制键'), list=False),
                    S('materials', _tr('适用物料'), list=False, hint=_tr('物料编码，逗号分隔；单个产品用"适用产品"')), I('cust_cavities', _tr('客户认定穴数'), list=False),
                    R('customer_ref', _tr('客户'), 'customer', list=False), S('mold_ver', _tr('模具版本'), list=False),
                    EN('life_unit', _tr('寿命计量单位'), {'shot': _tr('模次'), 'piece': _tr('件'), 'hour': _tr('小时'), 'day': _tr('天')}, default='shot', list=False),
                    N('warn_pct', _tr('寿命预警阈值 %'), default=90, list=False), I('life_left', _tr('寿命剩余'), ro=True),
                    EN('ledger', _tr('台账状态'), {'normal': _tr('正常'), 'loaned': _tr('借出'), 'repair': _tr('维修'), 'sealed': _tr('封存'), 'scrapped': _tr('报废')},
                       default='normal', list=False),
                    D('last_maint_date', _tr('上次维保'), list=False), I('maint_days', _tr('保养周期 天'), list=False), N('tonnage', _tr('适用机台吨位'), list=False)],
        'box_category': [EN('carrier', _tr('载具种类'), CARRIER, default='box'), S('en_name', _tr('英文名称'), list=False), S('scope', _tr('适用范围'), list=False),
                         S('prefix', _tr('编码前缀'), list=False), I('items_n', _tr('挂接数量'), ro=True, default=0)],
        'box_type': [EN('carrier', _tr('载具种类'), CARRIER, default='box'), S('en_name', _tr('英文名称'), list=False), S('process', _tr('适用工序'), list=False),
                     S('key_spec', _tr('关键规格'), list=False), N('capacity', _tr('容量'), list=False), I('items_n', _tr('实例数量'), ro=True, default=0),
                     EN('life_mode', _tr('寿命管控方式'), LIFE_MODE, default='none', list=False), T('check_req', _tr('点检要求')), S('remark', _tr('备注'), list=False)],
        'box': [EN('carrier', _tr('载具种类'), CARRIER, default='box'), S('en_name', _tr('英文名称'), list=False), S('spec', _tr('规格型号'), list=False),
                S('process_ws', _tr('适用工序 / 工作站'), list=False), S('control_key', _tr('控制键'), list=False), N('capacity', _tr('容量'), list=False),
                EN('turnover', _tr('周转方式'), {'loop': _tr('循环周转'), 'oneway': _tr('单程'), 'line': _tr('线内周转')}, default='loop', list=False),
                S('protection', _tr('物料防护'), list=False), EN('ledger', _tr('台账状态'), {'normal': _tr('正常'), 'repair': _tr('维修'), 'lost': _tr('丢失'),
                                                                                          'scrapped': _tr('报废')}, default='normal', list=False)],
        'change_type_4m': [S('name', _tr('变更类型名称')), S('scenario', _tr('适用情形'), list=False), T('impact', _tr('影响分析')),
                           S('flow', _tr('审批流'), hint=_tr('审批流程编码（系统 › 审批流程）')),
                           EN('effect', _tr('默认生效方式'), {'immediate': _tr('批准即生效'), 'date': _tr('指定日期'), 'next_lot': _tr('下一批次'), 'stock_out': _tr('库存用完后')},
                              default='immediate'),
                           B('batch_ok', _tr('允许批量'), default=False)],
        'open_event_type': [S('module', _tr('来源模块')), J('schema', _tr('载荷结构')),
                            EN('semantics', _tr('投递语义'), {'at_least_once': _tr('至少一次'), 'at_most_once': _tr('至多一次'), 'exactly_once': _tr('恰好一次（幂等键）')},
                               default='at_least_once'),
                            I('retention_days', _tr('保留期 天'), default=30), S('entity', _tr('对应实体'), list=False)],
        'gauge': [R('gauge_type', _tr('检具类型'), 'gauge_type', list=False)],
        'tool': [R('tool_type', _tr('刀具类型'), 'tool_type', list=False)],
        'workstation': [R('work_center', _tr('工作中心'), 'work_center', list=False)],
        'route_step': [R('work_center', _tr('工作中心'), 'work_center')],
        'bom': [R('mbom', _tr('制造 BOM'), 'mbom', ro=True, list=False), N('loss_pct', _tr('损耗率 %'), list=False)],
        'ctrl_doc': [R('doc_type', _tr('文档类型'), 'doc_type'), EN('secrecy', _tr('密级'), {'public': _tr('公开'), 'internal': _tr('内部'), 'secret': _tr('秘密'),
                                                                                     'confidential': _tr('机密')}, list=False),
                     D('keep_until', _tr('保留至'), ro=True, list=False)],
        'op_pause': [R('reason_code', _tr('停机原因'), 'downtime_reason', list=False)],
        'purchase_order': [R('project', _tr('项目'), 'project', list=False)],
        'work_order': [R('project', _tr('项目'), 'project', list=False)],
        'validation_rule': [EN('dq_dim', _tr('质量维度'), {'complete': _tr('完整性'), 'valid': _tr('有效性'), 'unique': _tr('唯一性'), 'consistent': _tr('一致性'),
                                                       'timely': _tr('及时性'), 'accurate': _tr('准确性')}, list=False),
                            S('authority', _tr('权威源'), list=False), N('weight', _tr('权重'), default=1, list=False), N('pass_pct', _tr('通过率 %'), ro=True),
                            N('dq_target', _tr('达标阈值 %'), default=95, list=False)],
    }


# 页签：(键, 中文名, {'filter': {字段: 值}} 或 {'view': 视图名})；所有有公共分组的档案默认 全部 / 已发布 / 审核中 / 草稿 / 已冻结
STD_TABS = [('all', '全部', {}), ('published', '已发布', {'filter': {'md_status': 'published'}}), ('review', '审核中', {'filter': {'md_status': 'review'}}),
            ('draft', '草稿', {'filter': {'md_status': 'draft'}}), ('frozen', '已冻结', {'filter': {'md_status': 'frozen'}})]
TABS = {
    'team': [('all', '全部', {}), ('published', '已发布', {'filter': {'md_status': 'published'}}), ('unpub', '未发布', {'view': 'md_unpublished'})],
    'plant': [('all', '全部', {}), ('published', '已发布', {'filter': {'md_status': 'published'}}), ('unpub', '未发布', {'view': 'md_unpublished'})],
    'org_unit': [('all', '全部', {}), ('unpub', '未发布', {'view': 'md_unpublished'})],
    'employee': [('all', '全部', {}), ('published', '已发布', {'filter': {'md_status': 'published'}}), ('diff', '同步差异', {'filter': {'sync_status': 'diff'}})],
    'warehouse': [('all', '全部', {}), ('physical', '实体仓', {'filter': {'kind': 'physical'}}), ('line', '线边仓', {'filter': {'kind': 'line'}}),
                  ('consign', '委外虚仓', {'filter': {'kind': 'consign'}}), ('noerp', 'ERP 仓库编码待确认', {'view': 'no_erp_code'})],
    'storage_area': [('all', '全部', {}), ('restrict', '限制出库', {'filter': {'restrict_out': 'true'}})],
    'location': [('all', '全部', {}), ('draft', '草稿', {'filter': {'md_status': 'draft'}})],
    'material': STD_TABS + [('sell', '可销售', {'filter': {'can_sell': 'true'}})],
    'mbom': [('all', '全部', {}), ('active', '生效版本', {'filter': {'vstatus': 'active'}}), ('draft', '草稿版本', {'filter': {'vstatus': 'draft'}}),
             ('inactive', '失效版本', {'filter': {'vstatus': 'inactive'}})],
    'fx_rate': [('all', '全部', {}), ('M', '记账 M', {'filter': {'rtype': 'M'}}), ('P', '计划 P', {'filter': {'rtype': 'P'}}), ('G', '本位币→集团币', {'filter': {'rtype': 'G'}})],
    'mdm_subscription': [('all', '全部', {}), ('on', '启用', {'filter': {'status': 'active'}}), ('off', '停用', {'filter': {'status': 'disabled'}}),
                         ('ext', '外部系统', {'filter': {'external': 'true'}})],
    'mdm_dist': [('all', '全部', {}), ('ok', '成功', {'filter': {'receipt': 'ok'}}), ('fail', '失败', {'view': 'dist_failed'}), ('timeout', '超时告警', {'filter': {'receipt': 'timeout'}})],
    'mdm_xref': [('all', '全部', {}), ('sap', 'SAP', {'filter': {'system': 'SAP'}}), ('kingdee', '金蝶', {'filter': {'system': 'Kingdee'}})],
    'mdm_recon': [('all', '全部', {}), ('ok', '一致', {'filter': {'result': 'ok'}}), ('diff', '差异', {'filter': {'result': 'diff'}})],
    'mdm_struct_sync': [('all', '全部', {}), ('ok', '成功', {'filter': {'result': 'ok'}}), ('diff', '差异', {'filter': {'result': 'diff'}}),
                        ('pending', '未下发', {'filter': {'result': 'pending'}})],
    'mdm_task': [('all', '全部', {}), ('todo', '待处理', {'filter': {'status': 'todo'}}), ('doing', '处理中', {'filter': {'status': 'doing'}}),
                 ('done', '已完成', {'filter': {'status': 'done'}})],
    'mdm_exception': [('all', '全部', {}), ('open', '待处置', {'filter': {'status': 'open'}})],
    'mdm_dup': [('all', '全部', {}), ('pending', '待判定', {'filter': {'verdict': 'pending'}}), ('dup', '确认重复', {'filter': {'verdict': 'dup'}})],
    'mdm_merge': [('all', '全部', {}), ('draft', '待执行', {'filter': {'status': 'draft'}}), ('approving', '待审批', {'filter': {'status': 'approving'}}),
                  ('done', '已并入', {'filter': {'status': 'done'}})],
    'mdm_completeness': [('all', '全部', {}), ('rework', '待返工', {'filter': {'status': 'rework'}})],
    'validation_rule': [('all', '全部', {}), ('on', '启用', {'filter': {'status': 'active'}}), ('off', '停用', {'filter': {'status': 'disabled'}})],
}

# 默认表单分组（"实施 › 表单配置"里改过的优先）：实体 → [(组名, [字段])]；没列到的字段归"其他"
PUB = ['md_source', 'md_from', 'md_to', 'md_dept', 'md_owner']
FORMS = {
    'material': [('基本', ['code', 'name', 'vi_name', 'spec', 'plant', 'category', 'unit', 'comp_type', 'mtype', 'shelf_days', 'hazardous', 'attr', 'can_buy', 'can_sell',
                          'can_make', 'can_outsource', 'can_stock', 'model', 'lifecycle', 'variants', 'safety_stock', 'price', 'weight_kg']),
                 ('采购视图', ['buy_group', 'default_supplier', 'buy_lead_days', 'moq', 'buy_unit', 'buy_rate', 'supply_mode', 'pref_grade', 'pref_scope', 'ban_reason', 'limit_cond']),
                 ('库存视图', ['stock_unit', 'abc', 'reorder_point', 'max_stock', 'min_stock', 'storage_cond', 'gross_kg', 'net_kg', 'weight_unit', 'volume', 'volume_unit',
                           'barcode', 'min_pack', 'box_qty', 'lot_ctrl', 'sn_ctrl']),
                 ('生产视图', ['prod_workshop', 'issue_mode', 'backflush_at', 'key_part', 'over_report_pct', 'over_receipt_pct']),
                 ('销售视图', ['product_category', 'sales_unit', 'price_base', 'delivery_days', 'sales_moq', 'pack_spec']),
                 ('计划视图', ['plan_strategy', 'lot_rule', 'fixed_lead_days', 'planner']),
                 ('质量视图', ['insp_mode', 'insp_std', 'insp_stage', 'insp_plan', 'insp_cycle', 'exempt_until', 'recheck_days', 'expiry_warn_days', 'docs_req', 'emergency_release']),
                 ('ERP 对接', ['erp_code', 'inv_type', 'default_tax', 'tax_class']), ('外贸', ['hs_code', 'origin']), ('公共', PUB)],
    'customer': [('基本', ['code', 'name', 'short_name', 'mnemonic', 'en_name', 'category_ref', 'industry', 'tax_no', 'duns', 'cert']),
                 ('注册信息', ['reg_name', 'reg_no', 'reg_idtype', 'reg_org', 'reg_until', 'reg_country', 'reg_region', 'reg_zip', 'reg_address', 'reg_capital', 'reg_currency',
                           'founded', 'legal_rep', 'biz_scope']),
                 ('经营信息', ['nature', 'company_type', 'size', 'staff_n', 'revenue', 'intro']),
                 ('通讯', ['country', 'region', 'address', 'zip', 'phone', 'email', 'website', 'contact']),
                 ('分类与关系', ['tags', 'parent_ref', 'create_org', 'use_org', 'counterpart']), ('评价结论', ['value_grade', 'credit_rating']),
                 ('商务', ['invoice_title', 'bank', 'bank_account', 'credit_limit', 'pay_term', 'settle', 'pay_type', 'terms_days', 'tax_rate', 'currency', 'salesman']),
                 ('公共', PUB)],
    'supplier': [('基本', ['code', 'name', 'short_name', 'mnemonic', 'en_name', 'category_ref', 'category', 'industry', 'tax_no', 'duns', 'cert']),
                 ('注册信息', ['reg_name', 'reg_no', 'reg_idtype', 'reg_org', 'reg_until', 'reg_country', 'reg_region', 'reg_zip', 'reg_address', 'reg_capital', 'reg_currency',
                           'founded', 'legal_rep', 'biz_scope']),
                 ('经营信息', ['nature', 'company_type', 'size', 'staff_n', 'revenue', 'intro']),
                 ('通讯', ['country', 'region', 'address', 'zip', 'phone', 'email', 'website', 'contact']),
                 ('分类与关系', ['tags', 'parent_ref', 'create_org', 'use_org', 'counterpart', 'biz_roles']), ('评价结论', ['strategy', 'approval']),
                 ('商务', ['bank', 'bank_account', 'pay_term', 'settle', 'pay_type', 'terms_days', 'tax_rate', 'qual']), ('公共', PUB)],
    'plant': [('基本', ['code', 'name', 'en_name', 'legal', 'ptype', 'erp_code', 'country', 'address', 'phone']),
              ('运行口径', ['timezone', 'calendar', 'erp_tax', 'bonded', 'cost_center']), ('公共', PUB)],
    'warehouse': [('基本', ['code', 'name', 'en_name', 'inv_org', 'wtype']),
                  ('属性', ['keeper', 'address', 'kind', 'bonded', 'loc_mgmt', 'allow_neg', 'safety_days', 'consigned']), ('对照', ['erp_code']), ('公共', PUB)],
    'org_unit': [('基本', ['code', 'name', 'en_name', 'otype', 'parent', 'cost_center', 'plant', 'sort']), ('场地', ['area', 'site']),
                 ('职能类型', ['f_purchase', 'f_sales', 'f_prod', 'f_stock', 'f_qc', 'f_outsource', 'f_plan', 'f_rd', 'f_equip']),
                 ('ERP 核算对照', ['acct_type', 'erp_code', 'currency']), ('法人工商信息', ['tax_no', 'legal_rep', 'reg_address', 'company_type']), ('公共', PUB)],
    'employee': [('基本', ['code', 'name', 'en_name', 'org', 'team', 'post', 'job_post', 'ptype', 'work_type', 'skill_level', 'reports_to', 'phone', 'skills']),
                 ('平台同步', ['hire_date', 'card_no', 'leave_date']), ('公共', PUB)],
    'equipment': [('基本', ['code', 'name', 'en_name', 'etype', 'template', 'line', 'location', 'work_center', 'eam_code', 'asset_owner']),
                  ('技术', ['vendor', 'model', 'serial_no', 'rated_voltage', 'rated_kw', 'ip_rating', 'ideal_cycle_s']),
                  ('资产', ['asset_no', 'purchase_date', 'warranty_until', 'install_date', 'commission_date']), ('维保', ['maint_dept', 'last_maint', 'next_maint']), ('公共', PUB)],
    'tooling': [('基本', ['code', 'name', 'en_name', 'set_no', 'ttype', 'tooling_type', 'control_key', 'product', 'materials', 'cust_cavities', 'cavities', 'customer_ref',
                        'owner', 'customer_asset', 'mold_ver']),
                ('寿命与位置', ['life_shots', 'life_unit', 'shots', 'warn_pct', 'location', 'equipment', 'status', 'ledger', 'last_maint_date', 'maint_days', 'maint_every', 'tonnage']),
                ('公共', PUB)],
    'std_time': [('基本', ['code', 'name', 'material', 'process', 'work_center', 'plant']),
                 ('工时', ['setup_min', 'run_s', 'base_qty', 'wait_min', 'move_min', 'change_min', 'basis', 'tsource', 'allow_pct', 'remark']),
                 ('测时记录', ['rating', 'obs_n', 'measured_on', 'measured_by']), ('公共', PUB)],
    'mbom': [('抬头', ['code', 'product', 'plant', 'base_qty', 'version', 'valid_from', 'valid_to', 'lot_min', 'lot_max', 'alt_version', 'usage', 'ebom', 'route', 'sync_status',
                     'btype', 'base_unit']), ('公共', PUB)],
    'sub_plan': [('基本', ['code', 'name', 'main', 'strategy', 'mode']), ('适用', ['scope', 'product', 'remark']), ('公共', PUB)],
    'work_center': [('基本', ['code', 'name', 'en_name', 'workshop', 'wctype', 'capacity', 'cap_unit', 'parallel', 'util_pct', 'calendar', 'pattern', 'manager', 'plant',
                            'cost_center', 'proc_cat', 'default_shift']), ('公共', PUB)],
    'project': [('基本', ['code', 'name', 'en_name', 'ptype', 'customer', 'manager', 'remark']), ('进度', ['stage', 'start', 'plan_end']), ('成本', ['budget']),
                ('关联', ['obj_type', 'obj']), ('公共', PUB)],
    'pay_term': [('基本', ['code', 'name', 'en_name']),
                 ('标准条款', ['days', 'base', 'fixed_day', 'extra_months', 'day_limit', 'disc_days1', 'disc_pct1', 'disc_days2', 'disc_pct2']),
                 ('付款执行', ['pay_method', 'installments', 'settle']), ('公共', PUB)],
    'country': [('基本', ['code', 'name', 'en_name', 'iso3', 'iso_num', 'timezone', 'phone_code']), ('规则', ['id_type', 'language', 'currency']), ('公共', PUB)],
    'id_type': [('基本', ['code', 'name', 'en_name', 'country', 'subject', 'length']), ('规则', ['regex', 'method', 'unique', 'dedup_key']), ('公共', PUB)],
    'mdm_setting': [('基本信息', ['code', 'name', 'domain', 'key', 'ctype', 'remark', 'child_add', 'override_fields', 'conflict']), ('取值', ['default_value', 'value', 'options']),
                    ('生效', ['scope', 'entities']), ('管控', ['editable', 'role', 'status'])],
}


def extend(entities: list):
    """把本模块的实体加进 ENTITIES，并给已有实体补字段 / 动作 / 子表（只追加，不改原定义的含义）。"""
    by = {e.name: e for e in entities}
    entities.extend(ENTITIES_MDM)
    entities.extend(ENTITIES_REF)

    def add(ent, *fields):
        have = {f.name for f in by[ent].fields}
        by[ent].fields.extend(f for f in fields if f.name not in have)
    for ent, fields in _ext_fields().items():
        add(ent, *fields)
    for ent, lab in LC_EXISTING.items():
        add(ent, *md_fields(_tr(lab)))
    for e in ENTITIES_MDM + ENTITIES_REF + [by[n] for n in LC_EXISTING]:
        if any(f.name == 'md_status' for f in e.fields):
            for k, v in MD_ACTIONS.items():
                e.actions.setdefault(k, v)
    by = {e.name: e for e in entities}
    for ent, ch in (('plant', ('warehouse', 'inv_org')), ('warehouse', ('storage_area', 'warehouse')), ('work_center', ('workstation', 'work_center')),
                    ('open_event_type', ('event_type_version', 'event_type'))):
        if ch not in by[ent].children:
            by[ent].children.append(ch)
    by['location'].menu = True
    by['employee'].actions.setdefault('open_user', _tr('开通登录账号'))
    by['op_pause'].actions.setdefault('classify', _tr('AI 归类停机原因'))
    by['open_event_type'].actions.setdefault('gen_schema', _tr('生成载荷草稿'))
    by['open_event_type'].actions.setdefault('new_version', _tr('发布新版本'))
