"""采购工作台的取数：总览（供应商生命周期流转）、仪表板指标、资质合规看板（齐全度 / 到期 / 核验 / 承诺书 / 缺口分 / 处置建议、批量催办、举证包）、
采购支出分析、采购价差分析、交付绩效、采购价格趋势、订单跟踪、对账开票状态、报表中心（目录 + 订阅推送）。"""
import statistics
from collections import defaultdict
from datetime import date, timedelta

import sqlalchemy as sa

from .. import db
from ..i18n import _tr
from ..schema import TABLES, approval_t
from . import common as K

T_ = TABLES


def _window(days):
    en = K.today() + timedelta(days=1)
    return en - timedelta(days=int(days)), en


def _sup_name(c, sid, cache):
    if sid not in cache:
        s = db.get(c, 'supplier', sid) or {}
        cache[sid] = (s.get('code'), s.get('name'))
    return cache[sid]


# ───────────────────────── 总览 / 仪表板 ─────────────────────────
def overview(c, user=None) -> dict:
    st, ct, ft, bt, sc = T_['supplier'], T_['pu_cert'], T_['pu_freeze'], T_['pu_blacklist'], T_['scar']
    roles = list((user or {}).get('role_list') or [(user or {}).get('role')])
    pend_flow = int(c.execute(sa.select(sa.func.count()).select_from(approval_t).where(
        (approval_t.c.status == 'pending') & sa.or_(approval_t.c.assignee_role.in_([r for r in roles if r] or ['-']), approval_t.c.assignee_role.is_(None)))).scalar() or 0)
    mine = sum(K.count(c, e, T_[e].c[f] == v) for e, f, v in (('pu_onboard', 'status', 'signing'), ('pu_pay_req', 'status', 'submitted'), ('pu_freeze', 'status', 'submitted'),
                                                              ('pu_blacklist', 'stage', 'approving'), ('pu_grade_change', 'status', 'submitted'), ('pu_change', 'status', 'approving'),
                                                              ('pu_price_list', 'status', 'submitted'), ('pu_eval', 'status', 'submitted')))
    kpi = {'todo': pend_flow + mine, 'todo_flow': pend_flow, 'todo_docs': mine,
           'suppliers': K.count(c, 'supplier', st.c.active.isnot(False), st.c.qual != 'blocked'),
           'frozen': K.count(c, 'supplier', sa.func.coalesce(st.c.pu_freeze, 'none') != 'none'),
           'cert_warn': K.count(c, 'pu_cert', ct.c.status == 'active', ct.c.warn.in_(('expiring', 'expired'))),
           'scar_open': K.count(c, 'scar', sc.c.status.notin_(('verified', 'closed'))),
           'black': K.count(c, 'pu_blacklist', bt.c.stage.in_(('active', 'lifting'))),
           'freeze_active': K.count(c, 'pu_freeze', ft.c.status == 'frozen')}
    stage = defaultdict(int)
    for s in db.rows(c, 'supplier'):
        stage[s.get('pu_stage') or 'potential'] += 1

    def n(e, *conds):
        return K.count(c, e, *conds)
    t = T_
    flow = [
        {'key': 'onboard', 'stage': 'admit', 'label': _tr('准入申请'), 'link': '/e/pu_onboard', 'n': n('pu_onboard', t['pu_onboard'].c.status.in_(('submitted', 'signing')))},
        {'key': 'audit', 'stage': 'admit', 'label': _tr('现场稽核'), 'link': '/e/qms_audit?f_kind=supplier', 'n': n('qms_audit', t['qms_audit'].c.kind == 'supplier',
                                                                                                              t['qms_audit'].c.status.notin_(('closed',)))},
        {'key': 'cert', 'stage': 'admit', 'label': _tr('资质证照'), 'link': '/e/pu_cert', 'n': kpi['cert_warn']},
        {'key': 'supplier', 'stage': 'admit', 'label': _tr('供应商主档'), 'link': '/e/supplier', 'n': kpi['suppliers']},
        {'key': 'rfq', 'stage': 'coop', 'label': _tr('询价 / 报价 / 比价'), 'link': '/e/pu_rfq', 'n': n('pu_rfq', t['pu_rfq'].c.status.in_(('draft', 'sent', 'quoting', 'closed')))},
        {'key': 'contract', 'stage': 'coop', 'label': _tr('采购合同'), 'link': '/e/pu_contract', 'n': n('pu_contract', t['pu_contract'].c.status.in_(('active', 'expiring')))},
        {'key': 'po', 'stage': 'coop', 'label': _tr('采购订单'), 'link': '/purchase/orders', 'n': n('purchase_order', t['purchase_order'].c.status.in_(('approved', 'sent', 'partial')))},
        {'key': 'asn', 'stage': 'coop', 'label': _tr('到货通知'), 'link': '/e/pu_asn', 'n': n('pu_asn', t['pu_asn'].c.transit.in_(('pending', 'transit', 'arrived')),
                                                                                         t['pu_asn'].c.status == 'confirmed')},
        {'key': 'receipt', 'stage': 'coop', 'label': _tr('采购收货'), 'link': '/purchase/receipts', 'n': n('purchase_receipt', t['purchase_receipt'].c.status.in_(('draft', 'inspecting')))},
        {'key': 'statement', 'stage': 'settle', 'label': _tr('供应商对账'), 'link': '/e/supplier_statement', 'n': n('supplier_statement', t['supplier_statement'].c.status.in_(('draft', 'sent', 'disputed')))},
        {'key': 'invoice', 'stage': 'settle', 'label': _tr('采购发票'), 'link': '/finance/ap_invoices', 'n': n('ap_invoice', t['ap_invoice'].c.status.in_(('open', 'partial')))},
        {'key': 'pay', 'stage': 'settle', 'label': _tr('付款申请'), 'link': '/e/pu_pay_req', 'n': n('pu_pay_req', t['pu_pay_req'].c.status.in_(('submitted', 'approved')))},
        {'key': 'perf', 'stage': 'perf', 'label': _tr('绩效记分卡'), 'link': '/e/supplier_perf', 'n': n('supplier_perf', t['supplier_perf'].c.period == K.cur_quarter())},
        {'key': 'eval', 'stage': 'perf', 'label': _tr('评估记录'), 'link': '/e/pu_eval', 'n': n('pu_eval', t['pu_eval'].c.status.in_(('draft', 'submitted')))},
        {'key': 'grade', 'stage': 'perf', 'label': _tr('分级与调级'), 'link': '/e/pu_grade_change', 'n': n('pu_grade_change', t['pu_grade_change'].c.status.in_(('draft', 'submitted', 'approved')))},
        {'key': 'freeze', 'stage': 'exit', 'label': _tr('冻结与解冻'), 'link': '/e/pu_freeze', 'n': kpi['freeze_active']},
        {'key': 'black', 'stage': 'exit', 'label': _tr('黑名单'), 'link': '/e/pu_blacklist', 'n': kpi['black']},
        {'key': 'scar', 'stage': 'exit', 'label': _tr('SCAR'), 'link': '/e/scar', 'n': kpi['scar_open']},
    ]
    due = db.rows(c, 'pu_cert', ct.c.status == 'active', ct.c.warn.in_(('expiring', 'expired')), order=ct.c.valid_to, limit=8)
    from ..crud import attach_labels, out
    return {'kpi': kpi, 'stage': dict(stage), 'flow': flow, 'certs': out(attach_labels(c, 'pu_cert', due)),
            'freezes': out(attach_labels(c, 'pu_freeze', db.rows(c, 'pu_freeze', ft.c.status.in_(('frozen', 'approved', 'submitted')), order=ft.c.id.desc(), limit=8)))}


