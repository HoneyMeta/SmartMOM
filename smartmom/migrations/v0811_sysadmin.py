"""系统管理中心：消息通道 / 模板 / 发送记录、特性开关、系统公告、登录日志、在线会话、登录终端、角色互斥、权限交接、脱敏、同意书 / 同意记录、
数据留存、健康检查、企业信息、应用分类 / 应用、行业标准对照、翻译管理、日程。表按 schema_sysadmin.py 建。"""
TITLE = '系统管理中心：消息通道 / 特性开关 / 公告 / 会话与终端 / 角色互斥 / 权限交接 / 脱敏 / 同意 / 留存 / 健康检查 / 应用中心 / 翻译 / 日程'


def up(op):
    from ..schema_sysadmin import ENTITIES_SYSADMIN
    for e in ENTITIES_SYSADMIN:
        op.create_table(e.name)
    op.create_index('ix_user_session_sid', 'user_session', ['sid'])
    op.create_index('ix_login_log_time', 'login_log', ['time'])
