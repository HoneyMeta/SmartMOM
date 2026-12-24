"""ERP 对接器：从 ERP 拉物料、客户、供应商、BOM、订单、生产订单进 MES，把完工入库、领料、销售出库、采购入库推回 ERP。

- 金蝶云星空：`kingdee.py`，在真实的星空 9.2 账套上逐项验证过。
- 用友 U8 OpenAPI / YonSuite OpenAPI：本文件里的样例，**只对着 tests/mocks/ 里的模拟服务验证过**
  （接口路径、认证、报文结构按公开文档整理，见 docs/dev/erp.md「对接器」），上线前要在客户的测试账套上逐项核对。

表单标识 / 字段键 / 接口路径因版本和客户二开会不同，都可以在对接配置（erp_connector.config）里覆盖，不用改代码。"""
from ..i18n import _tr
import base64
import hashlib
import hmac
import time
import urllib.parse
import uuid
from collections import defaultdict
from datetime import datetime, timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException

from .. import audit, compat, db
from ..perms import require
from ..schema import ERP_TABLES, TABLES
from .connbase import Base, ConnDown, ConnError          # noqa: F401  ConnDown / ConnError 给 integration.dispatch 用
from .kingdee import Kingdee

router = APIRouter()
T = ERP_TABLES
KINDS = {'kingdee': '金蝶云星空 WebAPI', 'yonyou_u8': '用友 U8 OpenAPI', 'yonsuite': '用友 YonSuite OpenAPI'}
DEFAULT_PUSH = ['wo.completion', 'delivery.posted', 'receipt.posted', 'stock.changed']
DEFAULT_PULL = ['material', 'customer', 'supplier', 'bom', 'sales_order']


