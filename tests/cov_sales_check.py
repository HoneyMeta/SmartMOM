"""客户与销售（sd）回归测试（不需要启动服务、不需要大模型）：python tests/cov_sales_check.py

A 客户经营档案：评估（首单 / 最近下单 / 近 12 月销售额 / 等级 / 生命周期）、业务员与团队业绩、停用（客户主档停用、不能下单）、恢复
B 地址与伙伴功能：默认地址唯一、订单保存时带出收货地址 / 收货方文字 / 开票方 / 付款方 / 交货方式 / 区域渠道业务员
C 证照与黑名单：证照到期状态、过期拦截确认；黑名单禁止 / 需审批 / 提醒；解除
D 信用：三种占用口径、正式 + 临时额度（信用政策上限）、超额待批 / 严格政策禁止 / 宽松只提醒、逾期规则、冻结禁止发货、解冻、预警状态、同步客户主档额度
E 价格与订单检查：价格策略（等级折扣、数量叠加、固定价）、最低限价 提醒 / 拦截、最小订货量 / 倍数、停止销售、样品订单免费且不查信用
F 询价与报价：价格 BOM 按 BOM + 工艺带出、测算、审核；模拟报价数量档；询价 → 报价（数量档）；报价转订单 → 询价已成交；新版本取代旧版本；成本测算
G 合同：明细金额、生效、按合同下单（部分 / 全部）、执行跟踪；发货 → 开票 → 收款 → 回款计划按期分配
H 预留与可承诺：手工 / 订单类型自动预留、别的订单不能动用、发货消耗、到期释放、手工释放；可承诺量试算
I 订单变更 / 取消申请：影响分析、提交、批准、生效（数量 / 交期 / 单价，版本 + 1，多出的预留释放）；整单取消；驳回
J 签收与补发：发货过账生成签收回单、签收无差异 / 有差异自动起草补发、补发审核 → 生成发货单（免费单价 0）、作废
K 客户确认：确认书、客户确认 / 异议（异议必填意见）
L 投诉策略：新建客诉按严重度定响应 / 关闭时限、自动 8D、登记响应、超时升级
M 催收：逾期分段（提醒 / 催款函 / 冻结）、同一发票同一策略只一次、承诺付款、收完自动关闭；对账日
N 接口、参数、AI 分析、/api/meta、每个新实体增删改查、演示数据、后台作业
"""
import asyncio
import json
import os
import sys
import tempfile
from datetime import timedelta

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix='hm_sd_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ['MOM_DEMO'] = '1'
os.environ.setdefault('MOM_DEMO_LANG', 'zh')
os.environ.setdefault('MOM_LANG', 'zh')
URL = 'sqlite:///' + os.path.join(TMP, 'mes.db').replace(os.sep, '/')

from fastapi import HTTPException  # noqa: E402

from smartmom import auth, crud, db, seed  # noqa: E402

results = []


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, str(detail)[:300])


def section(t):
    print('=====', t)


def raises(fn, code=None):
    try:
        fn()
        return False, None
    except HTTPException as ex:
        return (code is None or ex.status_code == code), ex.detail


db.init(URL)
from smartmom.app import build_app  # noqa: E402
APP = build_app()
seed.run()
from smartmom.erp import core, finance, sales  # noqa: E402
from smartmom.schema import TABLES  # noqa: E402
from smartmom.schema_sd import ENTITIES_SD  # noqa: E402
from smartmom.sd import common as K, credit as CR, crm, orders, quote, service  # noqa: E402
from smartmom.services.warehouse import move  # noqa: E402

ADMIN = auth.user_by_name('admin')
ADMIN.setdefault('role_list', [ADMIN.get('role')])
TODAY = K.today()


def get(ent, rid=None, **w):
    with db.engine.connect() as c:
        return db.get(c, ent, rid, **w)


def rows(ent, *conds, **w):
    with db.engine.connect() as c:
        return db.rows(c, ent, *conds, **w)


def lines(ent, fk, pid):
    with db.engine.connect() as c:
        return K.lines(c, ent, fk, pid)


def act(ent, rid, name, body=None):
    return crud.do_action(ent, rid, name, body or {}, ADMIN)


def new(ent, data):
    return crud.create(ent, data, ADMIN)['id']


def put(ent, rid, data):
    return crud.update_(ent, rid, data, ADMIN)


def tx(fn):
    with db.engine.begin() as c:
        return fn(c)


def setp(**kw):
    tx(lambda c: [db.set_setting(c, k, str(v), k) for k, v in kw.items()])


def asgi(method, path, body=None):
    tok = auth.make_token(ADMIN)
    raw = json.dumps(body).encode() if body is not None else b''
    hdrs = [(b'content-type', b'application/json'), (b'content-length', str(len(raw)).encode()), (b'host', b'mom.local'), (b'authorization', ('Bearer ' + tok).encode())]
    path, _, qs = path.partition('?')
    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': method, 'scheme': 'http', 'path': path, 'raw_path': path.encode(),
             'query_string': qs.encode(), 'headers': hdrs, 'client': ('127.0.0.1', 50000), 'server': ('mom.local', 80), 'root_path': ''}
    msgs = [{'type': 'http.request', 'body': raw, 'more_body': False}]
    out = {'status': 500, 'body': b''}

    async def receive():
        return msgs.pop(0) if msgs else {'type': 'http.disconnect'}

    async def send(m):
        if m['type'] == 'http.response.start':
            out['status'] = m['status']
        elif m['type'] == 'http.response.body':
            out['body'] += m.get('body', b'')
    asyncio.run(APP(scope, receive, send))
    try:
        out['json'] = json.loads(out['body'] or b'null')
    except ValueError:
        out['json'] = None
    return out


# ───────────────────────── 测试数据：客户 T1 / T2 / T3，成品 T-SD1（单价 100）/ T-SD2，在库 100 / 50 ─────────────────────────
FGWH = tx(lambda c: core.wh_of_type(c, 'fg'))
C1 = new('customer', {'code': 'T-SD-C1', 'name': '测试客户甲', 'short_name': '甲', 'credit_limit': 0, 'terms_days': 30})
C2 = new('customer', {'code': 'T-SD-C2', 'name': '测试客户乙', 'short_name': '乙', 'credit_limit': 0, 'terms_days': 30, 'tax_no': 'TAX-T2'})
C3 = new('customer', {'code': 'T-SD-C3', 'name': '测试客户丙', 'short_name': '丙', 'credit_limit': 0, 'terms_days': 30})
M1 = new('material', {'code': 'T-SD1', 'name': '测试成品一', 'mtype': 'fg', 'unit': '件', 'price': 100})
M2 = new('material', {'code': 'T-SD2', 'name': '测试成品二', 'mtype': 'fg', 'unit': '件', 'price': 50})
tx(lambda c: (move(c, 'in', M1, 100, FGWH, ref='T', who='t', reason='test'), move(c, 'in', M2, 50, FGWH, ref='T', who='t', reason='test')))
# 只让测试自己的信用规则生效（演示数据的规则停用）
tx(lambda c: [db.update(c, 'sd_credit_rule', r['id'], {'status': 'disabled'}, raw=True) for r in db.rows(c, 'sd_credit_rule')])


