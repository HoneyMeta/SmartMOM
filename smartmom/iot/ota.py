"""OTA 固件升级：固件包（产品 + 版本 + 文件 + SHA-256）→ 升级任务（指定设备 / 设备分组 / 产品全部设备）→ 每台一条明细。

开始任务：每台设备一个随机下载令牌，在线设备马上通知（本平台 MQTT：<前缀><设备>/ota {"task", "version", "url", "size", "sha256"}；
模拟器：开始模拟进度），离线设备等它上线再通知。设备上报 <前缀><设备>/ota/progress {"task": 令牌, "state", "progress", "msg", "version"}；
成功后设备的固件版本改成目标版本。超过“单台超时 min”没有进展的明细算超时；失败 / 超时的在“失败重试次数”内自动重试（重新通知）。
取消：还没结束的明细都改成已取消，并通知设备（{"task", "cancel": true}）。下载地址 /api/iot/ota/dl/<令牌>（不用登录，令牌只对这一台、这次任务有效）。
采集点表接入的设备（OPC UA / Modbus）不支持 OTA。
"""
from ..i18n import _tr
import hashlib
import logging
import os
import re
import secrets

import sqlalchemy as sa
from fastapi import HTTPException

from .. import audit, db
from ..schema import TABLES
from . import devices as D

log = logging.getLogger('mes.iot.ota')
DONE = ('success', 'failed', 'cancelled', 'timeout')
ACTIVE = ('pending', 'notified', 'downloading', 'installing')
MAX_MB = 64


def wall():
    return db.clock_wall()


def fw_dir():
    d = os.path.join(db.DATA, 'iot_firmware')
    os.makedirs(d, exist_ok=True)
    return d


def fw_path(fw) -> str | None:
    if not fw or not fw.get('sha256'):
        return None
    p = os.path.join(fw_dir(), f"{fw['id']}_{fw['sha256'][:16]}.bin")
    return p if os.path.isfile(p) else None


def save_file(c, fw, name, data: bytes) -> dict:
    if fw.get('status') != 'draft':
        raise HTTPException(400, _tr('只有“待发布”的固件包能换文件'))
    if not data:
        raise HTTPException(400, _tr('文件是空的'))
    if len(data) > MAX_MB * 1024 * 1024:
        raise HTTPException(413, _tr('固件文件太大（最多 {n} MB）', n=MAX_MB))
    sha = hashlib.sha256(data).hexdigest()
    for f in os.listdir(fw_dir()):
        if f.startswith(f"{fw['id']}_"):
            os.remove(os.path.join(fw_dir(), f))
    with open(os.path.join(fw_dir(), f"{fw['id']}_{sha[:16]}.bin"), 'wb') as f:
        f.write(data)
    safe = re.sub(r'[\\/:*?"<>|]', '_', os.path.basename(name or 'firmware.bin'))[:120]
    db.update(c, 'thing_firmware', fw['id'], {'file_name': safe, 'size': len(data), 'sha256': sha}, raw=True)
    return {'file_name': safe, 'size': len(data), 'sha256': sha}


def release(c, fw, user=None):
    if not fw.get('sha256') or not fw_path(fw):
        raise HTTPException(400, _tr('先上传固件文件'))
    dup = db.rows(c, 'thing_firmware', TABLES['thing_firmware'].c.product == fw['product'], TABLES['thing_firmware'].c.version == fw['version'],
                  TABLES['thing_firmware'].c.status == 'released', TABLES['thing_firmware'].c.id != fw['id'], limit=1)
    if dup:
        raise HTTPException(400, _tr('这个产品已经有已发布的 {v} 版本固件', v=fw['version']))
    db.update(c, 'thing_firmware', fw['id'], {'status': 'released', 'released_at': wall()}, raw=True)


def firmware_of_item(c, it):
    task = db.get(c, 'thing_ota', it['task'])
    return db.get(c, 'thing_firmware', task['firmware']) if task else None


def targets(c, task) -> list[dict]:
    fw = db.get(c, 'thing_firmware', task['firmware'])
    if task.get('scope') == 'group':
        if not task.get('grp'):
            raise HTTPException(400, _tr('请选设备分组'))
        devs = D.devices_of(c, group=task['grp'])
    elif task.get('scope') == 'product':
        devs = D.devices_of(c, product=fw['product'])
    else:
        ids = [int(x) for x in (task.get('devices') or []) if str(x).isdigit()]
        devs = [d for d in (db.get(c, 'thing_device', i) for i in ids) if d]
    return [d for d in devs if d['product'] == fw['product']]


