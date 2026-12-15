"""计划管理（plan）回归测试（不需要启动服务、不需要大模型）：python tests/cov_plan_check.py

A 主生产计划：按周毛需求（需求时界内只认订单）、预计可用量低于安全库存按批量补、ATP、负荷；人工改行；确认后计划时界内冻结
B 下达与冻结：按周生成工单、冻结期、解冻、回滚（草稿工单删除、主计划行退回）、再下达；下推 MRP（主计划产出作为供应）
C 主计划变更：发起 → 影响分析 → 提交 → 批准 → 生效；新数量小于已下达被拦
D 计划模拟：基准 / 加班 / 转委外 / 顺延方案，横向对比，采纳定版
E 产能负荷：工作中心 × 周（理论 × 效率 − 停机、已下达 + 计划占用）、判定、瓶颈、加班 / 转委外测算、下钻
F 产能可承诺：现货够 → 全量按期；缺口 → 关键资源排产、承诺交期、约束；回写订单行承诺交期
G 预测消耗：后向 / 前向 / 双向 / 同周 / 不冲销、超销、冻结；MRP 用冲销后的剩余预测
H 供需明细与平衡表：每次 MRP 落库（期初在库、各类元素、结存、净需求）、按周平衡、缺口判定
I 例外消息：扫描（提前期不足 / 物料短缺 / 在途逾期 / 产能超载 …）、去重、认领 / 按建议处置 / 关闭 / 忽略（必填原因）、规则停用
J 计划订单：确认锁定（重算不覆盖、作为供应不重复建议）、下推采购申请 / 生产工单 / 委外订单、取消、人工新建
K 工作台接口、计划日历、参数、AI 分析、演示数据、每个新实体增删改查、/api/meta
"""
import asyncio
import json
import os
import sys
import tempfile
from datetime import datetime, time, timedelta

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix='hm_plan_')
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
from smartmom.erp import mrp  # noqa: E402
from smartmom.plan import capacity, common as K, mps as MPS, mrpx  # noqa: E402
from smartmom.schema import TABLES  # noqa: E402
from smartmom.schema_plan import ENTITIES_PLAN  # noqa: E402

ADMIN = auth.user_by_name('admin')
ADMIN.setdefault('role_list', [ADMIN.get('role')])
TODAY = K.today()
MON = K.monday(TODAY)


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


# ───────────────────────── 测试用物料：成品 T-FG（BOM：T-RM × 2）、工艺 1 道（工位组 TG，60 s / 件）、2 台设备 ─────────────────────────
with db.engine.begin() as c:
    rm = db.insert(c, 'material', {'code': 'T-RM', 'name': '测试原料', 'unit': 'kg', 'mtype': 'raw', 'price': 5})
    fg = db.insert(c, 'material', {'code': 'T-FG', 'name': '测试成品', 'unit': '件', 'mtype': 'fg', 'price': 100, 'safety_stock': 20})
    db.insert(c, 'bom', {'product': fg, 'component': rm, 'qty': 2})
    proc = db.insert(c, 'process', {'code': 'TP1', 'name': '测试工序'})
    rt = db.insert(c, 'route', {'code': 'RT-T', 'name': '测试路线', 'product': fg, 'status': 'active'})
    db.insert(c, 'route_step', {'route': rt, 'seq': 10, 'process': proc, 'station_group': 'TG', 'std_cycle_s': 60})
    line = db.rows(c, 'line', limit=1)
    for i in (1, 2):
        db.insert(c, 'workstation', {'code': f'TG-{i}', 'name': f'测试工位{i}', 'group': 'TG', **({'line': line[0]['id']} if line else {})})
    db.insert(c, 'mat_plan', {'material': fg, 'make_buy': 'make', 'lead_days': 3, 'min_lot': 50, 'lot_multiple': 10})
    cust = db.rows(c, 'customer', limit=1)[0]['id']
    whf = db.get(c, 'warehouse', code='W-FG')['id']
    from smartmom.services.warehouse import move
    move(c, 'in', fg, 30, whf, ref='T', who='t', reason='t')


