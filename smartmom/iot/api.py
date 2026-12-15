"""物联网平台接口（/api/iot/…）。页面：概览 /iot、产品与物模型 /iot/products、设备 /iot/devices、指令下发 /iot/commands、OTA /iot/ota、
场景联动 /iot/linkage、视频通道 /iot/video、设备接入 /iot/access、外部物联网平台对接 /iot/external（组态大屏在 /eam/scada）。"""
from ..i18n import _tr
import hmac
import json
import re
import urllib.parse
from datetime import timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from .. import audit, crud, db, perms, secretfields
from ..auth import principal
from ..crud import attach_labels, out
from ..schema import TABLES
from . import commands as C, devices as D, linkage as L, model as M, mqtt as Q, ota as O

router = APIRouter()
P_CRED = perms.declare('iot.cred.manage', '设备接入凭证：生成 / 轮换 / 吊销', '物联网')
P_ACCESS = perms.declare('iot.access.manage', '物联网接入设置（MQTT broker、认证钩子、写入开关）', '物联网')
DEV_CODE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$')
ACCESS_KEYS = ('iot_topic_prefix', 'iot_broker_port', 'iot_broker_bind', 'iot_mqtt_url', 'iot_mqtt_user', 'iot_mqtt_password', 'iot_hook_token',
               'iot_public_url', 'iot_live_write', 'iot_hls_js', 'iot_flv_js')
# 视频通道的播放器脚本（hls.js 1.5.20、mpegts.js 1.8.0，Apache-2.0）随网页带在 web/public/vendor/，从本服务加载，不走公网 CDN；
# 系统参数 iot_hls_js / iot_flv_js 填了地址就用填的。
HLS_JS = '/vendor/hls.js-1.5.20.min.js'
FLV_JS = '/vendor/mpegts.js-1.8.0.js'


def need(cond, msg, code=400):
    if not cond:
        raise HTTPException(code, msg)


def _j(v):
    return db.jsonable(v)


def _dev(c, did) -> dict:
    d = db.get(c, 'thing_device', did)
    need(d, _tr('设备不存在'), 404)
    return d


# ───────────────────────── 保存钩子 ─────────────────────────
def on_save(c, entity, rid, user, op):
    if entity == 'thing_device':
        d = db.get(c, 'thing_device', rid)
        if not DEV_CODE.match(d.get('code') or ''):
            raise HTTPException(400, _tr('设备编码只能用字母、数字、- _ .（它也是设备接入的用户名和主题的一段）'))
        if d.get('gateway') == d['id']:
            raise HTTPException(400, _tr('网关不能是设备自己'))
        prod = D.product(c, d)
        st = D.calc_state(d, prod)
        if st != (d.get('state') or 'never'):
            D.set_state(c, d, st, 'edit')
        D.sync_points(c, d, prod)
        D.recount(c, product_id=d['product'], group_id=d.get('grp'))
        for p in db.rows(c, 'thing_product'):
            D.recount(c, product_id=p['id'])
        for g in db.rows(c, 'thing_group'):
            D.recount(c, group_id=g['id'])
    elif entity == 'thing_product':
        p = db.get(c, 'thing_product', rid)
        norm, errs = M.norm_tsl(p.get('tsl') or {})
        if errs:
            raise HTTPException(400, _tr('物模型有错误：{e}', e=_tr('；').join(errs[:8])))
        db.update(c, 'thing_product', rid, {'tsl': norm, **M.counts(norm)}, raw=True)
    elif entity == 'thing_group':
        g = db.get(c, 'thing_group', rid)
        seen, cur = set(), g
        while cur and cur.get('parent'):
            if cur['parent'] in seen or cur['parent'] == rid:
                raise HTTPException(400, _tr('上级分组不能形成循环'))
            seen.add(cur['parent'])
            cur = db.get(c, 'thing_group', cur['parent'])
    elif entity == 'thing_firmware':
        f = db.get(c, 'thing_firmware', rid)
        need(str(f.get('version') or '').strip(), _tr('请填写版本'))


def on_delete(c, entity, row):
    if entity == 'thing_device':
        from ..schema_iot import T_
        c.execute(T_['thing_cred'].delete().where(T_['thing_cred'].c.device == row['id']))


@crud.action('thing_product', 'publish')
def _publish(c, r, body, user):
    need(M.tsl_of(r)['properties'] or M.tsl_of(r)['services'], _tr('物模型还是空的'))
    db.update(c, 'thing_product', r['id'], {'status': 'published'}, raw=True)
    return {'msg': _tr('已发布：物模型锁定，要改先取消发布')}


@crud.action('thing_product', 'unpublish')
def _unpublish(c, r, body, user):
    db.update(c, 'thing_product', r['id'], {'status': 'dev'}, raw=True)
    return {'msg': _tr('已取消发布，可以修改物模型')}


@crud.action('thing_firmware', 'release')
def _fw_release(c, r, body, user):
    O.release(c, r, user)
    return {'msg': _tr('已发布固件 {v}', v=r['version'])}


@crud.action('thing_firmware', 'obsolete')
def _fw_obsolete(c, r, body, user):
    db.update(c, 'thing_firmware', r['id'], {'status': 'obsolete'}, raw=True)
    return {'msg': _tr('已作废')}


