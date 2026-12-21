"""设备运维与健康（EAM / PHM / 物联网 FastBee）的实体。schema.py 在建表之前调用 extend(ENTITIES)：把这里的实体加进去，
并给已有实体补字段（设备台账、设备模型、班组、备件、备件出入库、模具、点检保养计划 / 记录、维修工单、费率）。

一期（ENTITIES_EAM_P1）：基础设置、点检 / 巡检 / 保养（模板、检查项、巡检点 / 路线、计划、工单逐项结果、整改）、故障申报、领用申请、
工装模具领还与寿命策略、安全作业、资产管理、物联网（FastBee 镜像与映射）、评估规则（测点告警）。
二期（ENTITIES_EAM_P2，schema_eam_ext 末尾）：PHM（特征、算法、预测模型 / 实例 / 结果、健康、诊断案例、维护建议、故障模式、关键度、组态）。
代码在 smartmom/eam_ext；迁移 v0720（一期）、v0721（二期）。
"""
from .i18n import _tr
from .schema import B, CODE, D, DT, E, EN, I, J, N, NAME, R, S, T  # noqa: F401  （schema 正在初始化：这里只取它已定义的辅助函数）

# 模块（中文名 → 权限键）：perms.MODULE_KEYS 合并这张表
MODULES = {'设备运维': 'eam', '安全作业': 'safety', '资产管理': 'asset', '设备健康': 'phm', '物联网': 'iot'}

# 默认角色在这些模块里的写权限（perms.DEFAULT_ROLES 合并；迁移 v0720 给已有库的内置角色补上）。所有人仍有 *.read。
ROLE_GRANTS = {
    'maint': ['eam.*', 'safety.*', 'phm.*', 'iot.*', 'asset.asset_transfer.*'],
    'leader': ['eam.fault_report.*', 'eam.spare_request.*', 'eam.rectification.*', 'eam.check_result.*', 'eam.tooling_txn.*', 'safety.hazard.*',
               'safety.work_permit.*', 'safety.loto.*', 'safety.safety_incident.create', 'iot.iot_device.invoke'],
    'operator': ['eam.fault_report.create', 'eam.spare_request.create', 'eam.check_result.*', 'eam.rectification.start', 'eam.rectification.submit',
                 'safety.hazard.create', 'safety.safety_incident.create', 'iot.iot_device.invoke'],      # 下发指令另受指令权限（设备 + 指令 + 账号 + 次数）约束
    'qc': ['safety.hazard.*'],
    'warehouse': ['eam.spare_request.issue', 'eam.tooling_txn.*', 'asset.*'],
    'engineer': ['eam.*', 'phm.*', 'iot.*'],
}

KIND = {'spot': '点检', 'patrol': '巡检', 'maint': '保养'}
ST = {'active': '启用', 'disabled': '停用'}
GRADE = {'A': 'A类-关键设备', 'B': 'B类-主要设备', 'C': 'C类-通用设备'}
SAFETY_LV = {'normal': '普通设备', 'important': '重要设备', 'high': '高(特种设备)'}
DTYPE = {'number': '数字输入', 'judge': '判断型', 'single': '单选型', 'multi': '多选型', 'text': '文本输入', 'photo': '拍照', 'remark': '备注'}
ABN_ACT = {'none': '无', 'rectify': '生成整改', 'repair': '转维修申请', 'notify': '通知负责人'}
MAINT_LV = {'l1': '一级保养', 'l2': '二级保养', 'l3': '三级保养'}
FREQ = {'shift': '每班次', 'daily': '每日', 'weekly': '每周', 'monthly': '每月', 'cycle': '按周期天数'}
PLAN_ST = {'active': '启用', 'disabled': '停用', 'expired': '已到期'}
ORDER_ST = {'pending': '待执行', 'doing': '执行中', 'review': '待复核', 'overdue': '已逾期', 'closed': '已关闭', 'void': '已作废', 'cancelled': '已取消'}
ORDER_SRC = {'plan': '计划生成', 'manual': '人工创建', 'makeup': '补录记录', 'abnormal': '异常转入', 'predict': '预测性维护转保养', 'suggestion': '维护建议'}
REC_ST = {'normal': '正常归档', 'open': '异常待闭环', 'closed': '异常已闭环'}
RECT_ST = {'pending': '待整改', 'doing': '整改中', 'review': '待复核', 'overdue': '已逾期', 'closed': '已关闭', 'void': '已作废', 'cancelled': '已取消'}
SEVERITY = {'urgent': '紧急', 'important': '重要', 'normal': '一般', 'minor': '轻微'}
FR_SRC = {'manual': '人工报修', 'spot': '点检报障', 'patrol': '巡检报障', 'maint': '保养报障', 'andon': 'MES 安灯', 'alarm': '设备报警', 'phm': 'PHM 建议'}
FR_ST = {'pending': '待处理', 'converted': '已转维修工单', 'closed': '已关闭', 'rejected': '已驳回'}
APPROVAL = {'pending': '待审批', 'approved': '已通过', 'rejected': '已驳回'}
PRIORITY = {'urgent': '紧急', 'important': '重要', 'normal': '普通'}
LIFE_UNIT = {'shots': '模次', 'pieces': '件', 'hours': '小时', 'days': '天'}

# 状态机（spec hook 给 /api/meta 加 lifecycle：前端按状态显示动作按钮）：实体 → (状态字段, {动作: [可执行的状态]})
LIFECYCLE: dict = {}
# 动作参数（spec hook 给 /api/meta 加 action_forms：前端弹框填写）：实体 → {动作: [{name, label, t, ref, enum, default}]}
ACTION_FORMS: dict = {}


def _lc(entity, field='status', **acts):
    LIFECYCLE[entity] = (field, acts)


def _af(entity, action, *fields):
    ACTION_FORMS.setdefault(entity, {})[action] = list(fields)


def _f(name, label, t='str', **k):
    return {'name': name, 'label': label, 't': t, **k}


