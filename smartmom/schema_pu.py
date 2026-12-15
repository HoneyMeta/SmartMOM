"""采购与供应商（pu）的实体：供应商地点与地址、联系人、银行账户核验、准入申请、资质证照与证照类型、供货品类认可、采购员与职责、单据类型、
询价 / 报价 / 询比价、采购价目表、采购合同、变更管理、到货通知、容差策略、付款申请、评估模板 / 评估记录、绩效指标、特殊运费、分级与调级、
冻结与解冻、黑名单、催货记录、报表订阅；并给已有的供应商、供货清单、客商分类、组织、银行账户、审核计划 / 不符合项、供应商绩效、
采购订单 / 明细、请购单、收货单、退供单、采购发票 / 明细补字段和动作。
schema.py 在建表之前调用 extend(ENTITIES)。代码在 smartmom/pu，说明见 docs/dev/pu.md；迁移 migrations/v0800_pu.py。
"""
from .i18n import _tr  # noqa: F401
from .schema import B, CODE, D, DT, E, EN, I, J, N, NAME, R, S, T  # noqa: F401  （schema 正在初始化：这里只取它已定义的辅助函数）

M = '采购管理'          # 权限键 purchase（内置 ERP 已登记）：采购员已有 purchase.*
MODULES: dict = {}
ROLE_GRANTS = {
    'buyer': ['purchase.*', 'refdata.bank_account.*', 'qms.qms_audit.read', 'qms.supplier_perf.*', 'mdm.org_unit.pu_recount', 'mdm.partner_category.*'],
    'manager': ['purchase.*', 'qms.supplier_perf.*'],
    'qc': ['purchase.pu_cert.*', 'purchase.pu_cert_type.read', 'purchase.pu_onboard.read', 'purchase.pu_onboard_item.*', 'purchase.pu_eval.*', 'purchase.pu_eval_line.*',
           'purchase.pu_freight.read', 'purchase.pu_freeze.read', 'purchase.pu_cat_supply.*', 'qms.qms_audit.pu_score', 'qms.qms_audit.pu_report', 'qms.supplier_perf.*'],
    'finance': ['purchase.pu_pay_req.*', 'purchase.pu_pay_req_line.*', 'purchase.pu_freeze.read', 'purchase.pu_contract.read', 'refdata.bank_account.*'],
    'warehouse': ['purchase.pu_asn.*', 'purchase.pu_asn_line.*'],
}

ST = {'active': '启用', 'disabled': '停用'}
PRIO = {'low': '低', 'mid': '中', 'high': '高', 'urgent': '紧急'}
RISK = {'low': '低风险', 'mid': '中风险', 'high': '高风险', 'extreme': '极高风险'}
GRADE = {'strategic': '战略', 'preferred': '优选', 'approved': '合格', 'watch': '观察', 'phase_out': '淘汰中'}
LEVEL = {'A': 'A 优秀', 'B': 'B 良好', 'C': 'C 合格', 'D': 'D 不合格'}
CONCL = {'pass': '通过', 'conditional': '有条件通过', 'fail': '不通过', 'recheck': '待复评', 'veto': '否决项触发'}
LIFE = {'draft': '草稿', 'review': '审核中', 'potential': '潜在', 'qualified': '合格', 'strategic': '战略', 'disabled': '已停用', 'black': '黑名单'}
FREEZE = {'none': '未冻结', 'order': '禁止下单', 'delivery': '交货冻结', 'invoice': '开票冻结', 'payment': '付款冻结', 'posting': '记账冻结', 'all': '全面冻结'}
STEPS = {'order': '下单', 'delivery': '收货', 'invoice': '开票', 'payment': '付款', 'posting': '记账'}
SPECIAL = {'none': '—', 'watch': '观察期', 'cs1': '受控出货 1 级', 'cs2': '受控出货 2 级', 'nbh': '新业务暂停'}
SYNC = {'done': '已同步', 'pending': '待下发', 'fail': '下发失败'}
INCOTERM = {'EXW': 'EXW 工厂交货', 'FCA': 'FCA 货交承运人', 'FOB': 'FOB 船上交货', 'CFR': 'CFR 成本加运费', 'CIF': 'CIF 成本保险加运费', 'DAP': 'DAP 目的地交货',
            'DDP': 'DDP 完税后交货'}
TAX_MODE = {'excl': '应税外加', 'incl': '应税内含', 'zero': '零税率', 'exempt': '免税'}
CUSTOMS = {'general': '一般贸易', 'bonded': '保税', 'none': '不涉及通关'}
SHIP_MODE = {'road': '公路', 'rail': '铁路', 'sea': '海运', 'air': '空运', 'express': '快递'}
PAY_METHOD = {'bank': '银行转账', 'acceptance': '承兑汇票', 'cash': '现金', 'other': '其他'}
VERIFY = {'pending': '待核验', 'ok': '已核验', 'fail': '核验不通过'}
BASIS = {'incl': '含税', 'excl': '未税'}
DIM = {'quality': '质量', 'delivery': '交付', 'cost': '成本', 'service': '服务', 'tech': '技术', 'compliance': '合规与可持续'}
ETYPE = {'onboard': '准入评估', 'annual': '年度评估', 'quarter': '季度评估', 'project': '专项评估', 'flight': '飞行评估'}
PERIOD_T = {'month': '月度', 'quarter': '季度', 'half': '半年', 'year': '年度'}
KPI_CAT = {'conform': '交付的产品符合性', 'disrupt': '顾客干扰', 'delivery': '交付进度表现', 'freight': '特殊运费', 'special': '特殊状态通知', 'field': '现场表现'}
REPORTS = {'compliance': '资质合规看板', 'spend': '采购支出分析', 'variance': '采购价差分析', 'delivery': '交付绩效', 'trend': '采购价格趋势', 'tracking': '订单跟踪',
           'recon': '对账开票状态'}


ORG_LABELS = ('法人公司', '采购组织', '归口部门', '责任人')
AI_LABEL = 'AI 分析'


def _org():
    """组织与责任：法人公司、采购组织、归口部门、责任人。"""
    a, b, d, o = ORG_LABELS
    return [R('legal', a, 'org_unit', list=False), R('pur_org', b, 'org_unit', list=False), R('dept', d, 'org_unit', list=False), R('owner', o, 'employee', list=False)]


def _md():
    from .schema_mdm import md_fields
    return md_fields(_tr('记录状态'))


