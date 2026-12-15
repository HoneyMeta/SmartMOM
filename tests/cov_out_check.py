"""委外管理（out）回归测试（不需要启动服务、不需要大模型）：python tests/cov_out_check.py

A 可委外物料资格（校验、拦截 / 提醒、续期、过期）、价目表（阶梯取价、生效顶替上一版、调价申请、取价核对）
B 用料清单（从标准 BOM 复制、应发数量算法含 / 不含损耗、齐套状态）
C 发料 / 退料 / 补料：供应商库存台账 + 流水 + 委外仓库存同步、账龄；按超耗生成补料、补料扣款
D 委外入库：默认回货行、取价、AQL 抽样检验单、判定、入库（成品入库 / 工序委外从委外仓移回）、倒冲、不合格转处置 + NCR、超收拦截、必须先检验
E 损耗台账（标准 / 实际 / 超耗 / 容差 / 判定、批次明细）、开扣款单、双人复核（同一人不能复核）、部分核准、驳回
F 委外结算：生成明细（加工费 + 返工工费 + 扣款）、发送确认、对方回复、确认（回写回货 / 委外单 / 扣款单）、下推供应商发票、应付余额、发票作废回写、ERP 开票校验
G 供应商库存对账：发起、容差内确认（自动调账）、超容差争议、归档；账龄分析
H 进度跟踪（登记进度、完工率、预计完工）、逾期催货（刷新预警、催货、回复承诺交期、升级）
I 齐套分析（本方可用 + 供应商持有 + 在途 → 可开工套数、缺料）、生成缺料请购、按可开工量下达发料
J 不良品处置（让步入库 / 退回 / 返工 / 报废索赔）、委外退货（审核、退出、索赔）、返工委外（改派索赔、回货检验）、SCAR
K 委外订单变更（影响分析、提交、批准、生效）、委外模式开关
L 委外需求（MRP 建议 → 转委外单 + 用料清单）
M 每个新实体增删改查、/api/meta（lifecycle / action_forms / AI 动作）、工作台 / 报表 / 参数 / AI 接口、单据转换规则、演示数据
"""
import asyncio
import json
import os
import sys
import tempfile
from datetime import date, datetime, time, timedelta

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix='hm_out_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ['MOM_DEMO'] = '1'
os.environ.setdefault('MOM_DEMO_LANG', 'zh')
os.environ.setdefault('MOM_LANG', 'zh')
URL = 'sqlite:///' + os.path.join(TMP, 'mes.db').replace('\\', '/')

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
from smartmom.out import common as K, docs, ledger, track  # noqa: E402
from smartmom.schema import TABLES  # noqa: E402
from smartmom.schema_out import ENTITIES_OUT  # noqa: E402

ADMIN = auth.user_by_name('admin')
PLAN = auth.user_by_name('planner')
for u in (ADMIN, PLAN):
    u.setdefault('role_list', [u.get('role')])
TODAY = K.today()


def get(ent, rid=None, **w):
    with db.engine.connect() as c:
        return db.get(c, ent, rid, **w)


def rows(ent, *conds, **w):
    with db.engine.connect() as c:
        return db.rows(c, ent, *conds, **w)


def by_order(ent, oid):
    with db.engine.connect() as c:
        return K.by_order(c, ent, oid)


def lines(ent, fk, pid):
    with db.engine.connect() as c:
        return K.lines(c, ent, fk, pid)


def act(ent, rid, name, body=None, user=None):
    return crud.do_action(ent, rid, name, body or {}, user or ADMIN)


def new(ent, data, user=None):
    return crud.create(ent, data, user or ADMIN)['id']


def put(ent, rid, data, user=None):
    return crud.update_(ent, rid, data, user or ADMIN)


def tx(fn):
    with db.engine.begin() as c:
        return fn(c)


def asgi(method, path, body=None, user=ADMIN):
    tok = auth.make_token(user) if hasattr(auth, 'make_token') else None
    raw = json.dumps(body).encode() if body is not None else b''
    hdrs = [(b'content-type', b'application/json'), (b'content-length', str(len(raw)).encode()), (b'host', b'mom.local')]
    if tok:
        hdrs.append((b'authorization', ('Bearer ' + tok).encode()))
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


mats = {m['code']: m for m in rows('material')}
FG, SEMI, FG2 = mats['SGH-450'], mats['SGH-450-B'], mats['SGH-520']
SUP = {s['code']: s for s in rows('supplier')}
MC, HT = SUP['S102'], SUP['S101']
W = {w['code']: w for w in rows('warehouse')}
PROC = {p['code']: p for p in rows('process')}

# ───────────────────────── M0 演示数据 ─────────────────────────
section('M0 演示数据')
ords = rows('outsource_order')
OA = next(o for o in ords if o['mode'] == 'issue' and o['material'] == FG['id'])
OB = next(o for o in ords if o['mode'] == 'oper')
OC = next(o for o in ords if o['material'] == FG2['id'])
ok('M0.1 演示：三种委外单（发料委外机加、工序委外热处理、逾期的加长壳体）', OA and OB and OC, [(o['code'], o['mode'], o['status']) for o in ords])
ok('M0.2 演示：供应商库存 / 回货 / 损耗台账 / 扣款 / 结算 / 齐套 / 催货都有数据',
   all(rows(e) for e in ('os_stock', 'os_receipt', 'os_loss', 'os_deduct', 'os_settle', 'os_kit', 'os_chase', 'os_progress', 'os_qualify', 'os_price', 'os_change', 'os_dispose')))