def so(cust, items, **head):
    """items = [(物料, 数量, 单价|None)]"""
    body = {'customer': cust, 'order_date': str(TODAY), 'lines': [{'material': m, 'qty': q, **({'price': p} if p is not None else {}), 'due': str(TODAY + timedelta(days=10))}
                                                                    for m, q, p in items], **head}
    return tx(lambda c: core.save_doc(c, 'sales_order', body, ADMIN))


def ship(so_id, only=None):
    did = tx(lambda c: sales.delivery_from_order(c, so_id, ADMIN, wh=FGWH, only=only))
    act('delivery_order', did, 'post')
    return did


# ───────────────────────── A 客户经营档案 ─────────────────────────
section('A 客户经营档案')
P1 = new('sd_cust_profile', {'customer': C1})
p = get('sd_cust_profile', P1)
ok('A1 新档案：没有订单 → 潜在 / D 级', p['stage'] == 'prospect' and p['grade'] == 'D', (p['stage'], p['grade']))
s1 = so(C1, [(M1, 10, 100)])
act('sales_order', s1, 'confirm')
r = act('sd_cust_profile', P1, 'evaluate')
p = get('sd_cust_profile', P1)
ok('A2 评估：首单 / 最近下单 / 近 12 月 1 单、销售额含税 1130 → 试单', p['orders_12m'] == 1 and abs(p['revenue_12m'] - 1130) < 0.01 and p['first_order'] == TODAY and p['stage'] == 'trial',
   (p['orders_12m'], p['revenue_12m'], p['stage'], r['msg']))
setp(sd_grade_c='1000')
act('sd_cust_profile', P1, 'evaluate')
ok('A3 等级阈值参数：C 级门槛 1000 → C', get('sd_cust_profile', P1)['grade'] == 'C')
setp(sd_grade_c='50000')
team = new('sd_team', {'code': 'T-TM', 'name': '测试组', 'target': 10000})
rep = new('sd_rep', {'code': 'T-R1', 'name': '测试业务员', 'team': team, 'quota': 5000})
put('sd_cust_profile', P1, {'rep': rep})
tx(crm.evaluate_all)
ok('A4 业绩：业务员已完成 1130 / 指标 5000 = 22.6%，团队 11.3%', abs((get('sd_rep', rep)['achieved'] or 0) - 1130) < 0.01 and get('sd_rep', rep)['rate'] == 22.6
   and get('sd_team', team)['rate'] == 11.3, (get('sd_rep', rep)['rate'], get('sd_team', team)['rate']))
act('sd_cust_profile', P1, 'disable', {'reason': '倒闭'})
ok('A5 停用：档案停用、客户主档停用', get('sd_cust_profile', P1)['stage'] == 'disabled' and get('customer', C1)['active'] is False)
okk, det = raises(lambda: so(C1, [(M1, 10, 100)]), 409)
ok('A6 停用客户不能下单', okk, det)
act('sd_cust_profile', P1, 'reactivate')
ok('A7 恢复：客户启用、按订单重新评估', get('customer', C1)['active'] is True and get('sd_cust_profile', P1)['stage'] == 'trial')

# ───────────────────────── B 地址与伙伴功能 ─────────────────────────
section('B 地址与伙伴功能')
dm = new('sd_delivery_method', {'code': 'T-DM', 'name': '测试汽运', 'incoterm': 'DAP', 'lead_days': 2})
a1 = new('sd_address', {'customer': C1, 'kind': 'ship', 'name': '一号仓', 'address': '测试路 1 号', 'contact': '王', 'phone': '1', 'is_default': True, 'delivery_method': dm})
a2 = new('sd_address', {'customer': C1, 'kind': 'ship', 'name': '二号仓', 'address': '测试路 2 号', 'is_default': True})
ok('B1 默认地址唯一：新的默认把旧的取消', get('sd_address', a2)['is_default'] and not get('sd_address', a1)['is_default'])
put('sd_address', a1, {'is_default': True})
new('sd_partner_fn', {'customer': C1, 'func': 'payer', 'partner': C2})
new('sd_partner_fn', {'customer': C1, 'func': 'bill_to', 'partner': C3})
reg = new('sd_region', {'code': 'T-RG', 'name': '测试区'})
chn = new('sd_channel', {'code': 'T-CH', 'name': '测试渠道'})
put('sd_cust_profile', P1, {'region': reg, 'channel': chn})
s2 = so(C1, [(M1, 10, 100)])
h = get('sales_order', s2)
ok('B2 订单带出：收货地址 / 收货方文字 / 交货方式 / 开票方 / 付款方 / 区域 / 渠道 / 业务员', h['ship_addr'] == a1 and '一号仓' in (h['ship_to'] or '') and h['delivery_method'] == dm
   and h['bill_to'] == C3 and h['payer'] == C2 and h['region'] == reg and h['channel'] == chn and h['rep'] == rep and h['salesman'] == '测试业务员', h)
ok('B3 没有伙伴功能的客户：开票方 / 付款方 = 自己', get('sales_order', so(C3, [(M1, 1, 100)]))['payer'] == C3)

# ───────────────────────── C 证照与黑名单 ─────────────────────────
section('C 证照与黑名单')
ct = new('sd_cust_cert', {'customer': C3, 'ctype': 'license', 'cert_no': 'L-1', 'valid_to': str(TODAY + timedelta(days=10))})
ok('C1 证照 10 天后到期 → 即将到期', get('sd_cust_cert', ct)['status'] == 'expiring' and get('sd_cust_cert', ct)['days_left'] == 10)
put('sd_cust_cert', ct, {'valid_to': str(TODAY - timedelta(days=1)), 'block': True})
ok('C2 过期 → 已过期', get('sd_cust_cert', ct)['status'] == 'expired')
s3 = so(C3, [(M1, 2, 100)])
okk, det = raises(lambda: act('sales_order', s3, 'confirm'), 409)
ok('C3 证照过期且“过期拦截” → 不能确认', okk and '证照' in str(det), det)
put('sd_cust_cert', ct, {'block': False})
r = act('sales_order', s3, 'confirm')
ok('C4 不拦截时只提醒，订单确认', get('sales_order', s3)['status'] == 'confirmed' and '证照' in r['msg'], r['msg'])
bl = new('sd_blacklist', {'name': '测试客户乙', 'level': 'block', 'reason': '欠款'})
s4 = so(C2, [(M2, 2, 50)])
okk, det = raises(lambda: act('sales_order', s4, 'confirm'), 409)
ok('C5 黑名单（按单位名称）禁止交易 → 不能确认', okk and '黑名单' in str(det), det)
put('sd_blacklist', bl, {'level': 'approval'})
r = act('sales_order', s4, 'confirm')
ok('C6 需审批 → 信用待批', get('sales_order', s4)['status'] == 'credit_hold', r['msg'])
act('sales_order', s4, 'approve_credit', {'reason': '老板同意'})
put('sd_blacklist', bl, {'level': 'warn', 'name': None, 'tax_no': 'TAX-T2'})
s5 = so(C2, [(M2, 2, 50)])
r = act('sales_order', s5, 'confirm')
ok('C7 按税号命中、仅提醒 → 确认并提示', get('sales_order', s5)['status'] == 'confirmed' and '黑名单' in r['msg'], r['msg'])
act('sd_blacklist', bl, 'lift', {'reason': '已结清'})
ok('C8 解除：状态 / 解除人 / 解除日期', get('sd_blacklist', bl)['status'] == 'lifted' and get('sd_blacklist', bl)['date_to'] == TODAY and get('sd_blacklist', bl)['lifted_by'])

