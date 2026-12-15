"""客户与销售（sd）的实体：客户经营档案（生命周期 / 分级 / 区域 / 渠道 / 业务员）、收货地址、伙伴功能（收货 / 开票 / 付款方）、客户资质证照、黑名单；
信用额度、信用检查规则、信用政策（按等级）；销售组织 / 区域 / 渠道 / 团队 / 业务员；订单类型、物料销售信息、交货方式、加工费率、价格策略；
客户询价、价格 BOM、模拟报价；销售合同与回款计划；订单变更 / 取消申请、库存预留、签收回单、补发订单；投诉策略、对账收款策略与催收记录。
并给已有的销售订单 / 订单行 / 报价单 / 报价明细 / 客户投诉 / 包装规则补字段。
schema.py 在建表之前调用 extend(ENTITIES)。代码在 smartmom/sd，说明见 docs/dev/sd.md；迁移 migrations/v0780_sd.py。
"""
from .i18n import _tr  # noqa: F401
from .schema import B, CODE, D, DT, E, EN, I, J, N, NAME, R, S, T  # noqa: F401

M = '销售管理'          # 权限键 sales（内置 ERP 已登记）
MODULES: dict = {}
ROLE_GRANTS = {'sales': ['sales.*'], 'manager': ['sales.*'], 'finance': ['sales.sd_credit.*', 'sales.sd_dunning_rule.*', 'sales.sd_dunning_log.*', 'sales.sd_pay_plan.*',
                                                                          'sales.sd_contract.read', 'sales.sd_blacklist.read'],
               'qc': ['sales.sd_complaint_policy.read', 'sales.sd_pod.read'], 'warehouse': ['sales.sd_reserve.*', 'sales.sd_pod.*', 'sales.sd_reissue.read']}

ST = {'active': '启用', 'disabled': '停用'}
STAGE = {'prospect': '潜在', 'trial': '试单', 'active': '正式', 'key': '重点', 'dormant': '休眠', 'lost': '流失', 'disabled': '停用'}
GRADE = {'A': 'A', 'B': 'B', 'C': 'C', 'D': 'D'}
INCOTERM = {'EXW': 'EXW 工厂交货', 'FCA': 'FCA 货交承运人', 'FOB': 'FOB 船上交货', 'CIF': 'CIF 成本保险加运费', 'DAP': 'DAP 目的地交货', 'DDP': 'DDP 完税后交货'}
FLOW = {'draft': '草稿', 'submitted': '审批中', 'approved': '已批准', 'rejected': '已驳回', 'applied': '已生效'}

