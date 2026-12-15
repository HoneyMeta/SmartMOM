"""Presentation mode: python tests/present_check.py
No server or model needed (a temporary SQLite database for the C part).

A  narration (smartmom/present/narration.json)
   A1 the main route: 60-80 steps in chapters, unique ids, every step has a title, narration and 3-5 key points, ai steps flagged
   A2 every main-route step opens an existing page: its path is a route of web/src/router.ts or a page of the menus
   A3 every anchor a step points at exists in web/src (data-test / data-tour / data-sys / data-grp / data-path, CSS classes used)
   A4 runtime picks name existing entities, fields and enum values; "to" templates use fields of the entity
   A5 the full-route sentences have every key web/src/tour/present/present.ts reads
B  full route coverage (python port of present.ts fullGuide over the parsed menus)
   B1 by system: every page of SYSTEMS gets exactly one page step, after an intro step for its system and its group
   B2 by domain: every page of NAV gets a page step (grouped by NAV group / section), same page set as B1
   B3 menu pages without a description in pages.json fall back to the generic sentence: listed as a warning (add them to pages.json)
C  backend
   C1 state: off by default; PUT merges and validates (route, step ids, collapsed, scale 0.8-1.6, unknown keys ignored); per user
   C2 the table comes from migration v0870 (schema check passes); state survives a new connection
   C3 /api/present/content over HTTP: not served as application/json (the response language filter leaves the Chinese narration alone),
      zh-TW converted to Traditional, en keeps Chinese; /api/present/state needs a sign-in
D  frontend
   D1 every present.* key used in web/src exists in en / zh-CN / zh-TW / vi
   D2 no CJK in web/src/tour/present (the narration comes from the server); the page /system/present is in both menus and the router
"""
import asyncio
import io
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
PRES = os.path.join(ROOT, 'smartmom', 'present')
fails = 0


def ok(name, cond, detail=''):
    global fails
    print(('PASS ' if cond else 'FAIL ') + name + ('' if cond else '  -> ' + str(detail)[:600]))
    fails += 0 if cond else 1


def read(*p):
    return io.open(os.path.join(*p), encoding='utf-8').read()


N = json.loads(read(PRES, 'narration.json'))
PAGES = json.loads(read(PRES, 'pages.json'))
MAIN = N['main']
STEPS = [(ch, s) for ch in MAIN['chapters'] for s in ch['steps']]

# ───────────────────────── A: narration ─────────────────────────
ids = [s['id'] for _, s in STEPS]
ok('A1 main route has 60-80 steps in chapters', 60 <= len(STEPS) <= 80 and len(MAIN['chapters']) >= 8, (len(STEPS), len(MAIN['chapters'])))
ok('A1 step ids are unique', len(ids) == len(set(ids)), [i for i in ids if ids.count(i) > 1])
bad = [s['id'] for _, s in STEPS if not (s.get('title') and len(s.get('say', '')) >= 30 and 3 <= len(s.get('points') or []) <= 5
                                        and all((p if isinstance(p, str) else p.get('text')) for p in s['points']))]
ok('A1 every step has a title, a narration paragraph and 3-5 key points', not bad, bad)
ok('A1 the AI steps are flagged (the panel reminds the presenter to switch AI on)', any(s.get('ai') for _, s in STEPS))
chap = ' '.join(ch['title'] for ch in MAIN['chapters'])
ok('A1 chapters: opening, systems, production, warehouse, quality, industry templates, AI assistant, scan stations, closing',
   all(k in chap for k in ('开场', '系统', '生产', '仓库', '质量', '行业模板', 'AI 助手', '扫码工位', '总结')), chap)

router = read(WEB, 'router.ts')
patterns = ['/' + p.strip('/') for p in re.findall(r"\{ path: '([^']*)'", router)]
nav_src, sys_src = read(WEB, 'layout', 'nav.ts'), read(WEB, 'layout', 'navSystems.ts')
nav_body = nav_src[nav_src.index('export const NAV'):nav_src.index('export const ALL_NAV')]
NAV_PATHS = re.findall(r"\{ path: '([^']+)'", nav_body)


def route_ok(path):
    p = path.split('?')[0]
    if path in NAV_PATHS or p in NAV_PATHS:
        return True
    for pat in patterns:
        rx = '^' + re.sub(r':\w+\??', '[^/]+', pat.replace('?', '')) + '$'
        if re.match(rx, p) or (pat == '/' and p == '/'):
            return True
    return False


ok('A2 every main-route step opens an existing page', all(route_ok(s['route']) for _, s in STEPS),
   [s['route'] for _, s in STEPS if not route_ok(s['route'])])

