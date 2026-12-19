"""质量指标的内置计算口径、质量目标（当前值 / 达成率 / 状态）、预警规则评估与升级、质量成本（归集 / 报表）、供应商绩效、客户记分卡、仪表板数据。

所有口径都直接查业务表（检验记录、报工、不合格品、客诉、发运、8D、SCAR、收货、审核发现、量具、质量成本），统计期间按数据时钟往前 N 天。
"""
from ..i18n import _tr
from collections import defaultdict
from datetime import date, datetime, timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..db import clock
from ..schema import TABLES
from ..schema_qms_ext import CALCS
from . import common as K

UNIT = {'iqc_pass': '%', 'ipqc_pass': '%', 'oqc_pass': '%', 'fpy': '%', 'ncr_count': '', 'scrap_rate': '%', 'customer_ppm': 'PPM', 'complaint_count': '',
        'capa_ontime': '%', 'scar_close': '%', 'supplier_ppm': 'PPM', 'audit_close': '%', 'copq_amount': '元', 'otd': '%', 'gauge_ok': '%', 'capa_overdue': ''}
FORMULA = {'iqc_pass': '合格批数 / 已判定来料批数', 'ipqc_pass': '合格单数 / 过程检验单数', 'oqc_pass': '合格单数 / 出货（成品）检验单数',
           'fpy': '报工合格数 / （合格 + 不良）', 'ncr_count': '期间发现的不合格品单数', 'scrap_rate': '报废数量 / 报工总数', 'customer_ppm': '客诉数量 / 发运数量 × 10⁶',
           'complaint_count': '期间登记的客户投诉数', 'capa_ontime': '按期关闭的 8D / 期间关闭的 8D', 'scar_close': '已验证或关闭的 SCAR / 期间发出的 SCAR',
           'supplier_ppm': '来料不合格数量 / 到货数量 × 10⁶', 'audit_close': '已关闭发现项 / 期间发现项', 'copq_amount': '期间质量成本合计',
           'otd': '按计划发车的装车单 / 已发运装车单', 'gauge_ok': '有效量具 / 在用量具', 'capa_overdue': '超过截止日期未关闭的 8D'}


def _win(days, end=None):
    end = end or (clock.now() + timedelta(seconds=1))
    if isinstance(end, date) and not isinstance(end, datetime):
        end = datetime(end.year, end.month, end.day)
    return end - timedelta(days=days or 30), end


def _ratio(num, den, pct=True, scale=None):
    if not den:
        return None
    v = num / den * (scale or (100 if pct else 1))
    return round(v, 2)


