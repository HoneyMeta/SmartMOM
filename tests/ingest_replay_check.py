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

ING._alarm(eid, 'E-LIVE2', t0 + timedelta(minutes=5))
ok('补传之后的实时报警照常触发', ('alarm', 'E-LIVE2') in CALLS, CALLS)

fail = [n for n, c_ in results if not c_]
print(f'{len(results) - len(fail)}/{len(results)} passed' + ('' if not fail else '; failed: ' + '; '.join(fail)))
db.engine.dispose()
sys.exit(1 if fail else 0)
