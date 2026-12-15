"""Secret fields: python tests/secret_fields_check.py — offline, in-process, demo data, no network.
    python tests/secret_fields_check.py --db pg        # PostgreSQL: FC_PG=postgresql+psycopg://user:password@host:port (the user must be able to create databases)

A read: password hashes are never returned; credentials in system parameters are ******; data source addresses and options that can hold a
  password are shown in full only to people who may change the data source; list, detail and CSV export alike.
B save: sending the masked value back keeps the stored one; a changed address with ****** in it is refused; a new value replaces the old one.
C filter, sort and search on a field you cannot read are ignored (no guessing of a value by its order).
D the AI assistant and MCP tools: the rows go to a model, so credentials are masked for everyone, and they are not a filter either.
E audit trail: no password, also not in rows an older version wrote; the hash chain still verifies.
F connectivity overview, plant model versions, ERP settings and connection errors carry no password.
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


def refused(fn, *a):
    try:
        fn(*a)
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
wrong = [(e, f) for e, fs in secretfields.EDITOR_ONLY.items() for f in fs if f not in {x.name for x in BY_NAME[e].fields}]
ok('every registered secret field exists', not wrong, wrong)
print('\n' + ('all passed' if not FAILED else f'{len(FAILED)} failed: ' + '; '.join(FAILED)))
sys.exit(1 if FAILED else 0)
