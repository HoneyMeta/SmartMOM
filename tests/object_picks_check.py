"""2.0.8 checks: the free-text form fields that have a list behind them become drop-downs, and five missing cascades.
No server, no model.

    python tests/object_picks_check.py

A tier 1 people / organisation / object fields      B tier 2 open lists and coded fields      C tier 3 batches follow the material
D tier 4 cascades (header warehouses, line-side warehouses, same inventory org, source document lines)      E names shown for stored keys
F the API and stored data are unchanged      G catalogue entries      H web sources      S skipped fields stay text boxes
"""
import os
import re
import shutil
import sys
import tempfile

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix='hm_objpicks_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ['MOM_DEMO'] = '1'
os.environ['MOM_DEMO_LANG'] = 'zh'
os.environ['MOM_LANG'] = 'zh'
URL = os.environ.get('CHECK_DB') or 'sqlite:///' + os.path.join(TMP, 'mes.db').replace(os.sep, '/')

import json  # noqa: E402

import sqlalchemy as sa  # noqa: E402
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
from smartmom import crud  # noqa: E402
from smartmom import schema as S  # noqa: E402
from smartmom.schema import BY_NAME, TABLES  # noqa: E402

with db.engine.begin() as c:
    ADMIN = {**db.get(c, 'sys_user', username='admin'), 'role_list': ['admin'], 'role': 'admin'}


def fld(path):
    e, f = path.split('.')
    return next((x for x in BY_NAME[e].fields if x.name == f), None) if e in BY_NAME else None


def kind(path):
    f = fld(path)
    return (f.pick, f.many) if f else None


def by(path):
    return (fld(path).by or []) if fld(path) else None


def ids(entity, **params):
    q, _, _ = crud.build_query(entity, params, ADMIN)
    with db.engine.connect() as c:
        return {r.id for r in c.execute(q)}


P, V, VM = ('person', False), ('values', False), ('values', True)
ENT, ENTALL = ('entity', False), ('entity:all', False)
TIER1 = {
    'mes_sample.keeper': P, 'team.leader': P, 'workshop.manager': P, 'sd_region.manager': P, 'sd_team.leader': P, 'sd_org.manager': P, 'mdm_exception.handler': P,
    'wm_misc_in.handover': P, 'wm_misc_out.handover': P, 'wm_transfer.handover': P,
    'contingency_drill.participants': VM, 'special_insp.org': V, 'iot_alert.org': V, 'work_center.cap_unit': V,
    'wm_misc_in.from_unit': V, 'wm_misc_in.to_unit': V, 'wm_misc_out.from_unit': V, 'wm_misc_out.to_unit': V, 'wm_transfer.from_unit': V, 'wm_transfer.to_unit': V,
    'record_class.entity': ENT, 'qms_entry_point.entity': ENT, 'validation_rule.entity': ENT, 'default_matrix.entity': ENT, 'list_view.entity': ENT,
    'mdm_xref.entity': ENT, 'mdm_exception.entity': ENT, 'mdm_merge.entity': ENT, 'mdm_task.entity': ENT, 'open_event_type.entity': ENT, 'int_job.entity': ENT,
    'retention_policy.entity': ENTALL, 'mask_rule.entity': ENTALL, 'print_template.entity': ENTALL,
    'wm_barcode.mtype': ('enum:material.mtype', False), 'wm_cycle_plan.mtype': ('enum:material.mtype', True),
    'wm_count_plan_line.mtype': ('enum:material.mtype', True), 'wm_count.abc': ('enum:material.abc', True),
}
EXTRA = {'wm_count.mtypes': ('enum:material.mtype', True), 'wm_count_plan.mtypes': ('enum:material.mtype', True)}   # same kind of field next to listed ones

