"""开放服务中心：开放应用（OAuth2 客户端凭证）→ 应用令牌；网关检查（状态、IP 白名单、QPS、每日配额、授权 API、沙箱只读）；调用日志与报文取样；
API 目录（从路由同步）、OpenAPI 文档（只含已开放的）、SDK 生成（Python / TypeScript）；调用监控与依赖拓扑；事件目录与应用订阅（复用 ERP 事件投递）。"""
import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import random
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import auth, db
from ..i18n import _tr

log = logging.getLogger('mes.openplat')
TOKEN_PREFIX = 'oat_'
_apps: dict = {'at': 0.0, 'rows': {}}
_buckets: dict = defaultdict(deque)        # 应用 → 最近 1 秒内的调用时间
_lock = threading.Lock()
_routes: list = []                          # [(方法, 路径正则, 目录 id)]


def _h(s):
    return hashlib.sha256(s.encode()).hexdigest()


def apps_cache(force=False) -> dict:
    now = time.time()
    if force or now - _apps['at'] > 5:
        try:
            with db.engine.connect() as c:
                _apps['rows'] = {r['code']: r for r in db.rows(c, 'open_app')}
        except Exception:   # noqa: BLE001
            _apps['rows'] = {}
        _apps['at'] = now
    return _apps['rows']


def new_secret(c, app_id) -> str:
    s = 'oas_' + secrets.token_urlsafe(30)
    db.update(c, 'open_app', app_id, {'secret_hash': _h(s), 'secret_hint': s[:8] + '…'}, raw=True)
    invalidate()
    return s


def invalidate():
    _apps['at'] = 0.0


# ───────────────────────── 令牌 ─────────────────────────
def issue_token(client_id, client_secret, ip=None) -> dict:
    a = apps_cache(True).get(client_id)
    if not a or not hmac.compare_digest(a.get('secret_hash') or '', _h(client_secret or '')):
        raise HTTPException(401, _tr('client_id 或 client_secret 不对'))
    _check_app(a, ip)
    if a.get('secret_expires') and a['secret_expires'] < db.clock.now().date():
        raise HTTPException(401, _tr('应用密钥已过期，请重置密钥'))
    ttl = int(a.get('token_ttl_min') or 120) * 60
    body = base64.urlsafe_b64encode(json.dumps({'a': a['code'], 'exp': int(time.time()) + ttl, 'v': (a.get('secret_hash') or '')[:8]}).encode()).decode().rstrip('=')
    sig = hmac.new(auth.secret(), ('oat:' + body).encode(), hashlib.sha256).hexdigest()[:32]
    return {'access_token': f'{TOKEN_PREFIX}{body}.{sig}', 'token_type': 'Bearer', 'expires_in': ttl}


def read_token(tok) -> dict | None:
    if not tok or not tok.startswith(TOKEN_PREFIX):
        return None
    try:
        body, sig = tok[len(TOKEN_PREFIX):].split('.')
        if not hmac.compare_digest(hmac.new(auth.secret(), ('oat:' + body).encode(), hashlib.sha256).hexdigest()[:32], sig):
            return None
        d = json.loads(base64.urlsafe_b64decode(body + '=' * (-len(body) % 4)))
        return d if d['exp'] > time.time() else None
    except Exception:   # noqa: BLE001
        return None


def _ip_ok(allow, ip):
    items = [x.strip() for x in (allow or '').replace('，', ',').split(',') if x.strip()]
    if not items:
        return True
    try:
        addr = ipaddress.ip_address(ip or '')
    except ValueError:
        return False
    return any(addr in ipaddress.ip_network(x, strict=False) for x in items)


def _check_app(a, ip):
    if a.get('status') != 'approved':
        raise HTTPException(403, _tr('应用“{n}”还没审核通过或已停用', n=a['name']))
    if not _ip_ok(a.get('ip_allow'), ip):
        raise HTTPException(403, _tr('应用不允许从 {ip} 调用（IP 白名单）', ip=ip))


