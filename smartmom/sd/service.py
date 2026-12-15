"""服务与收款：投诉策略（按严重度定响应 / 关闭时限，自动发起 8D / 遏制，通知；超时升级）、登记响应；
对账收款策略（逾期分段：提醒业务员 / 通知财务 / 起草催款函 / 冻结信用 / 升级经理；每月对账日提醒发对账单）、催收记录（承诺付款、关闭）；
证照到期提醒。这些都由后台作业每 30 分钟跑一次（sd_jobs = 0 关闭）。"""
from datetime import timedelta

from fastapi import HTTPException

from .. import crud, db
from ..crud import action
from ..db import clock
from ..i18n import _tr
from ..schema import TABLES
from . import common as K
from .crm import cert_calc, on_save


# ───────────────────────── 投诉策略 ─────────────────────────
def _policy(c, sev):
    p = db.get(c, 'sd_complaint_policy', severity=sev) if sev else None
    return p if p and p['enabled'] else None


def _complaint_action(name):
    """客诉模块的动作（遏制 / 建 8D）；只跑种子、没建应用时它可能还没登记，先导入一次，没有就跳过。"""
    fn = crud.ACTIONS.get(('complaint', name))
    if fn is None:
        try:
            from ..services import complaint  # noqa: F401  （登记客诉动作）
        except Exception:   # noqa: BLE001
            return None
        fn = crud.ACTIONS.get(('complaint', name))
    return fn


@on_save('complaint')
def _complaint_saved(c, rid, user, op):
    cm = db.get(c, 'complaint', rid)
    pol = _policy(c, cm['severity'])
    if not pol:
        return
    t0 = cm['received_at'] or clock.now()
    upd = {}
    if not cm.get('response_due') or op == 'create':
        upd['response_due'] = t0 + timedelta(hours=pol['response_h'] or 24)
    if not cm.get('close_due') or op == 'create':
        upd['close_due'] = t0 + timedelta(days=pol['close_days'] or 15)
    if upd:
        db.update(c, 'complaint', rid, upd, raw=True)
    if op != 'create':
        return
    msgs = []
    contain, to8d = _complaint_action('contain'), _complaint_action('to8d')
    if pol['auto_contain'] and contain:
        try:
            contain(c, db.get(c, 'complaint', rid), {}, user)
            msgs.append(_tr('已自动冻结受影响批次'))
        except HTTPException as ex:
            msgs.append(_tr('自动遏制没做成：{e}', e=ex.detail))
    if pol['auto_8d'] and to8d:
        to8d(c, db.get(c, 'complaint', rid), {}, user)
        msgs.append(_tr('已自动建 8D'))
    cm = db.get(c, 'complaint', rid)
    K.notify(c, _tr('新客诉 {c}（{s}）：{cu}', c=cm['code'], s=cm['severity'], cu=cm['customer'] or ''),
             _tr('{d}\n响应时限 {r}，关闭时限 {x}', d=(cm['description'] or '')[:200], r=cm['response_due'], x=cm['close_due']) + ('\n' + _tr('；').join(msgs) if msgs else ''),
             role=pol['notify_role'] or 'qc', link='/iatf/complaints', level='urgent' if cm['severity'] == 'critical' else 'warn')


@action('complaint', 'respond')
def _respond(c, cm, body, user):
    db.update(c, 'complaint', cm['id'], {'responded_at': clock.now(), 'status': 'analysis' if cm['status'] == 'open' else cm['status']}, raw=True)
    late = cm.get('response_due') and clock.now() > cm['response_due']
    return {'msg': _tr('已登记响应') + (_tr('（超过响应时限）') if late else '')}


def complaint_timeouts(c):
    """没响应过了响应时限、没关闭过了关闭时限 → 标超时、通知升级角色（每单只通知一次）。"""
    t = TABLES['complaint']
    now = clock.now()
    n = 0
    for cm in db.rows(c, 'complaint', t.c.status != 'closed'):
        late = (not cm.get('responded_at') and cm.get('response_due') and now > cm['response_due']) or (cm.get('close_due') and now > cm['close_due'])
        if late and not cm.get('overdue'):
            db.update(c, 'complaint', cm['id'], {'overdue': True}, raw=True)
            pol = _policy(c, cm['severity'])
            K.notify(c, _tr('客诉超时：{c}', c=cm['code']), _tr('{cu}：{d}', cu=cm['customer'] or '', d=(cm['description'] or '')[:200]),
                     role=(pol or {}).get('escalate_role') or 'manager', link='/iatf/complaints', level='urgent')
            n += 1
    return n


# ───────────────────────── 催收 / 对账 ─────────────────────────
def letter(c, inv, days):
    cu = db.get(c, 'customer', inv['customer']) or {}
    left = (inv['total'] or 0) - (inv['paid'] or 0)
    return _tr('{name}：\n贵司发票 {no}（{code}，开票日 {d}，到期日 {due}）尚有 {left:,.2f} 未付，已逾期 {days} 天。请于收到本函 7 日内安排付款；如已付款请忽略并告知付款信息。\n谢谢合作！',
               name=cu.get('name') or '', no=inv['invoice_no'] or '—', code=inv['code'], d=inv['invoice_date'], due=inv['due_date'], left=left, days=days)


