"""质量体系（QMS）覆盖：检验标准基础档案、抽样（AQL / 宽严转换 / 跳检）、严重度与缺陷原因 / 后果 / 处理方式 / 问题分类、时限与通知规则、
让步会签路由与让步接收、保修、经验教训、审核（内审 / 外审 / 供应商）与不符合项、管理评审、质量目标与指标库、质量成本、客户记分卡、
检验计划 / 业务组 / 预警 / 测量触发 / 录入位置、4M 变更类型、NPI 阶段、PPAP 等级、记录控制、培训、过程能力、防错、应急计划、风险、
产品安全 / 召回 / 法规符合性、CSR 文件、供应商绩效；二期：样品类型 / 留样、实验室、客户满意度。

已有的质量实体只扩展不重建（extend 里补字段）：检验模板 / 项目 / 记录、不合格品、缺陷代码、8D、SCAR、ECN、分层审核、PFMEA、控制计划、
客户特殊要求、人员技能、供应商、4M 变更。业务逻辑在 smartmom/qms_ext/；迁移 v0710（一期）、v0711（二期）。
"""
from .i18n import _tr
from .schema import B, CODE, D, DT, E, EN, I, J, N, NAME, R, S, T  # noqa: F401  （schema 正在初始化：这里只取它已定义的辅助函数）

MODULES = {'质量体系': 'qms'}
# 默认角色的写权限（perms.DEFAULT_ROLES 合并；迁移 v0710 给已有库的内置角色补上）
ROLE_GRANTS = {
    'qc': ['qms.*', 'master.supplier.quality_refresh', 'master.skill.update'],
    'engineer': ['qms.*', 'master.supplier.quality_refresh'],
    'leader': ['qms.poka_yoke.check', 'qms.poka_check.*', 'qms.training_request.*', 'qms.training_record.*', 'qms.training_eval.*'],
    'operator': ['qms.poka_yoke.check', 'qms.poka_check.create'],
    'maint': ['qms.poka_yoke.*', 'qms.poka_check.*', 'qms.contingency_drill.*'],
    'warehouse': ['qms.retained_sample.*'],
}

M = '质量体系'
ON = {'active': '启用', 'disabled': '停用'}
LEVEL3 = {'low': '低', 'medium': '中', 'high': '高'}
LEVEL4 = {'low': '低', 'medium': '中', 'high': '高', 'extreme': '极高'}
PRIO = {'urgent': '紧急', 'high': '高', 'normal': '普通', 'low': '低'}
CHAR_CLASS = {'safety': '安全特性', 'critical': '关键', 'major': '重要', 'general': '一般'}
DEF_SEV = {'critical': '致命', 'major': '严重', 'minor': '轻微'}
STAGE = {'IQC': 'IQC 来料检验', 'IPQC': 'IPQC 过程巡检', 'PQC': 'PQC 过程检验', 'FQC': 'FQC 成品检验', 'OQC': 'OQC 出货检验', 'SQC': 'SQC 供应商检验',
         'FAI': 'FAI 首件检验', 'RQC': 'RQC 退料检验'}
AQLS = ['0.010', '0.015', '0.025', '0.040', '0.065', '0.10', '0.15', '0.25', '0.40', '0.65', '1.0', '1.5', '2.5', '4.0', '6.5', '10', '15', '25', '40', '65',
        '100', '150', '250', '400', '650', '1000']
AQL_EN = {a: a for a in AQLS}
LEVELS = {'S-1': 'S-1 特殊', 'S-2': 'S-2 特殊', 'S-3': 'S-3 特殊', 'S-4': 'S-4 特殊', 'I': 'I 一般', 'II': 'II 一般', 'III': 'III 一般'}
SEVERITY = {'normal': '常规', 'tightened': '加严', 'reduced': '放宽', 'stopped': '暂停检验'}
GRADE = {'A': 'A级', 'B': 'B级观察', 'C': 'C级', 'D': 'D级淘汰'}
D_STAGE = {'d1': 'D1 组建团队', 'd2': 'D2 问题描述', 'd3': 'D3 临时措施', 'd4': 'D4 根因分析', 'd5': 'D5 永久措施', 'd6': 'D6 效果验证',
           'd7': 'D7 预防再发', 'd8': 'D8 总结关闭'}
CHANNEL = {'inbox': '站内信', 'board': '看板', 'webhook': 'Webhook'}
EVENTS = {'ncr': '不合格品', 'complaint': '客户抱怨', 'audit': '审核发现', 'supplier': '来料异常', 'spc': 'SPC 异常'}
SIGN_ROLES = {'dev': '开发', 'mfg': '制造', 'qa': '品保', 'sales': '业务', 'pc': '生管', 'customer': '客户', 'manager': '厂长'}
CAUSE_CAT = {'man': '人员 Man', 'machine': '机器 Machine', 'material': '材料 Material', 'method': '方法 Method', 'measure': '测量 Measurement',
             'env': '环境 Environment'}
# 质量指标的内置计算口径（qms_ext/metrics.py 逐个实现：返回 值、分子、分母）
CALCS = {'iqc_pass': '来料批合格率', 'ipqc_pass': '过程检验合格率', 'oqc_pass': '出货检验合格率', 'fpy': '一次合格率', 'ncr_count': '不合格品数',
         'scrap_rate': '报废率', 'customer_ppm': '客户 PPM', 'complaint_count': '客诉次数', 'capa_ontime': '8D 及时关闭率', 'scar_close': 'SCAR 关闭率',
         'supplier_ppm': '来料 PPM', 'audit_close': '审核发现关闭率', 'copq_amount': '质量损失金额', 'otd': '准时交付率', 'gauge_ok': '量具有效率',
         'capa_overdue': '超期 8D 数'}
AUDIT_T = {'system': '内部体系审核', 'process': '内部过程审核', 'product': '产品审核', 'supplier_admission': '供应商准入审核', 'supplier_annual': '供应商年度审核',
           'supplier_process': '供应商过程审核', 'external': '外部监督审核', 'customer': '客户审核'}
PLAN_EVENTS = {'wo_release': '工单下达', 'receipt': '采购收货', 'shift_start': '班次开始', 'ship': '出货装车'}
MT_EVENTS = {'wo_release': '工单下达 / 开工', 'changeover': '换型（移模）', 'tool_change': '换刀', 'repair_done': '维修完成', 'alarm': '设备报警',
             'every_n': '每 N 件', 'shift_start': '班次开始', 'ncr_open': '出现不合格'}

