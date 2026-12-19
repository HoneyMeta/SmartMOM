"""排班：排班计划（轮班方式 / 倒班方式 → 生成排班明细）、分配任务与任务饱和度、排班日历（周 / 月；班组 / 个人 / 分类）、批量排班、
冲突检测；技能矩阵、工作站授权（有效期状态、续证培训、撤销）。

接口：
  GET  /api/mes/roster/calendar?start=&days=&view=team|person|category&team=&category=&line=
  POST /api/mes/roster/batch {teams, employees, start, end, shift, kind, weekdays}   批量排班（同一天同一对象覆盖）
  GET  /api/mes/roster/conflicts?start=&days=                                        冲突检测（一人两班、班间休息不足、休息日被排班）
  GET  /api/mes/roster/export.csv?start=&days=&view=
  GET  /api/mes/skills/matrix?team=&by=process|workstation                           技能矩阵（导出 CSV：/api/mes/skills/matrix.csv）
  GET  /api/mes/skills/auth?days=30                                                   工作站授权与到期
  POST /api/mes/skills/renew {ids}                                                    批量安排续证培训
"""
from ..i18n import _tr
import csv
import io
from collections import defaultdict
from datetime import date, timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import PlainTextResponse

from .. import db, perms
from ..auth import current_user
from ..crud import action, attach_labels, out
from ..schema import TABLES
from .common import (FW_COMMA, days_between, dt_of, need, notify, notify_employee, now, saved, shift_hours, tick, to_date, today, who)

router = APIRouter()
WEEKDAYS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
WORKDAY_HOOKS: list = []      # fn(conn, day[, plan]) -> True 工作日 / False 休息 / None 不知道（主数据中心的工厂日历挂在这里：有产线的计划按产线的日历）
KIND_SHORT = {'work': '班', 'rest': '休息', 'duty': '值班', 'overtime': '加班', 'leave': '请假'}


def order_codes(v) -> list[str]:
    """班次顺序：英文逗号、全角逗号、顿号都算分隔。"""
    return [x.strip() for x in str(v or '').replace(FW_COMMA, ',').replace(chr(0x3001), ',').split(',') if x.strip()]


def _shifts(c, plan) -> list[dict]:
    st = TABLES['shift']
    if plan.get('shift_order'):
        res = []
        for code in order_codes(plan['shift_order']):
            s = db.get(c, 'shift', code=code)
            if s:
                res.append(s)
        if res:
            return res
    return sorted(db.rows(c, 'shift', st.c.active.isnot(False)), key=lambda s: (s['start'] or ''))


def _period(plan, d: date) -> int:
    s, n = plan['start_date'], max(1, plan['rotate_n'] or 1)
    if plan['rotate_by'] == 'day':
        k = (d - s).days
    elif plan['rotate_by'] == 'month':
        k = (d.year - s.year) * 12 + d.month - s.month
    else:
        k = ((d - timedelta(days=d.weekday())) - (s - timedelta(days=s.weekday()))).days // 7
    return k // n


def _rest_days(plan) -> set:
    out = set()
    for x in str(plan.get('rest_days') or '').replace(FW_COMMA, ',').split(','):
        x = x.strip()
        if x.isdigit() and 1 <= int(x) <= 7:
            out.add(int(x))
    return out


def is_workday(c, d: date, plan=None) -> bool:
    for h in WORKDAY_HOOKS:
        try:
            r = h(c, d, plan) if getattr(getattr(h, '__code__', None), 'co_argcount', 2) >= 3 else h(c, d)
        except Exception:      # noqa: BLE001
            r = None
        if r is not None:
            return bool(r)
    return not plan or (d.isoweekday() not in _rest_days(plan))


