"""统一身份认证：OpenID Connect 授权码流程 + PKCE（标准 OIDC 的企业 IdP：Keycloak、Azure AD / Entra ID、Authing 等；
钉钉、飞书、企业微信自己的登录接口不是标准 OIDC，要经 Keycloak / Authing 中转）。说明见 docs/dev/sso.md。

/api/sso/providers（不登录）→ 登录页的按钮；/api/sso/{编码}/login → 跳 IdP；/api/sso/{编码}/callback → 用授权码换令牌（服务端，client_secret_post + PKCE），
取 userinfo，找系统账号，走和账号密码登录一样的检查（登录终端）和记录（登录日志、会话），最后跳回 /login#sso_token=…
（令牌放在 # 后面：浏览器不会把它发给服务器，也不进代理日志；登录页读到后马上从地址栏抹掉）。

安全：
- state 用服务器密钥签名、10 分钟有效；同时给浏览器一个只发往 /api/sso/ 的 HttpOnly cookie，回调时两者必须对得上
  （防止攻击者把自己的授权码塞给别人，让别人登进攻击者的账号）。
- PKCE（S256）和 nonce；令牌接口返回 id_token 时核对 iss、aud、nonce、有效期，并要求 userinfo 的 sub 和它一致。
- 外部身份按"认证源 + sub"绑定系统账号（三方用户 sso_identity）；绑定后只认这个绑定，IdP 里改了账号名也不会登成别人。
- 首次登录：系统里没有同名账号 → 开了"自动建账号"就建（默认角色）并绑定；已有同名账号 → 只有认证源打开了"关联同名账号"、
  而且这个账号没有绑定过同一认证源的其他外部身份时才关联。默认不关联：否则 IdP 里谁能把账号名起成 admin，谁就能登成本地 admin。
"""
import base64
import hashlib
import hmac
import json
import secrets
import time
import urllib.parse
import urllib.request

from fastapi import HTTPException

from .. import auth, db
from ..i18n import _tr

_disc: dict = {}
COOKIE = 'mom_sso'          # 浏览器绑定：state 的随机数 + PKCE 的 code_verifier（签名，HttpOnly，Path=/api/sso/）
TTL = 600                   # 秒：从点"统一身份认证登录"到 IdP 跳回来的最长时间


def _http(url, data=None, headers=None, timeout=10):
    req = urllib.request.Request(url, data=data, headers={'Accept': 'application/json', **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:   # noqa: S310  （IdP 地址由管理员配置）
        return json.loads(r.read().decode('utf-8'))


def discovery(issuer: str) -> dict:
    it = _disc.get(issuer)
    if it and time.time() - it[0] < 600:
        return it[1]
    d = _http(issuer.rstrip('/') + '/.well-known/openid-configuration')
    _disc[issuer] = (time.time(), d)
    return d


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip('=')


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))


def _sign(payload: dict, purpose: str = 'sso') -> str:
    """purpose 区分用途：state（sso）和 cookie（ssoc）互相不能顶替。"""
    body = _b64(json.dumps(payload, separators=(',', ':')).encode())
    sig = hmac.new(auth.secret(), (purpose + ':' + body).encode(), hashlib.sha256).hexdigest()[:32]
    return body + '.' + sig


def _unsign(state: str, purpose: str = 'sso') -> dict:
    try:
        body, sig = state.split('.')
        if not hmac.compare_digest(hmac.new(auth.secret(), (purpose + ':' + body).encode(), hashlib.sha256).hexdigest()[:32], sig):
            raise ValueError
        d = json.loads(_unb64(body))
        if d['exp'] < time.time():
            raise ValueError
        return d
    except Exception:   # noqa: BLE001
        raise HTTPException(400, _tr('单点登录的状态参数无效或已过期，请重新登录'))


def safe_back(back: str) -> str:
    """登录后只许回到本站的相对路径（挡住 //evil.example、/\\evil.example 这种）。"""
    back = back or '/'
    if not back.startswith('/') or back.startswith('//') or back.startswith('/\\'):
        return '/'
    return back


def provider(c, code) -> dict:
    p = db.get(c, 'sso_provider', code=code)
    if not p or p.get('status') != 'active':
        raise HTTPException(404, _tr('没有这个统一身份认证：{c}', c=code))
    return p


def login_url(p: dict, redirect_uri: str, back: str) -> tuple:
    """→ (IdP 登录地址, 要放进浏览器 cookie 的值)。"""
    d = discovery(p['issuer'])
    n, verifier, exp = secrets.token_urlsafe(16), secrets.token_urlsafe(48), int(time.time()) + TTL
    state = _sign({'p': p['code'], 'r': safe_back(back), 'n': n, 'exp': exp})
    q = {'response_type': 'code', 'client_id': p['client_id'], 'redirect_uri': redirect_uri, 'scope': p.get('scopes') or 'openid profile email', 'state': state,
         'nonce': n, 'code_challenge': _b64(hashlib.sha256(verifier.encode()).digest()), 'code_challenge_method': 'S256'}
    url = d['authorization_endpoint'] + ('&' if '?' in d['authorization_endpoint'] else '?') + urllib.parse.urlencode(q)
    return url, _sign({'n': n, 'v': verifier, 'exp': exp}, 'ssoc')


