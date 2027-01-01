"""人员：计件绩效（人员计件 / 班组计件 / 计件单价，推送薪资）、工时规则、我的绩效（工位终端）、换班交接。

计件口径：报工（人工 / 终端 / 扫码，带报工人）按人计；设备自动报工按当时在这台设备上上工的人、按在岗时长比例分摊（班组报工分摊）。
计件数量 = 合格 + 料废（缺陷的责任工序不是本工序 = 来料 / 上道造成，照样计件）；工废（本工序造成）不计件。
单价：工序 + 产品的单价优先，没有就用工序通用单价。工时规则里可设"只取已审核日报的天"。

接口：
  GET/PUT /api/mes/hour_rule   POST /api/mes/hour_rule/reset          工时规则（标准工时、加班倍率、补贴、计件口径）
  GET  /api/mes/perf?frm=&to=&by=person|team                           计件统计；/api/mes/perf.csv 导出明细
  POST /api/mes/perf/push {frm, to}                                    推送薪资（业务事件 mes.payroll → Webhook / 对接器）
  GET  /api/mes/me/perf?employee=&month=YYYY-MM                        我的绩效 + 排名（按产量 / 良率 / 出勤）
  POST /api/mes/handover/prefill {workstations, employee}              交接单预填：当班产量、不良、OEE、出勤、未完任务、未关安灯 / 不合格
  POST /api/mes/handover {…, items: [...], submit}                     新建交接单（可直接交班签名）
  POST /api/mes/handover/{id}/summary                                  遗留事项摘要（规则版 / 大模型润色）
"""
from ..i18n import _tr
import csv
import hashlib
import io
import json
from collections import defaultdict
from datetime import date, datetime, timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import PlainTextResponse

from .. import db, perms
from ..auth import current_user
from ..crud import action, attach_labels, out
from ..schema import TABLES
from .common import (ai_text, current_shift, deleted, dt_of, emit, employee_of, need, notify, notify_employee, now, polish_later, saved, setting_json, shift_window,
                     station_equipment, tick, to_date, today, who)

router = APIRouter()
P_RULE = perms.declare('roster.hour_rule.manage', '工时规则设置', '人员排班')
P_PUSH = perms.declare('roster.payroll.push', '推送计件薪资', '人员排班')
HOUR_RULE = {'std_hours': 8.0, 'week_hours': 40.0, 'ot_weekday': 1.5, 'ot_weekend': 2.0, 'ot_holiday': 3.0, 'ot_min_unit': 30, 'night_allowance': 0.0,
             'meal_allowance': 0.0, 'high_temp_allowance': 0.0, 'only_approved': False, 'count_material_scrap': True}
RULE_REMARK = '工时规则（生产执行：标准工时 / 加班 / 补贴 / 计件口径）'
HOUR_RULE_LABEL = {'std_hours': '标准工时（小时 / 天）', 'week_hours': '标准工时（小时 / 周）', 'ot_weekday': '工作日加班倍率', 'ot_weekend': '休息日加班倍率',
                   'ot_holiday': '法定节假日加班倍率', 'ot_min_unit': '加班最小计量单位（分钟）', 'night_allowance': '夜班补贴（元 / 班）',
                   'meal_allowance': '误餐补贴（元 / 班）', 'high_temp_allowance': '高温补贴（元 / 天）', 'only_approved': '只取已审核日报的天',
                   'count_material_scrap': '料废计件'}


def hour_rule(c) -> dict:
    return setting_json(c, 'mes_hour_rule', dict(HOUR_RULE))


@router.get('/api/mes/hour_rule')
def rule_get(user=Depends(current_user)):
    with db.engine.connect() as c:
        r = hour_rule(c)
    return {'rule': r, 'labels': {k: _tr(v) for k, v in HOUR_RULE_LABEL.items()}, 'defaults': HOUR_RULE}


