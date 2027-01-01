"""车间执行：派工、开工预校验、客户遏制、生产计划、工单变更、工序流转与流转卡、生产批次、用料清单、入库 / 退料申请。

派工状态（工单工序 dispatch）：待派工 → 已派工 → 已接收 →（开工）；可拒收（退回计划员）、暂停 / 恢复、终止剩余。开工先跑预校验，
未通过的不能开工（班长可以豁免，记在开工预检里）。

接口：
  GET  /api/mes/dispatch/list?day=&status=&dispatch=&group=        任务派工列表
  POST /api/mes/dispatch/auto {day, ids?}                          按计划派工：技能有效、当天排了班、负荷最少的人
  GET  /api/mes/dispatch/recommend?wo_op=                          推荐派工对象（带理由）
  POST /api/mes/dispatch/send {ids, assignee?}                     批量派工
  POST /api/mes/dispatch/cancel {ids}                              撤回派工（回到待派工）
  POST /api/mes/dispatch/insert {wo_op | work_order}               插单：优先级 1 并重新排产
  POST /api/mes/precheck {wo_op?, station, employee?, equipment?}  开工预校验（4 个子系统 + 客户遏制），记一条开工预检
  POST /api/mes/precheck/batch {stations, template?}               PC 批量执行 / 代检
  GET  /api/mes/precheck/stations                                  各工作站最近一次预检
  POST /api/mes/precheck/{id}/explain                              未通过原因解释（规则版 / 大模型）
  GET  /api/mes/flowcard/{wo}  /api/mes/flowcard/{wo}.html         工序流转卡（可打印）
  GET  /api/mes/lots/{id}/genealogy                                批次谱系
  POST /api/mes/wo_bom/expand {work_order}                         用料清单：按 BOM 展开（已存在的行只刷新已领 / 已消耗）
  POST /api/mes/wo_bom/kit {work_order}                            按派工备料：给已派工工序要用的待领物料建物料申请
  POST /api/mes/wms/callback {code, status, wms_ref, msg}          WMS 回执（API 密钥 erp.api.write）
  POST /api/mes/plan/from_so {sales_order}                         按销售订单行建生产计划
"""
from ..i18n import _tr
import html
from collections import defaultdict
from datetime import timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import HTMLResponse

from .. import db, perms
from ..auth import current_user
from ..crud import action, attach_labels, label_of, out
from ..schema import TABLES
from ..schema_mes_ext import CHECK_RESULT, DISPATCH_ST, PAUSE_CAT, REJECT_REASON
from ..services import op_rules, report_rules
from .common import (FW_COMMA, ai_text, current_shift, dt_of, emit, employee_of, fnum, need, notify, notify_employee, now, raise_andon, saved, shift_window,
                     to_date, today, who)

router = APIRouter()
P_DISPATCH = 'production.wo_op.dispatch'
P_WAIVE = perms.declare('errorproof.start_check.waive_any', '开工预检：班长豁免 / 强制开工', '现场防错')


# ───────────────────────── 派工 ─────────────────────────
def _op_ctx(c, op):
    wo = db.get(c, 'work_order', op['work_order'])
    proc = db.get(c, 'process', op['process']) if op['process'] else None
    return wo, proc


def _skills_ok(c, emp_id, process):
    sk = [s for s in db.rows(c, 'skill', employee=emp_id) if not process or s['process'] in (process, None)]
    return [s for s in sk if not s['valid_until'] or s['valid_until'] >= today()]


def recommend(c, op, limit=5):
    """推荐派工对象：有这道工序的有效技能（等级高优先）、当天排了班、手上在做的任务少。"""
    wo, proc = _op_ctx(c, op)
    day = (op['plan_start'] or now()).date()
    on_duty = set()
    teams_on = {r['team'] for r in db.rows(c, 'shift_roster', day=day, employee=None) if r['kind'] in ('work', 'overtime', 'duty')}
    personal = {r['employee']: r for r in db.rows(c, 'shift_roster', TABLES['shift_roster'].c.employee.isnot(None), day=day)}
    for e in db.rows(c, 'employee'):
        p = personal.get(e['id'])
        if (p and p['kind'] in ('work', 'overtime', 'duty')) or (not p and e['team'] in teams_on):
            on_duty.add(e['id'])
    ot = TABLES['wo_op']
    load = defaultdict(int)
    for r in db.rows(c, 'wo_op', ot.c.status.in_(('ready', 'running', 'waiting')), ot.c.assignee.isnot(None)):
        load[r['assignee']] += 1
    cand = []
    sk = db.rows(c, 'skill', process=op['process']) if op['process'] else db.rows(c, 'skill')
    for s in sk:
        if s['valid_until'] and s['valid_until'] < today():
            continue
        e = db.get(c, 'employee', s['employee'])
        if not e:
            continue
        score = int(s['level'] or 2) * 10 + (20 if e['id'] in on_duty else 0) - load[e['id']] * 5
        why = [_tr('技能等级 L{v}', v=s['level'] or 2), _tr('当班') if e['id'] in on_duty else _tr('不在排班'), _tr('在手任务 {n}', n=load[e['id']])]
        cand.append({'employee': e['id'], 'name': e['name'], 'code': e['code'], 'score': score, 'why': _tr('，').join(why)})
    best = {}
    for x in sorted(cand, key=lambda x: -x['score']):
        best.setdefault(x['employee'], x)
    return list(best.values())[:limit]


@router.get('/api/mes/dispatch/recommend')
def recommend_api(wo_op: int, user=Depends(perms.require('production.wo_op.read'))):
    with db.engine.connect() as c:
        op = db.get(c, 'wo_op', wo_op)
        need(op, _tr('工序任务不存在'), 404)
        return {'items': recommend(c, op)}


@router.get('/api/mes/dispatch/list')
def dispatch_list(day: str = '', status: str = '', dispatch: str = '', group: str = '', q: str = '', user=Depends(perms.require('production.wo_op.read'))):
    ot, wt = TABLES['wo_op'], TABLES['work_order']
    cond = [wt.c.status.in_(('released', 'in_progress'))]
    if status:
        cond.append(ot.c.status.in_(status.split(',')))
    else:
        cond.append(ot.c.status != 'done')
    state = []          # 派工状态单独放：各状态的个数不受当前选中的状态影响
    if dispatch:
        ds = dispatch.split(',')
        state.append(sa.or_(ot.c.dispatch.in_(ds), ot.c.dispatch.is_(None)) if 'pending' in ds else ot.c.dispatch.in_(ds))
    if group:
        cond.append(ot.c.station_group == group)
    d = to_date(day)
    if d:
        cond.append(sa.or_(sa.and_(ot.c.plan_start < dt_of(d) + timedelta(days=1), sa.or_(ot.c.plan_end.is_(None), ot.c.plan_end >= dt_of(d))), ot.c.status == 'running'))
    with db.engine.connect() as c:
        for entity in ('work_order', 'wo_op'):          # 数据范围：和工单、工序列表一样，只列自己看得到的
            scope = perms.scope_cond(user, entity)
            if scope is not None:
                cond.append(scope)
        kw = q.strip().lower()
        if kw:          # 先按关键词筛再取前 500 条：排在后面的任务也搜得到
            mt, pt, et = (TABLES[k] for k in ('material', 'process', 'employee'))

            def has(*cols):
                return sa.func.lower(sa.func.coalesce(cols[0], '') + (' ' + sa.func.coalesce(cols[1], '') if len(cols) > 1 else '')).contains(kw, autoescape=True)
            cond.append(sa.or_(has(wt.c.code), has(ot.c.station_group),
                               wt.c.product.in_(sa.select(mt.c.id).where(has(mt.c.code, mt.c.name))),
                               ot.c.process.in_(sa.select(pt.c.id).where(has(pt.c.name))),
                               ot.c.assignee.in_(sa.select(et.c.id).where(has(et.c.code, et.c.name)))))
        rows = [dict(r) for r in c.execute(sa.select(ot, wt.c.code.label('wo_code'), wt.c.product.label('product_id'), wt.c.priority.label('priority'))
                                          .join(wt, wt.c.id == ot.c.work_order).where(*cond, *state).order_by(wt.c.priority, ot.c.plan_start, ot.c.seq).limit(500)).mappings()]
        counts = defaultdict(int)
        for k, n in c.execute(sa.select(ot.c.dispatch, sa.func.count()).join(wt, wt.c.id == ot.c.work_order).where(*cond).group_by(ot.c.dispatch)):
            counts[k or 'pending'] += n
        attach_labels(c, 'wo_op', rows)
        prods = {m['id']: f"{m['code']} {m['name']}" for m in db.rows(c, 'material', TABLES['material'].c.id.in_({r['product_id'] for r in rows} or {-1}))}
        procs = {p['id']: p['name'] for p in db.rows(c, 'process')}
        res = []
        for r in rows:
            r['product'] = prods.get(r['product_id'], '')
            r['process_name'] = procs.get(r['process'], '')
            r['dispatch'] = r.get('dispatch') or 'pending'
            r['hours'] = round((r['plan_end'] - r['plan_start']).total_seconds() / 3600, 2) if r['plan_start'] and r['plan_end'] else None
            r['conflict'] = bool(r.get('conflicts'))
            res.append(r)
        counts['conflict'] = sum(r['conflict'] for r in res)
        owner_only = report_rules.rules(c)['require_owner']
    return {'items': out(res), 'counts': dict(counts), 'owner_only': owner_only}


ASSIGNABLE = (None, 'pending', 'rejected')        # 只有这几种派工状态可以派工 / 改派；已派工、已接收的要先撤回，或用“改派”换人


def assign_block(c, op):
    """不能派工的原因（能派工返回 None）。任务派工、批量派工、按计划派工、接口都走这一条规则。"""
    if op['status'] == 'done':
        return _tr('工序已完成')
    d = op.get('dispatch') or None
    if d in ('sent', 'accepted') and not op.get('assignee'):          # 开工的账号没有绑定员工，没记到人 = 还没派过人
        d = None
    if op_started(op) and op.get('assignee') and d != 'rejected':          # 没派过人的（设备自动报工开的工）、被拒收的，开工后照样能派
        return _tr('工序已开工，换人请用“改派”')
    if d not in ASSIGNABLE:
        e = db.get(c, 'employee', op['assignee']) if op.get('assignee') else None
        who_ = f"{e['code']} {e['name']}" if e else _tr('（未指定）')
        return _tr('工序已派给 {e}（{s}），换人请用“改派”，或先撤回派工', e=who_, s=_tr(DISPATCH_ST.get(d, d)))
    wo = db.get(c, 'work_order', op['work_order'])
    if wo and wo['status'] not in ('released', 'in_progress'):
        return _tr('工单不是已下达 / 生产中，不能派工')
    return None


def recall_block(op):
    """不能撤回派工的原因（能撤回返回 None）：只撤回已派工 / 已接收、还没开工的。"""
    if op['status'] in ('running', 'done') or op.get('act_start'):
        return _tr('工序已开工，不能撤回派工；换人请用“改派”')
    if (op.get('dispatch') or 'pending') not in ('sent', 'accepted'):
        return _tr('这个工序还没有派工，不用撤回')
    return None


