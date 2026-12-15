"""仓储参数：应用设置 › 上架策略 / 出库策略 / 作业流程 / 库存控制策略 / 盘点规则 / 库存参数 / 序列号控制 / 序列号规则 / 预警设置 / 设备对接。

参数存系统参数表（键 wm_*）；可按 仓库 / 物料类型 / 单据 覆盖（实体 wm_param_ovr，越具体越优先）。p(c, 键, wh=, mtype=, doc=) 取值。
定义：键 → (默认值, 页面, 分组, 名称, 类型, 选项, 说明, 可覆盖维度)。类型 bool / enum / int / num / text / ref（只读：引用别处维护的阈值）。
"""
import sqlalchemy as sa
from fastapi import HTTPException

from .. import db, secretfields
from ..i18n import _tr
from ..schema import TABLES

PAGES = {'putaway': '上架策略', 'outbound': '出库策略', 'flow': '作业流程', 'control': '库存控制策略', 'count': '盘点规则', 'inv': '库存参数',
         'sn_ctrl': '序列号控制', 'sn_rule': '序列号规则', 'alert': '预警设置', 'device': '设备对接'}
PAGE_DESC = {
    'putaway': '入库上架时把货放到哪个库位：上架方式与推荐算法决定推荐哪一格，混放与容量约束决定这一格能不能放。检验判定在质量模块，这里只管放货。',
    'outbound': '出库时先发哪一批、从哪个库位取：批次分配规则决定发哪批（FIFO / FEFO），下架规则决定从哪取，缺量与复核决定发不出去时怎么办。',
    'flow': '仓库里货怎么走：按仓库 × 业务类型勾选入库三步（收货清点 → 质检闸门 → 上架）与出库四步（拣货 → 复核 → 装箱称重 → 发运登记）。单据怎么转换在“单据转换规则”。',
    'control': '批次 / 负库存 / 状态 / 效期 / 审批的管控级别，可按物料类型与仓库分别覆盖。',
    'count': '盘点方式、频次、复盘阈值与差异处置。循环盘点按 ABC 分类设定不同频次，不需要停业务。',
    'inv': '影响全应用行为的开关型参数（补货、可用量、调拨、成本、后台作业），修改后立即生效。',
    'sn_ctrl': '序列号在每类单据上的控制方式（必录 / 可选 / 跟随 / 不控）；受“序列号管理启用”总开关控制，物料要勾选“序列号管理”。',
    'sn_rule': '序列号的唯一性范围、校验时点、生成规则与状态机；有序列号在库时唯一性范围不允许改窄。',
    'alert': '仓储侧预警项：临期提前期 / 呆滞判定天数在本页编辑，其余阈值引用各自的参数页；接收渠道走系统管理的消息通道。',
    'device': '仓储设备（AGV / 堆垛机 / 输送线）对接：选用集成中心登记好的 RCS 连接器操作与回调口令，设置搬运任务参数。库存只在仓储过账：设备回报只改搬运任务状态，任务完成且终点与计划一致才过账。',
}
GROUPS = {
    'putaway': {'mode': '上架方式', 'limit': '上架约束', 'job': '上架作业'},
    'outbound': {'alloc': '分配规则', 'pick': '下架规则', 'ship': '复核与发运'},
    'flow': {'in': '入库步骤', 'out': '出库步骤', 'qms': 'QMS 联动'},
    'control': {'lot': '批次管控', 'qty': '数量管控', 'state': '状态管控', 'exp': '效期管控', 'appr': '审批管控'},
    'count': {'way': '盘点方式', 'freq': '盘点频次', 'job': '盘点作业', 'diff': '差异处置'},
    'inv': {'replen': '补货', 'avail': '可用量', 'transfer': '调拨', 'cost': '成本', 'switch': '管控开关'},
    'sn_ctrl': {'base': '总开关', 'in': '入库类单据', 'out': '出库类单据', 'inner': '库内单据'},
    'sn_rule': {'uniq': '唯一性', 'gen': '生成规则', 'state': '状态机'},
    'alert': {'th': '阈值型', 'ref': '引用型'},
    'device': {'conn': '连接', 'task': '搬运任务', 'post': '过账规则'},
}
YN = {'1': '是', '0': '否'}
ISSUE = {'fifo': 'FIFO 先进先出', 'fefo': 'FEFO 先到期先出', 'lifo': 'LIFO 后进先出', 'fixed': '必须指定批次'}
PERIOD = {'weekly': '每周', 'monthly': '每月', 'quarterly': '每季', 'halfyear': '每半年', 'yearly': '每年'}
SN_MODE = {'must': '必录', 'optional': '可选', 'follow': '跟随来源', 'none': '不控'}
MIX = {'area': '按库区 / 库位设置', 'allow': '允许', 'deny': '不允许'}

