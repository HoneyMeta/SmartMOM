"""生产执行（MES）的实体：排班 / 技能资质 / 计件、换班交接、派工与暂停、工序流转、生产批次、生产计划、用料清单、生产入库与退料申请、
工单变更、开工预检与客户遏制、上料防错、防错验证与旁路、样品、联系组 / 告警人员 / 安灯路由、编号规则、料箱、物料分类、工站类别、工装类型、
作业指导推送与阅读确认、工艺参数包、终端与登录策略、环境监测、现场调度收件箱、协同日志。

schema.py 在建表之前调用 extend(ENTITIES)：把这里的实体加进去，并给已有实体补字段 / 动作（只追加，不改原定义的含义）。
业务逻辑在 smartmom/mes_ext/；迁移 migrations/v0700_mes_ext.py。
"""
from .i18n import _tr
from .schema import B, CODE, D, DT, E, EN, I, J, N, NAME, R, S, T  # noqa: F401  （schema 正在初始化：这里只取它已定义的辅助函数）

# 模块（中文名 → 权限键）：perms.MODULE_KEYS 合并这张表
MODULES = {'生产执行': 'mes', '人员排班': 'roster', '现场防错': 'errorproof', '安灯通知': 'andonx', '料箱管理': 'box', '作业规范': 'esop',
           '现场终端': 'terminal', '环境监测': 'envmon'}

# 默认角色在这些模块里的写权限（perms.DEFAULT_ROLES 合并；迁移 v0700 给已有库的内置角色补上）。所有人仍有 *.read。
ROLE_GRANTS = {
    'planner': ['mes.*', 'execution.report.correct', 'roster.shift_plan.*', 'roster.shift_plan_team.*', 'roster.shift_roster.*', 'roster.station_auth.read'],
    'leader': ['mes.*', 'execution.report.correct', 'roster.*', 'errorproof.*', 'andonx.*', 'box.*', 'esop.esop_read.*', 'quality.mes_sample.*', 'mes.board.*'],
    'operator': ['mes.op_pause.*', 'mes.process_transfer.create', 'mes.process_transfer.post', 'mes.process_transfer.receive', 'mes.wms_request.create',
                 'mes.wms_request.submit', 'mes.feed.scan', 'roster.shift_handover.*', 'roster.handover_item.*', 'errorproof.start_check.create',
                 'errorproof.ep_device.verify', 'errorproof.ep_device.fail', 'box.box.load', 'box.box.unload', 'box.box.move', 'esop.esop_read.*'],
    'qc': ['errorproof.*', 'quality.mes_sample.*', 'quality.containment.*', 'mes.prod_lot.hold'],
    'maint': ['errorproof.ep_device.*', 'errorproof.ep_verify.*', 'envmon.*', 'terminal.*'],
    'warehouse': ['box.*', 'mes.wms_request.*', 'mes.wo_bom.*', 'mes.mat_lot.*'],
    'engineer': ['esop.*', 'errorproof.*', 'mes.wo_change.*', 'mes.param_pack.*', 'master.ws_category.*', 'master.material_category.*'],
}

ROTATION = {'fixed': '白班（固定班）', 'two': '两班倒', 'three': '三班倒', 'four_three': '四班三运转'}
ROTATE_BY = {'day': '按天', 'week': '按周', 'month': '按月'}
ROSTER_KIND = {'work': '上班', 'rest': '休息', 'duty': '值班', 'overtime': '加班', 'leave': '请假'}
PAUSE_CAT = {'plan_change': '计划 · 换模', 'plan_maint': '计划 · 保养', 'wait_mat': '非计划 · 等料', 'people': '非计划 · 人员', 'abn_eq': '异常 · 设备',
             'abn_q': '异常 · 质量'}
REJECT_REASON = {'mold': '模具未到位', 'equipment': '设备异常', 'material': '物料未齐套', 'doc': '工艺资料缺失', 'people': '人员不足', 'plan': '计划有误'}
DISPATCH_ST = {'pending': '待派工', 'sent': '已派工', 'accepted': '已接收', 'rejected': '已拒收', 'paused': '已暂停', 'terminated': '已终止'}
CHECK_RESULT = {'pass': '通过', 'warn': '警告·可继续', 'fail': '异常·停机', 'waived': '班长豁免'}
FEED_RESULT = {'ok': '匹配', 'wrong': '拦截 · 料号不符', 'expired': '拦截 · 效期', 'uncert': '拦截 · 认证', 'hold': '拦截 · 冻结批次',
               'nolot': '拦截 · 批次不存在'}
CHANNELS_HINT = '逗号分隔：inbox 站内信、sms 短信、voice 语音、wechat 企业微信、dingtalk 钉钉'
ENABLE = {'on': '启用', 'off': '停用'}
TRAINING = {'none': '—', 'planned': '已安排', 'done': '已完成'}
ESOP_ST = {'draft': '草稿', 'review': '审核中', 'published': '已发布', 'disabled': '已停用'}