# ───────────────────────── A 资格 / 价目 ─────────────────────────
section('A 资格 / 价目')
with db.engine.connect() as c:
    ok('A1 资格：默认供应商有资格', K.qualified(c, FG['id'], MC['id'], PROC['P60']['id'])[0])
    ok('A2 资格：别的供应商没资格', not K.qualified(c, FG['id'], HT['id'], PROC['P60']['id'])[0])
    ok('A3 资格：没建资格的物料不管控', K.qualified(c, mats['AUX-SHOT']['id'], HT['id'])[0])
    p100, p800, p3000 = (K.price_for(c, MC['id'], FG['id'], PROC['P60']['id'], q) for q in (100, 800, 3000))
    ok('A4 阶梯取价：100 → 18.5、800 → 17.8、3000 → 17.2', (p100[0], p800[0], p3000[0]) == (18.5, 17.8, 17.2), (p100, p800, p3000))
prs = [p for p in rows('os_price') if p['supplier'] == HT['id']]
old, cur = min(prs, key=lambda p: p['id']), max(prs, key=lambda p: p['id'])
ok('A5 生效顶替上一版：旧价目失效、新价目记上一版单价和调价幅度', old['status'] == 'expired' and cur['status'] == 'active' and cur['prev_price'] == 6.2 and abs(cur['adj_pct'] - 4.84) < 0.01,
   (old['status'], cur['prev_price'], cur['adj_pct']))
r = act('os_price', cur['id'], 'adjust', {'new_price': 7.0, 'reason': '电价上调', 'eff_from': (TODAY + timedelta(days=10)).isoformat()})
np_ = get('os_price', r['id'])
ok('A6 调价申请：生成草稿新版本（调价额 / 幅度）', np_['status'] == 'draft' and np_['base_price'] == 7.0 and np_['prev_price'] == 6.5 and abs(np_['adj_amt'] - 0.5) < 1e-9)
ok('A7 草稿价目不参与取价', tx(lambda c: K.price_for(c, HT['id'], SEMI['id'], PROC['P55']['id'], 10))[0] == 6.5)
r = act('os_price', cur['id'], 'check')
ok('A8 取价核对：已入库回货的单价和价目一致', '一致' in r['text'], r['text'])
q = rows('os_qualify', material=SEMI['id'])[0]
ok('A9 资格临期预警（20 天）', q['warn'] and q['days_left'] == 20)
r = act('os_qualify', q['id'], 'renew', {'months': 6})
ok('A10 续期：失效日延长', get('os_qualify', q['id'])['eff_to'] > TODAY + timedelta(days=150), r['msg'])
qid = new('os_qualify', {'material': FG2['id'], 'process': PROC['P60']['id'], 'allowed': True, 'default_supplier': MC['id'], 'fa_pass': False})
ok('A11 首件没通过不能认可', raises(lambda: (act('os_qualify', qid, 'review'), act('os_qualify', qid, 'approve')))[0])
put('os_qualify', qid, {'fa_pass': True})
act('os_qualify', qid, 'approve')
ok('A12 认可通过：默认有效 1 年', get('os_qualify', qid)['status'] == 'approved' and get('os_qualify', qid)['eff_to'] == TODAY + timedelta(days=365))
with db.engine.begin() as c:
    db.update(c, 'os_qualify', qid, {'eff_to': TODAY - timedelta(days=1)}, raw=True)
    track.qualify_job(c)
ok('A13 后台作业：过期资格自动变“已过期”', get('os_qualify', qid)['status'] == 'expired')
with db.engine.begin() as c:
    db.set_setting(c, 'os_qualify_check', 'block', '')
ok('A14 资格拦截：参数 block 时没资格的物料下不了委外单', raises(lambda: new('outsource_order', {'supplier': HT['name'], 'material': FG2['id'], 'qty': 10, 'mode': 'issue',
                                                                                 'process': PROC['P60']['id']}))[0])
with db.engine.begin() as c:
    db.set_setting(c, 'os_qualify_check', 'warn', '')

# ───────────────────────── B 用料清单 ─────────────────────────
section('B 用料清单')
oid = new('outsource_order', {'supplier': MC['name'], 'material': FG['id'], 'qty': 100, 'mode': 'issue', 'process': PROC['P60']['id'], 'unit_price': 18.5,
                              'due': (datetime.combine(TODAY + timedelta(days=6), time(17)).isoformat())})
r = act('outsource_order', oid, 'make_bom')
B = get('os_bom', r['id'])
bl = {x['material']: x for x in lines('os_bom_line', 'bom', B['id'])}
ok('B1 生成用料清单：从标准 BOM 复制组件（损耗取资格的标准损耗 1%）', set(bl) == {SEMI['id'], mats['AUX-SHOT']['id']} and bl[SEMI['id']]['loss_pct'] == 1.0)
ok('B2 应发数量 = 委外数量 × 单位用量 × (1 + 损耗)', abs(bl[SEMI['id']]['qty_need'] - 101) < 1e-9, bl[SEMI['id']]['qty_need'])
with db.engine.begin() as c:
    db.set_setting(c, 'os_need_formula', 'net', '')
act('os_bom', B['id'], 'recalc')
ok('B3 参数“不含损耗”：应发 = 100', abs(lines('os_bom_line', 'bom', B['id'])[0]['qty_need'] - 100) < 1e-9)
with db.engine.begin() as c:
    db.set_setting(c, 'os_need_formula', 'with_loss', '')
act('os_bom', B['id'], 'recalc')
shot = bl[mats['AUX-SHOT']['id']]
put('os_bom_line', shot['id'], {'supply': 'supplier'})
ok('B4 供应商自备的组件不计应发', get('os_bom_line', shot['id'])['qty_need'] == 0 and get('os_bom', B['id'])['n_supplier'] == 1)
ok('B5 还没发料：齐套状态 = 缺料', get('os_bom', B['id'])['kit_status'] == 'short')
act('os_bom', B['id'], 'approve')

