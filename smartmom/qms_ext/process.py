"""过程控制与变更风险：4M 变更类型（带出首件 / 加严 / 追溯 / 客户通知 / 转 ECR，实施时执行）、
过程能力研究（Cp / Cpk / Pp / Ppk）、防错点检（失效 → 安灯 + 通知，超期提醒）、应急计划演练、风险矩阵、记录控制（到期记录扫描）。"""
from ..i18n import _tr
import math
from datetime import datetime, timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..db import clock
from ..schema import BY_NAME, TABLES
from . import common as K


# ───────────────────────── 4M 变更类型 ─────────────────────────
@K.on_save('change_4m')
def _c4_saved(c, rid, user, op):
    r = db.get(c, 'change_4m', rid)
    t = db.get(c, 'change_type_4m', r['ctype']) if r.get('ctype') else None
    if not t:
        return
    fai = t['fai'] == 'yes' or (t['fai'] == 'safety' and _is_safety(c, r.get('product')))
    vals = {'fai_required': fai, 'tighten': bool(t.get('tighten')), 'trace_mark': bool(t.get('trace')), 'category': t.get('category') or r.get('category')}
    if t.get('notify_customer') and not r.get('customer_notify'):
        vals['customer_notify'] = True
    if t.get('risk') == 'high' and not (r.get('risk') or '').strip():
        vals['risk'] = _tr('{v}：高风险变更（{s}），需评估对特殊特性的影响', v=t['code'], s=t['subclass'])
    db.update(c, 'change_4m', rid, vals, raw=True)


def _is_safety(c, product):
    return bool(product and db.rows(c, 'product_safety', product=product, limit=1))


DONE_T = {'tighten': '抽样加严', 'fai': '发起首检'}
DESTROY_T = {'shred': '粉碎', 'delete': '系统删除', 'archive': '转档案室', 'return': '退客户'}
_CTYPE_ECN = {'man': 'process', 'machine': 'process', 'material': 'material', 'method': 'process', 'measure': 'cp', 'env': 'other'}


def _to_ecn(c, r, t):
    if r.get('ecn'):
        return None
    eid = db.insert(c, 'ecn', {'title': _tr('4M 变更 {code}：{t}', code=r['code'], t=r['title'])[:190], 'ctype': _CTYPE_ECN.get(r.get('category') or 'method', 'process'),
                               'product': r.get('product'), 'reason': r.get('reason'), 'description': _tr('由 4M 变更类型 {v}（{s}）转 ECR', v=t['code'], s=t['subclass']),
                               'status': 'request', 'change_4m': r['id'], 'source': 'internal', 'requested_by': _tr('4M 变更')}, raw=True)
    db.update(c, 'change_4m', r['id'], {'ecn': eid}, raw=True)
    return eid


@K.on_action('change_4m', 'submit')
def _c4_submit(c, row, body, user, res):
    r = db.get(c, 'change_4m', row['id'])
    t = db.get(c, 'change_type_4m', r['ctype']) if r.get('ctype') else None
    if t and t.get('to_ecr'):
        _to_ecn(c, r, t)


@K.on_action('change_4m', 'implement')
def _c4_implement(c, row, body, user, res):
    r = db.get(c, 'change_4m', row['id'])
    t = db.get(c, 'change_type_4m', r['ctype']) if r.get('ctype') else None
    if not t:
        return
    done = []
    if r.get('tighten') and r.get('product'):
        from . import sampling
        for sw in db.rows(c, 'sampling_switch', material=r['product']):
            if sw['severity'] in ('normal', 'reduced'):
                sampling._switch(c, sw, 'tightened', _tr('4M 变更 {code} 实施：加严 {n} 批', code=r['code'], n=t.get('tighten_lots') or 3), list(K.jl(sw.get('history')) or []))
                done.append('tighten')
    if r.get('fai_required'):
        wt = TABLES['work_order']
        wo = db.rows(c, 'work_order', wt.c.status.in_(('released', 'in_progress')), *([wt.c.product == r['product']] if r.get('product') else []), order=wt.c.id.desc(), limit=1)
        if wo:
            fid = db.insert(c, 'first_article', {'work_order': wo[0]['id'], 'process': r.get('process'), 'equipment': r.get('equipment'), 'trigger': 'changeover', 'status': 'pending',
                                                 'requested_by': _tr('4M 变更 {code}', code=r['code']), 'requested_at': clock.now(), 'remark': r['title']}, raw=True)
            db.update(c, 'change_4m', r['id'], {'first_article': db.get(c, 'first_article', fid)['code']}, raw=True)
            done.append('fai')
    if t.get('notify_customer'):
        K.notify(c, 'sales,qc', _tr('4M 变更 {code} 已实施，需通知客户', code=r['code']), r['title'], level='warn', link=f"/e/change_4m?id={r['id']}")
    if r.get('trace_mark'):
        K.notify(c, 'warehouse,qc', _tr('4M 变更 {code}：变更后首批请做追溯标记', code=r['code']), r['title'], link=f"/e/change_4m?id={r['id']}")
    if t.get('to_ecr'):
        _to_ecn(c, r, t)
    if isinstance(res, dict) and done:
        res['msg'] = (res.get('msg') or '') + _tr('（已按 4M 变更类型执行：{v}）', v=', '.join(_tr(DONE_T[x]) for x in done))


