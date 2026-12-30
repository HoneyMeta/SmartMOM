"""Operation log (module filter, record names, retention with archive), favourites of the menu, role reset, plain copy.
No server and no model needed:

    python tests/operation_log_check.py

A role reset: only the admin account, or any administrator where no account is called admin
B operation log: module filter, names of the records, keep forever by default; with a retention period older entries are archived and removed,
  the hash chain still verifies, and removing entries any other way is still caught
C favourites: per user, on the server, not touched by the home layout; right-click Copy gives the text only
"""
import gzip
import json
import os
import sys
import tempfile
from datetime import timedelta

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix='hm_oplog_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ['MOM_DEMO'] = '1'
os.environ['MOM_DEMO_LANG'] = 'zh'
os.environ['MOM_LANG'] = 'zh'
URL = os.environ.get('CHECK_DB') or 'sqlite:///' + os.path.join(TMP, 'mes.db').replace(os.sep, '/')

import sqlalchemy as sa  # noqa: E402
from fastapi import HTTPException  # noqa: E402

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
from smartmom.schema import BY_NAME, audit_t  # noqa: E402
from smartmom.services import admin as SADM  # noqa: E402
from smartmom.services import home as SHOME  # noqa: E402

with db.engine.begin() as c:
    ADMIN = {**db.get(c, 'sys_user', username='admin'), 'role_list': ['admin'], 'role': 'admin'}
    if not db.get(c, 'sys_user', username='oplog'):
        db.insert(c, 'sys_user', {'username': 'oplog', 'name': '甲', 'roles': 'admin', 'active': True}, raw=True)
    UA = {**db.get(c, 'sys_user', username='oplog'), 'role_list': ['admin'], 'role': 'admin'}


def do(fn, *a):
    with context.acting(UA, 'ui'):
        return fn(*a, user=UA)


# entries to look at: a BOM with one line added and deleted again
with db.engine.connect() as c:
    prod, comp = [r[0] for r in c.execute(sa.text("SELECT id FROM material WHERE mtype = 'fg' ORDER BY id LIMIT 1"))] + [
        r[0] for r in c.execute(sa.text("SELECT id FROM material WHERE mtype = 'raw' ORDER BY id LIMIT 1"))]
mb = do(crud.create, 'mbom', {'product': prod, 'version': 'V77', 'base_qty': 1, 'usage': 'repair'})['id']
ln = do(crud.create, 'mbom_line', {'mbom': mb, 'component': comp, 'qty': 1})['id']
do(crud.delete_, 'mbom_line', ln)

# ---------- A role reset ----------
good, why = raises(lambda: SADM.roles_reset('planner', user=UA), 403)
ok('A1 another administrator cannot reset a built-in role', good, why)
r = SADM.roles_reset('planner', user=ADMIN)
ok('A2 the admin account can', r is not None)
ok('A2b the roles page asks the server who may', SADM.roles_list(user=ADMIN)['can_reset'] is True and SADM.roles_list(user=UA)['can_reset'] is False)
with db.engine.begin() as c:          # an installation whose administrator has another account name
    db.update(c, 'sys_user', ADMIN['id'], {'active': False}, raw=True)
ok('A2c no active account called admin: any administrator can, other roles cannot', SADM.roles_reset('planner', user=UA) is not None and SADM.roles_list(user=UA)['can_reset'] is True
   and raises(lambda: SADM.roles_reset('planner', user={**UA, 'role_list': ['planner'], 'role': 'planner'}), 403)[0])
with db.engine.begin() as c:
    db.update(c, 'sys_user', ADMIN['id'], {'active': True}, raw=True)
vue = open(os.path.join(ROOT, 'web', 'src', 'pages', 'AdminRoles.vue'), encoding='utf-8').read()
ok('A3 the button follows the server and asks first', 'cur.builtin && canReset' in vue and 'resetConfirm' in vue)

# ---------- B operation log ----------
MOD = BY_NAME['mbom'].module
total, rws = audit.query({'module': MOD}, limit=200)
ok('B1 module filter: only objects of that module', total and all(BY_NAME[x['entity']].module == MOD for x in rws) and 'mbom_line' in {x['entity'] for x in rws},
   {x['entity'] for x in rws})
outs = [SADM._audit_out(x) for x in audit.query({'entity': 'mbom_line'}, limit=20)[1]]
SADM._audit_names(outs)
ok('B2 log rows carry the record name (deleted ones from their last values)', outs and all(o.get('name') or o['action'] not in ('create', 'update', 'delete') for o in outs),
   [(o['action'], o.get('name')) for o in outs][:5])
fc = SADM.audit_facets(user=ADMIN)
ok('B3 facets list the modules', fc.get('modules') and all('name' in m for m in fc['modules']), fc.get('modules', [])[:4])
ok('B4 nothing purged by default (keep forever)', audit.purge()['count'] == 0)
v0 = audit.verify()
ok('B5 chain intact before', v0['ok'] and v0['purged'] == 0, v0)
good, why = raises(lambda: SADM.audit_retention_put({'keep_days': 10}, user=ADMIN), 400)
ok('B6 fewer than 30 days refused', good, why)
good, why = raises(lambda: SADM.audit_retention_put({'keep_days': 'x'}, user=ADMIN), 400)
ok('B7 not a number refused', good, why)
SADM.audit_retention_put({'keep_days': 30}, user=ADMIN)
keep = SADM.audit_retention_get(user=ADMIN)
ok('B8 30 days saved; the first entry has a plain time', keep['keep_days'] == 30 and len(str(keep['oldest'])) == 19, keep)
with db.engine.connect() as c:
    n_before = c.execute(sa.select(sa.func.count()).select_from(audit_t)).scalar()


