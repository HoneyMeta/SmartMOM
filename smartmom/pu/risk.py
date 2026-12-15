"""准入与风险：准入申请（检查项、资料完整度、必检完成率、阻断项、现场稽核、会签、通过准入回写主档与品类认可）、现场稽核（质量的审核计划：
发现项分级计数、扣分、结论、闭环率、报告）、冻结与解冻（按环节拦截、影响分析、全面冻结同步主数据冻结、到期自动解冻）、黑名单（列入 / 解除、
回写主档、集团连坐、在途处置、留痕）。"""
import json
from datetime import timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action, view
from ..i18n import _tr
from ..schema import TABLES
from . import common as K
from .common import saved

# 标准准入检查项：(检查项, 归类, 必检, 要求资料, 归口部门, 不通过即阻断)
STD_ITEMS = [
    ('营业执照与统一社会信用代码', 'biz', True, '营业执照扫描件', '采购', True),
    ('近两年财务报表', 'finance', True, '审计报告或财务报表', '财务', False),
    ('质量体系认证（IATF 16949 / ISO 9001）', 'quality', True, '体系证书', '质量', True),
    ('关键工序与产能说明', 'tech', True, '工艺流程图、设备清单、产能表', '研发', False),
    ('环境与安全合规', 'env', False, '环评 / 排污许可、安全生产许可', '质量', False),
    ('合规承诺书（反商业贿赂）', 'biz', True, '签字盖章的承诺书', '采购', True),
    ('银行账户信息', 'finance', True, '开户许可证或银行回单', '财务', False),
]
SIGN_ROLES = 'buyer,qc,finance,engineer'


# ───────────────────────── 准入申请 ─────────────────────────
@saved('pu_onboard')
def _ob_saved(c, rid, user, op):
    onboard_recount(c, rid)


@saved('pu_onboard_item')
def _obi_saved(c, rid, user, op):
    x = db.get(c, 'pu_onboard_item', rid)
    if x['result'] in ('ok', 'fail') and not x.get('check_date'):
        db.update(c, 'pu_onboard_item', rid, {'check_date': K.today(), 'checker': x.get('checker') or K.who(user)}, raw=True)
    onboard_recount(c, x['onboard'])


def onboard_recount(c, oid):
    o = db.get(c, 'pu_onboard', oid)
    if not o:
        return
    ls = K.lines(c, 'pu_onboard_item', 'onboard', oid)
    n = len(ls)
    must = [x for x in ls if x.get('must')]
    must_ok = [x for x in must if x['result'] in ('ok', 'na')]
    fail = [x for x in ls if x['result'] == 'fail']
    block = [x for x in fail if x.get('blocker')]
    why = []
    if not must:
        why.append(_tr('还没有必检项'))
    elif len(must_ok) < len(must):
        why.append(_tr('必检项 {a}/{b} 已通过', a=len(must_ok), b=len(must)))
    if block:
        why.append(_tr('阻断项不通过：{v}', v=_tr('、').join(x['item'] for x in block[:3])))
    if o.get('need_audit') and o.get('audit_result') not in ('pass', 'conditional'):
        why.append(_tr('现场稽核未通过或未完成'))
    if o.get('need_sample') and o.get('sample_result') not in ('pass', 'conditional', 'na'):
        why.append(_tr('样品未认可'))
    K.quiet(c, 'pu_onboard', oid, {'n_items': n, 'n_received': sum(1 for x in ls if x.get('received')), 'n_must': len(must), 'n_must_ok': len(must_ok),
                                   'must_pct': round(len(must_ok) / len(must) * 100, 1) if must else None, 'n_fail': len(fail), 'n_block': len(block),
                                   'doc_pct': round(sum(1 for x in ls if x.get('received')) / n * 100, 1) if n else None, 'can_conclude': not why,
                                   'basis_text': _tr('；').join(why) or _tr('必检项全部通过、无阻断项，可出准入结论')})


def _ensure_supplier(c, o, user):
    """新供应商准入：主档还没有时按申请对象建一个草稿供应商（资格 = 试用）。"""
    if o.get('supplier'):
        return o['supplier']
    code = 'S-' + o['code']
    sid = (db.get(c, 'supplier', code=code) or {}).get('id')
    if not sid:
        vals = {'code': code, 'name': o['target_name'], 'tax_no': o.get('credit_code'), 'qual': 'trial', 'active': True}
        if 'md_status' in TABLES['supplier'].c:
            vals['md_status'] = 'draft'
        sid = db.insert(c, 'supplier', vals, raw=True)
    db.update(c, 'pu_onboard', o['id'], {'supplier': sid}, raw=True)
    K.refresh_supplier(c, sid)
    return sid