def mk_so(due, qty, mid=None):
    with db.engine.begin() as c:
        so = db.insert(c, 'sales_order', {'customer': cust, 'order_date': TODAY, 'status': 'confirmed'})
        sl = db.insert(c, 'so_line', {'sales_order': so, 'seq': 1, 'material': mid or fg, 'qty': qty, 'due': due, 'status': 'open', 'qty_shipped': 0})
        db.insert(c, 'so_schedule', {'so_line': sl, 'sales_order': so, 'due': due, 'qty': qty, 'qty_shipped': 0})
        return sl


sl1 = mk_so(MON + timedelta(days=2), 40)                 # 第 1 周
sl2 = mk_so(MON + timedelta(days=9), 60)                 # 第 2 周
with db.engine.begin() as c:
    db.insert(c, 'forecast', {'material': fg, 'due': MON + timedelta(days=4), 'qty': 100})       # 第 1 周（需求时界内，不认）
    db.insert(c, 'forecast', {'material': fg, 'due': MON + timedelta(days=30), 'qty': 80})       # 第 5 周

# ───────────────────────── A 主生产计划 ─────────────────────────
section('A 主生产计划')
mid = new('mps', {'material': fg, 'start': MON.isoformat(), 'dtf': 14, 'ptf': 14})
M = get('mps', mid)
L = lines('mps_line', 'mps', mid)
ok('A1 新建即按周生成（默认 12 周）', len(L) == 12 and M['period'].startswith(K.week_label(MON)), (len(L), M['period']))
ok('A2 需求时界内只认订单：第 1 周毛需求 = 订单 40（不含预测 100）', L[0]['gross'] == 40 and L[0]['fc_qty'] == 0)
w5 = L[4]
ok('A3 时界外：订单 + 冲销后的预测（第 5 周预测 80）', w5['fc_qty'] == 80 and w5['gross'] == 80, (w5['gross'], w5['fc_qty']))
ok('A4 预计可用量低于安全库存 20 → 按批量（最小 50、倍数 10）补：第 1 周 30 + 计划 − 40 ≥ 20 → 计划 50', L[0]['plan_qty'] == 50 and L[0]['pab'] == 40, (L[0]['plan_qty'], L[0]['pab']))
ok('A5 每周 PAB ≥ 安全库存', all((x['pab'] or 0) >= 20 - 1e-9 for x in L), [x['pab'] for x in L][:6])
ok('A6 ATP：第 1 周 = 库存 30 + 计划 50 − 本周订单 40 = 40', L[0]['atp'] == 40, L[0]['atp'])
ok('A7 工时 = 计划 × 60 s；负荷率有值', abs(L[0]['hours'] - 50 / 60) < 0.01 and L[0]['load_pct'] is not None, (L[0]['hours'], L[0]['load_pct']))
put('mps_line', L[2]['id'], {'plan_qty': 70})
L2 = lines('mps_line', 'mps', mid)
ok('A8 人工改行：标“人工调整”，重算保留', L2[2]['plan_qty'] == 70 and L2[2]['manual'])
r = act('mps', mid, 'confirm')
L3 = lines('mps_line', 'mps', mid)
ok('A9 确认：计划时界（14 天）内的周冻结', L3[0]['frozen'] and L3[1]['frozen'] and not L3[3]['frozen'], [x['frozen'] for x in L3[:4]])
ok('A10 冻结周不能直接改（要发起变更）', raises(lambda: put('mps_line', L3[0]['id'], {'plan_qty': 99}), 409)[0])
r = act('mps', mid, 'calc')
ok('A11 重算：冻结周的量不变', lines('mps_line', 'mps', mid)[0]['plan_qty'] == 50, r['msg'])

# ───────────────────────── B 下达与冻结 ─────────────────────────
section('B 下达与冻结')
r = act('mps', mid, 'release')
rel = get('pl_release', r['id'])
L4 = lines('mps_line', 'mps', mid)
wos = [w for w in rows('work_order', product=fg) if (w['remark'] or '').startswith('主计划')]
ok('B1 下达（第 1 周到计划时界）：按周生成工单草稿、回写已下达', rel['status'] == 'released' and rel['n_wo'] >= 1 and len(wos) == rel['n_wo'] and L4[0]['released'] == 50
   and L4[0]['open_qty'] == 0 and L4[0]['docs'], (rel['n_wo'], L4[0]['docs']))
