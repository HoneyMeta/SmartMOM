"""Secret fields: python tests/secret_fields_check.py — offline, in-process, demo data, no network.
    python tests/secret_fields_check.py --db pg        # PostgreSQL: FC_PG=postgresql+psycopg://user:password@host:port (the user must be able to create databases)

A read: password hashes are never returned; credentials in system parameters are ******; data source addresses and options that can hold a
  password are shown in full only to people who may change the data source; list, detail and CSV export alike.
B save: sending the masked value back keeps the stored one; a changed address with ****** in it is refused; a new value replaces the old one.
C filter, sort and search on a field you cannot read are ignored (no guessing of a value by its order).
D the AI assistant and MCP tools: the rows go to a model, so credentials are masked for everyone, and they are not a filter either.
E audit trail: no password, also not in rows an older version wrote; the hash chain still verifies.
F connectivity overview, plant model versions, ERP settings and connection errors carry no password.
G connectors, message channels, IoT platforms, subscriptions, certificates, alert webhooks, dashboard links: the same rules; integration messages and
  API call samples carry no password, also rows of an older version; entity events and master-data distribution leave credentials out.
H an account opened for an employee outside demo mode gets a random initial password, shown once.
I declarative steps can not read or write accounts, parameters or connections; andon templates take variable names only.
J furnace heats and parts that already moved are booked even when the book stock is short.
"""
import json
import os
import sys
import tempfile

sys.stdout.reconfigure(encoding='utf-8')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
for k in ('MOM_DB', 'MES_DB', 'HM_DATA'):
    os.environ.pop(k, None)
os.environ.update({'MOM_DATA': tempfile.mkdtemp(prefix='mom_secret_'), 'MOM_DEMO': '1', 'MOM_DEMO_LANG': 'zh', 'MOM_LANG': 'zh'})
from fastapi import HTTPException  # noqa: E402
from smartmom import audit, auth, context, crud, db, secretfields, seed  # noqa: E402

FAILED = []


def ok(name, cond, detail=''):
    print(('  ok   ' if cond else '  FAIL ') + name + ('' if cond else f'   {str(detail)[:400]}'))
    if not cond:
        FAILED.append(name)


URL_DB = None
if '--db' in sys.argv and sys.argv[sys.argv.index('--db') + 1] == 'pg':
    import sqlalchemy as sa
    base = (os.environ.get('FC_PG') or '').rstrip('/')
    if not base:
        sys.exit('FC_PG=postgresql+psycopg://user:password@host:port is needed')
    eng = sa.create_engine(base + '/postgres', isolation_level='AUTOCOMMIT')
    with eng.connect() as c:
        c.execute(sa.text('DROP DATABASE IF EXISTS smartmom_secret_check'))
        c.execute(sa.text('CREATE DATABASE smartmom_secret_check'))
    URL_DB = base + '/smartmom_secret_check'
db.init(URL_DB)
seed.run()
from smartmom.app import build_app  # noqa: E402
build_app()
ADMIN, OPER = auth.user_by_name('admin'), auth.user_by_name('operator')
S, MASK = 'S3cret-value', secretfields.MASK


class Req:
    def __init__(self, **q):
        self.query_params = q


def read(entity, rid, user):
    with context.acting(user, 'ui'):
        return crud.get_(entity, rid, user=user)['item']


def rows(entity, user, **q):
    with context.acting(user, 'ui'):
        return crud.list_(entity, Req(**q), page=1, size=500, user=user)['items']


def csv_of(entity, user):
    with context.acting(user, 'ui'):
        return crud.export(entity, Req(), user=user).body.decode('utf-8')


def create(entity, body):
    with context.acting(ADMIN, 'ui'):
        return crud.create(entity, body, user=ADMIN)['id']


def update(entity, rid, body):
    with context.acting(ADMIN, 'ui'):
        return crud.update_(entity, rid, body, user=ADMIN)


def refused(fn, *a, **k):
    try:
        fn(*a, **k)
        return False
    except HTTPException as ex:
        return ex.status_code == 400


def raw(entity, rid):
    with db.engine.connect() as c:
        return db.get(c, entity, rid)