# ───────────────── 用友 U8 OpenAPI ─────────────────
class YonyouU8(Base):
    """用友 U8 OpenAPI（U8+ 开放平台）：
    令牌   GET {base}/system/token?from_account=&app_key=&app_secret=   → {errcode:"0", token:{id, expiresIn}}
    查询   GET {base}/api/<对象>/batch_get?from_account=&to_account=&app_key=&token=&page_index=&rows_per_page=   → {errcode:"0", page_count, <对象>:[…]}
    新增   POST {base}/api/<对象>/add?…&biz_id=<唯一号>   {<对象>: {…}}   → {errcode:"0", id, tradeid}"""
    kind = 'yonyou_u8'
    ENDPOINTS = {'token': 'system/token', 'get': 'api/{obj}/batch_get', 'add': 'api/{obj}/add'}
    OBJ = {'material': 'inventory', 'customer': 'customer', 'supplier': 'vendor', 'bom': 'bom', 'sales_order': 'saleorder', 'completion': 'productin',
           'delivery': 'saleout', 'receipt': 'purchasein', 'stock': 'currentstock', 'other_in': 'otherin', 'other_out': 'otherout'}

    def _token(self):
        tok = getattr(self, '_tok', None)
        if tok and tok[1] > time.time() + 60:
            return tok[0]
        q = urllib.parse.urlencode({'from_account': self.cfg.get('from_account'), 'app_key': self.cfg.get('app_key'), 'app_secret': self.sec.get('app_secret')})
        j = self.http('GET', f"{self.base}/{self.ep('token')}?{q}")
        if str(j.get('errcode')) != '0':
            raise ConnError(_tr('用友 U8 取令牌失败：{v}', v=j.get('errmsg') or j))
        self._tok = (j['token']['id'], time.time() + int(j['token'].get('expiresIn') or 7200))
        return self._tok[0]

    def _q(self, **kw):
        return urllib.parse.urlencode({'from_account': self.cfg.get('from_account'), 'to_account': self.cfg.get('to_account'), 'app_key': self.cfg.get('app_key'),
                                       'token': self._token(), **({'ds_sequence': self.cfg['ds_sequence']} if self.cfg.get('ds_sequence') else {}), **kw})

    def obj(self, what):
        return (self.cfg.get('objects') or {}).get(what) or self.OBJ[what]

    def batch(self, what, **kw):
        o = self.obj(what)
        rows, page = [], 1
        while True:
            j = self.http('GET', f"{self.base}/{self.ep('get').format(obj=o)}?{self._q(page_index=page, rows_per_page=100, **kw)}")
            if str(j.get('errcode')) != '0':
                raise ConnError(_tr('用友 U8 查询 {o} 失败：{v}', o=o, v=j.get('errmsg') or j))
            rows += j.get(o) or []
            if page >= int(j.get('page_count') or 1):
                break
            page += 1
        return rows

    def add(self, what, payload):
        o = self.obj(what)
        j = self.http('POST', f"{self.base}/{self.ep('add').format(obj=o)}?{self._q(biz_id=uuid.uuid4().hex)}", {o: payload})
        if str(j.get('errcode')) != '0':
            raise ConnError(_tr('用友 U8 新增 {o} 失败：{v}', o=o, v=j.get('errmsg') or j))
        return {'object': o, 'id': j.get('id'), 'tradeid': j.get('tradeid')}

    def test(self):
        self._tok = None
        return {'ok': bool(self._token()), 'account': self.cfg.get('to_account')}

    def pull(self, entity, since=None):
        kw = {'ts_begin': f'{since:%Y-%m-%d %H:%M:%S}'} if since and entity != 'bom' else {}
        rows = self.batch(entity, **kw)
        if entity == 'material':
            return [{'code': r['code'], 'name': r['name'], 'spec': r.get('specs') or '', 'unit': r.get('main_measure_name') or r.get('main_measure') or _tr('件'),
                     'mtype': 'fg' if str(r.get('bself')).lower() in ('1', 'true') else 'raw'} for r in rows]
        if entity == 'customer':
            return [{'code': r['code'], 'name': r['name'], 'short_name': r.get('abbrname') or '', 'tax_no': r.get('taxregcode') or ''} for r in rows]
        if entity == 'supplier':
            return [{'code': r['code'], 'name': r['name'], 'short_name': r.get('abbrname') or ''} for r in rows]
        if entity == 'bom':
            return [{'code': r['parentcode'], 'product': r['parentcode'], 'items': [{'component': e['childcode'], 'qty': float(e.get('baseqtyn') or e.get('qty') or 0),
                                                                                    'base_qty': float(e.get('baseqtyd') or 1)} for e in r.get('entry') or []]} for r in rows]
        if entity == 'sales_order':
            return [{'code': r['code'], 'order_date': str(r.get('date'))[:10], 'customer': r['custcode'],
                     'lines': [{'seq': (i + 1) * 10, 'material': e['inventorycode'], 'qty': float(e['quantity']), 'price': e.get('unitprice'),
                                'tax_rate': e.get('taxrate'), 'due': str(e.get('dpredate') or '')[:10] or None} for i, e in enumerate(r.get('entry') or [])]}
                    for r in rows]
        raise ConnError(_tr('用友 U8 对接器不支持拉取 {entity}', entity=entity))

    def push_completion(self, p, ev):
        return self.add('completion', {'date': p.get('time', '')[:10], 'warehousecode': self.wh(p.get('warehouse')), 'memory': _tr('MES 完工 {get}', get=p.get('work_order')),
                                       'entry': [{'inventorycode': p['product'], 'quantity': p['qty'], 'mocode': (p.get('ext') or {}).get('code') or p.get('work_order')}]})

    def push_delivery(self, p, ev):
        return self.add('delivery', {'date': p['date'], 'custcode': p['customer'], 'warehousecode': self.wh(p['lines'][0].get('warehouse')) if p['lines'] else '',
                                     'memory': _tr('MES 发货 {code}', code=p['code']),
                                     'entry': [{'inventorycode': ln['material'], 'quantity': ln['qty'], 'socode': p.get('sales_order'), 'unitprice': ln.get('price'),
                                                'taxrate': ln.get('tax_rate'), 'batch': ln.get('lot') or ''} for ln in p['lines']]})

    def push_receipt(self, p, ev):
        return self.add('receipt', {'date': p['date'], 'vencode': p['supplier'], 'warehousecode': self.wh(p['lines'][0].get('warehouse')) if p['lines'] else '',
                                    'entry': [{'inventorycode': ln['material'], 'quantity': ln.get('accepted') or 0, 'pocode': p.get('purchase_order'), 'batch': ln.get('lot') or ''}
                                              for ln in p['lines'] if (ln.get('accepted') or 0) > 0]})

    def push_stock(self, p, ev):
        if self.cfg.get('stock_mode') == 'none':
            return {'skipped': 'stock_mode=none'}
        have = defaultdict(float)
        for r in self.batch('stock'):
            have[(r['invcode'], r['whcode'])] += float(r.get('iquantity') or 0)
        res = {'diffs': 0}
        by = defaultdict(list)
        for it in p.get('items') or []:
            k = (it['material'], self.wh(it['warehouse']))
            diff = round(float(it['qty']) - have.get(k, 0.0), 6)
            if abs(diff) > 1e-6:
                by[('other_in' if diff > 0 else 'other_out', k[1])].append({'inventorycode': k[0], 'quantity': abs(diff)})
        for (what, wh), entry in by.items():
            res[f'{what}:{wh}'] = self.add(what, {'date': str(datetime.now().date()), 'warehousecode': wh, 'memory': _tr('MES 库存校准 {doc_code}', doc_code=ev['doc_code']), 'entry': entry})
            res['diffs'] += len(entry)
        return res


