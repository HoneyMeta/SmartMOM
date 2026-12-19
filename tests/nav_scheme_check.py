"""Menu schemes "by system" (default) / "by domain": python tests/nav_scheme_check.py
No server or model needed (a temporary SQLite database for the B part).

A  scheme data (web/src/layout/nav.ts NAV vs navSystems.ts SYSTEMS)
   A1 the set of page paths is identical across the two schemes (nothing excluded); A2 every page appears exactly once in the system scheme;
   A3 every $t key of navSystems.ts exists in en / zh-CN / zh-TW; A4 system keys are unique and SYS_OF_GROUP covers every
   group of NAV; A5 kit systems name existing packs / modules and every module-gated page (MODULE_OF) sits in a kit with that module;
   A8 a page NAV lists under different names gets an explicit label or has a NAV group in its own system (no name taken from another system)
B  backend
   B1 nav_scheme setting: default system (server and web agree), MOM_NAV_SCHEME=domain sets it at start, PUT validates; B3 industry template preview / apply give the change list (menus via modules, new options, data rows with list
   links, reports, KPIs, demo plant in one sentence); applying stores it in the history (batch) and re-applying is recorded too;
   B4 nav_content(): links to the data an applied template created (the kit's "Template data" menu group)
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
WEB = os.path.join(ROOT, 'web', 'src')
fails = 0


def ok(name, cond, detail=''):
    global fails
    print(('PASS ' if cond else 'FAIL ') + name + ('' if cond else '  -> ' + str(detail)[:400]))
    fails += 0 if cond else 1


def read(*p):
    return open(os.path.join(*p), encoding='utf-8').read()


# ───────────────────────── A: scheme data ─────────────────────────
nav_src = read(WEB, 'layout', 'nav.ts')
sys_src = read(WEB, 'layout', 'navSystems.ts')
body = nav_src[nav_src.index('export const NAV'):nav_src.index('export const ALL_NAV')]
old_paths = re.findall(r"\{ path: '([^']+)'", body)
groups_old = re.findall(r"\{ key: '(\w+)', label:", body)
new_items = re.findall(r"^\s+([cx])\('([^']+)'", sys_src, re.M)
pinned = re.findall(r"'([^']+)'", re.search(r'SYS_PINNED: string\[\] = \[([^\]]*)\]', sys_src).group(1))
new_paths = pinned + [p for _, p in new_items]
ok('A0 parsed both schemes', len(old_paths) > 600 and len(new_items) > 600, (len(old_paths), len(new_items)))
ok('A1 same set of page paths in both schemes', set(old_paths) == set(new_paths),
   {'only by domain': sorted(set(old_paths) - set(new_paths))[:20], 'only by system': sorted(set(new_paths) - set(old_paths))[:20]})
dup = sorted({p for p in new_paths if new_paths.count(p) > 1})
ok('A2 every page exactly once in the system scheme', not dup, dup)
loc = {lg: json.load(open(os.path.join(WEB, 'locales', lg + '.json'), encoding='utf-8')) for lg in ('en', 'zh-CN', 'zh-TW')}
keys = sorted(set(re.findall(r"\$t\('(\w+)\.(\w+)'\)", sys_src)))
miss = [f'{lg}:{a}.{b}' for lg, d in loc.items() for a, b in keys if b not in d.get(a, {})]
ok('A3 labels of the system scheme exist in en / zh-CN / zh-TW', keys and not miss, miss[:10])
sys_keys = re.findall(r"^  \{ key: '(\w+)', label: \$t\('navSys\.s_", sys_src, re.M)
ok('A4 system keys are unique', sys_keys and len(sys_keys) == len(set(sys_keys)), sys_keys)
sog = dict(re.findall(r"(\w+): '(\w+)'", sys_src[sys_src.index('SYS_OF_GROUP'):]))
ok('A4 SYS_OF_GROUP maps every NAV group to a system', set(sog) == set(groups_old) and set(sog.values()) <= set(sys_keys),
   (sorted(sog), groups_old))
# kit systems: packs / modules exist; module-gated pages live in the kit of their module
from smartmom.impl import packs as P  # noqa: E402
allp = P.load_all()
mods = {m for pk in allp.values() for m in pk.get('modules') or []}
kits = {k: (re.findall(r"'(\w+)'", a), re.findall(r"'(\w+)'", b)) for k, a, b in re.findall(r"key: '(\w+)',[^\n]*kit: \{ packs: \[([^\]]*)\], modules: \[([^\]]*)\] \}", sys_src)}
ok('A5 four kit systems (injection, machining, assembly, foundry)', len(kits) == 4, kits)
ok('A5 kit packs / modules exist', all(p in allp for k in kits.values() for p in k[0]) and all(m in mods for k in kits.values() for m in k[1]), kits)
ok('A5 every industry pack has a kit system', {c for c, pk in allp.items() if pk.get('kind') == 'industry' and not pk.get('_local')} <= {p for k in kits.values() for p in k[0]})
module_of = dict(re.findall(r"'([^']+)': '(\w+)'", nav_src[nav_src.index('MODULE_OF'):nav_src.index('export interface NavGroup')]))
sys_of_path = {}
cur = None
for line in sys_src.split('\n'):
    m = re.match(r"  \{ key: '(\w+)'", line)
    if m:
        cur = m.group(1)
    m = re.match(r"\s+[cx]\('([^']+)'", line)
    if m:
        sys_of_path[m.group(1)] = cur
bad = [(p, m, sys_of_path.get(p)) for p, m in module_of.items() if m not in (kits.get(sys_of_path.get(p)) or ((), ()))[1]]
ok('A5 module-gated pages (MODULE_OF) sit in the kit system of their module', not bad, bad)
# a page NAV lists under different names: without its own label it takes the name of its NAV group in the same system (nav.ts sysItem)
names_of, gk = {}, None
for line in body.split('\n'):
    m = re.match(r"  \{ key: '(\w+)', label:", line)
    gk = m.group(1) if m else gk
    for p, lb in re.findall(r"\{ path: '([^']+)', label: (\$t\('[\w.]+'\)|'[^']*')", line):
        names_of.setdefault(p, []).append((sog.get(gk), lb))
labeled = set(re.findall(r"^\s+[cx]\('([^']+)', ", sys_src, re.M))
bad = [(p, sys_of_path.get(p), o) for p, o in names_of.items() if len({lb for _, lb in o}) > 1 and p in sys_of_path and p not in labeled
       and sys_of_path[p] not in {s for s, _ in o}]
ok('A8 a page with different names in NAV has a label or a NAV group in its own system', not bad and 'b?.sysLabels[s.key]' in nav_src, bad or 'nav.ts sysItem() ignores sysLabels')

# ───────────────────────── B: backend ─────────────────────────
TMP = tempfile.mkdtemp(prefix='hm_navscheme_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ.setdefault('MOM_LANG', 'zh')
os.environ.pop('MOM_NAV_SCHEME', None)
from smartmom import db, seed  # noqa: E402
db.init('sqlite:///' + os.path.join(TMP, 'mes.db').replace('\\', '/'))
from smartmom.app import build_app  # noqa: E402
build_app()
P.install()
from fastapi import HTTPException  # noqa: E402
from smartmom.sysadmin import api as SA  # noqa: E402
with db.engine.begin() as c:
    seed.ensure_users(c, only_admin=True)
ADMIN = {'username': 'admin', 'name': 'admin', 'role_list': ['admin'], 'roles': 'admin'}

with db.engine.connect() as c:
    ok('B1 menu scheme defaults to system (no MOM_NAV_SCHEME, nothing stored)', SA._nav_scheme(c) == {'scheme': 'system', 'env': ''}, SA._nav_scheme(c))
ok('B1 web default is the same (nav.ts NAV_DEFAULT, used for the cached and the unknown value)',
   SA.NAV_DEFAULT == 'system' and re.search(r"export const NAV_DEFAULT: NavScheme = 'system';", nav_src) is not None
   and 'scheme: asScheme(lsGet(SCHEME_KEY))' in nav_src and 'navState.scheme = asScheme(s)' in nav_src, SA.NAV_DEFAULT)
os.environ['MOM_NAV_SCHEME'] = 'domain'
SA.nav_scheme_from_env()
ok('B1 MOM_NAV_SCHEME=domain sets it at start', SA.nav_scheme(ADMIN) == {'scheme': 'domain', 'env': 'domain'}, SA.nav_scheme(ADMIN))
os.environ.pop('MOM_NAV_SCHEME')
r = SA.set_nav_scheme({'scheme': 'system'}, ADMIN)
ok('B1 PUT switches back', r['scheme'] == 'system', r)
try:
    SA.set_nav_scheme({'scheme': 'tree'}, ADMIN)
    ok('B1 unknown scheme refused', False)
except HTTPException as ex:
    ok('B1 unknown scheme refused', ex.status_code == 400, ex.detail)

pv = P.preview(['assembly'], demo=True, user=ADMIN)
ch = pv.get('changes') or {}
ok('B3 preview ok with a change list', pv['ok'] and ch, pv.get('error'))
ok('B3 modules (menus) listed', 'assembly' in ch.get('modules', []), ch.get('modules'))
en = {e['path']: e['options'] for e in ch.get('enums', [])}
ok('B3 new dropdown options per field', 'process.ptype' in en and 'pressfit' in en['process.ptype'], list(en))
dat = ch.get('data', [])
proc = next((d for d in dat if d['entity'] == 'process' and d['pack_code'] == 'assembly' and not d['demo']), None)
ok('B3 data rows: entity, created count, list link', proc and proc['create'] == 8 and proc['path'].startswith('/e/process'), proc)
dc = next((d for d in dat if d['entity'] == 'defect_code' and not d['demo']), None)
ok('B3 list link narrowed to the template rows (shared code prefix)', dc and dc['path'] == '/e/defect_code?q=AS-D', dc)
lk = P.data_link('defect_code', [{'code': 'X1', 'category': '装配'}, {'code': 'Y2', 'category': 'assembly'}])
ok('B3 list link narrowed by a template option (value or its name)', lk == '/e/defect_code?f_category=assembly', lk)
ok('B3 demo rows marked as demo', any(d['demo'] and d['entity'] == 'work_order' for d in dat), [(d['entity'], d['demo']) for d in dat][:30])
demo = (ch.get('demo') or [{}])[0]
ok('B3 demo plant in one sentence: name, master rows, work orders', demo.get('plant') and demo.get('work_orders') == 2 and demo.get('master_rows') > 50, demo)
ok('B3 reports and KPIs listed', len([x for x in ch.get('reports', []) if x['pack'] == 'assembly']) == 2 and len([k for k in ch.get('kpis', []) if k['pack'] == 'assembly']) == 5,
   (ch.get('reports'), ch.get('kpis')))
ok('B3 preview leaves no history', not P.history(), P.history())

r = P.apply(['injection'], demo=False, user=ADMIN)
ok('B3 apply returns the change list', r.get('changes', {}).get('data') and r.get('batch'), list(r))
h = P.history()
first = [x for x in h if (x.get('summary') or {}).get('changes')]
ok('B3 history rows share the batch, one carries the change list', h and all((x.get('summary') or {}).get('batch') == r['batch'] for x in h) and len(first) == 1, h)
rep_ids = [x['id'] for x in r['changes']['reports'] if x.get('id') and x['pack'] == 'injection']
ok('B3 applied reports carry their id (link to the report designer)', len(rep_ids) == 3, r['changes']['reports'])
r2 = P.apply(['injection'], demo=False, user=ADMIN)
h2 = P.history()
ok('B3 re-applying is recorded too (nothing new created; the base template is not listed again)', len({(x.get('summary') or {}).get('batch') for x in h2}) == 2
   and sum(d['create'] for d in r2['changes']['data']) == 0 and r2['changes']['packs'] == ['injection'],
   [(x['pack'], (x.get('summary') or {}).get('batch')) for x in h2])

nc = P.nav_content()
inj = nc.get('injection') or []
ok('B4 template data links for the kit menu', any(i['kind'] == 'data' and i['entity'] == 'process' and i['path'].startswith('/e/process') for i in inj)
   and any(i['kind'] == 'report' and i['path'].startswith('/impl/reports?id=') for i in inj), inj)
ok('B4 the base template has no kit group', 'common' not in nc, list(nc))
# B5 the count is what still exists (operations deleted, the menu still said 9)
from smartmom import crud as _crud  # noqa: E402
import sqlalchemy as sa  # noqa: E402
import urllib.parse as _up  # noqa: E402
_it = next((i for i in inj if i['kind'] == 'data' and i['count'] > 1 and '?' in i['path']), None)
ok('B5 a data link with a filter and several records', _it is not None, inj)
if _it:
    _u = _up.urlsplit(_it['path'])
    _ent = _u.path.rsplit('/', 1)[-1]
    _q, _conds, _t = _crud.build_query(_ent, dict(_up.parse_qsl(_u.query)))
    with db.engine.begin() as _c:
        _ids = [r[0] for r in _c.execute(sa.select(_t.c.id).where(*_conds)).all()]
        _c.execute(_t.delete().where(_t.c.id == _ids[-1]))
    _after = next(i for i in P.nav_content()['injection'] if i['kind'] == 'data' and i['path'] == _it['path'])
    ok('B5 after deleting one record the menu count drops by one; tpl_count still says what the template made',
       _after['count'] == _it['count'] - 1 and _after['tpl_count'] == _it['tpl_count'], (_it, _after, len(_ids)))
    with db.engine.begin() as _c:
        _c.execute(_t.delete().where(_t.c.id.in_(_ids)))
    _gone = next(i for i in P.nav_content()['injection'] if i['kind'] == 'data' and i['path'] == _it['path'])
    ok('B5 all of them deleted: the menu says 0', _gone['count'] == 0, _gone)

print('FAILED' if fails else 'ALL PASS', fails)
sys.exit(1 if fails else 0)