ENTITIES_SD = [
    # ───────── 客户（经营侧；客户主档字段归主数据） ─────────
    E('sd_cust_profile', '客户经营档案', M, [
        R('customer', '客户', 'customer', req=True, unique=True), EN('stage', '生命周期', STAGE, default='prospect'), EN('grade', '客户等级', GRADE),
        R('region', '销售区域', 'sd_region'), R('channel', '渠道', 'sd_channel'), R('org', '销售组织', 'sd_org', list=False), R('rep', '业务员', 'sd_rep'), R('team', '销售团队', 'sd_team', list=False),
        D('first_order', '首单日期', ro=True), D('last_order', '最近下单', ro=True), I('orders_12m', '近 12 月订单数', ro=True, default=0), N('revenue_12m', '近 12 月销售额', ro=True, default=0),
        N('overdue_amt', '逾期应收', ro=True, default=0), N('ontime_pct', '准时交付率 %', ro=True, list=False), N('score', '评级得分', ro=True), DT('calc_at', '评估时间', ro=True, list=False),
        S('disable_reason', '停用原因', list=False), T('remark', '备注')],
      order='-revenue_12m', actions={'evaluate': '评估分级与生命周期', 'disable': '停用', 'reactivate': '恢复'}),
    E('sd_address', '收货地址', M, [
        R('customer', '客户', 'customer', req=True), CODE('地址编码', auto='AD{d}{n:03}'), EN('kind', '用途', {'ship': '收货', 'bill': '开票', 'both': '收货 + 开票'}, default='ship'),
        S('name', '地址名称', req=True), S('contact', '联系人'), S('phone', '电话'), S('region', '省 / 市 / 区'), T('address', '详细地址'), S('postcode', '邮编', list=False),
        R('delivery_method', '默认交货方式', 'sd_delivery_method', list=False), I('lead_days', '在途天数', list=False), B('is_default', '默认', default=False),
        EN('status', '状态', ST, default='active')], order='customer'),
    E('sd_partner_fn', '伙伴功能', M, [
        R('customer', '售达方（客户）', 'customer', req=True), EN('func', '伙伴功能', {'ship_to': '收货方', 'bill_to': '开票方', 'payer': '付款方', 'notify': '通知方'}, req=True),
        R('partner', '伙伴（客户）', 'customer', req=True), R('address', '地址', 'sd_address', list=False), B('is_default', '默认', default=True), D('valid_from', '生效'), D('valid_to', '失效'),
        S('remark', '备注', list=False)], order='customer'),
    E('sd_cust_cert', '客户资质证照', M, [
        R('customer', '客户', 'customer', req=True),
        EN('ctype', '证照类型', {'license': '营业执照', 'tax': '税务登记', 'import': '进出口资质', 'quality': '质量体系认证', 'customs': '海关备案', 'other': '其他'}, default='license'),
        S('cert_no', '证照编号'), S('issuer', '发证机关', list=False), D('valid_from', '有效期起'), D('valid_to', '有效期止'), I('days_left', '剩余天数', ro=True),
        EN('status', '状态', {'valid': '有效', 'expiring': '即将到期', 'expired': '已过期'}, ro=True, default='valid'), B('block', '过期拦截下单', default=False),
        J('files', '附件'), S('remark', '备注', list=False)], order='valid_to'),
    E('sd_blacklist', '客户黑名单', M, [
        CODE('黑名单编号', auto='BL{d}{n:03}'), R('customer', '客户', 'customer'), S('name', '单位名称', search=True), S('tax_no', '税号 / 统一社会信用代码'),
        EN('level', '管控级别', {'block': '禁止交易', 'approval': '交易需审批', 'warn': '仅提醒'}, default='block'), T('reason', '列入原因'), T('evidence', '失信证据'),
        D('date_from', '生效日期'), D('date_to', '解除日期'), EN('status', '状态', {'active': '生效', 'lifted': '已解除'}, default='active', ro=True), S('lifted_by', '解除人', ro=True, list=False)],
      actions={'lift': '解除'}),

    # ───────── 信用 ─────────
    E('sd_credit', '信用额度', M, [
        R('customer', '客户（付款方）', 'customer', req=True, unique=True), N('limit_amt', '信用额度', req=True), N('temp_amt', '临时额度', default=0), D('temp_until', '临时额度到期'),
        S('currency', '币别', default='CNY', list=False), N('occupied', '已占用', ro=True), N('available', '可用额度', ro=True), N('overdue_amt', '逾期金额', ro=True),
        I('overdue_days', '最长逾期天数', ro=True), EN('status', '信用状态', {'normal': '正常', 'warn': '预警', 'frozen': '冻结'}, default='normal', ro=True), J('breakdown', '占用构成', ro=True),
        DT('eval_at', '评估时间', ro=True, list=False), S('frozen_reason', '冻结原因', list=False)],
      order='customer', actions={'recalc': '重算占用', 'freeze': '冻结', 'unfreeze': '解冻', 'temp': '临时额度'}),
    E('sd_credit_rule', '信用检查规则', M, [
        CODE('规则编码'), NAME('规则名称'), EN('point', '检查点', {'order': '订单确认', 'delivery': '发货过账', 'quote': '报价'}, default='order'),
        EN('cond', '条件', {'over_limit': '超信用额度', 'overdue_days': '逾期超过天数', 'overdue_amt': '逾期金额超过', 'frozen': '信用冻结', 'no_credit': '没有信用档案'}, default='over_limit'),
        N('threshold', '阈值', hint='逾期天数 / 金额；超额度的容差 %'), EN('grade', '适用等级', GRADE, hint='空 = 所有客户'),
        EN('act', '处理', {'warn': '提醒', 'hold': '信用待批（需特批）', 'block': '禁止'}, default='hold'), I('priority', '优先级', default=10), EN('status', '状态', ST, default='active')],
      order='priority'),
    E('sd_credit_policy', '信用政策', M, [
        EN('grade', '客户等级', GRADE, req=True, unique=True), N('default_limit', '默认额度'), N('temp_pct', '临时额度上限 %', default=30), I('terms_days', '默认账期 天', default=30),
        I('grace_days', '逾期宽限 天', default=5), EN('level', '管控强度', {'loose': '宽松（只提醒）', 'normal': '正常（超额待批）', 'strict': '严格（超额禁止）'}, default='normal'),
        S('remark', '说明', list=False)], order='grade'),

    # ───────── 组织 / 区域 / 渠道 / 团队 / 业务员 ─────────
    E('sd_org', '销售组织', M, [CODE('组织编码'), NAME('组织名称'), R('plant', '工厂', 'plant'), S('currency', '币别', default='CNY'), S('manager', '负责人'),
                              EN('status', '状态', ST, default='active')], order='code'),
    E('sd_region', '销售区域', M, [CODE('区域编码'), NAME('区域名称'), R('parent', '上级区域', 'sd_region'), S('countries', '包含国家 / 省份', list=False), S('manager', '区域经理'),
                                 N('target', '年度目标', list=False), EN('status', '状态', ST, default='active')], order='code'),
    E('sd_channel', '渠道', M, [CODE('渠道编码'), NAME('渠道名称'), EN('ctype', '类型', {'direct': '直销', 'oem': '主机厂配套', 'aftermarket': '售后市场', 'dealer': '经销商', 'export': '出口',
                                                                                     'online': '线上'}, default='direct'), EN('status', '状态', ST, default='active')], order='code'),
    E('sd_team', '销售团队', M, [CODE('团队编码'), NAME('团队名称'), R('org', '销售组织', 'sd_org'), R('region', '负责区域', 'sd_region'), S('leader', '负责人'),
                               N('target', '年度目标'), N('achieved', '已完成', ro=True), N('rate', '达成率 %', ro=True), EN('status', '状态', ST, default='active')], order='code'),
    E('sd_rep', '销售员', M, [CODE('工号'), NAME('姓名'), R('employee', '员工', 'employee', list=False), R('team', '团队', 'sd_team'), R('region', '负责区域', 'sd_region'),
                            S('username', '登录账号', list=False, hint='数据范围：业务员只看自己的客户'), N('quota', '年度指标'), N('commission_pct', '提成 %', list=False),
                            N('achieved', '本年销售额', ro=True), N('rate', '完成率 %', ro=True), EN('status', '状态', ST, default='active')], order='code'),

    # ───────── 基础数据 ─────────
    E('sd_order_type', '订单类型', M, [
        CODE('类型编码'), NAME('类型名称'), EN('kind', '业务类型', {'standard': '标准订单', 'sample': '样品订单', 'reissue': '补发订单', 'consign': '寄售', 'project': '项目订单'}, default='standard'),
        B('credit_check', '信用检查', default=True), B('free', '免费（不计收入）', default=False), B('reserve', '确认后自动预留库存', default=False), B('need_approval', '确认需审批', default=False),
        B('mto', '按单生产', default=False), S('prefix', '单号前缀', list=False), EN('status', '状态', ST, default='active')], order='code'),
    E('sd_mat_sales', '物料销售信息', M, [
        R('material', '物料', 'material', req=True, unique=True), S('sales_unit', '销售单位'), N('moq', '最小订货量', default=0), N('multiple', '订货倍数', default=0),
        I('lead_days', '标准交期 天'), EN('sstatus', '销售状态', {'active': '正常销售', 'new': '新品', 'phase_out': '逐步停产', 'stopped': '停止销售'}, default='active'),
        S('product_line', '产品线'), N('tax_rate', '税率 %', list=False), I('warranty_months', '质保月数', list=False), N('list_price', '目录价', ro=True), S('remark', '备注', list=False)],
      order='material'),
    E('sd_delivery_method', '交货方式', M, [
        CODE('编码'), NAME('名称'), EN('incoterm', '贸易术语', INCOTERM, default='EXW'), S('carrier', '默认承运商'), I('lead_days', '运输天数', default=1),
        EN('charge', '运费承担', {'seller': '卖方', 'buyer': '买方', 'split': '分摊'}, default='seller'), EN('status', '状态', ST, default='active')], order='code'),
    E('sd_rate', '加工费率', M, [
        CODE('费率编码'), NAME('名称'), EN('kind', '类别', {'equipment': '设备加工', 'post': '后加工', 'labor': '人工', 'overhead': '制造费用'}, default='equipment'),
        S('group', '工位组 / 设备组', hint='设备加工按工艺路线的工位组匹配'), R('process', '工序', 'process', list=False),
        EN('unit', '计价单位', {'hour': '工时', 'piece': '件', 'kg': '千克', 'm2': '平方米'}, default='hour'), N('rate', '费率', req=True), D('valid_from', '生效', list=False),
        EN('status', '状态', ST, default='active')], order='code'),
    E('sd_price_rule', '价格策略', M, [
        CODE('策略编码'), NAME('策略名称'), EN('kind', '类型', {'discount': '折扣 %', 'markup': '加价 %', 'fixed': '固定价', 'min_price': '最低限价'}, default='discount'),
        R('customer', '客户', 'customer'), EN('grade', '客户等级', GRADE), R('channel', '渠道', 'sd_channel'), R('region', '区域', 'sd_region', list=False), R('material', '物料', 'material'),
        N('qty_from', '起订数量', default=0), N('value', '比例 % / 价格', req=True), D('valid_from', '生效'), D('valid_to', '失效'), I('priority', '优先级', default=10),
        B('stack', '可叠加', default=False), EN('status', '状态', ST, default='active')], order='priority'),

    # ───────── 询价 / 价格 BOM / 模拟报价 ─────────
    E('sd_inquiry', '客户询价', M, [
        CODE('询价单号', auto='XJ{d}{n:03}'), R('customer', '客户', 'customer', req=True), S('contact', '联系人'), D('inquiry_date', '询价日期'), D('reply_by', '要求回复日'),
        R('material', '物料', 'material'), S('item_desc', '新品描述'), S('drawing', '图号 / 版本', list=False), S('qty_tiers', '数量档', hint='逗号分隔，如 100,500,1000'),
        N('target_price', '目标价'), S('currency', '币别', default='CNY', list=False), R('rep', '业务员', 'sd_rep'),
        EN('status', '状态', {'new': '新询价', 'quoting': '报价中', 'quoted': '已报价', 'won': '已成交', 'lost': '未成交'}, default='new', ro=True),
        R('quotation', '报价单', 'quotation', ro=True), T('remark', '备注')],
      actions={'to_quote': '生成报价', 'lose': '未成交'}),
    E('sd_price_bom', '价格 BOM', M, [
        CODE('价格 BOM 编号', auto='PB{d}{n:03}'), R('material', '产品', 'material', req=True), S('version', '版本', default='V1'), N('qty_basis', '计价批量', default=1),
        N('mat_cost', '材料成本', ro=True), N('proc_cost', '加工成本', ro=True), N('post_cost', '后加工', ro=True), N('other_cost', '其它', ro=True), N('scrap_pct', '损耗 %', default=2),
        N('overhead_pct', '管理费用 %', default=8), N('unit_cost', '单件成本', ro=True), N('margin_pct', '目标毛利 %', default=15), N('price', '建议报价', ro=True),
        S('currency', '币别', default='CNY', list=False), EN('status', '状态', {'draft': '草稿', 'approved': '已审核', 'void': '作废'}, default='draft', ro=True), T('remark', '备注')],
      children=[('sd_price_bom_line', 'pbom')], actions={'from_bom': '按 BOM 和工艺带出', 'calc': '测算', 'approve': '审核'}),
    E('sd_price_bom_line', '价格 BOM 明细', M, [
        R('pbom', '价格 BOM', 'sd_price_bom', req=True), I('seq', '行号'), EN('kind', '类别', {'material': '材料', 'process': '加工', 'post': '后加工', 'other': '其它'}, default='material'),
        R('material', '材料', 'material'), S('item', '项目'), N('qty', '用量 / 工时', default=1), R('rate', '费率', 'sd_rate'), N('unit_cost', '单价 / 费率'), N('amount', '金额', ro=True),
        S('remark', '备注', list=False)], menu=False, order='seq'),
    E('sd_quote_sim', '模拟报价', M, [
        CODE('模拟编号', auto='MN{d}{n:03}'), R('pbom', '价格 BOM', 'sd_price_bom', req=True), S('qty_list', '数量档', default='100,500,1000,5000'), N('mat_chg_pct', '材料价变动 %', default=0),
        N('rate_chg_pct', '费率变动 %', default=0), N('margin_pct', '目标毛利 %'), N('setup_cost', '一次性费用（模具 / 调机）', default=0), J('result', '结果', ro=True),
        DT('run_at', '模拟时间', ro=True, list=False), T('summary', '结论', ro=True)],
      children=[('sd_quote_sim_line', 'sim')], actions={'run': '运行模拟'}),
    E('sd_quote_sim_line', '模拟报价明细', M, [
        R('sim', '模拟', 'sd_quote_sim', req=True), I('seq', '序号'), N('qty', '数量'), N('unit_cost', '单件成本'), N('setup_share', '分摊一次性费用'), N('price', '报价'),
        N('margin_pct', '毛利 %'), N('amount', '总金额')], internal=True, menu=False, order='seq'),

    # ───────── 合同 / 回款计划 ─────────
    E('sd_contract', '销售合同', M, [
        CODE('合同编号', auto='HT{d}{n:03}'), R('customer', '客户', 'customer', req=True), EN('ctype', '合同类型', {'framework': '框架协议', 'order': '订货合同', 'project': '项目合同'}, default='order'),
        D('sign_date', '签订日期'), D('start', '开始日期'), D('end', '结束日期'), S('currency', '币别', default='CNY', list=False), N('amount', '合同金额', ro=True),
        N('ordered', '已下单金额', ro=True, default=0), N('received', '已回款', ro=True, default=0), N('exec_pct', '执行率 %', ro=True), S('pay_term', '付款条件'),
        R('delivery_method', '交货方式', 'sd_delivery_method', list=False), R('rep', '业务员', 'sd_rep', list=False), T('terms', '主要条款'),
        EN('status', '状态', {'draft': '草稿', 'active': '执行中', 'done': '已完成', 'expired': '已到期', 'terminated': '已终止'}, default='draft', ro=True)],
      children=[('sd_contract_line', 'contract'), ('sd_pay_plan', 'contract')], actions={'activate': '生效', 'to_order': '按合同下单', 'terminate': '终止', 'refresh': '刷新执行'}),
    E('sd_contract_line', '合同明细', M, [
        R('contract', '合同', 'sd_contract', req=True), I('seq', '行号'), R('material', '物料', 'material', req=True), N('qty', '数量', req=True), N('price', '单价'), N('tax_rate', '税率 %', default=13),
        N('amount', '金额', ro=True), N('qty_ordered', '已下单数量', ro=True, default=0), S('remark', '备注', list=False)], menu=False, order='seq'),
    E('sd_pay_plan', '回款计划', M, [
        R('contract', '合同', 'sd_contract', req=True), I('seq', '期次'), S('stage', '回款节点', hint='如 预付款 / 发货后 / 验收后'), D('due', '计划日期'), N('ratio', '比例 %'),
        N('amount', '计划金额'), N('received', '已回款', ro=True, default=0), EN('status', '状态', {'pending': '未到期', 'partial': '部分回款', 'received': '已回款', 'overdue': '已逾期'},
                                                                         default='pending', ro=True)], order='due'),

    # ───────── 订单执行 ─────────
    E('sd_order_change', '订单变更', M, [
        CODE('变更单号', auto='BG{d}{n:03}'), R('sales_order', '销售订单', 'sales_order', req=True), EN('kind', '类型', {'change': '变更', 'cancel': '取消'}, default='change'),
        R('so_line', '订单行', 'so_line', hint='空 = 整单（取消时取消全部未发数量）'), N('new_qty', '新数量'), D('new_due', '新交期'), N('new_price', '新单价'), T('reason', '原因', req=True),
        T('impact', '影响分析'), S('applicant', '申请人', ro=True), EN('status', '状态', FLOW, default='draft', ro=True), DT('applied_at', '生效时间', ro=True, list=False)],
      actions={'analyze': '影响分析', 'submit': '提交', 'approve': '批准', 'reject': '驳回', 'apply': '生效'}),
    E('sd_reserve', '库存预留', M, [
        CODE('预留单号', auto='YL{d}{n:04}'), R('sales_order', '销售订单', 'sales_order'), R('so_line', '订单行', 'so_line'), R('material', '物料', 'material', req=True),
        R('warehouse', '仓库', 'warehouse'), S('lot', '批次', list=False), N('qty', '预留数量', req=True), N('qty_used', '已发货', ro=True, default=0), D('expires', '预留到期'),
        EN('status', '状态', {'active': '预留中', 'consumed': '已发完', 'released': '已释放', 'expired': '已过期'}, default='active', ro=True), S('by', '预留人', ro=True, list=False)],
      order='-id', actions={'release': '释放'}),
    E('sd_pod', '签收回单', M, [
        CODE('回单号', auto='QS{d}{n:03}'), R('delivery_order', '发货单', 'delivery_order', req=True), R('customer', '客户', 'customer', ro=True), D('ship_date', '发货日期', ro=True),
        D('sign_date', '签收日期'), S('signer', '签收人'), N('qty_shipped', '发货数量', ro=True), N('qty_signed', '签收数量'), N('qty_diff', '差异', ro=True),
        EN('diff_reason', '差异原因', {'short': '少发', 'damage': '破损', 'wrong': '错发', 'reject': '拒收', 'other': '其它'}), J('photos', '回单照片'),
        EN('status', '状态', {'pending': '待签收', 'signed': '已签收', 'disputed': '有差异'}, default='pending', ro=True), T('remark', '备注')],
      order='-id', actions={'sign': '登记签收'}),
    E('sd_reissue', '补发订单', M, [
        CODE('补发单号', auto='BF{d}{n:03}'), R('customer', '客户', 'customer', req=True), EN('source', '来源', {'pod': '签收差异', 'return': '退货', 'complaint': '客诉', 'other': '其它'}, default='pod'),
        R('sales_order', '原销售订单', 'sales_order'), R('delivery_order', '原发货单', 'delivery_order', list=False), R('pod', '签收回单', 'sd_pod', list=False), S('complaint', '客诉编号', list=False),
        B('free', '免费补发', default=True), T('reason', '原因'), R('warehouse', '发货仓库', 'warehouse'), R('new_delivery', '补发发货单', 'delivery_order', ro=True),
        EN('status', '状态', {'draft': '草稿', 'approved': '已审核', 'shipped': '已生成发货', 'void': '作废'}, default='draft', ro=True)],
      children=[('sd_reissue_line', 'reissue')], actions={'approve': '审核', 'ship': '生成发货单', 'void': '作废'}),
    E('sd_reissue_line', '补发明细', M, [
        R('reissue', '补发单', 'sd_reissue', req=True), I('seq', '行号'), R('material', '物料', 'material', req=True), N('qty', '数量', req=True), N('price', '单价', default=0),
        S('remark', '备注', list=False)], menu=False, order='seq'),

    # ───────── 服务 / 收款 ─────────
    E('sd_complaint_policy', '投诉策略', M, [
        EN('severity', '严重度', {'critical': '致命', 'major': '严重', 'minor': '轻微'}, req=True, unique=True), I('response_h', '响应时限 h', default=24), I('close_days', '关闭时限 天', default=15),
        B('auto_8d', '自动发起 8D', default=False), B('auto_contain', '自动冻结在库', default=False), S('notify_role', '通知角色', default='qc'), S('escalate_role', '超时升级角色', default='manager'),
        B('enabled', '启用', default=True)], order='severity'),
    E('sd_dunning_rule', '对账收款策略', M, [
        CODE('策略编码'), NAME('策略名称'), EN('kind', '类型', {'remind': '逾期催收', 'statement': '对账周期'}, default='remind'), I('day_from', '逾期天数从', default=1),
        I('day_to', '逾期天数到', hint='空 = 不封顶'), EN('act', '动作', {'notify_rep': '提醒业务员', 'notify_finance': '通知财务', 'letter': '起草催款函', 'freeze': '冻结信用', 'escalate': '升级经理'},
                                                       default='notify_rep'), I('statement_day', '对账日（每月几号）', list=False), EN('status', '状态', ST, default='active')], order='day_from'),
    E('sd_dunning_log', '催收记录', M, [
        DT('time', '时间'), R('customer', '客户', 'customer'), R('invoice', '发票', 'ar_invoice'), I('days', '逾期天数'), N('amount', '逾期金额'), R('rule', '策略', 'sd_dunning_rule'),
        S('act', '动作'), T('letter', '催款函'), EN('status', '状态', {'open': '待跟进', 'promised': '客户承诺付款', 'paid': '已回款', 'closed': '已关闭'}, default='open'),
        D('promise_date', '承诺付款日'), S('note', '跟进记录', list=False)], order='-id', actions={'promise': '记录承诺', 'close': '关闭'}),
]

