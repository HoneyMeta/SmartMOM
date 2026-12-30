"""Purchase, sales and payment documents: custom fields (header, lines, required), validation rules in the same transaction as the document, rules that use custom
fields, list filters on columns that are not form fields. Run directly with python tests/docs_rules_check.py. Its own SQLite database (or MOM_DB_URL), the real ASGI app.
"""
import asyncio
import json
import os
import sys
import tempfile
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
tmp = tempfile.mkdtemp(prefix='hm_docs_rules_')
os.environ.update(MOM_DATA=tmp, HM_DATA=tmp, MOM_DEMO='1', MOM_DEMO_LANG='zh', MOM_LANG='zh')

from smartmom import auth, db, seed  # noqa: E402

db.init(os.environ.get('MOM_DB_URL') or 'sqlite:///' + os.path.join(tmp, 'mes.db').replace(os.sep, '/'))      # MOM_DB_URL: an empty PostgreSQL database
from smartmom.app import build_app  # noqa: E402

APP = build_app()
seed.run()
ADMIN = auth.user_by_name('admin')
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


def first(entity, q=''):
    return call('list ' + entity, 'GET', f'/api/e/{entity}?size=5{q}')['items'][0]


def rule(entity, expression, message, level='error', trigger='save', **kw):
    return call('new rule: ' + message, 'POST', '/api/e/validation_rule', dict(name=message, entity=entity, expression=expression, trigger=trigger, level=level, message=message, **kw))['id']


def off(rid):
    call('rule off', 'DELETE', f'/api/e/validation_rule/{rid}')


def field(entity, key, label, ftype, **kw):
    return call('new field ' + key, 'POST', '/api/impl/fields', dict(entity=entity, key=key, label=label, ftype=ftype, **kw))


SUP = first('supplier', '&q=S001')['id']
MAT = call('approved for this supplier', 'GET', f'/api/e/supplier_material?size=50&f_supplier={SUP}&f_approved=1')['items'][0]['material']
field('purchase_order', 'project', 'Project', 'text', in_list=True)
field('purchase_order', 'grade', 'Grade', 'enum', options=[{'key': 'a', 'label': 'First'}, {'key': 'b', 'label': 'Second'}])
field('po_line', 'heat', 'Heat no.', 'text')
field('ap_payment', 'bank_note', 'Bank note', 'text')
field('material', 'thick', 'Thickness', 'number')
doc = lambda **k: {'supplier': SUP, 'remark': 't', 'lines': [{'material': MAT, 'qty': 10, 'price': 5}], **k}      # noqa: E731

# ── custom fields on a document ──
p = call('order with own fields', 'POST', '/api/erp/doc/purchase_order', doc(x_project='P-1', x_grade='a', lines=[{'material': MAT, 'qty': 10, 'price': 5, 'x_heat': 'H1'}]))['id']
d = call('read it', 'GET', f'/api/erp/doc/purchase_order/{p}')
hd = d.get('head') or d.get('item') or d
ok('header fields', hd.get('x_project') == 'P-1' and hd.get('x_grade') == 'a', hd)
ok('line field', d['lines'][0].get('x_heat') == 'H1', d['lines'][:1])
r = call('list shows them', 'GET', f'/api/e/purchase_order?f_id={p}')
ok('one row with the field', len(r['items']) == 1 and r['items'][0].get('x_project') == 'P-1', r['items'][:1])
ln = d['lines'][0]
call('change one of them', 'PUT', f'/api/erp/doc/purchase_order/{p}', {'x_project': 'P-2', 'lines': [{'id': ln['id'], 'material': MAT, 'qty': 12, 'price': 5}]})
d = call('read again', 'GET', f'/api/erp/doc/purchase_order/{p}')
hd = d.get('head') or d.get('item') or d
ok('changed; what was not sent stays', hd.get('x_project') == 'P-2' and hd.get('x_grade') == 'a' and d['lines'][0].get('x_heat') == 'H1' and d['lines'][0]['qty'] == 12, (hd, d['lines']))

