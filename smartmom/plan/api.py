"""计划工作台接口：总览、供需汇总、净需求汇总、安全库存分析、粗能力（主计划口径）、主计划达成率、订单跟踪、延误分析、产能负荷、计划日历、
主计划批量生成、负荷重算、例外扫描、预测冲销、方案对比、参数、AI 分析。"""
import math
from collections import defaultdict
from datetime import date, timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException

from .. import db, perms
from ..crud import attach_labels, out
from ..i18n import _tr
from ..schema import TABLES
from . import ai_plan, capacity, common as K, mps as MPS, mrpx

router = APIRouter()
R_MRP = perms.require('mrp.mrp_suggestion.read')


def _latest(c):
    from ..erp.mrp import latest_run
    return latest_run(c)


@router.get('/api/plan/overview')
def overview(user=Depends(R_MRP)):
    with db.engine.connect() as c:
        mt = TABLES['mps']
        mpss = attach_labels(c, 'mps', db.rows(c, 'mps', order=mt.c.id.desc(), limit=100))
        xt = TABLES['pl_exception']
        exc = defaultdict(int)
        for e in db.rows(c, 'pl_exception', xt.c.status.in_(('open', 'claimed'))):
            exc[e['severity']] += 1
        lt = TABLES['pl_load']
        r = _latest(c)
        k = {'mps': len(mpss), 'mps_open': sum(1 for m in mpss if (m['open_qty'] or 0) > 0), 'exc': dict(exc), 'exc_total': sum(exc.values()),
             'load_over': c.execute(sa.select(sa.func.count()).select_from(lt).where(lt.c.judge == 'over')).scalar() or 0,
             'ctp_open': c.execute(sa.select(sa.func.count()).select_from(TABLES['pl_ctp']).where(TABLES['pl_ctp'].c.status == 'draft')).scalar() or 0,
             'fc_over': c.execute(sa.select(sa.func.count()).select_from(TABLES['pl_fc_consume']).where(TABLES['pl_fc_consume'].c.over.is_(True))).scalar() or 0,
             'run': out([r])[0] if r else None}
    return {'kpi': k, 'mps': out(mpss)}


@router.get('/api/plan/summary')
def summary(user=Depends(R_MRP)):
    """供需汇总：最近一次 MRP 的每个物料：需求、供应、计划订单、期末、缺口。"""
    with db.engine.connect() as c:
        r = _latest(c)
        if not r:
            return []
        res = {}
        for e in db.rows(c, 'pl_element', run=r['id']):
            x = res.setdefault(e['material'], {'material': e['material'], 'demand': 0.0, 'supply': 0.0, 'planned': 0.0, 'onhand': 0.0, 'net': 0.0, 'end': 0.0, 'n': 0})
            if e['elem'] == 'onhand':
                x['onhand'] += e['qty_s'] or 0
            elif e['elem'] == 'planned':
                x['planned'] += e['qty_s'] or 0
            else:
                x['supply'] += e['qty_s'] or 0
            x['demand'] += e['qty_d'] or 0
            x['net'] += e['net'] or 0
            x['end'] = e['balance']
            x['n'] += 1
        rows = attach_labels(c, 'pl_element', [{**v, 'id': k} for k, v in res.items()])
    for x in rows:
        x['gap'] = K.r4(max(0.0, x['demand'] - x['onhand'] - x['supply']))
    return sorted(out(rows), key=lambda x: -x['gap'])


@router.get('/api/plan/net')
def net(user=Depends(R_MRP)):
    """净需求汇总：最近一次 MRP 每个物料 × 周的缺口（期初 + 已有供应 不够需求的部分），过去周的标逾期。"""
    with db.engine.connect() as c:
        r = _latest(c)
        if not r:
            return []
        bt = TABLES['pl_balance']
        rows = attach_labels(c, 'pl_balance', db.rows(c, 'pl_balance', bt.c.run == r['id'], bt.c.shortage > 0, order=bt.c.start))
    today = K.today()
    for x in rows:
        x['overdue'] = bool(x['start'] and x['start'] < K.monday(today))
    return out(rows)


