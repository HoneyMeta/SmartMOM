"""仓储物流（wms 主题，代码包 smartmom/wm）的实体：库存状态 / 收发类型 / 物料品牌 / 物料赋码 / 物料仓储策略 / 参数覆盖、状态库存与货主库存叠加账、
入库单据（生产入库、其他入库、初始库存单）、出库单据（其他出库、报废单）、库存调整（直接调拨、调拨申请、在途、移库、调整、状态转换、组装拆卸、属性变更、
库存冻结）、盘点（方案、盘点单、复盘、盘盈盘亏、循环盘点计划、差异报告）、作业任务（收货、上架、波次、拣货、发货、补货规则 / 补货、搬运）、
设备作业（机器人、告警、区域管控、接口日志、点位映射）、查询与报表快照（可用库存、呆滞、周转、ABC、在途差异、库龄、安全库存、收发存、效期预警、批次台账、特殊库存）；
并给已有实体补字段（库存 = 即时库存、出入库记录、仓库启用 / 初始化、库区、库位、物料品牌、工厂 = 库存组织、料箱 = 载具、包装规则 = 箱规、一件一码 = 序列号台账、
销售退货 / 退供应商 / 委外发料 / 委外退货 / 委外入库的仓储字段）。

schema.py 在建表之前调用 extend(ENTITIES)。说明见 docs/dev/wms.md；迁移 migrations/v0790_wms.py。所有实体在模块“仓储物流”（权限键 warehouse）。
"""
from .i18n import _tr
from .schema import B, CODE, D, DT, E, EN, I, J, N, NAME, R, S, T  # noqa: F401  （schema 正在初始化：这里只取它已定义的辅助函数）

M = '仓储物流'
MODULES: dict = {}
ROLE_GRANTS = {
    'qc': ['warehouse.wm_status_conv.*', 'warehouse.wm_freeze.*', 'warehouse.wm_prod_in.read', 'warehouse.wm_scrap.read', 'warehouse.wm_expiry.*',
           'warehouse.stock.read', 'warehouse.wm_lot_ledger.*'],
    'planner': ['warehouse.wm_transfer_req.*', 'warehouse.wm_avail.*', 'warehouse.wm_rpt_safety.read'],
    'leader': ['warehouse.wm_prod_in.*', 'warehouse.wm_prod_in_line.*'],
    'maint': ['warehouse.wm_misc_out.*', 'warehouse.wm_misc_out_line.*', 'warehouse.wm_carry.*', 'warehouse.wm_robot.*', 'warehouse.wm_dev_alarm.*', 'warehouse.wm_zone_ctrl.*'],
    'finance': ['warehouse.wm_rpt_io.*', 'warehouse.wm_scrap.approve', 'warehouse.wm_count_adj.approve', 'warehouse.wm_special.*'],
    'sales': ['warehouse.wm_avail.read', 'warehouse.wm_ship_task.read'],
    'buyer': ['warehouse.wm_rcv_task.read', 'warehouse.wm_special.read'],
}

# ───────────────────────── 公共枚举 ─────────────────────────
DOC_ST = {'draft': '草稿', 'submitted': '已提交', 'approved': '已审核', 'void': '已作废'}
APPR = {'none': '无需审批', 'pending': '审批中', 'approved': '已批准', 'rejected': '已驳回', 'withdrawn': '已撤回'}
EXEC = {'todo': '未执行', 'partial': '部分执行', 'done': '已完成'}
CLOSE = {'open': '未关闭', 'closed': '已关闭', 'final': '最终关闭'}
FRZ = {'normal': '正常', 'frozen': '已冻结'}
STATE = {'good': '良品', 'qc': '待检', 'ng': '不良', 'frozen': '冻结', 'transit': '在途'}
OWNER = {'own': '自有', 'consign': '寄售（供应商）', 'customer': '客供', 'outsource': '委外在外'}
INSP = {'pending': '待检', 'inspecting': '检验中', 'ok': '合格', 'concession': '让步接收', 'ng': '不合格'}
PRIO = {'low': '低', 'mid': '中', 'high': '高', 'urgent': '紧急'}
MTYPE = {'raw': '原材料', 'semi': '半成品', 'fg': '成品', 'aux': '辅料', 'consumable': '易耗品'}
TASK = {'todo': '待作业', 'doing': '作业中', 'hold': '异常挂起', 'done': '已完成', 'cancelled': '已取消'}
CARRY = {'pending': '待下发', 'sent': '已下发', 'running': '执行中', 'paused': '待继续', 'manual': '待人工确认', 'done': '已完成', 'cancelled': '已取消',
         'error': '下发异常'}
WORK_MODE = {'manual': '人工', 'device': '设备搬运'}
ABC = {'A': 'A', 'B': 'B', 'C': 'C'}
HEALTH = {'ok': '正常', 'low': '低于安全库存', 'over': '超储', 'stale': '呆滞', 'near': '临期'}
SETTLE = {'none': '未结算', 'partial': '部分结算', 'done': '已结算'}
LOT_LEVEL = {'none': '不管控', 'optional': '可选批次', 'must': '必须批次', 'fixed': '必须指定批次'}
ISSUE_RULE = {'fifo': 'FIFO 先进先出', 'fefo': 'FEFO 先到期先出', 'lifo': 'LIFO 后进先出', 'fixed': '必须指定批次'}
TRANSIT_ST = {'wait_out': '待调出', 'transit': '在途', 'partial': '部分调入', 'done': '已调入', 'diff': '差异待处理'}
COUNT_PROG = {'todo': '待盘', 'counting': '盘点中', 'recount': '待复盘', 'entered': '已录入', 'posted': '已过账'}
DIFF_REASON = {'miscount': '错盘 / 漏盘', 'unrecorded': '出入库未登记', 'damage': '损坏 / 丢失', 'unit': '单位换算错误', 'location': '放错库位', 'other': '其他'}
PERIOD = {'once': '一次性', 'weekly': '每周', 'monthly': '每月', 'quarterly': '每季', 'halfyear': '每半年', 'yearly': '每年'}

# 单据类型（字典“单据类型”的预置子类型：MI 其他入库 4 / MO 其他出库 4 / TF 调拨 3 / CT 盘点 2）
MI_TYPE = {'other': '其他入库', 'borrow_back': '借出归还入库', 'sample': '样品 / 赠品入库', 'org_in': '组织间调入'}
MO_TYPE = {'use': '领用出库', 'lend': '借出出库', 'spare': '设备备件领用', 'other': '其他出库'}
TF_TYPE = {'one': '一步调拨', 'two': '两步调拨', 'org': '跨组织调拨'}
CT_TYPE = {'full': '全盘', 'cycle': '循环盘点'}
SCRAP_REASON = {'quality': '质量不良', 'expired': '过期失效', 'damage': '搬运损坏', 'obsolete': '呆滞淘汰', 'other': '其他'}


def _h(code_label, auto, *, wh=_tr('仓库'), date=_tr('单据日期'), dtype=None, dtype_label=_tr('单据类型'), extra=()):
    """单据表头：编号、单据类型、日期、仓库 + 业务字段 + 五维状态 + 组织 + 币别 + 合计。"""
    f = [CODE(code_label, auto=auto)]
    if dtype:
        f.append(EN('doc_type', dtype_label, dtype, default=next(iter(dtype)), req=True))
    f.append(D('doc_date', date, req=True))
    if wh:
        f.append(R('warehouse', wh, 'warehouse', req=True))
    f += list(extra)
    f += [EN('status', _tr('单据状态'), DOC_ST, default='draft', ro=True), EN('appr_status', _tr('审批状态'), APPR, default='none', ro=True),
          EN('exec_status', _tr('执行状态'), EXEC, default='todo', ro=True), EN('close_status', _tr('关闭状态'), CLOSE, default='open', ro=True, list=False),
          EN('frz_status', _tr('冻结状态'), FRZ, default='normal', ro=True, list=False), S('approver', _tr('审批人'), ro=True, list=False),
          DT('approved_at', _tr('审批时间'), ro=True, list=False), S('posted_by', _tr('确认人'), ro=True, list=False), DT('posted_at', _tr('确认时间'), ro=True, list=False),
          R('inv_org', _tr('库存组织'), 'plant', list=False), R('dept', _tr('责任部门'), 'org_unit', list=False), R('keeper', _tr('仓管员'), 'employee', list=False),
          R('project', _tr('项目'), 'project', list=False), S('currency', _tr('币种'), default='CNY', list=False), N('rate', _tr('折算汇率'), default=1, list=False),
          I('line_count', _tr('明细行数'), ro=True, default=0, list=False), N('qty_total', _tr('数量合计'), ro=True, default=0), N('amount', _tr('成本金额'), ro=True, default=0),
          N('base_amount', _tr('本位币金额'), ro=True, default=0, list=False), T('remark', _tr('备注'))]
    return f


def _red():
    return [R('red_of', _tr('红冲原单'), None, list=False), S('red_code', _tr('红冲单号'), ro=True, list=False), S('red_reason', _tr('冲销原因'), list=False),
            B('is_red', _tr('红字单据'), ro=True, default=False, list=False)]


def _lstat():
    return [I('lot_n', _tr('涉及批次数'), ro=True, default=0, list=False), I('loc_n', _tr('涉及库位数'), ro=True, default=0, list=False),
            I('sn_n', _tr('序列号条数'), ro=True, default=0, list=False), D('near_expiry', _tr('最近到期日'), ro=True, list=False)]


def _l(parent, *mid, state=True, wh=True, sns=True, cost=True, lot=True):
    """明细行：上级单据、行号、物料、数量、仓库 / 库区 / 库位、批次、库存状态、效期、成本、序列号、备注。"""
    f = [R('doc', _tr('单据'), parent, req=True), I('seq', _tr('行号')), R('material', _tr('物料'), 'material', req=True), N('qty', _tr('数量'), req=True), S('unit', _tr('单位'), ro=True)]
    f += list(mid)
    if wh:
        f += [R('warehouse', _tr('仓库'), 'warehouse'), R('area', _tr('库区'), 'storage_area', list=False), R('location', _tr('库位'), 'location')]
    if lot:
        f += [S('lot', _tr('批次号')), D('mfg_date', _tr('生产日期'), list=False), D('expiry', _tr('到期日期'), list=False)]
    if state:
        f.append(EN('state', _tr('库存状态'), STATE, default='good'))
    if cost:
        f += [N('unit_cost', _tr('单位成本')), N('amount', _tr('成本金额'), ro=True)]
    if sns:
        f.append(T('sns', _tr('序列号'), hint=_tr('每行一个或用逗号分隔；物料启用序列号管理时按“序列号控制”校验')))
    f.append(S('remark', _tr('备注'), list=False))
    return f


