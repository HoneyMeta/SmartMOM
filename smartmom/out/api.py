"""委外管理接口：工作台（总览流程、仪表板、执行率、准时交付、损耗分析、在制统计、工序进度看板）、委外需求、齐套分析运行、供应商库存账龄、
结算单生成、催货预警刷新 / 批量催货、参数、AI 分析。"""
from collections import defaultdict

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException

from .. import db, perms
from ..crud import attach_labels, out
from ..i18n import _tr
from ..schema import TABLES
from . import ai_out, common as K, ledger, track

router = APIRouter()
R_ORDER = perms.require('outsource.outsource_order.read')


def _ord_open(c):
    ot = TABLES['outsource_order']
    return db.rows(c, 'outsource_order', ot.c.status.in_(('draft', 'sent', 'partial', 'received')))


@router.get('/api/out/overview')
def overview(user=Depends(R_ORDER)):
    """总览：委外订单 → 用料清单 / 发料 → 加工回货 → 检验与不良处置 → 委外结算，每个节点的待办数量。"""
    def cnt(c, ent, *conds):
        t = TABLES[ent]
        return c.execute(sa.select(sa.func.count()).select_from(t).where(sa.and_(sa.true(), *conds))).scalar() or 0
    with db.engine.connect() as c:
        T = TABLES
        nodes = [
            {'key': 'order', 'label': _tr('委外订单'), 'path': '/e/outsource_order', 'n': cnt(c, 'outsource_order', T['outsource_order'].c.status.in_(('draft', 'sent', 'partial'))),
             'hint': _tr('未完成')},
            {'key': 'bom', 'label': _tr('委外用料清单'), 'path': '/e/os_bom', 'n': cnt(c, 'os_bom', T['os_bom'].c.kit_status != 'ok', T['os_bom'].c.status != 'void'), 'hint': _tr('未齐套')},
            {'key': 'issue', 'label': _tr('委外发料'), 'path': '/e/os_issue', 'n': cnt(c, 'os_issue', T['os_issue'].c.status.in_(('draft', 'approved'))), 'hint': _tr('待过账')},
            {'key': 'stock', 'label': _tr('供应商库存'), 'path': '/e/os_stock', 'n': cnt(c, 'os_stock', T['os_stock'].c.balance > 0), 'hint': _tr('有结存')},
            {'key': 'progress', 'label': _tr('委外进度'), 'path': '/e/os_progress', 'n': cnt(c, 'os_progress', T['os_progress'].c.biz_status.in_(('plan', 'confirmed', 'released'))),
             'hint': _tr('在制')},
            {'key': 'receipt', 'label': _tr('委外入库'), 'path': '/e/os_receipt', 'n': cnt(c, 'os_receipt', T['os_receipt'].c.status.in_(('draft', 'inspecting'))), 'hint': _tr('待入库')},
            {'key': 'dispose', 'label': _tr('不良品处置'), 'path': '/e/os_dispose', 'n': cnt(c, 'os_dispose', T['os_dispose'].c.status == 'draft'), 'hint': _tr('待处置')},
            {'key': 'loss', 'label': _tr('损耗台账'), 'path': '/e/os_loss', 'n': cnt(c, 'os_loss', T['os_loss'].c.judge == 'over'), 'hint': _tr('超耗')},
            {'key': 'deduct', 'label': _tr('超耗扣款'), 'path': '/e/os_deduct', 'n': cnt(c, 'os_deduct', T['os_deduct'].c.progress.in_(('first', 'review'))), 'hint': _tr('待审')},
            {'key': 'settle', 'label': _tr('委外结算'), 'path': '/e/os_settle', 'n': cnt(c, 'os_settle', T['os_settle'].c.status == 'draft'), 'hint': _tr('待确认')},
            {'key': 'chase', 'label': _tr('逾期催货'), 'path': '/e/os_chase', 'n': cnt(c, 'os_chase', T['os_chase'].c.chase_status != 'closed'), 'hint': _tr('预警')},
        ]
    edges = [('order', 'bom'), ('bom', 'issue'), ('issue', 'stock'), ('order', 'progress'), ('progress', 'receipt'), ('stock', 'receipt'), ('receipt', 'dispose'),
             ('receipt', 'loss'), ('loss', 'deduct'), ('receipt', 'settle'), ('deduct', 'settle'), ('progress', 'chase')]
    return {'nodes': nodes, 'edges': edges}


