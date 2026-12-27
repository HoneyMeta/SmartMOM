"""Dispatch, work-order operations, BOM lines, change history and work-order progress. No server and no model needed:

    python tests/dispatch_ops_check.py

A dispatch: assign + send in one step; an operation already sent / accepted is not reassigned until recalled; started ones never
B work-order operations: edit / add / delete / reorder by work-order state; release keeps operations added to a draft
C BOM lines: unique line number; one line per component and operation (validity periods may follow each other); old data editable
D BOM copy: the new version is typed (V2.1 allowed) or the next free one; never a version the product already has
E master data: md_version is labelled "times changed"
F change history of a record (its lines too, deleted ones included), names of referenced records, read permission, masked fields
G web: More menu, history button, products offered for a work order, translations
H work-order progress of plants that report by hand; search on the dispatch board
J numbering rules for batches and serial numbers
"""
import json
import os
import re
import sys
import tempfile
from datetime import timedelta

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix='hm_dispops_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ['MOM_DEMO'] = '1'
os.environ['MOM_DEMO_LANG'] = 'zh'
os.environ['MOM_LANG'] = 'zh'
URL = os.environ.get('CHECK_DB') or 'sqlite:///' + os.path.join(TMP, 'mes.db').replace(os.sep, '/')

import sqlalchemy as sa  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from starlette.datastructures import QueryParams  # noqa: E402

from smartmom import context, db, seed  # noqa: E402

results = []


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, str(detail)[:300])


def raises(fn, code=None):
    try:
        fn()
    except HTTPException as ex:
        return (code is None or ex.status_code == code), f'{ex.status_code} {ex.detail}'
    return False, 'no error'


db.init(URL)
from smartmom.app import build_app  # noqa: E402
APP = build_app()
seed.run()
from smartmom import audit, crud  # noqa: E402
from smartmom.mes_ext import floor  # noqa: E402
from smartmom.schema import BY_NAME, TABLES, audit_t  # noqa: E402
from smartmom.services import production as SPROD  # noqa: E402

with db.engine.begin() as c:
    ADMIN = {**db.get(c, 'sys_user', username='admin'), 'role_list': ['admin'], 'role': 'admin'}
    for un, nm in (('f6a', '甲'), ('f6b', '乙')):
        if not db.get(c, 'sys_user', username=un):
            db.insert(c, 'sys_user', {'username': un, 'name': nm, 'roles': 'admin', 'active': True}, raw=True)
    UA = {**db.get(c, 'sys_user', username='f6a'), 'role_list': ['admin'], 'role': 'admin'}
NOBODY = {**UA, 'username': 'f6x', 'roles': 'f6none', 'role_list': ['f6none'], 'role': 'f6none'}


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
    u = u or UA
    return as_user(u, crud.update_, entity, rid, body, user=u)


def act(entity, rid, name, body=None, u=None):
    u = u or UA
    return as_user(u, crud.do_action, entity, rid, name, body or {}, user=u)


def dele(entity, rid, u=None):
    u = u or UA
    return as_user(u, crud.delete_, entity, rid, user=u)


def raw(entity, rid, vals):
    with db.engine.begin() as c:
        db.update(c, entity, rid, vals, raw=True)


class Q:
    def __init__(self, params):
        self.query_params = QueryParams(params)


def ops(wo):
    return rows('wo_op', TABLES['wo_op'].c.work_order == wo)


# ---------- test data: a product with an active routing of 3+ steps, two employees, a spare process ----------
with db.engine.connect() as c:
    RT = None
    for r in db.rows(c, 'route', status='active'):
        st = db.rows(c, 'route_step', route=r['id'], order=TABLES['route_step'].c.seq)
        if r.get('product') and len(st) >= 3 and len({s['seq'] for s in st}) == len(st):
            RT, STEPS = r, st
            break
assert RT, 'demo data has no active routing with 3 steps'
PROD = RT['product']
E1, E2 = [e['id'] for e in rows('employee')[:2]]
P_EXTRA = next(p['id'] for p in rows('process') if p['id'] not in {s['process'] for s in STEPS})
WS = rows('workstation')[0]['id']
TOOL = (rows('tooling') or [{'id': None}])[0]['id']
LAST = max(s['seq'] for s in STEPS)