ok('B2 工单交期 = 那周周五，开始 = 交期 − 提前期', wos[0]['due'].date() == MON + timedelta(days=4) and wos[0]['status'] == 'draft')
ok('B3 主计划状态 = 已下达', get('mps', mid)['plan_status'] == 'released')
wk = L4[1]['week']
act('pl_release', rel['id'], 'unfreeze', {'week': wk})
ok('B4 解冻指定周', not [x for x in lines('mps_line', 'mps', mid) if x['week'] == wk][0]['frozen'])
act('pl_release', rel['id'], 'freeze', {'weeks': 2})
ok('B5 设定冻结期 2 周', all(x['frozen'] for x in lines('mps_line', 'mps', mid)[:2]) and get('pl_release', rel['id'])['freeze_weeks'] == 2)
r = act('pl_release', rel['id'], 'rollback', {'reason': '测试'})
L5 = lines('mps_line', 'mps', mid)
ok('B6 回滚：草稿工单删除、主计划行退回未下达', not [w for w in rows('work_order', product=fg) if (w['remark'] or '').startswith('主计划')] and L5[0]['released'] == 0
   and L5[0]['open_qty'] == 50 and get('pl_release', rel['id'])['status'] == 'rolled_back', r['msg'])
r = act('mps', mid, 'release')
wos = [w for w in rows('work_order', product=fg) if (w['remark'] or '').startswith('主计划')]
ok('B7 再下达', wos and get('pl_release', r['id'])['status'] == 'released')
with db.engine.begin() as c:
    db.update(c, 'work_order', wos[0]['id'], {'status': 'released'}, raw=True)
ok('B8 工单已下达生产后不能回滚', raises(lambda: act('pl_release', r['id'], 'rollback', {'reason': 'x'}))[0])
lx = lines('mps_line', 'mps', mid)[6]
put('mps_line', lx['id'], {'plan_qty': 40})                 # 第 7 周人工排 40（未下达）
r = act('mps', mid, 'to_mrp')
run1 = r['id']
els = [e for e in rows('pl_element', run=run1) if e['material'] == fg]
ok('B9 下推 MRP：主计划未下达量作为“主计划产出”供应，组件按 BOM 展开需求', any(e['elem'] == 'mps' for e in els)
   and any(e['elem'] == 'dependent' and e['material'] == rm for e in rows('pl_element', run=run1)), [e['elem'] for e in els][:10])
sug_fg = [s for s in rows('mrp_suggestion', run=run1) if s['material'] == fg and s['kind'] == 'make']
ok('B10 主计划覆盖了成品需求：MRP 不再对成品重复建议生产', not sug_fg, [(s['qty'], s['need_date']) for s in sug_fg])

# ───────────────────────── C 主计划变更 ─────────────────────────
section('C 主计划变更')
L6 = lines('mps_line', 'mps', mid)
r = act('mps', mid, 'change', {'line': L6[0]['week'], 'new_qty': 80, 'reason': '客户追加'})
ch = get('mps_change', r['id'])
ok('C1 发起变更：记原数量', ch['old_qty'] == 50 and ch['status'] == 'draft')
r = act('mps_change', ch['id'], 'analyze')
ok('C2 影响分析（规则版）', '50' in r['text'] and '80' in r['text'], r['text'][:80])
act('mps_change', ch['id'], 'submit')
act('mps_change', ch['id'], 'approve')
act('mps_change', ch['id'], 'apply')
ok('C3 生效：冻结周的计划产出改为 80、未下达 30', lines('mps_line', 'mps', mid)[0]['plan_qty'] == 80 and lines('mps_line', 'mps', mid)[0]['open_qty'] == 30)
r = act('mps', mid, 'change', {'line': L6[0]['week'], 'new_qty': 10, 'reason': 'x'})
act('mps_change', r['id'], 'submit')
act('mps_change', r['id'], 'approve')
ok('C4 新数量小于已下达被拦', raises(lambda: act('mps_change', r['id'], 'apply'))[0])