# ───────────────────────── 概览 ─────────────────────────
@router.get('/api/iot/overview')
def overview(user=Depends(perms.require('iot.thing_device.read'))):
    dt, ct, et = TABLES['thing_device'], TABLES['thing_cmd'], TABLES['thing_event']
    t = D.now()
    with db.engine.connect() as c:
        by_state = {s or 'never': n for s, n in c.execute(sa.select(dt.c.state, sa.func.count()).group_by(dt.c.state)).all()}
        prods = db.rows(c, 'thing_product', order=TABLES['thing_product'].c.code)
        d0 = db.clock_wall() - timedelta(hours=24)
        cmds = C.summary_counts(c, d0)
        ota_run = c.execute(sa.select(sa.func.count()).select_from(TABLES['thing_ota']).where(TABLES['thing_ota'].c.status == 'running')).scalar()
        evs = attach_labels(c, 'thing_event', db.rows(c, 'thing_event', order=et.c.t.desc(), limit=12))
        recent = attach_labels(c, 'thing_cmd', db.rows(c, 'thing_cmd', order=ct.c.id.desc(), limit=10))
        rt = TABLES['eval_rule']
        rules = db.rows(c, 'eval_rule', rt.c.linkage.is_(True))
        ft = TABLES['rule_fire']
        fires = attach_labels(c, 'rule_fire', db.rows(c, 'rule_fire', ft.c.rule.in_([r['id'] for r in rules] or [-1]), order=ft.c.t.desc(), limit=8))
        ev24 = c.execute(sa.select(et.c.level, sa.func.count()).where(et.c.t >= t - timedelta(hours=24), ~et.c.identifier.like('$%')).group_by(et.c.level)).all()
        groups = c.execute(sa.select(sa.func.count()).select_from(TABLES['thing_group'])).scalar()
        videos = c.execute(sa.select(sa.func.count()).select_from(TABLES['thing_video']).where(TABLES['thing_video'].c.enabled.isnot(False))).scalar()
        screens = c.execute(sa.select(sa.func.count()).select_from(TABLES['scada_view'])).scalar()
        ext = c.execute(sa.select(sa.func.count()).select_from(TABLES['iot_platform'])).scalar()
    total = sum(by_state.values())
    return {'now': _j(t), 'devices': total, 'by_state': by_state, 'online_rate': round(by_state.get('online', 0) / total, 3) if total else None,
            'products': [{'id': p['id'], 'code': p['code'], 'name': p['name'], 'protocol': p['protocol'], 'status': p['status'], 'devices': p.get('devices') or 0,
                          'props': p.get('props') or 0, 'services': p.get('services') or 0, 'events': p.get('events') or 0} for p in prods],
            'commands_24h': cmds, 'ota_running': ota_run, 'events': out(evs), 'events_24h': {k: n for k, n in ev24}, 'recent_commands': out(recent),
            'rules': {'total': len(rules), 'active': sum(1 for r in rules if r['status'] == 'active')}, 'fires': out(fires), 'groups': groups,
            'videos': videos, 'screens': screens, 'external': ext, 'link': Q.LINK.info()}


# ───────────────────────── 产品与物模型 ─────────────────────────
@router.get('/api/iot/products/{pid}')
def product_get(pid: int, user=Depends(perms.require('iot.thing_product.read'))):
    with db.engine.connect() as c:
        p = db.get(c, 'thing_product', pid)
        need(p, _tr('记录不存在'), 404)
        attach_labels(c, 'thing_product', [p])
        devs = attach_labels(c, 'thing_device', db.rows(c, 'thing_device', product=pid, order=TABLES['thing_device'].c.code))
        fws = db.rows(c, 'thing_firmware', product=pid, order=TABLES['thing_firmware'].c.id.desc())
        pts = M.template_points(c, p)
    return {'item': out([p])[0], 'tsl': M.tsl_of(p), 'devices': out(devs), 'firmware': out(fws), 'template_points': pts,
            'dtypes': M.DTYPES, 'roles': list(M.ROLES), 'levels': list(M.LEVELS)}


@router.put('/api/iot/products/{pid}/tsl')
def product_tsl(pid: int, body: dict = Body(...), user=Depends(perms.require('iot.thing_product.update'))):
    with db.engine.begin() as c:
        p = db.get(c, 'thing_product', pid)
        need(p, _tr('记录不存在'), 404)
        norm = M.save_tsl(c, p, body.get('tsl') or {}, user)
        for d in db.rows(c, 'thing_device', product=pid):
            D.sync_points(c, d, db.get(c, 'thing_product', pid))
        audit.audit(c, 'iot_tsl', 'thing_product', pid, detail=M.counts(norm), user=user)
    return {'ok': True, 'tsl': norm, 'msg': _tr('物模型已保存：属性 {a}、服务 {b}、事件 {e}', a=len(norm['properties']), b=len(norm['services']), e=len(norm['events']))}


@router.get('/api/iot/products/{pid}/export')
def product_export(pid: int, user=Depends(perms.require('iot.thing_product.read'))):
    with db.engine.connect() as c:
        p = db.get(c, 'thing_product', pid)
        need(p, _tr('记录不存在'), 404)
    doc = M.export_doc(p)
    name = urllib.parse.quote(f"{p['code']}-thing-model.json")
    return Response(json.dumps(doc, ensure_ascii=False, indent=2), media_type='application/json',
                    headers={'Content-Disposition': f"attachment; filename*=UTF-8''{name}"})


@router.post('/api/iot/products/{pid}/import')
def product_import(pid: int, body: dict = Body(...), user=Depends(perms.require('iot.thing_product.update'))):
    """{doc: 物模型 JSON（对象或文本）, mode: replace | merge}"""
    new = M.import_doc(body.get('doc'))
    with db.engine.begin() as c:
        p = db.get(c, 'thing_product', pid)
        need(p, _tr('记录不存在'), 404)
        tsl = M.merge(M.tsl_of(p), new) if body.get('mode') == 'merge' else new
        norm = M.save_tsl(c, p, tsl, user)
        audit.audit(c, 'iot_tsl_import', 'thing_product', pid, detail={'mode': body.get('mode') or 'replace', **M.counts(norm)}, user=user)
    return {'ok': True, 'tsl': norm, 'msg': _tr('已导入：属性 {a}、服务 {b}、事件 {e}', a=len(norm['properties']), b=len(norm['services']), e=len(norm['events']))}


