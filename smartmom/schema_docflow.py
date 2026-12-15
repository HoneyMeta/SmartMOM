"""单据转换（docflow：选单 / 下推 / 反写 / 单据关系 / 自动生单）的实体：单据关系、生单异常、转换规则参数。
schema.py 在建表之前调用 extend(ENTITIES)。规则本身在代码里登记（smartmom/docflow），说明见 docs/dev/docflow.md；迁移 migrations/v0620_docflow.py。
"""
from .i18n import _tr  # noqa: F401
from .schema import B, DT, E, EN, I, N, S, T  # noqa: F401  （schema 正在初始化：这里只取它已定义的辅助函数）

LINK_ST = {'pending': '已占用', 'effective': '已反写'}
EXC_ST = {'open': '待处理', 'done': '已生成', 'manual': '转人工', 'ignored': '已忽略'}

ENTITIES_DOCFLOW = [
    # 行级单据关系：一行 = 目标单的一行（或整张单）来自源单的一行（或整张单）。数量参与控量；状态 = 已占用（目标单生成时）/ 已反写（目标单到了规则的反写时点）
    E('doc_link', '单据关系', '系统', [
        S('rule', '转换规则', search=True), S('src_entity', '源单类型'), I('src_id', '源单'), S('src_code', '源单号', search=True), I('src_line', '源单行', list=False),
        S('tgt_entity', '目标单类型'), I('tgt_id', '目标单'), S('tgt_code', '目标单号', search=True), I('tgt_line', '目标单行', list=False), N('qty', '数量'),
        EN('state', '状态', LINK_ST, default='pending'), S('created_by', '经办', list=False), DT('time', '时间')], internal=True),
    # 自动生单失败的清单：重试 / 转人工 / 忽略
    E('doc_exception', '单据生成异常', '系统', [
        S('rule', '转换规则', search=True), S('src_entity', '源单类型'), I('src_id', '源单'), S('src_code', '源单号', search=True), T('error', '原因'),
        I('tries', '重试次数', default=0), EN('status', '状态', EXC_ST, default='open'), S('handler', '处理人'), DT('time', '发生时间'),
        DT('resolved_at', '处理时间', list=False), I('tgt_id', '生成的目标单', list=False)],
      internal=True, actions={'retry': '重试', 'manual': '转人工', 'ignore': '忽略'}),
    # 每条规则的控制参数（不填 = 用规则自带的）：启用、允许超额、全部转完自动关闭源单、生单去重、自动生单
    E('doc_rule_cfg', '单据转换参数', '系统', [
        S('rule', '规则编码', req=True, unique=True, search=True), B('enabled', '启用', default=True), N('over_pct', '允许超额 %'),
        B('auto_close', '转完自动关闭源单', default=True), B('dedupe', '生单去重', default=True), B('auto_on', '自动生单', default=True), S('remark', '备注')],
      menu=False),
]


def extend(entities: list):
    entities.extend(ENTITIES_DOCFLOW)