TIER2 = {**{p: V for p in (
    'contingency_plan.trigger', 'insp_method.scenario', 'lab_qual.scope', 'sample_type.basis', 'lab_capability.item', 'mgmt_review_action.item',
    'change_type_4m.scenario', 'ppap_level_cfg.scenario', 'nc_program.station_group', 'tooling.station_group', 'cost_rate.station_group', 'changeover.station_group',
    'skill.station_group', 'tag_point.dtype', 'tag_point.protocol', 'tool.ttype', 'equip_struct_line.part_type', 'fault_mode.part_type', 'phm_feature.part_type',
    'phm_model.part_type', 'spare_request.purpose', 'check_item.applies', 'spare_part.applies', 'phm_case.cause', 'phm_prediction.result', 'material_category.scope',
    'box_category.scope', 'tool_category.scope', 'gauge_category.scope', 'partner_category.scope', 'wm_putaway.src_type', 'wm_putaway.diff_reason',
    'wm_pick.diff_reason', 'wm_misc_in.biz', 'wm_misc_out.biz', 'wm_transfer.biz', 'wm_rcv_task.src_entity', 'wm_ship_task.src_entity', 'wm_carry.src_entity',
    'wm_carry.rcs_type', 'wm_point_map.direction', 'sd_price_bom_line.item', 'pu_contact.lang', 'pu_contact.scope', 'bank_account.purpose', 'pu_bank_check.source',
    'pu_onboard_item.item', 'pu_cert.scope', 'pu_doc_type.biz', 'pu_kpi.basis', 'pu_eval_tpl_item.item', 'pu_grade_change_line.item', 'pu_grade_change_line.basis',
    'pu_eval_line.item', 'pl_sim.group', 'plm_mold_issue.cause', 'tool_type.life_unit', 'int_mapping.source', 'msg_channel.provider', 'consent_record.purpose',
    'consent_doc.purpose', 'pfmea_row.effect', 'pfmea_row.cause', 'iot_thing.dtype', 'open_api.group')},
    'change_type_4m.flow': ('flow', False), 'sla_rule.flow': ('flowname', False), 'settle_method.pay_type': ('enum:customer.pay_type', False)}
TIER3 = ['mat_lot.lot', 'mes_sample.lot', 'stock_txn.lot', 'wm_init_line.lot', 'wm_misc_in_line.lot', 'os_receipt_line.lot', 'wm_rcv_task.lot', 'wm_prod_in_line.lot',
         'box.lot', 'pu_asn_line.lot', 'receipt_line.lot']
SKIP = {   # left as text boxes, with the reason
    'iot_category.org': 'written by the external IoT platform sync (eam_ext/iot.py) with the platform\'s own organisation names',
    'iot_group.owner': 'written by the external IoT platform sync with the platform\'s organisation / user',
    'iot_device.location': 'written by the external IoT platform sync; the IoT device page edits it',
    'iot_firmware.ftype': 'platform firmware type codes, written by the sync and sent back to the platform',
}

# A / B / C: the kinds
bad = {p: kind(p) for p, k in TIER1.items() if kind(p) != k}
ok(f'A1 tier 1: {len(TIER1)} people / organisation / object fields are pickers', not bad, bad)
ok('A1b the material type scopes of the count and the count plan too (not listed, same kind)', all(kind(p) == k for p, k in EXTRA.items()), {p: kind(p) for p in EXTRA})
ok('A2 people: names of employees and accounts (the stored value stays the name)', kind('team.leader') == P and fld('team.leader').t == 'str')
ok('A3 material type / ABC scopes store the keys the count compares with material records', fld('wm_count.abc').many and fld('wm_cycle_plan.mtype').many
   and not fld('wm_barcode.mtype').many and set(BY_NAME['material'].fields[[f.name for f in BY_NAME['material'].fields].index('mtype')].enum) >= {'raw', 'fg'})
bad = {p: kind(p) for p, k in TIER2.items() if kind(p) != k}
ok(f'B1 tier 2: {len(TIER2)} classification fields are lists', not bad, bad)
nl = [p for p in TIER3 if kind(p) != ('lot', False)]
ok(f'C1 tier 3: {len(TIER3)} batch fields list the batches of the chosen material (typing a new batch still works)', not nl, nl)
ok('C2 the batch follows the material / warehouse fields under other names', by('mes_sample.lot') == [['product', 'material']]
   and by('box.lot') == [['material', 'material'], ['wm_warehouse', 'warehouse']]
   and by('wm_transfer_line.lot') == [['material', 'material'], ['from_loc', 'location'], ['from_wh', 'warehouse']] and by('receipt_line.lot')[0] == ['material', 'material'])
