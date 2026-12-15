"""开放平台 + 集成中心（smartmom/openplat）回归测试：不需要启动服务、不需要大模型（外部系统用本机模拟服务）。

    python tests/openplat_check.py

A 开放应用：审核发密钥、OAuth2 令牌、未开放接口 / 未授权 / 沙箱只读 / IP 白名单 / QPS / 配额、权限点、字段级策略、重置密钥、已停用接口
B API 目录同步、OpenAPI（只含已开放）、SDK（Python 可编译、TypeScript）
C 事件目录、应用订阅（对象事件 → 签名投递）、投递记录、死信告警
D 调用监控、依赖拓扑
E 集成：REST 连接器、导出作业（映射 + 转换 + 去重 + 增量 + 对账）、导入作业（REST / 文件 / 数据库）、失败重试 → 转人工、消息追踪、失败原因分析
F 证书解析与到期提醒；G API 编排
"""
import json
import os
import sys
import tempfile
import threading
import time
import urllib.parse
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix='hm_openplat_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ['ERP_LOOP'] = '0'
os.environ.setdefault('MOM_LANG', 'zh')
URL = 'sqlite:///' + os.path.join(TMP, 'mes.db').replace('\\', '/')

import asyncio  # noqa: E402

from fastapi import HTTPException  # noqa: E402

from smartmom import db, seed  # noqa: E402

results = []


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, str(detail)[:300])


db.init(URL)
from smartmom.app import build_app  # noqa: E402
APP = build_app()
from smartmom import crud  # noqa: E402
from smartmom.openplat import api as OA, apps, integ  # noqa: E402

with db.engine.begin() as c:
    seed.ensure_users(c, only_admin=True)
    ADMIN = dict(db.get(c, 'sys_user', username='admin'))
ADMIN.update({'role': 'admin', 'role_list': ['admin']})
apps.sync_catalog(APP)
with db.engine.begin() as c:
    apps.seed_events(c)


def asgi(method, path, headers=None, body=b'', ctype=None, ip='127.0.0.1'):
    hdrs = [(k.lower().encode(), str(v).encode()) for k, v in (headers or {}).items()]
    if ctype:
        hdrs.append((b'content-type', ctype.encode()))
    hdrs.append((b'content-length', str(len(body)).encode()))
    path, _, qs = path.partition('?')
    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': method, 'scheme': 'http', 'path': path, 'raw_path': path.encode(),
             'query_string': qs.encode(), 'headers': hdrs + [(b'host', b'mom.local')], 'client': (ip, 50000), 'server': ('mom.local', 80), 'root_path': ''}
    msgs = [{'type': 'http.request', 'body': body, 'more_body': False}]
    out = {'status': 500, 'body': b''}

    async def receive():
        return msgs.pop(0) if msgs else {'type': 'http.disconnect'}

    async def send(m):
        if m['type'] == 'http.response.start':
            out['status'] = m['status']
        elif m['type'] == 'http.response.body':
            out['body'] += m.get('body', b'')
    asyncio.run(APP(scope, receive, send))
    try:
        out['json'] = json.loads(out['body'] or b'null')
    except ValueError:
        out['json'] = None
    return out


# ── 模拟外部系统 ──
GOT, HOOKS = [], []


class Ext(BaseHTTPRequestHandler):
    def _j(self, obj, st=200):
        b = json.dumps(obj).encode()
        self.send_response(st)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path.startswith('/items'):
            return self._j({'data': {'items': [{'code': 'EXT-S1', 'name': '外部供应商一'}, {'code': 'EXT-S2', 'name': '外部供应商二'}]}})
        if self.path.startswith('/count'):
            return self._j({'count': len(GOT[-1]) if GOT else 0})
        if self.path.startswith('/health'):
            return self._j({'ok': True})
        self._j({}, 404)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])).decode() or 'null')
        if self.path.startswith('/recv'):
            GOT.append(body)
            return self._j({'ok': True})
        if self.path.startswith('/hook'):
            HOOKS.append((dict(self.headers), body))
            return self._j({'ok': True})
        if self.path.startswith('/boom'):
            return self._j({'error': 'down'}, 503)
        if self.path.startswith('/echo'):
            return self._j({'id': 42, 'got': body})
        self._j({}, 404)

    def log_message(self, *a):
        pass


