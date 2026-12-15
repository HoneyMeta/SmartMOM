"""计划管理（plan）的实体：主生产计划（按周编排、时界、ATP）、计划模拟（多方案对比）、下达与冻结、产能负荷（工作中心 × 周）、产能可承诺（ATP / CTP）、
供需明细与供需平衡表（每次 MRP 运算落库）、例外消息与例外规则、预测消耗（前向 / 后向冲销）、主计划变更；并把 MRP 建议补成“计划订单”（确认锁定、订单类型、下推）。
schema.py 在建表之前调用 extend(ENTITIES)。代码在 smartmom/plan，说明见 docs/dev/plan.md；迁移 migrations/v0750_plan.py。
"""
from .i18n import _tr  # noqa: F401
from .schema import B, CODE, D, DT, E, EN, I, J, N, R, S, T  # noqa: F401  （schema 正在初始化：这里只取它已定义的辅助函数）

M = '计划 MRP'          # 权限键 mrp（内置 ERP 已登记）
MODULES: dict = {}
ROLE_GRANTS = {'planner': ['mrp.*'], 'manager': ['mrp.*'], 'sales': ['mrp.pl_ctp.*', 'mrp.mps.read', 'mrp.pl_load.read'], 'buyer': ['mrp.mrp_suggestion.*', 'mrp.pl_exception.*']}

SOURCE = {'buy': '采购', 'make': '自制', 'outsource': '委外', 'transfer': '调拨'}
CAP = {'low': '负荷不足', 'normal': '负荷正常', 'tight': '负荷偏紧', 'over': '产能超负荷'}
PRIO = {'low': '低', 'mid': '中', 'high': '高', 'urgent': '紧急'}
PSTAT = {'draft': '编制中', 'simulated': '已模拟', 'confirmed': '已确认', 'released': '已下达', 'frozen': '冻结期内'}
ABC = {'A': 'A', 'B': 'B', 'C': 'C'}
ADJ = {'none': '基准不调整', 'overtime': '加班扩产', 'outsource': '转委外', 'postpone': '交期顺延', 'merge': '批量合并'}
JUDGE = {'balanced': '供需平衡', 'short': '存在缺口', 'excess': '供应过剩'}
ELEM = {'so': '销售订单', 'forecast': '预测需求', 'stock_plan': '备货计划', 'dependent': '相关需求', 'os_use': '委外用料', 'transfer_out': '调拨出库',
        'allocated': '已分配', 'safety': '安全库存', 'onhand': '期初在库', 'po': '采购在途', 'req': '采购申请在途', 'os': '委外在途', 'wo': '生产在制',
        'transfer_in': '调拨在途', 'planned': '计划订单', 'mps': '主计划产出'}
EXC = {'shortage': '物料短缺', 'lead_short': '提前期不足', 'below_safety': '低于安全库存', 'overdue_transit': '在途已逾期', 'no_source': '无有效货源', 'no_bom': 'BOM 缺失',
       'overload': '产能超载', 'expedite': '建议提前', 'defer': '建议延后', 'cancel': '建议取消', 'lot_up': '批量放大', 'excess': '供应过剩'}
SEV = {'urgent': '紧急', 'high': '高', 'mid': '中', 'low': '低'}
FC_RULE = {'backward': '后向消耗', 'forward': '前向消耗', 'both': '前后双向', 'none': '不冲销'}

