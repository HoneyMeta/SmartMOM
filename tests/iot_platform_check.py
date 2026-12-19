"""物联网平台（smartmom/iot）回归测试：不需要启动服务、不需要大模型，不连任何真实设备。

    python tests/iot_platform_check.py

测试自己在本机的非标准端口上起：MQTT broker（平台自带的 amqtt broker，127.0.0.1:18846）、OPC UA 服务器（14841）、Modbus TCP 服务器（15021）。
A 演示数据与实体：产品 / 设备 / 分组 / 固件 / 升级记录 / 场景联动 / 组态 / 视频；接口元数据；外部平台连接器仍在（FastBee 只作为连接器类型）
B 物模型：规整与校验、取值转换、JSON 导出 / 导入（替换 / 合并 / 新产品）、发布锁定、属性 → 采集点映射（猜测 / 自动）、按台账批量建设备
C 设备：编码校验、计数、采集点（IOT 数据源）、上报 → 影子 / 最新值 / 时序、期望值收敛、数据新鲜度（在线 / 离线 / 未激活）、事件、分组树、列表 / 详情
D 接入凭证：只存哈希、只返回一次、校验、轮换使旧密码失效、吊销；broker HTTP 认证 / ACL 钩子（EMQX 格式、status 模式、钩子令牌）
E 指令：两步确认（无确认 / 内容不符 → 428）、权限与授权（次数扣减）、只读 / 超范围拒绝、模拟器确认、超时、审计
F 真实协议写入（本机测试服务器）：OPC UA 写、Modbus 保持寄存器（float32 + 缩放）/ 线圈、MQTT 点位 /set + 回读确认；iot_live_write = 0 拒绝
G 本平台 MQTT 全流程（自带 broker）：设备认证、主题权限、属性上报、指令下发 → 设备 ack、遗嘱离线、OTA 通知 → 下载校验 → 进度 → 成功
H OTA（模拟器）：分组任务、进度、失败重试到上限、手动重试、取消、超时
I 场景联动：测点条件 → 指令（并恢复）、事件 → 报警 + 安灯 + 维修工单、离线 → 通知（上线恢复）、定时（时间点 / 间隔）、消息通道、保存校验、手动触发
J 组态：设备属性绑定的数值 / 曲线、热点、背景图、分享链接；设备实例监控 / 全场看板计入本平台设备
"""
import asyncio
import hashlib
import json
import os
import sys
import tempfile
import threading
import time
from datetime import timedelta

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix='hm_iot_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ['MOM_DEMO'] = '1'
os.environ['MOM_DEMO_LANG'] = 'zh'
os.environ['MOM_LANG'] = 'zh'
URL = 'sqlite:///' + os.path.join(TMP, 'mes.db').replace(os.sep, '/')
MQTT_PORT, OPC_PORT, MB_PORT, UNS_PORT = 18846, 14841, 15021, 18847

import sqlalchemy as sa  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from smartmom import db, seed  # noqa: E402

results = []


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, '' if cond else str(detail)[:400])


def raises(fn, code=400):
    try:
        fn()
    except HTTPException as ex:
        return ex.status_code == code, ex.detail
    return False, 'no error'


def section(t):
    print('=====', t)


def wait(fn, timeout=8.0, step=0.1):
    t = time.time()
    while time.time() - t < timeout:
        try:
            v = fn()
        except Exception:      # noqa: BLE001
            v = None
        if v:
            return v
        time.sleep(step)
    return None


db.init(URL)
from smartmom.app import build_app  # noqa: E402
APP = build_app()
seed.run()
from smartmom import crud  # noqa: E402
from smartmom.db import clock  # noqa: E402
from smartmom.schema import TABLES, spec_json  # noqa: E402
from smartmom.iot import api as A, commands as C, devices as D, linkage as L, model as M, mqtt as Q, ota as O, runtime as RT, sim as S  # noqa: E402
from smartmom.eam_ext import alarm as AL, iot as EIOT, scada as SC  # noqa: E402

with db.engine.begin() as c:
    ADMIN = {**db.get(c, 'sys_user', username='admin'), 'role_list': ['admin'], 'roles': 'admin'}
    MAINT = {**db.get(c, 'sys_user', username='maint'), 'role_list': ['maint'], 'roles': 'maint'}
    OPER = {**db.get(c, 'sys_user', username='operator'), 'role_list': ['operator'], 'roles': 'operator'}
    LEADER = {**db.get(c, 'sys_user', username='leader'), 'role_list': ['leader'], 'roles': 'leader'}


def get(entity, **kw):
    with db.engine.connect() as c:
        return db.get(c, entity, **kw)


def rows(entity, *conds, **kw):
    with db.engine.connect() as c:
        return db.rows(c, entity, *conds, **kw)


def new(entity, body, user=ADMIN):
    return crud.create(entity, body, user)['id']


def upd(entity, rid, body, user=ADMIN):
    return crud.update_(entity, rid, body, user)


def act(entity, rid, name, body=None, user=ADMIN):
    return crud.do_action(entity, rid, name, body or {}, user)


def step(n=1):
    for _ in range(n):
        RT._last.clear()
        RT.step(force=True)


def send(dev_id, kind, ident, params, user=ADMIN):
    """两步：预览拿确认令牌 → 下发。"""
    with db.engine.connect() as c:
        pv = C.prepare(c, user, get('thing_device', id=dev_id), kind, ident, params)
    return A.cmd_send({'device': dev_id, 'kind': kind, 'identifier': ident, 'params': params, 'confirm': pv['confirm']}, user)


def flush_ingest():
    from smartmom.ingest import ING
    from smartmom import ts
    D.flush_feed()
    ING.flush()
    ts.flush()


# ───────────────────────── A ─────────────────────────
section('A 演示数据与实体')
names = {e['name'] for e in spec_json()}
ok('实体都登记了（通用增删改查）', {'thing_product', 'thing_device', 'thing_group', 'thing_event', 'thing_cmd', 'thing_grant', 'thing_firmware', 'thing_ota',
                                 'thing_ota_item', 'thing_video'} <= names)
with db.engine.connect() as c:
    ok('迁移建了凭证表和场景联动字段', 'thing_cred' in sa.inspect(c).get_table_names()
       and {'trigger', 'thing_product', 'do_andon', 'channel'} <= {x['name'] for x in sa.inspect(c).get_columns('eval_rule')})
prods = {p['code']: p for p in rows('thing_product')}
ok('演示产品 4 个（采集点表 / 模拟器 / MQTT）', set(prods) == {'P-CNC', 'P-ENV', 'P-AIRC', 'P-GW'} and {p['protocol'] for p in prods.values()} == {'tags', 'sim', 'mqtt'},
   list(prods))
ok('物模型计数', prods['P-ENV']['props'] == 6 and prods['P-ENV']['services'] == 2 and prods['P-ENV']['events'] == 2, prods['P-ENV'])
devs = {d['code']: d for d in rows('thing_device')}
ok('演示设备：关联设备台账 / 分组', {'ENV-01', 'ENV-02', 'AIRC-01', 'GW-01'} <= set(devs) and devs['AIRC-01']['equipment'] and devs['ENV-01']['grp'], list(devs))
ok('演示固件已发布、有升级记录', len([f for f in rows('thing_firmware') if f['status'] == 'released']) == 3 and get('thing_ota', status='done') is not None)
lk = [r for r in rows('eval_rule') if r.get('linkage')]
ok('演示场景联动规则（测点 / 事件 / 离线 / 定时）', {r['trigger'] for r in lk} >= {'point', 'event', 'offline', 'schedule'} and all(r['status'] == 'active' for r in lk),
   [(r['code'], r['trigger']) for r in lk])