LIFECYCLE = {
    'sd_blacklist': ('status', {'lift': ['active']}),
    'sd_inquiry': ('status', {'to_quote': ['new', 'quoting'], 'lose': ['new', 'quoting', 'quoted']}),
    'sd_price_bom': ('status', {'from_bom': ['draft'], 'calc': ['draft', 'approved'], 'approve': ['draft']}),
    'sd_contract': ('status', {'activate': ['draft'], 'to_order': ['active'], 'terminate': ['active', 'draft'], 'refresh': ['active', 'done', 'expired']}),
    'sd_order_change': ('status', {'analyze': ['draft'], 'submit': ['draft'], 'approve': ['submitted'], 'reject': ['submitted'], 'apply': ['approved']}),
    'sd_reserve': ('status', {'release': ['active']}),
    'sd_pod': ('status', {'sign': ['pending', 'disputed']}),
    'sd_reissue': ('status', {'approve': ['draft'], 'ship': ['approved'], 'void': ['draft', 'approved']}),
    'sd_dunning_log': ('status', {'promise': ['open'], 'close': ['open', 'promised']}),
    'sd_credit': ('status', {'freeze': ['normal', 'warn'], 'unfreeze': ['frozen']}),
    'sd_cust_profile': ('stage', {'disable': ['prospect', 'trial', 'active', 'key', 'dormant', 'lost'], 'reactivate': ['disabled', 'lost', 'dormant']}),
}
AI_ENTS = ('sd_cust_profile', 'sd_credit', 'sd_blacklist', 'sd_inquiry', 'sd_price_bom', 'sd_quote_sim', 'sd_contract', 'sd_order_change', 'sd_pod', 'sd_dunning_log',
           'sd_cust_cert')