ENTITIES_EAM_P1 = [
    # ───────────── 基础设置 ─────────────
    E('equip_category', '设备分类', '设备运维', [
        CODE('分类编码', auto='EC{n:03}'), NAME('分类名称'), R('parent', '上级分类', 'equip_category'), B('active', '是否启用', default=True),
        I('sort', '排序', default=0, list=False), S('remark', '备注')], order='code'),
    E('manufacturer', '厂家信息', '设备运维', [
        CODE('厂家编码', auto='MF{n:03}'), NAME('厂家名称'), S('service_phone', '售后电话'), S('website', '官网地址'), S('contact', '联系人'),
        S('phone', '联系电话'), S('title', '职位'), S('email', '联系邮箱'), S('address', '厂家地址', list=False), R('supplier', '对应供应商', 'supplier', list=False),
        EN('status', '状态', ST, default='active')], order='code'),
    E('fault_code', '故障代码', '设备运维', [
        CODE('代码'), NAME('名称'), EN('level', '层级', {'symptom': '现象', 'cause': '原因', 'action': '措施'}, default='symptom'),
        R('parent', '上级代码', 'fault_code'), R('category', '适用设备分类', 'equip_category'), S('desc', '说明'), EN('status', '状态', ST, default='active', ro=True)],
      actions={'enable': '启用', 'disable': '停用'}, order='code'),
    E('check_category', '项目类别', '设备运维', [
        CODE('类别编码', auto='CC{n:03}'), NAME('类别名称'), B('for_spot', '适用点检项', default=True), B('for_patrol', '适用巡检项'), B('for_maint', '适用保养标准项'),
        B('active', '是否启用', default=True), S('remark', '备注')], order='code'),
    E('spare_type', '备件类型', '设备运维', [
        CODE('类型编码', auto='ST{n:03}'), NAME('备件类型名称'), R('parent', '上级类型', 'spare_type'), EN('status', '状态', ST, default='active'), S('remark', '备注')],
      order='code'),
    E('tooling_category', '模具分类', '设备运维', [
        CODE('分类编码'), NAME('分类名称'), R('parent', '上级分类', 'tooling_category'),
        EN('scope', '适用范围', {'mold': '模具', 'fixture': '工装夹具', 'gauge': '检具', 'all': '全部'}, default='mold'),
        S('code_rule', '编码规则', hint='新建模具时的编号前缀，如 DC-'), I('types', '关联类型数', ro=True, default=0), EN('status', '状态', ST, default='active')], order='code'),
    E('tooling_policy', '工装模具寿命策略', '设备运维', [
        CODE('策略编码'), NAME('策略名称'), EN('kind', '对象', {'mold': '模具', 'fixture': '工装夹具'}, default='mold'),
        R('cond_category', '适用分类', 'tooling_category', list=False), R('cond_type', '适用类型', 'tooling_type', list=False),
        EN('cond_owner', '适用权属', {'any': '全部', 'self': '本方', 'customer': '客户'}, default='any', list=False), S('cond_text', '适用条件', ro=True),
        I('priority', '优先级', default=10, hint='数字小的先匹配'), N('watch_pct', '关注 %', default=70), N('yellow_pct', '黄警 %', default=85), N('red_pct', '红警 %', default=95),
        I('remain_threshold', '剩余模次阈值'), I('prep_days', '备模周期(天)'), I('check_days', '点检周期(天)'),
        EN('over_life', '超寿命处理', {'block': '禁止领用', 'notify': '通知后可用', 'allow': '允许继续'}, default='notify'),
        EN('status', '状态', ST, default='active')], order='priority'),
    E('ppe_requirement', '防护要求', '设备运维', [
        CODE('要求编码', auto='PPE{n:03}'), NAME('防护要求名称'), B('for_spot', '点检'), B('for_patrol', '巡检'), B('for_maint', '保养'),
        S('ppe', 'PPE要求', req=True, hint='逗号分隔，如 安全帽,护目镜,绝缘手套'), EN('status', '状态', ST, default='active'), S('remark', '备注', list=False)], order='code'),
    E('env_requirement', '环境要求', '设备运维', [
        CODE('环境要求编码', auto='ENV{n:03}'), NAME('环境要求名称'), B('for_spot', '点检'), B('for_patrol', '巡检'), B('for_maint', '保养'),
        T('standard', '环境要求标准', req=True), EN('status', '状态', ST, default='active'), S('remark', '备注', list=False)], order='code'),
    E('safety_note', '注意事项', '设备运维', [
        CODE('注意事项编码', auto='NT{n:03}'), S('ident', '标识编码', req=True), NAME('注意事项名称'), B('for_spot', '点检'), B('for_patrol', '巡检'), B('for_maint', '保养'),
        T('content', '注意事项内容', req=True), EN('status', '状态', ST, default='active'), S('remark', '备注', list=False)], order='code'),
    E('disposal_reason', '处置原因码', '设备运维', [
        EN('category', '类别', {'false_alarm': '误报', 'close': '关闭', 'reject': '驳回', 'ignore': '忽略'}, default='close'), CODE('代码'), NAME('名称'), S('desc', '说明'),
        S('scenes', '引用场景', hint='alarm 告警 / case 诊断案例 / suggestion 维护建议 / prediction 预测结果，逗号分隔'), EN('status', '状态', ST, default='active')],
      order='code'),
    # 设备 BOM（结构模板）：设备模型的标准部件结构；发布后实例化到每台设备（设备结构实例）
    E('equip_bom', '设备 BOM', '设备运维', [
        CODE('BOM 模板编码', auto='EB{n:03}'), NAME('BOM 模板名称'), R('template', '设备模型', 'device_template'), R('category', '设备分类', 'equip_category'),
        S('version', '版本', default='V1'), D('effective', '生效日期'), I('parts', '部件数', ro=True, default=0), I('key_parts', '关键部件', ro=True, default=0),
        I('instances', '已实例化设备', ro=True, default=0), EN('status', '版本状态', {'draft': '草稿', 'published': '已发布', 'obsolete': '已作废'}, default='draft', ro=True),
        T('remark', '说明')],
      children=[('equip_bom_line', 'bom')], actions={'publish': '发布', 'revise': '修订为新版本', 'instantiate': '实例化到设备', 'obsolete': '作废', 'ai_parts': 'AI 生成部件'}),
    E('equip_bom_line', '设备 BOM 部件', '设备运维', [
        R('bom', 'BOM 模板', 'equip_bom', req=True), I('seq', '序号'), S('part_code', '部件编码', req=True), S('part_name', '部件名称', req=True),
        S('parent_code', '上级部件编码', hint='空 = 顶层部件'), S('part_type', '部件类别', hint='如 主轴、液压、电气、传动'), N('qty', '数量', default=1), S('unit', '单位', default='件'),
        R('spare', '对应备件', 'spare_part'), B('key', '关键部件'), N('life_hours', '设计寿命 h'), S('remark', '备注', list=False)], order='seq', menu=False),
    E('equip_struct', '设备结构实例', '设备运维', [
        CODE('实例 BOM 编码', auto='EBI{n:04}'), R('equipment', '设备', 'equipment', req=True), R('template', '设备模型', 'device_template'), R('bom', '来源模板', 'equip_bom'),
        S('bom_version', '模板版本', ro=True), I('parts', '部件数', ro=True, default=0), I('key_parts', '关键部件', ro=True, default=0),
        EN('status', '状态', {'active': '有效', 'outdated': '模板有新版本', 'retired': '已停用'}, default='active', ro=True), DT('instantiated_at', '实例化时间', ro=True),
        T('diff', '最近同步差异', ro=True)],
      children=[('equip_struct_line', 'struct')], actions={'sync': '同步'}),
    E('equip_struct_line', '设备结构部件', '设备运维', [
        R('struct', '结构实例', 'equip_struct', req=True), I('seq', '序号'), S('part_code', '部件编码', req=True), S('part_name', '部件名称'), S('parent_code', '上级部件编码'),
        S('part_type', '部件类别'), N('qty', '数量', default=1), R('spare', '对应备件', 'spare_part'), B('key', '关键部件'), N('life_hours', '设计寿命 h'),
        N('run_hours', '已运行 h', default=0), D('installed_on', '安装日期'), S('serial', '序列号', list=False),
        EN('status', '状态', {'ok': '正常', 'warn': '临近寿命', 'replace': '待更换', 'removed': '模板已删除'}, default='ok')], order='seq', menu=False),

    # ───────────── 点检 / 巡检 / 保养 ─────────────
    E('check_item', '检查项', '设备运维', [
        CODE('编码', auto='CI{n:04}'), NAME('名称'), EN('kind', '适用', KIND, default='spot'), R('category', '类别', 'check_category'),
        EN('dtype', '数据类型', DTYPE, default='judge'), S('unit', '单位'), N('lo', '下限'), N('hi', '上限'), S('std', '标准值 / 正常结果', hint='判断型填“正常”的写法，如 是、正常'),
        S('options', '选项', hint='单选 / 多选：逗号分隔'), S('normal_opts', '正常选项', hint='单选 / 多选里算正常的选项，逗号分隔'), S('rule_text', '规则摘要', ro=True),
        EN('abn_action', '异常动作', ABN_ACT, default='rectify'), S('applies', '适用设备 / 路线'), S('cycle', '保养周期', hint='保养标准项：如 每月、500 h'),
        S('method', '方法 / 工具', list=False), EN('status', '状态', ST, default='active')], actions={'ai_rule': 'AI 生成判定规则'}, order='code'),
    E('check_template', '检查模板', '设备运维', [
        CODE('模板编号', auto='TPL{n:03}'), NAME('模板名称'), EN('kind', '适用', KIND, default='spot'), R('template', '适用设备模型', 'device_template'),
        R('category', '适用设备分类', 'equip_category', list=False), EN('level', '保养级别', MAINT_LV, list=False), N('std_minutes', '预计用时 min'), N('std_hours', '标准工时 h', list=False),
        I('items', '检查项数', ro=True, default=0), I('plans', '引用计划数', ro=True, default=0), S('version', '版本', default='V1.0'),
        R('ppe', '防护要求', 'ppe_requirement', list=False), R('env', '环境要求', 'env_requirement', list=False), R('note', '注意事项', 'safety_note', list=False),
        S('requirement', '作业要求', ro=True), T('materials', '物料'), T('tools', '工具'),
        EN('status', '状态', {'draft': '草稿', 'active': '启用', 'disabled': '停用'}, default='draft', ro=True)],
      children=[('check_template_item', 'tpl')], actions={'activate': '启用', 'disable': '停用', 'copy': '复制为新版本', 'ai_items': 'AI 按 SOP 起草检查项'}),
    E('check_template_item', '模板检查项', '设备运维', [
        R('tpl', '模板', 'check_template', req=True), I('seq', '顺序'), R('item', '检查项', 'check_item', req=True), B('required', '必填', default=True),
        S('remark', '说明')], order='seq', menu=False),
    E('patrol_point', '巡检点', '设备运维', [
        CODE('巡检点编码', auto='PT-{n:03}'), NAME('巡检点名称'), R('workshop', '所属车间', 'workshop'), S('area', '区域位置'), I('equipments', '关联设备', ro=True, default=0),
        S('templates', '巡检模板', ro=True), I('routes', '引用路线', ro=True, default=0), EN('status', '状态', ST, default='active')],
      children=[('patrol_point_eq', 'point')], order='code'),
    E('patrol_point_eq', '巡检点设备', '设备运维', [
        R('point', '巡检点', 'patrol_point', req=True), R('equipment', '设备', 'equipment', req=True), R('tpl', '巡检模板', 'check_template')], menu=False),
    E('patrol_route', '巡检路线', '设备运维', [
        CODE('路线编号', auto='RT-{n:03}'), NAME('路线名称'), I('points', '巡检点', ro=True, default=0), I('equipments', '关联设备', ro=True, default=0),
        I('templates', '设备模板', ro=True, default=0), N('est_minutes', '预计耗时 min'), EN('status', '状态', ST, default='active'), S('remark', '备注', list=False)],
      children=[('patrol_route_point', 'route')], actions={'ai_order': 'AI 优化巡检顺序'}, order='code'),
    E('patrol_route_point', '路线巡检点', '设备运维', [
        R('route', '巡检路线', 'patrol_route', req=True), I('seq', '顺序'), R('point', '巡检点', 'patrol_point', req=True), N('minutes', '预计 min')], order='seq', menu=False),
    E('maint_plan_eq', '计划设备', '设备运维', [R('plan', '计划', 'maint_plan', req=True), R('equipment', '设备', 'equipment', req=True)], menu=False),
    E('check_result', '检查结果', '设备运维', [
        R('wo', '工单', 'maint_record', req=True), I('seq', '顺序'), R('point', '巡检点', 'patrol_point'), R('equipment', '设备', 'equipment'),
        R('item', '检查项', 'check_item'), S('item_name', '检查项名称'), EN('dtype', '数据类型', DTYPE), N('value', '数值'), S('text', '结果'),
        EN('result', '判定', {'ok': '正常', 'abnormal': '异常', 'na': '不适用'}), B('required', '必填', default=True), S('photo', '照片', list=False), S('note', '说明'),
        R('rect', '整改单', 'rectification', ro=True), DT('done_at', '录入时间', ro=True, list=False)], order='seq', menu=False),
    E('rectification', '整改单', '设备运维', [
        CODE('整改单号', auto='ZG{d}{n:03}'), EN('kind', '类型', KIND, default='spot'), EN('source', '来源', {'abnormal': '检查异常', 'manual': '人工创建'}, default='manual'),
        R('wo', '来源工单', 'maint_record'), R('route', '巡检路线', 'patrol_route', list=False), R('point', '巡检点', 'patrol_point', list=False), R('equipment', '设备', 'equipment'),
        R('item', '检查项', 'check_item', list=False), R('result_line', '检查结果', 'check_result', list=False, ro=True), S('content', '整改项', req=True),
        T('measure', '整改措施'), R('owner', '整改责任人', 'employee'), S('acceptor', '验收人'), DT('deadline', '整改截止'),
        EN('status', '状态', RECT_ST, default='pending', ro=True), T('done_note', '整改结果'), DT('done_at', '完成时间', ro=True, list=False),
        S('review_note', '复核意见', list=False), S('reviewed_by', '复核人', ro=True, list=False), DT('reviewed_at', '复核时间', ro=True, list=False)],
      actions={'start': '开始整改', 'submit': '完成待复核', 'accept': '复核通过', 'reject': '复核驳回', 'void': '作废', 'cancel': '取消', 'ai_measure': 'AI 起草整改措施'}),

    # ───────────── 故障 / 维修 / 备件 ─────────────
    E('fault_report', '故障申报', '设备运维', [
        CODE('故障单号', auto='GZ{d}{n:03}'), EN('source', '来源', FR_SRC, default='manual'), R('wo', '来源工单', 'maint_record'), R('alarm', '来源报警', 'alarm', list=False),
        R('andon', '来源安灯', 'andon', list=False), R('equipment', '设备', 'equipment', req=True), EN('severity', '严重程度', SEVERITY, default='normal'),
        R('symptom', '故障现象', 'fault_code'), S('reporter', '报修人'), DT('reported_at', '报修时间'), S('abnormal_item', '异常项'), T('description', '异常/故障描述'),
        EN('status', '处理状态', FR_ST, default='pending', ro=True), R('repair_order', '维修工单', 'repair_order', ro=True), S('handle_note', '处理说明', list=False)],
      actions={'to_repair': '转维修工单', 'close': '关闭', 'reject': '驳回'}),
    E('spare_request', '领用申请', '设备运维', [
        CODE('申请单号', auto='LY{d}{n:03}'), EN('source', '来源', {'manual': '人工创建', 'repair': '维修工单', 'maint': '保养工单'}, default='manual'),
        R('repair_order', '关联维修工单', 'repair_order'), R('wo', '关联保养 / 点检工单', 'maint_record', list=False), S('requester', '申请人'), R('equipment', '设备', 'equipment'),
        S('purpose', '用途'), S('summary', '明细汇总', ro=True), DT('expect_at', '期望领用'), EN('priority', '优先级', PRIORITY, default='normal'),
        EN('status', '审批状态', {'pending': '待审批', 'approved': '已通过', 'issued': '已出库', 'rejected': '已驳回'}, default='pending', ro=True),
        S('node', '当前审批节点', ro=True), S('reviewer', '审核人', ro=True), DT('reviewed_at', '审核时间', ro=True, list=False), S('review_note', '审批意见', list=False),
        J('stock_check', '库存校验', ro=True)],
      children=[('spare_request_line', 'request'), ('spare_txn', 'spare_request')],
      actions={'approve': '审批通过', 'reject': '驳回', 'resubmit': '重提', 'issue': '出库'}),
    E('spare_request_line', '领用明细', '设备运维', [
        R('request', '领用申请', 'spare_request', req=True), I('seq', '序号'), R('spare', '备件', 'spare_part', req=True), N('qty', '数量', req=True),
        N('issued_qty', '已出库', ro=True, default=0), N('stock', '申请时库存', ro=True), S('remark', '备注')], order='seq', menu=False),

    # ───────────── 工装模具 ─────────────
    E('tooling_txn', '模具领用与归还', '设备运维', [
        CODE('单号', auto='MJ{d}{n:03}'), EN('kind', '类型', {'borrow': '领用上机', 'return': '归还入库', 'repair_out': '送修发出', 'repair_in': '送修返回'}, default='borrow'),
        R('tooling', '模具 / 工装', 'tooling', req=True), S('owner_kind', '权属', ro=True), R('equipment', '去向设备', 'equipment'),
        S('place', '去向 / 来源', hint='库位、送修单位'), S('auth_no', '客户授权编号'), S('handler', '经办人'), DT('time', '日期'), D('expect_return', '预计归还'),
        I('shots', '当时模次', ro=True), EN('status', '状态', {'on_machine': '已上机', 'returned': '已归还', 'in_stock': '已入库', 'out': '在外'}, ro=True),
        S('remark', '备注', list=False)], order='-id'),

    # ───────────── 安全作业 ─────────────
    E('work_permit', '作业许可证', '安全作业', [
        CODE('许可编号', auto='ZY{d}{n:03}'),
        EN('ptype', '作业类型', {'hot': '动火作业', 'height': '高空作业', 'confined': '密闭空间', 'electric': '临时用电', 'lifting': '吊装作业', 'other': '其他'}, default='hot'),
        S('area', '作业区域', req=True), R('equipment', '设备', 'equipment'), R('repair_order', '关联维修工单', 'repair_order'), R('wo', '关联保养工单', 'maint_record', list=False),
        T('content', '作业内容'), S('applicant', '申请人'), R('applicant_emp', '作业人员', 'employee', list=False), S('approver', '审批人', ro=True),
        DT('valid_from', '有效期自', req=True), DT('valid_to', '有效期至', req=True), T('measures', '安全措施'), S('gas_test', '气体检测', hint='动火 / 密闭空间作业填写检测结果'),
        R('loto', '上锁挂牌', 'loto', list=False), EN('status', '状态', {'draft': '草稿', 'pending': '待审批', 'approved': '已批准', 'rejected': '已驳回', 'closed': '已关闭',
                                                                         'expired': '已过期'}, default='draft', ro=True),
        S('node', '当前审批节点', ro=True), J('check', '前置条件检查', ro=True), DT('closed_at', '关闭时间', ro=True, list=False)],
      actions={'submit': '提交审批', 'approve': '批准', 'reject': '驳回', 'close': '关闭', 'precheck': '检查许可前置条件'}),
    E('special_equipment', '特种设备', '安全作业', [
        CODE('注册编号'), NAME('设备名称'), R('equipment', '关联设备', 'equipment'),
        EN('category', '设备类别', {'boiler': '锅炉', 'vessel': '压力容器', 'pipe': '压力管道', 'elevator': '电梯', 'crane': '起重机械', 'forklift': '场（厂）内机动车辆',
                                   'other': '其他'}, default='vessel'),
        S('use_cert', '使用证号'), S('insp_org', '检验机构'), D('last_insp', '上次检验'), D('next_insp', '下次检验'), I('days_left', '剩余天数', ro=True),
        EN('status', '状态', {'valid': '在检有效', 'due': '即将到期', 'overdue': '已超期'}, ro=True), I('warn_days', '提前提醒天数', default=30, list=False), S('remark', '备注', list=False)],
      children=[('special_insp', 'se')], actions={'schedule': '安排检验', 'urgent': '紧急安排'}, order='next_insp'),
    E('special_insp', '特种设备检验', '安全作业', [
        R('se', '特种设备', 'special_equipment', req=True), D('plan_date', '计划日期'), D('insp_date', '检验日期'), S('org', '检验机构'),
        EN('result', '检验结论', {'pass': '合格', 'conditional': '基本合格（整改）', 'fail': '不合格'}), S('report_no', '报告编号'), D('next_date', '下次检验'),
        B('urgent', '紧急'), EN('status', '状态', {'planned': '已计划', 'done': '已完成'}, default='planned'), S('remark', '备注', list=False)], order='-plan_date', menu=False),
    E('loto', '上锁挂牌（LOTO）', '安全作业', [
        CODE('锁定单号', auto='LT{d}{n:03}'), R('equipment', '设备', 'equipment', req=True),
        EN('energy', '能量类型', {'electric': '电气', 'mechanical': '机械', 'elec_mech': '电气+机械', 'hydraulic': '液压', 'pneumatic': '气动', 'thermal': '热能', 'chemical': '化学'},
           default='electric'),
        R('repair_order', '关联维修工单', 'repair_order'), R('wo', '关联保养工单', 'maint_record', list=False), S('authorizer', '授权人'), S('locked_by', '上锁人'),
        DT('locked_at', '上锁时间'), DT('expect_unlock', '预计解锁'), DT('unlocked_at', '解锁时间', ro=True), S('unlocked_by', '解锁人', ro=True, list=False),
        EN('status', '状态', {'locked': '已锁定', 'unlocked': '已解锁', 'timeout': '超时'}, default='locked', ro=True), S('verify', '能量隔离确认', list=False),
        J('check', '解锁检查', ro=True)],
      children=[('loto_point', 'loto')], actions={'unlock': '解锁', 'check_energy': '检查能量隔离'}),
    E('loto_point', '锁定点', '安全作业', [
        R('loto', 'LOTO', 'loto', req=True), I('seq', '序号'), S('point', '隔离点', req=True), S('energy', '能量'), S('lock_no', '锁具编号'), S('tag_no', '标牌编号'),
        B('isolated', '已隔离确认'), B('removed', '已摘锁')], order='seq', menu=False),
    E('safety_incident', '事故事件', '安全作业', [
        CODE('事件单号', auto='SG{d}{n:03}'),
        EN('itype', '类型', {'injury': '人身伤害', 'equipment': '设备事故', 'fire': '火灾', 'env': '环境事件', 'near_miss': '未遂事件', 'other': '其他'}, default='near_miss'),
        EN('grade', '等级', {'A': 'A 级', 'B': 'B 级', 'C': 'C 级', 'D': 'D 级'}, default='C'), S('location', '事发位置', req=True), DT('occurred_at', '发生时间'),
        R('equipment', '设备', 'equipment', list=False), S('injury', '受伤情况'), T('investigation', '5W2H 调查'), T('rectification', '整改'), S('owner', '负责人'),
        R('fault_report', '关联故障申报', 'fault_report', list=False), R('repair_order', '关联维修工单', 'repair_order', list=False), S('related', '关联异常'),
        EN('status', '状态', {'reported': '已上报', 'investigating': '调查中', 'handled': '已处理', 'closed': '已关闭'}, default='reported', ro=True)],
      actions={'investigate': '开始调查', 'handle': '处理完成', 'close': '关闭', 'ai_grade': 'AI 辅助分级'}),
    E('hazard', '隐患排查', '安全作业', [
        CODE('隐患单号', auto='YH{d}{n:03}'), S('location', '位置', req=True),
        EN('source', '来源', {'patrol': '巡检', 'spot': '点检', 'self': '自查', 'audit': '安全检查', 'report': '员工上报'}, default='self'),
        EN('risk', '风险等级', {'high': '高', 'mid': '中', 'low': '低'}, default='mid'), T('description', '描述'), T('measures', '整改措施'), S('owner', '责任人'),
        R('equipment', '设备', 'equipment', list=False), R('wo', '来源工单', 'maint_record', list=False), D('plan_date', '计划完成'), D('done_date', '完成日期', ro=True),
        EN('status', '状态', {'planned': '已计划', 'doing': '进行中', 'done': '已完成', 'overdue': '超期'}, default='planned', ro=True)],
      actions={'start': '开始整改', 'finish': '完成', 'ai_risk': 'AI 风险分级'}),
    E('safety_cert', '安全培训', '安全作业', [
        R('employee', '人员', 'employee', req=True),
        EN('cert_type', '证书类型', {'electrician': '电工证', 'welder': '焊工证', 'height': '高处作业证', 'confined': '有限空间作业证', 'lifting': '起重作业证',
                                    'forklift': '叉车证', 'hot': '动火作业证', 'safety': '安全培训合格证', 'other': '其他'}, default='safety'),
        S('cert_no', '证书编号'), S('issuer', '发证机构'), D('train_date', '培训日期', list=False), D('valid_to', '有效期至', req=True), I('days_left', '剩余', ro=True),
        EN('status', '状态', {'valid': '有效', 'expiring': '即将到期', 'expired': '已过期'}, ro=True), R('training', '培训记录', 'training_record', list=False),
        S('remark', '备注', list=False)], order='valid_to'),

    # ───────────── 资产管理 ─────────────
    E('fixed_asset', '资产卡片', '资产管理', [
        CODE('资产编号', auto='FA{n:05}'), NAME('资产名称'), S('category', '资产类别'), R('equipment', '关联设备', 'equipment'), R('tooling', '关联模具', 'tooling', list=False),
        EN('acquire', '取得方式', {'purchase': '采购', 'self_built': '自建', 'transfer_in': '调入', 'donation': '捐赠', 'lease': '融资租入'}, default='purchase'),
        S('source_doc', '来源单据', list=False), N('qty', '数量', default=1), N('original', '原值'), S('currency', '币别', default='CNY', list=False), D('acq_date', '入账日期'),
        I('life_months', '使用年限(月)', default=120), N('residual_pct', '残值率 %', default=5, list=False), N('accum_depr', '累计折旧', ro=True, default=0),
        N('net', '净值', ro=True), S('dept', '使用部门'), S('custodian', '保管人'), S('location', '存放位置'), S('last_depr', '最近折旧期间', ro=True, list=False),
        EN('status', '状态', {'in_use': '在用', 'idle': '闲置', 'lent': '外借', 'transferring': '调拨中', 'scrapped': '已处置'}, default='in_use', ro=True)], order='code'),
    E('asset_accept', '资产入库验收', '资产管理', [
        CODE('验收单号', auto='YS{d}{n:03}'), S('asset_no', '资产编号', hint='空 = 转固时按编码规则生成'), S('name', '资产名称', req=True), S('category', '资产类别'),
        EN('acquire', '取得方式', {'purchase': '采购', 'self_built': '自建', 'transfer_in': '调入', 'donation': '捐赠', 'lease': '融资租入'}, default='purchase'),
        S('source_doc', '来源单据'), N('qty', '数量', default=1), N('original', '原值'), S('dept', '使用部门'), S('location', '存放位置'), S('custodian', '保管人', list=False),
        R('equipment', '关联设备', 'equipment', list=False), I('life_months', '使用年限(月)', default=120, list=False),
        EN('conclusion', '验收结论', {'pass': '合格', 'recheck': '待复验', 'fail': '不合格'}), D('cap_date', '转固日期', ro=True), R('asset', '资产卡片', 'fixed_asset', ro=True),
        EN('status', '状态', {'accepting': '验收中', 'capitalized': '已转固', 'returned': '退回供应商'}, default='accepting', ro=True)],
      actions={'capitalize': '验收转固', 'return_supplier': '退回供应商'}),
    E('asset_transfer', '资产调拨移交', '资产管理', [
        CODE('调拨单号', auto='DB{d}{n:03}'), R('asset', '资产', 'fixed_asset', req=True),
        EN('ttype', '调拨类型', {'internal': '内部调拨', 'lend': '外借', 'back': '外借归还'}, default='internal'),
        S('from_dept', '移出部门', ro=True), S('from_custodian', '移出保管人', ro=True), S('to_dept', '移入部门'), S('to_custodian', '移入保管人'),
        S('from_loc', '移出位置', ro=True), S('to_loc', '移入位置'), N('net', '净值', ro=True), D('expect_back', '预计归还', list=False),
        EN('status', '交接状态', {'pending': '待接收确认', 'done': '已交接', 'out': '在外'}, default='pending', ro=True), S('received_by', '接收人', ro=True, list=False),
        DT('handed_at', '交接时间', ro=True, list=False)],
      actions={'confirm': '接收确认'}),
    E('asset_scrap', '资产报废', '资产管理', [
        CODE('报废单号', auto='BF{d}{n:03}'), R('asset', '资产', 'fixed_asset', req=True),
        EN('method', '处置方式', {'scrap': '报废', 'sale': '出售', 'donate': '捐赠', 'transfer': '转让'}, default='scrap'), S('reason', '报废原因', req=True),
        N('years_used', '已用年限', ro=True), N('original', '原值', ro=True), N('accum_depr', '累计折旧', ro=True), N('net', '净值', ro=True), N('proceeds', '处置收入', default=0),
        N('gain_loss', '处置损益', ro=True), T('appraisal', '技术鉴定'), S('liability', '责任认定', list=False),
        EN('status', '审批状态', {'draft': '草稿', 'liability': '待责任认定', 'gm': '总经理审批中', 'approved': '已批准', 'rejected': '已驳回', 'done': '已处置'}, default='draft', ro=True)],
      actions={'appraise': '技术鉴定', 'confirm_liability': '责任认定', 'approve': '批准', 'reject': '驳回', 'dispose': '执行处置'}),
    E('asset_ledger', '资产变动台账', '资产管理', [
        CODE('变动流水号', auto='ZC{d}{n:04}'), D('date', '变动日期'), R('asset', '资产', 'fixed_asset'),
        EN('ctype', '变动类型', {'in': '入账', 'transfer': '调拨', 'depr': '折旧', 'dispose': '处置', 'lend': '外借', 'back': '归还', 'adjust': '调整'}),
        S('src', '来源单据'), N('before_net', '变动前净值'), N('amount', '变动金额'), N('after_net', '变动后净值'), S('dept', '使用部门'), S('handler', '经办人'),
        S('remark', '备注')], internal=True, order='-id'),

    # ───────────── 物联网（FastBee）：连接 + 同步过来的镜像 + 和台账 / 模板 / 采集点的映射 ─────────────
    E('iot_platform', '物联网平台', '物联网', [
        CODE('编码'), NAME('名称'), EN('ptype', '平台', {'fastbee': 'FastBee', 'mock': 'FastBee 模拟（演示）'}, default='fastbee'),
        S('base_url', '接口地址', hint='如 http://fastbee.example.com/prod-api'), S('username', '账号'), S('password', '密码', list=False), S('token', '访问令牌', list=False),
        I('poll_s', '遥测拉取周期 s', default=60), B('enabled', '启用', default=True), DT('last_sync', '最近同步', ro=True), DT('last_poll', '最近拉取', ro=True),
        S('status', '运行状态', ro=True), J('stats', '同步统计', ro=True), R('connector', '连接器', 'int_connector', ro=True, list=False)],
      actions={'test': '连接测试', 'sync': '同步', 'poll': '拉取遥测'}, order='code'),
    E('iot_category', '产品分类', '物联网', [
        R('platform', '平台', 'iot_platform'), S('ext_id', '分类编号'), NAME('分类名称'), B('sys', '系统定义'), S('org', '所属机构'), S('creator', '创建人', list=False),
        I('sort', '显示顺序', default=0), DT('ext_created', '创建时间', list=False), S('remark', '备注')], order='sort'),
    E('iot_product', '物联网产品', '物联网', [
        R('platform', '平台', 'iot_platform'), S('ext_id', '产品编号'), NAME('产品名称'), R('category', '产品分类', 'iot_category'), S('protocol', '通讯协议'),
        EN('device_type', '设备类型', {'direct': '直连设备', 'gateway': '网关设备', 'sub': '网关子设备', 'video': '视频设备'}, default='direct'), S('net', '联网方式', list=False),
        EN('status', '状态', {'draft': '未发布', 'published': '已发布'}, default='published'), R('template', '对应设备模型', 'device_template'),
        I('things', '物模型数', ro=True, default=0), I('devices', '设备数', ro=True, default=0), S('remark', '备注', list=False)],
      children=[('iot_thing', 'product')], actions={'make_template': '生成设备模型'}),
    E('iot_thing', '物模型', '物联网', [
        R('product', '产品', 'iot_product', req=True), S('identifier', '标识符', req=True), NAME('名称'),
        EN('mtype', '物模型类别', {'property': '属性', 'function': '功能', 'event': '事件'}, default='property'), S('dtype', '数据类型'), S('spec', '数据定义'),
        S('unit', '单位'), B('chart', '图表展示'), B('history', '历史存储', default=True),
        EN('role', '点位用途', {'state': '运行状态', 'alarm': '报警', 'count': '计数', 'power': '功率', 'energy': '电能', 'load': '负载', 'temp': '温度', 'vib': '振动',
                                'pressure': '压力', 'current': '电流', 'quality': '质量值', 'other': '其他'}, default='other'),
        S('path', '映射点位路径', hint='写到采集点的点位路径，空 = 用标识符')], order='product', menu=True),
    E('iot_group', '设备分组', '物联网', [
        R('platform', '平台', 'iot_platform'), S('ext_id', '分组编号'), NAME('分组名称'), I('sort', '分组排序', default=0), S('owner', '所属机构/用户'), S('creator', '创建人', list=False),
        I('devices', '设备数', ro=True, default=0), S('remark', '备注')], order='sort'),
    E('iot_device', '物联网设备', '物联网', [
        R('platform', '平台', 'iot_platform'), S('ext_id', '外部平台设备 ID'), S('serial', '设备编号', search=True), NAME('设备名称'), R('product', '产品', 'iot_product'),
        R('grp', '分组', 'iot_group'), EN('status', '状态', {'inactive': '未激活', 'disabled': '禁用', 'online': '在线', 'offline': '离线'}, default='offline'),
        S('firmware', '固件版本', list=False), I('rssi', '信号', list=False), DT('active_time', '激活时间', list=False), DT('last_report', '最新上报'),
        R('equipment', '对应设备台账', 'equipment'), S('location', '安装位置', list=False), J('latest', '最新属性', ro=True)],
      actions={'map': '对应到设备台账', 'refresh': '刷新运行状态', 'invoke': '下发指令'}),
    E('iot_alert', '外部平台告警配置', '物联网', [
        R('platform', '平台', 'iot_platform'), S('ext_id', '告警编号'), NAME('告警名称'), EN('level', '告警级别', {'1': '提醒通知', '2': '轻微问题', '3': '严重警告'}, default='2'),
        EN('status', '状态', ST, default='active'), S('org', '所属机构', list=False), S('creator', '创建人', list=False), S('remark', '备注信息'), J('rule', '告警规则'),
        R('eval_rule', '已转评估规则', 'eval_rule', ro=True)], actions={'to_rule': '转为评估规则'}),
    E('monitor_binding', '产品监控点设置', '物联网', [
        CODE('绑定编号', auto='MB{n:03}'), R('template', '设备模型', 'device_template', req=True), R('category', '设备分类', 'equip_category', ro=True),
        S('brand', '品牌', ro=True), S('spec', '规格型号', ro=True), R('product', 'IOT产品', 'iot_product'), S('device_type', '设备类型', ro=True),
        I('points', '监控点数', ro=True, default=0), I('stored', '已存历史', ro=True, default=0), DT('last_sync', '最近同步', ro=True)],
      children=[('monitor_point', 'binding')], actions={'load_things': '按物模型生成监控点', 'apply': '应用到设备（建采集点）'}),
    E('monitor_point', '监控点', '物联网', [
        R('binding', '绑定', 'monitor_binding', req=True), S('identifier', '物模型标识', req=True), S('name', '监控点'), S('path', '点位路径'), S('unit', '单位'),
        EN('role', '用途', {'state': '运行状态', 'alarm': '报警', 'count': '计数', 'power': '功率', 'energy': '电能', 'load': '负载', 'temp': '温度', 'vib': '振动',
                            'pressure': '压力', 'current': '电流', 'quality': '质量值', 'other': '其他'}, default='other'),
        B('store', '存历史', default=True), N('lo', '正常下限'), N('hi', '正常上限')], menu=False),
    E('iot_hourly', '物联网变量小时汇总', '物联网', [
        R('equipment', '设备', 'equipment'), S('point', '点位'), DT('hour', '小时'), N('n', '样本数'), N('vavg', '平均'), N('vmin', '最小'), N('vmax', '最大'), N('vlast', '末值')],
      internal=True, order='-hour'),

    # ───────────── 评估规则：测点告警（一期）/ 健康评分（二期） ─────────────
    E('eval_rule', '评估规则', '设备健康', [
        CODE('规则编号', auto='ER{n:03}'), NAME('规则名称'), EN('obj', '规则对象', {'point_alarm': '测点告警', 'health': '健康评分'}, default='point_alarm'),
        R('template', '设备模型', 'device_template'), R('category', '设备分类', 'equip_category', list=False), R('product', 'IOT产品', 'iot_product', list=False),
        R('equipment', '单台设备', 'equipment', list=False), EN('level', '告警等级', {'info': '提示', 'warn': '预警', 'critical': '严重'}, default='warn'),
        EN('logic', '条件组合', {'all': '全部满足', 'any': '任一满足'}, default='all'), S('expr', '公式条件', list=False, hint='可选：公式语言（配置中心 › 公式），变量 = 点位路径最后一段'),
        I('duration_s', '持续 s', default=0), I('count_n', '次数', default=1, list=False), I('window_s', '次数窗口 s', default=0, list=False), I('cooldown_min', '冷却 min', default=10, list=False),
        EN('action', '动作', {'alarm': '生成报警', 'alarm_case': '报警 + 诊断案例', 'alarm_fault': '报警 + 故障申报', 'notify': '仅通知'}, default='alarm'),
        S('notify_role', '通知角色', default='maint', list=False), N('deduct', '健康扣分', list=False), N('weight', '权重', default=1, list=False),
        S('cmd_ident', '联动指令', list=False, hint='场景联动：触发时给这台设备对应的物联网设备下发的功能标识，空 = 不下发'), S('cmd_value', '指令参数', list=False),
        S('summary', '规则摘要', ro=True), I('conds', '条件数', ro=True, default=0), I('affected', '影响设备', ro=True, default=0),
        EN('status', '状态', {'draft': '草稿', 'active': '启用', 'disabled': '停用'}, default='draft', ro=True), I('version', '版本', default=1, ro=True),
        I('fire_count', '触发次数', ro=True, default=0), DT('last_fire', '最近触发', ro=True)],
      children=[('eval_cond', 'rule'), ('rule_fire', 'rule')], actions={'activate': '启用', 'disable': '停用', 'test': '试算'}),
    E('eval_cond', '规则条件', '设备健康', [
        R('rule', '规则', 'eval_rule', req=True), I('seq', '顺序'), S('point', '测点', req=True, hint='点位路径（可只写最后一段，如 Spindle/Temp 或 temp），或用途：role:temp'),
        EN('agg', '取值', {'last': '最新值', 'avg': '窗口平均', 'max': '窗口最大', 'min': '窗口最小', 'delta': '窗口变化量'}, default='last'), I('agg_s', '窗口 s', default=300),
        EN('op', '比较', {'gt': '>', 'ge': '≥', 'lt': '<', 'le': '≤', 'eq': '=', 'ne': '≠', 'between': '介于', 'outside': '超出范围', 'stale': '无数据超过 s'}, default='gt'),
        N('v1', '阈值'), N('v2', '阈值2', hint='介于 / 超出范围的上限')], order='seq', menu=False),
    E('rule_fire', '规则触发记录', '设备健康', [
        R('rule', '规则', 'eval_rule'), R('equipment', '设备', 'equipment'), DT('t', '触发时间'), DT('cleared_at', '恢复时间'), S('detail', '触发详情'), N('value', '触发值'),
        R('alarm', '报警记录', 'alarm'), R('fault_report', '故障申报', 'fault_report', list=False)], internal=True, order='-t', menu=False),
]

