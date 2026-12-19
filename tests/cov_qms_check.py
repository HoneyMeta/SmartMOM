"""质量体系（qms）回归测试（不需要启动服务、不需要大模型）：python tests/cov_qms_check.py

A 抽样查表（GB/T 2828.1 表 1 / 2-A / 2-B / 2-C 抽查常用格、箭头、全检）
B 宽严度转换（正常 → 加严 → 正常、转移得分 → 可放宽、放宽 → 正常、加严 5 批不接收 → 暂停 → 恢复）与跳检
C 来料检验接入：收货送检按方案定样本量 / Ac / Re，按 Ac/Re 判定，入库计入宽严档案；跳检放行
D 严重度规则（自动判定、强制 CAPA、批量条件、升级通知）；处理方式（报废记质量成本、让步需审批）
E 时限与通知规则（8D 分步时限、模拟命中、冲突检查）；让步会签路由 + 让步接收（会签链、客户批准、直判拒收、接收回写 NCR）
F 保修（判定、理赔记外部失败成本、供应商责任发 SCAR）；SCAR 回复 / 验证 / 关闭；CAPA 有效性验证；经验教训（回写 PFMEA、横向展开、发布知识库）
G 审核（检查表、完成审核自动建不符合项、供应商认可等级）、不符合项（整改 → 验证 → 关闭、转 CAPA / SCAR）、管理评审（输入汇总、决议、行动项）、LPA 月计划、日历
H 指标口径、质量目标、预警规则、质量成本归集与报表、供应商绩效（HN：没有来料数据不计分、数据不足）、客户记分卡、仪表板
I 检验业务组分派、检验计划（立即生成 / 工单下达事件）、测量触发（工单下达、每 N 件）、领检
J 4M 变更类型（转 ECR、实施加严）、NPI / PPAP 配置带进 APQP、过程能力、防错点检失效 → 安灯、应急演练、风险矩阵、记录控制
K 培训（申请 → 计划 → 记录回写资质 → 评价复训）、资质矩阵、录入位置（业务端录入 → QMS 只读）
L 二期：留样（到期 / 复审）、实验室（不合格报告建 NCR）、客户满意度
M 每个新实体的增删改查、权限、/api/meta（lifecycle / action_forms）、接口（TestClient）
"""
import os
import sys
import tempfile
from datetime import timedelta

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix='hm_qms_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ['MOM_DEMO'] = '1'
os.environ.setdefault('MOM_DEMO_LANG', 'zh')
os.environ.setdefault('MOM_LANG', 'zh')
URL = 'sqlite:///' + os.path.join(TMP, 'mes.db').replace('\\', '/')

import sqlalchemy as sa  # noqa: E402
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
app = build_app()
seed.run()
from smartmom.schema import BY_NAME, TABLES  # noqa: E402
from smartmom.qms_ext import audits, improve, insp, jobs, metrics, process, rules, sampling as S, training  # noqa: E402
from smartmom.schema_qms_ext import ENTITIES_QMS, ENTITIES_QMS2  # noqa: E402

ADMIN = auth.user_by_name('admin')
QC = auth.user_by_name('qc')
OP = auth.user_by_name('operator')


def get(ent, rid=None, **w):
    with db.engine.connect() as c:
        return db.get(c, ent, rid, **w)


def rows(ent, *cond, **w):
    with db.engine.connect() as c:
        return db.rows(c, ent, *cond, **w)


def ins(ent, row):
    with db.engine.begin() as c:
        return db.insert(c, ent, row, raw=True)


def upd(ent, rid, row):
    with db.engine.begin() as c:
        db.update(c, ent, rid, row, raw=True)


def create(ent, body, user=ADMIN):
    return crud.create(ent, body, user=user)['id']


def act(ent, rid, a, body=None, user=ADMIN):
    return crud.do_action(ent, rid, a, body or {}, user=user)


today = db.clock.now().date()
mats = {m['code']: m for m in rows('material')}
FG, RAW = mats['SGH-450'], mats['CM-PIG']
sups = {s['code']: s for s in rows('supplier')}
custs = {s['code']: s for s in rows('customer')}
S1, S5 = sups['S001'], sups['S005']

# ───────────────────────── A 抽样查表 ─────────────────────────
section('A 抽样查表')
ok('表 1：批量 1000 / II → J；50 / II → D；2000 / S-3 → E；100000 / III → P',
   (S.code_letter(1000), S.code_letter(50), S.code_letter(2000, 'S-3'), S.code_letter(100000, 'III')) == ('J', 'D', 'E', 'P'))
P = lambda lot, aql, sev='normal', lv='II': (lambda p: (p['letter'], p['n'], p['ac'], p['re']))(S.aql_plan(lot, aql, lv, sev))  # noqa: E731
ok('正常 J：AQL 1.0 → 80 2/3；2.5 → 80 5/6', P(1000, '1.0') == ('J', 80, 2, 3) and P(1000, '2.5') == ('J', 80, 5, 6), [P(1000, '1.0'), P(1000, '2.5')])
ok('正常 J：AQL 0.25 ↑ → H 50 0/1；AQL 0.40 ↓ → K 125 1/2', P(1000, '0.25') == ('H', 50, 0, 1) and P(1000, '0.40') == ('K', 125, 1, 2), [P(1000, '0.25'), P(1000, '0.40')])
ok('正常：K 1.0 → 125 3/4；L 1.0 → 200 5/6；G 4.0 → 32 3/4', (P(2000, '1.0'), P(5000, '1.0'), P(200, '4.0')) == (('K', 125, 3, 4), ('L', 200, 5, 6), ('G', 32, 3, 4)),
   [P(2000, '1.0'), P(5000, '1.0'), P(200, '4.0')])
ok('正常 E（n=13）AQL 1.0 → 0/1；A AQL 6.5 → 2 0/1', S.single_plan('E', '1.0')['ac'] == 0 and S.single_plan('E', '1.0')['n'] == 13 and S.single_plan('A', '6.5')['n'] == 2)
ok('加严 J：AQL 1.0 → 80 1/2；2.5 → 80 3/4；K 1.0 → 125 2/3',
   P(1000, '1.0', 'tightened') == ('J', 80, 1, 2) and P(1000, '2.5', 'tightened') == ('J', 80, 3, 4) and P(2000, '1.0', 'tightened') == ('K', 125, 2, 3),
   [P(1000, '1.0', 'tightened'), P(1000, '2.5', 'tightened'), P(2000, '1.0', 'tightened')])
ok('放宽 J：AQL 1.0 → 32 1/2', P(1000, '1.0', 'reduced')[1:] == (32, 1, 2), P(1000, '1.0', 'reduced'))
ok('Ac ≥ 30 只出现在字码 A–E（F 行 AQL 100 → ↑）', S._cell('normal', 5, S._aql_idx('100'))[1] == S.UP and S._cell('normal', 4, S._aql_idx('150'))[1] == (30, 31))
full = S.aql_plan(10, '0.65')
ok('样本量 ≥ 批量 → 100% 检验', full['full'] and full['n'] == 10, full)
ok('严一级 Ac：5 → 3，2 → 1', S.tighter_ac(5) == 3 and S.tighter_ac(2) == 1)
with db.engine.connect() as c:
    pf = S.plan_for(c, {'stype': 'percent', 'percent': 10, 'min_n': 5, 'max_n': 50}, 1000)
    pc0 = S.plan_for(c, {'stype': 'c0', 'aql': '1.0', 'level': 'II'}, 1000)