# ───────────────── 用友 YonSuite OpenAPI ─────────────────
class YonSuite(Base):
    """用友 YonSuite（YonBIP）开放平台：
    令牌   GET {base}/iuap-api-auth/open-auth/selfAppAuth/getAccessToken?appKey=&timestamp=&signature=
           signature = URLEncode(Base64(HmacSHA256("appKey" + appKey + "timestamp" + timestamp, appSecret)))   → {code:"00000", data:{access_token, expire}}
    调用   {base}/iuap-api-gateway<路径>?access_token=…   列表 POST {pageIndex, pageSize} → {code:"200", data:{recordList, pageCount}}；保存 POST {data:{…}} → {code:"200"}"""
    kind = 'yonsuite'
    ENDPOINTS = {'token': 'iuap-api-auth/open-auth/selfAppAuth/getAccessToken', 'gateway': 'iuap-api-gateway',
                 'material': '/yonbip/digitalModel/product/list', 'customer': '/yonbip/digitalModel/merchant/list', 'supplier': '/yonbip/digitalModel/vendor/list',
                 'sales_order': '/yonbip/sd/voucherorder/list', 'bom': '/yonbip/mfg/bom/list', 'completion': '/yonbip/scm/storeprorecord/save',
                 'delivery': '/yonbip/scm/salesout/save', 'receipt': '/yonbip/scm/purinrecord/save', 'stock': '/yonbip/scm/stock/QueryCurrentStocksByCondition',
                 'other_in': '/yonbip/scm/othinrecord/save', 'other_out': '/yonbip/scm/othoutrecord/save'}

    @staticmethod
    def signature(app_key, ts, secret):
        raw = hmac.new(secret.encode(), f'appKey{app_key}timestamp{ts}'.encode(), hashlib.sha256).digest()
        return base64.b64encode(raw).decode()

    def _token(self):
        tok = getattr(self, '_tok', None)
        if tok and tok[1] > time.time() + 60:
            return tok[0]
        ts = str(int(time.time() * 1000))
        sig = self.signature(self.cfg.get('app_key') or '', ts, self.sec.get('app_secret') or '')
        q = urllib.parse.urlencode({'appKey': self.cfg.get('app_key'), 'timestamp': ts, 'signature': sig})
        j = self.http('GET', f"{self.base}/{self.ep('token')}?{q}")
        if str(j.get('code')) != '00000':
            raise ConnError(_tr('YonSuite 取令牌失败：{v}', v=j.get('message') or j))
        self._tok = (j['data']['access_token'], time.time() + int(j['data'].get('expire') or 7200))
        return self._tok[0]

    def call(self, key, body):
        url = f"{self.base}/{self.ep('gateway')}{self.ep(key)}?access_token={urllib.parse.quote(self._token())}"
        j = self.http('POST', url, body)
        if str(j.get('code')) != '200':
            raise ConnError(_tr('YonSuite {ep} 失败：{v}', ep=self.ep(key), v=j.get('message') or j))
        return j.get('data')

    def lst(self, key, extra=None):
        rows, page = [], 1
        while True:
            d = self.call(key, {'pageIndex': page, 'pageSize': 100, **(extra or {})}) or {}
            rows += d.get('recordList') or []
            if page >= int(d.get('pageCount') or 1):
                break
            page += 1
        return rows

    def test(self):
        self._tok = None
        return {'ok': bool(self._token())}

    def pull(self, entity, since=None):
        extra = {'pubts': f'{since:%Y-%m-%d %H:%M:%S}'} if since else None
        rows = self.lst(entity, extra)
        if entity == 'material':
            return [{'ext_id': str(r.get('id')), 'code': r['code'], 'name': r['name'] if isinstance(r['name'], str) else (r['name'] or {}).get('simplifiedName'),
                     'spec': r.get('modelDescription') or '', 'unit': r.get('unit_Name') or r.get('unitName') or _tr('件'),
                     'mtype': {'1': 'raw', '2': 'fg', '3': 'semi'}.get(str(r.get('materialType') or ''), 'raw')} for r in rows]
        if entity == 'customer':
            return [{'ext_id': str(r.get('id')), 'code': r['code'], 'name': r['name'] if isinstance(r['name'], str) else (r['name'] or {}).get('simplifiedName'),
                     'short_name': r.get('shortname') or ''} for r in rows]
        if entity == 'supplier':
            return [{'ext_id': str(r.get('id')), 'code': r['code'], 'name': r['name'] if isinstance(r['name'], str) else (r['name'] or {}).get('simplifiedName')}
                    for r in rows]
        if entity == 'sales_order':
            return [{'ext_id': str(r.get('id')), 'code': r['code'], 'order_date': str(r.get('vouchdate'))[:10], 'customer': r.get('agentId_code') or r.get('agentCode'),
                     'lines': [{'seq': (i + 1) * 10, 'material': e['productCode'], 'qty': float(e['qty']), 'price': e.get('oriUnitPrice'), 'tax_rate': e.get('taxRate'),
                                'due': str(e.get('hopeReceiveDate') or '')[:10] or None} for i, e in enumerate(r.get('orderDetails') or [])]} for r in rows]
        if entity == 'bom':
            return [{'code': r['productCode'], 'product': r['productCode'], 'items': [{'component': e['productCode'], 'qty': float(e.get('numeratorQuantity') or 0),
                                                                                     'base_qty': float(e.get('denominatorQuantity') or 1)} for e in r.get('bomComponents') or []]}
                    for r in rows]
        raise ConnError(_tr('YonSuite 对接器不支持拉取 {entity}', entity=entity))

    def _org(self):
        return self.cfg.get('org') or 'ORG001'

    def push_completion(self, p, ev):
        d = self.call('completion', {'data': {'org': self._org(), 'vouchdate': p.get('time', '')[:10], 'warehouse_code': self.wh(p.get('warehouse')), '_status': 'Insert',
                                               'memo': _tr('MES 完工 {get}', get=p.get('work_order')),
                                               'storeProRecords': [{'product_code': p['product'], 'qty': p['qty'], 'srcBillNO': p.get('work_order'), '_status': 'Insert'}]}})
        return {'id': (d or {}).get('id'), 'code': (d or {}).get('code')}

    def push_delivery(self, p, ev):
        d = self.call('delivery', {'data': {'salesOrg': self._org(), 'vouchdate': p['date'], 'cust_code': p['customer'], '_status': 'Insert', 'memo': _tr('MES 发货 {code}', code=p['code']),
                                             'details': [{'product_code': ln['material'], 'qty': ln['qty'], 'warehouse_code': self.wh(ln.get('warehouse')),
                                                          'srcBillNO': p.get('sales_order'), 'oriTaxUnitPrice': round((ln.get('price') or 0) * (1 + (ln.get('tax_rate') or 0) / 100), 6),
                                                          'taxRate': ln.get('tax_rate'), 'batchno': ln.get('lot') or '', '_status': 'Insert'} for ln in p['lines']]}})
        return {'id': (d or {}).get('id'), 'code': (d or {}).get('code')}

    def push_receipt(self, p, ev):
        d = self.call('receipt', {'data': {'org': self._org(), 'vouchdate': p['date'], 'vendor_code': p['supplier'], '_status': 'Insert',
                                            'purInRecords': [{'product_code': ln['material'], 'qty': ln.get('accepted') or 0, 'warehouse_code': self.wh(ln.get('warehouse')),
                                                              'srcBillNO': p.get('purchase_order'), '_status': 'Insert'} for ln in p['lines'] if (ln.get('accepted') or 0) > 0]}})
        return {'id': (d or {}).get('id')}

    def push_stock(self, p, ev):
        if self.cfg.get('stock_mode') == 'none':
            return {'skipped': 'stock_mode=none'}
        have = defaultdict(float)
        for r in self.call('stock', {'org': self._org()}) or []:
            have[(r.get('product_code'), r.get('warehouse_code'))] += float(r.get('currentqty') or 0)
        ins, outs = [], []
        for it in p.get('items') or []:
            k = (it['material'], self.wh(it['warehouse']))
            diff = round(float(it['qty']) - have.get(k, 0.0), 6)
            if abs(diff) > 1e-6:
                (ins if diff > 0 else outs).append({'product_code': k[0], 'qty': abs(diff), 'warehouse_code': k[1], '_status': 'Insert'})
        res = {'diffs': len(ins) + len(outs)}
        if ins:
            res['in'] = self.call('other_in', {'data': {'org': self._org(), 'vouchdate': str(datetime.now().date()), '_status': 'Insert', 'othInRecords': ins}})
        if outs:
            res['out'] = self.call('other_out', {'data': {'org': self._org(), 'vouchdate': str(datetime.now().date()), '_status': 'Insert', 'othOutRecords': outs}})
        return res


