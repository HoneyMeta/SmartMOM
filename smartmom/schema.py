"""实体定义：一份定义同时生成数据库表、通用 CRUD 接口和前端列表/表单。

F(字段名, 中文名, 类型, ...)：类型 str/text/int/float/bool/date/datetime/enum/ref/json
E(实体名, 中文名, 模块, 字段..., children=[(子实体, 外键字段)], actions={动作: 中文名}, internal=只读/隐藏)
"""
from dataclasses import dataclass, field
from typing import Any

import sqlalchemy as sa


@dataclass
class F:
    name: str
    label: str
    t: str = 'str'
    ref: str | None = None
    enum: dict | None = None
    req: bool = False
    list: bool = True            # 是否出现在列表
    default: Any = None
    ro: bool = False             # 表单里只读（系统维护）
    auto: str | None = None      # 自动编号格式，如 'WO{d}{n:03}'
    search: bool = False
    unique: bool = False
    hint: str = ''
    pick: str | None = None      # 文本字段改成下拉选择：uom 计量单位 / currency 币种 / role 角色 / post 岗位 / process 工序 / customer 客户…（值仍存文本，见 PICKS）
    many: bool = False           # 可多选：存成英文逗号分隔
    dec: int | None = None       # 小数字段的显示：0 = 有几位显示几位（BOM 用量：0.02563 不显示成 0.0256）；None = 列表按大小取 1 到 4 位
    by: Any = None               # 联动：[[上级字段, 下级里的列 / 取值参数], ...]，由近到远，界面用第一个有值的（见 HIER）
    ref_from: str | None = None  # 引用的实体由另一个字段决定（来源单据类型 → 来源单据），存的仍是 id
    fills: dict | None = None    # 选了 ref_from 的记录后带出：{本表字段: [对方字段, ...]}（取第一个有值的）
    fill: str | None = None      # 新建时表单里预填（可改）：me 当前用户的姓名 / now 现在 / today 今天（见 FILLS）
    hide: Any = None             # list of keys; 选项字段在「字典」里设成不显示的键：下拉里不列（已存的值照常显示名称），由 cfgcenter.core.apply_dict 维护


@dataclass
class E:
    name: str
    label: str
    module: str
    fields: list
    children: list = field(default_factory=list)
    actions: dict = field(default_factory=dict)
    internal: bool = False       # 系统写入、界面只读
    order: str = '-id'
    menu: bool = True


def S(n, l, **k): return F(n, l, 'str', **k)
def T(n, l, **k): return F(n, l, 'text', list=False, **k)
def I(n, l, **k): return F(n, l, 'int', **k)
def N(n, l, **k): return F(n, l, 'float', **k)
def B(n, l, **k): return F(n, l, 'bool', **k)
def D(n, l, **k): return F(n, l, 'date', **k)
def DT(n, l, **k): return F(n, l, 'datetime', **k)
def EN(n, l, enum, **k): return F(n, l, 'enum', enum=enum, **k)
def R(n, l, ref, **k): return F(n, l, 'ref', ref=ref, **k)
def J(n, l, **k): return F(n, l, 'json', list=False, **k)
def CODE(l='编码', auto=None): return F('code', l, 'str', req=auto is None, unique=True, search=True, auto=auto)
def NAME(l='名称'): return F('name', l, 'str', req=True, search=True)


PROCESS_T = {'melting': '熔炼', 'treatment': '球化孕育', 'molding': '造型浇注', 'cooling': '冷却落砂', 'cleaning': '清理抛丸', 'receiving': '来料',
             'machining': '机加工', 'deburr': '去毛刺', 'inspection': '检测', 'storage': '入库', 'other': '其他'}
EQUIP_T = {'furnace': '中频炉', 'treatment': '球化站', 'sand': '砂处理', 'molding': '造型线', 'cooling': '冷却线', 'shotblast': '抛丸机', 'receiving': '收货台',
           'cnc': '加工中心', 'deburr': '去毛刺单元', 'inspection': '检测站', 'warehouse': '立体仓库', 'agv': 'AGV', 'crew': '班组', 'other': '其他'}
ROLES = {'admin': '系统管理员', 'manager': '厂长/经理', 'planner': '计划员', 'leader': '班组长', 'operator': '操作工', 'qc': '质检员', 'maint': '设备员',
         'warehouse': '仓管员', 'engineer': '工艺工程师'}