# ───────────────────────── D 信用 ─────────────────────────
section('D 信用')
cr3 = new('sd_credit', {'customer': C3, 'limit_amt': 1000})
ok('D1 信用档案同步客户主档额度', get('customer', C3)['credit_limit'] == 1000)
x = tx(lambda c: CR.credit_of(c, C3))
ok('D2 发货口径：未交订单 = 已确认 226 + 草稿不算', abs(x['open_orders'] - 226) < 0.01 and x['basis'] == 'ship', x)
setp(sd_credit_draft='1')
ok('D3 草稿也占用：+ 草稿 113', abs(tx(lambda c: CR.credit_of(c, C3))['open_orders'] - 339) < 0.01)
setp(sd_credit_draft='0')
s6 = so(C3, [(M1, 10, 100)])
pol = rows('sd_credit_policy', grade='D')[0]          # 演示数据的 D 级政策是“严格”，先改成正常
put('sd_credit_policy', pol['id'], {'level': 'normal', 'temp_pct': 50})
new('sd_credit_rule', {'code': 'T-CR1', 'name': '超额待批', 'point': 'order', 'cond': 'over_limit', 'threshold': 0, 'act': 'hold'})
r = act('sales_order', s6, 'confirm')
ok('D4 超额（226 + 1130 > 1000）→ 信用待批', get('sales_order', s6)['status'] == 'credit_hold' and '超信用额度' in r['msg'], r['msg'])
okk, det = raises(lambda: act('sd_credit', cr3, 'temp', {'amount': 600, 'until': str(TODAY + timedelta(days=5))}), 409)
ok('D5 临时额度超过信用政策上限（50%）被拦', okk, det)
act('sd_credit', cr3, 'temp', {'amount': 500, 'until': str(TODAY + timedelta(days=5))})
x = tx(lambda c: CR.credit_of(c, C3))
ok('D6 临时额度生效：额度 1500', x['limit'] == 1500, x['limit'])
s7 = so(C3, [(M1, 1, 100)])
r = act('sales_order', s7, 'confirm')
ok('D7 额度内 → 直接确认', get('sales_order', s7)['status'] == 'confirmed', r['msg'])
tx(lambda c: db.update(c, 'sd_credit', cr3, {'temp_until': TODAY - timedelta(days=1)}, raw=True))
ok('D8 临时额度过期不算', tx(lambda c: CR.credit_of(c, C3))['limit'] == 1000)
put('sd_credit_policy', pol['id'], {'level': 'strict'})
s8 = so(C3, [(M1, 20, 100)])
okk, det = raises(lambda: act('sales_order', s8, 'confirm'), 409)
ok('D9 严格政策：超额直接禁止', okk, det)
put('sd_credit_policy', pol['id'], {'level': 'loose'})
r = act('sales_order', s8, 'confirm')
ok('D10 宽松政策：超额只提醒', get('sales_order', s8)['status'] == 'confirmed' and '超信用额度' in r['msg'], r['msg'])
put('sd_credit_policy', pol['id'], {'level': 'normal'})
setp(sd_credit_basis='receivable')
x = tx(lambda c: CR.credit_of(c, C3))
ok('D11 只算应收口径：未发订单不占用', x['exposure'] == 0, x)
setp(sd_credit_basis='invoice')
ship(s7)
x = tx(lambda c: CR.credit_of(c, C3))
ok('D12 开票口径：已发货未开票 113 单列', abs(x['parts']['shipped_uninvoiced'] - 113) < 0.01 and x['parts']['invoiced_open'] == 0, x['parts'])
setp(sd_credit_basis='ship')
act('sd_credit', cr3, 'recalc')
c3 = get('sd_credit', cr3)
ok('D13 重算：占用 / 可用 / 构成 / 状态预警（可用 < 10%）', c3['occupied'] > 1000 and c3['status'] == 'warn' and c3['breakdown'], (c3['occupied'], c3['available'], c3['status']))
act('sd_credit', cr3, 'freeze', {'reason': '测试冻结'})
new('sd_credit_rule', {'code': 'T-CR2', 'name': '冻结禁止发货', 'point': 'delivery', 'cond': 'frozen', 'act': 'block'})
did = tx(lambda c: sales.delivery_from_order(c, s8, ADMIN, wh=FGWH, only=None))
okk, det = raises(lambda: act('delivery_order', did, 'post'), 409)
ok('D14 冻结 → 不能发货', okk and '冻结' in str(det), det)
act('sd_credit', cr3, 'unfreeze')
new('sd_credit_rule', {'code': 'T-CR3', 'name': '逾期 10 天禁止发货', 'point': 'delivery', 'cond': 'overdue_days', 'threshold': 10, 'act': 'block'})
iid = tx(lambda c: core.save_doc(c, 'ar_invoice', {'customer': C3, 'invoice_date': str(TODAY - timedelta(days=40)), 'due_date': str(TODAY - timedelta(days=15)), 'opening': True,
                                                   'lines': []}, ADMIN))
tx(lambda c: db.update(c, 'ar_invoice', iid, {'amount': 100, 'tax': 13, 'total': 113, 'status': 'open', 'paid': 0}, raw=True))
okk, det = raises(lambda: act('delivery_order', did, 'post'), 409)
ok('D15 逾期 15 天 > 10 → 不能发货', okk and '逾期' in str(det), det)
ok('D16 发货口径也算期初发票', tx(lambda c: CR.credit_of(c, C3))['parts']['opening_open'] == 113)
tx(lambda c: finance.pay(c, 'ar', {'customer': C3, 'amount': 113}, ADMIN))
r = act('delivery_order', did, 'post')
ok('D17 收款后逾期清零 → 可以发货', get('delivery_order', did)['status'] == 'posted', r['msg'])

