"""过程管理引擎：过程定义 / 步骤 / 行为 / 工位绑定 / 执行记录（扫码工位）、看板定义、扫码会话。"""
TITLE = '过程管理引擎 / 看板'


def up(op):
    for name in ('ps_process', 'ps_step', 'ps_behavior', 'ps_binding', 'ps_log', 'board_def', 'ps_session'):
        op.create_table(name)