@router.put('/api/mes/hour_rule')
def rule_put(body: dict = Body(...), user=Depends(perms.require(P_RULE))):
    r = dict(HOUR_RULE)
    with db.engine.begin() as c:
        cur = hour_rule(c)
        for k, v in HOUR_RULE.items():
            x = body.get(k, cur.get(k, v))
            if isinstance(v, bool):
                r[k] = bool(x)
            else:
                try:
                    r[k] = float(x)
                except (TypeError, ValueError):
                    raise HTTPException(400, _tr('{k} 要填数字', k=_tr(HOUR_RULE_LABEL[k])))
                if r[k] < 0:
                    raise HTTPException(400, _tr('{k} 不能小于 0', k=_tr(HOUR_RULE_LABEL[k])))
        need(0 < r['std_hours'] <= 24, _tr('标准工时要在 0–24 小时之间'))
        db.set_setting(c, 'mes_hour_rule', json.dumps(r), RULE_REMARK)
    return {'ok': True, 'rule': r}


@router.post('/api/mes/hour_rule/reset')
def rule_reset(user=Depends(perms.require(P_RULE))):
    with db.engine.begin() as c:
        db.set_setting(c, 'mes_hour_rule', json.dumps(HOUR_RULE), RULE_REMARK)
    return {'ok': True, 'rule': HOUR_RULE}


# ───────────────────────── 计件 ─────────────────────────
def _price(rates, process, product):
    for r in rates:
        if r['process'] == process and r['product'] == product:
            return r['price']
    for r in rates:
        if r['process'] == process and not r['product']:
            return r['price']
    return 0.0


def piece_lines(c, d0: date, d1: date) -> list[dict]:
    """计件明细：每条报工落到人（自动报工按在岗时长分摊）。"""
    rule = hour_rule(c)
    rt, at = TABLES['report'], TABLES['attendance']
    a, b = dt_of(d0), dt_of(d1) + timedelta(days=1)
    reps = db.rows(c, 'report', rt.c.start >= a, rt.c.start < b)
    rates = [r for r in db.rows(c, 'piece_rate', status='on') if not r['effective'] or r['effective'] <= d1]
    rates.sort(key=lambda r: r['effective'] or date(2000, 1, 1), reverse=True)
    defects = {d['id']: d for d in db.rows(c, 'defect_code')}
    wos = {w['id']: w for w in db.rows(c, 'work_order', TABLES['work_order'].c.id.in_({r['work_order'] for r in reps if r['work_order']} or {-1}))}
    att = db.rows(c, 'attendance', at.c.clock_on < b, sa.or_(at.c.clock_off.is_(None), at.c.clock_off > a))
    eq_code = {e['id']: e['code'] for e in db.rows(c, 'equipment')}
    ws_eq = {w['code']: w['equipment'] for w in db.rows(c, 'workstation')}
    approved = None
    if rule.get('only_approved'):
        approved = {(r['employee'], r['day']) for r in db.rows(c, 'worker_daily', status='approved')}
    out_ = []
    for r in reps:
        good, ng = r['qty_good'] or 0, r['qty_ng'] or 0
        d = defects.get(r['defect'])
        mat_scrap = ng if (d and d['process'] and r['process'] and d['process'] != r['process']) else 0
        work_scrap = ng - mat_scrap
        pieces = good + (mat_scrap if rule.get('count_material_scrap', True) else 0)
        product = (wos.get(r['work_order']) or {}).get('product')
        price = _price(rates, r['process'], product)
        shares = []
        if r['employee']:
            shares = [(r['employee'], 1.0)]
        elif r['equipment']:
            s0, e0 = r['start'], r['end'] or r['start']
            on = []
            for x in att:
                codes = {y.strip() for y in (x['workstations'] or '').split(',')}
                if eq_code.get(r['equipment']) in codes or any(ws_eq.get(cd) == r['equipment'] for cd in codes):
                    ov = (min(e0, x['clock_off'] or e0) - max(s0, x['clock_on'])).total_seconds()
                    if ov > 0 or s0 == e0 and x['clock_on'] <= s0 and (x['clock_off'] is None or x['clock_off'] >= s0):
                        on.append((x['employee'], max(ov, 1)))
            tot = sum(v for _, v in on)
            shares = [(e, v / tot) for e, v in on] if tot else []
        for emp, k in shares:
            day = r['start'].date()
            if approved is not None and (emp, day) not in approved:
                continue
            out_.append({'employee': emp, 'day': day, 'report': r['id'], 'code': r['code'], 'work_order': r['work_order'], 'process': r['process'],
                         'good': good * k, 'mat_scrap': mat_scrap * k, 'work_scrap': work_scrap * k, 'pieces': pieces * k, 'price': price,
                         'amount': pieces * k * price, 'team_share': not r['employee']})
    return out_


