"""仓储覆盖的演示数据（只在演示库、只补一次）：原材料库补收货 / 拣货 / 发货 / 待检区与库位、品牌、赋码、仓储策略、补货规则；
其他入库（有库位 / 没库位 → 上架任务）、其他出库 → 波次 → 拣货 → 发货作业、报废（金额定档待审批）、两步调拨（在途）、调拨申请、移库、调整、
生产入库（待检 → 检验合格自动转良品）、批次冻结、盘点（方案 → 盘点单 → 复盘 → 审核 → 盘盈盘亏）、循环盘点计划、收货作业、新仓库启用 + 初始库存单、
机器人 / 点位 / 区域 / 搬运任务（内置模拟 RCS）、报表快照。名字都是虚构的。"""
from datetime import timedelta

from .. import crud, db
from ..i18n import _tr
from ..schema import TABLES
from . import common as K, presets

U = {'username': 'admin', 'name': _tr('系统管理员'), 'role': 'admin', 'role_list': ['admin']}


def _act(c, ent, rid, name, body=None):
    return crud.run_action(c, ent, db.get(c, ent, rid), name, body or {}, U) or {}


def _ins(c, ent, row):
    return db.insert(c, ent, row)


def _step(c, name, fn):
    try:
        with c.begin_nested():
            fn()
    except Exception:   # noqa: BLE001 —— 演示数据某一步失败不影响别的
        K.log.exception('wm demo step %s', name)


def _doc(c, ent, head, lines):
    rid = _ins(c, ent, head)
    for i, ln in enumerate(lines):
        _ins(c, ent + '_line', {'doc': rid, 'seq': (i + 1) * 10, **ln})
    from .docs import recalc
    recalc(c, ent, rid)
    return rid


