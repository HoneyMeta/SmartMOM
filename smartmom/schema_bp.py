"""制造运营基础平台补齐（bp，代码包 smartmom/bp，说明 docs/dev/base_platform.md，迁移 migrations/v0836_bp.py）的实体：
产前准备（准备项类型 / 准备项 / 工单产前准备确认）、标签体系（编码元素 / 元素转换 / 编码规则 / 特殊标签类型 / 实物标签校验 / 生产标签类型 / 号码池 /
产品标签 / 客户标签 / 工单标签类型 / 生产标签台账；原材料：字段对照码 / 二维码规则 / LPN 注册）、异常维护（异常类型 + 通知配置 / 异常信息 /
消息通知单 / 手表）、策略（工艺段 / 工艺段策略）、工艺扩展（产品指定工艺路线 / 工序工位 / 工艺工序岗位 / 产品工序岗位·工装·物料 / 工艺自定义参数 /
待料区 / 产品软件版本）、工单扩展（工装 / 人员需求、软件版本）、品质维护（责任归属 / 待检位置 / 保质期方案 / 红牌）、SPC 基础（规格限 / 判异规则 /
控制图系数 / 样本）、职等、物料扩展（包装规格 / SKU 类型 / 物料 SKU / 不合并物料 / 加急物料）、供需（承运商 / 送货预约地点）。
并给已有实体补字段：工单（投产时间、产前准备状态）、工序（工艺段）、物料（包装规格方案、保质期方案）、员工（职等）、不合格品（责任归属）、
安灯（异常类型 / 异常信息 / 层级 / 预解除）、暂停记录（确认）。

实体按已有模块放（权限键跟着模块走：生产管理 production、主数据 master、标签打印 label、安灯通知 andonx、质量管理 quality），
默认角色因此自然有对应权限；ROLE_GRANTS 只补跨模块的。schema.py 在建表之前调用 extend(ENTITIES)。
"""
from .i18n import _tr
from .schema import B, CODE, D, DT, E, EN, I, J, N, NAME, R, S, T  # noqa: F401  （schema 正在初始化：这里只取它已定义的辅助函数）

PM, MS, LB, AX, QM = '生产管理', '主数据', '标签打印', '安灯通知', '质量管理'
ROLE_GRANTS = {
    'leader': ['andonx.bp_notice_doc.*', 'quality.bp_red_card.read', 'label.bp_label.*'],
    'operator': ['label.bp_label.read', 'label.bp_lpn.use', 'label.bp_lpn.print'],
    'qc': ['andonx.bp_notice_doc.*', 'production.bp_wo_prep.*', 'production.bp_wo_prep_line.*', 'label.bp_lpn.*'],
    'warehouse': ['production.bp_wo_prep.read', 'production.bp_wo_prep_line.*', 'quality.bp_spc_sample.read'],
    'maint': ['andonx.bp_watch.*', 'production.bp_wo_prep_line.*'],
    'engineer': ['production.bp_prep_type.*', 'production.bp_prep_item.*', 'production.bp_wo_soft.*', 'andonx.bp_exc_type.*', 'andonx.bp_exc_notify.*',
                 'andonx.bp_exc_info.*'],
    'planner': ['label.bp_lb_type.read', 'quality.bp_shelf_life.read'],
}

# ───────────────────────── 公共枚举 ─────────────────────────
YN_SRC = {'product': '产品带出', 'customer': '客户带出', 'manual': '手工 / 变更'}
PREP_ROLE = {'planner': '计划员', 'leader': '班组长', 'qc': '质检员', 'warehouse': '仓管员', 'maint': '设备员', 'engineer': '工艺工程师'}
PREP_AUTO = {'none': '人工确认', 'kitting': '物料齐套', 'route': '工艺路线生效', 'param': '工艺参数包生效', 'tooling': '工装需求已指定', 'post': '人员需求已指定',
             'esop': '作业指导书已发布', 'label': '标签类型已指定', 'soft': '软件版本已指定', 'equipment': '设备无未完维修单'}
PREP_FREQ = {'wo': '每张工单', 'product': '换产品时', 'day': '每天首单'}
PREP_ST = {'none': '无需确认', 'pending': '待确认', 'partial': '部分确认', 'done': '已确认', 'waived': '已豁免'}
PREP_RES = {'pending': '待确认', 'ok': '已完成', 'ng': '未完成', 'na': '不适用'}

EL_T = {'field': '业务字段', 'fixed': '固定值', 'expr': '表达式'}
SEG = {'fixed': '固定字符', 'element': '编码元素', 'date': '日期', 'serial': '流水号'}
RADIX = {'10': '十进制', '16': '十六进制', '36': '三十六进制（0-9A-Z）', '34': '三十四进制（去掉 I、O）'}
RULE_SCOPE = {'product': '产出品标签', 'raw': '原材料 LPN', 'pack': '包装 / 容器'}
LB_USE = {'sn': '产品序列号', 'box': '包装箱', 'pallet': '栈板', 'acc': '附属标签', 'convert': '转换标签'}
GEN_MODE = {'rule': '按编码规则生成', 'pool': '号码池分配', 'import': '导入 / 客户提供'}
LB_ST = {'new': '已生成', 'printed': '已打印', 'used': '已绑定', 'scrap': '已报废'}
LPN_KIND = {'detail': '详细序列', 'simple': '简易序列', 'return': '客退序列', 'pack': '容器'}
LPN_ST = {'new': '已注册', 'used': '已使用', 'void': '已作废'}
LPN_SRC = {'manual': '手工', 'qr': '扫码解析', 'batch': '批量生成', 'import': '导入'}
QR_FMT = {'delimited': '分隔符', 'fixed': '定长', 'keyed': '标识符', 'json': 'JSON'}
MAP_KIND = {'supplier': '供应商标签', 'customer': '客户标签', 'manufacturer': '制造商标签'}
RM_FIELD = {'material': '物料编码', 'sup_part': '供应商物料编码', 'qty': '数量', 'lot': '生产批次', 'dc': 'D/C 周期', 'mfg_date': '生产日期', 'po': '采购单号',
            'supplier': '供应商编码', 'mfr': '制造商', 'mfr_part': '制造商物料编码', 'origin': '原产国', 'lpn': '包装号 LPN', 'ignore': '忽略'}