ENTITIES_PU = [
    # ───────── 供应商库 ─────────
    E('pu_site', '供应商地点', M, [
        CODE('地点编码', auto='DD{d}{n:03}'), R('supplier', '供应商', 'supplier', req=True), S('name', '地点名称', req=True, search=True),
        EN('purpose', '地点用途', {'ship': '发货地', 'bill': '收票地', 'return': '退货地', 'register': '注册地', 'backup': '备选地点'}, req=True, default='ship'),
        B('is_default', '默认地点', default=False), B('active', '启用', default=True), R('country', '国家 / 地区', 'country', list=False), R('region', '省份 / 城市', 'admin_region'),
        S('city', '城市'), S('address', '详细地址', req=True), S('address2', '详细地址行 2', list=False), S('zip', '邮政编码', list=False), S('dock', '收 / 发货口'),
        N('distance_km', '运距 km'), S('contact', '联系人'), S('post', '职务', list=False), S('phone', '电话'), S('mobile', '手机', list=False), S('email', '电子邮箱', list=False),
        S('tax_no', '地点税号', list=False), R('use_org', '适用采购组织', 'org_unit', list=False), EN('ship_mode', '默认运输方式', SHIP_MODE, list=False),
        I('lead_adj', '提前期调整 天', default=0, list=False), I('work_days', '每周作业天数', default=5, list=False), I('trucks_week', '每周可发车次', list=False),
        S('handling', '装卸方式', list=False), N('truck_limit_t', '单车限重 t', list=False), B('need_booking', '需预约', default=False, list=False),
        I('booking_days', '需预约天数', list=False), I('booking_hours', '提货预约提前量 h', list=False), I('trips_12m', '12月发货车次', ro=True, default=0, list=False),
        D('valid_from', '生效日期', list=False), D('valid_to', '失效日期', list=False)] + _org() + [T('remark', '备注')] + _md(),
      children=[('pu_site_day', 'site')], order='supplier', actions={'set_default': '设为默认', 'assign_org': '分配采购组织', 'disable': '停用', 'enable': '启用'}),
    E('pu_site_day', '逐日作业时间窗', M, [
        R('site', '地点', 'pu_site', req=True), I('seq', '行号'), EN('weekday', '星期', {'1': '周一', '2': '周二', '3': '周三', '4': '周四', '5': '周五', '6': '周六', '7': '周日'}, req=True),
        B('working', '当日作业', default=True), S('am', '上午时间窗', hint='如 08:00-12:00'), S('pm', '下午时间窗', hint='如 13:30-17:30'), S('dock', '月台 / 装货口'),
        S('handling', '装卸方式'), I('max_trips', '当日车次上限'), N('truck_limit_t', '单车限重 t'), B('booking', '需预约', default=False), S('note', '当日约束')],
      menu=False, order='seq'),
    E('pu_contact', '供应商联系人', M, [
        CODE('联系人编号', auto='LX{d}{n:03}'), R('supplier', '供应商', 'supplier', req=True), NAME('联系人姓名'),
        EN('role', '联系人角色', {'biz': '商务对接', 'tech': '技术对接', 'quality': '质量对接', 'finance': '财务对接', 'logistics': '物流对接', 'exec': '高层'}, req=True, default='biz'),
        B('is_primary', '主联系人', default=False), B('bill_contact', '收票联系人', default=False, list=False), S('post', '职务'), S('dept_name', '所属部门'), S('tel', '座机'),
        S('mobile', '手机'), S('email', '电子邮箱'), S('address', '联系地址', list=False), S('im', '即时通讯', list=False), S('lang', '沟通语言', list=False),
        S('hours', '可联系时段', list=False), S('scope', '负责范围'), S('categories', '可对接品类', list=False), R('backup', '备用联系人', 'pu_contact'),
        S('notify_types', '接收通知类型', list=False, hint='po 订单、asn 到货、rfq 询价、scar、statement 对账、pay 付款、perf 绩效，逗号分隔；空 = 全部'),
        D('valid_from', '生效日期', list=False), D('valid_to', '失效日期', list=False), B('active', '启用', default=True)] + _org() + [T('remark', '备注')] + _md(),
      order='supplier', actions={'set_primary': '设为主联系人', 'disable': '停用', 'enable': '启用'}),
    E('pu_bank_check', '账户要素核验', M, [
        R('account', '银行账户', 'bank_account', req=True), I('seq', '行号'), S('element', '要素', req=True), S('value', '要素值'), S('source', '取值来源'),
        B('match', '与主档一致', default=False), B('doubt', '待核验或存疑', default=True), EN('method', '核验方式', {'callback': '回拨核验', 'penny': '小额打款', 'doc': '资料核对',
                                                                                                       'bank_api': '银企直连'}),
        S('checker', '核验人'), D('check_date', '核验日期'), EN('result', '核验结论', VERIFY, default='pending'), S('note', '说明')], menu=False, order='seq'),

    # ───────── 准入管理 ─────────
    E('pu_onboard', '准入申请', M, [
        CODE('申请编号', auto='ZR{d}{n:03}'), S('target_name', '申请对象', req=True, search=True), R('supplier', '供应商', 'supplier'), S('credit_code', '统一社会信用代码', list=False),
        EN('otype', '申请类型', {'new': '新供应商准入', 'category': '品类扩充', 'requal': '资格复审', 'resume': '恢复合作'}, req=True, default='new'),
        R('category', '申请品类', 'material_category', req=True), EN('source', '申请来源', {'buyer': '采购寻源', 'rd': '研发推荐', 'customer': '客户指定', 'self': '供应商自荐',
                                                                                       'other': '其他'}, default='buyer'),
        D('apply_date', '申请日期', req=True), D('expect_date', '期望完成日'), EN('priority', '优先级', PRIO, default='mid'), R('doc_type', '单据类型', 'pu_doc_type', list=False),
        EN('stage', '准入阶段', {'register': '注册中', 'doc': '资料审核', 'audit': '现场稽核', 'sample': '样品认可', 'sign': '会签中', 'done': '已准入', 'rejected': '已驳回'},
           default='register', ro=True),
        N('doc_pct', '资料完整度 %', ro=True), B('need_audit', '需现场稽核', default=True), D('audit_date', '稽核安排日', ro=True), R('audit', '现场稽核单', 'qms_audit', ro=True, list=False),
        EN('audit_result', '稽核结论', CONCL, ro=True), B('need_sample', '需样品认可', default=False, list=False),
        EN('sample_result', '样品结论', {'pass': '认可通过', 'conditional': '有条件认可', 'fail': '不通过', 'na': '免样'}, list=False),
        R('eval_tpl', '评估模板', 'pu_eval_tpl', list=False), N('init_score', '初评得分', list=False),
        I('n_items', '检查项数', ro=True, default=0), I('n_received', '已收资料项', ro=True, default=0, list=False), I('n_must', '必检项数', ro=True, default=0, list=False),
        I('n_must_ok', '必检已通过', ro=True, default=0, list=False), N('must_pct', '必检完成率 %', ro=True), I('n_fail', '不通过项', ro=True, default=0, list=False),
        I('n_block', '阻断项', ro=True, default=0), B('can_conclude', '可出准入结论', ro=True, default=False), S('basis_text', '推进判据', ro=True, list=False),
        S('sign_depts', '会签部门', default='采购,质量,研发,财务', list=False), EN('sign_result', '会签结论', {'agree': '同意', 'conditional': '有条件同意', 'disagree': '不同意'}, ro=True),
        EN('grade', '建议分级', GRADE, default='approved'), D('done_date', '完成日期', ro=True, list=False), I('cycle_days', '准入周期 天', ro=True, list=False),
        T('reject_reason', '驳回原因'),
        EN('status', '单据状态', {'draft': '草稿', 'submitted': '进行中', 'signing': '会签中', 'approved': '已准入', 'rejected': '已驳回', 'void': '已作废'}, default='draft', ro=True)]
      + _org() + [T('remark', '备注')],
      children=[('pu_onboard_item', 'onboard')],
      actions={'gen_items': '带出检查项', 'submit': '提交', 'arrange_audit': '安排现场稽核', 'countersign': '提交会签', 'approve': '通过准入', 'reject': '驳回', 'void': '作废'}),
    E('pu_onboard_item', '准入检查项', M, [
        R('onboard', '准入申请', 'pu_onboard', req=True), I('seq', '行号'), S('item_no', '项号'), S('item', '检查项', req=True),
        EN('cat', '归类', {'biz': '商务', 'quality': '质量', 'tech': '技术', 'finance': '财务', 'env': '环境与安全'}, default='biz'), B('must', '必检', default=True),
        S('doc_req', '要求资料'), S('dept_name', '归口部门'), R('cert_type', '证照类型', 'pu_cert_type', list=False), B('received', '资料已收', default=False),
        EN('result', '核验结论', {'pending': '待核验', 'ok': '通过', 'fail': '不通过', 'na': '不适用'}, default='pending'), S('checker', '核验人'), D('check_date', '核验日期'),
        B('blocker', '不通过即阻断', default=False), S('note', '说明')], menu=False, order='seq'),
    E('pu_cert_type', '证照类型', M, [
        CODE('证照类型编码'), NAME('证照名称'), EN('big', '证照大类', {'biz': '商务文件', 'system': '体系认证', 'product': '产品符合性', 'license': '资质许可'}, req=True, default='biz'),
        S('issuer_type', '发证机构类型'), S('cat_note', '适用品类说明', list=False), B('required', '是否必需', default=False), I('n_cat', '适用分类数', ro=True, default=0),
        B('treat_filed', '视同已归档', default=False, list=False), B('block_order', '缺失时阻断下单', default=False), B('need_original', '需上传原件', default=False, list=False),
        B('need_callback', '需回访核验', default=False, list=False), I('valid_months', '有效期月数', default=36), I('warn_days', '到期预警天数', default=30),
        I('renew_days', '换证提前天数', default=60, list=False),
        I('n_total', '在册件数', ro=True, default=0), I('n_valid', '有效件数', ro=True, default=0, list=False), I('n_warn', '到期预警件数', ro=True, default=0),
        I('n_expired', '已过期件数', ro=True, default=0), I('n_pending', '待核验件数', ro=True, default=0, list=False), I('n_app', '适用供应商数', ro=True, default=0, list=False),
        I('n_filed', '已归档供应商数', ro=True, default=0, list=False), I('n_missing', '缺失供应商数', ro=True, default=0), N('coverage', '覆盖率 %', ro=True),
        D('eff_date', '生效日期', list=False), EN('pub', '下发平台主数据', SYNC, default='pending', ro=True, list=False), DT('pub_at', '最近下发时间', ro=True, list=False),
        EN('status', '状态', ST, default='active')] + _org() + [T('remark', '备注')],
      children=[('pu_cert_type_cat', 'ctype')], order='code', actions={'recount': '重算台账', 'publish': '下发主数据'}),
    E('pu_cert_type_cat', '证照适用分类', M, [
        R('ctype', '证照类型', 'pu_cert_type', req=True), I('seq', '行号'), R('category', '供应商分类', 'partner_category', req=True), B('required', '是否必需', default=True),
        I('n_app', '适用家数', ro=True, default=0), I('n_filed', '已归档家数', ro=True, default=0), I('n_missing', '缺失家数', ro=True, default=0), N('coverage', '覆盖率 %', ro=True),
        B('block_order', '缺失阻断下单', default=False), S('note', '说明')], menu=False, order='seq'),
    E('pu_cert', '资质证照', M, [
        CODE('证照记录号', auto='ZZ{d}{n:03}'), R('supplier', '供应商', 'supplier', req=True), R('ctype', '证照类型', 'pu_cert_type', req=True), S('cert_no', '证照编号', req=True, search=True),
        S('issuer', '发证机构'), S('scope', '认证范围', list=False), S('categories', '适用品类', list=False), B('mandatory', '强制项', ro=True, default=False),
        D('valid_from', '生效日期', req=True), D('valid_to', '失效日期', req=True), I('warn_days', '预警提前天数'), I('days_left', '剩余天数', ro=True),
        EN('warn', '预警状态', {'valid': '有效', 'expiring': '即将到期', 'expired': '已过期', 'pending': '待验证', 'invalid': '已失效'}, default='pending', ro=True),
        R('renew_owner', '换证责任人', 'employee', list=False), B('reminded', '已发换证提醒', ro=True, default=False), DT('reminded_at', '提醒时间', ro=True, list=False),
        S('impact', '失效影响', ro=True, list=False), EN('verify', '核验状态', VERIFY, default='pending', ro=True), S('verifier', '核验人', ro=True, list=False),
        D('verify_date', '核验日期', ro=True, list=False), J('files', '扫描件'), EN('status', '单据状态', {'active': '在册', 'void': '已作废'}, default='active', ro=True)]
      + _org() + [T('remark', '备注')],
      order='valid_to', actions={'verify': '核验', 'remind': '发送换证提醒', 'void': '作废'}),
    E('pu_cat_supply', '供货品类认可', M, [
        CODE('认可编号', auto='PL{d}{n:03}'), R('category', '供货品类', 'material_category', req=True), R('supplier', '供应商', 'supplier', req=True),
        R('use_org', '适用采购组织', 'org_unit', list=False), S('qual_no', '合格资格单号'), R('onboard', '认可依据（准入申请）', 'pu_onboard', list=False),
        EN('status', '认可状态', {'pending': '待生效', 'valid': '有效', 'expiring': '即将到期', 'expired': '已过期', 'suspended': '暂停供货', 'revoked': '已撤销'}, default='pending', ro=True),
        D('valid_from', '认可有效期起'), D('valid_to', '认可有效期止'), I('months', '有效月数', ro=True), I('days_left', '剩余天数', ro=True), D('review_date', '复审提醒日', ro=True, list=False),
        EN('fa_result', '首件结论', {'pass': '首件通过', 'conditional': '有条件通过', 'fail': '首件未通过', 'exempt': '免首件'}), S('fa_report', '首件报告号', list=False),
        S('spec_ver', '规格版本', list=False), B('need_ppap', '需 PPAP', default=False), B('exclusive', '是否独家', default=False), I('alt_n', '同品类替代货源', ro=True, default=0),
        I('n_items', '覆盖料号数', ro=True, default=0), N('share_cap', '份额上限 %'), N('spend_12m', '供应商采购额', ro=True),
        EN('pub', '下发平台主数据', SYNC, default='pending', ro=True, list=False), DT('pub_at', '最近下发时间', ro=True, list=False)] + _org() + [T('remark', '备注')],
      children=[('supplier_material', 'cat_supply')], order='category',
      actions={'activate': '生效', 'link_items': '关联合格资格', 'mark_exclusive': '标记独家', 'suspend': '暂停供货', 'revoke': '撤销', 'renew': '复审续期', 'publish': '下发主数据'}),
    E('pu_buyer', '采购员与职责', M, [
        CODE('分配编号', auto='CY{d}{n:03}'), R('employee', '采购员', 'employee', req=True), S('emp_no', '工号', ro=True), S('username', '登录账号', hint='审批时按账号匹配限额'),
        R('pur_org', '采购组织', 'org_unit'), R('pur_group', '采购组', 'org_unit', req=True), S('categories', '负责品类', req=True, hint='物料分类编码，逗号分隔；* = 全部'),
        B('primary', '是否主责', default=True), R('delegate', '代理人', 'employee', list=False), D('del_from', '代理生效日', list=False), D('del_to', '代理失效日', list=False),
        N('lim_req', '采购申请审批限额', req=True), N('lim_po', '订单审批限额', req=True), N('lim_contract', '采购合同审批限额', req=True),
        D('valid_from', '生效日期', req=True), D('valid_to', '失效日期', req=True), B('active', '是否有效', default=True), EN('sync', '平台同步状态', SYNC, default='pending', ro=True),
        DT('sync_at', '最近下发时间', ro=True, list=False), S('phone', '联系电话', list=False), S('email', '邮箱', list=False),
        I('n_po', '本期经手订单数', ro=True, default=0), N('po_amt', '本期经手金额', ro=True, default=0), I('n_sup', '涉及供应商家数', ro=True, default=0, list=False), T('remark', '备注')],
      order='employee', actions={'limit_adj': '登记限额调整', 'sync': '同步主数据', 'recalc': '重算统计'}),
    E('pu_doc_type', '单据类型', M, [
        CODE('类型编码'), NAME('类型名称'), S('grp', '分组编码', req=True, search=True), S('grp_name', '分组名称'), S('target', '适用单据', req=True, hint='实体名，如 purchase_order'),
        S('biz', '业务形态'), I('levels', '审批级数', default=1, hint='0 = 免审；审批流程在“实施 › 审批规则”里按单据动作绑定'), S('prefix', '编码前缀', list=False),
        B('is_default', '默认类型', default=False), EN('status', '状态', ST, default='active'), T('remark', '说明')], order='code'),

    # ───────── 寻源 ─────────
    E('pu_rfq', '询价单', M, [
        CODE('询价单号', auto='XJ{d}{n:03}'), S('title', '询价主题', req=True, search=True), D('rfq_date', '询价日期', req=True),
        EN('method', '询价方式', {'invite': '邀请询价', 'open': '公开询价', 'single': '单一来源'}, req=True, default='invite'),
        EN('rtype', '询价类型', {'material': '物料', 'mold': '模具', 'service': '服务', 'outsource': '委外加工'}, req=True, default='material'),
        R('req', '来源申请', 'purchase_req', ro=True), D('deadline', '报价截止日期', req=True), D('need_date', '需求到货日'), EN('basis', '报价口径', BASIS, default='incl'),
        I('valid_days', '报价有效期要求 天', default=30, list=False), T('requirement', '报价要求'),
        I('n_invited', '邀请供应商家数', ro=True, default=0), I('n_replied', '已回复家数', ro=True, default=0), N('reply_pct', '应答率 %', ro=True),
        R('winner', '中标供应商', 'supplier', ro=True), I('n_lines', '明细行数', ro=True, default=0, list=False), N('qty_total', '询价数量', ro=True, list=False),
        N('budget', '预算金额', ro=True), N('lowest_amt', '最低报价金额', ro=True), N('saving', '预计节约额', ro=True), S('currency', '币种', default='CNY', list=False),
        R('pur_group', '采购组', 'org_unit', list=False), S('phone', '询价联系电话', list=False), R('project', '项目 / 专案', 'project', list=False),
        EN('status', '询价状态', {'draft': '待发出', 'sent': '已发出', 'quoting': '报价中', 'closed': '已截止', 'awarded': '已定标', 'failed': '已流标'}, default='draft', ro=True)]
      + _org() + [T('remark', '备注')],
      children=[('pu_rfq_line', 'rfq'), ('pu_rfq_sup', 'rfq'), ('pu_quote', 'rfq')],
      actions={'send': '发送供应商', 'close': '截止报价', 'compare': '汇总比价', 'fail': '流标', 'reopen': '重新发出'}),
    E('pu_rfq_line', '询价明细', M, [
        R('rfq', '询价单', 'pu_rfq', req=True), I('seq', '行号'), R('material', '物料', 'material', req=True), N('qty', '数量', req=True), S('unit', '单位', ro=True),
        D('need_date', '需求到货日', req=True), N('budget_price', '预算单价'), N('budget_amt', '预算金额', ro=True), I('n_quoted', '已报价家数', ro=True, default=0),
        N('lowest', '最低报价', ro=True), R('lowest_sup', '最低价供应商', 'supplier', ro=True), S('tech', '技术要求', list=False), I('cavities', '穴数', list=False),
        S('mold_size', '模具尺寸', list=False), S('life_shots', '寿命保证', list=False), I('trials', '含试模次数', list=False), I('warranty_months', '保修期 月', list=False),
        R('req', '来源请购', 'purchase_req', ro=True, list=False), S('remark', '备注', list=False)], menu=False, order='seq'),
    E('pu_rfq_sup', '邀请供应商', M, [
        R('rfq', '询价单', 'pu_rfq', req=True), R('supplier', '供应商', 'supplier', req=True), R('contact', '联系人', 'pu_contact'), DT('sent_at', '发出时间', ro=True),
        B('replied', '已回复', ro=True, default=False), R('quote', '报价单', 'pu_quote', ro=True), S('note', '说明')], menu=False),
    E('pu_quote', '供应商报价', M, [
        CODE('报价单号', auto='BJ{d}{n:03}'), R('rfq', '询价单号', 'pu_rfq'), D('quote_date', '报价日期', req=True), D('valid_to', '报价有效期至', req=True),
        R('supplier', '供应商', 'supplier', req=True), EN('basis', '报价口径', BASIS, default='incl'), N('amount_net', '未税金额', ro=True), N('amount', '含税总额', ro=True),
        N('tax_rate', '税率 %', default=13), S('currency', '币种', default='CNY', list=False), N('fx', '汇率', default=1, list=False), N('amount_base', '本位币金额', ro=True, list=False),
        EN('tax_mode', '课税别', TAX_MODE, default='excl', list=False), EN('customs', '通关方式', CUSTOMS, default='none', list=False),
        I('rank', '报价排名', ro=True), N('vs_low_pct', '较最低价 %', ro=True), N('price_index', '价格指数', ro=True, list=False), N('moq', '最小起订量', ro=True, list=False),
        I('n_tiers', '阶梯价档数', ro=True, default=0, list=False), I('lead_days', '交期承诺 天', req=True), D('avail_date', '可交付日期', ro=True),
        I('sample_days', '打样周期 天', list=False), I('warranty_months', '质保期 月', list=False), R('pay_term', '付款条件', 'pay_term', list=False),
        EN('incoterm', '交货条件', INCOTERM, list=False), I('n_lines', '明细行数', ro=True, default=0, list=False), N('qty_total', '报价数量', ro=True, list=False),
        R('pur_group', '采购组', 'org_unit', list=False), R('project', '项目 / 专案', 'project', list=False),
        EN('result', '中标结果', {'pending': '待评标', 'shortlisted': '已入围', 'won': '已中标', 'lost': '未中标', 'withdrawn': '供应商撤回'}, default='pending', ro=True),
        EN('status', '单据状态', {'draft': '录入中', 'submitted': '已提交', 'void': '已作废'}, default='draft', ro=True)] + _org() + [T('remark', '备注')],
      children=[('pu_quote_line', 'quote')],
      actions={'submit': '提交报价', 'shortlist': '入围', 'award': '定标', 'withdraw': '供应商撤回', 'compare': '横向比价', 'to_po': '下推采购订单', 'void': '作废'}),
    E('pu_quote_line', '报价明细', M, [
        R('quote', '报价单', 'pu_quote', req=True), I('seq', '行号'), R('rfq_line', '询价行', 'pu_rfq_line', ro=True, list=False), R('material', '物料', 'material', req=True),
        N('qty', '数量', req=True), S('unit', '单位', ro=True), N('moq', '最小起订量', req=True, default=0), N('price_net', '未税单价', req=True), N('price', '含税单价', ro=True),
        N('tax_rate', '税率 %'), N('tier1_qty', '阶梯一起量', list=False), N('tier1_price', '阶梯一单价', list=False), N('tier2_qty', '阶梯二起量', list=False),
        N('tier2_price', '阶梯二单价', list=False), I('lead_days', '交期承诺 天', req=True), N('amount_net', '未税金额', ro=True), N('amount', '价税合计', ro=True),
        N('qty_ordered', '已下单数量', ro=True, default=0), N('qty_contract', '已转合同数量', ro=True, default=0, list=False), S('remark', '备注', list=False)],
      menu=False, order='seq'),
    E('pu_compare', '询比价', M, [
        CODE('比价单号', auto='BX{d}{n:03}'), S('title', '比价标题', search=True), D('cmp_date', '比价日期', req=True),
        EN('status', '定标状态', {'pending': '待定标', 'awarded': '已定标', 'rebid': '重新招标', 'abandoned': '已废标'}, default='pending', ro=True),
        R('rfq', '来源询价单', 'pu_rfq', req=True), R('req', '来源申请', 'purchase_req', ro=True, list=False), I('n_items', '物料项数', ro=True, default=0, list=False),
        N('qty_total', '询价数量', ro=True, list=False), I('n_invited', '邀请家数', ro=True, default=0), I('n_valid', '有效报价家数', ro=True, default=0),
        I('n_withdrawn', '撤回家数', ro=True, default=0, list=False), N('spread_pct', '最高较最低价差 %', ro=True),
        EN('method', '评标方式', {'lowest': '最低价法', 'weighted': '综合评分法'}, req=True, default='weighted'), N('w_price', '价格权重', default=60), N('w_delivery', '交期权重', default=20),
        N('w_quality', '质量权重', default=10), N('w_service', '服务权重', default=10), R('low_sup', '最低报价供应商', 'supplier', ro=True), N('low_amt', '最低报价', ro=True),
        R('rec_sup', '系统推荐供应商', 'supplier', ro=True), N('rec_score', '推荐得分', ro=True), R('win_sup', '中标供应商', 'supplier', ro=True), R('win_quote', '中标报价单', 'pu_quote', ro=True, list=False),
        N('win_amt', '中标金额', ro=True), N('win_score', '中标得分', ro=True, list=False), N('vs_low_amt', '较最低价差额', ro=True, list=False), N('vs_low_pct', '较最低价差 %', ro=True, list=False),
        D('award_date', '定标日期', ro=True), T('award_reason', '定标理由'), N('budget', '预算金额', ro=True, list=False), N('saving', '较预算节约', ro=True), N('saving_pct', '节约率 %', ro=True, list=False),
        S('buyer', '采购员', list=False), S('currency', '币种', default='CNY', list=False), R('contract', '采购合同', 'pu_contract', ro=True, list=False)]
      + _org() + [T('remark', '备注')],
      children=[('pu_compare_line', 'cmp')], actions={'score': '重新评分', 'award': '定标', 'to_contract': '转采购合同', 'rebid': '重新招标', 'abandon': '废标'}),
    E('pu_compare_line', '各家报价对比', M, [
        R('cmp', '询比价', 'pu_compare', req=True), I('seq', '名次'), R('supplier', '供应商', 'supplier', ro=True), R('quote', '报价单', 'pu_quote', ro=True),
        N('amount', '报价含税总额', ro=True), N('vs_low', '较最低价 %', ro=True), I('lead_days', '交期 天', ro=True), D('promise_date', '承诺交期', ro=True), N('moq', '最小起订量', ro=True),
        S('pay_text', '付款条件', ro=True), N('s_price', '价格分', ro=True), N('s_delivery', '交期分', ro=True), N('s_quality', '质量分', hint='空 = 取供应商质量绩效分'),
        N('s_service', '服务分', hint='空 = 取供应商绩效记分卡'), N('total', '加权总分', ro=True), I('rank', '排名', ro=True),
        EN('verdict', '评标结论', {'rec': '推荐', 'ok': '合格', 'reject': '不推荐'}, ro=True), B('won', '是否中标', ro=True, default=False), S('remark', '备注')],
      menu=False, order='seq'),
    E('pu_price_list', '采购价目表', M, [
        CODE('价目表编号', auto='JM{d}{n:03}'), S('name', '名称', search=True), EN('ptype', '类型', {'standard': '标准价目', 'annual': '年度协议价', 'temp': '临时价', 'tier': '阶梯价'}, default='standard'),
        R('supplier', '供应商', 'supplier', req=True), S('currency', '币种', default='CNY', list=False), N('fx', '折算汇率', default=1, list=False), D('valid_from', '生效日期', req=True),
        D('valid_to', '失效日期', req=True), S('version', '版本号', default='V1'), EN('price_src', '定价来源', {'quote': '询价定标', 'negotiate': '谈判', 'contract': '合同', 'market': '市场行情'},
                                                                                default='negotiate', list=False),
        S('src_doc', '来源单号', list=False), EN('basis', '报价基准', BASIS, default='incl', list=False), N('tax_rate', '主税率 %', default=13, list=False), B('has_tier', '含阶梯价', ro=True, default=False),
        T('rounding', '阶梯与取整规则'), I('priority', '取价优先级', default=10, hint='同一供应商多张有效价目表时数字小的优先'),
        I('n_lines', '价格行数', ro=True, default=0), N('min_price', '最低单价', ro=True, list=False), N('max_price', '最高单价', ro=True, list=False), N('avg_price', '平均单价', ro=True, list=False),
        I('n_adj', '调价行数', ro=True, default=0), N('avg_adj_pct', '平均调幅 %', ro=True), N('annual_amt', '年度预计采购额', ro=True, list=False), N('annual_impact', '调价年化影响', ro=True),
        I('days_left', '距失效天数', ro=True), I('notice_days', '调价通知 天', default=30, list=False), B('auto_renew', '到期自动续用', default=False, list=False),
        R('pay_term', '付款条件', 'pay_term', list=False), EN('incoterm', '交货条件', INCOTERM, list=False), R('pur_group', '采购组', 'org_unit', list=False),
        EN('status', '单据状态', {'draft': '草稿', 'submitted': '待审批', 'active': '生效中', 'expired': '已过期', 'void': '已作废'}, default='draft', ro=True)] + _org() + [T('remark', '备注')],
      children=[('pu_price_line', 'pl')],
      actions={'submit': '提交审批', 'activate': '审核生效', 'impact': '调价影响测算', 'adjust_req': '登记调价申请', 'expire': '失效', 'void': '作废', 'pu_change': '发起变更',
               'pu_changes': '变更记录'}),
    E('pu_price_line', '价格明细', M, [
        R('pl', '价目表', 'pu_price_list', req=True), I('seq', '行号'), R('material', '物料', 'material', req=True), S('unit', '单位', ro=True), N('price', '含税单价', req=True),
        N('prev_price', '上期单价', ro=True), N('tax_rate', '税率 %'), N('moq', '起订量', default=0), I('lead_days', '提前期 天'), N('adj_pct', '较上期调幅 %', ro=True),
        N('annual_qty', '年度预计用量'), N('annual_amt', '年度预计采购额', ro=True), N('impact', '调价年化影响', ro=True), B('preferred', '优选', default=False), S('remark', '备注', list=False)],
      menu=False, order='seq'),

    # ───────── 合同与变更 ─────────
    E('pu_contract', '采购合同', M, [
        CODE('合同编号', auto='CT{d}{n:03}'), S('name', '合同名称', req=True, search=True),
        EN('ctype', '合同类型', {'frame': '框架协议', 'order': '订货合同', 'annual': '年度合同', 'mold': '模具合同', 'service': '服务合同'}, req=True, default='order'),
        R('supplier', '供应商', 'supplier', req=True), D('sign_date', '签订日期', req=True), D('start', '生效日期', req=True), D('end', '到期日期', req=True), I('months', '执行期间 月', ro=True, list=False),
        N('amount_net', '未税金额', ro=True), N('amount', '合同金额', ro=True), S('currency', '币种', default='CNY', list=False), N('fx', '汇率', default=1, list=False),
        N('amount_base', '本位币金额', ro=True, list=False), EN('tax_mode', '课税别', TAX_MODE, default='excl', list=False), EN('customs', '通关方式', CUSTOMS, default='none', list=False),
        I('n_lines', '明细行数', ro=True, default=0, list=False), N('qty_total', '约定数量', ro=True, list=False),
        N('ordered', '已下单额', ro=True, default=0), N('received', '已收货额', ro=True, default=0, list=False), N('invoiced', '已开票额', ro=True, default=0, list=False),
        N('paid', '已付款额', ro=True, default=0, list=False), N('unordered', '未下单额', ro=True), N('exec_pct', '执行率 %', ro=True),
        R('pay_term', '付款条件', 'pay_term', req=True), N('prepay_pct', '预付比例 %', default=0, list=False), N('prepay_amt', '预付金额', ro=True, list=False),
        EN('incoterm', '交货条件', INCOTERM, default='DAP', list=False), N('warranty_pct', '质保金比例 %', default=0, list=False), N('warranty_amt', '质保金额', ro=True, list=False),
        I('warranty_months', '质保期 月', default=12, list=False), D('warranty_return', '质保金退还日', ro=True, list=False), B('warranty_back', '质保金已退', default=False, list=False),
        T('penalty', '违约条款'), R('rfq', '来源询价单', 'pu_rfq', ro=True, list=False), R('quote', '来源报价单', 'pu_quote', ro=True, list=False),
        R('pur_group', '采购组', 'org_unit', list=False), R('project', '项目 / 专案', 'project', list=False), R('prev', '续签自', 'pu_contract', ro=True, list=False),
        I('version', '版本', default=1, ro=True, list=False), T('terminate_reason', '终止原因'),
        EN('status', '合同状态', {'draft': '草稿', 'signed': '已签订未生效', 'active': '执行中', 'expiring': '即将到期', 'expired': '已到期', 'terminated': '已终止'}, default='draft', ro=True)]
      + _org() + [T('remark', '备注')],
      children=[('pu_contract_line', 'contract'), ('purchase_order', 'pu_contract')],
      actions={'activate': '审核', 'to_order': '生成订单', 'renew': '续签', 'terminate': '终止', 'refresh': '刷新履约', 'pu_change': '发起变更', 'pu_changes': '变更记录'}),
    E('pu_contract_line', '合同明细', M, [
        R('contract', '合同', 'pu_contract', req=True), I('seq', '行号'), R('material', '物料', 'material', req=True), S('spec', '规格型号', ro=True, list=False), N('qty', '数量', req=True),
        S('unit', '单位', ro=True), N('price', '合同含税单价', req=True), N('price_net', '未税单价', ro=True), N('tax_rate', '税率 %', default=13), N('tier_qty', '阶梯起量'),
        N('tier_price', '阶梯单价', hint='含税；本次下单数量达到起量时用'), N('qty_ordered', '已下单数量', ro=True, default=0), N('qty_left', '剩余可下单', ro=True),
        I('lead_days', '约定提前期 天'), N('amount_net', '未税金额', ro=True), N('amount', '价税合计', ro=True), S('remark', '备注', list=False)], menu=False, order='seq'),
    E('pu_change', '采购变更', M, [
        CODE('变更单号', auto='CG{d}{n:03}'), EN('doc_kind', '单据类型', {'purchase_order': '采购订单', 'pu_contract': '采购合同', 'pu_price_list': '采购价目表'}, req=True,
                                              default='purchase_order'),
        R('po', '采购订单', 'purchase_order'), R('contract', '采购合同', 'pu_contract'), R('price_list', '采购价目表', 'pu_price_list'), S('doc_code', '单据号', ro=True, search=True),
        R('supplier', '供应商', 'supplier', ro=True), S('item', '变更项', req=True, hint='如 数量、单价、交期、到期日'), S('before', '变更前', ro=True), S('after', '变更后', req=True),
        T('reason', '变更原因', req=True), N('amt_impact', '金额影响', ro=True), B('need_reapprove', '需重新审批', default=True), B('need_confirm', '需供应商确认', default=False),
        EN('status', '变更状态', {'draft': '草稿', 'approving': '审批中', 'confirming': '待供应商确认', 'effective': '已生效', 'rejected': '已驳回'}, default='draft', ro=True),
        EN('sup_confirm', '供应商确认', {'none': '无需确认', 'pending': '待确认', 'confirmed': '已确认', 'refused': '已拒绝'}, default='none', ro=True),
        DT('applied_at', '反写时间', ro=True), S('applicant', '申请人', ro=True), DT('apply_time', '申请时间', ro=True, list=False), I('n_lines', '变更行数', ro=True, default=0),
        S('buyer', '业务员', list=False)] + _org(),
      children=[('pu_change_line', 'chg')], actions={'fill': '带出变更前', 'submit': '提交', 'approve': '审批通过并反写', 'reject': '驳回', 'send_confirm': '发供应商确认',
                                                   'confirm': '登记供应商确认'}),
    E('pu_change_line', '变更明细', M, [
        R('chg', '变更单', 'pu_change', req=True), I('seq', '行号'), I('src_seq', '原单行号', hint='空 = 改表头'), I('src_line', '原单行 ID', ro=True, list=False),
        R('material', '物料', 'material', ro=True), S('unit', '单位', ro=True, list=False),
        EN('field', '变更字段', {'qty': '数量', 'price': '单价', 'due': '交期 / 到货日期', 'tax_rate': '税率', 'end': '到期日', 'valid_to': '失效日期', 'remark': '备注'}, req=True, default='qty'),
        S('before', '变更前', ro=True), S('after', '变更后', req=True), S('diff', '差异', ro=True), N('amt_impact', '金额影响', ro=True, list=False), S('note', '备注')],
      menu=False, order='seq'),

    # ───────── 收货与结算 ─────────
    E('pu_asn', '到货通知', M, [
        CODE('通知单号', auto='DH{d}{n:03}'), R('purchase_order', '采购订单', 'purchase_order', req=True), R('supplier', '供应商', 'supplier', ro=True), S('ship_no', '供应商送货单号', search=True),
        R('receipt', '生成收货单', 'purchase_receipt', ro=True), D('ship_date', '发运日期', req=True), D('eta', '预计到货', req=True),
        EN('transit', '在途状态', {'pending': '待发运', 'transit': '在途', 'arrived': '已抵达', 'cleared': '已清关'}, default='pending', ro=True), S('carrier', '承运商'), S('waybill', '运单号'),
        EN('ship_mode', '运输方式', SHIP_MODE, default='road', list=False), S('plate', '车牌号', list=False), S('driver_phone', '司机电话', list=False), S('container', '箱号', list=False),
        N('gross_kg', '毛重 kg', list=False), N('volume_m3', '体积 m³', list=False), DT('book_time', '预约到货时间', list=False), S('dock', '卸货月台', list=False),
        D('arrived_date', '实际到达日期', ro=True), B('need_iqc', '需 IQC 检验', default=True, list=False), R('site', '发货地点', 'pu_site', list=False), R('warehouse', '收货仓库', 'warehouse'),
        I('n_lines', '明细行数', ro=True, default=0, list=False), N('qty_total', '预告数量', ro=True), I('packages', '件数', default=0), N('qty_received', '已收数量', ro=True, default=0),
        N('qty_left', '未收数量', ro=True), N('qty_rejected', '拒收数量', ro=True, default=0), S('reject_reason', '拒收原因', ro=True, list=False), N('recv_pct', '收货完成率 %', ro=True),
        EN('incoterm', '交货条件', INCOTERM, list=False), R('pur_group', '采购组', 'org_unit', list=False), R('project', '项目 / 专案', 'project', list=False),
        EN('status', '单据状态', {'draft': '草稿', 'confirmed': '已审核', 'closed': '已完成', 'void': '已作废'}, default='draft', ro=True)] + _org() + [T('remark', '备注')],
      children=[('pu_asn_line', 'asn')],
      actions={'approve': '审核', 'ship': '确认发运', 'arrive': '确认到货', 'reject': '拒收', 'to_receipt': '下推采购入库', 'close': '关闭', 'void': '作废'}),
    E('pu_asn_line', '到货明细', M, [
        R('asn', '到货通知', 'pu_asn', req=True), I('seq', '行号'), R('po_line', '订单行', 'po_line', ro=True), R('material', '物料', 'material', req=True), N('qty', '预告数量', req=True),
        S('unit', '单位', ro=True), N('qty_open', '订单未交量', ro=True), N('qty_received', '已收货', ro=True, default=0), N('qty_rejected', '拒收数量', ro=True, default=0),
        N('qty_net', '可收数量', ro=True, hint='预告 − 拒收'), N('qty_left', '未收货', ro=True), I('packages', '件数'), D('promise_date', '承诺交期', ro=True),
        R('warehouse', '收货仓库', 'warehouse', list=False), S('lot', '供应商批次', list=False), B('closed', '行关闭', default=False), S('remark', '备注', list=False)],
      menu=False, order='seq'),
    E('pu_tolerance', '容差策略', M, [
        CODE('配置编码'), NAME('配置名称'), EN('scope', '生效范围', {'all': '全部', 'category': '物料类别', 'material': '物料', 'supplier': '供应商'}, default='all', req=True),
        R('category', '物料类别', 'material_category'), R('material', '物料', 'material'), R('supplier', '供应商', 'supplier'), N('over_pct', '超收容差 %', hint='空 = 用 ERP 参数“超收比例”'),
        N('under_pct', '短收容差 %', default=100, hint='订单行关闭时低于（1 − 短收容差）视为短收'), I('early_days', '提前到货容差 天', hint='空 = 不检查'),
        I('late_days', '延迟到货容差 天', hint='空 = 不检查'),
        EN('mode', '超出处理', {'block': '阻止', 'warn': '警告'}, default='block'), I('priority', '优先级', default=10, hint='同一范围多条时数字小的优先'), B('builtin', '系统内置', ro=True, default=False),
        S('role', '责任角色', default='buyer', list=False), EN('status', '状态', ST, default='active'), T('remark', '说明')], order='priority'),
    E('pu_pay_req', '付款申请', M, [
        CODE('申请单号', auto='FQ{d}{n:03}'), EN('biz', '业务类型', {'goods': '采购货款', 'outsource': '委外加工费', 'prepay': '预付款', 'other': '其他'}, req=True, default='goods'),
        D('apply_date', '申请日期', req=True), EN('ptype', '付款类型', {'normal': '到期付款', 'prepay': '预付', 'progress': '进度款', 'warranty': '质保金', 'final': '尾款'}, req=True, default='normal'),
        I('term_no', '付款期次', default=1, list=False), R('doc_type', '单据类型', 'pu_doc_type', list=False),
        EN('src_type', '来源类型', {'invoice': '采购发票', 'contract': '采购合同', 'manual': '手工'}, default='manual', ro=True), S('src_codes', '来源单号', ro=True), S('invoice_nos', '发票号码', ro=True),
        R('supplier', '供应商', 'supplier', req=True), N('amount', '申请付款金额', req=True, default=0), N('prepay_offset', '预付冲抵', default=0, list=False), N('net', '应付净额', ro=True),
        S('currency', '币种', default='CNY', list=False), N('fx', '汇率', default=1, list=False), N('amount_base', '本位币金额', ro=True, list=False), R('pay_term', '付款条件', 'pay_term', list=False),
        EN('method', '付款方式', PAY_METHOD, req=True, default='bank'), D('plan_date', '计划付款日', req=True), R('bank_account', '收款账户', 'bank_account', list=False),
        S('bank_name', '收款开户行', ro=True, list=False), S('account_no', '收款账号', ro=True, list=False), N('paid', '实付金额', ro=True, default=0), N('unpaid', '未付余额', ro=True),
        D('paid_date', '实付日期', ro=True), S('voucher_no', '付款凭证号', ro=True, list=False), EN('paid_src', '实付来源', {'system': '系统付款单', 'manual': '手工登记（仅作记录）', 'erp': 'ERP 回传'}, ro=True, list=False),
        R('payment', '付款单', 'ap_payment', ro=True, list=False), I('overdue_days', '逾期天数', ro=True, default=0), I('n_lines', '明细行数', ro=True, default=0, list=False),
        R('pur_group', '采购组', 'org_unit', list=False), R('outsource_order', '委外订单', 'outsource_order', list=False), R('contract', '采购合同', 'pu_contract', list=False),
        R('project', '项目 / 专案', 'project', list=False),
        EN('pay_status', '付款状态', {'unpaid': '未付款', 'partial': '部分付款', 'paid': '已付款', 'overdue': '逾期未付'}, default='unpaid', ro=True),
        EN('status', '单据状态', {'draft': '草稿', 'submitted': '待审批', 'approved': '待付款', 'done': '已完成', 'void': '已作废'}, default='draft', ro=True)] + _org() + [T('remark', '备注')],
      children=[('pu_pay_req_line', 'pay_req')], actions={'submit': '提交审批', 'approve': '审核', 'pay': '登记实付', 'void': '作废'}),
    E('pu_pay_req_line', '付款明细', M, [
        R('pay_req', '付款申请', 'pu_pay_req', req=True), I('seq', '行号'), EN('src_type', '来源类型', {'invoice': '采购发票', 'outsource': '委外加工费', 'contract': '合同'}, ro=True),
        R('inv_line', '发票明细', 'ap_invoice_line', ro=True, list=False), R('invoice', '发票', 'ap_invoice'), S('src_code', '来源单号', ro=True), D('doc_date', '单据日期', ro=True),
        S('invoice_no', '发票号码', ro=True), N('doc_amount', '单据金额', ro=True), N('paid_before', '已付金额', ro=True), N('amount', '本次申请', req=True), N('left_after', '申请后未付', ro=True),
        D('due_date', '到期日', ro=True), S('remark', '备注', list=False)], menu=False, order='seq'),
    E('pu_expedite', '催货记录', M, [
        CODE('催货单号', auto='CH{d}{n:03}'), R('purchase_order', '采购订单', 'purchase_order', req=True), R('po_line', '订单行', 'po_line'), R('supplier', '供应商', 'supplier', ro=True),
        EN('method', '催货方式', {'msg': '站内 / 邮件', 'phone': '电话', 'visit': '现场', 'letter': '催货函'}, default='letter'), T('content', '催货内容'), DT('sent_at', '发出时间', ro=True),
        S('reply', '供应商回复'), D('promise_date', '承诺交期'), EN('status', '状态', {'open': '待回复', 'replied': '已回复', 'closed': '已关闭'}, default='open', ro=True)],
      order='-id', actions={'reply': '登记回复', 'close': '关闭'}),

    # ───────── 绩效 ─────────
    E('pu_eval_tpl', '评估模板', M, [
        CODE('模板编码'), NAME('模板名称'), S('version', '版本', default='V1'), EN('scope', '适用评估', ETYPE, default='annual'), R('category', '适用供应商分类', 'partner_category', list=False),
        N('full', '满分', ro=True), N('pass_line', '及格线', default=60), S('grade_lines', '等级线', default='A:90,B:80,C:60', hint='A:90,B:80,C:60（得分率 %）'),
        I('n_items', '评分项数', ro=True, default=0), N('w_sum', '权重合计', ro=True), B('builtin', '系统内置', ro=True, default=False), S('role', '责任角色', default='qc', list=False),
        EN('status', '状态', ST, default='active'), T('remark', '说明')], children=[('pu_eval_tpl_item', 'tpl')], order='code', actions={'check': '权重校验'}),
    E('pu_eval_tpl_item', '评分项', M, [
        R('tpl', '模板', 'pu_eval_tpl', req=True), I('seq', '序号'), EN('dim', '评估维度', DIM, default='quality'), S('item', '评分项', req=True), N('weight', '权重 %', default=10),
        N('full', '满分', default=10), S('criteria', '评分标准'), B('veto', '否决项', default=False), S('note', '备注', list=False)], menu=False, order='seq'),
    E('pu_eval', '评估记录', M, [
        CODE('评估单号', auto='PG{d}{n:03}'), R('supplier', '供应商', 'supplier', req=True), EN('etype', '评估类型', ETYPE, req=True, default='annual'), S('period', '评估周期', hint='如 2026 或 2026Q3'),
        D('eval_date', '评估日期', req=True), S('lead_dept', '主导部门'), S('panel', '评审组', list=False), R('tpl', '模板', 'pu_eval_tpl', req=True), S('tpl_ver', '模板版本', ro=True, list=False),
        I('n_items', '评分项数', ro=True, default=0, list=False), N('full', '满分', ro=True, list=False), N('score', '实得分', ro=True), N('rate', '得分率 %', ro=True), N('pass_line', '及格线', ro=True, list=False),
        EN('level', '评估等级', LEVEL, ro=True), B('veto', '否决项触发', ro=True, default=False), EN('conclusion', '评估结论', CONCL, ro=True), D('valid_to', '结论有效期至'),
        EN('grade_before', '评估前分级', GRADE, ro=True, list=False), EN('grade_after', '评估后分级', GRADE), R('scar', '关联 SCAR', 'scar', list=False), S('follow', '后续动作'),
        EN('priority', '优先级', PRIO, default='mid', list=False), R('grade_change', '调级单', 'pu_grade_change', ro=True, list=False), R('onboard', '准入申请', 'pu_onboard', list=False),
        EN('status', '单据状态', {'draft': '草稿', 'submitted': '待审批', 'approved': '已审核', 'void': '已作废'}, default='draft', ro=True)] + _org() + [T('remark', '备注')],
      children=[('pu_eval_line', 'eval')], actions={'load': '按模板带出', 'compute': '计算得分', 'submit': '提交审批', 'approve': '审核', 'void': '作废'}),
    E('pu_eval_line', '评估评分项', M, [
        R('eval', '评估记录', 'pu_eval', req=True), I('seq', '序号'), EN('dim', '评估维度', DIM), S('item', '评分项', req=True), N('weight', '权重 %'), N('full', '满分'),
        N('score', '实得分', req=True, default=0), N('rate', '得分率 %', ro=True), S('criteria', '评分标准', list=False), B('veto', '否决项', default=False), S('evidence', '证据'),
        S('note', '备注', list=False)], menu=False, order='seq'),
    E('pu_kpi', '绩效指标', M, [
        CODE('指标编码'), NAME('指标名称'), EN('cat', '指标类别', KPI_CAT, req=True), S('basis', '统计口径'), N('weight', '权重 %', req=True, default=10), N('target', '目标值'),
        EN('direction', '方向', {'low': '越低越好', 'high': '越高越好'}, default='low'), S('formula', '评分公式', list=False,
                                                                                 hint='规则公式，变量 actual（实测值）、target（目标值），结果 0~100；空 = 按类别的默认口径'),
        S('unit', '单位', list=False), B('builtin', '系统内置', ro=True, default=False), S('role', '责任角色', default='qc', list=False), EN('status', '状态', ST, default='active'),
        T('remark', '说明')], order='code'),
    E('pu_perf_line', '记分卡指标明细', M, [
        R('perf', '记分卡', 'supplier_perf', req=True), I('seq', '序号'), R('kpi', '指标', 'pu_kpi'), S('code', '指标号'), S('name', '指标名称'), S('basis', '统计口径'),
        N('weight', '权重 %'), N('target', '目标值'), N('actual', '实测值'), N('score', '得分'), N('weighted', '加权得分'), B('met', '是否达标', default=False), S('note', '备注')],
      internal=True, menu=False, order='seq'),
    E('pu_freight', '特殊运费', M, [
        CODE('登记号', auto='YF{d}{n:03}'), R('supplier', '供应商', 'supplier', req=True), D('date', '发生日期', req=True), N('amount', '金额', req=True),
        EN('cause', '责任', {'supplier': '供应商原因', 'ours': '本方原因'}, default='supplier'), R('purchase_order', '采购订单', 'purchase_order', list=False),
        EN('mode', '运输方式', SHIP_MODE, default='air', list=False), T('reason', '原因')], order='-date'),
    E('pu_grade_change', '分级与调级', M, [
        CODE('调级单号', auto='TJ{d}{n:03}'), R('supplier', '供应商', 'supplier', req=True), EN('cur_grade', '当前分级', GRADE, ro=True), EN('new_grade', '建议分级', GRADE, req=True),
        EN('direction', '调级方向', {'up': '升级', 'down': '降级', 'keep': '维持', 'out': '转淘汰'}, ro=True),
        EN('basis', '调级依据', {'scorecard': '绩效记分卡', 'eval': '评估记录', 'audit': '现场稽核', 'manual': '其他'}, req=True, default='scorecard'), S('period', '评估期间'),
        S('basis_no', '依据单号', req=True), R('perf', '记分卡', 'supplier_perf', ro=True, list=False), R('eval', '评估记录', 'pu_eval', ro=True, list=False),
        N('perf_score', '绩效得分', ro=True), EN('perf_level', '绩效等级', LEVEL, ro=True), N('q_score', '质量得分', ro=True, list=False), N('d_score', '交付得分', ro=True, list=False),
        T('note', '调级说明', req=True), I('n_items', '评分项数', ro=True, default=0, list=False), N('w_sum', '权重合计', ro=True, list=False), N('weighted_sum', '加权得分合计', ro=True, list=False),
        I('n_met', '达标项数', ro=True, default=0, list=False), I('n_down', '环比下降项', ro=True, default=0, list=False), S('worst', '最低分项', ro=True, list=False),
        D('eff_date', '生效日期', req=True), D('valid_to', '有效期至', list=False), N('share_before', '调级前份额 %', ro=True, list=False), N('share_after', '调级后份额 %', list=False),
        N('share_delta', '份额变动', ro=True, list=False), S('price_rule', '取价规则', list=False), EN('risk', '风险等级', RISK, list=False), EN('priority', '优先级', PRIO, default='mid', list=False),
        S('basis_text', '档位判据', ro=True, list=False), S('applicant', '申请人', ro=True), S('approver', '审批人', ro=True), D('approve_date', '审批日期', ro=True, list=False),
        B('notified', '降级告知', ro=True, default=False, list=False),
        EN('status', '单据状态', {'draft': '草稿', 'submitted': '待审批', 'approved': '已批准', 'effective': '已生效', 'rejected': '已驳回', 'withdrawn': '已撤回'}, default='draft', ro=True)]
      + _org() + [T('remark', '备注')],
      children=[('pu_grade_change_line', 'gc')], actions={'cite': '引用记分卡', 'submit': '提交调级审批', 'approve': '审核', 'reject': '驳回', 'withdraw': '撤回', 'notify': '通知供应商'}),
    E('pu_grade_change_line', '评分依据对比', M, [
        R('gc', '调级单', 'pu_grade_change', req=True), I('seq', '行号'), S('code', '指标编码'), S('item', '指标 / 评分项'), N('weight', '权重 %'), S('basis', '口径'), N('target', '目标值'),
        N('actual', '本期实绩'), N('score', '本期得分'), N('prev', '上期得分'), N('delta', '环比'), N('weighted', '加权得分'), B('met', '达标', default=False), S('note', '说明')],
      menu=False, order='seq'),

    # ───────── 风险与退出 ─────────
    E('pu_freeze', '冻结与解冻', M, [
        CODE('冻结单号', auto='DJ{d}{n:03}'), R('supplier', '供应商', 'supplier', req=True), EN('scope', '冻结范围', {k: v for k, v in FREEZE.items() if k != 'none'}, req=True, default='order'),
        EN('reason_cat', '冻结原因分类', {'quality': '质量问题', 'delivery': '交付问题', 'cert': '资质过期', 'finance': '财务风险', 'compliance': '合规违规', 'blacklist': '黑名单', 'other': '其他'},
           req=True, default='quality'),
        T('reason', '冻结原因', req=True), EN('risk', '风险等级', RISK, default='mid'), EN('priority', '优先级', PRIO, default='mid'), D('eff_date', '生效日期', req=True),
        D('exp_date', '失效日期'), B('auto_release', '到期自动解冻', default=False), T('release_cond', '解冻条件', req=True), D('released_date', '实际解冻日', ro=True), I('days', '冻结天数', ro=True),
        S('applicant', '申请人', ro=True), D('apply_date', '申请日期', ro=True, list=False), S('approver', '审批人', ro=True), D('approve_date', '审批日期', ro=True, list=False),
        S('reviewer', '解冻复核人', ro=True, list=False), D('review_date', '复核日期', ro=True, list=False), S('release_note', '解冻说明', ro=True, list=False), S('trigger_doc', '触发单据'),
        I('open_po', '影响在途订单', ro=True, default=0), N('open_amt', '影响金额', ro=True, default=0), B('notified', '已通知供应商', ro=True, default=False, list=False),
        I('n_blocked', '受阻环节数', ro=True, default=0, list=False), S('blocked_text', '受阻环节', ro=True), I('n_cats', '受影响品类数', ro=True, default=0, list=False),
        S('cats_text', '受影响合格品类', ro=True, list=False), B('md_frozen', '已冻结主档', ro=True, default=False, list=False), B('auto_made', '系统自动生成', ro=True, default=False, list=False),
        EN('status', '冻结阶段', {'draft': '草稿', 'submitted': '待审批', 'approved': '待生效', 'frozen': '冻结中', 'releasing': '解冻审批中', 'released': '已解冻', 'auto_released': '到期自动解冻',
                              'void': '已作废'}, default='draft', ro=True)] + _org() + [T('remark', '备注')],
      children=[('pu_freeze_line', 'freeze')],
      actions={'analyze': '影响分析', 'submit': '提交审批', 'approve': '审核', 'execute': '执行冻结', 'release_req': '登记解冻申请', 'release': '解冻', 'notify': '通知供应商', 'void': '作废'}),
    E('pu_freeze_line', '冻结范围明细', M, [
        R('freeze', '冻结单', 'pu_freeze', req=True), I('seq', '行号'), EN('step', '受阻业务环节', STEPS, req=True), B('blocked', '是否受阻', default=True), S('checkpoint', '系统卡点', ro=True),
        I('n_docs', '在途单据数', ro=True, default=0), N('amount', '在途金额', ro=True, default=0), D('eff_date', '生效日期', ro=True), D('rel_date', '解除日期', ro=True),
        EN('dispose', '在途单据处置', {'keep': '继续执行', 'hold': '暂停执行', 'cancel': '取消'}, default='keep'), S('note', '说明')], menu=False, order='seq'),
    E('pu_blacklist', '黑名单', M, [
        CODE('黑名单单号', auto='HM{d}{n:03}'), R('supplier', '供应商', 'supplier', req=True), EN('ltype', '列入类型', {'permanent': '永久列入', 'limited': '限期列入'}, req=True, default='limited'),
        I('months', '列入期限 月', default=36), EN('reason_cat', '原因分类', {'fraud': '欺诈失信', 'quality': '重大质量事故', 'delivery': '严重交付违约', 'compliance': '违法违规', 'bribery': '商业贿赂',
                                                                       'other': '其他'}, default='quality'),
        T('reason', '列入原因', req=True), S('basis_doc', '列入依据单据', req=True), EN('basis_type', '依据类型', {'scar': 'SCAR', 'audit': '现场稽核', 'ncr': '不合格品', 'contract': '合同违约',
                                                                                             'other': '其他'}, default='scar'),
        N('amount', '涉及金额', default=0), I('n_scar', '关联SCAR数', ro=True, default=0), I('n_scar_open', '其中未闭环', ro=True, default=0, list=False),
        EN('stage', '单据阶段', {'draft': '草稿', 'approving': '待集团审批', 'active': '生效中', 'lifting': '解除审批中', 'lifted': '已解除', 'withdrawn': '已撤回'}, default='draft', ro=True),
        D('apply_date', '列入申请日', ro=True, list=False), D('eff_date', '生效日期', ro=True), D('expire_date', '限期届满日', ro=True), D('can_lift_date', '可申请解除日', ro=True, list=False),
        T('lift_cond', '解除条件', req=True), D('lifted_date', '实际解除日', ro=True), T('lift_basis', '解除依据'), I('watch_months', '解除后观察期 月', default=6, list=False),
        D('watch_until', '观察期止', ro=True, list=False), S('approve_level', '审批层级', default='集团', list=False), S('approver', '审批人', ro=True, list=False), D('approve_date', '审批日期', ro=True, list=False),
        B('written_back', '已回写主档', ro=True, default=False), B('group_link', '集团连坐', default=False, list=False), I('n_linked', '连坐成员数', ro=True, default=0, list=False),
        I('open_po', '影响在途订单', ro=True, default=0), N('open_amt', '影响金额', ro=True, default=0, list=False),
        EN('dispose', '在途单据处置', {'keep': '继续执行', 'hold': '暂停执行', 'cancel': '取消草稿订单'}, default='hold', list=False), S('notify_scope', '通知范围', list=False),
        S('grade_text', '供应商分级', ro=True, list=False), EN('risk', '风险等级', RISK, default='high', list=False), N('spend_12m', '12月采购额', ro=True, list=False),
        I('alt_n', '同品类替代货源', ro=True, default=0, list=False)] + _org() + [T('remark', '备注')],
      children=[('pu_blacklist_log', 'bl')], actions={'cite': '引用事故与稽核', 'submit': '提交集团审批', 'approve': '审核生效', 'lift_req': '登记解除申请', 'lift': '解除',
                                                    'withdraw': '撤回'}),
    E('pu_blacklist_log', '列入与解除留痕', M, [
        R('bl', '黑名单', 'pu_blacklist', req=True), I('seq', '行号'), S('step', '环节'), DT('time', '日期'), S('who', '处理人'), S('act', '动作'), S('basis', '依据 / 审批主体'),
        S('state', '环节状态'), N('gap_days', '距上一环节 天'), J('files', '留痕附件')], internal=True, menu=False, order='seq'),
    E('pu_report_sub', '报表订阅', M, [
        EN('report', '报表', REPORTS, req=True, default='compliance'), S('channel', '推送通道', default='inbox', hint='消息通道编码或类型：inbox / email / wecom / dingtalk / feishu / webhook'),
        S('to_role', '接收角色', default='buyer'), S('to_user', '接收账号'), EN('freq', '频率', {'daily': '每天', 'weekly': '每周一', 'monthly': '每月 1 日'}, default='weekly'),
        DT('last_sent', '最近推送', ro=True), I('runs', '推送次数', ro=True, default=0), B('active', '启用', default=True), S('remark', '说明', list=False)],
      order='report', actions={'send_now': '立即推送'}),
]