def perf(c, d0, d1, by='person'):
    lines = piece_lines(c, d0, d1)
    emps = {e['id']: e for e in db.rows(c, 'employee')}
    teams = {t['id']: t for t in db.rows(c, 'team')}
    at = TABLES['attendance']
    hours = defaultdict(float)
    for x in db.rows(c, 'attendance', at.c.clock_on >= dt_of(d0), at.c.clock_on < dt_of(d1) + timedelta(days=1)):
        hours[x['employee']] += x['hours'] or 0
    agg = defaultdict(lambda: {'reports': set(), 'good': 0.0, 'mat_scrap': 0.0, 'work_scrap': 0.0, 'pieces': 0.0, 'amount': 0.0})
    for ln in lines:
        a = agg[ln['employee']]
        a['reports'].add(ln['report'])
        for k in ('good', 'mat_scrap', 'work_scrap', 'pieces', 'amount'):
            a[k] += ln[k]
    rows = []
    for eid, a in agg.items():
        e = emps.get(eid) or {}
        tot = a['good'] + a['mat_scrap'] + a['work_scrap']
        rows.append({'employee': eid, 'name': e.get('name'), 'code': e.get('code'), 'team': (teams.get(e.get('team')) or {}).get('name') or '', 'team_id': e.get('team'),
                     'reports': len(a['reports']), 'good': round(a['good']), 'mat_scrap': round(a['mat_scrap']), 'work_scrap': round(a['work_scrap']),
                     'pieces': round(a['pieces']), 'yield': round(a['good'] / tot * 100, 1) if tot else None, 'amount': round(a['amount'], 2),
                     'hours': round(hours.get(eid, 0), 1)})
    rows.sort(key=lambda r: -r['amount'])
    for i, r in enumerate(rows, 1):
        r['rank'] = i
    if by == 'team':
        t = defaultdict(lambda: {'people': 0, 'reports': 0, 'pieces': 0, 'work_scrap': 0, 'good': 0, 'tot': 0, 'amount': 0.0, 'hours': 0.0})
        for r in rows:
            x = t[r['team'] or '—']
            x['people'] += 1
            x['reports'] += r['reports']
            x['pieces'] += r['pieces']
            x['work_scrap'] += r['work_scrap']
            x['good'] += r['good']
            x['tot'] += r['good'] + r['mat_scrap'] + r['work_scrap']
            x['amount'] += r['amount']
            x['hours'] += r['hours']
        return [{'team': k, 'people': v['people'], 'reports': v['reports'], 'pieces': v['pieces'], 'work_scrap': v['work_scrap'],
                 'yield': round(v['good'] / v['tot'] * 100, 1) if v['tot'] else None, 'amount': round(v['amount'], 2),
                 'per_capita': round(v['amount'] / v['people'], 2) if v['people'] else None, 'hours': round(v['hours'], 1)} for k, v in sorted(t.items())]
    return rows


def _range(frm, to):
    d1 = to_date(to) or today()
    d0 = to_date(frm) or d1.replace(day=1)
    return d0, d1


@router.get('/api/mes/perf')
def perf_api(frm: str = '', to: str = '', by: str = 'person', user=Depends(perms.require('roster.piece_rate.read'))):
    d0, d1 = _range(frm, to)
    with db.engine.connect() as c:
        return {'from': d0.isoformat(), 'to': d1.isoformat(), 'by': by, 'rows': perf(c, d0, d1, by)}


