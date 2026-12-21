"""2.0.3 checks: open option lists (pick = values), people pick list, auto-filled reporter / report time, date pickers in action dialogs.
No server, no model.

    python tests/fb409_check.py

A hint-named fields are drop-downs now (values / insp_type / enum:material.abc / enum)      B /api/pick/values: built-in + dictionary + used values
C old free text stays as typed      D person / insp_type pick lists      E auto-fill (F.fill) for new records and action dialogs
F action dialog date parameters are date pickers      G dictionaries page lists the open lists      H web sources
I every listed field exists in this edition
"""
import os
import re
import sys
import tempfile

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix='hm_fb409_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ['MOM_DEMO'] = '1'
os.environ['MOM_DEMO_LANG'] = 'zh'
os.environ['MOM_LANG'] = 'zh'
URL = 'sqlite:///' + os.path.join(TMP, 'mes.db').replace(os.sep, '/')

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
from smartmom.cfgcenter import core as CFG  # noqa: E402
from smartmom import schema as S  # noqa: E402
from smartmom.schema import BY_NAME, TABLES  # noqa: E402

with db.engine.begin() as c:
    ADMIN = {**db.get(c, 'sys_user', username='admin'), 'role_list': ['admin'], 'role': 'admin'}


def fld(path):
    e, f = path.split('.')
    return next((x for x in BY_NAME[e].fields if x.name == f), None) if e in BY_NAME else None


def pick(kind, f=''):
    return crud.pick_options(kind, f=f, user=ADMIN)


def mk(entity, body):
    return crud.create(entity, body, user=ADMIN)['id']


# A: fields whose hint named the values (group A); the rest of group A stays text (A7)
A_VALUES = ['severity_rule.method', 'severity_rule.rule', 'device_template.category', 'device_template.station_group', 'route_step.station_group', 'workstation.group',
            'job_post.grade', 'wm_rd_type.category', 'bp_lb_element.source', 'check_item.cycle', 'check_item.std', 'insp_freq.freq', 'insp_type.judge_rule',
            'sd_pay_plan.stage', 'copq_entry.item', 'equip_bom_line.part_type', 'defect_effect.scope', 'ppe_requirement.ppe']
bad = [p for p in A_VALUES if (fld(p).pick, fld(p).t) != ('values', 'str')]
ok('A1 18 open-list fields are pick lists that also take typed values', not bad, bad)
ok('A2 PPE requirement takes several values', fld('ppe_requirement.ppe').many and not fld('copq_entry.item').many)
ok('A3 inspection group scope picks inspection types (several)', (fld('insp_group.scope').pick, fld('insp_group.scope').many) == ('insp_type', True))
ok('A4 stocktake plan ABC range picks the material ABC classes', (fld('wm_count_plan.abc').pick, fld('wm_count_plan.abc').many) == ('enum:material.abc', True))
f = fld('pu_change.item')
ok('A5 purchase change item is an option list of the field keys it writes back', f.t == 'enum' and set(f.enum) == {'qty', 'price', 'due', 'end', 'valid_to'}, f.enum)
ok('A6 its column stays 200 wide (old text kept)', getattr(TABLES['pu_change'].c.item.type, 'length', None) == 200)
SKIP = ['equipment.source', 'plant.vf_source', 'plm_cbom_line.cond', 'shift_pattern.handover', 'shift_pattern.sequence', 'eval_cond.point', 'sla_rule.status_values',
        'alert_rule.group_by']
ok('A7 the skipped / later fields are unchanged text boxes', all(fld(p).t == 'str' and not fld(p).pick for p in SKIP), [p for p in SKIP if fld(p).pick])
meta_f = {x['name']: x for x in next(e for e in S.spec_json() if e['name'] == 'fault_report')['fields']}
ok('A8 /api/meta carries pick and fill', meta_f['reporter'].get('pick') == 'person' and meta_f['reporter'].get('fill') == 'me' and meta_f['reported_at'].get('fill') == 'now')

# B: suggestions
vals = [o['value'] for o in pick('values', 'device_template.category')]
ok('B1 built-in suggestions', {'机加', '铸造', '物联网'} <= set(vals), vals)
try:
    pick('values', 'material.name')
    ok('B2 only declared fields', False)
