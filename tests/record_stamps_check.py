"""Creator and last editor on every table, hidden dictionary options, sort arrows, operation column of BOM lines.
No server and no model needed:

    python tests/record_stamps_check.py

A sort arrows: bigger, further apart, a hit area each (base.css)
B created_by / updated_by: columns on every business table, written by create / update / copy, not by the caller, not in the audit diff,
  names in the detail, business fields of the same name left to the user, migration v5000 fills old rows from the audit log
C BOM lines: the assigned operation is among the columns of the lines table
D dictionaries: any option (built-in, industry template, added) can be hidden from drop-downs; stored values keep their label
"""
import os
import re
import sys
import tempfile

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix='hm_stamps_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ['MOM_DEMO'] = '1'
os.environ['MOM_DEMO_LANG'] = 'zh'
os.environ['MOM_LANG'] = 'zh'
URL = os.environ.get('CHECK_DB') or 'sqlite:///' + os.path.join(TMP, 'mes.db').replace(os.sep, '/')

import sqlalchemy as sa  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from smartmom import context, db, migrations, seed  # noqa: E402

results = []


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, str(detail)[:300])


def raises(fn, code=400):
    try:
        fn()
    except HTTPException as ex:
        return ex.status_code == code, ex.detail
    return False, 'no error'


db.init(URL)
from smartmom.app import build_app  # noqa: E402
APP = build_app()
seed.run()
from smartmom import audit, crud  # noqa: E402
from smartmom.cfgcenter import api as CAPI  # noqa: E402
from smartmom.cfgcenter import core as CFG  # noqa: E402
from smartmom.impl import packs  # noqa: E402
from smartmom.schema import BY_NAME, ENTITIES, STAMP_BY, TABLES, VALUES, audit_t, spec_json  # noqa: E402

with db.engine.begin() as c:
    ADMIN = {**db.get(c, 'sys_user', username='admin'), 'role_list': ['admin'], 'role': 'admin'}
    for un, nm in (('user_a', '甲'), ('user_b', '乙')):
        if not db.get(c, 'sys_user', username=un):
            db.insert(c, 'sys_user', {'username': un, 'name': nm, 'roles': 'admin', 'active': True}, raw=True)
    UA = {**db.get(c, 'sys_user', username='user_a'), 'role_list': ['admin'], 'role': 'admin'}
    UB = {**db.get(c, 'sys_user', username='user_b'), 'role_list': ['admin'], 'role': 'admin'}
    OP = {**ADMIN, 'username': 'user_op', 'roles': 'operator', 'role_list': ['operator'], 'role': 'operator'}


def rows(_e, *conds, **kw):
    t = TABLES[_e]
    with db.engine.connect() as c:
        return [dict(r) for r in c.execute(sa.select(t).where(*conds, *[t.c[k] == v for k, v in kw.items()]).order_by(t.c.id)).mappings()]


def one(_e, rid):
    return rows(_e, id=rid)[0]


def as_user(u, fn, *a, **k):
    with context.acting(u, 'ui'):
        return fn(*a, **k)


def mk(entity, body, u=None):
    u = u or UA
    return as_user(u, crud.create, entity, body, user=u)['id']


def upd(entity, rid, body, u=None):
    u = u or UB
    return as_user(u, crud.update_, entity, rid, body, user=u)


# ---------- A sort arrows ----------
css = open(os.path.join(ROOT, 'web', 'src', 'design', 'base.css'), encoding='utf-8').read()
ok('A1 caret box 28px high', re.search(r'\.el-table th \.caret-wrapper \{[^}]*height: 28px', css))
ok('A2 carets 6px, up at -2px, down at -2px (8px apart)', all(x in css for x in ('.el-table th .sort-caret { border-width: 6px', '.sort-caret.ascending { top: -2px', '.sort-caret.descending { bottom: -2px')))
ok('A3 each caret has a 22x16 hit area', re.search(r'\.sort-caret::after \{[^}]*width: 22px; height: 16px', css))

# ---------- B creator / last editor ----------
with db.engine.connect() as c:
    insp = sa.inspect(c)
    missing = []
    for e in ENTITIES:
        t = TABLES.get(e.name)
        if t is None or e.name not in sa.inspect(c).get_table_names() and e.name not in insp.get_view_names():
            continue
        have = {x['name'] for x in insp.get_columns(e.name)}
        missing += [f'{e.name}.{k}' for k in STAMP_BY if k not in have]
