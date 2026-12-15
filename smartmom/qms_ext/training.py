"""培训与资质：培训申请（主管确认 → 批准 → 转培训计划）、培训计划（开始 / 完成）、培训记录（签到、成绩、证书 → 能力回写到人员技能，带有效期）、
培训后评价（不准许上岗 / 需再培训 → 自动建复训申请）、人员资质状态（有效 / 需复训 / 过期）、岗位资质矩阵。"""
from ..i18n import _tr
from datetime import timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..schema import TABLES
from . import common as K

QUAL_OF = {'induction': 'none', 'skill': 'none', 'refresh': 'none', 'qual': 'special', 'system': 'auditor', 'safety': 'special'}
PASS = 60


# ───────────────────────── 申请 ─────────────────────────
@action('training_request', 'submit')
def _rq_submit(c, r, body, user):
    K.need(r, 'draft')
    db.update(c, 'training_request', r['id'], {'status': 'confirming'}, raw=True)
    K.notify(c, 'manager', _tr('培训申请 {code} 待确认：{v}', code=r['code'], v=r['reason']), r.get('post') or '', link=f"/e/training_request?id={r['id']}")
    return {'msg': _tr('已提交，等课长确认')}


@action('training_request', 'approve')
def _rq_approve(c, r, body, user):
    K.need(r, 'confirming')
    db.update(c, 'training_request', r['id'], {'status': 'approved'}, raw=True)
    return {'msg': _tr('已批准，可以转培训计划')}


@action('training_request', 'reject')
def _rq_reject(c, r, body, user):
    K.need(r, 'confirming', 'approved')
    db.update(c, 'training_request', r['id'], {'status': 'rejected'}, raw=True)
    return {'msg': _tr('已驳回')}


@action('training_request', 'to_plan')
def _rq_plan(c, r, body, user):
    K.need(r, 'approved')
    ttype = 'refresh' if r.get('need') == 'refresh' else 'system' if r.get('need') == 'regulation' else 'skill'
    pid = db.insert(c, 'training_plan', {'topic': r['reason'][:190], 'ttype': ttype, 'post': r.get('post'), 'process': r.get('process'),
                                         'plan_date': K.as_date(r.get('expect')) or K.today() + timedelta(days=14), 'hours': 2, 'assess': 'exam', 'retrain_months': 12,
                                         'request': r['id'], 'status': 'planned'}, raw=True)
    if r.get('employee'):
        add_trainee(c, pid, r['employee'])
    db.update(c, 'training_request', r['id'], {'status': 'planned', 'plan': pid}, raw=True)
    return {'msg': _tr('已转培训计划 {code}', code=db.get(c, 'training_plan', pid)['code']), 'id': pid}


K.states('training_request', submit=['draft'], approve=['confirming'], reject=['confirming', 'approved'], to_plan=['approved'])


# ───────────────────────── 计划 / 记录 ─────────────────────────
def add_trainee(c, plan_id, emp_id):
    if db.get(c, 'training_record', plan=plan_id, employee=emp_id):
        return None
    p = db.get(c, 'training_plan', plan_id)
    e = db.get(c, 'employee', emp_id)
    rid = db.insert(c, 'training_record', {'plan': plan_id, 'topic': p['topic'], 'employee': emp_id, 'post': (e or {}).get('post'), 'signed': False,
                                           'report': 'none', 'status': 'open'}, raw=True)
    _plan_count(c, plan_id)
    return rid


def _plan_count(c, pid):
    db.update(c, 'training_plan', pid, {'n_trainees': len(db.rows(c, 'training_record', plan=pid))}, raw=True)


@K.on_save('training_record')
def _tx_saved(c, rid, user, op):
    r = db.get(c, 'training_record', rid)
    p = db.get(c, 'training_plan', r['plan'])
    vals = {}
    if p and r.get('topic') != p['topic']:
        vals['topic'] = p['topic']
    if not r.get('post') and r.get('employee'):
        vals['post'] = (db.get(c, 'employee', r['employee']) or {}).get('post')
    if vals:
        db.update(c, 'training_record', rid, vals, raw=True)
    _plan_count(c, r['plan'])


@action('training_plan', 'start')
def _tp_start(c, p, body, user):
    K.need(p, 'planned')
    db.update(c, 'training_plan', p['id'], {'status': 'ongoing'}, raw=True)
    return {'msg': _tr('培训开始：在培训记录里签到、录成绩')}


