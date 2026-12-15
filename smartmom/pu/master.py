"""供应商库与基础数据：地点与地址（默认地点规则）、联系人（主联系人）、银行账户（要素核验 / 变更留痕 / 付款冻结）、证照类型与资质证照
（剩余天数、预警、核验、换证提醒、过期自动冻结）、供货品类认可（覆盖料号、独家、暂停撤销）、采购员与职责（审批限额）、
单据类型默认值、分类与分级（客商分类的下游规则）、组织与采购组统计。"""
from datetime import timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action, view
from ..i18n import _tr
from ..schema import TABLES
from . import common as K
from .common import saved


# ───────────────────────── 地点与地址 ─────────────────────────
def _unset_others(c, entity, rid, field, **same):
    t = TABLES[entity]
    for x in db.rows(c, entity, t.c.id != rid, t.c[field].is_(True), *[t.c[k] == v for k, v in same.items()]):
        db.update(c, entity, x['id'], {field: False}, raw=True)


@saved('pu_site')
def _site_saved(c, rid, user, op):
    r = db.get(c, 'pu_site', rid)
    t = TABLES['pu_site']
    if r['is_default'] and r.get('active') is not False:
        _unset_others(c, 'pu_site', rid, 'is_default', supplier=r['supplier'], purpose=r['purpose'])
    elif r.get('active') is not False and not db.rows(c, 'pu_site', t.c.supplier == r['supplier'], t.c.purpose == r['purpose'], t.c.is_default.is_(True), limit=1):
        db.update(c, 'pu_site', rid, {'is_default': True}, raw=True)          # 默认规则：每种用途第一个启用的地点自动设为默认
    at = TABLES['pu_asn']
    K.quiet(c, 'pu_site', rid, {'trips_12m': K.count(c, 'pu_asn', at.c.site == rid, at.c.ship_date >= K.today() - timedelta(days=365))})


def default_site(c, supplier, purpose='ship'):
    t = TABLES['pu_site']
    rs = db.rows(c, 'pu_site', t.c.supplier == int(supplier), t.c.purpose == purpose, t.c.active.isnot(False), order=(t.c.is_default.desc(), t.c.id), limit=1)
    return rs[0] if rs else None


@action('pu_site', 'set_default')
def _site_default(c, r, body, user):
    db.update(c, 'pu_site', r['id'], {'is_default': True}, raw=True)
    _unset_others(c, 'pu_site', r['id'], 'is_default', supplier=r['supplier'], purpose=r['purpose'])
    return {'msg': _tr('已设为默认{p}', p=K.enum_label('pu_site', 'purpose', r['purpose']))}


@action('pu_site', 'assign_org')
def _site_org(c, r, body, user):
    K.need(body.get('use_org'), _tr('请选择采购组织'))
    db.update(c, 'pu_site', r['id'], {'use_org': int(body['use_org'])}, raw=True)
    return {'msg': _tr('已分配采购组织 {o}', o=K.label(c, 'org_unit', body['use_org']))}


@action('pu_site', 'disable')
def _site_disable(c, r, body, user):
    db.update(c, 'pu_site', r['id'], {'active': False, 'is_default': False}, raw=True)
    if r['is_default']:
        nxt = default_site(c, r['supplier'], r['purpose'])
        if nxt:
            db.update(c, 'pu_site', nxt['id'], {'is_default': True}, raw=True)
    return {'msg': _tr('已停用')}


@action('pu_site', 'enable')
def _site_enable(c, r, body, user):
    db.update(c, 'pu_site', r['id'], {'active': True}, raw=True)
    _site_saved(c, r['id'], user, 'update')
    return {'msg': _tr('已启用')}


# ───────────────────────── 联系人 ─────────────────────────
@saved('pu_contact')
def _contact_saved(c, rid, user, op):
    r = db.get(c, 'pu_contact', rid)
    if r['is_primary'] and r.get('active') is not False:
        _unset_others(c, 'pu_contact', rid, 'is_primary', supplier=r['supplier'], role=r['role'])
        if r['role'] == 'biz':           # 商务主联系人同步到供应商主档的单一联系人字段
            K.quiet(c, 'supplier', r['supplier'], {k: v for k, v in (('contact', r['name']), ('phone', r.get('mobile') or r.get('tel')), ('email', r.get('email'))) if v})


@action('pu_contact', 'set_primary')
def _contact_primary(c, r, body, user):
    db.update(c, 'pu_contact', r['id'], {'is_primary': True}, raw=True)
    _contact_saved(c, r['id'], user, 'update')
    return {'msg': _tr('已设为{r}主联系人', r=K.enum_label('pu_contact', 'role', r['role']))}


@action('pu_contact', 'disable')
def _contact_disable(c, r, body, user):
    db.update(c, 'pu_contact', r['id'], {'active': False, 'is_primary': False}, raw=True)
    return {'msg': _tr('已停用')}