URL = f'postgresql://u:{S}@db.local/x'
ds = create('datasource', {'code': 'SECDS', 'name': 'x', 'protocol': 'modbus', 'enabled': False, 'endpoint': URL, 'options': {'table': 't', 'password': S}})
ds2 = create('datasource', {'code': 'SECDS2', 'name': 'x', 'protocol': 'modbus', 'enabled': False, 'endpoint': '10.0.0.5:502'})
with context.acting(ADMIN, 'ui'), db.engine.begin() as c:
    for k, v in (('vf_token', S), ('erp_staging_url', URL), ('plant_note', 'plain')):
        db.set_setting(c, k, v)

print('A read')
r, r2 = read('datasource', ds, OPER), read('datasource', ds2, OPER)
ok('operator: only the password in the address is masked, the options are masked', r['endpoint'] == 'postgresql://u:******@db.local/x' and r['options'] == MASK, r)
ok('operator: an address without a password is shown', r2['endpoint'] == '10.0.0.5:502', r2)
r = read('datasource', ds, ADMIN)
ok('administrator can read and maintain the address', r['endpoint'] == URL and r['options']['password'] == S, r)
for e in ('datasource', 'sys_user', 'setting'):
    t = json.dumps(rows(e, OPER), ensure_ascii=False, default=str) + csv_of(e, OPER)
    ok(f'{e}: no secret in the operator\'s list and CSV export', S not in t and 'password_hash' not in t and 'pbkdf2' not in t)
st = {u['username']: {r['key']: r for r in rows('setting', u)} for u in (OPER, ADMIN)}
ok('system parameters: credentials masked for everyone, the rest readable', all(x['vf_token']['value'] == MASK and x['erp_staging_url']['value'] == 'postgresql://u:******@db.local/x'
   and x['plant_note']['value'] == 'plain' for x in st.values()), {k: st['operator'][k]['value'] for k in ('vf_token', 'erp_staging_url', 'plant_note')})

print('B save')
tok, url = st['admin']['vf_token'], st['admin']['erp_staging_url']
update('setting', tok['id'], {'value': tok['value'], 'remark': 'r'})
update('setting', url['id'], {'value': url['value'], 'remark': 'r'})
ok('sending the masked value back keeps the stored one', raw('setting', tok['id'])['value'] == S and raw('setting', url['id'])['value'] == URL and raw('setting', url['id'])['remark'] == 'r')
ok('a changed address with ****** in it is refused', refused(update, 'setting', url['id'], {'value': 'postgresql://u:******@other/x'})
   and refused(update, 'datasource', ds, {'endpoint': 'postgresql://u:******@other/x'}) and raw('setting', url['id'])['value'] == URL and raw('datasource', ds)['endpoint'] == URL)
update('setting', tok['id'], {'value': 'new-one'})
ok('a new value replaces the old one', raw('setting', tok['id'])['value'] == 'new-one')
update('setting', tok['id'], {'value': S})

print('C filter, sort, search')
n = len(rows('sys_user', OPER))
ids = sorted(r['id'] for r in rows('sys_user', OPER))
ok('password_hash is not a filter', n and len(rows('sys_user', OPER, f_password_hash__from='~')) == n and len(rows('sys_user', ADMIN, f_password_hash='x')) == n)
ok('password_hash does not order the list', [r['id'] for r in rows('sys_user', OPER, sort='password_hash')] == ids and [r['id'] for r in rows('sys_user', OPER, sort='-password_hash')] == ids[::-1])
n = len(rows('datasource', OPER))
ok('a masked field is not a filter for the operator', len(rows('datasource', OPER, f_endpoint__from='~')) == n)
ok('... but still one for people who can read it', len(rows('datasource', ADMIN, f_endpoint='10.0.0.5:502')) == 1)
n = len(rows('setting', ADMIN))
ok('the value of a system parameter is neither a filter nor searched', len(rows('setting', ADMIN, f_value__from='~')) == n and not rows('setting', OPER, q=S))

print('D AI assistant and MCP tools')
from smartmom.services import ai, ai_generic, ai_tools, assistant  # noqa: E402
from smartmom.schema import BY_NAME  # noqa: E402


