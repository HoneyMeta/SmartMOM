"""研发与工艺（plm）的实体：设计 BOM（EBOM，发布 → 转制造 BOM）、物料版本、特殊特性库与设计特殊特性（推到 PFMEA / DFMEA）、工艺分类、工序资源；
开模申请、模具成本、试模验收与试模问题；特性库 / 特性值、配置 BOM、产品变体（按选配生成变体物料和 BOM）；
受限物质清单、材料成分申报、物质合规校验、标准法规、认证资料；项目阶段模板、研发项目阶段 / 任务、需求管理。
并给已有的工序（工艺分类）、物料（当前版本）、项目（阶段模板 / 进度）补字段。
schema.py 在建表之前调用 extend(ENTITIES)。代码在 smartmom/plm，说明见 docs/dev/plm.md；迁移 migrations/v0820_plm.py。
"""
from .i18n import _tr  # noqa: F401
from .schema import B, CODE, D, DT, E, EN, I, J, N, NAME, R, S, T  # noqa: F401

M = '研发与工艺'
MODULES = {M: 'plm'}
ROLE_GRANTS = {'engineer': ['plm.*'], 'manager': ['plm.*'], 'qc': ['plm.plm_design_char.*', 'plm.plm_comp_check.*', 'plm.plm_declaration.*', 'plm.plm_substance.read',
                                                                  'plm.plm_cert.*', 'plm.plm_mold_trial.*', 'plm.plm_mold_issue.*', 'plm.plm_regulation.read'],
               'buyer': ['plm.plm_declaration.*', 'plm.plm_substance.read', 'plm.plm_mold_request.read', 'plm.plm_mold_cost.read'],
               'planner': ['plm.plm_ebom.read', 'plm.plm_mat_version.read', 'plm.plm_variant.read', 'plm.plm_op_resource.read']}

ST = {'active': '启用', 'disabled': '停用'}
REL = {'draft': '草稿', 'review': '审核中', 'released': '已发布', 'obsolete': '已作废'}
SPEC = {'none': '无', 'CC': 'CC 关键特性', 'SC': 'SC 重要特性', 'HI': 'HI 高影响', 'SR': 'SR 安全法规'}
RT = {'equipment': '设备', 'tooling': '模具 / 工装', 'gauge': '检具', 'tool': '刀具', 'box': '器具 / 载具', 'labor': '人员技能', 'other': '其它'}
REGS = {'rohs': 'RoHS', 'reach': 'REACH SVHC', 'elv': 'ELV 报废车辆', 'pops': 'POPs', 'tsca': 'TSCA', 'gadsl': 'GADSL', 'other': '其它'}

