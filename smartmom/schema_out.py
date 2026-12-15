"""委外管理（out）的实体：委外用料清单、委外发料 / 补料 / 退料、供应商库存（台账 + 流水 + 对账）、委外入库（回货 + 检验 + 倒冲）、
损耗台账、超耗扣款（双人复核）、委外价目表（阶梯价）、可委外物料（资格）、委外结算、进度跟踪、逾期催货、齐套分析、不良品处置、委外退货、
返工委外、委外订单变更；并给已有的委外单（outsource_order）补委外模式 / 优先级 / 齐套 / 倒冲 / 损耗 / 结算 / 进度字段。
schema.py 在建表之前调用 extend(ENTITIES)。代码在 smartmom/out，说明见 docs/dev/out.md；迁移 migrations/v0740_out.py。
"""
from .i18n import _tr  # noqa: F401
from .schema import B, CODE, D, DT, E, EN, I, J, N, R, S, T  # noqa: F401  （schema 正在初始化：这里只取它已定义的辅助函数）

M = '委外加工'           # 权限键 outsource（schema_exec 已登记）：planner / warehouse 已有 outsource.*
MODULES: dict = {}
ROLE_GRANTS = {
    'qc': ['outsource.os_receipt.read', 'outsource.os_receipt.inspect', 'outsource.os_receipt.judge', 'outsource.os_dispose.*', 'outsource.os_return.*',
           'outsource.os_rework.*', 'outsource.os_loss.read', 'outsource.outsource_order.read'],
    'buyer': ['outsource.*'],
    'finance': ['outsource.os_settle.*', 'outsource.os_deduct.*', 'outsource.os_price.read', 'outsource.os_stock.read', 'outsource.os_loss.read',
                'outsource.os_receipt.read', 'outsource.outsource_order.read'],
    'manager': ['outsource.*'],
}

MODE = {'issue': '发料委外', 'buyout': '买断委外', 'direct': '直发委外', 'oper': '工序委外'}
PRIO = {'low': '低', 'mid': '中', 'high': '高', 'urgent': '紧急'}
KIT = {'short': '缺料', 'partial': '部分齐套', 'ok': '已齐套'}
BF = {'wait': '待倒冲', 'done': '已倒冲', 'diff': '倒冲差异', 'shared': '差异已分摊'}
LOSS = {'normal': '损耗正常', 'near': '接近上限', 'over': '超标准损耗', 'deducted': '已扣款'}
SETTLE = {'none': '未结算', 'partial': '部分结算', 'done': '已结算'}
RECON = {'pending': '待发出', 'sent': '待对方确认', 'confirmed': '对方已确认', 'disputed': '存在争议', 'archived': '已归档'}
INSP = {'pending': '待检', 'inspecting': '检验中', 'ok': '合格', 'concession': '让步接收', 'ng': '不合格'}
RESP = {'supplier': '供应商责任', 'our_material': '本方来料不良', 'process': '工艺方案问题', 'ours': '本方责任', 'force': '不可抗力'}
BEARER = {'ours': '本方承担', 'supplier': '供应商承担', 'shared': '双方分摊', 'third': '第三方承担'}
OWN = {'ours': '本方所有', 'supplier': '供应商所有', 'customer': '客户财产'}
ISSUE_MODE = {'issue': '领用发料', 'backflush': '倒冲发料'}
SUPPLY = {'ours': '本方提供', 'supplier': '供应商自备'}
DOC_ST = {'draft': '草稿', 'approved': '已审核', 'posted': '已过账', 'void': '已作废'}
BIZ = {'plan': '计划', 'confirmed': '计划确认', 'released': '下达', 'done': '完工', 'closed': '结案'}
AGE = {'d30': '30 天内', 'd60': '30~60 天', 'd90': '60~90 天', 'd90p': '90 天以上'}