def calc(c, key, days=30, end=None, customer=None, supplier=None) -> dict:
    """内置口径：{value, num, den, unit, formula}。value None = 没有数据。"""
    s, e = _win(days, end)
    T = TABLES
    num = den = None
    if key in ('iqc_pass', 'ipqc_pass', 'oqc_pass'):
        rt = T['insp_record']
        types = {'iqc_pass': ('IQC',), 'ipqc_pass': ('IPQC', 'patrol', 'PQC'), 'oqc_pass': ('OQC', 'FQC')}[key]
        q = sa.select(rt.c.result, sa.func.count()).where(rt.c.itype.in_(types) & rt.c.result.in_(('OK', 'NG')) & (rt.c.time >= s) & (rt.c.time < e)).group_by(rt.c.result)
        cnt = {r[0]: r[1] for r in c.execute(q)}
        num, den = cnt.get('OK', 0), cnt.get('OK', 0) + cnt.get('NG', 0)
        val = _ratio(num, den)
    elif key in ('fpy', 'scrap_rate'):
        rp = T['report']
        g, ng = c.execute(sa.select(sa.func.sum(rp.c.qty_good), sa.func.sum(rp.c.qty_ng)).where((rp.c.end >= s) & (rp.c.end < e))).first()
        g, ng = g or 0, ng or 0
        if key == 'fpy':
            num, den = g, g + ng
        else:
            nt = T['ncr']
            num = c.execute(sa.select(sa.func.sum(nt.c.qty)).where((nt.c.disposition == 'scrap') & (nt.c.found_at >= s) & (nt.c.found_at < e))).scalar() or 0
            den = g + ng
        val = _ratio(num, den)
    elif key == 'ncr_count':
        nt = T['ncr']
        val = num = c.execute(sa.select(sa.func.count()).select_from(nt).where((nt.c.found_at >= s) & (nt.c.found_at < e))).scalar() or 0
    elif key in ('complaint_count', 'customer_ppm'):
        ct = T['complaint']
        q = sa.select(sa.func.count(), sa.func.sum(ct.c.qty)).where((ct.c.received_at >= s) & (ct.c.received_at < e))
        if customer:
            q = q.where(ct.c.customer == customer)
        n, qty = c.execute(q).first()
        if key == 'complaint_count':
            val = num = n or 0
        else:
            sh = T['shipment']
            q2 = sa.select(sa.func.sum(sh.c.qty)).where((sh.c.time >= s) & (sh.c.time < e))
            if customer:
                q2 = q2.where(sh.c.customer == customer)
            num, den = qty or 0, c.execute(q2).scalar() or 0
            val = _ratio(num, den, scale=1e6)
    elif key in ('capa_ontime', 'capa_overdue'):
        r8 = T['report_8d']
        if key == 'capa_overdue':
            val = num = c.execute(sa.select(sa.func.count()).select_from(r8).where((r8.c.status != 'closed') & r8.c.due.isnot(None) & (r8.c.due < K.today()))).scalar() or 0
        else:
            rows = db.rows(c, 'report_8d', r8.c.status == 'closed', r8.c.closed_at >= s, r8.c.closed_at < e)
            den = len(rows)
            num = sum(1 for r in rows if not (r.get('due') or r.get('d8_due')) or r['closed_at'].date() <= (r.get('due') or r.get('d8_due')))
            val = _ratio(num, den)
    elif key == 'scar_close':
        sc = T['scar']
        q = sa.select(sc.c.status).where((sc.c.issued >= s.date()) & (sc.c.issued < e.date() + timedelta(days=1)))
        if supplier:
            sp = db.get(c, 'supplier', supplier) or {}
            q = q.where(sc.c.supplier.in_([sp.get('name'), sp.get('code')]))
        st = [r[0] for r in c.execute(q)]
        num, den = sum(1 for x in st if x in ('verified', 'closed')), len(st)
        val = _ratio(num, den)
    elif key == 'supplier_ppm':
        rl, pr = T['receipt_line'], T['purchase_receipt']
        q = sa.select(sa.func.sum(rl.c.qty), sa.func.sum(rl.c.qty_rejected)).select_from(rl.join(pr, pr.c.id == rl.c.purchase_receipt)).where(
            (pr.c.receive_date >= s.date()) & (pr.c.receive_date < e.date() + timedelta(days=1)) & pr.c.status.in_(('done', 'inspecting')))
        if supplier:
            q = q.where(pr.c.supplier == supplier)
        qty, rej = c.execute(q).first()
        num, den = rej or 0, qty or 0
        val = _ratio(num, den, scale=1e6)
    elif key == 'audit_close':
        ft = T['audit_finding']
        st = [r[0] for r in c.execute(sa.select(ft.c.status).where((ft.c.created_at >= s) & (ft.c.created_at < e)))]
        num, den = sum(1 for x in st if x == 'closed'), len(st)
        val = _ratio(num, den)
    elif key == 'copq_amount':
        qt = T['copq_entry']
        val = num = round(c.execute(sa.select(sa.func.sum(qt.c.amount)).where((qt.c.date >= s.date()) & (qt.c.date < e.date() + timedelta(days=1)))).scalar() or 0, 2)
    elif key == 'otd':
        lt = T['ship_load']
        rows = db.rows(c, 'ship_load', lt.c.status == 'shipped', lt.c.shipped_at >= s, lt.c.shipped_at < e)
        if customer:
            rows = [r for r in rows if r.get('customer') == customer]
        den = len(rows)
        num = sum(1 for r in rows if not r.get('plan_time') or r['shipped_at'] <= r['plan_time'] + timedelta(hours=24))
        val = _ratio(num, den)
    elif key == 'gauge_ok':
        gt = T['gauge']
        st = [r[0] for r in c.execute(sa.select(gt.c.status).where(gt.c.status != 'scrapped'))]
        num, den = sum(1 for x in st if x in ('active', 'due')), len(st)
        val = _ratio(num, den)
    else:
        raise HTTPException(400, _tr('没有这个计算口径：{k}', k=key))
    return {'key': key, 'name': _tr(CALCS.get(key, key)), 'value': val, 'num': num, 'den': den, 'unit': UNIT.get(key, ''), 'formula': _tr(FORMULA.get(key, '')),
            'days': days}


def fmt(r):
    v = r.get('value') if isinstance(r, dict) else r
    if v is None:
        return '—'
    u = r.get('unit', '') if isinstance(r, dict) else ''
    money = isinstance(r, dict) and r.get('key') == 'copq_amount'
    return (f'{v:.1f}%' if u == '%' else f'{v:,.0f} PPM' if u == 'PPM' else f'{v:,.2f}' if money else f'{v:g}')


# ───────────────────────── 质量目标 ─────────────────────────
def compute_objective(c, o) -> dict:
    m = db.get(c, 'quality_metric', o['metric']) if o.get('metric') else None
    if not m:
        raise HTTPException(400, _tr('请先选 KPI 指标'))
    vals = {'formula': m.get('formula') or _tr(FORMULA.get(m.get('calc') or '', '')), 'num_src': m.get('num_src'), 'den_src': m.get('den_src')}
    cur = o.get('current')
    if m.get('source') == 'qms' and m.get('calc'):
        r = calc(c, m['calc'], o.get('days') or 30)
        cur = r['value']
        vals['formula'] = vals['formula'] or r['formula']
        if r['num'] is not None:
            vals['num_src'] = vals['num_src'] or _tr('分子 {n}', n=r['num'])
        if r['den'] is not None:
            vals['den_src'] = vals['den_src'] or _tr('分母 {n}', n=r['den'])
    tgt = o.get('target')
    lower = m.get('direction') == 'lower'
    if cur is None or tgt is None:
        vals.update({'current': cur, 'attain': None, 'status': 'pending'})
    else:
        attain = (100.0 if cur <= tgt else (tgt / cur * 100 if cur else 100.0)) if lower else (cur / tgt * 100 if tgt else 100.0)
        met = cur <= tgt if lower else cur >= tgt
        vals.update({'current': round(cur, 4), 'attain': round(min(attain, 999), 1), 'status': 'met' if met else 'watch' if attain >= 90 else 'missed'})
    vals['computed_at'] = clock.now()
    db.update(c, 'quality_objective', o['id'], vals, raw=True)
    return vals


@action('quality_objective', 'compute')
def _obj_compute(c, o, body, user):
    v = compute_objective(c, o)
    return {'msg': _tr('当前值 {c}，达成率 {a}%：{s}', c=v.get('current') if v.get('current') is not None else '—', a=v.get('attain') if v.get('attain') is not None else '—',
                       s=_tr(OBJ_ST[v['status']]))}