ENTITIES_PLM = [
    # ───────── 设计 BOM / 物料版本 ─────────
    E('plm_ebom', '设计 BOM', M, [
        CODE('EBOM 编号', auto='EB{d}{n:03}'), R('product', '产品', 'material', req=True), S('version', '版本', default='A'), N('base_qty', '基本数量', default=1),
        R('mat_version', '对应物料版本', 'plm_mat_version', list=False), R('drawing', '图纸', 'ctrl_doc', list=False), R('project', '研发项目', 'project', list=False),
        EN('status', '状态', REL, default='draft', ro=True), D('released_at', '发布日期', ro=True), S('released_by', '发布人', ro=True, list=False),
        R('mbom', '已转制造 BOM', 'mbom', ro=True), R('prev', '上一版本', 'plm_ebom', ro=True, list=False), I('lines_n', '行数', ro=True, default=0),
        T('check_note', '发布检查', ro=True), T('remark', '备注')],
      children=[('plm_ebom_line', 'ebom')], actions={'check': '发布前检查', 'release': '发布', 'to_mbom': '转制造 BOM', 'new_version': '新建版本', 'compare': '与上一版本比较',
                                                     'from_bom': '从现有 BOM 带出', 'obsolete': '作废'}),
    E('plm_ebom_line', '设计 BOM 明细', M, [
        R('ebom', '设计 BOM', 'plm_ebom', req=True), I('seq', '行号'), R('component', '子件', 'material', req=True), N('qty', '用量', req=True), S('unit', '单位'),
        S('position', '位号 / 安装位置', list=False), R('drawing', '子件图纸', 'ctrl_doc', list=False), EN('special', '特殊特性', SPEC, default='none'),
        B('phantom', '虚拟件', default=False, list=False), S('remark', '备注', list=False)], menu=False, order='seq'),
    E('plm_mat_version', '物料版本', M, [
        CODE('版本单号', auto='MV{d}{n:03}'), R('material', '物料', 'material', req=True), S('version', '版本号', req=True), EN('status', '状态', REL, default='draft', ro=True),
        D('effective', '生效日期'), R('ecn', '变更单 ECN', 'ecn', list=False), R('drawing', '图纸', 'ctrl_doc', list=False), T('change_desc', '变更说明'),
        S('released_by', '发布人', ro=True, list=False), D('released_at', '发布日期', ro=True), R('prev', '上一版本', 'plm_mat_version', ro=True, list=False)],
      order='-id', actions={'release': '发布', 'obsolete': '作废'}),

    # ───────── 特殊特性 ─────────
    E('plm_special_char', '特殊特性库', M, [
        CODE('特性代码'), NAME('名称'), EN('cls', '分类', SPEC, default='SC'), S('symbol', '图示符号'), S('customer', '客户（客户特有符号）'),
        T('definition', '判定准则'), T('control', '最低控制要求'), EN('status', '状态', ST, default='active')], order='code'),
    E('plm_design_char', '设计特殊特性', M, [
        CODE('特性编号', auto='DC{n:04}'), R('product', '产品', 'material', req=True), S('name', '特性', req=True), R('lib', '特性库', 'plm_special_char'),
        EN('cls', '特殊特性', SPEC, default='SC'), N('nominal', '名义值'), N('lo', '下限'), N('hi', '上限'), S('unit', '单位'), S('drawing_ref', '图纸位置', list=False),
        R('process', '形成工序', 'process', list=False), EN('source', '来源', {'customer': '客户指定', 'dfmea': 'DFMEA', 'regulation': '法规', 'internal': '内部'}, default='customer'),
        R('pfmea', '已推 FMEA', 'pfmea', ro=True, list=False), B('in_cp', '已进控制计划', ro=True, default=False), T('remark', '备注')],
      order='product', actions={'to_fmea': '推到 FMEA', 'sync': '核对 FMEA / 控制计划'}),

    # ───────── 工艺 ─────────
    E('plm_proc_category', '工艺分类', M, [CODE('分类编码'), NAME('分类名称'), R('parent', '上级分类', 'plm_proc_category'), S('remark', '说明'),
                                        EN('status', '状态', ST, default='active')], order='code'),
    E('plm_op_resource', '工序资源', M, [
        R('process', '工序', 'process', req=True), R('route_step', '工艺步骤', 'route_step', list=False), EN('rtype', '资源类型', RT, default='equipment'),
        R('equipment', '设备', 'equipment'), R('tooling', '模具 / 工装', 'tooling'), R('gauge', '检具', 'gauge'), R('tool', '刀具', 'tool'), R('box', '器具 / 载具', 'box', list=False),
        S('skill', '技能要求', list=False), N('qty', '数量', default=1), B('required', '必需', default=True), S('remark', '备注', list=False)], order='process'),

    # ───────── 模具开发 ─────────
    E('plm_mold_request', '开模申请', M, [
        CODE('申请单号', auto='KM{d}{n:03}'), R('product', '产品', 'material', req=True), EN('reason', '开模原因', {'new': '新品', 'capacity': '扩产', 'replace': '寿命到期替换', 'change': '设计变更'},
                                                                                    default='new'),
        EN('ttype', '模具类型', {'pattern': '模板', 'core_box': '芯盒', 'fixture': '工装夹具', 'gauge': '检具', 'other': '其它'}, default='pattern'), R('tooling_type', '工装类型', 'tooling_type', list=False),
        I('cavities', '型腔数', default=1), I('life_shots', '设计寿命（模次）'), N('budget', '预算'), S('maker', '制作厂家'), R('project', '研发项目', 'project', list=False),
        D('need_by', '需求日期'), S('applicant', '申请人', ro=True), EN('status', '状态', {'draft': '草稿', 'submitted': '审批中', 'approved': '已批准', 'rejected': '已驳回', 'done': '已建模具'},
                                                                  default='draft', ro=True),
        R('tooling', '模具台账', 'tooling', ro=True), T('remark', '说明')],
      actions={'submit': '提交', 'approve': '批准', 'reject': '驳回', 'to_tooling': '建模具台账'}),
    E('plm_mold_cost', '模具成本', M, [
        CODE('成本单号', auto='MC{d}{n:03}'), R('tooling', '模具', 'tooling'), R('request', '开模申请', 'plm_mold_request'), N('design', '设计费', default=0), N('material', '材料费', default=0),
        N('machining', '加工费', default=0), N('trial', '试模费', default=0), N('modify', '修模 / 改模费', default=0), N('other', '其它', default=0), N('total', '合计', ro=True),
        I('plan_shots', '计划摊销模次'), N('per_piece', '单件摊销', ro=True), N('budget', '预算', ro=True), N('variance', '超预算', ro=True),
        EN('payer', '费用承担', {'self': '自有', 'customer': '客户承担', 'split': '分摊'}, default='self'), N('reimbursed', '客户已付', default=0, list=False), T('remark', '备注')]),
    E('plm_mold_trial', '试模验收', M, [
        CODE('试模单号', auto='SM{d}{n:03}'), R('tooling', '模具', 'tooling', req=True), I('round', '试模轮次', default=1), D('trial_date', '试模日期'), R('equipment', '试模设备', 'equipment'),
        J('params', '工艺参数'), I('sample_qty', '样件数'), I('ok_qty', '合格数'), N('yield_pct', '合格率 %', ro=True), N('cycle_s', '实测节拍 s'),
        EN('result', '结论', {'pending': '待判定', 'pass': '验收通过', 'conditional': '有条件接收', 'fail': '不通过'}, default='pending', ro=True),
        I('issues_open', '未关问题', ro=True, default=0), S('accepted_by', '验收人', ro=True, list=False), T('remark', '备注')],
      children=[('plm_mold_issue', 'trial')], actions={'accept': '验收', 'reject': '判不通过', 'next_round': '再试一轮'}),
    E('plm_mold_issue', '试模问题', M, [
        R('trial', '试模单', 'plm_mold_trial', req=True), I('seq', '序号'), S('issue', '问题', req=True), R('defect', '缺陷代码', 'defect_code', list=False),
        EN('severity', '严重度', {'major': '严重', 'minor': '一般'}, default='minor'), S('cause', '原因'), S('action', '对策'), S('owner', '责任人'), D('due', '完成日期'),
        EN('status', '状态', {'open': '待处理', 'done': '已整改', 'closed': '已验证关闭'}, default='open')], order='seq', actions={'close': '验证关闭'}),

    # ───────── 产品配置 ─────────
    E('plm_feature', '特性库', M, [CODE('特性编码'), NAME('特性名称'), EN('ftype', '类型', {'option': '单选', 'multi': '多选', 'number': '数值'}, default='option'),
                                 S('unit', '单位'), S('remark', '说明', list=False), EN('status', '状态', ST, default='active')], children=[('plm_feature_value', 'feature')], order='code'),
    E('plm_feature_value', '特性值', M, [R('feature', '特性', 'plm_feature', req=True), CODE('值编码'), NAME('值名称'), S('suffix', '物料编码后缀'), B('is_default', '默认', default=False),
                                       I('seq', '顺序')], menu=False, order='seq'),
    E('plm_cbom', '配置 BOM', M, [
        CODE('配置 BOM 编号', auto='CB{n:03}'), R('product', '基型产品', 'material', req=True), S('features', '适用特性', hint='特性编码，逗号分隔'), S('version', '版本', default='A'),
        EN('status', '状态', REL, default='draft', ro=True), T('remark', '备注')],
      children=[('plm_cbom_line', 'cbom')], actions={'release': '发布'}),
    E('plm_cbom_line', '配置 BOM 明细', M, [
        R('cbom', '配置 BOM', 'plm_cbom', req=True), I('seq', '行号'), R('component', '子件', 'material', req=True), N('qty', '用量', req=True),
        S('cond', '选配条件', hint='如 COLOR=RED; 多个条件用 AND / OR；空 = 所有变体都用'), S('remark', '备注', list=False)], menu=False, order='seq'),
    E('plm_variant', '产品变体', M, [
        CODE('变体编号', auto='PV{n:04}'), R('cbom', '配置 BOM', 'plm_cbom', req=True), J('choice', '选配'), S('choice_text', '选配说明', ro=True),
        R('material', '变体物料', 'material', ro=True), R('ebom', '变体 EBOM', 'plm_ebom', ro=True), I('lines_n', '展开行数', ro=True),
        EN('status', '状态', {'draft': '草稿', 'generated': '已生成', 'void': '作废'}, default='draft', ro=True), T('remark', '备注')],
      actions={'generate': '生成变体物料和 BOM'}),

    # ───────── 合规与认证 ─────────
    E('plm_substance', '受限物质清单', M, [
        CODE('物质编码'), NAME('物质名称'), S('cas', 'CAS 号', search=True), S('ec_no', 'EC 号', list=False), EN('reg', '法规清单', REGS, default='rohs'),
        N('limit_ppm', '限值 ppm', hint='均质材料中的质量分数'), EN('basis', '计算基准', {'homogeneous': '均质材料', 'article': '物品整体'}, default='homogeneous'),
        S('exemption', '豁免条款', list=False), D('listed', '列入日期', list=False), EN('status', '状态', ST, default='active')], order='reg'),
    E('plm_declaration', '材料成分申报', M, [
        CODE('申报单号', auto='SB{d}{n:03}'), R('material', '物料', 'material', req=True), R('supplier', '供应商', 'supplier'), D('decl_date', '申报日期'),
        EN('fmt', '申报格式', {'ipc1752': 'IPC-1752A', 'imds': 'IMDS', 'fmd': 'FMD 全物质', 'sds': 'SDS / 声明函'}, default='fmd'), N('mass_g', '单件质量 g'),
        S('report_no', '检测报告号', list=False), R('compliance', '法规符合性记录', 'reg_compliance', list=False),
        EN('status', '状态', {'draft': '草稿', 'confirmed': '已确认', 'expired': '已过期'}, default='draft', ro=True), D('valid_to', '有效期至'), T('remark', '备注')],
      children=[('plm_decl_line', 'decl')], actions={'confirm': '确认'}),
    E('plm_decl_line', '成分明细', M, [
        R('decl', '申报单', 'plm_declaration', req=True), I('seq', '序号'), S('part', '均质材料 / 部位'), R('substance', '受限物质', 'plm_substance'), S('cas', 'CAS 号'),
        S('name', '物质名称'), N('ppm', '含量 ppm'), N('mass_mg', '质量 mg', list=False), S('exemption', '适用豁免', list=False)], menu=False, order='seq'),
    E('plm_comp_check', '物质合规校验', M, [
        CODE('校验单号', auto='HG{d}{n:03}'), R('product', '产品', 'material', req=True), EN('reg', '法规', REGS, hint='空 = 全部'), DT('run_at', '校验时间', ro=True),
        I('parts', '展开物料数', ro=True), I('declared', '有申报', ro=True), I('missing', '缺申报', ro=True), I('violations', '超限项', ro=True),
        EN('result', '结论', {'pending': '未校验', 'pass': '符合', 'fail': '不符合', 'incomplete': '资料不全'}, default='pending', ro=True), J('detail', '明细', ro=True), T('summary', '结论说明', ro=True)],
      order='-id', actions={'run': '运行校验'}),
    E('plm_regulation', '标准法规', M, [
        CODE('编号'), NAME('名称'), EN('kind', '类别', {'regulation': '法规', 'standard': '标准', 'customer': '客户要求', 'internal': '企业标准'}, default='standard'),
        S('region', '适用地区'), S('issuer', '发布机构'), S('version', '版本'), D('effective', '实施日期'), D('expires', '废止日期', list=False), S('url', '原文链接', list=False),
        R('doc', '受控文件', 'ctrl_doc', list=False), EN('status', '状态', {'effective': '现行', 'pending': '即将实施', 'obsolete': '已废止'}, default='effective'), T('scope', '适用范围')], order='code'),
    E('plm_cert', '认证资料', M, [
        CODE('证书编号'), R('product', '产品', 'material'), EN('ctype', '认证类型', {'ccc': 'CCC', 'ce': 'CE', 'emark': 'E-mark', 'ul': 'UL', 'iatf': 'IATF 16949', 'iso': 'ISO', 'customer': '客户认可', 'other': '其它'},
                                                                default='other'),
        S('issuer', '发证机构'), D('valid_from', '有效期起'), D('valid_to', '有效期止'), I('days_left', '剩余天数', ro=True),
        EN('status', '状态', {'valid': '有效', 'expiring': '即将到期', 'expired': '已过期'}, default='valid', ro=True), R('doc', '证书文件', 'ctrl_doc', list=False), J('files', '附件'), T('remark', '备注')],
      order='valid_to'),

    # ───────── 研发项目 ─────────
    E('plm_stage_tpl', '项目阶段模板', M, [CODE('模板编码'), NAME('模板名称'), EN('ptype', '适用项目', {'npi': '新品开发', 'tooling': '工装模具', 'rd': '研发', 'customer': '客户项目', 'other': '其它'}, default='npi'),
                                       EN('status', '状态', ST, default='active'), T('remark', '说明')], children=[('plm_stage_tpl_line', 'tpl')], order='code'),
    E('plm_stage_tpl_line', '模板阶段', M, [R('tpl', '模板', 'plm_stage_tpl', req=True), I('seq', '顺序'), S('name', '阶段', req=True), I('days', '计划天数', default=10),
                                          T('deliverables', '交付物', hint='每行一个'), T('gate', '评审准则')], menu=False, order='seq'),
    E('plm_proj_stage', '项目阶段', M, [
        R('project', '项目', 'project', req=True), I('seq', '顺序'), S('name', '阶段', req=True), D('plan_start', '计划开始'), D('plan_end', '计划结束'), D('act_end', '实际完成', ro=True),
        EN('status', '状态', {'pending': '未开始', 'active': '进行中', 'review': '待评审', 'passed': '评审通过', 'rejected': '评审不通过'}, default='pending', ro=True),
        N('progress', '进度 %', ro=True, default=0), T('gate', '评审准则'), T('review_note', '评审意见')],
      order='seq', actions={'start': '开始', 'pass_gate': '评审通过', 'reject_gate': '评审不通过'}),
    E('plm_proj_task', '项目任务', M, [
        R('project', '项目', 'project', req=True), R('stage', '阶段', 'plm_proj_stage'), S('name', '任务 / 交付物', req=True), S('owner', '负责人'), D('due', '计划完成'),
        D('done_at', '完成日期', ro=True), EN('status', '状态', {'open': '未开始', 'doing': '进行中', 'done': '已完成', 'blocked': '受阻'}, default='open'), R('doc', '交付文件', 'ctrl_doc', list=False),
        B('overdue', '已逾期', ro=True, default=False), S('remark', '备注', list=False)], order='due', actions={'finish': '完成'}),
    E('plm_requirement', '需求管理', M, [
        CODE('需求编号', auto='RQ{n:04}'), R('project', '研发项目', 'project'), R('product', '产品', 'material'), S('title', '需求', req=True),
        EN('source', '来源', {'customer': '客户', 'market': '市场', 'regulation': '法规', 'internal': '内部', 'quality': '质量问题'}, default='customer'),
        EN('rtype', '类型', {'function': '功能', 'performance': '性能', 'interface': '接口', 'reliability': '可靠性', 'compliance': '合规', 'cost': '成本'}, default='function'),
        EN('priority', '优先级', {'must': '必须', 'should': '应该', 'could': '可以'}, default='should'), T('detail', '描述'), T('acceptance', '验收标准'),
        R('design_char', '对应设计特性', 'plm_design_char', list=False), R('ebom', '对应设计 BOM', 'plm_ebom', list=False), S('verify_ref', '验证记录', list=False),
        EN('status', '状态', {'new': '新提出', 'analyzing': '分析中', 'accepted': '已接受', 'rejected': '不采纳', 'implemented': '已实现', 'verified': '已验证'}, default='new', ro=True)],
      actions={'accept': '接受', 'reject': '不采纳', 'implement': '已实现', 'verify': '验证通过'}),
]

