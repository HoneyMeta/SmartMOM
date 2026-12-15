"""故障与维修、备件：

  故障申报（fault_report）  转维修工单（docflow FR-WX，回写状态 / 单号）、关闭 / 驳回；报警 / 安灯一键起草
  维修申请 / 记录          维修工单填了“申请类型”就是维修申请：提交 → 审批通过 / 驳回（没通过不能派工 / 开工）；修复 / 验收时按工时和费率算人工费，
                          备件费按领用自动汇总，合计维修费用；验收后刷新来源点检 / 巡检工单的记录状态
  领用申请（spare_request） 明细汇总、审批（校验库存）/ 驳回 / 重提、出库（逐行生成备件领用并回写已出库数量；库存不够的先出够的部分）
  备件入库（spare_txn 扩展）填了入库类型的入库单先“待验收”，验收后才过账；批量验收
"""
from ..i18n import _tr
from datetime import timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException

from .. import crud, db, perms
from ..crud import action
from ..schema import TABLES
from .common import deleted, fnum, need, notify, now, saved, state, who

router = APIRouter()


# ───────────────────────── 故障申报 ─────────────────────────
@saved('fault_report')
def _fr_saved(c, rid, user, op):
    r = db.get(c, 'fault_report', rid)
    if op == 'create':
        vals = {}
        if not r.get('reporter'):
            vals['reporter'] = who(user)
        if not r.get('reported_at'):
            vals['reported_at'] = now()
        if vals:
            db.update(c, 'fault_report', rid, vals, raw=True)
        if r.get('severity') in ('urgent', 'important'):
            eq = db.get(c, 'equipment', r['equipment'])
            notify(c, _tr('{s}故障：{e} {d}', s=_tr('紧急') if r['severity'] == 'urgent' else _tr('重要'), e=(eq or {}).get('code') or '', d=(r.get('description') or '')[:80]),
                   role='maint', level='urgent' if r['severity'] == 'urgent' else 'warn', link=f'/e/fault_report?id={rid}')


@action('fault_report', 'to_repair')
def _fr_to_repair(c, r, body, user):
    state(r, 'pending')
    from .. import docflow
    rid = docflow.push(c, 'FR-WX', r['id'], user=user)
    vals = {'req_type': body.get('req_type') or 'breakdown', 'approval': 'approved', 'node': None}
    db.update(c, 'repair_order', rid, vals, raw=True)
    if body.get('assignee'):
        ro = db.get(c, 'repair_order', rid)
        crud.run_action(c, 'repair_order', ro, 'assign', {'assignee': body['assignee']}, user)
    db.update(c, 'fault_report', r['id'], {'status': 'converted', 'repair_order': rid, 'handle_note': body.get('note') or None}, raw=True)
    ro = db.get(c, 'repair_order', rid)
    return {'msg': _tr('已转维修工单 {code}', code=ro['code']), 'id': rid, 'url': f'/e/repair_order?id={rid}'}


@action('fault_report', 'close')
def _fr_close(c, r, body, user):
    state(r, 'pending')
    need(body.get('note'), _tr('请写关闭原因'))
    db.update(c, 'fault_report', r['id'], {'status': 'closed', 'handle_note': body['note']}, raw=True)
    _refresh_src(c, r)


@action('fault_report', 'reject')
def _fr_reject(c, r, body, user):
    state(r, 'pending')
    need(body.get('note'), _tr('请写驳回原因'))
    db.update(c, 'fault_report', r['id'], {'status': 'rejected', 'handle_note': body['note']}, raw=True)
    _refresh_src(c, r)


def _refresh_src(c, fr):
    if fr.get('wo'):
        from .inspect import refresh_record_status
        refresh_record_status(c, fr['wo'])


def fault_from_alarm(c, alarm, user=None, severity='important', source='alarm'):
    """报警 → 故障申报草稿（同一条报警只起一张）。"""
    have = db.get(c, 'fault_report', alarm=alarm['id'])
    if have:
        return have['id']
    return db.insert(c, 'fault_report', {'source': source, 'alarm': alarm['id'], 'equipment': alarm['equipment'], 'severity': severity, 'reporter': who(user),
                                         'reported_at': now(), 'abnormal_item': (alarm.get('msg') or '')[:190],
                                         'description': _tr('设备报警：{m}（开始 {t}）', m=alarm.get('msg') or '', t=db.jsonable(alarm.get('start')) or ''),
                                         'status': 'pending'})