# ───────────────────────── 过程能力 ─────────────────────────
D2 = {2: 1.128, 3: 1.693, 4: 2.059, 5: 2.326, 6: 2.534, 7: 2.704, 8: 2.847, 9: 2.970, 10: 3.078}


def capability(xs, lsl, usl, sub=5) -> dict:
    sub = sub if sub in D2 else 5
    if len(xs) < sub * 4:
        return {'enough': False, 'n': len(xs)}
    groups = [xs[i:i + sub] for i in range(0, len(xs) - len(xs) % sub, sub)]
    rbar = sum(max(g) - min(g) for g in groups) / len(groups)
    xbb = sum(sum(g) / len(g) for g in groups) / len(groups)
    mean = sum(xs) / len(xs)
    sd = math.sqrt(sum((x - mean) ** 2 for x in xs) / (len(xs) - 1))
    sw = rbar / D2[sub]
    out = {'enough': True, 'n': len(xs), 'mean': round(mean, 5), 'sd': round(sd, 6), 'sigma_w': round(sw, 6), 'xbb': round(xbb, 5), 'rbar': round(rbar, 6),
           'min': min(xs), 'max': max(xs)}
    if lsl is not None and usl is not None and sw > 0 and sd > 0:
        out.update({'cp': round((usl - lsl) / (6 * sw), 3), 'cpk': round(min(usl - xbb, xbb - lsl) / (3 * sw), 3),
                    'pp': round((usl - lsl) / (6 * sd), 3), 'ppk': round(min(usl - mean, mean - lsl) / (3 * sd), 3)})
    elif sw > 0 and sd > 0 and (lsl is not None or usl is not None):
        if usl is not None:
            out.update({'cpk': round((usl - xbb) / (3 * sw), 3), 'ppk': round((usl - mean) / (3 * sd), 3)})
        else:
            out.update({'cpk': round((xbb - lsl) / (3 * sw), 3), 'ppk': round((mean - lsl) / (3 * sd), 3)})
    return out


def study_values(c, st):
    vt, rt = TABLES['insp_value'], TABLES['insp_record']
    q = sa.select(vt.c.value).select_from(vt.join(rt, rt.c.id == vt.c.record)).where((vt.c.char == st['char']) & vt.c.value.isnot(None))
    f, t = K.as_date(st.get('from_date')), K.as_date(st.get('to_date'))
    if f:
        q = q.where(sa.func.coalesce(rt.c.time, vt.c.created_at) >= datetime(f.year, f.month, f.day))
    if t:
        q = q.where(sa.func.coalesce(rt.c.time, vt.c.created_at) < datetime(t.year, t.month, t.day) + timedelta(days=1))
    if st.get('process'):
        q = q.where(sa.or_(rt.c.template.is_(None), rt.c.template.in_(sa.select(TABLES['insp_template'].c.id).where(
            sa.or_(TABLES['insp_template'].c.process == st['process'], TABLES['insp_template'].c.process.is_(None))))))
    return [float(x[0]) for x in c.execute(q.order_by(vt.c.id).limit(1000))]