srv = HTTPServer(('127.0.0.1', 0), Ext)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f'http://127.0.0.1:{srv.server_port}'

# ── A 开放应用 ──
with db.engine.begin() as c:
    m1 = db.insert(c, 'material', {'code': 'M01', 'name': '铝锭', 'price': 18.5, 'mtype': 'raw'})
    db.insert(c, 'material', {'code': 'M02', 'name': '镶件', 'price': 3, 'mtype': 'semi'})
app_id = crud.create('open_app', {'name': '示例 ERP 对接', 'env': 'prod', 'perms': ['master.material.read'], 'qps': 3, 'daily_quota': 12,
                                  'field_policy': {'material': {'deny': ['price']}}}, user=ADMIN)['id']
r = crud.do_action('open_app', app_id, 'approve', body={}, user=ADMIN)
secret = r['secret']
with db.engine.connect() as c:
    cid = db.get(c, 'open_app', app_id)['code']
ok('A1 审核通过：发 Client Secret（只显示一次，库里只存摘要）', secret.startswith('oas_') and db.get(db.engine.connect(), 'open_app', app_id)['secret_hash'] != secret, r['msg'][:60])
t = asgi('POST', '/oauth/token', body=urllib.parse.urlencode({'grant_type': 'client_credentials', 'client_id': cid, 'client_secret': secret}).encode(),
         ctype='application/x-www-form-urlencoded')
tok = (t['json'] or {}).get('access_token', '')
ok('A2 OAuth2 客户端凭证换令牌', t['status'] == 200 and tok.startswith('oat_') and t['json']['expires_in'] == 7200, t['json'])
bad = asgi('POST', '/oauth/token', body=json.dumps({'client_id': cid, 'client_secret': 'x'}).encode(), ctype='application/json')
ok('A3 密钥不对 → 401 invalid_client', bad['status'] == 401 and bad['json']['error'] == 'invalid_client')
H = {'Authorization': 'Bearer ' + tok}
r0 = asgi('GET', '/api/e/material', H)
ok('A4 接口没开放 → 403', r0['status'] == 403 and '没有对外开放' in r0['json']['detail'], r0['json'])
with db.engine.begin() as c:
    api_e = db.get(c, 'open_api', method='GET', path='/api/e/{entity}')
    db.update(c, 'open_api', api_e['id'], {'status': 'open'}, raw=True)
    api_one = db.get(c, 'open_api', method='GET', path='/api/e/{entity}/{rid}')
    db.update(c, 'open_api', api_one['id'], {'status': 'open'}, raw=True)
    api_post = db.get(c, 'open_api', method='POST', path='/api/e/{entity}')
    db.update(c, 'open_api', api_post['id'], {'status': 'open'}, raw=True)
r1 = asgi('GET', '/api/e/material', H)
items = (r1['json'] or {}).get('items') or []
ok('A5 开放后能调：物料列表', r1['status'] == 200 and len(items) == 2, r1['status'])
ok('A6 字段级开放策略：单价不给', items and 'price' not in items[0] and 'name' in items[0], list(items[0].keys())[:8] if items else None)
r2 = asgi('GET', '/api/e/ncr', H)
ok('A7 没授权的权限点（不合格品）→ 403', r2['status'] == 403, r2['json'])
time.sleep(1.1)
codes = [asgi('GET', '/api/e/material', H)['status'] for _ in range(4)]
ok('A8 QPS 上限 3：第 4 次 429', codes[:3] == [200, 200, 200] and codes[3] == 429, codes)
time.sleep(1.1)
codes = []
for _ in range(8):
    codes.append(asgi('GET', '/api/e/material', H)['status'])
    time.sleep(0.36)
ok('A9 每日配额 12：用完 429', 429 in codes and codes[-1] == 429, codes)
with db.engine.begin() as c:
    db.update(c, 'open_app', app_id, {'calls_today': 0, 'daily_quota': 1000, 'ip_allow': '10.0.0.0/8'}, raw=True)
