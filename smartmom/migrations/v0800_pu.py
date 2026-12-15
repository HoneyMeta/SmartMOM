"""采购与供应商（pu）：供应商地点 / 联系人 / 账户要素核验、准入申请与检查项、证照类型与适用分类、资质证照、供货品类认可、采购员与职责、单据类型、
询价 / 报价 / 询比价、采购价目表、采购合同、变更管理、到货通知、容差策略、付款申请、催货、评估模板 / 评估记录、绩效指标与记分卡明细、特殊运费、
分级与调级、冻结与解冻、黑名单与留痕、报表订阅。

新表按 schema_pu.py 建；供应商 / 供货清单 / 客商分类 / 组织 / 银行账户 / 审核计划 / 不符合项 / 供应商绩效 / 采购订单 / 明细 / 请购 / 收货 / 退供 / 采购发票 / 明细补字段；
内置角色补权限。
"""
from datetime import datetime

import sqlalchemy as sa

TITLE = '采购与供应商：供应商库 / 准入 / 证照 / 寻源比价 / 价目表 / 合同 / 变更 / 到货通知 / 容差 / 付款申请 / 评估与记分卡 / 调级 / 冻结 / 黑名单'


def up(op):
    from ..schema_pu import ADD_COLS, ENTITIES_PU
    for e in ENTITIES_PU:
        op.create_table(e.name)
    for t, cols in ADD_COLS.items():
        for col in cols:
            op.add_column(t, col)
    op.create_index('ix_pu_cert_sup_type', 'pu_cert', ['supplier', 'ctype'])
    op.create_index('ix_pu_freeze_sup_st', 'pu_freeze', ['supplier', 'status'])
    op.create_index('ix_pu_price_line_mat', 'pu_price_line', ['material', 'pl'])
    op.run(_grant, '内置角色补上采购与供应商覆盖的权限')


def _grant(conn):
    from ..schema import role_t
    from ..schema_pu import ROLE_GRANTS
    now = datetime.now().replace(microsecond=0)
    for code, add in ROLE_GRANTS.items():
        r = conn.execute(sa.select(role_t.c.id, role_t.c.perms, role_t.c.builtin).where(role_t.c.code == code)).first()
        if r is None or not r.builtin:
            continue
        cur = list(r.perms or [])
        new = cur + [p for p in add if p not in cur]
        if new != cur:
            conn.execute(role_t.update().where(role_t.c.id == r.id).values(perms=new, updated_at=now))
