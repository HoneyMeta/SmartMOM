"""Receiving, issuing and shipping by lot: what is asked for on a document is what is posted, lot by lot.
Material requests take the lots by the rules of the warehouse, a receipt line holds one lot, a short receipt can be received again, a picked
document without all its lines is not shipped. Also: posts and counting units in the pick lists, printing within the data scope.

    python tests/lot_issue_check.py            # its own SQLite database, or MOM_DB_URL = an empty PostgreSQL database; no service needed
"""
import json
import os
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

sys.stdout.reconfigure(encoding='utf-8')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix='hm_lot_issue_')
os.environ.update(HM_DATA=TMP, MOM_DATA=TMP, MOM_DEMO='1', MOM_DEMO_LANG='zh', MOM_LANG='zh')

import uvicorn  # noqa: E402

from smartmom import auth, crud, db, migrations, seed  # noqa: E402

db.init(os.environ.get('MOM_DB_URL') or 'sqlite:///' + os.path.join(TMP, 'mes.db').replace(os.sep, '/'))
from smartmom.app import build_app  # noqa: E402
APP = build_app()
seed.run()
from smartmom import perms  # noqa: E402
from smartmom.erp import core  # noqa: E402
from smartmom.schema import TABLES  # noqa: E402
from smartmom.wm import common as K, stockops as S, tasks  # noqa: E402
from smartmom.wm.usable import usable  # noqa: E402

T, N = '7421', [0, 0]
SOCK = socket.socket()
SOCK.bind(('127.0.0.1', 0))
BASE = 'http://127.0.0.1:%d' % SOCK.getsockname()[1]
SRV = uvicorn.Server(uvicorn.Config(APP, log_level='warning', lifespan='off'))          # no collector, no background jobs
threading.Thread(target=SRV.run, kwargs={'sockets': [SOCK]}, daemon=True).start()
while not SRV.started:
    time.sleep(0.05)
TOK = {}
ADMIN = auth.user_by_name('admin')


def ok(n, c, d=''):
    N[0 if c else 1] += 1
    print(('PASS ' if c else 'FAIL ') + n, '' if c else str(d)[:600], flush=True)


def call(m, p, body=None, who='admin'):
    q = urllib.request.Request(BASE + p, method=m, data=None if body is None else json.dumps(body, default=str).encode(),
                               headers={'Accept-Language': 'zh', 'Content-Type': 'application/json', **({'Authorization': 'Bearer ' + TOK[who]} if who in TOK else {})})
    try:
        with urllib.request.urlopen(q, timeout=120) as r:
            t = r.read().decode()
            return json.loads(t) if r.headers.get('content-type', '').startswith('application/json') else {'text': t}
    except urllib.error.HTTPError as e:
        return {'_': e.code, 'detail': e.read().decode()[:300], 'gate': e.headers.get('x-gate')}


for u in ('admin', 'wh'):
    TOK[u] = call('POST', '/api/login', {'username': u, 'password': seed.DEMO_PW}).get('token')
get = lambda p, who='admin': call('GET', p, None, who)
do = lambda ent, i, act, b=None, who='admin': call('POST', f'/api/e/{ent}/{i}/do/{act}', b or {}, who)


def new(e, b):
    r = call('POST', '/api/e/' + e, b)
    if 'id' not in r:
        print('refused', e, r, flush=True)
    return r.get('id')


def one(e, i=None, **w):
    with db.engine.connect() as c:
        return db.get(c, e, i) if i else db.get(c, e, **w)


def rows(e, *a, **w):
    with db.engine.connect() as c:
        return db.rows(c, e, *a, **w)


def tx(fn):
    with db.engine.begin() as c:
        return fn(c)


def upd(e, i, **v):
    tx(lambda c: db.update(c, e, i, v, raw=True))


def stock_in(m, q, loc, lot=None):
    tx(lambda c: S.post(c, 'in', m, q, W, lot=lot, loc=loc, ref='T', who='t', reason='期初'))