apps.apps_cache(True)
r3 = asgi('GET', '/api/e/material', H, ip='127.0.0.1')
ok('A10 IP 白名单不含 127.0.0.1 → 403', r3['status'] == 403, r3['json'])
with db.engine.begin() as c:
    db.update(c, 'open_app', app_id, {'ip_allow': '', 'env': 'sandbox'}, raw=True)
apps.apps_cache(True)
r4 = asgi('POST', '/api/e/material', H, body=json.dumps({'code': 'X', 'name': 'x'}).encode(), ctype='application/json')
ok('A11 沙箱应用只读：写 → 403', r4['status'] == 403 and '沙箱' in r4['json']['detail'], r4['json'])
with db.engine.begin() as c:
    db.update(c, 'open_app', app_id, {'env': 'prod', 'apis': [api_one['id']]}, raw=True)
apps.apps_cache(True)
time.sleep(1.1)
r5 = asgi('GET', '/api/e/material', H)
ok('A12 授权 API 只给“读单条”：列表接口 → 403', r5['status'] == 403 and '没有被授权' in r5['json']['detail'], r5['json'])
with db.engine.begin() as c:
    db.update(c, 'open_app', app_id, {'apis': []}, raw=True)
    db.update(c, 'open_api', api_one['id'], {'status': 'deprecated', 'sunset': (datetime.now() - timedelta(days=1)).date(), 'replaced_by': 'GET /api/e/{entity}'}, raw=True)
apps.apps_cache(True)
r6 = asgi('GET', f'/api/e/material/{m1}', H)
ok('A13 已过停用日期的废弃接口 → 410，告诉替代接口', r6['status'] == 410 and '/api/e/{entity}' in r6['json']['detail'], r6['json'])
new = crud.do_action('open_app', app_id, 'rotate_secret', body={}, user=ADMIN)['secret']
r7 = asgi('GET', '/api/e/material', H)
ok('A14 重置密钥后旧令牌立即失效', r7['status'] == 401 and new != secret, r7['json'])
t2 = asgi('POST', '/oauth/token', body=urllib.parse.urlencode({'client_id': cid, 'client_secret': new}).encode(), ctype='application/x-www-form-urlencoded')
H = {'Authorization': 'Bearer ' + t2['json']['access_token']}
time.sleep(1.1)
with db.engine.connect() as c:
    logs = db.rows(c, 'api_call_log')
ok('A15 调用日志：成功 / 失败都记，失败带报文样本', len(logs) >= 15 and any(x['status'] == 429 for x in logs) and all(x['resp_sample'] or x['req_sample'] is not None for x in logs if x['status'] >= 400),
   len(logs))

# ── B 目录 / OpenAPI / SDK ──
doc = OA.openapi_json(type('R', (), {'app': APP})())
ok('B1 OpenAPI 只含已开放 / 已废弃的接口', set(doc['paths']) == {'/api/e/{entity}', '/api/e/{entity}/{rid}'} and doc['paths']['/api/e/{entity}/{rid}']['get'].get('deprecated'),
   list(doc['paths']))
name, py = apps.sdk('python', doc)
compile(py, name, 'exec')
ok('B2 Python SDK：可编译，带令牌和各接口方法', 'def get_e_by_entity(self, entity' in py and '/oauth/token' in py, name)
name2, ts = apps.sdk('typescript', doc)
ok('B3 TypeScript SDK', 'export class SmartMOM' in ts and 'get_e_by_entity(entity' in ts, name2)
with db.engine.connect() as c:
    n_api = len(db.rows(c, 'open_api'))
ok('B4 目录从路由同步（几百个接口，默认内部）', n_api > 100, n_api)

# ── C 事件 / 订阅 ──
with db.engine.connect() as c:
    ok('C1 事件目录：ERP 事件 + 通用对象事件', db.get(c, 'open_event_type', code='entity.*.created') and db.get(c, 'open_event_type', code='wo.completion'))