def slots_for(plan, shifts, n_teams):
    """轮班的"位置"：固定班 = 每个班组固定一个班；两班倒 / 三班倒 = 前 2 / 3 个班次轮转，班组多于班次时多出来的位置是休息；四班三运转 = 3 个班 + 1 休。"""
    k = {'fixed': 1, 'two': 2, 'three': 3, 'four_three': 3}.get(plan['rotation'], 3)
    sl = list(shifts[:k])
    if plan['rotation'] == 'four_three':
        sl.append(None)
    while plan['rotation'] != 'fixed' and len(sl) < n_teams:
        sl.append(None)
    return sl


def generate(c, plan, user=None) -> dict:
    need(plan['start_date'] and plan['end_date'] and plan['end_date'] >= plan['start_date'], _tr('请填写开始日期和结束日期（结束不早于开始）'))
    need((plan['end_date'] - plan['start_date']).days <= 400, _tr('一次最多生成 400 天的排班'))
    teams = db.rows(c, 'shift_plan_team', order=TABLES['shift_plan_team'].c.seq, plan=plan['id'])
    need(teams, _tr('请先在排班计划里添加参与的班组'))
    shifts = _shifts(c, plan)
    need(shifts, _tr('还没有班次：请先在"班次"里维护'))
    slots = slots_for(plan, shifts, len(teams))
    rt = TABLES['shift_roster']
    c.execute(rt.delete().where((rt.c.plan == plan['id']) & (rt.c.employee.is_(None))))
    n = 0
    for i, t in enumerate(teams):
        if plan['rotation'] == 'fixed':
            fixed = next((s for s in shifts if s['id'] == t['first_shift']), shifts[0])
        start = next((j for j, s in enumerate(slots) if s and s['id'] == t['first_shift']), i % len(slots))
        for d in days_between(plan['start_date'], plan['end_date']):
            s = fixed if plan['rotation'] == 'fixed' else slots[(start + _period(plan, d)) % len(slots)]
            work = s is not None and is_workday(c, d, plan)
            db.insert(c, 'shift_roster', {'day': d, 'team': t['team'], 'shift': s['id'] if (s and work) else None, 'kind': 'work' if work else 'rest',
                                          'hours': shift_hours(s) if work else 0, 'plan': plan['id']}, raw=True)
            n += 1
    et = TABLES['employee']
    people = c.execute(sa.select(sa.func.count()).select_from(et).where(et.c.team.in_([t['team'] for t in teams]))).scalar() or 0
    db.update(c, 'shift_plan', plan['id'], {'people': people, 'generated_at': now()}, raw=True)
    return {'msg': _tr('已生成 {n} 条排班（{t} 个班组，{d} 天）', n=n, t=len(teams), d=(plan['end_date'] - plan['start_date']).days + 1), 'rows': n}


@action('shift_plan', 'generate')
def _plan_generate(c, p, body, user):
    return generate(c, p, user)


@action('shift_plan', 'activate')
def _plan_activate(c, p, body, user):
    need(p['status'] == 'draft', _tr('只有草稿状态的排班计划可以确认'))
    rt = TABLES['shift_roster']
    if not c.execute(sa.select(rt.c.id).where(rt.c.plan == p['id']).limit(1)).first():
        generate(c, p, user)
    db.update(c, 'shift_plan', p['id'], {'status': 'active'}, raw=True)
    return {'msg': _tr('排班计划已确认生效')}


@action('shift_plan', 'disable')
def _plan_disable(c, p, body, user):
    db.update(c, 'shift_plan', p['id'], {'status': 'disabled'}, raw=True)
    return {'msg': _tr('已停用')}


def team_roster(c, team_id, d: date):
    """班组某天的排班（个人排班不算）。"""
    return db.get(c, 'shift_roster', team=team_id, day=d, employee=None)


