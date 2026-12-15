"""审核（内部体系 / 过程 / 产品、供应商准入 / 年度 / 过程、外部监督、客户审核）、不符合项（整改 → 验证关闭、转 CAPA / SCAR）、
管理评审（ISO 9001 9.3.2 评审输入自动汇总、决议起草、行动项跟踪）、分层审核月计划与审核日历。"""
from ..i18n import _tr
import calendar
from datetime import date, timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..db import clock
from ..schema import TABLES
from ..schema_qms_ext import AUDIT_T
from . import common as K

# 内置检查表（规则版；开了大模型会按审核范围再补充）：标准 → [(条款, 问题)]
CHECKLISTS = {
    'IATF 16949': [('4.4.1.2', '产品安全：是否识别了安全相关特性并有升级流程'), ('6.1.2.3', '应急计划是否覆盖关键设备、外供中断并定期演练'),
                   ('7.1.5.1.1', '量检具是否按计划校准、做了 MSA'), ('7.2.1', '特殊岗位人员是否有资质证据'), ('7.5.3.2.1', '质量记录保存期限是否满足客户要求'),
                   ('8.3.3.3', '特殊特性是否在 PFMEA、控制计划、作业指导书中一致标识'), ('8.5.1.1', '控制计划是否覆盖全部工序并有反应计划'),
                   ('8.5.6.1', '过程变更是否评估、验证并通知客户'), ('8.6.2', '全尺寸检验和功能试验是否按计划执行'), ('8.7.1.1', '让步接收是否得到客户授权'),
                   ('9.1.1.1', '制造过程的能力（Cpk）是否达到客户要求'), ('9.2.2.3', '制造过程审核是否覆盖所有班次'), ('10.2.3', '问题解决是否用规范的方法（8D）'),
                   ('10.2.4', '防错装置是否定期验证、失效有反应计划')],
    'ISO 9001': [('4.1', '是否识别了内外部因素并定期评审'), ('5.2', '质量方针是否传达并被理解'), ('6.1', '风险和机遇是否识别并有应对措施'),
                 ('6.2', '质量目标是否可测量、分解并跟踪'), ('7.1.5', '监视和测量资源是否受控'), ('7.2', '人员能力是否评价并有记录'), ('7.5', '成文信息是否受控'),
                 ('8.4', '外部提供的过程、产品是否受控'), ('8.7', '不合格输出是否标识、隔离并处置'), ('9.1.2', '顾客满意是否监视'), ('9.2', '内部审核是否按计划实施'),
                 ('9.3', '管理评审输入是否完整'), ('10.2', '不合格和纠正措施是否闭环')],
    'VDA 6.3': [('P2', '项目管理：是否有完整的项目计划和变更管理'), ('P3', '产品和过程开发的策划'), ('P4', '产品和过程开发的实现'), ('P5', '供方管理：是否评价并管控次级供方'),
                ('P6.1', '过程输入：来料是否按要求检验和储存'), ('P6.2', '过程管理：作业是否按控制计划执行'), ('P6.3', '人员是否有资质'),
                ('P6.4', '设备、工装是否满足要求并维护'), ('P6.5', '过程绩效指标是否设定并监控'), ('P6.6', '过程输出：产品是否防护、标识'), ('P7', '顾客关怀和满意度')],
    'product': [('尺寸', '关键尺寸是否全部在公差内'), ('外观', '外观是否符合限度样'), ('功能', '功能 / 气密试验是否合格'), ('标识', '标签、追溯码是否正确'),
                ('包装', '包装方式、数量是否符合包装规范')],
}


def _std_key(std, atype):
    if atype == 'product':
        return 'product'
    s = (std or '').upper()
    if 'VDA' in s or atype == 'supplier_process':
        return 'VDA 6.3'
    if '9001' in s and 'IATF' not in s:
        return 'ISO 9001'
    return 'IATF 16949'


def _kind(atype):
    return 'supplier' if (atype or '').startswith('supplier') else 'external' if atype in ('external', 'customer') else 'internal'


