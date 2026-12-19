"""指令下发：写属性 / 调用服务。

流程：解析（按物模型校验类型 / 范围 / 读写权限，定下发通道和地址）→ 权限（iot.command.send，或指令授权：设备 / 产品 / 分组 × 指令 × 账号 / 角色 × 次数 × 有效期）
→ 页面 / 接口要先“预览”拿确认令牌（两步确认，令牌 2 分钟有效、只能用一次）→ 记指令记录 + 审计 → 下发 → 确认 / 超时。
场景联动（规则）下发不需要确认令牌（规则启用时已审核），来源记为“场景联动”。

下发通道（按产品的接入方式）：
  sim     内置模拟器：下一个后台周期确认（写属性会改模拟值）
  mqtt    本平台 MQTT：发到 <前缀><设备>/cmd，设备回 <前缀><设备>/ack {"id": 指令单号, "code": 0, "output": {…}}
  opcua   采集点表里属性映射的点在 OPC UA 数据源上：按节点的数据类型写值，写成功即确认
  modbus  Modbus TCP 数据源：保持寄存器（按点位编码 int16 / uint16 / int32 / float32… + 字序，反算缩放 / 偏移）或线圈；写成功即确认
  uns     MQTT（UNS）数据源：发到 <点位主题>/set {"value": 值}；回读到这个值即确认
写真实协议（opcua / modbus / uns）受系统参数 iot_live_write 控制（演示库默认 0：不往虚拟工厂写）。
超时：已下发但没确认的指令超过 timeout_s 记“超时”（墙上时间）。
"""
from ..i18n import _tr
import asyncio
import hashlib
import json
import logging
import secrets
import struct
import threading
import time

import sqlalchemy as sa
from fastapi import HTTPException

from .. import audit, db, perms
from ..schema import TABLES
from . import devices as D, model as M

log = logging.getLogger('mes.iot.cmd')
P_SEND = perms.declare('iot.command.send', '下发设备指令（写属性 / 调用服务）', '物联网')
CONFIRM_S = 120
_confirm: dict = {}          # 令牌 -> (到期, 账号, 指令摘要)
_lock = threading.Lock()
INT_TYPES = ('SByte', 'Byte', 'Int16', 'UInt16', 'Int32', 'UInt32', 'Int64', 'UInt64')


def wall():
    return db.clock_wall()


def live_write_on(c) -> bool:
    return str(db.setting(c, 'iot_live_write') or '1') != '0'


# ───────────────────────── 解析 ─────────────────────────
def _tag_point(c, dev, path):
    if not dev.get('equipment') or not path:
        return None, None
    tp = TABLES['tag_point']
    rows = db.rows(c, 'tag_point', tp.c.equipment == dev['equipment'], tp.c.name == path, tp.c.enabled.is_(True))
    rows = [r for r in rows if r.get('datasource')]
    if not rows:
        return None, None
    dss = {r['datasource']: db.get(c, 'datasource', r['datasource']) for r in rows}
    rows.sort(key=lambda r: ({'opcua': 0, 'modbus': 1, 'mqtt': 2}.get((dss.get(r['datasource']) or {}).get('protocol'), 9)))
    r = rows[0]
    return r, dss.get(r['datasource'])