ENTITIES_PLAN = [
    # ───────── 主生产计划 ─────────
    E('mps', '主生产计划', M, [
        CODE('计划编号', auto='MPS{d}{n:03}'), S('version', '计划版本', default='V1'), S('period', '计划期间', ro=True), D('start', '起始日'), D('end', '截止日'),
        R('material', '物料', 'material', req=True), S('unit', '单位', ro=True), EN('abc', 'ABC 分类', ABC, list=False), EN('source', '来源方式', SOURCE, default='make'),
        I('lead_days', '提前期 天', ro=True, list=False), N('gross', '毛需求', ro=True, default=0), N('fc_qty', '预测量', ro=True, default=0), N('so_qty', '已接订单', ro=True, default=0),
        N('plan_qty', '计划产出', ro=True, default=0), N('released', '已下达', ro=True, default=0), N('open_qty', '未下达', ro=True, default=0), N('atp', '可承诺量 ATP', ro=True),
        N('load_pct', '负荷率 %', ro=True), EN('cap_status', '产能状态', CAP, ro=True), EN('plan_status', '计划状态', PSTAT, default='draft', ro=True), EN('priority', '优先级', PRIO, default='mid'),
        I('dtf', '需求时界 天', hint='时界内只认订单，不认预测'), I('ptf', '计划时界 天', hint='时界内已确认的数量冻结，不随重算变'), I('days_out', '距今天数', ro=True, list=False),
        N('onhand', '期初库存', ro=True, list=False), N('safety', '安全库存', ro=True, list=False), DT('calc_at', '计算时间', ro=True, list=False), T('remark', '备注')],
      children=[('mps_line', 'mps')], actions={'calc': '生成 / 重算', 'simulate': '模拟运算', 'confirm': '确认计划', 'release': '下达', 'to_mrp': '下推 MRP 运算', 'change': '发起变更'}),
    E('mps_line', '主计划行', M, [
        R('mps', '主生产计划', 'mps', req=True), I('seq', '行号'), S('week', '周次'), D('plan_date', '计划日期', req=True), N('gross', '毛需求', ro=True, default=0),
        N('so_qty', '订单', ro=True, default=0, list=False), N('fc_qty', '预测', ro=True, default=0, list=False), N('receipts', '已有在制 / 在途', ro=True, default=0, list=False),
        N('plan_qty', '计划产出', default=0), N('released', '已下达', ro=True, default=0), N('open_qty', '未下达', ro=True, default=0), N('pab', '预计可用', ro=True),
        N('atp', 'ATP', ro=True), N('hours', '工时', ro=True), N('load_pct', '负荷率 %', ro=True), B('frozen', '冻结', ro=True, default=False), B('manual', '人工调整', ro=True, default=False),
        S('docs', '生成单号', ro=True, list=False)], menu=False, order='seq'),
    E('mps_change', '主计划变更', M, [
        CODE('变更单号', auto='MC{d}{n:03}'), R('mps', '主生产计划', 'mps', req=True), R('line', '主计划行', 'mps_line'), S('week', '周次', ro=True), N('old_qty', '原数量', ro=True),
        N('new_qty', '新数量', req=True), T('reason', '变更原因'), T('impact', '影响分析'), S('applicant', '申请人', ro=True),
        EN('status', '状态', {'draft': '草稿', 'submitted': '审批中', 'approved': '已批准', 'rejected': '已驳回', 'applied': '已生效'}, default='draft', ro=True),
        DT('applied_at', '生效时间', ro=True, list=False)],
      actions={'analyze': '影响分析', 'submit': '提交', 'approve': '批准', 'reject': '驳回', 'apply': '生效'}),

    # ───────── 计划模拟 ─────────
    E('pl_sim', '计划模拟', M, [
        CODE('模拟编号', auto='SIM{d}{n:03}'), S('name', '方案名称', req=True), S('group', '方案组'), R('mps', '基准 MPS', 'mps', req=True), I('weeks', '覆盖周数', ro=True),
        EN('adjust', '调整点', ADJ, default='none'), S('adjust_note', '调整内容'), N('ot_hours', '加班工时 / 周', default=0), N('os_qty', '外协数量', default=0),
        I('postpone_days', '交期顺延 天', default=0), I('merge_weeks', '批量合并周数', default=0, list=False), N('plan_total', '计划产出合计', ro=True), N('load_pct', '产能负荷率 %', ro=True),
        EN('cap_status', '产能判定', CAP, ro=True), N('ontime_pct', '交付达成率 %', ro=True), I('late_orders', '延期订单数', ro=True), I('postponed', '顺延订单数', ro=True, list=False),
        N('stock_amt', '库存占用金额', ro=True), N('turn_days', '库存周转天数', ro=True, list=False), N('extra_cost', '额外成本', ro=True),
        EN('verdict', '模拟结论', {'adopted': '已采纳定版', 'alt': '备选方案', 'rejected': '已否决'}, default='alt', ro=True), T('summary', '结论说明', ro=True), N('ms', '模拟耗时 ms', ro=True, list=False),
        DT('run_at', '模拟时间', ro=True, list=False), EN('priority', '优先级', PRIO, default='mid', list=False)],
      children=[('pl_sim_week', 'sim')], actions={'run': '运行模拟', 'copy': '复制并调整', 'adopt': '采纳并定版', 'reject': '否决'}),
    E('pl_sim_week', '逐周对比', M, [
        R('sim', '模拟', 'pl_sim', req=True), I('seq', '序号'), S('week', '周次'), D('start', '周起始'), D('end', '周截止'), N('plan_qty', '计划产出'), N('demand', '需求'),
        N('avail_h', '可用工时'), N('need_h', '需求工时'), N('load_pct', '负荷率 %'), N('over_h', '超负荷工时'), N('end_stock', '期末库存'), S('note', '判读')],
      internal=True, menu=False, order='seq'),

    # ───────── 下达与冻结 ─────────
    E('pl_release', '下达与冻结', M, [
        CODE('下达单号', auto='XD{d}{n:03}'), R('mps', 'MPS', 'mps', req=True), R('sim', '定版方案', 'pl_sim', list=False), S('week_from', '起始周次'), S('week_to', '截止周次'),
        D('date_from', '起始日'), D('date_to', '截止日'), I('weeks', '下达周数', ro=True), I('lines', '下达行数', ro=True), N('mps_qty', 'MPS 计划量', ro=True), N('released', '已下达量', ro=True),
        N('open_qty', '未下达量', ro=True), N('rate', '下达完成率 %', ro=True), I('n_wo', '生成生产工单', ro=True, default=0), I('n_os', '生成委外订单', ro=True, default=0),
        EN('progress', '推进状态', PSTAT, default='confirmed', ro=True), I('freeze_weeks', '冻结周数', default=2), D('freeze_from', '冻结起始', ro=True), D('freeze_to', '冻结截止', ro=True),
        B('allow_resched', '允许重排', default=False), B('rolled_back', '已回滚', ro=True, default=False), S('rollback_reason', '回滚原因', list=False), S('released_by', '下达人', ro=True),
        DT('released_at', '下达时间', ro=True), EN('priority', '优先级', PRIO, default='mid', list=False),
        EN('status', '状态', {'draft': '草稿', 'released': '已下达', 'rolled_back': '已回滚'}, default='draft', ro=True)],
      children=[('pl_release_week', 'rel')], actions={'release': '按周下达', 'freeze': '设定冻结期', 'unfreeze': '解冻指定周次', 'rollback': '回滚本批次'}),
    E('pl_release_week', '逐周下达明细', M, [
        R('rel', '下达单', 'pl_release', req=True), I('seq', '序号'), S('week', '周次'), D('start', '周起始'), D('end', '周截止'), N('mps_qty', 'MPS 计划量'), N('released', '已下达量'),
        N('open_qty', '未下达量'), I('n_docs', '生成单数'), S('docs', '工单号'), B('frozen', '冻结'), S('note', '说明')], internal=True, menu=False, order='seq'),

    # ───────── 产能负荷 / 可承诺 ─────────
    E('pl_load', '产能负荷', M, [
        CODE('负荷行号', auto='LD{d}{n:04}'), S('center', '工作中心', search=True), S('center_name', '中心名称', list=False),
        EN('rtype', '资源类型', {'group': '设备组', 'line': '产线', 'manual': '人力工作站', 'external': '外协产能'}, default='group'), S('week', '计划周次'), D('start', '周起始'), D('end', '周截止'),
        I('machines', '设备数', list=False), I('workdays', '工作日数', list=False), N('shift_h', '每班工时', list=False), N('theory_h', '理论工时'), N('eff_pct', '设备效率 %', list=False),
        N('down_h', '计划停机', list=False), N('avail_h', '可用工时'), N('released_h', '已下达占用'), N('planned_h', '计划订单占用'), N('total_h', '已占用合计'), N('load_pct', '负荷率 %'),
        EN('judge', '负荷判定', CAP), N('over_h', '超负荷工时'), N('free_h', '剩余可用'), N('over_shifts', '折合班次', list=False), N('ot_h', '加班可增工时', list=False),
        N('os_h', '可转委外工时', list=False), EN('judge_ot', '加班后判定', CAP, list=False), B('bottleneck', '瓶颈资源'), I('n_released', '已下达单据数', list=False),
        I('n_planned', '计划订单数', list=False), T('advice', '建议动作'), DT('calc_at', '测算时间', list=False)],
      internal=True, children=[('pl_load_part', 'load')], order='start', actions={'overtime': '加班测算', 'outsource': '转委外测算', 'drill': '下钻工单明细'}),
    E('pl_load_part', '负荷构成', M, [
        R('load', '负荷行', 'pl_load', req=True), I('seq', '行号'), EN('src', '占用来源', {'wo': '已下达工单', 'mps': '主计划', 'mrp': 'MRP 计划订单'}), S('basis', '口径'),
        I('n_docs', '单据数'), N('hours', '工时'), N('share_pct', '占比 %'), S('note', '说明')], internal=True, menu=False, order='seq'),
    E('pl_ctp', '产能可承诺', M, [
        CODE('答复单号', auto='CTP{d}{n:03}'), S('inquiry_no', '客户询单号'), R('customer', '客户', 'customer'), DT('inquiry_at', '询单时间', list=False),
        R('sales_order', '销售订单', 'sales_order', list=False), R('so_line', '订单行', 'so_line', list=False), R('material', '物料', 'material', req=True), N('qty', '需求数量', req=True),
        D('want_date', '期望交期', req=True), N('stock_avail', '现货可用', ro=True), N('transit_avail', '在途可用', ro=True), N('atp_qty', 'ATP 可用量', ro=True), D('atp_date', 'ATP 最早可用日', ro=True),
        N('need_make', '需新排产量', ro=True), S('key_res', '关键资源', ro=True), N('need_h', '本单需求工时', ro=True), N('res_h', '资源可用工时', ro=True, list=False),
        N('unit_h', '单件工时', ro=True, list=False), N('cap_qty', '产能可支持量', ro=True), D('cap_date', '产能最早完工日', ro=True), N('ctp_qty', 'CTP 可承诺量', ro=True),
        N('fill_pct', '满足率 %', ro=True), D('promise_date', '承诺交期', ro=True), I('late_days', '晚于期望', ro=True),
        EN('mode', '承诺方式', {'full': '全量按期承诺', 'batch': '分批承诺', 'partial': '部分承诺', 'none': '不可承诺'}, ro=True),
        EN('constraint', '约束判定', {'none': '无约束', 'stock': '库存不足', 'capacity': '产能不足', 'both': '库存产能均不足'}, ro=True), I('batches', '承诺批次数', ro=True, list=False),
        EN('source', '来源方式', SOURCE, ro=True, list=False), R('warehouse', '发货仓库', 'warehouse', list=False), S('replied_by', '答复人', ro=True), DT('replied_at', '答复时间', ro=True, list=False),
        EN('priority', '优先级', PRIO, default='mid', list=False), EN('status', '状态', {'draft': '待答复', 'replied': '已答复', 'written': '已回写订单'}, default='draft', ro=True)],
      children=[('pl_ctp_line', 'ctp')], actions={'calc': '重算可承诺量', 'reply': '答复客户', 'writeback': '回写订单承诺交期'}),
    E('pl_ctp_line', '承诺构成', M, [
        R('ctp', '答复单', 'pl_ctp', req=True), I('seq', '批次'), EN('mode', '承诺方式', {'stock': '现货', 'transit': '在途', 'make': '新排产', 'short': '无法承诺'}), N('qty', '承诺数量'),
        D('date', '承诺日期'), S('source', '约束来源'), S('note', '口径说明')], internal=True, menu=False, order='seq'),

    # ───────── 供需明细 / 平衡表 ─────────
    E('pl_element', '供需明细', M, [
        R('run', 'MRP 结果', 'mrp_run'), R('material', '物料', 'material'), D('date', '元素日期'), EN('elem', 'MRP 元素', ELEM), EN('dir', '供需方向', {'d': '需求', 's': '供应'}),
        S('ref', '来源单据', search=True), N('qty_d', '需求量', default=0), N('qty_s', '供应量', default=0), N('delta', '增减量'), N('balance', '结存'), EN('judge', '结存判定', JUDGE),
        N('net', '净需求', default=0), D('release_date', '建议下单日', list=False), B('lead_short', '提前期不足', default=False), EN('source', '来源方式', SOURCE, list=False), I('seq', '序号', list=False)],
      internal=True, order='seq'),
    E('pl_balance', '供需平衡表', M, [
        R('run', 'MRP 结果', 'mrp_run'), S('period', '时段'), D('start', '时段起'), D('end', '时段止'), R('material', '物料', 'material'), N('opening', '期初'), N('demand', '需求量'),
        N('supply', '供应量'), N('planned', '其中计划订单'), N('closing', '期末'), N('shortage', '缺口量'), EN('judge', '供需判定', JUDGE), N('cover_days', '覆盖天数'),
        N('avg_daily', '日均用量', list=False), N('safety', '安全库存', list=False), I('n_elem', '元素条数', list=False), EN('source', '来源方式', SOURCE, list=False)],
      internal=True, order='start'),

    # ───────── 例外消息 ─────────
    E('pl_exception', '例外消息', M, [
        CODE('例外编号', auto='EX{d}{n:04}'), EN('etype', '例外类型', EXC), EN('severity', '严重度', SEV, default='mid'), R('material', '物料', 'material'), T('text', '例外说明'),
        D('date', '涉及日期'), D('suggest_date', '建议日期'), S('ref', '关联单据'), N('qty', '涉及数量'), N('amount', '影响金额'), DT('deadline', '处理时限'), I('sla_h', 'SLA 时长 h', list=False),
        EN('priority', '优先级', PRIO, default='mid', list=False), S('owner', '处理人'), S('role', '责任角色', list=False), R('run', 'MRP 结果', 'mrp_run', list=False), S('key', '去重键', ro=True, list=False),
        EN('status', '状态', {'open': '待处理', 'claimed': '处理中', 'done': '已闭环', 'ignored': '已忽略'}, default='open', ro=True), S('ignore_reason', '忽略原因', list=False)],
      children=[('pl_exc_log', 'exc')], order='-id', actions={'claim': '认领', 'handle': '按建议处置', 'close': '关闭', 'ignore': '忽略'}),
    E('pl_exc_log', '处置记录', M, [
        R('exc', '例外', 'pl_exception', req=True), DT('time', '发生时间'), S('act', '处置动作'), S('by', '操作人'), N('minutes', '本环节耗时 分钟'), S('note', '说明')],
      internal=True, menu=False, order='-id'),
    E('pl_exc_rule', '例外消息规则', M, [
        EN('etype', '例外类型', EXC, req=True), EN('severity', '严重度', SEV, default='mid'), S('role', '责任角色', default='planner'), I('sla_h', '处理时限 h', default=24),
        N('threshold', '阈值', hint='提前期不足 = 天；供应过剩 = 倍日均；批量放大 = 倍净需求'), B('enabled', '启用', default=True), S('remark', '说明', list=False)], order='etype'),

    # ───────── 预测消耗 ─────────
    E('pl_fc_consume', '预测消耗', M, [
        CODE('冲销编号', auto='FX{d}{n:04}'), R('forecast', '预测', 'forecast'), S('version', '预测版本', list=False), S('period', '预测期间'), R('material', '物料', 'material'),
        D('fc_date', '预测日期'), EN('rule', '消耗规则', FC_RULE, default='backward'), I('fwd_days', '前向天数', default=7), I('bwd_days', '后向天数', default=7), N('fc_qty', '预测量'),
        N('so_qty', '期间订单量'), N('consumed', '已消耗量'), N('remaining', '剩余预测量'), N('rate', '消耗率 %'), B('over', '超销标记', default=False), N('over_qty', '超销量', default=0),
        D('last_date', '最近冲销日'), B('frozen', '冻结冲销结果', default=False), EN('priority', '优先级', PRIO, default='mid', list=False), DT('calc_at', '冲销时间', list=False)],
      internal=True, children=[('pl_fc_step', 'fc')], order='fc_date', actions={'recalc': '重新冲销', 'freeze': '冻结冲销结果', 'unfreeze': '解冻'}),
    E('pl_fc_step', '冲销还原', M, [
        R('fc', '冲销', 'pl_fc_consume', req=True), I('seq', '步骤'), S('item', '项目'), N('value', '取值'), S('unit', '单位'), B('to_mrp', '计入 MRP 需求', default=False),
        B('in_window', '计入消耗窗口', default=False), S('note', '口径说明')], internal=True, menu=False, order='seq'),
]