scr = get('scada_view', name='物联网平台演示大屏')
cv = (scr or {}).get('canvas') or {}
ok('演示组态大屏：背景图 + 热点 + 设备属性绑定', scr and str(cv.get('bgImage', '')).startswith('data:image/svg') and any(w['type'] == 'hotspot' for w in cv['widgets'])
   and any((w.get('props') or {}).get('device') for w in cv['widgets']))
ok('演示视频通道', len(rows('thing_video')) == 2)
ok('演示库不往真实协议写', get('setting', key='iot_live_write')['value'] == '0')
ok('外部平台连接器还在（FastBee 只作为连接器类型）', get('iot_platform', code='FBDEMO') is not None and A.external(ADMIN)['items'][0]['counts']['iot_device'] == 4)
ex = A.external(ADMIN)
ok('外部平台类型选项', 'fastbee' in ex['types'] and 'mock' in ex['types'], ex['types'])

# ───────────────────────── B ─────────────────────────
section('B 物模型')
tsl, errs = M.norm_tsl({'properties': [{'id': '1bad', 'type': 'float'}, {'id': 'a', 'type': 'float', 'min': 5, 'max': 1}, {'id': 'a', 'type': 'int'},
                                       {'id': 'e', 'type': 'enum'}, {'id': 's', 'type': 'string'}], 'events': [{'id': 'a'}]})
ok('标识符不合法 / 最小大于最大 / 重复 / 枚举没值都报出来', len(errs) >= 5 and [p['id'] for p in tsl['properties']] == ['a', 'e', 's'] and tsl['properties'][2]['type'] == 'text', errs)
p_t = {'id': 'x', 'name': 'X', 'type': 'float', 'min': 0, 'max': 10}
ok('取值转换：数字 / 范围 / 整数 / 布尔 / 枚举', M.coerce(p_t, '3.5') == 3.5 and M.coerce({'id': 'i', 'type': 'int'}, '4') == 4 and M.coerce({'id': 'b', 'type': 'bool'}, 'on') is True
   and M.coerce({'id': 'e', 'type': 'enum', 'enum': {'0': '停', '2': '加载'}}, '加载') == 2)
for bad in (lambda: M.coerce(p_t, 11), lambda: M.coerce({'id': 'i', 'type': 'int'}, 1.5), lambda: M.coerce({'id': 'e', 'type': 'enum', 'enum': {'0': 'a'}}, 9)):
    try:
        bad()
        ok('非法值被拒', False)
    except ValueError as e_:
        ok('非法值被拒：' + str(e_)[:30], True)
penv = prods['P-ENV']
r = A.product_export(penv['id'], ADMIN)
doc = json.loads(r.body)
ok('导出 JSON（带格式标记和产品信息）', doc['format'] == M.FORMAT and doc['product']['code'] == 'P-ENV' and len(doc['properties']) == 6, list(doc))
ok('已发布的产品不能改物模型', raises(lambda: A.product_tsl(penv['id'], {'tsl': doc}, ADMIN))[0])
act('thing_product', penv['id'], 'unpublish')
doc2 = {**doc, 'properties': doc['properties'] + [{'id': 'co2', 'name': 'CO₂', 'type': 'int', 'unit': 'ppm', 'min': 300, 'max': 5000}]}
res = A.product_import(penv['id'], {'doc': json.dumps(doc2), 'mode': 'merge'}, ADMIN)
ok('合并导入：新属性追加，版本号加一', len(res['tsl']['properties']) == 7 and get('thing_product', id=penv['id'])['tsl_version'] > penv['tsl_version'], res['msg'])
res = A.product_import(penv['id'], {'doc': doc, 'mode': 'replace'}, ADMIN)
ok('替换导入', len(res['tsl']['properties']) == 6)
ok('导入文件不是物模型 → 400', raises(lambda: A.product_import(penv['id'], {'doc': {'x': 1}}, ADMIN))[0])
res = A.product_import_new({'doc': {**doc, 'product': {**doc['product'], 'code': 'P-ENV2', 'name': '环境监测仪 二代'}}}, ADMIN)
ok('导入成新产品', get('thing_product', code='P-ENV2')['props'] == 6, res['msg'])
ok('编码已存在不能再导入', raises(lambda: A.product_import_new({'doc': doc}, ADMIN))[0])
act('thing_product', penv['id'], 'publish')
ok('发布 / 取消发布', get('thing_product', id=penv['id'])['status'] == 'published')
# 映射：新建一个采集点表产品，属性没填映射点位 → 按设备类型模板 / 台账点位猜
cnc_t = get('device_template', code='cnc')
pid = new('thing_product', {'code': 'P-CNC2', 'name': 'CNC 二代终端', 'protocol': 'tags', 'template': (cnc_t or {}).get('id')})
A.product_tsl(pid, {'tsl': {'properties': [{'id': 'spindle_temp', 'name': '主轴温度', 'type': 'float', 'role': 'temp'},
                                           {'id': 'spindle_vib', 'name': '主轴振动', 'type': 'float', 'role': 'vib'}]}}, ADMIN)
cnc2 = get('equipment', code='CNC2')
mp = A.product_mapping(pid, cnc2['id'], ADMIN)
ok('映射：按台账点位猜到对应采集点', any(x['id'] == 'spindle_temp' and x['suggest'] == 'Spindle/Temp' for x in mp['rows']), mp['rows'])
res = A.product_mapping_auto(pid, {'equipment': cnc2['id']}, ADMIN)
t2 = M.tsl_of(get('thing_product', id=pid))
ok('自动映射写回物模型', res['filled'] >= 2 and t2['properties'][0]['tag'] == 'Spindle/Temp', res)
res = A.devices_from_equipment(pid, {}, ADMIN)
ok('按设备类型批量建设备（台账里的加工中心）', len(res['made']) >= 3, res)
res2 = A.devices_from_equipment(pid, {}, ADMIN)
ok('再建一次全部跳过', not res2['made'] and len(res2['skipped']) == len(res['made']))

# ───────────────────────── C ─────────────────────────
section('C 设备与影子')
ok('设备编码不合法（主题用不了）→ 400', raises(lambda: new('thing_device', {'code': 'bad/code', 'name': 'x', 'product': penv['id']}))[0])
g_env = get('thing_group', code='G-ENV')
d3 = new('thing_device', {'code': 'ENV-03', 'name': '仓库环境监测仪', 'product': penv['id'], 'grp': g_env['id'], 'equipment': get('equipment', code='CNC1')['id']})
ok('新建设备：未激活、计数更新', get('thing_device', id=d3)['state'] == 'never' and get('thing_group', id=g_env['id'])['devices'] == 3
   and get('thing_product', id=penv['id'])['devices'] == 3)
ok('关联台账的模拟器设备：IOT 数据源下建了采集点', len(rows('tag_point', datasource=get('datasource', code='IOT')['id'], equipment=get('equipment', code='CNC1')['id'])) >= 5)
with db.engine.connect() as c:
    ok('分组树（全厂下有环境监测）', g_env['id'] in D.group_ids(c, get('thing_group', code='G-PLANT')['id']))