ok('百分比方案 10%（5–50）→ 50；零接收 → Ac 0', pf['n'] == 50 and pc0['ac'] == 0 and pc0['n'] == 80, (pf, pc0))

# ───────────────────────── B 宽严转换 / 跳检 ─────────────────────────
section('B 宽严转换 / 跳检')
plan10 = get('sampling_plan', code='SP-AQL10-II')
with db.engine.begin() as c:
    sw = S.switch_row(c, mats['CM-FESI']['id'], S1['id'], plan10['id'])
    swid = sw['id']
    S.record_lot(c, db.get(c, 'sampling_switch', swid), True, 0, 2)
    S.record_lot(c, db.get(c, 'sampling_switch', swid), False, 5, 2)
    r = S.record_lot(c, db.get(c, 'sampling_switch', swid), False, 4, 2)
ok('正常：5 批内 2 批不接收 → 加严', r['severity'] == 'tightened' and get('sampling_switch', swid)['severity'] == 'tightened', r)
with db.engine.begin() as c:
    for _ in range(4):
        S.record_lot(c, db.get(c, 'sampling_switch', swid), True, 0, 1)
    mid = db.get(c, 'sampling_switch', swid)['severity']
    r = S.record_lot(c, db.get(c, 'sampling_switch', swid), True, 0, 1)
ok('加严：连续 5 批接收 → 正常（第 4 批还在加严）', mid == 'tightened' and r['severity'] == 'normal', (mid, r))
with db.engine.begin() as c:
    for _ in range(10):
        S.record_lot(c, db.get(c, 'sampling_switch', swid), True, 0, 2)
    s2 = db.get(c, 'sampling_switch', swid)
ok('转移得分：Ac ≥ 2 每批 +3，10 批 = 30 → 可放宽（默认不自动转）', s2['score'] == 30 and s2['can_reduce'] and s2['severity'] == 'normal', (s2['score'], s2['can_reduce']))
act('sampling_switch', swid, 'to_reduced', {'reason': '质量负责人批准'})
ok('确认转放宽', get('sampling_switch', swid)['severity'] == 'reduced')
with db.engine.begin() as c:
    r = S.record_lot(c, db.get(c, 'sampling_switch', swid), False, 2, 1)
ok('放宽：一批不接收 → 正常', r['severity'] == 'normal', r)
with db.engine.begin() as c:
    S._switch(c, db.get(c, 'sampling_switch', swid), 'tightened', 'test', [])
    for _ in range(5):
        r = S.record_lot(c, db.get(c, 'sampling_switch', swid), False, 9, 1)
ok('加严累计 5 批不接收 → 暂停检验', r['severity'] == 'stopped', r)
act('sampling_switch', swid, 'resume')
ok('恢复检验 → 加严', get('sampling_switch', swid)['severity'] == 'tightened')
ok('放宽条件不满足时"转放宽"被拒（409）', raises(lambda: act('sampling_switch', swid, 'to_normal') and act('sampling_switch', swid, 'to_reduced'), 409)[0])
skid = ins('skip_rule', {'material': mats['CM-CARB']['id'], 'supplier': S1['id'], 'skip_every': 2, 'qualify_n': 3, 'status': 'active', 'ok_run': 0, 'lot_no': 0})
with db.engine.begin() as c:
    for _ in range(3):
        S.skip_result(c, mats['CM-CARB']['id'], S1['id'], True)
    q = db.get(c, 'skip_rule', skid)['skipping']
    dec = [bool(S.skip_decide(c, mats['CM-CARB']['id'], S1['id'])) for _ in range(4)]
    S.skip_result(c, mats['CM-CARB']['id'], S1['id'], False)
    after = db.get(c, 'skip_rule', skid)
ok('跳检：连续 3 批合格进入跳检，每 2 批检 1 批，不合格立即恢复', q and dec == [True, False, True, False] and not after['skipping'] and after['ok_run'] == 0, dec)

# ───────────────────────── C 来料检验接入 ─────────────────────────
section('C 来料检验接入')
tpl = rows('insp_template', itype='IQC')
tpl_id = tpl[0]['id'] if tpl else ins('insp_template', {'code': 'IQC-T', 'name': 'IQC', 'itype': 'IQC'})
upd('insp_template', tpl_id, {'sampling_plan': plan10['id'], 'material': None})
wh = rows('warehouse')[0]


def receipt(mat, qty, sup=S1):
    rid = ins('purchase_receipt', {'supplier': sup['id'], 'receive_date': today, 'warehouse': wh['id'], 'status': 'draft'})
    ins('receipt_line', {'purchase_receipt': rid, 'material': mat['id'], 'qty': qty, 'status': 'pending', 'price': 10})
    return rid


with db.engine.begin() as c:
    for x in db.rows(c, 'supplier_material', supplier=S1['id']):
        db.update(c, 'supplier_material', x['id'], {'iqc_exempt': False}, raw=True)
RC = receipt(mats['CM-STEEL'], 1000)
act('purchase_receipt', RC, 'post')
ln = rows('receipt_line', purchase_receipt=RC)[0]
rec = get('insp_record', ln['insp_record'])
ok('收货送检：按 AQL 1.0 / II 查表 → 样本 80、Ac 2 / Re 3、字码 J、宽严档常规', (rec['qty_sample'], rec['ac'], rec['re'], rec['sample_code'], rec['severity']) == (80, 2, 3, 'J', 'normal'),
   (rec['qty_sample'], rec['ac'], rec['re'], rec['sample_code'], rec['severity']))
ok('检验单自动分派给 IQC 组', rec['group'] == get('insp_group', code='G-IQC')['id'] and rec['inspector'] is not None, rec['inspector'])
act('insp_record', rec['id'], 'aql_judge', {'qty_ng': 3})
ok('按 Ac/Re 判定：不合格 3 > Ac 2 → 拒收', get('insp_record', rec['id'])['result'] == 'NG')
act('purchase_receipt', RC, 'settle')
sw = get('sampling_switch', material=mats['CM-STEEL']['id'], supplier=S1['id'])
ok('入库后计入宽严档案（近 5 批不合格 1）并标记已计入', sw and sw['ng_recent'] == 1 and get('insp_record', rec['id'])['switched'], sw and sw['ng_recent'])
skr = ins('skip_rule', {'material': mats['CM-RET']['id'] if 'CM-RET' in mats else mats['CM-CARB']['id'], 'supplier': S1['id'], 'skip_every': 3, 'qualify_n': 1, 'ok_run': 1,
                        'skipping': True, 'lot_no': 0, 'status': 'active'})
RC2 = receipt(mats['CM-RET'] if 'CM-RET' in mats else mats['CM-CARB'], 200)
res = act('purchase_receipt', RC2, 'post')
ok('跳检命中：检验单直接放行，全部跳检时自动入库', get('purchase_receipt', RC2)['status'] == 'done' and 'skipped' in res, res.get('msg'))

