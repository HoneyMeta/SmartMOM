"""物联网平台（自有）的表结构。schema.py 在两处调用这里：

- extend(ENTITIES)：产品与物模型、设备、设备分组、设备事件、指令记录、指令授权、固件包、升级任务与明细、视频通道——走通用增删改查；
  给已有的评估规则（eval_rule，场景联动就是它的扩展）和规则触发记录（rule_fire）补字段。
- define_tables(metadata)：不走通用增删改查的表：设备接入凭证（thing_cred，只存 PBKDF2 哈希）。

和“外部物联网平台对接”（smartmom/eam_ext/iot.py：iot_platform / iot_product / iot_device … 是外部平台的镜像）互不依赖。
代码在 smartmom/iot；迁移 v0875。
"""
from .i18n import _tr
import sqlalchemy as sa

from .schema import B, CODE, DT, E, EN, I, J, N, NAME, R, S, T  # noqa: F401  （schema 正在初始化：这里只取它已定义的辅助函数）

M = '物联网'
NODE_T = {'direct': '直连设备', 'gateway': '网关', 'sub': '网关子设备'}
PROTO = {'mqtt': '本平台 MQTT', 'tags': '采集点表（OPC UA / Modbus / MQTT 等）', 'sim': '内置模拟器'}
PROD_ST = {'dev': '开发中', 'published': '已发布'}
DEV_ST = {'online': '在线', 'offline': '离线', 'never': '未激活', 'disabled': '已停用'}
EV_LEVEL = {'info': '信息', 'warn': '告警', 'fault': '故障'}
CMD_KIND = {'set': '写属性', 'invoke': '调用服务'}
CMD_CH = {'sim': '内置模拟器', 'mqtt': '本平台 MQTT', 'opcua': 'OPC UA 写入', 'modbus': 'Modbus 写入', 'uns': 'MQTT 点位 /set'}
CMD_ST = {'pending': '待下发', 'sent': '已下发', 'acked': '已确认', 'failed': '失败', 'timeout': '超时'}
CMD_SRC = {'ui': '页面', 'rule': '场景联动', 'api': '接口', 'shadow': '影子同步'}
FW_ST = {'draft': '待发布', 'released': '已发布', 'obsolete': '已作废'}
OTA_SCOPE = {'devices': '指定设备', 'group': '设备分组', 'product': '产品全部设备'}
OTA_ST = {'draft': '草稿', 'running': '升级中', 'done': '已完成', 'cancelled': '已取消'}
OTA_ITEM_ST = {'pending': '待通知', 'notified': '已通知', 'downloading': '下载中', 'installing': '安装中', 'success': '成功', 'failed': '失败',
               'cancelled': '已取消', 'timeout': '超时'}
STREAM_T = {'hls': 'HLS（.m3u8）', 'flv': 'HTTP-FLV', 'web': '网页播放器（嵌入）', 'mp4': '视频文件（MP4）', 'mjpeg': 'MJPEG 图片流'}
TRIGGER = {'point': '测点条件', 'event': '设备事件', 'online': '设备上线', 'offline': '设备离线', 'schedule': '定时'}