def _send(c, op, assignee, user):
    op = op_rules.lock_op(c, op['id'])
    b = assign_block(c, op)
    if b:
        raise HTTPException(409, b)
    a = int(assignee) if assignee else op['assignee']
    need(a and db.get(c, 'employee', a), _tr('请选择派工对象'))
    s = current_shift(c, op['plan_start'] or now())
    wo = db.get(c, 'work_order', op['work_order'])
    if op_started(op):          # 已经在做的不用再接收、开工，派给谁就由谁接着做
        db.update(c, 'wo_op', op['id'], {'assignee': a, 'dispatch': 'accepted', 'sent_at': now(), 'shift': op.get('shift') or (s['id'] if s else None),
                                         'accepted_by': None, 'accepted_at': None, 'reject_reason': None}, raw=True)
        notify_employee(c, a, _tr('新派工任务：{wo}-{seq}', wo=wo['code'], seq=op['seq']), _tr('接着做：已完成 {a} / {b}', a=op['qty_good'] or 0, b=op['qty_plan'] or 0),
                        link='/station', source=_tr('任务派工'))
        return
    db.update(c, 'wo_op', op['id'], {'assignee': a, 'dispatch': 'sent', 'sent_at': now(), 'shift': op.get('shift') or (s['id'] if s else None),
                                     'accepted_by': None, 'accepted_at': None, 'reject_reason': None,
                                     'status': 'ready' if op['status'] == 'waiting' and op['seq'] == _first_seq(c, op) else op['status']}, raw=True)
    notify_employee(c, a, _tr('新派工任务：{wo}-{seq}', wo=wo['code'], seq=op['seq']), _tr('计划数量 {n}', n=op['qty_plan']), link='/station', source=_tr('任务派工'))


def _first_seq(c, op):
    ot = TABLES['wo_op']
    return c.execute(sa.select(sa.func.min(ot.c.seq)).where(ot.c.work_order == op['work_order'])).scalar()


@action('wo_op', 'send')
def _op_send(c, op, body, user):
    _send(c, op, body.get('assignee'), user)
    return {'msg': _tr('已派工')}


@action('wo_op', 'dispatch')
def _op_dispatch(c, op, body, user):
    """派工 = 指定人员，任务同时出现在他的手机页面和工位终端上（和任务派工页的"派工"一样）。"""
    need(body.get('assignee') or op.get('assignee'), _tr('请选择派工对象'))
    _send(c, op, body.get('assignee'), user)
    e = db.get(c, 'employee', db.get(c, 'wo_op', op['id'])['assignee'])
    return {'msg': _tr('已派工给 {e}', e=f"{e['code']} {e['name']}" if e else '')}


def _recall(c, op):
    b = recall_block(op)
    if b:
        raise HTTPException(409, b)
    # 连“派工给”一起清空：撤回之后这道工序谁都没派；原来派给谁在操作日志里查
    db.update(c, 'wo_op', op['id'], {'dispatch': 'pending', 'assignee': None, 'sent_at': None, 'accepted_at': None, 'accepted_by': None}, raw=True)


@action('wo_op', 'recall')
def _op_recall(c, op, body, user):
    _recall(c, op)
    return {'msg': _tr('已撤回派工，可以重新派工')}


@action('wo_op', 'reassign')
def _op_reassign(c, op, body, user):
    """改派：还没开工的 = 撤回再派给新的人；已经开工的（换班、请假）直接换人，开工时间和已报数量不变，之后由新的人报工。"""
    op = op_rules.lock_op(c, op['id'])
    wo = db.get(c, 'work_order', op['work_order'])
    a = employee_of(c, body.get('assignee'))
    need(a, _tr('请选择派工对象'))
    going = op_started(op) and op.get('dispatch') in (None, '', 'pending')          # 按排班预先定了人、还没派工，设备就自动开工的
    need(op.get('assignee') and op['status'] != 'done' and (going or op.get('dispatch') in ('sent', 'accepted', 'paused')), _tr('这个工序没有派出去的任务，请直接派工'), 409)
    need(a['id'] != op['assignee'], _tr('这个工序已经派给 {n}', n=a['name']), 409)
    if not op_started(op):
        if op['dispatch'] == 'paused':          # 还没开工就暂停的：暂停记录照旧，换人以后由新的人恢复
            db.update(c, 'wo_op', op['id'], {'assignee': a['id']}, raw=True)
        else:
            _recall(c, op)
            _send(c, op, a['id'], user)
    else:
        need(wo and wo['status'] in ('released', 'in_progress'), _tr('工单不是已下达 / 生产中，不能派工'), 409)
        db.update(c, 'wo_op', op['id'], {'assignee': a['id'], 'dispatch': 'accepted' if going else op['dispatch']}, raw=True)
        notify_employee(c, a['id'], _tr('新派工任务：{wo}-{seq}', wo=wo['code'], seq=op['seq']), _tr('接着做：已完成 {a} / {b}', a=op['qty_good'] or 0, b=op['qty_plan'] or 0),
                        link='/station', source=_tr('任务派工'))
    return {'msg': _tr('已改派给 {e}', e=f"{a['code']} {a['name']}")}


def _by(c, op, user):
    """接收人、开工人：代操作的写明代谁。"""
    if not op_rules.on_behalf(op, user):
        return who(user)
    e = db.get(c, 'employee', op['assignee'])
    return _tr('{a}（代 {b}）', a=who(user), b=e['name'] if e else '')


@action('wo_op', 'accept')
def _op_accept(c, op, body, user):
    op = op_rules.check_action(c, op, 'accept', body, user)
    need(op['status'] not in ('running', 'done') and not op.get('act_start'), _tr('工序已开工'))
    need(op.get('dispatch') == 'sent' and op.get('assignee'), _tr('还没有派工的工序不用接收，请先派工'), 409)
    db.update(c, 'wo_op', op['id'], {'dispatch': 'accepted', 'accepted_at': now(), 'accepted_by': _by(c, op, user)}, raw=True)
    return {'msg': _tr('已接收')}


@action('wo_op', 'reject')
def _op_reject(c, op, body, user):
    op = op_rules.check_action(c, op, 'reject', body, user)
    reason = body.get('reason') or ''
    need(reason in REJECT_REASON, _tr('请选择拒收原因'))
    need(op.get('assignee'), _tr('还没有派工的工序不用拒收'), 409)
    need(not op_started(op) and op.get('dispatch') == 'sent', _tr('任务状态已变化，请刷新任务列表'), 409)
    text = _tr('{r}：{n}', r=_tr(REJECT_REASON.get(reason, reason)), n=body['note']) if body.get('note') else _tr(REJECT_REASON.get(reason, reason))
    wo = db.get(c, 'work_order', op['work_order'])
    db.update(c, 'wo_op', op['id'], {'dispatch': 'rejected', 'reject_reason': text[:190]}, raw=True)
    notify(c, _tr('派工任务被拒收：{wo}-{seq}', wo=wo['code'], seq=op['seq']), text, role='planner', level='warn', link='/mes/dispatch', source=_tr('任务派工'))
    andon = None
    if reason in ('equipment', 'material'):
        eq = _op_equipment(c, op)
        andon = raise_andon(c, 'equipment' if reason == 'equipment' else 'material', _tr('派工拒收：{t}（{wo}-{seq}）', t=text, wo=wo['code'], seq=op['seq']),
                            equipment=eq['id'] if eq else None, station=op['station_group'], by=who(user))
    return {'msg': _tr('已拒收，任务退回计划员重新派工') + (_tr('，已同时触发安灯') if andon else '')}


def _op_equipment(c, op):
    if op.get('workstation'):
        w = db.get(c, 'workstation', op['workstation'])
        if w and w['equipment']:
            return db.get(c, 'equipment', w['equipment'])
    w = db.get(c, 'workstation', code=op['station_group'] or '') or db.get(c, 'workstation', group=op['station_group'] or '-')
    return db.get(c, 'equipment', w['equipment']) if w and w['equipment'] else None


@action('wo_op', 'start')
def _op_start(c, op, body, user):
    need(op['status'] != 'done', _tr('工序已完成'))
    op = op_rules.check_action(c, op, 'start', body, user)
    eq = _op_equipment(c, op)
    emp = employee_of(c, body.get('employee') or op['assignee'] or user.get('employee'))
    rec = precheck(c, op, emp, eq, body.get('station') or (eq['code'] if eq else op['station_group']), user)
    if rec['result'] == 'fail':
        if not (body.get('force') and perms.can(user, P_WAIVE)):
            raise HTTPException(409, _tr('开工预校验未通过：{x}', x=rec['explain']))
        db.update(c, 'start_check', rec['id'], {'result': 'waived', 'waived_by': who(user)}, raw=True)
    vals = {'status': 'running', 'dispatch': 'accepted', 'act_start': op['act_start'] or now(), 'accepted_at': op.get('accepted_at') or now(),
            'accepted_by': op.get('accepted_by') or _by(c, op, user),
            'assignee': op['assignee'] or (emp['id'] if emp else None)}
    db.update(c, 'wo_op', op['id'], vals, raw=True)
    wo = db.get(c, 'work_order', op['work_order'])
    if wo['status'] == 'released':
        db.update(c, 'work_order', wo['id'], {'status': 'in_progress'}, raw=True)
    return {'msg': _tr('已开工') + (_tr('（预检警告：{x}）', x=rec['explain']) if rec['result'] == 'warn' else ''), 'check': rec['id']}


@action('wo_op', 'pause')
def _op_pause(c, op, body, user):
    cat = body.get('category') or 'plan_change'
    need(cat in PAUSE_CAT, _tr('请选择暂停原因'))
    op = op_rules.check_action(c, op, 'pause', body, user)
    eq = _op_equipment(c, op)
    wo = db.get(c, 'work_order', op['work_order'])
    andon = None
    if cat in ('abn_eq', 'abn_q'):
        andon = raise_andon(c, 'equipment' if cat == 'abn_eq' else 'quality', _tr('暂停生产：{t} {wo}-{seq} {n}', t=_tr(PAUSE_CAT[cat]), wo=wo['code'], seq=op['seq'],
                                                                                n=body.get('note') or ''), equipment=eq['id'] if eq else None,
                            station=eq['code'] if eq else op['station_group'], by=who(user))
    pid = db.insert(c, 'op_pause', {'wo_op': op['id'], 'work_order': op['work_order'], 'equipment': eq['id'] if eq else None, 'station': eq['code'] if eq else op['station_group'],
                                    'category': cat, 'reason': body.get('note') or '', 'expect_min': int(fnum(body.get('expect_min'), 0)) or None, 'start': now(),
                                    'andon': andon, 'by': who(user), 'status': 'paused'}, raw=True)
    db.update(c, 'wo_op', op['id'], {'dispatch': 'paused'}, raw=True)
    return {'msg': _tr('已暂停，开始记录停机时间') + (_tr('，已触发安灯') if andon else ''), 'id': pid}