ENTITIES: list[E] = [
    # ---------------- 主数据 ----------------
    E('plant', '工厂', '主数据', [CODE(), NAME(), S('address', '地址'), S('vf_source', '虚拟工厂来源', list=False, hint='如 http://127.0.0.1:8800|foundry-housing')],
      children=[('workshop', 'plant')]),
    E('workshop', '车间', '主数据', [CODE(), NAME(), R('plant', '工厂', 'plant'),
                                   EN('wtype', '类型', {'foundry': '铸造', 'machining': '机加', 'warehouse': '仓储', 'other': '其他'})],
      children=[('line', 'workshop')]),
    E('line', '产线', '主数据', [CODE(), NAME(), R('workshop', '车间', 'workshop')], children=[('workstation', 'line')]),
    E('process', '工序', '主数据', [CODE(), NAME(), EN('ptype', '类型', PROCESS_T), N('std_cycle_s', '标准节拍 s'), T('desc', '说明')]),
    E('workstation', '工位', '主数据', [CODE(), NAME(), R('line', '产线', 'line'), R('process', '工序', 'process'), R('equipment', '设备', 'equipment'),
                                     S('group', '工位组', hint='同组工位可互相替代，如 CNC')]),
    E('material', '物料', '主数据', [CODE(), NAME(), S('spec', '规格'), S('unit', '单位', default='件'),
                                  EN('mtype', '类型', {'raw': '原材料', 'semi': '半成品', 'fg': '成品', 'aux': '辅料', 'consumable': '易耗品'}),
                                  N('safety_stock', '安全库存'), N('price', '单价 元'), N('weight_kg', '单重 kg')]),
    E('bom', 'BOM', '主数据', [R('product', '产品', 'material', req=True), R('component', '子件', 'material', req=True), N('qty', '用量', req=True, dec=0),
                             S('unit', '单位'), S('remark', '备注')], order='product'),
    E('route', '工艺路线', '主数据', [CODE(), NAME(), R('product', '产品', 'material'), S('version', '版本', default='V1'),
                                   EN('status', '状态', {'draft': '草稿', 'active': '生效', 'obsolete': '作废'}, default='active')],
      children=[('route_step', 'route')]),
    E('route_step', '工艺步骤', '主数据', [R('route', '工艺路线', 'route', req=True), I('seq', '顺序', req=True), R('process', '工序', 'process', req=True),
                                       S('station_group', '工位组/工位', hint='如 CNC、MOLD1'), N('std_cycle_s', '标准节拍 s'),
                                       B('inspection', '检验点'), EN('report_mode', '报工方式', {'auto': '设备自动', 'manual': '人工', 'scan': '扫码'}, default='auto'),
                                       B('fai', '首检放行', hint='开工/换型后须首检放行才能量产报工'), T('instruction', '作业指示'), J('params', '工艺参数')],
      order='seq', menu=False),
    E('shift', '班次', '主数据', [CODE(), NAME(), S('start', '开始', hint='HH:MM'), S('end', '结束'), B('active', '排产启用', default=True),
                                I('break_min', '休息 min', default=0)]),
    # 排产约束主数据（services/scheduling.py 使用）
    E('skill', '人员技能', '主数据', [R('employee', '员工', 'employee', req=True), R('process', '工序', 'process'), S('station_group', '工位组', hint='如 CNC；空=该工序全部'),
                                   R('equipment', '设备', 'equipment', hint='空=工位组内全部设备'),
                                   EN('level', '等级', {'1': '学徒（需带教）', '2': '熟练', '3': '骨干', '4': '可带教'}, default='2'), D('valid_until', '有效期至')], order='employee'),
    E('changeover', '换型时间', '主数据', [S('station_group', '工位组', req=True), R('from_product', '换型前产品', 'material'), R('to_product', '换型后产品', 'material'),
                                       N('minutes', '换型 min', req=True), S('remark', '说明')], order='station_group'),
    E('team', '班组', '主数据', [CODE(), NAME(), R('shift', '班次', 'shift'), S('leader', '班组长')], children=[('employee', 'team')]),
    E('employee', '员工', '主数据', [CODE('工号'), NAME('姓名'), R('team', '班组', 'team'), S('post', '岗位'), S('phone', '电话'), S('skills', '技能')]),
    E('defect_code', '缺陷代码', '质量管理', [CODE(), NAME(), EN('category', '类别', {'casting': '铸造', 'machining': '机加', 'appearance': '外观', 'other': '其他'}),
                                         EN('severity', '严重度', {'critical': '致命', 'major': '严重', 'minor': '轻微'}), R('process', '责任工序', 'process')]),

    # ---------------- 生产 ----------------
    E('work_order', '生产工单', '生产管理', [
        CODE('工单号', auto='WO{d}{n:03}'), R('product', '产品', 'material', req=True), R('route', '工艺路线', 'route'), I('qty', '计划数量', req=True),
        I('qty_done', '完工', ro=True, default=0), I('qty_scrap', '报废', ro=True, default=0), DT('start_plan', '计划开始'), DT('due', '交期'),
        EN('status', '状态', {'draft': '草稿', 'released': '已下达', 'in_progress': '生产中', 'completed': '已完工', 'closed': '已关闭', 'cancelled': '已取消'},
           default='draft', ro=True),
        I('priority', '优先级', default=5, hint='1 最高'), S('customer', '客户'), S('remark', '备注', list=False),
        DT('released_at', '下达时间', ro=True, list=False), DT('completed_at', '完工时间', ro=True, list=False)],
      children=[('wo_op', 'work_order'), ('report', 'work_order'), ('material_issue', 'work_order')],
      actions={'release': '下达', 'close': '关闭', 'cancel': '取消'}),
    E('wo_op', '工单工序', '生产管理', [
        R('work_order', '工单', 'work_order', req=True), I('seq', '顺序'), R('process', '工序', 'process'), S('station_group', '工位组'),
        I('qty_plan', '计划'), I('qty_good', '合格', default=0), I('qty_ng', '不良', default=0), DT('plan_start', '计划开始'), DT('plan_end', '计划结束'),
        DT('act_start', '实际开始'), DT('act_end', '实际结束'),
        EN('status', '状态', {'waiting': '待开工', 'ready': '可开工', 'running': '进行中', 'done': '完成'}, default='waiting'),
        R('assignee', '派工给', 'employee'), S('machines', '排产设备', list=False), N('setup_min', '换型 min', list=False), J('conflicts', '排程冲突')],
      order='seq', menu=False, actions={'dispatch': '派工'}),
    E('report', '报工记录', '生产管理', [
        CODE('报工单号', auto='BG{d}{n:04}'), R('work_order', '工单', 'work_order'), R('wo_op', '工序', 'wo_op', list=False), R('process', '工序', 'process'),
        R('employee', '报工人', 'employee'), R('equipment', '设备', 'equipment'), I('qty_good', '合格'), I('qty_ng', '不良'), R('defect', '缺陷', 'defect_code'),
        DT('start', '开始'), DT('end', '结束'),
        EN('source', '来源', {'auto': '设备自动', 'manual': '人工', 'mobile': '手机扫码', 'scan': '扫码枪', 'terminal': '工位终端'}, default='manual'),
        S('remark', '备注', list=False), I('interval_min', '汇总间隔 min', list=False, hint='设备自动报工按此间隔汇总成一条'),
        R('shift', '班次', 'shift', list=False), S('idem_key', '幂等键', list=False, unique=True, ro=True)]),
    E('material_issue', '领料退料', '生产管理', [
        CODE('单号', auto='LL{d}{n:03}'), EN('kind', '类型', {'issue': '领料', 'return': '退料'}, default='issue'), R('work_order', '工单', 'work_order'),
        R('material', '物料', 'material', req=True), N('qty', '数量', req=True), R('warehouse', '仓库', 'warehouse'), S('lot', '批次'),
        R('employee', '经办人', 'employee'), DT('time', '时间')]),
    E('wo_kitting', '物料齐套', '生产管理', [
        R('work_order', '工单', 'work_order', req=True), R('material', '物料', 'material', req=True), N('qty_need', '需求'), N('qty_ready', '已备'),
        DT('eta', '预计到料', hint='缺料时填写；排产从到料时间之后开始'), EN('status', '齐套', {'ready': '齐套', 'partial': '部分', 'short': '缺料'}, ro=True),
        S('remark', '备注', list=False)], order='work_order'),
    E('attendance', '上下工记录', '生产管理', [
        R('employee', '员工', 'employee', req=True), S('workstations', '看管设备', hint='一人多机：逗号分隔'), R('shift', '班次', 'shift'),
        DT('clock_on', '上工'), DT('clock_off', '下工'), N('hours', '工时 h', ro=True), EN('source', '来源', {'terminal': '工位终端', 'mobile': '手机', 'manual': '补录'}, default='terminal')],
      order='-clock_on'),
    E('worker_daily', '工人日报', '生产管理', [
        CODE('日报号', auto='RB{d}{n:03}'), D('day', '日期', req=True), R('shift', '班次', 'shift'), R('employee', '员工', 'employee', req=True), R('team', '班组', 'team'),
        I('qty_good', '合格'), I('qty_ng', '不良'), N('hours', '工时 h'), N('downtime_min', '停机 min'), T('remark', '备注'), J('lines', '明细'),
        EN('status', '状态', {'draft': '草稿', 'submitted': '待审核', 'approved': '已审核', 'rejected': '已退回'}, default='draft', ro=True),
        DT('submitted_at', '提交时间', ro=True, list=False), S('reviewer', '审核人', ro=True), DT('reviewed_at', '审核时间', ro=True, list=False), S('review_note', '审核意见', list=False)],
      order='-day', actions={'approve': '审核通过', 'reject': '退回'}),
    E('part', '在制品/一件一码', '生产管理', [
        S('sn', '零件码', search=True, unique=True), R('product', '产品', 'material'), R('work_order', '工单', 'work_order'),
        EN('status', '状态', {'wip': '在制', 'good': '检验合格', 'fg': '成品入库', 'shipped': '已发运', 'scrap': '报废', 'raw_store': '毛坯库', 'rework': '返修中', 'hold': '冻结'}),
        S('station', '当前位置'), S('heat', '炉次/批次', search=True), S('ladle', '浇包', list=False), S('mold', '砂型', list=False), I('cavity', '型腔', list=False),
        N('pour_temp', '浇注温度'), N('mg', '残镁 %', list=False), N('sand_moisture', '型砂水分 %', list=False), N('compactability', '紧实率', list=False),
        N('ce', '碳当量', list=False), S('machine', '加工机床'), I('rework_count', '返修次数', default=0), S('scrap_cause', '报废原因'),
        DT('born_at', '投产时间'), DT('finished_at', '完成时间', list=False)], internal=True, order='-id'),
    E('part_event', '零件事件', '生产管理', [S('sn', '零件码', search=True), DT('t', '时间'), S('station', '工位'), S('event', '事件'), J('data', '数据')],
      internal=True, menu=False),
    E('shipment', '发运记录', '仓储物流', [CODE('发运单', auto='FY{d}{n:03}'), I('qty', '数量'), S('customer', '客户'), R('work_order', '工单', 'work_order'),
                                       DT('time', '时间')], internal=True),

    # ---------------- 质量 ----------------
    E('insp_template', '检验模板', '质量管理', [CODE(), NAME(), EN('itype', '检验类型', {'IQC': '来料检验', 'IPQC': '过程检验', 'FAI': '首件检验', 'OQC': '出货检验', 'patrol': '巡检'}),
                                           R('material', '物料', 'material'), R('process', '工序', 'process'), S('sample_rule', '抽样规则')],
      children=[('insp_item', 'template')]),
    E('insp_item', '检验项目', '质量管理', [R('template', '模板', 'insp_template', req=True), I('seq', '顺序'), NAME('项目'), S('char', '特性代码', hint='SPC 用，如 BORE_DIA'),
                                       S('method', '方法/量具'), S('std', '标准'), N('lo', '下限'), N('hi', '上限'), S('unit', '单位'), B('key', '关键特性')],
      order='seq', menu=False),
    E('insp_record', '检验记录', '质量管理', [
        CODE('检验单号', auto='JY{d}{n:04}'), R('template', '模板', 'insp_template'), EN('itype', '类型', {'IQC': '来料', 'IPQC': '过程', 'FAI': '首件', 'OQC': '出货', 'patrol': '巡检'}),
        R('work_order', '工单', 'work_order'), S('sn', '零件码', search=True), S('lot', '批次'), S('station', '工位'), I('qty_sample', '样本数', default=1),
        I('qty_ng', '不合格数', default=0), EN('result', '结论', {'OK': '合格', 'NG': '不合格', 'pending': '待判'}, default='pending'),
        R('inspector', '检验员', 'employee'), DT('time', '时间'), EN('source', '来源', {'auto': '设备自动', 'manual': '人工', 'import': '导入'}, default='manual'),
        S('remark', '备注', list=False)], children=[('insp_value', 'record')]),
    E('insp_value', '检验值', '质量管理', [R('record', '检验单', 'insp_record', req=True), R('item', '项目', 'insp_item'), S('char', '特性代码'),
                                       N('value', '测量值'), S('text', '文字结果'), B('ok', '合格')], order='id', internal=True, menu=False),
    E('ncr', '不合格品', '质量管理', [
        CODE('NCR 号', auto='NCR{d}{n:03}'), S('sn', '零件码', search=True), S('lot', '批次'), R('work_order', '工单', 'work_order'), R('material', '物料', 'material'),
        I('qty', '数量', default=1), R('defect', '缺陷', 'defect_code'), S('station', '发现工位'), DT('found_at', '发现时间'), S('found_by', '发现人'),
        EN('source', '来源', {'auto': '设备自动', 'manual': '人工'}, default='manual'),
        EN('disposition', '处置', {'pending': '待处置', 'rework': '返修', 'scrap': '报废', 'concession': '让步接收', 'return': '退供应商'}, default='pending'),
        EN('status', '状态', {'open': '待处理', 'reviewing': '评审中', 'closed': '已关闭'}, default='open'), T('root_cause', '原因分析'), T('action', '纠正措施'),
        DT('closed_at', '关闭时间', list=False),
        # 迁移 v0885：报工时登记的不良记下是哪条报工；关闭时按处置结果回写那道工序 / 工单的数量，回写了多少记在这里（再次关闭只补差额）
        R('report', '来源报工', 'report', ro=True, list=False), I('post_good', '已回写合格数', ro=True, list=False),
        I('post_scrap', '已回写报废数', ro=True, list=False)],
      children=[('rework', 'ncr')], actions={'rework': '返修', 'scrap': '报废', 'concession': '让步接收', 'close': '关闭', 'to8d': '发起 8D'}),
    E('rework', '返修记录', '质量管理', [CODE('单号', auto='FX{d}{n:03}'), R('ncr', 'NCR', 'ncr'), S('sn', '零件码', search=True), S('station', '返修工位'),
                                     R('employee', '返修人', 'employee'), EN('result', '结果', {'ok': '合格', 'fail': '仍不合格', 'doing': '进行中'}), DT('time', '时间'),
                                     S('remark', '备注'), S('method', '返修方法', list=False), DT('finished_at', '返修完成', list=False),
                                     R('recheck', '复检单', 'insp_record', ro=True), EN('recheck_result', '复检结论', {'OK': '合格', 'NG': '不合格'}, ro=True),
                                     S('recheck_by', '复检人', ro=True, list=False), DT('recheck_at', '复检时间', ro=True)],
      actions={'finish': '返修完成', 'recheck': '复检'}),
    # 首检放行：开工 / 换型 / 换刀后首件检验合格并放行，才能量产报工（services/gates.py）
    E('first_article', '首检', '质量管理', [
        CODE('首检单号', auto='SJ{d}{n:03}'), R('work_order', '工单', 'work_order', req=True), R('wo_op', '工序', 'wo_op', list=False), R('process', '工序', 'process'),
        R('equipment', '设备', 'equipment'), S('sn', '首件零件码'), EN('trigger', '触发', {'start': '开工', 'changeover': '换型', 'tool': '换刀', 'shift': '换班', 'repair': '维修后'}, default='start'),
        EN('status', '状态', {'pending': '待检', 'approved': '已放行', 'rejected': '不放行'}, default='pending', ro=True), R('record', '检验单', 'insp_record', ro=True),
        S('requested_by', '申请人'), DT('requested_at', '申请时间'), S('decided_by', '判定人', ro=True), DT('decided_at', '放行时间', ro=True), S('remark', '说明')],
      actions={'approve': '放行', 'reject': '不放行'}),
    E('lot_hold', '批次冻结', '质量管理', [
        CODE('冻结单号', auto='HD{d}{n:03}'), S('lot', '批次/炉次', req=True, search=True), R('material', '物料', 'material'), S('reason', '冻结原因', req=True),
        EN('status', '状态', {'hold': '冻结中', 'released': '已解冻'}, default='hold', ro=True), I('parts', '涉及零件', ro=True), S('held_by', '冻结人', ro=True),
        DT('held_at', '冻结时间', ro=True), S('released_by', '解冻人', ro=True, list=False), DT('released_at', '解冻时间', ro=True), S('release_note', '解冻说明', list=False)],
      actions={'release': '解冻'}),
    E('report_8d', '8D 报告', '质量管理', [
        CODE('编号', auto='8D{d}{n:02}'), S('title', '标题', req=True), R('ncr', 'NCR', 'ncr'), R('defect', '缺陷', 'defect_code'),
        T('d1', 'D1 团队'), T('d2', 'D2 问题描述'), T('d3', 'D3 临时措施'), T('d4', 'D4 根本原因'), T('d5', 'D5 永久措施'), T('d6', 'D6 验证'),
        T('d7', 'D7 预防再发'), T('d8', 'D8 总结'), EN('status', '状态', {'draft': '草稿', 'review': '评审', 'closed': '关闭'}, default='draft'),
        B('ai_generated', 'AI 起草', ro=True)], actions={'ai_draft': 'AI 起草'}),

    # ---------------- 设备 ----------------
    E('equipment', '设备台账', '设备管理', [
        CODE('设备编号'), NAME('设备名称'), EN('etype', '类型', EQUIP_T), R('line', '产线', 'line'), S('model', '型号'), S('vendor', '厂家'),
        D('install_date', '投用日期', list=False), N('rated_kw', '额定功率 kW', list=False), N('ideal_cycle_s', '理想节拍 s'),
        EN('status', '状态', {'running': '运行', 'idle': '待机', 'setup': '换型', 'down': '停机', 'offline': '离线', 'scrapped': '报废'}, ro=True),
        S('source', '数据来源', list=False, hint='数据源编码:设备号，如 VF:CNC1'), S('location', '位置', list=False)],
      children=[('tag_point', 'equipment'), ('maint_plan', 'equipment'), ('repair_order', 'equipment'), ('tool', 'equipment')]),
    E('datasource', '数据源', '系统', [CODE(), NAME(), EN('protocol', '协议', {'mqtt': 'MQTT (UNS)', 'opcua': 'OPC UA', 'modbus': 'Modbus TCP'}),
                                    S('endpoint', '地址', hint='mqtt://host:1883 / opc.tcp://host:4840/… / host:5020'), S('prefix', '主题/节点前缀'),
                                    B('enabled', '启用', default=True), S('status', '运行状态', ro=True), S('remark', '备注', list=False)],
      children=[('tag_point', 'datasource')], actions={'import_vf': '从虚拟工厂导入', 'restart': '重连'}),
    E('tag_point', '采集点', '系统', [R('equipment', '设备', 'equipment'), R('datasource', '数据源', 'datasource'), S('name', '点位', search=True),
                                   S('address', '地址', hint='MQTT 主题 / OPC UA NodeId / Modbus unit:table:addr'), S('dtype', '类型'), S('unit', '单位'),
                                   N('scale', '缩放', list=False),
                                   EN('role', '用途', {'state': '运行状态', 'alarm': '报警', 'power': '功率', 'energy': '电能', 'count': '产量', 'load': '主轴负载',
                                                     'temp': '温度', 'quality': '质量值', 'other': '其他'}),
                                   S('desc', '说明'), B('enabled', '启用', default=True)], menu=False),
    E('equip_state', '设备状态记录', '设备管理', [R('equipment', '设备', 'equipment'), S('state', '状态'), DT('start', '开始'), DT('end', '结束'), N('dur_s', '时长 s'),
                                             S('reason', '原因')], internal=True, menu=False),
    E('alarm', '报警记录', '设备管理', [R('equipment', '设备', 'equipment'), S('msg', '报警内容', search=True), DT('start', '开始'), DT('end', '结束'), N('dur_s', '时长 s'),
                                     S('ack_by', '确认人'), DT('ack_at', '确认时间', list=False), S('note', '处理说明')], actions={'ack': '确认'}),
    E('maint_plan', '点检保养计划', '设备管理', [CODE(), NAME(), R('equipment', '设备', 'equipment'), EN('mtype', '类型', {'spot': '日常点检', 'maint': '定期保养', 'lube': '润滑'}),
                                             I('cycle_days', '周期 天', default=1), T('items', '内容'), D('last_done', '上次完成'), D('next_due', '下次到期'),
                                             R('owner', '负责人', 'employee')], children=[('maint_record', 'plan')], actions={'execute': '执行'}),
    E('maint_record', '点检保养记录', '设备管理', [CODE('单号', auto='DJ{d}{n:03}'), R('plan', '计划', 'maint_plan'), R('equipment', '设备', 'equipment'),
                                               R('executor', '执行人', 'employee'), DT('time', '时间'), EN('result', '结果', {'ok': '正常', 'abnormal': '异常'}), S('notes', '说明')]),
    E('repair_order', '维修工单', '设备管理', [
        CODE('维修单号', auto='WX{d}{n:03}'), R('equipment', '设备', 'equipment', req=True), S('fault', '故障描述', req=True), S('reported_by', '报修人'),
        DT('reported_at', '报修时间'), EN('level', '紧急程度', {'urgent': '紧急', 'normal': '一般'}, default='normal'),
        EN('status', '状态', {'reported': '已报修', 'assigned': '已派工', 'repairing': '维修中', 'done': '已修复', 'verified': '已验收'}, default='reported', ro=True),
        R('assignee', '维修人', 'employee'), DT('start', '开始维修', list=False), DT('end', '修复时间', list=False), N('downtime_min', '停机 min'),
        T('cause', '故障原因'), T('solution', '处理方法'), S('parts_used', '更换备件', list=False)],
      actions={'assign': '派工', 'start': '开始维修', 'finish': '修复完成', 'verify': '验收'}),
    E('tooling', '模具/夹具', '设备管理', [
        CODE('模具编号'), NAME(), EN('ttype', '类型', {'pattern': '模板/模具', 'core_box': '芯盒', 'fixture': '夹具', 'gauge': '检具', 'other': '其他'}, default='pattern'),
        R('product', '适用产品', 'material'), R('process', '工序', 'process'), S('station_group', '适用工位组'), R('equipment', '当前所在设备', 'equipment'),
        I('shots', '当前模次', default=0), I('life_shots', '寿命模次'), I('maint_every', '保养周期 模次'), I('last_maint_shots', '上次保养模次', default=0, list=False),
        EN('status', '状态', {'available': '可用', 'in_use': '在用', 'maint': '保养/维修中', 'scrapped': '报废'}, default='available'),
        DT('available_from', '预计可用', hint='保养/维修中时填写'), S('location', '存放位置', list=False), S('remark', '备注', list=False)],
      actions={'maint_done': '保养完成'}),
    E('downtime_plan', '设备停机计划', '设备管理', [
        R('equipment', '设备', 'equipment', req=True), EN('kind', '类型', {'maint': '计划保养', 'repair': '维修', 'holiday': '放假/停产', 'trial': '试制/调试', 'other': '其他'}, default='maint'),
        DT('start', '开始', req=True), DT('end', '结束', req=True), S('reason', '说明'), S('created_by', '登记人', list=False)], order='-start'),

    # ---------------- 仓储 ----------------
    E('warehouse', '仓库', '仓储物流', [CODE(), NAME(), EN('wtype', '类型', {'raw': '原材料库', 'blank': '毛坯库', 'wip': '线边库', 'fg': '成品库', 'aux': '辅料库'})],
      children=[('location', 'warehouse'), ('stock', 'warehouse')]),
    E('location', '库位', '仓储物流', [CODE(), NAME(), R('warehouse', '仓库', 'warehouse'), I('capacity', '容量')], menu=False),
    E('stock', '库存', '仓储物流', [R('material', '物料', 'material'), R('warehouse', '仓库', 'warehouse'), R('location', '库位', 'location'), S('lot', '批次'),
                                  N('qty', '数量'), DT('updated_at', '更新时间')], internal=True),
    E('stock_txn', '出入库记录', '仓储物流', [
        CODE('单号', auto='CK{d}{n:04}'), EN('ttype', '类型', {'in': '入库', 'out': '出库', 'transfer': '移库', 'adjust': '盘点调整'}),
        R('material', '物料', 'material', req=True), N('qty', '数量', req=True), R('warehouse', '仓库', 'warehouse', req=True), R('location', '库位', 'location', list=False),
        R('to_warehouse', '调入仓库', 'warehouse', list=False), S('lot', '批次'), S('ref_doc', '关联单据'), S('employee', '经办'), DT('time', '时间'), S('reason', '原因')]),
    E('agv_task', 'AGV 任务', '仓储物流', [S('agv', 'AGV'), S('task', '任务'), S('src', '起点'), S('dst', '终点'), I('load', '件数'), DT('start', '开始'), DT('end', '结束'),
                                       S('state', '状态')], internal=True),

    # ---------------- 能源 ----------------
    E('energy_hour', '小时电耗', '能源管理', [R('equipment', '设备', 'equipment'), S('area', '区域'), DT('hour', '小时'), N('kwh', '电量 kWh')], internal=True, menu=False),

    # ---------------- 铸造 ----------------
    E('heat', '炉次记录', '铸造', [
        CODE('炉次号'), R('furnace', '电炉', 'equipment'), DT('start', '开始'), DT('end', '结束'), N('kg', '出铁量 kg'), N('kwh', '电耗 kWh'), N('kwh_per_t', '吨耗 kWh/t'),
        N('C', 'C %'), N('Si', 'Si %'), N('Mn', 'Mn %', list=False), N('S', 'S %', list=False), N('P', 'P %', list=False), N('CE', '碳当量'), N('tap_temp', '出铁温度'),
        N('lining', '炉衬余厚 mm', list=False), I('castings', '铸件数', ro=True, default=0), I('scrap', '报废数', ro=True, default=0),
        EN('status', '状态', {'melting': '熔炼中', 'holding': '保温出铁', 'done': '结束'})], children=[('treatment_rec', 'heat_code')], internal=True),
    E('treatment_rec', '球化记录', '铸造', [S('ladle', '浇包'), S('heat_code', '炉次'), N('temp', '温度 °C'), N('mg', '残镁 %'), N('kg', '铁水 kg'), DT('time', '时间')],
      internal=True),
    E('charge_material', '炉料', '铸造', [CODE(), NAME(), N('price', '价格 元/t', req=True), N('C', 'C %'), N('Si', 'Si %'), N('Mn', 'Mn %'), N('S', 'S %'), N('P', 'P %'),
                                       N('min_ratio', '最小配比 %'), N('max_ratio', '最大配比 %'), N('stock_t', '库存 t'), N('yield_pct', '收得率 %', default=95)]),
    E('charge_plan', '配料方案', '铸造', [CODE('方案号', auto='PL{d}{n:02}'), N('furnace_kg', '炉料重量 kg'), N('target_C', '目标 C'), N('target_Si', '目标 Si'),
                                       N('cost', '吨成本 元/t'), J('detail', '配比'), DT('time', '时间'), S('remark', '说明')], internal=True),

    # ---------------- 机加 ----------------
    E('nc_program', 'NC 程序', '机加', [CODE('程序号'), NAME(), R('product', '产品', 'material'), S('station_group', '适用机床/组'), S('version', '版本', default='V1'),
                                     EN('status', '状态', {'draft': '编制', 'approved': '已审核', 'released': '已下发', 'obsolete': '作废'}, default='draft', ro=True),
                                     T('content', '程序内容'), S('approved_by', '审核人', ro=True), DT('released_at', '下发时间', ro=True), S('remark', '变更说明')],
      actions={'approve': '审核通过', 'release': '下发到机床', 'obsolete': '作废'}),
    E('tool', '刀具台账', '机加', [S('code', '刀位', req=True, search=True), NAME('刀具'), R('equipment', '机床', 'equipment'), S('ttype', '类型'), I('life_limit', '寿命 件'), I('used', '已用 件', ro=True),
                                I('changes', '换刀次数', ro=True, default=0), N('wear_pct', 'AI 估计磨损 %', ro=True), DT('last_change', '上次换刀', ro=True),
                                EN('status', '状态', {'ok': '正常', 'warn': '预警', 'change': '待换刀'}, ro=True, default='ok')], actions={'change': '换刀'}),
    E('tool_change', '换刀记录', '机加', [R('equipment', '机床', 'equipment'), S('tool', '刀位'), S('tool_name', '刀具'), I('used', '使用件数'),
                                       EN('reason', '原因', {'life': '到寿命', 'broken': '断刀', 'manual': '人工', 'ai': 'AI 预警'}), DT('time', '时间')], internal=True),

    # ---------------- AI 与知识 ----------------
    E('kb_doc', '知识库', 'AI 助手', [S('title', '标题', req=True, search=True), S('tags', '标签'), T('content', '内容'), DT('updated', '更新时间', ro=True),
                                    EN('kind', '类型', {'sop': '作业指导书', 'drawing': '加工图纸', 'standard': '标准规范', 'other': '其他'}, default='sop'),
                                    R('product', '产品', 'material'), R('process', '工序', 'process'), S('version', '版本'),
                                    S('file_name', '文件', ro=True), S('file_type', '文件类型', ro=True, list=False), I('file_size', '大小', ro=True, list=False)]),
    E('daily_report', '日报', 'AI 助手', [D('day', '日期'), T('content', '内容'), J('kpi', '指标'), EN('by', '生成', {'ai': '大模型', 'rule': '规则'}), DT('generated_at', '生成时间')],
      internal=True, menu=False),
    E('ai_log', '问答记录', 'AI 助手', [S('user', '用户'), T('question', '问题'), T('answer', '回答'), T('sqls', '执行的查询'), DT('time', '时间')], internal=True, menu=False),

    # ---------------- 安灯 / 申请 / 建议 / 通知（智能体动作也写这些表） ----------------
    E('andon', '安灯', '生产管理', [
        CODE('安灯号', auto='AD{d}{n:03}'), EN('atype', '类型', {'equipment': '设备', 'quality': '质量', 'material': '物料', 'safety': '安全', 'other': '其他'}, default='equipment'),
        R('equipment', '设备', 'equipment'), S('station', '工位'), S('description', '问题描述', req=True), S('raised_by', '发起人'), DT('raised_at', '发起时间'),
        EN('status', '状态', {'open': '待响应', 'responding': '处理中', 'closed': '已关闭'}, default='open', ro=True), S('responder', '响应人'),
        DT('response_at', '响应时间', list=False), DT('closed_at', '关闭时间', list=False), S('close_note', '处理结果', list=False),
        EN('source', '来源', {'manual': '人工', 'auto': '设备自动', 'agent': '智能体'}, default='manual')],
      actions={'respond': '响应', 'close': '关闭'}),
    E('material_request', '物料申请', '生产管理', [
        CODE('申请单号', auto='WL{d}{n:03}'), R('material', '物料', 'material', req=True), N('qty', '数量', req=True), R('warehouse', '发料仓库', 'warehouse'),
        R('work_order', '工单', 'work_order'), S('reason', '原因'), S('requested_by', '申请人'), DT('requested_at', '申请时间'),
        EN('status', '状态', {'submitted': '已提交', 'issued': '已发料', 'rejected': '已退回'}, default='submitted', ro=True),
        EN('source', '来源', {'manual': '人工', 'agent': '智能体'}, default='manual')], actions={'issue': '发料', 'reject': '退回'}),
    E('schedule_proposal', '排程调整建议', '生产管理', [
        CODE('建议号', auto='PC{d}{n:03}'), S('title', '标题', req=True), R('work_order', '工单', 'work_order'), T('proposal', '建议内容'), J('changes', '调整项'),
        J('impact', '影响评估'),
        EN('status', '状态', {'pending': '待处理', 'accepted': '已采纳', 'rejected': '未采纳'}, default='pending', ro=True), S('created_by', '提出人'),
        EN('source', '来源', {'manual': '人工', 'agent': '智能体'}, default='manual')], actions={'accept': '采纳', 'reject': '不采纳'}),
    E('notice', '站内通知', '系统', [S('title', '标题', search=True), T('content', '内容'), S('to_role', '接收角色'), S('to_user', '接收人'),
                                  EN('channel', '渠道', {'inbox': '站内信', 'board': '看板'}, default='inbox'), EN('level', '级别', {'info': '一般', 'warn': '重要', 'urgent': '紧急'}, default='info'),
                                  S('link', '链接', list=False), S('source', '来源'), B('read', '已读', default=False), DT('time', '时间')], internal=True, menu=False),
    E('ai_report', 'AI 报告', 'AI 助手', [S('title', '标题', search=True), S('kind', '类型'), T('content', '内容'), S('agent', '智能体'), DT('time', '时间')], internal=True),

    # ---------------- 系统 ----------------
    E('sys_user', '用户', '系统', [S('username', '账号', req=True, unique=True, search=True), S('name', '姓名'), S('roles', '角色', hint='逗号分隔：' + ','.join(ROLES)),
                                 R('employee', '员工', 'employee'), B('active', '启用', default=True), S('password_hash', '密码', list=False, ro=True),
                                 J('scope', '数据范围', ro=True, hint='空 = 按角色；在"系统 → 角色与权限"里设置')],
      actions={'reset_pw': '重置密码'}),
    E('setting', '系统参数', '系统', [S('key', '参数', req=True, unique=True), S('value', '值'), S('remark', '说明')], menu=False),
]

