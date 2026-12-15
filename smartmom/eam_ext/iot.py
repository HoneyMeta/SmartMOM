"""外部物联网平台对接（FastBee）：“外部物联网平台对接”页面里的一种连接器类型。SmartMOM 自己的物联网平台在 smartmom/iot（不依赖这里）。

  连接       物联网平台（iot_platform）→ 开放平台的连接器 + 操作（集成中心里能看到报文追踪 / 重试）；平台类型“模拟”用内置的 FastBee 模拟数据（演示 / 没有 FastBee 时）
  同步       产品分类 / 产品 / 物模型 / 设备 / 分组 / 告警配置 → 本地镜像实体；设备按 FastBee Device ID / 设备编号自动对应设备台账
  映射       产品 → 设备模型（“生成设备模型”从物模型建设备类型模板点位）；物模型 → 采集点（产品监控点设置“应用到设备”）
  遥测       按周期拉取已对应设备的运行状态（物模型最新值）→ 时序库（键 FB:设备编号/点位）+ 测点最新值（tag_latest）+ 采集点；每小时汇总进 iot_hourly（报表设计器用）
  页面接口   设备实例监控、历史记录（曲线 / 导出）、全场运行看板
FastBee 接口（RuoYi 风格，{code, rows, total} / {code, data}）：/login、/iot/category/list、/iot/product/list、/iot/model/list、/iot/device/list、/iot/group/list、
/iot/alert/list、/iot/device/runningStatus。版本不同时在“集成中心 › 连接器操作”里改路径即可。
"""
from ..i18n import _tr
import csv
import io
import json
import math
import random
import re
from datetime import datetime, timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import PlainTextResponse

from .. import db, perms
from ..crud import action, attach_labels, out
from ..schema import TABLES
from .common import fnum, jload, need, notify, now, saved, tick, who

router = APIRouter()
OPS = {'LOGIN': ('POST', '/login', None), 'CATEGORY': ('GET', '/iot/category/list', {'pageNum': 1, 'pageSize': 500}),
       'PRODUCT': ('GET', '/iot/product/list', {'pageNum': 1, 'pageSize': 500}), 'MODEL': ('GET', '/iot/model/list', {'productId': '{{productId}}', 'pageNum': 1, 'pageSize': 500}),
       'DEVICE': ('GET', '/iot/device/list', {'pageNum': 1, 'pageSize': 1000}), 'GROUP': ('GET', '/iot/group/list', {'pageNum': 1, 'pageSize': 500}),
       'ALERT': ('GET', '/iot/alert/list', {'pageNum': 1, 'pageSize': 500}), 'STATUS': ('GET', '/iot/device/runningStatus', {'deviceId': '{{deviceId}}'}),
       'FIRMWARE': ('GET', '/iot/firmware/list', {'pageNum': 1, 'pageSize': 500}), 'INVOKE': ('POST', '/iot/runtime/service/invoke', None)}
DEV_ST = {1: 'inactive', 2: 'disabled', 3: 'online', 4: 'offline'}
DEV_T = {1: 'direct', 2: 'gateway', 3: 'video', 4: 'sub'}
MTYPE = {1: 'property', 2: 'function', 3: 'event'}
ROLE_WORDS = [('temp', ('temp', '温度')), ('vib', ('vib', '振动')), ('current', ('current', '电流')), ('pressure', ('press', '压力')), ('power', ('power', '功率')),
              ('energy', ('energy', '电能', 'kwh')), ('state', ('state', 'status', '状态', 'run')), ('count', ('count', '计数', '产量')), ('load', ('load', '负载'))]


def guess_role(identifier, name) -> str:
    s = f'{identifier or ""} {name or ""}'.lower()
    return next((r for r, ws in ROLE_WORDS if any(w in s for w in ws)), 'other')


# ───────────────────────── FastBee 模拟（演示 / 测试） ─────────────────────────
MOCK_PRODUCTS = [
    {'productId': 101, 'productName': 'CNC 机床采集终端', 'categoryId': 11, 'protocolCode': 'JSON', 'deviceType': 1, 'status': 2, 'networkMethod': 'Wi-Fi'},
    {'productId': 102, 'productName': '空压机监测网关', 'categoryId': 12, 'protocolCode': 'MODBUS-RTU', 'deviceType': 2, 'status': 2, 'networkMethod': '4G'},
]
MOCK_MODELS = {
    101: [('spindle_temp', '主轴温度', '℃', 42.0, 6.0, 0.02), ('spindle_vib', '主轴振动', 'mm/s', 2.1, 0.5, 0.004), ('spindle_current', '主轴电流', 'A', 18.0, 4.0, 0.0),
          ('run_state', '运行状态', '', 1.0, 0.0, 0.0)],
    102: [('discharge_pressure', '排气压力', 'MPa', 0.72, 0.05, 0.0), ('discharge_temp', '排气温度', '℃', 78.0, 4.0, 0.01), ('motor_current', '电机电流', 'A', 60.0, 8.0, 0.0),
          ('run_state', '运行状态', '', 1.0, 0.0, 0.0)],
}
MOCK_DEVICES = [(5001, 'FB-CNC-01', 'CNC 采集终端 01', 101, 21), (5002, 'FB-CNC-02', 'CNC 采集终端 02', 101, 21), (5003, 'FB-CNC-03', 'CNC 采集终端 03', 101, 21),
                (5004, 'FB-AIR-01', '空压机网关 01', 102, 22)]

MOCK_CATEGORIES = [{'categoryId': 11, 'categoryName': '机加设备', 'isSys': 1, 'tenantName': 'SmartMOM', 'orderNum': 1, 'createBy': 'admin', 'createTime': '2026-01-01 08:00:00'},
    {'categoryId': 12, 'categoryName': '动力设备', 'isSys': 0, 'tenantName': 'SmartMOM', 'orderNum': 2, 'createBy': 'admin', 'createTime': '2026-01-01 08:00:00'}]
MOCK_FIRMWARE = [{'firmwareId': 41, 'firmwareName': 'CNC 终端固件', 'firmwareType': 1, 'version': 1.3, 'productId': 101, 'filePath': '/firmware/cnc-1.3.bin', 'isLatest': 1,
                  'createBy': 'admin', 'remark': 'MOCK'}]
MOCK_FUNCTIONS = {101: [('reset_alarm', '复位报警')], 102: [('load_unload', '加载 / 卸载')]}
MOCK_GROUPS = [{'groupId': 21, 'groupName': '机加车间', 'groupOrder': 1, 'userName': 'admin', 'createBy': 'admin'},
    {'groupId': 22, 'groupName': '空压站', 'groupOrder': 2, 'userName': 'admin', 'createBy': 'admin'}]
