"""设备作业（仓储设备 AGV / 堆垛机 / 输送线的作业调度层；设备本身引用设备台账）：

  搬运任务 wm_carry     上架 / 拣货 / 补货任务“下发搬运”生成 → 下发 RCS（集成中心连接器操作；没配时内置模拟）→ RCS 回报改状态 →
                         完成且实际到达 = 计划终点才过账（回写来源任务），不一致转“待人工确认”
  设备监控 wm_robot     机器人在线 / 电量 / 急停 / 当前任务（RCS 查询或模拟）
  设备告警 wm_dev_alarm RCS 推送一次，必须有人处理留痕
  区域管控 wm_zone_ctrl 封锁 / 暂停 / 驱离 / 归巢（下发 RCS 指令，记来源单据）
  接口日志 wm_rcs_log   下发 / 回调报文、结果码、重发（报文同时进集成中心消息追踪）
  点位映射 wm_point_map / 载具档案（料箱 box 扩展）
回调：POST /api/wm/rcs/callback（设备对接 › 回调口令）。
"""
import json
import time

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..i18n import _tr
from ..schema import TABLES
from . import common as K, params as P

BIZ = {'wm_putaway': 'putaway', 'wm_pick': 'pick', 'wm_replen': 'replen'}


def _pos(c, wh, loc):
    """库位 → (WMS 位置, RCS 点位)。"""
    if not loc:
        return '', ''
    l = db.get(c, 'location', loc) or {}
    pm = db.get(c, 'wm_point_map', location=loc, status='on')
    return l.get('code') or '', (pm or {}).get('rcs_code') or ''


def carry_for(c, ent, t, user):
    """给上架 / 拣货 / 补货任务生成搬运任务并下发。"""
    if ent == 'wm_putaway':
        f, to = t.get('tmp_loc'), t.get('sug_loc')
    elif ent == 'wm_pick':
        f, to = t.get('sug_loc'), None
    else:
        f, to = t.get('store_loc'), t.get('pick_loc')
    fp, fpt = _pos(c, t['warehouse'], f)
    tp, tpt = _pos(c, t['warehouse'], to)
    if ent == 'wm_pick' and not tp:
        from .tasks import _ship_loc
        tp, tpt = _pos(c, t['warehouse'], _ship_loc(c, t['warehouse']))
    box = None
    if t.get('lot'):
        bt = TABLES['box']
        if 'wm_content' in bt.c:
            box = c.execute(sa.select(bt.c.code, bt.c.carrier).where(bt.c.wm_content.like(f"%{t['lot']}%")).limit(1)).first()
    cid = db.insert(c, 'wm_carry', {'carry_status': 'pending', 'biz': BIZ.get(ent, 'other'), 'src_entity': ent, 'src_id': t['id'], 'src_code': t['code'],
                                    'warehouse': t['warehouse'], 'carrier_code': box[0] if box else None, 'carrier_kind': box[1] if box else None,
                                    'from_pos': fp or _tr('暂存区'), 'from_point': fpt, 'to_pos': tp, 'to_point': tpt, 'priority': P.pi(c, 'wm_rcs_prio'),
                                    'post_result': 'none', 'inv_org': t.get('inv_org')})
    db.update(c, ent, t['id'], {'carry': cid, 'mode': 'device', 'dev_status': 'pending'}, raw=True)
    send(c, db.get(c, 'wm_carry', cid), user)
    return cid


def _log(c, direction, api, path, carry=None, result='ok', http=200, biz_code='0', ms=0, req=None, resp=None, note='', req_id=None):
    return db.insert(c, 'wm_rcs_log', {'time': K.now(), 'direction': direction, 'api': api, 'path': path, 'carry': (carry or {}).get('id'),
                                       'result': result, 'http': http, 'biz_code': biz_code, 'ms': int(ms), 'resend_n': 0, 'req_id': req_id or (carry or {}).get('code'),
                                       'trace_no': (carry or {}).get('trace_no'), 'note': note[:190] if note else None,
                                       'request': json.dumps(req, ensure_ascii=False, default=str)[:4000] if req is not None else None,
                                       'response': json.dumps(resp, ensure_ascii=False, default=str)[:4000] if resp is not None else None})


