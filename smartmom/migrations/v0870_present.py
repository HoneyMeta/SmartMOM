"""讲解模式（包 S）：每个用户的讲解状态（开关、路线、上次讲到哪一步、面板偏好）。"""
TITLE = '讲解模式：每个用户的讲解状态'


def up(op):
    op.create_table('present_state')
