"""质量记录与移模的实体：SCAR（供应商纠正措施）、分层审核、客户特殊要求、4M 变更、移模记录。schema.py 在建表之前调用 extend(ENTITIES)。

采购绩效、委外退货、审核、质量日历、工装领用会建或引用这些记录；状态动作在 smartmom/qms_ext/records.py 和 improve.py。迁移 migrations/v0601_quality_records.py。
"""
from .i18n import _tr
from .schema import B, CODE, D, DT, E, EN, I, J, N, R, S, T  # noqa: F401  （schema 正在初始化：这里只取它已定义的辅助函数）

RECORDS = [
    E('csr', '客户特殊要求', '质量管理', [
        CODE('编号'), S('customer', '客户', req=True, search=True), S('title', '要求', req=True, search=True), T('requirement', '具体内容'), S('clause', 'IATF 条款'),
        S('source_doc', '来源文件', list=False), EN('applies', '适用范围', {'all': '全部产品', 'product': '指定产品', 'process': '指定过程'}, default='all'),
        R('product', '产品', 'material', list=False), S('owner', '责任部门'), EN('status', '状态', {'active': '有效', 'obsolete': '作废'}, default='active')]),
    E('lpa_audit', '分层审核', '质量管理', [
        CODE('审核单号', auto='LPA{d}{n:03}'), EN('layer', '层级', {'1': '第 1 层（班组长）', '2': '第 2 层（车间主任 / 工程师）', '3': '第 3 层（厂长 / 经理）'}, default='1'),
        R('line', '产线', 'line'), R('process', '工序', 'process'), S('auditor', '审核人'), D('audit_date', '审核日期'), J('items', '检查项', hint='[{q 问题, ok 是否符合, note 说明}]'),
        I('n_items', '检查项数', ro=True), I('n_ng', '不符合项', ro=True), EN('result', '结论', {'ok': '符合', 'ng': '有不符合'}, ro=True),
        T('findings', '发现与措施'), EN('status', '状态', {'plan': '计划', 'done': '已审核', 'closed': '已关闭'}, default='plan')], actions={'finish': '完成审核'}),
    E('change_4m', '4M 变更', '质量管理', [
        CODE('变更单号', auto='4M{d}{n:03}'), EN('category', '类别', {'man': '人', 'machine': '机', 'material': '料', 'method': '法'}, default='method'),
        S('title', '变更内容', req=True, search=True), R('product', '产品', 'material'), R('process', '工序', 'process'), R('equipment', '设备', 'equipment', list=False),
        R('tooling', '模具', 'tooling', list=False), T('reason', '变更原因'), T('risk', '风险评估'), B('customer_notify', '需通知客户'), B('ppap_required', '需重新提交 PPAP'),
        EN('status', '状态', {'draft': '草稿', 'review': '评审中', 'approved': '已批准', 'implemented': '已实施', 'closed': '已关闭'}, default='draft', ro=True),
        S('approved_by', '批准人', ro=True), D('effective', '生效日期'), S('first_article', '变更后首件', list=False)],
      actions={'submit': '提交评审', 'approve': '批准', 'implement': '实施', 'close': '关闭'}),
    E('scar', 'SCAR 供应商纠正措施', '质量管理', [
        CODE('SCAR 号', auto='SCAR{d}{n:03}'), S('supplier', '供应商', req=True, search=True), R('material', '物料', 'material'), R('ncr', '不合格品', 'ncr'),
        T('problem', '问题描述'), I('qty', '数量'), D('issued', '发出日期'), D('due', '要求回复日期'), T('response', '供应商回复（8D）'),
        EN('status', '状态', {'issued': '已发出', 'responded': '已回复', 'verified': '已验证', 'closed': '已关闭'}, default='issued'),
        R('report_8d', '8D 报告', 'report_8d', list=False)]),
    E('mold_move', '移模记录', '设备管理', [
        R('tooling', '模具', 'tooling', req=True), R('from_equipment', '原机台', 'equipment'), R('to_equipment', '新机台', 'equipment'), DT('time', '时间'),
        I('shots', '移模时模次'), EN('reason', '原因', {'changeover': '换模', 'maint': '送修 / 保养', 'storage': '下机入库', 'transfer': '调拨 / 移厂'}, default='changeover'),
        S('location', '存放位置'), S('by', '经办人')], order='-time'),
]


def extend(entities: list):
    """把这里的实体加进 ENTITIES，并给模具补字段 / 子表（只追加，不改原定义的含义）。"""
    by = {e.name: e for e in entities}
    entities.extend(RECORDS)
    tl = by['tooling']
    have = {f.name for f in tl.fields}
    # 模具：模穴数、客户资产（客户出资的模具，盘点 / 移模要留痕）、标准循环时间；移模记录是子表
    tl.fields.extend(f for f in (I('cavities', _tr('模穴数')), B('customer_asset', _tr('客户资产')), S('owner', _tr('资产归属'), hint=_tr('客户资产填客户名称')),
                                 S('asset_tag', _tr('资产编号'), list=False), N('std_cycle_s', _tr('标准循环 s'), list=False)) if f.name not in have)
    if ('mold_move', 'tooling') not in tl.children:
        tl.children.append(('mold_move', 'tooling'))