ENTITIES_QMS = [
    # ───────────────── 检验标准（基础数据） ─────────────────
    E('insp_basis', '检验依据', M, [
        CODE('标准编号'), NAME('标准名称'), EN('btype', '类型', {'national': '国家', 'international': '国际', 'industry': '行业', 'enterprise': '企业', 'customer': '客户'},
                                                 default='national'),
        S('publisher', '发布机构'), D('publish_date', '发布日期'), S('version', '版本'), D('expiry', '有效期至', hint='空 = 长期有效'),
        EN('status', '状态', {'valid': '有效', 'expiring': '即将到期', 'expired': '已过期', 'obsolete': '作废'}, default='valid', ro=True),
        R('ctrl_doc', '受控文件', 'ctrl_doc', list=False), T('scope', '适用范围')],
      order='code', actions={'obsolete': '作废'}),
    E('insp_method', '检验方法', M, [
        CODE('方法编号'), NAME('方法名称'),
        EN('mtype', '类型', {'measure': '计量测量', 'count': '计数检验', 'visual': '目视检验', 'function': '功能测试', 'lab': '理化试验', 'ndt': '无损检测'}, default='measure'),
        S('precision', '精度', hint='如 0.01 mm'), S('scenario', '适用场景'), R('basis', '标准依据', 'insp_basis'), S('gauge_type', '常用量具', list=False),
        EN('status', '状态', ON, default='active'), T('steps', '操作要点')], order='code'),
    E('insp_type', '检验类型', M, [
        CODE('类型代码'), NAME(), EN('stage', '阶段', STAGE, default='IQC'), S('driver', '驱动单据', hint='如 采购收货、工单开工、出货通知'),
        EN('executor', '执行者', {'qc': '质检员', 'operator': '操作工自检', 'lab': '实验室', 'supplier': '供应商'}, default='qc'), S('freq', '默认频率'),
        R('sampling_plan', '默认抽样', 'sampling_plan'), S('workbench', '作业台', hint='如 来料检验台、巡检 PDA'), S('judge_rule', '默认判定规则', hint='如 Ac/Re 判定、全项合格'),
        EN('release', '放行控制', {'block': '不合格不放行', 'hold': '待检冻结', 'none': '不控制'}, default='block'),
        EN('urgent', '紧急放行', {'allow': '允许', 'deny': '不允许', 'customer': '需客户批准'}, default='deny'), S('version', '版本', default='V1'),
        B('preset', '预置', ro=True), EN('status', '状态', ON, default='active', ro=True)],
      order='code', actions={'disable': '停用', 'enable': '启用'}),
    E('insp_freq', '检验频率', M, [
        CODE('编号'), R('process', '工序', 'process'), S('freq', '频率', req=True, hint='如 每 2 小时 5 件、首末件、每批'),
        EN('ftype', '频率方式', {'per_lot': '每批', 'per_n': '每 N 件', 'per_hours': '每 N 小时', 'per_shift': '每班', 'first_last': '首末件'}, default='per_hours'),
        N('n', 'N 值'), I('sample', '每次件数', default=1), I('n_items', '检验条目数', ro=True, default=0), EN('char_class', '特性等级', CHAR_CLASS, default='major'),
        S('post', '执行岗位'), EN('status', '状态', ON, default='active')], order='code'),

    # ───────────────── 抽样 ─────────────────
    E('sampling_plan', '抽样方案', M, [
        CODE('方案编码'), NAME('方案名称'),
        EN('stype', '抽样类型', {'aql': 'AQL（GB/T 2828.1）', 'fixed': '固定数', 'percent': '百分比', 'c0': '零接收（C=0）', 'full': '全检'}, default='aql'),
        EN('aql', 'AQL 等级', AQL_EN, default='1.0'), EN('level', '检验水平', LEVELS, default='II'),
        I('fixed_n', '固定样本量', list=False), N('percent', '抽样比例 %', list=False), I('min_n', '最少件数', list=False), I('max_n', '最多件数', list=False),
        I('ac', '接收数 Ac', list=False, hint='固定数 / 百分比方案用；AQL 方案查表'),
        EN('module', '适用模块', {'IQC': 'IQC', 'IPQC': 'IPQC', 'FQC': 'FQC', 'OQC': 'OQC', 'all': '全部'}, default='IQC'),
        S('standard', '引用标准', default='GB/T 2828.1-2012'), I('n_refs', '引用数', ro=True, default=0), B('switching', '启用宽严转换', default=True),
        EN('status', '状态', ON, default='active')], order='code'),
    E('sampling_switch', '宽严度转换规则', M, [
        R('material', '物料', 'material', req=True), R('supplier', '供应商', 'supplier'), R('plan', '抽样方案', 'sampling_plan'),
        EN('severity', '当前档', SEVERITY, default='normal', ro=True), I('ok_run', '连续合格', ro=True, default=0), B('can_reduce', '可放宽', ro=True),
        I('ng_recent', '近 5 批不合格', ro=True, default=0), B('need_tighten', '需加严', ro=True), I('score', '转移得分', ro=True, default=0),
        I('tighten_ng', '加严累计不合格', ro=True, default=0, list=False), DT('last_switch', '上次转档', ro=True), S('last_reason', '转档原因', ro=True),
        J('history', '最近批次', ro=True), I('reduce_score', '放宽得分线', default=30, list=False),
        B('auto_reduce', '自动放宽', default=False, list=False, hint='关 = 满足放宽条件时只提示，由质量负责人点"转放宽"确认'), S('remark', '备注', list=False)],
      order='material', actions={'to_normal': '转正常', 'to_tightened': '转加严', 'to_reduced': '转放宽（确认）', 'resume': '恢复检验'}),
    E('skip_rule', '跳检规则', M, [
        R('material', '物料', 'material', req=True), R('supplier', '供方', 'supplier'), I('skip_every', '跳检比例 1/N', default=3, hint='跳检期间每 N 批检 1 批'),
        S('condition', '条件', hint='如 无客诉、无未关 SCAR'), I('qualify_n', '连续达标批数', default=10, hint='连续合格这么多批后开始跳检'),
        I('ok_run', '连续达标', ro=True, default=0), B('skipping', '跳检中', ro=True), I('lot_no', '跳检计数', ro=True, default=0, list=False),
        S('owner', '责任方'), EN('status', '状态', ON, default='active'), DT('last_lot', '最近批次', ro=True, list=False)],
      order='material', actions={'reset': '重新鉴定'}),

    # ───────────────── 缺陷与处置（基础数据） ─────────────────
    E('severity_rule', '严重度规则', M, [
        CODE('等级代码'), NAME('等级名称'), EN('defect_sev', '对应缺陷严重度', DEF_SEV), S('rule', '判定规则', hint='如 安全特性不合格、影响装配'),
        J('conditions', '自动判定条件', hint='条件组 [{"f": "qty", "op": ">=", "v": 50}]，全部满足即判为本级；空 = 按缺陷严重度'),
        I('weight', '扣分权重', default=1), EN('handling', '处理方式', {'reject': '立即拒收', 'review': '评审处理', 'record': '记录存档'}, default='review'),
        EN('capa', '是否触发CAPA', {'mandatory': '强制启动', 'suggested': '建议启动', 'no': '不要求'}, default='suggested'), S('method', '推荐方法', hint='如 8D、5Why、A3'),
        I('escalate_n', '升级次数', default=0, hint='同一缺陷在下面的天数内出现这么多次就升级；0 = 不升级'), I('escalate_days', '升级统计天数', default=7, list=False),
        S('escalate_to', '升级通知角色', default='manager', list=False), S('color', '颜色标识', default='#d9534f'), I('seq', '排序', default=10, list=False)],
      order='seq'),
    E('defect_cause', '缺陷原因库', M, [
        CODE('原因编号'), EN('category', '原因分类', CAUSE_CAT, default='machine'), NAME('原因名称'), R('defect', '触发缺陷', 'defect_code'),
        S('defects', '其他相关缺陷', list=False, hint='缺陷代码，逗号分隔'), I('freq', '频次', ro=True, default=0), T('prevention', '预防措施'),
        DT('last_seen', '最近发生', ro=True, list=False)], order='code'),
    E('defect_effect', '缺陷后果', M, [
        CODE('后果编号'), S('name', '后果描述', req=True, search=True), EN('severity', '严重度', DEF_SEV, default='major'), S('scope', '影响范围', hint='如 客户装配线、终端用户'),
        S('loss', '典型损失'), I('hits', '历史次数', ro=True, default=0), DT('last_seen', '最近发生', ro=True)], order='code'),
    E('disposal_method', '处理方式', M, [
        CODE('编码'), NAME('处理方式'), S('desc', '说明'),
        EN('disp', '对应处置', {'rework': '返工/返修', 'scrap': '报废', 'concession': '让步接收', 'return': '拒收/退货', 'downgrade': '降级使用', 'sort': '挑选'}, default='rework'),
        EN('dclass', '处置类别', {'internal': '厂内处置', 'supplier': '供应商处置', 'customer': '客户处置'}, default='internal'), B('need_approval', '需审批'),
        B('capa', '触发CAPA'), B('cost', '成本记录', default=True), I('seq', '排序', default=10)], order='seq'),
    E('issue_category', '问题分类', M, [
        CODE('分类编号'), S('level1', '一级分类', req=True, search=True), S('level2', '二级分类', search=True), S('defects', '典型缺陷'), S('clause', '标准对应', hint='如 IATF 16949 8.7'),
        EN('status', '状态', ON, default='active')], order='code'),

    # ───────────────── 规则：时限与通知 / 让步会签路由 ─────────────────
    E('qms_timing_rule', '时限与通知规则', M, [
        CODE('规则编号'), NAME('规则名称'), EN('event', '事件类型', EVENTS, default='ncr'),
        J('conditions', '触发条件（条件组）', hint='[{"f": "severity", "op": "=", "v": "major"}]，全部满足才命中；空 = 该事件全部命中'),
        I('n_cond', '条件数', ro=True, default=0), I('priority', '优先级', default=50, hint='同时命中时取数字大的'), S('notify', '通知人', hint='角色或账号，逗号分隔'),
        EN('channel', '通知方式', CHANNEL, default='inbox'), N('response_h', '初始响应 h', default=24),
        J('escalation', '升级链', hint='[{"after_h": 24, "to": "manager"}]：超过这么多小时未响应就通知'), S('chain_text', '升级链说明', ro=True, list=False),
        I('d13_days', 'D1–D3 天', default=1), I('d4_days', 'D4 天', default=7), I('d57_days', 'D5–D7 天', default=30), I('d8_days', 'D8 天', default=60),
        S('version', '版本', default='V1', list=False), EN('status', '状态', ON, default='active')], order='-priority'),
    E('concession_route', '让步会签路由', M, [
        CODE('路由编号'), NAME('路由名称'), J('conditions', '触发条件（条件组）', hint='[{"f": "char_class", "op": "=", "v": "safety"}]'),
        I('n_cond', '条件数', ro=True, default=0), I('priority', '优先级', default=50), B('mandatory', '强制'),
        J('chain', '会签链（有序）', hint='["dev", "mfg", "qa", "sales", "customer"]（开发 / 制造 / 品保 / 业务 / 生管 / 客户 / 厂长）'),
        S('chain_text', '会签链', ro=True), EN('customer', '客户批准要求', {'none': '不需要', 'notify': '通知客户', 'approve': '需客户书面批准'}, default='none'),
        B('direct_reject', '直判拒收', hint='命中即拒收，不进入会签（如致命缺陷）'), EN('status', '状态', ON, default='active')], order='-priority'),
    E('concession_req', '让步接收', M, [
        CODE('让步单号', auto='TB{d}{n:03}'), R('ncr', '关联 NCR', 'ncr'), R('material', '品号 · 品名', 'material'), N('qty', '让步数量'),
        S('deviation', '偏离规格', req=True), EN('severity', '严重度', {'minor': 'Minor 次要', 'major': 'Major 主要', 'critical': 'Critical 致命'}, default='minor', list=False),
        EN('content', '特采内容', {'dimension': '尺寸', 'surface': '表面处理', 'appearance': '外观', 'material': '材料', 'function': '功能'}, default='dimension', list=False),
        EN('char_class', '特性等级', CHAR_CLASS, default='general', list=False),
        EN('product_class', '产品别', {'raw': '原材料', 'part': '零件', 'assembly': '总成'}, default='part', list=False),
        EN('customer_grade', '客户等级', {'general': '一般客户', 'strategic': '战略客户'}, default='general', list=False),
        EN('biz', '业务类型', {'normal': '常规', 'urgent': '紧急放行'}, default='normal', list=False), S('customer', '客户', list=False),
        S('route_cond', '路由条件', ro=True), R('route', '命中路由', 'concession_route', ro=True), S('chain_text', '会签进度', ro=True), J('chain', '会签链', ro=True),
        S('current', '当前卡点', ro=True),
        EN('cust_approval', '客户批准', {'na': '不需要', 'pending': '待客户批准', 'approved': '客户已批准', 'rejected': '客户拒绝'}, default='na', ro=True),
        S('conditions', '实施条件', hint='如 全检、特殊标签', list=False), D('valid_until', '有效期', list=False),
        EN('verdict', '综合判定', {'pending': '待定', 'accept': '同意特采', 'reject': '不同意'}, default='pending', ro=True),
        EN('status', '状态', {'draft': '草稿', 'pending': '待审批', 'signing': '会签中', 'approving': '审批中', 'approved': '待接收', 'accepted': '已接收',
                              'rejected': '已驳回'}, default='draft', ro=True),
        T('reason', '申请说明'), S('applicant', '申请人', ro=True, list=False), B('ai_generated', 'AI 起草', ro=True, list=False)],
      actions={'ai_draft': 'AI 起草申请', 'submit': '提交会签', 'sign': '会签通过', 'reject': '驳回', 'customer_ok': '客户批准', 'customer_ng': '客户拒绝',
               'receive': '接收'}),

    # ───────────────── 不合格与改进 ─────────────────
    E('warranty_claim', '保修管理', M, [
        CODE('保修单号', auto='BX{d}{n:03}'), D('fail_date', '失效日期'), R('customer', '客户', 'customer'), R('material', '零件号', 'material'),
        S('customer_pn', '客户零件号', list=False), S('vin', '车架号 / 序列号', list=False), N('mileage', '里程 / 运行小时', list=False), I('qty', '数量', default=1),
        S('failure_mode', '失效模式', req=True, search=True),
        EN('conclusion', '分析结论', {'pending': '分析中', 'true': '真失效', 'ntf': '未复现（NTF）', 'misuse': '使用不当'}, default='pending'),
        EN('cause', '原因类别', {'process': '工艺问题', 'material': '原料问题', 'design': '设计问题', 'supplier': '外购件', 'usage': '使用问题', 'unknown': '未定'}, default='unknown'),
        EN('liability', '责任', {'us': '我方', 'supplier': '供应商', 'customer': '客户', 'shared': '共同', 'pending': '未定'}, default='pending'),
        N('claim_amount', '索赔金额'), N('accepted_amount', '理赔金额'), N('analysis_cost', '分析费用', list=False),
        R('complaint', '客户投诉', 'complaint', list=False), R('supplier', '责任供应商', 'supplier', list=False), R('report_8d', '8D 报告', 'report_8d', ro=True, list=False),
        T('analysis', '失效分析'), EN('status', '状态', {'analyzing': '分析中', 'decided': '已判定', 'settled': '已理赔', 'closed': '已关闭'}, default='analyzing', ro=True),
        B('copq_posted', '已计质量成本', ro=True, list=False), B('ai_generated', 'AI 起草', ro=True, list=False)],
      actions={'ai_draft': 'AI 起草失效分析', 'decide': '判定', 'settle': '理赔结算', 'to8d': '发起 8D', 'close': '关闭'}),
    E('lesson_learned', '经验教训', M, [
        CODE('编号', auto='LL{d}{n:03}'), EN('source', '来源', {'8d': '8D', 'complaint': '客诉', 'audit': '质量审核', 'ncr': '不合格品', 'project': '项目', 'warranty': '保修'}, default='8d'),
        S('source_ref', '来源单号'), R('report_8d', '8D 报告', 'report_8d', list=False), S('family', '适用产品族', search=True), R('product', '代表产品', 'material', list=False),
        S('failure_mode', '失效模式', req=True, search=True), T('root_cause', '根因'), T('action', '措施'), R('pfmea', '回写 FMEA', 'pfmea'),
        R('pfmea_row', 'FMEA 条目', 'pfmea_row', ro=True, list=False), EN('fmea_status', '回写状态', {'todo': '待回写', 'done': '已回写', 'na': '不涉及'}, default='todo', ro=True),
        EN('deploy_status', '横向展开', {'none': '未展开', 'doing': '进行中', 'done': '已完成'}, default='none', ro=True), S('recorder', '录入人'),
        R('kb_doc', '知识库', 'kb_doc', ro=True, list=False), EN('status', '状态', {'draft': '进行中', 'published': '已发布'}, default='draft', ro=True),
        B('ai_generated', 'AI 起草', ro=True, list=False)],
      children=[('lesson_deploy', 'lesson')],
      actions={'extract': 'AI 从 8D 提炼', 'writeback': '回写 FMEA', 'deploy': '横向展开', 'publish': '发布'}),
    E('lesson_deploy', '横向展开', M, [
        R('lesson', '经验教训', 'lesson_learned', req=True), S('target', '展开对象', req=True, hint='产品 / 产线 / 工序'), R('product', '产品', 'material'), R('line', '产线', 'line'),
        S('owner', '责任人'), D('due', '完成期限'), EN('status', '状态', {'open': '待落实', 'done': '已落实', 'na': '不适用'}, default='open'), T('evidence', '落实证据')],
      menu=False, actions={'done': '确认落实'}),

    # ───────────────── 审核 / 不符合项 / 管理评审 ─────────────────
    E('qms_audit', '审核计划', M, [
        CODE('审核编号', auto='AU{d}{n:03}'), EN('atype', '审核类型', AUDIT_T, default='process'),
        EN('kind', '类别', {'internal': '内部审核', 'supplier': '供应商审核', 'external': '外部审核'}, ro=True), S('standard', '审核标准', default='IATF 16949'),
        S('scope', '审核范围 / 部门'), R('supplier', '供应商', 'supplier'), S('lead', '审核组长'), S('team', '审核组员', list=False), D('notify_date', '通知日期'),
        D('plan_date', '计划日期'), D('actual_date', '实施日期', list=False), J('checklist', '检查表', hint='[{"q": "问题", "clause": "条款", "ok": true, "note": ""}]'),
        I('n_check', '检查项数', ro=True, default=0), S('findings_text', '发现项', ro=True), I('n_open', '未关闭发现', ro=True, default=0, list=False),
        EN('rect', '整改状态', {'none': '未开始', 'doing': '整改中', 'closed': '已关闭'}, default='none', ro=True), N('score', '得分', ro=True, list=False),
        B('mr_approved', '管理代表批准', ro=True), S('mr_by', '批准人', ro=True, list=False),
        EN('status', '状态', {'plan': '计划中', 'notified': '已通知', 'ongoing': '审核中', 'rectifying': '整改中', 'closed': '已关闭'}, default='plan', ro=True),
        T('summary', '审核结论')],
      children=[('audit_finding', 'audit')],
      actions={'gen_checklist': '生成检查表', 'notify': '发审核通知', 'start': '开始审核', 'finish': '完成审核', 'approve': '管理代表批准', 'close': '关闭'}),
    E('audit_finding', '不符合项', M, [
        CODE('编号', auto='NC{d}{n:03}'), R('audit', '来源审核', 'qms_audit'), S('clause', '条款'), S('description', '不符合描述', req=True, search=True),
        EN('severity', '严重程度', {'major': '重大', 'minor': '一般', 'obs': '观察项'}, default='minor'), D('due', '整改期限'), S('owner', '责任人'),
        T('cause', '原因分析'), T('correction', '纠正措施'), T('verify_note', '验证说明'), S('verified_by', '验证人', ro=True, list=False),
        R('report_8d', 'CAPA', 'report_8d', ro=True, list=False), R('scar', 'SCAR', 'scar', ro=True, list=False),
        EN('status', '状态', {'open': '待整改', 'rectifying': '整改中', 'to_verify': '待验证', 'closed': '已关闭'}, default='open', ro=True)],
      actions={'submit_fix': '提交整改', 'verify_ok': '验证通过', 'verify_ng': '验证不通过', 'to_capa': '转 CAPA', 'to_scar': '转 SCAR'}),
    E('mgmt_review', '管理评审', M, [
        CODE('评审编号', auto='MR{d}{n:02}'), S('title', '评审主题', req=True, search=True),
        EN('rtype', '评审类型', {'annual': '年度评审', 'quarter': '季度评审', 'special': '专项评审'}, default='annual'), S('chair', '主持'), S('recorder', '记录'),
        D('review_date', '评审日期'), D('period_from', '统计期间起', list=False), D('period_to', '统计期间止', list=False), S('inputs_text', '输入材料', ro=True),
        J('inputs', '评审输入', ro=True), T('outputs', '评审输出 / 决议'), I('n_actions', '输出行动项', ro=True, default=0), I('n_open', '未完成', ro=True, default=0, list=False),
        EN('status', '状态', {'plan': '计划中', 'ready': '已齐套', 'reviewed': '已评审', 'tracking': '跟踪中', 'archived': '已归档'}, default='plan', ro=True),
        B('ai_generated', 'AI 起草', ro=True, list=False)],
      children=[('mgmt_review_action', 'review')],
      actions={'collect': '汇总评审输入', 'ai_draft': 'AI 起草决议', 'finish': '完成评审', 'archive': '归档'}),
    E('mgmt_review_action', '评审行动项', M, [
        R('review', '管理评审', 'mgmt_review', req=True), I('seq', '序号'), S('item', '行动项', req=True), S('owner', '责任人'), D('due', '完成期限'),
        EN('status', '状态', {'open': '进行中', 'done': '已完成', 'cancelled': '取消'}, default='open'), T('result', '完成情况')],
      order='seq', menu=False, actions={'done': '完成'}),

    # ───────────────── 指标 / 目标 / 成本 / 记分卡 ─────────────────
    E('quality_metric', '质量指标库', M, [
        CODE('指标代码'), NAME('指标名称'), S('unit', '单位'),
        EN('mtype', '类型 / 扣分方式', {'ratio': '比率型', 'count': '计数型', 'ppm': 'PPM', 'score': '得分型', 'amount': '金额'}, default='ratio'),
        EN('direction', '方向', {'higher': '越高越好', 'lower': '越低越好'}, default='higher'),
        EN('source', '数据来源', {'qms': 'QMS 内部计算', 'portal': '客户门户 / 月报录入', 'manual': '手工录入'}, default='qms'),
        EN('calc', '计算口径', CALCS, hint='数据来源是 QMS 内部计算时选'), S('formula', '口径公式'), S('num_src', '分子来源', list=False), S('den_src', '分母来源', list=False),
        S('owner', '口径负责人'), EN('status', '状态', ON, default='active')], order='code'),
    E('quality_objective', '质量目标', M, [
        CODE('目标编号'), S('title', '质量目标', req=True, search=True), R('metric', 'KPI指标', 'quality_metric', req=True), S('formula', '计算公式（分子 / 分母）', ro=True),
        S('num_src', '分子来源', ro=True, list=False), S('den_src', '分母来源', ro=True, list=False), N('target', '目标值', req=True), N('current', '当前值', ro=True),
        N('attain', '达成率 %', ro=True), S('owner', '负责人'), EN('freq', '评审频率', {'monthly': '每月', 'quarterly': '每季', 'yearly': '每年'}, default='monthly'),
        I('days', '统计天数', default=30, list=False), I('year', '年度', list=False), R('parent', '上级目标', 'quality_objective', list=False),
        EN('status', '状态', {'pending': '待计算', 'met': '达标', 'watch': '需关注', 'missed': '未达标'}, default='pending', ro=True), T('improve', '改善行动'),
        DT('computed_at', '计算时间', ro=True, list=False)], order='code', actions={'compute': '计算当前值'}),
    E('copq_entry', '质量成本', M, [
        CODE('单号', auto='QC{d}{n:03}'), S('period', '期间', hint='YYYY-MM'), D('date', '日期'),
        EN('category', '分类', {'prevention': '预防', 'appraisal': '鉴定', 'internal': '内部失败', 'external': '外部失败'}, default='internal'),
        S('item', '费用类别', req=True, hint='如 报废、返工、校准、保修索赔'), N('amount', '金额 元', req=True), R('material', '物料', 'material', list=False),
        S('ref', '来源单据', search=True), EN('source', '来源', {'manual': '手工', 'auto': '自动归集'}, default='manual', ro=True), S('remark', '备注', list=False)],
      order='-date'),
    E('scorecard_template', '记分卡模板', M, [
        CODE('模板编号'), R('customer', '客户', 'customer'), EN('period', '周期', {'monthly': '月', 'quarterly': '季', 'yearly': '年'}, default='monthly'),
        J('metrics', '指标 · 权重 · 目标线', hint='[{"metric": "CUST_PPM", "weight": 40, "target": 50}]'), I('n_metrics', '指标数', ro=True, default=0),
        N('weight_sum', '权重合计', ro=True), J('grades', '等级线', hint='[{"grade": "A", "min": 90}, {"grade": "B", "min": 75}]'), S('grades_text', '等级线说明', ro=True),
        S('drop_action', '掉级动作', hint='如 降 B 级发起 8D 并上报客户'), EN('status', '状态', ON, default='active')],
      order='code', actions={'check': '权重校验'}),
    E('customer_score', '客户评分', M, [
        CODE('评分编号', auto='CS{d}{n:03}'), R('customer', '客户', 'customer', req=True), S('period', '周期', req=True, hint='如 2026-10 或 2026Q3'),
        R('template', '模板', 'scorecard_template', req=True), S('freq', '评分频次', ro=True), I('n_metrics', '指标数', ro=True, default=0),
        I('n_miss', '未达标', ro=True, default=0), N('complete', '数据完整度 %', ro=True), N('total', '加权总分', ro=True), S('grade', '等级', ro=True),
        S('drop', '掉级动作', ro=True), EN('status', '状态', {'draft': '录入中', 'done': '已计算'}, default='draft', ro=True)],
      children=[('customer_score_line', 'score')], actions={'fill': '按模板取数', 'compute': '计算总分'}),
    E('customer_score_line', '评分明细', M, [
        R('score', '客户评分', 'customer_score', req=True), S('metric', '指标代码'), S('name', '指标'), N('value', '实际值'), N('target', '目标'), N('weight', '权重'),
        EN('direction', '方向', {'higher': '越高越好', 'lower': '越低越好'}, default='higher'), N('points', '得分', ro=True), B('met', '达标', ro=True)], menu=False),

    # ───────────────── 检验计划 / 业务组 / 预警 / 测量触发 / 录入位置 ─────────────────
    E('insp_group', '检验业务组', M, [
        CODE('业务组编码'), NAME('业务组'), EN('gtype', '类型', {'IQC': 'IQC组', 'IPQC': 'IPQC组', 'FQC': 'FQC组', 'OQC': 'OQC组', 'LAB': '实验室'}, default='IQC'),
        R('leader', '负责人', 'employee'), I('n_members', '成员数', ro=True, default=0), S('scope', '职责范围', hint='检验类型，逗号分隔，如 IQC,RQC'),
        EN('rule', '自动分配规则', {'least': '最少待办优先', 'round': '轮流分派', 'leader': '全部给负责人', 'none': '不自动分派'}, default='least'),
        I('cursor', '轮流指针', ro=True, default=0, list=False), EN('status', '状态', ON, default='active')],
      order='code', children=[('insp_group_member', 'group')]),
    E('insp_group_member', '业务组成员', M, [
        R('group', '业务组', 'insp_group', req=True), R('employee', '成员', 'employee', req=True), B('active', '在岗', default=True), I('load', '待办数', ro=True, default=0)],
      menu=False),
    E('insp_plan', '检验计划', M, [
        CODE('计划编号'), NAME('计划名称'), R('template', '关联方案', 'insp_template', req=True),
        EN('trigger', '触发类型', {'event': '事件触发', 'timed': '定时', 'timed_cond': '定时+条件'}, default='timed'), EN('event', '触发事件', PLAN_EVENTS, list=False),
        N('every_h', '执行周期 h', default=2), EN('dispatch', '派单方式', {'group': '按业务组自动派', 'fixed': '指定人', 'claim': '领检（抢单）'}, default='group'),
        R('group', '业务组', 'insp_group', list=False), R('inspector', '指定检验员', 'employee', list=False), S('coverage', '覆盖范围', ro=True),
        R('line', '产线', 'line', list=False), R('process', '工序', 'process', list=False), R('material', '物料', 'material', list=False),
        S('condition', '条件', list=False, hint='定时+条件：running = 产线有在制工单才生成'), I('sla_h', 'SLA h', default=4, list=False),
        EN('priority', '优先级', PRIO, default='normal', list=False), DT('last_run', '最近触发', ro=True), DT('next_run', '下次触发', ro=True), I('runs', '累计任务', ro=True, default=0),
        EN('status', '状态', {'active': '启用', 'paused': '暂停'}, default='active', ro=True)],
      order='code', actions={'run_now': '立即生成任务', 'pause': '暂停', 'resume': '恢复'}),
    E('qms_alert_rule', '预警规则', M, [
        CODE('规则编码'), NAME('规则名称'), EN('metric', '监控指标', CALCS, req=True), EN('op', '比较', {'gt': '大于', 'ge': '大于等于', 'lt': '小于', 'le': '小于等于'}, default='gt'),
        N('threshold', '预警值', req=True), I('days', '统计天数', default=7), S('cond_text', '触发条件', ro=True), S('notify', '通知对象', default='qc', hint='角色或账号，逗号分隔'),
        EN('channel', '通知方式', CHANNEL, default='inbox'), S('webhook', 'Webhook 地址', list=False), N('escalate_h', '升级时限 h', default=24),
        S('escalate_to', '升级给', default='manager', list=False), N('value', '当前值', ro=True),
        EN('state', '当前状态', {'ok': '正常', 'alert': '预警中', 'escalated': '已升级'}, default='ok', ro=True), DT('fired_at', '触发时间', ro=True, list=False),
        I('fires', '触发次数', ro=True, default=0, list=False), EN('status', '状态', ON, default='active')],
      order='code', actions={'evaluate': '立即评估'}),
    E('measure_trigger', '测量触发规则', M, [
        CODE('规则编号'), NAME('规则名称'), EN('event', '触发事件', MT_EVENTS, default='wo_release'), S('src', '事件来源', ro=True),
        R('process', '工序', 'process', list=False), R('equipment', '设备', 'equipment', list=False), R('material', '产品', 'material', list=False), S('scope_text', '作用范围', ro=True),
        EN('action', '执行动作', {'insp': '建检验任务', 'fai': '发起首检', 'notify': '只通知'}, default='insp'), R('template', '检验模板', 'insp_template', list=False),
        I('every_n', '每 N 件', list=False, hint='触发事件 = 每 N 件时用'), S('notify', '通知', list=False, hint='角色或账号'),
        I('today', '今日触发', ro=True, default=0), N('success', '成功率 %', ro=True), I('total', '累计触发', ro=True, default=0, list=False),
        I('fails', '失败次数', ro=True, default=0, list=False), S('day', '统计日', ro=True, list=False), EN('status', '状态', ON, default='active')],
      order='code', actions={'test': '模拟触发'}),
    E('measure_trigger_log', '测量触发日志', M, [
        R('rule', '规则', 'measure_trigger'), DT('t', '时间'), S('event', '事件'), S('ref', '事件对象'), B('ok', '成功'), S('result', '结果'), S('target', '生成单据')],
      internal=True, menu=False, order='-id'),
    E('qms_entry_point', '录入位置', M, [
        CODE('开关编码'), S('entity', '业务对象', req=True, hint='实体名，如 insp_record'), S('entity_label', '对象名称', ro=True),
        EN('location', '录入位置', {'qms': 'QMS 录入', 'biz': '业务端录入'}, default='qms'), S('behavior', '本应用表现', ro=True),
        S('maintain', '维护位置', hint='如 WMS 收货、MES 工位终端'), S('ops', '受控操作', default='create,update', list=False)],
      order='code', actions={'toggle': '切换录入位置'}),

    # ───────────────── 应用设置：4M / NPI / PPAP / 记录控制 ─────────────────
    E('change_type_4m', '4M 变更类型', M, [
        CODE('规则编号'), EN('category', '类别', {'man': '人 Man', 'machine': '机 Machine', 'material': '料 Material', 'method': '法 Method', 'measure': '测 Measurement',
                                                  'env': '环 Environment'}, default='method'),
        S('subclass', '变更子类', req=True, search=True), EN('risk', '风险', LEVEL3, default='medium'),
        EN('fai', '首件要求', {'yes': '是', 'no': '否', 'safety': '安全特性件时'}, default='yes'), B('tighten', '加严'), I('tighten_lots', '加严批数', default=3, list=False),
        B('trace', '追溯标记'), B('notify_customer', '客户通知'), B('to_ecr', '转 ECR'), S('linkage', '联动 / 前置'), EN('status', '状态', ON, default='active')],
      order='code'),
    E('npi_stage', 'NPI 阶段', M, [
        CODE('阶段编号'), NAME('阶段名称'),
        EN('phase', 'APQP 阶段', {'p1': '1 计划和确定项目', 'p2': '2 产品设计和开发', 'p3': '3 过程设计和开发', 'p4': '4 产品和过程确认', 'p5': '5 反馈、评定和纠正措施'}),
        S('function', '主导职能'), S('dept', '责任部门'), T('inputs', '关键输入'), T('outputs', '关键输出'), S('gate', 'Gate 节点'), I('days', '典型时长 天'),
        T('criteria', '通过准则'), I('seq', '排序', default=10, list=False), EN('status', '状态', ON, default='active')], order='seq'),
    E('ppap_level_cfg', 'PPAP 等级', M, [
        EN('level', '等级', {'1': '1', '2': '2', '3': '3', '4': '4', '5': '5'}, req=True), NAME('等级名称'), S('scenario', '适用场景'), T('content', '提交内容'),
        S('sample', '样件要求'), S('retention', '留档要求'), S('review', '复审规则'), S('std_version', '标准版本', default='AIAG PPAP 第 4 版'),
        J('reqs', '要素提交要求', hint='{"E01": "S", "E02": "R", ...}（S 提交 / R 保存备查 / NA 不适用）'), EN('status', '状态', ON, default='active')], order='level'),
    E('record_class', '记录控制', M, [
        CODE('编码'), S('name', '记录类别', req=True, search=True), EN('carrier', '载体', {'paper': '纸质', 'electronic': '电子', 'both': '纸质 + 电子'}, default='electronic'),
        I('years', '保存期限 年', default=3), EN('start', '起算点', {'create': '形成日', 'close': '关闭日', 'eol': '产品停产'}, default='create', list=False),
        S('location', '存储位置'), S('dept', '责任部门'), S('retrieval', '检索方式'),
        EN('destroy', '销毁方式', {'shred': '粉碎', 'delete': '系统删除', 'archive': '转档案室', 'return': '退客户'}, default='shred'),
        S('entity', '对应系统记录', list=False, hint='实体名，如 insp_record（扫描到期记录用）'), I('due_n', '到期记录数', ro=True, default=0),
        DT('scanned_at', '最近扫描', ro=True, list=False)], order='code', actions={'scan': '扫描到期记录'}),

    # ───────────────── 培训 ─────────────────
    E('training_request', '培训申请', M, [
        CODE('申请编号', auto='TR{d}{n:03}'), S('dept', '申请部门'), S('supervisor', '直接主管'),
        EN('need', '需求类型', {'new_post': '新岗位', 'skill_gap': '技能缺口', 'nc': '质量问题', 'regulation': '法规 / 体系', 'customer': '客户要求', 'refresh': '到期复训'},
           default='skill_gap'),
        S('reason', '触发原因', req=True), S('post', '目标岗位'), R('employee', '涉及员工', 'employee', list=False), R('process', '对应工序', 'process', list=False),
        D('expect', '期望完成'), S('coop', 'HR/ISO/EHS协同'), R('plan', '培训计划', 'training_plan', ro=True, list=False),
        EN('status', '审批状态', {'draft': '草稿', 'confirming': '课长确认中', 'approved': '已批准', 'planned': '已转计划', 'rejected': '已驳回'}, default='draft', ro=True)],
      actions={'submit': '提交', 'approve': '批准', 'reject': '驳回', 'to_plan': '转培训计划'}),
    E('training_plan', '培训计划', M, [
        CODE('计划编号', auto='TP{d}{n:03}'), S('topic', '培训主题', req=True, search=True),
        EN('ttype', '培训类型', {'induction': '入职', 'skill': '技能', 'qual': '资质', 'system': '体系', 'safety': '安全 / EHS', 'refresh': '复训'}, default='skill'),
        S('standard', '依据标准'), S('post', '对象岗位'), R('process', '对应工序', 'process', list=False), S('trainer', '讲师/资质'), D('plan_date', '计划日期'),
        N('hours', '时长 h', default=2), EN('assess', '考核方式', {'exam': '笔试', 'practice': '实操', 'observe': '现场观察', 'none': '不考核'}, default='exam'),
        I('retrain_months', '复训周期 月', default=12), R('request', '来源申请', 'training_request', ro=True, list=False), I('n_trainees', '学员数', ro=True, default=0, list=False),
        EN('status', '状态', {'planned': '已计划', 'ongoing': '进行中', 'done': '已完成'}, default='planned', ro=True)],
      children=[('training_record', 'plan')], actions={'start': '开始培训', 'finish': '完成培训'}),
    E('training_record', '培训记录', M, [
        CODE('记录编号', auto='TX{d}{n:04}'), R('plan', '计划编号', 'training_plan', req=True), S('topic', '培训主题', ro=True), R('employee', '学员', 'employee', req=True),
        S('post', '岗位'), B('signed', '签到'), N('hours', '实际时长 h'), N('score', '成绩'),
        EN('report', '课后报告', {'none': '未提交', 'submitted': '已提交', 'na': '不要求'}, default='none'), S('cert_no', '证书'), B('written', '能力回写', ro=True),
        EN('status', '状态', {'open': '进行中', 'archived': '已归档'}, default='open', ro=True)],
      actions={'writeback': '能力回写'}),
    E('training_eval', '培训后评价', M, [
        CODE('评价编号', auto='TE{d}{n:03}'), R('record', '培训记录', 'training_record', req=True), R('employee', '学员', 'employee', ro=True), S('post', '岗位', ro=True),
        N('theory', '理论'), N('practice', '实操'), EN('sop', 'SOP遵守', {'ok': '符合', 'observe': '需观察', 'ng': '不符合'}, default='ok'), S('observation', '主管观察'),
        EN('allow', '是否准许上岗', {'yes': '准许', 'conditional': '有条件', 'no': '否'}, default='yes'), B('retrain', '再培训'),
        R('retrain_req', '复训申请', 'training_request', ro=True, list=False), EN('status', '关闭状态', {'tracking': '跟踪中', 'closed': '已关闭'}, default='tracking', ro=True)],
      actions={'close': '关闭评价'}),

    # ───────────────── 过程控制 ─────────────────
    E('capability_study', '过程能力', M, [
        CODE('研究编号', auto='CPK{d}{n:02}'), R('product', '产品', 'material'), R('process', '工序', 'process'), S('char', '特性', req=True, hint='特性代码，如 BORE_DIA'),
        EN('stype', '研究类型', {'initial': '初始过程研究', 'ongoing': '持续能力', 'short': '短期 Ppk'}, default='initial'), I('n', '样本量', ro=True),
        I('sub', '子组大小', default=5, list=False), D('from_date', '数据期间起', list=False), D('to_date', '数据期间止', list=False), N('lsl', '下限', list=False), N('usl', '上限', list=False),
        N('cp', 'Cp', ro=True), N('cpk', 'Cpk', ro=True), N('pp', 'Pp', ro=True), N('ppk', 'Ppk', ro=True),
        EN('conclusion', '结论', {'sufficient': '能力充分', 'acceptable': '能力可接受', 'insufficient': '能力不足', 'nodata': '数据不足'}, ro=True),
        EN('status', '状态', {'draft': '草稿', 'review': '审批中', 'approved': '已批准', 'improving': '改善中'}, default='draft', ro=True),
        J('result', '计算结果', ro=True), S('approved_by', '批准人', ro=True, list=False)],
      actions={'calc': '计算', 'submit': '提交审批', 'approve': '批准', 'improve': '转改善'}),
    E('poka_yoke', '防错管理', M, [
        CODE('装置编号'), NAME('装置名称'), R('workstation', '工作站', 'workstation'), R('process', '工序', 'process'),
        EN('ptype', '防错类型', {'physical': '有形防错(治具)', 'warning': '警告防错(灯光+蜂鸣)', 'control': '控制防错(光栅/限位)', 'sensor': '传感检测', 'software': '系统防错'},
           default='physical'),
        S('failure_mode', '预防失效模式'), R('pfmea_row', 'PFMEA 条目', 'pfmea_row', list=False),
        EN('freq', '点检频次', {'shift': '每班', 'day': '每天', 'week': '每周', 'month': '每月'}, default='shift'), DT('last_check', '最近点检', ro=True),
        DT('next_check', '下次点检', ro=True, list=False), S('owner', '责任人'),
        EN('status', '状态', {'active': '生效', 'maint': '维护中', 'failed': '失效', 'overdue': '点检超期'}, default='active', ro=True), T('check_method', '点检方法')],
      children=[('poka_check', 'device')], actions={'check': '点检', 'restore': '修复恢复'}),
    E('poka_check', '防错点检记录', M, [
        R('device', '防错装置', 'poka_yoke', req=True), DT('time', '时间'), EN('result', '结果', {'ok': '有效', 'ng': '失效'}, default='ok'), S('by', '点检人'), S('note', '说明')],
      menu=False, order='-time'),

    # ───────────────── 变更与风险 ─────────────────
    E('contingency_plan', '应急计划', M, [
        CODE('预案编号'), EN('stype', '场景类型', {'equipment': '关键设备故障', 'supply': '外供中断', 'disaster': '自然灾害 / 火灾', 'utility': '公用设施中断', 'people': '人员短缺',
                                                  'it': '网络攻击 / IT 宕机', 'quality': '质量事件', 'logistics': '物流中断'}, default='equipment'),
        S('scenario', '场景', req=True, search=True), S('trigger', '触发条件'), T('alternative', '替代方案'), S('notify', '客户通知'), EN('risk', '风险等级', LEVEL4, default='medium'),
        D('last_drill', '最近演练', ro=True), EN('last_result', '演练结论', {'pass': '有效', 'partial': '部分有效', 'fail': '无效'}, ro=True), D('next_drill', '下次演练'),
        I('drill_months', '演练周期 月', default=12, list=False), D('review_date', '年度评审'), S('owner', '负责人'),
        EN('status', '状态', {'active': '有效', 'drilling': '演练中', 'review': '待评审', 'obsolete': '作废'}, default='active', ro=True)],
      children=[('contingency_drill', 'plan')], actions={'start_drill': '开始演练', 'review': '年度评审通过', 'obsolete': '作废'}),
    E('contingency_drill', '演练记录', M, [
        R('plan', '应急计划', 'contingency_plan', req=True), D('date', '演练日期', req=True), S('participants', '参加人员'),
        EN('result', '结论', {'pass': '有效', 'partial': '部分有效', 'fail': '无效'}, default='pass'), T('findings', '发现问题'), T('actions', '改进措施'), S('by', '记录人')],
      menu=False, order='-date'),
    E('risk_item', '风险管理', M, [
        CODE('风险编号', auto='RK{d}{n:03}'), S('title', '风险描述', req=True, search=True),
        EN('category', '类别', {'supply': '供应链', 'equipment': '设备', 'people': '人员', 'compliance': '合规', 'quality': '质量', 'it': '信息安全', 'env': '环境', 'finance': '财务'},
           default='quality'),
        I('likelihood', '可能性', default=3, hint='1–5'), I('impact', '影响', default=3, hint='1–5'), I('score', '风险值', ro=True), EN('level', '风险等级', LEVEL4, ro=True),
        T('mitigation', '缓解措施'), S('owner', '责任人'), D('review_date', '复评日期'), I('likelihood2', '措施后可能性', list=False), I('impact2', '措施后影响', list=False),
        I('score2', '残余风险值', ro=True, list=False),
        EN('status', '状态', {'identified': '已识别', 'mitigating': '缓解中', 'monitoring': '监控中', 'mitigated': '已缓解', 'closed': '已关闭'}, default='identified'),
        R('contingency', '应急计划', 'contingency_plan', list=False), B('ai_generated', 'AI 起草', ro=True, list=False)],
      actions={'ai_draft': 'AI 起草风险描述与措施'}),

    # ───────────────── 安全与追溯 ─────────────────
    E('product_safety', '产品安全', M, [
        CODE('特性编号'), R('product', '产品', 'material', req=True), S('description', '安全特性描述', req=True), S('spec', '规格要求'), S('control', '控制方法'),
        S('insp', '检验方式'), R('pfmea_row', 'FMEA关联', 'pfmea_row', list=False), S('fmea_ref', 'FMEA关联', ro=True), R('cp_item', '控制计划项', 'cp_item', list=False),
        S('char', '特性代码', list=False), DT('last_check', '最近检测', ro=True), EN('last_result', '检测结果', {'OK': '合格', 'NG': '不合格'}, ro=True, list=False),
        S('psr', '产品安全代表'), R('contingency', '应急计划', 'contingency_plan', list=False),
        EN('status', '状态', {'controlled': '受控', 'pending': '待验证', 'risk': '风险'}, default='pending', ro=True)],
      order='code', actions={'refresh': '刷新检测结果'}),
    E('recall_event', '召回管理', M, [
        CODE('事件编号', auto='RC{d}{n:03}'), EN('etype', '事件类型', {'recall': '召回', 'complaint': '投诉', 'field': '市场失效', 'regulatory': '监管通报', 'drill': '召回演练'},
                                                       default='recall'),
        S('title', '事件描述', req=True, search=True), R('complaint', '客户投诉', 'complaint', list=False), R('material', '产品', 'material', list=False),
        S('lots', '批次/炉次', list=False), T('sns', '零件码'), S('scope', '影响范围', ro=True), J('impact', '影响分析', ro=True), D('event_date', '发生日期'),
        S('dept', '责任部门'), EN('severity', '严重度', {'critical': '严重', 'major': '中', 'minor': '轻'}, default='major'), I('holds', '冻结单数', ro=True, default=0, list=False),
        S('authority', '监管 / 客户通报', list=False),
        EN('status', '状态', {'open': '已登记', 'analyzing': '分析中', 'containing': '遏制中', 'closed': '已关闭'}, default='open', ro=True), T('actions', '处理措施')],
      actions={'analyze': '影响分析', 'contain': '冻结在库', 'notify': '通知相关人', 'close': '关闭'}),
    E('reg_compliance', '法规符合性', M, [
        CODE('记录编号', auto='RG{d}{n:03}'), EN('level', '要求层级', {'law': '法律法规', 'customer': '客户要求', 'internal': '企业标准'}, default='customer'),
        R('material', '零件号/材料', 'material'), S('vendor', '厂商'),
        EN('regulation', '法规', {'reach': 'REACH SVHC', 'rohs': 'RoHS 2.0', 'rohs_pops': 'RoHS + POPs', 'elv': 'ELV', 'cmrt': 'CMRT 冲突矿产', 'pops': 'POPs',
                                  'vn_law': '越南法规', 'other': '其他'}, default='rohs'),
        S('reg_detail', '法规版本', list=False, hint='如 SVHC 235 项'), S('lab', '检测机构'), S('report_no', '报告编号'), D('test_date', '测试日'), D('expiry', '到期日'),
        EN('result', '符合性', {'pass': '符合', 'partial': '部分符合', 'fail': '不符合'}, default='pass', list=False),
        EN('status', '状态', {'valid': '有效', 'expiring': '临近到期', 'expired': '已过期', 'partial': '部分符合', 'fail': '不符合'}, default='valid', ro=True),
        R('ctrl_doc', '报告文件', 'ctrl_doc', list=False), S('remark', '备注', list=False)]),
    E('csr_doc', 'CSR 文件', M, [
        CODE('编号'), R('customer', '客户', 'customer'), S('customer_name', '客户名称', hint='和 CSR 条目里的"客户"一致'), S('title', 'CSR文件', req=True, search=True),
        S('version', '版本'), I('n_clauses', '条款数', ro=True, default=0), I('n_pending', '待处理条款', ro=True, default=0), I('n_parts', '适用零件数'),
        D('effective', '生效日期'), D('review', '复核日期'), S('owner', '责任人'),
        EN('status', '状态', {'active': '有效', 'review': '复核中', 'obsolete': '作废'}, default='active')],
      order='code', children=[('csr', 'csr_doc')], actions={'recount': '统计条款'}),
    E('supplier_perf', '供应商绩效', M, [
        S('period', '评分周期', req=True, search=True, hint='如 2026-10 或 2026Q3'), R('supplier', '供应商', 'supplier', req=True), N('pass_rate', '来料合格率 %', ro=True),
        I('ppm', 'PPM', ro=True), N('otd', '交付达成 %', ro=True), S('resp_text', '响应时效', ro=True), S('scar_text', 'SCAR关闭', ro=True), N('total', '总分', ro=True),
        EN('grade', '等级', GRADE, ro=True), N('resp_days', '平均响应 天', ro=True, list=False), I('scar_open', 'SCAR 未关', ro=True, default=0, list=False),
        J('detail', '计算明细', ro=True), EN('status', '状态', {'draft': '待计算', 'done': '已计算'}, default='draft', ro=True)],
      order='-id', actions={'compute': '计算'}),
]

