"""本平台 MQTT：主题规范、平台连接（订阅设备上行、下发指令 / OTA）、自带 broker（可选）和设备认证 / 主题权限。

主题（前缀 = 系统参数 iot_topic_prefix，默认 mom/；<设备> = 设备编码）：
  上行（设备发）  <前缀><设备>/props         属性上报 {"标识符": 值, …} 或 {"params": {…}}
                  <前缀><设备>/event         事件 {"id": 事件标识, "params": {…}}
                  <前缀><设备>/ack           指令回复 {"id": 指令单号, "code": 0（成功）, "msg", "output": {…}}
                  <前缀><设备>/status        在线状态 "online" / "offline"（建议设成遗嘱消息）
                  <前缀><设备>/ota/progress  升级进度 {"task": 令牌, "state": downloading|installing|success|failed, "progress": 0-100, "msg", "version"}
  下行（平台发）  <前缀><设备>/cmd           指令 {"id": 指令单号, "type": "set"|"invoke", "identifier", "params", "ts"}
                  <前缀><设备>/ota           升级通知 {"task", "version", "url", "size", "sha256", "name"} / 取消 {"task", "cancel": true}
设备认证：用户名 = 设备编码，密码 = 设备的接入密码（只存哈希）。主题权限：设备只能发自己的上行主题、只能订阅自己的 <前缀><设备>/ 下的主题。

broker 二选一：
  自带 broker   系统参数 iot_broker_port（> 0 启用，绑定 iot_broker_bind，默认 0.0.0.0）：amqtt broker 跑在服务进程里，用下面的认证 / 主题插件；
                平台自己用进程内随机生成的服务账号连上去。
  外部 broker   iot_mqtt_url（如 mqtt://emqx:1883）+ iot_mqtt_user / iot_mqtt_password（平台的服务账号）；broker 的 HTTP 认证 / ACL 指向
                POST /api/iot/mqtt/auth、/api/iot/mqtt/acl（EMQX HTTP 认证格式；mosquitto-go-auth 用 ?mode=status），
                设置了 iot_hook_token 时请求头要带 X-IoT-Hook-Token。
"""
from ..i18n import _tr
import asyncio
import hmac
import json
import logging
import queue
import secrets
import threading
import time
from dataclasses import dataclass

from .. import db

log = logging.getLogger('mes.iot.mqtt')
UP = ('props', 'event', 'ack', 'status', 'ota/progress')
DOWN = ('cmd', 'ota')
SERVICE_USER = '__smartmom__'
_SERVICE_PW = secrets.token_urlsafe(24)
_cfg: dict = {'prefix': 'mom/', 'at': 0.0}


def settings(c=None) -> dict:
    def go(cn):
        g = lambda k, d='': db.setting(cn, k) or d  # noqa: E731
        return {'prefix': norm_prefix(g('iot_topic_prefix', 'mom/')), 'url': g('iot_mqtt_url'), 'user': g('iot_mqtt_user'), 'password': g('iot_mqtt_password'),
                'broker_port': int(float(g('iot_broker_port', '0') or 0)), 'broker_bind': g('iot_broker_bind', '0.0.0.0'), 'hook_token': g('iot_hook_token'),
                'public_url': g('iot_public_url'), 'live_write': g('iot_live_write', '1') != '0'}
    if c is not None:
        return go(c)
    with db.engine.connect() as cn:
        return go(cn)


def norm_prefix(p) -> str:
    p = str(p or '').strip().lstrip('/')
    return p if not p or p.endswith('/') else p + '/'


def prefix() -> str:
    if time.time() - _cfg['at'] > 10:
        try:
            _cfg['prefix'] = settings()['prefix']
        except Exception:      # noqa: BLE001
            pass
        _cfg['at'] = time.time()
    return _cfg['prefix']


def topic(dev_code, kind) -> str:
    return f'{prefix()}{dev_code}/{kind}'


def parse_topic(t: str):
    """上行主题 → (设备编码, 类别)；不是上行主题返回 None。"""
    p = prefix()
    if not t.startswith(p):
        return None
    rest = t[len(p):]
    dev, _, kind = rest.partition('/')
    if not dev or kind not in UP:
        return None
    return dev, kind