@action('pu_onboard', 'gen_items')
def _ob_items(c, o, body, user):
    have = {x['item'] for x in K.lines(c, 'pu_onboard_item', 'onboard', o['id'])}
    seq = K.next_seq(c, 'pu_onboard_item', 'onboard', o['id'])
    n = 0
    for i, (item, cat, must, doc, dept, blocker) in enumerate(STD_ITEMS):
        it = _tr(item)
        if it in have:
            continue
        db.insert(c, 'pu_onboard_item', {'onboard': o['id'], 'seq': seq, 'item_no': f'C{i + 1:02d}', 'item': it, 'cat': cat, 'must': must, 'doc_req': _tr(doc),
                                         'dept_name': _tr(dept), 'blocker': blocker, 'result': 'pending'}, raw=True)
        seq += 10
        n += 1
    sup = db.get(c, 'supplier', o['supplier']) if o.get('supplier') else None
    from . import master
    for ct in db.rows(c, 'pu_cert_type', status='active'):
        cats = [ln['category'] for ln in K.lines(c, 'pu_cert_type_cat', 'ctype', ct['id']) if ln.get('required')]
        if not (ct.get('required') or (sup and sup.get('category_ref') in cats)):
            continue
        it = _tr('证照：{n}', n=ct['name'])
        if it in have:
            continue
        vc = master.valid_cert(c, sup['id'], ct['id']) if sup else None
        db.insert(c, 'pu_onboard_item', {'onboard': o['id'], 'seq': seq, 'item_no': ct['code'], 'item': it, 'cat': 'quality' if ct['big'] in ('system', 'product') else 'biz',
                                         'must': True, 'doc_req': ct['name'], 'cert_type': ct['id'], 'blocker': bool(ct.get('block_order')), 'received': bool(vc),
                                         'result': 'ok' if vc and vc.get('verify') == 'ok' else 'pending', 'note': vc['cert_no'] if vc else ''}, raw=True)
        seq += 10
        n += 1
    onboard_recount(c, o['id'])
    return {'msg': _tr('已带出 {n} 个检查项', n=n)}


@action('pu_onboard', 'submit')
def _ob_submit(c, o, body, user):
    _ensure_supplier(c, o, user)
    if not K.lines(c, 'pu_onboard_item', 'onboard', o['id']):
        _ob_items(c, db.get(c, 'pu_onboard', o['id']), {}, user)
    db.update(c, 'pu_onboard', o['id'], {'status': 'submitted', 'stage': 'doc'}, raw=True)
    onboard_recount(c, o['id'])
    return {'msg': _tr('已提交：进入资料审核')}


@action('pu_onboard', 'arrange_audit')
def _ob_audit(c, o, body, user):
    sid = _ensure_supplier(c, o, user)
    d = K.as_date(body.get('date')) or K.today() + timedelta(days=7)
    if o.get('audit') and db.get(c, 'qms_audit', o['audit']):
        db.update(c, 'qms_audit', o['audit'], {'plan_date': d}, raw=True)
        aid = o['audit']
    else:
        aid = db.insert(c, 'qms_audit', {'atype': 'supplier_admission', 'kind': 'supplier', 'supplier': sid, 'plan_date': d, 'lead': body.get('lead') or K.who(user),
                                         'scope': _tr('准入稽核：{n}', n=o['target_name']), 'status': 'plan', 'pu_onboard': o['id'], 'pu_pass_line': 80, 'pu_mode': 'onsite'})
    db.update(c, 'pu_onboard', o['id'], {'audit': aid, 'audit_date': d, 'stage': 'audit', 'need_audit': True}, raw=True)
    onboard_recount(c, o['id'])
    return {'msg': _tr('已安排现场稽核 {c}（{d}）', c=K.label(c, 'qms_audit', aid), d=d), 'id': aid}


@action('pu_onboard', 'countersign')
def _ob_sign(c, o, body, user):
    onboard_recount(c, o['id'])
    o = db.get(c, 'pu_onboard', o['id'])
    if not o.get('can_conclude'):
        raise HTTPException(409, _tr('还不能出准入结论：{w}', w=o.get('basis_text') or ''))
    db.update(c, 'pu_onboard', o['id'], {'status': 'signing', 'stage': 'sign'}, raw=True)
    for role in SIGN_ROLES.split(','):
        K.notify(c, _tr('准入会签：{n}（{c}）', n=o['target_name'], c=o['code']), _tr('会签部门：{d}', d=o.get('sign_depts') or ''), role=role, link=f"/e/pu_onboard?id={o['id']}")
    return {'msg': _tr('已提交会签')}


@action('pu_onboard', 'approve')
def _ob_approve(c, o, body, user):
    sid = _ensure_supplier(c, o, user)
    res = body.get('sign_result') or 'agree'
    today = K.today()
    db.update(c, 'pu_onboard', o['id'], {'status': 'approved', 'stage': 'done', 'sign_result': res, 'done_date': today,
                                         'cycle_days': (today - o['apply_date']).days if o.get('apply_date') else None,
                                         'remark': ((o.get('remark') or '') + (' ' + body['note'] if body.get('note') else '')).strip()}, raw=True)
    s = db.get(c, 'supplier', sid)
    vals = {'qual': 'approved', 'active': True}
    if 'strategy' in s and o.get('grade'):
        vals['strategy'] = o['grade']
    if o['otype'] == 'resume' and s.get('pu_special') not in (None, 'none'):
        vals['pu_special'] = 'watch'
    db.update(c, 'supplier', sid, vals, raw=True)
    if s.get('md_status') in ('draft', 'review'):
        from ..mdm import common as MC
        MC.publish(c, 'supplier', sid, user)
    t = TABLES['pu_cat_supply']
    cs = db.rows(c, 'pu_cat_supply', t.c.supplier == sid, t.c.category == o['category'], limit=1)
    vt = today.replace(year=today.year + 1)
    if cs:
        db.update(c, 'pu_cat_supply', cs[0]['id'], {'status': 'valid', 'valid_to': max(cs[0].get('valid_to') or today, vt), 'onboard': o['id'], 'qual_no': o['code']}, raw=True)
        cid = cs[0]['id']
    else:
        cid = db.insert(c, 'pu_cat_supply', {'category': o['category'], 'supplier': sid, 'status': 'valid', 'valid_from': today, 'valid_to': vt, 'onboard': o['id'],
                                             'qual_no': o['code'], 'fa_result': 'pass' if o.get('sample_result') == 'pass' else None}, raw=True)
    from . import master
    master._link(c, db.get(c, 'pu_cat_supply', cid))
    K.refresh_supplier(c, sid)
    return {'msg': _tr('已通过准入：供应商资格 = 合格，品类认可 {c} 有效期至 {d}', c=K.label(c, 'pu_cat_supply', cid), d=vt)}


