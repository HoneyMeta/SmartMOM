"""Offline assets check (no server needed): python tests/offline_assets_check.py

SmartMOM must work without internet: no script, style sheet or font may be loaded from a public CDN at run time. Scans the code the
product ships - smartmom/ (Python, templates, static files, message catalogues), web/src, web/index.html, web/public and, when it has been
built, web/dist - and fails on:
  A  a public CDN / web-font / analytics host anywhere in that code (cdn.jsdelivr.net, unpkg.com, cdnjs, fonts.googleapis.com ...)
  B  an asset load from an absolute http(s) URL: <script src=http...>, <link href=http...>, @import / url() of http..., importScripts,
     dynamic import() or new Worker() of http..., element.src = 'http...'
  C  local copies that are referenced but missing: /vendor/... files under web/public/vendor, /api/docs/static/... files of the bundled
     Swagger UI
  D  a bundled third-party file without its licence text next to it
  E  the API docs page and its two files are served by the app itself (in-process, temporary database)
Not flagged: links shown to users, placeholders, demo data and user-configured endpoints (ERP, webhooks, LLM):
they are not asset loads.
"""
import asyncio
import os
import re
import sys
import tempfile

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
fails = 0


def ok(name, cond, detail=''):
    global fails
    print(('PASS ' if cond else 'FAIL ') + name + ('' if cond else '  -> ' + str(detail)[:900]), flush=True)
    fails += 0 if cond else 1


CDN_HOSTS = ('cdn.jsdelivr.net', 'fastly.jsdelivr.net', 'unpkg.com', 'cdnjs.cloudflare.com', 'ajax.googleapis.com', 'fonts.googleapis.com',
             'fonts.gstatic.com', 'code.jquery.com', 'stackpath.bootstrapcdn.com', 'maxcdn.bootstrapcdn.com', 'cdn.bootcdn.net', 'cdn.bootcss.com',
             'cdn.staticfile.org', 'cdn.staticfile.net', 'lib.baomitu.com', 'cdn.skypack.dev', 'esm.sh', 'ga.jspm.io', 'use.fontawesome.com',
             'kit.fontawesome.com', 'at.alicdn.com', 'g.alicdn.com', 'npm.elemecdn.com', 'unpkg.zhimg.com', 'cdn.tailwindcss.com', 'polyfill.io',
             'cdn.npmmirror.com', 'registry.npmmirror.com', 'www.googletagmanager.com', 'www.google-analytics.com', 'hm.baidu.com')
CDN = re.compile('|'.join(re.escape(h) for h in CDN_HOSTS), re.I)
LOADS = [re.compile(p, re.I) for p in (
    r"""<script[^>]*\ssrc\s*=\s*["']?https?://""", r"""<link[^>]*\shref\s*=\s*["']?https?://""", r"""@import\s+(url\()?\s*["']?https?://""",
    r"""url\(\s*["']?https?://""", r"""importScripts\(\s*["']https?://""", r"""\bimport\(\s*["']https?://""", r"""\.src\s*=\s*["']https?://""",
    r"""new\s+(Shared)?Worker\(\s*["']https?://""")]
EXTS = ('.py', '.js', '.mjs', '.css', '.html', '.vue', '.ts', '.json', '.webmanifest', '.svg')
TREES = ['smartmom', 'web/src', 'web/index.html', 'web/public'] + (['web/dist'] if os.path.isdir(os.path.join(ROOT, 'web', 'dist')) else [])


def files():
    for t in TREES:
        p0 = os.path.join(ROOT, t)
        if os.path.isfile(p0):
            yield p0
            continue
        for d, dn, fs in os.walk(p0):
            dn[:] = [x for x in dn if x not in ('__pycache__', 'node_modules')]
            for f in fs:
                if f.endswith(EXTS):
                    yield os.path.join(d, f)


cdn_hits, load_hits, scanned = [], [], 0
for f in files():
    s = open(f, encoding='utf-8', errors='replace').read()
    scanned += 1
    rel = os.path.relpath(f, ROOT).replace(os.sep, '/')
    for m in CDN.finditer(s):
        cdn_hits.append(f'{rel}: ...{s[max(0, m.start() - 60):m.end() + 40]}...'.replace('\n', ' '))
    for rx in LOADS:
        for m in rx.finditer(s):
            load_hits.append(f'{rel}: ...{s[max(0, m.start() - 40):m.end() + 60]}...'.replace('\n', ' '))
