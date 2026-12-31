"""Reporting rules: assigned tasks belong to the assignee, start first, clock in first, over-production, who may act for whom, corrections, recalled and
reassigned tasks, the shared terminal, the closing list, and the migration of a database in use. Run directly with python tests/report_rules_check.py.
Its own SQLite database (or MOM_DB_URL), the real ASGI app.
"""
import asyncio
import json
import os
import sys
import tempfile
import uuid
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
tmp = tempfile.mkdtemp(prefix='hm_report_rules_')
os.environ.update(MOM_DATA=tmp, HM_DATA=tmp, MOM_DEMO='1', MOM_DEMO_LANG='zh', MOM_LANG='zh')

from smartmom import auth, db, seed  # noqa: E402

db.init(os.environ.get('MOM_DB_URL') or 'sqlite:///' + os.path.join(tmp, 'mes.db').replace(os.sep, '/'))      # MOM_DB_URL: an empty PostgreSQL database
from smartmom.app import build_app  # noqa: E402

APP = build_app()
seed.run()
ADMIN, W, L, PL = (auth.user_by_name(x) for x in ('admin', 'operator', 'leader', 'planner'))
assert W['employee'] and L['employee'] and W['employee'] != L['employee']
bad, n = [], 0


def asgi(method, path, body=None, user=None):
    tok = auth.make_token(user or ADMIN)
    raw = json.dumps(body).encode() if body is not None else b''
    hdrs = [(b'content-type', b'application/json'), (b'content-length', str(len(raw)).encode()), (b'host', b'mom.local'), (b'authorization', ('Bearer ' + tok).encode())]
    path, _, qs = path.partition('?')
    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': method, 'scheme': 'http', 'path': path, 'raw_path': path.encode(),
             'query_string': qs.encode(), 'headers': hdrs, 'client': ('127.0.0.1', 50000), 'server': ('mom.local', 80), 'root_path': ''}
    msgs = [{'type': 'http.request', 'body': raw, 'more_body': False}]
    out = {'status': 500, 'body': b''}

    async def receive():
        return msgs.pop(0) if msgs else {'type': 'http.disconnect'}

    async def send(m):
        if m['type'] == 'http.response.start':
            out['status'] = m['status']
        elif m['type'] == 'http.response.body':
            out['body'] += m.get('body', b'')
    asyncio.run(APP(scope, receive, send))
    try:
        js = json.loads(out['body'] or b'null')
    except ValueError:
        js = None
    return out['status'], js


def ok(name, cond, info=''):
    global n
    n += 1
    if not cond:
        bad.append(name)
        print('FAIL', name, str(info)[:400])


def call(name, method, path, body=None, user=None, expect=200):
    st, js = asgi(method, path, body, user)
    ok(name, st == expect, (st, (js or {}).get('detail') if isinstance(js, dict) else js))
    return js if isinstance(js, (dict, list)) else {}


def msg(js):
    return str((js or {}).get('detail') or '')


def new(entity, **data):
    st, js = asgi('POST', '/api/e/' + entity, data)
    assert st == 200, (entity, st, js)
    return js['id']


def item(entity, rid):
    return asgi('GET', f'/api/e/{entity}/{rid}')[1]['item']


def do(name, oid, act, user=ADMIN, expect=200, **body):
    return call(name, 'POST', f'/api/e/wo_op/{oid}/do/{act}', body, user, expect)


def rep(name, oid, good, user=W, expect=200, **body):
    return call(name, 'POST', '/api/production/report', {'wo_op': oid, 'qty_good': good, 'idem_key': uuid.uuid4().hex, 'source': 'manual', **body}, user, expect)


def rules(**kw):
    return call('save rules', 'PUT', '/api/production/report_rules', {'require_owner': True, 'require_start': True, 'require_clock': False, 'over_pct': 0, **kw})


prod = new('material', code='RR-FG', name='Rule fixture', unit='pc', mtype='fg')
eq = [new('equipment', code=f'RR-M{i}', name=f'Machine {i}', etype='cnc', status='running') for i in (1, 2, 3)]
p1, p2, p3 = (new('process', code=f'RR-P{i}', name=f'Rule step {i}', ptype='other', std_cycle_s=60) for i in (1, 2, 3))
ws1 = new('workstation', code='RR-W1', name='Station 1', process=p1, group='RRG1', equipment=eq[0])
new('workstation', code='RR-W1B', name='Station 1B', process=p1, group='RRG1', equipment=eq[1])
new('workstation', code='RR-W2', name='Station 2', process=p2, equipment=eq[2])
rt = new('route', code='RR-RT', name='Rule route', product=prod, version='V1', status='active')
new('route_step', route=rt, seq=10, process=p1, station_group='RRG1', std_cycle_s=60, report_mode='manual')
new('route_step', route=rt, seq=20, process=p2, std_cycle_s=60, report_mode='manual')          # no station group: found by the operation of the workstation