ok('B1 every business table has created_by and updated_by', not missing, missing[:10])
ok('B2 no drift (migrations.check)', not migrations.check(db.engine), migrations.check(db.engine)[:5])
with db.engine.connect() as c:
    v5 = c.execute(sa.text("SELECT ops FROM schema_migration WHERE rev = '5000'")).scalar()
ok('B21 a new database gets the columns when its tables are made (v5000 adds none, only the fill-in step)', v5 is not None and v5 <= 1, v5)

m1 = mk('material', {'code': 'STAMP-M1', 'name': '物料一', 'unit': 'pcs', 'mtype': 'raw'})
r = one('material', m1)
ok('B3 create: created_by = updated_by = the account', r['created_by'] == 'user_a' and r['updated_by'] == 'user_a', (r['created_by'], r['updated_by']))
upd('material', m1, {'name': '物料一改'})
r = one('material', m1)
ok('B4 update: updated_by = who changed it, created_by unchanged', r['created_by'] == 'user_a' and r['updated_by'] == 'user_b', (r['created_by'], r['updated_by']))
m2 = mk('material', {'code': 'STAMP-M2', 'name': '物料二', 'unit': 'pcs', 'mtype': 'raw', 'created_by': 'hacker', 'updated_by': 'hacker'})
r = one('material', m2)
ok('B5 values sent by the client are ignored', r['created_by'] == 'user_a' and r['updated_by'] == 'user_a', (r['created_by'], r['updated_by']))
with db.engine.begin() as c:
    m3 = db.insert(c, 'material', {'code': 'STAMP-M3', 'name': '后台', 'unit': 'pcs'}, raw=True)
r = one('material', m3)
ok('B6 background write (nobody acting) = system', r['created_by'] == 'system' and r['updated_by'] == 'system', (r['created_by'], r['updated_by']))
with context.acting(UB, 'ui'), db.engine.begin() as c:
    src = db.get(c, 'material', m1)
    m4 = db.insert(c, 'material', {**{k: v for k, v in src.items() if k not in ('id', 'created_at', 'updated_at')}, 'code': 'STAMP-M4'}, raw=True)
    db.update(c, 'material', m1, {'created_by': 'someone', 'name': '物料一'}, raw=True)
r4, r1 = one('material', m4), one('material', m1)
ok('B7 a copied row (raw, whole row) gets the copier, not the source creator', r4['created_by'] == 'user_b' and r4['updated_by'] == 'user_b', (r4['created_by'], r4['updated_by']))
ok('B8 an update never changes the creator', r1['created_by'] == 'user_a' and r1['updated_by'] == 'user_b', (r1['created_by'], r1['updated_by']))

at = audit_t
with db.engine.connect() as c:
    al = [dict(x) for x in c.execute(sa.select(at).where((at.c.entity == 'material') & (at.c.entity_id == m1)).order_by(at.c.id)).mappings()]
ok('B9 audit diffs leave the stamp columns out', al and all(not set(STAMP_BY) & set((x.get('diff') or {}).keys()) for x in al), [x.get('diff') for x in al][:3])
n0 = len(al)
upd('material', m1, {'name': '物料一'}, u=UA)        # same name, only updated_by would change
with db.engine.connect() as c:
    n1 = c.execute(sa.select(sa.func.count()).select_from(at).where((at.c.entity == 'material') & (at.c.entity_id == m1))).scalar()
ok('B10 a save that changes nothing writes no audit entry', n1 == n0, (n0, n1))

d = as_user(UA, crud.get_, 'material', m1, user=UA)['item']
ok('B11 detail: names of creator / last editor', d.get('created_by__label') == '甲' and d.get('updated_by__label') == '甲', (d.get('created_by__label'), d.get('updated_by__label')))
d3 = as_user(UA, crud.get_, 'material', m3, user=UA)['item']
ok('B12 system shown as 系统', d3.get('created_by__label') == '系统', d3.get('created_by__label'))
with db.engine.connect() as c:
    lst = crud.attach_labels(c, 'material', [one('material', m1)])
ok('B13 list rows get the names as well (attach_labels)', lst[0].get('created_by__label') == '甲', lst[0].get('created_by__label'))

