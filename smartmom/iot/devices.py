"""设备：上报（设备影子 reported）、期望值（desired）、在线 / 离线（按数据新鲜度）、设备事件、接入凭证、分组计数、采集点。

- 设备影子：thing_device.reported = {属性: {"v": 值, "t": 时间}}；desired = {属性: {"v", "t", "by", "cmd"}}。上报值等于期望值时期望值自动清掉（收敛）；
  设备重新上线时把没收敛的期望值重发一次（commands.sync_desired）。键以 $ 开头的是平台内部的（$conn = MQTT 遗嘱 / 状态消息）。
- 在线判定：启用的设备最近一次上报距现在不超过产品的“离线判定 s”就是在线；从没上报过是“未激活”。采集点表接入的设备，最近上报取映射采集点的最新值时间。
  时间统一用数据时钟（db.clock：有采集数据时跟数据时间走），和设备监控、报警口径一致。
- 本平台 MQTT / 模拟器接入、又关联了设备台账的设备：每个要存历史的属性在“物联网平台”数据源（IOT）下有一个采集点（点位路径 = 属性的映射点位或标识符），
  上报值经采集入库（ingest）→ 最新值、时序、运行状态 / 电能 / 产量等语义和告警规则都和别的协议一样。
- 接入凭证：用户名 = 设备编码，密码随机生成，只存 PBKDF2-SHA256 哈希（thing_cred），明文只在生成 / 轮换时返回一次。
"""
from ..i18n import _tr
import hashlib
import hmac
import logging
import secrets
import threading
import time
from datetime import datetime, timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..db import clock
from ..schema import TABLES
from . import model as M

log = logging.getLogger('mes.iot')
DS_CODE = 'IOT'
PBKDF2_ITER = 120_000
STATE_HOOKS: list = []       # fn(conn, 设备, 旧状态, 新状态)：上线 / 离线（场景联动、影子同步）
EVENT_HOOKS: list = []       # fn(conn, 设备, 事件标识, 数据, 事件 id)：设备事件（场景联动）
REPORT_HOOKS: list = []      # fn(conn, 设备, 本次上报 {属性: 值})：上报之后（指令回读确认）
_auth_cache: dict = {}
_lock = threading.Lock()


def now():
    return clock.now()


def jsonv(v):
    if isinstance(v, (int, float, bool, str)) or v is None:
        return v
    return str(v)


def product(c, dev_or_id) -> dict | None:
    pid = dev_or_id.get('product') if isinstance(dev_or_id, dict) else dev_or_id
    return db.get(c, 'thing_product', pid) if pid else None


def get_device(c, key) -> dict | None:
    if isinstance(key, int) or (isinstance(key, str) and key.isdigit() and not db.get(c, 'thing_device', code=key)):
        return db.get(c, 'thing_device', int(key))
    return db.get(c, 'thing_device', code=str(key))


def shadow(dev) -> tuple[dict, dict]:
    r = dev.get('reported')
    d = dev.get('desired')
    return (r if isinstance(r, dict) else {}), (d if isinstance(d, dict) else {})