# ───────────────────────── C 发料 / 退料 / 补料 ─────────────────────────
section('C 发料 / 退料 / 补料')
blank0 = tx(lambda c: K.onhand(c, SEMI['id']))
iid = new('os_issue', {'order': oid, 'kind': 'issue', 'warehouse': W['W-BLANK']['id']})
il = lines('os_issue_line', 'issue', iid)
ok('C1 新建发料单自动按用料清单带出待发数量', len(il) == 1 and abs(il[0]['qty'] - 101) < 1e-9)
ok('C2 没审核不能过账', raises(lambda: act('os_issue', iid, 'post'))[0])
act('os_issue', iid, 'approve')
act('os_issue', iid, 'post')
st = next(s for s in rows('os_stock') if s['supplier'] == MC['name'] and s['material'] == SEMI['id'])
osw = get('warehouse', code='OS-' + MC['name'])
osq = sum(s['qty'] for s in rows('stock', material=SEMI['id'], warehouse=osw['id']))
ok('C3 过账：供应商库存入账、委外仓库存同步、本方库存减少', abs(tx(lambda c: K.onhand(c, SEMI['id'])) - (blank0 - 101)) < 1e-6 and abs(osq - st['balance']) < 1e-6,
   (st['balance'], osq))
ok('C4 用料清单回写已发数量、齐套', abs(get('os_bom_line', bl[SEMI['id']]['id'])['qty_issued'] - 101) < 1e-9 and get('os_bom', B['id'])['kit_status'] == 'ok')
txn = [t for t in rows('os_stock_txn', stock=st['id']) if t['ref_doc'] == get('os_issue', iid)['code']]
ok('C5 流水：入账一笔，结存正确', len(txn) == 1 and txn[0]['qty_in'] == 101)
rid_ = new('os_issue', {'order': oid, 'kind': 'return', 'warehouse': W['W-BLANK']['id']})
new('os_issue_line', {'issue': rid_, 'material': SEMI['id'], 'qty': 1, 'warehouse': W['W-BLANK']['id']})
act('os_issue', rid_, 'approve')
act('os_issue', rid_, 'post')
ok('C6 退料：供应商库存出账，已发数量减少', abs(get('os_bom_line', bl[SEMI['id']]['id'])['qty_issued'] - 100) < 1e-9
   and abs(get('os_stock', st['id'])['balance'] - (st['balance'] - 1)) < 1e-9)
bad = new('os_issue', {'order': oid, 'kind': 'return', 'warehouse': W['W-BLANK']['id']})
new('os_issue_line', {'issue': bad, 'material': SEMI['id'], 'qty': 99999})
act('os_issue', bad, 'approve')
ok('C7 退料超过供应商结存被拦', raises(lambda: act('os_issue', bad, 'post'), 409)[0])

# ───────────────────────── D 委外入库 ─────────────────────────
section('D 委外入库')
rc = new('os_receipt', {'order': oid, 'warehouse': W['W-FG']['id']})
rl = lines('os_receipt_line', 'receipt', rc)
ok('D1 新建回货单：默认一行（未回数量），按阶梯价目取价', len(rl) == 1 and rl[0]['qty'] == 100 and rl[0]['price'] == 18.5 and rl[0]['price_src'], rl)
put('os_receipt_line', rl[0]['id'], {'qty': 60, 'qty_ok': None, 'qty_ng': 0})
uses = lines('os_receipt_use', 'receipt', rc)
ok('D2 组件耗用：标准 = 合格 × 单位用量 × (1 + 损耗)', len(uses) == 1 and abs(uses[0]['std_qty'] - 60.6) < 1e-9, uses)
ok('D3 默认必须先检验再入库', raises(lambda: act('os_receipt', rc, 'post'))[0])
r = act('os_receipt', rc, 'inspect')
ins = get('insp_record', r['id'])
ok('D4 回货检验单：GB/T 2828.1 AQL 1.0 一般 II（批量 60 → 字码 E，n = 13）', ins['qty_sample'] == 13 and ins['itype'] == 'IQC', r['msg'])
act('os_receipt', rc, 'judge', {'result': 'ok', 'qty_ng': 2})
R = get('os_receipt', rc)
ok('D5 判定：合格 58、不合格 2，加工费 = 58 × 18.5', R['qty_ok'] == 58 and R['qty_ng'] == 2 and abs(R['fee'] - 58 * 18.5) < 0.01 and R['insp_status'] == 'ok')
u = lines('os_receipt_use', 'receipt', rc)[0]
put('os_receipt_use', u['id'], {'act_qty': 64})
ok('D6 供应商报实耗：标记“已报”，重算时保留', get('os_receipt_use', u['id'])['manual'] and get('os_receipt_use', u['id'])['act_qty'] == 64)
fg0 = sum(s['qty'] for s in rows('stock', material=FG['id'], warehouse=W['W-FG']['id']))
bal0 = get('os_stock', st['id'])['balance']
r = act('os_receipt', rc, 'post')
R = get('os_receipt', rc)
fg1 = sum(s['qty'] for s in rows('stock', material=FG['id'], warehouse=W['W-FG']['id']))
ok('D7 入库：合格成品入成品库', abs(fg1 - fg0 - 58) < 1e-9, r['msg'])
ok('D8 倒冲：按实耗 64 扣供应商库存', abs(get('os_stock', st['id'])['balance'] - (bal0 - 64)) < 1e-9 and R['bf_status'] == 'done')
dsp = [d for d in rows('os_dispose') if d['receipt'] == rc]
ok('D9 不合格转处置单 + NCR', len(dsp) == 1 and dsp[0]['qty_ng'] == 2 and dsp[0]['ncr'] and get('ncr', dsp[0]['ncr'])['qty'] == 2)
O = get('outsource_order', oid)
ok('D10 回写委外单：已回 60、合格 58、部分收回', O['qty_back'] == 60 and O['qty_ok'] == 58 and O['status'] == 'partial')
rc2 = new('os_receipt', {'order': oid, 'warehouse': W['W-FG']['id']})
put('os_receipt_line', lines('os_receipt_line', 'receipt', rc2)[0]['id'], {'qty': 41, 'qty_ok': 41})
with db.engine.begin() as c:
    db.set_setting(c, 'os_insp_required', '0', '')
