"""金蝶云星空（K/3 Cloud）WebAPI 对接器。2026-12 在真实的星空 9.2 私有部署账套上逐项验证，回写的单据和金蝶自己"下推"出来的逐字段比对过
（单据、转换规则、验证范围见 docs/对接金蝶云星空.md）。

几条规矩，改代码前先看：
1. 数量一律按金蝶的基本单位，和 MES 物料单位一致。订单上的采购单位 / 销售单位由金蝶换算，MES 不管。
2. 回写的单据都带源单关联（分录的 Link），金蝶里能上查下查，订单的已入库 / 已出库数由金蝶自己反写。找不到源单就报错停住，不建一张没来源的单据凑数。
3. 单据用固定单号（由 MES 的单据号得来），先查后存：上次其实已经存进去、只是没收到回应的，不会再建第二张（金蝶的单号本身也不允许重复）。
4. 保存 → 提交 → 审核 三步分开调，断在哪一步下次从哪一步接着走。不用 IsAutoSubmitAndAudit：那条路不走完整的业务操作
   （实测生产订单会停在"计划"状态，后面下达、开工、入库都做不了）。
5. 保存接口按 JSON 里字段的先后顺序赋值：分录里关联信息要写在物料前面，物料写在单位、仓库、批号前面，顺序错了会报"物料不存在""仓库必填"。"""
import hashlib
import json
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta

import sqlalchemy as sa

from .. import db
from ..i18n import _tr
from ..schema import ERP_TABLES, TABLES
from .connbase import Base, ConnDown, ConnError

EPS = 1e-6
SVC = 'Kingdee.BOS.WebApi.ServicesStub.'
_SESS: dict = {}          # (地址, 账套, 用户) → (cookie, 最后使用时间)。金蝶按会话占并发许可，每次都重新登录会把许可占满
_LOCK = threading.Lock()
SESS_IDLE = 900


def _f(v) -> float:
    return float(v or 0)


def _q(v) -> str:
    return str(v if v is not None else '').replace("'", "''")


def _in(vals) -> str:
    return ','.join(f"'{_q(v)}'" for v in sorted({str(v) for v in vals if v not in (None, '')})) or "''"


def _day(v):
    s = str(v or '')[:10]
    return s if s and not s.startswith(('0001', '1900', '9999')) else None


def _ts(v):
    try:
        return datetime.fromisoformat(str(v)[:19]) if v else None
    except ValueError:
        return None


def _no(v) -> dict:
    return {'FNumber': v}


def _plain(m) -> str:
    """生产类单据的库存报错是一段嵌套的 JSON：{"TiTle": …, "Detail": "{…Entry: […]}"}，摘出能看懂的部分。"""
    if not m.startswith('{'):
        return m
    try:
        d = json.loads(m)
        ent = (json.loads(d.get('Detail') or '{}') or {}).get('Entry') or []
        return str(d.get('TiTle') or '') + _tr('；').join(' '.join(str(x) for x in (e.get('MaterialNumber'), e.get('StockName'), e.get('LotText'), e.get('ErrMessage'), e.get('Qty')) if x) for e in ent[:8])
    except (ValueError, AttributeError, TypeError):
        return m


def _kd_err(j) -> str:
    st = _status(j) or {}
    errs = st.get('Errors') or []
    seen = []
    for e in errs:
        m = _plain(' '.join(str(e.get('Message') or '').split()))
        if m and m not in seen:
            seen.append(m)
    return _tr('；').join(seen) or str(j)[:300]


def _status(j):
    """回应里的 ResponseStatus。查询接口出错时包了两层列表：[[{"Result": {"ResponseStatus": …}}]]。"""
    while isinstance(j, list) and len(j) == 1:
        j = j[0]
    return ((j.get('Result') or {}).get('ResponseStatus') if isinstance(j, dict) and isinstance(j.get('Result'), dict) else None)