def refresh_audit(c, aid):
    a = db.get(c, 'qms_audit', aid)
    if not a:
        return
    fs = db.rows(c, 'audit_finding', audit=aid)
    cnt = {k: sum(1 for f in fs if f['severity'] == k) for k in ('major', 'minor', 'obs')}
    open_ = [f for f in fs if f['status'] != 'closed']
    text = _tr('{a}严重+{b}一般', a=cnt['major'], b=cnt['minor']) + (_tr('+{n}观察', n=cnt['obs']) if cnt['obs'] else '') if fs else _tr('无')
    cl = K.jl(a.get('checklist')) or []
    vals = {'kind': _kind(a.get('atype')), 'n_check': len(cl) if isinstance(cl, list) else 0, 'findings_text': text, 'n_open': len(open_),
            'rect': 'none' if not fs else 'doing' if open_ else 'closed'}
    if a['status'] == 'rectifying' and fs and not open_ and a.get('mr_approved'):
        vals['status'] = 'closed'
    db.update(c, 'qms_audit', aid, vals, raw=True)


@K.on_save('qms_audit')
def _au_saved(c, rid, user, op):
    refresh_audit(c, rid)


@action('qms_audit', 'gen_checklist')
def _au_checklist(c, a, body, user):
    from . import ai_qms
    items, by = ai_qms.audit_checklist(c, a, CHECKLISTS[_std_key(a.get('standard'), a.get('atype'))])
    db.update(c, 'qms_audit', a['id'], {'checklist': items}, raw=True)
    refresh_audit(c, a['id'])
    return {'msg': _tr('已生成检查表 {n} 项（{by}）', n=len(items), by=_tr('大模型补充') if by == 'ai' else _tr('标准条款'))}


@action('qms_audit', 'notify')
def _au_notify(c, a, body, user):
    K.need(a, 'plan')
    db.update(c, 'qms_audit', a['id'], {'status': 'notified', 'notify_date': a.get('notify_date') or K.today()}, raw=True)
    who = 'qc,manager' + (',purchaser' if _kind(a.get('atype')) == 'supplier' else '')
    sup = db.get(c, 'supplier', a['supplier']) if a.get('supplier') else None
    K.notify(c, who, _tr('审核通知 {code}：{t}', code=a['code'], t=_tr(AUDIT_T.get(a.get('atype'), a.get('atype') or ''))),
             _tr('范围：{s}；计划日期：{d}；组长：{l}', s=(sup or {}).get('name') or a.get('scope') or '—', d=a.get('plan_date') or '—', l=a.get('lead') or '—'),
             link=f"/e/qms_audit?id={a['id']}")
    return {'msg': _tr('已发审核通知')}


@action('qms_audit', 'start')
def _au_start(c, a, body, user):
    K.need(a, 'plan', 'notified')
    if not K.jl(a.get('checklist')):
        _au_checklist(c, a, {}, user)
    db.update(c, 'qms_audit', a['id'], {'status': 'ongoing', 'actual_date': a.get('actual_date') or K.today()}, raw=True)
    return {'msg': _tr('审核开始：在检查表里逐项填"ok"（true / false）和说明，完成后点"完成审核"')}


@action('qms_audit', 'finish')
def _au_finish(c, a, body, user):
    K.need(a, 'ongoing')
    cl = [x for x in (K.jl(a.get('checklist')) or []) if isinstance(x, dict)]
    answered = [x for x in cl if x.get('ok') in (True, False)]
    ng = [x for x in answered if x.get('ok') is False]
    have = {(f.get('clause') or '') for f in db.rows(c, 'audit_finding', audit=a['id'])}
    made = 0
    for x in ng:
        if (x.get('clause') or '') in have:
            continue
        db.insert(c, 'audit_finding', {'audit': a['id'], 'clause': x.get('clause'), 'description': (x.get('note') or x.get('q') or '')[:190],
                                       'severity': x.get('severity') if x.get('severity') in ('major', 'minor', 'obs') else 'minor',
                                       'due': K.today() + timedelta(days=30 if x.get('severity') != 'major' else 15), 'status': 'open'}, raw=True)
        made += 1
    score = round(sum(1 for x in answered if x.get('ok')) / len(answered) * 100, 1) if answered else None
    fs = db.rows(c, 'audit_finding', audit=a['id'])
    open_ = [f for f in fs if f['status'] != 'closed']
    db.update(c, 'qms_audit', a['id'], {'score': score, 'status': 'rectifying' if open_ else 'closed', 'actual_date': a.get('actual_date') or K.today()}, raw=True)
    if a.get('supplier'):
        _supplier_after_audit(c, a, score, fs)
    refresh_audit(c, a['id'])
    return {'msg': _tr('审核完成：检查 {n} 项，不符合 {k} 项，得分 {s}；新建不符合项 {m} 条', n=len(answered), k=len(ng), s=score if score is not None else '—', m=made)}