ok('D11 超过未回数量被拦（100 − 60 = 40）', raises(lambda: act('os_receipt', rc2, 'post'))[0])
put('os_receipt_line', lines('os_receipt_line', 'receipt', rc2)[0]['id'], {'qty': 40, 'qty_ok': 40})
act('os_receipt', rc2, 'post')
ok('D12 关掉“必须先检验”后可以直接入库；回齐后委外单 = 已收回', get('outsource_order', oid)['status'] == 'received')
with db.engine.begin() as c:
    db.set_setting(c, 'os_insp_required', '1', '')
op_o = new('outsource_order', {'supplier': HT['name'], 'material': SEMI['id'], 'qty': 20, 'mode': 'oper', 'process': PROC['P55']['id']})
rc3 = new('os_receipt', {'order': op_o, 'warehouse': W['W-BLANK']['id']})
act('os_receipt', rc3, 'inspect')
act('os_receipt', rc3, 'judge', {'result': 'ok'})
ok('D13 工序委外：没发出不能回货', raises(lambda: act('os_receipt', rc3, 'post'))[0])

# ───────────────────────── E 损耗 / 扣款 ─────────────────────────
section('E 损耗 / 扣款')
lo = next(x for x in by_order('os_loss', OA['id']) if x['component'] == SEMI['id'])
ok('E1 损耗台账（演示单）：合格 117、净用量 117、标准 118.17、实耗 126', lo['qty_good'] == 117 and abs(lo['std_use'] - 118.17) < 1e-6 and lo['act_use'] == 126,
   (lo['qty_good'], lo['std_use'], lo['act_use']))
ok('E2 超耗 = 实耗 − 标准 − 容差（0.5%）、判定超标准损耗', abs(lo['over_qty'] - round(126 - 118.17 - 118.17 * 0.005, 4)) < 1e-6 and lo['judge'] == 'over', lo['over_qty'])
ok('E3 批次明细', len(lines('os_loss_line', 'loss', lo['id'])) == 1)
lo2 = next(x for x in by_order('os_loss', oid) if x['component'] == SEMI['id'])
ok('E4 两批回货：实耗 64 + 40.4（第二批按标准）', abs(lo2['act_use'] - (64 + 40 * 1.01 * 1)) < 1e-6 and lo2['batches'] == 2, lo2['act_use'])
D = rows('os_deduct', loss=lo['id'])[0]
ok('E5 演示：超耗扣款单已初审（计划员），待复核', D['progress'] == 'review' and D['first_by'], D['first_by'])
with db.engine.begin() as c:
    db.update(c, 'os_deduct', D['id'], {'first_by': ADMIN.get('name') or ADMIN['username']}, raw=True)
ok('E6 双人复核：复核人不能是初审人', raises(lambda: act('os_deduct', D['id'], 'approve'), 403)[0])
act('os_deduct', D['id'], 'partial', {'amount': round(D['amount_apply'] * 0.8, 2), 'reason': '装夹报废一半算本方'}, user=PLAN)
D2 = get('os_deduct', D['id'])
ok('E7 部分核准：核准 80%、核减 20%', D2['progress'] == 'approved' and abs(D2['amount_cut'] - round(D['amount_apply'] - round(D['amount_apply'] * 0.8, 2), 2)) < 0.01)
ok('E8 损耗台账判定 → 已扣款', get('os_loss', lo['id'])['judge'] == 'deducted')
r = act('os_loss', lo2['id'], 'deduct', {'resp': 'supplier'})
D3 = get('os_deduct', r['id'])
ok('E9 从损耗台账开扣款单（超耗量 × 标准成本）', D3['progress'] == 'first' and abs(D3['amount_apply'] - get('os_loss', lo2['id'])['over_amt']) < 0.01)
act('os_deduct', D3['id'], 'reject', {'note': 'x'})
ok('E10 驳回', get('os_deduct', D3['id'])['progress'] == 'rejected')
r = act('os_loss', lo['id'], 'review_std')
ok('E11 标准损耗率复核（历史 2 单以上给建议）', '75' in r['msg'] or '不够' in r['msg'], r['msg'])
sup = new('os_issue', {'order': OA['id'], 'kind': 'supplement', 'receipt': by_order('os_receipt', OA['id'])[0]['id'],
                       'resp': 'supplier', 'deduct': True, 'warehouse': W['W-BLANK']['id']})
act('os_issue', sup, 'from_over')
sl = lines('os_issue_line', 'issue', sup)
ok('E12 按超耗生成补料（数量 = 超耗量，带扣款金额）', len(sl) == 1 and abs(sl[0]['qty'] - lo['over_qty']) < 1e-6 and sl[0]['deduct_amount'] > 0, sl)
act('os_issue', sup, 'approve')
r = act('os_issue', sup, 'post')
ok('E13 补料过账：开补料扣款单', '扣款单' in r['msg'] and any(d['source'] == 'supplement' for d in rows('os_deduct')), r['msg'])

