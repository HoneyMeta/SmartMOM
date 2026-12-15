"""质量记录与移模：SCAR、分层审核、客户特殊要求、4M 变更、移模记录；模具补列（模穴数、客户资产、资产归属、资产编号、标准循环）。"""
TITLE = '质量记录与移模：SCAR / 分层审核 / 客户特殊要求 / 4M 变更 / 移模记录'

ADD_COLS = {'tooling': ['cavities', 'customer_asset', 'owner', 'asset_tag', 'std_cycle_s']}


def up(op):
    from ..schema_quality import RECORDS
    for e in RECORDS:
        op.create_table(e.name)
    for t, cols in ADD_COLS.items():
        for col in cols:
            op.add_column(t, col)