ENTITIES_WM = [
    # ───────────────────────── 基础数据 ─────────────────────────
    E('wm_stock_status', '库存状态', M, [
        CODE('状态编码'), NAME('状态名称'), EN('base', '基础状态', STATE, default='good', req=True), B('can_sell', '可销售', default=True),
        B('can_buy', '可采购', default=True), B('can_move', '可移动', default=True), B('in_avail', '计入可用量', default=True), B('can_issue', '可发出', default=True),
        B('enabled', '启用', default=True), B('builtin', '系统内置', ro=True, default=False), S('remark', '备注')], order='code'),
    E('wm_rd_type', '收发类型', M, [
        CODE('分类编码'), NAME('分类名称'), EN('direction', '出入库方向', {'in': '入库', 'out': '出库', 'move': '库内移动', 'adjust': '调整', 'none': '不影响数量'},
                                        default='in', req=True), S('category', '事务分类', hint='如 采购 / 生产 / 销售 / 委外 / 调拨 / 盘点 / 其他'),
        S('match', '流水原因匹配', list=False, hint='出入库记录的原因包含这些词时归到本类（逗号分隔）'), B('affect_avail', '影响可用量', default=True),
        I('txn_n', '事务数', ro=True, default=0), B('enabled', '启用', default=True), B('builtin', '系统内置', ro=True, default=False), S('remark', '说明')], order='code'),
    E('wm_brand', '物料品牌', M, [CODE('品牌编码'), NAME('品牌名称'), S('en_name', '英文名称', list=False), S('owner', '品牌方', list=False),
                              EN('source', '来源', {'manual': '手工', 'plm': 'PLM 物料主档'}, default='manual'), I('items_n', '关联物料数', ro=True, default=0),
                              B('enabled', '启用', default=True), S('remark', '备注')], order='code'),
    E('wm_barcode', '物料赋码', M, [
        S('code', '条码', req=True, unique=True, search=True),
        EN('fmt', '条码格式', {'code128': 'Code128', 'qr': 'QR 二维码', 'datamatrix': 'DataMatrix', 'ean13': 'EAN-13'}, default='code128', req=True),
        EN('btype', '条码类型', {'material': '物料码', 'lot': '批次码', 'box': '箱码', 'pallet': '托码', 'location': '库位码', 'sn': '序列号码'}, default='material', req=True),
        S('content', '条码内容'), S('biz_code', '业务编码', search=True), S('biz_name', '业务名称'), R('material', '物料', 'material', list=False),
        S('mtype', '物料类型', list=False), S('unit', '单位', list=False), R('template', '标签模板', 'label_template'), I('printed', '已打印次数', ro=True, default=0),
        B('active', '是否生效', default=True), D('active_date', '生效日期'), S('created_by', '创建人', ro=True), S('remark', '备注', list=False)],
      actions={'activate': '生效', 'deactivate': '失效', 'print': '打印'}),
    E('wm_mat_policy', '物料仓储策略', M, [
        CODE('策略编码', auto='CL{n:04}'), R('material', '物料', 'material', req=True), R('inv_org', '库存组织', 'plant', req=True),
        EN('abc', 'ABC 分类', ABC, list=False), N('safety', '安全库存', ro=True, list=False), N('max_stock', '最高库存', ro=True, list=False),
        N('reorder', '再订货点', ro=True, list=False), N('eoq', '经济批量', ro=True, list=False), N('lead_ref', '参考补货提前期 天', ro=True, list=False),
        N('unit_cost', '单位成本', ro=True, list=False), N('safety_amount', '安全库存金额', ro=True, list=False), N('max_amount', '最高库存金额', ro=True, list=False),
        EN('origin', '采购来源地', {'local': '本地采购', 'domestic': '国内采购', 'import': '进口'}, default='local', req=True), B('imported', '是否进口', default=False),
        I('lead_min', '提前期下限 天', list=False), I('lead_max', '提前期上限 天', list=False),
        EN('issue_rule', '发料规则', ISSUE_RULE, default='fifo', req=True),
        EN('lot_alloc', '批次分配方式', {'auto': '系统自动分配', 'manual': '人工指定', 'single': '单批次优先'}, default='auto'),
        N('over_pct', '超发容差 %', default=0), B('allow_neg', '允许负库存', default=True),
        EN('count_freeze', '盘点冻结策略', {'none': '不冻结', 'location': '冻结库位', 'warehouse': '全仓冻结'}, default='location'),
        EN('count_cycle', '盘点周期', PERIOD, default='quarterly'), EN('lot_level', '批次管控级别', LOT_LEVEL, default='optional'),
        I('warn_days', '效期预警提前期 天'), I('shelf_days', '保质期 天'), B('enabled', '启用', default=True), D('eff_date', '生效日期'),
        R('owner', '责任人', 'employee', list=False), S('created_by', '创建人', ro=True, list=False), T('remark', '说明')],
      actions={'sync_plan': '同步计划参数'}),
    E('wm_param_ovr', '仓储参数覆盖', M, [
        S('key', '参数编码', req=True, search=True), R('warehouse', '仓库', 'warehouse'), S('mtype', '物料类型', hint='raw / semi / fg / aux / consumable'),
        S('doc', '适用单据', hint='单据实体名，如 wm_misc_out'), S('value', '覆盖值', req=True), S('by', '最后修改人', ro=True), S('remark', '说明', list=False)],
      order='key', menu=False),

    # 状态库存 / 货主库存叠加账（良品 = 在库 − 其他状态；自有 = 在库 − 寄售 / 客供）
    E('wm_stock_state', '状态库存', M, [
        R('material', '物料', 'material'), R('warehouse', '仓库', 'warehouse'), R('location', '库位', 'location'), S('lot', '批次'),
        EN('state', '库存状态', STATE), N('qty', '数量'), S('ref', '最近单据'), DT('updated', '更新时间')], internal=True, order='-id'),
    E('wm_stock_owner', '货主库存', M, [
        R('material', '物料', 'material'), R('warehouse', '仓库', 'warehouse'), R('location', '库位', 'location'), S('lot', '批次'),
        EN('owner_type', '货主类型', OWNER), S('owner', '货主编码'), S('owner_name', '货主名称'), N('qty', '数量'), S('ref', '最近单据'), DT('updated', '更新时间')],
      internal=True, order='-id'),
    E('wm_state_log', '状态流水', M, [
        DT('time', '时间'), R('material', '物料', 'material'), R('warehouse', '仓库', 'warehouse'), R('location', '库位', 'location'), S('lot', '批次'),
        S('dim', '维度'), S('from_v', '变更前'), S('to_v', '变更后'), N('qty', '数量'), S('ref', '单据'), S('who', '经办')], internal=True, order='-id'),

    # ───────────────────────── 入库单据 ─────────────────────────
    E('wm_prod_in', '生产入库单', M, _h('入库单号', 'SR{d}{n:03}', wh='入库仓库', date='入库日期',
                                      dtype={'normal': '生产入库', 'byproduct': '副产品入库', 'rework': '返修品入库'}, extra=(
        R('work_order', '生产工单', 'work_order', req=True), R('report', '报工单', 'report'), R('wms_request', '入库申请', 'wms_request', list=False),
        R('workshop', '加工部', 'workshop'), N('pass_rate', '合格率 %', ro=True), N('qty_scrap', '报废数量', ro=True, default=0),
        R('default_area', '默认库区', 'storage_area', list=False), B('urgent', '急料', default=False), B('to_qc', '入待检', ro=True, default=False),
        R('insp_record', '成品检验单', 'insp_record', ro=True, list=False), S('voucher_no', '会计凭证号', list=False))) + _lstat(),
      children=[('wm_prod_in_line', 'doc')]),
    E('wm_prod_in_line', '入库明细', M, _l('wm_prod_in', N('qty_accept', '验收数量', list=False), N('qty_scrap', '报废数量', default=0, list=False),
                                           N('qty_reject', '验退数量', default=0, list=False), B('urgent', '急料', list=False),
                                           R('insp_record', '检验单', 'insp_record', ro=True, list=False)), menu=False, order='seq'),
    E('wm_misc_in', '其他入库单', M, _h('入库单号', 'QR{d}{n:03}', wh='入库仓库', dtype=MI_TYPE, extra=(
        S('reason', '入库原因'), S('src_code', '来源单号'), R('default_area', '默认库区', 'storage_area', list=False), R('default_loc', '默认库位', 'location', list=False),
        S('lot_rule', '批号规则编码', list=False, hint='启用的编码规则的名称；空 = 单号-行号'),
        EN('lot_gen', '批次生成规则', {'manual': '手工录入', 'auto': '按规则自动生成', 'source': '沿用来源批次'}, default='manual', list=False),
        S('biz', '适用业务', list=False), S('from_unit', '转出单位', list=False), S('to_unit', '转入单位', list=False), S('handover', '交接人', list=False),
        EN('owner_type', '货主类型', OWNER, default='own'), S('owner', '货主编码', list=False), B('urgent', '急料', default=False),
        S('voucher_no', '会计凭证号', list=False))) + _red() + _lstat(),
      children=[('wm_misc_in_line', 'doc')]),
    E('wm_misc_in_line', '入库明细', M, _l('wm_misc_in', S('rd_type', '收发类型', list=False), EN('owner_type', '货主类型', OWNER, list=False)), menu=False, order='seq'),
    E('wm_init', '初始库存单', M, _h('初始库存单号', 'QC{d}{n:03}', wh='仓库') + [S('auditor', '审核人', ro=True), DT('audited_at', '审核时间', ro=True)],
      children=[('wm_init_line', 'doc')]),
    E('wm_init_line', '期初明细', M, [
        R('doc', '初始库存单', 'wm_init', req=True), I('seq', '行号'), R('material', '物料', 'material', req=True), S('unit', '单位', ro=True),
        R('location', '库位', 'location'), S('ext_place', '外部地点', list=False), EN('owner_type', '货主类型', OWNER, default='own', req=True),
        S('owner_code', '货主编码', list=False), S('owner_name', '货主名称', list=False), EN('state', '库存状态', STATE, default='good', req=True),
        T('sns', '序列号'), S('lot', '批次号'), D('mfg_date', '生产日期', list=False), D('expiry', '到期日期', list=False), N('qty', '期初数量', req=True),
        N('unit_cost', '单位成本'), N('amount', '期初金额', ro=True), S('remark', '备注', list=False)], menu=False, order='seq'),

    # ───────────────────────── 出库单据 ─────────────────────────
    E('wm_misc_out', '其他出库单', M, _h('出库单号', 'QK{d}{n:03}', wh='出库仓库', dtype=MO_TYPE, extra=(
        S('purpose', '用途'), S('receiver', '领用人'), S('src_code', '来源单号'), R('default_area', '默认库区', 'storage_area', list=False),
        R('default_loc', '默认库位', 'location', list=False), R('repair_order', '维修 / 保养工单', 'repair_order', list=False), R('equipment', '设备', 'equipment', list=False),
        B('eam_back', '回写 EAM', default=True, list=False), EN('pick_rule', '拣货策略', ISSUE_RULE, default='fifo', list=False), S('biz', '适用业务', list=False),
        S('from_unit', '转出单位', list=False), S('to_unit', '转入单位', list=False), S('handover', '交接人', list=False), EN('owner_type', '货主类型', OWNER, default='own'),
        N('net_kg', '净重(kg)', ro=True, list=False), N('gross_kg', '毛重(kg)', ro=True, list=False), S('voucher_no', '会计凭证号', list=False),
        R('wave', '波次', 'wm_wave', ro=True, list=False))) + _red() + _lstat(),
      children=[('wm_misc_out_line', 'doc')]),
    E('wm_misc_out_line', '出库明细', M, _l('wm_misc_out', N('net_kg', '净重(kg)', list=False), N('tare_kg', '皮重(kg)', list=False), N('gross_kg', '毛重(kg)', list=False),
                                            S('purpose', '用途', list=False), S('receiver', '领用人', list=False), S('rd_type', '收发类型', list=False),
                                            N('qty_alloc', '已分配', ro=True, default=0, list=False), N('qty_done', '已出库', ro=True, default=0, list=False)),
      menu=False, order='seq'),
    E('wm_scrap', '报废单', M, _h('报废单号', 'BF{d}{n:03}', wh='报废仓库', extra=(
        S('applicant', '申请人'), EN('reason', '报废原因', SCRAP_REASON, default='quality', req=True), R('resp_dept', '责任部门', 'org_unit', req=True), B('recoverable', '可否追偿', default=False),
        R('ncr', '关联 NCR', 'ncr'), S('cost_account', '成本归集科目', req=True), R('cost_center', '成本中心', 'cost_center', list=False),
        I('appr_level', '审批级别', ro=True), S('appr_chain', '审批链', ro=True), I('appr_done', '已批级数', ro=True, default=0, list=False),
        N('weight_total', '报废重量', ro=True, default=0))),
      children=[('wm_scrap_line', 'doc')]),
    E('wm_scrap_line', '报废明细', M, _l('wm_scrap', N('unit_kg', '单重', list=False), N('weight', '报废重量', ro=True, list=False), S('dispose', '处置说明', list=False)),
      menu=False, order='seq'),

    # ───────────────────────── 库存调整 ─────────────────────────
    E('wm_transfer', '直接调拨单', M, _h('调拨单号', 'DB{d}{n:03}', wh=None, dtype=TF_TYPE, dtype_label='调拨类型', extra=(
        R('from_wh', '调出仓库', 'warehouse', req=True), R('to_wh', '调入仓库', 'warehouse', req=True), R('to_org', '调入组织', 'plant', list=False),
        EN('cost_mode', '成本结算方式', {'cost': '按成本价', 'price': '按调拨价', 'none': '不结算'}, default='cost', list=False),
        EN('transit', '在途进度', TRANSIT_ST, default='wait_out', ro=True), D('eta', '预计到货日'), D('out_date', '调出日期', ro=True), D('in_date', '调入日期', ro=True),
        I('transit_days', '在途天数', ro=True, default=0), S('carrier', '承运商'), EN('resp', '在途责任方', {'carrier': '承运商', 'out': '调出方', 'in': '调入方'}, default='carrier', list=False),
        S('biz', '适用业务', list=False), S('from_unit', '转出单位', list=False), S('to_unit', '转入单位', list=False), S('handover', '交接人', list=False),
        N('qty_out', '已调出', ro=True, default=0), N('qty_in', '已调入', ro=True, default=0), N('qty_transit', '在途数量', ro=True, default=0),
        N('qty_loss', '在途损耗', ro=True, default=0), R('req', '调拨申请', 'wm_transfer_req', ro=True, list=False), EN('owner_type', '货主类型', OWNER, default='own', list=False))) + _red(),
      children=[('wm_transfer_line', 'doc'), ('wm_transit', 'transfer')]),
    E('wm_transfer_line', '调拨明细', M, [
        R('doc', '调拨单', 'wm_transfer', req=True), I('seq', '行号'), R('material', '物料', 'material', req=True), N('qty', '数量', req=True), S('unit', '单位', ro=True),
        N('qty_out', '已调出', ro=True, default=0), N('qty_in', '已调入', ro=True, default=0), N('qty_transit', '在途数量', ro=True, default=0),
        N('qty_loss', '在途损耗', ro=True, default=0), R('from_loc', '调出库位', 'location'), R('to_loc', '调入库位', 'location'), S('lot', '批次号'),
        EN('state', '库存状态', STATE, default='good'), N('unit_cost', '单位成本'), N('amount', '成本金额', ro=True), T('sns', '序列号'),
        R('req_line', '申请行', 'wm_transfer_req_line', ro=True, list=False), S('remark', '备注', list=False)], menu=False, order='seq'),
    E('wm_transfer_req', '调拨申请单', M, _h('申请单号', 'DS{d}{n:03}', wh=None, date='申请日期',
                                          dtype={'normal': '常规调拨', 'urgent': '紧急补货', 'return': '退库调拨'}, dtype_label='申请类型', extra=(
        R('from_wh', '申请调出仓库', 'warehouse', req=True), R('to_wh', '申请调入仓库', 'warehouse', req=True), D('need_date', '需求日期', req=True),
        EN('priority', '优先级', PRIO, default='mid'), S('reason', '申请原因'), N('qty_approved', '批准数量', ro=True, default=0), S('transfer_codes', '关联调拨单号', ro=True),
        B('pushed', '已下推', ro=True, default=False), EN('owner_type', '货主类型', OWNER, default='own', list=False))),
      children=[('wm_transfer_req_line', 'doc')]),
    E('wm_transfer_req_line', '申请明细', M, [
        R('doc', '申请单', 'wm_transfer_req', req=True), I('seq', '行号'), R('material', '物料', 'material', req=True), N('qty', '数量', req=True), S('unit', '单位', ro=True),
        R('area', '库区', 'storage_area', list=False), R('location', '库位', 'location', list=False), S('lot', '批次号'), EN('state', '库存状态', STATE, default='good'),
        N('unit_cost', '单位成本', ro=True), N('amount', '成本金额', ro=True), N('qty_approved', '批准数量'), N('qty_pushed', '已下推数量', ro=True, default=0),
        N('qty_left', '剩余可下推', ro=True, default=0), B('closed', '行关闭', default=False), S('remark', '备注', list=False)], menu=False, order='seq'),
    E('wm_transit', '在途库存', M, [
        CODE('在途记录号', auto='ZT{d}{n:04}'), EN('ttype', '在途类型', {'transfer': '调拨在途', 'purchase': '采购在途', 'sales': '销售在途'}, default='transfer'),
        R('transfer', '调拨单', 'wm_transfer', list=False), R('transfer_line', '调拨行', 'wm_transfer_line', list=False), S('src_code', '来源单号', search=True),
        EN('logistics', '物流状态', {'wait': '待发运', 'transit': '在途', 'arrived': '已抵达', 'cleared': '已清关'}, default='transit'),
        EN('progress', '接收进度', TRANSIT_ST, default='transit'), R('from_wh', '发出仓库', 'warehouse'), R('to_wh', '接收仓库', 'warehouse'),
        R('material', '物料', 'material'), S('lot', '批次号'), EN('state', '库存状态', STATE, default='transit', list=False), N('qty_out', '发出数量'),
        N('qty_in', '已接收', default=0), N('qty_transit', '在途数量', default=0), N('qty_loss', '在途损耗', default=0), D('out_date', '发出日期'), D('eta', '预计到货日'),
        I('std_days', '标准时效 天', list=False), I('transit_days', '在途天数', default=0), I('overdue_days', '超期天数', default=0),
        EN('age_band', '在途账龄档', {'d7': '7 天内', 'd30': '8~30 天', 'd60': '31~60 天', 'd60p': '60 天以上'}, list=False), S('carrier', '承运商'),
        EN('resp', '在途责任方', {'carrier': '承运商', 'out': '调出方', 'in': '调入方'}, default='carrier'), EN('owner_type', '货主类型', OWNER, default='own', list=False),
        N('unit_cost', '单位成本'), N('amount', '在途金额'), DT('chased_at', '最近催货', list=False), S('remark', '备注', list=False)],
      internal=True, order='-id', actions={'diff': '登记在途差异', 'chase': '催货提醒'}),
    E('wm_move', '移库单', M, _h('移库单号', 'YK{d}{n:03}', wh='移库仓库', date='移库日期',
                               dtype={'normal': '常规移库', 'urgent': '紧急腾位', 'merge': '合并库位', 'adjust': '上架调整'}, dtype_label='移库类型', extra=(
        S('reason', '移库原因', req=True), R('from_area', '移出库区', 'storage_area', list=False), R('from_loc', '移出库位', 'location', list=False),
        R('to_area', '移入库区', 'storage_area', list=False), R('to_loc', '移入库位', 'location', list=False), B('cross_area', '跨库区移动', ro=True, default=False),
        I('txn_n', '生成流水条数', ro=True, default=0, list=False))),
      children=[('wm_move_line', 'doc')]),
    E('wm_move_line', '移库明细', M, [
        R('doc', '移库单', 'wm_move', req=True), I('seq', '行号'), R('material', '物料', 'material', req=True), S('unit', '单位', ro=True), S('lot', '批次号'),
        EN('state', '库存状态', STATE, default='good'), R('from_area', '移出库区', 'storage_area', list=False), R('from_loc', '移出库位', 'location', req=True),
        R('to_area', '移入库区', 'storage_area', list=False), R('to_loc', '移入库位', 'location', req=True), N('qty', '移库数量', req=True), N('unit_cost', '单位成本', ro=True),
        N('amount', '涉及金额', ro=True), B('cross_area', '跨库区', ro=True, default=False), T('sns', '序列号'), S('remark', '备注', list=False)], menu=False, order='seq'),
    E('wm_adjust', '库存调整单', M, _h('调整单号', 'TZ{d}{n:03}', wh='所在仓库', date='调整日期',
                                     dtype={'qty': '数量调整', 'lot': '批次调整', 'state': '状态调整'}, dtype_label='调整类型', extra=(
        S('reason', '调整原因', req=True), S('reason_code', '原因代码', list=False), S('evidence', '证据单号', list=False),
        EN('direction', '调整方向', {'up': '增加', 'down': '减少', 'mixed': '有增有减', 'none': '数量不变'}, ro=True), I('txn_n', '生成流水条数', ro=True, default=0, list=False),
        N('qty_net', '数量净变动', ro=True, default=0), N('amount_net', '金额变动', ro=True, default=0), S('voucher_no', '会计凭证号', list=False),
        B('need_appr', '需审批', ro=True, default=True, list=False), I('appr_level', '审批级次', ro=True, list=False), S('appr_note', '审批意见', list=False),
        R('count_adj', '来源盘盈盘亏单', 'wm_count_adj', ro=True, list=False))),
      children=[('wm_adjust_line', 'doc')]),
    E('wm_adjust_line', '调整明细', M, [
        R('doc', '调整单', 'wm_adjust', req=True), I('seq', '行号'), R('material', '物料', 'material', req=True), S('unit', '单位', ro=True), R('warehouse', '仓库', 'warehouse', list=False),
        R('area', '库区', 'storage_area', list=False), R('location', '库位', 'location'), S('lot', '批次号'), S('new_lot', '调整后批次', list=False),
        EN('state', '库存状态', STATE, default='good'), EN('new_state', '调整后状态', STATE, list=False), N('qty_before', '调整前数量', ro=True),
        N('qty_after', '调整后数量', req=True), N('qty', '调整数量', ro=True), N('unit_cost', '单位成本'), N('amount', '调整金额', ro=True),
        R('count_adj_line', '盘盈盘亏行', 'wm_count_adj_line', ro=True, list=False), S('remark', '备注', list=False)], menu=False, order='seq'),
    E('wm_status_conv', '状态转换单', M, _h('转换单号', 'ZH{d}{n:03}', wh='所在仓库', date='转换日期',
                                          dtype={'release': '待检放行', 'to_ng': '判定不良', 'freeze': '冻结', 'unfreeze': '解冻', 'other': '其他转换'},
                                          dtype_label='转换类型', extra=(
        EN('from_state', '转换前状态', STATE, default='qc'), EN('to_state', '转换后状态', STATE, default='good'), S('paths', '允许的转换路径', ro=True, list=False),
        S('reason', '转换原因', req=True), S('reason_code', '原因代码', list=False), EN('source', '转换来源', {'qms': '检验判定', 'manual': '手工', 'freeze': '冻结单'},
                                                                                   default='manual'),
        S('exc_reason', '例外原因', list=False), EN('avail_impact', '可用量影响', {'up': '增加可用', 'down': '减少可用', 'none': '不影响'}, ro=True),
        B('need_report', '需检验报告', default=False, list=False), R('insp_record', '检验单号', 'insp_record'), EN('insp_result', '检验结论', INSP, list=False),
        S('concession_no', '让步处置单号', list=False), S('inspector', '检验员', list=False), DT('insp_time', '检验时间', list=False), I('qty_sample', '抽检数', list=False),
        I('qty_ng', '不良数', list=False), N('lot_qty', '批数量', list=False), S('releaser', '放行人', ro=True, list=False), DT('released_at', '放行时间', ro=True, list=False),
        B('dual_check', '双人复核', default=False, list=False), S('checker2', '复核人', ro=True, list=False), S('appr_note', '审批意见', list=False))),
      children=[('wm_status_conv_line', 'doc')]),
    E('wm_status_conv_line', '状态转换明细', M, [
        R('doc', '状态转换单', 'wm_status_conv', req=True), I('seq', '行号'), R('material', '物料', 'material', req=True), S('unit', '单位', ro=True),
        R('warehouse', '仓库', 'warehouse', list=False), R('area', '库区', 'storage_area', list=False), R('location', '库位', 'location'), S('lot', '批次号'),
        EN('from_state', '转换前状态', STATE), EN('to_state', '转换后状态', STATE), N('qty', '转换数量', req=True), EN('avail_impact', '可用量影响',
                                                                                                         {'up': '增加可用', 'down': '减少可用', 'none': '不影响'}, ro=True),
        N('unit_cost', '单位成本', ro=True), N('amount', '涉及金额', ro=True), EN('insp_result', '检验结论', INSP, list=False), S('remark', '备注', list=False)],
      menu=False, order='seq'),
    E('wm_assembly', '组装拆卸单', M, _h('组装拆卸单号', 'ZZ{d}{n:03}', wh='作业仓库', date='作业日期',
                                       dtype={'kit': '套件组装', 'repack': '改包装', 'other': '其他'}, dtype_label='作业类型', extra=(
        EN('direction', '作业方向', {'assemble': '组装', 'disassemble': '拆卸'}, default='assemble', req=True), R('product', '成品物料', 'material', req=True),
        N('product_qty', '成品数量', req=True), S('product_lot', '成品批次'), R('product_loc', '成品库位', 'location', list=False),
        N('std_cost', '成品标准成本', ro=True, list=False), N('product_cost', '成品单位成本', ro=True), N('product_amount', '成品金额', ro=True),
        N('cost_diff', '成本差异', ro=True, list=False), N('cost_diff_pct', '成本差异率 %', ro=True, list=False), S('bom_code', 'BOM 编号', list=False),
        S('bom_ver', 'BOM 版本', list=False), EN('bom_src', 'BOM 来源', {'bom': '标准 BOM', 'mbom': '制造 BOM', 'manual': '手工'}, default='bom', list=False),
        N('std_loss_pct', '标准损耗率 %', default=0, list=False), N('act_loss_pct', '实际损耗率 %', ro=True, list=False), B('loss_over', '损耗超标', ro=True, default=False),
        N('loss_amount', '损耗金额', ro=True, list=False), N('out_amount', '出库金额合计', ro=True, list=False), N('fee', '加工 / 拆卸费', default=0, list=False),
        N('in_amount', '入库金额合计', ro=True, list=False), N('scrap_loss', '报废损失', default=0, list=False), N('balance_diff', '平衡差额', ro=True, list=False),
        I('txn_n', '生成流水条数', ro=True, default=0, list=False))),
      children=[('wm_assembly_line', 'doc')], actions={'from_bom': '按 BOM 带出子件'}),
    E('wm_assembly_line', '子件明细', M, [
        R('doc', '组装拆卸单', 'wm_assembly', req=True), I('seq', '行号'), R('material', '物料', 'material', req=True), S('unit', '单位', ro=True),
        N('unit_qty', '单套用量', default=1), N('qty_plan', '应发 / 应收数量', ro=True), N('qty', '实发 / 实收数量', req=True), N('qty_loss', '损耗数量', ro=True),
        N('loss_pct', '损耗率 %', ro=True), S('lot', '批次号'), R('warehouse', '仓库', 'warehouse', list=False), R('location', '库位', 'location'),
        EN('state', '库存状态', STATE, default='good', list=False), N('unit_cost', '单位成本', ro=True), N('std_amount', '标准金额', ro=True, list=False),
        N('amount', '实际金额', ro=True), T('sns', '序列号'), S('remark', '备注', list=False)], menu=False, order='seq'),
    E('wm_attr_change', '属性变更单', M, _h('变更单号', 'SX{d}{n:03}', wh='所在仓库', date='变更日期',
                                          dtype={'lot': '批号变更', 'owner': '货主变更', 'both': '批号与货主变更'}, dtype_label='变更类型', extra=(
        S('dim', '变更维度', ro=True), S('reason', '变更原因', req=True), S('reason_code', '原因代码', list=False), S('evidence', '证据单号', list=False),
        S('old_lot', '变更前批号', list=False), S('new_lot', '变更后批号', list=False), EN('old_owner_type', '变更前货主类型', OWNER, list=False),
        S('old_owner', '变更前货主', list=False), EN('new_owner_type', '变更后货主类型', OWNER, list=False), S('new_owner', '变更后货主', list=False),
        I('old_lot_n', '涉及原批号数', ro=True, default=0, list=False), I('new_lot_n', '涉及新批号数', ro=True, default=0, list=False),
        B('dual_check', '双人复核', default=False, list=False), S('checker2', '复核人', ro=True, list=False), N('payable', '产生应付金额', default=0, list=False),
        S('settle_no', '结算单号', list=False), I('txn_n', '生成流水条数', ro=True, default=0, list=False))),
      children=[('wm_attr_change_line', 'doc')]),
    E('wm_attr_change_line', '变更明细', M, [
        R('doc', '属性变更单', 'wm_attr_change', req=True), I('seq', '行号'), R('material', '物料', 'material', req=True), S('unit', '单位', ro=True),
        R('area', '库区', 'storage_area', list=False), R('location', '库位', 'location'), S('old_lot', '变更前批号'), S('new_lot', '变更后批号'),
        B('lot_changed', '批号已变', ro=True, default=False, list=False), EN('old_owner_type', '变更前货主类型', OWNER, default='own'), S('old_owner', '变更前货主', list=False),
        EN('new_owner_type', '变更后货主类型', OWNER), S('new_owner', '变更后货主', list=False), EN('state', '库存状态', STATE, default='good', list=False),
        N('qty', '变更数量', req=True), N('unit_cost', '单位成本', ro=True), N('amount', '涉及金额', ro=True), S('remark', '备注', list=False)], menu=False, order='seq'),
    E('wm_freeze', '库存冻结', M, [
        CODE('冻结单号', auto='DJ{d}{n:03}'), D('doc_date', '冻结日期', req=True),
        EN('frz_type', '冻结类型', {'quality': '质量冻结', 'count': '盘点冻结', 'customer': '客户锁定', 'expiry': '临期冻结', 'other': '其他'}, default='quality', req=True),
        R('warehouse', '所在仓库', 'warehouse'), S('src_code', '来源单号'),
        EN('exec', '冻结执行状态', {'draft': '草稿', 'active': '冻结生效中', 'released': '已解冻', 'expired': '到期已解冻'}, default='draft', ro=True),
        EN('scope_type', '冻结范围类型', {'material': '物料', 'lot': '批次', 'location': '库位', 'area': '库区', 'warehouse': '仓库'}, default='lot', req=True),
        R('material', '物料', 'material'), S('lot', '批次'), R('location', '库位', 'location', list=False), R('area', '库区', 'storage_area', list=False),
        S('scope_value', '冻结范围值', ro=True), S('scope_desc', '范围说明', list=False), I('mat_n', '涉及物料数', ro=True, default=0), I('lot_n', '涉及批次数', ro=True, default=0),
        I('loc_n', '涉及库位数', ro=True, default=0), N('qty', '冻结数量', ro=True, default=0), S('reason', '冻结原因', req=True), D('auto_release', '到期自动解冻日'),
        R('lot_hold', '批次冻结单', 'lot_hold', ro=True, list=False), S('held_by', '冻结人', ro=True, list=False), DT('held_at', '冻结时间', ro=True, list=False),
        S('released_by', '解冻人', ro=True, list=False), DT('released_at', '解冻时间', ro=True, list=False), T('remark', '备注')],
      children=[('wm_freeze_line', 'doc')], actions={'activate': '冻结生效', 'release': '解冻'}),
    E('wm_freeze_line', '冻结明细', M, [
        R('doc', '冻结单', 'wm_freeze', req=True), R('material', '物料', 'material'), R('warehouse', '仓库', 'warehouse'), R('location', '库位', 'location'), S('lot', '批次'),
        EN('from_state', '原状态', STATE, default='good'), N('qty', '冻结数量'), N('qty_released', '已解冻', default=0)], internal=True, menu=False),

    # ───────────────────────── 盘点 ─────────────────────────
    E('wm_count_plan', '盘点方案', M, [
        CODE('方案编号', auto='PF{d}{n:03}'), NAME('方案名称'), EN('method', '盘点方式', {'full': '全盘', 'cycle': '循环盘点', 'spot': '抽盘', 'dynamic': '动碰盘点'},
                                                         default='full', req=True), R('warehouse', '盘点仓库', 'warehouse', req=True),
        EN('freq', '盘点频次', PERIOD, default='once'), D('start', '启用日期', req=True), D('end', '失效日期'), N('sample_pct', '抽盘比例 %', default=100),
        B('blind', '暗盘', default=False), S('scope_desc', '范围说明'), S('areas', '覆盖库区', list=False, hint='库区编码，逗号分隔；空 = 全部'),
        S('mtypes', '覆盖物料类型', list=False, hint='raw / semi / fg / aux / consumable，逗号分隔'), S('abc', 'ABC 范围', list=False, hint='如 A,B'),
        I('area_n', '覆盖库区数', ro=True, default=0), I('mat_n', '覆盖物料数', ro=True, default=0), I('loc_n', '覆盖库位数', ro=True, default=0),
        I('est_lines', '预计盘点行数', ro=True, default=0), I('count_n', '已生成盘点单', ro=True, default=0),
        EN('freeze', '冻结方式', {'none': '不冻结', 'location': '冻结库位', 'warehouse': '全仓冻结'}, default='location'),
        EN('snapshot_at', '账面快照时点', {'generate': '生成盘点单时', 'start': '开始盘点时'}, default='generate', list=False),
        N('book_qty', '冻结账面数量', ro=True, default=0, list=False), N('book_amount', '冻结账面金额', ro=True, default=0, list=False), I('groups', '盘点组数', default=1, list=False),
        B('pda', 'PDA 盘点', default=False, list=False), N('recount_pct', '复盘触发差异率 %', default=5, list=False), N('target_pct', '账实相符率目标 %', default=98, list=False),
        D('last_gen', '最近生成日期', ro=True), D('next_gen', '下次生成日期', ro=True),
        EN('status', '单据状态', DOC_ST, default='draft', ro=True), EN('appr_status', '审批状态', APPR, default='none', ro=True), S('approver', '审批人', ro=True, list=False),
        DT('approved_at', '审批时间', ro=True, list=False), R('inv_org', '库存组织', 'plant', list=False), R('dept', '责任部门', 'org_unit', list=False),
        R('keeper', '仓管员', 'employee', list=False), R('project', '项目', 'project', list=False), T('remark', '备注')],
      children=[('wm_count_plan_line', 'doc'), ('wm_count', 'plan')], actions={'generate': '生成盘点单', 'print_sheet': '打印盘点表'}),
    E('wm_count_plan_line', '盘点范围', M, [
        R('doc', '盘点方案', 'wm_count_plan', req=True), I('seq', '行号'), R('warehouse', '仓库', 'warehouse', req=True), R('area', '库区', 'storage_area'),
        S('mtype', '物料类型'), EN('abc', 'ABC 分类', ABC), I('est_lines', '预计盘点行数', ro=True), D('last_count', '上次盘点日', ro=True), B('freeze', '盘点期间冻结', default=True),
        I('mat_n', '覆盖物料数', ro=True), I('loc_n', '覆盖库位数', ro=True), N('book_qty', '账面数量', ro=True), N('book_amount', '账面金额', ro=True),
        S('remark', '备注', list=False)], menu=False, order='seq'),
    E('wm_count', '盘点单', M, [
        CODE('盘点单号', auto='PD{d}{n:03}'), R('plan', '盘点方案', 'wm_count_plan'), EN('method', '盘点方式', CT_TYPE, default='full', req=True),
        D('count_date', '盘点日期', req=True), EN('progress', '盘点进度', COUNT_PROG, default='todo', ro=True), R('warehouse', '盘点仓库', 'warehouse', req=True),
        R('area', '盘点库区', 'storage_area'), S('scope_desc', '范围说明', list=False), S('mtypes', '物料类型', list=False), S('abc', 'ABC 范围', list=False),
        B('blind', '暗盘', default=False), EN('freeze_mode', '盘点冻结库存', {'none': '不冻结', 'location': '冻结盘点库位', 'warehouse': '全仓冻结'}, default='location'),
        I('round', '盘点轮次', ro=True, default=1),
        I('line_n', '盘点行数', ro=True, default=0), I('diff_n', '差异行数', ro=True, default=0), N('book_total', '账面合计', ro=True, default=0),
        N('count_total', '实盘合计', ro=True, default=0), N('diff_total', '差异合计', ro=True, default=0), N('diff_amount', '差异金额', ro=True, default=0),
        N('accuracy', '盘点准确率 %', ro=True), S('gain_code', '盘盈单号', ro=True, list=False), S('loss_code', '盘亏单号', ro=True, list=False),
        R('cycle_slot', '循环排期', 'wm_cycle_slot', ro=True, list=False), EN('owner_type', '货主类型', OWNER, default='own', list=False),
        EN('status', '单据状态', DOC_ST, default='draft', ro=True), EN('appr_status', '审批状态', APPR, default='none', ro=True), S('approver', '审批人', ro=True, list=False),
        DT('approved_at', '审批时间', ro=True, list=False), R('inv_org', '库存组织', 'plant', list=False), R('dept', '责任部门', 'org_unit', list=False),
        R('keeper', '仓管员', 'employee', list=False), R('project', '项目', 'project', list=False), S('currency', '币种', default='CNY', list=False), T('remark', '备注')],
      children=[('wm_count_line', 'doc'), ('wm_recount', 'count'), ('wm_count_adj', 'count')],
      actions={'start': '开始盘点', 'finish': '提交盘点结果', 'recount': '发起复盘', 'approve': '审核', 'to_adj': '登记盈亏过账申请', 'pda': '登记下发 PDA',
               'print_sheet': '打印盘点表', 'void': '作废'}),
    E('wm_count_line', '盘点明细', M, [
        R('doc', '盘点单', 'wm_count', req=True), I('seq', '行号'), R('material', '物料', 'material', req=True), S('unit', '单位', ro=True),
        R('warehouse', '仓库', 'warehouse', req=True), R('area', '库区', 'storage_area', list=False), R('location', '库位', 'location'), S('lot', '批次号'),
        EN('state', '库存状态', STATE, default='good', list=False), N('book_qty', '账面数量', ro=True), N('book_snap', '账面快照', ro=True, list=False),
        N('count_qty', '实盘数量'), N('diff_qty', '差异数量', ro=True),
        N('diff_abs', '差异绝对值', ro=True, list=False), N('diff_pct', '差异率%', ro=True), EN('reason', '差异原因', DIFF_REASON), I('recount_n', '复盘次数', ro=True, default=0),
        B('over', '超复盘阈值', ro=True, default=False, list=False), S('counter', '盘点人'), DT('count_time', '盘点时间', list=False), N('unit_cost', '单位成本', ro=True),
        N('diff_amount', '差异金额', ro=True), N('qty_adj', '已开调账', ro=True, default=0, list=False), S('remark', '备注', list=False)], menu=False, order='seq'),
    E('wm_recount', '复盘任务', M, [
        CODE('复盘任务号', auto='FP{d}{n:03}'), R('count', '原盘点单', 'wm_count', req=True), EN('mode', '发起方式', {'auto': '超阈值自动', 'manual': '手工发起'}, default='manual'),
        R('warehouse', '盘点仓库', 'warehouse', req=True), I('round', '复盘轮次', default=2), D('dispatch_date', '派发日期'), D('due_date', '截止日期'),
        EN('progress', '复盘进度', COUNT_PROG, default='todo', ro=True), I('line_n', '复盘行数', ro=True, default=0), I('still_n', '仍有差异行', ro=True, default=0),
        N('diff_total', '差异合计', ro=True, default=0), N('diff_amount', '差异金额', ro=True, default=0), N('consist_pct', '两轮一致率 %', ro=True),
        EN('verdict', '判定结论', {'pending': '待判定', 'first': '以初盘为准', 'recount': '以复盘为准', 'next': '需下一轮复盘'}, default='pending', ro=True),
        R('area', '盘点库区', 'storage_area', list=False), I('loc_n', '涉及库位数', ro=True, default=0, list=False), I('mat_n', '涉及物料数', ro=True, default=0, list=False),
        I('lot_n', '涉及批次数', ro=True, default=0, list=False), I('first_diff_n', '初盘差异行', ro=True, default=0, list=False),
        N('first_diff_total', '初盘差异合计', ro=True, default=0, list=False), N('first_diff_amount', '初盘差异金额', ro=True, default=0, list=False),
        I('consist_n', '两轮一致行', ro=True, default=0, list=False), S('group', '复盘组', list=False), S('counter', '复盘人'), S('monitor', '监盘人', list=False),
        B('freeze_locs', '复盘冻结库位', default=True, list=False), N('threshold', '复盘触发阈值 %', ro=True, list=False), I('overdue_days', '超期天数', ro=True, default=0),
        EN('status', '单据状态', DOC_ST, default='draft', ro=True), R('inv_org', '库存组织', 'plant', list=False), R('dept', '责任部门', 'org_unit', list=False),
        R('keeper', '仓管员', 'employee', list=False), R('project', '项目', 'project', list=False), S('currency', '币种', default='CNY', list=False), T('remark', '备注')],
      children=[('wm_recount_line', 'doc')], actions={'submit': '提交复盘', 'pda': '登记下发 PDA', 'void': '作废'}),
    E('wm_recount_line', '复盘明细', M, [
        R('doc', '复盘任务', 'wm_recount', req=True), I('seq', '行号'), R('count_line', '盘点行', 'wm_count_line', ro=True, list=False), R('material', '物料', 'material', req=True),
        S('unit', '单位', ro=True), R('warehouse', '仓库', 'warehouse'), R('area', '库区', 'storage_area', list=False), R('location', '库位', 'location'), S('lot', '批次号'),
        EN('state', '库存状态', STATE, default='good', list=False), N('book_qty', '账面数量', ro=True), N('first_qty', '初盘数量', ro=True), N('qty', '复盘数量'),
        N('first_diff', '初盘差异', ro=True), N('diff', '复盘差异', ro=True), N('diff_pct', '差异率%', ro=True), EN('reason', '差异原因', DIFF_REASON),
        N('diff_amount', '差异金额', ro=True), S('remark', '备注', list=False)], menu=False, order='seq'),
    E('wm_count_adj', '盘盈盘亏单', M, _h('单据编号', 'PY{d}{n:03}', wh='盘点仓库', date='过账日期', dtype={'gain': '盘盈单', 'loss': '盘亏单'}, extra=(
        R('count', '来源盘点单', 'wm_count'), S('reason', '差异原因'), R('resp_dept', '责任部门', 'org_unit', list=False),
        N('diff_amount', '差异金额', ro=True, default=0), S('voucher_no', '会计凭证号', list=False), B('stock_updated', '已更新库存台账', ro=True, default=False),
        EN('owner_type', '货主类型', OWNER, default='own', list=False))),
      children=[('wm_count_adj_line', 'doc')]),
    E('wm_count_adj_line', '差异明细', M, [
        R('doc', '盘盈盘亏单', 'wm_count_adj', req=True), I('seq', '行号'), R('material', '物料', 'material', req=True), N('qty', '差异数量', req=True), S('unit', '单位', ro=True),
        R('warehouse', '仓库', 'warehouse'), R('area', '库区', 'storage_area', list=False), R('location', '库位', 'location'), S('lot', '批次号'),
        EN('state', '库存状态', STATE, default='good', list=False), N('unit_cost', '单位成本'), N('amount', '成本金额', ro=True), N('book_qty', '账面数量', ro=True),
        N('count_qty', '实盘数量', ro=True), N('diff_amount', '差异金额', ro=True), R('count_line', '盘点行', 'wm_count_line', ro=True, list=False),
        N('qty_adj', '已下推调整', ro=True, default=0, list=False), S('remark', '备注', list=False)], menu=False, order='seq'),
    E('wm_cycle_plan', '循环盘点计划', M, [
        CODE('计划编号', auto='XP{d}{n:03}'), NAME('计划名称'), I('year', '计划年度'), R('warehouse', '盘点仓库', 'warehouse', req=True), EN('abc', 'ABC 分类', ABC, req=True),
        S('mtype', '物料类型'), EN('freq', '盘点频次', PERIOD, default='quarterly', req=True), B('fits_abc', '符合ABC频次', ro=True, default=True),
        S('freq_basis', '频次口径', ro=True, list=False), I('due_n', '本年应盘次数', ro=True, default=0), I('done_n', '本年已盘次数', ro=True, default=0),
        I('left_n', '本年剩余次数', ro=True, default=0), N('done_pct', '排期完成率 %', ro=True, default=0), D('last_date', '上次盘点日', ro=True), D('next_date', '下次盘点日', ro=True),
        I('days_to_next', '距下次盘点 天', ro=True), I('overdue_days', '逾期天数', ro=True, default=0), S('basis', '排期口径', ro=True, list=False), B('blind', '暗盘', default=False),
        B('freeze', '盘点期间冻结', default=True, list=False), B('stop_biz', '停业务盘点', default=False, list=False), N('sample_pct', '抽盘比例 %', default=100, list=False),
        I('mat_n', '覆盖物料数', ro=True, default=0), I('loc_n', '覆盖库位数', ro=True, default=0, list=False), I('lines_per', '每次盘点行数', ro=True, default=0, list=False),
        I('count_n', '已生成盘点单', ro=True, default=0), I('lines_total', '累计盘点行数', ro=True, default=0, list=False), I('diff_total', '累计差异行数', ro=True, default=0, list=False),
        N('accuracy', '账实相符率 %', ro=True), N('target', '考核目标 %', default=98, list=False),
        EN('status', '单据状态', DOC_ST, default='draft', ro=True), EN('appr_status', '审批状态', APPR, default='none', ro=True), S('approver', '审批人', ro=True, list=False),
        DT('approved_at', '审批时间', ro=True, list=False), R('inv_org', '库存组织', 'plant', list=False), R('dept', '责任部门', 'org_unit', list=False),
        R('keeper', '仓管员', 'employee', list=False), T('remark', '备注')],
      children=[('wm_cycle_slot', 'doc')], actions={'schedule': '重新排期', 'gen_now': '立即生成盘点单'}),
    E('wm_cycle_slot', '本年排期明细', M, [
        R('doc', '循环盘点计划', 'wm_cycle_plan', req=True), I('seq', '期次'), D('plan_date', '计划盘点日', req=True), D('act_date', '实际盘点日', ro=True),
        R('count', '关联盘点单', 'wm_count', ro=True), B('blind', '暗盘', default=False), I('plan_lines', '计划盘点行数', ro=True), I('act_lines', '实际盘点行数', ro=True),
        I('diff_lines', '差异行数', ro=True), N('diff_pct', '差异行占比 %', ro=True),
        EN('slot_status', '排期状态', {'plan': '待盘', 'counting': '盘点中', 'done': '已盘', 'overdue': '已逾期', 'skip': '跳过'}, default='plan', ro=True),
        S('remark', '说明', list=False)], menu=False, order='seq'),
    E('wm_count_report', '盘点差异报告', M, [
        CODE('报告编号', auto='CY{d}{n:03}'), R('count', '盘点单号', 'wm_count'), R('plan', '盘点方案号', 'wm_count_plan', list=False), D('count_date', '盘点日期'),
        EN('method', '盘点方式', CT_TYPE, list=False), B('blind', '明盘暗盘（暗盘）', list=False), I('round', '盘点轮次'), R('warehouse', '仓库', 'warehouse'),
        R('area', '库区', 'storage_area', list=False), S('scope', '盘点范围', list=False), I('line_n', '盘点行数'), I('diff_n', '差异行数'), N('diff_line_pct', '差异行占比 %'),
        I('recount_n', '触发复盘行数'), N('threshold', '复盘阈值 %', list=False), N('book_qty', '账面数量'), N('count_qty', '实盘数量'), N('diff_qty', '差异数量'),
        N('gain_qty', '盘盈数量', list=False), N('loss_qty', '盘亏数量', list=False), N('book_amount', '账面金额', list=False), N('diff_amount', '差异金额'),
        N('gain_amount', '盘盈金额', list=False), N('loss_amount', '盘亏金额', list=False), N('amount_diff_pct', '金额差异率 %', list=False),
        N('max_line_pct', '最大行差异率 %', list=False), S('currency', '币种', list=False), N('accuracy', '账实相符率 %'), N('target', '考核目标 %', list=False),
        N('gap', '与目标差距', list=False), S('acc_basis', '相符率口径', list=False), S('top_reason', '主要差异原因'), I('reason_n', '原因分类数', list=False),
        T('reason_mix', '原因构成'), EN('adj_type', '调账单类型', {'count_adj': '盘盈盘亏单', 'adjust': '库存调整单'}, list=False), S('adj_code', '调账单号'),
        EN('adj_status', '调账状态', {'none': '待开调账单', 'open': '调账待过账', 'posted': '已过账', 'no_diff': '无差异'}, default='none'), B('posted', '已过账', default=False),
        N('adj_amount', '调账金额', list=False), S('voucher_no', '会计凭证号', list=False), R('resp_dept', '责任部门', 'org_unit', list=False), T('suggest', '整改建议'),
        D('cutoff', '数据截止日', list=False), DT('gen_at', '生成时间', list=False), S('note', '说明', list=False)],
      internal=True, children=[('wm_count_report_line', 'doc')], actions={'make_adj': '开调账单', 'refresh': '重新生成'}),
    E('wm_count_report_line', '盘点差异明细', M, [
        R('doc', '报告', 'wm_count_report', req=True), I('seq', '行号'), R('material', '物料', 'material'), R('warehouse', '仓库', 'warehouse'), R('location', '库位', 'location'),
        S('lot', '批次号'), EN('state', '库存状态', STATE, list=False), N('book_qty', '账面数量'), N('count_qty', '实盘数量'), N('diff_qty', '差异数量'), N('diff_pct', '差异率 %'),
        B('over', '超复盘阈值'), I('round', '复盘轮次'), EN('reason', '差异原因', DIFF_REASON), N('unit_cost', '单位成本'), N('diff_amount', '差异金额'), S('adj_to', '调账去向')],
      internal=True, menu=False, order='seq'),

    # ───────────────────────── 作业任务 ─────────────────────────
    E('wm_rcv_task', '收货作业', M, [
        CODE('作业待办号', auto='RT{d}{n:04}'), EN('task_status', '作业状态', TASK, default='todo', ro=True),
        EN('src_type', '到货来源', {'purchase': '采购到货', 'outsource': '委外回货', 'sales_return': '销售退货', 'prod': '生产入库', 'misc': '其他入库'}, default='purchase'),
        S('src_entity', '来源单据类型', list=False), I('src_id', '来源单据 ID', list=False), I('src_line', '来源行 ID', list=False), S('src_code', '来源单号', search=True),
        S('partner', '来源方'), S('dock', '收货月台'), DT('arrive_at', '到达时间'), R('warehouse', '收货仓库', 'warehouse'), R('material', '物料', 'material', req=True),
        S('unit', '单位', ro=True, list=False), EN('abc', 'ABC 分类', ABC, ro=True, list=False),
        EN('stage', '作业阶段', {'arrive': '已到货', 'count': '清点中', 'qc': '质检闸门', 'putaway': '待上架', 'done': '完成'}, default='arrive', ro=True),
        S('stage_note', '阶段说明', ro=True), N('qty_notice', '通知数量'), N('qty_scan', '已扫数量', default=0), N('qty_diff', '扫码差异', ro=True, default=0),
        N('diff_pct', '差异率 %', ro=True, default=0), S('worker', '作业人'), DT('started_at', '开始时间', ro=True), DT('done_at', '完成时间', ro=True), N('dur_min', '作业耗时 min', ro=True),
        S('hold_reason', '异常挂起原因'), B('lot_ok', '批次已录入', ro=True, default=False), S('lot', '批次号'), D('mfg_date', '生产日期'), D('expiry', '到期日期', list=False),
        EN('in_state', '入库状态', STATE, default='good'), B('need_qc', '需检验', ro=True, default=False), R('insp_record', '检验单号', 'insp_record', ro=True),
        S('putaway_codes', '生成的上架任务号', ro=True), S('rd_type', '收发类型', list=False), EN('owner_type', '货主类型', OWNER, default='own', list=False),
        N('unit_cost', '单位成本', list=False), N('amount', '已扫金额', ro=True, list=False), S('currency', '币种', default='CNY', list=False), T('sns', '已扫序列号'),
        R('inv_org', '库存组织', 'plant', list=False), T('remark', '说明')],
      order='-id', actions={'scan': '扫码收货', 'hold': '异常挂起', 'resume': '恢复作业', 'finish': '完成收货', 'to_putaway': '转上架任务'}),
    E('wm_putaway', '上架任务', M, [
        CODE('上架任务号', auto='SJ{d}{n:04}'), EN('task_status', '任务状态', TASK, default='todo', ro=True), S('src_type', '来源单据类型'), S('src_code', '来源单号', search=True),
        I('src_line', '来源行号', list=False), I('txn', '入库流水', list=False), DT('rcv_at', '收货时间'), R('material', '物料', 'material', req=True), S('unit', '单位', ro=True, list=False),
        EN('abc', 'ABC 分类', ABC, ro=True, list=False), S('lot', '批次号'), D('mfg_date', '生产日期', list=False), EN('state', '库存状态', STATE, default='good'),
        EN('mode', '作业方式', WORK_MODE, default='manual'), R('carry', '搬运任务号', 'wm_carry', ro=True, list=False), EN('dev_status', '设备状态', CARRY, ro=True, list=False),
        R('warehouse', '仓库', 'warehouse', req=True), R('tmp_area', '暂存库区', 'storage_area', list=False), R('tmp_loc', '暂存库位', 'location', list=False),
        R('sug_area', '建议库区', 'storage_area', list=False), R('sug_loc', '建议库位', 'location'), R('act_area', '实际库区', 'storage_area', list=False),
        R('act_loc', '实际库位', 'location'), B('loc_diff', '库位有差异', ro=True, default=False), S('diff_reason', '差异原因', list=False), S('strategy', '上架策略', ro=True),
        S('basis', '策略口径', ro=True, list=False), N('qty', '上架数量', req=True), N('qty_done', '已确认数量', ro=True, default=0),
        EN('confirm_mode', '确认方式', {'scan': '扫码确认', 'manual': '手工确认', 'device': '设备回报'}, list=False), S('worker', '作业人'), DT('dispatched_at', '派工时间', list=False),
        DT('done_at', '完成时间', ro=True), N('dur_min', '作业耗时 min', ro=True, list=False), S('hold_reason', '异常挂起原因', list=False),
        EN('owner_type', '货主类型', OWNER, default='own', list=False), N('unit_cost', '单位成本', list=False), N('amount', '涉及金额', ro=True, list=False),
        R('inv_org', '库存组织', 'plant', list=False), T('remark', '说明')],
      order='-id', actions={'dispatch': '派工', 'recommend': '重新推荐库位', 'to_carry': '下发搬运', 'confirm': '确认上架', 'hold': '异常挂起', 'resume': '恢复作业',
                            'cancel': '取消'}),
    E('wm_wave', '波次', M, [
        CODE('波次号', auto='BC{d}{n:03}'), EN('wave_status', '波次状态', {'draft': '待释放', 'released': '已释放', 'picking': '拣货中', 'done': '已完成', 'cancelled': '已取消'},
                                            default='draft', ro=True),
        EN('rule', '波次规则', {'manual': '手工组波', 'customer': '按客户', 'carrier': '按承运商', 'cutoff': '按截止发运时间', 'source': '按单据类型'}, default='manual'),
        R('warehouse', '出库仓库', 'warehouse', req=True), DT('cutoff', '截止发运时间'), S('carrier', '承运商'), S('docs_text', '包含出库单', ro=True),
        I('doc_n', '出库单数', ro=True, default=0), I('line_n', '明细行数', ro=True, default=0), N('qty', '出库数量', ro=True, default=0), I('cust_n', '客户数', ro=True, default=0),
        EN('alloc', '分配结果', {'none': '未分配', 'full': '全部分配', 'partial': '部分分配', 'short': '缺货'}, default='none', ro=True), I('short_n', '缺货行数', ro=True, default=0),
        I('task_n', '拣货任务数', ro=True, default=0), I('task_done', '已完成任务', ro=True, default=0), N('progress', '拣货进度 %', ro=True, default=0),
        S('released_by', '释放人', ro=True), DT('released_at', '释放时间', ro=True), R('inv_org', '库存组织', 'plant', list=False), T('remark', '说明')],
      children=[('wm_wave_line', 'wave'), ('wm_pick', 'wave')],
      actions={'add_docs': '加入出库单', 'release': '释放波次', 'to_device': '按波次下发设备', 'cancel': '取消波次', 'picks': '查看拣货任务'}),
    E('wm_wave_line', '波次明细', M, [
        R('wave', '波次', 'wm_wave', req=True), I('seq', '行号'), S('src_entity', '来源单据类型'), I('src_id', '来源单据 ID', list=False), S('src_code', '来源单号'),
        I('src_line', '来源行 ID', list=False), S('customer', '客户'), R('material', '物料', 'material'), N('qty', '应出数量'), S('lot', '指定批次'),
        N('qty_alloc', '已分配', default=0), N('qty_short', '缺货数量', default=0), N('qty_picked', '已拣', default=0), N('qty_shipped', '已发', default=0)],
      internal=True, menu=False, order='seq'),
    E('wm_pick', '拣货任务', M, [
        CODE('拣货任务号', auto='JH{d}{n:04}'), EN('task_status', '任务状态', TASK, default='todo', ro=True), R('wave', '波次号', 'wm_wave'),
        S('src_entity', '来源单据类型'), I('src_id', '来源单据 ID', list=False), S('src_code', '来源单号', search=True), I('src_line', '来源行号', list=False),
        R('wave_line', '波次行', 'wm_wave_line', list=False), S('customer', '客户'), R('material', '物料', 'material', req=True), S('unit', '单位', ro=True, list=False),
        EN('abc', 'ABC 分类', ABC, ro=True, list=False), S('lot', '批次号'), D('expiry', '到期日期', list=False), EN('state', '库存状态', STATE, default='good', list=False),
        EN('mode', '作业方式', WORK_MODE, default='manual'), R('carry', '搬运任务号', 'wm_carry', ro=True, list=False), EN('dev_status', '设备状态', CARRY, ro=True, list=False),
        R('warehouse', '出库仓库', 'warehouse', req=True), R('sug_area', '建议库区', 'storage_area', list=False), R('sug_loc', '建议库位', 'location'),
        R('act_area', '实际取货库区', 'storage_area', list=False), R('act_loc', '实际取货库位', 'location'), B('loc_diff', '库位差异', ro=True, default=False),
        S('diff_reason', '差异原因', list=False), R('to_loc', '拣货至库位', 'location', list=False), S('strategy', '拣货策略', ro=True),
        EN('work_mode', '作业模式', {'batch': '先拣后发', 'deduct': '边拣边扣'}, default='batch'), S('mode_basis', '模式口径', ro=True, list=False),
        N('qty_plan', '应拣数量', req=True), N('qty_act', '实拣数量', default=0), N('qty_short', '短拣数量', ro=True, default=0), N('short_pct', '短拣率 %', ro=True, default=0),
        S('worker', '作业人'), DT('started_at', '开始时间', ro=True, list=False), DT('done_at', '完成时间', ro=True), N('dur_min', '作业耗时 min', ro=True, list=False),
        S('checker', '复核人', list=False), EN('check_result', '复核结果', {'pending': '待复核', 'pass': '复核通过', 'fail': '复核不通过'}, default='pending', list=False),
        S('hold_reason', '异常挂起原因', list=False), R('parent', '补拣来源', 'wm_pick', ro=True, list=False), B('shipped', '已发运', ro=True, default=False, list=False),
        EN('owner_type', '货主类型', OWNER, default='own', list=False), N('unit_cost', '单位成本', list=False), N('amount', '实拣金额', ro=True, list=False),
        R('inv_org', '库存组织', 'plant', list=False), T('remark', '说明')],
      order='-id', actions={'start': '开始拣货', 'confirm': '确认拣货', 'repick': '生成补拣任务', 'to_carry': '下发搬运', 'hold': '异常挂起', 'resume': '恢复作业',
                            'cancel': '取消'}),
    E('wm_ship_task', '发货作业', M, [
        CODE('作业待办号', auto='ST{d}{n:04}'), EN('task_status', '作业状态', TASK, default='todo', ro=True), S('src_entity', '来源单据类型'), I('src_id', '来源单据 ID', list=False),
        S('src_code', '来源单号', search=True), S('customer', '客户'), R('wave', '波次号', 'wm_wave'), S('dock', '发货月台'), R('warehouse', '发货仓库', 'warehouse'),
        EN('stage', '作业阶段', {'check': '拣货复核', 'pack': '装箱称重', 'ship': '发运登记', 'done': '已发运'}, default='check', ro=True), S('stage_note', '阶段说明', ro=True),
        EN('check_result', '复核结果', {'pending': '待复核', 'pass': '复核通过', 'fail': '复核不通过'}, default='pending', ro=True), S('checker', '复核人', ro=True),
        DT('checked_at', '复核时间', ro=True, list=False), S('hold_reason', '异常挂起原因', list=False), I('boxes', '箱数', default=0), N('gross_kg', '实测毛重 kg', default=0),
        N('volume_m3', '体积 m³', default=0), N('charge_kg', '计费重量 kg', ro=True, default=0), S('charge_basis', '计费口径', ro=True, list=False), S('carrier', '承运商'),
        S('waybill', '运单号'), S('plate', '车牌号'), DT('shipped_at', '发运时间', ro=True), EN('sign_status', '签收状态', {'none': '未签收', 'signed': '已签收', 'diff': '签收有差异'},
                                                                                          default='none', ro=True),
        S('worker', '作业人'), DT('started_at', '开始时间', ro=True, list=False), DT('done_at', '完成时间', ro=True, list=False), N('dur_min', '作业耗时 min', ro=True, list=False),
        S('rd_type', '收发类型', list=False), EN('owner_type', '货主类型', OWNER, default='own', list=False), D('cutoff', '数据截止日', list=False),
        R('inv_org', '库存组织', 'plant', list=False), T('remark', '说明')],
      order='-id', actions={'check': '开始复核', 'pack': '装箱称重', 'ship': '发运登记', 'print_pack': '打印装箱单', 'hold': '异常挂起', 'resume': '恢复作业'}),
    E('wm_replen_rule', '补货规则', M, [
        R('warehouse', '仓库', 'warehouse', req=True), R('material', '物料', 'material', req=True), R('pick_area', '拣货库区', 'storage_area'), R('pick_loc', '拣货库位', 'location', req=True),
        N('min_qty', '补货下限', req=True), N('max_qty', '补货上限', req=True), N('box_qty', '每箱数量'), EN('rounding', '取整规则', {'box': '整箱取整', 'none': '不取整'}, default='box'),
        R('store_area', '存储库区', 'storage_area'), B('enabled', '启用', default=True), S('remark', '备注', list=False)], order='warehouse'),
    E('wm_replen', '补货任务', M, [
        CODE('补货任务号', auto='BH{d}{n:04}'), EN('task_status', '任务状态', TASK, default='todo', ro=True),
        EN('rtype', '补货类型', {'min': '低于下限补货', 'demand': '按需补货', 'manual': '手工补货'}, default='min'),
        EN('trigger', '触发来源', {'job': '后台作业', 'wave': '波次缺货', 'manual': '手工'}, default='manual'), R('warehouse', '仓库', 'warehouse', req=True),
        R('material', '物料', 'material', req=True), S('unit', '单位', ro=True, list=False), EN('abc', 'ABC 分类', ABC, ro=True, list=False), R('rule', '补货规则', 'wm_replen_rule', list=False),
        R('pick_area', '拣货库区', 'storage_area', list=False), R('pick_loc', '拣货库位', 'location'), N('pick_qty', '拣货位现存', ro=True), N('min_qty', '补货下限', ro=True),
        N('max_qty', '补货上限', ro=True), B('below', '低于下限', ro=True, default=False), R('store_area', '存储库区', 'storage_area', list=False), R('store_loc', '存储库位', 'location'),
        S('lot', '批次号'), N('gap', '缺口数量', ro=True), N('box_qty', '每箱数量', ro=True, list=False), N('sug_qty', '建议补货量', ro=True), S('rounding', '取整规则', ro=True, list=False),
        N('act_qty', '实补数量', ro=True, default=0), S('worker', '作业人'), DT('dispatched_at', '派工时间', list=False), DT('deadline', '最晚完成时间'), DT('done_at', '完成时间', ro=True),
        N('dur_min', '作业耗时 min', ro=True, list=False), S('hold_reason', '异常挂起原因', list=False), EN('mode', '作业方式', WORK_MODE, default='manual', list=False),
        R('carry', '搬运任务号', 'wm_carry', ro=True, list=False), EN('dev_status', '设备状态', CARRY, ro=True, list=False), R('inv_org', '库存组织', 'plant', list=False), T('remark', '说明')],
      order='-id', actions={'dispatch': '派工', 'to_carry': '下发搬运', 'confirm': '确认补货', 'hold': '异常挂起', 'resume': '恢复作业', 'cancel': '取消'}),

    # ───────────────────────── 设备作业 ─────────────────────────
    E('wm_carry', '搬运任务', M, [
        CODE('搬运任务号', auto='BY{d}{n:04}'), EN('carry_status', '任务状态', CARRY, default='pending', ro=True),
        EN('biz', '业务类型', {'putaway': '上架', 'pick': '拣货', 'replen': '补货', 'move': '移库', 'other': '其他'}, default='other'),
        S('src_entity', '来源任务类型', list=False), I('src_id', '来源任务 ID', list=False), S('src_code', '来源任务'), R('warehouse', '仓库', 'warehouse'),
        S('carrier_code', '载具编码'), S('carrier_kind', '载具种类', list=False), S('from_pos', '起点位置'), S('from_point', '起点点位'), S('to_pos', '终点位置'),
        S('to_point', '终点点位'), S('arrived', '实际到达', ro=True), S('rcs_type', 'RCS 任务类型', list=False), S('robot_group', '机器人资源组', list=False),
        S('robot', '执行机器人', ro=True), I('priority', '优先级', default=5), DT('deadline', '截止时间', list=False),
        EN('end_mode', '终点方式', {'point': '到点', 'area': '到区域'}, default='point', list=False), S('group_code', '任务组', list=False), I('group_seq', '组内顺序', list=False),
        S('step', '执行步骤', ro=True), S('last_report', '最近回报', ro=True), DT('last_report_at', '最近回报时间', ro=True, list=False), DT('sent_at', '下发时间', ro=True),
        DT('started_at', '开始时间', ro=True, list=False), DT('done_at', '完成时间', ro=True), N('dur_min', '搬运耗时 min', ro=True, list=False),
        EN('post_result', '过账结果', {'none': '未过账', 'ok': '已过账', 'fail': '过账失败', 'skip': '无需过账'}, default='none', ro=True), S('post_note', '过账说明', ro=True, list=False),
        S('manual_reason', '人工确认原因', list=False), S('err_code', '错误码', ro=True), S('err_msg', '错误说明', ro=True, list=False), S('trace_no', '追踪号', ro=True, list=False),
        R('inv_org', '库存组织', 'plant', list=False), S('remark', '备注', list=False)],
      order='-id', actions={'send': '下发任务', 'resume': '继续执行', 'sync': '同步状态', 'manual_done': '人工完成', 'cancel': '取消', 'priority': '调优先级'}),
    E('wm_robot', '设备监控', M, [
        CODE('机器人编号'), S('model', '车型'), S('group', '资源组'), R('warehouse', '仓库', 'warehouse'), R('equipment', '设备台账', 'equipment', list=False),
        EN('run_state', '运行状态', {'idle': '空闲', 'busy': '执行任务', 'paused': '暂停', 'charging': '充电中', 'fault': '故障', 'offline': '离线'}, default='idle'),
        N('battery', '电量 %'), EN('network', '网络', {'online': '在线', 'weak': '信号弱', 'offline': '离线'}, default='online'),
        EN('ctrl_mode', '控制模式', {'auto': '自动', 'manual': '手动'}, default='auto'), B('estop', '急停', default=False), R('task', '当前任务', 'wm_carry', ro=True),
        S('carrier', '所载载具', ro=True), N('speed', '速度 m/s', list=False), N('x', 'X 坐标', list=False), N('y', 'Y 坐标', list=False), S('ip', 'IP 地址', list=False),
        DT('synced_at', '最近同步', ro=True), R('inv_org', '库存组织', 'plant', list=False), S('remark', '备注', list=False)],
      order='code', actions={'refresh': '刷新状态'}),
    E('wm_dev_alarm', '设备告警', M, [
        CODE('告警单号', auto='GJ{d}{n:04}'), EN('atype', '告警类型', {'robot': '机器人告警', 'task': '任务告警'}, default='robot'),
        EN('handle_status', '处理状态', {'open': '待处理', 'done': '已处理'}, default='open', ro=True), S('robot', '机器人编号'), R('carry', '搬运任务号', 'wm_carry'),
        S('fault_code', '故障码'), S('fault_msg', '故障说明'), DT('occurred_at', '发生时间'), S('handler', '处理人', ro=True), DT('handled_at', '处理时间', ro=True),
        S('handle_note', '处置说明'), R('inv_org', '库存组织', 'plant', list=False), S('remark', '备注', list=False)],
      order='-id', actions={'handle': '处理', 'goto': '去搬运任务'}),
    E('wm_zone_ctrl', '区域管控', M, [
        CODE('调度区编码'), NAME('调度区名称'), R('warehouse', '仓库', 'warehouse'), S('map_no', '地图编号'), S('cover', '覆盖位置'),
        EN('ctrl_status', '管控状态', {'normal': '正常', 'locked': '已封锁', 'paused': '已暂停', 'evicted': '已驱离', 'homed': '已归巢'}, default='normal', ro=True),
        S('robots', '区内机器人', ro=True), EN('src_type', '来源类型', {'manual': '手工', 'count': '盘点', 'freeze': '库存冻结', 'maint': '设备检修'}, default='manual'),
        S('src_code', '来源单号'), S('reason', '管控原因'), S('cmd_no', '指令编号', ro=True), S('operator', '操作人', ro=True), DT('changed_at', '变更时间', ro=True),
        R('inv_org', '库存组织', 'plant', list=False), S('remark', '备注', list=False)],
      order='code', actions={'lock': '封锁', 'pause': '暂停', 'evict': '驱离', 'home': '归巢', 'restore': '解除管控'}),
    E('wm_rcs_log', '接口日志', M, [
        CODE('日志号', auto='RL{d}{n:05}'), DT('time', '时间'), EN('direction', '方向', {'out': '下发', 'in': '回调'}, default='out'), S('api', '接口'), S('path', '路径'),
        R('carry', '搬运任务号', 'wm_carry'), EN('result', '处理结果', {'ok': '成功', 'fail': '失败', 'resent': '已重发', 'dup': '重复已忽略'}, default='ok'),
        I('http', 'HTTP 状态'), S('biz_code', '业务码'), I('ms', '耗时 ms'), I('resend_n', '重发次数', default=0), S('req_id', '请求号'), S('trace_no', '追踪号', list=False),
        I('message', '消息追踪 ID', list=False), S('note', '说明'), T('request', '请求报文'), T('response', '响应报文')],
      internal=True, order='-id', actions={'resend': '重发'}),
    E('wm_point_map', '点位映射', M, [
        CODE('映射号', auto='DW{n:04}'), R('warehouse', '仓库', 'warehouse', req=True),
        EN('pos_type', '位置类型', {'location': '库位', 'area': '库区', 'port': '作业口'}, default='location', req=True), R('location', '库位', 'location'),
        R('area', '库区', 'storage_area', list=False), S('port', '作业口编码', list=False), S('wms_pos', 'WMS 位置', ro=True),
        EN('rcs_type', 'RCS 点位类型', {'site': '站点', 'bin': '仓位', 'zone': '区域'}, default='site', req=True), S('rcs_code', 'RCS 点位编码', req=True),
        S('map_no', '地图编号'), S('carriers', '允许载具', hint='载具种类，逗号分隔'), S('models', '允许车型'), S('direction', '方向'), S('cur_carrier', '当前载具', ro=True),
        EN('status', '状态', {'on': '启用', 'off': '禁用'}, default='on'), DT('synced_at', '最近同步', ro=True), R('inv_org', '库存组织', 'plant', list=False),
        S('created_by', '创建人', ro=True, list=False), S('remark', '备注', list=False)],
      order='code', actions={'toggle': '禁用 / 启用'}),

    # ───────────────────────── 查询与报表快照 ─────────────────────────
    E('wm_avail', '可用库存', M, [
        R('material', '物料', 'material'), R('inv_org', '库存组织', 'plant', list=False), S('wh_dist', '仓库分布'), I('wh_n', '涉及仓库数'), EN('mtype', '物料类型', None, list=False),
        EN('abc', 'ABC 分类', ABC, list=False), N('onhand', '现存量'), N('good', '合格量'), N('qc', '待检量'), N('ng', '不良量'), N('alloc', '已分配（硬预留）'),
        N('soft', '软预留'), N('reserved', '已预留合计'), N('frozen', '已冻结'), N('avail', '可用量'), N('transit', '在途数量'), N('safety', '安全库存'), N('gap', '缺口数量'),
        EN('supply', '供给状态', {'ok': '供给充足', 'tight': '供给紧张', 'short': '缺料'}), I('src_n', '预留来源单据数'), N('hard_pct', '硬预留占比 %', list=False),
        D('earliest', '最早需求日期', list=False), EN('top_prio', '最高优先级', PRIO, list=False), N('avail_amount', '可用量金额', list=False),
        N('reserve_amount', '预留占用金额', list=False), N('avg_cost', '加权平均成本', list=False), S('currency', '币种', list=False), D('cutoff', '数据截止日', list=False),
        DT('calc_at', '计算时间')],
      internal=True, order='material', children=[('wm_avail_src', 'avail')], actions={'release_soft': '释放软预留'}),
    E('wm_avail_src', '预留来源单据', M, [
        R('avail', '可用库存', 'wm_avail', req=True), I('seq', '行号'), EN('rtype', '预留类型', {'hard': '硬预留（拣货分配）', 'soft': '软预留（销售预留）'}),
        S('src_type', '来源单据类型'), S('src_code', '来源单号'), S('src_line', '来源行号'), N('qty', '预留数量'), D('need_date', '需求日期'), EN('priority', '优先级', PRIO),
        S('by', '预留人'), DT('at', '预留时间'), B('releasable', '可释放'), S('note', '说明')], internal=True, menu=False, order='seq'),
    E('wm_rpt_stale', '呆滞料分析', M, [
        R('warehouse', '仓库', 'warehouse'), R('material', '物料', 'material'), EN('mtype', '物料类型', None, list=False), EN('abc', 'ABC 分类', ABC), EN('owner_type', '货主类型', OWNER, list=False),
        N('qty', '呆滞数量'), N('unit_cost', '单位成本'), N('amount', '呆滞金额'), N('share_pct', '占本仓库存金额 %'), N('wh_amount', '本仓库存金额', list=False),
        D('last_out', '最后出库日'), I('idle_days', '无动销天数'), I('age_days', '库龄 天'), N('turnover', '年周转率'), N('turn_days', '周转天数', list=False),
        I('line_days', '呆滞天数线', list=False), N('turn_min', '周转率下限', list=False), S('rule_hit', '命中规则'), D('expiry', '到期日期', list=False),
        EN('suggest', '处置建议', {'watch': '继续观察', 'transfer': '调拨使用', 'discount': '降价处理', 'return': '退供应商', 'scrap': '建议报废'}),
        S('period', '统计期间', list=False), D('p_from', '期间起始', list=False), D('p_to', '期间截止', list=False), D('cutoff', '数据截止日', list=False),
        DT('gen_at', '生成时间', list=False), S('currency', '币种', list=False)], internal=True, order='-amount'),
    E('wm_rpt_turnover', '库存周转率', M, [
        R('warehouse', '仓库', 'warehouse'), EN('mtype', '物料类型', None), EN('abc', 'ABC 分类', ABC), EN('owner_type', '货主类型', OWNER, list=False),
        N('open_qty', '期初数量'), N('out_qty', '本期出库数量'), N('close_qty', '期末数量'), N('avg_qty', '平均库存数量'), N('open_amount', '期初金额', list=False),
        N('out_cost', '本期出库成本'), N('close_amount', '期末金额'), N('avg_amount', '平均库存金额'), N('turnover', '年周转率'), N('turn_days', '周转天数'),
        N('cover_days', '可供天数', list=False), N('tie_pct', '占压资金比 %', list=False), I('days', '期间天数', list=False), I('items_n', '涉及品项数'),
        S('top_item', '占压最大品项', list=False), S('period', '统计期间', list=False), D('p_from', '期间起始', list=False), D('p_to', '期间截止', list=False),
        D('cutoff', '数据截止日', list=False), DT('gen_at', '生成时间', list=False), S('currency', '币种', list=False)], internal=True, order='turnover'),
    E('wm_rpt_abc', '库存分类分析', M, [
        R('material', '物料', 'material'), EN('mtype', '物料类型', None, list=False), N('use_amount', '年耗用金额'), N('amount_pct', '金额占比 %'), N('amount_cum', '金额累计占比 %'),
        EN('amount_cls', '金额口径档', ABC), N('use_qty', '年耗用数量'), N('qty_pct', '数量占比 %', list=False), EN('qty_cls', '数量口径档', ABC, list=False),
        I('freq', '年出入库频次'), N('freq_pct', '频次占比 %', list=False), EN('freq_cls', '频次口径档', ABC, list=False), N('a_line', 'A 类累计线 %', list=False),
        N('b_line', 'B 类累计线 %', list=False), EN('cls', '综合分类', ABC), EN('cur_cls', '当前分类', ABC), EN('suggest_cls', '调整分类建议', ABC),
        B('adjust', '建议调档', default=False), S('count_freq', '盘点频次建议', list=False), S('ctrl', '管控强度建议', list=False), S('period', '统计期间', list=False),
        D('p_from', '期间起始', list=False), D('p_to', '期间截止', list=False), D('cutoff', '数据截止日', list=False), DT('gen_at', '生成时间', list=False),
        S('currency', '币种', list=False)], internal=True, order='-use_amount'),
    E('wm_rpt_transit', '在途调拨差异', M, [
        R('from_wh', '调出仓库', 'warehouse'), R('to_wh', '调入仓库', 'warehouse'), EN('resp', '责任方', {'carrier': '承运商', 'out': '调出方', 'in': '调入方'}), S('carrier', '承运商'),
        R('material', '物料', 'material'), EN('mtype', '物料类型', None, list=False), EN('abc', 'ABC 分类', ABC, list=False), N('qty_out', '调出数量'), N('qty_in', '已调入数量'),
        N('qty_open', '在途挂账数量'), N('in_pct', '调入完成率 %'), EN('progress', '接收进度', TRANSIT_ST), N('unit_cost', '单位成本', list=False), N('amount', '在途挂账金额'),
        D('out_date', '调出日期'), D('eta', '预计到货日', list=False), I('std_days', '标准时效 天', list=False), I('transit_days', '在途天数'), I('overdue_days', '超期天数'),
        EN('age_band', '在途账龄档', {'d7': '7 天内', 'd30': '8~30 天', 'd60': '31~60 天', 'd60p': '60 天以上'}), S('src_code', '来源调拨单号'), S('period', '统计期间', list=False),
        D('cutoff', '数据截止日', list=False), DT('gen_at', '生成时间', list=False), S('currency', '币种', list=False)], internal=True, order='-amount'),
    E('wm_rpt_age', '库龄分析', M, [
        R('warehouse', '仓库', 'warehouse'), EN('mtype', '物料类型', None), EN('abc', 'ABC 分类', ABC), EN('owner_type', '货主类型', OWNER, list=False),
        N('q30', '0-30 天数量'), N('a30', '0-30 天金额'), N('q60', '31-60 天数量'), N('a60', '31-60 天金额'), N('q90', '61-90 天数量'), N('a90', '61-90 天金额'),
        N('q90p', '90 天以上数量'), N('a90p', '90 天以上金额'), N('qty', '结存数量合计'), N('amount', '结存金额合计'), N('avg_age', '平均库龄 天'),
        N('over90_pct', '90 天以上占比 %'), I('stale_line', '呆滞判定线 天', list=False), I('lot_n', '涉及批次数', list=False), N('avg_cost', '加权平均成本', list=False),
        S('period', '统计期间', list=False), D('cutoff', '数据截止日', list=False), DT('gen_at', '生成时间', list=False), S('currency', '币种', list=False)], internal=True, order='-amount'),
    E('wm_rpt_safety', '安全库存统计', M, [
        R('warehouse', '仓库', 'warehouse'), EN('mtype', '物料类型', None, list=False), EN('abc', 'ABC 分类', ABC, list=False), R('material', '物料', 'material'),
        N('safety', '安全库存'), N('max_stock', '最高库存'), N('onhand', '现存量'), N('good', '合格量'), N('qc', '待检量'), N('ng', '不良量'), N('frozen', '冻结量'),
        N('avail', '可用数量'), N('gap', '缺口数量'), N('cover_days', '可覆盖天数'), EN('supply', '供给状态', {'ok': '供给充足', 'tight': '低于安全库存', 'short': '缺料'}),
        S('period', '统计期间', list=False), D('cutoff', '数据截止日', list=False), DT('gen_at', '生成时间', list=False)], internal=True, order='-gap'),
    E('wm_rpt_io', '收发存汇总表', M, [
        EN('grain', '统计粒度', {'month': '按月', 'day': '按日'}, default='month'), S('period', '统计期间', search=True), R('warehouse', '仓库', 'warehouse'),
        EN('mtype', '物料类型', None), EN('abc', 'ABC 分类', ABC, list=False), EN('owner_type', '货主类型', OWNER, list=False), N('open_qty', '期初数量'), N('open_amount', '期初金额'),
        N('in_qty', '本期入库数量'), N('in_amount', '本期入库金额'), I('in_docs', '入库单据数', list=False), N('out_qty', '本期出库数量'), N('out_amount', '本期出库金额'),
        I('out_docs', '出库单据数', list=False), N('close_qty', '期末数量'), N('close_amount', '期末金额'), N('net_qty', '本期净增减数量', list=False),
        N('net_amount', '本期净增减金额', list=False), N('qty_check', '数量校验差异', list=False), N('amount_check', '金额校验差异', list=False), B('balanced', '平衡校验'),
        N('avg_cost', '加权平均成本', list=False), S('method', '计价方式', list=False), B('closed', '已月结', default=False), DT('closed_at', '结账时间', list=False),
        D('p_from', '期间起始', list=False), D('p_to', '期间截止', list=False), D('cutoff', '数据截止日', list=False), DT('gen_at', '生成时间', list=False),
        S('currency', '币种', list=False)], internal=True, order='-period'),
    E('wm_expiry', '效期预警', M, [
        S('lot', '批次号', search=True), R('material', '物料', 'material'), EN('mtype', '物料类型', None, list=False), EN('abc', 'ABC 分类', ABC, list=False),
        R('warehouse', '仓库', 'warehouse'), R('area', '库区', 'storage_area', list=False), R('location', '库位', 'location', list=False), D('mfg_date', '生产日期', list=False),
        I('shelf_days', '保质期 天', list=False), D('expiry', '有效期至'), I('days_left', '剩余天数'), N('left_pct', '剩余保质期占比 %', list=False),
        EN('level', '预警级别', {'expired': '已过期', 'd7': '7 天内', 'd30': '30 天内', 'd90': '90 天内', 'ok': '效期充足'}), S('basis', '分档口径', list=False),
        I('warn_line', '预警线 天', list=False), B('auto_freeze', '到期自动冻结', list=False), I('freeze_line', '自动冻结线 天', list=False), B('frozen', '当前已冻结'),
        S('freeze_code', '冻结单号', list=False), S('freeze_basis', '冻结口径', list=False), EN('state', '库存状态', STATE, list=False), I('fefo_rank', 'FEFO 顺位'),
        I('earlier_n', '更早到期批次数', list=False), S('fefo_basis', 'FEFO 口径', list=False), S('suggest', '建议处置'), N('onhand', '现存量'), N('good', '合格量', list=False),
        N('qc', '待检量', list=False), N('ng', '不良量', list=False), N('frozen_qty', '冻结量', list=False), N('unit_cost', '单位成本', list=False), N('amount', '库存金额'),
        S('currency', '币种', list=False), D('cutoff', '数据截止日', list=False), DT('calc_at', '计算时间', list=False)],
      internal=True, order='days_left', actions={'freeze': '冻结该批次'}),
    E('wm_lot_ledger', '批次台账', M, [
        S('lot', '批次号', search=True), I('lot_no', '批次编号', list=False), S('lot_rule', '批号规则编码', list=False), EN('lot_level', '批次控制级别', LOT_LEVEL, list=False),
        R('material', '物料', 'material'), EN('mtype', '物料类型', None, list=False), EN('abc', 'ABC 分类', ABC, list=False),
        EN('src_type', '生成来源', {'purchase': '采购', 'prod': '自制', 'outsource': '委外', 'init': '期初', 'return': '退货', 'other': '其他'}), S('src_code', '来源单号'),
        S('partner_code', '来源方编码', list=False), S('partner', '来源方'), S('supplier_lot', '供应商批号', list=False), S('insp_no', '检验报告号', list=False),
        D('mfg_date', '生产日期', list=False), D('expiry', '有效期至'), I('days_left', '剩余保质期 天', list=False), D('first_in', '首次入库日'), D('last_out', '最后出库日', list=False),
        I('age_days', '库龄 天'), R('warehouse', '仓库', 'warehouse'), R('area', '库区', 'storage_area', list=False), R('location', '库位', 'location', list=False),
        EN('state', '库存状态', STATE), B('can_issue', '可发出'), I('fefo_rank', 'FEFO 顺位', list=False), N('in_qty', '入库数量'), N('count_adj_qty', '盘点调整数量', list=False),
        S('count_doc', '调整来源盘点单', list=False), N('prod_use', '生产领用', list=False), N('transfer_out', '调拨转出', list=False), N('out_total', '出库合计'),
        N('balance', '结存数量'), N('good', '合格量', list=False), N('qc', '待检量', list=False), N('ng', '不良量', list=False), N('frozen', '冻结量', list=False),
        N('avail', '可用数量'), N('use_pct', '消耗率 %', list=False), B('balanced', '结存等式成立', list=False), S('basis', '结存口径', list=False),
        N('unit_cost', '单位成本', list=False), N('amount', '结存金额', list=False), EN('owner_type', '货主类型', OWNER, list=False), I('down_n', '下游成品批次数', list=False),
        S('down_lots', '下游成品批次', list=False), I('txn_n', '流水条数', list=False), B('traced', '追溯引用中', default=False, list=False), D('cutoff', '数据截止日', list=False),
        DT('calc_at', '计算时间', list=False)],
      internal=True, order='-id', children=[('stock_txn', 'lot', 'lot')], actions={'trace': '正向追溯', 'print_label': '打印批次标签'}),
    E('wm_special', '特殊库存', M, [
        EN('owner_type', '货主类型', OWNER), S('owner_code', '货主编码'), S('owner_name', '货主名称'), R('material', '物料', 'material'), EN('mtype', '物料类型', None, list=False),
        EN('abc', 'ABC 分类', ABC, list=False), S('ownership', '存货所有权'), B('in_book', '计入本方存货'), S('account', '存货科目', list=False), S('method', '计价方式', list=False),
        S('settle_rule', '结算规则', list=False), B('in_atp', '计入可承诺量'), S('atp_note', '可承诺量说明', list=False), S('store_mode', '存放方式', list=False),
        S('store_place', '存放地点'), N('qty', '现存量'), N('unit_cost', '单位成本', list=False), N('amount', '库存金额'), S('recon_cycle', '对账周期', list=False),
        D('last_recon', '上次对账日', list=False), D('next_recon', '下次对账日', list=False), N('their_qty', '对方账面数量'), N('diff_qty', '差异数量'),
        EN('recon_status', '对账状态', {'ok': '账账相符', 'diff': '存在差异', 'none': '无需对账'}, default='none'), S('currency', '币种', list=False),
        D('cutoff', '数据截止日', list=False), DT('calc_at', '计算时间', list=False)],
      internal=True, order='owner_type', actions={'recon': '发起货主对账', 'consume_settle': '寄售消耗结算'}),
]