# ───────────────── 二期：样品 / 实验室 / 客户满意度（迁移 v0711） ─────────────────
ENTITIES_QMS2 = [
    E('sample_type', '样品类型', M, [
        CODE('类型代码'), NAME('类型名称'), I('review_months', '周期复审 月', default=12, hint='0 = 不复审'), I('keep_years', '保存年限', default=3),
        EN('start', '起算点', {'receive': '入库日', 'approve': '批准日', 'ship': '出货日', 'produce': '生产日'}, default='receive'),
        EN('dispose', '到期处置', {'destroy': '销毁', 'return': '退还客户', 'extend': '复审续用', 'archive': '转档'}, default='destroy'),
        S('basis', '依据'), EN('status', '状态', ON, default='active')], order='code'),
    E('retained_sample', '样品管理', M, [
        CODE('样品编号', auto='YP{d}{n:03}'), S('name', '样品名称', req=True, search=True), R('stype', '类型', 'sample_type', req=True), R('material', '关联物料', 'material'),
        S('lot', '批号'), S('location', '存放位置'), I('keep_years', '保存年限', ro=True), S('start_point', '起算点', ro=True, list=False), D('start_date', '起算日'),
        D('expiry', '到期日', ro=True), I('keep_left', '保存剩余 天', ro=True), S('dispose', '到期处置', ro=True, list=False), I('review_months', '复审周期 月', ro=True, list=False),
        D('next_review', '下次复审', ro=True), I('review_left', '复审剩余 天', ro=True), D('last_review', '上次复审', ro=True, list=False),
        EN('review_result', '复审结论', {'ok': '可继续使用', 'renew': '需重新封样', 'dispose': '处置'}, ro=True, list=False),
        EN('status', '状态', {'stored': '在库', 'review_due': '待复审', 'expired': '已超期', 'disposed': '已处置'}, default='stored', ro=True)],
      actions={'review': '复审', 'dispose': '处置'}),
    E('lab_capability', '检测能力', M, [
        CODE('能力编号'), S('item', '检测项目', req=True, search=True), R('method', '检测方法', 'insp_method'), S('standard', '标准'), S('equipment', '设备'),
        S('range', '测量范围'), B('accredited', 'CNAS 认可'), EN('status', '状态', ON, default='active')], order='code'),
    E('lab_qual', '实验室资质', M, [
        CODE('证书编号'), EN('qtype', '资质类型', {'cnas': 'CNAS / ISO 17025', 'cma': 'CMA', 'customer': '客户认可', 'internal': '内部实验室'}, default='internal'),
        S('issuer', '发证机构'), S('scope', '认可范围'), D('expiry', '有效期至'),
        EN('status', '状态', {'valid': '有效', 'expiring': '即将到期', 'expired': '已过期'}, default='valid', ro=True)], order='code'),
    E('lab_test', '实验室', M, [
        CODE('报告编号', auto='LAB{d}{n:03}'), S('sample', '样品名称', req=True, search=True), R('material', '物料', 'material', list=False), S('lot', '批号', list=False),
        S('items', '检测项目', req=True), R('capability', '检测能力', 'lab_capability', list=False), S('dept', '委托部门'), S('tester', '检测员'), D('sent', '送检日期'),
        D('reported', '出报日期'), EN('conclusion', '结论', {'pending': '检测中', 'OK': '合格', 'NG': '不合格'}, default='pending', ro=True), T('data', '检测数据'),
        R('ncr', '不合格品', 'ncr', ro=True, list=False),
        EN('status', '状态', {'requested': '已委托', 'testing': '检测中', 'reported': '已出报告'}, default='requested', ro=True)],
      actions={'receive': '接样', 'report_ok': '出报告：合格', 'report_ng': '出报告：不合格'}),
    E('satisfaction_survey', '客户满意度', M, [
        CODE('调研编号', auto='MY{d}{n:03}'), R('customer', '客户', 'customer', req=True), S('period', '调研期间', hint='如 2026H2'), N('quality', '产品质量'),
        N('delivery', '交付及时'), N('service', '服务响应'), N('overall', '综合评分', ro=True), D('survey_date', '调研日期'), I('complaints', '期间客诉', ro=True, default=0, list=False),
        T('comments', '客户意见'), T('summary', '分析摘要', ro=True),
        EN('status', '状态', {'sent': '已发出', 'returned': '已回收', 'analyzed': '已分析'}, default='sent', ro=True)],
      actions={'record': '回收评分', 'analyze': 'AI 分析摘要'}),
]

