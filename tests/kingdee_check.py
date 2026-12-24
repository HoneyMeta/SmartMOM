"""金蝶云星空对接器的回归测试：进程内起一套 MES（临时目录、SQLite），对着 tests/mocks/kingdee_mock.py。
模拟服务的脾气是照着真实的星空 9.2 写的（见它的文件头），这里覆盖：体检和权限、拉取（单位换算、批号、BOM 版本、只要下达的生产订单、增量、关闭和作废）、
回写（关联、三步保存、回应丢了不重复、超领走补料、批号的生产日期、单位和价格）、故障（站点停了、会话丢了、负库存、超入库）、库存对账和校准。
用法：python tests/kingdee_check.py"""
import json
import os
import shutil
import sys
import tempfile
import time
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tests'))
from erp_check import R, section, serve          # noqa: E402  同一套起服务的写法
from erp_check import check as _check          # noqa: E402


def check(name, ok, detail=''):
    return _check(name, ok, '' if ok else str(detail)[:1500])


def main():
    if sys.stdout is not None:
        sys.stdout.reconfigure(encoding='utf-8')
    work = tempfile.mkdtemp(prefix='hm_kd_')
    data = os.path.join(work, 'data')
    os.makedirs(data)
    os.environ.update(HM_DATA=data, ERP_LOOP='0', MES_BACKUP_DIR=os.path.join(work, 'backups'), MOM_DEMO='0', MOM_LANG='zh')          # 空白库就够，起得快
    sys.path.insert(0, ROOT)
    import urllib.error
    import urllib.request

    import sqlalchemy as sa
    t_all = time.time()
    from smartmom import auth, db, seed
    db.init('sqlite:///' + os.path.join(data, 'mes.db').replace('\\', '/'))
    seed.run()
    with db.engine.begin() as c:
        db.insert(c, 'sys_user', {'username': 'admin', 'name': 'admin', 'roles': 'admin', 'active': True, 'password_hash': auth.hash_pw('honey123')}, raw=True)
        for code, name, tp in (('W-RAW', '原料仓', 'raw'), ('W-FG', '成品仓', 'fg'), ('W-SEMI', '半成品仓', 'semi')):
            db.insert(c, 'warehouse', {'code': code, 'name': name, 'wtype': tp}, raw=True)
    from smartmom.app import build_app
    from smartmom.erp import core, integration
    from smartmom.schema import ERP_TABLES, TABLES
    from smartmom.services.warehouse import move
    base_url = serve(build_app())
    from mocks import kingdee_mock
    KD = serve(kingdee_mock.build())

    def http(method, path, body=None, base=None):
        h = {'Content-Type': 'application/json', 'Accept-Language': 'zh-CN'}
        if not base and TOK:
            h['Authorization'] = 'Bearer ' + TOK[0]
        req = urllib.request.Request((base or base_url) + path, method=method, data=json.dumps(body).encode() if body is not None else None, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.status, json.loads(r.read() or b'null')
        except urllib.error.HTTPError as ex:
            b = ex.read()
            return ex.code, json.loads(b) if b[:1] in (b'{', b'[') else {'detail': b.decode('utf-8', 'replace')}
    TOK = []
    TOK.append(http('POST', '/api/login', {'username': 'admin', 'password': 'honey123'})[1]['token'])

    def get(ent, **kw):
        with db.engine.connect() as c:
            return db.get(c, ent, **kw)

    def lines(ent, rid):
        with db.engine.connect() as c:
            return core.lines_of(c, ent, rid)

    def act(ent, rid, a, body=None):
        return http('POST', f'/api/e/{ent}/{rid}/do/{a}', body or {})
    dt, et, lt = ERP_TABLES['erp_delivery'], ERP_TABLES['erp_event'], ERP_TABLES['erp_link']
    CFG = {'acct_id': 'MES_TEST', 'username': 'administrator', 'org': '100', 'dept': 'BM01'}
    PUSH = ['wo.completion', 'material.issued', 'delivery.posted', 'receipt.posted', 'return.received', 'supplier_return.shipped', 'stock.changed']

    def conn(password='kd@123', base=None, **cfg):
        return http('PUT', '/api/erp/connectors/kd', {'kind': 'kingdee', 'name': '金蝶云星空', 'base_url': base or KD + '/k3cloud', 'enabled': True,
                                                      'config': {**CFG, 'push': PUSH, 'wh_map': WH, **cfg}, 'secret': {'password': password}})

    def pull(*ents):
        r = http('POST', '/api/erp/connectors/kd/pull', {'entities': list(ents) or None})[1]
        return r.get('summary') or r

    def go():
        """收集事件、投递；还在等重试的也一起投。"""
        integration.collect()
        with db.engine.begin() as c:
            c.execute(dt.update().where(dt.c.status.in_(('retry', 'pending'))).values(next_try=integration.now() - timedelta(seconds=1)))
        return integration.dispatch()

    def last(event, code):
        with db.engine.connect() as c:
            r = c.execute(sa.select(dt).join(et, et.c.id == dt.c.event).where((et.c.event == event) & (et.c.doc_code == code) & (dt.c.channel == 'connector:kd')).order_by(dt.c.id.desc())).mappings().first()
        return dict(r) if r else {}

    def mock(path, body=None):
        return http('POST' if body is not None else 'GET', '/mock/' + path, body, base=KD)[1]

    def bills(form, starts=''):
        return [b for b in mock('state')['saved'] if b['form'] == form and b['number'].startswith(starts)]

    def kd(form, **where):
        w = {k.lower().replace('__', '.'): v for k, v in where.items()}
        return [r for r in mock(f'data/{form}')['rows'] if all(r.get(k) == v for k, v in w.items())]

    def sent(event, code):
        return last(event, code).get('status') == 'sent'
    with db.engine.connect() as c:
        whs = {w['wtype']: w for w in db.rows(c, 'warehouse')}
    WH = {'W-RAW': 'CK02', 'W-FG': 'CK01', 'W-SEMI': 'CK02'}
    raw, fg = whs['raw']['id'], whs['fg']['id']
    core.invalidate_mode()
    http('PUT', '/api/erp/mode', {'mode': 'external', 'owner': {'customer': 'erp'}})
    integration.collect()

    # ───────────────────────── A 登录、权限、体检 ─────────────────────────
    print(f'{time.time() - t_all:.0f}s', end='')
    section('A 登录、权限、体检')
    conn(password='wrong')
    r = http('POST', '/api/erp/connectors/kd/test', {})[1]
    check('密码错：说明原因', r.get('ok') is False and '用户名或密码错误' in r.get('error', ''), r)
    conn(username='limited')
    r = {x['name']: x for x in http('GET', '/api/erp/connectors/kd/check')[1]['items']}
    check('权限不够的用户：一次列全缺哪些权限', not r['登录']['ok'] and not r['单据权限']['ok'] and '生产入库单（查看、新增、提交、审核）' in r['单据权限']['detail']
          and '生产订单（查看、执行至开工）' in r['单据权限']['detail'], r)
    conn(wh_map={})
    r = {x['name']: x for x in http('GET', '/api/erp/connectors/kd/check')[1]['items']}
    check('体检：仓库没对应上 → 指出是哪个', r['登录']['ok'] and r['仓库对应']['ok'] is False and whs['fg']['code'] in r['仓库对应']['detail'], r['仓库对应'])
    conn()
    pull('material')
    r = {x['name']: x for x in http('GET', '/api/erp/connectors/kd/check')[1]['items']}
    check('体检：配好以后没有不通过的', all(x['ok'] is not False for x in r.values()), [x for x in r.values() if x['ok'] is False])
    check('体检不写任何数据', not mock('state')['saved'])

    # ───────────────────────── B 拉取 ─────────────────────────
    print(f'{time.time() - t_all:.0f}s', end='')
    section('B 拉取')
    mock('reset', {})
    sm = pull()
    n = {k: v['created'] + v['updated'] + v['unchanged'] for k, v in sm.items()}
    check('拉取数量：没审核的、禁用的物料，没审核的订单，没下达的生产订单都不要',
          n == {'material': 4, 'customer': 2, 'supplier': 1, 'bom': 2, 'sales_order': 1, 'purchase_order': 1, 'work_order': 2} and not any(v['error'] for v in sm.values()), sm)
    so, po, w1, w2 = get('sales_order', code='XSDD000101'), get('purchase_order', code='CGDD000201'), get('work_order', code='SCDD000301'), get('work_order', code='SCDD000301-2')
    sl, pl = lines('sales_order', so['id']), lines('purchase_order', po['id'])
    check('销售单位换成基本单位：10 打 × 4560 元 → 120 件 × 380 元', [(x['qty'], x['price']) for x in sl] == [(120, 380), (80, 380)], sl)
    check('采购单位换成基本单位：1 吨 × 3200 元 → 1000 kg × 3.2 元', [(x['qty'], x['price']) for x in pl] == [(1000, 3.2), (50, 18)], pl)
    m2 = get('material', code='KD-RM-002')
    check('批号管理、保质期带过来', m2['lot_ctrl'] and m2['shelf_days'] == 180 and not get('material', code='KD-RM-001')['lot_ctrl'], m2)
    with db.engine.connect() as c:
        bom = {(x['product'], x['component']): x['qty'] for x in db.rows(c, 'bom')}
    ids = {k: get('material', code=k)['id'] for k in ('KD-FG-001', 'KD-SF-001', 'KD-RM-001', 'KD-RM-002')}
    check('BOM 取版本号最大的一版；1/5 的用量算对', bom.get((ids['KD-FG-001'], ids['KD-SF-001'])) == 1 and abs(bom.get((ids['KD-SF-001'], ids['KD-RM-002']), 0) - 0.2) < 1e-9,
          {k: v for k, v in bom.items() if k[0] in ids.values()})
    check('一张生产订单两行 → 两张工单，物料、数量、未下达（由 MES 下达）', (w1['product'], w1['qty'], w2['product'], w2['qty']) == (ids['KD-FG-001'], 30, ids['KD-SF-001'], 30)
          and w1['status'] == w2['status'] == 'draft', [w1, w2])
    r = pull()
    check('再拉一次：全部没有变化', all(v['created'] == v['updated'] == v['error'] == 0 for v in r.values()), r)
    now = f'{integration.now():%Y-%m-%dT%H:%M:%S}'
    mock('set', {'form': 'BD_Customer', 'where': {'FNumber': 'KD-C002'}, 'values': {'FForbidStatus': 'B', 'FForbidDate': now}})
    mock('set', {'form': 'SAL_SaleOrder', 'where': {'FBillNo': 'XSDD000102'}, 'values': {'FDocumentStatus': 'C', 'FApproveDate': now, 'FCustId.FNumber': 'KD-C001'}})
    r = pull('customer', 'sales_order')
    check('增量：金蝶审核、禁用不改"修改时间"，照样能拉到', r['sales_order']['created'] == 1 and get('customer', code='KD-C002')['active'] is False, r)
    calls = [x for x in mock('state')['calls'] if x.startswith('query:BD_Customer')]
    check('增量查询确实发出去了', bool(calls))

    # ───────────────────────── C 回写 ─────────────────────────
    print(f'{time.time() - t_all:.0f}s', end='')
    section('C 回写')
    for w in (w1, w2):
        act('work_order', w['id'], 'release')
    integration.collect()
    integration.dispatch()

    def made(w, q):
        with db.engine.begin() as c:
            db.update(c, 'work_order', w['id'], {'qty_done': q, 'status': 'in_progress'}, raw=True)
        return go()

    def mo(e=710001):
        return kd('PRD_MO', FTreeEntity_FEntryId=e)[0]
    made(w1, 10)
    b = bills('PRD_INSTOCK')
    ent = b[0]['model']['FEntity'][0] if b else {}
    check('完工 → 生产入库单：已审核、关联生产订单那一行、金蝶订单的已入库数跟着变', len(b) == 1 and b[0]['status'] == 'C' and b[0]['number'] == 'SCDD000301-R10' and ent['FRealQty'] == 10
          and ent['FEntity_Link'][0]['FEntity_Link_FSId'] == 710001 and mo()['fstockinquaselauxqty'] == 10, [last('wo.completion', 'SCDD000301').get('last_error'), b])
    check('生产订单还没开工的，自动点开工', mo()['fstatus'] == '4')
    q = 10
    for op in ('Save', 'Submit', 'Audit'):
        q += 4
        mock('drop_next', {'op': op})
        made(w1, q)
        d1 = last('wo.completion', 'SCDD000301')
        go()
        d2 = last('wo.completion', 'SCDD000301')
        b = bills('PRD_INSTOCK', 'SCDD000301-R')
        check(f'{op} 做完了但回应丢了：先记待重试，重试后还是一张单、已审核', d1['status'] == 'retry' and d2['status'] == 'sent' and [x['number'] for x in b][-1] == f'SCDD000301-R{q}'
              and all(x['status'] == 'C' for x in b) and mo()['fstockinquaselauxqty'] == q, [d1['last_error'], d2['last_error'], [(x['number'], x['status']) for x in b]])
    n0 = len(bills('PRD_INSTOCK'))
    http('POST', '/api/erp/resync', {'doc_type': 'work_order', 'code': 'SCDD000301'})
    go()
    check('手动重新同步：不会重复入库', len(bills('PRD_INSTOCK')) == n0 and sent('wo.completion', 'SCDD000301'), last('wo.completion', 'SCDD000301'))
    made(w1, 40)
    d = last('wo.completion', 'SCDD000301')
    check('超过订单数量：金蝶拒绝，原因照抄出来', d['status'] == 'retry' and '不能超过上限' in d['last_error'], d)
    http('POST', f"/api/erp/deliveries/{d['id']}/close", {'note': '金蝶里已改'})
    check('标记"已手工处理"以后不再重试', last('wo.completion', 'SCDD000301')['status'] == 'closed' and go()['failed'] == 0)

    # 领料先到、采购入库后到
    lot, today = 'RM2-A', date.today()

    def issue(code, m, qty, kind='issue', lot_=None, w=None):
        with db.engine.begin() as c:
            if get('material', id=ids[m]) and core.stock_qty(c, ids[m], raw) >= qty:
                move(c, 'in' if kind == 'return' else 'out', ids[m], qty, raw, lot=lot_, who='测试', reason='领料')
            db.insert(c, 'material_issue', {'code': code, 'kind': kind, 'work_order': (w or w2)['id'], 'material': ids[m], 'qty': qty, 'warehouse': raw, 'lot': lot_, 'time': db.clock.now()}, raw=True)
        go()
    issue('LL-1', 'KD-RM-002', 4, lot_=lot)
    d = last('material.issued', 'LL-1')
    check('金蝶库存不够：说出缺哪个物料、哪个仓、哪个批号、差多少', d['status'] == 'retry' and all(x in d['last_error'] for x in ('KD-RM-002', 'CK02', lot, '要出 4', '只有 0')), d['last_error'])
    r = http('POST', f"/api/purchase/orders/{po['id']}/receipt", {})[1]
    rc = get('purchase_receipt', id=r['id'])
    with db.engine.begin() as c:
        for x in core.lines_of(c, 'purchase_receipt', rc['id']):
            db.update(c, 'receipt_line', x['id'], {'qty': 600 if x['material'] == ids['KD-RM-001'] else 30, 'lot': None if x['material'] == ids['KD-RM-001'] else lot}, raw=True)
        for m in ('KD-RM-001', 'KD-RM-002'):          # 免检，直接入库
            if 'need_iqc' in TABLES['material'].c:
                db.update(c, 'material', ids[m], {'need_iqc': False}, raw=True)
    act('purchase_receipt', rc['id'], 'post')
    for x in lines('purchase_receipt', rc['id']):
        if x.get('insp_record'):
            with db.engine.begin() as c:
                db.update(c, 'insp_record', x['insp_record'], {'result': 'pass'}, raw=True)
    if get('purchase_receipt', id=rc['id'])['status'] != 'done':
        act('purchase_receipt', rc['id'], 'settle')
    go()
    go()
    b = bills('STK_InStock')
    es = b[0]['model']['FInStockEntry'] if b else [{}, {}]
    check('采购收货 → 采购入库单：600 kg 折成 0.6 吨计价，批号带上，订单已入库数跟着变', sent('receipt.posted', rc['code']) and es[0]['FRealQty'] == 600 and abs(es[0]['FPriceUnitQty'] - 0.6) < 1e-9
          and es[0]['FPriceUnitID']['FNumber'] == 'Ton' and es[1]['FLot']['FNumber'] == lot and kd('PUR_PurchaseOrder', FPOOrderEntry_FEntryID=610001)[0]['fbasestockinqty'] == 600,
          [last('receipt.posted', rc['code']), es])
    p = bills('PRD_PickMtrl')
    check('库存到了以后，刚才的领料自动补传；生产日期照金蝶库存里的', sent('material.issued', 'LL-1') and p[0]['status'] == 'C' and p[0]['model']['FEntity'][0].get('FProduceDate') == es[1].get('FProduceDate'),
          last('material.issued', 'LL-1'))
    with db.engine.begin() as c:
        move(c, 'out', ids['KD-RM-002'], 4, raw, lot=lot, who='测试', reason='LL-1')
    issue('LL-2', 'KD-RM-002', 5, lot_=lot)
    p2, f2 = bills('PRD_PickMtrl', 'LL-2'), bills('PRD_FeedMtrl', 'LL-2')
    check('超领：应领范围内走领料单，多出来的走补料单', p2 and f2 and p2[0]['model']['FEntity'][0]['FActualQty'] == 2 and f2[0]['model']['FEntity'][0]['FActualQty'] == 3, [last('material.issued', 'LL-2'), p2, f2])
    issue('LL-3', 'KD-RM-002', 1, 'return', lot)
    t3 = bills('PRD_ReturnMtrl')
    check('退料 → 生产退料单，关联用料清单', t3 and t3[0]['status'] == 'C' and t3[0]['model']['FEntity'][0]['FEntity_Link'][0]['FEntity_Link_FSId'] == 810003, last('material.issued', 'LL-3'))
    issue('LL-4', 'KD-RM-002', 99, 'return', lot)
    check('退得比领的多：报出来', '超过金蝶已领的数量' in (last('material.issued', 'LL-4').get('last_error') or ''), last('material.issued', 'LL-4'))
    http('POST', f"/api/erp/deliveries/{last('material.issued', 'LL-4')['id']}/close", {})
    issue('LL-5', 'KD-RM-001', 1, w=w1)
    check('用料清单里没有的料：指出生产订单和物料', all(x in (last('material.issued', 'LL-5').get('last_error') or '') for x in ('SCDD000301', 'KD-RM-001', '用料清单')), last('material.issued', 'LL-5'))
    http('POST', f"/api/erp/deliveries/{last('material.issued', 'LL-5')['id']}/close", {})

    # 发货、退货、退供
    with db.engine.begin() as c:
        move(c, 'in', ids['KD-FG-001'], 60, fg, who='测试', reason='期初')
    mock('set', {'form': 'STK_Inventory', 'where': {'FMaterialId.FNumber': 'KD-FG-001'}, 'values': {'FBaseQty': 60}})
    r = http('POST', f"/api/sales/orders/{so['id']}/delivery", {'lines': {str(sl[0]['id']): 24, str(sl[1]['id']): 6}})[1]
    dv = get('delivery_order', id=r['id'])
    mock('expire', {})
    pr = act('delivery_order', dv['id'], 'post')
    go()
    b = bills('SAL_OUTSTOCK')
    es = b[0]['model']['FEntity'] if b else [{}, {}]
    check('发货 → 销售出库单：同一个物料两行各对各的订单行，24 件折成 2 打计价，会话丢了自动重登', sent('delivery.posted', dv['code']) and [x['FEntity_Link'][0]['FEntity_Link_FSId'] for x in es] == [510001, 510002]
          and es[0]['FPriceUnitQty'] == 2 and es[0]['FPriceUnitId']['FNumber'] == 'Da' and [r['fbasestockoutqty'] for r in kd('SAL_SaleOrder', FBillNo='XSDD000101')] == [24, 6],
          [pr, last('delivery.posted', dv['code']), es])
    dl = lines('delivery_order', dv['id'])
    r = http('POST', '/api/erp/doc/sales_return', {'delivery_order': dv['id'], 'disposition': 'restock', 'reason': '测试', 'lines': [{'delivery_line': dl[0]['id'], 'qty': 2}]})[1]
    act('sales_return', r['id'], 'receive')
    go()
    b = bills('SAL_RETURNSTOCK')
    check('销售退货 → 销售退货单，关联原来的出库单', b and b[0]['status'] == 'C' and b[0]['model']['FEntity'][0]['FSrcBillNo'] == dv['code'], last('return.received', get('sales_return', id=r['id'])['code']))
    r = http('POST', '/api/erp/doc/supplier_return', {'purchase_receipt': rc['id'], 'supplier': rc['supplier'], 'kind': 'stock', 'warehouse': raw,
                                                      'lines': [{'material': ids['KD-RM-002'], 'qty': 2, 'price': 18, 'lot': lot}]})[1]
    pr = act('supplier_return', r['id'], 'ship')
    go()
    b = bills('PUR_MRB')
    check('退供应商 → 采购退料单，关联原来的入库单', b and b[0]['status'] == 'C' and b[0]['model']['FPURMRBENTRY'][0]['FSRCBillNo'] == rc['code'], [pr, last('supplier_return.shipped', get('supplier_return', id=r['id'])['code'])])
    check('默认不拿库存差额过账', not bills('STK_MISCELLANEOUS') and not bills('STK_MisDelivery'))
    r = http('GET', '/api/erp/connectors/kd/stock_compare')[1]
    check('库存对账：只有手工关掉、没传过去的那张领料（1 kg）对不上', [(x['material'], x['diff']) for x in r['items']] == [('KD-RM-001', -1)] and r['waiting'] == 0, r)

    # ───────────────────────── D 按入库单过账 ─────────────────────────
    print(f'{time.time() - t_all:.0f}s', end='')
    section('D 按入库单过账（wo.stocked）')
    conn(push=['wo.completion', 'wo.stocked'])
    n0 = len(bills('PRD_INSTOCK'))
    with db.engine.begin() as c:
        db.update(c, 'work_order', w2['id'], {'qty_done': 12, 'status': 'in_progress'}, raw=True)
        for o in db.rows(c, 'wo_op', work_order=w2['id']):
            db.update(c, 'wo_op', o['id'], {'qty_good': 12}, raw=True)
    go()
    check('只报完工、没办入库：不写金蝶', len(bills('PRD_INSTOCK')) == n0)
    r = http('POST', '/api/e/wms_request', {'kind': 'gr', 'work_order': w2['id'], 'qty': 8, 'warehouse': fg})[1]
    x = act('wms_request', r['id'], 'execute')
    go()
    rq = get('wms_request', id=r['id'])
    b = bills('PRD_INSTOCK', rq['code'])
    check('办了入库：一张入库申请一张生产入库单', x[0] == 200 and b and b[0]['status'] == 'C' and b[0]['model']['FEntity'][0]['FRealQty'] == 8 and b[0]['model']['FEntity'][0]['FMoEntrySeq'] == 2,
          [x, last('wo.stocked', rq['code'])])

    # ───────────────────────── MES 自己建的工单 ─────────────────────────
    with db.engine.begin() as c:
        wid = db.insert(c, 'work_order', {'code': 'WO-MES-1', 'product': ids['KD-FG-001'], 'qty': 10, 'qty_done': 0, 'qty_scrap': 0, 'status': 'released'}, raw=True)
    wm = get('work_order', id=wid)
    conn(push=['wo.completion', 'material.issued'])
    go()
    made(wm, 3)
    d = last('wo.completion', 'WO-MES-1')
    check('工单不是金蝶来的：默认停住，说明怎么办', d['status'] == 'retry' and '找不到生产订单 WO-MES-1' in d['last_error'] and 'without_order' in d['last_error'], d)
    conn(push=['wo.completion', 'material.issued'], without_order='simple')
    go()
    issue('LL-9', 'KD-RM-001', 2, w=wm)
    check('没买金蝶生产模块的用法：走简单生产入库单、简单生产领料单', [b['status'] for b in bills('SP_InStock', 'WO-MES-1-R3') + bills('SP_PickMtrl', 'LL-9')] == ['C', 'C'],
          [last('wo.completion', 'WO-MES-1'), last('material.issued', 'LL-9')])
    conn(push=['wo.completion'], without_order='skip')
    made(wm, 4)
    check('配成跳过：不写、也不算失败', sent('wo.completion', 'WO-MES-1') and len(bills('SP_InStock')) == 1, last('wo.completion', 'WO-MES-1'))

    # ───────────────────────── E 故障 ─────────────────────────
    print(f'{time.time() - t_all:.0f}s', end='')
    section('E 故障')
    conn(base='http://127.0.0.1:9/k3cloud', push=['wo.completion'])
    made(w2, 13)
    made(w2, 14)
    d = last('wo.completion', 'SCDD000301-2')
    check('金蝶连不上：等着，不算失败次数', d['status'] in ('retry', 'pending') and not d['attempts'], d)
    r = http('POST', '/api/erp/connectors/kd/pull', {})[1]
    check('连不上时拉取：第一项报错就停，不逐项等超时', len(r['summary']) == 1 and r['status'] == 'error', r)
    conn(push=['wo.completion'])
    go()
    go()
    check('恢复以后按顺序补传，一张不少一张不多', [x['number'] for x in bills('PRD_INSTOCK', 'SCDD000301-2-R')] == ['SCDD000301-2-R13', 'SCDD000301-2-R14'], [x['number'] for x in bills('PRD_INSTOCK')])
    mock('fail_next', {'n': 1})
    made(w2, 15)
    d = last('wo.completion', 'SCDD000301-2')
    check('金蝶明确报错：记原因、待重试', d['status'] == 'retry' and '繁忙' in d['last_error'] and d['attempts'] == 1, d)
    go()
    check('重试成功', sent('wo.completion', 'SCDD000301-2'))
    conn(push=['wo.completion'], auto_audit='submit')
    made(w2, 16)
    check('只提交、由金蝶审批流去审', bills('PRD_INSTOCK', 'SCDD000301-2-R16')[0]['status'] == 'B')
    conn(push=['stock.changed'], stock_mode='adjust')
    with db.engine.begin() as c:
        move(c, 'in', ids['KD-RM-001'], 5, raw, who='测试', reason='盘盈')
        move(c, 'in', ids['KD-RM-002'], 1, raw, lot='X', who='测试', reason='盘盈')
    go()
    b = bills('STK_MISCELLANEOUS')
    check('开了库存校准：普通物料按差额写其他入库，批号物料不动', len(b) == 1 and [(x['FMATERIALID']['FNumber'], x['FQty']) for x in b[0]['model']['FEntity']] == [('KD-RM-001', 4)], b)          # 盘盈 5，再减掉上面没传的 1

    with db.engine.begin() as c:
        move(c, 'out', ids['KD-RM-001'], 6, raw, who='测试', reason='盘亏')
    go()
    b = bills('STK_MisDelivery')
    check('盘亏 → 其他出库', len(b) == 1 and b[0]['status'] == 'C' and b[0]['model']['FEntity'][0]['FQty'] == 6, b)

    # ───────────────────────── F 金蝶那边结束了 ─────────────────────────
    print(f'{time.time() - t_all:.0f}s', end='')
    section('F 金蝶那边关闭、作废、换账套')
    conn(push=[])
    mock('set', {'form': 'SAL_SaleOrder', 'where': {'FBillNo': 'XSDD000102'}, 'values': {'FCloseStatus': 'B', 'FModifyDate': now}})
    mock('set', {'form': 'PRD_MO', 'where': {'FTreeEntity_FEntryId': 710001}, 'values': {'FStatus': '6'}})
    pull('sales_order', 'work_order')
    check('订单关闭、生产订单结案 → MES 跟着结束，别的不动', get('sales_order', code='XSDD000102')['status'] in ('closed', 'cancelled') and get('work_order', code='SCDD000301')['status'] not in ('draft', 'released', 'in_progress')
          and get('work_order', code='SCDD000301-2')['status'] == 'in_progress', [get('sales_order', code='XSDD000102')['status'], get('work_order', code='SCDD000301')['status']])
    mock('data/PRD_MO', {'rows': [{**r, 'FBillNo': f'SCDD00031{i}', 'ftreeentity_fentryid': 720000 + i, 'fid': 720000 + i, 'ftreeentity_fseq': 1, 'fbillno': f'SCDD00031{i}', 'fstatus': '3'} for i in range(3)
                                  for r in kd('PRD_MO', FTreeEntity_FEntryId=710003)]})
    pull('work_order')
    mock('set', {'form': 'PRD_MO', 'where': {}, 'values': {'FTreeEntity_FEntryId': 1, 'FStatus': '1'}})
    r = pull('work_order')['work_order']
    check('一张都找不到：当成换了账套，不把 MES 的工单全取消', r['error'] == 1 and '换了账套' in str(r['errors']) and all(get('work_order', code=f'SCDD00031{i}')['status'] == 'draft' for i in range(3)), r)

    print(f'\n共 {len(R)} 项，通过 {sum(R)} 项，失败 {len(R) - sum(R)} 项；用时 {time.time() - t_all:.0f} 秒', flush=True)
    db.engine.dispose()
    if all(R):
        shutil.rmtree(work, ignore_errors=True)
    os._exit(0 if all(R) else 1)


if __name__ == '__main__':
    main()