# ---------- A dispatch ----------
wo1 = mk('work_order', {'product': PROD, 'qty': 50})
x1 = mk('wo_op', {'work_order': wo1, 'process': P_EXTRA, 'station_group': 'F6'})
ok('A1 draft: an operation added without a sequence goes after the routing\'s last step', one('wo_op', x1)['seq'] == LAST + 10, (one('wo_op', x1)['seq'], LAST))
x2 = mk('wo_op', {'work_order': wo1, 'seq': STEPS[0]['seq'], 'process': P_EXTRA})
q0 = one('wo_op', x2)['qty_plan']
upd('work_order', wo1, {'qty': 60})          # the order quantity may still change in a draft
act('work_order', wo1, 'release')
o = ops(wo1)
ok('A2 planned quantity: empty in a draft, the order quantity at release (also after it changed)', not q0 and {x['qty_plan'] for x in o} == {60}, (q0, [x['qty_plan'] for x in o]))
seqs = sorted(x['seq'] for x in o)
ok('A3 release keeps the hand-added operations and adds the other routing steps (same sequence = replaced)',
   len(o) == len(STEPS) + 1 and seqs == sorted({s['seq'] for s in STEPS} | {LAST + 10}) and one('wo_op', x2)['process'] == P_EXTRA, seqs)
first = min(o, key=lambda x: x['seq'])
ok('A4 first operation ready, the others waiting', first['status'] == 'ready' and all(x['status'] == 'waiting' for x in o if x['id'] != first['id']),
   [(x['seq'], x['status']) for x in o])
op1 = first['id']
r = act('wo_op', op1, 'dispatch', {'assignee': E1})
v = one('wo_op', op1)
ok('A5 dispatch = assign and send', v['assignee'] == E1 and v['dispatch'] == 'sent' and v['sent_at'], (v['assignee'], v['dispatch'], r))
good, why = raises(lambda: act('wo_op', op1, 'dispatch', {'assignee': E2}), 409)
ok('A6 an operation already sent is not reassigned (recall first)', good and '撤回' in why and one('wo_op', op1)['assignee'] == E1, why)
good, why = raises(lambda: act('wo_op', op1, 'send', {'assignee': E2}), 409)
ok('A7 the old "send" action follows the same rule', good, why)
res = as_user(UA, floor.dispatch_send, {'ids': [op1], 'assignee': E2}, user=UA)
ok('A8 dispatch board batch send skips it and says so', res['sent'] == 0 and res['locked'] == [op1] and one('wo_op', op1)['assignee'] == E1, res.get('msg'))
act('wo_op', op1, 'accept')
good, why = raises(lambda: act('wo_op', op1, 'dispatch', {'assignee': E2}), 409)
ok('A9 accepted: still not reassigned', good, why)
act('wo_op', op1, 'recall')
v = one('wo_op', op1)
ok('A10 recall: back to pending, sent / accepted cleared', v['dispatch'] == 'pending' and not v['sent_at'] and not v['accepted_at'], (v['dispatch'], v['sent_at']))
act('wo_op', op1, 'dispatch', {'assignee': E2})
ok('A11 after the recall it can be dispatched to someone else', one('wo_op', op1)['assignee'] == E2 and one('wo_op', op1)['dispatch'] == 'sent')
raw('wo_op', op1, {'status': 'running', 'act_start': db.clock.now()})
good, why = raises(lambda: act('wo_op', op1, 'recall'), 409)
ok('A12 started: no recall', good and '开工' in why, why)
raw('wo_op', op1, {'dispatch': 'pending'})
good, why = raises(lambda: act('wo_op', op1, 'dispatch', {'assignee': E1}), 409)
ok('A13 started: no dispatch, even if the dispatch state was reset', good and '开工' in why, why)
res = as_user(UA, floor.dispatch_send, {'ids': [op1], 'assignee': E1}, user=UA)
ok('A14 batch send leaves a started operation alone', res['locked'] == [op1] and one('wo_op', op1)['assignee'] == E2, (res.get('msg'), one('wo_op', op1)['assignee']))
raw('wo_op', op1, {'dispatch': 'sent'})
good, why = raises(lambda: as_user(UA, floor.dispatch_cancel, {'ids': [op1]}, user=UA), 409)
ok('A15 dispatch board recall refuses a started operation', good, why)
good, why = raises(lambda: act('wo_op', op1, 'accept'), 400)
ok('A16 a started operation cannot be accepted again', good, why)
e = BY_NAME['wo_op']
ok('A17 wo_op actions: dispatch and recall', {'dispatch', 'recall'} <= set(e.actions or {}), e.actions)
ok('A18 workstation and mold are list columns of the operations', all(next(f for f in e.fields if f.name == k).list is not False for k in ('workstation', 'tooling')))
ro = {f.name for f in e.fields if f.ro}
ok('A19 progress / dispatch fields are read-only in the form', {'status', 'dispatch', 'assignee', 'qty_good', 'act_start'} <= ro, sorted(ro)[:20])
UD = {**UA, '_patterns': None, 'username': 'f6d', 'roles': 'f6disp', 'role_list': ['f6disp'], 'role': 'f6disp', 'perms_extra': ['production.wo_op.read', 'production.wo_op.dispatch']}
UR = {**UD, '_patterns': None, 'username': 'f6r', 'perms_extra': ['production.wo_op.read']}
raw('wo_op', x1, {'dispatch': 'sent', 'assignee': E1})
good, why = raises(lambda: act('wo_op', x1, 'recall', u=UR), 403)
act('wo_op', x1, 'recall', u=UD)
ok('A20 whoever may dispatch may recall (no extra permission to tick); read alone is not enough', good and one('wo_op', x1)['dispatch'] == 'pending', why)