@K.on_save('quality_objective')
def _obj_saved(c, rid, user, op):
    try:
        compute_objective(c, db.get(c, 'quality_objective', rid))
    except HTTPException:
        pass


@K.on_save('quality_metric')
def _metric_saved(c, rid, user, op):
    m = db.get(c, 'quality_metric', rid)
    if m.get('calc') and not m.get('formula'):
        db.update(c, 'quality_metric', rid, {'formula': _tr(FORMULA.get(m['calc'], '')), 'unit': m.get('unit') or UNIT.get(m['calc'], '')}, raw=True)


# ───────────────────────── 预警规则 ─────────────────────────
OBJ_ST = {'met': '达标', 'watch': '需关注', 'missed': '未达标', 'pending': '待计算'}
PERIOD_T = {'monthly': '月', 'quarterly': '季', 'yearly': '年'}
OPT = {'gt': (lambda a, b: a > b, '>'), 'ge': (lambda a, b: a >= b, '≥'), 'lt': (lambda a, b: a < b, '<'), 'le': (lambda a, b: a <= b, '≤')}


def evaluate_rule(c, r) -> dict:
    res = calc(c, r['metric'], r.get('days') or 7)
    v = res['value']
    fn, sym = OPT.get(r.get('op') or 'gt', OPT['gt'])
    hit = v is not None and fn(v, float(r['threshold']))
    vals = {'value': v, 'cond_text': _tr('{m} {op} {t}（近 {d} 天）', m=res['name'], op=sym, t=r['threshold'], d=r.get('days') or 7)}
    now = clock.now()
    title = _tr('质量预警：{n}（当前 {v}）', n=r['name'], v=fmt(res))
    if hit:
        if (r.get('state') or 'ok') == 'ok':
            vals.update({'state': 'alert', 'fired_at': now, 'fires': (r.get('fires') or 0) + 1})
            K.notify(c, r.get('notify') or 'qc', title, vals['cond_text'], level='warn', channel=r.get('channel') or 'inbox', webhook=r.get('webhook') or '',
                     link=f"/e/qms_alert_rule?id={r['id']}")
        elif r.get('state') == 'alert' and r.get('fired_at') and (now - r['fired_at']).total_seconds() >= float(24 if r.get('escalate_h') is None else r['escalate_h']) * 3600:
            vals['state'] = 'escalated'
            K.notify(c, r.get('escalate_to') or 'manager', _tr('预警升级：') + title, _tr('超过 {h} 小时仍未恢复；') + vals['cond_text'], level='urgent',
                     channel=r.get('channel') or 'inbox', webhook=r.get('webhook') or '', link=f"/e/qms_alert_rule?id={r['id']}")
    else:
        vals['state'] = 'ok'
    db.update(c, 'qms_alert_rule', r['id'], vals, raw=True)
    return {**vals, 'hit': hit}


@action('qms_alert_rule', 'evaluate')
def _alert_eval(c, r, body, user):
    v = evaluate_rule(c, r)
    return {'msg': _tr('当前值 {v}：{s}', v=v['value'] if v['value'] is not None else '—', s=_tr('触发预警') if v['hit'] else _tr('正常'))}


@K.on_save('qms_alert_rule')
def _alert_saved(c, rid, user, op):
    r = db.get(c, 'qms_alert_rule', rid)
    fn, sym = OPT.get(r.get('op') or 'gt', OPT['gt'])
    db.update(c, 'qms_alert_rule', rid, {'cond_text': _tr('{m} {op} {t}（近 {d} 天）', m=_tr(CALCS.get(r['metric'], r['metric'])), op=sym, t=r['threshold'], d=r.get('days') or 7)}, raw=True)


def evaluate_all(c) -> int:
    n = 0
    for r in db.rows(c, 'qms_alert_rule', status='active'):
        if evaluate_rule(c, r)['hit']:
            n += 1
    return n


# ───────────────────────── 质量成本 ─────────────────────────
def post_copq(c, category, item, amount, ref, material=None, remark=None, d=None, source='auto'):
    qt = TABLES['copq_entry']
    if ref and c.execute(sa.select(qt.c.id).where((qt.c.ref == ref) & (qt.c.item == item) & (qt.c.source == 'auto')).limit(1)).first():
        return None
    d = K.as_date(d) or K.today()
    return db.insert(c, 'copq_entry', {'period': d.strftime('%Y-%m'), 'date': d, 'category': category, 'item': item, 'amount': round(float(amount), 2), 'material': material,
                                       'ref': ref, 'source': source, 'remark': (remark or '')[:190]}, raw=True)


def _price(c, material):
    m = db.get(c, 'material', material) if material else None
    if not m:
        return 0.0
    ic = db.get(c, 'inv_cost', material=material)
    return float((ic or {}).get('avg_cost') or m.get('price') or 0)


def ncr_cost(c, n, disp='scrap') -> float:
    mat = n.get('material')
    if not mat and n.get('work_order'):
        mat = (db.get(c, 'work_order', n['work_order']) or {}).get('product')
    amt = (n.get('qty') or 1) * _price(c, mat)
    if disp == 'rework':
        amt *= float(db.setting(c, 'qms_rework_cost_pct', 20) or 20) / 100.0
    return round(amt, 2)