@router.post('/api/iot/products/import')
def product_import_new(body: dict = Body(...), user=Depends(perms.require('iot.thing_product.create'))):
    """导入一个新产品（导出的文件里带产品编码 / 名称；编码已存在时报错）。"""
    doc = body.get('doc')
    if isinstance(doc, str):
        try:
            doc = json.loads(doc)
        except ValueError:
            raise HTTPException(400, _tr('文件不是合法的 JSON'))
    tsl = M.import_doc(doc)
    meta = (doc or {}).get('product') or {}
    code = str(body.get('code') or meta.get('code') or '').strip()
    need(code, _tr('请填写产品编码'))
    with db.engine.begin() as c:
        need(not db.get(c, 'thing_product', code=code), _tr('产品编码 {c} 已存在', c=code))
        pid = db.insert(c, 'thing_product', {'code': code, 'name': body.get('name') or meta.get('name') or code, 'node_type': meta.get('node_type') or 'direct',
                                             'protocol': meta.get('protocol') if meta.get('protocol') in ('mqtt', 'tags', 'sim') else 'mqtt',
                                             'vendor': meta.get('vendor'), 'model': meta.get('model'), 'description': meta.get('description'), 'status': 'dev'})
        norm = M.save_tsl(c, db.get(c, 'thing_product', pid), tsl, user)
    return {'ok': True, 'id': pid, 'msg': _tr('已建产品 {c}：属性 {a}、服务 {b}、事件 {e}', c=code, a=len(norm['properties']), b=len(norm['services']),
                                              e=len(norm['events']))}


@router.get('/api/iot/products/{pid}/mapping')
def product_mapping(pid: int, equipment: int = 0, user=Depends(perms.require('iot.thing_product.read'))):
    """属性 → 采集点：每个属性的映射点位、按模板猜的点位、在某台设备台账上有没有这个点和它的最新值。"""
    tl = db.metadata.tables['tag_latest']
    with db.engine.connect() as c:
        p = db.get(c, 'thing_product', pid)
        need(p, _tr('记录不存在'), 404)
        tpts = M.template_points(c, p)
        if not equipment:
            d = next((x for x in db.rows(c, 'thing_device', product=pid) if x.get('equipment')), None)
            equipment = (d or {}).get('equipment') or 0
        have = {}
        if equipment:
            for tp in db.rows(c, 'tag_point', equipment=equipment):
                have.setdefault(tp['name'], {'point': tp['id'], 'datasource': tp.get('datasource'), 'address': tp.get('address'), 'rw': tp.get('rw')})
            for name, num, value, ts in c.execute(sa.select(tl.c.name, tl.c.num, tl.c.value, tl.c.ts).where(tl.c.equipment == equipment)).all():
                have.setdefault(name, {})['latest'] = {'v': num if num is not None else value, 't': _j(ts)}
        eq = db.get(c, 'equipment', equipment) if equipment else None
        dss = {d['id']: d for d in db.rows(c, 'datasource')}
    rows = []
    for x in M.tsl_of(p)['properties']:
        tag = x.get('tag')
        h = have.get(tag or D.prop_path(x)) or {}
        rows.append({'id': x['id'], 'name': x['name'], 'type': x['type'], 'unit': x.get('unit'), 'access': x.get('access'), 'tag': tag, 'wtag': x.get('wtag'),
                     'suggest': M.suggest_tag(x, tpts + [{'name': n} for n in have]) if not tag else None, 'exists': bool(h.get('point')),
                     'protocol': (dss.get(h.get('datasource')) or {}).get('protocol'), 'address': h.get('address'), 'latest': h.get('latest')})
    return {'product': p['code'], 'equipment': {'id': eq['id'], 'code': eq['code'], 'name': eq['name']} if eq else None, 'rows': rows,
            'template_points': tpts, 'equipment_points': sorted(have)}


@router.post('/api/iot/products/{pid}/mapping/auto')
def product_mapping_auto(pid: int, body: dict = Body(default={}), user=Depends(perms.require('iot.thing_product.update'))):
    """没映射的属性按设备类型模板 / 设备台账的点位自动填映射点位（只填有把握的）。"""
    with db.engine.begin() as c:
        p = db.get(c, 'thing_product', pid)
        need(p, _tr('记录不存在'), 404)
        res = product_mapping(pid, int(body.get('equipment') or 0), user)
        sug = {r['id']: r['suggest'] for r in res['rows'] if r.get('suggest')}
        need(sug, _tr('没有能自动对上的点位'))
        tsl = M.tsl_of(p)
        for x in tsl['properties']:
            if x['id'] in sug and not x.get('tag'):
                x['tag'] = sug[x['id']]
        M.save_tsl(c, p, tsl, user)
    return {'ok': True, 'filled': len(sug), 'msg': _tr('已自动映射 {n} 个属性', n=len(sug))}


@router.post('/api/iot/products/{pid}/devices/from_equipment')
def devices_from_equipment(pid: int, body: dict = Body(default={}), user=Depends(perms.require('iot.thing_device.create'))):
    """按设备台账批量建设备：{equipment: [id]}，不传 = 设备类型等于产品设备类型的全部台账设备；已经有这个产品的设备的台账跳过。"""
    et = TABLES['equipment']
    with db.engine.begin() as c:
        p = db.get(c, 'thing_product', pid)
        need(p, _tr('记录不存在'), 404)
        ids = [int(x) for x in body.get('equipment') or [] if str(x).isdigit()]
        if ids:
            eqs = db.rows(c, 'equipment', et.c.id.in_(ids))
        else:
            need(p.get('template'), _tr('产品没设设备类型：请选设备台账'))
            t = db.get(c, 'device_template', p['template'])
            eqs = db.rows(c, 'equipment', sa.or_(et.c.template == t['code'], sa.and_(et.c.template.is_(None), et.c.etype == t['code'])), order=et.c.code)
        made, skip = [], []
        for e in eqs:
            if db.get(c, 'thing_device', product=pid, equipment=e['id']):
                skip.append(e['code'])
                continue
            code = re.sub(r'[^A-Za-z0-9_.-]', '-', f"{p['code']}-{e['code']}")[:64]
            while db.get(c, 'thing_device', code=code):
                code = code[:60] + '-' + str(len(made) + 1)
            did = db.insert(c, 'thing_device', {'code': code, 'name': f"{e['name']}", 'product': pid, 'equipment': e['id'], 'location': e.get('location'), 'enabled': True})
            on_save(c, 'thing_device', did, user, 'create')
            made.append(code)
    return {'ok': True, 'made': made, 'skipped': skip, 'msg': _tr('新建 {n} 台设备，跳过 {m} 台（已有）', n=len(made), m=len(skip))}


