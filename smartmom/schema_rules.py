"""业务配置中心 · 流程与规则的实体：公式、校验规则（单据校验 / 数据质量 / 业务巡检）、字段默认值矩阵、SLA、预警规则、审批代理与委托。
schema.py 在建表之前调用 extend(ENTITIES)。引擎在 smartmom/rules，说明见 docs/dev/rules.md；迁移 migrations/v0810_rules.py。
"""
from .i18n import _tr  # noqa: F401
from .schema import B, CODE, DT, E, EN, I, J, N, NAME, R, S, T  # noqa: F401  （schema 正在初始化：这里只取它已定义的辅助函数）

MODULES = {'配置中心': 'config'}
ROLE_GRANTS: dict = {}          # 默认只有管理员 / 厂长能改（所有人可看）

RULE_ST = {'draft': '草稿', 'active': '已启用', 'disabled': '已停用'}
FORMULA_T = {'number': '数字', 'text': '文本', 'bool': '是否', 'date': '日期'}
PURPOSE = {'doc': '单据校验', 'quality': '数据质量', 'patrol': '业务巡检'}
TRIGGER = {'save': '保存时', 'action': '执行动作前', 'schedule': '定时巡检'}
LEVEL = {'error': '阻止', 'warn': '提醒'}
CMP = {'>': '大于', '>=': '大于等于', '<': '小于', '<=': '小于等于', '=': '等于', '!=': '不等于'}
AGG = {'count': '计数', 'sum': '求和', 'avg': '平均', 'max': '最大', 'min': '最小'}
ALERT_LV = {'info': '提示', 'warn': '警告', 'critical': '严重'}
ALERT_ST = {'open': '未处理', 'escalated': '已升级', 'acked': '已确认', 'closed': '已恢复'}
SLA_SCOPE = {'approval': '审批', 'record': '单据处理'}
DLG_SCOPE = {'all': '全部审批', 'flow': '审批流程', 'ai': 'AI 草稿与智能体'}
DLG_ST = {'active': '生效', 'ended': '已结束', 'cancelled': '已撤销'}
M = '配置中心'

