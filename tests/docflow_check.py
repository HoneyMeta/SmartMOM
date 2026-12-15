"""单据转换（smartmom/docflow）回归测试：不需要启动服务、不需要大模型。

    python tests/docflow_check.py

用内置的采购订单 → 采购收货（测试里登记规则）验证：下推、控量 / 超额、反写、全部转完自动关闭与撤销、删除目标行撤销、改数量同步、
反写时点（占用 → 已反写）、选单（候选、表头一致、多源单合到一张）、整单规则去重、自动生单与生单异常（重试 / 忽略）、单据关系（上查 / 下查）、规则参数覆盖、接口权限。
"""
import os
import sys
import tempfile

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix='hm_docflow_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ.setdefault('MOM_LANG', 'zh')
URL = 'sqlite:///' + os.path.join(TMP, 'mes.db').replace('\\', '/')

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
from smartmom import crud, docflow  # noqa: E402
from smartmom.docflow import api as DA  # noqa: E402

with db.engine.begin() as c:
    seed.ensure_users(c, only_admin=True)
    ADMIN = dict(db.get(c, 'sys_user', username='admin'))
ADMIN.update({'role': 'admin', 'role_list': ['admin']})

R1 = docflow.rule('T-PO-RCV', '采购订单 → 采购收货（测试）', source='purchase_order', target='purchase_receipt', lines=('po_line', 'receipt_line'),
                  fk=('purchase_order', 'purchase_receipt'), head={'supplier': 'supplier', 'purchase_order': '@id'},
                  line={'po_line': '@line_id', 'material': 'material', 'qty': '@remain'}, qty=('qty', 'qty'), done='qty_received', on='create',
                  close=('status', 'received', ['draft', 'approved', 'sent', 'partial']), match={'supplier': 'supplier'}, botp='BOTP-T1')
R2 = docflow.rule('T-PO-RCV2', '采购订单 → 采购收货（审核后反写，测试）', source='purchase_order', target='purchase_receipt', lines=('po_line', 'receipt_line'),
                  fk=('purchase_order', 'purchase_receipt'), head={'supplier': 'supplier'}, line={'material': 'material', 'qty': '@remain'},
                  qty=('qty', 'qty'), done='qty_accepted', on='settle')
R3 = docflow.rule('T-NCR-8D', '不合格品 → 8D（整单，测试）', source='ncr', target='report_8d', head={'title': lambda s: 'NCR ' + (s.get('code') or '')}, multi=False)
R4 = docflow.rule('T-BAD', '坏规则（测试）', source='nope', target='purchase_receipt')
def boom(_src):
    raise ValueError('映射出错（测试）')


R5 = docflow.rule('T-AUTO', '审批后自动生成收货（测试）', source='purchase_order', target='purchase_receipt', lines=('po_line', 'receipt_line'),
                  fk=('purchase_order', 'purchase_receipt'), head={'supplier': 'supplier', 'purchase_order': '@id', 'remark': boom},
                  line={'material': 'material', 'qty': '@remain'}, qty=('qty', 'qty'), auto='action:approve')
bad = dict(docflow.check())
ok('A1 规则校验：实体不存在的规则被停用，其余正常', 'T-BAD' in bad and 'T-PO-RCV' not in bad and 'T-PO-RCV2' not in bad, bad)

with db.engine.begin() as c:
    sup = db.insert(c, 'supplier', {'code': 'S01', 'name': '甲供应商'})
    sup2 = db.insert(c, 'supplier', {'code': 'S02', 'name': '乙供应商'})
    m1 = db.insert(c, 'material', {'code': 'M01', 'name': '铝锭'})
    m2 = db.insert(c, 'material', {'code': 'M02', 'name': '镶件'})

    def po(supplier, *qs):
        pid = db.insert(c, 'purchase_order', {'supplier': supplier, 'status': 'approved'})
        ls = [db.insert(c, 'po_line', {'purchase_order': pid, 'seq': i + 1, 'material': (m1, m2)[i % 2], 'qty': q}) for i, q in enumerate(qs)]
        return pid, ls
    PO1, (L1, L2) = po(sup, 10, 5)
    PO2, (L3,) = po(sup, 4)
    PO3, (L4,) = po(sup2, 7)
    PO4, (L5,) = po(sup, 6)

# ── B 下推、反写、关闭 ──
with db.engine.begin() as c:
    t1 = docflow.push(c, 'T-PO-RCV', PO1, user=ADMIN)
    rl = db.rows(c, 'receipt_line', purchase_receipt=t1)
    ok('B1 下推：表头映射（供应商、来源订单）', db.get(c, 'purchase_receipt', t1)['supplier'] == sup and db.get(c, 'purchase_receipt', t1)['purchase_order'] == PO1)
    ok('B2 下推：两行按剩余数量带过来，带源行', sorted((x['qty'], x['po_line']) for x in rl) == sorted([(10, L1), (5, L2)]), rl)
    ok('B3 反写：源行已收 = 10 / 5', (db.get(c, 'po_line', L1)['qty_received'], db.get(c, 'po_line', L2)['qty_received']) == (10, 5))
    ok('B4 全部转完：采购订单自动关闭（已到齐）', db.get(c, 'purchase_order', PO1)['status'] == 'received')
    ok('B5 关系：两条，已反写', [x['state'] for x in db.rows(c, 'doc_link', rule='T-PO-RCV')] == ['effective', 'effective'])
