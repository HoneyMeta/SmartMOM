"""The broker goes away and comes back: collection must go on by itself. No server, no plant simulator, no LLM.

    python tests/mqtt_reconnect_check.py

A  data source over MQTT (smartmom/collector.py): a 1 s drop, a 12 s drop, a refused subscription
B  IoT device link (smartmom/iot/mqtt.py): a 1 s drop, a 12 s drop
C  data source over OPC UA, polled: the server goes away for 2 s
The broker and the OPC UA server run in their own process and are killed, like a gateway that loses power.
"""
import asyncio
import logging
import os
import socket
import subprocess
import sys
import tempfile
import time

sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix='hm_mqtt_')
os.environ['HM_DATA'] = os.environ['MOM_DATA'] = TMP
logging.basicConfig(level=logging.ERROR)
for n in ('amqtt', 'transitions', 'smartmom', 'mes'):
    logging.getLogger(n).setLevel(logging.CRITICAL)

from amqtt.client import MQTTClient  # noqa: E402

from smartmom.collector import Collector  # noqa: E402
from smartmom.iot import mqtt as IOT  # noqa: E402

with socket.socket() as s:
    s.bind(('127.0.0.1', 0))
    PORT = s.getsockname()[1]
URL = f'mqtt://127.0.0.1:{PORT}'
BROKER = '''
import asyncio, logging, sys
logging.disable(50)
from amqtt.broker import Broker
async def main():
    conf = {'listeners': {'default': {'type': 'tcp', 'bind': '127.0.0.1:%s' % sys.argv[1]}}, 'plugins': {'amqtt.plugins.authentication.AnonymousAuthPlugin': {'allow_anonymous': True}}}
    await Broker(conf).start()
    await asyncio.sleep(9999)
asyncio.run(main())
'''
OPC = '''
import asyncio, logging, sys
logging.disable(50)
from asyncua import Server, ua
async def main():
    s = Server(); await s.init(); s.set_endpoint('opc.tcp://127.0.0.1:%s/x/' % sys.argv[1])
    ns = await s.register_namespace('x')
    v = await s.nodes.objects.add_variable(ua.NodeId('T1', ns), 'T1', 1.0)
    async with s:
        n = 0
        while True:
            n += 1; await v.write_value(float(n)); await asyncio.sleep(.1)
asyncio.run(main())
'''
results = []


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, str(detail)[:300], flush=True)


async def broker(code=BROKER):
    p = subprocess.Popen([sys.executable, '-c', code, str(PORT)])
    for _ in range(100):
        await asyncio.sleep(.1)
        with socket.socket() as s:
            s.settimeout(.2)
            if s.connect_ex(('127.0.0.1', PORT)) == 0:
                return p
    raise RuntimeError('the server did not start')


async def publisher(topic):
    n = 0
    while True:
        cli = MQTTClient(config={'auto_reconnect': False})
        try:
            await cli.connect(URL + '/')
            while cli.session.transitions.is_connected():
                n += 1
                await cli.publish(topic, b'{"n": %d}' % n, 0)
                await asyncio.sleep(.1)
        except Exception:      # noqa: BLE001
            pass
        await asyncio.sleep(.3)


async def until(fn, seconds):
    t = time.time()
    while time.time() - t < seconds:
        if fn():
            return round(time.time() - t, 1)
        await asyncio.sleep(.1)
    return None


async def drop(p, seconds, code=BROKER):
    p.kill()
    p.wait()
    await asyncio.sleep(seconds)
    return await broker(code)


async def scenario(name, task, got, state, p):
    ok(f'{name}: messages arrive', await until(lambda: len(got) > 3, 20) is not None, len(got))
    for s in (1, 12):
        p = await drop(p, s)
        n = len(got)
        sec = await until(lambda: len(got) > n + 3, 30)
        ok(f'{name}: broker away for {s} s, collection goes on by itself', sec is not None and not task.done(), f'after {sec} s; task ended: {task.done()}; state: {state()}')
    return p


async def main():
    p = await broker()
    # A: data source
    got, st = [], []
    k = object.__new__(Collector)
    k.discovering = lambda dsid: 0
    k.submit = lambda kind, args: got.append(kind)
    k.set_status = lambda ds, msg, code='', **kw: st.append(code)
    ds = {'id': 1, 'code': 'GW', 'protocol': 'mqtt', 'prefix': 'f/', 'endpoint': URL}
    pub = asyncio.create_task(publisher('f/_mes/part'))
    t = asyncio.create_task(k.mqtt_loop(ds))
    p = await scenario('data source', t, got, lambda: st[-4:], p)
    ok('data source: the status showed the interruption', 'error' in st and st[-1] == 'connected', st)
    t.cancel()
    ok('data source: stopping it ends the task', await until(t.done, 5) is not None and t.cancelled())

    keep = MQTTClient.subscribe

    async def refuse(self, topics):
        return [0x80 for _ in topics]
    MQTTClient.subscribe = refuse
    st.clear()
    t = asyncio.create_task(k.mqtt_loop(ds))
    await until(lambda: st, 10)
    ok('data source: a subscription the broker refuses is an error, not "connected"', st and st[0] == 'error', st)
    t.cancel()
    MQTTClient.subscribe = keep
    pub.cancel()

    # B: IoT device link
    cfg = {'prefix': 'iot/', 'broker_port': 0, 'broker_bind': '', 'url': URL, 'user': '', 'password': ''}
    IOT.settings = lambda: dict(cfg)
    link = IOT.Link()
    pub = asyncio.create_task(publisher(f'iot/D1/{list(IOT.UP)[0]}'))
    t = asyncio.create_task(link.run())

    class Got:
        def __len__(self):
            return link.q.qsize()
    p = await scenario('device link', t, Got(), lambda: (link.connected, link.status), p)
    ok('device link: connected again', link.connected)
    t.cancel()
    pub.cancel()
    p.kill()
    p.wait()

    # C: OPC UA, polled
    from smartmom.factory.model import INDEX
    INDEX.ensure = lambda block=False: None
    INDEX.by_addr, INDEX.dirty = {2: {'ns=2;s=T1': {'address': 'ns=2;s=T1', 'period_ms': 200}}}, False
    vals = []
    k.emit = lambda ds, pt, v, ts=None, q=0: vals.append(v)
    k.unknown = lambda *a, **kw: None
    st.clear()
    p = await broker(OPC)
    t = asyncio.create_task(k.opcua_loop({'id': 2, 'code': 'OPC', 'protocol': 'opcua', 'endpoint': f'opc.tcp://127.0.0.1:{PORT}/x/', 'options': {'mode': 'poll'}}))
    ok('OPC UA polled: values arrive', await until(lambda: len(vals) > 3, 20) is not None, vals[-3:])
    p = await drop(p, 2, OPC)
    n = len(vals)
    sec = await until(lambda: len(vals) > n + 3, 40)
    ok('OPC UA polled: server away for 2 s, collection goes on by itself', sec is not None, f'after {sec} s; statuses {st}')
    t.cancel()
    p.kill()


try:
    asyncio.new_event_loop().run_until_complete(asyncio.wait_for(main(), 300))
except BaseException as ex:      # noqa: BLE001
    ok('the test ran to the end', False, f'{type(ex).__name__}: {ex}')
bad = [n for n, g in results if not g]
print(f'\n{len(results) - len(bad)}/{len(results)} passed', ('; failed: ' + ', '.join(bad)) if bad else '')
sys.stdout.flush()
os._exit(1 if bad else 0)