# ───────────────────────── D 严重度 / 处理方式 ─────────────────────────
section('D 严重度规则 / 处理方式')
dcs = {d['severity']: d for d in rows('defect_code')}
crit = dcs.get('critical') or ins('defect_code', {'code': 'D-CR', 'name': '安全缺陷', 'severity': 'critical'})
crit_id = crit['id'] if isinstance(crit, dict) else crit
n_cr = create('ncr', {'material': FG['id'], 'qty': 2, 'defect': crit_id, 'found_at': str(db.clock.now()), 'status': 'open', 'disposition': 'pending'})
n = get('ncr', n_cr)
ok('致命缺陷 → 判为 CR、强制 CAPA 自动建 8D', n['sev_rule'] == get('severity_rule', code='CR')['id'] and get('report_8d', ncr=n_cr) is not None)
minor = dcs.get('minor') or {'id': ins('defect_code', {'code': 'D-MI', 'name': '轻微划伤', 'severity': 'minor'})}
n_b = create('ncr', {'material': FG['id'], 'qty': 60, 'defect': minor['id'], 'found_at': str(db.clock.now()), 'status': 'open', 'disposition': 'pending'})
ok('数量 ≥ 50 → 批量不良（条件组优先于缺陷严重度）', get('ncr', n_b)['sev_rule'] == get('severity_rule', code='BATCH')['id'])
with db.engine.begin() as c:
    k = rules.scan_ncr(c)
ok('后台扫描：直接写库的不合格品也判定', k >= 0)
n_s = create('ncr', {'material': FG['id'], 'qty': 3, 'found_at': str(db.clock.now()), 'status': 'open', 'disposition': 'pending'})
act('ncr', n_s, 'scrap', {'remark': '判废'})
qe = rows('copq_entry', ref=get('ncr', n_s)['code'])
with db.engine.connect() as c:
    unit = metrics._price(c, FG['id'])          # 单价口径：移动平均成本（有存货成本时）否则物料单价
ok('报废 → 按处理方式记内部失败成本（数量 × 单价）', qe and qe[0]['category'] == 'internal' and abs(qe[0]['amount'] - round(3 * unit, 2)) < 0.01, qe and (qe[0]['amount'], unit))
n_c = create('ncr', {'material': FG['id'], 'qty': 5, 'found_at': str(db.clock.now()), 'status': 'open', 'disposition': 'pending'})
r = act('ncr', n_c, 'concession', {'remark': '孔位偏 0.05'})
ok('让步接收需要审批 → 自动建让步申请，NCR 不关闭', get('ncr', n_c)['status'] != 'closed' and get('concession_req', ncr=n_c) is not None, r.get('msg'))

# ───────────────────────── E 时限 / 让步 ─────────────────────────
section('E 时限与通知 / 让步会签')
cm = ins('complaint', {'code': 'KS-T1', 'customer': custs['C001']['short_name'], 'severity': 'major', 'qty': 3, 'status': 'open', 'received_at': db.clock.now()})
r8 = create('report_8d', {'title': '客诉 8D', 'complaint': cm})
x = get('report_8d', r8)
ok('客诉（严重）8D → 命中 TR-CUST-MAJ，D3 +1 天 / D4 +7 / D8 +60', x['timing_rule'] == get('qms_timing_rule', code='TR-CUST-MAJ')['id'] and x['d4_due'] == today + timedelta(days=7)
   and x['d8_due'] == today + timedelta(days=60) and x['due'] == x['d8_due'], (x['d3_due'], x['d4_due'], x['d8_due']))
ok('8D 阶段 = 第一个没填的 D', x['stage'] == 'd1')
with db.engine.connect() as c:
    sim = rules.simulate(c, 'timing', {'event': 'complaint', 'severity': 'minor', 'customer_grade': 'strategic'})
    sim2 = rules.simulate(c, 'concession', {'char_class': 'safety', 'content': 'dimension'})
ok('模拟命中：战略客户投诉 → TR-STRAT（优先级最高）', sim['hit']['code'] == 'TR-STRAT' and len(sim['hits']) >= 2, [h['code'] for h in sim['hits']])
ok('模拟命中：安全特性让步 → CR-SAFE，会签链 4 步 + 客户书面批准', sim2['hit']['code'] == 'CR-SAFE' and len(sim2['chain']) == 4 and sim2['customer'] == 'approve', sim2)
ins('qms_timing_rule', {'code': 'TR-X1', 'name': 'x1', 'event': 'audit', 'conditions': [{'f': 'severity', 'op': '=', 'v': 'major'}], 'priority': 10, 'status': 'active'})
with db.engine.connect() as c:
    cf = rules.check_conflicts(c, 'timing')
ok('冲突检查：同事件同优先级、条件可能同时命中', any({x['a'], x['b']} == {'TR-AUDIT', 'TR-X1'} for x in cf), cf)
cr = create('concession_req', {'material': FG['id'], 'qty': 10, 'deviation': '硬度偏低 5 HBW', 'char_class': 'safety', 'content': 'material'})
act('concession_req', cr, 'submit')
c1 = get('concession_req', cr)
ok('提交：命中 CR-SAFE，有序会签链 开发 → 制造 → 品保 → 厂长，待客户批准', c1['status'] == 'pending' and [s['role'] for s in c1['chain']] == ['dev', 'mfg', 'qa', 'manager']
   and c1['cust_approval'] == 'pending', c1['chain'])
ok('不是当前卡点的角色不能代签（403）', raises(lambda: act('concession_req', cr, 'sign', {}, user=QC), 403)[0])
for _ in range(4):
    act('concession_req', cr, 'sign', {'note': 'ok'})
ok('会签完成 → 审批中（等客户）', get('concession_req', cr)['status'] == 'approving')
act('concession_req', cr, 'customer_ok')
act('concession_req', cr, 'receive')
ok('客户批准 → 接收', get('concession_req', cr)['status'] == 'accepted' and get('concession_req', cr)['verdict'] == 'accept')
crc = get('concession_req', ncr=n_c)
act('concession_req', crc['id'], 'submit')
while get('concession_req', crc['id'])['status'] in ('pending', 'signing'):
    act('concession_req', crc['id'], 'sign')
if get('concession_req', crc['id'])['status'] == 'approving':
    act('concession_req', crc['id'], 'customer_ok')
act('concession_req', crc['id'], 'receive')
nn = get('ncr', n_c)
ok('接收后 NCR 按让步接收关闭', nn['status'] == 'closed' and nn['disposition'] == 'concession' and nn['concession'] == crc['id'])
cr3 = create('concession_req', {'material': FG['id'], 'qty': 1, 'deviation': '裂纹', 'severity': 'critical'})
act('concession_req', cr3, 'submit')
ok('致命 → 直判拒收，不进入会签', get('concession_req', cr3)['status'] == 'rejected')
act('concession_req', cr3, 'ai_draft') if get('concession_req', cr3)['status'] == 'draft' else None
cr4 = create('concession_req', {'material': FG['id'], 'qty': 1, 'deviation': '外观色差'})
act('concession_req', cr4, 'ai_draft')
ok('AI 起草申请说明（规则版）', '偏离情况' in (get('concession_req', cr4)['reason'] or '') and get('concession_req', cr4)['ai_generated'])