# ───────────────────────── 资质合规看板 ─────────────────────────
def _promise_type(c):
    t = T_['pu_cert_type']
    rs = db.rows(c, 'pu_cert_type', t.c.code == 'PROMISE', limit=1)
    return rs[0] if rs else None


def compliance(c) -> list:
    from . import master
    ct = T_['pu_cert']
    types = db.rows(c, 'pu_cert_type', status='active')
    app = {t['id']: master.applicable(c, t) for t in types}
    prom = _promise_type(c)
    at = T_['qms_audit']
    out = []
    cache = {}
    today = K.today()
    for s in master._active_suppliers(c):
        sid = s['id']
        certs = db.rows(c, 'pu_cert', ct.c.supplier == sid, ct.c.status == 'active', order=ct.c.valid_to)
        need = [t for t in types if sid in app[t['id']]]
        filed = [t for t in need if t.get('treat_filed') or master.valid_cert(c, sid, t['id'])]
        miss = [t for t in need if t not in filed]
        live = [x for x in certs if x['warn'] not in ('expired', 'invalid')]
        nearest = live[0] if live else None
        soon = [x for x in certs if x.get('days_left') is not None and 0 <= x['days_left'] <= 30]
        expired = [x for x in certs if x['warn'] == 'expired']
        pend = [x for x in certs if x['verify'] == 'pending']
        failv = [x for x in certs if x['verify'] == 'fail']
        pc = next((x for x in certs if prom and x['ctype'] == prom['id']), None)
        pst = 'unsigned' if not pc else 'expired' if pc['warn'] == 'expired' else 'expiring' if pc['warn'] == 'expiring' else 'signed'
        au = db.rows(c, 'qms_audit', at.c.supplier == sid, at.c.score.isnot(None), order=at.c.id.desc(), limit=1)
        gap = min(100, 20 * len(miss) + 15 * len(expired) + 5 * len(soon) + 10 * len(failv) + 3 * len(pend) + (10 if pst in ('unsigned', 'expired') else 0))
        block = [t['name'] for t in miss if app[t['id']].get(sid)]
        adv = []
        if miss:
            adv.append(_tr('补齐：{v}', v=_tr('、').join(t['name'] for t in miss[:3])))
        if expired:
            adv.append(_tr('换证：{n} 件已过期', n=len(expired)))
        if soon:
            adv.append(_tr('催办：{n} 件 30 天内到期', n=len(soon)))
        if pend or failv:
            adv.append(_tr('核验：待核验 {a}、不通过 {b}', a=len(pend), b=len(failv)))
        if pst in ('unsigned', 'expired'):
            adv.append(_tr('签署合规承诺书'))
        out.append({'supplier': sid, 'code': s['code'], 'name': s['name'], 'category': K.label(c, 'partner_category', s.get('category_ref')) if s.get('category_ref') else '',
                    'grade': s.get('strategy'), 'stage': s.get('pu_stage'), 'need': len(need), 'filed': len(filed), 'missing': [t['name'] for t in miss],
                    'complete_pct': round(len(filed) / len(need) * 100, 1) if need else 100.0, 'n_certs': len(certs),
                    'nearest': (K.label(c, 'pu_cert_type', nearest['ctype']) if nearest else ''), 'nearest_no': (nearest or {}).get('cert_no'),
                    'nearest_date': db.jsonable((nearest or {}).get('valid_to')), 'nearest_left': (nearest or {}).get('days_left'),
                    'soon': len(soon), 'expired': len(expired), 'pending': len(pend), 'failed': len(failv), 'promise': pst,
                    'promise_until': db.jsonable((pc or {}).get('valid_to')), 'audit_score': au[0]['score'] if au else None,
                    'audit_date': db.jsonable((au[0].get('actual_date') or au[0].get('plan_date')) if au else None), 'gap': gap, 'block': block,
                    'freeze': s.get('pu_freeze') or 'none', 'risk': min(100, gap + (30 if s.get('pu_freeze') not in (None, 'none') else 0)),
                    'spend_12m': K.spend(c, sid), 'reminded': any(x.get('reminded') for x in certs), 'advice': _tr('；').join(adv) or _tr('合规'),
                    'as_of': db.jsonable(today)})
        _ = cache
    out.sort(key=lambda r: -r['gap'])
    return out


def remind_all(c, only_due=True) -> int:
    from . import master
    t = T_['pu_cert']
    n = 0
    for x in db.rows(c, 'pu_cert', t.c.status == 'active', t.c.warn.in_(('expiring', 'expired'))):
        if only_due and x.get('reminded'):
            continue
        master.remind(c, x)
        n += 1
    return n


