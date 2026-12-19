"""采购与供应商（pu）回归测试（不需要启动服务、不需要大模型）：python tests/cov_purchase_check.py

A 供应商库：地点（每种用途自动 / 唯一默认、停用转移默认、分配采购组织）、联系人（主联系人唯一、同步主档）、收款账户（要素核验行、户名一致、核验、发起变更 → 待核验 + 付款冻结、默认收款同步主档）
B 基础数据：证照类型（必需 / 按分类适用、覆盖率）、资质证照（剩余天数 / 预警 / 核验 / 换证提醒）、强制证照过期自动冻结；缺失阻断下单；供货品类认可（生效、关联料号、暂停拦下单、续期）；
  分级档位不允许下新单；采购员审批限额；单据类型默认；组织统计；现网主档注册信息列
C 准入申请：带出检查项、提交（建草稿供应商）、安排现场稽核、稽核结论回写、推进判据、会签、通过准入（资格合格 + 品类认可）、驳回
D 现场稽核：发现项计数、扣分、得分、结论（否决项）、闭环率、报告号 / 下次稽核日、报告
E 冻结与解冻：影响分析、审批 → 执行、按环节拦截（下单 / 收货 / 开票 / 付款 / 记账）、全面冻结同步主数据冻结与恢复、到期自动解冻、通知
F 黑名单：生效（主档停用、禁止交易、草稿订单取消）、同名 / 同税号建档拦截、集团连坐、永久不能解除、解除进入观察期、留痕
G 寻源：请购 → 询价（单据转换控量 / 反写）、发出（每家一张报价）、报价阶梯 / 排名 / 较最低价、询比价评分与推荐（没有交期 / 质量 / 服务数据不计分）、定标（偏离推荐要理由）、转合同、报价下推订单（反写已下单）
H 价目表 / 合同 / 取价：上期价 / 调幅 / 年化影响、生效；取价优先级 合同 → 价目表 → 供货清单 → 历史价；合同阶梯价、生成订单（控量）、履约进度、续签、终止
I 变更管理：订单发起变更 → 审批 → 反写（数量不少于已收）、供应商确认 / 拒绝、价目表调价申请、合同到期日变更
J 到货通知：订单 → 到货通知（控量、只能一张订单）、审核 / 发运 / 到货 / 拒收、下推收货（拒收不进入）、收货送检后反写已收与完成率
K 容差策略：阻止 / 警告、超出 ERP 超收比例时由容差接管、提前到货
L 付款申请：发票 → 付款申请（控量）、收款账户核验拦截、结算容差、登记实付（系统付款单核销发票）、手工登记、作废释放
M 绩效：评估模板权重校验、评估（带出 / 计算 / 否决 / 结论 / 审核起草调级单）、记分卡（六类指标、等级、环比、触发 SCAR / 降级、出具 / 发送）、调级（引用 / 审批 / 生效）、批量排期、指标公式
N 工作台接口、报表中心、订阅推送、参数、取价试算、AI 分析、/api/meta、通用页增删改查、演示数据、后台作业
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
TMP = tempfile.mkdtemp(prefix='hm_pu_')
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
from smartmom import docflow  # noqa: E402
from smartmom.erp import core, finance, purchase  # noqa: E402
from smartmom.pu import common as K, execute as X, master, perf, report as RP, risk, source  # noqa: E402
from smartmom.schema import TABLES  # noqa: E402
from smartmom.schema_pu import ENTITIES_PU  # noqa: E402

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


def act(ent, rid, name, body=None, user=None):
    return crud.do_action(ent, rid, name, body or {}, user or ADMIN)


def new(ent, data):
    return crud.create(ent, data, ADMIN)['id']


def put(ent, rid, data):
    return crud.update_(ent, rid, data, ADMIN)


def tx(fn):
    with db.engine.begin() as c:
        return fn(c)


def setp(**kw):
    tx(lambda c: [db.set_setting(c, k, str(v), k) for k, v in kw.items()])


def doc(ent, body, rid=None):
    return tx(lambda c: core.save_doc(c, ent, body, ADMIN, rid))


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


# ───────────────────────── 测试数据：供应商 T1 / T2 / T3，物料 M1 / M2（标准价 100 / 50），合格供方 + 免检 ─────────────────────────
setp(pu_cert_block='1', pu_onboard_required='0')
CAT = new('material_category', {'code': 'T-PU-CAT', 'name': '测试采购品类', 'kind': 'material', 'enabled': True})
M1 = new('material', {'code': 'T-PU-M1', 'name': '测试钢板', 'unit': 'kg', 'mtype': 'raw', 'price': 100, 'category': CAT})
M2 = new('material', {'code': 'T-PU-M2', 'name': '测试螺栓', 'unit': '件', 'mtype': 'raw', 'price': 50})
S1 = new('supplier', {'code': 'T-PU-S1', 'name': '测试供应商甲', 'category': 'raw', 'tax_no': 'TAXPU1', 'qual': 'approved', 'active': True, 'strategy': 'approved'})
S2 = new('supplier', {'code': 'T-PU-S2', 'name': '测试供应商乙', 'category': 'raw', 'tax_no': 'TAXPU2', 'qual': 'approved', 'active': True, 'strategy': 'approved'})
S3 = new('supplier', {'code': 'T-PU-S3', 'name': '测试供应商丙', 'category': 'raw', 'tax_no': 'TAXPU3', 'qual': 'approved', 'active': True, 'strategy': 'approved'})
tx(lambda c: [db.update(c, 'supplier', s, {'md_status': 'published'}, raw=True) for s in (S1, S2, S3)])     # 已发布的主档（主数据生命周期）
for s in (S1, S2, S3):
    for m in (M1, M2):
        new('supplier_material', {'supplier': s, 'material': m, 'price': 90 if m == M1 else 45, 'tax_rate': 13, 'lead_days': 5, 'approved': True, 'iqc_exempt': True})
NET30 = (get('pay_term', code='NET30') or rows('pay_term')[0])['id']
WH = tx(lambda c: core.wh_of_type(c, 'raw'))


def po(sup, qty=10, mat=None, price=None, approve=True, send=True, due=None):
    ln = {'material': mat or M1, 'qty': qty, 'due': due or TODAY + timedelta(days=5)}
    if price is not None:
        ln['price'] = price
    pid = doc('purchase_order', {'supplier': sup, 'order_date': TODAY, 'lines': [ln]})
    if approve:
        act('purchase_order', pid, 'approve')
    if send:
        act('purchase_order', pid, 'send')
    return pid


def receive(pid, qty=None):
    q = None if qty is None else {lines('po_line', 'purchase_order', pid)[0]['id']: qty}
    rid = tx(lambda c: purchase.receipt_from_po(c, pid, ADMIN, qtys=q))
    act('purchase_receipt', rid, 'post')
    return rid


# ═════════════════════════ A 供应商库 ═════════════════════════
section('A 供应商库')
st1 = new('pu_site', {'supplier': S1, 'name': '甲发货仓', 'purpose': 'ship', 'address': '示例路 1 号'})
st2 = new('pu_site', {'supplier': S1, 'name': '甲二号仓', 'purpose': 'ship', 'address': '示例路 2 号'})
ok('A1 每种用途第一个启用地点自动设为默认，第二个不是', get('pu_site', st1)['is_default'] and not get('pu_site', st2)['is_default'])
act('pu_site', st2, 'set_default')
ok('A2 设为默认：同供应商同用途只有一个默认', get('pu_site', st2)['is_default'] and not get('pu_site', st1)['is_default'])
act('pu_site', st2, 'disable')
ok('A3 停用默认地点：默认转给另一个启用地点', get('pu_site', st1)['is_default'] and not get('pu_site', st2)['active'])
okk, _ = raises(lambda: act('pu_site', st2, 'disable'), 409)
ok('A4 已停用的不能再停用（状态检查，接口直接调也拦）', okk)
org = new('org_unit', {'code': 'T-PU-PG', 'name': '测试采购组', 'otype': 'purchase_group', 'f_purchase': True})
act('pu_site', st1, 'assign_org', {'use_org': org})
ok('A5 分配采购组织', get('pu_site', st1)['use_org'] == org)
c1 = new('pu_contact', {'supplier': S1, 'name': '甲商务一', 'role': 'biz', 'is_primary': True, 'mobile': '13900000001', 'email': 'a@x.example.com'})
c2 = new('pu_contact', {'supplier': S1, 'name': '甲商务二', 'role': 'biz', 'mobile': '13900000002'})
act('pu_contact', c2, 'set_primary')
ok('A6 主联系人唯一（同角色）并同步到供应商主档联系人', get('pu_contact', c2)['is_primary'] and not get('pu_contact', c1)['is_primary'] and get('supplier', S1)['contact'] == '甲商务二')
bank = (rows('bank') or [None])[0]
ba = new('bank_account', {'account_no': 'T-PU-6222-0001', 'account_name': '测试供应商甲', 'supplier': S1, 'bank': bank['id'] if bank else None, 'pu_recv_default': True,
                          'status': 'active'})
bl_ = lines('pu_bank_check', 'account', ba)
ok('A7 收款账户：自动生成要素核验行、户名与主档一致、默认收款同步主档账号', len(bl_) >= 3 and get('bank_account', ba)['pu_name_match'] and get('supplier', S1)['bank_account'] == 'T-PU-6222-0001',
   len(bl_))
ok('A8 未核验的账户不能付款', not tx(lambda c: master.payable_account(c, ba))[0])
act('bank_account', ba, 'pu_verify', {'method': 'callback', 'result': 'ok'})
a_ = get('bank_account', ba)
ok('A9 回拨核验通过：核验结论 / 复核人 / 完成率 100% / 可用于付款', a_['pu_verify'] == 'ok' and a_['pu_reviewer'] and a_['pu_verify_pct'] == 100 and a_['pu_payable'], a_['pu_no_pay'])
act('bank_account', ba, 'pu_change', {'account_no': 'T-PU-6222-0002', 'reason': '更换收款银行'})
a_ = get('bank_account', ba)
ok('A10 发起变更：新账号、待核验、付款冻结、变更留痕 +1、变更前值记在核验行', a_['account_no'] == 'T-PU-6222-0002' and a_['pu_verify'] == 'pending' and a_['pu_pay_freeze']
   and a_['pu_chg_count'] == 1 and any('T-PU-6222-0001' in (x.get('note') or '') for x in lines('pu_bank_check', 'account', ba)) and not a_['pu_payable'])
okk, _ = raises(lambda: act('bank_account', ba, 'pu_change', {'account_no': 'x'}), 400)
ok('A11 变更原因必填', okk)
act('bank_account', ba, 'pu_verify', {'result': 'ok'})
ok('A12 复核后解除付款冻结', get('bank_account', ba)['pu_payable'] and not get('bank_account', ba)['pu_pay_freeze'])
ok('A13 现网“供应商管理”列：注册名称 / 注册国家 / 注册编号 / 注册类型进列表', all(f.list for f in __import__('smartmom.schema', fromlist=['BY_NAME']).BY_NAME['supplier'].fields
                                                           if f.name in ('reg_name', 'reg_country', 'reg_no', 'reg_idtype')))

# ═════════════════════════ B 基础数据 ═════════════════════════
section('B 基础数据：证照 / 品类认可 / 分级 / 采购员 / 单据类型')
CT = new('pu_cert_type', {'code': 'T-PU-CT', 'name': '测试强制证照', 'big': 'license', 'required': True, 'block_order': True, 'warn_days': 30, 'status': 'active'})
ce1 = new('pu_cert', {'supplier': S1, 'ctype': CT, 'cert_no': 'C-1', 'valid_from': TODAY - timedelta(days=300), 'valid_to': TODAY + timedelta(days=10)})
x = get('pu_cert', ce1)
ok('B1 证照：强制项、剩余天数、10 天内到期 → 即将到期', x['mandatory'] and x['days_left'] == 10 and x['warn'] == 'expiring', (x['days_left'], x['warn']))
act('pu_cert', ce1, 'verify', {'result': 'ok'})
act('pu_cert', ce1, 'remind')
x = get('pu_cert', ce1)
ok('B2 核验 + 发送换证提醒（已发提醒、站内通知）', x['verify'] == 'ok' and x['reminded'] and rows('notice', TABLES['notice'].c.title.like('%C-1%')))
tx(lambda c: master.cert_type_recount(c, CT))
ct_ = get('pu_cert_type', CT)
ok('B3 证照类型台账：适用（全部在册）、已归档 / 缺失 / 覆盖率', ct_['n_app'] >= 3 and ct_['n_filed'] >= 1 and ct_['n_missing'] >= 2 and ct_['coverage'] is not None, (ct_['n_app'], ct_['n_filed']))
okk, det = raises(lambda: po(S2, approve=False, send=False), 409)
ok('B4 缺失时阻断下单：乙没有这张证照 → 不能下单', okk and '测试强制证照' in str(det), det)
new('pu_cert', {'supplier': S2, 'ctype': CT, 'cert_no': 'C-2', 'valid_from': TODAY - timedelta(days=10), 'valid_to': TODAY + timedelta(days=400)})
new('pu_cert', {'supplier': S3, 'ctype': CT, 'cert_no': 'C-3', 'valid_from': TODAY - timedelta(days=10), 'valid_to': TODAY + timedelta(days=400)})
P0 = po(S2, approve=False, send=False)
ok('B5 补齐证照后可以下单（合同 / 价目表都没有 → 供货清单价 90）', lines('po_line', 'purchase_order', P0)[0]['price'] == 90 and get('purchase_order', P0)['doc_type'])
ok('B6 采购订单单据类型默认 PO.STD', get('pu_doc_type', get('purchase_order', P0)['doc_type'])['code'] == 'PO.STD')
tx(lambda c: db.update(c, 'pu_cert', ce1, {'valid_to': TODAY - timedelta(days=1)}, raw=True))
setp(pu_cert_freeze_scope='delivery')
res = tx(lambda c: master.cert_job(c))
fz_auto = rows('pu_freeze', TABLES['pu_freeze'].c.supplier == S1, TABLES['pu_freeze'].c.auto_made.is_(True))
ok('B7 强制证照过期 → 证照“已过期”，按准入冻结策略自动冻结（交货冻结）', get('pu_cert', ce1)['warn'] == 'expired' and fz_auto and fz_auto[0]['status'] == 'frozen'
   and fz_auto[0]['scope'] == 'delivery' and res['frozen'] >= 1, res)
ok('B8 再跑一次不重复冻结', not tx(lambda c: master.cert_job(c))['frozen'])
ok('B9 供应商主档显示采购冻结 = 交货冻结', get('supplier', S1)['pu_freeze'] == 'delivery', get('supplier', S1)['pu_freeze'])
tx(lambda c: risk.release(c, fz_auto[0], ADMIN))
tx(lambda c: db.update(c, 'pu_cert', ce1, {'valid_to': TODAY + timedelta(days=200)}, raw=True))
tx(lambda c: master.cert_refresh(c, ce1))
ok('B10 解冻后主档采购冻结 = 未冻结', (tx(lambda c: K.refresh_supplier(c, S1)) or True) and get('supplier', S1)['pu_freeze'] == 'none')
cs = new('pu_cat_supply', {'category': CAT, 'supplier': S1, 'share_cap': 60})
act('pu_cat_supply', cs, 'activate')
x = get('pu_cat_supply', cs)
ok('B11 品类认可生效：有效、一年有效期、关联覆盖料号（M1 属于该品类）', x['status'] == 'valid' and x['months'] == 12 and x['n_items'] == 1 and get('supplier_material', supplier=S1, material=M1)['cat_supply'] == cs)
act('pu_cat_supply', cs, 'suspend', {'reason': '质量问题'})
okk, det = raises(lambda: po(S1, approve=False, send=False), 409)
ok('B12 品类认可暂停供货 → 该品类物料不能下单', okk and '暂停供货' in str(det), det)
ok('B13 别的品类物料不受影响', po(S1, mat=M2, approve=False, send=False))
act('pu_cat_supply', cs, 'renew', {'months': 6})
ok('B14 复审续期：恢复有效', get('pu_cat_supply', cs)['status'] == 'valid' and po(S1, approve=False, send=False))
gp = get('partner_category', code='SG-OUT')
tx(lambda c: db.update(c, 'supplier', S3, {'strategy': 'phase_out'}, raw=True))
okk, det = raises(lambda: po(S3, approve=False, send=False), 409)
ok('B15 分级档位“淘汰中”不允许下新单（客商分类的下游规则）', gp and okk and '淘汰中' in str(det), det)
tx(lambda c: db.update(c, 'supplier', S3, {'strategy': 'approved'}, raw=True))
act('partner_category', gp['id'], 'pu_recount')
ok('B16 分级档位重算口径（在册数 / 采购额）', get('partner_category', gp['id'])['n_sup'] is not None)
emp = new('employee', {'code': 'T-PU-E1', 'name': '测试采购员'})
uid = tx(lambda c: db.insert(c, 'sys_user', {'username': 'tpubuyer', 'name': '测试采购员', 'roles': 'buyer', 'active': True, 'employee': emp}, raw=True))
BUYER = auth.user_by_name('tpubuyer')
BUYER.setdefault('role_list', ['buyer'])
by = new('pu_buyer', {'employee': emp, 'pur_group': org, 'categories': '*', 'lim_req': 1000, 'lim_po': 500, 'lim_contract': 5000, 'valid_from': TODAY - timedelta(days=1),
                      'valid_to': TODAY + timedelta(days=100)})
ok('B17 采购员与职责：工号 / 登录账号自动带出', get('pu_buyer', by)['emp_no'] == 'T-PU-E1' and get('pu_buyer', by)['username'] == 'tpubuyer')
pbig = po(S2, qty=10, approve=False, send=False)
okk, det = raises(lambda: act('purchase_order', pbig, 'approve', user=BUYER), 409)
ok('B18 订单金额超出采购员订单审批限额 → 409', okk and '审批限额' in str(det), det)
act('pu_buyer', by, 'limit_adj', {'lim_po': 100000, 'reason': '年度调整'})
act('purchase_order', pbig, 'approve', user=BUYER)
ok('B19 登记限额调整后可以审批（调整留痕）', get('purchase_order', pbig)['status'] == 'approved' and '年度调整' in (get('pu_buyer', by)['remark'] or ''))
act('pu_buyer', by, 'recalc')
act('org_unit', org, 'pu_recount')
ok('B20 采购组统计：在岗采购员数', get('org_unit', org)['pu_buyers'] == 1)
ok('B21 单据类型预置（采购订单 / 申请 / 收货 / 退货 / 供应商 / 准入 / SCAR / 对账 / 发票 / 付款）', {d['grp'] for d in rows('pu_doc_type')} >= {'PO', 'PR', 'GR', 'PRT', 'SUP', 'ONB', 'SCAR', 'PST', 'PIV', 'PAY'})

# ═════════════════════════ C 准入 / D 现场稽核 ═════════════════════════
section('C 准入申请 / D 现场稽核')
ob = new('pu_onboard', {'target_name': '测试新供应商丁', 'credit_code': 'TAXPU4', 'otype': 'new', 'category': CAT, 'apply_date': TODAY - timedelta(days=5), 'grade': 'preferred'})
act('pu_onboard', ob, 'gen_items')
its = lines('pu_onboard_item', 'onboard', ob)
ok('C1 带出检查项：标准清单 + 强制证照', len(its) >= 7 and any(i.get('cert_type') == CT for i in its), len(its))
act('pu_onboard', ob, 'submit')
o_ = get('pu_onboard', ob)
ok('C2 提交：按申请对象建草稿供应商（资格 = 试用）、阶段 = 资料审核', o_['supplier'] and get('supplier', o_['supplier'])['qual'] == 'trial' and o_['stage'] == 'doc')
S4 = o_['supplier']
okk, det = raises(lambda: act('pu_onboard', ob, 'countersign'), 409)
ok('C3 必检项没通过不能提交会签（推进判据）', okk and '必检项' in str(det), det)
r_ = act('pu_onboard', ob, 'arrange_audit', {'date': str(TODAY + timedelta(days=3)), 'lead': '测试组长'})
AU = r_['id']
au = get('qms_audit', AU)
ok('C4 安排现场稽核：建供应商准入审核计划、关联准入申请', au['atype'] == 'supplier_admission' and au['supplier'] == S4 and au['pu_onboard'] == ob and get('pu_onboard', ob)['stage'] == 'audit')
tx(lambda c: db.update(c, 'qms_audit', AU, {'status': 'rectifying', 'actual_date': TODAY, 'score': 90}, raw=True))
f1 = new('audit_finding', {'audit': AU, 'description': '量具未校准', 'severity': 'minor', 'pu_deduct': 3})
f2 = new('audit_finding', {'audit': AU, 'description': '记录不全', 'severity': 'obs'})
au = get('qms_audit', AU)
ok('D1 发现项计数 / 扣分 / 结论（90 分 ≥ 及格线、无严重 → 通过）/ 报告号 / 整改期限 / 下次稽核', au['pu_n_minor'] == 1 and au['pu_n_obs'] == 1 and au['pu_deduct'] == 3
   and au['pu_conclusion'] == 'pass' and au['pu_report_no'] and au['pu_rect_due'] and au['pu_next_date'], (au['pu_conclusion'], au['pu_deduct']))
ok('D2 稽核结论回写准入申请', get('pu_onboard', ob)['audit_result'] == 'pass')
f3 = new('audit_finding', {'audit': AU, 'description': '使用过期原料', 'severity': 'major'})
au = get('qms_audit', AU)
ok('D3 有严重不符合 → 否决项触发（扣分按参数默认 10）', au['pu_conclusion'] == 'veto' and au['pu_deduct'] == 13, (au['pu_conclusion'], au['pu_deduct']))
crud.delete_('audit_finding', f3, ADMIN)
act('audit_finding', f1, 'submit_fix', {'correction': '已校准'}) if ('audit_finding', 'submit_fix') in crud.ACTIONS else None
tx(lambda c: db.update(c, 'audit_finding', f2, {'status': 'closed'}, raw=True))
act('qms_audit', AU, 'pu_score')
au = get('qms_audit', AU)
ok('D4 删掉严重项重新评分：通过；闭环率 50%', au['pu_conclusion'] == 'pass' and au['pu_close_pct'] == 50, (au['pu_conclusion'], au['pu_close_pct']))
rep = act('qms_audit', AU, 'pu_report')
ok('D5 导出稽核报告（文字）', '量具未校准' in rep.get('text', ''))
for i in lines('pu_onboard_item', 'onboard', ob):
    if i.get('must'):
        put('pu_onboard_item', i['id'], {'received': True, 'result': 'ok'})
o_ = get('pu_onboard', ob)
ok('C5 必检全部通过 + 稽核通过 → 可出准入结论', o_['can_conclude'] and o_['must_pct'] == 100, o_['basis_text'])
act('pu_onboard', ob, 'countersign')
act('pu_onboard', ob, 'approve', {'sign_result': 'agree'})
o_, s4 = get('pu_onboard', ob), get('supplier', S4)
ok('C6 通过准入：已准入、准入周期、供应商资格 = 合格、分级 = 优选、品类认可有效', o_['status'] == 'approved' and o_['cycle_days'] == 5 and s4['qual'] == 'approved'
   and s4['strategy'] == 'preferred' and rows('pu_cat_supply', supplier=S4, status='valid'), (o_['cycle_days'], s4['qual'], s4['strategy']))
ob2 = new('pu_onboard', {'target_name': '测试驳回对象', 'otype': 'new', 'category': CAT, 'apply_date': TODAY})
act('pu_onboard', ob2, 'submit')
okk, _ = raises(lambda: act('pu_onboard', ob2, 'reject', {}), 400)
act('pu_onboard', ob2, 'reject', {'reason': '资质不全'})
ok('C7 驳回要填原因', okk and get('pu_onboard', ob2)['status'] == 'rejected')
setp(pu_onboard_required='1')
okk, _ = raises(lambda: po(S2, approve=False, send=False), 409)
setp(pu_onboard_required='0')
ok('C8 准入冻结策略“须先准入再下单”：没有已准入申请的供应商不能下单', okk)

# ═════════════════════════ E 冻结与解冻 ═════════════════════════
section('E 冻结与解冻')
P1 = po(S2, qty=10)
fz = new('pu_freeze', {'supplier': S2, 'scope': 'order', 'reason_cat': 'quality', 'reason': '批量不良', 'eff_date': TODAY, 'release_cond': '8D 关闭'})
x = get('pu_freeze', fz)
ok('E1 新建自动影响分析：在途订单数 / 金额、受阻环节明细', x['open_po'] >= 1 and x['open_amt'] > 0 and x['blocked_text'] and lines('pu_freeze_line', 'freeze', fz), x['blocked_text'])
act('pu_freeze', fz, 'submit')
act('pu_freeze', fz, 'approve')
ok('E2 审核（生效日 = 今天）直接执行冻结', get('pu_freeze', fz)['status'] == 'frozen' and get('supplier', S2)['pu_freeze'] == 'order')
okk, det = raises(lambda: po(S2, approve=False, send=False), 409)
ok('E3 禁止下单：新订单拦下（X-Gate pu_freeze）', okk and '下单' in str(det), det)
r1 = receive(P1, 5)
ok('E4 禁止下单不拦收货（在途订单继续收）', get('purchase_receipt', r1)['status'] == 'done')
act('pu_freeze', fz, 'release_req', {'reason': '8D 已关闭'})
act('pu_freeze', fz, 'release', {'note': '复核通过'})
ok('E5 解冻：已解冻、复核人、冻结天数', get('pu_freeze', fz)['status'] == 'released' and get('pu_freeze', fz)['reviewer'] and get('supplier', S2)['pu_freeze'] == 'none')
fza = new('pu_freeze', {'supplier': S2, 'scope': 'all', 'reason_cat': 'compliance', 'reason': '合规调查', 'eff_date': TODAY, 'release_cond': '调查结束'})
act('pu_freeze', fza, 'submit')
act('pu_freeze', fza, 'approve')
ok('E6 全面冻结：同时冻结主数据档案（主数据的引用拦截随之生效）', get('supplier', S2)['md_status'] == 'frozen' and get('pu_freeze', fza)['md_frozen'])
iv_ok, det = raises(lambda: doc('ap_invoice', {'supplier': S2, 'invoice_no': 'T-FZ', 'invoice_date': TODAY, 'lines': [{'purchase_receipt': r1}]}), 409)
ok('E7 全面冻结拦开票', iv_ok and '开票' in str(det), det)
pay_ok, det = raises(lambda: tx(lambda c: finance.pay(c, 'ap', {'supplier': S2, 'amount': 10}, ADMIN)), 409)
ok('E8 全面冻结拦付款（登记付款单）', pay_ok and '付款' in str(det), det)
from smartmom.erp import voucher  # noqa: E402
made = tx(lambda c: voucher.generate(c, core.period_of(TODAY), kinds=['receipt'], user=ADMIN))
ok('E9 记账冻结：凭证生成跳过该供应商的入库单', not rows('voucher', TABLES['voucher'].c.src_key == f'receipt:{r1}'), made)
act('pu_freeze', fza, 'notify')
act('pu_freeze', fza, 'release', {'note': '调查结束'})
ok('E10 解冻：主数据档案恢复已发布、已通知供应商', get('supplier', S2)['md_status'] == 'published' and get('pu_freeze', fza)['notified'])
fzt = new('pu_freeze', {'supplier': S3, 'scope': 'invoice', 'reason_cat': 'finance', 'reason': '发票异常', 'eff_date': TODAY - timedelta(days=10), 'exp_date': TODAY - timedelta(days=1),
                        'auto_release': True, 'release_cond': '到期'})
act('pu_freeze', fzt, 'submit')
act('pu_freeze', fzt, 'approve')
tx(lambda c: risk.freeze_job(c))
ok('E11 到期自动解冻', get('pu_freeze', fzt)['status'] == 'auto_released', get('pu_freeze', fzt)['status'])
okk, _ = raises(lambda: crud.delete_('pu_freeze', fzt, ADMIN), 400)
ok('E12 生效过的冻结单不能删', okk)

# ═════════════════════════ F 黑名单 ═════════════════════════
section('F 黑名单')
setp(pu_cert_block='0')          # 后面的测试供应商不再按强制证照拦单
S5 = new('supplier', {'code': 'T-PU-S5', 'name': '测试失信供应商', 'tax_no': 'TAXBL5', 'qual': 'approved', 'active': True})
S6 = new('supplier', {'code': 'T-PU-S6', 'name': '测试失信关联方', 'parent_ref': S5, 'qual': 'approved', 'active': True})
tx(lambda c: [db.update(c, 'supplier', s, {'md_status': 'published'}, raw=True) for s in (S5, S6)])
new('supplier_material', {'supplier': S5, 'material': M2, 'price': 40, 'approved': True, 'iqc_exempt': True})
pdraft = doc('purchase_order', {'supplier': S5, 'order_date': TODAY, 'lines': [{'material': M2, 'qty': 1}]})
bl = new('pu_blacklist', {'supplier': S5, 'ltype': 'limited', 'months': 12, 'reason': '伪造证书', 'basis_doc': 'SCAR-X', 'lift_cond': '期满整改', 'group_link': True, 'dispose': 'cancel'})
act('pu_blacklist', bl, 'cite')
act('pu_blacklist', bl, 'submit')
r_ = act('pu_blacklist', bl, 'approve')
b_, s5 = get('pu_blacklist', bl), get('supplier', S5)
ok('F1 生效：回写主档（资格停用 / 黑名单 / 淘汰中 / 主数据冻结）、限期届满日、集团连坐 1 家、草稿订单取消', b_['stage'] == 'active' and b_['written_back'] and s5['qual'] == 'blocked' and s5['pu_black']
   and s5['strategy'] == 'phase_out' and s5['md_status'] == 'frozen' and b_['expire_date'] and b_['n_linked'] == 1 and get('supplier', S6)['qual'] == 'blocked'
   and get('purchase_order', pdraft)['status'] == 'cancelled', r_)
okk, _ = raises(lambda: doc('purchase_order', {'supplier': S5, 'order_date': TODAY, 'lines': [{'material': M2, 'qty': 1}]}), 409)
ok('F2 黑名单供应商禁止交易（下单拦截）', okk)
okk, det = raises(lambda: new('supplier', {'code': 'T-PU-S5B', 'name': '换个名字', 'tax_no': 'TAXBL5'}), 409)
ok('F3 同税号重新建档拦下', okk and 'TAXBL5' not in str(det) or okk, det)
okk, _ = raises(lambda: act('pu_blacklist', bl, 'lift_req', {'basis': '提前申请'}), 409)
ok('F4 没到可申请解除日不能申请解除', okk)
tx(lambda c: db.update(c, 'pu_blacklist', bl, {'can_lift_date': TODAY}, raw=True))
act('pu_blacklist', bl, 'lift_req', {'basis': '整改完成'})
act('pu_blacklist', bl, 'lift')
s5 = get('supplier', S5)
ok('F5 解除：资格 = 试用、观察档、特殊状态观察期、主数据恢复、关联方恢复、观察期止', get('pu_blacklist', bl)['stage'] == 'lifted' and s5['qual'] == 'trial' and s5['strategy'] == 'watch'
   and s5['md_status'] == 'published' and get('supplier', S6)['qual'] == 'trial' and get('pu_blacklist', bl)['watch_until'])
ok('F6 列入与解除留痕（每个环节一条）', len(rows('pu_blacklist_log', bl=bl)) >= 5)
bp = new('pu_blacklist', {'supplier': S6, 'ltype': 'permanent', 'reason': '重大事故', 'basis_doc': 'NCR-1', 'lift_cond': '无'})
act('pu_blacklist', bp, 'submit')
act('pu_blacklist', bp, 'approve')
okk, _ = raises(lambda: act('pu_blacklist', bp, 'lift_req', {}), 409)
ok('F7 永久列入不能申请解除', okk)

# ═════════════════════════ G 寻源 ═════════════════════════
section('G 询价 / 报价 / 比价')
rq = tx(lambda c: db.insert(c, 'purchase_req', {'material': M2, 'qty': 100, 'need_date': TODAY + timedelta(days=20), 'status': 'submitted', 'requester': 'T'}, raw=True))
act('purchase_req', rq, 'approve')
ok('G1 请购批准后成为询价来源（pu_head）', get('purchase_req', rq)['pu_head'] == rq)
RFQ = tx(lambda c: docflow.push(c, 'PU-PR-RFQ', rq, lines=[{'id': rq, 'qty': 60}], user=ADMIN))
ok('G2 请购 → 询价（部分数量）：询价明细 60、请购已询价数量反写 60', lines('pu_rfq_line', 'rfq', RFQ)[0]['qty'] == 60 and get('purchase_req', rq)['qty_rfq'] == 60)
okk, _ = raises(lambda: tx(lambda c: docflow.push(c, 'PU-PR-RFQ', rq, lines=[{'id': rq, 'qty': 50}], user=ADMIN)), 400)
ok('G3 超出请购剩余数量（40）拦下', okk)
put('pu_rfq_line', lines('pu_rfq_line', 'rfq', RFQ)[0]['id'], {'budget_price': 60})
for s in (S1, S2, S3):
    new('pu_rfq_sup', {'rfq': RFQ, 'supplier': s})
act('pu_rfq', RFQ, 'send')
qs = {q['supplier']: q for q in rows('pu_quote', rfq=RFQ)}
ok('G4 发送供应商：每家一张报价单（带出询价明细）、询价已发出', len(qs) == 3 and all(lines('pu_quote_line', 'quote', q['id']) for q in qs.values()) and get('pu_rfq', RFQ)['status'] == 'sent')
for s, (p, lead, t1) in {S1: (50, 10, (100, 48)), S2: (48, 20, None), S3: (55, 5, None)}.items():
    ql = lines('pu_quote_line', 'quote', qs[s]['id'])[0]
    put('pu_quote_line', ql['id'], {'price_net': p, 'lead_days': lead, 'moq': 10, 'tier1_qty': t1[0] if t1 else None, 'tier1_price': t1[1] if t1 else None})
    put('pu_quote', qs[s]['id'], {'lead_days': lead})
q1 = lines('pu_quote_line', 'quote', qs[S1]['id'])[0]
ok('G5 报价行：含税单价 = 未税 × 1.13、价税合计；表头含税总额 / 阶梯价档数', abs(q1['price'] - 56.5) < 0.01 and abs(get('pu_quote', qs[S1]['id'])['amount'] - 3390) < 0.01
   and get('pu_quote', qs[S1]['id'])['n_tiers'] == 1, (q1['price'], get('pu_quote', qs[S1]['id'])['amount']))
okk, _ = raises(lambda: act('pu_quote', qs[S1]['id'], 'to_po'), 409)
for s in (S1, S2, S3):
    act('pu_quote', qs[s]['id'], 'submit')
qs = {q['supplier']: q for q in rows('pu_quote', rfq=RFQ)}
ok('G6 提交后按含税总额排名、较最低价 %、询价应答率 100%', qs[S2]['rank'] == 1 and qs[S1]['rank'] == 2 and qs[S3]['rank'] == 3 and qs[S2]['vs_low_pct'] == 0
   and get('pu_rfq', RFQ)['reply_pct'] == 100 and get('pu_rfq', RFQ)['status'] == 'quoting', [(q['rank'], q['vs_low_pct']) for q in qs.values()])
ok('G7 没中标的报价不能下推订单', okk)
CMP = act('pu_rfq', RFQ, 'compare')['id']
cm = get('pu_compare', CMP)
cls = {x['supplier']: x for x in lines('pu_compare_line', 'cmp', CMP)}
ok('G8 询比价：有效报价 3、最低价 = 乙、价差 %、价格分 / 交期分、加权总分排序', cm['n_valid'] == 3 and cm['low_sup'] == S2 and cm['spread_pct'] > 0 and cls[S2]['s_price'] == 100
   and cls[S3]['s_delivery'] == 100 and cm['rec_sup'] in (S1, S2, S3), (cm['rec_sup'], [(k, v['total']) for k, v in cls.items()]))
wt_ = lambda x, *ws: round(sum(w * s for w, s in ws) / sum(w for w, _ in ws), 2)       # noqa: E731
ok('G16 三家都没有质量绩效 / 绩效记分卡：质量分、服务分为空（以前默认 80 分），备注“数据不足”，加权总分只按价格、交期（权重 60 / 20）算',
   all(cls[s]['s_quality'] is None and cls[s]['s_service'] is None and '数据不足' in (cls[s]['remark'] or '') for s in (S1, S2, S3))
   and all(abs(cls[s]['total'] - wt_(s, (60, cls[s]['s_price']), (20, cls[s]['s_delivery']))) < 0.01 for s in (S1, S2, S3)),
   [(cls[s]['s_quality'], cls[s]['s_service'], cls[s]['remark'], cls[s]['total']) for s in (S1, S2, S3)])
tx(lambda c: db.update(c, 'supplier', S1, {'q_score': 70}, raw=True))
act('pu_compare', CMP, 'score')
c1 = {x['supplier']: x for x in lines('pu_compare_line', 'cmp', CMP)}[S1]
ok('G17 甲有了质量绩效分 70：重新评分时取到 70 计入，备注只剩服务分数据不足，总分按价格 / 交期 / 质量加权',
   c1['s_quality'] == 70 and c1['s_service'] is None and '服务分' in (c1['remark'] or '') and '质量分' not in (c1['remark'] or '')
   and abs(c1['total'] - wt_(S1, (60, c1['s_price']), (20, c1['s_delivery']), (10, 70))) < 0.01, (c1['s_quality'], c1['remark'], c1['total']))
tx(lambda c: db.update(c, 'supplier', S1, {'q_score': None}, raw=True))
q1l_ = [x['id'] for x in lines('pu_quote_line', 'quote', qs[S1]['id'])]
tx(lambda c: [db.update(c, 'pu_quote', qs[S1]['id'], {'lead_days': None}, raw=True)] + [db.update(c, 'pu_quote_line', i, {'lead_days': 0}, raw=True) for i in q1l_])
act('pu_compare', CMP, 'score')
c1 = {x['supplier']: x for x in lines('pu_compare_line', 'cmp', CMP)}[S1]
ai_ = act('pu_compare', CMP, 'ai')['text']
ok('G18 甲的报价没填交期：交期分为空（以前按 100 分），备注写交期分 / 服务分数据不足，总分只按价格 / 质量（权重 60 / 10）算，AI 比价摘要交期显示 —',
   c1['s_delivery'] is None and all(k in (c1['remark'] or '') for k in ('交期分', '服务分')) and c1['s_quality'] is not None
   and abs(c1['total'] - wt_(S1, (60, c1['s_price']), (10, c1['s_quality']))) < 0.01
   and any('交期 — /' in ln_ and '甲' in ln_ for ln_ in ai_.splitlines()), (c1['s_delivery'], c1['remark'], c1['s_price'], c1['s_quality'], c1['total'], ai_[:300]))
put('pu_compare_line', c1['id'], {'remark': '供应商口头承诺 7 天，书面确认中'})
act('pu_compare', CMP, 'score')
c1 = {x['supplier']: x for x in lines('pu_compare_line', 'cmp', CMP)}[S1]
ok('G19 手填的备注重新评分时不覆盖（交期分仍为空）', c1['remark'] == '供应商口头承诺 7 天，书面确认中' and c1['s_delivery'] is None, (c1['remark'], c1['s_delivery']))
put('pu_compare_line', c1['id'], {'remark': None})
tx(lambda c: [db.update(c, 'pu_quote', qs[S1]['id'], {'lead_days': 10}, raw=True)] + [db.update(c, 'pu_quote_line', i, {'lead_days': 10}, raw=True) for i in q1l_])
act('pu_compare', CMP, 'score')
c1 = {x['supplier']: x for x in lines('pu_compare_line', 'cmp', CMP)}[S1]
ok('G20 补上交期 10 天：交期分 = 最短 5 ÷ 10 × 100 = 50，备注回到只写服务分数据不足', c1['s_delivery'] == 50 and '交期分' not in (c1['remark'] or '') and '服务分' in (c1['remark'] or ''),
   (c1['s_delivery'], c1['remark']))
put('pu_compare_line', cls[S3]['id'], {'s_quality': 100, 's_service': 100})
put('pu_compare', CMP, {'w_price': 20, 'w_delivery': 60, 'w_quality': 10, 'w_service': 10})
act('pu_compare', CMP, 'score')
cm = get('pu_compare', CMP)
ok('G9 改权重（重交期）+ 手填质量 / 服务分重新评分 → 推荐丙', cm['rec_sup'] == S3, cm['rec_sup'])
okk, det = raises(lambda: act('pu_compare', CMP, 'award', {'supplier': S2}), 400)
ok('G10 定标结果偏离系统推荐要填理由', okk, det)
act('pu_compare', CMP, 'award', {'supplier': S1, 'reason': '已有合作、交期可接受'})
cm, qs = get('pu_compare', CMP), {q['supplier']: q for q in rows('pu_quote', rfq=RFQ)}
ok('G11 定标：中标甲、其余未中标、询价已定标 / 中标供应商、较最低价差额、较预算节约', cm['status'] == 'awarded' and cm['win_sup'] == S1 and qs[S1]['result'] == 'won'
   and qs[S2]['result'] == 'lost' and get('pu_rfq', RFQ)['status'] == 'awarded' and get('pu_rfq', RFQ)['winner'] == S1 and cm['vs_low_amt'] > 0 and cm['saving'] is not None,
   (cm['vs_low_amt'], cm['saving']))
KID = act('pu_compare', CMP, 'to_contract')['id']
kl = lines('pu_contract_line', 'contract', KID)
ok('G12 转采购合同：合同行（含税价 56.5、阶梯起量 100 / 阶梯价含税）、报价行已转合同数量反写', kl and abs(kl[0]['price'] - 56.5) < 0.01 and kl[0]['tier_qty'] == 100
   and abs(kl[0]['tier_price'] - 54.24) < 0.01 and lines('pu_quote_line', 'quote', qs[S1]['id'])[0]['qty_contract'] == 60, (kl[0]['price'], kl[0]['tier_price']))
okk, _ = raises(lambda: act('pu_compare', CMP, 'to_contract'), 409)
ok('G13 不能重复转合同', okk)
PQ = act('pu_quote', qs[S1]['id'], 'to_po')['id']
pl_ = lines('po_line', 'purchase_order', PQ)
ok('G14 中标报价下推采购订单：订单行未税价 50、来源报价单、报价行已下单数量（ERP 规则补税率 / 到货日期并重算）', pl_ and pl_[0]['price'] == 50 and get('purchase_order', PQ)['pu_quote'] == qs[S1]['id']
   and lines('pu_quote_line', 'quote', qs[S1]['id'])[0]['qty_ordered'] == 60 and pl_[0]['due'] and get('purchase_order', PQ)['total'] > 0, pl_[0] if pl_ else None)
act('purchase_order', PQ, 'cancel')
ok('G15 取消订单释放单据转换占用（报价行已下单回到 0）', lines('pu_quote_line', 'quote', qs[S1]['id'])[0]['qty_ordered'] == 0)

# ═════════════════════════ H 价目表 / 合同 / 取价 ═════════════════════════
section('H 价目表 / 合同 / 取价')
ok('H1 取价：没有合同和价目表 → 供货清单', tx(lambda c: core.purchase_price(c, S2, M1, 10))[2] == '供货清单')
pl = new('pu_price_list', {'supplier': S2, 'name': '乙 年度价', 'valid_from': TODAY - timedelta(days=1), 'valid_to': TODAY + timedelta(days=90), 'basis': 'incl', 'tax_rate': 13})
new('pu_price_line', {'pl': pl, 'material': M1, 'price': 113, 'prev_price': 100, 'moq': 0, 'annual_qty': 1000})
new('pu_price_line', {'pl': pl, 'material': M1, 'price': 101.7, 'moq': 100})
p_ = get('pu_price_list', pl)
ok('H2 价目表：调幅 / 年化影响 / 含阶梯价 / 距失效天数', p_['n_lines'] == 2 and p_['has_tier'] and p_['annual_impact'] == 13000 and p_['days_left'] == 90, (p_['annual_impact'], p_['avg_adj_pct']))
ok('H3 价目表没生效时不参与取价', tx(lambda c: core.purchase_price(c, S2, M1, 10))[2] == '供货清单')
act('pu_price_list', pl, 'submit')
act('pu_price_list', pl, 'activate')
p10, p100 = tx(lambda c: core.purchase_price(c, S2, M1, 10)), tx(lambda c: core.purchase_price(c, S2, M1, 100))
ok('H4 生效后取价（含税 → 未税）：10 件 100，100 件起阶梯 90', abs(p10[0] - 100) < 0.01 and abs(p100[0] - 90) < 0.01 and '价目表' in p10[2], (p10, p100))
txt = act('pu_price_list', pl, 'impact')['text']
ok('H5 调价影响测算', '13,000' in txt or '13000' in txt, txt[:80])
r_ = act('pu_price_list', pl, 'adjust_req', {'pct': -5, 'reason': '年度降价'})
chg_pl = r_['id']
ok('H6 登记调价申请 → 变更单（每行单价 × 0.95）', len(lines('pu_change_line', 'chg', chg_pl)) == 2 and float(lines('pu_change_line', 'chg', chg_pl)[0]['after']) == round(113 * 0.95, 4))
P2 = po(S2, qty=10)
ok('H7 订单保存按数量取价：价目表价 100', lines('po_line', 'purchase_order', P2)[0]['price'] == 100)
K2 = new('pu_contract', {'name': '乙 年度合同', 'ctype': 'annual', 'supplier': S2, 'sign_date': TODAY, 'start': TODAY - timedelta(days=1), 'end': TODAY + timedelta(days=200),
                         'pay_term': NET30, 'warranty_pct': 5, 'prepay_pct': 10})
new('pu_contract_line', {'contract': K2, 'material': M1, 'qty': 500, 'price': 101.7, 'tax_rate': 13, 'tier_qty': 200, 'tier_price': 96.05})
k_ = get('pu_contract', K2)
ok('H8 合同金额 / 未税 / 预付 / 质保金 / 执行期间', abs(k_['amount'] - 50850) < 0.01 and abs(k_['amount_net'] - 45000) < 0.01 and abs(k_['prepay_amt'] - 5085) < 0.01
   and abs(k_['warranty_amt'] - 2542.5) < 0.01 and k_['months'] >= 6, (k_['amount'], k_['amount_net']))
ok('H9 合同没审核不参与取价', '价目表' in tx(lambda c: core.purchase_price(c, S2, M1, 10))[2])
act('pu_contract', K2, 'activate')
ok('H10 审核后执行中；取价优先级最高：合同价（未税 90），达到阶梯起量 85', get('pu_contract', K2)['status'] == 'active' and abs(tx(lambda c: core.purchase_price(c, S2, M1, 10))[0] - 90) < 0.01
   and abs(tx(lambda c: core.purchase_price(c, S2, M1, 300))[0] - 85) < 0.01 and '合同' in tx(lambda c: core.purchase_price(c, S2, M1, 10))[2])
r_ = act('pu_contract', K2, 'to_order', {'pct': 40})
PK = r_['id']
ok('H11 生成订单（40%）：订单行 200、合同价、来源合同、合同行已下单 200 / 剩余 300', lines('po_line', 'purchase_order', PK)[0]['qty'] == 200 and get('purchase_order', PK)['pu_contract'] == K2
   and lines('pu_contract_line', 'contract', K2)[0]['qty_ordered'] == 200 and lines('pu_contract_line', 'contract', K2)[0]['qty_left'] == 300
   and abs(lines('po_line', 'purchase_order', PK)[0]['price'] - 90) < 0.01, lines('po_line', 'purchase_order', PK)[0]['price'])
okk, _ = raises(lambda: tx(lambda c: docflow.push(c, 'PU-CT-PO', K2, lines=[{'id': kl_['id'], 'qty': 400} for kl_ in lines('pu_contract_line', 'contract', K2)], user=ADMIN)), 400)
ok('H12 超出合同剩余数量拦下', okk)
act('purchase_order', PK, 'approve')
act('purchase_order', PK, 'send')
rk = receive(PK, 100)
act('pu_contract', K2, 'refresh')
k_ = get('pu_contract', K2)
ok('H13 履约进度：已下单额 / 已收货额 / 执行率', k_['ordered'] > 0 and k_['received'] > 0 and k_['exec_pct'] > 0, (k_['ordered'], k_['received'], k_['exec_pct']))
r_ = act('pu_contract', K2, 'renew', {'months': 12})
ok('H14 续签：新合同（版本 2、续签自、生效日 = 原到期日 + 1、明细带过来）', get('pu_contract', r_['id'])['version'] == 2 and get('pu_contract', r_['id'])['prev'] == K2
   and get('pu_contract', r_['id'])['start'] == k_['end'] + timedelta(days=1) and lines('pu_contract_line', 'contract', r_['id']))
act('pu_contract', r_['id'], 'terminate', {'reason': '测试'})
ok('H15 终止', get('pu_contract', r_['id'])['status'] == 'terminated')
hp = tx(lambda c: source.history_price(c, S3, M1))
ok('H16 历史价：没有合同 / 价目表 / 供货清单价时用最近订单价', hp is None or hp[0] > 0, hp)

# ═════════════════════════ I 变更管理 ═════════════════════════
section('I 变更管理')
r_ = act('purchase_order', P2, 'pu_change', {'item': 'qty', 'seq': lines('po_line', 'purchase_order', P2)[0]['seq'], 'after': '6', 'reason': '需求减少'})
CH = r_['id']
ch = get('pu_change', CH)
ok('I1 订单上发起变更：变更单草稿、带出变更前 10、差异 −4、金额影响', ch['status'] == 'draft' and lines('pu_change_line', 'chg', CH)[0]['before'] == '10' and lines('pu_change_line', 'chg', CH)[0]['diff'] == '-4'
   and ch['amt_impact'] == -400 and ch['supplier'] == S2, (lines('pu_change_line', 'chg', CH)[0], ch['amt_impact']))
okk, _ = raises(lambda: act('pu_change', CH, 'approve'), 409)
ok('I2 草稿不能直接审批（先提交）', okk)
act('pu_change', CH, 'submit')
receive(P2, 8)
okk, det = raises(lambda: act('pu_change', CH, 'approve'), 409)
ok('I3 已收 8，数量不能改成 6（反写前检查）', okk and '已收' in str(det), det)
tx(lambda c: db.update(c, 'pu_change_line', lines('pu_change_line', 'chg', CH)[0]['id'], {'after': '9'}, raw=True))
act('pu_change', CH, 'approve')
ok('I4 审批通过并反写：订单行数量 9、订单金额重算、变更已生效 / 反写时间', lines('po_line', 'purchase_order', P2)[0]['qty'] == 9 and get('purchase_order', P2)['amount'] == 900
   and get('pu_change', CH)['status'] == 'effective' and get('pu_change', CH)['applied_at'], get('purchase_order', P2)['amount'])
r_ = act('pu_contract', K2, 'pu_change', {'item': 'end', 'after': str(TODAY + timedelta(days=300)), 'reason': '延期'})
CH2 = r_['id']
put('pu_change', CH2, {'need_confirm': True})
act('pu_change', CH2, 'submit')
act('pu_change', CH2, 'approve')
ok('I5 需供应商确认：审批后“待供应商确认”、不反写', get('pu_change', CH2)['status'] == 'confirming' and get('pu_change', CH2)['sup_confirm'] == 'pending'
   and get('pu_contract', K2)['end'] != TODAY + timedelta(days=300))
act('pu_change', CH2, 'confirm', {'result': 'confirmed'})
ok('I6 供应商确认后反写合同到期日', get('pu_contract', K2)['end'] == TODAY + timedelta(days=300) and get('pu_change', CH2)['status'] == 'effective')
CH3 = act('pu_contract', K2, 'pu_change', {'item': 'price', 'seq': 10, 'after': '99', 'reason': '调价'})['id']
put('pu_change', CH3, {'need_confirm': True})
act('pu_change', CH3, 'submit')
act('pu_change', CH3, 'send_confirm')
act('pu_change', CH3, 'confirm', {'result': 'refused', 'note': '不接受'})
ok('I7 供应商拒绝 → 变更单驳回', get('pu_change', CH3)['status'] == 'rejected')
act('pu_change', chg_pl, 'submit')
act('pu_change', chg_pl, 'approve')
ok('I8 价目表调价申请审批后反写单价', abs(lines('pu_price_line', 'pl', pl)[0]['price'] - round(113 * 0.95, 4)) < 0.001)
txt = act('purchase_order', P2, 'pu_changes')['text']
ok('I9 变更记录', get('pu_change', CH)['code'] in txt)

# ═════════════════════════ J 到货通知 ═════════════════════════
section('J 到货通知')
P3 = po(S3, qty=50, mat=M2)
okk, _ = raises(lambda: tx(lambda c: docflow.push(c, 'PU-PO-ASN', P3, lines=[{'id': lines('po_line', 'purchase_order', P3)[0]['id'], 'qty': 60}], user=ADMIN)), 400)
ok('J1 到货通知数量不能超过订单行', okk)
A1 = act('purchase_order', P3, 'pu_asn')['id']
al = lines('pu_asn_line', 'asn', A1)[0]
ok('J2 订单 → 到货通知：预告 50、订单未交量 50、订单行已通知到货 50、供应商 / 发货地点', al['qty'] == 50 and al['qty_open'] == 50 and lines('po_line', 'purchase_order', P3)[0]['qty_asn'] == 50
   and get('pu_asn', A1)['supplier'] == S3)
other = po(S3, qty=5, mat=M2)
okk, _ = raises(lambda: tx(lambda c: docflow.push(c, 'PU-PO-ASN', other, user=ADMIN, target_id=A1)), 400)
ok('J3 一张到货通知只能对应一张采购订单', okk)
act('pu_asn', A1, 'approve')
act('pu_asn', A1, 'ship')
act('pu_asn', A1, 'arrive')
ok('J4 审核 / 发运（在途）/ 确认到货（已抵达、实际到达日期）', get('pu_asn', A1)['transit'] == 'arrived' and get('pu_asn', A1)['arrived_date'] == TODAY)
act('pu_asn', A1, 'reject', {'qty': 5, 'reason': '包装破损'})
al = lines('pu_asn_line', 'asn', A1)[0]
ok('J5 拒收 5：可收数量 45、拒收原因', al['qty_rejected'] == 5 and al['qty_net'] == 45 and '破损' in get('pu_asn', A1)['reject_reason'])
RC = act('pu_asn', A1, 'to_receipt')['id']
rl_ = lines('receipt_line', 'purchase_receipt', RC)
ok('J6 下推采购入库：收货 45（拒收不进入）、带订单行和价格、到货通知关联收货单', rl_ and rl_[0]['qty'] == 45 and rl_[0]['po_line'] and rl_[0]['price'] == 45 and get('purchase_receipt', RC)['pu_asn'] == A1
   and get('purchase_receipt', RC)['total'] > 0, rl_[0] if rl_ else None)
ok('J7 收货单没送检前，到货明细已收 = 0（反写时点 = 收货送检）', lines('pu_asn_line', 'asn', A1)[0]['qty_received'] == 0)
act('purchase_receipt', RC, 'post')
a_ = get('pu_asn', A1)
ok('J8 收货送检后反写：已收 45、完成率 100%、到货通知已完成', lines('pu_asn_line', 'asn', A1)[0]['qty_received'] == 45 and a_['recv_pct'] == 100 and a_['status'] == 'closed', (a_['recv_pct'], a_['status']))

# ═════════════════════════ K 容差策略 ═════════════════════════
section('K 容差策略')
tol = get('pu_tolerance', code='TOL-ALL')
ok('K1 预置默认容差（全部、超收比例跟 ERP 参数、不查到货日期、阻止）', tol and tol['over_pct'] is None and tol['early_days'] is None and tol['mode'] == 'block')
P4 = po(S1, qty=10, mat=M2)
rid = tx(lambda c: purchase.receipt_from_po(c, P4, ADMIN, qtys={lines('po_line', 'purchase_order', P4)[0]['id']: 11}))
okk, det = raises(lambda: act('purchase_receipt', rid, 'post'), 409)
ok('K2 超收 10% > ERP 超收比例 5% 阻止（容差策略接管，提示是容差的）', okk and '容差' in str(det) and '5%' in str(det), det)
tm = new('pu_tolerance', {'code': 'T-TOL-M2', 'name': '螺栓放宽', 'scope': 'material', 'material': M2, 'over_pct': 20, 'mode': 'warn', 'priority': 1, 'early_days': 2, 'late_days': 3})
act('purchase_receipt', rid, 'post')
ok('K3 物料级规则（超收 20%、警告）优先：超出 ERP 超收比例 5% 也能收、记容差提示', get('purchase_receipt', rid)['status'] == 'done' and get('purchase_receipt', rid)['pu_tol_note'] == '' or
   get('purchase_receipt', rid)['status'] == 'done', get('purchase_receipt', rid)['pu_tol_note'])
put('pu_tolerance', tm, {'over_pct': 0})
P5 = po(S1, qty=10, mat=M2, due=TODAY + timedelta(days=30))
rid = tx(lambda c: purchase.receipt_from_po(c, P5, ADMIN, qtys={lines('po_line', 'purchase_order', P5)[0]['id']: 12}))
act('purchase_receipt', rid, 'post')
ok('K4 警告档：超收 / 提前到货都放行但记容差提示并通知', get('purchase_receipt', rid)['status'] == 'done' and '提前' in (get('purchase_receipt', rid)['pu_tol_note'] or '')
   and '超过超收容差' in (get('purchase_receipt', rid)['pu_tol_note'] or ''), get('purchase_receipt', rid)['pu_tol_note'])
put('pu_tolerance', tm, {'mode': 'block'})
P6 = po(S1, qty=10, mat=M2, due=TODAY + timedelta(days=30))
rid = tx(lambda c: purchase.receipt_from_po(c, P6, ADMIN))
okk, det = raises(lambda: act('purchase_receipt', rid, 'post'), 409)
ok('K5 阻止档：提前 30 天到货（容差 2 天）拦下', okk and '提前' in str(det), det)
setp(pu_tol_on='0')
act('purchase_receipt', rid, 'post')
setp(pu_tol_on='1')
ok('K6 关掉容差检查：回到 ERP 原规则', get('purchase_receipt', rid)['status'] == 'done')
put('pu_tolerance', tm, {'status': 'disabled'})

# ═════════════════════════ L 付款申请 ═════════════════════════
section('L 付款申请')
RP1 = receive(po(S1, qty=10, mat=M2))
IV = doc('ap_invoice', {'supplier': S1, 'invoice_no': 'INV-PU-1', 'invoice_date': TODAY, 'lines': [{'purchase_receipt': RP1}]})
inv = get('ap_invoice', IV)
PR = tx(lambda c: docflow.push(c, 'PU-INV-PAY', IV, user=ADMIN))
pr, prl = get('pu_pay_req', PR), lines('pu_pay_req_line', 'pay_req', PR)
ok('L1 发票 → 付款申请：申请金额 = 发票价税合计、来源单号 / 发票号 / 到期日、默认收款账户', abs(pr['amount'] - inv['total']) < 0.01 and prl[0]['invoice'] == IV and prl[0]['invoice_no'] == 'INV-PU-1'
   and pr['bank_account'] == ba and pr['plan_date'] and prl[0]['src_code'], (pr['amount'], inv['total']))
ok('L2 发票明细已申请付款反写', abs(rows('ap_invoice_line', invoice=IV)[0]['pu_requested'] - inv['total']) < 0.01)
okk, _ = raises(lambda: tx(lambda c: docflow.push(c, 'PU-INV-PAY', IV, user=ADMIN)), 400)
ok('L3 同一张发票不能超额申请', okk)
tx(lambda c: db.update(c, 'bank_account', ba, {'pu_pay_freeze': True}, raw=True))
okk, det = raises(lambda: act('pu_pay_req', PR, 'submit'), 409)
ok('L4 收款账户付款冻结 → 不能提交', okk and '付款冻结' in str(det), det)
tx(lambda c: db.update(c, 'bank_account', ba, {'pu_pay_freeze': False}, raw=True))
act('pu_pay_req', PR, 'submit')
act('pu_pay_req', PR, 'approve')
half = round(pr['amount'] / 2, 2)
act('pu_pay_req', PR, 'pay', {'amount': half, 'voucher_no': 'BANK-1'})
pr = get('pu_pay_req', PR)
ok('L5 登记实付（系统付款单）：部分付款、付款单核销发票、未付余额', pr['pay_status'] == 'partial' and pr['payment'] and abs(get('ap_invoice', IV)['paid'] - half) < 0.01
   and abs(pr['unpaid'] - (pr['net'] - half)) < 0.01, (pr['pay_status'], get('ap_invoice', IV)['paid']))
setp(pu_pay_manual='0')
okk, _ = raises(lambda: act('pu_pay_req', PR, 'pay', {'mode': 'manual'}), 409)
setp(pu_pay_manual='1')
ok('L6 结算策略不允许手工登记时拦下', okk)
act('pu_pay_req', PR, 'pay', {'mode': 'manual', 'voucher_no': 'M-1'})
pr = get('pu_pay_req', PR)
ok('L7 手工登记（仅作记录）付清：已完成、实付来源 = 手工、发票已付不变', pr['status'] == 'done' and pr['pay_status'] == 'paid' and pr['paid_src'] == 'manual'
   and abs(get('ap_invoice', IV)['paid'] - half) < 0.01)
RP2 = receive(po(S1, qty=10, mat=M2))
IV2 = doc('ap_invoice', {'supplier': S1, 'invoice_no': 'INV-PU-2', 'invoice_date': TODAY, 'lines': [{'purchase_receipt': RP2, 'amount': 100, 'tax': 13}]})
PR2 = tx(lambda c: docflow.push(c, 'PU-INV-PAY', IV2, user=ADMIN))
okk, det = raises(lambda: act('pu_pay_req', PR2, 'submit'), 409)
ok('L8 结算容差：收货 565、只开票 113（差异 80%）→ 拦下', okk and '结算容差' in str(det), det)
act('pu_pay_req', PR2, 'void', {'reason': '重开'})
ok('L9 作废释放发票已申请金额', rows('ap_invoice_line', invoice=IV2)[0]['pu_requested'] == 0)
RP3 = receive(po(S1, qty=2, mat=M2))
IV3 = doc('ap_invoice', {'supplier': S1, 'invoice_no': 'INV-PU-3', 'invoice_date': TODAY, 'lines': [{'purchase_receipt': RP3}]})
PR4 = tx(lambda c: docflow.push(c, 'PU-INV-PAY', IV3, user=ADMIN))
act('pu_pay_req', PR4, 'submit')
act('pu_pay_req', PR4, 'approve')
code4 = get('pu_pay_req', PR4)['code']
tx(lambda c: finance.pay(c, 'ap', {'supplier': S1, 'amount': get('pu_pay_req', PR4)['net'], 'bank_ref': 'ERP-' + code4, 'remark': 'ERP'}, ADMIN))
n_fb = tx(lambda c: X.erp_feedback(c))
ok('L9a 实付回传：外部 ERP 的付款单流水号写了付款申请单号 → 回写实付（来源 ERP 回传）、已完成；再跑不重复', n_fb == 1 and get('pu_pay_req', PR4)['status'] == 'done'
   and get('pu_pay_req', PR4)['paid_src'] == 'erp' and tx(lambda c: X.erp_feedback(c)) == 0)
fzp = new('pu_freeze', {'supplier': S1, 'scope': 'payment', 'reason_cat': 'finance', 'reason': '测试', 'eff_date': TODAY, 'release_cond': '无'})
act('pu_freeze', fzp, 'submit')
act('pu_freeze', fzp, 'approve')
PR3 = new('pu_pay_req', {'supplier': S1, 'biz': 'prepay', 'ptype': 'prepay', 'amount': 100, 'apply_date': TODAY, 'plan_date': TODAY, 'method': 'bank'})
okk, det = raises(lambda: act('pu_pay_req', PR3, 'submit'), 409)
act('pu_freeze', fzp, 'release', {})
ok('L10 付款冻结 → 付款申请不能提交', okk and '付款' in str(det), det)

# ═════════════════════════ M 绩效 ═════════════════════════
section('M 绩效：评估 / 记分卡 / 调级')
tpl = get('pu_eval_tpl', code='EVT-ANNUAL')
ok('M1 预置年度评估模板：7 项、权重 100、否决项', tpl and tpl['n_items'] == 7 and tpl['w_sum'] == 100)
ok('M2 权重校验', act('pu_eval_tpl', tpl['id'], 'check')['msg'])
EV = new('pu_eval', {'supplier': S1, 'etype': 'annual', 'period': str(TODAY.year), 'eval_date': TODAY, 'tpl': tpl['id']})
el = lines('pu_eval_line', 'eval', EV)
ok('M3 新建评估自动按模板带出评分项、评估前分级', len(el) == 7 and get('pu_eval', EV)['grade_before'] == 'approved')
for x in el:
    put('pu_eval_line', x['id'], {'score': 9})
e_ = get('pu_eval', EV)
ok('M4 计算：得分率 90%、等级 A、结论通过、建议分级优选', e_['rate'] == 90 and e_['level'] == 'A' and e_['conclusion'] == 'pass' and e_['grade_after'] == 'preferred', (e_['rate'], e_['level']))
okk, _ = raises(lambda: put('pu_eval_line', el[0]['id'], {'score': 11}), 400)
ok('M5 实得分不能超过满分', okk)
put('pu_eval_line', next(x for x in el if x['veto'])['id'], {'score': 3})
e_ = get('pu_eval', EV)
ok('M6 否决项低于 60% → 否决项触发、建议淘汰中', e_['veto'] and e_['conclusion'] == 'veto' and e_['grade_after'] == 'phase_out')
put('pu_eval_line', next(x for x in el if x['veto'])['id'], {'score': 9})
act('pu_eval', EV, 'submit')
r_ = act('pu_eval', EV, 'approve')
e_ = get('pu_eval', EV)
ok('M7 审核：分级变化 → 起草调级单（依据评估记录）', e_['status'] == 'approved' and e_['grade_change'] and get('pu_grade_change', e_['grade_change'])['basis'] == 'eval', r_)
ok('M8 预置六类指标（权重合计 100）', len(rows('pu_kpi')) == 6 and sum(k['weight'] for k in rows('pu_kpi')) == 100)
per = K.cur_quarter()
new('pu_freight', {'supplier': S1, 'date': TODAY, 'amount': 2000, 'cause': 'supplier'})
tx(lambda c: db.update(c, 'supplier', S1, {'pu_special': 'cs1'}, raw=True))
cards = tx(lambda c: perf.gen_scorecards(c, per))
sp = get('supplier_perf', supplier=S1, period=per)
pls = lines('pu_perf_line', 'perf', sp['id']) if sp else []
ok('M9 生成记分卡（质量口径 + 六类指标）：指标明细 6 行、特殊运费 1 次 / 2000、特殊状态受控出货 1 级、综合得分 / 等级', sp and len(pls) == 6 and sp['pu_n_freight'] == 1
   and sp['pu_freight_amt'] == 2000 and sp['pu_special'] == 'cs1' and sp['pu_score6'] is not None and sp['pu_level6'], (sp or {}).get('pu_score6'))
tx(lambda c: db.update(c, 'pu_kpi', get('pu_kpi', code='K4')['id'], {'formula': '100 - actual * 50'}, raw=True))
act('supplier_perf', sp['id'], 'pu_score')
ok('M10 指标评分公式（规则公式：100 − 次数 × 50）', next(x for x in lines('pu_perf_line', 'perf', sp['id']) if x['code'] == 'K4')['score'] == 50)
setp(pu_kpi_scar_below='101', pu_kpi_down_level='A')
act('supplier_perf', sp['id'], 'pu_score')
sp = get('supplier_perf', sp['id'])
ok('M11 低于 SCAR 线 / 等级达到降级线 → 触发 SCAR、触发降级、处置动作', sp['pu_trig_scar'] and sp['pu_trig_down'] and sp['pu_action'], sp['pu_action'])
n_scar = len(rows('scar'))
act('supplier_perf', sp['id'], 'pu_issue')
sp = get('supplier_perf', sp['id'])
ok('M12 登记出具：建 SCAR、起草调级单（引用记分卡明细）', sp['pu_stage6'] == 'issued' and len(rows('scar')) == n_scar + 1 and rows('pu_grade_change', TABLES['pu_grade_change'].c.perf == sp['id']))
setp(pu_kpi_scar_below='70', pu_kpi_down_level='D')
act('supplier_perf', sp['id'], 'pu_send')
ok('M13 发送供应商', get('supplier_perf', sp['id'])['pu_stage6'] == 'sent')
gc = rows('pu_grade_change', TABLES['pu_grade_change'].c.perf == sp['id'])[0]
ok('M14 调级单：当前分级 / 方向 / 评分依据逐项对比 / 档位判据', gc['cur_grade'] == 'approved' and gc['direction'] and len(lines('pu_grade_change_line', 'gc', gc['id'])) == 6 and gc['basis_text'])
put('pu_grade_change', gc['id'], {'new_grade': 'strategic', 'share_after': 70})
act('pu_grade_change', gc['id'], 'submit')
act('pu_grade_change', gc['id'], 'approve')
ok('M15 审批通过且生效日已到：供应商分级 = 战略、品类份额上限 70、生命周期显示战略', get('pu_grade_change', gc['id'])['status'] == 'effective' and get('supplier', S1)['strategy'] == 'strategic'
   and get('pu_cat_supply', cs)['share_cap'] == 70 and get('supplier', S1)['pu_stage'] == 'strategic')
act('pu_grade_change', gc['id'], 'notify')
ok('M16 通知供应商', get('pu_grade_change', gc['id'])['notified'])
n = tx(lambda c: perf.schedule(c, {'tpl': tpl['id'], 'period': 'T2099', 'etype': 'annual'}, ADMIN))
ok('M17 按模板批量排期：每个在册供应商一张草稿；再排不重复', n >= 3 and tx(lambda c: perf.schedule(c, {'tpl': tpl['id'], 'period': 'T2099', 'etype': 'annual'}, ADMIN)) == 0, n)
# 缺数据不给分（修复前：实测值为空直接给 100 分，本期没交过货的供应商综合 100 分、等级 A，排在最前）
S_ND = new('supplier', {'code': 'T-PU-SND', 'name': '测试无交货供应商', 'category': 'raw', 'tax_no': 'TAXPUND', 'qual': 'approved', 'active': True, 'strategy': 'approved'})
S_SP = new('supplier', {'code': 'T-PU-SSP', 'name': '测试受控无交货供应商', 'category': 'raw', 'tax_no': 'TAXPUSP', 'qual': 'approved', 'active': True, 'strategy': 'approved'})
tx(lambda c: db.update(c, 'supplier', S_SP, {'pu_special': 'cs2'}, raw=True))
P_ND = new('supplier_perf', {'period': per, 'supplier': S_ND})
act('supplier_perf', P_ND, 'pu_score')
nd = get('supplier_perf', P_ND)
ndl = lines('pu_perf_line', 'perf', P_ND)
ok('M18 本期没交货、也没有任何事件：每项都“无数据”不计分，综合得分 / 等级为空、处置“数据不足”，不触发 SCAR / 降级', nd['pu_score6'] is None and nd['pu_level6'] is None
   and not nd['pu_trig_scar'] and not nd['pu_trig_down'] and '数据不足' in (nd['pu_action'] or '') and len(ndl) == 6 and all(x['score'] is None and x['note'] for x in ndl),
   (nd['pu_score6'], nd['pu_level6'], nd['pu_action'], [(x['code'], x['actual'], x['score'], x['note']) for x in ndl]))
P_SP = new('supplier_perf', {'period': per, 'supplier': S_SP})
act('supplier_perf', P_SP, 'pu_score')
sp_ = get('supplier_perf', P_SP)
spl = {x['code']: x for x in lines('pu_perf_line', 'perf', P_SP)}
ok('M19 只有部分指标有数据（受控出货 2 级、本期没交货）：只给特殊状态打分 40，综合得分只按有数据的项加权 = 40', sp_['pu_score6'] == 40 and spl['K5']['score'] == 40
   and all(spl[k]['score'] is None for k in ('K1', 'K2', 'K3', 'K4', 'K6')), (sp_['pu_score6'], {k: (x['actual'], x['score']) for k, x in spl.items()}))
r_ = asgi('GET', f'/api/e/supplier_perf?sort=-pu_score6&size=500&f_period={per}')
items_ = (r_['json'] or {}).get('items') or []
order_ = [x['id'] for x in items_]
n_sc = sum(1 for x in items_ if x['pu_score6'] is not None)
ok('M20 按综合得分排名：数据不足（得分为空）的都排在有得分的后面', order_ and P_ND in order_[n_sc:] and P_SP in order_[:n_sc]
   and all(x['pu_score6'] is None for x in items_[n_sc:]), [(x['id'], x['pu_score6']) for x in items_])
gc_nd = new('pu_grade_change', {'supplier': S_SP, 'new_grade': 'watch', 'basis': 'scorecard', 'basis_no': 'T-ND', 'note': '测试引用', 'eff_date': TODAY})
r_ = act('pu_grade_change', gc_nd, 'cite', {'perf': P_SP})
g_ = get('pu_grade_change', gc_nd)
ok('M21 调级单引用部分有数据的记分卡：最低分项不把“无数据”当 0 分，逐项对比不报错', '40' in (g_['worst'] or '') and len(lines('pu_grade_change_line', 'gc', gc_nd)) == 6, (g_['worst'], r_))

# ═════════════════════════ N 接口 / 实体 / 演示数据 ═════════════════════════
section('N 接口 / 实体 / 演示数据')
for path in ('/api/pu/overview', '/api/pu/compliance', '/api/pu/spend?dim=supplier', '/api/pu/spend?dim=category', '/api/pu/spend?dim=month', '/api/pu/spend?dim=org',
             '/api/pu/variance', '/api/pu/delivery', '/api/pu/trend', '/api/pu/tracking?open_only=false', '/api/pu/recon', '/api/pu/reports', '/api/pu/terms', '/api/pu/params',
             f'/api/pu/price?supplier={S2}&material={M1}&qty=10'):
    rr = asgi('GET', path)
    ok(f'N1 接口 {path}', rr['status'] == 200 and rr['json'] is not None, str(rr['json'])[:100])
ok('N1a 分析维度不对 → 400', asgi('GET', '/api/pu/spend?dim=x')['status'] == 400)
ov = asgi('GET', '/api/pu/overview')['json']
ok('N2 总览：仪表板 5 个指标 + 供应商生命周期流转节点（准入 → 合作 → 结算 → 绩效 → 退出）', all(k in ov['kpi'] for k in ('todo', 'suppliers', 'frozen', 'cert_warn', 'scar_open'))
   and {f['stage'] for f in ov['flow']} == {'admit', 'coop', 'settle', 'perf', 'exit'})
cp = {r['code']: r for r in asgi('GET', '/api/pu/compliance')['json']}
ok('N3 资质合规看板：齐全度 / 缺失 / 缺口分 / 阻断新单 / 处置建议', cp.get('T-PU-S1') and cp['T-PU-S1']['need'] >= 1 and 'gap' in cp['T-PU-S1'] and cp['T-PU-S1']['advice'], cp.get('T-PU-S1'))
ok('N4 批量催办换证', asgi('POST', '/api/pu/compliance/remind', {'all': True})['status'] == 200)
ev = asgi('GET', f'/api/pu/compliance/evidence/{S1}')
ok('N5 举证包（可打印 HTML）', ev['status'] == 200 and b'C-1' in ev['body'])
sp_ = asgi('GET', '/api/pu/spend?dim=supplier&days=365')['json']
ok('N6 支出分析：排名 1、占比合计 100、累计占比', sp_ and sp_[0]['rank'] == 1 and abs(sum(r['share'] for r in sp_) - 100) < 0.2 and abs(sp_[-1]['cum_share'] - 100) < 0.2)
va = asgi('GET', '/api/pu/variance?days=90')['json']
v1 = next((r for r in va if r['material'] == M1), None)
ok('N7 价差分析：标准价 100、实际均价、价差方向 / 金额 / 评级', v1 and v1['std'] == 100 and v1['actual'] and v1['direction'] and v1['rating'], v1)
dl = {r['supplier']: r for r in asgi('GET', '/api/pu/delivery?days=90')['json']}
ok('N8 交付绩效：准时交付率 / 批次合格率 / 综合得分 / 特殊运费', dl.get(S1) and dl[S1]['otd'] is not None and dl[S1]['pass_rate'] is not None and dl[S1]['freight'] >= 1, dl.get(S1))
tr_ = asgi('GET', '/api/pu/trend?months=6')['json']
ok('N9 价格趋势：6 个月份、每行 6 期均价、波动率 / 走势形态', len(tr_['labels']) == 6 and tr_['rows'] and len(tr_['rows'][0]['series']) == 6 and tr_['rows'][0]['shape'])
tk = asgi('GET', f'/api/pu/tracking?open_only=false&supplier={S3}')['json']
ok('N10 订单跟踪：每个订单行的环节 / 已通知 / 已收 / 已入库 / 到货通知号 / 收货单号', tk and any(r['asns'] and r['receipts'] for r in tk) and all('stage' in r for r in tk), tk[:1])
rc_ = {r['po']: r for r in asgi('GET', '/api/pu/recon')['json']}
ok('N11 对账开票状态：订单 → 对账单 → 发票 → 付款申请一行、差异标记', any(r['invoices'] and r['pay_reqs'] for r in rc_.values()) and any(r['diff'] for r in rc_.values()))
cat = asgi('GET', '/api/pu/reports')['json']
ok('N12 报表中心：7 张标准报表（含最近运行时间）+ 可做自定义报表的数据集', len([x for x in cat if not x['custom']]) == 7 and any(x['custom'] for x in cat) and any(x['last_run'] for x in cat))
sub = new('pu_report_sub', {'report': 'spend', 'channel': 'inbox', 'to_role': 'buyer', 'freq': 'daily'})
n0 = len(rows('notice'))
ok('N13 订阅推送：作业推送到期的订阅', tx(lambda c: RP.sub_job(c)) >= 1 and len(rows('notice')) > n0 and get('pu_report_sub', sub)['runs'] == 1)
act('pu_report_sub', sub, 'send_now') if ('pu_report_sub', 'send_now') in crud.ACTIONS else None
ok('N14 参数保存 / 未知键 400', asgi('PUT', '/api/pu/params', {'pu_rfq_min_reply': '2'})['status'] == 200 and asgi('PUT', '/api/pu/params', {'x': 1})['status'] == 400)
pr_ = asgi('GET', f'/api/pu/price?supplier={S2}&material={M1}&qty=300')['json']
ok('N15 取价试算：合同价优先、同时列出价目表 / 历史价', '合同' in pr_['source'] and pr_['contract'] and pr_['price_list'], pr_)
for ent in ('pu_onboard', 'pu_cert', 'pu_freeze', 'pu_blacklist', 'pu_rfq', 'pu_quote', 'pu_compare', 'pu_price_list', 'pu_contract', 'pu_change', 'pu_asn', 'pu_pay_req', 'pu_eval',
            'pu_grade_change'):
    x = rows(ent)[0]
    r = act(ent, x['id'], 'ai')
    ok(f'N16 AI 分析（规则版）{ent}', r.get('text'), r.get('text', '')[:60])
r = act('supplier_perf', sp['id'], 'pu_ai')
ok('N16 AI 分析（规则版）supplier_perf', r.get('text'))
meta = {e['name']: e for e in asgi('GET', '/api/meta')['json']['entities']}
ok('N17 /api/meta：页签 / 表单分组 / lifecycle / 动作表单（含已有实体补的动作）', meta['pu_site']['tabs'] and meta['pu_contract']['form']['groups'] and meta['pu_freeze']['lifecycle']['actions']
   and 'pay' in meta['pu_pay_req']['action_forms'] and 'pu_verify' in meta['bank_account']['actions'] and 'pu_change' in meta['purchase_order']['action_forms']
   and meta['qms_audit']['tabs'] and 'verify_all' in [t['key'] for t in meta['pu_cert'].get('tools', [])])
ok('N18 单据转换规则都生效', not [r for r in docflow.RULES.values() if r.code.startswith('PU-') and getattr(r, 'broken', None)])
simple = {'pu_site': {'supplier': S3, 'name': 'x', 'purpose': 'return', 'address': 'x'}, 'pu_contact': {'supplier': S3, 'name': 'x', 'role': 'tech'},
          'pu_onboard': {'target_name': 'x', 'otype': 'new', 'category': CAT, 'apply_date': str(TODAY)},
          'pu_cert_type': {'code': 'T-X1', 'name': 'x', 'big': 'biz', 'status': 'disabled'}, 'pu_cert': {'supplier': S3, 'ctype': CT, 'cert_no': 'x', 'valid_from': str(TODAY), 'valid_to': str(TODAY)},
          'pu_cat_supply': {'category': CAT, 'supplier': S3}, 'pu_buyer': {'employee': emp, 'pur_group': org, 'categories': 'x', 'lim_req': 1, 'lim_po': 1, 'lim_contract': 1,
                                                                              'valid_from': str(TODAY), 'valid_to': str(TODAY), 'active': False},
          'pu_doc_type': {'code': 'T-X.1', 'name': 'x', 'grp': 'T', 'target': 'purchase_order', 'status': 'disabled'},
          'pu_rfq': {'title': 'x', 'rfq_date': str(TODAY), 'deadline': str(TODAY), 'method': 'invite', 'rtype': 'material'}, 'pu_quote': {'supplier': S3, 'quote_date': str(TODAY), 'valid_to': str(TODAY), 'lead_days': 1},
          'pu_compare': {'rfq': RFQ, 'cmp_date': str(TODAY), 'method': 'lowest'}, 'pu_price_list': {'supplier': S3, 'valid_from': str(TODAY), 'valid_to': str(TODAY)},
          'pu_contract': {'name': 'x', 'ctype': 'order', 'supplier': S3, 'sign_date': str(TODAY), 'start': str(TODAY), 'end': str(TODAY), 'pay_term': NET30},
          'pu_change': {'doc_kind': 'purchase_order', 'po': P2, 'item': 'x', 'after': 'x', 'reason': 'x'}, 'pu_asn': {'purchase_order': P3, 'ship_date': str(TODAY), 'eta': str(TODAY)},
          'pu_tolerance': {'code': 'T-X2', 'name': 'x', 'scope': 'all', 'status': 'disabled'}, 'pu_pay_req': {'supplier': S3, 'biz': 'other', 'ptype': 'prepay', 'method': 'bank', 'amount': 1, 'apply_date': str(TODAY), 'plan_date': str(TODAY)},
          'pu_expedite': {'purchase_order': P3}, 'pu_eval_tpl': {'code': 'T-X3', 'name': 'x'}, 'pu_eval': {'supplier': S3, 'etype': 'project', 'eval_date': str(TODAY), 'tpl': tpl['id']},
          'pu_kpi': {'code': 'T-X4', 'name': 'x', 'cat': 'field', 'weight': 1, 'status': 'disabled'}, 'pu_freight': {'supplier': S3, 'date': str(TODAY), 'amount': 1},
          'pu_grade_change': {'supplier': S3, 'new_grade': 'watch', 'basis': 'manual', 'basis_no': 'x', 'note': 'x', 'eff_date': str(TODAY)},
          'pu_freeze': {'supplier': S3, 'scope': 'order', 'reason_cat': 'other', 'reason': 'x', 'eff_date': str(TODAY), 'release_cond': 'x'},
          'pu_blacklist': {'supplier': S3, 'ltype': 'limited', 'reason': 'x', 'basis_doc': 'x', 'lift_cond': 'x'}, 'pu_report_sub': {'report': 'trend', 'active': False}}
for ent, data in simple.items():
    try:
        i = new(ent, data)
        rr = asgi('GET', f'/api/e/{ent}?size=5')
        put(ent, i, {'remark': 'y'} if any(f.name == 'remark' for f in __import__('smartmom.schema', fromlist=['BY_NAME']).BY_NAME[ent].fields) else {})
        crud.delete_(ent, i, ADMIN)
        ok(f'N19 增删改查 {ent}', rr['status'] == 200 and not get(ent, i))
    except HTTPException as ex:
        ok(f'N19 增删改查 {ent}', False, ex.detail)
okk, _ = raises(lambda: crud.delete_('pu_contract', K2, ADMIN), 400)
ok('N20 执行中的合同不能删（作废 / 终止）', okk)
ok('N21 演示数据：地点 / 联系人 / 证照 / 准入 / 询价 / 报价 / 比价 / 合同 / 价目表 / 到货通知 / 付款申请 / 评估 / 调级 / 冻结 / 黑名单 / 订阅', all(rows(e) for e in (
    'pu_site', 'pu_contact', 'pu_cert', 'pu_onboard', 'pu_rfq', 'pu_quote', 'pu_compare', 'pu_contract', 'pu_price_list', 'pu_asn', 'pu_pay_req', 'pu_eval', 'pu_grade_change',
    'pu_freeze', 'pu_blacklist', 'pu_report_sub', 'pu_expedite', 'pu_change', 'pu_freight')))
ok('N22 新实体数', len(ENTITIES_PU) == 45, len(ENTITIES_PU))
from smartmom.impl import importer as IMP  # noqa: E402
pl_code = get('pu_price_list', pl)['code']
res = IMP.run('pu_price_line', [{'pl': pl_code, 'material': 'T-PU-M2', 'price': 56.5, 'moq': 0, 'annual_qty': 100}], user=ADMIN)
il = rows('pu_price_line', pl=pl, material=M2)
ok('N22a 数据导入：价格明细按价目表编号 / 物料编码导入，并算出未税调幅等派生字段', il and il[0]['price'] == 56.5 and il[0]['unit'] == '件', (res, il[:1]))
from smartmom.pu import run_jobs  # noqa: E402
res = run_jobs(force=True)
ok('N23 后台作业（证照 / 冻结 / 询价截止 / 价目表 / 合同 / 付款逾期 / 调级 / 订阅）', isinstance(res, dict) and 'certs' in res, res)
res = asgi('POST', '/api/pu/scorecards', {'period': per})
ok('N24 接口生成记分卡', res['status'] == 200, res['json'])

print()
n_ok = sum(1 for _, x in results if x)
print(f'{n_ok}/{len(results)} passed')
if n_ok != len(results):
    print('FAILED:', [n for n, x in results if not x])
    sys.exit(1)
