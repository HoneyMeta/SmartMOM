"""Manufacturing BOM -> the copy MRP, picking and assembly orders read (table bom). No server, no LLM needed.

    python tests/bom_sync_check.py

A deleting a line of an active BOM updates the copy (all lines gone: the BOM can be deleted)   B changing the header base quantity updates the copy
C only versions for production write the copy (cost / planning / repair versions do not)       D assembly orders divide the usage by the base quantity
E base quantity of a line: usage = quantity / line base / header base; copy, compare, every decimal shown
F upgrade v0891: existing lines get base 1, leftovers of lines deleted before are removed from the copy
"""
import os
import sys
import tempfile

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix='mom_bomsync_')
os.environ['MOM_DATA'] = TMP
os.environ['MOM_DEMO'] = '1'
os.environ['MOM_DEMO_LANG'] = 'zh'
os.environ['MOM_LANG'] = 'zh'
URL = 'sqlite:///' + os.path.join(TMP, 'mes.db').replace(os.sep, '/')

import sqlalchemy as sa  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from smartmom import db, migrations, seed  # noqa: E402

results = []


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, str(detail)[:300])


def try_(fn):
    """(result, error text)"""
    try:
        return fn(), ''
    except HTTPException as ex:
        return None, str(ex.detail)


db.init(URL)
from smartmom.app import build_app  # noqa: E402
APP = build_app()
seed.run()
from smartmom import crud  # noqa: E402
from smartmom.schema import BY_NAME, TABLES, spec_json  # noqa: E402

with db.engine.begin() as c:
    ADMIN = {**db.get(c, 'sys_user', username='admin'), 'role_list': ['admin'], 'role': 'admin'}


def rows(_e, *conds, **kw):
    t = TABLES[_e]
    with db.engine.connect() as c:
        return [dict(r) for r in c.execute(sa.select(t).where(*conds, *[t.c[k] == v for k, v in kw.items()]).order_by(t.c.id)).mappings()]


def mk(entity, body):
    return crud.create(entity, body, user=ADMIN)['id']


def act(entity, rid, name, body=None):
    return crud.do_action(entity, rid, name, body or {}, user=ADMIN)


def put(entity, rid, body):
    return crud.update_(entity, rid, body, user=ADMIN)


def delete(entity, rid):
    return crud.delete_(entity, rid, user=ADMIN)


def synced(p):
    return {r['component']: r['qty'] for r in rows('bom', product=p)}


def near(a, b):
    return a is not None and abs(a - b) < 1e-6


mats = [mk('material', {'code': f'BS-C{i}', 'name': f'子件 {i}', 'unit': 'pcs', 'mtype': 'raw'}) for i in range(5)]


def product(tag):
    return mk('material', {'code': f'BS-{tag}', 'name': f'产品 {tag}', 'unit': 'pcs', 'mtype': 'fg'})


def bom(p, qtys, **kw):
    b = mk('mbom', {'product': p, 'version': 'V1', 'base_qty': 1, 'usage': 'prod', **kw})
    return b, [mk('mbom_line', {'mbom': b, 'seq': (i + 1) * 10, 'component': m, 'qty': q}) for i, (m, q) in enumerate(zip(mats, qtys))]


# ---------- A deleting lines ----------
pa = product('A')
ba, la = bom(pa, [1, 2, 3, 4])
act('mbom', ba, 'activate')
ok('A1 activated: 4 lines copied to bom', len(synced(pa)) == 4, synced(pa))
delete('mbom_line', la[0])
ok('A2 one line deleted: 3 rows left in bom, the deleted component is gone', len(synced(pa)) == 3 and mats[0] not in synced(pa), synced(pa))
for x in la[1:]:
    delete('mbom_line', x)
ok('A3 all lines deleted: nothing left in bom', synced(pa) == {}, synced(pa))
_, err = try_(lambda: delete('mbom', ba))
ok('A4 the BOM without lines can be deleted', not err and not rows('mbom', id=ba), err)

