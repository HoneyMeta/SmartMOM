"""标准预置（任何安装都写一次）：库存状态、收发类型（含流水原因的识别词）。单据类型的子类型是单据上的选项字段，加新子类型用 业务配置中心 › 字典。"""
from .. import db
from ..i18n import _tr

STATUS = [('good', '良品', 'good', True, True, True, True, True), ('qc', '待检', 'qc', False, False, True, False, False),
          ('ng', '不良', 'ng', False, False, True, False, False), ('frozen', '冻结', 'frozen', False, False, False, False, False),
          ('transit', '在途', 'transit', False, True, False, False, False)]

# 收发类型：(编码, 名称, 方向, 事务分类, 影响可用量, 识别流水原因的消息 id（任一语言都能认出）)
RD = [
    ('purchase', '采购入库', 'in', '采购', True, ('采购入库',)),
    ('purchase_return', '采购退货出库', 'out', '采购', True, ('退供应商',)),
    ('sales', '销售出库', 'out', '销售', True, ('销售发货',)),
    ('sales_return', '销售退货入库', 'in', '销售', True, ('销售退货入库',)),
    ('prod', '生产入库', 'in', '生产', True, ('生产入库',)),
    ('prod_return', '生产退料入库', 'in', '生产', True, ('生产退料',)),
    ('prod_issue', '生产领料', 'out', '生产', True, ('按 BOM 领料', '用料清单领料', '物料申请发料', '炉次炉料消耗')),
    ('outsource_issue', '委外发料', 'move', '委外', True, ('委外发出 {supplier}',)),
    ('outsource', '委外入库', 'in', '委外', True, ('委外回货入库 {s}', '委外收回 {supplier}', '返工委外回货', '委外不良让步接收')),
    ('misc_in', '其他入库', 'in', '其他', True, ('其他入库：{r}',)),
    ('misc_out', '其他出库', 'out', '其他', True, ('其他出库：{p}', '其他出库（拣货）', '成品出库', '发运 {code}')),
    ('scrap', '报废出库', 'out', '其他', True, ('报废：{r}', '委外不良报废', '委外报废 {scrap:g} / 丢失 {lost:g}')),
    ('transfer', '仓库调拨', 'move', '调拨', True, ('直接调拨', '调拨调出 → 在途', '调拨调入')),
    ('transfer_loss', '在途损耗', 'out', '调拨', True, ('在途损耗：{r}',)),
    ('move', '库内移库', 'move', '库内', False, ('移库：{r}',)),
    ('putaway', '上架', 'move', '库内', False, ('上架 {s}',)),
    ('pick', '拣货移位', 'move', '库内', False, ('拣货（边拣边扣）',)),
    ('replen', '补货移位', 'move', '库内', False, ('补货：存储位 → 拣货位',)),
    ('adjust', '库存调整', 'adjust', '调整', True, ('库存调整：{r}', '批次调整：{a} → {b}', '盘点：账面 {cur:g}，实盘 {float:g}')),
    ('count_gain', '盘盈', 'in', '盘点', True, ('盘盈',)),
    ('count_loss', '盘亏', 'out', '盘点', True, ('盘亏',)),
    ('init', '期初库存', 'in', '期初', True, ('期初库存',)),
    ('assembly_in', '组装拆卸入库', 'in', '库内', True, ('组装成品入库', '拆卸子件入库')),
    ('assembly_out', '组装拆卸出库', 'out', '库内', True, ('组装领用子件', '拆卸成品出库')),
    ('attr', '属性变更', 'adjust', '库内', False, ('批号变更：{a} → {b}',)),
    ('auto', '自动线流转', 'in', '生产', True, ('毛坯转储',)),
]
RD_MATCH = {code: msgids for code, _n, _d, _c, _a, msgids in RD}

def run(c):
    """预置（只补缺的，不改已有）。"""
    for code, name, base, sell, buy, move, avail, issue in STATUS:
        if not db.get(c, 'wm_stock_status', code=code):
            db.insert(c, 'wm_stock_status', {'code': code, 'name': _tr(name), 'base': base, 'can_sell': sell, 'can_buy': buy, 'can_move': move, 'in_avail': avail,
                                             'can_issue': issue, 'enabled': True, 'builtin': True}, raw=True)
    for code, name, d, cat, avail, msgids in RD:
        if not db.get(c, 'wm_rd_type', code=code):
            db.insert(c, 'wm_rd_type', {'code': code, 'name': _tr(name), 'direction': d, 'category': _tr(cat), 'affect_avail': avail, 'enabled': True, 'builtin': True,
                                        'match': None, 'txn_n': 0}, raw=True)