# ───────────────────────── E 价格与订单检查 ─────────────────────────
section('E 价格与订单检查')
tx(lambda c: db.update(c, 'sd_cust_profile', P1, {'grade': 'A'}, raw=True))
pr1 = new('sd_price_rule', {'code': 'T-PA', 'name': 'A 级 9 折', 'kind': 'discount', 'grade': 'A', 'value': 10, 'priority': 1})
p_ = tx(lambda c: core.sales_price(c, C1, M1, 10))
ok('E1 A 级折扣：100 → 90，来源带策略编码', abs(p_[0] - 90) < 1e-6 and 'T-PA' in p_[2], p_)
new('sd_price_rule', {'code': 'T-PQ', 'name': '100 件再减 5%', 'kind': 'discount', 'qty_from': 100, 'value': 5, 'priority': 5, 'stack': True})
ok('E2 数量叠加：≥ 100 件 90 × 0.95 = 85.5；少于不叠', abs(tx(lambda c: core.sales_price(c, C1, M1, 100))[0] - 85.5) < 1e-6 and abs(tx(lambda c: core.sales_price(c, C1, M1, 10))[0] - 90) < 1e-6)
new('sd_price_rule', {'code': 'T-PF', 'name': '乙固定价', 'kind': 'fixed', 'customer': C2, 'material': M1, 'value': 77, 'priority': 0})
ok('E3 客户 × 物料固定价', abs(tx(lambda c: core.sales_price(c, C2, M1, 1))[0] - 77) < 1e-6)
s9 = so(C1, [(M1, 10, None)])
ok('E4 订单不填单价 → 按策略取价 90', abs(lines('so_line', 'sales_order', s9)[0]['price'] - 90) < 1e-6)
new('sd_price_rule', {'code': 'T-MIN', 'name': '最低限价', 'kind': 'min_price', 'material': M1, 'value': 80})
s10 = so(C1, [(M1, 10, 70)])
ok('E5 低于最低限价（提醒模式）：能保存，行上记限价', lines('so_line', 'sales_order', s10)[0]['min_price'] == 80)
setp(sd_min_price_mode='block')
okk, det = raises(lambda: so(C1, [(M1, 10, 70)]), 409)
ok('E6 拦截模式：不能保存', okk and '最低限价' in str(det), det)
setp(sd_min_price_mode='warn')
ms = new('sd_mat_sales', {'material': M2, 'moq': 10, 'multiple': 5})
setp(sd_moq_mode='block')
okk, det = raises(lambda: so(C1, [(M2, 7, 50)]), 409)
ok('E7 最小订货量 10 / 倍数 5：7 件被拦', okk, det)
okk2, _ = raises(lambda: so(C1, [(M2, 12, 50)]), 409)
ok('E8 12 件不是 5 的倍数被拦；15 件可以', okk2 and so(C1, [(M2, 15, 50)]))
setp(sd_moq_mode='warn')
put('sd_mat_sales', ms, {'sstatus': 'stopped'})
okk, det = raises(lambda: so(C1, [(M2, 15, 50)]), 409)
ok('E9 停止销售的物料不能下单', okk and '停止销售' in str(det), det)
put('sd_mat_sales', ms, {'sstatus': 'active'})
ot_s = new('sd_order_type', {'code': 'T-SMP', 'name': '样品', 'kind': 'sample', 'credit_check': False})
put('sd_credit', cr3, {'limit_amt': 1})
s11 = so(C3, [(M1, 2, 100)], order_type=ot_s)
h = get('sales_order', s11)
r = act('sales_order', s11, 'confirm')
ok('E10 样品订单：免费（单价 0、金额 0），不查信用直接确认', h['free'] and not h['total'] and lines('so_line', 'sales_order', s11)[0]['price'] == 0 and get('sales_order', s11)['status'] == 'confirmed', (h['total'], r['msg']))
put('sd_credit', cr3, {'limit_amt': 100000})

# ───────────────────────── F 询价与报价 ─────────────────────────
section('F 询价与报价')
FG = get('material', code='SGH-450')
pb = new('sd_price_bom', {'material': FG['id'], 'scrap_pct': 0, 'overhead_pct': 10, 'margin_pct': 20})
r = act('sd_price_bom', pb, 'from_bom')
pls = lines('sd_price_bom_line', 'pbom', pb)
ok('F1 按 BOM + 工艺带出：有材料行和加工行', any(x['kind'] == 'material' for x in pls) and any(x['kind'] in ('process', 'post') for x in pls), r['msg'])
pb2 = new('sd_price_bom', {'material': M1, 'qty_basis': 2, 'scrap_pct': 10, 'overhead_pct': 10, 'margin_pct': 20})
rt = new('sd_rate', {'code': 'T-RT', 'name': '测试费率', 'kind': 'equipment', 'group': 'TG', 'rate': 50})
new('sd_price_bom_line', {'pbom': pb2, 'kind': 'material', 'material': M2, 'qty': 2})
new('sd_price_bom_line', {'pbom': pb2, 'kind': 'process', 'item': '加工', 'qty': 0.5, 'rate': rt})
act('sd_price_bom', pb2, 'calc')
b = get('sd_price_bom', pb2)
# 材料 2 × 50 = 100 × 1.1 = 110；加工 0.5 × 50 = 25；(110 + 25) × 1.1 / 2 = 74.25；报价 74.25 / 0.8 = 92.8125
ok('F2 测算公式：单件成本 74.25，建议报价 92.8125', abs(b['unit_cost'] - 74.25) < 1e-4 and abs(b['price'] - 92.8125) < 1e-4, (b['unit_cost'], b['price']))
act('sd_price_bom', pb2, 'approve')
ok('F3 审核：已审核、物料销售信息没有时不报错', get('sd_price_bom', pb2)['status'] == 'approved')
ok('F4 成本来源 = 已审核的价格 BOM', tx(lambda c: quote.cost_of(c, M1))[0] == 74.25)
sim = new('sd_quote_sim', {'pbom': pb2, 'qty_list': '100,1000', 'setup_cost': 1000, 'margin_pct': 20, 'mat_chg_pct': 10})
r = act('sd_quote_sim', sim, 'run')
sl = lines('sd_quote_sim_line', 'sim', sim)
# 材料 +10%：(2×55 ×1.1 = 121 + 25) × 1.1 / 2 = 80.3；100 件分摊 10 → 90.3 / 0.8 = 112.875
ok('F5 模拟：2 个数量档、材料涨 10% 后 100 件报 112.875、量大价低', len(sl) == 2 and abs(sl[0]['price'] - 112.875) < 1e-3 and sl[1]['price'] < sl[0]['price'], [x['price'] for x in sl])
iq = new('sd_inquiry', {'customer': C1, 'material': M1, 'qty_tiers': '50,200', 'target_price': 90})
r = act('sd_inquiry', iq, 'to_quote')
q1 = get('sd_inquiry', iq)['quotation']
ql = lines('quotation_line', 'quotation', q1)
ok('F6 询价 → 报价：2 个数量档、按价格 BOM 报 92.8125、询价状态已报价、成本毛利已测', len(ql) == 2 and abs(ql[0]['price'] - 92.8125) < 1e-4 and get('sd_inquiry', iq)['status'] == 'quoted'
   and abs(get('quotation', q1)['margin_pct'] - 20) < 0.01, (len(ql), get('quotation', q1)['margin_pct']))
okk, _ = raises(lambda: act('sd_inquiry', new('sd_inquiry', {'customer': C1, 'item_desc': '新品'}), 'to_quote'), 409)
ok('F7 新品（没有物料）不能直接报价', okk)
r = act('quotation', q1, 'new_version')
q2 = r['id']
ok('F8 新版本：第 2 版，旧版“已被取代”，询价指向新版', get('quotation', q2)['qversion'] == 2 and get('quotation', q2)['prev'] == q1 and get('quotation', q1)['status'] == 'superseded'
   and get('sd_inquiry', iq)['quotation'] == q2)
okk, _ = raises(lambda: act('quotation', q1, 'new_version'), 409)
ok('F9 已取代的版本不能再出新版本', okk)
tx(lambda c: db.update(c, 'quotation_line', lines('quotation_line', 'quotation', q2)[0]['id'], {'price': 80}, raw=True))
r = act('quotation', q2, 'cost_check')
ok('F10 成本测算：改价后毛利下降', get('quotation', q2)['margin_pct'] < 20, r['msg'])
r = act('quotation', q2, 'accept')
ok('F11 报价转订单 → 询价已成交', get('sd_inquiry', iq)['status'] == 'won' and get('quotation', q2)['sales_order'])
iq2 = new('sd_inquiry', {'customer': C1, 'material': M1})
act('sd_inquiry', iq2, 'lose', {'reason': '价格高'})
ok('F12 询价未成交（写原因）', get('sd_inquiry', iq2)['status'] == 'lost' and '价格高' in get('sd_inquiry', iq2)['remark'])

