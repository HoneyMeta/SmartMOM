"""Login brute-force protection (1.1.0): python tests/login_guard_check.py — offline, in-process, no network.

A account lock: 5 failures lock the user name for 15 minutes; while locked even the right password gets 429 with a generic message;
  unknown user names are counted and locked the same way (same messages); success resets the account counter; the lock expires.
B client IP lock: failures over many user names from one IP lock that IP (MOM_LOGIN_IP_MAX_FAILS); other IPs still sign in.
C forwarded headers: X-Real-IP / X-Forwarded-For are used only when the direct peer is 127.0.0.1 (or in MOM_TRUSTED_PROXIES);
  rotating X-Forwarded-For from an outside address does not get around the IP lock.
D configuration: 0 turns a limit off; the lock length follows MOM_LOGIN_LOCK_MINUTES.
"""
import asyncio
import json
import os
import sys
import tempfile

sys.stdout.reconfigure(encoding='utf-8')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix='mom_login_')
for k in ('MOM_DB', 'MES_DB', 'HM_DATA', 'MOM_LOGIN_MAX_FAILS', 'MOM_LOGIN_IP_MAX_FAILS', 'MOM_LOGIN_LOCK_MINUTES', 'MOM_TRUSTED_PROXIES'):
    os.environ.pop(k, None)
os.environ.update({'MOM_DATA': TMP, 'MOM_DEMO': '1', 'MOM_DEMO_LANG': 'zh', 'MOM_LANG': 'zh'})

from smartmom import context, db, login_guard, seed  # noqa: E402

db.init('sqlite:///' + os.path.join(TMP, 'mes.db').replace('\\', '/'))
seed.run()
from smartmom.app import build_app  # noqa: E402

APP = build_app()
results = []
CLOCK = {'t': 1_000_000.0}
login_guard._now = lambda: CLOCK['t']


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, (str(detail)[:300] if (not cond and detail not in (None, '')) else ''), flush=True)
    return bool(cond)


def section(t):
    print('=====', t, flush=True)


def login(user, pw, peer='10.0.0.1', headers=()):
    """POST /api/login through the whole middleware stack from client address `peer`: → (status, body)."""
    hdrs = [(b'content-type', b'application/json'), (b'host', b'test'), (b'x-lang', b'en')] + [(k.encode(), v.encode()) for k, v in headers]
    data = json.dumps({'username': user, 'password': pw}).encode()
    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': 'POST', 'scheme': 'http', 'path': '/api/login',
             'raw_path': b'/api/login', 'query_string': b'', 'root_path': '', 'headers': hdrs, 'client': (peer, 50000), 'server': ('test', 80)}
    out = {'status': None, 'body': b''}
    state = {'sent': False}

    async def receive():
        if not state['sent']:
            state['sent'] = True
            return {'type': 'http.request', 'body': data, 'more_body': False}
        await asyncio.sleep(3600)
        return {'type': 'http.disconnect'}

    async def send(msg):
        if msg['type'] == 'http.response.start':
            out['status'] = msg['status']
        elif msg['type'] == 'http.response.body':
            out['body'] += msg.get('body', b'')

    asyncio.run(APP(scope, receive, send))
    try:
        return out['status'], json.loads(out['body'])
    except ValueError:
        return out['status'], out['body']


def ip_of(peer, headers=()):
    return context.client_ip({'client': (peer, 1), 'headers': [(k.encode(), v.encode()) for k, v in headers]})


section('A account lock')
st, j = login('qc', 'honey123')
ok('right password signs in', st == 200 and j.get('token'), (st, j))
wrong = [login('qc', 'wrong') for _ in range(5)]
ok('5 wrong passwords: 401 each', [s for s, _ in wrong] == [401] * 5, wrong)
st, j = login('qc', 'honey123')
ok('6th attempt with the RIGHT password: 429 (locked)', st == 429, (st, j))
locked_msg = j.get('detail', '')
ok('lock message is generic (no user name, no hint about the password)', 'qc' not in locked_msg and 'password' not in locked_msg.lower() and 'minute' in locked_msg, locked_msg)
ok('the account lock holds from another IP too', login('qc', 'honey123', peer='10.0.0.2')[0] == 429)
ok('other accounts still sign in', login('maint', 'honey123')[0] == 200)
st, j1 = login('nobody-here', 'x')
ok('unknown user name: same 401 message as a wrong password', st == 401 and j1.get('detail') == wrong[0][1].get('detail'), (st, j1, wrong[0]))
for _ in range(4):
    login('nobody-here', 'x')
st, j = login('nobody-here', 'x')
ok('unknown user names are locked after 5 failures too, same message', st == 429 and j.get('detail', '').split()[0:3] == locked_msg.split()[0:3], (st, j))
CLOCK['t'] += 15 * 60 + 1
ok('after 15 minutes the lock expires', login('qc', 'honey123')[0] == 200)
for _ in range(4):
    login('leader', 'wrong')
ok('4 failures then success...', login('leader', 'honey123')[0] == 200)
for _ in range(4):
    login('leader', 'wrong')
ok('...resets the account counter (4 more failures: not locked)', login('leader', 'honey123')[0] == 200)