# ---------- B editing work-order operations ----------
wo2 = mk('work_order', {'product': PROD, 'qty': 30})
act('work_order', wo2, 'release')
o2 = sorted(ops(wo2), key=lambda x: x['seq'])
a, b_, z = o2[0], o2[1], o2[-1]
upd('wo_op', a['id'], {'workstation': WS, **({'tooling': TOOL} if TOOL else {})})
ok('B1 released: workstation and mold can be set', one('wo_op', a['id'])['workstation'] == WS and (not TOOL or one('wo_op', a['id'])['tooling'] == TOOL))
good, why = raises(lambda: upd('wo_op', z['id'], {'seq': b_['seq']}), 400)
ok('B2 sequence must stay unique in the work order', good and str(b_['seq']) in why, why)
upd('wo_op', z['id'], {'seq': 1})
st = {x['id']: x['status'] for x in ops(wo2)}
ok('B3 moved to the front: it becomes the ready one, the old first waits', st[z['id']] == 'ready' and st[a['id']] == 'waiting', st)
n0 = len(ops(wo2))
nid = mk('wo_op', {'work_order': wo2, 'process': P_EXTRA})
ok('B4 released: an operation can be added (sequence after the last)', len(ops(wo2)) == n0 + 1 and one('wo_op', nid)['seq'] == max(x['seq'] for x in ops(wo2)), one('wo_op', nid)['seq'])
dele('wo_op', nid)
ok('B5 ... and deleted while nothing has started', len(ops(wo2)) == n0)
raw('wo_op', z['id'], {'status': 'running', 'act_start': db.clock.now()})
good, why = raises(lambda: upd('wo_op', z['id'], {'qty_plan': 99}), 409)
ok('B6 started operation: quantity locked', good, why)
upd('wo_op', z['id'], {'workstation': WS})
ok('B7 started operation: workstation can still be recorded', one('wo_op', z['id'])['workstation'] == WS)
good, why = raises(lambda: dele('wo_op', z['id']), 409)
ok('B8 started operation cannot be deleted', good, why)
raw('work_order', wo2, {'status': 'in_progress'})
good, why = raises(lambda: upd('wo_op', b_['id'], {'process': P_EXTRA}), 409)
ok('B9 in production: an operation not started keeps its process / sequence / quantity', good, why)
upd('wo_op', b_['id'], {'plan_start': '2027-01-05 08:00:00', 'workstation': WS})
ok('B10 in production: workstation and planned time can still change', one('wo_op', b_['id'])['workstation'] == WS)
good, why = raises(lambda: mk('wo_op', {'work_order': wo2, 'process': P_EXTRA}), 409)
ok('B11 in production: no new operations', good and len(ops(wo2)) == n0, why)
good, why = raises(lambda: dele('wo_op', b_['id']), 409)
ok('B12 in production: no deleting operations', good, why)
raw('work_order', wo2, {'status': 'completed'})
good, why = raises(lambda: upd('wo_op', b_['id'], {'workstation': None}), 409)
ok('B13 finished work order: operations locked', good, why)
upd('wo_op', b_['id'], {'workstation': WS})          # unchanged value: nothing to refuse
ok('B14 saving without a change is not refused', True)
wo3 = mk('work_order', {'product': PROD, 'qty': 20})
act('work_order', wo3, 'release')
o3 = sorted(ops(wo3), key=lambda x: x['seq'])
good, why = raises(lambda: upd('wo_op', o3[1]['id'], {'work_order': wo1}), 400)
ok('B15 an operation cannot be moved to another work order', good and one('wo_op', o3[1]['id'])['work_order'] == wo3, why)
calls, real = [], floor._reschedule
floor._reschedule = lambda c: (calls.append(len(db.rows(c, 'wo_op', work_order=wo3))), real(c))
dele('wo_op', o3[0]['id'])
ok('B16 first operation of a released order deleted: the next one is ready, scheduling runs without the deleted one',
   one('wo_op', o3[1]['id'])['status'] == 'ready' and calls == [len(o3) - 1], (one('wo_op', o3[1]['id'])['status'], calls))