CLASSES = {'kingdee': Kingdee, 'yonyou_u8': YonyouU8, 'yonsuite': YonSuite}


def _row(c, code):
    r = c.execute(sa.select(T['erp_connector']).where(T['erp_connector'].c.code == code)).mappings().first()
    if not r:
        raise HTTPException(404, _tr('没有对接器 {code}', code=code))
    return dict(r)


def instance(row):
    cls = CLASSES.get(row.get('kind'))
    if not cls:
        raise HTTPException(400, _tr('对接器类型 {get} 不支持', get=row.get('kind')))
    return cls(row)


def push_events(row) -> set:
    """这个对接器回传哪些业务事件。生产入库有两种来源：wo.completion（报工完工就入库）和 wo.stocked（MES 里办了生产入库才入库），
    两个都选会入两遍，以 wo.stocked 为准。"""
    cfg = row.get('config') or {}
    evs = set(cfg.get('push') or DEFAULT_PUSH)
    if 'wo.stocked' in evs:
        evs.discard('wo.completion')
    if row.get('kind') == 'kingdee' and cfg.get('stock_mode') != 'adjust':          # 金蝶的库存默认只对账、不过账，不用排队
        evs.discard('stock.changed')
    return evs


def push(code, ev):
    with db.engine.connect() as c:
        row = _row(c, code)
    return instance(row).push(ev)