# 通用页按状态显示 / 拦截动作（/api/meta lifecycle；pu/__init__._guard 接口直接调也拦）
LIFECYCLE = {
    'pu_site': ('active', {'disable': [True], 'enable': [False]}),
    'pu_contact': ('active', {'disable': [True], 'enable': [False], 'set_primary': [True]}),
    'pu_onboard': ('status', {'gen_items': ['draft', 'submitted'], 'submit': ['draft'], 'arrange_audit': ['submitted'], 'countersign': ['submitted'], 'approve': ['signing'],
                              'reject': ['submitted', 'signing'], 'void': ['draft', 'rejected']}),
    'pu_cert': ('status', {'verify': ['active'], 'remind': ['active'], 'void': ['active']}),
    'pu_cat_supply': ('status', {'activate': ['pending'], 'suspend': ['valid', 'expiring'], 'revoke': ['pending', 'valid', 'expiring', 'expired', 'suspended'],
                                 'renew': ['valid', 'expiring', 'expired', 'suspended']}),
    'pu_buyer': ('active', {'limit_adj': [True], 'sync': [True]}),
    'pu_rfq': ('status', {'send': ['draft'], 'close': ['sent', 'quoting'], 'compare': ['sent', 'quoting', 'closed'], 'fail': ['sent', 'quoting', 'closed'], 'reopen': ['failed', 'closed']}),
    'pu_quote': ('status', {'submit': ['draft'], 'shortlist': ['submitted'], 'award': ['submitted'], 'withdraw': ['draft', 'submitted'], 'to_po': ['submitted'], 'void': ['draft']}),
    'pu_compare': ('status', {'score': ['pending', 'rebid'], 'award': ['pending'], 'to_contract': ['awarded'], 'rebid': ['pending', 'awarded'], 'abandon': ['pending', 'rebid']}),
    'pu_price_list': ('status', {'submit': ['draft'], 'activate': ['draft', 'submitted'], 'adjust_req': ['active'], 'expire': ['active'], 'void': ['draft', 'submitted'],
                                 'pu_change': ['active']}),
    'pu_contract': ('status', {'activate': ['draft'], 'to_order': ['active', 'expiring'], 'renew': ['active', 'expiring', 'expired'], 'terminate': ['draft', 'signed', 'active', 'expiring'],
                               'refresh': ['signed', 'active', 'expiring', 'expired', 'terminated'], 'pu_change': ['signed', 'active', 'expiring']}),
    'pu_change': ('status', {'fill': ['draft'], 'submit': ['draft'], 'approve': ['approving', 'confirming'], 'reject': ['approving', 'confirming'], 'send_confirm': ['approving', 'draft'],
                             'confirm': ['approving', 'confirming', 'draft']}),
    'pu_asn': ('status', {'approve': ['draft'], 'ship': ['confirmed'], 'arrive': ['confirmed'], 'reject': ['confirmed'], 'to_receipt': ['confirmed'], 'close': ['confirmed'], 'void': ['draft', 'confirmed']}),
    'pu_pay_req': ('status', {'submit': ['draft'], 'approve': ['submitted'], 'pay': ['approved'], 'void': ['draft', 'submitted']}),
    'pu_expedite': ('status', {'reply': ['open'], 'close': ['open', 'replied']}),
    'pu_eval': ('status', {'load': ['draft'], 'compute': ['draft', 'submitted'], 'submit': ['draft'], 'approve': ['submitted'], 'void': ['draft', 'submitted']}),
    'pu_grade_change': ('status', {'cite': ['draft'], 'submit': ['draft'], 'approve': ['submitted'], 'reject': ['submitted'], 'withdraw': ['draft', 'submitted', 'approved'],
                                   'notify': ['approved', 'effective']}),
    'pu_freeze': ('status', {'analyze': ['draft', 'submitted', 'approved', 'frozen'], 'submit': ['draft'], 'approve': ['submitted'], 'execute': ['approved'], 'release_req': ['frozen'],
                             'release': ['frozen', 'releasing'], 'notify': ['approved', 'frozen', 'released', 'auto_released'], 'void': ['draft', 'submitted', 'approved']}),
    'pu_blacklist': ('stage', {'cite': ['draft', 'approving'], 'submit': ['draft'], 'approve': ['approving'], 'lift_req': ['active'], 'lift': ['lifting'], 'withdraw': ['draft', 'approving']}),
    'pu_report_sub': ('active', {'send_now': [True]}),
}
# 给已有实体加的动作的可用状态：实体 → {动作: (字段, [状态])}
EXT_LIFECYCLE = {
    'bank_account': {'pu_change': ('status', ['active', 'frozen']), 'pu_verify': ('status', ['active', 'frozen']), 'pu_default': ('status', ['active']),
                     'pu_disable': ('status', ['active', 'frozen'])},
    'qms_audit': {'pu_score': ('status', ['ongoing', 'rectifying', 'closed']), 'pu_report': ('status', ['ongoing', 'rectifying', 'closed'])},
    'supplier_perf': {'pu_issue': ('pu_stage6', ['draft']), 'pu_send': ('pu_stage6', ['issued'])},
    'purchase_order': {'pu_change': ('status', ['approved', 'sent', 'partial']), 'pu_expedite': ('status', ['approved', 'sent', 'partial']),
                       'pu_asn': ('status', ['approved', 'sent', 'partial'])},
}
# 有“AI 分析”动作的实体（pu/ai_pu.py）
AI_ENTS = ('pu_onboard', 'pu_cert', 'pu_freeze', 'pu_blacklist', 'pu_rfq', 'pu_quote', 'pu_compare', 'pu_price_list', 'pu_contract', 'pu_change', 'pu_asn', 'pu_pay_req',
           'pu_eval', 'pu_grade_change')