with db.engine.begin() as c:
    r, d = raises(lambda: docflow.push(c, 'T-PO-RCV', PO1, user=ADMIN))
    ok('B6 再下推：没有可转数量 → 400', r, d)

# ── C 删除目标行撤销、改数量同步、超额参数 ──
rl1 = [x for x in db.rows(db.engine.connect(), 'receipt_line', purchase_receipt=t1) if x['po_line'] == L2][0]
crud.delete_('receipt_line', rl1['id'], user=ADMIN)
with db.engine.connect() as c:
    ok('C1 删目标行：源行已收退回 0', db.get(c, 'po_line', L2)['qty_received'] == 0)
    ok('C2 删目标行：订单退回关闭前状态（approved）', db.get(c, 'purchase_order', PO1)['status'] == 'approved', db.get(c, 'purchase_order', PO1)['status'])
with db.engine.begin() as c:
    r, d = raises(lambda: docflow.push(c, 'T-PO-RCV', PO1, lines=[{'id': L2, 'qty': 6}], user=ADMIN))
    ok('C3 超额（6 > 5）→ 400', r, d)
DA.set_cfg('T-PO-RCV', {'over_pct': 20}, user=ADMIN)
with db.engine.begin() as c:
    t2 = docflow.push(c, 'T-PO-RCV', PO1, lines=[{'id': L2, 'qty': 6}], user=ADMIN)
    ok('C4 允许超额 20% 后：6 可以转', db.get(c, 'po_line', L2)['qty_received'] == 6)
DA.set_cfg('T-PO-RCV', {'over_pct': 0}, user=ADMIN)
rl2 = db.rows(db.engine.connect(), 'receipt_line', purchase_receipt=t2)[0]
r, d = raises(lambda: crud.update_('receipt_line', rl2['id'], {'qty': 9}, user=ADMIN))
ok('C5 改目标行数量超出 → 400，原值不变', r and db.get(db.engine.connect(), 'receipt_line', rl2['id'])['qty'] == 6, d)
crud.update_('receipt_line', rl2['id'], {'qty': 4}, user=ADMIN)
with db.engine.connect() as c:
    ok('C6 改目标行数量 6 → 4：关系和反写同步', db.get(c, 'po_line', L2)['qty_received'] == 4 and
       db.rows(c, 'doc_link', tgt_line=rl2['id'])[0]['qty'] == 4)
    ok('C7 剩余 1：源单行列表的剩余数量', [x['remain'] for x in docflow.source_lines(c, 'T-PO-RCV', PO1)] == [0, 1])

# ── D 反写时点（占用 → 已反写）──
with db.engine.begin() as c:
    t3 = docflow.push(c, 'T-PO-RCV2', PO4, user=ADMIN)
    ok('D1 on=settle：生成后只占用，不反写', db.get(c, 'po_line', L5)['qty_accepted'] in (None, 0) and
       db.rows(c, 'doc_link', rule='T-PO-RCV2')[0]['state'] == 'pending')
    r, d = raises(lambda: docflow.push(c, 'T-PO-RCV2', PO4, user=ADMIN))
    ok('D2 占用也算在控量里 → 再推 400', r, d)
    docflow._on_action(c, 'purchase_receipt', db.get(c, 'purchase_receipt', t3), 'settle', {}, ADMIN, None)
    ok('D3 目标单做了 settle：已反写，源行合格入库 = 6', db.get(c, 'po_line', L5)['qty_accepted'] == 6 and
       db.rows(c, 'doc_link', rule='T-PO-RCV2')[0]['state'] == 'effective')

# ── E 选单 ──
with db.engine.connect() as c:
    cand = docflow.candidates(c, 'T-PO-RCV')
    ok('E1 候选：有剩余的行（PO1 第 2 行剩 1、PO2、PO3、PO4），已转完的不出现', {x['id'] for x in cand} == {L2, L3, L4, L5}, [(x['src_code'], x['remain']) for x in cand])
