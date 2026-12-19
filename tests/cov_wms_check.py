"""仓储物流（wms）回归测试（不需要启动服务、不需要大模型）：python tests/cov_wms_check.py

A 过账底座：库位精确入 / 出 / 同仓移库、未指定库位按偏好扣、状态库存（待检不能发）、状态转换、货主库存、即时库存字段、别的模块未定位出库后的库位规整
B 过账检查：仓库未启用 / 初始化中、库位锁定、负库存、质量冻结批次、过期批次
C 单据：其他入库（自动审核、批号生成、效期）/ 其他出库（FIFO / FEFO 分配）/ 红冲、报废（金额定档逐级审批）、一步 / 两步调拨（在途、调入、损耗）、
  调拨申请下推（反写已下推）、移库、库存调整（数量 / 批次 / 状态）、状态转换（手工待检转良品限质检）、组装拆卸（BOM 带子件、成本）、属性变更（批号 / 货主）、
  初始库存单、库存冻结（批次冻结同时开 lot_hold、到期解冻）、生产入库（待检 → 检验合格自动转良品）
D 作业：收货待办（采购收货 → 扫码 → 完成 → 收货送检）、上架任务（入库生成、推荐库位、确认）、波次 → 拣货 → 发货作业（复核 / 装箱称重 / 发运 → 过账来源）、
  销售发货单按实拣库位过账、补货（低于下限补到上限、整箱取整）
E 盘点：方案 → 盘点单（快照、冻结库位）→ 录入 → 超阈值复盘 → 审核 → 盘盈 / 盘亏单（BOTP-34）→ 过账（解冻）→ 差异报告；循环盘点排期与按期生成
F 设备：上架下发搬运 → 内置模拟 RCS → 完成自动过账；RCS 回调（口令）、重复回报幂等；区域封锁；点位校验；告警处理
G 序列号：必录、重复入库拦截、出库校验在库、报废注销、唯一性范围不能改窄
H 报表：快照（可用 / 呆滞 / 周转 / ABC / 在途 / 库龄 / 安全 / 收发存 / 效期 / 批次台账 / 特殊库存）、期末结账后禁止过账、ABC 应用
J 查询页动作：在途差异 / 催货、效期冻结、批次追溯 / 标签、货主对账 / 寄售结算、释放软预留
I 接口与通用：参数页 / 覆盖 / 恢复默认、总览、工具按钮、/api/meta（页签 / 动作状态 / 表单）、每个新实体增删改查、AI 分析（规则版）、演示数据、后台作业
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
TMP = tempfile.mkdtemp(prefix='hm_wms_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ['MOM_DEMO'] = '1'
os.environ.setdefault('MOM_DEMO_LANG', 'zh')
os.environ.setdefault('MOM_LANG', 'zh')
URL = 'sqlite:///' + os.path.join(TMP, 'mes.db').replace(chr(92), '/')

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
from smartmom.schema import TABLES  # noqa: E402
from smartmom.schema_wm import ENTITIES_WM  # noqa: E402
from smartmom.wm import common as K, count, device, docs, master, params as P, reports, serial, stockops as S, strategy, tasks  # noqa: E402

ADMIN = auth.user_by_name('admin')
ADMIN.setdefault('role_list', [ADMIN.get('role')])
TODAY = K.today()


def get(ent, rid=None, **w):
    with db.engine.connect() as c:
        return db.get(c, ent, rid, **w)


def rows(ent, *conds, **w):
    with db.engine.connect() as c:
        return db.rows(c, ent, *conds, **w)


def lines(ent, pid, fk='doc'):
    with db.engine.connect() as c:
        return K.lines(c, ent, fk, pid)


def act(ent, rid, name, body=None, user=None):
    return crud.do_action(ent, rid, name, body or {}, user or ADMIN)


def new(ent, data, user=None):
    return crud.create(ent, data, user or ADMIN)['id']


def put(ent, rid, data):
    return crud.update_(ent, rid, data, ADMIN)


def tx(fn):
    with db.engine.begin() as c:
        return fn(c)


def asgi(method, path, body=None, headers=None, token=True):
    tok = auth.make_token(ADMIN)
    raw = json.dumps(body).encode() if body is not None else b''
    hdrs = [(b'content-type', b'application/json'), (b'content-length', str(len(raw)).encode()), (b'host', b'mom.local')]
    if token:
        hdrs.append((b'authorization', ('Bearer ' + tok).encode()))
    for k, v in (headers or {}).items():
        hdrs.append((k.lower().encode(), v.encode()))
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
            out['headers'] = {k.decode().lower(): v.decode() for k, v in m.get('headers') or []}
        elif m['type'] == 'http.response.body':
            out['body'] += m.get('body', b'')
    asyncio.run(APP(scope, receive, send))
    try:
        out['json'] = json.loads(out['body'] or b'null')
    except ValueError:
        out['json'] = None
    return out


def qty_at(m, wh, loc=..., lot=...):
    with db.engine.connect() as c:
        return round(sum(float(r['qty'] or 0) for r in S.stock_rows(c, m, wh, lot, loc)), 4)


def setp(**kw):
    tx(lambda c: P.save(c, kw))


# ───────────────────────── 测试数据：仓库 T-WH（存储 / 拣货 / 发货 / 待检区）、物料 ─────────────────────────
def setup(c):
    org = (db.rows(c, 'plant', limit=1) or [{}])[0].get('id')
    wh = db.insert(c, 'warehouse', {'code': 'T-WH', 'name': '测试仓', 'wtype': 'raw', 'inv_org': org, 'loc_mgmt': True, 'allow_neg': False})
    wh2 = db.insert(c, 'warehouse', {'code': 'T-WH2', 'name': '测试仓二', 'wtype': 'raw', 'inv_org': org, 'loc_mgmt': False, 'allow_neg': False})
    A = {}
    for code, typ in (('T-ST', 'store'), ('T-PK', 'pick'), ('T-SH', 'ship'), ('T-QC', 'qc')):
        A[typ] = db.insert(c, 'storage_area', {'code': code, 'name': code, 'warehouse': wh, 'atype': typ, 'mix_lot': True, 'restrict_out': False})
    L = {}
    for code, typ, seq in (('T-S1', 'store', 3), ('T-S2', 'store', 4), ('T-P1', 'pick', 1), ('T-P2', 'pick', 2), ('T-H1', 'ship', 9), ('T-Q1', 'qc', 8)):
        L[code] = db.insert(c, 'location', {'code': code, 'name': code, 'warehouse': wh, 'area': A[typ], 'capacity': 1000, 'pick_seq': seq})
    M = {}
    for code, mt, price, extra in (('T-M1', 'raw', 10, {'lot_ctrl': True, 'shelf_days': 100}), ('T-M2', 'raw', 5, {}), ('T-FG', 'fg', 100, {}),
                                   ('T-SN', 'fg', 50, {'sn_ctrl': True})):
        M[code] = db.insert(c, 'material', {'code': code, 'name': code, 'unit': '件', 'mtype': mt, 'price': price, **extra})
    db.insert(c, 'bom', {'product': M['T-FG'], 'component': M['T-M1'], 'qty': 2})
    db.insert(c, 'bom', {'product': M['T-FG'], 'component': M['T-M2'], 'qty': 1})
    return wh, wh2, A, L, M, org


WH, WH2, AREA, LOC, MAT, ORG = tx(setup)
tx(lambda c: db.set_setting(c, 'esign_off', 'lot_hold.release'))     # 测试里手工解冻批次不走电子签名
M1, M2, FG, SNM = MAT['T-M1'], MAT['T-M2'], MAT['T-FG'], MAT['T-SN']


def misc_in(lines_, wh=WH, post=True, **head):
    rid = new('wm_misc_in', {'doc_type': 'other', 'doc_date': TODAY.isoformat(), 'warehouse': wh, 'reason': 'test', **head})
    for i, ln in enumerate(lines_):
        new('wm_misc_in_line', {'doc': rid, 'seq': (i + 1) * 10, **ln})
    if post:
        act('wm_misc_in', rid, 'submit')
        act('wm_misc_in', rid, 'post')
    return rid


# ═════════════════════════ A 过账底座 ═════════════════════════
section('A 过账底座')
r1 = misc_in([{'material': M1, 'qty': 50, 'location': LOC['T-S1'], 'lot': 'L-A', 'mfg_date': (TODAY - timedelta(days=60)).isoformat(), 'unit_cost': 12},
              {'material': M1, 'qty': 30, 'location': LOC['T-P1'], 'lot': 'L-B', 'mfg_date': (TODAY - timedelta(days=10)).isoformat(), 'unit_cost': 11},
              {'material': M2, 'qty': 40, 'location': LOC['T-S2']}])
h = get('wm_misc_in', r1)
ok('A1 其他入库：提交即自动审核（不在需审批清单）→ 确认入库', h['status'] == 'approved' and h['appr_status'] == 'none' and h['exec_status'] == 'done', h['status'])
ok('A2 库位精确入库', qty_at(M1, WH, LOC['T-S1'], 'L-A') == 50 and qty_at(M1, WH, LOC['T-P1'], 'L-B') == 30)
ml = get('mat_lot', lot='L-A', material=M1)
ok('A3 批次档案带效期（生产日期 + 保质期）', ml and ml['expiry'] == TODAY - timedelta(days=60) + timedelta(days=100), ml and ml['expiry'])
st = get('stock', material=M1, warehouse=WH, location=LOC['T-S1'], lot='L-A')
ok('A4 即时库存字段刷新（良品 / 可用 / 到期 / FEFO 顺位 / 金额）', st['wm_good'] == 50 and st['wm_avail'] == 50 and st['wm_expiry'] and st['wm_fefo'] in (1, 2) and st['wm_amount'] > 0,
   {k: st[k] for k in ('wm_good', 'wm_avail', 'wm_expiry', 'wm_fefo', 'wm_amount')})
tx(lambda c: S.post(c, 'transfer', M2, 10, WH, loc=LOC['T-S2'], to_loc=LOC['T-P2'], ref='T', rd='move'))
ok('A5 同仓移库：库位落点精确（总量不变）', qty_at(M2, WH, LOC['T-S2']) == 30 and qty_at(M2, WH, LOC['T-P2']) == 10 and qty_at(M2, WH) == 40)
tid = tx(lambda c: S.post(c, 'in', M2, 5, WH, ref='T-QC', state='qc', rd='misc_in', loc=LOC['T-Q1']))
with db.engine.connect() as c:
    ok('A6 状态库存：入待检', S.states_at(c, M2, WH, LOC['T-Q1'], None).get('qc') == 5 and S.good_at(c, M2, WH, LOC['T-Q1'], None) == 0)
    t = db.get(c, 'stock_txn', tid)
    ok('A7 流水扩展：收发类型 / 状态 / 成本', t['wm_rd'] and t['wm_state'] == 'qc' and t['wm_cost'] is not None, (t['wm_rd'], t['wm_state']))
okb, det = raises(lambda: tx(lambda c: S.post(c, 'out', M2, 5, WH, loc=LOC['T-Q1'], ref='X')), 409)
ok('A8 待检库存不能发出（非良品管控）', okb, det)
tx(lambda c: S.change_state(c, M2, WH, LOC['T-Q1'], None, 'qc', 'good', 5, 'T', 'tester'))
with db.engine.connect() as c:
    ok('A9 状态转换：待检 → 良品；状态流水', S.good_at(c, M2, WH, LOC['T-Q1'], None) == 5 and db.rows(c, 'wm_state_log', limit=1))
tx(lambda c: S.post(c, 'in', M2, 4, WH, loc=LOC['T-S2'], ref='T-CS', owner_type='consign', owner='SUP-1', rd='misc_in'))
with db.engine.connect() as c:
    ok('A10 货主库存：寄售', S.owners_at(c, M2, WH, LOC['T-S2'], None).get(('consign', 'SUP-1')) == 4)


def erp_out(c):
    from smartmom.services.warehouse import move
    move(c, 'out', M1, 40, WH, lot='L-B', ref='ERP-X', who='t', reason='销售发货')
okn, det = raises(lambda: tx(erp_out))
ok('A11 别的模块未定位出库超过批次在库被拦（负库存不允许）', okn, det)


def erp_out2(c):
    from smartmom.services.warehouse import move
    tx_ = S.post(c, 'in', M1, 20, WH, lot='L-B', ref='T-NOLOC', rd='misc_in', no_putaway=True)
    move(c, 'out', M1, 35, WH, lot='L-B', ref='ERP-Y', who='t', reason='销售发货')
    return tx_
tx(erp_out2)
with db.engine.connect() as c:
    mp = S.loc_map(c, M1, WH, 'L-B')
ok('A12 未定位出库后库位规整：没有负数行，总量 = 30 + 20 − 35', all(v >= -1e-9 for v in mp.values()) and abs(sum(mp.values()) - 15) < 1e-6, mp)

# ═════════════════════════ B 过账检查 ═════════════════════════
section('B 过账检查')
tx(lambda c: db.update(c, 'warehouse', WH2, {'wm_enable': 'off'}, raw=True))
okb, det = raises(lambda: tx(lambda c: S.post(c, 'in', M2, 1, WH2, ref='X')), 409)
ok('B1 仓库未启用：不能出入库', okb, det)
tx(lambda c: db.update(c, 'warehouse', WH2, {'wm_enable': 'on', 'wm_init': 'doing'}, raw=True))
okb, det = raises(lambda: tx(lambda c: S.post(c, 'in', M2, 1, WH2, ref='X')), 409)
ok('B2 初始化中：只能写期初', okb, det)
tx(lambda c: db.update(c, 'location', LOC['T-S2'], {'wm_lock': 'freeze', 'wm_lock_ref': 'T'}, raw=True))
okb, det = raises(lambda: tx(lambda c: S.post(c, 'out', M2, 1, WH, loc=LOC['T-S2'], ref='X')), 409)
ok('B3 库位锁定：不能出入库', okb, det)
tx(lambda c: db.update(c, 'location', LOC['T-S2'], {'wm_lock': 'none', 'wm_lock_ref': None}, raw=True))
okb, det = raises(lambda: tx(lambda c: S.post(c, 'out', M2, 999, WH, loc=LOC['T-S2'], ref='X')), 409)
ok('B4 负库存：仓库不允许时拦下', okb, det)
setp(wm_neg='allow')
okn, _ = raises(lambda: tx(lambda c: (S.post(c, 'out', M2, 999, WH, loc=LOC['T-S2'], ref='X'), (_ for _ in ()).throw(HTTPException(418, 'rollback')))), 418)
ok('B5 库存控制策略“一律允许”时放行（测试后回滚）', okn)
setp(wm_neg='follow')
hid = new('lot_hold', {'lot': 'L-A', 'material': M1, 'reason': '测试冻结'})
okb, det = raises(lambda: tx(lambda c: S.post(c, 'out', M1, 1, WH, loc=LOC['T-S1'], lot='L-A', ref='X')), 409)
ok('B6 质量冻结批次不能出库', okb, det)
act('lot_hold', hid, 'release', {'note': 'ok'})
misc_in([{'material': M1, 'qty': 5, 'location': LOC['T-S2'], 'lot': 'L-OLD', 'expiry': (TODAY - timedelta(days=1)).isoformat()}])
setp(wm_block_expired='1')
okb, det = raises(lambda: tx(lambda c: S.post(c, 'out', M1, 1, WH, loc=LOC['T-S2'], lot='L-OLD', ref='X')), 409)
ok('B7 过期批次不能发出（参数开时）', okb, det)
setp(wm_block_expired='0')

# ═════════════════════════ C 单据 ═════════════════════════
section('C 单据')
mo = new('wm_misc_out', {'doc_type': 'use', 'doc_date': TODAY.isoformat(), 'warehouse': WH, 'purpose': '领用'})
new('wm_misc_out_line', {'doc': mo, 'seq': 10, 'material': M1, 'qty': 55})
act('wm_misc_out', mo, 'submit')
okb, det = raises(lambda: put('wm_misc_out', mo, {'purpose': 'x'}), 409)
ok('C1 已审核的单据不能改', okb, det)
okb, det = raises(lambda: act('wm_misc_out', mo, 'submit'), 409)
ok('C2 状态流转表：已审核不能再提交（接口直接调也拦）', okb, det)
a1, b1 = qty_at(M1, WH, lot='L-A'), qty_at(M1, WH, lot='L-B')
act('wm_misc_out', mo, 'post')
ok('C3 其他出库按 FIFO 分配：先出早入库的批次 L-A', qty_at(M1, WH, lot='L-A') == a1 - min(a1, 55), (a1, qty_at(M1, WH, lot='L-A'), b1, qty_at(M1, WH, lot='L-B')))
rr = act('wm_misc_out', mo, 'red', {'reason': '误出'})
ok('C4 红冲：生成红字单据并反向入库', rr.get('code') and get('wm_misc_out', mo)['red_code'] == rr['code'] and qty_at(M1, WH, lot='L-A') == a1,
   (rr, get('wm_misc_out', mo)['red_code'], qty_at(M1, WH, lot='L-A'), a1))
okb, det = raises(lambda: act('wm_misc_out', mo, 'void'), 409)
ok('C5 已执行的单据不能作废', okb, det)
with db.engine.connect() as c:
    al, sh = strategy.allocate(c, M1, 10, WH, rule='fefo')
ok('C6 FEFO 分配：先到期的批次', al and al[0][1] in ('L-A',), al)
org_unit = (rows('org_unit', limit=1) or [{}])[0].get('id')
sc = new('wm_scrap', {'doc_date': TODAY.isoformat(), 'warehouse': WH, 'reason': 'quality', 'resp_dept': org_unit, 'cost_account': '6602'})
new('wm_scrap_line', {'doc': sc, 'seq': 10, 'material': M2, 'qty': 3, 'location': LOC['T-S2'], 'state': 'good', 'unit_cost': 3000})
act('wm_scrap', sc, 'submit')
h = get('wm_scrap', sc)
ok('C7 报废单：金额定档（9000 → 2 级：仓管员 → 经理）', h['appr_level'] == 2 and h['appr_status'] == 'pending', (h['appr_level'], h['appr_chain']))
act('wm_scrap', sc, 'approve')
ok('C8 第 1 级批完转第 2 级', get('wm_scrap', sc)['appr_done'] == 1 and get('wm_scrap', sc)['status'] == 'submitted')
act('wm_scrap', sc, 'approve')
q0 = qty_at(M2, WH, LOC['T-S2'])
act('wm_scrap', sc, 'post')
ok('C9 逐级审完 → 报废出库', get('wm_scrap', sc)['status'] == 'approved' and qty_at(M2, WH, LOC['T-S2']) == q0 - 3)
tf = new('wm_transfer', {'doc_type': 'two', 'doc_date': TODAY.isoformat(), 'from_wh': WH, 'to_wh': WH2})
new('wm_transfer_line', {'doc': tf, 'seq': 10, 'material': M2, 'qty': 6, 'from_loc': LOC['T-S2']})
tx(lambda c: db.update(c, 'warehouse', WH2, {'wm_init': 'done'}, raw=True))
act('wm_transfer', tf, 'submit')
act('wm_transfer', tf, 'out')
tw = get('warehouse', code='WM-TRANSIT')
ok('C10 两步调拨：调出 → 在途仓 + 在途记录', get('wm_transfer', tf)['transit'] == 'transit' and qty_at(M2, tw['id']) == 6 and rows('wm_transit', TABLES['wm_transit'].c.transfer == tf))
act('wm_transfer', tf, 'loss', {'qty': 1, 'reason': '破损'})
act('wm_transfer', tf, 'in')
h = get('wm_transfer', tf)
ok('C11 在途损耗 + 调入：调入仓 5，在途 0，进度“差异待处理”', qty_at(M2, WH2) == 5 and qty_at(M2, tw['id']) == 0 and h['transit'] == 'diff' and h['qty_loss'] == 1, h['transit'])
tf1 = new('wm_transfer', {'doc_type': 'one', 'doc_date': TODAY.isoformat(), 'from_wh': WH, 'to_wh': WH2})
new('wm_transfer_line', {'doc': tf1, 'seq': 10, 'material': M2, 'qty': 2, 'from_loc': LOC['T-P2']})
act('wm_transfer', tf1, 'submit')
act('wm_transfer', tf1, 'out')
ok('C12 一步调拨：直接到调入仓', get('wm_transfer', tf1)['transit'] == 'done' and qty_at(M2, WH2) == 7)
rq = new('wm_transfer_req', {'doc_type': 'normal', 'doc_date': TODAY.isoformat(), 'from_wh': WH, 'to_wh': WH2, 'need_date': TODAY.isoformat()})
new('wm_transfer_req_line', {'doc': rq, 'seq': 10, 'material': M2, 'qty': 4})
act('wm_transfer_req', rq, 'submit')
ok('C13 调拨申请在需审批清单：审批中', get('wm_transfer_req', rq)['appr_status'] == 'pending')
act('wm_transfer_req', rq, 'approve')
from smartmom import docflow  # noqa: E402
tid2 = tx(lambda c: docflow.push(c, 'WM-TFR', rq, lines=[{'id': lines('wm_transfer_req_line', rq)[0]['id'], 'qty': 3}], user=ADMIN))
tx(lambda c: docs.recalc(c, 'wm_transfer_req', rq))
ok('C14 下推调拨单（BOTP-10）：反写已下推、剩余可下推', lines('wm_transfer_req_line', rq)[0]['qty_pushed'] == 3 and lines('wm_transfer_req_line', rq)[0]['qty_left'] == 1
   and get('wm_transfer', tid2)['req'] == rq, lines('wm_transfer_req_line', rq)[0])
mv = new('wm_move', {'doc_type': 'normal', 'doc_date': TODAY.isoformat(), 'warehouse': WH, 'reason': '腾位'})
new('wm_move_line', {'doc': mv, 'seq': 10, 'material': M2, 'qty': 5, 'from_loc': LOC['T-S2'], 'to_loc': LOC['T-P1']})
q1, q2 = qty_at(M2, WH, LOC['T-S2']), qty_at(M2, WH, LOC['T-P1'])
act('wm_move', mv, 'submit')
act('wm_move', mv, 'post')
ok('C15 移库：库位间转移，跨库区标记', qty_at(M2, WH, LOC['T-S2']) == q1 - 5 and qty_at(M2, WH, LOC['T-P1']) == q2 + 5 and lines('wm_move_line', mv)[0]['cross_area'])
aj = new('wm_adjust', {'doc_type': 'qty', 'doc_date': TODAY.isoformat(), 'warehouse': WH, 'reason': '纠正'})
book = qty_at(M2, WH, LOC['T-P1'], None)
new('wm_adjust_line', {'doc': aj, 'seq': 10, 'material': M2, 'location': LOC['T-P1'], 'qty_after': book + 2})
ln = lines('wm_adjust_line', aj)[0]
ok('C16 库存调整：调整前 = 账面，调整数量 = 后 − 前', ln['qty_before'] == book and ln['qty'] == 2, ln)
act('wm_adjust', aj, 'submit')
act('wm_adjust', aj, 'approve')
act('wm_adjust', aj, 'post')
ok('C17 调整过账', qty_at(M2, WH, LOC['T-P1'], None) == book + 2)
aj2 = new('wm_adjust', {'doc_type': 'lot', 'doc_date': TODAY.isoformat(), 'warehouse': WH, 'reason': '批号录错'})
new('wm_adjust_line', {'doc': aj2, 'seq': 10, 'material': M1, 'location': LOC['T-S1'], 'lot': 'L-A', 'new_lot': 'L-A2', 'qty_after': 5})
for a in ('submit', 'approve', 'post'):
    act('wm_adjust', aj2, a)
ok('C18 批次调整：L-A → L-A2 移 5（效期带过去）', qty_at(M1, WH, LOC['T-S1'], 'L-A2') == 5 and get('mat_lot', lot='L-A2', material=M1)['expiry'] == ml['expiry'])
qcu = auth.user_by_name('qc')
qcu.setdefault('role_list', [qcu.get('role')])
misc_in([{'material': M2, 'qty': 3, 'location': LOC['T-Q1'], 'state': 'qc'}])
cv = new('wm_status_conv', {'doc_type': 'release', 'doc_date': TODAY.isoformat(), 'warehouse': WH, 'from_state': 'qc', 'to_state': 'good', 'reason': '放行', 'source': 'manual'})
new('wm_status_conv_line', {'doc': cv, 'seq': 10, 'material': M2, 'qty': 3, 'location': LOC['T-Q1']})
wh_user = auth.user_by_name('wh')
wh_user.setdefault('role_list', [wh_user.get('role')])
okb, det = raises(lambda: act('wm_status_conv', cv, 'submit', user=wh_user), 403)
ok('C19 手工待检转良品：非质检角色被拦', okb, det)
okb, det = raises(lambda: act('wm_status_conv', cv, 'submit', user=qcu), 400)
ok('C20 质检角色也要填例外原因', okb, det)
put('wm_status_conv', cv, {'exc_reason': '紧急放行，事后补检'})
act('wm_status_conv', cv, 'submit', user=qcu)
act('wm_status_conv', cv, 'approve')
act('wm_status_conv', cv, 'post')
with db.engine.connect() as c:
    ok('C21 状态转换过账：待检 → 良品，可用量增加', S.states_at(c, M2, WH, LOC['T-Q1'], None).get('qc', 0) == 0 and get('wm_status_conv', cv)['avail_impact'] == 'up')
asm = new('wm_assembly', {'doc_type': 'kit', 'direction': 'assemble', 'doc_date': TODAY.isoformat(), 'warehouse': WH, 'product': FG, 'product_qty': 3, 'fee': 6})
act('wm_assembly', asm, 'from_bom')
al = lines('wm_assembly_line', asm)
ok('C22 组装：按 BOM 带出子件（单套用量 × 数量）', len(al) == 2 and sorted(x['qty_plan'] for x in al) == [3, 6], [x['qty_plan'] for x in al])
for a in ('submit', 'post'):
    act('wm_assembly', asm, a)
h = get('wm_assembly', asm)
ok('C23 组装过账：子件出库、成品入库，成品单位成本 = (子件成本 + 加工费) / 数量', qty_at(FG, WH) == 3 and h['product_cost'] > 0 and h['exec_status'] == 'done', h['product_cost'])
at = new('wm_attr_change', {'doc_type': 'owner', 'doc_date': TODAY.isoformat(), 'warehouse': WH, 'reason': '寄售转自有'})
new('wm_attr_change_line', {'doc': at, 'seq': 10, 'material': M2, 'location': LOC['T-S2'], 'old_owner_type': 'consign', 'old_owner': 'SUP-1', 'new_owner_type': 'own', 'qty': 4})
for a in ('submit', 'approve', 'post'):
    act('wm_attr_change', at, a)
with db.engine.connect() as c:
    ok('C24 属性变更：货主 寄售 → 自有', not S.owners_at(c, M2, WH, LOC['T-S2'], None).get(('consign', 'SUP-1')))
fz = new('wm_freeze', {'doc_date': TODAY.isoformat(), 'frz_type': 'quality', 'warehouse': WH, 'scope_type': 'lot', 'material': M1, 'lot': 'L-B', 'reason': '测试',
                       'auto_release': (TODAY - timedelta(days=1)).isoformat()})
act('wm_freeze', fz, 'activate')
h = get('wm_freeze', fz)
with db.engine.connect() as c:
    frozen = S.states_at(c, M1, WH, ..., 'L-B').get('frozen', 0)
ok('C25 库存冻结（批次）：良品转冻结 + 开批次冻结单', h['exec'] == 'active' and frozen > 0 and h['lot_hold'] and get('lot_hold', h['lot_hold'])['status'] == 'hold', frozen)
n = tx(docs.auto_unfreeze)
with db.engine.connect() as c:
    ok('C26 到期自动解冻：恢复良品、批次冻结单解冻', n == 1 and get('wm_freeze', fz)['exec'] == 'expired' and S.states_at(c, M1, WH, ..., 'L-B').get('frozen', 0) == 0
       and get('lot_hold', h['lot_hold'])['status'] == 'released')
wo = rows('work_order', limit=1)[0]
setp(wm_flow_qc='force')
pi = new('wm_prod_in', {'doc_type': 'normal', 'doc_date': TODAY.isoformat(), 'warehouse': WH, 'work_order': wo['id']})
new('wm_prod_in_line', {'doc': pi, 'seq': 10, 'material': FG, 'qty': 4, 'location': LOC['T-S1']})
act('wm_prod_in', pi, 'submit')
act('wm_prod_in', pi, 'post')
pl = lines('wm_prod_in_line', pi)[0]
with db.engine.connect() as c:
    ok('C27 生产入库：质检闸门 → 入待检 + 成品检验单', pl['state'] == 'qc' and pl['insp_record'] and S.states_at(c, FG, WH, LOC['T-S1'], pl['lot']).get('qc') == 4, pl['lot'])
put('insp_record', pl['insp_record'], {'result': 'OK'})
cvs = rows('wm_status_conv', TABLES['wm_status_conv'].c.insp_record == pl['insp_record'])
with db.engine.connect() as c:
    ok('C28 检验判合格 → 自动生成状态转换单（BOTP-20）并过账：待检 → 良品', cvs and cvs[0]['exec_status'] == 'done' and S.states_at(c, FG, WH, LOC['T-S1'], pl['lot']).get('qc', 0) == 0,
       cvs and cvs[0]['code'])
setp(wm_flow_qc='follow')

# ═════════════════════════ D 作业 ═════════════════════════
section('D 作业')
po = rows('purchase_order', TABLES['purchase_order'].c.status.in_(('approved', 'sent', 'partial')), limit=1)
pr_ok = False
if po:
    pls = lines('po_line', po[0]['id'], 'purchase_order')
    prid = tx(lambda c: db.insert(c, 'purchase_receipt', {'supplier': po[0]['supplier'], 'purchase_order': po[0]['id'], 'receive_date': TODAY, 'warehouse': WH, 'status': 'draft'}))
    tx(lambda c: db.insert(c, 'receipt_line', {'purchase_receipt': prid, 'po_line': pls[0]['id'], 'material': pls[0]['material'], 'qty': 2, 'price': pls[0]['price'],
                                                'status': 'pending'}))
    n = tx(lambda c: tasks.gen_rcv(c, 'purchase_receipt', prid, ADMIN))
    rt = rows('wm_rcv_task', TABLES['wm_rcv_task'].c.src_entity == 'purchase_receipt', TABLES['wm_rcv_task'].c.src_id == prid)
    ok('D1 采购到货 → 收货待办', n == 1 and rt and rt[0]['qty_notice'] == 2)
    act('wm_rcv_task', rt[0]['id'], 'scan', {'qty': 1, 'lot': 'RCV-1'})
    okb, det = raises(lambda: act('wm_rcv_task', rt[0]['id'], 'finish'), 409)
    ok('D2 扫码差异超过容差不能直接完成', okb, det)
    act('wm_rcv_task', rt[0]['id'], 'scan', {'qty': 1})
    r = act('wm_rcv_task', rt[0]['id'], 'finish')
    pr = get('purchase_receipt', prid)
    ok('D3 完成收货 → 回写实收数量 / 批次 → 来源单收货送检', pr['status'] in ('inspecting', 'done') and lines('receipt_line', prid, 'purchase_receipt')[0]['lot'] == 'RCV-1', r.get('msg'))
    pr_ok = True
else:
    ok('D1-3 采购收货待办（演示库没有采购订单，跳过）', True)
rid = misc_in([{'material': M2, 'qty': 7}])
pa = rows('wm_putaway', TABLES['wm_putaway'].c.src_code == get('wm_misc_in', rid)['code'])
ok('D4 没指定库位的入库 → 上架任务（推荐同物料库位）', pa and pa[0]['sug_loc'] in LOC.values() and pa[0]['qty'] == 7, pa and (K.code_of(db.engine.connect(), 'location', pa[0]['sug_loc']), pa[0]['basis']))
act('wm_putaway', pa[0]['id'], 'confirm', {'loc': 'T-S2', 'reason': '就近'})
ok('D5 确认上架：未定位 → 实际库位，库位差异记录', get('wm_putaway', pa[0]['id'])['task_status'] == 'done' and qty_at(M2, WH, None, None) == 0)
mo2 = new('wm_misc_out', {'doc_type': 'use', 'doc_date': TODAY.isoformat(), 'warehouse': WH, 'purpose': '波次'})
new('wm_misc_out_line', {'doc': mo2, 'seq': 10, 'material': M2, 'qty': 6})
act('wm_misc_out', mo2, 'submit')
wv = new('wm_wave', {'rule': 'manual', 'warehouse': WH})
act('wm_wave', wv, 'add_docs', {'entity': 'wm_misc_out', 'codes': get('wm_misc_out', mo2)['code']})
okb, det = raises(lambda: act('wm_wave', new('wm_wave', {'rule': 'manual', 'warehouse': WH}), 'add_docs', {'entity': 'wm_misc_out', 'codes': get('wm_misc_out', mo2)['code']}), 409)
ok('D6 同一张出库单不能进两个波次', okb, det)
act('wm_wave', wv, 'release')
pk = rows('wm_pick', TABLES['wm_pick'].c.wave == wv)
with db.engine.connect() as c:
    alloc = S.alloc_map(c, M2, WH)
ok('D7 释放波次：按出库策略分配 → 拣货任务，库存锁定（已分配）', pk and sum(p['qty_plan'] for p in pk) == 6 and sum(alloc.values()) == 6, [(p['sug_loc'], p['qty_plan']) for p in pk])
act('wm_pick', pk[0]['id'], 'confirm', {'qty': pk[0]['qty_plan'] - 1, 'reason': '少了'})
p0 = get('wm_pick', pk[0]['id'])
ok('D8 短拣：记短拣数量', p0['qty_short'] == 1 and p0['task_status'] == 'done')
act('wm_pick', pk[0]['id'], 'repick')
rp = rows('wm_pick', TABLES['wm_pick'].c.parent == pk[0]['id'])
ok('D9 生成补拣任务', rp and rp[0]['qty_plan'] == 1)
for p in rows('wm_pick', TABLES['wm_pick'].c.wave == wv, TABLES['wm_pick'].c.task_status == 'todo'):
    act('wm_pick', p['id'], 'confirm')
stk = rows('wm_ship_task', TABLES['wm_ship_task'].c.src_entity == 'wm_misc_out', TABLES['wm_ship_task'].c.src_id == mo2)
ok('D10 拣完自动转发货作业台', stk and stk[0]['stage'] == 'check')
act('wm_ship_task', stk[0]['id'], 'check', {'result': 'pass'})
act('wm_ship_task', stk[0]['id'], 'pack', {'boxes': 2, 'gross_kg': 10, 'volume_m3': 0.1})
s1 = get('wm_ship_task', stk[0]['id'])
ok('D11 装箱称重：计费重量 = max(实重, 体积 × 167)', s1['charge_kg'] == 16.7 and s1['stage'] == 'ship', s1['charge_kg'])
q0 = qty_at(M2, WH)
act('wm_ship_task', stk[0]['id'], 'ship', {'carrier': '测试物流', 'waybill': 'WB-1', 'plate': '豫A00001'})
ok('D12 发运登记 → 按实拣过账来源单（其他出库），拣货标记已发运', get('wm_misc_out', mo2)['exec_status'] == 'done' and qty_at(M2, WH) == q0 - 6
   and all(p['shipped'] for p in rows('wm_pick', TABLES['wm_pick'].c.wave == wv, TABLES['wm_pick'].c.task_status == 'done')),
   (get('wm_misc_out', mo2)['exec_status'], q0, qty_at(M2, WH), [(p['qty_plan'], p['qty_act'], p['task_status'], p['shipped']) for p in rows('wm_pick', TABLES['wm_pick'].c.wave == wv)]))
ok('D13 波次完成、库存锁定释放', get('wm_wave', wv)['wave_status'] == 'done' and get('wm_wave', wv)['progress'] == 100)
cust = rows('customer', limit=1)
dl_ok = False
if cust:
    did = tx(lambda c: db.insert(c, 'delivery_order', {'customer': cust[0]['id'], 'ship_date': TODAY, 'warehouse': WH, 'status': 'draft'}))
    tx(lambda c: db.insert(c, 'delivery_line', {'delivery_order': did, 'material': M1, 'qty': 4, 'price': 20, 'tax_rate': 13}))
    w2 = new('wm_wave', {'rule': 'customer', 'warehouse': WH})
    act('wm_wave', w2, 'add_docs', {'entity': 'delivery_order', 'codes': get('delivery_order', did)['code']})
    setp(wm_flow_check='0', wm_flow_pack='0')
    act('wm_wave', w2, 'release')
    pk2 = rows('wm_pick', TABLES['wm_pick'].c.wave == w2)
    locs = {(p['sug_loc'], p['lot']): p['qty_plan'] for p in pk2}
    with db.engine.connect() as c:
        before = {k: sum(float(r['qty']) for r in S.stock_rows(c, M1, WH, k[1], k[0])) for k in locs}
    for p in pk2:
        act('wm_pick', p['id'], 'confirm')
    st2 = rows('wm_ship_task', TABLES['wm_ship_task'].c.src_entity == 'delivery_order', TABLES['wm_ship_task'].c.src_id == did)
    act('wm_ship_task', st2[0]['id'], 'ship', {'carrier': 'X', 'waybill': 'W2'})
    with db.engine.connect() as c:
        after = {k: sum(float(r['qty']) for r in S.stock_rows(c, M1, WH, k[1], k[0])) for k in locs}
    ok('D14 销售发货单走波次：发货过账（内置 ERP）按实拣库位 / 批次扣库存，运单号回写', get('delivery_order', did)['status'] == 'posted'
       and all(abs(before[k] - after[k] - q) < 1e-6 for k, q in locs.items()) and get('delivery_order', did)['tracking'] == 'W2', (before, after))
    setp(wm_flow_check='1', wm_flow_pack='1')
    dl_ok = True
rr_ = new('wm_replen_rule', {'warehouse': WH, 'material': M2, 'pick_area': AREA['pick'], 'pick_loc': LOC['T-P2'], 'min_qty': 20, 'max_qty': 40, 'box_qty': 6, 'rounding': 'box',
                             'store_area': AREA['store']})
n = tx(lambda c: tasks.gen_replen(c))
rp = rows('wm_replen', TABLES['wm_replen'].c.rule == rr_)
have = qty_at(M2, WH, LOC['T-P2'])
ok('D15 补货：低于下限 → 补到上限按整箱取整（存储位不够时按可补数量）', n >= 1 and rp and rp[0]['below'] and (rp[0]['sug_qty'] % 6 == 0 or rp[0]['sug_qty'] < rp[0]['gap']),
   rp and (rp[0]['gap'], rp[0]['sug_qty']))
q0 = qty_at(M2, WH, LOC['T-P2'])
act('wm_replen', rp[0]['id'], 'confirm', {'qty': 6})
ok('D16 确认补货：存储位 → 拣货位', qty_at(M2, WH, LOC['T-P2']) == q0 + 6)

# ═════════════════════════ E 盘点 ═════════════════════════
section('E 盘点')
cp = new('wm_count_plan', {'name': '测试盘点', 'method': 'full', 'warehouse': WH, 'start': TODAY.isoformat(), 'freeze': 'location'})
act('wm_count_plan', cp, 'submit')
r = act('wm_count_plan', cp, 'generate')
cid = rows('wm_count', TABLES['wm_count'].c.plan == cp)[0]['id']
cls = lines('wm_count_line', cid)
ok('E1 方案 → 生成盘点单（快照账面）', cls and all(x['book_snap'] is not None for x in cls), r.get('msg'))
act('wm_count', cid, 'start')
locked = rows('location', TABLES['location'].c.wm_lock == 'count', TABLES['location'].c.wm_lock_ref == get('wm_count', cid)['code'])
ok('E2 开始盘点：冻结盘点库位', len(locked) >= 1)
okb, det = raises(lambda: tx(lambda c: S.post(c, 'in', M2, 1, WH, loc=locked[0]['id'], ref='X')), 409)
ok('E3 盘点冻结的库位不能出入库', okb, det)
for i, x in enumerate(cls):
    q = float(x['book_snap']) + (3 if i == 0 else 0)
    put('wm_count_line', x['id'], {'count_qty': q, 'reason': 'miscount' if i == 0 else None})
act('wm_count', cid, 'finish')
h = get('wm_count', cid)
rc = rows('wm_recount', TABLES['wm_recount'].c.count == cid)
ok('E4 提交结果：差异超阈值 → 自动复盘任务（第 2 轮）', h['progress'] == 'recount' and rc and rc[0]['round'] == 2, (h['progress'], h['diff_n']))
okb, det = raises(lambda: put('wm_count_line', cls[0]['id'], {'count_qty': 1}), 409)
ok('E5 复盘中不能直接改盘点行', okb, det)
for x in lines('wm_recount_line', rc[0]['id']):
    put('wm_recount_line', x['id'], {'qty': x['first_qty']})
act('wm_recount', rc[0]['id'], 'submit')
ok('E6 复盘提交：以最后一轮为准，回写盘点行，盘点单可审核', get('wm_count', cid)['progress'] == 'entered' and get('wm_recount', rc[0]['id'])['consist_pct'] == 100)
act('wm_count', cid, 'approve')
adj = rows('wm_count_adj', TABLES['wm_count_adj'].c.count == cid)
rp = get('wm_count_report', count=cid)
ok('E7 审核 → 自动下推盘盈单（BOTP-34）+ 差异报告', adj and adj[0]['doc_type'] == 'gain' and rp and rp['diff_n'] == 1 and rp['adj_status'] == 'open', [a['doc_type'] for a in adj])
q0 = qty_at(cls[0]['material'], WH)
for a in ('submit', 'approve', 'post'):
    act('wm_count_adj', adj[0]['id'], a)
ok('E8 盘盈过账 → 库存 +3、盘点单已过账、库位解冻、报告已过账', qty_at(cls[0]['material'], WH) == q0 + 3 and get('wm_count', cid)['progress'] == 'posted'
   and not rows('location', TABLES['location'].c.wm_lock_ref == get('wm_count', cid)['code']) and get('wm_count_report', count=cid)['adj_status'] == 'posted',
   (qty_at(cls[0]['material'], WH), q0, get('wm_count', cid)['progress'], get('wm_count_report', count=cid)['adj_status']))
okb, det = raises(lambda: tx(lambda c: count.to_adj(c, get('wm_count', cid), ADMIN)), 400)
ok('E9 已全部开过调账单：不能重复下推', okb, det)
ca = new('wm_count_adj', {'doc_type': 'loss', 'doc_date': TODAY.isoformat(), 'warehouse': WH, 'reason': '抽盘短少'})
new('wm_count_adj_line', {'doc': ca, 'seq': 10, 'material': M2, 'location': LOC['T-S2'], 'qty': 1})
act('wm_count_adj', ca, 'submit')
if get('wm_count_adj', ca)['status'] != 'approved':
    act('wm_count_adj', ca, 'approve')
bk = qty_at(M2, WH, LOC['T-S2'])
adj_id = tx(lambda c: docflow.push(c, 'WM-CADJ-ADJ', ca, user=ADMIN))
al_ = lines('wm_adjust_line', adj_id)
ok('E9b 盘亏单下推库存调整单（BOTP-35）：调整后 = 账面 − 1，调整数量 −1，来源行关联', get('wm_adjust', adj_id)['count_adj'] == ca and al_ and al_[0]['qty'] == -1
   and al_[0]['qty_after'] == bk - 1 and al_[0]['count_adj_line'], al_ and (al_[0]['qty'], al_[0]['qty_after'], bk))
okb, det = raises(lambda: act('wm_count_adj', ca, 'post'), 409)
ok('E9c 已下推调整单的盘亏单不能自己再过账（两边只能过一边）', okb, det)
for a in ('submit', 'approve', 'post'):
    if a == 'approve' and get('wm_adjust', adj_id)['status'] == 'approved':
        continue
    act('wm_adjust', adj_id, a)
ok('E9d 调整单过账：库存 −1，盘亏单标记已调账', qty_at(M2, WH, LOC['T-S2']) == bk - 1 and get('wm_count_adj', ca)['stock_updated'] and get('wm_count_adj', ca)['exec_status'] == 'done')
cy = new('wm_cycle_plan', {'name': '测试循环', 'year': TODAY.year, 'warehouse': WH, 'abc': 'A', 'freq': 'monthly'})
act('wm_cycle_plan', cy, 'submit')
slots = lines('wm_cycle_slot', cy)
ok('E10 循环盘点计划：审核即按频次排期（每月）', slots and get('wm_cycle_plan', cy)['due_n'] == len(slots) and get('wm_cycle_plan', cy)['fits_abc'], len(slots))
tx(lambda c: db.update(c, 'material', M1, {'abc': 'A'}, raw=True))
n = tx(count.cycle_job)
ok('E11 后台按期生成盘点单', n >= 1 and lines('wm_cycle_slot', cy)[0]['count'])

# ═════════════════════════ F 设备 ═════════════════════════
section('F 设备')
setp(wm_rcs_mode='sim', wm_rcs_sim_secs='0')
new('wm_robot', {'code': 'T-AGV', 'model': 'AGV', 'warehouse': WH, 'run_state': 'idle', 'battery': 90})
new('wm_point_map', {'warehouse': WH, 'pos_type': 'location', 'location': LOC['T-S1'], 'rcs_type': 'bin', 'rcs_code': 'P-T1'})
rid = misc_in([{'material': M2, 'qty': 2}])
pa = rows('wm_putaway', TABLES['wm_putaway'].c.src_code == get('wm_misc_in', rid)['code'])[0]
put('wm_putaway', pa['id'], {'sug_loc': LOC['T-S1']})
act('wm_putaway', pa['id'], 'to_carry')
cr = get('wm_carry', get('wm_putaway', pa['id'])['carry'])
ok('F1 下发搬运：搬运任务 + 终点点位 + 接口日志', cr['carry_status'] == 'sent' and cr['to_point'] == 'P-T1' and rows('wm_rcs_log', TABLES['wm_rcs_log'].c.carry == cr['id']))
tx(device.sim_job)
tx(device.sim_job)
cr = get('wm_carry', cr['id'])
ok('F2 内置模拟 RCS：执行 → 完成，终点核对通过后自动过账上架', cr['carry_status'] == 'done' and cr['post_result'] == 'ok' and get('wm_putaway', pa['id'])['task_status'] == 'done', cr['post_note'])
setp(wm_rcs_token='tok-1')
cr2 = tx(lambda c: device.carry_for(c, 'wm_replen', get('wm_replen', rows('wm_replen', limit=1)[0]['id']), ADMIN)) if rows('wm_replen', TABLES['wm_replen'].c.task_status == 'todo') else None
r = asgi('POST', '/api/wm/rcs/callback', {'type': 'task', 'code': cr['code'], 'status': 'done'}, headers={'X-RCS-Token': 'bad'}, token=False)
ok('F3 RCS 回调：口令不对 401', r['status'] == 401)
r = asgi('POST', '/api/wm/rcs/callback', {'type': 'task', 'code': cr['code'], 'status': 'done'}, headers={'X-RCS-Token': 'tok-1'}, token=False)
ok('F4 重复完成回报：幂等（重复已忽略）', r['status'] == 200 and r['json'].get('dup'), r['json'])
r = asgi('POST', '/api/wm/rcs/callback', {'type': 'alarm', 'robot': 'T-AGV', 'fault_code': 'E1', 'fault_msg': '急停'}, headers={'X-RCS-Token': 'tok-1'}, token=False)
al = rows('wm_dev_alarm', TABLES['wm_dev_alarm'].c.robot == 'T-AGV')
ok('F5 RCS 告警推送 → 设备告警（待处理）', r['status'] == 200 and al and al[0]['handle_status'] == 'open')
act('wm_dev_alarm', al[0]['id'], 'handle', {'note': '已复位'})
ok('F6 告警处理留痕', get('wm_dev_alarm', al[0]['id'])['handle_status'] == 'done' and get('wm_dev_alarm', al[0]['id'])['handler'])
z = new('wm_zone_ctrl', {'code': 'T-Z', 'name': 'T-Z', 'warehouse': WH})
act('wm_zone_ctrl', z, 'lock', {'reason': '盘点'})
okb, _ = raises(lambda: act('wm_zone_ctrl', z, 'pause', {'reason': 'x'}), 409)
ok('F7 区域封锁；已管控不能再暂停（先解除）', get('wm_zone_ctrl', z)['ctrl_status'] == 'locked' and okb)
act('wm_zone_ctrl', z, 'restore')
new('wm_point_map', {'warehouse': WH, 'pos_type': 'location', 'location': LOC['T-S2'], 'rcs_type': 'bin', 'rcs_code': 'P-T1'})
r = asgi('POST', '/api/mdm/tool/wm_point_map/check', {})
ok('F8 点位映射校验：发现重复点位', r['status'] == 200 and 'P-T1' in (r['json'].get('text') or ''), r['json'])
setp(wm_rcs_token='')

# ═════════════════════════ G 序列号 ═════════════════════════
section('G 序列号')
tx(lambda c: db.update(c, 'plant', ORG, {'wm_sn_on': True}, raw=True))     # 库存组织启用序列号管理
okb, det = raises(lambda: misc_in([{'material': SNM, 'qty': 2, 'location': LOC['T-S1']}]), 400)
ok('G1 序列号必录：没录序列号不能入库', okb, det)
misc_in([{'material': SNM, 'qty': 2, 'location': LOC['T-S1'], 'sns': 'SN-001\nSN-002'}])
p = get('part', sn='SN-001')
ok('G2 入库登记序列号台账（在库 / 仓库 / 库位）', p and p['wm_state'] == 'in' and p['wm_warehouse'] == WH and p['wm_location'] == LOC['T-S1'])
okb, det = raises(lambda: misc_in([{'material': SNM, 'qty': 1, 'location': LOC['T-S1'], 'sns': 'SN-001'}]), 409)
ok('G3 已在库的序列号不能重复入库', okb, det)
mo3 = new('wm_misc_out', {'doc_type': 'use', 'doc_date': TODAY.isoformat(), 'warehouse': WH})
new('wm_misc_out_line', {'doc': mo3, 'seq': 10, 'material': SNM, 'qty': 1, 'sns': 'SN-XYZ', 'location': LOC['T-S1']})
act('wm_misc_out', mo3, 'submit')
okb, det = raises(lambda: act('wm_misc_out', mo3, 'post'), 409)
ok('G4 出库校验：不在库的序列号被拦', okb, det)
put('wm_misc_out_line', lines('wm_misc_out_line', mo3)[0]['id'], {'sns': 'SN-002'}) if False else None
tx(lambda c: db.update(c, 'wm_misc_out_line', lines('wm_misc_out_line', mo3)[0]['id'], {'sns': 'SN-002'}, raw=True))
act('wm_misc_out', mo3, 'post')
ok('G5 出库后序列号 → 已出库', get('part', sn='SN-002')['wm_state'] == 'out')
okb, det = raises(lambda: tx(lambda c: P.save(c, {'wm_sn_scope': 'global'})))
okb2, det2 = raises(lambda: tx(lambda c: P.save(c, {'wm_sn_scope': 'material'})), 409) if okb is False else (False, None)
tx(lambda c: P.save(c, {'wm_sn_scope': 'global'}))
okb3, det3 = raises(lambda: tx(lambda c: P.save(c, {'wm_sn_scope': 'material'})), 409)
ok('G6 有序列号在库：唯一性范围不能改窄（全局 → 物料内）', okb3, det3)
tx(lambda c: db.set_setting(c, 'wm_sn_scope', 'material'))

# ═════════════════════════ H 报表 ═════════════════════════
section('H 报表')
cnt = tx(reports.refresh_all)
ok('H1 报表快照全部能算', all(v is not None for v in cnt.values()) and cnt['wm_avail'] > 0 and cnt['wm_rpt_io'] > 0, cnt)
av = get('wm_avail', material=M2)
ok('H2 可用库存：现存 / 合格 / 已分配 / 可用 / 供给状态', av and av['onhand'] >= av['avail'] and av['supply'] in ('ok', 'tight', 'short'), av and (av['onhand'], av['avail']))
io = rows('wm_rpt_io', TABLES['wm_rpt_io'].c.grain == 'month', TABLES['wm_rpt_io'].c.warehouse == WH, TABLES['wm_rpt_io'].c.period == TODAY.strftime('%Y-%m'))
ok('H3 收发存：期初 + 入 − 出 = 期末，当期账实平衡', io and all(abs(r['open_qty'] + r['in_qty'] - r['out_qty'] - r['close_qty']) < 1e-6 for r in io) and all(r['balanced'] for r in io),
   [(r['mtype'], r['open_qty'], r['in_qty'], r['out_qty'], r['close_qty'], r['qty_check']) for r in io])
ok('H4 批次台账 / 效期预警 / ABC 有数据', get('wm_lot_ledger', lot='L-A', material=M1) and rows('wm_expiry', TABLES['wm_expiry'].c.material == M1) and rows('wm_rpt_abc'))
last_month = (TODAY.replace(day=1) - timedelta(days=1)).strftime('%Y-%m')
r = asgi('POST', '/api/mdm/tool/wm_rpt_io/close', {'period': last_month})
ok('H5 期末结账（工具按钮）', r['status'] == 200 and rows('wm_rpt_io', TABLES['wm_rpt_io'].c.period == last_month, TABLES['wm_rpt_io'].c.closed.is_(True)), r['json'])
bk = new('wm_misc_in', {'doc_type': 'other', 'doc_date': (TODAY.replace(day=1) - timedelta(days=2)).isoformat(), 'warehouse': WH, 'reason': '补单'})
new('wm_misc_in_line', {'doc': bk, 'seq': 10, 'material': M2, 'qty': 1, 'location': LOC['T-S2']})
act('wm_misc_in', bk, 'submit')
okb, det = raises(lambda: act('wm_misc_in', bk, 'post'), 409)
ok('H6 已月结期间禁止过账', okb, det)
n = tx(reports.apply_abc)
ok('H7 ABC 分类建议写回物料', n >= 0)
r = asgi('GET', '/api/wm/shortage.csv')
ok('H8 缺料清单导出', r['status'] == 200)

# ═════════════════════════ J 查询页上的动作 ═════════════════════════
section('J 查询页上的动作')
tf3 = new('wm_transfer', {'doc_type': 'two', 'doc_date': TODAY.isoformat(), 'from_wh': WH, 'to_wh': WH2})
new('wm_transfer_line', {'doc': tf3, 'seq': 10, 'material': M2, 'qty': 3})
act('wm_transfer', tf3, 'submit')
act('wm_transfer', tf3, 'out')
trn = rows('wm_transit', TABLES['wm_transit'].c.transfer == tf3)[0]
act('wm_transit', trn['id'], 'diff', {'qty': 1, 'reason': '少到', 'resp': 'carrier'})
ok('J1 在途差异：走调拨单在途损耗（在途 3 → 2，调拨单损耗 1）', get('wm_transit', trn['id'])['qty_transit'] == 2 and get('wm_transfer', tf3)['qty_loss'] == 1
   and qty_at(M2, get('warehouse', code='WM-TRANSIT')['id']) == 2)
okb, det = raises(lambda: act('wm_transit', trn['id'], 'diff', {'qty': 5}), 400)
ok('J2 差异数量不能超过在途', okb, det)
act('wm_transit', trn['id'], 'chase', {'note': '请尽快送达'})
ok('J3 催货提醒：记最近催货时间', get('wm_transit', trn['id'])['chased_at'])
act('wm_transfer', tf3, 'in')
tx(reports.rpt_expiry)
ex = rows('wm_expiry', TABLES['wm_expiry'].c.material == M1, TABLES['wm_expiry'].c.lot == 'L-A2')
r = act('wm_expiry', ex[0]['id'], 'freeze', {'reason': '临期'})
with db.engine.connect() as c:
    fq = S.states_at(c, M1, WH, ..., 'L-A2').get('frozen', 0)
fzd = get('wm_freeze', r['id'])
ok('J4 效期预警 → 冻结该批次：开冻结单并生效，良品转冻结，预警行标已冻结', fzd['exec'] == 'active' and fzd['frz_type'] == 'expiry' and fq == 5
   and get('wm_expiry', ex[0]['id'])['frozen'] and get('wm_expiry', ex[0]['id'])['freeze_code'] == fzd['code'], fq)
okb, det = raises(lambda: act('wm_expiry', ex[0]['id'], 'freeze'), 409)
ok('J5 已冻结的不能再冻结（状态流转表）', okb, det)
act('wm_freeze', r['id'], 'release', {'note': '测试解冻'})
tx(reports.rpt_lots)
lg = get('wm_lot_ledger', lot='L-A', material=M1)
r = act('wm_lot_ledger', lg['id'], 'trace')
ok('J6 批次正向追溯：入库来源 / 出库去向 / 工单 / 下游批次 / 发货', 'L-A' in r.get('text', '') and len(r['text'].splitlines()) > 8 and get('wm_lot_ledger', lg['id'])['traced'], r.get('text', '')[:120])
r = act('wm_lot_ledger', lg['id'], 'print_label', {'copies': 2})
pg = asgi('GET', r['url'])
ok('J7 打印批次标签：打印页（二维码）', '/api/wm/print/lots' in r['url'] and pg['status'] == 200 and b'<svg' in pg['body'], r.get('url'))
tx(lambda c: S.post(c, 'in', M2, 3, WH, loc=LOC['T-S2'], ref='T-CS9', owner_type='consign', owner='SUP-9', owner_name='测试寄售商', rd='misc_in'))
tx(reports.rpt_special)
sp = get('wm_special', owner_type='consign', owner_code='SUP-9', material=M2)
act('wm_special', sp['id'], 'recon', {'their_qty': 2})
sp2 = get('wm_special', sp['id'])
ok('J8 货主对账：对方账面 2、本方 3 → 存在差异 1，记对账日 / 下次对账日', sp2['recon_status'] == 'diff' and sp2['diff_qty'] == 1 and sp2['last_recon'] == TODAY and sp2['next_recon'])
r = act('wm_special', sp['id'], 'consume_settle', {'qty': 2, 'price': 5})
with db.engine.connect() as c:
    left = S.owners_at(c, M2, WH, LOC['T-S2'], None).get(('consign', 'SUP-9'), 0)
ok('J9 寄售消耗结算：2 件转本方所有、结算金额 10、寄售剩 1', left == 1 and get('wm_special', sp['id'])['qty'] == 1 and '10' in r.get('msg', ''), r.get('msg'))
tx(reports.rpt_special)
ok('J10 重新计算后对账结果保留（对方账面数量 / 对账日）', get('wm_special', owner_type='consign', owner_code='SUP-9', material=M2)['their_qty'] == 2)
tx(lambda c: reports.refresh_avail(c, M2))
av = get('wm_avail', material=M2)
if 'sd_reserve' in TABLES:
    rid_ = tx(lambda c: db.insert(c, 'sd_reserve', {'material': M2, 'warehouse': WH, 'qty': 2, 'status': 'active', 'expires': TODAY - timedelta(days=1)}))
    act('wm_avail', av['id'], 'release_soft', {'scope': 'expired'})
    ok('J11 释放软预留：过期的销售预留释放', get('sd_reserve', rid_)['status'] == 'released')
else:
    okb, det = raises(lambda: act('wm_avail', av['id'], 'release_soft', {}), 400)
    ok('J11 释放软预留：没有客户与销售主题时提示没有软预留', okb, det)

r = act('wm_count', cid, 'print_sheet')
pg = asgi('GET', r['url'])
ok('J12 打印盘点表（盘点单）：按库位列出，带盘点人签字栏', pg['status'] == 200 and b'T-S1' in pg['body'] and '签字'.encode() in pg['body'], r.get('url'))
r = act('wm_count_plan', cp, 'print_sheet')
ok('J13 打印盘点表（方案下全部盘点单）', asgi('GET', r['url'])['status'] == 200, r.get('url'))
r = asgi('POST', '/api/mdm/tool/stock/wm_count', {'warehouse': WH, 'blind': '1'})
pg = asgi('GET', r['json']['url'])
ok('J14 按即时库存打印暗盘盘点表（不印账面数量）', pg['status'] == 200 and b'T-S1' in pg['body'] and '暗盘'.encode() in pg['body'], r['json'].get('url'))

# ═════════════════════════ I 接口与通用 ═════════════════════════
section('I 接口与通用')
r = asgi('GET', '/api/wm/params')
ok('I1 参数页：10 页、带分组 / 类型 / 选项', r['status'] == 200 and len(r['json']['pages']) == 10 and any(x['type'] == 'enum' for x in r['json']['items']))
ok('I2 参数保存 / 非法值 400 / 引用型不能改', asgi('PUT', '/api/wm/params', {'wm_pa_cap': 'block'})['status'] == 200 and asgi('PUT', '/api/wm/params', {'wm_pa_cap': 'x'})['status'] == 400
   and asgi('PUT', '/api/wm/params', {'wm_alert_safety': 'x'})['status'] == 400)
okb, det = raises(lambda: tx(lambda c: S.post(c, 'in', M2, 5000, WH, loc=LOC['T-P1'], ref='CAP')), 409)
ok('I3 上架约束“超容量禁止放入”生效', okb, det)
r = asgi('POST', '/api/wm/params/override', {'key': 'wm_pa_cap', 'warehouse': WH, 'value': 'none'})
with db.engine.connect() as c:
    ok('I4 按仓库覆盖：更具体的优先', r['status'] == 200 and P.p(c, 'wm_pa_cap', wh=WH) == 'none' and P.p(c, 'wm_pa_cap') == 'block')
ok('I5 恢复默认（连覆盖一起清）', asgi('POST', '/api/wm/params/reset', {'page': 'putaway'})['status'] == 200 and tx(lambda c: P.p(c, 'wm_pa_cap', wh=WH)) == 'warn')
r = asgi('GET', '/api/wm/overview')
ok('I6 工作台总览：6 个指标 + 流转节点', r['status'] == 200 and len(r['json']['kpi']) == 6 and len(r['json']['nodes']) > 20)
r = asgi('POST', '/api/mdm/tool/wm_barcode/gen_material', {'fmt': 'qr'})
bc = rows('wm_barcode', TABLES['wm_barcode'].c.material == M1)
ok('I7 物料赋码：按物料生成', r['status'] == 200 and bc, r['json'])
r = asgi('GET', f"/api/wm/print/barcodes?ids={bc[0]['id']}")
ok('I8 条码打印页（SVG）', r['status'] == 200 and b'<svg' in r['body'])
for ent, key in (('wm_rcv_task', 'gen'), ('wm_putaway', 'sweep'), ('wm_replen', 'gen'), ('wm_robot', 'refresh_all'), ('wm_rd_type', 'classify'), ('storage_area', 'wm_stats'),
                 ('wm_cycle_plan', 'job'), ('wm_freeze', 'auto'), ('wm_rpt_stale', 'refresh'), ('wm_wave', 'by_rule')):
    body = {'warehouse': WH} if key == 'by_rule' else {}
    r = asgi('POST', f'/api/mdm/tool/{ent}/{key}', body)
    ok(f'I9 工具按钮 {ent}/{key}', r['status'] == 200, r['json'])
meta = {e['name']: e for e in asgi('GET', '/api/meta')['json']['entities']}
ok('I10 /api/meta：单据页签、动作状态（按动作字段）、动作表单、默认表单分组', meta['wm_misc_in'].get('tabs') and meta['wm_transfer']['lifecycle']['actions']['in']['field'] == 'transit'
   and 'confirm' in meta['wm_pick'].get('action_forms', {}) and meta['wm_misc_in'].get('form', {}).get('groups') and meta['stock'].get('tools'))
ok('I11 已有实体补页签：仓库（启用 / 初始化）、库存（批次库存）', any(t['key'] == 'wm_doing' for t in meta['warehouse']['tabs']) and any(t['key'] == 'lot' for t in meta['stock']['tabs']))
# 每个新实体：增删改查（内部实体：列表）
SAMPLE = {
    'wm_stock_status': {'code': 'T-ST', 'name': '测试状态', 'base': 'qc'}, 'wm_rd_type': {'code': 'T-RD', 'name': '测试收发', 'direction': 'in'}, 'wm_brand': {'code': 'T-BR', 'name': '测试品牌'},
    'wm_barcode': {'code': 'T-BC-1', 'fmt': 'code128', 'btype': 'box'}, 'wm_mat_policy': {'material': M2, 'inv_org': ORG, 'origin': 'local', 'issue_rule': 'fifo'},
    'wm_param_ovr': {'key': 'wm_pa_auto', 'value': '0'}, 'wm_prod_in': {'doc_date': TODAY.isoformat(), 'warehouse': WH, 'work_order': wo['id']},
    'wm_misc_in': {'doc_date': TODAY.isoformat(), 'warehouse': WH}, 'wm_init': {'doc_date': TODAY.isoformat(), 'warehouse': WH},
    'wm_misc_out': {'doc_date': TODAY.isoformat(), 'warehouse': WH}, 'wm_scrap': {'doc_date': TODAY.isoformat(), 'warehouse': WH, 'reason': 'other', 'resp_dept': org_unit, 'cost_account': 'x'},
    'wm_transfer': {'doc_date': TODAY.isoformat(), 'from_wh': WH, 'to_wh': WH2}, 'wm_transfer_req': {'doc_date': TODAY.isoformat(), 'from_wh': WH, 'to_wh': WH2, 'need_date': TODAY.isoformat()},
    'wm_move': {'doc_date': TODAY.isoformat(), 'warehouse': WH, 'reason': 'x'}, 'wm_adjust': {'doc_date': TODAY.isoformat(), 'warehouse': WH, 'reason': 'x'},
    'wm_status_conv': {'doc_date': TODAY.isoformat(), 'warehouse': WH, 'reason': 'x'}, 'wm_assembly': {'doc_date': TODAY.isoformat(), 'warehouse': WH, 'product': FG, 'product_qty': 1},
    'wm_attr_change': {'doc_date': TODAY.isoformat(), 'warehouse': WH, 'reason': 'x'}, 'wm_freeze': {'doc_date': TODAY.isoformat(), 'scope_type': 'warehouse', 'warehouse': WH, 'reason': 'x'},
    'wm_count_plan': {'name': 'x', 'warehouse': WH, 'start': TODAY.isoformat()}, 'wm_count': {'count_date': TODAY.isoformat(), 'warehouse': WH},
    'wm_recount': {'count': cid, 'warehouse': WH}, 'wm_count_adj': {'doc_date': TODAY.isoformat(), 'warehouse': WH},
    'wm_cycle_plan': {'name': 'x', 'warehouse': WH, 'abc': 'C', 'freq': 'yearly'}, 'wm_rcv_task': {'material': M2, 'warehouse': WH},
    'wm_putaway': {'material': M2, 'warehouse': WH, 'qty': 1}, 'wm_wave': {'warehouse': WH}, 'wm_pick': {'material': M2, 'warehouse': WH, 'qty_plan': 1},
    'wm_ship_task': {'warehouse': WH}, 'wm_replen_rule': {'warehouse': WH, 'material': M1, 'pick_loc': LOC['T-P1'], 'min_qty': 1, 'max_qty': 2},
    'wm_replen': {'warehouse': WH, 'material': M1}, 'wm_carry': {'warehouse': WH}, 'wm_robot': {'code': 'T-R2'}, 'wm_dev_alarm': {'robot': 'T-R2'},
    'wm_zone_ctrl': {'code': 'T-Z2', 'name': 'x'}, 'wm_point_map': {'warehouse': WH, 'pos_type': 'port', 'port': 'P9', 'rcs_type': 'site', 'rcs_code': 'S9'},
}
for e in ENTITIES_WM:
    try:
        if e.internal or e.name.endswith('_line') or e.name in ('wm_cycle_slot', 'wm_avail_src', 'wm_count_report_line', 'wm_wave_line', 'wm_freeze_line'):
            r = asgi('GET', f'/api/e/{e.name}?size=5')
            ok(f'I12 列表 {e.name}', r['status'] == 200, r['status'])
            continue
        data = SAMPLE.get(e.name)
        if data is None:
            ok(f'I12 增删改查 {e.name}（缺样例）', False)
            continue
        data = {**{f.name: f.default for f in e.fields if f.req and f.default is not None and f.name not in data}, **data}     # 表单会带出的必填默认值
        i = new(e.name, data)
        rr = asgi('GET', f'/api/e/{e.name}/{i}')
        rem = {'wm_param_ovr': 'remark'}.get(e.name, 'remark' if any(f.name == 'remark' for f in e.fields) else None)
        if rem:
            put(e.name, i, {rem: 'x'})
        crud.delete_(e.name, i, ADMIN)
        ok(f'I12 增删改查 {e.name}', rr['status'] == 200 and not get(e.name, i))
    except HTTPException as ex:
        ok(f'I12 增删改查 {e.name}', False, ex.detail)
for ent in ('wm_wave', 'wm_pick', 'wm_putaway', 'wm_count', 'wm_count_report', 'wm_rpt_stale', 'wm_transit', 'wm_scrap', 'wm_rcv_task', 'wm_adjust', 'wm_avail', 'wm_expiry', 'wm_carry'):
    x = rows(ent, limit=1)
    if not x:
        ok(f'I13 AI 分析（规则版）{ent}（没有数据）', True)
        continue
    r = act(ent, x[0]['id'], 'ai')
    ok(f'I13 AI 分析（规则版）{ent}', r.get('text'), (r.get('text') or '')[:80])
for ent in ('wm_misc_in', 'wm_misc_out', 'wm_wave', 'wm_pick', 'wm_ship_task', 'wm_transfer', 'wm_transit', 'wm_count', 'wm_count_adj', 'wm_cycle_plan', 'wm_rcv_task',
            'wm_replen', 'wm_init', 'wm_carry', 'wm_robot', 'wm_barcode', 'wm_brand', 'wm_mat_policy', 'wm_scrap', 'wm_prod_in', 'wm_status_conv', 'wm_freeze', 'wm_point_map',
            'wm_zone_ctrl', 'wm_rpt_stale', 'wm_lot_ledger', 'wm_special'):
    pass
demo = [e for e in ('wm_misc_in', 'wm_misc_out', 'wm_wave', 'wm_pick', 'wm_ship_task', 'wm_transfer', 'wm_transit', 'wm_count', 'wm_count_adj', 'wm_cycle_plan', 'wm_rcv_task',
                    'wm_replen', 'wm_init', 'wm_carry', 'wm_robot', 'wm_barcode', 'wm_brand', 'wm_mat_policy', 'wm_scrap', 'wm_prod_in', 'wm_status_conv', 'wm_freeze',
                    'wm_point_map', 'wm_zone_ctrl', 'wm_dev_alarm') if not rows(e, limit=1)]
ok('I14 演示数据：各页面都有数据', not demo, demo)
from smartmom.wm import jobs  # noqa: E402
jobs(5)
ok('I15 后台作业跑一遍不报错', True)
ok('I16 新实体数', len(ENTITIES_WM) == 74, len(ENTITIES_WM))

# ═════════════════════════ K 可供库存口径 ═════════════════════════
# 同一物料 T-KA 在库 120：良品 85、待检 10、不良 5、质量冻结批次 20；另有销售预留 7（无订单）+ 3（有效销售订单）。
# 合格可用 = 85 − 10 = 75；MRP / 主计划自己把销售订单当需求，给有效订单的 3 不再扣 → 78。修复前各处都按 120 算。
section('K 可供库存口径：MRP / 排产齐套 / 备料汇总 / 可用库存报表只算合格可用')
from smartmom.bp import queries as BQ  # noqa: E402
from smartmom.erp import mrp as MRP  # noqa: E402
from smartmom.plan import common as PK  # noqa: E402


def setup_k(c):
    ka = db.insert(c, 'material', {'code': 'T-KA', 'name': 'T-KA', 'unit': '件', 'mtype': 'raw', 'price': 3})
    kp = db.insert(c, 'material', {'code': 'T-KP', 'name': 'T-KP', 'unit': '件', 'mtype': 'fg', 'price': 50})
    db.insert(c, 'bom', {'product': kp, 'component': ka, 'qty': 2})
    wo_ = db.insert(c, 'work_order', {'code': 'T-KWO', 'product': kp, 'qty': 50, 'status': 'released', 'priority': 1, 'due': K.now() + timedelta(days=3)}, raw=True)
    db.insert(c, 'wo_bom', {'work_order': wo_, 'material': ka, 'need': 100, 'issued': 0, 'issue_mode': 'pick'}, raw=True)
    cust = (db.rows(c, 'customer', limit=1) or [{}])[0].get('id')
    so_ = db.insert(c, 'sales_order', {'code': 'T-KSO', 'customer': cust, 'status': 'confirmed'}, raw=True)
    return ka, kp, wo_, so_


KA, KP, KWO, KSO = tx(setup_k)
tx(lambda c: S.post(c, 'in', KA, 100, WH2, lot='KA-1', ref='T-K1', rd='misc_in'))
tx(lambda c: S.post(c, 'in', KA, 20, WH2, lot='KA-2', ref='T-K2', rd='misc_in'))
tx(lambda c: S.change_state(c, KA, WH2, None, 'KA-1', 'good', 'qc', 10, 'T-K', 'tester'))
tx(lambda c: S.change_state(c, KA, WH2, None, 'KA-1', 'good', 'ng', 5, 'T-K', 'tester'))
new('lot_hold', {'lot': 'KA-2', 'material': KA, 'reason': '测试质量冻结'})
tx(lambda c: db.insert(c, 'sd_reserve', {'material': KA, 'warehouse': WH2, 'qty': 7, 'status': 'active'}, raw=True))
tx(lambda c: db.insert(c, 'sd_reserve', {'material': KA, 'warehouse': WH2, 'qty': 3, 'status': 'active', 'sales_order': KSO}, raw=True))
ok('K0 准备：T-KA 在库 120', qty_at(KA, WH2) == 120, qty_at(KA, WH2))
onh = tx(lambda c: PK.onhand(c, KA))
ok('K1 计划管理现存（主计划 / 可承诺 / 安全库存分析）= 合格可用 78（待检 / 不良 / 冻结批次 / 无订单的预留不算；有效订单的预留由订单需求自己扣）', onh == 78, onh)
sugg, _cap = tx(lambda c: MRP.run(c))
ks = [s for s in sugg if s['material'] == KA and s['kind'] in ('buy', 'make')]
ok('K2 MRP 净算：现存按 78 算，工单还要 100 → 建议补 22', MRP.LAST['onhand'].get(KA) == 78 and ks and abs(sum(s['qty'] for s in ks) - 22) < 1e-6,
   (MRP.LAST['onhand'].get(KA), [(s['kind'], s['qty']) for s in ks], ks[0]['reason'] if ks else ''))
ok('K3 MRP 建议原因写出库存总数和不可用的量', ks and '120' in ks[0]['reason'] and '42' in ks[0]['reason'], ks[0]['reason'] if ks else '')
r = asgi('POST', '/api/production/kitting/refresh', {})
kl = get('wo_kitting', work_order=KWO, material=KA)
st_ka = next((x for x in (r['json'] or {}).get('stock') or [] if x.get('material') == KA), None)
ok('K4 排产齐套：需求 100，已备只按合格可用 75 → 部分齐套', r['status'] == 200 and kl and kl['qty_need'] == 100 and kl['qty_ready'] == 75 and kl['status'] == 'partial',
   (r['status'], kl and (kl['qty_need'], kl['qty_ready'], kl['status'])))
ok('K5 齐套提示看得出总数和不可用：备注“库存 120，其中不可用 45（…）”，接口返回分项', kl and '120' in (kl['remark'] or '') and '45' in (kl['remark'] or '')
   and st_ka and st_ka['onhand'] == 120 and st_ka['unusable'] == 45 and st_ka['qc'] == 10 and st_ka['ng'] == 5 and st_ka['frozen'] == 20 and st_ka['reserved'] == 10,
   (kl and kl['remark'], st_ka))
with db.engine.connect() as c:
    sm = [x for x in BQ.QUERIES['wo_prep_sum']['fn'](c, {'work_order': KWO}) if 'T-KA' in str(x['material'])]
ok('K6 工单备料汇总：库存 120、其中不可用 45、可用 75 → 缺口 25', sm and sm[0]['stock'] == 120 and sm[0].get('unusable') == 45 and sm[0].get('avail') == 75 and sm[0]['short'] == 25,
   sm[0] if sm else None)
ok('K7 备料汇总列：库存 / 其中不可用 / 可用', [c_[0] for c_ in BQ.QUERIES['wo_prep_sum']['cols']][-4:] == ['stock', 'unusable', 'avail', 'short'],
   [c_[0] for c_ in BQ.QUERIES['wo_prep_sum']['cols']])
tx(lambda c: reports.refresh_avail(c, KA))
av = get('wm_avail', material=KA)
ok('K8 仓储“可用库存”报表同一口径：合格 85、冻结 20（质量冻结批次）、可用 75', av and av['good'] == 85 and av['frozen'] == 20 and av['avail'] == 75,
   av and (av['onhand'], av['good'], av['qc'], av['ng'], av['frozen'], av['reserved'], av['avail']))
# 修复前另外几处也按在库 120 算：AI 值守缺料、智能体缺料查询、首页低库存（工单 T-KWO 还要 T-KA 100）
import re  # noqa: E402

from smartmom.agent import queries as AQ  # noqa: E402
from smartmom.services import ai_watch as AW, home_feed as HF  # noqa: E402
with db.engine.connect() as c:
    fw = [f for f in AW.w_material(c, K.now()) if f['subject'] == 'T-KA']
ok('K9 AI 值守缺料：要 100、合格可用 75 → 提示缺 25，写出库存总数和不可用的构成', fw and '25' in fw[0]['title'] and '75' in fw[0]['summary'] and '120' in fw[0]['summary'],
   fw and (fw[0]['title'], fw[0]['summary']))
qs = [r for r in AQ.q_shortage({})['rows'] if r['material_code'] == 'T-KA']
ok('K10 智能体缺料查询：按合格可用 75 算，缺口 25（库存 120 照样列出）', qs and qs[0]['usable'] == 75 and qs[0]['shortage'] == 25 and qs[0]['stock'] == 120, qs)


def low_n():
    it = next((x for x in HF.rule_alerts(ADMIN, K.now()) if x['id'] == 'material:short'), None)
    return int(re.search(r'\d+', it['title']).group()) if it else 0


n_low = low_n()
tx(lambda c: db.update(c, 'material', KA, {'safety_stock': 80}, raw=True))
ok('K11 首页缺料预警（低于安全库存）：安全库存 80，在库 120 但合格可用 75 → 算低库存', low_n() == n_low + 1, (n_low, low_n()))
ov = [r for r in asgi('GET', '/api/warehouse/overview')['json'] if r['material'] == KA]
ok('K12 首页“低于安全库存”数（库存总览）：同一口径，T-KA 标低库存、给出合格可用', ov and all(r['low'] and r['avail'] == 75 for r in ov), ov)
tx(lambda c: db.update(c, 'material', KA, {'safety_stock': None}, raw=True))

# ═════════════════════════ L 重复过账 ═════════════════════════
# 过账 / 调出之后单据状态仍是“已审核”，状态流转表只看这一个字段：修复前再点一次“过账 / 调出”会再记一遍账（实测其他入库 10 → 20）。
section('L 重复过账：已过账的单据不能再过账、已调出的调拨单不能再调出')
LM = tx(lambda c: db.insert(c, 'material', {'code': 'T-LM', 'name': 'T-LM', 'unit': '件', 'mtype': 'raw', 'price': 2}))
LWH3 = tx(lambda c: db.insert(c, 'warehouse', {'code': 'T-WH3', 'name': '测试仓三', 'wtype': 'raw', 'inv_org': ORG, 'loc_mgmt': False, 'allow_neg': False}))
lr = misc_in([{'material': LM, 'qty': 10}], wh=WH2)
n_lm = len(rows('stock_txn', material=LM))
okb, det = raises(lambda: act('wm_misc_in', lr, 'post'), 409)
ok('L1 其他入库：已过账再点“过账”→ 409，库存和流水都不再增加', okb and qty_at(LM, WH2) == 10 and len(rows('stock_txn', material=LM)) == n_lm,
   (det, qty_at(LM, WH2), len(rows('stock_txn', material=LM))))
okb, det = raises(lambda: tx(lambda c: crud.run_action(c, 'wm_misc_in', db.get(c, 'wm_misc_in', lr), 'post', {}, ADMIN)), 409)
ok('L2 程序内部代为过账（发货作业、收货完成）同样拦下', okb and qty_at(LM, WH2) == 10, (det, qty_at(LM, WH2)))
ltf = new('wm_transfer', {'doc_date': TODAY.isoformat(), 'from_wh': WH2, 'to_wh': LWH3, 'doc_type': 'one'})
new('wm_transfer_line', {'doc': ltf, 'seq': 10, 'material': LM, 'qty': 3})
act('wm_transfer', ltf, 'submit')
act('wm_transfer', ltf, 'out')
okb, det = raises(lambda: act('wm_transfer', ltf, 'out'), 409)
ok('L3 直接调拨：已调出再点“调出”→ 409，只调了一次', okb and qty_at(LM, WH2) == 7 and qty_at(LM, LWH3) == 3, (det, qty_at(LM, WH2), qty_at(LM, LWH3)))
meta = {e['name']: e for e in asgi('GET', '/api/meta')['json']['entities']}
ok('L4 界面：“过账”按钮还要看执行状态、“调出”还要看在途进度（过账 / 调出后不再显示）',
   meta['wm_misc_in']['lifecycle']['actions']['post'].get('also') == {'exec_status': [None, 'todo']}
   and meta['wm_transfer']['lifecycle']['actions']['out'].get('also') == {'transit': [None, 'wait_out']},
   (meta['wm_misc_in']['lifecycle']['actions']['post'], meta['wm_transfer']['lifecycle']['actions']['out']))

# ═════════════════════════ M 幂等键 ═════════════════════════
# 部分数量的写操作（上架确认、扫码清点、调入、按 BOM 领料、手工出入库记录…）状态挡不住重复：网络重试 / 重复提交会再记一遍。
# 带同一个 Idempotency-Key 的请求只执行一次，第二次原样返回第一次的结果；同键不同内容 409；不带键的照旧执行。
section('M 幂等键（Idempotency-Key）：网络重试 / 重复提交只记一次账')
import threading  # noqa: E402

import sqlalchemy as sa  # noqa: E402

try:
    from smartmom import idem as IDEM  # noqa: E402
    from smartmom.schema import idem_t as IDEM_T  # noqa: E402
except ImportError:          # 修复前没有幂等键
    IDEM = IDEM_T = None


def post_k(path, body, key=None):
    return asgi('POST', path, body, {'Idempotency-Key': key} if key else None)


meta_i = asgi('GET', '/api/meta')['json'].get('idem') or {}
ok('M1 /api/meta 给出要带键的写操作清单（实体动作 / 新建即过账 / 专用接口）', meta_i.get('header') == 'Idempotency-Key' and 'wm_putaway.confirm' in meta_i.get('actions', [])
   and 'stock_txn' in meta_i.get('creates', []) and 'POST /api/production/issue_bom' in meta_i.get('routes', []), meta_i and {k: len(v) for k, v in meta_i.items() if isinstance(v, list)})
MM = tx(lambda c: db.insert(c, 'material', {'code': 'T-MM', 'name': 'T-MM', 'unit': '件', 'mtype': 'raw', 'price': 1}))
mpa = rows('wm_putaway', TABLES['wm_putaway'].c.src_code == get('wm_misc_in', misc_in([{'material': MM, 'qty': 10}]))['code'])[0]
PA = f"/api/e/wm_putaway/{mpa['id']}/do/confirm"
r1, r2 = post_k(PA, {'loc': 'T-S1', 'reason': 'T', 'qty': 4}, 'm-pa-1'), post_k(PA, {'loc': 'T-S1', 'reason': 'T', 'qty': 4}, 'm-pa-1')
ok('M2 部分上架 4 / 10，同一个键提交两次：只上架一次，第二次原样返回第一次的结果（响应头 Idempotent-Replayed）',
   r1['status'] == r2['status'] == 200 and r2['json'] == r1['json'] and r2.get('headers', {}).get('idempotent-replayed') == 'true'
   and get('wm_putaway', mpa['id'])['qty_done'] == 4 and qty_at(MM, WH, LOC['T-S1']) == 4,
   (r1['status'], r2['status'], r2.get('headers', {}).get('idempotent-replayed'), get('wm_putaway', mpa['id'])['qty_done'], qty_at(MM, WH, LOC['T-S1'])))
r3 = post_k(PA, {'loc': 'T-S1', 'reason': 'T', 'qty': 5}, 'm-pa-1')
ok('M3 同一个键、内容不同（数量 5）→ 409，不执行', r3['status'] == 409 and get('wm_putaway', mpa['id'])['qty_done'] == 4, (r3['status'], r3['json']))
r4 = post_k(PA, {'loc': 'T-S1', 'reason': 'T', 'qty': 100}, 'm-pa-2')
r5 = post_k(PA, {'loc': 'T-S1', 'reason': 'T', 'qty': 1}, 'm-pa-2')
ok('M4 第一次失败（数量超了 400）不留登记：同一个键改对了再提交能执行', r4['status'] == 400 and r5['status'] == 200 and get('wm_putaway', mpa['id'])['qty_done'] == 5,
   (r4['status'], r5['status'], get('wm_putaway', mpa['id'])['qty_done']))
post_k(PA, {'loc': 'T-S1', 'reason': 'T', 'qty': 1})
post_k(PA, {'loc': 'T-S1', 'reason': 'T', 'qty': 1})
ok('M5 不带键照旧执行（两次就记两次：这就是要靠键挡的重复）', get('wm_putaway', mpa['id'])['qty_done'] == 7, get('wm_putaway', mpa['id'])['qty_done'])
mrt = new('wm_rcv_task', {'material': MM, 'warehouse': WH, 'qty_notice': 10})
RS = f'/api/e/wm_rcv_task/{mrt}/do/scan'
post_k(RS, {'qty': 3}, 'm-scan-1')
post_k(RS, {'qty': 3}, 'm-scan-1')
ok('M6 收货扫码清点（数量累加）：同一个键两次只记 3', get('wm_rcv_task', mrt)['qty_scan'] == 3, get('wm_rcv_task', mrt)['qty_scan'])
mtf = new('wm_transfer', {'doc_date': TODAY.isoformat(), 'from_wh': WH2, 'to_wh': LWH3, 'doc_type': 'two'})
mtl = new('wm_transfer_line', {'doc': mtf, 'seq': 10, 'material': LM, 'qty': 4})
act('wm_transfer', mtf, 'submit')
act('wm_transfer', mtf, 'out')
TI = f'/api/e/wm_transfer/{mtf}/do/in'
post_k(TI, {'lines': {str(mtl): 1}}, 'm-tin-1')
post_k(TI, {'lines': {str(mtl): 1}}, 'm-tin-1')
ok('M7 两步调拨部分调入 1 / 4：同一个键两次只调入 1', get('wm_transfer_line', mtl)['qty_in'] == 1 and qty_at(LM, LWH3) == 4,
   (get('wm_transfer_line', mtl)['qty_in'], qty_at(LM, LWH3)))


def setup_m(c):
    comp = db.insert(c, 'material', {'code': 'T-MC', 'name': 'T-MC', 'unit': '件', 'mtype': 'raw', 'price': 1})
    prod = db.insert(c, 'material', {'code': 'T-MP', 'name': 'T-MP', 'unit': '件', 'mtype': 'fg', 'price': 9})
    db.insert(c, 'bom', {'product': prod, 'component': comp, 'qty': 2})
    w = db.insert(c, 'work_order', {'code': 'T-MWO', 'product': prod, 'qty': 10, 'status': 'released', 'priority': 5, 'due': K.now() + timedelta(days=2)}, raw=True)
    S.post(c, 'in', comp, 50, WH2, ref='T-M', rd='misc_in')
    return comp, w


MC, MWO = tx(setup_m)
n_mi = len(rows('material_issue', work_order=MWO))
b1 = post_k('/api/production/issue_bom', {'work_order': MWO, 'qty': 3, 'warehouse': WH2}, 'm-bom-1')
b2 = post_k('/api/production/issue_bom', {'work_order': MWO, 'qty': 3, 'warehouse': WH2}, 'm-bom-1')
ok('M8 专用接口：按 BOM 领料 3 套（6 件），同一个键两次只领一次', b1['status'] == b2['status'] == 200 and qty_at(MC, WH2) == 44 and len(rows('material_issue', work_order=MWO)) == n_mi + 1,
   (b1['status'], b2['status'], qty_at(MC, WH2)))
t1 = post_k('/api/e/stock_txn', {'ttype': 'in', 'material': MC, 'qty': 5, 'warehouse': WH2, 'ref_doc': 'T-M-TXN'}, 'm-txn-1')
t2 = post_k('/api/e/stock_txn', {'ttype': 'in', 'material': MC, 'qty': 5, 'warehouse': WH2, 'ref_doc': 'T-M-TXN'}, 'm-txn-1')
ok('M9 手工出入库记录（新建即过账）：同一个键两次只记一笔', t1['status'] == t2['status'] == 200 and t1['json'] == t2['json'] and len(rows('stock_txn', ref_doc='T-M-TXN')) == 1
   and qty_at(MC, WH2) == 49, (t1['status'], t2['status'], len(rows('stock_txn', ref_doc='T-M-TXN')), qty_at(MC, WH2)))
got = []
ths = [threading.Thread(target=lambda: got.append(post_k(PA, {'loc': 'T-S2', 'reason': 'T', 'qty': 2}, 'm-pa-par'))) for _ in range(2)]
for th in ths:
    th.start()
for th in ths:
    th.join()
ok('M10 同一个键两个请求同时到：只执行一次，两边拿到同样的结果', len(got) == 2 and all(g['status'] == 200 for g in got) and got[0]['json'] == got[1]['json']
   and get('wm_putaway', mpa['id'])['qty_done'] == 9, ([g['status'] for g in got], get('wm_putaway', mpa['id'])['qty_done']))
with db.engine.connect() as c:
    n_idem = c.execute(sa.select(sa.func.count()).select_from(IDEM_T)).scalar() if IDEM_T is not None else 0
ok('M11 登记过期清理（保留 7 天）', IDEM and n_idem > 0 and IDEM.purge(-1) == n_idem, n_idem)

n_ok = sum(1 for _, x in results if x)
print(f'\n{n_ok}/{len(results)} passed')
sys.exit(0 if n_ok == len(results) else 1)