# ───────────────────────── 维修申请 / 维修记录 ─────────────────────────
@saved('repair_order')
def _ro_saved(c, rid, user, op):
    r = db.get(c, 'repair_order', rid)
    vals = {}
    if op == 'create':
        if not r.get('src_biz'):
            vals['src_biz'] = 'fault' if r.get('fault_report') else 'manual'
        if not r.get('reported_at'):            # 手机报修（App / 网页 /m）不带报修时间：按服务器时钟补上，MTBF 等统计才算得到
            vals['reported_at'] = now()
        if not r.get('reported_by'):
            vals['reported_by'] = who(user)
        if r.get('req_type') and not r.get('approval'):
            vals.update(approval='pending', node=_tr('维护主管审批'))
    if op == 'update':
        vals.update(costs(c, r))
    if vals:
        db.update(c, 'repair_order', rid, vals, raw=True)
    if vals.get('approval') == 'pending':
        eq = db.get(c, 'equipment', r['equipment'])
        notify(c, _tr('维修申请 {code} 待审批：{e} {f}', code=r['code'], e=(eq or {}).get('code') or '', f=(r.get('fault') or '')[:60]), role='maint', level='warn',
               link=f'/e/repair_order?id={rid}')


def labor_rate(c) -> float:
    ct = TABLES['cost_rate']
    r = c.execute(sa.select(ct.c.rate).where(ct.c.kind == 'labour').order_by(ct.c.id.desc()).limit(1)).scalar()
    return fnum(r, None) or fnum(db.setting(c, 'eam_labor_rate', 80), 80)


def parts_cost(c, rid) -> float:
    tt = TABLES['spare_txn']
    tot = 0.0
    for kind, q, p, sp in c.execute(sa.select(tt.c.kind, tt.c.qty, tt.c.price, tt.c.spare).where((tt.c.repair_order == rid) & tt.c.balance.isnot(None))).all():
        if p is None:
            s = db.get(c, 'spare_part', sp)
            p = (s or {}).get('price') or 0
        tot += (q or 0) * (p or 0) * (1 if kind == 'issue' else -1 if kind == 'return' else 0)
    return round(tot, 2)


def costs(c, r) -> dict:
    pc = parts_cost(c, r['id'])
    lc = r.get('labor_cost')
    if lc in (None, 0) and r.get('work_hours'):
        lc = round(fnum(r['work_hours']) * labor_rate(c), 2)
    tot = round(fnum(lc, 0) + pc + fnum(r.get('outsource_cost'), 0), 2)
    out = {}
    if pc != (r.get('parts_cost') or 0):
        out['parts_cost'] = pc
    if lc != r.get('labor_cost'):
        out['labor_cost'] = lc
    if tot != (r.get('total_cost') or 0):
        out['total_cost'] = tot
    return out


def _ro_after_action(c, entity, row, act, body, user, res):
    if entity == 'repair_order' and act in ('finish', 'verify'):
        r = db.get(c, 'repair_order', row['id'])
        vals = {}
        if not r.get('work_hours') and r.get('start') and r.get('end'):
            vals['work_hours'] = round((r['end'] - r['start']).total_seconds() / 3600, 2)
        if not r.get('executors') and r.get('assignee'):
            e = db.get(c, 'employee', r['assignee'])
            vals['executors'] = (e or {}).get('name')
        if vals:
            db.update(c, 'repair_order', r['id'], vals, raw=True)
        r = db.get(c, 'repair_order', row['id'])
        v = costs(c, r)
        if v:
            db.update(c, 'repair_order', r['id'], v, raw=True)
        if act == 'verify':
            for fr in db.rows(c, 'fault_report', repair_order=r['id']):
                _refresh_src(c, fr)
            if r.get('src_wo'):
                from .inspect import refresh_record_status
                refresh_record_status(c, r['src_wo'])


def _ro_guard(entity, op, body, user, row=None):
    """维修申请没审批通过：不能派工 / 开工 / 完工。"""
    if entity == 'repair_order' and op in ('assign', 'start', 'finish') and row and row.get('approval') in ('pending', 'rejected'):
        raise HTTPException(400, _tr('维修申请还没审批通过'))
    return None