def principal_of(tok, ip) -> dict | None:
    """auth.BEARER_HOOKS：应用令牌 → 主体（像 API 密钥一样走权限点和数据范围）。"""
    d = read_token(tok)
    if not d:
        if tok and tok.startswith(TOKEN_PREFIX):
            raise HTTPException(401, _tr('应用令牌无效或已过期'))
        return None
    a = apps_cache().get(d['a'])
    if not a or (a.get('secret_hash') or '')[:8] != d.get('v'):
        raise HTTPException(401, _tr('应用令牌无效或已过期'))
    _check_app(a, ip)
    perms_ = a.get('perms') or []
    if isinstance(perms_, str):
        perms_ = [x.strip() for x in perms_.split(',') if x.strip()]
    return {'id': None, 'username': 'app:' + a['code'], 'name': a['name'], 'roles': a.get('roles') or '', 'role_list': [x for x in (a.get('roles') or '').split(',') if x],
            'perms_extra': list(perms_), 'scope': None, 'is_api_key': True, 'is_app': True, 'app': a['code'], 'active': True, 'employee': None}


# ───────────────────────── 网关（中间件里调） ─────────────────────────
def _match(method, path):
    for m, rx, aid in _routes:
        if m == method and rx.match(path):
            return aid
    return None


def gate(app_code, method, path, ip) -> None:
    """授权 API、沙箱只读、QPS、每日配额。不通过抛 HTTPException。"""
    a = apps_cache().get(app_code)
    if not a:
        raise HTTPException(401, _tr('应用令牌无效或已过期'))
    if a.get('env') == 'sandbox' and method not in ('GET', 'HEAD', 'OPTIONS'):
        raise HTTPException(403, _tr('沙箱应用只能读（GET）；要写数据请切换到正式环境'))
    aid = _match(method, path)
    with db.engine.connect() as c:
        st = {r['id']: r for r in db.rows(c, 'open_api') if r.get('status') in ('open', 'deprecated')} if aid else {}
        default_qps = int(db.setting(c, 'open_default_qps') or 20)
    if aid is None or aid not in st:
        raise HTTPException(403, _tr('这个接口没有对外开放：{m} {p}', m=method, p=path))
    granted = a.get('apis') or []
    if granted and aid not in granted:
        raise HTTPException(403, _tr('应用没有被授权调用这个接口：{m} {p}', m=method, p=path))
    if st[aid].get('status') == 'deprecated' and st[aid].get('sunset') and st[aid]['sunset'] < db.clock.now().date():
        raise HTTPException(410, _tr('接口已停用（{d}），请改用 {r}', d=st[aid]['sunset'], r=st[aid].get('replaced_by') or '—'))
    qps = int(a.get('qps') or default_qps)
    now = time.time()
    with _lock:
        b = _buckets[app_code]
        while b and now - b[0] > 1:
            b.popleft()
        if len(b) >= qps:
            raise HTTPException(429, _tr('调用太频繁（每秒最多 {n} 次）', n=qps))
        b.append(now)
    quota = int(a.get('daily_quota') or 0)
    today = db.clock.now().date()
    with db.engine.begin() as c:
        r = db.get(c, 'open_app', a['id'])
        n = (r.get('calls_today') or 0) if r.get('calls_day') == today else 0
        if quota and n >= quota:
            raise HTTPException(429, _tr('今天的调用配额（{n} 次）已用完', n=quota))
        db.update(c, 'open_app', a['id'], {'calls_today': n + 1, 'calls_day': today, 'last_call': db.clock.now()}, raw=True)