# ───────────────────────── D 计划模拟 ─────────────────────────
section('D 计划模拟')
mid2 = new('mps', {'material': fg, 'start': MON.isoformat(), 'version': 'V2'})
for x in lines('mps_line', 'mps', mid2)[:3]:
    put('mps_line', x['id'], {'plan_qty': 30000})             # 30000 件 × 60 s = 500 工时 / 周，远超 2 台设备的产能
s0 = act('mps', mid2, 'simulate')['id']
S0 = get('pl_sim', s0)
ok('D1 基准方案：超负荷 → 交付不足、延期', S0['cap_status'] == 'over' and len(lines('pl_sim_week', 'sim', s0)) == 12, (S0['load_pct'], S0['ontime_pct'], S0['late_orders']))
s1 = act('pl_sim', s0, 'copy', {'adjust': 'overtime', 'ot_hours': 40})['id']
s2 = act('pl_sim', s0, 'copy', {'adjust': 'outsource', 'os_qty': 6000})['id']
S1, S2 = get('pl_sim', s1), get('pl_sim', s2)
ok('D2 加班方案：产出更多、有加班成本', S1['plan_total'] >= S0['plan_total'] and S1['extra_cost'] > 0, (S1['plan_total'], S0['plan_total'], S1['extra_cost']))
ok('D3 转委外方案：委外数量计入产出、有外协溢价', S2['plan_total'] >= S0['plan_total'] and S2['extra_cost'] > 0, (S2['plan_total'], S2['extra_cost']))
cmp_ = asgi('GET', f'/api/plan/sim/compare?mps={mid2}')['json']
ok('D4 横向对比：3 个方案', len(cmp_) == 3 and {x['adjust'] for x in cmp_} == {'none', 'overtime', 'outsource'})
act('pl_sim', s1, 'adopt')
ok('D5 采纳定版：只有一个已采纳；主计划 = 已模拟', get('pl_sim', s1)['verdict'] == 'adopted' and get('pl_sim', s0)['verdict'] == 'alt' and get('mps', mid2)['plan_status'] == 'simulated')
s3 = act('pl_sim', s0, 'copy', {'adjust': 'postpone', 'postpone_days': 7})['id']
ok('D6 顺延方案：记顺延订单数', get('pl_sim', s3)['adjust'] == 'postpone')

# ───────────────────────── E 产能负荷 ─────────────────────────
section('E 产能负荷')
n = tx(lambda c: capacity.recalc(c))
tg = [r_ for r_ in rows('pl_load') if r_['center'] == 'TG']
ok('E1 重算：每个工作中心 × 周一行', n > 0 and tg, n)
w1 = min(tg, key=lambda r_: r_['start'])
with db.engine.connect() as c:
    cap = K.capacity(c, 'TG', w1['start'], w1['end'])
ok('E2 可用工时 = 2 台 × 班次工时 × 工作日 × 效率 85%', abs(w1['avail_h'] - cap['avail_h']) < 0.01 and w1['machines'] == 2 and w1['eff_pct'] == 85, (w1['avail_h'], w1['theory_h']))
heavy = max(tg, key=lambda r_: r_['load_pct'] or 0)
ok('E3 主计划占用计入负荷（30000 件那几周超负荷，判产能超负荷）', heavy['judge'] == 'over' and heavy['planned_h'] > 0 and heavy['over_h'] > 0, (heavy['week'], heavy['load_pct']))
ok('E4 负荷构成明细', {p['src'] for p in lines('pl_load_part', 'load', heavy['id'])} >= {'mps'})
ok('E5 瓶颈标记', any(r_['bottleneck'] for r_ in rows('pl_load')))
r = act('pl_load', heavy['id'], 'overtime', {'hours': 10})
ok('E6 加班测算', '加班' in r['text'], r['text'][:80])
r = act('pl_load', heavy['id'], 'drill')
ok('E7 下钻工单 / 主计划明细', '主计划' in r['text'], r['text'][:80])
r = act('pl_load', heavy['id'], 'outsource')
ok('E8 转委外测算（没有委外资格时提示）', '委外' in r['text'])