print(f'scanned {scanned} files in {", ".join(TREES)}')
ok('A no public CDN / web-font / analytics host in the shipped code', not cdn_hits, cdn_hits[:10])
ok('B no asset loaded from an absolute http(s) URL', not load_hits, load_hits[:10])

VENDOR = os.path.join(ROOT, 'web', 'public', 'vendor')
refs = set()
for t in ('web/src', 'smartmom'):
    for d, dn, fs in os.walk(os.path.join(ROOT, t)):
        dn[:] = [x for x in dn if x != '__pycache__']
        for f in fs:
            if f.endswith(('.py', '.vue', '.ts', '.js')) and 'static' not in d.split(os.sep):
                refs |= set(re.findall(r"""['"(]/vendor/([A-Za-z0-9._\-]+)""", open(os.path.join(d, f), encoding='utf-8', errors='replace').read()))
missing = sorted(r for r in refs if not os.path.isfile(os.path.join(VENDOR, r)))
ok('C1 every /vendor/... file referenced in the code is in web/public/vendor', refs and not missing, (sorted(refs), missing))
from smartmom.erp import integration as INTEG  # noqa: E402
docs_refs = re.findall(r'/api/docs/static/([A-Za-z0-9._\-]+)', INTEG.SWAGGER)
ok('C2 the API docs page loads only the bundled Swagger UI files, and they exist', docs_refs and set(docs_refs) <= set(INTEG.SWAGGER_FILES)
   and all(os.path.isfile(os.path.join(INTEG.SWAGGER_DIR, n)) for n in INTEG.SWAGGER_FILES) and 'http' not in re.sub(r'https?://www\.w3\.org', '', INTEG.SWAGGER)
   and 'validatorUrl: null' in INTEG.SWAGGER, docs_refs)
lic_missing = []
for n in os.listdir(VENDOR):
    if n.endswith('.js'):
        stem = re.split(r'-\d', n, maxsplit=1)[0]
        if not any(x.startswith(stem) and 'LICENSE' in x for x in os.listdir(VENDOR)):
            lic_missing.append(n)
if not os.path.isfile(os.path.join(INTEG.SWAGGER_DIR, 'LICENSE')):
    lic_missing.append('swagger-ui-dist LICENSE')
ok('D every bundled third-party script has its licence text next to it', not lic_missing, lic_missing)

# E: served by the app itself
TMP = tempfile.mkdtemp(prefix='hm_offline_')
os.environ.update({'MOM_DATA': TMP, 'HM_DATA': TMP})
os.environ.setdefault('MOM_LANG', 'zh')
from smartmom import db  # noqa: E402
db.init('sqlite:///' + os.path.join(TMP, 'mes.db').replace(os.sep, '/'))
from smartmom.app import build_app  # noqa: E402
APP = build_app()


def get(path):
    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': 'GET', 'scheme': 'http', 'path': path, 'raw_path': path.encode(),
             'query_string': b'', 'headers': [(b'host', b'mom.local')], 'client': ('127.0.0.1', 50000), 'server': ('mom.local', 80), 'root_path': ''}
    res = {'status': 500, 'body': b'', 'type': ''}
    msgs = [{'type': 'http.request', 'body': b'', 'more_body': False}]

    async def receive():          # the request, then no disconnect (a file response listens for one while it streams)
        if msgs:
            return msgs.pop(0)
        await asyncio.sleep(3600)
        return {'type': 'http.disconnect'}

    async def send(m):
        if m['type'] == 'http.response.start':
            res['status'] = m['status']
            res['type'] = dict(m.get('headers') or []).get(b'content-type', b'').decode()
        elif m['type'] == 'http.response.body':
            res['body'] += m.get('body', b'')
    asyncio.run(APP(scope, receive, send))
    return res


page, css, js, nope = get('/api/docs'), get('/api/docs/static/swagger-ui.css'), get('/api/docs/static/swagger-ui-bundle.js'), get('/api/docs/static/x.js')
ok('E /api/docs and its CSS / JS come from this server (200, right types); other names 404', page['status'] == 200 and b'/api/docs/static/swagger-ui-bundle.js' in page['body']
   and b'cdn.' not in page['body'] and css['status'] == 200 and 'css' in css['type'] and len(css['body']) > 100000 and js['status'] == 200
   and 'javascript' in js['type'] and len(js['body']) > 1000000 and nope['status'] == 404, (page['status'], len(css['body']), css['type'], len(js['body']), js['type'], nope['status']))
print()
print('ALL PASS' if not fails else f'{fails} FAILED')
sys.exit(1 if fails else 0)