floor._reschedule = real
with db.engine.connect() as c:          # marks left on a pooled connection by a request that failed half way
    c.info['wo_op_moved'], c.info['mbom_line_keys'] = {o3[1]['id']}, {7}
    floor.op_before_update(c, 'wo_op', one('wo_op', o3[1]['id']), {'workstation': WS}, UA)
    from smartmom.mdm import material as MAT0
    MAT0.base_changed(c, 'mbom_line', {'id': 7, 'mbom': 1, 'seq': 10, 'component': 1}, {'remark': 'x'}, UA)
    left = (set(c.info['wo_op_moved']), set(c.info['mbom_line_keys']))
ok('B17 marks of an earlier failed request on the same connection are dropped', left == (set(), set()), left)

# ---------- C BOM lines ----------
mats = [m['id'] for m in rows('material') if m['id'] != PROD and (m.get('md_status') or 'published') == 'published'][:4]
M1, M2, M3, M4 = mats
procs = [p['id'] for p in rows('process')][:2]
PA, PB = procs
mb = mk('mbom', {'product': PROD, 'version': 'F6.1', 'usage': 'cost', 'base_qty': 1})
l1 = mk('mbom_line', {'mbom': mb, 'component': M1, 'qty': 1})
l2 = mk('mbom_line', {'mbom': mb, 'component': M2, 'qty': 2})
ok('C1 line number left empty: 10, 20 ...', (one('mbom_line', l1)['seq'], one('mbom_line', l2)['seq']) == (10, 20), (one('mbom_line', l1)['seq'], one('mbom_line', l2)['seq']))
ok('C2 the line number has no fixed default any more (a second line would always clash on 10)', next(f for f in BY_NAME['mbom_line'].fields if f.name == 'seq').default is None)
good, why = raises(lambda: mk('mbom_line', {'mbom': mb, 'seq': 20, 'component': M3, 'qty': 1}), 400)
ok('C3 line number unique in the BOM', good and '行号 20' in why, why)
good, why = raises(lambda: mk('mbom_line', {'mbom': mb, 'component': M1, 'qty': 5}), 400)
ok('C4 same component, no operation, twice: refused with the line it clashes with', good and '行号 10' in why, why)
l3 = mk('mbom_line', {'mbom': mb, 'component': M1, 'qty': 4, 'process': PA})
ok('C5 same component on another operation: allowed', one('mbom_line', l3)['process'] == PA)
good, why = raises(lambda: mk('mbom_line', {'mbom': mb, 'component': M1, 'qty': 8, 'process': PA}), 400)
ok('C6 same component on the same operation: refused', good, why)
good, why = raises(lambda: upd('mbom_line', l3, {'process': None}), 400)
ok('C7 changing a line into a duplicate is refused too', good, why)
upd('mbom_line', l1, {'valid_to': '2026-12-31'})
l4 = mk('mbom_line', {'mbom': mb, 'component': M1, 'qty': 1.5, 'valid_from': '2027-01-01'})
ok('C8 one line after the other (validity periods do not overlap): allowed', one('mbom_line', l4)['component'] == M1)
with db.engine.begin() as c:          # older data with duplicates (imported before this rule)
    old = db.insert(c, 'mbom_line', {'mbom': mb, 'seq': 20, 'component': M2, 'qty': 3, 'per_qty': 1}, raw=True)