# ───────────────────────── F 保修 / SCAR / CAPA / 经验教训 ─────────────────────────
section('F 保修 / SCAR / CAPA / 经验教训')
wc = create('warranty_claim', {'customer': custs['C001']['id'], 'material': FG['id'], 'failure_mode': '密封面泄漏', 'claim_amount': 5000, 'analysis_cost': 300, 'supplier': S1['id']})
act('warranty_claim', wc, 'ai_draft')
act('warranty_claim', wc, 'decide', {'conclusion': 'true', 'cause': 'supplier', 'liability': 'supplier', 'accepted_amount': 4000})
r = act('warranty_claim', wc, 'settle')
qe = rows('copq_entry', ref=get('warranty_claim', wc)['code'])
ok('保修理赔 → 外部失败成本 = 理赔 + 分析费', qe and qe[0]['category'] == 'external' and qe[0]['amount'] == 4300, qe and qe[0]['amount'])
scar = [s for s in rows('scar', source_type='warranty')]
ok('供应商责任 → 自动发 SCAR 追偿', scar and scar[-1]['supplier'] == S1['name'], r.get('msg'))
wc2 = create('warranty_claim', {'customer': custs['C001']['id'], 'material': FG['id'], 'failure_mode': '异响'})
act('warranty_claim', wc2, 'decide', {'conclusion': 'ntf'})
ok('NTF → 无责、理赔 0', get('warranty_claim', wc2)['liability'] == 'none' and get('warranty_claim', wc2)['accepted_amount'] == 0)
sid = scar[-1]['id']
ok('SCAR 没回复不能验证（409）', raises(lambda: act('scar', sid, 'verify_ok'), 409)[0])
act('scar', sid, 'respond', {'response': 'D4 根因 / D5 措施'})
act('scar', sid, 'verify_ok')
act('scar', sid, 'close')
ok('SCAR：回复 → 验证 → 关闭归档', get('scar', sid)['status'] == 'closed' and get('scar', sid)['closed_at'] is not None)
act('report_8d', r8, 'verify', {'result': 'ineffective', 'note': '复发'})
ok('CAPA 有效性验证：无效 → 记录并通知', get('report_8d', r8)['effect'] == 'ineffective')
pf = ins('pfmea', {'code': 'PF-T1', 'title': '壳体 PFMEA', 'product': FG['id'], 'status': 'draft'})
ins('pfmea_row', {'pfmea': pf, 'seq': 10, 'failure_mode': '尺寸超差', 'severity': 6, 'occurrence': 3, 'detection': 3})
upd('report_8d', r8, {'d2': '壳体密封面气孔导致泄漏。客户线上发现 3 件', 'd4': '浇注温度偏低', 'd5': '提高浇注温度下限', 'd7': '更新 PFMEA'})
ll = create('lesson_learned', {'failure_mode': '临时', 'report_8d': r8, 'family': '壳体', 'pfmea': pf})
act('lesson_learned', ll, 'extract')
L = get('lesson_learned', ll)
ok('从 8D 提炼：失效模式 = D2 第一句，根因 = D4', L['failure_mode'] == '壳体密封面气孔导致泄漏' and L['root_cause'] == '浇注温度偏低', L['failure_mode'])
act('lesson_learned', ll, 'writeback')
L = get('lesson_learned', ll)
ok('回写 PFMEA：新增条目、PFMEA 统计更新', L['fmea_status'] == 'done' and L['pfmea_row'] and get('pfmea', pf)['n_modes'] == 2, get('pfmea', pf)['n_modes'])
act('lesson_learned', ll, 'deploy')
dp = rows('lesson_deploy', lesson=ll)
ok('横向展开：生成同族产品 / 产线任务', len(dp) >= 1 and get('lesson_learned', ll)['deploy_status'] == 'doing', [d['target'] for d in dp])
for d in dp:
    act('lesson_deploy', d['id'], 'done', {'evidence': '已落实'})
act('lesson_learned', ll, 'publish')
ok('全部落实 → 横向展开完成；发布进知识库', get('lesson_learned', ll)['deploy_status'] == 'done' and get('lesson_learned', ll)['kb_doc'] and get('lesson_learned', ll)['status'] == 'published')

# ───────────────────────── G 审核 / 管理评审 ─────────────────────────
section('G 审核 / 不符合项 / 管理评审')
au = create('qms_audit', {'atype': 'supplier_admission', 'standard': 'VDA 6.3', 'supplier': S5['id'], 'lead': '审核员甲', 'plan_date': str(today)})
ok('供应商审核 → 类别 = 供应商审核', get('qms_audit', au)['kind'] == 'supplier')
act('qms_audit', au, 'gen_checklist')
cl = get('qms_audit', au)['checklist']
ok('生成检查表（VDA 6.3 条款）', len(cl) >= 10 and cl[0]['clause'].startswith('P'), len(cl))
act('qms_audit', au, 'notify')
act('qms_audit', au, 'start')
for i, x in enumerate(cl):
    x['ok'] = i not in (1, 2)
    if i == 1:
        x['severity'], x['note'] = 'major', '光谱仪未校准'
upd('qms_audit', au, {'checklist': cl})
r = act('qms_audit', au, 'finish')
A = get('qms_audit', au)
fds = rows('audit_finding', audit=au)
ok('完成审核：不符合的检查项自动建不符合项，得分、整改中', len(fds) == 2 and A['status'] == 'rectifying' and A['score'] is not None and A['findings_text'].startswith('1'), r.get('msg'))
ok('准入审核有重大发现 → 供应商认可等级不是正式认可，审核到期 +1 年', get('supplier', S5['id'])['approval'] in ('conditional', 'disqualified') and get('supplier', S5['id'])['audit_due'] is not None)
ok('还有未关闭的不符合项不能关闭审核（409）', raises(lambda: act('qms_audit', au, 'close'), 409)[0])
f0, f1 = fds
act('audit_finding', f0['id'], 'to_scar')
act('audit_finding', f1['id'], 'to_capa')
ok('不符合项转 SCAR / CAPA', get('audit_finding', f0['id'])['scar'] and get('audit_finding', f1['id'])['report_8d'])
for f in fds:
    act('audit_finding', f['id'], 'submit_fix', {'correction': '已校准并建立校准计划', 'cause': '计划遗漏'})
    act('audit_finding', f['id'], 'verify_ok', {'note': '现场确认'})
act('qms_audit', au, 'approve')
ok('不符合项全部关闭 + 管理代表批准 → 审核关闭', get('qms_audit', au)['status'] == 'closed' and get('qms_audit', au)['rect'] == 'closed')
mr = create('mgmt_review', {'title': '年度管理评审（测试）', 'rtype': 'annual'})
act('mgmt_review', mr, 'collect')
M = get('mgmt_review', mr)
ok('汇总评审输入（ISO 9001 9.3.2）≥ 10 类', len(M['inputs']) >= 10 and M['status'] == 'ready', M['inputs_text'])
act('mgmt_review', mr, 'ai_draft')
acts = rows('mgmt_review_action', review=mr)
ok('起草决议和行动项（规则版）', len(acts) >= 1 and (get('mgmt_review', mr)['outputs'] or '').strip(), len(acts))
act('mgmt_review', mr, 'finish')
ok('完成评审 → 跟踪中', get('mgmt_review', mr)['status'] == 'tracking')
ok('还有行动项没完成不能归档（409）', raises(lambda: act('mgmt_review', mr, 'archive'), 409)[0])
for a in acts:
    act('mgmt_review_action', a['id'], 'done', {'result': 'ok'})