@action('training_plan', 'finish')
def _tp_finish(c, p, body, user):
    K.need(p, 'ongoing', 'planned')
    recs = db.rows(c, 'training_record', plan=p['id'])
    if not recs:
        raise HTTPException(409, _tr('还没有培训记录（学员）'))
    db.update(c, 'training_plan', p['id'], {'status': 'done'}, raw=True)
    signed = sum(1 for x in recs if x.get('signed'))
    return {'msg': _tr('培训完成：学员 {n}，签到 {s}；在每条记录上点"能力回写"更新资质', n=len(recs), s=signed)}


K.states('training_plan', start=['planned'], finish=['planned', 'ongoing'])


def _qual_status(valid_until, warn=30):
    d = K.as_date(valid_until)
    if not d:
        return 'valid'
    left = (d - K.today()).days
    return 'expired' if left < 0 else 'expiring' if left <= warn else 'valid'


@action('training_record', 'writeback')
def _tx_writeback(c, r, body, user):
    if r.get('written'):
        raise HTTPException(409, _tr('已经回写过'))
    p = db.get(c, 'training_plan', r['plan'])
    if not r.get('signed'):
        raise HTTPException(409, _tr('学员没有签到，不能回写能力'))
    if p.get('assess') != 'none' and (r.get('score') is None or r['score'] < PASS):
        raise HTTPException(409, _tr('成绩 {s} 未达标（{p} 分），不能回写；请在培训后评价里安排再培训', s=r.get('score') if r.get('score') is not None else '—', p=PASS))
    d0 = K.as_date(p.get('plan_date')) or K.today()
    until = K.add_months(d0, p.get('retrain_months') or 12) if (p.get('retrain_months') or 0) > 0 else None
    st = TABLES['skill']
    ex = db.rows(c, 'skill', st.c.employee == r['employee'], *( [st.c.process == p['process']] if p.get('process') else [st.c.process.is_(None)]),
                 st.c.qual_type == QUAL_OF.get(p.get('ttype'), 'none'), limit=1)
    vals = {'valid_until': until, 'cert_no': r.get('cert_no') or None, 'issuer': p.get('trainer'), 'standards': p.get('standard'), 'qual_status': _qual_status(until)}
    if ex:
        db.update(c, 'skill', ex[0]['id'], vals, raw=True)
        msg = _tr('已更新资质有效期至 {d}', d=until or '—')
    else:
        db.insert(c, 'skill', {'employee': r['employee'], 'process': p.get('process'), 'level': '2', 'qual_type': QUAL_OF.get(p.get('ttype'), 'none'),
                               'auth_scope': p['topic'][:190], **vals}, raw=True)
        msg = _tr('已新增人员技能 / 资质（有效期至 {d}）', d=until or '—')
    db.update(c, 'training_record', r['id'], {'written': True, 'status': 'archived', 'report': r.get('report') if r.get('report') != 'none' else 'submitted'}, raw=True)
    return {'msg': msg}


K.states('training_record', writeback=['open'])


# ───────────────────────── 培训后评价 ─────────────────────────
@K.on_save('training_eval')
def _te_saved(c, rid, user, op):
    e = db.get(c, 'training_eval', rid)
    r = db.get(c, 'training_record', e['record'])
    if r and (e.get('employee') != r['employee'] or not e.get('post')):
        db.update(c, 'training_eval', rid, {'employee': r['employee'], 'post': r.get('post')}, raw=True)
    if e.get('allow') == 'no' or e.get('sop') == 'ng':
        if not e.get('retrain'):
            db.update(c, 'training_eval', rid, {'retrain': True}, raw=True)


@action('training_eval', 'close')
def _te_close(c, e, body, user):
    K.need(e, 'tracking')
    msg = [_tr('已关闭')]
    if e.get('retrain') and not e.get('retrain_req'):
        r = db.get(c, 'training_record', e['record'])
        p = db.get(c, 'training_plan', r['plan']) if r else None
        rid = db.insert(c, 'training_request', {'need': 'refresh', 'reason': _tr('培训后评价 {code} 需再培训：{t}', code=e['code'], t=(p or {}).get('topic') or '')[:190],
                                                'post': e.get('post'), 'employee': e.get('employee'), 'process': (p or {}).get('process'), 'status': 'draft',
                                                'expect': K.today() + timedelta(days=30)}, raw=True)
        db.update(c, 'training_eval', e['id'], {'retrain_req': rid}, raw=True)
        msg.append(_tr('已建复训申请 {code}', code=db.get(c, 'training_request', rid)['code']))
    if e.get('allow') == 'no':
        K.notify(c, 'leader', _tr('{n} 培训后评价不准许上岗', n=(db.get(c, 'employee', e['employee']) or {}).get('name') or ''), e.get('observation') or '', level='warn',
                 link=f"/e/training_eval?id={e['id']}")
    db.update(c, 'training_eval', e['id'], {'status': 'closed'}, raw=True)
    return {'msg': _tr('，').join(msg)}