def _due(o):
    d = o.get('due')
    return d.date() if hasattr(d, 'date') else d


@router.get('/api/out/dashboard')
def dashboard(user=Depends(R_ORDER)):
    with db.engine.connect() as c:
        orders = _ord_open(c)
        today = K.today()
        wip_amt = 0.0
        for o in orders:
            m = db.get(c, 'material', o['material']) or {}
            wip_amt += max(0.0, (o['qty'] or 0) - (o['qty_back'] or 0)) * float(m.get('price') or 0)
        rt = TABLES['os_receipt']
        rcp = db.rows(c, 'os_receipt', rt.c.status == 'posted')
        ontime = sum(1 for r in rcp if not r['delay_days'])
        stock_amt = sum(s['amount'] or 0 for s in db.rows(c, 'os_stock') if (s['balance'] or 0) > 0)
        aged = sum(1 for s in db.rows(c, 'os_stock') if (s['balance'] or 0) > 0 and (s['age_days'] or 0) > K.pf(c, 'os_age_warn_days'))
        st = TABLES['os_settle']
        unsettled = 0.0
        for r in rcp:
            for y in K.lines(c, 'os_receipt_line', 'receipt', r['id']):
                unsettled += max(0.0, (y['qty_ok'] or 0) - (y['qty_settled'] or 0)) * (y['price'] or 0)
        kpi = {'orders_open': len([o for o in orders if o['status'] != 'received']), 'overdue': sum(1 for o in orders if _due(o) and _due(o) < today and o['status'] in ('sent', 'partial')),
               'wip_amount': K.r2(wip_amt), 'ontime_rate': K.r2(ontime / len(rcp) * 100) if rcp else None, 'receipts': len(rcp),
               'ng_rate': K.r2(sum(r['qty_ng'] or 0 for r in rcp) / max(1, sum(r['qty'] or 0 for r in rcp)) * 100) if rcp else None,
               'over_loss': c.execute(sa.select(sa.func.count()).select_from(TABLES['os_loss']).where(TABLES['os_loss'].c.judge == 'over')).scalar() or 0,
               'over_amount': K.r2(sum(x['over_amt'] or 0 for x in db.rows(c, 'os_loss') if x['judge'] in ('over', 'deducted'))),
               'stock_amount': K.r2(stock_amt), 'stock_aged': aged, 'unsettled': K.r2(unsettled),
               'payable': K.r2(sum(s['total'] or 0 for s in db.rows(c, 'os_settle', st.c.status == 'confirmed')) - sum(s['invoiced'] or 0 for s in db.rows(c, 'os_settle', st.c.status == 'confirmed'))),
               'chases': c.execute(sa.select(sa.func.count()).select_from(TABLES['os_chase']).where(TABLES['os_chase'].c.chase_status != 'closed')).scalar() or 0}
        by_mode = defaultdict(int)
        for o in orders:
            by_mode[o.get('mode') or 'oper'] += 1
    return {'kpi': kpi, 'by_mode': dict(by_mode)}


@router.get('/api/out/exec_rate')
def exec_rate(user=Depends(R_ORDER)):
    """执行率：按供应商，委外数量 vs 已回货 / 合格，已完成的单里按期完成的比例。"""
    with db.engine.connect() as c:
        ot = TABLES['outsource_order']
        res = {}
        for o in db.rows(c, 'outsource_order', ot.c.status != 'cancelled'):
            r = res.setdefault(o['supplier'], {'supplier': o['supplier'], 'orders': 0, 'qty': 0.0, 'back': 0.0, 'ok': 0.0, 'done': 0, 'done_ontime': 0})
            r['orders'] += 1
            r['qty'] += o['qty'] or 0
            r['back'] += o['qty_back'] or 0
            r['ok'] += o['qty_ok'] or 0
            if o['status'] in ('received', 'closed'):
                r['done'] += 1
                if o.get('due') and o.get('received_at') and o['received_at'] <= o['due']:
                    r['done_ontime'] += 1
        for r in res.values():
            r['exec_rate'] = K.r2(r['back'] / r['qty'] * 100) if r['qty'] else None
            r['yield'] = K.r2(r['ok'] / r['back'] * 100) if r['back'] else None
            r['ontime_close'] = K.r2(r['done_ontime'] / r['done'] * 100) if r['done'] else None
    return sorted(res.values(), key=lambda x: -(x['qty'] or 0))