LIFECYCLE = {
    'mps': ('plan_status', {'calc': ['draft', 'simulated', 'confirmed', 'released'], 'simulate': ['draft', 'simulated'], 'confirm': ['draft', 'simulated'],
                            'release': ['confirmed', 'released'], 'to_mrp': ['confirmed', 'released'], 'change': ['confirmed', 'released', 'frozen']}),
    'mps_change': ('status', {'analyze': ['draft'], 'submit': ['draft'], 'approve': ['submitted'], 'reject': ['submitted'], 'apply': ['approved']}),
    'pl_sim': ('verdict', {'run': ['alt'], 'copy': ['alt', 'adopted', 'rejected'], 'adopt': ['alt'], 'reject': ['alt']}),
    'pl_release': ('status', {'release': ['draft'], 'freeze': ['released'], 'unfreeze': ['released'], 'rollback': ['released']}),
    'pl_ctp': ('status', {'calc': ['draft', 'replied'], 'reply': ['draft'], 'writeback': ['replied']}),
    'pl_exception': ('status', {'claim': ['open'], 'handle': ['open', 'claimed'], 'close': ['open', 'claimed'], 'ignore': ['open', 'claimed']}),
    'pl_fc_consume': ('frozen', {}),
    'mrp_suggestion': ('status', {'firm': ['new', 'adjusted'], 'push_req': ['new', 'adjusted'], 'push_os': ['new', 'adjusted'], 'push_wo': ['new', 'adjusted'],
                                  'cancel': ['new', 'adjusted']}),
}
# 有“AI 分析”动作的实体（smartmom/plan/ai_plan.py）
AI_ENTS = ('mps', 'pl_sim', 'pl_load', 'pl_ctp', 'pl_exception', 'pl_fc_consume', 'mrp_suggestion', 'pl_balance', 'mps_change')