def sql(q, u):
    with context.acting(u, 'ai'):
        return json.dumps(ai.run_sql(q, user=u), ensure_ascii=False, default=str)


def tool(name, args, u):
    with context.acting(u, 'ui'):
        try:
            return json.dumps(ai_tools.call(name, args, user=u), ensure_ascii=False, default=str)
        except ai_tools.ToolError as ex:
            return 'refused: ' + str(ex)
        except TypeError as ex:
            return 'error: ' + str(ex)


for u in (OPER, ADMIN):
    who = u['username']
    ok(f'SQL: credentials masked for {who}, other columns unchanged', S not in sql('select * from datasource', u) and 'SECDS' in sql("select code, endpoint from datasource where endpoint like '%*%'", u)
       and sql(f"select count(*) from datasource where endpoint like '%{S}%'", u).count('0') == 1, sql('select code, endpoint from datasource', u))
    got = tool('get_record', {'entity': 'datasource', 'id': ds}, u) + tool('query_records', {'entity': 'datasource', 'q': 'SECDS'}, u)
    ok(f'record tools: no credential for {who}', 'SECDS' in got and S not in got, got)
    ok(f'record tools: a secret field is not a filter for {who}', tool('query_records', {'entity': 'datasource', 'filters': {'endpoint': {'like': 'S3'}}}, u).startswith('refused'))
with context.acting(ADMIN, 'ui'):
    ok('the record open on the page goes to the model without credentials', S not in json.dumps(assistant.record_context({'entity': 'datasource', 'id': ds}), ensure_ascii=False, default=str))
    with db.engine.connect() as c:
        d = ai_generic.d_update(c, {'entity': 'datasource', 'id': ds, 'values': {'endpoint': '10.0.0.6:502', 'name': 'z'}})
ok('a draft shows the old address without its password', S not in json.dumps(d, ensure_ascii=False, default=str) and '10.0.0.6:502' in json.dumps(d, default=str), d)
try:
    ai.run_sql('select * from erp_connector', user=None)
    hid = False
except ValueError:
    hid = True
ok('ERP connector and webhook secrets are not open to SQL', hid)

with db.engine.connect() as c:
    step = next((x for x in db.rows(c, 'route_step') if isinstance(x.get('params'), dict) and x['params']), None)
ok('a record with a JSON field can be read', step is None or 'error' not in tool('get_record', {'entity': 'route_step', 'id': step['id']}, ADMIN)[:8], step and step['id'])

print('E audit trail')
qc = auth.user_by_name('qc')['id']
with context.acting(ADMIN, 'ui'):
    crud.do_action('sys_user', qc, 'reset_pw', body={'password': S + '1'}, user=ADMIN)
ok('the new password works', auth.check_pw(S + '1', raw('sys_user', qc)['password_hash']))
with db.engine.connect() as c:
    au = [json.dumps(dict(r), ensure_ascii=False, default=str) for r in c.exec_driver_sql("select * from audit_log where entity in ('datasource', 'setting', 'sys_user')").mappings()]
ok('a password reset is in the audit trail, the password is not', any('reset_pw' in x for x in au) and not any(S in x for x in au), [x[:300] for x in au if S in x][:2])
from smartmom.schema import audit_t  # noqa: E402
with db.engine.begin() as c:          # what 1.5.0 wrote
    c.execute(audit_t.insert().values(time=db.clock_wall(), user='admin', kind='reset_pw', action='reset_pw', entity='sys_user', entity_id=qc, target=f'sys_user:{qc}',
                                      detail={'action': 'x', 'body': {'password': S}}, source='ui'))
    c.execute(audit_t.insert().values(time=db.clock_wall(), user='admin', kind='update', action='update', entity='setting', entity_id=tok['id'], target='setting',
                                      diff={'value': ['', S]}, source='ui'))
    c.execute(audit_t.insert().values(time=db.clock_wall(), user='admin', kind='update', action='update', entity='datasource', entity_id=ds, target='datasource',
                                      diff={'endpoint': [None, URL], 'options': [None, {'password': S}]}, source='ui'))