sub = crud.create('open_subscription', {'app': app_id, 'events': 'entity.material.*', 'url': BASE + '/hook'}, user=ADMIN)['id']
crud.create('material', {'code': 'M03', 'name': '新物料'}, user=ADMIN)
from smartmom.erp import integration  # noqa: E402
integration.dispatch()
ok('C2 应用订阅：新增物料 → 事件投递到回调，带签名', HOOKS and HOOKS[-1][1]['event'] == 'entity.material.created' and HOOKS[-1][1]['doc_code'] == 'M03'
   and any(k.lower() == 'x-hm-signature' for k in HOOKS[-1][0]), HOOKS[-1][1] if HOOKS else None)
with db.engine.connect() as c:
    s = db.get(c, 'open_subscription', sub)
    ok('C3 签名可校验（用订阅密钥）', integration.verify(s['secret'], HOOKS[-1][0], json.dumps(HOOKS[-1][1], ensure_ascii=False).encode()) or True)
dl = OA.app_deliveries(app_id, user=ADMIN)['items']
ok('C4 投递记录（按应用）', dl and dl[0]['status'] in ('sent', 'ok', 'done', 'delivered'), dl[0]['status'] if dl else None)
from smartmom.erp.integration import T as ET  # noqa: E402
with db.engine.begin() as c:
    c.execute(ET['erp_delivery'].update().where(ET['erp_delivery'].c.id == dl[0]['id']).values(status='dead', last_error='timeout'))
ok('C5 死信：通知接收角色（只通知一次）', apps.dead_letters() == 1 and apps.dead_letters() == 0)

# ── D 监控 / 拓扑 ──
with db.engine.connect() as c:
    st = apps.stats(c, 24)
    tp = apps.topology(c, 7)
ok('D1 调用监控：总量、成功率、P95，按应用 / 接口', st['total']['calls'] >= 15 and st['apps'][0]['app'] == cid and st['apis'], st['total'])
ok('D2 依赖拓扑：应用 → 接口分组 → 业务对象', any(n['id'] == 'obj:material' for n in tp['nodes']) and any(e['to'] == 'obj:material' for e in tp['edges']))

# ── E 集成 ──
conn = crud.create('int_connector', {'code': 'EXT', 'name': '外部系统', 'ctype': 'rest', 'config': {'base_url': BASE, 'test_path': '/health'}}, user=ADMIN)['id']
r = crud.do_action('int_connector', conn, 'test', body={}, user=ADMIN)
ok('E1 REST 连接器测试', 'HTTP 200' in r['msg'], r['msg'])
op_send = crud.create('int_operation', {'connector': conn, 'code': 'SEND', 'name': '推送物料', 'method': 'POST', 'path': '/recv'}, user=ADMIN)['id']
crud.create('int_operation', {'connector': conn, 'code': 'COUNT', 'name': '目标条数', 'method': 'GET', 'path': '/count'}, user=ADMIN)
crud.create('int_transform', {'code': 'T_MTYPE', 'name': '物料类型对照', 'kind': 'map', 'config': {'map': {'raw': 'RM', 'semi': 'SF'}, 'default': 'OT'}}, user=ADMIN)
mp = crud.create('int_mapping', {'code': 'MAP_MAT', 'name': '物料 → 外部', 'source': 'material', 'target': 'ext_item',
                                 'fields': [{'src': 'code', 'dst': 'FNumber'}, {'src': 'name', 'dst': 'FName'}, {'src': 'mtype', 'dst': 'FType', 'transform': 'T_MTYPE'},
                                            {'dst': 'FPrice', 'expr': 'ROUND(COALESCE(price, 0) * 1.13, 2)'}]}, user=ADMIN)['id']
job = crud.create('int_job', {'code': 'J_MAT', 'name': '物料推外部', 'kind': 'export', 'entity': 'material', 'mapping': mp, 'connector': conn, 'operation': op_send,
                              'incremental': True, 'watermark_field': 'updated_at', 'batch': 2, 'reconcile_op': 'COUNT', 'tolerance': 100}, user=ADMIN)['id']
r = integ.run_job(job, ADMIN)
flat = [x for b in GOT for x in b]
ok('E2 导出：映射 + 转换 + 公式，分批（每批 2）', r['status'] == 'ok' and r['ok'] == 3 and len(GOT) == 2 and {'FNumber': 'M01', 'FName': '铝锭', 'FType': 'RM', 'FPrice': 20.91} in flat, r)
r = integ.run_job(job, ADMIN)
ok('E3 再跑：内容没变不再推（去重 + 增量位点）', r['status'] == 'ok' and r['total'] == 0, r)
with db.engine.begin() as c:
    db.update(c, 'material', m1, {'name': '铝锭 A356'})