def alive(code) -> bool:
    """出错以后判断是整个系统连不上（True = 还活着，只是这一张单据出错）。"""
    try:
        with db.engine.connect() as c:
            conn = instance(_row(c, code))
        conn.timeout = min(conn.timeout, 30)
        conn.test()
        return True
    except ConnDown:
        return False
    except Exception:          # noqa: BLE001  能回应，只是拒绝了
        return True


# ───────────────── 拉取 ─────────────────
PULL_ORDER = ['material', 'customer', 'supplier', 'bom', 'sales_order', 'purchase_order', 'work_order']
DONE = {'sales_order': ('closed', 'cancelled'), 'purchase_order': ('closed', 'cancelled'), 'work_order': ('completed', 'closed', 'cancelled')}
FULL_HOURS = 24          # 增量拉取时，隔这么久做一次全量（BOM 行到生效日、对方直接改库这类改动，修改时间上看不出来）


def _mark(c, code, ent, kind='mark'):
    v = c.execute(sa.select(T['erp_postback'].c.value).where(T['erp_postback'].c.key == f'pull:{code}:{ent}:{kind}')).scalar()
    return datetime(1970, 1, 1) + timedelta(seconds=float(v)) if v else None


def _set_mark(c, code, ent, when, kind='mark'):
    compat.upsert(c, T['erp_postback'], [{'key': f'pull:{code}:{ent}:{kind}', 'value': (when - datetime(1970, 1, 1)).total_seconds(), 'updated_at': db.clock_wall()}], keys=['key'])


