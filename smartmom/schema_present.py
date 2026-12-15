"""讲解模式的表：每个用户一行讲解状态。不走通用增删改查，只由 smartmom/present/api.py 读写。

present_state：enabled 开关、route 当前路线（main 主线 / full 完整）、steps 每条路线上次讲到的步骤 id（{"main": "flow-wo-3", "full": "p:/e/work_order"}）、
prefs 面板偏好（collapsed 折叠成一行、scale 文字放大倍数）。
"""
import sqlalchemy as sa

T: dict[str, sa.Table] = {}


def define_tables(metadata):
    T['present_state'] = sa.Table('present_state', metadata, sa.Column('id', sa.Integer, primary_key=True, autoincrement=True),
                                  sa.Column('username', sa.String(80), unique=True, index=True), sa.Column('enabled', sa.Boolean),
                                  sa.Column('route', sa.String(20)), sa.Column('steps', sa.JSON), sa.Column('prefs', sa.JSON),
                                  sa.Column('updated_at', sa.DateTime))
    return T
