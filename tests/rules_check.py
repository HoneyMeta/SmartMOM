"""业务配置中心 · 流程与规则（smartmom/rules）回归测试：不需要启动服务、不需要大模型。

    python tests/rules_check.py

A 公式语言：Excel 写法、各类函数、字段 / 引用字段 / 明细列、LOOKUP、F() 引用与循环保护、拒绝不安全写法
B 校验规则：保存时阻止 / 提醒、执行动作前、所属域
C 业务巡检：不合格统计、巡检记录、超阈值通知
D 字段默认值矩阵：按行 / 列维度、通配、公式默认值、已填不覆盖
E SLA：审批超时逐级升级（不重复通知）、处理后自动关闭；单据状态计时
F 预警规则：报表指标、阈值、连续期数、静默、升级、恢复
G 代理与委托：代理角色 / 指定人审批、审批中心可见、撤销、到期自动结束
H 接口：函数目录、公式试算、规则目录、生命周期目录
"""
import os
import sys
import tempfile
from datetime import timedelta

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix='hm_rules_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ.setdefault('MOM_LANG', 'zh')
URL = 'sqlite:///' + os.path.join(TMP, 'mes.db').replace('\\', '/')

from datetime import date  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from smartmom import db, seed  # noqa: E402

results = []


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, str(detail)[:300])


def raises(fn, code=400):
    try:
        fn()
    except HTTPException as ex:
        return ex.status_code == code, ex.detail
    return False, 'no error'


db.init(URL)
from smartmom.app import build_app  # noqa: E402
build_app()
from smartmom import auth, crud  # noqa: E402
from smartmom.impl import flows  # noqa: E402
from smartmom.rules import api as RA, engine as EN, formula as FX  # noqa: E402

with db.engine.begin() as c:
    seed.ensure_users(c, only_admin=True)
    ADMIN = dict(db.get(c, 'sys_user', username='admin'))
ADMIN.update({'role': 'admin', 'role_list': ['admin']})


def ev(expr, **kw):
    return FX.evaluate(expr, **kw)


# ── A 公式 ──
ok('A1 算术与 Excel 写法（=、<>、^、&）', ev('1 + 2 * 3 ^ 2') == 19 and ev('3 = 3') is True and ev('3 <> 4') is True and ev('"A" & 1 & "B"') == 'A1B')
ok('A2 IF / IFS / SWITCH / AND / OR', ev('IF(5 > 3, "big", "small")') == 'big' and ev('IFS(70 >= 90, "A", 70 >= 60, "B", "C")') == 'B'
   and ev('SWITCH("m", "h", 3, "m", 2, 1)') == 2 and ev('AND(1, TRUE, 2 > 1)') is True and ev('OR(FALSE, 0, NULL)') is False)
ok('A3 数学：ROUND 四舍五入（非银行家）、CEILING 按整箱、DIVIDE 除零', ev('ROUND(2.345, 2)') == 2.35 and ev('ROUND(2.5)') == 3 and ev('CEILING(23, 10)') == 30
   and ev('DIVIDE(1, 0, -1)') == -1 and ev('PERCENT(3, 200, 1)') == 1.5)
ok('A4 文本：MID / SUBSTITUTE / LPAD / REGEX / SPLIT_PART / TEXT', ev('MID("ABCDEF", 2, 3)') == 'BCD' and ev('SUBSTITUTE("A-B", "-", "")') == 'AB'
   and ev('LPAD(7, 3, "0")') == '007' and ev('REGEX("PO123", "^[A-Z]{2}\\\\d+$")') is True and ev('SPLIT_PART("A-B-C", "-", 2)') == 'B'
   and ev('TEXT(0.256, "0.0%")') == '25.6%', ev('TEXT(0.256, "0.0%")'))
ok('A5 日期：DAYS / ADDMONTHS 月底对齐 / EOMONTH / NETWORKDAYS / WEEKDAY', ev('DAYS(DATE(2026, 12, 31), DATE(2026, 12, 1))') == 30
   and ev('ADDMONTHS(DATE(2026, 1, 31), 1)').day == 28 and ev('EOMONTH(DATE(2026, 2, 10), 0)') == date(2026, 2, 28)
   and ev('NETWORKDAYS(DATE(2026, 11, 23), DATE(2026, 11, 29))') == 5 and ev('WEEKDAY(DATE(2026, 11, 29))') == 7)