@action('pu_contact', 'enable')
def _contact_enable(c, r, body, user):
    db.update(c, 'pu_contact', r['id'], {'active': True}, raw=True)
    return {'msg': _tr('已启用')}


# ───────────────────────── 银行账户（供应商收款） ─────────────────────────
ELEMENTS = (('户名', 'account_name'), ('银行账号', 'account_no'), ('开户行', 'bank'), ('开户支行', 'pu_branch'), ('币种', 'currency'), ('SWIFT', 'swift'))


def _elem_value(c, acc, field):
    v = acc.get(field)
    if field == 'bank':
        return K.label(c, 'bank', v) if v else ''
    if field == 'currency':
        return K.label(c, 'currency', v) if v else ''
    return v or ''


@saved('bank_account')
def _bank_saved(c, rid, user, op):
    acc = db.get(c, 'bank_account', rid)
    if not acc.get('supplier'):
        return
    sup = db.get(c, 'supplier', acc['supplier']) or {}
    vals = {'pu_name_match': (acc.get('account_name') or '').strip() == (sup.get('name') or '').strip()}
    if op == 'create':
        vals.update(pu_applicant=K.who(user), pu_apply_date=K.today(), pu_chg_type='new')
    K.quiet(c, 'bank_account', rid, vals)
    have = {x['seq']: x for x in K.lines(c, 'pu_bank_check', 'account', rid)}
    for i, (el, f) in enumerate(ELEMENTS):
        seq = (i + 1) * 10            # 要素按行号对应（要素名按当时的界面语言写入）
        v = _elem_value(c, acc, f)
        match = (v == (sup.get('name') or '')) if f == 'account_name' else bool(v)
        if seq not in have:
            if f in ('pu_branch', 'swift') and not v:
                continue
            db.insert(c, 'pu_bank_check', {'account': rid, 'seq': seq, 'element': _tr(el), 'value': v, 'source': _tr('账户档案'), 'match': match,
                                           'doubt': True, 'result': 'pending'}, raw=True)
        else:
            x = have[seq]
            ch = {'value': v, 'match': match}
            if (x.get('value') or '') != v:
                ch.update(doubt=True, result='pending')
            K.quiet(c, 'pu_bank_check', x['id'], ch)
    if acc.get('pu_recv_default') and acc.get('status') == 'active':
        _unset_others(c, 'bank_account', rid, 'pu_recv_default', supplier=acc['supplier'])
        K.quiet(c, 'supplier', acc['supplier'], {'bank': _elem_value(c, acc, 'bank') + (' ' + acc['pu_branch'] if acc.get('pu_branch') else ''),
                                                 'bank_account': acc['account_no']})
    bank_recount(c, rid)


@saved('pu_bank_check')
def _bank_check_saved(c, rid, user, op):
    x = db.get(c, 'pu_bank_check', rid)
    if x['result'] in ('ok', 'fail') and x.get('doubt'):
        db.update(c, 'pu_bank_check', rid, {'doubt': False}, raw=True)
    bank_recount(c, x['account'])


def bank_recount(c, aid):
    acc = db.get(c, 'bank_account', aid)
    ls = K.lines(c, 'pu_bank_check', 'account', aid)
    n = len(ls)
    ok_n = sum(1 for x in ls if x['result'] == 'ok')
    fail = sum(1 for x in ls if x['result'] == 'fail')
    doubt = sum(1 for x in ls if x['result'] == 'pending' or x.get('doubt'))
    why = []
    if acc.get('status') != 'active':
        why.append(_tr('账户不是正常状态'))
    if acc.get('pu_verify') != 'ok':
        why.append(_tr('账户未核验通过'))
    if acc.get('pu_pay_freeze'):
        why.append(_tr('付款冻结'))
    if acc.get('pu_valid_to') and acc['pu_valid_to'] < K.today():
        why.append(_tr('账户已失效'))
    if fail:
        why.append(_tr('{n} 项要素核验不通过', n=fail))
    rd = acc.get('pu_review_date')
    K.quiet(c, 'bank_account', aid, {'pu_n_elem': n, 'pu_n_match': sum(1 for x in ls if x.get('match')), 'pu_n_doubt': doubt, 'pu_n_fail': fail,
                                     'pu_verify_pct': round(ok_n / n * 100, 1) if n else None, 'pu_days_since': (K.today() - rd).days if rd else None,
                                     'pu_payable': not why, 'pu_no_pay': _tr('；').join(why)})


def payable_account(c, aid):
    """付款用的收款账户能不能出款：(可以, 原因)。"""
    acc = db.get(c, 'bank_account', int(aid)) if aid else None
    if not acc:
        return False, _tr('没有收款账户')
    bank_recount(c, acc['id'])
    acc = db.get(c, 'bank_account', acc['id'])
    return bool(acc.get('pu_payable')), acc.get('pu_no_pay') or ''