MOCK_ALERTS = [{'alertId': 31, 'alertName': '主轴温度过高', 'alertLevel': 3, 'status': 1, 'remark': '主轴温度 > 65 ℃',
     'triggers': [{'id': 'spindle_temp', 'operator': '>', 'value': '65', 'productId': 101}]},
    {'alertId': 32, 'alertName': '排气压力低', 'alertLevel': 2, 'status': 1, 'remark': '排气压力 < 0.6 MPa',
     'triggers': [{'id': 'discharge_pressure', 'operator': '<', 'value': '0.6', 'productId': 102}]}]


MOCK_ANCHOR: dict = {'t': None}      # FB-CNC-02 开始劣化的时间（系统参数 eam_mock_anchor；演示数据写入时 = 当时 − 45 天）


def mock_anchor():
    if MOCK_ANCHOR['t'] is None:
        v = None
        try:
            with db.engine.connect() as c:
                v = db.setting(c, 'eam_mock_anchor')
        except Exception:      # noqa: BLE001
            v = None
        MOCK_ANCHOR['t'] = db.parse_dt(v) if v else now() - timedelta(days=45)
    return MOCK_ANCHOR['t']


def mock_value(dev_id, ident, t: datetime):
    """模拟值：日周期 + 噪声；FB-CNC-02 的主轴温度 / 振动从劣化起点开始按二次曲线升高（60 天到失效附近），演示劣化与剩余寿命。"""
    for pid, models in MOCK_MODELS.items():
        for k, _, _, base, amp, drift in models:
            if k != ident:
                continue
            if k == 'run_state':
                return 1.0 if 6 <= t.hour < 22 else 0.0
            rnd = random.Random(f'{dev_id}{k}{int(t.timestamp() // 60)}')
            slow = 0.0
            if dev_id == 5002 and drift:
                ph = max(0.0, (t - mock_anchor()).total_seconds() / 86400 / 60)
                slow = base * ph * ph * (1.0 if k == 'spindle_vib' else 0.48)
            return round(base + amp * 0.4 * math.sin(2 * math.pi * (t.hour + t.minute / 60) / 24) + rnd.gauss(0, amp * 0.1) + slow, 3)
    return None


def mock_call(code, vars_):
    """模拟 FastBee 接口（返回和真实接口同样结构的 JSON）。"""
    t = now()
    if code == 'LOGIN':
        return {'code': 200, 'msg': 'ok', 'token': 'mock-token'}
    if code == 'CATEGORY':
        rows = MOCK_CATEGORIES
        return {'code': 200, 'rows': rows, 'total': len(rows)}
    if code == 'PRODUCT':
        return {'code': 200, 'rows': MOCK_PRODUCTS, 'total': len(MOCK_PRODUCTS)}
    if code == 'MODEL':
        pid = int(fnum(vars_.get('productId'), 0))
        rows = [{'modelId': pid * 100 + i, 'modelName': n, 'identifier': k, 'type': 1, 'datatype': 'decimal' if k != 'run_state' else 'enum',
                 'specs': json.dumps({'unit': u, 'type': 'decimal'} if u else {'type': 'enum', 'enumList': [{'value': '0', 'text': 'stop'}, {'value': '1', 'text': 'run'}]}),
                 'isChart': 1, 'isHistory': 1, 'productId': pid} for i, (k, n, u, *_rest) in enumerate(MOCK_MODELS.get(pid, []), 1)]
        rows += [{'modelId': pid * 100 + 50 + i, 'modelName': n, 'identifier': k, 'type': 2, 'datatype': 'bool', 'specs': '{}', 'isChart': 0, 'isHistory': 0, 'productId': pid}
                 for i, (k, n) in enumerate(MOCK_FUNCTIONS.get(pid, []), 1)]
        return {'code': 200, 'rows': rows, 'total': len(rows)}
    if code == 'DEVICE':
        rows = [{'deviceId': d, 'serialNumber': s, 'deviceName': n, 'productId': p, 'productName': next(x['productName'] for x in MOCK_PRODUCTS if x['productId'] == p),
                 'groupId': g, 'status': 3 if d != 5003 else 4, 'firmwareVersion': 1.2, 'rssi': -55, 'activeTime': '2026-03-01 09:00:00'} for d, s, n, p, g in MOCK_DEVICES]
        return {'code': 200, 'rows': rows, 'total': len(rows)}
    if code == 'GROUP':
        rows = MOCK_GROUPS
        return {'code': 200, 'rows': rows, 'total': len(rows)}
    if code == 'ALERT':
        rows = MOCK_ALERTS
        return {'code': 200, 'rows': rows, 'total': len(rows)}
    if code == 'FIRMWARE':
        return {'code': 200, 'rows': MOCK_FIRMWARE, 'total': len(MOCK_FIRMWARE)}
    if code == 'INVOKE':
        return {'code': 200, 'msg': 'ok', 'data': {'messageId': 'mock-1'}}
    if code == 'STATUS':
        did = int(fnum(vars_.get('deviceId'), 0))
        dev = next((d for d in MOCK_DEVICES if d[0] == did), None)
        if not dev:
            return {'code': 500, 'msg': 'no device'}
        tms = [{'id': k, 'name': n, 'value': str(mock_value(did, k, t)), 'shadow': str(mock_value(did, k, t)), 'ts': t.strftime('%Y-%m-%d %H:%M:%S')}
               for k, n, *_r in MOCK_MODELS[dev[3]]]
        return {'code': 200, 'data': {'deviceId': did, 'serialNumber': dev[1], 'status': 3 if did != 5003 else 4, 'thingsModels': tms}}
    return {'code': 404, 'msg': 'unknown'}


# ───────────────────────── 连接：开放平台连接器 + 操作 ─────────────────────────
def _op_code(p, k):
    return f"{p['code']}-{k}"[:60]


def setup_connector(c, p) -> int:
    """给平台建 / 更新开放平台的 REST 连接器和 FastBee 操作（已有的不覆盖路径，方便按版本改）。"""
    cfg = {'base_url': (p.get('base_url') or '').rstrip('/'), 'auth': 'bearer', 'test_path': '/iot/category/list'}
    sec = {'token': p.get('token') or ''}
    code = f"FB-{p['code']}"[:60]
    conn = db.get(c, 'int_connector', code=code)
    if conn:
        db.update(c, 'int_connector', conn['id'], {'config': {**(jload(conn.get('config'), {}) or {}), 'base_url': cfg['base_url']}, 'secret': sec}, raw=True)
        cid = conn['id']
    else:
        cid = db.insert(c, 'int_connector', {'code': code, 'name': _tr('FastBee：{n}', n=p['name']), 'ctype': 'rest', 'config': cfg, 'secret': sec, 'status': 'active'}, raw=True)
    for k, (m, path, q) in OPS.items():
        oc = _op_code(p, k)
        if not db.get(c, 'int_operation', code=oc):
            db.insert(c, 'int_operation', {'connector': cid, 'code': oc, 'name': _tr('FastBee {k}', k=k.lower()), 'method': m, 'path': path, 'query': q,
                                           'body_tpl': json.dumps({'username': '{{username}}', 'password': '{{password}}'}) if k == 'LOGIN' else
                                           json.dumps({'serialNumber': '{{serialNumber}}', 'identifier': '{{identifier}}', 'remoteCommand': '{{remoteCommand}}'}) if k == 'INVOKE' else None,
                                           'resp_path': '', 'timeout_s': 15, 'retries': 2}, raw=True)
    if p.get('connector') != cid:
        db.update(c, 'iot_platform', p['id'], {'connector': cid}, raw=True)
    return cid