# ───────────────────────── 动作（按单据类型）与状态流转 ─────────────────────────
DOC_ACTS = {'submit': '提交', 'unsubmit': '撤回', 'approve': '审核', 'reject': '驳回', 'post': '确认', 'void': '作废', 'close': '关闭', 'freeze': '冻结', 'unfreeze': '解冻'}
POST_LABEL = {'wm_prod_in': '确认入库', 'wm_misc_in': '确认入库', 'wm_misc_out': '确认出库', 'wm_scrap': '确认报废出库', 'wm_move': '确认移库', 'wm_adjust': '过账',
              'wm_status_conv': '转换', 'wm_assembly': '确认作业', 'wm_attr_change': '确认变更', 'wm_count_adj': '调账过账', 'wm_init': '审核写入期初'}
TRANSFER_ACTS = {'out': '登记调出', 'in': '登记调入', 'loss': '在途损耗登记'}
RED_LABEL = '红冲'
AI_LABEL = 'AI 分析'
# 通用单据：单据实体 → 动作集合（init 只有 审核写入期初 / 作废）
DOCS = ('wm_prod_in', 'wm_misc_in', 'wm_misc_out', 'wm_scrap', 'wm_transfer', 'wm_transfer_req', 'wm_move', 'wm_adjust', 'wm_status_conv', 'wm_assembly',
        'wm_attr_change', 'wm_count_adj')