@router.get('/api/mes/perf.csv', response_class=PlainTextResponse)
def perf_csv(frm: str = '', to: str = '', user=Depends(perms.require('roster.piece_rate.read'))):
    d0, d1 = _range(frm, to)
    with db.engine.connect() as c:
        lines = piece_lines(c, d0, d1)
        emps = {e['id']: e for e in db.rows(c, 'employee')}
        procs = {p['id']: p['name'] for p in db.rows(c, 'process')}
        wos = {w['id']: w['code'] for w in db.rows(c, 'work_order')}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([_tr('日期'), _tr('工号'), _tr('姓名'), _tr('报工单'), _tr('工单'), _tr('工序'), _tr('合格'), _tr('料废（计件）'), _tr('工废（不计件）'),
                _tr('计件数量'), _tr('单价'), _tr('计件金额'), _tr('班组报工分摊')])
    for ln in sorted(lines, key=lambda x: (x['day'], x['employee'])):
        e = emps.get(ln['employee']) or {}
        w.writerow([ln['day'].isoformat(), e.get('code'), e.get('name'), ln['code'], wos.get(ln['work_order'], ''), procs.get(ln['process'], ''), round(ln['good'], 2),
                    round(ln['mat_scrap'], 2), round(ln['work_scrap'], 2), round(ln['pieces'], 2), ln['price'], round(ln['amount'], 2), _tr('是') if ln['team_share'] else ''])
    return PlainTextResponse('﻿' + buf.getvalue(), media_type='text/csv; charset=utf-8', headers={'Content-Disposition': 'attachment; filename=piece_detail.csv'})


@router.post('/api/mes/perf/push')
def perf_push(body: dict = Body(default={}), user=Depends(perms.require(P_PUSH))):
    d0, d1 = _range(body.get('frm'), body.get('to'))
    with db.engine.begin() as c:
        rows = perf(c, d0, d1)
        payload = {'from': d0.isoformat(), 'to': d1.isoformat(), 'rows': [{k: r[k] for k in ('code', 'name', 'team', 'pieces', 'amount', 'hours', 'yield')} for r in rows]}
        eid = emit(c, 'mes.payroll', 'piece_pay', f'{d0}~{d1}', payload, key=f'mes.payroll:{d0}:{d1}:{now().isoformat()}')
        notify(c, _tr('计件薪资 {a} ~ {b} 已推送', a=d0, b=d1), _tr('{n} 人，合计 {m}', n=len(rows), m=round(sum(r['amount'] for r in rows), 2)), role='manager',
               source=_tr('人员绩效'))
    return {'ok': True, 'event': eid, 'rows': len(rows),
            'msg': _tr('已推送 {n} 人的计件数据', n=len(rows)) if eid else _tr('没有配置薪资系统的接收方（Webhook / 对接器），已生成计件明细，可导出')}


