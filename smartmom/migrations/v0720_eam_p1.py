"""设备运维与健康（一期）：EAM 基础设置、点检 / 巡检 / 保养、整改、故障申报、领用申请、模具领还与寿命策略、安全作业、资产、
物联网（FastBee）镜像与监控点、评估规则（测点告警）。新表按 schema_eam_ext.ENTITIES_EAM_P1 建；已有实体补列；内置角色补写权限。
"""
from datetime import datetime

import sqlalchemy as sa

TITLE = '设备运维与健康（一期）：EAM 设置 / 点巡检保养 / 整改 / 故障与领用 / 模具 / 安全作业 / 资产 / 物联网 / 告警规则'

ADD_COLS = {
    'equipment': ['category', 'alias', 'brand', 'spec', 'grade', 'safety_level', 'dept', 'owner', 'workshop', 'manufacturer', 'fastbee_id', 'asset_no', 'run_hours'],
    'device_template': ['category_ref', 'alias_name', 'brand', 'spec', 'grade', 'safety_level', 'manufacturer', 'status'],
    'team': ['is_maint', 'alias', 'workshop', 'leader_emp', 'members', 'status', 'created_by'],
    'spare_part': ['ptype', 'active', 'manufacturer'],
    'spare_txn': ['in_type', 'src_no', 'supplier', 'warehouse', 'acceptor', 'amount', 'status', 'spare_request'],
    'tooling': ['category', 'set_no', 'auth_no', 'acquire', 'cavities_cust', 'life_unit', 'check_valid_to', 'check_status', 'life_level', 'published_at'],
    'tooling_type': ['category', 'process', 'key_spec', 'life_unit', 'default_life', 'status'],
    'maint_plan': ['tpl', 'route', 'level', 'freq', 'weekday', 'monthday', 'exec_time', 'valid_from', 'valid_to', 'team', 'executors', 'due_hours', 'gen_rule',
                   'next_gen', 'orders', 'status'],
    'maint_record': ['kind', 'source', 'status', 'tpl', 'route', 'level', 'plan_time', 'due_time', 'start_time', 'end_time', 'team', 'reviewer', 'reviewed_at',
                     'review_note', 'items_total', 'abnormal', 'progress', 'equip_count', 'work_hours', 'record_status', 'fault_report'],
    'repair_order': ['src_biz', 'fault_report', 'src_wo', 'req_type', 'team', 'reviewer', 'expect_by', 'approval', 'node', 'symptom', 'work_hours', 'executors',
                     'labor_cost', 'parts_cost', 'outsource_cost', 'total_cost'],
}
BACKFILL = {('maint_plan', 'status'): 'active', ('device_template', 'status'): 'active', ('team', 'status'): 'active', ('spare_part', 'active'): True,
            ('tooling_type', 'status'): 'active'}


def up(op):
    from ..schema_eam_ext import ENTITIES_EAM_P1
    for e in ENTITIES_EAM_P1:
        op.create_table(e.name)
    for t, cols in ADD_COLS.items():
        for col in cols:
            op.add_column(t, col, backfill=BACKFILL.get((t, col)))
    op.create_index('ix_maint_record_kind_status', 'maint_record', ['kind', 'status'])
    op.create_index('ix_rule_fire_rule_equipment', 'rule_fire', ['rule', 'equipment'])
    op.create_index('ix_iot_hourly_eq_point_hour', 'iot_hourly', ['equipment', 'point', 'hour'])
    op.run(_grant, '内置角色补上设备运维 / 安全作业 / 资产 / 设备健康 / 物联网的写权限')


def _grant(conn):
    from ..schema import role_t
    from ..schema_eam_ext import ROLE_GRANTS
    now = datetime.now().replace(microsecond=0)
    for code, add in ROLE_GRANTS.items():
        r = conn.execute(sa.select(role_t.c.id, role_t.c.perms, role_t.c.builtin).where(role_t.c.code == code)).first()
        if r is None or not r.builtin:
            continue
        cur = list(r.perms or [])
        new = cur + [p for p in add if p not in cur]
        if new != cur:
            conn.execute(role_t.update().where(role_t.c.id == r.id).values(perms=new, updated_at=now))
