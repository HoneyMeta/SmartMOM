"""登录与权限：本地账号，PBKDF2 存密码，HMAC 签名令牌；API 密钥（apikeys.py）。权限点和数据范围在 perms.py。"""
from .i18n import _tr
import base64
import hashlib
import hmac
import json
import os
import secrets
import time

import sqlalchemy as sa
from fastapi import HTTPException, Request

from . import context, db, perms
from .schema import BY_NAME, TABLES

_secret = None


def secret():
    global _secret
    if _secret is None:
        p = os.path.join(db.DATA, 'secret.key')
        if not os.path.exists(p):
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, 'w') as f:
                f.write(secrets.token_hex(32))
        _secret = open(p).read().strip().encode()
    return _secret


def hash_pw(pw: str) -> str:
    salt = secrets.token_hex(8)
    h = hashlib.pbkdf2_hmac('sha256', pw.encode(), salt.encode(), 120000).hex()
    return f'pbkdf2${salt}${h}'


def check_pw(pw: str, stored: str | None) -> bool:
    try:
        _, salt, h = (stored or '').split('$')
    except ValueError:
        return False
    return hmac.compare_digest(hashlib.pbkdf2_hmac('sha256', pw.encode(), salt.encode(), 120000).hex(), h)


LOGIN_CHECKS: list = []        # fn(user, body, request)：登录前检查（登录终端安全等），拦下就抛 HTTPException
LOGIN_HOOKS: list = []         # fn(user|None, body, request, ok, reason) -> dict|None：登录之后（登录日志、建会话）；返回的键并进令牌（如 sid）
SESSION_CHECKS: list = []      # fn(claims, user)：每次请求校验会话（强制下线 / 会话过期），不通过就抛 401
BEARER_HOOKS: list = []        # fn(令牌, ip) -> 主体 | None：别的令牌（开放平台的应用令牌 oat_…），不认识就返回 None


def make_token(user: dict, hours=24 * 7, extra: dict | None = None) -> str:
    body = base64.urlsafe_b64encode(json.dumps({'u': user['username'], 'exp': int(time.time() + hours * 3600), 'iat': int(time.time()),
                                                **(extra or {})}).encode()).decode()
    sig = hmac.new(secret(), body.encode(), hashlib.sha256).hexdigest()[:32]
    return f'{body}.{sig}'


def read_claims(tok: str) -> dict | None:
    """令牌里的内容（签名对、没过期）：{u, exp, iat?, sid?}。"""
    try:
        body, sig = tok.split('.')
        if not hmac.compare_digest(hmac.new(secret(), body.encode(), hashlib.sha256).hexdigest()[:32], sig):
            return None
        d = json.loads(base64.urlsafe_b64decode(body))
        return d if d['exp'] > time.time() else None
    except Exception:
        return None


def read_token(tok: str) -> str | None:
    d = read_claims(tok)
    return d['u'] if d else None


def principal(request: Request) -> dict:
    """当前调用者：登录用户（令牌）或 API 密钥。新接口用它（或 perms.require(...)）；记入请求上下文供审计 / AI 工具使用。"""
    from . import apikeys
    key = apikeys.extract(request.headers)
    if key:
        u = apikeys.verify(key, context.ip() or (request.client.host if request.client else None))
        context.set_actor(u)
        return u
    tok = request.headers.get('authorization', '').removeprefix('Bearer ').strip() or request.query_params.get('token') or request.cookies.get('mes_token')
    for h in BEARER_HOOKS:
        u = h(tok, context.ip() or (request.client.host if request.client else None)) if tok else None
        if u:
            context.set_actor(u)
            return u
    claims = read_claims(tok) if tok else None
    if not claims:
        raise HTTPException(401, _tr('请先登录'))
    u = user_by_name(claims['u'])
    if not u or not u['active']:
        raise HTTPException(401, _tr('账号已停用'))
    for h in SESSION_CHECKS:
        h(claims, u)
    context.set_actor(u)
    return u


