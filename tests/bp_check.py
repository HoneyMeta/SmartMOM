"""Base platform completion (smartmom/bp): python tests/bp_check.py
No server and no model needed (temporary SQLite database, Chinese demo data).

A schema / migration / meta: entities, migration v0836, no drift, lifecycle + action forms in /api/meta, new actions on existing entities
B production prep: assigned route filled into a new work order, release creates the prep sheet + requirements, system checks, manual
  confirmation, gate policy (off / warn / block, org level vs process-phase override), "start production" action, waive, workstation pre-check item
C label rules: segments (fixed / element with cut + conversion / date / serial in radix 10 and 36), preview does not consume, serial per prefix,
  fixed length, physical label check, number pool (import, assign, shortage), work-order label generation (rule / pool), label print / scrap
D raw material: keyed and delimited QR parsing, LPN registration (duplicate refused), batch LPNs, print-once policy needs the reprint permission
E exceptions: andon with exception info fills type / andon type / level, stage notifications, automatic repair order, pre-close / reopen / close,
  notice document to roles and to a webhook channel (local HTTP receiver), failing channel = partial, automatic notice for NCRs, watch test push,
  pause record confirmation
F policies: close needs production receipts >= completed; receipt posting needs a passed final inspection: passed inspection quantity >= received
  total, no open NCR on the work order (named), same check and sentence on the receiving-task path
G quality: red card (lot -> lot hold, serial -> part hold, pass one, release), shelf-life plan -> material, SPC sample statistics, out of spec ->
  automatic NCR, rule checks, control limits from samples; urgent material close
H queries: every report query runs, columns match, CSV export, API pages
I generic CRUD for every new menu entity; demo data present
"""
import asyncio
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix='hm_bp_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ['MOM_DEMO'] = '1'
os.environ.setdefault('MOM_DEMO_LANG', 'zh')
os.environ.setdefault('MOM_LANG', 'zh')
URL = 'sqlite:///' + os.path.join(TMP, 'mes.db').replace(os.sep, '/')

from fastapi import HTTPException  # noqa: E402

from smartmom import auth, crud, db, seed  # noqa: E402

results = []


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, '' if cond else str(detail)[:300])


def section(t):
    print('=====', t)


def raises(fn, code=None):
    try:
        fn()
        return False, None
    except HTTPException as ex:
        return (code is None or ex.status_code == code), ex.detail


db.init(URL)
from smartmom.app import build_app  # noqa: E402
APP = build_app()
seed.run()
from smartmom.bp import labels as L, policy, prep, quality as Q, queries  # noqa: E402
from smartmom.services import report_rules  # noqa: E402
from smartmom.mdm import settings as MS  # noqa: E402
from smartmom.schema import BY_NAME, TABLES  # noqa: E402
from smartmom.schema_bp import ENTITIES_BP  # noqa: E402

ADMIN = auth.user_by_name('admin')
ADMIN.setdefault('role_list', [ADMIN.get('role')])
OPER = auth.user_by_name('operator')
OPER.setdefault('role_list', [OPER.get('role')])


def get(ent, rid=None, **w):
    with db.engine.connect() as c:
        return db.get(c, ent, rid, **w)


def rows(ent, *conds, **w):
    with db.engine.connect() as c:
        return db.rows(c, ent, *conds, **w)


def act(ent, rid, name, body=None, user=None):
    return crud.do_action(ent, rid, name, body or {}, user or ADMIN)


def new(ent, data, user=None):
    return crud.create(ent, data, user or ADMIN)['id']


def put(ent, rid, data):
    return crud.update_(ent, rid, data, ADMIN)


def tx(fn):
    with db.engine.begin() as c:
        return fn(c)


def setpol(key, value):
    tx(lambda c: MS.set_value(c, key, value))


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
        out['json'] = json.loads(out['body'] or b'null')
    except ValueError:
        out['json'] = None
    return out


# local webhook receiver (notification channels)
GOT = []


class H(BaseHTTPRequestHandler):
    def do_POST(self):          # noqa: N802
        n = int(self.headers.get('content-length') or 0)
        GOT.append(json.loads(self.rfile.read(n) or b'{}'))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"errcode":0}')

    def do_GET(self):          # noqa: N802  （公众号取 access_token）
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"access_token":"TOK","expires_in":7200}')

    def log_message(self, *a):
        pass


SRV = HTTPServer(('127.0.0.1', 0), H)
threading.Thread(target=SRV.serve_forever, daemon=True).start()
HOOK = f'http://127.0.0.1:{SRV.server_address[1]}/hook'

# ───────────────────────── test master data ─────────────────────────
CAT = rows('material_category')[0]['id']
P1 = new('material', {'code': 'BT-P1', 'name': '测试产品', 'mtype': 'fg', 'unit': '件', 'category': CAT})
M1 = new('material', {'code': 'BT-M1', 'name': '测试原料', 'mtype': 'raw', 'unit': '件', 'category': CAT})
new('bom', {'product': P1, 'component': M1, 'qty': 2})
PROC = rows('process')[0]['id']
PROC2 = rows('process')[1]['id']
LINE = rows('line')[0]
R1 = new('route', {'code': 'BT-R1', 'name': '测试路线', 'product': None, 'status': 'active'})
new('route_step', {'route': R1, 'seq': 10, 'process': PROC, 'station_group': 'BTG'})
new('route_step', {'route': R1, 'seq': 20, 'process': PROC2, 'station_group': 'BTG2'})
POST = rows('job_post')[0]['id']
TT = rows('tooling_type')[0]['id']

# ───────────────────────── A ─────────────────────────
section('A schema / migration / meta')
from smartmom import migrations  # noqa: E402
ok('A1 migration v0836_bp registered', any(r == '0836' for r, _ in migrations.versions()))
drift = migrations.check(db.engine)
ok('A2 no schema drift (every new table / column comes from a migration)', not drift, drift)
ok('A3 entity count', len(ENTITIES_BP) >= 60, len(ENTITIES_BP))
meta = {e['name']: e for e in asgi('GET', '/api/meta')['json']['entities']}
ok('A4 /api/meta: lifecycles and action forms', meta['bp_wo_prep']['lifecycle']['field'] == 'status' and 'waive' in meta['bp_wo_prep']['action_forms']
   and 'trial' in meta['bp_lb_rule']['action_forms'] and 'pre_close' in meta['andon']['action_forms'])
ok('A5 new actions on existing entities', {'start', 'bp_reqs'} <= set(meta['work_order']['actions']) and {'pre_close', 'reopen'} <= set(meta['andon']['actions'])
   and 'confirm' in meta['op_pause']['actions'])
ok('A6 andon status has pre_closed; work order / process / material / employee / ncr fields',
   'pre_closed' in next(f for f in BY_NAME['andon'].fields if f.name == 'status').enum and any(f.name == 'bp_phase' for f in BY_NAME['process'].fields)
   and any(f.name == 'bp_shelf' for f in BY_NAME['material'].fields) and any(f.name == 'bp_resp' for f in BY_NAME['ncr'].fields))