# 5.0 现场执行与质量合规（M5）：实体在 schema_exec.py，这里并入（并给已有实体补字段），之后统一建表
from .schema_exec import extend as _exec_extend  # noqa: E402
_exec_extend(ENTITIES)
# 5.0 工厂模型与接入（M2）：设备模板实体 + 给设备 / 数据源 / 采集点 / 工单补字段（schema_factory.py）
from .schema_factory import extend as _factory_extend  # noqa: E402
_factory_extend(ENTITIES)
# 5.0 实施工具与可配置（M3）：计量单位、单位换算、客户、供应商、实施任务（schema_impl.py）
from .schema_impl import extend as _impl_extend  # noqa: E402
_impl_extend(ENTITIES)
# 5.0 内置 ERP（M4）：销售 / 采购 / MRP / 成本 / 应收应付 / 凭证（schema_erp.py）；要在 M3 之后（扩展它的客户 / 供应商）
from .schema_erp import extend as _erp_extend  # noqa: E402
_erp_extend(ENTITIES)
# 质量记录与移模：SCAR、分层审核、客户特殊要求、4M 变更、移模记录；模具补模穴数 / 客户资产（schema_quality.py）
from .schema_quality import extend as _quality_extend  # noqa: E402
_quality_extend(ENTITIES)
# 单据转换（选单 / 下推 / 反写 / 单据关系 / 自动生单）：单据关系、生单异常、转换规则参数（schema_docflow.py）
from .schema_docflow import extend as _docflow_extend  # noqa: E402
_docflow_extend(ENTITIES)
# 业务配置中心 · 流程与规则：公式、校验规则、字段默认值矩阵、SLA、预警规则、代理与委托（schema_rules.py）
from .schema_rules import extend as _rules_extend  # noqa: E402
_rules_extend(ENTITIES)
# 系统管理中心：消息通道、特性开关、公告、登录日志 / 会话 / 终端、角色互斥、权限交接、脱敏、同意、留存、健康检查、应用中心、翻译、日程（schema_sysadmin.py）
from .schema_sysadmin import extend as _sysadmin_extend  # noqa: E402
_sysadmin_extend(ENTITIES)
# 业务配置中心：编码规则、打印模板、字典、列表视图、统一身份认证（schema_cfgcenter.py）
from .schema_cfgcenter import extend as _cfgcenter_extend  # noqa: E402
_cfgcenter_extend(ENTITIES)
# 开放服务中心 + 集成服务中心：开放应用、API / 事件目录、订阅、调用日志；连接器、操作、证书、映射、作业、消息追踪、编排（schema_openplat.py）
from .schema_openplat import extend as _openplat_extend  # noqa: E402
_openplat_extend(ENTITIES)
# 生产执行（mes）：排班、交接、派工暂停、流转、批次、计划、用料、入库退料、防错、安灯路由、料箱、终端、环境监测…（schema_mes_ext.py）
from .schema_mes_ext import extend as _mes_ext_extend  # noqa: E402
_mes_ext_extend(ENTITIES)
# 质量体系（qms）：检验标准 / 抽样 AQL / 严重度与处置 / 时限与让步会签 / 审核 / 培训 / 指标与成本 …（schema_qms_ext.py，smartmom/qms_ext）
from .schema_qms_ext import extend as _qms_extend  # noqa: E402
_qms_extend(ENTITIES)
# 主数据中心（mdm）：档案生命周期、应用设置、班制 / 节假日 / 工厂日历 / 日历例外、组织 / 岗位、工作中心、库区、制造 BOM、替代方案、标准工时、
# 检具 / 刀具类型分类、停机原因、文档类型、客商分类、参考数据、分发 / 交叉引用 / 对账 / 结构同步、查重 / 合并 / 治理任务 / 例外 / 完整性（schema_mdm.py，smartmom/mdm）
from .schema_mdm import extend as _mdm_extend  # noqa: E402
_mdm_extend(ENTITIES)
# 设备运维与健康（eam）：EAM 基础设置、点检 / 巡检 / 保养、故障与领用、工装模具、安全作业、资产、物联网 FastBee、评估规则、PHM（schema_eam_ext.py）
from .schema_eam_ext import extend as _eam_ext_extend  # noqa: E402
_eam_ext_extend(ENTITIES)