def order(qty, route=rt):
    wid = new('work_order', product=prod, route=route, qty=qty, priority=8)
    st, js = asgi('POST', f'/api/e/work_order/{wid}/do/release', {})
    assert st == 200, js
    ops = asgi('GET', f'/api/e/work_order/{wid}')[1]['children']['wo_op']
    return (wid, *[o['id'] for o in ops])


# ── settings ──
r = call('rules readable', 'GET', '/api/production/report_rules', user=W)
ok('defaults', r.get('rules') == {'require_owner': True, 'require_start': True, 'require_clock': False, 'over_pct': 0.0} and r.get('can_edit') is False, r)
call('operator cannot change rules', 'PUT', '/api/production/report_rules', {'over_pct': 5}, W, 403)
call('percentage range', 'PUT', '/api/production/report_rules', {'over_pct': 101}, ADMIN, 400)
call('percentage is a number', 'PUT', '/api/production/report_rules', {'over_pct': 'x'}, ADMIN, 400)

# ── not dispatched: start first (switchable) ──
w, a, b = order(10)
js = rep('not started', a, 1, expect=409)
ok('says start first', '开工' in msg(js), js)
do('accept without dispatch', a, 'accept', W, 409)
do('reject without dispatch', a, 'reject', W, 409, reason='plan')
do('operator starts it', a, 'start', W)
o = item('wo_op', a)
ok('started by himself', o['assignee'] == W['employee'] and o['act_start'] and o['status'] == 'running', o)
x = rep('reports after start', a, 2)
row = item('report', x['id'])
ok('reporter and who entered it', row['employee'] == W['employee'] and row.get('created_by') == 'operator', row)
rules(require_start=False)
w, a, b = order(10)
rep('rule off: direct report', a, 1)
rules()

# ── dispatched: the person himself, or somebody with the permission to act for him ──
w, a, b = order(10)
do('dispatch', a, 'dispatch', PL, assignee=W['employee'])
for act, extra in (('accept', {}), ('reject', {'reason': 'plan'}), ('start', {})):
    js = do('leader cannot ' + act, a, act, L, 409, **extra)
    ok('says whose it is', '派给' in msg(js), js)
do('he accepts', a, 'accept', W)
rep('accepted but not started', a, 1, expect=409)
do('he starts', a, 'start', W)
rep('he reports', a, 1)
x = rep('leader may enter it for him', a, 1, L, employee=W['employee'])['id']
ok('reporter and who entered it', item('report', x)['employee'] == W['employee'] and item('report', x)['created_by'] == 'leader', item('report', x))
do('leader pauses', a, 'pause', L, category='wait_mat')
rep('paused', a, 1, expect=409)
do('leader resumes', a, 'resume', L)
w2, a2, b2 = order(10)
do('dispatch 2', a2, 'dispatch', PL, assignee=W['employee'])
do('admin accepts for him', a2, 'accept', ADMIN)
ok('says for whom', '代' in (item('wo_op', a2)['accepted_by'] or ''), item('wo_op', a2)['accepted_by'])
wx, ax, bx = order(10)
do('dispatch to the leader', ax, 'dispatch', PL, assignee=L['employee'])
do('operator cannot start it', ax, 'start', W, 409)
rep('nor report on it', ax, 1, W, 409)
rules(require_owner=False)
do('rule off: anybody may start it', ax, 'start', W)
rep('and report', ax, 1, W)
rep('for somebody else too', ax, 1, W, employee=L['employee'])
rules()
js = rep('rule on again', ax, 1, W, 409)
ok('names the assignee', '派给' in msg(js), js)