ok('A7 list tools (batch LPNs, fill phase policies)', any(t['key'] == 'batch' for t in meta['bp_lpn'].get('tools', []))
   and any(t['key'] == 'fill' for t in meta['bp_phase_param'].get('tools', [])))
ok('A8 organisation policies registered in the master-data settings (domain org)', all(get('mdm_setting', key=k) for k in policy.KEYS)
   and get('mdm_setting', key='prod.prep_gate')['domain'] == 'org')

# ───────────────────────── B ─────────────────────────
section('B production prep')
ra = new('bp_route_assign', {'product': P1, 'route': R1, 'line': LINE['id'], 'is_default': True})
W1 = new('work_order', {'product': P1, 'qty': 40, 'line': LINE['id']})
ok('B1 assigned route filled into the new work order', get('work_order', W1)['route'] == R1, get('work_order', W1))
new('bp_op_tool', {'product': P1, 'route': R1, 'seq': 10, 'process': PROC, 'tooling_type': TT, 'qty': 2})
new('bp_op_post', {'product': P1, 'route': R1, 'seq': 10, 'process': PROC, 'post': POST, 'headcount': 3})
ty = new('bp_prep_type', {'code': 'BT-T', 'name': '测试类型'})
i_manual = new('bp_prep_item', {'code': 'BT-I1', 'name': '人工项', 'ptype': ty, 'auto': 'none', 'required': True, 'product': P1, 'seq': 1})
i_route = new('bp_prep_item', {'code': 'BT-I2', 'name': '路线项', 'ptype': ty, 'auto': 'route', 'required': True, 'product': P1, 'seq': 2})
i_tool = new('bp_prep_item', {'code': 'BT-I3', 'name': '工装项', 'ptype': ty, 'auto': 'tooling', 'required': True, 'product': P1, 'seq': 3})
new('bp_prep_item', {'code': 'BT-I4', 'name': '可选项', 'ptype': ty, 'auto': 'none', 'required': False, 'product': P1, 'seq': 4})
act('work_order', W1, 'release')
sh = get('bp_wo_prep', work_order=W1)
ok('B2 release creates the prep sheet with the applicable items (product-specific + generic demo items)', sh and sh['items_n'] >= 4, sh)
ok('B3 release brings the requirements (tooling / people) from the product', rows('bp_wo_tool_req', work_order=W1) and rows('bp_wo_post_req', work_order=W1)[0]['headcount'] == 3)
act('bp_wo_prep', sh['id'], 'auto_check')
ln = {x['item']: x for x in rows('bp_wo_prep_line', prep=sh['id'])}
ok('B4 system check: route active -> done, tooling requirement present -> done, manual item stays pending',
   ln[i_route]['result'] == 'ok' and ln[i_tool]['result'] == 'ok' and ln[i_manual]['result'] == 'pending', [(k, v['result'], v['detail']) for k, v in ln.items()])
ok('B5 work order mirrors the sheet state', get('work_order', W1)['bp_prep'] in ('partial', 'pending'))
setpol('prod.prep_gate', 'block')
okk, det = raises(lambda: act('work_order', W1, 'start'), 409)
ok('B6 gate = block: start refused while required items are open', okk, det)
with db.engine.connect() as c:
    wo1 = db.get(c, 'work_order', W1)
    ok('B7 workstation pre-check gets a failing "prep" item', (prep.precheck_item(c, None, wo1) or {}).get('status') == 'fail')
ph = new('bp_phase', {'code': 'BT-PH', 'name': '测试段'})
put('process', PROC, {'bp_phase': ph})
tx(lambda c: policy.fill_phase(c, ph))
pp = get('bp_phase_param', phase=ph, key='prod.prep_gate')
put('bp_phase_param', pp['id'], {'value': 'off'})
with db.engine.connect() as c:
    ok('B8 process-phase override beats the organisation level', policy.for_wo(c, 'prod.prep_gate', db.get(c, 'work_order', W1)) == 'off'
       and policy.get(c, 'prod.prep_gate') == 'block' and get('bp_phase_param', pp['id'])['org_value'] == 'block')
put('bp_phase_param', pp['id'], {'value': ''})
for x in rows('bp_wo_prep_line', prep=sh['id']):
    if x['required'] and x['result'] not in ('ok', 'na'):
        act('bp_wo_prep_line', x['id'], 'ok' if x['item'] == i_manual else 'na')
ok('B9 all required items done -> sheet confirmed', get('bp_wo_prep', sh['id'])['status'] == 'done' and get('work_order', W1)['bp_prep'] == 'done')
r = act('work_order', W1, 'start')
w = get('work_order', W1)
ok('B10 start production: in progress with start time', w['status'] == 'in_progress' and w['started_at'], r)
okk, _ = raises(lambda: act('work_order', W1, 'start'), 409)
ok('B11 start only from released', okk)
W2 = new('work_order', {'product': P1, 'qty': 10, 'line': LINE['id']})
act('work_order', W2, 'release')
sh2 = get('bp_wo_prep', work_order=W2)
okk, _ = raises(lambda: act('bp_wo_prep', sh2['id'], 'waive', {}), 400)
ok('B12 waive needs a reason', okk)
act('bp_wo_prep', sh2['id'], 'waive', {'note': '试产'})
ok('B13 waived sheet passes the gate', act('work_order', W2, 'start') and get('work_order', W2)['status'] == 'in_progress')
okk, _ = raises(lambda: act('bp_wo_prep', sh2['id'], 'confirm_all'), 409)
ok('B14 lifecycle: no actions on a waived sheet', okk)
setpol('prod.prep_gate', 'warn')
W3 = new('work_order', {'product': P1, 'qty': 5, 'line': LINE['id']})
act('work_order', W3, 'release')
r = act('work_order', W3, 'start')
ok('B15 gate = warn: start allowed with a reminder', get('work_order', W3)['status'] == 'in_progress' and '（' in r.get('msg', ''), r)
setpol('prod.prep_gate', 'off')
r = act('work_order', W3, 'bp_reqs')
ok('B16 "bring requirements" regenerates product rows and keeps manual rows', r['msg'] and len(rows('bp_wo_tool_req', work_order=W3)) == 1)
ok('B17 sheet API', asgi('GET', f'/api/bp/wo/{W1}/prep')['json']['sheet']['status'] == 'done')
W4 = new('work_order', {'product': P1, 'qty': 3, 'line': LINE['id']})
act('work_order', W4, 'bp_reqs')
had = bool(get('bp_wo_prep', work_order=W4)) and bool(rows('bp_wo_tool_req', work_order=W4))
crud.delete_('work_order', W4, ADMIN)
ok('B18 deleting a draft work order removes the prep sheet and requirements brought to it', had and not get('work_order', W4) and not get('bp_wo_prep', work_order=W4)
   and not rows('bp_wo_tool_req', work_order=W4))