def default_account(c, supplier):
    t = TABLES['bank_account']
    rs = db.rows(c, 'bank_account', t.c.supplier == int(supplier), t.c.status == 'active', order=(t.c.pu_recv_default.desc(), t.c.id), limit=1)
    return rs[0] if rs else None


@action('bank_account', 'pu_change')
def _bank_change(c, acc, body, user):
    K.need(acc.get('supplier'), _tr('只有供应商收款账户可以在这里发起变更'))
    K.need((body.get('reason') or '').strip(), _tr('请填写变更原因'))
    vals = {}
    for k in ('account_no', 'account_name', 'pu_branch'):
        src = 'branch_name' if k == 'pu_branch' else k
        if (body.get(src) or '').strip() and body[src].strip() != (acc.get(k) or ''):
            vals[k] = body[src].strip()
    if body.get('bank') not in (None, '') and int(body['bank']) != acc.get('bank'):
        vals['bank'] = int(body['bank'])
    K.need(vals, _tr('没有要变更的内容'))
    if 'account_no' in vals:
        K.need(not db.get(c, 'bank_account', account_no=vals['account_no']), _tr('账号 {a} 已存在', a=vals['account_no']))
    old = {k: acc.get(k) for k in vals}
    db.update(c, 'bank_account', acc['id'], {**vals, 'pu_chg_type': 'change', 'pu_chg_reason': body['reason'].strip(), 'pu_applicant': K.who(user), 'pu_apply_date': K.today(),
                                             'pu_verify': 'pending', 'pu_pay_freeze': True, 'pu_chg_count': (acc.get('pu_chg_count') or 0) + 1}, raw=True)
    _bank_saved(c, acc['id'], user, 'update')
    for x in K.lines(c, 'pu_bank_check', 'account', acc['id']):
        if x['result'] != 'pending':
            continue
        f = {(i + 1) * 10: b for i, (_, b) in enumerate(ELEMENTS)}.get(x['seq'])
        if f in old:
            db.update(c, 'pu_bank_check', x['id'], {'note': _tr('变更前：{v}', v=_elem_value(c, {**acc, f: old[f]}, f))}, raw=True)
    K.notify(c, _tr('供应商收款账户变更待复核：{s}', s=K.sup_label(c, acc['supplier'])), _tr('变更原因：{r}；复核前付款冻结', r=body['reason']), role='finance',
             link=f"/e/bank_account?id={acc['id']}", level='warn')
    return {'msg': _tr('已登记变更：账户进入“待核验”，复核前付款冻结')}


@action('bank_account', 'pu_verify')
def _bank_verify(c, acc, body, user):
    res = body.get('result') or 'ok'
    K.need(res in ('ok', 'fail'), _tr('核验结论不对'))
    for x in K.lines(c, 'pu_bank_check', 'account', acc['id']):
        if x['result'] == 'pending' or res == 'fail':
            db.update(c, 'pu_bank_check', x['id'], {'result': res if (res == 'fail' or x.get('match') or x['seq'] != 10) else 'fail', 'doubt': False,
                                                    'method': body.get('method') or 'callback', 'checker': K.who(user), 'check_date': K.today(),
                                                    'note': (x.get('note') or '') + ((' ' + body['note']) if body.get('note') else '')}, raw=True)
    fails = [x for x in K.lines(c, 'pu_bank_check', 'account', acc['id']) if x['result'] == 'fail']
    final = 'fail' if fails else 'ok'
    db.update(c, 'bank_account', acc['id'], {'pu_verify': final, 'pu_verify_method': body.get('method') or 'callback', 'pu_reviewer': K.who(user),
                                             'pu_review_date': K.today(), **({'pu_pay_freeze': False} if final == 'ok' else {})}, raw=True)
    bank_recount(c, acc['id'])
    return {'msg': _tr('核验通过，付款冻结已解除') if final == 'ok' else _tr('核验不通过（{n} 项），账户不能用于付款', n=len(fails))}


@action('bank_account', 'pu_default')
def _bank_default(c, acc, body, user):
    K.need(acc.get('supplier'), _tr('只有供应商收款账户可以设为默认收款'))
    db.update(c, 'bank_account', acc['id'], {'pu_recv_default': True}, raw=True)
    _bank_saved(c, acc['id'], user, 'update')
    return {'msg': _tr('已设为默认收款账户')}


@action('bank_account', 'pu_disable')
def _bank_disable(c, acc, body, user):
    db.update(c, 'bank_account', acc['id'], {'status': 'closed', 'pu_recv_default': False}, raw=True)
    bank_recount(c, acc['id'])
    return {'msg': _tr('已停用')}