def start(c, task, user=None) -> dict:
    """开始（或重新开始草稿）任务：建明细，在线的马上通知。"""
    if task['status'] != 'draft':
        raise HTTPException(400, _tr('只有草稿状态的任务能开始'))
    fw = db.get(c, 'thing_firmware', task['firmware'])
    if not fw or fw['status'] != 'released':
        raise HTTPException(400, _tr('固件包还没发布'))
    prod = db.get(c, 'thing_product', fw['product'])
    if prod.get('protocol') == 'tags':
        raise HTTPException(400, _tr('采集点表接入的设备不支持 OTA 升级'))
    devs = targets(c, task)
    if not devs:
        raise HTTPException(400, _tr('没有符合条件的设备（设备要属于固件包的产品）'))
    same = [d for d in devs if str(d.get('fw_version') or '') == str(fw['version'])]          # 已经是目标版本的跳过
    devs = [d for d in devs if d not in same]
    if not devs:
        raise HTTPException(400, _tr('这些设备已经是 {v} 版本', v=fw['version']))
    busy = []
    it_t = TABLES['thing_ota_item']
    for d in devs:
        if db.rows(c, 'thing_ota_item', it_t.c.device == d['id'], it_t.c.state.in_(ACTIVE), limit=1):
            busy.append(d['code'])
    if busy:
        raise HTTPException(400, _tr('这些设备还有没结束的升级：{v}', v=_tr('、').join(busy[:10])))
    for d in devs:
        db.insert(c, 'thing_ota_item', {'task': task['id'], 'device': d['id'], 'from_ver': d.get('fw_version'), 'to_ver': fw['version'], 'state': 'pending',
                                         'progress': 0, 'attempts': 0, 'token': secrets.token_urlsafe(18)}, raw=True)
    db.update(c, 'thing_ota', task['id'], {'status': 'running', 'started_at': wall(), 'product': fw['product'], 'total': len(devs)}, raw=True)
    audit.audit(c, 'iot_ota_start', 'thing_ota', task['id'], detail={'firmware': fw['code'], 'version': fw['version'], 'devices': len(devs)}, user=user)
    n = notify_pending(c, task['id'])
    recount(c, task['id'])
    return {'devices': len(devs), 'notified': n, 'skipped': [d['code'] for d in same]}


def _notify(c, it, dev, fw, prod) -> bool:
    from . import mqtt, sim
    if prod.get('protocol') == 'sim':
        sim.ota_start(it['id'])
        ok = True
    else:
        base = (db.setting(c, 'iot_public_url') or '').rstrip('/')
        ok, why = mqtt.publish(mqtt.topic(dev['code'], 'ota'), {'task': it['token'], 'version': fw['version'], 'size': fw.get('size'), 'sha256': fw.get('sha256'),
                                                                 'url': f"{base}/api/iot/ota/dl/{it['token']}", 'name': fw.get('file_name')}, qos=1)
        if not ok:
            db.update(c, 'thing_ota_item', it['id'], {'msg': str(why)[:190]}, raw=True)
            return False
    db.update(c, 'thing_ota_item', it['id'], {'state': 'notified', 'notified_at': wall(), 'attempts': (it.get('attempts') or 0) + 1,
                                              'msg': _tr('已通知设备')}, raw=True)
    return True


def notify_pending(c, task_id=None) -> int:
    """待通知的明细：设备在线就通知。"""
    it_t = TABLES['thing_ota_item']
    conds = [it_t.c.state == 'pending']
    if task_id:
        conds.append(it_t.c.task == task_id)
    n = 0
    cache = {}
    for it in db.rows(c, 'thing_ota_item', *conds, order=it_t.c.id, limit=200):
        task = cache.get(('t', it['task'])) or cache.setdefault(('t', it['task']), db.get(c, 'thing_ota', it['task']))
        if not task or task['status'] != 'running':
            continue
        fw = cache.get(('f', task['firmware'])) or cache.setdefault(('f', task['firmware']), db.get(c, 'thing_firmware', task['firmware']))
        dev = db.get(c, 'thing_device', it['device'])
        if not dev or dev.get('state') != 'online':
            continue
        prod = cache.get(('p', dev['product'])) or cache.setdefault(('p', dev['product']), db.get(c, 'thing_product', dev['product']))
        n += _notify(c, it, dev, fw, prod)
    return n


def on_progress(c, dev_id, token, state, progress=None, msg=None, version=None) -> bool:
    """设备上报升级进度（MQTT / 模拟器）。令牌对上这台设备、明细没结束的才算。"""
    it = db.get(c, 'thing_ota_item', token=str(token or ''))
    if not it or it['device'] != dev_id or it['state'] in DONE:
        return False
    state = state if state in ('downloading', 'installing', 'success', 'failed') else 'downloading'
    vals = {'state': state, 'reported_at': wall()}
    if progress is not None:
        try:
            vals['progress'] = max(0, min(100, int(float(progress))))
        except (TypeError, ValueError):
            pass
    if state == 'success':
        vals.update(progress=100, finished_at=wall(), msg=msg or _tr('升级成功'))
        dev = db.get(c, 'thing_device', dev_id)
        db.update(c, 'thing_device', dev_id, {'fw_version': version or it.get('to_ver')}, raw=True)
        D.event(c, dev, '$ota', {'version': version or it.get('to_ver'), 'from': it.get('from_ver')}, source='ota', level='info')
    elif state == 'failed':
        vals.update(msg=(msg or _tr('设备报告失败'))[:190])
    elif msg:
        vals['msg'] = str(msg)[:190]
    db.update(c, 'thing_ota_item', it['id'], vals, raw=True)
    if state == 'failed':
        _retry_or_fail(c, {**it, **vals})
    recount(c, it['task'])
    return True