# ───────────────────────── 设备 ─────────────────────────
def _preview(d, tsl, n=4) -> list:
    rep, _ = D.shadow(d)
    out_ = []
    for p in tsl['properties'][:n]:
        r = rep.get(p['id'])
        if r:
            out_.append({'id': p['id'], 'name': p['name'], 'text': M.display(p, r.get('v'))})
    return out_


@router.get('/api/iot/devices')
def device_list(q: str = '', state: str = '', product: int = 0, group: int = 0, user=Depends(perms.require('iot.thing_device.read'))):
    dt = TABLES['thing_device']
    with db.engine.connect() as c:
        conds = []
        if state:
            conds.append(dt.c.state == state)
        if product:
            conds.append(dt.c.product == product)
        if group:
            conds.append(dt.c.grp.in_(D.group_ids(c, group)))
        rows = attach_labels(c, 'thing_device', db.rows(c, 'thing_device', *conds, order=dt.c.code))
        prods = {p['id']: p for p in db.rows(c, 'thing_product')}
        groups = out(db.rows(c, 'thing_group', order=TABLES['thing_group'].c.code))
    items = []
    t = D.now()
    for d in rows:
        if q and q.lower() not in f"{d['code']} {d['name']} {d.get('equipment__label') or ''} {d.get('location') or ''}".lower():
            continue
        p = prods.get(d['product']) or {}
        items.append({**{k: _j(d.get(k)) for k in ('id', 'code', 'name', 'product', 'product__label', 'equipment', 'equipment__label', 'grp', 'grp__label',
                                                    'state', 'last_seen', 'fw_version', 'location', 'enabled', 'cred')},
                      'protocol': p.get('protocol'), 'age_s': D.age_s(d, t), 'preview': _preview(d, M.tsl_of(p)),
                      'pending': len(D.shadow(d)[1])})
    cnt = {}
    for d in items:
        cnt[d['state'] or 'never'] = cnt.get(d['state'] or 'never', 0) + 1
    return {'items': items, 'counts': cnt, 'groups': groups, 'products': [{'id': p['id'], 'code': p['code'], 'name': p['name']} for p in prods.values()],
            'now': _j(t)}


@router.get('/api/iot/devices/{did}')
def device_get(did: int, user=Depends(perms.require('iot.thing_device.read'))):
    ct, et, it = TABLES['thing_cmd'], TABLES['thing_event'], TABLES['thing_ota_item']
    with db.engine.connect() as c:
        d = _dev(c, did)
        attach_labels(c, 'thing_device', [d])
        p = D.product(c, d)
        tsl = M.tsl_of(p)
        rep, des = D.shadow(d)
        shadow_rows = []
        keys = {}
        from ..factory import model as FM
        eq = db.get(c, 'equipment', d['equipment']) if d.get('equipment') else None
        for x in tsl['properties']:
            r, w = rep.get(x['id']) or {}, des.get(x['id'])
            if p.get('protocol') == 'tags':
                tp, ds = C._tag_point(c, d, x.get('tag'))
                key = (tp or {}).get('ts_key') or (FM.ts_key(ds['code'], eq['code'], x['tag']) if tp and ds and eq else None)
            else:
                key = FM.ts_key(D.DS_CODE, (eq or {}).get('code') or d['code'], D.prop_path(x)) if x.get('history') is not False else None
            keys[x['id']] = key
            shadow_rows.append({**x, 'reported': r.get('v'), 'reported_t': r.get('t'), 'text': M.display(x, r.get('v')) if r else None,
                                'desired': w.get('v') if w else None, 'desired_t': (w or {}).get('t'), 'desired_by': (w or {}).get('by'),
                                'delta': bool(w) and not D._same(w.get('v'), r.get('v')), 'ts_key': key})
        evs = db.rows(c, 'thing_event', et.c.device == did, order=et.c.t.desc(), limit=30)
        cmds = db.rows(c, 'thing_cmd', ct.c.device == did, order=ct.c.id.desc(), limit=30)
        otas = attach_labels(c, 'thing_ota_item', db.rows(c, 'thing_ota_item', it.c.device == did, order=it.c.id.desc(), limit=10))
        cred = D.cred_info(c, d)
        vids = db.rows(c, 'thing_video', TABLES['thing_video'].c.device == did) + (db.rows(c, 'thing_video', TABLES['thing_video'].c.equipment == d['equipment'])
                                                                                     if d.get('equipment') else [])
        subs = attach_labels(c, 'thing_device', db.rows(c, 'thing_device', gateway=did))
        can_send = C.authorize(c, user, d, '*') if perms.can(user, C.P_SEND) else ('grant' if C.find_grant(c, user, d, '*') else None)
    topics = {k: Q.topic(d['code'], k) for k in Q.UP + Q.DOWN}
    return {'item': out([d])[0], 'product': out([p])[0] if p else None, 'tsl': tsl, 'shadow': shadow_rows, 'events': out(evs), 'commands': out(cmds),
            'ota': out(otas), 'cred': cred, 'videos': out({v['id']: v for v in vids}.values()), 'subdevices': out(subs), 'topics': topics,
            'can_command': bool(can_send) or perms.can(user, C.P_SEND), 'can_cred': perms.can(user, P_CRED), 'age_s': D.age_s(d), 'link': Q.LINK.info()}