def log_call(app_code, method, path, status, ms, size, ip, err='', req=None, resp=None):
    from ..secretfields import scrub
    path, err, req, resp = scrub(path), scrub(err), scrub(req), scrub(resp)          # 样本里不留密码、令牌
    try:
        with db.engine.begin() as c:
            pct = float(db.setting(c, 'open_sample_pct') or 10)
            keep = status >= 400 or random.random() * 100 < pct
            db.insert(c, 'api_call_log', {'app': app_code, 'method': method, 'path': path[:190], 'status': status, 'ms': int(ms), 'bytes': int(size or 0), 'ip': ip,
                                          'error': (err or '')[:190], 'req_sample': (req or '')[:2000] if keep else None, 'resp_sample': (resp or '')[:2000] if keep else None,
                                          'time': db.clock.now()}, raw=True)
    except Exception:   # noqa: BLE001
        log.exception('api_call_log')


# ───────────────────────── API 目录 / OpenAPI / SDK ─────────────────────────
def _rx(path):
    return re.compile('^' + re.sub(r'\{[^}]+\}', '[^/]+', re.escape(path).replace(r'\{', '{').replace(r'\}', '}')) + '$')


def sync_catalog(app) -> int:
    """把 /api/ 下的接口同步进 API 目录（新的标“内部”，已有的不动开放状态），并重建路由匹配表。接口清单取自生成的 OpenAPI。"""
    now = db.clock.now()
    n = 0
    try:
        spec = app.openapi()
    except Exception:   # noqa: BLE001
        log.exception('openapi')
        spec = {'paths': {}}
    with db.engine.begin() as c:
        have = {(r['method'], r['path']): r for r in db.rows(c, 'open_api')}
        for path, ops in (spec.get('paths') or {}).items():
            if not path.startswith('/api/'):
                continue
            for m, op in ops.items():
                m = m.upper()
                if m in ('HEAD', 'OPTIONS') or not isinstance(op, dict):
                    continue
                doc = ((op.get('description') or '').strip().split(chr(10))[0] or op.get('summary') or '')[:190]
                grp = path.split('/')[2] if len(path.split('/')) > 2 else ''
                if (m, path) in have:
                    r = have[(m, path)]
                    if (r.get('summary') or '') != doc:
                        db.update(c, 'open_api', r['id'], {'summary': doc, 'synced_at': now}, raw=True)
                else:
                    db.insert(c, 'open_api', {'method': m, 'path': path, 'group': grp, 'summary': doc, 'version': 'v1', 'status': 'internal', 'synced_at': now}, raw=True)
                    have[(m, path)] = True
                    n += 1
        rows = db.rows(c, 'open_api')
    _routes[:] = [(r['method'], _rx(r['path']), r['id']) for r in rows]
    return n


def openapi_doc(app, lang_title=None) -> dict:
    """OpenAPI 3（只含已开放 / 已废弃的接口），给外部开发者和 SDK 生成用。"""
    full = app.openapi()
    with db.engine.connect() as c:
        st = {(r['method'].lower(), r['path']): r for r in db.rows(c, 'open_api') if r.get('status') in ('open', 'deprecated')}
    paths = {}
    for p, ops in (full.get('paths') or {}).items():
        keep = {m: {**op, **({'deprecated': True} if st[(m, p)].get('status') == 'deprecated' else {}), 'summary': st[(m, p)].get('summary') or op.get('summary')}
                for m, op in ops.items() if (m, p) in st}
        if keep:
            paths[p] = keep
    return {'openapi': full.get('openapi', '3.1.0'), 'info': {'title': lang_title or 'SmartMOM Open API', 'version': 'v1',
                                                               'description': _tr('认证：POST /oauth/token（client_credentials）拿到 access_token，请求头 Authorization: Bearer <token>。')},
            'paths': paths, 'components': {**(full.get('components') or {}), 'securitySchemes': {'oauth2': {'type': 'oauth2', 'flows': {'clientCredentials': {'tokenUrl': '/oauth/token', 'scopes': {}}}}}},
            'security': [{'oauth2': []}]}


def _fn_name(method, path):
    s = re.sub(r'\{(\w+)\}', r'by_\1', path.replace('/api/', '', 1))
    return (method.lower() + '_' + re.sub(r'\W+', '_', s)).strip('_')