own = [e.name for e in ENTITIES if any(f.name == 'created_by' for f in e.fields)]
if 'downtime_plan' in own:
    eq = rows('equipment')[0]['id']
    body = {'equipment': eq, 'start': '2026-12-22 08:00:00', 'end': '2026-12-22 09:00:00', 'reason': 'STAMP'}
    d1 = mk('downtime_plan', {**body, 'created_by': '张师傅'})
    d2 = mk('downtime_plan', body)
    ok('B14 business field created_by (registrant): typed value kept, empty filled with the account',
       one('downtime_plan', d1)['created_by'] == '张师傅' and one('downtime_plan', d2)['created_by'] == 'user_a',
       (one('downtime_plan', d1)['created_by'], one('downtime_plan', d2)['created_by']))
    upd('downtime_plan', d1, {'reason': 'STAMP 改'})
    ok('B15 ... and an update leaves it alone', one('downtime_plan', d1)['created_by'] == '张师傅', one('downtime_plan', d1)['created_by'])
else:
    ok('B14 (no downtime_plan here)', True)

# migration v5000 on an old database: columns already there here, so empty them, drop the run record and run it again
with db.engine.begin() as c:
    for rid in (m1, m2, m3):
        c.execute(sa.text('UPDATE material SET created_by = NULL, updated_by = NULL WHERE id = :i'), {'i': rid})
    c.execute(sa.text("DELETE FROM schema_migration WHERE rev = '5000'"))
rep = migrations.upgrade(db.engine)
ran = [x for x in rep if x['rev'] == '5000']
r1, r2, r3 = one('material', m1), one('material', m2), one('material', m3)
ok('B16 v5000 runs again on an old database', ran and ran[0]['status'] == 'done', ran)
ok('B17 old rows filled from the audit log: first create / latest change', (r1['created_by'], r1['updated_by']) == ('user_a', 'user_b') and r2['created_by'] == 'user_a',
   [(r1['created_by'], r1['updated_by']), (r2['created_by'], r2['updated_by'])])
ok('B18 rows the audit log does not know stay empty', r3['created_by'] is None and r3['updated_by'] is None, (r3['created_by'], r3['updated_by']))
with db.engine.begin() as c:
    c.execute(sa.text("DELETE FROM schema_migration WHERE rev = '5000'"))
    c.execute(sa.text("UPDATE material SET updated_by = 'kept' WHERE id = :i"), {'i': m2})
migrations.upgrade(db.engine)
ok('B19 running it again only fills empty values', one('material', m2)['updated_by'] == 'kept', one('material', m2)['updated_by'])
ok('B20 no drift after the re-run', not migrations.check(db.engine), migrations.check(db.engine)[:5])

# ---------- C BOM line operation ----------
ml = BY_NAME['mbom_line']
cols = [f.name for f in ml.fields if f.list is not False and f.t not in ('text', 'json') and f.name != 'mbom'][:10]
ok('C1 the lines table (first 10 list columns) shows the assigned operation', 'process' in cols, cols)
ok('C2 BOM line keeps every field', {'seq', 'component', 'qty', 'per_qty', 'unit', 'loss_pct', 'supply', 'backflush_at', 'process', 'sub_plan', 'valid_from', 'valid_to', 'phantom'}
   <= {f.name for f in ml.fields})

# ---------- D dictionaries: shown / hidden ----------
P = 'supplier.strategy'
f = next(x for x in BY_NAME['supplier'].fields if x.name == 'strategy')


def show(path, key, on, u=None):
    return CAPI.dict_show({'path': path, 'key': key, 'show': on}, user=u or ADMIN)


def opts(path):
    with db.engine.connect() as c:
        return {o['raw']: o for o in next(d for d in CFG.dictionaries(c) if d['path'] == path)['options']}


def meta_f(ent, fn):
    return next(x for x in next(e for e in spec_json() if e['name'] == ent)['fields'] if x['name'] == fn)


label0 = f.enum.get('potential')
s1 = mk('supplier', {'code': 'STAMP-S1', 'name': '供应商一', 'strategy': 'potential'})
as_user(ADMIN, show, P, 'potential', False)
ok('D1 hide a built-in option: listed in the field hide, label kept', 'potential' in (f.hide or []) and f.enum.get('potential') == label0, (f.hide, f.enum.get('potential')))
ok('D2 /api/meta carries hide', 'potential' in (meta_f('supplier', 'strategy').get('hide') or []), meta_f('supplier', 'strategy').get('hide'))
o = opts(P)
ok('D3 dictionary page: hidden, still built-in', o['potential']['shown'] is False and o['potential']['source'] == 'builtin' and o['strategic']['shown'] is True,
   {k: (v['shown'], v['source']) for k, v in o.items()})