act('mgmt_review', mr, 'archive')
ok('行动项全部完成 → 归档', get('mgmt_review', mr)['status'] == 'archived')
with db.engine.begin() as c:
    lp = audits.lpa_plan(c, today.strftime('%Y-%m'))
    ev = audits.calendar_events(c, today.strftime('%Y-%m'))
ok('LPA 月计划：按产线 × 层级排（1 层每周 / 2 层两周 / 3 层每月）', lp['created'] > 0 and lp['lines'] > 0, lp)
ok('审核日历：LPA、审核、演练等事件', any(e['kind'] == 'lpa' for e in ev) and any(e['kind'] == 'audit' for e in ev), len(ev))
la = rows('lpa_audit', status='plan')[0]
upd('lpa_audit', la['id'], {'items': [{'q': 'a', 'ok': True}, {'q': 'b', 'ok': False}, {'q': 'c', 'ok': True}, {'q': 'd', 'ok': True}]})
act('lpa_audit', la['id'], 'finish')
ok('LPA 完成审核 → 得分 %', get('lpa_audit', la['id'])['score'] == 75.0, get('lpa_audit', la['id'])['score'])

# ───────────────────────── H 指标 / 目标 / 成本 / 绩效 / 记分卡 ─────────────────────────
section('H 指标 / 目标 / 成本 / 绩效 / 记分卡 / 仪表板')
from smartmom.schema_qms_ext import CALCS  # noqa: E402
with db.engine.connect() as c:
    vals = {k: metrics.calc(c, k, 90) for k in CALCS}
ok(f'{len(CALCS)} 个内置口径都能算', all('value' in v for v in vals.values()), {k: v['value'] for k, v in vals.items()})
ok('来料批合格率：分子 / 分母来自检验单', vals['iqc_pass']['den'] >= 1, vals['iqc_pass'])
o = get('quality_objective', code='OBJ-01')
act('quality_objective', o['id'], 'compute')
o = get('quality_objective', code='OBJ-01')
ok('质量目标：当前值、达成率、状态', o['status'] in ('met', 'watch', 'missed') and o['attain'] is not None, (o['current'], o['attain'], o['status']))
al = create('qms_alert_rule', {'code': 'AL-T', 'name': '测试预警', 'metric': 'ncr_count', 'op': 'ge', 'threshold': 1, 'days': 30, 'notify': 'qc', 'escalate_h': 0})
act('qms_alert_rule', al, 'evaluate')
A1 = get('qms_alert_rule', al)
act('qms_alert_rule', al, 'evaluate')
ok('预警规则：超限 → 预警中 + 通知；超过升级时限 → 已升级', A1['state'] == 'alert' and get('qms_alert_rule', al)['state'] == 'escalated'
   and rows('notice', TABLES['notice'].c.title.like('%测试预警%')), get('qms_alert_rule', al)['state'])
with db.engine.begin() as c:
    col = metrics.collect(c, today.strftime('%Y-%m'))
    rep = metrics.copq_report(c, today.year)
ok('质量成本：自动归集 + 报表（四类、季度、本年累计、占比）', [x['category'] for x in rep['categories']] == ['prevention', 'appraisal', 'internal', 'external'] and rep['total'] > 0,
   (col, rep['total']))
with db.engine.begin() as c:
    pr = metrics.compute_perf(c, today.strftime('%Y-%m'))
s1p = next((x for x in pr if x['supplier'] == S1['id']), None)
ok('供应商绩效：来料合格率、PPM、交付、SCAR、总分、等级', s1p and s1p['pass_rate'] is not None and s1p['grade'] in 'ABCD' and get('supplier', S1['id'])['grade'] == s1p['grade'],
   s1p and {k: s1p[k] for k in ('pass_rate', 'ppm', 'otd', 'total', 'grade')})
r = act('supplier', S1['id'], 'quality_refresh')
ok('供应商"刷新质量数据"', 'PPM' in r['msg'], r['msg'])
# 缺数据不给满分（修复前：只有 SCAR、没有来料时，来料合格率 / PPM / 交付按满分算，总分 100、等级 A）
SND = ins('supplier', {'code': 'T-QND', 'name': '测试无来料供应商', 'active': True})
ins('scar', {'code': 'SCAR-TND1', 'supplier': '测试无来料供应商', 'problem': '包装破损', 'issued': today, 'due': today + timedelta(days=5),
             'responded_at': db.clock.now(), 'status': 'closed'})
with db.engine.connect() as c:
    sc_nd = metrics.supplier_score(c, SND, today - timedelta(days=30), today + timedelta(days=1))
pts = (sc_nd['detail'] or {}).get('parts') or []
ok('HN1 只有 SCAR、没有来料：来料合格率 / PPM / 交付不计分（写明无数据），总分 / 等级为空（数据不足），SCAR 两项照算',
   sc_nd['total'] is None and sc_nd['grade'] is None and [p['s'] for p in pts[:3]] == [None, None, None] and all(p.get('note') for p in pts[:3])
   and pts[3]['s'] is not None and pts[4]['s'] is not None, (sc_nd['total'], sc_nd['grade'], pts))
r = act('supplier', SND, 'quality_refresh')
ok('HN2 刷新质量数据：提示“数据不足”，供应商质量绩效分 / 等级为空（不参与排名）', '数据不足' in r['msg'] and get('supplier', SND)['q_score'] is None
   and get('supplier', SND)['grade'] is None, (r['msg'], get('supplier', SND)['q_score']))
pnd = create('supplier_perf', {'period': today.strftime('%Y-%m'), 'supplier': SND})
pv = get('supplier_perf', pnd)
ok('HN3 供应商绩效（质量口径）按期计算：总分 / 等级为空，计算明细写明数据不足', pv['total'] is None and pv['grade'] is None and '数据不足' in str(pv['detail']),
   (pv['total'], pv['grade'], pv['detail']))
tp = get('scorecard_template', code='SC-C001')
ok('记分卡模板权重校验通过', 'msg' in act('scorecard_template', tp['id'], 'check'))
bad = create('scorecard_template', {'code': 'SC-BAD', 'metrics': [{'metric': 'CUST_PPM', 'weight': 60}, {'metric': 'NOPE', 'weight': 30}], 'grades': [{'grade': 'A', 'min': 90}]})
ok('权重合计不等于 100 / 指标库没有 → 校验报错（409）', raises(lambda: act('scorecard_template', bad, 'check'), 409)[0])
cs = create('customer_score', {'customer': custs['C001']['id'], 'period': today.strftime('%Y-%m'), 'template': tp['id']})
act('customer_score', cs, 'fill')
lns = rows('customer_score_line', score=cs)
for x in lns:
    if x['value'] is None:
        upd('customer_score_line', x['id'], {'value': 95})