# ───────────────────────── F 结算 ─────────────────────────
section('F 结算')
S = next(s for s in rows('os_settle') if s['supplier'] == HT['name'])
sl = lines('os_settle_line', 'settle', S['id'])
ok('F1 演示结算单（热处理）：加工费 = 148 × 6.5，对方已确认', abs(S['fee'] - 148 * 6.5) < 0.01 and S['recon'] == 'confirmed', (S['fee'], S['recon']))
r = act('os_settle', S['id'], 'add_deduct', {'amount': 50, 'reason': '包装不合规'})
S = get('os_settle', S['id'])
ok('F2 登记其他扣款：应付净额 = 加工费 − 扣款；税额 13%', abs(S['net'] - (148 * 6.5 - 50)) < 0.01 and abs(S['tax'] - round(S['net'] * 0.13, 2)) < 0.01)
pay0 = tx(lambda c: __import__('smartmom.erp.purchase', fromlist=['payable']).payable(c, HT['id']))
act('os_settle', S['id'], 'confirm')
rcpB = [r for r in by_order('os_receipt', OB['id']) if r['status'] == 'posted'][0]
ok('F3 确认：回货行已结算、回货单结算状态、委外单已结算数量', get('os_receipt', rcpB['id'])['settle_status'] == 'done' and get('outsource_order', OB['id'])['qty_settled'] == 148)
pay1 = tx(lambda c: __import__('smartmom.erp.purchase', fromlist=['payable']).payable(c, HT['id']))
ok('F4 应付余额加上委外结算价税合计', abs(pay1 - pay0 - S['total']) < 0.01, (pay0, pay1, S['total']))
r = act('os_settle', S['id'], 'to_invoice', {'invoice_no': 'FP-0001'})
inv = get('ap_invoice', r['id'])
S = get('os_settle', S['id'])
ok('F5 下推供应商发票：金额 = 应付净额，已开票回写', abs(inv['total'] - S['total']) < 0.01 and abs(S['invoiced'] - S['total']) < 0.01 and S['uninvoiced'] == 0)
ok('F6 全部开票后不能再下推', raises(lambda: act('os_settle', S['id'], 'to_invoice'))[0])
act('ap_invoice', inv['id'], 'void')
ok('F7 发票作废：结算单已开票退回 0', get('os_settle', S['id'])['invoiced'] == 0)
from smartmom.erp import core as ERP  # noqa: E402
iv2 = tx(lambda c: ERP.save_doc(c, 'ap_invoice', {'supplier': HT['id'], 'invoice_date': TODAY.isoformat(), 'lines': [{'os_settle': S['id']}]}, ADMIN))
ok('F8 采购发票（ERP 单据）可以对应委外结算单：金额自动带出', abs(get('ap_invoice', iv2)['total'] - S['total']) < 0.01 and abs(get('os_settle', S['id'])['invoiced'] - S['total']) < 0.01)
ok('F9 ERP 开票超额被拦', raises(lambda: tx(lambda c: ERP.save_doc(c, 'ap_invoice', {'supplier': HT['id'], 'lines': [{'os_settle': S['id'], 'amount': 10}]}, ADMIN)), 409)[0])
ids = tx(lambda c: ledger.generate(c, MC['name'], TODAY, ADMIN))
S2 = get('os_settle', ids[0])
kinds = {x['kind'] for x in lines('os_settle_line', 'settle', S2['id'])}
ok('F10 生成机加厂结算：加工费 + 超耗扣款（已核准的扣款单）', {'fee', 'loss'} <= kinds and S2['loss_deduct'] > 0, kinds)
ok('F11 没对账确认不能确认结算', raises(lambda: act('os_settle', S2['id'], 'confirm'))[0])
act('os_settle', S2['id'], 'send')
act('os_settle', S2['id'], 'supplier_reply', {'result': 'disputed', 'note': '扣款金额有异议'})
ok('F12 对方有异议', get('os_settle', S2['id'])['recon'] == 'disputed')
act('os_settle', S2['id'], 'supplier_reply', {'result': 'confirmed'})
act('os_settle', S2['id'], 'confirm')
ok('F13 确认后扣款单 = 已在结算扣回', all(get('os_deduct', x['deduct_doc'])['progress'] == 'settled' for x in lines('os_settle_line', 'settle', S2['id']) if x['deduct_doc']))
ok('F14 已结算的回货行不会再进新结算单', not tx(lambda c: ledger.generate(c, HT['name'], TODAY, ADMIN)))

# ───────────────────────── G 供应商库存对账 ─────────────────────────
section('G 供应商库存对账')
s = get('os_stock', st['id'])
act('os_stock', s['id'], 'recon_start')
book = get('os_stock', s['id'])['recon_book']
r = act('os_stock', s['id'], 'recon_confirm', {'qty': round(book * 1.003, 4)})
ok('G1 容差内（0.5%）确认：自动调账', get('os_stock', s['id'])['recon_status'] == 'confirmed' and abs(get('os_stock', s['id'])['balance'] - round(book * 1.003, 4)) < 1e-4, r['msg'])
act('os_stock', s['id'], 'recon_archive')
ok('G2 归档', get('os_stock', s['id'])['recon_status'] == 'archived')
act('os_stock', s['id'], 'recon_start')
act('os_stock', s['id'], 'recon_confirm', {'qty': 0})
ok('G3 超容差：存在争议，不调账', get('os_stock', s['id'])['recon_status'] == 'disputed' and get('os_stock', s['id'])['balance'] > 0)
with db.engine.begin() as c:
    tt = TABLES['os_stock_txn']
    first = db.rows(c, 'os_stock_txn', tt.c.stock == s['id'], order=tt.c.id)[0]
    db.update(c, 'os_stock_txn', first['id'], {'time': datetime.now() - timedelta(days=100)}, raw=True)
    K.refresh_age(c, s['id'])