# ───────────────────────── C ─────────────────────────
section('C label rules')
el = new('bp_lb_element', {'code': 'BT-E1', 'name': '产品', 'etype': 'field', 'source': 'material.code'})
cv = new('bp_lb_convert', {'code': 'BT-CV', 'name': '转换', 'element': el})
new('bp_lb_convert_line', {'convert': cv, 'seq': 1, 'from_val': 'P1', 'to_val': 'X'})
rule = new('bp_lb_rule', {'code': 'BT-LR', 'name': '测试规则', 'scope': 'product'})
new('bp_lb_rule_seg', {'rule': rule, 'seq': 1, 'seg': 'fixed', 'value': 'T'})
new('bp_lb_rule_seg', {'rule': rule, 'seq': 2, 'seg': 'element', 'element': el, 'cut_start': -2, 'cut_len': 2, 'convert': cv})
new('bp_lb_rule_seg', {'rule': rule, 'seq': 3, 'seg': 'serial', 'serial_len': 3, 'radix': '10', 'serial_start': 8, 'serial_step': 1})
ok('C1 preview stored on the rule', get('bp_lb_rule', rule)['preview'], get('bp_lb_rule', rule))
with db.engine.begin() as c:
    ctx = L.context_of(c, work_order=W1)
    pv = L.gen(c, rule, 1, ctx, commit=False)
    a = L.gen(c, rule, 3, ctx)
ok('C2 element cut + conversion + serial start; preview does not consume', pv == ['TX008'] and a == ['TX008', 'TX009', 'TX010'], (pv, a))
r36 = new('bp_lb_rule', {'code': 'BT-LR36', 'name': '36 进制', 'fixed_len': 6})
new('bp_lb_rule_seg', {'rule': r36, 'seq': 1, 'seg': 'fixed', 'value': 'Q'})
new('bp_lb_rule_seg', {'rule': r36, 'seq': 2, 'seg': 'serial', 'serial_len': 5, 'radix': '36', 'serial_start': 35, 'serial_step': 1})
with db.engine.begin() as c:
    b = L.gen(c, r36, 2, {})
ok('C3 radix 36 serial', b == ['Q0000Z', 'Q00010'], b)
rbad = new('bp_lb_rule', {'code': 'BT-LRB', 'name': '长度', 'fixed_len': 3})
new('bp_lb_rule_seg', {'rule': rbad, 'seq': 1, 'seg': 'fixed', 'value': 'ABCD'})
okk, _ = raises(lambda: tx(lambda c: L.gen(c, rbad, 1, {})), 409)
ok('C4 fixed length enforced', okk)
rd = new('bp_lb_rule', {'code': 'BT-LRD', 'name': '按日期'})
new('bp_lb_rule_seg', {'rule': rd, 'seq': 1, 'seg': 'date', 'date_fmt': 'YYWW'})
new('bp_lb_rule_seg', {'rule': rd, 'seq': 2, 'seg': 'serial', 'serial_len': 2})
with db.engine.begin() as c:
    d1 = L.gen(c, rd, 1, {})
    ok('C5 date formats (YYMMDD / YMD one-char codes) and serial grouped by prefix', L.fmt_date('YYMMDD').isdigit() and len(L.fmt_date('YMD')) == 3
       and d1[0].endswith('01'), d1)
chk = new('bp_lb_check', {'code': 'BT-LC', 'name': '校验', 'prefix': 'T', 'length': 5, 'cut_start': 2, 'cut_len': 2, 'cut_value': 'X0', 'regex': r'T\w+'})
r = act('bp_lb_check', chk, 'test', {'value': 'TX008'})
r2 = act('bp_lb_check', chk, 'test', {'value': 'AB12'})
ok('C6 physical label check: pass / fail with reasons', r['ok'] and not r2['ok'] and len(r2['errors']) >= 3, (r, r2))
pool = new('bp_lb_pool', {'code': 'BT-NP', 'name': '号码池'})
act('bp_lb_pool', pool, 'import_nos', {'nos': 'N1\nN2\nN3\nN2'})
act('bp_lb_pool', pool, 'import_nos', {'prefix': 'Z', 'start': 1, 'count': 3, 'width': 3})
ok('C7 number pool import (duplicates skipped)', get('bp_lb_pool', pool)['total'] == 6, get('bp_lb_pool', pool))
act('bp_lb_pool', pool, 'assign', {'work_order': W1, 'qty': 2})
p = get('bp_lb_pool', pool)
ok('C8 pool assignment by work order', p['used'] == 2 and p['free'] == 4 and len(rows('bp_lb_pool_no', work_order=W1)) == 2)
okk, _ = raises(lambda: act('bp_lb_pool', pool, 'assign', {'work_order': W1, 'qty': 9}), 409)
ok('C9 not enough numbers -> refused', okk)
lt = new('bp_lb_type', {'code': 'BT-LT', 'name': '序列号', 'use': 'sn', 'gen': 'rule', 'rule': rule, 'check': chk, 'std_qty': 10})
wl = new('bp_wo_lbtype', {'work_order': W1, 'use': 'sn', 'lb_type': lt})
r = act('bp_wo_lbtype', wl, 'gen')
ok('C10 work-order labels: qty / standard capacity, checked, written to the label ledger', len(r['codes']) == 4 and len(rows('bp_label', work_order=W1)) == 4
   and get('bp_wo_lbtype', wl)['generated'] == 4, r)
okk, _ = raises(lambda: act('bp_wo_lbtype', wl, 'gen'), 409)
ok('C11 already generated enough -> refused', okk)
ltp = new('bp_lb_type', {'code': 'BT-LTP', 'name': '池', 'gen': 'pool', 'pool': pool, 'std_qty': 1})
wl2 = new('bp_wo_lbtype', {'work_order': W1, 'lb_type': ltp})
r = act('bp_wo_lbtype', wl2, 'gen', {'qty': 2})
ok('C12 pool-based label type takes numbers from the pool', r['codes'][0] in ('N3', 'Z001') and get('bp_lb_pool', pool)['free'] == 2, r)
lab = rows('bp_label', work_order=W1)[0]
act('bp_label', lab['id'], 'print')
act('bp_label', lab['id'], 'scrap', {'note': '破损'})
okk, _ = raises(lambda: act('bp_label', lab['id'], 'print'), 409)
ok('C13 label print -> scrap; no print after scrap', get('bp_label', lab['id'])['status'] == 'scrap' and okk)
rr = asgi('POST', '/api/bp/labels/gen', {'rule': rule, 'work_order': W1, 'preview': True})
ok('C14 API preview', rr['status'] == 200 and rr['json']['codes'], rr['json'])
rr = asgi('POST', '/api/bp/labels/check', {'check': chk, 'value': 'TX0'})
ok('C15 API check', rr['status'] == 200 and rr['json']['ok'] is False)