SRC = ''
for dp, dn, fn in os.walk(WEB):
    for f in fn:
        if f.endswith(('.vue', '.ts')):
            SRC += read(dp, f) + '\n'
# data-test values built at run time (:data-test="'pack-' + p.code", `scada-card-${v.code}`) -> their prefixes
DYN = set(re.findall(r""":data-test="'([\w-]+)' \+""", SRC)) | set(re.findall(r""":data-test="`([\w-]+)\$\{""", SRC))


def anchors(t, out):
    if t is None:
        return
    if isinstance(t, list):
        for x in t:
            anchors(x, out)
        return
    if isinstance(t, dict):
        if 'tour' in t:
            out.append(('tour', t['tour']))
        for k in ('sel', 'unless', 'if'):
            if t.get(k):
                anchors(t[k], out)
        return
    for kind, op, val in re.findall(r'\[data-(test|tour|sys|grp|path)(\^?=)"?([\w\-/.]+)"?\]', t):
        out.append((kind + ('^' if op == '^=' else ''), val))
    for cls in re.findall(r'\.([a-z][\w-]+)', re.sub(r'\[[^\]]*\]', '', t)):
        out.append(('class', cls))


def anchor_ok(kind, val):
    if kind == 'tour':
        return f'data-tour="{val}"' in SRC
    if kind == 'test':
        return f'data-test="{val}"' in SRC or f"'{val}'" in SRC or any(val.startswith(d) and len(val) > len(d) for d in DYN)
    if kind == 'test^':
        return f"'{val}" in SRC or f'data-test="{val}' in SRC or f'`{val}' in SRC
    if kind == 'sys^':
        return val.rstrip('_') in sys_src
    if kind == 'sys':
        return f"key: '{val}'" in sys_src
    if kind == 'grp':
        return f"g('{val}'" in sys_src or f"key: '{val}'" in nav_src
    if kind == 'tour^':
        return f'data-tour="{val}' in SRC
    if kind == 'class':
        return val.startswith('el-') or re.search(r'class="[^"]*\b' + re.escape(val) + r'\b', SRC) is not None or f"'{val}'" in SRC
    return True


missing = []
for _, s in STEPS:
    found = []
    anchors(s.get('target'), found)
    anchors(s.get('click'), found)
    for p in s['points']:
        if isinstance(p, dict):
            anchors(p.get('target'), found)
            anchors(p.get('click'), found)
    missing += [(s['id'], k, v) for k, v in found if not anchor_ok(k, v)]
ok('A3 every anchor of the main route exists in web/src', not missing, missing[:12])

from smartmom.schema import ENTITIES  # noqa: E402
EMAP = {e.name: e for e in ENTITIES}
bad = []
for _, s in STEPS:
    pk = s.get('pick')
    if not pk:
        continue
    e = EMAP.get(pk.get('entity'))
    if not e:
        bad.append((s['id'], 'entity', pk.get('entity')))
        continue
    fields = {f.name: f for f in e.fields}
    for w in pk.get('where') or []:
        for k, v in w.items():
            f = fields.get(k)
            if not f or (getattr(f, 'enum', None) and v not in f.enum):
                bad.append((s['id'], k, v))
    for k in re.findall(r'\{(\w+)\}', pk.get('to', '')):
        if k != 'id' and k not in fields:
            bad.append((s['id'], 'to', k))
    if not pk.get('none'):
        bad.append((s['id'], 'none', 'no hint for when nothing is found'))
ok('A4 runtime picks: entities, filter fields / enum values and "to" fields exist, each says what to do when nothing is found',
   not bad and any(s.get('pick') for _, s in STEPS), bad)

pres_ts = read(WEB, 'tour', 'present', 'present.ts')
F = N['full']
need_page = set(re.findall(r'\bT\.(\w+)', pres_ts))
need_full = set(re.findall(r'\bF\.(\w+)\.(\w+)', pres_ts))
miss = sorted(k for k in need_page if k not in F['page']) + sorted(f'{a}.{b}' for a, b in need_full if b not in F.get(a, {}))
ok('A5 full-route sentences cover every key present.ts reads', need_page and not miss, miss)

# ───────────────────────── B: full route coverage ─────────────────────────
zh = json.loads(read(WEB, 'locales', 'zh-CN.json'))


def T(k):
    a, b = k.split('.', 1)
    return zh.get(a, {}).get(b, k)