step()
d = get('thing_device', id=d3)
ok('模拟器上报 → 在线、影子有值', d['state'] == 'online' and isinstance(d['reported'].get('temp'), dict) and d['last_seen'] is not None, d['reported'])
flush_ingest()
with db.engine.connect() as c:
    tl = db.metadata.tables['tag_latest']
    lat = c.execute(sa.select(tl.c.key, tl.c.num).where(tl.c.key.like('IOT:CNC1/%'))).all()
ok('上报值进采集入库：最新值 + 时序键 IOT:<台账>/<属性>', any(k == 'IOT:CNC1/temp' for k, _ in lat), lat[:5])
# 调试上报 + 期望值收敛
r = A.device_debug(d3, {'props': {'temp': 31.5, 'nope': 1}}, ADMIN)
ok('调试上报：未知属性单独列出', r['accepted'] == 1 and r['unknown'] == ['nope'], r)
with db.engine.begin() as c:
    D.set_desired(c, get('thing_device', id=d3), 'fan_level', 2, 'admin')
A.device_debug(d3, {'props': {'fan_level': 2}}, ADMIN)
ok('上报值等于期望值 → 期望值清掉', 'fan_level' not in (get('thing_device', id=d3)['desired'] or {}))
# 新鲜度：上报时间推到很久以前 → 离线；停用 → 已停用
with db.engine.begin() as c:
    db.update(c, 'thing_device', d3, {'last_seen': clock.now() - timedelta(minutes=10)}, raw=True)
    st = D.refresh_states(c)
ok('超过离线判定时间 → 离线（记事件）', get('thing_device', id=d3)['state'] == 'offline' and st['offline'] >= 1
   and rows('thing_event', device=d3, identifier='$offline'))
upd('thing_device', d3, {'enabled': False})
ok('停用 → 已停用', get('thing_device', id=d3)['state'] == 'disabled')
upd('thing_device', d3, {'enabled': True})
with db.engine.begin() as c:
    eid = D.event(c, get('thing_device', id=d3), 'env_alarm', {'pm25': 140}, source='test')
ok('设备事件按物模型取名称 / 级别', get('thing_event', id=eid)['name'] == '环境超标' and get('thing_event', id=eid)['level'] == 'warn')
lst = A.device_list('', '', 0, g_env['id'], ADMIN)
ok('设备列表：按分组（含下级）筛、带预览值', {x['code'] for x in lst['items']} == {'ENV-01', 'ENV-02', 'ENV-03'} and lst['items'][0]['preview'], lst['counts'])
dd = A.device_get(d3, ADMIN)
ok('设备详情：影子行 / 事件 / 主题 / 时序键', len(dd['shadow']) == 6 and dd['events'] and dd['topics']['cmd'].endswith('ENV-03/cmd')
   and dd['shadow'][0]['ts_key'] == 'IOT:CNC1/temp', dd['shadow'][0])
cnc_dev = get('thing_device', code='CNC-T02')
with db.engine.begin() as c:
    D.refresh_tag_devices(c)
cnc_dev = get('thing_device', id=cnc_dev['id'])
ok('采集点表接入的设备：影子来自映射采集点的最新值', isinstance((cnc_dev['reported'] or {}).get('spindle_temp'), dict), cnc_dev['reported'])

# ───────────────────────── D ─────────────────────────
section('D 接入凭证与 broker 钩子')
gw = get('thing_device', code='GW-01')
ok('演示网关已有凭证（列表只显示“已设置”）', gw['cred'] and 'password' not in json.dumps(A.device_get(gw['id'], ADMIN)['cred']))
ok('模拟器设备不需要凭证', raises(lambda: A.device_cred(d3, ADMIN))[0])
res = A.device_cred(gw['id'], ADMIN)
pw1 = res['password']
from smartmom.schema_iot import T_  # noqa: E402
with db.engine.connect() as c:
    row = c.execute(sa.select(T_['thing_cred']).where(T_['thing_cred'].c.device == gw['id'])).mappings().first()
ok('只存 PBKDF2 哈希（库里没有明文）', row and pw1 not in json.dumps({k: str(v) for k, v in row.items()}) and row['algo'].startswith('pbkdf2_sha256$') and res['rotated'])
ok('校验：对的密码通过、错的不通过', D.cred_check('GW-01', pw1) and not D.cred_check('GW-01', pw1 + 'x') and not D.cred_check('NOPE', pw1))
pw2 = A.device_cred(gw['id'], ADMIN)['password']
ok('轮换后旧密码失效', not D.cred_check('GW-01', pw1) and D.cred_check('GW-01', pw2))
with db.engine.begin() as c:
    ok('审计记了生成 / 轮换', c.execute(sa.text("select count(*) from audit_log where action in ('iot_cred_rotate','iot_cred_create') and entity='thing_device'")).scalar() >= 2)
class _Resp:
    def __init__(self, status, body):
        self.status_code, self.content = status, body
        self.text = body.decode('utf-8', 'replace')

    def json(self):
        return json.loads(self.content or b'null')


class _Client:
    """最小的 ASGI 调用（离线测试不起服务；不触发启动事件）。"""

    def req(self, method, path, json_=None, data=None, content=None, headers=None):
        import urllib.parse
        h = dict(headers or {})
        body = b''
        if json_ is not None:
            body = json.dumps(json_).encode('utf-8')
            h.setdefault('Content-Type', 'application/json')
        elif data is not None:
            body = urllib.parse.urlencode(data).encode('utf-8')
            h.setdefault('Content-Type', 'application/x-www-form-urlencoded')
        elif content is not None:
            body = content
        u = urllib.parse.urlsplit(path)
        scope = {'type': 'http', 'http_version': '1.1', 'method': method, 'path': u.path, 'raw_path': u.path.encode(), 'query_string': u.query.encode(),
                 'headers': [(k.lower().encode(), str(v).encode()) for k, v in h.items()], 'scheme': 'http', 'server': ('testserver', 80),
                 'client': ('127.0.0.1', 50000), 'root_path': ''}
        msgs = [{'type': 'http.request', 'body': body, 'more_body': False}]
        res = {'status': 0, 'body': b''}

        async def receive():
            return msgs.pop(0) if msgs else {'type': 'http.disconnect'}

        async def send_(m):
            if m['type'] == 'http.response.start':
                res['status'] = m['status']
            elif m['type'] == 'http.response.body':
                res['body'] += m.get('body', b'')
        asyncio.run(APP(scope, receive, send_))
        return _Resp(res['status'], res['body'])

    def post(self, path, json=None, data=None, content=None, headers=None):
        return self.req('POST', path, json, data, content, headers)

    def get(self, path, headers=None):
        return self.req('GET', path, headers=headers)


