"""Secret fields: python tests/secret_fields_check.py — offline, in-process, demo data, no network.

A read: credentials are never returned (******), hashes are dropped, configuration that can hold a password is shown only to people who may
  change the record; list, detail and CSV export alike.
B save: sending ****** back keeps the stored value; a new value replaces it.
C filter and sort on such a field are ignored (no guessing of a value by its order).
D AI read-only SQL gives the same people the same masked values.
E report dimensions, master-data distribution and entity events carry no secret field; the audit trail does not keep them.
F opening a sign-in account for an employee outside demo mode: a random initial password, shown once (not honey123).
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
from smartmom import auth, context, crud, db, secretfields, seed  # noqa: E402

FAILED = []


def ok(name, cond, detail=''):
    print(('  ok   ' if cond else '  FAIL ') + name + ('' if cond else f'   {str(detail)[:400]}'))
    if not cond:
        FAILED.append(name)


db.init(None)
seed.run()
from smartmom.app import build_app  # noqa: E402
build_app()
ADMIN, OPER = auth.user_by_name('admin'), auth.user_by_name('operator')


class Req:
    def __init__(self, **q):
        self.query_params = q


def read(entity, rid, user):
    with context.acting(user, 'ui'):
        return crud.get_(entity, rid, user=user)['item']


def rows(entity, user, **q):
    with context.acting(user, 'ui'):
        return crud.list_(entity, Req(**q), page=1, size=200, user=user)['items']


def csv_of(entity, user):
    with context.acting(user, 'ui'):
        return crud.export(entity, Req(), user=user).body.decode('utf-8')


def create(entity, body):
    with context.acting(ADMIN, 'ui'):
        return crud.create(entity, body, user=ADMIN)['id']


def update(entity, rid, body):
    with context.acting(ADMIN, 'ui'):
        return crud.update_(entity, rid, body, user=ADMIN)


def raw(entity, rid):
    with db.engine.connect() as c:
        return db.get(c, entity, rid)


S = 'S3cret-value'
conn = create('int_connector', {'code': 'SEC1', 'name': 'x', 'ctype': 'rest', 'config': {'base_url': 'http://erp.local', 'auth': 'basic'}, 'secret': {'user': 'u', 'password': S}})
chan = create('msg_channel', {'code': 'SECMAIL', 'name': 'x', 'ctype': 'email', 'config': {'host': 'mail.local', 'user': 'u', 'password': S}})
plat = create('iot_platform', {'code': 'SECIOT', 'name': 'x', 'ptype': 'mock', 'username': 'u', 'password': S, 'enabled': False})
ds = create('datasource', {'code': 'SECDS', 'name': 'x', 'protocol': 'modbus', 'endpoint': f'postgresql://u:{S}@db.local/x'})
ds2 = create('datasource', {'code': 'SECDS2', 'name': 'x', 'protocol': 'modbus', 'endpoint': '10.0.0.5:502'})

print('A read')
for who, u in (('administrator', ADMIN), ('operator', OPER)):
    r = read('int_connector', conn, u)
    ok(f'connector credentials masked for the {who}', r['secret'] == secretfields.MASK, r)
    r = read('iot_platform', plat, u)
    ok(f'IoT platform password masked for the {who}', r['password'] == secretfields.MASK and S not in json.dumps(r, default=str), r)
ok('connector and channel configuration readable for people who can change them', read('int_connector', conn, ADMIN)['config']['base_url'] == 'http://erp.local'
   and read('msg_channel', chan, ADMIN)['config']['host'] == 'mail.local')
ok('... and masked for the operator', read('int_connector', conn, OPER)['config'] == secretfields.MASK and read('msg_channel', chan, OPER)['config'] == secretfields.MASK)
ok('address with a password: only the password is masked', read('datasource', ds, OPER)['endpoint'] == 'postgresql://u:******@db.local/x', read('datasource', ds, OPER)['endpoint'])
for e in ('int_connector', 'msg_channel', 'iot_platform', 'datasource', 'sys_user'):
    t = json.dumps(rows(e, OPER), ensure_ascii=False, default=str) + csv_of(e, OPER)
    ok(f'{e}: no secret in list and CSV export', S not in t and 'password_hash' not in t and 'pbkdf2' not in t)

print('B save')
update('int_connector', conn, {'name': 'y', 'secret': secretfields.MASK})
ok('sending the mask back keeps the stored credentials', raw('int_connector', conn)['secret'] == {'user': 'u', 'password': S} and raw('int_connector', conn)['name'] == 'y', raw('int_connector', conn))
update('iot_platform', plat, {'password': 'new-one'})
ok('a new value replaces the old one', raw('iot_platform', plat)['password'] == 'new-one')
update('iot_platform', plat, {'password': S})

with context.acting(ADMIN, 'ui'):
    with db.engine.begin() as c:
        for k in ('iot_mqtt_password', 'wm_rcs_token', 'vf_token'):
            db.set_setting(c, k, S)
        db.set_setting(c, 'plant_note', 'plain')
st = {r['key']: r for r in rows('setting', OPER, size='500')}
sa_ = {r['key']: r for r in rows('setting', ADMIN, size='500')}
ok('system parameters: passwords and tokens masked, the rest readable', all(x[k]['value'] == secretfields.MASK for x in (st, sa_) for k in ('iot_mqtt_password', 'wm_rcs_token', 'vf_token'))
   and st['plant_note']['value'] == 'plain' and S not in csv_of('setting', ADMIN), {k: st[k]['value'] for k in ('vf_token', 'plant_note')})
ok('system parameters: the value is not a filter', len(rows('setting', OPER, size='500', f_value__from='~')) == len(st))
update('setting', sa_['vf_token']['id'], {'value': secretfields.MASK, 'remark': 'r'})
ok('system parameters: sending the mask back keeps the value', raw('setting', sa_['vf_token']['id'])['value'] == S)
from smartmom.wm import params as wmp  # noqa: E402
with db.engine.begin() as c:
    one = next(x for x in wmp.describe(c) if x['key'] == 'wm_rcs_token')
    wmp.save(c, {'wm_rcs_token': one['value']}, ADMIN)
    ok('warehouse parameters: callback token masked, kept on save', one['value'] == secretfields.MASK and db.setting(c, 'wm_rcs_token') == S, one)

print('C filter and sort')
n = len(rows('sys_user', OPER))
ok('password_hash is not a filter', len(rows('sys_user', OPER, f_password_hash__from='~')) == n and len(rows('sys_user', ADMIN, f_password_hash='x')) == n)
n = len(rows('iot_platform', OPER))
ok('a masked field is not a filter', len(rows('iot_platform', OPER, f_password__from='~')) == n)
ok('a masked field does not order the list', [r['id'] for r in rows('iot_platform', OPER, sort='password')] == sorted(r['id'] for r in rows('iot_platform', OPER)))

print('D AI read-only SQL')
from smartmom.services import ai  # noqa: E402


def sql(q, u):
    with context.acting(u, 'ai'):
        return json.dumps(ai.run_sql(q, user=u), ensure_ascii=False, default=str)


ok('operator: credentials masked in SQL', S not in sql('select code, password, token from iot_platform', OPER) and S not in sql('select * from int_connector', OPER)
   and S not in sql('select config from msg_channel', OPER) and S not in sql('select endpoint from datasource', OPER))
ok('administrator: masked as well, because the rows go to the model', S not in sql('select password from iot_platform', ADMIN) and S not in sql('select * from int_connector', ADMIN)
   and S not in sql('select config from msg_channel', ADMIN) and S not in sql('select endpoint from datasource', ADMIN))
from smartmom.services import ai_tools  # noqa: E402
gen = [t for t in ('find_records', 'query_records', 'get_record', 'list_records', 'search_records') if t in ai_tools.TOOLS]


def tool(name, args, u):
    with context.acting(u, 'ui'):
        try:
            return json.dumps(ai_tools.call(name, args, user=u), ensure_ascii=False, default=str)
        except ai_tools.ToolError as ex:
            return 'refused: ' + str(ex)


out = {n: tool(n, {'entity': e, 'id': i, 'q': ''}, ADMIN) for n in gen for e, i in (('int_connector', conn), ('datasource', ds))}
ok('AI record tools: no credential for the administrator either', not any(S in x for x in out.values()), {k: v[:200] for k, v in out.items() if S in v})
ok('other columns unchanged', 'SECIOT' in sql("select code from iot_platform where code = 'SECIOT'", OPER))

print('E reports, distribution, events, audit')
from smartmom.factory import live, model as fmodel  # noqa: E402
for u, name in ((OPER, 'operator'), (ADMIN, 'administrator')):
    with context.acting(u, 'ui'), db.engine.connect() as c:
        st_ = next(x for x in live.collector_status(c) if x['id'] == ds)
        snap = fmodel.snapshot(c)
        dif = fmodel.diff({**snap, 'datasources': {k: {**v, 'endpoint': f'mqtt://u:{S}@old'} for k, v in snap['datasources'].items()}}, snap)
    ok(f'connectivity overview and plant model versions: no password ({name})', S not in json.dumps([st_['endpoint'], snap['datasources'], dif['datasources']], default=str)
       and (S not in json.dumps(st_['options'], default=str) or u is ADMIN), st_)
from smartmom.impl.reports import DATASETS  # noqa: E402
bad = [(k, f['key']) for k, d in DATASETS.items() for f in d.fields() if f['key'] in secretfields.every(d.entity)]
ok('no secret field among the report fields', not bad, bad)
from smartmom.mdm import dist  # noqa: E402
with db.engine.connect() as c:
    p = dist._payload(c, 'sys_user', db.get(c, 'sys_user', username='admin'), 'manual')
    p2 = dist._payload(c, 'iot_platform', db.get(c, 'iot_platform', plat), 'manual')
    au = [json.dumps(dict(r), ensure_ascii=False, default=str) for r in c.exec_driver_sql("select * from audit_log where entity in ('int_connector', 'msg_channel', 'iot_platform', 'datasource', 'setting')").mappings()]
ok('distribution payload without secrets', 'password_hash' not in p['data'] and 'password' not in p2['data'] and p['data'].get('username') == 'admin', p)
with context.acting(ADMIN, 'ui'):
    crud.do_action('sys_user', auth.user_by_name('qc')['id'], 'reset_pw', body={'password': S + '1'}, user=ADMIN)
with db.engine.connect() as c:
    au += [json.dumps(dict(r), ensure_ascii=False, default=str) for r in c.exec_driver_sql("select * from audit_log where action = 'reset_pw'").mappings()]
ok('a password reset is in the audit trail, the password is not', 'reset_pw' in au[-1] and S not in au[-1], au[-1:])
ok('audit trail keeps no secret value', au and not any(S in x for x in au), [x[:200] for x in au if S in x][:2])

print('F account for an employee')
os.environ.pop('MOM_DEMO')
emp = create('employee', {'code': 'SEC-E1', 'name': 'New person'})
with db.engine.begin() as c:
    r = crud.ACTIONS[('employee', 'open_user')](c, db.get(c, 'employee', emp), {}, ADMIN)
    u = db.get(c, 'sys_user', username='sec-e1')
ok('random initial password, returned once', len(r.get('secret') or '') >= 10 and auth.check_pw(r['secret'], u['password_hash']) and not auth.check_pw('honey123', u['password_hash']), r)
print('\n' + ('all passed' if not FAILED else f'{len(FAILED)} failed: ' + '; '.join(FAILED)))
sys.exit(1 if FAILED else 0)