def _resume(c, p, user):
    m = round((now() - p['start']).total_seconds() / 60, 1)
    db.update(c, 'op_pause', p['id'], {'status': 'resumed', 'end': now(), 'minutes': m}, raw=True)
    if p['wo_op']:
        op = db.get(c, 'wo_op', p['wo_op'])
        if op and op.get('dispatch') == 'paused':
            db.update(c, 'wo_op', op['id'], {'dispatch': 'accepted'}, raw=True)
    return m


@action('wo_op', 'resume')
def _op_resume(c, op, body, user):
    ps = db.rows(c, 'op_pause', wo_op=op['id'], status='paused')
    for p in ps:
        _resume(c, p, user)
    db.update(c, 'wo_op', op['id'], {'dispatch': 'accepted'}, raw=True)
    return {'msg': _tr('已恢复生产')}


@action('op_pause', 'resume')
def _pause_resume(c, p, body, user):
    m = _resume(c, p, user)
    return {'msg': _tr('已恢复，暂停 {m} 分钟', m=m)}


@action('wo_op', 'terminate')
def _op_terminate(c, op, body, user):
    op = op_rules.check_action(c, op, 'terminate', body, user)
    rem = max(0, (op['qty_plan'] or 0) - (op['qty_good'] or 0))
    db.update(c, 'wo_op', op['id'], {'status': 'done', 'dispatch': 'terminated', 'qty_terminated': rem, 'act_end': now()}, raw=True)
    ot = TABLES['wo_op']
    nxt = c.execute(sa.select(ot).where((ot.c.work_order == op['work_order']) & (ot.c.seq > op['seq'])).order_by(ot.c.seq).limit(1)).mappings().first()
    if nxt and nxt['status'] == 'waiting':
        db.update(c, 'wo_op', nxt['id'], {'status': 'ready'}, raw=True)
    return {'msg': _tr('已终止剩余 {n} 件', n=rem)}


# ───────────────────────── 工单工序的增删改 ─────────────────────────
# 工单草稿 / 已下达（还没开工）时可以增删改、调顺序；生产中只能给还没开工的工序改工位、模具和计划时间（到派工、领模时才定）；
# 开工了的工序只能补记工位和模具；工单完工 / 关闭 / 取消后都不能改。只管通用接口（界面、导入、开放接口），派工、报工这些内部流程照常写。
OP_OPEN_WO = ('draft', 'released')
OP_LATE_FIELDS = {'workstation', 'tooling', 'station_group', 'plan_start', 'plan_end', 'shift', 'machines', 'setup_min'}
OP_RUNNING_FIELDS = {'workstation', 'tooling'}


def op_started(op) -> bool:
    return op['status'] in ('running', 'done') or bool(op.get('act_start')) or bool((op.get('qty_good') or 0) + (op.get('qty_ng') or 0))


def _same(a, b) -> bool:
    def norm(v):
        v = db.jsonable(v)
        if v in (None, ''):
            return ''
        if isinstance(v, float) and v.is_integer():
            v = int(v)
        return str(v)
    return norm(a) == norm(b)


def _seq_taken(c, op_wo, seq, own_id=None):
    ot = TABLES['wo_op']
    q = sa.select(sa.func.count()).select_from(ot).where((ot.c.work_order == op_wo) & (ot.c.seq == seq))
    if own_id:
        q = q.where(ot.c.id != own_id)
    return c.execute(q).scalar()


def _restage(c, wid):
    """工单还没有工序开工时，按顺序重排"可开工"：第一道可开工，其余待开工（加工序、删工序、调顺序之后）。"""
    ot = TABLES['wo_op']
    ops = db.rows(c, 'wo_op', order=ot.c.seq, work_order=wid)
    if any(op_started(o) for o in ops):
        return False
    for i, o in enumerate(ops):
        st = 'ready' if i == 0 else 'waiting'
        if o['status'] != st:
            db.update(c, 'wo_op', o['id'], {'status': st}, raw=True)
    return True


def _reschedule(c):
    """工单已下达时，工序增删、调顺序之后重新排产（和下达时一样），排不了不挡保存。"""
    from ..services.production import schedule
    try:
        with c.begin_nested():
            schedule(c)
    except Exception:   # noqa: BLE001
        import logging
        logging.getLogger('mes.floor').exception('reschedule after wo_op change')


def _machine_codes(c, text):
    """手工选的排产设备：设备编码或没绑设备的工位编码，逗号分隔。→ (规整后的编码, 是不是指定了设备)"""
    codes = list(dict.fromkeys(x.strip() for x in str(text or '').replace(chr(0xff0c), ',').split(',') if x.strip()))
    for x in codes:
        if not db.get(c, 'equipment', code=x) and not db.get(c, 'workstation', code=x):
            raise HTTPException(400, _tr('没有设备 {x}', x=x))
    return ','.join(codes), bool(codes)


def op_before_update(c, entity, cur, data, user):
    if entity != 'wo_op':
        return
    c.info.setdefault('wo_op_moved', set()).discard(cur['id'])          # c.info 跟着连接回连接池：去掉上次失败的请求可能留下的标记
    wo = db.get(c, 'work_order', cur['work_order'])
    # 整行回传也行：系统维护的审计字段、空开关、数字和日期的等价写法不算改动
    for k in ('created_by', 'updated_by', 'created_at', 'updated_at'):
        data.pop(k, None)
    if cur.get('inserted') is None and data.get('inserted') is False:
        data.pop('inserted')
    try:
        values = db.coerce(entity, {k: v for k, v in data.items() if k in TABLES['wo_op'].c})
    except ValueError as ex:
        raise HTTPException(400, str(ex))
    changed = {k for k, v in values.items() if k in TABLES['wo_op'].c and k != 'ext' and not _same(cur.get(k), v)}
    if not changed or not wo:
        return
    if wo['status'] not in OP_OPEN_WO + ('in_progress',):
        raise HTTPException(409, _tr('工单{s}，工序不能再修改', s=_tr(WO_ST_TEXT.get(wo['status'], wo['status']))))
    if op_started(cur):
        bad = changed - OP_RUNNING_FIELDS
        if cur['status'] == 'done':
            raise HTTPException(409, _tr('工序已完成'))
        if bad:
            raise HTTPException(409, _tr('工序已开工，只能补记工作站和模具'))
    elif wo['status'] == 'in_progress':
        bad = changed - OP_LATE_FIELDS
        if bad:
            raise HTTPException(409, _tr('工单已在生产中：还没开工的工序只能改工位、工作站、模具和计划时间；顺序、工序和数量请在开工前调整'))
    need('work_order' not in changed, _tr('工序不能换到别的工单'))
    if 'machines' in changed:          # 手工选了设备：以后排产只用这几台；清空 = 交还给排产自动选
        data['machines'], data['machines_fixed'] = _machine_codes(c, data.get('machines'))
    if 'seq' in changed:
        need(data.get('seq') not in (None, ''), _tr('请填写顺序'))
        if _seq_taken(c, cur['work_order'], int(data['seq']), cur['id']):
            raise HTTPException(400, _tr('顺序 {n} 在这个工单里已经有了', n=data['seq']))
        c.info['wo_op_moved'].add(cur['id'])          # 保存之后重排"可开工"、重新排产（op_saved）


def op_saved(c, entity, rid, user, op):
    if entity != 'wo_op':
        return
    o = db.get(c, 'wo_op', rid)
    wo = db.get(c, 'work_order', o['work_order']) if o else None
    if not wo:
        return
    if op == 'create':
        if wo['status'] not in OP_OPEN_WO:
            raise HTTPException(409, _tr('工单已开始生产（或已结束），不能再加工序'))
        vals = {}
        if o['seq'] in (None, ''):          # 不填顺序：排在最后（草稿工单还没生成工序时，排在工艺路线最后一步之后，下达时不会替掉路线的步骤）
            ot = TABLES['wo_op']
            mx = c.execute(sa.select(sa.func.max(ot.c.seq)).where((ot.c.work_order == wo['id']) & (ot.c.id != rid))).scalar() or 0
            if wo['status'] == 'draft':
                route = wo['route'] or (db.get(c, 'route', product=wo['product'], status='active') or {}).get('id')
                if route:
                    rs = TABLES['route_step']
                    mx = max(mx, c.execute(sa.select(sa.func.max(rs.c.seq)).where(rs.c.route == route)).scalar() or 0)
            vals['seq'] = mx + 10
        elif _seq_taken(c, wo['id'], o['seq'], rid):
            raise HTTPException(400, _tr('顺序 {n} 在这个工单里已经有了', n=o['seq']))
        if o.get('machines'):
            vals['machines'], vals['machines_fixed'] = _machine_codes(c, o['machines'])
        if not o['qty_plan'] and wo['status'] != 'draft':          # 草稿工单先空着，下达时取工单数量：草稿期间工单数量还会改
            vals['qty_plan'] = wo['qty']
        if vals:
            db.update(c, 'wo_op', rid, vals, raw=True)
    moved = c.info.get('wo_op_moved') or set()
    if op == 'create' or rid in moved:
        moved.discard(rid)
        if wo['status'] == 'released' and _restage(c, wo['id']):
            _reschedule(c)


def op_before_delete(c, entity, cur):
    if entity != 'wo_op':
        return
    wo = db.get(c, 'work_order', cur['work_order'])
    if wo and wo['status'] not in OP_OPEN_WO:
        raise HTTPException(409, _tr('工单已开始生产（或已结束），工序不能删除'))
    if op_started(cur):
        raise HTTPException(409, _tr('工序已开工，不能删除'))


def op_deleted(c, entity, cur):
    """crud.AFTER_DELETE：删掉工序后，剩下的重排"可开工"、重新排产。"""
    if entity != 'wo_op':
        return
    wo = db.get(c, 'work_order', cur['work_order'])
    if wo and wo['status'] == 'released' and _restage(c, wo['id']):
        _reschedule(c)


WO_ST_TEXT = {'completed': '已完工', 'closed': '已关闭', 'cancelled': '已取消', 'draft': '草稿', 'released': '已下达', 'in_progress': '生产中'}


def _visible(user, ops):
    """只派自己数据范围内的工序。"""
    return [o for o in ops if perms.in_scope(user, 'wo_op', o)]


def _dispatch_many(c, ops, body, user, auto):
    """一次派多个：指定了人就都派给他；没指定的，已经选好人的派给选好的人，其余派给推荐的第一名（技能、当班、在手任务）。"""
    skipped, locked, sent = [], [], []
    for op in ops:
        oid = op['id']
        op = op_rules.lock_op(c, oid)
        if assign_block(c, op):          # 已派工 / 已接收 / 有人在做的不再派（不覆盖已派的人）
            locked.append(oid)
            continue
        refused = op['assignee'] if op.get('dispatch') == 'rejected' else None          # 拒收过的不再派回给同一个人
        a = (None if auto else body.get('assignee')) or (None if refused else op['assignee'])
        if not a:
            a = next((r['employee'] for r in recommend(c, op, None) if r['employee'] != refused), None)
        if not a:
            skipped.append(oid)
            continue
        _send(c, op, a, user)
        sent.append(oid)
    msg = _tr('按计划派工：{n} / {t} 个任务已派工', n=len(sent), t=len(ops)) if auto else _tr('已派工 {n} 个任务', n=len(sent))
    if skipped:
        msg += _tr('，{k} 个没有可推荐的人，请单独派工', k=len(skipped))
    if locked:
        msg += _tr('，{k} 个已派工 / 已开工的没有重复派工', k=len(locked))
    return {'ok': True, 'sent': len(sent), 'total': len(ops), 'skipped': skipped, 'locked': locked, 'msg': msg}