@router.get('/api/plan/safety')
def safety(user=Depends(R_MRP)):
    """安全库存分析：现有 vs 安全库存、近 90 天日均用量和波动、覆盖天数、建议安全库存（1.65σ√提前期）。"""
    from ..erp.mrp import plan_params
    with db.engine.connect() as c:
        mats = {m['id']: m for m in db.rows(c, 'material')}
        mp = {r['material']: r for r in db.rows(c, 'mat_plan')}
        ids = [m for m in mats if (mats[m].get('safety_stock') or 0) > 0 or (mp.get(m) or {}).get('safety_stock')]
        tt = TABLES['stock_txn']
        since = K.today() - timedelta(days=90)
        use = defaultdict(lambda: defaultdict(float))
        for mid, t, q in c.execute(sa.select(tt.c.material, tt.c.time, tt.c.qty).where((tt.c.ttype == 'out') & (tt.c.time >= since))):
            if t:
                use[mid][t.date()] += q or 0
        res = []
        for mid in ids:
            pp = plan_params(c, mid)
            days = [use[mid].get(since + timedelta(days=i), 0.0) for i in range(90)]
            avg = sum(days) / 90
            sd = math.sqrt(sum((d - avg) ** 2 for d in days) / 89) if avg > 0 else 0.0
            sug = K.r2(1.65 * sd * math.sqrt(max(1, pp['lead'])))
            onh = K.onhand(c, mid)
            st = 'below' if onh < pp['safety'] - 1e-9 else ('over' if avg > 0 and onh / avg > 60 else 'ok')
            res.append({'material': mid, 'code': mats[mid]['code'], 'name': mats[mid]['name'], 'unit': mats[mid].get('unit'), 'safety': pp['safety'], 'onhand': K.r4(onh),
                        'avg_daily': K.r4(avg), 'sd': K.r4(sd), 'lead': pp['lead'], 'cover_days': K.r2(onh / avg) if avg > 0 else None, 'suggest': sug, 'status': st,
                        'advice': (_tr('建议调高到 {s:g}', s=sug) if sug > pp['safety'] * 1.2 else _tr('可以调低到 {s:g}', s=sug) if 0 < sug < pp['safety'] * 0.6 else _tr('合理'))})
    return sorted(res, key=lambda x: {'below': 0, 'over': 2}.get(x['status'], 1))


@router.get('/api/plan/rccp')
def rccp(user=Depends(R_MRP)):
    with db.engine.connect() as c:
        return capacity.rccp(c)


@router.get('/api/plan/achievement')
def achievement(user=Depends(R_MRP)):
    """主计划达成率：每张主计划已过去和本周的行，计划产出 vs 实际完工（当周交期的工单完工 + 委外合格回货）。"""
    with db.engine.connect() as c:
        res = []
        today = K.today()
        wot = TABLES['work_order']
        for m in db.rows(c, 'mps'):
            for x in K.lines(c, 'mps_line', 'mps', m['id']):
                ws = K.week_of(x['week'])
                if ws > today or not (x['plan_qty'] or 0):
                    continue
                we = ws + timedelta(days=6)
                act = 0.0
                for w in db.rows(c, 'work_order', wot.c.product == m['material']):
                    d = K.as_date(w['due'])
                    if d and ws <= d <= we:
                        act += w['qty_done'] or 0
                if 'os_receipt' in TABLES:
                    rt = TABLES['os_receipt']
                    for r in db.rows(c, 'os_receipt', rt.c.status == 'posted', rt.c.receipt_date >= ws, rt.c.receipt_date <= we):
                        o = db.get(c, 'outsource_order', r['order'])
                        if o and o['material'] == m['material']:
                            act += r['qty_ok'] or 0
                res.append({'mps': m['code'], 'material': m['material'], 'week': x['week'], 'plan': x['plan_qty'], 'actual': K.r4(act),
                            'rate': K.r2(act / x['plan_qty'] * 100) if x['plan_qty'] else None, 'gap': K.r4(max(0.0, (x['plan_qty'] or 0) - act))})
        res = attach_labels(c, 'mps', res)
    return out(res)