act('customer_score', cs, 'compute')
CS = get('customer_score', cs)
ok('客户评分：按模板取数 → 加权总分 / 等级 / 完整度', CS['status'] == 'done' and CS['total'] is not None and CS['grade'] in ('A', 'B', 'C') and CS['complete'] == 100.0,
   (CS['total'], CS['grade'], CS['n_miss']))
with db.engine.connect() as c:
    dash = metrics.dashboard(c, ADMIN)
ok('仪表板：KPI、计数、待办', len(dash['kpis']) == 6 and 'ncr_open' in dash['counts'] and isinstance(dash['todos'], list), dash['counts'])

# ───────────────────────── I 检验计划 / 业务组 / 测量触发 ─────────────────────────
section('I 检验计划 / 业务组 / 测量触发 / 领检')
pl = get('insp_plan', code='PLN-001')
r = act('insp_plan', pl['id'], 'run_now')
ir = get('insp_record', r['id'])
ok('检验计划立即生成任务：来源计划、SLA、按 IPQC 组轮流派单', ir['plan'] == pl['id'] and ir['sla_due'] and ir['inspector'] is not None and ir['task'] == 'todo')
wo = rows('work_order', status='draft')
wo_id = wo[0]['id'] if wo else ins('work_order', {'code': 'WO-T1', 'product': FG['id'], 'qty': 10, 'status': 'draft'})
n0 = len(rows('insp_record'))
crud.do_action('work_order', wo_id, 'release', {}, user=ADMIN)
new = [x for x in rows('insp_record') if x['id'] > 0][n0:]
ok('工单下达 → 测量触发 MT-001 建巡检任务 + 事件型检验计划 PLN-002', any(x.get('trigger') == get('measure_trigger', code='MT-001')['id'] for x in new)
   and any(x.get('plan') == get('insp_plan', code='PLN-002')['id'] for x in new) and get('measure_trigger', code='MT-001')['today'] >= 1, len(new))
mt2 = get('measure_trigger', code='MT-002')
with db.engine.begin() as c:
    insp.scan_events(c)          # 建立计数基线
    for _ in range(3):
        db.insert(c, 'report', {'work_order': wo_id, 'qty_good': 90, 'qty_ng': 0, 'source': 'auto', 'start': db.clock.now(), 'end': db.clock.now()}, raw=True)
    out = insp.scan_events(c)
ok('每 200 件：累计 270 件 → 触发 1 次', out['every_n'] == 1 and get('measure_trigger', mt2['id'])['total'] == 1, out)
ok('触发日志与成功率', rows('measure_trigger_log', rule=mt2['id']) and get('measure_trigger', mt2['id'])['success'] == 100.0)
mt3 = get('measure_trigger', code='MT-003')
with db.engine.begin() as c:
    insp.fire(c, 'repair_done', 'WX-T', equipment=None, only=db.get(c, 'measure_trigger', mt3['id']))
ok('维修完成 → 发起首检（取在制工单）', rows('first_article', TABLES['first_article'].c.requested_by.like('%MT-003%')))
ok('模拟触发不生成单据', 'msg' in act('measure_trigger', mt3['id'], 'test'))
emp = rows('employee')[0]
upd('sys_user', QC['id'], {'employee': emp['id']})
QC2 = auth.user_by_name('qc')
r = act('insp_record', ir['id'], 'claim', user=QC2)
ok('领检：检验员 = 自己，任务状态 = 已领检', get('insp_record', ir['id'])['inspector'] == emp['id'] and get('insp_record', ir['id'])['task'] == 'claimed')
g = get('insp_group', code='G-IQC')
ok('业务组成员数 / 待办数', g['n_members'] >= 1 and all(m['load'] is not None for m in rows('insp_group_member', group=g['id'])))

# ───────────────────────── J 4M / NPI / 能力 / 防错 / 应急 / 风险 / 记录 ─────────────────────────
section('J 4M / NPI·PPAP / 过程能力 / 防错 / 应急 / 风险 / 记录控制')
ct = get('change_type_4m', code='4M-04')
c4 = create('change_4m', {'title': '生铁换供应商', 'ctype': ct['id'], 'product': RAW['id']})
C4 = get('change_4m', c4)
ok('4M 选子类 → 带出首件 / 加严 / 追溯 / 客户通知', C4['fai_required'] and C4['tighten'] and C4['trace_mark'] and C4['customer_notify'] and C4['category'] == 'material')
act('change_4m', c4, 'submit')
ok('转 ECR：提交即建 ECN', get('change_4m', c4)['ecn'] and get('ecn', get('change_4m', c4)['ecn'])['change_4m'] == c4)
with db.engine.begin() as c:
    S.switch_row(c, RAW['id'], S5['id'], plan10['id'])
act('change_4m', c4, 'approve')
r = act('change_4m', c4, 'implement')
ok('实施 → 该物料的抽样转加严', all(x['severity'] == 'tightened' for x in rows('sampling_switch', material=RAW['id'])), r.get('msg'))
cfg = get('ppap_level_cfg', level='3')
ok('PPAP 等级配置：预置五个等级和要素要求', len(rows('ppap_level_cfg')) == 5 and cfg['reqs'].get('E05'), cfg['reqs'])
rid = ins('insp_record', {'itype': 'IPQC', 'result': 'OK', 'time': db.clock.now()})
import random  # noqa: E402
random.seed(7)
with db.engine.begin() as c:
    for _ in range(50):
        c.execute(TABLES['insp_value'].insert().values(record=rid, char='T_DIA', value=round(random.gauss(10.0, 0.01), 4), ok=True, created_at=db.clock.now()))
st = create('capability_study', {'char': 'T_DIA', 'lsl': 9.95, 'usl': 10.05, 'stype': 'ongoing', 'sub': 5})
act('capability_study', st, 'calc')
ST = get('capability_study', st)
ok('过程能力：50 个值 → Cp / Cpk / Pp / Ppk，结论', ST['n'] == 50 and ST['cpk'] and ST['cpk'] > 1.0 and ST['conclusion'] in ('sufficient', 'acceptable'), (ST['cp'], ST['cpk'], ST['ppk'], ST['conclusion']))
act('capability_study', st, 'submit')
act('capability_study', st, 'approve')
ok('提交 → 批准', get('capability_study', st)['status'] == 'approved')
pk = get('poka_yoke', code='PY-001')
n_and = len(rows('andon'))
act('poka_yoke', pk['id'], 'check', {'result': 'ng', 'note': '定位销磨损'})
ok('防错点检失效 → 状态失效 + 安灯 + 点检记录', get('poka_yoke', pk['id'])['status'] == 'failed' and len(rows('andon')) == n_and + 1 and rows('poka_check', device=pk['id']))
procs = rows('process')
upd('poka_yoke', pk['id'], {'process': procs[0]['id']})
with db.engine.connect() as c:
    blocked = raises(lambda: process.poka_gate(c, {}, {'process': procs[0]['id']}, {}), 409)[0]