def _supplier_after_audit(c, a, score, fs):
    vals = {'audit_due': (K.as_date(a.get('actual_date')) or K.today()) + timedelta(days=365)}
    major = any(f['severity'] == 'major' for f in fs)
    if a.get('atype') == 'supplier_admission':
        vals['approval'] = 'approved' if (score or 0) >= 80 and not major else 'conditional' if (score or 0) >= 60 else 'disqualified'
    elif major or (score is not None and score < 70):
        vals['approval'] = 'conditional'
    db.update(c, 'supplier', a['supplier'], vals, raw=True)


@action('qms_audit', 'approve')
def _au_approve(c, a, body, user):
    K.need(a, 'rectifying', 'closed', 'ongoing')
    db.update(c, 'qms_audit', a['id'], {'mr_approved': True, 'mr_by': K.who(user)}, raw=True)
    refresh_audit(c, a['id'])
    return {'msg': _tr('管理代表已批准')}


@action('qms_audit', 'close')
def _au_close(c, a, body, user):
    K.need(a, 'rectifying', 'ongoing')
    open_ = [f for f in db.rows(c, 'audit_finding', audit=a['id']) if f['status'] != 'closed']
    if open_:
        raise HTTPException(409, _tr('还有 {n} 条不符合项没关闭', n=len(open_)))
    db.update(c, 'qms_audit', a['id'], {'status': 'closed', 'rect': 'closed'}, raw=True)
    return {'msg': _tr('审核已关闭')}


K.states('qms_audit', gen_checklist=['plan', 'notified', 'ongoing'], notify=['plan'], start=['plan', 'notified'], finish=['ongoing'],
         approve=['ongoing', 'rectifying', 'closed'], close=['ongoing', 'rectifying'])


# ───────────────────────── 不符合项 ─────────────────────────
def _fd_after(c, f):
    if f.get('audit'):
        refresh_audit(c, f['audit'])


@K.on_save('audit_finding')
def _fd_saved(c, rid, user, op):
    _fd_after(c, db.get(c, 'audit_finding', rid))


@action('audit_finding', 'submit_fix')
def _fd_fix(c, f, body, user):
    K.need(f, 'open', 'rectifying')
    corr = body.get('correction') or f.get('correction')
    if not (corr or '').strip():
        raise HTTPException(400, _tr('请填写纠正措施'))
    db.update(c, 'audit_finding', f['id'], {'correction': corr, 'cause': body.get('cause') or f.get('cause'), 'status': 'to_verify'}, raw=True)
    _fd_after(c, f)
    return {'msg': _tr('已提交整改，待验证')}


@action('audit_finding', 'verify_ok')
def _fd_ok(c, f, body, user):
    K.need(f, 'to_verify')
    db.update(c, 'audit_finding', f['id'], {'status': 'closed', 'verified_by': K.who(user), 'verify_note': body.get('note') or f.get('verify_note')}, raw=True)
    _fd_after(c, f)
    return {'msg': _tr('验证通过，已关闭')}


@action('audit_finding', 'verify_ng')
def _fd_ng(c, f, body, user):
    K.need(f, 'to_verify')
    db.update(c, 'audit_finding', f['id'], {'status': 'rectifying', 'verify_note': body.get('note') or ''}, raw=True)
    _fd_after(c, f)
    return {'msg': _tr('验证不通过，退回整改')}