ATYPE = {'equipment': '设备', 'quality': '质量', 'material': '物料', 'safety': '安全', 'other': '其他'}
EXC_MODE = {'andon': '现场处理（安灯）', 'notice': '只发通知'}
SIGN = {'none': '无需签到', 'click': '系统签到', 'scan': '到场扫码签到'}
STAGE = {'trigger': '触发', 'sign': '签到', 'escalate': '升级', 'pre_close': '预解除', 'close': '解除', 'overdue': '超时未解除'}
EXC_SRC = {'manual': '人工触发', 'device': '设备报警', 'quality': '检验 / 不合格', 'system': '系统'}
AUTO_ON = {'none': '不自动', 'ncr': '登记不合格品时', 'andon': '触发安灯时'}
NOTICE_ST = {'draft': '制单中', 'sent': '已发送', 'partial': '部分失败', 'failed': '发送失败'}

PHASE_T = {'prep': '备料', 'process': '加工', 'assembly': '装配', 'test': '测试', 'pack': '包装', 'other': '其他'}
RES_T = {'line': '产线', 'equipment': '设备', 'work_center': '工作中心', 'team': '班组'}
PRM_CLS = {'prod': '生产', 'quality': '质量', 'label': '标签', 'material': '物料'}
PRM_T = {'switch': '开关', 'enum': '选项', 'number': '数值', 'text': '文本'}
PARAM_T = {'number': '数值', 'text': '文本', 'bool': '是 / 否', 'enum': '选项', 'date': '日期'}
SOFT_ST = {'draft': '制单中', 'active': '生效', 'obsolete': '失效'}

RESP_KIND = {'supplier': '供应商', 'process': '制程', 'design': '设计', 'equipment': '设备', 'people': '人员', 'customer': '客户', 'logistics': '物流', 'other': '其他'}
INSP_STAGE = {'iqc': '来料', 'ipqc': '制程', 'fqc': '成品 / 入库', 'oqc': '出货', 'return': '退料 / 客退', 'stock': '在库复检'}
RC_TYPE = {'lot': '按批次', 'sn': '按序列号', 'material': '整个物料'}
RC_ST = {'draft': '制单中', 'active': '启用', 'released': '已解除'}
RC_ITEM = {'pending': '待锁定', 'locked': '已锁定', 'passed': '已放行', 'released': '已解除'}
SPC_TPL = {'beyond': '1 个点落在 k 倍 σ 以外', 'run': '连续 n 点落在中心线同一侧', 'trend': '连续 n 点递增或递减', 'alternate': '连续 n 点上下交替',
           'zone_a': 'n+1 点中有 n 点落在 2σ 以外（同侧）', 'zone_b': 'n+1 点中有 n 点落在 1σ 以外（同侧）', 'stratify': '连续 n 点落在中心线两侧 1σ 以内',
           'mixture': '连续 n 点落在中心线两侧 1σ 以外'}
SPC_DATA = {'x': '均值 / 单值图', 'r': '极差 / 标准差图', 'p': '计数型图'}
SPEC_T = {'two': '双边', 'upper': '只有上限', 'lower': '只有下限'}
SKU_SPCL = {'none': '无', 'color': '颜色', 'grade': '等级 / 分档', 'version': '版本', 'size': '尺码', 'other': '其他'}