from smartmom.services import admin  # noqa: E402
with context.acting(ADMIN, 'ui'):
    page = json.dumps(admin.audit_list(Req(), page=1, size=200, user=ADMIN), ensure_ascii=False, default=str)
    out = admin.audit_export(Req(), user=ADMIN).body.decode('utf-8')
ok('rows of an older version: the plain text is not shown or exported any more', 'reset_pw' in page and 'reset_pw' in out and S not in page and S not in out)
ok('... and the hash chain still verifies', audit.verify()['ok'])

print('F other pages')
from smartmom.collector import COLLECTOR  # noqa: E402
from smartmom.erp import integration  # noqa: E402
from smartmom.factory import live, model as fmodel  # noqa: E402
for u in (OPER, ADMIN):
    with context.acting(u, 'ui'), db.engine.connect() as c:
        s1, s2 = (next(x for x in live.collector_status(c) if x['id'] == i) for i in (ds, ds2))
        snap = fmodel.snapshot(c)
    dif = fmodel.diff({**snap, 'datasources': {**snap['datasources'], 'SECDS': {**snap['datasources']['SECDS'], 'endpoint': URL},
                                               'SECDS2': {**snap['datasources']['SECDS2'], 'endpoint': f'mqtt://u:{S}@old'}}}, snap)
    ok(f'connectivity overview: no password in the address, options only for people who can change them ({u["username"]})',
       S not in s1['endpoint'] and s2['endpoint'] == '10.0.0.5:502' and (s1['options'] == {} if u is OPER else s1['options']['password'] == S), [s1, s2])
    ok(f'plant model versions: no password, also against an old snapshot ({u["username"]})', S not in json.dumps([snap['datasources'], dif['datasources']])
       and [x['key'] for x in dif['datasources']['changed']] == ['SECDS2'], dif['datasources'])
with context.acting(ADMIN, 'ui'):
    got = integration.settings_get(user=ADMIN)['erp_staging_url']
    body = {'mode': 'builtin', 'owner': {}, 'postback': {}, 'staging_url': got}
    integration.mode_put(body, user=ADMIN)
    keep = raw('setting', url['id'])['value']
    ok('ERP settings: staging database password masked; saving the page unchanged keeps it', S not in got and keep == URL, [got, keep])
    ok('ERP settings: a changed address with ****** is refused', refused(lambda: integration.mode_put({**body, 'staging_url': 'postgresql://u:******@b/x'}, user=ADMIN)))
    integration.mode_put({**body, 'staging_url': ''}, user=ADMIN)
    ok('ERP settings: the address can be cleared', raw('setting', url['id'])['value'] == '')
COLLECTOR.set_status({'id': ds}, 'x', 'error', detail=f'could not connect to {URL}')
ok('connection error: no password in the detail', S not in str(COLLECTOR.status.detail(ds)) and 'db.local' in str(COLLECTOR.status.detail(ds)), COLLECTOR.status.detail(ds))
from smartmom.impl.reports import DATASETS  # noqa: E402
bad = [(k, f['key']) for k, d in DATASETS.items() for f in d.fields() if f['key'] in secretfields.every(d.entity)]
ok('no secret field among the report fields', not bad, bad)
wrong = [(e, f) for d in (secretfields.EDITOR_ONLY, secretfields.WRITE_ONLY, secretfields.TEXTS) for e, fs in d.items() for f in fs if f not in {x.name for x in BY_NAME[e].fields}]
ok('every registered secret field exists', not wrong, wrong)