@action('audit_finding', 'to_capa')
def _fd_capa(c, f, body, user):
    if f.get('report_8d'):
        raise HTTPException(409, _tr('已经转过 CAPA'))
    from . import improve
    rid = improve.capa_from(c, _tr('审核不符合项 {code}：{d}', code=f['code'], d=f['description']), 'audit', f['code'], owner=f.get('owner'))
    db.update(c, 'audit_finding', f['id'], {'report_8d': rid, 'status': 'rectifying' if f['status'] == 'open' else f['status']}, raw=True)
    return {'msg': _tr('已转 CAPA（8D）'), 'id': rid}


@action('audit_finding', 'to_scar')
def _fd_scar(c, f, body, user):
    if f.get('scar'):
        raise HTTPException(409, _tr('已经转过 SCAR'))
    a = db.get(c, 'qms_audit', f['audit']) if f.get('audit') else None
    sup = db.get(c, 'supplier', a['supplier']) if a and a.get('supplier') else None
    if not sup:
        raise HTTPException(400, _tr('来源审核没有供应商，不能转 SCAR'))
    from . import improve
    sid = improve.scar_from(c, sup['name'], _tr('审核 {a} 不符合项 {code}：{d}', a=a['code'], code=f['code'], d=f['description']), 'audit', f['code'],
                            severity='critical' if f['severity'] == 'major' else 'minor' if f['severity'] == 'obs' else 'major')
    db.update(c, 'audit_finding', f['id'], {'scar': sid, 'status': 'rectifying' if f['status'] == 'open' else f['status']}, raw=True)
    return {'msg': _tr('已向 {s} 发 SCAR', s=sup['name']), 'id': sid}


K.states('audit_finding', submit_fix=['open', 'rectifying'], verify_ok=['to_verify'], verify_ng=['to_verify'], to_capa=['open', 'rectifying'], to_scar=['open', 'rectifying'])
K.form('audit_finding', 'submit_fix', K.fld('cause', '原因分析', 'text'), K.fld('correction', '纠正措施', 'text'))
K.form('audit_finding', 'verify_ok', K.fld('note', '验证说明', 'text'))
K.form('audit_finding', 'verify_ng', K.fld('note', '不通过原因', 'text'))