def _call(c, key, vars_, carry=None, api=''):
    """按“设备对接”调 RCS：连接器模式调集成中心操作；模拟模式直接成功；关闭时报错。返回 (ok, 结果)。"""
    mode = P.p(c, 'wm_rcs_mode')
    if mode == 'off':
        raise HTTPException(409, _tr('设备对接没开（应用设置 › 设备对接 › 对接方式）'))
    t0 = time.time()
    if mode == 'sim':
        res = {'code': '0', 'msg': 'ok', 'taskId': vars_.get('code'), 'sim': True}
        _log(c, 'out', api, '/sim/' + key, carry, 'ok', 200, '0', (time.time() - t0) * 1000, vars_, res)
        return True, res
    code = P.p(c, key)
    if not code:
        raise HTTPException(409, _tr('设备对接没配“{k}”', k=_tr(P.PARAMS[key][3])))
    op = db.get(c, 'int_operation', code=code)
    if not op:
        raise HTTPException(409, _tr('集成中心没有连接器操作 {c}', c=code))
    from ..openplat import integ
    try:
        res = integ.call_op(c, op, vars_, job='WMS-RCS')
        ok = not (isinstance(res, dict) and str(res.get('code', '0')) not in ('0', '200', 'OK', 'ok'))
        _log(c, 'out', api, op.get('path') or '', carry, 'ok' if ok else 'fail', 200, str(res.get('code') if isinstance(res, dict) else '0'),
             (time.time() - t0) * 1000, vars_, res)
        return ok, res
    except Exception as ex:    # noqa: BLE001
        _log(c, 'out', api, op.get('path') or '', carry, 'fail', 0, 'ERR', (time.time() - t0) * 1000, vars_, None, str(ex))
        return False, {'error': str(ex)}


def _payload(c, t):
    return {'code': t['code'], 'taskType': t.get('rcs_type') or t.get('biz'), 'from': t.get('from_point') or t.get('from_pos'), 'to': t.get('to_point') or t.get('to_pos'),
            'carrier': t.get('carrier_code'), 'priority': t.get('priority'), 'group': t.get('group_code'), 'seq': t.get('group_seq'),
            'warehouse': K.code_of(c, 'warehouse', t.get('warehouse'))}


def send(c, t, user):
    ok, res = _call(c, 'wm_rcs_op_send', _payload(c, t), t, 'task/create')
    vals = {'sent_at': K.now(), 'carry_status': 'sent' if ok else 'error', 'last_report': _tr('已下发') if ok else _tr('下发失败'),
            'trace_no': (res or {}).get('taskId') or t['code'] if ok else None, 'err_code': None if ok else 'SEND', 'err_msg': None if ok else str(res)[:190]}
    db.update(c, 'wm_carry', t['id'], vals, raw=True)
    _sync_src(c, db.get(c, 'wm_carry', t['id']))
    return ok


def _sync_src(c, t):
    if t.get('src_entity') in BIZ and t.get('src_id'):
        db.update(c, t['src_entity'], t['src_id'], {'dev_status': t['carry_status']}, raw=True)


@action('wm_carry', 'send')
def _carry_send(c, t, body, user):
    ok = send(c, t, user)
    return {'msg': _tr('已下发') if ok else _tr('下发失败，见接口日志')}