ok('防错联锁：失效装置所在工序不能报工（409）', blocked)
act('poka_yoke', pk['id'], 'restore')
act('poka_yoke', pk['id'], 'check', {'result': 'ok'})
ok('修复 → 点检有效 → 下次点检时间', get('poka_yoke', pk['id'])['status'] == 'active' and get('poka_yoke', pk['id'])['next_check'] > db.clock.now())
cp = get('contingency_plan', code='CP-002')
create('contingency_drill', {'plan': cp['id'], 'date': str(today), 'result': 'partial', 'findings': '第二供方报价慢'})
CP = get('contingency_plan', cp['id'])
ok('演练记录 → 最近演练 / 结论 / 下次演练（+12 月）', CP['last_drill'] == today and CP['last_result'] == 'partial' and CP['next_drill'].year == today.year + 1)
rk = create('risk_item', {'title': '关键模具无备份', 'category': 'equipment', 'likelihood': 4, 'impact': 4})
ok('风险：可能性 × 影响 = 16 → 高', get('risk_item', rk)['score'] == 16 and get('risk_item', rk)['level'] == 'high')
ok('风险值超出 1–5 被拒（400）', raises(lambda: create('risk_item', {'title': 'x', 'likelihood': 9, 'impact': 1}), 400)[0])
with db.engine.connect() as c:
    mx = process.risk_matrix(c)
ok('风险矩阵 5×5', len(mx['levels']) == 25 and '4-4' in mx['cells'])
act('risk_item', rk, 'ai_draft')
ok('AI 起草风险措施（规则版）', (get('risk_item', rk)['mitigation'] or '').strip() != '')
rc = get('record_class', code='RC-INSP')
upd('record_class', rc['id'], {'years': 0})
act('record_class', rc['id'], 'scan')
ok('记录控制：扫描到期记录数', get('record_class', rc['id'])['due_n'] > 0)

# ───────────────────────── K 培训 / 资质 / 录入位置 ─────────────────────────
section('K 培训 / 资质矩阵 / 录入位置')
e1 = rows('employee')[1]
rq = create('training_request', {'reason': 'SPC 能力不足', 'need': 'skill_gap', 'employee': e1['id'], 'process': rows('process')[0]['id']})
act('training_request', rq, 'submit')
act('training_request', rq, 'approve')
r = act('training_request', rq, 'to_plan')
tp = r['id']
recs = rows('training_record', plan=tp)
ok('申请 → 确认 → 批准 → 转培训计划（带学员）', get('training_request', rq)['status'] == 'planned' and len(recs) == 1)
act('training_plan', tp, 'start')
upd('training_record', recs[0]['id'], {'signed': True, 'score': 50})
ok('成绩不达标不能回写（409）', raises(lambda: act('training_record', recs[0]['id'], 'writeback'), 409)[0])
upd('training_record', recs[0]['id'], {'score': 88, 'cert_no': 'C-1'})
act('training_record', recs[0]['id'], 'writeback')
sk = rows('skill', employee=e1['id'], process=get('training_plan', tp)['process'])
ok('能力回写：人员技能 + 有效期（复训周期）', sk and sk[0]['valid_until'] is not None and get('training_record', recs[0]['id'])['written'])
act('training_plan', tp, 'finish')
ev = create('training_eval', {'record': recs[0]['id'], 'theory': 80, 'practice': 55, 'sop': 'observe', 'allow': 'no'})
act('training_eval', ev, 'close')
ok('评价不准许上岗 → 自动建复训申请', get('training_eval', ev)['retrain_req'] and get('training_eval', ev)['status'] == 'closed')
with db.engine.connect() as c:
    mx = training.matrix(c)
ok('岗位资质矩阵：每个员工一行，证书状态 / 过期预警 / 上岗授权', mx['n'] == len(rows('employee')) and any(r['cert'] for r in mx['rows']) and any(r['iqc_oqc'] for r in mx['rows']),
   (mx['expiring'], mx['expired']))
ep = get('qms_entry_point', code='EP-NCR')
act('qms_entry_point', ep['id'], 'toggle')
rules._EP['at'] = 0
ok('录入位置改为业务端 → QMS 里新增被拦（409）', raises(lambda: create('ncr', {'qty': 1}, user=QC), 409)[0])
from smartmom.schema import spec_json  # noqa: E402
spec = {e['name']: e for e in spec_json()}
ok('/api/meta：业务端录入的对象标为只读', spec['ncr'].get('internal') and spec['ncr'].get('entry_biz'))
act('qms_entry_point', ep['id'], 'toggle')
rules._EP['at'] = 0
ok('切回 QMS 录入 → 可以新增', create('ncr', {'qty': 1}, user=QC) > 0)

# ───────────────────────── L 二期 ─────────────────────────
section('L 二期：留样 / 实验室 / 满意度')
stt = get('sample_type', code='ST-LIM')
smp = create('retained_sample', {'name': '限度样 T', 'stype': stt['id'], 'start_date': str(today - timedelta(days=200))})
SM = get('retained_sample', smp)
ok('留样：保存 3 年 → 到期日；6 个月复审 → 已到复审', SM['expiry'].year == (today - timedelta(days=200)).year + 3 and SM['status'] == 'review_due' and SM['review_left'] <= 0,
   (SM['expiry'], SM['next_review'], SM['status']))
act('retained_sample', smp, 'review', {'result': 'ok'})
ok('复审 → 下次复审 +6 个月', get('retained_sample', smp)['status'] == 'stored' and get('retained_sample', smp)['next_review'] > today)
lt = create('lab_test', {'sample': '试块', 'items': '硬度', 'material': FG['id']})
act('lab_test', lt, 'receive')
act('lab_test', lt, 'report_ng', {'data': '硬度 150 HBW'})
ok('实验室报告不合格 → 自动建不合格品', get('lab_test', lt)['conclusion'] == 'NG' and get('lab_test', lt)['ncr'])
lq = create('lab_qual', {'code': 'Q-T', 'qtype': 'cnas', 'expiry': str(today + timedelta(days=10))})
ok('实验室资质到期状态', get('lab_qual', lq)['status'] == 'expiring')
sv = create('satisfaction_survey', {'customer': custs['C002']['id'], 'period': str(today.year)})
act('satisfaction_survey', sv, 'record', {'quality': 80, 'delivery': 90, 'service': 70})
ok('满意度：综合 = 40% 质量 + 30% 交付 + 30% 服务', get('satisfaction_survey', sv)['overall'] == 80.0 and get('satisfaction_survey', sv)['status'] == 'returned')
act('satisfaction_survey', sv, 'analyze')
ok('分析摘要（规则版）', (get('satisfaction_survey', sv)['summary'] or '').startswith('综合'))
from smartmom.qms_ext import phase2  # noqa: E402
with db.engine.begin() as c:
    n_s = phase2.launch_surveys(c, 'TEST-P')
ok('发起调研：每个客户一份', n_s == len([x for x in rows('customer') if x.get('active') is not False]))

# ───────────────────────── M 增删改查 / 权限 / 接口 ─────────────────────────
section('M 每个新实体增删改查 / 权限 / meta / 接口')
REQ_VAL = {'str': 'T-{}', 'text': 'x', 'int': 1, 'float': 1.0, 'date': str(today), 'datetime': str(db.clock.now()), 'bool': True, 'json': None}
OVR = {'measure_trigger': {'event': 'wo_release', 'action': 'notify'}, 'qms_entry_point': {'entity': 'andon'}, 'ppap_level_cfg': {'level': '2'},
       'insp_plan': {'template': tpl_id}, 'quality_objective': {'metric': get('quality_metric', code='FPY')['id']}, 'customer_score': {'template': tp and get('scorecard_template', code='SC-C001')['id']},
       'qms_alert_rule': {'metric': 'ncr_count'}, 'supplier_perf': {'period': '2020-01'}, 'scorecard_template': {}, 'sampling_plan': {'stype': 'full'}}