def call(c, p, code, vars_=None, _retry=True):
    """调 FastBee 接口（模拟平台走内置数据；真实平台走开放平台的连接器操作，401 时用账号重新登录一次）。"""
    vars_ = vars_ or {}
    if p.get('ptype') == 'mock':
        res = mock_call(code, vars_)
    else:
        from ..openplat import integ
        if not p.get('connector'):
            setup_connector(c, p)
            p = db.get(c, 'iot_platform', p['id'])
        op = db.get(c, 'int_operation', code=_op_code(p, code))
        need(op, _tr('缺少 FastBee 操作 {k}：在物联网平台上点“连接测试”重建', k=code))
        try:
            res = integ.call_op(c, op, vars_, job=f"iot:{p['code']}")
        except RuntimeError as ex:
            if _retry and code != 'LOGIN' and ('401' in str(ex) or '403' in str(ex)) and p.get('username'):
                login(c, p)
                return call(c, db.get(c, 'iot_platform', p['id']), code, vars_, _retry=False)
            raise HTTPException(502, _tr('FastBee 接口出错：{e}', e=str(ex)[:300]))
    if isinstance(res, dict) and res.get('code') not in (None, 200):
        if _retry and res.get('code') in (401, 403) and code != 'LOGIN' and p.get('username') and p.get('ptype') != 'mock':
            login(c, p)
            return call(c, db.get(c, 'iot_platform', p['id']), code, vars_, _retry=False)
        raise HTTPException(502, _tr('FastBee 返回 {c}：{m}', c=res.get('code'), m=str(res.get('msg') or '')[:200]))
    return res


def login(c, p) -> str:
    res = call(c, p, 'LOGIN', {'username': p.get('username') or '', 'password': p.get('password') or ''}, _retry=False)
    tok = (res or {}).get('token') or ((res or {}).get('data') or {}).get('token') if isinstance(res, dict) else None
    need(tok, _tr('FastBee 登录没有拿到令牌'))
    db.update(c, 'iot_platform', p['id'], {'token': tok}, raw=True)
    if p.get('connector'):
        db.update(c, 'int_connector', p['connector'], {'secret': {'token': tok}}, raw=True)
    return tok


def _rows(res):
    if isinstance(res, dict):
        if isinstance(res.get('rows'), list):
            return res['rows']
        d = res.get('data')
        if isinstance(d, list):
            return d
        if isinstance(d, dict) and isinstance(d.get('rows'), list):
            return d['rows']
    return res if isinstance(res, list) else []


@saved('iot_platform')
def _pf_saved(c, rid, user, op):
    p = db.get(c, 'iot_platform', rid)
    if p.get('ptype') != 'mock' and p.get('base_url'):
        setup_connector(c, p)


@action('iot_platform', 'test')
def _pf_test(c, r, body, user):
    if r.get('ptype') != 'mock':
        setup_connector(c, r)
        r = db.get(c, 'iot_platform', r['id'])
        if r.get('username') and not r.get('token'):
            login(c, r)
            r = db.get(c, 'iot_platform', r['id'])
    res = call(c, r, 'CATEGORY')
    n = len(_rows(res))
    db.update(c, 'iot_platform', r['id'], {'status': _tr('连接正常：{n} 个产品分类', n=n)}, raw=True)
    return {'msg': _tr('连接正常：{n} 个产品分类', n=n)}


def _upsert(c, entity, p, ext_id, vals):
    t = TABLES[entity]
    cur = c.execute(sa.select(t.c.id).where((t.c.platform == p['id']) & (t.c.ext_id == str(ext_id))).limit(1)).scalar()
    if cur:
        db.update(c, entity, cur, vals, raw=True)
        return cur, False
    return db.insert(c, entity, {'platform': p['id'], 'ext_id': str(ext_id), **vals}, raw=True), True


