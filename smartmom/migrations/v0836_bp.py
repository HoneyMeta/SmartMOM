"""制造运营基础平台补齐（bp；说明见 docs/dev/base_platform.md）：产前准备、标签体系（产出品 / 原材料 / LPN）、异常维护、工艺段策略、工艺扩展、
工单需求、品质维护（责任归属 / 待检位置 / 保质期方案 / 红牌）、SPC 基础数据、职等、物料扩展、承运商 / 送货预约地点。

新表按 schema_bp.py 建；工单补投产时间 / 产前准备状态，工序补工艺段，物料补包装规格方案 / 保质期方案，员工补职等，不合格品补责任归属，
安灯补异常类型 / 异常信息 / 层级 / 预解除时间，暂停记录补确认；内置角色补权限。
"""
from datetime import datetime

import sqlalchemy as sa

TITLE = '制造运营基础平台补齐：产前准备 / 标签与 LPN / 异常维护 / 工艺段策略 / 工艺与工单扩展 / 品质维护 / SPC 基础 / 物料与供需扩展'

ADD_COLS = {
    'work_order': ['started_at', 'bp_prep'],
    'process': ['bp_phase'],
    'material': ['bp_spec', 'bp_shelf'],
    'employee': ['bp_grade'],
    'ncr': ['bp_resp'],
    'andon': ['bp_etype', 'bp_einfo', 'bp_level', 'pre_closed_at'],
    'op_pause': ['confirmed', 'confirmed_by', 'confirmed_at'],
}


def up(op):
    from ..schema_bp import ENTITIES_BP
    for e in ENTITIES_BP:
        op.create_table(e.name)
    for t, cols in ADD_COLS.items():
        for col in cols:
            op.add_column(t, col)
    op.create_index('ix_bp_label_wo', 'bp_label', ['work_order', 'status'])
    op.create_index('ix_bp_lb_serial_rule', 'bp_lb_serial', ['rule', 'prefix'])
    op.run(_grant, '内置角色补上制造运营基础平台补齐的权限')


def _grant(conn):
    from ..schema import role_t
    from ..schema_bp import ROLE_GRANTS
    now = datetime.now().replace(microsecond=0)
    for code, add in ROLE_GRANTS.items():
        r = conn.execute(sa.select(role_t.c.id, role_t.c.perms, role_t.c.builtin).where(role_t.c.code == code)).first()
        if r is None or not r.builtin:
            continue
        cur = list(r.perms or [])
        new = cur + [p for p in add if p not in cur]
        if new != cur:
            conn.execute(role_t.update().where(role_t.c.id == r.id).values(perms=new, updated_at=now))
