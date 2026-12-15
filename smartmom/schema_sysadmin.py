"""系统管理中心 / 业务配置中心（基础配置）的实体：消息通道与模板、特性开关、系统公告与维护窗口、登录日志、在线会话、登录终端、
角色互斥、权限交接、敏感字段脱敏、个人信息同意、数据留存、健康检查、企业信息、应用中心、行业标准对照、翻译管理、日程。
schema.py 在建表之前调用 extend(ENTITIES)。代码在 smartmom/sysadmin，说明见 docs/dev/sysadmin.md；迁移 migrations/v0811_sysadmin.py。
"""
from .i18n import _tr  # noqa: F401
from .schema import B, CODE, D, DT, E, EN, I, J, N, NAME, R, S, T  # noqa: F401  （schema 正在初始化：这里只取它已定义的辅助函数）

M = '系统'
ST = {'active': '启用', 'disabled': '停用'}
CH_TYPE = {'inbox': '站内消息', 'email': '邮件（SMTP）', 'webhook': 'Webhook', 'wecom': '企业微信机器人', 'dingtalk': '钉钉机器人', 'feishu': '飞书机器人', 'sms': '短信（HTTP 接口）',
           'wechat_mp': '微信公众号（模板消息）'}
FLAG_SCOPE = {'all': '所有人', 'roles': '指定角色', 'users': '指定账号'}
ANN_LV = {'info': '通知', 'warn': '重要', 'maint': '维护窗口'}
LOGIN_RES = {'ok': '成功', 'fail': '失败', 'blocked': '拦截'}
TERM_TYPE = {'station': '工位终端', 'pc': '办公电脑', 'handheld': '手持终端', 'kiosk': '看板 / 大屏'}
TERM_LOGIN = {'password': '账号密码', 'pin': '工号 + PIN', 'badge': '刷卡', 'any': '不限'}
SOD_ACT = {'block': '禁止同时授予', 'warn': '提醒'}
HO_ST = {'draft': '草稿', 'done': '已执行'}
MASK = {'phone': '手机号（保留前 3 后 4）', 'idcard': '证件号（保留前 4 后 4）', 'email': '邮箱（保留首字和域名）', 'name': '姓名（保留姓）',
        'bank': '银行卡（保留后 4）', 'custom': '自定义（保留前 N 后 M）', 'full': '全部遮盖'}
CONSENT_ST = {'signed': '已同意', 'withdrawn': '已撤回'}
RET_ACT = {'delete': '删除', 'archive': '归档后删除'}
HC_ST = {'ok': '正常', 'warn': '注意', 'fail': '异常'}