except HTTPException as ex:
    ok('B2 only declared fields', ex.status_code == 404)
with db.engine.begin() as c:
    ws = [r['code'] for r in db.rows(c, 'workstation')][:3]
    db.insert(c, 'dict_item', {'path': 'severity_rule.method', 'key': 'G8D', 'label': 'G8D', 'active': True, 'sort': 0}, raw=True)
    db.insert(c, 'dict_item', {'path': 'severity_rule.method', 'key': 'OFF', 'label': 'OFFX', 'active': False, 'sort': 0}, raw=True)
sg = [o['value'] for o in pick('values', 'route_step.station_group')]
ok('B3 station group offers the workstation codes / groups', ws and all(w in sg for w in ws), (ws, sg[:10]))
m = [o['value'] for o in pick('values', 'severity_rule.method')]
ok('B4 dictionary items join the list, switched-off ones do not', 'G8D' in m and 'OFFX' not in m and m[:2] == ['8D', '5Why'], m)

# C: old free text
rid = mk('device_template', {'code': 'FB409-T', 'name': 'T', 'category': '特种设备（手填）'})
with db.engine.begin() as c:
    r = db.get(c, 'device_template', rid)
ok('C1 free text not in the list is saved as typed', r['category'] == '特种设备（手填）', r['category'])
ok('C2 and is offered next time', '特种设备（手填）' in [o['value'] for o in pick('values', 'device_template.category')])
cid = mk('ppe_requirement', {'name': 'FB409', 'ppe': '安全帽、护目镜'}) if 'name' in TABLES['ppe_requirement'].c else None
if cid:
    ok('C3 a list typed with the Chinese enumeration comma is split into values', {'安全帽', '护目镜'} <= {o['value'] for o in pick('values', 'ppe_requirement.ppe')})

# D: person / insp_type
with db.engine.begin() as c:
    eid = db.insert(c, 'employee', {'code': 'FB409-E1', 'name': '测试员甲'}, raw=True)
    db.insert(c, 'employee', {'code': 'FB409-E2', 'name': '已离职乙', 'leave_date': __import__('datetime').date(2020, 1, 1)}, raw=True)
ps = {o['value']: o for o in pick('person')}
ok('D1 person list: employees and account names, stored value = name', '测试员甲' in ps and ps['测试员甲']['sub'] == 'FB409-E1' and ADMIN['name'] in ps)
ok('D2 people who left are not offered', '已离职乙' not in ps)
it = [o['value'] for o in pick('insp_type')]
ok('D3 inspection types by code', 'IQC' in it or len(it) > 0, it[:6])
nperson = sum(1 for e in S.ENTITIES for x in e.fields if x.pick == 'person')
ok('D4 24 reporter / applicant fields pick a person', nperson == 24, nperson)

# E: auto-fill
fills = {(e.name, x.name): x.fill for e in S.ENTITIES for x in e.fields if x.fill}
ok('E1 reporter = me, report time = now (fault report, repair order)', fills.get(('fault_report', 'reporter')) == 'me' and fills.get(('fault_report', 'reported_at')) == 'now'
   and fills.get(('repair_order', 'reported_by')) == 'me' and fills.get(('repair_order', 'reported_at')) == 'now')
ok('E2 38 fields pre-filled, never over a default or a read-only field', len(fills) == 38 and all(not fld(f'{a}.{b}').ro and fld(f'{a}.{b}').default is None for a, b in fills), len(fills))
ok('E3 only date / datetime fields get now / today', all(fld(f'{a}.{b}').t in ('date', 'datetime') for (a, b), v in fills.items() if v != 'me'))
rid = mk('fault_report', {'equipment': next(iter(r['id'] for r in db.rows(db.engine.connect(), 'equipment'))), 'description': 'x'})
with db.engine.begin() as c:
    r = db.get(c, 'fault_report', rid)
ok('E4 the API is unchanged: the server still fills reporter / time when the caller leaves them out', r['reporter'] == ADMIN['name'] and r['reported_at'], (r['reporter'], r['reported_at']))

# F: action dialog parameters
from smartmom import schema_eam_ext, schema_mes_ext, schema_out, schema_pu, schema_sd, schema_wm  # noqa: E402