def sync(c, p) -> dict:
    """同步 FastBee → 本地镜像；返回每类的条数和新建数。"""
    st = {}
    cats = {}
    for x in _rows(call(c, p, 'CATEGORY')):
        rid, new = _upsert(c, 'iot_category', p, x.get('categoryId'), {'name': x.get('categoryName') or str(x.get('categoryId')), 'sys': str(x.get('isSys')) == '1',
                                                                         'org': x.get('tenantName') or x.get('deptName'), 'creator': x.get('createBy'),
                                                                         'sort': int(fnum(x.get('orderNum'), 0)), 'ext_created': db.parse_dt(x.get('createTime')),
                                                                         'remark': x.get('remark')})
        cats[str(x.get('categoryId'))] = rid
        st['category'] = st.get('category', 0) + 1
    prods = {}
    for x in _rows(call(c, p, 'PRODUCT')):
        rid, new = _upsert(c, 'iot_product', p, x.get('productId'), {'name': x.get('productName') or str(x.get('productId')), 'category': cats.get(str(x.get('categoryId'))),
                                                                       'protocol': x.get('protocolCode'), 'device_type': DEV_T.get(int(fnum(x.get('deviceType'), 1)), 'direct'),
                                                                       'status': 'published' if int(fnum(x.get('status'), 2)) == 2 else 'draft',
                                                                       'net': x.get('networkMethod') if isinstance(x.get('networkMethod'), str) else str(x.get('networkMethod') or '')})
        prods[str(x.get('productId'))] = rid
        st['product'] = st.get('product', 0) + 1
        n = 0
        for m in _rows(call(c, p, 'MODEL', {'productId': x.get('productId')})):
            ident = m.get('identifier')
            if not ident:
                continue
            spec = m.get('specs')
            sp = jload(spec, {}) if isinstance(spec, str) else (spec or {})
            it = TABLES['iot_thing']
            cur = c.execute(sa.select(it.c.id, it.c.role, it.c.path).where((it.c.product == rid) & (it.c.identifier == ident)).limit(1)).first()
            vals = {'name': m.get('modelName') or ident, 'mtype': MTYPE.get(int(fnum(m.get('type'), 1)), 'property'), 'dtype': m.get('datatype'),
                    'spec': (spec if isinstance(spec, str) else json.dumps(spec or {}, ensure_ascii=False))[:190], 'unit': (sp or {}).get('unit') if isinstance(sp, dict) else None,
                    'chart': str(m.get('isChart')) == '1', 'history': str(m.get('isHistory')) == '1'}
            if cur:
                db.update(c, 'iot_thing', cur[0], vals, raw=True)
            else:
                db.insert(c, 'iot_thing', {'product': rid, 'identifier': ident, **vals, 'role': guess_role(ident, m.get('modelName'))}, raw=True)
            n += 1
        st['thing'] = st.get('thing', 0) + n
        db.update(c, 'iot_product', rid, {'things': n}, raw=True)
    grps = {}
    for x in _rows(call(c, p, 'GROUP')):
        rid, _ = _upsert(c, 'iot_group', p, x.get('groupId'), {'name': x.get('groupName') or str(x.get('groupId')), 'sort': int(fnum(x.get('groupOrder'), 0)),
                                                                 'owner': x.get('userName'), 'creator': x.get('createBy'), 'remark': x.get('remark')})
        grps[str(x.get('groupId'))] = rid
        st['group'] = st.get('group', 0) + 1
    mapped = 0
    et = TABLES['equipment']
    for x in _rows(call(c, p, 'DEVICE')):
        did, sn = x.get('deviceId'), x.get('serialNumber')
        vals = {'serial': sn, 'name': x.get('deviceName') or sn or str(did), 'product': prods.get(str(x.get('productId'))), 'grp': grps.get(str(x.get('groupId'))),
                'status': DEV_ST.get(int(fnum(x.get('status'), 4)), 'offline'), 'firmware': str(x.get('firmwareVersion') or '') or None,
                'rssi': int(fnum(x.get('rssi'), 0)) if x.get('rssi') is not None else None, 'active_time': db.parse_dt(x.get('activeTime')),
                'location': x.get('networkAddress') or x.get('locationWay') if isinstance(x.get('networkAddress') or x.get('locationWay'), str) else None}
        rid, new = _upsert(c, 'iot_device', p, did, vals)
        d = db.get(c, 'iot_device', rid)
        if not d.get('equipment'):
            e = c.execute(sa.select(et.c.id).where(sa.or_(et.c.fastbee_id == str(did), et.c.code == (sn or '#')))).scalar()
            if e:
                db.update(c, 'iot_device', rid, {'equipment': e}, raw=True)
                mapped += 1
        st['device'] = st.get('device', 0) + 1
    for pid in prods.values():
        db.update(c, 'iot_product', pid, {'devices': len(db.rows(c, 'iot_device', product=pid))}, raw=True)
    for gid in grps.values():
        db.update(c, 'iot_group', gid, {'devices': len(db.rows(c, 'iot_device', grp=gid))}, raw=True)
    for x in _rows(call(c, p, 'ALERT')):
        _upsert(c, 'iot_alert', p, x.get('alertId'), {'name': x.get('alertName') or str(x.get('alertId')), 'level': str(int(fnum(x.get('alertLevel'), 2))),
                                                      'status': 'active' if int(fnum(x.get('status'), 1)) == 1 else 'disabled', 'remark': x.get('remark'),
                                                      'rule': {'triggers': x.get('triggers') or [], 'actions': x.get('actions') or []}})
        st['alert'] = st.get('alert', 0) + 1
    try:
        fws = _rows(call(c, p, 'FIRMWARE'))
    except HTTPException:          # 旧版 FastBee 没有固件接口：跳过，不影响其余同步
        fws = []
    for x in fws:
        _upsert(c, 'iot_firmware', p, x.get('firmwareId'), {'name': x.get('firmwareName') or str(x.get('firmwareId')), 'ftype': str(x.get('firmwareType') or ''),
                                                            'version': str(x.get('version') or ''), 'product': prods.get(str(x.get('productId'))), 'url': x.get('filePath'),
                                                            'status': 'release' if str(x.get('isLatest') or 1) == '1' else 'test', 'creator': x.get('createBy'),
                                                            'description': x.get('remark')})
        st['firmware'] = st.get('firmware', 0) + 1
    st['mapped_new'] = mapped
    db.update(c, 'iot_platform', p['id'], {'last_sync': now(), 'stats': st, 'status': _tr('已同步')}, raw=True)
    return st


@action('iot_platform', 'sync')
def _pf_sync(c, r, body, user):
    st = sync(c, r)
    return {'msg': _tr('已同步：分类 {a}、产品 {b}、物模型 {t}、设备 {d}、分组 {g}、告警 {al}', a=st.get('category', 0), b=st.get('product', 0), t=st.get('thing', 0),
                       d=st.get('device', 0), g=st.get('group', 0), al=st.get('alert', 0)), 'stats': st}


# ───────────────────────── 映射 ─────────────────────────
@action('iot_device', 'map')
def _dev_map(c, r, body, user):
    eid = body.get('equipment')
    need(eid, _tr('请选择设备台账'))
    e = db.get(c, 'equipment', int(eid))
    need(e, _tr('设备不存在'))
    db.update(c, 'iot_device', r['id'], {'equipment': e['id']}, raw=True)
    db.update(c, 'equipment', e['id'], {'fastbee_id': r['ext_id']}, raw=True)
    return {'msg': _tr('已对应到 {code} {name}', code=e['code'], name=e['name'])}


@saved('iot_device')
def _dev_saved(c, rid, user, op):
    d = db.get(c, 'iot_device', rid)
    if d.get('equipment'):
        e = db.get(c, 'equipment', d['equipment'])
        if e and e.get('fastbee_id') != d.get('ext_id'):
            db.update(c, 'equipment', e['id'], {'fastbee_id': d.get('ext_id')}, raw=True)


@action('iot_product', 'make_template')
def _prod_template(c, r, body, user):
    """产品 → 设备模型：按物模型（属性）建 / 更新设备类型模板的点位。"""
    things = [t for t in db.rows(c, 'iot_thing', product=r['id']) if t.get('mtype') == 'property']
    need(things, _tr('产品还没有物模型：先同步'))
    pts = [{'name': t.get('path') or t['identifier'], 'role': t.get('role') or 'other', 'unit': t.get('unit'), 'dtype': 'float' if (t.get('dtype') or '') in
            ('decimal', 'float', 'integer', 'int') else 'string', 'desc': t['name'], 'key': t.get('role') in ('temp', 'vib', 'current', 'pressure', 'state')} for t in things]
    tpl = db.get(c, 'device_template', r['template']) if r.get('template') else None
    if tpl:
        db.update(c, 'device_template', tpl['id'], {'points': pts}, raw=True)
        tid = tpl['id']
    else:
        code = re.sub(r'[^A-Za-z0-9_]', '_', f"fb_{r['ext_id']}")[:40]
        tid = db.insert(c, 'device_template', {'code': code, 'name': r['name'], 'category': _tr('物联网'), 'points': pts, 'version': 1,
                                               'remark': _tr('由 FastBee 产品 {n} 的物模型生成', n=r['name'])}, raw=True)
        db.update(c, 'iot_product', r['id'], {'template': tid}, raw=True)
    return {'msg': _tr('设备模型已有 {n} 个点位', n=len(pts)), 'id': tid}


