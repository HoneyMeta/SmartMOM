"""2.0.12 check: the route step form offers every operation again. The 2.0.11 cascade route > operation goes through the route steps
(route_step.route.process), so on the route step form itself the operation list showed only the operations the route already had and a new
one could not be added. A cascade through a link table no longer applies on that table's own form; every other cascade still filters.
No server, no model.

    python tests/fix212_check.py

A the route step form      B the other route > operation forms      C the other cascades      D no cascade goes through the form's own table
"""
import os
import sys
import tempfile

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix='hm_fix212_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ['MOM_DEMO'] = '1'
os.environ['MOM_DEMO_LANG'] = 'zh'
os.environ['MOM_LANG'] = 'zh'
URL = 'sqlite:///' + os.path.join(TMP, 'mes.db').replace(os.sep, '/')

import sqlalchemy as sa  # noqa: E402

from smartmom import db, seed  # noqa: E402

results = []


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, str(detail)[:300])


db.init(URL)
from smartmom.app import build_app  # noqa: E402
APP = build_app()
seed.run()
from smartmom import crud  # noqa: E402
from smartmom import schema as S  # noqa: E402
from smartmom.schema import BY_NAME, TABLES  # noqa: E402

with db.engine.begin() as c:
    ADMIN = {**db.get(c, 'sys_user', username='admin'), 'role_list': ['admin'], 'role': 'admin'}

VIA = 'route_step.route.process'


def fld(path):
    e, f = path.split('.')
    return next((x for x in BY_NAME[e].fields if x.name == f), None) if e in BY_NAME else None


def by(path):
    return (fld(path).by or []) if fld(path) else None


def ids(entity, **params):
    q, _, _ = crud.build_query(entity, params, ADMIN)
    with db.engine.connect() as c:
        return {r.id for r in c.execute(q)}


def form_list(path, row):
    """What the form's drop-down lists (web cascade.ts refFilter + RefSelect): the nearest parent with a value filters the list;
    when nothing is linked to it, all records."""
    f = fld(path)
    params = {}
    for p, col in f.by or []:
        if row.get(p) not in (None, ''):
            params = {'via': f'{col}:{row[p]}'} if '.' in col else {'f_' + col: row[p]}
            break
    got = ids(f.ref, **params)
    return got if got or not params else ids(f.ref)


with db.engine.connect() as c:
    all_procs = {r['id'] for r in db.rows(c, 'process')}
    st = TABLES['route_step']
    steps = {}
    for r, p in c.execute(sa.select(st.c.route, st.c.process).where(st.c.route.isnot(None) & st.c.process.isnot(None))):
        steps.setdefault(r, set()).add(p)
rt = max((r for r in steps if steps[r] < all_procs), key=lambda r: len(steps[r]), default=None)
procs = steps.get(rt, set())
missing = sorted(all_procs - procs)

# A: the route step form
ok('A1 the route step operation does not follow the route (no cascade on the route\'s own step form)', by('route_step.process') == [], by('route_step.process'))
meta = {x['name']: x for x in next(e for e in S.spec_json() if e['name'] == 'route_step')['fields']}
ok('A2 /api/meta carries no cascade for it', not meta['process'].get('by'), meta['process'].get('by'))
got = form_list('route_step.process', {'route': rt})
ok('A3 with a route chosen, the operation list offers every operation, also those the route does not have yet',
   rt and missing and got == all_procs, (rt, f'{len(got)} of {len(all_procs)} offered, route has {len(procs)}'))
rid = crud.create('route_step', {'route': rt, 'seq': 990, 'process': missing[0]}, user=ADMIN)['id'] if rt and missing else None
with db.engine.begin() as c:
    r = db.get(c, 'route_step', rid) if rid else None
ok('A4 a step with a new operation is saved on the route', r and r['route'] == rt and r['process'] == missing[0])

# B: the forms that attach data to a route's steps still list only the operations of the chosen route
ROUTE_OPS = sorted(e.name for e in S.ENTITIES if e.name != 'route_step' and any(f.t == 'ref' and f.ref == 'route' for f in e.fields)
                   and any(f.name == 'process' and f.t == 'ref' and f.ref == 'process' for f in e.fields))
ok('B1 parameter packs, operation posts / tools / materials keep route > operation', len(ROUTE_OPS) >= 5 and 'param_pack' in ROUTE_OPS
   and all(by(f'{n}.process') == [['route', VIA]] for n in ROUTE_OPS), {n: by(f'{n}.process') for n in ROUTE_OPS})
with db.engine.connect() as c:
    procs2 = {p for (p,) in c.execute(sa.select(st.c.process).where((st.c.route == rt) & st.c.process.isnot(None)))}
got = {n: form_list(f'{n}.process', {'route': rt}) for n in ROUTE_OPS}
ok('B2 and still list only the operations of the chosen route', procs2 and all(v == procs2 for v in got.values()) and procs2 < all_procs,
   {n: len(v) for n, v in got.items()})

# C: the other cascades are unchanged
ok('C1 bins follow the storage area, then the warehouse', by('wm_pick.sug_loc') == [['sug_area', 'area'], ['warehouse', 'warehouse']])
ok('C2 plant > workshop > line > equipment', by('workstation.equipment') == [['line', 'line'], ['work_center', 'work_center'], ['workshop', 'workshop']]
   and by('team.workshop') == [['plant', 'plant']])
ok('C3 a route follows the product', by('work_order.route') == [['product', 'product']] and by('bp_op_mat.route') == [['product', 'product']])
with db.engine.connect() as c:
    lt = TABLES['location']
    per = {}
    for i, w in c.execute(sa.select(lt.c.id, lt.c.warehouse).where(lt.c.warehouse.isnot(None))):
        per.setdefault(w, set()).add(i)
    all_locs = {i for (i,) in c.execute(sa.select(lt.c.id))}
w1 = next((w for w, s in per.items() if s < all_locs), None)
got = form_list('wm_pick.sug_loc', {'warehouse': w1})
ok('C4 a bin list still follows the chosen warehouse', w1 and got == per[w1], (w1, len(got), len(all_locs)))
n_ref = sum(1 for e in S.ENTITIES for f in e.fields if f.t == 'ref' and f.by)
ok('C5 the other cascaded reference fields are all still there', n_ref >= 140, n_ref)

# D: the rule behind the fix
own = [f'{e.name}.{f.name}' for e in S.ENTITIES for f in e.fields for _p, col in (f.by or []) if '.' in str(col) and str(col).split('.')[0] == e.name]
ok('D1 no cascade goes through the table of the form it is on', not own, own)
links = sorted({h[2] for h in S.HIER if '.' in h[2]})
ok('D2 HIER still has the route > operation link (used by the other forms)', VIA in links, links)

n = sum(1 for _, x in results if x)
print(f'\n{n}/{len(results)} passed')
sys.exit(0 if n == len(results) else 1)