def dunning(c):
    """逾期发票按策略分段处理；同一张发票同一条策略只处理一次。返回新建的催收记录数。"""
    rt, it, lt = TABLES['sd_dunning_rule'], TABLES['ar_invoice'], TABLES['sd_dunning_log']
    rules = db.rows(c, 'sd_dunning_rule', rt.c.status == 'active', rt.c.kind == 'remind', order=rt.c.day_from)
    today = K.today()
    n = 0
    for inv in db.rows(c, 'ar_invoice', it.c.status.in_(('open', 'partial'))):
        if not inv['due_date'] or inv['due_date'] >= today:
            continue
        days = (today - inv['due_date']).days
        left = K.r2((inv['total'] or 0) - (inv['paid'] or 0))
        if left <= 0.005:
            continue
        for r in rules:
            if days < (r['day_from'] or 0) or (r['day_to'] is not None and days > r['day_to']):
                continue
            if db.rows(c, 'sd_dunning_log', lt.c.invoice == inv['id'], lt.c.rule == r['id'], limit=1):
                continue
            row = {'time': clock.now(), 'customer': inv['customer'], 'invoice': inv['id'], 'days': days, 'amount': left, 'rule': r['id'], 'act': r['act'], 'status': 'open'}
            who = K.cust_label(c, inv['customer'])
            if r['act'] == 'letter':
                row['letter'] = letter(c, inv, days)
            elif r['act'] == 'freeze':
                cr = db.get(c, 'sd_credit', customer=inv['customer'])
                if cr and cr['status'] != 'frozen':
                    db.update(c, 'sd_credit', cr['id'], {'status': 'frozen', 'frozen_reason': _tr('逾期 {d} 天自动冻结（{r}）', d=days, r=r['code'])[:190]}, raw=True)
            role = {'notify_rep': 'sales', 'notify_finance': 'finance', 'escalate': 'manager', 'freeze': 'finance', 'letter': 'finance'}[r['act']]
            K.notify(c, _tr('逾期催收：{w} 发票 {c} 逾期 {d} 天', w=who, c=inv['code'], d=days), _tr('未收 {a:,.2f}；策略 {r}', a=left, r=r['name']), role=role,
                     link='/e/sd_dunning_log', level='urgent' if r['act'] in ('freeze', 'escalate') else 'warn')
            db.insert(c, 'sd_dunning_log', row)
            n += 1
    for r in db.rows(c, 'sd_dunning_rule', rt.c.status == 'active', rt.c.kind == 'statement'):
        if r['statement_day'] and today.day == int(r['statement_day']):
            key = f"sd_stmt_{r['id']}"
            if db.setting(c, key) != today.isoformat():
                K.notify(c, _tr('今天是对账日：请给客户发对账单'), r['name'] or '', role='finance', link='/e/customer_statement')
                db.set_setting(c, key, today.isoformat(), _tr('销售：对账日已提醒'))
    for lg in db.rows(c, 'sd_dunning_log', lt.c.status.in_(('open', 'promised'))):     # 已经收完的关掉
        inv = db.get(c, 'ar_invoice', lg['invoice']) if lg['invoice'] else None
        if inv and inv['status'] == 'paid':
            db.update(c, 'sd_dunning_log', lg['id'], {'status': 'paid'}, raw=True)
    return n


@action('sd_dunning_log', 'promise')
def _promise(c, lg, body, user):
    d = K.as_date(body.get('promise_date'))
    K.need(d, _tr('请填承诺付款日'))
    db.update(c, 'sd_dunning_log', lg['id'], {'status': 'promised', 'promise_date': d, 'note': ((lg['note'] or '') + '\n' + (body.get('note') or '')).strip()[:190]}, raw=True)
    return {'msg': _tr('已记录：客户承诺 {d} 付款', d=d)}


@action('sd_dunning_log', 'close')
def _close(c, lg, body, user):
    db.update(c, 'sd_dunning_log', lg['id'], {'status': 'closed'}, raw=True)
    return {'msg': _tr('已关闭')}


# ───────────────────────── 证照 ─────────────────────────
def cert_job(c):
    n = 0
    for x in db.rows(c, 'sd_cust_cert'):
        old = x['status']
        st = cert_calc(c, x)
        if st != old and st in ('expiring', 'expired'):
            K.notify(c, _tr('客户证照{s}：{cu}', s=_tr('即将到期') if st == 'expiring' else _tr('已过期'), cu=K.cust_label(c, x['customer'])),
                     _tr('{t} {n}，有效期至 {d}', t=x['ctype'], n=x['cert_no'] or '', d=x['valid_to']), role='sales', link='/e/sd_cust_cert', level='warn')
            n += 1
    return n