# 委外管理（out）：用料清单、发料补料退料、供应商库存、委外入库与倒冲、损耗台账、超耗扣款、价目、资格、结算、进度催货、齐套、处置退货返工、变更（schema_out.py）
from .schema_out import extend as _out_extend  # noqa: E402
_out_extend(ENTITIES)
# 计划管理（plan）：主生产计划、模拟、下达冻结、产能负荷、可承诺、供需明细与平衡、例外、预测消耗、计划订单（schema_plan.py）
from .schema_plan import extend as _plan_extend  # noqa: E402
_plan_extend(ENTITIES)
# 仓储物流（wms）：入库 / 出库 / 调拨调整 / 盘点 / 收货上架拣货发货补货 / 设备作业 / 序列号 / 查询报表；补库存 / 仓库 / 库区 / 库位 / 载具 / 一件一码等的仓储字段（schema_wm.py，smartmom/wm）
from .schema_wm import extend as _wm_extend  # noqa: E402
_wm_extend(ENTITIES)
# 客户与销售（sd）：经营档案、信用、黑名单、价格策略、询价与价格 BOM、合同、预留、签收、补发、变更、催收（schema_sd.py）
from .schema_sd import extend as _sd_extend  # noqa: E402
_sd_extend(ENTITIES)
# 研发与工艺（plm）：设计 BOM、物料版本、特殊特性、工序资源、模具开发、产品配置、物质合规、认证、研发项目与需求（schema_plm.py）
from .schema_plm import extend as _plm_extend  # noqa: E402
_plm_extend(ENTITIES)
# 采购与供应商（pu）：供应商库 / 准入 / 证照 / 寻源比价 / 价目表 / 合同 / 变更 / 到货通知 / 容差 / 付款申请 / 评估与记分卡 / 调级 / 冻结 / 黑名单（schema_pu.py）
from .schema_pu import extend as _pu_extend  # noqa: E402
_pu_extend(ENTITIES)
# 制造运营基础平台补齐（bp）：产前准备 / 标签与 LPN / 异常维护 / 工艺段策略 / 工艺与工单扩展 / 品质维护 / SPC 基础 / 物料与供需扩展（schema_bp.py，smartmom/bp）
from .schema_bp import extend as _bp_extend  # noqa: E402
_bp_extend(ENTITIES)
# 过程管理引擎（扫码工位的过程 / 步骤 / 行为 / 工位绑定 / 执行记录）与看板定义（schema_process.py，impl/procengine.py）
from .schema_process import extend as _process_extend  # noqa: E402
_process_extend(ENTITIES)
# 物联网平台（自有）：产品与物模型 / 设备 / 分组 / 事件 / 指令 / 授权 / 固件 / 升级任务 / 视频通道；评估规则补场景联动字段（schema_iot.py，smartmom/iot）
from .schema_iot import extend as _iot_extend  # noqa: E402
_iot_extend(ENTITIES)
BY_NAME = {e.name: e for e in ENTITIES}

# 报修人 / 申请人 / 记录人：选人，新建时预填当前用户的姓名（FILLS）
REPORTERS = ['fault_report.reporter', 'repair_order.reported_by', 'spare_request.requester', 'purchase_req.requester', 'material_request.requested_by',
             'first_article.requested_by', 'andon.raised_by', 'wo_change.applicant', 'work_permit.applicant', 'ep_bypass.applicant', 'wm_scrap.applicant',
             'wms_request.by', 'bp_urgent.by', 'schedule_proposal.created_by', 'downtime_plan.created_by', 'contingency_drill.by', 'lesson_learned.recorder',
             'mgmt_review.recorder', 'ctrl_doc_rev.author', 'param_pack.author', 'mold_move.by', 'process_transfer.by', 'spare_txn.by', 'tooling_txn.handler']
# 有基础数据的文本字段：表单里从下拉里选，不手填（计量单位取「计量单位」，币别取 ISO 币种代码，角色取角色，岗位取岗位档案的名称，技能取工序的名称）；存的值不变（单位编码 / 币种代码 / 角色编码，
# 多选用英文逗号连起来），读这些字段的代码不用改。下拉的数据来自 /api/pick/<类型>（crud.py），列表和详情里角色显示成角色名（attach_labels）。
# 质检、工艺参数、采集点这类测量单位（℃、MPa、%）不在这里：计量单位表里没有，仍然手填。
PICKS = {
    ('uom', False): ['material.unit', 'material.buy_unit', 'material.stock_unit', 'material.weight_unit', 'material.volume_unit', 'material.sales_unit',
                     'bom.unit', 'uom_conv.from_unit', 'uom_conv.to_unit', 'production_plan.unit', 'wo_bom.unit', 'mbom.base_unit', 'mbom_line.unit',
                     'spare_part.unit', 'equip_bom_line.unit', 'os_price.unit', 'wm_barcode.unit', 'sd_mat_sales.sales_unit', 'plm_ebom_line.unit',
                     'bp_spec_line.unit', 'location.cap_unit'],
    ('currency', False): [f'{e.name}.{f.name}' for e in ENTITIES if not e.internal for f in e.fields      # 所有能填的币别字段
                          if f.t == 'str' and not f.ro and (f.name == 'currency' or f.name.endswith('_currency'))],
    ('role', True): ['sys_user.roles', 'announcement.roles', 'login_terminal.roles', 'mask_rule.exempt_roles', 'open_app.roles', 'sso_provider.default_roles',
                     'andon_route_step.roles', 'bp_exc_notify.roles', 'bp_notice_doc.roles'],
    ('role', False): ['role_conflict.role_a', 'role_conflict.role_b', 'validation_rule.notify_role', 'alert_rule.notify_role', 'alert_rule.escalate_role',
                      'eval_rule.notify_role', 'int_job.notify_role', 'int_cert.owner_role', 'sd_complaint_policy.notify_role', 'sd_complaint_policy.escalate_role',
                      'pu_report_sub.to_role', 'thing_grant.role', 'job_post.role', 'alert_person.role', 'contact_member.role', 'mdm_setting.role', 'pl_exc_rule.role',
                      'pl_exception.role', 'pu_eval_tpl.role', 'pu_kpi.role', 'pu_tolerance.role'],
    ('post', False): ['employee.post', 'insp_freq.post', 'training_plan.post', 'training_record.post', 'training_request.post'],
    ('process', True): ['employee.skills', 'box_type.process', 'gauge_type.process', 'tool_type.process'],
    # 人名：员工档案和账号的姓名（存的是姓名，和以前手填的、系统按当前用户写的一样）
    ('person', False): REPORTERS + [                   # 负责人 / 责任人 / 保管人 / 处理人 / 经办
        'audit_finding.owner', 'containment.owner', 'contingency_plan.owner', 'csr_doc.owner', 'ctrl_doc.owner', 'ecn.owner', 'ecn_task.owner',
        'gauge.owner', 'hazard.owner', 'impl_task.owner', 'lesson_deploy.owner', 'mgmt_review_action.owner', 'pfmea.owner', 'pfmea_row.owner', 'phm_case.owner',
        'pl_exception.owner', 'plm_mold_issue.owner', 'plm_proj_task.owner', 'poka_yoke.owner', 'quality_metric.owner', 'quality_objective.owner',
        'report_8d.owner', 'risk_item.owner', 'safety_incident.owner', 'mdm_task.assignee', 'stock_txn.employee',
        'mes_sample.keeper', 'team.leader', 'workshop.manager', 'sd_region.manager', 'sd_team.leader', 'sd_org.manager', 'mdm_exception.handler',
        'wm_misc_in.handover', 'wm_misc_out.handover', 'wm_transfer.handover'],
    ('person', True): ['control_plan.team', 'pfmea.team', 'qms_audit.team'],          # 小组成员 / 审核组员
    ('machine', True): ['wo_op.machines'],                # 排产设备：工位上绑的设备编码
    ('empcode', False): ['wm_status_conv.inspector'],      # 存工号（检验判定写进来的就是工号），列表里显示姓名
    # 部门 / 客户 / 供应商：下拉给组织、客户、供应商主数据的名称（编码在旁边），没建档的也能直接输入；存的是名称，和以前手填的一样
    ('dept', False): ['asset_accept.dept', 'downtime_reason.dept', 'ecn.dept', 'equipment.dept', 'fixed_asset.dept', 'lab_test.dept', 'npi_stage.dept',
                      'recall_event.dept', 'record_class.dept', 'training_request.dept', 'csr.owner', 'skip_rule.owner'],
    ('customer', False): ['complaint.customer', 'concession_req.customer', 'containment.customer', 'csr.customer', 'label_rule.customer',
                          'label_template.customer', 'pack_rule.customer', 'plm_special_char.customer', 'ship_load.customer', 'wm_pick.customer',
                          'wm_ship_task.customer', 'work_order.customer'],
    ('supplier', False): ['mat_lot.supplier', 'os_chase.supplier', 'os_deduct.supplier', 'os_rework.supplier', 'os_settle.supplier', 'outsource_order.supplier',
                          'route_step.supplier', 'scar.supplier', 'spare_part.supplier', 'spare_txn.supplier'],
    ('channel', False): ['alert_rule.channel', 'msg_template.channel', 'pu_report_sub.channel'],     # 站内消息 + 消息通道的编码
    # 期间：下拉给最近的月份（结算、扣款、质量成本只按月）或月份 / 季度 / 半年 / 年（2026-10、2026Q3、2026H1、2026），也能直接输入
    ('period:month', False): ['copq_entry.period', 'os_deduct.period', 'os_settle.period'],
    ('period', False): ['customer_score.period', 'pu_eval.period', 'pu_grade_change.period', 'satisfaction_survey.period', 'supplier_perf.period'],
    ('insp_type', True): ['insp_group.scope'],              # 检验类型编码（IQC、IPQC…），检验分派按它认
    ('enum:material.abc', True): ['wm_count_plan.abc', 'wm_count.abc'],     # 选项就是物料的 ABC 分类
    # 物料类型：存物料「类型」的键（raw、semi…），盘点按它和物料档案比；赋码存的也是键
    ('enum:material.mtype', True): ['wm_cycle_plan.mtype', 'wm_count_plan_line.mtype', 'wm_count.mtypes', 'wm_count_plan.mtypes'],
    ('enum:material.mtype', False): ['wm_barcode.mtype'],
    ('enum:customer.pay_type', False): ['settle_method.pay_type'],     # 结算方式档案对应到客商的结算方式（net / cash / prepay / cod），按它带到客商上
    # 批次：先选物料，下拉列这个物料有库存的批次（选了仓库 / 库位就只列那里的；没有库存记录时列物料批次档案），也能直接输入（见 LOT_BY）
    ('lot', False): ['material_issue.lot', 'ncr.lot', 'lot_hold.lot', 'package_item.lot', 'delivery_line.lot', 'return_line.lot', 'supplier_return_line.lot',
                     'wms_request.lot', 'feed_check.lot', 'retained_sample.lot', 'lab_test.lot', 'os_issue_line.lot', 'os_dispose.lot', 'os_rework.lot',
                     'wm_misc_out_line.lot', 'wm_scrap_line.lot', 'wm_transfer_line.lot', 'wm_transfer_req_line.lot', 'wm_move_line.lot', 'wm_adjust_line.lot',
                     'wm_status_conv_line.lot', 'wm_assembly_line.lot', 'wm_freeze.lot', 'wm_freeze_line.lot', 'wm_count_line.lot', 'wm_recount_line.lot',
                     'wm_count_adj_line.lot', 'wm_putaway.lot', 'wm_pick.lot', 'wm_replen.lot', 'sd_reserve.lot', 'bp_lpn.lot', 'bp_stock_qc.lot',
                     # 收货、入库、期初这类登记新批次的：下拉给这个物料已有的批次，新批次照样直接输入
                     'mat_lot.lot', 'mes_sample.lot', 'stock_txn.lot', 'wm_init_line.lot', 'wm_misc_in_line.lot', 'os_receipt_line.lot', 'wm_rcv_task.lot',
                     'wm_prod_in_line.lot', 'box.lot', 'pu_asn_line.lot', 'receipt_line.lot'],
    ('entity', False): ['sla_rule.entity', 'record_class.entity', 'qms_entry_point.entity', 'validation_rule.entity', 'default_matrix.entity', 'list_view.entity',
                        'mdm_xref.entity', 'mdm_exception.entity', 'mdm_merge.entity', 'mdm_task.entity', 'open_event_type.entity', 'int_job.entity'],   # 实体名（下拉列各业务对象）
    ('entity:all', False): ['retention_policy.entity', 'mask_rule.entity', 'print_template.entity'],     # 连系统写的日志、凭证这类内部对象也列
    ('flow', False): ['change_type_4m.flow'],               # 审批流程编码（保存时按编码校验），显示流程名称
    ('flowname', False): ['sla_rule.flow'],                 # 审批流程名称（SLA 按“名称包含这段文字”匹配，也能直接输入一段）
    ('status', True): ['sla_rule.status_values'],           # 所选实体状态字段的取值
    ('field', False): ['default_matrix.field', 'default_matrix.row_field', 'default_matrix.col_field', 'sla_rule.status_field', 'sla_rule.time_field'],     # 所选实体的字段
    ('act', False): ['validation_rule.action'],             # 所选实体的动作
    ('dataset', False): ['alert_rule.dataset'],             # 报表数据集
    ('dsfield', False): ['alert_rule.group_by'],            # 所选数据集的字段
    ('dsnum', False): ['alert_rule.measure'],               # 所选数据集的数值字段
}
for (_kind, _many), _names in PICKS.items():
    for _n in _names:
        _en, _fn = _n.split('.')
        _f = next((f for f in BY_NAME[_en].fields if f.name == _fn), None) if _en in BY_NAME else None
        if _f is not None and _f.t == 'str':
            _f.pick, _f.many = _kind, _many