RED_DOCS = ('wm_misc_in', 'wm_misc_out', 'wm_transfer')
# 动作 → (按哪个字段, 可执行的取值)
STD_LC = {'submit': ('status', ['draft']), 'unsubmit': ('status', ['submitted']), 'approve': ('status', ['submitted']), 'reject': ('status', ['submitted']),
          'post': ('status', ['approved']), 'void': ('status', ['draft', 'submitted', 'approved']), 'close': ('close_status', ['open']),
          'freeze': ('frz_status', ['normal']), 'unfreeze': ('frz_status', ['frozen']), 'red': ('exec_status', ['done'])}
LIFECYCLE = {
    'wm_transfer': {'out': ('status', ['approved']), 'in': ('transit', ['transit', 'partial']), 'loss': ('transit', ['transit', 'partial'])},
    'wm_transfer_req': {'post': None},
    'wm_init': {'submit': None, 'unsubmit': None, 'reject': None, 'close': None, 'freeze': None, 'unfreeze': None, 'red': None,
                'approve': ('status', ['draft', 'submitted']), 'post': None, 'void': ('status', ['draft', 'submitted'])},
    'wm_barcode': {'activate': ('active', [False, None]), 'deactivate': ('active', [True])},
    'wm_freeze': {'activate': ('exec', ['draft']), 'release': ('exec', ['active'])},
    'wm_count_plan': {'submit': ('status', ['draft']), 'approve': ('status', ['submitted']), 'reject': ('status', ['submitted']), 'generate': ('status', ['approved']),
                      'void': ('status', ['draft', 'submitted', 'approved'])},
    'wm_count': {'start': ('progress', ['todo']), 'finish': ('progress', ['counting', 'recount']), 'recount': ('progress', ['recount', 'entered']),
                 'approve': ('progress', ['entered']), 'to_adj': ('status', ['approved']), 'pda': ('progress', ['todo', 'counting']), 'void': ('progress', ['todo', 'counting'])},
    'wm_recount': {'submit': ('progress', ['todo', 'counting']), 'pda': ('progress', ['todo']), 'void': ('progress', ['todo', 'counting'])},
    'wm_cycle_plan': {'submit': ('status', ['draft']), 'approve': ('status', ['submitted']), 'reject': ('status', ['submitted']), 'schedule': ('status', ['draft', 'approved']),
                      'gen_now': ('status', ['approved']), 'void': ('status', ['draft', 'submitted', 'approved'])},
    'wm_count_report': {'make_adj': ('adj_status', ['none'])},
    'wm_rcv_task': {'scan': ('task_status', ['todo', 'doing']), 'hold': ('task_status', ['todo', 'doing']), 'resume': ('task_status', ['hold']),
                    'finish': ('task_status', ['todo', 'doing']), 'to_putaway': ('task_status', ['done'])},
    'wm_putaway': {'dispatch': ('task_status', ['todo']), 'recommend': ('task_status', ['todo', 'doing']), 'to_carry': ('task_status', ['todo', 'doing']),
                   'confirm': ('task_status', ['todo', 'doing']), 'hold': ('task_status', ['todo', 'doing']), 'resume': ('task_status', ['hold']),
                   'cancel': ('task_status', ['todo', 'doing', 'hold'])},
    'wm_wave': {'add_docs': ('wave_status', ['draft']), 'release': ('wave_status', ['draft']), 'to_device': ('wave_status', ['released', 'picking']),
                'cancel': ('wave_status', ['draft', 'released', 'picking']), 'picks': None},
    'wm_pick': {'start': ('task_status', ['todo']), 'confirm': ('task_status', ['todo', 'doing']), 'repick': ('task_status', ['done']),
                'to_carry': ('task_status', ['todo', 'doing']), 'hold': ('task_status', ['todo', 'doing']), 'resume': ('task_status', ['hold']),
                'cancel': ('task_status', ['todo', 'doing', 'hold'])},
    'wm_ship_task': {'check': ('stage', ['check']), 'pack': ('stage', ['pack']), 'ship': ('stage', ['ship']), 'print_pack': None,
                     'hold': ('task_status', ['todo', 'doing']), 'resume': ('task_status', ['hold'])},
    'wm_replen': {'dispatch': ('task_status', ['todo']), 'to_carry': ('task_status', ['todo', 'doing']), 'confirm': ('task_status', ['todo', 'doing']),
                  'hold': ('task_status', ['todo', 'doing']), 'resume': ('task_status', ['hold']), 'cancel': ('task_status', ['todo', 'doing', 'hold'])},
    'wm_carry': {'send': ('carry_status', ['pending', 'error']), 'resume': ('carry_status', ['paused']), 'sync': ('carry_status', ['sent', 'running', 'paused', 'manual']),
                 'manual_done': ('carry_status', ['sent', 'running', 'paused', 'manual', 'error']), 'cancel': ('carry_status', ['pending', 'sent', 'running', 'paused', 'manual', 'error']),
                 'priority': ('carry_status', ['pending', 'sent', 'running', 'paused'])},
    'wm_dev_alarm': {'handle': ('handle_status', ['open'])},
    'wm_zone_ctrl': {'lock': ('ctrl_status', ['normal']), 'pause': ('ctrl_status', ['normal']), 'evict': ('ctrl_status', ['normal']), 'home': ('ctrl_status', ['normal']),
                     'restore': ('ctrl_status', ['locked', 'paused', 'evicted', 'homed'])},
    'wm_transit': {'diff': ('progress', ['transit', 'partial', 'diff']), 'chase': ('progress', ['transit', 'partial'])},
    'wm_avail': {}, 'wm_expiry': {'freeze': ('frozen', [False, None])},
    'wm_special': {'consume_settle': ('owner_type', ['consign'])},
}