def report(c, t, status, arrived=None, robot=None, step=None, err=None, user=None):
    """RCS 回报（回调或模拟）：改搬运任务状态；完成时终点核对后过账来源任务。"""
    now = K.now()
    vals = {'last_report': status, 'last_report_at': now}
    if robot:
        vals['robot'] = robot
    if step:
        vals['step'] = step
    if status in ('running', 'started'):
        vals.update({'carry_status': 'running', 'started_at': t.get('started_at') or now})
    elif status in ('paused', 'wait'):
        vals['carry_status'] = 'paused'
    elif status in ('failed', 'error'):
        vals.update({'carry_status': 'error', 'err_code': (err or {}).get('code') or 'ERR', 'err_msg': ((err or {}).get('msg') or '')[:190]})
        db.insert(c, 'wm_dev_alarm', {'atype': 'task', 'handle_status': 'open', 'robot': robot or t.get('robot'), 'carry': t['id'], 'fault_code': vals['err_code'],
                                      'fault_msg': vals['err_msg'] or _tr('搬运任务失败'), 'occurred_at': now, 'inv_org': t.get('inv_org')})
    elif status in ('done', 'finished', 'completed'):
        vals.update({'arrived': arrived or t.get('to_point') or t.get('to_pos'), 'done_at': now,
                     'dur_min': K.r2((now - (t.get('started_at') or t.get('sent_at') or now)).total_seconds() / 60)})
        planned = {t.get('to_point'), t.get('to_pos')} - {None, ''}
        if P.on(c, 'wm_rcs_post_check') and planned and vals['arrived'] not in planned and t.get('biz') != 'pick':
            vals.update({'carry_status': 'manual', 'manual_reason': _tr('实际到达 {a} 与计划终点 {p} 不一致', a=vals['arrived'], p='/'.join(planned))})
        else:
            vals['carry_status'] = 'done'
    db.update(c, 'wm_carry', t['id'], vals, raw=True)
    t = db.get(c, 'wm_carry', t['id'])
    _sync_src(c, t)
    if t['carry_status'] == 'done':
        _post_src(c, t, user)
    if robot:
        rb = db.get(c, 'wm_robot', code=robot)
        if rb:
            db.update(c, 'wm_robot', rb['id'], {'task': None if t['carry_status'] in ('done', 'cancelled', 'error') else t['id'],
                                               'run_state': 'idle' if t['carry_status'] in ('done', 'cancelled') else 'busy', 'synced_at': now}, raw=True)
    return t


def _post_src(c, t, user):
    """搬运完成：过账来源任务（上架确认 / 拣货确认 / 补货确认）。"""
    from . import tasks
    src = db.get(c, t['src_entity'], t['src_id']) if t.get('src_entity') in BIZ else None
    if not src or src.get('task_status') in ('done', 'cancelled'):
        db.update(c, 'wm_carry', t['id'], {'post_result': 'skip', 'post_note': _tr('来源任务已完成 / 取消')}, raw=True)
        return
    try:
        with c.begin_nested():
            if t['src_entity'] == 'wm_putaway':
                loc = None
                if t.get('arrived'):
                    pm = db.get(c, 'wm_point_map', rcs_code=t['arrived'])
                    loc = (pm or {}).get('location') or (K.loc_by_code(c, src['warehouse'], t['arrived']) or {}).get('id')
                tasks.putaway_confirm(c, src, loc or src.get('sug_loc'), None, _tr('设备搬运'), user, 'device')
            elif t['src_entity'] == 'wm_pick':
                tasks.pick_confirm(c, src, None, None, '', user)
            elif t['src_entity'] == 'wm_replen':
                tasks.replen_confirm(c, src, None, user)
        db.update(c, 'wm_carry', t['id'], {'post_result': 'ok', 'post_note': _tr('已过账')}, raw=True)
    except HTTPException as ex:
        db.update(c, 'wm_carry', t['id'], {'post_result': 'fail', 'post_note': str(ex.detail)[:190], 'carry_status': 'manual', 'manual_reason': str(ex.detail)[:190]}, raw=True)


@action('wm_carry', 'resume')
def _carry_resume(c, t, body, user):
    _call(c, 'wm_rcs_op_send', {**_payload(c, t), 'action': 'continue'}, t, 'task/continue')
    db.update(c, 'wm_carry', t['id'], {'carry_status': 'running', 'last_report': _tr('继续执行')}, raw=True)
    return {'msg': _tr('已继续执行')}


@action('wm_carry', 'sync')
def _carry_sync(c, t, body, user):
    if P.p(c, 'wm_rcs_mode') == 'sim':
        sim_step(c, t, user)
        return {'msg': _tr('已同步（模拟）：{s}', s=db.get(c, 'wm_carry', t['id'])['last_report'])}
    ok, res = _call(c, 'wm_rcs_op_status', {'code': t['code'], 'taskId': t.get('trace_no')}, t, 'task/query')
    if ok and isinstance(res, dict) and res.get('status'):
        report(c, t, res['status'], res.get('arrived'), res.get('robot'), res.get('step'), user=user)
    return {'msg': _tr('已同步')}


