"""Machines of a scheduled operation (real ones, or the ones the planner chose), validation rules as the page writes them, favourites: order, groups, own
names. Run directly with python tests/schedule_machines_check.py. Its own SQLite database (or MOM_DB_URL), the real ASGI app.
"""
import asyncio
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
tmp = tempfile.mkdtemp(prefix='hm_schedule_machines_')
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


prod = new('material', code='SM-FG', name='Rule fixture', unit='pc', mtype='fg')
eq = [new('equipment', code=f'SM-M{i}', name=f'Machine {i}', etype='cnc', status='running') for i in (1, 2, 3)]
p1, p2, p3 = (new('process', code=f'SM-P{i}', name=f'Rule step {i}', ptype='other', std_cycle_s=60) for i in (1, 2, 3))
ws1 = new('workstation', code='SM-W1', name='Station 1', process=p1, group='SMG1', equipment=eq[0])
new('workstation', code='SM-W1B', name='Station 1B', process=p1, group='SMG1', equipment=eq[1])
new('workstation', code='SM-W2', name='Station 2', process=p2, equipment=eq[2])
rt = new('route', code='SM-RT', name='Rule route', product=prod, version='V1', status='active')
new('route_step', route=rt, seq=10, process=p1, station_group='SMG1', std_cycle_s=60, report_mode='manual')
new('route_step', route=rt, seq=20, process=p2, std_cycle_s=60, report_mode='manual')          # no station group: found by the operation of the workstation


def order(qty, route=rt):
    wid = new('work_order', product=prod, route=route, qty=qty, priority=8)
    st, js = asgi('POST', f'/api/e/work_order/{wid}/do/release', {})
    assert st == 200, js
    ops = asgi('GET', f'/api/e/work_order/{wid}')[1]['children']['wo_op']
    return (wid, *[o['id'] for o in ops])


# ── machines ──
new('equipment', code='SM-M9', name='Machine 9', etype='cnc', status='running')
p9 = new('process', code='SM-P9', name='Rule step 9', ptype='other', std_cycle_s=60)
new('workstation', code='SM-W9', name='Station 9', process=p9, group='SMG9')
w, a, b = order(10)
call('reschedule', 'POST', '/api/production/schedule', {})
oa, ob = item('wo_op', a), item('wo_op', b)
ok('by station group', set(oa['machines'].split(',')) == {'SM-M1', 'SM-M2'}, oa['machines'])
ok('by the operation of the workstation', ob['machines'] == 'SM-M3', ob['machines'])
opts = call('machine list', 'GET', '/api/pick/machine')
ok('machines to choose from', {'SM-M1', 'SM-M3', 'SM-W9'} <= {x['value'] for x in opts}, opts[:3])
call('unknown machine', 'PUT', f'/api/e/wo_op/{a}', {'machines': 'P11'}, expect=400)
call('choose a machine', 'PUT', f'/api/e/wo_op/{a}', {'machines': 'SM-M2'})
call('reschedule', 'POST', '/api/production/schedule', {})
oa = item('wo_op', a)
ok('scheduling keeps it', oa['machines'] == 'SM-M2' and oa['machines_fixed'], oa['machines'])
call('leave it to scheduling', 'PUT', f'/api/e/wo_op/{a}', {'machines': ''})
call('reschedule', 'POST', '/api/production/schedule', {})
oa = item('wo_op', a)
ok('automatic again', set(oa['machines'].split(',')) == {'SM-M1', 'SM-M2'} and not oa['machines_fixed'], oa['machines'])
rt3 = new('route', code='SM-RT3', name='No station', product=prod, version='V3', status='active')
new('route_step', route=rt3, seq=10, process=p3, std_cycle_s=60, report_mode='manual')
new('route_step', route=rt3, seq=20, process=p3, station_group='NOBODY', std_cycle_s=60, report_mode='manual')
w, a, b = order(10, rt3)
for o_, word in ((a, 'Rule step 3'), (b, 'NOBODY')):
    o = item('wo_op', o_)
    cf = [x for x in o['conflicts'] or [] if x['type'] == 'no_station']
    ok('no made-up machine', not o['machines'] and cf and word in cf[0]['text'] and o['plan_start'], (o['machines'], o['conflicts']))
rt4 = new('route', code='SM-RT4', name='Group without stations', product=prod, version='V4', status='active')
new('route_step', route=rt4, seq=10, process=p2, station_group='NOBODY', std_cycle_s=60, report_mode='manual')
new('route_step', route=rt4, seq=20, process=p2, std_cycle_s=60, report_mode='manual')
w, a, b = order(10, rt4)
o = item('wo_op', a)
ok('group without stations: the stations of the operation', o['machines'] == 'SM-M3' and not [x for x in o['conflicts'] or [] if x['type'] == 'no_station'], (o['machines'], o['conflicts']))