@action('pu_onboard', 'reject')
def _ob_reject(c, o, body, user):
    K.need((body.get('reason') or '').strip(), _tr('请填写驳回原因'))
    db.update(c, 'pu_onboard', o['id'], {'status': 'rejected', 'stage': 'rejected', 'reject_reason': body['reason'].strip(), 'done_date': K.today()}, raw=True)
    return {'msg': _tr('已驳回')}


@action('pu_onboard', 'void')
def _ob_void(c, o, body, user):
    db.update(c, 'pu_onboard', o['id'], {'status': 'void'}, raw=True)
    return {'msg': _tr('已作废')}


# ───────────────────────── 现场稽核（质量的审核计划） ─────────────────────────
def _deducts(c):
    vals = [K.num(x) for x in K.split_list(K.p(c, 'pu_audit_deduct'))] + [10, 3, 0]
    return {'major': vals[0], 'minor': vals[1], 'obs': vals[2]}


def audit_score(c, aid):
    """供应商稽核的评分与结论：发现项按等级计数、扣分（发现项没填扣分时按参数）、得分（检查表得分；没有时 100 − 扣分）、结论、闭环率、报告号、下次稽核日。"""
    a = db.get(c, 'qms_audit', aid)
    if not a:
        return None
    fs = db.rows(c, 'audit_finding', audit=aid)
    dd = _deducts(c)
    n = {k: sum(1 for f in fs if f['severity'] == k) for k in ('major', 'minor', 'obs')}
    ded = K.r2(sum(K.num(f.get('pu_deduct')) or dd.get(f['severity'], 0) for f in fs))
    score = a['score'] if a.get('score') is not None else max(0.0, 100 - ded)
    line = K.num(a.get('pu_pass_line'), 80)
    if a['status'] in ('plan', 'notified'):
        concl = 'recheck'
    elif n['major'] and K.on(c, 'pu_audit_veto'):
        concl = 'veto'
    elif score >= line and not n['major']:
        concl = 'pass'
    elif score >= line - 10:
        concl = 'conditional'
    else:
        concl = 'fail'
    rect = [f for f in fs if f.get('scar') or f.get('report_8d')]
    closed = [f for f in fs if f['status'] == 'closed']
    vals = {'pu_n_major': n['major'], 'pu_n_minor': n['minor'], 'pu_n_obs': n['obs'], 'pu_n_find': len(fs), 'pu_deduct': ded, 'pu_conclusion': concl,
            'pu_n_rect': len(rect), 'pu_n_closed': len(closed), 'pu_n_open': len(fs) - len(closed), 'pu_close_pct': round(len(closed) / len(fs) * 100, 1) if fs else None,
            'pu_report_no': a.get('pu_report_no') or 'RPT-' + a['code']}
    if a.get('score') is None and a['status'] not in ('plan', 'notified'):
        vals['score'] = score
    if not a.get('pu_risk'):
        vals['pu_risk'] = {'veto': 'extreme', 'fail': 'high', 'conditional': 'mid'}.get(concl, 'low')
    if not a.get('pu_next_date') and a.get('actual_date'):
        vals['pu_next_date'] = a['actual_date'] + timedelta(days={'supplier_flight': 180}.get(a.get('atype'), 365))
    if not a.get('pu_rect_due') and len(fs) > len(closed):
        vals['pu_rect_due'] = (a.get('actual_date') or K.today()) + timedelta(days=15 if n['major'] else 30)
    K.quiet(c, 'qms_audit', aid, vals)
    if a.get('pu_onboard'):
        o = db.get(c, 'pu_onboard', a['pu_onboard'])
        if o and o['status'] in ('submitted', 'signing'):
            K.quiet(c, 'pu_onboard', o['id'], {'audit_result': concl if concl != 'recheck' else None,
                                               **({'stage': 'sample'} if concl in ('pass', 'conditional') and o.get('need_sample') and not o.get('sample_result') else {})})
            onboard_recount(c, o['id'])
    return db.get(c, 'qms_audit', aid)