@action('wm_carry', 'manual_done')
def _carry_manual(c, t, body, user):
    K.need(body.get('reason'), _tr('人工完成要填原因'))
    db.update(c, 'wm_carry', t['id'], {'carry_status': 'done', 'manual_reason': body['reason'], 'done_at': K.now(),
                                       'arrived': body.get('arrived') or t.get('to_point') or t.get('to_pos')}, raw=True)
    t = db.get(c, 'wm_carry', t['id'])
    _sync_src(c, t)
    _post_src(c, t, user)
    return {'msg': _tr('已人工完成：{r}', r=db.get(c, 'wm_carry', t['id'])['post_note'] or '')}


@action('wm_carry', 'cancel')
def _carry_cancel(c, t, body, user):
    if t['carry_status'] in ('sent', 'running', 'paused') and P.p(c, 'wm_rcs_mode') == 'connector' and P.p(c, 'wm_rcs_op_cancel'):
        _call(c, 'wm_rcs_op_cancel', {'code': t['code'], 'taskId': t.get('trace_no')}, t, 'task/cancel')
    db.update(c, 'wm_carry', t['id'], {'carry_status': 'cancelled'}, raw=True)
    t = db.get(c, 'wm_carry', t['id'])
    _sync_src(c, t)
    if t.get('src_entity') in BIZ and t.get('src_id'):
        db.update(c, t['src_entity'], t['src_id'], {'mode': 'manual', 'carry': None}, raw=True)
    return {'msg': _tr('已取消，来源任务改回人工作业')}


@action('wm_carry', 'priority')
def _carry_prio(c, t, body, user):
    p = int(K.num(body.get('priority'), 3))
    db.update(c, 'wm_carry', t['id'], {'priority': p}, raw=True)
    if t['carry_status'] in ('sent', 'running') and P.p(c, 'wm_rcs_mode') == 'connector':
        _call(c, 'wm_rcs_op_send', {**_payload(c, t), 'priority': p, 'action': 'priority'}, t, 'task/priority')
    return {'msg': _tr('优先级改为 {p}', p=p)}


def sim_step(c, t, user=None):
    """内置模拟 RCS：已下发 → 执行中（派一台空闲机器人）→ 完成（到达计划终点）。"""
    if t['carry_status'] == 'sent':
        rb = db.rows(c, 'wm_robot', TABLES['wm_robot'].c.run_state == 'idle', TABLES['wm_robot'].c.warehouse == t['warehouse'], limit=1) or \
            db.rows(c, 'wm_robot', TABLES['wm_robot'].c.run_state == 'idle', limit=1)
        robot = rb[0]['code'] if rb else 'SIM-AGV'
        if rb:
            db.update(c, 'wm_robot', rb[0]['id'], {'run_state': 'busy', 'task': t['id'], 'battery': max(5, float(rb[0].get('battery') or 80) - 2), 'synced_at': K.now()}, raw=True)
        _log(c, 'in', 'task/report', '/api/wm/rcs/callback', t, 'ok', 200, '0', 1, {'code': t['code'], 'status': 'running', 'robot': robot}, {'code': '0'})
        return report(c, t, 'running', robot=robot, step=_tr('取货'), user=user)
    if t['carry_status'] == 'running':
        _log(c, 'in', 'task/report', '/api/wm/rcs/callback', t, 'ok', 200, '0', 1, {'code': t['code'], 'status': 'done'}, {'code': '0'})
        return report(c, t, 'done', arrived=t.get('to_point') or t.get('to_pos'), robot=t.get('robot'), step=_tr('放货完成'), user=user)
    return t