upd('mbom_line', old, {'qty': 3.5})
ok('C9 an old duplicate line can still be edited (quantity)', float(one('mbom_line', old)['qty']) == 3.5)
good, why = raises(lambda: upd('mbom_line', old, {'component': M2, 'seq': 20, 'process': None, 'valid_from': '2027-02-01'}), 400)
ok('C10 ... but changing its key fields checks again', good, why)

# ---------- D BOM copy ----------
mb2 = mk('mbom', {'product': PROD, 'version': 'V2', 'usage': 'repair', 'base_qty': 1})
mk('mbom_line', {'mbom': mb2, 'component': M1, 'qty': 1})
r1 = act('mbom', mb2, 'copy')
vers = sorted(x['version'] for x in rows('mbom', product=PROD, usage='repair'))
ok('D1 copy without a version: V2 → V3 (not V4 / V5)', 'V3' in vers and len(vers) == 2, (vers, r1.get('msg') if isinstance(r1, dict) else r1))
act('mbom', mb2, 'copy')
vers = sorted(x['version'] for x in rows('mbom', product=PROD, usage='repair'))
ok('D2 copy V2 again: V3 taken → V4', 'V4' in vers, vers)
act('mbom', mb2, 'copy', {'version': 'V2.10'})
vers = [x['version'] for x in rows('mbom', product=PROD, usage='repair')]
ok('D3 a typed minor version is used as typed', 'V2.10' in vers, vers)
good, why = raises(lambda: act('mbom', mb2, 'copy', {'version': 'v3'}), 400)
ok('D4 a version the product already has is refused (case ignored)', good and 'V3' in why.upper(), why)
from smartmom.mdm import material as MAT  # noqa: E402
ok('D5 next version: V2.10 → V2.11, V9 → V10, A → B', (MAT.bump_version('V2.10'), MAT.bump_version('V9'), MAT.bump_version('A')) == ('V2.11', 'V10', 'B'),
   (MAT.bump_version('V2.10'), MAT.bump_version('V9'), MAT.bump_version('A')))
ok('D6 the copy is a draft with the lines', one('mbom', max(x['id'] for x in rows('mbom', product=PROD, usage='repair')))['vstatus'] == 'draft')

# ---------- E times changed ----------
labs = {e: next(f.label for f in BY_NAME[e].fields if f.name == 'md_version') for e in ('material', 'equipment', 'mbom') if e in BY_NAME}
ok('E1 md_version reads "修改次数" (material, equipment, BOM)', set(labs.values()) == {'修改次数'}, labs)
ok('E2 the BOM keeps its own version field', next(f.label for f in BY_NAME['mbom'].fields if f.name == 'version') == '版本')