TC = _Client()
r = TC.post('/api/iot/mqtt/auth', json={'username': 'GW-01', 'password': pw2, 'clientid': 'x'})
r2 = TC.post('/api/iot/mqtt/auth', json={'username': 'GW-01', 'password': 'bad'})
ok('HTTP 认证钩子（EMQX 格式）', r.json() == {'result': 'allow'} and r2.json() == {'result': 'deny'}, (r.text, r2.text))
r3 = TC.post('/api/iot/mqtt/auth?mode=status', data={'username': 'GW-01', 'password': 'bad'})
ok('status 模式（mosquitto-go-auth）：拒绝 = 403', r3.status_code == 403, r3.status_code)
ok('ACL：只能发自己的上行、只能订阅自己的下行', Q.acl_ok('GW-01', 'mom/GW-01/props', 'publish') and not Q.acl_ok('GW-01', 'mom/ENV-01/props', 'publish')
   and not Q.acl_ok('GW-01', 'mom/GW-01/cmd', 'publish') and Q.acl_ok('GW-01', 'mom/GW-01/#', 'subscribe') and not Q.acl_ok('GW-01', 'mom/+/cmd', 'subscribe'))
r4 = TC.post('/api/iot/mqtt/acl', json={'username': 'GW-01', 'topic': 'mom/ENV-01/props', 'action': 'publish'})
ok('HTTP ACL 钩子', r4.json() == {'result': 'deny'}, r4.text)
with db.engine.begin() as c:
    db.set_setting(c, 'iot_hook_token', 'hook-secret')
r5 = TC.post('/api/iot/mqtt/auth', json={'username': 'GW-01', 'password': pw2})
r6 = TC.post('/api/iot/mqtt/auth', json={'username': 'GW-01', 'password': pw2}, headers={'X-IoT-Hook-Token': 'hook-secret'})
ok('设置钩子令牌后，不带令牌 401、带了才行', r5.status_code == 401 and r6.json() == {'result': 'allow'}, (r5.status_code, r6.text))
with db.engine.begin() as c:
    db.set_setting(c, 'iot_hook_token', '')
acc = A.access_get(type('R', (), {'base_url': 'http://x/'})(), ADMIN)
ok('接入设置：主题说明 / 钩子地址', acc['topics']['up']['props'] == 'mom/<device>/props' and acc['hooks']['auth'].endswith('/api/iot/mqtt/auth'))
ok('端口不能用保护端口', raises(lambda: A.access_put({'iot_broker_port': '8900'}, ADMIN))[0])

# ───────────────────────── E ─────────────────────────
section('E 指令下发')
env1 = get('thing_device', code='ENV-01')
ok('没有确认令牌 → 428', raises(lambda: A.cmd_send({'device': env1['id'], 'kind': 'set', 'identifier': 'fan', 'params': {'value': True}}, ADMIN), 428)[0])
with db.engine.connect() as c:
    pv = C.prepare(c, ADMIN, env1, 'set', 'fan', {'value': True})
ok('预览：内容 / 通道 / 当前值', pv['summary'] == '排风扇 = 开' and pv['channel'] == 'sim' and pv['via'] == 'perm', pv)
ok('确认的内容和下发的不一致 → 428', raises(lambda: A.cmd_send({'device': env1['id'], 'kind': 'set', 'identifier': 'fan', 'params': {'value': False},
                                                              'confirm': pv['confirm']}, ADMIN), 428)[0])
r = send(env1['id'], 'set', 'fan', {'value': True})
code1 = r['cmd']['code']
ok('下发到模拟器：已下发 + 期望值', r['cmd']['status'] == 'sent' and get('thing_device', id=env1['id'])['desired']['fan']['v'] is True, r)
step()
ok('模拟器确认 → 已确认，上报值变成写入的值', get('thing_cmd', code=code1)['status'] == 'acked' and get('thing_device', id=env1['id'])['reported']['fan']['v'] is True
   and 'fan' not in (get('thing_device', id=env1['id'])['desired'] or {}))
ok('确认令牌只能用一次', raises(lambda: A.cmd_send({'device': env1['id'], 'kind': 'set', 'identifier': 'fan', 'params': {'value': True}, 'confirm': pv['confirm']}, ADMIN), 428)[0])
ok('只读属性不能写', raises(lambda: send(env1['id'], 'set', 'temp', {'value': 20}))[0])
ok('超范围 / 枚举外的值被拒', raises(lambda: send(env1['id'], 'set', 'fan_level', {'value': 9}))[0])
r = send(env1['id'], 'invoke', 'calibrate', {'sensor': 'pm25'})
step()
cm = get('thing_cmd', code=r['cmd']['code'])
ok('调用服务（必填参数）→ 模拟器回结果', cm['status'] == 'acked' and cm['result']['result'] == 'ok' and cm['summary'].startswith('零点校准'), cm)
ok('服务必填参数没填 → 400', raises(lambda: send(env1['id'], 'invoke', 'calibrate', {}))[0])
with db.engine.connect() as c:
    ok('操作工没有权限 → 403', raises(lambda: C.prepare(c, OPER, env1, 'set', 'fan', {'value': False}), 403)[0])
    gr = get('thing_grant', identifier='fan')
    left0 = gr['times_left']
    pvl = C.prepare(c, LEADER, env1, 'set', 'fan', {'value': False})
ok('班组长靠指令授权能下发', pvl['via'] == 'grant')
ok('设备详情：有授权的人能看到下发按钮', A.device_get(env1['id'], LEADER)['can_command'] and not A.device_get(env1['id'], OPER)['can_command'])
A.cmd_send({'device': env1['id'], 'kind': 'set', 'identifier': 'fan', 'params': {'value': False}, 'confirm': pvl['confirm']}, LEADER)
ok('用一次授权扣一次次数', get('thing_grant', id=gr['id'])['times_left'] == left0 - 1)
with db.engine.connect() as c:
    ok('授权只管 fan，别的指令不行', raises(lambda: C.prepare(c, LEADER, env1, 'set', 'fan_level', {'value': 1}), 403)[0])
# 超时：模拟器那边吞掉指令（清队列）→ 超时
r = send(env1['id'], 'set', 'fan_level', {'value': 3})
S._q.clear()
with db.engine.begin() as c:
    n_to = C.check_timeouts(c, C.wall() + timedelta(seconds=120))
ok('没确认的指令超时', get('thing_cmd', code=r['cmd']['code'])['status'] == 'timeout' and n_to >= 1)
_late = get('thing_cmd', code=r['cmd']['code'])
with db.engine.begin() as _c2:
    _hit = C.on_ack(_c2, get('thing_device', id=_late['device']), _late['code'], ok=True, output={'v': 1})
_late = get('thing_cmd', code=r['cmd']['code'])
ok('超时后才到的确认：状态仍是“超时”，回复只记在结果里', _hit and _late['status'] == 'timeout' and (_late['result'] or {}).get('late_reply', {}).get('ok') is True,
   (_late['status'], _late['result']))
with db.engine.connect() as c:
    n_aud = c.execute(sa.text("select count(*) from audit_log where action='iot_command'")).scalar()
ok('每条指令都有审计', n_aud >= 4, n_aud)
cl = A.cmd_list(env1['id'], '', 50, ADMIN)
ok('指令记录列表', len(cl['items']) >= 4 and 'acked' in cl['counts'])

# ───────────────────────── F ─────────────────────────
section('F 真实协议写入（本机测试服务器）')
OPC = {'val': None}


def opc_server():
    from asyncua import Server, ua

    async def main():
        srv = Server()
        await srv.init()
        srv.set_endpoint(f'opc.tcp://127.0.0.1:{OPC_PORT}/iot-test/')
        idx = await srv.register_namespace('urn:smartmom:iot-test')
        obj = await srv.nodes.objects.add_object(idx, 'Press')
        var = await obj.add_variable(idx, 'Setpoint', 1.5, ua.VariantType.Double)
        await var.set_writable()
        OPC['node'] = var.nodeid.to_string()
        OPC['var'] = var
        async with srv:
            OPC['up'] = True
            while True:
                OPC['val'] = await var.read_value()
                await asyncio.sleep(0.1)
    asyncio.run(main())