# ───────────────────────── 管理评审 ─────────────────────────
def review_inputs(c, start, end) -> list:
    """ISO 9001 9.3.2 / IATF 9.3.2.1 的评审输入，按期间从系统里取数。每项 {key, name, ready, value, detail}。"""
    from . import metrics as MX
    days = max(1, (end - start).days)
    out = []

    def put(key, name, value, detail='', ready=True, flag=False):
        out.append({'key': key, 'name': _tr(name), 'ready': bool(ready), 'value': value, 'detail': detail, 'flag': bool(flag)})
    prev = db.rows(c, 'mgmt_review_action', TABLES['mgmt_review_action'].c.status == 'open')
    put('prev', '以往管理评审措施的状况', _tr('未完成 {n} 项', n=len(prev)), '; '.join(x['item'] for x in prev[:5]))
    rk = db.rows(c, 'risk_item', TABLES['risk_item'].c.status.notin_(('closed', 'mitigated')))
    hk = sum(1 for x in rk if x.get('level') in ('high', 'extreme'))
    put('context', '内外部因素与风险的变化', _tr('在管风险 {n} 项（高 / 极高 {h}）', n=len(rk), h=hk), flag=hk > 0)
    cm = MX.calc(c, 'complaint_count', days, end=end)
    sv = db.rows(c, 'satisfaction_survey', TABLES['satisfaction_survey'].c.overall.isnot(None))
    put('customer', '顾客满意和反馈', _tr('客诉 {n} 次；满意度调研 {k} 份，平均 {v}', n=int(cm['value'] or 0), k=len(sv),
                                       v=round(sum(x['overall'] for x in sv) / len(sv), 1) if sv else '—'))
    objs = db.rows(c, 'quality_objective')
    put('objectives', '质量目标的实现程度', _tr('目标 {n} 个：达标 {a}、需关注 {b}、未达标 {m}', n=len(objs), a=sum(1 for x in objs if x['status'] == 'met'),
                                             b=sum(1 for x in objs if x['status'] == 'watch'), m=sum(1 for x in objs if x['status'] == 'missed')), ready=bool(objs),
        flag=any(x['status'] == 'missed' for x in objs))
    fpy, ppm = MX.calc(c, 'fpy', days, end=end), MX.calc(c, 'customer_ppm', days, end=end)
    put('process', '过程绩效与产品符合性', _tr('一次合格率 {f}；不合格品 {n} 张；客户 PPM {p}', f=MX.fmt(fpy), n=int(MX.calc(c, 'ncr_count', days, end=end)['value'] or 0), p=MX.fmt(ppm)))
    r8 = TABLES['report_8d']
    n8 = c.execute(sa.select(sa.func.count()).select_from(r8).where(r8.c.created_at >= start)).scalar() or 0
    o8 = c.execute(sa.select(sa.func.count()).select_from(r8).where(r8.c.status != 'closed')).scalar() or 0
    put('nc', '不合格与纠正措施', _tr('期间新开 8D {n} 份，未关闭 {o} 份；8D 及时关闭率 {r}', n=n8, o=o8, r=MX.fmt(MX.calc(c, 'capa_ontime', days, end=end))), flag=o8 > 0)
    cs = db.rows(c, 'capability_study', TABLES['capability_study'].c.cpk.isnot(None))
    put('measure', '监视和测量结果', _tr('能力研究 {n} 项（Cpk < 1.33：{k} 项）；量具有效率 {g}', n=len(cs), k=sum(1 for x in cs if (x['cpk'] or 0) < 1.33),
                                     g=MX.fmt(MX.calc(c, 'gauge_ok', days, end=end))))
    au = TABLES['qms_audit']
    aus = db.rows(c, 'qms_audit', au.c.plan_date >= start, au.c.plan_date < end)
    put('audit', '审核结果', _tr('期间审核 {n} 次；发现项关闭率 {r}', n=len(aus), r=MX.fmt(MX.calc(c, 'audit_close', days, end=end))), ready=True)
    sp = db.rows(c, 'supplier', TABLES['supplier'].c.grade.isnot(None))
    put('supplier', '外部供方的绩效', _tr('评级供方 {n} 家：A {a} / B {b} / C {cc}；来料 PPM {p}', n=len(sp), a=sum(1 for x in sp if x['grade'] == 'A'),
                                       b=sum(1 for x in sp if x['grade'] == 'B'), cc=sum(1 for x in sp if x['grade'] in ('C', 'D')), p=MX.fmt(MX.calc(c, 'supplier_ppm', days, end=end))),
        flag=any(x['grade'] in ('C', 'D') for x in sp))
    sk = db.rows(c, 'skill', TABLES['skill'].c.qual_status.in_(('expiring', 'expired')))
    tp = db.rows(c, 'training_plan', TABLES['training_plan'].c.plan_date >= start, TABLES['training_plan'].c.plan_date < end)
    put('resource', '资源的充分性', _tr('期间培训 {n} 场；资质需复训 / 过期 {k} 人次', n=len(tp), k=len(sk)), flag=bool(sk))
    put('copq', '质量成本', _tr('质量损失 {v} 元', v=MX.fmt(MX.calc(c, 'copq_amount', days, end=end))))
    put('improve', '改进的机会', _tr('经验教训 {n} 条，横向展开中 {d} 条', n=len(db.rows(c, 'lesson_learned')), d=len(db.rows(c, 'lesson_learned', deploy_status='doing'))))
    return out


