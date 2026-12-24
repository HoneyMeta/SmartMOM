"""金蝶云星空 WebAPI 模拟服务（测试用）。只模拟 MES 对接要用到的接口，但是脾气照着真实的星空 9.2 来（2026-12 在真实账套上逐项对过）：
  登录      AuthService.ValidateUser / LoginByAppSecret
  查询      DynamicFormService.ExecuteBillQuery：过滤条件真的会执行；出错的回应外面包两层列表；空文本回一个空格
  存 / 交 / 审  Save → Submit → Audit 三步：单号不能重复；IsVerifyBaseDataField 时编码写错会报错；超过订单数量在保存时就拒绝；库存不够在审核时才拒绝，
            而且只说"更新库存不成功"；写了 IsAutoSubmitAndAudit 也不会审核；多行分录不写 IsEntryBatchFill=false 会报错；字段先后顺序不对会报错
  操作      ExcuteOperation：生产订单 ToStart / ToRelease / ToFinish / ToClose（接口名在金蝶里就是这么拼的）
会话丢了回 MsgCode 1，没有权限回 MsgCode 2（用户 limited 什么权限都没有）。
kingdee_fields.json 是在真实系统的元数据里核对过的字段；对接器用了表里没有的字段会直接报错 —— 加字段要先在真实系统上验证，再加进表里。
测试辅助：GET /mock/state、POST /mock/reset、/mock/expire（会话失效）、/mock/fail_next {n}（接下来 n 次保存失败）、/mock/drop_next {op}（下一次这个操作做完了、但回应丢了）、
         /mock/set {form, where, values}（改数据）、/mock/data/{form} {rows}（加数据）。
单独运行：python tests/mocks/kingdee_mock.py --port 9101
"""
import json
import os
import re
import secrets
from collections import defaultdict
from datetime import datetime

from fastapi import Body, FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse

ACCT, USER, PW, APPID, APPSECRET = 'MES_TEST', 'administrator', 'kd@123', 'APP-001', 'kd-app-secret'
EP = '/k3cloud/Kingdee.BOS.WebApi.ServicesStub.'
FIELDS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'kingdee_fields.json')
LEARN = os.environ.get('KD_LEARN')          # 填一个文件名：不校验字段，把用到的字段记下来，拿去和真实系统的元数据核对
T0 = '2026-11-01T08:00:00'


def _mat(i, no, name, spec, unit, cat, cls, status='C', forbid='A', batch=False, shelf=0):
    return {'FMATERIALID': i, 'FNumber': no, 'FName': name, 'FSpecification': spec, 'FBaseUnitId.FNumber': unit, 'FBaseUnitId.FName': unit, 'FStoreUnitID.FNumber': unit, 'FProduceUnitId.FNumber': unit,
            'FErpClsID': cls, 'FCategoryID.FNumber': cat, 'FIsBatchManage': batch, 'FIsKFPeriod': bool(shelf), 'FExpPeriod': shelf, 'FExpUnit': 'D', 'FCheckIncoming': False, 'FCheckProduct': False,
            'FIsSNManage': False, 'FForbidStatus': forbid, 'FDocumentStatus': status, 'FUseOrgId.FNumber': '100', 'FModifyDate': T0, 'FApproveDate': T0, 'FForbidDate': None}


def _bom(i, no, parent, kids):
    return [{'FID': i, 'FNumber': no, 'FMATERIALID.FNumber': parent, 'FMATERIALIDCHILD.FNumber': m, 'FBaseNumerator': n, 'FBaseDenominator': d, 'FSCRAPRATE': 0, 'FMATERIALTYPE': '1',
             'FEFFECTDATE': '2020-01-01T00:00:00', 'FEXPIREDATE': '9999-12-31T00:00:00', 'FTreeEntity_FSeq': q, 'FBOMCATEGORY': '1', 'FUseOrgId.FNumber': '100', 'FDocumentStatus': 'C',
             'FForbidStatus': 'A', 'FModifyDate': T0, 'FApproveDate': T0, 'FForbidDate': None} for q, (m, n, d) in enumerate(kids, 1)]