# ───────────────────────── G 合同 ─────────────────────────
section('G 合同')
k = new('sd_contract', {'customer': C2, 'ctype': 'order', 'end': str(TODAY + timedelta(days=100))})
kl1 = new('sd_contract_line', {'contract': k, 'material': M1, 'qty': 20, 'price': 100, 'tax_rate': 13})
kl2 = new('sd_contract_line', {'contract': k, 'material': M2, 'qty': 10, 'tax_rate': 13})
ok('G1 明细金额、没填单价按取价、合同金额', abs(get('sd_contract', k)['amount'] - (2260 + 10 * 50 * 1.13)) < 0.01 and get('sd_contract_line', kl2)['price'] == 50, get('sd_contract', k)['amount'])
pp1 = new('sd_pay_plan', {'contract': k, 'seq': 1, 'stage': '预付', 'ratio': 30, 'due': str(TODAY - timedelta(days=1))})
pp2 = new('sd_pay_plan', {'contract': k, 'seq': 2, 'stage': '尾款', 'ratio': 70, 'due': str(TODAY + timedelta(days=30))})
ok('G2 回款计划按比例算金额', abs(get('sd_pay_plan', pp1)['amount'] - get('sd_contract', k)['amount'] * 0.3) < 0.01)
act('sd_contract', k, 'activate')
ok('G3 生效', get('sd_contract', k)['status'] == 'active')
r = act('sd_contract', k, 'to_order', {'lines': [{'line': kl1, 'qty': 5}]})
sk = r['id']
ok('G4 按合同下单（部分）：只下 5 件，订单关联合同', len(lines('so_line', 'sales_order', sk)) == 1 and lines('so_line', 'sales_order', sk)[0]['qty'] == 5 and get('sales_order', sk)['contract'] == k)
ok('G5 执行跟踪：合同行已下单 5', get('sd_contract_line', kl1)['qty_ordered'] == 5 and get('sd_contract', k)['exec_pct'] > 0)
act('sales_order', sk, 'confirm')
dk = ship(sk)
tx(lambda c: core.save_doc(c, 'ar_invoice', {'customer': C2, 'invoice_date': str(TODAY), 'lines': [{'delivery_order': dk}]}, ADMIN))
tx(lambda c: finance.pay(c, 'ar', {'customer': C2, 'amount': 565}, ADMIN))
act('sd_contract', k, 'refresh')
kk = get('sd_contract', k)
ok('G6 发货 → 开票 → 收款：合同已回款 565', abs(kk['received'] - 565) < 0.01, kk['received'])
ok('G7 回款计划：第 1 期（已到期）部分回款 → 逾期；第 2 期未到期', get('sd_pay_plan', pp1)['status'] == 'overdue' and get('sd_pay_plan', pp1)['received'] == 565
   and get('sd_pay_plan', pp2)['status'] == 'pending', (get('sd_pay_plan', pp1)['status'], get('sd_pay_plan', pp2)['status']))
act('sd_contract', k, 'to_order')
ok('G8 再下单：剩余全部下完，执行率 100%', get('sd_contract', k)['exec_pct'] == 100 and get('sd_contract_line', kl1)['qty_ordered'] == 20)
okk, _ = raises(lambda: act('sd_contract', k, 'to_order'), 409)
ok('G9 全部下完后不能再下', okk)
act('sd_contract', k, 'terminate', {'reason': '测试'})
ok('G10 终止', get('sd_contract', k)['status'] == 'terminated')

# ───────────────────────── H 预留与可承诺 ─────────────────────────
section('H 预留与可承诺')
onhand_m2 = tx(lambda c: K.onhand(c, M2))
sa_ = so(C1, [(M2, 30, 50)])
act('sales_order', sa_, 'confirm')
r = act('sales_order', sa_, 'reserve', {'days': 3})
la = lines('so_line', 'sales_order', sa_)[0]
ok('H1 手工预留 30（在库 {:g}）：订单行已预留、到期 3 天后'.format(onhand_m2), la['qty_reserved'] == 30 and rows('sd_reserve', so_line=la['id'])[0]['expires'] == TODAY + timedelta(days=3), r['msg'])
sb = so(C3, [(M2, onhand_m2 - 20, 50)])
act('sales_order', sb, 'confirm')
db_ = tx(lambda c: sales.delivery_from_order(c, sb, ADMIN, wh=FGWH))
okk, det = raises(lambda: act('delivery_order', db_, 'post'), 409)
ok('H2 别的订单不能动用已预留的库存', okk and '预留' in str(det), det)
setp(sd_reserve_strict='0')
okk2, _ = raises(lambda: tx(lambda c: orders.check_reserved(c, get('delivery_order', db_))), 409)
ok('H3 关掉“不能动用”参数后不拦', not okk2)
setp(sd_reserve_strict='1')
ship(sa_, {la['id']: 10})
rv = rows('sd_reserve', so_line=la['id'])[0]
ok('H4 本单发货消耗预留：已发 10，剩 20', rv['qty_used'] == 10 and get('so_line', la['id'])['qty_reserved'] == 20 and rv['status'] == 'active')
tx(lambda c: db.update(c, 'sd_reserve', rv['id'], {'expires': TODAY - timedelta(days=1)}, raw=True))
n = tx(orders.expire_reserves)
ok('H5 到期释放', n >= 1 and get('sd_reserve', rv['id'])['status'] == 'expired' and get('so_line', la['id'])['qty_reserved'] == 0)
act('sales_order', sa_, 'reserve')
rv2 = rows('sd_reserve', so_line=la['id'], status='active')[0]
act('sd_reserve', rv2['id'], 'release')
ok('H6 手工释放', get('sd_reserve', rv2['id'])['status'] == 'released' and get('so_line', la['id'])['qty_reserved'] == 0)
okk, _ = raises(lambda: new('sd_reserve', {'material': M2, 'qty': 99999}), 409)
ok('H7 新建预留超过空闲库存被拦', okk)
ot_p = new('sd_order_type', {'code': 'T-PRJ', 'name': '项目', 'kind': 'project', 'reserve': True})
sc = so(C1, [(M1, 5, 100)], order_type=ot_p)
r = act('sales_order', sc, 'confirm')
ok('H8 订单类型“确认后自动预留”', lines('so_line', 'sales_order', sc)[0]['qty_reserved'] == 5 and '预留' in r['msg'], r['msg'])
sd_ = so(C1, [(M1, 100000, 100)])
put('sd_credit', cr3, {'limit_amt': 100000000})
act('sales_order', sd_, 'approve_credit', {'reason': 't'}) if get('sales_order', sd_)['status'] == 'credit_hold' else None
act('sales_order', sd_, 'confirm') if get('sales_order', sd_)['status'] == 'draft' else None
if get('sales_order', sd_)['status'] == 'credit_hold':
    act('sales_order', sd_, 'approve_credit', {'reason': 't'})