# 生命周期（前端按状态显示动作按钮；后端动作里也校验）
_lc('fault_code', enable=['disabled'], disable=['active'])
_lc('equip_bom', publish=['draft'], revise=['published', 'obsolete'], instantiate=['published'], obsolete=['published'], ai_parts=['draft'])
_lc('check_template', activate=['draft', 'disabled'], disable=['active'], copy=['draft', 'active', 'disabled'], ai_items=['draft'])
_lc('rectification', start=['pending', 'overdue'], submit=['doing', 'pending', 'overdue'], accept=['review'], reject=['review'], void=['pending', 'doing', 'overdue'],
    cancel=['pending'], ai_measure=['pending', 'doing', 'overdue'])
_lc('maint_record', start=['pending', 'overdue'], submit=['doing'], review=['review'], reject=['review'], void=['pending', 'doing', 'overdue'], cancel=['pending'])
_lc('fault_report', to_repair=['pending'], close=['pending'], reject=['pending'])
_lc('spare_request', approve=['pending'], reject=['pending'], resubmit=['rejected'], issue=['approved'])
_lc('work_permit', submit=['draft', 'rejected'], approve=['pending'], reject=['pending'], close=['approved', 'expired'], precheck=['draft', 'pending', 'rejected'])
_lc('loto', unlock=['locked', 'timeout'], check_energy=['locked', 'timeout'])
_lc('safety_incident', investigate=['reported'], handle=['investigating', 'reported'], close=['handled'], ai_grade=['reported', 'investigating'])
_lc('hazard', start=['planned', 'overdue'], finish=['doing', 'planned', 'overdue'], ai_risk=['planned', 'doing'])
_lc('asset_accept', capitalize=['accepting'], return_supplier=['accepting'])
_lc('asset_transfer', confirm=['pending', 'out'])
_lc('asset_scrap', appraise=['draft'], confirm_liability=['liability'], approve=['gm'], reject=['gm', 'liability'], dispose=['approved'])
_lc('eval_rule', activate=['draft', 'disabled'], disable=['active'])
_lc('repair_order', 'approval', approve=['pending'], reject_req=['pending'])