@action('qms_audit', 'pu_score')
def _au_score(c, a, body, user):
    K.need(a.get('kind') == 'supplier' or a.get('supplier'), _tr('只有供应商稽核可以按采购口径评分'))
    a = audit_score(c, a['id'])
    return {'msg': _tr('得分 {s:g}，扣分 {d:g}，严重 {m} / 一般 {n} / 观察 {o}，结论“{c}”', s=a['score'] or 0, d=a['pu_deduct'] or 0, m=a['pu_n_major'], n=a['pu_n_minor'],
                       o=a['pu_n_obs'], c=K.enum_label('qms_audit', 'pu_conclusion', a['pu_conclusion']))}


@action('qms_audit', 'pu_report')
def _au_report(c, a, body, user):
    a = audit_score(c, a['id']) or a
    out = [_tr('供应商现场稽核报告 {no}', no=a.get('pu_report_no') or a['code']),
           _tr('供应商：{s}；类型：{t}；方式：{m}；日期：{d}；组长：{l}', s=K.sup_label(c, a.get('supplier')), t=K.enum_label('qms_audit', 'atype', a.get('atype')),
               m=K.enum_label('qms_audit', 'pu_mode', a.get('pu_mode')), d=a.get('actual_date') or a.get('plan_date') or '', l=a.get('lead') or ''),
           _tr('得分 {s}（及格线 {p}），扣分 {d}；结论：{c}', s=a.get('score'), p=a.get('pu_pass_line'), d=a.get('pu_deduct'), c=K.enum_label('qms_audit', 'pu_conclusion', a.get('pu_conclusion'))),
           _tr('发现项：严重 {m}，一般 {n}，观察 {o}；已闭环 {k}/{t}', m=a.get('pu_n_major'), n=a.get('pu_n_minor'), o=a.get('pu_n_obs'), k=a.get('pu_n_closed'), t=a.get('pu_n_find')), '']
    for f in db.rows(c, 'audit_finding', audit=a['id']):
        out.append(f"- {f['code']} [{K.enum_label('audit_finding', 'severity', f['severity'])}] {f.get('clause') or ''} {f['description']}"
                   + (_tr('（扣 {d:g}）', d=f['pu_deduct']) if f.get('pu_deduct') else '') + f" · {K.enum_label('audit_finding', 'status', f['status'])}")
    if a.get('pu_rect_due'):
        out.append(_tr('整改要求完成日：{d}；下次稽核日：{n}', d=a['pu_rect_due'], n=a.get('pu_next_date') or '—'))
    return {'msg': _tr('稽核报告'), 'text': '\n'.join(out)}


def on_audit_action(c, entity, row, act, body, user, res):
    """质量的审核计划完成 / 批准 / 关闭后、不符合项状态变化后：供应商稽核自动重算采购口径的评分与结论。"""
    if entity == 'qms_audit' and act in ('finish', 'approve', 'close', 'start') and row.get('supplier'):
        audit_score(c, row['id'])
    elif entity == 'audit_finding' and row.get('audit'):
        a = db.get(c, 'qms_audit', row['audit'])
        if a and a.get('supplier'):
            audit_score(c, a['id'])


@saved('audit_finding')
def _fd_saved(c, rid, user, op):
    f = db.get(c, 'audit_finding', rid)
    a = db.get(c, 'qms_audit', f['audit']) if f.get('audit') else None
    if a and a.get('supplier') and a['status'] not in ('plan', 'notified'):
        audit_score(c, a['id'])


@view('qms_audit', 'pu_major', '有严重不符合')
def _v_au_major(t):
    return sa.func.coalesce(t.c.pu_n_major, 0) > 0


@view('qms_audit', 'pu_todo', '待稽核')
def _v_au_todo(t):
    return t.c.status.in_(('plan', 'notified'))


# ───────────────────────── 冻结与解冻 ─────────────────────────
@saved('pu_freeze')
def _fz_saved(c, rid, user, op):
    f = db.get(c, 'pu_freeze', rid)
    vals = {}
    if op == 'create':
        vals.update(applicant=f.get('applicant') or K.who(user), apply_date=f.get('apply_date') or K.today())
    end = f.get('released_date') or (K.today() if f['status'] == 'frozen' else None)
    if end and f.get('eff_date'):
        vals['days'] = (end - f['eff_date']).days
    K.quiet(c, 'pu_freeze', rid, vals)
    if op == 'create' or not K.lines(c, 'pu_freeze_line', 'freeze', rid):
        analyze(c, rid)