@router.get('/api/plan/orders')
def orders(user=Depends(R_MRP)):
    """订单跟踪：未完的销售订单行 → 关联工单进度、缺料例外、承诺交期、风险。"""
    with db.engine.connect() as c:
        so, sl = TABLES['sales_order'], TABLES['so_line']
        xt = TABLES['pl_exception']
        short = {e['material'] for e in db.rows(c, 'pl_exception', xt.c.status.in_(('open', 'claimed')), xt.c.etype.in_(('shortage', 'lead_short')))}
        today = K.today()
        res = []
        q = sa.select(sl, so.c.code.label('so_code'), so.c.customer, so.c.id.label('so_id')).join(so, so.c.id == sl.c.sales_order).where(
            so.c.status.in_(('confirmed', 'partial', 'credit_hold')) & (sl.c.status == 'open'))
        for r in c.execute(q).mappings():
            wo = db.get(c, 'work_order', r['work_order']) if r['work_order'] else db.get(c, 'work_order', sales_order=r['so_id'], product=r['material'])
            due = K.as_date(r['due'])
            left = (r['qty'] or 0) - (r['qty_shipped'] or 0)
            risk = 'late' if due and due < today and left > 0 else ('risk' if (wo and K.as_date(wo['due']) and due and K.as_date(wo['due']) > due) or r['material'] in short else 'ok')
            res.append({'so': r['so_code'], 'seq': r['seq'], 'customer': r['customer'], 'material': r['material'], 'qty': r['qty'], 'shipped': r['qty_shipped'], 'due': due,
                        'promise': r.get('promise_date'), 'wo': (wo or {}).get('code'), 'wo_status': (wo or {}).get('status'), 'wo_done': (wo or {}).get('qty_done'),
                        'short': r['material'] in short, 'risk': risk})
        res = attach_labels(c, 'so_line', res)
    return sorted(out(res), key=lambda x: ({'late': 0, 'risk': 1}.get(x['risk'], 2), str(x['due'])))


@router.get('/api/plan/delays')
def delays(user=Depends(R_MRP)):
    """延误分析：采购到货晚于订单交期、委外回货延误、工单完工晚于交期，按供应商 / 物料汇总。"""
    with db.engine.connect() as c:
        rows = []
        rl, rt, pl = TABLES['receipt_line'], TABLES['purchase_receipt'], TABLES['po_line']
        sup = {s['id']: s['name'] for s in db.rows(c, 'supplier')}
        for d, due, sid, mid, code in c.execute(sa.select(rt.c.receive_date, pl.c.due, rt.c.supplier, rl.c.material, rt.c.code).join(rt, rt.c.id == rl.c.purchase_receipt).join(
                pl, pl.c.id == rl.c.po_line)):
            d, due = K.as_date(d), K.as_date(due)
            if d and due and d > due:
                rows.append({'kind': 'po', 'who': sup.get(sid, ''), 'material': mid, 'ref': code, 'days': (d - due).days})
        if 'os_receipt' in TABLES:
            for r in db.rows(c, 'os_receipt', status='posted'):
                if (r['delay_days'] or 0) > 0:
                    o = db.get(c, 'outsource_order', r['order']) or {}
                    rows.append({'kind': 'os', 'who': r['supplier'], 'material': o.get('material'), 'ref': r['code'], 'days': r['delay_days']})
        wot = TABLES['work_order']
        for w in db.rows(c, 'work_order', wot.c.status.in_(('completed', 'closed'))):
            if w['due'] and w['updated_at'] and w['updated_at'] > w['due']:
                rows.append({'kind': 'wo', 'who': _tr('车间'), 'material': w['product'], 'ref': w['code'], 'days': (w['updated_at'] - w['due']).days})
        grp = {}
        for x in rows:
            g = grp.setdefault((x['kind'], x['who']), {'kind': x['kind'], 'who': x['who'], 'n': 0, 'days': 0, 'max': 0, 'refs': []})
            g['n'] += 1
            g['days'] += x['days']
            g['max'] = max(g['max'], x['days'])
            g['refs'].append(x['ref'])
        groups = [{**g, 'avg': K.r2(g['days'] / g['n']), 'refs': ', '.join(g['refs'][:8])} for g in grp.values()]
    return {'groups': sorted(groups, key=lambda g: -g['days']), 'count': len(rows)}


@router.get('/api/plan/load')
def load(user=Depends(R_MRP)):
    with db.engine.connect() as c:
        lt = TABLES['pl_load']
        return out(db.rows(c, 'pl_load', order=lt.c.start))


@router.post('/api/plan/load/recalc')
def load_recalc(user=Depends(perms.require('mrp.run'))):
    with db.engine.begin() as c:
        n = capacity.recalc(c)
    return {'ok': True, 'msg': _tr('已重算负荷：{n} 行', n=n)}


@router.post('/api/plan/exceptions/scan')
def exc_scan(user=Depends(perms.require('mrp.run'))):
    with db.engine.begin() as c:
        n = mrpx.scan(c)
    return {'ok': True, 'msg': _tr('扫描完成：新增 {n} 条例外', n=n)}


@router.post('/api/plan/fc/recalc')
def fc_recalc(user=Depends(perms.require('mrp.run'))):
    with db.engine.begin() as c:
        n = mrpx.consume(c)
    return {'ok': True, 'msg': _tr('已重新冲销 {n} 条预测', n=n)}