class Kingdee(Base):
    kind = 'kingdee'
    MARKS = True
    PULL = ['material', 'customer', 'supplier', 'bom', 'sales_order', 'purchase_order', 'work_order']
    OPTIONAL_PUSH = ['wo.stocked', 'material.issued', 'return.received', 'supplier_return.shipped']
    ENDPOINTS = {'login': SVC + 'AuthService.ValidateUser.common.kdsvc', 'login_app': SVC + 'AuthService.LoginByAppSecret.common.kdsvc',
                 **{k: f'{SVC}DynamicFormService.{v}.common.kdsvc' for k, v in {'query': 'ExecuteBillQuery', 'save': 'Save', 'submit': 'Submit', 'audit': 'Audit',
                                                                             'op': 'ExcuteOperation'}.items()}}          # ExcuteOperation：金蝶接口名就是这么拼的
    FORMS = {'material': 'BD_MATERIAL', 'customer': 'BD_Customer', 'supplier': 'BD_Supplier', 'bom': 'ENG_BOM', 'sales_order': 'SAL_SaleOrder',
             'purchase_order': 'PUR_PurchaseOrder', 'work_order': 'PRD_MO', 'ppbom': 'PRD_PPBOM', 'stock': 'STK_Inventory', 'warehouse': 'BD_STOCK',
             'org': 'ORG_Organizations', 'report': 'PRD_MORPT', 'completion': 'PRD_INSTOCK', 'delivery': 'SAL_OUTSTOCK', 'receipt': 'STK_InStock', 'pick': 'PRD_PickMtrl',
             'unpick': 'PRD_ReturnMtrl', 'feed': 'PRD_FeedMtrl', 'other_in': 'STK_MISCELLANEOUS', 'other_out': 'STK_MisDelivery',
             'sales_return': 'SAL_RETURNSTOCK', 'purchase_return': 'PUR_MRB', 'simple_in': 'SP_InStock', 'simple_out': 'SP_PickMtrl'}
    TYPES = {'completion': 'SCRKD02_SYS', 'completion_rpt': 'SCRKD01_SYS', 'report': 'SCHBD02_SYS', 'delivery': 'XSCKD01_SYS', 'receipt': 'RKD01_SYS', 'pick': 'SCLLD01_SYS',
             'unpick': 'SCTLD01_SYS', 'feed': 'SCBLD01_SYS', 'other_in': 'QTRKD01_SYS', 'other_out': 'QTCKD01_SYS', 'sales_return': 'XSTHD01_SYS', 'purchase_return': 'TLD01_SYS', 'simple_in': 'JDSCRK01_SYS', 'simple_out': 'JDSCLL01_SYS'}
    NAMES = {'work_order': '生产订单', 'ppbom': '生产用料清单', 'stock': '即时库存', 'completion': '生产入库单', 'delivery': '销售出库单', 'receipt': '采购入库单', 'pick': '生产领料单', 'unpick': '生产退料单',
             'feed': '生产补料单', 'other_in': '其他入库单', 'other_out': '其他出库单', 'sales_return': '销售退货单', 'purchase_return': '采购退料单'}
    # 明细里的 (物料字段, 基本单位数量字段)：核对同号单据的内容用
    LINES = {'completion': ('FMaterialId', 'FBaseRealQty'), 'report': ('FMaterialId', 'FBaseQuaQty'), 'delivery': ('FMaterialID', 'FBaseUnitQty'), 'receipt': ('FMaterialId', 'FBaseUnitQty'),
             'pick': ('FMaterialId', 'FBaseActualQty'), 'unpick': ('FMaterialId', 'FBaseQty'), 'feed': ('FMaterialId', 'FBaseActualQty'), 'other_in': ('FMATERIALID', 'FBASEQTY'),
             'other_out': ('FMaterialId', 'FBaseQty'), 'sales_return': ('FMaterialId', 'FBaseunitQty'), 'purchase_return': ('FMATERIALID', 'FBASEUNITQTY'), 'simple_in': ('FMaterialId', 'FBaseRealQty'), 'simple_out': ('FMaterialId', 'FBaseActualQty')}
    KEYS = {'material': 'FMATERIALID,FNumber,FName,FSpecification,FBaseUnitId.FNumber,FBaseUnitId.FName,FErpClsID,FCategoryID.FNumber,FIsBatchManage,FIsKFPeriod,FExpPeriod,FExpUnit,'
                        'FForbidStatus,FModifyDate,FApproveDate,FForbidDate',
            'customer': 'FCUSTID,FNumber,FName,FShortName,FTAXREGISTERCODE,FForbidStatus,FModifyDate,FApproveDate,FForbidDate',
            'supplier': 'FSupplierId,FNumber,FName,FShortName,FForbidStatus,FModifyDate,FAuditDate,FForbidDate',
            'bom': 'FID,FNumber,FMATERIALID.FNumber,FMATERIALIDCHILD.FNumber,FBaseNumerator,FBaseDenominator,FSCRAPRATE,FMATERIALTYPE,FEFFECTDATE,FEXPIREDATE,FTreeEntity_FSeq',
            'sales_order': 'FID,FBillNo,FDate,FCustId.FNumber,FSaleOrderEntry_FEntryID,FSaleOrderEntry_FSeq,FMaterialId.FNumber,FBaseUnitQty,FPriceUnitQty,FPrice,FEntryTaxRate,FDeliveryDate,'
                           'FMrpCloseStatus,FMrpTerminateStatus,FBaseStockOutQty,FModifyDate,FApproveDate',
            'purchase_order': 'FID,FBillNo,FDate,FSupplierId.FNumber,FPOOrderEntry_FEntryID,FPOOrderEntry_FSeq,FMaterialId.FNumber,FBaseUnitQty,FPriceUnitQty,FPrice,FEntryTaxRate,FDeliveryDate,'
                              'FMRPCloseStatus,FMRPTerminateStatus,FBASESTOCKINQTY,FModifyDate,FApproveDate',
            'work_order': 'FID,FBillNo,FTreeEntity_FEntryId,FTreeEntity_FSeq,FMaterialId.FNumber,FBaseUnitQty,FStatus,FPlanStartDate,FPlanFinishDate,FSaleOrderNo,FLot.FNumber,'
                          'FDescription,FModifyDate,FApproveDate'}
    # 存货类别 → MES 物料类型；类别是客户自己加的，再按物料属性 FErpClsID 判断（1 外购 2 自制 3 委外 5 虚拟 6 服务 11 费用）
    CATEGORY = {'CHLB01_SYS': 'raw', 'CHLB02_SYS': 'aux', 'CHLB03_SYS': 'semi', 'CHLB04_SYS': 'semi', 'CHLB05_SYS': 'fg', 'CHLB06_SYS': 'consumable'}
    ERPCLS = {'1': 'raw', '2': 'fg', '3': 'semi', '5': 'semi', '6': 'consumable', '11': 'consumable'}

    def __init__(self, row):
        super().__init__(row)
        self.timeout = float(self.cfg.get('timeout') or 120)          # 站点刚启动 / 应用池回收后第一次调用要编译，实测 70 秒以上
        self._mat = {}

    # ───────────────── 会话与调用 ─────────────────
    def url(self, key):
        return f"{self.base}/{self.ep(key)}"

    def _skey(self):
        return (self.base, self.cfg.get('acct_id'), self.cfg.get('username'), self.cfg.get('app_id'), hash(json.dumps(self.sec, sort_keys=True)))

    def login(self, fresh=False):
        """登录一次后会话留着用（15 分钟没用就重登）；fresh=True 强制重登。"""
        k = self._skey()
        with _LOCK:
            s = _SESS.get(k)
        if s and not fresh and time.time() - s[1] < SESS_IDLE:
            self.jar._cookies = s[0]          # noqa: SLF001  同一个会话的 cookie 在各实例之间共用
            _SESS[k] = (s[0], time.time())
            return None
        self.jar.clear()
        if self.sec.get('app_secret'):
            j = self.http('POST', self.url('login_app'), {'acctid': self.cfg.get('acct_id'), 'username': self.cfg.get('username'), 'appid': self.cfg.get('app_id'),
                                                         'appsecret': self.sec['app_secret'], 'lcid': 2052})
        else:
            j = self.http('POST', self.url('login'), {'acctID': self.cfg.get('acct_id'), 'username': self.cfg.get('username'), 'password': self.sec.get('password'), 'lcid': 2052})
        # -5 = 密码过期 / 要改密码，也发会话；其它非 1 都是失败
        if not isinstance(j, dict) or j.get('LoginResultType') != 1:
            msg = (j or {}).get('Message') if isinstance(j, dict) else j
            raise ConnError(_tr('金蝶登录失败：{v}', v=msg or j))
        with _LOCK:
            _SESS[k] = (self.jar._cookies, time.time())          # noqa: SLF001
        return j

    def call(self, key, body, again=True):
        self.login()
        j = self.http('POST', self.url(key), body if self.cfg.get('envelope', 'data') == 'data' else {'parameters': [json.dumps(v) if isinstance(v, dict) else v for v in body.values()]})
        st = _status(j)
        if st and not st.get('IsSuccess'):
            msg = _kd_err(j)
            if st.get('MsgCode') == 1 or '会话信息已丢失' in msg or '请重新登录' in msg:          # 会话过期、被管理员踢掉、站点重启：请求没有执行，重登再来一次是安全的
                if again:
                    self.login(fresh=True)
                    return self.call(key, body, again=False)
                raise ConnDown(_tr('金蝶会话失效：{v}', v=msg))
        return j

    def form(self, what):
        return (self.cfg.get('forms') or {}).get(what) or self.FORMS[what]

    def org(self, role='org'):
        """组织编码：默认都用 config.org；多组织的客户在 config.orgs 里按 sale / stock / prd / purchase 分开填。"""
        return (self.cfg.get('orgs') or {}).get(role) or self.cfg.get('org') or '100'

    def rows(self, form, keys, filt='', order='', limit=2000, top=0):
        """单据查询，自动翻页。翻页一定要给排序：没有排序时金蝶每页的顺序不保证一致，会漏行、重行。"""
        names = [k.strip() for k in keys.split(',') if k.strip()]
        out, start = [], 0
        while True:
            j = self.call('query', {'data': {'FormId': form, 'FieldKeys': ','.join(names), 'FilterString': filt, 'OrderString': order or names[0], 'TopRowCount': top, 'StartRow': start,
                                             'Limit': min(limit, top) if top else limit}})
            if _status(j) is not None or not isinstance(j, list):
                raise ConnError(_tr('金蝶查询 {form} 失败：{v}', form=form, v=_kd_err(j)))
            out += [dict(zip(names, (v.strip() if isinstance(v, str) else v for v in r))) for r in j]          # 金蝶的空文本存成一个空格
            if len(j) < limit or top:
                return out
            start += limit

    # ───────────────── 拉取 ─────────────────
    def _keys(self, what):
        return (self.cfg.get('keys') or {}).get(what) or self.KEYS[what]

    def _pull_rows(self, what, filt, since, order, dates=('FModifyDate', 'FApproveDate')):
        """since 不空 = 增量。审核、禁用不改"修改时间"（实测），所以修改 / 审核 / 禁用时间任一个够新就要。"""
        fs = [f for f in (filt, (self.cfg.get('filters') or {}).get(what)) if f]
        if since:
            t = f'{since - timedelta(minutes=2):%Y-%m-%d %H:%M:%S}'
            fs.append('(' + ' or '.join(f"{d}>='{t}'" for d in dates) + ')')
        rows = self.rows(self.form(what), self._keys(what), ' and '.join(fs), order)
        top = [t for r in rows for t in (_ts(r.get(d)) for d in dates) if t]
        self.mark = max(top + ([since] if since else []), default=None)
        return rows

    def pull(self, entity, since=None):
        self.mark = None
        fn = getattr(self, f'_pull_{entity}', None)
        if not fn:
            raise ConnError(_tr('金蝶对接器不支持拉取 {entity}', entity=entity))
        return fn(since)

    def _master(self, entity, since, date3):
        """基础资料：只要本组织、已审核的。全量时不要已禁用的；增量时禁用的也要（把 MES 里的停用掉）。"""
        f = f"FUseOrgId.FNumber='{_q(self.org())}' and FDocumentStatus='C'" + ('' if since else " and FForbidStatus='A'")
        rows = self._pull_rows(entity, f, since, 'FNumber', date3)
        return [r for r in rows if str(r.get('FNumber') or '').strip()]

    def _pull_material(self, since):
        um = self.cfg.get('unit_map') or {}
        cm = {**self.CATEGORY, **(self.cfg.get('category_map') or {})}
        res = []
        for r in self._master('material', since, ('FModifyDate', 'FApproveDate', 'FForbidDate')):
            u, un = r.get('FBaseUnitId.FNumber'), r.get('FBaseUnitId.FName')
            it = {'ext_id': str(r['FMATERIALID']), 'code': r['FNumber'], 'name': r['FName'], 'spec': r.get('FSpecification') or '', 'unit': um.get(u) or um.get(un) or un or u,
                  'mtype': cm.get(r.get('FCategoryID.FNumber')) or self.ERPCLS.get(str(r.get('FErpClsID')), 'raw')}
            if r.get('FIsBatchManage'):          # 只往上开、不往下关：MES 自己要管批次的物料，金蝶没开也不动它
                it['lot_ctrl'] = True
            if r.get('FIsKFPeriod') and _f(r.get('FExpPeriod')):
                it['shelf_days'] = int(_f(r['FExpPeriod']) * {'Y': 365, 'M': 30}.get(str(r.get('FExpUnit') or 'D').upper()[:1], 1))
            if r.get('FForbidStatus') == 'B':
                it['_forbid'] = True
            res.append(it)
        return [{k: v for k, v in it.items() if k != '_forbid'} for it in res if not it.get('_forbid')]

    def _pull_customer(self, since):
        return [{'ext_id': str(r['FCUSTID']), 'code': r['FNumber'], 'name': r['FName'], 'short_name': r.get('FShortName') or '', 'tax_no': r.get('FTAXREGISTERCODE') or '',
                 'active': r.get('FForbidStatus') != 'B'} for r in self._master('customer', since, ('FModifyDate', 'FApproveDate', 'FForbidDate'))]

    def _pull_supplier(self, since):
        return [{'ext_id': str(r['FSupplierId']), 'code': r['FNumber'], 'name': r['FName'], 'short_name': r.get('FShortName') or '', 'active': r.get('FForbidStatus') != 'B'}
                for r in self._master('supplier', since, ('FModifyDate', 'FAuditDate', 'FForbidDate'))]

    def _pull_bom(self, since):
        """同一个物料有多个 BOM 版本时只取一个：已审核、没禁用的里面版本号最大的（和金蝶生产订单的默认取法一致）；子件只要当前生效的标准件，
        替代件、返还件不进 MES 的 BOM；用量用基本单位的分子 / 分母。"""
        base = f"FUseOrgId.FNumber='{_q(self.org())}' and FBOMCATEGORY='1'"
        parents = None
        if since:          # 改了、审了、禁了、反审了哪个版本都要把这个父件重算一遍，所以这里不挑状态
            t = f'{since - timedelta(minutes=2):%Y-%m-%d %H:%M:%S}'
            ch = self.rows(self.form('bom'), 'FID,FMATERIALID.FNumber,FModifyDate,FApproveDate,FForbidDate',
                           base + f" and (FModifyDate>='{t}' or FApproveDate>='{t}' or FForbidDate>='{t}')", 'FID')
            parents = sorted({r['FMATERIALID.FNumber'] for r in ch if r['FMATERIALID.FNumber']})
            self.mark = max([x for r in ch for x in (_ts(r['FModifyDate']), _ts(r['FApproveDate']), _ts(r['FForbidDate'])) if x] + [since])
            if not parents:
                return []
        extra = (self.cfg.get('filters') or {}).get('bom')
        f = base + " and FDocumentStatus='C' and FForbidStatus='A'" + (f' and {extra}' if extra else '')
        heads = []
        for i in range(0, len(parents), 200) if parents else [None]:
            heads += self.rows(self.form('bom'), 'FID,FNumber,FMATERIALID.FNumber,FModifyDate,FApproveDate',
                               f + (f" and FMATERIALID.FNumber in ({_in(parents[i:i + 200])})" if parents else ''), 'FID')
        if not since:
            self.mark = max([x for r in heads for x in (_ts(r['FModifyDate']), _ts(r['FApproveDate'])) if x], default=None)
        best = {}
        for r in heads:          # 查询带不带分录都按分录展开，这里按 FID 去重
            p = r['FMATERIALID.FNumber']
            if p and (p not in best or str(r['FNumber']) > str(best[p]['FNumber'])):
                best[p] = r
        ids = sorted({r['FID'] for r in best.values()})
        today = str(db.clock.now())[:10]
        g = {r['FID']: [] for r in best.values()}
        for i in range(0, len(ids), 200):
            for r in self.rows(self.form('bom'), self._keys('bom'), f"FID in ({','.join(str(x) for x in ids[i:i + 200])})", 'FID,FTreeEntity_FSeq'):
                if str(r.get('FMATERIALTYPE') or '1') != '1' or not r.get('FMATERIALIDCHILD.FNumber'):
                    continue
                if str(r.get('FEFFECTDATE') or '')[:10] > today or str(r.get('FEXPIREDATE') or '9999')[:10] < today:
                    continue
                g[r['FID']].append({'component': r['FMATERIALIDCHILD.FNumber'], 'qty': _f(r['FBaseNumerator']), 'base_qty': _f(r.get('FBaseDenominator')) or 1.0})
        return [{'ext_id': p, 'code': p, 'product': p, 'items': g[r['FID']], 'version': r['FNumber']} for p, r in sorted(best.items()) if g[r['FID']]]

    def _orders(self, what, since, ent, partner, seq, eid, done, close, stop):
        """销售订单 / 采购订单：已审核、没关闭、没作废的。行业务关闭或终止的，数量压到已经出 / 入库的数（还没出过的行就不要了）。"""
        role = 'sale' if what == 'sales_order' else 'purchase'
        f = [f"{'FSaleOrgId' if role == 'sale' else 'FPurchaseOrgId'}.FNumber='{_q(self.org(role))}'", "FDocumentStatus='C'", "FCloseStatus='A'", "FCancelStatus='A'"]
        if self.cfg.get('start_date'):          # 上线日期：更早的老订单不要，否则第一次会把历史未关闭的订单全拉进来
            f.append(f"FDate>='{_q(self.cfg['start_date'])}'")
        g = {}
        for r in self._pull_rows(what, ' and '.join(f), since, f'FID,{ent}_FSeq'):
            if not r.get('FMaterialId.FNumber'):
                continue
            o = g.setdefault(r['FBillNo'], {'ext_id': str(r['FID']), 'code': r['FBillNo'], 'order_date': _day(r['FDate']), partner[1]: r[partner[0]], 'lines': []})
            qty = _f(r['FBaseUnitQty'])
            if r.get(close) == 'B' or r.get(stop) == 'B':
                qty = _f(r.get(done))
            if qty <= 0:
                continue
            pq = _f(r.get('FPriceUnitQty')) or _f(r['FBaseUnitQty'])
            bq = _f(r['FBaseUnitQty'])
            o['lines'].append({'seq': int(r[seq]) * 10, 'ext_line': str(r[eid]), 'material': r['FMaterialId.FNumber'], 'qty': qty, 'price': round(_f(r.get('FPrice')) * pq / bq, 6) if bq else r.get('FPrice'),
                               'tax_rate': r.get('FEntryTaxRate'), 'due': _day(r.get('FDeliveryDate'))})
        res = [o for o in g.values() if o['lines']]
        for o in res:
            o['due'] = max([x['due'] for x in o['lines'] if x['due']], default=None)
        return res

    def _pull_sales_order(self, since):
        return self._orders('sales_order', since, 'FSaleOrderEntry', ('FCustId.FNumber', 'customer'), 'FSaleOrderEntry_FSeq', 'FSaleOrderEntry_FEntryID', 'FBaseStockOutQty',
                            'FMrpCloseStatus', 'FMrpTerminateStatus')

    def _pull_purchase_order(self, since):
        return self._orders('purchase_order', since, 'FPOOrderEntry', ('FSupplierId.FNumber', 'supplier'), 'FPOOrderEntry_FSeq', 'FPOOrderEntry_FEntryID', 'FBASESTOCKINQTY',
                            'FMRPCloseStatus', 'FMRPTerminateStatus')

    def _pull_work_order(self, since):
        """生产订单：一行分录 = 一张 MES 工单。只要已审核、下达或开工的主产品行（业务状态 3 下达 4 开工；config.mo_status 可改）。工单号 = 单据编号，第 2 行起加"-行号"。
        since 不用：下达 / 开工不一定改修改时间，这里每次把没完工的都查一遍（量不大），内容没变的会被摘要跳过。"""
        f = [f"FPrdOrgId.FNumber='{_q(self.org('prd'))}'", "FDocumentStatus='C'", "FCancelStatus='A'", "FProductType='1'", f"FStatus in ({_in(self.cfg.get('mo_status') or ['3', '4'])})",
             "FIsSuspend='0'"]
        if self.cfg.get('start_date'):
            f.append(f"FDate>='{_q(self.cfg['start_date'])}'")
        res = []
        for r in self._pull_rows('work_order', ' and '.join(f), None, 'FID,FTreeEntity_FSeq'):
            so = str(r.get('FSaleOrderNo') or '').strip()
            res.append({'ext_id': f"{r['FID']}/{r['FTreeEntity_FEntryId']}", 'code': self._wo_code(r['FBillNo'], r['FTreeEntity_FSeq']), 'product': r['FMaterialId.FNumber'], 'qty': _f(r['FBaseUnitQty']),
                        'start_plan': str(r.get('FPlanStartDate') or '')[:19] or None, 'due': str(r.get('FPlanFinishDate') or '')[:19] or None, 'sales_order': so or None,
                        'remark': r.get('FDescription') or None, 'release': bool(self.cfg.get('mo_release'))})
        return res

    @staticmethod
    def _wo_code(bill, seq):
        return str(bill) if int(seq or 1) == 1 else f'{bill}-{int(seq)}'

    def gone(self, entity, opened, got):
        """MES 里还开着、这次没拉到的单据，逐张问金蝶现在是什么状态：关闭 / 完工 / 结案 → closed；作废、反审核、删除 → cancelled；其它（只是没变化）不动。"""
        ask = [(x, code) for x, code in opened if x not in got]
        res = []
        for i in range(0, len(ask), 200):
            part = ask[i:i + 200]
            ids = _in(x.split('/')[-1] for x, _ in part)
            if entity == 'work_order':
                st = {str(r['FTreeEntity_FEntryId']): r for r in self.rows(self.form('work_order'), 'FID,FBillNo,FTreeEntity_FEntryId,FDocumentStatus,FCancelStatus,FStatus,FIsSuspend',
                                                                         f'FTreeEntity_FEntryId in ({ids})', 'FTreeEntity_FEntryId')}
            else:
                st = {str(r['FID']): r for r in self.rows(self.form(entity), 'FID,FBillNo,FDocumentStatus,FCancelStatus,FCloseStatus', f'FID in ({ids})', 'FID')}
            if not st and len(part) > 2:          # 一张都不存在：多半是换了账套或者连错了，不能当成全被删了
                raise ConnError(_tr('MES 里没做完的 {n} 张单据在金蝶里一张都找不到，像是换了账套；没有动它们。确实换了的，请先在 MES 里把旧单据取消', n=len(part)))
            for x, code in part:
                r = st.get(x.split('/')[-1])
                if r and not str(code).startswith(str(r['FBillNo'])):          # 换过账套，内码对到了别的单据
                    continue
                if r is None or r.get('FCancelStatus') == 'B':
                    s = 'cancelled'
                elif entity == 'work_order' and str(r.get('FStatus')) in ('5', '6', '7'):
                    s = 'closed'
                elif entity != 'work_order' and r.get('FCloseStatus') == 'B':
                    s = 'closed'
                else:          # 反审核正在改的、挂起的：等它重新审核，先不动
                    continue
                res.append({'ext_id': x, 'code': code, 'status': s})
        return res

    # ───────────────── 回写：公共 ─────────────────
    def mats(self, codes, strict=True):
        """物料在金蝶这个组织下的资料：基本单位、是否管批号 / 保质期、库存单位。"""
        miss = sorted({c for c in codes if c and c not in self._mat})
        for i in range(0, len(miss), 200):
            for r in self.rows(self.form('material'), 'FNumber,FBaseUnitId.FNumber,FStoreUnitID.FNumber,FIsBatchManage,FIsKFPeriod,FExpPeriod,FExpUnit,FCheckIncoming,FCheckProduct,FProduceUnitId.FNumber',
                               f"FNumber in ({_in(miss[i:i + 200])}) and FUseOrgId.FNumber='{_q(self.org('stock'))}' and FDocumentStatus='C' and FForbidStatus='A'", 'FNumber'):
                self._mat[r['FNumber']] = r
        bad = [c for c in codes if c not in self._mat]
        if bad and strict:
            raise ConnError(_tr('金蝶组织 {org} 下没有这些物料（或者没审核、已禁用）：{v}', org=self.org('stock'), v=_tr('、').join(sorted(set(map(str, bad)))[:10])))
        return self._mat

    def _lot(self, m, code, ln, day, out=False):
        """批号、生产日期：只有金蝶里开了批号管理 / 保质期管理的物料才传；开了但 MES 没有批号的，说清楚是哪个物料。
        生产日期是金蝶即时库存的维度：同一批号换个生产日期就是另一堆库存，出库会报负库存。所以出库、以及已经有库存的批号，都照金蝶里现有的日期写。"""
        o = {}
        lot = str(ln.get('lot') or '').strip()
        if m['FIsBatchManage']:
            if not lot:
                raise ConnError(_tr('物料 {code} 在金蝶里开了批号管理，MES 这张单据没有批号；请在 MES 里补上批号再重试', code=code))
            o['FLot'] = _no(lot)
        if m['FIsKFPeriod']:
            f = f"FMaterialId.FNumber='{_q(code)}' and FStockOrgId.FNumber='{_q(self.org('stock'))}'" + (f" and FLot.FNumber='{_q(lot)}'" if m['FIsBatchManage'] else '')
            rows = [r for r in self.rows(self.form('stock'), 'FID,FStockId.FNumber,FProduceDate,FExpiryDate,FBaseQty', f, 'FID') if _day(r['FProduceDate'])]
            w = self.wh(ln.get('warehouse')) if ln.get('warehouse') else None
            rows.sort(key=lambda r: (r['FStockId.FNumber'] == w, _f(r['FBaseQty'])), reverse=True)
            if rows and (out or _f(rows[0]['FBaseQty']) > EPS) and not (ln.get('produce_date') and not out):
                o.update(FProduceDate=_day(rows[0]['FProduceDate']), FExpiryDate=_day(rows[0]['FExpiryDate']))
            else:
                o['FProduceDate'] = str(ln.get('produce_date') or day)[:10]
        return o

    def _own(self, who='OwnerTypeId', oid='OwnerId', kt='KeeperTypeId', kid='KeeperId'):
        o = _no(self.org('stock'))
        return {f'F{who}': 'BD_OwnerOrg', f'F{oid}': o, f'F{kt}': 'BD_KeeperOrg', f'F{kid}': o}

    def _wh_of(self, ln, dflt=None):
        w = self.wh(ln.get('warehouse')) if ln.get('warehouse') else dflt
        if not w:
            raise ConnError(_tr('这张单据没有仓库，不知道入 / 出金蝶的哪个仓'))
        return _no(w)

    def bill_no(self, *parts, cap=30):
        """回写单据的单号：前缀 + MES 单号，超过金蝶的位数（一般 30 位，生产入库单 80 位）就截短并带上校验码，保证同一张 MES 单据每次算出来都一样。"""
        s = f"{self.cfg.get('bill_prefix') or ''}{'-'.join(str(p) for p in parts if p not in (None, ''))}"
        return s if len(s) <= cap else s[:cap - 7] + '~' + hashlib.sha1(s.encode()).hexdigest()[:6]

    def find(self, what, number):
        """按单号找回写过的单据：{'id', 'status', 'lines': {物料: 基本数量}}，没有 = None。"""
        mat, qty = self.LINES[what]
        rows = self.rows(self.form(what), f'FID,FDocumentStatus,FCancelStatus,{mat}.FNumber,{qty}', f"FBillNo='{_q(number)}'", 'FID')
        if not rows:
            return None
        ln = defaultdict(float)
        for r in rows:
            ln[r[f'{mat}.FNumber']] += _f(r[qty])
        return {'id': rows[0]['FID'], 'status': rows[0]['FDocumentStatus'], 'void': rows[0].get('FCancelStatus') == 'B', 'lines': dict(ln)}

    def post(self, what, number, model, expect):
        """先查后存，然后提交、审核。expect = {物料: 基本数量}，用来确认金蝶里同号的单据就是这一张。"""
        form = self.form(what)
        mode = self.cfg.get('auto_audit', True)
        want = 'C' if mode is True else 'B' if mode == 'submit' else 'A'          # submit = 只提交，由金蝶的审批流去审；False = 只保存
        cur = self.find(what, number)
        res = {'form': form, 'number': number}
        if cur:
            if cur['void']:
                raise ConnError(_tr('金蝶里 {form} {number} 已经作废；要重传，请先在金蝶删掉这张单据', form=form, number=number))
            same = set(cur['lines']) == set(expect) and all(abs(cur['lines'][k] - v) < 1e-4 for k, v in expect.items())
            if not same:
                raise ConnError(_tr('金蝶里已经有同号的 {form} {number}，但物料或数量不一样（金蝶 {a}，MES {b}）；请人工核对，不自动处理', form=form, number=number, a=cur['lines'], b=expect))
            res.update(id=cur['id'], existed=True)
            st = cur['status']
        else:
            tp = (self.cfg.get('bill_types') or {}).get(what)
            extra = (self.cfg.get('extra') or {}).get(form) or {}
            m = {'FID': 0, **model, 'FBillNo': number, **({('FBillTypeID' if 'FBillTypeID' in model else 'FBillType'): {'FNUMBER': tp}} if tp else {}), **(extra.get('head') or {})}
            if extra.get('entry'):          # 客户二开的必填字段：在配置里给固定值
                for k, v in m.items():
                    if isinstance(v, list) and v and isinstance(v[0], dict):
                        m[k] = [{**e, **extra['entry']} for e in v]
            j = self.call('save', {'formid': form, 'data': {'IsVerifyBaseDataField': True, 'IsEntryBatchFill': False, 'Model': m}})
            # IsVerifyBaseDataField：不校验的话，编码写错会被悄悄存成空；IsEntryBatchFill=False：逐行赋值，按列批量赋值时生产入库单第 2 行起会报"物料不存在"
            s = _status(j) or {}
            if not s.get('IsSuccess'):
                raise self._fail(_tr('保存'), form, number, j)
            res['id'] = (s.get('SuccessEntitys') or [{}])[0].get('Id')
            st = 'A'
        for step, name in (('submit', _tr('提交')), ('audit', _tr('审核'))):
            if want == 'A' or (step == 'audit' and want == 'B') or (step == 'submit' and st not in ('A', 'D', 'Z')) or st == 'C':
                continue
            j = self.call(step, {'formid': form, 'data': {'Numbers': [number], **({'IgnoreInterationFlag': True} if self.cfg.get('ignore_warning') else {})}})
            s = _status(j) or {}
            if not s.get('IsSuccess'):
                now = self.find(what, number)          # 金蝶可能其实做成了（网络断在回应上、或者有人手工先点了）
                if now and now['status'] == 'C':
                    st = 'C'
                    break
                raise self._fail(name, form, number, j, what)
            st = 'B' if step == 'submit' else 'C'
        res['status'] = st
        return res

    def _fail(self, step, form, number, j, what=None):
        msg = _kd_err(j)
        if what in self.OUT and '更新库存' in msg:          # 金蝶只说"更新库存不成功"，不说缺哪个，这里查出来
            try:
                msg += self._short(what, number)
            except ConnError:
                pass
        return ConnError(_tr('金蝶{step} {form} {number} 失败：{v}', step=step, form=form, number=number, v=msg[:700]))

    OUT = ('delivery', 'pick', 'feed', 'simple_out', 'other_out', 'purchase_return')

    def _short(self, what, number):
        """出库单审核时库存不够：列出哪个物料、哪个仓、哪个批号差多少。"""
        mat, qty = self.LINES[what]
        need = defaultdict(float)
        for r in self.rows(self.form(what), f'{mat}.FNumber,FStockId.FNumber,FLot.FNumber,{qty}', f"FBillNo='{_q(number)}'", 'FID'):
            need[(r[f'{mat}.FNumber'], r['FStockId.FNumber'], r['FLot.FNumber'] or '')] += _f(r[qty])
        have = self.stock({k[0] for k in need})
        bad = [_tr('{m} 仓库 {w}{lot}：要出 {a:g}，金蝶只有 {b:g}', m=m, w=w, lot=_tr(' 批号 {lot}', lot=lot) if lot else '', a=q, b=have.get((m, w, lot), 0)) for (m, w, lot), q in need.items()
               if have.get((m, w, lot), 0) < q - EPS]
        return (_tr('（{v}）', v=_tr('；').join(bad[:8]))) if bad else ''

    def stock(self, mats=None):
        """即时库存（基本单位）：{(物料, 仓库, 批号): 数量}，只算本组织、可用状态的。"""
        f = [f"FStockOrgId.FNumber='{_q(self.org('stock'))}'", f"FStockStatusId.FNumber='{_q(self.cfg.get('stock_status') or 'KCZT01_SYS')}'"]
        ms = sorted(mats) if mats is not None else None
        res = defaultdict(float)
        for i in range(0, len(ms), 200) if ms is not None else [None]:
            for r in self.rows(self.form('stock'), 'FID,FMaterialId.FNumber,FStockId.FNumber,FLot.FNumber,FBaseQty', ' and '.join(f + ([f'FMaterialId.FNumber in ({_in(ms[i:i + 200])})'] if ms is not None else [])), 'FID'):
                res[(r['FMaterialId.FNumber'], r['FStockId.FNumber'], r['FLot.FNumber'] or '')] += _f(r['FBaseQty'])
        return res

    def _link(self, ent, rule, table, bill, entry, **qty):
        """分录和源单分录的关联。数量要同时写"新值"和"原值（Old）"，金蝶据此反写源单的已执行数。"""
        p = f'{ent}_Link_F'
        return {f'{ent}_Link': [{f'{p}RuleId': (self.cfg.get('rules') or {}).get(rule) or rule, f'{p}STableName': table, f'{p}SBillId': bill, f'{p}SId': entry,
                                 **{f'{p}{k}{o}': v for k, v in qty.items() for o in ('Old', '')}}]}

    def _good(self):
        return _no(self.cfg.get('stock_status') or 'KCZT01_SYS')          # 可用

    def _note(self, what, code):
        return f"{self.cfg.get('note') or 'MES'} {what} {code}"

    # ───────────────── 回写：生产 ─────────────────
    MO_KEYS = ('FID,FBillNo,FTreeEntity_FEntryId,FTreeEntity_FSeq,FMaterialId.FNumber,FDocumentStatus,FCancelStatus,FStatus,FIsSuspend,FBaseUnitQty,FWorkShopID.FNumber,FISBACKFLUSH,'
               'FLot.FNumber,FInStockOwnerTypeId,FInStockOwnerId.FNumber,FStockInOrgId.FNumber,FStockId.FNumber,FBomId.FNumber')
    MO_STATUS = {'1': '计划', '2': '计划确认', '3': '下达', '4': '开工', '5': '完工', '6': '结案', '7': '结算'}

    def _mo(self, wo, product, ext=None):
        """MES 工单 → 金蝶生产订单的那一行。优先用拉取时记下的内码，没有再按单号 + 行号 + 产品找。找不到返回 None。"""
        ext = str((ext or {}).get('id') or '')
        eid = ext.split('/')[1] if '/' in ext else ''
        f = f'FTreeEntity_FEntryId={eid}' if eid.isdigit() else None
        if not f:
            b, _, s = str(wo).rpartition('-')
            f = f"((FBillNo='{_q(wo)}' and FTreeEntity_FSeq=1)" + (f" or (FBillNo='{_q(b)}' and FTreeEntity_FSeq={int(s)})" if b and s.isdigit() and int(s) > 1 else '') + ')'
        rows = self.rows(self.form('work_order'), self.MO_KEYS, f, 'FID,FTreeEntity_FSeq')
        rows = [r for r in rows if r['FMaterialId.FNumber'] == product and str(wo).startswith(str(r['FBillNo']))]          # 单号也要对：换过账套以后，旧内码可能是另一张单
        return rows[0] if rows else None

    def _no_order(self, what, code, ex):
        """MES 单据在金蝶里没有对应的订单：默认报错停住；config.without_order = skip 跳过，simple 走不带源单的单据。"""
        m = self.cfg.get('without_order') or 'error'
        if m == 'error':
            raise ConnError(_tr('金蝶里找不到{what} {code}，单据没法关联。请从金蝶下订单、同步到 MES 再执行；MES 自己建的单据不回写金蝶的，可以在对接配置里把 without_order 设成 skip', what=what, code=code))
        return m if ex else 'skip'

    def _mo_ready(self, mo, wo):
        """入库前生产订单必须是"开工"。下达了还没开工的顺手点开工（MES 都有产出了）；没下达、挂起、完工的说清楚卡在哪。"""
        st = str(mo['FStatus'])
        name = _tr(self.MO_STATUS.get(st, st))
        if mo['FDocumentStatus'] != 'C' or mo['FCancelStatus'] == 'B':
            raise ConnError(_tr('金蝶生产订单 {code} 没审核或已作废，不能入库', code=mo['FBillNo']))
        if str(mo.get('FIsSuspend')) in ('1', 'True', 'true'):
            raise ConnError(_tr('金蝶生产订单 {code} 第 {seq} 行已挂起，先在金蝶里反挂起', code=mo['FBillNo'], seq=mo['FTreeEntity_FSeq']))
        if st == '4':
            return
        if st == '3' and self.cfg.get('auto_start', True):
            j = self.call('op', {'formid': self.form('work_order'), 'opNumber': 'ToStart', 'data': {'PkEntryIds': [{'Id': str(mo['FID']), 'EntryIds': str(mo['FTreeEntity_FEntryId'])}]}})
            s = _status(j) or {}
            now = self._mo_status(mo)
            if now != '4':
                raise ConnError(_tr('金蝶生产订单 {code} 第 {seq} 行自动开工失败：{v}', code=mo['FBillNo'], seq=mo['FTreeEntity_FSeq'], v=_kd_err(j) if not s.get('IsSuccess') else now))
            return
        raise ConnError(_tr('金蝶生产订单 {code} 第 {seq} 行的业务状态是"{st}"，只有"开工"才能入库；请在金蝶里处理后重试', code=mo['FBillNo'], seq=mo['FTreeEntity_FSeq'], st=name))

    def _mo_status(self, mo):
        r = self.rows(self.form('work_order'), 'FTreeEntity_FEntryId,FStatus', f"FTreeEntity_FEntryId={mo['FTreeEntity_FEntryId']}")
        return str(r[0]['FStatus']) if r else ''

    def _made(self, mo, wo):
        """这张工单已经由 MES 写进金蝶的入库单，按累计数区间记：单号 <工单>-R<累计数>、数量 q → 占了 (累计-q, 累计]。"""
        pre = self.bill_no(wo, 'R', cap=80)
        rows = self.rows(self.form('completion'), 'FID,FBillNo,FCancelStatus,FBaseRealQty', f"FMoEntryId={mo['FTreeEntity_FEntryId']} and FBillNo like '{_q(pre)}%'", 'FID')
        res = []
        for r in rows:
            n = str(r['FBillNo'])[len(pre):]
            if n.replace('.', '', 1).isdigit() and r['FCancelStatus'] != 'B':
                res.append((float(n) - _f(r['FBaseRealQty']), float(n)))
        return sorted(res)

    def push_completion(self, p, ev):
        """完工入库 → 生产入库单（关联生产订单）。
        wo.completion：按累计完工数补齐，(上次累计, 这次累计] 这一段如果已经有入库单就不再建，所以重试、重新同步、先后顺序乱了都不会多入或漏入。
        wo.stocked：MES 里办了生产入库，一张入库申请 / 生产入库单对一张金蝶单据。"""
        wo, prod = p['work_order'], p.get('product')
        lines = p.get('lines') or [{'material': prod, 'qty': p['qty'], 'lot': p.get('lot'), 'warehouse': p.get('warehouse')}]
        if ev['event'] == 'wo.completion' and _f(p.get('qty')) <= EPS:
            return {'skipped': _tr('没有完工数')}
        mo = self._mo(wo, prod, p.get('ext'))
        if not mo:
            m = self._no_order(_tr('生产订单'), wo, True)
            if m == 'skip':
                return {'skipped': _tr('金蝶里没有生产订单 {code}', code=wo)}
            return self._simple_in(p, ev, lines)
        self._mo_ready(mo, wo)
        day = str(p.get('time') or db.clock.now())[:10]
        if ev['event'] == 'wo.stocked':
            return self._instock(mo, wo, self.bill_no(p['code'], cap=80), lines, day)
        top = _f(p.get('qty_done')) or _f(p['qty'])
        lo = 0.0 if p.get('resync') else top - _f(p['qty'])
        gaps, at = [], lo
        for a, b in self._made(mo, wo):
            if b <= at + EPS or a >= top - EPS:
                continue
            if a > at + EPS:
                gaps.append((at, a))
            at = max(at, b)
        if at < top - EPS:
            gaps.append((at, top))
        # 上次存进去了但没审核成功的：(上次累计, 这次累计] 已经被它占着，这里按同一个单号接着往下走
        done = [b for a, b in self._made(mo, wo) if a >= lo - EPS and b <= top + EPS]
        res = []
        for b in done:
            num = self.bill_no(wo, 'R', cap=80) + f'{b:g}'
            cur = self.find('completion', num)
            if cur and cur['status'] != 'C':
                res.append(self.post('completion', num, {}, cur['lines']))
        ln = lines[0]
        for a, b in gaps:
            res.append(self._instock(mo, wo, self.bill_no(wo, 'R', cap=80) + f'{b:g}', [{**ln, 'qty': round(b - a, 6)}], day))
        return res[0] if len(res) == 1 else {'bills': res} if res else {'skipped': _tr('金蝶里已经入过库了')}

    def _instock(self, mo, wo, number, lines, day):
        prod = mo['FMaterialId.FNumber']
        other = [ln for ln in lines if ln.get('material') not in (None, prod)]
        lines = [ln for ln in lines if ln.get('material') in (None, prod)]
        if not lines:
            return {'skipped': _tr('不是工单产品（联副产品、返修件请在金蝶里处理）')}
        m = self.mats([prod])[prod]
        org, own = _no(self.org('stock')), self._own(kt='KeeperTypeId')
        ents = []
        for ln in lines:
            q = round(_f(ln['qty']), 6)
            lot = self._lot(m, prod, {**ln, 'lot': ln.get('lot') or mo.get('FLot.FNumber') or wo}, day)          # 产品批号：MES 的批次 → 生产订单上的批号 → 工单号
            ents.append({'FIsNew': False, 'FProductType': '1', 'FInStockType': '1', 'FMOMAINENTRYID': mo['FTreeEntity_FEntryId'], 'FSrcEntryId': mo['FTreeEntity_FEntryId'],
                         'FMoEntryId': mo['FTreeEntity_FEntryId'], **self._link('FEntity', 'PRD_MO2INSTOCK', 'T_PRD_MOENTRY', mo['FID'], mo['FTreeEntity_FEntryId'], BasePrdRealQty=q),
                         'FMaterialId': _no(prod), 'FUnitID': _no(m['FBaseUnitId.FNumber']), 'FMustQty': q, 'FRealQty': q, **own,
                         'FStockId': self._wh_of(ln, mo.get('FStockId.FNumber')), 'FStockStatusId': self._good(), 'FWorkShopId1': _no(mo.get('FWorkShopID.FNumber')),
                         'FMoBillNo': mo['FBillNo'], 'FMoId': mo['FID'], 'FMoEntrySeq': mo['FTreeEntity_FSeq'], 'FSrcBillType': 'PRD_MO', 'FSrcInterId': mo['FID'], 'FSrcBillNo': mo['FBillNo'],
                         'FSrcEntrySeq': mo['FTreeEntity_FSeq'], **lot, 'FISBACKFLUSH': bool(mo.get('FISBACKFLUSH'))})
        tot = round(sum(e['FRealQty'] for e in ents), 6)
        r = self.post('completion', number, {'FBillType': {'FNUMBER': self.TYPES['completion']}, 'FDate': day, 'FStockOrgId': org, 'FPrdOrgId': _no(self.org('prd')),
                                             'FOwnerTypeId0': 'BD_OwnerOrg', 'FOwnerId0': org, 'FDescription': self._note(_tr('工单'), wo), 'FEntity': ents}, {prod: tot})
        return {**r, 'mo': mo['FBillNo'], 'qty': tot, **({'ignored': [x['material'] for x in other]} if other else {})}

    def _simple_in(self, p, ev, lines):
        """没有生产订单（客户没买金蝶的生产模块）：走"简单生产入库单"。"""
        mats = self.mats([ln.get('material') or p['product'] for ln in lines])
        day = str(p.get('time') or db.clock.now())[:10]
        num = self.bill_no(p['code']) if ev['event'] == 'wo.stocked' else self.bill_no(p['work_order'], f"R{_f(p.get('qty_done')) or _f(p['qty']):g}")
        dept = self._dept(_tr('简单生产入库单'))
        ents, exp = [], defaultdict(float)
        for ln in lines:
            code = ln.get('material') or p['product']
            m, q = mats[code], round(_f(ln['qty']), 6)
            exp[code] += q
            ents.append({'FInStockType': '1', 'FMaterialId': _no(code), 'FUnitID': _no(m['FBaseUnitId.FNumber']), 'FMustQty': q, 'FRealQty': q, **self._own(), 'FStockId': self._wh_of(ln),
                         'FStockStatusId': self._good(), **self._lot(m, code, {**ln, 'lot': ln.get('lot') or p['work_order']}, day), 'FWorkShopId1': dept, 'FProductNo': p['work_order']})
        org = _no(self.org('stock'))
        return self.post('simple_in', num, {'FBillType': {'FNUMBER': self.TYPES['simple_in']}, 'FDate': day, 'FStockOrgId': org, 'FPrdOrgId': _no(self.org('prd')), 'FOwnerTypeId0': 'BD_OwnerOrg',
                                            'FOwnerId0': org, 'FDescription': self._note(_tr('工单'), p['work_order']), 'FEntity': ents}, dict(exp))

    def _simple_out(self, p, code, q):
        """没有生产订单的领料：简单生产领料单。"""
        m, day, org = self.mats([code])[code], str(p.get('time') or db.clock.now())[:10], _no(self.org('stock'))
        dept = self._dept(_tr('简单生产领料单'))
        return self.post('simple_out', self.bill_no(p['code']), {'FBillType': {'FNUMBER': self.TYPES['simple_out']}, 'FDate': day, 'FStockOrgId': org, 'FPrdOrgId': _no(self.org('prd')), 'FWorkShopId': dept,
                                                                 'FOwnerTypeId0': 'BD_OwnerOrg', 'FOwnerId0': org, 'FDescription': self._note(_tr('工单'), p['work_order']), 'FEntity': [
            {'FMaterialId': _no(code), 'FUnitID': _no(m['FBaseUnitId.FNumber']), 'FAppQty': q, 'FActualQty': q, **self._own(), 'FStockId': self._wh_of(p), 'FStockStatusId': self._good(),
             **self._lot(m, code, p, day, out=True), 'FProductNo': p['work_order'], 'FParentOwnerTypeId': 'BD_OwnerOrg', 'FParentOwnerId': org}]}, {code: q})

    def _dept(self, what):
        d = self.cfg.get('dept')
        if not d:
            raise ConnError(_tr('{what}必须有部门：请在对接配置里填 dept（金蝶的部门编码）', what=what))
        return _no(d)

    PB_KEYS = ('FID,FBillNo,FDocumentStatus,FMOBillNO,FMOEntryID,FEntity_FEntryID,FEntity_FSeq,FMaterialID2.FNumber,FBaseMustQty,FBasePickedQty,FBaseRepickedQty,FBaseSelPickedQty,FBaseSelPrcdReturnQty,FBaseGoodReturnQty,FBaseIncDefectReturnQty,'
               'FOperID,FBaseUnitID1.FNumber,FIssueType')

    def push_issue(self, p, ev):
        """领料 / 退料 → 生产领料单 / 生产退料单，关联用料清单的那一行。超过应领的部分金蝶不让走领料，自动改走补料单（config.over_issue = error 则报错）。"""
        wo, code, q = p.get('work_order'), p['material'], round(_f(p['qty']), 6)
        if q <= EPS or not wo:
            return {'skipped': _tr('没有工单或数量是 0')}
        back = p.get('kind') == 'return'
        mo = self._mo(wo, p.get('product'), p.get('ext')) if p.get('product') else None
        if not mo:
            if self._no_order(_tr('生产订单'), wo, not back) == 'skip':
                return {'skipped': _tr('金蝶里没有生产订单 {code}', code=wo)}
            return self._simple_out(p, code, q)
        rows = self.rows(self.form('ppbom'), self.PB_KEYS, f"FMOEntryID={mo['FTreeEntity_FEntryId']} and FMaterialID2.FNumber='{_q(code)}'", 'FID,FEntity_FSeq')
        if not rows:
            raise ConnError(_tr('金蝶生产订单 {wo} 的用料清单里没有物料 {code}；请先在金蝶里改用料清单', wo=wo, code=code))
        if rows[0]['FDocumentStatus'] != 'C':
            raise ConnError(_tr('金蝶生产用料清单 {code} 没审核，不能领料', code=rows[0]['FBillNo']))
        m = self.mats([code])[code]
        day = str(p.get('time') or db.clock.now())[:10]
        lot = self._lot(m, code, p, day, out=True)
        number = self.bill_no(p['code'])
        res, left = [], q
        # 还能领多少，按金蝶自己的算法：应发 − 领料选单数 + 良品退料 + 来料不良退料；还能退多少：已领 + 补领 − 退料选单数
        out = [(r, max(_f(r['FBasePickedQty']) + _f(r['FBaseRepickedQty']) - _f(r['FBaseSelPrcdReturnQty']), 0) if back else
                max(_f(r['FBaseMustQty']) - _f(r['FBaseSelPickedQty']) + _f(r['FBaseGoodReturnQty']) + _f(r['FBaseIncDefectReturnQty']), 0)) for r in rows]
        what = 'unpick' if back else 'pick'
        cur = self.find(what, number)
        if cur:          # 上次存过：数量按已存的接着走，剩下的看补料单
            res.append(self.post(what, number, {}, cur['lines']))
            left = round(q - sum(cur['lines'].values()), 6)
            out = []
        take = []
        for r, room in out:
            n = round(min(room, left), 6)
            if n > EPS:
                take.append((r, n))
                left = round(left - n, 6)
        if back and left > EPS and not cur:
            raise ConnError(_tr('退料 {q:g} 超过金蝶已领的数量（还能退 {v:g}）', q=q, v=q - left))
        if take:
            res.append(self._issue_bill(what, number, take, mo, m, code, p, lot, day))
        if left > EPS:          # 超领
            if self.cfg.get('over_issue') == 'error':
                raise ConnError(_tr('领料 {q:g} 超过金蝶用料清单应领的数量，多出 {v:g}', q=q, v=left))
            res.append(self._issue_bill('feed', self.bill_no(p['code'], 'B'), [(rows[0], left)], mo, m, code, p, lot, day))
        return res[0] if len(res) == 1 else {'bills': res}

    def _issue_bill(self, what, number, take, mo, m, code, p, lot, day):
        org = _no(self.org('stock'))
        rule, qf = {'pick': ('PRD_PPBOM2PICKMTRL_NORMAL', 'BaseActualQty'), 'unpick': ('PRD_PPBOM2RETURNMTRL', 'BaseQty'), 'feed': ('PRD_PPBOM2FEEDMTRL', 'BaseActualQty')}[what]
        back, feed = what == 'unpick', what == 'feed'          # 三种单据同一个意思的字段名不一样
        ents = []
        for r, n in take:          # 内码写在物料后面：物料一赋值，金蝶会把这些内码、车间清空
            ents.append({**self._link('FEntity', rule, 'T_PRD_PPBOMENTRY', r['FID'], r['FEntity_FEntryID'], **{qf: n}),
                         'FMaterialId': _no(code), 'FUnitID': _no(m['FBaseUnitId.FNumber']), 'FBaseUnitId': _no(m['FBaseUnitId.FNumber']),
                         'FStockUnitId': _no(m['FStoreUnitID.FNumber'] or m['FBaseUnitId.FNumber']), **({'FReturnType': '1', 'FAPPQty': n, 'FQty': n} if back else {'FAppQty': n, 'FActualQty': n}),
                         **self._own(), 'FStockId': self._wh_of(p), 'FStockStatusId': self._good(), **lot, 'FParentOwnerTypeId': 'BD_OwnerOrg', 'FParentOwnerId': org,
                         'FParentMaterialId': _no(mo['FMaterialId.FNumber']), 'FReserveType': '1',
                         'FOperId': r['FOperID'], 'FPPBomEntryId': r['FEntity_FEntryID'], 'FMoEntryId': mo['FTreeEntity_FEntryId'], 'FPPBomBillNo': r['FBillNo'], 'FMoBillNo': mo['FBillNo'], 'FMoId': mo['FID'], 'FMoEntrySeq': mo['FTreeEntity_FSeq'],
                         'FEntrySrcBillType' if feed else 'FSrcBillType': 'PRD_PPBOM', 'FEntrySrcBillNo' if feed else 'FSrcBillNo': r['FBillNo'],
                         'FEntrySrcInterId': r['FID'], 'FEntrySrcEnteryId': r['FEntity_FEntryID'], 'FEntrySrcEntrySeq': r['FEntity_FSeq'],
                         'FWorkShopId1' if back else 'FEntryWorkShopId': _no(mo.get('FWorkShopID.FNumber'))})
        return self.post(what, number, {'FBillType': {'FNUMBER': self.TYPES[what]}, 'FDate': day, 'FStockOrgId': org, 'FPrdOrgId': _no(self.org('prd')), 'FOwnerTypeId0': 'BD_OwnerOrg',
                                        'FDescription': self._note(_tr('工单'), p['work_order']), 'FEntity': ents}, {code: round(sum(n for _, n in take), 6)})

    # ───────────────── 回写：销售 / 采购 ─────────────────
    SO_KEYS = ('FID,FBillNo,FSaleOrderEntry_FEntryID,FSaleOrderEntry_FSeq,FMaterialId.FNumber,FUnitID.FNumber,FQty,FBaseUnitQty,FPriceUnitId.FNumber,FPriceUnitQty,FTaxPrice,FEntryTaxRate,FIsFree,'
               'FDocumentStatus,FCloseStatus,FMrpCloseStatus,FMrpTerminateStatus,FCustId.FNumber,FReceiveId.FNumber,FSettleId.FNumber,FChargeId.FNumber,FSaleDeptId.FNumber,FSalerId.FNumber,FSaleOrgId.FNumber,'
               'FSettleCurrId.FNumber,FLocalCurrId.FNumber,FExchangeTypeId.FNumber,FExchangeRate,FBaseCanOutQty')
    PO_KEYS = ('FID,FBillNo,FPOOrderEntry_FEntryID,FPOOrderEntry_FSeq,FMaterialId.FNumber,FUnitId.FNumber,FQty,FBaseUnitQty,FPriceUnitId.FNumber,FPriceUnitQty,FTaxPrice,FEntryTaxRate,FGiveAway,'
               'FDocumentStatus,FCloseStatus,FMRPCloseStatus,FMRPTerminateStatus,FSupplierId.FNumber,FPurchaseDeptId.FNumber,FPurchaserId.FNumber,FPurchaseOrgId.FNumber,'
               'FSettleCurrId.FNumber,FLocalCurrId.FNumber,FExchangeTypeId.FNumber,FExchangeRate,FPriceTimePoint')

    def _order_lines(self, what, order, lines, ent):
        """给每行单据找到订单分录：先用拉取时记下的行内码，没有再按 订单号 + 物料 + 行号 找。返回 [(行, 订单分录)]。"""
        keys, ek = (self.SO_KEYS, 'FSaleOrderEntry_FEntryID') if what == 'sales_order' else (self.PO_KEYS, 'FPOOrderEntry_FEntryID')
        name = _tr('销售订单') if what == 'sales_order' else _tr('采购订单')
        ids = [str(ln['ext_line']) for ln in lines if str(ln.get('ext_line') or '').isdigit()]
        f = [f'{ek} in ({",".join(sorted(set(ids)))})'] if ids else []
        if len(ids) < len(lines) and order:
            f.append(f"FBillNo='{_q(order)}'")
        rows = self.rows(self.form(what), keys, ' or '.join(f), f'FID,{ent}_FSeq') if f else []
        by = {str(r[ek]): r for r in rows}
        res = []
        for ln in lines:
            r = by.get(str(ln.get('ext_line') or ''))
            if not r:
                c = [x for x in rows if x['FBillNo'] == order and x['FMaterialId.FNumber'] == ln['material']]
                sq = int(ln.get('so_line_seq') or ln.get('po_line_seq') or 0)
                r = next((x for x in c if int(x[f'{ent}_FSeq']) * 10 == sq), c[0] if len(c) == 1 else None)
            if not r or r['FMaterialId.FNumber'] != ln['material']:
                res.append((ln, None))
                continue
            if r['FDocumentStatus'] != 'C':
                raise ConnError(_tr('金蝶{name} {code} 正在修改（没审核），审核后会自动重试', name=name, code=r['FBillNo']))
            if r['FCloseStatus'] == 'B' or 'B' in (r.get('FMrpCloseStatus'), r.get('FMRPCloseStatus'), r.get('FMrpTerminateStatus'), r.get('FMRPTerminateStatus')):
                raise ConnError(_tr('金蝶{name} {code} 第 {seq} 行已经关闭；要继续出入库，请在金蝶里反关闭', name=name, code=r['FBillNo'], seq=r[f'{ent}_FSeq']))
            res.append((ln, r))
        return res

    @staticmethod
    def _per(a, b):
        """每个订单单位 = 多少基本单位。"""
        return _f(a) / _f(b) if _f(b) else 1.0

    def push_delivery(self, p, ev):
        """销售发货 → 销售出库单（关联销售订单；价格、税率、币别、客户的收货方 / 结算方都从金蝶的订单带，不用 MES 里的）。"""
        lines = [ln for ln in p['lines'] if _f(ln.get('qty')) > EPS]
        if not lines:
            return {'skipped': _tr('没有明细')}
        pairs = self._order_lines('sales_order', p.get('sales_order'), lines, 'FSaleOrderEntry')
        number = self.bill_no(p['code'])
        if any(r is None for _, r in pairs):
            m = self._no_order(_tr('销售订单'), f"{p.get('sales_order') or ''} {next(ln['material'] for ln, r in pairs if r is None)}".strip(), not any(r for _, r in pairs))
            if m == 'skip':
                return {'skipped': _tr('金蝶里没有对应的销售订单')}
        mats = self.mats([ln['material'] for ln in lines])
        day, org = p['date'], _no(self.org('stock'))
        ents, exp = [], defaultdict(float)
        for ln, r in pairs:
            code, q = ln['material'], round(_f(ln['qty']), 6)
            m = mats[code]
            exp[code] += q
            e = {'FRowType': 'Standard'}
            if r:
                e.update(FSrcType='SAL_SaleOrder', FSrcBillNo=r['FBillNo'], FSoorDerno=r['FBillNo'], FSOEntryId=r['FSaleOrderEntry_FEntryID'], FOUTCONTROL=True,
                         **self._link('FEntity', 'SaleOrder-OutStock', 'T_SAL_ORDERENTRY', r['FID'], r['FSaleOrderEntry_FEntryID'], BaseUnitQty=q, SALBASEQTY=q, PRICEBASEQTY=q))
            e.update(FMaterialID=_no(code), FUnitID=_no(m['FBaseUnitId.FNumber']), FMustQty=q, FRealQty=q, FStockID=self._wh_of(ln), FStockStatusID=self._good(), **self._own('OwnerTypeID', 'OwnerID', 'KeeperTypeID', 'KeeperID'),
                     **self._lot(m, code, ln, day, out=True))
            if r:
                e.update(FSalUnitID=_no(r['FUnitID.FNumber']), FSALUNITQTY=round(q / self._per(r['FBaseUnitQty'], r['FQty']), 10), FSALBASEQTY=q,
                         FPriceUnitId=_no(r['FPriceUnitId.FNumber']), FPriceUnitQty=round(q / self._per(r['FBaseUnitQty'], r['FPriceUnitQty']), 10), FPRICEBASEQTY=q,
                         FTaxPrice=_f(r['FTaxPrice']), FEntryTaxRate=_f(r['FEntryTaxRate']), FIsFree=bool(r['FIsFree']),
                         FBaseMustQty=q, FSalBaseNum=q, FStockBaseDen=q, FSRCBIZUNITID=_no(m['FBaseUnitId.FNumber']))
            else:
                e.update(FTaxPrice=round(_f(ln.get('price')) * (1 + _f(ln.get('tax_rate')) / 100), 6), FEntryTaxRate=_f(ln.get('tax_rate')))
            ents.append(e)
        h = next((r for _, r in pairs if r), None) or {}
        cust = _no(h.get('FCustId.FNumber') or p['customer'])
        head = {'FBillTypeID': {'FNUMBER': self.TYPES['delivery']}, 'FDate': day, 'FSaleOrgId': _no(h.get('FSaleOrgId.FNumber') or self.org('sale')), 'FCustomerID': cust, 'FStockOrgId': org,
                'FReceiverID': _no(h.get('FReceiveId.FNumber')) if h.get('FReceiveId.FNumber') else cust, 'FSettleID': _no(h.get('FSettleId.FNumber')) if h.get('FSettleId.FNumber') else cust,
                'FPayerID': _no(h.get('FChargeId.FNumber')) if h.get('FChargeId.FNumber') else cust, 'FOwnerTypeIdHead': 'BD_OwnerOrg', 'FOwnerIdHead': org,
                **({'FSaleDeptID': _no(h['FSaleDeptId.FNumber'])} if h.get('FSaleDeptId.FNumber') else {}), **({'FSalesManID': _no(h['FSalerId.FNumber'])} if h.get('FSalerId.FNumber') else {}),
                'FNote': self._note(_tr('发货单'), p['code']),
                'SubHeadEntity': {'FSettleOrgID': _no(h.get('FSaleOrgId.FNumber') or self.org('sale')), **self._money(h, 'FSettleCurrID', 'FLocalCurrID', 'FExchangeTypeID', 'FExchangeRate')},
                'FEntity': ents}
        return self.post('delivery', number, head, dict(exp))

    def _money(self, h, cur, loc, tp, rate):
        c = h.get('FSettleCurrId.FNumber') or self.cfg.get('currency') or 'PRE001'
        return {cur: _no(c), loc: _no(h.get('FLocalCurrId.FNumber') or c), tp: _no(h.get('FExchangeTypeId.FNumber') or 'HLTX01_SYS'), rate: _f(h.get('FExchangeRate')) or 1.0}

    def push_receipt(self, p, ev):
        """采购收货（检验合格入库的数量）→ 采购入库单（关联采购订单）。不合格、直接退供应商的没有进库，不写。"""
        lines = [{**ln, 'qty': ln.get('accepted') if ln.get('accepted') is not None else ln.get('qty')} for ln in p['lines']]
        lines = [ln for ln in lines if _f(ln['qty']) > EPS]
        if not lines:
            return {'skipped': _tr('没有合格入库的明细')}
        pairs = self._order_lines('purchase_order', p.get('purchase_order'), lines, 'FPOOrderEntry')
        number = self.bill_no(p['code'])
        if any(r is None for _, r in pairs):
            m = self._no_order(_tr('采购订单'), f"{p.get('purchase_order') or ''} {next(ln['material'] for ln, r in pairs if r is None)}".strip(), not any(r for _, r in pairs))
            if m == 'skip':
                return {'skipped': _tr('金蝶里没有对应的采购订单')}
        mats = self.mats([ln['material'] for ln in lines])
        day, org = p['date'], _no(self.org('stock'))
        ents, exp = [], defaultdict(float)
        for ln, r in pairs:
            code, q = ln['material'], round(_f(ln['qty']), 6)
            m = mats[code]
            exp[code] += q
            e = {'FRowType': 'Standard'}
            if r:
                per = self._per(r['FBaseUnitQty'], r['FQty'])
                e.update(FSRCBILLTYPEID='PUR_PurchaseOrder', FSRCBillNo=r['FBillNo'], FPOOrderNo=r['FBillNo'], FPOORDERENTRYID=r['FPOOrderEntry_FEntryID'],
                         **self._link('FInStockEntry', 'PUR_PurchaseOrder-STK_InStock', 't_PUR_POOrderEntry', r['FID'], r['FPOOrderEntry_FEntryID'], RemainInStockBaseQty=q, BaseUnitQty=q))
            e.update(FMaterialId=_no(code), FUnitID=_no(m['FBaseUnitId.FNumber']), FMustQty=q, FRealQty=q, FStockId=self._wh_of(ln), FStockStatusId=self._good(), **self._own('OWNERTYPEID', 'OWNERID'),
                     **self._lot(m, code, ln, day))
            if r:
                e.update(FRemainInStockUnitId=_no(r['FUnitId.FNumber']), FRemainInStockQty=round(q / per, 10), FRemainInStockBaseQty=q, FPriceUnitID=_no(r['FPriceUnitId.FNumber']),
                         FPriceUnitQty=round(q / self._per(r['FBaseUnitQty'], r['FPriceUnitQty']), 10), FPriceBaseQty=q, FTaxPrice=_f(r['FTaxPrice']), FEntryTaxRate=_f(r['FEntryTaxRate']),
                         FGiveAway=bool(r['FGiveAway']), FPURBASENUM=q, FStockBaseDen=q, FSRCBIZUNITID=_no(m['FBaseUnitId.FNumber']))
            else:
                e.update(FTaxPrice=round(_f(ln.get('price')) * (1 + _f(ln.get('tax_rate')) / 100), 6), FEntryTaxRate=_f(ln.get('tax_rate')))
            ents.append(e)
        h = next((r for _, r in pairs if r), None) or {}
        po = _no(h.get('FPurchaseOrgId.FNumber') or self.org('purchase'))
        head = {'FBillTypeID': {'FNUMBER': self.TYPES['receipt']}, 'FBusinessType': 'CG', 'FDate': day, 'FStockOrgId': org, 'FDemandOrgId': org, 'FPurchaseOrgId': po,
                'FSupplierId': _no(h.get('FSupplierId.FNumber') or p['supplier']), 'FOwnerTypeIdHead': 'BD_OwnerOrg', 'FOwnerIdHead': org,
                **({'FPurchaseDeptId': _no(h['FPurchaseDeptId.FNumber'])} if h.get('FPurchaseDeptId.FNumber') else {}),
                **({'FPurchaserId': _no(h['FPurchaserId.FNumber'])} if h.get('FPurchaserId.FNumber') else {}),
                'FInStockFin': {'FSettleOrgId': po, 'FPriceTimePoint': h.get('FPriceTimePoint') or '1', **self._money(h, 'FSettleCurrId', 'FLocalCurrId', 'FExchangeTypeId', 'FExchangeRate')},
                'FInStockEntry': ents}
        return self.post('receipt', number, head, dict(exp))

    # ───────────────── 回写：退货 ─────────────────
    def _src_rows(self, what, code, ent, more):
        """MES 发货单 / 收货单当时写进金蝶的那张单据的明细。"""
        if not code:
            return []
        mat = {'delivery': 'FMaterialID', 'receipt': 'FMaterialId'}[what]
        base = f'FID,FBillNo,FDocumentStatus,{ent}_FEntryID,{ent}_FSeq,{mat}.FNumber,FLot.FNumber,FStockId.FNumber,FRealQty,FBaseUnitQty,FPriceUnitId.FNumber,FPriceUnitQty,FTaxPrice,FEntryTaxRate,'
        return [{**r, 'mat': r[f'{mat}.FNumber'], 'entry': r[f'{ent}_FEntryID'], 'left': _f(r['FBaseUnitQty'])} for r in
                self.rows(self.form(what), base + more, f"FBillNo='{_q(self.bill_no(code))}'", f'FID,{ent}_FSeq')]

    @staticmethod
    def _spread(ln, src):
        """退货行分摊到源单行上：物料一样、批号一样（源单没批号就不管），一行不够接着用下一行。"""
        q, res = round(_f(ln['qty']), 6), []
        for r in src:
            if r['mat'] == ln['material'] and (not ln.get('lot') or not r['FLot.FNumber'] or r['FLot.FNumber'] == ln['lot']) and r['left'] > EPS and q > EPS:
                n = round(min(q, r['left']), 6)
                r['left'] -= n
                q = round(q - n, 6)
                res.append((r, n))
        return res, q

    def push_return(self, p, ev):
        """销售退货收货 → 销售退货单（关联原来的销售出库单）。返修 / 报废的退货在 MES 里不进良品库存，要配 return_wh（金蝶的不良品仓）才写。"""
        lines = [ln for ln in p.get('lines') or [] if _f(ln.get('qty')) > EPS]
        if not lines:
            return {'skipped': _tr('没有明细')}
        good = p.get('disposition') in (None, 'restock')
        if not good and not self.cfg.get('return_wh'):
            raise ConnError(_tr('这张退货是返修 / 报废，不进良品仓；请在对接配置里填 return_wh（金蝶的不良品仓编码），或者在金蝶里手工做退货单'))
        src = self._src_rows('delivery', p.get('delivery_order'), 'FEntity', 'FSoorDerno,FSOEntryId,FSalUnitID.FNumber,FSALUNITQTY,FCustomerID.FNumber,FReceiverID.FNumber,FSettleID.FNumber,FPayerID.FNumber,'
                             'FSaleDeptID.FNumber,FSalesManID.FNumber,FSaleOrgId.FNumber,FSettleCurrID.FNumber,FLocalCurrID.FNumber,FExchangeTypeID.FNumber,FExchangeRate')
        if not src:
            if self._no_order(_tr('销售出库单'), self.bill_no(p.get('delivery_order') or '') or p['code'], False) == 'skip':
                return {'skipped': _tr('金蝶里没有对应的销售出库单')}
        mats = self.mats([ln['material'] for ln in lines])
        day, org, h = str(p.get('date') or db.clock.now())[:10], _no(self.org('stock')), src[0]
        ents, exp = [], defaultdict(float)
        for ln in lines:
            code, m = ln['material'], mats[ln['material']]
            got, rest = self._spread(ln, src)
            if rest > EPS:
                raise ConnError(_tr('物料 {m} 退货 {q:g}，超过金蝶销售出库单 {no} 里的数量', m=code, q=_f(ln['qty']), no=h['FBillNo']))
            for r, q in got:
                exp[code] += q
                ents.append({'FRowType': 'Standard', 'FSrcBillTypeID': 'SAL_OUTSTOCK', 'FSrcBillNo': r['FBillNo'], 'FOrderNo': r['FSoorDerno'], 'FSOEntryId': r['FSOEntryId'],
                             **self._link('FEntity', 'OutStock-SalReturnStock', 'T_SAL_OUTSTOCKENTRY', r['FID'], r['entry'], BaseunitQty=q, SalBaseQty=q, PriceBaseQty=q),
                             'FMaterialId': _no(code), 'FUnitID': _no(m['FBaseUnitId.FNumber']), 'FMustqty': q, 'FRealQty': q, **self._own(),
                             'FStockId': self._wh_of(ln) if good else _no(self.cfg['return_wh']), 'FStockstatusId': self._good(), **self._lot(m, code, {**ln, 'lot': ln.get('lot') or r['FLot.FNumber']}, day, out=True),
                             'FReturnType': _no(self.cfg.get('return_type') or 'THLX01_SYS'), 'FDeliveryDate': day, 'FSalUnitID': _no(r['FSalUnitID.FNumber']),
                             'FSalUnitQty': round(q / self._per(r['FBaseUnitQty'], r['FSALUNITQTY']), 10), 'FSalBaseQty': q, 'FPriceUnitId': _no(r['FPriceUnitId.FNumber']),
                             'FPriceUnitQty': round(q / self._per(r['FBaseUnitQty'], r['FPriceUnitQty']), 10), 'FPriceBaseQty': q, 'FTaxPrice': _f(r['FTaxPrice']), 'FEntryTaxRate': _f(r['FEntryTaxRate']),
                             'FSalBaseNum': q, 'FStockBaseDen': q, 'FSRCBIZUNITID': _no(m['FBaseUnitId.FNumber'])})
        cust = _no(h['FCustomerID.FNumber'])
        return self.post('sales_return', self.bill_no(p['code']), {
            'FBillTypeID': {'FNUMBER': self.TYPES['sales_return']}, 'FDate': day, 'FSaleOrgId': _no(h['FSaleOrgId.FNumber']), 'FStockOrgId': org, 'FRetcustId': cust,
            'FReceiveCustId': _no(h['FReceiverID.FNumber']) if h['FReceiverID.FNumber'] else cust, 'FSettleCustId': _no(h['FSettleID.FNumber']) if h['FSettleID.FNumber'] else cust,
            'FPayCustId': _no(h['FPayerID.FNumber']) if h['FPayerID.FNumber'] else cust, 'FOwnerTypeIdHead': 'BD_OwnerOrg', 'FOwnerIdHead': org,
            **({'FSaledeptid': _no(h['FSaleDeptID.FNumber'])} if h['FSaleDeptID.FNumber'] else {}), **({'FSalesManId': _no(h['FSalesManID.FNumber'])} if h['FSalesManID.FNumber'] else {}),
            'FHeadNote': self._note(_tr('退货单'), p['code']),
            'SubHeadEntity': {'FSettleOrgId': _no(h['FSaleOrgId.FNumber']), 'FSettleCurrId': _no(h['FSettleCurrID.FNumber']), 'FLocalCurrId': _no(h['FLocalCurrID.FNumber']),
                              'FExchangeTypeId': _no(h['FExchangeTypeID.FNumber']), 'FExchangeRate': _f(h['FExchangeRate']) or 1.0},
            'FEntity': ents}, dict(exp))

    def push_supplier_return(self, p, ev):
        """退供应商出库 → 采购退料单（关联原来的采购入库单）。来料检验不合格直接退的（kind = iqc）没进过库，金蝶里也没入，不写。"""
        if p.get('kind') == 'iqc':
            return {'skipped': _tr('来料不合格直接退供应商，没有入过库')}
        lines = [ln for ln in p.get('lines') or [] if _f(ln.get('qty')) > EPS]
        if not lines:
            return {'skipped': _tr('没有明细')}
        src = self._src_rows('receipt', p.get('purchase_receipt'), 'FInStockEntry', 'FPOOrderNo,FPOORDERENTRYID,FRemainInStockUnitId.FNumber,FRemainInStockQty,FSupplierId.FNumber,FPurchaseDeptId.FNumber,'
                             'FPurchaserId.FNumber,FPurchaseOrgId.FNumber,FDemandOrgId.FNumber,FSettleCurrId.FNumber,FLocalCurrId.FNumber,FExchangeTypeId.FNumber,FExchangeRate,FPriceTimePoint')
        if not src:
            if self._no_order(_tr('采购入库单'), self.bill_no(p.get('purchase_receipt') or '') or p['code'], False) == 'skip':
                return {'skipped': _tr('金蝶里没有对应的采购入库单')}
        mats = self.mats([ln['material'] for ln in lines])
        day, org, h = str(p.get('date') or db.clock.now())[:10], _no(self.org('stock')), src[0]
        ents, exp = [], defaultdict(float)
        for ln in lines:
            code, m = ln['material'], mats[ln['material']]
            got, rest = self._spread(ln, src)
            if rest > EPS:
                raise ConnError(_tr('物料 {m} 退货 {q:g}，超过金蝶采购入库单 {no} 里的数量', m=code, q=_f(ln['qty']), no=h['FBillNo']))
            for r, q in got:
                exp[code] += q
                cu = r['FRemainInStockUnitId.FNumber'] or m['FBaseUnitId.FNumber']
                cq = round(q / self._per(r['FBaseUnitQty'], r['FRemainInStockQty']), 10) if _f(r['FRemainInStockQty']) else q
                pq = round(q / self._per(r['FBaseUnitQty'], r['FPriceUnitQty']), 10)
                ents.append({'FRowType': 'Standard', 'FSRCBillTypeId': 'STK_InStock', 'FSRCBillNo': r['FBillNo'], 'FORDERNO': r['FPOOrderNo'], 'FPOORDERENTRYID': r['FPOORDERENTRYID'],
                             **self._link('FPURMRBENTRY', 'STK_InStock-PUR_MRB', 'T_STK_INSTOCKENTRY', r['FID'], r['entry'], CarryBaseQty=q, BASEUNITQTY=q),
                             'FMATERIALID': _no(code), 'FUnitID': _no(m['FBaseUnitId.FNumber']), 'FRMMUSTQTY': q, 'FRMREALQTY': q, 'FREPLENISHQTY': q, 'FKEAPAMTQTY': q,
                             'FSTOCKID': self._wh_of(ln), 'FStockStatusId': self._good(), **self._own('OWNERTYPEID', 'OWNERID', 'KEEPERTYPEID', 'KEEPERID'),
                             **self._lot(m, code, {**ln, 'lot': ln.get('lot') or r['FLot.FNumber']}, day, out=True), 'FPRICEUNITID': _no(r['FPriceUnitId.FNumber']), 'FPRICEUNITQTY': pq, 'FPriceBaseQty': q,
                             'FTAXPRICE': _f(r['FTaxPrice']), 'FENTRYTAXRATE': _f(r['FEntryTaxRate']), 'FCarryUnitId': _no(cu), 'FCarryQty': cq, 'FCarryBaseQty': q,
                             'FPurBaseNum': q, 'FStockBaseDen': q, 'FSrcBizUnitID': _no(m['FBaseUnitId.FNumber'])})
        return self.post('purchase_return', self.bill_no(p['code']), {
            'FBillTypeID': {'FNUMBER': self.TYPES['purchase_return']}, 'FBusinessType': 'CG', 'FDate': day, 'FMRTYPE': 'B', 'FMRMODE': self.cfg.get('return_mode') or 'A', 'FREPLENISHMODE': 'A',
            'FStockOrgId': org, 'FRequireOrgId': _no(h['FDemandOrgId.FNumber'] or self.org('stock')), 'FPurchaseOrgId': _no(h['FPurchaseOrgId.FNumber']), 'FSupplierID': _no(h['FSupplierId.FNumber']),
            'FOwnerTypeIdHead': 'BD_OwnerOrg', 'FOwnerIdHead': org, **({'FPURCHASEDEPTID': _no(h['FPurchaseDeptId.FNumber'])} if h['FPurchaseDeptId.FNumber'] else {}),
            **({'FPURCHASERID': _no(h['FPurchaserId.FNumber'])} if h['FPurchaserId.FNumber'] else {}), 'FDESCRIPTION': self._note(_tr('退供单'), p['code']),
            'FPURMRBFIN': {'FSettleOrgId': _no(h['FPurchaseOrgId.FNumber']), 'FSettleCurrId': _no(h['FSettleCurrId.FNumber']), 'FLOCALCURRID': _no(h['FLocalCurrId.FNumber']),
                           'FEXCHANGETYPEID': _no(h['FExchangeTypeId.FNumber']), 'FEXCHANGERATE': _f(h['FExchangeRate']) or 1.0, 'FPRICETIMEPOINT': h['FPriceTimePoint'] or '1'},
            'FPURMRBENTRY': ents}, dict(exp))

    # ───────────────── 库存 ─────────────────
    def _waiting(self):
        """这个对接器还没传成功的单据数（库存变化本身不算）。"""
        dt, et = ERP_TABLES['erp_delivery'], ERP_TABLES['erp_event']
        with db.engine.connect() as c:
            return c.execute(sa.select(sa.func.count()).select_from(dt.join(et, et.c.id == dt.c.event)).where(
                (dt.c.channel == f'connector:{self.code}') & dt.c.status.notin_(('sent', 'closed')) & (et.c.event != 'stock.changed'))).scalar() or 0

    def _mes_stock(self, mats=None):
        """MES 现存量，按对应到的金蝶仓库合计：{(物料, 金蝶仓库): 数量}；几个 MES 仓库对一个金蝶仓库的加在一起。"""
        st, mt, wt = TABLES['stock'], TABLES['material'], TABLES['warehouse']
        q = sa.select(mt.c.code, wt.c.code, sa.func.sum(st.c.qty)).select_from(st.join(mt, mt.c.id == st.c.material).join(wt, wt.c.id == st.c.warehouse)).group_by(mt.c.code, wt.c.code)
        if mats is not None:
            q = q.where(mt.c.code.in_(sorted(mats)))
        with db.engine.connect() as c:
            rows = c.execute(q).all()
        res = defaultdict(float)
        for m, w, n in rows:
            res[(m, self.wh(w))] += _f(n)
        return res

    def push_stock(self, p, ev):
        """库存变化。默认只对账（对账接口 stock_compare）、不过账：把差额直接写成其他出入库，会把漏传、传错的单据盖住，成本也跟着错。
        确实要金蝶的库存跟着 MES 走的（MES 做主、金蝶只看数），config.stock_mode = adjust 才写，而且要等别的单据都传成功；按两边当前的库存算差额，不用事件里的旧数。"""
        if self.cfg.get('stock_mode') != 'adjust':
            return {'skipped': _tr('库存只对账，不过账')}
        n = self._waiting()
        if n:
            raise ConnError(_tr('还有 {n} 张单据没有传到金蝶，等它们传完再校准库存', n=n))
        keys = {(it['material'], self.wh(it['warehouse'])) for it in p.get('items') or [] if it.get('material') and it.get('warehouse')}
        codes = {m for m, _ in keys}
        mes, mats = self._mes_stock(codes), self.mats(codes, strict=False)
        left = sorted({m for m in codes if m not in mats or mats[m]['FIsBatchManage']})          # 管批号的不知道该补哪个批，金蝶里没有的物料没法写：都不动，留在对账表上
        if codes and set(left) == codes:
            return {'skipped': _tr('物料 {m} 在金蝶里管批号或者没有这个物料，不能按总数校准；差额看库存对账，在金蝶里做盘点', m=_tr('、').join(left[:10]))}
        items = [(m, w, mes.get((m, w), 0.0)) for m, w in sorted(keys) if m not in left]
        have = defaultdict(float)
        for (m, w, _), q in self.stock(codes).items():
            have[(m, w)] += q
        dept, day, org, res = self._dept(_tr('其他入库 / 其他出库单')), str(p.get('time') or db.clock.now())[:10], _no(self.org('stock')), {'diffs': 0, **({'left': left} if left else {})}
        for what, sign in (('other_in', 1), ('other_out', -1)):
            ents, exp = [], defaultdict(float)
            for m, w, q in items:
                d = round((q - have.get((m, w), 0.0)) * sign, 6)
                if d <= EPS:
                    continue
                exp[m] += d
                qty = {'FQty': d}
                ents.append({'FMATERIALID': _no(m), 'FUnitID': _no(mats[m]['FBaseUnitId.FNumber']), 'FSTOCKID': _no(w), 'FSTOCKSTATUSID': self._good(), **qty, **self._own('OWNERTYPEID', 'OWNERID', 'KEEPERTYPEID', 'KEEPERID')}
                            if sign > 0 else {'FMaterialId': _no(m), 'FUnitID': _no(mats[m]['FBaseUnitId.FNumber']), 'FStockId': _no(w), 'FStockStatusId': self._good(), **qty, **self._own()})
            if ents:
                res[what] = self.post(what, self.bill_no(ev.get('doc_code') or f"CK{ev.get('id')}", 'I' if sign > 0 else 'O'), {
                    'FBillTypeID': {'FNUMBER': self.TYPES[what]}, 'FStockOrgId': org, 'FStockDirect': 'GENERAL', 'FDate': day, **({'FDEPTID': dept, 'FOwnerTypeIdHead': 'BD_OwnerOrg', 'FOwnerIdHead': org} if sign > 0
                                                                                                                                else {'FDeptId': dept, 'FPickOrgId': org, 'FBizType': '0', 'FOwnerTypeIdHead': 'BD_OwnerOrg', 'FOwnerIdHead': org}),
                    'FBASECURRID': _no(self.cfg.get('currency') or 'PRE001'), 'FNOTE': self._note(_tr('库存校准'), ev.get('doc_code') or ''), 'FEntity': ents}, dict(exp))
                res['diffs'] += len(ents)
        return res

    def compare(self):
        """MES 和金蝶的库存对账（物料 × 仓库，基本单位）：只列对不上的。两边的物料、仓库按编码对。"""
        mt, wt = TABLES['material'], TABLES['warehouse']
        with db.engine.connect() as c:
            names = {r.code: r.name for r in c.execute(sa.select(mt.c.code, mt.c.name))}
            whs = {self.wh(r.code) for r in c.execute(sa.select(wt.c.code)).all()}
        a = self._mes_stock()
        b = defaultdict(float)
        for (m, w, _), q in self.stock().items():
            if m in names and w in whs:          # MES 里没有的物料、没对应上的金蝶仓库不比
                b[(m, w)] += q
        only = sorted({m for m, _ in a if a} - {r['FNumber'] for r in self.rows(self.form('material'), 'FNumber', f"FUseOrgId.FNumber='{_q(self.org('stock'))}'", 'FNumber')})
        items = [{'material': m, 'name': names.get(m), 'warehouse': w, 'mes': round(a.get((m, w), 0), 4), 'erp': round(b.get((m, w), 0), 4), 'diff': round(a.get((m, w), 0) - b.get((m, w), 0), 4)}
                 for m, w in sorted(set(a) | set(b)) if m not in only and abs(a.get((m, w), 0) - b.get((m, w), 0)) > 1e-4]
        return {'items': items, 'compared': len({k for k in set(a) | set(b) if k[0] not in only}), 'mes_only': only[:200], 'waiting': self._waiting()}

    # ───────────────── 测试与上线体检 ─────────────────
    def test(self):
        self.login(fresh=True)
        try:
            r = self.rows(self.form('org'), 'FNumber,FName', f"FNumber='{_q(self.org())}'")
        except ConnDown:
            raise
        except ConnError:          # 只是没有"组织机构"的查看权限，不影响对接
            self.rows(self.form('material'), 'FNumber', '', 'FNumber', top=1)
            return {'ok': True, 'account': self.cfg.get('acct_id'), 'org': self.org()}
        if not r:
            raise ConnError(_tr('登录成功，但是没有组织 {org}（或者这个用户没有权限）', org=self.org()))
        return {'ok': True, 'account': self.cfg.get('acct_id'), 'org': f"{r[0]['FNumber']} {r[0]['FName']}"}

    def check(self):
        """上线体检。每项 {name, ok: True / False / None（提醒）, detail}；连不上时只返回登录这一项。"""
        from .connectors import push_events
        res = []

        def add(name, ok, detail=''):
            res.append({'name': name, 'ok': ok, 'detail': detail})
        try:
            t = self.test()
            add(_tr('登录'), True, t['org'])
        except ConnError as ex:
            add(_tr('登录'), False, str(ex))
            if '权限' not in str(ex):
                return res
        evs = push_events(self.row)
        blind = not res[0]['ok']          # 登录得上、但连物料都不让看：别的都查不了，只把缺的权限一次列全

        def step(name, fn):
            try:
                fn(name)
            except ConnError as ex:
                add(name, False, str(ex))

        def many(v, n=12):
            v = sorted(map(str, v))
            return _tr('、').join(v[:n]) + (_tr(' 等 {n} 个', n=len(v)) if len(v) > n else '')

        def orgs(name):
            want = {self.org(k) for k in ('org', 'sale', 'stock', 'prd', 'purchase')}
            got = {r['FNumber'] for r in self.rows(self.form('org'), 'FNumber', f'FNumber in ({_in(want)})')}
            add(name, want <= got, many(got) if want <= got else _tr('金蝶里没有组织 {v}', v=many(want - got)))

        def warehouses(name):
            t = TABLES['warehouse']
            with db.engine.connect() as c:
                ws = [r.code for r in c.execute(sa.select(t.c.code))]
            erp = {r['FNumber']: r for r in self.rows(self.form('warehouse'), 'FNumber,FName,FIsOpenLocation', f"FUseOrgId.FNumber='{_q(self.org('stock'))}' and FDocumentStatus='C' and FForbidStatus='A'", 'FNumber')}
            bad = [f'{w} → {self.wh(w)}' for w in ws if self.wh(w) not in erp]
            add(name, not bad, _tr('对不上：{v}。在仓库档案填"ERP 编码"，或在对接配置里填 wh_map', v=many(bad)) if bad else _tr('{n} 个仓库都对得上', n=len(ws)))
            loc = [w for w in ws if (erp.get(self.wh(w)) or {}).get('FIsOpenLocation')]
            if loc:
                add(_tr('仓位管理'), False, _tr('这些仓库在金蝶里开了仓位管理，回写的单据不带仓位，会被拒绝：{v}', v=many(loc)))

        def materials(name):
            mt, lt = TABLES['material'], ERP_TABLES['erp_link']
            with db.engine.connect() as c:
                mes = {r.code: dict(r._mapping) for r in c.execute(sa.select(mt.c.code, mt.c.unit, mt.c.lot_ctrl, mt.c.mtype))}
                linked = {r[0] for r in c.execute(sa.select(lt.c.ext_code).where((lt.c.entity == 'material') & (lt.c.system == self.kind)))}
            um = self.cfg.get('unit_map') or {}
            erp = {r['FNumber']: r for r in self.rows(self.form('material'), 'FNumber,FBaseUnitId.FNumber,FBaseUnitId.FName,FIsBatchManage,FIsKFPeriod,FIsSNManage',
                                                      f"FUseOrgId.FNumber='{_q(self.org())}' and FDocumentStatus='C' and FForbidStatus='A'", 'FNumber')}
            both = set(mes) & set(erp)
            add(name, bool(both), _tr('金蝶 {a} 个，MES {b} 个，编码一致 {n} 个', a=len(erp), b=len(mes), n=len(both)))
            unit = [_tr('{a}（{b}）', a=m, b=f"{mes[m]['unit']} / {erp[m]['FBaseUnitId.FName']}") for m in both
                    if (mes[m]['unit'] or '') not in (erp[m]['FBaseUnitId.FNumber'], erp[m]['FBaseUnitId.FName'], um.get(erp[m]['FBaseUnitId.FNumber']), um.get(erp[m]['FBaseUnitId.FName']))]
            add(_tr('物料单位'), not unit, _tr('和金蝶的基本单位不一样，数量会错：{v}', v=many(unit)) if unit else _tr('一致'))
            lot = [m for m in both if erp[m]['FIsBatchManage'] and not mes[m]['lot_ctrl']]
            add(_tr('批号管理'), not lot, _tr('金蝶里管批号、MES 里没开批次管理，回写会因为没有批号失败：{v}', v=many(lot)) if lot else _tr('一致'))
            sn = [m for m in both if erp[m]['FIsSNManage']]
            if sn:
                add(_tr('序列号管理'), None, _tr('这些物料在金蝶里管序列号，回写的单据不带序列号：{v}', v=many(sn)))
            return linked

        def orders(name):
            f = f"FPrdOrgId.FNumber='{_q(self.org('prd'))}' and FDocumentStatus='C' and FCancelStatus='A'"
            n = defaultdict(int)
            for r in self.rows(self.form('work_order'), 'FTreeEntity_FEntryId,FStatus', f + " and FStatus in ('1','2','3','4')", 'FTreeEntity_FEntryId'):
                n[str(r['FStatus'])] += 1
            add(name, None if (n.get('1') or n.get('2')) else True, _tr('计划 {a} 行（下达后才会同步到 MES），下达 {b} 行，开工 {c} 行', a=n.get('1', 0) + n.get('2', 0), b=n.get('3', 0), c=n.get('4', 0)))
            wt, lt = TABLES['work_order'], ERP_TABLES['erp_link']
            with db.engine.connect() as c:
                own = [r[0] for r in c.execute(sa.select(wt.c.code).where(wt.c.status.in_(('released', 'in_progress')) & wt.c.id.notin_(sa.select(lt.c.local_id).where(
                    (lt.c.entity == 'work_order') & lt.c.local_id.is_not(None)))))]
            if own and evs & {'wo.completion', 'wo.stocked', 'material.issued'}:
                add(_tr('不是金蝶来的工单'), None, _tr('MES 里有 {n} 张工单不是从金蝶同步来的，完工后回写会因为找不到生产订单停住：{v}', n=len(own), v=many(own)))

        def running(name):
            """上线切换：金蝶里已经做了一半的订单。MES 拉进来是订单全数，前面那部分 MES 不知道。"""
            sd = f" and FDate>='{_q(self.cfg['start_date'])}'" if self.cfg.get('start_date') else ''
            part = {
                _tr('生产订单'): len(self.rows(self.form('work_order'), 'FTreeEntity_FEntryId', f"FPrdOrgId.FNumber='{_q(self.org('prd'))}' and FDocumentStatus='C' and FCancelStatus='A' and FStatus in ('3','4') and FStockInQuaSelAuxQty>0{sd}", limit=2000, top=2000)),
                _tr('销售订单'): len({r['FID'] for r in self.rows(self.form('sales_order'), 'FID,FSaleOrderEntry_FEntryID', f"FSaleOrgId.FNumber='{_q(self.org('sale'))}' and FDocumentStatus='C' and FCloseStatus='A' and FBaseStockOutQty>0{sd}", 'FID', top=2000)}),
                _tr('采购订单'): len({r['FID'] for r in self.rows(self.form('purchase_order'), 'FID,FPOOrderEntry_FEntryID', f"FPurchaseOrgId.FNumber='{_q(self.org('purchase'))}' and FDocumentStatus='C' and FCloseStatus='A' and FBASESTOCKINQTY>0{sd}", 'FID', top=2000)})}
            v = _tr('、').join(f'{k} {n}' for k, n in part.items() if n)
            with db.engine.connect() as c:
                live = c.execute(sa.select(sa.func.count()).select_from(ERP_TABLES['erp_delivery']).where((ERP_TABLES['erp_delivery'].c.channel == f'connector:{self.code}') & (ERP_TABLES['erp_delivery'].c.status == 'sent'))).scalar()
            if not live:          # 已经在用了就不用提醒了
                add(name, None if v else True, _tr('有做了一半的老单：{v}。MES 按订单全数拉取，建议填上线日期 start_date，老单在金蝶里做完，新单走 MES', v=v) if v else _tr('没有做了一半的老单'))

        def rights(name):
            """逐项试权限，都不会真的写数据：没有明细的单据存不进去，提交 / 审核一个不存在的单号、开工一个不存在的内码；没有权限时金蝶先报权限（MsgCode 2）。"""
            need = {'wo.completion': ['completion'], 'wo.stocked': ['completion'], 'delivery.posted': ['delivery'], 'receipt.posted': ['receipt'], 'material.issued': ['pick', 'unpick', 'feed'],
                    'return.received': ['sales_return'], 'supplier_return.shipped': ['purchase_return']}
            if self.cfg.get('stock_mode') == 'adjust':
                need['stock.changed'] = ['other_in', 'other_out']
            ws = sorted({w for e in evs for w in need.get(e, [])})
            mode, lack, other = self.cfg.get('auto_audit', True), {}, []
            names = {self.form(k): _tr(v) for k, v in self.NAMES.items()}

            def ask(form, what, key, body):
                j = self.call(key, body)
                st = _status(j) or {}
                if st.get('MsgCode') == 2:
                    lack.setdefault(form, []).append(what)
                elif '许可' in _kd_err(j):          # 没买 / 没分配这个模块的许可
                    other.append(_tr('{a}：{b}', a=names.get(form, form), b=_kd_err(j)[:80]))
            for f in [self.form(w) for w in ws] + ([self.form('work_order'), self.form('stock')] if ws else []) + ([self.form('ppbom')] if 'pick' in ws else []):
                ask(f, _tr('查看'), 'query', {'data': {'FormId': f, 'FieldKeys': 'FID', 'FilterString': 'FID=0', 'TopRowCount': 1, 'StartRow': 0, 'Limit': 1}})
            for f in [self.form(w) for w in ws]:
                ask(f, _tr('新增'), 'save', {'formid': f, 'data': {'IsVerifyBaseDataField': True, 'Model': {'FID': 0, 'FStockOrgId': _no(self.org('stock'))}}})
                for key, what in (('submit', _tr('提交')), ('audit', _tr('审核'))):
                    if mode is True or (key == 'submit' and mode == 'submit'):
                        ask(f, what, key, {'formid': f, 'data': {'Numbers': ['__MES_CHECK__']}})
            if 'completion' in ws and self.cfg.get('auto_start', True):
                ask(self.form('work_order'), _tr('执行至开工'), 'op', {'formid': self.form('work_order'), 'opNumber': 'ToStart', 'data': {'PkEntryIds': [{'Id': '2147483600', 'EntryIds': '2147483600'}]}})
            bad = [_tr('{a}（{b}）', a=names.get(f, f), b=_tr('、').join(v)) for f, v in lack.items()] + sorted(set(other))
            add(name, not bad, _tr('缺权限：{v}', v=_tr('；').join(bad)) if bad else _tr('要用到的单据都有权限'))

        def options(name):
            if {'wo.completion', 'wo.stocked'} <= set((self.row.get('config') or {}).get('push') or []):
                add(name, None, _tr('生产入库选了两种时机，按"办了生产入库才写"执行'))
            if 'material.issued' in evs:
                bf = self.rows(self.form('ppbom'), 'FEntity_FEntryID', "FDocumentStatus='C' and FIssueType in ('2','4')", 'FEntity_FEntryID', top=1)
                if bf:
                    add(name, None, _tr('用料清单里有倒冲发料的物料，金蝶会在入库时自动扣料；这些料 MES 就不要再领，否则扣两遍'))
            if self.cfg.get('stock_mode') == 'adjust':
                add(name, None if self.cfg.get('dept') else False, _tr('库存差额会自动写成其他出入库单，只适合"MES 做主、金蝶只看数"的用法') if self.cfg.get('dept') else _tr('库存校准要填部门（dept）'))
        for nm, fn in ((_tr('单据权限'), rights),) if blind else ((_tr('组织'), orgs), (_tr('仓库对应'), warehouses), (_tr('物料'), materials), (_tr('生产订单'), orders), (_tr('上线切换'), running), (_tr('单据权限'), rights), (_tr('回写选项'), options)):
            step(nm, fn)
        return res