def allocate(c, plan, days=7, user=None) -> dict:
    """分配任务：未来 N 天里计划开始落在某班次、还没派工的工序任务 → 当班班组里有该工序技能、负荷最少的人；算任务饱和度。"""
    ot, wt = TABLES['wo_op'], TABLES['work_order']
    teams = [t['team'] for t in db.rows(c, 'shift_plan_team', plan=plan['id'])]
    emps = db.rows(c, 'employee', TABLES['employee'].c.team.in_(teams or [-1]))
    skills = defaultdict(set)
    for s in db.rows(c, 'skill'):
        if not s['valid_until'] or s['valid_until'] >= today():
            skills[s['employee']].add(s['process'])
    d0 = max(today(), plan['start_date'])
    d1 = min(plan['end_date'], d0 + timedelta(days=max(1, int(days)) - 1))
    load = defaultdict(float)
    assigned, cap_h, task_h = 0, 0.0, 0.0
    for d in days_between(d0, d1):
        for r in db.rows(c, 'shift_roster', TABLES['shift_roster'].c.team.in_(teams or [-1]), day=d, employee=None):
            if r['kind'] not in ('work', 'overtime', 'duty') or not r['shift']:
                continue
            s = db.get(c, 'shift', r['shift'])
            from .common import shift_window
            a, b = shift_window(c, d, s['id'])
            members = [e for e in emps if e['team'] == r['team']]
            cap_h += (r['hours'] or shift_hours(s)) * len(members)
            ops = [dict(x) for x in c.execute(sa.select(ot).join(wt, wt.c.id == ot.c.work_order).where(
                wt.c.status.in_(('released', 'in_progress')) & (ot.c.status != 'done') & (ot.c.plan_start >= a) & (ot.c.plan_start < b))).mappings()]
            for o in ops:
                hrs = ((o['plan_end'] - o['plan_start']).total_seconds() / 3600) if o['plan_end'] else 1.0
                task_h += hrs
                if o['assignee']:
                    continue
                cand = [e for e in members if not o['process'] or o['process'] in skills[e['id']]] or members
                if not cand:
                    continue
                e = min(cand, key=lambda x: load[x['id']])
                load[e['id']] += hrs
                db.update(c, 'wo_op', o['id'], {'assignee': e['id'], 'shift': s['id'], 'dispatch': o.get('dispatch') or 'pending'}, raw=True)
                assigned += 1
    sat = round(task_h / cap_h * 100, 1) if cap_h else None
    db.update(c, 'shift_plan', plan['id'], {'saturation': sat}, raw=True)
    return {'msg': _tr('已分配 {n} 个工序任务，任务饱和度 {s}%', n=assigned, s=sat if sat is not None else '—'), 'assigned': assigned, 'saturation': sat}


@action('shift_plan', 'allocate')
def _plan_allocate(c, p, body, user):
    return allocate(c, p, int(float(body.get('days') or 7)), user)


# ───────────────────────── 日历 ─────────────────────────
def _cells(c, d0, d1, teams=None, employees=None):
    rt = TABLES['shift_roster']
    q = [rt.c.day >= d0, rt.c.day <= d1]
    rows = db.rows(c, 'shift_roster', *q, order=rt.c.id)
    shifts = {s['id']: s for s in db.rows(c, 'shift')}
    team_cell, emp_cell = {}, {}
    for r in rows:
        s = shifts.get(r['shift'])
        cell = {'id': r['id'], 'kind': r['kind'], 'shift': r['shift'], 'code': s['code'] if s else '', 'name': s['name'] if s else '',
                'time': f"{s['start']}-{s['end']}" if s else '', 'plan': r['plan'], 'hours': r['hours']}
        if r['employee']:
            emp_cell[(r['employee'], r['day'])] = cell
        elif r['team']:
            team_cell[(r['team'], r['day'])] = cell
    return team_cell, emp_cell


