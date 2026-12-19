"""开放服务中心 + 集成服务中心的实体：开放应用（OAuth2 客户端凭证）、API 目录、事件目录、应用订阅、调用日志；连接器（REST / 文件 / 数据库 / Webhook）、
连接器操作、证书、标准数据模型、对象映射、转换规则、集成作业与运行记录、消息追踪、API 编排；三方用户（单点登录的外部身份）。
schema.py 在建表之前调用 extend(ENTITIES)。代码在 smartmom/openplat，说明见 docs/dev/openplat.md；迁移 migrations/v0813_openplat.py。
"""
from .i18n import _tr  # noqa: F401
from .schema import B, CODE, D, DT, E, EN, I, J, N, NAME, R, S, T  # noqa: F401  （schema 正在初始化：这里只取它已定义的辅助函数）

MODULES = {'开放平台': 'open', '集成中心': 'integ'}
ROLE_GRANTS: dict = {}
MO, MI = '开放平台', '集成中心'
APP_ST = {'pending': '待审核', 'approved': '已通过', 'rejected': '已驳回', 'suspended': '已停用'}
ENV = {'sandbox': '沙箱', 'prod': '正式'}
API_ST = {'internal': '内部', 'open': '已开放', 'deprecated': '已废弃'}
ST = {'active': '启用', 'disabled': '停用'}
CONN_T = {'rest': 'REST API', 'file': '文件（共享目录 / 本地目录）', 'db': '数据库（只读抽取）', 'webhook': 'Webhook'}
JOB_K = {'export': '导出（推送）', 'import': '导入（拉取）', 'call': '调用一次操作', 'flow': 'API 编排'}
RUN_ST = {'running': '运行中', 'ok': '成功', 'partial': '部分成功', 'fail': '失败', 'retrying': '等待重试', 'manual': '转人工', 'resolved': '已处理'}
FMT = {'json': 'JSON', 'csv': 'CSV'}
CERT_K = {'server': '服务器证书', 'client': '客户端证书', 'ca': 'CA 证书'}

