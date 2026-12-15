"""资产管理：资产卡片（净值 = 原值 − 累计折旧）、入库验收（验收转固 → docflow AA-FA 生成卡片 + 入账流水）、调拨移交（接收确认改部门 / 保管人 / 位置；外借 / 归还）、
报废（技术鉴定 → 责任认定 → 总经理审批 → 执行处置：算已用年限、净值、损益，资产改“已处置”，发 ERP 事件，原值 / 折旧 / 损益归 ERP 核算）、
变动台账（入账 / 调拨 / 折旧 / 处置 / 外借 / 归还）、按月直线法折旧、期间对账（期初净值 + 变动 = 期末净值）。"""
from ..i18n import _tr
from datetime import date, timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException

from .. import db, perms
from ..crud import action, attach_labels, out
from ..schema import TABLES
from .common import fnum, need, notify, now, saved, state, tick, to_date, today, who

router = APIRouter()
P_DEPR = perms.declare('asset.depr.run', '资产月折旧', '资产管理')


def ledger(c, asset, ctype, amount, src='', handler='', remark='', when=None, before=None):
    """记一条变动流水：变动前净值 → 变动后净值（金额为净值的变化，折旧 / 处置为负）。"""
    b = fnum(asset.get('net'), fnum(asset.get('original'), 0)) if before is None else before
    return db.insert(c, 'asset_ledger', {'date': when or today(), 'asset': asset['id'], 'ctype': ctype, 'src': src, 'before_net': round(b, 2),
                                         'amount': round(amount, 2), 'after_net': round(b + amount, 2), 'dept': asset.get('dept'), 'handler': handler,
                                         'remark': remark}, raw=True)


@saved('fixed_asset')
def _fa_saved(c, rid, user, op):
    a = db.get(c, 'fixed_asset', rid)
    net = round(fnum(a.get('original'), 0) - fnum(a.get('accum_depr'), 0), 2)
    if net != a.get('net'):
        db.update(c, 'fixed_asset', rid, {'net': net}, raw=True)
    if op == 'create' and not db.rows(c, 'asset_ledger', asset=rid, limit=1):
        a = db.get(c, 'fixed_asset', rid)
        ledger(c, a, 'in', fnum(a.get('original'), 0), src=a.get('source_doc') or '', handler=who(user), before=0, when=to_date(a.get('acq_date')) or today())


# ───────────────────────── 入库验收 ─────────────────────────
@action('asset_accept', 'capitalize')
def _aa_cap(c, r, body, user):
    state(r, 'accepting')
    need(r.get('conclusion') == 'pass', _tr('验收结论为“合格”才能转固'))
    need(fnum(r.get('original'), 0) > 0, _tr('请填原值'))
    need(not r.get('asset_no') or not db.get(c, 'fixed_asset', code=r['asset_no']), _tr('资产编号 {v} 已存在', v=r.get('asset_no')))
    from .. import docflow
    aid = docflow.push(c, 'AA-FA', r['id'], user=user)
    cap = to_date(body.get('cap_date')) or today()
    db.update(c, 'fixed_asset', aid, {'acq_date': cap}, raw=True)
    a = db.get(c, 'fixed_asset', aid)
    for x in db.rows(c, 'asset_ledger', asset=aid):
        db.update(c, 'asset_ledger', x['id'], {'date': cap, 'src': r['code']}, raw=True)
    if r.get('equipment'):
        db.update(c, 'equipment', r['equipment'], {'asset_no': a['code']}, raw=True)
    db.update(c, 'asset_accept', r['id'], {'status': 'capitalized', 'cap_date': cap, 'asset': aid, 'asset_no': a['code']}, raw=True)
    return {'msg': _tr('已转固：资产 {code}，原值 {v:g}', code=a['code'], v=a['original'] or 0), 'id': aid, 'url': f'/e/fixed_asset?id={aid}'}


@action('asset_accept', 'return_supplier')
def _aa_ret(c, r, body, user):
    state(r, 'accepting')
    need(r.get('conclusion') in ('fail', 'recheck'), _tr('验收结论为“不合格 / 待复验”才能退回供应商'))
    db.update(c, 'asset_accept', r['id'], {'status': 'returned'}, raw=True)


@router.post('/api/eam/asset/accept_batch')
def accept_batch(body: dict = Body(...), user=Depends(perms.require('asset.asset_accept.capitalize'))):
    """批量验收：{ids, cap_date?}：结论为空的按“合格”验收转固。"""
    from .. import crud
    ok, bad = [], []
    with db.engine.begin() as c:
        for i in body.get('ids') or []:
            r = db.get(c, 'asset_accept', int(i))
            if not r:
                continue
            try:
                with c.begin_nested():
                    if not r.get('conclusion'):
                        db.update(c, 'asset_accept', r['id'], {'conclusion': 'pass'}, raw=True)
                        r = db.get(c, 'asset_accept', r['id'])
                    crud.run_action(c, 'asset_accept', r, 'capitalize', {'cap_date': body.get('cap_date')}, user)
                ok.append(r['code'])
            except HTTPException as ex:
                bad.append({'code': r['code'], 'error': ex.detail})
    return {'ok': True, 'done': ok, 'failed': bad, 'msg': _tr('已验收转固 {n} 张', n=len(ok))}