# ---------- B base quantity of the header ----------
pb = product('B')
bb, lb = bom(pb, [25, 1], base_qty=100)
act('mbom', bb, 'activate')
ok('B1 usage in bom = line quantity / base quantity', near(synced(pb)[mats[0]], 0.25) and near(synced(pb)[mats[1]], 0.01), synced(pb))
put('mbom', bb, {'base_qty': 1000})
ok('B2 base quantity of an active BOM changed 100 -> 1000: bom follows', near(synced(pb)[mats[0]], 0.025) and near(synced(pb)[mats[1]], 0.001), synced(pb))
_, err = try_(lambda: put('mbom', bb, {'base_qty': 0}))
ok('B3 base quantity 0 is refused, bom unchanged', err and near(synced(pb)[mats[0]], 0.025), (err, synced(pb)))
n_b = {r['id'] for r in rows('bom', product=pb)}
put('mbom', bb, {'lot_min': 5})
ok('B4 other header fields: bom rows are not rewritten', {r['id'] for r in rows('bom', product=pb)} == n_b)

# ---------- C usage of the version ----------
pc = product('C')
bc, _ = bom(pc, [1, 2])
act('mbom', bc, 'activate')
bk, lk = bom(pc, [7], version='C1', usage='cost')
act('mbom', bk, 'activate')
put('mbom_line', lk[0], {'qty': 9})
ok('C1 line of the active cost version changed: the production copy stays', synced(pc) == {mats[0]: 1, mats[1]: 2}, synced(pc))
put('mbom', bk, {'base_qty': 5})
mk('mbom_line', {'mbom': bk, 'seq': 20, 'component': mats[3], 'qty': 1})
delete('mbom_line', lk[0])
ok('C2 cost version: base quantity changed, line added, line deleted - the production copy stays', synced(pc) == {mats[0]: 1, mats[1]: 2}, synced(pc))

# ---------- D assembly orders ----------
pd_ = product('D')
bom(pd_, [25, 3], base_qty=100)                   # draft version: nothing in bom, the order reads the BOM lines themselves
WH = rows('warehouse', enabled=True)[0]['id'] if 'enabled' in TABLES['warehouse'].c and rows('warehouse', enabled=True) else rows('warehouse')[0]['id']
DT = next(iter(next(f for f in BY_NAME['wm_assembly'].fields if f.name == 'doc_type').enum))
asm = mk('wm_assembly', {'doc_type': DT, 'direction': 'assemble', 'doc_date': '2026-12-01', 'warehouse': WH, 'product': pd_, 'product_qty': 10})
act('wm_assembly', asm, 'from_bom')
al = {r['material']: (r['unit_qty'], r['qty']) for r in rows('wm_assembly_line', doc=asm)}
ok('D1 assembly order for 10 pcs, BOM of 25 and 3 per 100 pcs: 0.25 / 0.03 each, 2.5 / 0.3 in total',
   near(al[mats[0]][0], 0.25) and near(al[mats[0]][1], 2.5) and near(al[mats[1]][0], 0.03) and near(al[mats[1]][1], 0.3), al)

# ---------- E base quantity of a line ----------
pe = product('E')
be = mk('mbom', {'product': pe, 'version': 'V1', 'base_qty': 1, 'usage': 'prod'})
le = [mk('mbom_line', {'mbom': be, 'seq': (i + 1) * 10, 'component': m, **ln})
      for i, (m, ln) in enumerate(zip(mats, [{'qty': 25.63, 'per_qty': 1000}, {'qty': 1}, {'qty': 1, 'per_qty': 48}, {'qty': 2, 'per_qty': 480}]))]
act('mbom', be, 'activate')
s = synced(pe)
ok('E1 usage = quantity / line base: 25.63/1000, 1/1, 1/48, 2/480', near(s[mats[0]], 0.02563) and s[mats[1]] == 1 and near(s[mats[2]], 1 / 48)
   and near(s[mats[3]], 2 / 480), s)