ENTITIES_BP = [
    # ───────────────── 产前准备项管理 ─────────────────
    E('bp_prep_type', '产前准备项类型', PM, [
        CODE('类型编码'), NAME('类型名称'), EN('role', '确认角色', PREP_ROLE, default='leader'), I('sort', '排序', default=0), B('enabled', '启用', default=True),
        S('remark', '备注', list=False)], order='sort'),
    E('bp_prep_item', '产前准备项', PM, [
        CODE('准备项编码'), NAME('准备项'), R('ptype', '准备项类型', 'bp_prep_type', req=True), T('content', '准备内容 / 标准'),
        EN('auto', '确认方式', PREP_AUTO, default='none'), EN('freq', '确认频率', PREP_FREQ, default='wo'), B('required', '投产前必须完成', default=True),
        R('product', '适用产品', 'material', hint='空 = 全部产品'), R('workshop', '适用车间', 'workshop', list=False), R('line', '适用产线', 'line'),
        R('phase', '适用工艺段', 'bp_phase', list=False), I('seq', '顺序', default=10), B('enabled', '启用', default=True)], order='seq'),
    E('bp_wo_prep', '工单产前准备确认', PM, [
        CODE('确认单号', auto='CQ{d}{n:03}'), R('work_order', '工单', 'work_order', req=True), R('product', '产品', 'material', ro=True), R('line', '产线', 'line', ro=True),
        I('items_n', '准备项数', ro=True, default=0), I('done_n', '已完成', ro=True, default=0), I('open_n', '必须项未完成', ro=True, default=0),
        EN('status', '状态', PREP_ST, default='pending', ro=True), S('confirmed_by', '确认人', ro=True), DT('confirmed_at', '确认时间', ro=True),
        S('waive_note', '豁免说明', ro=True, list=False), T('remark', '备注')],
      children=[('bp_wo_prep_line', 'prep')], actions={'generate': '带出准备项', 'auto_check': '系统检查', 'confirm_all': '全部确认', 'waive': '豁免'}),
    E('bp_wo_prep_line', '准备项确认明细', PM, [
        R('prep', '确认单', 'bp_wo_prep', req=True), I('seq', '顺序'), R('item', '准备项', 'bp_prep_item', req=True), R('ptype', '类型', 'bp_prep_type', ro=True),
        S('content', '准备内容', ro=True), EN('auto', '确认方式', PREP_AUTO, ro=True), B('required', '必须', ro=True), EN('result', '结果', PREP_RES, default='pending'),
        S('detail', '检查说明', ro=True), S('by', '确认人', ro=True), DT('at', '确认时间', ro=True), S('note', '说明')],
      order='seq', menu=False, actions={'ok': '确认完成', 'ng': '未完成', 'na': '不适用'}),

    # ───────────────── 产出品标签 ─────────────────
    E('bp_lb_element', '标签编码元素', LB, [
        CODE('元素编码'), NAME('元素名称'), EN('etype', '元素类型', EL_T, default='field'),
        S('source', '取值字段', hint='如 work_order.code、material.code、line.code、customer.code、plant.code'),
        S('expr', '固定值 / 表达式', hint='固定值直接写；表达式如 {material.code}{line.code}', list=False), B('enabled', '启用', default=True), S('remark', '备注', list=False)],
      order='code'),
    E('bp_lb_convert', '标签元素转换方案', LB, [
        CODE('方案编码'), NAME('方案名称'), R('element', '编码元素', 'bp_lb_element'), B('enabled', '启用', default=True), S('remark', '备注', list=False)],
      children=[('bp_lb_convert_line', 'convert')], order='code'),
    E('bp_lb_convert_line', '转换明细', LB, [
        R('convert', '转换方案', 'bp_lb_convert', req=True), I('seq', '顺序', default=1), S('from_val', '原值', req=True), S('to_val', '替换为', req=True)],
      order='seq', menu=False),
    E('bp_lb_rule', '标签编码规则', LB, [
        CODE('规则编码'), NAME('规则名称'), EN('scope', '使用范围', RULE_SCOPE, default='product'), I('fixed_len', '固定长度', default=0, hint='0 = 不校验长度'),
        S('preview', '预览', ro=True), B('enabled', '启用', default=True), S('remark', '备注', list=False)],
      children=[('bp_lb_rule_seg', 'rule')], order='code', actions={'preview': '预览', 'trial': '试生成'}),
    E('bp_lb_rule_seg', '编码段', LB, [
        R('rule', '编码规则', 'bp_lb_rule', req=True), I('seq', '顺序', default=1), EN('seg', '段类型', SEG, default='fixed'), S('value', '固定字符'),
        R('element', '编码元素', 'bp_lb_element'), R('convert', '转换方案', 'bp_lb_convert', list=False),
        I('cut_start', '截取起始位', list=False, hint='从 1 开始；负数从右数'), I('cut_len', '截取位数', list=False),
        S('date_fmt', '日期格式', hint='YYMMDD / YYYYMMDD / YYWW / YMD（YMD 每位一字符：年末位、月 1-9ABC、日 1-9A-V）'),
        I('serial_len', '流水位数', default=4), EN('radix', '流水进制', RADIX, default='10'), I('serial_start', '起始流水', default=1, list=False),
        I('serial_step', '流水间距', default=1, list=False), B('serial_by_prefix', '按前缀分别计数', default=True, list=False, hint='前面各段拼出的前缀不同就重新从起始流水计数')],
      order='seq', menu=False),
    E('bp_lb_serial', '标签流水号', LB, [R('rule', '编码规则', 'bp_lb_rule'), S('prefix', '前缀分组', search=True), I('cur', '当前流水'), DT('at', '更新时间')],
      internal=True, menu=False),
    E('bp_lb_spcl', '特殊标签类型', LB, [CODE('类型编码'), NAME('类型名称'), B('enabled', '启用', default=True), S('remark', '备注', list=False)], order='code'),
    E('bp_lb_check', '实物标签校验规则', LB, [
        CODE('规则编码'), NAME('规则名称'), S('prefix', '前缀'), S('suffix', '后缀'), I('length', '长度', default=0, hint='0 = 不校验'),
        I('cut_start', '截取起始位', list=False), I('cut_len', '截取位数', list=False), S('cut_value', '截取标准值', list=False, hint='截出来的部分必须等于它；可写 {material.code}'),
        S('regex', '正则表达式', list=False), B('enabled', '启用', default=True)], order='code', actions={'test': '校验测试'}),
    E('bp_lb_type', '生产标签类型', LB, [
        CODE('类型编码'), NAME('类型名称'), EN('use', '用途', LB_USE, default='sn'), R('spcl', '特殊标签类型', 'bp_lb_spcl', list=False),
        EN('gen', '生成方式', GEN_MODE, default='rule'), R('rule', '编码规则', 'bp_lb_rule'), R('pool', '号码池', 'bp_lb_pool', list=False),
        R('check', '校验规则', 'bp_lb_check'), R('template', '标签模板', 'label_template'), I('std_qty', '标准容量', default=1, hint='一个标签对应的数量（箱标 = 每箱数）'),
        B('enabled', '启用', default=True)], order='code'),
    E('bp_lb_pool', '号码池', LB, [
        CODE('号码池编码'), NAME('号码池名称'), R('customer', '客户', 'customer'), I('total', '号码数', ro=True, default=0), I('used', '已分配', ro=True, default=0),
        I('free', '未分配', ro=True, default=0), B('enabled', '启用', default=True), S('remark', '备注', list=False)],
      children=[('bp_lb_pool_no', 'pool')], order='code', actions={'import_nos': '导入号码', 'assign': '按工单分配'}),
    E('bp_lb_pool_no', '号码', LB, [
        R('pool', '号码池', 'bp_lb_pool', req=True), S('no', '号码', req=True, search=True), B('assigned', '已分配', default=False), R('work_order', '工单', 'work_order'),
        S('assigned_by', '分配人'), DT('assigned_at', '分配时间'), S('mac_start', 'MAC 起始', list=False), S('mac_end', 'MAC 结束', list=False)], menu=False, order='id'),
    E('bp_prod_label', '产品标签', LB, [
        R('product', '产品', 'material', req=True), I('seq', '顺序', default=1), EN('use', '用途', LB_USE, default='sn'), R('lb_type', '生产标签类型', 'bp_lb_type', req=True),
        R('rule', '编码规则', 'bp_lb_rule', hint='空 = 用标签类型的'), R('check', '校验规则', 'bp_lb_check', list=False), I('std_qty', '标准容量'),
        R('process', '打印 / 绑定工序', 'process'), R('from_type', '转换前标签类型', 'bp_lb_type', list=False), R('template', '标签模板', 'label_template', list=False),
        B('enabled', '启用', default=True)], order='product'),
    E('bp_cust_label', '客户标签', LB, [
        R('customer', '客户', 'customer', req=True), R('product', '产品', 'material', hint='空 = 该客户的全部产品'), I('seq', '顺序', default=1),
        EN('use', '用途', LB_USE, default='box'), R('lb_type', '生产标签类型', 'bp_lb_type', req=True), R('rule', '编码规则', 'bp_lb_rule'),
        R('check', '校验规则', 'bp_lb_check', list=False), I('std_qty', '标准容量'), R('process', '打印 / 绑定工序', 'process', list=False),
        R('template', '标签模板', 'label_template', list=False), B('enabled', '启用', default=True)], order='customer'),
    E('bp_label', '生产标签台账', LB, [
        S('code', '标签号', req=True, unique=True, search=True), R('lb_type', '生产标签类型', 'bp_lb_type'), EN('use', '用途', LB_USE, default='sn'),
        R('work_order', '工单', 'work_order'), R('product', '产品', 'material'), I('qty', '数量', default=1), EN('status', '状态', LB_ST, default='new', ro=True),
        I('print_n', '打印次数', ro=True, default=0), S('bound', '绑定对象', ro=True, list=False), S('by', '生成人', ro=True, list=False), DT('at', '生成时间', ro=True)],
      order='-id', actions={'print': '打印', 'scrap': '报废'}),
    E('bp_wo_lbtype', '工单标签类型', PM, [
        R('work_order', '工单', 'work_order', req=True), I('seq', '顺序', default=1), EN('use', '用途', LB_USE, default='sn'), R('lb_type', '生产标签类型', 'bp_lb_type', req=True),
        R('rule', '编码规则', 'bp_lb_rule'), R('check', '校验规则', 'bp_lb_check', list=False), I('std_qty', '标准容量'), R('template', '标签模板', 'label_template', list=False),
        EN('source', '来源', YN_SRC, default='manual', ro=True), I('generated', '已生成', ro=True, default=0)], order='work_order', actions={'gen': '生成标签号'}),

    # ───────────────── 原材料标签 ─────────────────
    E('bp_rm_map', '标签字段对照码', LB, [
        CODE('对照编码'), NAME('对照名称'), EN('kind', '对照类型', MAP_KIND, default='supplier'), R('supplier', '供应商', 'supplier'), R('customer', '客户', 'customer', list=False),
        B('enabled', '启用', default=True)], children=[('bp_rm_map_line', 'map')], order='code'),
    E('bp_rm_map_line', '对照明细', LB, [
        R('map', '字段对照码', 'bp_rm_map', req=True), I('seq', '顺序', default=1), S('key', '标识符', req=True, hint='标签上字段前的标识符，如 P、1P、Q、1T、9D'),
        EN('field', '对应字段', RM_FIELD, default='material'), S('date_fmt', '日期格式', list=False, hint='如 YYMMDD、YYWW')], order='seq', menu=False),
    E('bp_rm_qr', '标签二维码规则', LB, [
        CODE('规则编码'), NAME('规则名称'), EN('fmt', '二维码格式', QR_FMT, default='delimited'), S('sep', '分隔符', default=',', hint='分隔符格式用：如 , ; | 或 {GS}'),
        R('map', '字段对照码', 'bp_rm_map', hint='标识符格式用'), R('supplier', '供应商', 'supplier'), S('date_fmt', '日期格式', default='YYYYMMDD', list=False),
        B('gen_lpn', '解析后注册 LPN', default=True), EN('lpn_kind', 'LPN 类型', LPN_KIND, default='detail', list=False), R('lpn_rule', 'LPN 编码规则', 'bp_lb_rule', list=False),
        S('sample', '样例条码', list=False), B('enabled', '启用', default=True)], children=[('bp_rm_qr_seg', 'qr')], order='code', actions={'parse': '解析测试'}),
    E('bp_rm_qr_seg', '二维码字段', LB, [
        R('qr', '二维码规则', 'bp_rm_qr', req=True), I('seq', '顺序', default=1), EN('field', '字段', RM_FIELD, default='material'),
        I('pos', '第几段', hint='分隔符格式：第几段（从 1 开始）'), I('start', '起始位', list=False, hint='定长格式：从 1 开始'), I('length', '长度', list=False)],
      order='seq', menu=False),
    E('bp_lpn', 'LPN 注册', LB, [
        S('lpn', 'LPN', req=True, unique=True, search=True), EN('kind', 'LPN 类型', LPN_KIND, default='detail'), R('material', '物料', 'material'), R('supplier', '供应商', 'supplier'),
        S('sup_part', '供应商物料编码', list=False), R('customer', '客户', 'customer', list=False), S('cust_part', '客户物料编码', list=False),
        R('manufacturer', '制造商', 'manufacturer', list=False), S('mfr_part', '制造商物料编码', list=False), S('origin', '原产国', list=False), D('mfg_date', '生产日期'),
        S('dc', 'D/C', list=False), S('lot', '生产批次', search=True), N('qty', '数量'), N('pack_qty', '最小包装数', list=False), R('box_type', '容器型号', 'box_type', list=False),
        S('po', '采购单号', list=False), S('receipt', '收料单号', list=False), EN('source', '来源', LPN_SRC, default='manual'),
        B('printed', '已打印', ro=True, default=False), I('print_n', '打印次数', ro=True, default=0), S('printed_by', '打印人', ro=True, list=False),
        DT('printed_at', '打印时间', ro=True, list=False), B('used', '已使用', ro=True, default=False), S('used_by', '使用人', ro=True, list=False),
        DT('used_at', '使用时间', ro=True, list=False), EN('status', '状态', LPN_ST, default='new', ro=True), S('raw', '原始条码', list=False)],
      order='-id', actions={'print': '打印', 'use': '登记使用', 'void': '作废'}),

    # ───────────────── 异常维护 ─────────────────
    E('bp_exc_type', '异常类型', AX, [
        CODE('类型编码'), NAME('类型名称'), R('parent', '上级类型', 'bp_exc_type', list=False), EN('category', '安灯类型', ATYPE, default='equipment'),
        EN('mode', '管理方式', EXC_MODE, default='andon'), EN('sign', '签到方式', SIGN, default='click'), I('resp_min', '响应时限 min', default=10),
        I('close_min', '解除时限 min', default=60), R('route', '路由策略', 'andon_route', list=False), R('tpl', '通知模板', 'andon_tpl', list=False),
        B('auto_repair', '自动建维修单', default=False, list=False), B('auto_fai', '解除后要求首检', default=False, list=False), B('enabled', '启用', default=True)],
      children=[('bp_exc_notify', 'etype')], order='code'),
    E('bp_exc_notify', '通知配置', AX, [
        R('etype', '异常类型', 'bp_exc_type', req=True), I('seq', '顺序', default=1), EN('stage', '节点', STAGE, default='trigger'), R('channel', '消息通道', 'msg_channel'),
        R('group', '联系组', 'contact_group'), S('roles', '接收角色', hint='如 leader,maint'), R('tpl', '消息模板', 'msg_template', list=False)], order='seq', menu=False),
    E('bp_exc_info', '异常信息', AX, [
        CODE('异常编码'), NAME('异常名称'), R('etype', '异常类型', 'bp_exc_type', req=True), EN('source', '来源', EXC_SRC, default='manual'),
        I('level', '初始层级', default=1), EN('auto_on', '自动生成通知单', AUTO_ON, default='none', list=False), B('enabled', '启用', default=True)], order='code'),
    E('bp_notice_doc', '消息通知单', AX, [
        CODE('通知单号', auto='TZ{d}{n:03}'), R('exc_info', '异常信息', 'bp_exc_info'), I('level', '层级', default=1), S('title', '标题', req=True, search=True), T('content', '内容'),
        R('work_order', '工单', 'work_order', list=False), R('workshop', '车间', 'workshop', list=False), R('line', '产线', 'line'), S('station', '工位', list=False),
        R('equipment', '设备', 'equipment', list=False), R('material', '物料', 'material', list=False), R('process', '工序', 'process', list=False),
        S('ref_type', '来源单据类型', list=False), S('ref_code', '来源单据号'), R('channel', '消息通道', 'msg_channel'), R('group', '联系组', 'contact_group'),
        S('roles', '接收角色'), S('users', '接收账号', list=False, hint='逗号分隔'), EN('status', '状态', NOTICE_ST, default='draft', ro=True),
        I('sent_n', '发送条数', ro=True, default=0), S('sent_by', '发送人', ro=True, list=False), DT('sent_at', '发送时间', ro=True), T('result', '发送结果', ro=True)],
      actions={'send': '发送'}),
    E('bp_watch', '手表信息', AX, [
        S('imei', '手表 IMEI', req=True, unique=True, search=True), NAME('手表名称'), S('brand', '品牌', list=False), S('firmware', '固件版本', list=False),
        S('sim', 'SIM 卡号', list=False), R('employee', '佩戴人', 'employee'), R('channel', '推送通道', 'msg_channel', hint='手表网关的 Webhook 通道'),
        EN('status', '状态', {'online': '在线', 'offline': '离线'}, default='offline', ro=True), N('battery', '电量 %', ro=True), DT('last_online', '最后在线', ro=True),
        B('enabled', '启用', default=True)], order='imei', actions={'test': '测试推送'}),

    # ───────────────── 策略维护 ─────────────────
    E('bp_phase', '工艺段', MS, [
        CODE('工艺段编码'), NAME('工艺段名称'), EN('ptype', '工艺段类别', PHASE_T, default='process'), EN('res', '排产资源类型', RES_T, default='line'),
        R('lb_type', '默认生产标签类型', 'bp_lb_type', list=False), I('sort', '排序', default=0), B('enabled', '启用', default=True), S('remark', '备注', list=False)],
      order='sort'),
    E('bp_phase_param', '工艺段策略', MS, [
        R('phase', '工艺段', 'bp_phase', req=True), S('key', '策略键', req=True, search=True), S('name', '策略名称', search=True), EN('cls', '策略分类', PRM_CLS, default='prod'),
        EN('ctype', '值类型', PRM_T, default='switch'), S('value', '本工艺段取值', hint='空 = 沿用组织策略'), S('org_value', '组织策略取值', ro=True), J('options', '可选值'),
        T('remark', '说明'), B('enabled', '启用', default=True)], order='phase'),

    # ───────────────── 工艺维护扩展 ─────────────────
    E('bp_route_assign', '产品指定工艺路线', MS, [
        CODE('指定编码', auto='ZD{n:04}'), R('product', '产品', 'material', req=True), R('route', '工艺路线', 'route', req=True), R('workshop', '车间', 'workshop'),
        R('line', '产线', 'line'), S('bom_ver', 'BOM 版本', list=False), B('is_default', '默认', default=True), B('enabled', '启用', default=True), S('remark', '备注', list=False)],
      order='product'),
    E('bp_proc_station', '工序工位', MS, [
        R('process', '工序', 'process', req=True), R('workstation', '工位', 'workstation', req=True), I('priority', '优先级', default=1, hint='数字小的优先'),
        B('enabled', '启用', default=True)], order='process'),
    E('bp_route_post', '工艺工序岗位', MS, [
        R('route', '工艺路线', 'route', req=True), I('seq', '顺序', default=10), R('process', '工序', 'process', req=True), R('post', '岗位', 'job_post', req=True),
        R('grade', '职等', 'bp_grade'), I('headcount', '人数', default=1)], order='route'),
    E('bp_op_post', '产品工序岗位', MS, [
        R('product', '产品', 'material', req=True), R('route', '工艺路线', 'route'), I('seq', '顺序', default=10), R('process', '工序', 'process', req=True),
        R('post', '岗位', 'job_post', req=True), R('grade', '职等', 'bp_grade'), I('headcount', '人数', default=1), B('enabled', '启用', default=True)], order='product'),
    E('bp_op_tool', '产品工序工装', MS, [
        R('product', '产品', 'material', req=True), R('route', '工艺路线', 'route'), I('seq', '顺序', default=10), R('process', '工序', 'process', req=True),
        R('tooling_type', '工装型号', 'tooling_type', req=True), B('main', '主工装', default=True), R('main_type', '替代的主工装', 'tooling_type', list=False),
        N('qty', '用量', default=1), N('per_qty', '产品基数', default=1, list=False), B('enabled', '启用', default=True)], order='product'),
    E('bp_op_mat', '产品工序物料', MS, [
        R('product', '产品', 'material', req=True), R('route', '工艺路线', 'route'), I('seq', '顺序', default=10), R('process', '工序', 'process', req=True),
        R('material', '物料', 'material', req=True), B('main', '主料', default=True), R('main_material', '替代的主料', 'material', list=False), N('qty', '用量', default=1),
        N('per_qty', '产品基数', default=1), S('point', '点位 / 安装位置', list=False), B('enabled', '启用', default=True)], order='product'),
    E('bp_param_def', '工艺自定义参数', MS, [
        CODE('参数编码'), NAME('参数名称'), T('desc', '参数说明'), EN('dtype', '参数类型', PARAM_T, default='number'), S('std', '参数标准'), S('unit', '单位'),
        S('default', '默认值'), S('options', '可选值', list=False, hint='选项类型：逗号分隔'), N('lo', '下限', list=False), N('hi', '上限', list=False),
        B('enabled', '启用', default=True)], order='code'),
    E('bp_wait_area', '待料区', MS, [
        CODE('待料区编码'), NAME('待料区名称'), R('workshop', '车间', 'workshop'), R('line', '产线', 'line'), R('location', '对应库位', 'location', list=False),
        B('enabled', '启用', default=True), S('remark', '备注', list=False)], order='code'),
    E('bp_soft_ver', '产品软件版本', MS, [
        R('product', '产品', 'material', req=True), S('soft_code', '软件编码', req=True, search=True), S('version', '软件版本', req=True), EN('status', '状态', SOFT_ST, default='active'),
        D('valid_from', '生效日期'), D('valid_to', '失效日期', list=False), S('file_name', '软件文件名'), S('path', '文件路径', list=False),
        R('ic', '烧录芯片物料', 'material', list=False), S('drawing', '工程图号', list=False), S('checksum', '校验和'), R('process', '烧录工序', 'process', list=False),
        R('ecn', '变更单', 'ecn', list=False)], order='product'),

    # ───────────────── 生产计划维护扩展（工单） ─────────────────
    E('bp_wo_tool_req', '工单工装需求', PM, [
        R('work_order', '工单', 'work_order', req=True), I('seq', '顺序', default=10), R('process', '工序', 'process'), R('tooling_type', '工装型号', 'tooling_type', req=True),
        B('main', '主工装', default=True), N('qty', '用量', default=1), EN('source', '来源', YN_SRC, default='manual', ro=True), S('remark', '变更说明', list=False)],
      order='work_order'),
    E('bp_wo_post_req', '工单人员需求', PM, [
        R('work_order', '工单', 'work_order', req=True), I('seq', '顺序', default=10), R('process', '工序', 'process'), R('post', '岗位', 'job_post', req=True),
        R('grade', '职等', 'bp_grade'), I('headcount', '人数', default=1), EN('source', '来源', YN_SRC, default='manual', ro=True), S('remark', '变更说明', list=False)],
      order='work_order'),
    E('bp_wo_soft', '工单软件版本', PM, [
        R('work_order', '工单', 'work_order', req=True), S('soft_code', '软件编码', req=True), S('version', '软件版本', req=True), S('file_name', '软件文件名'),
        S('checksum', '校验和'), R('process', '烧录工序', 'process'), EN('source', '来源', YN_SRC, default='manual', ro=True)], order='work_order'),

    # ───────────────── 品质维护 ─────────────────
    E('bp_resp', '责任归属', QM, [
        CODE('责任编码'), NAME('责任归属'), EN('kind', '责任类别', RESP_KIND, default='process'), B('enabled', '启用', default=True), S('remark', '备注', list=False)], order='code'),
    E('bp_insp_loc', '待检位置', QM, [
        CODE('位置编码'), NAME('位置名称'), EN('kind', '检验环节', INSP_STAGE, default='iqc'), R('warehouse', '仓库', 'warehouse'), R('location', '库位', 'location'),
        B('enabled', '启用', default=True)], order='code'),
    E('bp_shelf_life', '保质期方案', QM, [
        CODE('方案编码'), NAME('方案名称'), I('days', '保质期 天', req=True), I('warn_days', '临期预警 天', default=30), I('max_recheck', '最多超期复检次数', default=1),
        B('enabled', '启用', default=True), S('remark', '备注', list=False)], children=[('bp_shelf_life_step', 'plan')], order='code'),
    E('bp_shelf_life_step', '超期复检延长', QM, [
        R('plan', '保质期方案', 'bp_shelf_life', req=True), I('times', '第几次复检', req=True), I('extend_days', '复检合格延长 天', req=True)], order='times', menu=False),
    E('bp_red_card', '红牌', QM, [
        CODE('红牌编号', auto='RP{d}{n:03}'), NAME('红牌名称'), R('material', '物料 / 产品', 'material', req=True), EN('rtype', '锁定方式', RC_TYPE, default='lot'),
        S('reason', '原因', req=True), EN('status', '状态', RC_ST, default='draft', ro=True), I('locked_n', '锁定数', ro=True, default=0),
        S('enabled_by', '启用人', ro=True, list=False), DT('enabled_at', '启用时间', ro=True), S('released_by', '解除人', ro=True, list=False),
        DT('released_at', '解除时间', ro=True, list=False), S('release_note', '解除说明', ro=True, list=False)],
      children=[('bp_red_card_item', 'card')], actions={'activate': '启用', 'release': '解除'}),
    E('bp_red_card_item', '红牌范围', QM, [
        R('card', '红牌', 'bp_red_card', req=True), EN('kind', '类型', {'lot': '批次', 'sn': '序列号'}, default='lot'), S('value', '批次 / 序列号', req=True, search=True),
        R('process', '锁定工序', 'process', list=False), EN('state', '状态', RC_ITEM, default='pending', ro=True), R('hold', '批次冻结单', 'lot_hold', ro=True, list=False),
        S('prev', '原状态', ro=True, list=False), S('by', '放行人', ro=True, list=False), DT('at', '放行时间', ro=True, list=False)],
      menu=False, order='id', actions={'pass_one': '放行'}),

    E('bp_stock_qc', '在库品质确认', QM, [
        CODE('确认单号', auto='ZK{d}{n:03}'), R('material', '物料', 'material', req=True), S('lot', '批次', req=True, search=True), R('warehouse', '仓库', 'warehouse'),
        N('qty', '数量'), EN('reason', '原因', {'recheck': '到期复检', 'expired': '超期复检', 'suspect': '质量怀疑', 'return': '退料'}, default='recheck'),
        I('times', '第几次复检', default=1, list=False), EN('status', '状态', {'draft': '制单中', 'inspecting': '检验中', 'ok': '合格放行', 'extended': '合格并延期',
                                                                     'ng': '不合格'}, default='draft', ro=True),
        R('insp_record', '检验单', 'insp_record', ro=True), R('hold', '批次冻结单', 'lot_hold', ro=True, list=False), D('new_expiry', '延期后效期', ro=True),
        R('ncr', '不合格品', 'ncr', ro=True, list=False), S('sent_by', '送检人', ro=True, list=False), DT('sent_at', '送检时间', ro=True, list=False),
        S('confirmed_by', '确认人', ro=True, list=False), DT('confirmed_at', '确认时间', ro=True), T('remark', '备注')],
      actions={'send': '送检', 'confirm': '品质确认'}),

    # ───────────────── 统计过程控制（基础数据） ─────────────────
    E('bp_spc_spec', 'SPC 规格限', QM, [
        EN('scope', '维度', {'material': '物料规格限', 'item': '项目规格限'}, default='material'), S('char', '特性代码', req=True, search=True, hint='与检验项目的特性代码一致，如 BORE_DIA'),
        S('item_name', '检验项目'), R('material', '物料 / 产品', 'material'), R('process', '工序', 'process'), R('equipment', '设备', 'equipment', list=False),
        EN('spec_type', '规格类型', SPEC_T, default='two'), N('usl', '上限 USL'), N('sl', '中心 SL'), N('lsl', '下限 LSL'), S('unit', '单位', list=False),
        I('n', '子组容量', default=5), I('groups', '总组数', default=25, list=False), S('rules', '判异规则', list=False, hint='规则编码，逗号分隔；空 = 全部启用的规则'),
        B('fixed_cl', '启用标准控制限', default=False, list=False), N('x_ucl', 'UCL（均值）', list=False), N('x_cl', 'CL（均值）', list=False), N('x_lcl', 'LCL（均值）', list=False),
        N('r_ucl', 'UCL（极差）', list=False), N('r_cl', 'CL（极差）', list=False), N('r_lcl', 'LCL（极差）', list=False),
        B('auto_ncr', '超规格自动登记不合格品', default=False, list=False), B('enabled', '启用', default=True)], order='char', actions={'calc_cl': '按样本计算控制限'}),
    E('bp_spc_rule', '判异规则', QM, [
        CODE('规则编码'), NAME('规则名称'), EN('tpl', '规则模板', SPC_TPL, req=True), EN('data', '适用图', SPC_DATA, default='x'), I('n', '参数 n'), I('m', '参数 m', list=False),
        N('k', '参数 k', list=False), B('enabled', '启用', default=True)], order='code'),
    E('bp_spc_coef', '控制图系数', QM, [
        I('n', '子组容量', req=True, unique=True), N('a2', 'A2'), N('d2', 'd2'), N('d3', 'D3'), N('d4', 'D4'), N('a3', 'A3'), N('c4', 'c4'), N('b3', 'B3'), N('b4', 'B4'),
        N('a2m', 'Ã2'), N('e2', 'E2')], order='n'),
    E('bp_spc_sample', 'SPC 样本', QM, [
        CODE('样本编号', auto='SP{d}{n:04}'), EN('kind', '样本类型', {'var': '计量型', 'attr': '计数型'}, default='var'), R('spec', '规格限', 'bp_spc_spec'),
        S('char', '特性代码', search=True), R('material', '物料 / 产品', 'material'), R('process', '工序', 'process', list=False), R('equipment', '设备', 'equipment', list=False),
        R('work_order', '工单', 'work_order', list=False), DT('time', '采样时间'), S('values', '测量值', hint='计量型：逗号分隔的一组测量值'), I('n', '样本数', hint='计数型填写检查数'),
        I('ng', '不合格数', hint='计数型填写'), N('mean', '均值', ro=True), N('range', '极差', ro=True), N('sd', '标准差', ro=True, list=False), N('p', '不良率', ro=True, list=False),
        B('out_spec', '超规格', ro=True, default=False), B('ooc', '判异', ro=True, default=False), S('ooc_rules', '触发规则', ro=True), R('ncr', '不合格品', 'ncr', ro=True, list=False)],
      order='-time'),

    # ───────────────── 人员 / 物料 / 供需 ─────────────────
    E('bp_grade', '职等', MS, [
        CODE('职等编码'), NAME('职等名称'), I('level', '职等等级', default=1, hint='数字越大级别越高'), T('desc', '说明'), B('enabled', '启用', default=True)], order='level'),
    E('bp_spec', '包装规格', MS, [CODE('规格编码'), NAME('规格名称'), B('enabled', '启用', default=True), S('remark', '备注', list=False)],
      children=[('bp_spec_line', 'spec')], order='code'),
    E('bp_spec_line', '规格明细', MS, [
        R('spec', '包装规格', 'bp_spec', req=True), S('unit', '规格单位', req=True, hint='如 盘、卷、箱、托'), N('pack_qty', '标准包装数', req=True), N('store_limit', '存储上限', list=False),
        B('is_default', '默认', default=False)], menu=False, order='id'),
    E('bp_sku_type', 'SKU 类型', MS, [
        CODE('类型编码'), NAME('类型名称'), EN('special', '特殊分类', SKU_SPCL, default='none'), EN('source', '取值来源', {'manual': '手工', 'receipt': '来料登记'}, default='manual'),
        B('enabled', '启用', default=True)], children=[('bp_sku_value', 'stype')], order='code'),
    E('bp_sku_value', '类型值', MS, [R('stype', 'SKU 类型', 'bp_sku_type', req=True), S('value', '值', req=True), S('name', '说明'), B('enabled', '启用', default=True)],
      menu=False, order='id'),
    E('bp_sku', '物料 SKU', MS, [
        S('code', 'SKU 编码', req=True, unique=True, search=True), NAME('SKU 名称'), R('material', '物料', 'material', req=True), B('is_default', '默认 SKU', default=False),
        B('enabled', '启用', default=True)], children=[('bp_sku_attr', 'sku')], order='material'),
    E('bp_sku_attr', 'SKU 属性', MS, [R('sku', '物料 SKU', 'bp_sku', req=True), R('stype', 'SKU 类型', 'bp_sku_type', req=True), S('value', '类型值', req=True)],
      menu=False, order='id'),
    E('bp_nomerge', '不合并物料', MS, [R('material', '物料', 'material', req=True), S('reason', '原因'), B('enabled', '启用', default=True)], order='material'),
    E('bp_urgent', '加急物料', MS, [
        CODE('加急单号', auto='JJ{d}{n:03}'), R('material', '物料', 'material', req=True), S('po', '采购单号'), D('need_by', '需求日期'),
        EN('status', '状态', {'open': '加急中', 'closed': '已关闭'}, default='open', ro=True), S('reason', '原因'), S('by', '提出人', list=False)], actions={'close': '关闭'}),
    E('bp_rack', '货架', '仓储物流', [
        CODE('货架编码'), NAME('货架名称'), R('warehouse', '仓库', 'warehouse', req=True), R('area', '库区', 'storage_area'),
        EN('rtype', '货架类型', {'pallet': '托盘货架', 'shelf': '层板货架', 'flow': '流利架', 'smart': '智能料架', 'other': '其他'}, default='shelf'),
        I('layers', '层数', default=1), I('cols', '列数', default=1), I('locs_n', '库位数', ro=True, default=0), B('enabled', '启用', default=True),
        S('remark', '备注', list=False)], order='code', actions={'gen_locs': '生成库位'}),
    E('bp_dev_group', '通用设备组', '设备管理', [
        CODE('设备组编码'), NAME('设备组名称'), R('line', '产线', 'line'), I('members_n', '设备数', ro=True, default=0), B('enabled', '启用', default=True),
        S('remark', '备注', list=False)], children=[('bp_dev_group_item', 'group')], order='code'),
    E('bp_dev_group_item', '设备组成员', '设备管理', [R('group', '设备组', 'bp_dev_group', req=True), R('equipment', '设备', 'equipment', req=True)],
      menu=False, order='id'),
    E('bp_carrier', '承运商', MS, [
        CODE('承运商编码'), NAME('承运商名称'), S('contact', '联系人'), S('phone', '电话'), S('tracking_url', '运单查询网址', list=False, hint='{no} 代表运单号'),
        B('enabled', '启用', default=True), S('remark', '备注', list=False)], order='code'),
    E('bp_dn_loc', '送货预约地点', MS, [
        CODE('地点编码'), NAME('地点名称'), S('address', '送货地址'), R('warehouse', '收货仓库', 'warehouse'), S('dock', '月台 / 卸货口'), S('hours', '收货时间', hint='如 08:00-17:00'),
        B('enabled', '启用', default=True), S('remark', '备注', list=False)], order='code'),
]