ENTITIES_IOT = [
    E('thing_product', '物联网产品', M, [
        CODE('产品编码'), NAME('产品名称'), EN('node_type', '节点类型', NODE_T, default='direct'), EN('protocol', '接入方式', PROTO, default='mqtt'),
        R('template', '设备类型', 'device_template', hint='设备台账的设备类型模板；按台账批量建设备、属性映射采集点时用'),
        R('category', '设备分类', 'equip_category', list=False), S('vendor', '厂商', list=False), S('model', '型号', list=False),
        I('offline_s', '离线判定 s', default=120, hint='超过这么久没有数据就算离线'), EN('status', '状态', PROD_ST, default='dev'),
        J('tsl', '物模型'), I('tsl_version', '物模型版本', ro=True, default=0), I('props', '属性数', ro=True, default=0),
        I('services', '服务数', ro=True, default=0), I('events', '事件数', ro=True, default=0), I('devices', '设备数', ro=True, default=0),
        T('description', '说明')],
      actions={'publish': '发布', 'unpublish': '取消发布'}, order='code'),
    E('thing_group', '设备分组', M, [
        CODE('分组编码'), NAME('分组名称'), R('parent', '上级分组', 'thing_group'), I('devices', '设备数', ro=True, default=0), S('remark', '说明')],
      order='code'),
    E('thing_device', '物联网设备', M, [
        CODE('设备编码'), NAME('设备名称'), R('product', '产品', 'thing_product', req=True), R('equipment', '设备台账', 'equipment'),
        R('grp', '设备分组', 'thing_group'), R('gateway', '所属网关', 'thing_device', list=False), S('location', '安装位置', list=False),
        EN('state', '在线状态', DEV_ST, default='never', ro=True), B('enabled', '启用', default=True), DT('last_seen', '最近上报', ro=True),
        DT('state_at', '状态变化时间', ro=True, list=False), S('fw_version', '固件版本'), J('reported', '上报值（影子）', ro=True),
        J('desired', '期望值（影子）', ro=True), I('shadow_ver', '影子版本', ro=True, default=0, list=False), S('cred', '接入凭证', ro=True),
        T('remark', '备注')],
      order='code'),
    E('thing_event', '设备事件', M, [
        R('device', '设备', 'thing_device'), S('identifier', '事件标识'), S('name', '事件名称'), EN('level', '级别', EV_LEVEL, default='info'),
        J('data', '事件数据'), DT('t', '时间'), S('source', '来源')], internal=True, order='-t'),
    E('thing_cmd', '指令记录', M, [
        CODE('指令单号', auto='CMD{d}{n:04}'), DT('t', '时间', ro=True), R('device', '设备', 'thing_device'), EN('kind', '类型', CMD_KIND, default='set'),
        S('identifier', '标识符'),
        S('summary', '指令内容'), J('params', '参数'), EN('channel', '下发通道', CMD_CH), S('target', '下发地址', list=False),
        EN('status', '状态', CMD_ST, default='pending'), EN('source', '来源', CMD_SRC, default='ui'), S('user', '操作人'),
        R('rule', '场景联动规则', 'eval_rule', list=False), DT('sent_at', '下发时间'), DT('acked_at', '确认时间', list=False),
        I('timeout_s', '超时 s', default=30, list=False), J('result', '设备回复'), S('error', '原因')], internal=True, order='-id'),
    E('thing_grant', '指令授权', M, [
        R('device', '设备', 'thing_device'), R('product', '产品', 'thing_product'), R('grp', '设备分组', 'thing_group'),
        S('identifier', '指令标识', default='*', hint='属性或服务的标识符，* = 全部'), S('user', '账号', hint='账号；空 = 按角色'), S('role', '角色', hint='角色编码，如 leader'),
        I('times_left', '剩余次数', hint='空 = 不限次数'), DT('valid_from', '开始时间'), DT('valid_to', '结束时间'), B('active', '启用', default=True),
        S('remark', '备注')]),
    E('thing_firmware', '固件包', M, [
        CODE('固件编码', auto='FW{n:03}'), NAME('固件名称'), R('product', '产品', 'thing_product', req=True), S('version', '版本', req=True),
        S('file_name', '文件', ro=True), I('size', '大小 B', ro=True), S('sha256', 'SHA-256', ro=True, list=False),
        EN('status', '状态', FW_ST, default='draft'), DT('released_at', '发布时间', ro=True, list=False), T('notes', '更新说明')],
      actions={'release': '发布', 'obsolete': '作废'}),
    E('thing_ota', '升级任务', M, [
        CODE('任务编号', auto='OTA{d}{n:03}'), NAME('任务名称'), R('firmware', '固件包', 'thing_firmware', req=True), R('product', '产品', 'thing_product', ro=True),
        EN('scope', '升级范围', OTA_SCOPE, default='devices'), R('grp', '设备分组', 'thing_group'), J('devices', '设备'),
        EN('status', '状态', OTA_ST, default='draft', ro=True), I('total', '设备数', ro=True, default=0), I('ok', '成功', ro=True, default=0),
        I('failed', '失败', ro=True, default=0), I('running', '进行中', ro=True, default=0), I('timeout_min', '单台超时 min', default=30, list=False),
        I('max_retry', '失败重试次数', default=2, list=False), DT('started_at', '开始时间', ro=True), DT('finished_at', '结束时间', ro=True, list=False),
        S('created_by', '创建人', ro=True, list=False)],
      children=[('thing_ota_item', 'task')]),
    E('thing_ota_item', '升级明细', M, [
        R('task', '升级任务', 'thing_ota', req=True), R('device', '设备', 'thing_device'), S('from_ver', '原版本'), S('to_ver', '目标版本'),
        EN('state', '状态', OTA_ITEM_ST, default='pending'), I('progress', '进度 %', default=0), I('attempts', '尝试次数', default=0), S('msg', '说明'),
        DT('notified_at', '通知时间', list=False), DT('reported_at', '最近上报'), DT('finished_at', '完成时间', list=False), S('token', '下载令牌', list=False)],
      internal=True, order='id', menu=False),
    E('thing_video', '视频通道', M, [
        CODE('通道编码'), NAME('通道名称'), S('location', '位置'), R('equipment', '设备台账', 'equipment'), R('device', '物联网设备', 'thing_device'),
        EN('stype', '流类型', STREAM_T, default='hls'), S('url', '播放地址', req=True, hint='如 http://nvr/live/cam1.m3u8；网页播放器填页面地址'),
        S('snapshot', '封面图', list=False), B('enabled', '启用', default=True), I('sort', '排序', default=0, list=False), S('remark', '备注', list=False)],
      order='sort'),
]