@router.post('/api/iot/devices/{did}/cred')
def device_cred(did: int, user=Depends(perms.require(P_CRED))):
    """生成 / 轮换接入密码：明文只在这次返回。"""
    with db.engine.begin() as c:
        d = _dev(c, did)
        prod = D.product(c, d)
        need(prod and prod.get('protocol') == 'mqtt', _tr('只有“本平台 MQTT”接入的设备需要接入凭证'))
        had = D.cred_info(c, d)
        pw = D.cred_make(c, d, (user or {}).get('username'))
        audit.audit(c, 'iot_cred_rotate' if had else 'iot_cred_create', 'thing_device', did, target=f"thing_device:{d['code']}", user=user)
        cfg = Q.settings(c)
    return {'ok': True, 'username': d['code'], 'password': pw, 'client_id': d['code'], 'rotated': bool(had),
            'broker': Q.LINK.info().get('url') or secretfields.address(cfg.get('url')) or '', 'topics': {k: Q.topic(d['code'], k) for k in Q.UP + Q.DOWN},
            'msg': _tr('密码只显示这一次，请马上配置到设备上') + (_tr('；旧密码已失效') if had else '')}


@router.delete('/api/iot/devices/{did}/cred')
def device_cred_revoke(did: int, user=Depends(perms.require(P_CRED))):
    with db.engine.begin() as c:
        d = _dev(c, did)
        D.cred_revoke(c, d)
        audit.audit(c, 'iot_cred_revoke', 'thing_device', did, target=f"thing_device:{d['code']}", user=user)
    return {'ok': True, 'msg': _tr('接入凭证已吊销，设备连不上了')}


@router.post('/api/iot/devices/{did}/debug')
def device_debug(did: int, body: dict = Body(...), user=Depends(perms.require('iot.thing_device.update'))):
    """设备调试：模拟设备上报属性 {props: {…}} 或事件 {event: 标识, data: {…}}（和设备真的发上来一样走完整流程，来源记为“调试”）。"""
    with db.engine.begin() as c:
        d = _dev(c, did)
        res = {}
        if isinstance(body.get('props'), dict) and body['props']:
            res = D.report(c, d, body['props'], source='debug')
        if body.get('event'):
            res['event'] = D.event(c, db.get(c, 'thing_device', did), str(body['event'])[:48], body.get('data'), source='debug')
        need(res, _tr('没有要上报的属性或事件'))
        audit.audit(c, 'iot_debug', 'thing_device', did, detail=body, user=user)
    D.flush_feed()
    return {'ok': True, **res, 'msg': _tr('已模拟上报')}


@router.delete('/api/iot/devices/{did}/desired/{ident}')
def device_desired_clear(did: int, ident: str, user=Depends(perms.require('iot.thing_device.update'))):
    with db.engine.begin() as c:
        d = _dev(c, did)
        D.clear_desired(c, d, ident)
        audit.audit(c, 'iot_desired_clear', 'thing_device', did, detail={'identifier': ident}, user=user)
    return {'ok': True}


# ───────────────────────── 指令 ─────────────────────────
@router.post('/api/iot/commands/prepare')
def cmd_prepare(body: dict = Body(...), user=Depends(principal)):
    """第一步：{device, kind: set|invoke, identifier, params} → 预览 + 确认令牌。"""
    with db.engine.connect() as c:
        d = _dev(c, int(body.get('device') or 0))
        return C.prepare(c, user, d, body.get('kind') or 'set', str(body.get('identifier') or ''), body.get('params') or {})


@router.post('/api/iot/commands')
def cmd_send(body: dict = Body(...), user=Depends(principal)):
    """第二步：同样的内容 + confirm（预览给的令牌）→ 下发，返回指令记录。"""
    with db.engine.begin() as c:
        d = _dev(c, int(body.get('device') or 0))
        cmd = C.execute(c, d, body.get('kind') or 'set', str(body.get('identifier') or ''), body.get('params') or {}, user=user,
                        source='api' if user.get('apikey') else 'ui', confirm=body.get('confirm'))
    if cmd['status'] == 'pending':
        cmd = C.dispatch(cmd['id'])
    return {'ok': cmd['status'] not in ('failed',), 'cmd': out([cmd])[0],
            'msg': _tr('指令 {c}：{s}', c=cmd['code'], s={'sent': _tr('已下发，等待设备确认'), 'acked': _tr('设备已确认'), 'failed': _tr('下发失败')}.get(cmd['status'], cmd['status']))
            + (_tr('（{e}）', e=cmd.get('error')) if cmd.get('error') else '')}


@router.get('/api/iot/commands')
def cmd_list(device: int = 0, status: str = '', limit: int = 100, user=Depends(perms.require('iot.thing_cmd.read'))):
    ct = TABLES['thing_cmd']
    conds = []
    if device:
        conds.append(ct.c.device == device)
    if status:
        conds.append(ct.c.status == status)
    with db.engine.connect() as c:
        rows = attach_labels(c, 'thing_cmd', db.rows(c, 'thing_cmd', *conds, order=ct.c.id.desc(), limit=max(1, min(500, limit))))
        cnt = C.summary_counts(c)
        live = C.live_write_on(c)
    return {'items': out(rows), 'counts': cnt, 'live_write': live}


@router.get('/api/iot/commands/{code}')
def cmd_get(code: str, user=Depends(perms.require('iot.thing_cmd.read'))):
    with db.engine.connect() as c:
        r = db.get(c, 'thing_cmd', code=code)
        need(r, _tr('记录不存在'), 404)
        attach_labels(c, 'thing_cmd', [r])
    return {'item': out([r])[0]}


# ───────────────────────── OTA ─────────────────────────
@router.post('/api/iot/firmware/{fid}/file')
async def fw_upload(fid: int, request: Request, user=Depends(perms.require('iot.thing_firmware.update'))):
    from ..impl.api import _upload_body
    name, data, _ = await _upload_body(request)
    with db.engine.begin() as c:
        fw = db.get(c, 'thing_firmware', fid)
        need(fw, _tr('记录不存在'), 404)
        res = O.save_file(c, fw, name, data)
        audit.audit(c, 'iot_fw_upload', 'thing_firmware', fid, detail=res, user=user)
    return {'ok': True, **res, 'msg': _tr('已上传 {n}（{s} 字节）', n=res['file_name'], s=res['size'])}


