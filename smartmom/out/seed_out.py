"""委外管理覆盖的演示数据（只在演示库、只补一次）：委外供应商、可委外物料资格、价目表（含阶梯价）、
发料委外（毛坯发给机加协作厂、回成品：用料清单 → 发料 → 进度 → 回货检验入库 → 倒冲 → 损耗超耗 → 扣款单 → 不良处置），
工序委外（热处理：发出 → 回货入库 → 结算单）、逾期的委外单（齐套不足、催货预警）、订单变更、供应商库存对账。"""
from datetime import datetime, time, timedelta

from .. import crud, db
from ..db import clock
from ..i18n import _tr
from . import common as K, docs, ledger, track

U = {'username': 'admin', 'name': _tr('系统管理员'), 'role': 'admin', 'role_list': ['admin']}
U2 = {'username': 'planner', 'name': _tr('计划员'), 'role': 'planner', 'role_list': ['planner']}


def _mk(c, ent, data):
    rid = db.insert(c, ent, data)
    for fn in docs.ON_SAVE.get(ent, ()):
        fn(c, rid, U, 'create')
    return rid


def _act(c, ent, rid, name, body=None, user=None):
    return crud.ACTIONS[(ent, name)](c, db.get(c, ent, rid), body or {}, user or U)


def _sup(c, code, name, cat='outsource'):
    s = db.get(c, 'supplier', code=code) or next((x for x in db.rows(c, 'supplier') if x['name'] == name), None)
    if s:
        return s
    sid = db.insert(c, 'supplier', {'code': code, 'name': name, 'category': cat, 'terms_days': 60})
    return db.get(c, 'supplier', sid)