def forms(mod):
    out = {}

    def walk(o, path):
        if isinstance(o, dict):
            if isinstance(o.get('name'), str) and 'label' in o:
                out[path + ':' + o['name']] = o
                return
            for k, v in o.items():
                walk(v, path + '/' + str(k))
        elif isinstance(o, (list, tuple)):
            for v in o:
                walk(v, path)
    walk(getattr(mod, 'ACTION_FORMS', {}), mod.__name__.split('.')[-1])
    return out


AF = {}
for m in (schema_eam_ext, schema_mes_ext, schema_out, schema_pu, schema_sd, schema_wm):
    AF.update(forms(m))
dates = {k: v for k, v in AF.items() if re.search(r'(日期|交期|安排日|付款日)$', v['label'])}
ok('F1 every date parameter of an action is a date picker', dates and all(v.get('t') == 'date' for v in dates.values()), [k for k, v in dates.items() if v.get('t') != 'date'])
cap = next(v for k, v in AF.items() if k.endswith('capitalize:cap_date'))
ok('F2 capitalisation date starts at today', cap.get('t') == 'date' and cap.get('fill') == 'today')
ok('F3 promised dates are not pre-filled', all(not v.get('fill') for k, v in AF.items() if 'promise' in k))

# G: dictionaries page
with db.engine.connect() as c:
    ds = {d['path']: d for d in CFG.dictionaries(c)}
d = ds.get('severity_rule.method') or {}
ok('G1 open lists appear under Dictionaries with built-in and added values', d.get('free') and {'8D', 'G8D'} <= {o['label'] for o in d.get('options', [])})
ok('G2 option lists (enums) are listed as before', 'pu_change.item' in ds and not ds['pu_change.item'].get('free'))

# H: web sources
CJK = re.compile(r'[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]')
W = os.path.join(ROOT, 'web', 'src')
srcs = {p: open(os.path.join(W, p), encoding='utf-8').read() for p in ('components/PickSelect.vue', 'pages/EntityPage.vue', 'erp/ErpField.vue', 'pages/Dictionaries.vue')}
ok('H1 no Chinese characters in the changed web sources', not any(CJK.search(t) for t in srcs.values()), [p for p, t in srcs.items() if CJK.search(t)])
ps = srcs['components/PickSelect.vue']
ok('H2 open lists allow a typed value, master-data lists do not', ':allow-create="free"' in ps and "kind === 'values'" in ps)
ep = srcs['pages/EntityPage.vue']
ok('H3 action dialog: date / datetime pickers, switches, pick lists', "f.t === 'date'\" v-model=\"act.body[f.name]\"" in ep and 'act.body[f.name]" :kind="f.pick"' in ep)
ok('H4 new records and action dialogs are pre-filled from F.fill', ep.count('fillValue(f.fill)') == 3 and "kind === 'me'" in ep)
for lang in ('en', 'vi', 'zh-CN'):
    import json
    j = json.load(open(os.path.join(W, 'locales', lang + '.json'), encoding='utf-8'))
    ok(f'H5 {lang}: new labels', j['pickSelect'].get('pickOrType') and j['dicts'].get('free'))
EN = json.load(open(os.path.join(ROOT, 'smartmom', 'locale', 'en.json'), encoding='utf-8'))
miss = [x for p in S.VALUES for x in S.VALUES[p] if CJK.search(x) and x not in EN]
ok('H6 built-in suggestions have English', not miss, miss)

# I: the lists name fields of this edition only (the schema loops would skip a missing one silently)
named = [p for p in S.VALUES] + [p for k, ps in S.PICKS.items() if k[0] in ('person', 'insp_type', 'enum:material.abc') for p in ps] + \
    [p for ps in S.FILLS.values() for p in ps] + list(S.TEXT_ENUMS)
ok('I1 every field named in VALUES / person / FILLS / TEXT_ENUMS exists', all(fld(p) is not None for p in named), [p for p in named if fld(p) is None])
ok('I2 and got its drop-down or fill', all(fld(p).pick == 'values' for p in S.VALUES) and all(fld(p).fill for ps in S.FILLS.values() for p in ps))

n = sum(1 for _, x in results if x)
print(f'\n{n}/{len(results)} passed')
sys.exit(0 if n == len(results) else 1)