# 给已有实体补的字段（迁移 v0710 按这张表 add_column）
EXT = {
    'insp_template': [S('version', _tr('版本'), default='V1'), EN('status', _tr('状态'), {'draft': '草稿', 'active': '生效', 'obsolete': '作废'}, default='active'),
                      I('n_items', _tr('检测项数'), ro=True, default=0), R('insp_type', _tr('检验类型'), 'insp_type'), R('sampling_plan', _tr('抽样方案'), 'sampling_plan'),
                      R('basis', _tr('检验依据'), 'insp_basis', list=False)],
    'insp_item': [R('method_ref', _tr('检验方法'), 'insp_method', list=False), R('basis', _tr('检验依据'), 'insp_basis', list=False),
                  EN('char_class', _tr('特性等级'), CHAR_CLASS, list=False)],
    'insp_record': [R('plan', _tr('来源计划'), 'insp_plan', list=False), S('source_doc', _tr('来源单据'), list=False), EN('priority', _tr('优先级'), PRIO, default='normal', list=False),
                    DT('sla_due', _tr('SLA'), list=False),
                    EN('task', _tr('任务状态'), {'todo': '待检', 'claimed': '已领检', 'done': '已完成', 'skipped': '跳检放行'}, list=False),
                    R('group', _tr('业务组'), 'insp_group', list=False), R('sampling_plan', _tr('抽样方案'), 'sampling_plan', list=False),
                    EN('severity', _tr('宽严档'), SEVERITY, list=False), S('sample_code', _tr('样本量字码'), list=False), I('lot_qty', _tr('批量'), list=False),
                    I('ac', _tr('Ac'), list=False), I('re', _tr('Re'), list=False), B('switched', _tr('已计入转档'), ro=True, list=False),
                    R('trigger', _tr('测量触发'), 'measure_trigger', ro=True, list=False)],
    'ncr': [R('cause', _tr('缺陷原因'), 'defect_cause', list=False), R('category', _tr('问题分类'), 'issue_category', list=False),
            R('sev_rule', _tr('严重度等级'), 'severity_rule', ro=True, list=False), R('disposal', _tr('处理方式'), 'disposal_method', list=False),
            R('concession', _tr('让步单'), 'concession_req', ro=True, list=False), B('copq_posted', _tr('已计质量成本'), ro=True, list=False)],
    'defect_code': [R('effect', _tr('缺陷后果'), 'defect_effect', list=False), R('issue_category', _tr('问题分类'), 'issue_category', list=False)],
    'report_8d': [EN('source', _tr('来源'), {'complaint': '客诉', 'ncr': 'NCR', 'spc': 'SPC', 'audit': '质量审核', 'ipqc': 'IPQC', 'iqc': 'IQC', 'supplier': '供应商',
                                            'warranty': '保修'}),
                  S('source_ref', _tr('关联问题')), EN('method', _tr('方法'), {'8d': '8D', '5why': '5Why', 'a3': 'A3', 'pdca': 'PDCA', 'dmaic': 'DMAIC'}, default='8d'),
                  EN('party', _tr('责任方'), {'internal': '厂内', 'supplier': '供应商'}, default='internal'), S('owner', _tr('负责人')), S('report_no', _tr('报告号'), list=False),
                  EN('stage', _tr('当前阶段'), D_STAGE, ro=True), D('due', _tr('截止日期')), D('d3_due', _tr('D3 截止'), ro=True, list=False),
                  D('d4_due', _tr('D4 截止'), ro=True, list=False), D('d7_due', _tr('D7 截止'), ro=True, list=False), D('d8_due', _tr('D8 截止'), ro=True, list=False),
                  R('timing_rule', _tr('时限规则'), 'qms_timing_rule', ro=True, list=False),
                  EN('effect', _tr('有效性'), {'pending': '待验证', 'effective': '有效', 'ineffective': '无效'}, default='pending', ro=True),
                  DT('verified_at', _tr('验证时间'), ro=True, list=False), S('verified_by', _tr('验证人'), ro=True, list=False)],
    'scar': [EN('severity', _tr('严重度'), {'critical': '严重', 'major': '重大', 'minor': '一般'}, default='major'), EN('stage', _tr('当前阶段'), D_STAGE),
             EN('source_type', _tr('问题来源'), {'iqc': '来料检验', 'ncr': '不合格品', 'complaint': '客诉', 'audit': '质量审核', 'warranty': '保修'}, default='iqc'),
             S('source_ref', _tr('来源单号')), DT('responded_at', _tr('回复时间'), ro=True, list=False), S('verified_by', _tr('验证人'), ro=True, list=False),
             DT('closed_at', _tr('关闭时间'), ro=True, list=False)],
    'ecn': [EN('change_mode', _tr('变更方式'), {'normal': '常规', 'urgent': '紧急', 'temporary': '临时偏离'}, default='normal'),
            EN('source', _tr('变更来源'), {'internal': '厂内', 'customer': '客户', 'supplier': '供应商', 'regulation': '法规'}, default='internal'),
            S('affected', _tr('受影响对象')), EN('priority', _tr('优先级'), PRIO, default='normal'),
            EN('scope', _tr('变更范围'), {'plant': '厂内', 'customer': '客户', 'supplier': '供应商'}, default='plant'),
            EN('impact_level', _tr('影响评估'), {'low': '低影响', 'medium': '中影响', 'high': '高影响'}),
            EN('resubmit', _tr('重提交要求'), {'none': '无', 'l1': 'Level 1', 'l2': 'Level 2', 'l3': 'Level 3', 'waived': '豁免'}, default='none'),
            S('dept', _tr('责任部门')), S('owner', _tr('责任人')), R('change_4m', _tr('4M 变更'), 'change_4m', list=False)],
    'lpa_audit': [D('plan_date', _tr('计划日期')), N('score', _tr('得分 %'), ro=True)],
    'pfmea': [EN('fmea_type', _tr('类型'), {'pfmea': 'PFMEA', 'dfmea': 'DFMEA'}, default='pfmea'), S('owner', _tr('负责人')), D('last_review', _tr('最近评审')),
              I('n_modes', _tr('失效模式数'), ro=True, default=0), I('n_h', _tr('高风险(H)'), ro=True, default=0), I('n_m', _tr('中风险(M)'), ro=True, default=0),
              I('n_l', _tr('低风险(L)'), ro=True, default=0)],
    'control_plan': [I('n_items', _tr('控制项数'), ro=True, default=0), I('n_spc', _tr('SPC 项数'), ro=True, default=0), S('docs', _tr('关联文件'), list=False)],
    'csr': [R('csr_doc', _tr('CSR 文件'), 'csr_doc', list=False), EN('clause_status', _tr('条款状态'), {'pending': '待处理', 'done': '已落实', 'na': '不适用'}, default='pending')],
    'skill': [EN('qual_type', _tr('资质类别'), {'none': '岗位技能', 'special': '特种作业', 'auditor': '内审员', 'inspector': '检验员', 'tester': '实验员',
                                               'core_tool': '五大工具'}, default='none'),
              S('issuer', _tr('发证机构'), list=False), S('cert_no', _tr('证书编号'), list=False), S('auth_scope', _tr('授权范围'), list=False),
              S('standards', _tr('ISO/IATF/14001'), list=False, hint=_tr('如 ISO 9001、IATF 16949')), S('core_tools', _tr('Core Tool'), list=False, hint=_tr('APQP / PPAP / FMEA / MSA / SPC')),
              EN('qual_status', _tr('证书状态'), {'valid': '有效', 'expiring': '需复训', 'expired': '过期', 'suspended': '暂停'}, ro=True)],
    'supplier': [S('main_materials', _tr('主供物料'), list=False), EN('cert', _tr('认证状态'), {'iatf': 'IATF 16949', 'iso9001': 'ISO 9001', 'iso14001': 'ISO 14001', 'none': '无认证'},
                                                                 default='none'),
                 EN('approval', _tr('认可等级'), {'approved': '正式认可', 'temporary': '临时认可', 'conditional': '限期整改', 'disqualified': '取消资格'}, default='approved'),
                 N('iqc_rate', _tr('来料合格率 %'), ro=True), N('q_score', _tr('质量绩效分'), ro=True), EN('grade', _tr('供方等级'), GRADE, ro=True),
                 S('sqe', _tr('SQE')), D('audit_due', _tr('审核到期'))],
    'change_4m': [R('ctype', _tr('变更子类'), 'change_type_4m'), B('fai_required', _tr('首件要求'), ro=True, list=False), B('tighten', _tr('加严'), ro=True, list=False),
                  B('trace_mark', _tr('追溯标记'), ro=True, list=False), R('ecn', _tr('ECN'), 'ecn', ro=True, list=False)],
}


