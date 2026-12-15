"""系统管理中心（smartmom/sysadmin）回归测试：不需要启动服务、不需要大模型。

    python tests/sysadmin_check.py

A 消息通道（Webhook / 企业微信格式、失败记录）与模板   B 特性开关（范围、灰度）   C 系统公告与维护窗口
D 登录日志、会话（令牌带 sid、强制下线）、登录终端（停用 / 限角色 / 必须从终端登录）   E 角色互斥   F 权限交接
G 敏感字段脱敏   H 个人信息同意   I 数据留存（试算、归档、受保护对象）   J 文件与回收站、上传限制   K 健康检查与派发
L 定时任务   M 日程与提醒   N 应用中心   O 翻译管理（覆盖译文优先）   P 配置引用分析、有效权限查询
"""
import json
import os
import sys
import tempfile
import threading
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix='hm_sysadmin_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ.setdefault('MOM_LANG', 'zh')
URL = 'sqlite:///' + os.path.join(TMP, 'mes.db').replace('\\', '/')

from fastapi import HTTPException  # noqa: E402
import asyncio  # noqa: E402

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
from smartmom import auth, context, crud  # noqa: E402
from smartmom.sysadmin import api as SA, channels, misc, ops, security  # noqa: E402

with db.engine.begin() as c:
    seed.ensure_users(c, only_admin=True)
    ADMIN = dict(db.get(c, 'sys_user', username='admin'))
    misc.seed_apps(c)
    misc.seed_std(c)
ADMIN.update({'role': 'admin', 'role_list': ['admin']})

# ── A 消息通道 ──
GOT = []


class H(BaseHTTPRequestHandler):
    def do_POST(self):
        GOT.append(json.loads(self.rfile.read(int(self.headers['Content-Length'])).decode()))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"errcode":0}')

    def log_message(self, *a):
        pass


