"""客户与销售覆盖的演示数据（只在演示库、只补一次）：销售组织 / 区域 / 渠道 / 团队 / 业务员、订单类型、交货方式、加工费率、信用政策与规则、投诉策略、催收策略；
每个客户的经营档案、收货地址、伙伴功能、信用档案；证照（一张快到期）、黑名单一条、价格策略、物料销售信息；
价格 BOM（按 BOM + 工艺带出并审核）→ 模拟报价 → 询价生成报价；销售合同（生效、按合同下单）；预留库存；订单变更草稿；期初逾期发票 → 催收；客诉按策略定时限。"""
import logging
from datetime import timedelta

from .. import crud, db
from ..i18n import _tr
from ..schema import TABLES
from . import common as K, credit, crm, orders, quote, service

log = logging.getLogger('mes.sd')
U = {'username': 'admin', 'name': _tr('系统管理员'), 'role': 'admin', 'role_list': ['admin']}


def _act(c, ent, rid, name, body=None):
    return crud.ACTIONS[(ent, name)](c, db.get(c, ent, rid), body or {}, U)


def _ins(c, ent, data):
    rid = db.insert(c, ent, data)
    crm_hooks = crm.ON_SAVE.get(ent, ())
    for fn in crm_hooks:
        fn(c, rid, U, 'create')
    return rid