def _open_docs(c, conn, ent):
    """已经从 ERP 拉进来、MES 里还没结束的单据：[(ERP 内码, 单号)]，拿去问 ERP 是不是关了 / 取消了 / 删了。"""
    lt, t = T['erp_link'], TABLES[ent]
    return [(r.ext_id, r.ext_code) for r in c.execute(sa.select(lt.c.ext_id, lt.c.ext_code).join(t, t.c.id == lt.c.local_id).where(
        (lt.c.entity == ent) & (lt.c.system == conn.kind) & t.c.status.notin_(DONE[ent])))]


def pull(code, entities=None, force=False, user=None):
    """从 ERP 拉取（顺序：物料 → 客户 → 供应商 → BOM → 销售订单 → 采购订单 → 生产订单），逐条按编码写进 MES（幂等；force=True 不看内容摘要）。
    增量（config.incremental）按 ERP 自己的修改 / 审核时间往后接，不用 MES 的时钟。"""
    from .integration import item_hash, upsert
    with db.engine.connect() as c:
        row = _row(c, code)
    conn = instance(row)
    cfg = row.get('config') or {}
    ents = [e for e in PULL_ORDER if e in (entities or cfg.get('pull') or conn.PULL or DEFAULT_PULL)]
    summary = {}
    started = db.clock_wall()
    status, err = 'ok', None
    for ent in ents:
        res = {'total': 0, 'created': 0, 'updated': 0, 'unchanged': 0, 'error': 0, 'errors': []}
        summary[ent] = res
        with db.engine.connect() as c:
            if conn.MARKS:
                since, full = _mark(c, code, ent), _mark(c, code, ent, 'full')
                incr = bool(cfg.get('incremental', True)) and since and full and started - full < timedelta(hours=float(cfg.get('full_hours') or FULL_HOURS))
                since = since if incr and not force else None
            else:
                since = None if force or not row.get('last_sync') or not cfg.get('incremental') else row['last_sync'] - timedelta(minutes=5)
            lt = T['erp_link']
            seen = {} if force else {r.ext_id: r.hash for r in c.execute(sa.select(lt.c.ext_id, lt.c.hash).where((lt.c.entity == ent) & (lt.c.system == conn.kind)
                                                                                                                & lt.c.local_id.is_not(None)))}
            opened = _open_docs(c, conn, ent) if ent in DONE and hasattr(conn, 'gone') else []
        try:
            items = conn.pull(ent, since)
            if opened:
                try:
                    items = items + conn.gone(ent, opened, {str(it.get('ext_id')) for it in items})
                except ConnDown:
                    raise
                except ConnError as ex:          # 拉到的照常收，只是没做完的单据这次不核对
                    res['errors'].append(str(ex))
                    res['error'] += 1
                    status, err = 'error', str(ex)
        except (ConnError, KeyError, TypeError, ValueError) as ex:
            res['errors'].append(_tr('拉取失败：{ex}', ex=ex))
            res['error'] += 1
            status, err = 'error', str(ex)
            _log_pull(code, ent, res, conn, started, user)
            if isinstance(ex, ConnDown):          # 连不上：后面的也不用试了
                break
            continue
        for it in items:
            res['total'] += 1
            key = str(it.get('code') or it.get('product'))
            it = {**it, '_system': 'kingdee' if conn.kind == 'kingdee' else 'yonyou'}
            if seen.get(str(it.get('ext_id') or key)) == item_hash(it):          # 和上次一样：不用逐条开事务
                res['unchanged'] += 1
                continue
            try:
                with db.engine.begin() as c:
                    if force:
                        c.execute(T['erp_link'].update().where((T['erp_link'].c.entity == ent) & (T['erp_link'].c.system == conn.kind)
                                                               & (T['erp_link'].c.ext_id == str(it.get('ext_id') or key))).values(hash=None))
                    act, _ = upsert(c, ent, it, conn.kind, it.get('ext_id'), user=user)
                res[act if act in res else 'updated'] += 1
            except HTTPException as ex:
                res['error'] += 1
                res['errors'].append(_tr('{key}：{detail}', key=key, detail=ex.detail))
        if conn.MARKS:
            with db.engine.begin() as c:
                if conn.mark and not res['error']:          # 有写不进去的：下次从同一个时间点再拉一遍，不漏
                    _set_mark(c, code, ent, conn.mark)
                if since is None and not res['error']:
                    _set_mark(c, code, ent, started, 'full')
        _log_pull(code, ent, res, conn, started, user)
    if status == 'ok' and any(v['error'] for v in summary.values()):
        status = 'partial'
    with db.engine.begin() as c:
        c.execute(T['erp_connector'].update().where(T['erp_connector'].c.code == code).values(last_sync=started, last_status=status, last_error=err))
    return {'summary': summary, 'status': status}


