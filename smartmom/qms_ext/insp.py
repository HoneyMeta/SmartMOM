"""检验：检验业务组自动分派、领检、检验计划（定时 / 定时+条件 / 事件触发 → 检验任务）、测量触发规则（生产事件自动建检验任务 / 首检 / 通知，
今日触发与成功率）、检验标准档案的统计列（检测项数、检验条目数、抽样方案引用数）、检验类型停用。"""
from ..i18n import _tr
from datetime import datetime, timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..db import clock
from ..schema import TABLES
from ..schema_qms_ext import MT_EVENTS
from . import common as K

PRIO_H = {'urgent': 1, 'high': 2, 'normal': 4, 'low': 8}
ACT_T = {'insp': '建检验任务', 'fai': '发起首检', 'notify': '只通知'}


# ───────────────────────── 业务组 / 分派 ─────────────────────────
def group_for(c, itype):
    for g in db.rows(c, 'insp_group', status='active', order=TABLES['insp_group'].c.code):
        scope = [x.strip().upper() for x in (g.get('scope') or '').replace(chr(0xff0c), ',').split(',') if x.strip()]
        if (itype or '').upper() in scope or (not scope and g.get('gtype') == itype):
            return g
    return None


def _loads(c, emps):
    rt = TABLES['insp_record']
    q = sa.select(rt.c.inspector, sa.func.count()).where(rt.c.inspector.in_(emps or [-1]) & (rt.c.result == 'pending')).group_by(rt.c.inspector)
    return {r[0]: r[1] for r in c.execute(q)}


def refresh_group(c, gid):
    ms = db.rows(c, 'insp_group_member', group=gid)
    loads = _loads(c, [m['employee'] for m in ms])
    for m in ms:
        if (m.get('load') or 0) != loads.get(m['employee'], 0):
            db.update(c, 'insp_group_member', m['id'], {'load': loads.get(m['employee'], 0)}, raw=True)
    db.update(c, 'insp_group', gid, {'n_members': sum(1 for m in ms if m.get('active') is not False)}, raw=True)


def assign_record(c, rec_id, group_id=None, force=False):
    rec = db.get(c, 'insp_record', rec_id)
    if not rec or rec.get('result') != 'pending' or (rec.get('inspector') and not force):
        return None
    g = db.get(c, 'insp_group', group_id) if group_id else group_for(c, rec.get('itype'))
    vals = {}
    if not rec.get('task'):
        vals['task'] = 'todo'
    if not rec.get('sla_due'):
        vals['sla_due'] = (rec.get('time') or clock.now()) + timedelta(hours=PRIO_H.get(rec.get('priority') or 'normal', 4))
    who = None
    if g:
        vals['group'] = g['id']
        ms = [m for m in db.rows(c, 'insp_group_member', group=g['id']) if m.get('active') is not False]
        rule = g.get('rule') or 'least'
        if rule == 'leader' or (not ms and rule != 'none'):
            who = g.get('leader')
        elif rule == 'round' and ms:
            i = (g.get('cursor') or 0) % len(ms)
            who = ms[i]['employee']
            db.update(c, 'insp_group', g['id'], {'cursor': i + 1}, raw=True)
        elif rule == 'least' and ms:
            loads = _loads(c, [m['employee'] for m in ms])
            who = min(ms, key=lambda m: (loads.get(m['employee'], 0), m['id']))['employee']
    if who:
        vals['inspector'] = who
    if vals:
        db.update(c, 'insp_record', rec_id, vals, raw=True)
    if g:
        refresh_group(c, g['id'])
    return who


@K.on_save('insp_record')
def _rec_saved(c, rid, user, op):
    if op == 'create':
        assign_record(c, rid)
    rec = db.get(c, 'insp_record', rid)
    if rec and rec.get('result') in ('OK', 'NG') and rec.get('task') in ('todo', 'claimed'):
        db.update(c, 'insp_record', rid, {'task': 'done'}, raw=True)


def _grp_refresh(entity):
    def fn(c, rid, user, op):
        if entity == 'insp_group':
            refresh_group(c, rid)
        else:
            m = db.get(c, 'insp_group_member', rid)
            if m:
                refresh_group(c, m['group'])
    return fn