# ───────────────────────── 调拨移交 ─────────────────────────
@saved('asset_transfer')
def _at_saved(c, rid, user, op):
    if op != 'create':
        return
    x = db.get(c, 'asset_transfer', rid)
    a = db.get(c, 'fixed_asset', x['asset'])
    need(a and a['status'] != 'scrapped', _tr('资产已处置，不能调拨'))
    if x['ttype'] == 'back':
        need(a['status'] == 'lent', _tr('资产不在外借状态'))
    db.update(c, 'asset_transfer', rid, {'from_dept': a.get('dept'), 'from_custodian': a.get('custodian'), 'from_loc': a.get('location'), 'net': a.get('net')}, raw=True)
    if x['ttype'] != 'back':
        db.update(c, 'fixed_asset', a['id'], {'status': 'transferring'}, raw=True)


@action('asset_transfer', 'confirm')
def _at_confirm(c, r, body, user):
    state(r, 'pending', 'out')
    a = db.get(c, 'fixed_asset', r['asset'])
    t = r['ttype']
    vals = {'dept': r.get('to_dept') or a.get('dept'), 'custodian': r.get('to_custodian') or a.get('custodian'), 'location': r.get('to_loc') or a.get('location')}
    if t == 'lend':
        if r['status'] == 'pending':
            vals['status'] = 'lent'
            db.update(c, 'fixed_asset', a['id'], vals, raw=True)
            db.update(c, 'asset_transfer', r['id'], {'status': 'out', 'received_by': body.get('received_by') or r.get('to_custodian') or who(user), 'handed_at': now()}, raw=True)
            ledger(c, {**a, **vals}, 'lend', 0, src=r['code'], handler=who(user), remark=_tr('外借给 {v}', v=vals['dept'] or ''))
            return {'msg': _tr('已外借')}
        state(r, 'out')         # 在外 → 归还确认
        vals = {'status': 'in_use', 'dept': r.get('from_dept'), 'custodian': r.get('from_custodian'), 'location': r.get('from_loc')}
        db.update(c, 'fixed_asset', a['id'], vals, raw=True)
        db.update(c, 'asset_transfer', r['id'], {'status': 'done'}, raw=True)
        ledger(c, {**a, **vals}, 'back', 0, src=r['code'], handler=who(user))
        return {'msg': _tr('外借已归还')}
    vals['status'] = 'in_use'
    db.update(c, 'fixed_asset', a['id'], vals, raw=True)
    db.update(c, 'asset_transfer', r['id'], {'status': 'done', 'received_by': body.get('received_by') or r.get('to_custodian') or who(user), 'handed_at': now()}, raw=True)
    if t == 'back':
        lend = TABLES['asset_transfer']
        for o in db.rows(c, 'asset_transfer', lend.c.asset == a['id'], lend.c.ttype == 'lend', lend.c.status == 'out'):
            db.update(c, 'asset_transfer', o['id'], {'status': 'done'}, raw=True)
    ledger(c, {**a, **vals}, 'back' if t == 'back' else 'transfer', 0, src=r['code'], handler=who(user),
           remark=_tr('{a} → {b}', a=r.get('from_dept') or '', b=vals['dept'] or ''))
    return {'msg': _tr('已交接')}


@router.post('/api/eam/asset/handover_batch')
def handover_batch(body: dict = Body(...), user=Depends(perms.require('asset.asset_transfer.confirm'))):
    from .. import crud
    ok, bad = [], []
    with db.engine.begin() as c:
        for i in body.get('ids') or []:
            r = db.get(c, 'asset_transfer', int(i))
            if not r:
                continue
            try:
                with c.begin_nested():
                    crud.run_action(c, 'asset_transfer', r, 'confirm', {'received_by': body.get('received_by')}, user)
                ok.append(r['code'])
            except HTTPException as ex:
                bad.append({'code': r['code'], 'error': ex.detail})
    return {'ok': True, 'done': ok, 'failed': bad, 'msg': _tr('已移交 {n} 张', n=len(ok))}