def _f(name, label, t='str', **k):
    return {'name': name, 'label': label, 't': t, **k}


ACTION_FORMS = {
    'wm_transfer.in': [_f('note', '接收说明')], 'wm_transfer.loss': [_f('line', '调拨行号', 'num', hint='空 = 第一行有在途的'), _f('qty', '损耗数量', 'num'), _f('reason', '损耗原因')],
    'wm_transit.diff': [_f('qty', '差异数量', 'num'), _f('reason', '差异原因'), _f('resp', '责任方', 'enum', enum={'carrier': '承运商', 'out': '调出方', 'in': '调入方'}, default='carrier')],
    'wm_transit.chase': [_f('note', '催货内容', 'text')],
    'wm_count.finish': [_f('note', '说明')], 'wm_count.recount': [_f('counter', '复盘人'), _f('due_days', '完成期限（天）', 'num', default='2')],
    'wm_count.pda': [_f('device', 'PDA 终端编码')], 'wm_recount.pda': [_f('device', 'PDA 终端编码')],
    'wm_cycle_plan.schedule': [_f('start', '首期日期', 'date', hint='空 = 今天')],
    'wm_rcv_task.scan': [_f('qty', '本次扫码数量', 'num', default='1'), _f('barcode', '条码'), _f('lot', '批次号'), _f('mfg_date', '生产日期', 'date'),
                         _f('sns', '序列号', 'text'), _f('reset', '重新清点', 'bool', note='点错了再勾：这一行的数量、批次、序列号清掉，从头再点')],
    'wm_rcv_task.hold': [_f('reason', '挂起原因')], 'wm_putaway.hold': [_f('reason', '挂起原因')], 'wm_pick.hold': [_f('reason', '挂起原因')],
    'wm_ship_task.hold': [_f('reason', '挂起原因')], 'wm_replen.hold': [_f('reason', '挂起原因')],
    'wm_putaway.dispatch': [_f('worker', '作业人')], 'wm_replen.dispatch': [_f('worker', '作业人')],
    'wm_putaway.confirm': [_f('loc', '实际库位编码', hint='空 = 建议库位'), _f('qty', '确认数量', 'num', hint='空 = 全部'), _f('reason', '库位差异原因')],
    'wm_pick.confirm': [_f('qty', '实拣数量', 'num', hint='空 = 应拣数量'), _f('loc', '实际取货库位编码', hint='空 = 建议库位'), _f('reason', '差异 / 短拣原因')],
    'wm_replen.confirm': [_f('qty', '实补数量', 'num', hint='空 = 建议补货量')],
    'wm_wave.add_docs': [_f('entity', '单据类型', 'enum', enum={'delivery_order': '销售发货单', 'wm_misc_out': '其他出库单', 'os_issue': '委外发料单',
                                                            'supplier_return': '退供应商'}, default='delivery_order'), _f('codes', '单号', 'text', hint='逗号或换行分隔')],
    'wm_ship_task.check': [_f('result', '复核结果', 'enum', enum={'pass': '复核通过', 'fail': '复核不通过'}, default='pass'), _f('note', '差异说明')],
    'wm_ship_task.pack': [_f('boxes', '箱数', 'num', default='1'), _f('gross_kg', '实测毛重 kg', 'num'), _f('volume_m3', '体积 m³', 'num')],
    'wm_ship_task.ship': [_f('carrier', '承运商'), _f('waybill', '运单号'), _f('plate', '车牌号')],
    'wm_carry.manual_done': [_f('reason', '人工确认原因'), _f('arrived', '实际到达点位', hint='空 = 计划终点')], 'wm_carry.priority': [_f('priority', '优先级（1 最高）', 'num', default='3')],
    'wm_dev_alarm.handle': [_f('note', '处置说明', 'text')],
    'wm_zone_ctrl.lock': [_f('reason', '管控原因'), _f('src_code', '来源单号')], 'wm_zone_ctrl.pause': [_f('reason', '管控原因')], 'wm_zone_ctrl.evict': [_f('reason', '管控原因')],
    'wm_zone_ctrl.home': [_f('reason', '管控原因')],
    'wm_special.recon': [_f('their_qty', '对方账面数量', 'num'), _f('note', '说明')], 'wm_special.consume_settle': [_f('qty', '本期消耗数量', 'num'), _f('price', '结算单价', 'num')],
    'wm_avail.release_soft': [_f('scope', '释放范围', 'enum', enum={'expired': '只释放已过预留到期日的', 'all': '全部软预留'}, default='expired')],
    'wm_freeze.release': [_f('note', '解冻说明')], 'wm_expiry.freeze': [_f('reason', '冻结原因', default='临期冻结')],
    'wm_barcode.print': [_f('copies', '份数', 'num', default='1')], 'wm_lot_ledger.print_label': [_f('copies', '份数', 'num', default='1')],
    'wm_scrap.approve': [_f('note', '审批意见')], 'wm_status_conv.approve': [_f('note', '审批意见')],
}