# 动作参数（标签是中文原文，/api/meta 翻译）
_af('rectification', 'submit', _f('done_note', '整改结果', 'text'))
_af('rectification', 'accept', _f('note', '复核意见'))
_af('rectification', 'reject', _f('note', '驳回原因'))
_af('maint_record', 'review', _f('note', '复核意见'))
_af('maint_record', 'reject', _f('note', '驳回原因'))
_af('maint_record', 'void', _f('note', '作废原因'))
_af('fault_report', 'to_repair', _f('assignee', '维修人', 'ref', ref='employee'), _f('req_type', '申请类型', 'enum',
    enum={'breakdown': '故障维修', 'emergency': '紧急抢修', 'improve': '改善维修', 'outsource': '委外维修'}, default='breakdown'))
_af('fault_report', 'close', _f('note', '关闭原因'))
_af('fault_report', 'reject', _f('note', '驳回原因'))
_af('spare_request', 'approve', _f('note', '审批意见'))
_af('spare_request', 'reject', _f('note', '驳回原因'))
_af('equip_bom', 'instantiate', _f('equipment', '设备（空 = 该设备模型的全部设备）', 'ref', ref='equipment'))
_af('equip_bom', 'ai_parts', _f('text', '设备资料 / 部件清单（可空：按设备类别生成）', 'text'))
_af('check_template', 'ai_items', _f('text', 'SOP / 作业指导书正文', 'text'))
_af('check_item', 'ai_rule', _f('text', '一句话描述，如：油位在 1/3 到 2/3 之间，低于 1/3 转维修', 'text'))
_af('work_permit', 'approve', _f('note', '审批意见'))
_af('work_permit', 'reject', _f('note', '驳回原因'))
_af('tooling_type', 'set_counter', _f('value', '默认保养计数器（每多少模次 / 件保养一次，空 = 用类型的保养周期）', 'int'))
_af('loto', 'unlock', _f('confirm', '人员已撤离、锁具已全部摘除', 'enum', enum={'yes': '确认'}, default='yes'), _f('note', '说明'))
_af('special_equipment', 'schedule', _f('plan_date', '计划日期', 'date'), _f('org', '检验机构'))
_af('special_equipment', 'urgent', _f('plan_date', '计划日期', 'date'), _f('org', '检验机构'))
_af('safety_incident', 'handle', _f('rectification', '整改', 'text'))
_af('hazard', 'finish', _f('note', '整改结果'))
_af('asset_accept', 'capitalize', _f('cap_date', '转固日期', 'date', fill='today'))
_af('asset_scrap', 'appraise', _f('appraisal', '技术鉴定意见', 'text'))
_af('asset_scrap', 'confirm_liability', _f('liability', '责任认定'))
_af('asset_scrap', 'reject', _f('note', '驳回原因'))
_af('asset_transfer', 'confirm', _f('received_by', '接收人'))
_af('kb_doc', 'sop_to_template', _f('kind', '模板类型', 'enum', enum={'spot': '点检', 'patrol': '巡检', 'maint': '保养'}, default='maint'))
_af('repair_order', 'reject_req', _f('note', '驳回原因'))
_af('repair_order', 'approve', _f('note', '审批意见'))

