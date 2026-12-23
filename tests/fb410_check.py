"""2.0.4 checks: fields that share a name across forms now use one kind of drop-down - people, departments, customers, suppliers, roles,
job posts, operations, message channels, periods, units, places, reasons and other open lists. No server, no model.

    python tests/fb410_check.py

A field kinds (one kind per meaning)      B /api/pick for customers, suppliers, departments, channels, employee numbers
C list labels (channel name, employee name)      D open lists: related master data, built-ins, used values      E old free text stays as typed
F quality notices to a person's name reach that account      G only reporters are pre-filled      H web sources      I translations
"""
import json
import os
import re
import sys
import tempfile

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix='hm_fb410_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ['MOM_DEMO'] = '1'
os.environ['MOM_DEMO_LANG'] = 'zh'
os.environ['MOM_LANG'] = 'zh'
URL = 'sqlite:///' + os.path.join(TMP, 'mes.db').replace(os.sep, '/')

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
from smartmom.schema import BY_NAME  # noqa: E402

with db.engine.begin() as c:
    ADMIN = {**db.get(c, 'sys_user', username='admin'), 'role_list': ['admin'], 'role': 'admin'}


def fld(path):
    e, f = path.split('.')
    return next((x for x in BY_NAME[e].fields if x.name == f), None) if e in BY_NAME else None


def kind(path):
    f = fld(path)
    return (f.pick, bool(f.many)) if f is not None else None


def pick(k, f=''):
    return crud.pick_options(k, f=f, user=ADMIN)


def mk(entity, body):
    return crud.create(entity, body, user=ADMIN)['id']


# A: field kinds
OWNERS = ['audit_finding.owner', 'containment.owner', 'contingency_plan.owner', 'csr_doc.owner', 'ctrl_doc.owner', 'ecn.owner', 'ecn_task.owner',
          'gauge.owner', 'hazard.owner', 'impl_task.owner', 'lesson_deploy.owner', 'mgmt_review_action.owner', 'pfmea.owner', 'pfmea_row.owner', 'phm_case.owner',
          'pl_exception.owner', 'plm_mold_issue.owner', 'plm_proj_task.owner', 'poka_yoke.owner', 'quality_metric.owner', 'quality_objective.owner', 'report_8d.owner',
          'risk_item.owner', 'safety_incident.owner']
ok('A1 24 owner / person-in-charge fields pick a person', all(kind(p) == ('person', False) for p in OWNERS), [p for p in OWNERS if kind(p) != ('person', False)])
ok('A2 owners that are departments pick a department, team members pick several people',
   kind('csr.owner') == ('dept', False) and kind('skip_rule.owner') == ('dept', False) and all(kind(p) == ('person', True) for p in ('control_plan.team', 'pfmea.team', 'qms_audit.team')))
ok('A3 owners that are customers / cargo owners are open lists from customers (and suppliers)', kind('tooling.owner') == ('values', False)
   and 'customer.name' in S.VALUE_SRC['tooling.owner'] and {'customer.code', 'supplier.code'} <= set(S.VALUE_SRC['wm_misc_in.owner']))
cnt = {}
for e in S.ENTITIES:
    for x in e.fields:
        if x.pick:
            cnt[x.pick] = cnt.get(x.pick, 0) + 1
want = {'customer': 12, 'supplier': 10, 'dept': 12, 'channel': 3, 'period': 5, 'period:month': 3, 'empcode': 1}
ok('A4 customers 12, suppliers 10, departments 12, channels 3, periods 8, employee number 1', all(cnt.get(k, 0) >= v for k, v in want.items()), {k: cnt.get(k) for k in want})
REASONS = ['asset_scrap', 'bp_red_card', 'bp_urgent', 'delegation', 'handover', 'lot_hold', 'material_request', 'sales_return', 'supplier_return', 'training_request',
           'wm_adjust', 'wm_attr_change', 'wm_count_adj', 'wm_freeze', 'wm_misc_in', 'wm_move', 'wm_status_conv', 'wm_transfer_req', 'wm_zone_ctrl']
ok('A5 19 reasons are open lists with common reasons', all(kind(r + '.reason') == ('values', False) and S.VALUES[r + '.reason'] for r in REASONS))
UNITS = ['bp_param_def', 'bp_spc_spec', 'check_item', 'cp_item', 'insp_item', 'iot_thing', 'monitor_point', 'param_item', 'pfmea_row', 'phm_feature', 'plm_design_char',
         'plm_feature', 'pu_kpi', 'quality_metric', 'tag_point']
ok('A6 15 measuring units are open lists', all(kind(u + '.unit') == ('values', False) for u in UNITS))
ok('A7 roles 8 / posts 4 / operations 3 more', all(kind(p) == ('role', False) for p in ('alert_person.role', 'pu_kpi.role', 'pu_tolerance.role'))
   and all(kind(p) == ('post', False) for p in ('insp_freq.post', 'training_request.post')) and kind('tool_type.process') == ('process', True))