def run(c):
    from . import register
    register()          # 种子可能在建应用之前跑：先登记仓储的动作 / 钩子 / 过账检查
    presets.run(c)
    whs = {w['code']: w for w in db.rows(c, 'warehouse')}
    mats = {m['code']: m for m in db.rows(c, 'material')}
    if 'W-RAW' not in whs or 'CM-PIG' not in mats:
        return
    raw, aux, fg, line = whs['W-RAW'], whs.get('W-AUX'), whs.get('W-FG'), whs.get('W-LINE')
    today = K.today()
    from . import master, reports
    for w in whs.values():
        db.update(c, 'warehouse', w['id'], {'wm_enable': 'on', 'wm_init': 'done', 'wm_enabled_at': K.now() - timedelta(days=200), 'wm_enabled_by': _tr('系统管理员'),
                                            'wm_init_at': K.now() - timedelta(days=199), 'wm_init_by': _tr('系统管理员')}, raw=True)
    master.classify_backlog(c)
    # ── 原材料库：收货 / 拣货 / 发货 / 待检区 ──
    areas = {}
    for code, name, typ, locs in (('SA-RAW-RCV', '原材料收货区', 'receive', ['RAW-RC-01']), ('SA-RAW-PICK', '原材料拣货区', 'pick', ['RAW-PK-01', 'RAW-PK-02', 'RAW-PK-03']),
                                  ('SA-RAW-SHIP', '原材料发货区', 'ship', ['RAW-SH-01']), ('SA-RAW-QC', '原材料待检区', 'qc', ['RAW-QC-01'])):
        a = db.get(c, 'storage_area', code=code)
        aid = a['id'] if a else _ins(c, 'storage_area', {'code': code, 'name': _tr(name), 'warehouse': raw['id'], 'atype': typ, 'mix_lot': True, 'restrict_out': False,
                                                         'wm_code_rule': 'RAW-{row:02}', 'wm_pick_prio': 1 if typ == 'pick' else 5})
        areas[typ] = aid
        for i, lc in enumerate(locs):
            if not db.get(c, 'location', code=lc):
                _ins(c, 'location', {'code': lc, 'name': lc, 'warehouse': raw['id'], 'area': aid, 'capacity': 100 if typ == 'pick' else 500, 'pick_seq': i + 1,
                                     'mix_lot': True})
    L = {l['code']: l['id'] for l in db.rows(c, 'location')}
    pig, steel, carb = mats['CM-PIG'], mats['CM-STEEL'], mats.get('CM-CARB')
    fgm = mats.get('SGH-450')
    for m, life in ((pig, 720), (steel, 720), (carb, 365)):
        if m:
            db.update(c, 'material', m['id'], {'shelf_days': life, 'lot_ctrl': True, 'box_qty': 5}, raw=True)

    def brands():
        b1 = _ins(c, 'wm_brand', {'code': 'BR-HT', 'name': _tr('恒拓'), 'owner': _tr('恒拓冶金（虚构）'), 'source': 'manual', 'enabled': True})
        _ins(c, 'wm_brand', {'code': 'BR-RF', 'name': _tr('锐峰'), 'owner': _tr('锐峰材料（虚构）'), 'source': 'plm', 'enabled': True})
        _ins(c, 'wm_brand', {'code': 'BR-HY', 'name': _tr('华岳'), 'source': 'manual', 'enabled': False})
        for m in (pig, steel):
            db.update(c, 'material', m['id'], {'wm_brand': b1}, raw=True)
        master.brand_stats(c)
    _step(c, 'brands', brands)

    def policies():
        org = raw.get('inv_org') or (db.rows(c, 'plant', limit=1) or [{}])[0].get('id')
        if not org:
            return
        _ins(c, 'wm_mat_policy', {'material': pig['id'], 'inv_org': org, 'origin': 'domestic', 'issue_rule': 'fifo', 'lot_level': 'must', 'over_pct': 2, 'allow_neg': False,
                                  'count_freeze': 'location', 'count_cycle': 'monthly', 'warn_days': 30, 'enabled': True, 'eff_date': today})
        _ins(c, 'wm_mat_policy', {'material': carb['id'], 'inv_org': org, 'origin': 'import', 'imported': True, 'lead_min': 30, 'lead_max': 45, 'issue_rule': 'fefo',
                                  'lot_level': 'must', 'allow_neg': False, 'count_freeze': 'warehouse', 'count_cycle': 'quarterly', 'warn_days': 60, 'enabled': True,
                                  'eff_date': today})
        if fgm:
            _ins(c, 'wm_mat_policy', {'material': fgm['id'], 'inv_org': org, 'origin': 'local', 'issue_rule': 'fixed', 'lot_level': 'fixed', 'allow_neg': True,
                                      'count_cycle': 'monthly', 'enabled': True, 'eff_date': today})
    _step(c, 'policies', policies)
    # ── 其他入库：带库位的直接入库；不带库位的生成上架任务 ──
    st = {}

    def misc_in():
        r1 = _doc(c, 'wm_misc_in', {'doc_type': 'other', 'doc_date': today - timedelta(days=40), 'warehouse': raw['id'], 'reason': _tr('样件退回补库'), 'src_code': 'TMP-0901'},
                  [{'material': pig['id'], 'qty': 30, 'location': L['W-RAW-01'], 'lot': 'PIG-2609-A', 'mfg_date': today - timedelta(days=45), 'unit_cost': 3250},
                   {'material': pig['id'], 'qty': 20, 'location': L['RAW-PK-01'], 'lot': 'PIG-2610-B', 'mfg_date': today - timedelta(days=20), 'unit_cost': 3300},
                   {'material': steel['id'], 'qty': 40, 'location': L['W-RAW-02'], 'lot': 'ST-2610-01', 'mfg_date': today - timedelta(days=30), 'unit_cost': 2580},
                   {'material': carb['id'], 'qty': 6, 'location': L['RAW-PK-02'], 'lot': 'CB-2603-01', 'mfg_date': today - timedelta(days=350), 'unit_cost': 4400}])
        _act(c, 'wm_misc_in', r1, 'submit')
        _act(c, 'wm_misc_in', r1, 'post')
        r2 = _doc(c, 'wm_misc_in', {'doc_type': 'sample', 'doc_date': today, 'warehouse': raw['id'], 'reason': _tr('供应商赠送样品'), 'owner_type': 'consign', 'owner': 'SUP-DEMO'},
                  [{'material': steel['id'], 'qty': 12, 'lot': 'ST-2611-09', 'unit_cost': 2600}])
        _act(c, 'wm_misc_in', r2, 'submit')
        _act(c, 'wm_misc_in', r2, 'post')
        st['in2'] = r2
        st['in3'] = _doc(c, 'wm_misc_in', {'doc_type': 'borrow_back', 'doc_date': today, 'warehouse': raw['id'], 'reason': _tr('借出工装归还')},
                         [{'material': pig['id'], 'qty': 2}])
    _step(c, 'misc_in', misc_in)

    def misc_in_unlocated():          # 没指定库位的入库 → 上架任务（后面下发给 AGV 搬运）
        if st.get('in3'):
            _act(c, 'wm_misc_in', st['in3'], 'submit')
            _act(c, 'wm_misc_in', st['in3'], 'post')
    _step(c, 'misc_in_unlocated', misc_in_unlocated)

    def putaway():
        pt = TABLES['wm_putaway']
        tk = db.rows(c, 'wm_putaway', pt.c.warehouse == raw['id'], pt.c.task_status == 'todo', limit=1)
        if tk:
            _act(c, 'wm_putaway', tk[0]['id'], 'dispatch', {'worker': _tr('仓管员甲')})
    _step(c, 'putaway', putaway)

    def misc_out():
        r = _doc(c, 'wm_misc_out', {'doc_type': 'use', 'doc_date': today, 'warehouse': raw['id'], 'purpose': _tr('试制领用'), 'receiver': _tr('工艺员乙')},
                 [{'material': pig['id'], 'qty': 8}, {'material': steel['id'], 'qty': 5}])
        _act(c, 'wm_misc_out', r, 'submit')
        st['out'] = r
        r2 = _doc(c, 'wm_misc_out', {'doc_type': 'use', 'doc_date': today - timedelta(days=3), 'warehouse': raw['id'], 'purpose': _tr('理化试验取样'), 'receiver': _tr('检验员丙')},
                  [{'material': pig['id'], 'qty': 1, 'lot': 'PIG-2609-A', 'location': L['W-RAW-01']}])
        _act(c, 'wm_misc_out', r2, 'submit')
        _act(c, 'wm_misc_out', r2, 'post')
        ro = db.rows(c, 'repair_order', limit=1)
        r3 = _doc(c, 'wm_misc_out', {'doc_type': 'spare', 'doc_date': today, 'warehouse': raw['id'], 'purpose': _tr('设备维修领用'), 'repair_order': ro[0]['id'] if ro else None,
                                     'equipment': ro[0]['equipment'] if ro else None}, [{'material': steel['id'], 'qty': 1}])
        _act(c, 'wm_misc_out', r3, 'submit')
    _step(c, 'misc_out', misc_out)

    def wave():
        if not st.get('out'):
            return
        wid = _ins(c, 'wm_wave', {'rule': 'manual', 'warehouse': raw['id'], 'cutoff': K.now() + timedelta(hours=6), 'carrier': _tr('顺达物流（虚构）')})
        _act(c, 'wm_wave', wid, 'add_docs', {'entity': 'wm_misc_out', 'codes': K.code_of(c, 'wm_misc_out', st['out'])})
        _act(c, 'wm_wave', wid, 'release')
        pt = TABLES['wm_pick']
        ps = db.rows(c, 'wm_pick', pt.c.wave == wid)
        for p in ps:
            _act(c, 'wm_pick', p['id'], 'confirm', {})
        stt = TABLES['wm_ship_task']
        sh = db.rows(c, 'wm_ship_task', stt.c.wave == wid, limit=1)
        if sh:
            _act(c, 'wm_ship_task', sh[0]['id'], 'check', {'result': 'pass'})
        w2 = _ins(c, 'wm_wave', {'rule': 'customer', 'warehouse': raw['id']})
        st['w2'] = w2
    _step(c, 'wave', wave)

    def scrap():
        org_units = db.rows(c, 'org_unit', limit=1)
        r = _doc(c, 'wm_scrap', {'doc_date': today, 'warehouse': raw['id'], 'applicant': _tr('仓管员甲'), 'reason': 'expired', 'resp_dept': org_units[0]['id'] if org_units else None,
                                 'cost_account': '6602.03', 'recoverable': False},
                 [{'material': carb['id'], 'qty': 1, 'lot': 'CB-2603-01', 'location': L['RAW-PK-02'], 'state': 'good', 'dispose': _tr('受潮结块')}])
        _act(c, 'wm_scrap', r, 'submit')
    _step(c, 'scrap', scrap)

    def transfer():
        if not line:
            return
        r = _doc(c, 'wm_transfer', {'doc_type': 'two', 'doc_date': today - timedelta(days=5), 'from_wh': raw['id'], 'to_wh': line['id'], 'carrier': _tr('厂内转运队'),
                                    'eta': today - timedelta(days=2)},
                 [{'material': steel['id'], 'qty': 10, 'lot': 'ST-2610-01', 'from_loc': L['W-RAW-02']}])
        _act(c, 'wm_transfer', r, 'submit')
        _act(c, 'wm_transfer', r, 'out')
        tt = TABLES['wm_transit']
        for x in db.rows(c, 'wm_transit', tt.c.transfer == r):
            db.update(c, 'wm_transit', x['id'], {'out_date': today - timedelta(days=5)}, raw=True)
        db.update(c, 'wm_transfer', r, {'out_date': today - timedelta(days=5)}, raw=True)
        r2 = _doc(c, 'wm_transfer', {'doc_type': 'one', 'doc_date': today, 'from_wh': raw['id'], 'to_wh': line['id']},
                  [{'material': pig['id'], 'qty': 3, 'lot': 'PIG-2610-B', 'from_loc': L['RAW-PK-01']}])
        _act(c, 'wm_transfer', r2, 'submit')
        _act(c, 'wm_transfer', r2, 'out')
        q = _doc(c, 'wm_transfer_req', {'doc_type': 'urgent', 'doc_date': today, 'from_wh': raw['id'], 'to_wh': line['id'], 'need_date': today + timedelta(days=1),
                                        'priority': 'high', 'reason': _tr('机加线边缺料')}, [{'material': pig['id'], 'qty': 6}])
        _act(c, 'wm_transfer_req', q, 'submit')
        _act(c, 'wm_transfer_req', q, 'approve')
        from .. import docflow
        if 'WM-TFR' in docflow.RULES:
            docflow.push(c, 'WM-TFR', q, lines=[{'id': K.lines(c, 'wm_transfer_req_line', 'doc', q)[0]['id'], 'qty': 4}], user=U)
            from .docs import recalc
            recalc(c, 'wm_transfer_req', q)
    _step(c, 'transfer', transfer)

    def move_adjust():
        m = _doc(c, 'wm_move', {'doc_type': 'urgent', 'doc_date': today, 'warehouse': raw['id'], 'reason': _tr('拣货位腾位')},
                 [{'material': steel['id'], 'qty': 5, 'lot': 'ST-2610-01', 'from_loc': L['W-RAW-02'], 'to_loc': L['RAW-PK-03']}])
        _act(c, 'wm_move', m, 'submit')
        _act(c, 'wm_move', m, 'post')
        a = _doc(c, 'wm_adjust', {'doc_type': 'qty', 'doc_date': today, 'warehouse': raw['id'], 'reason': _tr('称重复核纠正'), 'evidence': 'CZ-2611-03'},
                 [{'material': pig['id'], 'location': L['W-RAW-01'], 'lot': 'PIG-2609-A', 'qty_after': 28.5}])
        _act(c, 'wm_adjust', a, 'submit')
        t = _doc(c, 'wm_attr_change', {'doc_type': 'lot', 'doc_date': today, 'warehouse': raw['id'], 'reason': _tr('供应商批号录入错误，按质保书更正'),
                                        'evidence': 'ZB-2611-07'},
                 [{'material': steel['id'], 'location': L['W-RAW-02'], 'old_lot': 'ST-2610-01', 'new_lot': 'ST-2610-01A', 'qty': 2}])
        _act(c, 'wm_attr_change', t, 'submit')
    _step(c, 'move_adjust', move_adjust)

    def assembly():
        bt = TABLES['bom']
        b = db.rows(c, 'bom', bt.c.product.isnot(None), limit=1)
        if not b:
            return
        a = _ins(c, 'wm_assembly', {'doc_type': 'kit', 'direction': 'assemble', 'doc_date': today, 'warehouse': raw['id'], 'product': b[0]['product'],
                                    'product_qty': 2, 'fee': 30, 'remark': _tr('样件套装')})
        _act(c, 'wm_assembly', a, 'from_bom')
    _step(c, 'assembly', assembly)

    def prod_in():
        wo = db.rows(c, 'work_order', limit=1)
        if not wo or not fg:
            return
        r = _doc(c, 'wm_prod_in', {'doc_type': 'normal', 'doc_date': today, 'warehouse': fg['id'], 'work_order': wo[0]['id'], 'urgent': True},
                 [{'material': wo[0]['product'], 'qty': 20, 'qty_scrap': 1}])
        _act(c, 'wm_prod_in', r, 'submit')
        _act(c, 'wm_prod_in', r, 'post')
        ln = K.lines(c, 'wm_prod_in_line', 'doc', r)[0]
        if ln.get('insp_record'):
            db.update(c, 'insp_record', ln['insp_record'], {'result': 'OK', 'qty_ng': 0})
            master.qms_release(c, db.get(c, 'insp_record', ln['insp_record']), U)
        r2 = _doc(c, 'wm_prod_in', {'doc_type': 'rework', 'doc_date': today, 'warehouse': fg['id'], 'work_order': wo[0]['id']}, [{'material': wo[0]['product'], 'qty': 5}])
        _act(c, 'wm_prod_in', r2, 'submit')
        _act(c, 'wm_prod_in', r2, 'post')
    _step(c, 'prod_in', prod_in)

    def freeze():
        f = _ins(c, 'wm_freeze', {'doc_date': today, 'frz_type': 'quality', 'warehouse': raw['id'], 'scope_type': 'lot', 'material': steel['id'], 'lot': 'ST-2611-09',
                                  'reason': _tr('供应商质量通报：成分待复验'), 'auto_release': today + timedelta(days=7)})
        _act(c, 'wm_freeze', f, 'activate')
        conv = _doc(c, 'wm_status_conv', {'doc_type': 'to_ng', 'doc_date': today, 'warehouse': raw['id'], 'from_state': 'good', 'to_state': 'ng', 'reason': _tr('外观锈蚀'),
                                          'source': 'manual'}, [{'material': pig['id'], 'qty': 2, 'lot': 'PIG-2610-B', 'location': L['RAW-PK-01']}])
        _act(c, 'wm_status_conv', conv, 'submit')
    _step(c, 'freeze', freeze)

    def serials():                  # 序列号管理的备件：入库登记序列号台账
        org = raw.get('inv_org')
        if org:
            db.update(c, 'plant', org, {'wm_sn_on': True}, raw=True)
        m = db.get(c, 'material', code='SP-ENC-01')
        mid = m['id'] if m else _ins(c, 'material', {'code': 'SP-ENC-01', 'name': _tr('伺服编码器（序列号管理）'), 'unit': _tr('件'), 'mtype': 'consumable', 'price': 1800,
                                                     'sn_ctrl': True})
        r = _doc(c, 'wm_misc_in', {'doc_type': 'other', 'doc_date': today, 'warehouse': raw['id'], 'reason': _tr('备件入库（带序列号）')},
                 [{'material': mid, 'qty': 3, 'location': L['W-RAW-03'] if 'W-RAW-03' in L else L['RAW-PK-03'], 'sns': chr(10).join(('ENC-24110001', 'ENC-24110002', 'ENC-24110003')), 'unit_cost': 1800}])
        _act(c, 'wm_misc_in', r, 'submit')
        _act(c, 'wm_misc_in', r, 'post')
    _step(c, 'serials', serials)

    def counting():
        p = _ins(c, 'wm_count_plan', {'name': _tr('原材料库月度盘点'), 'method': 'full', 'warehouse': raw['id'], 'freq': 'monthly', 'start': today - timedelta(days=1),
                                      'freeze': 'location', 'recount_pct': 5, 'target_pct': 98})
        _act(c, 'wm_count_plan', p, 'submit')
        res = _act(c, 'wm_count_plan', p, 'generate')
        ct = TABLES['wm_count']
        cnt = db.rows(c, 'wm_count', ct.c.plan == p, limit=1)
        if not cnt:
            return
        cid = cnt[0]['id']
        _act(c, 'wm_count', cid, 'start')
        cl = TABLES['wm_count_line']
        for i, ln in enumerate(K.lines(c, 'wm_count_line', 'doc', cid)):
            q = float(ln['book_snap'] or 0)
            if i == 0:
                q += max(2.0, round(q * 0.1))         # 超差异阈值 → 复盘
            elif i == 1:
                q -= 1
            c.execute(cl.update().where(cl.c.id == ln['id']).values(count_qty=q, counter=_tr('盘点组 A'), reason='miscount' if i < 2 else None))
        _act(c, 'wm_count', cid, 'finish')
        rc = db.rows(c, 'wm_recount', TABLES['wm_recount'].c.count == cid, limit=1)
        if rc:
            rl = TABLES['wm_recount_line']
            for x in K.lines(c, 'wm_recount_line', 'doc', rc[0]['id']):
                c.execute(rl.update().where(rl.c.id == x['id']).values(qty=x['first_qty'], reason='miscount'))
            _act(c, 'wm_recount', rc[0]['id'], 'submit')
        h = db.get(c, 'wm_count', cid)
        if h['progress'] == 'entered':
            _act(c, 'wm_count', cid, 'approve')
            at = TABLES['wm_count_adj']
            for a in db.rows(c, 'wm_count_adj', at.c.count == cid):
                _act(c, 'wm_count_adj', a['id'], 'submit')
                if a['doc_type'] == 'gain':
                    _act(c, 'wm_count_adj', a['id'], 'approve')
                    _act(c, 'wm_count_adj', a['id'], 'post')
        cy = _ins(c, 'wm_cycle_plan', {'name': _tr('A 类物料循环盘点'), 'year': today.year, 'warehouse': raw['id'], 'abc': 'A', 'freq': 'monthly', 'blind': True})
        _act(c, 'wm_cycle_plan', cy, 'submit')
        cy2 = _ins(c, 'wm_cycle_plan', {'name': _tr('C 类物料循环盘点'), 'year': today.year, 'warehouse': aux['id'] if aux else raw['id'], 'abc': 'C', 'freq': 'quarterly'})
        _act(c, 'wm_cycle_plan', cy2, 'submit')
        _act(c, 'wm_cycle_plan', cy2, 'schedule', {'start': (today - timedelta(days=10)).isoformat()})
    _step(c, 'counting', counting)

    def receiving():
        po = db.rows(c, 'purchase_order', TABLES['purchase_order'].c.status.in_(('approved', 'sent', 'partial')), limit=1)
        if not po:
            return
        pls = K.lines(c, 'po_line', 'purchase_order', po[0]['id'])
        if not pls:
            return
        rid = _ins(c, 'purchase_receipt', {'supplier': po[0]['supplier'], 'purchase_order': po[0]['id'], 'receive_date': today, 'warehouse': raw['id'],
                                           'delivery_note': 'ASN-2611-27', 'status': 'draft'})
        for pl in pls[:2]:
            _ins(c, 'receipt_line', {'purchase_receipt': rid, 'po_line': pl['id'], 'material': pl['material'], 'qty': min(float(pl['qty'] or 0), 10) or 1,
                                     'price': pl.get('price'), 'tax_rate': pl.get('tax_rate'), 'status': 'pending'})
        from . import tasks
        tasks.gen_rcv(c, 'purchase_receipt', rid, U)
        rt = TABLES['wm_rcv_task']
        tk = db.rows(c, 'wm_rcv_task', rt.c.src_id == rid, rt.c.src_entity == 'purchase_receipt', limit=1)
        if tk:
            _act(c, 'wm_rcv_task', tk[0]['id'], 'scan', {'qty': max(1, float(tk[0]['qty_notice']) - 1), 'lot': 'PIG-2611-R1'})
    _step(c, 'receiving', receiving)

    def replen():
        _ins(c, 'wm_replen_rule', {'warehouse': raw['id'], 'material': pig['id'], 'pick_area': areas.get('pick'), 'pick_loc': L['RAW-PK-01'], 'min_qty': 30, 'max_qty': 60,
                                   'box_qty': 5, 'rounding': 'box', 'store_area': db.get(c, 'location', L['W-RAW-01']).get('area'), 'enabled': True})
        from . import tasks
        tasks.gen_replen(c)
    _step(c, 'replen', replen)

    def new_wh():
        org = raw.get('inv_org')
        wid = _ins(c, 'warehouse', {'code': 'W-SPARE', 'name': _tr('新建备件库'), 'wtype': 'aux', 'inv_org': org, 'loc_mgmt': True, 'allow_neg': False, 'wm_enable': 'off',
                                    'wm_init': 'none'})
        _act(c, 'warehouse', wid, 'wm_enable')
        _ins(c, 'location', {'code': 'SP-01', 'name': 'SP-01', 'warehouse': wid, 'capacity': 50})
        L2 = db.get(c, 'location', code='SP-01')['id']
        _doc(c, 'wm_init', {'doc_date': today, 'warehouse': wid, 'inv_org': org},
             [{'material': steel['id'], 'qty': 15, 'location': L2, 'owner_type': 'own', 'state': 'good', 'lot': 'ST-INIT-01', 'unit_cost': 2500},
              {'material': carb['id'], 'qty': 2, 'location': L2, 'owner_type': 'customer', 'owner_code': 'CUS-DEMO', 'owner_name': _tr('客户寄存（虚构）'), 'state': 'good',
               'lot': 'CB-INIT-01', 'expiry': today + timedelta(days=20)}])
        master.init_stats(c, wid)
        _ins(c, 'warehouse', {'code': 'W-RET', 'name': _tr('退货暂存库（待启用）'), 'wtype': 'aux', 'inv_org': org, 'loc_mgmt': False, 'allow_neg': False,
                              'wm_enable': 'off', 'wm_init': 'none'})
    _step(c, 'new_wh', new_wh)


    def devices():
        for i, (code, model, bat, stt) in enumerate((('AGV-01', _tr('潜伏顶升 AGV'), 86, 'idle'), ('AGV-02', _tr('潜伏顶升 AGV'), 15, 'charging'),
                                                     ('STK-01', _tr('堆垛机'), 100, 'idle'))):
            _ins(c, 'wm_robot', {'code': code, 'model': model, 'group': 'G1', 'warehouse': raw['id'], 'run_state': stt, 'battery': bat, 'network': 'online', 'ctrl_mode': 'auto',
                                 'x': 10 + i * 5, 'y': 3, 'ip': f'10.10.1.{21 + i}', 'synced_at': K.now()})
        for lc, pt in (('W-RAW-01', 'P-1001'), ('W-RAW-02', 'P-1002'), ('RAW-PK-01', 'P-2001'), ('RAW-PK-02', 'P-2002'), ('RAW-SH-01', 'P-3001')):
            _ins(c, 'wm_point_map', {'warehouse': raw['id'], 'pos_type': 'location', 'location': L[lc], 'rcs_type': 'bin', 'rcs_code': pt, 'map_no': 'MAP-RAW',
                                     'carriers': 'pallet,rack', 'models': _tr('潜伏顶升 AGV'), 'status': 'on'})
        _ins(c, 'wm_point_map', {'warehouse': raw['id'], 'pos_type': 'port', 'port': 'DOCK-1', 'rcs_type': 'site', 'rcs_code': 'S-01', 'map_no': 'MAP-RAW', 'status': 'on'})
        _ins(c, 'wm_zone_ctrl', {'code': 'Z-RAW-A', 'name': _tr('原材料 A 区调度区'), 'warehouse': raw['id'], 'map_no': 'MAP-RAW', 'cover': 'W-RAW-01~03', 'ctrl_status': 'normal'})
        z2 = _ins(c, 'wm_zone_ctrl', {'code': 'Z-RAW-P', 'name': _tr('拣货区调度区'), 'warehouse': raw['id'], 'map_no': 'MAP-RAW', 'cover': 'RAW-PK-01~03', 'ctrl_status': 'normal'})
        _act(c, 'wm_zone_ctrl', z2, 'lock', {'reason': _tr('盘点期间封锁'), 'src_code': 'PD-DEMO'})
        pt = TABLES['wm_putaway']
        held = {r['lot'] for r in db.rows(c, 'lot_hold', status='hold')}
        tk = [x for x in db.rows(c, 'wm_putaway', pt.c.warehouse == raw['id'], pt.c.task_status.in_(('todo', 'doing'))) if x.get('lot') not in held][:1]
        if tk:
            _act(c, 'wm_putaway', tk[0]['id'], 'to_carry')
        _ins(c, 'wm_dev_alarm', {'atype': 'robot', 'robot': 'AGV-02', 'fault_code': 'BAT-LOW', 'fault_msg': _tr('电量低于 20%，已返回充电'), 'occurred_at': K.now() - timedelta(hours=1)})
        for b in db.rows(c, 'box', limit=3):
            db.update(c, 'box', b['id'], {'wm_rcs_type': 'pallet', 'wm_warehouse': raw['id'], 'wm_pos': 'W-RAW-01', 'wm_point': 'P-1001', 'wm_status': 'idle'}, raw=True)
    _step(c, 'devices', devices)

    def codes():
        master.gen_material_codes(c, {'limit': 8}, U)
        master.gen_lot_codes(c, {'limit': 6}, U)
        b = db.rows(c, 'wm_barcode', limit=1)
        if b:
            db.update(c, 'wm_barcode', b[0]['id'], {'active': False}, raw=True)
    _step(c, 'codes', codes)
    _step(c, 'reports', lambda: (reports.refresh_all(c), master.area_stats(c), master.org_stats(c), master.rd_stats(c)))