@router.get('/api/iot/firmware/{fid}/file')
def fw_download(fid: int, user=Depends(perms.require('iot.thing_firmware.read'))):
    with db.engine.connect() as c:
        fw = db.get(c, 'thing_firmware', fid)
    p = O.fw_path(fw)
    need(p, _tr('文件不存在'), 404)
    with open(p, 'rb') as f:
        data = f.read()
    return Response(data, media_type='application/octet-stream',
                    headers={'Content-Disposition': f"attachment; filename*=UTF-8''{urllib.parse.quote(fw.get('file_name') or 'firmware.bin')}"})


@router.get('/api/iot/ota/dl/{token}')
def ota_download(token: str):
    """设备下载固件（不用登录；令牌只对一台设备的一次升级有效，明细结束后失效）。"""
    if not re.fullmatch(r'[A-Za-z0-9_-]{16,64}', token or ''):
        raise HTTPException(404, _tr('链接无效'))
    with db.engine.begin() as c:
        it = db.get(c, 'thing_ota_item', token=token)
        if not it or it['state'] in O.DONE:
            raise HTTPException(404, _tr('链接无效或升级已结束'))
        fw = O.firmware_of_item(c, it)
        p = O.fw_path(fw)
        if not p:
            raise HTTPException(404, _tr('文件不存在'))
        if it['state'] == 'notified':
            db.update(c, 'thing_ota_item', it['id'], {'state': 'downloading', 'reported_at': O.wall(), 'msg': _tr('设备开始下载')}, raw=True)
    with open(p, 'rb') as f:
        data = f.read()
    return Response(data, media_type='application/octet-stream', headers={'X-SHA256': fw['sha256'], 'X-Version': str(fw['version'])})


@router.get('/api/iot/ota')
def ota_list(user=Depends(perms.require('iot.thing_ota.read'))):
    with db.engine.connect() as c:
        tasks = attach_labels(c, 'thing_ota', db.rows(c, 'thing_ota', order=TABLES['thing_ota'].c.id.desc(), limit=100))
        fws = attach_labels(c, 'thing_firmware', db.rows(c, 'thing_firmware', order=TABLES['thing_firmware'].c.id.desc()))
    return {'tasks': out(tasks), 'firmware': out(fws)}


@router.get('/api/iot/ota/{tid}')
def ota_get(tid: int, user=Depends(perms.require('iot.thing_ota.read'))):
    with db.engine.connect() as c:
        t = db.get(c, 'thing_ota', tid)
        need(t, _tr('记录不存在'), 404)
        attach_labels(c, 'thing_ota', [t])
        items = attach_labels(c, 'thing_ota_item', db.rows(c, 'thing_ota_item', task=tid, order=TABLES['thing_ota_item'].c.id))
    for it in items:
        it.pop('token', None)
    return {'item': out([t])[0], 'items': out(items)}


@router.post('/api/iot/ota/{tid}/{act}')
def ota_act(tid: int, act: str, body: dict = Body(default={}), user=Depends(perms.require('iot.thing_ota.update'))):
    with db.engine.begin() as c:
        t = db.get(c, 'thing_ota', tid)
        need(t, _tr('记录不存在'), 404)
        if act == 'start':
            r = O.start(c, t, user)
            return {'ok': True, **r, 'msg': _tr('已开始：{n} 台设备，已通知 {m} 台（离线的上线后通知）', n=r['devices'], m=r['notified'])
                    + (_tr('；已经是目标版本、跳过：{v}', v=_tr('、').join(r['skipped'])) if r['skipped'] else '')}
        if act == 'cancel':
            need(t['status'] == 'running', _tr('只有升级中的任务能取消'))
            n = O.cancel(c, t, user)
            return {'ok': True, 'msg': _tr('已取消 {n} 台', n=n)}
        if act == 'retry':
            n = O.retry(c, t, [int(x) for x in body.get('items') or [] if str(x).isdigit()], user)
            need(n, _tr('没有失败 / 超时 / 已取消的设备'))
            return {'ok': True, 'msg': _tr('已重新安排 {n} 台', n=n)}
    raise HTTPException(404, _tr('没有这个操作'))


# ───────────────────────── 场景联动 ─────────────────────────
def _rule_out(c, r) -> dict:
    conds = db.rows(c, 'eval_cond', rule=r['id'], order=TABLES['eval_cond'].c.seq)
    attach_labels(c, 'eval_rule', [r])
    return {**out([r])[0], 'conds': out(conds)}


@router.get('/api/iot/linkage')
def linkage_list(user=Depends(perms.require('phm.eval_rule.read'))):
    rt, ft = TABLES['eval_rule'], TABLES['rule_fire']
    with db.engine.connect() as c:
        rules = db.rows(c, 'eval_rule', sa.or_(rt.c.linkage.is_(True), rt.c.thing_product.isnot(None), rt.c.thing_device.isnot(None),
                                               rt.c.thing_group.isnot(None)), order=rt.c.code)
        items = [_rule_out(c, r) for r in rules]
        fires = attach_labels(c, 'rule_fire', db.rows(c, 'rule_fire', ft.c.rule.in_([r['id'] for r in rules] or [-1]), order=ft.c.t.desc(), limit=50))
        chans = [{'id': x['id'], 'code': x['code'], 'name': x['name']} for x in db.rows(c, 'msg_channel') if x.get('status') == 'active']
    return {'items': items, 'fires': out(fires), 'channels': chans}