# 页签：实体 → [(键, 名称, {'filter': {...}} | {'view': 名})]
def _t(*items):
    return [('all', _tr('全部'), {})] + [(k, lab, x) for k, lab, x in items]


TABS = {
    'wm_prod_in': _t(('urgent', '急料优先', {'filter': {'urgent': 'true'}}), ('qc', '入待检仓', {'filter': {'to_qc': 'true'}}), ('byproduct', '副产品与返修', {'view': 'wm_byproduct'}),
                     ('lowpass', '合格率异常', {'view': 'wm_lowpass'}), ('todo', '待入库', {'view': 'wm_todo'})),
    'wm_misc_in': _t(('appr', '待我审批', {'filter': {'appr_status': 'pending'}}), ('todo', '待入库', {'view': 'wm_todo'}), ('frozen', '已冻结', {'filter': {'frz_status': 'frozen'}})),
    'wm_misc_out': _t(('appr', '待我审批', {'filter': {'appr_status': 'pending'}}), ('todo', '待出库', {'view': 'wm_todo'}), ('scrap', '报废与盘亏', {'filter': {'doc_type': 'other'}}),
                      ('spare', '维修与保养领用', {'filter': {'doc_type': 'spare'}})),
    'wm_scrap': _t(('appr', '待审批', {'filter': {'appr_status': 'pending'}}), ('big', '大额待批', {'view': 'wm_big_scrap'}), ('claim', '供方索赔', {'filter': {'recoverable': 'true'}}),
                   ('ncr', '挂 NCR', {'view': 'wm_has_ncr'})),
    'wm_transfer': _t(('transit', '在途', {'filter': {'transit': 'transit'}}), ('wait', '待调出', {'filter': {'transit': 'wait_out'}}), ('diff', '差异待处理', {'filter': {'transit': 'diff'}})),
    'wm_transfer_req': _t(('appr', '待我审批', {'filter': {'appr_status': 'pending'}}), ('urgent', '紧急与高优先', {'view': 'wm_urgent_req'}), ('pushed', '已下推', {'filter': {'pushed': 'true'}}),
                          ('rejected', '已驳回', {'filter': {'appr_status': 'rejected'}})),
    'wm_transit': _t(('transfer', '调拨在途', {'filter': {'ttype': 'transfer'}}), ('overdue', '超期未到', {'view': 'wm_overdue'}), ('partial', '部分接收', {'filter': {'progress': 'partial'}})),
    'wm_move': _t(('appr', '待我审批', {'filter': {'appr_status': 'pending'}}), ('todo', '待生效', {'view': 'wm_todo'}), ('urgent', '紧急腾位', {'filter': {'doc_type': 'urgent'}})),
    'wm_adjust': _t(('appr', '待我审批', {'filter': {'appr_status': 'pending'}}), ('qty', '数量调整', {'filter': {'doc_type': 'qty'}}), ('lot', '批次调整', {'filter': {'doc_type': 'lot'}}),
                    ('posted', '已过账', {'filter': {'exec_status': 'done'}})),
    'wm_status_conv': _t(('appr', '待我审批', {'filter': {'appr_status': 'pending'}}), ('up', '转为可发出', {'filter': {'avail_impact': 'up'}}),
                         ('down', '转为不可发出', {'filter': {'avail_impact': 'down'}}), ('exc', '质检例外', {'view': 'wm_qc_exc'})),
    'wm_assembly': _t(('appr', '待我审批', {'filter': {'appr_status': 'pending'}}), ('dis', '拆卸方向', {'filter': {'direction': 'disassemble'}}), ('over', '损耗超标', {'filter': {'loss_over': 'true'}})),
    'wm_attr_change': _t(('appr', '待我审批', {'filter': {'appr_status': 'pending'}}), ('lot', '批号变更', {'view': 'wm_lot_chg'}), ('owner', '货主变更', {'view': 'wm_owner_chg'})),
    'wm_freeze': _t(('appr', '待生效', {'filter': {'exec': 'draft'}}), ('active', '冻结生效中', {'filter': {'exec': 'active'}}), ('expired', '到期自动解冻', {'filter': {'exec': 'expired'}})),
    'wm_init': _t(('todo', '待审核', {'view': 'wm_init_todo'}), ('done', '已审核', {'filter': {'status': 'approved'}})),
    'wm_count_plan': _t(('appr', '待我审批', {'filter': {'appr_status': 'pending'}}), ('cycle', '循环盘点', {'filter': {'method': 'cycle'}}), ('gen', '已生成盘点单', {'view': 'wm_plan_gen'}),
                        ('void', '已作废', {'filter': {'status': 'void'}})),
    'wm_count': _t(('counting', '盘点中', {'filter': {'progress': 'counting'}}), ('recount', '待复盘', {'filter': {'progress': 'recount'}}), ('diff', '有差异', {'view': 'wm_has_diff'}),
                   ('posted', '已过账', {'filter': {'progress': 'posted'}})),
    'wm_recount': _t(('r2', '第 2 轮', {'filter': {'round': '2'}}), ('r3', '第 3 轮', {'filter': {'round': '3'}}), ('incons', '两轮不一致', {'view': 'wm_incons'}),
                     ('open', '未完成', {'view': 'wm_recount_open'})),
    'wm_count_adj': _t(('gain', '盘盈单', {'filter': {'doc_type': 'gain'}}), ('loss', '盘亏单', {'filter': {'doc_type': 'loss'}}), ('appr', '待我审批', {'filter': {'appr_status': 'pending'}}),
                       ('todo', '待过账', {'view': 'wm_todo'})),
    'wm_cycle_plan': _t(('appr', '待我审批', {'filter': {'appr_status': 'pending'}}), ('soon', '7 天内应盘', {'view': 'wm_cycle_soon'}), ('overdue', '已逾期未盘', {'view': 'wm_cycle_overdue'})),
    'wm_count_report': _t(('none', '待开调账单', {'filter': {'adj_status': 'none'}}), ('open', '调账待过账', {'filter': {'adj_status': 'open'}}), ('over', '超阈值差异', {'view': 'wm_over_threshold'})),
    'wm_rcv_task': _t(('open', '未完成', {'view': 'wm_task_open'}), ('nolot', '批次待录入', {'view': 'wm_nolot'}), ('hold', '异常挂起', {'filter': {'task_status': 'hold'}})),
    'wm_putaway': _t(('open', '未完成', {'view': 'wm_task_open'}), ('diff', '库位不符', {'filter': {'loc_diff': 'true'}}), ('hold', '异常挂起', {'filter': {'task_status': 'hold'}})),
    'wm_wave': _t(('draft', '待释放', {'filter': {'wave_status': 'draft'}}), ('picking', '拣货中', {'view': 'wm_wave_picking'}), ('short', '有缺货', {'view': 'wm_wave_short'})),
    'wm_pick': _t(('open', '未完成', {'view': 'wm_task_open'}), ('deduct', '边拣边扣', {'filter': {'work_mode': 'deduct'}}), ('short', '短拣与异常', {'view': 'wm_pick_short'})),
    'wm_ship_task': _t(('ship', '待发运', {'filter': {'stage': 'ship'}}), ('check', '卡在复核', {'filter': {'stage': 'check'}}), ('fail', '复核不通过', {'filter': {'check_result': 'fail'}})),
    'wm_replen': _t(('todo', '待补货', {'filter': {'task_status': 'todo'}}), ('doing', '执行中', {'filter': {'task_status': 'doing'}}), ('done', '已完成', {'filter': {'task_status': 'done'}}),
                    ('hold', '异常挂起', {'filter': {'task_status': 'hold'}})),
    'wm_carry': _t(('running', '执行中', {'filter': {'carry_status': 'running'}}), ('manual', '待人工确认', {'filter': {'carry_status': 'manual'}}),
                   ('pending', '未下发', {'filter': {'carry_status': 'pending'}}), ('timeout', '回报超时', {'view': 'wm_carry_timeout'}), ('done', '已完成', {'filter': {'carry_status': 'done'}})),
    'wm_robot': _t(('busy', '执行任务', {'filter': {'run_state': 'busy'}}), ('fault', '故障与离线', {'view': 'wm_robot_bad'}), ('low', '电量低于 20%', {'view': 'wm_robot_low'})),
    'wm_dev_alarm': _t(('open', '待处理', {'filter': {'handle_status': 'open'}}), ('robot', '机器人告警', {'filter': {'atype': 'robot'}}), ('task', '任务告警', {'filter': {'atype': 'task'}})),
    'wm_zone_ctrl': _t(('ctrl', '管控中', {'view': 'wm_zone_on'})),
    'wm_rcs_log': _t(('out', '下发', {'filter': {'direction': 'out'}}), ('in', '回调', {'filter': {'direction': 'in'}}), ('fail', '失败', {'filter': {'result': 'fail'}})),
    'wm_point_map': _t(('loc', '库位', {'filter': {'pos_type': 'location'}}), ('port', '作业口', {'filter': {'pos_type': 'port'}}), ('off', '已禁用', {'filter': {'status': 'off'}})),
    'wm_stock_status': _t(('sell', '可销售', {'filter': {'can_sell': 'true'}}), ('nomove', '不可移动', {'filter': {'can_move': 'false'}})),
    'wm_brand': _t(('on', '启用', {'filter': {'enabled': 'true'}})),
    'wm_barcode': _t(('material', '物料码', {'filter': {'btype': 'material'}}), ('lot', '批次码', {'filter': {'btype': 'lot'}}), ('qr', '二维码', {'filter': {'fmt': 'qr'}}),
                     ('off', '未生效', {'filter': {'active': 'false'}})),
    'wm_mat_policy': _t(('fefo', 'FEFO 先到期先出', {'filter': {'issue_rule': 'fefo'}}), ('fifo', 'FIFO 先进先出', {'filter': {'issue_rule': 'fifo'}}),
                        ('fixed', '必须指定批次', {'filter': {'issue_rule': 'fixed'}}), ('import', '进口料', {'filter': {'imported': 'true'}}), ('long', '长提前期', {'view': 'wm_long_lead'}),
                        ('neg', '允许负库存', {'filter': {'allow_neg': 'true'}}), ('whfrz', '盘点全仓冻结', {'filter': {'count_freeze': 'warehouse'}})),
    'wm_avail': _t(('short', '安全库存不足', {'view': 'wm_avail_short'}), ('soft', '含软预留', {'view': 'wm_avail_soft'}), ('frozen', '冻结占用', {'view': 'wm_avail_frozen'})),
    'wm_rpt_stale': _t(('h', '呆滞半年以上', {'view': 'wm_idle180'}), ('y', '呆滞一年以上', {'view': 'wm_idle365'}), ('turn', '仅低周转', {'filter': {'rule_hit': 'low_turnover'}}),
                       ('scrap', '建议报废', {'filter': {'suggest': 'scrap'}}), ('a', 'A 类呆滞', {'filter': {'abc': 'A'}})),
    'wm_rpt_turnover': _t(('lt2', '周转率 < 2 次', {'view': 'wm_turn_lt2'}), ('m', '周转率 2 ~ 6 次', {'view': 'wm_turn_2_6'}), ('gt6', '周转率 > 6 次', {'view': 'wm_turn_gt6'}),
                          ('d120', '周转天数 > 120 天', {'view': 'wm_turn_d120'})),
    'wm_rpt_abc': _t(('A', 'A 档', {'filter': {'cls': 'A'}}), ('B', 'B 档', {'filter': {'cls': 'B'}}), ('C', 'C 档', {'filter': {'cls': 'C'}}), ('adj', '建议调档', {'filter': {'adjust': 'true'}})),
    'wm_rpt_transit': _t(('d30', '在途超 30 天', {'view': 'wm_transit30'}), ('carrier', '承运商责任', {'filter': {'resp': 'carrier'}}), ('partial', '部分调入', {'filter': {'progress': 'partial'}}),
                         ('big', '大额挂账', {'view': 'wm_transit_big'})),
    'wm_rpt_age': _t(('raw', '原料与包材', {'view': 'wm_raw_aux'}), ('fg', '半成品与成品', {'view': 'wm_semi_fg'}), ('over', '长库龄超标', {'view': 'wm_age_over'}), ('a', 'A 类物料', {'filter': {'abc': 'A'}})),
    'wm_rpt_safety': _t(('gap', '有缺口', {'view': 'wm_has_gap'}), ('short', '缺料', {'filter': {'supply': 'short'}})),
    'wm_rpt_io': _t(('month', '按月', {'filter': {'grain': 'month'}}), ('day', '按日', {'filter': {'grain': 'day'}})),
    'wm_expiry': _t(('expired', '已过期', {'filter': {'level': 'expired'}}), ('near', '临期', {'view': 'wm_near'}), ('frozen', '到期已冻结', {'filter': {'frozen': 'true'}})),
    'wm_lot_ledger': _t(('traced', '追溯引用中', {'filter': {'traced': 'true'}}), ('prod', '自制批次', {'filter': {'src_type': 'prod'}}), ('exp', '效期管控', {'view': 'wm_lot_exp'})),
    'wm_special': _t(('noatp', '不计入 ATP', {'filter': {'in_atp': 'false'}}), ('offbook', '表外核算', {'filter': {'in_book': 'false'}}), ('diff', '对账有差异', {'filter': {'recon_status': 'diff'}})),
}
# 已有实体上追加的页签
EXTRA_TABS = {
    'stock': [('avail', '有可用量', {'view': 'wm_has_avail'}), ('low', '低于安全库存', {'filter': {'wm_health': 'low'}}), ('stale', '呆滞与临期', {'view': 'wm_stale_near'}),
              ('noissue', '不可发出', {'filter': {'wm_can_issue': 'false'}}), ('lot', '批次库存', {'view': 'wm_lotted'}), ('fefo1', 'FEFO 首发批次', {'filter': {'wm_fefo': '1'}}),
              ('qcng', '待检与不良', {'view': 'wm_qc_ng'})],
    'warehouse': [('wm_on', '已启用', {'filter': {'wm_enable': 'on'}}), ('wm_off', '未启用', {'filter': {'wm_enable': 'off'}}),
                  ('wm_doing', '初始化进行中', {'filter': {'wm_init': 'doing'}}), ('wm_done', '初始化已完成', {'filter': {'wm_init': 'done'}})],
    'storage_area': [('nomix', '禁止混批', {'filter': {'mix_lot': 'false'}}), ('full', '占用率 ≥ 90%', {'view': 'wm_area_full'})],
    'box': [('moving', '搬运中', {'filter': {'wm_status': 'moving'}}), ('idle', '空闲', {'filter': {'wm_status': 'idle'}}), ('off', '已禁用', {'filter': {'wm_status': 'disabled'}})],
    'pack_rule': [('export', '出口用', {'filter': {'wm_export': 'true'}}), ('heavy', '重件箱规', {'filter': {'wm_heavy': 'true'}}), ('high', '整托高装载', {'filter': {'wm_high': 'true'}})],
    'part': [('wm_in', '在库', {'filter': {'wm_state': 'in'}}), ('wm_service', '售后处理中', {'filter': {'wm_state': 'service'}}),
             ('wm_delivered', '已交付客户', {'filter': {'wm_state': 'delivered'}}), ('wm_warranty', '保修期内', {'view': 'wm_in_warranty'})],
    'sales_return': [('wm_urgent', '急料优先', {'filter': {'wm_urgent': 'true'}}), ('wm_insp', '检验中', {'filter': {'wm_insp': 'inspecting'}}),
                     ('wm_ng', '判定不良', {'filter': {'wm_insp': 'ng'}}), ('wm_todo', '待入库', {'filter': {'status': 'draft'}})],
    'supplier_return': [('wm_todo', '待出库', {'filter': {'status': 'draft'}}), ('wm_unsettled', '未结算', {'filter': {'wm_settle': 'none'}})],
    'os_issue': [('wm_sup', '补料', {'filter': {'kind': 'supplement'}}), ('wm_ret', '超发与退料', {'filter': {'kind': 'return'}}), ('wm_out', '在外未回货', {'view': 'wm_os_out'}),
                 ('wm_late', '回货超期', {'filter': {'wm_overdue': 'true'}})],
    'os_return': [('wm_todo', '待出库', {'filter': {'status': 'approved'}}), ('wm_rework', '返工退回', {'filter': {'method': 'rework_back'}})],
    'os_receipt': [('wm_urgent', '急料优先', {'filter': {'wm_urgent': 'true'}}), ('wm_qc', '待检未放行', {'view': 'wm_os_qc'}), ('wm_con', '让步接收', {'filter': {'insp_status': 'concession'}}),
                   ('wm_bf', '已反冲组件', {'filter': {'bf_status': 'done'}}), ('wm_todo', '待入库', {'view': 'wm_os_todo'})],
    'material_category': [('wm_l1', '一级分类', {'filter': {'level': '1'}}), ('wm_leaf', '末级分类', {'filter': {'is_leaf': 'true'}})],
    'plant': [('wm_sync_fail', '同步未成功', {'filter': {'wm_dist': 'fail'}})],
}