SYS = []          # [(key, label, [(gkey, glabel, [paths])])]
for line in sys_src[sys_src.index('export const SYSTEMS'):sys_src.index('export const SYS_OF_GROUP')].split('\n'):
    m = re.match(r"  \{ key: '(\w+)', label: \$t\('([\w.]+)'\)", line)
    if m:
        SYS.append((m.group(1), T(m.group(2)), []))
        continue
    m = re.match(r"\s+g\('(\w+)', \$t\('([\w.]+)'\)", line)
    if m:
        SYS[-1][2].append((m.group(1), T(m.group(2)), []))
        continue
    m = re.match(r"\s+[cx]\('([^']+)'", line)
    if m:
        SYS[-1][2][-1][2].append(m.group(1))
pinned = re.findall(r"'([^']+)'", re.search(r'SYS_PINNED: string\[\] = \[([^\]]*)\]', sys_src).group(1))


def full_by_system():
    steps = [('start', None)] + [('p:' + p, p) for p in pinned]
    for key, _, groups in SYS:
        steps.append(('s:' + key, None))
        for gk, _, items in groups:
            steps.append((f'g:{key}:{gk}', None))
            steps += [('p:' + p, p) for p in items]
    return steps + [('end', None)]


fs = full_by_system()
pages_sys = [p for _, p in fs if p]
all_sys = pinned + [p for _, _, gs in SYS for _, _, items in gs for p in items]
ok('B1 by system: every page gets exactly one page step', sorted(pages_sys) == sorted(all_sys) and len(set(pages_sys)) == len(pages_sys),
   (len(pages_sys), len(all_sys)))
order_ok = True
for i, (sid, p) in enumerate(fs):          # a kit without static groups (injection, assembly) only has its runtime "template data" group
    if sid.startswith('s:') and not fs[i + 1][0].startswith(('g:', 's:', 'end')):
        order_ok = False
    if sid.startswith('g:') and not fs[i + 1][1]:
        order_ok = False
ok('B1 by system: each system opens with its intro, then group intro, then its pages', order_ok and fs[0][0] == 'start' and fs[-1][0] == 'end')
dom = []
for gk, body in re.findall(r"\{ key: '(\w+)', label: [^\n]*items: \[(.*?)\n  \] \}", nav_body, re.S):
    if gk == 'home':
        continue
    dom += re.findall(r"\{ path: '([^']+)'", body)
home_items = re.findall(r"\{ path: '([^']+)'", re.search(r"\{ key: 'home'.*?\] \}", nav_body, re.S).group(0))
ok('B2 by domain: every NAV page gets a page step (home group pages first)', set(dom + home_items) == set(NAV_PATHS) and set(NAV_PATHS) == set(all_sys),
   sorted(set(NAV_PATHS) ^ set(dom + home_items))[:10])
nodesc = [p for p in all_sys if not (PAGES.get(p) or {}).get('do')]
if nodesc:
    print(f'WARN B3 {len(nodesc)} menu pages have no description and get the generic sentence: {nodesc[:10]}')
else:
    ok('B3 every menu page has a description in pages.json', True)