@router.get('/api/mes/roster/calendar')
def calendar(start: str = '', days: int = 7, view: str = 'team', team: int = 0, category: int = 0, line: int = 0, user=Depends(perms.require('roster.shift_roster.read'))):
    d0 = to_date(start) or (today() - timedelta(days=today().weekday()))
    days = max(1, min(int(days or 7), 62))
    d1 = d0 + timedelta(days=days - 1)
    cols = [{'day': d.isoformat(), 'dow': d.isoweekday(), 'label': f"{d.strftime('%m-%d')} {_tr(WEEKDAYS[d.weekday()])}", 'today': d == today()}
            for d in days_between(d0, d1)]
    with db.engine.connect() as c:
        tt = TABLES['team']
        tq = []
        if team:
            tq.append(tt.c.id == team)
        if category:
            tq.append(tt.c.category == category)
        if line:
            tq.append(tt.c.line == line)
        teams = db.rows(c, 'team', *tq, order=tt.c.code)
        attach_labels(c, 'team', teams)
        team_cell, emp_cell = _cells(c, d0, d1)
        rows = []
        if view == 'person':
            emps = db.rows(c, 'employee', TABLES['employee'].c.team.in_([t['id'] for t in teams] or [-1]), order=TABLES['employee'].c.code)
            tn = {t['id']: t['name'] for t in teams}
            for e in emps:
                cells = {}
                for col in cols:
                    d = date.fromisoformat(col['day'])
                    own = emp_cell.get((e['id'], d))
                    cells[col['day']] = {**own, 'own': True} if own else team_cell.get((e['team'], d))
                rows.append({'id': e['id'], 'key': f"{e['code']} {e['name']}", 'sub': tn.get(e['team'], ''), 'team': e['team'], 'employee': e['id'], 'cells': cells})
        elif view == 'category':
            cats = {x['id']: x for x in db.rows(c, 'team_category')}
            groups = defaultdict(list)
            for t in teams:
                groups[t['category']].append(t)
            for cid, ts in groups.items():
                cells = {}
                for col in cols:
                    d = date.fromisoformat(col['day'])
                    cnt = defaultdict(int)
                    for t in ts:
                        x = team_cell.get((t['id'], d))
                        cnt[(x or {}).get('code') or (x or {}).get('kind') or '—'] += 1
                    cells[col['day']] = {'summary': dict(cnt)}
                rows.append({'id': cid or 0, 'key': (cats.get(cid) or {}).get('name') or _tr('未分类'), 'sub': _tr('{n} 个班组', n=len(ts)), 'cells': cells})
        else:
            for t in teams:
                rows.append({'id': t['id'], 'key': t['name'], 'sub': t.get('category__label') or '', 'team': t['id'],
                             'cells': {col['day']: team_cell.get((t['id'], date.fromisoformat(col['day']))) for col in cols}})
        shifts = [{'id': s['id'], 'code': s['code'], 'name': s['name'], 'time': f"{s['start']}-{s['end']}"} for s in db.rows(c, 'shift', order=TABLES['shift'].c.start)]
        confl = conflicts(c, d0, d1)
    return {'start': d0.isoformat(), 'end': d1.isoformat(), 'columns': cols, 'rows': rows, 'shifts': shifts, 'conflicts': confl,
            'kinds': {k: _tr(v) for k, v in KIND_SHORT.items()}}