threading.Thread(target=opc_server, daemon=True).start()
MB = {}


def mb_server():
    from pymodbus.datastore import ModbusSequentialDataBlock, ModbusServerContext, ModbusSlaveContext
    from pymodbus.server import StartTcpServer
    store = ModbusSlaveContext(hr=ModbusSequentialDataBlock(0, [0] * 100), co=ModbusSequentialDataBlock(0, [0] * 100),
                               di=ModbusSequentialDataBlock(0, [0] * 100), ir=ModbusSequentialDataBlock(0, [0] * 100))
    MB['ctx'] = ModbusServerContext(slaves={1: store}, single=False)
    StartTcpServer(context=MB['ctx'], address=('127.0.0.1', MB_PORT))


threading.Thread(target=mb_server, daemon=True).start()
ok('OPC UA 测试服务器起来了', wait(lambda: OPC.get('up'), 20), OPC)
# 采集点表产品：可写属性映射到 OPC UA / Modbus / MQTT 点
eq_w = get('equipment', code='CNC3')
ds_o = new('datasource', {'code': 'T-OPC', 'name': 'test opc', 'protocol': 'opcua', 'endpoint': f'opc.tcp://127.0.0.1:{OPC_PORT}/iot-test/', 'enabled': False})
ds_m = new('datasource', {'code': 'T-MB', 'name': 'test modbus', 'protocol': 'modbus', 'endpoint': f'127.0.0.1:{MB_PORT}', 'enabled': False})
ds_q = new('datasource', {'code': 'T-UNS', 'name': 'test uns', 'protocol': 'mqtt', 'endpoint': f'mqtt://127.0.0.1:{UNS_PORT}', 'prefix': 'uns/', 'enabled': False})
with db.engine.begin() as c:
    db.insert(c, 'tag_point', {'equipment': eq_w['id'], 'datasource': ds_o, 'name': 'Press/Setpoint', 'address': OPC['node'], 'dtype': 'float', 'rw': 'RW', 'enabled': True}, raw=True)
    db.insert(c, 'tag_point', {'equipment': eq_w['id'], 'datasource': ds_m, 'name': 'Press/Speed', 'address': '1:hr:10', 'dtype': 'float', 'rw': 'RW', 'scale': 0.1,
                               'encoding': 'float32 CDAB', 'enabled': True}, raw=True)
    db.insert(c, 'tag_point', {'equipment': eq_w['id'], 'datasource': ds_m, 'name': 'Press/Pump', 'address': '1:coil:3', 'dtype': 'bool', 'rw': 'RW', 'enabled': True}, raw=True)
    db.insert(c, 'tag_point', {'equipment': eq_w['id'], 'datasource': ds_m, 'name': 'Press/Count', 'address': '1:ir:4', 'dtype': 'int', 'enabled': True}, raw=True)
    db.insert(c, 'tag_point', {'equipment': eq_w['id'], 'datasource': ds_q, 'name': 'Press/Mode', 'address': 'uns/line1/press/mode', 'dtype': 'int', 'rw': 'RW', 'enabled': True},
              raw=True)
pw_ = new('thing_product', {'code': 'P-PRESS', 'name': '压机控制器（测试）', 'protocol': 'tags'})
A.product_tsl(pw_, {'tsl': {'properties': [
    {'id': 'setpoint', 'name': '压力设定', 'type': 'float', 'min': 0, 'max': 10, 'access': 'rw', 'tag': 'Press/Setpoint'},
    {'id': 'speed', 'name': '速度', 'type': 'float', 'min': 0, 'max': 500, 'access': 'rw', 'tag': 'Press/Speed'},
    {'id': 'pump', 'name': '油泵', 'type': 'bool', 'access': 'rw', 'tag': 'Press/Pump'},
    {'id': 'count', 'name': '计数', 'type': 'int', 'access': 'rw', 'tag': 'Press/Count'},
    {'id': 'mode', 'name': '模式', 'type': 'int', 'access': 'rw', 'tag': 'Press/Mode'}],
    'services': [{'id': 'pump_on', 'name': '开油泵', 'tag': 'Press/Pump', 'value': True}]}}, ADMIN)
dpw = new('thing_device', {'code': 'PRESS-01', 'name': '压机 1', 'product': pw_, 'equipment': eq_w['id']})
with db.engine.connect() as c:
    ok('演示库开关：iot_live_write = 0 时预览就拒绝', raises(lambda: C.prepare(c, ADMIN, get('thing_device', id=dpw), 'set', 'setpoint', {'value': 2}))[0])
with db.engine.begin() as c:
    db.set_setting(c, 'iot_live_write', '1')
r = send(dpw, 'set', 'setpoint', {'value': 7.25})
ok('OPC UA 写：按节点数据类型写，写成功即确认', r['cmd']['status'] == 'acked' and r['cmd']['channel'] == 'opcua' and wait(lambda: OPC['val'] == 7.25, 5), (r['cmd'], OPC['val']))
ok('Modbus 服务器起来了', wait(lambda: MB.get('ctx'), 10))
time.sleep(0.5)
r = send(dpw, 'set', 'speed', {'value': 123.4})
import struct  # noqa: E402
regs = MB['ctx'][1].getValues(3, 10, 2)
raw = struct.unpack('>f', struct.pack('>HH', regs[1], regs[0]))[0]
ok('Modbus 保持寄存器：float32 CDAB，按缩放反算原始值', r['cmd']['status'] == 'acked' and abs(raw - 1234.0) < 0.01, (r['cmd'], regs, raw))
r = send(dpw, 'invoke', 'pump_on', {})
ok('服务映射到线圈：写 1', r['cmd']['status'] == 'acked' and MB['ctx'][1].getValues(1, 3, 1)[0] in (1, True), (r['cmd'], MB['ctx'][1].getValues(1, 3, 1)))
ok('输入寄存器是只读的 → 400', raises(lambda: send(dpw, 'set', 'count', {'value': 5}))[0])
ok('编码互逆', C.encode_regs(-2, 'int16') == [65534] and C.encode_regs(1.0, 'float32') == [16256, 0] and C.encode_regs(1.0, 'float32 CDAB') == [0, 16256])
OPC_DOWN = {'p': OPC_PORT}

# ───────────────────────── G ─────────────────────────
section('G 本平台 MQTT（自带 broker）')
with db.engine.begin() as c:
    db.set_setting(c, 'iot_broker_port', str(MQTT_PORT))
    db.set_setting(c, 'iot_broker_bind', '127.0.0.1')
Q._cfg['at'] = 0
Q.LINK.start_thread()
ok('自带 broker + 平台连接', wait(lambda: Q.LINK.connected, 15), Q.LINK.info())