@action('iot_alert', 'to_rule')
def _alert_rule(c, r, body, user):
    """FastBee 告警配置 → 评估规则（测点告警），在 SmartMOM 里统一触发报警 / 案例 / 故障申报。"""
    rule = jload(r.get('rule'), {}) or {}
    trig = [t for t in rule.get('triggers') or [] if isinstance(t, dict) and t.get('id')]
    need(trig, _tr('告警配置里没有可转换的触发条件'))
    opmap = {'>': 'gt', '>=': 'ge', '<': 'lt', '<=': 'le', '=': 'eq', '==': 'eq', '!=': 'ne'}
    prod = None
    if trig[0].get('productId'):
        prod = db.get(c, 'iot_product', platform=r['platform'], ext_id=str(trig[0]['productId']))
    lv = {'1': 'info', '2': 'warn', '3': 'critical'}.get(str(r.get('level') or '2'), 'warn')
    rid = db.insert(c, 'eval_rule', {'name': r['name'], 'obj': 'point_alarm', 'product': (prod or {}).get('id'), 'level': lv, 'logic': 'all', 'status': 'draft',
                                     'action': 'alarm', 'duration_s': 0})
    for i, t in enumerate(trig, 1):
        th = None
        if prod:
            th = db.get(c, 'iot_thing', product=prod['id'], identifier=t['id'])
        db.insert(c, 'eval_cond', {'rule': rid, 'seq': i, 'point': (th or {}).get('path') or t['id'], 'agg': 'last', 'op': opmap.get(str(t.get('operator')).strip(), 'gt'),
                                   'v1': fnum(t.get('value'), 0)})
    from .alarm import refresh_rule
    refresh_rule(c, rid)
    db.update(c, 'iot_alert', r['id'], {'eval_rule': rid}, raw=True)
    rr = db.get(c, 'eval_rule', rid)
    return {'msg': _tr('已转为评估规则 {code}（草稿，确认后启用）', code=rr['code']), 'id': rid, 'url': f'/e/eval_rule?id={rid}'}


# ───────────────────────── 产品监控点设置 ─────────────────────────
@saved('monitor_binding')
def _mb_saved(c, rid, user, op):
    b = db.get(c, 'monitor_binding', rid)
    t = db.get(c, 'device_template', b['template'])
    vals = {'category': (t or {}).get('category_ref'), 'brand': (t or {}).get('brand'), 'spec': (t or {}).get('spec'), 'points': len(db.rows(c, 'monitor_point', binding=rid))}
    if b.get('product'):
        pr = db.get(c, 'iot_product', b['product'])
        vals['device_type'] = (pr or {}).get('device_type')
    db.update(c, 'monitor_binding', rid, vals, raw=True)


@saved('monitor_point')
def _mp_saved(c, rid, user, op):
    m = db.get(c, 'monitor_point', rid)
    if not m.get('path'):
        db.update(c, 'monitor_point', rid, {'path': m['identifier']}, raw=True)
    b = db.get(c, 'monitor_binding', m['binding'])
    db.update(c, 'monitor_binding', b['id'], {'points': len(db.rows(c, 'monitor_point', binding=b['id']))}, raw=True)


@action('monitor_binding', 'load_things')
def _mb_load(c, r, body, user):
    need(r.get('product'), _tr('请先选 IOT 产品'))
    have = {m['identifier'] for m in db.rows(c, 'monitor_point', binding=r['id'])}
    n = 0
    for t in db.rows(c, 'iot_thing', product=r['product']):
        if t.get('mtype') != 'property' or t['identifier'] in have:
            continue
        db.insert(c, 'monitor_point', {'binding': r['id'], 'identifier': t['identifier'], 'name': t['name'], 'path': t.get('path') or t['identifier'], 'unit': t.get('unit'),
                                       'role': t.get('role') or 'other', 'store': bool(t.get('history', True))}, raw=True)
        n += 1
    _mb_saved(c, r['id'], user, 'update')
    return {'msg': _tr('已加入 {n} 个监控点', n=n)}


def ensure_datasource(c, p):
    code = f"FB-{p['code']}"[:60]
    ds = db.get(c, 'datasource', code=code)
    if ds:
        return ds['id']
    return db.insert(c, 'datasource', {'code': code, 'name': _tr('FastBee：{n}', n=p['name']), 'protocol': 'http', 'enabled': True, 'prefix': code,
                                       'remark': _tr('由物联网平台拉取（smartmom/eam_ext/iot.py），不经过采集器')}, raw=True)


def ensure_tag(c, ds, eid, path, unit=None, role=None, desc=None, lo=None, hi=None):
    tp = TABLES['tag_point']
    cur = c.execute(sa.select(tp.c.id).where((tp.c.equipment == eid) & (tp.c.name == path)).limit(1)).scalar()
    vals = {'unit': unit, 'role': role or 'other', 'desc': desc, 'alarm_lo': lo, 'alarm_hi': hi}
    if cur:
        db.update(c, 'tag_point', cur, {k: v for k, v in vals.items() if v is not None}, raw=True)
        return cur, False
    return db.insert(c, 'tag_point', {'equipment': eid, 'datasource': ds, 'name': path, 'address': path, 'dtype': 'float', 'enabled': True, 'status': 'confirmed',
                                      'origin': 'template', **vals}, raw=True), True


@action('monitor_binding', 'apply')
def _mb_apply(c, r, body, user):
    """给该设备模型的全部设备（已对应 FastBee 设备的）建 / 更新采集点；设备没对应的提示出来。"""
    from .settings import equipment_of_template
    pts = db.rows(c, 'monitor_point', binding=r['id'])
    need(pts, _tr('还没有监控点'))
    eqs = equipment_of_template(c, r['template'])
    need(eqs, _tr('没有使用这个设备模型的设备'))
    made, no_dev = 0, []
    for e in eqs:
        dev = db.get(c, 'iot_device', equipment=e['id'])
        if not dev:
            no_dev.append(e['code'])
            continue
        p = db.get(c, 'iot_platform', dev['platform'])
        ds = ensure_datasource(c, p)
        for m in pts:
            _, new = ensure_tag(c, ds, e['id'], m.get('path') or m['identifier'], m.get('unit'), m.get('role'), m.get('name'), m.get('lo'), m.get('hi'))
            made += int(new)
    stored = sum(1 for m in pts if m.get('store'))
    db.update(c, 'monitor_binding', r['id'], {'stored': stored, 'last_sync': now()}, raw=True)
    msg = _tr('已应用到 {n} 台设备，新建采集点 {m} 个', n=len(eqs) - len(no_dev), m=made)
    if no_dev:
        msg += _tr('；没对应 FastBee 设备：{v}', v=_tr('、').join(no_dev[:10]))
    return {'msg': msg}


