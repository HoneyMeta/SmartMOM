"""2.0.11 checks: cascading fields - a child field lists only what belongs to the parent chosen in the same form (schema.HIER, F.by),
batches follow the material, the pick task's source document is picked from its type, SLA statuses and alert fields follow their object.
No server, no model.

    python tests/fb411_check.py

A cascades derived from HIER      B /api/e filters (column, through a link table)      C batches of a material in stock
D pick task source document      E SLA statuses / alert rule dataset fields      F the API and stored data are unchanged      G web sources
"""
import os
import re
import sys
import tempfile

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix='hm_fb411_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ['MOM_DEMO'] = '1'
os.environ['MOM_DEMO_LANG'] = 'zh'
os.environ['MOM_LANG'] = 'zh'
URL = 'sqlite:///' + os.path.join(TMP, 'mes.db').replace(os.sep, '/')

from fastapi import HTTPException  # noqa: E402

from smartmom import db, seed  # noqa: E402

results = []


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, str(detail)[:300])


db.init(URL)
from smartmom.app import build_app  # noqa: E402
APP = build_app()
seed.run()
from smartmom import crud, i18n  # noqa: E402
from smartmom import schema as S  # noqa: E402
from smartmom.schema import BY_NAME, TABLES  # noqa: E402

with db.engine.begin() as c:
    ADMIN = {**db.get(c, 'sys_user', username='admin'), 'role_list': ['admin'], 'role': 'admin'}


def fld(path):
    e, f = path.split('.')
    return next((x for x in BY_NAME[e].fields if x.name == f), None) if e in BY_NAME else None


def by(path):
    return (fld(path).by or []) if fld(path) else None


def ids(entity, **params):
    q, _, _ = crud.build_query(entity, params, ADMIN)
    with db.engine.connect() as c:
        return {r.id for r in c.execute(q)}


# A: derived cascades
ok('A1 bins follow the storage area, then the warehouse', by('wm_pick.sug_loc') == [['sug_area', 'area'], ['warehouse', 'warehouse']], by('wm_pick.sug_loc'))
ok('A2 several warehouses on one form pair by prefix', by('stock_txn.wm_to_loc') == [['to_warehouse', 'warehouse']] and by('stock_txn.location') == [['warehouse', 'warehouse']])
ok('A3 a target warehouse is not limited to this document\'s inventory organisation', not by('wm_transfer_req.to_wh') and by('wm_transfer.to_wh') == [['to_org', 'inv_org']])
ok('A4 plant > workshop > line > equipment / workstation', by('team.workshop') == [['plant', 'plant']] and by('team.line') == [['workshop', 'workshop']]
   and by('workstation.equipment') == [['line', 'line'], ['work_center', 'work_center'], ['workshop', 'workshop']], by('workstation.equipment'))
ok('A5 a route follows the product (not other materials on the form)', by('bp_op_mat.route') == [['product', 'product']] and by('work_order.route') == [['product', 'product']])
ok('A6 an operation follows the route through its steps', by('bp_op_tool.process') == [['route', 'route_step.route.process']])
ok('A7 the workstation of a work order operation follows the operation', by('wo_op.workstation') == [['process', 'process']])
n_ref = sum(1 for e in S.ENTITIES for f in e.fields if f.t == 'ref' and f.by)
ok('A8 cascades on every form with such a pair (not only the listed ones)', n_ref >= 140, n_ref)
ok('A9 nothing else follows a field: materials, warehouses without an organisation on the form', not by('wm_pick.material') and not by('material_issue.warehouse'))

# B: filters
with db.engine.connect() as c:
    whs = [r['id'] for r in db.rows(c, 'warehouse')]
    lt = TABLES['location']
    per = {w: {r.id for r in c.execute(lt.select().where(lt.c.warehouse == w))} for w in whs}
    w1 = next((w for w in whs if per[w]), None)
    st = TABLES['route_step']
    rt = next((r for (r,) in c.execute(st.select().with_only_columns(st.c.route).where(st.c.route.isnot(None)).limit(1))), None)
    procs = {p for (p,) in c.execute(st.select().with_only_columns(st.c.process).where(st.c.route == rt))} - {None}
got = ids('location', f_warehouse=w1)
ok('B1 bins of one warehouse', w1 and got == per[w1], (w1, len(got), len(per.get(w1, ()))))
got = ids('process', via=f'route_step.route.process:{rt}')
ok('B2 operations used by one route (through its steps)', rt and procs and got == procs, (rt, sorted(got)[:8], sorted(procs)[:8]))
for bad in ('route_step.route:1', 'nosuch.a.b:1', 'route_step.route.nosuch:1', 'route_step.route.process:x'):
    try:
        ids('process', via=bad)
        ok(f'B3 bad link filter refused: {bad}', False)
    except HTTPException as ex:
        ok(f'B3 bad link filter refused: {bad}', ex.status_code == 400)

# C: batches
with db.engine.begin() as c:
    mid = db.rows(c, 'material', limit=1)[0]['id']
    wa, wb = whs[0], whs[1] if len(whs) > 1 else whs[0]
    for lot, w, q in (('FB411-L1', wa, 5), ('FB411-L2', wb, 3), ('FB411-L0', wa, 0)):
        db.insert(c, 'stock', {'material': mid, 'warehouse': w, 'lot': lot, 'qty': q}, raw=True)
