"""一道工序谁能接收、开工、报工，哪些工序在这个工位上做。电脑、手机、工位终端走同一套规则，开关在 报工设置（report_rules.py）。"""
import sqlalchemy as sa
from fastapi import HTTPException

from .. import db, perms
from ..i18n import _tr
from ..schema import TABLES
from .report_rules import P_BEHALF, P_CORRECT, clocked_in, rules

OPEN = ('released', 'in_progress')
PERSONAL = {'accept': '接收', 'reject': '拒收', 'start': '开工'}          # 由被派工的人自己做；派工、改派、暂停、恢复、终止归班组长、计划员


def station_ops(ws, eq_code=None):
    """这个工位上做的工序（查询条件）：指定了工作站的只认那个工作站，指定了设备的只认那几台；都没指定的按工位组，没填工位组的按工序
    （和排产 scheduling.op_machines 同一口径）。"""
    ot = TABLES['wo_op']
    codes = {x for x in (ws['code'], eq_code) if x}
    fixed = sa.and_(ot.c.machines_fixed.is_(True), ot.c.machines != '')
    auto = [ot.c.station_group == (ws['group'] or ws['code'])]
    if ws.get('process'):
        auto.append(sa.and_(sa.func.coalesce(ot.c.station_group, '') == '', ot.c.process == ws['process']))
    text = sa.literal(',') + sa.func.coalesce(ot.c.machines, '') + ','
    return sa.or_(ot.c.workstation == ws['id'],
                  sa.and_(ot.c.workstation.is_(None), sa.or_(sa.and_(fixed, sa.or_(*[text.contains(f',{x},', autoescape=True) for x in codes])),
                                                             sa.and_(sa.func.coalesce(ot.c.machines_fixed, sa.false()).is_(False), sa.or_(*auto)))))


def lock_op(c, oid):
    """写入前重读并锁定同一行，防止报工和撤回、改派、暂停交错。"""
    if c.dialect.name == 'sqlite' and not c.connection.driver_connection.in_transaction:
        c.exec_driver_sql('BEGIN IMMEDIATE')
    ot = TABLES['wo_op']
    row = c.execute(sa.select(ot).where(ot.c.id == oid).with_for_update()).mappings().first()
    if not row:
        raise HTTPException(404, _tr('工序任务不存在'))
    return dict(row)


def started(op) -> bool:
    return bool(op.get('act_start')) or op['status'] in ('running', 'done')


def _emp_id(v):
    return int(v) if str(v or '').isdigit() else None


def _emp_name(c, eid):
    e = db.get(c, 'employee', _emp_id(eid)) if _emp_id(eid) else None
    return e['name'] if e else _tr('其他员工')


def _clock_msg(c, person):
    if not _emp_id(person):
        return _tr('请先选择员工并上工')
    return _tr('{n} 还没有上工，请先在工位终端上工', n=_emp_name(c, person))


def at_terminal(c, op, user, body) -> bool:
    """共用的工位终端：终端上选的就是被派工的人，他在这个工位上了工，这道工序也在这个工位上做。不能单凭传来的员工编号替人操作。"""
    if body.get('source') != 'terminal' or str(body.get('employee') or '') != str(op.get('assignee') or '-') or not perms.can(user, 'page.station'):
        return False
    code = str(body.get('workstation') or '').strip()
    ws = db.get(c, 'workstation', code=code) if code else None
    if not ws or not perms.in_scope(user, 'workstation', ws):
        return False
    at, ot = TABLES['attendance'], TABLES['wo_op']
    if not any(code in [x.strip() for x in (r.get('workstations') or '').split(',')] for r in db.rows(c, 'attendance', at.c.clock_off.is_(None), employee=op['assignee'])):
        return False
    eq = db.get(c, 'equipment', ws['equipment']) if ws.get('equipment') else None
    return c.execute(sa.select(ot.c.id).where((ot.c.id == op['id']) & station_ops(ws, eq['code'] if eq else None))).first() is not None


def on_behalf(op, user) -> bool:
    """这个人不是被派工的员工，但有“代操作工接收、拒收、开工”的权限。"""
    return user is not None and bool(op.get('assignee')) and op['assignee'] != user.get('employee') and perms.can(user, P_BEHALF)


def owner_block(c, op, user, body, act=None):
    """派了工的任务由本人来做：不能做的原因（能做返回 None）。act = 接收 / 拒收 / 开工，不给 = 报工。"""
    if not op.get('assignee') or user is None or op['assignee'] == user.get('employee') or at_terminal(c, op, user, body):
        return None
    if perms.can(user, P_BEHALF if act else P_CORRECT):
        return None
    if body.get('source') == 'terminal' and str(body.get('employee') or '') == str(op['assignee']):
        return _clock_msg(c, op['assignee'])
    return _tr('任务已派给 {n}，要由本人{act}；班组长可以撤回或改派', n=_emp_name(c, op['assignee']), act=_tr(PERSONAL[act]) if act else _tr('报工'))


def check_action(c, op, act, body, user):
    """接收、拒收、开工之前：锁住这道工序，核对工单状态、是不是本人、上没上工。返回重新读到的工序。"""
    op = lock_op(c, op['id'])
    wo = db.get(c, 'work_order', op['work_order'])
    if not wo or wo['status'] not in OPEN or op['status'] == 'done':
        raise HTTPException(409, _tr('工单或工序已经结束，请刷新任务列表'))
    rule = rules(c)
    if act in PERSONAL and rule['require_owner']:
        reason = owner_block(c, op, user, body, act)
        if reason:
            raise HTTPException(409, reason)
    if act == 'start':
        if op.get('dispatch') in ('rejected', 'paused', 'terminated'):
            raise HTTPException(409, _tr('当前派工状态不能开工，请刷新任务列表'))
        person = body.get('employee') or op.get('assignee') or (user or {}).get('employee')
        if rule['require_clock'] and not clocked_in(c, _emp_id(person)):
            raise HTTPException(409, _clock_msg(c, person))
    return op


def backfill(user, body) -> bool:
    """补报：填了开工时间的人工报工，要有“报工更正、补报”权限。没在系统里点开工的活，事后按实际时间补录用。"""
    return bool(body.get('start')) and body.get('source') not in ('mobile', 'scan', 'terminal') and perms.can(user, P_CORRECT)


def report_block(c, op, wo, user, body):
    """不能报工的原因（能报返回 None）。"""
    if wo['status'] not in OPEN:
        return _tr('工单状态不能报工')
    stop = {'terminated': _tr('工序已终止，不能报工'), 'paused': _tr('任务已暂停，请先恢复生产'), 'rejected': _tr('任务已拒收，等待重新派工')}.get(op.get('dispatch'))
    if stop:
        return stop
    rule = rules(c)
    given = body.get('employee')
    if rule['require_owner'] and user is not None:
        reason = owner_block(c, op, user, body)
        if reason:
            return reason
        if not perms.can(user, P_CORRECT):
            if op.get('assignee') and given and str(given) != str(op['assignee']):
                return _tr('报工人必须是被派工的员工')
            if not op.get('assignee') and given and body.get('source') != 'terminal' and str(given) != str(user.get('employee')):
                return _tr('只能报自己的产量；替别人报工需要“报工更正、补报”权限')
    late = backfill(user, body)
    if rule['require_start'] and not started(op) and not late:
        return _tr('还没有开工：请先开工再报工')
    person = given or op.get('assignee') or (user or {}).get('employee')
    if rule['require_clock'] and not late and not clocked_in(c, _emp_id(person)):
        return _clock_msg(c, person)