K.ON_SAVE.setdefault('insp_group', []).append(_grp_refresh('insp_group'))
K.ON_SAVE.setdefault('insp_group_member', []).append(_grp_refresh('insp_group_member'))


@action('insp_record', 'claim')
def _claim(c, rec, body, user):
    if rec.get('result') != 'pending':
        raise HTTPException(409, _tr('这张检验单已判定'))
    emp = (user or {}).get('employee')
    if not emp:
        raise HTTPException(400, _tr('你的账号没有关联员工，不能领检'))
    if rec.get('inspector') and rec['inspector'] != emp and rec.get('task') == 'claimed':
        raise HTTPException(409, _tr('已被别人领检'))
    db.update(c, 'insp_record', rec['id'], {'inspector': emp, 'task': 'claimed'}, raw=True)
    if rec.get('group'):
        refresh_group(c, rec['group'])
    return {'msg': _tr('已领检')}


def claim_by_code(c, code, user):
    rec = db.get(c, 'insp_record', code=code.strip())
    if not rec:
        raise HTTPException(404, _tr('没有检验单 {code}', code=code))
    return {**_claim(c, rec, {}, user), 'id': rec['id']}


# ───────────────────────── 检验计划 ─────────────────────────
def _label(c, ent, rid):
    r = db.get(c, ent, rid) if rid else None
    return f"{r['code']} {r.get('name') or ''}".strip() if r else ''


@K.on_save('insp_plan')
def _plan_saved(c, rid, user, op):
    p = db.get(c, 'insp_plan', rid)
    cov = ' / '.join(x for x in (_label(c, 'line', p.get('line')), _label(c, 'process', p.get('process')), _label(c, 'material', p.get('material'))) if x) or _tr('模板适用范围')
    vals = {'coverage': cov}
    if p.get('trigger') in ('timed', 'timed_cond') and p.get('status') == 'active':
        base = p.get('last_run') or clock.now()
        vals['next_run'] = base + timedelta(hours=float(p.get('every_h') or 2)) if p.get('last_run') else clock.now()
    elif p.get('trigger') == 'event':
        vals['next_run'] = None
    db.update(c, 'insp_plan', rid, vals, raw=True)


def _cond_ok(c, p):
    cond = (p.get('condition') or '').strip().lower()
    if p.get('trigger') != 'timed_cond' or not cond:
        return True
    if cond == 'running':
        wt = TABLES['work_order']
        q = sa.select(wt.c.id).where(wt.c.status == 'in_progress')
        if p.get('material'):
            q = q.where(wt.c.product == p['material'])
        return c.execute(q.limit(1)).first() is not None
    return True


def run_plan(c, p, source_doc=None, work_order=None) -> int:
    tpl = db.get(c, 'insp_template', p['template'])
    if not tpl:
        raise HTTPException(400, _tr('检验计划没有关联方案'))
    now = clock.now()
    ln = db.get(c, 'line', p['line']) if p.get('line') else None
    rid = db.insert(c, 'insp_record', {'template': tpl['id'], 'itype': tpl.get('itype') or 'IPQC', 'work_order': work_order, 'station': (ln or {}).get('code'),
                                       'qty_sample': 1, 'qty_ng': 0, 'result': 'pending', 'time': now, 'source': 'manual', 'plan': p['id'],
                                       'source_doc': source_doc or p['code'], 'priority': p.get('priority') or 'normal', 'sla_due': now + timedelta(hours=float(p.get('sla_h') or 4)),
                                       'task': 'todo', 'remark': _tr('检验计划 {code}', code=p['code'])}, raw=True)
    if p.get('dispatch') == 'fixed' and p.get('inspector'):
        db.update(c, 'insp_record', rid, {'inspector': p['inspector']}, raw=True)
    elif p.get('dispatch') == 'group':
        assign_record(c, rid, p.get('group'))
    vals = {'last_run': now, 'runs': (p.get('runs') or 0) + 1}
    if p.get('trigger') in ('timed', 'timed_cond'):
        vals['next_run'] = now + timedelta(hours=float(p.get('every_h') or 2))
    db.update(c, 'insp_plan', p['id'], vals, raw=True)
    return rid