lots = {o['value']: o for o in crud.pick_options('lot', material=mid, user=ADMIN)}
ok('C1 batches of the material in stock, empty ones left out', {'FB411-L1', 'FB411-L2'} <= set(lots) and 'FB411-L0' not in lots and lots['FB411-L1']['sub'] == '5')
lw = {o['value'] for o in crud.pick_options('lot', material=mid, warehouse=wa, user=ADMIN)}
ok('C2 only the chosen warehouse', 'FB411-L1' in lw and ('FB411-L2' not in lw or wa == wb))
ok('C3 no material, no batches', crud.pick_options('lot', user=ADMIN) == [])
nl = [f'{e.name}.{f.name}' for e in S.ENTITIES for f in e.fields if f.pick == 'lot']
ok('C4 batch fields of issues, moves, counts, picks follow the material (2.0.8: receipts too, a new batch is still typed)', len(nl) >= 30 and 'wm_pick.lot' in nl
   and 'receipt_line.lot' in nl and by('wm_pick.lot') == [['material', 'material'], ['warehouse', 'warehouse']], len(nl))

# D: pick task source document
f = fld('wm_pick.src_entity')
ok('D1 source document type: the outbound documents a wave takes', f.t == 'enum' and set(f.enum) == {'delivery_order', 'wm_misc_out', 'os_issue', 'supplier_return'})
ok('D2 its column stays 200 wide (other types written before are kept)', getattr(TABLES['wm_pick'].c.src_entity.type, 'length', None) == 200)
f = fld('wm_pick.src_id')
ok('D3 source document is picked from that type and fills number and customer', f.t == 'int' and f.ref_from == 'src_entity' and f.fills['src_code'] == ['code']
   and f.fills['customer'][0] == 'customer__label')
meta = {x['name']: x for x in next(e for e in S.spec_json() if e['name'] == 'wm_pick')['fields']}
ok('D4 /api/meta carries by / ref_from / fills', meta['src_id'].get('ref_from') == 'src_entity' and meta['sug_loc'].get('by') and meta['lot'].get('pick') == 'lot')
ok('D5 they are not translated', {'by', 'ref_from', 'fills'} <= i18n.META_SKIP)

# E: SLA / alert rules
ok('E1 SLA object picks an object, timed statuses follow it (and its status field)', fld('sla_rule.entity').pick == 'entity'
   and (fld('sla_rule.status_values').pick, fld('sla_rule.status_values').many) == ('status', True) and by('sla_rule.status_values') == [['entity', 'entity'], ['status_field', 'field']])
ok('E2 alert rule dataset, measure and group-by field follow the dataset', fld('alert_rule.dataset').pick == 'dataset' and fld('alert_rule.group_by').pick == 'dsfield'
   and fld('alert_rule.measure').pick == 'dsnum' and by('alert_rule.group_by') == [['dataset', 'dataset']])

# F: API unchanged
with db.engine.begin() as c:
    locs = [r for r in db.rows(c, 'location') if r.get('warehouse')]
    other = next((x for x in locs if x['warehouse'] != locs[0]['warehouse']), locs[0])
rid = crud.create('wm_freeze', {'warehouse': locs[0]['warehouse'], 'location': other['id'], 'reason': 'FB411', 'doc_date': '2026-12-20', 'frz_type': 'quality', 'scope_type': 'lot'}, user=ADMIN)['id']
with db.engine.begin() as c:
    r = db.get(c, 'wm_freeze', rid)
ok('F1 a bin of another warehouse sent through the API is stored as sent (the cascade is a form aid)', r and r['location'] == other['id'])
rid = crud.create('wm_pick', {'material': mid, 'warehouse': wa, 'src_entity': 'wm_rcv_task', 'src_id': 1, 'src_code': 'X1', 'qty_plan': 1}, user=ADMIN)['id']
with db.engine.begin() as c:
    r = db.get(c, 'wm_pick', rid)
ok('F2 a source type outside the list is still stored', r['src_entity'] == 'wm_rcv_task')

# G: web
CJK = re.compile(r'[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]')
W = os.path.join(ROOT, 'web', 'src')
srcs = {p: open(os.path.join(W, p), encoding='utf-8').read() for p in ('components/cascade.ts', 'components/RefSelect.vue', 'components/PickSelect.vue',
                                                                      'pages/EntityPage.vue', 'erp/ErpField.vue', 'pages/ErpDocs.vue')}
ok('G1 no Chinese characters in the changed web sources', not any(CJK.search(t) for t in srcs.values()), [p for p, t in srcs.items() if CJK.search(t)])
rs = srcs['components/RefSelect.vue']
ok('G2 reference lists take the parent filter and fall back to all records when nothing is linked', 'filterQs(props.filter' in rs and 'if (fq && !items.length && !q)' in rs)
ep = srcs['pages/EntityPage.vue']
ok('G3 entity forms: filters, children emptied when they no longer fit, source document picker with fills', ':filter="refFilter(f, form)"' in ep
   and 'async function setField' in ep and 'f.ref_from && form[f.ref_from]' in ep and 'f.fills' in ep)
ok('G4 document pages use the same filters (line fields fall back to the header)', ':filter="refFilter(f, form, head)"' in srcs['erp/ErpField.vue'] and ':head="doc"' in srcs['pages/ErpDocs.vue'])
ps = srcs['components/PickSelect.vue']
ok('G5 batch / status / dataset lists follow their parent', "props.kind === 'lot'" in ps and 'statusOpts' in ps and 'dsOpts' in ps and 'ctx?: Record<string, any>' in ps)

n = sum(1 for _, x in results if x)
print(f'\n{n}/{len(results)} passed')
sys.exit(0 if n == len(results) else 1)