class Dev:
    """测试设备：独立线程里的 amqtt 客户端。"""

    def __init__(self, user, pw, subs=()):
        self.msgs, self.err, self.ok = [], None, False
        self.loop = asyncio.new_event_loop()
        self.user, self.pw, self.subs = user, pw, subs
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        try:
            asyncio.run_coroutine_threadsafe(self._connect(), self.loop).result(10)
            self.ok = True
        except Exception as ex:      # noqa: BLE001
            self.err = ex

    async def _connect(self):
        from amqtt.client import MQTTClient
        self.cli = MQTTClient(client_id=f'{self.user}-t', config={'auto_reconnect': False})
        await self.cli.connect(f'mqtt://{self.user}:{self.pw}@127.0.0.1:{MQTT_PORT}/')
        if self.subs:
            await self.cli.subscribe([(s_, 1) for s_ in self.subs])
            asyncio.ensure_future(self._recv())

    async def _recv(self):
        while True:
            m = await self.cli.deliver_message()
            if m is None:
                return
            self.msgs.append((m.topic, json.loads(bytes(m.data).decode('utf-8'))))

    def pub(self, t, payload):
        asyncio.run_coroutine_threadsafe(self.cli.publish(t, json.dumps(payload).encode('utf-8'), qos=1), self.loop).result(5)

    def close(self):
        try:
            asyncio.run_coroutine_threadsafe(self.cli.disconnect(), self.loop).result(5)
        except Exception:      # noqa: BLE001
            pass


bad = Dev('GW-01', 'wrong-password')
ok('错的密码连不上', not bad.ok, bad.err)
dv = Dev('GW-01', pw2, subs=['mom/GW-01/cmd', 'mom/GW-01/ota'])
ok('设备用凭证连上', dv.ok, dv.err)
with db.engine.connect() as c:
    cr = c.execute(sa.select(T_['thing_cred']).where(T_['thing_cred'].c.username == 'GW-01')).mappings().first()
ok('凭证记了最近认证', cr and cr['last_auth_ok'] and cr['last_auth_at'])
dv.pub('mom/GW-01/props', {'cpu': 37.5, 'mem': 41, 'uptime': 3600, 'children': 3})
ok('属性上报 → 影子 + 在线', wait(lambda: (get('thing_device', code='GW-01')['reported'] or {}).get('cpu', {}).get('v') == 37.5), get('thing_device', code='GW-01')['reported'])
ok('网关在线', get('thing_device', code='GW-01')['state'] == 'online')
dv.pub('mom/ENV-01/props', {'temp': 99})
time.sleep(1)
ok('发别的设备的主题被 broker 拒绝（影子不变）', (get('thing_device', code='ENV-01')['reported'] or {}).get('temp', {}).get('v') != 99)
gwd = get('thing_device', code='GW-01')
r = send(gwd['id'], 'invoke', 'sync_time', {})
ok('指令发到设备的 cmd 主题', wait(lambda: any(t_ == 'mom/GW-01/cmd' and m_['id'] == r['cmd']['code'] for t_, m_ in dv.msgs)), dv.msgs)
ok('下发后状态“已下发”', get('thing_cmd', code=r['cmd']['code'])['status'] == 'sent')
dv.pub('mom/GW-01/ack', {'id': r['cmd']['code'], 'code': 0, 'output': {'time': 'ok'}})
ok('设备 ack → 已确认（带回复）', wait(lambda: get('thing_cmd', code=r['cmd']['code'])['status'] == 'acked') and get('thing_cmd', code=r['cmd']['code'])['result'] == {'time': 'ok'})
r = send(gwd['id'], 'invoke', 'reboot', {})
wait(lambda: any(m_['id'] == r['cmd']['code'] for _, m_ in dv.msgs))
dv.pub('mom/GW-01/ack', {'id': r['cmd']['code'], 'code': 1, 'msg': 'busy'})
ok('设备回失败 → 失败（带原因）', wait(lambda: get('thing_cmd', code=r['cmd']['code'])['status'] == 'failed') and get('thing_cmd', code=r['cmd']['code'])['error'] == 'busy')
dv.pub('mom/GW-01/event', {'id': 'child_lost', 'params': {'child': 'PLC-3'}})
ok('事件上报', wait(lambda: rows('thing_event', device=gwd['id'], identifier='child_lost')))
# OTA over MQTT
fw_id = new('thing_firmware', {'name': '网关固件 1.1.0', 'product': prods['P-GW']['id'], 'version': '1.1.0'})
TOK = TC.post('/api/login', json={'username': 'admin', 'password': 'honey123'}).json()['token']
HDR = {'Authorization': 'Bearer ' + TOK}
blob = os.urandom(5000)
r = TC.post(f'/api/iot/firmware/{fw_id}/file?filename=gw-1.1.0.bin', content=blob, headers={**HDR, 'Content-Type': 'application/octet-stream'})
fw = get('thing_firmware', id=fw_id)
ok('上传固件：算 SHA-256 和大小', r.status_code == 200 and fw['sha256'] == hashlib.sha256(blob).hexdigest() and fw['size'] == 5000, r.text)
tid = new('thing_ota', {'name': '网关升级', 'firmware': fw_id, 'scope': 'devices', 'devices': [gwd['id']]})
ok('固件没发布不能开始', raises(lambda: A.ota_act(tid, 'start', {}, ADMIN))[0])
act('thing_firmware', fw_id, 'release')
res = A.ota_act(tid, 'start', {}, ADMIN)
note = wait(lambda: next((m_ for t_, m_ in dv.msgs if t_ == 'mom/GW-01/ota'), None))
ok('开始任务 → 在线设备马上收到升级通知（版本 / 地址 / 校验和）', res['notified'] == 1 and note and note['version'] == '1.1.0' and note['sha256'] == fw['sha256'], (res, note))
dl = TC.get('/api/iot/ota/dl/' + note['task'])
ok('设备凭令牌下载（不用登录），校验和对得上', dl.status_code == 200 and hashlib.sha256(dl.content).hexdigest() == note['sha256'], dl.status_code)
ok('乱写的令牌下载不了', TC.get('/api/iot/ota/dl/' + 'x' * 24).status_code == 404)
dv.pub('mom/GW-01/ota/progress', {'task': note['task'], 'state': 'installing', 'progress': 70})
ok('进度上报', wait(lambda: get('thing_ota_item', task=tid)['progress'] == 70))
dv.pub('mom/GW-01/ota/progress', {'task': note['task'], 'state': 'success', 'progress': 100, 'version': '1.1.0'})
ok('升级成功：设备固件版本更新、任务完成', wait(lambda: get('thing_ota', id=tid)['status'] == 'done') and get('thing_device', id=gwd['id'])['fw_version'] == '1.1.0'
   and get('thing_ota', id=tid)['ok'] == 1)
ok('升级结束后下载令牌失效', TC.get('/api/iot/ota/dl/' + note['task']).status_code == 404)
dv.pub('mom/GW-01/status', 'offline')
ok('状态消息 offline → 马上离线', wait(lambda: get('thing_device', id=gwd['id'])['state'] == 'offline'))
# UNS /set 写入 + 回读确认：MQTT（UNS）数据源连另一个允许匿名的测试 broker（相当于现场的 UNS broker）
UNS = {}


def uns_broker():
    from amqtt.broker import Broker

    async def main():
        b = Broker({'listeners': {'default': {'type': 'tcp', 'bind': f'127.0.0.1:{UNS_PORT}'}},
                    'plugins': {'amqtt.plugins.authentication.AnonymousAuthPlugin': {'allow_anonymous': True}}})
        await b.start()
        UNS['up'] = True
        while True:
            await asyncio.sleep(3600)
    asyncio.run(main())


