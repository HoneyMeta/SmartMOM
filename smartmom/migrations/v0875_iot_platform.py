"""物联网平台（I）：产品与物模型、设备、分组、事件、指令记录、指令授权、固件包、升级任务与明细、视频通道、设备接入凭证；
评估规则补场景联动字段（触发方式 / 物联网对象 / 定时 / 安灯 / 维修工单 / 消息通道 / 指令目标），规则触发记录补物联网设备与联动结果。"""
TITLE = '物联网平台：物模型 / 设备 / 指令 / OTA / 视频通道 / 接入凭证；场景联动'

ADD_COLS = {
    'eval_rule': ['linkage', 'trigger', 'thing_product', 'thing_device', 'thing_group', 'event_ident', 'at_times', 'weekdays', 'every_min', 'last_sched',
                  'do_andon', 'do_repair', 'channel', 'cmd_device'],
    'rule_fire': ['thing_device', 'andon', 'repair_order', 'command'],
}


def up(op):
    from ..schema_iot import ENTITIES_IOT
    for e in ENTITIES_IOT:
        op.create_table(e.name)
    op.create_table('thing_cred')
    for t, cols in ADD_COLS.items():
        for col in cols:
            op.add_column(t, col)
    op.create_index('ix_thing_event_dev_t', 'thing_event', ['device', 't'])
    op.create_index('ix_thing_cmd_status', 'thing_cmd', ['status'])
