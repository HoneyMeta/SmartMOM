"""仓储物流（wms）：库存状态、收发类型、物料品牌、物料赋码、物料仓储策略、参数覆盖、状态 / 货主叠加账、生产入库 / 其他入库 / 初始库存单、
其他出库 / 报废单、直接调拨 / 调拨申请 / 在途、移库 / 调整 / 状态转换 / 组装拆卸 / 属性变更 / 库存冻结、盘点（方案 / 盘点单 / 复盘 / 盘盈盘亏 / 循环计划 / 差异报告）、
收货 / 上架 / 波次 / 拣货 / 发货 / 补货 / 搬运任务、设备监控 / 告警 / 区域管控 / 接口日志 / 点位映射、可用库存与报表快照。

新表按 schema_wm.py 建；给库存（即时库存字段）、出入库记录、仓库（启用 / 初始化）、库区、库位、物料（品牌）、工厂（库存组织）、料箱（载具）、包装规则（箱规）、
一件一码（序列号台账）、销售退货 / 退供应商 / 委外发料 / 委外退货 / 委外入库 / 收货 / 发货明细补仓储字段（都带 wm_ 前缀）；内置角色补上仓储的权限。
"""
from datetime import datetime

import sqlalchemy as sa

TITLE = '仓储物流：入库 / 出库 / 调拨调整 / 盘点 / 收货上架拣货发货补货 / 设备作业 / 序列号 / 查询报表'


def up(op):
    from ..schema_wm import ENTITIES_WM, EXT_COLS
    for e in ENTITIES_WM:
        op.create_table(e.name)
    for t, cols in EXT_COLS.items():
        for col in cols:
            op.add_column(t, col)
    op.create_index('ix_wm_state_key', 'wm_stock_state', ['material', 'warehouse', 'lot'])
    op.create_index('ix_wm_owner_key', 'wm_stock_owner', ['material', 'warehouse', 'lot'])
    op.create_index('ix_wm_pick_src', 'wm_pick', ['src_entity', 'src_id'])
    op.create_index('ix_wm_rcv_src', 'wm_rcv_task', ['src_entity', 'src_id'])
    op.run(_grant, '内置角色补上仓储物流覆盖的权限')


def _grant(conn):
    from ..schema import role_t
    from ..schema_wm import ROLE_GRANTS
    now = datetime.now().replace(microsecond=0)
    for code, add in ROLE_GRANTS.items():
        r = conn.execute(sa.select(role_t.c.id, role_t.c.perms, role_t.c.builtin).where(role_t.c.code == code)).first()
        if r is None or not r.builtin:
            continue
        cur = list(r.perms or [])
        new = cur + [p for p in add if p not in cur]
        if new != cur:
            conn.execute(role_t.update().where(role_t.c.id == r.id).values(perms=new, updated_at=now))
