"""账号与安全：登录日志、在线会话（强制下线）、登录终端（绑定 / 允许角色 / 登录方式）、角色互斥（职责分离）、权限交接、敏感字段脱敏、个人信息同意。"""
import logging
import secrets
import time
from datetime import timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..i18n import _tr

log = logging.getLogger('mes.sysadmin')
_seen: dict = {}            # sid → 上次写 last_seen 的时间（每分钟最多写一次）
_revoked: dict = {'at': 0.0, 'sids': set()}


def _roles_of(u) -> set:
    from ..auth import split_roles          # 逗号、全角逗号、顿号都算分隔（和登录时一样）
    return set(split_roles((u or {}).get('roles')))


def _ip(request):
    try:
        from .. import context
        return context.client_ip(request.scope) or (request.client.host if request.client else None)
    except Exception:   # noqa: BLE001
        return request.client.host if getattr(request, 'client', None) else None


# ───────────────────────── 登录终端 ─────────────────────────
def _terminal_of(c, body, request):
    code = (body or {}).get('terminal') or request.headers.get('x-terminal') or ''
    if code:
        return db.get(c, 'login_terminal', code=str(code)[:60])
    ip = _ip(request)
    if ip:
        return next((t for t in db.rows(c, 'login_terminal', ip=ip)), None)
    return None


def login_check(user, body, request):
    """登录前：从登记的终端登录时，终端停用 → 拦；终端限定了角色而账号没有 → 拦。系统参数 terminal_roles（逗号分隔）里的角色只能从登记终端登录。"""
    with db.engine.connect() as c:
        if not sa.inspect(c).has_table('login_terminal'):
            return
        t = _terminal_of(c, body, request)
        roles = _roles_of(user)
        if t:
            if t.get('status') != 'active':
                raise HTTPException(403, _tr('终端 {t} 已停用，不能登录', t=t['code']))
            allow = _roles_of({'roles': t.get('roles')})
            if allow and not (roles & allow) and 'admin' not in roles:
                raise HTTPException(403, _tr('终端 {t} 只允许这些角色登录：{r}', t=t['code'], r=', '.join(sorted(allow))))
        else:
            must = _roles_of({'roles': db.setting(c, 'terminal_roles') or ''})
            if must and roles and roles <= must:
                raise HTTPException(403, _tr('这个账号只能从登记过的终端登录'))


def login_hook(user, body, request, ok, reason):
    """登录之后：记登录日志；成功时建会话（sid 并进令牌）、更新终端最近在线。"""
    name = ((user or {}).get('username') or (body or {}).get('username') or '')[:80]
    ip = _ip(request)
    agent = (request.headers.get('user-agent') or '')[:190]
    out = None
    try:
        with db.engine.begin() as c:
            if not sa.inspect(c).has_table('login_log'):
                return None
            t = _terminal_of(c, body, request)
            blocked = (not ok) and reason and user is not None and reason != _tr('账号或密码不对')
            db.insert(c, 'login_log', {'username': name, 'result': 'ok' if ok else ('blocked' if blocked else 'fail'), 'reason': (reason or '')[:190], 'ip': ip,
                                       'terminal': (t or {}).get('code'), 'agent': agent, 'time': db.clock.now()}, raw=True)
            if ok and user:
                sid = secrets.token_hex(10)
                now = db.clock.now()
                db.insert(c, 'user_session', {'sid': sid, 'username': user['username'], 'ip': ip, 'terminal': (t or {}).get('code'), 'agent': agent,
                                              'login_at': now, 'last_seen': now, 'expires': now + timedelta(days=7), 'revoked': False}, raw=True)
                if t:
                    db.update(c, 'login_terminal', t['id'], {'last_seen': now, 'last_user': user['username']}, raw=True)
                out = {'sid': sid}
    except Exception:   # noqa: BLE001
        log.exception('login hook')
    return out


def session_check(claims, user):
    """每次请求：会话被强制下线了 → 401；顺便（每分钟一次）记最近活动。账号的 sessions_after（强制下线全部）之前签发的令牌也失效。"""
    sid = claims.get('sid')
    now = time.time()
    if now - _revoked['at'] > 5:
        try:
            from ..schema import TABLES
            st = TABLES['user_session']
            with db.engine.connect() as c:
                _revoked['sids'] = {r.sid for r in c.execute(sa.select(st.c.sid).where(st.c.revoked.is_(True)))}
        except Exception:   # noqa: BLE001
            _revoked['sids'] = set()
        _revoked['at'] = now
    if sid and sid in _revoked['sids']:
        raise HTTPException(401, _tr('会话已被强制下线，请重新登录'))
    if sid and now - _seen.get(sid, 0) > 60:
        _seen[sid] = now
        try:
            from ..schema import TABLES
            st = TABLES['user_session']
            with db.engine.begin() as c:
                c.execute(st.update().where(st.c.sid == sid).values(last_seen=db.clock.now()))
        except Exception:   # noqa: BLE001
            pass