def evidence_html(c, sid) -> str:
    """举证包：供应商的证照台账（核验人 / 日期 / 附件）、稽核记录、合规承诺、冻结与黑名单记录，打印 / 另存 PDF 用。"""
    import html
    s = db.get(c, 'supplier', sid) or {}
    e = html.escape
    ct, at, ft = T_['pu_cert'], T_['qms_audit'], T_['pu_freeze']
    rows = []
    for x in db.rows(c, 'pu_cert', ct.c.supplier == sid, order=ct.c.valid_to):
        files = x.get('files') or []
        rows.append(f"<tr><td>{e(K.label(c, 'pu_cert_type', x['ctype']))}</td><td>{e(x['cert_no'] or '')}</td><td>{e(x.get('issuer') or '')}</td><td>{x['valid_from']} ~ {x['valid_to']}</td>"
                    f"<td>{e(K.enum_label('pu_cert', 'warn', x['warn']))}</td><td>{e(K.enum_label('pu_cert', 'verify', x['verify']))} {e(x.get('verifier') or '')} {x.get('verify_date') or ''}</td>"
                    f"<td>{len(files) if isinstance(files, list) else 0}</td></tr>")
    aud = [f"<tr><td>{e(a['code'])}</td><td>{e(K.enum_label('qms_audit', 'atype', a['atype']))}</td><td>{a.get('actual_date') or a.get('plan_date') or ''}</td><td>{a.get('score') or ''}</td>"
           f"<td>{e(K.enum_label('qms_audit', 'pu_conclusion', a.get('pu_conclusion')))}</td></tr>" for a in db.rows(c, 'qms_audit', at.c.supplier == sid, order=at.c.id)]
    frz = [f"<tr><td>{e(f['code'])}</td><td>{e(K.enum_label('pu_freeze', 'scope', f['scope']))}</td><td>{f.get('eff_date') or ''}</td><td>{e(K.enum_label('pu_freeze', 'status', f['status']))}</td>"
           f"<td>{e(f.get('reason') or '')}</td></tr>" for f in db.rows(c, 'pu_freeze', ft.c.supplier == sid, order=ft.c.id)]

    def tb(head, body):
        return '<table><tr>' + ''.join(f'<th>{e(h)}</th>' for h in head) + '</tr>' + (''.join(body) or f'<tr><td colspan="{len(head)}">—</td></tr>') + '</table>'
    return (f"<!doctype html><html><head><meta charset='utf-8'><title>{e(_tr('举证包'))} {e(s.get('code') or '')}</title><style>"
            "body{font-family:sans-serif;font-size:13px;margin:24px}table{border-collapse:collapse;width:100%;margin:8px 0 18px}td,th{border:1px solid #999;padding:4px 6px;text-align:left}"
            "h1{font-size:18px}h2{font-size:15px;margin-top:18px}</style></head><body>"
            f"<h1>{e(_tr('供应商合规举证包'))}: {e(s.get('code') or '')} {e(s.get('name') or '')}</h1>"
            f"<p>{e(_tr('生成时间'))}: {db.jsonable(db.clock.now())} | {e(_tr('统一社会信用代码'))}: {e(s.get('tax_no') or '—')} | {e(_tr('生命周期'))}: {e(K.enum_label('supplier', 'pu_stage', s.get('pu_stage')))}</p>"
            f"<h2>{e(_tr('资质证照'))}</h2>" + tb([_tr('证照类型'), _tr('证照编号'), _tr('发证机构'), _tr('有效期'), _tr('预警状态'), _tr('核验'), _tr('附件数')], rows)
            + f"<h2>{e(_tr('现场稽核'))}</h2>" + tb([_tr('稽核单号'), _tr('类型'), _tr('日期'), _tr('得分'), _tr('结论')], aud)
            + f"<h2>{e(_tr('冻结记录'))}</h2>" + tb([_tr('冻结单号'), _tr('范围'), _tr('生效日期'), _tr('阶段'), _tr('原因')], frz)
            + "<script>window.onload=function(){setTimeout(function(){window.print()},300)}</script></body></html>")


# ───────────────────────── 支出 / 价差 / 交付 / 价格趋势 ─────────────────────────
def _receipt_lines(c, st, en):
    rl, rc, mt, po = T_['receipt_line'], T_['purchase_receipt'], T_['material'], T_['purchase_order']
    q = sa.select(rc.c.supplier, rc.c.receive_date, rc.c.purchase_order, rc.c.id.label('rid'), rl.c.material, rl.c.qty, rl.c.qty_accepted, rl.c.amount, rl.c.tax_rate,
                  mt.c.category, po.c.plant).select_from(rl.join(rc, rc.c.id == rl.c.purchase_receipt).join(mt, mt.c.id == rl.c.material).outerjoin(
                      po, po.c.id == rc.c.purchase_order)).where((rc.c.status == 'done') & (rc.c.receive_date >= st) & (rc.c.receive_date < en))
    return [dict(x) for x in c.execute(q).mappings()]