# ── rules on documents ──
v = rule('purchase_order', 'SUM(lines.qty) <= 100', 'at most 100 on one order')
r = call('too many', 'POST', '/api/erp/doc/purchase_order', doc(remark='zz-refused', lines=[{'material': MAT, 'qty': 60, 'price': 1}, {'material': MAT, 'qty': 41, 'price': 1}]), expect=400)
ok('its own words', 'at most 100' in msg(r), r)
ok('nothing left behind', not [x for x in call('orders', 'GET', '/api/e/purchase_order?size=50&sort=-id')['items'] if x.get('remark') == 'zz-refused'])
call('up to 100 passes', 'POST', '/api/erp/doc/purchase_order', doc(lines=[{'material': MAT, 'qty': 100, 'price': 1}]))
call('change to too many', 'PUT', f'/api/erp/doc/purchase_order/{p}', {'lines': [{'id': ln['id'], 'material': MAT, 'qty': 101, 'price': 5}]}, expect=400)
ok('not changed', call('read', 'GET', f'/api/erp/doc/purchase_order/{p}')['lines'][0]['qty'] == 12)
off(v)
call('no rule: passes', 'POST', '/api/erp/doc/purchase_order', doc(lines=[{'material': MAT, 'qty': 101, 'price': 1}]))
v = rule('purchase_order', 'NOT(ISBLANK(x_project)) and NOT(ISBLANK(lines.x_heat))', 'project and heat')
call('own field empty', 'POST', '/api/erp/doc/purchase_order', doc(), expect=400)
call('own fields filled', 'POST', '/api/erp/doc/purchase_order', doc(x_project='P-3', lines=[{'material': MAT, 'qty': 10, 'price': 1, 'x_heat': 'H2'}]))
off(v)
v = rule('purchase_order', 'amount < 100', 'big order', level='warn')
p2 = call('reminder only: saved', 'POST', '/api/erp/doc/purchase_order', doc(lines=[{'material': MAT, 'qty': 50, 'price': 5}]))['id']
nt = [x for x in call('notices', 'GET', '/api/e/notice?size=20&sort=-id')['items'] if x['title'] == 'big order']
ok('one reminder with a link to the order', len(nt) == 1 and str(p2) in (nt[0].get('link') or ''), nt)
off(v)

# ── payments ──
v = rule('ap_payment', 'amount <= 1000 or NOT(ISBLANK(x_bank_note))', 'large payments need a bank note')
call('large payment without', 'POST', '/api/finance/ap_payments', {'supplier': SUP, 'amount': 1500}, expect=400)
r = call('with the note', 'POST', '/api/finance/ap_payments', {'supplier': SUP, 'amount': 1500, 'x_bank_note': 'B-7'})
ok('note saved', first('ap_payment', f"&f_id={r['id']}").get('x_bank_note') == 'B-7', r)
call('small payment', 'POST', '/api/finance/ap_payments', {'supplier': SUP, 'amount': 10})
off(v)

# ── rule on a custom field of a normal record: a change that does not send the field uses the stored value ──
v = rule('material', 'x_thick >= 2', 'too thin')
m = call('material', 'POST', '/api/e/material', {'code': 'DR-1', 'name': 'plate', 'x_thick': 3})['id']
call('change the name only', 'PUT', f'/api/e/material/{m}', {'name': 'plate 2'})
call('thinner', 'PUT', f'/api/e/material/{m}', {'x_thick': 1}, expect=400)
off(v)

# ── required custom field ──
field('po_line', 'cert', 'Certificate', 'text', required=True)
r = call('line without it', 'POST', '/api/erp/doc/purchase_order', doc(), expect=400)
ok('says which line and field', '1' in msg(r) and 'Certificate' in msg(r), r)
call('with it', 'POST', '/api/erp/doc/purchase_order', doc(lines=[{'material': MAT, 'qty': 10, 'price': 1, 'x_cert': 'C1'}]))

# ── list filters on columns that are not form fields (PostgreSQL does not compare a number or a time with text) ──
ids = lambda q: [x['id'] for x in call('filter ' + q, 'GET', '/api/e/purchase_order?size=100&' + q)['items']]      # noqa: E731
ok('id', ids(f'f_id={p}') == [p] and ids(f'f_id={p}&f_supplier={SUP + 100000}') == [])
ok('created_at', p in ids('f_created_at__from=2000-01-01') and ids('f_created_at__to=2000-01-01 00:00:00'.replace(' ', '%20')) == [])
call('not a number', 'GET', '/api/e/purchase_order?f_id=abc', expect=400)
call('not a time', 'GET', '/api/e/purchase_order?f_created_at__from=soon', expect=400)
print(f'{"FAIL " + str(len(bad)) if bad else "PASS"}: documents, custom fields and rules ({n} checks)')
sys.exit(1 if bad else 0)