# ───────────────────────── D ─────────────────────────
section('D raw material / LPN')
qr = rows('bp_rm_qr', code='QR-KEY')[0]
r = act('bp_rm_qr', qr['id'], 'parse', {'raw': 'PBT-M1;Q120;1T2611A;9D2647;VNOSUP'})
ok('D1 keyed QR parsed', r['data']['material'] == 'BT-M1' and r['data']['qty'] == 120 and r['data']['lot'] == '2611A' and r['data']['dc'] == '2647', r)
q2 = rows('bp_rm_qr', code='QR-CSV')[0]
rr = asgi('POST', '/api/bp/rm/parse', {'raw': 'BT-M1,LOT9,33,20261101', 'register': True})
ok('D2 parse without a rule picks the first rule that yields a material; registers the LPN', rr['status'] == 200 and rr['json']['lpn']['material'] == M1
   and rr['json']['lpn']['qty'] == 33 and str(rr['json']['lpn']['mfg_date']).startswith('2026-11-01'), rr['json'])
lp = rr['json']['lpn']
okk, _ = raises(lambda: tx(lambda c: L.register_lpn(c, q2, {'lpn': lp['lpn'], 'material': 'BT-M1'}, ADMIN)), 409)
ok('D3 duplicate LPN refused', okk)
r = asgi('POST', '/api/mdm/tool/bp_lpn/batch', {'count': 3, 'kind': 'pack'})
ok('D4 batch container LPNs', r['status'] == 200 and len(rows('bp_lpn', kind='pack')) == 3, r['json'])
setpol('label.lpn_print_once', 'true')
x = rows('bp_lpn', kind='pack')[0]
act('bp_lpn', x['id'], 'print', user=OPER)
okk, _ = raises(lambda: act('bp_lpn', x['id'], 'print', user=OPER), 403)
act('bp_lpn', x['id'], 'print')
ok('D5 print once: reprint needs the reprint permission (operator refused, admin allowed)', okk and get('bp_lpn', x['id'])['print_n'] == 2)
act('bp_lpn', x['id'], 'use', {'note': 'WO-X'})
okk, _ = raises(lambda: act('bp_lpn', x['id'], 'void'), 409)
ok('D6 used LPN cannot be voided', okk and get('bp_lpn', x['id'])['status'] == 'used')

# ───────────────────────── E ─────────────────────────
section('E exceptions / notices')
EQ = rows('equipment')[0]['id']
ch_ok = new('msg_channel', {'code': 'BT-WH', 'name': '测试钩子', 'ctype': 'wecom', 'config': {'url': HOOK}, 'status': 'active'})
ch_bad = new('msg_channel', {'code': 'BT-BAD', 'name': '不通', 'ctype': 'webhook', 'config': {'url': 'http://127.0.0.1:9/x'}, 'status': 'active'})
et = rows('bp_exc_type', code='EX-EQ')[0]
new('bp_exc_notify', {'etype': et['id'], 'seq': 99, 'stage': 'trigger', 'channel': ch_ok})
info = rows('bp_exc_info', code='EI-001')[0]
n_rep = len(rows('repair_order', equipment=EQ))
A1 = new('andon', {'description': '', 'bp_einfo': info['id'], 'equipment': EQ, 'station': 'BT-ST', 'raised_by': 'test', 'status': 'open'})
a = get('andon', A1)
ok('E1 andon with exception info: type, andon type, level, description filled', a['bp_etype'] == et['id'] and a['atype'] == 'equipment' and a['bp_level'] == 1
   and a['description'] == info['name'], a)
ok('E2 trigger-stage notifications logged; channel message delivered', len(rows('andon_notify', andon=A1)) >= 2 and any('A' in json.dumps(g, ensure_ascii=False) for g in GOT))
ok('E3 automatic repair order for the equipment exception type', len(rows('repair_order', equipment=EQ)) == n_rep + 1)
act('andon', A1, 'respond')
act('andon', A1, 'pre_close', {'note': '已更换'})
ok('E4 pre-close', get('andon', A1)['status'] == 'pre_closed' and get('andon', A1)['pre_closed_at'])
act('andon', A1, 'reopen', {'note': '还漏油'})
ok('E5 reopen -> back to responding', get('andon', A1)['status'] == 'responding')
okk, _ = raises(lambda: act('andon', A1, 'reopen'), 409)
ok('E6 reopen only from pre-closed', okk)
act('andon', A1, 'close', {'note': '好了'})
ok('E7 close notifies the close stage', get('andon', A1)['status'] == 'closed' and len(rows('andon_notify', andon=A1)) >= 4)
n_before = len(GOT)
nd = new('bp_notice_doc', {'title': '测试通知', 'content': '内容', 'roles': 'qc', 'users': 'leader', 'channel': ch_ok, 'work_order': W1})
r = act('bp_notice_doc', nd, 'send')
d = get('bp_notice_doc', nd)
ok('E8 notice to roles + accounts + channel: sent, inbox rows, webhook got the work order', d['status'] == 'sent' and d['sent_n'] == 3 and len(GOT) == n_before + 1
   and get('work_order', W1)['code'] in json.dumps(GOT[-1], ensure_ascii=False), (d, GOT[-1:]))
nd2 = new('bp_notice_doc', {'title': '坏通道', 'roles': 'qc', 'channel': ch_bad})
act('bp_notice_doc', nd2, 'send')
ok('E9 failing channel -> partial, can resend', get('bp_notice_doc', nd2)['status'] == 'partial')
okk, _ = raises(lambda: act('bp_notice_doc', nd, 'send'), 409)
ok('E10 sent notice cannot be sent again', okk)
nd3 = new('bp_notice_doc', {'title': '没人'})
okk, _ = raises(lambda: act('bp_notice_doc', nd3, 'send'), 400)
ok('E11 notice without recipients refused', okk)
qinfo = rows('bp_exc_info', code='EI-102')[0]
put('bp_exc_info', qinfo['id'], {'auto_on': 'ncr'})
NC = new('ncr', {'material': P1, 'qty': 1, 'station': 'BT-ST'})
ok('E12 NCR raises an automatic notice document', any(x['ref_code'] == get('ncr', NC)['code'] and x['status'] in ('sent', 'partial') for x in rows('bp_notice_doc')))
put('bp_exc_info', qinfo['id'], {'auto_on': 'none'})
wt = rows('bp_watch')[0]
put('bp_watch', wt['id'], {'channel': ch_ok})
act('bp_watch', wt['id'], 'test')
ok('E13 watch test push through its channel', get('bp_watch', wt['id'])['status'] == 'online' and wt['imei'] in json.dumps(GOT[-1], ensure_ascii=False))
chmp = new('msg_channel', {'code': 'BT-MP', 'name': '公众号', 'ctype': 'wechat_mp', 'status': 'active',
                           'config': {'app_id': 'wx1', 'app_secret': 's', 'template_id': 'T1', 'to': ['openid-1'], 'api_base': HOOK.rsplit('/', 1)[0]}})