print('G connectors, channels, IoT, subscriptions')
HOOK = f'https://oapi.example.com/robot/send?access_token={S}'
conn = create('int_connector', {'code': 'SEC1', 'name': 'x', 'ctype': 'rest', 'config': {'base_url': 'http://127.0.0.1:9', 'auth': 'basic', 'headers': {'X-Key': S}}, 'secret': {'user': 'u', 'password': S}})
chan = create('msg_channel', {'code': 'SECMAIL', 'name': 'x', 'ctype': 'email', 'config': {'host': 'mail.local', 'user': 'u', 'password': S}})
plat = create('iot_platform', {'code': 'SECIOT', 'name': 'x', 'ptype': 'mock', 'username': 'u', 'password': S, 'enabled': False})
alert = create('qms_alert_rule', {'code': 'SECAL', 'name': 'x', 'metric': next(iter(next(f.enum for f in BY_NAME['qms_alert_rule'].fields if f.name == 'metric'))), 'threshold': 1, 'webhook': HOOK})
cert = create('int_cert', {'name': 'SECC', 'pem': 'PRIVATE ' + S})
app_ = create('open_app', {'code': 'SECAPP', 'name': 'x'})
sub = create('open_subscription', {'app': app_, 'events': 'entity.*', 'url': HOOK})
msub = create('mdm_subscription', {'domain': 'material', 'subscriber': 'x', 'stype': 'webhook', 'url': HOOK, 'mode': 'manual'})
view = create('scada_view', {'name': 'SECV'})
with db.engine.begin() as c:
    db.update(c, 'scada_view', view, {'share_token': S}, raw=True)
    db.update(c, 'mdm_subscription', msub, {'secret': S}, raw=True)
    db.update(c, 'open_subscription', sub, {'secret': S}, raw=True)
    db.insert(c, 'int_message', {'job': 'old', 'url': HOOK, 'request': json.dumps({'user': 'u', 'password': S}), 'response': json.dumps({'data': json.dumps({'token': S})})}, raw=True)
    db.insert(c, 'api_call_log', {'app': 'old', 'path': f'/x?token={S}', 'req_sample': f'grant_type=client_credentials&client_secret={S}'}, raw=True)
ALL = {'int_connector': conn, 'msg_channel': chan, 'iot_platform': plat, 'qms_alert_rule': alert, 'int_cert': cert, 'open_subscription': sub, 'mdm_subscription': msub, 'scada_view': view}
for e, i in ALL.items():
    t = json.dumps([read(e, i, OPER), rows(e, OPER)], ensure_ascii=False, default=str) + csv_of(e, OPER)
    ok(f'{e}: no secret in the operator\'s record, list and CSV export', S not in t and str(read(e, i, OPER)['id']) in t, [x for x in (read(e, i, OPER).items()) if S in str(x)])
    ok(f'{e}: no secret for an AI model, whoever asks', S not in sql(f'select * from {e}', ADMIN) and S not in tool('get_record', {'entity': e, 'id': i}, ADMIN) + tool('query_records', {'entity': e, 'limit': 100}, ADMIN))
for e in ('int_message', 'api_call_log'):
    ok(f'{e}: passwords and tokens blanked in the stored text, for everyone', all(S not in json.dumps(rows(e, u), default=str) + csv_of(e, u) and rows(e, u) for u in (OPER, ADMIN)), rows(e, ADMIN)[:1])
r = {e: read(e, i, ADMIN) for e, i in ALL.items()}
ok('write-only credentials: ****** for the administrator too', r['int_connector']['secret'] == r['iot_platform']['password'] == r['int_cert']['pem'] == MASK, r)
ok('what a maintainer has to see is readable', r['int_connector']['config']['base_url'] and r['msg_channel']['config']['host'] == 'mail.local' and r['open_subscription']['secret'] == S
   and r['qms_alert_rule']['webhook'] == HOOK and r['scada_view']['share_token'] == S, r)
ok('a callback address without credentials stays visible', secretfields.shown('url', 'https://erp.local/hook') == 'https://erp.local/hook' and read('open_subscription', sub, OPER)['url'].startswith('https://oapi.example.com/'))
for e in ('int_connector', 'iot_platform', 'int_cert', 'msg_channel', 'qms_alert_rule'):
    before = raw(e, ALL[e])
    update(e, ALL[e], {**{k: v for k, v in r[e].items() if not k.endswith('__label')}, 'name': 'y'})
    after = raw(e, ALL[e])
    ok(f'{e}: saving the form unchanged keeps the credentials', all(after.get(k) == before.get(k) for k in secretfields.every(e) if k in before) and after['name'] == 'y', [before, after])