@view('bank_account', 'pu_supplier', '供应商账户')
def _v_bank_sup(t):
    return t.c.supplier.isnot(None)


@view('bank_account', 'pu_mismatch', '户名与主档不一致')
def _v_bank_mis(t):
    return t.c.supplier.isnot(None) & (t.c.pu_name_match.isnot(True))


# ───────────────────────── 证照类型 / 资质证照 ─────────────────────────
@saved('pu_cert_type')
def _ctype_saved(c, rid, user, op):
    K.quiet(c, 'pu_cert_type', rid, {'n_cat': len(K.lines(c, 'pu_cert_type_cat', 'ctype', rid))})


@saved('pu_cert_type_cat')
def _ctype_cat_saved(c, rid, user, op):
    _ctype_saved(c, db.get(c, 'pu_cert_type_cat', rid)['ctype'], user, op)


def _active_suppliers(c, category=None):
    t = TABLES['supplier']
    conds = [t.c.active.isnot(False), sa.func.coalesce(t.c.md_status, 'published').notin_(('archived',))]
    if category:
        conds.append(t.c.category_ref == int(category))
    return db.rows(c, 'supplier', *conds)


def applicable(c, ctype) -> dict:
    """证照类型适用的供应商：{供应商 id: 是否阻断下单}。按分类适用（明细行）优先；没有明细时“是否必需”= 全部在册供应商。"""
    rows = K.lines(c, 'pu_cert_type_cat', 'ctype', ctype['id'])
    out = {}
    if rows:
        for ln in rows:
            if not ln.get('required'):
                continue
            for s in _active_suppliers(c, ln['category']):
                out[s['id']] = out.get(s['id'], False) or bool(ln.get('block_order') or ctype.get('block_order'))
    elif ctype.get('required'):
        for s in _active_suppliers(c):
            out[s['id']] = bool(ctype.get('block_order'))
    return out


def valid_cert(c, supplier, ctype_id):
    t = TABLES['pu_cert']
    rs = db.rows(c, 'pu_cert', t.c.supplier == int(supplier), t.c.ctype == int(ctype_id), t.c.status == 'active', t.c.valid_to >= K.today(),
                 t.c.verify != 'fail', order=t.c.valid_to.desc(), limit=1)
    return rs[0] if rs else None


def cert_type_recount(c, tid):
    ct = db.get(c, 'pu_cert_type', tid)
    t = TABLES['pu_cert']
    certs = db.rows(c, 'pu_cert', t.c.ctype == tid, t.c.status == 'active')
    app = applicable(c, ct)
    filed = {s for s in app if ct.get('treat_filed') or valid_cert(c, s, tid)}
    for ln in K.lines(c, 'pu_cert_type_cat', 'ctype', tid):
        sids = [s['id'] for s in _active_suppliers(c, ln['category'])]
        nf = sum(1 for s in sids if ct.get('treat_filed') or valid_cert(c, s, tid))
        K.quiet(c, 'pu_cert_type_cat', ln['id'], {'n_app': len(sids), 'n_filed': nf, 'n_missing': len(sids) - nf, 'coverage': round(nf / len(sids) * 100, 1) if sids else None})
    K.quiet(c, 'pu_cert_type', tid, {'n_total': len(certs), 'n_valid': sum(1 for x in certs if x['warn'] == 'valid'), 'n_warn': sum(1 for x in certs if x['warn'] == 'expiring'),
                                     'n_expired': sum(1 for x in certs if x['warn'] == 'expired'), 'n_pending': sum(1 for x in certs if x['verify'] == 'pending'),
                                     'n_app': len(app), 'n_filed': len(filed), 'n_missing': len(app) - len(filed),
                                     'coverage': round(len(filed) / len(app) * 100, 1) if app else None, 'n_cat': len(K.lines(c, 'pu_cert_type_cat', 'ctype', tid))})


@action('pu_cert_type', 'recount')
def _ctype_recount(c, r, body, user):
    for x in db.rows(c, 'pu_cert', ctype=r['id']):
        cert_refresh(c, x['id'])
    cert_type_recount(c, r['id'])
    r = db.get(c, 'pu_cert_type', r['id'])
    return {'msg': _tr('适用 {a} 家，已归档 {f} 家，缺失 {m} 家', a=r['n_app'], f=r['n_filed'], m=r['n_missing'])}


def _publish(c, entity, r, user):
    try:
        from ..mdm import dist
        n = dist.enqueue(c, entity, [r['id']], 'manual', user, force=True)
    except Exception:   # noqa: BLE001
        n = 0
    db.update(c, entity, r['id'], {'pub': 'done', 'pub_at': db.clock.now()}, raw=True)
    return {'msg': _tr('已下发平台主数据') + (_tr('（{n} 个订阅）', n=n) if n else '')}


