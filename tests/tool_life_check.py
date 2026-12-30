"""Tool life: the piece count warns at 90 % and asks for a change at the limit, with or without the wear estimate.
Run directly with python tests/tool_life_check.py. Its own SQLite database (or MOM_DB_URL), no service needed.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
tmp = tempfile.mkdtemp(prefix='hm_tool_life_')
os.environ.update(MOM_DATA=tmp, HM_DATA=tmp, MOM_LANG='zh', MOM_DATA_CLOCK='wall')

from smartmom import auth, db, seed  # noqa: E402

db.init(os.environ.get('MOM_DB_URL') or 'sqlite:///' + os.path.join(tmp, 'mes.db').replace(os.sep, '/'))      # MOM_DB_URL: an empty PostgreSQL database
from smartmom.app import build_app  # noqa: E402

APP = build_app()

with db.engine.begin() as c0:
    seed.ensure_users(c0, only_admin=True)
ADMIN = auth.user_by_name('admin')
bad, n = [], 0


def ok(name, cond, info=''):
    global n
    n += 1
    print(('PASS ' if cond else 'FAIL ') + name + ('' if cond else '  ' + str(info)[:600]))
    if not cond:
        bad.append(name)


from smartmom.services import ai_switch, machining  # noqa: E402

ai_switch.save({'global': True, 'features': {'tool_wear': True}})
with db.engine.begin() as c0:
    E1 = db.insert(c0, 'equipment', {'code': 'M1', 'name': '加工中心', 'etype': 'cnc'}, raw=True)
    for code, used, life in (('T01', 10, 60), ('T02', 54, 60), ('T03', 60, 60), ('T04', 75, 60), ('T05', 5, None)):
        db.insert(c0, 'tool', {'code': code, 'name': code, 'equipment': E1, 'life_limit': life, 'used': used, 'status': 'ok'}, raw=True)


def state():
    machining.refresh_tools()
    with db.engine.connect() as c:
        return {t['code']: t['status'] for t in db.rows(c, 'tool')}


WANT = {'T01': 'ok', 'T02': 'warn', 'T03': 'change', 'T04': 'change', 'T05': 'ok'}
ok('1 wear estimate on, too few samples: the piece count still decides', ai_switch.enabled('tool_wear') and state() == WANT, state())
real, ai_switch.enabled = ai_switch.enabled, lambda f=None: False
ok('2 wear estimate off: the same', state() == WANT, state())
ai_switch.enabled = real
est, machining.estimate_wear = machining.estimate_wear, lambda c, t: {'wear_pct': {'T01': 85.0, 'T02': 100.0}.get(t['code'], 10.0)}
ok('3 the estimate can only bring the reminder forward', state() == {**WANT, 'T01': 'warn', 'T02': 'change'}, state())
machining.estimate_wear = est
with db.engine.begin() as c0:
    c0.execute(db.metadata.tables['tool'].update().values(used=0))
ok('4 a changed tool is fine again', set(state().values()) == {'ok'}, state())

print(f'{n - len(bad)} / {n} passed')
sys.exit(1 if bad else 0)