def _so(i, no, cust, lines, status='C'):
    """lines: (分录内码, 物料, 销售单位, 销售数量, 一个销售单位 = 几个基本单位, 不含税单价, 交期)"""
    return [{'FID': i, 'FBillNo': no, 'FDate': '2026-11-03T00:00:00', 'FCustId.FNumber': cust, 'FReceiveId.FNumber': cust, 'FSettleId.FNumber': cust, 'FChargeId.FNumber': cust, 'FSaleDeptId.FNumber': 'BM01',
             'FSalerId.FNumber': 'YW01', 'FSaleOrgId.FNumber': '100', 'FSettleCurrId.FNumber': 'PRE001', 'FLocalCurrId.FNumber': 'PRE001', 'FExchangeTypeId.FNumber': 'HLTX01_SYS', 'FExchangeRate': 1,
             'FSaleOrderEntry_FEntryID': e, 'FSaleOrderEntry_FSeq': q, 'FMaterialId.FNumber': m, 'FUnitID.FNumber': u, 'FQty': n, 'FBaseUnitQty': n * k, 'FPriceUnitId.FNumber': u, 'FPriceUnitQty': n,
             'FPrice': p, 'FTaxPrice': round(p * 1.13, 6), 'FEntryTaxRate': 13, 'FIsFree': False, 'FDeliveryDate': due + 'T00:00:00', 'FDocumentStatus': status, 'FCloseStatus': 'A', 'FCancelStatus': 'A',
             'FMrpCloseStatus': 'A', 'FMrpTerminateStatus': 'A', 'FBaseStockOutQty': 0, 'FBaseCanOutQty': n * k, 'FModifyDate': T0, 'FApproveDate': T0} for q, (e, m, u, n, k, p, due) in enumerate(lines, 1)]


def _po(i, no, sup, lines):
    return [{'FID': i, 'FBillNo': no, 'FDate': '2026-11-03T00:00:00', 'FSupplierId.FNumber': sup, 'FPurchaseDeptId.FNumber': 'BM01', 'FPurchaserId.FNumber': 'CG01', 'FPurchaseOrgId.FNumber': '100',
             'FSettleCurrId.FNumber': 'PRE001', 'FLocalCurrId.FNumber': 'PRE001', 'FExchangeTypeId.FNumber': 'HLTX01_SYS', 'FExchangeRate': 1, 'FPriceTimePoint': '1',
             'FPOOrderEntry_FEntryID': e, 'FPOOrderEntry_FSeq': q, 'FMaterialId.FNumber': m, 'FUnitId.FNumber': u, 'FQty': n, 'FBaseUnitQty': n * k, 'FPriceUnitId.FNumber': u, 'FPriceUnitQty': n,
             'FPrice': p, 'FTaxPrice': round(p * 1.13, 6), 'FEntryTaxRate': 13, 'FGiveAway': False, 'FDeliveryDate': '2026-11-20T00:00:00', 'FDocumentStatus': 'C', 'FCloseStatus': 'A', 'FCancelStatus': 'A',
             'FMRPCloseStatus': 'A', 'FMRPTerminateStatus': 'A', 'FBASESTOCKINQTY': 0, 'FModifyDate': T0, 'FApproveDate': T0} for q, (e, m, u, n, k, p) in enumerate(lines, 1)]


def _mo(i, no, lines):
    """lines: (分录内码, 物料, 数量, 业务状态 1 计划 2 计划确认 3 下达 4 开工 5 完工 6 结案)"""
    return [{'FID': i, 'FBillNo': no, 'FDate': '2026-11-04T00:00:00', 'FPrdOrgId.FNumber': '100', 'FTreeEntity_FEntryId': e, 'FTreeEntity_FSeq': q, 'FMaterialId.FNumber': m, 'FProductType': '1', 'FBaseUnitQty': n,
             'FStatus': st, 'FIsSuspend': '0', 'FPlanStartDate': '2026-11-05T00:00:00', 'FPlanFinishDate': '2026-11-12T00:00:00', 'FSaleOrderNo': ' ', 'FLot.FNumber': None, 'FDescription': ' ',
             'FDocumentStatus': 'C', 'FCancelStatus': 'A', 'FWorkShopID.FNumber': 'BM01', 'FISBACKFLUSH': False, 'FInStockOwnerTypeId': 'BD_OwnerOrg', 'FInStockOwnerId.FNumber': '100',
             'FStockInOrgId.FNumber': '100', 'FStockId.FNumber': 'CK01', 'FBomId.FNumber': None, 'FStockInQuaSelAuxQty': 0, 'FModifyDate': T0, 'FApproveDate': T0} for q, (e, m, n, st) in enumerate(lines, 1)]


def _ppbom(i, no, mo, moe, lines):
    return [{'FID': i, 'FBillNo': no, 'FDocumentStatus': 'C', 'FMOBillNO': mo, 'FMOEntryID': moe, 'FEntity_FEntryID': e, 'FEntity_FSeq': q, 'FMaterialID2.FNumber': m, 'FBaseMustQty': n, 'FBasePickedQty': 0,
             'FBaseRepickedQty': 0, 'FBaseSelPickedQty': 0, 'FBaseSelPrcdReturnQty': 0, 'FBaseGoodReturnQty': 0, 'FBaseIncDefectReturnQty': 0, 'FOperID': 10, 'FBaseUnitID1.FNumber': 'kg', 'FIssueType': '1'}
            for q, (e, m, n) in enumerate(lines, 1)]