@action('capability_study', 'calc')
def _cs_calc(c, st, body, user):
    xs = study_values(c, st)
    lsl, usl = st.get('lsl'), st.get('usl')
    if lsl is None and usl is None:
        it = db.get(c, 'insp_item', char=st['char'])
        if it:
            lsl, usl = it.get('lo'), it.get('hi')
    r = capability(xs, lsl, usl, int(st.get('sub') or 5))
    if not r['enough']:
        db.update(c, 'capability_study', st['id'], {'n': r['n'], 'conclusion': 'nodata', 'result': r}, raw=True)
        return {'msg': _tr('数据不足：只有 {n} 个测量值（至少 {k} 个）', n=r['n'], k=int(st.get('sub') or 5) * 4)}
    idx = r.get('ppk') if st.get('stype') in ('initial', 'short') else r.get('cpk')
    need = 1.67 if st.get('stype') in ('initial', 'short') else 1.33
    concl = 'nodata' if idx is None else 'sufficient' if idx >= need else 'acceptable' if idx >= 1.0 else 'insufficient'
    db.update(c, 'capability_study', st['id'], {'n': r['n'], 'lsl': lsl, 'usl': usl, 'cp': r.get('cp'), 'cpk': r.get('cpk'), 'pp': r.get('pp'), 'ppk': r.get('ppk'),
                                                'conclusion': concl, 'result': r}, raw=True)
    return {'msg': _tr('{n} 个值：Cp {cp}，Cpk {cpk}，Pp {pp}，Ppk {ppk}（要求 {k} ≥ {need}）', n=r['n'], cp=r.get('cp', '—'), cpk=r.get('cpk', '—'), pp=r.get('pp', '—'),
                       ppk=r.get('ppk', '—'), k='Ppk' if st.get('stype') in ('initial', 'short') else 'Cpk', need=need)}


@action('capability_study', 'submit')
def _cs_submit(c, st, body, user):
    if st.get('conclusion') in (None, 'nodata'):
        raise HTTPException(409, _tr('先计算，有结论后再提交'))
    db.update(c, 'capability_study', st['id'], {'status': 'review'}, raw=True)
    return {'msg': _tr('已提交审批')}


@action('capability_study', 'approve')
def _cs_approve(c, st, body, user):
    db.update(c, 'capability_study', st['id'], {'status': 'approved', 'approved_by': K.who(user)}, raw=True)
    return {'msg': _tr('已批准')}


@action('capability_study', 'improve')
def _cs_improve(c, st, body, user):
    db.update(c, 'capability_study', st['id'], {'status': 'improving'}, raw=True)
    from . import improve
    rid = improve.capa_from(c, _tr('过程能力不足：{ch}（{code}，Cpk {v}）', ch=st['char'], code=st['code'], v=st.get('cpk') if st.get('cpk') is not None else '—'), 'spc', st['code'])
    return {'msg': _tr('已转改善并发起 CAPA'), 'id': rid}


K.states('capability_study', calc=['draft', 'improving'], submit=['draft', 'improving'], approve=['review'], improve=['draft', 'review'])


# ───────────────────────── 防错 ─────────────────────────
FREQ_H = {'shift': 8, 'day': 24, 'week': 24 * 7, 'month': 24 * 30}


def poka_checked(c, dev_id, ok, note='', by='', t=None):
    d = db.get(c, 'poka_yoke', dev_id)
    t = t or clock.now()
    vals = {'last_check': t, 'next_check': t + timedelta(hours=FREQ_H.get(d.get('freq') or 'shift', 8))}
    if ok:
        if d['status'] in ('overdue', 'active'):
            vals['status'] = 'active'
    else:
        vals['status'] = 'failed'
        ws = db.get(c, 'workstation', d['workstation']) if d.get('workstation') else None
        db.insert(c, 'andon', {'atype': 'quality', 'equipment': (ws or {}).get('equipment'), 'station': (ws or {}).get('code'), 'raised_by': by or _tr('防错点检'),
                               'description': _tr('防错装置 {code} {n} 点检失效：{v}', code=d['code'], n=d['name'], v=note or d.get('failure_mode') or '')[:190],
                               'raised_at': t, 'status': 'open', 'source': 'auto'}, raw=True)
        K.notify(c, 'qc,leader,maint', _tr('防错失效：{code} {n}', code=d['code'], n=d['name']), _tr('请立即按反应计划隔离本班次产品并修复；预防的失效模式：{v}', v=d.get('failure_mode') or '—'),
                 level='urgent', link=f"/e/poka_yoke?id={d['id']}")
    db.update(c, 'poka_yoke', dev_id, vals, raw=True)