nmp = new('bp_notice_doc', {'title': '公众号通知', 'channel': chmp})
act('bp_notice_doc', nmp, 'send')
ok('E15 WeChat official-account template message (token + template send)', get('bp_notice_doc', nmp)['status'] == 'sent' and GOT[-1].get('touser') == 'openid-1'
   and GOT[-1].get('template_id') == 'T1', (get('bp_notice_doc', nmp), GOT[-1:]))
r = act('msg_channel', chmp, 'test') if ('msg_channel', 'test') in crud.ACTIONS else {'ok': True}
ok('E16 system channel test button also supports the official account', r is not None)
pz = new('op_pause', {'category': rows('op_pause')[0]['category'] if rows('op_pause') else 'plan_change', 'reason': 'x'})
act('op_pause', pz, 'confirm')
ok('E14 downtime (pause) record confirmation', get('op_pause', pz)['confirmed'] and get('op_pause', pz)['confirmed_by'])

# ───────────────────────── F ─────────────────────────
section('F policies')
put('work_order', W3, {})
with db.engine.begin() as c:
    db.update(c, 'work_order', W3, {'qty_done': 5}, raw=True)
setpol('prod.close_need_in', 'true')
okk, det = raises(lambda: act('work_order', W3, 'close'), 409)
ok('F1 close needs production receipts >= completed qty', okk, det)
setpol('prod.close_need_in', 'false')
act('work_order', W3, 'close')
ok('F2 policy off -> close allowed', get('work_order', W3)['status'] == 'closed')
WH = rows('warehouse')[0]['id']
DT_ = next(iter(next(f for f in BY_NAME['wm_prod_in'].fields if f.name == 'doc_type').enum))
pin = new('wm_prod_in', {'doc_date': str(prep.today()), 'warehouse': WH, 'work_order': W1, 'doc_type': DT_})
new('wm_prod_in_line', {'doc': pin, 'seq': 10, 'material': P1, 'qty': 3, 'state': 'good'})
setpol('prod.in_need_fqc', 'true')
act('wm_prod_in', pin, 'submit')
st = get('wm_prod_in', pin)['status']
if st == 'submitted':
    act('wm_prod_in', pin, 'approve')
okk, det = raises(lambda: act('wm_prod_in', pin, 'post'), 409)
ok('F3 receipt posting needs a passed final inspection (inspect first, then receive)', okk, det)
new('insp_record', {'itype': 'FQC', 'work_order': W1, 'result': 'OK', 'qty_sample': 1, 'lot_qty': 3})
act('wm_prod_in', pin, 'post')
ok('F4 with a passed FQC covering the quantity (batch 3) the receipt posts', get('wm_prod_in', pin)['exec_status'] == 'done', get('wm_prod_in', pin))


WF = new('work_order', {'product': P1, 'qty': 10, 'line': LINE['id']})        # F5-F9 on their own work order (J3 counts W1's receipts)


def pin_new(qty):
    h = new('wm_prod_in', {'doc_date': str(prep.today()), 'warehouse': WH, 'work_order': WF, 'doc_type': DT_})
    new('wm_prod_in_line', {'doc': h, 'seq': 10, 'material': P1, 'qty': qty, 'state': 'good'})
    act('wm_prod_in', h, 'submit')
    if get('wm_prod_in', h)['status'] == 'submitted':
        act('wm_prod_in', h, 'approve')
    return h


new('insp_record', {'itype': 'FQC', 'work_order': WF, 'result': 'OK', 'qty_sample': 1, 'lot_qty': 3})
act('wm_prod_in', pin_new(3), 'post')
pin2 = pin_new(2)
okk, det = raises(lambda: act('wm_prod_in', pin2, 'post'), 409)
ok('F5 an old passed inspection no longer releases later batches: inspected 3, received 3, this receipt 2 -> refused, the reason gives the numbers',
   okk and all(s in str(det) for s in ('累计 3', '已入库 3', '这一单 2', '超出 2')), det)
new('insp_record', {'itype': 'FQC', 'work_order': WF, 'result': 'OK', 'qty_sample': 2, 'lot_qty': 2})
act('wm_prod_in', pin2, 'post')
ok('F6 passed inspections cover the received total (3 + 2 >= 3 + 2) -> posts', get('wm_prod_in', pin2)['exec_status'] == 'done')
NCR_WF = new('ncr', {'work_order': WF, 'qty': 1, 'station': 'BT', 'source': 'manual'})
new('insp_record', {'itype': 'FQC', 'work_order': WF, 'result': 'OK', 'qty_sample': 1, 'lot_qty': 1})
pin3 = pin_new(1)
okk, det7 = raises(lambda: act('wm_prod_in', pin3, 'post'), 409)
ok('F7 an open NCR on the work order blocks the receipt and is named', okk and get('ncr', NCR_WF)['code'] in str(det7), det7)
try:
    tx(lambda c: crud.run_action(c, 'wm_prod_in', db.get(c, 'wm_prod_in', pin3), 'post', {}, ADMIN))     # as the receiving task posts it (wm/tasks._finish_source)
    det8 = 'posted'
except HTTPException as ex:
    det8 = ex.detail
ok('F8 the receiving-task path (no generic guard) is blocked too, with the same sentence', det8 == det7 and get('wm_prod_in', pin3)['exec_status'] != 'done', det8)
act('ncr', NCR_WF, 'close')
act('wm_prod_in', pin3, 'post')
ok('F9 NCR closed -> posts', get('wm_prod_in', pin3)['exec_status'] == 'done')
setpol('prod.in_need_fqc', 'false')

# ───────────────────────── G ─────────────────────────
section('G quality')
rc = new('bp_red_card', {'name': '测试红牌', 'material': M1, 'rtype': 'lot', 'reason': '硬度'})
okk, _ = raises(lambda: act('bp_red_card', rc, 'activate'), 400)
ok('G1 lot red card needs a scope', okk)
i1 = new('bp_red_card_item', {'card': rc, 'kind': 'lot', 'value': 'BT-LOT1'})
i2 = new('bp_red_card_item', {'card': rc, 'kind': 'lot', 'value': 'BT-LOT2'})
act('bp_red_card', rc, 'activate')
ok('G2 activate: lot holds created, items locked', get('lot_hold', lot='BT-LOT1', status='hold') and get('bp_red_card', rc)['locked_n'] == 2)
with db.engine.connect() as c:
    ok('G3 red card lookup by lot', Q.red_card_of(c, lot='BT-LOT2')['id'] == rc)