def guarded():
    try:
        with db.engine.begin() as c:
            c.execute(sa.text('DELETE FROM audit_log WHERE seq = (SELECT max(seq) FROM audit_log)'))
    except Exception as ex:   # noqa: BLE001
        return 'audit_log' in str(ex)
    return False


on0 = audit._guard_on


def boom(c):
    raise RuntimeError('disk full')


audit._guard_on = boom
try:
    audit.purge(now=db.clock_wall() + timedelta(days=45))
    failed = False
except RuntimeError:
    failed = True
audit._guard_on = on0
with db.engine.connect() as c:
    n_after = c.execute(sa.select(sa.func.count()).select_from(audit_t)).scalar()
ok('B17 a cleanup that fails half way leaves everything as it was: entries and the append-only guard', failed and n_after == n_before and guarded(), (failed, n_before, n_after))
res = audit.purge(now=db.clock_wall() + timedelta(days=45))          # everything is "older than 30 days" 45 days from now
ok('B9 purge removes the expired entries', res['count'] > 0 and res['count'] >= n_before - 3, (res.get('count'), n_before))
with gzip.open(res['file'], 'rt', encoding='utf-8') as f:
    arch = [json.loads(x) for x in f]
ok('B10 ... after archiving them as they were (numbers and hashes)', len(arch) == res['count'] and arch[0]['seq'] >= 1 and arch[-1]['seq'] == res['upto_seq'] and arch[-1]['hash'],
   (len(arch), res['upto_seq']))
v1 = audit.verify()
ok('B11 the chain still verifies, from the first remaining entry', v1['ok'] and v1['purged'] == res['upto_seq'], v1)
with db.engine.connect() as c:
    pr = c.execute(sa.select(audit_t.c.detail).where(audit_t.c.kind == 'audit_purge')).scalar()
ok('B12 the cleanup itself is logged (rows, last number, its hash, file)', pr and pr.get('upto_seq') == res['upto_seq'] and pr.get('rows') == res['count'], pr)
ok('B13 once a day: running again right away does nothing', audit.purge_due() == 0)
with db.engine.begin() as c:          # someone deletes the oldest remaining entry behind the system's back
    audit._guard_off(c)
    first = c.execute(sa.select(sa.func.min(audit_t.c.seq))).scalar()
    c.execute(sa.text('DELETE FROM audit_log WHERE seq = :s'), {'s': first})
    audit._guard_on(c)
v2 = audit.verify()
ok('B14 deleting old entries without a cleanup record is still caught', not v2['ok'] and '删除' in (v2['problem'] or {}).get('reason', ''), v2.get('problem'))
ok('B15 the append-only guard is back after a cleanup', guarded())
SADM.audit_retention_put({'keep_days': 0}, user=ADMIN)
ok('B16 0 = keep forever again', audit.purge(now=db.clock_wall() + timedelta(days=400))['count'] == 0)

# ---------- C favourites, copy ----------
r = SHOME.prefs_fav({'fav': [{'p': '/e/material', 'l': '物料'}, {'p': '/e/material', 'l': 'x'}, {'p': 'javascript:alert(1)'}, {'p': '/mes/dispatch', 'l': '任务派工'}]}, user=UA)
ok('C1 favourites: paths only, no duplicates, order kept', [x['p'] for x in r['fav']] == ['/e/material', '/mes/dispatch'], r)
SHOME.prefs_put({'order': ['kpi'], 'hidden': []}, user=UA)
ok('C2 saving the home layout keeps the favourites', [x['p'] for x in SHOME.prefs_get(user=UA).get('fav', [])] == ['/e/material', '/mes/dispatch'])
SHOME.prefs_reset(user=UA)
ok('C3 restoring the default home layout keeps them too', len(SHOME.prefs_get(user=UA).get('fav', [])) == 2 and not SHOME.prefs_get(user=UA).get('order'))
ok('C4 favourites are per user', not SHOME.prefs_get(user=ADMIN).get('fav'))
W = os.path.join(ROOT, 'web', 'src')
side = open(os.path.join(W, 'layout', 'SideNav.vue'), encoding='utf-8').read()
favts = open(os.path.join(W, 'layout', 'favs.ts'), encoding='utf-8').read()
ok('C5 side menu: star on items, favourites on top, saved on the server', '/api/home/prefs/fav' in favts and 'nav-fav' in side and 'toggleFav' in side)
ai = open(os.path.join(W, 'ai', 'index.ts'), encoding='utf-8').read()
layer = open(os.path.join(W, 'ai', 'AiLayer.vue'), encoding='utf-8').read()
ok('C6 favourites are never saved over a list that was not loaded; a failed save goes back and says so', 'if (!favs.loaded) return false;' in favts and 'Object.assign(favs, before); return false;' in favts and side.count("$t('sideNav.favFailed')") == 2)
ok('C7 right-click Copy: the selected text exactly, no "text: / page:" lines', 'if (it.copy) return it.copy;' in ai and 'copy: s.toString().trim()' in layer
   and "`${k}: ${v}`" not in ai.split('function textOf')[1].split('async function copyText')[0])
ep = open(os.path.join(W, 'pages', 'EntityPage.vue'), encoding='utf-8').read()

passed = sum(1 for _, x in results if x)
print(f'\n{passed}/{len(results)} passed')
sys.exit(0 if passed == len(results) else 1)
