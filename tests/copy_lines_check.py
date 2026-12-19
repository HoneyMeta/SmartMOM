"""复制连明细 / 删除明细回归测试：不需要启动服务、不需要大模型。

    python tests/copy_lines_check.py

 1 哪些子表算“明细”（检验项目、工艺步骤、订单明细…），哪些不复制（报工记录、库存、维修工单、工单工序、履历…）
 2 复制检验模板：明细一起复制，顺序、取值、自定义字段照抄，原模板不动
 3 明细的明细（订单明细 → 交货计划）也复制；只读字段不复制
 4 复制出错（原记录不存在 / 明细被守卫拦下）：主表也不留下（同一事务）
 5 删除一条明细；被引用的明细不让删
 6 前端：抽屉明细行有“删除”，复制时带 copy_from，状态不带过去
"""
import os
import sys
import tempfile

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix='mom_copy_')
os.environ['MOM_DATA'] = TMP
os.environ['MOM_LANG'] = 'zh'
URL = 'sqlite:///' + os.path.join(TMP, 'mes.db').replace('\\', '/')

from fastapi import HTTPException  # noqa: E402

from smartmom import db, seed  # noqa: E402

results = []


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, '' if cond else str(detail)[:300])


def raises(fn, code=400):
    try:
        fn()
    except HTTPException as ex:
        return ex.status_code == code, ex.detail
    return False, 'no error'


class Req:
    """create() 只用到 query_params 和 headers。"""
    def __init__(self, **q):
        self.query_params = {k: str(v) for k, v in q.items()}
        self.headers = {}


db.init(URL)
from smartmom.app import build_app  # noqa: E402,F401
APP = build_app()
from smartmom import crud  # noqa: E402
from smartmom.schema import TABLES  # noqa: E402
import sqlalchemy as sa  # noqa: E402

with db.engine.begin() as c:
    seed.ensure_users(c, only_admin=True)
    ADMIN = dict(db.get(c, 'sys_user', username='admin'))
ADMIN.update({'role': 'admin', 'role_list': ['admin']})


def count(entity, **where):
    t = TABLES[entity]
    q = sa.select(sa.func.count()).select_from(t)
    for k, v in where.items():
        q = q.where(t.c[k] == v)
    with db.engine.connect() as c:
        return c.execute(q).scalar()


def kids(entity, rid):
    return crud.get_(entity, rid, user=ADMIN)['children']


# ---------- 1 哪些子表复制 ----------
k = lambda e: [x[0] for x in crud.copy_kids(e)]          # noqa: E731
ok('1a 检验模板 → 检验项目', k('insp_template') == ['insp_item'], k('insp_template'))
ok('1b 工艺路线 → 工艺步骤', k('route') == ['route_step'], k('route'))
ok('1c 销售订单 → 订单明细；订单明细 → 交货计划', 'so_line' in k('sales_order') and k('so_line') == ['so_schedule'], (k('sales_order'), k('so_line')))
ok('1d 生产工单：工序 / 报工 / 领料都不复制', k('work_order') == [], k('work_order'))
ok('1e 仓库：库位 / 库存不复制', 'stock' not in k('warehouse') and 'location' not in k('warehouse'), k('warehouse'))
ok('1f 设备：维修工单 / 采集点 / 刀具不复制', k('equipment') == [], k('equipment'))
ok('1g 班组：员工不复制', k('team') == [], k('team'))
ok('1h 履历不复制（文件版本、变更涉及的在制工单）', k('ctrl_doc') == [] and k('ecn') == ['ecn_task'], (k('ctrl_doc'), k('ecn')))
ok('1i 检验记录 → 检验值（系统记录）不复制', k('insp_record') == [], k('insp_record'))
all_kids = {x for e in crud.BY_NAME for x in k(e)}
ok('1j 履历（模具移动、防错点检、应急演练…）、号码池里的号码、工位绑定不复制（2.0.2）', not (all_kids & crud.COPY_SKIP), sorted(all_kids & crud.COPY_SKIP))
bad = [f'{e}.{f}' for e, fs in crud.COPY_FRESH.items() for f in fs if e not in crud.BY_NAME or f not in {x.name for x in crud.BY_NAME[e].fields}]
ok('1k COPY_FRESH / COPY_SKIP 里的实体和字段都存在', not bad and not [x for x in crud.COPY_SKIP if x not in crud.BY_NAME], (bad, [x for x in crud.COPY_SKIP if x not in crud.BY_NAME]))