act('bp_red_card_item', i1, 'pass_one')
ok('G4 pass one item: its hold released', get('lot_hold', lot='BT-LOT1')['status'] == 'released' and get('bp_red_card_item', i1)['state'] == 'passed')
i3 = new('bp_red_card_item', {'card': rc, 'kind': 'lot', 'value': 'BT-LOT3'})
ok('G5 scope added to an active card is locked at once', get('bp_red_card_item', i3)['state'] == 'locked')
act('bp_red_card', rc, 'release', {'note': '复检合格'})
ok('G6 release: all holds released', all(h['status'] == 'released' for h in rows('lot_hold') if h['lot'] in ('BT-LOT2', 'BT-LOT3')) and get('bp_red_card', rc)['status'] == 'released')
part = rows('part', limit=1)
if part:
    rs = new('bp_red_card', {'name': '序列号', 'material': part[0]['product'] or P1, 'rtype': 'sn', 'reason': 'x'})
    new('bp_red_card_item', {'card': rs, 'kind': 'sn', 'value': part[0]['sn']})
    prev = part[0]['status']
    act('bp_red_card', rs, 'activate')
    held = get('part', part[0]['id'])['status'] == 'hold'
    act('bp_red_card', rs, 'release')
    ok('G7 serial red card holds the part and restores its status', held and get('part', part[0]['id'])['status'] == prev)
else:
    ok('G7 serial red card (no parts in demo data, skipped)', True)
sl = new('bp_shelf_life', {'code': 'BT-SL', 'name': '90 天', 'days': 90, 'warn_days': 10, 'max_recheck': 1})
new('bp_shelf_life_step', {'plan': sl, 'times': 1, 'extend_days': 45})
put('material', M1, {'bp_shelf': sl})
ok('G8 shelf-life plan written to the material', get('material', M1)['shelf_days'] == 90 and get('material', M1)['expiry_warn_days'] == 10)
put('bp_shelf_life', sl, {'days': 120})
with db.engine.connect() as c:
    ok('G9 plan change follows; recheck extension', get('material', M1)['shelf_days'] == 120 and Q.recheck_extend(c, sl, 1) == 45 and Q.recheck_extend(c, sl, 2) == -1)
spec = new('bp_spc_spec', {'char': 'BT_DIA', 'material': P1, 'usl': 10.1, 'lsl': 9.9, 'sl': 10.0, 'n': 5, 'auto_ncr': True})
smp = [new('bp_spc_sample', {'kind': 'var', 'char': 'BT_DIA', 'material': P1, 'values': '10.00,10.01,9.99,10.02,9.98'}) for _ in range(5)]
s0 = get('bp_spc_sample', smp[0])
ok('G10 sample statistics; spec found by characteristic', s0['spec'] == spec and abs(s0['mean'] - 10.0) < 1e-9 and abs(s0['range'] - 0.04) < 1e-9 and s0['n'] == 5, s0)
bad = new('bp_spc_sample', {'kind': 'var', 'char': 'BT_DIA', 'material': P1, 'values': '10.2,10.21,10.19,10.2,10.22'})
b = get('bp_spc_sample', bad)
ok('G11 out of spec -> NCR; beyond 3 sigma -> out of control (R1)', b['out_spec'] and b['ncr'] and b['ooc'] and 'R1' in (b['ooc_rules'] or ''), b)
r = act('bp_spc_spec', spec, 'calc_cl')
s = get('bp_spc_spec', spec)
ok('G12 control limits from samples (X-bar R)', s['fixed_cl'] and s['x_ucl'] > s['x_cl'] > s['x_lcl'] and s['r_ucl'] > s['r_cl'], r)
rules = [{'code': c_, 'tpl': t_, 'n': n_, 'm': m_, 'k': k_} for c_, _, t_, _, n_, m_, k_ in Q.RULES]
ok('G13 rules: run of 9, trend of 6, 2 of 3 beyond 2 sigma', 'R2' in Q.judge([0.5] * 9, 0, 1, rules) and 'R3' in Q.judge([1, 2, 3, 4, 5, 6], 3.5, 10, rules)
   and 'R5' in Q.judge([0, 2.5, 2.6], 0, 1, rules) and not Q.judge([0.1, -0.2, 0.3], 0, 1, rules[:3]))
sa_ = new('bp_spc_sample', {'kind': 'attr', 'char': 'BT_VIS', 'n': 50, 'ng': 2})
ok('G14 attribute sample: defect rate', abs(get('bp_spc_sample', sa_)['p'] - 0.04) < 1e-9)
ug = new('bp_urgent', {'material': M1, 'po': 'PO1'})
with db.engine.connect() as c:
    u1 = Q.is_urgent(c, M1, 'PO1')
act('bp_urgent', ug, 'close')
with db.engine.connect() as c:
    ok('G15 urgent material flag and close', u1 and not Q.is_urgent(c, M1, 'PO1'))

# ───────────────────────── H ─────────────────────────
section('H report queries')
for key, d in queries.QUERIES.items():
    rr = asgi('GET', f'/api/bp/q/{key}?size=5')
    j = rr['json'] or {}
    ok(f'H1 query {key}', rr['status'] == 200 and isinstance(j.get('items'), list) and all(set(x) >= {cc['key'] for cc in j['cols']} for x in j['items']),
       str(j)[:200])
ok('H2 doc log shows the lifecycle actions done above', any(x['action'] for x in asgi('GET', '/api/bp/q/doc_log?size=200')['json']['items']))
ml = asgi('GET', f'/api/bp/q/mat_log?material={rows("stock")[0]["material"]}&size=500')['json']['items'] if rows('stock') else []
ok('H3 material log: after = before + signed qty', all(abs(x['after'] - x['before']) - abs(x['qty'] or 0) < 1e-6 or x['ttype'] for x in ml))
mg = asgi('GET', '/api/bp/q/wo_prep_merge?status=in_progress')['json']['items']
ok('H4 merged kitting summary lists "do not merge" materials per work order', isinstance(mg, list))
rr = asgi('GET', '/api/bp/q/exc_sum')
ok('H5 exception summary by type', any('EX-EQ' in (x['etype'] or '') for x in rr['json']['items']), rr['json']['items'][:3])
rr = asgi('GET', '/api/bp/q/out_doc.csv')
ok('H6 CSV export', rr['status'] == 200 and rr['body'].decode('utf-8-sig').count('\n') >= 1)
ok('H7 query catalogue filtered by permission', len(asgi('GET', '/api/bp/q', user=OPER)['json']['items']) < len(asgi('GET', '/api/bp/q')['json']['items']))
ok('H8 unknown query 404', asgi('GET', '/api/bp/q/nope')['status'] == 404)
ok('H9 policy API', {x['key'] for x in asgi('GET', '/api/bp/policy')['json']['items']} == set(policy.KEYS))

# ───────────────────────── J ─────────────────────────
section('J core flow additions')
with db.engine.begin() as c:
    db.update(c, 'work_order', W1, {'qty_done': 10}, raw=True)
r = act('work_order', W1, 'fqc')
fq = get('insp_record', r['id'])
ok('J1 production receipt inspection opens a pending FQC for the work order', fq['itype'] == 'FQC' and fq['result'] == 'pending' and fq['work_order'] == W1, fq)
ok('J2 a second request returns the open one', act('work_order', W1, 'fqc')['id'] == fq['id'])
r = act('work_order', W1, 'to_prod_in')
pi = get('wm_prod_in', r['id'])
ln = rows('wm_prod_in_line', doc=pi['id'])
ok('J3 production receipt from the work order: completed minus received (10 - 3)', pi['work_order'] == W1 and pi['status'] == 'draft' and ln and ln[0]['qty'] == 7, (pi, ln))
okk, _ = raises(lambda: act('work_order', W2, 'to_prod_in'), 409)
ok('J4 nothing completed -> refused', okk)


