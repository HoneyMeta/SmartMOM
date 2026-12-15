"""采购与供应商：标准预置（任何安装，已有的编码不覆盖）+ 演示数据（只在演示库、只补一次）。

预置：单据类型（供应商主档 / 准入 / SCAR / 对账 / 发票 / 付款申请 / 采购订单 / 采购申请 / 收货 / 退货）、证照类型、绩效指标（IATF 16949 六类）、
年度评估模板、默认容差策略、分级档位（客商分类，取值码 = 供应商策略档）。
演示：地点与联系人、收款账户、证照（含即将到期 / 过期）、品类认可、采购员、准入申请、供应商稽核、询价 → 报价 → 比价 → 合同 → 订单、价目表、
到货通知、收货 → 发票 → 付款申请、评估、记分卡、调级、冻结、黑名单、特殊运费、催货、变更、报表订阅。"""
import logging
from datetime import timedelta

from .. import crud, db
from ..i18n import _tr, seed_text
from ..schema import TABLES
from . import common as K

log = logging.getLogger('mes.pu')
U = {'username': 'admin', 'name': _tr('系统管理员'), 'role': 'admin', 'role_list': ['admin']}

DOC_TYPES = [
    ('SUP', '供应商主档类别', 'supplier', [('SUP.MFG', '生产型供应商', '生产制造', 3), ('SUP.TRD', '贸易型供应商', '贸易分销', 3), ('SUP.SVC', '服务型供应商', '服务外包', 2),
                                         ('SUP.SUB', '委外加工方', '委外加工', 3), ('SUP.IND', '个体工商户', '个体经营', 2)]),
    ('ONB', '准入申请单', 'pu_onboard', [('ONB.NEW', '新供应商准入', '新供应商准入', 3), ('ONB.CAT', '品类扩充', '品类扩充', 2), ('ONB.RE', '资格复审', '资格复审', 2),
                                       ('ONB.RESUME', '恢复合作', '恢复合作', 3)]),
    ('SCAR', '纠正措施单', 'scar', [('SCAR.8D', '8D 纠正措施单', '8D 纠正', 2), ('SCAR.SIMPLE', '简易纠正措施单', '一般纠正', 1)]),
    ('PST', '供应商对账单', 'supplier_statement', [('PST.PUR', '采购对账单', '采购对账', 1), ('PST.SUB', '加工费对账单', '委外对账', 1)]),
    ('PIV', '供应商发票', 'ap_invoice', [('PIV.PUR', '采购发票', '采购发票', 1), ('PIV.SUB', '加工费发票', '委外发票', 1)]),
    ('PAY', '付款申请', 'pu_pay_req', [('PAY.PUR', '货款付款申请', '货款', 2), ('PAY.SUB', '加工费付款申请', '加工费', 2)]),
    ('PO', '采购订单', 'purchase_order', [('PO.STD', '标准采购订单', '常规外购', 3), ('PO.SUB', '委外采购订单', '委外加工', 3), ('PO.CON', '寄售采购订单', '寄售', 3),
                                       ('PO.DROP', '直运采购订单', '直运', 3), ('PO.IMP', '进口采购订单', '进口', 3)]),
    ('PR', '采购申请', 'purchase_req', [('PR.PROD', '生产用料申请', '生产用料', 2), ('PR.TOOL', '工装刀具申请', '工装刀具', 2), ('PR.MRO', '备品备件申请', '备品备件', 1)]),
    ('GR', '收货单', 'purchase_receipt', [('GR.STD', '标准收货单', '常规收货', 0), ('GR.SUB', '委外收货单', '委外收货', 0), ('GR.CON', '寄售收货单', '寄售收货', 0),
                                       ('GR.DROP', '直运收货单', '直运收货', 0)]),
    ('PRT', '采购退货', 'supplier_return', [('PRT.STD', '标准采购退货', '一般退货', 1), ('PRT.QC', '质量退货', '质量退货', 2), ('PRT.SWAP', '换货退回', '换货', 1)]),
]
CERT_TYPES = [('BL', '营业执照', 'biz', '市场监督管理局', True, False, 120, 30), ('ISO9001', 'ISO 9001 质量管理体系认证', 'system', '认证机构', False, False, 36, 60),
              ('IATF16949', 'IATF 16949 汽车质量管理体系认证', 'system', '认证机构', False, False, 36, 60),
              ('ISO14001', 'ISO 14001 环境管理体系认证', 'system', '认证机构', False, False, 36, 60), ('PROMISE', '合规承诺书', 'biz', '本公司', True, False, 12, 30),
              ('ROHS', 'RoHS 符合性声明', 'product', '检测机构', False, False, 12, 30)]