# ───────────────────────── F 产能可承诺 ─────────────────────────
section('F 产能可承诺')
with db.engine.begin() as c:
    ctm = db.insert(c, 'material', {'code': 'T-CT', 'name': '现货测试', 'unit': '件', 'mtype': 'fg', 'price': 10})
    move(c, 'in', ctm, 100, whf, ref='T', who='t', reason='t')
c1 = new('pl_ctp', {'material': ctm, 'qty': 5, 'want_date': (TODAY + timedelta(days=5)).isoformat(), 'customer': cust})
C1 = get('pl_ctp', c1)
ok('F1 现货够：全量按期承诺、无约束', C1['mode'] == 'full' and C1['constraint'] == 'none' and C1['promise_date'] == TODAY + timedelta(days=5), (C1['mode'], C1['atp_qty'], C1['stock_avail']))
c2 = new('pl_ctp', {'material': fg, 'qty': 20000, 'want_date': (TODAY + timedelta(days=3)).isoformat(), 'customer': cust, 'so_line': sl2})
C2 = get('pl_ctp', c2)
ok('F2 大单：缺口按关键资源 TG 排产，承诺晚于期望、受产能约束', C2['need_make'] > 0 and C2['key_res'] == 'TG' and C2['constraint'] in ('capacity', 'both') and C2['mode'] in ('batch', 'partial', 'none'),
   (C2['ctp_qty'], C2['cap_date'], C2['mode'], C2['constraint']))
ok('F3 承诺构成：现货 / 在途 / 新排产分批', len(lines('pl_ctp_line', 'ctp', c2)) >= 1)
act('pl_ctp', c2, 'reply')
r = act('pl_ctp', c2, 'writeback')
ok('F4 答复并回写订单行承诺交期', get('so_line', sl2)['promise_date'] == C2['promise_date'] and get('pl_ctp', c2)['status'] == 'written', r['msg'])
ok('F5 没关联订单行不能回写', raises(lambda: (act('pl_ctp', c1, 'reply'), act('pl_ctp', c1, 'writeback')))[0])

# ───────────────────────── G 预测消耗 ─────────────────────────
section('G 预测消耗')
with db.engine.begin() as c:
    pm = db.insert(c, 'material', {'code': 'T-FC', 'name': '预测测试', 'unit': '件', 'mtype': 'fg', 'price': 10})
    f_b = db.insert(c, 'forecast', {'material': pm, 'due': MON + timedelta(days=14), 'qty': 100})
    f_f = db.insert(c, 'forecast', {'material': pm, 'due': MON + timedelta(days=24), 'qty': 50})
mk_so(MON + timedelta(days=17), 70, pm)                  # 后向窗口（7 天）里有 f_b
mk_so(MON + timedelta(days=19), 60, pm)
with db.engine.begin() as c:
    db.set_setting(c, 'plan_fc_rule', 'backward', '')
    mrpx.consume(c)
fb, ff = get('pl_fc_consume', forecast=f_b), get('pl_fc_consume', forecast=f_f)
ok('G1 后向消耗：订单冲掉之前 7 天内的预测（100 被冲 100），冲不完的记超销 30', fb['consumed'] == 100 and fb['remaining'] == 0 and fb['over'] and fb['over_qty'] == 30,
   (fb['consumed'], fb['over_qty']))
ok('G2 窗口外的预测不动（前向那条剩余 50）', ff['consumed'] == 0 and ff['remaining'] == 50)
with db.engine.begin() as c:
    db.set_setting(c, 'plan_fc_rule', 'both', '')
    mrpx.consume(c)