@action('poka_yoke', 'check')
def _pk_check(c, d, body, user):
    ok = (body.get('result') or 'ok') == 'ok'
    db.insert(c, 'poka_check', {'device': d['id'], 'time': clock.now(), 'result': 'ok' if ok else 'ng', 'by': K.who(user), 'note': body.get('note') or ''}, raw=True)
    poka_checked(c, d['id'], ok, body.get('note') or '', K.who(user))
    return {'msg': _tr('点检有效') if ok else _tr('点检失效：已发安灯并通知质量 / 班组 / 设备')}


@K.on_save('poka_check')
def _pk_saved(c, rid, user, op):
    if op == 'create':
        x = db.get(c, 'poka_check', rid)
        if not x.get('time'):
            db.update(c, 'poka_check', rid, {'time': clock.now(), 'by': x.get('by') or K.who(user)}, raw=True)
        poka_checked(c, x['device'], x['result'] != 'ng', x.get('note') or '', x.get('by') or K.who(user), x.get('time'))


@action('poka_yoke', 'restore')
def _pk_restore(c, d, body, user):
    db.update(c, 'poka_yoke', d['id'], {'status': 'active'}, raw=True)
    return {'msg': _tr('已恢复生效（建议马上点检一次）')}


K.states('poka_yoke', check=['active', 'overdue', 'maint'], restore=['failed', 'maint'])
K.form('poka_yoke', 'check', K.fld('result', '结果', 'enum', enum={'ok': '有效', 'ng': '失效'}, default='ok'), K.fld('note', '说明'))


def poka_gate(c, wo, op, body):
    """防错联锁（报工闸门）：本工位 / 设备 / 工序上有"失效"的防错装置时不能报工，先修复并点检有效（系统参数 qms_poka_interlock=0 关闭）。"""
    if str(db.setting(c, 'qms_poka_interlock', '1')) == '0':
        return
    pt = TABLES['poka_yoke']
    bad = db.rows(c, 'poka_yoke', pt.c.status == 'failed')
    if not bad:
        return
    eq = int(body['equipment']) if body.get('equipment') else None
    proc = op.get('process') if op else None
    for d in bad:
        ws = db.get(c, 'workstation', d['workstation']) if d.get('workstation') else None
        if (eq and ws and ws.get('equipment') == eq) or (proc and d.get('process') == proc) or (proc and ws and ws.get('process') == proc):
            from ..services.gates import Gate
            raise Gate('poka', _tr('防错装置 {code} {n} 失效：修复并点检有效之前不能报工', code=d['code'], n=d['name']), device=d['id'])


def poka_overdue(c) -> int:
    pt = TABLES['poka_yoke']
    n = 0
    for d in db.rows(c, 'poka_yoke', pt.c.status == 'active', pt.c.next_check < clock.now()):
        db.update(c, 'poka_yoke', d['id'], {'status': 'overdue'}, raw=True)
        K.notify(c, 'leader,qc', _tr('防错点检超期：{code} {n}', code=d['code'], n=d['name']), '', level='warn', link=f"/e/poka_yoke?id={d['id']}")
        n += 1
    return n


# ───────────────────────── 应急计划 ─────────────────────────
@K.on_save('contingency_drill')
def _dr_saved(c, rid, user, op):
    x = db.get(c, 'contingency_drill', rid)
    p = db.get(c, 'contingency_plan', x['plan'])
    drills = db.rows(c, 'contingency_drill', plan=p['id'], order=TABLES['contingency_drill'].c.date.desc())
    last = drills[0]
    nxt = K.add_months(K.as_date(last['date']), p.get('drill_months') or 12)
    db.update(c, 'contingency_plan', p['id'], {'last_drill': last['date'], 'last_result': last['result'], 'next_drill': nxt,
                                               'status': 'review' if last['result'] == 'fail' else 'active'}, raw=True)
    if last['result'] != 'pass':
        K.notify(c, p.get('owner') or 'qc', _tr('应急预案 {code} 演练结论：{v}，请修订预案', code=p['code'], v=_tr('部分有效') if last['result'] == 'partial' else _tr('无效')),
                 last.get('findings') or '', level='warn', link=f"/e/contingency_plan?id={p['id']}")


@action('contingency_plan', 'start_drill')
def _cp_drill(c, p, body, user):
    db.update(c, 'contingency_plan', p['id'], {'status': 'drilling'}, raw=True)
    return {'msg': _tr('演练中：结束后在"演练记录"里登记结论')}