@router.post('/api/iot/linkage')
def linkage_create(body: dict = Body(...), user=Depends(perms.require('phm.eval_rule.create'))):
    with db.engine.begin() as c:
        rid = L.save(c, body)
        r = _rule_out(c, db.get(c, 'eval_rule', rid))
    return {'ok': True, 'id': rid, 'item': r, 'msg': _tr('已保存规则 {c}（草稿，启用后生效）', c=r['code'])}


@router.put('/api/iot/linkage/{rid}')
def linkage_update(rid: int, body: dict = Body(...), user=Depends(perms.require('phm.eval_rule.update'))):
    with db.engine.begin() as c:
        L.save(c, body, rid)
        r = _rule_out(c, db.get(c, 'eval_rule', rid))
    return {'ok': True, 'id': rid, 'item': r, 'msg': _tr('已保存')}


@router.post('/api/iot/linkage/{rid}/run')
def linkage_run(rid: int, body: dict = Body(default={}), user=Depends(perms.require('phm.eval_rule.update'))):
    """手动触发一次（演示 / 调试）：{device?}；不看触发方式和冷却，附加条件照样要满足。"""
    with db.engine.begin() as c:
        r = db.get(c, 'eval_rule', rid)
        need(r, _tr('记录不存在'), 404)
        dev = db.get(c, 'thing_device', int(body['device'])) if str(body.get('device') or '').isdigit() else None
        if dev is None and L.has_iot_target(r):
            devs = D.devices_of(c, product=r.get('thing_product'), device=r.get('thing_device'), group=r.get('thing_group'))
            dev = devs[0] if devs else None
        fid = L.fire_now(c, r, dev, _tr('手动触发（{u}）', u=(user or {}).get('username') or ''), manual=True)
        audit.audit(c, 'iot_linkage_run', 'eval_rule', rid, detail={'device': (dev or {}).get('code'), 'fired': bool(fid)}, user=user)
        f = attach_labels(c, 'rule_fire', [db.get(c, 'rule_fire', fid)]) if fid else []
    return {'ok': True, 'fired': bool(fid), 'fire': out(f)[0] if f else None,
            'msg': _tr('已触发') if fid else _tr('没有触发（附加条件不满足）')}


# ───────────────────────── 视频通道 ─────────────────────────
@router.get('/api/iot/videos')
def videos(user=Depends(perms.require('iot.thing_video.read'))):
    with db.engine.connect() as c:
        rows = attach_labels(c, 'thing_video', db.rows(c, 'thing_video', order=(TABLES['thing_video'].c.sort, TABLES['thing_video'].c.code)))
        hls = db.setting(c, 'iot_hls_js') or HLS_JS
        flv = db.setting(c, 'iot_flv_js') or FLV_JS
    return {'items': out(rows), 'player': {'hls_js': hls, 'flv_js': flv}}


# ───────────────────────── 接入设置 / broker 认证钩子 ─────────────────────────
@router.get('/api/iot/access')
def access_get(request: Request, user=Depends(perms.require('iot.thing_device.read'))):
    with db.engine.connect() as c:
        vals = {k: secretfields.setting_value(k, db.setting(c, k) or '') for k in ACCESS_KEYS}
        devs = c.execute(sa.select(sa.func.count()).select_from(TABLES['thing_device'])).scalar()
        from ..schema_iot import T_
        creds = c.execute(sa.select(sa.func.count()).select_from(T_['thing_cred'])).scalar()
    base = str(request.base_url).rstrip('/')
    pre = Q.norm_prefix(vals['iot_topic_prefix'] or 'mom/')
    return {'settings': vals, 'defaults': {'iot_topic_prefix': 'mom/', 'iot_broker_bind': '0.0.0.0', 'iot_live_write': '1', 'iot_hls_js': HLS_JS, 'iot_flv_js': FLV_JS},
            'link': Q.LINK.info(), 'devices': devs, 'credentials': creds, 'can_manage': perms.can(user, P_ACCESS),
            'hooks': {'auth': f'{base}/api/iot/mqtt/auth', 'acl': f'{base}/api/iot/mqtt/acl'},
            'topics': {'up': {k: f'{pre}<device>/{k}' for k in Q.UP}, 'down': {k: f'{pre}<device>/{k}' for k in Q.DOWN}}}


@router.put('/api/iot/access')
def access_put(body: dict = Body(...), user=Depends(perms.require(P_ACCESS))):
    with db.engine.begin() as c:
        changed = {}
        for k in ACCESS_KEYS:
            if k not in body:
                continue
            v = '' if body[k] is None else str(body[k]).strip()
            if k in ('iot_mqtt_password', 'iot_hook_token') and v == '******':
                continue
            try:
                if secretfields.keep('setting', 'value', v, db.setting(c, k) or ''):          # 地址里的密码是遮住的，没改就原样带回来
                    continue
            except ValueError as ex:
                raise HTTPException(400, str(ex))
            if k == 'iot_broker_port' and v:
                need(v.isdigit() and 0 <= int(v) <= 65535, _tr('端口要在 0–65535'))
                need(int(v) not in (8900, 8910, 8911, 8800), _tr('这个端口给别的服务用了'))
            if k == 'iot_topic_prefix':
                v = Q.norm_prefix(v or 'mom/')
                need(not any(ch in v for ch in '+#'), _tr('主题前缀不能有通配符'))
            if (db.setting(c, k) or '') != v:
                db.set_setting(c, k, v, _tr('物联网平台接入设置'))
                changed[k] = secretfields.setting_value(k, v)
        audit.audit(c, 'iot_access', 'setting', None, detail=changed, target='iot_access', user=user)
    Q._cfg['at'] = 0
    Q.LINK.restart_threadsafe()
    return {'ok': True, 'changed': list(changed), 'msg': _tr('已保存；平台 MQTT 连接正在按新设置重连')}


def _hook_ok(request: Request) -> bool:
    with db.engine.connect() as c:
        tok = db.setting(c, 'iot_hook_token') or ''
    return not tok or hmac.compare_digest(request.headers.get('x-iot-hook-token') or request.query_params.get('token') or '', tok)