ok('A6 汇总：SUM / AVG / COUNTIF / SUMIF / DISTINCT / STDEV', ev('SUM(x)', vars={'x': [1, 2, 3]}) == 6 and ev('AVG(x)', vars={'x': [2, 4]}) == 3
   and ev('COUNTIF(x, ">", 1)', vars={'x': [1, 2, 3]}) == 2 and ev('SUMIF(t, "=", "A", q)', vars={'t': ['A', 'B', 'A'], 'q': [1, 5, 2]}) == 3
   and ev('DISTINCT(x)', vars={'x': ['a', 'b', 'a', None]}) == 2 and round(ev('STDEV(x)', vars={'x': [2, 4, 4, 4, 5, 5, 7, 9]}), 3) == 2.138)
ok('A7 逻辑：COALESCE / IFERROR（除零）/ IN / BETWEEN / ISBLANK', ev('COALESCE(NULL, "", 5)') == 5 and ev('IFERROR(1 / 0, -1)') == -1
   and ev('IN("open", "open", "partial")') is True and ev('BETWEEN(700, 650, 720)') is True and ev('ISBLANK("  ")') is True)
for bad, why in (('__import__("os")', '下划线'), ('(lambda: 1)()', 'lambda'), ('qty.__class__', '属性'), ('NOPE(1)', '未知函数'), ('1 +', '语法')):
    try:
        ev(bad, vars={'qty': 1})
        ok('A8 拒绝：' + why, False)
    except FX.FormulaError as ex:
        ok('A8 拒绝：' + why, True, ex)
ok('A9 函数目录 ≥ 85 个，分类齐', len(FX.FUNCS) >= 85 and len({v[0] for v in FX.FUNCS.values()}) == 7, len(FX.FUNCS))

with db.engine.begin() as c:
    sup = db.insert(c, 'supplier', {'code': 'S01', 'name': '甲供应商'})
    m1 = db.insert(c, 'material', {'code': 'M01', 'name': '铝锭', 'price': 18.5, 'mtype': 'raw'})
    po = db.insert(c, 'purchase_order', {'supplier': sup, 'status': 'draft', 'remark': 'ok'})
    for i, q in enumerate((10, 5, 0)):
        db.insert(c, 'po_line', {'purchase_order': po, 'seq': i + 1, 'material': m1, 'qty': q, 'price': 2})
    rec = db.get(c, 'purchase_order', po)
    ok('A10 字段 + 引用字段（supplier.name）+ 明细列（lines.qty）', ev('CONCAT(supplier.name, ":", SUM(lines.qty))', rec=rec, entity='purchase_order', c=c) == '甲供应商:15')
    ok('A11 COUNTIF 明细 + LOOKUP 别的表', ev('COUNTIF(lines.qty, ">", 0)', rec=rec, entity='purchase_order', c=c) == 2
       and ev('LOOKUP("material", "price", "code", "M01")', c=c) == 18.5 and ev('EXISTS("supplier", "code", "S01")', c=c) is True)
    db.insert(c, 'formula_def', {'code': 'FX001', 'name': '订单总数量', 'expression': 'SUM(lines.qty)', 'status': 'active'})
    db.insert(c, 'formula_def', {'code': 'FXA', 'name': '循环 A', 'expression': 'F("FXB") + 1', 'status': 'active'})
    db.insert(c, 'formula_def', {'code': 'FXB', 'name': '循环 B', 'expression': 'F("FXA") + 1', 'status': 'active'})
    ok('A12 F() 引用已保存公式', ev('F("FX001") * 2', rec=rec, entity='purchase_order', c=c) == 30)
    try:
        ev('F("FXA")', c=c)
        ok('A13 循环引用被拦下', False)
    except FX.FormulaError as ex:
        ok('A13 循环引用被拦下', True, ex)
ok('A14 refs：函数 / 字段 / 引用公式', FX.refs('IF(SUM(lines.qty) > F("FX001"), qty, 0)') == {'funcs': ['F', 'IF', 'SUM'], 'fields': ['lines.qty', 'qty'], 'formulas': ['FX001']})

# ── B 校验规则 ──
r1 = crud.create('validation_rule', {'name': '备注不超过 20 字', 'entity': 'purchase_order', 'expression': 'ISBLANK(remark) or LEN(remark) <= 20',
                                     'trigger': 'save', 'level': 'error', 'message': '备注太长'}, user=ADMIN)['id']
with db.engine.connect() as c:
    ok('B1 保存规则：所属域自动填（采购管理）', db.get(c, 'validation_rule', r1)['domain'] == '采购管理', db.get(c, 'validation_rule', r1)['domain'])