LIFECYCLE = {
    'plm_ebom': ('status', {'check': ['draft', 'review'], 'release': ['draft', 'review'], 'to_mbom': ['released'], 'new_version': ['released', 'obsolete'], 'from_bom': ['draft'],
                            'obsolete': ['draft', 'released']}),
    'plm_mat_version': ('status', {'release': ['draft', 'review'], 'obsolete': ['draft', 'released']}),
    'plm_mold_request': ('status', {'submit': ['draft', 'rejected'], 'approve': ['submitted'], 'reject': ['submitted'], 'to_tooling': ['approved']}),
    'plm_mold_trial': ('result', {'accept': ['pending'], 'reject': ['pending'], 'next_round': ['fail', 'conditional']}),
    'plm_mold_issue': ('status', {'close': ['open', 'done']}),
    'plm_cbom': ('status', {'release': ['draft', 'review']}),
    'plm_variant': ('status', {'generate': ['draft']}),
    'plm_declaration': ('status', {'confirm': ['draft']}),
    'plm_proj_stage': ('status', {'start': ['pending'], 'pass_gate': ['active', 'review'], 'reject_gate': ['active', 'review']}),
    'plm_proj_task': ('status', {'finish': ['open', 'doing', 'blocked']}),
    'plm_requirement': ('status', {'accept': ['new', 'analyzing'], 'reject': ['new', 'analyzing'], 'implement': ['accepted'], 'verify': ['implemented']}),
}
AI_ENTS = ('plm_ebom', 'plm_design_char', 'plm_mold_trial', 'plm_comp_check', 'plm_variant', 'plm_requirement', 'plm_mold_cost')