def spend(c, dim='supplier', days=365) -> list:
    st, en = _window(days)
    span = en - st
    keyf = {'supplier': lambda x: x['supplier'], 'category': lambda x: x['category'], 'org': lambda x: x['plant'], 'month': lambda x: x['receive_date'].strftime('%Y-%m')}
    if dim not in keyf:
        from fastapi import HTTPException
        raise HTTPException(400, _tr('分析维度不对：{d}', d=dim))
    cur = _receipt_lines(c, st, en)
    prev = _receipt_lines(c, st - span, st)
    yoy = _receipt_lines(c, date(st.year - 1, st.month, min(st.day, 28)), date(en.year - 1, en.month, min(en.day, 28)))

    def agg(rows):
        a = defaultdict(lambda: {'amt': 0.0, 'qty': 0.0, 'pos': set(), 'lines': 0, 'mats': defaultdict(float), 'sups': set()})
        for x in rows:
            k = keyf[dim](x)
            v = K.num(x['amount']) * (1 + K.num(x['tax_rate']) / 100)
            g = a[k]
            g['amt'] += v
            g['qty'] += K.num(x['qty_accepted'] if x['qty_accepted'] is not None else x['qty'])
            g['pos'].add(x['purchase_order'] or ('r', x['rid']))
            g['lines'] += 1
            g['mats'][x['material']] += v
            g['sups'].add(x['supplier'])
        return a
    a, ap, ay = agg(cur), agg(prev), agg(yoy)
    total = sum(g['amt'] for g in a.values()) or 0
    out, cum = [], 0.0
    for i, (k, g) in enumerate(sorted(a.items(), key=lambda kv: -kv[1]['amt'])):
        share = g['amt'] / total * 100 if total else 0
        cum += share
        pv, yv = ap.get(k, {}).get('amt'), ay.get(k, {}).get('amt')
        mom = round((g['amt'] - pv) / pv * 100, 1) if pv else None
        top = max(g['mats'].items(), key=lambda kv: kv[1]) if g['mats'] else (None, 0)
        rating = 'warn' if (mom is not None and mom > 50) or (dim == 'supplier' and share > 40) else 'watch' if (mom is not None and mom > 20) or share > 25 else 'ok'
        lab = (K.sup_label(c, k) if dim == 'supplier' else K.label(c, 'material_category', k) if dim == 'category' else K.label(c, 'plant', k) if dim == 'org' else k) if k else _tr('（未分类）')
        out.append({'key': k, 'label': lab, 'spend': K.r2(g['amt']), 'qty': K.r4(g['qty']), 'orders': len(g['pos']), 'lines': g['lines'],
                    'avg_order': K.r2(g['amt'] / len(g['pos'])) if g['pos'] else None, 'share': round(share, 2), 'cum_share': round(cum, 2), 'rank': i + 1,
                    'prev': K.r2(pv) if pv else None, 'mom': mom, 'yoy': round((g['amt'] - yv) / yv * 100, 1) if yv else None, 'rating': rating,
                    'top_material': K.mat_label(c, top[0]) if top[0] else '', 'top_share': round(top[1] / g['amt'] * 100, 1) if g['amt'] else None, 'suppliers': len(g['sups'])})
    return out


def _po_prices(c, st, en):
    pt, lt = T_['purchase_order'], T_['po_line']
    q = sa.select(lt.c.material, lt.c.qty, lt.c.price, pt.c.supplier, pt.c.order_date, pt.c.buyer).select_from(lt.join(pt, pt.c.id == lt.c.purchase_order)).where(
        pt.c.status.notin_(('draft', 'cancelled')) & (pt.c.order_date >= st) & (pt.c.order_date < en) & lt.c.price.isnot(None))
    return [dict(x) for x in c.execute(q).mappings()]


def _avg(rows):
    q = sum(K.num(x['qty']) for x in rows)
    return sum(K.num(x['qty']) * K.num(x['price']) for x in rows) / q if q else None


def variance(c, days=90) -> list:
    st, en = _window(days)
    span = en - st
    cur, prev = defaultdict(list), defaultdict(list)
    for x in _po_prices(c, st, en):
        cur[x['material']].append(x)
    for x in _po_prices(c, st - span, st):
        prev[x['material']].append(x)
    yo = defaultdict(list)
    for x in _po_prices(c, st - timedelta(days=365), en - timedelta(days=365)):
        yo[x['material']].append(x)
    out = []
    for mid, rows in cur.items():
        m = db.get(c, 'material', mid) or {}
        actual = _avg(rows)
        std = K.num(m.get('price')) or None
        qty = sum(K.num(x['qty']) for x in rows)
        amt = sum(K.num(x['qty']) * K.num(x['price']) for x in rows)
        uv = actual - std if (actual is not None and std) else None
        pct = uv / std * 100 if (uv is not None and std) else None
        va = uv * qty if uv is not None else None
        pa = _avg(prev.get(mid, []))
        ya = _avg(yo.get(mid, []))
        by_sup = defaultdict(float)
        for x in rows:
            by_sup[x['supplier']] += K.num(x['qty']) * K.num(x['price'])
        main = max(by_sup.items(), key=lambda kv: kv[1])[0] if by_sup else None
        out.append({'material': mid, 'code': m.get('code'), 'name': m.get('name'), 'category': K.label(c, 'material_category', m.get('category')) if m.get('category') else '',
                    'abc': m.get('abc'), 'unit': m.get('unit'), 'std': std, 'actual': round(actual, 4) if actual is not None else None, 'prev': round(pa, 4) if pa else None,
                    'unit_var': round(uv, 4) if uv is not None else None, 'var_pct': round(pct, 2) if pct is not None else None, 'qty': K.r4(qty), 'amount': K.r2(amt),
                    'var_amt': K.r2(va) if va is not None else None, 'direction': None if uv is None else 'adverse' if uv > 0 else 'favorable' if uv < 0 else 'flat',
                    'mom': round((actual - pa) / pa * 100, 1) if (pa and actual is not None) else None, 'yoy': round((actual - ya) / ya * 100, 1) if (ya and actual is not None) else None,
                    'rating': None if pct is None else 'ok' if abs(pct) < 5 else 'watch' if abs(pct) < 10 else 'warn', 'main_supplier': K.sup_label(c, main) if main else '',
                    'buyer': next((x['buyer'] for x in rows if x.get('buyer')), '')})
    adverse = sum(r['var_amt'] for r in out if (r['var_amt'] or 0) > 0) or 0
    for r in out:
        r['adverse_share'] = round(r['var_amt'] / adverse * 100, 1) if adverse and (r['var_amt'] or 0) > 0 else None
    out.sort(key=lambda r: -abs(r['var_amt'] or 0))
    for i, r in enumerate(out):
        r['rank'] = i + 1
    return out