def _f(name, label, t='str', **k):
    return {'name': name, 'label': label, 't': t, **k}


# 动作参数表单（/api/meta 的 action_forms；标签在 pu/__init__ 里按请求语言翻译）
ACTION_FORMS = {
    'pu_site.assign_org': [_f('use_org', '采购组织', 'ref', ref='org_unit')],
    'pu_onboard.arrange_audit': [_f('date', '稽核安排日', hint='YYYY-MM-DD'), _f('lead', '稽核组长')],
    'pu_onboard.reject': [_f('reason', '驳回原因', 'text')],
    'pu_onboard.approve': [_f('sign_result', '会签结论', 'enum', enum={'agree': '同意', 'conditional': '有条件同意'}, default='agree'), _f('note', '会签意见', 'text')],
    'pu_cert.verify': [_f('result', '核验结论', 'enum', enum={'ok': '已核验', 'fail': '核验不通过'}, default='ok'), _f('note', '说明')],
    'pu_cat_supply.renew': [_f('months', '续期月数', 'num', default='12')],
    'pu_cat_supply.suspend': [_f('reason', '原因')],
    'pu_buyer.limit_adj': [_f('lim_req', '采购申请审批限额', 'num'), _f('lim_po', '订单审批限额', 'num'), _f('lim_contract', '采购合同审批限额', 'num'), _f('reason', '调整原因')],
    'pu_rfq.fail': [_f('reason', '流标原因')],
    'pu_quote.award': [_f('reason', '定标理由')],
    'pu_compare.award': [_f('supplier', '中标供应商（空 = 系统推荐）', 'ref', ref='supplier'), _f('reason', '定标理由', 'text')],
    'pu_price_list.adjust_req': [_f('pct', '调幅 %', 'num'), _f('reason', '调价原因', 'text')],
    'pu_contract.terminate': [_f('reason', '终止原因', 'text')],
    'pu_contract.renew': [_f('months', '续签月数', 'num', default='12')],
    'pu_contract.to_order': [_f('pct', '本次下单比例 %', 'num', default='100', hint='按每行剩余可下单数量的百分比')],
    'pu_change.reject': [_f('reason', '驳回原因', 'text')],
    'pu_change.confirm': [_f('result', '供应商意见', 'enum', enum={'confirmed': '已确认', 'refused': '已拒绝'}, default='confirmed'), _f('note', '说明')],
    'pu_asn.reject': [_f('seq', '行号（空 = 第一行）', 'num'), _f('qty', '拒收数量', 'num'), _f('reason', '拒收原因', 'text')],
    'pu_pay_req.pay': [_f('amount', '实付金额（空 = 未付余额）', 'num'), _f('date', '实付日期', hint='YYYY-MM-DD'), _f('voucher_no', '付款凭证号 / 银行流水号'),
                       _f('mode', '实付来源', 'enum', enum={'system': '系统付款单', 'manual': '手工登记（仅作记录）'}, default='system')],
    'pu_pay_req.void': [_f('reason', '作废原因')],
    'pu_expedite.reply': [_f('reply', '供应商回复', 'text'), _f('promise_date', '承诺交期', hint='YYYY-MM-DD')],
    'pu_grade_change.cite': [_f('perf', '记分卡（空 = 最近一期）', 'ref', ref='supplier_perf')],
    'pu_grade_change.reject': [_f('reason', '驳回原因')],
    'pu_freeze.release_req': [_f('reason', '解冻理由', 'text')],
    'pu_freeze.release': [_f('note', '复核意见', 'text')],
    'pu_blacklist.lift_req': [_f('basis', '解除依据', 'text')],
    'bank_account.pu_change': [_f('account_no', '新银行账号'), _f('account_name', '新户名'), _f('bank', '新开户行', 'ref', ref='bank'), _f('branch_name', '开户支行'),
                               _f('reason', '变更原因', 'text')],
    'bank_account.pu_verify': [_f('method', '核验方式', 'enum', enum={'callback': '回拨核验', 'penny': '小额打款', 'doc': '资料核对', 'bank_api': '银企直连'}, default='callback'),
                               _f('result', '核验结论', 'enum', enum={'ok': '已核验', 'fail': '核验不通过'}, default='ok'), _f('note', '说明')],
    'purchase_order.pu_change': [_f('item', '变更项', 'enum', enum={'qty': '数量', 'price': '单价', 'due': '交期 / 到货日期'}, default='due'), _f('seq', '行号（空 = 全部行）', 'num'),
                                 _f('after', '变更后'), _f('reason', '变更原因', 'text')],
    'pu_contract.pu_change': [_f('item', '变更项', 'enum', enum={'end': '到期日', 'price': '单价', 'qty': '数量'}, default='end'), _f('seq', '行号（改明细时填）', 'num'),
                              _f('after', '变更后'), _f('reason', '变更原因', 'text')],
    'pu_price_list.pu_change': [_f('item', '变更项', 'enum', enum={'valid_to': '失效日期', 'price': '单价'}, default='valid_to'), _f('seq', '行号（改单价时填）', 'num'),
                                _f('after', '变更后'), _f('reason', '变更原因', 'text')],
    'purchase_order.pu_expedite': [_f('content', '催货内容', 'text'), _f('method', '催货方式', 'enum', enum={'msg': '站内 / 邮件', 'phone': '电话', 'visit': '现场', 'letter': '催货函'},
                                                                         default='letter')],
}