W, MT, DOC = 'wh', 'mtype', 'doc'
PARAMS = {
    # 上架策略
    'wm_pa_method': ('same', 'putaway', 'mode', '货位推荐算法', 'enum', {'same': '同物料同批次就近合并', 'fixed': '固定库位优先（物料默认库位）', 'empty': '空库位优先',
                                                                    'abc': '按 ABC 分区（A 类近拣货区）', 'seq': '按拣货顺序最小'}, '系统推荐哪一格', (W,)),
    'wm_pa_fallback': ('empty', 'putaway', 'mode', '推荐不到时', 'enum', {'empty': '找空库位', 'any': '任意可放库位', 'none': '不推荐（人工指定）'}, '', (W,)),
    'wm_pa_qc_area': ('1', 'putaway', 'mode', '待检 / 不良物料推荐到待检 / 隔离区', 'bool', YN, '', (W,)),
    'wm_pa_area_types': ('store,pick', 'putaway', 'mode', '上架可用的库区类型', 'text', None, '库区类型：store 存储 / pick 拣货 / receive 收货 / ship 发货 / qc 待检 / hold 隔离 / return 退货 / line 线边', (W,)),
    'wm_pa_mix_lot': ('area', 'putaway', 'limit', '混批', 'enum', MIX, '同一库位放不同批次', (W, MT)),
    'wm_pa_mix_mat': ('area', 'putaway', 'limit', '混料', 'enum', MIX, '同一库位放不同物料', (W, MT)),
    'wm_pa_cap': ('warn', 'putaway', 'limit', '容量约束', 'enum', {'none': '不检查', 'warn': '超容量只提示（不推荐）', 'block': '超容量禁止放入'}, '库位容量按“容量”字段（数量）', (W,)),
    'wm_pa_auto': ('1', 'putaway', 'job', '入库后自动生成上架任务', 'bool', YN, '仓库启用库位管理且有库位时，没指定库位的入库生成上架任务', (W,)),
    'wm_pa_src': ('purchase,outsource,prod,sales_return,misc_in,transfer', 'putaway', 'job', '生成上架任务的收发类型', 'text', None, '收发类型分类编码，逗号分隔', (W,)),
    'wm_pa_diff': ('reason', 'putaway', 'job', '实际库位与建议不符', 'enum', {'allow': '允许并记差异', 'reason': '必须填写差异原因', 'deny': '不允许'}, '', (W,)),
    'wm_pa_device': ('0', 'putaway', 'job', '有点位映射时默认下发设备搬运', 'bool', YN, '', (W,)),
    # 出库策略
    'wm_out_rule': ('fifo', 'outbound', 'alloc', '默认批次分配规则', 'enum', ISSUE, '物料仓储策略里的“发料规则”优先', (W, MT)),
    'wm_out_exp_days': ('0', 'outbound', 'alloc', '剩余效期少于 N 天的批次不分配', 'int', None, '0 = 只排除已过期', (W, MT)),
    'wm_out_short': ('partial', 'outbound', 'alloc', '库存不足时', 'enum', {'partial': '能分多少分多少（记缺货）', 'none': '整行不分配'}, '', (W,)),
    'wm_out_loc': ('pick_first', 'outbound', 'pick', '下架库位规则', 'enum', {'pick_first': '拣货区优先，再存储区', 'min_locs': '最少库位（大库位优先）', 'clear': '清空小库位优先',
                                                                         'seq': '按拣货顺序'}, '', (W,)),
    'wm_out_mode': ('batch', 'outbound', 'pick', '拣货作业模式', 'enum', {'batch': '先拣后发（发运时扣库存）', 'deduct': '边拣边扣（拣货即移到发货区）'}, '', (W,)),
    'wm_out_short_act': ('manual', 'outbound', 'pick', '短拣处置', 'enum', {'repick': '自动生成补拣任务', 'manual': '人工处理'}, '', (W,)),
    'wm_out_check': ('full', 'outbound', 'ship', '复核方式', 'enum', {'full': '逐行复核', 'none': '免复核'}, '', (W,)),
    'wm_out_charge': ('max', 'outbound', 'ship', '计费重量口径', 'enum', {'max': '实重与体积重取大', 'gross': '按实测毛重'}, '', (W,)),
    'wm_out_vol_factor': ('167', 'outbound', 'ship', '体积重换算系数 kg/m³', 'num', None, '体积重 = 体积 × 系数', (W,)),
    'wm_out_auto_ship': ('1', 'outbound', 'ship', '拣完自动转发货作业台', 'bool', YN, '', (W,)),
    # 作业流程
    'wm_flow_rcv': ('1', 'flow', 'in', '收货清点', 'bool', YN, '到货先在收货作业台扫码清点', (W, DOC)),
    'wm_flow_rcv_auto': ('1', 'flow', 'in', '到货单自动生成收货待办', 'bool', YN, '采购收货 / 委外回货 / 销售退货 / 生产入库的草稿单生成收货待办', (W,)),
    'wm_flow_qc': ('follow', 'flow', 'in', '质检闸门', 'enum', {'follow': '按物料检验方式（免检直接良品）', 'force': '全部先入待检', 'skip': '不经质检'}, '本页决定“要不要检”，检什么在质量模块', (W, DOC)),
    'wm_flow_putaway': ('1', 'flow', 'in', '上架', 'bool', YN, '', (W, DOC)),
    'wm_flow_pick': ('1', 'flow', 'out', '拣货', 'bool', YN, '关闭时波次释放即按建议库位自动拣货确认', (W, DOC)),
    'wm_flow_check': ('1', 'flow', 'out', '复核', 'bool', YN, '', (W, DOC)),
    'wm_flow_pack': ('1', 'flow', 'out', '装箱称重', 'bool', YN, '', (W, DOC)),
    'wm_flow_ship': ('1', 'flow', 'out', '发运登记', 'bool', YN, '关闭时复核 / 装箱后直接过账来源单据', (W, DOC)),
    'wm_flow_qms_auto': ('1', 'flow', 'qms', '检验判定后自动生成状态转换单', 'bool', YN, '检验记录判合格 / 不合格时，把对应批次的待检库存转良品 / 不良（选单规则 BOTP-20）', (W,)),
    'wm_flow_qms_post': ('1', 'flow', 'qms', '自动生成的状态转换单直接过账', 'bool', YN, '', (W,)),
    # 库存控制策略
    'wm_lot_strict': ('off', 'control', 'lot', '批次管控', 'enum', {'off': '不强制', 'material': '启用批次管理的物料出入库必须有批次'}, '', (W, MT)),
    'wm_lot_auto': ('1', 'control', 'lot', '入库没填批次时自动生成', 'bool', YN, '启用批次管理的物料', (W, MT)),
    'wm_lot_rule': ('', 'control', 'lot', '批号规则（编码规则编码）', 'text', None, '空 = 单号-行号；编码规则在 系统 › 编码与标准 › 编码规则', (MT,)),
    'wm_neg': ('follow', 'control', 'qty', '负库存', 'enum', {'follow': '按库存组织 / 仓库 / 物料策略', 'deny': '一律禁止', 'allow': '一律允许'}, '', (W, MT)),
    'wm_over_pct': ('0', 'control', 'qty', '出库超发容差 %', 'num', None, '物料仓储策略里的超发容差优先', (W, MT)),
    'wm_rcv_tol': ('0', 'control', 'qty', '收货扫码差异容差 %', 'num', None, '超过容差的收货待办不能直接完成（挂起处理）', (W, MT)),
    'wm_block_nongood': ('1', 'control', 'state', '待检 / 不良 / 冻结库存不能发出', 'bool', YN, '', (W, MT)),
    'wm_block_held': ('1', 'control', 'state', '质量冻结的批次不能出库', 'bool', YN, '报废 / 退供应商 / 状态转换不受限', (W, MT)),
    'wm_qc_role': ('1', 'control', 'state', '手工待检转良品限质检角色并必填例外原因', 'bool', YN, '启用质量模块时，待检转良品应由检验判定自动生成', ()),
    'wm_block_expired': ('0', 'control', 'exp', '过期批次不能发出', 'bool', YN, '', (W, MT)),
    'wm_exp_auto_freeze': ('0', 'control', 'exp', '到期自动冻结', 'bool', YN, '后台作业按“自动冻结线”冻结临期 / 过期批次', (W, MT)),
    'wm_exp_freeze_days': ('0', 'control', 'exp', '自动冻结线（剩余天数 ≤）', 'int', None, '', (W, MT)),
    'wm_appr_docs': ('wm_scrap,wm_adjust,wm_count_adj,wm_attr_change,wm_transfer_req,wm_status_conv', 'control', 'appr', '需要审批的单据', 'text', None,
                     '单据实体名，逗号分隔；其余单据提交即“无需审批”自动审核', ()),
    'wm_scrap_levels': ('5000:warehouse;50000:manager;*:admin', 'control', 'appr', '报废审批按金额定档', 'text', None, '金额上限:审批角色；* = 以上；逐级审批到对应档', ()),
    'wm_dual_check': ('0', 'control', 'appr', '状态转换 / 属性变更需双人复核', 'bool', YN, '审核人不能是制单人', ()),
    # 盘点规则
    'wm_cnt_blind': ('0', 'count', 'way', '默认暗盘（录入时不显示账面数）', 'bool', YN, '', (W,)),
    'wm_cnt_freeze': ('location', 'count', 'way', '默认冻结方式', 'enum', {'none': '不冻结', 'location': '冻结盘点库位', 'warehouse': '全仓冻结'}, '', (W,)),
    'wm_cnt_freq_A': ('monthly', 'count', 'freq', 'A 类盘点频次', 'enum', PERIOD, '', (W,)),
    'wm_cnt_freq_B': ('quarterly', 'count', 'freq', 'B 类盘点频次', 'enum', PERIOD, '', (W,)),
    'wm_cnt_freq_C': ('halfyear', 'count', 'freq', 'C 类盘点频次', 'enum', PERIOD, '', (W,)),
    'wm_cnt_cycle_auto': ('1', 'count', 'job', '循环盘点按期自动生成盘点单', 'bool', YN, '', (W,)),
    'wm_cnt_lead_days': ('0', 'count', 'job', '提前 N 天生成盘点单', 'int', None, '', (W,)),
    'wm_cnt_recount_pct': ('5', 'count', 'diff', '复盘触发差异率 %', 'num', None, '盘点行差异率超过它触发复盘', (W, MT)),
    'wm_cnt_recount_qty': ('0', 'count', 'diff', '复盘触发差异数量', 'num', None, '0 = 不按数量', (W, MT)),
    'wm_cnt_max_round': ('3', 'count', 'diff', '最多盘点轮次', 'int', None, '初盘算第 1 轮', (W,)),
    'wm_cnt_verdict': ('last', 'count', 'diff', '复盘判定', 'enum', {'last': '以最后一轮为准', 'consistent': '两轮一致才采信，否则再复盘'}, '', (W,)),
    'wm_cnt_auto_adj': ('1', 'count', 'diff', '审核后自动生成盘盈 / 盘亏单', 'bool', YN, '', (W,)),
    'wm_cnt_target': ('98', 'count', 'diff', '账实相符率目标 %', 'num', None, '', (W,)),
    # 库存参数
    'wm_replen_auto': ('1', 'inv', 'replen', '后台按补货规则生成补货任务', 'bool', YN, '', (W,)),
    'wm_replen_round': ('box', 'inv', 'replen', '默认取整', 'enum', {'box': '整箱取整', 'none': '不取整'}, '', (W,)),
    'wm_avail_qc': ('0', 'inv', 'avail', '可用量计入待检', 'bool', YN, '', (W, MT)),
    'wm_avail_transit': ('0', 'inv', 'avail', '可用量计入在途', 'bool', YN, '', (W, MT)),
    'wm_avail_soft': ('1', 'inv', 'avail', '可用量扣减销售预留（软预留）', 'bool', YN, '', (W, MT)),
    'wm_tf_mode': ('one', 'inv', 'transfer', '默认调拨模式', 'enum', {'one': '一步调拨（调出即调入）', 'two': '两步调拨（调出 → 在途 → 调入）'}, '跨组织调拨总是两步', (W,)),
    'wm_tf_std_days': ('3', 'inv', 'transfer', '在途标准时效（天）', 'int', None, '超过即“超期未到”', (W,)),
    'wm_tf_overdue_alert': ('1', 'inv', 'transfer', '在途超期提醒', 'bool', YN, '', (W,)),
    'wm_cost_basis': ('doc', 'inv', 'cost', '入库计价取价', 'enum', {'doc': '单据单价优先，没有按移动平均', 'avg': '一律按移动平均', 'std': '标准成本'}, '其他入库 / 初始库存 / 盘盈的入库单价', ()),
    'wm_period_lock': ('1', 'inv', 'cost', '已月结期间禁止过账', 'bool', YN, '收发存汇总“期末结账”之后，单据日期在该期间的不能再过账', ()),
    'wm_jobs': ('1', 'inv', 'switch', '后台作业', 'bool', YN, '报表快照、补货、循环盘点、到期解冻、预警、设备模拟', ()),
    'wm_rpt_min': ('30', 'inv', 'switch', '报表快照刷新间隔（分钟）', 'int', None, '', ()),
    # 序列号控制
    'wm_sn_on': ('1', 'sn_ctrl', 'base', '序列号管理启用', 'bool', YN, '停用则本页全部规则不生效；只对勾选了“序列号管理”的物料生效', ()),
    'wm_sn_wm_prod_in': ('must', 'sn_ctrl', 'in', '生产入库', 'enum', SN_MODE, '动作：采集 / 生成（没录时按规则生成）', ()),
    'wm_sn_wm_misc_in': ('must', 'sn_ctrl', 'in', '其他入库', 'enum', SN_MODE, '动作：采集', ()),
    'wm_sn_wm_init': ('optional', 'sn_ctrl', 'in', '初始库存', 'enum', SN_MODE, '动作：采集', ()),
    'wm_sn_purchase_receipt': ('optional', 'sn_ctrl', 'in', '采购入库', 'enum', SN_MODE, '动作：采集（收货明细的序列号）', ()),
    'wm_sn_sales_return': ('optional', 'sn_ctrl', 'in', '销售退货入库', 'enum', SN_MODE, '动作：校验（必须是发出去的）', ()),
    'wm_sn_wm_misc_out': ('must', 'sn_ctrl', 'out', '其他出库', 'enum', SN_MODE, '动作：校验在库', ()),
    'wm_sn_wm_scrap': ('optional', 'sn_ctrl', 'out', '报废', 'enum', SN_MODE, '动作：注销', ()),
    'wm_sn_delivery_order': ('optional', 'sn_ctrl', 'out', '销售出库', 'enum', SN_MODE, '动作：校验在库 → 已交付', ()),
    'wm_sn_wm_transfer': ('follow', 'sn_ctrl', 'inner', '调拨', 'enum', SN_MODE, '动作：校验并改所在仓库', ()),
    'wm_sn_wm_move': ('follow', 'sn_ctrl', 'inner', '移库', 'enum', SN_MODE, '动作：校验并改所在库位', ()),
    'wm_sn_wm_assembly': ('optional', 'sn_ctrl', 'inner', '组装拆卸', 'enum', SN_MODE, '子件校验 / 成品采集', ()),
    # 序列号规则
    'wm_sn_scope': ('material', 'sn_rule', 'uniq', '唯一性范围', 'enum', {'global': '全局唯一', 'org': '库存组织内唯一', 'material': '物料内唯一', 'org_material': '组织内物料唯一'},
                    '有序列号在库时不允许改窄（全局 → 组织 / 物料）', ()),
    'wm_sn_check_at': ('post', 'sn_rule', 'uniq', '校验时点', 'enum', {'save': '保存明细时', 'post': '过账时'}, '', ()),
    'wm_sn_rule': ('', 'sn_rule', 'gen', '生成规则（编码规则编码）', 'text', None, '空 = 物料编码-年月日-4 位流水', ()),
    'wm_sn_reuse': ('0', 'sn_rule', 'gen', '注销后允许重用', 'bool', YN, '', ()),
    'wm_sn_states': ('in>out,in>delivered,out>delivered,out>in,delivered>in,delivered>service,service>in,service>scrapped,in>scrapped', 'sn_rule', 'state', '允许的状态流转', 'text', None,
                     'in 在库 / out 已出库 / delivered 已交付 / service 售后 / scrapped 已注销；逗号分隔的 原状态>新状态', ()),
    # 预警设置
    'wm_alert_exp_days': ('30', 'alert', 'th', '临期预警提前期（天）', 'int', None, '物料仓储策略 / 物料上的“临期预警天数”优先', (W, MT)),
    'wm_alert_stale_days': ('180', 'alert', 'th', '呆滞判定天数（无动销）', 'int', None, '', (W, MT)),
    'wm_alert_turn_min': ('2', 'alert', 'th', '低周转下限（年周转次数）', 'num', None, '', (W, MT)),
    'wm_alert_area_pct': ('90', 'alert', 'th', '库区占用率预警 %', 'num', None, '', (W,)),
    'wm_alert_on': ('1', 'alert', 'th', '预警推送', 'bool', YN, '每天一次：临期 / 过期、低于安全库存、在途超期、盘点逾期、库区满载', ()),
    'wm_alert_role': ('warehouse', 'alert', 'th', '接收角色', 'text', None, '消息通道在 系统 › 消息通道 配置', ()),
    'wm_alert_safety': ('material.safety_stock', 'alert', 'ref', '低于安全库存', 'ref', None, '阈值来源：物料 › 安全库存（计划参数）', ()),
    'wm_alert_transit': ('wm_tf_std_days', 'alert', 'ref', '在途超期', 'ref', None, '阈值来源：库存参数 › 在途标准时效', ()),
    'wm_alert_count': ('wm_cycle_plan', 'alert', 'ref', '循环盘点逾期', 'ref', None, '阈值来源：盘点规则 › 盘点频次', ()),
    # 设备对接
    'wm_rcs_mode': ('sim', 'device', 'conn', '对接方式', 'enum', {'off': '不对接（人工作业）', 'sim': '内置模拟 RCS（演示 / 联调）', 'connector': '集成中心连接器'}, '', ()),
    'wm_rcs_op_send': ('', 'device', 'conn', '下发任务操作编码', 'text', None, '集成中心 › 连接器操作的编码（POST 任务）', ()),
    'wm_rcs_op_cancel': ('', 'device', 'conn', '取消任务操作编码', 'text', None, '', ()),
    'wm_rcs_op_status': ('', 'device', 'conn', '查询任务状态操作编码', 'text', None, '', ()),
    'wm_rcs_op_zone': ('', 'device', 'conn', '区域管控指令操作编码', 'text', None, '', ()),
    'wm_rcs_op_robots': ('', 'device', 'conn', '机器人状态查询操作编码', 'text', None, '', ()),
    'wm_rcs_token': ('', 'device', 'conn', '回调口令', 'text', None, '设了以后 RCS 回调要带请求头 X-RCS-Token', ()),
    'wm_rcs_prio': ('5', 'device', 'task', '默认优先级（1 最高）', 'int', None, '', ()),
    'wm_rcs_timeout_min': ('10', 'device', 'task', '回报超时（分钟）', 'int', None, '执行中超过它没回报 → “回报超时”页签', ()),
    'wm_rcs_sim_secs': ('20', 'device', 'task', '模拟每步耗时（秒）', 'int', None, '', ()),
    'wm_rcs_post_check': ('1', 'device', 'post', '终点与计划一致才过账', 'bool', YN, '不一致转“待人工确认”', ()),
}