SKIP = ['iot_group.owner', 'iot_device.location', 'bp_nomerge.reason', 'downtime_plan.reason', 'op_pause.reason', 'purchase_req.reason', 'role_conflict.reason',
        'stock_txn.reason', 'admin_region.standard', 'industry.standard', 'open_api.group', 'pl_sim.group', 'int_mapping.source', 'pu_bank_check.source',
        'change_type_4m.scenario', 'insp_method.scenario', 'ppap_level_cfg.scenario', 'pu_kpi.basis', 'sample_type.basis', 'plm_decl_line.part', 'sd_address.region',
        'phm_prediction.result', 'lab_qual.scope', 'pu_cert.scope', 'pu_contact.scope', 'material_category.scope']
ok('A8 the skipped fields stay text boxes', all(fld(p).t == 'str' and not fld(p).pick for p in SKIP), [p for p in SKIP if fld(p).pick])
meta_f = {x['name']: x for x in next(e for e in S.spec_json() if e['name'] == 'gauge')['fields']}
ok('A9 /api/meta carries the new kinds', meta_f['owner'].get('pick') == 'person' and meta_f['location'].get('pick') == 'values')

# B: pick lists
with db.engine.begin() as c:
    db.insert(c, 'customer', {'code': 'FB410-C1', 'name': '测试客户甲', 'active': True}, raw=True)
    db.insert(c, 'customer', {'code': 'FB410-C2', 'name': '停用客户乙', 'active': False}, raw=True)
    db.insert(c, 'supplier', {'code': 'FB410-S1', 'name': '测试供应商甲', 'active': True}, raw=True)
    db.insert(c, 'org_unit', {'code': 'FB410-D1', 'name': '测试质量部', 'otype': 'dept'}, raw=True)
    db.insert(c, 'msg_channel', {'code': 'FB410-MAIL', 'name': '测试邮件', 'ctype': 'email', 'status': 'active'}, raw=True)
    db.insert(c, 'employee', {'code': 'FB410-E1', 'name': '测试检验员'}, raw=True)
cu = {o['value']: o for o in pick('customer')}
ok('B1 customers: name stored, code beside it, switched-off ones left out', cu.get('测试客户甲', {}).get('sub') == 'FB410-C1' and '停用客户乙' not in cu)
ok('B2 suppliers and departments by name', '测试供应商甲' in {o['value'] for o in pick('supplier')} and '测试质量部' in {o['value'] for o in pick('dept')})
ch = [o['value'] for o in pick('channel')]
ok('B3 channels: in-app messages first, then channel codes', ch[:1] == ['inbox'] and 'FB410-MAIL' in ch, ch[:6])
em = {o['value']: o['label'] for o in pick('empcode')}
ok('B4 employee numbers, shown by name', em.get('FB410-E1') == '测试检验员')
ANYONE = {'id': 0, 'username': 'x', 'name': 'x', 'roles': '', 'role_list': []}          # signed in, no permission on the master data (a narrow API key)
ok('B5 the names of customers, suppliers and departments need read access to those records; units stay open to everyone',
   all(crud.pick_options(k, f='', user=ANYONE) == [] for k in ('customer', 'supplier', 'dept')) and len(crud.pick_options('uom', f='', user=ANYONE)) > 3)

# C: labels in lists
rows = [{'inspector': 'FB410-E1', 'reason': 'x'}]
with db.engine.connect() as c:
    crud.attach_labels(c, 'wm_status_conv', rows)
ok('C1 employee number shows the name', rows[0].get('inspector__label') == '测试检验员', rows[0])
rows = [{'channel': 'FB410-MAIL'}, {'channel': 'inbox'}, {'channel': 'wecom'}]
with db.engine.connect() as c:
    crud.attach_labels(c, 'alert_rule', rows)
ok('C2 channel shows its name; a channel type typed before stays as it is', rows[0].get('channel__label') == '测试邮件' and rows[1].get('channel__label') and 'channel__label' not in rows[2], rows)

# D: open lists
with db.engine.begin() as c:
    wsn = [r['name'] for r in db.rows(c, 'workshop')][:2]
    loc = [r['code'] for r in db.rows(c, 'location')][:2]
    db.insert(c, 'lot_hold', {'lot': 'FB410-L1', 'reason': 'NCR-FB410 冻结'}, raw=True)
    db.insert(c, 'wm_adjust', {'reason': '叉车撞损（手填）'}, raw=True)