def delivery(c, days=90) -> list:
    st, en = _window(days)
    span = en - st
    rl, rc, pl, it = T_['receipt_line'], T_['purchase_receipt'], T_['po_line'], T_['insp_record']

    def collect(a, b):
        q = sa.select(rc.c.supplier, rc.c.id.label('rid'), rc.c.receive_date, rc.c.total, rl.c.qty, rl.c.qty_rejected, rl.c.insp_record, pl.c.due, rc.c.purchase_order).select_from(
            rl.join(rc, rc.c.id == rl.c.purchase_receipt).outerjoin(pl, pl.c.id == rl.c.po_line)).where(
            rc.c.status.in_(('done', 'inspecting')) & (rc.c.receive_date >= a) & (rc.c.receive_date < b))
        g = defaultdict(list)
        for x in c.execute(q).mappings():
            g[x['supplier']].append(dict(x))
        return g
    cur, prev = collect(st, en), collect(st - span, st)
    ft, sr, kt = T_['pu_freight'], T_['supplier_return'], T_['pu_contract']

    def score(rows):
        n = len(rows)
        ontime = sum(1 for x in rows if not x['due'] or x['receive_date'] <= x['due'])
        res = {r_[0]: r_[1] for r_ in c.execute(sa.select(it.c.id, it.c.result).where(it.c.id.in_([x['insp_record'] for x in rows if x['insp_record']] or [-1])))}
        ng = sum(1 for x in rows if res.get(x['insp_record']) == 'NG' or K.num(x['qty_rejected']) > 0)
        return (round(60 * ontime / n + 40 * (n - ng) / n, 1) if n else None), ontime, ng, res
    out = []
    for sid in cur:
        rows = cur[sid]
        n = len(rows)
        sc, ontime, ng, res = score(rows)
        late = [(x['receive_date'] - x['due']).days for x in rows if x['due'] and x['receive_date'] > x['due']]
        early = sum(1 for x in rows if x['due'] and x['receive_date'] < x['due'])
        conc = sum(1 for x in rows if x['insp_record'] and res.get(x['insp_record']) == 'OK' and K.num(x['qty_rejected']) > 0)
        pend = sum(1 for x in rows if x['insp_record'] and res.get(x['insp_record']) == 'pending')
        qty = sum(K.num(x['qty']) for x in rows)
        ngq = sum(K.num(x['qty_rejected']) for x in rows)
        ps = score(prev.get(sid, []))[0]
        code, name = _sup_name(c, sid, {})
        otd = round(ontime / n * 100, 1) if n else None
        passr = round((n - ng) / n * 100, 1) if n else None
        out.append({'supplier': sid, 'code': code, 'name': name, 'batches': n, 'receipts': len({x['rid'] for x in rows}), 'ontime': ontime, 'late': len(late), 'early': early,
                    'otd': otd, 'avg_delay': round(sum(late) / len(late), 1) if late else 0, 'max_delay': max(late) if late else 0,
                    'freight': K.count(c, 'pu_freight', ft.c.supplier == sid, ft.c.date >= st, ft.c.date < en), 'ok': n - ng, 'concession': conc, 'ng': ng, 'pending': pend,
                    'pass_rate': passr, 'ng_rate': round(ng / n * 100, 1) if n else None, 'ng_qty': K.r4(ngq), 'ng_qty_pct': round(ngq / qty * 100, 2) if qty else None,
                    'returns': K.count(c, 'supplier_return', sr.c.supplier == sid, sr.c.return_date >= st, sr.c.return_date < en), 'qty': K.r4(qty),
                    'amount': K.r2(sum(K.num(t) for t in {x['rid']: x['total'] for x in rows}.values())), 'orders': len({x['purchase_order'] for x in rows if x['purchase_order']}),
                    'contracts': K.count(c, 'pu_contract', kt.c.supplier == sid, kt.c.status.in_(('active', 'expiring'))), 'score': sc, 'prev_score': ps,
                    'rating': None if sc is None else 'ok' if sc >= 90 else 'watch' if sc >= 75 else 'warn'})
    out.sort(key=lambda r: (r['score'] is None, -(r['score'] or 0)))
    return out


def trend(c, months=6) -> dict:
    """关键物料多期采购价格走势：近 N 个月每月加权均价、区间最高 / 最低 / 振幅、波动率、环比、累计涨幅、走势形态、参考行情（有效价目表最低价）、下期参考价。"""
    months = max(2, min(24, int(months)))
    d = K.today().replace(day=1)
    labels = []
    for i in range(months - 1, -1, -1):
        y, m = d.year, d.month - i
        while m <= 0:
            y, m = y - 1, m + 12
        labels.append(f'{y:04d}-{m:02d}')
    st = date(int(labels[0][:4]), int(labels[0][5:]), 1)
    rows = defaultdict(lambda: defaultdict(list))
    sup = defaultdict(lambda: defaultdict(float))
    for x in _po_prices(c, st, K.today() + timedelta(days=1)):
        rows[x['material']][x['order_date'].strftime('%Y-%m')].append(x)
        sup[x['material']][x['supplier']] += K.num(x['qty']) * K.num(x['price'])
    out = []
    pt, plt = T_['pu_price_list'], T_['pu_price_line']
    for mid, by in rows.items():
        m = db.get(c, 'material', mid) or {}
        series = [round(_avg(by[lb]), 4) if by.get(lb) else None for lb in labels]
        vals = [v for v in series if v is not None]
        if not vals:
            continue
        cur = vals[-1]
        mean = sum(vals) / len(vals)
        vol = round(statistics.pstdev(vals) / mean * 100, 1) if len(vals) > 1 and mean else 0.0
        prevv = vals[-2] if len(vals) > 1 else None
        cum = round((vals[-1] / vals[0] - 1) * 100, 1) if vals[0] else None
        shape = 'volatile' if vol >= 8 else 'up' if (cum or 0) > 3 else 'down' if (cum or 0) < -3 else 'flat'
        mk = c.execute(sa.select(sa.func.min(plt.c.price)).select_from(plt.join(pt, pt.c.id == plt.c.pl)).where(
            (plt.c.material == mid) & (pt.c.status == 'active'))).scalar()
        mk = float(mk) / 1.13 if mk else None
        nxt = round(cur + (cur - vals[0]) / max(1, len(vals) - 1), 4) if len(vals) > 1 else cur
        dev = round((cur - mk) / mk * 100, 1) if mk else None
        main = max(sup[mid].items(), key=lambda kv: kv[1])[0] if sup[mid] else None
        out.append({'material': mid, 'code': m.get('code'), 'name': m.get('name'), 'category': K.label(c, 'material_category', m.get('category')) if m.get('category') else '',
                    'abc': m.get('abc'), 'main_supplier': K.sup_label(c, main) if main else '', 'series': series, 'current': cur, 'avg': round(mean, 4), 'max': max(vals), 'min': min(vals),
                    'amplitude': round((max(vals) - min(vals)) / min(vals) * 100, 1) if min(vals) else None, 'volatility': vol,
                    'mom': round((cur - prevv) / prevv * 100, 1) if prevv else None, 'cum': cum, 'shape': shape, 'market': round(mk, 4) if mk else None, 'deviation': dev,
                    'next_ref': nxt, 'std': K.num(m.get('price')) or None,
                    'alert': 'warn' if vol >= 10 or abs(dev or 0) >= 10 else 'watch' if vol >= 5 or abs(dev or 0) >= 5 else 'ok'})
    out.sort(key=lambda r: -r['volatility'])
    return {'labels': labels, 'rows': out}