with db.engine.begin() as c:
    mid = db.insert(c, 'material', {'code': 'OBJ-M1', 'name': 'OBJ material'}, raw=True)
    db.insert(c, 'mat_lot', {'lot': 'OBJ-ML1', 'material': mid}, raw=True)
lots = {o['value'] for o in crud.pick_options('lot', material=mid, user=ADMIN)}
ok('C3 a material without stock offers its batch records', lots == {'OBJ-ML1'}, sorted(lots)[:5])

# B: option lists
opts = crud.pick_options('values', f='contingency_plan.trigger', user=ADMIN)
ok('B2 open list: built-in common values', len(opts) >= 7 and opts[0]['value'] == S.VALUES['contingency_plan.trigger'][0], opts[:2])
opts = {o['value']: o for o in crud.pick_options('values', f='wm_rcv_task.src_entity', user=ADMIN)}
ok('B3 source document types: entity names stored, document names shown', set(S.VALUES['wm_rcv_task.src_entity']) <= set(opts)
   and opts['purchase_receipt']['label'] == BY_NAME['purchase_receipt'].label and opts['purchase_receipt']['sub'] == 'purchase_receipt')
opts = {o['value'] for o in crud.pick_options('values', f='int_mapping.source', user=ADMIN)}
ok('B4 mapping source: business objects (and standard model codes)', {'material', 'customer', 'work_order'} <= opts and 'api_call_log' not in opts, len(opts))
from smartmom.schema_impl import T as IT  # noqa: E402
with db.engine.begin() as c:
    c.execute(IT['approval_flow'].insert().values(code='OBJ-F1', name='OBJ flow one', entity='change_4m', action='create', enabled=True))
fl = crud.pick_options('flow', user=ADMIN)
ok('B5 approval flow: code stored, name shown', any(o['value'] == 'OBJ-F1' and o['label'] == 'OBJ flow one' for o in fl), fl[-2:])
fn = crud.pick_options('flowname', user=ADMIN)
ok('B6 SLA flow: flow names (a part of a name can still be typed)', any(o['value'] == 'OBJ flow one' for o in fn))
ok('B7 station groups list workstation groups and codes', S.VALUE_SRC['skill.station_group'][:3] == ['workstation.group', 'route_step.station_group', 'workstation.code'])
ok('B8 coded values parsed by the system are offered as those codes', S.VALUES['tag_point.dtype'] == ['bool', 'int', 'float', 'string']
   and set(S.VALUES['tag_point.protocol']) == {'mqtt', 'opcua', 'modbus', 'sparkplug', 'http', 'sql'} and 'decimal' in S.VALUES['iot_thing.dtype'])
ok('B9 the outcome written by the system with a number is not offered back', 'phm_prediction.result' in S.VALUES_NOUSED)
f = fld('wm_rcv_task.src_id')
ok('B10 source document picked from its type, fills number and supplier / customer', f.ref_from == 'src_entity' and f.fills['src_code'] == ['code']
   and f.fills['partner'][0] == 'supplier__label' and fld('wm_ship_task.src_id').ref_from == 'src_entity' and fld('wm_carry.src_id').ref_from == 'src_entity')

