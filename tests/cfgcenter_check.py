"""业务配置中心（smartmom/cfgcenter）回归测试：不需要启动服务、不需要大模型。

    python tests/cfgcenter_check.py

A 编码规则（固定值 / 分隔符 / 字段值 / 日期 / 流水，按前缀分别流水，停用回到内置格式，校验）
B 打印（默认模板带明细、自定义模板循环与公司名、印章、打印页接口）
C 字典（给选项字段加选项、停用、行业模板刷新后仍在）
D 批量修改（逐条走校验规则，失败的单列）
E 列表视图（个人 / 共享、删除权限）
F 统一身份认证 OIDC（跳转带 PKCE / nonce、浏览器绑定 cookie、按认证源 + sub 绑定账号、同名账号默认不关联、自动建账号、
  伪造 state / 缺 cookie、id_token 核对、回跳地址限本站、client_secret 只写不读）
"""
import json
import os
import sys
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix='hm_cfgcenter_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ.setdefault('MOM_LANG', 'zh')
URL = 'sqlite:///' + os.path.join(TMP, 'mes.db').replace('\\', '/')

import asyncio  # noqa: E402

from fastapi import HTTPException  # noqa: E402

from smartmom import db, seed  # noqa: E402

results = []


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, str(detail)[:300])


def raises(fn, code=400):
    try:
        fn()
    except HTTPException as ex:
        return ex.status_code == code, ex.detail
    return False, 'no error'


db.init(URL)
from smartmom.app import build_app  # noqa: E402
APP = build_app()
from smartmom import auth, crud  # noqa: E402
from smartmom.cfgcenter import api as CA, core  # noqa: E402
from smartmom.impl import packs  # noqa: E402

with db.engine.begin() as c:
    seed.ensure_users(c, only_admin=True)
    ADMIN = dict(db.get(c, 'sys_user', username='admin'))
    core.seed_seg_types(c)
ADMIN.update({'role': 'admin', 'role_list': ['admin']})


def asgi(method, path, headers=None):
    hdrs = [(k.lower().encode(), str(v).encode()) for k, v in (headers or {}).items()]
    path, _, qs = path.partition('?')
    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': method, 'scheme': 'http', 'path': path, 'raw_path': path.encode(),
             'query_string': qs.encode(), 'headers': hdrs + [(b'host', b'mom.local')], 'client': ('127.0.0.1', 50000), 'server': ('mom.local', 80), 'root_path': ''}
    msgs = [{'type': 'http.request', 'body': b'', 'more_body': False}]
    out = {'status': 500, 'body': b'', 'headers': {}}

    async def receive():
        return msgs.pop(0) if msgs else {'type': 'http.disconnect'}

    async def send(m):
        if m['type'] == 'http.response.start':
            out['status'] = m['status']
            out['headers'] = {k.decode().lower(): v.decode() for k, v in m.get('headers') or []}
        elif m['type'] == 'http.response.body':
            out['body'] += m.get('body', b'')
    asyncio.run(APP(scope, receive, send))
    return out


# ── A 编码规则 ──
with db.engine.begin() as c:
    s1 = db.insert(c, 'supplier', {'code': 'S01', 'name': '甲'})
    s2 = db.insert(c, 'supplier', {'code': 'S02', 'name': '乙'})
    m1 = db.insert(c, 'material', {'code': 'M01', 'name': '铝锭'})
segs = [{'type': 'const', 'value': 'CG'}, {'type': 'sep', 'value': '-'}, {'type': 'field', 'field': 'supplier'}, {'type': 'sep', 'value': '-'},
        {'type': 'date', 'format': 'yyMM'}, {'type': 'seq', 'width': 4}]