@router.get('/api/out/ontime')
def ontime(user=Depends(R_ORDER)):
    """准时交付：按供应商，入库回货批次里按期（不晚于计划完工）的比例和平均延误。"""
    with db.engine.connect() as c:
        rt = TABLES['os_receipt']
        res = {}
        for r in db.rows(c, 'os_receipt', rt.c.status == 'posted'):
            x = res.setdefault(r['supplier'], {'supplier': r['supplier'], 'batches': 0, 'ontime': 0, 'late_days': 0, 'qty': 0.0})
            x['batches'] += 1
            x['qty'] += r['qty'] or 0
            if not r['delay_days']:
                x['ontime'] += 1
            x['late_days'] += r['delay_days'] or 0
        for x in res.values():
            x['rate'] = K.r2(x['ontime'] / x['batches'] * 100) if x['batches'] else None
            x['avg_delay'] = K.r2(x['late_days'] / x['batches']) if x['batches'] else None
    return sorted(res.values(), key=lambda x: (x['rate'] if x['rate'] is not None else 999))


@router.get('/api/out/loss_analysis')
def loss_analysis(user=Depends(R_ORDER)):
    with db.engine.connect() as c:
        rows = attach_labels(c, 'os_loss', db.rows(c, 'os_loss'))
        sup = {}
        for x in rows:
            s = sup.setdefault(x['supplier'], {'supplier': x['supplier'], 'items': 0, 'over_items': 0, 'over_amt': 0.0, 'std_use': 0.0, 'act_use': 0.0})
            s['items'] += 1
            s['over_items'] += 1 if x['judge'] in ('over', 'deducted') else 0
            s['over_amt'] += x['over_amt'] or 0
            s['std_use'] += x['std_use'] or 0
            s['act_use'] += x['act_use'] or 0
        for s in sup.values():
            s['over_amt'] = K.r2(s['over_amt'])
            s['use_pct'] = K.r2(s['act_use'] / s['std_use'] * 100) if s['std_use'] else None
        top = sorted([x for x in rows if (x['over_qty'] or 0) > 0], key=lambda x: -(x['over_amt'] or 0))[:20]
    return {'suppliers': sorted(sup.values(), key=lambda s: -s['over_amt']), 'top': out(top)}


@router.get('/api/out/wip')
def wip(user=Depends(R_ORDER)):
    """委外在制：按供应商 × 物料，未回数量和金额；加上供应商库存结存金额。"""
    with db.engine.connect() as c:
        res = {}
        for o in _ord_open(c):
            left = max(0.0, (o['qty'] or 0) - (o['qty_back'] or 0))
            if left <= 1e-9:
                continue
            m = db.get(c, 'material', o['material']) or {}
            k = (o['supplier'], o['material'])
            r = res.setdefault(k, {'supplier': o['supplier'], 'material': o['material'], 'code': m.get('code'), 'name': m.get('name'), 'orders': 0, 'qty': 0.0, 'amount': 0.0})
            r['orders'] += 1
            r['qty'] += left
            r['amount'] += left * float(m.get('price') or 0)
        stock = defaultdict(float)
        for s in db.rows(c, 'os_stock'):
            if (s['balance'] or 0) > 0:
                stock[s['supplier']] += s['amount'] or 0
    rows = sorted(res.values(), key=lambda x: -x['amount'])
    for r in rows:
        r['amount'] = K.r2(r['amount'])
    return {'rows': rows, 'stock': [{'supplier': k, 'amount': K.r2(v)} for k, v in sorted(stock.items(), key=lambda kv: -kv[1])]}