@action('mgmt_review', 'collect')
def _mr_collect(c, r, body, user):
    end = (K.as_date(r.get('period_to')) or K.today()) + timedelta(days=1)
    start = K.as_date(r.get('period_from')) or (end - timedelta(days=365 if r.get('rtype') == 'annual' else 90))
    items = review_inputs(c, start, end)
    ready = sum(1 for x in items if x['ready'])
    db.update(c, 'mgmt_review', r['id'], {'inputs': items, 'inputs_text': _tr('{a}/{b} 已齐套', a=ready, b=len(items)), 'period_from': start, 'period_to': end - timedelta(days=1),
                                          'status': 'ready' if r['status'] == 'plan' else r['status']}, raw=True)
    return {'msg': _tr('已汇总评审输入 {a}/{b}', a=ready, b=len(items))}


@action('mgmt_review', 'ai_draft')
def _mr_ai(c, r, body, user):
    if not K.jl(r.get('inputs')):
        _mr_collect(c, r, {}, user)
        r = db.get(c, 'mgmt_review', r['id'])
    from . import ai_qms
    text, acts, by = ai_qms.review_resolution(c, r)
    db.update(c, 'mgmt_review', r['id'], {'outputs': text, 'ai_generated': True}, raw=True)
    if not db.rows(c, 'mgmt_review_action', review=r['id']):
        for i, a in enumerate(acts, 1):
            db.insert(c, 'mgmt_review_action', {'review': r['id'], 'seq': i * 10, 'item': a['item'][:190], 'owner': a.get('owner'),
                                                'due': K.today() + timedelta(days=a.get('days') or 60), 'status': 'open'}, raw=True)
    refresh_review(c, r['id'])
    return {'msg': _tr('已起草评审决议和 {n} 项行动（{by}），评审会上确认后点"完成评审"', n=len(acts), by=_tr('大模型') if by == 'ai' else _tr('规则'))}


def refresh_review(c, rid):
    acts = db.rows(c, 'mgmt_review_action', review=rid)
    r = db.get(c, 'mgmt_review', rid)
    vals = {'n_actions': len(acts), 'n_open': sum(1 for a in acts if a['status'] == 'open')}
    if r['status'] == 'tracking' and acts and not vals['n_open']:
        vals['status'] = 'reviewed'
    db.update(c, 'mgmt_review', rid, vals, raw=True)


@action('mgmt_review', 'finish')
def _mr_finish(c, r, body, user):
    K.need(r, 'plan', 'ready')
    if not (r.get('outputs') or '').strip():
        raise HTTPException(400, _tr('请先填写评审输出 / 决议'))
    refresh_review(c, r['id'])
    r2 = db.get(c, 'mgmt_review', r['id'])
    db.update(c, 'mgmt_review', r['id'], {'status': 'tracking' if r2['n_open'] else 'reviewed', 'review_date': r.get('review_date') or K.today()}, raw=True)
    return {'msg': _tr('评审完成，{n} 项行动跟踪中', n=r2['n_open'])}


@action('mgmt_review', 'archive')
def _mr_archive(c, r, body, user):
    K.need(r, 'reviewed', 'tracking')
    refresh_review(c, r['id'])
    if db.get(c, 'mgmt_review', r['id'])['n_open']:
        raise HTTPException(409, _tr('还有行动项没完成'))
    db.update(c, 'mgmt_review', r['id'], {'status': 'archived'}, raw=True)
    return {'msg': _tr('已归档')}


@action('mgmt_review_action', 'done')
def _mra_done(c, a, body, user):
    db.update(c, 'mgmt_review_action', a['id'], {'status': 'done', 'result': body.get('result') or a.get('result')}, raw=True)
    refresh_review(c, a['review'])
    return {'msg': _tr('已完成')}


@K.on_save('mgmt_review_action')
def _mra_saved(c, rid, user, op):
    refresh_review(c, db.get(c, 'mgmt_review_action', rid)['review'])


K.states('mgmt_review', collect=['plan', 'ready'], ai_draft=['plan', 'ready'], finish=['plan', 'ready'], archive=['reviewed', 'tracking'])
K.states('mgmt_review_action', done=['open'])
K.form('mgmt_review_action', 'done', K.fld('result', '完成情况', 'text'))


# ───────────────────────── 分层审核月计划 / 审核日历 ─────────────────────────
LPA_DEFAULT = ['作业指导书是否在工位且为现行版本', '首件 / 巡检记录是否按频次填写', '量检具是否在校准有效期内', '防错装置是否按班点检',
               '不合格品是否标识、隔离', '5S 是否符合标准', '关键参数是否在工艺窗口内', '人员是否有上岗资质']