def _inv(m, w, q, lot=None, mfg=None, exp=None):
    return {'FID': f'{m}|{w}|{lot or ""}|{mfg or ""}', 'FMaterialId.FNumber': m, 'FStockId.FNumber': w, 'FLot.FNumber': lot, 'FStockOrgId.FNumber': '100', 'FStockStatusId.FNumber': 'KCZT01_SYS',
            'FProduceDate': mfg and mfg + 'T00:00:00', 'FExpiryDate': exp and exp + 'T00:00:00', 'FBaseQty': q}


def initial():
    base = {'FUseOrgId.FNumber': '100', 'FForbidStatus': 'A', 'FDocumentStatus': 'C', 'FModifyDate': T0, 'FApproveDate': T0, 'FForbidDate': None}
    return {
        'ORG_Organizations': [{'FNumber': '100', 'FName': '测试工厂'}],
        'BD_STOCK': [{**base, 'FNumber': n, 'FName': v, 'FIsOpenLocation': False} for n, v in (('CK01', '成品仓'), ('CK02', '原料仓'), ('CK03', '不良品仓'))],
        'BD_MATERIAL': [_mat(100001, 'KD-FG-001', '转向器壳体（金蝶）', 'QT450', 'Pcs', 'CHLB05_SYS', '2'), _mat(100002, 'KD-SF-001', '壳体毛坯（金蝶）', '铸件', 'Pcs', 'CHLB03_SYS', '2'),
                        _mat(100003, 'KD-RM-001', '生铁（金蝶）', 'Z14', 'kg', 'CHLB01_SYS', '1'), _mat(100004, 'KD-RM-002', '树脂（金蝶）', 'F-900', 'kg', 'CHLB01_SYS', '1', batch=True, shelf=180),
                        _mat(100005, 'KD-NEW-001', '没审核的物料', '', 'Pcs', 'CHLB01_SYS', '1', status='A'), _mat(100006, 'KD-OLD-001', '禁用的物料', '', 'Pcs', 'CHLB01_SYS', '1', forbid='B')],
        'BD_Customer': [{**base, 'FCUSTID': 200001, 'FNumber': 'KD-C001', 'FName': '金蝶测试客户一', 'FShortName': '客户一', 'FTAXREGISTERCODE': '91110000KD0001'},
                        {**base, 'FCUSTID': 200002, 'FNumber': 'KD-C002', 'FName': '金蝶测试客户二', 'FShortName': '客户二', 'FTAXREGISTERCODE': ' '}],
        'BD_Supplier': [{**base, 'FSupplierId': 300001, 'FNumber': 'KD-S001', 'FName': '金蝶测试供应商', 'FShortName': '供应商一', 'FAuditDate': T0}],
        'ENG_BOM': _bom(400001, 'KD-FG-001_V1.0', 'KD-FG-001', [('KD-SF-001', 2, 1)]) + _bom(400002, 'KD-FG-001_V1.1', 'KD-FG-001', [('KD-SF-001', 1, 1)])
        + _bom(400003, 'KD-SF-001_V1.0', 'KD-SF-001', [('KD-RM-001', 19, 1), ('KD-RM-002', 1, 5)]),
        'SAL_SaleOrder': _so(500001, 'XSDD000101', 'KD-C001', [(510001, 'KD-FG-001', 'Da', 10, 12, 4560, '2026-11-20'), (510002, 'KD-FG-001', 'Pcs', 80, 1, 380, '2026-11-27')])
        + _so(500002, 'XSDD000102', 'KD-C002', [(510003, 'KD-FG-001', 'Pcs', 50, 1, 390, '2026-11-25')], status='A'),
        'PUR_PurchaseOrder': _po(600001, 'CGDD000201', 'KD-S001', [(610001, 'KD-RM-001', 'Ton', 1, 1000, 3200), (610002, 'KD-RM-002', 'kg', 50, 1, 18)]),
        'PRD_MO': _mo(700001, 'SCDD000301', [(710001, 'KD-FG-001', 30, '3'), (710002, 'KD-SF-001', 30, '4')]) + _mo(700002, 'SCDD000302', [(710003, 'KD-FG-001', 10, '2')]),
        'PRD_PPBOM': _ppbom(800001, 'PPBOM0001', 'SCDD000301', 710001, [(810001, 'KD-SF-001', 30)]) + _ppbom(800002, 'PPBOM0002', 'SCDD000301', 710002, [(810002, 'KD-RM-001', 570), (810003, 'KD-RM-002', 6)]),
        'STK_Inventory': [_inv('KD-FG-001', 'CK01', 10)],
    }