def collect(c, period=None) -> dict:
    """自动归集一个期间（YYYY-MM，默认本月）的质量成本：报废 / 返修（内部失败）、来料拒收（内部失败，可向供方追偿）、客诉（外部失败）、
    检验 / 校准（鉴定）、培训 / 审核（预防）。单价取存货移动平均或物料单价；人工类按系统参数 qms_cost_*（元）。同一来源单据只记一次。"""
    s, e = K.period_range(period or K.today().strftime('%Y-%m'))
    S0, E0 = datetime(s.year, s.month, s.day), datetime(e.year, e.month, e.day)
    made = defaultdict(int)
    nt = TABLES['ncr']
    for n in db.rows(c, 'ncr', nt.c.disposition.in_(('scrap', 'rework')), nt.c.found_at >= S0, nt.c.found_at < E0):
        if n.get('copq_posted'):
            continue
        amt = ncr_cost(c, n, n['disposition'])
        if amt and post_copq(c, 'internal', _tr('报废') if n['disposition'] == 'scrap' else _tr('返工/返修'), amt, n['code'], n.get('material'), d=n['found_at']):
            db.update(c, 'ncr', n['id'], {'copq_posted': True}, raw=True)
            made['internal'] += 1
    rl, pr = TABLES['receipt_line'], TABLES['purchase_receipt']
    for x in c.execute(sa.select(rl.c.id, rl.c.material, rl.c.qty_rejected, pr.c.code, pr.c.receive_date).select_from(rl.join(pr, pr.c.id == rl.c.purchase_receipt)).where(
            (rl.c.qty_rejected > 0) & (pr.c.receive_date >= s) & (pr.c.receive_date < e))):
        if post_copq(c, 'internal', _tr('来料不良'), (x.qty_rejected or 0) * _price(c, x.material) * 0.1, f'{x.code}-{x.id}', x.material, _tr('来料拒收的处理费用（按货值 10%）'), x.receive_date):
            made['internal'] += 1
    ct = TABLES['complaint']
    for cm in db.rows(c, 'complaint', ct.c.received_at >= S0, ct.c.received_at < E0):
        amt = (cm.get('qty') or 0) * _price(c, cm.get('material'))
        if amt and post_copq(c, 'external', _tr('客诉处理'), amt, cm['code'], cm.get('material'), d=cm['received_at']):
            made['external'] += 1
    cost_insp = float(db.setting(c, 'qms_cost_insp', 20) or 20)
    rt = TABLES['insp_record']
    n_insp = c.execute(sa.select(sa.func.count()).select_from(rt).where((rt.c.time >= S0) & (rt.c.time < E0) & rt.c.result.in_(('OK', 'NG')))).scalar() or 0
    if n_insp and post_copq(c, 'appraisal', _tr('检验人工'), n_insp * cost_insp, f"INSP-{s:%Y%m}", remark=_tr('{n} 张检验单 × {v} 元', n=n_insp, v=cost_insp), d=e - timedelta(days=1)):
        made['appraisal'] += 1
    gc = TABLES['gauge_cal']
    cost_cal = float(db.setting(c, 'qms_cost_cal', 200) or 200)
    for g in db.rows(c, 'gauge_cal', gc.c.cal_date >= s, gc.c.cal_date < e):
        if post_copq(c, 'appraisal', _tr('量具校准'), cost_cal if g.get('agency') == 'external' else cost_cal / 4, g['code'], d=g['cal_date']):
            made['appraisal'] += 1
    tp = TABLES['training_plan']
    cost_h = float(db.setting(c, 'qms_cost_training_h', 100) or 100)
    for t in db.rows(c, 'training_plan', tp.c.plan_date >= s, tp.c.plan_date < e, tp.c.status == 'done'):
        n = max(1, t.get('n_trainees') or 1)
        if post_copq(c, 'prevention', _tr('质量培训'), (t.get('hours') or 1) * n * cost_h, t['code'], remark=_tr('{n} 人 × {h} 小时', n=n, h=t.get('hours') or 1), d=t['plan_date']):
            made['prevention'] += 1
    au = TABLES['qms_audit']
    cost_au = float(db.setting(c, 'qms_cost_audit', 1500) or 1500)
    for a in db.rows(c, 'qms_audit', au.c.actual_date >= s, au.c.actual_date < e):
        if post_copq(c, 'prevention' if a.get('kind') == 'internal' else 'appraisal', _tr('审核费用'), cost_au, a['code'], d=a['actual_date']):
            made['prevention' if a.get('kind') == 'internal' else 'appraisal'] += 1
    return {'period': period or K.today().strftime('%Y-%m'), 'created': dict(made), 'total': sum(made.values())}


CATS = ['prevention', 'appraisal', 'internal', 'external']


