"""二期：样品类型 / 样品管理（保存期限、周期复审、剩余天数、到期处置、复审提醒）、实验室（检测能力、资质到期、委托试验 → 报告，不合格自动建 NCR）、
客户满意度调研（发起、回收评分、加权综合分、期间客诉、AI 摘要）。"""
from ..i18n import _tr
import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..db import clock
from ..schema import TABLES
from . import common as K

START = {'receive': '入库日', 'approve': '批准日', 'ship': '出货日', 'produce': '生产日'}
REVIEW_T = {'ok': '可继续使用', 'renew': '需重新封样', 'dispose': '处置'}
DISPOSE = {'destroy': '销毁', 'return': '退还客户', 'extend': '复审续用', 'archive': '转档'}


# ───────────────────────── 样品 ─────────────────────────
def refresh_sample(c, sid) -> dict:
    s = db.get(c, 'retained_sample', sid)
    t = db.get(c, 'sample_type', s['stype']) if s.get('stype') else {}
    t = t or {}
    start = K.as_date(s.get('start_date')) or K.as_date(s.get('created_at')) or K.today()
    years = int(t.get('keep_years') or 0)
    months = int(t.get('review_months') or 0)
    expiry = K.add_months(start, 12 * years) if years else None
    base = K.as_date(s.get('last_review')) or start
    nxt = K.add_months(base, months) if months else None
    today = K.today()
    vals = {'keep_years': years, 'start_point': _tr(START.get(t.get('start') or 'receive', '')), 'dispose': _tr(DISPOSE.get(t.get('dispose') or 'destroy', '')),
            'review_months': months, 'expiry': expiry, 'next_review': nxt, 'start_date': start,
            'keep_left': (expiry - today).days if expiry else None, 'review_left': (nxt - today).days if nxt else None}
    if s.get('status') != 'disposed':
        vals['status'] = 'expired' if expiry and expiry < today else 'review_due' if nxt and nxt <= today else 'stored'
    db.update(c, 'retained_sample', sid, vals, raw=True)
    return vals


@K.on_save('retained_sample')
def _rs_saved(c, rid, user, op):
    refresh_sample(c, rid)


@K.on_save('sample_type')
def _st_saved(c, rid, user, op):
    for s in db.rows(c, 'retained_sample', stype=rid):
        refresh_sample(c, s['id'])


@action('retained_sample', 'review')
def _rs_review(c, s, body, user):
    res = body.get('result') or 'ok'
    vals = {'last_review': K.today(), 'review_result': res}
    if res == 'dispose':
        vals['status'] = 'disposed'
    db.update(c, 'retained_sample', s['id'], vals, raw=True)
    v = refresh_sample(c, s['id'])
    return {'msg': _tr('复审完成：{r}；下次复审 {d}', r=_tr(REVIEW_T[res]), d=v.get('next_review') or '—')}


@action('retained_sample', 'dispose')
def _rs_dispose(c, s, body, user):
    db.update(c, 'retained_sample', s['id'], {'status': 'disposed'}, raw=True)
    return {'msg': _tr('已处置（{v}）', v=s.get('dispose') or '')}


K.states('retained_sample', review=['stored', 'review_due', 'expired'], dispose=['stored', 'review_due', 'expired'])
K.form('retained_sample', 'review', K.fld('result', '复审结论', 'enum', enum={'ok': '可继续使用', 'renew': '需重新封样', 'dispose': '处置'}, default='ok'))


def sample_reminders(c) -> dict:
    out = {'refreshed': 0, 'notified': 0}
    ntc = TABLES['notice']
    for s in db.rows(c, 'retained_sample', TABLES['retained_sample'].c.status != 'disposed'):
        v = refresh_sample(c, s['id'])
        out['refreshed'] += 1
        st = v.get('status')
        if st in ('review_due', 'expired'):
            title = _tr('留样{v}：{code} {n}', v=_tr('待复审') if st == 'review_due' else _tr('已超期'), code=s['code'], n=s['name'])
            day0 = clock.now().replace(hour=0, minute=0, second=0)
            if not c.execute(sa.select(ntc.c.id).where((ntc.c.title == title) & (ntc.c.time >= day0)).limit(1)).first():
                K.notify(c, 'qc,warehouse', title, _tr('存放位置：{l}；到期处置：{d}', l=s.get('location') or '—', d=v.get('dispose') or ''), level='warn',
                         link=f"/e/retained_sample?id={s['id']}")
                out['notified'] += 1
    return out


# ───────────────────────── 实验室 ─────────────────────────
@K.on_save('lab_qual')
def _lq_saved(c, rid, user, op):
    from .improve import expiry_state
    q = db.get(c, 'lab_qual', rid)
    st = expiry_state(q.get('expiry'), 90)
    if st != q.get('status'):
        db.update(c, 'lab_qual', rid, {'status': st}, raw=True)


@action('lab_test', 'receive')
def _lt_receive(c, t, body, user):
    K.need(t, 'requested')
    db.update(c, 'lab_test', t['id'], {'status': 'testing', 'sent': t.get('sent') or K.today(), 'tester': t.get('tester') or K.who(user)}, raw=True)
    return {'msg': _tr('已接样，检测中')}