# ── data of its own ──
W = new('warehouse', {'code': f'W{T}', 'name': '一号库', 'wtype': 'raw'})
A = new('storage_area', {'code': f'WS{T}', 'name': '存储区', 'warehouse': W, 'atype': 'store'})
L1, L2, L3 = (new('location', {'code': f'{T}-A{i}', 'name': f'{i} 号位', 'warehouse': W, 'area': A, 'pick_seq': i}) for i in (1, 2, 3))
M1 = new('material', {'code': f'M1{T}', 'name': '铝棒', 'mtype': 'raw', 'unit': 'kg', 'lot_ctrl': True})
M2 = new('material', {'code': f'M2{T}', 'name': '螺钉', 'mtype': 'raw', 'unit': 'pcs'})
FG = new('material', {'code': f'FG{T}', 'name': '支架', 'mtype': 'fg', 'unit': 'pcs'})
new('bom', {'product': FG, 'component': M1, 'qty': 2})
new('bom', {'product': FG, 'component': M2, 'qty': 4})
SUP = new('supplier', {'code': f'V{T}', 'name': '材料供应商'})
tx(lambda c: [db.insert(c, 'supplier_material', {'supplier': SUP, 'material': m, 'approved': True, 'price': 3}, raw=True) for m in (M1, M2)])
WO = tx(lambda c: db.insert(c, 'work_order', {'code': f'WO{T}', 'product': FG, 'qty': 50, 'status': 'in_progress'}, raw=True))
WB = tx(lambda c: db.insert(c, 'wo_bom', {'work_order': WO, 'material': M1, 'need': 100, 'issued': 0, 'to_issue': 100, 'issue_mode': 'issue', 'status': 'to_issue'}, raw=True))

# ── 1. material requests ──
stock_in(M1, 6, L3, f'A{T}')
stock_in(M1, 20, L1, f'B{T}')
q = new('material_request', {'material': M1, 'qty': 22, 'warehouse': W, 'work_order': WO, 'reason': '补料'})
r = do('material_request', q, 'issue')
mv = [(x['qty'], x['lot'], x['location']) for x in rows('stock_txn', material=M1) if x['ttype'] == 'out']
left = {x['lot']: x['qty'] for x in rows('stock', material=M1, warehouse=W) if abs(x['qty'] or 0) > 1e-9}
ok('1.1 a request takes the lots and locations by the rules of the warehouse, each lot with its own movement',
   r.get('msg') and sorted((x, l) for _q, x, l in mv) == [(f'A{T}', L3), (f'B{T}', L1)] and round(sum(x[0] for x in mv), 6) == 22 and round(sum(left.values()), 6) == 4 and all(left), (r, mv, left))
with db.engine.connect() as c0:
    u = usable(c0, [M1])[M1]
ok('1.2 what can be used is what is there', u['onhand'] == 4 and u['avail'] == 4, u)
mi = [(x['qty'], x['lot']) for x in rows('material_issue', work_order=WO)]
ok('1.3 it counts for the work order: issue records by lot, the list of materials shows it', sorted(x for _q, x in mi) == [f'A{T}', f'B{T}'] and one('wo_bom', WB)['issued'] == 22 and one('wo_bom', WB)['status'] == 'partial', (mi, one('wo_bom', WB)))
ok('1.4 the request is closed and cannot be issued twice', one('material_request', q)['status'] == 'issued' and '已处理' in str(do('material_request', q, 'issue')) and len(rows('material_issue', work_order=WO)) == len(mi))
upd('warehouse', W, allow_neg=False)
q = new('material_request', {'material': M1, 'qty': 9, 'warehouse': W})
r = do('material_request', q, 'issue')
ok('1.5 more than can be used: refused with the quantity, the request stays open', r.get('_') == 409 and '4' in r['detail'] and one('material_request', q)['status'] == 'submitted', r)
stock_in(M2, 30, None)
q = new('material_request', {'material': M2, 'qty': 8})
r = do('material_request', q, 'issue')
ok('1.6 stock without lots and without a warehouse on the request: one movement, as before', one('material_request', q)['warehouse'] == W and [x['qty'] for x in rows('stock_txn', material=M2) if x['ttype'] == 'out'] == [8], r)
upd('warehouse', W, allow_neg=True)
tx(lambda c: db.insert(c, 'stock', {'material': M1, 'warehouse': W, 'location': L2, 'lot': None, 'qty': -3}, raw=True))
with db.engine.connect() as c0:
    u = usable(c0, [M1])[M1]