ENTITIES_SYSADMIN = [
    # 消息通道与模板（预警、SLA、审批等通知可以走这些通道）
    E('msg_channel', '消息通道', M, [
        CODE('通道编码'), NAME('通道名称'), EN('ctype', '类型', CH_TYPE, default='inbox'), J('config', '配置', hint=_tr('邮件：{"host","port","user","password","from","ssl"}；机器人 / Webhook：{"url"}；短信：{"url","template"}；公众号：{"app_id","app_secret","template_id","to"}')),
        S('provider', '服务商', list=False), EN('status', '状态', ST, default='active'), DT('last_test', '上次测试', ro=True), S('last_result', '测试结果', ro=True)],
      actions={'test': '发送测试'}, order='code'),
    E('msg_template', '消息模板', M, [
        CODE('模板编码'), NAME('模板名称'), S('channel', '默认通道', hint=_tr('通道编码；不填 = 站内消息')), S('title_tpl', '标题模板', req=True, hint=_tr('可用 {变量}，如 {code} 已超时')),
        T('body_tpl', '内容模板'), S('vars', '可用变量', list=False), EN('status', '状态', ST, default='active')], order='code'),
    E('msg_log', '消息发送记录', M, [
        S('channel', '通道'), S('ctype', '类型'), S('to', '接收方'), S('title', '标题', search=True), EN('result', '结果', LOGIN_RES), S('error', '原因'), DT('time', '时间')],
      internal=True),
    # 特性开关
    E('feature_flag', '特性开关', M, [
        S('key', '开关键', req=True, unique=True, search=True), NAME('名称'), S('description', '说明', list=False), B('enabled', '启用', default=False),
        EN('scope', '生效范围', FLAG_SCOPE, default='all'), S('targets', '角色 / 账号', hint=_tr('逗号分隔')), I('rollout', '灰度比例 %', default=100)], order='key'),
    # 系统公告与维护窗口（顶栏横幅）
    E('announcement', '系统公告', M, [
        S('title', '标题', req=True, search=True), T('content', '内容'), EN('level', '类型', ANN_LV, default='info'), DT('start', '开始', req=True), DT('end', '结束', req=True),
        S('roles', '面向角色', hint=_tr('逗号分隔；不填 = 所有人')), B('active', '发布', default=True)], order='-start'),
    # 登录日志 / 在线会话 / 登录终端
    E('login_log', '登录日志', M, [
        S('username', '账号', search=True), EN('result', '结果', LOGIN_RES), S('reason', '原因'), S('ip', 'IP'), S('terminal', '终端'), S('agent', '浏览器', list=False),
        DT('time', '时间')], internal=True),
    E('user_session', '在线会话', M, [
        S('sid', '会话', search=True), S('username', '账号', search=True), S('ip', 'IP'), S('terminal', '终端'), S('agent', '浏览器', list=False), DT('login_at', '登录时间'),
        DT('last_seen', '最近活动'), DT('expires', '过期时间', list=False), B('revoked', '已下线'), S('revoked_by', '强制下线人', list=False)],
      internal=True, actions={'revoke': '强制下线'}),
    E('login_terminal', '登录终端', M, [
        CODE('终端编号'), NAME('终端名称'), EN('ttype', '类型', TERM_TYPE, default='station'), S('ip', 'IP 地址'), S('fingerprint', '设备标识', list=False),
        R('workstation', '绑定工位', 'workstation'), EN('login_mode', '登录方式', TERM_LOGIN, default='any'), S('roles', '允许角色', hint=_tr('逗号分隔；不填 = 不限')),
        I('offline_min', '离线判定（分钟）', default=30, list=False), EN('status', '状态', ST, default='active'), DT('last_seen', '最近在线', ro=True), S('last_user', '最近登录', ro=True)],
      order='code'),
    # 角色互斥 / 权限交接
    E('role_conflict', '角色互斥规则', M, [
        S('role_a', '角色 A', req=True), S('role_b', '角色 B', req=True), EN('action', '处置', SOD_ACT, default='block'), S('reason', '原因'), EN('status', '状态', ST, default='active'),
        I('violations', '当前违规人数', ro=True)], actions={'scan': '检查现有用户'}),
    E('handover', '权限交接', M, [
        CODE('交接单号', auto='HO{d}{n:02}'), R('from_user', '交出人', 'sys_user', req=True), R('to_user', '接收人', 'sys_user', req=True), S('reason', '原因'),
        B('copy_roles', '转移角色', default=True), B('move_approvals', '转移待办审批', default=True), B('move_owner', '转移单据负责人', default=True),
        B('disable_from', '停用交出人账号', default=False), EN('status', '状态', HO_ST, default='draft'), J('result', '执行结果', ro=True), DT('done_at', '执行时间', ro=True)],
      actions={'execute': '执行交接'}),
    # 敏感字段与脱敏
    E('mask_rule', '敏感字段与脱敏', M, [
        S('entity', '实体', req=True), S('field', '字段', req=True), EN('method', '脱敏方式', MASK, default='phone'), I('keep_head', '保留前几位', default=0, list=False),
        I('keep_tail', '保留后几位', default=0, list=False), S('exempt_roles', '可看明文的角色', hint=_tr('逗号分隔；管理员总能看')), EN('status', '状态', ST, default='active')]),
    # 个人信息同意
    E('consent_doc', '同意书', M, [
        CODE('同意书编号'), S('title', '标题', req=True), S('purpose', '处理目的'), S('version', '版本', default='V1'), T('content', '内容'), D('effective', '生效日期'),
        EN('status', '状态', ST, default='active')], order='code'),
    E('consent_record', '个人信息同意', M, [
        R('employee', '本人', 'employee', req=True), R('doc', '同意书', 'consent_doc', req=True), S('version', '版本'), S('purpose', '处理目的'), DT('signed_at', '签署时间'),
        S('channel', '签署方式', default=_tr('线下纸质')), DT('withdrawn_at', '撤回时间'), EN('status', '状态', CONSENT_ST, default='signed')],
      actions={'withdraw': '撤回同意'}),
    # 数据留存 / 健康检查
    E('retention_policy', '数据留存策略', M, [
        S('entity', '对象', req=True), NAME('策略名称'), S('date_field', '日期字段', default='created_at'), I('keep_days', '保留天数', req=True), EN('action', '到期处置', RET_ACT, default='archive'),
        S('condition', '附加条件', list=False, hint=_tr('公式，如 status = "closed"；只处理满足条件的')), EN('status', '状态', ST, default='active'),
        DT('last_run', '上次执行', ro=True), I('last_count', '上次处理条数', ro=True)], actions={'dry_run': '试算', 'run': '立即执行'}),
    E('health_run', '系统健康检查', M, [
        DT('time', '时间'), EN('status', '结果', HC_ST), I('ok', '正常'), I('warn', '注意'), I('fail', '异常'), J('items', '检查项'), S('by', '执行人')], internal=True),
    # 企业信息 / 应用中心 / 行业标准对照 / 翻译管理 / 日程
    E('company_info', '企业信息', M, [
        NAME('企业名称'), S('short_name', '简称'), S('tax_id', '统一社会信用代码'), S('legal_rep', '法定代表人'), S('address', '地址'), S('phone', '电话'),
        S('email', '邮箱', list=False), S('website', '网址', list=False), S('industry', '行业', list=False), D('founded', '成立日期', list=False), J('logo', '标志')]),
    E('app_category', '应用分类', M, [CODE('分类编码'), NAME('分类名称'), I('sort', '排序', default=0), S('description', '说明')], order='sort'),
    E('app_def', '应用', M, [
        CODE('应用编码'), NAME('应用名称'), R('category', '分类', 'app_category'), S('nav_key', '菜单分组', hint=_tr('菜单分组键，如 quality；停用后整个分组隐藏')),
        S('entry', '入口'), S('icon', '图标', list=False), S('version', '版本', default='1.0', list=False), B('enabled', '启用', default=True), I('sort', '排序', default=0),
        S('description', '说明', list=False)], order='sort'),
    E('std_mapping', '行业标准对照', M, [
        S('standard', '标准', req=True, search=True), S('clause', '条款', search=True), S('title', '条款名称'), S('target', '平台对象 / 页面'), S('note', '对照说明'),
        EN('status', '状态', ST, default='active')], order='standard'),
    E('translation_override', '翻译管理', M, [
        EN('lang', '语言', {'en': 'English', 'vi': 'Tiếng Việt', 'zh-TW': '繁體中文'}, default='en'), EN('scope', '范围', {'backend': '后端 / 数据', 'web': '界面'}, default='backend'),
        T('source', '原文 / 键', req=True), T('text', '译文', req=True), S('note', '说明', list=False)]),
    E('cal_event', '日程', M, [
        S('title', '标题', req=True, search=True), DT('start', '开始', req=True), DT('end', '结束'), B('all_day', '全天', default=False), S('location', '地点'),
        S('participants', '参与人', hint=_tr('账号，逗号分隔')), I('remind_min', '提前提醒（分钟）', default=15), S('owner', '创建人', ro=True), T('note', '备注'),
        B('reminded', '已提醒', ro=True, list=False)], order='start'),
]

# 单据负责人字段（权限交接时按账号 / 姓名转移；创建人、审核人这类历史字段不动）；已结束的单据不转
OWNER_STR_FIELDS = ('buyer', 'owner', 'assignee', 'handler', 'responsible', 'inspector', 'leader', 'salesperson', 'planner')
CLOSED_STATUS = ('closed', 'done', 'cancelled', 'canceled', 'completed', 'scrapped', 'obsolete', 'received', 'rejected', 'finished', 'void')


def extend(entities: list):
    entities.extend(ENTITIES_SYSADMIN)