fb, ff = get('pl_fc_consume', forecast=f_b), get('pl_fc_consume', forecast=f_f)
ok('G3 双向：先后向再前向（第二张订单 60 冲后向 30 剩余 + 前向 30）', fb['consumed'] == 100 and ff['consumed'] == 30 and ff['remaining'] == 20, (fb['consumed'], ff['consumed']))
ok('G4 冲销还原步骤', len(lines('pl_fc_step', 'fc', fb['id'])) == 6)
act('pl_fc_consume', ff['id'], 'freeze')
with db.engine.begin() as c:
    db.set_setting(c, 'plan_fc_rule', 'none', '')
    mrpx.consume(c)
ok('G5 冻结的冲销结果不重算；不冲销规则下其它预测剩余 = 原值', get('pl_fc_consume', ff['id'])['consumed'] == 30 and get('pl_fc_consume', fb['id'])['remaining'] == 100)
with db.engine.begin() as c:
    db.set_setting(c, 'plan_fc_rule', 'backward', '')
    mrpx.consume(c)
r = act('mps', mid, 'to_mrp')
fcd = [e for e in rows('pl_element', run=r['id']) if e['material'] == pm and e['elem'] == 'forecast']
ok('G6 MRP 用冲销后的剩余预测（后向：f_b 剩 0 不进需求，f_f 冻结剩 20）', sum(e['qty_d'] for e in fcd) == 20, [(e['ref'], e['qty_d']) for e in fcd])
with db.engine.begin() as c:
    db.set_setting(c, 'plan_fc_rule', 'week', '')
run2 = r['id']

# ───────────────────────── H 供需明细与平衡表 ─────────────────────────
section('H 供需明细与平衡表')
els = [e for e in rows('pl_element', run=run2) if e['material'] == rm]
ok('H1 明细：期初在库在第一行、需求是相关需求', els and els[0]['elem'] == 'onhand' and any(e['elem'] == 'dependent' for e in els))
ok('H2 结存逐笔累计', all(abs(els[i]['balance'] - (els[i - 1]['balance'] + els[i]['delta'])) < 1e-6 for i in range(1, len(els))))
ok('H3 原料没库存：有净需求和计划订单元素', sum(e['net'] for e in els) > 0 and any(e['elem'] == 'planned' for e in els))
bal = [b for b in rows('pl_balance', run=run2) if b['material'] == rm]
ok('H4 平衡表按周、期末 = 期初 + 供应 + 计划 − 需求', bal and all(abs(b['closing'] - (b['opening'] + b['supply'] + b['planned'] - b['demand'])) < 1e-6 for b in bal))
ok('H5 缺口周判“存在缺口”', any(b['judge'] == 'short' and b['shortage'] > 0 for b in bal))
ok('H6 只保留最近两次运算', len({e['run'] for e in rows('pl_element')}) <= 2)

# ───────────────────────── I 例外消息 ─────────────────────────
section('I 例外消息')
with db.engine.begin() as c:
    po = db.insert(c, 'purchase_order', {'supplier': rows('supplier')[0]['id'], 'order_date': TODAY - timedelta(days=20), 'status': 'sent'})
    db.insert(c, 'po_line', {'purchase_order': po, 'seq': 1, 'material': rm, 'qty': 10, 'qty_received': 0, 'due': TODAY - timedelta(days=5), 'status': 'open'})
n1 = tx(lambda c: mrpx.scan(c))
types = {e['etype'] for e in rows('pl_exception')}
ok('I1 扫描：物料短缺、在途逾期、产能超载等', {'shortage', 'overdue_transit', 'overload'} <= types, sorted(types))
n2 = tx(lambda c: mrpx.scan(c))
ok('I2 再扫描不重复建', n2 == 0, (n1, n2))
x = next(e for e in rows('pl_exception') if e['etype'] == 'overdue_transit')
act('pl_exception', x['id'], 'claim')
ok('I3 认领', get('pl_exception', x['id'])['status'] == 'claimed' and get('pl_exception', x['id'])['owner'])
r = act('pl_exception', x['id'], 'handle')
ok('I4 按建议处置：给出处置说明并闭环、有处置记录', get('pl_exception', x['id'])['status'] == 'done' and len(lines('pl_exc_log', 'exc', x['id'])) >= 3, r['msg'][:60])
y = next(e for e in rows('pl_exception') if e['status'] == 'open')
ok('I5 忽略必须填原因', raises(lambda: act('pl_exception', y['id'], 'ignore', {}))[0])
act('pl_exception', y['id'], 'ignore', {'reason': '已知'})
ok('I6 忽略', get('pl_exception', y['id'])['status'] == 'ignored')
rule = rows('pl_exc_rule', etype='shortage')[0]
put('pl_exc_rule', rule['id'], {'enabled': False})
before = {e['id'] for e in rows('pl_exception')}
with db.engine.begin() as c:
    xt = TABLES['pl_exception']
    c.execute(xt.delete().where(xt.c.etype == 'shortage'))