def _f(name, label, t='str', **k):
    return {'name': name, 'label': label, 't': t, **k}


ACTION_FORMS = {
    'mps.change': [_f('line', '主计划行（周次）'), _f('new_qty', '新数量', 'num'), _f('reason', '变更原因', 'text')],
    'pl_release.unfreeze': [_f('week', '解冻周次', hint='如 2026-W50')],
    'pl_release.rollback': [_f('reason', '回滚原因', 'text')],
    'pl_release.freeze': [_f('weeks', '冻结周数', 'num', default='2')],
    'pl_load.overtime': [_f('hours', '每台设备每周加班工时', 'num', default='10')],
    'pl_exception.ignore': [_f('reason', '忽略原因', 'text')],
    'pl_exception.close': [_f('note', '处理说明', 'text')],
    'mrp_suggestion.push_os': [_f('supplier', '委外供应商（空 = 资格默认供应商）')],
    'mrp_suggestion.cancel': [_f('reason', '取消原因')],
    'pl_sim.copy': [_f('adjust', '调整点', 'enum', enum=ADJ, default='overtime'), _f('ot_hours', '加班工时 / 周', 'num'), _f('os_qty', '外协数量', 'num'),
                    _f('postpone_days', '交期顺延 天', 'num')],
}


def extend(entities: list):
    by = {e.name: e for e in entities}
    entities.extend(ENTITIES_PLAN)
    for e in entities:
        if e.name in AI_ENTS:
            e.actions.setdefault('ai', 'AI 分析')

    def add(ent, *fields):
        have = {f.name for f in by[ent].fields}
        by[ent].fields.extend(f for f in fields if f.name not in have)
    # MRP 建议 = 计划订单：确认锁定（MRP 重算不覆盖）、订单类型、来源、下推
    add('mrp_suggestion', B('firm', _tr('已确认锁定'), ro=True, default=False), EN('order_type', _tr('订单类型'), SOURCE, ro=True),
        EN('origin', _tr('订单来源'), {'mrp': 'MRP 净算', 'rop': '再订货点', 'minmax': '最小最大', 'periodic': '定期补货', 'manual': '人工'}, default='mrp'),
        N('qty_pushed', _tr('已下推'), ro=True, default=0), EN('push_status', _tr('下推状态'), {'none': '未下推', 'partial': '部分下推', 'done': '已下推', 'cancelled': '已取消'},
                                                              default='none', ro=True),
        S('push_doc', _tr('生成单号'), ro=True), EN('priority', _tr('优先级'), PRIO, default='mid'), D('suggest_order', _tr('建议下单日'), ro=True, list=False))
    sg = by['mrp_suggestion']
    sg.internal = False                          # 计划订单可以人工新建
    for f in sg.fields:
        if f.name == 'run':
            f.req = False
        if f.name == 'kind' and f.enum is not None:
            f.enum.setdefault('outsource', '计划委外')
    sg.actions.update({'firm': _tr('确认锁定'), 'push_req': _tr('下推采购申请'), 'push_os': _tr('下推委外订单'), 'push_wo': _tr('下推生产工单'), 'cancel': _tr('取消')})
    # 物料计划参数：预测消耗规则（空 = 用计划参数的默认值）
    add('mat_plan', EN('fc_rule', _tr('预测消耗规则'), FC_RULE, list=False), I('fc_bwd', _tr('后向天数'), list=False), I('fc_fwd', _tr('前向天数'), list=False),
        EN('abc', _tr('ABC 分类'), ABC, list=False))
    # 销售订单行：承诺交期（产能可承诺回写）
    add('so_line', D('promise_date', _tr('承诺交期'), ro=True, list=False))