@router.post('/api/plan/mps/generate')
def mps_generate(body: dict = Body(default={}), user=Depends(perms.require('mrp.mps.create'))):
    """给有订单或预测的自制成品各建一张主计划（已有未下达完的跳过）。"""
    from ..erp.mrp import make_or_buy
    with db.engine.begin() as c:
        mids = [int(x) for x in body.get('materials') or []]
        if not mids:
            ft = TABLES['forecast']
            mids = sorted({f['material'] for f in db.rows(c, 'forecast', ft.c.due >= K.today())} | {m for m in [r[3] for r in _so_materials(c)]})
            mids = [m for m in mids if (db.get(c, 'material', m) or {}).get('mtype') in ('fg', 'semi') and make_or_buy(c, m) == 'make']
        made = []
        mt = TABLES['mps']
        for m in mids:
            if any(x['plan_status'] in ('draft', 'simulated', 'confirmed') for x in db.rows(c, 'mps', mt.c.material == m)):
                continue
            rid = db.insert(c, 'mps', {'material': m, 'start': K.monday(K.today()), 'source': 'make'})
            MPS.calc(c, rid)
            made.append(db.get(c, 'mps', rid)['code'])
    return {'ok': True, 'msg': _tr('已生成 {n} 张主计划：{c}', n=len(made), c=', '.join(made)) if made else _tr('没有需要新建的主计划')}


def _so_materials(c):
    so, sl = TABLES['sales_order'], TABLES['so_line']
    return c.execute(sa.select(sl.c.id, sl.c.qty, sl.c.due, sl.c.material).join(so, so.c.id == sl.c.sales_order).where(
        so.c.status.in_(('confirmed', 'partial')) & (sl.c.status == 'open'))).all()


@router.get('/api/plan/sim/compare')
def sim_compare(mps: int, user=Depends(R_MRP)):
    with db.engine.connect() as c:
        return MPS.compare(c, mps)


@router.get('/api/plan/calendar')
def calendar(year: int = 0, user=Depends(R_MRP)):
    """计划日历（只读）：按工作日规则（有工厂日历时按工厂日历）列出全年每天是否工作日、统计。"""
    year = year or K.today().year
    with db.engine.connect() as c:
        d = date(year, 1, 1)
        days, work, nxt_rest = [], 0, None
        while d.year == year:
            w = K.is_workday(c, d)
            days.append({'d': d.isoformat(), 'w': w})
            work += w
            if not w and d.weekday() < 5 and d >= K.today() and nxt_rest is None:
                nxt_rest = d.isoformat()
            d += timedelta(days=1)
        try:
            from ..mdm import calendar as cal   # noqa: F401
            source = 'factory'
        except Exception:   # noqa: BLE001
            source = 'weekday'
        sh = K.shift_hours(c)
        shifts = len([s for s in db.rows(c, 'shift') if s.get('active') is not False])
    total = len(days)
    first = next((x['d'] for x in days if x['w']), None)
    return {'year': year, 'days': days, 'workdays': work, 'restdays': total - work, 'ratio': K.r2(work / total * 100), 'first_workday': first, 'next_holiday': nxt_rest,
            'shift_hours': K.r2(sh), 'shifts': shifts, 'week_hours': K.r2(sh * 5), 'source': source}


@router.get('/api/plan/params')
def params_get(user=Depends(R_MRP)):
    with db.engine.connect() as c:
        return [{'key': k, 'value': K.p(c, k), 'default': d, 'group': g, 'group_label': _tr(K.GROUPS[g]), 'label': _tr(lbl)} for k, (d, g, lbl) in K.PARAMS.items()]


@router.put('/api/plan/params')
def params_put(body: dict = Body(...), user=Depends(perms.require('system.setting.update'))):
    with db.engine.begin() as c:
        for k, v in (body or {}).items():
            if k not in K.PARAMS:
                raise HTTPException(400, _tr('没有这个参数：{k}', k=k))
            db.set_setting(c, k, str(v), _tr(K.PARAMS[k][2])[:190])
    return {'ok': True, 'msg': _tr('已保存')}


@router.post('/api/plan/ai/{entity}/{rid}')
def ai(entity: str, rid: int, user=Depends(R_MRP)):
    if entity not in ai_plan.FN:
        raise HTTPException(404, _tr('没有这个分析'))
    with db.engine.connect() as c:
        row = db.get(c, entity, rid)
        if not row:
            raise HTTPException(404, _tr('记录不存在'))
        return {'text': ai_plan.analyze(c, entity, row)}