def sdk(lang, doc) -> tuple:
    """(文件名, 内容)。Python：requests；TypeScript：fetch。"""
    ops = []
    for p, ms in doc['paths'].items():
        for m, op in ms.items():
            ops.append((m.upper(), p, re.findall(r'\{(\w+)\}', p), (op.get('summary') or '').replace('\n', ' ')))
    if lang == 'python':
        out = ['"""SmartMOM Open API SDK (generated). Usage: c = Client("https://mom.example.com", "app...", "oas_..."); c.get_e_by_entity(entity="material")"""',
               'import time', '', 'import requests', '', '', 'class Client:',
               '    def __init__(self, base_url, client_id, client_secret, timeout=30):',
               '        self.base, self.cid, self.sec, self.timeout, self._tok, self._exp = base_url.rstrip("/"), client_id, client_secret, timeout, None, 0', '',
               '    def _token(self):', '        if not self._tok or time.time() > self._exp - 60:',
               '            r = requests.post(self.base + "/oauth/token", data={"grant_type": "client_credentials", "client_id": self.cid, "client_secret": self.sec}, timeout=self.timeout)',
               '            r.raise_for_status()', '            d = r.json()', '            self._tok, self._exp = d["access_token"], time.time() + d.get("expires_in", 3600)',
               '        return self._tok', '',
               '    def call(self, method, path, params=None, json=None):',
               '        r = requests.request(method, self.base + path, params=params, json=json, headers={"Authorization": "Bearer " + self._token()}, timeout=self.timeout)',
               '        r.raise_for_status()', '        return r.json() if r.content else None', '']
        for m, p, args, summ in ops:
            sig = ''.join(f', {a}' for a in args)
            fp = 'f"' + p + '"' if args else '"' + p + '"'
            out += [f'    def {_fn_name(m, p)}(self{sig}, params=None, json=None):', f'        """{m} {p} {summ}"""',
                    f'        return self.call("{m}", {fp}, params=params, json=json)', '']
        return 'smartmom_sdk.py', '\n'.join(out)
    out = ['// SmartMOM Open API SDK (generated). new SmartMOM(baseUrl, clientId, clientSecret)', 'export class SmartMOM {',
           '  private tok = \'\'; private exp = 0;', '  constructor(private base: string, private cid: string, private sec: string) {}',
           '  private async token() {', '    if (!this.tok || Date.now() / 1000 > this.exp - 60) {',
           '      const r = await fetch(this.base + \'/oauth/token\', { method: \'POST\', headers: { \'Content-Type\': \'application/x-www-form-urlencoded\' }, body: new URLSearchParams({ grant_type: \'client_credentials\', client_id: this.cid, client_secret: this.sec }) });',
           '      const d = await r.json(); this.tok = d.access_token; this.exp = Date.now() / 1000 + (d.expires_in || 3600);', '    }', '    return this.tok;', '  }',
           '  async call(method: string, path: string, params?: Record<string, any>, body?: any) {',
           '    const q = params ? \'?\' + new URLSearchParams(params) : \'\';',
           '    const r = await fetch(this.base + path + q, { method, headers: { Authorization: \'Bearer \' + (await this.token()), \'Content-Type\': \'application/json\' }, body: body === undefined ? undefined : JSON.stringify(body) });',
           '    if (!r.ok) throw new Error(r.status + \' \' + (await r.text()));', '    const t = await r.text(); return t ? JSON.parse(t) : null;', '  }']
    for m, p, args, summ in ops:
        sig = ''.join(f'{a}: string | number, ' for a in args)
        tp = '`' + re.sub(r'\{(\w+)\}', r'${\1}', p) + '`'
        out += [f'  /** {m} {p} {summ} */', f'  {_fn_name(m, p)}({sig}params?: Record<string, any>, body?: any) {{ return this.call(\'{m}\', {tp}, params, body); }}']
    out.append('}')
    return 'smartmom_sdk.ts', '\n'.join(out)