def extend(entities: list):
    """把本主题的实体加进 ENTITIES，给评估规则 / 规则触发记录补场景联动用的字段（只追加，不改原定义的含义）。"""
    by = {e.name: e for e in entities}
    entities.extend(ENTITIES_IOT)

    def add(ent, *fields):
        have = {f.name for f in by[ent].fields}
        by[ent].fields.extend(f for f in fields if f.name not in have)
    # 场景联动 = 评估规则：触发方式（测点 / 事件 / 上线 / 离线 / 定时）× 对象（物联网产品 / 设备 / 分组）× 动作（报警、通知、消息通道、安灯、维修工单、指令）
    add('eval_rule', B('linkage', _tr('场景联动'), default=False, list=False),
        EN('trigger', _tr('触发方式'), TRIGGER, default='point', list=False), R('thing_product', _tr('物联网产品'), 'thing_product', list=False),
        R('thing_device', _tr('物联网设备'), 'thing_device', list=False), R('thing_group', _tr('设备分组'), 'thing_group', list=False),
        S('event_ident', _tr('事件标识'), list=False, hint=_tr('设备事件触发时：事件标识，空 = 任何事件')),
        S('at_times', _tr('定时时间点'), list=False, hint=_tr('HH:MM，多个用逗号分隔')), S('weekdays', _tr('星期'), list=False, hint=_tr('1-7，如 1-5 或 1,3,5；空 = 每天')),
        I('every_min', _tr('间隔 min'), list=False, hint=_tr('每隔 N 分钟触发一次（与时间点二选一）')), DT('last_sched', _tr('上次定时触发'), ro=True, list=False),
        B('do_andon', _tr('发起安灯'), default=False, list=False), B('do_repair', _tr('建维修工单'), default=False, list=False),
        R('channel', _tr('消息通道'), 'msg_channel', list=False), R('cmd_device', _tr('指令目标设备'), 'thing_device', list=False,
                                                                hint=_tr('空 = 触发的那台设备（或设备台账对应的物联网设备）')))
    for f in by['eval_rule'].fields:
        if f.name == 'action' and f.enum is not None and 'none' not in f.enum:
            f.enum = {**f.enum, 'none': _tr('不生成报警')}
    add('rule_fire', R('thing_device', _tr('物联网设备'), 'thing_device'), R('andon', _tr('安灯'), 'andon', list=False),
        R('repair_order', _tr('维修工单'), 'repair_order', list=False), R('command', _tr('指令'), 'thing_cmd', list=False))


T_: dict[str, sa.Table] = {}


def define_tables(metadata):
    # 设备接入凭证：用户名 = 设备编码；密码只存 PBKDF2-SHA256 哈希（盐 + 迭代次数），明文只在生成 / 轮换时返回一次
    T_['thing_cred'] = sa.Table('thing_cred', metadata, sa.Column('id', sa.Integer, primary_key=True, autoincrement=True),
                                sa.Column('device', sa.Integer, unique=True, index=True), sa.Column('username', sa.String(80), index=True),
                                sa.Column('algo', sa.String(40)), sa.Column('salt', sa.String(64)), sa.Column('hash', sa.String(128)),
                                sa.Column('created_at', sa.DateTime), sa.Column('rotated_at', sa.DateTime), sa.Column('created_by', sa.String(80)),
                                sa.Column('last_auth_at', sa.DateTime), sa.Column('last_auth_ok', sa.Boolean), sa.Column('fails', sa.Integer))
    return T_