# ---------- F change history ----------
h = as_user(UA, crud.history_, 'work_order', wo1, user=UA)
ents = {x['entity'] for x in h['items']}
acts_ = {(x['entity'], x['action']) for x in h['items']}
ok('F1 history of a work order: its own entries and its operations\'', {'work_order', 'wo_op'} <= ents, sorted(acts_)[:12])
ok('F2 newest first', [x['id'] for x in h['items']] == sorted((x['id'] for x in h['items']), reverse=True))
dis = [x for x in h['items'] if x['entity'] == 'wo_op' and x['action'] == 'dispatch' and 'assignee' in (x['diff'] or {})]
ok('F3 dispatch shows who it went to by name', dis and any(any(dis_r.get('refs', {}).get('assignee') or []) for dis_r in dis), [d.get('refs') for d in dis][:3])
ok('F4 operations named by their line ("第 N 行") not #id', all(not str(x['name']).startswith('#') for x in h['items'] if x['entity'] == 'wo_op'), [x['name'] for x in h['items']][:6])
h2 = as_user(UA, crud.history_, 'mbom', mb, user=UA)
ok('F5 BOM history includes its lines', any(x['entity'] == 'mbom_line' for x in h2['items']))
dl = mk('mbom_line', {'mbom': mb, 'component': M4, 'qty': 1})
dele('mbom_line', dl)
h2 = as_user(UA, crud.history_, 'mbom', mb, user=UA)
ok('F6 a deleted line still shows (create and delete)', {('mbom_line', 'create'), ('mbom_line', 'delete')} <= {(x['entity'], x['action']) for x in h2['items'] if x['entity_id'] == dl},
   [(x['entity'], x['action'], x['entity_id']) for x in h2['items']][:6])
good, why = raises(lambda: as_user(NOBODY, crud.history_, 'mbom', mb, user=NOBODY), 403)
ok('F7 no read permission on the record: no history', good, why)
with db.engine.begin() as c:          # an entry written by an old version with a secret in clear: the history masks it like the log page
    su = db.get(c, 'sys_user', username='f6b')
    c.execute(audit_t.insert().values(time=db.clock_wall(), user='old', kind='update', action='update', entity='sys_user', entity_id=su['id'],
                                      target=f"sys_user:{su['id']}", diff={'password': ['', 'Secret#123'], 'name': ['乙', '乙二']}, source='ui'))
hs = as_user(ADMIN, crud.history_, 'sys_user', su['id'], user=ADMIN)
leak = json.dumps(hs, ensure_ascii=False, default=str)
ok('F8 secrets never show in history', 'Secret#123' not in leak and '乙二' in leak, leak[:200])
ok('F9 the request parameters of an action are not part of the history', any('body' in (x or {}) for (x,) in [(r['detail'],) for r in audit.query({'entity': 'wo_op', 'action': 'dispatch'}, limit=20)[1]])
   and not any('body' in (x['detail'] or {}) for x in h['items']))
h1 = as_user(UA, crud.history_, 'work_order', wo1, size=1, user=UA)
ok('F10 more entries than asked for: said so', len(h1['items']) == 1 and h1['more'] is True and h['more'] is False, (len(h1['items']), h1['more'], h['more']))
from smartmom.sysadmin import security as SSEC  # noqa: E402
UV = {**UA, '_patterns': None, 'username': 'f6v', 'roles': 'f6view', 'role_list': ['f6view'], 'role': 'f6view', 'perms_extra': ['*']}          # may read everything, is not an administrator
cu = mk('customer', {'code': 'F6-CU', 'name': 'F6 客户', 'phone': '13800001111'})
upd('customer', cu, {'phone': '13900002222'})
mk('mask_rule', {'entity': 'customer', 'field': 'phone', 'method': 'phone', 'status': 'active'})
SSEC._mask_cache['at'] = 0


def hist(u):
    return json.dumps(as_user(u, crud.history_, 'customer', cu, user=u)['items'], ensure_ascii=False, default=str)


hv, ha = hist(UV), hist(ADMIN)
ok('F11 a masked field is masked in the history too (old and new value), not for the administrator',
   '13900002222' not in hv and '13800001111' not in hv and '139****2222' in hv and '13900002222' in ha and '13800001111' in ha, hv[:260])
hid0 = crud.HIDDEN
crud.HIDDEN = lambda e, u: {'phone'} if e == 'customer' and u['role'] == 'f6view' else set()
hv = hist(UV)
crud.HIDDEN = hid0
ok('F12 a field hidden for the role in the form config is not in the history', 'phone' not in hv and '139****' not in hv and 'F6 客户' in hv, hv[:200])
with db.engine.begin() as c:          # a busy factory: thousands of other lines deleted since
    c.execute(audit_t.insert(), [dict(time=db.clock_wall(), user='old', kind='delete', action='delete', entity='mbom_line', entity_id=900000 + i, target=f'mbom_line:{900000 + i}',
                                      diff={'mbom': [900000, None], 'seq': [10, None]}, source='ui') for i in range(2100)])