def resolve(c, dev, kind, ident, params) -> dict:
    """校验并定通道：返回 {kind, ident, name, value, params, channel, target, summary, danger, tp, ds}。"""
    prod = D.product(c, dev)
    if not prod:
        raise HTTPException(400, _tr('设备没有产品'))
    tsl = M.tsl_of(prod)
    k, d = M.find(tsl, ident)
    plan = {'kind': kind, 'ident': ident, 'value': None, 'params': {}, 'danger': False}
    if kind == 'set':
        if k != 'property':
            raise HTTPException(400, _tr('{i} 不是这个产品的属性', i=ident))
        if d.get('access') != 'rw':
            raise HTTPException(400, _tr('属性“{n}”是只读的', n=d.get('name') or ident))
        raw = params.get('value') if isinstance(params, dict) and 'value' in params else params
        try:
            v = M.coerce(d, raw)
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        plan.update(name=d.get('name') or ident, value=v, params={'value': v}, summary=f"{d.get('name') or ident} = {M.display(d, v)}")
        path = d.get('wtag') or d.get('tag')
    elif kind == 'invoke':
        if k != 'service':
            raise HTTPException(400, _tr('{i} 不是这个产品的服务', i=ident))
        params = params if isinstance(params, dict) else {}
        out = {}
        for p in d.get('input') or []:
            if params.get(p['id']) in (None, ''):
                if p.get('required'):
                    raise HTTPException(400, _tr('请填写参数：{n}', n=p.get('name') or p['id']))
                continue
            try:
                out[p['id']] = M.coerce(p, params[p['id']])
            except ValueError as ex:
                raise HTTPException(400, str(ex))
        args = ', '.join(f"{(next((q for q in d.get('input') or [] if q['id'] == a), {}) or {}).get('name') or a}={M.display(next((q for q in d.get('input') or [] if q['id'] == a), {}), v)}"
                         for a, v in out.items())
        plan.update(name=d.get('name') or ident, params=out, summary=f"{d.get('name') or ident}({args})", danger=bool(d.get('danger')),
                    value=out.get('value', next(iter(out.values()), d.get('value', 1))) if d.get('tag') else None)
        path = d.get('tag')
    else:
        raise HTTPException(400, _tr('不支持的指令类型 {k}', k=kind))
    proto = prod.get('protocol') or 'mqtt'
    if dev.get('enabled') is False:
        raise HTTPException(400, _tr('设备已停用'))
    if proto == 'sim':
        plan.update(channel='sim', target=_tr('内置模拟器'))
    elif proto == 'mqtt':
        from . import mqtt
        plan.update(channel='mqtt', target=mqtt.topic(dev['code'], 'cmd'))
    else:
        tp, ds = _tag_point(c, dev, path)
        if not path:
            raise HTTPException(400, _tr('“{n}”没有映射采集点，不能下发（在产品的物模型里填映射点位）', n=plan['name']))
        if not tp:
            raise HTTPException(400, _tr('设备台账上找不到采集点 {p}', p=path))
        pr = (ds or {}).get('protocol')
        ch = {'opcua': 'opcua', 'modbus': 'modbus', 'mqtt': 'uns'}.get(pr)
        if not ch:
            raise HTTPException(400, _tr('这个采集点所在的数据源（{p}）不支持写入', p=pr or '—'))
        if ch == 'modbus' and (tp.get('address') or '').split(':')[1:2] not in (['hr'], ['coil'], ['co']):
            raise HTTPException(400, _tr('Modbus 点 {a} 不是保持寄存器或线圈，不能写', a=tp.get('address')))
        plan.update(channel=ch, target=f"{ds['code']} · {tp['address'] or tp['name']}" + ('/set' if ch == 'uns' else ''), tp=tp, ds=ds)
    return plan


# ───────────────────────── 权限 / 授权 ─────────────────────────
def find_grant(c, user, dev, ident):
    if not user:
        return None
    gt = TABLES['thing_grant']
    t = wall()
    roles = set(user.get('role_list') or str(user.get('roles') or '').split(','))
    gids = None
    for g in db.rows(c, 'thing_grant', gt.c.active.is_(True), order=gt.c.id):
        if ident != '*' and g.get('identifier') not in (None, '', '*', ident):          # ident '*' = 这台设备有没有任何授权（页面决定显示下发按钮）
            continue
        if g.get('device') and g['device'] != dev['id']:
            continue
        if g.get('product') and g['product'] != dev.get('product'):
            continue
        if g.get('grp'):
            gids = D.group_ids(c, g['grp'])
            if dev.get('grp') not in gids:
                continue
        if not g.get('user') and not g.get('role'):
            continue
        if g.get('user') and g['user'] != user.get('username'):
            continue
        if g.get('role') and g['role'] not in roles:
            continue
        if g.get('times_left') is not None and g['times_left'] <= 0:
            continue
        if g.get('valid_from') and g['valid_from'] > t or g.get('valid_to') and g['valid_to'] < t:
            continue
        return g
    return None