def due_plans(c) -> int:
    pt = TABLES['insp_plan']
    n = 0
    for p in db.rows(c, 'insp_plan', pt.c.status == 'active', pt.c.trigger.in_(('timed', 'timed_cond')), pt.c.next_run <= clock.now()):
        if _cond_ok(c, p):
            run_plan(c, p)
            n += 1
        else:
            db.update(c, 'insp_plan', p['id'], {'next_run': clock.now() + timedelta(hours=float(p.get('every_h') or 2))}, raw=True)
    return n


def event_plans(c, event, source_doc=None, material=None, work_order=None) -> list:
    pt = TABLES['insp_plan']
    out = []
    for p in db.rows(c, 'insp_plan', pt.c.status == 'active', pt.c.trigger == 'event', pt.c.event == event):
        if p.get('material') and material and p['material'] != material:
            continue
        out.append(run_plan(c, p, source_doc, work_order))
    return out


@action('insp_plan', 'run_now')
def _plan_run(c, p, body, user):
    rid = run_plan(c, p)
    return {'msg': _tr('已生成检验任务 {code}', code=db.get(c, 'insp_record', rid)['code']), 'id': rid}


@action('insp_plan', 'pause')
def _plan_pause(c, p, body, user):
    db.update(c, 'insp_plan', p['id'], {'status': 'paused', 'next_run': None}, raw=True)
    return {'msg': _tr('已暂停')}


@action('insp_plan', 'resume')
def _plan_resume(c, p, body, user):
    db.update(c, 'insp_plan', p['id'], {'status': 'active', 'next_run': clock.now() if p.get('trigger') != 'event' else None}, raw=True)
    return {'msg': _tr('已恢复')}


K.states('insp_plan', run_now=['active', 'paused'], pause=['active'], resume=['paused'])


# ───────────────────────── 测量触发规则 ─────────────────────────
SRC = {'wo_release': 'mes', 'changeover': 'mes', 'tool_change': 'equipment', 'repair_done': 'equipment', 'alarm': 'equipment', 'every_n': 'mes',
       'shift_start': 'mes', 'ncr_open': 'qms'}
SRC_T = {'mes': 'MES 生产', 'equipment': '设备', 'qms': 'QMS'}


@K.on_save('measure_trigger')
def _mt_saved(c, rid, user, op):
    r = db.get(c, 'measure_trigger', rid)
    if r['event'] == 'every_n' and not r.get('every_n'):
        raise HTTPException(400, _tr('触发事件是"每 N 件"时请填 N'))
    if r.get('action') == 'insp' and not r.get('template'):
        raise HTTPException(400, _tr('执行动作是"建检验任务"时请选检验模板'))
    scope = ' / '.join(x for x in (_label(c, 'process', r.get('process')), _label(c, 'equipment', r.get('equipment')), _label(c, 'material', r.get('material'))) if x) or _tr('全部')
    db.update(c, 'measure_trigger', rid, {'src': _tr(SRC_T[SRC.get(r['event'], 'mes')]), 'scope_text': scope}, raw=True)


def _rules(c, event, equipment=None, process=None, material=None):
    out = []
    for r in db.rows(c, 'measure_trigger', event=event, status='active'):
        if r.get('equipment') and equipment and r['equipment'] != equipment:
            continue
        if r.get('equipment') and not equipment:
            continue
        if r.get('process') and process and r['process'] != process:
            continue
        if r.get('material') and material and r['material'] != material:
            continue
        out.append(r)
    return out


def _open_wo(c, equipment=None, material=None):
    wt = TABLES['work_order']
    q = sa.select(wt).where(wt.c.status.in_(('in_progress', 'released')))
    if material:
        q = q.where(wt.c.product == material)
    r = c.execute(q.order_by(wt.c.status.desc(), wt.c.id.desc()).limit(1)).mappings().first()
    return dict(r) if r else None