# ───────────── 二期：PHM 预测性维护、组态、FastBee 其余 ─────────────
RISK = {'high': '高', 'mid': '中', 'low': '低'}
GRADE_H = {'excellent': '优', 'good': '良', 'attention': '注意', 'poor': '劣化', 'danger': '危险'}
ROLE_IN = {'temp': '温度', 'vib': '振动', 'current': '电流', 'pressure': '压力', 'load': '负载', 'power': '功率', 'count': '计数', 'other': '其他'}
CALC = {'mean': '均值', 'rms': '均方根', 'max': '最大值', 'min': '最小值', 'std': '标准差', 'p2p': '峰峰值', 'kurtosis': '峭度', 'crest': '峰值因子',
        'slope': '斜率（每天）', 'over': '超限次数', 'last': '末值', 'delta': '变化量', 'formula': '自定义公式'}
ALGO_IMPL = {'threshold': '阈值', 'linear': '线性退化', 'exponential': '指数退化', 'health': '健康指数', 'weibull': '威布尔可靠性', 'zscore': 'Z 分数异常'}
OUTPUT = {'alarm': '告警', 'health': '健康评分', 'rul': '剩余寿命', 'probability': '故障概率'}
PRED_ST = {'pending': '待处理', 'suggested': '已转建议', 'ignored': '已忽略', 'false': '误报', 'closed': '已关闭'}
CASE_ST = {'investigating': '调查中', 'suggested': '已提建议', 'closed': '已关闭', 'merged': '已合并'}
SUG_ST = {'pending': '待审', 'issued': '已下发', 'processing': 'EAM 处理中', 'done': '已完成', 'rejected': '已驳回'}
SUG_T = {'repair': '维修', 'maint': '保养', 'inspect': '检查', 'replace': '更换部件', 'spare': '备件准备'}