bad_crud = []
for e in ENTITIES_QMS + ENTITIES_QMS2:
    if e.internal:
        continue
    body = {}
    for f in e.fields:
        if f.name in OVR.get(e.name, {}):
            continue
        if f.req and not f.auto:
            if f.t == 'ref':
                rr = rows(f.ref)
                body[f.name] = rr[0]['id'] if rr else None
            elif f.t == 'enum':
                body[f.name] = list(f.enum)[0]
            else:
                v = REQ_VAL.get(f.t, 'x')
                body[f.name] = v.format(e.name) if isinstance(v, str) and '{}' in v else v
    body.update(OVR.get(e.name, {}))
    if 'code' in {f.name for f in e.fields} and not any(f.name == 'code' and f.auto for f in e.fields):
        body['code'] = 'CRUD-' + e.name[:20]
    try:
        rid = create(e.name, body)
        crud.get_(e.name, rid, user=ADMIN)
        sfield = next((f.name for f in e.fields if f.t == 'str' and not f.ro and f.name not in ('code', 'entity', 'period') and not f.unique and not f.req), None)
        if sfield:
            crud.update_(e.name, rid, {sfield: 'U'}, user=ADMIN)
        crud.delete_(e.name, rid, user=ADMIN)
        if get(e.name, rid):
            bad_crud.append(e.name + ' not deleted')
    except Exception as ex:      # noqa: BLE001
        bad_crud.append(f'{e.name}: {getattr(ex, "detail", ex)}')
ok(f'{len([e for e in ENTITIES_QMS + ENTITIES_QMS2 if not e.internal])} 个新实体增删改查', not bad_crud, bad_crud)
ok('质检员可以写质量体系（qms.*）', raises(lambda: create('risk_item', {'title': '质检员登记'}, user=QC), None) == (False, None))
ok('操作工不能建审核计划（403）', raises(lambda: create('qms_audit', {'atype': 'process'}, user=OP), 403)[0])
ok('/api/meta：让步接收带状态 → 动作和动作参数', spec['concession_req'].get('lifecycle', {}).get('actions', {}).get('sign', {}).get('from') == ['pending', 'signing']
   and spec['concession_req'].get('action_forms', {}).get('sign'))
import json  # noqa: E402
import socket  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import urllib.request  # noqa: E402

import uvicorn  # noqa: E402
_s = socket.socket()
_s.bind(('127.0.0.1', 0))
PORT = _s.getsockname()[1]
_s.close()
_srv = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=PORT, log_level='warning'))
threading.Thread(target=_srv.run, daemon=True).start()
for _ in range(100):
    time.sleep(0.1)
    if _srv.started:
        break


class _R:
    def __init__(self, code, body):
        self.status_code, self.text = code, body.decode('utf-8', 'replace')

    def json(self):
        return json.loads(self.text)


class _Cl:
    def _do(self, method, path, body=None, headers=None):
        req = urllib.request.Request(f'http://127.0.0.1:{PORT}{path}', method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={'Content-Type': 'application/json', **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return _R(r.status, r.read())
        except urllib.error.HTTPError as ex:
            return _R(ex.code, ex.read())

    def get(self, path, headers=None):
        return self._do('GET', path, None, headers)

    def post(self, path, json=None, headers=None):
        return self._do('POST', path, json if json is not None else {}, headers)


cl = _Cl()
tok = cl.post('/api/login', json={'username': 'admin', 'password': seed.DEMO_PW}).json()['token']
H = {'Authorization': 'Bearer ' + tok}
bad_api = []
for path in ('/api/qms/dashboard', '/api/qms/sampling/calc?lot=1000&aql=1.0', '/api/qms/sampling/table?severity=tightened', f'/api/qms/sampling/recommend?material={RAW["id"]}',
             '/api/qms/rules/conflicts?kind=concession', '/api/qms/risk/matrix', f'/api/qms/copq?year={today.year}', '/api/qms/training/matrix', '/api/qms/calendar',
             f'/api/qms/8d/{r8}/print', '/api/qms/options'):
    rr = cl.get(path, headers=H)
    if rr.status_code != 200:
        bad_api.append(f'{path} {rr.status_code} {rr.text[:100]}')
for path, body in (('/api/qms/rules/simulate', {'kind': 'severity', 'attrs': {'defect_sev': 'major'}}), ('/api/qms/rules/simulate', {'kind': 'trigger', 'attrs': {'event': 'wo_release'}}),
                   ('/api/qms/copq/collect', {}), ('/api/qms/perf/compute', {}), ('/api/qms/safety/sync', {}), ('/api/qms/presets', {}), ('/api/qms/jobs/run', {}),
                   ('/api/qms/insp/claim', {'code': get('insp_record', ir['id'])['code']})):
    rr = cl.post(path, json=body, headers=H)
    if rr.status_code not in (200, 400):
        bad_api.append(f'{path} {rr.status_code} {rr.text[:100]}')
ok('接口都能调通', not bad_api, bad_api)
tb = cl.get('/api/qms/sampling/table?severity=normal', headers=H).json()
ok('抽样表接口：16 行 × 26 列', len(tb['rows']) == 16 and len(tb['rows'][0]['cells']) == 26)
en = cl.get('/api/qms/sampling/calc?lot=1000&aql=1.0&severity=tightened', headers={**H, 'X-Lang': 'en'}).json()
ok('抽样计算接口（加严）', en['n'] == 80 and en['ac'] == 1)
from smartmom import docflow  # noqa: E402
with db.engine.begin() as c:
    nid = db.insert(c, 'ncr', {'material': FG['id'], 'qty': 4, 'status': 'open', 'disposition': 'pending', 'root_cause': '孔径超差', 'found_at': db.clock.now()}, raw=True)
    cid = docflow.push(c, 'QMS-NCR-CON', nid, user=ADMIN)
    eid = docflow.push(c, 'QMS-FMEA-ECN', pf, user=ADMIN)
    tid = docflow.push(c, 'QMS-8D-LL', r8, user=ADMIN)
ok('单据转换：NCR → 让步接收、FMEA → ECN、8D → 经验教训', get('concession_req', cid)['ncr'] == nid and get('concession_req', cid)['qty'] == 4
   and get('ecn', eid)['title'].startswith('FMEA') and get('lesson_learned', tid)['report_8d'] == r8)
ok('导出 8D 报告：动作返回打印页', act('report_8d', r8, 'export_8d')['open'].endswith('/print'))
out = jobs.run_all(force=True)
ok('后台作业一轮不报错', not any(isinstance(v, dict) and v.get('error') for v in out.values()), out)

n = sum(1 for _, x in results if x)
print(f'\n{n}/{len(results)} passed')
sys.exit(0 if n == len(results) else 1)