# 开放词表的文本字段：下拉里给常用值，也能直接输入新值，存的仍是文字（pick = values）。常用值 = 内置的几项（按界面语言翻译）+「字典」里给这个字段加的
# + 这个字段已经填过的值 + 相关字段填过的值（VALUE_SRC）。数据来自 /api/pick/values?f=实体.字段（crud.py）。以前填的、导入的、接口写的文字照样保存和显示。
VALUES = {
    'severity_rule.method': ['8D', '5Why', 'A3', 'PDCA', 'QRQC'],
    'severity_rule.rule': ['安全特性不合格', '法规特性不合格', '影响装配', '影响功能', '外观缺陷'],
    'device_template.category': ['机加', '铸造', '压铸', '装配', '物流', '检测', '公用', '物联网'],
    'device_template.station_group': [],
    'route_step.station_group': [], 'wo_op.station_group': [],
    'wm_misc_in.lot_rule': [],          # 批号规则：列出编码规则的名称
    'workstation.group': [],
    'job_post.grade': [],
    'wm_rd_type.category': ['采购', '生产', '销售', '委外', '调拨', '盘点', '期初', '库内', '其他'],
    'bp_lb_element.source': ['work_order.code', 'work_order.customer', 'material.code', 'material.name', 'material.spec', 'line.code', 'workshop.code', 'plant.code',
                             'customer.code', 'customer.name'],
    'check_item.cycle': ['每班', '每天', '每周', '每月', '每季度', '每半年', '每年'],
    'check_item.std': ['正常', '是', '无异常', '合格'],
    'insp_freq.freq': ['首件', '首末件', '每批', '每班', '每 2 小时 5 件', '全检'],
    'insp_type.judge_rule': ['Ac/Re 判定', '全项合格', '关键项合格'],
    'sd_pay_plan.stage': ['预付款', '发货后', '验收后', '开票后', '质保金'],
    'copq_entry.item': ['报废', '返工/返修', '来料不良', '客诉处理', '检验人工', '校准', '保修索赔'],
    'equip_bom_line.part_type': ['主轴', '传动', '液压', '气动', '电气', '机械', '润滑', '冷却', '过滤', '热工', '耐材'],
    'defect_effect.scope': ['本工序', '下工序', '本厂', '客户装配线', '终端用户', '法规符合性'],
    'ppe_requirement.ppe': ['安全帽', '护目镜', '防护面罩', '耳塞', '防尘口罩', '防护手套', '绝缘手套', '安全鞋', '绝缘鞋', '防护服', '安全带'],
    # 原因
    'asset_scrap.reason': ['损坏无法修复', '维修不经济', '技术淘汰', '达到使用年限', '丢失', '安全隐患'],
    'bp_red_card.reason': ['外观不良', '尺寸超差', '功能失效', '混料', '标识错误'],
    'bp_urgent.reason': ['客户急单', '插单', '补单', '断料风险'],
    'delegation.reason': ['出差', '休假', '病假', '外出培训', '岗位调整'],
    'handover.reason': ['离职', '调岗', '休假'],
    'lot_hold.reason': ['待检', '质量异常', '客户投诉', '超期', '复检'],
    'material_request.reason': ['按派工备料', '补料', '报废补料', '试制', '返工用料'],
    'sales_return.reason': ['质量问题', '发错货', '数量差异', '运输损坏', '客户取消订单', '超期'],
    'supplier_return.reason': ['来料检验不合格', '数量差异', '规格不符', '包装破损', '超期', '订单取消'],
    'training_request.reason': ['新员工入职', '转岗', '新工艺', '新产品', '质量问题', '资质到期', 'FMEA 更新'],
    'wm_adjust.reason': ['盘盈', '盘亏', '损耗', '系统差异', '错收错发'],
    'wm_attr_change.reason': ['批号录错', '有效期更正', '库存状态更正', '供应商批号更正'],
    'wm_count_adj.reason': ['漏盘', '错盘', '单据未过账', '损耗', '计量误差'],
    'wm_freeze.reason': ['质量问题待检', '临期冻结', '客户投诉', '盘点冻结', '法规要求'],
    'wm_misc_in.reason': ['盘盈入库', '样品退回', '赠品', '借出归还', '废料回收'],
    'wm_move.reason': ['库位整理', '补货', '质量隔离', '储位优化'],
    'wm_status_conv.reason': ['检验合格', '检验不合格', '复检', '让步接收'],
    'wm_transfer_req.reason': ['生产需要', '补货', '库存平衡', '客户发货'],
    'wm_zone_ctrl.reason': ['设备检修', '盘点', '安全管控', '库区整理'],
    # 位置 / 区域（车间、产线的名称和库位编码也列出来，见 VALUE_SRC）
    **{n: [] for n in ('asset_accept.location', 'fixed_asset.location', 'box.location', 'cal_event.location', 'equipment.location', 'gauge.location', 'hazard.location',
                       'marker.location', 'mes_sample.location', 'retained_sample.location', 'mold_move.location', 'tooling.location', 'printer.location',
                       'record_class.location', 'safety_incident.location', 'spare_part.location', 'thing_device.location', 'thing_video.location',
                       'env_point.area', 'patrol_point.area', 'work_permit.area')},
    # 测量单位（质检、工艺参数、采集点；计量单位表的编码也列出来）
    **{n: ['mm', 'μm', 'cm', 'm', '°', '℃', '%', 'MPa', 'kPa', 'bar', 'N', 'N·m', 'kN', 'kg', 'g', 's', 'min', 'h', 'rpm', 'Hz', 'V', 'A', 'kW', 'kWh',
           'mm/s', 'm³/h', 'L/min', 'dB', 'HRC', 'HB', 'HV', 'Ra', 'ppm']
       for n in ('bp_param_def.unit', 'bp_spc_spec.unit', 'check_item.unit', 'cp_item.unit', 'insp_item.unit', 'iot_thing.unit', 'monitor_point.unit',
                 'param_item.unit', 'pfmea_row.unit', 'phm_feature.unit', 'plm_design_char.unit', 'plm_feature.unit', 'tag_point.unit')},
    'pu_kpi.unit': ['%', 'ppm', '天', '次', '件', '元'],
    'quality_metric.unit': ['%', 'ppm', '天', '次', '件', '元'],
    # 货主（客户 / 供应商）
    'tooling.owner': [], 'wm_brand.owner': [], 'wm_misc_in.owner': [],
    # 标准
    'qms_audit.standard': ['IATF 16949', 'ISO 9001', 'ISO 14001', 'ISO 45001', 'VDA 6.3', 'VDA 6.5'],
    'training_plan.standard': ['IATF 16949', 'ISO 9001', 'ISO 14001', 'ISO 45001', 'VDA 6.3', 'VDA 6.5'],
    'sampling_plan.standard': ['GB/T 2828.1', 'ISO 2859-1', 'ANSI/ASQ Z1.4'],
    'lab_capability.standard': [], 'std_mapping.standard': [],
    # 承运商（承运商档案的名称也列出来）
    **{n: [] for n in ('delivery_order.carrier', 'pu_asn.carrier', 'sd_delivery_method.carrier', 'wm_ship_task.carrier', 'wm_transfer.carrier', 'wm_wave.carrier')},
    # 组 / 方法 / 职务 / 来源 / 类别 / 场景 / 部件 / 频率 / 地区 / 其他
    'sd_rate.group': [], 'wm_recount.group': [], 'wm_robot.group': [],
    'check_item.method': ['目视', '手感', '听音', '测量', '仪器检测'],
    'cp_item.method': ['目视', '卡尺', '千分尺', '三坐标', '检具', '量规', '粗糙度仪', '硬度计'],
    'insp_item.method': ['目视', '卡尺', '千分尺', '三坐标', '检具', '量规', '粗糙度仪', '硬度计'],
    'open_api.method': ['GET', 'POST', 'PUT', 'PATCH', 'DELETE'],
    'rework.method': ['补焊', '打磨', '重新加工', '更换零件', '重新装配', '清洗'],
    'pu_contact.post': ['总经理', '销售经理', '质量经理', '技术负责人', '财务', '业务员'],
    'pu_site.post': ['总经理', '销售经理', '质量经理', '技术负责人', '财务', '业务员'],
    'open_event_type.source': ['ERP', 'MES', 'WMS', 'QMS', 'PLM', '通用'],
    'asset_accept.category': ['房屋及建筑物', '机器设备', '运输设备', '电子设备', '办公设备', '工器具', '软件'],
    'fixed_asset.category': ['房屋及建筑物', '机器设备', '运输设备', '电子设备', '办公设备', '工器具', '软件'],
    'consent_record.channel': ['线上勾选', '纸质签署', '电子签名'],
    'contingency_plan.scenario': ['停电', '设备故障', '关键物料断供', '关键人员缺失', '火灾', '自然灾害', '信息系统故障'],
    'phm_instance.part': ['主轴', '传动', '液压', '气动', '电气', '机械', '润滑', '冷却', '过滤', '热工', '耐材'],
    'phm_prediction.part': ['主轴', '传动', '液压', '气动', '电气', '机械', '润滑', '冷却', '过滤', '热工', '耐材'],
    'insp_type.freq': ['首件', '首末件', '每批', '每班', '每 2 小时 5 件', '全检'],
    'plm_regulation.region': ['中国', '欧盟', '美国', '日本', '韩国', '全球'],
    'lab_capability.equipment': [], 'kb_doc.language': ['zh-CN', 'en', 'vi'], 'impl_task.project': [], 'handover_item.workstation': [],
    'qms_audit.scope': [], 'gauge_cal.provider': [],
    # 人员 / 单位 / 机构（员工、班组、组织、工厂的名称也列出来，见 VALUE_SRC）
    'contingency_drill.participants': [], 'iot_alert.org': [], 'special_insp.org': ['特种设备检验研究院'],
    **{n: [] for n in ('wm_misc_in.from_unit', 'wm_misc_in.to_unit', 'wm_misc_out.from_unit', 'wm_misc_out.to_unit', 'wm_transfer.from_unit', 'wm_transfer.to_unit')},
    'work_center.cap_unit': ['件/h', '套/h', '模/h', 'kg/h', 't/h', 'm/h'],
    # 质量
    'contingency_plan.trigger': ['停电超过 30 分钟', '关键设备故障停机超过 4 小时', '关键物料到货延误', '关键岗位人员缺勤', '火灾报警', '极端天气预警', '信息系统中断超过 1 小时'],
    'insp_method.scenario': ['来料检验', '首件检验', '过程检验', '成品检验', '出货检验', '型式试验'],
    'lab_qual.scope': ['化学成分分析', '力学性能试验', '金相检验', '无损检测', '尺寸测量', '环境试验', '校准'],
    'lab_capability.item': [],
    'sample_type.basis': ['IATF 16949', 'ISO 9001', '客户要求', '法规要求', '公司规定'],
    'mgmt_review_action.item': ['改进机会', '质量管理体系变更', '资源需求', '质量目标调整', '客户满意度改进', '过程绩效改进'],
    'change_type_4m.scenario': ['更换作业人员', '新增或更换设备', '设备大修或搬迁', '更换材料或供应商', '工艺参数调整', '工装模具更换', '生产地点变更', '检测方法变更'],
    'ppap_level_cfg.scenario': ['新零件', '工程变更', '模具新增或更换', '停产 12 个月后恢复生产', '客户要求'],
    'pfmea_row.effect': ['影响装配', '影响功能', '外观缺陷', '客户抱怨', '安全风险'],
    'pfmea_row.cause': ['操作失误', '设备参数漂移', '刀具磨损', '来料不良', '工艺参数设置错误', '测量误差', '环境温湿度波动'],
    'plm_mold_issue.cause': ['模具设计', '模具加工', '工艺参数', '材料', '设备', '人员操作'],
    # 工位组（派工、费率、换型、技能按工位档案的工位组 / 工位编码认）
    **{n: [] for n in ('nc_program.station_group', 'tooling.station_group', 'cost_rate.station_group', 'changeover.station_group', 'skill.station_group')},
    # 设备 / 刀具 / 预测性维护
    **{n: ['主轴', '传动', '液压', '气动', '电气', '机械', '润滑', '冷却', '过滤', '热工', '耐材']
       for n in ('equip_struct_line.part_type', 'fault_mode.part_type', 'phm_feature.part_type', 'phm_model.part_type')},
    'spare_request.purpose': ['故障维修', '预防性保养', '技术改造', '备用更换', '安全整改'],
    'phm_case.cause': ['磨损', '疲劳', '润滑不良', '过载', '松动', '腐蚀', '不对中', '不平衡', '过热', '电气故障', '污染'],
    'phm_prediction.result': ['已安排维修', '已更换部件', '继续观察', '误报', '已处理'],
    'check_item.applies': [], 'spare_part.applies': [], 'tool.ttype': [],
    'tool_type.life_unit': ['件', '次', '孔', 'm', 'min', 'h'],
    'tag_point.dtype': ['bool', 'int', 'float', 'string'],          # 采集按它转换取值
    'tag_point.protocol': ['mqtt', 'opcua', 'modbus', 'sparkplug', 'http', 'sql'],     # 采集协议的键
    'iot_thing.dtype': ['integer', 'decimal', 'string', 'bool', 'enum', 'array', 'object'],
    # 分类的适用范围
    'material_category.scope': ['采购', '生产', '销售', '库存', '通用'],
    'box_category.scope': ['原材料周转', '在制品周转', '成品包装', '发运', '通用'],
    'tool_category.scope': ['车削', '铣削', '钻削', '镗削', '螺纹加工', '磨削', '通用'],
    'gauge_category.scope': ['尺寸检测', '形位检测', '螺纹检测', '通止检测', '通用'],
    'partner_category.scope': ['采购', '销售', '委外', '通用'],
    # 仓储
    'wm_putaway.src_type': ['未定位库存'], 'wm_putaway.diff_reason': ['库位已满', '库位不可用', '实物破损', '标签不符', '就近存放'],
    'wm_pick.diff_reason': ['库位缺货', '库位不可用', '实物破损', '批次不符', '标签不符'],
    'wm_misc_in.biz': ['样品', '赠品', '借出归还', '盘盈', '废料回收', '研发试制'],
    'wm_misc_out.biz': ['部门领用', '研发领用', '设备维修', '样品', '借出', '报废处置'],
    'wm_transfer.biz': ['生产备料', '库存平衡', '销售发货', '跨组织调拨', '退回'],
    'wm_point_map.direction': ['入库', '出库', '双向'], 'wm_carry.rcs_type': [],
    # 来源单据 / 任务类型：存实体名（和系统生成的作业一样），下拉显示单据名称；选了类型再选单据（src_id，见下面的 ref_from）
    'wm_rcv_task.src_entity': ['purchase_receipt', 'os_receipt', 'sales_return', 'wm_prod_in', 'wm_misc_in'],
    'wm_ship_task.src_entity': ['delivery_order', 'wm_misc_out', 'os_issue', 'supplier_return'],
    'wm_carry.src_entity': ['wm_putaway', 'wm_pick', 'wm_replen'],
    # 销售 / 采购 / 供应商
    'sd_price_bom_line.item': ['材料费', '加工费', '表面处理费', '包装费', '运输费', '管理费'],
    'pu_contact.lang': ['中文', '英语', '日语', '韩语', '德语', '越南语'],
    'pu_contact.scope': ['商务', '质量', '技术', '交付与物流', '财务对账', '售后'],
    'bank_account.purpose': ['货款收付', '工资发放', '税费缴纳', '保证金', '费用报销', '外汇收付'],
    'pu_bank_check.source': ['账户档案', '开户许可证', '银行回单', '供应商来函', '银行核验'],
    'pu_onboard_item.item': ['营业执照与统一社会信用代码', '近两年财务报表', '质量体系认证（IATF 16949 / ISO 9001）', '关键工序与产能说明', '环境与安全合规',
                             '合规承诺书（反商业贿赂）', '银行账户信息'],          # pu/risk.py 的标准检查项
    'pu_cert.scope': ['质量管理体系', '环境管理体系', '职业健康安全管理体系', '产品认证', '经营许可'],
    'pu_eval_tpl_item.item': [], 'pu_eval_line.item': [], 'pu_grade_change_line.item': [], 'pu_kpi.basis': [], 'pu_grade_change_line.basis': [],
    'pu_doc_type.biz': [],
    # 计划 / 系统 / 集成
    'pl_sim.group': [], 'open_api.group': [], 'int_mapping.source': [],
    'msg_channel.provider': ['企业微信', '钉钉', '飞书', '阿里云短信', '腾讯云短信', '企业邮箱', '微信公众号'],
    'consent_record.purpose': ['人事管理', '考勤与薪酬', '门禁与安全管理', '培训记录', '健康管理'],
    'consent_doc.purpose': ['人事管理', '考勤与薪酬', '门禁与安全管理', '培训记录', '健康管理'],
}
VALUES_MANY = {'ppe_requirement.ppe', 'handover_item.workstation', 'contingency_drill.participants'}          # 可选多个：英文逗号连起来
VALUES_NOUSED = {'lot_hold.reason', 'training_request.reason', 'wm_status_conv.reason',
                 'phm_prediction.result'}     # 系统会写进带单号的说明：只列常用值，不列这个字段填过的