@router.get('/api/out/op_board')
def op_board(user=Depends(R_ORDER)):
    """工序进度看板：按工序汇总各供应商的投入 / 产出 / 在制 / 不良，在制工时最大的是瓶颈。"""
    with db.engine.connect() as c:
        pt = TABLES['os_progress']
        live = {p['id']: p for p in db.rows(c, 'os_progress', pt.c.biz_status.in_(('plan', 'confirmed', 'released')))}
        res = {}
        for pid, p in live.items():
            for x in K.lines(c, 'os_progress_op', 'progress', pid):
                key = x['process'] or x['op_name']
                r = res.setdefault(key, {'process': x['process'], 'op_name': x['op_name'], 'qty_in': 0.0, 'qty_out': 0.0, 'qty_wip': 0.0, 'qty_ok': 0.0, 'qty_ng': 0.0,
                                         'wip_hours': 0.0, 'orders': set(), 'suppliers': set(), 'late': 0, 'detail': []})
                for f in ('qty_in', 'qty_out', 'qty_wip', 'qty_ok', 'qty_ng'):
                    r[f] += x[f] or 0
                r['wip_hours'] += (x['qty_wip'] or 0) * (x['std_hours'] or 0)
                r['orders'].add(p['order'])
                r['suppliers'].add(p['supplier'])
                if (p['delay_days'] or 0) > 0:
                    r['late'] += 1
                r['detail'].append({'progress': p['code'], 'supplier': p['supplier'], 'seq': x['seq'], 'qty_in': x['qty_in'], 'qty_out': x['qty_out'], 'qty_wip': x['qty_wip'],
                                    'status': x['status'], 'delay': p['delay_days']})
        rows = []
        for r in res.values():
            if r['process'] and not r['op_name']:
                r['op_name'] = (db.get(c, 'process', r['process']) or {}).get('name')
            r.update(orders=len(r['orders']), suppliers=', '.join(sorted(x for x in r['suppliers'] if x)), pct=K.r2(r['qty_ok'] / r['qty_in'] * 100) if r['qty_in'] else 0,
                     ng_rate=K.r2(r['qty_ng'] / r['qty_out'] * 100) if r['qty_out'] else 0, wip_hours=K.r2(r['wip_hours']))
            rows.append(r)
    rows.sort(key=lambda r: -r['wip_hours'] or -r['qty_wip'])
    if rows:
        top = max(rows, key=lambda r: (r['wip_hours'], r['qty_wip']))
        for r in rows:
            r['bottleneck'] = r is top and (top['wip_hours'] > 0 or top['qty_wip'] > 0)
    return rows


@router.get('/api/out/demand')
def demand_api(user=Depends(R_ORDER)):
    with db.engine.connect() as c:
        return track.demand(c)


@router.post('/api/out/demand/{sid}/to_order')
def demand_order(sid: int, user=Depends(perms.require('outsource.outsource_order.create'))):
    with db.engine.begin() as c:
        oid = track.demand_to_order(c, sid, user)
        return {'ok': True, 'id': oid, 'code': db.get(c, 'outsource_order', oid)['code'], 'msg': _tr('已转委外单 {c}', c=db.get(c, 'outsource_order', oid)['code'])}


@router.post('/api/out/kit/run')
def kit_run(body: dict = Body(default={}), user=Depends(perms.require('outsource.outsource_order.read'))):
    with db.engine.begin() as c:
        ids = track.run_kit(c, [int(x) for x in body.get('orders') or []] or None)
        rows = attach_labels(c, 'os_kit', [db.get(c, 'os_kit', i) for i in ids])
    return {'ok': True, 'items': out(rows), 'msg': _tr('已分析 {n} 张委外单', n=len(ids))}