def sim_job(c):
    if P.p(c, 'wm_rcs_mode') != 'sim':
        return 0
    secs = P.pi(c, 'wm_rcs_sim_secs')
    t_ = TABLES['wm_carry']
    n = 0
    now = K.now()
    for t in db.rows(c, 'wm_carry', t_.c.carry_status.in_(('sent', 'running')), limit=50):
        last = t.get('last_report_at') or t.get('sent_at') or now
        if (now - last).total_seconds() >= secs:
            sim_step(c, t)
            n += 1
    return n


def callback(c, body):
    """RCS 回调：{type: task|robot|alarm, code / taskId, status, arrived, robot, step, error, ...}；重复回报幂等（记“重复已忽略”）。"""
    typ = body.get('type') or ('alarm' if body.get('fault_code') else 'robot' if body.get('battery') is not None and not body.get('taskId') else 'task')
    if typ == 'alarm':
        aid = db.insert(c, 'wm_dev_alarm', {'atype': 'robot' if not body.get('task') else 'task', 'handle_status': 'open', 'robot': body.get('robot'),
                                             'fault_code': body.get('fault_code'), 'fault_msg': (body.get('fault_msg') or '')[:190], 'occurred_at': K.now()})
        _log(c, 'in', 'alarm/push', '/api/wm/rcs/callback', None, 'ok', 200, '0', 1, body, {'code': '0', 'alarm': aid})
        K.notify(c, _tr('设备告警：{r} {m}', r=body.get('robot') or '', m=body.get('fault_msg') or ''), '', role='maint', link='/e/wm_dev_alarm', level='warn')
        return {'code': '0', 'alarm': aid}
    if typ == 'robot':
        rb = db.get(c, 'wm_robot', code=body.get('robot'))
        vals = {k: body[k] for k in ('battery', 'x', 'y', 'speed', 'ip') if body.get(k) is not None}
        vals.update({k: body[k] for k in ('run_state', 'network', 'ctrl_mode') if body.get(k)})
        if body.get('estop') is not None:
            vals['estop'] = bool(body['estop'])
        vals['synced_at'] = K.now()
        if rb:
            db.update(c, 'wm_robot', rb['id'], vals, raw=True)
        else:
            db.insert(c, 'wm_robot', {'code': body.get('robot'), **vals})
        _log(c, 'in', 'robot/status', '/api/wm/rcs/callback', None, 'ok', 200, '0', 1, body, {'code': '0'})
        return {'code': '0'}
    code = body.get('code') or body.get('taskId')
    t_ = TABLES['wm_carry']
    t = db.get(c, 'wm_carry', code=code) or (c.execute(sa.select(t_).where(t_.c.trace_no == code).limit(1)).mappings().first() if code else None)
    if not t:
        _log(c, 'in', 'task/report', '/api/wm/rcs/callback', None, 'fail', 404, '404', 1, body, {'code': '404'}, _tr('没有搬运任务 {c}', c=code))
        raise HTTPException(404, _tr('没有搬运任务 {c}', c=code))
    t = dict(t)
    st = body.get('status') or ''
    if t['carry_status'] in ('done', 'cancelled') and st in ('done', 'finished', 'completed'):
        _log(c, 'in', 'task/report', '/api/wm/rcs/callback', t, 'dup', 200, '0', 1, body, {'code': '0'}, _tr('重复回报，已忽略'))
        return {'code': '0', 'dup': True}
    _log(c, 'in', 'task/report', '/api/wm/rcs/callback', t, 'ok', 200, '0', 1, body, {'code': '0'})
    report(c, t, st, body.get('arrived'), body.get('robot'), body.get('step'), body.get('error'))
    return {'code': '0'}