KPIS = [('K1', '来料 PPM', 'conform', '不合格数量 ÷ 来料数量 × 100 万', 30, 100, 'low'), ('K2', '顾客干扰次数', 'disrupt', '客诉 / 保修来源的 SCAR 次数', 15, 0, 'low'),
        ('K3', '准时交付率 %', 'delivery', '收货日不晚于订单行要求到货日的批次占比', 25, 95, 'high'), ('K4', '特殊运费次数', 'freight', '供应商原因的加急运费次数', 10, 0, 'low'),
        ('K5', '特殊状态通知', 'special', '观察期 / 受控出货 / 新业务暂停的等级', 10, 0, 'low'), ('K6', '现场表现次数', 'field', '稽核不符合项 + 现场 / 保修 SCAR', 10, 0, 'low')]
EVAL_ITEMS = [('quality', '体系与过程控制', 20, 10, '体系有效运行、过程受控', True), ('quality', '来料质量表现', 20, 10, 'PPM 与批次合格率达到目标', False),
              ('delivery', '交付准时与响应', 20, 10, '准时交付率 ≥ 95%，急单响应 24 小时内', False), ('cost', '价格竞争力与降本', 15, 10, '年度降本达成', False),
              ('service', '服务与沟通', 10, 10, '问题响应、资料提交及时', False), ('tech', '技术与开发能力', 10, 10, '参与早期开发、变更管理规范', False),
              ('compliance', '合规与可持续', 5, 10, '证照齐全、合规承诺、环保安全', True)]
GRADES = [('SG-STR', '战略', 'strategic', 60, True, True, 'year'), ('SG-PRE', '优选', 'preferred', 50, True, True, 'half'), ('SG-APP', '合格', 'approved', 40, True, False, 'quarter'),
          ('SG-WAT', '观察', 'watch', 20, True, False, 'month'), ('SG-OUT', '淘汰中', 'phase_out', 0, False, False, 'month')]


def _ensure(c, entity, key, row):
    r = db.get(c, entity, **{key: row[key]})
    if r:
        return r['id'], False
    return db.insert(c, entity, row, raw=True), True