@action('repair_order', 'submit_req')
def _ro_submit(c, r, body, user):
    need(r.get('approval') in (None, 'rejected'), _tr('当前状态不能执行这个操作'))
    db.update(c, 'repair_order', r['id'], {'approval': 'pending', 'node': _tr('维护主管审批'), 'req_type': r.get('req_type') or 'breakdown'}, raw=True)


@action('repair_order', 'approve')
def _ro_approve(c, r, body, user):
    state(r, 'pending', field='approval')
    db.update(c, 'repair_order', r['id'], {'approval': 'approved', 'node': None, 'reviewer': who(user)}, raw=True)


@action('repair_order', 'reject_req')
def _ro_reject(c, r, body, user):
    state(r, 'pending', field='approval')
    need(body.get('note'), _tr('请写驳回原因'))
    db.update(c, 'repair_order', r['id'], {'approval': 'rejected', 'node': None, 'reviewer': who(user),
                                           'solution': (r.get('solution') or '') + _tr('\n驳回：{n}', n=body['note'])}, raw=True)


def _push_spare(rule):
    def fn(c, r, body, user):
        from .. import docflow
        sid = docflow.push(c, rule, r['id'], user=user)
        s = db.get(c, 'spare_request', sid)
        return {'msg': _tr('已建领用申请 {code}，请添加备件明细', code=s['code']), 'id': sid, 'url': f'/e/spare_request?id={sid}'}
    return fn


crud.ACTIONS[('repair_order', 'to_spare')] = _push_spare('RO-SR')
crud.ACTIONS[('maint_record', 'to_spare')] = _push_spare('WO-SR')


@action('maint_record', 'to_fault')
def _wo_to_fault(c, r, body, user):
    from .. import docflow
    fid = docflow.push(c, 'WO-FR', r['id'], user=user)
    if not r.get('fault_report'):
        db.update(c, 'maint_record', r['id'], {'fault_report': fid}, raw=True)
    f = db.get(c, 'fault_report', fid)
    return {'msg': _tr('已建故障申报 {code}', code=f['code']), 'id': fid, 'url': f'/e/fault_report?id={fid}'}


@crud.view('repair_order', 'requests', '维修申请')
def _v_req(t):
    return t.c.req_type.isnot(None)


@crud.view('repair_order', 'records', '维修记录')
def _v_rec(t):
    return t.c.status.in_(('done', 'verified'))


# ───────────────────────── 领用申请 ─────────────────────────
def req_summary(c, rid):
    lines = db.rows(c, 'spare_request_line', request=rid, order=TABLES['spare_request_line'].c.seq)
    parts = []
    for ln in lines:
        s = db.get(c, 'spare_part', ln['spare'])
        parts.append(f"{(s or {}).get('name') or ln['spare']}×{fnum(ln['qty']):g}")
    db.update(c, 'spare_request', rid, {'summary': _tr('、').join(parts)[:190] or None}, raw=True)


@saved('spare_request')
def _sr_saved(c, rid, user, op):
    r = db.get(c, 'spare_request', rid)
    if op == 'create':
        vals = {'node': _tr('设备主管审批')}
        if not r.get('requester'):
            vals['requester'] = who(user)
        if r.get('repair_order') and not r.get('equipment'):
            vals['equipment'] = (db.get(c, 'repair_order', r['repair_order']) or {}).get('equipment')
        if r.get('wo') and not r.get('equipment'):
            vals['equipment'] = (db.get(c, 'maint_record', r['wo']) or {}).get('equipment')
        db.update(c, 'spare_request', rid, vals, raw=True)
    req_summary(c, rid)


@saved('spare_request_line')
def _srl_saved(c, rid, user, op):
    ln = db.get(c, 'spare_request_line', rid)
    rq = db.get(c, 'spare_request', ln['request'])
    if rq and rq['status'] not in ('pending', 'rejected'):
        raise HTTPException(400, _tr('已审批的领用申请不能改明细'))
    need(fnum(ln.get('qty')) > 0, _tr('数量要大于 0'))
    s = db.get(c, 'spare_part', ln['spare'])
    vals = {'stock': (s or {}).get('qty') or 0}
    if not ln.get('seq'):
        vals['seq'] = max([x.get('seq') or 0 for x in db.rows(c, 'spare_request_line', request=ln['request'])] or [0]) + 1
    db.update(c, 'spare_request_line', rid, vals, raw=True)
    req_summary(c, ln['request'])