@action('pu_cert_type', 'publish')
def _ctype_publish(c, r, body, user):
    return _publish(c, 'pu_cert_type', r, user)


@view('pu_cert_type', 'pu_due', '有到期或过期件')
def _v_ctype_due(t):
    return (sa.func.coalesce(t.c.n_warn, 0) + sa.func.coalesce(t.c.n_expired, 0)) > 0


def missing_block_certs(c, supplier) -> list[str]:
    """供应商缺少（或已过期）的“缺失时阻断下单”证照类型名称。"""
    out = []
    for ct in db.rows(c, 'pu_cert_type', status='active'):
        app = applicable(c, ct)
        if app.get(int(supplier)) and not ct.get('treat_filed') and not valid_cert(c, supplier, ct['id']):
            out.append(ct['name'])
    return out


@saved('pu_cert')
def _cert_saved(c, rid, user, op):
    cert_refresh(c, rid)
    cert_type_recount(c, db.get(c, 'pu_cert', rid)['ctype'])


def cert_refresh(c, rid):
    x = db.get(c, 'pu_cert', rid)
    ct = db.get(c, 'pu_cert_type', x['ctype']) or {}
    wd = int(x.get('warn_days') or ct.get('warn_days') or K.pf(c, 'pu_cert_warn_days'))
    left = (x['valid_to'] - K.today()).days if x.get('valid_to') else None
    if x['status'] == 'void' or x['verify'] == 'fail':
        warn = 'invalid'
    elif left is not None and left < 0:
        warn = 'expired'
    elif left is not None and left <= wd:
        warn = 'expiring'
    elif x['verify'] == 'pending':
        warn = 'pending'
    else:
        warn = 'valid'
    imp = []
    if ct.get('block_order'):
        imp.append(_tr('缺失阻断下单'))
    if ct.get('required') and K.on(c, 'pu_cert_auto_freeze'):
        imp.append(_tr('过期自动冻结：{s}', s=K.enum_label('pu_freeze', 'scope', K.p(c, 'pu_cert_freeze_scope'))))
    K.quiet(c, 'pu_cert', rid, {'mandatory': bool(ct.get('required')), 'warn_days': x.get('warn_days') or wd, 'days_left': left, 'warn': warn,
                                'impact': _tr('；').join(imp)})


@action('pu_cert', 'verify')
def _cert_verify(c, x, body, user):
    res = body.get('result') or 'ok'
    K.need(res in ('ok', 'fail'), _tr('核验结论不对'))
    db.update(c, 'pu_cert', x['id'], {'verify': res, 'verifier': K.who(user), 'verify_date': K.today(),
                                      'remark': ((x.get('remark') or '') + (' ' + body['note'] if body.get('note') else '')).strip()}, raw=True)
    _cert_saved(c, x['id'], user, 'update')
    return {'msg': _tr('已核验') if res == 'ok' else _tr('核验不通过')}


def remind(c, x, user=None):
    ct = db.get(c, 'pu_cert_type', x['ctype']) or {}
    title = _tr('换证提醒：{s} 的“{t}”（{n}）{d} 到期', s=K.sup_label(c, x['supplier']), t=ct.get('name', ''), n=x['cert_no'], d=x['valid_to'])
    body = _tr('剩余 {n} 天，请在到期前提交新证照扫描件。', n=x.get('days_left'))
    link = f"/e/pu_cert?id={x['id']}"
    K.notify(c, title, body, role=K.p(c, 'pu_cert_remind_role'), link=link, level='warn')
    if x.get('renew_owner'):
        emp = db.get(c, 'employee', x['renew_owner'])
        u = db.get(c, 'sys_user', employee=emp['id']) if emp else None
        if u:
            K.notify(c, title, body, role=None, user=u['username'], link=link, level='warn')
    n = K.notify_supplier(c, x['supplier'], 'cert', title, body, link=link)
    db.update(c, 'pu_cert', x['id'], {'reminded': True, 'reminded_at': db.clock.now()}, raw=True)
    return n


@action('pu_cert', 'remind')
def _cert_remind(c, x, body, user):
    n = remind(c, x, user)
    return {'msg': _tr('已发送换证提醒（供应商联系人 {n} 人）', n=n)}


@action('pu_cert', 'void')
def _cert_void(c, x, body, user):
    db.update(c, 'pu_cert', x['id'], {'status': 'void'}, raw=True)
    _cert_saved(c, x['id'], user, 'update')
    return {'msg': _tr('已作废')}


