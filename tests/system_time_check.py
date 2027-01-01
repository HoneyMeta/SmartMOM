"""System time: the time of the server with real equipment, the time of the simulation with a simulator (SimFactory, replayer).
Equipment that stops sending, a PLC clock that is hours off or a network that delivers in bursts must not stop or move it.
Run directly with python tests/system_time_check.py. Its own SQLite database (or MOM_DB_URL), no service needed.
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
tmp = tempfile.mkdtemp(prefix='hm_system_time_')
os.environ.update(MOM_DATA=tmp, HM_DATA=tmp, MOM_LANG='zh')
os.environ.pop('MOM_DATA_CLOCK', None)

from smartmom import db  # noqa: E402

db.init(os.environ.get('MOM_DB_URL') or 'sqlite:///' + os.path.join(tmp, 'mes.db').replace(os.sep, '/'))      # MOM_DB_URL: an empty PostgreSQL database
from smartmom.app import build_app  # noqa: E402

build_app()
bad, n = [], 0


def ok(name, cond, info=''):
    global n
    n += 1
    print(('PASS ' if cond else 'FAIL ') + name + ('' if cond else '  ' + str(info)[:400]))
    if not cond:
        bad.append(name)


# ───────── the clock by itself ─────────
real_mono, real_dt = db.time.monotonic, db.datetime
CUR = {'m': 1000.0, 'now': datetime(2026, 12, 1, 9, 0, 0)}


class FakeDT(datetime):
    @classmethod
    def now(cls, tz=None):
        return CUR['now']


class FakeTime:
    monotonic = staticmethod(lambda: CUR['m'])


def go(sec):
    CUR['m'] += sec
    CUR['now'] += timedelta(seconds=sec)


db.time, db.datetime = FakeTime, FakeDT
off = lambda k: abs((k.now() - CUR['now']).total_seconds())    # noqa: E731
try:
    k = db.Clock()
    ok('1.1 no data yet: server time', off(k) == 0)
    for _ in range(120):
        k.observe(CUR['now'])
        go(1)
    go(4 * 3600)
    ok('1.2 equipment stopped four hours ago: the clock goes on', off(k) == 0 and not k.sim and k.seen, k.now())
    k.observe(CUR['now'] - timedelta(hours=4))
    ok('1.3 an old timestamp after a reconnect does not turn it back', off(k) == 0)
    k = db.Clock()
    for i in range(600):
        k.observe(CUR['now'] + timedelta(hours=8))
        k.observe(CUR['now'] - timedelta(days=3))
        go(1)
    ok('1.4 PLC clocks that are wrong by hours or days do not move it', off(k) == 0 and not k.sim, (k.now(), k.sim))
    k = db.Clock()
    for i in range(400):                 # clock of a PLC that drifts, network that delivers in bursts
        k.observe(CUR['now'] + timedelta(seconds=30 + i * 0.05))
        go(9 if i % 10 == 0 else 0.2)
    ok('1.5 a drifting PLC clock and bursts are not taken for a simulator', not k.sim, k._lead)
    k = db.Clock()
    s = CUR['now']
    for i in range(60):
        s += timedelta(seconds=60)
        k.observe(s)
        go(1)
    ok('1.6 a source at 60 times the speed is recognised, the clock follows it', k.sim and k.now() == s, (k.sim, k.now(), s))
    go(3600)
    ok('1.7 simulator stopped far ahead of real time: the clock waits there', k.now() == s)
    k = db.Clock()
    s = CUR['now'] - timedelta(days=30)
    k.observe(s, 7)
    ok('1.8 a message with a run number comes from a simulator', k.sim and k.now() == s)
    for i in range(35):
        k.observe(s - timedelta(hours=5) + timedelta(seconds=i), 8)
    ok('1.9 simulator reset: the clock follows it back', k.now() < s - timedelta(hours=4), k.now())
    k = db.Clock()
    k.observe(CUR['now'], 3)
    go(300)
    ok('1.10 a simulator in real time, five minutes silent: still its time', off(k) == 300)
    go(400)
    ok('1.11 ... after ten minutes server time', off(k) == 0)
    k.observe(CUR['now'], True)
    k2 = db.Clock()
    k2.observe(CUR['now'] - timedelta(days=1), True)
    ok('1.12 run must be a number', not k2.sim)
    os.environ['MOM_DATA_CLOCK'] = 'data'
    k = db.Clock()
    s = CUR['now'] - timedelta(days=2)
    k.observe(s)
    ok('1.13 MOM_DATA_CLOCK=data: always the data', k.now() == s)
    os.environ['MOM_DATA_CLOCK'] = 'wall'
    k = db.Clock()
    k.observe(CUR['now'] + timedelta(days=2), 5)
    ok('1.14 MOM_DATA_CLOCK=wall: always the server', off(k) == 0)
    k.reset(CUR['now'] + timedelta(days=2))
    ok('1.14b ... also when a simulator starts a new run', off(k) == 0)
    os.environ.pop('MOM_DATA_CLOCK')
    k = db.Clock()
    k.reset(CUR['now'] - timedelta(days=9))
    ok('1.14c a new run of a simulator: followed at once, also backwards', k.sim and k.now() == CUR['now'] - timedelta(days=9))
    k = db.Clock()
    k.observe(None)
    ok('1.15 data without a time', off(k) == 0 and not k.seen)
finally:
    db.time, db.datetime = real_mono.__self__ if hasattr(real_mono, '__self__') else __import__('time'), real_dt

# through the collector: tag, part and event
from smartmom.ingest import Ingest  # noqa: E402
db.clock.__dict__.clear()
db.clock.__init__()
ing = Ingest()
with db.engine.begin() as c:
    eq = db.insert(c, 'equipment', {'code': 'CNC1', 'name': 'CNC1'}, raw=True)
old = datetime.now() - timedelta(hours=30)
ing.on_tag(eq, 'Common/PartCount', 5, old, 'T:CNC1/Common/PartCount')
ok('1.16 a tag with an old time from a machine leaves the clock alone', abs((db.clock.now() - datetime.now()).total_seconds()) < 5, db.clock.now())
ing.on_part('T', {'sn': 'S1', 'event': 'enter', 'station': 'ST1', 't': old.isoformat(sep=' ', timespec='seconds'), 'run': 4, 'seq': 1})
ok('1.17 a part event of a simulator moves it', abs((db.clock.now() - old).total_seconds()) < 5, db.clock.now())

print(f'{n - len(bad)}/{n} passed')
sys.exit(1 if bad else 0)