# ───────────────────────── 监控 / 拓扑 ─────────────────────────
def stats(c, hours=24) -> dict:
    from ..schema import TABLES
    t = TABLES['api_call_log']
    since = db.clock.now() - timedelta(hours=hours)
    rows = [dict(x) for x in c.execute(sa.select(t.c.app, t.c.path, t.c.method, t.c.status, t.c.ms, t.c.time).where(t.c.time >= since).limit(200000)).mappings()]
    by_app, by_api = defaultdict(list), defaultdict(list)
    for r in rows:
        by_app[r['app']].append(r)
        by_api[(r['method'], r['path'])].append(r)

    def agg(lst):
        ms = sorted(x['ms'] or 0 for x in lst)
        ok = sum(1 for x in lst if (x['status'] or 0) < 400)
        return {'calls': len(lst), 'ok_pct': round(ok * 100 / len(lst), 1) if lst else None, 'avg_ms': round(sum(ms) / len(ms), 1) if ms else None,
                'p95_ms': ms[int(len(ms) * .95) - 1] if ms else None}
    return {'hours': hours, 'total': agg(rows), 'apps': [{'app': k, **agg(v)} for k, v in sorted(by_app.items(), key=lambda x: -len(x[1]))],
            'apis': [{'method': k[0], 'path': k[1], **agg(v)} for k, v in sorted(by_api.items(), key=lambda x: -len(x[1]))[:50]]}


def topology(c, days=7) -> dict:
    """应用 → API 分组 → 业务对象（/api/e/<实体> 的调用落到实体）。边带调用次数。"""
    from ..schema import BY_NAME, TABLES
    t = TABLES['api_call_log']
    since = db.clock.now() - timedelta(days=days)
    nodes, edges = {}, defaultdict(int)
    for r in c.execute(sa.select(t.c.app, t.c.path).where(t.c.time >= since).limit(200000)):
        app, path = r.app or '?', r.path or ''
        parts = path.split('/')
        grp = parts[2] if len(parts) > 2 else path
        nodes['app:' + app] = {'id': 'app:' + app, 'label': app, 'kind': 'app'}
        nodes['api:' + grp] = {'id': 'api:' + grp, 'label': '/api/' + grp, 'kind': 'api'}
        edges[('app:' + app, 'api:' + grp)] += 1
        if grp == 'e' and len(parts) > 3 and parts[3] in BY_NAME:
            ent = parts[3]
            nodes['obj:' + ent] = {'id': 'obj:' + ent, 'label': _tr(BY_NAME[ent].label), 'kind': 'object'}
            edges[('api:' + grp, 'obj:' + ent)] += 1
    return {'nodes': list(nodes.values()), 'edges': [{'from': a, 'to': b, 'calls': n} for (a, b), n in edges.items()]}


# ───────────────────────── 事件目录 / 应用订阅 ─────────────────────────
GENERIC_EVENTS = (('entity.*.created', '业务对象新增'), ('entity.*.updated', '业务对象修改'), ('entity.*.deleted', '业务对象删除'))
def seed_events(c):
    from ..erp.integration import EVENTS
    have = {r['code'] for r in db.rows(c, 'open_event_type')}
    for code, (_, name) in EVENTS.items():
        if code not in have and code != 'ping':
            db.insert(c, 'open_event_type', {'code': code, 'name': name, 'source': 'ERP', 'version': 'v1', 'status': 'active',
                                             'sample': {'event': code, 'doc_type': '…', 'doc_code': '…', 'data': {}}})
    for code, name in GENERIC_EVENTS:
        if code not in have:
            db.insert(c, 'open_event_type', {'code': code, 'name': name, 'source': _tr('通用'), 'version': 'v1', 'status': 'active',
                                             'sample': {'event': code.replace('*', 'material'), 'doc_type': 'material', 'doc_code': 'M01', 'data': {'id': 1, 'code': 'M01'}}})