rr = crud.create('code_rule', {'entity': 'purchase_order', 'name': '采购订单编号', 'segments': segs}, user=ADMIN)['id']
ym = db.clock.now().strftime('%y%m')
codes = [db.get(db.engine.connect(), 'purchase_order', crud.create('purchase_order', {'supplier': s}, user=ADMIN)['id'])['code'] for s in (s1, s1, s2)]
ok('A1 按规则出号：CG-供应商编码-年月-4 位流水', codes[0] == f'CG-S01-{ym}0001' and codes[1] == f'CG-S01-{ym}0002', codes)
ok('A2 前缀不同（供应商不同）各自流水', codes[2] == f'CG-S02-{ym}0001', codes[2])
with db.engine.connect() as c:
    r = db.get(c, 'code_rule', rr)
ok('A3 规则预览 / 示例单号 / 归零周期自动算', r['pattern_text'].startswith('CG-') and r['reset'] == '每月' and r['sample'].startswith('CG-'), (r['pattern_text'], r['reset'], r['sample']))
crud.update_('code_rule', rr, {'status': 'disabled'}, user=ADMIN)
core._rules['at'] = None
c4 = db.get(db.engine.connect(), 'purchase_order', crud.create('purchase_order', {'supplier': s1}, user=ADMIN)['id'])['code']
ok('A4 停用后回到内置格式', c4.startswith('PO'), c4)
r_, d = raises(lambda: crud.create('code_rule', {'entity': 'sales_order', 'name': '两个流水', 'segments': [{'type': 'seq'}, {'type': 'seq'}]}, user=ADMIN))
ok('A5 两个流水段的规则存不进去', r_, d)
meta = CA.code_meta(user=ADMIN)
ok('A6 编码段类型 5 种 + 有自动编号的单据', len(meta['types']) == 5 and any(e['name'] == 'purchase_order' for e in meta['entities']))

# ── B 打印 ──
with db.engine.begin() as c:
    db.set_setting(c, 'company', '某汽车零部件有限公司', '')
    po = db.insert(c, 'purchase_order', {'supplier': s1, 'status': 'draft', 'remark': '<b>急</b>'})
    for i, q in enumerate((10, 5)):
        db.insert(c, 'po_line', {'purchase_order': po, 'seq': i + 1, 'material': m1, 'qty': q, 'price': 2.5})
    h = core.render_print(c, 'purchase_order', po, None, ADMIN)
ok('B1 默认模板：表头字段、供应商显示名、明细两行、HTML 转义', '甲' in h and h.count('铝锭') == 2 and '&lt;b&gt;' in h and '采购明细' in h, len(h))
tok_ = 'cd' * 12
os.makedirs(os.path.join(TMP, 'cf_files'), exist_ok=True)
open(os.path.join(TMP, 'cf_files', tok_), 'wb').write(b'\x89PNG\r\n\x1a\nfake')
t1 = crud.create('print_template', {'entity': 'purchase_order', 'name': '采购订单（简）', 'is_default': True, 'stamp': {'name': 'seal.png', 'token': tok_},
                                    'html': '<h1>{{company}}</h1><p>{{code}} {{supplier__label}} {{status}}</p><ul>{{#lines}}<li>{{_no}}. {{material__label}} × {{qty}}</li>{{/lines}}</ul>'},
                 user=ADMIN)['id']
with db.engine.connect() as c:
    h2 = core.render_print(c, 'purchase_order', po, db.get(c, 'print_template', t1), ADMIN)
ok('B2 自定义模板：公司名、引用显示名、选项显示名、明细循环', '某汽车零部件有限公司' in h2 and '1. M01 铝锭 × 10' in h2 and '2. M01 铝锭 × 5' in h2 and '草稿' in h2, h2[:200])
ok('B3 印章（内嵌图片）', 'class="stamp br"' in h2 and 'data:image/png;base64,' in h2)
res = asgi('GET', f'/api/cfg/print/purchase_order/{po}', {'Authorization': 'Bearer ' + auth.make_token(ADMIN)})
ok('B4 打印页接口：用默认模板，带自动打印', res['status'] == 200 and '某汽车零部件有限公司' in res['body'].decode() and 'window.print' in res['body'].decode(), res['status'])
ok('B5 模板列表', [t['name'] for t in CA.print_templates('purchase_order', user=ADMIN)['items']] == ['采购订单（简）'])