ENTITIES_OUT = [
    # ───────── 委外用料清单（订单级 BOM） ─────────
    E('os_bom', '委外用料清单', M, [
        CODE('用料清单号', auto='WL{d}{n:03}'), S('version', '版本', default='V1'), R('order', '委外订单', 'outsource_order', req=True), D('doc_date', '单据日期'),
        R('product', '产品', 'material', hint='不填 = 委外单的物料'), N('qty', '委外数量'), R('process', '委外工序', 'process'), S('supplier', '供应商', ro=True),
        I('line_count', '组件行数', ro=True, default=0), I('n_ours', '本方提供', ro=True, default=0), I('n_supplier', '供应商自备', ro=True, default=0),
        I('n_backflush', '倒冲组件', ro=True, default=0), N('need_total', '应发数量合计', ro=True, default=0), N('issued_total', '已发数量合计', ro=True, default=0),
        N('amount', '组件金额', ro=True, default=0), EN('kit_status', '齐套状态', KIT, ro=True), EN('bf_status', '倒冲状态', BF, default='wait', ro=True),
        EN('status', '状态', DOC_ST, default='draft', ro=True), T('remark', '备注')],
      children=[('os_bom_line', 'bom')], actions={'copy_std': '复制标准 BOM', 'recalc': '重算应发数量', 'approve': '审核', 'void': '作废'}),
    E('os_bom_line', '用料组件', M, [
        R('bom', '用料清单', 'os_bom', req=True), I('seq', '行号'), R('material', '组件', 'material', req=True), N('unit_qty', '单位用量', req=True, default=1),
        N('loss_pct', '标准损耗 %', default=0), N('qty_need', '应发数量', ro=True), N('qty_issued', '已发数量', ro=True, default=0), N('qty_bf', '已倒冲', ro=True, default=0),
        N('qty_pending', '待发数量', ro=True, default=0), EN('issue_mode', '发料方式', ISSUE_MODE, default='backflush'), EN('supply', '供应类型', SUPPLY, default='ours'),
        R('warehouse', '发料仓库', 'warehouse'), N('std_cost', '标准成本', ro=True), N('amount', '组件金额', ro=True), S('remark', '备注', list=False)],
      menu=False, order='seq'),

    # ───────── 委外发料 / 补料 / 退料 ─────────
    E('os_issue', '委外发料单', M, [
        CODE('发料单号', auto='WF{d}{n:03}'), EN('kind', '类型', {'issue': '委外发料', 'supplement': '委外补料', 'return': '委外退料'}, default='issue'),
        R('order', '委外订单', 'outsource_order', req=True), D('issue_date', '发料日期'), S('supplier', '供应商', ro=True), I('supplier_id', '供应商 ID', ro=True, list=False),
        R('receipt', '来源回货单', 'os_receipt', hint='补料：超耗来源的回货单'), EN('resp', '责任判定', RESP), B('deduct', '是否扣款', default=False),
        N('deduct_amount', '扣款金额', ro=True, default=0), EN('priority', '优先级', PRIO, default='mid'), R('warehouse', '发出仓库', 'warehouse'),
        I('line_count', '明细行数', ro=True, default=0), N('qty_total', '数量合计', ro=True, default=0), N('amount', '成本金额', ro=True, default=0),
        EN('status', '状态', DOC_ST, default='draft', ro=True), S('approved_by', '审核人', ro=True, list=False), T('remark', '备注')],
      children=[('os_issue_line', 'issue')], actions={'from_bom': '按用料清单带出', 'from_over': '按超耗生成', 'approve': '审核', 'post': '过账', 'void': '作废'}),
    E('os_issue_line', '发料明细', M, [
        R('issue', '发料单', 'os_issue', req=True), I('seq', '行号'), R('material', '物料', 'material', req=True), N('qty', '数量', req=True),
        N('qty_over', '超耗用量', list=False), R('warehouse', '仓库', 'warehouse'), S('lot', '批次'), N('std_cost', '标准成本', ro=True), N('amount', '成本金额', ro=True),
        N('deduct_amount', '扣款金额', default=0, list=False), EN('ownership', '物权归属', OWN, default='ours'), S('remark', '备注', list=False)], menu=False, order='seq'),

    # ───────── 供应商库存 ─────────
    E('os_stock', '供应商库存', M, [
        CODE('台账编号', auto='GK{d}{n:04}'), S('supplier', '供应商', search=True), I('supplier_id', '供应商 ID', list=False), R('material', '组件', 'material'),
        S('unit', '单位'), N('opening', '期初结存', default=0), N('qty_in', '本期入账', default=0), N('qty_bf', '倒冲耗用', default=0), N('qty_return', '退料', default=0),
        N('qty_scrap', '超耗与报废', default=0), N('qty_out', '本期出账', default=0), N('balance', '期末结存', default=0), N('std_cost', '标准成本'), N('amount', '结存金额'),
        EN('ownership', '物权归属', OWN, default='ours'), I('age_days', '在制账龄（天）', default=0), EN('age_band', '账龄档位', AGE, default='d30'),
        EN('recon_status', '对账状态', RECON, default='pending'), N('recon_book', '对账账面数', list=False), N('recon_qty', '对方确认数', list=False),
        N('recon_diff', '对账差异', list=False), DT('recon_at', '对账时间', list=False), D('first_issue', '首次发料日'), DT('last_txn', '最后发生'),
        I('txn_count', '流水笔数', default=0), S('period', '期间', list=False), T('remark', '备注')],
      internal=True, children=[('os_stock_txn', 'stock')], order='-id',
      actions={'recon_start': '发起对账', 'recon_confirm': '对方确认', 'recon_archive': '归档', 'refresh': '重算'}),
    E('os_stock_txn', '供应商库存流水', M, [
        R('stock', '台账', 'os_stock', req=True), DT('time', '发生时间'),
        EN('ttype', '事务类型', {'issue': '委外发料', 'supplement': '委外补料', 'backflush': '回货倒冲', 'return': '委外退料', 'scrap': '超耗与报废', 'adjust': '对账调整'}),
        S('ref_doc', '来源单号'), R('order', '委外订单', 'outsource_order'), N('qty_in', '入账数量', default=0), N('qty_out', '出账数量', default=0),
        N('balance', '结存数量'), S('lot', '批次'), N('std_cost', '标准成本'), N('amount', '金额'), S('remark', '备注', list=False)],
      internal=True, menu=False, order='-id'),

    # ───────── 委外入库（回货） ─────────
    E('os_receipt', '委外入库', M, [
        CODE('回货单号', auto='WR{d}{n:03}'), D('receipt_date', '回货日期'), S('batch', '交货批次'), R('order', '委外订单', 'outsource_order', req=True),
        EN('mode', '委外模式', MODE, ro=True), S('supplier', '供应商', ro=True), I('supplier_id', '供应商 ID', ro=True, list=False), DT('plan_finish', '计划完工', ro=True),
        I('delay_days', '延误天数', ro=True, default=0), R('os_return', '来源退货单', 'os_return', list=False, hint='返工 / 换货回来的货'),
        I('line_count', '明细行数', ro=True, default=0), N('qty', '回货数量', ro=True, default=0), N('qty_ok', '合格数量', ro=True, default=0),
        N('qty_ng', '不合格数量', ro=True, default=0), N('bf_total', '倒冲耗用合计', ro=True, default=0), N('fee', '加工费', ro=True, default=0),
        N('fee_tax', '加工费价税合计', ro=True, default=0), EN('fee_basis', '加工费口径', {'unit': '按单价计算', 'total': '录总额分摊', 'mixed': '口径混合'}, default='unit'),
        N('fee_input', '录入加工费总额', list=False), EN('alloc', '分摊方式', {'qty': '按数量', 'amount': '按金额'}, default='qty', list=False),
        R('warehouse', '入库仓库', 'warehouse', req=True), S('bond_code', '保税码', list=False), EN('insp_status', '检验汇总', INSP, default='pending', ro=True),
        R('insp_record', '回货检验单', 'insp_record', ro=True), EN('bf_status', '倒冲状态', BF, default='wait', ro=True), EN('loss_judge', '损耗判定', LOSS, ro=True),
        EN('settle_status', '结算状态', SETTLE, default='none', ro=True), EN('status', '状态', {'draft': '草稿', 'inspecting': '检验中', 'posted': '已入库', 'void': '已作废'},
                                                                             default='draft', ro=True), T('remark', '备注')],
      children=[('os_receipt_line', 'receipt'), ('os_receipt_use', 'receipt')],
      actions={'inspect': '转回货检验', 'judge': '检验结论', 'post': '确认入库', 'void': '作废'}),
    E('os_receipt_line', '回货明细', M, [
        R('receipt', '回货单', 'os_receipt', req=True), I('seq', '行号'), R('material', '物料', 'material', req=True), N('qty', '回货数量', req=True),
        N('qty_ok', '合格数量'), N('qty_ng', '不合格', default=0), N('qty_in', '已入库', ro=True, default=0), N('qty_settled', '已结算', ro=True, default=0),
        N('price', '加工单价'), N('tax_rate', '税率 %', default=13), N('fee', '加工费', ro=True), N('fee_tax', '加工费价税', ro=True), S('price_src', '取价来源', ro=True, list=False),
        R('process', '委外工序', 'process'), S('lot', '批次号'), R('warehouse', '入库仓库', 'warehouse', list=False), EN('insp_result', '检验结论', INSP, ro=True),
        N('std_loss', '标准损耗 %', ro=True, list=False), N('act_loss', '实际损耗 %', ro=True, list=False), N('over_loss', '超损耗 %', ro=True, list=False),
        S('remark', '备注', list=False)], menu=False, order='seq'),
    E('os_receipt_use', '回货组件耗用', M, [
        R('receipt', '回货单', 'os_receipt', req=True), R('material', '组件', 'material', req=True), N('std_qty', '标准耗用', ro=True), N('act_qty', '实际耗用',
                                                                                                                                     hint='供应商报的实耗；不填 = 按标准'),
        N('diff', '差异', ro=True), N('unit_qty', '单位用量', ro=True, list=False), N('loss_pct', '标准损耗 %', ro=True, list=False),
        B('manual', '供应商已报实耗', ro=True, default=False, list=False), S('remark', '备注', list=False)], menu=False),

    # ───────── 损耗台账 / 超耗扣款 ─────────
    E('os_loss', '损耗台账', M, [
        CODE('台账项编号', auto='SH{d}{n:04}'), R('order', '委外订单', 'outsource_order'), S('period', '统计期间'), S('supplier', '供应商', search=True),
        EN('mode', '委外模式', MODE, list=False), R('product', '成品', 'material'), R('process', '委外工序', 'process', list=False), R('component', '子件', 'material'),
        S('unit', '单位', list=False), N('std_cost', '组件标准成本', list=False), N('unit_qty', '单位用量'), EN('issue_mode', '发料方式', ISSUE_MODE, list=False),
        EN('supply', '供应类型', SUPPLY, list=False), N('qty_good', '合格回货量'), N('net_use', '理论净用量'), N('std_use', '标准耗用'), N('act_use', '实际耗用'),
        N('use_diff', '耗用差异'), N('std_loss_pct', '标准损耗率 %'), N('act_loss_pct', '实际损耗率 %'), N('std_loss_qty', '标准损耗量', list=False),
        N('act_loss_qty', '实际损耗量', list=False), N('over_qty', '超耗量'), N('over_pct', '超耗率 %', list=False), N('tol_pct', '容差率 %', list=False),
        N('tol_qty', '容差量', list=False), EN('judge', '损耗判定', LOSS), EN('resp', '责任判定', RESP, list=False), N('std_loss_amt', '标准损耗金额', list=False),
        N('act_loss_amt', '实际损耗金额', list=False), N('over_amt', '超耗金额'), N('deducted_amt', '已扣款金额', default=0), R('deduct', '超损耗扣款单', 'os_deduct', list=False),
        I('batches', '回货批次数', list=False), I('over_batches', '其中超耗批次', list=False), DT('calc_at', '统计时间', list=False)],
      internal=True, children=[('os_loss_line', 'loss')], order='-id', actions={'deduct': '开超损耗扣款单', 'review_std': '标准损耗率复核'}),
    E('os_loss_line', '损耗批次明细', M, [
        R('loss', '台账项', 'os_loss', req=True), R('receipt', '委外回货单', 'os_receipt'), D('receipt_date', '回货日期'), S('lot', '批次号'), N('qty_good', '合格回货量'),
        N('net_use', '理论净用量'), N('std_use', '标准耗用'), N('act_use', '实际耗用'), N('over_qty', '超耗量'), N('over_amt', '超耗金额'), EN('judge', '本批判定', LOSS)],
      internal=True, menu=False),
    E('os_deduct', '超耗扣款单', M, [
        CODE('扣款单号', auto='KK{d}{n:03}'), D('apply_date', '申请日期'), S('period', '所属期间'),
        EN('progress', '扣款进度', {'first': '待初审', 'review': '待复核', 'approved': '已核准待兑现', 'settled': '已在结算扣回', 'rejected': '复核驳回'}, default='first', ro=True),
        EN('priority', '优先级', PRIO, default='mid'), EN('source', '来源', {'loss': '损耗台账', 'supplement': '委外补料', 'return': '退货索赔', 'dispose': '不良处置',
                                                                       'rework': '返工索赔', 'manual': '手工'}, default='manual'),
        S('supplier', '供应商', req=True, search=True), I('supplier_id', '供应商 ID', list=False), R('order', '委外订单', 'outsource_order'), R('loss', '台账项', 'os_loss', list=False),
        R('component', '超耗子件', 'material'), N('std_cost', '组件标准成本', list=False), N('qty_good', '合格回货量', list=False), N('std_use', '标准耗用', list=False),
        N('act_use', '实际耗用', list=False), N('over_qty', '超耗量'), N('tol_free', '容差内免扣量', list=False), N('qty_deduct', '应扣数量'),
        EN('base', '扣款基数口径', {'std_cost': '按标准成本', 'price': '按采购价'}, default='std_cost', list=False), EN('resp', '责任判定', RESP, default='supplier'),
        S('first_by', '初审人', ro=True), DT('first_at', '初审时间', ro=True, list=False), S('first_note', '初审意见', list=False),
        S('review_by', '复核人', ro=True), DT('review_at', '复核时间', ro=True, list=False), S('review_note', '复核意见', list=False),
        N('amount_apply', '申请扣款金额'), N('amount_ok', '核准扣款金额', ro=True), N('amount_cut', '核减金额', ro=True, list=False), S('cut_reason', '核减理由', list=False),
        R('settle', '兑现结算单', 'os_settle', ro=True), EN('cash_status', '兑现状态', SETTLE, default='none', ro=True), T('remark', '说明')],
      actions={'first_ok': '初审通过', 'approve': '复核核准', 'partial': '部分核准', 'reject': '驳回'}),

    # ───────── 委外价目表 / 可委外物料 ─────────
    E('os_price', '委外价目表', M, [
        CODE('价目编号', auto='JM{d}{n:03}'), D('doc_date', '制定日期'), EN('status', '价目状态', {'draft': '草稿', 'active': '生效', 'expired': '已失效'}, default='draft', ro=True),
        D('eff_from', '生效日期'), D('eff_to', '失效日期'), I('days_left', '剩余天数', ro=True), EN('pricing', '定价方式', {'fixed': '固定单价', 'tier': '阶梯价'}, default='fixed'),
        S('contract_no', '框架协议号', list=False), I('priority', '优先级', default=10), R('supplier', '供应商', 'supplier', req=True), R('material', '物料', 'material', req=True),
        R('process', '委外工序', 'process'), S('unit', '计价单位', default='件'), N('base_price', '基准单价', req=True), N('tax_rate', '税率 %', default=13),
        N('price_tax', '含税单价', ro=True), N('prev_price', '上一版单价', ro=True, list=False), N('adj_amt', '调价额', ro=True, list=False), N('adj_pct', '调价幅度 %', ro=True),
        S('adj_reason', '调价原因', list=False), I('tier_count', '阶梯档数', ro=True, default=0), I('ref_count', '对账引用次数', ro=True, default=0), T('remark', '备注')],
      children=[('os_price_tier', 'price')], actions={'activate': '生效', 'adjust': '登记调价申请', 'check': '取价核对', 'expire': '失效'}),
    E('os_price_tier', '阶梯价区间', M, [
        R('price', '价目', 'os_price', req=True), I('seq', '阶梯档'), N('qty_from', '起始数量', default=0), N('qty_to', '终止数量', hint='空 = 不封顶'),
        N('unit_price', '档位单价', req=True), N('tax_rate', '税率 %'), N('price_tax', '含税单价', ro=True), N('vs_base_pct', '较基准价 %', ro=True), S('remark', '说明', list=False)],
      menu=False, order='seq'),
    E('os_qualify', '可委外物料', M, [
        CODE('资格编号', auto='ZG{d}{n:03}'), B('allowed', '允许委外', default=True),
        EN('status', '认可状态', {'draft': '草稿', 'reviewing': '评审中', 'approved': '已认可', 'expired': '已过期', 'revoked': '已撤销'}, default='draft', ro=True),
        R('material', '物料', 'material', req=True), R('process', '默认工序', 'process'), R('default_supplier', '默认供应商', 'supplier'), I('alt_count', '备选供应商数', ro=True, default=0),
        D('eff_from', '认可生效日'), D('eff_to', '认可失效日'), I('days_left', '距失效天数', ro=True), B('warn', '临期预警', ro=True, default=False),
        B('fa_pass', '首件通过', default=False), S('fa_report', '首件报告号', list=False), D('fa_date', '首件确认日', list=False), S('fa_by', '首件确认人', list=False),
        N('default_price', '默认加工单价'), S('price_source', '取价来源', ro=True, list=False), N('std_loss_pct', '标准损耗率 %', default=0.5), N('lead_days', '标准加工周期 天', default=3),
        N('min_qty', '最小委外量', list=False), T('remark', '备注')],
      children=[('os_qualify_sup', 'qualify')], actions={'review': '发起认可评审', 'approve': '认可通过', 'renew': '续期', 'revoke': '撤销'}),
    E('os_qualify_sup', '供应商资格明细', M, [
        R('qualify', '资格', 'os_qualify', req=True), R('supplier', '供应商', 'supplier', req=True), B('is_default', '默认', default=False),
        EN('status', '认可状态', {'approved': '已认可', 'trial': '试用', 'suspended': '暂停'}, default='approved'), D('eff_from', '认可起'), D('eff_to', '认可止'),
        N('price', '加工单价'), B('fa_pass', '首件通过', default=False), N('daily_cap', '日产能'), N('lead_days', '加工周期 天'), I('hist_batches', '历史回货批次', ro=True, default=0),
        S('remark', '备注', list=False)], menu=False),

    # ───────── 委外结算 ─────────
    E('os_settle', '委外结算单', M, [
        CODE('结算单号', auto='JS{d}{n:03}'), S('period', '结算账期', hint='如 2026-11'), D('settle_date', '结算日期', req=True), S('supplier', '供应商', req=True, search=True),
        I('supplier_id', '供应商 ID', list=False), S('terms', '付款条件', list=False), I('receipt_count', '回货单数', ro=True, default=0), I('line_count', '明细行数', ro=True, default=0),
        N('qty', '结算数量', ro=True, default=0), N('fee', '加工费', ro=True, default=0), N('loss_deduct', '超损耗扣款', ro=True, default=0), N('other_deduct', '其他扣款', ro=True, default=0),
        N('net', '应付净额', ro=True, default=0), N('tax_rate', '税率 %', default=13), N('tax', '税额', ro=True, default=0), N('total', '价税合计', ro=True, default=0),
        N('invoiced', '已开票金额', ro=True, default=0), N('uninvoiced', '未开票金额', ro=True, default=0), EN('recon', '对账确认', RECON, default='pending', ro=True),
        EN('settle_status', '结算状态', SETTLE, default='none', ro=True), EN('loss_judge', '损耗判定', LOSS, ro=True), S('dispute_note', '对方意见', list=False),
        EN('status', '状态', {'draft': '草稿', 'confirmed': '已确认', 'void': '已作废'}, default='draft', ro=True), T('remark', '备注')],
      children=[('os_settle_line', 'settle')], actions={'collect': '生成结算明细', 'send': '发送确认', 'supplier_reply': '对方回复', 'add_deduct': '登记扣款',
                                                       'confirm': '确认结算', 'to_invoice': '下推供应商发票', 'void': '作废'}),
    E('os_settle_line', '结算明细', M, [
        R('settle', '结算单', 'os_settle', req=True), I('seq', '行号'),
        EN('kind', '类型', {'fee': '加工费', 'rework': '返工工费', 'loss': '超耗扣款', 'other': '其他扣款'}, default='fee'), R('material', '物料', 'material'),
        N('qty', '结算数量', default=0), N('qty_ng', '不合格', default=0, list=False), N('price', '加工单价'), N('tax_rate', '税率 %', list=False), N('fee', '加工费', default=0),
        N('std_loss', '标准损耗 %', list=False), N('act_loss', '实际损耗 %', list=False), N('over_qty', '超耗数量', list=False), N('deduct', '扣款', default=0),
        N('net', '应付净额', default=0), N('total', '价税合计', default=0), R('process', '委外工序', 'process', list=False), R('receipt', '来源回货单', 'os_receipt'),
        R('receipt_line', '回货行', 'os_receipt_line', list=False), R('order', '委外订单', 'outsource_order', list=False), D('receipt_date', '回货日期', list=False),
        R('rework', '返工单', 'os_rework', list=False), R('deduct_doc', '扣款单', 'os_deduct', list=False), S('remark', '备注', list=False)], menu=False, order='seq'),

    # ───────── 进度跟踪 / 逾期催货 ─────────
    E('os_progress', '委外进度跟踪', M, [
        CODE('进度单号', auto='JD{d}{n:03}'), R('order', '委外订单', 'outsource_order', req=True), D('doc_date', '单据日期'), EN('biz_status', '业务状态', BIZ, default='released'),
        EN('priority', '优先级', PRIO, default='mid'), S('supplier', '供应商', ro=True), R('product', '产品', 'material', ro=True), N('qty', '委外数量', ro=True),
        N('qty_done', '已完工', ro=True, default=0), N('qty_wip', '在制数量', ro=True, default=0), N('qty_back', '已回货', ro=True, default=0), N('qty_left', '未完工', ro=True, default=0),
        N('pct', '完工进度 %', ro=True, default=0), I('op_count', '工序数', ro=True, default=0), S('current_op', '当前工序', ro=True), EN('kit_status', '齐套状态', KIT, ro=True),
        D('plan_start', '计划开工'), D('plan_finish', '计划完工'), D('act_start', '实际开工', ro=True), D('est_finish', '预计完工', ro=True), I('delay_days', '预计延误（天）', ro=True, default=0),
        T('remark', '备注')],
      children=[('os_progress_op', 'progress')], actions={'report': '登记进度', 'chase': '发起催货', 'close': '结案'}),
    E('os_progress_op', '工序进度', M, [
        R('progress', '进度单', 'os_progress', req=True), I('seq', '工序号'), R('process', '工序', 'process'), S('op_name', '工序名称'), N('std_hours', '标准工时 h'),
        N('qty_in', '投入数量', default=0), N('qty_out', '产出数量', default=0), N('qty_ok', '合格数量', default=0), N('qty_ng', '不良数量', default=0),
        N('qty_wip', '在制数量', ro=True, default=0), N('qty_left', '未完工', ro=True, default=0), N('std_loss', '标准损耗 %', list=False), N('act_loss', '实际损耗 %', ro=True, list=False),
        D('plan_start', '计划开工', list=False), D('plan_finish', '计划完工', list=False), D('act_start', '实际开工', ro=True), D('act_finish', '实际完工', ro=True),
        EN('status', '工序状态', {'wait': '未开工', 'running': '进行中', 'done': '已完工'}, default='wait', ro=True), S('remark', '备注', list=False)], menu=False, order='seq'),
    E('os_chase', '逾期催货', M, [
        CODE('预警编号', auto='YJ{d}{n:03}'), D('warn_date', '预警日期'), EN('wtype', '预警类型', {'overdue': '已逾期', 'predicted': '预计逾期', 'due_soon': '临期'}),
        EN('risk', '风险等级', {'low': '低', 'mid': '中', 'high': '高', 'critical': '严重'}, default='mid'), EN('priority', '订单优先级', PRIO, list=False),
        R('progress', '跟踪单', 'os_progress', list=False), R('order', '委外订单', 'outsource_order'), S('so_ref', '影响销售订单', list=False), S('supplier', '供应商', search=True),
        R('material', '物料', 'material'), S('current_op', '当前工序', list=False), N('qty', '委外数量', list=False), N('qty_back', '已回货', list=False), N('qty_left', '未交数量'),
        N('qty_wip', '在制数量', list=False), N('pct', '完工进度 %', list=False), EN('kit_status', '齐套状态', KIT, list=False), D('plan_finish', '计划完工'),
        D('est_finish', '预计完工', list=False), I('days_to_due', '距计划完工', list=False), I('late_days', '逾期 / 预计晚交天数'),
        EN('chase_status', '催货状态', {'none': '未催货', 'chasing': '已催货', 'replied': '已回复', 'escalated': '已升级', 'closed': '已关闭'}, default='none', ro=True),
        I('chase_count', '人工催货次数', ro=True, default=0), DT('last_chase', '最近催货', ro=True), D('promise_date', '承诺交期', ro=True), B('escalated', '已升级', ro=True, default=False)],
      children=[('os_chase_log', 'chase')], order='-id', actions={'chase': '催货', 'reply': '记录回复', 'escalate': '升级上报', 'close': '关闭'}),
    E('os_chase_log', '催货记录', M, [
        R('chase', '预警', 'os_chase', req=True), DT('time', '催货时间'), EN('method', '催货方式', {'msg': '站内消息', 'phone': '电话', 'email': '邮件', 'visit': '现场'}, default='msg'),
        S('by', '催货人'), T('content', '催货内容'), S('reply_by', '供应商回复人'), DT('reply_at', '回复时间'), T('reply', '供应商回复'), D('promise_date', '承诺交期'),
        EN('status', '记录状态', {'sent': '已催货', 'replied': '已回复'}, default='sent')], menu=False, order='-id'),

    # ───────── 齐套分析 ─────────
    E('os_kit', '齐套分析', M, [
        CODE('分析编号', auto='QT{d}{n:03}'), DT('run_at', '分析时间'), R('order', '委外订单', 'outsource_order'), EN('mode', '委外模式', MODE, list=False),
        EN('priority', '优先级', PRIO, list=False), S('supplier', '供应商', search=True), R('product', '涉及成品', 'material'), N('qty_total', '委外数量合计'),
        N('kit_sets', '可开工套数'), N('kit_rate', '齐套率 %'), EN('kit_status', '齐套状态', KIT), I('short_count', '缺料件数'), S('short_list', '缺料件清单', list=False),
        N('short_amount', '缺口金额'), N('need_total', '应备数量合计', list=False), N('own_total', '本方可用合计', list=False), N('sup_total', '供应商持有合计', list=False),
        N('transit_total', '在途合计', list=False), I('line_count', '子件行数', list=False), D('plan_start', '计划开工', list=False), D('plan_finish', '计划完工', list=False),
        D('earliest', '最早可开工日'), I('delay_vs_plan', '较计划开工延后', list=False), B('block', '拦截下达', default=False), T('suggestion', '建议动作'),
        D('base_date', '统计基准日', list=False)],
      internal=True, children=[('os_kit_line', 'kit')], order='-id', actions={'shortage': '生成缺料清单', 'release_kit': '按可开工量下达', 'notify_buyer': '通知采购催料'}),
    E('os_kit_line', '逐子件齐套明细', M, [
        R('kit', '齐套分析', 'os_kit', req=True), I('seq', '行号'), R('component', '组件', 'material'), S('unit', '单位', list=False), N('unit_qty', '单位用量'),
        N('loss_pct', '损耗率 %', list=False), N('per_set', '单套用量'), N('need', '应备数量'), N('own', '本方可用'), N('sup', '供应商持有'), N('transit', '在途'),
        N('avail', '可用合计'), N('short', '缺口数量'), N('cover_pct', '覆盖率 %'), N('sets', '可满足套数'), N('std_cost', '标准成本', list=False), N('short_amt', '缺口金额'),
        D('eta', '预计到货日'), EN('supply', '供应类型', SUPPLY, list=False), EN('judge', '齐套判定', KIT), S('note', '说明', list=False)], internal=True, menu=False, order='seq'),

    # ───────── 不良品处置 / 委外退货 / 返工委外 ─────────
    E('os_dispose', '委外不良品处置', M, [
        CODE('处置单号', auto='CZ{d}{n:03}'), D('dispose_date', '处置日期'), D('found_date', '发现日期'),
        EN('stage', '发现环节', {'receipt': '回货检验', 'line': '生产使用', 'customer': '客户端'}, default='receipt'),
        EN('severity', '缺陷严重度', {'minor': '轻微', 'major': '一般', 'critical': '严重'}, default='major'), R('defect', '不良类别', 'defect_code'),
        EN('priority', '优先级', PRIO, default='mid'), S('supplier', '供应商', ro=True), R('order', '委外订单', 'outsource_order'), R('receipt', '委外回货单', 'os_receipt'),
        R('insp_record', '回货检验单', 'insp_record', list=False), S('lot', '批次号'), R('material', '物料', 'material'), R('process', '委外工序', 'process', list=False),
        N('qty_batch', '本批回货量', list=False), N('qty_ng', '不合格数量', req=True), N('ng_rate', '不良率 %', ro=True), T('description', '不良描述'),
        N('qty_rework', '返工数量', ro=True, default=0), N('qty_return', '退回数量', ro=True, default=0), N('qty_concession', '让步数量', ro=True, default=0),
        N('qty_scrap', '报废数量', ro=True, default=0), N('unit_price', '原加工单价', list=False), N('comp_cost', '单位组件成本', list=False), N('loss_total', '损失金额合计', ro=True),
        N('claim', '向供应商索赔', ro=True), N('our_loss', '本方承担损失', ro=True), R('ncr', '不合格品单', 'ncr', ro=True, list=False), R('scar', 'SCAR', 'scar', ro=True, list=False),
        EN('status', '状态', {'draft': '草稿', 'done': '已处置', 'void': '已作废'}, default='draft', ro=True)],
      children=[('os_dispose_line', 'dispose')], actions={'execute': '审核并执行', 'open_scar': '开 SCAR', 'void': '作废'}),
    E('os_dispose_line', '处置分配明细', M, [
        R('dispose', '处置单', 'os_dispose', req=True), I('seq', '行号'),
        EN('method', '处置方式', {'rework': '返工委外', 'return': '退回供应商', 'concession': '让步接收', 'scrap': '报废', 'sort': '挑选'}, req=True), N('qty', '处置数量', req=True),
        N('price', '计价单价'), N('amount', '处置金额', ro=True), N('supplier_bear', '供应商承担'), N('our_bear', '本方承担'), EN('resp', '责任判定', RESP, default='supplier'),
        EN('bearer', '费用承担方', BEARER, default='supplier'), S('pushed', '下推单据', ro=True), S('dest', '库存去向', ro=True, list=False),
        EN('progress', '处置进度', {'wait': '待执行', 'done': '已执行'}, default='wait', ro=True), D('done_date', '处置完成日', ro=True, list=False), S('remark', '说明', list=False)],
      menu=False, order='seq'),
    E('os_return', '委外退货', M, [
        CODE('退货单号', auto='WT{d}{n:03}'), D('return_date', '退货日期'),
        EN('method', '处置方式', {'rework_back': '返工后返回', 'exchange': '换货', 'refund': '退货不返回', 'scrap_claim': '报废索赔'}, default='rework_back'),
        R('defect', '不良类别', 'defect_code'), EN('resp', '责任判定', RESP, default='supplier'), S('supplier', '供应商', ro=True), I('supplier_id', '供应商 ID', ro=True, list=False),
        R('order', '委外订单', 'outsource_order'), R('receipt', '回货单号', 'os_receipt'), R('insp_record', '检验单号', 'insp_record', list=False), R('dispose', '处置单', 'os_dispose', list=False),
        R('material', '物料', 'material'), N('qty_ng', '不良数量', ro=True, default=0), N('qty_return', '退回数量', ro=True, default=0), N('qty_back', '已返回数量', ro=True, default=0),
        N('qty_open', '未返回数量', ro=True, default=0), N('fee_cut', '冲减加工费', ro=True, default=0), N('claim_total', '索赔合计', ro=True, default=0),
        D('promise_date', '约定返回日'), D('actual_date', '实际返回日', ro=True), B('settle_deduct', '扣款结算', ro=True, default=False),
        EN('status', '状态', {'draft': '草稿', 'approved': '已审核', 'shipped': '已退出', 'closed': '已关闭', 'void': '已作废'}, default='draft', ro=True), T('remark', '备注')],
      children=[('os_return_line', 'ret')], actions={'approve': '审核', 'ship': '退货出库', 'claim': '索赔登记', 'close': '关闭', 'void': '作废'}),
    E('os_return_line', '退货明细', M, [
        R('ret', '退货单', 'os_return', req=True), I('seq', '行号'), R('material', '物料', 'material', req=True), N('qty_ng', '不良数量', req=True), N('qty_return', '退回数量'),
        N('qty_back', '已返回数量', ro=True, default=0), R('defect', '不良类别', 'defect_code'), S('description', '不良描述', list=False), N('price', '加工单价'),
        N('fee_cut', '冲减加工费', ro=True), N('deduct', '扣款金额', default=0), S('remark', '备注', list=False)], menu=False, order='seq'),
    E('os_rework', '返工委外', M, [
        CODE('返工单号', auto='FG{d}{n:03}'), D('open_date', '开单日期'), EN('mode', '委外模式', MODE, ro=True, list=False), EN('biz_status', '业务状态', BIZ, default='plan', ro=True),
        EN('back_status', '回货状态', {'none': '未回货', 'partial': '部分回货', 'full': '已回齐', 'over': '超交'}, default='none', ro=True), EN('priority', '优先级', PRIO, default='mid'),
        S('supplier', '供应商', req=True, search=True), I('supplier_id', '供应商 ID', list=False), R('order', '委外订单', 'outsource_order'), R('dispose', '不良品处置单', 'os_dispose'),
        R('receipt', '原委外回货单', 'os_receipt', list=False), S('lot', '原批次号', list=False), S('orig_supplier', '原供应商', ro=True, list=False), B('reassigned', '是否改派', ro=True, default=False),
        S('reassign_reason', '改派原因', list=False), R('material', '物料', 'material', req=True), R('process', '返工工序', 'process'), N('qty', '返工数量', req=True),
        N('qty_back', '返工已回货', ro=True, default=0), N('qty_ok', '返工合格', ro=True, default=0), N('qty_ng2', '二次不良', ro=True, default=0), N('qty_open', '未回货', ro=True, default=0),
        N('ok_rate', '返工合格率 %', ro=True), EN('insp_status', '返工后检验', INSP, default='pending', ro=True), R('insp_record', '返工检验单', 'insp_record', ro=True, list=False),
        R('warehouse', '入库仓库', 'warehouse'), D('plan_start', '计划返工开工'), D('plan_finish', '计划返工完工'), D('act_finish', '实际返工完工', ro=True), I('delay_days', '延误天数', ro=True, default=0),
        B('repeat_issue', '重复发料', default=False, list=False), B('repeat_cost', '重复计组件成本', default=False, list=False), N('orig_price', '原加工单价', list=False),
        N('coef', '返工单价系数', default=1), N('rework_price', '返工单价', ro=True), N('rework_fee', '返工工费', ro=True), N('tax_rate', '税率 %', default=13, list=False),
        EN('resp', '责任判定', RESP, default='supplier'), EN('bearer', '费用承担方', BEARER, default='supplier'), N('our_ratio', '本方承担比例 %', default=0, list=False),
        N('our_payable', '本方应付', ro=True), S('free_basis', '免费返工依据', list=False), B('claim', '向原供应商索赔', default=False, list=False), S('claim_note', '索赔说明', list=False),
        EN('status', '状态', {'draft': '草稿', 'released': '已下达', 'closed': '已关闭', 'void': '已作废'}, default='draft', ro=True)],
      actions={'release': '下达', 'reassign': '改派供应商', 'receive': '返工回货', 'close': '关闭', 'void': '作废'}),

    # ───────── 委外订单变更 ─────────
    E('os_change', '委外订单变更', M, [
        CODE('变更单号', auto='BG{d}{n:03}'), R('order', '委外订单', 'outsource_order', req=True), D('apply_date', '申请日期'), S('applicant', '申请人', ro=True),
        N('old_qty', '原数量', ro=True), N('new_qty', '新数量'), DT('old_due', '原交期', ro=True, list=False), D('new_due', '新交期'), N('old_price', '原单价', ro=True, list=False),
        N('new_price', '新单价'), S('old_supplier', '原供应商', ro=True, list=False), S('new_supplier', '新供应商'), T('reason', '变更原因'), T('impact', '影响分析'),
        EN('status', '状态', {'draft': '草稿', 'submitted': '审批中', 'approved': '已批准', 'rejected': '已驳回', 'applied': '已生效'}, default='draft', ro=True),
        DT('applied_at', '生效时间', ro=True, list=False)],
      actions={'analyze': '影响分析', 'submit': '提交', 'approve': '批准', 'reject': '驳回', 'apply': '生效'}),
]