@deleted('spare_request_line')
def _srl_deleted(c, row):
    req_summary(c, row['request'])


def stock_check(c, rid) -> dict:
    """库存校验：每行 申请 − 已出库 和当前库存比；低于最低库存的提醒。"""
    out = {'short': [], 'below_min': [], 'ok': True}
    for ln in db.rows(c, 'spare_request_line', request=rid):
        s = db.get(c, 'spare_part', ln['spare'])
        if not s:
            continue
        need_q = fnum(ln['qty']) - fnum(ln.get('issued_qty'), 0)
        have = fnum(s.get('qty'), 0)
        if need_q > have + 1e-9:
            out['short'].append({'spare': s['code'], 'name': s['name'], 'need': need_q, 'stock': have})
        elif s.get('min_qty') is not None and have - need_q < fnum(s['min_qty']):
            out['below_min'].append({'spare': s['code'], 'name': s['name'], 'after': round(have - need_q, 3), 'min': s['min_qty']})
    out['ok'] = not out['short']
    return out


@action('spare_request', 'approve')
def _sr_approve(c, r, body, user):
    state(r, 'pending')
    need(db.rows(c, 'spare_request_line', request=r['id'], limit=1), _tr('领用申请还没有明细'))
    chk = stock_check(c, r['id'])
    db.update(c, 'spare_request', r['id'], {'status': 'approved', 'node': _tr('仓库出库'), 'reviewer': who(user), 'reviewed_at': now(),
                                            'review_note': body.get('note') or None, 'stock_check': chk}, raw=True)
    msg = _tr('已审批通过')
    if chk['short']:
        msg += _tr('；库存不足：{v}', v=_tr('、').join(_tr('{n}（缺 {q:g}）', n=x['name'], q=x['need'] - x['stock']) for x in chk['short']))
    if chk['below_min']:
        msg += _tr('；出库后低于最低库存：{v}', v=_tr('、').join(x['name'] for x in chk['below_min']))
    return {'msg': msg, 'check': chk}


@action('spare_request', 'reject')
def _sr_reject(c, r, body, user):
    state(r, 'pending')
    need(body.get('note'), _tr('请写驳回原因'))
    db.update(c, 'spare_request', r['id'], {'status': 'rejected', 'node': None, 'reviewer': who(user), 'reviewed_at': now(), 'review_note': body['note']}, raw=True)
    notify(c, _tr('领用申请 {code} 被驳回：{n}', code=r['code'], n=body['note']), user=None, role='maint', link=f"/e/spare_request?id={r['id']}")


@action('spare_request', 'resubmit')
def _sr_resubmit(c, r, body, user):
    state(r, 'rejected')
    db.update(c, 'spare_request', r['id'], {'status': 'pending', 'node': _tr('设备主管审批')}, raw=True)


@action('spare_request', 'issue')
def _sr_issue(c, r, body, user):
    state(r, 'approved')
    from ..services.exec_outsource import _after_spare_txn
    done, short = 0, []
    for ln in db.rows(c, 'spare_request_line', request=r['id'], order=TABLES['spare_request_line'].c.seq):
        rem = fnum(ln['qty']) - fnum(ln.get('issued_qty'), 0)
        if rem <= 1e-9:
            continue
        s = db.get(c, 'spare_part', ln['spare'])
        q = min(rem, fnum((s or {}).get('qty'), 0))
        if q <= 1e-9:
            short.append((s or {}).get('name') or str(ln['spare']))
            continue
        tid = db.insert(c, 'spare_txn', {'spare': ln['spare'], 'kind': 'issue', 'qty': q, 'repair_order': r.get('repair_order'), 'maint_record': r.get('wo'),
                                         'equipment': r.get('equipment'), 'spare_request': r['id'], 'by': who(user), 'time': now(),
                                         'remark': _tr('领用申请 {code}', code=r['code'])})
        _after_spare_txn(c, tid, user)
        db.update(c, 'spare_request_line', ln['id'], {'issued_qty': round(fnum(ln.get('issued_qty'), 0) + q, 4)}, raw=True)
        if q < rem - 1e-9:
            short.append((s or {}).get('name'))
        done += 1
    left = [x for x in db.rows(c, 'spare_request_line', request=r['id']) if fnum(x['qty']) - fnum(x.get('issued_qty'), 0) > 1e-9]
    if not left:
        db.update(c, 'spare_request', r['id'], {'status': 'issued', 'node': None}, raw=True)
    if r.get('repair_order'):
        ro = db.get(c, 'repair_order', r['repair_order'])
        if ro:
            v = costs(c, ro)
            if v:
                db.update(c, 'repair_order', ro['id'], v, raw=True)
    need(done or not short, _tr('库存不足，没能出库：{v}', v=_tr('、').join(short)), 409)
    msg = _tr('已出库 {n} 行', n=done) + (_tr('；还差：{v}（补货后再点出库）', v=_tr('、').join(x for x in short if x)) if short else '')
    return {'msg': msg}