def acl_ok(username: str, t: str, action: str) -> bool:
    """设备主题权限：发布只能发自己的上行主题；订阅 / 接收只能是自己名下的主题（可带通配符）。"""
    if not username or not t:
        return False
    if username == SERVICE_USER:
        return True
    base = f'{prefix()}{username}/'
    if action == 'publish':
        return t in {base + k for k in UP}
    return t.startswith(base) and '+' not in username and '#' not in username


# ───────────────────────── 自带 broker 的插件 ─────────────────────────
try:
    from amqtt.contexts import Action
    from amqtt.plugins.base import BaseAuthPlugin, BaseTopicPlugin

    class DeviceAuth(BaseAuthPlugin):
        """设备认证：用户名 = 设备编码，密码对得上设备的接入凭证；平台服务账号用进程内的随机密码。"""

        @dataclass
        class Config:
            pass

        async def authenticate(self, *, session) -> bool:
            u = session.username if session else None
            pw = session.password if session else None
            if isinstance(pw, (bytes, bytearray)):
                pw = pw.decode('utf-8', 'replace')
            if not u:
                return False
            if u == SERVICE_USER:
                return hmac.compare_digest(str(pw or ''), _SERVICE_PW)
            from . import devices as D
            d = await asyncio.to_thread(D.cred_check, u, pw)
            return d is not None

    class DeviceTopics(BaseTopicPlugin):
        """主题权限（见 acl_ok）。"""

        @dataclass
        class Config:
            pass

        async def topic_filtering(self, *, session=None, topic=None, action=None) -> bool:
            u = session.username if session else None
            a = 'publish' if action == Action.PUBLISH else 'subscribe' if action == Action.SUBSCRIBE else 'receive'
            return acl_ok(u, topic or '', a)
except ImportError:          # amqtt 没装：自带 broker 不可用（外部 broker + HTTP 钩子照常）
    DeviceAuth = DeviceTopics = None