ENTITIES_OPENPLAT = [
    # ───────── 开放服务中心 ─────────
    E('open_app', '开放应用', MO, [
        CODE('应用编码（Client ID）', auto='app{d}{n:03}'), NAME('应用名称'), S('company', '所属单位'), S('contact', '联系人'), S('description', '用途说明', list=False),
        EN('env', '接入环境', ENV, default='sandbox'), EN('status', '状态', APP_ST, default='pending'), S('roles', '角色', hint=_tr('逗号分隔，决定能访问哪些数据')),
        J('perms', '授权权限点', hint=_tr('["master.material.read", "quality.ncr.*"]')), J('apis', '授权 API', hint=_tr('API 目录的 id 列表；空 = 全部已开放的 API')),
        J('field_policy', '字段级开放策略', hint=_tr('{"material": {"deny": ["price"]}}')), S('ip_allow', 'IP 白名单', hint=_tr('逗号分隔，支持网段 10.0.0.0/24')),
        I('qps', 'QPS 上限'), I('daily_quota', '每日调用配额'), I('token_ttl_min', '令牌有效期（分钟）', default=120), D('secret_expires', '密钥到期'),
        S('secret_hash', '密钥摘要', ro=True, list=False), S('secret_hint', '密钥提示', ro=True), S('approved_by', '审核人', ro=True, list=False), DT('approved_at', '审核时间', ro=True, list=False),
        DT('last_call', '最近调用', ro=True), I('calls_today', '今日调用', ro=True, default=0), D('calls_day', '计数日期', ro=True, list=False)],
      actions={'approve': '审核通过', 'reject': '驳回', 'suspend': '停用', 'resume': '恢复', 'rotate_secret': '重置密钥'}),
    E('open_api', 'API 目录', MO, [
        S('method', '方法'), S('path', '路径', search=True), S('group', '分组', search=True), S('summary', '说明'), S('version', '版本', default='v1'),
        EN('status', '开放状态', API_ST, default='internal'), D('sunset', '停用日期'), S('replaced_by', '替代 API', list=False), S('perm', '需要的权限', list=False),
        T('description', '详细说明'), DT('synced_at', '同步时间', ro=True, list=False)], order='path'),
    E('open_event_type', '事件目录', MO, [
        S('code', '事件', req=True, unique=True, search=True), NAME('事件名称'), S('source', '来源'), S('version', '版本', default='v1'), J('sample', '载荷示例'),
        EN('status', '状态', ST, default='active')], order='code'),
    E('open_subscription', '应用订阅', MO, [
        R('app', '应用', 'open_app', req=True), S('events', '订阅事件', req=True, hint=_tr('逗号分隔，支持 entity.ncr.* 这样的通配')), S('url', '回调地址', req=True),
        S('secret', '签名密钥', ro=True, list=False), EN('status', '状态', ST, default='active'), I('webhook', 'Webhook', ro=True, list=False), DT('last_delivery', '最近投递', ro=True)]),
    E('api_call_log', 'API 调用日志', MO, [
        S('app', '应用', search=True), S('method', '方法'), S('path', '路径', search=True), I('status', '状态码'), I('ms', '耗时 ms'), I('bytes', '响应字节'), S('ip', 'IP'),
        S('error', '错误'), T('req_sample', '请求样本'), T('resp_sample', '响应样本'), DT('time', '时间')], internal=True),
    # ───────── 集成服务中心 ─────────
    E('int_connector', '连接器', MI, [
        CODE('连接器编码'), NAME('名称'), EN('ctype', '类型', CONN_T, default='rest'), J('config', '配置', hint=_tr('REST：{"base_url","auth":"none|basic|bearer|header","headers":{}}；文件：{"dir"}；数据库：{"url"}；Webhook：{"url"}')),
        J('secret', '凭据', hint=_tr('{"user","password"} 或 {"token"} 或 {"header","value"}')), R('cert', '客户端证书', 'int_cert', list=False),
        EN('status', '状态', ST, default='active'), DT('last_test', '上次测试', ro=True), S('last_result', '测试结果', ro=True)], actions={'test': '测试连接'}, order='code'),
    E('int_operation', '连接器操作', MI, [
        R('connector', '连接器', 'int_connector', req=True), CODE('操作编码'), NAME('名称'), EN('method', '方法', {'GET': 'GET', 'POST': 'POST', 'PUT': 'PUT', 'PATCH': 'PATCH', 'DELETE': 'DELETE', 'SQL': 'SQL 查询', 'READ': '读文件', 'WRITE': '写文件'}, default='GET'),
        S('path', '路径 / SQL / 文件名', hint=_tr('可用 {{变量}}')), J('query', '查询参数'), T('body_tpl', '请求体模板', hint=_tr('JSON，值可用 {{变量}}；不是合法 JSON 时保存和调用都会报错')), S('resp_path', '结果所在位置', hint=_tr('如 data.items；空 = 整个响应')),
        S('idem_key', '幂等键', hint=_tr('如 {{code}}；写操作按变量算出键，同一个键成功提交过就跳过（记在作业运行记录里），请求头带 Idempotency-Key')), I('timeout_s', '超时（秒）', default=15), I('retries', '重试次数', default=3),
        J('schema_in', '入参 Schema'), J('schema_out', '出参 Schema')], actions={'try': '试调'}),
    E('int_cert', '证书', MI, [
        NAME('名称'), EN('kind', '类型', CERT_K, default='server'), T('pem', 'PEM 内容'), S('subject', '主题', ro=True), S('issuer', '签发者', ro=True), DT('not_after', '到期时间', ro=True),
        I('remind_days', '提前提醒（天）', default=30), S('owner_role', '负责角色', default='admin'), EN('status', '状态', ST, default='active'), DT('reminded_at', '上次提醒', ro=True, list=False)],
      order='not_after'),
    E('int_model', '标准数据模型', MI, [CODE('模型编码'), NAME('名称'), S('version', '版本', default='v1'), J('fields', '字段'), S('description', '说明', list=False)], order='code'),
    E('int_transform', '转换规则', MI, [
        CODE('规则编码'), NAME('名称'), EN('kind', '类型', {'map': '值映射', 'formula': '公式', 'unit': '单位换算'}, default='map'), J('config', '配置',
          hint=_tr('值映射：{"map":{"A":"甲"},"default":""}；公式：{"expr":"ROUND(value * 1.13, 2)"}；单位：{"factor":1000}')), S('description', '说明', list=False)], order='code'),
    E('int_mapping', '对象映射', MI, [
        CODE('映射编码'), NAME('名称'), S('source', '源', hint=_tr('实体名或标准模型编码')), S('target', '目标', hint=_tr('实体名、标准模型或外部对象')),
        J('fields', '字段对应', hint=_tr('[{"src":"code","dst":"FNumber","transform":"T01"}, {"dst":"FQty","expr":"qty * 1000"}]'))], order='code'),
    E('int_job', '集成作业', MI, [
        CODE('作业编码'), NAME('名称'), EN('kind', '类型', JOB_K, default='export'), S('entity', '本地对象', hint=_tr('导出的来源 / 导入的目标实体')), S('filter', '筛选条件', list=False, hint=_tr('公式，如 status = "approved"')),
        R('mapping', '对象映射', 'int_mapping'), R('connector', '连接器', 'int_connector'), R('operation', '操作', 'int_operation'), R('flow', 'API 编排', 'int_flow', list=False),
        EN('fmt', '文件格式', FMT, default='json', list=False), I('every_min', '运行间隔（分钟）', default=0, hint=_tr('0 = 只手工运行')), B('incremental', '增量', default=True),
        S('watermark_field', '增量字段', default='updated_at', list=False), S('watermark', '同步位点', ro=True), I('batch', '每批条数', default=200), I('retries', '失败重试次数', default=3),
        S('reconcile_op', '对账操作', list=False, hint=_tr('返回目标条数的操作编码；空 = 不对账')), N('tolerance', '对账容差 %', default=0, list=False), S('notify_role', '告警接收', default='admin', list=False),
        EN('status', '状态', ST, default='active'), DT('last_run', '上次运行', ro=True), S('last_status', '上次结果', ro=True)], actions={'run': '立即运行'}, order='code'),
    E('int_run', '集成作业记录', MI, [
        S('job', '作业', search=True), EN('kind', '类型', JOB_K), DT('started', '开始'), DT('ended', '结束'), I('total', '总数'), I('ok', '成功'), I('failed', '失败'),
        EN('status', '状态', RUN_ST), T('error', '错误'), I('attempt', '第几次'), DT('next_retry', '下次重试'), J('detail', '明细'), S('by', '执行人', list=False)],
      internal=True, actions={'retry': '重试', 'manual': '转人工', 'resolve': '标记已处理'}),
    E('int_message', '消息追踪', MI, [
        S('job', '作业', search=True), I('run', '运行'), S('connector', '连接器'), S('direction', '方向'), S('method', '方法'), S('url', '地址'), I('status', '状态码'),
        I('ms', '耗时 ms'), T('request', '请求报文'), T('response', '响应报文'), DT('time', '时间')], internal=True),
    E('int_flow', 'API 编排', MI, [
        CODE('编排编码'), NAME('名称'), J('steps', '步骤', hint=_tr('[{"op":"OP1","input":{"code":"=vars.code"},"save":"a"}, {"op":"OP2","input":{"id":"=a.id"}}]')),
        J('vars', '默认变量'), EN('status', '状态', ST, default='active')], actions={'run': '运行'}, order='code'),
    E('sso_identity', '三方用户', '系统', [
        S('provider', '认证源', search=True), S('subject', '外部标识'), S('username', '系统账号', search=True), S('name', '姓名'), S('email', '邮箱'), DT('first_login', '首次登录'),
        DT('last_login', '最近登录')], internal=True),
]
SENT_TABLE = 'int_sent'          # 去重：作业 × 记录 → 最近一次成功推送的内容摘要（非实体表）


def extend(entities: list):
    entities.extend(ENTITIES_OPENPLAT)


def tables(metadata):
    import sqlalchemy as sa
    return sa.Table(SENT_TABLE, metadata, sa.Column('id', sa.Integer, primary_key=True, autoincrement=True), sa.Column('job', sa.String(60), index=True),
                    sa.Column('rid', sa.Integer, index=True), sa.Column('hash', sa.String(64)), sa.Column('sent_at', sa.DateTime))