def cert_job(c):
    """证照到期作业：重算剩余天数 / 预警状态；即将到期且没提醒过的发换证提醒；强制证照过期按策略自动冻结（每张证照只冻结一次）。"""
    from . import risk
    t = TABLES['pu_cert']
    n_rem = n_frz = 0
    for x in db.rows(c, 'pu_cert', t.c.status == 'active'):
        cert_refresh(c, x['id'])
        x = db.get(c, 'pu_cert', x['id'])
        if x['warn'] == 'expiring' and not x.get('reminded'):
            remind(c, x)
            n_rem += 1
        if x['warn'] == 'expired' and x.get('mandatory') and K.on(c, 'pu_cert_auto_freeze'):
            if risk.auto_freeze(c, x['supplier'], K.p(c, 'pu_cert_freeze_scope'), 'cert', _tr('强制证照“{n}”（{no}）{d} 已过期', n=K.label(c, 'pu_cert_type', x['ctype']), no=x['cert_no'],
                                                                                                   d=x['valid_to']), x['code']):
                n_frz += 1
    for ct in db.rows(c, 'pu_cert_type'):
        cert_type_recount(c, ct['id'])
    return {'reminded': n_rem, 'frozen': n_frz}


# ───────────────────────── 供货品类认可 ─────────────────────────
def _months(a, b):
    return (b.year - a.year) * 12 + b.month - a.month if a and b else None


def _cat_tree(c, cat_id) -> set:
    """分类及其下级。"""
    t = TABLES['material_category']
    out, todo = set(), [int(cat_id)]
    while todo:
        x = todo.pop()
        if x in out:
            continue
        out.add(x)
        todo += [r['id'] for r in db.rows(c, 'material_category', t.c.parent == x)]
    return out


@saved('pu_cat_supply')
def _cat_saved(c, rid, user, op):
    cat_refresh(c, rid)


def cat_refresh(c, rid):
    x = db.get(c, 'pu_cat_supply', rid)
    left = (x['valid_to'] - K.today()).days if x.get('valid_to') else None
    st = x['status']
    if st in ('valid', 'expiring', 'expired') and left is not None:
        st = 'expired' if left < 0 else 'expiring' if left <= K.pf(c, 'pu_cert_warn_days') else 'valid'
    t = TABLES['pu_cat_supply']
    K.quiet(c, 'pu_cat_supply', rid, {'months': _months(x.get('valid_from'), x.get('valid_to')), 'days_left': left, 'status': st,
                                      'review_date': x['valid_to'] - timedelta(days=30) if x.get('valid_to') else None,
                                      'n_items': K.count(c, 'supplier_material', TABLES['supplier_material'].c.cat_supply == rid),
                                      'alt_n': K.count(c, 'pu_cat_supply', t.c.category == x['category'], t.c.supplier != x['supplier'], t.c.status.in_(('valid', 'expiring'))),
                                      'spend_12m': K.spend(c, x['supplier'])})


@action('pu_cat_supply', 'activate')
def _cat_activate(c, x, body, user):
    vf = x.get('valid_from') or K.today()
    vt = x.get('valid_to') or vf.replace(year=vf.year + 1)
    db.update(c, 'pu_cat_supply', x['id'], {'status': 'valid', 'valid_from': vf, 'valid_to': vt}, raw=True)
    cat_refresh(c, x['id'])
    _link(c, db.get(c, 'pu_cat_supply', x['id']))
    return {'msg': _tr('已生效，有效期至 {d}', d=vt)}


def _link(c, x) -> int:
    cats = _cat_tree(c, x['category'])
    sm, mt = TABLES['supplier_material'], TABLES['material']
    n = 0
    for r in c.execute(sa.select(sm.c.id, sm.c.cat_supply).join(mt, mt.c.id == sm.c.material).where((sm.c.supplier == x['supplier']) & mt.c.category.in_(cats))).all():
        if r.cat_supply != x['id']:
            db.update(c, 'supplier_material', r.id, {'cat_supply': x['id']}, raw=True)
        n += 1
    cat_refresh(c, x['id'])
    return n


@action('pu_cat_supply', 'link_items')
def _cat_link(c, x, body, user):
    return {'msg': _tr('已关联 {n} 个合格供货料号', n=_link(c, x))}


@action('pu_cat_supply', 'mark_exclusive')
def _cat_excl(c, x, body, user):
    db.update(c, 'pu_cat_supply', x['id'], {'exclusive': not x.get('exclusive')}, raw=True)
    return {'msg': _tr('已标记独家') if not x.get('exclusive') else _tr('已取消独家')}


@action('pu_cat_supply', 'suspend')
def _cat_suspend(c, x, body, user):
    db.update(c, 'pu_cat_supply', x['id'], {'status': 'suspended', 'remark': ((x.get('remark') or '') + ' ' + _tr('暂停：{r}', r=body.get('reason') or '')).strip()}, raw=True)
    return {'msg': _tr('已暂停供货：该品类新订单会被拦下')}


@action('pu_cat_supply', 'revoke')
def _cat_revoke(c, x, body, user):
    db.update(c, 'pu_cat_supply', x['id'], {'status': 'revoked'}, raw=True)
    return {'msg': _tr('已撤销认可')}