# 通用页按状态显示动作（/api/meta 的 lifecycle）
LIFECYCLE = {
    'os_bom': ('status', {'copy_std': ['draft'], 'recalc': ['draft', 'approved'], 'approve': ['draft'], 'void': ['draft', 'approved']}),
    'os_issue': ('status', {'from_bom': ['draft'], 'from_over': ['draft'], 'approve': ['draft'], 'post': ['approved'], 'void': ['draft', 'approved']}),
    'os_receipt': ('status', {'inspect': ['draft'], 'judge': ['inspecting'], 'post': ['draft', 'inspecting'], 'void': ['draft', 'inspecting']}),
    'os_deduct': ('progress', {'first_ok': ['first'], 'approve': ['review'], 'partial': ['review'], 'reject': ['first', 'review']}),
    'os_price': ('status', {'activate': ['draft'], 'adjust': ['active'], 'check': ['active', 'expired'], 'expire': ['active']}),
    'os_qualify': ('status', {'review': ['draft', 'expired'], 'approve': ['reviewing'], 'renew': ['approved', 'expired'], 'revoke': ['approved', 'reviewing']}),
    'os_settle': ('status', {'collect': ['draft'], 'send': ['draft'], 'supplier_reply': ['draft'], 'add_deduct': ['draft'], 'confirm': ['draft'],
                             'to_invoice': ['confirmed'], 'void': ['draft']}),
    'os_progress': ('biz_status', {'report': ['plan', 'confirmed', 'released'], 'chase': ['confirmed', 'released'], 'close': ['done', 'released']}),
    'os_chase': ('chase_status', {'chase': ['none', 'chasing', 'replied', 'escalated'], 'reply': ['chasing', 'escalated'], 'escalate': ['chasing', 'replied'],
                                  'close': ['none', 'chasing', 'replied', 'escalated']}),
    'os_dispose': ('status', {'execute': ['draft'], 'open_scar': ['draft', 'done'], 'void': ['draft']}),
    'os_return': ('status', {'approve': ['draft'], 'ship': ['approved'], 'claim': ['approved', 'shipped'], 'close': ['shipped'], 'void': ['draft', 'approved']}),
    'os_rework': ('status', {'release': ['draft'], 'reassign': ['draft', 'released'], 'receive': ['released'], 'close': ['released'], 'void': ['draft']}),
    'os_change': ('status', {'analyze': ['draft'], 'submit': ['draft'], 'approve': ['submitted'], 'reject': ['submitted'], 'apply': ['approved']}),
    'os_stock': ('recon_status', {'recon_start': ['pending', 'confirmed', 'archived', 'disputed'], 'recon_confirm': ['sent', 'disputed'], 'recon_archive': ['confirmed']}),
}