# ───────────────────────── 设备监控 / 告警 / 区域管控 / 接口日志 / 点位 / 载具 ─────────────────────────
@action('wm_robot', 'refresh')
def _robot_refresh(c, r, body, user):
    mode = P.p(c, 'wm_rcs_mode')
    if mode == 'connector' and P.p(c, 'wm_rcs_op_robots'):
        ok, res = _call(c, 'wm_rcs_op_robots', {'robot': r['code']}, None, 'robot/query')
        if ok and isinstance(res, dict):
            callback(c, {**res, 'type': 'robot', 'robot': r['code']})
        return {'msg': _tr('已刷新')}
    t = TABLES['wm_carry']
    busy = db.rows(c, 'wm_carry', t.c.robot == r['code'], t.c.carry_status.in_(('running', 'paused')), limit=1)
    vals = {'synced_at': K.now(), 'task': busy[0]['id'] if busy else None, 'run_state': 'busy' if busy else ('charging' if float(r.get('battery') or 100) < 20 else r.get('run_state') or 'idle')}
    if vals['run_state'] == 'charging':
        vals['battery'] = min(100, float(r.get('battery') or 0) + 30)
    db.update(c, 'wm_robot', r['id'], vals, raw=True)
    return {'msg': _tr('已刷新（{m}）', m=_tr('内置模拟') if mode == 'sim' else _tr('搬运任务反推'))}


@action('wm_dev_alarm', 'handle')
def _alarm_handle(c, a, body, user):
    K.need(body.get('note'), _tr('请填处置说明'))
    db.update(c, 'wm_dev_alarm', a['id'], {'handle_status': 'done', 'handler': K.who(user), 'handled_at': K.now(), 'handle_note': body['note']}, raw=True)
    return {'msg': _tr('已处理')}


@action('wm_dev_alarm', 'goto')
def _alarm_goto(c, a, body, user):
    K.need(a.get('carry'), _tr('这条告警没有关联搬运任务'))
    return {'msg': _tr('搬运任务'), 'url': f"/e/wm_carry?q={K.code_of(c, 'wm_carry', a['carry'])}"}


ZONE_DONE = {'locked': '已封锁', 'paused': '已暂停', 'evicted': '已驱离', 'homed': '已归巢', 'normal': '已解除管控'}
ZONE = {'lock': ('locked', 'zone/lock'), 'pause': ('paused', 'zone/pause'), 'evict': ('evicted', 'zone/evict'), 'home': ('homed', 'zone/home'), 'restore': ('normal', 'zone/restore')}


def _zone(act):
    def fn(c, z, body, user):
        st, api = ZONE[act]
        if act != 'restore':
            K.need(body.get('reason'), _tr('请填管控原因'))
        mode = P.p(c, 'wm_rcs_mode')
        cmd = f"Z{K.now().strftime('%y%m%d%H%M%S')}"
        if mode == 'connector':
            ok, res = _call(c, 'wm_rcs_op_zone', {'zone': z['code'], 'map': z.get('map_no'), 'action': act, 'reason': body.get('reason')}, None, api)
            K.need(ok, _tr('RCS 没接受指令：{r}', r=str(res)[:120]), 409)
        elif mode == 'sim':
            _log(c, 'out', api, '/sim/' + api, None, 'ok', 200, '0', 1, {'zone': z['code'], 'action': act}, {'code': '0', 'cmd': cmd})
        vals = {'ctrl_status': st, 'cmd_no': cmd, 'operator': K.who(user), 'changed_at': K.now()}
        if act != 'restore':
            vals.update({'reason': body.get('reason'), 'src_code': body.get('src_code') or z.get('src_code'), 'src_type': body.get('src_type') or z.get('src_type') or 'manual'})
        db.update(c, 'wm_zone_ctrl', z['id'], vals, raw=True)
        return {'msg': _tr('区域 {z}：{s}', z=z['code'], s=_tr(ZONE_DONE[st]))}
    return fn


for _a in ZONE:
    action('wm_zone_ctrl', _a)(_zone(_a))


@action('wm_rcs_log', 'resend')
def _log_resend(c, lg, body, user):
    K.need(lg['direction'] == 'out' and lg.get('carry'), _tr('只有下发的报文能重发'))
    t = db.get(c, 'wm_carry', lg['carry'])
    ok = send(c, t, user)
    db.update(c, 'wm_rcs_log', lg['id'], {'result': 'resent' if ok else 'fail', 'resend_n': int(lg.get('resend_n') or 0) + 1}, raw=True)
    return {'msg': _tr('已重发') if ok else _tr('重发失败')}


@action('wm_point_map', 'toggle')
def _pm_toggle(c, pm, body, user):
    st = 'off' if pm.get('status') == 'on' else 'on'
    db.update(c, 'wm_point_map', pm['id'], {'status': st}, raw=True)
    return {'msg': _tr('已禁用') if st == 'off' else _tr('已启用')}