@action('pu_cat_supply', 'renew')
def _cat_renew(c, x, body, user):
    m = int(K.num(body.get('months'), 12))
    base = max(x.get('valid_to') or K.today(), K.today())
    y, mo = divmod(base.month - 1 + m, 12)
    import calendar
    vt = base.replace(year=base.year + y, month=mo + 1, day=min(base.day, calendar.monthrange(base.year + y, mo + 1)[1]))
    db.update(c, 'pu_cat_supply', x['id'], {'status': 'valid', 'valid_to': vt}, raw=True)
    cat_refresh(c, x['id'])
    return {'msg': _tr('已续期至 {d}', d=vt)}


@action('pu_cat_supply', 'publish')
def _cat_publish(c, x, body, user):
    return _publish(c, 'pu_cat_supply', x, user)


@view('pu_cat_supply', 'pu_stopped', '暂停或撤销')
def _v_cat_stop(t):
    return t.c.status.in_(('suspended', 'revoked'))


@view('pu_cat_supply', 'pu_fa', '首件未通过或免做')
def _v_cat_fa(t):
    return t.c.fa_result.in_(('fail', 'exempt'))


def cat_block(c, supplier, material) -> str | None:
    """供货品类认可不允许下单的原因（暂停 / 撤销 / 过期）；没有登记认可的不拦。"""
    it = db.get(c, 'supplier_material', supplier=int(supplier), material=int(material))
    rows = []
    if it and it.get('cat_supply'):
        rows = [db.get(c, 'pu_cat_supply', it['cat_supply'])]
    else:
        m = db.get(c, 'material', int(material)) or {}
        if m.get('category'):
            t = TABLES['pu_cat_supply']
            rows = db.rows(c, 'pu_cat_supply', t.c.supplier == int(supplier), t.c.category == m['category'])
            if any(r['status'] in ('valid', 'expiring', 'pending') for r in rows):
                return None
    for r in rows:
        if r and r['status'] in ('suspended', 'revoked', 'expired'):
            return _tr('供货品类认可 {c}（{cat}）是“{s}”', c=r['code'], cat=K.label(c, 'material_category', r['category']), s=K.enum_label('pu_cat_supply', 'status', r['status']))
    return None


# ───────────────────────── 采购员与职责 ─────────────────────────
@saved('pu_buyer')
def _buyer_saved(c, rid, user, op):
    b = db.get(c, 'pu_buyer', rid)
    emp = db.get(c, 'employee', b['employee']) or {}
    vals = {'emp_no': emp.get('code')}
    if not b.get('username') and emp:
        u = db.get(c, 'sys_user', employee=emp['id'])
        if u:
            vals['username'] = u['username']
    if op == 'update':
        vals['sync'] = 'pending'
    K.quiet(c, 'pu_buyer', rid, vals)


def buyer_stats(c, rid):
    b = db.get(c, 'pu_buyer', rid)
    emp = db.get(c, 'employee', b['employee']) or {}
    t = TABLES['purchase_order']
    st = K.today().replace(day=1)
    pos = db.rows(c, 'purchase_order', t.c.buyer == (emp.get('name') or '-'), t.c.order_date >= st, t.c.status != 'cancelled')
    K.quiet(c, 'pu_buyer', rid, {'n_po': len(pos), 'po_amt': K.r2(sum(p['total'] or 0 for p in pos)), 'n_sup': len({p['supplier'] for p in pos})})


@action('pu_buyer', 'recalc')
def _buyer_recalc(c, b, body, user):
    buyer_stats(c, b['id'])
    b = db.get(c, 'pu_buyer', b['id'])
    return {'msg': _tr('本期经手 {n} 单，金额 {a:,.2f}', n=b['n_po'], a=b['po_amt'] or 0)}


@action('pu_buyer', 'limit_adj')
def _buyer_limit(c, b, body, user):
    vals = {k: K.num(body[k]) for k in ('lim_req', 'lim_po', 'lim_contract') if body.get(k) not in (None, '')}
    K.need(vals, _tr('请填写要调整的限额'))
    trail = _tr('{d} {u} 调整限额：{v}（{r}）', d=K.today(), u=K.who(user), v=', '.join(f'{k}={v:g}' for k, v in vals.items()), r=body.get('reason') or '')
    db.update(c, 'pu_buyer', b['id'], {**vals, 'sync': 'pending', 'remark': ((b.get('remark') or '') + '\n' + trail).strip()}, raw=True)
    return {'msg': _tr('已登记限额调整')}


