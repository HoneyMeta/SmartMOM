"""AI 改造（C1）：助手会话状态（工作集 / 计划步骤）、助手附件、每天的大模型用量（每日上限）。"""
TITLE = 'AI：助手附件 / 会话工作集 / 每日用量'


def up(op):
    op.add_column('assistant_thread', 'state')
    op.create_table('assistant_file')
    op.create_table('ai_usage')