ok('G4 账龄：按先进先出，最老的未耗用入账距今天数', get('os_stock', s['id'])['age_days'] >= 0 and get('os_stock', s['id'])['age_band'] in ('d30', 'd60', 'd90', 'd90p'))
ag = tx(lambda c: ledger.aging(c))
ok('G5 账龄分析：按供应商汇总', any(a['supplier'] == MC['name'] and a['amount'] > 0 for a in ag), ag[:2])
r = act('os_stock', s['id'], 'refresh')
ok('G6 重算期间：期初 + 入账 − 出账 = 期末', '期末' in r['msg'], r['msg'])

# ───────────────────────── H 进度 / 催货 ─────────────────────────
section('H 进度 / 催货')
P = by_order('os_progress', OA['id'])[0]
ops = lines('os_progress_op', 'progress', P['id'])
ok('H1 进度单：工序取工艺路线从 CNC 开始（去掉入库）', ops and ops[0]['process'] == PROC['P60']['id'] and all('入库' not in (x['op_name'] or '') for x in ops), [x['op_name'] for x in ops])
r = act('os_progress', P['id'], 'report', {'seq': ops[-1]['seq'], 'qty_in': 100, 'qty_out': 90, 'qty_ng': 1})
P2 = get('os_progress', P['id'])
ok('H2 登记进度：完工率、在制、预计完工', P2['qty_done'] >= 89 and P2['est_finish'] is not None and P2['pct'] > 0, r['msg'])
ok('H3 不良大于产出被拦', raises(lambda: act('os_progress', P['id'], 'report', {'qty_out': 1, 'qty_ng': 5}))[0])
CH = [x for x in by_order('os_chase', OC['id'])]
ok('H4 演示：逾期单有预警（已逾期、风险高）且已催货、已回复', CH and CH[0]['wtype'] == 'overdue' and CH[0]['chase_status'] == 'replied' and CH[0]['promise_date'], CH and CH[0])
r = act('os_chase', CH[0]['id'], 'escalate')
ok('H5 升级上报：通知经理', get('os_chase', CH[0]['id'])['escalated'] and any(n['to_role'] == 'manager' for n in rows('notice')))
r = act('os_chase', CH[0]['id'], 'chase', {'method': 'email'})
ok('H6 催货：记录 + 次数 + 默认催货内容', get('os_chase', CH[0]['id'])['chase_count'] == 2 and len(lines('os_chase_log', 'chase', CH[0]['id'])) == 2 and r['text'], r['text'][:80])
with db.engine.begin() as c:
    n = track.refresh_chase(c)
ok('H7 刷新预警：逾期 / 临期的单', n >= 1)

# ───────────────────────── I 齐套 ─────────────────────────
section('I 齐套')
k = [x for x in rows('os_kit') if x['order'] == OC['id']][0]
kl = lines('os_kit_line', 'kit', k['id'])
ok('I1 齐套分析：逾期单缺料（供应商持有 + 本方可用 < 应备）', k['kit_status'] in ('short', 'partial') and k['short_count'] >= 1 and any(x['sup'] > 0 for x in kl), (k['kit_status'], k['kit_sets']))
ok('I2 供应商自备的组件判齐套', any(x['supply'] == 'supplier' and x['judge'] == 'ok' for x in kl))
n0 = len(rows('purchase_req'))
act('os_kit', k['id'], 'shortage')
ok('I3 生成缺料请购单', len(rows('purchase_req')) > n0)
r = act('os_kit', k['id'], 'release_kit')
ok('I4 按可开工量下达：生成发料单草稿', get('os_issue', r['id'])['status'] == 'draft' if k['kit_sets'] else True, r.get('msg'))
r = act('outsource_order', OA['id'], 'kit')
ok('I5 委外单上点“齐套分析”', 'id' in r and get('os_kit', r['id'])['order'] == OA['id'], r['msg'])

# ───────────────────────── J 处置 / 退货 / 返工 ─────────────────────────
section('J 处置 / 退货 / 返工')
rcx = new('os_receipt', {'order': OA['id'], 'warehouse': W['W-FG']['id']})
put('os_receipt_line', lines('os_receipt_line', 'receipt', rcx)[0]['id'], {'qty': 10, 'qty_ok': 4, 'qty_ng': 6})
act('os_receipt', rcx, 'inspect')
act('os_receipt', rcx, 'judge', {'result': 'ng', 'qty_ng': 6})
act('os_receipt', rcx, 'post')
d = [x for x in rows('os_dispose') if x['receipt'] == rcx][0]
for ln_ in lines('os_dispose_line', 'dispose', d['id']):
    crud.delete_('os_dispose_line', ln_['id'], ADMIN)
for m_, q_ in (('concession', 1), ('return', 2), ('rework', 2), ('scrap', 1)):
    new('os_dispose_line', {'dispose': d['id'], 'method': m_, 'qty': q_, 'resp': 'supplier', 'bearer': 'supplier'})
fg0 = sum(s['qty'] for s in rows('stock', material=FG['id'], warehouse=W['W-FG']['id']))
r = act('os_dispose', d['id'], 'execute')
fg1 = sum(s['qty'] for s in rows('stock', material=FG['id'], warehouse=W['W-FG']['id']))
dl = {x['method']: x for x in lines('os_dispose_line', 'dispose', d['id'])}
ok('J2 让步 1 件入库', abs(fg1 - fg0 - 1) < 1e-9)
ok('J3 退回 → 委外退货单；返工 → 返工委外单；报废供应商承担 → 扣款单', dl['return']['pushed'].startswith('WT') and dl['rework']['pushed'].startswith('FG')
   and dl['scrap']['pushed'].startswith('KK'), [x['pushed'] for x in dl.values()])