def _f(name, label, t='str', **k):
    return {'name': name, 'label': label, 't': t, **k}


ACTION_FORMS = {
    'sd_cust_profile.disable': [_f('reason', '停用原因', 'text')],
    'sd_credit.freeze': [_f('reason', '冻结原因')],
    'sd_credit.temp': [_f('amount', '临时额度', 'num'), _f('until', '到期日', hint='YYYY-MM-DD')],
    'sd_pod.sign': [_f('qty', '签收数量', 'num'), _f('signer', '签收人'), _f('sign_date', '签收日期', hint='YYYY-MM-DD'),
                    _f('diff_reason', '差异原因', 'enum', enum={'short': '少发', 'damage': '破损', 'wrong': '错发', 'reject': '拒收', 'other': '其它'})],
    'sd_dunning_log.promise': [_f('promise_date', '承诺付款日', hint='YYYY-MM-DD'), _f('note', '跟进记录', 'text')],
    'sd_blacklist.lift': [_f('reason', '解除原因')],
    'sd_inquiry.lose': [_f('reason', '未成交原因')],
    'sd_contract.terminate': [_f('reason', '终止原因')],
    'sd_order_change.reject': [_f('reason', '驳回原因')],
    'sales_order.cust_confirm': [_f('result', '结果', 'enum', enum={'confirmed': '客户已确认', 'disputed': '客户有异议'}), _f('note', '客户意见', 'text')],
    'sales_order.reserve': [_f('days', '预留天数', 'num', hint='空 = 参数里的默认天数')],
}