# ───────────────────────── 订单跟踪 / 对账开票状态 ─────────────────────────
def tracking(c, open_only=True, supplier=None) -> list:
    pt, lt = T_['purchase_order'], T_['po_line']
    conds = [pt.c.status.notin_(('draft', 'cancelled'))]
    if open_only:
        conds.append(pt.c.status.in_(('approved', 'sent', 'partial', 'received')))
    if supplier:
        conds.append(pt.c.supplier == int(supplier))
    q = sa.select(lt, pt.c.code.label('po_code'), pt.c.supplier, pt.c.order_date, pt.c.buyer, pt.c.currency, pt.c.status.label('po_status')).select_from(
        lt.join(pt, pt.c.id == lt.c.purchase_order)).where(*conds).order_by(pt.c.id.desc(), lt.c.seq).limit(500)
    al, at, rl, rc = T_['pu_asn_line'], T_['pu_asn'], T_['receipt_line'], T_['purchase_receipt']
    out = []
    cache = {}
    today = K.today()
    for x in c.execute(q).mappings():
        x = dict(x)
        asns = [dict(r) for r in c.execute(sa.select(al.c.qty, al.c.qty_received, al.c.qty_rejected, at.c.code, at.c.transit, at.c.eta, at.c.status).select_from(
            al.join(at, at.c.id == al.c.asn)).where((al.c.po_line == x['id']) & (at.c.status != 'void'))).mappings()]
        recs = [dict(r) for r in c.execute(sa.select(rl.c.qty, rl.c.qty_accepted, rc.c.code, rc.c.status, rc.c.total, rc.c.invoiced, rc.c.receive_date, rc.c.id.label('rid'),
                                                       rc.c.warehouse).select_from(rl.join(rc, rc.c.id == rl.c.purchase_receipt)).where(
            (rl.c.po_line == x['id']) & (rc.c.status != 'cancelled'))).mappings()]
        qty = K.num(x['qty'])
        shipped = sum(K.num(a['qty']) - K.num(a['qty_rejected']) for a in asns if a['transit'] in ('transit', 'arrived', 'cleared') or a['qty_received'])
        received = K.num(x.get('qty_received'))
        stocked = K.num(x.get('qty_accepted'))
        inv_qty = sum(K.num(r['qty_accepted']) * (K.num(r['invoiced']) / K.num(r['total']) if K.num(r['total']) else 0) for r in recs if r['status'] == 'done')
        transit = max(0.0, shipped - received)
        eta = min((a['eta'] for a in asns if a['transit'] in ('pending', 'transit') and a.get('eta')), default=None)
        due = x.get('due')
        late = bool(due and today > due and received < qty - 1e-9)
        stage = 'invoiced' if qty and inv_qty >= qty - 1e-6 else 'to_invoice' if qty and stocked >= qty - 1e-6 else 'partial' if received > 0 else 'transit' if transit > 0 else 'ordered'
        ev = sorted([(str(r['receive_date']), _tr('收货 {c}', c=r['code'])) for r in recs if r.get('receive_date')] + [(str(a.get('eta') or ''), _tr('到货通知 {c}', c=a['code'])) for a in asns])
        invs = []
        for r in recs:
            for i in db.rows(c, 'ap_invoice_line', T_['ap_invoice_line'].c.purchase_receipt == r['rid']):
                inv = db.get(c, 'ap_invoice', i['invoice'])
                if inv and inv['status'] != 'void':
                    invs.append(inv.get('invoice_no') or inv['code'])
        code, name = _sup_name(c, x['supplier'], cache)
        m = db.get(c, 'material', x['material']) or {}
        amt = K.r2(qty * K.num(x['price']) * (1 + K.num(x['tax_rate']) / 100))
        out.append({'id': x['id'], 'po': x['po_code'], 'po_id': x['purchase_order'], 'seq': x['seq'], 'order_date': db.jsonable(x['order_date']), 'stage': stage,
                    'supplier': x['supplier'], 'sup_code': code, 'sup_name': name, 'material': x['material'], 'mat_code': m.get('code'), 'mat_name': m.get('name'), 'unit': m.get('unit'),
                    'qty': qty, 'shipped': K.r4(shipped), 'transit': K.r4(transit), 'received': received, 'stocked': stocked, 'invoiced': K.r4(inv_qty),
                    'open': K.r4(max(0.0, qty - received)), 'recv_pct': round(received / qty * 100, 1) if qty else None, 'stock_pct': round(stocked / qty * 100, 1) if qty else None,
                    'inv_pct': round(inv_qty / qty * 100, 1) if qty else None, 'progress': round((received + stocked + inv_qty) / (3 * qty) * 100, 1) if qty else None,
                    'due': db.jsonable(due), 'eta': db.jsonable(eta), 'late': late, 'late_days': (today - due).days if late else 0, 'asns': ', '.join(a['code'] for a in asns),
                    'receipts': ', '.join(r['code'] for r in recs), 'invoices': ', '.join(sorted(set(invs))), 'last_event': ev[-1][1] if ev else '', 'last_time': ev[-1][0] if ev else '',
                    'price': x['price'], 'amount': amt, 'currency': x.get('currency') or 'CNY', 'batches': len(recs), 'buyer': x.get('buyer') or '', 'line_status': x['status']})
    return out