LPA_FREQ = {'1': 7, '2': 14, '3': 30}          # 层级 → 间隔天数（1 层每周、2 层每两周、3 层每月）


def lpa_plan(c, month: str, lines=None) -> dict:
    y, m = int(month[:4]), int(month[5:7])
    start, end = date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])
    lt = TABLES['line']
    lns = db.rows(c, 'line', *([lt.c.id.in_(lines)] if lines else []), order=lt.c.code)
    la = TABLES['lpa_audit']
    made = 0
    for ln in lns:
        for layer, gap in LPA_FREQ.items():
            last = db.rows(c, 'lpa_audit', la.c.layer == layer, la.c.status.in_(('done', 'closed')), order=la.c.id.desc(), limit=1)
            items = [{'q': x.get('q'), 'ok': None, 'note': ''} for x in (K.jl(last[0]['items']) or [])] if last else [{'q': _tr(q), 'ok': None, 'note': ''} for q in LPA_DEFAULT]
            d = start + timedelta(days=(0 - start.weekday()) % 7)          # 当月第一个周一起排
            while d <= end:
                if not db.rows(c, 'lpa_audit', la.c.line == ln['id'], la.c.layer == layer, la.c.plan_date == d, limit=1):
                    db.insert(c, 'lpa_audit', {'layer': layer, 'line': ln['id'], 'plan_date': d, 'items': items, 'n_items': len(items), 'status': 'plan'}, raw=True)
                    made += 1
                d += timedelta(days=gap)
    return {'created': made, 'lines': len(lns)}


def calendar_events(c, month: str) -> list:
    y, m = int(month[:4]), int(month[5:7])
    start, end = date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])
    ev = []

    def add(d, kind, title, link, state=''):
        d = K.as_date(d)
        if d and start <= d <= end:
            ev.append({'date': d.isoformat(), 'kind': kind, 'title': title, 'link': link, 'state': state})
    for a in db.rows(c, 'lpa_audit'):
        ln = db.get(c, 'line', a['line']) if a.get('line') else None
        add(a.get('audit_date') or a.get('plan_date'), 'lpa', _tr('LPA 第 {l} 层 {line}', l=a.get('layer') or '1', line=(ln or {}).get('code') or ''), f"/e/lpa_audit?id={a['id']}", a['status'])
    for a in db.rows(c, 'qms_audit'):
        add(a.get('actual_date') or a.get('plan_date'), 'audit', f"{a['code']} {a.get('scope') or ''}".strip(), f"/e/qms_audit?id={a['id']}", a['status'])
    for p in db.rows(c, 'contingency_plan'):
        add(p.get('next_drill'), 'drill', _tr('应急演练：{s}', s=p['scenario']), f"/e/contingency_plan?id={p['id']}", p['status'])
    for g in db.rows(c, 'gauge'):
        add(g.get('next_due'), 'gauge', _tr('量具校准：{c}', c=g['code']), '/iatf/gauges', g['status'])
    for t in db.rows(c, 'training_plan'):
        add(t.get('plan_date'), 'training', _tr('培训：{t}', t=t['topic']), f"/e/training_plan?id={t['id']}", t['status'])
    for r in db.rows(c, 'mgmt_review'):
        add(r.get('review_date'), 'review', _tr('管理评审：{t}', t=r['title']), f"/e/mgmt_review?id={r['id']}", r['status'])
    for s in db.rows(c, 'retained_sample'):
        add(s.get('next_review'), 'sample', _tr('留样复审：{n}', n=s['name']), f"/e/retained_sample?id={s['id']}", s['status'])
    for x in db.rows(c, 'reg_compliance'):
        add(x.get('expiry'), 'compliance', _tr('法规报告到期：{c}', c=x['code']), f"/e/reg_compliance?id={x['id']}", x['status'])
    ev.sort(key=lambda e: (e['date'], e['kind']))
    return ev