# ── validation rules as the page writes them (web/src/components/ruleExpr.ts: build) ──
from smartmom.rules import formula  # noqa: E402
rec = {'qty_good': 8, 'qty_plan': 10, 'code': 'A "1" 件', 'remark': '', 'status': 'draft', 'fai': True, 'locked': False, 'due': '2020-01-01', 'at': '2020-01-01 16:30:00', 'gone': None}
for expr, want in (('qty_good <= qty_plan * 0.8', True), ('qty_good > qty_plan * 0.8', False), ('qty_good >= 8 and qty_good <> 9', True), ('qty_good < 8 or qty_plan = 10', True),
                   ('ISBLANK(remark)', True), ('NOT(ISBLANK(remark))', False), ('fai = TRUE', True), ('NOT(locked)', True), ('locked = TRUE', False), ('due <= TODAY()', True), ('due > "2020-01-02"', False),
                   ('DATEVALUE(at) <= TODAY()', True), ('DATEVALUE(at) > "2020-01-01"', False), ('DATEVALUE(at) = due', True), ('DATEVALUE(gone) <= TODAY()', False),
                   ('CONTAINS(code, "\\"1\\"")', True), ('NOT(CONTAINS(code, "件"))', False), ('IN(status, "draft", "open")', True), ('NOT(IN(status, "draft"))', False), ('SUM(lines.qty) = 5', True)):
    got = formula.evaluate(expr, formula.Ctx(rec=rec, lines=[{'qty': 2}, {'qty': 3}]))
    ok('rule text: ' + expr, bool(got) is want, got)
# ── deleting a rule takes effect at once ──
vr = call('new rule', 'POST', '/api/e/validation_rule', dict(name='Short names only', entity='material', expression='CONTAINS(name, "SM")', trigger='save', level='error', message='name needs SM'))['id']
call('rule stops it', 'POST', '/api/e/material', dict(code='SM-X1', name='other', unit='pc', mtype='raw'), expect=400)
call('rule off', 'DELETE', f'/api/e/validation_rule/{vr}')
call('no rule any more', 'POST', '/api/e/material', dict(code='SM-X1', name='other', unit='pc', mtype='raw'))

# ── a rule of production reports reads the operation, the work order and the person ──
W = auth.user_by_name('operator')
call('report without a start', 'PUT', '/api/production/report_rules', {'require_start': False})          # "start before reporting" has its own suite (report_rules_check)
w, a, b = order(10)
new('employee', code='SM-E1', name='Rule person')
vr = call('report rule', 'POST', '/api/e/validation_rule', dict(name='At most half of the plan at once', entity='report', expression='qty_good <= wo_op.qty_plan * 0.5 and NOT(ISBLANK(employee)) and work_order.qty >= 10', trigger='save', level='error', message='half at most'))['id']
body = {'wo_op': a, 'source': 'manual', 'employee': W['employee'], 'qty_ng': 0}
r = call('rule stops the report', 'POST', '/api/production/report', {**body, 'qty_good': 6, 'idem_key': 'sm-1'}, expect=400)
ok('its own words', 'half at most' in str(r), r)
call('rule lets it pass', 'POST', '/api/production/report', {**body, 'qty_good': 5, 'idem_key': 'sm-2'})
call('report rule off', 'DELETE', f'/api/e/validation_rule/{vr}')

# ── favourites: order, groups, own names ──
fv = [{'p': '/mes/dispatch', 'l': 'Dispatch', 'g': 'Shop', 'n': 'My dispatch'}, {'p': '/e/work_order', 'l': 'Orders'}, {'p': '/station', 'l': 'Terminal', 'g': 'gone'}]
r = call('save favourites', 'PUT', '/api/home/prefs/fav', {'fav': fv, 'groups': ['Shop', 'Stock', 'Shop']}, W)
ok('groups and names', r['fav_groups'] == ['Shop', 'Stock'] and r['fav'][0]['n'] == 'My dispatch' and 'g' not in r['fav'][2], r)
r = call('old client: no groups', 'PUT', '/api/home/prefs/fav', {'fav': [fv[1], fv[0]]}, W)
ok('order kept, groups kept', [x['p'] for x in r['fav']] == ['/e/work_order', '/mes/dispatch'] and r['fav_groups'] == ['Shop', 'Stock'] and r['fav'][1]['g'] == 'Shop', r)
call('layout saved', 'PUT', '/api/home/prefs', {'order': ['a']}, W)
ok('layout does not touch them', len(call('prefs', 'GET', '/api/home/prefs', user=W)['fav']) == 2)
print(f'{"FAIL " + str(len(bad)) if bad else "PASS"}: machines, rule texts, favourites ({n} checks)')
sys.exit(1 if bad else 0)