ENTITIES_MES = [
    # ---------------- 人员排班 ----------------
    E('team_category', '班组类别', '人员排班', [
        CODE('类别编号'), NAME('类别名称'), EN('pay_rule', '计薪规则', {'piece': '计件', 'hourly': '计时', 'monthly': '月薪', 'mixed': '计件 + 计时'}, default='piece'),
        N('ot_rate', '默认 OT 倍率', default=1.5), R('line', '所属产线', 'line'), S('icon', '图标', list=False), I('sort', '排序', default=0), S('remark', '备注')], order='sort'),
    E('shift_plan', '排班计划', '人员排班', [
        CODE('计划编号', auto='PB{d}{n:02}'), NAME('计划名称'), R('category', '班组类型', 'team_category'), R('line', '所属产线', 'line'),
        D('start_date', '开始日期', req=True), D('end_date', '结束日期', req=True), EN('rotation', '轮班方式', ROTATION, default='three'),
        EN('rotate_by', '倒班方式', ROTATE_BY, default='week'), I('rotate_n', '倒班周期', default=1, list=False, hint='每 N 天 / 周 / 月倒一次班'),
        S('shift_order', '班次顺序', list=False, hint='班次编码，逗号或顿号分隔（保存时检查编码存在）；空 = 按开始时间排的启用班次'),
        S('rest_days', '休息日', list=False, hint='周几休息，1–7 逗号分隔，如 7 或 6,7；空 = 不休'),
        I('people', '人数', ro=True), N('saturation', '任务饱和度 %', ro=True),
        EN('status', '单据状态', {'draft': '草稿', 'active': '已确认', 'expired': '已到期', 'disabled': '已停用'}, default='draft', ro=True),
        DT('generated_at', '生成时间', ro=True, list=False), T('remark', '备注')],
      children=[('shift_plan_team', 'plan')],
      actions={'generate': '生成排班', 'activate': '确认生效', 'disable': '停用', 'allocate': '分配任务'}),
    E('shift_plan_team', '排班班组', '人员排班', [
        R('plan', '排班计划', 'shift_plan', req=True), I('seq', '顺序', default=1), R('team', '班组', 'team', req=True),
        R('first_shift', '起始班次', 'shift', hint='第一个周期上的班；空 = 按顺序错开')], order='seq', menu=False),
    E('shift_roster', '排班明细', '人员排班', [
        D('day', '日期', req=True), R('team', '班组', 'team'), R('employee', '人员', 'employee', hint='空 = 整个班组'), R('shift', '班次', 'shift'),
        EN('kind', '类型', ROSTER_KIND, default='work'), R('workstation', '工作站', 'workstation', list=False), N('hours', '工时 h'),
        R('plan', '排班计划', 'shift_plan', ro=True), S('remark', '备注', list=False)], order='day'),
    E('station_auth', '工作站授权', '人员排班', [
        R('employee', '员工', 'employee', req=True), R('workstation', '工作站', 'workstation', req=True),
        EN('level', '等级', {'1': '学徒（需带教）', '2': '熟练', '3': '骨干', '4': '可带教'}, default='2'), S('cert_no', '证书编号'), D('auth_date', '授权日期'),
        D('valid_until', '有效期至'), S('auth_by', '授权人'), EN('status', '状态', {'valid': '有效', 'expiring': '即将到期', 'expired': '已过期', 'revoked': '已撤销'},
                                                                   default='valid', ro=True),
        EN('training', '续证培训', {'none': '—', 'planned': '已安排', 'done': '已完成'}, default='none', ro=True), D('training_date', '培训日期', list=False)],
      order='employee', actions={'renew': '续证培训', 'renew_done': '培训完成', 'revoke': '撤销授权'}),
    E('piece_rate', '计件单价', '人员排班', [
        R('process', '工序', 'process'), R('product', '产品', 'material', hint='空 = 该工序所有产品'), N('price', '单价', req=True), S('currency', '币种', default='CNY'),
        D('effective', '生效日期'), S('maintainer', '维护人'), EN('status', '状态', ENABLE, default='on')], order='process', actions={'disable': '停用'}),
    E('shift_handover', '换班交接', '人员排班', [
        CODE('交接单号', auto='JJ{d}{n:03}'), S('workstations', '工作站', search=True), D('day', '日期'), R('shift', '班次', 'shift'),
        R('from_emp', '交班人', 'employee'), R('to_emp', '接班人', 'employee'), I('qty_good', '当班产量'), I('qty_ng', '不良'), N('yield_pct', '良率 %'),
        N('oee', 'OEE %', list=False), S('attendance', '出勤'), T('items', '遗留事项'), I('open_items', '遗留数', ro=True),
        EN('status', '交接状态', {'draft': '填写中', 'handed': '待接班', 'done': '已完成', 'pending': '有遗留', 'missed': '漏交接', 'closed': '已关闭'},
           default='draft', ro=True),
        DT('handed_at', '交班时间', ro=True), DT('received_at', '交接时间', ro=True), S('from_sign', '交班签名', ro=True, list=False),
        S('to_sign', '接班签名', ro=True, list=False), R('ncr', 'QMS 跟踪', 'ncr', ro=True, list=False), T('summary', '交接摘要', ro=True), J('lines', '交接清单', ro=True)],
      children=[('handover_item', 'handover')],
      actions={'submit': '提交并锁定（交班签名）', 'confirm': '确认接班', 'to_qms': '转 QMS 跟踪', 'close': '关闭'}),
    E('handover_item', '遗留事项', '人员排班', [
        R('handover', '交接单', 'shift_handover', req=True), S('workstation', '工作站'),
        EN('kind', '类型', {'task': '未完成任务', 'quality': '质量问题', 'equipment': '设备问题', 'material': '物料', 'safety': '安全', 'other': '其他'}, default='task'),
        S('content', '事项', req=True), R('raised_by', '提出人', 'employee'), DT('raised_at', '提出时间'), DT('due', '预计处理时间'), R('owner', '负责接班人', 'employee'),
        EN('status', '状态', {'open': '待处理', 'doing': '处理中', 'done': '已处理'}, default='open'), S('note', '处理说明', list=False)],
      menu=False, actions={'start': '开始处理', 'done': '处理完成'}),

    # ---------------- 生产执行 ----------------
    E('production_plan', '生产计划', '生产执行', [
        CODE('生产计划编号', auto='PP{d}{n:03}'), NAME('生产计划名称'),
        EN('source', '生产计划来源', {'sales': '销售订单', 'forecast': '需求预测', 'stock': '备库', 'manual': '手工'}, default='manual'),
        S('so_code', '关联销售订单', search=True), I('so_id', '销售订单 ID', list=False),
        EN('ptype', '计划生产类型', {'normal': '正常生产', 'rework': '返工', 'trial': '试制', 'outsource': '委外'}, default='normal'),
        R('product', '产品', 'material', req=True), S('model', '型号', list=False), S('spec', '规格', list=False), S('barcode', '条码', list=False), S('unit', '单位'),
        I('lead_days', '提前期 天', default=0), N('qty', '需求数量', req=True), D('due', '需求日期'), N('qty_wo', '已下达数量', ro=True, default=0),
        EN('status', '状态', {'draft': '草稿', 'confirmed': '已确认', 'partial': '部分下达', 'released': '已下达', 'closed': '已关闭'}, default='draft', ro=True),
        S('wo_codes', '生成工单', ro=True), T('remark', '备注')],
      actions={'confirm': '确认', 'to_wo': '生成工单', 'close': '关闭'}),
    E('op_pause', '暂停记录', '生产执行', [
        CODE('暂停单号', auto='ZT{d}{n:03}'), R('wo_op', '工序任务', 'wo_op'), R('work_order', '工单', 'work_order'), R('equipment', '设备', 'equipment'),
        S('station', '工作站'), EN('category', '暂停原因', PAUSE_CAT, default='plan_change'), S('reason', '说明'), I('expect_min', '预计时长 min'),
        DT('start', '开始'), DT('end', '结束'), N('minutes', '实际时长 min', ro=True), R('andon', '安灯', 'andon', ro=True), S('by', '操作人'),
        EN('status', '状态', {'paused': '暂停中', 'resumed': '已恢复'}, default='paused', ro=True)],
      order='-start', actions={'resume': '恢复生产'}),
    E('wo_change', '工单变更', '生产执行', [
        CODE('变更编号', auto='CHG{d}{n:03}'), S('title', '变更标题', req=True, search=True),
        EN('doc_type', '单据类型', {'work_order': '生产工单', 'wo_op': '派工任务', 'production_plan': '生产计划'}, default='work_order', req=True),
        S('doc_code', '变更单据号', req=True, search=True, hint='工单号 / 生产计划编号；派工任务写 工单号-工序顺序，如 WO261128001-20'),
        EN('source', '变更来源', {'customer': '客户', 'plan': '计划', 'engineering': '工程', 'quality': '质量', 'other': '其他'}, default='plan'),
        EN('category', '变更分类', {'qty': '数量', 'date': '交期 / 时间', 'priority': '优先级', 'route': '工艺路线', 'assignee': '派工对象', 'other': '其他'}, default='qty'),
        N('new_qty', '变更后数量', list=False), DT('new_due', '变更后交期', list=False), I('new_priority', '变更后优先级', list=False),
        R('new_route', '变更后工艺路线', 'route', list=False), R('new_assignee', '变更后派工对象', 'employee', list=False),
        T('content', '变更内容'), T('reason', '变更原因'), S('applicant', '发起人'), DT('applied_at', '申请时间'),
        EN('status', '状态', {'approving': '审批中', 'effective': '已生效', 'rejected': '已驳回'}, default='approving', ro=True),
        J('before', '变更前', ro=True), J('after', '变更后', ro=True), S('approver', '审批人', ro=True), DT('written_at', '反写时间', ro=True), S('note', '审批意见', list=False)],
      actions={'approve': '批准并反写', 'reject': '驳回'}),
    E('process_transfer', '工序流转', '生产执行', [
        CODE('工序流转单编号', auto='LZ{d}{n:03}'), S('name', '工序流转单名称'), S('lot', '生产批号', search=True), R('work_order', '生产工单', 'work_order', req=True),
        R('from_op', '当前工序', 'wo_op', req=True), R('to_op', '下一道工序', 'wo_op'), N('qty', '流转数量', req=True),
        N('qty_plan', '计划生产数量', ro=True), N('qty_sched', '排产数量', ro=True), N('qty_reported', '报工数量', ro=True), DT('due', '计划完成日期', ro=True),
        S('pp_code', '计划生产编号', ro=True), EN('status', '状态', {'draft': '草稿', 'posted': '已流转', 'received': '已接收', 'cancelled': '已取消'}, default='draft', ro=True),
        S('by', '经办人'), DT('time', '流转时间', ro=True), S('received_by', '接收人', ro=True, list=False)],
      actions={'post': '确认流转', 'receive': '接收', 'cancel': '取消'}),
    E('prod_lot', '生产批次', '生产执行', [
        CODE('批次号'), S('source_lot', '来源批次'), R('parent', '上级批次', 'prod_lot', list=False), R('work_order', '工单', 'work_order'), R('product', '产品', 'material'),
        N('qty', '数量', req=True), EN('mode', '方式', {'new': '新建', 'split': '拆分', 'merge': '合并'}, default='new', ro=True), D('day', '日期'),
        EN('status', '状态', {'wip': '在制', 'split': '已拆分', 'merged': '已合并', 'hold': '冻结', 'done': '已完工'}, default='wip', ro=True),
        J('sources', '合并来源', ro=True), R('hold', '隔离单', 'lot_hold', ro=True, list=False), S('remark', '备注', list=False)],
      actions={'split': '拆分', 'merge': '合并', 'hold': '隔离单', 'finish': '完工'}),
    E('wo_bom', '用料清单', '生产执行', [
        R('work_order', '工单', 'work_order', req=True), R('wo_op', '投入工序', 'wo_op'), R('material', '物料', 'material', req=True), S('spec', '规格', list=False),
        S('unit', '单位'), EN('issue_mode', '发料方式', {'pick': '领料', 'backflush': '倒冲扣料', 'line': '线边直取'}, default='pick'), N('loss_pct', '损耗率 %', default=0),
        N('std_qty', '标准用量'), N('need', '需求量'), N('issued', '已领', ro=True, default=0), N('consumed', '已消耗', ro=True, default=0),
        N('balance', '线边结余', ro=True, default=0), N('to_issue', '待领', ro=True, default=0), R('warehouse', '发料仓', 'warehouse'), R('line_wh', '线边仓', 'warehouse', list=False),
        S('lots', '投料批次'), R('substitute', '替代料', 'material', list=False),
        EN('status', '状态', {'unreleased': '未下达', 'to_issue': '待领', 'issuing': '领料中', 'partial': '部分', 'done': '已领齐', 'backflush': '倒冲扣料'},
           default='to_issue', ro=True), S('remark', '变更说明', list=False)],
      order='work_order', actions={'issue': '领料', 'change': '变更', 'substitute': '替代'}),
    E('wms_request', '入库 / 退料申请', '生产执行', [
        CODE('申请号', auto='WMS{d}{n:03}'), EN('kind', '类型', {'gr': '生产入库（GR）', 'return': '余料退回', 'ng_return': '不良退料', 'scrap': '报废退库'}, default='gr', req=True),
        R('work_order', '工单', 'work_order', req=True), R('material', '物料', 'material'), N('qty', '数量'), R('warehouse', '仓库', 'warehouse'), S('lot', '批次'),
        EN('wms_status', 'WMS 状态', {'draft': '草稿', 'submitted': '已提交', 'confirmed': 'WMS 已确认', 'done': '已执行', 'rejected': '已驳回'}, default='draft', ro=True),
        DT('submitted_at', '提交时间', ro=True), DT('done_at', '执行时间', ro=True, list=False), S('wms_ref', 'WMS 单号', ro=True), S('msg', 'WMS 回执', ro=True, list=False),
        S('by', '申请人'), S('remark', '备注', list=False)],
      actions={'submit': '提交 WMS', 'execute': '内置仓库执行', 'reject': '驳回'}),
    E('mat_lot', '物料批次档案', '生产执行', [
        S('lot', '批次', req=True, search=True), R('material', '物料', 'material'), S('supplier', '供应商'), D('mfg_date', '生产日期'), D('expiry', '效期至'),
        N('qty', '数量'), EN('status', '状态', {'ok': '正常', 'hold': '冻结', 'expired': '过期'}, default='ok'), S('remark', '备注', list=False)], order='lot'),
    E('floor_msg', '现场消息', '生产执行', [
        S('station', '工作站'), S('from_user', '发起人'), S('to_role', '接收角色'), EN('kind', '类型', {'text': '文字', 'andon': '安灯', 'video': '视频', 'system': '系统'}, default='text'),
        S('title', '标题'), T('content', '内容'), R('andon', '安灯', 'andon'), EN('level', '优先级', {'p0': 'P0 阻塞', 'p1': 'P1 警告', 'p2': '一般'}, default='p2'),
        EN('status', '状态', {'new': '待响应', 'doing': '处理中', 'done': '已处理', 'auto': '已自动处理'}, default='new'), B('read', '已读', default=False),
        T('reply', '回复'), S('replied_by', '回复人'), S('assignee', '转派给'), DT('time', '时间'), DT('replied_at', '回复时间', list=False)], internal=True, order='-id'),
    E('collab_log', '协同日志', '生产执行', [
        R('work_order', '工单', 'work_order'), S('workshop', '车间'), EN('kind', '类型', {'urge': '催办', 'push': '推送至现场', 'note': '记录', 'bottleneck': '瓶颈识别'}, default='note'),
        T('content', '内容'), S('to_role', '接收角色'), S('by', '记录人'), DT('time', '时间')], internal=True, order='-id'),

    # ---------------- 质量（样品、客户遏制） ----------------
    E('mes_sample', '样品', '质量管理', [
        CODE('样品编号', auto='YP{d}{n:03}'), R('product', '产品', 'material'), S('lot', '批次'),
        EN('stype', '类型', {'first': '首件样', 'retain': '留样', 'seal': '封样', 'customer': '客户样', 'limit': '限度样'}, default='retain'), I('qty', '数量', default=1),
        S('location', '存放位置'), S('keeper', '保管人'), D('retain_until', '留存期限'),
        EN('status', '状态', {'stock': '在库', 'inspect': '送检中', 'destroyed': '已销毁'}, default='stock', ro=True),
        S('inspect_to', '送检单位', list=False), DT('sent_at', '送检时间', list=False, ro=True), DT('back_at', '归还时间', list=False, ro=True), S('remark', '备注', list=False)],
      actions={'send': '送检', 'back': '归还', 'destroy': '销毁'}),
    E('containment', '客户遏制', '质量管理', [
        CODE('遏制单号', auto='EZ{d}{n:03}'), S('customer', '客户', req=True, search=True), R('product', '产品', 'material'), S('lots', '批次'),
        R('complaint', '客户投诉', 'complaint', list=False), EN('level', '遏制级别', {'cs1': 'CS1 一级遏制', 'cs2': 'CS2 二级遏制'}, default='cs1'),
        T('reason', '原因'), T('measures', '遏制措施', hint='开工预检时要求操作工确认，如 100% 气密全检、加严外观'), D('start', '开始日期'), D('end', '结束日期'),
        S('owner', '负责人'), EN('status', '状态', {'active': '执行中', 'lifted': '已解除'}, default='active', ro=True)],
      actions={'lift': '解除遏制'}),

    # ---------------- 现场防错 ----------------
    E('start_check', '开工预检', '现场防错', [
        CODE('记录号', auto='YJ{d}{n:03}'), S('station', '工作站', search=True), R('equipment', '设备', 'equipment'), R('shift', '班次', 'shift'),
        R('employee', '操作工', 'employee'), R('wo_op', '工序任务', 'wo_op', list=False), R('work_order', '工单', 'work_order'),
        EN('template', '模板', {'standard': '标准开工预检', 'containment': '客户遏制预检', 'changeover': '换模预检'}, default='standard'),
        I('n_items', '检查项', ro=True), N('kitting_pct', '齐套 %', ro=True), I('n_pass', '通过', ro=True), EN('result', '结果', CHECK_RESULT, ro=True),
        J('items', '检查明细', ro=True), T('explain', '未通过原因', ro=True), DT('time', '时间', ro=True), S('by', '执行人', ro=True), S('waived_by', '豁免人', ro=True, list=False),
        EN('notify', '通知', {'none': '—', 'sent': '已通知整改', 'done': '已整改'}, default='none', ro=True)],
      actions={'recheck': '重新校验', 'waive': '班长豁免', 'notify': '通知工作站整改'}),
    E('feed_check', '上料防错', '现场防错', [
        CODE('记录', auto='SL{d}{n:04}'), S('station', '工作站', search=True), R('work_order', '工单', 'work_order'), R('wo_op', '工序任务', 'wo_op', list=False),
        S('scan', '扫码内容', search=True), R('material', '扫码物料', 'material'), S('bom_req', 'BOM 要求'), S('lot', '批次'), S('supplier', '供应商'), D('expiry', '效期', list=False),
        EN('result', '结果', FEED_RESULT), S('msg', '说明'), R('employee', '操作员', 'employee'), DT('time', '时间')], internal=True),
    E('ep_device', '防错装置', '现场防错', [
        CODE('装置编号'), NAME('装置'), R('workstation', '工作站', 'workstation'),
        EN('etype', '类型', {'sensor': '传感器检测', 'fixture': '防错夹具', 'vision': '视觉检测', 'torque': '扭矩 / 计数', 'scan': '扫码防错', 'other': '其他'}, default='sensor'),
        S('char', '关联特性'), R('cp_item', '控制计划项', 'cp_item', list=False), EN('freq', '验证频次', {'shift': '每班', 'day': '每天', 'week': '每周'}, default='shift'),
        S('master_sample', '验证样件', list=False), DT('last_verify', '最近验证', ro=True), EN('last_result', '验证结果', {'ok': '通过', 'ng': '失效'}, ro=True),
        I('trig_today', '今日触发', default=0), EN('status', '状态', {'online': '在线', 'fault': '故障', 'bypass': '旁路中', 'bypass_pending': '旁路待批', 'off': '停用'},
                                                 default='online', ro=True), S('remark', '备注', list=False)],
      children=[('ep_verify', 'device'), ('ep_bypass', 'device')], actions={'verify': '验证打卡', 'fail': '失效上报', 'repair': '修复'}),
    E('ep_verify', '防错验证记录', '现场防错', [
        R('device', '防错装置', 'ep_device', req=True), DT('time', '时间'), S('shift', '班次'), EN('result', '结果', {'ok': '通过', 'ng': '失效'}),
        EN('kind', '类型', {'verify': '验证打卡', 'fail': '失效上报', 'repair': '修复'}, default='verify'), S('by', '执行人'), S('remark', '说明')],
      internal=True, menu=False, order='-time'),
    E('ep_bypass', '防错旁路单', '现场防错', [
        CODE('旁路单号', auto='BP{d}{n:03}'), R('device', '防错装置', 'ep_device', req=True), S('station', '工作站', ro=True), T('reason', '旁路原因'),
        T('alt_control', '替代控制方法（控制计划）'), S('applicant', '申请人'), S('approver', '审批人', ro=True), DT('start', '生效'), DT('end', '到期'),
        B('daily_verify', '每日验证', default=True), J('lots', '旁路期间批次', ro=True),
        EN('status', '状态', {'pending': '旁路待批', 'active': '旁路中', 'rejected': '已驳回', 'restored': '已复原', 'expired': '已到期'}, default='pending', ro=True),
        DT('restored_at', '复原时间', ro=True, list=False)],
      actions={'approve': '审批通过', 'reject': '驳回', 'restore': '复原'}),

    # ---------------- 安灯通知 ----------------
    E('contact_group', '联系组', '安灯通知', [
        NAME('组名'), EN('category', '类别', {'quality': '质量', 'equipment': '设备 / 物料', 'manage': '管理', 'other': '其他'}, default='equipment'),
        I('members_n', '成员数', ro=True, default=0), S('members_txt', '成员', ro=True), S('remark', '备注', list=False)], children=[('contact_member', 'group')]),
    E('contact_member', '联系组成员', '安灯通知', [
        R('group', '联系组', 'contact_group', req=True), I('seq', '顺序', default=1), R('employee', '员工', 'employee', req=True), S('role', '角色'), S('phone', '电话')],
      order='seq', menu=False),
    E('alert_person', '告警人员', '安灯通知', [
        R('employee', '员工', 'employee', req=True), S('phone', '电话'), S('role', '角色'), R('workshop', '所属车间', 'workshop'),
        S('channels', '通信渠道', default='inbox', hint='inbox 站内信、sms 短信、voice 语音、wechat 企业微信、dingtalk 钉钉，逗号分隔；列了外部渠道时，安灯路由的外部通知只按这里列的发给他；只写 inbox 或空 = 不限'),
        S('atypes', '接收安灯类型', hint='equipment,quality…；安灯路由只把这些类型的安灯发给他；空 = 全部'),
        N('delivery_rate', '送达率 %', ro=True), B('enabled', '启用', default=True)], order='employee'),
    E('andon_route', '安灯路由策略', '安灯通知', [
        NAME('策略名'), S('atypes', '触发安灯类型', hint='equipment,quality,material,safety,other 逗号分隔；空 = 全部'), S('stations', '工位范围', hint='工位 / 设备编码前缀，逗号分隔；空 = 全部'),
        I('priority', '优先级', default=5, hint='数字小的先匹配'), S('steps_txt', '路由顺序', ro=True), B('stop_on_ack', '响应后停止升级', default=True), B('enabled', '启用', default=True),
        S('remark', '备注', list=False)], order='priority', children=[('andon_route_step', 'route')]),
    E('andon_route_step', '路由步骤', '安灯通知', [
        R('route', '路由策略', 'andon_route', req=True), I('seq', '顺序', default=1), S('channels', '渠道', default='inbox', hint=CHANNELS_HINT),
        R('group', '联系组', 'contact_group'), S('roles', '接收角色', hint='如 leader,maint'), I('wait_min', '等待 min', default=5, hint='上一步发出后多久没响应走这一步'),
        I('repeat', '次数', default=1)], order='seq', menu=False),
    E('andon_notify', '安灯通知记录', '安灯通知', [
        R('andon', '安灯', 'andon'), R('route', '路由策略', 'andon_route'), I('step', '步骤'), S('channel', '渠道'), S('to', '接收人'), S('title', '标题'),
        T('content', '内容'), EN('status', '状态', {'sent': '已发送', 'queued': '待投递', 'failed': '失败', 'acked': '已响应'}, default='sent'), DT('time', '时间')],
      internal=True, order='-id'),
    E('andon_tpl', '安灯通知模板', '安灯通知', [
        CODE('模板编号'), NAME('模板名称'), S('atypes', '安灯类型', hint='空 = 全部'), S('title_tpl', '标题模板', default='【{atype}】{station} {description}',
                                                                              hint='占位符 {code} {atype} {station} {equipment} {description} {raised_by} {minutes}'),
        T('body_tpl', '内容模板'), B('enabled', '启用', default=True)]),

    # ---------------- 料箱 ----------------
    E('box_category', '料箱类别', '料箱管理', [
        CODE('类别编码'), NAME('类别名称'), R('parent', '上级类别', 'box_category'), I('level', '层级', ro=True, default=1), I('types_n', '类型数', ro=True, default=0),
        I('sort', '排序', default=0), EN('status', '状态', ENABLE, default='on'), S('ext_id', '主数据编码', ro=True, list=False), S('remark', '备注', list=False)], order='sort'),
    E('box_type', '料箱类型', '料箱管理', [
        CODE('类型编码'), NAME('类型名称'), R('category', '所属类别', 'box_category'), S('size', '尺寸', hint='长×宽×高 mm'), N('max_kg', '最大称重 kg'),
        B('coded', '编码管理', default=True), EN('ledger', '台账方式', {'unit': '逐个建台账', 'qty': '按数量'}, default='unit'),
        S('materials', '绑定承载物料', hint='物料编码，逗号分隔'), S('image', '图片', list=False), EN('status', '状态', ENABLE, default='on'), S('ext_id', '主数据编码', ro=True, list=False)]),
    E('box', '料箱台账', '料箱管理', [
        CODE('料箱编码'), S('name', '料箱名称'), R('btype', '料箱类型', 'box_type'), R('category', '料箱类别', 'box_category'), S('image', '料箱图片', list=False),
        S('size', '规格尺寸'), N('max_kg', '最大承重 kg'), B('coded', '编码管理', default=True, list=False), N('qty', '数量', default=1),
        EN('status', '状态', {'idle': '空闲', 'in_use': '使用中', 'repair': '维修', 'scrapped': '报废'}, default='idle', ro=True), S('location', '所在位置'),
        R('material', '装载物料', 'material'), N('load_qty', '装载数量'), S('lot', '装载批次', list=False), R('work_order', '关联工单', 'work_order', list=False),
        S('remark', '备注', list=False)],
      actions={'load': '装箱', 'unload': '清空', 'move': '移位'}),

    # ---------------- 主数据补充：物料分类、工站类别、工装类型 ----------------
    E('material_category', '物料分类', '主数据', [
        CODE('分类编码'), NAME('分类名称'), EN('kind', '类型标识', {'material': '物料', 'product': '产品', 'semi': '半成品', 'aux': '辅料'}, default='material'),
        R('parent', '上级分类', 'material_category'), I('level', '层级', ro=True, default=1), I('sort', '排序', default=0), B('enabled', '启用', default=True),
        S('remark', '备注')], order='sort'),
    E('ws_category', '工站类别', '主数据', [
        CODE('工站类别编码'), NAME('工站类别'), R('parent', '上级类别', 'ws_category'), S('icon', '图标', list=False), I('sort', '排序', default=0),
        EN('report_mode', '默认报工方式', {'auto': '设备自动', 'manual': '人工', 'scan': '扫码'}), B('need_check', '开工预检', default=False), S('remark', '备注')], order='sort'),
    E('tooling_type', '工装类型', '设备管理', [
        CODE('类型编码'), NAME('类型名称'), B('coded', '是否编码管理', default=True),
        EN('maint_kind', '保养维护类型', {'shots': '按模次 / 次数', 'days': '按天数', 'none': '不保养'}, default='days'), I('maint_cycle', '保养周期'), S('remark', '备注')]),

    # ---------------- 作业规范 ----------------
    E('esop_push', '作业指导推送', '作业规范', [
        R('doc', '作业指导', 'kb_doc', req=True), R('workstation', '工作站', 'workstation'), S('version', '版本'), DT('time', '推送时间'), S('by', '推送人'),
        EN('status', '状态', {'pushed': '已推送', 'revoked': '已撤回'}, default='pushed')], internal=True, order='-id'),
    E('esop_read', '阅读确认', '作业规范', [
        R('doc', '作业指导', 'kb_doc', req=True), S('version', '版本'), R('employee', '员工', 'employee', req=True), DT('read_at', '阅读时间'), I('score', '考核'),
        EN('status', '状态', {'unread': '未读', 'read': '已读', 'banned': '禁岗培训'}, default='read'), S('by', '代确认人', list=False)], order='-id'),
    E('param_pack', '工艺参数包', '作业规范', [
        CODE('工艺包编码', auto='GY{d}{n:03}'), R('product', '产品', 'material', req=True), R('process', '工序', 'process'), R('route', '工艺路线', 'route', list=False),
        R('tooling', '模具', 'tooling'), R('equipment', '设备', 'equipment'), I('version', '版本', default=1),
        EN('status', '状态', {'draft': '草稿', 'active': '生效中', 'obsolete': '已作废'}, default='draft', ro=True), D('effective', '生效日期'), S('author', '制定人'),
        S('ppap', 'PPAP', list=False), S('stations', '下发工作站', hint='工位编码，逗号分隔'), DT('pushed_at', '下发时间', ro=True), R('esop', '作业指导 ESOP', 'kb_doc', list=False),
        I('n_on', '启用参数', ro=True, default=0), I('n_all', '参数总数', ro=True, default=0), T('change_note', '变更说明')],
      children=[('param_item', 'pack')],
      actions={'activate': '审批生效', 'revise': '复制为新版本', 'push': '下发工作站', 'import_iot': '从 IoT 物模型导入', 'obsolete': '作废'}),
    E('param_item', '工艺参数', '作业规范', [
        R('pack', '工艺参数包', 'param_pack', req=True), I('seq', '顺序', default=1), NAME('参数'), S('pcode', '参数代码'), N('std', '标准值'), N('lo', '下限'), N('hi', '上限'),
        S('unit', '单位'), S('tag', '采集点', hint='设备点位名（tag_latest 里的名称）'), B('enabled', '启用', default=True), B('alarm', '越限报警', default=True)],
      order='seq', menu=False),

    # ---------------- 现场终端与登录 ----------------
    E('terminal', '现场终端', '现场终端', [
        CODE('终端 ID'), S('model', '设备型号'), R('workstation', '绑定工作站', 'workstation'), R('workshop', '车间', 'workshop'), S('ui_tpl', 'UI 模板', default='standard'),
        S('policy', '登录策略', default='default'),
        EN('status', '状态', {'online': '在线', 'abnormal': '异常', 'offline': '离线', 'inactive': '未激活'}, default='inactive', ro=True),
        S('cur_user', '当前用户', ro=True), S('version', '版本', ro=True), DT('heartbeat', '最后心跳', ro=True), S('ip', 'IP', ro=True, list=False),
        J('health', '健康数据', ro=True), B('locked', '锁屏', ro=True, default=False), S('token_hash', '令牌', ro=True, list=False), S('remark', '备注', list=False)],
      children=[('terminal_cmd', 'terminal')], actions={'restart': '远程重启', 'lock': '锁屏', 'unlock': '解锁', 'push_ver': '推送版本', 'diagnose': '远程诊断', 'logs': '查日志'}),
    E('terminal_cmd', '终端命令', '现场终端', [
        R('terminal', '终端', 'terminal', req=True), S('cmd', '命令'), J('args', '参数'), EN('status', '状态', {'queued': '排队', 'sent': '已下发', 'done': '已完成', 'failed': '失败'},
                                                                                  default='queued'),
        S('by', '下发人'), DT('time', '时间'), DT('done_at', '完成时间'), T('result', '结果')], internal=True, menu=False, order='-id'),
    E('terminal_code', '终端激活码', '现场终端', [
        S('code', '激活码', unique=True, search=True, ro=True), R('workstation', '预绑工作站', 'workstation'), S('ui_tpl', 'UI 模板', default='standard'),
        S('policy', '登录策略', default='default'), D('valid_until', '有效期至'),
        EN('status', '状态', {'new': '未使用', 'used': '已使用', 'void': '已作废'}, default='new', ro=True), DT('used_at', '使用时间', ro=True),
        R('terminal', '使用终端', 'terminal', ro=True), S('created_by', '生成人', ro=True)], actions={'void': '作废', 'regen': '重新生成'}),
    E('terminal_version', '终端版本', '现场终端', [
        S('version', '版本号', req=True, unique=True, search=True), D('rel_date', '发布日期'), T('notes', '发布说明'), N('size_mb', '大小 MB'),
        N('coverage', '覆盖率 %', ro=True), EN('status', '状态', {'draft': '未发布', 'current': '当前', 'partial': '部分', 'archived': '归档'}, default='draft', ro=True),
        S('file', '安装包', list=False)], order='-id', actions={'push': '推送', 'rollback': '回退到此版本'}),
    E('badge_card', '工牌', '现场终端', [
        S('uid', '卡号 (UID)', req=True, unique=True, search=True), R('employee', '员工', 'employee', req=True), D('issued', '发卡日期'), D('expiry', '到期日期'),
        EN('status', '状态', {'active': '正常', 'lost': '挂失', 'void': '作废', 'expired': '过期'}, default='active', ro=True), DT('last_used', '最后使用', ro=True)],
      actions={'lost': '挂失', 'reissue': '补卡'}),
    E('face_profile', '人脸库', '现场终端', [
        R('employee', '员工', 'employee', req=True), EN('state', '采集状态', {'none': '未采集', 'ok': '已采集', 'redo': '需重采'}, default='none', ro=True),
        I('photos', '采集张数', ro=True, default=0), S('collector', '采集人', ro=True), DT('collected_at', '采集时间', ro=True), DT('last_match', '最后识别', ro=True),
        I('matches', '识别次数', ro=True, default=0), I('fails', '失败次数', ro=True, default=0), N('success_rate', '识别成功率 %', ro=True),
        S('ext_id', '人脸服务 ID', ro=True, list=False)], order='employee', actions={'collect': '立即采集', 'redo': '标记重采'}),
    E('term_login_log', '终端登录记录', '现场终端', [
        DT('time', '时间'), S('terminal', '终端'), S('emp_code', '工号', search=True), S('name', '姓名'),
        EN('method', '方式', {'face': '人脸识别', 'badge': '刷工牌', 'pin': 'PIN 码', 'password': '账号密码'}), B('ok', '成功'), S('reason', '失败原因'),
        EN('status', '状态', {'ok': '成功', 'fail': '失败', 'locked': '已锁定', 'unlocked': '已解锁'}, default='ok')], internal=True, order='-id'),
    E('emp_cred', '终端凭据', '现场终端', [
        R('employee', '员工', 'employee', req=True), S('pin_hash', 'PIN', ro=True), DT('pin_set_at', 'PIN 设置时间', ro=True), I('fails', '连续失败', ro=True, default=0),
        DT('locked_until', '锁定至', ro=True)], internal=True, menu=False),
    E('login_policy_ver', '登录策略版本', '现场终端', [I('version', '版本'), J('content', '策略'), S('note', '说明'), S('by', '修改人'), DT('time', '时间'),
                                                    B('pushed', '已下发')], internal=True, menu=False, order='-id'),

    # ---------------- 环境监测 ----------------
    E('env_point', '环境监测点', '环境监测', [
        CODE('点位编号'), S('area', '车间 / 区域'), R('workshop', '车间', 'workshop', list=False), R('equipment', '采集设备', 'equipment', list=False),
        S('tag_map', '点位映射', list=False, hint='temp=TT01,humidity=HT01,dust=PM01,noise=NS01（采集设备的点位名）'),
        N('temp', '温度 ℃', ro=True), N('humidity', '湿度 %', ro=True), N('dust', '粉尘 mg/m³', ro=True), N('noise', '噪声 dB', ro=True),
        N('temp_lo', '温度下限', list=False), N('temp_hi', '温度上限', list=False), N('hum_lo', '湿度下限', list=False), N('hum_hi', '湿度上限', list=False),
        N('dust_hi', '粉尘上限', list=False), N('noise_hi', '噪声上限', list=False), N('warn_pct', '预警比例 %', default=90, list=False, hint='到上限的这个比例就预警'),
        S('limits_txt', '限值', ro=True), EN('status', '状态', {'ok': '正常', 'warn': '预警', 'over': '超限', 'nodata': '无数据'}, default='nodata', ro=True),
        DT('updated', '更新时间', ro=True), R('andon', '安灯', 'andon', ro=True, list=False), B('auto_andon', '超限自动安灯', default=True, list=False)],
      children=[('env_reading', 'point')], actions={'andon': '触发安灯', 'refresh': '刷新'}),
    E('env_reading', '环境读数', '环境监测', [R('point', '监测点', 'env_point', req=True), DT('t', '时间'), N('temp', '温度 ℃'), N('humidity', '湿度 %'), N('dust', '粉尘 mg/m³'),
                                         N('noise', '噪声 dB'), EN('status', '状态', {'ok': '正常', 'warn': '预警', 'over': '超限'})], internal=True, menu=False, order='-t'),
]