ok('D4 a record with the hidden value still reads it', one('supplier', s1)['strategy'] == 'potential')
packs.refresh_enums()
ok('D5 still hidden after the option refresh (every 5 s before /api/meta)', 'potential' in (f.hide or []), f.hide)
as_user(ADMIN, show, P, 'potential', True)
ok('D6 show it again', not f.hide and opts(P)['potential']['shown'] is True, f.hide)
keys = list(f.enum)
for k in keys[:-1]:
    as_user(ADMIN, show, P, k, False)
okk, det = raises(lambda: as_user(ADMIN, show, P, keys[-1], False))
ok('D7 the last option that can be chosen cannot be hidden', okk, det)
for k in keys:
    as_user(ADMIN, show, P, k, True)
ok('D8 all back', not f.hide)
ro_e, ro_f = next((e, x) for e in ENTITIES if not e.internal for x in e.fields if x.t == 'enum' and x.ro and x.enum)
okk, det = raises(lambda: as_user(ADMIN, show, f'{ro_e.name}.{ro_f.name}', next(iter(ro_f.enum)), False))
ok('D9 system-maintained option fields (read-only status) cannot be hidden', okk, (ro_e.name, ro_f.name, det))
okk, det = raises(lambda: as_user(OP, show, P, 'potential', False, OP), 403)
ok('D10 needs the right to edit dictionary items', okk, det)
okk, det = raises(lambda: as_user(ADMIN, show, P, 'nope', False), 404)
ok('D11 unknown option', okk, det)

# options added in the dictionary: switching off keeps the label (old records still show it)
as_user(ADMIN, crud.create, 'dict_item', {'path': P, 'key': 'extra_x', 'label': '自加档', 'active': True}, user=ADMIN)
ok('D12 added option appears', f.enum.get('extra_x') == '自加档' and opts(P)['extra_x']['source'] == 'dict')
as_user(ADMIN, show, P, 'extra_x', False)
ok('D13 added option switched off: label kept, hidden', f.enum.get('extra_x') == '自加档' and 'extra_x' in (f.hide or []) and opts(P)['extra_x']['shown'] is False, (f.enum.get('extra_x'), f.hide))
as_user(ADMIN, show, P, 'extra_x', True)
ok('D14 and on again', 'extra_x' not in (f.hide or []) and opts(P)['extra_x']['shown'] is True)

# open lists (typed values with suggestions)
VP = next((p for p, vs in VALUES.items() if vs and p.split('.')[0] in BY_NAME and not BY_NAME[p.split('.')[0]].internal
           and any(x.name == p.split('.')[1] and x.pick == 'values' and not x.ro for x in BY_NAME[p.split('.')[0]].fields)), None)
v0 = VALUES[VP][0]


def vals():
    with db.engine.connect() as c:
        return [x['value'] for x in crud._value_options(c, VP, ADMIN)]


ok('D15 open list: built-in value suggested', v0 in vals(), (VP, v0))
as_user(ADMIN, show, VP, v0, False)
ok('D16 open list: hidden value not suggested any more', v0 not in vals() and opts(VP)[v0]['shown'] is False, vals()[:5])
as_user(ADMIN, show, VP, v0, True)
ok('D17 open list: shown again', v0 in vals() and opts(VP)[v0]['shown'] is True)

web = open(os.path.join(ROOT, 'web', 'src', 'pages', 'EntityPage.vue'), encoding='utf-8').read()
ok('D18 list filter, form and batch edit use enumOpts', web.count('enumOpts(') >= 3 and 'ent-stamp' in web)
ok('D19 document pages (ErpField) and option pickers too',
   'enumOpts(' in open(os.path.join(ROOT, 'web', 'src', 'erp', 'ErpField.vue'), encoding='utf-8').read()
   and 'enumOpts(' in open(os.path.join(ROOT, 'web', 'src', 'components', 'PickSelect.vue'), encoding='utf-8').read())

failed = [n for n, c in results if not c]
print(f'{len(results) - len(failed)}/{len(results)}', 'ALL PASS' if not failed else f'FAILED: {failed}')
sys.exit(1 if failed else 0)