@router.post('/api/mes/dispatch/send')
def dispatch_send(body: dict = Body(...), user=Depends(perms.require(P_DISPATCH))):
    ot = TABLES['wo_op']
    with db.engine.begin() as c:
        return _dispatch_many(c, _visible(user, db.rows(c, 'wo_op', ot.c.id.in_([int(x) for x in body.get('ids') or []]), order=ot.c.id)), body, user, False)


@router.post('/api/mes/dispatch/cancel')
def dispatch_cancel(body: dict = Body(...), user=Depends(perms.require(P_DISPATCH))):
    n, why = 0, []
    with db.engine.begin() as c:
        for i in body.get('ids') or []:
            op = db.get(c, 'wo_op', int(i))
            if not op:
                continue
            b = recall_block(op)
            if b:
                why.append(b)
                continue
            _recall(c, op)
            n += 1
    if not n and why:
        raise HTTPException(409, why[0])
    return {'ok': True, 'msg': _tr('已撤回 {n} 个任务', n=n) + (_tr('，{k} 个不能撤回：{w}', k=len(why), w=why[0]) if why else '')}


@router.post('/api/mes/dispatch/auto')
def dispatch_auto(body: dict = Body(default={}), user=Depends(perms.require(P_DISPATCH))):
    """按计划派工：选定日期里计划开始的、还没派工的任务，直接派给推荐的第一名。"""
    d = to_date(body.get('day')) or today()
    ot, wt = TABLES['wo_op'], TABLES['work_order']
    with db.engine.begin() as c:
        q = sa.select(ot).join(wt, wt.c.id == ot.c.work_order).where(wt.c.status.in_(('released', 'in_progress')) & (ot.c.status != 'done')
                                                                    & sa.or_(ot.c.dispatch.is_(None), ot.c.dispatch.in_(('pending', 'rejected'))))
        if body.get('ids'):
            q = q.where(ot.c.id.in_([int(x) for x in body['ids']]))
        else:
            q = q.where((ot.c.plan_start >= dt_of(d)) & (ot.c.plan_start < dt_of(d) + timedelta(days=1)))
        ops = [dict(r) for r in c.execute(q.order_by(wt.c.priority, ot.c.plan_start)).mappings()]
        return _dispatch_many(c, _visible(user, ops), body, user, True)


@router.post('/api/mes/dispatch/insert')
def dispatch_insert(body: dict = Body(...), user=Depends(perms.require('production.work_order.update'))):
    """插单：工单优先级改为 1，标记插单，重新排产。"""
    from ..services.production import schedule
    with db.engine.begin() as c:
        op = db.get(c, 'wo_op', int(body['wo_op'])) if body.get('wo_op') else None
        wid = op['work_order'] if op else int(body.get('work_order') or 0)
        wo = db.get(c, 'work_order', wid)
        need(wo, _tr('工单不存在'), 404)
        db.update(c, 'work_order', wid, {'priority': 1}, raw=True)
        for o in db.rows(c, 'wo_op', work_order=wid):
            if o['status'] != 'done':
                db.update(c, 'wo_op', o['id'], {'inserted': True}, raw=True)
        late = schedule(c)
    return {'ok': True, 'msg': _tr('{code} 已插单并重新排产', code=wo['code']), 'late': late}


# ───────────────────────── 开工预校验 ─────────────────────────
PRECHECK_HOOKS: list = []          # fn(c, 工单工序, 工单) -> 检查项 {key, name, source, status, detail} | None
CHECK_NAMES = {'people': '工人资质', 'route': '工艺路线 / PPAP', 'equipment': '设备', 'material': '物料', 'containment': '客户遏制'}
FIX_DEFAULT = '联系班长'


def _item(key, source, status, detail):
    return {'key': key, 'name': _tr(CHECK_NAMES[key]), 'source': source, 'status': status, 'detail': detail}


def precheck(c, op, emp, eq, station, user=None, template=None, record=True) -> dict:
    """开工预校验：① 工人资质（技能 / 工作站授权 / 禁岗）② 工艺路线 / PPAP（路线生效、参数包 / 工艺窗口、首检）③ 设备（状态、维修单、点检、模具、防错装置）
    ④ 物料（齐套、用料清单）⑤ 客户遏制（有执行中的遏制单要确认加严措施）。返回开工预检记录。"""
    items = []
    wo = db.get(c, 'work_order', op['work_order']) if op else None
    process = op['process'] if op else None
    product = wo['product'] if wo else None
    # ① 资质
    if not emp:
        items.append(_item('people', 'HR', 'fail', _tr('没有上岗人员：请先刷卡 / 登录上岗')))
    else:
        sk_all = db.rows(c, 'skill', process=process) if process else []
        mine = [s for s in sk_all if s['employee'] == emp['id']]
        valid = [s for s in mine if not s['valid_until'] or s['valid_until'] >= today()]
        ws = db.get(c, 'workstation', code=station) if station else None
        auths = db.rows(c, 'station_auth', workstation=ws['id']) if ws else []
        my_auth = [a for a in auths if a['employee'] == emp['id'] and a['status'] != 'revoked' and (not a['valid_until'] or a['valid_until'] >= today())]
        banned = [r for r in db.rows(c, 'esop_read', employee=emp['id'], status='banned')]
        if banned:
            items.append(_item('people', 'HR', 'fail', _tr('{n} 有作业指导未通过考核，禁岗培训中', n=emp['name'])))
        elif auths and not my_auth:
            items.append(_item('people', 'HR', 'fail', _tr('{n} 没有工作站 {w} 的有效授权', n=emp['name'], w=station)))
        elif sk_all and not valid:
            items.append(_item('people', 'HR', 'fail', _tr('{n} 没有该工序的有效技能（或已过期）', n=emp['name'])))
        elif valid and all((s['level'] or '2') == '1' for s in valid):
            items.append(_item('people', 'HR', 'warn', _tr('{n} 是学徒，需要带教', n=emp['name'])))
        else:
            until = min((s['valid_until'] for s in valid if s['valid_until']), default=None)
            items.append(_item('people', 'HR', 'pass', _tr('{n} 资质有效', n=emp['name']) + (_tr('，有效至 {d}', d=until) if until else '')))
    # ② 工艺路线 / 参数包
    if op and wo:
        route = db.get(c, 'route', wo['route']) if wo['route'] else None
        st = 'pass'
        det = []
        if not route or route['status'] != 'active':
            st, det = 'fail', [_tr('工艺路线未生效')]
        else:
            det.append(_tr('工艺路线 {c} {v}', c=route['code'], v=route['version'] or ''))
        packs = db.rows(c, 'param_pack', product=product, process=process) if process else []
        if packs and not any(p['status'] == 'active' for p in packs):
            st = 'fail'
            det.append(_tr('工艺参数包没有生效版本'))
        elif packs:
            det.append(_tr('参数包 {c} V{v}', c=next(p for p in packs if p['status'] == 'active')['code'], v=next(p for p in packs if p['status'] == 'active')['version']))
        from ..services.gates import fai_required, fai_status
        if fai_required(c, op):
            ok, _ = fai_status(c, op)
            if not ok and st == 'pass':
                st = 'warn'
                det.append(_tr('首件未放行，开工后先做首件'))
        ecn_block = [x for x in db.rows(c, 'ecn_wo', work_order=wo['id'], decision='block') if not x['released']]
        if ecn_block:
            st = 'fail'
            det.append(_tr('工艺变更要求停工待处置'))
        items.append(_item('route', 'PLM', st, _tr('；').join(det)))
    # ③ 设备
    if eq:
        st, det = 'pass', [f"{eq['code']} {eq['status'] or ''}".strip()]
        if eq['status'] == 'down':
            st = 'fail'
        elif eq['status'] in ('offline', None):
            st = 'warn'
            det.append(_tr('设备未联网，状态以现场确认为准'))
        if db.rows(c, 'repair_order', TABLES['repair_order'].c.status.in_(('reported', 'assigned', 'repairing')), equipment=eq['id']):
            st = 'fail'
            det.append(_tr('有未完成的维修单'))
        mt = TABLES['maint_plan']
        if db.rows(c, 'maint_plan', mt.c.next_due < today(), equipment=eq['id']) and st == 'pass':
            st = 'warn'
            det.append(_tr('点检 / 保养已逾期'))
        for t in db.rows(c, 'tooling', equipment=eq['id'], status='in_use'):
            if t['life_shots'] and (t['shots'] or 0) >= t['life_shots']:
                st = 'fail'
                det.append(_tr('模具 {c} 已到寿命', c=t['code']))
            elif t['maint_every'] and (t['shots'] or 0) - (t['last_maint_shots'] or 0) >= t['maint_every'] and st == 'pass':
                st = 'warn'
                det.append(_tr('模具 {c} 到保养模次', c=t['code']))
        ws = db.get(c, 'workstation', equipment=eq['id'])
        for d in (db.rows(c, 'ep_device', workstation=ws['id']) if ws else []):
            if d['status'] == 'fault':
                st = 'fail'
                det.append(_tr('防错装置 {c} 故障', c=d['code']))
            elif d['status'] in ('bypass', 'bypass_pending') and st == 'pass':
                st = 'warn'
                det.append(_tr('防错装置 {c} 旁路中，按替代控制方法执行', c=d['code']))
        items.append(_item('equipment', 'EAM', st, _tr('；').join(det)))
    # ④ 物料
    kit_pct = None
    if wo:
        kit = db.rows(c, 'wo_kitting', work_order=wo['id'])
        bom = db.rows(c, 'wo_bom', work_order=wo['id'])
        st, det = 'pass', []
        if kit:
            pcts = [min(1.0, (k['qty_ready'] or 0) / k['qty_need']) for k in kit if k['qty_need']]
            kit_pct = round(min(pcts) * 100, 1) if pcts else 100.0
            short = [k for k in kit if k['status'] == 'short']
            if short:
                st = 'fail'
                det.append(_tr('{n} 种物料缺料', n=len(short)))
            elif any(k['status'] == 'partial' for k in kit):
                st = 'warn'
                det.append(_tr('部分齐套 {p}%', p=kit_pct))
        elif bom:
            need_ = [b for b in bom if b['issue_mode'] == 'pick' and (b['need'] or 0) > 0]
            got = [b for b in need_ if (b['issued'] or 0) > 0]
            kit_pct = round(len(got) / len(need_) * 100, 1) if need_ else 100.0
            if need_ and not got:
                st = 'warn'
                det.append(_tr('还没有领料'))
        held = [h for h in db.rows(c, 'lot_hold', status='hold') if h['material'] == product]
        if held:
            st = 'fail'
            det.append(_tr('产品有批次冻结：{l}', l=', '.join(h['lot'] for h in held[:3])))
        items.append(_item('material', 'WMS', st, _tr('；').join(det) or _tr('齐套')))
    # ⑤ 客户遏制
    cons = [x for x in db.rows(c, 'containment', status='active') if x['product'] in (None, product) and (not x['end'] or x['end'] >= today())]
    if cons:
        items.append(_item('containment', 'QMS', 'warn', _tr('；').join(_tr('{cust} {lv}：{m}', cust=x['customer'], lv=x['level'].upper(), m=x['measures'] or x['reason'] or '')
                                                                         for x in cons)))
    for hook in PRECHECK_HOOKS:          # 别的包加的检查项（如基础平台的“产前准备”：smartmom/bp/prep.py precheck_item）
        it = hook(c, op, wo)
        if it:
            items.append(it)
    res = 'fail' if any(i['status'] == 'fail' for i in items) else 'warn' if any(i['status'] == 'warn' for i in items) else 'pass'
    explain = _tr('；').join(_tr('{n}：{d}', n=i['name'], d=i['detail']) for i in items if i['status'] != 'pass') or _tr('全部通过')
    rec = {'result': res, 'items': items, 'explain': explain, 'kitting_pct': kit_pct}
    if record:
        s = current_shift(c)
        rid = db.insert(c, 'start_check', {'station': station, 'equipment': eq['id'] if eq else None, 'shift': s['id'] if s else None, 'employee': emp['id'] if emp else None,
                                           'wo_op': op['id'] if op else None, 'work_order': wo['id'] if wo else None,
                                           'template': template or ('containment' if cons else 'standard'), 'n_items': len(items), 'kitting_pct': kit_pct,
                                           'n_pass': sum(1 for i in items if i['status'] == 'pass'), 'result': res, 'items': items, 'explain': explain,
                                           'time': now(), 'by': who(user), 'notify': 'none'}, raw=True)
        rec['id'] = rid
        rec['code'] = db.get(c, 'start_check', rid)['code']
    return rec