# ── C 字典 ──
from smartmom.schema import BY_NAME  # noqa: E402
mt = next(f for f in BY_NAME['material'].fields if f.name == 'mtype')
di = crud.create('dict_item', {'path': 'material.mtype', 'key': 'tool', 'label': '工装'}, user=ADMIN)['id']
ok('C1 字典加选项：物料类型多了“工装”', mt.enum.get('tool') == '工装')
packs.refresh_enums()
ok('C2 行业模板刷新选项后仍在', mt.enum.get('tool') == '工装')
d = next(x for x in CA.dicts(user=ADMIN)['items'] if x['path'] == 'material.mtype')
ok('C3 字典页：选项来源（内置 / 字典）', any(o['key'] == 'tool' and o['source'] == 'dict' for o in d['options']) and any(o['key'] == 'raw' and o['source'] == 'builtin' for o in d['options']))
crud.update_('dict_item', di, {'active': False}, user=ADMIN)
ok('C4 停用后不在下拉里列（名称留着给已有记录显示；内置的不受影响）', 'tool' in (mt.hide or []) and mt.enum.get('tool') == '工装'
   and 'raw' in mt.enum and 'raw' not in (mt.hide or []))

# ── D 批量修改 ──
with db.engine.begin() as c:
    ids = [db.insert(c, 'material', {'code': f'B{i}', 'name': f'批量{i}', 'price': 1}) for i in range(3)]
crud.create('validation_rule', {'name': 'B2 不许改单价', 'entity': 'material', 'expression': 'code <> "B2" or price = 1', 'trigger': 'save', 'level': 'error', 'message': 'B2 锁价'},
            user=ADMIN)
r = CA.batch_update('material', {'ids': ids, 'values': {'price': 9.9}}, user=ADMIN)
with db.engine.connect() as c:
    ps = [db.get(c, 'material', i)['price'] for i in ids]
ok('D1 批量改：逐条走校验规则，失败的单列', r['ok'] == 2 and len(r['failed']) == 1 and r['failed'][0]['error'] == 'B2 锁价' and ps == [9.9, 9.9, 1], (r['msg'], ps))
r_, d = raises(lambda: CA.batch_update('material', {'ids': list(range(1, 600)), 'values': {'price': 1}}, user=ADMIN))
ok('D2 超过上限（500）→ 400', r_, d)

# ── E 列表视图 ──
OP = {'username': 'op1', 'role_list': ['operator'], 'roles': 'operator', 'role': 'operator'}
v1 = CA.view_save({'entity': 'material', 'name': '我的原料', 'config': {'filters': {'mtype': 'raw'}, 'cols': ['code', 'name']}}, user=OP)['id']
r_, d = raises(lambda: CA.view_save({'entity': 'material', 'name': '共享', 'shared': True}, user=OP), 403)
ok('E1 操作工能存个人视图，不能存共享视图', v1 and r_, d)
v2 = CA.view_save({'entity': 'material', 'name': '全厂原料', 'shared': True, 'config': {}}, user=ADMIN)['id']
ok('E2 看得到：自己的 + 共享的', {v['name'] for v in CA.views('material', user=OP)['items']} == {'我的原料', '全厂原料'})
r_, d = raises(lambda: CA.view_delete(v2, user=OP), 403)
ok('E3 不能删别人的共享视图', r_, d)

# ── F 统一身份认证 ──
import base64  # noqa: E402
import hashlib  # noqa: E402

CODES = {}       # 访问令牌 → userinfo
IDT = {}         # 授权码 → id_token 里的声明（没有就不发 id_token）
FORMS = []       # 令牌接口收到的表单


def b64(b):
    return base64.urlsafe_b64encode(b).decode().rstrip('=')


