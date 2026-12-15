"""业务配置中心 · 流程与规则：公式、校验规则（含巡检记录）、字段默认值矩阵、SLA（含超时记录）、预警规则（含预警记录 / 计数）、代理与委托。表按 schema_rules.py 建。"""
TITLE = '业务配置中心：公式 / 校验规则 / 默认值矩阵 / SLA / 预警规则 / 代理与委托'


def up(op):
    from ..schema_rules import ENTITIES_RULES
    for e in ENTITIES_RULES:
        op.create_table(e.name)
    op.create_index('ix_alert_state_rule_obj', 'alert_state', ['rule', 'object'])
    op.create_index('ix_sla_breach_rule_rec', 'sla_breach', ['rule', 'entity', 'record_id'])