# D: cascades
ok('D1 transfer lines: bins follow the header warehouses', by('wm_transfer_line.from_loc') == [['from_wh', 'warehouse']] and by('wm_transfer_line.to_loc') == [['to_wh', 'warehouse']])
ok('D2 material list: line-side warehouse lists line-side warehouses only', by('wo_bom.line_wh') == [['=line', 'kind']])
ok('D3 stock transaction: target warehouse in the same inventory org', by('stock_txn.to_warehouse') == [['warehouse', 'same:inv_org']])
ok('D4 receiving task: material from the source document lines', by('wm_rcv_task.material') == [['src_id', 'lines@src_entity']])
ok('D5 freeze warehouse has no parent on the form (skipped)', not by('wm_freeze.warehouse'))
with db.engine.begin() as c:
    plants = [r['id'] for r in db.rows(c, 'plant', limit=2)]
    whs = [r['id'] for r in db.rows(c, 'warehouse', limit=5)]
    if len(plants) < 2:
        plants.append(db.insert(c, 'plant', {'code': 'OBJP2', 'name': 'OBJ plant 2'}, raw=True))
    for w, p in zip(whs, (plants[0], plants[0], plants[1], None, plants[1])):
        db.update(c, 'warehouse', w, {'inv_org': p}, raw=True)
got = ids('warehouse', same=f'inv_org:{whs[0]}')
ok('D6 same=inv_org: warehouses of that warehouse\'s org', {whs[0], whs[1]} <= got and whs[2] not in got, (whs, sorted(got)))
ok('D7 same=: a warehouse without an org does not filter', ids('warehouse', same=f'inv_org:{whs[3]}') == ids('warehouse'))
with db.engine.begin() as c:
    mats = [r['id'] for r in db.rows(c, 'material', limit=4)]
    sup = db.rows(c, 'supplier', limit=1)[0]['id']
    pr = db.insert(c, 'purchase_receipt', {'code': 'OBJ-PR1', 'supplier': sup, 'status': 'draft'}, raw=True)
    for m in mats[:2]:
        db.insert(c, 'receipt_line', {'purchase_receipt': pr, 'material': m, 'qty': 1}, raw=True)
got = ids('material', lines=f'purchase_receipt:{pr}')
ok('D8 lines=: the materials on the document\'s lines', got == set(mats[:2]), (sorted(got), mats[:2]))
for badv in ('nosuch:1', 'purchase_receipt:x', 'purchase_receipt'):
    try:
        ids('material', lines=badv)
        ok(f'D9 bad lines filter refused: {badv}', False)
    except HTTPException as ex:
        ok(f'D9 bad lines filter refused: {badv}', ex.status_code == 400)
for badv in ('nosuch:1', 'inv_org:x'):
    try:
        ids('warehouse', same=badv)
        ok(f'D10 bad same filter refused: {badv}', False)
    except HTTPException as ex:
        ok(f'D10 bad same filter refused: {badv}', ex.status_code == 400)
meta = {x['name']: x for x in next(e for e in S.spec_json() if e['name'] == 'wm_rcv_task')['fields']}
ok('D11 /api/meta carries the new by / ref_from', meta['material'].get('by') == [['src_id', 'lines@src_entity']] and meta['src_id'].get('ref_from') == 'src_entity')

# E: names for stored keys
with db.engine.connect() as c:
    rows = crud.attach_labels(c, 'wm_count', [{'id': 1, 'abc': 'A,C'}])
    lab_abc = rows[0].get('abc__label')
    rows = crud.attach_labels(c, 'wm_rcv_task', [{'id': 1, 'src_entity': 'purchase_receipt'}, {'id': 2, 'src_entity': 'other text'}])
    lab_src = (rows[0].get('src_entity__label'), rows[1].get('src_entity__label'))
    rows = crud.attach_labels(c, 'change_type_4m', [{'id': 1, 'flow': 'OBJ-F1'}])
    lab_flow = rows[0].get('flow__label')
    rows = crud.attach_labels(c, 'retention_policy', [{'id': 1, 'entity': 'api_call_log'}])
    lab_ent = rows[0].get('entity__label')
abc = BY_NAME['material'].fields[[f.name for f in BY_NAME['material'].fields].index('abc')].enum
ok('E1 key lists show option names in lists', lab_abc and abc['A'] in lab_abc and abc['C'] in lab_abc, lab_abc)
ok('E2 entity names show the object name; unknown text is left as it is', lab_src[0] == BY_NAME['purchase_receipt'].label and lab_src[1] is None, lab_src)
ok('E3 flow code shows the flow name', lab_flow == 'OBJ flow one', lab_flow)
ok('E4 internal objects too', lab_ent == BY_NAME['api_call_log'].label, lab_ent)