# 已有实体补的动作（/api/e/<实体>/<id>/do/<动作>）
EXTRA_ACTIONS = {
    'wo_op': {'send': '批量派工', 'recall': '撤回派工', 'reassign': '改派', 'accept': '接收', 'reject': '拒收', 'start': '开工', 'pause': '暂停', 'resume': '恢复', 'terminate': '终止剩余'},
    'skill': {'renew': '续证培训', 'renew_done': '培训完成'},
    'workstation': {'print_label': '标签打印'},
    'work_order': {'flowcard': '工序流转卡'},
}

# 通用页面的动作可用状态（/api/meta 的 lifecycle：字段 + 动作的起始状态）和动作参数表单（action_forms）；mes_ext/__init__ 挂到 SPEC_HOOKS
LIFECYCLE = {
    'shift_plan': ('status', {'generate': ['draft', 'active'], 'activate': ['draft'], 'disable': ['draft', 'active'], 'allocate': ['active']}),
    'station_auth': ('status', {'renew': ['valid', 'expiring', 'expired'], 'renew_done': ['valid', 'expiring', 'expired'], 'revoke': ['valid', 'expiring', 'expired']}),
    'piece_rate': ('status', {'disable': ['on']}),
    'shift_handover': ('status', {'submit': ['draft'], 'confirm': ['handed'], 'to_qms': ['handed', 'done', 'pending', 'missed'], 'close': ['handed', 'done', 'pending', 'missed']}),
    'handover_item': ('status', {'start': ['open'], 'done': ['open', 'doing']}),
    'production_plan': ('status', {'confirm': ['draft'], 'to_wo': ['confirmed', 'partial'], 'close': ['draft', 'confirmed', 'partial', 'released']}),
    'op_pause': ('status', {'resume': ['paused']}),
    'wo_change': ('status', {'approve': ['approving'], 'reject': ['approving']}),
    'process_transfer': ('status', {'post': ['draft'], 'receive': ['posted'], 'cancel': ['draft', 'posted']}),
    'prod_lot': ('status', {'split': ['wip', 'hold'], 'merge': ['wip'], 'hold': ['wip'], 'finish': ['wip']}),
    'wo_bom': ('status', {'issue': ['to_issue', 'issuing', 'partial'], 'change': ['unreleased', 'to_issue', 'issuing', 'partial'],
                          'substitute': ['unreleased', 'to_issue', 'issuing', 'partial']}),
    'wms_request': ('wms_status', {'submit': ['draft', 'rejected'], 'execute': ['draft', 'submitted', 'confirmed'], 'reject': ['submitted', 'confirmed']}),
    'mes_sample': ('status', {'send': ['stock'], 'back': ['inspect'], 'destroy': ['stock']}),
    'containment': ('status', {'lift': ['active']}),
    'start_check': ('result', {'recheck': ['fail', 'warn'], 'waive': ['fail'], 'notify': ['fail', 'warn']}),
    'ep_device': ('status', {'verify': ['online', 'bypass'], 'fail': ['online', 'bypass'], 'repair': ['fault', 'bypass', 'bypass_pending']}),
    'ep_bypass': ('status', {'approve': ['pending'], 'reject': ['pending'], 'restore': ['active']}),
    'box': ('status', {'load': ['idle', 'in_use'], 'unload': ['in_use'], 'move': ['idle', 'in_use']}),
    'param_pack': ('status', {'activate': ['draft'], 'revise': ['active', 'obsolete', 'draft'], 'push': ['active'], 'import_iot': ['draft'], 'obsolete': ['active', 'draft']}),
    'terminal_code': ('status', {'void': ['new'], 'regen': ['new', 'void', 'used']}),
    'terminal_version': ('status', {'push': ['draft', 'current', 'partial', 'archived'], 'rollback': ['archived', 'partial']}),
    'badge_card': ('status', {'lost': ['active'], 'reissue': ['active', 'lost', 'expired']}),
    'wo_op': ('dispatch', {'dispatch': ['pending', None, 'rejected'], 'send': ['pending', None, 'rejected'], 'recall': ['sent', 'accepted'],
                           'reassign': ['sent', 'accepted', 'paused'], 'accept': ['sent'], 'reject': ['sent'], 'start': ['accepted', 'sent', 'pending', None],
                           'pause': ['accepted', 'sent', 'pending', None], 'resume': ['paused'], 'terminate': ['accepted', 'sent', 'pending', 'paused', None]}),
}
ACTION_FORMS = {
    'shift_plan.allocate': [{'name': 'days', 'label': '分配天数', 'default': '7'}],
    'station_auth.renew': [{'name': 'date', 'label': '培训日期', 't': 'date', 'fill': 'today'}],
    'station_auth.renew_done': [{'name': 'months', 'label': '延长月数', 'default': '12'}],
    'station_auth.revoke': [{'name': 'note', 'label': '原因'}],
    'skill.renew': [{'name': 'date', 'label': '培训日期', 't': 'date', 'fill': 'today'}],
    'skill.renew_done': [{'name': 'months', 'label': '延长月数', 'default': '12'}],
    'shift_handover.confirm': [{'name': 'note', 'label': '接班意见'}],
    'shift_handover.to_qms': [{'name': 'note', 'label': '问题描述', 't': 'text'}],
    'handover_item.done': [{'name': 'note', 'label': '处理说明'}],
    'production_plan.to_wo': [{'name': 'qty', 'label': '本次下达数量（空 = 剩余全部）'}],
    'wo_change.approve': [{'name': 'note', 'label': '审批意见'}], 'wo_change.reject': [{'name': 'note', 'label': '驳回原因'}],
    'process_transfer.cancel': [{'name': 'note', 'label': '原因'}],
    'prod_lot.split': [{'name': 'qtys', 'label': '拆分数量', 'hint': '逗号分隔，如 100,50'}],
    'prod_lot.merge': [{'name': 'lots', 'label': '合并的批次号', 'hint': '逗号分隔'}],
    'prod_lot.hold': [{'name': 'reason', 'label': '隔离原因'}],
    'wo_bom.issue': [{'name': 'qty', 'label': '领料数量（空 = 待领全部）'}, {'name': 'lot', 'label': '批次'}],
    'wo_bom.change': [{'name': 'need', 'label': '新的需求量'}, {'name': 'note', 'label': '变更说明'}],
    'wo_bom.substitute': [{'name': 'material', 'label': '替代料', 't': 'ref', 'ref': 'material'}, {'name': 'note', 'label': '说明'}],
    'wms_request.reject': [{'name': 'note', 'label': '原因'}],
    'mes_sample.send': [{'name': 'to', 'label': '送检单位'}], 'mes_sample.destroy': [{'name': 'note', 'label': '销毁说明'}],
    'containment.lift': [{'name': 'note', 'label': '解除说明'}],
    'start_check.notify': [{'name': 'note', 'label': '整改要求'}], 'start_check.waive': [{'name': 'note', 'label': '豁免理由'}],
    'ep_device.verify': [{'name': 'result', 'label': '结果', 't': 'enum', 'enum': {'ok': '通过', 'ng': '失效'}, 'default': 'ok'}, {'name': 'note', 'label': '说明'}],
    'ep_device.fail': [{'name': 'note', 'label': '失效描述', 't': 'text'}], 'ep_device.repair': [{'name': 'note', 'label': '修复说明'}],
    'ep_bypass.reject': [{'name': 'note', 'label': '驳回原因'}], 'ep_bypass.restore': [{'name': 'note', 'label': '复原验证说明'}],
    'box.load': [{'name': 'material', 'label': '物料', 't': 'ref', 'ref': 'material'}, {'name': 'qty', 'label': '数量'}, {'name': 'lot', 'label': '批次'},
                 {'name': 'work_order', 'label': '工单', 't': 'ref', 'ref': 'work_order'}],
    'box.move': [{'name': 'location', 'label': '新位置'}],
    'param_pack.push': [{'name': 'stations', 'label': '下发工作站（空 = 包里配置的）'}],
    'param_pack.import_iot': [{'name': 'equipment', 'label': '设备', 't': 'ref', 'ref': 'equipment'}],
    'terminal.push_ver': [{'name': 'version', 'label': '版本号'}],
    'terminal_version.push': [{'name': 'terminals', 'label': '终端（空 = 全部）'}],
    'badge_card.reissue': [{'name': 'uid', 'label': '新卡号 (UID)'}],
    'face_profile.collect': [{'name': 'photos', 'label': '采集张数', 'default': '3'}],
    'env_point.andon': [{'name': 'note', 'label': '说明'}],
    'wo_op.reject': [{'name': 'reason', 'label': '拒收原因', 't': 'enum', 'enum': REJECT_REASON}, {'name': 'note', 'label': '说明'}],
    'wo_op.pause': [{'name': 'category', 'label': '暂停原因', 't': 'enum', 'enum': PAUSE_CAT}, {'name': 'expect_min', 'label': '预计时长 min', 'default': '30'},
                    {'name': 'note', 'label': '说明'}],
    'wo_op.terminate': [{'name': 'note', 'label': '原因'}],
    'wo_op.reassign': [{'name': 'assignee', 'label': '派工给', 't': 'ref', 'ref': 'employee'}],
    'wo_op.send': [{'name': 'assignee', 'label': '派工给', 't': 'ref', 'ref': 'employee'}],
}