def _log_pull(code, ent, res, conn, started, user):
    with db.engine.begin() as c:
        c.execute(T['erp_sync_log'].insert().values(channel=f'connector:{code}', direction='in', entity=ent, total=res['total'],
                                                     ok=res['created'] + res['updated'], failed=res['error'], skipped=res['unchanged'],
                                                     detail={'errors': res['errors'][:50], 'calls': conn.calls[-20:]}, started_at=started, ended_at=db.clock_wall(),
                                                     by=(user or {}).get('username') or 'system'))


def scheduled_pull():
    with db.engine.connect() as c:
        rows = [dict(r) for r in c.execute(sa.select(T['erp_connector']).where(T['erp_connector'].c.enabled.is_(True))).mappings()]
    for r in rows:
        mins = float((r.get('config') or {}).get('pull_minutes') or 0)
        if mins > 0 and (not r.get('last_sync') or db.clock_wall() - r['last_sync'] > timedelta(minutes=mins)):
            try:
                pull(r['code'])
            except Exception:          # noqa: BLE001
                pass


def _public(r):
    d = {k: db.jsonable(v) for k, v in r.items() if k != 'secret'}
    d['secret_set'] = sorted((r.get('secret') or {}).keys())
    d['kind_label'] = KINDS.get(r.get('kind'))
    return d


# ───────────────── 接口 ─────────────────
@router.get('/api/erp/connectors')
def list_api(user=Depends(require('erp.connector.manage'))):
    with db.engine.connect() as c:
        rows = [dict(r) for r in c.execute(sa.select(T['erp_connector']).order_by(T['erp_connector'].c.id)).mappings()]
    return {'items': [_public(r) for r in rows], 'kinds': KINDS, 'push_events': DEFAULT_PUSH, 'pull_entities': DEFAULT_PULL,
            'extra': {k: {'push': v.OPTIONAL_PUSH, 'pull': v.PULL} for k, v in CLASSES.items() if v.PULL}}