eq = [o['value'] for o in pick('values', 'equipment.location')]
ok('D1 places offer workshop names', wsn and all(w in eq for w in wsn), (wsn, eq[:8]))
sp = [o['value'] for o in pick('values', 'spare_part.location')]
ok('D2 storage places offer bin codes', loc and all(x in sp for x in loc), (loc, sp[:8]))
un = [o['value'] for o in pick('values', 'insp_item.unit')]
ok('D3 units: common measuring units and the unit codes', {'mm', 'MPa', '℃'} <= set(un) and len(un) > 33, un[:10])
lh = [o['value'] for o in pick('values', 'lot_hold.reason')]
ok('D4 hold reasons: common reasons only, not the texts the system writes', '待检' in lh and 'NCR-FB410 冻结' not in lh, lh)
wa = [o['value'] for o in pick('values', 'wm_adjust.reason')]
ok('D5 other reasons also offer what was typed before', '盘盈' in wa and '叉车撞损（手填）' in wa)
with db.engine.connect() as c:
    ds = {d['path']: d for d in CFG.dictionaries(c)}
ok('D6 the new open lists are under Dictionaries', ds.get('sales_return.reason', {}).get('free') and ds.get('insp_item.unit', {}).get('free'))

# E: old text
gid = mk('gauge', {'code': 'FB410-G1', 'name': 'G', 'owner': '计量室', 'location': '老仓库（手填）'})
with db.engine.begin() as c:
    g = db.get(c, 'gauge', gid)
ok('E1 text that is not in a list is saved and read back as it was', g['owner'] == '计量室' and g['location'] == '老仓库（手填）', g)

# F: notices
from smartmom.qms_ext import common as K  # noqa: E402
with db.engine.begin() as c:
    db.insert(c, 'sys_user', {'username': 'fb410u', 'name': '测试负责人', 'roles': 'qc', 'active': True}, raw=True)
    K.notify(c, '测试负责人', 'FB410-N1')
    K.notify(c, 'qc,fb410u,外部某人', 'FB410-N2')
    n1 = db.rows(c, 'notice', title='FB410-N1')
    n2 = db.rows(c, 'notice', title='FB410-N2')
ok('F1 a notice to a person\'s name goes to that account', [x['to_user'] for x in n1] == ['fb410u'], [x['to_user'] for x in n1])
ok('F2 roles, accounts and unknown names as before', sorted((x['to_role'] or '', x['to_user'] or '') for x in n2) == [('', 'fb410u'), ('', '外部某人'), ('qc', '')],
   [(x['to_role'], x['to_user']) for x in n2])

# G: pre-fill
ok('G1 only the 24 reporters are pre-filled with the current user', len(S.REPORTERS) == 24 and all(fld(p).fill == 'me' for p in S.REPORTERS)
   and not any(fld(p).fill for p in OWNERS))

# H: web
CJK = re.compile(r'[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]')
W = os.path.join(ROOT, 'web', 'src')
srcs = {p: open(os.path.join(W, p), encoding='utf-8').read() for p in ('components/PickSelect.vue', 'pages/Complaints.vue', 'pages/Gauges.vue')}
ok('H1 no Chinese characters in the changed web sources', not any(CJK.search(t) for t in srcs.values()), [p for p, t in srcs.items() if CJK.search(t)])
ps = srcs['components/PickSelect.vue']
ok('H2 customers / suppliers / departments / periods take a typed value; people, channels, employee numbers do not',
   "FREE = ['values', 'customer', 'supplier', 'dept']" in ps and "startsWith('period')" in ps and 'periodOpts' in ps)
ok('H3 the search also matches the code beside a name', "(o.sub || '').toLowerCase().includes(k)" in ps)
ok('H5 customers / suppliers / departments load their own lists, not the used values of the field', "props.kind === 'values' ? `values?f=" in ps)
ok('H4 complaint customer, gauge place / keeper and calibration provider are drop-downs', 'kind="customer" data-test="cmp-f-customer"' in srcs['pages/Complaints.vue']
   and 'path="gauge.location"' in srcs['pages/Gauges.vue'] and 'kind="person" data-test="gnew-owner"' in srcs['pages/Gauges.vue']
   and 'path="gauge_cal.provider"' in srcs['pages/Gauges.vue'])

# I: translations
EN = json.load(open(os.path.join(ROOT, 'smartmom', 'locale', 'en.json'), encoding='utf-8'))
VI = json.load(open(os.path.join(ROOT, 'smartmom', 'locale', 'vi.json'), encoding='utf-8'))
miss = sorted({x for p in S.VALUES for x in S.VALUES[p] if CJK.search(x) and (x not in EN or x not in VI)})
ok('I1 built-in suggestions have English and Vietnamese', not miss, miss)

n = sum(1 for _, x in results if x)
print(f'\n{n}/{len(results)} passed')
sys.exit(0 if n == len(results) else 1)