def run(c):
    mats = {m['code']: m for m in db.rows(c, 'material')}
    if 'SGH-450' not in mats or 'SGH-450-B' not in mats:
        return
    procs = {p['code']: p for p in db.rows(c, 'process')}
    today = K.today()
    ht = _sup(c, 'S101', _tr('某热处理厂'))
    mc = _sup(c, 'S102', _tr('某精密机加工厂'))
    _sup(c, 'S103', _tr('某表面处理厂'))
    for o in db.rows(c, 'outsource_order'):
        if o['supplier'] == ht['name'] and not o['supplier_id']:
            db.update(c, 'outsource_order', o['id'], {'supplier_id': ht['id']}, raw=True)
    fg, semi = mats['SGH-450'], mats['SGH-450-B']
    cnc, anneal = procs.get('P60'), procs.get('P55')
    # 可委外物料资格
    q1 = _mk(c, 'os_qualify', {'allowed': True, 'material': fg['id'], 'process': (cnc or {}).get('id'), 'default_supplier': mc['id'], 'eff_from': today - timedelta(days=200),
                               'eff_to': today + timedelta(days=165), 'fa_pass': True, 'fa_report': 'FAI-2605-031', 'fa_date': today - timedelta(days=200), 'fa_by': _tr('质量部'),
                               'std_loss_pct': 1.0, 'lead_days': 7, 'min_qty': 100})
    db.insert(c, 'os_qualify_sup', {'qualify': q1, 'supplier': mc['id'], 'is_default': True, 'status': 'approved', 'eff_from': today - timedelta(days=200),
                                    'eff_to': today + timedelta(days=165), 'price': 18.5, 'fa_pass': True, 'daily_cap': 120, 'lead_days': 7}, raw=True)
    db.update(c, 'os_qualify', q1, {'status': 'approved'}, raw=True)
    q2 = _mk(c, 'os_qualify', {'allowed': True, 'material': semi['id'], 'process': (anneal or {}).get('id'), 'default_supplier': ht['id'], 'eff_from': today - timedelta(days=340),
                               'eff_to': today + timedelta(days=20), 'fa_pass': True, 'fa_report': 'FAI-2512-007', 'std_loss_pct': 0.5, 'lead_days': 3})
    db.insert(c, 'os_qualify_sup', {'qualify': q2, 'supplier': ht['id'], 'is_default': True, 'status': 'approved', 'eff_from': today - timedelta(days=340),
                                    'eff_to': today + timedelta(days=20), 'price': 6.5, 'fa_pass': True, 'daily_cap': 400, 'lead_days': 3}, raw=True)
    db.update(c, 'os_qualify', q2, {'status': 'approved'}, raw=True)
    track.qualify_calc(c, q1)
    track.qualify_calc(c, q2)
    # 价目表：机加阶梯价；热处理有上一版
    p1 = _mk(c, 'os_price', {'supplier': mc['id'], 'material': fg['id'], 'process': (cnc or {}).get('id'), 'pricing': 'tier', 'base_price': 18.5, 'tax_rate': 13,
                             'eff_from': today - timedelta(days=60), 'eff_to': today + timedelta(days=305), 'contract_no': 'KJ-2026-018', 'unit': _tr('件')})
    for i, (a, b, pr) in enumerate(((0, 500, 18.5), (500, 2000, 17.8), (2000, None, 17.2)), 1):
        db.insert(c, 'os_price_tier', {'price': p1, 'seq': i, 'qty_from': a, 'qty_to': b, 'unit_price': pr, 'tax_rate': 13}, raw=True)
    _act(c, 'os_price', p1, 'activate')
    p0 = _mk(c, 'os_price', {'supplier': ht['id'], 'material': semi['id'], 'process': (anneal or {}).get('id'), 'base_price': 6.2, 'tax_rate': 13,
                             'eff_from': today - timedelta(days=400), 'unit': _tr('件')})
    _act(c, 'os_price', p0, 'activate')
    p2 = _mk(c, 'os_price', {'supplier': ht['id'], 'material': semi['id'], 'process': (anneal or {}).get('id'), 'base_price': 6.5, 'tax_rate': 13,
                             'eff_from': today - timedelta(days=30), 'unit': _tr('件'), 'adj_reason': _tr('天然气价格上调')})
    _act(c, 'os_price', p2, 'activate')
    # 毛坯库存（发料用）
    from ..services.warehouse import move
    blank = db.get(c, 'warehouse', code='W-BLANK') or db.get(c, 'warehouse', wtype='blank')
    if blank:
        move(c, 'in', semi['id'], 700, blank['id'], ref='OS-DEMO', who=_tr('系统'), reason=_tr('演示：委外用毛坯入库'))
    # ① 发料委外：毛坯发给机加厂，回成品
    due = datetime.combine(today + timedelta(days=4), time(17, 0))
    oa = _mk(c, 'outsource_order', {'supplier': mc['name'], 'supplier_id': mc['id'], 'mode': 'issue', 'priority': 'high', 'material': fg['id'], 'process': (cnc or {}).get('id'),
                                    'qty': 300, 'unit_price': 18.5, 'loss_pct': 1, 'lead_days': 7, 'due': due, 'plan_start': today - timedelta(days=5), 'warehouse': (blank or {}).get('id'),
                                    'status': 'draft', 'remark': _tr('壳体机加委外（发毛坯）')})
    _act(c, 'outsource_order', oa, 'make_bom')
    b = docs.bom_of(c, oa)
    for x in K.lines(c, 'os_bom_line', 'bom', b['id']):
        if x['material'] != semi['id']:
            db.update(c, 'os_bom_line', x['id'], {'supply': 'supplier'}, raw=True)        # 抛丸用的钢丸由供应商自备
        else:
            db.update(c, 'os_bom_line', x['id'], {'warehouse': (blank or {}).get('id')}, raw=True)
    docs.recalc_bom(c, b['id'])
    _act(c, 'os_bom', b['id'], 'approve')
    iss = _mk(c, 'os_issue', {'kind': 'issue', 'order': oa, 'warehouse': (blank or {}).get('id'), 'issue_date': today - timedelta(days=5)})
    _act(c, 'os_issue', iss, 'approve')
    _act(c, 'os_issue', iss, 'post')
    pa = track.ensure_progress(c, db.get(c, 'outsource_order', oa))
    db.update(c, 'os_progress', pa, {'act_start': today - timedelta(days=5)}, raw=True)
    ops = K.lines(c, 'os_progress_op', 'progress', pa)
    if ops:
        _act(c, 'os_progress', pa, 'report', {'seq': ops[0]['seq'], 'qty_in': 300, 'qty_out': 210, 'qty_ng': 4})
        if len(ops) > 1:
            _act(c, 'os_progress', pa, 'report', {'seq': ops[1]['seq'], 'qty_in': 206, 'qty_out': 130, 'qty_ng': 3})
    r1 = _mk(c, 'os_receipt', {'order': oa, 'receipt_date': today - timedelta(days=1), 'batch': 'B1', 'warehouse': (db.get(c, 'warehouse', code='W-FG') or {}).get('id')})
    ln = K.lines(c, 'os_receipt_line', 'receipt', r1)[0]
    db.update(c, 'os_receipt_line', ln['id'], {'qty': 120, 'qty_ok': 120, 'qty_ng': 0}, raw=True)
    docs.receipt_totals(c, r1)
    for u in K.lines(c, 'os_receipt_use', 'receipt', r1):
        if u['material'] == semi['id']:
            db.update(c, 'os_receipt_use', u['id'], {'act_qty': 126, 'manual': True, 'remark': _tr('供应商报：装夹报废 4 件、首件调试 2 件')}, raw=True)
    _act(c, 'os_receipt', r1, 'inspect')
    _act(c, 'os_receipt', r1, 'judge', {'result': 'ok', 'qty_ng': 3, 'remark': _tr('3 件孔径超差')})
    _act(c, 'os_receipt', r1, 'post')
    lo = next((x for x in K.by_order(c, 'os_loss', oa) if x['component'] == semi['id']), None)
    if lo and (lo['over_qty'] or 0) > 0:
        d = _act(c, 'os_loss', lo['id'], 'deduct', {'resp': 'supplier'})
        _act(c, 'os_deduct', d['id'], 'first_ok', {'note': _tr('装夹报废属供应商责任')}, user=U2)
    # ② 工序委外（热处理，已有的委外单）：发出 → 回货 → 结算
    ob = next((o for o in db.rows(c, 'outsource_order') if o['supplier'] == ht['name']), None)
    if ob:
        db.update(c, 'outsource_order', ob['id'], {'mode': 'oper', 'process': ob['process'] or (anneal or {}).get('id'), 'unit_price': None}, raw=True)
        try:
            crud.ACTIONS[('outsource_order', 'send')](c, db.get(c, 'outsource_order', ob['id']), {'qty': 200}, U)
        except Exception:   # noqa: BLE001 —— 演示库没有毛坯库存时跳过
            ob = None
    if ob:
        r2 = _mk(c, 'os_receipt', {'order': ob['id'], 'receipt_date': today, 'batch': 'H1', 'warehouse': (blank or {}).get('id')})
        ln = K.lines(c, 'os_receipt_line', 'receipt', r2)[0]
        db.update(c, 'os_receipt_line', ln['id'], {'qty': 150, 'qty_ok': 150, 'qty_ng': 0}, raw=True)
        docs.receipt_totals(c, r2)
        _act(c, 'os_receipt', r2, 'inspect')
        _act(c, 'os_receipt', r2, 'judge', {'result': 'ok', 'qty_ng': 2, 'remark': _tr('2 件硬度偏低')})
        _act(c, 'os_receipt', r2, 'post')
        for sid in ledger.generate(c, ht['name'], today, U):
            _act(c, 'os_settle', sid, 'send')
            _act(c, 'os_settle', sid, 'supplier_reply', {'result': 'confirmed', 'note': _tr('数量单价无误')})
    # ③ 逾期的发料委外：毛坯不够（齐套不足：数量 = 本方现有毛坯能做的再多 120 件）
    qty_c = int((K.onhand(c, semi['id']) + 60) / 1.01) + 120
    oc = _mk(c, 'outsource_order', {'supplier': mc['name'], 'supplier_id': mc['id'], 'mode': 'issue', 'priority': 'urgent', 'material': mats.get('SGH-520', fg)['id'],
                                    'process': (cnc or {}).get('id'), 'qty': qty_c, 'unit_price': 19.8, 'lead_days': 7, 'due': datetime.combine(today - timedelta(days=2), time(17, 0)),
                                    'plan_start': today - timedelta(days=9), 'status': 'draft', 'remark': _tr('加长壳体机加委外')})
    _act(c, 'outsource_order', oc, 'make_bom')
    bc = docs.bom_of(c, oc)
    for x in K.lines(c, 'os_bom_line', 'bom', bc['id']):
        if x['material'] != semi['id']:
            db.update(c, 'os_bom_line', x['id'], {'supply': 'supplier'}, raw=True)
    docs.recalc_bom(c, bc['id'])
    i2 = _mk(c, 'os_issue', {'kind': 'issue', 'order': oc, 'warehouse': (blank or {}).get('id'), 'issue_date': today - timedelta(days=9)})
    for x in K.lines(c, 'os_issue_line', 'issue', i2):
        db.update(c, 'os_issue_line', x['id'], {'qty': 60}, raw=True)
    docs._issue_totals(c, i2)
    _act(c, 'os_issue', i2, 'approve')
    _act(c, 'os_issue', i2, 'post')
    db.update(c, 'outsource_order', oc, {'status': 'sent', 'sent_at': datetime.combine(today - timedelta(days=9), time(9, 0))}, raw=True)
    pc = track.ensure_progress(c, db.get(c, 'outsource_order', oc))
    db.update(c, 'os_progress', pc, {'act_start': today - timedelta(days=8)}, raw=True)
    ops = K.lines(c, 'os_progress_op', 'progress', pc)
    if ops:
        _act(c, 'os_progress', pc, 'report', {'seq': ops[0]['seq'], 'qty_in': 60, 'qty_out': 40, 'qty_ng': 1})
    track.run_kit(c)
    track.refresh_chase(c)
    for ch in K.by_order(c, 'os_chase', oc):
        _act(c, 'os_chase', ch['id'], 'chase', {'method': 'phone'})
        _act(c, 'os_chase', ch['id'], 'reply', {'reply_by': _tr('王经理'), 'reply': _tr('毛坯只到了 60 件，其余等贵司补发；已到的明天交 40 件'),
                                                 'promise_date': (today + timedelta(days=3)).isoformat()})
    # 订单变更（草稿）、供应商库存对账
    _mk(c, 'os_change', {'order': oa, 'new_due': today + timedelta(days=7), 'reason': _tr('客户推迟提货，交期顺延 3 天')})
    for s in db.rows(c, 'os_stock'):
        if (s['balance'] or 0) > 0 and s['supplier'] == mc['name']:
            _act(c, 'os_stock', s['id'], 'recon_start')
            break