ok('1.7 a row below zero is taken off: never more usable than in stock', u['onhand'] == 1 and u['avail'] == 1, u)

# ── 2. receiving ──


def receipt(m, qty):
    def fn(c):
        o = core.save_doc(c, 'purchase_order', {'supplier': SUP, 'lines': [{'material': m, 'qty': qty, 'price': 3}]}, ADMIN)
        db.update(c, 'purchase_order', o, {'status': 'approved'}, raw=True)
        return o
    o = tx(fn)
    r = call('POST', f'/api/purchase/orders/{o}/receipt', {})
    rc = r.get('id') or (rows('purchase_receipt')[-1]['id'])
    upd('purchase_receipt', rc, warehouse=W)
    tx(lambda c: c.execute(TABLES['receipt_line'].update().where(TABLES['receipt_line'].c.purchase_receipt == rc).values(warehouse=W)))
    tx(lambda c: tasks.gen_rcv(c, 'purchase_receipt', rc))
    return o, rc, rows('wm_rcv_task', src_entity='purchase_receipt', src_id=rc)


O, RC, tk = receipt(M1, 30)
ok('2.0 one receiving task for the line', len(tk) == 1, tk)
k = tk[0]['id']
do('wm_rcv_task', k, 'scan', {'qty': 10, 'lot': f'X{T}'})
r = do('wm_rcv_task', k, 'scan', {'qty': 5, 'lot': f'Y{T}'})
ok('2.1 a second lot on the same line is refused instead of renaming what was counted', r.get('_') == 409 and f'X{T}' in r['detail'] and (one('wm_rcv_task', k)['lot'], one('wm_rcv_task', k)['qty_scan']) == (f'X{T}', 10), r)
r = do('wm_rcv_task', k, 'scan', {'qty': 1, 'reset': True})
x = one('wm_rcv_task', k)
ok('2.2 count again: quantity and lot are cleared', r.get('msg') and (x['qty_scan'], x['lot'], x['task_status']) == (0, None, 'todo'), (r, x))
r = do('wm_rcv_task', k, 'scan', {'qty': 18, 'lot': f'Y{T}'})
r = do('wm_rcv_task', k, 'finish', {'accept_diff': True})
ln = rows('receipt_line', purchase_receipt=RC)[0]
ok('2.3 finished short: the receipt holds what came', one('wm_rcv_task', k)['task_status'] == 'done' and (ln['qty'], ln['lot']) == (18, f'Y{T}'), (r, ln))
r = call('POST', f'/api/purchase/orders/{O}/receipt', {})
more = [x['qty'] for x in rows('receipt_line') if x['po_line'] == ln['po_line']]
ok('2.4 the rest can be received again', 12 in more, (r, more))
upd('material', M2, sn_ctrl=True)
tx(lambda c: (db.set_setting(c, 'wm_sn_on', '1'), db.set_setting(c, 'wm_sn_purchase_receipt', 'must')))
O2, RC2, tk = receipt(M2, 2)
do('wm_rcv_task', tk[0]['id'], 'scan', {'qty': 2, 'sns': f'S1{T}'})
r = do('wm_rcv_task', tk[0]['id'], 'finish', {})
ok('2.5 one serial number for two pieces: said when the line is finished, it stays open', r.get('_') == 409 and one('wm_rcv_task', tk[0]['id'])['task_status'] == 'doing', r)
do('wm_rcv_task', tk[0]['id'], 'scan', {'qty': 0.0000001, 'sns': f'S2{T}'})
upd('wm_rcv_task', tk[0]['id'], qty_scan=2)
r = do('wm_rcv_task', tk[0]['id'], 'finish', {})
ok('2.6 both serial numbers: finished', one('wm_rcv_task', tk[0]['id'])['task_status'] == 'done', r)
upd('material', M2, sn_ctrl=False)
with db.engine.connect() as c0:
    ok('2.7 location codes do not depend on upper and lower case, an exact match comes first', (K.loc_by_code(c0, W, f'{T}-a2') or {}).get('id') == L2 and K.loc_by_code(c0, W, f'{T}-A3')['id'] == L3 and K.loc_by_code(c0, W, 'nope') is None)