# ───────────────────────── C: backend ─────────────────────────
TMP = tempfile.mkdtemp(prefix='hm_present_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ.setdefault('MOM_LANG', 'zh')
from smartmom import auth, db, seed  # noqa: E402
db.init('sqlite:///' + os.path.join(TMP, 'mes.db').replace('\\', '/'))
from smartmom.app import build_app  # noqa: E402
APP = build_app()
from smartmom.present import api as PA  # noqa: E402
import sqlalchemy as sa  # noqa: E402
with db.engine.begin() as c:
    seed.ensure_users(c, only_admin=True)
    db.insert(c, 'sys_user', {'username': 'op1', 'name': 'op1', 'roles': 'operator', 'active': True, 'password_hash': auth.hash_pw('pw123456')})
with db.engine.connect() as c:
    st0 = PA.get_state(c, 'admin')
ok('C1 off by default', st0 == {'enabled': False, 'route': 'main', 'steps': {}, 'prefs': {}}, st0)
with db.engine.begin() as c:
    a = PA.save_state(c, 'admin', {'enabled': True, 'route': 'full', 'steps': {'main': 'prod-wo', 'full': 'p:/e/material', 'bogus': 'x'},
                                   'prefs': {'collapsed': True, 'scale': 9, 'other': 1}, 'junk': 1})
    b = PA.save_state(c, 'admin', {'route': 'nope', 'enabled': 'yes', 'steps': {'main': ''}, 'prefs': {'scale': 'big'}})
ok('C1 PUT merges and validates', a == {'enabled': True, 'route': 'full', 'steps': {'main': 'prod-wo', 'full': 'p:/e/material'}, 'prefs': {'collapsed': True, 'scale': 1.6}}
   and b == {'enabled': True, 'route': 'full', 'steps': {'full': 'p:/e/material'}, 'prefs': {'collapsed': True, 'scale': 1.6}}, (a, b))
with db.engine.connect() as c:
    again, other = PA.get_state(c, 'admin'), PA.get_state(c, 'op1')
ok('C2 state survives a new connection and is per user', again == b and other['enabled'] is False, (again, other))
from smartmom.migrations import versions  # noqa: E402
revs = [r for r, _ in versions()]
ok('C2 migration v0870 creates the table (the start-up schema check passed)', '0870' in revs and 'present_state' in sa.inspect(db.engine).get_table_names(), revs[-3:])


class _Client:
    """Minimal ASGI call (no httpx on B, so no TestClient)."""

    def call(self, method, path, headers=None, body=b''):
        hdrs = [(k.lower().encode(), str(v).encode()) for k, v in (headers or {}).items()] + [(b'content-type', b'application/json'),
                                                                                             (b'content-length', str(len(body)).encode())]
        path, _, qs = path.partition('?')
        scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': method, 'scheme': 'http', 'path': path, 'raw_path': path.encode(),
                 'query_string': qs.encode(), 'headers': hdrs, 'client': ('127.0.0.1', 50000), 'server': ('127.0.0.1', 80), 'root_path': ''}
        msgs = [{'type': 'http.request', 'body': body, 'more_body': False}]
        out = {'status': 500, 'body': b'', 'headers': {}}

        async def receive():
            return msgs.pop(0) if msgs else {'type': 'http.disconnect'}

        async def send(m):
            if m['type'] == 'http.response.start':
                out['status'] = m['status']
                out['headers'] = {k.decode().lower(): v.decode() for k, v in m.get('headers', [])}
            elif m['type'] == 'http.response.body':
                out['body'] += m.get('body', b'')
        asyncio.run(APP(scope, receive, send))
        return out


cl = _Client()
tok = json.loads(cl.call('POST', '/api/login', body=json.dumps({'username': 'op1', 'password': 'pw123456'}).encode())['body'])['token']
H = {'Authorization': 'Bearer ' + tok}
res = {lg: cl.call('GET', '/api/present/content', {**H, 'X-Lang': lg}) for lg in ('zh-CN', 'zh-TW', 'en')}
got = {lg: json.loads(r['body']) for lg, r in res.items()}
t0 = lambda d: d['routes']['main']['chapters'][0]['title']  # noqa: E731
ok('C3 content: served (not as application/json), zh-TW converted, en keeps the Chinese narration',
   all(r['status'] == 200 and not r['headers'].get('content-type', '').startswith('application/json') for r in res.values())
   and t0(got['zh-CN']) == MAIN['chapters'][0]['title'] and t0(got['en']) == t0(got['zh-CN']) and t0(got['zh-TW']) != t0(got['zh-CN'])
   and got['en']['pages']['/e/material'] == PAGES['/e/material'], {lg: (r['status'], r['headers'].get('content-type'), t0(got[lg])) for lg, r in res.items()})
r1 = cl.call('PUT', '/api/present/state', H, json.dumps({'enabled': True, 'steps': {'main': 'qc-ncr'}}).encode())
r2 = cl.call('GET', '/api/present/state', H)
r3 = cl.call('GET', '/api/present/state')
ok('C3 /api/present/state over HTTP (operator role) and 401 without a sign-in', r1['status'] == 200 and json.loads(r2['body'])['steps'] == {'main': 'qc-ncr'}
   and r3['status'] == 401, (r1['status'], r2['body'][:200], r3['status']))

# ───────────────────────── D: frontend ─────────────────────────
used = set(re.findall(r"\$t\('present\.(\w+)'", SRC))
locs = {lg: json.loads(read(WEB, 'locales', lg + '.json')).get('present', {}) for lg in ('en', 'zh-CN', 'zh-TW', 'vi')}
miss = [f'{lg}:{k}' for lg, d in locs.items() for k in used if k not in d]
ok('D1 every present.* key used in web/src exists in en / zh-CN / zh-TW / vi', used and not miss, miss[:10])
CJK = re.compile(r'[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]')
cjk = [f for f in os.listdir(os.path.join(WEB, 'tour', 'present')) if CJK.search(read(WEB, 'tour', 'present', f))]
ok('D2 no CJK in web/src/tour/present (narration comes from the server)', not cjk, cjk)
ok('D2 /system/present is in both menus and the router', "path: '/system/present'" in nav_body and "c('/system/present')" in sys_src and "path: 'system/present'" in router)

print(f'{"ALL PASS" if not fails else str(fails) + " FAILED"}')
sys.exit(1 if fails else 0)