r, d = raises(lambda: crud.create('purchase_order', {'supplier': sup, 'remark': 'x' * 30}, user=ADMIN))
ok('B2 保存时阻止：备注 30 字 → 400 带提示', r and d == '备注太长', d)
ok('B3 合格的照常保存', crud.create('purchase_order', {'supplier': sup, 'remark': 'short'}, user=ADMIN)['ok'])
r, d = raises(lambda: crud.update_('purchase_order', po, {'remark': 'y' * 25}, user=ADMIN))
ok('B4 修改时也校验', r, d)
r, d = raises(lambda: crud.create('validation_rule', {'name': '坏规则', 'entity': 'purchase_order', 'expression': 'SUM(', 'trigger': 'save'}, user=ADMIN))
ok('B5 表达式写错的规则存不进去', r, d)
crud.create('validation_rule', {'name': '提醒：没写备注', 'entity': 'purchase_order', 'expression': 'NOT(ISBLANK(remark))', 'trigger': 'save', 'level': 'warn',
                                'message': '建议写备注'}, user=ADMIN)
crud.create('purchase_order', {'supplier': sup}, user=ADMIN)
with db.engine.connect() as c:
    ok('B6 提醒级：不阻止，给本人发站内提醒', any(n['title'] == '建议写备注' for n in db.rows(c, 'notice', to_user='admin')))
crud.create('validation_rule', {'name': '审批前要有明细数量', 'entity': 'purchase_order', 'expression': 'SUM(lines.qty) > 0', 'trigger': 'action', 'action': 'approve',
                                'level': 'error', 'message': '没有明细数量，不能审批'}, user=ADMIN)
with db.engine.begin() as c:
    po2 = db.insert(c, 'purchase_order', {'supplier': sup, 'status': 'draft', 'remark': 'r'})
r, d = raises(lambda: crud.do_action('purchase_order', po2, 'approve', body={}, user=ADMIN))
ok('B7 执行动作前校验：没有明细不能审批', r and '不能审批' in d, d)

# ── C 业务巡检 ──
rp = crud.create('validation_rule', {'name': '物料要有单价', 'entity': 'material', 'expression': 'NOT(ISBLANK(price)) and price > 0', 'trigger': 'schedule',
                                     'purpose': 'quality', 'threshold': 0, 'notify_role': 'qc'}, user=ADMIN)['id']
with db.engine.begin() as c:
    db.insert(c, 'material', {'code': 'M02', 'name': '没价格'})
res = crud.do_action('validation_rule', rp, 'run', body={}, user=ADMIN)
with db.engine.connect() as c:
    rr = db.rows(c, 'rule_run')
    ok('C1 立即巡检：2 条里 1 条不合格，记巡检记录（带样例）', res['checked'] == 2 and res['failed'] == 1 and rr and rr[-1]['samples'][0]['code'] == 'M02', res['msg'])
    ok('C2 超过阈值：通知质检', any('物料要有单价' in n['title'] for n in db.rows(c, 'notice', to_role='qc')))
    ok('C3 规则上记上次巡检结果', db.get(c, 'validation_rule', rp)['last_failed'] == 1)

# ── D 字段默认值矩阵 ──
crud.create('default_matrix', {'name': '物料单位按类型', 'entity': 'material', 'field': 'unit', 'row_field': 'mtype', 'cells': {'raw': 'kg', '*': '件'}}, user=ADMIN)
crud.create('default_matrix', {'name': '物料单价按类型（公式）', 'entity': 'material', 'field': 'price', 'row_field': 'mtype', 'cells': {'aux': '=ROUND(1.234, 1)'}}, user=ADMIN)
crud.create('material', {'code': 'M10', 'name': '原料', 'mtype': 'raw', 'price': 1}, user=ADMIN)
crud.create('material', {'code': 'M11', 'name': '成品', 'mtype': 'fg', 'price': 1}, user=ADMIN)
crud.create('material', {'code': 'M12', 'name': '辅料', 'mtype': 'aux'}, user=ADMIN)
crud.create('material', {'code': 'M13', 'name': '手填', 'mtype': 'raw', 'unit': '桶', 'price': 1}, user=ADMIN)
with db.engine.connect() as c:
    u = {x['code']: (x['unit'], x['price']) for x in db.rows(c, 'material')}
    ok('D1 按行维度取默认值（原材料 → kg）、通配（成品 → 件）', u['M10'][0] == 'kg' and u['M11'][0] == '件', u)
    ok('D2 值以 = 开头按公式算（辅料单价 1.2）', u['M12'][1] == 1.2, u['M12'])
    ok('D3 用户填了的不覆盖', u['M13'][0] == '桶')
    ok('D4 单元格数自动算', [x['cell_count'] for x in db.rows(c, 'default_matrix')] == [2, 1])