class IdP(BaseHTTPRequestHandler):
    def _json(self, obj, st=200):
        b = json.dumps(obj).encode()
        self.send_response(st)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        base = f'http://127.0.0.1:{self.server.server_port}'
        if self.path.startswith('/.well-known/openid-configuration'):
            return self._json({'issuer': base, 'authorization_endpoint': base + '/auth', 'token_endpoint': base + '/token', 'userinfo_endpoint': base + '/userinfo'})
        if self.path.startswith('/userinfo'):
            t = self.headers.get('Authorization', '')[7:]
            return self._json(CODES.get(t, {}))
        self._json({}, 404)

    def do_POST(self):
        form = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers['Content-Length'])).decode()))
        FORMS.append(form)
        if self.path == '/token' and form.get('client_secret') == 's3cret':
            out = {'access_token': 'AT-' + form['code'], 'token_type': 'Bearer'}
            if form['code'] in IDT:
                out['id_token'] = b64(b'{"alg":"none"}') + '.' + b64(json.dumps(IDT[form['code']]).encode()) + '.'
            return self._json(out)
        self._json({'error': 'invalid_client'}, 401)

    def log_message(self, *a):
        pass


srv = HTTPServer(('127.0.0.1', 0), IdP)
threading.Thread(target=srv.serve_forever, daemon=True).start()
iss = f'http://127.0.0.1:{srv.server_port}'
with db.engine.begin() as c:
    db.insert(c, 'sso_provider', {'code': 'corp', 'name': '集团统一认证', 'ptype': 'oidc', 'issuer': iss, 'client_id': 'mom', 'client_secret': 's3cret', 'scopes': 'openid profile',
                                  'username_claim': 'preferred_username', 'name_claim': 'name', 'auto_create': False, 'default_roles': 'operator', 'status': 'active'})
    db.insert(c, 'sys_user', {'username': 'zhang', 'name': '张工', 'roles': 'engineer', 'active': True})


def set_provider(**vals):
    with db.engine.begin() as c:
        db.update(c, 'sso_provider', db.get(c, 'sso_provider', code='corp')['id'], vals, raw=True)


def start(redirect='/quality'):
    """点"统一身份认证登录"：→ (IdP 地址的参数, 浏览器拿到的 cookie 值, 响应)。"""
    r = asgi('GET', '/api/sso/corp/login?' + urllib.parse.urlencode({'redirect': redirect}))
    loc = r['headers'].get('location', '')
    ck = r['headers'].get('set-cookie', '')
    return dict(urllib.parse.parse_qsl(urllib.parse.urlparse(loc).query)), ck.split(';', 1)[0].split('=', 1)[-1], r


def finish(code, qs, ck, cookie=True):
    """IdP 带着授权码跳回来：→ (回跳地址, # 后面的参数)。"""
    r = asgi('GET', '/api/sso/corp/callback?' + urllib.parse.urlencode({'code': code, 'state': qs['state']}), headers={'cookie': f'mom_sso={ck}'} if cookie else None)
    loc = r['headers'].get('location', '')
    return loc, dict(urllib.parse.parse_qsl(urllib.parse.urlparse(loc).fragment))


def login_as(code, claims, redirect='/quality', idt=None):
    qs, ck, _ = start(redirect)
    CODES['AT-' + code] = claims
    if idt is not None:
        IDT[code] = {'iss': iss, 'aud': 'mom', 'nonce': qs.get('nonce'), 'sub': claims.get('sub'), 'exp': 4102444800, **idt}
    return finish(code, qs, ck)