# ── 3. shipping ──
stock_in(M2, 40, L1)
stock_in(FG, 40, L2)
SR = tx(lambda c: db.insert(c, 'supplier_return', {'code': f'SR{T}', 'supplier': SUP, 'warehouse': W, 'status': 'draft', 'kind': 'stock'}, raw=True))
b1, b2 = (tx(lambda c, m=m: db.insert(c, 'supplier_return_line', {'supplier_return': SR, 'material': m, 'qty': 5}, raw=True)) for m in (M2, FG))


def picked(line, m, qty, loc):
    return tx(lambda c: db.insert(c, 'wm_pick', {'code': f'PK{T}{line}', 'src_entity': 'supplier_return', 'src_id': SR, 'src_line': line, 'material': m, 'warehouse': W, 'qty_plan': 5, 'qty_act': qty,
                                                 'sug_loc': loc, 'act_loc': loc, 'task_status': 'done'}, raw=True))


picked(b1, M2, 5, L1)
p2 = picked(b2, FG, 0, L2)


def ship():
    try:
        return tx(lambda c: tasks.post_by_picks(c, 'supplier_return', db.get(c, 'supplier_return', SR), ADMIN))
    except Exception as ex:      # noqa: BLE001
        return {'_': getattr(ex, 'status_code', 0), 'detail': str(getattr(ex, 'detail', ex))}


r = ship()
ok('3.1 a line of which nothing was picked: refused, nothing is posted', r.get('_') == 409 and f'FG{T}' in r['detail'] and one('supplier_return', SR)['status'] == 'draft', r)
upd('wm_pick', p2, qty_act=3)
r = ship()
ok('3.2 everything picked, one line short: shipped with what was picked', '_' not in r and one('supplier_return_line', b2)['qty'] == 3, r)

# ── 4. pick lists and units ──
E = tx(lambda c: db.insert(c, 'employee', {'code': f'E{T}', 'name': '试岗', 'post': f'炉前工{T}'}, raw=True))
ok('4.1 a post that is only used in the list of employees can be chosen', f'炉前工{T}' in {x['value'] for x in crud.pick_options('post', user=ADMIN)})
NEW = {'只', '条', '支', '根', '块', '片', '张', '把', '卷', '桶', '袋', '盒', '瓶', '对', '双'}
ok('4.2 the everyday counting units are there', NEW <= {x['value'] for x in crud.pick_options('uom', user=ADMIN)})
from smartmom import i18n  # noqa: E402
_is, i18n.is_zh = i18n.is_zh, lambda: False
try:
    en = [x['value'] for x in crud.pick_options('uom', user=ADMIN)]
finally:
    i18n.is_zh = _is
ok('4.3 no Chinese codes and nothing twice in the English list', len(en) == len(set(en)) and not [v for v in en if any(ord(ch) > 0x2e80 for ch in v)], en)
import importlib  # noqa: E402
MIG = importlib.import_module('smartmom.migrations.v5003_units')
was = len(rows('uom'))
tx(lambda c: MIG.up(migrations.Op(c)))
ok('4.4 the migration run again adds nothing', len(rows('uom')) == was)

# ── 5. printing ──
TPL = tx(lambda c: db.insert(c, 'print_template', {'name': 'TPL', 'entity': 'work_order', 'html': '<p>MYTEMPLATE</p>', 'is_default': True, 'status': 'active'}, raw=True))
url = f'/api/cfg/print/work_order/{WO}'
ok('5.1 the default template, unless printing by fields is asked for', 'MYTEMPLATE' in get(url).get('text', '') and 'MYTEMPLATE' not in get(url + '?plain=1').get('text', 'MYTEMPLATE') and f'WO{T}' in get(url + '?plain=1')['text'])
_in = perms.in_scope
perms.in_scope = lambda user, ent, row: False
try:
    r = get(url)
finally:
    perms.in_scope = _in
ok('5.2 a document outside the data scope is not printed through its address', r.get('_') == 404, r)

print(f'\n{N[0]}/{N[0] + N[1]} passed')
sys.exit(1 if N[1] else 0)
