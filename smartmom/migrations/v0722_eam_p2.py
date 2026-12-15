"""设备运维与健康（二期）：PHM——特征库、算法类型、故障模式、预测模型 / 模型特征 / 模型实例、预测结果、健康快照、诊断案例（告警 / 证据）、
维护建议、关键度评估规则；组态画面；FastBee 产品固件、指令权限与指令记录。设备补关键度与健康分，费率补停机损失层级，维修 / 点检保养工单补来源维护建议。
"""
TITLE = '设备运维与健康（二期）：PHM 预测性维护 / 诊断案例 / 维护建议 / 关键度 / 组态 / 固件与指令'

ADD_COLS = {
    'equipment': ['crit_prod', 'crit_safety', 'crit_quality', 'crit_cost', 'crit_redund', 'criticality', 'crit_score', 'health_score', 'health_grade'],
    'cost_rate': ['level', 'workshop', 'line', 'currency'],
    'repair_order': ['suggestion'],
    'maint_record': ['suggestion'],
    'eval_rule': ['cmd_ident', 'cmd_value'],
}


def up(op):
    from ..schema_eam_ext import ENTITIES_EAM_P2
    for e in ENTITIES_EAM_P2:
        op.create_table(e.name)
    for t, cols in ADD_COLS.items():
        for col in cols:
            op.add_column(t, col)
    op.create_index('ix_health_snapshot_eq_t', 'health_snapshot', ['equipment', 't'])
    op.create_index('ix_phm_prediction_eq_status', 'phm_prediction', ['equipment', 'status'])
    from .v0720_eam_p1 import _grant
    op.run(_grant, '内置角色补上下发指令（受指令权限约束）')