ok('F1 登录页拿得到认证源', CA.sso_providers()['items'] == [{'code': 'corp', 'name': '集团统一认证'}])
qs, ck, r = start()
sc = r['headers'].get('set-cookie', '').lower()
ok('F2 跳 IdP：带 client_id / redirect_uri / state / nonce / PKCE(S256)，浏览器拿到只发往 /api/sso/ 的 HttpOnly cookie',
   r['status'] == 302 and r['headers']['location'].startswith(iss + '/auth') and qs['client_id'] == 'mom' and qs['redirect_uri'] == 'http://mom.local/api/sso/corp/callback'
   and qs.get('state') and qs.get('nonce') and qs.get('code_challenge_method') == 'S256' and len(qs.get('code_challenge', '')) == 43
   and 'mom_sso=' in sc and 'httponly' in sc and 'path=/api/sso/' in sc and 'samesite=lax' in sc, r['headers'].get('location', '')[:160])
CODES['AT-c1'] = {'sub': '1', 'preferred_username': 'zhang', 'name': '张工'}
loc, fr = finish('c1', qs, ck)
ok('F3 系统里已有同名账号、认证源没开"关联同名账号"（默认）→ 不自动关联', 'sso_error=' in loc and 'sso_token' not in loc, loc[:160])
set_provider(link_existing=True)
FORMS.clear()
qs, ck, _ = start()
loc, fr = finish('c1', qs, ck)
ok('F4 开了"关联同名账号"：换令牌、关联并登录；令牌在 # 后面（不在查询参数里），带回原页面',
   loc.startswith('/login#') and fr.get('redirect') == '/quality' and auth.read_token(fr.get('sso_token', '')) == 'zhang'
   and 'sso_token' not in urllib.parse.urlparse(loc).query, loc[:100])
ok('F5 PKCE：令牌接口收到的 code_verifier 和发出去的 code_challenge 对得上',
   FORMS and b64(hashlib.sha256(FORMS[-1].get('code_verifier', '').encode()).digest()) == qs['code_challenge'], FORMS[-1:])
with db.engine.connect() as c:
    ll = db.rows(c, 'login_log', username='zhang')
    bound = db.rows(c, 'sso_identity', provider='corp', username='zhang')
ok('F6 记登录日志（来源 sso）并绑定外部身份（认证源 + sub）', ll and ll[-1]['result'] == 'ok' and ll[-1]['reason'] == 'sso:corp'
   and [b['subject'] for b in bound] == ['1'], (ll[-1:], bound))
loc, fr = login_as('c1b', {'sub': '1', 'preferred_username': 'zhang-renamed', 'name': '张工'})
ok('F7 已绑定的外部身份在 IdP 里改了账号名 → 仍然登成绑定的账号', auth.read_token(fr.get('sso_token', '')) == 'zhang', loc[:100])
loc, fr = login_as('c9', {'sub': '9', 'preferred_username': 'zhang', 'name': '冒名'})
ok('F8 另一个外部身份自称 zhang（zhang 已绑定 sub=1）→ 拒绝，即使开了"关联同名账号"', 'sso_error=' in loc and 'sso_token' not in loc, loc[:160])
set_provider(link_existing=False)
loc, fr = login_as('c10', {'sub': '10', 'preferred_username': 'admin', 'name': '冒名'})
with db.engine.connect() as c:
    ll = db.rows(c, 'login_log', username='admin')
ok('F9 IdP 里有人把账号名起成 admin（默认设置）→ 不会登成本地 admin，并记失败日志', 'sso_error=' in loc and 'sso_token' not in loc
   and ll and ll[-1]['result'] != 'ok', loc[:160])
loc, fr = login_as('c2', {'sub': '2', 'preferred_username': 'newbie', 'name': '新人'})
ok('F10 系统里没有这个账号（没开自动建）→ 回登录页带错误', 'sso_error=' in loc, loc[:120])
set_provider(auto_create=True)
loc, fr = login_as('c2b', {'sub': '2', 'preferred_username': 'newbie', 'name': '新人'})
with db.engine.connect() as c:
    nu = db.get(c, 'sys_user', username='newbie')
    nb = db.rows(c, 'sso_identity', provider='corp', subject='2')
ok('F11 开了自动建账号：建账号（默认角色）、绑定并登录', nu and nu['roles'] == 'operator' and nu['name'] == '新人' and fr.get('sso_token')
   and [b['username'] for b in nb] == ['newbie'])