def _f(name, label, t='str', **k):
    return {'name': name, 'label': label, 't': t, **k}


ACTION_FORMS = {
    'plm_mold_request.reject': [_f('reason', '驳回原因')],
    'plm_mold_trial.accept': [_f('conditional', '有条件接收', 'bool'), _f('note', '验收意见', 'text')],
    'plm_mold_trial.reject': [_f('note', '不通过原因', 'text')],
    'plm_proj_stage.pass_gate': [_f('note', '评审意见', 'text')],
    'plm_proj_stage.reject_gate': [_f('note', '评审意见', 'text')],
    'plm_requirement.reject': [_f('reason', '不采纳原因')],
    'plm_requirement.verify': [_f('ref', '验证记录')],
    'plm_ebom.obsolete': [_f('reason', '作废原因')],
    'project.apply_tpl': [_f('tpl', '阶段模板编码')],
}


def extend(entities: list):
    by = {e.name: e for e in entities}
    entities.extend(ENTITIES_PLM)
    for e in entities:
        if e.name in AI_ENTS:
            e.actions.setdefault('ai', 'AI 分析')

    def add(ent, *fields):
        have = {f.name for f in by[ent].fields}
        by[ent].fields.extend(f for f in fields if f.name not in have)
    add('process', R('proc_category', _tr('工艺分类'), 'plm_proc_category', list=False))
    add('material', S('plm_rev', _tr('当前版本'), ro=True, list=False))
    add('project', R('stage_tpl', _tr('阶段模板'), 'plm_stage_tpl', list=False), N('progress', _tr('进度 %'), ro=True, list=False),
        S('cur_stage', _tr('当前阶段'), ro=True, list=False))
    by['project'].actions.update({'apply_tpl': _tr('套用阶段模板'), 'progress': _tr('刷新进度')})