ENTITIES_EAM_P2 = [
    # ───────────── 特征 / 算法 / 模型 / 实例 / 结果 ─────────────
    E('phm_feature', '特征库', '设备健康', [
        CODE('特征编码', auto='FT{n:03}'), NAME('特征名称'), EN('category', '特征类别', {'time': '时域统计', 'trend': '趋势', 'count': '计数', 'custom': '自定义'}, default='time'),
        EN('calc', '计算式', CALC, default='mean'), S('formula', '自定义公式', list=False, hint='公式语言：变量 mean / max / min / std / rms / last / first / n，如 (max - min) / mean'),
        EN('input_role', '输入测点类型', ROLE_IN, default='temp'), S('input_point', '输入测点', hint='点位路径（可只写最后一段），空 = 按测点类型找'),
        N('window_h', '计算窗口 h', default=24), N('threshold', '超限阈值', list=False, hint='超限次数用'), S('unit', '单位'), S('part_type', '归属部件类别'),
        S('version', '特征版本', default='V1'), EN('status', '状态', {'draft': '草稿', 'active': '启用', 'obsolete': '作废'}, default='active')],
      actions={'ai_formula': 'AI 起草特征公式', 'revise': '修订为新版本'}, order='code'),
    E('phm_algo', '算法类型', '设备健康', [
        CODE('类型编码'), NAME('模型类型'), EN('impl', '算法实现', ALGO_IMPL), EN('category', '算法分类', {'rule': '规则 / 阈值', 'statistical': '统计', 'degradation': '退化模型',
                                                                                              'reliability': '可靠性', 'ml': '机器学习'}, default='statistical'),
        EN('output', '输出类型', OUTPUT, default='rul'), S('input_types', '支持输入值类型', default='数值'), I('min_inputs', '最少输入数', default=1),
        S('history_req', '历史数据要求'), EN('trigger', '触发方式', {'schedule': '定时', 'event': '事件'}, default='schedule'), S('capability', '输出能力'),
        T('scenario', '适用场景 / 限制'), T('description', '算法说明'), EN('status', '状态', ST, default='active'),
        EN('source', '来源', {'builtin': '内置', 'custom': '自定义'}, default='custom', ro=True)],
      actions={'restore': '恢复内置'}, order='code'),
    E('fault_mode', '故障模式', '设备健康', [
        CODE('模式编号', auto='FM{n:03}'), NAME('故障模式'), R('fault_code', 'EAM 故障代码', 'fault_code'), R('category', '适用设备类型', 'equip_category'),
        S('part_type', '目标部件'), T('symptoms', '典型现象'), S('features', '数据特征', hint='特征编码或说明，逗号分隔'), T('mechanism', '机理'), T('handling', '标准处置'),
        EN('risk', '风险', RISK, default='mid'), N('mttr_h', '典型修复时长 h', list=False), N('downtime_h', '典型非计划停机 h', list=False, hint='价值追踪按它折算避免停机'),
        I('hits', '命中次数', ro=True, default=0), I('false_hits', '误报次数', ro=True, default=0)], order='code'),
    E('phm_model', '预测模型', '设备健康', [
        CODE('策略编码', auto='PM{n:03}'), NAME('策略名称'), S('version', '版本', default='V1'), R('algo', '模型类型', 'phm_algo', req=True), EN('output', '输出类型', OUTPUT, default='rul'),
        R('category', '适用设备类型', 'equip_category'), R('template', '适用设备模型', 'device_template'), S('part_type', '适用部件类型'), R('fault_mode', '故障模式', 'fault_mode'),
        S('input_req', '输入要求', ro=True), S('suggested_fields', '建议采集字段'), EN('direction', '劣化方向', {'up': '变大即劣化', 'down': '变小即劣化'}, default='up', list=False),
        N('warn_hi', '预警健康指数', default=0.6, list=False, hint='0 = 新、1 = 失效'), I('lookback_days', '回看天数', default=30, list=False), I('horizon_days', '预测时域 天', default=60),
        I('min_points', '最少数据点', default=48, list=False), N('preset_rul_h', '预设 RUL h'), S('params_text', '定量参数摘要', ro=True),
        EN('status', '状态', {'draft': '草稿', 'published': '已发布', 'retired': '已停用'}, default='draft', ro=True)],
      children=[('phm_model_feature', 'model'), ('phm_instance', 'model')], actions={'publish': '发布', 'retire': '停用', 'batch_instances': '按设备模型批量建实例'}),
    E('phm_model_feature', '模型特征', '设备健康', [
        R('model', '预测模型', 'phm_model', req=True), R('feature', '特征', 'phm_feature', req=True), N('weight', '权重', default=1), N('baseline', '基准值', hint='空 = 用回看期前 7 天自动学'),
        N('fail_value', '失效值', req=True), N('warn_value', '预警值')], menu=False),
    E('phm_instance', '模型实例', '设备健康', [
        CODE('实例编号', auto='MI{n:04}'), NAME('模型实例名称'), R('model', '预测模型', 'phm_model', req=True), R('template', '设备模型', 'device_template', ro=True),
        R('equipment', '应用设备', 'equipment', req=True), S('part', '目标部件'), S('points', '物模型测点', ro=True), S('trigger', '输出 / 触发条件', ro=True),
        N('rul_trigger_days', 'RUL 低于（天）触发', default=30, list=False), N('health_trigger', '健康分低于触发', default=60, list=False),
        EN('status', '状态', {'enabled': '运行', 'disabled': '停用'}, default='enabled'), S('dataset_ver', '数据集版本', ro=True), S('featureset_ver', '特征集版本', ro=True),
        EN('approval', '审批状态', {'draft': '草稿', 'pending': '待审批', 'approved': '已批准', 'rejected': '已驳回'}, default='draft', ro=True),
        EN('env', '部署环境', {'prod': '生产', 'test': '测试'}, default='prod'), DT('next_eval', '下次评估', ro=True), DT('last_run', '最近运行', ro=True, list=False),
        N('last_health', '最近健康分', ro=True), N('last_rul_days', '最近 RUL 天', ro=True), S('last_result', '最近结果', ro=True, list=False)],
      actions={'run': '立即运行', 'submit': '提交审批', 'approve': '批准上线', 'reject': '驳回'}),
    E('phm_prediction', '预测结果', '设备健康', [
        CODE('预测单号', auto='YC{d}{n:03}'), R('equipment', '设备', 'equipment', req=True), R('template', '设备模型', 'device_template'), S('part', '目标部件'),
        R('instance', '模型实例', 'phm_instance'), R('model', '预测模型', 'phm_model'), N('rul_days', '剩余寿命 天'), DT('fail_at', '预计失效'),
        DT('win_start', '建议维护窗口自', list=False), DT('win_end', '建议维护窗口至', list=False), EN('risk', '风险', RISK), EN('status', '处理状态', PRED_ST, default='pending', ro=True),
        S('handler', '处理人', ro=True, list=False), DT('handled_at', '处理时间', ro=True, list=False), S('result', '处理结果', list=False), N('risk_coef', '风险系数', list=False),
        N('rul_p10', 'RUL P10 天', list=False), N('rul_p90', 'RUL P90 天', list=False), I('horizon_days', '预测时域 天', list=False), S('valid_cond', '有效条件', list=False),
        EN('spares_ready', '备件就绪', {'yes': '就绪', 'short': '不足', 'na': '无对应备件'}, list=False), S('exec_window', '可执行窗口', list=False),
        S('dataset_ver', '数据集 / 特征集版本', list=False), N('completeness', '输入数据完整率', list=False), N('confidence', '数据置信度'), N('health', '健康分', list=False),
        R('reason', '处置原因', 'disposal_reason', list=False), R('suggestion', '维护建议', 'maint_suggestion', ro=True, list=False),
        EN('outcome', '验证结果', {'pending': '待判定', 'hit': '命中', 'false': '误报'}, default='pending', ro=True, list=False), DT('actual_fail_at', '实际故障时间', ro=True, list=False),
        J('series', '退化曲线', ro=True)],
      actions={'to_suggestion': '转维护建议', 'ignore': '忽略', 'false_alarm': '标记误报'}, order='-id'),
    E('health_snapshot', '健康快照', '设备健康', [
        R('equipment', '设备', 'equipment'), DT('t', '时间'), N('score', '健康分'), EN('grade', '健康等级', GRADE_H), EN('risk', '风险', RISK), S('criticality', '关键度'),
        J('contributors', '扣分明细')], internal=True, order='-t', menu=False),
    # ───────────── 诊断案例 / 维护建议 ─────────────
    E('phm_case', '诊断案例', '设备健康', [
        CODE('案例号', auto='AL{d}{n:03}'), S('title', '案例标题', req=True, search=True), R('equipment', '设备', 'equipment', req=True), I('alarms', '关联告警', ro=True, default=0),
        EN('top_level', '最高等级', {'info': '提示', 'warn': '预警', 'critical': '严重'}, ro=True), S('owner', '负责人'), EN('status', '状态', CASE_ST, default='investigating', ro=True),
        R('suggestion', '维护建议', 'maint_suggestion', ro=True), EN('conclusion', '关闭结论', {'confirmed': '确认故障已处理', 'avoided': '避免了非计划停机', 'false_alarm': '误报',
                                                                                      'watch': '继续观察'}, ro=True),
        R('reason', '处置原因', 'disposal_reason', list=False), DT('opened_at', '开立时间', ro=True), R('fault_mode', '故障模式', 'fault_mode'), S('cause', '失效原因'),
        N('confidence', '诊断置信度'), S('hypothesis', '首要假设'), T('feedback', '关闭反馈'), N('avoided_h', '避免停机 h', list=False), DT('closed_at', '关闭时间', ro=True, list=False),
        R('merged_into', '合并到', 'phm_case', ro=True, list=False), T('summary', '证据摘要', ro=True)],
      children=[('phm_case_alarm', 'case'), ('phm_case_evidence', 'case')], actions={'summarize': 'AI 汇总证据与结论', 'suggest': '提维护建议', 'close': '关闭', 'merge': '合并到其他案例'}),
    E('phm_case_alarm', '案例告警', '设备健康', [
        R('case', '诊断案例', 'phm_case', req=True), R('alarm', '报警记录', 'alarm'), R('rule', '评估规则', 'eval_rule'), DT('t', '时间'),
        EN('level', '等级', {'info': '提示', 'warn': '预警', 'critical': '严重'}), S('msg', '内容')], order='-t', menu=False),
    E('phm_case_evidence', '案例证据', '设备健康', [
        R('case', '诊断案例', 'phm_case', req=True), EN('kind', '类型', {'alarm': '告警', 'trend': '趋势', 'feature': '特征', 'prediction': '预测', 'inspection': '检查记录',
                                                                     'repair': '维修履历', 'photo': '照片', 'note': '说明'}, default='note'),
        S('content', '内容', req=True), N('value', '数值'), DT('t', '时间')], order='-t', menu=False),
    E('maint_suggestion', '维护建议', '设备健康', [
        CODE('建议号', auto='JY{d}{n:03}'), EN('stype', '类型', SUG_T, default='repair'), EN('source', '来源', {'case': '诊断案例', 'prediction': '预测结果', 'alarm': '告警',
                                                                                                  'manual': '人工'}, default='manual'),
        S('source_no', '来源单号', ro=True), R('case', '诊断案例', 'phm_case', list=False), R('prediction', '预测结果', 'phm_prediction', list=False),
        R('equipment', '设备', 'equipment', req=True), T('action', '建议动作'), EN('priority', '优先级', PRIORITY, default='normal'), DT('due', '建议完成', list=False),
        EN('status', '状态', SUG_ST, default='pending', ro=True), S('reviewer', '审核人', ro=True), DT('reviewed_at', '审核时间', ro=True, list=False),
        S('eam_doc', 'EAM 单号', ro=True), S('eam_entity', 'EAM 单据', ro=True, list=False), I('eam_id', 'EAM 单据 ID', ro=True, list=False), S('eam_status', 'EAM 状态', ro=True),
        DT('submitted_at', '提交时间', ro=True), R('reason', '驳回原因', 'disposal_reason', list=False)],
      actions={'approve': '审核通过并下发', 'reject': '驳回'}),
    # ───────────── 关键度 / 组态 ─────────────
    E('criticality_rule', '关键度评估规则', '设备健康', [
        CODE('规则编号', auto='CR{n:02}'), NAME('规则名称'), N('w_prod', '生产影响权重', default=0.35), N('w_safety', '安全影响权重', default=0.25), N('w_quality', '质量影响权重', default=0.2),
        N('w_cost', '维修成本权重', default=0.1), N('w_redund', '无冗余权重', default=0.1), N('th_a', 'A 类分数线', default=3.8), N('th_b', 'B 类分数线', default=2.6),
        S('formula', '覆盖公式', list=False, hint='可选：公式语言返回 A / B / C，变量 prod safety quality cost redund score grade safety_level'),
        EN('status', '状态', ST, default='active'), DT('evaluated_at', '最近评估', ro=True), S('result', '评估结果', ro=True)],
      actions={'evaluate': '评估全部设备'}),
    E('scada_view', '组态画面', '物联网', [
        CODE('画面编号', auto='SC{n:03}'), NAME('名称'), EN('kind', '类型', {'free': '独立组态', 'scene': '场景组态', 'template': '模板组态', 'screen': '大屏'}, default='free'),
        I('width', '宽 px', default=1600, list=False), I('height', '高 px', default=900, list=False), S('bg', '背景', default='#0f1b2d', list=False), I('refresh_s', '刷新 s', default=5, list=False),
        J('canvas', '画面'), I('devices', '关联设备数', ro=True, default=0), S('share_token', '分享令牌', ro=True, list=False), S('description', '场景描述'),
        EN('status', '状态', {'draft': '草稿', 'published': '已发布'}, default='draft')],
      actions={'share': '生成分享链接', 'unshare': '取消分享', 'copy': '复制'}),
    E('iot_firmware', '产品固件', '物联网', [
        R('platform', '平台', 'iot_platform'), S('ext_id', '固件编号'), NAME('固件名称'), S('ftype', '固件类型'), S('version', '固件版本'), R('product', '产品', 'iot_product'),
        S('url', '下载地址', list=False), EN('status', '状态', {'test': '测试', 'release': '正式'}, default='release'), S('creator', '创建人', list=False), T('description', '固件描述')]),
    E('iot_command_perm', '指令权限', '物联网', [
        S('identifier', '指令（功能标识）', req=True), R('device', '设备', 'iot_device', req=True), S('user', '用户', req=True, hint='账号'), I('times_left', '可操作次数', default=10),
        DT('valid_from', '开始时间'), DT('valid_to', '结束时间'), S('remark', '备注')]),
    E('iot_command_log', '指令记录', '物联网', [
        R('device', '设备', 'iot_device'), S('identifier', '指令'), S('value', '参数值'), S('user', '用户'), DT('t', '时间'), S('result', '结果')], internal=True, order='-t'),
]