def copq_report(c, year: int) -> dict:
    qt = TABLES['copq_entry']
    rows = db.rows(c, 'copq_entry', qt.c.date >= date(year - 1, 1, 1), qt.c.date < date(year + 1, 1, 1))
    cut = K.today() if K.today().year == year else date(year, 12, 31)
    prev_cut = date(year - 1, cut.month, min(cut.day, 28))
    items = {}
    for r in rows:
        d = K.as_date(r['date'])
        key = (r['category'], r['item'])
        it = items.setdefault(key, {'category': r['category'], 'item': r['item'], 'q': [0.0, 0.0, 0.0, 0.0], 'ytd': 0.0, 'prev': 0.0})
        if d.year == year:
            it['q'][(d.month - 1) // 3] += r['amount'] or 0
            if d <= cut:
                it['ytd'] += r['amount'] or 0
        elif d.year == year - 1 and d <= prev_cut:
            it['prev'] += r['amount'] or 0
    total = sum(x['ytd'] for x in items.values()) or 0
    out = []
    for x in sorted(items.values(), key=lambda z: (CATS.index(z['category']) if z['category'] in CATS else 9, -z['ytd'])):
        out.append({**x, 'q': [round(v, 2) for v in x['q']], 'ytd': round(x['ytd'], 2), 'share': round(x['ytd'] / total * 100, 1) if total else 0,
                    'yoy': round((x['ytd'] - x['prev']) / x['prev'] * 100, 1) if x['prev'] else None})
    cats = []
    for k in CATS:
        xs = [x for x in out if x['category'] == k]
        ytd = sum(x['ytd'] for x in xs)
        prev = sum(items[(x['category'], x['item'])]['prev'] for x in xs)
        cats.append({'category': k, 'q': [round(sum(x['q'][i] for x in xs), 2) for i in range(4)], 'ytd': round(ytd, 2),
                     'share': round(ytd / total * 100, 1) if total else 0, 'yoy': round((ytd - prev) / prev * 100, 1) if prev else None})
    return {'year': year, 'items': out, 'categories': cats, 'total': round(total, 2), 'cut': cut.isoformat(),
            'failure_share': round(sum(x['ytd'] for x in cats if x['category'] in ('internal', 'external')) / total * 100, 1) if total else None}


# ───────────────────────── 供应商绩效 ─────────────────────────
def grade_of(score):
    if score is None:
        return None
    return 'A' if score >= 90 else 'B' if score >= 75 else 'C' if score >= 60 else 'D'


def supplier_score(c, supplier_id, start: date, end: date) -> dict:
    rl, pr, pl, rt = TABLES['receipt_line'], TABLES['purchase_receipt'], TABLES['po_line'], TABLES['insp_record']
    lines = [dict(x) for x in c.execute(sa.select(rl.c.qty, rl.c.qty_rejected, rl.c.insp_record, pr.c.receive_date, pl.c.due).select_from(
        rl.join(pr, pr.c.id == rl.c.purchase_receipt).outerjoin(pl, pl.c.id == rl.c.po_line)).where(
        (pr.c.supplier == supplier_id) & (pr.c.receive_date >= start) & (pr.c.receive_date < end) & pr.c.status.in_(('done', 'inspecting')))).mappings()]
    ids = [x['insp_record'] for x in lines if x['insp_record']]
    res = {r[0]: r[1] for r in c.execute(sa.select(rt.c.id, rt.c.result).where(rt.c.id.in_(ids or [-1])))}
    judged = [res[i] for i in ids if res.get(i) in ('OK', 'NG')]
    exempt = sum(1 for x in lines if not x['insp_record'])
    pass_rate = round((sum(1 for x in judged if x == 'OK') + exempt) / (len(judged) + exempt) * 100, 1) if (judged or exempt) else None
    qty = sum(x['qty'] or 0 for x in lines)
    ppm = round(sum(x['qty_rejected'] or 0 for x in lines) / qty * 1e6) if qty else None
    otd_n = sum(1 for x in lines if not x['due'] or K.as_date(x['receive_date']) <= K.as_date(x['due']))
    otd = round(otd_n / len(lines) * 100, 1) if lines else None
    sp = db.get(c, 'supplier', supplier_id)
    sc = TABLES['scar']
    scars = db.rows(c, 'scar', sc.c.supplier.in_([sp['name'], sp['code']]), sc.c.issued >= start, sc.c.issued < end)
    resp = [K.days_between(x['issued'], x['responded_at']) for x in scars if x.get('responded_at') and x.get('issued')]
    late = sum(1 for x in scars if x.get('due') and ((x.get('responded_at') and K.as_date(x['responded_at']) > x['due']) or (not x.get('responded_at') and K.today() > x['due'])))
    open_ = sum(1 for x in scars if x['status'] not in ('verified', 'closed'))
    avg_resp = round(sum(resp) / len(resp), 1) if resp else None
    # 没有数据的项不打分（和采购记分卡 pu/perf 同一口径，2.0.2）：以前缺的项按满分算，只有 SCAR、没有来料的供应商总分 100、等级 A。
    #   来料合格率 / PPM / 交付：本期没有来料（或来料还没判定）就没有数据；响应时效：有 SCAR 但还没回复 → 没有数据；
    #   本期有来料、没有 SCAR → 响应 / SCAR 关闭照旧算满分（交过货、没出要整改的问题，是数据）；
    #   来料三项都没有数据 → 总分、等级为空（数据不足），不参与排名：只凭 SCAR 的响应 / 关闭打不出质量总分；
    #   其余按有数据的项加权（权重归一）。
    s_pass = pass_rate / 100 if pass_rate is not None else None
    s_ppm = max(0.0, 1 - ppm / 10000) if ppm is not None else None
    s_otd = otd / 100 if otd is not None else None
    if scars:
        s_resp = None if avg_resp is None else 1.0 if avg_resp <= 7 else max(0.0, 1 - (avg_resp - 7) / 23)
        s_scar = (len(scars) - open_) / len(scars)
    else:
        s_resp = s_scar = 1.0 if lines else None
    items = [(_tr('来料合格率'), 40, s_pass), ('PPM', 20, s_ppm), (_tr('交付达成'), 25, s_otd), (_tr('响应时效'), 10, s_resp), (_tr('SCAR关闭'), 5, s_scar)]
    incoming = any(s is not None for _, _, s in items[:3])
    wsum = sum(w for _, w, s in items if s is not None)
    total = round(sum(w * s for _, w, s in items if s is not None) / wsum * 100, 1) if incoming and wsum else None
    parts = [{'k': k, 'w': w, 's': round(s * w, 1)} if s is not None else {'k': k, 'w': w, 's': None, 'note': _tr('无数据，不计分')} for k, w, s in items]
    detail = {'lots': len(lines), 'judged': len(judged), 'exempt': exempt, 'qty': qty, 'scars': len(scars), 'parts': parts}
    if total is None:
        detail['note'] = _tr('数据不足：本期没有来料数据，不计总分和等级')
    return {'pass_rate': pass_rate, 'ppm': ppm, 'otd': otd, 'resp_days': avg_resp,
            'resp_text': (_tr('准时') if not late else _tr('超时{n}次', n=late)) if scars else _tr('无 SCAR'),
            'scar_open': open_, 'scar_text': (_tr('已关闭') if not open_ else _tr('{n}项开放', n=open_)) if scars else '—', 'total': total, 'grade': grade_of(total),
            'detail': detail}


def compute_perf(c, period, supplier=None) -> list:
    s, e = K.period_range(period)
    pr = TABLES['purchase_receipt']
    q = sa.select(pr.c.supplier).where((pr.c.receive_date >= s) & (pr.c.receive_date < e)).distinct()
    sids = [r[0] for r in c.execute(q) if r[0]]
    if supplier:
        sids = [int(supplier)]
    out = []
    for sid in sids:
        sc = supplier_score(c, sid, s, e)
        ex = db.get(c, 'supplier_perf', period=period, supplier=sid)
        vals = {k: sc[k] for k in ('pass_rate', 'ppm', 'otd', 'resp_days', 'resp_text', 'scar_open', 'scar_text', 'total', 'grade', 'detail')}
        vals['status'] = 'done'
        if ex:
            db.update(c, 'supplier_perf', ex['id'], vals, raw=True)
            rid = ex['id']
        else:
            rid = db.insert(c, 'supplier_perf', {'period': period, 'supplier': sid, **vals}, raw=True)
        db.update(c, 'supplier', sid, {'iqc_rate': sc['pass_rate'], 'q_score': sc['total'], 'grade': sc['grade']}, raw=True)
        out.append({'id': rid, 'supplier': sid, **vals})
    return out


@action('supplier_perf', 'compute')
def _perf_compute(c, r, body, user):
    s, e = K.period_range(r['period'])
    sc = supplier_score(c, r['supplier'], s, e)
    vals = {k: sc[k] for k in ('pass_rate', 'ppm', 'otd', 'resp_days', 'resp_text', 'scar_open', 'scar_text', 'total', 'grade', 'detail')}
    db.update(c, 'supplier_perf', r['id'], {**vals, 'status': 'done'}, raw=True)
    db.update(c, 'supplier', r['supplier'], {'iqc_rate': sc['pass_rate'], 'q_score': sc['total'], 'grade': sc['grade']}, raw=True)
    if sc['total'] is None:
        return {'msg': _tr('数据不足：本期没有来料数据，不计总分和等级')}
    return {'msg': _tr('总分 {t}，等级 {g}', t=sc['total'], g=sc['grade'] or '—')}


@K.on_save('supplier_perf')
def _perf_saved(c, rid, user, op):
    if op == 'create':
        _perf_compute(c, db.get(c, 'supplier_perf', rid), {}, user)


@action('supplier', 'quality_refresh')
def _sup_refresh(c, sp, body, user):
    e = K.today() + timedelta(days=1)
    sc = supplier_score(c, sp['id'], e - timedelta(days=int(body.get('days') or 90)), e)
    db.update(c, 'supplier', sp['id'], {'iqc_rate': sc['pass_rate'], 'q_score': sc['total'], 'grade': sc['grade']}, raw=True)
    d = int(body.get('days') or 90)
    if sc['total'] is None:          # 没有来料数据：不给分（以前缺的项按满分算）
        return {'msg': _tr('近 {d} 天：没有来料数据，质量绩效分数据不足（不计分、不评等级）；SCAR {s} 张', d=d, s=(sc['detail'] or {}).get('scars') or 0)}
    return {'msg': _tr('近 {d} 天：来料合格率 {p}%，PPM {ppm}，交付 {o}%，质量绩效分 {t}（{g}）', d=d, p=sc['pass_rate'] if sc['pass_rate'] is not None else '—',
                       ppm=sc['ppm'] if sc['ppm'] is not None else '—', o=sc['otd'] if sc['otd'] is not None else '—', t=sc['total'],
                       g=sc['grade'] or '—')}


# ───────────────────────── 客户记分卡 ─────────────────────────
def _tpl_metrics(t):
    ms = K.jl(t.get('metrics')) or []
    return [x for x in ms if isinstance(x, dict) and x.get('metric')]


@K.on_save('scorecard_template')
def _tpl_saved(c, rid, user, op):
    t = db.get(c, 'scorecard_template', rid)
    ms = _tpl_metrics(t)
    gs = sorted([g for g in (K.jl(t.get('grades')) or []) if isinstance(g, dict)], key=lambda g: -float(g.get('min') or 0))
    db.update(c, 'scorecard_template', rid, {'n_metrics': len(ms), 'weight_sum': round(sum(float(x.get('weight') or 0) for x in ms), 2),
                                             'grades_text': ' / '.join(f"{g.get('grade')} ≥ {g.get('min')}" for g in gs)}, raw=True)


@action('scorecard_template', 'check')
def _tpl_check(c, t, body, user):
    ms = _tpl_metrics(t)
    probs = []
    w = sum(float(x.get('weight') or 0) for x in ms)
    if abs(w - 100) > 1e-6:
        probs.append(_tr('权重合计 {w:g}，应为 100', w=w))
    codes = {m['code'] for m in db.rows(c, 'quality_metric')}
    miss = [x['metric'] for x in ms if x['metric'] not in codes]
    if miss:
        probs.append(_tr('指标库里没有：{v}', v=', '.join(miss)))
    if not K.jl(t.get('grades')):
        probs.append(_tr('没有设等级线'))
    if probs:
        raise HTTPException(409, _tr('；').join(probs))
    return {'msg': _tr('权重校验通过：{n} 个指标，合计 100', n=len(ms))}


def _period_days(period):
    s, e = K.period_range(period)
    return s, e, max(1, (e - s).days)


@action('customer_score', 'fill')
def _cs_fill(c, r, body, user):
    t = db.get(c, 'scorecard_template', r['template'])
    if not t:
        raise HTTPException(400, _tr('请先选模板'))
    cu = db.get(c, 'customer', r['customer'])
    s, e, days = _period_days(r['period'])
    have = {x['metric']: x for x in db.rows(c, 'customer_score_line', score=r['id'])}
    n_auto = 0
    for x in _tpl_metrics(t):
        m = db.get(c, 'quality_metric', code=x['metric']) or {}
        val = None
        if m.get('source') == 'qms' and m.get('calc'):
            val = calc(c, m['calc'], days, end=e, customer=(cu or {}).get('code'))['value']
            if val is None and m['calc'] in ('complaint_count', 'customer_ppm'):
                val = 0.0
            n_auto += val is not None
        vals = {'name': m.get('name') or x['metric'], 'target': x.get('target'), 'weight': x.get('weight'), 'direction': m.get('direction') or 'higher'}
        if x['metric'] in have:
            if have[x['metric']].get('value') is None and val is not None:
                vals['value'] = val
            db.update(c, 'customer_score_line', have[x['metric']]['id'], vals, raw=True)
        else:
            db.insert(c, 'customer_score_line', {'score': r['id'], 'metric': x['metric'], 'value': val, **vals}, raw=True)
    db.update(c, 'customer_score', r['id'], {'freq': _tr(PERIOD_T.get(t.get('period'), '')), 'n_metrics': len(_tpl_metrics(t))}, raw=True)
    return {'msg': _tr('已按模板生成 {n} 项，自动取数 {a} 项；其余在明细里录入后点"计算总分"', n=len(_tpl_metrics(t)), a=n_auto)}


def score_lines(lines):
    tot_w = got = 0.0
    miss = filled = 0
    for x in lines:
        w = float(x.get('weight') or 0)
        tot_w += w
        v, tg = x.get('value'), x.get('target')
        if v is None:
            x['points'], x['met'] = None, None
            continue
        filled += 1
        if tg in (None, 0) and x.get('direction') != 'lower':
            ratio = 1.0
        elif x.get('direction') == 'lower':
            ratio = 1.0 if v <= (tg or 0) else ((tg or 0) / v if v else 1.0)
        else:
            ratio = min(1.0, v / tg)
        x['met'] = ratio >= 1.0 - 1e-9
        x['points'] = round(w * ratio, 2)
        got += x['points']
        miss += 0 if x['met'] else 1
    return {'total': round(got / tot_w * 100, 1) if tot_w else None, 'miss': miss, 'complete': round(filled / len(lines) * 100, 1) if lines else 0}


@action('customer_score', 'compute')
def _cs_compute(c, r, body, user):
    lines = db.rows(c, 'customer_score_line', score=r['id'])
    if not lines:
        _cs_fill(c, r, {}, user)
        lines = db.rows(c, 'customer_score_line', score=r['id'])
    res = score_lines(lines)
    for x in lines:
        db.update(c, 'customer_score_line', x['id'], {'points': x['points'], 'met': x['met']}, raw=True)
    t = db.get(c, 'scorecard_template', r['template']) or {}
    grades = sorted([g for g in (K.jl(t.get('grades')) or []) if isinstance(g, dict)], key=lambda g: -float(g.get('min') or 0))
    grade = next((g.get('grade') for g in grades if res['total'] is not None and res['total'] >= float(g.get('min') or 0)), grades[-1].get('grade') if grades else None)
    cst = TABLES['customer_score']
    prev = db.rows(c, 'customer_score', cst.c.customer == r['customer'], cst.c.id != r['id'], cst.c.status == 'done', order=cst.c.id.desc(), limit=1)
    order = [g.get('grade') for g in grades]
    drop = ''
    if prev and grade in order and prev[0].get('grade') in order and order.index(grade) > order.index(prev[0]['grade']):
        drop = t.get('drop_action') or _tr('掉级：发起改进')
        K.notify(c, 'qc,manager', _tr('客户评分掉级：{c} {p} 从 {a} 降到 {b}', c=(db.get(c, 'customer', r['customer']) or {}).get('name') or '', p=r['period'], a=prev[0]['grade'], b=grade),
                 drop, level='warn', link=f"/e/customer_score?id={r['id']}")
    db.update(c, 'customer_score', r['id'], {'total': res['total'], 'grade': grade, 'n_miss': res['miss'], 'complete': res['complete'], 'n_metrics': len(lines),
                                             'drop': drop or None, 'status': 'done'}, raw=True)
    return {'msg': _tr('加权总分 {t}，等级 {g}，未达标 {m} 项，数据完整度 {p}%', t=res['total'] if res['total'] is not None else '—', g=grade or '—', m=res['miss'], p=res['complete'])}


K.states('customer_score', fill=['draft', 'done'], compute=['draft', 'done'])


# ───────────────────────── 仪表板 ─────────────────────────
def dashboard(c, user=None) -> dict:
    kpis = []
    for key, days in (('iqc_pass', 30), ('fpy', 7), ('customer_ppm', 90), ('supplier_ppm', 90), ('capa_ontime', 90), ('copq_amount', 30)):
        r = calc(c, key, days)
        kpis.append({**r, 'text': fmt(r)})
    T = TABLES
    cnt = lambda t, *w: c.execute(sa.select(sa.func.count()).select_from(t).where(*w)).scalar() or 0  # noqa: E731
    today = K.today()
    counts = {'ncr_open': cnt(T['ncr'], T['ncr'].c.status != 'closed'),
              'capa_open': cnt(T['report_8d'], T['report_8d'].c.status != 'closed'),
              'capa_overdue': cnt(T['report_8d'], T['report_8d'].c.status != 'closed', T['report_8d'].c.due < today),
              'findings_open': cnt(T['audit_finding'], T['audit_finding'].c.status != 'closed'),
              'concession_open': cnt(T['concession_req'], T['concession_req'].c.status.in_(('pending', 'signing', 'approving', 'approved'))),
              'insp_todo': cnt(T['insp_record'], T['insp_record'].c.result == 'pending'),
              'scar_open': cnt(T['scar'], T['scar'].c.status.in_(('issued', 'responded'))),
              'gauge_due': cnt(T['gauge'], T['gauge'].c.status.in_(('due', 'overdue'))),
              'risk_high': cnt(T['risk_item'], T['risk_item'].c.level.in_(('high', 'extreme')), T['risk_item'].c.status.notin_(('closed', 'mitigated')))}
    objs = db.rows(c, 'quality_objective')
    alerts = [{'kind': 'rule', 'title': r['name'], 'text': r.get('cond_text') or '', 'value': r.get('value'), 'state': r['state'], 'link': f"/e/qms_alert_rule?id={r['id']}"}
              for r in db.rows(c, 'qms_alert_rule', T['qms_alert_rule'].c.state.in_(('alert', 'escalated')))]
    nt = T['notice']
    seen = set()
    for n in db.rows(c, 'notice', nt.c.source == _tr('质量体系'), nt.c.level.in_(('warn', 'urgent')), order=nt.c.id.desc(), limit=40):
        if n['title'] in seen or len(seen) >= 8:
            continue
        seen.add(n['title'])
        alerts.append({'kind': 'notice', 'title': n['title'], 'text': n.get('content') or '', 'state': n['level'], 'link': n.get('link') or '', 'time': db.jsonable(n['time'])})
    todos = []

    def todo(kind, title, link, due=None):
        todos.append({'kind': kind, 'title': title, 'link': link, 'due': db.jsonable(due)})
    roles = set((user or {}).get('role_list') or [])
    from .rules import SIGNERS
    for r in db.rows(c, 'concession_req', T['concession_req'].c.status.in_(('pending', 'signing')), limit=50):
        ch = K.jl(r.get('chain')) or []
        cur = next((s for s in ch if s.get('status') == 'pending'), None)
        if cur and (not user or roles & ({'admin', 'manager'} | set(SIGNERS.get(cur['role']) or []))):
            todo('concession', _tr('让步 {code} 待你会签（{v}）', code=r['code'], v=r.get('current') or ''), f"/e/concession_req?id={r['id']}")
    for r in db.rows(c, 'report_8d', T['report_8d'].c.status != 'closed', T['report_8d'].c.due <= today + timedelta(days=7), limit=30):
        todo('capa', _tr('8D {code} {t}', code=r['code'], t=r['title']), f"/e/report_8d?id={r['id']}", r['due'])
    for r in db.rows(c, 'audit_finding', T['audit_finding'].c.status != 'closed', T['audit_finding'].c.due <= today + timedelta(days=7), limit=30):
        todo('finding', _tr('不符合项 {code}：{d}', code=r['code'], d=r['description']), f"/e/audit_finding?id={r['id']}", r['due'])
    emp = (user or {}).get('employee')
    for r in db.rows(c, 'insp_record', T['insp_record'].c.result == 'pending', *( [T['insp_record'].c.inspector == emp] if emp else []), order=T['insp_record'].c.id.desc(), limit=20):
        todo('insp', _tr('检验 {code}（{t}）', code=r['code'], t=r.get('itype') or ''), f"/e/insp_record?id={r['id']}", r.get('sla_due'))
    for r in db.rows(c, 'poka_yoke', T['poka_yoke'].c.status.in_(('overdue', 'failed')), limit=20):
        todo('poka', _tr('防错 {code} {n}：{s}', code=r['code'], n=r['name'], s=_tr('失效') if r['status'] == 'failed' else _tr('点检超期')), f"/e/poka_yoke?id={r['id']}")
    for r in db.rows(c, 'contingency_plan', T['contingency_plan'].c.next_drill <= today + timedelta(days=30), T['contingency_plan'].c.status != 'obsolete', limit=20):
        todo('drill', _tr('应急演练：{s}', s=r['scenario']), f"/e/contingency_plan?id={r['id']}", r['next_drill'])
    for r in db.rows(c, 'retained_sample', T['retained_sample'].c.status.in_(('review_due', 'expired')), limit=20):
        todo('sample', _tr('留样 {code} {n}：{s}', code=r['code'], n=r['name'], s=_tr('待复审') if r['status'] == 'review_due' else _tr('已超期')), f"/e/retained_sample?id={r['id']}")
    todos.sort(key=lambda x: x['due'] or '9999')
    return {'kpis': kpis, 'counts': counts, 'alerts': alerts[:12], 'todos': todos[:40], 'now': db.jsonable(clock.now()),
            'objectives': {'total': len(objs), 'met': sum(1 for o in objs if o['status'] == 'met'), 'watch': sum(1 for o in objs if o['status'] == 'watch'),
                           'missed': sum(1 for o in objs if o['status'] == 'missed'),
                           'items': [{'id': o['id'], 'code': o['code'], 'title': o['title'], 'current': o.get('current'), 'target': o.get('target'), 'attain': o.get('attain'),
                                      'status': o['status']} for o in objs[:12]]}}