def analyze(c, fid):
    """影响分析：按冻结范围列出受阻环节、系统卡点、在途单据数 / 金额；受影响的合格品类。"""
    f = db.get(c, 'pu_freeze', fid)
    sid = f['supplier']
    po, rc, inv, pr, asn = (TABLES[x] for x in ('purchase_order', 'purchase_receipt', 'ap_invoice', 'pu_pay_req', 'pu_asn'))
    pos = K.open_pos(c, sid)
    docs = {'order': (len(pos), sum(p['total'] or 0 for p in pos))}
    rs = db.rows(c, 'pu_asn', asn.c.supplier == sid, asn.c.status.in_(('draft', 'confirmed'))) + db.rows(c, 'purchase_receipt', rc.c.supplier == sid, rc.c.status.in_(('draft', 'inspecting')))
    docs['delivery'] = (len(rs), sum(x.get('total') or 0 for x in rs if 'total' in x))
    un = [x for x in db.rows(c, 'purchase_receipt', rc.c.supplier == sid, rc.c.status == 'done') if (x['total'] or 0) - (x['invoiced'] or 0) > 0.005]
    docs['invoice'] = (len(un), sum((x['total'] or 0) - (x['invoiced'] or 0) for x in un))
    ivs = db.rows(c, 'ap_invoice', inv.c.supplier == sid, inv.c.status.in_(('open', 'partial')))
    reqs = db.rows(c, 'pu_pay_req', pr.c.supplier == sid, pr.c.status.in_(('submitted', 'approved')))
    docs['payment'] = (len(ivs) + len(reqs), sum((x['total'] or 0) - (x['paid'] or 0) for x in ivs))
    st, en = K.today().replace(day=1), K.today() + timedelta(days=1)
    cur = db.rows(c, 'purchase_receipt', rc.c.supplier == sid, rc.c.status == 'done', rc.c.receive_date >= st, rc.c.receive_date < en)
    docs['posting'] = (len(cur), sum(x['total'] or 0 for x in cur))
    steps = K.SCOPE_STEPS.get(f['scope'], [])
    have = {x['step']: x for x in K.lines(c, 'pu_freeze_line', 'freeze', fid)}
    for i, stp in enumerate(K.SCOPE_STEPS['all']):
        n, amt = docs.get(stp, (0, 0))
        vals = {'blocked': stp in steps, 'checkpoint': _tr(K.CHECKPOINT[stp]), 'n_docs': n, 'amount': K.r2(amt)}
        if stp in have:
            K.quiet(c, 'pu_freeze_line', have[stp]['id'], vals)
        elif stp in steps:
            db.insert(c, 'pu_freeze_line', {'freeze': fid, 'seq': (i + 1) * 10, 'step': stp, **vals, 'dispose': 'hold' if stp == 'order' else 'keep'}, raw=True)
    t = TABLES['pu_cat_supply']
    cats = db.rows(c, 'pu_cat_supply', t.c.supplier == sid, t.c.status.in_(('valid', 'expiring')))
    K.quiet(c, 'pu_freeze', fid, {'open_po': len(pos), 'open_amt': K.r2(sum(p['total'] or 0 for p in pos)), 'n_blocked': len(steps),
                                  'blocked_text': _tr('、').join(_tr(K.STEP_LABEL[s]) for s in steps), 'n_cats': len(cats),
                                  'cats_text': _tr('、').join(K.label(c, 'material_category', x['category']) for x in cats)[:190]})
    return db.get(c, 'pu_freeze', fid)


@action('pu_freeze', 'analyze')
def _fz_analyze(c, f, body, user):
    f = analyze(c, f['id'])
    return {'msg': _tr('受阻 {n} 个环节；在途订单 {p} 张、金额 {a:,.2f}；受影响品类 {k} 个', n=f['n_blocked'], p=f['open_po'], a=f['open_amt'] or 0, k=f['n_cats'])}


@action('pu_freeze', 'submit')
def _fz_submit(c, f, body, user):
    db.update(c, 'pu_freeze', f['id'], {'status': 'submitted'}, raw=True)
    return {'msg': _tr('已提交审批')}


@action('pu_freeze', 'approve')
def _fz_approve(c, f, body, user):
    db.update(c, 'pu_freeze', f['id'], {'status': 'approved', 'approver': K.who(user), 'approve_date': K.today()}, raw=True)
    if f['eff_date'] and f['eff_date'] <= K.today():
        return {'msg': _tr('已审核并') + execute(c, db.get(c, 'pu_freeze', f['id']), user)}
    return {'msg': _tr('已审核，{d} 生效', d=f['eff_date'])}


def execute(c, f, user=None) -> str:
    sid = f['supplier']
    vals = {'status': 'frozen'}
    s = db.get(c, 'supplier', sid)
    if f['scope'] == 'all' and K.on(c, 'pu_freeze_md') and s.get('md_status') in (None, 'published'):
        db.update(c, 'supplier', sid, {'md_status': 'frozen'}, raw=True)
        vals['md_frozen'] = True
    db.update(c, 'pu_freeze', f['id'], vals, raw=True)
    for ln in K.lines(c, 'pu_freeze_line', 'freeze', f['id']):
        db.update(c, 'pu_freeze_line', ln['id'], {'eff_date': K.today()}, raw=True)
    n_cancel = 0
    if f['scope'] in ('order', 'all') and K.on(c, 'pu_freeze_po_hold'):
        n_cancel = _cancel_drafts(c, sid, user)
    K.refresh_supplier(c, sid)
    K.notify(c, _tr('供应商已冻结：{s}（{sc}）', s=K.sup_label(c, sid), sc=K.enum_label('pu_freeze', 'scope', f['scope'])), f.get('reason') or '', role='buyer',
             link=f"/e/pu_freeze?id={f['id']}", level='warn')
    return _tr('执行冻结（{sc}）', sc=K.enum_label('pu_freeze', 'scope', f['scope'])) + (_tr('，取消草稿订单 {n} 张', n=n_cancel) if n_cancel else '')