# ───────────────────────── 报废 ─────────────────────────
@saved('asset_scrap')
def _as_saved(c, rid, user, op):
    x = db.get(c, 'asset_scrap', rid)
    a = db.get(c, 'fixed_asset', x['asset'])
    if not a:
        return
    years = round(((today() - to_date(a['acq_date'])).days / 365.25), 1) if a.get('acq_date') else None
    net = fnum(a.get('net'), 0)
    db.update(c, 'asset_scrap', rid, {'years_used': years, 'original': a.get('original'), 'accum_depr': a.get('accum_depr'), 'net': net,
                                      'gain_loss': round(fnum(x.get('proceeds'), 0) - net, 2)}, raw=True)


@action('asset_scrap', 'appraise')
def _as_appraise(c, r, body, user):
    state(r, 'draft')
    txt = body.get('appraisal') or r.get('appraisal')
    need(txt, _tr('请写技术鉴定意见'))
    # 使用不到一半年限就报废的，要先做责任认定
    a = db.get(c, 'fixed_asset', r['asset'])
    early = a and a.get('life_months') and r.get('years_used') is not None and r['years_used'] * 12 < a['life_months'] / 2
    db.update(c, 'asset_scrap', r['id'], {'appraisal': txt, 'status': 'liability' if early else 'gm'}, raw=True)
    if not early:
        notify(c, _tr('资产报废 {code} 待总经理审批', code=r['code']), role='manager', level='warn', link=f"/e/asset_scrap?id={r['id']}")
    return {'msg': _tr('未到一半使用年限，先做责任认定') if early else _tr('已提交总经理审批')}


@action('asset_scrap', 'confirm_liability')
def _as_liab(c, r, body, user):
    state(r, 'liability')
    need(body.get('liability'), _tr('请写责任认定'))
    db.update(c, 'asset_scrap', r['id'], {'liability': body['liability'], 'status': 'gm'}, raw=True)
    notify(c, _tr('资产报废 {code} 待总经理审批', code=r['code']), role='manager', level='warn', link=f"/e/asset_scrap?id={r['id']}")


@action('asset_scrap', 'approve')
def _as_approve(c, r, body, user):
    state(r, 'gm')
    db.update(c, 'asset_scrap', r['id'], {'status': 'approved'}, raw=True)


@action('asset_scrap', 'reject')
def _as_reject(c, r, body, user):
    state(r, 'gm', 'liability')
    need(body.get('note'), _tr('请写驳回原因'))
    db.update(c, 'asset_scrap', r['id'], {'status': 'rejected', 'appraisal': (r.get('appraisal') or '') + _tr('\n驳回：{n}', n=body['note'])}, raw=True)


@action('asset_scrap', 'dispose')
def _as_dispose(c, r, body, user):
    state(r, 'approved')
    _as_saved(c, r['id'], user, 'update')
    r = db.get(c, 'asset_scrap', r['id'])
    a = db.get(c, 'fixed_asset', r['asset'])
    ledger(c, a, 'dispose', -fnum(a.get('net'), 0), src=r['code'], handler=who(user), remark=_tr('处置收入 {p:g}，损益 {g:g}', p=r['proceeds'] or 0, g=r['gain_loss'] or 0))
    db.update(c, 'fixed_asset', a['id'], {'status': 'scrapped', 'net': 0}, raw=True)
    db.update(c, 'asset_scrap', r['id'], {'status': 'done'}, raw=True)
    if a.get('equipment'):
        db.update(c, 'equipment', a['equipment'], {'status': 'scrapped'}, raw=True)
    from ..erp import integration          # 原值、累计折旧、处置损益归 ERP 核算：发处置事件（外部 ERP / Webhook 订阅方投递）
    eid = integration.emit(c, 'asset.disposed', 'asset_scrap', r['code'], {'asset': a['code'], 'name': a['name'], 'method': r['method'], 'original': a.get('original'),
                                                                           'accum_depr': a.get('accum_depr'), 'net': r.get('net'), 'proceeds': r.get('proceeds'),
                                                                           'gain_loss': r.get('gain_loss'), 'date': today().isoformat()}, key=f"asset.disposed:{r['code']}")
    return {'msg': _tr('已处置，损益 {g:g}', g=r['gain_loss'] or 0) + (_tr('；已发 ERP 处置事件') if eid else '')}