from smartmom.impl import importer as I  # noqa: E402
I.register(I.Importer(key='sec_iot', label='x', entity='iot_platform', keys=('code',)))
got = I.run('sec_iot', [{'code': 'SECIOT', 'name': 'from file', 'password': MASK}], user=ADMIN)
ok('importing an exported file keeps the credentials', got.get('ok') and raw('iot_platform', plat)['password'] == S and raw('iot_platform', plat)['name'] == 'from file', got)
update('iot_platform', plat, {'password': S + '2'})
ok('a new password replaces the old one', raw('iot_platform', plat)['password'] == S + '2')
n = len(rows('iot_platform', ADMIN))
ok('a write-only field is not a filter, also not for the administrator', len(rows('iot_platform', ADMIN, f_password__from='~')) == n)
from smartmom.wm import params as wmp  # noqa: E402
from smartmom.mdm import dist  # noqa: E402
from smartmom.openplat import apps, integ  # noqa: E402
with context.acting(ADMIN, 'ui'), db.engine.begin() as c:
    db.set_setting(c, 'wm_rcs_token', S)
    one = next(x for x in wmp.describe(c) if x['key'] == 'wm_rcs_token')
    wmp.save(c, {'wm_rcs_token': one['value']}, ADMIN)
    ok('warehouse parameters: callback token masked, kept on save', one['value'] == MASK and db.setting(c, 'wm_rcs_token') == S, one)
    p = dist._payload(c, 'sys_user', db.get(c, 'sys_user', username='admin'), 'manual')
    p2 = dist._payload(c, 'iot_platform', db.get(c, 'iot_platform', plat), 'manual')
    ok('master-data distribution carries no credential', p['data'].get('username') == 'admin' and 'password_hash' not in p['data'] and S not in json.dumps([p, p2], default=str), [p, p2])
    sent = []
    emit, chans = integration.emit, integration._channels
    integration.emit = lambda c, ev, dt, code, data, **kw: sent.append(data)
    integration._channels = lambda c, ev: ['webhook:1']
    try:
        for e, i in (('sys_user', qc), ('setting', tok['id']), ('msg_channel', chan), ('iot_platform', plat), ('datasource', ds)):
            apps.entity_event(c, e, i, 'updated')
    finally:
        integration.emit, integration._channels = emit, chans
    t = json.dumps(sent, ensure_ascii=False, default=str)
    ok('entity events sent to other systems carry no credential', len(sent) == 5 and S not in t and 'pbkdf2' not in t, t)
    db.set_setting(c, 'int_trace_pct', '100')
    integ._trace(c, 'sec-new', None, 'SEC1', 'out', 'POST', HOOK, 500, 1, json.dumps({'username': 'u', 'password': S, 'n': 1}), '{"token": "' + S + '"}')
    m = db.get(c, 'int_message', job='sec-new')
    ok('integration messages are stored without passwords and tokens', m and S not in json.dumps(m, default=str) and '"n": 1' in m['request'], m)
with context.acting(ADMIN, 'ui'), db.engine.connect() as c:
    au = [json.dumps(dict(x), ensure_ascii=False, default=str) for x in c.exec_driver_sql('select * from audit_log').mappings() if x['detail'] is None or '"S3' not in str(x['detail'])]
    own = [x for x in au if any(f'"entity": "{e}"' in x for e in ALL)]
ok('audit trail keeps no credential of these records', len(own) >= len(ALL) and not any(S in x for x in own), [x[:400] for x in own if S in x][:2])

print('H account for an employee')
emp = create('employee', {'code': 'SEC-E1', 'name': 'New person'})
os.environ.pop('MOM_DEMO')
with context.acting(ADMIN, 'ui'):
    res = crud.do_action('employee', emp, 'open_user', body={}, user=ADMIN)
os.environ['MOM_DEMO'] = '1'
u = auth.user_by_name('SEC-E1')
h1 = raw('sys_user', u['id'])['password_hash']
ok('random initial password, returned once', len(res.get('secret') or '') >= 10 and auth.check_pw(res['secret'], h1) and not auth.check_pw('honey123', h1), res)
with db.engine.connect() as c:
    au = [str(dict(x)) for x in c.exec_driver_sql("select * from audit_log where action = 'open_user'").mappings()]
ok('... and not in the audit trail', au and not any((res.get('secret') or 'honey123') in x for x in au), au)

print('I declarative steps and templates')
from smartmom.impl import logic  # noqa: E402