def _id_token_claims(tok: str) -> dict:
    """id_token 的内容。它是服务端直接从令牌接口（HTTPS）拿到的，按 OIDC Core 3.1.3.7 可以不验签，核对内容即可。"""
    try:
        return json.loads(_unb64(tok.split('.')[1]))
    except Exception:   # noqa: BLE001
        raise HTTPException(502, _tr('统一身份认证返回的 id_token 格式不对'))


def _check_id_token(p: dict, d: dict, tok: dict, nonce: str, claims: dict):
    it = tok.get('id_token')
    if not it:
        return
    ic = _id_token_claims(it)
    aud = ic.get('aud') if isinstance(ic.get('aud'), list) else [ic.get('aud')]
    iss = str(d.get('issuer') or p['issuer']).rstrip('/')
    bad = (str(ic.get('iss') or '').rstrip('/') != iss or p['client_id'] not in aud
           or ('nonce' in ic and ic['nonce'] != nonce) or (ic.get('exp') and float(ic['exp']) < time.time() - 60)
           or (claims.get('sub') and ic.get('sub') and str(claims['sub']) != str(ic['sub'])))
    if bad:
        raise HTTPException(400, _tr('统一身份认证返回的 id_token 核对不通过'))
    if not claims.get('sub') and ic.get('sub'):
        claims['sub'] = ic['sub']


def callback(p: dict, code: str, state: str, redirect_uri: str, request, cookie: str = '') -> tuple:
    """→ (本系统令牌, 回跳地址)。cookie = 发起登录时放进浏览器的 COOKIE。"""
    st = _unsign(state)
    ck = _unsign(cookie or '', 'ssoc')
    if st['p'] != p['code'] or not hmac.compare_digest(str(ck.get('n')), str(st.get('n'))):
        raise HTTPException(400, _tr('单点登录的状态参数无效或已过期，请重新登录'))
    d = discovery(p['issuer'])
    form = urllib.parse.urlencode({'grant_type': 'authorization_code', 'code': code, 'redirect_uri': redirect_uri, 'client_id': p['client_id'],
                                   'client_secret': p.get('client_secret') or '', 'code_verifier': ck['v']}).encode()
    try:
        tok = _http(d['token_endpoint'], data=form, headers={'Content-Type': 'application/x-www-form-urlencoded'})
        claims = _http(d['userinfo_endpoint'], headers={'Authorization': 'Bearer ' + tok['access_token']})
    except Exception as ex:   # noqa: BLE001
        raise HTTPException(502, _tr('统一身份认证服务器没有返回用户信息：{e}', e=str(ex)[:200]))
    _check_id_token(p, d, tok, st['n'], claims)
    sub = str(claims.get('sub') or '').strip()[:200]
    if not sub:
        raise HTTPException(400, _tr('统一身份认证没有给出用户标识（sub）'))
    key = p.get('username_claim') or 'preferred_username'
    src, uname = key, claims.get(key)
    if not uname and claims.get('email'):
        src, uname = 'email', claims['email']
    uname = str(uname or sub).strip()[:80]
    info = {'name': str(claims.get('name') or '')[:80], 'email': str(claims.get('email') or '')[:120], 'last_login': db.clock.now()}
    why = None
    with db.engine.begin() as c:
        idt = db.get(c, 'sso_identity', provider=p['code'], subject=sub)
        if idt and idt.get('username'):            # 已绑定：只认绑定的账号
            uname = idt['username']
            u = db.get(c, 'sys_user', username=uname)
        else:
            u = db.get(c, 'sys_user', username=uname)
            if u:
                taken = [r for r in db.rows(c, 'sso_identity', provider=p['code'], username=uname) if r.get('subject') != sub]
                if taken:
                    why = _tr('统一身份认证：系统账号“{u}”已经绑定了另一个外部身份，不能再关联', u=uname)
                elif not p.get('link_existing'):
                    why = _tr('统一身份认证：系统里已有账号“{u}”，认证源没有打开“关联同名账号”，为安全起见不自动关联，请联系管理员', u=uname)
                elif src == 'email' and claims.get('email_verified') is False:
                    why = _tr('统一身份认证：邮箱没有验证过，不能用它关联已有账号“{u}”', u=uname)
            elif p.get('auto_create'):
                db.insert(c, 'sys_user', {'username': uname, 'name': str(claims.get(p.get('name_claim') or 'name') or uname)[:80],
                                          'roles': p.get('default_roles') or 'operator', 'active': True})
                u = db.get(c, 'sys_user', username=uname)
        if why is None and u and u.get('active'):  # 三方用户：外部身份 ↔ 系统账号（集成服务中心 › 三方用户）
            if idt:
                db.update(c, 'sso_identity', idt['id'], {'username': uname, **info}, raw=True)
            else:
                db.insert(c, 'sso_identity', {'provider': p['code'], 'subject': sub, 'username': uname, **info, 'first_login': info['last_login']}, raw=True)
    if why or not u or not u.get('active'):
        why = why or _tr('统一身份认证：系统里没有账号“{u}”或已停用，请联系管理员', u=uname)
        for h in auth.LOGIN_HOOKS:
            h(u, {'username': uname}, request, False, why)
        raise HTTPException(403, why)
    for h in auth.LOGIN_CHECKS:
        h(u, {'username': uname}, request)
    extra = {}
    for h in auth.LOGIN_HOOKS:
        extra.update(h(u, {'username': uname}, request, True, 'sso:' + p['code']) or {})
    return auth.make_token(u, extra=extra), safe_back(st['r'])