tx(lambda c: mrpx.scan(c))
ok('I7 规则停用后不再产生该类例外', not [e for e in rows('pl_exception') if e['etype'] == 'shortage' and e['id'] not in before])
put('pl_exc_rule', rule['id'], {'enabled': True})
ok('I8 默认 12 条例外规则', len(rows('pl_exc_rule')) == 12)

# ───────────────────────── J 计划订单 ─────────────────────────
section('J 计划订单')
s_rm = [s for s in rows('mrp_suggestion', run=run2) if s['material'] == rm and s['kind'] == 'buy']
ok('J1 计划订单带订单类型 / 建议下单日 / 优先级', s_rm and s_rm[0]['order_type'] == 'buy' and s_rm[0]['suggest_order'], s_rm and s_rm[0]['order_type'])
firm = s_rm[0]
act('mrp_suggestion', firm['id'], 'firm')
r = act('mps', mid, 'to_mrp')
run3 = r['id']
f2 = get('mrp_suggestion', firm['id'])
ok('J2 确认锁定：重算后仍有效（挪到新运算）', f2['firm'] and f2['status'] in ('new', 'adjusted') and f2['run'] == run3)
again = [s for s in rows('mrp_suggestion', run=run3) if s['material'] == rm and s['kind'] == 'buy' and s['id'] != firm['id']]
tot_need = sum(e['qty_d'] for e in rows('pl_element', run=run3) if e['material'] == rm)
ok('J3 锁定的计划订单作为供应：同一需求不再重复建议', sum(s['qty'] for s in again) + (firm['qty_adj'] or firm['qty']) <= tot_need + max(50, firm['qty']) + 1e-6,
   ([s['qty'] for s in again], firm['qty'], tot_need))
r = act('mrp_suggestion', firm['id'], 'push_req')
ok('J4 下推采购申请', get('mrp_suggestion', firm['id'])['push_status'] == 'done' and get('purchase_req', code=r['msg'].split()[-1]) is not None, r['msg'])
mk = [s for s in rows('mrp_suggestion', run=run3) if s['kind'] == 'make' and s['status'] == 'new']
if mk:
    r = act('mrp_suggestion', mk[0]['id'], 'push_wo')
    ok('J5 下推生产工单', get('mrp_suggestion', mk[0]['id'])['status'] == 'released' and 'WO' in r['msg'], r['msg'])
else:
    ok('J5 下推生产工单（无自制建议，跳过）', True)
pid = new('mrp_suggestion', {'material': fg, 'qty': 25, 'need_date': (TODAY + timedelta(days=20)).isoformat()})
P = get('mrp_suggestion', pid)
ok('J6 人工新建计划订单：自动补运算 / 类型 / 下单日', P['run'] and P['kind'] == 'make' and P['origin'] == 'manual' and P['release_date'] == TODAY + timedelta(days=17))
r = act('mrp_suggestion', pid, 'push_os', {'supplier': '某表面处理厂'})
import re  # noqa: E402
mo = re.search(r'WW\d+', r['msg'])
o = get('outsource_order', code=mo.group(0)) if mo else None
ok('J7 下推委外订单（有 BOM → 发料委外 + 用料清单）', o and o['mode'] == 'issue' and o['qty'] == 25, r['msg'])
pid2 = new('mrp_suggestion', {'material': rm, 'qty': 5})
act('mrp_suggestion', pid2, 'cancel', {'reason': '不需要'})
ok('J8 取消', get('mrp_suggestion', pid2)['push_status'] == 'cancelled' and get('mrp_suggestion', pid2)['status'] == 'ignored')