def _cancel_drafts(c, sid, user):
    t = TABLES['purchase_order']
    n = 0
    for po in db.rows(c, 'purchase_order', t.c.supplier == sid, t.c.status == 'draft'):
        for ln in K.lines(c, 'po_line', 'purchase_order', po['id']):
            db.update(c, 'po_line', ln['id'], {'status': 'cancelled'}, raw=True)
        db.update(c, 'purchase_order', po['id'], {'status': 'cancelled', 'remark': ((po.get('remark') or '') + ' ' + _tr('[供应商冻结，自动取消]')).strip()}, raw=True)
        try:
            from .. import docflow
            docflow.release(c, 'purchase_order', po['id'])
        except Exception:   # noqa: BLE001
            pass
        n += 1
    return n


@action('pu_freeze', 'execute')
def _fz_execute(c, f, body, user):
    return {'msg': _tr('已') + execute(c, f, user)}


@action('pu_freeze', 'release_req')
def _fz_release_req(c, f, body, user):
    db.update(c, 'pu_freeze', f['id'], {'status': 'releasing', 'release_note': (body.get('reason') or '')[:190]}, raw=True)
    return {'msg': _tr('已登记解冻申请')}


def release(c, f, user=None, auto=False, note=''):
    today = K.today()
    db.update(c, 'pu_freeze', f['id'], {'status': 'auto_released' if auto else 'released', 'released_date': today, 'reviewer': K.who(user) if user else _tr('系统'),
                                        'review_date': today, 'days': (today - f['eff_date']).days if f.get('eff_date') else None,
                                        'release_note': (note or f.get('release_note') or '')[:190]}, raw=True)
    for ln in K.lines(c, 'pu_freeze_line', 'freeze', f['id']):
        db.update(c, 'pu_freeze_line', ln['id'], {'rel_date': today}, raw=True)
    if f.get('md_frozen'):
        _md_restore(c, f['supplier'])
    K.refresh_supplier(c, f['supplier'])


def _md_restore(c, sid):
    """自己冻结的主数据档案：没有别的全面冻结 / 黑名单时恢复为已发布。"""
    ft, bt = TABLES['pu_freeze'], TABLES['pu_blacklist']
    if db.rows(c, 'pu_freeze', ft.c.supplier == sid, ft.c.status == 'frozen', ft.c.scope == 'all', limit=1):
        return
    if db.rows(c, 'pu_blacklist', bt.c.supplier == sid, bt.c.stage.in_(('active', 'lifting')), limit=1):
        return
    s = db.get(c, 'supplier', sid)
    if s and s.get('md_status') == 'frozen':
        db.update(c, 'supplier', sid, {'md_status': 'published'}, raw=True)


@action('pu_freeze', 'release')
def _fz_release(c, f, body, user):
    release(c, f, user, note=body.get('note') or '')
    return {'msg': _tr('已解冻')}


@action('pu_freeze', 'notify')
def _fz_notify(c, f, body, user):
    title = _tr('供应商冻结通知 {c}', c=f['code'])
    txt = _tr('冻结范围：{s}；原因：{r}；生效日期：{d}；解冻条件：{u}', s=K.enum_label('pu_freeze', 'scope', f['scope']), r=f.get('reason') or '', d=f.get('eff_date'),
              u=f.get('release_cond') or '')
    if f['status'] in ('released', 'auto_released'):
        title, txt = _tr('供应商解冻通知 {c}', c=f['code']), _tr('已于 {d} 解冻', d=f.get('released_date'))
    n = K.notify_supplier(c, f['supplier'], 'freeze', title, txt, link=f"/e/pu_freeze?id={f['id']}")
    db.update(c, 'pu_freeze', f['id'], {'notified': True}, raw=True)
    return {'msg': _tr('已通知供应商联系人 {n} 人', n=n)}


@action('pu_freeze', 'void')
def _fz_void(c, f, body, user):
    db.update(c, 'pu_freeze', f['id'], {'status': 'void'}, raw=True)
    return {'msg': _tr('已作废')}


def auto_freeze(c, supplier, scope, reason_cat, reason, trigger) -> bool:
    """系统自动冻结（证照过期等）：同一触发单据只冻结一次。"""
    t = TABLES['pu_freeze']
    if db.rows(c, 'pu_freeze', t.c.supplier == supplier, t.c.trigger_doc == trigger, t.c.status.in_(('approved', 'frozen', 'releasing')), limit=1):
        return False
    scope = scope if scope in K.SCOPE_STEPS else 'order'
    fid = db.insert(c, 'pu_freeze', {'supplier': supplier, 'scope': scope, 'reason_cat': reason_cat, 'reason': reason, 'risk': 'high', 'priority': 'high',
                                     'eff_date': K.today(), 'release_cond': _tr('补齐有效证照并核验通过'), 'trigger_doc': trigger, 'status': 'approved',
                                     'applicant': _tr('系统'), 'apply_date': K.today(), 'approver': _tr('系统（准入冻结策略）'), 'approve_date': K.today(), 'auto_made': True})
    analyze(c, fid)
    execute(c, db.get(c, 'pu_freeze', fid))
    return True


def freeze_job(c):
    t = TABLES['pu_freeze']
    n = 0
    for f in db.rows(c, 'pu_freeze', t.c.status == 'approved', t.c.eff_date <= K.today()):
        execute(c, f)
        n += 1
    for f in db.rows(c, 'pu_freeze', t.c.status == 'frozen', t.c.auto_release.is_(True), t.c.exp_date < K.today()):
        release(c, f, auto=True, note=_tr('到期自动解冻'))
        n += 1
    return n