# F: API unchanged
rid = crud.create('settle_method', {'code': 'OBJS1', 'name': 'OBJ settle', 'pay_type': 'monthly-x'}, user=ADMIN)['id']
with db.engine.begin() as c:
    r = db.get(c, 'settle_method', rid)
ok('F1 a value outside the list sent through the API is stored as sent', r['pay_type'] == 'monthly-x', r.get('pay_type'))
rid = crud.create('tag_point', {'name': 'OBJ-T1', 'dtype': 'custom-type', 'protocol': 'custom-proto'}, user=ADMIN)['id']
with db.engine.begin() as c:
    r = db.get(c, 'tag_point', rid)
ok('F2 typed values outside the built-ins are kept', r['dtype'] == 'custom-type' and r['protocol'] == 'custom-proto')
cols = [(p, getattr(TABLES[p.split('.')[0]].c[p.split('.')[1]].type, 'length', None)) for p in list(TIER1) + list(TIER2) + TIER3 + list(EXTRA)]
ok('F3 no column type changes (all still 200-wide text)', all(n == 200 for _, n in cols), [x for x in cols if x[1] != 200])
ok('F4 nothing turned into an option field (import accepts any text)', all(fld(p).t == 'str' for p in list(TIER1) + list(TIER2) + TIER3))

# G: catalogue
CJK = re.compile(r'[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]')
EN = json.load(open(os.path.join(ROOT, 'smartmom', 'locale', 'en.json'), encoding='utf-8'))
VI = json.load(open(os.path.join(ROOT, 'smartmom', 'locale', 'vi.json'), encoding='utf-8'))
zh = {x for p in TIER1 | TIER2 for x in S.VALUES.get(p, []) if CJK.search(x)}
ok(f'G1 {len(zh)} built-in Chinese values have English and Vietnamese entries', all(x in EN and x in VI for x in zh), [x for x in zh if x not in EN or x not in VI][:10])

# H: web
W = os.path.join(ROOT, 'web', 'src')
srcs = {p: open(os.path.join(W, p), encoding='utf-8').read() for p in ('components/cascade.ts', 'components/PickSelect.vue', 'pages/EntityPage.vue')}
ok('H1 no Chinese characters in the changed web sources', not any(CJK.search(t) for t in srcs.values()), [p for p, t in srcs.items() if CJK.search(t)])
cs = srcs['components/cascade.ts']
ok('H2 cascades: fixed values, same column, document lines', "p.startsWith('=')" in cs and "&same=" in cs and "&lines=" in cs and "c.startsWith('lines@')" in cs)
ps = srcs['components/PickSelect.vue']
ok('H3 picker kinds: all objects, approval flows (code) and flow names (open)', "'entity:all'" in ps and "startsWith('entity')" in ps and "'status', 'flowname']" in ps)
ep = srcs['pages/EntityPage.vue']
ok('H4 line forms fall back to the header; a source type that is not an object keeps the number box', 'const formHead' in ep and 'refFilterOf(f, row, formHead.value)' in ep
   and 'f.ref_from && form[f.ref_from] && ent(form[f.ref_from])' in ep)

# S: skipped
ok(f'S1 {len(SKIP)} skipped fields stay text boxes', all(fld(p) is not None and fld(p).t == 'str' and not fld(p).pick for p in SKIP), [p for p in SKIP if fld(p) and fld(p).pick])
for p, why in SKIP.items():
    print(f'  skipped {p}: {why}')
print(f'  tier 1 done {len(TIER1)}, tier 2 done {len(TIER2)}, tier 3 done {len(TIER3)}, cascades done 4 of 5 (wm_freeze.warehouse skipped)')

n = sum(1 for _, x in results if x)
print(f'\n{n}/{len(results)} passed')
db.engine.dispose()
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(0 if n == len(results) else 1)