with db.engine.begin() as c:
    t4 = docflow.pull(c, 'T-PO-RCV', [{'id': L3}, {'id': L2, 'qty': 1}], user=ADMIN)
    ok('E2 多张源单选到一张收货单', len(db.rows(c, 'receipt_line', purchase_receipt=t4)) == 2)
    ok('E3 PO1 剩余转完后再次自动关闭', db.get(c, 'purchase_order', PO1)['status'] == 'received')
    cand2 = docflow.candidates(c, 'T-PO-RCV', target_id=t4)
    ok('E4 目标单已定供应商：候选只剩同供应商的（PO4），乙供应商的 PO3 不出现', {x['id'] for x in cand2} == {L5}, cand2)
    r, d = raises(lambda: docflow.pull(c, 'T-PO-RCV', [{'id': L4}], target_id=t4, user=ADMIN))
    ok('E5 不同供应商的行选到同一张单 → 400', r, d)

# ── F 整单规则去重 ──
with db.engine.begin() as c:
    n1 = db.insert(c, 'ncr', {'qty': 3})
    t5 = docflow.push(c, 'T-NCR-8D', n1, user=ADMIN)
    ok('F1 整单下推：映射函数', (db.get(c, 'report_8d', t5) or {}).get('title', '').startswith('NCR'), db.get(c, 'report_8d', t5))
    r, d = raises(lambda: docflow.push(c, 'T-NCR-8D', n1, user=ADMIN))
    ok('F2 生单去重：同一张不合格品不能再生成 8D', r, d)

# ── G 自动生单与异常 ──
with db.engine.begin() as c:
    PO5 = db.insert(c, 'purchase_order', {'supplier': sup, 'status': 'draft'})
    db.insert(c, 'po_line', {'purchase_order': PO5, 'seq': 1, 'material': m1, 'qty': 2})
    docflow.on_source_action(c, 'purchase_order', db.get(c, 'purchase_order', PO5), 'approve', ADMIN)
    ex = db.rows(c, 'doc_exception', src_id=PO5)
    ok('G1 自动生单失败：不影响源单，记一条生单异常', len(ex) == 1 and ex[0]['status'] == 'open' and ex[0]['rule'] == 'T-AUTO', ex)
    ok('G2 失败的生单整体回滚（没有半张收货单）', not db.rows(c, 'receipt_line', material=m1, qty=2))
R5.head['remark'] = ('=', 'auto')
res = crud.do_action('doc_exception', ex[0]['id'], 'retry', body={}, user=ADMIN)
with db.engine.connect() as c:
    e2 = db.get(c, 'doc_exception', ex[0]['id'])
    ok('G3 修好规则后重试：已生成', e2['status'] == 'done' and e2['tgt_id'] and db.rows(c, 'receipt_line', purchase_receipt=e2['tgt_id']), res)
DA.set_cfg('T-AUTO', {'auto_on': False}, user=ADMIN)
with db.engine.begin() as c:
    PO6 = db.insert(c, 'purchase_order', {'supplier': sup, 'status': 'draft'})
    db.insert(c, 'po_line', {'purchase_order': PO6, 'seq': 1, 'material': m1, 'qty': 3})
    docflow.on_source_action(c, 'purchase_order', db.get(c, 'purchase_order', PO6), 'approve', ADMIN)
    ok('G4 参数关掉自动生单：不生成', not db.rows(c, 'doc_link', src_id=PO6))

# ── H 单据关系 ──
with db.engine.connect() as c:
    lk = docflow.links(c, 'purchase_order', PO1)
    downs = {(x['entity'], x['id']) for x in lk['down']}
    ok('H1 下查：PO1 → 三张收货单', {('purchase_receipt', t1), ('purchase_receipt', t2), ('purchase_receipt', t4)} <= downs, lk['down'])
    lk2 = docflow.links(c, 'purchase_receipt', t4)
    ups = {(x['entity'], x['id']) for x in lk2['up']}
    ok('H2 上查：收货单 ← PO1 + PO2（行级合并到单据）', {('purchase_order', PO1), ('purchase_order', PO2)} <= ups, lk2['up'])
    q = [x for x in lk2['up'] if x['id'] == PO2][0]
    ok('H3 上查带数量和规则', q['qty'] == 4 and q['rules'] == ['T-PO-RCV'], q)

# ── I 接口 ──
r = DA.rules(entity='purchase_order', user=ADMIN)
ok('I1 规则目录：采购订单能下推的规则', {x['code'] for x in r['push']} >= {'T-PO-RCV', 'T-PO-RCV2', 'T-AUTO'} and not any(x['code'] == 'T-BAD' for x in r['push']))
ok('I2 规则目录：参数（超额 0、自动生单关）', [x for x in DA.rules(user=ADMIN)['items'] if x['code'] == 'T-AUTO'][0]['cfg']['auto_on'] is False)
viewer = {'username': 'v', 'role': 'qc', 'role_list': ['qc'], 'name': 'v'}
r, d = raises(lambda: DA.do_push({'rule': 'T-PO-RCV', 'source_id': PO4}, user=viewer), 403)
ok('I3 没有目标单新增权限 → 403', r, d)

n = sum(1 for _, x in results if x)
print(f'\n{n}/{len(results)} passed')
sys.exit(0 if n == len(results) else 1)