def extend(entities: list):
    """把本模块的实体加进 ENTITIES，并给已有实体补字段 / 动作（只追加，不改原定义的含义）。"""
    by = {e.name: e for e in entities}
    entities.extend(ENTITIES_MES)

    def add(ent, *fields):
        have = {f.name for f in by[ent].fields}
        by[ent].fields.extend(f for f in fields if f.name not in have)
    # 班组：类别、所属产线、编制人数、备注（L424 / P923）
    add('team', R('category', _tr('班组类别'), 'team_category'), R('line', _tr('所属产线'), 'line'), I('headcount', _tr('编制人数'), list=False),
        S('remark', _tr('备注'), list=False))
    # 车间 / 产线 / 工位：面积、负责人、排序、启用；图标；所属车间、类别、限制作业时长、标签（L429 / L432 / L433）
    add('workshop', N('area', _tr('面积 m²')), S('manager', _tr('负责人')), I('sort', _tr('排序'), list=False), B('enabled', _tr('是否启用'), default=True),
        S('remark', _tr('备注'), list=False))
    add('line', S('icon', _tr('图标'), list=False), I('sort', _tr('排序'), list=False), S('remark', _tr('备注'), list=False))
    add('workstation', R('workshop', _tr('所属车间'), 'workshop', list=False), R('category', _tr('所属类别'), 'ws_category'),
        B('limit_time', _tr('是否限制作业时长'), list=False), I('limit_min', _tr('作业时长 min'), list=False), S('tags', _tr('工站标签'), list=False))
    # 物料：分类（P902）
    add('material', R('category', _tr('物料分类'), 'material_category', list=False),
        N('over_report_pct', _tr('允许超产 %'), list=False, hint=_tr('报工合格数最多比计划多百分之几；空 = 按“报工设置”，0 = 不允许')))
    # 工装 / 模具：类型、品牌、型号、库存 / 可用数量、保养类型、下次保养日期（L430 / L431）
    add('tooling', R('tooling_type', _tr('工装类型'), 'tooling_type', list=False), S('brand', _tr('品牌'), list=False), S('model', _tr('型号'), list=False),
        I('stock_qty', _tr('库存数量'), list=False), I('avail_qty', _tr('可用数量'), list=False), D('next_maint_date', _tr('下次保养日期'), list=False))
    # 人员技能：证书、发证、IATF 多技能、续证培训（P894）
    add('skill', S('cert_name', _tr('证书 / 资质')), S('cert_no', _tr('证书编号')), D('cert_date', _tr('发证日期'), list=False), S('issuer', _tr('发证机构'), list=False),
        B('iatf', _tr('IATF 多技能'), list=False), EN('training', _tr('续证培训'), dict(TRAINING), default='none', ro=True),
        D('training_date', _tr('培训日期'), list=False))
    # 工单工序：派工状态、工作站、班次、模具、派工 / 接收、拒收原因、终止数量、插单（P864 / P1106 / P1107）
    add('wo_op', EN('dispatch', _tr('派工状态'), DISPATCH_ST, default='pending'), R('workstation', _tr('工作站'), 'workstation', list=False),
        R('shift', _tr('班次'), 'shift', list=False), R('tooling', _tr('模具'), 'tooling', list=False), DT('sent_at', _tr('派工时间'), list=False),
        DT('accepted_at', _tr('接收时间'), list=False), S('accepted_by', _tr('接收人'), list=False), S('reject_reason', _tr('拒收原因'), list=False),
        I('qty_terminated', _tr('终止数量'), list=False), B('inserted', _tr('插单'), list=False),
        B('machines_fixed', _tr('指定设备'), list=False, ro=True))
    # 工单工序：工作站（具体工位）、模具排在工位组后面，工单详情的工序表里就能看到、能改；状态、派工状态、派工对象、实际数量 / 时间由派工、开工、报工维护，
    # 表单里不能直接改（改派工对象走"派工 / 撤回派工"，规则见 mes_ext/floor.assign_block）
    for f in by['wo_op'].fields:
        if f.name in ('workstation', 'tooling'):
            f.list = True
        if f.name in ('status', 'dispatch', 'assignee', 'qty_good', 'qty_ng', 'act_start', 'act_end', 'sent_at', 'accepted_at', 'accepted_by', 'reject_reason',
                      'qty_terminated', 'conflicts', 'machines_fixed'):
            f.ro = True
    _first = ['work_order', 'seq', 'process', 'station_group', 'workstation', 'tooling', 'qty_plan', 'qty_good', 'qty_ng', 'status', 'dispatch', 'assignee']
    by['wo_op'].fields.sort(key=lambda f: _first.index(f.name) if f.name in _first else len(_first))
    # 知识库：ESOP 编号、步骤数、语言、发布状态、更新人（P898）
    add('kb_doc', S('esop_no', _tr('ESOP 编号')), I('steps', _tr('步骤数'), list=False), S('language', _tr('语言'), list=False),
        EN('esop_status', _tr('发布状态'), dict(ESOP_ST)), S('updated_by', _tr('更新人'), list=False))
    for ent, acts in EXTRA_ACTIONS.items():
        for k, v in acts.items():
            by[ent].actions.setdefault(k, v)