def revoke(c, row, user):
    db.update(c, 'user_session', row['id'], {'revoked': True, 'revoked_by': (user or {}).get('username')}, raw=True)
    _revoked['at'] = 0
    return {'msg': _tr('已强制下线 {u}', u=row['username'])}


# ───────────────────────── 角色互斥 ─────────────────────────
def sod_violations(c, roles: set) -> list:
    out = []
    for r in db.rows(c, 'role_conflict'):
        if r.get('status') == 'active' and r['role_a'] in roles and r['role_b'] in roles:
            out.append(r)
    return out


def sod_guard(entity, op, body, user, row):
    """crud 守卫：给用户同时授予互斥角色 → 禁止（或提醒）。"""
    if entity != 'sys_user' or op not in ('create', 'update') or 'roles' not in (body or {}):
        return None
    with db.engine.connect() as c:
        if not sa.inspect(c).has_table('role_conflict'):
            return None
        bad = sod_violations(c, _roles_of(body))
    block = [r for r in bad if r['action'] == 'block']
    if block:
        r = block[0]
        raise HTTPException(400, _tr('角色“{a}”和“{b}”互斥，不能授给同一人{why}', a=r['role_a'], b=r['role_b'], why=(_tr('（{r}）', r=r['reason']) if r.get('reason') else '')))
    if bad and user:
        with db.engine.begin() as c2:
            for r in bad:
                db.insert(c2, 'notice', {'title': _tr('角色“{a}”和“{b}”互斥（提醒）', a=r['role_a'], b=r['role_b'])[:190], 'content': (body or {}).get('username') or '',
                                         'to_user': user.get('username'), 'channel': 'inbox', 'level': 'warn', 'link': '/e/role_conflict', 'source': _tr('角色互斥'),
                                         'read': False, 'time': db.clock.now()}, raw=True)
    return None


def sod_scan(c, row, user):
    us = [u for u in db.rows(c, 'sys_user') if u.get('active') and row['role_a'] in _roles_of(u) and row['role_b'] in _roles_of(u)]
    db.update(c, 'role_conflict', row['id'], {'violations': len(us)}, raw=True)
    return {'msg': _tr('{n} 个用户同时有这两个角色{s}', n=len(us), s=(_tr('：') + ', '.join(u['username'] for u in us[:10])) if us else '')}


# ───────────────────────── 权限交接 ─────────────────────────
def execute_handover(c, row, user):
    """执行交接：角色并给接收人、交出人的待办审批（指定人）转给接收人、开着的单据上的负责人字段改成接收人、可选停用交出人。结果按对象计数。"""
    from ..schema import BY_NAME, TABLES, approval_t
    from ..schema_sysadmin import CLOSED_STATUS, OWNER_STR_FIELDS
    if row['status'] == 'done':
        raise HTTPException(400, _tr('这张交接单已经执行过了'))
    a, b = db.get(c, 'sys_user', row['from_user']), db.get(c, 'sys_user', row['to_user'])
    if not a or not b or a['id'] == b['id']:
        raise HTTPException(400, _tr('交出人和接收人要是两个不同的账号'))
    res = {}
    if row.get('copy_roles'):
        roles = _roles_of(b) | _roles_of(a)
        bad = [r for r in sod_violations(c, roles) if r['action'] == 'block']
        if bad:
            raise HTTPException(400, _tr('转移角色后违反角色互斥：“{a}”和“{b}”', a=bad[0]['role_a'], b=bad[0]['role_b']))
        db.update(c, 'sys_user', b['id'], {'roles': ','.join(sorted(roles))}, raw=True)
        res['roles'] = sorted(_roles_of(a) - _roles_of(b))
    if row.get('move_approvals'):
        n = c.execute(approval_t.update().where((approval_t.c.status == 'pending') & (approval_t.c.assignee_role == 'user:' + a['username']))
                      .values(assignee_role='user:' + b['username'])).rowcount or 0
        res['approvals'] = n
    if row.get('move_owner'):
        pairs = [(a['username'], b['username'])] + ([(a['name'], b.get('name') or b['username'])] if a.get('name') and a['name'] != a['username'] else [])
        moved = {}
        for e in BY_NAME.values():
            if e.internal or e.name not in TABLES or e.name == 'sys_user':
                continue
            t = TABLES[e.name]
            for f in e.fields:
                if f.t == 'str' and f.name in OWNER_STR_FIELDS and f.name in t.c:
                    n = 0
                    for old_v, new_v in pairs:
                        q = t.update().where(t.c[f.name] == old_v)
                        if 'status' in t.c:
                            q = q.where(sa.or_(t.c.status.is_(None), t.c.status.notin_(CLOSED_STATUS)))
                        n += c.execute(q.values(**{f.name: new_v})).rowcount or 0
                    if n:
                        moved[f'{e.name}.{f.name}'] = n
        res['owner'] = moved
    if row.get('disable_from'):
        db.update(c, 'sys_user', a['id'], {'active': False}, raw=True)
        res['disabled'] = a['username']
    db.insert(c, 'notice', {'title': _tr('权限交接：{a} → {b}', a=a.get('name') or a['username'], b=b.get('name') or b['username'])[:190],
                            'content': _tr('转移角色 {r}；待办审批 {n} 张', r=', '.join(res.get('roles') or []) or '—', n=res.get('approvals', 0)),
                            'to_user': b['username'], 'channel': 'inbox', 'level': 'info', 'link': '/approvals', 'source': _tr('权限交接'), 'read': False,
                            'time': db.clock.now()}, raw=True)
    db.update(c, 'handover', row['id'], {'status': 'done', 'result': res, 'done_at': db.clock.now()}, raw=True)
    owner_n = sum((res.get('owner') or {}).values())
    return {'msg': _tr('已交接：角色 {r} 个，待办审批 {n} 张，单据负责人 {o} 处', r=len(res.get('roles') or []), n=res.get('approvals', 0), o=owner_n), 'result': res}