# 列表页签：实体 → [(键, 中文名, {'filter': {...}} | {'view': 视图名})]
TABS = {
    'pu_site': [('all', '全部', {}), ('ship', '发货地', {'filter': {'purpose': 'ship'}}), ('bill', '收票地', {'filter': {'purpose': 'bill'}}),
                ('return', '退货地', {'filter': {'purpose': 'return'}}), ('backup', '备选地点', {'filter': {'purpose': 'backup'}}), ('off', '已停用', {'filter': {'active': 'false'}})],
    'pu_contact': [('all', '全部', {}), ('primary', '主联系人', {'filter': {'is_primary': 'true'}}), ('off', '已停用', {'filter': {'active': 'false'}})],
    'bank_account': [('all', '全部', {}), ('sup', '供应商账户', {'view': 'pu_supplier'}), ('default', '默认收款账户', {'filter': {'pu_recv_default': 'true'}}),
                     ('review', '变更待复核', {'filter': {'pu_verify': 'pending'}}), ('mismatch', '户名与主档不一致', {'view': 'pu_mismatch'}),
                     ('payfrozen', '付款冻结中', {'filter': {'pu_pay_freeze': 'true'}}), ('closed', '已停用账户', {'filter': {'status': 'closed'}})],
    'pu_onboard': [('all', '全部', {}), ('doing', '进行中', {'filter': {'status': 'submitted'}}), ('sign', '待会签', {'filter': {'status': 'signing'}}),
                   ('audit', '待现场稽核', {'filter': {'stage': 'audit'}}), ('rejected', '已驳回', {'filter': {'status': 'rejected'}})],
    'pu_cert': [('all', '全部', {}), ('expiring', '即将到期', {'filter': {'warn': 'expiring'}}), ('expired', '已过期', {'filter': {'warn': 'expired'}}),
                ('pending', '待核验', {'filter': {'verify': 'pending'}}), ('mandatory', '强制项', {'filter': {'mandatory': 'true'}})],
    'pu_cert_type': [('all', '全部', {}), ('required', '强制必需', {'filter': {'required': 'true'}}), ('block', '缺失阻断下单', {'filter': {'block_order': 'true'}}),
                     ('system', '体系认证类', {'filter': {'big': 'system'}}), ('product', '产品符合性类', {'filter': {'big': 'product'}}), ('due', '有到期或过期件', {'view': 'pu_due'})],
    'pu_cat_supply': [('all', '全部', {}), ('valid', '认可有效', {'filter': {'status': 'valid'}}), ('expiring', '即将到期', {'filter': {'status': 'expiring'}}),
                      ('stop', '暂停或撤销', {'view': 'pu_stopped'}), ('exclusive', '独家供货', {'filter': {'exclusive': 'true'}}), ('fa', '首件未通过或免做', {'view': 'pu_fa'})],
    'pu_buyer': [('all', '全部', {}), ('primary', '主责分配', {'filter': {'primary': 'true'}}), ('side', '兼管分配', {'filter': {'primary': 'false'}}),
                 ('big', '订单限额 ≥ 50 万', {'view': 'pu_big'}), ('sync', '待同步平台', {'filter': {'sync': 'pending'}}), ('off', '已失效', {'filter': {'active': 'false'}})],
    'pu_doc_type': [('all', '全部', {})] + [(g, g, {'filter': {'grp': g}}) for g in ('PO', 'PR', 'GR', 'PRT', 'SUP', 'ONB', 'SCAR', 'PST', 'PIV', 'PAY')],
    'pu_rfq': [('all', '全部', {}), ('quoting', '报价中', {'filter': {'status': 'quoting'}}), ('draft', '待发出', {'filter': {'status': 'draft'}}),
               ('closed', '已截止待定标', {'filter': {'status': 'closed'}}), ('low', '应答不足', {'view': 'pu_low_reply'})],
    'pu_quote': [('all', '全部', {}), ('pending', '待评标', {'filter': {'result': 'pending'}}), ('short', '已入围', {'filter': {'result': 'shortlisted'}}),
                 ('won', '已中标', {'filter': {'result': 'won'}}), ('lost', '未中标 / 撤回', {'view': 'pu_lost'})],
    'pu_compare': [('all', '全部', {}), ('pending', '待定标', {'filter': {'status': 'pending'}}), ('awarded', '已定标', {'filter': {'status': 'awarded'}}),
                   ('spread', '报价价差 ≥ 15%', {'view': 'pu_spread'})],
    'pu_price_list': [('all', '全部', {}), ('active', '生效中', {'filter': {'status': 'active'}}), ('expired', '已过期', {'filter': {'status': 'expired'}}),
                      ('submitted', '待审批', {'filter': {'status': 'submitted'}})],
    'pu_contract': [('all', '全部', {}), ('active', '执行中', {'filter': {'status': 'active'}}), ('expiring', '即将到期', {'filter': {'status': 'expiring'}}),
                    ('lag', '执行滞后', {'view': 'pu_lag'}), ('warranty', '质保金未退', {'view': 'pu_warranty'})],
    'pu_change': [('all', '全部', {}), ('approving', '审批中', {'filter': {'status': 'approving'}}), ('effective', '已生效', {'filter': {'status': 'effective'}}),
                  ('rejected', '已驳回', {'filter': {'status': 'rejected'}}), ('reapprove', '需重新审批', {'filter': {'need_reapprove': 'true'}}),
                  ('po', '采购订单', {'filter': {'doc_kind': 'purchase_order'}}), ('contract', '采购合同', {'filter': {'doc_kind': 'pu_contract'}})],
    'pu_asn': [('all', '全部', {}), ('pending', '待发运', {'filter': {'transit': 'pending'}}), ('transit', '在途', {'filter': {'transit': 'transit'}}),
               ('arrived', '已抵达待收', {'view': 'pu_arrived'}), ('rejected', '有拒收', {'view': 'pu_rejected'})],
    'pu_pay_req': [('all', '全部', {}), ('submitted', '待审批', {'filter': {'status': 'submitted'}}), ('approved', '待付款', {'filter': {'status': 'approved'}}),
                   ('partial', '部分付款', {'filter': {'pay_status': 'partial'}}), ('overdue', '逾期未付', {'filter': {'pay_status': 'overdue'}}), ('os', '委外', {'filter': {'biz': 'outsource'}})],
    'pu_eval': [('all', '全部', {}), ('pass', '通过', {'filter': {'conclusion': 'pass'}}), ('cond', '有条件通过', {'filter': {'conclusion': 'conditional'}}),
                ('veto', '否决项触发', {'filter': {'veto': 'true'}}), ('submitted', '待审批', {'filter': {'status': 'submitted'}})],
    'pu_grade_change': [('all', '全部', {}), ('up', '升级', {'filter': {'direction': 'up'}}), ('down', '降级', {'filter': {'direction': 'down'}}),
                        ('out', '转淘汰', {'filter': {'direction': 'out'}}), ('submitted', '待审批', {'filter': {'status': 'submitted'}}),
                        ('strategic', '拟入战略档', {'filter': {'new_grade': 'strategic'}})],
    'pu_freeze': [('all', '全部', {}), ('frozen', '冻结中', {'filter': {'status': 'frozen'}}), ('full', '全业务冻结', {'filter': {'scope': 'all'}}),
                  ('released', '已解冻', {'view': 'pu_released'}), ('submitted', '待审批', {'filter': {'status': 'submitted'}}), ('open', '影响在途订单', {'view': 'pu_open_po'})],
    'pu_blacklist': [('all', '全部', {}), ('active', '生效中禁止交易', {'filter': {'stage': 'active'}}), ('permanent', '永久列入', {'filter': {'ltype': 'permanent'}}),
                     ('done', '已解除或已撤回', {'view': 'pu_lifted'})],
    'qms_audit': [('all', '全部', {}), ('sup', '供应商稽核', {'filter': {'kind': 'supplier'}}), ('adm', '准入稽核', {'filter': {'atype': 'supplier_admission'}}),
                  ('annual', '年度稽核', {'filter': {'atype': 'supplier_annual'}}), ('flight', '飞行稽核', {'filter': {'atype': 'supplier_flight'}}),
                  ('major', '有严重不符合', {'view': 'pu_major'}), ('todo', '待稽核', {'view': 'pu_todo'})],
    'supplier_perf': [('all', '全部', {}), ('cd', 'C / D 级', {'view': 'pu_cd'}), ('scar', '触发 SCAR', {'filter': {'pu_trig_scar': 'true'}}),
                      ('down', '下降', {'filter': {'pu_trend': 'down'}})],
}