threading.Thread(target=uns_broker, daemon=True).start()
wait(lambda: UNS.get('up'), 10)


class Anon(Dev):
    async def _connect(self):
        from amqtt.client import MQTTClient
        self.cli = MQTTClient(client_id='uns-watch', config={'auto_reconnect': False})
        await self.cli.connect(f'mqtt://127.0.0.1:{UNS_PORT}/')
        await self.cli.subscribe([('uns/#', 1)])
        asyncio.ensure_future(self._recv())


watch = Anon('', '')
r = send(dpw, 'set', 'mode', {'value': 2})
ok('MQTT 点位：发到 <主题>/set {"value"}，状态“已下发”', r['cmd']['channel'] == 'uns' and r['cmd']['status'] == 'sent'
   and wait(lambda: any(t_ == 'uns/line1/press/mode/set' and m_['value'] == 2 for t_, m_ in watch.msgs)), (r['cmd'], watch.msgs))
with db.engine.begin() as c:
    tl = db.metadata.tables['tag_latest']
    c.execute(tl.insert().values(key='T-UNS:CNC3/Press/Mode', equipment=eq_w['id'], name='Press/Mode', value='2', num=2.0, ts=clock.now()))
    D.refresh_tag_devices(c)
ok('回读到目标值 → 已确认', get('thing_cmd', code=r['cmd']['code'])['status'] == 'acked', get('thing_cmd', code=r['cmd']['code']))
dv.close()
watch.close()

# ───────────────────────── H ─────────────────────────
section('H OTA（模拟器）')
step()
penv_fw = get('thing_firmware', version='2.1.0')
tid2 = new('thing_ota', {'name': '环境监测仪升级 2.1.0', 'firmware': penv_fw['id'], 'scope': 'group', 'grp': g_env['id'], 'max_retry': 1})
res = A.ota_act(tid2, 'start', {}, ADMIN)
ok('按分组开始（3 台）', res['devices'] == 3 and res['notified'] == 3, res)
ok('同一台设备不能同时有两个升级', raises(lambda: A.ota_act(new('thing_ota', {'name': 'dup', 'firmware': penv_fw['id'], 'scope': 'group', 'grp': g_env['id']}), 'start', {}, ADMIN))[0])
step(5)
t2 = get('thing_ota', id=tid2)
ok('模拟器进度走完 → 全部成功、版本更新', t2['status'] == 'done' and t2['ok'] == 3 and get('thing_device', code='ENV-02')['fw_version'] == '2.1.0', t2)
fwb = new('thing_firmware', {'name': '坏固件', 'product': penv['id'], 'version': '2.2.0-bad'})
with db.engine.begin() as c:
    O.save_file(c, get('thing_firmware', id=fwb), 'bad.bin', b'BAD' * 100)
act('thing_firmware', fwb, 'release')
tid3 = new('thing_ota', {'name': '坏固件', 'firmware': fwb, 'scope': 'devices', 'devices': [env1['id']], 'max_retry': 1})
A.ota_act(tid3, 'start', {}, ADMIN)
step(4)
it3 = get('thing_ota_item', task=tid3)
ok('失败后自动重试一次（尝试 2 次）', it3['attempts'] == 2 and it3['state'] in ('notified', 'downloading', 'installing', 'failed'), it3)
step(4)
it3 = get('thing_ota_item', task=tid3)
ok('重试用完 → 失败、任务结束', it3['state'] == 'failed' and get('thing_ota', id=tid3)['status'] == 'done' and get('thing_ota', id=tid3)['failed'] == 1, it3)
res = A.ota_act(tid3, 'retry', {}, ADMIN)
ok('手动重试：回到升级中', get('thing_ota', id=tid3)['status'] == 'running' and get('thing_ota_item', task=tid3)['state'] in ('pending', 'notified'), res)
res = A.ota_act(tid3, 'cancel', {}, ADMIN)
ok('取消：明细已取消、任务已取消', get('thing_ota', id=tid3)['status'] == 'cancelled' and get('thing_ota_item', task=tid3)['state'] == 'cancelled')
ok('已经是目标版本的设备不能再升级', raises(lambda: A.ota_act(new('thing_ota', {'name': 'same', 'firmware': fw_id, 'scope': 'devices', 'devices': [gwd['id']]}),
                                               'start', {}, ADMIN))[0])
tid4 = new('thing_ota', {'name': '超时', 'firmware': fw_id, 'scope': 'devices', 'devices': [gwd['id']], 'timeout_min': 1, 'max_retry': 0})
with db.engine.begin() as c:
    db.update(c, 'thing_device', gwd['id'], {'state': 'online', 'last_seen': clock.now(), 'fw_version': '1.0.4'}, raw=True)
A.ota_act(tid4, 'start', {}, ADMIN)
with db.engine.begin() as c:
    O.check_timeouts(c, O.wall() + timedelta(minutes=5))
ok('没有进展超时 → 超时、任务结束', get('thing_ota_item', task=tid4)['state'] == 'timeout' and get('thing_ota', id=tid4)['status'] == 'done')
ok('OTA 列表 / 详情（不带下载令牌）', A.ota_list(ADMIN)['tasks'] and 'token' not in A.ota_get(tid2, ADMIN)['items'][0])

# ───────────────────────── I ─────────────────────────
section('I 场景联动（评估规则扩展）')
ok('保存校验：测点条件要有条件', raises(lambda: A.linkage_create({'name': 'x', 'trigger': 'point', 'thing_product': penv['id']}, ADMIN))[0])
ok('保存校验：事件触发要选物联网对象', raises(lambda: A.linkage_create({'name': 'x', 'trigger': 'event'}, ADMIN))[0])
ok('保存校验：指令要是目标产品的属性 / 服务', raises(lambda: A.linkage_create({'name': 'x', 'trigger': 'event', 'thing_product': penv['id'], 'cmd_ident': 'nope'}, ADMIN))[0])
for r_ in rows('eval_rule'):
    if r_.get('linkage') and r_['status'] == 'active':
        act('eval_rule', r_['id'], 'disable')
# 测点条件 → 指令；条件不满足 → 恢复
res = A.linkage_create({'name': '测试：温度高开风扇', 'trigger': 'point', 'thing_device': d3, 'level': 'warn', 'action': 'alarm', 'cooldown_min': 0,
                        'cmd_ident': 'fan', 'cmd_value': 'true', 'conds': [{'point': 'temp', 'op': 'gt', 'v1': 40}]}, ADMIN)
rid = res['id']
act('eval_rule', rid, 'activate')
ok('规则对象 = 物联网设备：影响 1 台', get('eval_rule', id=rid)['affected'] == 1, get('eval_rule', id=rid))
A.device_debug(d3, {'props': {'temp': 44, 'fan': False}}, ADMIN)
st = AL.run_once()
f = get('rule_fire', rule=rid)
ok('条件满足 → 触发（报警 + 指令）', f and f['thing_device'] == d3 and f['alarm'] and f['command'], (st, f))
step()
ok('联动指令被模拟器确认，排风扇开了', get('thing_cmd', id=f['command'])['status'] == 'acked' and get('thing_cmd', id=f['command'])['source'] == 'rule'
   and get('thing_device', id=d3)['reported']['fan']['v'] is True)