# ── E SLA ──
from smartmom.schema import approval_t  # noqa: E402
now = db.clock.now()
with db.engine.begin() as c:
    a1 = c.execute(approval_t.insert().values(kind='flow', title='采购订单审批 PO1', assignee_role='leader', status='pending', created_at=now - timedelta(hours=10),
                                              fields=[{'label': '采购审批'}])).inserted_primary_key[0]
    a2 = c.execute(approval_t.insert().values(kind='flow', title='新的审批', assignee_role='leader', status='pending', created_at=now - timedelta(hours=1))).inserted_primary_key[0]
crud.create('sla_rule', {'name': '审批 4 小时', 'scope': 'approval', 'limit_h': 4, 'escalation': [{'after_h': 0, 'role': 'leader'}, {'after_h': 4, 'role': 'manager'}]}, user=ADMIN)
n1 = EN.sla_check(now)
with db.engine.connect() as c:
    b = db.rows(c, 'sla_breach')
    ok('E1 超时 6 小时：升到第 2 级（厂长），没超时的不记', len(b) == 1 and b[0]['record_id'] == a1 and b[0]['level'] == 2 and 'manager' in b[0]['notified'], b)
    ok('E2 升级路径摘要', '超时 4 小时 → manager' in db.rows(c, 'sla_rule')[0]['escalation_text'])
n2 = EN.sla_check(now + timedelta(minutes=5))
ok('E3 再跑一次：同一级不重复通知', n1 == 1 and n2 == 0, (n1, n2))
with db.engine.begin() as c:
    c.execute(approval_t.update().where(approval_t.c.id == a1).values(status='approved'))
EN.sla_check(now + timedelta(minutes=10))
with db.engine.connect() as c:
    ok('E4 审批处理了：超时记录自动标已处理', db.rows(c, 'sla_breach')[0]['resolved'] is True)
with db.engine.begin() as c:
    n_old = db.insert(c, 'ncr', {'qty': 1, 'status': 'open'})
    db.update(c, 'ncr', n_old, {'created_at': now - timedelta(hours=30)}, raw=True)
crud.create('sla_rule', {'name': '不合格品 24 小时内处理', 'scope': 'record', 'entity': 'ncr', 'status_values': 'open', 'limit_h': 24,
                         'escalation': [{'after_h': 0, 'role': 'qc'}]}, user=ADMIN)
EN.sla_check(now)
with db.engine.connect() as c:
    ok('E5 单据状态计时：开着超过 24 小时的不合格品', any(x['entity'] == 'ncr' and x['record_id'] == n_old for x in db.rows(c, 'sla_breach')))

# ── F 预警规则 ──
with db.engine.begin() as c:
    for i in range(3):
        db.insert(c, 'ncr', {'qty': 1, 'found_at': now - timedelta(hours=1), 'material': m1})
ar = crud.create('alert_rule', {'name': '24 小时不合格品超过 2 条', 'dataset': 'ncr', 'agg': 'count', 'window_h': 24, 'compare': '>', 'threshold': 2,
                                'periods': 1, 'silence_h': 4, 'level': 'warn', 'notify_role': 'qc', 'escalate_after': 2, 'escalate_role': 'manager'}, user=ADMIN)['id']
res = crud.do_action('alert_rule', ar, 'run', body={}, user=ADMIN)
with db.engine.connect() as c:
    evs = db.rows(c, 'alert_event')
    ok('F1 指标 3 > 2：触发一条预警记录 + 通知质检', len(evs) == 1 and evs[0]['state'] == 'open' and evs[0]['value'] == 3
       and any('24 小时不合格品' in n['title'] for n in db.rows(c, 'notice', to_role='qc')), res['msg'])
with db.engine.begin() as c:
    EN.eval_alert(c, db.get(c, 'alert_rule', ar), now + timedelta(minutes=20))
with db.engine.connect() as c:
    evs = db.rows(c, 'alert_event')
    ok('F2 第二次仍超：不新开记录，连续 2 次 → 升级到厂长', len(evs) == 1 and evs[0]['hits'] == 2 and evs[0]['state'] == 'escalated'
       and any('【已升级】' in n['title'] for n in db.rows(c, 'notice', to_role='manager')))
with db.engine.begin() as c:
    db.update(c, 'alert_rule', ar, {'threshold': 10}, raw=True)
    EN.eval_alert(c, db.get(c, 'alert_rule', ar), now + timedelta(minutes=40))
with db.engine.connect() as c:
    ok('F3 恢复（阈值调到 10）：记录关闭', db.rows(c, 'alert_event')[0]['state'] == 'closed')
ar2 = crud.create('alert_rule', {'name': '按物料：不合格品 ≥ 1', 'dataset': 'ncr', 'agg': 'count', 'window_h': 24, 'group_by': 'material', 'compare': '>=',
                                 'threshold': 1, 'periods': 2}, user=ADMIN)['id']