# 默认表单分组（“实施 › 表单配置”里改过的优先）：实体 → [(组名, [字段])]
ORG = ['legal', 'pur_org', 'dept', 'owner']
FORMS = {
    'pu_site': [('基本信息', ['code', 'name', 'purpose', 'is_default', 'active']), ('供应商', ['supplier']),
                ('地址', ['country', 'region', 'city', 'address', 'address2', 'zip', 'dock', 'distance_km']), ('联系方式', ['contact', 'post', 'phone', 'mobile', 'email']),
                ('业务用途', ['tax_no', 'use_org', 'ship_mode', 'lead_adj', 'work_days', 'trucks_week', 'handling', 'truck_limit_t', 'need_booking', 'booking_days', 'booking_hours', 'trips_12m']),
                ('有效期', ['valid_from', 'valid_to']), ('组织与责任', ORG), ('备注', ['remark'])],
    'pu_contact': [('基本信息', ['code', 'name', 'role', 'is_primary', 'bill_contact', 'post', 'dept_name', 'tel', 'mobile', 'email', 'address', 'im', 'lang', 'hours']),
                   ('供应商', ['supplier']), ('职责与通知', ['scope', 'categories', 'backup', 'notify_types']), ('有效期', ['valid_from', 'valid_to', 'active']),
                   ('组织与责任', ORG), ('备注', ['remark'])],
    'pu_onboard': [('基本信息', ['code', 'target_name', 'supplier', 'credit_code', 'otype', 'category', 'source', 'apply_date', 'expect_date', 'priority', 'doc_type']),
                   ('准入进度', ['stage', 'doc_pct', 'need_audit', 'audit_date', 'audit', 'audit_result', 'need_sample', 'sample_result', 'eval_tpl', 'init_score', 'n_items', 'n_received',
                             'n_must', 'n_must_ok', 'must_pct', 'n_fail', 'n_block', 'can_conclude', 'basis_text']),
                   ('会签与结论', ['sign_depts', 'sign_result', 'grade', 'done_date', 'cycle_days', 'reject_reason']), ('状态与流程', ['status']), ('组织与责任', ORG), ('备注', ['remark'])],
    'pu_cert': [('基本信息', ['code', 'ctype', 'cert_no', 'issuer', 'scope', 'categories', 'mandatory']), ('供应商', ['supplier']),
                ('有效期与预警', ['valid_from', 'valid_to', 'warn_days', 'days_left', 'warn', 'renew_owner', 'reminded', 'impact']),
                ('核验与附件', ['verify', 'verifier', 'verify_date', 'files']), ('状态与流程', ['status']), ('组织与责任', ORG), ('备注', ['remark'])],
    'pu_cert_type': [('基本信息', ['code', 'name', 'big', 'issuer_type', 'cat_note']), ('必需与阻断', ['required', 'n_cat', 'treat_filed', 'block_order', 'need_original', 'need_callback']),
                     ('有效期与预警', ['valid_months', 'warn_days', 'renew_days']),
                     ('当前台账', ['n_total', 'n_valid', 'n_warn', 'n_expired', 'n_pending', 'n_app', 'n_filed', 'n_missing', 'coverage', 'eff_date']),
                     ('生效与下发', ['status', 'pub', 'pub_at']), ('组织与责任', ORG), ('备注', ['remark'])],
    'pu_cat_supply': [('基本信息', ['code', 'category', 'supplier', 'use_org']), ('认可与有效期', ['qual_no', 'onboard', 'status', 'valid_from', 'valid_to', 'months', 'days_left', 'review_date']),
                      ('首件与独家', ['fa_result', 'fa_report', 'spec_ver', 'need_ppap', 'exclusive', 'alt_n']), ('规模', ['n_items', 'share_cap', 'spend_12m']),
                      ('生效与下发', ['pub', 'pub_at']), ('组织与责任', ORG), ('备注', ['remark'])],
    'pu_buyer': [('基本信息', ['code', 'employee', 'emp_no', 'username']), ('归属与品类', ['pur_org', 'pur_group', 'categories', 'primary']),
                 ('代理与限额', ['delegate', 'del_from', 'del_to', 'lim_req', 'lim_po', 'lim_contract']),
                 ('生效与同步', ['valid_from', 'valid_to', 'active', 'sync', 'sync_at', 'phone', 'email']), ('运行统计', ['n_po', 'po_amt', 'n_sup']), ('备注', ['remark'])],
    'pu_rfq': [('基本信息', ['code', 'title', 'rfq_date', 'method', 'rtype']), ('关联单据', ['req']), ('报价要求', ['deadline', 'need_date', 'basis', 'valid_days', 'requirement']),
               ('应答情况', ['n_invited', 'n_replied', 'reply_pct', 'winner']), ('汇总', ['n_lines', 'qty_total', 'budget', 'lowest_amt', 'saving', 'currency']),
               ('组织与责任', ['pur_group', 'phone', 'project'] + ORG), ('状态与流程', ['status']), ('备注', ['remark'])],
    'pu_quote': [('基本信息', ['code', 'quote_date', 'valid_to']), ('关联单据', ['rfq']), ('供应商', ['supplier']), ('价格', ['basis', 'amount_net', 'amount', 'tax_rate']),
                 ('汇总', ['currency', 'fx', 'amount_base', 'tax_mode', 'customs', 'n_lines', 'qty_total']), ('评标', ['rank', 'vs_low_pct', 'price_index']),
                 ('供货条件', ['moq', 'n_tiers', 'lead_days', 'avail_date', 'sample_days', 'warranty_months', 'pay_term', 'incoterm']),
                 ('组织与责任', ['pur_group', 'project'] + ORG), ('状态与流程', ['result', 'status']), ('备注', ['remark'])],
    'pu_compare': [('基本信息', ['code', 'title', 'cmp_date', 'status']), ('来源单据', ['rfq', 'req', 'n_items', 'qty_total']),
                   ('报价情况', ['n_invited', 'n_valid', 'n_withdrawn', 'spread_pct']), ('评分权重', ['method', 'w_price', 'w_delivery', 'w_quality', 'w_service']),
                   ('定标结果', ['low_sup', 'low_amt', 'rec_sup', 'rec_score', 'win_sup', 'win_quote', 'win_amt', 'win_score', 'vs_low_amt', 'vs_low_pct', 'award_date', 'award_reason']),
                   ('预算与节约', ['budget', 'saving', 'saving_pct', 'buyer', 'currency', 'contract']), ('组织与责任', ORG), ('备注', ['remark'])],
    'pu_price_list': [('基本信息', ['code', 'name', 'ptype', 'version', 'price_src', 'src_doc']), ('供应商', ['supplier']),
                      ('汇总', ['n_lines', 'min_price', 'max_price', 'currency', 'fx', 'avg_price', 'n_adj', 'avg_adj_pct', 'annual_amt', 'annual_impact']),
                      ('有效期', ['valid_from', 'valid_to', 'days_left', 'notice_days', 'auto_renew']), ('价格规则', ['basis', 'tax_rate', 'has_tier', 'rounding', 'priority']),
                      ('条款', ['pay_term', 'incoterm']), ('组织与责任', ['pur_group'] + ORG), ('状态与流程', ['status']), ('备注', ['remark'])],
    'pu_contract': [('基本信息', ['code', 'name', 'ctype']), ('供应商', ['supplier']), ('执行期间', ['sign_date', 'start', 'end', 'months']), ('金额', ['amount_net', 'amount']),
                    ('汇总', ['currency', 'fx', 'amount_base', 'tax_mode', 'customs', 'n_lines', 'qty_total']),
                    ('履约进度', ['ordered', 'received', 'invoiced', 'paid', 'unordered', 'exec_pct']), ('付款与交货', ['pay_term', 'prepay_pct', 'prepay_amt', 'incoterm']),
                    ('质保与违约', ['warranty_pct', 'warranty_amt', 'warranty_months', 'warranty_return', 'warranty_back', 'penalty']), ('关联单据', ['rfq', 'quote', 'prev', 'version']),
                    ('组织与责任', ['pur_group', 'project'] + ORG), ('状态与流程', ['status', 'terminate_reason']), ('备注', ['remark'])],
    'pu_change': [('基本信息', ['code', 'applicant', 'apply_time']), ('来源单据', ['doc_kind', 'po', 'contract', 'price_list', 'doc_code', 'supplier']),
                  ('变更内容', ['item', 'before', 'after', 'reason', 'amt_impact']), ('审批与反写', ['need_reapprove', 'need_confirm', 'status', 'sup_confirm', 'applied_at']),
                  ('汇总', ['n_lines']), ('组织与责任', ['buyer'] + ORG)],
    'pu_asn': [('基本信息', ['code']), ('关联单据', ['purchase_order', 'ship_no', 'receipt']), ('供应商', ['supplier', 'site']),
               ('物流', ['ship_date', 'eta', 'transit', 'carrier', 'waybill', 'ship_mode', 'plate', 'driver_phone', 'container', 'gross_kg', 'volume_m3']),
               ('汇总', ['n_lines', 'qty_total', 'packages', 'qty_received', 'qty_left', 'recv_pct', 'incoterm']), ('到货安排', ['book_time', 'dock', 'arrived_date', 'need_iqc', 'warehouse']),
               ('收货进度', ['qty_rejected', 'reject_reason']), ('组织与责任', ['pur_group', 'project'] + ORG), ('状态与流程', ['status']), ('备注', ['remark'])],
    'pu_pay_req': [('基本信息', ['code', 'biz', 'apply_date', 'ptype', 'term_no', 'doc_type']), ('关联单据', ['src_type', 'src_codes', 'invoice_nos', 'contract']), ('供应商', ['supplier']),
                   ('金额', ['amount', 'prepay_offset', 'net', 'fx', 'amount_base']), ('付款安排', ['pay_term', 'method', 'plan_date', 'bank_account', 'bank_name', 'account_no']),
                   ('实付回填', ['paid', 'unpaid', 'paid_date', 'voucher_no', 'overdue_days', 'payment']), ('付款执行', ['paid_src']),
                   ('组织与责任', ['pur_group', 'project'] + ORG), ('状态与流程', ['pay_status', 'status']), ('委外加工', ['outsource_order']), ('备注', ['remark'])],
    'pu_eval': [('基本信息', ['code', 'etype', 'period', 'eval_date', 'lead_dept', 'panel']), ('供应商', ['supplier']),
                ('模板与评分', ['tpl', 'tpl_ver', 'n_items', 'full', 'score', 'rate', 'pass_line', 'level', 'veto']),
                ('结论与后续', ['conclusion', 'valid_to', 'grade_before', 'grade_after', 'scar', 'follow', 'priority', 'grade_change', 'onboard']), ('状态与流程', ['status']),
                ('组织与责任', ORG), ('备注', ['remark'])],
    'pu_grade_change': [('基本信息', ['code', 'cur_grade', 'new_grade', 'direction']), ('供应商', ['supplier']),
                        ('调级依据', ['basis', 'period', 'basis_no', 'perf', 'eval', 'perf_score', 'perf_level', 'q_score', 'd_score', 'note', 'n_items', 'w_sum', 'weighted_sum', 'n_met', 'n_down', 'worst']),
                        ('生效与影响', ['eff_date', 'valid_to', 'share_before', 'share_after', 'share_delta', 'price_rule', 'risk', 'priority', 'basis_text']),
                        ('审批', ['applicant', 'approver', 'approve_date', 'notified']), ('状态与归口', ['status'] + ORG + ['remark'])],
    'pu_freeze': [('基本信息', ['code', 'scope', 'reason_cat', 'reason', 'risk', 'priority']), ('供应商', ['supplier']),
                  ('生效与解冻', ['eff_date', 'exp_date', 'auto_release', 'release_cond', 'released_date', 'days']),
                  ('审批与复核', ['applicant', 'apply_date', 'approver', 'approve_date', 'reviewer', 'review_date', 'release_note']),
                  ('影响范围', ['trigger_doc', 'open_po', 'open_amt', 'notified', 'n_blocked', 'blocked_text', 'n_cats', 'cats_text']), ('状态与流程', ['status', 'md_frozen', 'auto_made']),
                  ('组织与责任', ORG), ('备注', ['remark'])],
    'pu_blacklist': [('基本信息', ['code', 'ltype', 'months', 'reason_cat', 'reason', 'basis_doc', 'basis_type', 'amount', 'n_scar', 'n_scar_open']), ('供应商', ['supplier']),
                     ('生效与解除', ['stage', 'apply_date', 'eff_date', 'expire_date', 'can_lift_date', 'lift_cond', 'lifted_date', 'lift_basis', 'watch_months', 'watch_until']),
                     ('审批与影响', ['approve_level', 'approver', 'approve_date', 'written_back', 'group_link', 'n_linked', 'open_po', 'open_amt', 'dispose', 'notify_scope']),
                     ('供应商现状', ['grade_text', 'risk', 'spend_12m', 'alt_n']), ('组织与责任', ORG), ('备注', ['remark'])],
}