K.states('training_eval', close=['tracking'])


# ───────────────────────── 资质状态 / 矩阵 ─────────────────────────
@K.on_save('skill')
def _sk_saved(c, rid, user, op):
    s = db.get(c, 'skill', rid)
    if s.get('qual_status') == 'suspended':
        return
    st = _qual_status(s.get('valid_until'))
    if st != s.get('qual_status'):
        db.update(c, 'skill', rid, {'qual_status': st}, raw=True)


def refresh_quals(c) -> int:
    n = 0
    for s in db.rows(c, 'skill', TABLES['skill'].c.valid_until.isnot(None)):
        if s.get('qual_status') == 'suspended':
            continue
        st = _qual_status(s.get('valid_until'))
        if st != s.get('qual_status'):
            db.update(c, 'skill', s['id'], {'qual_status': st}, raw=True)
            n += 1
    return n


def matrix(c) -> dict:
    emps = db.rows(c, 'employee', order=TABLES['employee'].c.code)
    skills = db.rows(c, 'skill')
    procs = {p['id']: p for p in db.rows(c, 'process')}
    teams = {t['id']: t for t in db.rows(c, 'team')}
    evals = {}
    for e in db.rows(c, 'training_eval', order=TABLES['training_eval'].c.id):
        evals[e.get('employee')] = e
    by = {}
    for s in skills:
        by.setdefault(s['employee'], []).append(s)
    rank = {'expired': 3, 'expiring': 2, 'suspended': 2, 'valid': 1, None: 0}
    rows = []
    for e in emps:
        ss = by.get(e['id'], [])
        tools = ' '.join((s.get('core_tools') or '') + ' ' + (s.get('auth_scope') or '') for s in ss).upper()
        stds = ' '.join(s.get('standards') or '' for s in ss).upper()

        def has(cond):
            m = [s for s in ss if cond(s)]
            return (max(m, key=lambda s: rank.get(s.get('qual_status'), 0)).get('qual_status') or 'valid') if m else None
        worst = max((s.get('qual_status') for s in ss), key=lambda x: rank.get(x, 0), default=None)
        ev = evals.get(e['id'])
        auth = bool(ss) and worst not in ('expired', 'suspended') and not (ev and ev.get('allow') == 'no' and ev.get('status') != 'closed')
        rows.append({'id': e['id'], 'code': e['code'], 'name': e['name'], 'dept': (teams.get(e.get('team')) or {}).get('name'), 'post': e.get('post'),
                     'processes': [procs[s['process']]['name'] for s in ss if s.get('process') in procs and s.get('qual_type') in (None, 'none')],
                     'iqc_oqc': has(lambda s: s.get('qual_type') == 'inspector'), 'spc_msa': 'valid' if ('SPC' in tools or 'MSA' in tools) else None,
                     'fmea_8d': 'valid' if any(k in tools for k in ('FMEA', '8D', 'CP', 'APQP', 'PPAP')) else None,
                     'ehs': has(lambda s: s.get('qual_type') == 'special') if ('14001' in stds or 'EHS' in stds or any(s.get('qual_type') == 'special' for s in ss)) else None,
                     'auditor': has(lambda s: s.get('qual_type') == 'auditor'), 'cert': worst,
                     'warn': sum(1 for s in ss if s.get('qual_status') in ('expiring', 'expired')), 'authorized': auth})
    return {'rows': rows, 'n': len(rows), 'expiring': sum(1 for s in skills if s.get('qual_status') == 'expiring'),
            'expired': sum(1 for s in skills if s.get('qual_status') == 'expired')}


def expiry_reminders(c) -> int:
    st = TABLES['skill']
    n = 0
    ntc = TABLES['notice']
    for s in db.rows(c, 'skill', st.c.qual_status.in_(('expiring', 'expired'))):
        e = db.get(c, 'employee', s['employee']) or {}
        title = _tr('资质{v}：{n}（有效期至 {d}）', v=_tr('将到期') if s['qual_status'] == 'expiring' else _tr('已过期'), n=e.get('name') or '', d=s.get('valid_until'))
        if c.execute(sa.select(ntc.c.id).where(ntc.c.title == title).limit(1)).first():
            continue
        K.notify(c, 'leader,qc', title, _tr('请安排复训'), level='warn', link=f"/e/skill?id={s['id']}")
        n += 1
    return n