def run(c):
    custs = db.rows(c, 'customer', order=TABLES['customer'].c.id)
    mats = {m['code']: m for m in db.rows(c, 'material')}
    if not custs or 'SGH-450' not in mats:
        return
    from ..erp import core
    org = _ins(c, 'sd_org', {'code': 'SO01', 'name': _tr('本部销售'), 'manager': _tr('王经理')})
    reg = {k: _ins(c, 'sd_region', {'code': k, 'name': n, 'manager': m, 'target': t}) for k, n, m, t in (
        ('R-EC', _tr('华东区'), _tr('周明'), 6000000), ('R-NC', _tr('华北区'), _tr('李强'), 4000000), ('R-VN', _tr('越南'), _tr('阮文安'), 2000000))}
    ch = {k: _ins(c, 'sd_channel', {'code': k, 'name': n, 'ctype': t}) for k, n, t in (('CH-OEM', _tr('主机厂配套'), 'oem'), ('CH-AM', _tr('售后市场'), 'aftermarket'),
                                                                                       ('CH-EX', _tr('出口'), 'export'))}
    tm = {k: _ins(c, 'sd_team', {'code': k, 'name': n, 'org': org, 'region': r, 'leader': ld, 'target': t}) for k, n, r, ld, t in (
        ('T-OEM', _tr('主机厂一组'), reg['R-EC'], _tr('周明'), 8000000), ('T-EX', _tr('海外组'), reg['R-VN'], _tr('阮文安'), 2000000))}
    reps = [_ins(c, 'sd_rep', {'code': k, 'name': n, 'team': t, 'region': r, 'quota': q, 'commission_pct': 1.5}) for k, n, t, r, q in (
        ('S001', _tr('张伟'), tm['T-OEM'], reg['R-EC'], 4000000), ('S002', _tr('刘洋'), tm['T-OEM'], reg['R-NC'], 3000000), ('S003', _tr('陈芳'), tm['T-EX'], reg['R-VN'], 2000000))]
    dm = [_ins(c, 'sd_delivery_method', {'code': k, 'name': n, 'incoterm': i, 'carrier': cr, 'lead_days': d, 'charge': ch_}) for k, n, i, cr, d, ch_ in (
        ('DM-TRK', _tr('汽运送货'), 'DAP', _tr('顺丰快运'), 2, 'seller'), ('DM-EXW', _tr('客户自提'), 'EXW', '', 0, 'buyer'), ('DM-SEA', _tr('海运'), 'FOB', _tr('中远海运'), 12, 'buyer'))]
    for k, n, kind, free, res, crc in (('OT-STD', _tr('标准订单'), 'standard', False, False, True), ('OT-SMP', _tr('样品订单'), 'sample', True, False, False),
                                       ('OT-RE', _tr('补发订单'), 'reissue', True, False, False), ('OT-PRJ', _tr('项目订单（确认即预留）'), 'project', False, True, True)):
        _ins(c, 'sd_order_type', {'code': k, 'name': n, 'kind': kind, 'free': free, 'reserve': res, 'credit_check': crc})
    for k, n, kind, g, u, r in (('RT-SHOT', _tr('压铸机台时'), 'equipment', 'SHOT1', 'hour', 420), ('RT-CNC', _tr('加工中心台时'), 'equipment', 'CNC', 'hour', 260),
                                ('RT-FUR', _tr('熔炼'), 'equipment', 'FUR', 'hour', 180), ('RT-TRT', _tr('热处理'), 'post', 'TRT1', 'hour', 150),
                                ('RT-DEB', _tr('去毛刺清理'), 'post', 'DEB1', 'hour', 90), ('RT-LAB', _tr('直接人工'), 'labor', '', 'hour', 65),
                                ('RT-OH', _tr('制造费用分摊'), 'overhead', '', 'piece', 12)):
        _ins(c, 'sd_rate', {'code': k, 'name': n, 'kind': kind, 'group': g or None, 'unit': u, 'rate': r})
    for g, lim, tp, td, lv in (('A', 1000000, 30, 60, 'normal'), ('B', 600000, 20, 60, 'normal'), ('C', 300000, 10, 30, 'normal'), ('D', 100000, 0, 0, 'normal')):
        _ins(c, 'sd_credit_policy', {'grade': g, 'default_limit': lim, 'temp_pct': tp, 'terms_days': td, 'level': lv})
    for k, n, p, cond, th, act in (('CR-01', _tr('订单超额度 → 待批'), 'order', 'over_limit', 0, 'hold'), ('CR-02', _tr('逾期 60 天以上 → 待批'), 'order', 'overdue_days', 60, 'hold'),
                                   ('CR-03', _tr('信用冻结 → 禁止下单'), 'order', 'frozen', None, 'block'), ('CR-04', _tr('信用冻结 → 禁止发货'), 'delivery', 'frozen', None, 'block'),
                                   ('CR-05', _tr('逾期 90 天以上 → 禁止发货'), 'delivery', 'overdue_days', 90, 'block'),
                                   ('CR-06', _tr('报价时超额度提醒'), 'quote', 'over_limit', 0, 'warn')):
        _ins(c, 'sd_credit_rule', {'code': k, 'name': n, 'point': p, 'cond': cond, 'threshold': th, 'act': act})
    for sev, rh, cd, a8 in (('critical', 4, 7, True), ('major', 24, 15, True), ('minor', 48, 30, False)):
        _ins(c, 'sd_complaint_policy', {'severity': sev, 'response_h': rh, 'close_days': cd, 'auto_8d': a8, 'auto_contain': False})
    for k, n, a, b, act in (('DN-1', _tr('逾期 1–30 天：提醒业务员'), 1, 30, 'notify_rep'), ('DN-2', _tr('逾期 31–60 天：催款函'), 31, 60, 'letter'),
                            ('DN-3', _tr('逾期 61–90 天：升级经理'), 61, 90, 'escalate'), ('DN-4', _tr('逾期 90 天以上：冻结信用'), 91, None, 'freeze')):
        _ins(c, 'sd_dunning_rule', {'code': k, 'name': n, 'kind': 'remind', 'day_from': a, 'day_to': b, 'act': act})
    _ins(c, 'sd_dunning_rule', {'code': 'DN-ST', 'name': _tr('每月 25 日对账'), 'kind': 'statement', 'statement_day': 25, 'act': 'notify_finance'})

    # 演示专用客户（逾期发票 / 发货签收补发 / 预留 / 订单变更都放在它上面，不动内置 ERP 演示订单和客户的数据）
    dcu = db.get(c, 'customer', code='C901')
    if not dcu:
        db.insert(c, 'customer', {'code': 'C901', 'name': _tr('海防某汽配有限公司'), 'short_name': _tr('海防汽配'), 'credit_limit': 300000, 'terms_days': 30, 'active': True,
                                  'pay_type': 'net', 'tax_rate': 13, 'currency': 'CNY', 'remark': _tr('演示客户：逾期、签收差异、预留')}, raw=True)
        dcu = db.get(c, 'customer', code='C901')
    custs = custs + [dcu]
    # 客户：经营档案 / 地址 / 伙伴功能 / 信用
    plan = [(reg['R-EC'], ch['CH-OEM'], reps[0], tm['T-OEM']), (reg['R-NC'], ch['CH-OEM'], reps[1], tm['T-OEM']), (reg['R-VN'], ch['CH-EX'], reps[2], tm['T-EX'])]
    for i, cu in enumerate(custs[:7]):
        r, chn, rep, team = plan[i % len(plan)]
        db.insert(c, 'sd_cust_profile', {'customer': cu['id'], 'region': r, 'channel': chn, 'rep': rep, 'team': team, 'org': org, 'stage': 'active'})
        crm.evaluate(c, cu['id'])
        a1 = _ins(c, 'sd_address', {'customer': cu['id'], 'kind': 'ship', 'name': _tr('总装厂收货'), 'contact': _tr('仓库收货组'), 'phone': '0371-6000' + str(1000 + i),
                                    'region': cu.get('address') or '', 'address': (cu.get('address') or '') + _tr(' 3 号门'), 'delivery_method': dm[0], 'lead_days': 2, 'is_default': True})
        _ins(c, 'sd_address', {'customer': cu['id'], 'kind': 'bill', 'name': _tr('财务部'), 'contact': _tr('应付会计'), 'address': cu.get('address') or '', 'is_default': True})
        _ins(c, 'sd_partner_fn', {'customer': cu['id'], 'func': 'ship_to', 'partner': cu['id'], 'address': a1})
        _ins(c, 'sd_credit', {'customer': cu['id'], 'limit_amt': cu.get('credit_limit') or 500000})
    c1 = custs[0]['id']
    if len(custs) > 2:
        _ins(c, 'sd_partner_fn', {'customer': custs[2]['id'], 'func': 'payer', 'partner': custs[2]['id'], 'remark': _tr('海外客户：付款方是自己（演示用）')})
    _ins(c, 'sd_cust_cert', {'customer': c1, 'ctype': 'license', 'cert_no': '91410100MA9XXXX01', 'issuer': _tr('市场监督管理局'), 'valid_from': K.today() - timedelta(days=1800),
                             'valid_to': K.today() + timedelta(days=20)})
    _ins(c, 'sd_cust_cert', {'customer': c1, 'ctype': 'quality', 'cert_no': 'IATF-0412345', 'issuer': 'IATF', 'valid_to': K.today() + timedelta(days=400)})
    _ins(c, 'sd_blacklist', {'name': _tr('某汽配贸易有限公司'), 'tax_no': '91440300MA5YYYY99', 'level': 'block', 'reason': _tr('2025 年货款拖欠 18 个月，已起诉'),
                             'date_from': K.today() - timedelta(days=200)})
    fg = [mats[k] for k in ('SGH-450', 'SGH-520') if k in mats]
    for m in fg:
        _ins(c, 'sd_mat_sales', {'material': m['id'], 'sales_unit': m['unit'] or _tr('件'), 'moq': 20, 'multiple': 10, 'lead_days': 21, 'sstatus': 'active',
                                 'product_line': _tr('转向器壳体'), 'warranty_months': 24})
    _ins(c, 'sd_price_rule', {'code': 'PR-A3', 'name': _tr('A 级客户 97 折'), 'kind': 'discount', 'grade': 'A', 'value': 3, 'priority': 10})
    _ins(c, 'sd_price_rule', {'code': 'PR-Q500', 'name': _tr('海防汽配：单次 500 件以上再减 2%'), 'kind': 'discount', 'customer': dcu['id'], 'qty_from': 500, 'value': 2, 'priority': 20,
                              'stack': True})
    _ins(c, 'sd_price_rule', {'code': 'PR-MIN450', 'name': _tr('SGH-450 最低限价'), 'kind': 'min_price', 'material': fg[0]['id'], 'value': round((fg[0]['price'] or 380) * 0.85, 2),
                              'priority': 1})

    # 价格 BOM → 模拟报价 → 询价 → 报价
    pb = db.insert(c, 'sd_price_bom', {'material': fg[0]['id'], 'qty_basis': 1, 'scrap_pct': 3, 'overhead_pct': 8, 'margin_pct': 18})
    if quote.from_bom(c, db.get(c, 'sd_price_bom', pb)):
        _act(c, 'sd_price_bom', pb, 'approve')
    sim = db.insert(c, 'sd_quote_sim', {'pbom': pb, 'qty_list': '200,500,1000,3000', 'mat_chg_pct': 5, 'setup_cost': 60000, 'margin_pct': 18})
    _act(c, 'sd_quote_sim', sim, 'run')
    iq = db.insert(c, 'sd_inquiry', {'customer': c1, 'contact': _tr('采购部 赵工'), 'inquiry_date': K.today() - timedelta(days=3), 'reply_by': K.today() + timedelta(days=4),
                                     'material': fg[0]['id'], 'qty_tiers': '500,1000', 'target_price': round((fg[0]['price'] or 380) * 0.92, 2), 'rep': reps[0]})
    _act(c, 'sd_inquiry', iq, 'to_quote')
    db.insert(c, 'sd_inquiry', {'customer': custs[-1]['id'], 'inquiry_date': K.today(), 'item_desc': _tr('新能源转向器壳体（铝合金，图号 EV-ST-07）'), 'drawing': 'EV-ST-07 A',
                                'qty_tiers': '1000,5000', 'target_price': 300, 'rep': reps[-1]})

    # 合同 → 按合同下单
    k = db.insert(c, 'sd_contract', {'customer': c1, 'ctype': 'framework', 'sign_date': K.today() - timedelta(days=30), 'start': K.today() - timedelta(days=30),
                                     'end': K.today() + timedelta(days=335), 'pay_term': _tr('月结 60 天'), 'delivery_method': dm[0], 'rep': reps[0],
                                     'terms': _tr('年度框架：价格按季度材料价联动；质量按 PPAP 和 8D 流程')})
    for i, m in enumerate(fg):
        db.insert(c, 'sd_contract_line', {'contract': k, 'seq': (i + 1) * 10, 'material': m['id'], 'qty': 2000 if i == 0 else 800, 'price': m['price'], 'tax_rate': 13})
    quote._contract_amount(c, k)
    for i, (stg, r, d) in enumerate(((_tr('预付款'), 10, -20), (_tr('上半年发货后'), 45, 120), (_tr('全年发货后'), 45, 330))):
        db.insert(c, 'sd_pay_plan', {'contract': k, 'seq': i + 1, 'stage': stg, 'ratio': r, 'due': K.today() + timedelta(days=d),
                                     'amount': K.r2((db.get(c, 'sd_contract', k)['amount'] or 0) * r / 100)})
    _act(c, 'sd_contract', k, 'activate')
    _act(c, 'sd_contract', k, 'to_order', {'lines': [{'line': ln['id'], 'qty': 200} for ln in K.lines(c, 'sd_contract_line', 'contract', k)]})
    quote.refresh(c, db.get(c, 'sd_contract', k))

    # 演示客户的订单：确认 → 发一部分 → 签收有差异 → 补发草稿；剩下的预留一部分；发客户确认；变更草稿
    fgwh = core.wh_of_type(c, 'fg')
    m0 = fg[0]
    have = core.stock_qty(c, m0['id'], fgwh) - K.reserved(c, m0['id'])
    if have >= 30:
        from ..erp import sales
        dso = core.save_doc(c, 'sales_order', {'customer': dcu['id'], 'order_date': K.today() - timedelta(days=5), 'customer_po': 'HP-PO-2611-07',
                                               'lines': [{'material': m0['id'], 'qty': 60, 'price': m0['price'], 'due': K.today() + timedelta(days=10)}]}, U)
        try:
            _act(c, 'sales_order', dso, 'confirm')
            ln = core.lines_of(c, 'sales_order', dso)[0]
            did = sales.delivery_from_order(c, dso, U, wh=fgwh, only={ln['id']: 20})
            crud.ACTIONS[('delivery_order', 'post')](c, db.get(c, 'delivery_order', did), {}, U)
            pod = db.get(c, 'sd_pod', delivery_order=did)
            if pod:
                _act(c, 'sd_pod', pod['id'], 'sign', {'qty': 18, 'signer': _tr('仓库 李师傅'), 'diff_reason': 'damage'})
            orders.reserve_order(c, db.get(c, 'sales_order', dso), U, only={ln['id']: 10})
            _act(c, 'sales_order', dso, 'send_confirm')
            _act(c, 'sales_order', dso, 'cust_confirm', {'result': 'confirmed'})
            ch_id = db.insert(c, 'sd_order_change', {'sales_order': dso, 'kind': 'change', 'so_line': ln['id'], 'new_qty': 80, 'new_due': K.as_date(ln['due']) + timedelta(days=7),
                                                     'reason': _tr('客户追加 20 件，交期顺延一周'), 'applicant': _tr('陈芳')})
            _act(c, 'sd_order_change', ch_id, 'analyze')
        except Exception:   # noqa: BLE001
            log.warning('sd demo order', exc_info=True)

    # 期初逾期发票（演示客户）→ 催收；信用重算
    for days, amt, no in ((75, 86000, 'QC-075-001'), (20, 42000, 'QC-020-001')):
        try:
            iid = core.save_doc(c, 'ar_invoice', {'customer': dcu['id'], 'invoice_date': K.today() - timedelta(days=days + 30), 'due_date': K.today() - timedelta(days=days),
                                                  'opening': True, 'invoice_no': no, 'itype': 'special', 'remark': _tr('期初未收发票（演示）'), 'lines': []}, U)
            db.update(c, 'ar_invoice', iid, {'amount': amt, 'tax': K.r2(amt * 0.13), 'total': K.r2(amt * 1.13), 'paid': 0, 'status': 'open'}, raw=True)
        except Exception:   # noqa: BLE001
            log.warning('sd demo invoice', exc_info=True)
    service.dunning(c)
    credit.recalc_all(c)
    crm.evaluate_all(c)
    service.cert_job(c)

    # 客诉：按策略定响应 / 关闭时限
    cid = db.insert(c, 'complaint', {'customer': custs[0]['short_name'] or custs[0]['name'], 'material': fg[0]['id'], 'qty': 12, 'severity': 'major',
                                     'description': _tr('装配时发现 12 件壳体安装孔位置度超差'), 'received_at': db.clock.now() - timedelta(hours=30), 'status': 'open',
                                     'category': 'quality', 'channel': 'email'})
    service._complaint_saved(c, cid, U, 'create')
    service.complaint_timeouts(c)