# 存实体名的开放词表：下拉显示实体的中文名（编码在旁边），列表里也显示中文名；VALUE_SRC 里的 '@entity' = 全部业务对象
VALUES_ENT = {'wm_rcv_task.src_entity', 'wm_ship_task.src_entity', 'wm_carry.src_entity', 'int_mapping.source'}
VALUE_SRC = {                                   # 相关字段填过的值也列出来（工位组：工位档案的工位组和工位编码，派工按它们认）
    'route_step.station_group': ['workstation.group', 'workstation.code', 'device_template.station_group'],
    'wo_op.station_group': ['workstation.group', 'route_step.station_group', 'workstation.code', 'device_template.station_group'],
    'wm_misc_in.lot_rule': ['code_rule.name'],
    'device_template.station_group': ['workstation.group', 'route_step.station_group'],
    'workstation.group': ['route_step.station_group', 'device_template.station_group'],
    **{n: ['workshop.name', 'line.name'] for n in ('equipment.location', 'gauge.location', 'hazard.location', 'marker.location', 'printer.location',
                                                   'thing_device.location', 'thing_video.location', 'env_point.area', 'patrol_point.area', 'work_permit.area')},
    'asset_accept.location': ['fixed_asset.location', 'workshop.name', 'line.name'],
    'fixed_asset.location': ['asset_accept.location', 'workshop.name', 'line.name'],
    'safety_incident.location': ['hazard.location', 'workshop.name', 'line.name'],
    'tooling.location': ['mold_move.location', 'workshop.name', 'line.name'],
    'mold_move.location': ['tooling.location', 'workshop.name', 'line.name'],
    **{n: ['location.code'] for n in ('box.location', 'mes_sample.location', 'retained_sample.location', 'spare_part.location')},
    **{n: ['uom.code'] for n in ('bp_param_def.unit', 'bp_spc_spec.unit', 'check_item.unit', 'cp_item.unit', 'insp_item.unit', 'iot_thing.unit', 'monitor_point.unit',
                                 'param_item.unit', 'pfmea_row.unit', 'phm_feature.unit', 'plm_design_char.unit', 'plm_feature.unit', 'tag_point.unit')},
    'tooling.owner': ['customer.name'], 'wm_brand.owner': ['customer.name'], 'wm_misc_in.owner': ['customer.code', 'supplier.code'],
    'qms_audit.standard': ['training_plan.standard'], 'training_plan.standard': ['qms_audit.standard'], 'lab_capability.standard': ['sampling_plan.standard'],
    **{n: ['bp_carrier.name', 'delivery_order.carrier', 'wm_ship_task.carrier'] for n in ('delivery_order.carrier', 'pu_asn.carrier', 'sd_delivery_method.carrier',
                                                                                          'wm_ship_task.carrier', 'wm_transfer.carrier', 'wm_wave.carrier')},
    'sd_rate.group': ['workstation.group', 'route_step.station_group', 'workstation.code'],
    'cp_item.method': ['gauge.name', 'insp_item.method'], 'insp_item.method': ['gauge.name', 'cp_item.method'],
    'pu_contact.post': ['pu_site.post'], 'pu_site.post': ['pu_contact.post'],
    'asset_accept.category': ['fixed_asset.category'], 'fixed_asset.category': ['asset_accept.category'],
    'phm_instance.part': ['equip_bom_line.part_type', 'phm_prediction.part'], 'phm_prediction.part': ['equip_bom_line.part_type', 'phm_instance.part'],
    'insp_type.freq': ['insp_freq.freq'],
    'lab_capability.equipment': ['gauge.name', 'equipment.name'], 'kb_doc.language': ['language.code'], 'handover_item.workstation': ['workstation.code'],
    'qms_audit.scope': ['org_unit.name', 'line.name'], 'gauge_cal.provider': ['supplier.name'],
    'contingency_drill.participants': ['employee.name', 'team.name', 'org_unit.name'],
    'iot_alert.org': ['iot_category.org', 'org_unit.name'], 'special_insp.org': ['special_equipment.insp_org', 'supplier.name'],
    **{n: ['org_unit.name', 'plant.name', 'wm_misc_in.from_unit', 'wm_misc_in.to_unit', 'wm_misc_out.from_unit', 'wm_misc_out.to_unit', 'wm_transfer.from_unit',
           'wm_transfer.to_unit'] for n in ('wm_misc_in.from_unit', 'wm_misc_in.to_unit', 'wm_misc_out.from_unit', 'wm_misc_out.to_unit', 'wm_transfer.from_unit',
                                            'wm_transfer.to_unit')},
    'lab_qual.scope': ['lab_capability.item'], 'lab_capability.item': ['insp_item.name'],
    'pfmea_row.effect': ['defect_effect.name'],
    **{n: ['workstation.group', 'route_step.station_group', 'workstation.code', 'device_template.station_group']
       for n in ('tooling.station_group', 'cost_rate.station_group', 'changeover.station_group', 'skill.station_group')},
    'nc_program.station_group': ['workstation.group', 'route_step.station_group', 'workstation.code', 'equipment.code'],
    **{n: ['equip_bom_line.part_type', 'equip_struct_line.part_type'] for n in ('equip_struct_line.part_type', 'fault_mode.part_type', 'phm_feature.part_type',
                                                                                'phm_model.part_type')},
    'check_item.applies': ['equip_category.name', 'patrol_route.name'], 'spare_part.applies': ['equip_category.name'], 'tool.ttype': ['tool_type.name'],
    'tool_type.life_unit': ['uom.code'],
    'wm_putaway.src_type': ['wm_rd_type.name'],
    'sd_price_bom_line.item': ['sd_rate.name'], 'pu_contact.lang': ['language.name'],
    'pu_eval_tpl_item.item': ['pu_kpi.name'], 'pu_eval_line.item': ['pu_eval_tpl_item.item'], 'pu_grade_change_line.item': ['pu_kpi.name', 'pu_eval_tpl_item.item'],
    'pu_kpi.basis': ['pu_grade_change_line.basis'], 'pu_grade_change_line.basis': ['pu_kpi.basis'],
    'pl_sim.group': ['mps.code'], 'int_mapping.source': ['int_model.code', '@entity'],
    'consent_record.purpose': ['consent_doc.purpose'], 'consent_doc.purpose': ['consent_record.purpose'],
}
for _n in VALUES:
    _en, _fn = _n.split('.')
    _f = next((f for f in BY_NAME[_en].fields if f.name == _fn), None) if _en in BY_NAME else None
    if _f is not None and _f.t == 'str' and not _f.pick:
        _f.pick, _f.many = 'values', _n in VALUES_MANY
# 新建记录时表单里预填（可改；只在界面上，导入和接口不变）：报修人 / 申请人这类填当前用户的姓名，报修时间 / 申请日期这类填现在 / 今天
FILLS = {
    'me': REPORTERS,
    'now': ['fault_report.reported_at', 'repair_order.reported_at', 'material_request.requested_at', 'first_article.requested_at', 'andon.raised_at', 'wo_change.applied_at',
            'handover_item.raised_at'],
    'today': ['os_change.apply_date', 'os_deduct.apply_date', 'pu_onboard.apply_date', 'pu_pay_req.apply_date', 'wm_transfer_req.doc_date', 'lab_test.sent',
              'plm_declaration.decl_date'],
}
for _v, _names in FILLS.items():
    for _n in _names:
        _en, _fn = _n.split('.')
        _f = next((f for f in BY_NAME[_en].fields if f.name == _fn), None) if _en in BY_NAME else None
        if _f is not None and not _f.ro and _f.default is None:
            _f.fill = _v
# 联动：选了上级，下级的下拉只列它下面的（只在界面上；导入、接口和以前的数据不管）。F.by = [[上级字段, 下级实体里的列], ...]，由近到远，界面用第一个有值的。
# 按 HIER 自动推：表单里有上级实体的引用字段、下级实体里有指向它的列就联动。同类上级有几个时按前缀配对（from_ / to_ / sug_ / act_ …），
# 没有同前缀的用不带前缀的；to_ 开头的仓库不按本单的库存组织筛（调往别的组织）。列名带点的经过中间表：route_step.route.process = 这条工艺路线用到的工序。
HIER = [  # (上级实体, 下级实体, 下级里的列, 只认这个名字的上级字段)
    ('storage_area', 'location', 'area', None), ('warehouse', 'location', 'warehouse', None), ('warehouse', 'storage_area', 'warehouse', None),
    ('plant', 'warehouse', 'inv_org', None),
    ('equipment', 'workstation', 'equipment', None), ('line', 'workstation', 'line', None), ('work_center', 'workstation', 'work_center', None),
    ('process', 'workstation', 'process', None), ('workshop', 'workstation', 'workshop', None),
    ('line', 'equipment', 'line', None), ('work_center', 'equipment', 'work_center', None), ('workshop', 'equipment', 'workshop', None),
    ('workshop', 'line', 'workshop', None), ('workshop', 'work_center', 'workshop', None), ('plant', 'work_center', 'plant', None), ('plant', 'workshop', 'plant', None),
    ('line', 'team', 'line', None), ('workshop', 'team', 'workshop', None), ('plant', 'team', 'plant', None),
    ('material', 'route', 'product', 'product'), ('route', 'process', 'route_step.route.process', None),
]
_PREF = ('wm_to_', 'from_', 'to_', 'sug_', 'act_', 'tmp_', 'pick_', 'store_', 'default_', 'product_')


def _pref(n):
    return next((p.replace('wm_', '') for p in _PREF if n.startswith(p)), '')


for _e in ENTITIES:
    _refs = [f for f in _e.fields if f.t == 'ref']
    for _c in _refs:
        _by = []
        for _pe, _ce, _col, _only in HIER:
            if _c.ref != _ce or _ce not in BY_NAME or ('.' not in _col and not any(x.name == _col for x in BY_NAME[_ce].fields)):
                continue
            if '.' in _col and _col.split('.')[0] == _e.name:   # 经过的中间表就是本表：工艺步骤的“工序”若只列这条路线已有的工序，就加不了新工序，本表不联动
                continue
            _ps = [p for p in _refs if p is not _c and p.ref == _pe and (not _only or p.name == _only)]
            _same = [p for p in _ps if _pref(p.name) == _pref(_c.name)]
            _ps = _same or ([] if _pref(_c.name) == 'to_' and _pe == 'plant' else [p for p in _ps if not _pref(p.name)])
            _by += [[_ps[0].name, _col]] if _ps else []
        if _by and _c.by is None:
            _c.by = _by
# 批次跟着物料（和选了的仓库 / 库位）走：/api/pick/lot 的参数
for _e in ENTITIES:
    for _f in _e.fields:
        if _f.pick == 'lot':
            _rf = {x.name: x.ref for x in _e.fields if x.t == 'ref'}
            _f.by = [[n, n] for n in ('material', 'location', 'warehouse') if _rf.get(n) == n]
# 物料 / 仓库 / 库位字段不叫这个名字的：样品的“产品”、料箱的“所在仓库”、调拨行的调出库位和表头的调出仓库（行表单里取表头的值）
LOT_BY = {'mes_sample.lot': [['product', 'material']], 'box.lot': [['material', 'material'], ['wm_warehouse', 'warehouse']],
          'wm_transfer_line.lot': [['material', 'material'], ['from_loc', 'location'], ['from_wh', 'warehouse']]}
# HIER 推不出来的联动（上级不在本表、没有直接的上下级关系）：
#   调拨行的库位跟表头的调出 / 调入仓库（行里没有仓库字段，界面取表头的）；
#   用料清单的线边仓只列「仓库性质 = 线边仓」的（仓库和产线之间没有对应字段；'=值' = 固定条件）；
#   出入库记录的调入仓库只列和发出仓库同一库存组织的（same:列 = 和上级记录这一列相同；发出仓库没设组织时不筛）；
#   收货作业的物料只列所选来源单据明细里的（lines@类型字段 = 那张单据的明细行引用的记录）
CASCADE_BY = {'wm_transfer_line.from_loc': [['from_wh', 'warehouse']], 'wm_transfer_line.to_loc': [['to_wh', 'warehouse']],
              'wo_bom.line_wh': [['=line', 'kind']], 'stock_txn.to_warehouse': [['warehouse', 'same:inv_org']],
              'wm_rcv_task.material': [['src_id', 'lines@src_entity']]}
