"""MQTT 客户端的公共用法（采集 collector.py、设备接入 iot/mqtt.py）：断线由我们自己的循环重连、重新订阅。

amqtt 自带的重连（auto_reconnect，默认开）不恢复订阅：broker 断开一秒再回来，连接在、状态是"已连接"，但再也收不到消息。
关掉它以后，断线时 amqtt 用取消（CancelledError）结束等待中的收消息，和"我们自己的任务被取消"长得一样，所以在 next_message 里分开。
"""
import asyncio

from .i18n import _tr


def client(client_id):
    from amqtt.client import MQTTClient
    return MQTTClient(client_id=client_id, config={'auto_reconnect': False})


async def subscribe(cli, topics):
    """订阅；broker 拒绝（账号没有权限）时报错，而不是显示"已连接"却没有数据。"""
    codes = await cli.subscribe(topics)
    bad = [t for (t, _), c in zip(topics, codes or []) if c >= 0x80]
    if bad:
        raise PermissionError(_tr('broker 拒绝了订阅：{t}（检查账号的主题权限）', t=', '.join(bad)))


async def next_message(cli, timeout=None):
    """下一条消息。没消息到时抛 asyncio.TimeoutError（只在给了 timeout 时），连接断开抛 ConnectionError，自己的任务被取消才抛 CancelledError。"""
    t = asyncio.ensure_future(cli.deliver_message(timeout_duration=timeout))
    try:
        await asyncio.wait({t})
    except asyncio.CancelledError:
        t.cancel()
        raise
    if t.cancelled():
        raise ConnectionError(_tr('和 broker 的连接断开了'))
    m = t.result()
    if m is None:
        raise ConnectionError(_tr('和 broker 的连接断开了'))
    return m