@action('pu_buyer', 'sync')
def _buyer_sync(c, b, body, user):
    try:
        from ..mdm import dist
        dist.enqueue(c, 'pu_buyer', [b['id']], 'manual', user, force=True)
    except Exception:   # noqa: BLE001
        pass
    db.update(c, 'pu_buyer', b['id'], {'sync': 'done', 'sync_at': db.clock.now()}, raw=True)
    return {'msg': _tr('已同步至平台主数据')}


@view('pu_buyer', 'pu_big', '订单限额 ≥ 50 万')
def _v_buyer_big(t):
    return sa.func.coalesce(t.c.lim_po, 0) >= 500000


# ───────────────────────── 单据类型默认值 ─────────────────────────
def default_doc_type(c, entity):
    t = TABLES['pu_doc_type']
    rs = db.rows(c, 'pu_doc_type', t.c.target == entity, t.c.status == 'active', order=(t.c.is_default.desc(), t.c.code), limit=1)
    return rs[0]['id'] if rs else None


@saved('supplier', 'purchase_req', 'pu_onboard', 'pu_pay_req', 'supplier_return', 'ap_invoice', 'purchase_receipt', 'purchase_order')
def _doc_type_default(c, entity, rid, user, op):
    if op != 'create':
        return
    r = db.get(c, entity, rid)
    if r and 'doc_type' in r and not r.get('doc_type'):
        dt = default_doc_type(c, entity)
        if dt:
            db.update(c, entity, rid, {'doc_type': dt}, raw=True)
    if entity == 'supplier':
        K.refresh_supplier(c, rid)


_doc_type_default.with_entity = True          # 分发时多传实体名（见 pu/__init__._on_save）


# ───────────────────────── 分类与分级（客商分类） ─────────────────────────
def grade_block(c, supplier) -> str | None:
    """分级档位 / 供应商分类“不允许下新单”的原因。"""
    if not K.on(c, 'pu_grade_block'):
        return None
    s = db.get(c, 'supplier', int(supplier)) or {}
    t = TABLES['partner_category']
    for r in db.rows(c, 'partner_category', t.c.kind == 'supplier', t.c.dim == 'grade', t.c.value_code == (s.get('strategy') or '-')):
        if r.get('allow_new') is False:
            return _tr('分级档位“{n}”不允许下新单', n=r['name'])
    if s.get('category_ref'):
        r = db.get(c, 'partner_category', s['category_ref'])
        if r and r.get('allow_new') is False:
            return _tr('供应商分类“{n}”不允许下新单', n=r['name'])
    return None


@action('partner_category', 'pu_recount')
def _pc_recount(c, r, body, user):
    t = TABLES['supplier']
    if r.get('kind') != 'supplier':
        raise HTTPException(400, _tr('只有供应商分类 / 分级档位可以按采购口径统计'))
    sids = [s['id'] for s in (db.rows(c, 'supplier', t.c.strategy == (r.get('value_code') or '-')) if r.get('dim') == 'grade'
                              else db.rows(c, 'supplier', t.c.category_ref == r['id']))]
    amt = K.r2(sum(K.spend(c, s) for s in sids))
    tot = K.spend(c)
    db.update(c, 'partner_category', r['id'], {'n_sup': len(sids), 'spend': amt, 'share_pct': round(amt / tot * 100, 1) if tot else None}, raw=True)
    return {'msg': _tr('在册 {n} 家，近 12 月采购额 {a:,.2f}', n=len(sids), a=amt)}


@action('partner_category', 'pu_publish')
def _pc_publish(c, r, body, user):
    return _publish(c, 'partner_category', r, user)


# ───────────────────────── 组织与采购组 ─────────────────────────
PUR_ORG_T = ('legal', 'plant', 'purchase_org', 'purchase_group')


@view('org_unit', 'pu_org', '采购组织与采购组')
def _v_org(t):
    return t.c.otype.in_(PUR_ORG_T) | (t.c.f_purchase.is_(True))


@action('org_unit', 'pu_recount')
def _org_recount(c, o, body, user):
    bt, pt = TABLES['pu_buyer'], TABLES['purchase_order']
    bs = db.rows(c, 'pu_buyer', bt.c.active.is_(True), (bt.c.pur_group == o['id']) | (bt.c.pur_org == o['id']))
    names = [(db.get(c, 'employee', b['employee']) or {}).get('name') for b in bs]
    pos = db.rows(c, 'purchase_order', pt.c.buyer.in_([n for n in names if n] or ['-']), pt.c.order_date >= K.today().replace(day=1), pt.c.status != 'cancelled')
    db.update(c, 'org_unit', o['id'], {'pu_buyers': len({b['employee'] for b in bs}), 'pu_po_n': len(pos), 'pu_po_amt': K.r2(sum(p['total'] or 0 for p in pos))}, raw=True)
    return {'msg': _tr('在岗采购员 {b} 人，本期订单 {n} 单', b=len({b['employee'] for b in bs}), n=len(pos))}