def _do(c, r, event, ref, equipment, process, material, work_order):
    eq = db.get(c, 'equipment', equipment) if equipment else None
    if r['action'] == 'notify':
        K.notify(c, r.get('notify') or 'qc', _tr('测量触发：{n}', n=r['name']), _tr('{e}：{ref}', e=_tr(MT_EVENTS.get(event, event)), ref=ref or ''), link=f"/e/measure_trigger?id={r['id']}")
        return True, _tr('已通知'), ''
    if r['action'] == 'fai':
        wo = db.get(c, 'work_order', work_order) if work_order else _open_wo(c, equipment, material)
        if not wo:
            return False, _tr('没有在制工单，不能发起首检'), ''
        trig = {'changeover': 'changeover', 'tool_change': 'tool', 'repair_done': 'repair', 'shift_start': 'shift'}.get(event, 'start')
        fid = db.insert(c, 'first_article', {'work_order': wo['id'], 'equipment': equipment, 'process': process, 'trigger': trig, 'status': 'pending',
                                             'requested_by': _tr('测量触发 {code}', code=r['code']), 'requested_at': clock.now(), 'remark': ref}, raw=True)
        return True, _tr('已发起首检'), db.get(c, 'first_article', fid)['code']
    tpl = db.get(c, 'insp_template', r['template']) if r.get('template') else None
    if not tpl:
        return False, _tr('没有检验模板'), ''
    wo = db.get(c, 'work_order', work_order) if work_order else None
    now = clock.now()
    rid = db.insert(c, 'insp_record', {'template': tpl['id'], 'itype': tpl.get('itype') or 'IPQC', 'work_order': (wo or {}).get('id'), 'station': (eq or {}).get('code'),
                                       'qty_sample': 1, 'qty_ng': 0, 'result': 'pending', 'time': now, 'source': 'auto', 'trigger': r['id'],
                                       'source_doc': (ref or '')[:190], 'priority': 'high', 'sla_due': now + timedelta(hours=2), 'task': 'todo',
                                       'remark': _tr('测量触发 {code}：{e}', code=r['code'], e=_tr(MT_EVENTS.get(event, event)))}, raw=True)
    assign_record(c, rid)
    return True, _tr('已建检验任务'), db.get(c, 'insp_record', rid)['code']


def fire(c, event, ref='', equipment=None, process=None, material=None, work_order=None, only=None) -> list:
    out = []
    day = K.today().isoformat()
    for r in ([only] if only else _rules(c, event, equipment, process, material)):
        try:
            ok, msg, target = _do(c, r, event, ref, equipment, process, material, work_order)
        except HTTPException as ex:
            ok, msg, target = False, str(ex.detail), ''
        except Exception as ex:      # noqa: BLE001 —— 触发失败只记日志，不影响业务动作
            ok, msg, target = False, str(ex)[:180], ''
        db.insert(c, 'measure_trigger_log', {'rule': r['id'], 't': clock.now(), 'event': event, 'ref': (ref or '')[:190], 'ok': ok, 'result': msg[:190], 'target': target}, raw=True)
        today = (r.get('today') or 0) + 1 if r.get('day') == day else 1
        total, fails = (r.get('total') or 0) + 1, (r.get('fails') or 0) + (0 if ok else 1)
        db.update(c, 'measure_trigger', r['id'], {'today': today, 'day': day, 'total': total, 'fails': fails, 'success': round((total - fails) / total * 100, 1)}, raw=True)
        r.update({'today': today, 'day': day, 'total': total, 'fails': fails})
        out.append({'rule': r['code'], 'ok': ok, 'msg': msg, 'target': target})
    return out


def simulate(c, attrs) -> dict:
    ev = attrs.get('event') or 'wo_release'
    rules = _rules(c, ev, K._num(attrs.get('equipment')) and int(attrs['equipment']), K._num(attrs.get('process')) and int(attrs['process']),
                   K._num(attrs.get('material')) and int(attrs['material']))
    return {'hits': [{'id': r['id'], 'code': r['code'], 'name': r['name'], 'action': _tr(ACT_T.get(r['action'], r['action'])), 'scope': r.get('scope_text')} for r in rules]}


@action('measure_trigger', 'test')
def _mt_test(c, r, body, user):
    act = {'insp': _tr('建一张检验任务（模板 {t}）', t=_label(c, 'insp_template', r.get('template'))), 'fai': _tr('发起首检（取在制工单）'), 'notify': _tr('通知 {v}', v=r.get('notify') or 'qc')}
    return {'msg': _tr('模拟：{e} 发生时，{a}（作用范围：{s}）。不会真的生成单据。', e=_tr(MT_EVENTS.get(r['event'], r['event'])), a=act.get(r['action'], ''), s=r.get('scope_text') or _tr('全部'))}