# ───────────────────────── 折旧 / 对账 ─────────────────────────
def depreciate(c, period: str, user=None) -> dict:
    """按月直线法：月折旧 = 原值 × (1 − 残值率) ÷ 使用月数；同一期间只计一次；净值不低于残值。"""
    n, total = 0, 0.0
    y, m = map(int, period.split('-'))
    end = (date(y + (m == 12), (m % 12) + 1, 1) - timedelta(days=1))
    for a in db.rows(c, 'fixed_asset', TABLES['fixed_asset'].c.status.in_(('in_use', 'idle', 'lent', 'transferring'))):
        if (a.get('last_depr') or '') >= period or not a.get('life_months') or not a.get('original'):
            continue
        if a.get('acq_date') and to_date(a['acq_date']) > end:
            continue
        orig, res = fnum(a['original']), fnum(a.get('residual_pct'), 5) / 100
        monthly = round(orig * (1 - res) / int(a['life_months']), 2)
        floor = orig * res
        amt = min(monthly, max(0.0, fnum(a.get('net'), orig) - floor))
        if amt <= 0:
            db.update(c, 'fixed_asset', a['id'], {'last_depr': period}, raw=True)
            continue
        ledger(c, a, 'depr', -amt, src=_tr('{p} 折旧', p=period), handler=who(user), when=end)
        acc = round(fnum(a.get('accum_depr'), 0) + amt, 2)
        db.update(c, 'fixed_asset', a['id'], {'accum_depr': acc, 'net': round(orig - acc, 2), 'last_depr': period}, raw=True)
        n += 1
        total += amt
    return {'period': period, 'assets': n, 'amount': round(total, 2)}


@router.post('/api/eam/asset/depreciate')
def depr_api(body: dict = Body(default={}), user=Depends(perms.require(P_DEPR))):
    p = body.get('period') or (today().replace(day=1) - timedelta(days=1)).strftime('%Y-%m')
    with db.engine.begin() as c:
        r = depreciate(c, p, user)
    return {'ok': True, **r, 'msg': _tr('{p} 折旧：{n} 项，合计 {a:g}', p=p, n=r['assets'], a=r['amount'])}


@tick(6 * 3600, 'eam_asset_depr')
def depr_tick():
    """每月初自动计上个月的折旧（系统参数 eam_auto_depr=0 关闭）。"""
    with db.engine.begin() as c:
        if str(db.setting(c, 'eam_auto_depr', '1')) == '0':
            return
        if today().day <= 3:
            depreciate(c, (today().replace(day=1) - timedelta(days=1)).strftime('%Y-%m'))


@router.get('/api/eam/asset/reconcile')
def reconcile(start: str = '', end: str = '', user=Depends(perms.require('asset.asset_ledger.read'))):
    """期间对账：每项资产 期初净值（期间开始前最后一条流水的变动后净值）+ 期间变动（按类型）= 期末净值，和卡片净值比对。"""
    s = to_date(start) or today().replace(day=1)
    e = to_date(end) or today()
    lt = TABLES['asset_ledger']
    rows, tot = [], {'opening': 0.0, 'closing': 0.0, 'card': 0.0, 'by_type': {}}
    with db.engine.connect() as c:
        for a in db.rows(c, 'fixed_asset', order=TABLES['fixed_asset'].c.code):
            prev = c.execute(sa.select(lt.c.after_net).where((lt.c.asset == a['id']) & (lt.c.date < s)).order_by(lt.c.date.desc(), lt.c.id.desc()).limit(1)).scalar()
            moves = db.rows(c, 'asset_ledger', lt.c.asset == a['id'], lt.c.date >= s, lt.c.date <= e, order=(lt.c.date, lt.c.id))
            if prev is None and not moves:
                continue
            opening = fnum(prev, 0)
            by = {}
            for m in moves:
                by[m['ctype']] = round(by.get(m['ctype'], 0) + fnum(m['amount'], 0), 2)
            closing = round(opening + sum(by.values()), 2)
            card = None if (a.get('acq_date') and to_date(a['acq_date']) > e) else fnum(a.get('net'), 0)
            last = moves[-1]['after_net'] if moves else prev
            row = {'asset': a['code'], 'name': a['name'], 'dept': a.get('dept'), 'opening': round(opening, 2), 'moves': by, 'closing': closing,
                   'ledger_last': last, 'card_net': card, 'ok': abs(closing - fnum(last, 0)) < 0.01 and (e < today() or card is None or abs(closing - card) < 0.01)}
            rows.append(row)
            tot['opening'] += opening
            tot['closing'] += closing
            tot['card'] += card or 0
            for k, v in by.items():
                tot['by_type'][k] = round(tot['by_type'].get(k, 0) + v, 2)
    tot = {k: (round(v, 2) if isinstance(v, float) else v) for k, v in tot.items()}
    return {'start': s.isoformat(), 'end': e.isoformat(), 'rows': rows, 'total': tot, 'diff': [r for r in rows if not r['ok']]}


@router.get('/api/eam/asset/{aid}/history')
def asset_history(aid: int, user=Depends(perms.require('asset.asset_ledger.read'))):
    with db.engine.connect() as c:
        a = db.get(c, 'fixed_asset', aid)
        need(a, _tr('记录不存在'), 404)
        lt = TABLES['asset_ledger']
        rows = attach_labels(c, 'asset_ledger', db.rows(c, 'asset_ledger', lt.c.asset == aid, order=(lt.c.date, lt.c.id)))
    return {'asset': out([a])[0], 'items': out(rows)}