@view('pu_freeze', 'pu_released', '已解冻')
def _v_fz_rel(t):
    return t.c.status.in_(('released', 'auto_released'))


@view('pu_freeze', 'pu_open_po', '影响在途订单')
def _v_fz_open(t):
    return sa.func.coalesce(t.c.open_po, 0) > 0


# ───────────────────────── 黑名单 ─────────────────────────
def bl_log(c, bl_id, step, act, basis='', state='', user=None, files=None):
    t = TABLES['pu_blacklist_log']
    last = db.rows(c, 'pu_blacklist_log', t.c.bl == bl_id, order=t.c.id.desc(), limit=1)
    now = db.clock.now()
    gap = round((now - last[0]['time']).total_seconds() / 86400, 1) if last and last[0].get('time') else None
    db.insert(c, 'pu_blacklist_log', {'bl': bl_id, 'seq': K.next_seq(c, 'pu_blacklist_log', 'bl', bl_id), 'step': step, 'time': now, 'who': K.who(user), 'act': act,
                                      'basis': basis, 'state': state, 'gap_days': gap, 'files': files}, raw=True)


@saved('pu_blacklist')
def _bl_saved(c, rid, user, op):
    b = db.get(c, 'pu_blacklist', rid)
    s = db.get(c, 'supplier', b['supplier']) or {}
    pos = K.open_pos(c, b['supplier'])
    t = TABLES['pu_cat_supply']
    cats = [x['category'] for x in db.rows(c, 'pu_cat_supply', t.c.supplier == b['supplier'])]
    alt = len({x['supplier'] for x in db.rows(c, 'pu_cat_supply', t.c.category.in_(cats or [-1]), t.c.supplier != b['supplier'], t.c.status.in_(('valid', 'expiring')))})
    vals = {'grade_text': K.enum_label('supplier', 'strategy', s.get('strategy')) if s.get('strategy') else '', 'spend_12m': K.spend(c, b['supplier']), 'alt_n': alt,
            'open_po': len(pos), 'open_amt': K.r2(sum(p['total'] or 0 for p in pos))}
    if op == 'create':
        vals['apply_date'] = K.today()
        bl_log(c, rid, _tr('发起列入'), _tr('登记'), b.get('basis_doc') or '', _tr('草稿'), user)
    K.quiet(c, 'pu_blacklist', rid, vals)


@action('pu_blacklist', 'cite')
def _bl_cite(c, b, body, user):
    s = db.get(c, 'supplier', b['supplier']) or {}
    st = TABLES['scar']
    scars = db.rows(c, 'scar', st.c.supplier.in_([s.get('name') or '-', s.get('code') or '-']))
    open_ = [x for x in scars if x['status'] not in ('verified', 'closed')]
    at = TABLES['qms_audit']
    bad = db.rows(c, 'qms_audit', at.c.supplier == b['supplier'], at.c.pu_conclusion.in_(('fail', 'veto')))
    vals = {'n_scar': len(scars), 'n_scar_open': len(open_)}
    if not (b.get('basis_doc') or '').strip():
        vals['basis_doc'] = (scars[-1]['code'] if scars else bad[-1]['code'] if bad else '')
    db.update(c, 'pu_blacklist', b['id'], vals, raw=True)
    bl_log(c, b['id'], _tr('引用事故与稽核'), _tr('引用'), _tr('SCAR {n} 张（未闭环 {o}），不通过的稽核 {a} 次', n=len(scars), o=len(open_), a=len(bad)), _tr('已引用'), user)
    return {'msg': _tr('已引用：SCAR {n} 张（未闭环 {o}），不通过的稽核 {a} 次', n=len(scars), o=len(open_), a=len(bad))}


@action('pu_blacklist', 'submit')
def _bl_submit(c, b, body, user):
    db.update(c, 'pu_blacklist', b['id'], {'stage': 'approving'}, raw=True)
    bl_log(c, b['id'], _tr('提交集团审批'), _tr('提交'), b.get('approve_level') or '', _tr('待集团审批'), user)
    return {'msg': _tr('已提交集团审批')}


def _members(c, sid):
    s = db.get(c, 'supplier', sid) or {}
    t = TABLES['supplier']
    root = s.get('parent_ref') or sid
    return [x['id'] for x in db.rows(c, 'supplier', (t.c.parent_ref == root) | (t.c.id == root)) if x['id'] != sid]