# ───────────────────────── 遥测拉取 ─────────────────────────
def _paths(c, dev):
    """物联网设备的标识符 → 点位路径（产品监控点设置 > 物模型的映射路径 > 标识符）、单位、用途、是否存历史。"""
    m = {}
    if dev.get('product'):
        for t in db.rows(c, 'iot_thing', product=dev['product']):
            if (t.get('mtype') or 'property') != 'property':      # 功能 / 事件不是测点
                continue
            m[t['identifier']] = {'path': t.get('path') or t['identifier'], 'unit': t.get('unit'), 'role': t.get('role'), 'name': t['name'], 'store': t.get('history') is not False}
        pr = db.get(c, 'iot_product', dev['product'])
        if pr and pr.get('template'):
            for b in db.rows(c, 'monitor_binding', template=pr['template']):
                for mp in db.rows(c, 'monitor_point', binding=b['id']):
                    m[mp['identifier']] = {'path': mp.get('path') or mp['identifier'], 'unit': mp.get('unit'), 'role': mp.get('role'), 'name': mp.get('name'),
                                           'store': bool(mp.get('store'))}
    return m


def poll(c, p, only=None) -> dict:
    """拉取平台下已对应设备台账的设备最新属性值，写时序 + 最新值 + 采集点。"""
    from .. import ts
    tl = db.metadata.tables['tag_latest']
    ds = ensure_datasource(c, p)
    n_dev, n_val = 0, 0
    devs = [d for d in db.rows(c, 'iot_device', platform=p['id']) if d.get('equipment') and (only is None or d['id'] in only)]
    for d in devs:
        try:
            res = call(c, p, 'STATUS', {'deviceId': d['ext_id']})
        except HTTPException as ex:
            db.update(c, 'iot_device', d['id'], {'status': 'offline'}, raw=True)
            continue
        data = (res or {}).get('data') if isinstance(res, dict) else None
        data = data or {}
        tms = data.get('thingsModels') or data.get('thingsModelValue') or []
        if isinstance(tms, str):
            tms = jload(tms, [])
        paths = _paths(c, d)
        latest, rows = {}, []
        for tm in tms:
            ident = tm.get('id') or tm.get('identifier')
            if not ident:
                continue
            raw = tm.get('value') if tm.get('value') not in (None, '') else tm.get('shadow')
            v = fnum(raw, None)
            t = db.parse_dt(tm.get('ts')) or now()
            info = paths.get(ident) or {'path': ident, 'unit': None, 'role': guess_role(ident, tm.get('name')), 'name': tm.get('name'), 'store': True}
            latest[ident] = raw
            path = info['path']
            key = f"FB:{d['serial'] or d['ext_id']}/{path}"
            ensure_tag(c, ds, d['equipment'], path, info.get('unit'), info.get('role'), info.get('name'))
            num = v
            r = c.execute(tl.update().where(tl.c.key == key).values(value=str(raw)[:190] if raw is not None else None, num=num, ts=t, equipment=d['equipment'], name=path))
            if r.rowcount == 0:
                c.execute(tl.insert().values(key=key, equipment=d['equipment'], name=path, value=str(raw)[:190] if raw is not None else None, num=num, ts=t))
            if v is not None and info.get('store', True):
                ts.point(key, equipment=d['equipment'], name=path, unit=info.get('unit'), conn=c)
                rows.append((key, t, v))
            n_val += 1
        if rows:
            ts.write(rows, conn=c)
        st = DEV_ST.get(int(fnum(data.get('status'), 3)), 'online') if data.get('status') is not None else 'online'
        db.update(c, 'iot_device', d['id'], {'latest': latest, 'last_report': now(), 'status': st}, raw=True)
        n_dev += 1
    db.update(c, 'iot_platform', p['id'], {'last_poll': now()}, raw=True)
    return {'devices': n_dev, 'values': n_val}


@action('iot_platform', 'poll')
def _pf_poll(c, r, body, user):
    st = poll(c, r)
    return {'msg': _tr('已拉取 {d} 台设备、{v} 个值', d=st['devices'], v=st['values']), **st}


@action('iot_device', 'refresh')
def _dev_refresh(c, r, body, user):
    p = db.get(c, 'iot_platform', r['platform'])
    need(r.get('equipment'), _tr('先对应到设备台账'))
    poll(c, p, only={r['id']})
    d = db.get(c, 'iot_device', r['id'])
    return {'msg': _tr('运行状态：{s}；{v}', s=d['status'], v=', '.join(f'{k}={v}' for k, v in (d.get('latest') or {}).items())[:300])}


@tick(20, 'eam_iot_poll')
def poll_tick():
    with db.engine.connect() as c:
        pfs = [p for p in db.rows(c, 'iot_platform', enabled=True)]
    for p in pfs:
        last = p.get('last_poll')
        if last and (now() - last).total_seconds() < max(10, p.get('poll_s') or 60):
            continue
        try:
            with db.engine.begin() as c:
                poll(c, db.get(c, 'iot_platform', p['id']))
        except Exception as ex:          # noqa: BLE001
            with db.engine.begin() as c:
                db.update(c, 'iot_platform', p['id'], {'status': _tr('拉取失败：{e}', e=str(getattr(ex, 'detail', ex))[:150]), 'last_poll': now()}, raw=True)


@tick(900, 'eam_iot_hourly')
def hourly_tick():
    """上一个整点小时的测点汇总（n / 平均 / 最小 / 最大 / 末值）→ iot_hourly（报表设计器的“物联网变量”数据集）。"""
    from ..schema import ts_point_t, ts_raw_t
    h1 = now().replace(minute=0, second=0, microsecond=0)
    h0 = h1 - timedelta(hours=1)
    ht = TABLES['iot_hourly']
    with db.engine.begin() as c:
        if c.execute(sa.select(ht.c.id).where(ht.c.hour == h0).limit(1)).first():
            return
        pts = c.execute(sa.select(ts_point_t.c.id, ts_point_t.c.equipment, ts_point_t.c.name).where(ts_point_t.c.equipment.isnot(None),
                                                                                                      ts_point_t.c.last_ts >= h0).limit(800)).all()
        for pid, eid, name in pts:
            r = c.execute(sa.select(sa.func.count(ts_raw_t.c.value), sa.func.avg(ts_raw_t.c.value), sa.func.min(ts_raw_t.c.value), sa.func.max(ts_raw_t.c.value))
                          .where((ts_raw_t.c.point == pid) & (ts_raw_t.c.ts >= h0) & (ts_raw_t.c.ts < h1))).first()
            if not r or not r[0]:
                continue
            last = c.execute(sa.select(ts_raw_t.c.value).where((ts_raw_t.c.point == pid) & (ts_raw_t.c.ts >= h0) & (ts_raw_t.c.ts < h1))
                             .order_by(ts_raw_t.c.ts.desc()).limit(1)).scalar()
            db.insert(c, 'iot_hourly', {'equipment': eid, 'point': name, 'hour': h0, 'n': r[0], 'vavg': round(float(r[1]), 4), 'vmin': r[2], 'vmax': r[3], 'vlast': last}, raw=True)