# 表单分组（通用页的新增 / 编辑表单）
_ORG = ['inv_org', 'dept', 'keeper', 'project']
_MONEY = ['currency', 'rate']
FORMS = {
    'wm_prod_in': [('基本信息', ['code', 'doc_date', 'doc_type', 'warehouse', 'work_order', 'default_area'] + _ORG), ('业务信息', ['report', 'wms_request', 'workshop', 'urgent']),
                   ('数量与金额', _MONEY + ['voucher_no']), ('其他信息', ['remark'])],
    'wm_misc_in': [('基本信息', ['code', 'doc_type', 'doc_date', 'warehouse', 'reason', 'src_code', 'default_area', 'default_loc'] + _ORG),
                   ('批次与效期', ['lot_rule', 'lot_gen']), ('业务信息', ['biz', 'from_unit', 'to_unit', 'handover', 'owner_type', 'owner', 'urgent']),
                   ('数量与金额', _MONEY + ['voucher_no']), ('其他信息', ['red_reason', 'remark'])],
    'wm_misc_out': [('基本信息', ['code', 'doc_type', 'doc_date', 'warehouse', 'purpose', 'receiver', 'src_code', 'default_area', 'default_loc'] + _ORG),
                    ('设备领用', ['repair_order', 'equipment', 'eam_back']), ('业务信息', ['biz', 'from_unit', 'to_unit', 'handover', 'owner_type', 'pick_rule']),
                    ('数量与金额', _MONEY + ['voucher_no']), ('其他信息', ['red_reason', 'remark'])],
    'wm_scrap': [('基本信息', ['code', 'doc_date', 'warehouse', 'applicant'] + _ORG), ('原因与责任', ['reason', 'resp_dept', 'recoverable', 'ncr']),
                 ('成本归集', ['cost_account', 'cost_center']), ('数量与金额', _MONEY), ('其他信息', ['remark'])],
    'wm_transfer': [('基本信息', ['code', 'doc_type', 'doc_date'] + _ORG), ('业务信息', ['from_wh', 'to_wh', 'to_org', 'cost_mode', 'eta', 'carrier', 'resp', 'biz', 'from_unit',
                                                                         'to_unit', 'handover', 'owner_type']), ('数量与金额', _MONEY), ('其他信息', ['red_reason', 'remark'])],
    'wm_transfer_req': [('基本信息', ['code', 'doc_type', 'doc_date', 'from_wh', 'to_wh'] + _ORG), ('业务信息', ['need_date', 'priority', 'reason', 'owner_type']),
                        ('数量与金额', _MONEY), ('其他信息', ['remark'])],
    'wm_move': [('基本信息', ['code', 'doc_date', 'doc_type', 'warehouse', 'reason'] + _ORG), ('业务信息', ['from_area', 'from_loc', 'to_area', 'to_loc']), ('其他信息', ['remark'])],
    'wm_adjust': [('基本信息', ['code', 'doc_date', 'doc_type', 'warehouse', 'reason', 'reason_code', 'evidence'] + _ORG), ('状态与流程', ['voucher_no', 'appr_note']),
                  ('数量与金额', _MONEY), ('其他信息', ['remark'])],
    'wm_status_conv': [('基本信息', ['code', 'doc_date', 'doc_type', 'warehouse'] + _ORG),
                       ('状态与流程', ['from_state', 'to_state', 'reason', 'reason_code', 'source', 'exc_reason']),
                       ('批次与效期', ['need_report', 'insp_record', 'insp_result', 'concession_no', 'inspector', 'insp_time', 'qty_sample', 'qty_ng', 'lot_qty', 'dual_check',
                                  'appr_note']), ('其他信息', ['remark'])],
    'wm_assembly': [('基本信息', ['code', 'doc_date', 'doc_type', 'direction', 'warehouse'] + _ORG),
                    ('业务信息', ['product', 'product_qty', 'product_lot', 'product_loc', 'bom_code', 'bom_ver', 'bom_src', 'std_loss_pct']),
                    ('数量与金额', ['fee', 'scrap_loss'] + _MONEY), ('其他信息', ['remark'])],
    'wm_attr_change': [('基本信息', ['code', 'doc_date', 'doc_type', 'warehouse', 'reason', 'reason_code', 'evidence'] + _ORG),
                       ('状态与流程', ['old_lot', 'new_lot', 'old_owner_type', 'old_owner', 'new_owner_type', 'new_owner', 'dual_check', 'payable', 'settle_no']),
                       ('数量与金额', _MONEY), ('其他信息', ['remark'])],
    'wm_count_adj': [('基本信息', ['code', 'doc_date', 'doc_type', 'warehouse', 'count'] + _ORG), ('状态与流程', ['reason', 'resp_dept', 'voucher_no', 'owner_type']),
                     ('数量与金额', _MONEY), ('其他信息', ['remark'])],
    'wm_init': [('基本信息', ['code', 'doc_date', 'warehouse', 'inv_org']), ('数量与金额', _MONEY), ('其他信息', ['remark'])],
}