# 新增的实体动作（已有实体）
EXT_ACTIONS = {
    'report_8d': {'verify': _tr('有效性验证'), 'apply_timing': _tr('按时限规则排期'), 'export_8d': _tr('导出 8D 报告')},
    'scar': {'respond': _tr('供应商回复'), 'verify_ok': _tr('验证通过'), 'verify_ng': _tr('验证不通过'), 'close': _tr('关闭归档')},
    'insp_record': {'claim': _tr('领检'), 'aql_judge': _tr('按 Ac/Re 判定')},
    'supplier': {'quality_refresh': _tr('刷新质量数据')},
    'pfmea': {'recount': _tr('统计风险')},
    'control_plan': {'recount': _tr('统计控制项')},
}
# 已有枚举补选项
EXT_ENUM = {('insp_template', 'itype'): {'FQC': '成品检验', 'RQC': '退料检验', 'SQC': '供应商检验', 'PQC': '过程检验'},
            ('insp_record', 'itype'): {'FQC': '成品', 'RQC': '退料', 'SQC': '供应商', 'PQC': '过程'},
            ('ncr', 'disposition'): {'downgrade': '降级使用', 'sort': '挑选'}}


def extend(entities: list):
    """把本模块的实体加进 ENTITIES，并给已有实体补字段 / 动作 / 枚举选项（只追加，不改原定义的含义）。"""
    by = {e.name: e for e in entities}
    entities.extend(ENTITIES_QMS)
    entities.extend(ENTITIES_QMS2)
    for ent, fields in EXT.items():
        have = {f.name for f in by[ent].fields}
        by[ent].fields.extend(f for f in fields if f.name not in have)
    for ent, acts in EXT_ACTIONS.items():
        for k, v in acts.items():
            by[ent].actions.setdefault(k, v)
    for (ent, fld), opts in EXT_ENUM.items():
        for f in by[ent].fields:
            if f.name == fld and f.enum is not None:
                for k, v in opts.items():
                    f.enum.setdefault(k, v)
