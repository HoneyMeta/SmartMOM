"""内置设备模拟器（接入方式 = 内置模拟器的产品）：没有真实设备时，按物模型给属性出值、偶尔报事件、回复指令、走 OTA 升级进度。
演示库的模拟设备和测试都用它；走的是和真实设备一样的上报 / 确认 / 进度入口（devices.report / commands.on_ack / ota.on_progress）。

出值：数值属性在 [min, max] 里按 10 分钟周期的正弦 + 小噪声（没有范围时按 0..100）；布尔 / 运行状态大部分时间为真；枚举慢慢轮换；
写过的属性（读写属性被“写属性”改过）保持写入的值。数值越过范围的 92% 时报产品里第一个告警 / 故障级事件（同一事件 10 分钟内只报一次）。
指令：下一个周期确认（写属性改模拟值；服务返回 {"result": "ok"}）。OTA：每个周期进度 +25（下载 → 安装 → 成功），版本号含 "bad" 的固件模拟失败。
"""
from ..i18n import _tr  # noqa: F401
import math
import random
import threading
import time
from collections import deque

from .. import db
from . import devices as D, model as M

_q: dict = {}               # 设备 id -> deque[指令]
_state: dict = {}           # 设备 id -> {'set': {属性: 值}, 'ev': {事件: 上次时间}}
_ota: dict = {}             # 明细 id -> 进度
_lock = threading.Lock()
PERIOD_S = 600


def enqueue(dev_id, cmd: dict):
    with _lock:
        _q.setdefault(dev_id, deque()).append(cmd)


def ota_start(item_id):
    with _lock:
        _ota[item_id] = 0


def value(p: dict, dev_id: int, t: float, st: dict):
    if p['id'] in st.get('set', {}):
        return st['set'][p['id']]
    ty = p.get('type')
    rnd = random.Random(f"{dev_id}:{p['id']}:{int(t // 5)}")
    phase = (dev_id * 37 + sum(map(ord, p['id']))) % 100 / 100
    if ty == 'bool':
        return (math.sin(2 * math.pi * (t / (PERIOD_S * 3) + phase)) > -0.85) if p.get('role') in ('state', None) else rnd.random() > 0.5
    if ty == 'enum':
        keys = list((p.get('enum') or {'0': ''}).keys())
        k = keys[int(t // 300 + phase * 10) % len(keys)] if p.get('role') != 'state' else (keys[1] if len(keys) > 1 and math.sin(t / PERIOD_S + phase * 6) > -0.8 else keys[0])
        return int(k) if k.lstrip('-').isdigit() else k
    if ty == 'text':
        return p.get('desc') or ''
    lo, hi = p.get('min'), p.get('max')
    lo = 0.0 if lo is None else lo
    hi = lo + 100.0 if hi is None else hi
    mid, amp = (lo + hi) / 2, (hi - lo) * 0.22
    if p.get('role') in ('energy', 'count'):          # 累计量：随时间增长
        span = hi - lo or 100
        return round(lo + (t / 3600 * span / 24 + phase * span) % span, 2) if ty == 'float' else int(lo + (t / 30 + phase * 1000) % (span or 1000))
    v = mid + amp * math.sin(2 * math.pi * (t / PERIOD_S + phase)) + rnd.gauss(0, (hi - lo) * 0.015)
    v = max(lo, min(hi, v))
    return int(round(v)) if ty == 'int' else round(v, 2)


def step(c, t_wall=None) -> dict:
    """一个周期：出值上报、处理指令、OTA 进度。返回 {devices, acks, ota}。"""
    from . import commands as C, ota as O
    t = t_wall or time.time()
    prods = {p['id']: p for p in db.rows(c, 'thing_product', protocol='sim')}
    n = acks = oo = 0
    if prods:
        from ..schema import TABLES
        dt = TABLES['thing_device']
        for d in db.rows(c, 'thing_device', dt.c.product.in_(list(prods)), dt.c.enabled.isnot(False), order=dt.c.id):
            prod = prods[d['product']]
            tsl = M.tsl_of(prod)
            st = _state.setdefault(d['id'], {'set': {}, 'ev': {}})
            # 指令（先处理：写属性的新值这一周期就上报）
            with _lock:
                q = _q.pop(d['id'], deque())
            for cmd in q:
                if cmd['kind'] == 'set':
                    st['set'][cmd['ident']] = cmd['value']
                    ok = C.on_ack(c, d, cmd['code'], True, {'value': cmd['value']})
                else:
                    ok = C.on_ack(c, d, cmd['code'], True, {'result': 'ok', **({'echo': cmd['params']} if cmd.get('params') else {})})
                acks += ok
            vals = {p['id']: value(p, d['id'], t, st) for p in tsl['properties']}
            D.report(c, db.get(c, 'thing_device', d['id']), vals, source='sim')
            n += 1
            # 事件：数值越过范围的 92%
            ev = next((e for e in tsl['events'] if e.get('level') in ('warn', 'fault')), None)
            if ev:
                for p in tsl['properties']:
                    if p.get('type') in ('int', 'float') and p.get('max') is not None and p.get('role') not in ('energy', 'count'):
                        lo = p.get('min') or 0
                        if vals[p['id']] >= lo + (p['max'] - lo) * 0.92 and t - st['ev'].get(ev['id'], 0) > 600:
                            st['ev'][ev['id']] = t
                            D.event(c, db.get(c, 'thing_device', d['id']), ev['id'], {p['id']: vals[p['id']]}, source='sim')
                            break
    # OTA
    with _lock:
        items = list(_ota.items())
    for iid, prog in items:
        it = db.get(c, 'thing_ota_item', iid)
        if not it or it['state'] in ('success', 'failed', 'cancelled', 'timeout'):
            with _lock:
                _ota.pop(iid, None)
            continue
        fw = O.firmware_of_item(c, it)
        prog = min(100, prog + 25)
        bad = 'bad' in str((fw or {}).get('version') or '').lower()
        if bad and prog >= 50:
            O.on_progress(c, it['device'], it['token'], 'failed', prog, _tr('模拟：固件校验失败'))
            with _lock:
                _ota.pop(iid, None)
        elif prog >= 100:
            O.on_progress(c, it['device'], it['token'], 'success', 100, version=(fw or {}).get('version'))
            with _lock:
                _ota.pop(iid, None)
        else:
            O.on_progress(c, it['device'], it['token'], 'downloading' if prog < 60 else 'installing', prog)
            with _lock:
                _ota[iid] = prog
        oo += 1
    return {'devices': n, 'acks': acks, 'ota': oo}


def reset():
    with _lock:
        _q.clear()
        _state.clear()
        _ota.clear()
