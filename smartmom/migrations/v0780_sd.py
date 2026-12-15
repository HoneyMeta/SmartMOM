"""客户与销售（sd）：客户经营档案、收货地址、伙伴功能、证照、黑名单、信用额度 / 规则 / 政策、销售组织 / 区域 / 渠道 / 团队 / 业务员、订单类型、物料销售信息、交货方式、
加工费率、价格策略、询价、价格 BOM、模拟报价、销售合同与回款计划、订单变更、库存预留、签收回单、补发订单、投诉策略、对账收款策略与催收记录。

新表按 schema_sd.py 建；销售订单 / 订单行 / 报价单 / 报价明细 / 客户投诉 / 包装规则补字段；内置角色补权限。
"""
from datetime import datetime

import sqlalchemy as sa

TITLE = '客户与销售：经营档案 / 信用 / 黑名单 / 价格策略 / 询价与价格 BOM / 合同 / 预留 / 签收 / 补发 / 变更 / 催收'

ADD_COLS = {
    'sales_order': ['order_type', 'channel', 'region', 'rep', 'contract', 'ship_addr', 'bill_to', 'payer', 'delivery_method', 'cust_confirm', 'cust_confirm_at',
                    'cust_confirm_note', 'free'],
    'so_line': ['qty_reserved', 'min_price'],
    'quotation': ['inquiry', 'qversion', 'prev', 'latest', 'cost', 'margin_pct'],
    'quotation_line': ['unit_cost', 'margin_pct', 'cost_src'],
    'complaint': ['category', 'channel', 'response_due', 'close_due', 'overdue', 'responded_at', 'compensation', 'satisfaction', 'sales_order'],
    'pack_rule': ['carton_dims', 'carton_weight', 'pack_material', 'pallet_type'],
}


def up(op):
    from ..schema_sd import ENTITIES_SD
    for e in ENTITIES_SD:
        op.create_table(e.name)
    for t, cols in ADD_COLS.items():
        for col in cols:
            op.add_column(t, col)
    op.create_index('ix_sd_reserve_mat', 'sd_reserve', ['material', 'status'])
    op.create_index('ix_sd_dunning_inv', 'sd_dunning_log', ['invoice', 'rule'])
    op.run(_grant, '内置角色补上客户与销售覆盖的权限')


def _grant(conn):
    from ..schema import role_t
    from ..schema_sd import ROLE_GRANTS
    now = datetime.now().replace(microsecond=0)
    for code, add in ROLE_GRANTS.items():
        r = conn.execute(sa.select(role_t.c.id, role_t.c.perms, role_t.c.builtin).where(role_t.c.code == code)).first()
        if r is None or not r.builtin:
            continue
        cur = list(r.perms or [])
        new = cur + [p for p in add if p not in cur]
        if new != cur:
            conn.execute(role_t.update().where(role_t.c.id == r.id).values(perms=new, updated_at=now))