def _station_ctx(c, station):
    """工作站 → 设备 + 当前工序（在做的优先，其次可开工）。"""
    w = db.get(c, 'workstation', code=station) or db.get(c, 'workstation', code='WS-' + str(station))
    eq = db.get(c, 'equipment', w['equipment']) if w and w['equipment'] else db.get(c, 'equipment', code=station)
    if not w and eq:
        w = db.get(c, 'workstation', equipment=eq['id'])
    g = (w['group'] or w['code']) if w else station
    ot, wt = TABLES['wo_op'], TABLES['work_order']
    op = c.execute(sa.select(ot).join(wt, wt.c.id == ot.c.work_order).where((ot.c.station_group == g) & ot.c.status.in_(('running', 'ready'))
                                                                            & wt.c.status.in_(('released', 'in_progress')))
                   .order_by(sa.case((ot.c.status == 'running', 0), else_=1), wt.c.priority, ot.c.plan_start).limit(1)).mappings().first()
    return w, eq, dict(op) if op else None


@router.post('/api/mes/precheck')
def precheck_api(body: dict = Body(...), user=Depends(perms.require('errorproof.start_check.create'))):
    with db.engine.begin() as c:
        station = body.get('station') or ''
        w, eq, op = _station_ctx(c, station) if station else (None, None, None)
        if body.get('wo_op'):
            op = db.get(c, 'wo_op', int(body['wo_op']))
        if body.get('equipment'):
            eq = db.get(c, 'equipment', int(body['equipment']))
        emp = employee_of(c, body.get('employee') or user.get('employee'))
        rec = precheck(c, op, emp, eq, station or (eq['code'] if eq else ''), user, body.get('template'))
    return rec


@router.post('/api/mes/precheck/batch')
def precheck_batch(body: dict = Body(...), user=Depends(perms.require('errorproof.start_check.create'))):
    """PC 批量执行 / 代检：每个工作站按当前任务和在岗人员执行一次预检。"""
    res = []
    with db.engine.begin() as c:
        at = TABLES['attendance']
        on = db.rows(c, 'attendance', at.c.clock_off.is_(None))
        for st in body.get('stations') or []:
            w, eq, op = _station_ctx(c, st)
            emp = None
            for x in on:
                if st in {y.strip() for y in (x['workstations'] or '').split(',')} or (eq and eq['code'] in (x['workstations'] or '')):
                    emp = db.get(c, 'employee', x['employee'])
                    break
            r = precheck(c, op, emp or (db.get(c, 'employee', op['assignee']) if op and op['assignee'] else None), eq, st, user, body.get('template'))
            res.append({'station': st, 'id': r['id'], 'code': r['code'], 'result': r['result'], 'explain': r['explain']})
    return {'items': res, 'msg': _tr('已执行 {n} 个工作站', n=len(res))}


@router.get('/api/mes/precheck/stations')
def precheck_stations(user=Depends(perms.require('errorproof.start_check.read'))):
    with db.engine.connect() as c:
        st = TABLES['start_check']
        latest = {}
        for r in db.rows(c, 'start_check', st.c.time >= dt_of(today() - timedelta(days=2)), order=st.c.id):
            latest[r['station']] = r
        ws = db.rows(c, 'workstation', order=TABLES['workstation'].c.code)
        attach_labels(c, 'workstation', ws)
        att = db.rows(c, 'attendance', TABLES['attendance'].c.clock_off.is_(None))
        attach_labels(c, 'attendance', att)
        rows = []
        for w in ws:
            if not w['equipment']:
                continue
            r = latest.get(w['code']) or (latest.get((w.get('equipment__label') or '').split(' ')[0]))
            if r:
                attach_labels(c, 'start_check', [r])
            emp = next((a.get('employee__label') for a in att if w['code'] in (a['workstations'] or '')), None)
            rows.append({'station': w['code'], 'name': w['name'], 'equipment': w.get('equipment__label'), 'check': out([r])[0] if r else None,
                         'operator': (r or {}).get('employee__label') or emp, 'result': (r or {}).get('result'), 'time': db.jsonable((r or {}).get('time')),
                         'notify': (r or {}).get('notify')})
    return {'items': rows}


@router.post('/api/mes/precheck/{rid}/explain')
def precheck_explain(rid: int, user=Depends(perms.require('errorproof.start_check.read'))):
    with db.engine.connect() as c:
        r = db.get(c, 'start_check', rid)
        need(r, _tr('记录不存在'), 404)
        bad = [i for i in (r['items'] or []) if i['status'] != 'pass']
        rule = _tr('；').join(_tr('{n}未通过：{d}，处理：{a}', n=i['name'], d=i['detail'], a=_tr(FIX_HINT.get(i['key'], FIX_DEFAULT))) for i in bad) or _tr('全部通过，可以开工')
    text, by = ai_text(_tr('你是车间班长，用一两句话告诉操作工开工预校验为什么没通过、先做什么。'), {'items': bad}, rule)
    with db.engine.begin() as c:
        db.update(c, 'start_check', rid, {'explain': text[:2000]}, raw=True)
    return {'text': text, 'by': by}


FIX_HINT = {'people': '换有资质的人员或安排带教 / 续证培训', 'route': '找工艺工程师确认工艺路线、参数包或首件', 'equipment': '报修或完成点检保养后再开工',
            'material': '找仓库备料或物料员确认批次', 'containment': '按遏制措施加严检查并在交接单记录'}


def _recheck(c, r, user):
    op = db.get(c, 'wo_op', r['wo_op']) if r['wo_op'] else None
    eq = db.get(c, 'equipment', r['equipment']) if r['equipment'] else None
    emp = db.get(c, 'employee', r['employee']) if r['employee'] else None
    return precheck(c, op, emp, eq, r['station'], user, r['template'])


@action('start_check', 'recheck')
def _sc_recheck(c, r, body, user):
    rec = _recheck(c, r, user)
    return {'msg': _tr('重新校验：{r}', r=_tr(CHECK_RESULT[rec['result']])), 'id': rec['id']}


@action('start_check', 'waive')
def _sc_waive(c, r, body, user):
    roles = set(user.get('role_list') or []) if user else set()
    need(roles & {'leader', 'manager', 'admin'} or perms.can(user, P_WAIVE), _tr('只有班组长（或厂长、管理员）能豁免'), 403)
    need(body.get('note'), _tr('请写豁免理由'))
    db.update(c, 'start_check', r['id'], {'result': 'waived', 'waived_by': who(user), 'explain': (r['explain'] or '') + _tr('（豁免：{n}）', n=body['note'])}, raw=True)
    return {'msg': _tr('已豁免，可以开工')}


@action('start_check', 'notify')
def _sc_notify(c, r, body, user):
    db.update(c, 'start_check', r['id'], {'notify': 'sent'}, raw=True)
    db.insert(c, 'floor_msg', {'station': r['station'], 'from_user': who(user), 'to_role': 'operator', 'kind': 'system', 'title': _tr('开工预检整改：{s}', s=r['station']),
                               'content': body.get('note') or r['explain'], 'level': 'p1', 'status': 'new', 'read': False, 'time': now()}, raw=True)
    if r['employee']:
        notify_employee(c, r['employee'], _tr('开工预检整改：{s}', s=r['station']), body.get('note') or r['explain'] or '', level='warn', source=_tr('开工预检'))
    return {'msg': _tr('已通知工作站整改')}


@action('containment', 'lift')
def _con_lift(c, r, body, user):
    db.update(c, 'containment', r['id'], {'status': 'lifted', 'end': r['end'] or today()}, raw=True)
    return {'msg': _tr('已解除遏制')}


@saved('containment')
def _con_saved(c, rid, user, op):
    if op == 'create':
        r = db.get(c, 'containment', rid)
        notify(c, _tr('客户遏制 {code}：{cust}', code=r['code'], cust=r['customer']), r['measures'] or r['reason'] or '', role='leader', level='warn',
               link=f'/e/containment?id={rid}', source=_tr('客户遏制'))


# ───────────────────────── 生产计划 ─────────────────────────
@action('production_plan', 'confirm')
def _pp_confirm(c, p, body, user):
    db.update(c, 'production_plan', p['id'], {'status': 'confirmed'}, raw=True)
    return {'msg': _tr('已确认')}


def plan_to_wo(c, p, qty=None, user=None):
    rem = (p['qty'] or 0) - (p['qty_wo'] or 0)
    q = fnum(qty, 0) or rem
    need(q > 0, _tr('计划已全部下达'))
    need(q <= rem + 1e-9, _tr('本次最多下达 {n}', n=rem))
    wid = None
    from .flows_mes import push
    wid = push(c, 'PP-WO', p['id'], user)
    if wid:
        db.update(c, 'work_order', wid, {'qty': int(q)}, raw=True)
    else:
        wid = db.insert(c, 'work_order', {'product': p['product'], 'qty': int(q), 'due': p['due'], 'customer': p['so_code'] or '', 'status': 'draft',
                                          'priority': 5, 'remark': _tr('生产计划 {code}', code=p['code'])}, raw=True)
    wo = db.get(c, 'work_order', wid)
    done = (p['qty_wo'] or 0) + q
    codes = ','.join(x for x in [(p['wo_codes'] or ''), wo['code']] if x)
    db.update(c, 'production_plan', p['id'], {'qty_wo': done, 'wo_codes': codes[:190], 'status': 'released' if done >= (p['qty'] or 0) - 1e-9 else 'partial'}, raw=True)
    return wo