def presets(c) -> dict:
    made = {}
    n = 0
    for grp, gname, target, items in DOC_TYPES:
        for i, (code, name, biz, levels) in enumerate(items):
            n += _ensure(c, 'pu_doc_type', 'code', {'code': code, 'name': name, 'grp': grp, 'grp_name': gname, 'target': target, 'biz': biz, 'levels': levels,
                                                    'prefix': code.split('.')[0], 'is_default': i == 0, 'status': 'active'})[1]
    made['pu_doc_type'] = n
    n = 0
    for code, name, big, issuer, req, block, months, warn in CERT_TYPES:
        n += _ensure(c, 'pu_cert_type', 'code', {'code': code, 'name': name, 'big': big, 'issuer_type': issuer, 'required': req, 'block_order': block, 'valid_months': months,
                                                 'warn_days': warn, 'renew_days': warn * 2, 'status': 'active', 'eff_date': K.today()})[1]
    made['pu_cert_type'] = n
    n = 0
    for code, name, cat, basis, w, tgt, d in KPIS:
        n += _ensure(c, 'pu_kpi', 'code', {'code': code, 'name': name, 'cat': cat, 'basis': basis, 'weight': w, 'target': tgt, 'direction': d, 'builtin': True, 'status': 'active'})[1]
    made['pu_kpi'] = n
    tid, new = _ensure(c, 'pu_eval_tpl', 'code', {'code': 'EVT-ANNUAL', 'name': '供应商年度综合评估', 'version': 'V1', 'scope': 'annual', 'pass_line': 70,
                                                   'grade_lines': 'A:90,B:80,C:70', 'builtin': True, 'status': 'active'})
    if new:
        for i, (dim, item, w, full, crit, veto) in enumerate(EVAL_ITEMS):
            db.insert(c, 'pu_eval_tpl_item', {'tpl': tid, 'seq': (i + 1) * 10, 'dim': dim, 'item': item, 'weight': w, 'full': full, 'criteria': crit, 'veto': veto}, raw=True)
        from . import perf
        perf.tpl_recount(c, tid)
    made['pu_eval_tpl'] = int(new)
    made['pu_tolerance'] = int(_ensure(c, 'pu_tolerance', 'code', {'code': 'TOL-ALL', 'name': '默认收货容差', 'scope': 'all', 'over_pct': None, 'under_pct': 100, 'early_days': None,
                                                                    'late_days': None, 'mode': 'block', 'priority': 99, 'builtin': True, 'status': 'active',
                                                                    'remark': '超收容差空 = 用 ERP 参数“超收比例”；到货日期不检查'})[1])
    n = 0
    for code, name, val, cap, allow, frame, freq in GRADES:
        n += _ensure(c, 'partner_category', 'code', {'code': code, 'name': name, 'kind': 'supplier', 'dim': 'grade', 'value_code': val, 'share_cap': cap, 'allow_new': allow,
                                                     'need_frame': frame, 'eval_freq': freq, 'sort': 90 + len(name), 'md_status': 'published', 'pub': 'pending'})[1]
    made['partner_category'] = n
    return made


# ───────────────────────── 演示数据 ─────────────────────────
def _act(c, ent, rid, name, body=None):
    return crud.ACTIONS[(ent, name)](c, db.get(c, ent, rid), body or {}, U)


def _new(c, ent, row):
    rid = db.insert(c, ent, row)
    for h in crud.SAVE_HOOKS:
        h(c, ent, rid, U, 'create')
    return rid


def _step(c, name, fn):
    try:
        with c.begin_nested():
            fn()
    except Exception:   # noqa: BLE001 —— 演示数据某一块失败不影响别的
        log.exception('pu demo %s', name)