r = act('sales_order', sd_, 'atp')
ok('H9 可承诺量：要 100000 不够、给出明细', r['rows'] and not r['rows'][0]['ok'] and '可承诺' in r['text'], r['text'][:200])
r = act('sales_order', sc, 'atp')
ok('H10 预留够的行：可以按期', r['rows'][0]['ok'], r['text'][:200])
# 预留 / 可承诺的空闲库存只算合格可用（wm/usable.py）：T-SD3 在库 120 = 批次 U-1 100（其中待检 10、不良 5）+ 质量冻结批次 U-2 20 → 合格可用 85。修复前按在库 120 算。
from smartmom.wm import stockops as WS  # noqa: E402
M3 = new('material', {'code': 'T-SD3', 'name': '测试成品三', 'mtype': 'fg', 'unit': '件', 'price': 1})
tx(lambda c: (move(c, 'in', M3, 100, FGWH, lot='U-1', ref='T', who='t', reason='test'), move(c, 'in', M3, 20, FGWH, lot='U-2', ref='T', who='t', reason='test')))
tx(lambda c: (WS.change_state(c, M3, FGWH, None, 'U-1', 'good', 'qc', 10, 'T', 't'), WS.change_state(c, M3, FGWH, None, 'U-1', 'good', 'ng', 5, 'T', 't')))
new('lot_hold', {'lot': 'U-2', 'material': M3, 'reason': '测试质量冻结'})
su = so(C1, [(M3, 100, 1)])
act('sales_order', su, 'confirm')
act('sales_order', su, 'reserve')
lu = lines('so_line', 'sales_order', su)[0]
ok('H11 预留只用合格可用：要 100，在库 120 里待检 10、不良 5、质量冻结批次 20 → 只预留 85', lu['qty_reserved'] == 85, (lu['qty_reserved'], tx(lambda c: K.onhand(c, M3))))
okk, det = raises(lambda: new('sd_reserve', {'material': M3, 'qty': 1}), 409)
ok('H12 手工新建预留：合格可用已经全部预留 → 拦下', okk, det)
r = act('sales_order', su, 'atp')
ok('H13 可承诺量试算的“空闲”也按合格可用：已预留 85 + 空闲 0', r['rows'] and r['rows'][0]['reserved'] == 85 and r['rows'][0]['free'] == 0, r['rows'])
rs = [x for x in asgi('GET', '/api/sd/reserves')['json'] if x['material'] == M3]
ok('H14 预留总览：在库 120、已预留 85、空闲 0', rs and rs[0]['onhand'] == 120 and rs[0]['reserved'] == 85 and rs[0]['free'] == 0, rs)

# ───────────────────────── I 订单变更 / 取消 ─────────────────────────
section('I 订单变更 / 取消')
se = so(C1, [(M1, 10, 100)])
okk, _ = raises(lambda: new('sd_order_change', {'sales_order': se, 'reason': 'x'}), 409)
ok('I1 草稿订单不需要走变更申请', okk)
act('sales_order', se, 'confirm')
act('sales_order', se, 'reserve')
le = lines('so_line', 'sales_order', se)[0]
ch1 = new('sd_order_change', {'sales_order': se, 'so_line': le['id'], 'new_qty': 6, 'new_due': str(TODAY + timedelta(days=20)), 'new_price': 95, 'reason': '客户减量'})
r = act('sd_order_change', ch1, 'analyze')
ok('I2 影响分析：数量 / 交期 / 单价 / 预留', '新数量 6' in r['text'] and '预留' in r['text'], r['text'])
act('sd_order_change', ch1, 'submit')
okk, det = raises(lambda: act('sd_order_change', ch1, 'apply'), 409)
ok('I3a 没批准不能生效（状态检查）', okk, det)
act('sd_order_change', ch1, 'approve')
v0 = get('sales_order', se)['version'] or 1
r = act('sd_order_change', ch1, 'apply')
le2 = get('so_line', le['id'])
ok('I3 生效：数量 6 / 单价 95 / 交期、版本 + 1、多出的预留释放到 6', le2['qty'] == 6 and le2['price'] == 95 and le2['due'] == TODAY + timedelta(days=20)
   and get('sales_order', se)['version'] == v0 + 1 and le2['qty_reserved'] == 6 and get('sd_order_change', ch1)['status'] == 'applied', r['msg'])
ch2 = new('sd_order_change', {'sales_order': se, 'kind': 'cancel', 'reason': '客户取消'})
act('sd_order_change', ch2, 'submit')
act('sd_order_change', ch2, 'approve')
act('sd_order_change', ch2, 'apply')
ok('I4 整单取消（没发货）：订单已取消、预留释放', get('sales_order', se)['status'] == 'cancelled' and get('so_line', le['id'])['qty_reserved'] == 0)
sf = so(C1, [(M1, 10, 100)])
act('sales_order', sf, 'confirm')
ship(sf, {lines('so_line', 'sales_order', sf)[0]['id']: 4})
ch3 = new('sd_order_change', {'sales_order': sf, 'kind': 'cancel', 'reason': '剩下的不要了'})
act('sd_order_change', ch3, 'submit')
act('sd_order_change', ch3, 'approve')
act('sd_order_change', ch3, 'apply')
lf = lines('so_line', 'sales_order', sf)[0]
ok('I5 已部分发货：未发部分取消（数量 = 已发 4，订单已发完）', lf['qty'] == 4 and get('sales_order', sf)['status'] == 'shipped', (lf['qty'], get('sales_order', sf)['status']))
ch4 = new('sd_order_change', {'sales_order': sc, 'so_line': lines('so_line', 'sales_order', sc)[0]['id'], 'new_qty': 1, 'reason': 'x'})
act('sd_order_change', ch4, 'submit')
act('sd_order_change', ch4, 'reject', {'reason': '不同意'})
ok('I6 驳回', get('sd_order_change', ch4)['status'] == 'rejected' and '不同意' in get('sd_order_change', ch4)['impact'])

# ───────────────────────── J 签收与补发 ─────────────────────────
section('J 签收与补发')
sg = so(C1, [(M1, 6, 100)])
act('sales_order', sg, 'confirm')
dg = ship(sg)
pod = rows('sd_pod', delivery_order=dg)
ok('J1 发货过账生成签收回单（待签收，发货 6）', pod and pod[0]['status'] == 'pending' and pod[0]['qty_shipped'] == 6)
act('sd_pod', pod[0]['id'], 'sign', {'qty': 6, 'signer': '张三'})
ok('J2 无差异 → 已签收', get('sd_pod', pod[0]['id'])['status'] == 'signed')
sh_ = so(C1, [(M1, 5, 100)])
act('sales_order', sh_, 'confirm')
dh = ship(sh_)
ph = rows('sd_pod', delivery_order=dh)[0]
r = act('sd_pod', ph['id'], 'sign', {'qty': 3, 'diff_reason': 'damage'})
ri = rows('sd_reissue', pod=ph['id'])
ok('J3 有差异（破损 2）→ 有差异、自动起草免费补发单 2 件', get('sd_pod', ph['id'])['status'] == 'disputed' and get('sd_pod', ph['id'])['qty_diff'] == 2 and ri
   and lines('sd_reissue_line', 'reissue', ri[0]['id'])[0]['qty'] == 2, r['msg'])
act('sd_reissue', ri[0]['id'], 'approve')
r = act('sd_reissue', ri[0]['id'], 'ship')
nd = get('sd_reissue', ri[0]['id'])['new_delivery']
ok('J4 补发：生成发货单草稿、单价 0、补发单已生成发货', nd and get('delivery_order', nd)['status'] == 'draft' and get('delivery_order', nd)['total'] == 0
   and get('sd_reissue', ri[0]['id'])['status'] == 'shipped', r['msg'])