ok('J4 NCR 关闭', get('ncr', d['ncr'])['status'] == 'closed')
rt = get('os_return', code=dl['return']['pushed'])
act('os_return', rt['id'], 'approve')
act('os_return', rt['id'], 'ship')
r = act('os_return', rt['id'], 'claim', {'amount': 30, 'reason': '运费'})
ok('J5 退货：审核、退出、索赔（扣款单）', get('os_return', rt['id'])['status'] == 'shipped' and get('os_return', rt['id'])['claim_total'] == 30 and 'KK' in r['msg'])
rcb = new('os_receipt', {'order': OA['id'], 'warehouse': W['W-FG']['id'], 'os_return': rt['id']})
put('os_receipt_line', lines('os_receipt_line', 'receipt', rcb)[0]['id'], {'qty': 2, 'qty_ok': 2})
act('os_receipt', rcb, 'inspect')
act('os_receipt', rcb, 'judge', {'result': 'ok'})
act('os_receipt', rcb, 'post')
ok('J6 返工后的货用委外入库收：退货单已返回、关闭（不重复计委外单已回数量）', get('os_return', rt['id'])['qty_back'] == 2 and get('os_return', rt['id'])['status'] == 'closed')
fw = get('os_rework', code=dl['rework']['pushed'])
put('os_rework', fw['id'], {'claim': True, 'coef': 1.2})
act('os_rework', fw['id'], 'release')
r = act('os_rework', fw['id'], 'reassign', {'supplier': SUP['S103']['name'], 'reason': '原厂产能不足'})
ok('J7 改派：记原供应商、向原供应商开索赔扣款单', get('os_rework', fw['id'])['orig_supplier'] == MC['name'] and '扣款单' in r['msg'])
r = act('os_rework', fw['id'], 'receive', {'qty_ok': 2, 'qty_ng': 0})
F = get('os_rework', fw['id'])
ok('J8 返工回货：合格入库、返工后检验单、返工单价 = 原单价 × 系数、供应商承担时本方应付 0', F['qty_ok'] == 2 and F['insp_record'] and abs(F['rework_price'] - round(18.5 * 1.2, 4)) < 1e-6
   and F['our_payable'] == 0 and F['back_status'] == 'full')
r = act('os_dispose', d['id'], 'open_scar')
ok('J9 开 SCAR', get('scar', r['id'])['supplier'] == MC['name'])
d2 = [x for x in rows('os_dispose') if x['status'] == 'draft']
if d2:
    l2 = lines('os_dispose_line', 'dispose', d2[0]['id'])
    put('os_dispose_line', l2[0]['id'], {'qty': (l2[0]['qty'] or 0) + 5})
    ok('J10 处置数量合计不等于不合格数被拦', raises(lambda: act('os_dispose', d2[0]['id'], 'execute'))[0])

# ───────────────────────── K 变更 / 模式 ─────────────────────────
section('K 变更 / 模式')
ch = rows('os_change')[0]
r = act('os_change', ch['id'], 'analyze')
ok('K1 影响分析（规则版）', '交期' in r['text'], r['text'][:80])
act('os_change', ch['id'], 'submit')
act('os_change', ch['id'], 'approve')
act('os_change', ch['id'], 'apply')
ok('K2 生效：委外单交期改了', get('outsource_order', ch['order'])['due'].date() == ch['new_due'] and get('os_change', ch['id'])['status'] == 'applied')
c2 = new('os_change', {'order': OA['id'], 'new_qty': 1})
act('os_change', c2, 'submit')
act('os_change', c2, 'approve')
ok('K3 新数量小于已回货被拦', raises(lambda: act('os_change', c2, 'apply'))[0])
with db.engine.begin() as c:
    db.set_setting(c, 'os_modes', 'issue,oper', '')
ok('K4 委外模式没启用（买断）被拦', raises(lambda: new('outsource_order', {'supplier': MC['name'], 'material': FG['id'], 'qty': 5, 'mode': 'buyout'}))[0])
with db.engine.begin() as c:
    db.set_setting(c, 'os_modes', 'issue,buyout,direct,oper', '')

# ───────────────────────── L 委外需求 ─────────────────────────
section('L 委外需求')
with db.engine.begin() as c:
    run_id = db.insert(c, 'mrp_run', {'status': 'done'}) if 'mrp_run' in TABLES else None
    sid = db.insert(c, 'mrp_suggestion', {'run': run_id, 'kind': 'make', 'material': FG['id'], 'qty': 80, 'need_date': TODAY + timedelta(days=10),
                                          'release_date': TODAY + timedelta(days=3), 'reason': '销售订单 SO-001', 'status': 'new'})
dem = tx(lambda c: track.demand(c))
ok('L1 委外需求：MRP 建议里有委外资格的物料（建议加工方 = 默认供应商）', any(x['id'] == sid and x['supplier'] == MC['name'] for x in dem), dem[:1])
r = asgi('POST', f'/api/out/demand/{sid}/to_order')
no = get('outsource_order', r['json']['id']) if r['status'] == 200 else None
ok('L2 转委外单：发料委外 + 自动生成用料清单 + 建议已下达', no and no['mode'] == 'issue' and docs.bom_of(db.engine.connect(), no['id']) and get('mrp_suggestion', sid)['status'] == 'released',
   r['json'])
ok('L3 不能重复下达', asgi('POST', f'/api/out/demand/{sid}/to_order')['status'] == 400)

# ───────────────────────── M 实体 / 接口 ─────────────────────────
section('M 实体 / 接口')
meta = asgi('GET', '/api/meta')
ents = {e['name']: e for e in (meta['json'] or {}).get('entities', [])}
ok('M1 /api/meta：lifecycle、action_forms、AI 动作', ents.get('os_deduct', {}).get('lifecycle', {}).get('field') == 'progress' and 'partial' in ents.get('os_deduct', {}).get('action_forms', {})
   and 'ai' in ents.get('os_receipt', {}).get('actions', {}), list(ents)[:3])