h2 = as_user(UA, crud.history_, 'mbom', mb, user=UA)
ok('F13 a deleted line is still found after thousands of later deletions elsewhere', {'create', 'delete'} <= {x['action'] for x in h2['items'] if x['entity_id'] == dl})

# ---------- G web ----------
W = os.path.join(ROOT, 'web', 'src')
ep = open(os.path.join(W, 'pages', 'EntityPage.vue'), encoding='utf-8').read()
ok('G1 lines table: two buttons, the rest under More; Edit / Delete always visible', 'kidActs(' in ep and 'moreActs' in ep and "child-edit-" in ep)
ok('G2 one dispatch button (send hidden), recall only before the start', "'wo_op.send': () => false" in ep and "'wo_op.recall'" in ep)
ok('G3 BOM copy asks for the version (suggested)', "'mbom.copy'" in ep and 'suggestVersion' in ep)
ok('G4 record drawer has the history button', '<RecordHistory' in ep)
ok('G5 a new work order offers semi-finished and finished products only', "'work_products'" in ep and ':view="productView(formEntity, f)"' in ep)
cjk = re.compile(r'[\u3400-\u9fff\u3000-\u303f\uff00-\uffef]')
bad = [p for p in ('components/RecordHistory.vue', 'components/RefSelect.vue', 'pages/EntityPage.vue', 'pages/MesDispatch.vue') if cjk.search(open(os.path.join(W, p), encoding='utf-8').read())]
ok('G6 no Chinese characters in the web source (locales only)', not bad, bad)
loc = {L: json.load(open(os.path.join(W, 'locales', f'{L}.json'), encoding='utf-8')) for L in ('zh-CN', 'en', 'vi')}
need_keys = [('recordHistory', 'title'), ('recordHistory', 'more'), ('entityPage', 'createdBy'), ('entityPage', 'moreActs'), ('entityPage', 'newVersion'), ('dicts', 'shown')]
ok('G7 new texts in zh-CN / en / vi', all(loc[L].get(a, {}).get(b) for L in loc for a, b in need_keys), [(L, a, b) for L in loc for a, b in need_keys if not loc[L].get(a, {}).get(b)])

# ---------- H work-order progress, dispatch board ----------
hw = mk('work_order', {'product': PROD, 'route': RT['id'], 'qty': 8})
act('work_order', hw, 'release')
ho = ops(hw)
get_wo = lambda: next(x for x in crud.list_('work_order', Q({'f_id': str(hw)}), user=UA)['items'] if x['id'] == hw)      # noqa: E731
ok('H1 nothing reported yet: 0 done', get_wo()['qty_done'] == 0 and not get_wo()['production_complete'], get_wo()['qty_done'])
LST = lambda **k: [x['id'] for x in crud.list_('work_order', Q({'size': '200', **k}), user=UA)['items']]      # noqa: E731
ok('H1b filters on columns that are not form fields: id, created_at (PostgreSQL does not compare them with text)',
   LST(f_id=str(hw), f_product=str(PROD)) == [hw] and LST(f_id=str(hw), f_product=str(PROD + 100000)) == []
   and hw in LST(f_created_at__from='2000-01-01') and LST(f_created_at__to='2000-01-01 00:00:00') == [])
