"""研发项目（在主数据的项目档案上）：套用阶段模板（生成阶段和交付物任务、按天数排计划日期）、阶段开始 / 评审通过（任务都完成才行）/ 不通过、任务完成、
进度（完成任务 ÷ 全部任务）与当前阶段、逾期标记；需求管理（接受 / 不采纳 / 已实现 / 验证通过）。"""
from datetime import timedelta

from .. import db
from ..crud import action
from ..i18n import _tr
from ..schema import TABLES
from . import common as K
from .common import on_save


def refresh(c, pid):
    st, tt = TABLES['plm_proj_stage'], TABLES['plm_proj_task']
    stages = db.rows(c, 'plm_proj_stage', st.c.project == pid, order=st.c.seq)
    tasks = db.rows(c, 'plm_proj_task', tt.c.project == pid)
    today = K.today()
    for t in tasks:
        od = bool(t['due'] and t['due'] < today and t['status'] != 'done')
        if od != bool(t['overdue']):
            db.update(c, 'plm_proj_task', t['id'], {'overdue': od}, raw=True)
    for s in stages:
        ts = [t for t in tasks if t['stage'] == s['id']]
        pr = K.r2(sum(1 for t in ts if t['status'] == 'done') / len(ts) * 100) if ts else (100.0 if s['status'] == 'passed' else 0.0)
        db.update(c, 'plm_proj_stage', s['id'], {'progress': pr}, raw=True)
    done = sum(1 for t in tasks if t['status'] == 'done')
    cur = next((s for s in stages if s['status'] != 'passed'), None)
    prog = K.r2(done / len(tasks) * 100) if tasks else (100.0 if stages and not cur else 0.0)
    db.update(c, 'project', pid, {'progress': prog, 'cur_stage': (cur or {}).get('name') or (_tr('已完成') if stages else None)}, raw=True)
    return prog


@action('project', 'apply_tpl')
def _apply_tpl(c, p, body, user):
    code = (body.get('tpl') or '').strip()
    tpl = db.get(c, 'plm_stage_tpl', code=code) if code else (db.get(c, 'plm_stage_tpl', p['stage_tpl']) if p.get('stage_tpl') else None)
    K.need(tpl or not code, _tr('没有阶段模板 {c}', c=code), 409)
    if not tpl:
        tt = TABLES['plm_stage_tpl']
        cand = db.rows(c, 'plm_stage_tpl', tt.c.ptype == p.get('ptype'), tt.c.status == 'active', limit=1)
        tpl = cand[0] if cand else None
    K.need(tpl, _tr('没有可用的阶段模板（先建一个，或在表单里填模板编码）'), 409)
    st = TABLES['plm_proj_stage']
    K.need(not db.rows(c, 'plm_proj_stage', st.c.project == p['id'], limit=1), _tr('这个项目已经有阶段了'), 409)
    d = K.as_date(p.get('start')) or K.today()
    n_t = 0
    lines = K.lines(c, 'plm_stage_tpl_line', 'tpl', tpl['id'])
    K.need(lines, _tr('模板 {c} 还没有阶段', c=tpl['code']), 409)
    for ln in lines:
        end = d + timedelta(days=max(1, ln['days'] or 1) - 1)
        sid = db.insert(c, 'plm_proj_stage', {'project': p['id'], 'seq': ln['seq'], 'name': ln['name'], 'plan_start': d, 'plan_end': end, 'status': 'pending', 'gate': ln['gate'],
                                              'progress': 0})
        for item in [x.strip() for x in (ln['deliverables'] or '').splitlines() if x.strip()]:
            db.insert(c, 'plm_proj_task', {'project': p['id'], 'stage': sid, 'name': item[:190], 'due': end, 'status': 'open', 'owner': None})
            n_t += 1
        d = end + timedelta(days=1)
    db.update(c, 'project', p['id'], {'stage_tpl': tpl['id'], 'plan_end': p.get('plan_end') or d - timedelta(days=1)}, raw=True)
    first = db.rows(c, 'plm_proj_stage', st.c.project == p['id'], order=st.c.seq, limit=1)[0]
    db.update(c, 'plm_proj_stage', first['id'], {'status': 'active'}, raw=True)
    refresh(c, p['id'])
    return {'msg': _tr('已按模板 {c} 生成 {n} 个阶段、{t} 个任务', c=tpl['code'], n=len(lines), t=n_t)}


@action('project', 'progress')
def _progress(c, p, body, user):
    pr = refresh(c, p['id'])
    return {'msg': _tr('进度 {p:g}%，当前阶段：{s}', p=pr, s=db.get(c, 'project', p['id']).get('cur_stage') or '—')}