@router.get('/api/mes/me/perf')
def my_perf(employee: int = 0, month: str = '', metric: str = 'qty', user=Depends(current_user)):
    """我的绩效：本月产量、良率、工时、安灯次数；本车间（同班组类别 / 同车间）排名。"""
    with db.engine.connect() as c:
        eid = employee or user.get('employee')
        e = db.get(c, 'employee', eid) if eid else None
        need(e, _tr('当前账号没有关联员工'))
        m = month or today().strftime('%Y-%m')
        y, mm = int(m[:4]), int(m[5:7])
        d0 = date(y, mm, 1)
        d1 = (date(y + (mm == 12), mm % 12 + 1, 1) - timedelta(days=1))
        rows = perf(c, d0, min(d1, today()))
        peers = {x['id'] for x in db.rows(c, 'employee', team=e['team'])} if e['team'] else {e['id']}
        team = db.get(c, 'team', e['team']) if e['team'] else None
        if team and team.get('category'):
            peers |= {x['id'] for t in db.rows(c, 'team', category=team['category']) for x in db.rows(c, 'employee', team=t['id'])}
        at = TABLES['attendance']
        att = defaultdict(float)
        days = defaultdict(set)
        for x in db.rows(c, 'attendance', at.c.clock_on >= dt_of(d0), at.c.clock_on < dt_of(d1) + timedelta(days=1)):
            att[x['employee']] += x['hours'] or 0
            days[x['employee']].add(x['clock_on'].date())
        an = TABLES['andon']
        andons = c.execute(sa.select(sa.func.count()).select_from(an).where((an.c.raised_by == e['name']) & (an.c.raised_at >= dt_of(d0)))).scalar() or 0
    mine = next((r for r in rows if r['employee'] == e['id']), None)
    board = [{'employee': r['employee'], 'name': r['name'], 'pieces': r['pieces'], 'yield': r['yield'], 'days': len(days.get(r['employee'], ())),
              'me': r['employee'] == e['id']} for r in rows if r['employee'] in peers]
    key = {'qty': lambda r: -r['pieces'], 'yield': lambda r: -(r['yield'] or 0), 'attendance': lambda r: -r['days']}.get(metric, lambda r: -r['pieces'])
    board.sort(key=key)
    for i, r in enumerate(board, 1):
        r['rank'] = i
    return {'employee': {'id': e['id'], 'code': e['code'], 'name': e['name'], 'post': e['post']}, 'month': m,
            'qty': mine['pieces'] if mine else 0, 'yield': mine['yield'] if mine else None, 'hours': round(att.get(e['id'], 0), 1), 'days': len(days.get(e['id'], ())),
            'amount': mine['amount'] if mine else 0, 'andons': andons, 'ranking': board[:20], 'metric': metric}


# ───────────────────────── 换班交接 ─────────────────────────
def handover_facts(c, codes, emp=None):
    """当班数据：本班次时段内这些工位设备的报工、OEE、上工人数、未完任务、未关闭的安灯 / 不合格品。"""
    from ..services.equipment import oee_of
    t = now()
    s = current_shift(c, t)
    day = t.date()
    if s and (s['end'] or '') < (s['start'] or '') and t.strftime('%H:%M') < (s['end'] or '00:00'):
        day = day - timedelta(days=1)
    a, b = shift_window(c, day, s['id']) if s else (dt_of(day), dt_of(day) + timedelta(days=1))
    eqs = station_equipment(c, codes)
    ids = [e['id'] for e in eqs] or [-1]
    rt = TABLES['report']
    good, ng = c.execute(sa.select(sa.func.coalesce(sa.func.sum(rt.c.qty_good), 0), sa.func.coalesce(sa.func.sum(rt.c.qty_ng), 0))
                         .where(rt.c.equipment.in_(ids) & (rt.c.start >= a) & (rt.c.start < b))).first()
    oees = [o['OEE'] for o in (oee_of(c, e, a, min(b, t)) for e in eqs) if o and o.get('OEE') is not None]
    at = TABLES['attendance']
    codes_set = {x.strip() for x in str(codes or '').split(',') if x.strip()} | {e['code'] for e in eqs}
    att = [x for x in db.rows(c, 'attendance', at.c.clock_on < b, sa.or_(at.c.clock_off.is_(None), at.c.clock_off > a))
           if codes_set & {y.strip() for y in (x['workstations'] or '').split(',')}]
    ot, wt = TABLES['wo_op'], TABLES['work_order']
    groups = set()
    for code in codes_set:
        w = db.get(c, 'workstation', code=code)
        if w:
            groups.add(w['group'] or w['code'])
    ops = [dict(r) for r in c.execute(sa.select(ot, wt.c.code.label('wo_code')).join(wt, wt.c.id == ot.c.work_order).where(
        ot.c.station_group.in_(groups or {'-'}) & ot.c.status.in_(('running', 'ready')) & wt.c.status.in_(('released', 'in_progress')))).mappings()]
    an, nt = TABLES['andon'], TABLES['ncr']
    andons = db.rows(c, 'andon', an.c.status != 'closed', sa.or_(an.c.equipment.in_(ids), an.c.station.in_(codes_set)))
    ncrs = db.rows(c, 'ncr', nt.c.status != 'closed', nt.c.station.in_(codes_set))
    items = []
    for o in ops:
        rem = (o['qty_plan'] or 0) - (o['qty_good'] or 0)
        if rem > 0:
            items.append({'kind': 'task', 'content': _tr('派工任务 {wo}-{seq} 剩余 {n} 件', wo=o['wo_code'], seq=o['seq'], n=rem)})
    for x in andons:
        items.append({'kind': x['atype'] if x['atype'] in ('equipment', 'quality', 'material', 'safety') else 'other',
                      'content': _tr('安灯 {code} 未关闭：{d}', code=x['code'], d=x['description'])})
    for x in ncrs:
        items.append({'kind': 'quality', 'content': _tr('不合格品 {code} 待处置', code=x['code'])})
    tot = int(good) + int(ng)
    return {'day': day.isoformat(), 'shift': s['id'] if s else None, 'shift_name': s['name'] if s else '', 'window': [db.jsonable(a), db.jsonable(b)],
            'qty_good': int(good), 'qty_ng': int(ng), 'yield_pct': round(int(good) / tot * 100, 1) if tot else None,
            'oee': round(sum(oees) / len(oees) * 100, 1) if oees else None, 'attendance': _tr('{n} 人', n=len({x['employee'] for x in att})),
            'workstations': ','.join(sorted(codes_set)), 'items': items, 'from_emp': emp['id'] if emp else None}


