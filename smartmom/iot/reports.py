"""物联网平台的报表数据集：报表设计器、看板（C2 的看板模板 /board/<编码>）都能用。演示库的“物联网运行看板”（IOT-OPS）就是用这几个数据集做的。"""
from ..i18n import _tr  # noqa: F401

DATASETS = [
    ('thing_device', '物联网设备', '物联网', 'thing_device', dict(time='last_seen', joins=[('product', 'name', '产品')], desc='设备、在线状态、最近上报、固件版本')),
    ('thing_cmd', '指令记录', '物联网', 'thing_cmd', dict(time='t', desc='下发的指令：通道、状态（已确认 / 失败 / 超时）、来源')),
    ('thing_event', '设备事件', '物联网', 'thing_event', dict(time='t', desc='设备事件和上线 / 离线')),
    ('thing_ota_item', '升级明细', '物联网', 'thing_ota_item', dict(time='reported_at', desc='每台设备的升级结果和进度')),
]


def register_datasets():
    from ..impl import reports
    for key, label, module, entity, kw in DATASETS:
        reports.dataset(key, label, module, entity, **kw)