# ───────────────────────── 页面接口 ─────────────────────────
@router.get('/api/eam/iot/monitor')
def iot_monitor(q: str = '', status: str = '', user=Depends(perms.require('iot.iot_device.read'))):
    """设备实例监控：设备台账 × 物联网设备（本平台的设备优先，其次外部平台的镜像设备）：最新上报、联网 / 运行状态、最新属性。"""
    with db.engine.connect() as c:
        devs = db.rows(c, 'iot_device')
        by_eq = {d['equipment']: d for d in devs if d.get('equipment')}
        native = {}
        if 'thing_device' in TABLES:
            prods = {p['id']: p for p in db.rows(c, 'thing_product')}
            for td in db.rows(c, 'thing_device'):
                if td.get('equipment') and td['equipment'] not in native:
                    rep_ = td.get('reported') if isinstance(td.get('reported'), dict) else {}
                    names = {x['id']: x for x in ((prods.get(td['product']) or {}).get('tsl') or {}).get('properties') or [] if isinstance(x, dict)}
                    native[td['equipment']] = {'code': td['code'], 'last_report': td.get('last_seen'), 'id': td['id'],
                                               'status': {'never': 'inactive', 'disabled': 'disabled'}.get(td.get('state'), td.get('state') or 'offline'),
                                               'latest': {(names.get(k) or {}).get('name') or k: v.get('v') for k, v in rep_.items() if not k.startswith('$') and isinstance(v, dict)}}
        sc = perms.scope_cond(user, 'equipment')
        eqs = db.rows(c, 'equipment', *([sc] if sc is not None else []), order=TABLES['equipment'].c.code)
        attach_labels(c, 'equipment', eqs)
        rows = []
        for e in eqs:
            d = by_eq.get(e['id'])
            nd = native.get(e['id'])
            if not d and not nd and not e.get('fastbee_id'):
                continue
            ws = e.get('workshop__label')
            if not ws and e.get('line'):
                ln = db.get(c, 'line', e['line'])
                w = db.get(c, 'workshop', ln['workshop']) if ln and ln.get('workshop') else None
                ws = w['name'] if w else None
            row = {'id': e['id'], 'code': e['code'], 'name': e['name'], 'etype': e.get('etype'), 'spec': e.get('spec') or e.get('model'), 'workshop': ws,
                   'location': e.get('location'), 'fastbee_id': (d or {}).get('ext_id') or e.get('fastbee_id'), 'serial': (d or {}).get('serial'),
                   'last_report': db.jsonable(max([x for x in ((d or {}).get('last_report'), (nd or {}).get('last_report')) if x] or [None])),
                   'net': 'online' if 'online' in ((d or {}).get('status'), (nd or {}).get('status')) else (nd or d or {}).get('status') or 'offline',
                   'run': e.get('status'), 'latest': {**((d or {}).get('latest') or {}), **((nd or {}).get('latest') or {})}, 'iot_device': (d or {}).get('id'),
                   'thing_device': (nd or {}).get('id'), 'thing_code': (nd or {}).get('code')}
            if q and q.lower() not in f"{row['code']} {row['name']} {row['fastbee_id'] or ''} {row['serial'] or ''}".lower():
                continue
            if status and row['net'] != status:
                continue
            rows.append(row)
    cnt = {}
    for r in rows:
        cnt[r['net']] = cnt.get(r['net'], 0) + 1
    return {'items': rows, 'counts': cnt, 'now': db.jsonable(now())}


@router.get('/api/eam/iot/points')
def iot_points(equipment: int, user=Depends(perms.require('equipment.ts.read'))):
    from ..schema import ts_point_t
    with db.engine.connect() as c:
        rows = c.execute(sa.select(ts_point_t).where(ts_point_t.c.equipment == equipment).order_by(ts_point_t.c.name)).mappings().all()
    return {'items': [{k: db.jsonable(v) for k, v in dict(r).items()} for r in rows]}


def _series(keys, start, end, interval):
    from .. import ts
    outs = {}
    for k in keys:
        try:
            if interval in ('1m', '1h'):
                pts = [{'t': x['bucket'], 'v': x['avg'], 'min': x['min'], 'max': x['max']} for x in ts.rollup(k, start, end, interval)]
                if not pts:
                    raw = ts.raw(k, start, end, limit=20000)
                    step = 60 if interval == '1m' else 3600
                    agg = {}
                    for x in raw:
                        if x['value'] is None:
                            continue
                        b = db.parse_dt(x['ts'])
                        b = b.replace(second=0) if step == 60 else b.replace(minute=0, second=0)
                        agg.setdefault(db.jsonable(b), []).append(x['value'])
                    pts = [{'t': b, 'v': round(sum(v) / len(v), 4), 'min': min(v), 'max': max(v)} for b, v in sorted(agg.items())]
            else:
                pts = [{'t': x['ts'], 'v': x['value']} for x in ts.raw(k, start, end, limit=5000)]
        except (KeyError, ValueError):
            pts = []
        outs[k] = pts
    return outs


@router.get('/api/eam/iot/history')
def iot_history(keys: str, start: str = '', end: str = '', interval: str = 'auto', user=Depends(perms.require('equipment.ts.read'))):
    """历史记录：keys = 时序键，逗号分隔；interval = raw / 1m / 1h / auto（超过 6 小时用 1m，超过 3 天用 1h）。"""
    e = db.parse_dt(end) or now()
    s = db.parse_dt(start) or e - timedelta(hours=8)
    if interval == 'auto':
        span = (e - s).total_seconds()
        interval = '1h' if span > 3 * 86400 else '1m' if span > 6 * 3600 else 'raw'
    ks = [k for k in keys.split(',') if k][:8]
    return {'start': db.jsonable(s), 'end': db.jsonable(e), 'interval': interval, 'series': _series(ks, s, e, interval)}


@router.get('/api/eam/iot/history.csv', response_class=PlainTextResponse)
def iot_history_csv(keys: str, start: str = '', end: str = '', interval: str = 'auto', user=Depends(perms.require('equipment.ts.read'))):
    d = iot_history(keys, start, end, interval, user)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([_tr('时间'), _tr('点位'), _tr('值')])
    for k, pts in d['series'].items():
        for p in pts:
            w.writerow([p['t'], k, p['v']])
    return PlainTextResponse('﻿' + buf.getvalue(), media_type='text/csv; charset=utf-8', headers={'Content-Disposition': 'attachment; filename=iot_history.csv'})