@router.post('/api/mes/roster/batch')
def batch(body: dict = Body(...), user=Depends(perms.require('roster.shift_roster.create'))):
    """批量排班：给班组 / 个人在日期范围（可限定周几）排同一个班或休息。同一天同一对象已有的排班被覆盖。"""
    d0, d1 = to_date(body.get('start')), to_date(body.get('end') or body.get('start'))
    need(d0 and d1 and d1 >= d0 and (d1 - d0).days <= 366, _tr('请选择日期范围（最多一年）'))
    kind = body.get('kind') or 'work'
    need(kind in KIND_SHORT, _tr('类型不对'))
    teams = [int(x) for x in body.get('teams') or []]
    emps = [int(x) for x in body.get('employees') or []]
    need(teams or emps, _tr('请选择班组或人员'))
    wd = {int(x) for x in body.get('weekdays') or []}
    sid = int(body['shift']) if body.get('shift') else None
    need(kind not in ('work', 'overtime', 'duty') or sid, _tr('上班 / 加班 / 值班请选择班次'))
    rt = TABLES['shift_roster']
    n = 0
    with db.engine.begin() as c:
        s = db.get(c, 'shift', sid) if sid else None
        for d in days_between(d0, d1):
            if wd and d.isoweekday() not in wd:
                continue
            for t in teams:
                c.execute(rt.delete().where((rt.c.day == d) & (rt.c.team == t) & rt.c.employee.is_(None)))
                db.insert(c, 'shift_roster', {'day': d, 'team': t, 'shift': sid if kind != 'rest' else None, 'kind': kind,
                                              'hours': shift_hours(s) if s and kind != 'rest' else 0, 'remark': body.get('remark') or ''}, raw=True)
                n += 1
            for e in emps:
                emp = db.get(c, 'employee', e)
                c.execute(rt.delete().where((rt.c.day == d) & (rt.c.employee == e)))
                db.insert(c, 'shift_roster', {'day': d, 'team': emp['team'] if emp else None, 'employee': e, 'shift': sid if kind != 'rest' else None, 'kind': kind,
                                              'hours': shift_hours(s) if s and kind != 'rest' else 0, 'remark': body.get('remark') or ''}, raw=True)
                n += 1
        confl = conflicts(c, d0, d1)
    return {'ok': True, 'rows': n, 'msg': _tr('已排 {n} 条', n=n), 'conflicts': confl}


@router.post('/api/mes/roster/clear')
def clear(body: dict = Body(...), user=Depends(perms.require('roster.shift_roster.delete'))):
    """删除个人排班（恢复按班组排班）或班组某天的排班。"""
    rt = TABLES['shift_roster']
    with db.engine.begin() as c:
        ids = [int(x) for x in body.get('ids') or []]
        for i in ids:
            if db.get(c, 'shift_roster', i):
                db.delete(c, 'shift_roster', i)
    return {'ok': True, 'msg': _tr('已删除 {n} 条', n=len(ids))}


def conflicts(c, d0, d1) -> list[dict]:
    """冲突：同一人同一天两个班；相邻两天班间休息不足 8 小时（如夜班接早班）；同一天班组排了班、个人却被排在另一个班组。"""
    rt = TABLES['shift_roster']
    rows = db.rows(c, 'shift_roster', rt.c.day >= d0 - timedelta(days=1), rt.c.day <= d1)
    shifts = {s['id']: s for s in db.rows(c, 'shift')}
    emps = {e['id']: e for e in db.rows(c, 'employee')}
    by_team = defaultdict(list)
    for e in emps.values():
        by_team[e['team']].append(e['id'])
    eff = defaultdict(dict)           # employee -> day -> roster
    for r in rows:
        if r['employee'] is None and r['team']:
            for eid in by_team.get(r['team'], []):
                eff[eid].setdefault(r['day'], r)
    out = []
    own = defaultdict(list)
    for r in rows:
        if r['employee']:
            own[(r['employee'], r['day'])].append(r)
            eff[r['employee']][r['day']] = r
    for (eid, d), rs in own.items():
        if len(rs) > 1 and d >= d0:
            out.append({'kind': 'double', 'employee': eid, 'name': (emps.get(eid) or {}).get('name'), 'day': d.isoformat(), 'msg': _tr('{n} 同一天排了 {k} 个班', n=(emps.get(eid) or {}).get('name'), k=len(rs))})
    for eid, m in eff.items():
        for d, r in m.items():
            if d < d0:
                continue
            prev = m.get(d - timedelta(days=1))
            if not prev or prev['kind'] not in ('work', 'overtime', 'duty') or r['kind'] not in ('work', 'overtime', 'duty'):
                continue
            s1, s2 = shifts.get(prev['shift']), shifts.get(r['shift'])
            if not s1 or not s2:
                continue
            try:
                h1 = int(s1['end'].split(':')[0]) + int(s1['end'].split(':')[1]) / 60
                st1 = int(s1['start'].split(':')[0])
                h2 = int(s2['start'].split(':')[0]) + int(s2['start'].split(':')[1]) / 60
            except (AttributeError, ValueError, IndexError):
                continue
            end_prev = h1 + (24 if h1 <= st1 else 0)        # 跨零点的班：结束算在第二天
            gap = 24 + h2 - end_prev
            if gap < 8:
                out.append({'kind': 'rest', 'employee': eid, 'name': (emps.get(eid) or {}).get('name'), 'day': d.isoformat(),
                            'msg': _tr('{n} {d}：上一班 {a} 下班后只休息 {g:g} 小时就接 {b}', n=(emps.get(eid) or {}).get('name'), d=d.isoformat(), a=s1['name'], g=round(gap, 1), b=s2['name'])})
    return out[:200]