@action('contingency_plan', 'review')
def _cp_review(c, p, body, user):
    db.update(c, 'contingency_plan', p['id'], {'review_date': K.add_months(K.today(), 12), 'status': 'active'}, raw=True)
    return {'msg': _tr('年度评审通过，下次评审 {d}', d=K.add_months(K.today(), 12))}


@action('contingency_plan', 'obsolete')
def _cp_obsolete(c, p, body, user):
    db.update(c, 'contingency_plan', p['id'], {'status': 'obsolete'}, raw=True)
    return {'msg': _tr('已作废')}


K.states('contingency_plan', start_drill=['active', 'review'], review=['active', 'review', 'drilling'], obsolete=['active', 'review', 'drilling'])


# ───────────────────────── 风险 ─────────────────────────
def risk_level(score):
    if score is None:
        return None
    return 'extreme' if score >= 25 else 'high' if score >= 12 else 'medium' if score >= 5 else 'low'


@K.on_save('risk_item')
def _risk_saved(c, rid, user, op):
    r = db.get(c, 'risk_item', rid)
    for k in ('likelihood', 'impact', 'likelihood2', 'impact2'):
        v = r.get(k)
        if v is not None and not 1 <= v <= 5:
            raise HTTPException(400, _tr('可能性 / 影响取 1–5'))
    s = (r.get('likelihood') or 0) * (r.get('impact') or 0) or None
    s2 = (r.get('likelihood2') or 0) * (r.get('impact2') or 0) or None
    db.update(c, 'risk_item', rid, {'score': s, 'level': risk_level(s), 'score2': s2}, raw=True)


def risk_matrix(c) -> dict:
    cells = {}
    for r in db.rows(c, 'risk_item', TABLES['risk_item'].c.status != 'closed'):
        k = f"{r.get('likelihood') or 0}-{r.get('impact') or 0}"
        cells.setdefault(k, []).append({'id': r['id'], 'code': r['code'], 'title': r['title'], 'level': r.get('level'), 'status': r['status']})
    return {'cells': cells, 'levels': {f'{l}-{i}': risk_level(l * i) for l in range(1, 6) for i in range(1, 6)}}


@action('risk_item', 'ai_draft')
def _risk_ai(c, r, body, user):
    from . import ai_qms
    d, by = ai_qms.risk_text(c, r)
    vals = {'ai_generated': True}
    if d.get('mitigation') and not (r.get('mitigation') or '').strip():
        vals['mitigation'] = d['mitigation']
    if d.get('title') and len(r.get('title') or '') < 12:
        vals['title'] = d['title'][:190]
    db.update(c, 'risk_item', r['id'], vals, raw=True)
    return {'msg': _tr('已起草风险描述与缓解措施（{by}）', by=_tr('大模型') if by == 'ai' else _tr('规则'))}


# ───────────────────────── 记录控制 ─────────────────────────
@action('record_class', 'scan')
def _rc_scan(c, r, body, user):
    n = scan_record_class(c, r)
    return {'msg': _tr('到期记录 {n} 条（{v} 年）', n=n, v=r.get('years') or 0) + (_tr('，已通知 {d}按"{m}"处理', d=r.get('dept') or _tr('责任部门'), m=_tr(DESTROY_T.get(r.get('destroy'), ''))) if n else '')}


def scan_record_class(c, r) -> int:
    ent = (r.get('entity') or '').strip()
    if ent not in BY_NAME:
        db.update(c, 'record_class', r['id'], {'due_n': 0, 'scanned_at': clock.now()}, raw=True)
        return 0
    t = TABLES[ent]
    col = t.c.closed_at if r.get('start') == 'close' and 'closed_at' in t.c else t.c.created_at
    cut = clock.now() - timedelta(days=365 * int(r.get('years') or 0))
    n = c.execute(sa.select(sa.func.count()).select_from(t).where(col <= cut)).scalar() or 0
    db.update(c, 'record_class', r['id'], {'due_n': n, 'scanned_at': clock.now()}, raw=True)
    if n:
        K.notify(c, 'qc', _tr('记录到期：{v} 有 {n} 条超过保存期限 {y} 年', v=r['name'], n=n, y=r.get('years') or 0), _tr('存储位置：{l}；销毁方式：{m}', l=r.get('location') or '—',
                                                                                                         m=_tr(DESTROY_T.get(r.get('destroy'), ''))),
                 link=f"/e/record_class?id={r['id']}")
    return n