# 生产 / 设备动作之后触发
@K.on_action('work_order', 'release')
def _ev_release(c, row, body, user, res):
    wo = db.get(c, 'work_order', row['id'])
    fire(c, 'wo_release', wo['code'], material=wo.get('product'), work_order=wo['id'])
    event_plans(c, 'wo_release', wo['code'], wo.get('product'), wo['id'])


@K.on_action('repair_order', 'finish')
def _ev_repair(c, row, body, user, res):
    fire(c, 'repair_done', row.get('code'), equipment=row.get('equipment'))


@K.on_action('tool', 'change')
def _ev_tool(c, row, body, user, res):
    fire(c, 'tool_change', f"{row.get('code')} {row.get('name') or ''}".strip(), equipment=row.get('equipment'))


@K.on_action('ship_load', 'ship')
def _ev_ship(c, row, body, user, res):
    event_plans(c, 'ship', row.get('code'))


@K.on_save('mold_move')
def _ev_mold(c, rid, user, op):
    if op != 'create':
        return
    mv = db.get(c, 'mold_move', rid)
    tl = db.get(c, 'tooling', mv['tooling']) if mv.get('tooling') else None
    if mv.get('to_equipment'):
        fire(c, 'changeover', _tr('模具 {t} 上 {e}', t=(tl or {}).get('code') or '', e=_label(c, 'equipment', mv['to_equipment'])), equipment=mv['to_equipment'],
             material=(tl or {}).get('product'))


def _cursor(c, key):
    return int(db.setting(c, key, 0) or 0)


def scan_events(c) -> dict:
    """后台：设备报警、新的不合格品、每 N 件、班次开始（采集 / 设备自动写的数据没有经过接口，按 id / 时间往后扫）。"""
    out = {'alarm': 0, 'ncr_open': 0, 'every_n': 0, 'shift_start': 0}
    if db.rows(c, 'measure_trigger', event='alarm', status='active', limit=1):
        at = TABLES['alarm']
        last = _cursor(c, 'qms_mt_alarm')
        rows = db.rows(c, 'alarm', at.c.id > last, order=at.c.id, limit=200)
        for a in rows:
            out['alarm'] += len(fire(c, 'alarm', a.get('msg') or '', equipment=a.get('equipment')))
        if rows:
            db.set_setting(c, 'qms_mt_alarm', rows[-1]['id'], _tr('测量触发：已处理到的报警 id'))
    if db.rows(c, 'measure_trigger', event='ncr_open', status='active', limit=1):
        nt = TABLES['ncr']
        last = _cursor(c, 'qms_mt_ncr')
        rows = db.rows(c, 'ncr', nt.c.id > last, order=nt.c.id, limit=200)
        for n in rows:
            d = db.get(c, 'defect_code', n['defect']) if n.get('defect') else None
            out['ncr_open'] += len(fire(c, 'ncr_open', n['code'], process=(d or {}).get('process'), material=n.get('material'), work_order=n.get('work_order')))
        if rows:
            db.set_setting(c, 'qms_mt_ncr', rows[-1]['id'], _tr('测量触发：已处理到的不合格品 id'))
    rp = TABLES['report']
    for r in db.rows(c, 'measure_trigger', event='every_n', status='active'):
        key = f"qms_mt_n_{r['id']}"
        cur = (db.setting(c, key, '') or '').split('|')
        last_id, acc = (int(cur[0]), float(cur[1])) if len(cur) == 2 and cur[0] else (c.execute(sa.select(sa.func.max(rp.c.id))).scalar() or 0, 0.0)
        q = sa.select(rp.c.id, rp.c.qty_good, rp.c.work_order).where(rp.c.id > last_id)
        if r.get('equipment'):
            q = q.where(rp.c.equipment == r['equipment'])
        if r.get('process'):
            q = q.where(rp.c.process == r['process'])
        rows = c.execute(q.order_by(rp.c.id).limit(2000)).all()
        n = max(1, int(r.get('every_n') or 1))
        wo = None
        for x in rows:
            acc += x.qty_good or 0
            last_id = x.id
            wo = x.work_order or wo
        k = 0
        while acc >= n and k < 3:
            out['every_n'] += len(fire(c, 'every_n', _tr('累计 {n} 件', n=n), equipment=r.get('equipment'), process=r.get('process'), work_order=wo, only=r))
            acc -= n
            k += 1
        if acc >= n:
            acc = acc % n
        db.set_setting(c, key, f'{last_id}|{acc:g}', _tr('测量触发：每 N 件的计数'))
    now = clock.now()
    last_s = db.parse_dt(db.setting(c, 'qms_mt_shift_at', '')) or now
    if last_s > now:
        last_s = now
    for s in db.rows(c, 'shift', active=True):
        try:
            hh, mm = [int(x) for x in (s.get('start') or '').split(':')[:2]]
        except ValueError:
            continue
        for day in (last_s.date(), now.date()):
            t = datetime(day.year, day.month, day.day, hh, mm)
            if last_s < t <= now:
                out['shift_start'] += len(fire(c, 'shift_start', s['code']))
                event_plans(c, 'shift_start', s['code'])
    db.set_setting(c, 'qms_mt_shift_at', now.strftime('%Y-%m-%d %H:%M:%S'), _tr('测量触发：上次检查班次开始的时间'))
    return out