act('delivery_order', nd, 'post')
ok('J5 补发发货单可以过账（订单已发完不再关联）', get('delivery_order', nd)['status'] == 'posted')
rv_ = new('sd_reissue', {'customer': C1, 'source': 'other'})
okk, _ = raises(lambda: act('sd_reissue', rv_, 'approve'), 400)
act('sd_reissue', rv_, 'void')
ok('J6 没有明细不能审核；作废', okk and get('sd_reissue', rv_)['status'] == 'void')

# ───────────────────────── K 客户确认 ─────────────────────────
section('K 客户确认')
r = act('sales_order', sh_, 'send_confirm')
ok('K1 订单确认书：含单号 / 明细 / 合计，状态已发确认', get('sales_order', sh_)['code'] in r['text'] and '测试成品一' in r['text'] and get('sales_order', sh_)['cust_confirm'] == 'sent')
okk, _ = raises(lambda: act('sales_order', sh_, 'cust_confirm', {'result': 'disputed'}), 400)
act('sales_order', sh_, 'cust_confirm', {'result': 'disputed', 'note': '交期太晚'})
ok('K2 异议必须写意见；登记异议', okk and get('sales_order', sh_)['cust_confirm'] == 'disputed' and get('sales_order', sh_)['cust_confirm_note'] == '交期太晚')
okk, _ = raises(lambda: act('sales_order', so(C1, [(M1, 1, 100)]), 'send_confirm'), 409)
ok('K3 草稿订单不能发确认', okk)

# ───────────────────────── L 投诉策略 ─────────────────────────
section('L 投诉策略')
for pol_ in rows('sd_complaint_policy'):
    crud.delete_('sd_complaint_policy', pol_['id'], ADMIN)
new('sd_complaint_policy', {'severity': 'critical', 'response_h': 2, 'close_days': 3, 'auto_8d': True, 'notify_role': 'qc', 'escalate_role': 'manager'})
cm = new('complaint', {'customer': '甲', 'severity': 'critical', 'description': '测试客诉', 'qty': 1, 'received_at': str(db.clock.now() - timedelta(hours=3))[:19]})
x = get('complaint', cm)
ok('L1 按严重度定时限：响应 2 h、关闭 3 天；自动建 8D', x['response_due'] and x['close_due'] and (x['close_due'] - x['response_due']).total_seconds() == 3 * 86400 - 7200
   and x['report_8d'], (x['response_due'], x['close_due'], x['report_8d']))
n = tx(service.complaint_timeouts)
ok('L2 超过响应时限没响应 → 超时、通知升级', n >= 1 and get('complaint', cm)['overdue'])
ok('L3 每单只升级一次', tx(service.complaint_timeouts) == 0)
r = act('complaint', cm, 'respond')
ok('L4 登记响应：响应时间、提示超时', get('complaint', cm)['responded_at'] and '超过' in r['msg'], r['msg'])
cm2 = new('complaint', {'customer': '甲', 'severity': 'minor', 'description': '没有策略'})
ok('L5 没有策略的严重度：不定时限', not get('complaint', cm2)['close_due'])

# ───────────────────────── M 催收 ─────────────────────────
section('M 催收')
for r_ in rows('sd_dunning_rule'):
    put('sd_dunning_rule', r_['id'], {'status': 'disabled'})
cr2 = new('sd_credit', {'customer': C2, 'limit_amt': 100000})
d1 = new('sd_dunning_rule', {'code': 'T-D1', 'name': '提醒', 'kind': 'remind', 'day_from': 1, 'day_to': 30, 'act': 'notify_rep'})
d2 = new('sd_dunning_rule', {'code': 'T-D2', 'name': '催款函', 'kind': 'remind', 'day_from': 31, 'day_to': 60, 'act': 'letter'})
d3 = new('sd_dunning_rule', {'code': 'T-D3', 'name': '冻结', 'kind': 'remind', 'day_from': 61, 'act': 'freeze'})
inv1 = tx(lambda c: core.save_doc(c, 'ar_invoice', {'customer': C2, 'invoice_date': str(TODAY - timedelta(days=80)), 'due_date': str(TODAY - timedelta(days=45)), 'opening': True,
                                                    'invoice_no': 'T-INV-1', 'lines': []}, ADMIN))
inv2 = tx(lambda c: core.save_doc(c, 'ar_invoice', {'customer': C2, 'invoice_date': str(TODAY - timedelta(days=100)), 'due_date': str(TODAY - timedelta(days=70)), 'opening': True,
                                                    'lines': []}, ADMIN))
tx(lambda c: [db.update(c, 'ar_invoice', i, {'amount': 1000, 'tax': 130, 'total': 1130, 'status': 'open', 'paid': 0}, raw=True) for i in (inv1, inv2)])
n = tx(service.dunning)
lg1 = rows('sd_dunning_log', invoice=inv1)
lg2 = rows('sd_dunning_log', invoice=inv2)
ok('M1 逾期 45 天 → 催款函（含发票号、金额）；逾期 70 天 → 冻结信用', n >= 2 and len(lg1) == 1 and len(lg2) == 1 and lg1 and lg1[0]['act'] == 'letter' and 'T-INV-1' in lg1[0]['letter'] and lg2[0]['act'] == 'freeze'
   and get('sd_credit', cr2)['status'] == 'frozen', (n, [x['act'] for x in lg1 + lg2]))
ok('M2 同一发票同一策略只处理一次', tx(service.dunning) == 0)
act('sd_dunning_log', lg1[0]['id'], 'promise', {'promise_date': str(TODAY + timedelta(days=5)), 'note': '下周付'})
ok('M3 记录承诺付款', get('sd_dunning_log', lg1[0]['id'])['status'] == 'promised' and get('sd_dunning_log', lg1[0]['id'])['promise_date'] == TODAY + timedelta(days=5))
tx(lambda c: finance.pay(c, 'ar', {'customer': C2, 'amount': 1130, 'applies': [{'invoice': inv1, 'amount': 1130}]}, ADMIN))
tx(service.dunning)
ok('M4 收完款 → 催收记录自动“已回款”', get('sd_dunning_log', lg1[0]['id'])['status'] == 'paid')
act('sd_dunning_log', lg2[0]['id'], 'close')
ok('M5 关闭', get('sd_dunning_log', lg2[0]['id'])['status'] == 'closed')
new('sd_dunning_rule', {'code': 'T-DS', 'name': '对账', 'kind': 'statement', 'statement_day': TODAY.day, 'act': 'notify_finance'})
tx(service.dunning)
ok('M6 对账日提醒（每天一次）', tx(lambda c: db.setting(c, 'sd_stmt_' + str(rows('sd_dunning_rule', code='T-DS')[0]['id']))) == TODAY.isoformat())

# ───────────────────────── N 接口 / 实体 / 演示数据 ─────────────────────────
section('N 接口 / 实体 / 演示数据')
for path in ('/api/sd/overview', f'/api/sd/customer/{C1}', '/api/sd/credit', '/api/sd/performance?by=rep', '/api/sd/performance?by=team', '/api/sd/performance?by=region',
             '/api/sd/performance?by=channel', '/api/sd/performance?by=grade', '/api/sd/funnel', '/api/sd/due', '/api/sd/reserves', f'/api/sd/price?customer={C1}&material={M1}&qty=10',
             '/api/sd/params'):
    rr = asgi('GET', path)
    ok(f'N1 接口 {path}', rr['status'] == 200 and rr['json'] is not None, str(rr['json'])[:100])