def _ovr(c, key, wh=None, mtype=None, doc=None):
    t = TABLES['wm_param_ovr']
    rows = [dict(r) for r in c.execute(sa.select(t).where(t.c.key == key)).mappings()]
    best, score = None, -1
    for r in rows:
        s = 0
        for f, v in (('warehouse', wh), ('mtype', mtype), ('doc', doc)):
            if r[f] not in (None, ''):
                if v is None or str(r[f]) != str(v):
                    s = -1
                    break
                s += 1
        if s > score:
            best, score = r, s
    return best['value'] if best is not None and score >= 0 else None


def p(c, key, wh=None, mtype=None, doc=None) -> str:
    if wh is not None or mtype is not None or doc is not None:
        v = _ovr(c, key, wh, mtype, doc)
        if v not in (None, ''):
            return str(v)
    v = db.setting(c, key)
    return PARAMS[key][0] if v in (None, '') else str(v)


def on(c, key, **kw) -> bool:
    return p(c, key, **kw) == '1'


def pf(c, key, **kw) -> float:
    try:
        return float(p(c, key, **kw))
    except ValueError:
        return float(PARAMS[key][0] or 0)


def pi(c, key, **kw) -> int:
    return int(pf(c, key, **kw))


def plist(c, key, **kw) -> list:
    return [x.strip() for x in p(c, key, **kw).split(',') if x.strip()]