@action('production_plan', 'to_wo')
def _pp_to_wo(c, p, body, user):
    need(p['status'] in ('confirmed', 'partial'), _tr('请先确认生产计划'))
    wo = plan_to_wo(c, p, body.get('qty'), user)
    return {'msg': _tr('已生成工单 {code}（草稿，下达后排产）', code=wo['code']), 'id': wo['id'], 'code': wo['code']}


@action('production_plan', 'close')
def _pp_close(c, p, body, user):
    db.update(c, 'production_plan', p['id'], {'status': 'closed'}, raw=True)
    return {'msg': _tr('已关闭')}


@router.post('/api/mes/plan/from_so')
def plan_from_so(body: dict = Body(...), user=Depends(perms.require('mes.production_plan.create'))):
    """按销售订单的每一行建生产计划（来源 = 销售订单）。"""
    with db.engine.begin() as c:
        so = db.get(c, 'sales_order', int(body.get('sales_order') or 0))
        need(so, _tr('销售订单不存在'), 404)
        lines = db.rows(c, 'so_line', sales_order=so['id'])
        ids = []
        for ln in lines:
            m = db.get(c, 'material', ln['material'])
            rid = db.insert(c, 'production_plan', {'name': f"{so['code']} {m['name'] if m else ''}"[:190], 'source': 'sales', 'so_code': so['code'], 'so_id': so['id'],
                                                   'product': ln['material'], 'qty': ln['qty'], 'due': ln.get('due'),
                                                   'unit': (m or {}).get('unit'), 'spec': (m or {}).get('spec'), 'status': 'draft'}, raw=True)
            ids.append(rid)
    return {'ok': True, 'ids': ids, 'msg': _tr('已按销售订单建 {n} 条生产计划', n=len(ids))}


# ───────────────────────── 工单变更 ─────────────────────────
def _target(c, ch):
    if ch['doc_type'] == 'work_order':
        return 'work_order', db.get(c, 'work_order', code=ch['doc_code'])
    if ch['doc_type'] == 'production_plan':
        return 'production_plan', db.get(c, 'production_plan', code=ch['doc_code'])
    code, _, seq = (ch['doc_code'] or '').rpartition('-')
    wo = db.get(c, 'work_order', code=code)
    return 'wo_op', (db.get(c, 'wo_op', work_order=wo['id'], seq=int(seq)) if wo and seq.isdigit() else None)


def _changes(ch):
    vals = {}
    if ch['new_qty'] is not None:
        vals['qty'] = ch['new_qty']
    if ch['new_due'] is not None:
        vals['due'] = ch['new_due']
    if ch['new_priority'] is not None:
        vals['priority'] = ch['new_priority']
    if ch['new_route'] is not None:
        vals['route'] = ch['new_route']
    if ch['new_assignee'] is not None:
        vals['assignee'] = ch['new_assignee']
    return vals


@saved('wo_change')
def _chg_saved(c, rid, user, op):
    ch = db.get(c, 'wo_change', rid)
    ent, tgt = _target(c, ch)
    if not tgt:
        raise HTTPException(400, _tr('找不到变更单据：{c}', c=ch['doc_code']))
    if op == 'create':
        db.update(c, 'wo_change', rid, {'applicant': ch['applicant'] or who(user), 'applied_at': ch['applied_at'] or now(), 'status': 'approving'}, raw=True)
        notify(c, _tr('工单变更待审批：{code} {t}', code=ch['code'], t=ch['title']), ch['reason'] or '', role='planner', link=f'/e/wo_change?id={rid}', source=_tr('变更管理'))


@action('wo_change', 'approve')
def _chg_approve(c, ch, body, user):
    need(ch['status'] == 'approving', _tr('只有审批中的变更能批准'))
    ent, tgt = _target(c, ch)
    need(tgt, _tr('找不到变更单据：{c}', c=ch['doc_code']))
    vals = _changes(ch)
    if ent == 'wo_op':
        vals = {k: v for k, v in vals.items() if k in ('assignee',)} | ({'qty_plan': int(ch['new_qty'])} if ch['new_qty'] is not None else {}) \
            | ({'plan_end': ch['new_due']} if ch['new_due'] is not None else {})
    elif ent == 'production_plan':
        vals = {k: (v.date() if k == 'due' and hasattr(v, 'date') else v) for k, v in vals.items() if k in ('qty', 'due')}
    else:
        if 'qty' in vals:
            vals['qty'] = int(vals['qty'])
    need(vals, _tr('这张变更单没有填变更后的值'))
    before = {k: db.jsonable(tgt.get(k)) for k in vals}
    db.update(c, ent, tgt['id'], vals, raw=True)
    if ent == 'work_order' and 'qty' in vals and tgt['status'] in ('released', 'in_progress'):
        for o in db.rows(c, 'wo_op', work_order=tgt['id']):
            if o['status'] != 'done':
                db.update(c, 'wo_op', o['id'], {'qty_plan': vals['qty']}, raw=True)
    db.update(c, 'wo_change', ch['id'], {'status': 'effective', 'before': before, 'after': {k: db.jsonable(v) for k, v in vals.items()}, 'approver': who(user),
                                         'written_at': now(), 'note': body.get('note') or ''}, raw=True)
    return {'msg': _tr('已批准并反写到 {c}', c=ch['doc_code'])}


@action('wo_change', 'reject')
def _chg_reject(c, ch, body, user):
    need(body.get('note'), _tr('请写驳回原因'))
    db.update(c, 'wo_change', ch['id'], {'status': 'rejected', 'approver': who(user), 'note': body['note']}, raw=True)
    return {'msg': _tr('已驳回')}


# ───────────────────────── 工序流转 ─────────────────────────
def _moved(c, from_op, exclude=None):
    t = TABLES['process_transfer']
    q = sa.select(sa.func.coalesce(sa.func.sum(t.c.qty), 0)).where((t.c.from_op == from_op) & t.c.status.in_(('posted', 'received')))
    if exclude:
        q = q.where(t.c.id != exclude)
    return c.execute(q).scalar() or 0


@saved('process_transfer')
def _tr_saved(c, rid, user, op):
    r = db.get(c, 'process_transfer', rid)
    fo = db.get(c, 'wo_op', r['from_op'])
    need(fo and fo['work_order'] == r['work_order'], _tr('当前工序不属于这张工单'))
    to = r['to_op']
    if not to:
        ot = TABLES['wo_op']
        nxt = c.execute(sa.select(ot.c.id).where((ot.c.work_order == r['work_order']) & (ot.c.seq > fo['seq'])).order_by(ot.c.seq).limit(1)).scalar()
        to = nxt
    wo = db.get(c, 'work_order', r['work_order'])
    db.update(c, 'process_transfer', rid, {'to_op': to, 'qty_plan': wo['qty'], 'qty_sched': fo['qty_plan'], 'qty_reported': fo['qty_good'], 'due': wo['due'],
                                           'name': r['name'] or _tr('{wo} 第 {s} 道流转', wo=wo['code'], s=fo['seq']), 'by': r['by'] or who(user)}, raw=True)


@action('process_transfer', 'post')
def _tr_post(c, r, body, user):
    fo = db.get(c, 'wo_op', r['from_op'])
    avail = (fo['qty_good'] or 0) - _moved(c, fo['id'], r['id'])
    need(r['qty'] and r['qty'] > 0, _tr('流转数量要大于 0'))
    need(r['qty'] <= avail + 1e-9, _tr('流转数量超出：当前工序合格 {g}，已流转 {m}，最多还能流转 {a}', g=fo['qty_good'] or 0, m=_moved(c, fo['id'], r['id']), a=avail))
    db.update(c, 'process_transfer', r['id'], {'status': 'posted', 'time': now(), 'qty_reported': fo['qty_good']}, raw=True)
    if r['to_op']:
        to = db.get(c, 'wo_op', r['to_op'])
        if to and to['status'] == 'waiting':
            db.update(c, 'wo_op', to['id'], {'status': 'ready'}, raw=True)
    return {'msg': _tr('已流转 {n} 件到下一道工序', n=r['qty'])}


@action('process_transfer', 'receive')
def _tr_receive(c, r, body, user):
    db.update(c, 'process_transfer', r['id'], {'status': 'received', 'received_by': who(user)}, raw=True)
    return {'msg': _tr('已接收')}


@action('process_transfer', 'cancel')
def _tr_cancel(c, r, body, user):
    db.update(c, 'process_transfer', r['id'], {'status': 'cancelled'}, raw=True)
    return {'msg': _tr('已取消')}


def flowcard(c, wid):
    wo = db.get(c, 'work_order', wid)
    need(wo, _tr('工单不存在'), 404)
    attach_labels(c, 'work_order', [wo])
    ops = db.rows(c, 'wo_op', order=TABLES['wo_op'].c.seq, work_order=wid)
    attach_labels(c, 'wo_op', ops)
    t = TABLES['process_transfer']
    trs = db.rows(c, 'process_transfer', t.c.work_order == wid, t.c.status.in_(('posted', 'received')))
    out_q = defaultdict(float)
    in_q = defaultdict(float)
    for x in trs:
        out_q[x['from_op']] += x['qty'] or 0
        if x['to_op']:
            in_q[x['to_op']] += x['qty'] or 0
    rows = [{'seq': o['seq'], 'process': (o.get('process__label') or '').split(' ', 1)[-1], 'group': o['station_group'], 'plan': o['qty_plan'], 'in': in_q.get(o['id'], 0),
             'good': o['qty_good'], 'ng': o['qty_ng'], 'out': out_q.get(o['id'], 0), 'status': o['status'], 'assignee': o.get('assignee__label') or '',
             'start': db.jsonable(o['act_start']), 'end': db.jsonable(o['act_end'])} for o in ops]
    return {'work_order': {'code': wo['code'], 'product': wo.get('product__label'), 'qty': wo['qty'], 'due': db.jsonable(wo['due']), 'status': wo['status']},
            'ops': rows, 'transfers': out(trs)}


@action('work_order', 'flowcard')
def _wo_flowcard(c, wo, body, user):
    return {'msg': _tr('工序流转卡'), 'url': f"/api/mes/flowcard/{wo['id']}.html"}


@router.get('/api/mes/flowcard/{wid:int}')
def flowcard_api(wid: int, user=Depends(perms.require('mes.process_transfer.read'))):
    with db.engine.connect() as c:
        return flowcard(c, wid)


FLOW_COLS = [('seq', '顺序'), ('process', '工序'), ('group', '工位组'), ('plan', '计划'), ('in', '转入'), ('good', '合格'), ('ng', '不良'), ('out', '转出'),
             ('assignee', '操作工'), ('start', '开始'), ('end', '结束')]


