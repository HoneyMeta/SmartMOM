"""委外管理（out）：委外用料清单、发料 / 补料 / 退料、供应商库存（台账 / 流水 / 对账）、委外入库（回货明细 / 组件耗用）、损耗台账、超耗扣款、
委外价目表（阶梯价）、可委外物料（供应商资格）、委外结算、进度跟踪、逾期催货、齐套分析、不良品处置、委外退货、返工委外、委外订单变更。

新表按 schema_out.py 建；给委外单补委外模式 / 优先级 / 齐套 / 倒冲 / 损耗 / 结算 / 进度字段，采购发票明细补“委外结算单”；内置角色补上委外的权限。
"""
from datetime import datetime

import sqlalchemy as sa

TITLE = '委外管理：用料清单 / 发料补料 / 供应商库存 / 回货倒冲 / 损耗扣款 / 价目 / 资格 / 结算 / 进度催货 / 齐套 / 处置退货返工 / 变更'

ADD_COLS = {
    'outsource_order': ['mode', 'priority', 'plan_start', 'kit_status', 'kit_sets', 'bf_status', 'loss_judge', 'settle_status', 'qty_settled', 'pct', 'est_finish',
                        'tax_rate', 'demand'],
    'ap_invoice_line': ['os_settle'],
}


def up(op):
    from ..schema_out import ENTITIES_OUT
    for e in ENTITIES_OUT:
        op.create_table(e.name)
    for t, cols in ADD_COLS.items():
        for col in cols:
            op.add_column(t, col)
    op.create_index('ix_os_stock_sup_mat', 'os_stock', ['supplier', 'material'])
    op.run(_grant, '内置角色补上委外管理覆盖的权限')


def _grant(conn):
    from ..schema import role_t
    from ..schema_out import ROLE_GRANTS
    now = datetime.now().replace(microsecond=0)
    for code, add in ROLE_GRANTS.items():
        r = conn.execute(sa.select(role_t.c.id, role_t.c.perms, role_t.c.builtin).where(role_t.c.code == code)).first()
        if r is None or not r.builtin:
            continue
        cur = list(r.perms or [])
        new = cur + [p for p in add if p not in cur]
        if new != cur:
            conn.execute(role_t.update().where(role_t.c.id == r.id).values(perms=new, updated_at=now))