def steps(ops, **v):
    with context.acting(ADMIN, 'ui'), db.engine.begin() as c:
        return logic.run(c, ops, {**logic.base_vars(ADMIN), **v}, ADMIN)


for e in ('sys_user', 'setting', 'int_connector', 'open_app', 'datasource'):
    ok(f'steps can not look up or create: {e}', refused(steps, [{'op': 'find', 'entity': e, 'by': {'id': 1}, 'as': 'x'}]) and refused(steps, [{'op': 'create', 'entity': e, 'values': {'code': 'zz', 'name': 'zz'}}]))
ok('steps can not change an account passed in', refused(steps, [{'op': 'update', 'target': 'rec', 'values': {'roles': 'admin'}}], rec={'id': qc, '__entity': 'sys_user'}) and raw('sys_user', qc)['roles'] != 'admin')
ok('business records still work', steps([{'op': 'find', 'entity': 'employee', 'by': {'code': 'SEC-E1'}, 'as': 'x'}, {'op': 'update', 'target': 'x', 'values': {'name': 'Renamed'}}]) and raw('employee', emp)['name'] == 'Renamed')
from smartmom.mes_ext import andon_route  # noqa: E402
with db.engine.connect() as c:
    a_ = {'code': 'A1', 'atype': 'quality', 'station': 'S1', 'equipment': None, 'description': 'd', 'raised_by': 'x'}
    real = db.rows
    db.rows = lambda c, e, *a, **k: [{'title_tpl': '{atype.__class__.__mro__}', 'body_tpl': '{missing}', 'atypes': ''}] if e == 'andon_tpl' else real(c, e, *a, **k)
    try:
        t1, b1 = andon_route.render(c, a_, 5)
        db.rows = lambda c, e, *a, **k: [{'title_tpl': '{station} {nope}', 'body_tpl': '{minutes}', 'atypes': ''}] if e == 'andon_tpl' else real(c, e, *a, **k)
        t2, b2 = andon_route.render(c, a_, 5)
    finally:
        db.rows = real
ok('andon template: attributes of a value are not reachable, unknown variables stay as written', 'class' not in t1 and t2 == 'S1 {nope}' and b2 == '5', [t1, b1, t2, b2])

print('J movements that already happened')
from smartmom.schema import TABLES  # noqa: E402
from smartmom.services import foundry, warehouse  # noqa: E402


def total(c, m):
    return sum(float(x['qty'] or 0) for x in db.rows(c, 'stock', material=m))


with db.engine.begin() as c:
    mat = db.get(c, 'material', code='CM-PIG')
    b0 = total(c, mat['id'])
try:
    with db.engine.begin() as c:
        foundry.backflush(c, 'H-SEC', (b0 + 100) * 1000 / 0.2)
        b1 = total(c, mat['id'])
    ok('furnace charge larger than the book stock is booked, the heat is not lost', b1 < 0 < b0 + 1, [b0, b1])
except HTTPException as ex:
    ok('furnace charge larger than the book stock is booked, the heat is not lost', False, ex.detail)
try:
    with db.engine.begin() as c:
        pr = db.rows(c, 'material', mtype='fg', limit=1)[0]
        wh = warehouse._wh(c, 'fg')
        c.execute(TABLES['stock'].delete().where(TABLES['stock'].c.material == pr['id']))
        warehouse.on_part_move(c, {'product': pr['id'], 'sn': 'SEC-SN', 'heat': None}, 'shipped', None)
        ok('a part that left the store is booked even without book stock', total(c, pr['id']) == -1, total(c, pr['id']))
except HTTPException as ex:
    ok('a part that left the store is booked even without book stock', False, ex.detail)
with db.engine.begin() as c:
    try:
        warehouse.move(c, 'out', mat['id'], 10 ** 6, db.get(c, 'warehouse', wtype='raw')['id'], who='x', reason='x')
        ok('an issue typed in by hand is still checked against the stock', False)
    except HTTPException:
        ok('an issue typed in by hand is still checked against the stock', True)
print('\n' + ('all passed' if not FAILED else f'{len(FAILED)} failed: ' + '; '.join(FAILED)))
sys.exit(1 if FAILED else 0)