_lc('phm_model', publish=['draft', 'retired'], retire=['published'], batch_instances=['published'])
_lc('phm_instance', 'approval', submit=['draft', 'rejected'], approve=['pending'], reject=['pending'])
_lc('phm_prediction', to_suggestion=['pending'], ignore=['pending'], false_alarm=['pending', 'suggested'])
_lc('phm_case', summarize=['investigating', 'suggested'], suggest=['investigating'], close=['investigating', 'suggested'], merge=['investigating', 'suggested'])
_lc('maint_suggestion', approve=['pending'], reject=['pending'])
_lc('phm_feature', ai_formula=['draft', 'active'], revise=['active', 'obsolete'])
_af('phm_prediction', 'ignore', _f('reason', '处置原因', 'ref', ref='disposal_reason'), _f('note', '说明'))
_af('phm_prediction', 'false_alarm', _f('reason', '处置原因', 'ref', ref='disposal_reason'), _f('note', '说明'))
_af('phm_prediction', 'to_suggestion', _f('stype', '建议类型', 'enum', enum=SUG_T, default='replace'))
_af('phm_case', 'close', _f('conclusion', '关闭结论', 'enum', enum={'confirmed': '确认故障已处理', 'avoided': '避免了非计划停机', 'false_alarm': '误报', 'watch': '继续观察'},
                            default='avoided'), _f('reason', '处置原因', 'ref', ref='disposal_reason'), _f('avoided_h', '避免停机 h', 'float'), _f('feedback', '关闭反馈', 'text'))
_af('phm_case', 'merge', _f('target', '合并到案例', 'ref', ref='phm_case'))
_af('phm_case', 'suggest', _f('stype', '建议类型', 'enum', enum=SUG_T, default='repair'), _f('action', '建议动作', 'text'))
_af('maint_suggestion', 'reject', _f('reason', '驳回原因', 'ref', ref='disposal_reason'), _f('note', '说明'))
_af('phm_feature', 'ai_formula', _f('text', '一句话描述特征，如：最近 24 小时主轴振动的峰峰值', 'text'))
_af('phm_instance', 'reject', _f('note', '驳回原因'))
_af('iot_device', 'invoke', _f('identifier', '指令（功能标识）'), _f('value', '参数值'))
_af('iot_device', 'map', _f('equipment', '设备台账', 'ref', ref='equipment'))