@router.post('/api/mes/handover/prefill')
def handover_prefill(body: dict = Body(...), user=Depends(current_user)):
    with db.engine.connect() as c:
        emp = employee_of(c, body.get('employee') or user.get('employee'))
        return handover_facts(c, body.get('workstations') or '', emp)


def _sign(user, rid, what):
    t = now()
    h = hashlib.sha256(f"{who(user)}|{rid}|{what}|{t}".encode()).hexdigest()[:16]
    return f"{who(user)} {t.strftime('%Y-%m-%d %H:%M')} #{h}"


@router.post('/api/mes/handover')
def handover_create(body: dict = Body(...), user=Depends(perms.require('roster.shift_handover.create'))):
    with db.engine.begin() as c:
        emp = employee_of(c, body.get('from_emp') or user.get('employee'))
        to = employee_of(c, body.get('to_emp')) if body.get('to_emp') else None
        f = handover_facts(c, body.get('workstations') or '', emp) if body.get('prefill', True) else {}
        vals = {k: body.get(k, f.get(k)) for k in ('workstations', 'qty_good', 'qty_ng', 'yield_pct', 'oee', 'attendance')}
        vals.update({'day': to_date(body.get('day') or f.get('day')) or today(), 'shift': body.get('shift') or f.get('shift'), 'from_emp': emp['id'] if emp else None,
                     'to_emp': to['id'] if to else None, 'status': 'draft', 'items': body.get('note') or ''})
        rid = db.insert(c, 'shift_handover', vals, raw=True)
        items = body.get('items') if body.get('items') is not None else f.get('items', [])
        for it in items:
            if (it.get('content') or '').strip():
                db.insert(c, 'handover_item', {'handover': rid, 'workstation': vals['workstations'], 'kind': it.get('kind') or 'other', 'content': it['content'][:190],
                                               'raised_by': emp['id'] if emp else None, 'raised_at': now(), 'owner': to['id'] if to else None,
                                               'due': it.get('due'), 'status': 'open'}, raw=True)
        _refresh_items(c, rid)
        if body.get('submit'):
            _submit(c, db.get(c, 'shift_handover', rid), user, body.get('summary'))
        r = db.get(c, 'shift_handover', rid)
    return {'ok': True, 'id': rid, 'code': r['code'], 'status': r['status']}