for _n, _by in {**LOT_BY, **CASCADE_BY}.items():
    _en, _fn = _n.split('.')
    _f = next((f for f in BY_NAME[_en].fields if f.name == _fn), None) if _en in BY_NAME else None
    _cols = {x.name for x in BY_NAME[_f.ref].fields} if _f is not None and _f.ref in BY_NAME else set()
    if _f is not None and (_f.pick == 'lot' or (_f.t == 'ref' and all(c.split(':')[-1] in _cols for p, c in _by if p.startswith('=') or c.startswith('same:')))):
        _f.by = _by
for _n, _by in {'default_matrix.field': [['entity', 'entity']], 'default_matrix.row_field': [['entity', 'entity']], 'default_matrix.col_field': [['entity', 'entity']],
                'sla_rule.status_field': [['entity', 'entity']], 'sla_rule.time_field': [['entity', 'entity']], 'validation_rule.action': [['entity', 'entity']],
                'sla_rule.status_values': [['entity', 'entity'], ['status_field', 'field']], 'alert_rule.group_by': [['dataset', 'dataset']],
                'alert_rule.measure': [['dataset', 'dataset']]}.items():
    _f = next((f for f in BY_NAME[_n.split('.')[0]].fields if f.name == _n.split('.')[1]), None) if _n.split('.')[0] in BY_NAME else None
    if _f is not None and _f.pick:
        _f.by = _by
# 拣货任务的来源单据：先选单据类型，再从那类单据里选，带出单号和客户（存的仍是类型 + id，和波次生成的一样）
if 'wm_pick' in BY_NAME:
    _f = next(f for f in BY_NAME['wm_pick'].fields if f.name == 'src_id')
    _f.ref_from, _f.fills = 'src_entity', {'src_code': ['code'], 'customer': ['customer__label', 'supplier__label', 'supplier', 'receiver', 'purpose']}
# 收货 / 发货作业的来源单据、搬运任务的来源任务：同样先选类型再选记录，带出单号和来源方 / 客户
for _en, _fills in {'wm_rcv_task': {'src_code': ['code'], 'partner': ['supplier__label', 'customer__label', 'work_order__label', 'from_unit', 'supplier']},
                    'wm_ship_task': {'src_code': ['code'], 'customer': ['customer__label', 'supplier__label', 'supplier', 'receiver', 'purpose']},
                    'wm_carry': {'src_code': ['code']}}.items():
    _f = next((f for f in BY_NAME[_en].fields if f.name == 'src_id'), None) if _en in BY_NAME else None
    if _f is not None and _f.t == 'int':
        _f.ref_from, _f.fills = 'src_entity', _fills
COLTYPE = {'str': sa.String(200), 'text': sa.Text, 'int': sa.Integer, 'float': sa.Float, 'bool': sa.Boolean, 'date': sa.Date, 'datetime': sa.DateTime,
           'enum': sa.String(40), 'ref': sa.Integer, 'json': sa.JSON}
# 非 int 外键：按字段名特判
STR_REF = set()

metadata = sa.MetaData()
TABLES: dict[str, sa.Table] = {}
STAMP_BY = ('created_by', 'updated_by')     # 每张业务表都有：谁建的、谁最后改的（存账号；后台任务记 system）。启动时补列并挂上（attach_stamps）
for e in ENTITIES:
    cols = [sa.Column('id', sa.Integer, primary_key=True, autoincrement=True)]
    for f in e.fields:
        cols.append(sa.Column(f.name, COLTYPE[f.t], unique=f.unique, index=f.unique or f.t == 'ref' or f.search or f.name in ('sn', 't', 'time', 'hour', 'start')))
    names = {f.name for f in e.fields}
    cols += [sa.Column(n, sa.DateTime) for n in ('created_at', 'updated_at') if n not in names]
    TABLES[e.name] = sa.Table(e.name, metadata, *cols)


def attach_stamps(have=None):
    """创建人 / 修改人列（STAMP_BY）挂到业务表的定义上：db.init 在迁移跑完、库里补齐这两列之后调（db.ensure_stamps）。
    不在上面建表时就加：老迁移里有 select(表) 读整行，那时库里还没有这两列（和自定义字段的 ext 列同一个道理）。
    have：库里已有的 (表, 列)；None = 不查。业务字段里本来就有同名字段的（停机计划的“登记人”）不动。"""
    for e in ENTITIES:
        t = TABLES.get(e.name)
        if t is None or t.metadata is not metadata:
            continue
        names = {f.name for f in e.fields}
        for k in STAMP_BY:
            if k not in names and k not in t.c and (have is None or (e.name, k) in have):
                t.append_column(sa.Column(k, sa.String(80)))

# 存的是键、以前却是文本框的字段改成下拉（在建表之后改：列仍是 200 宽的文本，以前存的文字不受影响；「字典」里可以加选项）
TEXT_ENUMS = {
    'pu_change.item': {'qty': '数量', 'price': '单价', 'due': '交期 / 到货日期', 'end': '到期日', 'valid_to': '失效日期'},     # 反写时按它认要改的字段
    'wm_pick.src_entity': {'delivery_order': '销售发货单', 'wm_misc_out': '其他出库单', 'os_issue': '委外发料单', 'supplier_return': '退供应商'},   # 波次能组的出库单据
}
for _n, _opts in TEXT_ENUMS.items():
    _en, _fn = _n.split('.')
    _f = next((f for f in BY_NAME[_en].fields if f.name == _fn), None) if _en in BY_NAME else None
    if _f is not None and _f.t == 'str':
        _f.t, _f.enum, _f.hint = 'enum', dict(_opts), ''

# 设备点位最新值（采集写，界面读）
tag_latest = sa.Table('tag_latest', metadata, sa.Column('key', sa.String(300), primary_key=True), sa.Column('equipment', sa.Integer, index=True),
                      sa.Column('name', sa.String(200)), sa.Column('value', sa.String(200)), sa.Column('num', sa.Float), sa.Column('ts', sa.DateTime))
# 少量时序（主轴负载、温度等）用于趋势和 AI
tag_sample = sa.Table('tag_sample', metadata, sa.Column('id', sa.Integer, primary_key=True), sa.Column('equipment', sa.Integer, index=True),
                      sa.Column('name', sa.String(200), index=True), sa.Column('ts', sa.DateTime, index=True), sa.Column('num', sa.Float))


# ---------------- 智能体（不走通用增删改查） ----------------
def _t(name, *cols):
    return sa.Table(name, metadata, sa.Column('id', sa.Integer, primary_key=True, autoincrement=True), *cols)


agent_t = _t('agent', sa.Column('name', sa.String(200)), sa.Column('description', sa.Text), sa.Column('icon', sa.String(40)),
             sa.Column('template', sa.String(60)), sa.Column('enabled', sa.Boolean, default=False), sa.Column('chat_callable', sa.Boolean, default=False),
             sa.Column('draft', sa.JSON), sa.Column('published_version', sa.Integer), sa.Column('permissions', sa.JSON),
             sa.Column('created_by', sa.String(80)), sa.Column('created_at', sa.DateTime), sa.Column('updated_at', sa.DateTime),
             sa.Column('last_run_at', sa.DateTime), sa.Column('last_status', sa.String(20)))
agent_version_t = _t('agent_version', sa.Column('agent', sa.Integer, index=True), sa.Column('version', sa.Integer), sa.Column('dsl', sa.JSON),
                     sa.Column('note', sa.String(400)), sa.Column('published_by', sa.String(80)), sa.Column('published_at', sa.DateTime))
agent_run_t = _t('agent_run', sa.Column('agent', sa.Integer, index=True), sa.Column('version', sa.Integer), sa.Column('mode', sa.String(10)),
                 sa.Column('trigger', sa.String(20)), sa.Column('trigger_key', sa.String(200), index=True), sa.Column('inputs', sa.JSON),
                 sa.Column('status', sa.String(20), index=True), sa.Column('dsl', sa.JSON), sa.Column('state', sa.JSON), sa.Column('output', sa.JSON),
                 sa.Column('error', sa.Text), sa.Column('tokens', sa.Integer, default=0), sa.Column('steps', sa.Integer, default=0),
                 sa.Column('run_as', sa.String(80)), sa.Column('created_by', sa.String(80)), sa.Column('created_at', sa.DateTime, index=True),
                 sa.Column('started_at', sa.DateTime), sa.Column('ended_at', sa.DateTime))
agent_step_t = _t('agent_run_step', sa.Column('run', sa.Integer, index=True), sa.Column('node', sa.String(60)), sa.Column('ntype', sa.String(40)),
                  sa.Column('name', sa.String(200)), sa.Column('status', sa.String(20)), sa.Column('input', sa.JSON), sa.Column('output', sa.JSON),
                  sa.Column('messages', sa.JSON), sa.Column('tool_calls', sa.JSON), sa.Column('tokens', sa.Integer), sa.Column('attempt', sa.Integer),
                  sa.Column('iteration', sa.Integer), sa.Column('error', sa.Text), sa.Column('started_at', sa.DateTime), sa.Column('ended_at', sa.DateTime),
                  sa.Column('duration_ms', sa.Integer))
approval_t = _t('approval', sa.Column('run', sa.Integer, index=True), sa.Column('agent', sa.Integer, index=True), sa.Column('node', sa.String(60)),
                sa.Column('kind', sa.String(20)), sa.Column('title', sa.String(300)), sa.Column('summary', sa.Text), sa.Column('payload', sa.JSON),
                sa.Column('fields', sa.JSON), sa.Column('result', sa.JSON), sa.Column('assignee_role', sa.String(40)), sa.Column('status', sa.String(20), index=True),
                sa.Column('dry_run', sa.Boolean), sa.Column('decided_by', sa.String(80)), sa.Column('decided_at', sa.DateTime), sa.Column('reason', sa.Text),
                sa.Column('due_at', sa.DateTime), sa.Column('created_at', sa.DateTime))
agent_action_t = _t('agent_action_log', sa.Column('idem_key', sa.String(120), unique=True), sa.Column('run', sa.Integer, index=True), sa.Column('node', sa.String(60)),
                    sa.Column('action', sa.String(40)), sa.Column('payload', sa.JSON), sa.Column('result', sa.JSON), sa.Column('dry_run', sa.Boolean),
                    sa.Column('created_at', sa.DateTime))
agent_event_t = _t('agent_event', sa.Column('agent', sa.Integer, index=True), sa.Column('kind', sa.String(40)), sa.Column('key', sa.String(200)),
                   sa.Column('payload', sa.JSON), sa.Column('outcome', sa.String(20)), sa.Column('run', sa.Integer), sa.Column('created_at', sa.DateTime, index=True))
audit_t = _t('audit_log', sa.Column('time', sa.DateTime, index=True), sa.Column('user', sa.String(80)), sa.Column('kind', sa.String(40)),
             sa.Column('target', sa.String(200)), sa.Column('detail', sa.JSON))
thread_t = _t('assistant_thread', sa.Column('user', sa.String(80), index=True), sa.Column('title', sa.String(200)), sa.Column('created_at', sa.DateTime),
              sa.Column('updated_at', sa.DateTime), sa.Column('state', sa.JSON))      # state（v0835）：工作集、计划步骤（services/assistant_ws.py）
message_t = _t('assistant_message', sa.Column('thread', sa.Integer, index=True), sa.Column('role', sa.String(20)), sa.Column('content', sa.Text),
               sa.Column('page', sa.String(300)), sa.Column('record', sa.JSON), sa.Column('steps', sa.JSON), sa.Column('receipts', sa.JSON),
               sa.Column('cards', sa.JSON), sa.Column('created_at', sa.DateTime))
# 助手附件（v0835）：文件在 <数据目录>/assistant_files/<会话>/<id>/，解析结果另存 parsed.json；meta 只放结构摘要（services/assistant_files.py）
assistant_file_t = _t('assistant_file', sa.Column('thread', sa.Integer, index=True), sa.Column('user', sa.String(80), index=True),
                      sa.Column('name', sa.String(300)), sa.Column('mime', sa.String(100)), sa.Column('size', sa.Integer), sa.Column('kind', sa.String(20)),
                      sa.Column('path', sa.String(500)), sa.Column('meta', sa.JSON), sa.Column('created_at', sa.DateTime))
# 每天的大模型用量（v0510）：次数、token、被拒次数、按功能分；每日上限见 services/ai_budget.py
ai_usage_t = _t('ai_usage', sa.Column('day', sa.Date, unique=True, index=True), sa.Column('calls', sa.Integer), sa.Column('tokens', sa.Integer),
                sa.Column('refused', sa.Integer), sa.Column('by_feature', sa.JSON), sa.Column('updated_at', sa.DateTime))

# ---------------- AI 体验（4.7；原来定义在 services/ai_plus|ai_automation|ai_watch，5.0 起所有表都在本文件，迁移才看得全） ----------------
ai_pin_t = _t('ai_pin', sa.Column('user', sa.String(80), index=True), sa.Column('title', sa.String(200)), sa.Column('block', sa.JSON),
              sa.Column('source', sa.String(200)), sa.Column('created_at', sa.DateTime))
ai_automation_t = _t('ai_automation', sa.Column('name', sa.String(200)),
                     sa.Column('text', sa.Text), sa.Column('flow', sa.JSON), sa.Column('status', sa.String(20), index=True), sa.Column('replay', sa.JSON),
                     sa.Column('state', sa.JSON), sa.Column('created_by', sa.String(80)), sa.Column('created_at', sa.DateTime), sa.Column('updated_at', sa.DateTime),
                     sa.Column('last_eval', sa.DateTime), sa.Column('last_fire', sa.DateTime), sa.Column('fire_count', sa.Integer, default=0), sa.Column('by', sa.String(10)))
ai_automation_fire_t = _t('ai_automation_fire', sa.Column('rule', sa.Integer, index=True),
                          sa.Column('t', sa.DateTime, index=True), sa.Column('equipment', sa.String(60)), sa.Column('value', sa.Float), sa.Column('detail', sa.JSON),
                          sa.Column('created_at', sa.DateTime))