# 能保存的单据：明细键、实收 / 实发字段、基本数量字段、库存方向、（源单、源单分录内码、反写到源单哪个字段、上限字段）
BILL = {
    'PRD_INSTOCK': ('FEntity', 'FRealQty', 'FBaseRealQty', 1, ('PRD_MO', 'FTreeEntity_FEntryId', 'FStockInQuaSelAuxQty', 'FBaseUnitQty')),
    'SAL_OUTSTOCK': ('FEntity', 'FRealQty', 'FBaseUnitQty', -1, ('SAL_SaleOrder', 'FSaleOrderEntry_FEntryID', 'FBaseStockOutQty', 'FBaseUnitQty')),
    'STK_InStock': ('FInStockEntry', 'FRealQty', 'FBaseUnitQty', 1, ('PUR_PurchaseOrder', 'FPOOrderEntry_FEntryID', 'FBASESTOCKINQTY', 'FBaseUnitQty')),
    'PRD_PickMtrl': ('FEntity', 'FActualQty', 'FBaseActualQty', -1, ('PRD_PPBOM', 'FEntity_FEntryID', 'FBaseSelPickedQty', 'FBaseMustQty')),
    'PRD_ReturnMtrl': ('FEntity', 'FQty', 'FBaseQty', 1, ('PRD_PPBOM', 'FEntity_FEntryID', 'FBaseSelPrcdReturnQty', None)),
    'PRD_FeedMtrl': ('FEntity', 'FActualQty', 'FBaseActualQty', -1, ('PRD_PPBOM', 'FEntity_FEntryID', 'FBaseRepickedQty', None)),
    'SAL_RETURNSTOCK': ('FEntity', 'FRealQty', 'FBaseunitQty', 1, ('SAL_OUTSTOCK', 'FEntity_FEntryID', None, None)),
    'PUR_MRB': ('FPURMRBENTRY', 'FRMREALQTY', 'FBASEUNITQTY', -1, ('STK_InStock', 'FInStockEntry_FEntryID', None, None)),
    'STK_MISCELLANEOUS': ('FEntity', 'FQty', 'FBASEQTY', 1, None), 'STK_MisDelivery': ('FEntity', 'FQty', 'FBaseQty', -1, None),
    'SP_InStock': ('FEntity', 'FRealQty', 'FBaseRealQty', 1, None), 'SP_PickMtrl': ('FEntity', 'FActualQty', 'FBaseActualQty', -1, None)}
REFS = {'fmaterialid': 'BD_MATERIAL', 'fstockid': 'BD_STOCK', 'fcustomerid': 'BD_Customer', 'fretcustid': 'BD_Customer', 'fsupplierid': 'BD_Supplier', 'fstockorgid': 'ORG_Organizations'}
REF_NAME = {'fmaterialid': '物料编码', 'fstockid': '仓库', 'fcustomerid': '客户', 'fretcustid': '退货客户', 'fsupplierid': '供应商', 'fstockorgid': '库存组织'}
S: dict = {}


def fresh():
    return {'data': {f: [_low(r) for r in rows] for f, rows in initial().items()}, 'sessions': {}, 'saved': [], 'fail_next': 0, 'drop_next': None, 'logins': 0, 'calls': [], 'id': 900000}


def _low(r):          # 金蝶的字段名不分大小写
    return {k.lower(): v for k, v in r.items()}


def _err(msg, code=0):
    return {'Result': {'ResponseStatus': {'ErrorCode': 500, 'IsSuccess': False, 'Errors': [{'FieldName': None, 'Message': m, 'DIndex': 0} for m in ([msg] if isinstance(msg, str) else msg)],
                                          'SuccessEntitys': [], 'SuccessMessages': [], 'MsgCode': code}}}


def _done(ids):
    return {'Result': {'ResponseStatus': {'IsSuccess': True, 'Errors': [], 'SuccessEntitys': [{'Id': i, 'Number': n, 'DIndex': 0} for i, n in ids], 'SuccessMessages': [], 'MsgCode': 0}}}


# ───────────────── 过滤条件 ─────────────────
_TOK = re.compile(r"\s*(?:('(?:[^']|'')*')|(-?\d+(?:\.\d+)?)|([A-Za-z_][\w.]*)|(<>|>=|<=|[=<>(),]))")