def sync_subscription(c, sub_id):
    """应用订阅 → ERP Webhook（复用事件投递：签名、重试退避、死信）。"""
    from ..erp.integration import T as ET
    s = db.get(c, 'open_subscription', sub_id)
    app = db.get(c, 'open_app', s['app'])
    if not s.get('secret'):
        db.update(c, 'open_subscription', sub_id, {'secret': secrets.token_hex(16)}, raw=True)
        s = db.get(c, 'open_subscription', sub_id)
    evs = [x.strip() for x in (s.get('events') or '').split(',') if x.strip()]
    evs = [e.replace('entity.*.', 'entity.') if e.startswith('entity.*.') else e for e in evs]
    on = s.get('status') == 'active' and (app or {}).get('status') == 'approved'
    wt = ET['erp_webhook']
    vals = {'name': f"app:{app['code']}:{sub_id}", 'url': s['url'], 'secret': s['secret'], 'events': evs, 'enabled': on}
    cols = set(wt.c.keys())
    vals = {k: v for k, v in vals.items() if k in cols}
    if s.get('webhook'):
        c.execute(wt.update().where(wt.c.id == s['webhook']).values(**vals))
    else:
        if 'created_at' in cols:
            vals['created_at'] = db.clock_wall()
        wid = c.execute(wt.insert().values(**vals)).inserted_primary_key[0]
        db.update(c, 'open_subscription', sub_id, {'webhook': wid}, raw=True)


def entity_event(c, entity, rid, op):
    """通用对象事件：有应用订阅 entity.<实体>.<动作>（或 entity.*）时才记。"""
    from .. import secretfields
    from ..erp import integration
    if entity.startswith(('api_call_log', 'int_', 'open_', 'erp_', 'notice', 'audit')):
        return
    ev = f'entity.{entity}.{op}'
    chans = [ch for ch in integration._channels(c, ev) if ch.startswith('webhook:')]
    if not chans:
        return
    row = db.get(c, entity, rid) if op != 'deleted' else {'id': rid}
    integration.emit(c, ev, entity, str((row or {}).get('code') or rid), {k: db.jsonable(v) for k, v in secretfields.public(entity, row or {}).items() if k != 'ext'}, channels=chans)


def deliveries(c, app_id, limit=200) -> list:
    from ..erp.integration import T as ET
    subs = [s for s in db.rows(c, 'open_subscription') if s['app'] == app_id and s.get('webhook')]
    chans = [f"webhook:{s['webhook']}" for s in subs]
    if not chans:
        return []
    dt, et = ET['erp_delivery'], ET['erp_event']
    q = sa.select(dt, et.c.event.label('ev'), et.c.doc_code).join(et, et.c.id == dt.c.event).where(dt.c.channel.in_(chans)).order_by(dt.c.id.desc()).limit(limit)
    return [{k: db.jsonable(v) for k, v in dict(r).items()} for r in c.execute(q).mappings()]


# ───────────────────────── 后台：废弃通告 / 死信告警 / 沙箱重置 ─────────────────────────
def deprecation_notice() -> int:
    """已废弃、快到停用日期的接口：提前 N 天（系统参数 open_deprecation_days，默认 30）通知（同一接口同一天只发一次）。"""
    n = 0
    with db.engine.begin() as c:
        days = int(db.setting(c, 'open_deprecation_days') or 30)
        role = db.setting(c, 'open_notify_role') or 'admin'
        today = db.clock.now().date()
        for r in db.rows(c, 'open_api'):
            if r.get('status') != 'deprecated' or not r.get('sunset'):
                continue
            left = (r['sunset'] - today).days
            if 0 <= left <= days:
                title = _tr('接口 {m} {p} 将在 {d} 停用（还有 {k} 天）', m=r['method'], p=r['path'], d=r['sunset'], k=left)[:190]
                if db.get(c, 'notice', title=title):
                    continue
                db.insert(c, 'notice', {'title': title, 'content': _tr('替代接口：{r}', r=r.get('replaced_by') or '—'), 'to_role': role, 'channel': 'inbox', 'level': 'warn',
                                        'link': '/e/open_api', 'source': _tr('开放平台'), 'read': False, 'time': db.clock.now()}, raw=True)
                n += 1
    return n