ai_finding_t = _t('ai_finding', sa.Column('key', sa.String(200), index=True),
                  sa.Column('watcher', sa.String(60)), sa.Column('domain', sa.String(20), index=True), sa.Column('severity', sa.String(10)),
                  sa.Column('title', sa.String(300)), sa.Column('summary', sa.Text), sa.Column('narrative', sa.Text), sa.Column('by', sa.String(10)),
                  sa.Column('evidence', sa.JSON), sa.Column('blocks', sa.JSON), sa.Column('draft', sa.JSON), sa.Column('entity', sa.String(40)),
                  sa.Column('entity_id', sa.Integer), sa.Column('data', sa.JSON), sa.Column('status', sa.String(10), index=True), sa.Column('count', sa.Integer),
                  sa.Column('first_seen', sa.DateTime), sa.Column('last_seen', sa.DateTime), sa.Column('acked_by', sa.String(80)), sa.Column('acked_at', sa.DateTime),
                  sa.Column('draft_id', sa.Integer))

# ---------------- 5.0 数据底座：迁移版本、角色权限、审计、API 密钥、备份、时序、采集去重 ----------------
# 迁移版本记录（smartmom/migrations 维护）
schema_migration_t = sa.Table('schema_migration', metadata, sa.Column('rev', sa.String(40), primary_key=True), sa.Column('title', sa.String(200)),
                              sa.Column('applied_at', sa.DateTime), sa.Column('ms', sa.Integer), sa.Column('dialect', sa.String(20)), sa.Column('ops', sa.Integer))
# 角色 → 权限点（通配符模式列表）+ 默认数据范围（smartmom/perms.py）
role_t = _t('sys_role', sa.Column('code', sa.String(40), unique=True, index=True), sa.Column('name', sa.String(80)), sa.Column('perms', sa.JSON),
            sa.Column('scope', sa.JSON), sa.Column('builtin', sa.Boolean, default=False), sa.Column('remark', sa.String(200)),
            sa.Column('created_at', sa.DateTime), sa.Column('updated_at', sa.DateTime))
# 审计日志 4.7 已有前 5 列；5.0 加实体/动作/改前改后/来源/IP + 哈希链（seq/prev_hash/hash 由 audit.seal() 按顺序补上，之后只读）
audit_t.append_column(sa.Column('entity', sa.String(60), index=True))
audit_t.append_column(sa.Column('entity_id', sa.Integer))
audit_t.append_column(sa.Column('action', sa.String(60)))
audit_t.append_column(sa.Column('diff', sa.JSON))
audit_t.append_column(sa.Column('source', sa.String(20)))
audit_t.append_column(sa.Column('ip', sa.String(60)))
audit_t.append_column(sa.Column('seq', sa.Integer, unique=True, index=True))
audit_t.append_column(sa.Column('prev_hash', sa.String(64)))
audit_t.append_column(sa.Column('hash', sa.String(64)))
# 对外 API 密钥（只存哈希；smartmom/apikeys.py）
api_key_t = _t('api_key', sa.Column('name', sa.String(100)), sa.Column('prefix', sa.String(20), unique=True, index=True), sa.Column('key_hash', sa.String(64)),
               sa.Column('roles', sa.String(200)), sa.Column('perms', sa.JSON), sa.Column('scope', sa.JSON), sa.Column('ip_allow', sa.Text),
               sa.Column('expires_at', sa.DateTime), sa.Column('revoked_at', sa.DateTime), sa.Column('revoked_by', sa.String(80)),
               sa.Column('last_used_at', sa.DateTime), sa.Column('last_used_ip', sa.String(60)), sa.Column('use_count', sa.Integer, default=0),
               sa.Column('remark', sa.String(300)), sa.Column('created_by', sa.String(80)), sa.Column('created_at', sa.DateTime))
# 备份记录（smartmom/backup.py）
backup_t = _t('backup_log', sa.Column('file', sa.String(300)), sa.Column('kind', sa.String(20)), sa.Column('dialect', sa.String(20)),
              sa.Column('size', sa.BigInteger), sa.Column('status', sa.String(20)), sa.Column('manifest', sa.JSON), sa.Column('verify', sa.JSON),
              sa.Column('note', sa.String(300)), sa.Column('created_by', sa.String(80)), sa.Column('created_at', sa.DateTime, index=True),
              sa.Column('ms', sa.Integer))
# 采集去重：网关事件 / 补传重放时，同一条消息只入库一次（键 = 消息摘要；保留 3 天）
ingest_seen_t = sa.Table('ingest_seen', metadata, sa.Column('key', sa.String(64), primary_key=True), sa.Column('at', sa.DateTime, index=True))
# 幂等键（smartmom/idem.py）：带数量的仓储写操作，同一个用户的同一个 Idempotency-Key 只执行一次（请求摘要 + 第一次的结果；保留 7 天）
idem_t = sa.Table('idem_request', metadata, sa.Column('key', sa.String(120), primary_key=True), sa.Column('username', sa.String(80), primary_key=True),
                  sa.Column('fp', sa.String(64)), sa.Column('method', sa.String(10)), sa.Column('path', sa.String(300)), sa.Column('result', sa.JSON),
                  sa.Column('at', sa.DateTime, index=True))
# ---- 时序（smartmom/ts.py）----
# 采集点（时序编号）：key = 数据源:设备/点位；最后值随写入批量刷新
ts_point_t = _t('ts_point', sa.Column('key', sa.String(300), unique=True, index=True), sa.Column('equipment', sa.Integer, index=True),
                sa.Column('name', sa.String(200)), sa.Column('dtype', sa.String(10)), sa.Column('unit', sa.String(20)), sa.Column('discrete', sa.Boolean),
                sa.Column('last_ts', sa.DateTime), sa.Column('last_value', sa.Float), sa.Column('last_text', sa.String(200)), sa.Column('last_q', sa.SmallInteger),
                sa.Column('created_at', sa.DateTime))
# 原始值：(point, ts) 唯一（补传重放自动去重）；q 质量 0=好 1=不确定 2=坏；字符串值放 text
ts_raw_t = sa.Table('ts_raw', metadata, sa.Column('point', sa.Integer, primary_key=True, autoincrement=False), sa.Column('ts', sa.DateTime, primary_key=True),
                    sa.Column('value', sa.Float), sa.Column('text', sa.String(200)), sa.Column('q', sa.SmallInteger), sqlite_with_rowid=False)
# 离散量（开关量、状态字符串、步号）的状态区间：开/关时长、跳变次数、上升/下降沿都从这里算；end 为空 = 当前状态
ts_segment_t = _t('ts_segment', sa.Column('point', sa.Integer), sa.Column('start', sa.DateTime), sa.Column('end', sa.DateTime),
                  sa.Column('value', sa.Float), sa.Column('text', sa.String(200)), sa.Column('dur_s', sa.Float),
                  sa.Index('ix_ts_segment_point_start', 'point', 'start'))


def _rollup_t(name):
    # TimescaleDB 下同名的是连续聚合视图（列相同），这里的表定义只在 SQLite / 普通 PostgreSQL 下建（见 migrations/v0004_timeseries.py）
    return sa.Table(name, metadata, sa.Column('bucket', sa.DateTime, primary_key=True), sa.Column('point', sa.Integer, primary_key=True, autoincrement=False),
                    sa.Column('n', sa.Integer), sa.Column('vmin', sa.Float), sa.Column('vmax', sa.Float), sa.Column('vavg', sa.Float),
                    sa.Column('vfirst', sa.Float), sa.Column('vlast', sa.Float), sqlite_with_rowid=False)


ts_1m_t = _rollup_t('ts_1m')
ts_1h_t = _rollup_t('ts_1h')
# 汇总作业的脏区间（迟到/补传的数据落在已汇总的分钟里）
ts_dirty_t = sa.Table('ts_dirty', metadata, sa.Column('point', sa.Integer, primary_key=True, autoincrement=False),
                      sa.Column('bucket', sa.DateTime, primary_key=True))
# 这些表不进通用 CRUD；迁移和漂移检查按这里的定义（时序的汇总表在 TimescaleDB 下是视图，漂移检查跳过）
TS_VIEWS_ON_TIMESCALE = {'ts_1m', 'ts_1h'}

# ---- 5.0 M6 AI 新功能（迁移 v0500）：动作级节拍分析（services/cycle.py）、技能库（services/skills.py）；MCP 不建表（审计进 audit_log）----
# 工位动作模型：一台设备一行。cycle = 怎么切循环，actions = 动作清单（起止信号 + 标准用时），baseline = 学到的基线（中位数 / P90）
cycle_model_t = _t('cycle_model', sa.Column('equipment', sa.Integer, unique=True, index=True), sa.Column('name', sa.String(200)),
                   sa.Column('status', sa.String(20), index=True), sa.Column('source', sa.String(20)), sa.Column('cycle', sa.JSON), sa.Column('actions', sa.JSON),
                   sa.Column('std_cycle_s', sa.Float), sa.Column('takt_s', sa.Float), sa.Column('grp', sa.String(60)), sa.Column('value_per_part', sa.Float),
                   sa.Column('baseline', sa.JSON), sa.Column('baseline_from', sa.DateTime), sa.Column('baseline_to', sa.DateTime), sa.Column('version', sa.Integer),
                   sa.Column('proposed_by', sa.String(80)), sa.Column('confirmed_by', sa.String(80)), sa.Column('confirmed_at', sa.DateTime), sa.Column('note', sa.Text),
                   sa.Column('created_at', sa.DateTime), sa.Column('updated_at', sa.DateTime))
# 每天每个动作的统计（漂移趋势用；已过去的天算一次存下，当天每次重算）
cycle_daily_t = sa.Table('cycle_daily', metadata, sa.Column('equipment', sa.Integer, primary_key=True, autoincrement=False), sa.Column('day', sa.Date, primary_key=True),
                         sa.Column('action', sa.String(60), primary_key=True), sa.Column('n', sa.Integer), sa.Column('median', sa.Float), sa.Column('p90', sa.Float),
                         sa.Column('mean', sa.Float), sa.Column('vmin', sa.Float), sa.Column('vmax', sa.Float), sa.Column('computed_at', sa.DateTime))
# 技能：保存下来的问答（确定的查询计划 + 参数 + 输出块），可手动 / 定时 / 自动化规则运行
ai_skill_t = _t('ai_skill', sa.Column('key', sa.String(60), index=True), sa.Column('name', sa.String(200)), sa.Column('description', sa.Text),
                sa.Column('plant', sa.Integer, index=True), sa.Column('owner', sa.String(80), index=True), sa.Column('share_roles', sa.JSON),
                sa.Column('status', sa.String(20), index=True), sa.Column('version', sa.Integer), sa.Column('question', sa.Text), sa.Column('plan', sa.JSON),
                sa.Column('params', sa.JSON), sa.Column('output', sa.JSON), sa.Column('narrative', sa.Boolean), sa.Column('narrative_prompt', sa.Text),
                sa.Column('schedule', sa.JSON), sa.Column('targets', sa.JSON), sa.Column('mcp_expose', sa.Boolean), sa.Column('next_run_at', sa.DateTime),
                sa.Column('last_run_at', sa.DateTime), sa.Column('last_status', sa.String(20)), sa.Column('run_count', sa.Integer), sa.Column('tokens_total', sa.Integer),
                sa.Column('cost_total', sa.Float), sa.Column('broken_reason', sa.Text), sa.Column('source_message', sa.Integer),
                sa.Column('created_at', sa.DateTime), sa.Column('updated_at', sa.DateTime))
ai_skill_version_t = _t('ai_skill_version', sa.Column('skill', sa.Integer, index=True), sa.Column('version', sa.Integer), sa.Column('snapshot', sa.JSON),
                        sa.Column('note', sa.String(300)), sa.Column('by', sa.String(80)), sa.Column('created_at', sa.DateTime))
ai_skill_run_t = _t('ai_skill_run', sa.Column('skill', sa.Integer, index=True), sa.Column('version', sa.Integer), sa.Column('trigger', sa.String(20)),
                    sa.Column('params', sa.JSON), sa.Column('status', sa.String(20), index=True), sa.Column('blocks', sa.JSON), sa.Column('narrative', sa.Text),
                    sa.Column('by', sa.String(10)), sa.Column('error', sa.Text), sa.Column('steps', sa.JSON), sa.Column('llm_calls', sa.Integer),
                    sa.Column('tokens', sa.Integer), sa.Column('cost', sa.Float), sa.Column('ms', sa.Integer), sa.Column('run_by', sa.String(80)),
                    sa.Column('targets', sa.JSON), sa.Column('data_time', sa.DateTime), sa.Column('started_at', sa.DateTime, index=True),
                    sa.Column('ended_at', sa.DateTime))
# 工厂模型与接入（M2）的非实体表：模型版本、平面图、待确认队列、导入批次、验收报告、小时产量
from .schema_factory import define_tables as _factory_tables  # noqa: E402
_factory_tables(metadata)
# 5.0 实施工具与可配置（M3）：导入任务、自定义字段、表单配置、审批流程、报表、行业模板记录（schema_impl.py）
from .schema_impl import define_tables as _impl_tables  # noqa: E402
IMPL_TABLES = _impl_tables(metadata)
# 5.0 内置 ERP（M4）：Webhook、事件与投递、中间库、外部编码映射、对接器、同步日志（schema_erp.py）
from .schema_erp import tables as _erp_tables  # noqa: E402
ERP_TABLES = _erp_tables(metadata)
# 集成中心的去重表（作业 × 记录 → 最近一次推送内容的摘要）
from .schema_openplat import tables as _openplat_tables  # noqa: E402
_openplat_tables(metadata)
# 过程管理引擎：扫码会话（schema_process.py）
from .schema_process import define_tables as _process_tables  # noqa: E402
_process_tables(metadata)
# 讲解模式：每个用户的讲解状态（schema_present.py）
from .schema_present import define_tables as _present_tables  # noqa: E402
_present_tables(metadata)
# 物联网平台：设备接入凭证（只存哈希，schema_iot.py）
from .schema_iot import define_tables as _iot_tables  # noqa: E402
IOT_TABLES = _iot_tables(metadata)
SPEC_HOOKS: list = []          # fn(spec_list)：给 /api/meta 的实体说明加东西（M3：自定义字段、表单配置、行业模板的枚举）


def spec_json():
    out = []
    for e in ENTITIES:
        out.append({'name': e.name, 'label': e.label, 'module': e.module, 'internal': e.internal, 'menu': e.menu, 'children': e.children,
                    'actions': e.actions,
                    'fields': [{k: v for k, v in f.__dict__.items() if v not in (None, '', False) or k == 'list' or (k == 'dec' and v is not None)} for f in e.fields]})
    for h in SPEC_HOOKS:
        h(out)
    return out