ok('E2 a line without a base is stored with base 1', rows('mbom_line', id=le[1])[0]['per_qty'] == 1)
put('mbom_line', le[2], {'per_qty': 50})
ok('E3 base of a line of an active BOM changed: bom follows', near(synced(pe)[mats[2]], 1 / 50), synced(pe))
put('mbom_line', le[2], {'per_qty': None})
ok('E4 base emptied = 1', rows('mbom_line', id=le[2])[0]['per_qty'] == 1 and synced(pe)[mats[2]] == 1)
_, err = try_(lambda: put('mbom_line', le[2], {'per_qty': 0}))
ok('E5 base 0 is refused, the stored value stays', err and rows('mbom_line', id=le[2])[0]['per_qty'] == 1 and synced(pe)[mats[2]] == 1, err)
put('mbom', be, {'base_qty': 10})
ok('E6 header base quantity changed: usage = quantity / line base / header base', near(synced(pe)[mats[0]], 0.002563) and near(synced(pe)[mats[1]], 0.1), synced(pe))
v2 = act('mbom', be, 'copy')['id']
l2 = rows('mbom_line', mbom=v2)
ok('E7 copy as a new version keeps the line bases', l2[0]['per_qty'] == 1000 and l2[3]['per_qty'] == 480, [x['per_qty'] for x in l2])
put('mbom_line', l2[0]['id'], {'per_qty': 100})
cmp_ = act('mbom', v2, 'compare', {'other': be})['compare']
ok('E8 version compare: a changed base alone counts as a change', cmp_['summary']['changed'] == 1
   and [x['changes'] for x in cmp_['rows'] if x['changes']] == [['per_qty']], cmp_['summary'])
META = {e['name']: {f['name']: f for f in e['fields']} for e in spec_json()}
ok('E9 usage and base show every decimal they have (/api/meta dec = 0)', META['mbom_line']['qty'].get('dec') == 0 and META['mbom_line']['per_qty'].get('dec') == 0
   and META['bom']['qty'].get('dec') == 0 and 'dec' not in META['mbom_line']['loss_pct'])

# ---------- F upgrade v0891 ----------
pf = product('F')
bf, lf = bom(pf, [1, 2, 3])
act('mbom', bf, 'activate')
with db.engine.begin() as c:
    L, B = TABLES['mbom_line'], TABLES['bom']
    c.execute(L.delete().where(L.c.id == lf[0]))                                        # a line deleted the old way, without updating bom
    c.execute(L.update().where(L.c.mbom == bf).values(per_qty=None))                    # lines from before the column existed
    c.execute(B.update().where((B.c.product == pf) & (B.c.component == mats[2])).values(component=mats[4]))   # row of line 30 changed by hand in "BOM"
    c.execute(B.insert().values(product=pf, component=mats[3], qty=5))                  # row written by hand or by an ERP, not from any version
n0 = len(rows('bom', TABLES['bom'].c.product != pf))
import importlib  # noqa: E402
M = importlib.import_module('smartmom.migrations.v0891_mbom_line_base')
for i in (1, 2):
    with db.engine.begin() as c:
        M.up(migrations.Op(c))
    left = set(synced(pf))
    ok(f'F{i} upgrade, run {i}: the leftover row is removed, the changed and the hand-written rows stay, base = 1',
       left == {mats[1], mats[3], mats[4]} and all(x['per_qty'] == 1 for x in rows('mbom_line', mbom=bf)), left)
ok('F3 bom rows of other products unchanged', len(rows('bom', TABLES['bom'].c.product != pf)) == n0, n0)

ok('G structure after the migrations matches schema.py', migrations.check(db.engine) == [], migrations.check(db.engine)[:3])

n_ok = sum(1 for _, x in results if x)
print(f'\n{n_ok}/{len(results)} passed')
sys.exit(0 if n_ok == len(results) else 1)