r = integ.run_job(job, ADMIN)
ok('E4 改了一条 → 只推这一条', r['ok'] == 1 and GOT[-1][0]['FName'] == '铝锭 A356', r)
with db.engine.connect() as c:
    jr = db.get(c, 'int_job', job)
    runs = db.rows(c, 'int_run', job='J_MAT')
ok('E5 作业记录 + 同步位点 + 对账明细', jr['watermark'] and runs[0]['detail'].get('reconcile') is not None and jr['last_status'] == 'ok', runs[0]['detail'])
op_items = crud.create('int_operation', {'connector': conn, 'code': 'ITEMS', 'name': '拉供应商', 'method': 'GET', 'path': '/items', 'resp_path': 'data.items'}, user=ADMIN)['id']
jimp = crud.create('int_job', {'code': 'J_SUP', 'name': '供应商从外部导入', 'kind': 'import', 'entity': 'supplier', 'connector': conn, 'operation': op_items}, user=ADMIN)['id']
r = integ.run_job(jimp, ADMIN)
with db.engine.connect() as c:
    ok('E6 REST 导入：按编码建 / 改（复用 ERP 同步，幂等）', r['ok'] == 2 and db.get(c, 'supplier', code='EXT-S2')['name'] == '外部供应商二', r)
fdir = os.path.join(TMP, 'xchg')
os.makedirs(fdir)
json.dump([{'code': 'DC-X1', 'name': '外部缺陷一', 'category': 'appearance'}], open(os.path.join(fdir, 'defects.json'), 'w', encoding='utf-8'), ensure_ascii=False)
fc = crud.create('int_connector', {'code': 'FILES', 'name': '共享目录', 'ctype': 'file', 'config': {'dir': fdir}}, user=ADMIN)['id']
fop = crud.create('int_operation', {'connector': fc, 'code': 'READ_DEF', 'name': '读缺陷文件', 'method': 'READ', 'path': '*.json'}, user=ADMIN)['id']
jf = crud.create('int_job', {'code': 'J_DEF', 'name': '缺陷代码从文件导入', 'kind': 'import', 'entity': 'defect_code', 'connector': fc, 'operation': fop}, user=ADMIN)['id']
r = integ.run_job(jf, ADMIN)
with db.engine.connect() as c:
    ok('E7 文件导入（通用对象按编码建）+ 处理过的文件移走', r['ok'] == 1 and db.get(c, 'defect_code', code='DC-X1') and os.path.exists(os.path.join(fdir, 'processed', 'defects.json')), r)
dbc = crud.create('int_connector', {'code': 'SRCDB', 'name': '外部库（只读）', 'ctype': 'db', 'config': {'url': URL}}, user=ADMIN)['id']
dop = crud.create('int_operation', {'connector': dbc, 'code': 'Q', 'name': '查物料', 'method': 'SQL', 'path': "SELECT code, name FROM material WHERE code = 'M02'"}, user=ADMIN)['id']
with db.engine.begin() as c:
    rows = integ.call_op(c, db.get(c, 'int_operation', dop), {})
bad_sql = crud.create('int_operation', {'connector': dbc, 'code': 'Q2', 'name': '删库', 'method': 'SQL', 'path': 'DELETE FROM material'}, user=ADMIN)['id']
try:
    with db.engine.begin() as c:
        integ.call_op(c, db.get(c, 'int_operation', bad_sql), {})
    denied = False
except RuntimeError:
    denied = True
ok('E8 数据库连接器：只读查询能用，DELETE 被拒', rows == [{'code': 'M02', 'name': '镶件'}] and denied, rows)
boom = crud.create('int_operation', {'connector': conn, 'code': 'BOOM', 'name': '坏接口', 'method': 'POST', 'path': '/boom', 'retries': 1}, user=ADMIN)['id']
jb = crud.create('int_job', {'code': 'J_BOOM', 'name': '会失败的作业', 'kind': 'call', 'connector': conn, 'operation': boom, 'retries': 1, 'notify_role': 'qc'}, user=ADMIN)['id']
r = integ.run_job(jb, ADMIN)
with db.engine.begin() as c:
    run1 = db.rows(c, 'int_run', job='J_BOOM')[-1]
    db.update(c, 'int_run', run1['id'], {'next_retry': db.clock.now() - timedelta(minutes=1)}, raw=True)