# ── recall clears the name; reassign ──
do('recall', a2, 'recall', PL)
o = item('wo_op', a2)
ok('recall clears the assignee', o['assignee'] is None and o['dispatch'] == 'pending' and not o['accepted_by'], o)
do('recall a started one', a, 'recall', PL, 409)
do('reassign a started one', a, 'reassign', L, assignee=L['employee'])
o = item('wo_op', a)
ok('goes on with the new person', o['assignee'] == L['employee'] and o['status'] == 'running' and o['qty_good'] == 2, o)
rep('old person cannot report', a, 1, expect=409)
rep('new person reports', a, 1, L)
ok('three so far', item('wo_op', a)['qty_good'] == 3, item('wo_op', a)['qty_good'])
do('operator may not reassign', a, 'reassign', auth.user_by_name('qc'), 403, assignee=W['employee'])
do('dispatch again', a2, 'dispatch', PL, assignee=W['employee'])
do('reassign before start', a2, 'reassign', PL, assignee=L['employee'])
o = item('wo_op', a2)
ok('sent to the new person', o['assignee'] == L['employee'] and o['dispatch'] == 'sent', o)
do('same person', a2, 'reassign', PL, 409, assignee=L['employee'])

# ── several at once: as recommended, or all to one person; a refused task does not go back to the same person ──
def batch(name, ids, **body):
    return call(name, 'POST', '/api/mes/dispatch/send', {'ids': ids, **body}, PL)


q1, q2 = (new('process', code=f'RR-Q{i}', name=f'Batch step {i}', ptype='other', std_cycle_s=60) for i in (1, 2))          # of their own: skills would change the start-up checks below
rq = new('route', code='RR-RQ', name='Batch route', product=prod, version='V2', status='draft')
for sq, pr in ((10, q1), (20, q2)):
    new('route_step', route=rq, seq=sq, process=pr, station_group='RRG1', std_cycle_s=60, report_mode='manual')
w3, a3, b3 = order(10, rq)
r = batch('nobody has the skill', [a3, b3])
ok('nothing assigned, says why', r['sent'] == 0 and r['skipped'] == [a3, b3] and '推荐' in r['msg'], r)
for who_, lvl in ((W, '4'), (L, '2')):
    new('skill', process=q1, employee=who_['employee'], level=lvl)
new('skill', process=q2, employee=L['employee'], level='3')
r = batch('as recommended', [a3, b3])
ok('each operation has its person', r['sent'] == 2 and item('wo_op', a3)['assignee'] == W['employee'] and item('wo_op', b3)['assignee'] == L['employee'] and item('wo_op', a3)['dispatch'] == 'sent', r)
ok('not twice', batch('again', [a3, b3])['sent'] == 0)
do('he refuses', a3, 'reject', W, reason='plan')
r = batch('refused task', [a3])
ok('goes to somebody else', r['sent'] == 1 and item('wo_op', a3)['assignee'] == L['employee'], r)
w4, a4, b4 = order(10, rq)
r = batch('all to one person', [a4, b4], assignee=W['employee'])
ls = [call('list ' + (d or 'all'), 'GET', '/api/mes/dispatch/list?dispatch=' + d) for d in ('', 'pending')]
ok('counts of all states whatever is picked', ls[0]['counts'] == {**ls[1]['counts'], 'conflict': ls[0]['counts']['conflict']} and ls[0]['counts']['sent'] >= 3 and all(x['dispatch'] == 'pending' for x in ls[1]['items']), [x['counts'] for x in ls])
ok('both are his', r['sent'] == 2 and all(item('wo_op', x)['assignee'] == W['employee'] for x in (a4, b4)), r)

# ── clock in first ──
rules(require_clock=True)
w, a, b = order(10)
js = do('start without clock-in', a, 'start', W, 409)
ok('says clock in', '上工' in msg(js), js)
call('clock in', 'POST', '/api/station/clock', {'action': 'on', 'workstations': 'RR-W1', 'employee': W['employee']}, W)
do('start after clock-in', a, 'start', W)
rep('report after clock-in', a, 1)
call('clock out', 'POST', '/api/station/clock', {'action': 'off', 'employee': W['employee']}, W)
rep('report after clock-out', a, 1, expect=409)
rules()