def current_user(request: Request) -> dict:
    """4.7 以来各业务接口用的依赖。比 principal 多一道页面级检查：GET 接口按 perms.API_PAGE_PERMS 的路径前缀要页面权限；
    API 密钥只能调已登记页面权限的接口（其余接口请改用 perms.require）。"""
    u = principal(request)
    path = request.url.path
    pp = perms.api_page_perm(path) if request.method == 'GET' else None
    if pp and not perms.can(u, pp):
        raise HTTPException(403, _tr('没有权限：{label_of}', label_of=perms.label_of(pp)))
    if u.get('is_api_key') and not pp and path not in ('/api/me', '/api/meta', '/api/clock'):
        raise HTTPException(403, _tr('API 密钥不能调用这个接口'))
    return u


def can_write(user: dict, entity: str, op: str | None = None) -> bool:
    """能否写某实体：op=create/update/delete/动作名；op=None 表示其中任一。"""
    if op:
        return perms.can(user, perms.entity_perm(entity, op))
    return any(perms.can(user, perms.entity_perm(entity, o)) for o in ('create', 'update', 'delete'))


def require_write(user, entity, op: str | None = None):
    if not can_write(user, entity, op):
        what = perms.label_of(perms.entity_perm(entity, op)) if op else _tr('{label}的修改', label=BY_NAME[entity].label)
        raise HTTPException(403, _tr('没有权限：{what}', what=what))


def can_edit_agents(user: dict) -> bool:
    """智能体：谁能新建/编辑/发布（权限点 ai.agent.edit；默认 管理员、厂长、工艺工程师）。"""
    return perms.can(user, 'ai.agent.edit')


ACTING_HOOKS: list = []        # fn(user) -> (角色集合, 账号集合)：此刻代谁审批（smartmom/rules：代理与委托）


def acting(user: dict | None) -> tuple:
    """当前用户此刻代理的角色和账号（请假 / 出差时的审批代理）。"""
    roles, users = set(), set()
    for h in ACTING_HOOKS:
        try:
            r, u = h(user)
            roles |= set(r)
            users |= set(u)
        except Exception:   # noqa: BLE001
            pass
    return roles, users


def has_role(user: dict, role: str | None) -> bool:
    """审批人判断：角色匹配，或管理员/厂长（可代批），或此刻在代理这个角色 / 账号（代理与委托）。"""
    roles = set(user.get('role_list') or [])
    if bool(roles & {'admin', 'manager'}) or (bool(role) and role in roles):
        return True
    if role and ACTING_HOOKS:
        ar, au = acting(user)
        return role in ar or (role.startswith('user:') and role[5:] in au)
    return False


def split_roles(v) -> list[str]:
    """用户的角色串 → 角色编码列表：英文逗号、全角逗号 chr(0xff0c)、顿号 chr(0x3001) 都算分隔（手填成全角逗号也不会让权限全部失效）。"""
    s = str(v or '').replace(chr(0xff0c), ',').replace(chr(0x3001), ',')
    return [r.strip() for r in s.split(',') if r.strip()]


def is_admin(user: dict | None) -> bool:
    return bool(user) and 'admin' in (user.get('role_list') or [])


def login_user(c, name) -> dict | None:
    """登录框里填的账号：先按原样找；没有再忽略大小写找，只认唯一的一个（E022 和 e022 同时存在时必须写对大小写）。"""
    name = str(name or '').strip()
    u = db.get(c, 'sys_user', username=name) if name else None
    if u or not name:
        return u
    rows = db.rows(c, 'sys_user', sa.func.lower(TABLES['sys_user'].c.username) == name.lower())
    return rows[0] if len(rows) == 1 else None


def user_by_name(username: str) -> dict | None:
    with db.engine.connect() as c:
        u = db.get(c, 'sys_user', username=username)
    if not u:
        return None
    u['role_list'] = split_roles(u['roles'])
    u.pop('password_hash', None)
    return u