# 删除表头时一起删掉的明细（只在还没生效的状态）
CASCADE = {
    **{e: ('status', ('draft', 'void'), [(e + '_line', 'doc')]) for e in DOCS + ('wm_init',)},
    'wm_count_plan': ('status', ('draft', 'void'), [('wm_count_plan_line', 'doc')]),
    'wm_count': ('progress', ('todo',), [('wm_count_line', 'doc')]),
    'wm_recount': ('progress', ('todo',), [('wm_recount_line', 'doc')]),
    'wm_cycle_plan': ('status', ('draft', 'void'), [('wm_cycle_slot', 'doc')]),
    'wm_freeze': ('exec', ('draft', 'released', 'expired'), [('wm_freeze_line', 'doc')]),
    'wm_wave': ('wave_status', ('draft', 'cancelled'), [('wm_wave_line', 'wave')]),
}

# 有“AI 分析”动作的实体（smartmom/wm/ai_wm.py：规则版 + 大模型版）
AI_ENTS = ('wm_wave', 'wm_pick', 'wm_putaway', 'wm_count', 'wm_count_report', 'wm_rpt_stale', 'wm_transit', 'wm_scrap', 'wm_rcv_task', 'wm_adjust', 'wm_avail',
           'wm_expiry', 'wm_carry')


EXT_COLS: dict = {}          # 已有实体上补的列（迁移 v0790 按它加列）


def extend(entities: list):
    """把本模块的实体加进 ENTITIES，给已有实体补字段 / 动作（只追加，不改原定义的含义；补的字段都带 wm_ 前缀）。"""
    by = {e.name: e for e in entities}
    entities.extend(ENTITIES_WM)
    by.update({e.name: e for e in ENTITIES_WM})
    for e in ENTITIES_WM:
        if e.name in DOCS:
            acts = dict(DOC_ACTS)
            acts['post'] = POST_LABEL.get(e.name) or DOC_ACTS['post']
            if e.name == 'wm_transfer':
                acts.pop('post')
                acts.update(TRANSFER_ACTS)
            if e.name == 'wm_transfer_req':
                acts.pop('post')
            if e.name in RED_DOCS:
                acts['red'] = RED_LABEL
            e.actions = {**acts, **e.actions}
        if e.name == 'wm_init':
            e.actions = {'approve': POST_LABEL['wm_init'], 'void': DOC_ACTS['void'], **e.actions}
        if e.name in ('wm_count_plan', 'wm_cycle_plan'):
            e.actions = {k: DOC_ACTS[k] for k in ('submit', 'approve', 'reject')} | e.actions | {'void': DOC_ACTS['void']}
        if e.name in AI_ENTS:
            e.actions.setdefault('ai', AI_LABEL)
    # 红冲原单引用自己；每个选项字段用自己的选项表（字典给某个字段加选项时不影响别的字段）
    for e in ENTITIES_WM:
        for f in e.fields:
            if f.enum is not None:
                f.enum = dict(f.enum)
            if f.name == 'red_of' and f.ref is None:
                f.ref = e.name
            if f.name == 'mtype' and f.t == 'enum' and f.enum is None:
                f.enum = dict(MTYPE)

    def add(ent, *fields):
        have = {f.name for f in by[ent].fields}
        new = [f for f in fields if f.name not in have]
        by[ent].fields.extend(new)
        EXT_COLS.setdefault(ent, []).extend(f.name for f in new if f.name not in EXT_COLS.get(ent, []))

    # 即时库存 / 批次库存（每次过账后按物料 × 仓库刷新）
    add('stock', R('wm_area', _tr('库区'), 'storage_area', list=False), N('wm_good', _tr('合格量')), N('wm_qc', _tr('待检量')), N('wm_ng', _tr('不良量')),
        N('wm_frozen', _tr('冻结量')), N('wm_alloc', _tr('已分配')), N('wm_reserved', _tr('已预留')), N('wm_avail', _tr('可用数量')),
        EN('wm_state', _tr('库存状态'), STATE, list=False), D('wm_mfg', _tr('生产日期'), list=False), D('wm_expiry', _tr('到期日期')),
        I('wm_days_left', _tr('剩余保质期 天'), list=False), EN('wm_health', _tr('库存健康度'), HEALTH), N('wm_safety', _tr('安全库存'), list=False),
        N('wm_max', _tr('最高库存'), list=False), I('wm_age', _tr('库龄 天')), D('wm_last_in', _tr('最后入库日'), list=False), D('wm_last_out', _tr('最后出库日'), list=False),
        N('wm_turn_days', _tr('周转天数'), list=False), N('wm_cost', _tr('单位成本'), list=False), N('wm_amount', _tr('库存金额')),
        EN('wm_owner_type', _tr('货主类型'), OWNER, list=False), S('wm_owner', _tr('货主'), list=False), EN('wm_abc', _tr('ABC 分类'), ABC, list=False),
        S('wm_sup_lot', _tr('供应商批号'), list=False), EN('wm_lot_level', _tr('批次管控级别'), LOT_LEVEL, list=False), D('wm_in_date', _tr('入库日期'), list=False),
        I('wm_fefo', _tr('FEFO 顺位'), list=False), B('wm_can_issue', _tr('可否发出'), list=False), S('wm_insp_no', _tr('检验报告号'), list=False),
        DT('wm_at', _tr('刷新时间'), list=False))
    add('stock_txn', R('wm_rd', _tr('收发类型'), 'wm_rd_type'), R('wm_to_loc', _tr('调入库位'), 'location', list=False), EN('wm_state', _tr('库存状态'), STATE, list=False),
        S('wm_doc', _tr('单据类型'), list=False), I('wm_doc_id', _tr('单据 ID'), list=False), N('wm_cost', _tr('单位成本'), list=False), N('wm_amount', _tr('金额'), list=False),
        EN('wm_owner_type', _tr('货主类型'), OWNER, list=False))
    # 启用仓库 / 结束初始化
    add('warehouse', EN('wm_enable', _tr('启用状态'), {'off': _tr('未启用'), 'on': _tr('已启用')}), DT('wm_enabled_at', _tr('启用时间'), ro=True, list=False),
        S('wm_enabled_by', _tr('启用操作人'), ro=True, list=False), EN('wm_init', _tr('初始化状态'), {'none': _tr('未开始'), 'doing': _tr('进行中'), 'done': _tr('已完成')}),
        DT('wm_init_at', _tr('初始化完成时间'), ro=True, list=False), S('wm_init_by', _tr('封存操作人'), ro=True, list=False),
        I('wm_init_docs', _tr('初始库存单数'), ro=True, list=False), N('wm_init_qty', _tr('期初总量'), ro=True, list=False), N('wm_init_amount', _tr('期初金额'), ro=True, list=False))
    by['warehouse'].actions.update({'wm_enable': _tr('发起启用'), 'wm_finish_init': _tr('结束初始化')})
    # 库区：编码规则、容量、占用率、拣货优先级、混料、仓管员
    add('storage_area', S('wm_code_rule', _tr('库位编码规则'), list=False, hint=_tr('如 {area}-{row:02}-{col:02}')), S('wm_code_sample', _tr('编码示例'), ro=True, list=False),
        I('wm_cap', _tr('储位容量')), N('wm_volume', _tr('容积 m³'), list=False), N('wm_load', _tr('承重上限 kg'), list=False), N('wm_occ_pct', _tr('占用率 %'), ro=True),
        I('wm_free', _tr('剩余储位'), ro=True), I('wm_pick_prio', _tr('拣货优先级'), default=5), B('wm_mix_mat', _tr('允许混料'), default=True),
        R('wm_keeper', _tr('仓管员'), 'employee', list=False))
    add('location', EN('wm_lock', _tr('库位锁定'), {'none': _tr('正常'), 'count': _tr('盘点冻结'), 'freeze': _tr('冻结'), 'disabled': _tr('停用')}, ro=True),
        S('wm_lock_ref', _tr('锁定单据'), ro=True, list=False), N('wm_volume', _tr('容积 m³'), list=False), N('wm_load', _tr('承重 kg'), list=False),
        N('wm_qty', _tr('当前在库量'), ro=True), B('wm_occ', _tr('已占用'), ro=True, list=False))
    add('material', R('wm_brand', _tr('品牌'), 'wm_brand', list=False))
    # 库存组织（工厂承载）
    add('plant', B('wm_inv_org', _tr('具备库存职能'), default=True, list=False), B('wm_lot_on', _tr('启用批次管理'), default=True, list=False),
        B('wm_sn_on', _tr('启用序列号管理'), default=False, list=False), B('wm_loc_on', _tr('启用库位管理'), default=True, list=False),
        B('wm_neg_on', _tr('允许负库存'), default=True, list=False),
        EN('wm_cost_method', _tr('成本核算方式'), {'moving_avg': _tr('移动平均'), 'monthly_avg': _tr('月加权平均'), 'fifo': _tr('先进先出'), 'standard': _tr('标准成本')},
           default='moving_avg', list=False),
        S('wm_acct_entity', _tr('核算主体'), list=False), R('wm_owner', _tr('负责人'), 'employee', list=False), S('wm_phone', _tr('联系电话'), list=False),
        I('wm_wh_n', _tr('下辖仓库数'), ro=True, list=False), S('wm_md_code', _tr('平台主数据编码'), list=False), S('wm_md_ver', _tr('主数据版本'), list=False),
        DT('wm_dist_at', _tr('最近下发时间'), ro=True, list=False), EN('wm_dist', _tr('下发结果'), {'none': _tr('未下发'), 'ok': _tr('成功'), 'fail': _tr('失败')}, ro=True, list=False))
    # 载具档案（料箱 / 托盘 / 料架 / 周转车）：RCS 位置与绑定
    add('box', S('wm_rcs_type', _tr('RCS 载具类型'), list=False), R('wm_warehouse', _tr('仓库'), 'warehouse', list=False), S('wm_pos', _tr('当前位置')),
        S('wm_point', _tr('当前点位'), list=False), EN('wm_status', _tr('载具状态'), {'idle': _tr('空闲'), 'loaded': _tr('有货'), 'moving': _tr('搬运中'), 'disabled': _tr('已禁用')},
                                                      default='idle'),
        S('wm_content', _tr('载具内容'), list=False), S('wm_task', _tr('占用任务'), ro=True, list=False),
        EN('wm_bind', _tr('绑定同步'), {'none': _tr('未同步'), 'ok': _tr('已同步'), 'fail': _tr('同步失败')}, default='none', ro=True, list=False),
        DT('wm_synced_at', _tr('最近同步'), ro=True, list=False))
    by['box'].actions.update({'wm_sync': _tr('同步绑定'), 'wm_toggle': _tr('禁用 / 启用')})
    # 包装规格（箱规）
    add('pack_rule', S('wm_code', _tr('包装规格编码')), N('wm_unit_kg', _tr('单重 kg'), list=False), S('wm_bag', _tr('袋型'), list=False), S('wm_bag_size', _tr('袋尺寸'), list=False),
        I('wm_bag_pcs', _tr('每袋件数'), list=False), S('wm_foam_tray', _tr('PE 泡棉托盘尺寸'), list=False), I('wm_tray_bags', _tr('每托盘袋数'), list=False),
        S('wm_plastic_tray', _tr('塑料托盘尺寸'), list=False), S('wm_carton', _tr('纸箱尺寸'), list=False), I('wm_carton_trays', _tr('每箱托盘数'), list=False),
        B('wm_export', _tr('出口用'), default=False, list=False), B('wm_heavy', _tr('重件箱规'), default=False, list=False), B('wm_high', _tr('整托高装载'), default=False, list=False))
    # 序列号台账（一件一码 + 采购 / 客供序列号）
    add('part', EN('wm_state', _tr('序列号状态'), {'in': _tr('在库'), 'out': _tr('已出库'), 'delivered': _tr('已交付客户'), 'service': _tr('售后处理中'), 'scrapped': _tr('已注销')}),
        S('wm_form', _tr('当前形态'), list=False), S('wm_fg_lot', _tr('所属成品批次'), list=False), R('wm_warehouse', _tr('所在仓库'), 'warehouse', list=False),
        R('wm_location', _tr('所在库位'), 'location', list=False), D('wm_in_date', _tr('入库日期'), list=False), S('wm_in_doc', _tr('入库单号'), list=False),
        S('wm_fqc', _tr('出厂检验单号'), list=False), S('wm_parent_sn', _tr('上级序列号'), list=False), S('wm_customer', _tr('客户'), list=False),
        S('wm_out_doc', _tr('出库单号'), list=False), D('wm_out_date', _tr('出库日期'), list=False), D('wm_warranty', _tr('保修期至'), list=False),
        EN('wm_source', _tr('来源'), {'make': _tr('自制'), 'buy': _tr('采购'), 'customer': _tr('客供')}, list=False))
    # 单据扩展：销售退货入库、采购退货出库、委外发料、委外退货出库、委外入库
    add('sales_return', EN('wm_ret_type', _tr('退货类型'), {'quality': _tr('质量退货'), 'wrong': _tr('错发退货'), 'surplus': _tr('多发退回'), 'other': _tr('其他')},
                           default='quality'),
        S('wm_rma', _tr('RMA 授权号')), EN('wm_rma_st', _tr('RMA 进度'), {'auth': _tr('已授权'), 'wait': _tr('待收货'), 'received': _tr('已收货'), 'inspecting': _tr('检验中'),
                                                                      'stored': _tr('已入库'), 'red_invoice': _tr('已开红字发票'), 'rejected': _tr('拒绝退货')}, default='auth'),
        S('wm_orig_lot', _tr('原发货批次'), list=False), EN('wm_insp', _tr('检验结论'), INSP, default='pending'), R('wm_insp_record', _tr('退货检验单'), 'insp_record', ro=True, list=False),
        B('wm_urgent', _tr('急料'), default=False, list=False))
    by['sales_return'].actions.update({'wm_inspect': _tr('送检'), 'wm_judge': _tr('判定并入库')})
    add('return_line', T('wm_sns', _tr('序列号')))
    add('supplier_return', S('wm_orig_in', _tr('原入库单号'), ro=True, list=False), N('wm_lot_left', _tr('批次可退余额'), ro=True),
        EN('wm_settle', _tr('结算进度'), SETTLE, default='none'), S('wm_red_invoice', _tr('红字发票号'), list=False), B('wm_urgent', _tr('急料'), default=False, list=False))
    by['supplier_return'].actions.update({'wm_ship_lot': _tr('按批次冲减')})
    add('os_issue', S('wm_out_loc', _tr('在外库位'), list=False), D('wm_eta', _tr('预计回货日')), B('wm_overdue', _tr('回货超期'), ro=True, default=False),
        S('wm_bond', _tr('保税码'), list=False), S('wm_notice', _tr('退料通知单'), list=False), N('wm_net_kg', _tr('净重(kg)'), list=False), N('wm_gross_kg', _tr('毛重(kg)'), list=False))
    add('os_return', S('wm_orig_in', _tr('原委外入库单号'), ro=True, list=False), N('wm_lot_left', _tr('批次可退余额'), ro=True, list=False),
        EN('wm_fee_settle', _tr('加工费冲减'), SETTLE, default='none'), B('wm_urgent', _tr('急料'), default=False, list=False))
    by['os_return'].actions.update({'wm_ship_lot': _tr('按批次冲减')})
    add('os_receipt', B('wm_urgent', _tr('急料'), default=False, list=False))
    add('receipt_line', T('wm_sns', _tr('序列号')))
    add('delivery_line', T('wm_sns', _tr('序列号')), R('wm_location', _tr('库位'), 'location', list=False))
    add('delivery_order', R('wm_wave', _tr('波次'), 'wm_wave', ro=True, list=False), N('wm_gross_kg', _tr('毛重(kg)'), ro=True, list=False), I('wm_boxes', _tr('箱数'), ro=True, list=False),
        S('wm_plate', _tr('车牌号'), list=False))
    by['material_category'].menu = True