def _report(ok):
    def fn(c, t, body, user):
        K.need(t, 'testing', 'requested')
        vals = {'status': 'reported', 'conclusion': 'OK' if ok else 'NG', 'reported': K.today(), 'data': body.get('data') or t.get('data')}
        msg = _tr('已出报告：合格') if ok else _tr('已出报告：不合格')
        if not ok and not t.get('ncr'):
            nid = db.insert(c, 'ncr', {'material': t.get('material'), 'lot': t.get('lot'), 'qty': 1, 'found_at': clock.now(), 'found_by': t.get('tester') or K.who(user),
                                       'source': 'manual', 'disposition': 'pending', 'status': 'open', 'station': _tr('实验室'),
                                       'root_cause': _tr('实验室报告 {code} 不合格：{v}', code=t['code'], v=t.get('items') or '')}, raw=True)
            vals['ncr'] = nid
            from . import common
            common.saved(c, 'ncr', nid)
            msg += _tr('，已建不合格品 {code}', code=db.get(c, 'ncr', nid)['code'])
        db.update(c, 'lab_test', t['id'], vals, raw=True)
        return {'msg': msg}
    return fn


action('lab_test', 'report_ok')(_report(True))
action('lab_test', 'report_ng')(_report(False))
K.states('lab_test', receive=['requested'], report_ok=['requested', 'testing'], report_ng=['requested', 'testing'])
K.form('lab_test', 'report_ok', K.fld('data', '检测数据', 'text'))
K.form('lab_test', 'report_ng', K.fld('data', '检测数据', 'text'))


# ───────────────────────── 客户满意度 ─────────────────────────
W = {'quality': 0.4, 'delivery': 0.3, 'service': 0.3}


def _overall(s):
    xs = [(W[k], s.get(k)) for k in W if s.get(k) is not None]
    if not xs:
        return None
    return round(sum(w * v for w, v in xs) / sum(w for w, _ in xs), 1)


def _complaints(c, s):
    cu = db.get(c, 'customer', s['customer']) or {}
    a, b = K.period_range(s.get('period') or '')
    ct = TABLES['complaint']
    from datetime import datetime
    return c.execute(sa.select(sa.func.count()).select_from(ct).where(ct.c.customer.in_([cu.get('code'), cu.get('name')]) &
                                                                       (ct.c.received_at >= datetime(a.year, a.month, a.day)) &
                                                                       (ct.c.received_at < datetime(b.year, b.month, b.day)))).scalar() or 0


@K.on_save('satisfaction_survey')
def _sv_saved(c, rid, user, op):
    s = db.get(c, 'satisfaction_survey', rid)
    vals = {'overall': _overall(s), 'complaints': _complaints(c, s)}
    if vals['overall'] is not None and s['status'] == 'sent':
        vals['status'] = 'returned'
    db.update(c, 'satisfaction_survey', rid, vals, raw=True)


@action('satisfaction_survey', 'record')
def _sv_record(c, s, body, user):
    vals = {}
    for k in ('quality', 'delivery', 'service'):
        if body.get(k) not in (None, ''):
            v = float(body[k])
            if not 0 <= v <= 100:
                raise HTTPException(400, _tr('评分取 0–100'))
            vals[k] = v
    if body.get('comments'):
        vals['comments'] = body['comments']
    s2 = {**s, **vals}
    vals.update({'overall': _overall(s2), 'complaints': _complaints(c, s2), 'status': 'returned', 'survey_date': s.get('survey_date') or K.today()})
    db.update(c, 'satisfaction_survey', s['id'], vals, raw=True)
    return {'msg': _tr('已回收：综合 {v} 分', v=vals['overall'] if vals['overall'] is not None else '—')}


@action('satisfaction_survey', 'analyze')
def _sv_analyze(c, s, body, user):
    from . import ai_qms
    text, by = ai_qms.survey_summary(c, s, _complaints(c, s))
    db.update(c, 'satisfaction_survey', s['id'], {'summary': text, 'status': 'analyzed'}, raw=True)
    return {'msg': _tr('已生成分析摘要（{by}）', by=_tr('大模型') if by == 'ai' else _tr('规则'))}


K.states('satisfaction_survey', record=['sent', 'returned'], analyze=['returned', 'analyzed'])
K.form('satisfaction_survey', 'record', K.fld('quality', '产品质量', 'int'), K.fld('delivery', '交付及时', 'int'), K.fld('service', '服务响应', 'int'),
       K.fld('comments', '客户意见', 'text'))


def launch_surveys(c, period, customers=None) -> int:
    ct = TABLES['customer']
    rows = db.rows(c, 'customer', *([ct.c.id.in_(customers)] if customers else [ct.c.active.isnot(False)]))
    n = 0
    for cu in rows:
        if db.get(c, 'satisfaction_survey', customer=cu['id'], period=period):
            continue
        db.insert(c, 'satisfaction_survey', {'customer': cu['id'], 'period': period, 'survey_date': K.today(), 'status': 'sent'}, raw=True)
        n += 1
    if n:
        K.notify(c, 'sales,qc', _tr('客户满意度调研 {p} 已发起 {n} 份', p=period, n=n), _tr('回收后在"客户满意度"里录入评分'), link='/e/satisfaction_survey')
    return n
