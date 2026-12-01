"""1.1.0 AI 成本控制：每天的大模型用量（每日上限，services/ai_budget.py）。"""
TITLE = 'AI：每日用量'


def up(op):
    op.create_table('ai_usage')