def _retry_or_fail(c, it):
    task = db.get(c, 'thing_ota', it['task'])
    if task and task['status'] == 'running' and (it.get('attempts') or 0) <= (task.get('max_retry') or 0):
        db.update(c, 'thing_ota_item', it['id'], {'state': 'pending', 'progress': 0, 'msg': _tr('第 {n} 次失败，等待重试：{m}', n=it.get('attempts') or 1,
                                                                                         m=it.get('msg') or '')[:190]}, raw=True)
        return True
    if it['state'] != 'failed' and it['state'] != 'timeout':
        db.update(c, 'thing_ota_item', it['id'], {'state': 'failed', 'finished_at': wall()}, raw=True)
    elif not it.get('finished_at'):
        db.update(c, 'thing_ota_item', it['id'], {'finished_at': wall()}, raw=True)
    return False


def check_timeouts(c, t=None) -> int:
    t = t or wall()
    it_t = TABLES['thing_ota_item']
    n = 0
    for it in db.rows(c, 'thing_ota_item', it_t.c.state.in_(('notified', 'downloading', 'installing'))):
        task = db.get(c, 'thing_ota', it['task'])
        last = it.get('reported_at') or it.get('notified_at')
        if task and last and (t - last).total_seconds() > (task.get('timeout_min') or 30) * 60:
            db.update(c, 'thing_ota_item', it['id'], {'state': 'timeout', 'msg': _tr('{m} 分钟没有进展', m=task.get('timeout_min') or 30)}, raw=True)
            _retry_or_fail(c, {**it, 'state': 'timeout'})
            recount(c, it['task'])
            n += 1
    return n


def retry(c, task, item_ids=None, user=None) -> int:
    """手动重试：失败 / 超时 / 已取消的明细回到待通知（任务回到升级中）。"""
    it_t = TABLES['thing_ota_item']
    conds = [it_t.c.task == task['id'], it_t.c.state.in_(('failed', 'timeout', 'cancelled'))]
    if item_ids:
        conds.append(it_t.c.id.in_(item_ids))
    rows = db.rows(c, 'thing_ota_item', *conds)
    for it in rows:
        db.update(c, 'thing_ota_item', it['id'], {'state': 'pending', 'progress': 0, 'finished_at': None, 'msg': _tr('手动重试'),
                                                  'token': secrets.token_urlsafe(18)}, raw=True)
    if rows:
        db.update(c, 'thing_ota', task['id'], {'status': 'running', 'finished_at': None}, raw=True)
        audit.audit(c, 'iot_ota_retry', 'thing_ota', task['id'], detail={'items': len(rows)}, user=user)
        notify_pending(c, task['id'])
        recount(c, task['id'])
    return len(rows)


def cancel(c, task, user=None) -> int:
    from . import mqtt
    it_t = TABLES['thing_ota_item']
    n = 0
    for it in db.rows(c, 'thing_ota_item', it_t.c.task == task['id'], it_t.c.state.in_(ACTIVE)):
        if it['state'] != 'pending':
            dev = db.get(c, 'thing_device', it['device'])
            prod = db.get(c, 'thing_product', dev['product']) if dev else None
            if dev and prod and prod.get('protocol') == 'mqtt':
                mqtt.publish(mqtt.topic(dev['code'], 'ota'), {'task': it['token'], 'cancel': True}, qos=1)
        db.update(c, 'thing_ota_item', it['id'], {'state': 'cancelled', 'finished_at': wall(), 'msg': _tr('任务已取消')}, raw=True)
        n += 1
    db.update(c, 'thing_ota', task['id'], {'status': 'cancelled', 'finished_at': wall()}, raw=True)
    audit.audit(c, 'iot_ota_cancel', 'thing_ota', task['id'], detail={'items': n}, user=user)
    recount(c, task['id'])
    return n


def recount(c, task_id):
    it_t = TABLES['thing_ota_item']
    cnt = {s: n for s, n in c.execute(sa.select(it_t.c.state, sa.func.count()).where(it_t.c.task == task_id).group_by(it_t.c.state)).all()}
    task = db.get(c, 'thing_ota', task_id)
    tot = sum(cnt.values())
    ok, bad = cnt.get('success', 0), cnt.get('failed', 0) + cnt.get('timeout', 0)
    run = sum(cnt.get(s, 0) for s in ACTIVE)
    vals = {'total': tot, 'ok': ok, 'failed': bad, 'running': run}
    if task and task['status'] == 'running' and run == 0 and tot:
        vals.update(status='done', finished_at=wall())
    db.update(c, 'thing_ota', task_id, vals, raw=True)