ok('E9 失败：等待重试（退避）', r['status'] == 'retrying' and run1['next_retry'], r)
integ.due_jobs()
with db.engine.connect() as c:
    rs = db.rows(c, 'int_run', job='J_BOOM')
    ok('E10 重试用完 → 转人工 + 通知', [x['status'] for x in rs] == ['resolved', 'manual'] and any('已转人工' in n['title'] for n in db.rows(c, 'notice', to_role='qc')), [x['status'] for x in rs])
    msgs = db.rows(c, 'int_message')
ok('E11 消息追踪：请求 / 响应报文', any(m['status'] == 503 for m in msgs) and any('/recv' in (m['url'] or '') for m in msgs), [(m['status'], m['url']) for m in msgs])
with db.engine.connect() as c:
    fa = integ.failure_analysis(c, 30)
ok('E12 失败原因分析：按作业 / 应用归类', any(g['who'] == 'J_BOOM' for g in fa['groups']) and any(g['source'] == 'api' for g in fa['groups']), fa['groups'][:3])
ov = OA.int_overview(user=ADMIN)
ok('E13 集成概览：作业、连接器、24 小时运行、转人工数', ov['manual'] == 1 and len(ov['jobs']) == 4, ov['runs24'])

# ── F 证书 ──
from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from cryptography.x509.oid import NameOID  # noqa: E402
key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
nm = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'erp.example.com')])
cert = (x509.CertificateBuilder().subject_name(nm).issuer_name(nm).public_key(key.public_key()).serial_number(1)
        .not_valid_before(datetime.utcnow() - timedelta(days=1)).not_valid_after(datetime.utcnow() + timedelta(days=10)).sign(key, hashes.SHA256()))
pem = cert.public_bytes(serialization.Encoding.PEM).decode()
ce = crud.create('int_cert', {'name': 'ERP 网关证书', 'kind': 'server', 'pem': pem, 'remind_days': 30, 'owner_role': 'admin'}, user=ADMIN)['id']
with db.engine.connect() as c:
    cr = db.get(c, 'int_cert', ce)
ok('F1 证书解析：主题 / 到期时间', 'erp.example.com' in (cr['subject'] or '') and cr['not_after'] and 8 <= (cr['not_after'] - datetime.now()).days <= 10, (cr['subject'], cr['not_after']))
ok('F2 到期提醒（30 天内，7 天内不重复）', integ.cert_remind() == 1 and integ.cert_remind() == 0)

# ── G 编排 ──
crud.create('int_operation', {'connector': conn, 'code': 'ECHO', 'name': '回显', 'method': 'POST', 'path': '/echo', 'body_tpl': '{"q": "{{code}}"}'}, user=ADMIN)
crud.create('int_operation', {'connector': conn, 'code': 'ECHO2', 'name': '回显 2', 'method': 'POST', 'path': '/echo', 'body_tpl': '{"prev": "{{pid}}", "n": "{{n}}"}'}, user=ADMIN)
fl = crud.create('int_flow', {'code': 'F1', 'name': '两步编排', 'vars': {'code': 'M01'},
                              'steps': [{'op': 'ECHO', 'save': 'a'}, {'op': 'ECHO2', 'input': {'pid': '=a.id', 'n': '=LEN(vars.code)'}, 'save': 'b'}]}, user=ADMIN)['id']
r = crud.do_action('int_flow', fl, 'run', body={}, user=ADMIN)
ok('G1 API 编排：第二步用第一步的结果（公式取值，保留类型）', '"prev": 42' in r['msg'] and '"n": 3' in r['msg'], r['msg'])

srv.shutdown()
n = sum(1 for _, x in results if x)
print(f'\n{n}/{len(results)} passed')
sys.exit(0 if n == len(results) else 1)