@router.get('/api/out/kit')
def kit_list(user=Depends(R_ORDER)):
    with db.engine.connect() as c:
        rows = attach_labels(c, 'os_kit', db.rows(c, 'os_kit', order=TABLES['os_kit'].c.id.desc(), limit=200))
        lines = {r['id']: out(attach_labels(c, 'os_kit_line', K.lines(c, 'os_kit_line', 'kit', r['id']))) for r in rows}
    return {'items': out(rows), 'lines': lines}


@router.get('/api/out/stock/aging')
def stock_aging(user=Depends(perms.require('outsource.os_stock.read'))):
    with db.engine.begin() as c:
        return ledger.aging(c)


@router.post('/api/out/settle/generate')
def settle_gen(body: dict = Body(default={}), user=Depends(perms.require('outsource.os_settle.create'))):
    with db.engine.begin() as c:
        ids = ledger.generate(c, body.get('supplier'), body.get('settle_date'), user)
        codes = [db.get(c, 'os_settle', i)['code'] for i in ids]
    return {'ok': True, 'ids': ids, 'msg': _tr('已生成 {n} 张结算单：{c}', n=len(ids), c=', '.join(codes)) if ids else _tr('没有待结算的回货')}


@router.post('/api/out/chase/refresh')
def chase_refresh(user=Depends(perms.require('outsource.os_chase.read'))):
    with db.engine.begin() as c:
        n = track.refresh_chase(c)
    return {'ok': True, 'msg': _tr('已刷新预警：{n} 张委外单需要关注', n=n)}


@router.post('/api/out/chase/batch')
def chase_batch(body: dict = Body(...), user=Depends(perms.require('outsource.os_chase.update'))):
    from ..crud import run_action
    n = 0
    with db.engine.begin() as c:
        for i in body.get('ids') or []:
            ch = db.get(c, 'os_chase', int(i))
            if ch and ch['chase_status'] != 'closed':
                run_action(c, 'os_chase', ch, 'chase', {'method': body.get('method') or 'msg'}, user)
                n += 1
    return {'ok': True, 'msg': _tr('已批量催货 {n} 条', n=n)}


@router.get('/api/out/params')
def params_get(user=Depends(R_ORDER)):
    with db.engine.connect() as c:
        items = [{'key': k, 'value': K.p(c, k), 'default': d, 'group': g, 'group_label': _tr(K.GROUPS[g]), 'label': _tr(lbl)} for k, (d, g, lbl) in K.PARAMS.items()]
    modes = [{'code': 'SC.ISSUE', 'mode': 'issue', 'name': _tr('发料委外订单'), 'levels': 2}, {'code': 'SC.BUYOUT', 'mode': 'buyout', 'name': _tr('买断委外订单'), 'levels': 2},
             {'code': 'SC.DIRECT', 'mode': 'direct', 'name': _tr('直发委外订单'), 'levels': 2}, {'code': 'SC.REWORK', 'mode': 'rework', 'name': _tr('返工委外订单'), 'levels': 1},
             {'code': 'SC.OPER', 'mode': 'oper', 'name': _tr('工序委外订单'), 'levels': 1}]
    return {'items': items, 'doc_types': modes}


@router.put('/api/out/params')
def params_put(body: dict = Body(...), user=Depends(perms.require('system.setting.update'))):
    with db.engine.begin() as c:
        for k, v in (body or {}).items():
            if k not in K.PARAMS:
                raise HTTPException(400, _tr('没有这个参数：{k}', k=k))
            db.set_setting(c, k, str(v), _tr(K.PARAMS[k][2])[:190])
    return {'ok': True, 'msg': _tr('已保存')}


@router.post('/api/out/ai/{entity}/{rid}')
def ai(entity: str, rid: int, user=Depends(R_ORDER)):
    if entity not in ai_out.KINDS and entity != 'mrp_suggestion':
        raise HTTPException(404, _tr('没有这个分析'))
    with db.engine.connect() as c:
        if entity == 'mrp_suggestion':
            return {'text': ai_out.demand_explain(c, rid)}
        row = db.get(c, entity, rid)
        if not row:
            raise HTTPException(404, _tr('记录不存在'))
        return {'text': ai_out.analyze(c, entity, row)}