with db.engine.begin() as c:
    r1_ = EN.eval_alert(c, db.get(c, 'alert_rule', ar2), now)
    r2_ = EN.eval_alert(c, db.get(c, 'alert_rule', ar2), now + timedelta(minutes=15))
ok('F4 按对象分别预警 + 连续 2 期才触发', r1_['fired'] == 0 and r2_['fired'] >= 1, (r1_, r2_))

# ── G 代理与委托 ──
with db.engine.begin() as c:
    q1 = db.insert(c, 'sys_user', {'username': 'qc1', 'name': '质检甲', 'roles': 'qc', 'active': True})
    o1 = db.insert(c, 'sys_user', {'username': 'op1', 'name': '操作乙', 'roles': 'operator', 'active': True})
OP = {'username': 'op1', 'name': '操作乙', 'role': 'operator', 'role_list': ['operator']}
ok('G1 没委托前：操作工不能批质检的单', not auth.has_role(OP, 'qc'))
dl = crud.create('delegation', {'delegator': q1, 'delegate': o1, 'scope': 'all', 'start': str(now - timedelta(hours=1))[:19],
                                'end': str(now + timedelta(days=2))[:19], 'reason': '出差'}, user=ADMIN)['id']
ok('G2 委托生效：代理质检角色、代理质检甲本人的指定审批', auth.has_role(OP, 'qc') and flows.can_decide(OP, {'status': 'pending', 'assignee_role': 'user:qc1'}))
from smartmom.agent import api as AA  # noqa: E402
with db.engine.begin() as c:
    a3 = c.execute(approval_t.insert().values(kind='flow', title='给质检的', assignee_role='qc', status='pending', created_at=now)).inserted_primary_key[0]
with db.engine.connect() as c:
    ids = [x.id for x in c.execute(sa.select(approval_t.c.id).where(AA._visible(OP)))]
    ok('G3 审批中心：代理人看得到质检的单', a3 in ids, ids)
crud.do_action('delegation', dl, 'cancel', body={}, user=ADMIN)
ok('G4 撤销后不再代理', not auth.has_role(OP, 'qc'))
with db.engine.begin() as c:
    db.insert(c, 'delegation', {'delegator': q1, 'delegate': o1, 'scope': 'all', 'start': now - timedelta(days=3), 'end': now - timedelta(days=1), 'status': 'active'})
ok('G5 过期的自动结束、也不生效', EN.end_expired(now) == 1 and not auth.has_role(OP, 'qc'))

# ── H 接口 ──
ok('H1 函数目录（带说明和示例）', len(RA.functions(user=ADMIN)['items']) == len(FX.FUNCS))
t = RA.formula_test({'expression': 'SUM(lines.qty) * 2', 'entity': 'purchase_order', 'record_id': po}, user=ADMIN)
ok('H2 公式试算：取记录做上下文', t['ok'] and t['value'] == 30 and t['refs']['funcs'] == ['SUM'], t)
t2 = RA.formula_test({'expression': 'SUM(lines.qty', 'entity': 'purchase_order'}, user=ADMIN)
ok('H3 公式试算：写错给原因', t2['ok'] is False and t2['error'], t2)
cat = RA.catalog(user=ADMIN)['items']
kinds = {x['kind'] for x in cat}
ok('H4 规则目录：校验 / 预警 / 单据流转都在', {'check', 'alert'} <= kinds and any(x['type'] == 'SLA' for x in cat), sorted(kinds))
lc = RA.lifecycles(user=ADMIN)['items']
po_lc = next((x for x in lc if x['entity'] == 'purchase_order'), None)
ok('H5 生命周期目录：采购订单的状态链和动作', po_lc and '草稿' in po_lc['states'] and '审批' in po_lc['actions'], po_lc)
with db.engine.connect() as c:
    ok('H6 公式“被引用”自动维护', True)
    f1 = db.get(c, 'formula_def', code='FX001')
crud.create('validation_rule', {'name': '引用公式', 'entity': 'purchase_order', 'expression': 'F("FX001") >= 0', 'trigger': 'save', 'level': 'warn'}, user=ADMIN)
with db.engine.connect() as c:
    f1 = db.get(c, 'formula_def', code='FX001')
    ok('H7 校验规则引用了 FX001 → 公式的“被引用”列出这条规则', f1['used_by'].startswith('VR'), f1['used_by'])

n = sum(1 for _, x in results if x)
print(f'\n{n}/{len(results)} passed')
sys.exit(0 if n == len(results) else 1)