# 有“AI 分析”动作的实体（smartmom/out/ai_out.py）
AI_ENTS = ('os_receipt', 'os_stock', 'os_loss', 'os_deduct', 'os_rework', 'os_chase', 'os_settle', 'os_kit', 'os_progress', 'os_qualify', 'os_price', 'os_dispose',
           'os_return', 'os_change')


def _f(name, label, t='str', **k):
    return {'name': name, 'label': label, 't': t, **k}


# 动作参数表单（/api/meta 的 action_forms；标签在 out/__init__ 里按请求语言翻译）
ACTION_FORMS = {
    'os_receipt.judge': [_f('result', '检验结论', 'enum', enum={'ok': '合格', 'concession': '让步接收', 'ng': '不合格'}, default='ok'),
                         _f('qty_ng', '不合格数量', 'num'), _f('remark', '说明')],
    'os_deduct.first_ok': [_f('note', '初审意见')],
    'os_deduct.approve': [_f('note', '复核意见')],
    'os_deduct.partial': [_f('amount', '核准扣款金额', 'num'), _f('reason', '核减理由')],
    'os_deduct.reject': [_f('note', '驳回理由')],
    'os_price.adjust': [_f('new_price', '新基准单价', 'num'), _f('reason', '调价原因'), _f('eff_from', '生效日期', hint='YYYY-MM-DD')],
    'os_qualify.renew': [_f('months', '续期月数', 'num', default='12')],
    'os_settle.supplier_reply': [_f('result', '对方意见', 'enum', enum={'confirmed': '确认无误', 'disputed': '存在争议'}, default='confirmed'), _f('note', '说明')],
    'os_settle.add_deduct': [_f('amount', '扣款金额', 'num'), _f('reason', '扣款原因')],
    'os_settle.to_invoice': [_f('invoice_no', '发票号码'), _f('invoice_date', '开票日期', hint='YYYY-MM-DD')],
    'os_progress.report': [_f('seq', '工序号', 'num'), _f('qty_in', '本次投入', 'num'), _f('qty_out', '本次产出', 'num'), _f('qty_ng', '本次不良', 'num')],
    'os_chase.chase': [_f('method', '催货方式', 'enum', enum={'msg': '站内消息', 'phone': '电话', 'email': '邮件', 'visit': '现场'}, default='msg'), _f('content', '催货内容', 'text')],
    'os_chase.reply': [_f('reply_by', '供应商回复人'), _f('reply', '供应商回复', 'text'), _f('promise_date', '承诺交期', hint='YYYY-MM-DD')],
    'os_stock.recon_confirm': [_f('qty', '对方确认数', 'num'), _f('note', '说明')],
    'os_return.claim': [_f('amount', '索赔金额', 'num'), _f('reason', '索赔原因')],
    'os_rework.reassign': [_f('supplier', '新供应商'), _f('reason', '改派原因')],
    'os_rework.receive': [_f('qty_ok', '返工合格', 'num'), _f('qty_ng', '二次不良', 'num')],
    'os_loss.deduct': [_f('resp', '责任判定', 'enum', enum=RESP, default='supplier')],
}