# ── over-production ──
w, a, b = order(100)
do('s', a, 'start', W)
rep('over plan refused by default', a, 101, expect=409)
rules(over_pct=10)
chk = call('check says how many', 'POST', '/api/production/report/check', {'wo_op': a, 'source': 'manual'}, W)
ok('limit 110', chk.get('max') == 110 and chk.get('limit') == 110 and chk.get('plan_left') == 100, chk)
rep('plan reached', a, 100)
ok('operation finished', item('wo_op', a)['status'] == 'done')
rep('five more', a, 5)
rep('six more is too many', a, 6, expect=409)
do('dispatch next', b, 'dispatch', PL, assignee=W['employee'])
do('accept next', b, 'accept', W)
do('start next', b, 'start', W)
rep('next not above what came in', b, 106, expect=409)
rep('next plan', b, 100)
ok('not in the task list of the phone', b not in {t['id'] for t in call('phone tasks', 'GET', '/api/production/my_tasks', user=W)})
chk = call('phone scans the order', 'POST', '/api/production/report/check', {'wo_op': b, 'source': 'mobile'}, W)
ok('phone can still report the rest', chk['max'] == 5 and not chk['blockers'] and not chk['need_start'], chk)
v = call('terminal', 'GET', f'/api/station/view?ws=RR-W2&employee={W["employee"]}', user=W)
ok('terminal offers it too', any(x['id'] == b and x['left'] == 5 for x in v.get('extra') or []), v.get('extra'))
rep('phone reports the rest', b, 5, source='mobile')
wo = item('work_order', w)
ok('order shows 105', wo['qty_done'] == 105, wo['qty_done'])
rc = call('finished goods receipt', 'POST', f'/api/e/work_order/{w}/do/to_prod_in', {})
with db.engine.connect() as c:
    ok('receipt takes 105', db.get(c, 'wm_prod_in_line', doc=rc.get('id'))['qty'] == 105)
call('material: none allowed', 'PUT', f'/api/e/material/{prod}', {'over_report_pct': 0})
w, a, b = order(100)
do('s', a, 'start', W)
rep('material 0 beats factory 10', a, 101, expect=409)
call('material 20', 'PUT', f'/api/e/material/{prod}', {'over_report_pct': 20})
rep('material 20', a, 120)
r = call('rules list materials', 'GET', '/api/production/report_rules')
ok('material exception listed', any(m['id'] == prod and m['pct'] == 20 for m in r['materials']), r['materials'])
call('material back', 'PUT', f'/api/e/material/{prod}', {'over_report_pct': None})
rules()
from smartmom.services.report_rules import limit_of  # noqa: E402
ok('rounding', [limit_of(100, 15), limit_of(1000, 10), limit_of(5, 10), limit_of(30, 10), limit_of(None, 5)] == [115, 1100, 5, 33, 0])

# ── corrections ──
w, a, b = order(10)
do('s', a, 'start', W)
x = rep('eight', a, 8)['id']
call('operator cannot correct', 'PUT', f'/api/e/report/{x}', {'qty_good': 7, 'reason': 'typo'}, W, 403)
call('operator cannot delete', 'DELETE', f'/api/e/report/{x}', user=W, expect=403)
js = call('reason needed', 'PUT', f'/api/e/report/{x}', {'qty_good': 7}, L, 400)
call('leader corrects', 'PUT', f'/api/e/report/{x}', {'qty_good': 7, 'reason': 'typo'}, L)
ok('operation follows', item('wo_op', a)['qty_good'] == 7)
call('a counted report cannot be deleted', 'DELETE', f'/api/e/report/{x}', user=ADMIN, expect=409)
call('set to zero', 'PUT', f'/api/e/report/{x}', {'qty_good': 0, 'reason': 'wrong order'}, L)
ok('operation back to 0', item('wo_op', a)['qty_good'] == 0)
js = rep('operator cannot report for others', b, 1, W, 409, employee=L['employee'])
ok('says which permission', '权限' in msg(js), js)

# ── entering it afterwards with the real times ──
w, a, b = order(10)
now = db.clock.now().replace(second=0, microsecond=0)
t0, t1 = now - timedelta(hours=5), now - timedelta(hours=3)
fmt = '%Y-%m-%d %H:%M:%S'
rep('operator cannot back-fill', a, 4, W, 409, start=t0.strftime(fmt))
rep('end before start', a, 4, L, 400, start=t1.strftime(fmt), end=t0.strftime(fmt), employee=W['employee'])
rep('end in the future', a, 4, L, 400, start=t0.strftime(fmt), end=(now + timedelta(hours=2)).strftime(fmt), employee=W['employee'])
x = rep('leader back-fills', a, 4, L, start=t0.strftime(fmt), end=t1.strftime(fmt), employee=W['employee'])['id']
row, o = item('report', x), item('wo_op', a)
ok('times and names', row['start'] == t0.strftime(fmt) and row['end'] == t1.strftime(fmt) and row['employee'] == W['employee'] and row['created_by'] == 'leader', row)
ok('operation start', o['act_start'] == t0.strftime(fmt), o['act_start'])