# ───────────────────────── K 接口 / 实体 / 演示数据 ─────────────────────────
section('K 接口 / 实体 / 演示数据')
for path in ('/api/plan/overview', '/api/plan/summary', '/api/plan/net', '/api/plan/safety', '/api/plan/rccp', '/api/plan/achievement', '/api/plan/orders', '/api/plan/delays',
             '/api/plan/load', '/api/plan/calendar', '/api/plan/params'):
    rr = asgi('GET', path)
    ok(f'K1 接口 {path}', rr['status'] == 200 and rr['json'] is not None, str(rr['json'])[:100])
cal = asgi('GET', f'/api/plan/calendar?year={TODAY.year}')['json']
ok('K2 计划日历：全年每天 + 工作日统计', len(cal['days']) in (365, 366) and cal['workdays'] + cal['restdays'] == len(cal['days']))
ok('K3 参数保存 / 未知键 400', asgi('PUT', '/api/plan/params', {'plan_eff_pct': '90'})['status'] == 200 and asgi('PUT', '/api/plan/params', {'x': 1})['status'] == 400)
ok('K4 主计划批量生成接口', asgi('POST', '/api/plan/mps/generate', {})['status'] == 200)
for path in ('/api/plan/load/recalc', '/api/plan/exceptions/scan', '/api/plan/fc/recalc'):
    ok(f'K5 {path}', asgi('POST', path, {})['status'] == 200)
for ent in ('mps', 'pl_sim', 'pl_load', 'pl_ctp', 'pl_exception', 'pl_fc_consume', 'mrp_suggestion', 'pl_balance', 'mps_change'):
    x = rows(ent)[0]
    r = act(ent, x['id'], 'ai')
    ok(f'K6 AI 分析（规则版）{ent}', r.get('text'), r.get('text', '')[:60])
meta = {e['name']: e for e in asgi('GET', '/api/meta')['json']['entities']}
ok('K7 /api/meta：主计划 lifecycle、动作表单；计划订单可新建、带下推动作', meta['mps']['lifecycle']['field'] == 'plan_status' and 'change' in meta['mps']['action_forms']
   and 'push_os' in meta['mrp_suggestion']['actions'])
for ent, data in (('mps', {'material': fg}), ('pl_sim', {'name': 'x', 'mps': mid2}), ('pl_release', {'mps': mid2}), ('pl_ctp', {'material': fg, 'qty': 1, 'want_date': TODAY.isoformat()}),
                  ('pl_exception', {'etype': 'shortage', 'text': 'x'}), ('pl_exc_rule', {'etype': 'shortage'}), ('mps_change', {'mps': mid2, 'new_qty': 1})):
    try:
        i = new(ent, data)
        rr = asgi('GET', f'/api/e/{ent}?size=5')
        crud.delete_(ent, i, ADMIN)
        ok(f'K8 增删改查 {ent}', rr['status'] == 200 and not get(ent, i))
    except HTTPException as ex:
        ok(f'K8 增删改查 {ent}', False, ex.detail)
ok('K9 演示数据：主计划 / 模拟 / 下达 / 负荷 / 例外 / 可承诺 / 预测消耗 / 变更', all(rows(e) for e in ('mps', 'pl_sim', 'pl_release', 'pl_load', 'pl_exception', 'pl_ctp', 'pl_fc_consume', 'mps_change')))
ok('K10 新实体数', len(ENTITIES_PLAN) == 18, len(ENTITIES_PLAN))
from smartmom.plan import jobs  # noqa: E402
jobs()
ok('K11 后台作业跑一遍不报错', True)

n_ok = sum(1 for _, x in results if x)
print(f'\n{n_ok}/{len(results)} passed')
sys.exit(0 if n_ok == len(results) else 1)