def recon(c) -> list:
    pt, rc, il, iv, prl, pr = T_['purchase_order'], T_['purchase_receipt'], T_['ap_invoice_line'], T_['ap_invoice'], T_['pu_pay_req_line'], T_['pu_pay_req']
    st = T_['supplier_statement']
    out = []
    cache = {}
    for po in db.rows(c, 'purchase_order', pt.c.status.in_(('approved', 'sent', 'partial', 'received', 'closed')), order=pt.c.id.desc(), limit=300):
        recs = db.rows(c, 'purchase_receipt', rc.c.purchase_order == po['id'], rc.c.status == 'done')
        recv = K.r2(sum(K.num(r['total']) for r in recs))
        rids = [r['id'] for r in recs] or [-1]
        invs = {}
        for x in db.rows(c, 'ap_invoice_line', il.c.purchase_receipt.in_(rids)):
            inv = db.get(c, 'ap_invoice', x['invoice'])
            if inv and inv['status'] != 'void':
                invs.setdefault(inv['id'], [inv, 0.0])[1] += K.num(x['total'])
        inv_amt = K.r2(sum(v[1] for v in invs.values()))
        paid = K.r2(sum(K.num(v[0]['paid']) * (v[1] / v[0]['total'] if v[0]['total'] else 0) for v in invs.values()))
        months = sorted({r['receive_date'].strftime('%Y-%m') for r in recs if r.get('receive_date')})
        sts = db.rows(c, 'supplier_statement', st.c.supplier == po['supplier'], st.c.period.in_(months or ['-']))
        reqs = []
        for v in invs.values():
            for x in db.rows(c, 'pu_pay_req_line', prl.c.invoice == v[0]['id']):
                r = db.get(c, 'pu_pay_req', x['pay_req'])
                if r and r['status'] != 'void' and r not in reqs:
                    reqs.append(r)
        due = min((v[0]['due_date'] for v in invs.values() if v[0].get('due_date')), default=None)
        diff = []
        if recv and abs(recv - inv_amt) > 0.01:
            diff.append('uninvoiced' if inv_amt < recv else 'over_invoiced')
        if inv_amt and paid < inv_amt - 0.01 and due and due < K.today():
            diff.append('overdue')
        if any(s['status'] == 'disputed' for s in sts):
            diff.append('disputed')
        code, name = _sup_name(c, po['supplier'], cache)
        out.append({'po': po['code'], 'po_id': po['id'], 'supplier': po['supplier'], 'sup_code': code, 'sup_name': name, 'received': recv,
                    'statements': ', '.join(s['code'] for s in sts), 'st_status': sts[-1]['status'] if sts else None,
                    'invoices': ', '.join(v[0].get('invoice_no') or v[0]['code'] for v in invs.values()), 'inv_amount': inv_amt,
                    'inv_date': db.jsonable(max((v[0]['invoice_date'] for v in invs.values() if v[0].get('invoice_date')), default=None)),
                    'inv_status': ('paid' if all(v[0]['status'] == 'paid' for v in invs.values()) else 'partial' if any(v[0]['status'] in ('partial', 'paid') for v in invs.values()) else 'open') if invs else None,
                    'pay_reqs': ', '.join(r['code'] for r in reqs), 'pay_status': reqs[-1]['pay_status'] if reqs else None, 'due': db.jsonable(due), 'paid': paid,
                    'unpaid': K.r2(inv_amt - paid), 'diff': diff})
    return out


# ───────────────────────── 报表中心 / 订阅推送 ─────────────────────────
CATALOG = [
    ('compliance', '资质合规看板', '资质与风险', 'board'), ('spend', '采购支出分析', '支出与成本', 'analysis'), ('variance', '采购价差分析', '支出与成本', 'analysis'),
    ('delivery', '交付绩效', '交付与执行', 'analysis'), ('trend', '采购价格趋势', '价格与行情', 'analysis'), ('tracking', '订单跟踪', '交付与执行', 'detail'),
    ('recon', '对账开票状态', '交付与执行', 'detail'),
]
CAT_THEME = {'资质与风险': 'risk', '支出与成本': 'cost', '交付与执行': 'exec', '价格与行情': 'price'}


def run(c, key, **kw):
    """跑一张标准报表并记下运行信息（报表中心显示最近运行时间 / 耗时 / 行数）。"""
    import time
    t0 = time.time()
    fn = {'compliance': lambda: compliance(c), 'spend': lambda: spend(c, kw.get('dim') or 'supplier', kw.get('days') or 365),
          'variance': lambda: variance(c, kw.get('days') or 90), 'delivery': lambda: delivery(c, kw.get('days') or 90),
          'trend': lambda: trend(c, kw.get('months') or 6), 'tracking': lambda: tracking(c, kw.get('open_only', True), kw.get('supplier')),
          'recon': lambda: recon(c)}[key]
    res = fn()
    rows = res['rows'] if isinstance(res, dict) else res
    ms = int((time.time() - t0) * 1000)
    try:
        db.set_setting(c, f'pu_rep:{key}', f'{db.jsonable(db.clock.now())}|{ms}|{len(rows)}|{len(rows[0]) if rows else 0}', _tr('采购报表最近运行'))
    except Exception:   # noqa: BLE001 —— 只读连接里跑的不记
        pass
    return res