@action('pu_blacklist', 'approve')
def _bl_approve(c, b, body, user):
    today = K.today()
    exp = None
    if b['ltype'] == 'limited':
        m = int(b.get('months') or 36)
        y, mo = divmod(today.month - 1 + m, 12)
        exp = today.replace(year=today.year + y, month=mo + 1, day=min(today.day, 28))
    sid = b['supplier']
    s = db.get(c, 'supplier', sid)
    sv = {'qual': 'blocked', 'pu_black': True}
    if 'strategy' in s:
        sv['strategy'] = 'phase_out'
    md = bool(K.on(c, 'pu_freeze_md') and s.get('md_status') in (None, 'published'))
    if md:
        sv['md_status'] = 'frozen'
    old = {'qual': s.get('qual'), 'strategy': s.get('strategy'), 'md': md}
    db.update(c, 'supplier', sid, sv, raw=True)
    linked = []
    if b.get('group_link'):
        for mid in _members(c, sid):
            m = db.get(c, 'supplier', mid)
            if m.get('qual') != 'blocked':
                db.update(c, 'supplier', mid, {'qual': 'blocked'}, raw=True)
                linked.append(mid)
            K.refresh_supplier(c, mid)
    n_cancel = _cancel_drafts(c, sid, user) if b.get('dispose') == 'cancel' else 0
    db.update(c, 'pu_blacklist', b['id'], {'stage': 'active', 'eff_date': today, 'expire_date': exp, 'can_lift_date': exp, 'approver': K.who(user), 'approve_date': today,
                                           'written_back': True, 'n_linked': len(linked)}, raw=True)
    bl_log(c, b['id'], _tr('审批生效'), _tr('列入'), b.get('approve_level') or '', _tr('生效中'), user, files={'old': old, 'linked': linked})
    K.refresh_supplier(c, sid)
    K.notify(c, _tr('供应商列入黑名单：{s}', s=K.sup_label(c, sid)), b.get('reason') or '', role='buyer', link=f"/e/pu_blacklist?id={b['id']}", level='warn')
    return {'msg': _tr('已生效：主档资格 = 停用，禁止交易') + (_tr('；集团连坐 {n} 家', n=len(linked)) if linked else '') + (_tr('；取消草稿订单 {n} 张', n=n_cancel) if n_cancel else '')}


@action('pu_blacklist', 'lift_req')
def _bl_lift_req(c, b, body, user):
    if b['ltype'] == 'permanent':
        raise HTTPException(409, _tr('永久列入的黑名单不能申请解除'))
    if b.get('can_lift_date') and K.today() < b['can_lift_date']:
        raise HTTPException(409, _tr('还没到可申请解除日（{d}）', d=b['can_lift_date']))
    db.update(c, 'pu_blacklist', b['id'], {'stage': 'lifting', 'lift_basis': body.get('basis') or b.get('lift_basis')}, raw=True)
    bl_log(c, b['id'], _tr('登记解除申请'), _tr('申请解除'), body.get('basis') or '', _tr('解除审批中'), user)
    return {'msg': _tr('已登记解除申请')}


@action('pu_blacklist', 'lift')
def _bl_lift(c, b, body, user):
    today = K.today()
    t = TABLES['pu_blacklist_log']
    first = [x for x in db.rows(c, 'pu_blacklist_log', t.c.bl == b['id'], order=t.c.id.desc()) if x.get('files')][:1]
    info = (first[0].get('files') if first else None) or {}
    if isinstance(info, str):
        info = json.loads(info)
    sid = b['supplier']
    s = db.get(c, 'supplier', sid)
    sv = {'qual': 'trial', 'pu_black': False, 'pu_special': 'watch'}
    if 'strategy' in s:
        sv['strategy'] = 'watch'
    db.update(c, 'supplier', sid, sv, raw=True)
    for mid in info.get('linked') or []:
        if db.get(c, 'supplier', mid):
            db.update(c, 'supplier', mid, {'qual': 'trial'}, raw=True)
            K.refresh_supplier(c, mid)
    wm = int(b.get('watch_months') or 0)
    y, mo = divmod(today.month - 1 + wm, 12)
    db.update(c, 'pu_blacklist', b['id'], {'stage': 'lifted', 'lifted_date': today, 'watch_until': today.replace(year=today.year + y, month=mo + 1, day=min(today.day, 28))}, raw=True)
    if (info.get('old') or {}).get('md') or s.get('md_status') == 'frozen':
        _md_restore(c, sid)
    bl_log(c, b['id'], _tr('解除'), _tr('解除'), b.get('lift_basis') or '', _tr('已解除'), user)
    K.refresh_supplier(c, sid)
    return {'msg': _tr('已解除：供应商资格 = 试用，进入观察期')}


@action('pu_blacklist', 'withdraw')
def _bl_withdraw(c, b, body, user):
    db.update(c, 'pu_blacklist', b['id'], {'stage': 'withdrawn'}, raw=True)
    bl_log(c, b['id'], _tr('撤回'), _tr('撤回'), '', _tr('已撤回'), user)
    return {'msg': _tr('已撤回')}


@view('pu_blacklist', 'pu_lifted', '已解除或已撤回')
def _v_bl_done(t):
    return t.c.stage.in_(('lifted', 'withdrawn'))


def blacklist_hit(c, name=None, tax_no=None, exclude=None):
    """新建 / 修改供应商时：名称或税号和生效中的黑名单供应商一致 → 黑名单记录。"""
    bt, st = TABLES['pu_blacklist'], TABLES['supplier']
    for b in db.rows(c, 'pu_blacklist', bt.c.stage.in_(('active', 'lifting'))):
        s = db.get(c, 'supplier', b['supplier']) or {}
        if exclude and s.get('id') == exclude:
            continue
        if (tax_no and s.get('tax_no') and str(tax_no).strip() == str(s['tax_no']).strip()) or (name and str(name).strip() == (s.get('name') or '').strip()):
            return b, s
    _ = st
    return None