@router.get('/api/mes/flowcard/{wid}.html', response_class=HTMLResponse)
def flowcard_html(wid: int, user=Depends(perms.require('mes.process_transfer.read'))):
    """打印用流转卡：工单二维码 + 每道工序的转入 / 合格 / 不良 / 转出 + 签字栏。"""
    from ..barcode import qr
    with db.engine.connect() as c:
        d = flowcard(c, wid)
    m = qr(d['work_order']['code'])
    n = len(m)
    rects = ''.join(f'<rect x="{x}" y="{y}" width="1" height="1"/>' for y, row in enumerate(m) for x, v in enumerate(row) if v)
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-2 -2 {n + 4} {n + 4}" width="110" height="110">{rects}</svg>'
    e = html.escape
    head = ''.join(f'<th>{e(_tr(lab))}</th>' for _, lab in FLOW_COLS) + f"<th>{e(_tr('签字'))}</th>"
    body = ''.join('<tr>' + ''.join(f'<td>{e(str(r.get(k) if r.get(k) is not None else ""))}</td>' for k, _ in FLOW_COLS) + '<td></td></tr>' for r in d['ops'])
    w = d['work_order']
    return HTMLResponse(f"""<!doctype html><html><head><meta charset="utf-8"><title>{e(_tr('工序流转卡'))} {e(w['code'])}</title>
<style>body{{font-family:sans-serif;margin:24px}}table{{border-collapse:collapse;width:100%;font-size:13px}}th,td{{border:1px solid #333;padding:6px}}
.h{{display:flex;justify-content:space-between;align-items:center}}h1{{font-size:20px;margin:0}}@media print{{button{{display:none}}}}</style></head><body>
<div class="h"><div><h1>{e(_tr('工序流转卡'))} {e(w['code'])}</h1><p>{e(_tr('产品'))}: {e(w['product'] or '')} &nbsp; {e(_tr('计划数量'))}: {w['qty']} &nbsp; {e(_tr('交期'))}: {e(w['due'] or '')}</p></div>{svg}</div>
<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table><p><button onclick="print()">{e(_tr('打印'))}</button></p></body></html>""")


# ───────────────────────── 生产批次 ─────────────────────────
@action('prod_lot', 'split')
def _lot_split(c, r, body, user):
    qs = [fnum(x) for x in str(body.get('qtys') or '').replace(FW_COMMA, ',').split(',') if str(x).strip()]
    need(qs and all(q > 0 for q in qs), _tr('请填拆分数量，逗号分隔'))
    need(sum(qs) <= (r['qty'] or 0) + 1e-9, _tr('拆分合计 {s} 超过批次数量 {q}', s=sum(qs), q=r['qty']))
    kids = db.rows(c, 'prod_lot', parent=r['id'])
    codes = []
    for i, q in enumerate(qs, len(kids) + 1):
        code = f"{r['code']}-{i}"
        db.insert(c, 'prod_lot', {'code': code, 'source_lot': r['code'], 'parent': r['id'], 'work_order': r['work_order'], 'product': r['product'], 'qty': q, 'mode': 'split',
                                  'day': today(), 'status': 'hold' if r['status'] == 'hold' else 'wip'}, raw=True)
        codes.append(code)
    left = (r['qty'] or 0) - sum(qs)
    db.update(c, 'prod_lot', r['id'], {'qty': left, 'status': 'split' if left <= 1e-9 else r['status']}, raw=True)
    return {'msg': _tr('已拆分为 {c}', c=', '.join(codes))}


@action('prod_lot', 'merge')
def _lot_merge(c, r, body, user):
    codes = [x.strip() for x in str(body.get('lots') or '').replace(FW_COMMA, ',').split(',') if x.strip() and x.strip() != r['code']]
    need(codes, _tr('请填要合并的批次号'))
    src = [r]
    for code in codes:
        x = db.get(c, 'prod_lot', code=code)
        need(x, _tr('批次 {c} 不存在', c=code))
        need(x['product'] == r['product'], _tr('批次 {c} 是别的产品，不能合并', c=code))
        need(x['status'] == 'wip', _tr('批次 {c} 不是在制状态', c=code))
        src.append(x)
    total = sum(x['qty'] or 0 for x in src)
    code = f"{r['code']}-M{len(db.rows(c, 'prod_lot', TABLES['prod_lot'].c.code.like(r['code'] + '-M%'))) + 1}"
    nid = db.insert(c, 'prod_lot', {'code': code, 'source_lot': ','.join(x['code'] for x in src)[:190], 'work_order': r['work_order'], 'product': r['product'], 'qty': total,
                                    'mode': 'merge', 'day': today(), 'status': 'wip', 'sources': [x['code'] for x in src]}, raw=True)
    for x in src:
        db.update(c, 'prod_lot', x['id'], {'status': 'merged'}, raw=True)
    return {'msg': _tr('已合并为 {c}，数量 {q}', c=code, q=total), 'id': nid}


@action('prod_lot', 'hold')
def _lot_hold(c, r, body, user):
    need(body.get('reason'), _tr('请写隔离原因'))
    hid = db.insert(c, 'lot_hold', {'lot': r['code'], 'material': r['product'], 'reason': body['reason'], 'status': 'hold', 'held_by': who(user), 'held_at': now()})
    db.update(c, 'prod_lot', r['id'], {'status': 'hold', 'hold': hid}, raw=True)
    h = db.get(c, 'lot_hold', hid)
    return {'msg': _tr('已开隔离单 {code}', code=h['code']), 'id': hid}


@action('prod_lot', 'finish')
def _lot_finish(c, r, body, user):
    db.update(c, 'prod_lot', r['id'], {'status': 'done'}, raw=True)
    return {'msg': _tr('已完工')}


def genealogy(c, lid):
    lt = TABLES['prod_lot']
    me = db.get(c, 'prod_lot', lid)
    need(me, _tr('批次不存在'), 404)
    allr = {x['code']: x for x in db.rows(c, 'prod_lot')}
    byid = {x['id']: x for x in allr.values()}

    def node(x, depth=0):
        return {'id': x['id'], 'code': x['code'], 'qty': x['qty'], 'mode': x['mode'], 'status': x['status'], 'day': db.jsonable(x['day'])}
    up, seen = [], set()
    stack = [me]
    while stack:
        x = stack.pop()
        parents = ([byid[x['parent']]] if x['parent'] in byid else []) + [allr[s] for s in (x['sources'] or []) if s in allr and s != x['code']]
        for p in parents:
            if p['id'] not in seen:
                seen.add(p['id'])
                up.append({**node(p), 'child': x['code']})
                stack.append(p)
    down, seen = [], set()
    stack = [me]
    while stack:
        x = stack.pop()
        kids = [k for k in allr.values() if k['parent'] == x['id'] or (x['code'] in (k['sources'] or []) and k['code'] != x['code'])]
        for k in kids:
            if k['id'] not in seen:
                seen.add(k['id'])
                down.append({**node(k), 'parent': x['code']})
                stack.append(k)
    pt = TABLES['part']
    codes = [me['code']] + [x['code'] for x in up + down]
    parts = c.execute(sa.select(sa.func.count()).select_from(pt).where(pt.c.heat.in_(codes))).scalar() or 0
    holds = db.rows(c, 'lot_hold', TABLES['lot_hold'].c.lot.in_(codes))
    return {'lot': node(me), 'up': up, 'down': down, 'parts': parts, 'holds': out(holds)}


@router.get('/api/mes/lots/{lid}/genealogy')
def genealogy_api(lid: int, user=Depends(perms.require('mes.prod_lot.read'))):
    with db.engine.connect() as c:
        return genealogy(c, lid)


# ───────────────────────── 用料清单 ─────────────────────────
def _issued(c, wid, mat):
    t = TABLES['material_issue']
    rows = c.execute(sa.select(t.c.kind, sa.func.coalesce(sa.func.sum(t.c.qty), 0)).where((t.c.work_order == wid) & (t.c.material == mat)).group_by(t.c.kind)).all()
    d = dict(rows)
    return (d.get('issue') or 0) - (d.get('return') or 0)


def refresh_bom(c, row, wo=None):
    wo = wo or db.get(c, 'work_order', row['work_order'])
    issued = _issued(c, wo['id'], row['material']) + (_issued(c, wo['id'], row['substitute']) if row.get('substitute') else 0)
    per = (row['need'] or 0) / wo['qty'] if wo['qty'] else 0
    consumed = round(per * (wo['qty_done'] or 0), 3)
    if row['issue_mode'] == 'backflush':
        st = 'backflush'
        issued = max(issued, consumed)
    elif wo['status'] == 'draft':
        st = 'unreleased'
    else:
        st = 'done' if issued >= (row['need'] or 0) - 1e-9 else 'partial' if issued > 0 else 'to_issue'
    vals = {'issued': round(issued, 3), 'consumed': consumed, 'balance': round(max(0, issued - consumed), 3), 'to_issue': round(max(0, (row['need'] or 0) - issued), 3),
            'status': st}
    db.update(c, 'wo_bom', row['id'], vals, raw=True)
    return {**row, **vals}


def expand_bom(c, wid):
    wo = db.get(c, 'work_order', wid)
    need(wo, _tr('工单不存在'), 404)
    bom = db.rows(c, 'bom', product=wo['product'])
    need(bom, _tr('这个产品没有 BOM'))
    ops = db.rows(c, 'wo_op', order=TABLES['wo_op'].c.seq, work_order=wid)
    first = ops[0]['id'] if ops else None
    have = {r['material']: r for r in db.rows(c, 'wo_bom', work_order=wid)}
    n = 0
    for b in bom:
        m = db.get(c, 'material', b['component'])
        if b['component'] in have:
            refresh_bom(c, have[b['component']], wo)
            continue
        loss = 0.0
        need_ = round(b['qty'] * (wo['qty'] or 0) * (1 + loss / 100), 3)
        rid = db.insert(c, 'wo_bom', {'work_order': wid, 'wo_op': first, 'material': b['component'], 'spec': (m or {}).get('spec'), 'unit': b['unit'] or (m or {}).get('unit'),
                                      'issue_mode': 'backflush' if (m or {}).get('mtype') in ('aux', 'consumable') else 'pick', 'loss_pct': loss, 'std_qty': b['qty'],
                                      'need': need_, 'status': 'to_issue'}, raw=True)
        refresh_bom(c, db.get(c, 'wo_bom', rid), wo)
        n += 1
    return n


@router.post('/api/mes/wo_bom/expand')
def bom_expand(body: dict = Body(...), user=Depends(perms.require('mes.wo_bom.create'))):
    with db.engine.begin() as c:
        ids = [int(body['work_order'])] if body.get('work_order') else [w['id'] for w in db.rows(c, 'work_order', TABLES['work_order'].c.status.in_(('released', 'in_progress')))]
        n = sum(expand_bom(c, w) for w in ids if db.rows(c, 'bom', product=db.get(c, 'work_order', w)['product']))
    return {'ok': True, 'msg': _tr('已展开 {n} 行用料', n=n)}