def catalog(c) -> list:
    sub = TABLES['pu_report_sub']
    out = []
    for key, name, theme, rtype in CATALOG:
        info = (db.setting(c, f'pu_rep:{key}') or '').split('|')
        subs = db.rows(c, 'pu_report_sub', sub.c.report == key, sub.c.active.is_(True))
        out.append({'key': key, 'name': _tr(name), 'theme': _tr(theme), 'theme_key': CAT_THEME[theme], 'type': rtype, 'custom': False, 'source': 'pu.' + key,
                    'freq': _tr('实时'), 'last_run': info[0] if info and info[0] else None, 'ms': int(info[1]) if len(info) > 1 and info[1] else None,
                    'rows': int(info[2]) if len(info) > 2 and info[2] else None, 'fields': int(info[3]) if len(info) > 3 and info[3] else None,
                    'subs': len(subs), 'channels': ', '.join(sorted({s.get('channel') or 'inbox' for s in subs})), 'export': True})
    try:
        from ..impl import reports
        for k, ds in reports.DATASETS.items():
            if str(getattr(ds, 'entity', '')).startswith('pu_') or k in ('purchase_order', 'purchase_receipt', 'supplier_perf'):
                out.append({'key': 'ds:' + k, 'name': _tr(ds.label), 'theme': _tr('自定义报表'), 'theme_key': 'custom', 'type': 'dataset', 'custom': True, 'source': k, 'freq': _tr('按需'),
                            'subs': 0, 'export': True})
    except Exception:   # noqa: BLE001
        pass
    return out


def summary(c, key) -> tuple[str, str]:
    """订阅推送的摘要：标题 + 前几行。"""
    name = _tr(dict((k, n) for k, n, _, _ in CATALOG)[key])
    res = run(c, key)
    rows = res['rows'] if isinstance(res, dict) else res
    lines = []
    for r in rows[:10]:
        if key == 'compliance':
            lines.append(_tr('{c} {n}：缺口分 {g}，{a}', c=r['code'], n=r['name'], g=r['gap'], a=r['advice']))
        elif key == 'spend':
            lines.append(_tr('{l}：{s:,.2f}（{p}%）', l=r['label'], s=r['spend'], p=r['share']))
        elif key == 'variance':
            lines.append(_tr('{c} {n}：价差 {v}（{p}%）', c=r['code'], n=r['name'], v=r['var_amt'], p=r['var_pct']))
        elif key == 'delivery':
            lines.append(_tr('{c} {n}：准时 {o}%，合格 {q}%，得分 {s}', c=r['code'], n=r['name'], o=r['otd'], q=r['pass_rate'], s=r['score']))
        elif key == 'trend':
            lines.append(_tr('{c} {n}：本期 {p}，累计 {u}%，波动 {v}%', c=r['code'], n=r['name'], p=r['current'], u=r['cum'], v=r['volatility']))
        elif key == 'tracking':
            if r['late']:
                lines.append(_tr('{po}#{s} {m}：逾期 {d} 天，未交 {q:g}', po=r['po'], s=r['seq'], m=r['mat_name'], d=r['late_days'], q=r['open']))
        else:
            if r['diff']:
                lines.append(_tr('{po}：收货 {a:,.2f}，开票 {b:,.2f}，未付 {u:,.2f}', po=r['po'], a=r['received'], b=r['inv_amount'], u=r['unpaid']))
    return _tr('{n}（{d}）', n=name, d=K.today()), '\n'.join(lines) or _tr('本期没有需要关注的数据')


def push_sub(c, sub) -> bool:
    from ..sysadmin import channels
    title, body = summary(c, sub['report'])
    channels.send(c, sub.get('channel') or 'inbox', title, body, role=sub.get('to_role') or None, user=sub.get('to_user') or None, link='/purchase/workbench?tab=' + sub['report'])
    db.update(c, 'pu_report_sub', sub['id'], {'last_sent': db.clock.now(), 'runs': (sub.get('runs') or 0) + 1}, raw=True)
    return True


def sub_job(c) -> int:
    t = TABLES['pu_report_sub']
    d = K.today()
    n = 0
    for s in db.rows(c, 'pu_report_sub', t.c.active.is_(True)):
        last = s['last_sent'].date() if s.get('last_sent') else None
        due = (s['freq'] == 'daily' and last != d) or (s['freq'] == 'weekly' and d.weekday() == 0 and last != d) or (s['freq'] == 'monthly' and d.day == 1 and last != d)
        if due:
            push_sub(c, s)
            n += 1
    return n


INC_RISK = {'EXW': '卖方工厂交货', 'FCA': '货交承运人', 'FOB': '装运港船上', 'CFR': '装运港船上', 'CIF': '装运港船上', 'DAP': '目的地指定地点', 'DDP': '目的地完税后'}
INC_COST = {'EXW': '买方承担全部运费与风险', 'FCA': '卖方负责出口清关', 'FOB': '卖方负责装船前费用', 'CFR': '卖方付到目的港运费', 'CIF': '卖方付运费与保险',
            'DAP': '卖方付到目的地运费，买方进口清关', 'DDP': '卖方承担全部费用含进口税'}


def terms(c) -> list:
    """付款交货条件（只读引用）：主数据的付款条件 + 交货条件（国际贸易术语，字典可扩展）。"""
    out = []
    for p in db.rows(c, 'pay_term', order=T_['pay_term'].c.code):
        out.append({'code': p['code'], 'kind': 'pay', 'name': p['name'], 'days': p.get('days'), 'installments': p.get('installments'), 'cash_disc': p.get('cash_disc'),
                    'risk_point': None, 'cost_rule': None, 'status': p.get('md_status'), 'version': p.get('md_version'), 'eff': db.jsonable(p.get('md_from')), 'source': _tr('主数据 · 付款条件')})
    from ..schema_pu import INCOTERM
    from ..schema import BY_NAME
    f = next(x for x in BY_NAME['pu_contract'].fields if x.name == 'incoterm')
    for k, v in (f.enum or INCOTERM).items():
        out.append({'code': k, 'kind': 'delivery', 'name': _tr(v), 'days': None, 'installments': None, 'cash_disc': None, 'risk_point': _tr(INC_RISK[k]) if k in INC_RISK else '',
                    'cost_rule': _tr(INC_COST[k]) if k in INC_COST else '', 'status': 'published', 'version': 1, 'eff': None, 'source': _tr('字典 · 交货条件')})
    return out


def _send_now(c, sub, body, user):
    push_sub(c, sub)
    return {'msg': _tr('已推送')}


from ..crud import action as _action  # noqa: E402
_action('pu_report_sub', 'send_now')(_send_now)