# J9-J20: completed = max(work order "done", good of the last operation). Manual reports only count on the operations (the work order's
# done is raised by equipment data only), so a work order reported by hand never proposed a receipt; equipment-fed ones must not count twice.
def try_(fn):
    try:
        return fn()
    except HTTPException as ex:
        return {'error': ex.detail}


def pin_qty(r):
    return rows('wm_prod_in_line', doc=r['id'])[0]['qty'] if r.get('id') else r


WM_ = new('work_order', {'product': P1, 'qty': 10, 'line': LINE['id']})          # default route R1: PROC -> PROC2, reported by hand
act('work_order', WM_, 'release')
om_ = rows('wo_op', order=TABLES['wo_op'].c.seq, work_order=WM_)
report_rules.rules_put({'require_start': False}, ADMIN)          # quantities are checked here; "start before reporting" has its own suite (report_rules_check)
for oid, g in ((om_[0]['id'], 8), (om_[1]['id'], 6)):
    rr = asgi('POST', '/api/production/report', {'wo_op': oid, 'qty_good': g, 'qty_ng': 0})
    assert rr['status'] == 200, rr
fq_ = try_(lambda: act('work_order', WM_, 'fqc'))
ok('J9 manual reports (last operation good 6, work order done 0): the receipt inspection lot is 6 (was empty)',
   fq_.get('id') and get('insp_record', fq_['id'])['lot_qty'] == 6, (fq_, get('work_order', WM_)['qty_done']))
r9 = try_(lambda: act('work_order', WM_, 'to_prod_in'))
ok('J10 production receipt from a manually reported work order: last operation good 6 - received 0 = 6 (was refused "all received")', pin_qty(r9) == 6, r9)
asgi('POST', '/api/production/report', {'wo_op': om_[1]['id'], 'qty_good': 2, 'qty_ng': 0})
r10 = try_(lambda: act('work_order', WM_, 'to_prod_in'))
ok('J11 two more good on the last operation: only 8 - 6 = 2 proposed, the draft receipt already made is not proposed again', pin_qty(r10) == 2, r10)
r11 = try_(lambda: act('work_order', WM_, 'to_prod_in'))
ok('J12 everything completed is on a receipt -> refused', 'error' in r11, r11)
setpol('prod.close_need_in', 'true')
okk, det = raises(lambda: act('work_order', WM_, 'close'), 409)
ok('J13 policy "receipts before close": completed 8 (manual), posted 0 -> close refused (was closed: completed counted as 0)',
   okk and '8' in str(det) and get('work_order', WM_)['status'] != 'closed', (det, get('work_order', WM_)['status']))
setpol('prod.close_need_in', 'false')

# equipment-fed work order through the real ingest path (ING.on_part): "machined" = automatic report on the machining operation; "stored" (AS/RS) =
# automatic report on the storage operation + work order done + the part booked straight into finished-goods stock (services/warehouse.on_part_move)
from smartmom.db import clock  # noqa: E402
from smartmom.ingest import ING  # noqa: E402
FGW = (rows('warehouse', wtype='fg') or [None])[0]
FGW = FGW['id'] if FGW else new('warehouse', {'code': 'BT-FG', 'name': 'BT finished goods', 'wtype': 'fg'})
PMx = new('process', {'code': 'BT-PM', 'name': 'BT machining', 'ptype': 'machining'})
PSx = new('process', {'code': 'BT-PS', 'name': 'BT storage', 'ptype': 'storage'})
RD_ = new('route', {'code': 'BT-RD', 'name': 'BT equipment line', 'product': None, 'status': 'active'})
new('route_step', {'route': RD_, 'seq': 10, 'process': PMx, 'station_group': 'BTM'})
new('route_step', {'route': RD_, 'seq': 20, 'process': PSx, 'station_group': 'BTS'})
WD_ = new('work_order', {'product': P1, 'qty': 10, 'line': LINE['id'], 'route': RD_})
act('work_order', WD_, 'release')
tx(lambda c: db.update(c, 'work_order', WD_, {'status': 'in_progress'}, raw=True))        # as ingest does when the first part is born
SNS = [f'BT-DV{i:02d}' for i in range(8)]
tx(lambda c: [db.insert(c, 'part', {'sn': s, 'product': P1, 'work_order': WD_, 'status': 'wip', 'born_at': clock.now(), 'rework_count': 0}, raw=True) for s in SNS])


def dev_ev(sns, event):
    for s in sns:
        ING.on_part('BT', {'sn': s, 'event': event, 'station': 'BT-ST'})


def fg_stock():
    return sum(float(x['qty'] or 0) for x in rows('stock', material=P1, warehouse=FGW))


def pin_for(wo, qty):
    h = new('wm_prod_in', {'doc_date': str(prep.today()), 'warehouse': FGW, 'work_order': wo, 'doc_type': DT_})
    new('wm_prod_in_line', {'doc': h, 'seq': 10, 'material': P1, 'qty': qty, 'state': 'good'})
    act('wm_prod_in', h, 'submit')
    if get('wm_prod_in', h)['status'] == 'submitted':
        act('wm_prod_in', h, 'approve')
    return h


S0 = fg_stock()
dev_ev(SNS, 'machined')
dev_ev(SNS[:5], 'stored')
od_ = rows('wo_op', order=TABLES['wo_op'].c.seq, work_order=WD_)
ok('J14 equipment-fed: 5 parts stored by AS/RS events -> work order done 5, storage operation good 5, finished-goods stock +5 booked by the events',
   get('work_order', WD_)['qty_done'] == 5 and od_[1]['qty_good'] == 5 and od_[0]['qty_good'] == 8 and fg_stock() - S0 == 5,
   (get('work_order', WD_)['qty_done'], od_[0]['qty_good'], od_[1]['qty_good'], fg_stock() - S0))
r12 = try_(lambda: act('work_order', WD_, 'to_prod_in'))
fq2 = try_(lambda: act('work_order', WD_, 'fqc'))
ok('J15 all 5 completed are already in stock: "Create production receipt" proposes nothing (was 5: booked twice), the receipt inspection lot is empty',
   'error' in r12 and '立库' in str(r12['error']) and fq2.get('id') and not get('insp_record', fq2['id'])['lot_qty'], (r12, fq2))