qs, ck, _ = start()
CODES['AT-c3'] = {'sub': '1', 'preferred_username': 'zhang'}
bad = qs['state'][:-2] + ('00' if not qs['state'].endswith('00') else '11')
loc, fr = finish('c3', {**qs, 'state': bad}, ck)
ok('F12 伪造的 state → 拒绝', 'sso_error=' in loc and 'sso_token' not in loc, loc[:120])
loc, fr = finish('c3', qs, ck, cookie=False)
ok('F13 回调没带发起登录时的 cookie（授权码被塞给了别人的浏览器）→ 拒绝', 'sso_error=' in loc and 'sso_token' not in loc, loc[:120])
qs2, ck2, _ = start()
loc, fr = finish('c3', qs, ck2)
ok('F14 cookie 是另一次登录的 → 拒绝', 'sso_error=' in loc and 'sso_token' not in loc, loc[:120])
loc, fr = finish('c3', qs, qs['state'])
ok('F15 拿 state 冒充 cookie → 拒绝（两者签名用途不同）', 'sso_error=' in loc and 'sso_token' not in loc, loc[:120])
loc, fr = login_as('c4', {'sub': '1', 'preferred_username': 'zhang'}, idt={})
ok('F16 带 id_token 且 iss / aud / nonce / sub 都对 → 登录', auth.read_token(fr.get('sso_token', '')) == 'zhang', loc[:100])
loc, fr = login_as('c5', {'sub': '1', 'preferred_username': 'zhang'}, idt={'nonce': 'other'})
ok('F17 id_token 的 nonce 不对 → 拒绝', 'sso_error=' in loc and 'sso_token' not in loc, loc[:120])
loc, fr = login_as('c6', {'sub': '1', 'preferred_username': 'zhang'}, idt={'aud': 'someone-else'})
ok('F18 id_token 不是发给本系统的（aud 不对）→ 拒绝', 'sso_error=' in loc and 'sso_token' not in loc, loc[:120])
loc, fr = login_as('c7', {'sub': '1', 'preferred_username': 'zhang'}, idt={'sub': '99'})
ok('F19 userinfo 的 sub 和 id_token 的不一致 → 拒绝', 'sso_error=' in loc and 'sso_token' not in loc, loc[:120])
loc, fr = login_as('c8', {'sub': '1', 'preferred_username': 'zhang'}, redirect='//evil.example/x')
ok('F20 回跳地址只许本站相对路径（//evil.example → /）', fr.get('redirect') == '/' and fr.get('sso_token'), loc[:120])
with db.engine.connect() as c:
    pid = db.get(c, 'sso_provider', code='corp')['id']
item = crud.get_('sso_provider', pid, user=ADMIN)['item']
r = asgi('GET', '/api/e/sso_provider', headers={'authorization': 'Bearer ' + auth.make_token(ADMIN)})
lst = [x for x in json.loads(r['body'] or b'{}').get('items', []) if x['id'] == pid]
ok('F21 client_secret 只写不读：详情、列表都只显示 ******', item.get('client_secret') == crud.MASK and lst and lst[0].get('client_secret') == crud.MASK, item.get('client_secret'))
crud.update_('sso_provider', pid, {**item, 'name': '集团统一认证（改名）'}, user=ADMIN)
with db.engine.connect() as c:
    p = db.get(c, 'sso_provider', pid)
loc, fr = login_as('c11', {'sub': '1', 'preferred_username': 'zhang'})
ok('F22 原样保存（client_secret 带回 ******）不会把密钥改掉，登录照常', p['client_secret'] == 's3cret' and p['name'] == '集团统一认证（改名）' and fr.get('sso_token'),
   p['client_secret'] == 's3cret')
srv.shutdown()

n = sum(1 for _, x in results if x)
print(f'\n{n}/{len(results)} passed')
sys.exit(0 if n == len(results) else 1)