@router.put('/api/erp/connectors/{code}')
def save_api(code: str, body: dict = Body(...), user=Depends(require('erp.connector.manage'))):
    """{kind, name, base_url, enabled, config: {acct_id, username, app_id, org, from_account, to_account, app_key, wh_map, push, pull, pull_minutes, endpoints…},
    secret: {password | app_secret}}；secret 不传 = 不改。"""
    if body.get('kind') and body['kind'] not in KINDS:
        raise HTTPException(400, _tr('kind 只能是 {join}', join='/'.join(KINDS)))
    t = T['erp_connector']
    with db.engine.begin() as c:
        cur = c.execute(sa.select(t).where(t.c.code == code)).mappings().first()
        vals = {k: body[k] for k in ('name', 'kind', 'base_url', 'enabled', 'config') if k in body}
        if body.get('secret'):
            vals['secret'] = {**((cur or {}).get('secret') or {}), **{k: v for k, v in body['secret'].items() if v}}
        vals['updated_at'] = db.clock_wall()
        if cur:
            old = {**(cur['config'] or {}), 'base_url': cur['base_url']}
            new = {**(vals.get('config', cur['config']) or {}), 'base_url': vals.get('base_url', cur['base_url'])}
            if any(old.get(k) != new.get(k) for k in ('base_url', 'acct_id', 'org', 'orgs', 'filters', 'start_date', 'mo_status')):          # 换了账套 / 范围：增量的起点作废，下次全量拉
                pt = T['erp_postback']
                c.execute(pt.delete().where(pt.c.key.like(f'pull:{code}:%')))
            c.execute(t.update().where(t.c.id == cur['id']).values(**vals))
        else:
            if not vals.get('kind'):
                raise HTTPException(400, _tr('请选对接类型'))
            c.execute(t.insert().values(code=code, **vals))
        audit.audit(c, 'connector_save', None, None, detail={'code': code, **{k: v for k, v in vals.items() if k not in ('secret', 'updated_at')},
                                                             'secret_changed': bool(body.get('secret'))}, target=f'connector:{code}')
        return _public(dict(c.execute(sa.select(t).where(t.c.code == code)).mappings().first()))


@router.post('/api/erp/connectors/{code}/test')
def test_api(code: str, user=Depends(require('erp.connector.manage'))):
    with db.engine.connect() as c:
        row = _row(c, code)
    conn = instance(row)
    try:
        return {**conn.test(), 'calls': conn.calls}
    except ConnError as ex:
        return {'ok': False, 'error': str(ex), 'calls': conn.calls}


@router.get('/api/erp/connectors/{code}/check')
def check_api(code: str, user=Depends(require('erp.connector.manage'))):
    """上线体检：登录、组织、仓库对应、单据权限、转换规则、物料单位和批号……逐项列出来，带处理办法。"""
    with db.engine.connect() as c:
        row = _row(c, code)
    conn = instance(row)
    if not hasattr(conn, 'check'):
        raise HTTPException(400, _tr('{kind} 对接器没有体检', kind=KINDS.get(row['kind'])))
    items = conn.check()
    return {'ok': all(i['ok'] is not False for i in items), 'items': items, 'calls': conn.calls[-30:]}


@router.get('/api/erp/connectors/{code}/stock_compare')
def compare_api(code: str, user=Depends(require('erp.connector.manage'))):
    """MES 和 ERP 的库存对账（按 物料 × 仓库），只比对、不过账。"""
    with db.engine.connect() as c:
        row = _row(c, code)
    conn = instance(row)
    if not hasattr(conn, 'compare'):
        raise HTTPException(400, _tr('{kind} 对接器没有库存对账', kind=KINDS.get(row['kind'])))
    try:
        return conn.compare()
    except ConnError as ex:
        raise HTTPException(502, str(ex))


@router.post('/api/erp/connectors/{code}/pull')
def pull_api(code: str, body: dict = Body(default={}), user=Depends(require('erp.connector.manage'))):
    return pull(code, body.get('entities'), bool(body.get('force')), user)


@router.post('/api/erp/connectors/{code}/push')
def push_api(code: str, user=Depends(require('erp.connector.manage'))):
    from .integration import collect, dispatch
    collect()
    return dispatch(channel=f'connector:{code}')
