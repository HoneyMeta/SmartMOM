"""物联网平台（自有）：卖 SmartMOM 不需要第三方物联网平台授权。

模块：
  model.py     产品与物模型（属性 / 服务 / 事件）：规整、校验、取值转换、JSON 导入导出、属性 → 采集点映射
  devices.py   设备：上报 → 设备影子（reported / desired）、在线 / 离线（数据新鲜度）、事件、接入凭证（PBKDF2）、IOT 数据源采集点
  commands.py  指令下发：权限 / 授权、两步确认、审计、通道（模拟器 / 本平台 MQTT / OPC UA / Modbus / MQTT 点位 /set）、确认 / 超时
  ota.py       固件包、升级任务（设备 / 分组 / 产品）、进度、重试 / 取消、下载
  linkage.py   场景联动 = 评估规则（eam_ext/alarm.py）的扩展：物联网对象、事件 / 上线 / 离线 / 定时触发、安灯 / 维修工单 / 消息通道 / 指令
  mqtt.py      主题规范、平台连接、自带 broker（amqtt）+ 设备认证 / 主题权限插件
  sim.py       内置设备模拟器（演示 / 测试）
  runtime.py   后台步进（超时、模拟器、在线状态、OTA、定时联动）
  api.py       接口 /api/iot/…；组态控件的设备属性绑定（scada_values）
  reports.py   报表 / 看板数据集（物联网设备、指令记录、设备事件、升级明细）
  seed_iot.py  演示数据（只在演示库、只补一次）
外部物联网平台（FastBee 等）的对接在 smartmom/eam_ext/iot.py，是“外部物联网平台对接”页面的一种连接器类型，本包不依赖它。
install(app) 在 app.build_app() 里调用一次。
"""
from ..i18n import _tr  # noqa: F401


def install(app):
    import asyncio
    from .. import crud
    from . import api, linkage, mqtt, reports, runtime
    from . import commands as C, devices as D
    app.include_router(api.router)
    linkage.install()
    reports.register_datasets()          # 报表设计器 / 看板的数据集
    if api.on_save not in crud.SAVE_HOOKS:
        crud.SAVE_HOOKS.append(api.on_save)
    if api.on_delete not in crud.DELETE_HOOKS:
        crud.DELETE_HOOKS.append(api.on_delete)
    if C.on_report not in D.REPORT_HOOKS:
        D.REPORT_HOOKS.append(C.on_report)
    if C.sync_desired not in D.STATE_HOOKS:
        D.STATE_HOOKS.append(C.sync_desired)

    @app.on_event('startup')
    async def _iot_start():
        asyncio.create_task(runtime.loop())
        await mqtt.LINK.start()