@router.get('/api/mes/roster/conflicts')
def conflicts_api(start: str = '', days: int = 7, user=Depends(perms.require('roster.shift_roster.read'))):
    d0 = to_date(start) or today()
    with db.engine.connect() as c:
        return {'items': conflicts(c, d0, d0 + timedelta(days=max(1, min(days, 62)) - 1))}


@router.get('/api/mes/roster/export.csv', response_class=PlainTextResponse)
def export(start: str = '', days: int = 7, view: str = 'team', user=Depends(perms.require('roster.shift_roster.read'))):
    d = calendar(start, days, view, user=user)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([_tr('班组') if view != 'person' else _tr('人员')] + [x['label'] for x in d['columns']])
    for r in d['rows']:
        line = [r['key']]
        for col in d['columns']:
            x = r['cells'].get(col['day'])
            if not x:
                line.append('')
            elif 'summary' in x:
                line.append(' '.join(f'{k}:{v}' for k, v in x['summary'].items()))
            else:
                line.append(x['name'] or _tr(KIND_SHORT.get(x['kind'], x['kind'])))
        w.writerow(line)
    return PlainTextResponse('﻿' + buf.getvalue(), media_type='text/csv; charset=utf-8', headers={'Content-Disposition': 'attachment; filename=roster.csv'})


# ───────────────────────── 技能矩阵 / 工作站授权 ─────────────────────────
def auth_status(valid_until, warn_days=30) -> str:
    if not valid_until:
        return 'valid'
    if valid_until < today():
        return 'expired'
    if valid_until <= today() + timedelta(days=warn_days):
        return 'expiring'
    return 'valid'


@tick(600, 'auth_status')
def refresh_auth():
    with db.engine.begin() as c:
        for r in db.rows(c, 'station_auth', TABLES['station_auth'].c.status != 'revoked'):
            st = auth_status(r['valid_until'])
            if st != r['status']:
                db.update(c, 'station_auth', r['id'], {'status': st}, raw=True)
                if st in ('expiring', 'expired'):
                    notify_employee(c, r['employee'], _tr('工作站授权{s}：{w}', s=_tr('即将到期') if st == 'expiring' else _tr('已过期'), w=_ws_code(c, r['workstation'])),
                                    level='warn', link='/mes/roster?tab=auth', source=_tr('工作站授权'))


def _ws_code(c, wid):
    w = db.get(c, 'workstation', wid) if wid else None
    return w['code'] if w else ''


@saved('shift_plan')
def _plan_saved(c, rid, user, op):
    """班次顺序里的班次编码要存在（写错了以前会悄悄退回“按开始时间排的启用班次”）。"""
    p = db.get(c, 'shift_plan', rid)
    bad = [x for x in order_codes(p.get('shift_order')) if not db.get(c, 'shift', code=x)]
    need(not bad, _tr('班次顺序里没有这些班次编码：{v}', v=', '.join(bad)))


@saved('station_auth')
def _auth_saved(c, rid, user, op):
    r = db.get(c, 'station_auth', rid)
    if r['status'] != 'revoked':
        st = auth_status(r['valid_until'])
        if st != r['status']:
            db.update(c, 'station_auth', rid, {'status': st}, raw=True)