for path in [f'/api/sd/analysis?dim={d}' for d in ('month', 'customer', 'product', 'rep', 'region', 'channel', 'grade')] + ['/api/sd/ar', '/api/sd/tracking?open_only=false']:
    rr = asgi('GET', path)
    ok(f'N1 接口 {path}', rr['status'] == 200 and rr['json'] is not None, str(rr['json'])[:100])
ok('N1 dim 不对 → 400', asgi('GET', '/api/sd/analysis?dim=x')['status'] == 400)
an = asgi('GET', '/api/sd/analysis?dim=customer')['json']
ok('N1a 客户排名：第一名排名 1、ABC = A、占比合计 100', an and an[0]['rank'] == 1 and an[0]['abc'] == 'A' and abs(sum(r['share'] for r in an) - 100) < 0.1, an[:1])
trk = {r['so']: r['stage'] for r in asgi('GET', f'/api/sd/tracking?open_only=false&customer={C1}')['json']}
ok('N1b 执行跟踪：已签收未开票 → 待开票；签收有差异 → 签收差异', trk.get(sg) == 'to_invoice' and trk.get(sh_) == 'disputed', {k: trk.get(k) for k in (sg, sh_)})
c360 = asgi('GET', f'/api/sd/customer/{C1}')['json']
ok('N2 客户 360：档案 / 信用 / 地址 / 订单 / 报价 / 询价', c360['profile'] and c360['credit'] and c360['addresses'] and c360['orders'] and c360['quotes'] and c360['inquiries'])
pr_ = asgi('GET', f'/api/sd/price?customer={C1}&material={M1}&qty=10')['json']
ok('N3 取价试算：策略、最低限价、单件成本、毛利', pr_['rules'] and pr_['min_price'] == 80 and pr_['unit_cost'] == 74.25 and pr_['margin_pct'] is not None, pr_)
fn_ = asgi('GET', '/api/sd/funnel')['json']
ok('N4 漏斗：询价 / 报价 / 版本数 / 成交率', fn_['inquiries'] >= 3 and fn_['versions'] >= 1 and fn_['win_rate'] is not None, fn_)
ok('N5 参数保存 / 未知键 400', asgi('PUT', '/api/sd/params', {'sd_reserve_days': '10'})['status'] == 200 and asgi('PUT', '/api/sd/params', {'x': 1})['status'] == 400)
for path in ('/api/sd/evaluate', '/api/sd/credit/recalc', '/api/sd/dunning/run'):
    ok(f'N6 {path}', asgi('POST', path, {})['status'] == 200)
for ent in ('sd_cust_profile', 'sd_credit', 'sd_blacklist', 'sd_inquiry', 'sd_price_bom', 'sd_quote_sim', 'sd_contract', 'sd_order_change', 'sd_pod', 'sd_dunning_log', 'sd_cust_cert'):
    x = rows(ent)[0]
    r = act(ent, x['id'], 'ai')
    ok(f'N7 AI 分析（规则版）{ent}', r.get('text'), r.get('text', '')[:60])
meta = {e['name']: e for e in asgi('GET', '/api/meta')['json']['entities']}
ok('N8 /api/meta：合同 lifecycle、签收动作表单、销售订单新动作与字段、报价单新版本动作', meta['sd_contract']['lifecycle']['field'] == 'status' and 'sign' in meta['sd_pod']['action_forms']
   and 'cust_confirm' in meta['sales_order']['action_forms'] and 'atp' in meta['sales_order']['actions'] and 'new_version' in meta['quotation']['actions']
   and any(f['name'] == 'payer' for f in meta['sales_order']['fields']))
for ent, data in (('sd_org', {'code': 'X1', 'name': 'x'}), ('sd_region', {'code': 'X1', 'name': 'x'}), ('sd_channel', {'code': 'X1', 'name': 'x'}), ('sd_team', {'code': 'X1', 'name': 'x'}),
                  ('sd_rep', {'code': 'X1', 'name': 'x'}), ('sd_order_type', {'code': 'X1', 'name': 'x'}), ('sd_delivery_method', {'code': 'X1', 'name': 'x'}),
                  ('sd_rate', {'code': 'X1', 'name': 'x', 'rate': 1}), ('sd_price_rule', {'code': 'X1', 'name': 'x', 'value': 1, 'status': 'disabled'}),
                  ('sd_credit_rule', {'code': 'X1', 'name': 'x', 'status': 'disabled'}), ('sd_address', {'customer': C3, 'name': 'x'}),
                  ('sd_partner_fn', {'customer': C3, 'func': 'notify', 'partner': C1}), ('sd_cust_cert', {'customer': C3}), ('sd_blacklist', {'name': 'zz', 'status': 'lifted'}),
                  ('sd_inquiry', {'customer': C3}), ('sd_price_bom', {'material': M2}), ('sd_contract', {'customer': C3}), ('sd_reissue', {'customer': C3}),
                  ('sd_dunning_rule', {'code': 'X1', 'name': 'x', 'status': 'disabled'}), ('sd_dunning_log', {'customer': C3}), ('sd_mat_sales', {'material': FG['id'] + 0 if not rows('sd_mat_sales', material=FG['id']) else M1})):
    try:
        if ent == 'sd_mat_sales' and rows('sd_mat_sales', material=data['material']):
            data = {'material': get('material', code='SGH-520')['id']} if not rows('sd_mat_sales', material=get('material', code='SGH-520')['id']) else None
        if data is None:
            ok(f'N9 增删改查 {ent}', True)
            continue
        i = new(ent, data)
        rr = asgi('GET', f'/api/e/{ent}?size=5')
        crud.delete_(ent, i, ADMIN)
        ok(f'N9 增删改查 {ent}', rr['status'] == 200 and not get(ent, i))
    except HTTPException as ex:
        ok(f'N9 增删改查 {ent}', False, ex.detail)
k2 = new('sd_contract', {'customer': C3})
new('sd_contract_line', {'contract': k2, 'material': M1, 'qty': 1, 'price': 1})
act('sd_contract', k2, 'activate')
okk, _ = raises(lambda: crud.delete_('sd_contract', k2, ADMIN), 400)
act('sd_contract', k2, 'terminate')
crud.delete_('sd_contract', k2, ADMIN)
ok('N10 执行中的合同不能删；终止后连明细一起删', okk and not get('sd_contract', k2) and not rows('sd_contract_line', contract=k2))
ok('N11 演示数据：档案 / 信用 / 询价 / 价格 BOM / 模拟 / 合同 / 预留 / 签收 / 补发 / 变更 / 催收', all(rows(e) for e in (
    'sd_cust_profile', 'sd_credit', 'sd_inquiry', 'sd_price_bom', 'sd_quote_sim', 'sd_contract', 'sd_reserve', 'sd_pod', 'sd_reissue', 'sd_order_change', 'sd_dunning_log', 'sd_cust_cert')))
ok('N12 新实体数', len(ENTITIES_SD) == 34, len(ENTITIES_SD))
from smartmom.sd import jobs  # noqa: E402
jobs()
ok('N13 后台作业跑一遍不报错（含每日：评估 / 交期预警）', tx(lambda c: db.setting(c, 'sd_daily')) == TODAY.isoformat())

n_ok = sum(1 for _, x in results if x)
print(f'\n{n_ok}/{len(results)} passed')
sys.exit(0 if n_ok == len(results) else 1)