def extend(entities: list):
    by = {e.name: e for e in entities}
    entities.extend(ENTITIES_SD)
    for e in entities:
        if e.name in AI_ENTS:
            e.actions.setdefault('ai', 'AI 分析')

    def add(ent, *fields):
        have = {f.name for f in by[ent].fields}
        by[ent].fields.extend(f for f in fields if f.name not in have)
    add('sales_order', R('order_type', _tr('订单类型'), 'sd_order_type', list=False), R('channel', _tr('渠道'), 'sd_channel', list=False), R('region', _tr('销售区域'), 'sd_region', list=False),
        R('rep', _tr('业务员（档案）'), 'sd_rep', list=False), R('contract', _tr('销售合同'), 'sd_contract', list=False), R('ship_addr', _tr('收货地址（档案）'), 'sd_address', list=False),
        R('bill_to', _tr('开票方'), 'customer', list=False), R('payer', _tr('付款方'), 'customer', list=False), R('delivery_method', _tr('交货方式'), 'sd_delivery_method', list=False),
        EN('cust_confirm', _tr('客户确认'), {'none': '未发确认', 'sent': '已发确认', 'confirmed': '客户已确认', 'disputed': '客户有异议'}, default='none', ro=True),
        DT('cust_confirm_at', _tr('客户确认时间'), ro=True, list=False), S('cust_confirm_note', _tr('客户意见'), list=False), B('free', _tr('免费（样品 / 补发）'), default=False, list=False))
    by['sales_order'].actions.update({'send_confirm': _tr('发客户确认'), 'cust_confirm': _tr('登记客户确认'), 'reserve': _tr('预留库存'), 'atp': _tr('可承诺量试算')})
    add('so_line', N('qty_reserved', _tr('已预留'), ro=True, default=0, list=False), N('min_price', _tr('最低限价'), ro=True, list=False))
    add('quotation', R('inquiry', _tr('询价单'), 'sd_inquiry', list=False), I('qversion', _tr('报价版本'), default=1, ro=True), R('prev', _tr('上一版本'), 'quotation', ro=True, list=False),
        B('latest', _tr('最新版本'), default=True, ro=True, list=False), N('cost', _tr('成本合计'), ro=True, list=False), N('margin_pct', _tr('毛利 %'), ro=True))
    for f in by['quotation'].fields:
        if f.name == 'status' and f.enum is not None:
            f.enum.setdefault('superseded', '已被新版本取代')
    by['quotation'].actions.update({'new_version': _tr('新建版本'), 'cost_check': _tr('成本测算')})
    add('quotation_line', N('unit_cost', _tr('单件成本'), ro=True, list=False), N('margin_pct', _tr('毛利 %'), ro=True, list=False), S('cost_src', _tr('成本来源'), ro=True, list=False))
    add('complaint', EN('category', _tr('投诉类别'), {'quality': '质量', 'delivery': '交付', 'service': '服务', 'price': '价格', 'other': '其它'}, default='quality'),
        EN('channel', _tr('来源渠道'), {'phone': '电话', 'email': '邮件', 'visit': '拜访', 'portal': '客户系统', 'other': '其它'}, default='email', list=False),
        DT('response_due', _tr('响应时限'), ro=True, list=False), DT('close_due', _tr('关闭时限'), ro=True), B('overdue', _tr('已超时'), ro=True, default=False),
        DT('responded_at', _tr('首次响应'), ro=True, list=False), N('compensation', _tr('赔偿金额'), list=False),
        EN('satisfaction', _tr('客户满意度'), {'5': '非常满意', '4': '满意', '3': '一般', '2': '不满意', '1': '非常不满意'}, list=False), R('sales_order', _tr('销售订单'), 'sales_order', list=False))
    by['complaint'].actions.update({'respond': _tr('登记响应')})
    add('pack_rule', S('carton_dims', _tr('箱规（长×宽×高 mm）'), list=False), N('carton_weight', _tr('整箱毛重 kg'), list=False), S('pack_material', _tr('包材'), list=False),
        S('pallet_type', _tr('托盘规格'), list=False))