@action('wo_bom', 'issue')
def _bom_issue(c, r, body, user):
    from ..services.warehouse import move
    q = fnum(body.get('qty'), 0) or (r['to_issue'] or 0)
    need(q > 0, _tr('没有待领数量'))
    wo = db.get(c, 'work_order', r['work_order'])
    mat = r['substitute'] or r['material']
    db.insert(c, 'material_issue', {'kind': 'issue', 'work_order': wo['id'], 'material': mat, 'qty': q, 'warehouse': r['warehouse'], 'lot': body.get('lot') or None,
                                    'employee': user.get('employee') if user else None, 'time': now()}, raw=True)
    if r['warehouse']:
        move(c, 'out', mat, q, r['warehouse'], lot=body.get('lot') or None, ref=wo['code'], who=who(user), reason=_tr('用料清单领料'))
    if body.get('lot'):
        lots = ','.join(x for x in {*(r['lots'] or '').split(','), body['lot']} if x)
        db.update(c, 'wo_bom', r['id'], {'lots': lots[:190]}, raw=True)
    refresh_bom(c, db.get(c, 'wo_bom', r['id']), wo)
    return {'msg': _tr('已领料 {q}', q=q)}


@action('wo_bom', 'change')
def _bom_change(c, r, body, user):
    n = fnum(body.get('need'), -1)
    need(n >= 0, _tr('请填新的需求量'))
    db.update(c, 'wo_bom', r['id'], {'need': n, 'remark': body.get('note') or r['remark']}, raw=True)
    refresh_bom(c, db.get(c, 'wo_bom', r['id']))
    return {'msg': _tr('已变更需求量为 {n}', n=n)}


@action('wo_bom', 'substitute')
def _bom_sub(c, r, body, user):
    need(body.get('material'), _tr('请选择替代料'))
    db.update(c, 'wo_bom', r['id'], {'substitute': int(body['material']), 'remark': body.get('note') or _tr('替代料')}, raw=True)
    return {'msg': _tr('已设置替代料')}


@router.post('/api/mes/wo_bom/kit')
def bom_kit(body: dict = Body(...), user=Depends(perms.require('production.material_request.create'))):
    """按派工备料：已下发 / 已接收的工序在制的数量 → 按单件用量算这批要的料，减去已领，建物料申请。"""
    with db.engine.begin() as c:
        wid = int(body['work_order'])
        wo = db.get(c, 'work_order', wid)
        need(wo, _tr('工单不存在'), 404)
        if not db.rows(c, 'wo_bom', work_order=wid):
            expand_bom(c, wid)
        ops = [o for o in db.rows(c, 'wo_op', work_order=wid) if (o.get('dispatch') or '') in ('sent', 'accepted') and o['status'] != 'done']
        qty = max([(o['qty_plan'] or 0) - (o['qty_good'] or 0) for o in ops] or [0])
        need(qty > 0, _tr('这张工单没有已派工未完成的工序'))
        made = []
        for b in db.rows(c, 'wo_bom', work_order=wid):
            if b['issue_mode'] != 'pick':
                continue
            per = (b['need'] or 0) / wo['qty'] if wo['qty'] else 0
            q = round(max(0, per * qty - (b['balance'] or 0)), 3)
            q = min(q, b['to_issue'] or 0)
            if q <= 0:
                continue
            rid = db.insert(c, 'material_request', {'material': b['substitute'] or b['material'], 'qty': q, 'warehouse': b['warehouse'], 'work_order': wid,
                                                    'reason': _tr('按派工备料'), 'requested_by': who(user), 'requested_at': now(), 'status': 'submitted', 'source': 'manual'})
            made.append(rid)
    return {'ok': True, 'ids': made, 'msg': _tr('已建 {n} 张物料申请', n=len(made))}


@router.get('/api/mes/wo_bom/list')
def bom_list(work_order: int = 0, status: str = '', user=Depends(perms.require('mes.wo_bom.read'))):
    bt = TABLES['wo_bom']
    with db.engine.begin() as c:
        cond = [bt.c.work_order == work_order] if work_order else []
        if status:
            cond.append(bt.c.status.in_(status.split(',')))
        rows = db.rows(c, 'wo_bom', *cond, order=(bt.c.work_order.desc(), bt.c.id), limit=1000)
        wos = {}
        res = []
        for r in rows:
            wo = wos.get(r['work_order']) or db.get(c, 'work_order', r['work_order'])
            wos[r['work_order']] = wo
            res.append(refresh_bom(c, r, wo))
        attach_labels(c, 'wo_bom', res)
        for r in res:
            wo = wos[r['work_order']]
            r['wo_status'] = wo['status']
            r['product'] = label_of(db.get(c, 'material', wo['product']) or {'id': 0})
    return {'items': out(res)}


# ───────────────────────── 入库 / 退料申请（WMS） ─────────────────────────
def _gr_room(c, r):
    """入库申请的余量：末道合格 − 立库入库事件已直接入了库的（services/warehouse.device_stocked：这些件不再申请入库，不然库存加两遍）− 已申请的。
    返回 (工单, 末道合格, 已申请 + 立库已入库, 立库已入库)。"""
    from ..services.warehouse import device_stocked
    wo = db.get(c, 'work_order', r['work_order'])
    ops = db.rows(c, 'wo_op', order=TABLES['wo_op'].c.seq, work_order=wo['id'])
    last_good = (ops[-1]['qty_good'] or 0) if ops else (wo['qty_done'] or 0)
    t = TABLES['wms_request']
    asked = c.execute(sa.select(sa.func.coalesce(sa.func.sum(t.c.qty), 0)).where((t.c.work_order == wo['id']) & (t.c.kind == 'gr') & (t.c.id != r['id'])
                                                                                & t.c.wms_status.in_(('submitted', 'confirmed', 'done')))).scalar() or 0
    dev = device_stocked(c, wo)
    return wo, last_good, asked + dev, dev


@saved('wms_request')
def _wms_saved(c, rid, user, op):
    r = db.get(c, 'wms_request', rid)
    vals = {}
    if not r['material'] and r['kind'] == 'gr':
        vals['material'] = db.get(c, 'work_order', r['work_order'])['product']
    if not r['by']:
        vals['by'] = who(user)
    if r['kind'] == 'gr' and not r['qty']:
        wo, good, asked, _ = _gr_room(c, r)
        vals['qty'] = max(0, good - asked)
    if vals:
        db.update(c, 'wms_request', rid, vals, raw=True)


@action('wms_request', 'submit')
def _wms_submit(c, r, body, user):
    need(r['qty'] and r['qty'] > 0, _tr('请填数量'))
    if r['kind'] == 'gr':
        rule = {'over': fnum(db.setting(c, 'mes_gr_over_pct', '0')), 'short': fnum(db.setting(c, 'mes_gr_short_pct', '100'))}
        wo, good, asked, dev = _gr_room(c, r)
        room = good - asked
        m_ = round(room * (1 + rule['over'] / 100), 3)
        need(r['qty'] <= room * (1 + rule['over'] / 100) + 1e-9,
             _tr('超收：末道工序合格 {g}，其中立库已直接入库 {d}，已申请入库 {a}，本次最多 {m}（超收容差 {o}%）', g=good, d=dev, a=asked - dev, m=m_, o=rule['over']) if dev
             else _tr('超收：末道工序合格 {g}，已申请入库 {a}，本次最多 {m}（超收容差 {o}%）', g=good, a=asked, m=m_, o=rule['over']))
    db.update(c, 'wms_request', r['id'], {'wms_status': 'submitted', 'submitted_at': now(), 'msg': None}, raw=True)
    wo = db.get(c, 'work_order', r['work_order'])
    m = db.get(c, 'material', r['material']) if r['material'] else None
    payload = {'code': r['code'], 'kind': r['kind'], 'work_order': wo['code'], 'material': (m or {}).get('code'), 'qty': r['qty'], 'lot': r['lot'],
               'warehouse': (db.get(c, 'warehouse', r['warehouse']) or {}).get('code') if r['warehouse'] else None}
    eid = emit(c, 'mes.wms_request', 'wms_request', r['code'], payload, key=f"mes.wms_request:{r['code']}:{now().isoformat()}")
    return {'msg': _tr('已提交 WMS，等待回执') if eid else _tr('已提交；没有配置外部 WMS 的接收方，可以用"内置仓库执行"')}


def _stocked(c, r, wo):
    from ..erp import integration
    integration.emit_stocked(c, 'wms_request', r['code'], wo, [{'material': r['material'] or wo['product'], 'qty': r['qty'], 'lot': r['lot'], 'warehouse': r['warehouse']}])


@action('wms_request', 'execute')
def _wms_exec(c, r, body, user):
    from ..services.warehouse import move
    need(r['warehouse'], _tr('请先选择仓库'))
    need(r['qty'] and r['qty'] > 0, _tr('请填数量'))
    wo = db.get(c, 'work_order', r['work_order'])
    mat = r['material'] or wo['product']
    if r['kind'] == 'gr':
        wo_, good, asked, _ = _gr_room(c, r)
        need(r['qty'] <= (good - asked) * (1 + fnum(db.setting(c, 'mes_gr_over_pct', '0')) / 100) + 1e-9, _tr('超收：最多 {m}', m=good - asked))
        move(c, 'in', mat, r['qty'], r['warehouse'], lot=r['lot'], ref=wo['code'], who=who(user), reason=_tr('生产入库'))
        _stocked(c, r, wo)
    else:
        move(c, 'in', mat, r['qty'], r['warehouse'], lot=r['lot'], ref=wo['code'], who=who(user), reason=_tr('生产退料'))
        db.insert(c, 'material_issue', {'kind': 'return', 'work_order': wo['id'], 'material': mat, 'qty': r['qty'], 'warehouse': r['warehouse'], 'lot': r['lot'],
                                        'employee': user.get('employee') if user else None, 'time': now()}, raw=True)
    db.update(c, 'wms_request', r['id'], {'wms_status': 'done', 'done_at': now(), 'wms_ref': _tr('内置'), 'submitted_at': r['submitted_at'] or now()}, raw=True)
    return {'msg': _tr('已执行：{q} 入 {w}', q=r['qty'], w=(db.get(c, 'warehouse', r['warehouse']) or {}).get('name'))}


@action('wms_request', 'reject')
def _wms_reject(c, r, body, user):
    db.update(c, 'wms_request', r['id'], {'wms_status': 'rejected', 'msg': body.get('note') or ''}, raw=True)
    return {'msg': _tr('已驳回')}


@router.post('/api/mes/wms/callback')
def wms_callback(body: dict = Body(...), user=Depends(perms.require('erp.api.write'))):
    """外部 WMS 回执：{code, status: confirmed|done|rejected, wms_ref, msg}。"""
    st = body.get('status')
    need(st in ('confirmed', 'done', 'rejected'), _tr('status 只能是 confirmed / done / rejected'))
    with db.engine.begin() as c:
        r = db.get(c, 'wms_request', code=str(body.get('code') or ''))
        need(r, _tr('申请单不存在'), 404)
        vals = {'wms_status': st, 'wms_ref': body.get('wms_ref') or r['wms_ref'], 'msg': (body.get('msg') or '')[:190]}
        if st == 'done':
            vals['done_at'] = now()
        db.update(c, 'wms_request', r['id'], vals, raw=True)
        if st == 'done' and r['kind'] == 'gr' and r['wms_status'] != 'done':
            _stocked(c, r, db.get(c, 'work_order', r['work_order']))
    return {'ok': True}