# ───────────────────────── 敏感字段脱敏 ─────────────────────────
_mask_cache: dict = {'at': 0.0, 'rules': []}


def _mask_rules():
    now = time.time()
    if now - _mask_cache['at'] > 5:
        try:
            with db.engine.connect() as c:
                _mask_cache['rules'] = [r for r in db.rows(c, 'mask_rule') if r.get('status') == 'active'] if sa.inspect(c).has_table('mask_rule') else []
        except Exception:   # noqa: BLE001
            _mask_cache['rules'] = []
        _mask_cache['at'] = now
    return _mask_cache['rules']


def mask_value(v, method, head=0, tail=0):
    if v is None or v == '':
        return v
    s = str(v)
    star = lambda n: '*' * max(n, 1)  # noqa: E731
    if method == 'phone':
        head, tail = 3, 4
    elif method == 'idcard':
        head, tail = 4, 4
    elif method == 'bank':
        head, tail = 0, 4
    elif method == 'name':
        return s[:1] + star(len(s) - 1)
    elif method == 'email':
        if '@' in s:
            u, d = s.split('@', 1)
            return u[:1] + star(len(u) - 1) + '@' + d
        head, tail = 1, 0
    elif method == 'full':
        return star(len(s))
    head, tail = max(int(head or 0), 0), max(int(tail or 0), 0)
    if head + tail >= len(s):
        return s[:1] + star(len(s) - 1)
    return s[:head] + star(len(s) - head - tail) + (s[-tail:] if tail else '')


def masked_fields(user, entity) -> set:
    """这个用户查 entity 时要遮盖的字段（管理员、豁免角色、系统内部调用为空）。
    AI 只读 SQL（助手、智能体 SQL 节点、MCP query_sql）不走 LABEL_HOOKS，用它把这些列换成 ******。"""
    if not user:
        return set()
    rules = [r for r in _mask_rules() if r['entity'] == entity]
    if not rules:
        return set()
    roles = set(user.get('role_list') or []) | _roles_of(user)
    if 'admin' in roles:
        return set()
    return {r['field'] for r in rules if not (roles & _roles_of({'roles': r.get('exempt_roles')}))}


def mask_hook(c, entity, rows):
    """crud.LABEL_HOOKS：列表 / 详情 / 导出出去之前按规则脱敏（管理员和豁免角色看明文）。"""
    rules = [r for r in _mask_rules() if r['entity'] == entity]
    if not rules or not rows:
        return
    from .. import context
    u = context.actor() or {}
    roles = set(u.get('role_list') or []) | _roles_of(u)
    if 'admin' in roles:
        return
    for r in rules:
        if roles & _roles_of({'roles': r.get('exempt_roles')}):
            continue
        for row in rows:
            if r['field'] in row:
                row[r['field']] = mask_value(row[r['field']], r['method'], r.get('keep_head'), r.get('keep_tail'))


mask_hook.masks = True          # 修改记录也过一遍（crud._mask_rows）


# ───────────────────────── 个人信息同意 ─────────────────────────
def consent_on_save(c, entity, rid, user, op):
    if entity != 'consent_record' or op != 'create':
        return
    r = db.get(c, entity, rid)
    d = db.get(c, 'consent_doc', r['doc']) if r.get('doc') else None
    db.update(c, entity, rid, {'version': r.get('version') or (d or {}).get('version'), 'purpose': r.get('purpose') or (d or {}).get('purpose'),
                               'signed_at': r.get('signed_at') or db.clock.now()}, raw=True)


def consent_withdraw(c, row, user):
    if row['status'] == 'withdrawn':
        raise HTTPException(400, _tr('已经撤回了'))
    db.update(c, 'consent_record', row['id'], {'status': 'withdrawn', 'withdrawn_at': db.clock.now()}, raw=True)
    return {'msg': _tr('已撤回同意')}