# ── phone: says that the operation has to be started ──
w, a, b = order(10)
chk = call('check before the start', 'POST', '/api/production/report/check', {'wo_op': a, 'source': 'mobile'}, W)
ok('start needed', chk['need_start'] and chk['blockers'], chk)
do('phone starts', a, 'start', W, source='mobile')
chk = call('check after the start', 'POST', '/api/production/report/check', {'wo_op': a, 'source': 'mobile'}, W)
ok('can be reported now', not chk['need_start'] and not chk['blockers'], chk)
ok('listed on the phone without a start button', any(t['id'] == a and t['need_start'] is False for t in call('phone tasks', 'GET', '/api/production/my_tasks', user=W)))

# ── the terminal shows the person's own task first ──
new('equipment', code='RR-M9', name='Machine 9', etype='cnc', status='running')
p9 = new('process', code='RR-P9', name='Rule step 9', ptype='other', std_cycle_s=60)
rt9 = new('route', code='RR-RT9', name='Rule route 9', product=prod, version='V9', status='active')
new('workstation', code='RR-W9', name='Station 9', process=p9, group='RRG9')
new('route_step', route=rt9, seq=10, process=p9, station_group='RRG9', std_cycle_s=60, report_mode='manual')
_, x1 = order(5, rt9)
_, x2 = order(5, rt9)
do('d1', x1, 'dispatch', PL, assignee=L['employee'])
do('d2', x2, 'dispatch', PL, assignee=W['employee'])
for who, exp in ((L, x1), (W, x2)):
    v = call('view', 'GET', f'/api/station/view?ws=RR-W9&employee={who["employee"]}', user=who)
    ok('own task first', (v['machines'][0]['current'] or {}).get('id') == exp and v['owner_only'], v['machines'][0]['current'])

# ── a terminal several people share: the account is one person's, the task belongs to the one who clocked in there ──
at = {'source': 'terminal', 'employee': L['employee'], 'workstation': 'RR-W9'}
js = do('not clocked in', x1, 'accept', W, 409, **at)
ok('says clock in', '上工' in msg(js), js)
call('clock in elsewhere', 'POST', '/api/station/clock', {'action': 'on', 'workstations': 'RR-W2', 'employee': L['employee']}, W)
do('clocked in at another station', x1, 'accept', W, 409, **at)
do('not a task of that station', x1, 'accept', W, 409, **{**at, 'workstation': 'RR-W2'})
call('clock out', 'POST', '/api/station/clock', {'action': 'off', 'employee': L['employee']}, W)
call('clock in', 'POST', '/api/station/clock', {'action': 'on', 'workstations': 'RR-W9', 'employee': L['employee']}, W)
do('accept at the terminal', x1, 'accept', W, **at)
do('start at the terminal', x1, 'start', W, **at)
x = rep('report at the terminal', x1, 2, W, **at)['id']
ok('goes to the person at the terminal', item('report', x)['employee'] == L['employee'], item('report', x))
rep('without the terminal: refused', x1, 1, W, 409, employee=L['employee'])
call('clock out', 'POST', '/api/station/clock', {'action': 'off', 'employee': L['employee']}, W)

# ── closing list: finished by manual reports, still "in progress" ──
rules(require_start=False)
w, a, b = order(3)
rep('first operation', a, 3)
fin = lambda: [x['id'] for x in call('closing list', 'GET', '/api/e/work_order?view=finished&size=200')['items']]          # noqa: E731
ok('not finished yet', w not in fin())
rep('last operation', b, 3)
ok('finished, waits to be closed', w in fin() and item('work_order', w)['status'] == 'in_progress')
call('close it', 'POST', f'/api/e/work_order/{w}/do/close', {})
ok('gone after closing', w not in fin())
w, a, b = order(10)
rep('five', a, 5)
rep('five more', a, 5)
r = call('all reports of a work order', 'GET', f'/api/reports/list?work_order={w}')
ok('two of them, with the name', len(r['items']) == 2 and all(x['by'] and x['employee'] for x in r['items']), r['items'][:1])
r = call('search', 'GET', '/api/reports/list?hours=1&q=' + r['items'][0]['code'])
ok('one found', len(r['items']) == 1, len(r['items']))
rules()
# started by the machine, nobody assigned: it can still be assigned, and that person goes on with it
w, a, b = order(10)
with db.engine.begin() as c:
    db.update(c, 'wo_op', a, {'status': 'running', 'act_start': db.clock.now(), 'qty_good': 2}, raw=True)