# 状态流转（动作 → 允许的当前状态）；接口直接调也按它拦（bp/__init__.py _guard），/api/meta 给出 lifecycle 让通用页面按状态显示按钮
LIFECYCLE = {
    'bp_wo_prep': ('status', {'generate': ['pending', 'partial'], 'auto_check': ['pending', 'partial'], 'confirm_all': ['pending', 'partial'],
                              'waive': ['pending', 'partial']}),
    'bp_red_card': ('status', {'activate': ['draft'], 'release': ['active']}),
    'bp_red_card_item': ('state', {'pass_one': ['locked']}),
    'bp_notice_doc': ('status', {'send': ['draft', 'partial', 'failed']}),
    'bp_urgent': ('status', {'close': ['open']}),
    'bp_stock_qc': ('status', {'send': ['draft'], 'confirm': ['inspecting']}),
    'bp_lpn': ('status', {'use': ['new'], 'void': ['new'], 'print': ['new']}),
    'bp_label': ('status', {'print': ['new', 'printed'], 'scrap': ['new', 'printed']}),
}
# 动作的参数表单
ACTION_FORMS = {
    'bp_wo_prep.waive': [{'name': 'note', 'label': '豁免理由'}],
    'bp_wo_prep_line.ng': [{'name': 'note', 'label': '说明'}],
    'bp_wo_prep_line.na': [{'name': 'note', 'label': '说明'}],
    'bp_lb_rule.trial': [{'name': 'qty', 'label': '生成个数', 'default': '3'}, {'name': 'work_order', 'label': '按工单取值', 't': 'ref', 'ref': 'work_order'}],
    'bp_lb_check.test': [{'name': 'value', 'label': '要校验的标签内容'}, {'name': 'material', 'label': '物料（截取标准值用）', 't': 'ref', 'ref': 'material'}],
    'bp_lb_pool.import_nos': [{'name': 'nos', 'label': '号码（一行一个）', 't': 'text'}, {'name': 'prefix', 'label': '或：前缀'}, {'name': 'start', 'label': '起始号'},
                              {'name': 'count', 'label': '个数'}, {'name': 'width', 'label': '数字位数', 'default': '6'}],
    'bp_lb_pool.assign': [{'name': 'work_order', 'label': '工单', 't': 'ref', 'ref': 'work_order'}, {'name': 'qty', 'label': '分配个数'}],
    'bp_wo_lbtype.gen': [{'name': 'qty', 'label': '生成个数（空 = 按工单数量 ÷ 标准容量）'}],
    'bp_rm_qr.parse': [{'name': 'raw', 'label': '条码内容（空 = 用样例）'}, {'name': 'register', 'label': '解析后注册 LPN', 't': 'enum', 'enum': {'0': '否', '1': '是'}, 'default': '0'}],
    'bp_lpn.use': [{'name': 'note', 'label': '用途 / 工单'}],
    'bp_red_card.release': [{'name': 'note', 'label': '解除说明'}],
    'bp_label.scrap': [{'name': 'note', 'label': '报废原因'}],
}