A.device_debug(d3, {'props': {'temp': 25}}, ADMIN)
AL.run_once()
ok('条件不再满足 → 恢复（报警结束）', get('rule_fire', id=f['id'])['cleared_at'] and get('alarm', id=f['alarm'])['end'])
ok('试算（规则对象是物联网设备）', len(act('eval_rule', rid, 'test')['rows']) == 1)
# 事件 → 报警 + 安灯 + 维修工单
airc = get('thing_device', code='AIRC-01')
ev_rule = next(r_ for r_ in rows('eval_rule') if r_.get('trigger') == 'event')
act('eval_rule', ev_rule['id'], 'activate')
n_andon, n_ro = len(rows('andon')), len(rows('repair_order'))
A.device_debug(airc['id'], {'event': 'overheat', 'data': {'discharge_temp': 108}}, ADMIN)
f = rows('rule_fire', rule=ev_rule['id'])[-1:]
f = f[0] if f else {}
ok('事件触发：报警 + 安灯 + 维修工单（关联设备台账）', f.get('alarm') and f.get('andon') and f.get('repair_order') and len(rows('andon')) == n_andon + 1
   and len(rows('repair_order')) == n_ro + 1 and get('repair_order', id=f['repair_order'])['equipment'] == airc['equipment'], f)
ok('事件触发是一次性的（触发记录马上恢复，报警留给人确认）', f.get('cleared_at') and not get('alarm', id=f['alarm'])['end'])
A.device_debug(airc['id'], {'event': 'overheat'}, ADMIN)
ok('冷却时间内不重复触发', len(rows('rule_fire', rule=ev_rule['id'])) == 1)
A.device_debug(airc['id'], {'event': 'maint_due'}, ADMIN)
ok('别的事件不触发', len(rows('rule_fire', rule=ev_rule['id'])) == 1)
# 离线 → 通知（消息通道）；上线 → 恢复
ch = new('msg_channel', {'code': 'IOT-TEST', 'name': '测试通道', 'ctype': 'inbox', 'status': 'active'})
res = A.linkage_create({'name': '测试：离线通知', 'trigger': 'offline', 'thing_device': d3, 'level': 'warn', 'action': 'notify', 'channel': ch, 'cooldown_min': 0}, ADMIN)
act('eval_rule', res['id'], 'activate')
n_notice = len(rows('notice'))
with db.engine.begin() as c:
    db.update(c, 'thing_device', d3, {'last_seen': clock.now() - timedelta(minutes=10)}, raw=True)
    D.refresh_states(c)
fo = get('rule_fire', rule=res['id'])
ok('离线触发：通知 + 消息通道', fo and not fo['cleared_at'] and len(rows('notice')) >= n_notice + 2, (fo, len(rows('notice')) - n_notice))
A.device_debug(d3, {'props': {'temp': 25}}, ADMIN)
ok('设备回来 → 离线触发记录恢复', get('rule_fire', id=fo['id'])['cleared_at'] is not None)
# 定时
from datetime import datetime  # noqa: E402
sc_rule = next(r_ for r_ in rows('eval_rule') if r_.get('trigger') == 'schedule')
act('eval_rule', sc_rule['id'], 'activate')
t8 = datetime(2026, 12, 2, 8, 3)        # 周三 08:03
ok('定时：过点 10 分钟内该触发、星期限制', L.due(get('eval_rule', id=sc_rule['id']), t8) and not L.due({**sc_rule, 'weekdays': '6-7'}, t8)
   and not L.due(sc_rule, datetime(2026, 12, 2, 8, 30)))
with db.engine.begin() as c:
    n1 = L.check_schedules(c, t8)
    n2 = L.check_schedules(c, t8 + timedelta(minutes=2))
cmds = rows('thing_cmd', rule=sc_rule['id'])
ok('定时触发一次（同一个时间点不重复）→ 给产品下的设备下发服务', n1 == 1 and n2 == 0 and cmds and cmds[0]['identifier'] == 'load_unload' and cmds[0]['params'] == {'mode': 2},
   (n1, n2, cmds))
ok('间隔触发', L.due({'every_min': 5, 'last_sched': t8}, t8 + timedelta(minutes=5)) and not L.due({'every_min': 5, 'last_sched': t8}, t8 + timedelta(minutes=3)))
res = A.linkage_run(res['id'], {'device': d3}, ADMIN)
ok('手动触发一次', res['fired'], res)
ll = A.linkage_list(ADMIN)
ok('场景联动列表（带条件、触发记录、消息通道）', len(ll['items']) >= 7 and ll['fires'] and any(x['code'] == 'IOT-TEST' for x in ll['channels']))

# ───────────────────────── J ─────────────────────────
section('J 组态 / 设备监控')
step()
scr = get('scada_view', name='物联网平台演示大屏')
with db.engine.connect() as c:
    vd = SC.view_data(c, scr)
e1 = get('thing_device', code='ENV-01')['id']
ok('组态：设备属性绑定的数值', vd['values'].get(f'dev:{e1}|pm25', {}).get('value') is not None, list(vd['values'])[:6])
flush_ingest()
step()
flush_ingest()
with db.engine.connect() as c:
    vd = SC.view_data(c, scr)
ok('组态：设备属性曲线（时序）', 'c_pm' in vd['series'], list(vd['series']))
act('scada_view', scr['id'], 'share')
pub = SC.scada_public(get('scada_view', id=scr['id'])['share_token'])
ok('分享链接（免登录）也带设备属性值', any(k.startswith('dev:') for k in pub['values']))
mon_ = EIOT.iot_monitor(user=ADMIN)
ok('设备实例监控：带本平台设备编码', any(r_['code'] == 'AIR1' and r_['thing_code'] == 'AIRC-01' for r_ in mon_['items']))
ck = EIOT.cockpit(user=ADMIN)
ok('全场看板联网率按台账算（两路接入不重复计）', ck['iot']['devices'] >= 4 and ck['iot']['online'] >= 1, ck['iot'])
ov = A.overview(ADMIN)
ok('概览：设备状态 / 产品 / 指令 / 事件 / 联动 / 连接', ov['devices'] >= 10 and ov['products'] and ov['commands_24h'] and ov['events'] and ov['rules']['total'] >= 5, ov['by_state'])
from smartmom.impl import procengine as PE, reports as IR  # noqa: E402
ok('报表 / 看板数据集已登记', {'thing_device', 'thing_cmd', 'thing_event', 'thing_ota_item'} <= set(IR.DATASETS))
bd = PE.board('IOT-OPS', ADMIN)
ok('演示的物联网运行看板（C2 看板模板）：指标卡有值、图表有数', len(bd['tiles']) == 4 and all(t.get('value') is not None for t in bd['tiles'])
   and bd['charts'][0].get('res', {}).get('rows'), [(t['label'], t.get('value'), t.get('error')) for t in bd['tiles']])
vids = A.videos(ADMIN)
ok('视频通道 + 播放器脚本随网页带，不走公网（可在系统参数里换）', len(vids['items']) == 2
   and vids['player']['hls_js'] == '/vendor/hls.js-1.5.20.min.js' and vids['player']['flv_js'] == '/vendor/mpegts.js-1.8.0.js', vids['player'])

# 收尾
Q.LINK.stop_threadsafe()
fails = [n for n, v in results if not v]
print(f'\n{len(results) - len(fails)}/{len(results)} passed')
if fails:
    print('FAILED:', fails)
os._exit(1 if fails else 0)