def _refresh_items(c, rid):
    it = db.rows(c, 'handover_item', handover=rid)
    opened = [x for x in it if x['status'] != 'done']
    db.update(c, 'shift_handover', rid, {'open_items': len(opened)}, raw=True)
    return opened


def _summary(c, h) -> tuple[str, dict, str]:
    """交接摘要：给模型的要求、事实、规则版文字。"""
    it = db.rows(c, 'handover_item', handover=h['id'])
    from ..schema_mes_ext import ENTITIES_MES
    kinds = next(e for e in ENTITIES_MES if e.name == 'handover_item').fields[2].enum
    groups = defaultdict(list)
    for x in it:
        if x['status'] != 'done':
            groups[x['kind']].append(x['content'])
    parts = [_tr('合格 {g}，不良 {n}，良率 {y}%', g=h['qty_good'] or 0, n=h['qty_ng'] or 0, y=h['yield_pct'] if h['yield_pct'] is not None else '—')]
    for k, v in groups.items():
        parts.append(_tr('{k} {n} 项：{t}', k=_tr(kinds.get(k, k)), n=len(v), t=_tr('；').join(v[:3])))
    if not groups:
        parts.append(_tr('无遗留事项'))
    rule = _tr('。').join(parts)
    return _tr('你是车间班长。把换班交接的遗留事项归纳成 2–3 句交接摘要，先说最要紧的。'), {'handover': h['code'], 'items': {k: v for k, v in groups.items()}}, rule


def _submit(c, h, user, summary=None):
    need(h['status'] == 'draft', _tr('交接单已经提交过'))
    head, facts, rule = _summary(c, h)
    text = summary or rule                                # 触摸屏已经写好摘要的照用
    if not summary:
        polish_later(c, 'shift_handover', h['id'], 'summary', head, facts, rule)
    db.update(c, 'shift_handover', h['id'], {'status': 'handed', 'handed_at': now(), 'from_sign': _sign(user, h['id'], 'from'), 'summary': text}, raw=True)
    if h['to_emp']:
        notify_employee(c, h['to_emp'], _tr('请确认接班：{code}', code=h['code']), text, link=f"/e/shift_handover?id={h['id']}", source=_tr('换班交接'))
    else:
        notify(c, _tr('换班交接 {code} 待接班', code=h['code']), text, role='leader', link=f"/e/shift_handover?id={h['id']}", source=_tr('换班交接'))


@action('shift_handover', 'submit')
def _ho_submit(c, h, body, user):
    _submit(c, h, user)
    return {'msg': _tr('已提交并锁定，等待接班签名')}


@action('shift_handover', 'confirm')
def _ho_confirm(c, h, body, user):
    need(h['status'] == 'handed', _tr('交接单还没有交班签名'))
    opened = _refresh_items(c, h['id'])
    if not h['to_emp'] and user.get('employee'):
        db.update(c, 'shift_handover', h['id'], {'to_emp': user['employee']}, raw=True)
    for x in opened:
        if not x['owner'] and (h['to_emp'] or user.get('employee')):
            db.update(c, 'handover_item', x['id'], {'owner': h['to_emp'] or user.get('employee')}, raw=True)
    db.update(c, 'shift_handover', h['id'], {'status': 'pending' if opened else 'done', 'received_at': now(), 'to_sign': _sign(user, h['id'], 'to')}, raw=True)
    return {'msg': _tr('已确认接班') + (_tr('，有 {n} 项遗留待处理', n=len(opened)) if opened else '')}