# ───────────────────────── 平台连接 ─────────────────────────
class Link:
    """平台的 MQTT 连接：订阅全部设备的上行主题（消息交给工作线程入库），下发指令 / OTA 通知。"""

    def __init__(self):
        self.loop: asyncio.AbstractEventLoop | None = None
        self.cli = None
        self.task = None
        self.broker = None
        self.broker_port = 0
        self.connected = False
        self.status = ''
        self.url = ''
        self.stats = {'rx': 0, 'tx': 0, 'errors': 0, 'dropped': 0}
        self.q: queue.Queue = queue.Queue(maxsize=50000)
        self.worker = None
        self._thread = None

    # 生命周期
    async def start(self):
        self.loop = asyncio.get_running_loop()
        self._ensure_worker()
        self.task = asyncio.ensure_future(self.run())

    def restart_threadsafe(self):
        if self.loop:
            self.loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self._restart()))

    async def _restart(self):
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except BaseException:      # noqa: BLE001
                pass
        await self._stop_broker()
        self.task = asyncio.ensure_future(self.run())

    def start_thread(self):
        """独立线程里跑一个事件循环（测试 / 命令行用；服务里用 start() 挂在主循环上）。"""
        ready = threading.Event()

        def go():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)

            async def main():
                await self.start()
                ready.set()
                while True:
                    await asyncio.sleep(3600)
            try:
                loop.run_until_complete(main())
            except BaseException:      # noqa: BLE001
                pass
        self._thread = threading.Thread(target=go, name='iot-mqtt', daemon=True)
        self._thread.start()
        ready.wait(10)

    def stop_threadsafe(self, timeout=10):
        if not self.loop:
            return

        async def stop():
            if self.task:
                self.task.cancel()
            try:
                if self.cli:
                    await self.cli.disconnect()
            except Exception:      # noqa: BLE001
                pass
            await self._stop_broker()
        try:
            asyncio.run_coroutine_threadsafe(stop(), self.loop).result(timeout)
        except Exception:      # noqa: BLE001
            pass
        self.connected = False

    async def _stop_broker(self):
        if self.broker:
            try:
                await self.broker.shutdown()
            except Exception:      # noqa: BLE001
                pass
            self.broker = None
            self.broker_port = 0

    async def _start_broker(self, cfg):
        from amqtt.broker import Broker
        if DeviceAuth is None:
            raise RuntimeError(_tr('没有安装 amqtt'))
        conf = {'listeners': {'default': {'type': 'tcp', 'bind': f"{cfg['broker_bind'] or '0.0.0.0'}:{cfg['broker_port']}"}},
                'plugins': {f'{__name__}.DeviceAuth': {}, f'{__name__}.DeviceTopics': {}}}
        self.broker = Broker(conf)
        await self.broker.start()
        self.broker_port = cfg['broker_port']

    async def run(self):
        from amqtt.client import MQTTClient
        while True:
            try:
                cfg = await asyncio.to_thread(settings)
            except Exception as ex:      # noqa: BLE001
                self.status = str(ex)[:120]
                await asyncio.sleep(10)
                continue
            _cfg.update(prefix=cfg['prefix'], at=time.time())
            if cfg['broker_port'] > 0 and self.broker_port != cfg['broker_port']:
                await self._stop_broker()
                try:
                    await self._start_broker(cfg)
                except Exception as ex:      # noqa: BLE001
                    self.status = _tr('自带 broker 启动失败：{e}', e=str(ex)[:120])
                    log.warning('iot broker: %s', ex)
                    await asyncio.sleep(15)
                    continue
            elif cfg['broker_port'] <= 0 and self.broker:
                await self._stop_broker()
            if self.broker:
                url = f"mqtt://{SERVICE_USER}:{_SERVICE_PW}@127.0.0.1:{cfg['broker_port']}/"
                self.url = f"mqtt://127.0.0.1:{cfg['broker_port']} ({_tr('自带 broker')})"
            elif cfg['url']:
                u = cfg['url'] if cfg['url'].startswith('mqtt') else 'mqtt://' + cfg['url']
                if cfg['user']:
                    scheme, _, rest = u.partition('://')
                    u = f"{scheme}://{cfg['user']}:{cfg['password']}@{rest}"
                url = u.rstrip('/') + '/'
                self.url = cfg['url']
            else:
                self.connected = False
                self.url = ''
                self.status = _tr('未配置（设置 › 设备接入：自带 broker 端口或外部 broker 地址）')
                await asyncio.sleep(15)
                continue
            self.cli = MQTTClient(client_id=f'smartmom-iot-{secrets.token_hex(3)}', config={'auto_reconnect': False})
            try:
                await self.cli.connect(url)
                await self.cli.subscribe([(f"{cfg['prefix']}+/{k}", 1) for k in UP])
                self.connected = True
                self.status = _tr('已连接')
                while True:
                    msg = await self.cli.deliver_message()
                    if msg is None:
                        break
                    self.stats['rx'] += 1
                    try:
                        self.q.put_nowait((msg.topic, bytes(msg.data or b'')))
                    except queue.Full:
                        self.stats['dropped'] += 1
            except asyncio.CancelledError:
                self.connected = False
                try:
                    await self.cli.disconnect()
                except Exception:      # noqa: BLE001
                    pass
                raise
            except Exception as ex:      # noqa: BLE001
                self.status = _tr('连接失败：{e}', e=str(ex)[:120])
                log.info('iot mqtt link: %s', ex)
            self.connected = False
            try:
                await self.cli.disconnect()
            except Exception:      # noqa: BLE001
                pass
            await asyncio.sleep(5)

    # 发布（任意线程）
    def publish(self, t, payload, qos=1, retain=False) -> tuple[bool, str]:
        if not self.loop or not self.cli or not self.connected:
            return False, _tr('平台 MQTT 未连接（{s}）', s=self.status or _tr('未启动'))
        data = (json.dumps(payload, ensure_ascii=False, default=str) if not isinstance(payload, (bytes, str)) else payload)
        data = data.encode('utf-8') if isinstance(data, str) else data
        fut = asyncio.run_coroutine_threadsafe(self.cli.publish(t, data, qos=qos, retain=retain), self.loop)
        try:
            in_loop = asyncio.get_running_loop() is self.loop
        except RuntimeError:
            in_loop = False
        if in_loop:
            self.stats['tx'] += 1
            return True, ''
        try:
            fut.result(timeout=8)
            self.stats['tx'] += 1
            return True, ''
        except Exception as ex:      # noqa: BLE001
            self.stats['errors'] += 1
            return False, _tr('发布失败：{e}', e=str(ex)[:120] or ex.__class__.__name__)

    # 上行消息处理（工作线程，串行）
    def _ensure_worker(self):
        if self.worker and self.worker.is_alive():
            return
        self.worker = threading.Thread(target=self._work, name='iot-mqtt-worker', daemon=True)
        self.worker.start()

    def _work(self):
        while True:
            t, data = self.q.get()
            try:
                handle(t, data)
            except Exception:      # noqa: BLE001
                self.stats['errors'] += 1
                log.exception('iot mqtt message %s', t)

    def info(self) -> dict:
        return {'connected': self.connected, 'status': self.status, 'url': self.url, 'broker_port': self.broker_port, 'queue': self.q.qsize(), **self.stats}