def pm_saved(c, rid, user, op):
    pm = db.get(c, 'wm_point_map', rid)
    pos = K.code_of(c, 'location', pm.get('location')) if pm.get('pos_type') == 'location' else K.code_of(c, 'storage_area', pm.get('area')) if pm.get('pos_type') == 'area' else pm.get('port')
    vals = {'wms_pos': pos}
    if op == 'create' and not pm.get('created_by'):
        vals['created_by'] = K.who(user)
    db.update(c, 'wm_point_map', rid, vals, raw=True)


def check_points(c, wh=None):
    """校验点位映射：WMS 位置不存在 / 已停用、同一 RCS 点位映射了多个位置、同一库位映射多个点位、允许载具不是已登记的载具种类。"""
    from ..schema_mdm import CARRIER
    t = TABLES['wm_point_map']
    rows = db.rows(c, 'wm_point_map', *([t.c.warehouse == wh] if wh else []))
    probs = []
    seen, seen_loc = {}, {}
    for r in rows:
        if r['pos_type'] == 'location' and not db.get(c, 'location', r.get('location')):
            probs.append(_tr('{c}：库位不存在', c=r['code']))
        if r['pos_type'] == 'area' and not db.get(c, 'storage_area', r.get('area')):
            probs.append(_tr('{c}：库区不存在', c=r['code']))
        k = (r.get('map_no'), r['rcs_code'])
        if k in seen and r['status'] == 'on':
            probs.append(_tr('{c}：RCS 点位 {p} 和 {o} 重复', c=r['code'], p=r['rcs_code'], o=seen[k]))
        seen[k] = r['code']
        if r.get('location') and r['status'] == 'on':
            if r['location'] in seen_loc:
                probs.append(_tr('{c}：库位 {l} 已映射到 {o}', c=r['code'], l=K.code_of(c, 'location', r['location']), o=seen_loc[r['location']]))
            seen_loc[r['location']] = r['code']
        for k2 in K.split_sns(r.get('carriers')):
            if k2 not in CARRIER and k2 not in CARRIER.values():
                probs.append(_tr('{c}：载具种类 {k} 不认识', c=r['code'], k=k2))
        db.update(c, 'wm_point_map', r['id'], {'synced_at': K.now()}, raw=True)
    return probs


def box_sync(c, b, user):
    mode = P.p(c, 'wm_rcs_mode')
    ok, res = (True, {}) if mode == 'sim' else _call(c, 'wm_rcs_op_status', {'carrier': b['code']}, None, 'carrier/query') if mode == 'connector' else (True, {})
    vals = {'wm_bind': 'ok' if ok else 'fail', 'wm_synced_at': K.now()}
    if ok and isinstance(res, dict) and res.get('point'):
        vals['wm_point'] = res['point']
        pm = db.get(c, 'wm_point_map', rcs_code=res['point'])
        if pm:
            vals['wm_pos'] = pm.get('wms_pos')
    t = TABLES['wm_carry']
    busy = db.rows(c, 'wm_carry', t.c.carrier_code == b['code'], t.c.carry_status.in_(('sent', 'running', 'paused')), limit=1)
    vals['wm_task'] = busy[0]['code'] if busy else None
    if b.get('wm_status') != 'disabled':
        vals['wm_status'] = 'moving' if busy else ('loaded' if b.get('wm_content') else 'idle')
    db.update(c, 'box', b['id'], vals, raw=True)
    return ok


@action('box', 'wm_sync')
def _box_sync(c, b, body, user):
    ok = box_sync(c, b, user)
    return {'msg': _tr('已同步绑定') if ok else _tr('同步失败，见接口日志')}


@action('box', 'wm_toggle')
def _box_toggle(c, b, body, user):
    st = 'idle' if b.get('wm_status') == 'disabled' else 'disabled'
    db.update(c, 'box', b['id'], {'wm_status': st}, raw=True)
    return {'msg': _tr('已禁用') if st == 'disabled' else _tr('已启用')}