@router.get('/api/eam/cockpit')
def cockpit(user=Depends(perms.require('equipment.equipment.read'))):
    """全场运行看板：设备状态分布、联网率、未关报警、今日工单（点检 / 巡检 / 保养 / 维修）、逾期、MTTR、能耗、风险设备（二期健康评分有了就带上）。"""
    t = now()
    d0 = t.replace(hour=0, minute=0, second=0, microsecond=0)
    et, al, mt, rt = TABLES['equipment'], TABLES['alarm'], TABLES['maint_record'], TABLES['repair_order']
    with db.engine.connect() as c:
        sc = perms.scope_cond(user, 'equipment')
        eqs = db.rows(c, 'equipment', *([sc] if sc is not None else []))
        ids = [e['id'] for e in eqs] or [-1]
        by_st = {}
        for e in eqs:
            by_st[e.get('status') or 'offline'] = by_st.get(e.get('status') or 'offline', 0) + 1
        # 联网率按设备台账算：接了物联网设备（外部平台的镜像设备或本平台的设备）的台账设备里，有任一路在线的算在线
        conn_eq: dict = {}
        for d in db.rows(c, 'iot_device'):
            if d.get('equipment') in ids:
                conn_eq[d['equipment']] = conn_eq.get(d['equipment']) or d['status'] == 'online'
        if 'thing_device' in TABLES:
            for d in db.rows(c, 'thing_device'):
                if d.get('equipment') in ids and d.get('enabled') is not False:
                    conn_eq[d['equipment']] = conn_eq.get(d['equipment']) or d.get('state') == 'online'
        devs = list(conn_eq)
        online = sum(1 for v in conn_eq.values() if v)
        alarms = attach_labels(c, 'alarm', db.rows(c, 'alarm', al.c.end.is_(None), al.c.equipment.in_(ids), order=al.c.start.desc(), limit=12))
        n_alarm = c.execute(sa.select(sa.func.count()).select_from(al).where(al.c.end.is_(None), al.c.equipment.in_(ids))).scalar()
        wo = {}
        for k, s_, n in c.execute(sa.select(mt.c.kind, mt.c.status, sa.func.count()).where(mt.c.kind.isnot(None), mt.c.plan_time >= d0,
                                                                                        mt.c.plan_time < d0 + timedelta(days=1)).group_by(mt.c.kind, mt.c.status)).all():
            wo.setdefault(k, {})[s_] = n
        overdue = c.execute(sa.select(sa.func.count()).select_from(mt).where(mt.c.status == 'overdue')).scalar()
        rep_open = c.execute(sa.select(sa.func.count()).select_from(rt).where(rt.c.status.in_(('reported', 'assigned', 'repairing')))).scalar()
        m0 = t.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        mt_ = c.execute(sa.select(sa.func.avg(rt.c.downtime_min), sa.func.count()).where(rt.c.end >= m0)).first()
        eh = TABLES['energy_hour']
        kwh = c.execute(sa.select(sa.func.sum(eh.c.kwh)).where(eh.c.hour >= d0)).scalar()
        risk = []
        if 'health_snapshot' in TABLES:
            from . import phm
            risk = phm.top_risk(c, ids, 8)
        rect_open = c.execute(sa.select(sa.func.count()).select_from(TABLES['rectification']).where(TABLES['rectification'].c.status.in_(('pending', 'doing', 'overdue')))).scalar()
        fr_open = c.execute(sa.select(sa.func.count()).select_from(TABLES['fault_report']).where(TABLES['fault_report'].c.status == 'pending')).scalar()
        cards = []
        for e in sorted(eqs, key=lambda x: x['code'])[:60]:
            cards.append({'id': e['id'], 'code': e['code'], 'name': e['name'], 'status': e.get('status') or 'offline',
                          'alarm': next((a['msg'] for a in alarms if a['equipment'] == e['id']), None)})
    return {'now': db.jsonable(t), 'equipment': len(eqs), 'by_status': by_st, 'iot': {'devices': len(devs), 'online': online,
                                                                                    'rate': round(online / len(devs), 3) if devs else None},
            'alarms': out(alarms), 'alarm_open': n_alarm, 'work_today': wo, 'overdue': overdue, 'repair_open': rep_open,
            'mttr_min': round(mt_[0], 1) if mt_ and mt_[0] else None, 'repairs_month': (mt_ or [0, 0])[1], 'kwh_today': round(kwh or 0, 1),
            'risk': risk, 'rect_open': rect_open, 'fault_open': fr_open, 'cards': cards}



# ───────────────────────── 指令下发（指令权限） ─────────────────────────
@action('iot_device', 'invoke')
def _dev_invoke(c, r, body, user):
    """给设备下发功能指令（物模型“功能”）：管理员 / 设备员直接可下发；其他人要有指令权限（设备 + 指令 + 账号、次数、有效期），用一次扣一次。"""
    ident = (body.get('identifier') or '').strip()
    need(ident, _tr('请填指令（功能标识）'))
    th = db.get(c, 'iot_thing', product=r.get('product'), identifier=ident) if r.get('product') else None
    need(not th or th.get('mtype') == 'function', _tr('{i} 不是功能（指令）', i=ident))
    roles = set((user or {}).get('role_list') or str((user or {}).get('roles') or '').split(','))
    t = now()
    pm = None
    if not roles & {'admin', 'maint'}:
        ct = TABLES['iot_command_perm']
        cand = db.rows(c, 'iot_command_perm', ct.c.device == r['id'], ct.c.identifier == ident, ct.c.user == (user or {}).get('username'), ct.c.times_left > 0)
        pm = next((x for x in cand if (not x.get('valid_from') or x['valid_from'] <= t) and (not x.get('valid_to') or x['valid_to'] >= t)), None)
        need(pm, _tr('没有这台设备“{i}”指令的权限（或次数 / 有效期已用完）', i=ident), 403)
    val = body.get('value')
    send_command(c, r, ident, val, (user or {}).get('username'))
    if pm:
        db.update(c, 'iot_command_perm', pm['id'], {'times_left': pm['times_left'] - 1}, raw=True)
    return {'msg': _tr('已下发 {i} = {v}', i=ident, v=val)}


def send_command(c, dev, ident, val, username) -> str:
    """走平台的 INVOKE 操作下发功能指令并记指令记录；返回平台回的结果。"""
    p = db.get(c, 'iot_platform', dev['platform'])
    res = call(c, p, 'INVOKE', {'serialNumber': dev.get('serial') or '', 'identifier': ident, 'remoteCommand': json.dumps({ident: val}, ensure_ascii=False)})
    out_ = str((res or {}).get('msg') or 'ok')[:190]
    db.insert(c, 'iot_command_log', {'device': dev['id'], 'identifier': ident, 'value': str(val)[:190] if val is not None else None, 'user': username, 't': now(),
                                     'result': out_}, raw=True)
    return out_