def extend(entities: list):
    by = {e.name: e for e in entities}
    entities.extend(ENTITIES_BP)

    def add(ent, *fields):
        have = {f.name for f in by[ent].fields}
        by[ent].fields.extend(f for f in fields if f.name not in have)
    add('work_order', DT('started_at', _tr('投产时间'), ro=True, list=False), EN('bp_prep', _tr('产前准备'), PREP_ST, ro=True, list=False))
    by['work_order'].actions.update({'start': _tr('投产'), 'bp_reqs': _tr('带出工单需求'), 'fqc': _tr('生产入库送检'), 'to_prod_in': _tr('生成生产入库单')})
    add('process', R('bp_phase', _tr('工艺段'), 'bp_phase', list=False))
    add('material', R('bp_spec', _tr('包装规格方案'), 'bp_spec', list=False), R('bp_shelf', _tr('保质期方案'), 'bp_shelf_life', list=False))
    add('employee', R('bp_grade', _tr('职等'), 'bp_grade', list=False))
    add('ncr', R('bp_resp', _tr('责任归属'), 'bp_resp', list=False))
    add('andon', R('bp_etype', _tr('异常类型'), 'bp_exc_type', list=False), R('bp_einfo', _tr('异常信息'), 'bp_exc_info', list=False),
        I('bp_level', _tr('层级'), default=1, ro=True, list=False), DT('pre_closed_at', _tr('预解除时间'), ro=True, list=False))
    st = next(f for f in by['andon'].fields if f.name == 'status')
    if 'pre_closed' not in st.enum:          # 预解除：处理人说已处理，等发起人确认后解除（退回 = 回到处理中）
        st.enum = {k: v for k, v in st.enum.items() if k != 'closed'} | {'pre_closed': _tr('预解除'), 'closed': st.enum.get('closed')}
    by['andon'].actions['pre_close'] = _tr('预解除')
    by['andon'].actions['reopen'] = _tr('退回')
    add('op_pause', B('confirmed', _tr('已确认'), ro=True, default=False), S('confirmed_by', _tr('确认人'), ro=True, list=False),
        DT('confirmed_at', _tr('确认时间'), ro=True, list=False))
    by['op_pause'].actions['confirm'] = _tr('确认')