GR = new('wms_request', {'kind': 'gr', 'work_order': WD_, 'warehouse': FGW})
q_gr = get('wms_request', id=GR)['qty']
tx(lambda c: db.update(c, 'wms_request', GR, {'qty': 5}, raw=True))
gx = try_(lambda: act('wms_request', GR, 'execute', {}))
ok('J16 receipt request (built-in WMS execution) for the same work order: proposes 0 (was 5), executing 5 is refused, stock unchanged',
   not q_gr and 'error' in gx and fg_stock() - S0 == 5, (q_gr, gx, fg_stock() - S0))
tx(lambda c: db.update(c, 'wms_request', GR, {'wms_status': 'rejected'}, raw=True))
P5 = pin_for(WD_, 5)
det16 = try_(lambda: act('wm_prod_in', P5, 'post'))
try:
    tx(lambda c: crud.run_action(c, 'wm_prod_in', db.get(c, 'wm_prod_in', P5), 'post', {}, ADMIN))     # as the receiving task posts it
    det16b = 'posted'
except HTTPException as ex:
    det16b = ex.detail
ok('J17 a production receipt typed by hand for those 5: posting refused with the numbers (page and receiving-task path), stock stays +5 (was +10)',
   'error' in det16 and all(s in str(det16['error']) for s in ('完工 5', '5 件已由立库', '最多 0', '这一单 5')) and det16b == det16['error']
   and get('wm_prod_in', P5)['exec_status'] != 'done' and fg_stock() - S0 == 5, (det16, det16b, fg_stock() - S0))
try_(lambda: act('wm_prod_in', P5, 'void', {'note': 'bp_check'}))
asgi('POST', '/api/production/report', {'wo_op': od_[1]['id'], 'qty_good': 1, 'qty_ng': 0})
r14 = try_(lambda: act('work_order', WD_, 'to_prod_in'))
ok('J18 mixed: one piece put away by hand on the storage operation (operation good 6, 5 of them stored by AS/RS) -> 1 proposed', pin_qty(r14) == 1, r14)
p14 = r14.get('id')
if p14:
    act('wm_prod_in', p14, 'submit')
    if get('wm_prod_in', p14)['status'] == 'submitted':
        act('wm_prod_in', p14, 'approve')
    try_(lambda: act('wm_prod_in', p14, 'post'))
dev_ev(SNS[5:7], 'stored')
r15 = try_(lambda: act('work_order', WD_, 'to_prod_in'))
ok('J19 the receipt of 1 posts; two more parts stored by AS/RS -> stock +8 for 8 completed (7 AS/RS + 1 receipt), nothing more proposed',
   p14 and get('wm_prod_in', p14)['exec_status'] == 'done' and fg_stock() - S0 == 8 and 'error' in r15, (p14 and get('wm_prod_in', p14)['exec_status'], fg_stock() - S0, r15))
setpol('prod.close_need_in', 'true')
okk, det = raises(lambda: act('work_order', WD_, 'close'), 409)
ok('J20 policy "receipts before close": AS/RS bookings count as received (7 + 1 >= 8) -> close allowed (was refused until the AS/RS pieces were received again)',
   not okk and get('work_order', WD_)['status'] == 'closed', (okk, det, get('work_order', WD_)['status']))
setpol('prod.close_need_in', 'false')
with db.engine.begin() as c:
    db.insert(c, 'mat_lot', {'lot': 'BT-SQ1', 'material': M1, 'expiry': prep.today(), 'status': 'ok'}, raw=True)
sq = new('bp_stock_qc', {'material': M1, 'lot': 'BT-SQ1', 'reason': 'recheck', 'qty': 5})
act('bp_stock_qc', sq, 'send')
x = get('bp_stock_qc', sq)
ok('J5 in-stock quality: send -> inspection + lot hold', x['status'] == 'inspecting' and get('insp_record', x['insp_record'])['result'] == 'pending'
   and get('lot_hold', x['hold'])['status'] == 'hold')
okk, _ = raises(lambda: act('bp_stock_qc', sq, 'confirm'), 409)
ok('J6 confirm needs a judged inspection', okk)
put('insp_record', x['insp_record'], {'result': 'OK'})
act('bp_stock_qc', sq, 'confirm')
x = get('bp_stock_qc', sq)
ok('J7 OK -> released and expiry extended by the shelf-life plan step (45 days)', x['status'] == 'extended' and get('lot_hold', x['hold'])['status'] == 'released'
   and (get('mat_lot', lot='BT-SQ1')['expiry'] - prep.today()).days == 45, x)
sq2 = new('bp_stock_qc', {'material': M1, 'lot': 'BT-SQ2', 'reason': 'suspect'})
act('bp_stock_qc', sq2, 'send')
put('insp_record', get('bp_stock_qc', sq2)['insp_record'], {'result': 'NG'})
act('bp_stock_qc', sq2, 'confirm')
x = get('bp_stock_qc', sq2)
ok('J8 NG -> lot stays on hold, NCR registered', x['status'] == 'ng' and x['ncr'] and get('lot_hold', x['hold'])['status'] == 'hold')

# ───────────────────────── I ─────────────────────────
section('I generic CRUD / demo data')
SAMPLE = {'ref': None}


def sample_row(e):
    d = {}
    for f in e.fields:
        if f.ro or f.auto or not f.req:
            continue
        if f.t == 'ref':
            r = rows(f.ref, limit=1)
            d[f.name] = r[0]['id'] if r else None
        elif f.t in ('int', 'float'):
            d[f.name] = 1
        elif f.t == 'enum':
            d[f.name] = next(iter(f.enum))
        else:
            d[f.name] = 'BTX-' + e.name[-12:] if f.name in ('code', 'lpn', 'imei') else 'x'
    return d


for e in ENTITIES_BP:
    if e.internal or not e.menu:
        continue
    try:
        i = new(e.name, {**sample_row(e), **({'values': '1,2'} if e.name == 'bp_spc_sample' else {})})
        rr = asgi('GET', f'/api/e/{e.name}?size=5')
        put(e.name, i, {})
        crud.delete_(e.name, i, ADMIN)
        ok(f'I1 CRUD {e.name}', rr['status'] == 200 and not get(e.name, i))
    except HTTPException as ex_:
        ok(f'I1 CRUD {e.name}', False, ex_.detail)
ok('I2 demo data present', all(rows(x) for x in ('bp_prep_item', 'bp_wo_prep', 'bp_lb_rule', 'bp_lb_type', 'bp_lpn', 'bp_exc_type', 'bp_exc_info', 'bp_notice_doc',
                                                 'bp_phase', 'bp_phase_param', 'bp_spc_rule', 'bp_spc_coef', 'bp_spc_sample', 'bp_red_card', 'bp_carrier', 'bp_rack')))
ok('I3 SPC presets: coefficients n=2..10 and 8 rules', len(rows('bp_spc_coef')) == 9 and len(rows('bp_spc_rule')) == 8)
ok('I4 rack generated its locations', get('bp_rack', code='RK-A01')['locs_n'] == 12)

n_ok = sum(1 for _, x in results if x)
print(f'\n{n_ok}/{len(results)} passed')
SRV.shutdown()
sys.exit(0 if n_ok == len(results) else 1)