LINK = Link()


def publish(t, payload, qos=1, retain=False) -> tuple[bool, str]:
    return LINK.publish(t, payload, qos, retain)


def publish_once(endpoint, t, payload, qos=1, timeout=8) -> tuple[bool, str]:
    """临时连一个 broker 发一条（MQTT / UNS 数据源的 /set 写入）。"""
    from amqtt.client import MQTTClient
    from .commands import _run
    url = endpoint or 'mqtt://127.0.0.1:1883'
    if not url.startswith('mqtt'):
        url = 'mqtt://' + url

    async def go():
        cli = MQTTClient(client_id=f'smartmom-set-{secrets.token_hex(3)}', config={'auto_reconnect': False})
        await asyncio.wait_for(cli.connect(url.rstrip('/') + '/'), timeout)
        try:
            data = json.dumps(payload, ensure_ascii=False, default=str).encode('utf-8')
            await asyncio.wait_for(cli.publish(t, data, qos=qos), timeout)
        finally:
            try:
                await cli.disconnect()
            except Exception:      # noqa: BLE001
                pass
    try:
        _run(go())
        return True, ''
    except Exception as ex:      # noqa: BLE001
        return False, _tr('发布失败：{e}', e=str(ex)[:120] or ex.__class__.__name__)


def _json(data: bytes):
    s = data.decode('utf-8', 'replace').strip() if data else ''
    if not s:
        return None
    try:
        return json.loads(s)
    except ValueError:
        return s


def handle(t: str, data: bytes) -> bool:
    """一条上行消息入库（平台连接的工作线程调用；测试也直接调）。"""
    from . import commands as C, devices as D, ota as O
    hit = parse_topic(t)
    if not hit:
        return False
    code, kind = hit
    payload = _json(data)
    with db.engine.begin() as c:
        dev = db.get(c, 'thing_device', code=code)
        if not dev or dev.get('enabled') is False:
            return False
        if kind == 'props':
            vals = payload.get('params') if isinstance(payload, dict) and isinstance(payload.get('params'), dict) else payload
            if isinstance(vals, dict):
                D.report(c, dev, vals, source='mqtt')
        elif kind == 'event':
            if isinstance(payload, dict) and payload.get('id'):
                D.event(c, dev, str(payload['id'])[:48], payload.get('params') if 'params' in payload else payload.get('data'), source='mqtt')
        elif kind == 'ack':
            if isinstance(payload, dict) and payload.get('id'):
                okv = payload.get('code', 0)
                C.on_ack(c, dev, payload['id'], str(okv) in ('0', 'ok', 'True', 'true', '200'), payload.get('output'), payload.get('msg'))
        elif kind == 'status':
            st = payload.get('state') if isinstance(payload, dict) else payload
            D.conn_status(c, dev, str(st).lower() in ('online', '1', 'true', 'connected'))
        elif kind == 'ota/progress':
            if isinstance(payload, dict) and payload.get('task'):
                O.on_progress(c, dev['id'], payload['task'], payload.get('state'), payload.get('progress'), payload.get('msg'), payload.get('version'))
    D.flush_feed()
    return True