def run(c):
    from . import setup
    setup()
    presets(c)
    sups = {s['code']: s for s in db.rows(c, 'supplier')}
    mats = {m['code']: m for m in db.rows(c, 'material')}
    if 'S001' not in sups or 'CM-PIG' not in mats:
        return
    today = K.today()
    S = {k: v['id'] for k, v in sups.items()}
    M = {k: v['id'] for k, v in mats.items()}

    def lib():
        _new(c, 'pu_site', {'supplier': S['S001'], 'name': '河南安阳发货仓', 'purpose': 'ship', 'city': '安阳', 'address': '安阳市示例工业园 18 号', 'dock': '2 号发货口',
                            'distance_km': 160, 'contact': '刘工', 'phone': '0372-0000001', 'ship_mode': 'road', 'work_days': 6, 'trucks_week': 12, 'handling': '叉车装卸',
                            'truck_limit_t': 30, 'need_booking': True, 'booking_days': 1, 'md_status': 'published'})
        _new(c, 'pu_site', {'supplier': S['S001'], 'name': '财务收票地址', 'purpose': 'bill', 'city': '郑州', 'address': '郑州市示例路 66 号 9 层', 'contact': '财务部',
                            'md_status': 'published'})
        if 'S003' in S:
            _new(c, 'pu_site', {'supplier': S['S003'], 'name': '巩义发货仓', 'purpose': 'ship', 'city': '巩义', 'address': '巩义市示例冶金园 3 号', 'distance_km': 60,
                                'md_status': 'published'})
        for sc, nm, role, prim, mob, mail in (('S001', '刘建国', 'biz', True, '13800000001', 'sales@s001.example.com'), ('S001', '陈芳', 'quality', True, '13800000002', 'qa@s001.example.com'),
                                              ('S003', '王海', 'biz', True, '13800000003', 'sales@s003.example.com'), ('S005', '赵强', 'biz', True, '13800000005', 'sales@s005.example.com')):
            if sc in S:
                _new(c, 'pu_contact', {'supplier': S[sc], 'name': nm, 'role': role, 'is_primary': prim, 'mobile': mob, 'email': mail, 'post': '经理', 'active': True,
                                       'md_status': 'published'})
        bank = (db.rows(c, 'bank', limit=1) or [None])[0]
        a1 = _new(c, 'bank_account', {'account_no': '6222000000000000001', 'account_name': sups['S001']['name'], 'supplier': S['S001'], 'bank': bank['id'] if bank else None,
                                      'pu_branch': '安阳分行', 'pu_recv_default': True, 'pu_use': 'goods', 'atype': 'general', 'status': 'active'})
        _act(c, 'bank_account', a1, 'pu_verify', {'method': 'callback', 'result': 'ok', 'note': seed_text('回拨财务确认')})
        if 'S005' in S:
            _new(c, 'bank_account', {'account_no': '6222000000000000005', 'account_name': '示例金属贸易部', 'supplier': S['S005'], 'bank': bank['id'] if bank else None,
                                     'pu_recv_default': True, 'pu_pay_freeze': True, 'atype': 'general', 'status': 'active', 'pu_chg_reason': '新开户'})
    _step(c, 'lib', lib)

    def certs():
        ct = {x['code']: x['id'] for x in db.rows(c, 'pu_cert_type')}
        rows = [('S001', 'BL', 'BL-S001', today - timedelta(days=900), today + timedelta(days=1800), 'ok'), ('S001', 'ISO9001', 'ISO-S001', today - timedelta(days=1000), today + timedelta(days=20), 'ok'),
                ('S001', 'PROMISE', 'CP-S001', today - timedelta(days=200), today + timedelta(days=165), 'ok'), ('S003', 'BL', 'BL-S003', today - timedelta(days=500), today + timedelta(days=1200), 'ok'),
                ('S003', 'IATF16949', 'IATF-S003', today - timedelta(days=700), today + timedelta(days=380), 'pending'), ('S004', 'BL', 'BL-S004', today - timedelta(days=400), today + timedelta(days=12), 'ok'),
                ('S005', 'BL', 'BL-S005', today - timedelta(days=1500), today - timedelta(days=5), 'ok')]
        for sc, tc, no, a, b, v in rows:
            if sc in S and tc in ct:
                cid = _new(c, 'pu_cert', {'supplier': S[sc], 'ctype': ct[tc], 'cert_no': no, 'issuer': '示例发证机构', 'valid_from': a, 'valid_to': b, 'status': 'active'})
                if v == 'ok':
                    _act(c, 'pu_cert', cid, 'verify', {'result': 'ok'})
        from . import master
        master.cert_job(c)             # 即将到期的发换证提醒；S005 的营业执照过期 → 按准入冻结策略自动冻结（禁止下单）
    _step(c, 'certs', certs)

    def cats_buyers():
        for mc, cc in (('CM-PIG', 'MC-RAW-METAL'), ('CM-STEEL', 'MC-RAW-METAL'), ('AUX-SAND', 'MC-AUX'), ('AUX-SHOT', 'MC-AUX')):
            cat = db.get(c, 'material_category', code=cc)
            if mc in mats and cat and not mats[mc].get('category'):
                db.update(c, 'material', mats[mc]['id'], {'category': cat['id']}, raw=True)
                mats[mc]['category'] = cat['id']
        for sc, mc in (('S001', 'CM-PIG'), ('S004', 'AUX-SAND')):
            m = mats.get(mc) or {}
            if sc in S and m.get('category'):
                cid = _new(c, 'pu_cat_supply', {'category': m['category'], 'supplier': S[sc], 'status': 'pending', 'fa_result': 'pass', 'share_cap': 60})
                _act(c, 'pu_cat_supply', cid, 'activate')
        emp = db.get(c, 'employee', name='李娜') or (db.rows(c, 'employee', limit=1) or [None])[0]
        grp = db.get(c, 'org_unit', code='PG-RAW')
        if not grp:
            par = (db.rows(c, 'org_unit', otype='legal', limit=1) or [None])[0]
            org = db.insert(c, 'org_unit', {'code': 'PO-HQ', 'name': '集团采购组织', 'otype': 'purchase_org', 'parent': par['id'] if par else None, 'f_purchase': True,
                                            'md_status': 'published'}, raw=True)
            gid = db.insert(c, 'org_unit', {'code': 'PG-RAW', 'name': '原材料采购组', 'otype': 'purchase_group', 'parent': org, 'f_purchase': True, 'md_status': 'published'}, raw=True)
        else:
            gid, org = grp['id'], grp.get('parent')
        if emp:
            _new(c, 'pu_buyer', {'employee': emp['id'], 'username': 'planner', 'pur_org': org, 'pur_group': gid, 'categories': '*', 'primary': True, 'lim_req': 50000, 'lim_po': 200000,
                                 'lim_contract': 1000000, 'valid_from': today - timedelta(days=30), 'valid_to': today + timedelta(days=335), 'active': True})
    _step(c, 'cats', cats_buyers)

    def onboard():
        cat = (db.rows(c, 'material_category', limit=1) or [None])[0]
        if not cat:
            return
        o = _new(c, 'pu_onboard', {'target_name': '示例精密铸件有限公司', 'credit_code': '91410100MA00000X1X', 'otype': 'new', 'category': cat['id'], 'source': 'buyer',
                                   'apply_date': today - timedelta(days=10), 'expect_date': today + timedelta(days=20), 'priority': 'high', 'need_audit': True, 'grade': 'approved'})
        _act(c, 'pu_onboard', o, 'gen_items')
        _act(c, 'pu_onboard', o, 'submit')
        for x in K.lines(c, 'pu_onboard_item', 'onboard', o)[:4]:
            db.update(c, 'pu_onboard_item', x['id'], {'received': True, 'result': 'ok', 'checker': '采购员', 'check_date': today}, raw=True)
        _act(c, 'pu_onboard', o, 'arrange_audit', {'date': str(today + timedelta(days=5)), 'lead': '质检员孙敏'})
    _step(c, 'onboard', onboard)

    def audit():
        if 'S003' not in S:
            return
        aid = db.insert(c, 'qms_audit', {'atype': 'supplier_annual', 'kind': 'supplier', 'supplier': S['S003'], 'plan_date': today - timedelta(days=20),
                                         'actual_date': today - timedelta(days=18), 'lead': '质检员孙敏', 'status': 'rectifying', 'score': 82, 'pu_mode': 'onsite', 'pu_man_days': 2,
                                         'pu_pass_line': 80, 'scope': '年度稽核：熔炼辅料'})
        for cl, desc, sev, ded in (('8.5.1', '球化剂批次追溯记录不完整', 'minor', 3), ('7.1.5', '量具校准标签过期 2 件', 'minor', 3), ('8.7', '不合格品隔离区未标识', 'obs', 0)):
            db.insert(c, 'audit_finding', {'audit': aid, 'clause': cl, 'description': desc, 'severity': sev, 'pu_deduct': ded, 'due': today + timedelta(days=12), 'status': 'open'})
        from . import risk
        risk.audit_score(c, aid)
    _step(c, 'audit', audit)

    def sourcing():
        mc = 'CM-FESI' if 'CM-FESI' in M else 'AUX-NODU'
        if mc not in M or 'S003' not in S:
            return
        r = _new(c, 'pu_rfq', {'title': '硅铁季度询价', 'rfq_date': today - timedelta(days=12), 'method': 'invite', 'rtype': 'material', 'deadline': today - timedelta(days=5),
                               'need_date': today + timedelta(days=20), 'basis': 'incl', 'requirement': '含税到厂价，附质保书'})
        _new(c, 'pu_rfq_line', {'rfq': r, 'seq': 10, 'material': M[mc], 'qty': 20, 'need_date': today + timedelta(days=20), 'budget_price': 9000})
        for sc in ('S003', 'S005', 'S001'):
            if sc in S:
                _new(c, 'pu_rfq_sup', {'rfq': r, 'supplier': S[sc]})
        _act(c, 'pu_rfq', r, 'send')
        prices = {'S003': (7600, 7), 'S005': (7900, 10), 'S001': (8200, 5)}
        for q in db.rows(c, 'pu_quote', rfq=r):
            sc = next(k for k, v in S.items() if v == q['supplier'])
            p, lead = prices[sc]
            for ln in K.lines(c, 'pu_quote_line', 'quote', q['id']):
                db.update(c, 'pu_quote_line', ln['id'], {'price_net': p, 'moq': 5, 'lead_days': lead, 'tier1_qty': 50 if sc == 'S003' else None, 'tier1_price': 7450 if sc == 'S003' else None},
                          raw=True)
                for h in crud.SAVE_HOOKS:
                    h(c, 'pu_quote_line', ln['id'], U, 'update')
            db.update(c, 'pu_quote', q['id'], {'lead_days': lead, 'pay_term': (db.get(c, 'pay_term', code='NET30') or {}).get('id')}, raw=True)
            if sc != 'S001':
                _act(c, 'pu_quote', q['id'], 'submit')
        cid = _act(c, 'pu_rfq', r, 'compare')['id']
        _act(c, 'pu_compare', cid, 'award', {'reason': seed_text('综合得分最高')})
        kid = _act(c, 'pu_compare', cid, 'to_contract')['id']
        db.update(c, 'pu_contract', kid, {'name': '硅铁年度供货合同', 'pay_term': (db.get(c, 'pay_term', code='NET30') or db.rows(c, 'pay_term', limit=1)[0])['id'],
                                          'warranty_pct': 3, 'penalty': '逾期交货按日 0.05% 计违约金'}, raw=True)
        _act(c, 'pu_contract', kid, 'activate')
        _act(c, 'pu_contract', kid, 'to_order', {'pct': 25})
    _step(c, 'sourcing', sourcing)

    def price_list():
        if 'S004' not in S:
            return
        pl = _new(c, 'pu_price_list', {'name': '铸材 年度协议价', 'ptype': 'annual', 'supplier': S['S004'], 'valid_from': today - timedelta(days=30), 'valid_to': today + timedelta(days=335),
                                       'price_src': 'negotiate', 'basis': 'incl', 'tax_rate': 13, 'priority': 10})
        for mc, p, prev, aq in (('AUX-SAND', 1.25, 1.18, 400000), ('AUX-SHOT', 6.6, 6.9, 30000)):
            if mc in M:
                _new(c, 'pu_price_line', {'pl': pl, 'material': M[mc], 'price': p, 'prev_price': prev, 'moq': 0, 'annual_qty': aq, 'lead_days': 5})
        _act(c, 'pu_price_list', pl, 'activate')
    _step(c, 'price', price_list)

    def execution():
        from ..erp import core
        po = (db.rows(c, 'purchase_order', supplier=S['S001'], status='sent', limit=1) or [None])[0]
        if po:
            aid = _act(c, 'purchase_order', po['id'], 'pu_asn')['id']
            db.update(c, 'pu_asn', aid, {'ship_no': 'SN-S001-0001', 'carrier': '示例物流', 'waybill': 'WB0000001', 'plate': '豫E·00001', 'packages': 2}, raw=True)
            for ln in K.lines(c, 'pu_asn_line', 'asn', aid):
                db.update(c, 'pu_asn_line', ln['id'], {'qty': min(30, ln['qty'])}, raw=True)
                for h in crud.SAVE_HOOKS:
                    h(c, 'pu_asn_line', ln['id'], U, 'update')
            _act(c, 'pu_asn', aid, 'approve')
            _act(c, 'pu_asn', aid, 'ship')
            _act(c, 'purchase_order', po['id'], 'pu_expedite', {'content': seed_text('请确认剩余 20 吨生铁的发货计划')})
            _act(c, 'purchase_order', po['id'], 'pu_change', {'item': 'due', 'after': str(today + timedelta(days=8)), 'reason': '供应商检修，申请顺延 3 天'})
        if 'S004' in S and 'AUX-SAND' in M:
            pid = core.save_doc(c, 'purchase_order', {'supplier': S['S004'], 'order_date': today - timedelta(days=6), 'buyer': '计划员李娜',
                                                      'lines': [{'material': M['AUX-SAND'], 'qty': 40, 'due': today - timedelta(days=1)}]}, U)
            _act(c, 'purchase_order', pid, 'approve')
            _act(c, 'purchase_order', pid, 'send')
            from ..erp import purchase
            rid = purchase.receipt_from_po(c, pid, U)
            _act(c, 'purchase_receipt', rid, 'post')
            iv = core.save_doc(c, 'ap_invoice', {'supplier': S['S004'], 'invoice_no': '04400000001', 'invoice_date': today, 'lines': [{'purchase_receipt': rid}]}, U)
            from .. import docflow
            pr = docflow.push(c, 'PU-INV-PAY', iv, user=U)
            for h in crud.SAVE_HOOKS:
                h(c, 'pu_pay_req', pr, U, 'update')
            db.insert(c, 'pu_freight', {'supplier': S['S004'], 'date': today - timedelta(days=3), 'amount': 1800, 'cause': 'supplier', 'purchase_order': pid, 'mode': 'air',
                                        'reason': '供应商延误，空运补货'})
    _step(c, 'execution', execution)

    def performance():
        from . import perf
        tpl = db.get(c, 'pu_eval_tpl', code='EVT-ANNUAL')
        if tpl and 'S003' in S:
            e = _new(c, 'pu_eval', {'supplier': S['S003'], 'etype': 'annual', 'period': str(today.year), 'eval_date': today - timedelta(days=2), 'tpl': tpl['id'],
                                    'lead_dept': '采购部', 'panel': '采购、质量、研发'})
            for i, x in enumerate(K.lines(c, 'pu_eval_line', 'eval', e)):
                db.update(c, 'pu_eval_line', x['id'], {'score': [9, 8, 9, 7, 8, 7, 9][i % 7]}, raw=True)
            perf.compute(c, e)
            _act(c, 'pu_eval', e, 'submit')
        rows = perf.gen_scorecards(c, K.cur_quarter())
        if 'S005' in S:
            g = _new(c, 'pu_grade_change', {'supplier': S['S005'], 'new_grade': 'watch', 'basis': 'manual', 'basis_no': '营业执照过期', 'eff_date': today,
                                            'note': '资质过期期间降为观察档，补证后复评'})
            _act(c, 'pu_grade_change', g, 'submit')
        _ = rows
    _step(c, 'perf', performance)

    def risk_():
        if 'S002' in S:
            f = _new(c, 'pu_freeze', {'supplier': S['S002'], 'scope': 'payment', 'reason_cat': 'finance', 'reason': '开票信息与收款账户不一致，暂停付款', 'risk': 'mid',
                                      'eff_date': today, 'release_cond': '提交银行开户证明并回拨核验'})
            _act(c, 'pu_freeze', f, 'submit')
        bl_sid = db.get(c, 'supplier', code='S-BL01')
        if not bl_sid:
            sid = db.insert(c, 'supplier', {'code': 'S-BL01', 'name': '示例失信贸易有限公司', 'category': 'raw', 'tax_no': '91410100MA0000BL01', 'qual': 'approved', 'active': True,
                                            'md_status': 'published'}, raw=True)
        else:
            sid = bl_sid['id']
        b = _new(c, 'pu_blacklist', {'supplier': sid, 'ltype': 'limited', 'months': 36, 'reason_cat': 'fraud', 'reason': '伪造质保书，以次充好', 'basis_doc': 'SCAR-DEMO-01',
                                     'basis_type': 'scar', 'amount': 56000, 'lift_cond': '期满后提交整改报告并通过现场稽核'})
        _act(c, 'pu_blacklist', b, 'submit')
        _act(c, 'pu_blacklist', b, 'approve')
        _new(c, 'pu_report_sub', {'report': 'compliance', 'channel': 'inbox', 'to_role': 'buyer', 'freq': 'weekly', 'active': True})
    _step(c, 'risk', risk_)
    for s in db.rows(c, 'supplier'):
        K.refresh_supplier(c, s['id'])