def authorize(c, user, dev, ident, consume=False) -> str:
    """有 iot.command.send → 'perm'；否则看指令授权（consume 时扣一次）→ 'grant'；都没有 403。"""
    if perms.can(user, P_SEND):
        return 'perm'
    g = find_grant(c, user, dev, ident)
    if not g:
        raise HTTPException(403, _tr('没有给这台设备下发“{i}”的权限（需要“下发设备指令”权限或指令授权）', i=ident))
    if consume and g.get('times_left') is not None:
        db.update(c, 'thing_grant', g['id'], {'times_left': g['times_left'] - 1}, raw=True)
    return 'grant'


def _digest(user, dev, kind, ident, params) -> str:
    s = json.dumps([(user or {}).get('username'), dev['id'], kind, ident, params], sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(s.encode('utf-8')).hexdigest()


def prepare(c, user, dev, kind, ident, params) -> dict:
    """第一步：校验 + 预览，返回确认令牌（2 分钟内、同一个人、同样内容才能用）。"""
    plan = resolve(c, dev, kind, ident, params)
    how = authorize(c, user, dev, ident)
    if plan['channel'] in ('opcua', 'modbus', 'uns') and not live_write_on(c):
        raise HTTPException(400, _tr('“写入真实协议”开关已关闭：指令只能发给模拟器和本平台 MQTT 设备（开关在“设备接入（MQTT）”页）'))
    tok = secrets.token_urlsafe(16)
    with _lock:
        for k in [k for k, v in _confirm.items() if v[0] < time.time()]:
            _confirm.pop(k, None)
        _confirm[tok] = (time.time() + CONFIRM_S, (user or {}).get('username'), _digest(user, dev, kind, ident, plan['params'] if kind == 'invoke' else plan['value']))
    prod = D.product(c, dev)
    rep, _ = D.shadow(dev)
    return {'confirm': tok, 'expires_s': CONFIRM_S, 'device': {'id': dev['id'], 'code': dev['code'], 'name': dev['name'], 'state': dev.get('state')},
            'product': prod['name'], 'kind': kind, 'identifier': ident, 'name': plan['name'], 'summary': plan['summary'], 'channel': plan['channel'],
            'target': plan['target'], 'danger': plan['danger'], 'via': how, 'current': (rep.get(ident) or {}).get('v') if kind == 'set' else None,
            'offline': dev.get('state') != 'online'}


def _take_confirm(tok, user, dev, kind, ident, plan):
    with _lock:
        hit = _confirm.pop(tok or '', None)
    if not hit or hit[0] < time.time():
        raise HTTPException(428, _tr('请先预览并确认指令（确认已过期或无效，请重新确认）'))
    if hit[1] != (user or {}).get('username') or hit[2] != _digest(user, dev, kind, ident, plan['params'] if kind == 'invoke' else plan['value']):
        raise HTTPException(428, _tr('确认的指令和要下发的不一致，请重新确认'))


# ───────────────────────── 下发 ─────────────────────────
def execute(c, dev, kind, ident, params, user=None, source='ui', rule=None, confirm=None, timeout_s=None, need_confirm=True) -> dict:
    """下发一条指令：返回指令记录。页面 / 接口来源要带 prepare 给的确认令牌；规则 / 影子同步不用。"""
    plan = resolve(c, dev, kind, ident, params)
    if source in ('ui', 'api') and need_confirm:
        _take_confirm(confirm, user, dev, kind, ident, plan)
    if source in ('ui', 'api'):
        authorize(c, user, dev, ident, consume=True)
    live = plan['channel'] in ('opcua', 'modbus', 'uns')
    who = (user or {}).get('username') or (f'rule:{rule}' if rule else _tr('系统'))
    cid = db.insert(c, 'thing_cmd', {'t': D.now(), 'device': dev['id'], 'kind': kind, 'identifier': ident, 'summary': plan['summary'][:190],
                                     'params': plan['params'], 'channel': plan['channel'], 'target': str(plan['target'])[:190], 'status': 'pending',
                                     'source': source, 'user': who, 'rule': rule if isinstance(rule, int) else None,
                                     'timeout_s': int(timeout_s or (60 if plan['channel'] == 'uns' else 30))}, raw=True)
    cmd = db.get(c, 'thing_cmd', cid)
    audit.audit(c, 'iot_command', 'thing_device', dev['id'], detail={'cmd': cmd['code'], 'kind': kind, 'identifier': ident, 'params': plan['params'],
                                                                    'channel': plan['channel'], 'source': source}, target=f"thing_device:{dev['code']}", user=user)
    if kind == 'set':
        D.set_desired(c, dev, ident, plan['value'], who, cmd['code'])
    if live and not live_write_on(c):
        return _done(c, cmd, 'failed', error=_tr('“写入真实协议”开关已关闭：指令只能发给模拟器和本平台 MQTT 设备（开关在“设备接入（MQTT）”页）'))
    if plan['channel'] == 'sim':
        from . import sim
        sim.enqueue(dev['id'], {'code': cmd['code'], 'kind': kind, 'ident': ident, 'params': plan['params'], 'value': plan['value']})
        return _done(c, cmd, 'sent')
    return cmd          # 待下发：网络收发不在事务里做——调用方提交后调 dispatch(id)，规则 / 影子同步的由后台 dispatch_pending() 发


def dispatch(cmd_id) -> dict:
    """把一条待下发的指令发出去（在事务之外调用：MQTT 发布 / OPC UA / Modbus 写可能要等几秒）。返回更新后的指令记录。"""
    with db.engine.connect() as c:
        cmd = db.get(c, 'thing_cmd', cmd_id)
        if not cmd or cmd['status'] != 'pending':
            return cmd
        dev = db.get(c, 'thing_device', cmd['device'])
        try:
            plan = resolve(c, dev, cmd['kind'], cmd['identifier'], cmd.get('params') or {})
        except HTTPException as ex:
            plan, err = None, ex.detail
    res, err2 = None, None
    st = 'failed'
    if plan:
        try:
            if plan['channel'] == 'mqtt':
                from . import mqtt
                payload = {'id': cmd['code'], 'type': cmd['kind'], 'identifier': cmd['identifier'], 'params': plan['params'], 'ts': int(time.time() * 1000)}
                ok, why = mqtt.publish(mqtt.topic(dev['code'], 'cmd'), payload, qos=1)
                st, err2 = ('sent', None) if ok else ('failed', why)
            else:
                tp, ds = plan['tp'], plan['ds']
                v = to_raw(tp, plan['value'])
                if plan['channel'] == 'opcua':
                    opcua_write(ds['endpoint'], tp['address'], v)
                    st, res = 'acked', {'write': 'good'}
                elif plan['channel'] == 'modbus':
                    modbus_write(ds['endpoint'], tp['address'], tp.get('encoding'), v)
                    st, res = 'acked', {'write': 'ok'}
                elif plan['channel'] == 'uns':
                    from . import mqtt
                    ok, why = mqtt.publish_once(ds['endpoint'], (tp['address'] or '') + '/set', {'value': v, 'id': cmd['code']})
                    st, err2 = ('sent', None) if ok else ('failed', why)
                else:
                    err2 = _tr('未知通道')
        except Exception as ex:      # noqa: BLE001
            log.warning('iot command %s: %s', cmd['code'], ex)
            err2 = str(ex)[:180] or ex.__class__.__name__
    else:
        err2 = err
    with db.engine.begin() as c:
        cur = db.get(c, 'thing_cmd', cmd_id)
        if cur['status'] != 'pending':          # 发的时候设备已经回了（MQTT 很快）
            return cur
        out = _done(c, cur, st, result=res, error=err2)
        if st == 'failed' and cmd['kind'] == 'set':
            D.clear_desired(c, db.get(c, 'thing_device', cmd['device']), cmd['identifier'])
    return out


def dispatch_pending(limit=50) -> int:
    """后台：把待下发的指令（规则 / 影子同步建的）发出去。"""
    ct = TABLES['thing_cmd']
    with db.engine.connect() as c:
        ids = [r['id'] for r in db.rows(c, 'thing_cmd', ct.c.status == 'pending', ct.c.channel != 'sim', order=ct.c.id, limit=limit)]
    for i in ids:
        dispatch(i)
    return len(ids)


def _done(c, cmd, st, result=None, error=None) -> dict:
    vals = {'status': st}
    if st in ('sent', 'acked') and not cmd.get('sent_at'):
        vals['sent_at'] = wall()
    if st == 'acked':
        vals['acked_at'] = wall()
    if result is not None:
        vals['result'] = result
    if error:
        vals['error'] = str(error)[:190]
    db.update(c, 'thing_cmd', cmd['id'], vals, raw=True)
    return {**cmd, **vals}


def on_ack(c, dev, code, ok=True, output=None, msg=None) -> bool:
    """设备回复（MQTT ack / 模拟器）：指令单号对上、还没终结的才算。
    已经判了超时的指令不再改状态：超时后可能已经有人重发，改成“成功”会误导；迟到的回复只记在结果的 late_reply 里。"""
    cmd = db.get(c, 'thing_cmd', code=str(code or ''))
    if not cmd or cmd['device'] != dev['id'] or cmd['status'] not in ('pending', 'sent', 'timeout'):
        return False
    if cmd['status'] == 'timeout':
        prev = cmd.get('result')
        res = dict(prev) if isinstance(prev, dict) else ({'value': prev} if prev is not None else {})
        res['late_reply'] = {'ok': bool(ok), 'output': output, 'msg': msg, 'at': wall().strftime('%Y-%m-%d %H:%M:%S')}
        db.update(c, 'thing_cmd', cmd['id'], {'result': res}, raw=True)
        return True
    _done(c, cmd, 'acked' if ok else 'failed', result=output if output is not None else ({'msg': msg} if msg else None),
          error=None if ok else (msg or _tr('设备返回失败')))
    if not ok and cmd['kind'] == 'set':
        D.clear_desired(c, db.get(c, 'thing_device', dev['id']), cmd['identifier'])
    return True


def on_report(c, dev, changed: dict):
    """上报 / 回读：已下发的写属性指令，回读到目标值就算确认（MQTT 点位 /set 靠这个；本平台 MQTT 设备没回 ack 时也算）。"""
    if not changed:
        return
    ct = TABLES['thing_cmd']
    for cmd in db.rows(c, 'thing_cmd', ct.c.device == dev['id'], ct.c.status == 'sent', ct.c.kind == 'set', ct.c.identifier.in_(list(changed))):
        want = (cmd.get('params') or {}).get('value') if isinstance(cmd.get('params'), dict) else None
        if want is not None and D._same(want, changed.get(cmd['identifier'])):
            _done(c, cmd, 'acked', result={'readback': changed.get(cmd['identifier'])})


def check_timeouts(c, t=None) -> int:
    t = t or wall()
    ct = TABLES['thing_cmd']
    n = 0
    for cmd in db.rows(c, 'thing_cmd', ct.c.status.in_(('sent', 'pending'))):
        st = cmd.get('sent_at') or cmd.get('created_at')
        if st and (t - st).total_seconds() > (cmd.get('timeout_s') or 30):
            _done(c, cmd, 'timeout', error=_tr('{s} 秒内设备没有确认', s=cmd.get('timeout_s') or 30))
            n += 1
    return n


def sync_desired(c, dev, old, new):
    """设备重新上线：期望值里还没收敛、也没有在途指令的属性，重发一次写属性（来源：影子同步）。"""
    if new != 'online':
        return
    dev = db.get(c, 'thing_device', dev['id'])
    rep, des = D.shadow(dev)
    ct = TABLES['thing_cmd']
    for k, d in des.items():
        if D._same((rep.get(k) or {}).get('v'), d.get('v')):
            continue
        if db.rows(c, 'thing_cmd', ct.c.device == dev['id'], ct.c.identifier == k, ct.c.status.in_(('pending', 'sent')), limit=1):
            continue
        try:
            execute(c, dev, 'set', k, {'value': d.get('v')}, source='shadow')
        except HTTPException as ex:
            log.info('shadow sync %s/%s: %s', dev['code'], k, ex.detail)


# ───────────────────────── 协议写入 ─────────────────────────
def to_raw(tp: dict, v):
    """工程值 → 原始值：反查值映射（状态码）、反算缩放 / 偏移。"""
    vm = tp.get('value_map') or {}
    if isinstance(vm, str):
        try:
            vm = json.loads(vm)
        except ValueError:
            vm = {}
    if vm and not isinstance(v, (int, float)):
        for k, lab in vm.items():
            if str(lab) == str(v):
                v = float(k) if str(k).lstrip('-').replace('.', '', 1).isdigit() else k
                break
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        sc, off = tp.get('scale'), tp.get('offset') or 0
        if (sc not in (None, 0, 1, 1.0)) or off:
            v = (v - off) / (sc if sc not in (None, 0) else 1)
            if float(v).is_integer():
                v = int(v)
    return v


def _run(coro):
    """在当前线程跑一个协程（当前线程已有事件循环时换一个线程跑）。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    box = {}

    def go():
        try:
            box['r'] = asyncio.run(coro)
        except BaseException as ex:      # noqa: BLE001
            box['e'] = ex
    th = threading.Thread(target=go, daemon=True)
    th.start()
    th.join(30)
    if 'e' in box:
        raise box['e']
    return box.get('r')


def opcua_write(endpoint, nodeid, value, timeout=5):
    from asyncua import Client, ua

    async def go():
        async with Client(endpoint, timeout=timeout) as cli:
            node = cli.get_node(nodeid)
            try:
                vt = await node.read_data_type_as_variant_type()
            except Exception:      # noqa: BLE001
                vt = None
            v = value
            name = getattr(vt, 'name', '')
            if name in ('Float', 'Double'):
                v = float(v)
            elif name in INT_TYPES:
                v = int(round(float(v)))
            elif name == 'Boolean':
                v = str(v).lower() in ('1', 'true', 'on', '1.0')
            elif name == 'String':
                v = str(v)
            await node.write_attribute(ua.AttributeIds.Value, ua.DataValue(ua.Variant(v, vt) if vt is not None else ua.Variant(v)))
    _run(go())


def encode_regs(value, enc) -> list[int]:
    """数值 → 寄存器（collector.decode_regs 的逆运算）。"""
    e = (enc or 'int16').lower().split()
    typ = e[0]
    order = e[1].upper() if len(e) > 1 else 'ABCD'
    fmt = {'int16': '>h', 'uint16': '>H', 'int32': '>i', 'uint32': '>I', 'float32': '>f', 'float64': '>d', 'int64': '>q'}.get(typ, '>h')
    x = float(value) if typ.startswith('float') else int(round(float(value)))
    b = struct.pack(fmt, x)
    if order in ('BADC', 'DCBA'):
        b = b''.join(b[i + 1:i + 2] + b[i:i + 1] for i in range(0, len(b), 2))
    words = [b[i:i + 2] for i in range(0, len(b), 2)]
    if len(words) > 1 and order in ('CDAB', 'DCBA'):
        words = words[::-1]
    return [struct.unpack('>H', w)[0] for w in words]


def modbus_write(endpoint, address, enc, value, timeout=5):
    from pymodbus.client import ModbusTcpClient
    host, _, port = (endpoint or '127.0.0.1:502').replace('modbus://', '').replace('tcp://', '').partition(':')
    unit, table, addr = (address or '').split(':')
    unit, addr, table = int(unit), int(addr), table.lower()
    cli = ModbusTcpClient(host, port=int(port or 502), timeout=timeout)
    if not cli.connect():
        raise ConnectionError(_tr('无法连接 Modbus {e}', e=endpoint))
    try:
        if table in ('coil', 'co'):
            r = cli.write_coil(addr, str(value).lower() in ('1', 'true', 'on', '1.0'), slave=unit)
        elif table == 'hr':
            regs = encode_regs(value, enc)
            r = cli.write_register(addr, regs[0], slave=unit) if len(regs) == 1 else cli.write_registers(addr, regs, slave=unit)
        else:
            raise ValueError(_tr('{t} 表是只读的', t=table))
        if r.isError():
            raise RuntimeError(str(r))
    finally:
        cli.close()


def summary_counts(c, since=None) -> dict:
    ct = TABLES['thing_cmd']
    q = sa.select(ct.c.status, sa.func.count()).group_by(ct.c.status)
    if since is not None:
        q = q.where(ct.c.created_at >= since)
    return {s: n for s, n in c.execute(q).all()}