# ───────────────────────── 检验标准档案：统计列 ─────────────────────────
def recount_template(c, tid):
    n = len(db.rows(c, 'insp_item', template=tid))
    db.update(c, 'insp_template', tid, {'n_items': n}, raw=True)
    t = db.get(c, 'insp_template', tid)
    if t.get('process'):
        for f in db.rows(c, 'insp_freq', process=t['process']):
            recount_freq(c, f['id'])
    if t.get('sampling_plan'):
        recount_plan(c, t['sampling_plan'])


def recount_freq(c, fid):
    f = db.get(c, 'insp_freq', fid)
    if not f.get('process'):
        return
    tt, it = TABLES['insp_template'], TABLES['insp_item']
    n = c.execute(sa.select(sa.func.count()).select_from(it.join(tt, tt.c.id == it.c.template)).where(tt.c.process == f['process'])).scalar() or 0
    db.update(c, 'insp_freq', fid, {'n_items': n}, raw=True)


def recount_plan(c, pid):
    n = len(db.rows(c, 'insp_template', sampling_plan=pid)) + len(db.rows(c, 'insp_type', sampling_plan=pid))
    db.update(c, 'sampling_plan', pid, {'n_refs': n}, raw=True)


@K.on_save('insp_item')
def _item_saved(c, rid, user, op):
    it = db.get(c, 'insp_item', rid)
    if it:
        recount_template(c, it['template'])


@K.on_save('insp_template')
def _tpl_saved(c, rid, user, op):
    recount_template(c, rid)


@K.on_save('insp_freq')
def _freq_saved(c, rid, user, op):
    recount_freq(c, rid)


@K.on_save('insp_type')
def _type_saved(c, rid, user, op):
    t = db.get(c, 'insp_type', rid)
    if t.get('sampling_plan'):
        recount_plan(c, t['sampling_plan'])


@K.on_save('sampling_plan')
def _sp_saved(c, rid, user, op):
    p = db.get(c, 'sampling_plan', rid)
    if p['stype'] == 'aql':
        from . import sampling
        try:
            sampling._aql_idx(p.get('aql') or '1.0')
        except ValueError as ex:
            raise HTTPException(400, str(ex))
    if p['stype'] == 'fixed' and not p.get('fixed_n'):
        raise HTTPException(400, _tr('固定数抽样请填固定样本量'))
    if p['stype'] == 'percent' and not p.get('percent'):
        raise HTTPException(400, _tr('百分比抽样请填抽样比例'))
    recount_plan(c, rid)


@action('insp_type', 'disable')
def _type_off(c, t, body, user):
    n = len(db.rows(c, 'insp_template', insp_type=t['id'], status='active'))
    db.update(c, 'insp_type', t['id'], {'status': 'disabled'}, raw=True)
    return {'msg': _tr('已停用') + (_tr('（还有 {n} 个生效的检验模板用它，请改用别的类型）', n=n) if n else '')}


@action('insp_type', 'enable')
def _type_on(c, t, body, user):
    db.update(c, 'insp_type', t['id'], {'status': 'active'}, raw=True)
    return {'msg': _tr('已启用')}


K.states('insp_type', disable=['active'], enable=['disabled'])