async def _hook_body(request: Request) -> dict:
    """JSON 或表单（application/x-www-form-urlencoded，自己解析：不依赖 python-multipart）。"""
    raw = await request.body()
    if request.headers.get('content-type', '').startswith('application/json'):
        try:
            d = json.loads(raw or b'{}')
            return d if isinstance(d, dict) else {}
        except ValueError:
            return {}
    return {k: v[0] for k, v in urllib.parse.parse_qs(raw.decode('utf-8', 'replace')).items()}


def _hook_reply(request, allow: bool):
    if request.query_params.get('mode') == 'status':          # mosquitto-go-auth：200 = 允许，403 = 拒绝
        return JSONResponse({'ok': allow}, status_code=200 if allow else 403)
    return JSONResponse({'result': 'allow' if allow else 'deny'})    # EMQX HTTP 认证 / 授权


@router.post('/api/iot/mqtt/auth')
async def mqtt_auth(request: Request):
    """外部 broker 的 HTTP 认证钩子：{username, password, clientid}。"""
    if not _hook_ok(request):
        return JSONResponse({'result': 'deny'}, status_code=401)
    b = await _hook_body(request)
    import asyncio
    d = await asyncio.to_thread(D.cred_check, str(b.get('username') or ''), b.get('password'))
    return _hook_reply(request, d is not None)


@router.post('/api/iot/mqtt/acl')
async def mqtt_acl(request: Request):
    """外部 broker 的 HTTP 授权钩子：{username, topic, action: publish|subscribe（mosquitto-go-auth：acc 1 读 / 2 写 / 4 订阅）}。"""
    if not _hook_ok(request):
        return JSONResponse({'result': 'deny'}, status_code=401)
    b = await _hook_body(request)
    act = str(b.get('action') or '').lower()
    if not act and b.get('acc') is not None:
        act = 'publish' if str(b.get('acc')) == '2' else 'subscribe'
    return _hook_reply(request, Q.acl_ok(str(b.get('username') or ''), str(b.get('topic') or ''), 'publish' if act in ('publish', 'pub') else 'subscribe'))


# ───────────────────────── 外部物联网平台对接 ─────────────────────────
@router.get('/api/iot/external')
def external(user=Depends(perms.require('iot.iot_platform.read'))):
    with db.engine.connect() as c:
        pfs = db.rows(c, 'iot_platform', order=TABLES['iot_platform'].c.code)
        res = []
        for p in pfs:
            cnt = {}
            for e in ('iot_category', 'iot_product', 'iot_device', 'iot_group', 'iot_alert', 'iot_firmware'):
                t = TABLES[e]
                cnt[e] = c.execute(sa.select(sa.func.count()).select_from(t).where(t.c.platform == p['id'])).scalar()
            d = TABLES['iot_device']
            cnt['mapped'] = c.execute(sa.select(sa.func.count()).select_from(d).where(d.c.platform == p['id'], d.c.equipment.isnot(None))).scalar()
            cnt['online'] = c.execute(sa.select(sa.func.count()).select_from(d).where(d.c.platform == p['id'], d.c.status == 'online')).scalar()
            p['base_url'] = secretfields.address(p.get('base_url'))
            res.append({**{k: _j(p.get(k)) for k in ('id', 'code', 'name', 'ptype', 'base_url', 'enabled', 'poll_s', 'last_sync', 'last_poll', 'status')}, 'counts': cnt})
    from ..schema import BY_NAME
    ptypes = next((f.enum for f in BY_NAME['iot_platform'].fields if f.name == 'ptype'), {})
    return {'items': res, 'types': {k: _tr(v) for k, v in (ptypes or {}).items()}}


# ───────────────────────── 组态：设备属性绑定 ─────────────────────────
def scada_values(c, widgets: list) -> tuple[dict, dict]:
    """组态控件绑定物联网设备属性（props.device + props.prop）：返回 ({"dev:<id>|<属性>": {value, ts, text}}, {"<控件 id>": [[t, v]…]})。"""
    from .. import ts
    vals, series, devs, prods = {}, {}, {}, {}
    for w in widgets:
        p = w.get('props') if isinstance(w.get('props'), dict) else {}
        did, pid = p.get('device'), p.get('prop')
        if not str(did or '').isdigit() or not pid:
            continue
        did = int(did)
        d = devs.get(did) or devs.setdefault(did, db.get(c, 'thing_device', did) or {})
        if not d:
            continue
        prod = prods.get(d['product']) or prods.setdefault(d['product'], D.product(c, d) or {})
        _, x = M.find(M.tsl_of(prod), pid)
        rep, _ = D.shadow(d)
        r = rep.get(pid) or {}
        vals[f'dev:{did}|{pid}'] = {'value': r.get('v'), 'ts': r.get('t'), 'text': M.display(x or {}, r.get('v')) if r else None, 'state': d.get('state'),
                                    'unit': (x or {}).get('unit')}
        if w.get('type') == 'chart' and x:
            from ..factory import model as FM
            eq = db.get(c, 'equipment', d['equipment']) if d.get('equipment') else None
            if prod.get('protocol') == 'tags':
                tp, _ds = C._tag_point(c, d, x.get('tag'))
                key = (tp or {}).get('ts_key')
            else:
                key = FM.ts_key(D.DS_CODE, (eq or {}).get('code') or d['code'], D.prop_path(x))
            hrs = float(p.get('hours') or 2)
            pts = []
            if key:
                try:
                    t1 = D.now()
                    if hrs > 12:
                        pts = [[q['bucket'], q['avg']] for q in ts.rollup(key, t1 - timedelta(hours=hrs), t1, '1h')]
                    else:
                        pts = [[q['ts'], q['value']] for q in ts.raw(key, t1 - timedelta(hours=hrs), t1 + timedelta(seconds=1), limit=2000)]
                except (KeyError, ValueError):
                    pts = []
            series[w.get('id') or f'dev:{did}|{pid}'] = pts
    return vals, series