section('B client IP lock')
login_guard.reset()
os.environ['MOM_LOGIN_IP_MAX_FAILS'] = '8'
codes = [login(f'guess{i}', 'x', peer='10.9.9.9')[0] for i in range(8)]
ok('8 failures over 8 different user names from one IP: 401 each', codes == [401] * 8, codes)
ok('that IP is locked even for a valid account', login('wh', 'honey123', peer='10.9.9.9')[0] == 429)
ok('other IPs still sign in', login('wh', 'honey123', peer='10.9.9.10')[0] == 200)

section('C forwarded headers')
ok('outside peer: X-Forwarded-For ignored', ip_of('203.0.113.5', [('x-forwarded-for', '198.51.100.7')]) == '203.0.113.5')
ok('outside peer: X-Real-IP ignored', ip_of('203.0.113.5', [('x-real-ip', '198.51.100.7')]) == '203.0.113.5')
ok('local proxy: X-Real-IP used', ip_of('127.0.0.1', [('x-real-ip', '198.51.100.7'), ('x-forwarded-for', '1.2.3.4')]) == '198.51.100.7')
ok('local proxy: last X-Forwarded-For entry used (the one the proxy added)', ip_of('127.0.0.1', [('x-forwarded-for', '6.6.6.6, 198.51.100.8')]) == '198.51.100.8')
ok('local proxy without headers: 127.0.0.1', ip_of('127.0.0.1') == '127.0.0.1')
os.environ['MOM_TRUSTED_PROXIES'] = '172.18.0.1'
ok('MOM_TRUSTED_PROXIES adds a proxy address (e.g. a Docker gateway)', ip_of('172.18.0.1', [('x-forwarded-for', '198.51.100.9')]) == '198.51.100.9')
os.environ.pop('MOM_TRUSTED_PROXIES')
login_guard.reset()
codes = [login(f'spoof{i}', 'x', peer='203.0.113.5', headers=[('x-forwarded-for', f'192.0.2.{i}')])[0] for i in range(8)]
ok('rotating X-Forwarded-For from an outside address: still locked by its real address', codes == [401] * 8 and
   login('wh', 'honey123', peer='203.0.113.5', headers=[('x-forwarded-for', '192.0.2.200')])[0] == 429, codes)
login_guard.reset()
codes = [login(f'viaproxy{i}', 'x', peer='127.0.0.1', headers=[('x-forwarded-for', '198.51.100.20')])[0] for i in range(8)]
ok('behind the local proxy the forwarded client address is locked, not the proxy', login('wh', 'honey123', peer='127.0.0.1',
   headers=[('x-forwarded-for', '198.51.100.20')])[0] == 429 and login('wh', 'honey123', peer='127.0.0.1', headers=[('x-forwarded-for', '198.51.100.21')])[0] == 200, codes)
import sqlalchemy as sa  # noqa: E402
from smartmom.schema import audit_t  # noqa: E402
with db.engine.connect() as c:
    rows = c.execute(sa.select(audit_t).where(audit_t.c.action == 'login_fail')).mappings().all()
ok('failed sign-ins are audited with the client address; locks are marked', rows and any((r['detail'] or {}).get('locked') for r in rows)
   and any(r['ip'] == '198.51.100.20' for r in rows), [(r['target'], r['ip'], r['detail']) for r in rows][-3:])

section('D configuration')
login_guard.reset()
os.environ['MOM_LOGIN_MAX_FAILS'] = '0'
os.environ['MOM_LOGIN_IP_MAX_FAILS'] = '0'
codes = [login('qc', 'wrong')[0] for _ in range(20)]
ok('MOM_LOGIN_MAX_FAILS=0 and MOM_LOGIN_IP_MAX_FAILS=0: never locked', codes == [401] * 20 and login('qc', 'honey123')[0] == 200, codes[-3:])
os.environ['MOM_LOGIN_MAX_FAILS'] = '3'
os.environ['MOM_LOGIN_LOCK_MINUTES'] = '2'
for _ in range(3):
    login('operator', 'wrong')
st, j = login('operator', 'honey123')
ok('MOM_LOGIN_MAX_FAILS=3: locked after 3; message says 2 minutes', st == 429 and '2' in j.get('detail', ''), (st, j))
CLOCK['t'] += 2 * 60 + 1
ok('MOM_LOGIN_LOCK_MINUTES=2: unlocked after 2 minutes', login('operator', 'honey123')[0] == 200)
os.environ['MOM_LOGIN_LOCK_MINUTES'] = '0'
os.environ['MOM_LOGIN_MAX_FAILS'] = '5'
login_guard.reset()
codes = [login('operator', 'wrong')[0] for _ in range(10)]
ok('MOM_LOGIN_LOCK_MINUTES=0 turns both limits off', codes == [401] * 10 and login('operator', 'honey123')[0] == 200, codes[-3:])

bad = [n for n, c in results if not c]
print(('FAILED ' + str(len(bad)) + ': ' + '; '.join(bad[:10])) if bad else f'ALL PASS {len(results)}')
sys.exit(1 if bad else 0)