do('assign a running operation', a, 'dispatch', PL, assignee=W['employee'])
o = item('wo_op', a)
ok('his from now on', o['assignee'] == W['employee'] and o['dispatch'] == 'accepted' and o['status'] == 'running' and o['qty_good'] == 2, o)
rep('he reports the rest', a, 3)
do('somebody else only by reassigning', a, 'dispatch', PL, 409, assignee=L['employee'])
do('reassign', a, 'reassign', PL, assignee=L['employee'])
# a person from the shift plan, not dispatched yet, and the machine starts: reassign; started by an account without an employee: assign
for o_, act, who_, st in ((b, 'dispatch', None, 'accepted'), (a, 'reassign', W['employee'], 'pending')):
    with db.engine.begin() as c:
        db.update(c, 'wo_op', o_, {'status': 'running', 'act_start': db.clock.now(), 'assignee': who_, 'dispatch': st}, raw=True)
    do('the other way is closed', o_, 'reassign' if act == 'dispatch' else 'dispatch', PL, 409, assignee=L['employee'])
    do(act, o_, act, PL, assignee=L['employee'])
    ok('assigned and running', (item('wo_op', o_)['assignee'], item('wo_op', o_)['dispatch'], item('wo_op', o_)['status']) == (L['employee'], 'accepted', 'running'), item('wo_op', o_))
# the general interface is no way around the rules, and what it takes counts towards the operation
w, a, b = order(10)
js = call('general interface: not started', 'POST', '/api/e/report', {'wo_op': a, 'qty_good': 2}, W, 409)
do('start', a, 'start', W, force=True)
x = call('general interface', 'POST', '/api/e/report', {'wo_op': a, 'qty_good': 2}, W)['id']
ok('counted in the operation', item('wo_op', a)['qty_good'] == 2 and item('report', x)['employee'] == W['employee'] and item('report', x)['source'] == 'manual', item('report', x))
call('general interface: over the plan', 'POST', '/api/e/report', {'wo_op': a, 'qty_good': 9}, W, 409)
from smartmom import context  # noqa: E402
from smartmom.services import ai_generic  # noqa: E402
with context.acting(W), db.engine.begin() as c:
    r = ai_generic.x_create(c, {'entity': 'report', 'values': {'wo_op': a, 'qty_good': 3}}, 'assistant', 'chat')
ok('assistant: counted as well', r['id'] and item('wo_op', a)['qty_good'] == 5, (r, item('wo_op', a)['qty_good']))

# ── migration: a database in use reports as before; who may correct reports ──
import importlib  # noqa: E402
from smartmom.schema import TABLES, role_t  # noqa: E402
mg = importlib.import_module('smartmom.migrations.v5002_report_rules')
st_ = TABLES['setting']
own_role = {'production.report.update': 'rr_clerk', 'quality.*': 'rr_other', '*': 'rr_all'}
with db.engine.begin() as c:
    c.execute(st_.delete().where(st_.c.key.in_(['report_require_owner', 'report_require_start'])))
    for p_, code in own_role.items():
        c.execute(role_t.insert().values(code=code, name=code, perms=[p_], builtin=False))
    old = {r.code: list(r.perms or []) for r in c.execute(role_t.select())}
    c.execute(role_t.update().where(role_t.c.code == 'planner').values(perms=[p_ for p_ in old['planner'] if p_ != mg.PERM]))
    mg._keep(c)
    mg._grant(c)
    ok('reports as before', [db.setting(c, 'report_' + k) for k in ('require_owner', 'require_start')] == ['0', '0'])
    now_ = {r.code: list(r.perms or []) for r in c.execute(role_t.select())}
    ok('planner may correct', mg.PERM in now_['planner'])
    ok('operator may not', mg.PERM not in now_['operator'])
    ok('own role that could change reports', mg.PERM in now_['rr_clerk'] and mg.PERM not in now_['rr_other'] and now_['rr_all'] == ['*'], now_)
    db.set_setting(c, 'report_require_start', 1)
    mg._keep(c)
    mg._grant(c)
    ok('a second run changes nothing', db.setting(c, 'report_require_start') == '1' and {r.code: list(r.perms or []) for r in c.execute(role_t.select())} == now_)
print(f'{"FAIL " + str(len(bad)) if bad else "PASS"}: reporting rules ({n} checks)')
sys.exit(1 if bad else 0)