def where(text):
    """把 FilterString 变成 (行) → 真假 的函数。支持 = <> > >= < <= in like and or 和括号。写错了抛 ValueError。"""
    toks, i = [], 0
    text = (text or '').strip()
    while i < len(text):
        m = _TOK.match(text, i)
        if not m:
            raise ValueError(text[i:i + 20])
        toks.append(('s', m[1][1:-1].replace("''", "'")) if m[1] else ('n', float(m[2])) if m[2] else ('w', m[3]) if m[3] else ('o', m[4]))
        i = m.end()
    pos, names = [0], set()

    def peek():
        return toks[pos[0]] if pos[0] < len(toks) else (None, None)

    def take(v=None):
        t = peek()
        if t[0] is None or (v and str(t[1]).lower() != v):
            raise ValueError(str(t[1]))
        pos[0] += 1
        return t

    def val(row, k):
        v = row.get(k)
        return str(v)[:19] if isinstance(v, str) and re.match(r'\d{4}-\d\d-\d\dT', v) else v

    def same(a, b):
        if isinstance(b, float):
            try:
                return float(a) - b
            except (TypeError, ValueError):
                return None
        a, b = ('' if a is None else '1' if a is True else '0' if a is False else str(a)).strip(), b.strip()
        if re.match(r'\d{4}-\d\d-\d\d', b):
            a, b = a.replace('T', ' ').ljust(19, ' ')[:19], (b if len(b) > 10 else b + ' 00:00:00')
            if not a.strip():
                return None
        return (a > b) - (a < b)

    def atom():
        if peek()[1] == '(':
            take('(')
            f = any_()
            take(')')
            return f
        k, w = take()
        if k != 'w':
            raise ValueError(str(w))
        names.add(w)
        w = w.lower()
        t, o = take()
        if str(o).lower() == 'in':
            take('(')
            vs = [take()[1]]
            while peek()[1] == ',':
                take(',')
                vs.append(take()[1])
            take(')')
            return lambda r: any(same(val(r, w), v) == 0 for v in vs)
        if str(o).lower() == 'like':
            rx = re.compile(''.join('.*' if c == '%' else re.escape(c) for c in take()[1]) + r'\Z')
            return lambda r: bool(rx.match(str(val(r, w) or '')))
        if t != 'o':
            raise ValueError(str(o))
        v = take()[1]
        test = {'=': lambda d: d == 0, '<>': lambda d: d != 0, '>': lambda d: d > 0, '>=': lambda d: d >= 0, '<': lambda d: d < 0, '<=': lambda d: d <= 0}[o]
        return lambda r: (lambda d: d is not None and test(d))(same(val(r, w), v))

    def all_():
        fs = [atom()]
        while str(peek()[1]).lower() == 'and' and peek()[0] == 'w':
            take()
            fs.append(atom())
        return lambda r: all(f(r) for f in fs)

    def any_():
        fs = [all_()]
        while str(peek()[1]).lower() == 'or' and peek()[0] == 'w':
            take()
            fs.append(all_())
        return lambda r: any(f(r) for f in fs)
    if not toks:
        return (lambda r: True), names
    f = any_()
    if pos[0] != len(toks):
        raise ValueError(str(peek()[1]))
    return f, names


# ───────────────── 字段表 ─────────────────
def _known(form, part):
    if LEARN:
        return None
    with open(FIELDS_FILE, encoding='utf-8') as f:
        return set(json.load(f).get(form, {}).get(part) or [])


def check_fields(form, part, names):
    names = {n.split('.')[0] for n in names}
    ok = _known(form, part)
    if ok is None:
        d = json.load(open(LEARN, encoding='utf-8')) if os.path.exists(LEARN) else {}
        cur = d.setdefault(form, {}).setdefault(part, [])
        cur[:] = sorted(set(cur) | names)
        json.dump(d, open(LEARN, 'w', encoding='utf-8'), ensure_ascii=False, indent=1, sort_keys=True)
        return []
    low = {x.lower() for x in ok}
    return sorted(n for n in names if n.lower() not in low)


def flat(d):
    """{'FStockId': {'FNumber': 'CK01'}} → {'fstockid.fnumber': 'CK01'}；子单据头（财务信息）并到单据头。"""
    r = {}
    for k, v in d.items():
        if isinstance(v, dict):
            if set(v) == {'FNumber'} or set(v) == {'FNUMBER'}:
                r[f'{k.lower()}.fnumber'] = next(iter(v.values()))
            else:
                r.update(flat(v))
        elif not isinstance(v, list):
            r[k.lower()] = v
    return r