# 给已有实体补的枚举值 / 选项（extend 里用；放在模块层，标签走英文目录）
EXT_ENUM = {('supplier', 'strategy'): {'watch': '观察'}, ('partner_category', 'dim'): {'grade': '分级档位'},
            ('org_unit', 'otype'): {'purchase_org': '采购组织', 'purchase_group': '采购组'}}
AUDIT_FLIGHT = {'supplier_flight': '供应商飞行稽核'}
FA = {'pass': '首件通过', 'conditional': '有条件通过', 'fail': '首件未通过', 'exempt': '免首件'}
NATURE = {'corp': '对公', 'personal': '对私'}
ACC_USE = {'goods': '货款', 'fee': '加工费', 'deposit': '保证金', 'all': '通用'}
CHG_T = {'new': '新增', 'change': '变更', 'close': '销户'}
V_METHOD = {'callback': '回拨核验', 'penny': '小额打款', 'doc': '资料核对', 'bank_api': '银企直连'}
AMODE = {'onsite': '现场', 'remote': '远程', 'doc': '文审'}
NC_CAT = {'system': '体系', 'process': '过程', 'product': '产品', 'env': '环境安全'}
TREND = {'up': '上升', 'flat': '持平', 'down': '下降'}
STAGE6 = {'draft': '待出具', 'issued': '已出具', 'sent': '已发送供应商'}