def describe(c, page=None) -> list:
    t = TABLES['wm_param_ovr']
    ovr = {}
    for r in c.execute(sa.select(t)).mappings():
        ovr.setdefault(r['key'], []).append({'id': r['id'], 'warehouse': r['warehouse'], 'mtype': r['mtype'], 'doc': r['doc'], 'value': r['value']})
    out = []
    for k, (d, pg, g, lab, typ, opts, desc, scope) in PARAMS.items():
        if page and pg != page:
            continue
        v = p(c, k)
        if v and secretfields.setting_secret(k):          # 回调口令：只告诉有没有设置
            v = secretfields.MASK
        out.append({'key': k, 'value': v, 'default': d, 'page': pg, 'page_label': _tr(PAGES[pg]), 'group': g, 'group_label': _tr(GROUPS[pg][g]), 'label': _tr(lab),
                    'type': typ, 'options': {a: _tr(b) for a, b in opts.items()} if opts else None, 'desc': _tr(desc) if desc else '', 'scope': list(scope),
                    'editable': typ != 'ref', 'builtin': True, 'changed': v != d, 'status': _tr('生效'), 'overrides': ovr.get(k, [])})
    return out


def validate(c, key, value):
    if key not in PARAMS:
        raise HTTPException(400, _tr('没有这个参数：{k}', k=key))
    d, pg, g, lab, typ, opts, desc, scope = PARAMS[key]
    v = '' if value is None else str(value).strip()
    if typ == 'ref':
        raise HTTPException(400, _tr('“{l}”引用别处的阈值，在来源页面修改', l=_tr(lab)))
    if typ in ('bool', 'enum') and v not in (opts or {}):
        raise HTTPException(400, _tr('“{l}”的取值不对：{v}', l=_tr(lab), v=v))
    if typ in ('int', 'num') and v != '':
        try:
            float(v)
        except ValueError:
            raise HTTPException(400, _tr('“{l}”要填数字', l=_tr(lab)))
    if key == 'wm_sn_scope':
        _check_sn_narrow(c, p(c, key), v)
    return v


