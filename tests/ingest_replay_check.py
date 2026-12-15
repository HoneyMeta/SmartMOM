"""断库补传不触发实时联动：python tests/ingest_replay_check.py（不需要服务、不需要大模型）。

数据库不可用时采集数据先写磁盘缓存，恢复后按原顺序补传。补传的是旧数据：设备状态、报警照常记进历史，
但不能再当成刚发生的事去触发智能体（起草维修单、发安灯……）。
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix='hm_replay_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ.setdefault('MOM_LANG', 'zh')

from smartmom import db, seed  # noqa: E402

db.init('sqlite:///' + os.path.join(TMP, 'mes.db').replace(chr(92), '/'))
from smartmom.app import build_app  # noqa: E402
build_app()
from smartmom import ingest  # noqa: E402
from smartmom.agent import runtime as RT  # noqa: E402
from smartmom.schema import TABLES  # noqa: E402

results = []


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, str(detail)[:200])


with db.engine.begin() as c:
    eid = db.insert(c, 'equipment', {'code': 'RP-1', 'name': 'replay test', 'etype': 'cnc'})
CALLS = []
RT.on_alarm = lambda e, msg, ts: CALLS.append(('alarm', msg))
RT.on_equipment_state = lambda e, prev, st, ts: CALLS.append(('state', st))
ING, GATE = ingest.ING, ingest.GATE
t0 = datetime(2026, 1, 1, 8, 0, 0)
ING.state[eid] = ('Idle', t0, 0)

ING._alarm(eid, 'E-LIVE', t0 + timedelta(minutes=1))
ING._state(eid, 'Executing', t0 + timedelta(minutes=2))
ok('实时数据：报警和状态变化触发联动', ('alarm', 'E-LIVE') in CALLS and ('state', 'Executing') in CALLS, CALLS)

CALLS.clear()
orig = GATE.dispatch
GATE.dispatch = lambda kind, args: (ING._alarm(eid, 'E-OLD', t0 + timedelta(minutes=3)), ING._state(eid, 'Stopped', t0 + timedelta(minutes=4)))
GATE._replay('tag', [])
GATE.dispatch = orig
with db.engine.connect() as c:
    msgs = [r['msg'] for r in db.rows(c, 'alarm', equipment=eid)]
    states = [r['state'] for r in db.rows(c, 'equip_state', equipment=eid)]
ok('补传的数据照常记进历史', 'E-OLD' in msgs and 'Stopped' in states, (msgs, states))
ok('补传的报警和状态变化不触发联动', CALLS == [], CALLS)
ok('补传结束后标记清掉', ING.replaying is False)

# 采集到的炉次和发运：账面库存不够、仓库不允许负库存时也要记下来（东西已经用掉 / 发走了），人工出库照样拦
from fastapi import HTTPException  # noqa: E402
from smartmom.services import warehouse as WH  # noqa: E402

with db.engine.begin() as c:
    raw = db.get(c, 'warehouse', wtype='raw') or db.get(c, 'warehouse', db.insert(c, 'warehouse', {'code': 'RP-RAW', 'name': 'raw', 'wtype': 'raw'}, raw=True))
    fg = db.get(c, 'warehouse', wtype='fg') or db.get(c, 'warehouse', db.insert(c, 'warehouse', {'code': 'RP-FG', 'name': 'fg', 'wtype': 'fg'}, raw=True))
    for w in (raw, fg):
        db.update(c, 'warehouse', w['id'], {'allow_neg': False}, raw=True)
    mid = (db.get(c, 'material', code='CM-CARB') or {}).get('id') or db.insert(c, 'material', {'code': 'CM-CARB', 'name': 'carburizer', 'mtype': 'raw', 'unit': 't'}, raw=True)
    if not db.get(c, 'charge_material', code='CM-CARB'):
        db.insert(c, 'charge_material', {'code': 'CM-CARB', 'name': 'carburizer', 'stock_t': 0}, raw=True)
    pid = db.insert(c, 'material', {'code': 'RP-FGP', 'name': 'finished part', 'mtype': 'product', 'unit': 'pcs'}, raw=True)


def on_hand(m, w):
    with db.engine.connect() as c:
        return sum(float(r['qty'] or 0) for r in db.rows(c, 'stock', material=m, warehouse=w))


def manual(m, w, q):
    try:
        with db.engine.begin() as c:
            WH.move(c, 'out', m, q, w)
        return 200
    except HTTPException as e:
        return e.status_code


have = on_hand(mid, raw['id'])
ok('人工出库超过库存：照样拦下', manual(mid, raw['id'], max(have, 0) + 5) == 409)
ING.on_event('rp', {'kind': 'heat', 'phase': 'end', 'heat': 'RP-H1', 'kg': (max(have, 0) + 5) * 100000, 'kwh': 1500, 'station': 'RP-1', 'ts': (t0 + timedelta(minutes=5)).isoformat()})
with db.engine.connect() as c:
    h = db.get(c, 'heat', code='RP-H1')
ok('采集到的炉次：炉料账面不够也记下来', h and h['status'] == 'done', h and h['status'])
ok('炉料照实倒冲，账面记成负数', on_hand(mid, raw['id']) < 0, on_hand(mid, raw['id']))
with db.engine.begin() as c:
    WH.on_part_move(c, {'product': pid, 'sn': 'RP-SN1', 'heat': None}, 'shipped', t0)
ok('采集到的发运：成品账面不够也记下来', on_hand(pid, fg['id']) == -1, on_hand(pid, fg['id']))
ok('人工发成品超过库存：照样拦下', manual(pid, fg['id'], 1) == 409)

ING._alarm(eid, 'E-LIVE2', t0 + timedelta(minutes=5))
ok('补传之后的实时报警照常触发', ('alarm', 'E-LIVE2') in CALLS, CALLS)

fail = [n for n, c_ in results if not c_]
print(f'{len(results) - len(fail)}/{len(results)} passed' + ('' if not fail else '; failed: ' + '; '.join(fail)))
db.engine.dispose()
sys.exit(1 if fail else 0)