def dead_letters() -> int:
    """应用订阅的投递进了死信（重试用完）：通知接收角色（系统参数 open_dlq_role，默认 admin）。"""
    from ..erp.integration import T as ET
    dt = ET['erp_delivery']
    with db.engine.begin() as c:
        last = int(db.setting(c, 'open_dlq_last') or 0)
        hooks = [f"webhook:{s['webhook']}" for s in db.rows(c, 'open_subscription') if s.get('webhook')]
        if not hooks:
            return 0
        rows = c.execute(sa.select(dt.c.id, dt.c.channel, dt.c.last_error).where((dt.c.status == 'dead') & (dt.c.id > last) & dt.c.channel.in_(hooks))).all()
        if rows:
            db.insert(c, 'notice', {'title': _tr('应用订阅有 {n} 条事件投递失败（已进死信）', n=len(rows))[:190], 'content': (rows[-1].last_error or '')[:500],
                                    'to_role': db.setting(c, 'open_dlq_role') or 'admin', 'channel': 'inbox', 'level': 'error', 'link': '/open/monitor',
                                    'source': _tr('开放平台'), 'read': False, 'time': db.clock.now()}, raw=True)
            db.set_setting(c, 'open_dlq_last', str(max(r.id for r in rows)), _tr('已告警的最后一条死信'))
        return len(rows)


def sandbox_reset() -> int:
    """沙箱应用按周期（系统参数 open_sandbox_reset_days，默认 7 天）重置：调用计数清零、清掉它的调用日志。"""
    from ..schema import TABLES
    with db.engine.begin() as c:
        days = int(db.setting(c, 'open_sandbox_reset_days') or 7)
        last = db.parse_dt(db.setting(c, 'open_sandbox_reset_at') or '')
        now = db.clock.now()
        if days <= 0 or (last and (now - last).days < days):
            return 0
        n = 0
        t = TABLES['api_call_log']
        for a in db.rows(c, 'open_app', env='sandbox'):
            db.update(c, 'open_app', a['id'], {'calls_today': 0}, raw=True)
            c.execute(t.delete().where(t.c.app == a['code']))
            n += 1
        db.set_setting(c, 'open_sandbox_reset_at', now.strftime('%Y-%m-%d %H:%M:%S'), _tr('沙箱上次重置时间'))
        return n


def field_policy_hook(c, entity, rows):
    """crud.LABEL_HOOKS：调用方是开放应用时按“字段级开放策略”去掉不开放的字段（allow = 只给这些；deny = 不给这些）。全局默认：系统参数 open_field_deny（实体.字段，逗号分隔）。"""
    from .. import context
    u = context.actor() or {}
    if not u.get('is_app') or not rows:
        return
    a = apps_cache().get(u.get('app')) or {}
    pol = a.get('field_policy') or {}
    if isinstance(pol, str):
        try:
            pol = json.loads(pol)
        except ValueError:
            pol = {}
    p = pol.get(entity) or {}
    with db.engine.connect() as c2:
        gdeny = {x.split('.', 1)[1] for x in (db.setting(c2, 'open_field_deny') or '').split(',') if x.strip().startswith(entity + '.')}
    allow, deny = set(p.get('allow') or []), set(p.get('deny') or []) | gdeny
    for r in rows:
        for k in list(r.keys()):
            base = k[:-7] if k.endswith('__label') else k
            if base == 'id':
                continue
            if (allow and base not in allow) or base in deny:
                r.pop(k, None)


field_policy_hook.masks = True          # 修改记录也过一遍（crud._mask_rows）