def _same(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return str(a).lower() in ('1', 'true') and str(b).lower() in ('1', 'true') or str(a).lower() in ('0', 'false') and str(b).lower() in ('0', 'false')
    try:
        return abs(float(a) - float(b)) < 1e-6
    except (TypeError, ValueError):
        return str(a) == str(b)


# ───────────────────────── 采集点（IOT 数据源） ─────────────────────────
def ensure_ds(c) -> int:
    ds = db.get(c, 'datasource', code=DS_CODE)
    if ds:
        return ds['id']
    return db.insert(c, 'datasource', {'code': DS_CODE, 'name': _tr('物联网平台'), 'protocol': 'http', 'enabled': True, 'prefix': DS_CODE,
                                       'remark': _tr('物联网平台写入（本平台 MQTT / 模拟器接入的设备），不经过采集器')}, raw=True)


def prop_path(p: dict) -> str:
    return (p.get('tag') or p['id']).strip()


def sync_points(c, dev, prod=None) -> int:
    """本平台 MQTT / 模拟器接入、关联了设备台账的设备：给要存历史的属性建 / 更新采集点（点表里能看到，用途按属性的 role）。返回新建数。"""
    prod = prod or product(c, dev)
    if not prod or prod.get('protocol') == 'tags' or not dev.get('equipment'):
        return 0
    from ..factory import model as FM
    eq = db.get(c, 'equipment', dev['equipment'])
    if not eq:
        return 0
    ds = db.get(c, 'datasource', ensure_ds(c))
    made = 0
    for p in M.tsl_of(prod)['properties']:
        if p.get('history') is False:
            continue
        dtype = {'int': 'int', 'float': 'float', 'bool': 'bool', 'enum': 'int' if all(k.lstrip('-').isdigit() for k in (p.get('enum') or {'0': ''})) else 'string',
                 'text': 'string'}.get(p.get('type'), 'float')
        row = FM.point_row({'code': f"{dev['code']}.{p['id']}", 'name': prop_path(p), 'address': f"{dev['code']}/{p['id']}", 'dtype': dtype,
                            'unit': p.get('unit'), 'role': p.get('role'), 'meaning': p.get('name'),
                            'rw': 'RW' if p.get('access') == 'rw' else 'R', 'protocol': 'http'}, eq, ds, 'iot')
        _, st = FM.upsert_point(c, row, status='confirmed', confirmed_by='iot')
        made += st == 'new'
    FM.INDEX.dirty = True
    return made


_feed: list = []


def feed_tags(rows: list):
    """[(设备台账 id | None, 点位路径, 值, 时间, 时序键)] → 待入库队列。调用方提交事务之后调 flush_feed()：
    入库（ingest）自己开事务写库，不能在还没提交的事务里调（SQLite 会锁住）。"""
    if rows:
        with _lock:
            _feed.extend(rows)


def flush_feed() -> int:
    """把待入库的属性值交给采集入库：采集线程在跑就排进它的队列，否则直接入库（离线测试）。在事务之外调用。"""
    with _lock:
        rows = list(_feed)
        _feed.clear()
    if not rows:
        return 0
    from ..collector import COLLECTOR
    from ..ingest import GATE
    alive = COLLECTOR.worker.thread is not None and COLLECTOR.worker.thread.is_alive()
    for eid, name, v, t, key in rows:
        if alive:
            COLLECTOR.submit('tag', [eid, name, v, t, key, 0])
        else:
            GATE.submit('tag', [eid, name, v, t, key, 0])
    return len(rows)


def _ts_key(c, dev, path):
    from ..factory import model as FM
    eq = db.get(c, 'equipment', dev['equipment']) if dev.get('equipment') else None
    return FM.ts_key(DS_CODE, (eq or {}).get('code') or dev['code'], path)


# ───────────────────────── 上报 / 期望值 ─────────────────────────
def report(c, dev, values: dict, source='mqtt', t=None) -> dict:
    """设备上报属性：按物模型校验 / 转换 → 设备影子 + 最近上报 + 采集入库；期望值收敛；离线 → 在线。返回 {accepted, unknown, errors}。"""
    prod = product(c, dev)
    tsl = M.tsl_of(prod)
    by = {p['id']: p for p in tsl['properties']}
    t = t or now()
    ts_ = db.jsonable(t)
    rep, des = shadow(dev)
    rep = dict(rep)
    des = dict(des)
    acc, unk, errs, feed, changed = 0, [], [], [], {}
    for k, v in (values or {}).items():
        p = by.get(k)
        if not p:
            unk.append(k)
            continue
        try:
            x = M.coerce(p, v, check_range=False)
        except ValueError as ex:
            errs.append(str(ex))
            continue
        rep[k] = {'v': x, 't': ts_}
        changed[k] = x
        acc += 1
        if k in des and _same(des[k].get('v'), x):
            des.pop(k)
        if p.get('history') is not False and prod.get('protocol') != 'tags':
            feed.append((dev.get('equipment'), prop_path(p), x, t, _ts_key(c, dev, prop_path(p))))
    rep['$conn'] = {'v': 'online', 't': ts_}
    vals = {'reported': rep, 'desired': des, 'last_seen': t, 'shadow_ver': (dev.get('shadow_ver') or 0) + 1}
    db.update(c, 'thing_device', dev['id'], vals, raw=True)
    dev = {**dev, **vals}
    if feed:
        feed_tags(feed)
    if dev.get('state') != 'online' and dev.get('enabled') is not False:
        set_state(c, dev, 'online')
    for h in REPORT_HOOKS:
        h(c, dev, changed)
    return {'accepted': acc, 'unknown': unk, 'errors': errs}


def set_desired(c, dev, ident, value, by=None, cmd=None):
    _, des = shadow(dev)
    des = dict(des)
    des[ident] = {'v': value, 't': db.jsonable(now()), 'by': by, 'cmd': cmd}
    db.update(c, 'thing_device', dev['id'], {'desired': des, 'shadow_ver': (dev.get('shadow_ver') or 0) + 1}, raw=True)
    return des


def clear_desired(c, dev, ident=None):
    _, des = shadow(dev)
    des = {} if ident is None else {k: v for k, v in des.items() if k != ident}
    db.update(c, 'thing_device', dev['id'], {'desired': des}, raw=True)
    return des


def conn_status(c, dev, online: bool):
    """MQTT 遗嘱 / 状态消息：离线马上算离线（不用等超时）；上线等下一次上报。"""
    rep, _ = shadow(dev)
    rep = dict(rep)
    rep['$conn'] = {'v': 'online' if online else 'offline', 't': db.jsonable(now())}
    db.update(c, 'thing_device', dev['id'], {'reported': rep}, raw=True)
    if not online and dev.get('state') == 'online':
        set_state(c, {**dev, 'reported': rep}, 'offline')


# ───────────────────────── 在线 / 离线 ─────────────────────────
def calc_state(dev, prod, t=None) -> str:
    if dev.get('enabled') is False:
        return 'disabled'
    ls = dev.get('last_seen')
    if not ls:
        return 'never'
    t = t or now()
    rep, _ = shadow(dev)
    cn = rep.get('$conn') or {}
    if cn.get('v') == 'offline' and str(cn.get('t') or '') >= db.jsonable(ls):
        return 'offline'
    lim = max(10, (prod or {}).get('offline_s') or 120)
    return 'online' if (t - ls).total_seconds() <= lim else 'offline'


def set_state(c, dev, st, why=None) -> bool:
    old = dev.get('state') or 'never'
    if old == st:
        return False
    t = now()
    db.update(c, 'thing_device', dev['id'], {'state': st, 'state_at': t}, raw=True)
    if st in ('online', 'offline') and old in ('online', 'offline', 'never'):
        db.insert(c, 'thing_event', {'device': dev['id'], 'identifier': '$' + st, 'name': _tr('上线') if st == 'online' else _tr('离线'),
                                     'level': 'info' if st == 'online' else 'warn', 'data': {'from': old, 'why': why}, 't': t, 'source': 'platform'}, raw=True)
        dev = {**dev, 'state': st, 'state_at': t}
        for h in STATE_HOOKS:
            try:
                h(c, dev, old, st)
            except Exception:      # noqa: BLE001
                log.exception('iot state hook')
    return True


def refresh_states(c, t=None) -> dict:
    """按数据新鲜度重算全部设备的在线状态；返回 {上线, 离线}。"""
    t = t or now()
    prods = {p['id']: p for p in db.rows(c, 'thing_product')}
    up = down = 0
    for d in db.rows(c, 'thing_device'):
        st = calc_state(d, prods.get(d['product']), t)
        if st != (d.get('state') or 'never') and set_state(c, d, st, 'fresh'):
            up += st == 'online'
            down += st == 'offline'
    return {'online': up, 'offline': down}


def refresh_tag_devices(c) -> int:
    """采集点表接入的设备：映射采集点的最新值 → 设备影子；最近上报 = 这些点的最新时间。返回有变化的设备数。"""
    prods = {p['id']: p for p in db.rows(c, 'thing_product', protocol='tags')}
    if not prods:
        return 0
    devs = [d for d in db.rows(c, 'thing_device', TABLES['thing_device'].c.product.in_(list(prods))) if d.get('equipment')]
    if not devs:
        return 0
    tl = db.metadata.tables['tag_latest']
    latest: dict = {}
    for eid, name, num, value, ts in c.execute(sa.select(tl.c.equipment, tl.c.name, tl.c.num, tl.c.value, tl.c.ts)
                                               .where(tl.c.equipment.in_({d['equipment'] for d in devs}))).all():
        cur = latest.get((eid, name))
        if cur is None or (ts and (cur[1] is None or ts > cur[1])):
            latest[(eid, name)] = (num if num is not None else value, ts)
    n = 0
    for d in devs:
        props = [p for p in M.tsl_of(prods[d['product']])['properties'] if p.get('tag')]
        rep, des = shadow(d)
        rep, des = dict(rep), dict(des)
        last, ch = d.get('last_seen'), False
        for p in props:
            hit = latest.get((d['equipment'], p['tag']))
            if not hit or hit[1] is None:
                continue
            try:
                v = M.coerce(p, hit[0], check_range=False)
            except ValueError:
                v = hit[0]
            tv = db.jsonable(hit[1])
            if (rep.get(p['id']) or {}).get('t') != tv or not _same((rep.get(p['id']) or {}).get('v'), v):
                rep[p['id']] = {'v': v, 't': tv}
                ch = True
                if p['id'] in des and _same(des[p['id']].get('v'), v):
                    des.pop(p['id'])
            if last is None or hit[1] > last:
                last = hit[1]
        if ch:
            db.update(c, 'thing_device', d['id'], {'reported': rep, 'desired': des, 'last_seen': last, 'shadow_ver': (d.get('shadow_ver') or 0) + 1}, raw=True)
            n += 1
            for h in REPORT_HOOKS:
                h(c, {**d, 'reported': rep, 'desired': des, 'last_seen': last}, {k: v['v'] for k, v in rep.items() if not k.startswith('$')})
    return n


# ───────────────────────── 事件 ─────────────────────────
def event(c, dev, ident, data=None, source='mqtt', level=None, t=None) -> int:
    prod = product(c, dev)
    kind, ev = M.find(M.tsl_of(prod), ident)
    if kind != 'event':
        ev = {'id': ident, 'name': ident, 'level': level or 'info'}
    t = t or now()
    eid = db.insert(c, 'thing_event', {'device': dev['id'], 'identifier': ident, 'name': ev.get('name') or ident, 'level': level or ev.get('level') or 'info',
                                       'data': data if isinstance(data, (dict, list)) else ({'value': data} if data is not None else {}), 't': t,
                                       'source': source}, raw=True)
    db.update(c, 'thing_device', dev['id'], {'last_seen': t}, raw=True)
    for h in EVENT_HOOKS:
        try:
            h(c, {**dev, 'last_seen': t}, ident, data, eid)
        except Exception:      # noqa: BLE001
            log.exception('iot event hook')
    return eid


# ───────────────────────── 接入凭证 ─────────────────────────
def _hash(pw: str, salt: bytes, it=PBKDF2_ITER) -> str:
    return hashlib.pbkdf2_hmac('sha256', pw.encode('utf-8'), salt, it).hex()


def cred_make(c, dev, by=None) -> str:
    """生成 / 轮换接入密码：返回明文（只这一次），库里只存哈希。旧密码马上失效。"""
    from ..schema_iot import T_
    ct = T_['thing_cred']
    pw = secrets.token_urlsafe(18)
    salt = secrets.token_bytes(16)
    t = db.clock_wall()
    vals = {'username': dev['code'], 'algo': f'pbkdf2_sha256${PBKDF2_ITER}', 'salt': salt.hex(), 'hash': _hash(pw, salt), 'rotated_at': t, 'created_by': by, 'fails': 0}
    if c.execute(sa.select(ct.c.id).where(ct.c.device == dev['id'])).first():
        c.execute(ct.update().where(ct.c.device == dev['id']).values(**vals))
    else:
        c.execute(ct.insert().values(device=dev['id'], created_at=t, **vals))
    db.update(c, 'thing_device', dev['id'], {'cred': _tr('已设置（{t}）', t=db.jsonable(t)[:16])}, raw=True)
    with _lock:
        for k in [k for k, v in _auth_cache.items() if v[1] == dev['id']]:
            _auth_cache.pop(k, None)
    return pw


def cred_revoke(c, dev):
    from ..schema_iot import T_
    c.execute(T_['thing_cred'].delete().where(T_['thing_cred'].c.device == dev['id']))
    db.update(c, 'thing_device', dev['id'], {'cred': None}, raw=True)
    with _lock:
        for k in [k for k, v in _auth_cache.items() if v[1] == dev['id']]:
            _auth_cache.pop(k, None)


def cred_info(c, dev) -> dict | None:
    from ..schema_iot import T_
    ct = T_['thing_cred']
    r = c.execute(sa.select(ct).where(ct.c.device == dev['id'])).mappings().first()
    if not r:
        return None
    return {k: db.jsonable(r[k]) for k in ('username', 'algo', 'created_at', 'rotated_at', 'created_by', 'last_auth_at', 'last_auth_ok', 'fails')}


def cred_check(username: str, password: str, record=True) -> dict | None:
    """设备用户名 / 密码校验（broker 认证插件、HTTP 认证钩子用）：通过返回设备行，否则 None。成功结果缓存 5 分钟。"""
    if not username or password is None:
        return None
    from ..schema_iot import T_
    ct = T_['thing_cred']
    ck = (username, hashlib.sha256(str(password).encode('utf-8')).hexdigest())
    with _lock:
        hit = _auth_cache.get(ck)
    if hit and hit[0] > time.time():          # 5 分钟内校验过同一个密码：不再算哈希，只记一次认证时间
        with db.engine.begin() as c:
            d = db.get(c, 'thing_device', hit[1])
            if d and d.get('enabled') is not False and record:
                c.execute(ct.update().where(ct.c.device == d['id']).values(last_auth_at=db.clock_wall(), last_auth_ok=True, fails=0))
        return d if d and d.get('enabled') is not False else None
    with db.engine.connect() as c:
        r = c.execute(sa.select(ct).where(ct.c.username == username)).mappings().first()
        d = db.get(c, 'thing_device', r['device']) if r else None
    ok = False
    if r and d and d.get('enabled') is not False:
        try:
            it = int(str(r['algo']).split('$')[1])
        except (IndexError, ValueError):
            it = PBKDF2_ITER
        ok = hmac.compare_digest(_hash(str(password), bytes.fromhex(r['salt']), it), r['hash'])
    if r and record:
        with db.engine.begin() as c:
            c.execute(ct.update().where(ct.c.id == r['id']).values(last_auth_at=db.clock_wall(), last_auth_ok=ok, fails=0 if ok else (r['fails'] or 0) + 1))
    if ok:
        with _lock:
            _auth_cache[ck] = (time.time() + 300, d['id'])
        return d
    return None


# ───────────────────────── 计数 ─────────────────────────
def recount(c, product_id=None, group_id=None):
    dt = TABLES['thing_device']
    if product_id:
        n = c.execute(sa.select(sa.func.count()).select_from(dt).where(dt.c.product == product_id)).scalar()
        db.update(c, 'thing_product', product_id, {'devices': n}, raw=True)
    if group_id:
        n = c.execute(sa.select(sa.func.count()).select_from(dt).where(dt.c.grp == group_id)).scalar()
        db.update(c, 'thing_group', group_id, {'devices': n}, raw=True)


def group_ids(c, gid) -> set:
    """分组及其下级分组。"""
    out, todo = set(), [gid]
    allg = db.rows(c, 'thing_group')
    while todo:
        g = todo.pop()
        if g in out:
            continue
        out.add(g)
        todo += [x['id'] for x in allg if x.get('parent') == g]
    return out


def devices_of(c, product=None, device=None, group=None) -> list[dict]:
    dt = TABLES['thing_device']
    conds = []
    if device:
        conds.append(dt.c.id == device)
    if product:
        conds.append(dt.c.product == product)
    if group:
        conds.append(dt.c.grp.in_(group_ids(c, group)))
    if not conds:
        return []
    return db.rows(c, 'thing_device', *conds, order=dt.c.code)


def age_s(dev, t=None) -> float | None:
    ls = dev.get('last_seen')
    if not ls:
        return None
    if isinstance(ls, str):
        ls = db.parse_dt(ls)
    return ((t or now()) - ls).total_seconds() if isinstance(ls, datetime) else None


def stale_cutoff(prod) -> datetime:
    return now() - timedelta(seconds=max(10, (prod or {}).get('offline_s') or 120))