def build():
    app = FastAPI(title='金蝶云星空 WebAPI 模拟')
    S.clear()
    S.update(fresh())

    def guard(req, what):
        """会话 → 权限。返回错误回应，没事返回 None。"""
        u = S['sessions'].get(req.cookies.get('kdservice-sessionid'))
        if not u:
            return _err('会话信息已丢失，请重新登录', 1)
        if u == 'limited':
            return _err(f'您没有{what}权限，请联系系统管理员。', 2)
        return None

    def reply(op, r):
        if S['drop_next'] == op:
            S['drop_next'] = None
            return PlainTextResponse('Gateway Timeout', status_code=504)
        return r

    def login_ok(user):
        sid = secrets.token_hex(12)
        S['sessions'][sid] = user
        S['logins'] += 1
        r = JSONResponse({'LoginResultType': 1, 'Message': None, 'Context': {'UserName': user, 'DBid': ACCT, 'UserLocale': 'zh-CN'}, 'KDSVCSessionId': sid})
        r.set_cookie('kdservice-sessionid', sid)
        return r

    @app.post(EP + 'AuthService.ValidateUser.common.kdsvc')
    def validate(body: dict = Body(...)):
        S['calls'].append('login')
        if body.get('acctID') != ACCT or body.get('username') not in (USER, 'limited') or body.get('password') != PW:
            return {'LoginResultType': 0, 'Message': '用户名或密码错误！', 'MessageCode': 'CheckPasswordPolicy'}
        return login_ok(body['username'])

    @app.post(EP + 'AuthService.LoginByAppSecret.common.kdsvc')
    def by_app(body: dict = Body(...)):
        S['calls'].append('login_app')
        if body.get('acctid') != ACCT or body.get('appid') != APPID or body.get('appsecret') != APPSECRET:
            return {'LoginResultType': 0, 'Message': '应用 ID 或密钥错误'}
        return login_ok(USER)

    @app.post(EP + 'DynamicFormService.ExecuteBillQuery.common.kdsvc')
    def query(req: Request, body: dict = Body(...)):
        d = body.get('data')
        if d is None and body.get('parameters'):
            d = json.loads(body['parameters'][0])
        form = d.get('FormId')
        S['calls'].append(f'query:{form}')
        e = guard(req, f'{form}的查看')
        if e:
            return [[e]]
        if form not in S['data'] and form not in BILL:
            return [[_err(f'标识为“{form}”的业务对象不存在，或者被删除。', 4)]]
        keys = [k.strip() for k in d.get('FieldKeys', '').split(',') if k.strip()]
        try:
            ok, names = where(d.get('FilterString'))
        except ValueError:
            return [[_err('数据库执行异常，请联系系统管理员。', 9)]]
        order = [k.strip() for k in (d.get('OrderString') or '').split(',') if k.strip()]
        bad = check_fields(form, 'query', set(keys) | names | set(order))
        if bad:
            return [[_err(f'元数据中标识为{bad[0]}的字段不存在', 9)]]
        rows = [r for r in S['data'].get(form, []) if ok(r)]
        if order:
            rows.sort(key=lambda r: [(v is not None, v if isinstance(v, (int, float)) else 0, str(v)) for v in (r.get(k.lower()) for k in order)])
        start, limit = int(d.get('StartRow') or 0), int(d.get('Limit') or 2000)
        top = int(d.get('TopRowCount') or 0)
        rows = rows[start:start + limit][:top or None]
        return [[' ' if r.get(k.lower()) == '' else r.get(k.lower()) for k in keys] for r in rows]

    def bill_rows(form, number):
        return [r for r in S['data'].get(form, []) if r.get('fbillno') == number]

    @app.post(EP + 'DynamicFormService.Save.common.kdsvc')
    def save(req: Request, body: dict = Body(...)):
        form, data = body.get('formid'), body.get('data') or {}
        S['calls'].append(f'save:{form}')
        e = guard(req, '新增')
        if e:
            return e
        if form not in BILL:
            return _err(f'模拟服务不支持保存 {form}')
        model = data.get('Model') or {}
        ek, qk, bk, sign, src = BILL[form]
        ents = model.get(ek) or []
        if not ents:
            return _err('单据体“明细”是必填项', 4)
        if S['fail_next'] > 0:
            S['fail_next'] -= 1
            return _err('模拟：数据库繁忙，请稍后再试')
        # 字段名
        names = {k for k, v in model.items()} | {k2 for v in model.values() if isinstance(v, dict) for k2 in v if k2.lower() != 'fnumber'}
        en = {k for x in ents for k in x} | {k2 for x in ents for v in x.values() if isinstance(v, list) for y in v for k2 in y}
        bad = check_fields(form, 'head', names) + check_fields(form, 'entry', en)
        if bad:
            return _err(f'模拟：{form} 没有字段 {bad[0]}（先在真实系统上验证，再加进 kingdee_fields.json）')
        no = str(model.get('FBillNo') or '')
        if not no or not model.get('FDate'):
            return _err('字段“单据编号 / 日期”是必填项', 4)
        if len(no) > (80 if form == 'PRD_INSTOCK' else 30):
            return _err('单据编号超过最大长度', 4)
        if bill_rows(form, no):
            return _err(f'单据编号“{no}”已存在，不允许重复', 11)
        head, msgs, rows = flat(model), [], []
        mats = {r['fnumber']: r for r in S['data']['BD_MATERIAL'] if r['fdocumentstatus'] == 'C' and r['fforbidstatus'] == 'A'}
        if data.get('IsVerifyBaseDataField'):          # 不写这个参数，编码写错会被存成空的
            for q, r in enumerate([head] + [flat(x) for x in ents]):
                for k, f in REFS.items():
                    v = r.get(f'{k}.fnumber')
                    if f'{k}.fnumber' in r and not any(x['fnumber'] == v for x in S['data'][f]):
                        msgs.append((f'明细第{q}行的' if q else '') + f'{REF_NAME[k]}值为:【{v}】不存在；')
        if msgs:
            return _err(msgs, 4)
        if len(ents) > 1 and form == 'PRD_INSTOCK' and data.get('IsEntryBatchFill') is not False:
            return _err('明细第2行的物料编码不存在', 4)
        S['id'] += 1
        fid = S['id']
        for q, x in enumerate(ents, 1):
            f = flat(x)
            order = [k.lower() for k in x]
            m = mats.get(f.get('fmaterialid.fnumber'))
            if not m:
                return _err(f'第{q}行物料{f.get("fmaterialid.fnumber")}不可用', 4)
            n = float(f.get(qk.lower()) or 0)
            if n <= 0:
                return _err(f'第{q}行数量必须大于 0', 4)
            if not f.get('funitid.fnumber') or not f.get('fstockid.fnumber') or not f.get('fstockstatusid.fnumber'):
                return _err(f'第{q}行单位 / 仓库 / 库存状态是必填项', 4)
            if bool(f.get('flot.fnumber')) != bool(m['fisbatchmanage']):
                return _err(f'第{q}行物料{m["fnumber"]}' + ('启用了批号管理，批号必填' if m['fisbatchmanage'] else '没有启用批号管理，不能填批号'), 4)
            if m['fiskfperiod'] and not f.get('fproducedate'):
                return _err(f'第{q}行物料{m["fnumber"]}启用了保质期管理，生产日期必填', 4)
            if form == 'PRD_INSTOCK' and order.index('fmoentryid') > order.index('fmaterialid'):          # 物料先赋值的话，金蝶按订单带出来的检查会报物料不存在
                return _err(f'明细第{q}行的物料编码不存在', 4)
            if form in ('PRD_PickMtrl', 'PRD_ReturnMtrl', 'PRD_FeedMtrl') and (order.index('fppbomentryid') < order.index('fmaterialid') or not (f.get('fentryworkshopid.fnumber') or f.get('fworkshopid1.fnumber'))):
                return _err(f'第{q}行的生产车间与用料清单不一致', 4)
            f.update({qk.lower(): n, bk.lower(): n, f'{ek}_fentryid'.lower(): fid * 100 + q, f'{ek}_fseq'.lower(): q})
            if src:
                link = next((v for k, v in x.items() if k == f'{ek}_Link'), None)
                sid = link and link[0].get(f'{ek}_Link_FSId')
                s = next((r for r in S['data'].get(src[0], []) if str(r.get(src[1].lower())) == str(sid)), None)
                if not s:
                    return _err(f'第{q}行没有源单，或者源单分录 {sid} 不存在', 4)
                if src[0] == 'PRD_MO' and str(s['fstatus']) != '4':
                    return _err(f'生产订单【{s["fbillno"]}】第{s["ftreeentity_fseq"]}行分录的业务状态不是开工，不能入库', 11)
                if src[2]:
                    w = src[2].lower()
                    if src[3] and (s.get(w) or 0) + n > float(s[src[3].lower()]) + 1e-6:
                        return _err(f'{form}【{no}】的明细第{q}行 反写{src[0]}【{s["fbillno"]}】的明细第1行：数量不能超过上限！')
                    f['_back'] = (s, w, n)
            rows.append({**head, **f, 'fid': fid, 'fbillno': no, 'fdocumentstatus': 'A', 'fcancelstatus': 'A', 'fmodifydate': datetime.now().isoformat()[:19], 'fapprovedate': None})
        for r in rows:          # 选单数量在保存时就反写
            b = r.pop('_back', None)
            if b:
                b[0][b[1]] = (b[0].get(b[1]) or 0) + b[2]
        S['data'].setdefault(form, []).extend(rows)
        S['saved'].append({'form': form, 'number': no, 'model': model, 'status': 'A'})
        return reply('Save', _done([(fid, no)]))

    def step(req, body, op, name, frm, to, act=None):
        form, nums = body.get('formid'), (body.get('data') or {}).get('Numbers') or []
        S['calls'].append(f'{op.lower()}:{form}')
        e = guard(req, f'{form}{name}')
        if e:
            return e
        res = []
        for no in nums:
            rows = bill_rows(form, no)
            if not rows:
                return _err(f'编码值["{no}"]不存在', 9)
            if rows[0]['fdocumentstatus'] not in frm:
                return _err(f'单据【{no}】当前状态不能{name}', 11)
            if act:
                e = act(form, rows)
                if e:
                    return e
            for r in rows:
                r['fdocumentstatus'] = to
            for s in S['saved']:
                if s['form'] == form and s['number'] == no:
                    s['status'] = to
            res.append((rows[0]['fid'], no))
        return reply(op, _done(res))

    def book(form, rows):
        """审核才动库存；维度 = 物料 + 仓库 + 批号 + 生产日期，出库不能出成负数。"""
        if form not in BILL:
            return None
        _, _, bk, sign, _ = BILL[form]
        d = defaultdict(float)
        for r in rows:
            d[(r['fmaterialid.fnumber'], r['fstockid.fnumber'], r.get('flot.fnumber') or '', str(r.get('fproducedate') or '')[:10])] += sign * r[bk.lower()]
        inv = S['data']['STK_Inventory']

        def at(k):
            return next((i for i in inv if (i['fmaterialid.fnumber'], i['fstockid.fnumber'], i.get('flot.fnumber') or '', str(i.get('fproducedate') or '')[:10]) == k), None)
        if any(v < 0 and (at(k) or {}).get('fbaseqty', 0) + v < -1e-6 for k, v in d.items()):
            return _err('更新库存出现异常情况，更新库存不成功！', 11)
        for k, v in d.items():
            i = at(k)
            if i:
                i['fbaseqty'] += v
            else:
                inv.append(_low(_inv(k[0], k[1], v, k[2] or None, k[3] or None, None)))
        return None

    @app.post(EP + 'DynamicFormService.Submit.common.kdsvc')
    def submit(req: Request, body: dict = Body(...)):
        return step(req, body, 'Submit', '提交', ('A', 'D'), 'B')

    @app.post(EP + 'DynamicFormService.Audit.common.kdsvc')
    def audit(req: Request, body: dict = Body(...)):
        return step(req, body, 'Audit', '审核', ('B',), 'C', book)

    @app.post(EP + 'DynamicFormService.ExcuteOperation.common.kdsvc')
    def op(req: Request, body: dict = Body(...)):
        form, name = body.get('formid'), body.get('opNumber')
        S['calls'].append(f'{name}:{form}')
        e = guard(req, f'{form}{name}')
        if e:
            return e
        frm, to = {'ToRelease': (('1', '2'), '3'), 'ToStart': (('3',), '4'), 'ToFinish': (('4',), '5'), 'ToClose': (('3', '4', '5'), '6')}.get(name, ((), None))
        if form != 'PRD_MO' or not to:
            return _err('没有此接口')
        for p in (body.get('data') or {}).get('PkEntryIds') or []:
            r = next((r for r in S['data']['PRD_MO'] if str(r['ftreeentity_fentryid']) == str(p['EntryIds'])), None)
            if not r:
                return _err(f'内码为{p["Id"]}的生产订单不存在，可能已经被删除。', 11)
            if str(r['fstatus']) not in frm:
                return _err(f'生产订单【{r["fbillno"]}】第{r["ftreeentity_fseq"]}行当前业务状态不能执行', 11)
            r['fstatus'] = to
        return reply(name, _done([]))

    @app.get('/mock/state')
    def state():
        return {'saved': S['saved'], 'logins': S['logins'], 'calls': S['calls'][-80:], 'inventory': S['data']['STK_Inventory']}

    @app.get('/mock/data/{form}')
    def get_data(form: str):
        return {'rows': S['data'].get(form, [])}

    @app.post('/mock/reset')
    def reset():
        S.update(fresh())
        return {'ok': True}

    @app.post('/mock/expire')
    def expire():
        S['sessions'].clear()
        return {'ok': True}

    @app.post('/mock/fail_next')
    def fail_next(body: dict = Body(...)):
        S['fail_next'] = int(body.get('n') or 1)
        return {'ok': True}

    @app.post('/mock/drop_next')
    def drop_next(body: dict = Body(...)):
        S['drop_next'] = body.get('op') or 'Save'
        return {'ok': True}

    @app.post('/mock/set')
    def set_data(body: dict = Body(...)):
        w, v = _low(body['where']), _low(body['values'])
        hit = [r for r in S['data'].get(body['form'], []) if all(r.get(k) == x for k, x in w.items())]
        for r in hit:
            r.update(v)
        return {'ok': True, 'n': len(hit)}

    @app.post('/mock/data/{form}')
    def add_data(form: str, body: dict = Body(...)):
        S['data'].setdefault(form, []).extend(_low(r) for r in body.get('rows') or [])
        return {'ok': True}
    return app


if __name__ == '__main__':
    import argparse

    import uvicorn
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=9101)
    uvicorn.run(build(), host='127.0.0.1', port=ap.parse_args().port)