def extend(entities: list):
    """把本主题的实体加进 ENTITIES，并给已有实体补字段 / 子表 / 动作（只追加，不改原定义的含义）。"""
    by = {e.name: e for e in entities}
    entities.extend(ENTITIES_EAM_P1)
    entities.extend(ENTITIES_EAM_P2)

    def add(ent, *fields):
        have = {f.name for f in by[ent].fields}
        by[ent].fields.extend(f for f in fields if f.name not in have)

    def kids(ent, *ch):
        for x in ch:
            if x not in by[ent].children:
                by[ent].children.append(x)
    # 设备台账（L331）：分类、别名、品牌、规格、等级、安全等级、责任部门 / 人、所属车间、厂家、FastBee、资产编号、累计运行
    add('equipment', R('category', _tr('设备分类'), 'equip_category'), S('alias', _tr('设备别名'), list=False), S('brand', _tr('品牌名称'), list=False),
        S('spec', _tr('规格型号'), list=False), EN('grade', _tr('设备等级'), GRADE, list=False), EN('safety_level', _tr('安全等级'), SAFETY_LV, list=False),
        S('dept', _tr('责任部门'), list=False), R('owner', _tr('责任人'), 'employee', list=False), R('workshop', _tr('所属车间'), 'workshop', list=False),
        R('manufacturer', _tr('厂家'), 'manufacturer', list=False), S('fastbee_id', _tr('外部平台设备 ID'), list=False), S('asset_no', _tr('资产编号'), list=False),
        N('run_hours', _tr('累计运行 h'), list=False))
    kids('equipment', ('equip_struct', 'equipment'), ('fault_report', 'equipment'))
    # 设备模型（P1070）：设备类型模板补分类、别名、品牌、规格、等级、安全等级、厂家、状态
    add('device_template', R('category_ref', _tr('设备分类'), 'equip_category'), S('alias_name', _tr('设备别名')), S('brand', _tr('品牌名称')), S('spec', _tr('规格型号')),
        EN('grade', _tr('设备等级'), GRADE), EN('safety_level', _tr('安全等级'), SAFETY_LV), R('manufacturer', _tr('厂家'), 'manufacturer', list=False),
        EN('status', _tr('状态'), ST, default='active'))
    # 维护团队（P1076 L402）：班组补类型、别名、所属车间、状态、人数
    # 维护团队（P1076 L402）：班组补别名、所属组织、负责人、团队人数（按员工自动算）、状态；“维护团队”用班组类别区分（生产执行主题的 team_category）
    add('team', B('is_maint', _tr('维护团队'), default=False), S('alias', _tr('维护团队别名')), R('workshop', _tr('所属组织'), 'workshop', list=False), R('leader_emp', _tr('团队负责人'), 'employee', list=False),
        I('members', _tr('团队人数'), ro=True), EN('status', _tr('状态'), {'active': _tr('启用'), 'disabled': _tr('禁用')}, default='active'),
        S('created_by', _tr('创建人'), ro=True, list=False))
    # 备件（P1077 L403）：类型、启用、厂家
    add('spare_part', R('ptype', _tr('备件类型'), 'spare_type'), B('active', _tr('启用'), default=True), R('manufacturer', _tr('厂家'), 'manufacturer', list=False))
    # 备件入库（L357）：入库类型、来源单号、供应商、仓库、验收人、金额、状态（待验收的不过账）；领用申请出库也记在这里
    add('spare_txn', EN('in_type', _tr('入库类型'), {'purchase': _tr('采购入库'), 'return': _tr('退库'), 'repaired': _tr('修复入库'), 'other': _tr('其他')}, list=False),
        S('src_no', _tr('来源单号'), list=False), S('supplier', _tr('供应商'), list=False), R('warehouse', _tr('仓库'), 'warehouse', list=False),
        S('acceptor', _tr('经办/验收'), list=False), N('amount', _tr('金额'), ro=True, list=False),
        EN('status', _tr('状态'), {'draft': _tr('待验收'), 'posted': _tr('已过账')}, list=False), R('spare_request', _tr('领用申请'), 'spare_request', list=False))
    by['spare_txn'].actions.setdefault('accept', _tr('验收入库'))
    # 模具 / 工装台账（P1048 P1049 P1051）
    add('tooling', R('category', _tr('模具分类'), 'tooling_category', list=False), S('set_no', _tr('套号'), list=False),
        S('auth_no', _tr('客户授权编号'), list=False),
        EN('acquire', _tr('取得方式'), {'purchase': _tr('采购'), 'self_made': _tr('自制'), 'customer': _tr('客户提供'), 'transfer': _tr('调拨')}, list=False),
        I('cavities_cust', _tr('客户认定穴数'), list=False), EN('life_unit', _tr('寿命计量'), LIFE_UNIT, default='shots', list=False),
        D('check_valid_to', _tr('点检有效期至'), list=False), EN('check_status', _tr('点检状态'), {'valid': _tr('有效'), 'expiring': _tr('临近到期'), 'expired': _tr('已过期')},
                                                                   ro=True, list=False),
        EN('life_level', _tr('寿命档位'), {'ok': _tr('正常'), 'watch': _tr('关注'), 'yellow': _tr('黄警'), 'red': _tr('红警')}, ro=True, list=False),
        DT('published_at', _tr('发布到主数据中心'), ro=True, list=False))
    for f in by['tooling'].fields:
        if f.name == 'status' and f.enum is not None:
            for k, v in (('accepting', _tr('验收中')), ('to_remove', _tr('待移出')), ('out', _tr('在外')), ('disabled', _tr('禁用'))):
                f.enum.setdefault(k, v)
    by['tooling'].actions.update({'publish': _tr('发布到主数据中心')})
    # 模具类型（P1079 L405）：生产执行主题的工装类型（tooling_type）补分类、适用工序、关键规格、寿命计量、默认设计寿命、状态；“设置计数器”把保养周期套到该类型的模具
    add('tooling_type', R('category', _tr('所属分类'), 'tooling_category'), R('process', _tr('适用工序'), 'process'), S('key_spec', _tr('关键规格')),
        EN('life_unit', _tr('寿命计量'), LIFE_UNIT, default='shots'), I('default_life', _tr('默认设计寿命')), EN('status', _tr('状态'), ST, default='active'))
    by['tooling_type'].actions.setdefault('set_counter', _tr('设置计数器'))

    kids('tooling', ('tooling_txn', 'tooling'))
    # 点检保养计划（P1020 L333 P1026 L339）：巡检类型、模板、路线、级别、频率、执行时间、有效期、团队、执行人、生成规则、下次生成、工单数、状态
    for f in by['maint_plan'].fields:
        if f.name == 'mtype' and f.enum is not None:
            f.enum.setdefault('patrol', _tr('巡检'))
    add('maint_plan', R('tpl', _tr('关联模板'), 'check_template'), R('route', _tr('绑定巡检路线'), 'patrol_route'), EN('level', _tr('保养级别'), MAINT_LV, list=False),
        EN('freq', _tr('执行频率'), FREQ, hint=_tr('空 = 老的按周期手工执行；填了就到点自动生成工单')), I('weekday', _tr('星期几'), list=False, hint=_tr('每周：1～7')),
        I('monthday', _tr('每月几日'), list=False), S('exec_time', _tr('执行时间'), default='08:00', hint='HH:MM'), D('valid_from', _tr('有效期自'), list=False),
        D('valid_to', _tr('有效期至')), R('team', _tr('维护团队'), 'team'), S('executors', _tr('执行人员')), I('due_hours', _tr('完成时限 h'), default=8, list=False),
        EN('gen_rule', _tr('生成规则'), {'by_equipment': _tr('按设备生成'), 'by_route': _tr('按路线生成')}, default='by_equipment', list=False),
        DT('next_gen', _tr('下次生成'), ro=True), I('orders', _tr('工单数'), ro=True, default=0), EN('status', _tr('状态'), PLAN_ST, default='active'))
    by['maint_plan'].actions.update({'enable': _tr('启用'), 'disable': _tr('停用'), 'generate': _tr('立即生成工单')})
    kids('maint_plan', ('maint_plan_eq', 'plan'))
    # 点检保养记录 = 点检 / 巡检 / 保养工单（P1021 L334 P1027 L338 P1035 L348；记录视图 P1023 L336 P1029 L343）
    add('maint_record', EN('kind', _tr('类型'), KIND), EN('source', _tr('来源'), ORDER_SRC), EN('status', _tr('状态'), ORDER_ST, ro=True),
        R('tpl', _tr('检查模板'), 'check_template', list=False), R('route', _tr('巡检路线'), 'patrol_route'), EN('level', _tr('保养级别'), MAINT_LV, list=False),
        DT('plan_time', _tr('计划时间')), DT('due_time', _tr('截止时间'), list=False), DT('start_time', _tr('执行开始'), ro=True, list=False), DT('end_time', _tr('完成时间'), ro=True),
        R('team', _tr('维护团队'), 'team', list=False), S('reviewer', _tr('复核人'), ro=True, list=False), DT('reviewed_at', _tr('复核时间'), ro=True, list=False),
        S('review_note', _tr('复核意见'), list=False), I('items_total', _tr('检查项'), ro=True), I('abnormal', _tr('异常项'), ro=True), S('progress', _tr('路线进度'), ro=True, list=False),
        I('equip_count', _tr('覆盖设备'), ro=True, list=False), N('work_hours', _tr('工时 h'), list=False),
        EN('record_status', _tr('记录状态'), REC_ST, ro=True), R('fault_report', _tr('故障申报'), 'fault_report', ro=True, list=False))
    by['maint_record'].actions.update({'start': _tr('开始执行'), 'submit': _tr('提交'), 'review': _tr('复核通过'), 'reject': _tr('复核驳回'), 'void': _tr('作废'),
                                       'cancel': _tr('取消'), 'to_fault': _tr('转故障申报'), 'to_spare': _tr('领用备件')})
    kids('maint_record', ('check_result', 'wo'), ('rectification', 'wo'), ('spare_txn', 'maint_record'))
    # 标准作业库（P1063 L375）：知识库的作业指导书补结构化字段（作业类型、适用设备模型、标准工时、备件定额、安全要求、检查项）；
    # 发布状态沿用生产执行主题的“发布状态”（esop_status），版本沿用知识库的版本
    add('kb_doc', EN('sop_type', _tr('作业类型'), {'spot': _tr('点检'), 'patrol': _tr('巡检'), 'maint': _tr('保养'), 'repair': _tr('维修'), 'other': _tr('其他')}, list=False),
        R('sop_template', _tr('适用设备模型'), 'device_template', list=False), N('std_hours', _tr('标准工时 h'), list=False), T('spare_quota', _tr('备件定额')),
        S('safety_req', _tr('安全要求'), list=False), T('check_items', _tr('检查项')))
    by['kb_doc'].actions.update({'sop_copy': _tr('复制为新版本'), 'sop_to_template': _tr('生成检查模板')})
    # 维修工单（L350 维修申请 / L354 维修记录）
    add('repair_order', EN('src_biz', _tr('来源业务'), {'fault': _tr('故障申报'), 'spot': _tr('点检'), 'patrol': _tr('巡检'), 'maint': _tr('保养'), 'phm': _tr('PHM 建议'),
                                                         'manual': _tr('人工')}, list=False),
        R('fault_report', _tr('来源故障'), 'fault_report', list=False), R('src_wo', _tr('来源工单'), 'maint_record', list=False),
        EN('req_type', _tr('申请类型'), {'breakdown': _tr('故障维修'), 'emergency': _tr('紧急抢修'), 'improve': _tr('改善维修'), 'outsource': _tr('委外维修')}, list=False),
        R('team', _tr('维护团队'), 'team', list=False), S('reviewer', _tr('审核人'), ro=True, list=False), DT('expect_by', _tr('期望完成'), list=False),
        EN('approval', _tr('审批状态'), APPROVAL, ro=True, list=False), S('node', _tr('当前审批节点'), ro=True, list=False), R('symptom', _tr('故障代码'), 'fault_code', list=False),
        N('work_hours', _tr('实际工时 h'), list=False), S('executors', _tr('执行人员'), list=False), N('labor_cost', _tr('人工费'), list=False),
        N('parts_cost', _tr('备件费'), ro=True, list=False), N('outsource_cost', _tr('外委费'), list=False), N('total_cost', _tr('维修费用'), ro=True, list=False))
    by['repair_order'].actions.update({'submit_req': _tr('提交申请'), 'approve': _tr('审批通过'), 'reject_req': _tr('驳回申请'), 'to_spare': _tr('领用备件')})
    kids('repair_order', ('spare_txn', 'repair_order'), ('spare_request', 'repair_order'))
    # ── 二期 ──
    # 设备：关键度五个维度（1～5 分，空 = 按设备等级 / 安全等级推）、关键度、健康分
    add('equipment', I('crit_prod', _tr('生产影响'), list=False), I('crit_safety', _tr('安全影响'), list=False), I('crit_quality', _tr('质量影响'), list=False),
        I('crit_cost', _tr('维修成本'), list=False), I('crit_redund', _tr('无冗余'), list=False), EN('criticality', _tr('关键度'), {'A': 'A', 'B': 'B', 'C': 'C'}, ro=True, list=False),
        N('crit_score', _tr('关键度得分'), ro=True, list=False), N('health_score', _tr('健康分'), ro=True, list=False), EN('health_grade', _tr('健康等级'), GRADE_H, ro=True, list=False))
    # 价值核算参数（P789）：费率加“停机损失”类型 + 层级对象（工厂 / 车间 / 产线 / 设备）
    for f in by['cost_rate'].fields:
        if f.name == 'kind' and f.enum is not None:
            f.enum.setdefault('downtime', _tr('停机损失'))
        if f.name == 'basis' and f.enum is not None:
            f.enum.setdefault('downtime_hour', _tr('每小时停机损失'))
    add('cost_rate', EN('level', _tr('层级'), {'plant': _tr('工厂'), 'workshop': _tr('车间'), 'line': _tr('产线'), 'equipment': _tr('设备')}, list=False),
        R('workshop', _tr('车间'), 'workshop', list=False), R('line', _tr('产线'), 'line', list=False), S('currency', _tr('币别'), default='CNY', list=False))
    # 维修工单 / 点检保养工单：来自哪条维护建议（回写 EAM 单号与状态用）
    add('repair_order', R('suggestion', _tr('维护建议'), 'maint_suggestion', ro=True, list=False))
    add('maint_record', R('suggestion', _tr('维护建议'), 'maint_suggestion', ro=True, list=False))