# ───────────────────────── 备件入库：待验收 → 验收过账 ─────────────────────────
_ORIG = {}


def _spare_txn_after_save(c, rid, user):
    t = db.get(c, 'spare_txn', rid)
    if t['kind'] == 'in' and t.get('in_type') and t.get('status') in (None, 'draft') and t.get('balance') is None:
        sp = db.get(c, 'spare_part', t['spare'])
        price = t.get('price') if t.get('price') is not None else (sp or {}).get('price')
        db.update(c, 'spare_txn', rid, {'status': 'draft', 'price': price, 'amount': round(fnum(t['qty']) * fnum(price, 0), 2), 'time': t.get('time') or now()}, raw=True)
        return
    _ORIG['fn'](c, rid, user)
    t = db.get(c, 'spare_txn', rid)
    vals = {}
    if t.get('balance') is not None and t.get('status') != 'posted':
        vals['status'] = 'posted'
    amt = round(fnum(t['qty']) * fnum(t.get('price'), 0), 2)
    if amt != (t.get('amount') or 0):
        vals['amount'] = amt
    if vals:
        db.update(c, 'spare_txn', rid, vals, raw=True)
    if t.get('repair_order'):
        ro = db.get(c, 'repair_order', t['repair_order'])
        if ro:
            v = costs(c, ro)
            if v:
                db.update(c, 'repair_order', ro['id'], v, raw=True)


def accept_in(c, t, user):
    need(t['kind'] == 'in' and t.get('status') == 'draft', _tr('只有待验收的入库单能验收'))
    db.update(c, 'spare_txn', t['id'], {'status': 'posted', 'acceptor': t.get('acceptor') or who(user)}, raw=True)
    _ORIG['fn'](c, t['id'], user)


@action('spare_txn', 'accept')
def _st_accept(c, r, body, user):
    accept_in(c, r, user)
    t = db.get(c, 'spare_txn', r['id'])
    return {'msg': _tr('已验收入库，结存 {b:g}', b=t['balance'] or 0)}


@router.post('/api/eam/spare_in/accept')
def spare_in_accept(body: dict = Body(...), user=Depends(perms.require('spare.spare_txn.accept'))):
    """批量验收：{ids: [...]}"""
    ok, bad = [], []
    with db.engine.begin() as c:
        for i in body.get('ids') or []:
            t = db.get(c, 'spare_txn', int(i))
            if not t or not perms.in_scope(user, 'spare_txn', t):
                bad.append({'id': i, 'error': _tr('记录不存在')})
                continue
            try:
                with c.begin_nested():
                    accept_in(c, t, user)
                ok.append(t['code'])
            except HTTPException as ex:
                bad.append({'id': i, 'code': t['code'], 'error': ex.detail})
    return {'ok': True, 'accepted': ok, 'failed': bad, 'msg': _tr('已验收 {n} 张', n=len(ok))}


def install_hooks():
    if 'fn' not in _ORIG:
        _ORIG['fn'] = crud.HOOKS.get(('spare_txn', 'after_save'))
        crud.HOOKS[('spare_txn', 'after_save')] = _spare_txn_after_save
    if _ro_guard not in crud.GUARDS:
        crud.GUARDS.append(_ro_guard)
    if _ro_after_action not in crud.ACTION_HOOKS:
        crud.ACTION_HOOKS.append(_ro_after_action)


def recent_open_faults(c, eid, hours=72):
    ft = TABLES['fault_report']
    return db.rows(c, 'fault_report', ft.c.equipment == eid, ft.c.status == 'pending', ft.c.reported_at >= now() - timedelta(hours=hours))
