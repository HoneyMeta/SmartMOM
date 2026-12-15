"""研发与工艺（plm）回归测试（不需要启动服务、不需要大模型）：python tests/cov_plm_check.py

A 物料版本：版本号唯一、发布要分类（参数）、已有发布版本时要 ECN、发布作废旧版本并回写物料当前版本
B 设计 BOM：明细校验、发布前检查（禁用优选等级 / 停产 / 子件没有发布版本 / 物质合规拦截）、发布作废旧版本、发布后不能改明细、转制造 BOM、新版本与比较、从现有 BOM 带出
C 设计特殊特性：特性库带分类、推到 FMEA（没有就建 DFMEA，按 CC / SC 定严重度）、核对控制计划
D 工序资源：资源类型和引用要一致
E 模具开发：开模申请 提交 → 批准 → 建模具（待验收）+ 成本单；成本合计 / 单件摊销 / 超预算；试模：严重问题拦验收、有条件接收、不通过 → 再试一轮（带未关问题）、验收后模具可用
F 产品配置：选配条件（= / != / IN / 数值比较 / AND / OR）、条件里的特性要在适用特性里、变体生成（物料编码后缀、按条件取行）、缺值且没默认被拦
G 物质合规：申报行按 CAS 对上受限物质、确认后有有效期、超限 / 豁免 / 检测报告不合格 / 缺申报、产品按 BOM 展开校验、合规矩阵
H 认证资料与作业：到期状态、申报过期
I 研发项目：套用模板（阶段 + 交付物任务 + 计划日期）、评审要交付物都完成、进入下一阶段、进度、逾期；需求 接受 → 实现（要关联设计）→ 验证
J 状态检查：接口直接调动作也按状态流转表拦
K 接口、参数、AI 分析、/api/meta、每个新实体增删改查、演示数据、后台作业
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
TMP = tempfile.mkdtemp(prefix='hm_plm_')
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
from smartmom.plm import common as K, comply, config, proj as PROJ  # noqa: E402
from smartmom.schema import TABLES  # noqa: E402
from smartmom.schema_plm import ENTITIES_PLM  # noqa: E402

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


# ───────────────────────── 测试数据：成品 T-P1（BOM：T-C1 × 2、T-C2 × 1），T-C1 下层 T-R1 × 0.5 ─────────────────────────
CAT = rows('material_category')[0]['id']
P1 = new('material', {'code': 'T-P1', 'name': '测试产品', 'mtype': 'fg', 'unit': '件', 'price': 100, 'category': CAT})
C1 = new('material', {'code': 'T-C1', 'name': '测试子件一', 'mtype': 'semi', 'unit': '件', 'price': 20, 'category': CAT})
C2 = new('material', {'code': 'T-C2', 'name': '测试子件二', 'mtype': 'raw', 'unit': '件', 'price': 5, 'category': CAT})
R1 = new('material', {'code': 'T-R1', 'name': '测试原料', 'mtype': 'raw', 'unit': 'kg', 'price': 8, 'category': CAT})
NOCAT = new('material', {'code': 'T-NC', 'name': '没分类', 'mtype': 'raw', 'unit': '件', 'price': 1})
for prod, comp, q in ((P1, C1, 2), (P1, C2, 1), (C1, R1, 0.5)):
    new('bom', {'product': prod, 'component': comp, 'qty': q})
setp(plm_bom_compliance='off')

# ───────────────────────── A 物料版本 ─────────────────────────
section('A 物料版本')
va = new('plm_mat_version', {'material': C1, 'version': 'A'})
okk, _ = raises(lambda: new('plm_mat_version', {'material': C1, 'version': 'A'}), 409)
ok('A1 同一物料版本号唯一', okk)
r = act('plm_mat_version', va, 'release')
ok('A2 发布：状态、发布人、物料当前版本 = A', get('plm_mat_version', va)['status'] == 'released' and get('material', C1)['plm_rev'] == 'A', r['msg'])
vb = new('plm_mat_version', {'material': C1, 'version': 'B'})
ok('A3 新版本自动记上一版本', get('plm_mat_version', vb)['prev'] == va)
okk, det = raises(lambda: act('plm_mat_version', vb, 'release'), 409)
ok('A4 已有发布版本 → 新版本发布要 ECN（参数）', okk and 'ECN' in str(det), det)
ecn = rows('ecn')[0]['id'] if rows('ecn') else new('ecn', {'title': 'T', 'ctype': 'design'})
put('plm_mat_version', vb, {'ecn': ecn})
setp(plm_chg_ecn_effective='0')
act('plm_mat_version', vb, 'release')
ok('A5 带 ECN 发布：旧版本作废、物料当前版本 = B', get('plm_mat_version', va)['status'] == 'obsolete' and get('material', C1)['plm_rev'] == 'B')
vn = new('plm_mat_version', {'material': NOCAT, 'version': 'A'})
okk, det = raises(lambda: act('plm_mat_version', vn, 'release'), 409)
ok('A6 物料没有分类不能发布（物料控制策略）', okk and '分类' in str(det), det)
setp(plm_mat_need_category='0')
act('plm_mat_version', vn, 'release')
ok('A7 关掉参数后可以发布', get('plm_mat_version', vn)['status'] == 'released')
setp(plm_mat_need_category='1')

# ───────────────────────── B 设计 BOM ─────────────────────────
section('B 设计 BOM')
e1 = new('plm_ebom', {'product': P1, 'version': 'A'})
okk, _ = raises(lambda: new('plm_ebom_line', {'ebom': e1, 'component': P1, 'qty': 1}), 400)
ok('B1 子件不能是产品自己', okk)
r = act('plm_ebom', e1, 'from_bom')
el = lines('plm_ebom_line', 'ebom', e1)
ok('B2 从现有 BOM 带出：2 行、带单位、行数', len(el) == 2 and all(x['unit'] for x in el) and get('plm_ebom', e1)['lines_n'] == 2, r['msg'])
vc2 = new('plm_mat_version', {'material': C2, 'version': 'A'})
r = act('plm_ebom', e1, 'check')
ok('B3 发布前检查：子件有版本记录但没有发布 → 不能发布', '没有已发布的物料版本' in r['text'], r['text'])
act('plm_mat_version', vc2, 'release')
tx(lambda c: db.update(c, 'material', C2, {'pref_grade': 'X', 'ban_reason': '含铅禁用'}, raw=True))
okk, det = raises(lambda: act('plm_ebom', e1, 'release'), 409)
ok('B4 禁用优选等级 X 的子件 → 不能发布', okk and '优选等级' in str(det), det)
tx(lambda c: db.update(c, 'material', C2, {'pref_grade': 'A', 'lifecycle': 'phase_out'}, raw=True))
r = act('plm_ebom', e1, 'release')
ok('B5 逐步停产只提醒，发布成功', get('plm_ebom', e1)['status'] == 'released' and '提醒' in r['msg'], r['msg'])
okk, _ = raises(lambda: new('plm_ebom_line', {'ebom': e1, 'component': R1, 'qty': 1}), 409)
ok('B6 已发布不能再改明细', okk)
r = act('plm_ebom', e1, 'to_mbom')
mb = get('mbom', r['id'])
ok('B7 转制造 BOM：草稿、来源 EBOM、2 行', mb['vstatus'] == 'draft' and 'A' in (mb['ebom'] or '') and len(rows('mbom_line', mbom=mb['id'])) == 2 and get('plm_ebom', e1)['mbom'] == mb['id'])
r = act('plm_ebom', e1, 'new_version')
e2 = r['id']
ok('B8 新版本 B：复制明细、上一版本', get('plm_ebom', e2)['version'] == 'B' and get('plm_ebom', e2)['prev'] == e1 and len(lines('plm_ebom_line', 'ebom', e2)) == 2)
l2 = lines('plm_ebom_line', 'ebom', e2)[0]
put('plm_ebom_line', l2['id'], {'qty': 3})
new('plm_ebom_line', {'ebom': e2, 'component': R1, 'qty': 0.2})
r = act('plm_ebom', e2, 'compare')
kinds = sorted(x['kind'] for x in r['rows'])
ok('B9 比较：1 处变化、1 处新增', kinds == ['add', 'chg'], r.get('text'))
okk, det = raises(lambda: act('plm_ebom', e2, 'release'), 409)
ok('B10 已有发布版本：新版本要关联带 ECN 的物料版本（变更控制）', okk and 'ECN' in str(det), det)
vp = new('plm_mat_version', {'material': P1, 'version': 'B', 'ecn': ecn})
put('plm_ebom', e2, {'mat_version': vp})
act('plm_ebom', e2, 'release')
ok('B11 发布新版本 → 旧版本作废', get('plm_ebom', e2)['status'] == 'released' and get('plm_ebom', e1)['status'] == 'obsolete')
okk, _ = raises(lambda: crud.delete_('plm_ebom', e2, ADMIN), 400)
ok('B12 已发布的不能删', okk)

# ───────────────────────── C 设计特殊特性 ─────────────────────────
section('C 设计特殊特性')
lib = new('plm_special_char', {'code': 'T-CC', 'name': '测试关键', 'cls': 'CC'})
dc = new('plm_design_char', {'product': P1, 'name': '测试孔径', 'lib': lib, 'cls': 'none', 'lo': 9.98, 'hi': 10.02, 'unit': 'mm'})
ok('C1 选了特性库 → 分类跟库（CC）', get('plm_design_char', dc)['cls'] == 'CC')
okk, _ = raises(lambda: new('plm_design_char', {'product': P1, 'name': 'x', 'lo': 2, 'hi': 1}), 400)
ok('C2 上限小于下限被拦', okk)
r = act('plm_design_char', dc, 'to_fmea')
f = get('pfmea', get('plm_design_char', dc)['pfmea'])
fr = rows('pfmea_row', pfmea=f['id'])
ok('C3 没有 FMEA → 建 DFMEA，加一行：CC、严重度 9、上下限', f['fmea_type'] == 'dfmea' and fr and fr[0]['special'] == 'CC' and fr[0]['severity'] == 9 and fr[0]['lo'] == 9.98, r['msg'])
act('plm_design_char', dc, 'to_fmea')
ok('C4 再推一次只更新、不重复加行', len(rows('pfmea_row', pfmea=f['id'])) == 1)
r = act('plm_design_char', dc, 'sync')
ok('C5 核对：控制计划里没有', not get('plm_design_char', dc)['in_cp'] and '控制计划' in r['msg'], r['msg'])
cp = new('control_plan', {'title': 'T 控制计划', 'product': P1, 'phase': 'production'})
new('cp_item', {'plan': cp, 'product_char': '测试孔径', 'special': 'CC'})
act('plm_design_char', dc, 'sync')
ok('C6 加进控制计划后核对 → 已进控制计划', get('plm_design_char', dc)['in_cp'])

# ───────────────────────── D 工序资源 ─────────────────────────
section('D 工序资源')
proc = rows('process')[0]['id']
okk, _ = raises(lambda: new('plm_op_resource', {'process': proc, 'rtype': 'gauge'}), 400)
ok('D1 资源类型 = 检具但没选检具 → 400', okk)
g = rows('gauge')[0]['id']
new('plm_op_resource', {'process': proc, 'rtype': 'gauge', 'gauge': g})
ok('D2 选了检具可以保存', rows('plm_op_resource', gauge=g))

# ───────────────────────── E 模具开发 ─────────────────────────
section('E 模具开发')
mr = new('plm_mold_request', {'product': P1, 'reason': 'new', 'cavities': 2, 'life_shots': 10000, 'budget': 50000})
okk, _ = raises(lambda: act('plm_mold_request', mr, 'approve'), 409)
ok('E1 草稿不能直接批准（状态检查）', okk)
act('plm_mold_request', mr, 'submit')
act('plm_mold_request', mr, 'approve')
r = act('plm_mold_request', mr, 'to_tooling')
tl = get('tooling', r['id'])
mc = rows('plm_mold_cost', request=mr)[0]
ok('E2 建模具：待验收、型腔 2、申请完成；自动建成本单（预算 50000、摊销模次 10000）', tl['status'] == 'accepting' and tl['cavities'] == 2 and get('plm_mold_request', mr)['status'] == 'done'
   and mc['budget'] == 50000 and mc['plan_shots'] == 10000, (tl['status'], mc['budget'], mc['plan_shots']))
put('plm_mold_cost', mc['id'], {'design': 5000, 'material': 30000, 'machining': 20000})
mc = get('plm_mold_cost', mc['id'])
ok('E3 成本合计 55000、单件摊销 5.5、超预算 5000', mc['total'] == 55000 and mc['per_piece'] == 5.5 and mc['variance'] == 5000, (mc['total'], mc['per_piece'], mc['variance']))
t1 = new('plm_mold_trial', {'tooling': tl['id'], 'sample_qty': 20, 'ok_qty': 18, 'cycle_s': 60})
ok('E4 合格率 90%', get('plm_mold_trial', t1)['yield_pct'] == 90)
okk, _ = raises(lambda: new('plm_mold_trial', {'tooling': tl['id'], 'sample_qty': 5, 'ok_qty': 6}), 400)
ok('E5 合格数不能大于样件数', okk)
i1 = new('plm_mold_issue', {'trial': t1, 'issue': '飞边', 'severity': 'minor'})
i2 = new('plm_mold_issue', {'trial': t1, 'issue': '缩松', 'severity': 'major'})
ok('E6 未关问题数 2', get('plm_mold_trial', t1)['issues_open'] == 2)
okk, det = raises(lambda: act('plm_mold_trial', t1, 'accept', {'conditional': True}), 409)
ok('E7 有严重问题没关 → 不能验收（有条件也不行）', okk and '严重' in str(det), det)
act('plm_mold_trial', t1, 'reject', {'note': '缩松'})
r = act('plm_mold_trial', t1, 'next_round')
t2 = r['id']
ok('E8 再试一轮：第 2 轮，带过去 2 个未关问题', get('plm_mold_trial', t2)['round'] == 2 and get('plm_mold_trial', t2)['issues_open'] == 2, r['msg'])
for i in rows('plm_mold_issue', trial=t2):
    if i['severity'] == 'major':
        act('plm_mold_issue', i['id'], 'close')
okk, _ = raises(lambda: act('plm_mold_trial', t2, 'accept'), 409)
ok('E9 还有一般问题没关 → 不选有条件接收不能验收', okk)
put('plm_mold_trial', t2, {'sample_qty': 20, 'ok_qty': 20})
r = act('plm_mold_trial', t2, 'accept', {'conditional': True, 'note': '飞边下次保养处理'})
ok('E10 有条件接收 → 模具可用', get('plm_mold_trial', t2)['result'] == 'conditional' and get('tooling', tl['id'])['status'] == 'available', r['msg'])

# ───────────────────────── F 产品配置 ─────────────────────────
section('F 产品配置')
ch = {'COLOR': 'RED', 'LEN': 120.0, 'OPT': ['A', 'B']}
ok('F1 条件：= / != / IN / 数值 / AND / OR', config.match('COLOR=RED', ch) and config.match('COLOR!=BLUE', ch) and config.match('OPT IN (B,C)', ch)
   and config.match('LEN>100 AND COLOR=RED', ch) and config.match('COLOR=BLUE OR LEN<=120', ch) and not config.match('COLOR=BLUE AND LEN>100', ch) and config.match('', ch))
fc = new('plm_feature', {'code': 'TCOL', 'name': '颜色', 'ftype': 'option'})
new('plm_feature_value', {'feature': fc, 'code': 'RED', 'name': '红', 'suffix': 'R', 'is_default': True, 'seq': 1})
new('plm_feature_value', {'feature': fc, 'code': 'BLK', 'name': '黑', 'suffix': 'K', 'seq': 2})
fs = new('plm_feature', {'code': 'TSZ', 'name': '尺寸', 'ftype': 'option'})
new('plm_feature_value', {'feature': fs, 'code': 'S', 'name': '小', 'seq': 1})
new('plm_feature_value', {'feature': fs, 'code': 'L', 'name': '大', 'seq': 2})
cb = new('plm_cbom', {'product': P1, 'features': 'TCOL,TSZ'})
new('plm_cbom_line', {'cbom': cb, 'component': C1, 'qty': 2})
new('plm_cbom_line', {'cbom': cb, 'component': C2, 'qty': 1, 'cond': 'TCOL=BLK'})
new('plm_cbom_line', {'cbom': cb, 'component': R1, 'qty': 0.3, 'cond': 'TSZ=L OR TCOL=BLK'})
okk, _ = raises(lambda: new('plm_cbom_line', {'cbom': cb, 'component': R1, 'qty': 1, 'cond': 'XX=1'}), 400)
ok('F2 条件里的特性不在适用特性里 → 400', okk)
act('plm_cbom', cb, 'release')
v1 = new('plm_variant', {'cbom': cb, 'choice': {'TSZ': 'L'}})
r = act('plm_variant', v1, 'generate')
vv = get('plm_variant', v1)
m = get('material', vv['material'])
ok('F3 变体：颜色取默认红 → 编码 T-P1-R-L、行 = 子件一 + 原料（大）', m['code'] == 'T-P1-R-L' and vv['lines_n'] == 2 and {x['component'] for x in lines('plm_ebom_line', 'ebom', vv['ebom'])} == {C1, R1},
   (m['code'], vv['lines_n'], r['msg']))
v2 = new('plm_variant', {'cbom': cb, 'choice': {'TCOL': 'BLK'}})
okk, det = raises(lambda: act('plm_variant', v2, 'generate'), 400)
ok('F4 尺寸没选、也没有默认值 → 400', okk and '尺寸' in str(det), det)
v3 = new('plm_variant', {'cbom': cb, 'choice': {'TCOL': 'BLK', 'TSZ': 'S'}})
act('plm_variant', v3, 'generate')
ok('F5 黑色小号：3 行（子件二和原料都因黑色带上）', get('plm_variant', v3)['lines_n'] == 3)
okk, _ = raises(lambda: act('plm_variant', v3, 'generate'), 409)
ok('F6 已生成的变体不能再生成（状态检查）', okk)

# ───────────────────────── G 物质合规 ─────────────────────────
section('G 物质合规')
pb = rows('plm_substance', code='RH-PB')[0]
d1 = new('plm_declaration', {'material': R1, 'mass_g': 500})
dl = new('plm_decl_line', {'decl': d1, 'cas': '7439-92-1', 'ppm': 1500})
ok('G1 申报行按 CAS 对上受限物质（铅）', get('plm_decl_line', dl)['substance'] == pb['id'] and get('plm_decl_line', dl)['name'])
r = tx(lambda c: comply.check_parts(c, [R1]))
ok('G2 草稿申报不算 → 缺申报', len(r['missing']) == 1 and not r['violations'])
act('plm_declaration', d1, 'confirm')
ok('G3 确认：有效期 = 今天 + 参数天数', get('plm_declaration', d1)['valid_to'] == TODAY + timedelta(days=730))
r = tx(lambda c: comply.check_parts(c, [R1]))
ok('G4 铅 1500 ppm > 1000 → 超限：RoHS 和 ELV 两个清单都算', {v['reg'] for v in r['violations']} >= {'RoHS', 'ELV'} and all(v['ppm'] == 1500 for v in r['violations']), r['violations'][:2])
put('plm_decl_line', dl, {'exemption': '6(b)'})
ok('G5 写了豁免条款 → 不算超限', not tx(lambda c: comply.check_parts(c, [R1]))['violations'])
new('reg_compliance', {'level': 'law', 'material': C2, 'regulation': 'rohs', 'result': 'fail', 'reg_detail': '镉超标'})
r = tx(lambda c: comply.check_parts(c, [C2]))
ok('G6 质量模块检测报告不合格也算超限', r['violations'] and r['violations'][0]['substance'] == '镉超标')
hc = new('plm_comp_check', {'product': P1})
r = act('plm_comp_check', hc, 'run')
x = get('plm_comp_check', hc)
ok('G7 产品按 BOM 展开：叶子 = 原料 + 子件二（2 个），子件二不合格 → 不符合', x['parts'] == 2 and x['result'] == 'fail' and x['violations'] >= 1, r['msg'])
setp(plm_bom_compliance='block')
e3 = new('plm_ebom', {'product': C2, 'version': 'A'})
new('plm_ebom_line', {'ebom': e3, 'component': R1, 'qty': 1})
tx(lambda c: db.update(c, 'plm_decl_line', dl, {'exemption': None}, raw=True))
okk, det = raises(lambda: act('plm_ebom', e3, 'release'), 409)
ok('G8 BOM 控制 = 拦截：子件超限 → 设计 BOM 不能发布', okk and 'ppm' in str(det), det)
setp(plm_bom_compliance='off')
mx = asgi('GET', f'/api/plm/compliance?product={P1}')['json']
ok('G9 合规矩阵：每个叶子物料 × 法规', mx['rows'] and 'rohs' in mx['rows'][0] and any(r_['rohs'] == 'fail' for r_ in mx['rows']), mx['rows'][:2])

# ───────────────────────── H 认证资料 / 作业 ─────────────────────────
section('H 认证资料 / 作业')
ce = new('plm_cert', {'code': 'T-CE', 'product': P1, 'ctype': 'ce', 'valid_to': str(TODAY + timedelta(days=10))})
ok('H1 10 天后到期 → 即将到期', get('plm_cert', ce)['status'] == 'expiring' and get('plm_cert', ce)['days_left'] == 10)
put('plm_cert', ce, {'valid_to': str(TODAY - timedelta(days=1))})
ok('H2 过期', get('plm_cert', ce)['status'] == 'expired')
tx(lambda c: db.update(c, 'plm_declaration', d1, {'valid_to': TODAY - timedelta(days=1)}, raw=True))
n = tx(comply.jobs)
ok('H3 作业：过期的申报 → 已过期', get('plm_declaration', d1)['status'] == 'expired' and n.get('decl', 0) >= 1, n)

# ───────────────────────── I 研发项目 / 需求 ─────────────────────────
section('I 研发项目 / 需求')
tp = new('plm_stage_tpl', {'code': 'T-TPL', 'name': '两阶段', 'ptype': 'rd'})
new('plm_stage_tpl_line', {'tpl': tp, 'seq': 10, 'name': '设计', 'days': 5, 'deliverables': '图纸\nDFMEA'})
new('plm_stage_tpl_line', {'tpl': tp, 'seq': 20, 'name': '验证', 'days': 3, 'deliverables': '试验报告'})
emp = rows('employee')[0]['id']
pj = new('project', {'code': 'T-PRJ', 'name': '测试项目', 'ptype': 'rd', 'manager': emp, 'start': str(TODAY - timedelta(days=10))})
okk0, _ = raises(lambda: act('project', pj, 'apply_tpl', {'tpl': 'NOPE'}), 409)
ok('I0 模板编码不存在 → 409（不会套别的模板）', okk0 and not rows('plm_proj_stage', project=pj))
r = act('project', pj, 'apply_tpl', {'tpl': 'T-TPL'})
st = rows('plm_proj_stage', project=pj)
tk = rows('plm_proj_task', project=pj)
ok('I1 套用模板：2 个阶段、3 个任务、日期顺排、第一阶段进行中', len(st) == 2 and len(tk) == 3 and st[0]['plan_start'] == TODAY - timedelta(days=10)
   and st[0]['plan_end'] == TODAY - timedelta(days=6) and st[1]['plan_start'] == TODAY - timedelta(days=5) and st[0]['status'] == 'active', r['msg'])
okk, _ = raises(lambda: act('project', pj, 'apply_tpl', {'tpl': 'T-TPL'}), 409)
ok('I2 已有阶段不能再套', okk)
s1 = sorted(st, key=lambda x: x['seq'])[0]
okk, det = raises(lambda: act('plm_proj_stage', s1['id'], 'pass_gate'), 409)
ok('I3 交付物没完成不能评审通过', okk and '图纸' in str(det), det)
tx(lambda c: PROJ.refresh(c, pj))
ok('I4 逾期标记：第一阶段任务已过计划完成日', all(t['overdue'] for t in rows('plm_proj_task', stage=s1['id'])))
for t in rows('plm_proj_task', stage=s1['id']):
    act('plm_proj_task', t['id'], 'finish')
r = act('plm_proj_stage', s1['id'], 'pass_gate', {'note': '通过'})
p_ = get('project', pj)
ok('I5 评审通过 → 下一阶段进行中；进度 2/3、当前阶段 = 验证', get('plm_proj_stage', s1['id'])['status'] == 'passed' and p_['cur_stage'] == '验证'
   and abs((p_['progress'] or 0) - 66.67) < 0.01, (p_['progress'], p_['cur_stage'], r['msg']))
rq = new('plm_requirement', {'project': pj, 'product': P1, 'title': '孔径 10±0.02', 'priority': 'must'})
act('plm_requirement', rq, 'accept')
okk, _ = raises(lambda: act('plm_requirement', rq, 'implement'), 409)
ok('I6 没关联设计不能标“已实现”', okk)
put('plm_requirement', rq, {'design_char': dc})
act('plm_requirement', rq, 'implement')
okk, _ = raises(lambda: act('plm_requirement', rq, 'verify'), 400)
act('plm_requirement', rq, 'verify', {'ref': '试验报告 TR-01'})
ok('I7 验证要填验证记录；通过 → 已验证', okk and get('plm_requirement', rq)['status'] == 'verified' and get('plm_requirement', rq)['verify_ref'] == '试验报告 TR-01')

# ───────────────────────── J 状态检查 ─────────────────────────
section('J 状态检查')
okk, det = raises(lambda: act('plm_ebom', e1, 'release'), 409)
ok('J1 已作废的设计 BOM 不能再发布', okk, det)
okk, _ = raises(lambda: act('plm_requirement', rq, 'accept'), 409)
ok('J2 已验证的需求不能再接受', okk)

# ───────────────────────── K 接口 / 实体 / 演示数据 ─────────────────────────
section('K 接口 / 实体 / 演示数据')
for path in ('/api/plm/overview', f'/api/plm/ebom/compare?a={e1}&b={e2}', f'/api/plm/explode/{P1}', '/api/plm/compliance', '/api/plm/projects', '/api/plm/molds', '/api/plm/params'):
    rr = asgi('GET', path)
    ok(f'K1 接口 {path}', rr['status'] == 200 and rr['json'] is not None, str(rr['json'])[:100])
ex = asgi('GET', f'/api/plm/explode/{P1}')['json']['rows']
ok('K2 多层展开：原料累计用量 = 2 × 0.5 = 1', any(x['material'] == R1 and abs(x['qty'] - 1) < 1e-9 for x in ex), ex)
ok('K3 参数保存 / 未知键 400', asgi('PUT', '/api/plm/params', {'plm_cert_warn_days': '30'})['status'] == 200 and asgi('PUT', '/api/plm/params', {'x': 1})['status'] == 400)
for ent in ('plm_ebom', 'plm_design_char', 'plm_mold_trial', 'plm_comp_check', 'plm_variant', 'plm_requirement', 'plm_mold_cost'):
    x = rows(ent)[0]
    r = act(ent, x['id'], 'ai')
    ok(f'K4 AI 分析（规则版）{ent}', r.get('text'), r.get('text', '')[:60])
meta = {e['name']: e for e in asgi('GET', '/api/meta')['json']['entities']}
ok('K5 /api/meta：设计 BOM lifecycle、试模验收表单、项目新动作、工序加工艺分类', meta['plm_ebom']['lifecycle']['field'] == 'status' and 'accept' in meta['plm_mold_trial']['action_forms']
   and 'apply_tpl' in meta['project']['actions'] and any(f['name'] == 'proc_category' for f in meta['process']['fields']))
for ent, data in (('plm_special_char', {'code': 'X1', 'name': 'x'}), ('plm_proc_category', {'code': 'X1', 'name': 'x'}), ('plm_feature', {'code': 'X1', 'name': 'x'}),
                  ('plm_substance', {'code': 'X1', 'name': 'x'}), ('plm_regulation', {'code': 'X1', 'name': 'x'}), ('plm_cert', {'code': 'X1'}),
                  ('plm_stage_tpl', {'code': 'X1', 'name': 'x'}), ('plm_mold_request', {'product': P1}), ('plm_mold_cost', {}), ('plm_declaration', {'material': R1}),
                  ('plm_comp_check', {'product': P1}), ('plm_requirement', {'title': 'x'}), ('plm_cbom', {'product': C1}), ('plm_ebom', {'product': R1}),
                  ('plm_mat_version', {'material': R1, 'version': 'Z'}), ('plm_op_resource', {'process': proc, 'rtype': 'other'})):
    try:
        i = new(ent, data)
        rr = asgi('GET', f'/api/e/{ent}?size=5')
        crud.delete_(ent, i, ADMIN)
        ok(f'K6 增删改查 {ent}', rr['status'] == 200 and not get(ent, i))
    except HTTPException as ex_:
        ok(f'K6 增删改查 {ent}', False, ex_.detail)
ok('K7 演示数据：设计 BOM / 物料版本 / 特性 / 试模 / 变体 / 申报 / 合规校验 / 项目阶段 / 需求 / 认证', all(rows(e) for e in (
    'plm_ebom', 'plm_mat_version', 'plm_design_char', 'plm_mold_trial', 'plm_variant', 'plm_declaration', 'plm_comp_check', 'plm_proj_stage', 'plm_requirement', 'plm_cert')))
ok('K8 新实体数', len(ENTITIES_PLM) == 27, len(ENTITIES_PLM))
from smartmom.plm import jobs  # noqa: E402
jobs()
ok('K9 后台作业跑一遍不报错', True)

n_ok = sum(1 for _, x in results if x)
print(f'\n{n_ok}/{len(results)} passed')
sys.exit(0 if n_ok == len(results) else 1)