def _check_sn_narrow(c, old, new):
    """唯一性范围是序列号体系的地基：有序列号在库时不允许改窄。"""
    width = {'global': 3, 'org': 2, 'material': 1, 'org_material': 0}
    if width.get(new, 0) >= width.get(old, 0):
        return
    t = TABLES['part']
    if 'wm_state' in t.c and c.execute(sa.select(sa.func.count()).select_from(t).where(t.c.wm_state == 'in')).scalar():
        raise HTTPException(409, _tr('有序列号在库，唯一性范围不能从“{a}”改窄为“{b}”', a=_tr(PARAMS['wm_sn_scope'][5][old]), b=_tr(PARAMS['wm_sn_scope'][5][new])))


def save(c, body: dict, user=None):
    for k, v in (body or {}).items():
        if v == secretfields.MASK and secretfields.setting_secret(k):          # 没改
            continue
        val = validate(c, k, v)
        db.set_setting(c, k, val, _tr(PARAMS[k][3])[:190])


def reset(c, page):
    if page not in PAGES:
        raise HTTPException(400, _tr('没有这个参数页：{p}', p=page))
    st = TABLES['setting']
    keys = [k for k, x in PARAMS.items() if x[1] == page and x[4] != 'ref']
    c.execute(st.delete().where(st.c.key.in_(keys)))
    t = TABLES['wm_param_ovr']
    c.execute(t.delete().where(t.c.key.in_(keys)))
    return len(keys)