internal = {e.name for e in ENTITIES_OUT if e.internal}
made = 0
for e in ENTITIES_OUT:
    if e.internal or e.name in ('os_bom_line', 'os_issue_line', 'os_receipt_line', 'os_receipt_use', 'os_price_tier', 'os_qualify_sup', 'os_settle_line', 'os_progress_op',
                                 'os_chase_log', 'os_dispose_line', 'os_return_line'):
        continue
    made += 1
ok('M2 新实体数（可以手工新建的单据 / 档案）', made >= 12, made)
for ent, data in (('os_bom', {'order': OC['id']}), ('os_issue', {'order': OC['id'], 'kind': 'return'}), ('os_receipt', {'order': OC['id'], 'warehouse': W['W-FG']['id']}),
                  ('os_deduct', {'supplier': MC['name'], 'amount_apply': 1}), ('os_price', {'supplier': MC['id'], 'material': FG2['id'], 'base_price': 1}),
                  ('os_qualify', {'material': FG2['id']}), ('os_settle', {'supplier': SUP['S103']['name'], 'settle_date': TODAY.isoformat()}),
                  ('os_progress', {'order': OC['id']}), ('os_chase', {'order': OC['id'], 'supplier': MC['name']}), ('os_dispose', {'qty_ng': 1, 'order': OC['id']}),
                  ('os_return', {'order': OC['id']}), ('os_rework', {'supplier': MC['name'], 'material': FG['id'], 'qty': 1}), ('os_change', {'order': OC['id'], 'reason': 'x'})):
    try:
        i = new(ent, data)
        put(ent, i, {'remark': 'x'} if any(f.name == 'remark' for e in ENTITIES_OUT if e.name == ent for f in e.fields) else {})
        rr = asgi('GET', f'/api/e/{ent}?size=5')
        okk = rr['status'] == 200 and rr['json']['total'] >= 1
        crud.delete_(ent, i, ADMIN)
        ok(f'M3 增删改查 {ent}', okk and not get(ent, i))
    except HTTPException as ex:
        ok(f'M3 增删改查 {ent}', False, ex.detail)
for path in ('/api/out/overview', '/api/out/dashboard', '/api/out/exec_rate', '/api/out/ontime', '/api/out/loss_analysis', '/api/out/wip', '/api/out/op_board', '/api/out/demand',
             '/api/out/kit', '/api/out/stock/aging', '/api/out/params'):
    rr = asgi('GET', path)
    ok(f'M4 接口 {path}', rr['status'] == 200 and rr['json'] is not None, str(rr['json'])[:120])
ov = asgi('GET', '/api/out/overview')['json']
ok('M5 总览：11 个节点、带数量和链接', len(ov['nodes']) == 11 and all('path' in n for n in ov['nodes']))
db_ = asgi('GET', '/api/out/dashboard')['json']['kpi']
ok('M6 仪表板 KPI', {'orders_open', 'wip_amount', 'ontime_rate', 'over_amount', 'stock_amount', 'unsettled'} <= set(db_), db_)
rr = asgi('PUT', '/api/out/params', {'os_loss_tol_pct': '1.0'})
ok('M7 参数保存', rr['status'] == 200 and tx(lambda c: K.pf(c, 'os_loss_tol_pct')) == 1.0)
ok('M8 参数：未知键 400', asgi('PUT', '/api/out/params', {'nope': 1})['status'] == 400)
for ent in ('os_receipt', 'os_stock', 'os_loss', 'os_settle', 'os_kit', 'os_progress', 'os_qualify', 'os_price', 'os_dispose', 'os_chase', 'os_deduct', 'os_rework', 'os_return'):
    x = rows(ent)[0]
    r = act(ent, x['id'], 'ai')
    ok(f'M9 AI 分析（规则版）{ent}', r.get('text'), r.get('text', '')[:60])
rr = asgi('POST', f'/api/out/ai/mrp_suggestion/{sid}')
ok('M10 AI：委外需求解释', rr['status'] == 200 and rr['json']['text'], rr['json'])
rr = asgi('POST', '/api/out/settle/generate', {'supplier': MC['name']})
ok('M11 接口：生成结算单', rr['status'] == 200)
rr = asgi('POST', '/api/out/chase/batch', {'ids': [CH[0]['id']]})
ok('M12 接口：批量催货', rr['status'] == 200 and get('os_chase', CH[0]['id'])['chase_count'] == 3)
rr = asgi('POST', '/api/out/kit/run', {})
ok('M13 接口：运行齐套分析', rr['status'] == 200 and rr['json']['items'])
from smartmom import docflow  # noqa: E402
codes = set(docflow.RULES)
ok('M14 单据转换规则登记（委外单 → 用料清单 / 发料 / 入库 / 进度，入库 → 补料 / 处置，处置 → 退货 / 返工）',
   {'OS-BOM', 'OS-ISS', 'OS-RCV', 'OS-PRG', 'OS-SUP', 'OS-DSP', 'OS-RET', 'OS-RWK'} <= codes, sorted(codes)[:12])
o5 = new('outsource_order', {'supplier': MC['name'], 'material': FG['id'], 'qty': 10, 'mode': 'issue', 'process': PROC['P60']['id']})
tid = tx(lambda c: docflow.push(c, 'OS-RCV', o5, user=ADMIN))
ok('M15 下推：委外单 → 委外入库（带出默认回货行）', get('os_receipt', tid)['order'] == o5 and lines('os_receipt_line', 'receipt', tid))
from smartmom import out as OUT  # noqa: E402
OUT.jobs()
ok('M16 后台作业跑一遍不报错', True)

n_ok = sum(1 for _, x in results if x)
print(f'\n{n_ok}/{len(results)} passed')
sys.exit(0 if n_ok == len(results) else 1)