ok('H1c ... a value that is not a number / a time is refused', *raises(lambda: LST(f_id='abc'), 400))
ok('H1d', *raises(lambda: LST(f_created_at__from='soon'), 400))
raw('wo_op', ho[0]['id'], {'qty_good': 8})
ok('H2 only the first operation reported: still 0 done (operations are not added up)', get_wo()['qty_done'] == 0)
raw('wo_op', ho[-1]['id'], {'qty_good': 5})
ok('H3 done = good quantity of the last operation, for people reporting by hand too', get_wo()['qty_done'] == 5 and not get_wo()['production_complete'])
raw('wo_op', ho[-1]['id'], {'qty_good': 8})
ok('H4 all made: complete, the stored device count is untouched', get_wo()['production_complete'] and not (one('work_order', hw)['qty_done'] or 0), one('work_order', hw)['qty_done'])
ok('H5 the progress board shows the same figure', next(w for w in SPROD.board(user=UA) if w['id'] == hw)['qty_done'] == 8)
raw('wo_op', ho[-1]['id'], {'qty_good': 0})
raw('wo_op', ho[0]['id'], {'qty_good': 0})
with db.engine.begin() as c:          # 520 tasks in front of ours: the board lists 500, the search still has to find it
    filler = db.insert(c, 'work_order', {'code': 'H-FILL', 'product': PROD, 'qty': 1, 'status': 'released', 'priority': -5}, raw=True)
    for i in range(520):
        db.insert(c, 'wo_op', {'work_order': filler, 'seq': i + 1, 'process': ho[0]['process'], 'status': 'waiting', 'qty_plan': 1}, raw=True)
code = one('work_order', hw)['code']
ok('H6 dispatch board: the search looks at every task, not only at the first 500', len(floor.dispatch_list(q=code.lower(), user=UA)['items']) == len(ho))
name = next(m['name'] for m in rows('material', id=PROD))
ok('H7 ... by product name and process too', any(x['wo_code'] == code for x in floor.dispatch_list(q=name, user=UA)['items']) or len(floor.dispatch_list(q=name, user=UA)['items']) == 500)
seen = {x['mtype'] for x in crud.list_('material', Q({'view': 'work_products'}), size=200, user=UA)['items']}
ok('H8 products for a work order: semi-finished and finished only', seen and seen <= {'semi', 'fg'}, seen)

# ---------- J numbering rules for batches / serial numbers, pick lists ----------
from smartmom import schema as SCH  # noqa: E402
from smartmom.wm import common as WK  # noqa: E402
with db.engine.begin() as c:
    db.insert(c, 'code_rule', {'entity': 'fb6_lot_rule', 'name': 'J 批号规则', 'segments': [{'type': 'const', 'value': 'ZQJ-'}, {'type': 'seq', 'width': 3}],
                               'status': 'active'})
    db.insert(c, 'code_rule', {'entity': 'fb6_lot_off', 'name': 'J 停用规则', 'segments': [{'type': 'const', 'value': 'ZQK-'}, {'type': 'seq', 'width': 3}],
                               'status': 'disabled'})
    j1 = WK.rule_code(c, 'fb6_lot_rule', 'wm_misc_in', {}, 'mat_lot', 'lot')
    j2 = WK.rule_code(c, 'J 批号规则', 'wm_misc_in', {}, 'mat_lot', 'lot')
    j3 = WK.rule_code(c, 'no-such-rule', 'wm_misc_in', {}, 'mat_lot', 'lot')
    j4 = WK.rule_code(c, 'fb6_lot_off', 'wm_misc_in', {}, 'mat_lot', 'lot')
ok('J1 batch-number rule found by its document type', j1 == 'ZQJ-001', j1)
ok('J2 ... and by its name', j2 == 'ZQJ-001', j2)
ok('J3 unknown or disabled rule: falls back to document number + line', j3 is None and j4 is None, (j3, j4))
fl = {f.name: f for f in SCH.BY_NAME['wo_op'].fields}
ok('J4 station group of an operation: open list (station groups, workstation codes)', fl['station_group'].pick == 'values'
   and 'workstation.group' in SCH.VALUE_SRC.get('wo_op.station_group', []))
fl = {f.name: f for f in SCH.BY_NAME['wm_misc_in'].fields}
ok('J5 batch rule of a misc receipt: lists the numbering rules', fl['lot_rule'].pick == 'values' and SCH.VALUE_SRC.get('wm_misc_in.lot_rule') == ['code_rule.name'])
with db.engine.connect() as c:
    opts = {x['value'] for x in crud._value_options(c, 'wm_misc_in.lot_rule', NOBODY)}
ok('J6 ... active rules only, also for people who cannot open the numbering rules', 'J 批号规则' in opts and 'J 停用规则' not in opts, sorted(opts)[:8])

passed = sum(1 for _, x in results if x)
print(f'\n{passed}/{len(results)} passed')
sys.exit(0 if passed == len(results) else 1)