def extend(entities: list):
    """把本模块的实体加进 ENTITIES，并给已有的委外单补字段 / 动作（只追加，不改原定义的含义）。"""
    by = {e.name: e for e in entities}
    entities.extend(ENTITIES_OUT)
    for e in ENTITIES_OUT:
        if e.name in AI_ENTS:
            e.actions.setdefault('ai', 'AI 分析')

    def add(ent, *fields):
        have = {f.name for f in by[ent].fields}
        by[ent].fields.extend(f for f in fields if f.name not in have)
    add('outsource_order', EN('mode', _tr('委外模式'), MODE, default='oper'), EN('priority', _tr('优先级'), PRIO, default='mid', list=False),
        D('plan_start', _tr('计划开工'), list=False), EN('kit_status', _tr('齐套状态'), KIT, ro=True), N('kit_sets', _tr('可开工套数'), ro=True, list=False),
        EN('bf_status', _tr('倒冲状态'), BF, ro=True, list=False), EN('loss_judge', _tr('损耗判定'), LOSS, ro=True), EN('settle_status', _tr('结算状态'), SETTLE, default='none', ro=True),
        N('qty_settled', _tr('已结算数量'), ro=True, default=0, list=False), N('pct', _tr('完工进度 %'), ro=True, list=False), D('est_finish', _tr('预计完工'), ro=True, list=False),
        N('tax_rate', _tr('税率 %'), default=13, list=False), R('demand', _tr('来源计划订单'), 'mrp_suggestion', ro=True, list=False))
    by['outsource_order'].actions.update({'make_bom': _tr('生成用料清单'), 'kit': _tr('齐套分析'), 'track': _tr('生成进度单')})
    # 采购发票明细：可以对应委外结算单
    add('ap_invoice_line', R('os_settle', _tr('委外结算单'), 'os_settle'))