ENTITIES_RULES = [
    E('formula_def', '公式', M, [
        CODE('公式号', auto='FX{d}{n:02}'), NAME('公式名称'), T('expression', '表达式', req=True), S('entity', '适用对象', hint=_tr('实体名，如 purchase_order；不填 = 通用')),
        EN('rtype', '结果类型', FORMULA_T, default='number'), S('funcs', '引用函数', ro=True), S('used_by', '被引用', ro=True), S('description', '说明', list=False),
        EN('status', '状态', RULE_ST, default='active')], order='code'),
    E('validation_rule', '校验规则', M, [
        CODE('规则号', auto='VR{d}{n:02}'), NAME('规则名称'), EN('purpose', '用途', PURPOSE, default='doc'), S('entity', '适用对象', req=True, hint=_tr('实体名，如 purchase_order')),
        S('domain', '所属域', ro=True), T('expression', '判定表达式', req=True), EN('trigger', '触发时机', TRIGGER, default='save'),
        S('action', '动作', list=False, hint=_tr('触发时机 = 执行动作前时填动作名，如 approve')), EN('level', '级别', LEVEL, default='error'),
        I('threshold', '阈值', default=0, hint=_tr('定时巡检：不合格超过这个条数才通知')), S('message', '提示', list=False), S('notify_role', '通知角色', list=False),
        S('used_by', '引用方', ro=True, list=False), EN('status', '状态', RULE_ST, default='active'), DT('last_run', '上次巡检', ro=True),
        I('last_checked', '上次检查条数', ro=True, list=False), I('last_failed', '上次不合格', ro=True)],
      actions={'run': '立即巡检', 'test': '试算'}, order='code'),
    E('rule_run', '巡检记录', M, [
        S('rule', '规则号', search=True), S('entity', '对象'), I('checked', '检查条数'), I('failed', '不合格'), J('samples', '不合格样例'), DT('time', '时间'),
        S('by', '执行人')], internal=True, menu=False),
    E('default_matrix', '字段默认值矩阵', M, [
        CODE('配置编码', auto='DM{d}{n:02}'), NAME('配置名称'), S('entity', '适用对象', req=True), S('field', '目标字段', req=True),
        S('row_field', '行维度', hint=_tr('字段名，如 plant')), S('col_field', '列维度', hint=_tr('字段名，如 order_type；不填 = 只按行')),
        J('cells', '单元格', hint=_tr('{"行值|列值": 默认值}，* 匹配任意；值以 = 开头时按公式计算')), I('cell_count', '单元格数', ro=True),
        EN('status', '状态', RULE_ST, default='active')], order='code'),
    E('sla_rule', 'SLA 配置', M, [
        CODE('规则号', auto='SLA{d}{n:02}'), NAME('SLA 名称'), EN('scope', '适用范围', SLA_SCOPE, default='approval'), S('entity', '适用对象', hint=_tr('实体名；审批时可不填')),
        S('flow', '审批流程', list=False, hint=_tr('流程名称包含这段文字的才计时；不填 = 全部')), S('status_field', '状态字段', default='status', list=False),
        S('status_values', '计时状态', list=False, hint=_tr('逗号分隔，如 draft,submitted')), S('time_field', '起算时间字段', default='created_at', list=False),
        N('limit_h', '时限（小时）', req=True), J('escalation', '超时升级', hint=_tr('[{"after_h": 0, "role": "leader"}, {"after_h": 8, "role": "manager"}]')),
        S('escalation_text', '超时升级路径', ro=True), EN('status', '状态', RULE_ST, default='active')], order='code'),
    E('sla_breach', 'SLA 超时记录', M, [
        S('rule', '规则号', search=True), S('entity', '对象类型'), I('record_id', '对象'), S('code', '单号 / 审批', search=True), S('title', '标题'),
        I('level', '升级级别'), N('overdue_h', '超时（小时）'), S('notified', '已通知'), DT('time', '时间'), B('resolved', '已处理'), DT('resolved_at', '处理时间', list=False)],
      internal=True, actions={'resolve': '标记已处理'}),
    E('alert_rule', '预警规则', M, [
        CODE('规则号', auto='AR{d}{n:02}'), NAME('规则名称'), S('dataset', '指标数据集', req=True, hint=_tr('报表数据集，如 ncr、report、stock')),
        S('measure', '指标字段', hint=_tr('计数可不填')), EN('agg', '汇总方式', AGG, default='count'), J('filters', '筛选'),
        I('window_h', '统计窗口（小时）', default=24), S('group_by', '作用对象', hint=_tr('按哪个字段分别预警，如 equipment；不填 = 整体')),
        EN('compare', '比较', CMP, default='>'), N('threshold', '阈值', req=True), I('periods', '连续期数', default=1), N('silence_h', '静默期（小时）', default=4),
        EN('level', '级别', ALERT_LV, default='warn'), S('notify_role', '通知', hint=_tr('角色键，如 qc')), S('notify_user', '通知对象（账号）', list=False),
        S('channel', '通知通道', default='inbox', list=False), I('escalate_after', '升级条件', default=0, hint=_tr('连续触发几次仍未恢复就升级；0 = 不升级')),
        S('escalate_role', '升级对象', list=False), I('interval_min', '评估间隔（分钟）', default=15, list=False), EN('status', '状态', RULE_ST, default='active'),
        DT('last_eval', '上次评估', ro=True, list=False), N('last_value', '最近值', ro=True)],
      actions={'run': '立即评估'}, order='code'),
    E('alert_event', '预警记录', M, [
        S('rule', '规则号', search=True), S('rule_name', '规则名称'), S('object', '作用对象'), N('value', '指标值'), N('threshold', '阈值'),
        EN('level', '级别', ALERT_LV), EN('state', '状态', ALERT_ST, default='open'), I('hits', '连续触发'), DT('first_at', '首次'), DT('last_at', '最近'),
        S('ack_by', '确认人', list=False), DT('closed_at', '恢复时间', list=False)],
      internal=True, actions={'ack': '确认'}),
    E('alert_state', '预警计数', M, [S('rule', '规则号'), S('object', '作用对象'), I('streak', '连续'), DT('last_fire', '上次通知')], internal=True, menu=False),
    E('delegation', '代理与委托', M, [
        CODE('委托号', auto='DL{d}{n:02}'), R('delegator', '委托人', 'sys_user', req=True), R('delegate', '代理人', 'sys_user', req=True),
        EN('scope', '代理范围', DLG_SCOPE, default='all'), S('scope_detail', '范围说明', list=False), DT('start', '开始', req=True), DT('end', '结束', req=True),
        S('reason', '事由'), EN('status', '状态', DLG_ST, default='active')],
      actions={'cancel': '撤销'}),
]


def extend(entities: list):
    entities.extend(ENTITIES_RULES)