@action('shift_handover', 'to_qms')
def _ho_qms(c, h, body, user):
    """转 QMS 跟踪：质量类遗留事项建不合格品（NCR）。"""
    q = [x for x in db.rows(c, 'handover_item', handover=h['id'], kind='quality') if x['status'] != 'done']
    desc = body.get('note') or _tr('；').join(x['content'] for x in q) or (h['items'] or '')
    need(desc, _tr('没有质量类遗留事项，请写问题描述'))
    rid = db.insert(c, 'ncr', {'station': (h['workstations'] or '').split(',')[0], 'found_at': now(), 'found_by': who(user), 'qty': 1, 'source': 'manual',
                               'root_cause': _tr('换班交接 {code}：{d}', code=h['code'], d=desc)[:1000], 'status': 'open', 'disposition': 'pending'})
    db.update(c, 'shift_handover', h['id'], {'ncr': rid}, raw=True)
    n = db.get(c, 'ncr', rid)
    return {'msg': _tr('已转 QMS 跟踪：不合格品 {code}', code=n['code']), 'id': rid}


@action('shift_handover', 'close')
def _ho_close(c, h, body, user):
    db.update(c, 'shift_handover', h['id'], {'status': 'closed'}, raw=True)
    return {'msg': _tr('已关闭')}


@action('handover_item', 'start')
def _hi_start(c, r, body, user):
    db.update(c, 'handover_item', r['id'], {'status': 'doing', 'owner': r['owner'] or user.get('employee')}, raw=True)
    return {'msg': _tr('已开始处理')}


@action('handover_item', 'done')
def _hi_done(c, r, body, user):
    db.update(c, 'handover_item', r['id'], {'status': 'done', 'note': body.get('note') or r['note']}, raw=True)
    opened = _refresh_items(c, r['handover'])
    h = db.get(c, 'shift_handover', r['handover'])
    if h['status'] == 'pending' and not opened:
        db.update(c, 'shift_handover', h['id'], {'status': 'done'}, raw=True)
    return {'msg': _tr('已处理')}


@saved('handover_item')
def _hi_saved(c, rid, user, op):
    r = db.get(c, 'handover_item', rid)
    _refresh_items(c, r['handover'])


@deleted('handover_item')
def _hi_deleted(c, row):
    _refresh_items(c, row['handover'])


@router.post('/api/mes/handover/{hid}/summary')
def handover_summary(hid: int, user=Depends(perms.require('roster.shift_handover.read'))):
    with db.engine.connect() as c:
        h = db.get(c, 'shift_handover', hid)
        need(h, _tr('交接单不存在'), 404)
        head, facts, rule = _summary(c, h)
    text, by = ai_text(head, facts, rule)                 # 等模型的时候不占着数据库
    with db.engine.begin() as c:
        db.update(c, 'shift_handover', hid, {'summary': text}, raw=True)
    return {'summary': text, 'by': by}


@tick(300, 'handover_missed')
def detect_missed():
    """漏交接：刚结束的班次里有人上过工的工位，没有交接单 → 记一张"漏交接"并通知班长。"""
    t = now()
    with db.engine.begin() as c:
        at, ht = TABLES['attendance'], TABLES['shift_handover']
        for s in db.rows(c, 'shift'):
            for d in (t.date(), t.date() - timedelta(days=1)):
                a, b = shift_window(c, d, s['id'])
                if not (b <= t < b + timedelta(hours=2)):
                    continue
                stations = set()
                for x in db.rows(c, 'attendance', at.c.clock_on < b, at.c.clock_on >= a - timedelta(hours=1)):
                    stations |= {y.strip() for y in (x['workstations'] or '').split(',') if y.strip()}
                if not stations:
                    continue
                done = set()
                for h in db.rows(c, 'shift_handover', ht.c.day == d, ht.c.shift == s['id']):
                    done |= {y.strip() for y in (h['workstations'] or '').split(',')}
                miss = sorted(stations - done)
                if miss:
                    rid = db.insert(c, 'shift_handover', {'workstations': ','.join(miss)[:190], 'day': d, 'shift': s['id'], 'status': 'missed',
                                                          'items': _tr('班次结束 2 小时内没有交接单')}, raw=True)
                    notify(c, _tr('漏交接：{s} {d} {w}', s=s['name'], d=d.isoformat(), w=','.join(miss)[:80]), '', role='leader', level='warn',
                           link=f'/e/shift_handover?id={rid}', source=_tr('换班交接'))
