"""开放服务中心 + 集成服务中心：开放应用、API 目录、事件目录、应用订阅、调用日志、连接器、操作、证书、模型、转换、映射、作业、运行记录、消息追踪、编排、三方用户；去重表。"""
TITLE = '开放平台与集成中心：应用 / API / 事件 / 订阅 / 调用日志 / 连接器 / 作业 / 追踪 / 编排'


def up(op):
    from ..schema_openplat import ENTITIES_OPENPLAT, SENT_TABLE
    for e in ENTITIES_OPENPLAT:
        op.create_table(e.name)
    op.create_table(SENT_TABLE)
    op.create_index('ix_api_call_log_time', 'api_call_log', ['time'])
    op.create_index('ix_int_run_job', 'int_run', ['job', 'started'])