@action('plm_proj_stage', 'start')
def _start(c, s, body, user):
    db.update(c, 'plm_proj_stage', s['id'], {'status': 'active'}, raw=True)
    refresh(c, s['project'])
    return {'msg': _tr('阶段已开始')}


@action('plm_proj_stage', 'pass_gate')
def _pass(c, s, body, user):
    tt = TABLES['plm_proj_task']
    open_ = db.rows(c, 'plm_proj_task', tt.c.stage == s['id'], tt.c.status != 'done')
    K.need(not open_, _tr('还有 {n} 个交付物没完成：{t}', n=len(open_), t=_tr('、').join(t['name'] for t in open_[:5])), 409)
    db.update(c, 'plm_proj_stage', s['id'], {'status': 'passed', 'act_end': K.today(), 'review_note': body.get('note') or s['review_note']}, raw=True)
    st = TABLES['plm_proj_stage']
    nxt = db.rows(c, 'plm_proj_stage', st.c.project == s['project'], st.c.seq > (s['seq'] or 0), st.c.status == 'pending', order=st.c.seq, limit=1)
    if nxt:
        db.update(c, 'plm_proj_stage', nxt[0]['id'], {'status': 'active'}, raw=True)
    else:
        db.update(c, 'project', s['project'], {'stage': 'done'}, raw=True)
    refresh(c, s['project'])
    return {'msg': _tr('评审通过') + (_tr('，进入下一阶段：{n}', n=nxt[0]['name']) if nxt else _tr('，项目全部阶段完成'))}


@action('plm_proj_stage', 'reject_gate')
def _reject(c, s, body, user):
    db.update(c, 'plm_proj_stage', s['id'], {'status': 'rejected', 'review_note': body.get('note') or s['review_note']}, raw=True)
    K.notify(c, _tr('阶段评审不通过：{n}', n=s['name']), body.get('note') or '', role='engineer', link='/e/plm_proj_stage', level='warn')
    return {'msg': _tr('评审不通过，整改后再评审')}


@action('plm_proj_task', 'finish')
def _finish(c, t, body, user):
    db.update(c, 'plm_proj_task', t['id'], {'status': 'done', 'done_at': K.today(), 'overdue': False}, raw=True)
    if t['stage']:
        s = db.get(c, 'plm_proj_stage', t['stage'])
        if s and s['status'] == 'pending':
            db.update(c, 'plm_proj_stage', s['id'], {'status': 'active'}, raw=True)
    refresh(c, t['project'])
    return {'msg': _tr('任务已完成')}


@on_save('plm_proj_task')
def _task_saved(c, rid, user, op):
    t = db.get(c, 'plm_proj_task', rid)
    if t['stage']:
        s = db.get(c, 'plm_proj_stage', t['stage'])
        K.need(s and s['project'] == t['project'], _tr('阶段不属于这个项目'))
    if t['status'] == 'done' and not t['done_at']:
        db.update(c, 'plm_proj_task', rid, {'done_at': K.today()}, raw=True)
    refresh(c, t['project'])


@on_save('plm_proj_stage')
def _stage_saved(c, rid, user, op):
    s = db.get(c, 'plm_proj_stage', rid)
    if s['plan_start'] and s['plan_end']:
        K.need(s['plan_end'] >= s['plan_start'], _tr('计划结束不能早于计划开始'))


# ───────────────────────── 需求 ─────────────────────────
def _req(status, msg):
    def fn(c, r, body, user):
        upd = {'status': status}
        if status == 'rejected' and body.get('reason'):
            upd['detail'] = ((r['detail'] or '') + _tr('\n不采纳：{r}', r=body['reason'])).strip()
        if status == 'verified':
            upd['verify_ref'] = body.get('ref') or r['verify_ref']
            K.need(upd['verify_ref'], _tr('请填验证记录'))
        if status == 'implemented':
            K.need(r['design_char'] or r['ebom'] or body.get('force'), _tr('先关联实现它的设计特性或设计 BOM'), 409)
        db.update(c, 'plm_requirement', r['id'], upd, raw=True)
        return {'msg': _tr(msg)}
    return fn


for _a, _s, _m in (('accept', 'accepted', '已接受'), ('reject', 'rejected', '不采纳'), ('implement', 'implemented', '已实现'), ('verify', 'verified', '验证通过')):
    action('plm_requirement', _a)(_req(_s, _m))


def jobs(c):
    st = TABLES['plm_proj_stage']
    ids = {s['project'] for s in db.rows(c, 'plm_proj_stage', st.c.status != 'passed')}
    for pid in ids:
        if db.get(c, 'project', pid):
            refresh(c, pid)
    return len(ids)