def _renew(c, entity, r, body, user):
    d = to_date(body.get('date')) or today() + timedelta(days=7)
    db.update(c, entity, r['id'], {'training': 'planned', 'training_date': d}, raw=True)
    notify_employee(c, r['employee'], _tr('已安排续证培训：{d}', d=d.isoformat()), _tr('请按时参加培训，培训合格后延长资质有效期'), link='/mes/roster?tab=skills',
                    source=_tr('技能资质'))
    return {'msg': _tr('已安排续证培训（{d}），并通知本人', d=d.isoformat())}


def _renew_done(c, entity, r, body, user):
    months = int(float(body.get('months') or 12))
    base = max(today(), r['valid_until'] or today())
    y, m = divmod(base.month - 1 + months, 12)
    try:
        nd = base.replace(year=base.year + y, month=m + 1)
    except ValueError:
        nd = base.replace(year=base.year + y, month=m + 1, day=28)
    vals = {'training': 'done', 'valid_until': nd}
    if entity == 'station_auth':
        vals['status'] = 'valid'
    db.update(c, entity, r['id'], vals, raw=True)
    return {'msg': _tr('培训完成，有效期延至 {d}', d=nd.isoformat())}


@action('station_auth', 'renew')
def _sa_renew(c, r, body, user):
    return _renew(c, 'station_auth', r, body, user)


@action('station_auth', 'renew_done')
def _sa_renew_done(c, r, body, user):
    return _renew_done(c, 'station_auth', r, body, user)


@action('station_auth', 'revoke')
def _sa_revoke(c, r, body, user):
    db.update(c, 'station_auth', r['id'], {'status': 'revoked'}, raw=True)
    notify_employee(c, r['employee'], _tr('工作站授权已撤销：{w}', w=_ws_code(c, r['workstation'])), body.get('note') or '', level='warn', source=_tr('工作站授权'))
    return {'msg': _tr('已撤销授权')}


@action('skill', 'renew')
def _sk_renew(c, r, body, user):
    return _renew(c, 'skill', r, body, user)


@action('skill', 'renew_done')
def _sk_renew_done(c, r, body, user):
    return _renew_done(c, 'skill', r, body, user)


LEVEL = {'1': 'L1', '2': 'L2', '3': 'L3', '4': 'L4'}


def skill_matrix(c, team=0, by='process'):
    et = TABLES['employee']
    emps = db.rows(c, 'employee', *([et.c.team == team] if team else []), order=et.c.code)
    attach_labels(c, 'employee', emps)
    sk = db.rows(c, 'skill')
    if by == 'workstation':
        cols = [{'key': f"w{w['id']}", 'label': f"{w['code']} {w['name']}", 'id': w['id']} for w in db.rows(c, 'workstation', order=TABLES['workstation'].c.code)]
        auth = {(a['employee'], a['workstation']): a for a in db.rows(c, 'station_auth') if a['status'] != 'revoked'}
    else:
        used = {s['process'] for s in sk if s['process']}
        procs = [p for p in db.rows(c, 'process', order=TABLES['process'].c.code) if p['id'] in used] or db.rows(c, 'process', order=TABLES['process'].c.code)
        cols = [{'key': f"p{p['id']}", 'label': p['name'], 'id': p['id']} for p in procs]
    by_emp = defaultdict(list)
    for s in sk:
        by_emp[s['employee']].append(s)
    rows = []
    for e in emps:
        r = {'id': e['id'], 'code': e['code'], 'name': e['name'], 'team': e.get('team__label') or '', 'cells': {}, 'n': 0, 'expiring': 0, 'cert': ''}
        for col in cols:
            if by == 'workstation':
                a = auth.get((e['id'], col['id']))
                if a:
                    st = auth_status(a['valid_until'])
                    r['cells'][col['key']] = {'level': a['level'], 'until': db.jsonable(a['valid_until']), 'status': st, 'id': a['id'], 'entity': 'station_auth'}
            else:
                s = next((x for x in by_emp[e['id']] if x['process'] == col['id']), None)
                if s:
                    st = auth_status(s['valid_until'])
                    r['cells'][col['key']] = {'level': s['level'], 'until': db.jsonable(s['valid_until']), 'status': st, 'id': s['id'], 'entity': 'skill',
                                              'cert': s.get('cert_name') or '', 'iatf': bool(s.get('iatf'))}
            x = r['cells'].get(col['key'])
            if x:
                r['n'] += 1
                r['expiring'] += x['status'] in ('expiring', 'expired')
        certs = [x for x in by_emp[e['id']] if x.get('valid_until')]
        r['until'] = db.jsonable(min((x['valid_until'] for x in certs), default=None))
        r['cert'] = _tr('、').join(sorted({x['cert_name'] for x in by_emp[e['id']] if x.get('cert_name')}))
        rows.append(r)
    return {'columns': cols, 'rows': rows, 'by': by}