srv = HTTPServer(('127.0.0.1', 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
hook = f'http://127.0.0.1:{srv.server_port}/hook'
ch1 = crud.create('msg_channel', {'code': 'WX', 'name': '企业微信群', 'ctype': 'wecom', 'config': {'url': hook}}, user=ADMIN)['id']
r = crud.do_action('msg_channel', ch1, 'test', body={}, user=ADMIN)
ok('A1 企业微信机器人：发送测试（markdown 格式）', GOT and GOT[-1].get('msgtype') == 'markdown' and '测试消息' in GOT[-1]['markdown']['content'], GOT[-1:])
ch2 = crud.create('msg_channel', {'code': 'BAD', 'name': '坏地址', 'ctype': 'webhook', 'config': {'url': 'http://127.0.0.1:9/none'}}, user=ADMIN)['id']
rr, d = raises(lambda: crud.do_action('msg_channel', ch2, 'test', body={}, user=ADMIN))
with db.engine.connect() as c:
    logs = db.rows(c, 'msg_log')
ok('A2 发不出去：400 + 发送记录记失败', rr and any(x['result'] == 'fail' for x in logs) and any(x['result'] == 'ok' for x in logs), d)
with db.engine.begin() as c:
    db.insert(c, 'msg_template', {'code': 'T_OVERDUE', 'name': '超时', 'channel': 'WX', 'title_tpl': '{code} 已超时 {h} 小时', 'body_tpl': '负责人 {who}', 'status': 'active'})
    t, b, chn = channels.render(c, 'T_OVERDUE', {'code': 'PO1', 'h': 5})
ok('A3 消息模板渲染（缺的变量保留）', t == 'PO1 已超时 5 小时' and b == '负责人 {who}' and chn == 'WX', (t, b))
bad = []
for tpl in ('{code.__class__}', '{code[0]}', '{code:>99999999}'):
    try:
        channels.fill(tpl, {'code': 'PO1'})
        bad.append(tpl)
    except ValueError:
        pass
ok('A3b message template: only variable names, no attributes, indexes or huge padding', not bad and channels.fill('{code} {x}', {'code': 'PO1'}) == 'PO1 {x}', bad)
n0 = len(GOT)
with db.engine.begin() as c:
    channels.send(c, 'WX', '预警', '内容', role='qc')
    has_notice = any(n['title'] == '预警' for n in db.rows(c, 'notice', to_role='qc'))
import time  # noqa: E402
for _ in range(20):
    if len(GOT) > n0:
        break
    time.sleep(0.1)
ok('A4 send：写站内消息 + 后台推外部通道', has_notice and len(GOT) > n0)

# ── B 特性开关 ──
QC = {'username': 'qc1', 'role_list': ['qc']}
OP = {'username': 'op1', 'role_list': ['operator']}
f1 = {'key': 'new_ui', 'enabled': True, 'scope': 'roles', 'targets': 'qc', 'rollout': 100}
f2 = {'key': 'half', 'enabled': True, 'scope': 'all', 'rollout': 50}
ok('B1 按角色生效', misc.flag_on(f1, QC) and not misc.flag_on(f1, OP))
hits = sum(misc.flag_on(f2, {'username': f'u{i}', 'role_list': []}) for i in range(400))
ok('B2 灰度 50%：大约一半人开（且同一人结果稳定）', 140 < hits < 260 and misc.flag_on(f2, {'username': 'u1'}) == misc.flag_on(f2, {'username': 'u1'}), hits)
ok('B3 关闭的开关谁都不开', not misc.flag_on({**f1, 'enabled': False}, QC))

# ── C 公告与维护窗口 ──
now = db.clock.now()
with db.engine.begin() as c:
    db.insert(c, 'announcement', {'title': '周日停机维护', 'level': 'maint', 'start': now + timedelta(hours=10), 'end': now + timedelta(hours=14), 'active': True})
    db.insert(c, 'announcement', {'title': '只给质检看', 'level': 'info', 'start': now - timedelta(hours=1), 'end': now + timedelta(hours=1), 'roles': 'qc', 'active': True})
    db.insert(c, 'announcement', {'title': '已过期', 'level': 'info', 'start': now - timedelta(days=2), 'end': now - timedelta(days=1), 'active': True})
    a_qc = [x['title'] for x in misc.active_announcements(c, QC)]
    a_op = [x['title'] for x in misc.active_announcements(c, OP)]
ok('C1 公告按时间和角色过滤；维护窗口提前 24 小时显示', set(a_qc) == {'周日停机维护', '只给质检看'} and a_op == ['周日停机维护'], (a_qc, a_op))
n1 = ops.maint_notice()
n2 = ops.maint_notice()
ok('C2 维护窗口提前通知（只发一次）', n1 == 1 and n2 == 0)

# ── D 登录、会话、终端 ──
class _Resp:
    def __init__(self, status, body):
        self.status_code, self.content = status, body
        self.text = body.decode('utf-8', 'replace')

    def json(self):
        return json.loads(self.content or b'{}')


class _Client:
    """最小的 ASGI 调用（B 机的 Python 没装 httpx，不能用 TestClient）。"""

    def _call(self, method, path, headers=None, body=b'', ctype=None):
        hdrs = [(k.lower().encode(), str(v).encode()) for k, v in (headers or {}).items()]
        if ctype:
            hdrs.append((b'content-type', ctype.encode()))
        hdrs.append((b'content-length', str(len(body)).encode()))
        path, _, qs = path.partition('?')
        scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': method, 'scheme': 'http', 'path': path, 'raw_path': path.encode(),
                 'query_string': qs.encode(), 'headers': hdrs, 'client': ('127.0.0.1', 50000), 'server': ('127.0.0.1', 80), 'root_path': ''}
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
        return _Resp(out['status'], out['body'])

    def post(self, path, json=None, headers=None, files=None):
        if files:
            name, (fn, data, ct) = next(iter(files.items()))
            bd = 'XXBOUNDARYXX'
            nl = '\r\n'
            head = f'--{bd}{nl}Content-Disposition: form-data; name="{name}"; filename="{fn}"{nl}Content-Type: {ct}{nl}{nl}'
            body = head.encode() + data + f'{nl}--{bd}--{nl}'.encode()
            return self._call('POST', path, headers, body, f'multipart/form-data; boundary={bd}')
        import json as _j
        return self._call('POST', path, headers, _j.dumps(json or {}).encode(), 'application/json')

    def get(self, path, headers=None):
        return self._call('GET', path, headers)


cl = _Client()
with db.engine.begin() as c:
    db.insert(c, 'sys_user', {'username': 'op1', 'name': '操作乙', 'roles': 'operator', 'active': True, 'password_hash': auth.hash_pw('pw123456')})
    db.insert(c, 'sys_user', {'username': 'qc1', 'name': '质检甲', 'roles': 'qc', 'active': True, 'password_hash': auth.hash_pw('pw123456')})
res = cl.post('/api/login', json={'username': 'op1', 'password': 'pw123456'})
tok = res.json().get('token')
claims = auth.read_claims(tok)
ok('D1 登录：令牌带会话号，记在线会话和登录日志', res.status_code == 200 and claims.get('sid') and claims.get('iat'), claims)
r2 = cl.get('/api/sysadmin/flags', headers={'Authorization': 'Bearer ' + tok})
ok('D2 带令牌访问正常', r2.status_code == 200, r2.text[:100])
cl.post('/api/login', json={'username': 'op1', 'password': 'wrong'})
with db.engine.begin() as c:
    ll = db.rows(c, 'login_log')
    sess = db.get(c, 'user_session', sid=claims['sid'])
ok('D3 登录日志：成功 + 失败', [x['result'] for x in ll] == ['ok', 'fail'], [x['result'] for x in ll])
crud.do_action('user_session', sess['id'], 'revoke', body={}, user=ADMIN)
r3 = cl.get('/api/sysadmin/flags', headers={'Authorization': 'Bearer ' + tok})
ok('D4 强制下线后：令牌失效（401）', r3.status_code == 401, r3.text[:100])
crud.create('login_terminal', {'code': 'T-QC', 'name': '质检室电脑', 'ttype': 'pc', 'roles': 'qc'}, user=ADMIN)
r4 = cl.post('/api/login', json={'username': 'op1', 'password': 'pw123456', 'terminal': 'T-QC'})
r5 = cl.post('/api/login', json={'username': 'qc1', 'password': 'pw123456', 'terminal': 'T-QC'})
with db.engine.connect() as c:
    term = db.get(c, 'login_terminal', code='T-QC')
ok('D5 限角色的终端：操作工被拦（403、日志记拦截），质检能登，终端记最近登录', r4.status_code == 403 and r5.status_code == 200 and term['last_user'] == 'qc1'
   and db.rows(db.engine.connect(), 'login_log')[-2]['result'] == 'blocked', r4.text[:120])
with db.engine.begin() as c:
    db.set_setting(c, 'terminal_roles', 'operator', '')
r6 = cl.post('/api/login', json={'username': 'op1', 'password': 'pw123456'})
with db.engine.begin() as c:
    db.set_setting(c, 'terminal_roles', '', '')
ok('D6 操作工只能从登记终端登录（系统参数）', r6.status_code == 403, r6.text[:100])

# ── E 角色互斥 ──
crud.create('role_conflict', {'role_a': 'planner', 'role_b': 'qc', 'action': 'block', 'reason': '计划与检验分离'}, user=ADMIN)
rc2 = crud.create('role_conflict', {'role_a': 'warehouse', 'role_b': 'qc', 'action': 'warn'}, user=ADMIN)['id']
rr, d = raises(lambda: crud.create('sys_user', {'username': 'x1', 'roles': 'planner,qc'}, user=ADMIN))
ok('E1 同时授予互斥角色 → 400', rr and '互斥' in d, d)
crud.create('sys_user', {'username': 'x2', 'roles': 'warehouse,qc'}, user=ADMIN)
with db.engine.connect() as c:
    ok('E2 提醒级：能保存，给操作人提醒', any('互斥' in n['title'] for n in db.rows(c, 'notice', to_user='admin')))
r = crud.do_action('role_conflict', rc2, 'scan', body={}, user=ADMIN)
ok('E3 检查现有用户：1 人违规', '1 个用户' in r['msg'], r['msg'])

# ── F 权限交接 ──
from smartmom.schema import approval_t  # noqa: E402
with db.engine.begin() as c:
    a_id = db.get(c, 'sys_user', username='qc1')['id']
    b_id = db.insert(c, 'sys_user', {'username': 'qc2', 'name': '质检丙', 'roles': 'operator', 'active': True})
    ap = c.execute(approval_t.insert().values(kind='flow', title='给质检甲', assignee_role='user:qc1', status='pending', created_at=now)).inserted_primary_key[0]
    sup = db.insert(c, 'supplier', {'code': 'S01', 'name': '甲'})
    po_open = db.insert(c, 'purchase_order', {'supplier': sup, 'status': 'draft', 'buyer': '质检甲'})
    po_closed = db.insert(c, 'purchase_order', {'supplier': sup, 'status': 'closed', 'buyer': '质检甲'})
ho = crud.create('handover', {'from_user': a_id, 'to_user': b_id, 'reason': '调岗', 'disable_from': True}, user=ADMIN)['id']
r = crud.do_action('handover', ho, 'execute', body={}, user=ADMIN)
with db.engine.connect() as c:
    b = db.get(c, 'sys_user', b_id)
    ok('F1 角色并给接收人', set(b['roles'].split(',')) == {'operator', 'qc'}, b['roles'])
    ok('F2 指定人待办审批转给接收人', c.execute(approval_t.select().where(approval_t.c.id == ap)).mappings().first()['assignee_role'] == 'user:qc2')
    ok('F3 开着的单据负责人改成接收人，已关闭的不动', db.get(c, 'purchase_order', po_open)['buyer'] == '质检丙' and db.get(c, 'purchase_order', po_closed)['buyer'] == '质检甲')
    ok('F4 交出人停用、交接单已执行', not db.get(c, 'sys_user', a_id)['active'] and db.get(c, 'handover', ho)['status'] == 'done', r['msg'])
rr, d = raises(lambda: crud.do_action('handover', ho, 'execute', body={}, user=ADMIN))
ok('F5 不能重复执行', rr, d)

# ── G 脱敏 ──
ok('G1 脱敏方式', security.mask_value('13812345678', 'phone') == '138****5678' and security.mask_value('张三丰', 'name') == '张**'
   and security.mask_value('abc@x.com', 'email') == 'a**@x.com' and security.mask_value('6222020200112233', 'bank') == '************2233'
   and security.mask_value('ABCDEFG', 'custom', 2, 1) == 'AB****G', security.mask_value('13812345678', 'phone'))
crud.create('mask_rule', {'entity': 'supplier', 'field': 'name', 'method': 'name', 'exempt_roles': 'purchaser'}, user=ADMIN)
security._mask_cache['at'] = 0
with db.engine.connect() as c:
    context.set_actor({'username': 'op1', 'role_list': ['operator'], 'roles': 'operator'})
    rows = [dict(db.get(c, 'supplier', sup))]
    crud.attach_labels(c, 'supplier', rows)
    masked = rows[0]['name']
    context.set_actor({'username': 'p', 'role_list': ['purchaser'], 'roles': 'purchaser'})
    rows = [dict(db.get(c, 'supplier', sup))]
    crud.attach_labels(c, 'supplier', rows)
    plain = rows[0]['name']
    context.set_actor(None)
ok('G2 列表 / 详情出去前脱敏，豁免角色看明文', masked == '甲*' and plain == '甲', (masked, plain))
with db.engine.begin() as c:
    s2 = db.insert(c, 'supplier', {'code': 'S02', 'name': '某某供应公司'})
with db.engine.connect() as c:
    context.set_actor({'username': 'op1', 'role_list': ['operator'], 'roles': 'operator'})
    rows = [dict(db.get(c, 'supplier', s2))]
    crud.attach_labels(c, 'supplier', rows)
    context.set_actor(None)
ok('G3 长名字按“保留姓”遮盖', rows[0]['name'] == '某*****', rows[0]['name'])
from smartmom.services import ai as _ai  # noqa: E402
_mgr = {'username': 'm1', 'role_list': ['manager'], 'roles': 'manager'}
_adm = {'username': 'admin', 'role_list': ['admin'], 'roles': 'admin'}
_q = "select code, name from supplier order by code"
r1, r2 = _ai.run_sql(_q, user=_mgr), _ai.run_sql(_q, user=_adm)
ok('G4 AI 只读 SQL（助手 / 智能体 SQL 节点 / MCP query_sql）也脱敏，管理员看明文',
   r1['rows'] and all(row[1] == '******' for row in r1['rows']) and any(row[1] == '某某供应公司' for row in r2['rows']), (r1['rows'][:2], r2['rows'][:2]))
r3 = _ai.run_sql("select s.name || '' as n, upper(name) as u, (select max(name) from supplier) as m from supplier s", user=_mgr)
ok('G5 别名、表达式、子查询也拿不到明文', r3['rows'] and all('供应' not in str(v) and v != '甲' for row in r3['rows'] for v in row), r3['rows'][:2])

# ── H 个人信息同意 ──
with db.engine.begin() as c:
    emp = db.insert(c, 'employee', {'code': 'E01', 'name': '王五'})
    doc = db.insert(c, 'consent_doc', {'code': 'PI-01', 'title': '人脸考勤个人信息处理', 'purpose': '考勤', 'version': 'V2', 'status': 'active'})
cr = crud.create('consent_record', {'employee': emp, 'doc': doc}, user=ADMIN)['id']
with db.engine.connect() as c:
    x = db.get(c, 'consent_record', cr)
ok('H1 签署：版本 / 目的 / 时间自动带', x['version'] == 'V2' and x['purpose'] == '考勤' and x['signed_at'])
crud.do_action('consent_record', cr, 'withdraw', body={}, user=ADMIN)
with db.engine.connect() as c:
    ok('H2 撤回同意', db.get(c, 'consent_record', cr)['status'] == 'withdrawn')

# ── I 数据留存 ──
with db.engine.begin() as c:
    for i in range(5):
        nid = db.insert(c, 'notice', {'title': f'旧通知{i}', 'channel': 'inbox', 'level': 'info', 'read': True, 'time': now - timedelta(days=60)}, raw=True)
        db.update(c, 'notice', nid, {'created_at': now - timedelta(days=60)}, raw=True)
pol = crud.create('retention_policy', {'entity': 'notice', 'name': '站内消息保留 30 天', 'date_field': 'created_at', 'keep_days': 30, 'action': 'archive'}, user=ADMIN)['id']
r = crud.do_action('retention_policy', pol, 'dry_run', body={}, user=ADMIN)
ok('I1 试算：5 条到期', r['count'] == 5, r['msg'])
r = crud.do_action('retention_policy', pol, 'run', body={}, user=ADMIN)
arc = os.path.join(TMP, 'archive', 'notice')
ok('I2 执行：归档到 jsonl 再删', r['count'] == 5 and os.path.isdir(arc) and os.listdir(arc), r['msg'])
p2 = crud.create('retention_policy', {'entity': 'sys_user', 'name': '坏', 'keep_days': 1}, user=ADMIN)['id']
rr, d = raises(lambda: crud.do_action('retention_policy', p2, 'dry_run', body={}, user=ADMIN))
ok('I3 受保护的对象不能清', rr, d)

# ── J 文件与回收站 ──
fd = ops.files_dir()
tokn = 'ab' * 12
open(os.path.join(fd, tokn), 'wb').write(b'x' * 100)
json.dump({'name': '图纸.pdf', 'size': 100, 'by': 'admin', 'at': '2026-11-01 08:00:00'}, open(os.path.join(fd, tokn + '.json'), 'w', encoding='utf-8'), ensure_ascii=False)
ok('J1 文件列表', [f['name'] for f in ops.list_files()] == ['图纸.pdf'])
ops.move_file(tokn, True, ADMIN)
ok('J2 删除进回收站', not ops.list_files() and ops.list_files(trash=True)[0]['deleted_by'] == 'admin')
ops.move_file(tokn, False)
ok('J3 从回收站恢复', ops.list_files()[0]['name'] == '图纸.pdf')
ops.move_file(tokn, True, ADMIN)
ok('J4 清理回收站（0 天）', ops.purge_trash(0) == 1 and not ops.list_files(trash=True))
with db.engine.begin() as c:
    db.set_setting(c, 'file_ext_allow', 'pdf,png', '')
r = cl.post('/api/impl/files', headers={'Authorization': 'Bearer ' + auth.make_token(ADMIN)}, files={'file': ('a.exe', b'MZ', 'application/octet-stream')})
ok('J5 文件配置：不允许的扩展名 415', r.status_code == 415, r.text[:120])

# ── K 健康检查 ──
res = ops.health_run(ADMIN)
keys = {i['key'] for i in res['items']}
ok('K1 健康检查项齐（结构、磁盘、备份、审批、异常、终端、账号、巡检）', {'schema', 'disk', 'backup', 'approvals', 'terminal', 'users'} <= keys, sorted(keys))
with db.engine.connect() as c:
    ok('K2 问题派给责任角色（站内通知）', any(n['source'] == '系统健康检查' for n in db.rows(c, 'notice')))
    ok('K3 记一次检查记录', len(db.rows(c, 'health_run')) == 1)

# ── L 定时任务 ──
with db.engine.connect() as c:
    js = ops.jobs(c)
ok('L1 定时任务一览：备份、健康检查、留存、回收站', {'每日定时备份', '系统健康检查', '数据留存', '回收站清理'} <= {j['name'] for j in js}, [j['name'] for j in js])

# ── M 日程 ──
ev = crud.create('cal_event', {'title': '供应商审核会', 'start': str(now + timedelta(minutes=10))[:19], 'end': str(now + timedelta(hours=1))[:19],
                               'participants': 'qc2', 'remind_min': 15}, user=ADMIN)['id']
with db.engine.begin() as c:
    c.execute(approval_t.insert().values(kind='flow', title='给管理员的审批', assignee_role='manager', status='pending', created_at=now - timedelta(hours=2)))
with db.engine.connect() as c:
    feed = misc.calendar_feed(c, ADMIN, now - timedelta(days=1), now + timedelta(days=2))
ok('M1 我的日程：自己的日程 + 待我审批', any(x['kind'] == 'event' for x in feed) and any(x['kind'] == 'approval' for x in feed), [x['kind'] for x in feed])
ok('M2 提醒：创建人和参与人各一条（只提醒一次）', ops.calendar_remind() == 1 and ops.calendar_remind() == 0
   and db.rows(db.engine.connect(), 'notice', to_user='qc2') and db.get(db.engine.connect(), 'cal_event', ev)['owner'] == 'admin')

# ── N 应用中心 ──
with db.engine.connect() as c:
    a = misc.apps(c)
q_app = next(x for x in a['items'] if x['code'] == 'quality')
SA.app_toggle(q_app['id'], {'enabled': False}, user=ADMIN)
with db.engine.connect() as c:
    ok('N1 停用质量应用 → 菜单分组 quality 隐藏', 'quality' in misc.apps(c)['disabled_nav'])
s_app = next(x for x in a['items'] if x['code'] == 'system')
rr, d = raises(lambda: SA.app_toggle(s_app['id'], {'enabled': False}, user=ADMIN))
ok('N2 系统应用不能停用', rr, d)

# ── O 翻译管理 ──
from smartmom import i18n  # noqa: E402
SA.i18n_override({'lang': 'en', 'scope': 'backend', 'source': '账号或密码不对', 'text': 'Wrong account or password!'}, user=ADMIN)
with i18n.use('en'):
    t1 = i18n._tr('账号或密码不对')
SA.i18n_override({'lang': 'en', 'scope': 'web', 'source': 'common.save', 'text': 'Save it'}, user=ADMIN)
ok('O1 后端覆盖译文优先于消息目录', t1 == 'Wrong account or password!', t1)
ok('O2 界面覆盖译文（给前端合并）', SA.i18n_web('en') == {'common': {'save': 'Save it'}})
SA.i18n_override({'lang': 'en', 'scope': 'backend', 'source': '账号或密码不对', 'text': ''}, user=ADMIN)
with i18n.use('en'):
    t2 = i18n._tr('账号或密码不对')
ok('O3 清空覆盖 → 回到消息目录', t2 != t1, t2)
found = SA.i18n_search('保存', user=ADMIN)['items']
ok('O4 搜原文：后端和界面词条都能找到', any(x['scope'] == 'web' for x in found), len(found))

# ── P 配置引用分析 / 有效权限 ──
with db.engine.connect() as c:
    refs = misc.config_refs(c, 'notice')
ok('P1 配置引用分析：站内消息被数据留存策略引用', any(x['kind'] == '数据留存' for x in refs), refs[:2])
ep = SA.effective_perms('qc2', user=ADMIN)
ok('P2 有效权限查询：角色合并后的权限点（质检能改不合格品，不能改采购订单）', 'qc' in ep['roles'] and any(p['perm'] == 'quality.ncr.update' for p in ep['perms'])
   and not any(p['perm'] == 'purchase.purchase_order.update' for p in ep['perms']), len(ep['perms']))

srv.shutdown()
n = sum(1 for _, x in results if x)
print(f'\n{n}/{len(results)} passed')
sys.exit(0 if n == len(results) else 1)
