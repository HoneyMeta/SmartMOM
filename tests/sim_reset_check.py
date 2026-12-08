"""SimFactory 5.3 runs and resets on the MOM side: python tests/sim_reset_check.py (no server, no model).

A  a sim_reset event moves the data clock at once, also backwards (before, it took 30 earlier timestamps)
B  the equipment state still open from the previous run is closed at the previous run's last time, never before its start
C  the alarm still open is closed the same way
D  the next state starts a new row at the new time
E  the same sim_reset again (MQTT redelivery) changes nothing
F  a message of a newer run whose sim_reset was missed (MOM was down) is handled as a reset
G  part events prefer ts over t; a serial seen again after a jump back archives the old part
H  a plain jump back without a reset still never closes a row before its start
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix='hm_simreset_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ.setdefault('MOM_LANG', 'zh')

from smartmom import db  # noqa: E402

db.init('sqlite:///' + os.path.join(TMP, 'mes.db').replace(chr(92), '/'))
from smartmom.app import build_app  # noqa: E402
build_app()
from smartmom import ingest  # noqa: E402
from smartmom.agent import runtime as RT  # noqa: E402

results = []


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, '' if cond else str(detail)[:300])


def fmt(t):
    return t.strftime('%Y-%m-%d %H:%M:%S')


def rows(table, eid):
    with db.engine.connect() as c:
        return db.rows(c, table, equipment=eid)


def never_back(eid):
    bad = [(r['id'], r['start'], r['end']) for tb in ('equip_state', 'alarm') for r in rows(tb, eid)
           if r['end'] is not None and db.parse_dt(r['end']) < db.parse_dt(r['start'])]
    return not bad, bad


RT.on_alarm = lambda *a, **k: None
RT.on_equipment_state = lambda *a, **k: None
ING, clock = ingest.ING, db.clock
with db.engine.begin() as c:
    eid = db.insert(c, 'equipment', {'code': 'SR-1', 'name': 'sim reset test', 'etype': 'cnc', 'source': 'VF:SRCNC'})
ING.reload()
ok('setup: the equipment is mapped to its data source', ING.equip_by_src.get('VF:SRCNC') == eid, ING.equip_by_src)

# run 1 runs three hours ahead of the real time (fast-forward)
now = datetime.now().replace(microsecond=0)
fut = now + timedelta(hours=3)
ING.on_event('VF', {'t': fmt(fut - timedelta(minutes=5)), 'station': 'SRCNC', 'kind': 'note', 'run': 1, 'msg': 'run 1'})
ING.state[eid] = ('Idle', fut - timedelta(hours=1), 0)
ING._state(eid, 'Executing', fut)
ING._alarm(eid, 'E-AHEAD', fut + timedelta(minutes=1))
clock.feed(fut + timedelta(minutes=2))
ok('setup: the data clock is ahead', clock.now() == fut + timedelta(minutes=2), clock.now())
open_state = ING.state.get(eid)
open_alarm = ING.alarm.get(eid)

# "Back to now": SimFactory sends sim_reset first
resets0 = ING.stats['sim_resets']
prev = fut + timedelta(minutes=2, seconds=30)
reset_ev = {'t': fmt(now), 'station': 'PLANT', 'kind': 'sim_reset', 'run': 2, 'reason': 'back_to_now', 'prev_time': fmt(prev)}
ING.on_event('VF', reset_ev)
ok('A the data clock is on the new run at once (also backwards)', clock.now() == now, (clock.now(), now))
st = next((r for r in rows('equip_state', eid) if r['id'] == open_state[2]), None)
ok('B the open state of the previous run is closed at its last time',
   st and st['end'] is not None and db.parse_dt(st['end']) == prev and (st['dur_s'] or 0) >= 0, st)
al = next((r for r in rows('alarm', eid) if r['id'] == open_alarm[1]), None)
ok('C the open alarm of the previous run is closed the same way', al and al['end'] is not None and db.parse_dt(al['end']) == prev, al)
ok('B/C nothing of the previous run is still open in memory', eid not in ING.state and not ING.alarm.get(eid), (ING.state.get(eid), ING.alarm.get(eid)))
ok('A the reset is counted', ING.stats['sim_resets'] == resets0 + 1, dict(ING.stats))

ING.state[eid] = ('Idle', now, 0)          # as the flush of the first observation would do
ING._state(eid, 'Executing', now + timedelta(minutes=1))
cur = ING.state.get(eid)
ok('D the next state starts a new row at the new time', cur and cur[1] == now + timedelta(minutes=1) and cur[2], cur)

ING.on_event('VF', dict(reset_ev))
ok('E the same sim_reset again changes nothing', ING.stats['sim_resets'] == resets0 + 1 and ING.state.get(eid) == cur, (dict(ING.stats), ING.state.get(eid)))

# run 3 started while MOM was down: its sim_reset was missed, the first message seen carries run 3
t3 = now - timedelta(days=1)
ING.on_event('VF', {'t': fmt(t3), 'station': 'SRCNC', 'kind': 'note', 'run': 3, 'msg': 'run 3'})
ok('F a newer run without its sim_reset is handled as a reset', ING.stats['sim_resets'] == resets0 + 2 and clock.now() == t3, (dict(ING.stats), clock.now()))
st = next((r for r in rows('equip_state', eid) if r['id'] == cur[2]), None)
ok('F the state of run 2 is closed, not before its start', st and st['end'] is not None and db.parse_dt(st['end']) >= db.parse_dt(st['start']), st)

# parts: ts (the time chosen in SimFactory's protocol settings) wins over t (the simulation time)
sim_t = t3 + timedelta(hours=5)
ING.on_part('VF', {'sn': 'SR-0001', 'event': 'poured', 'station': 'SRCNC', 't': fmt(sim_t), 'ts': t3.isoformat() + '+08:00', 'run': 3})
with db.engine.connect() as c:
    p1 = db.get(c, 'part', sn='SR-0001')
ok('G part events prefer ts over t', p1 and db.parse_dt(p1['born_at']) == t3, p1 and p1['born_at'])
ING.on_part('VF', {'sn': 'SR-0001', 'event': 'poured', 'station': 'SRCNC', 't': fmt(t3 - timedelta(hours=2)), 'run': 3})
with db.engine.connect() as c:
    p2 = db.get(c, 'part', sn='SR-0001')
    old = db.get(c, 'part', sn=f"SR-0001~{p1['id']}") if p1 else None
ok('G a serial seen again after a jump back archives the old part', old and p2 and p2['id'] != p1['id'], (old, p2))

# a plain jump back (an old SimFactory without run numbers): rows still never end before they start
ING.state[eid] = ('Idle', t3, 0)
ING._state(eid, 'Executing', t3 + timedelta(minutes=10))
ING._alarm(eid, 'E-OLD', t3 + timedelta(minutes=10))
ING._state(eid, 'Stopped', t3 - timedelta(minutes=30))
ING._alarm(eid, '', t3 - timedelta(minutes=30))
good, bad = never_back(eid)
ok('H no state or alarm row ends before it starts', good, bad)

fail = [n for n, c_ in results if not c_]
print(f'{len(results) - len(fail)}/{len(results)} passed' + ('' if not fail else '; failed: ' + '; '.join(fail)))
db.engine.dispose()
sys.exit(1 if fail else 0)