@router.get('/api/mes/skills/matrix')
def skills_matrix(team: int = 0, by: str = 'process', user=Depends(perms.require('master.skill.read'))):
    with db.engine.connect() as c:
        return skill_matrix(c, team, by)


@router.get('/api/mes/skills/matrix.csv', response_class=PlainTextResponse)
def skills_matrix_csv(team: int = 0, by: str = 'process', audit: int = 0, user=Depends(perms.require('master.skill.read'))):
    """导出；audit=1 = 客户审核版（IATF 16949 7.2：每格写等级 + 有效期，末尾加证书和最近到期日）。"""
    with db.engine.connect() as c:
        m = skill_matrix(c, team, by)
    buf = io.StringIO()
    w = csv.writer(buf)
    head = [_tr('工号'), _tr('姓名'), _tr('所属班组')] + [x['label'] for x in m['columns']] + [_tr('技能数')]
    if audit:
        head += [_tr('证书 / 资质'), _tr('最近到期')]
    w.writerow(head)
    for r in m['rows']:
        cells = []
        for col in m['columns']:
            x = r['cells'].get(col['key'])
            cells.append('' if not x else (f"{LEVEL.get(x['level'], x['level'])} {x['until'] or ''}".strip() if audit else LEVEL.get(x['level'], x['level'])))
        line = [r['code'], r['name'], r['team']] + cells + [r['n']]
        if audit:
            line += [r['cert'], r['until'] or '']
        w.writerow(line)
    return PlainTextResponse('﻿' + buf.getvalue(), media_type='text/csv; charset=utf-8', headers={'Content-Disposition': 'attachment; filename=skill_matrix.csv'})


@router.get('/api/mes/skills/auth')
def auth_list(days: int = 30, user=Depends(perms.require('roster.station_auth.read'))):
    with db.engine.connect() as c:
        rows = db.rows(c, 'station_auth', order=TABLES['station_auth'].c.valid_until)
        attach_labels(c, 'station_auth', rows)
        for r in rows:
            if r['status'] != 'revoked':
                r['status'] = auth_status(r['valid_until'], days)
        sk = db.rows(c, 'skill')
        attach_labels(c, 'skill', sk)
        exp = [s for s in sk if s['valid_until'] and s['valid_until'] <= today() + timedelta(days=days)]
    return {'items': out(rows), 'skills_expiring': out(exp), 'counts': {k: sum(1 for r in rows if r['status'] == k) for k in ('valid', 'expiring', 'expired', 'revoked')}}


@router.post('/api/mes/skills/renew')
def renew_many(body: dict = Body(...), user=Depends(current_user)):
    """批量安排续证培训：{ids: [工作站授权 id], skills: [人员技能 id], date}。"""
    n = 0
    with db.engine.begin() as c:
        for ent, ids, perm in (('station_auth', body.get('ids') or [], 'roster.station_auth.renew'), ('skill', body.get('skills') or [], 'master.skill.renew')):
            if ids:
                perms.check(user, perm)
            for i in ids:
                r = db.get(c, ent, int(i))
                if r:
                    _renew(c, ent, r, body, user)
                    n += 1
    return {'ok': True, 'msg': _tr('已安排 {n} 人次续证培训', n=n)}