# ---------- 2 复制检验模板 ----------
src = crud.create('insp_template', {'code': 'T-CP-SRC', 'name': '首件检验', 'kind': 'first'}, user=ADMIN)['id']
items = [('外观', 'QC_APP', None, None, 10), ('剖切', 'QC_XRAY', None, None, 20), ('关键尺寸', 'QC_DIM', 9.9, 10.1, 30), ('单件重量', 'QC_WT', None, None, 40)]
item_fields = {f.name for f in crud.BY_NAME['insp_item'].fields}
for name, code, lo, hi, seq in items:
    body = {'template': src, 'name': name, 'lo': lo, 'hi': hi}
    if 'seq' in item_fields:
        body['seq'] = seq
    if 'char_code' in item_fields:
        body['char_code'] = code
    crud.create('insp_item', body, user=ADMIN)
it_t = TABLES['insp_item']
from smartmom.impl import cf  # noqa: E402
with db.engine.begin() as c:          # 一条明细带自定义字段（ext 列）
    first = c.execute(sa.select(it_t.c.id).where(it_t.c.template == src).order_by(it_t.c.id)).scalar()
    cf.write(c, 'insp_item', first, {'x_note': 'ext-copied'})
n_before = count('insp_template')
r = crud.create('insp_template', {'code': 'T-CP-NEW', 'name': '首件检验 副本', 'kind': 'first'}, user=ADMIN, request=Req(copy_from=src))
new = r['id']
ok('2a 复制返回明细条数 4', r.get('copied') == 4, r)
ok('2b 新模板 1 条', count('insp_template') == n_before + 1)
a, b = kids('insp_template', src)['insp_item'], kids('insp_template', new)['insp_item']
sig = lambda xs: sorted((x['name'], x.get('lo'), x.get('hi'), x.get('seq')) for x in xs)          # noqa: E731
ok('2c 新模板的检验项目和原来一样（名称、上下限、顺序）', sig(a) == sig(b) and len(b) == 4, (sig(a), sig(b)))
ok('2d 明细挂在新模板下', all(x['template'] == new for x in b))
ok('2e 原模板的明细没动', len(a) == 4 and all(x['template'] == src for x in a))
with db.engine.connect() as c:
    exts = [x for x in cf.read_many(c, 'insp_item', [x['id'] for x in b]).values() if x]
ok('2f 自定义字段照抄', exts == [{'x_note': 'ext-copied'}], exts)
r0 = crud.create('insp_template', {'code': 'T-CP-SRC2', 'name': '空模板'}, user=ADMIN)['id']
r1 = crud.create('insp_template', {'code': 'T-CP-NEW2', 'name': '空模板 副本'}, user=ADMIN, request=Req(copy_from=r0))
ok('2g 没有明细的复制：copied 0', r1.get('copied') == 0, r1)

# ---------- 3 明细的明细；只读字段 ----------
with db.engine.begin() as c:
    cust = db.insert(c, 'customer', {'code': 'C-CP', 'name': '复制测试客户'})
    mat = db.insert(c, 'material', {'code': 'M-CP', 'name': '复制测试物料', 'unit': '件'})
so_f = {f.name: f for f in crud.BY_NAME['sales_order'].fields}
so_body = {'customer': cust}
if 'code' in so_f and not so_f['code'].auto:
    so_body['code'] = 'SO-CP-1'
so = crud.create('sales_order', so_body, user=ADMIN)['id']
line = crud.create('so_line', {'sales_order': so, 'material': mat, 'qty': 12, 'price': 3.5}, user=ADMIN)['id']
fk_sched = crud.copy_kids('so_line')[0][1]
crud.create('so_schedule', {fk_sched: line, 'sales_order': so, 'due': '2027-01-10', 'qty': 5}, user=ADMIN)
crud.create('so_schedule', {fk_sched: line, 'sales_order': so, 'due': '2027-01-20', 'qty': 7}, user=ADMIN)
sl_t = TABLES['so_line']
with db.engine.begin() as c:          # 模拟已发过货：只读的已发数量
    wo = db.insert(c, 'work_order', {'code': 'WO-CP', 'product': mat, 'qty': 12, 'status': 'draft'}, raw=True)
    c.execute(sl_t.update().where(sl_t.c.id == line).values(qty_shipped=4, work_order=wo))
so_body2 = dict(so_body)
if 'code' in so_body2:
    so_body2['code'] = 'SO-CP-2'
