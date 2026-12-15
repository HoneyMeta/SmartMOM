"""计划管理（plan）：主生产计划、主计划变更、计划模拟、下达与冻结、产能负荷、产能可承诺、供需明细、供需平衡表、例外消息与规则、预测消耗。

新表按 schema_plan.py 建；MRP 建议补计划订单字段（确认锁定、订单类型 / 来源、下推）、物料计划参数补预测消耗规则 / ABC、销售订单行补承诺交期；内置角色补权限。
"""
from datetime import datetime

import sqlalchemy as sa

TITLE = '计划管理：主生产计划 / 模拟 / 下达冻结 / 产能负荷 / 可承诺 / 供需明细与平衡 / 例外 / 预测消耗 / 计划订单'

ADD_COLS = {
    'mrp_suggestion': ['firm', 'order_type', 'origin', 'qty_pushed', 'push_status', 'push_doc', 'priority', 'suggest_order'],
    'mat_plan': ['fc_rule', 'fc_bwd', 'fc_fwd', 'abc'],
    'so_line': ['promise_date'],
}


def up(op):
    from ..schema_plan import ENTITIES_PLAN
    for e in ENTITIES_PLAN:
        op.create_table(e.name)
    for t, cols in ADD_COLS.items():
        for col in cols:
            op.add_column(t, col)
    op.create_index('ix_pl_element_run_mat', 'pl_element', ['run', 'material'])
    op.create_index('ix_pl_balance_run_mat', 'pl_balance', ['run', 'material'])
    op.run(_grant, '内置角色补上计划管理覆盖的权限')


def _grant(conn):
    from ..schema import role_t
    from ..schema_plan import ROLE_GRANTS
    now = datetime.now().replace(microsecond=0)
    for code, add in ROLE_GRANTS.items():
        r = conn.execute(sa.select(role_t.c.id, role_t.c.perms, role_t.c.builtin).where(role_t.c.code == code)).first()
        if r is None or not r.builtin:
            continue
        cur = list(r.perms or [])
        new = cur + [p for p in add if p not in cur]
        if new != cur:
            conn.execute(role_t.update().where(role_t.c.id == r.id).values(perms=new, updated_at=now))