def extend(entities: list):
    """把本模块的实体加进 ENTITIES，并给已有实体补字段 / 下级 / 动作（只追加，不改原定义的含义）。"""
    by = {e.name: e for e in entities}
    entities.extend(ENTITIES_PU)
    for e in ENTITIES_PU:
        if e.name in AI_ENTS:
            e.actions.setdefault('ai', AI_LABEL)

    def add(ent, *fields):
        have = {f.name for f in by[ent].fields}
        by[ent].fields.extend(f for f in fields if f.name not in have)

    for (ent, field), vals in EXT_ENUM.items():
        f = next((x for x in by[ent].fields if x.name == field), None)
        if f is not None and f.enum is not None:
            for k, v in vals.items():
                f.enum.setdefault(k, v)

    def child(ent, *kids):
        by[ent].children.extend(k for k in kids if k not in by[ent].children)

    # 供应商主档：采购侧状态（显示用；拦截以冻结单 / 黑名单 / 主数据冻结为准）
    add('supplier', EN('pu_stage', _tr('供应商生命周期'), LIFE, ro=True, list=False), EN('pu_freeze', _tr('采购冻结'), FREEZE, default='none', ro=True),
        S('pu_freeze_text', _tr('受阻环节'), ro=True, list=False), B('pu_black', _tr('黑名单'), default=False, ro=True, list=False),
        EN('pu_special', _tr('特殊状态通知'), SPECIAL, default='none', list=False), R('doc_type', _tr('供应商主档类别'), 'pu_doc_type', list=False))
    for f in by['supplier'].fields:          # 现网“供应商管理”列表：注册名称、注册国家 / 地区、注册编号、注册类型
        if f.name in ('reg_name', 'reg_country', 'reg_no', 'reg_idtype'):
            f.list = True
    child('supplier', ('pu_site', 'supplier'), ('pu_contact', 'supplier'), ('pu_cert', 'supplier'), ('pu_cat_supply', 'supplier'))
    # 供货清单：品类认可、首件、年用量
    add('supplier_material', R('cat_supply', _tr('供货品类认可'), 'pu_cat_supply', ro=True, list=False),
        EN('fa_result', _tr('首件结论'), FA, list=False),
        D('fa_date', _tr('首件日期'), list=False), N('annual_qty', _tr('年用量'), list=False))
    # 客商分类：分级档位与下游规则
    add('partner_category', S('value_code', _tr('取值码'), hint=_tr('分级档位填供应商策略档：strategic / preferred / approved / watch / phase_out')),
        S('buy_attr', _tr('采购属性'), list=False), N('share_cap', _tr('份额上限 %'), list=False), R('def_pay_term', _tr('默认付款条件'), 'pay_term', list=False),
        EN('eval_freq', _tr('评估频次'), PERIOD_T, list=False), B('allow_new', _tr('允许下新单'), default=True), B('need_frame', _tr('需签框架协议'), default=False, list=False),
        B('need_cert', _tr('需体系认证'), default=False, list=False), S('req_certs', _tr('必需证照'), list=False, hint=_tr('证照类型编码，逗号分隔')),
        I('n_sup', _tr('在册供应商数'), ro=True, default=0, list=False), N('spend', _tr('采购额'), ro=True, list=False), N('share_pct', _tr('份额占比 %'), ro=True, list=False),
        T('definition', _tr('定义与适用说明')), EN('pub', _tr('下发平台主数据'), SYNC, default='pending', ro=True, list=False), DT('pub_at', _tr('最近下发时间'), ro=True, list=False))
    # 组织：采购组织 / 采购组
    add('org_unit', I('pu_buyers', _tr('在岗采购员数'), ro=True, default=0, list=False), I('pu_po_n', _tr('本期订单数'), ro=True, default=0, list=False),
        N('pu_po_amt', _tr('本期订单金额'), ro=True, default=0, list=False))
    # 银行账户：供应商收款账户与核验
    add('bank_account', R('supplier', _tr('供应商'), 'supplier'), B('pu_name_match', _tr('与主档名称一致'), ro=True, default=False),
        EN('pu_nature', _tr('账户性质'), NATURE, default='corp', list=False),
        EN('pu_use', _tr('账户用途'), ACC_USE, default='all', list=False),
        B('pu_recv_default', _tr('默认收款账户'), default=False), S('pu_branch', _tr('开户支行'), list=False), S('pu_clearing', _tr('银行清算代码'), list=False),
        S('pu_bank_phone', _tr('银行电话'), list=False), D('pu_valid_to', _tr('失效日期'), list=False),
        EN('pu_chg_type', _tr('变更类型'), CHG_T, default='new', ro=True, list=False), T('pu_chg_reason', _tr('变更原因')),
        S('pu_applicant', _tr('申请人'), ro=True, list=False), D('pu_apply_date', _tr('申请日期'), ro=True, list=False),
        EN('pu_verify_method', _tr('核验方式'), V_METHOD, list=False),
        EN('pu_verify', _tr('核验结论'), VERIFY, default='pending', ro=True), S('pu_reviewer', _tr('复核人'), ro=True, list=False), D('pu_review_date', _tr('复核日期'), ro=True, list=False),
        B('pu_pay_freeze', _tr('付款冻结'), default=False), I('pu_n_elem', _tr('账户要素项数'), ro=True, default=0, list=False), I('pu_n_match', _tr('与主档一致项'), ro=True, default=0, list=False),
        I('pu_n_doubt', _tr('待核验或存疑项'), ro=True, default=0, list=False), I('pu_n_fail', _tr('核验不通过项'), ro=True, default=0, list=False),
        N('pu_verify_pct', _tr('要素核验完成率 %'), ro=True, list=False), I('pu_days_since', _tr('距最近核验 天'), ro=True, list=False), B('pu_payable', _tr('可用于付款'), ro=True, default=False),
        S('pu_no_pay', _tr('不出款判据'), ro=True, list=False), I('pu_chg_count', _tr('变更留痕次数'), ro=True, default=0, list=False))
    child('bank_account', ('pu_bank_check', 'account'))
    by['bank_account'].actions.update({'pu_change': _tr('发起变更'), 'pu_verify': _tr('回拨核验'), 'pu_default': _tr('设为默认收款账户'), 'pu_disable': _tr('停用')})
    # 现场稽核（质量的审核计划 / 不符合项）
    from .schema_qms_ext import AUDIT_T
    for k, v in AUDIT_FLIGHT.items():
        AUDIT_T.setdefault(k, v)
    add('qms_audit', EN('pu_mode', _tr('稽核方式'), AMODE, default='onsite', list=False), N('pu_man_days', _tr('稽核人日'), list=False),
        N('pu_pass_line', _tr('及格线'), default=80, list=False), N('pu_deduct', _tr('扣分合计'), ro=True, list=False), I('pu_n_major', _tr('严重不符合'), ro=True, default=0, list=False),
        I('pu_n_minor', _tr('一般不符合'), ro=True, default=0, list=False), I('pu_n_obs', _tr('观察项'), ro=True, default=0, list=False), I('pu_n_find', _tr('发现项合计'), ro=True, default=0, list=False),
        EN('pu_conclusion', _tr('稽核结论'), CONCL, ro=True), D('pu_rect_due', _tr('整改要求完成日'), list=False), S('pu_report_no', _tr('稽核报告号'), ro=True, list=False),
        D('pu_next_date', _tr('下次稽核日'), list=False), R('pu_onboard', _tr('关联准入申请'), 'pu_onboard', list=False), EN('pu_risk', _tr('供应商风险'), RISK, list=False),
        EN('pu_prio', _tr('优先级'), PRIO, default='mid', list=False), I('pu_n_rect', _tr('已转整改单项'), ro=True, default=0, list=False), I('pu_n_closed', _tr('已闭环项'), ro=True, default=0, list=False),
        I('pu_n_open', _tr('未闭环项'), ro=True, default=0, list=False), N('pu_close_pct', _tr('闭环率 %'), ro=True, list=False))
    by['qms_audit'].actions.update({'pu_score': _tr('稽核评分与结论'), 'pu_report': _tr('导出稽核报告')})
    add('audit_finding', S('pu_check_item', _tr('对应检查项'), list=False), EN('pu_cat', _tr('不合格类别'), NC_CAT, list=False),
        T('pu_evidence', _tr('客观证据')), N('pu_deduct', _tr('扣分'), default=0, list=False))
    # 供应商绩效（质量）：六类指标记分卡
    add('supplier_perf', EN('pu_ptype', _tr('周期类型'), PERIOD_T, default='quarter', list=False), R('pu_pur_org', _tr('采购组织'), 'org_unit', list=False), S('pu_buyer', _tr('责任采购员'), list=False),
        N('pu_s_conform', _tr('符合性得分'), ro=True, list=False), I('pu_n_disrupt', _tr('顾客干扰次数'), ro=True, default=0, list=False), N('pu_s_disrupt', _tr('顾客干扰得分'), ro=True, list=False),
        N('pu_delay', _tr('平均延误天数'), ro=True, list=False), N('pu_s_delivery', _tr('交付进度得分'), ro=True, list=False), I('pu_n_freight', _tr('特殊运费次数'), ro=True, default=0, list=False),
        N('pu_freight_amt', _tr('特殊运费金额'), ro=True, list=False), N('pu_s_freight', _tr('特殊运费得分'), ro=True, list=False), EN('pu_special', _tr('特殊状态通知'), SPECIAL, ro=True, list=False),
        N('pu_s_special', _tr('特殊状态得分'), ro=True, list=False), I('pu_n_field', _tr('现场表现次数'), ro=True, default=0, list=False), N('pu_s_field', _tr('现场表现得分'), ro=True, list=False),
        N('pu_score6', _tr('综合得分'), ro=True), EN('pu_level6', _tr('绩效等级'), LEVEL, ro=True), N('pu_prev', _tr('上期得分'), ro=True, list=False), N('pu_delta', _tr('环比变化'), ro=True, list=False),
        EN('pu_trend', _tr('趋势'), TREND, ro=True, list=False), B('pu_trig_scar', _tr('触发 SCAR'), ro=True, default=False, list=False),
        B('pu_trig_down', _tr('触发降级'), ro=True, default=False, list=False), S('pu_action', _tr('处置动作'), ro=True, list=False),
        EN('pu_stage6', _tr('出具状态'), STAGE6, default='draft', ro=True))
    child('supplier_perf', ('pu_perf_line', 'perf'))
    by['supplier_perf'].actions.update({'pu_score': _tr('六类指标记分'), 'pu_issue': _tr('登记出具'), 'pu_send': _tr('发送供应商'), 'pu_ai': _tr('AI 分析')})
    # 内置 ERP 单据：来源、单据类型、条款；控量 / 反写字段由 docflow 维护
    add('purchase_order', R('pu_contract', _tr('采购合同'), 'pu_contract', list=False), R('pu_quote', _tr('来源报价单'), 'pu_quote', ro=True, list=False),
        R('doc_type', _tr('单据类型'), 'pu_doc_type', list=False), R('pay_term', _tr('付款条件'), 'pay_term', list=False), EN('incoterm', _tr('交货条件'), INCOTERM, list=False))
    by['purchase_order'].actions.update({'pu_change': _tr('发起变更'), 'pu_changes': _tr('变更记录'), 'pu_expedite': _tr('登记催货函'), 'pu_asn': _tr('生成到货通知')})
    child('purchase_order', ('pu_asn', 'purchase_order'))
    add('po_line', N('qty_asn', _tr('已通知到货'), ro=True, default=0, list=False), R('pu_cline', _tr('合同行'), 'pu_contract_line', ro=True, list=False))
    add('purchase_req', I('pu_head', _tr('询价来源（本单）'), ro=True, list=False), N('qty_rfq', _tr('已询价数量'), ro=True, default=0, list=False),
        R('doc_type', _tr('单据类型'), 'pu_doc_type', list=False))
    add('purchase_receipt', R('pu_asn', _tr('到货通知'), 'pu_asn', ro=True, list=False), R('doc_type', _tr('单据类型'), 'pu_doc_type', list=False),
        S('pu_tol_note', _tr('容差提示'), ro=True, list=False))
    add('supplier_return', R('doc_type', _tr('单据类型'), 'pu_doc_type', list=False))
    add('ap_invoice', R('doc_type', _tr('单据类型'), 'pu_doc_type', list=False))
    add('ap_invoice_line', N('pu_requested', _tr('已申请付款'), ro=True, default=0))


# 迁移 v0800 给已有表补的列（和 extend 里加的字段一一对应）
ADD_COLS = {
    'supplier': ['pu_stage', 'pu_freeze', 'pu_freeze_text', 'pu_black', 'pu_special', 'doc_type'],
    'supplier_material': ['cat_supply', 'fa_result', 'fa_date', 'annual_qty'],
    'partner_category': ['value_code', 'buy_attr', 'share_cap', 'def_pay_term', 'eval_freq', 'allow_new', 'need_frame', 'need_cert', 'req_certs', 'n_sup', 'spend', 'share_pct',
                         'definition', 'pub', 'pub_at'],
    'org_unit': ['pu_buyers', 'pu_po_n', 'pu_po_amt'],
    'bank_account': ['supplier', 'pu_name_match', 'pu_nature', 'pu_use', 'pu_recv_default', 'pu_branch', 'pu_clearing', 'pu_bank_phone', 'pu_valid_to', 'pu_chg_type', 'pu_chg_reason',
                     'pu_applicant', 'pu_apply_date', 'pu_verify_method', 'pu_verify', 'pu_reviewer', 'pu_review_date', 'pu_pay_freeze', 'pu_n_elem', 'pu_n_match', 'pu_n_doubt',
                     'pu_n_fail', 'pu_verify_pct', 'pu_days_since', 'pu_payable', 'pu_no_pay', 'pu_chg_count'],
    'qms_audit': ['pu_mode', 'pu_man_days', 'pu_pass_line', 'pu_deduct', 'pu_n_major', 'pu_n_minor', 'pu_n_obs', 'pu_n_find', 'pu_conclusion', 'pu_rect_due', 'pu_report_no',
                  'pu_next_date', 'pu_onboard', 'pu_risk', 'pu_prio', 'pu_n_rect', 'pu_n_closed', 'pu_n_open', 'pu_close_pct'],
    'audit_finding': ['pu_check_item', 'pu_cat', 'pu_evidence', 'pu_deduct'],
    'supplier_perf': ['pu_ptype', 'pu_pur_org', 'pu_buyer', 'pu_s_conform', 'pu_n_disrupt', 'pu_s_disrupt', 'pu_delay', 'pu_s_delivery', 'pu_n_freight', 'pu_freight_amt',
                      'pu_s_freight', 'pu_special', 'pu_s_special', 'pu_n_field', 'pu_s_field', 'pu_score6', 'pu_level6', 'pu_prev', 'pu_delta', 'pu_trend', 'pu_trig_scar',
                      'pu_trig_down', 'pu_action', 'pu_stage6'],
    'purchase_order': ['pu_contract', 'pu_quote', 'doc_type', 'pay_term', 'incoterm'],
    'po_line': ['qty_asn', 'pu_cline'],
    'purchase_req': ['pu_head', 'qty_rfq', 'doc_type'],
    'purchase_receipt': ['pu_asn', 'doc_type', 'pu_tol_note'],
    'supplier_return': ['doc_type'],
    'ap_invoice': ['doc_type'],
    'ap_invoice_line': ['pu_requested'],
}