r = crud.create('sales_order', so_body2, user=ADMIN, request=Req(copy_from=so))
ok('3a 订单复制：1 条明细 + 2 条交货计划', r.get('copied') == 3, r)
nl = kids('sales_order', r['id'])['so_line']
ok('3b 新订单明细数量 / 单价照抄', len(nl) == 1 and nl[0]['qty'] == 12 and nl[0]['price'] == 3.5, nl)
ok('3c 只读的已发数量不带过来', nl and not nl[0].get('qty_shipped'), nl and nl[0].get('qty_shipped'))
ok('3c2 原订单明细生成的工单不带过来（新订单要另外下单）', nl and not nl[0].get('work_order'), nl and nl[0].get('work_order'))
ns = kids('so_line', nl[0]['id'])['so_schedule'] if nl else []
ok('3d 交货计划挂在新明细下', sorted(x['qty'] for x in ns) == [5, 7], ns)
ok('3e 交货计划上的销售订单改指新订单', ns and all(x.get('sales_order') == r['id'] for x in ns), [x.get('sales_order') for x in ns])

ecn = crud.create('ecn', {'title': '换刀具'}, user=ADMIN)['id']
crud.create('ecn_task', {'ecn': ecn, 'seq': 1, 'title': '改程序', 'status': 'done'}, user=ADMIN)
r = crud.create('ecn', {'title': '换刀具 副本'}, user=ADMIN, request=Req(copy_from=ecn))
et = kids('ecn', r['id'])['ecn_task']
ok('3f 变更任务复制后从头做起（已完成 → 待办）', len(et) == 1 and et[0]['title'] == '改程序' and et[0]['status'] == 'open', et)

# ---------- 4 出错整体回滚 ----------
n0 = count('insp_template')
rr, det = raises(lambda: crud.create('insp_template', {'code': 'T-CP-BAD', 'name': 'x'}, user=ADMIN, request=Req(copy_from=999999)), 404)
ok('4a 原记录不存在 → 404', rr, det)
ok('4b 主表没留下', count('insp_template') == n0 and count('insp_template', code='T-CP-BAD') == 0)


def block_items(entity, op, body, user, row=None):
    return {'ok': True, 'pending_approval': True, 'msg': '已提交审批'} if entity == 'insp_item' and op == 'create' else None


crud.GUARDS.append(block_items)
try:
    rr, det = raises(lambda: crud.create('insp_template', {'code': 'T-CP-APV', 'name': 'x'}, user=ADMIN, request=Req(copy_from=src)), 400)
finally:
    crud.GUARDS.remove(block_items)
ok('4c 明细新建要审批 → 400，说明原因', rr and '审批' in str(det), det)
ok('4d 主表和明细都没留下', count('insp_template', code='T-CP-APV') == 0 and count('insp_item', template=-1) == 0 and count('insp_template') == n0)

# ---------- 5 删除明细 ----------
b_ids = [x['id'] for x in kids('insp_template', new)['insp_item']]
crud.delete_('insp_item', b_ids[0], user=ADMIN)
ok('5a 删除一条检验项目', len(kids('insp_template', new)['insp_item']) == 3)
rec_f = {f.name for f in crud.BY_NAME['insp_record'].fields}
with db.engine.begin() as c:
    rec = db.insert(c, 'insp_record', {'template': new, **({'kind': 'first'} if 'kind' in rec_f else {})})
    db.insert(c, 'insp_value', {'record': rec, 'item': b_ids[1], 'ok': True})
rr, det = raises(lambda: crud.delete_('insp_item', b_ids[1], user=ADMIN), 400)
ok('5b 已有检验值引用的检验项目不让删', rr and '引用' in str(det), det)

# ---------- 6 前端（静态检查） ----------
src_of = lambda p: open(os.path.join(ROOT, p), encoding='utf-8').read()          # noqa: E731
ep = src_of('web/src/pages/EntityPage.vue')
ok('6a 抽屉明细行有删除按钮（有删除权限、非系统记录）', "removeChild(child as string, row)" in ep and "entPerm(child as string, 'delete')" in ep and 'child-del-' in ep)
ok('6b 复制保存时带 copy_from，保存后打开新记录', "'?copy_from=' + src" in ep and 'copyFrom.value = row.id' in ep and 'openDetail({ id: r.id })' in ep)
ok('6c 复制不带状态 / 结果', "['status', 'result'].includes(f.name)" in ep)
import json  # noqa: E402
for lang in ('zh-CN', 'en'):
    d = json.load(open(os.path.join(ROOT, 'web', 'src', 'locales', lang + '.json'), encoding='utf-8'))
    ok(f'6d {lang}: 新文案齐全', d['entityPage'].get('copiedWithLines') and d['common'].get('copy'))

bad = [n for n, x in results if not x]
print(f'\n{len(results) - len(bad)}/{len(results)} passed')
sys.exit(1 if bad else 0)
