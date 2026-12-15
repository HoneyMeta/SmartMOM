"""参考数据：证件类型校验（统一社会信用代码 / 身份证校验位、越南税号、正则 + 长度）、币种（客户 / 供应商 / 订单的"币别"变成可选）、汇率（换算、
取实时汇率）、付款条件（到期日 / 现金折扣 / 分期计划，客户 / 供应商选了付款条件自动带账期和结算方式）、金融机构（SWIFT 校验）、银行账户（默认账户唯一）、
时区（UTC 偏移按 IANA 规则刷新）、语言（界面可用的语言、默认语言 → 语言切换按钮）、行政区划 / 行业分类树、项目（已发生 = 关联采购订单金额）、
事件类型（载荷结构 / 版本历史 / 投递语义 / 保留期；按实体字段生成载荷草稿）。

  POST /api/mdm/idcheck {type, value, country}      校验证件号
  GET  /api/mdm/fx/convert?amount=&src=&dst=&day=&rtype=M
  POST /api/mdm/tool/fx_rate/realtime               取实时汇率（系统参数 mdm_fx_url：返回 {"base": "USD", "rates": {"CNY": 7.1, …}} 的地址）
  GET  /api/mdm/payterm/{id}/due?doc=YYYY-MM-DD      到期日、折扣、分期
  GET  /api/mdm/languages                            （免登录）界面语言切换用：启用的语言 + 默认语言
"""
from ..i18n import _tr
import calendar as _cal
import json
import re
import urllib.request
from datetime import date, datetime, timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException

from .. import db, perms
from ..crud import action
from ..schema import BY_NAME, TABLES
from .common import quiet, count, counter, fnum, need, now, saved, tick, to_date, today, tool, tree_saved

router = APIRouter()
UI_LANGS = {'zh-CN', 'zh-TW', 'en', 'vi'}

# ───────────────────────── 证件校验 ─────────────────────────
USCC_CHARS = '0123456789ABCDEFGHJKLMNPQRTUWXY'
USCC_W = [1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30, 28]
CNID_W = [7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2]
VN_MST_W = [31, 29, 23, 19, 17, 13, 7, 5, 3]


def uscc_ok(v: str) -> bool:
    """统一社会信用代码（GB 32100-2015）：18 位，第 18 位按加权模 31 校验。"""
    v = v.upper()
    if len(v) != 18 or any(ch not in USCC_CHARS for ch in v):
        return False
    s = sum(USCC_CHARS.index(ch) * w for ch, w in zip(v[:17], USCC_W))
    return USCC_CHARS[(31 - s % 31) % 31] == v[17]


def cnid_ok(v: str) -> bool:
    """居民身份证号（GB 11643）：18 位，ISO 7064 MOD 11-2 校验位。"""
    v = v.upper()
    if not re.fullmatch(r'\d{17}[\dX]', v):
        return False
    s = sum(int(ch) * w for ch, w in zip(v[:17], CNID_W))
    return '10X98765432'[s % 11] == v[17]


def vn_mst_ok(v: str) -> bool:
    """越南税号（MST）：10 位，或 13 位（10 位 + '-' + 3 位分支码）；第 10 位为校验位：10 − (前 9 位加权和 mod 11)。"""
    v = v.replace('-', '')
    if not re.fullmatch(r'\d{10}(\d{3})?', v):
        return False
    s = sum(int(ch) * w for ch, w in zip(v[:9], VN_MST_W))
    return (10 - s % 11) % 10 == int(v[9]) if (10 - s % 11) != 10 else False


def check_id(t: dict, value: str) -> str | None:
    """按证件类型校验：返回错误文字，通过返回 None。"""
    v = str(value or '').strip()
    if not v:
        return None
    lens = [int(x) for x in re.split(r'[,\s/]+', str(t.get('length') or '')) if x.isdigit()]
    plain = v.replace('-', '') if t.get('method') == 'vn_mst' else v
    if lens and len(plain) not in lens:
        return _tr('{t}长度应为 {n} 位', t=t['name'], n='/'.join(map(str, lens)))
    if t.get('regex'):
        try:
            if not re.fullmatch(t['regex'], v):
                return _tr('{t}格式不对', t=t['name'])
        except re.error:
            return _tr('证件类型 {t} 的校验正则写错了', t=t['code'])
    m = t.get('method')
    if m == 'uscc' and not uscc_ok(v):
        return _tr('{t}校验位不对', t=t['name'])
    if m == 'cn_id' and not cnid_ok(v):
        return _tr('{t}校验位不对', t=t['name'])
    if m == 'vn_mst' and not vn_mst_ok(v):
        return _tr('{t}校验位不对', t=t['name'])
    return None


def id_type_for(c, r) -> dict | None:
    """客商的证件类型：注册类型 > 所在国家的默认证件类型。"""
    if r.get('reg_idtype'):
        return db.get(c, 'id_type', r['reg_idtype'])
    cid = r.get('reg_country') or r.get('country')
    if cid:
        co = db.get(c, 'country', cid)
        if co and co.get('id_type'):
            return db.get(c, 'id_type', co['id_type'])
    return None


def _partner_ids(ent):
    def fn(c, rid, user, op):
        r = db.get(c, ent, rid)
        t = id_type_for(c, r)
        if not t or t.get('md_status') in ('frozen', 'archived'):
            return
        for f in ('reg_no', 'tax_no'):
            if r.get(f):
                err = check_id(t, r[f])
                if err:
                    raise HTTPException(400, err)
                if t.get('unique') and f == (('reg_no' if r.get('reg_no') else 'tax_no')):
                    tb = TABLES[ent]
                    dup = c.execute(sa.select(tb.c.code).where((tb.c[f] == r[f]) & (tb.c.id != rid)).limit(1)).first()
                    need(dup is None, _tr('{t} {v} 已被 {c} 使用（全局唯一）', t=t['name'], v=r[f], c=dup[0] if dup else ''))
        if r.get('pay_term'):
            pt = db.get(c, 'pay_term', r['pay_term'])
            vals = {'terms_days': pt.get('days') or 0}
            st = db.get(c, 'settle_method', pt['settle']) if pt.get('settle') else (db.get(c, 'settle_method', r['settle']) if r.get('settle') else None)
            if st and st.get('pay_type') in ('net', 'cash', 'prepay', 'cod'):
                vals['pay_type'] = st['pay_type']
            quiet(c, ent, rid, vals)
    return fn


saved('customer')(_partner_ids('customer'))
saved('supplier')(_partner_ids('supplier'))


@saved('org_unit')
def _org_tax(c, rid, user, op):
    """法人的税号：18 位按统一社会信用代码校验，10 / 13 位数字按越南税号校验。"""
    o = db.get(c, 'org_unit', rid)
    v = str(o.get('tax_no') or '').strip()
    if not v or o.get('otype') != 'legal':
        return
    if len(v) == 18:
        need(uscc_ok(v), _tr('税号不是有效的统一社会信用代码（校验位不对）'))
    elif re.fullmatch(r'\d{10}(-?\d{3})?', v):
        need(vn_mst_ok(v), _tr('税号不是有效的越南税号（校验位不对）'))


@router.post('/api/mdm/idcheck')
def api_idcheck(body: dict = Body(...), user=Depends(perms.require('refdata.id_type.read'))):
    with db.engine.connect() as c:
        t = db.get(c, 'id_type', code=body.get('type')) if body.get('type') else None
        need(t, _tr('没有这个证件类型'))
        err = check_id(t, body.get('value'))
    return {'ok': err is None, 'error': err}


# ───────────────────────── 币种 / 汇率 ─────────────────────────
_cur = {'at': 0.0, 'opts': {}}


def currency_options() -> dict:
    """币别选项（启用的币种：编码 → "编码 名称"），/api/meta 用它把客户 / 供应商 / 订单的币别字段变成下拉；没有币种档案时空（保持文本框）。"""
    import time
    if time.time() - _cur['at'] > 10:
        try:
            with db.engine.connect() as c:
                rows = [r for r in db.rows(c, 'currency', order=TABLES['currency'].c.code) if r.get('md_status') not in ('frozen', 'archived')]
            _cur['opts'] = {r['code']: f"{r['code']} {r['name']}" for r in rows}
        except Exception:      # noqa: BLE001
            _cur['opts'] = {}
        _cur['at'] = time.time()
    return _cur['opts']


@saved('currency')
def _cur_saved(c, rid, user, op):
    r = db.get(c, 'currency', rid)
    need(re.fullmatch(r'[A-Z]{3}', r['code'] or ''), _tr('币种编码要是 ISO 4217 的三位大写字母，如 CNY'))
    need(0 <= int(r.get('decimals') or 0) <= 4, _tr('金额小数位 0–4'))
    if r.get('role') == 'local':
        ct = TABLES['currency']
        c.execute(ct.update().where((ct.c.id != rid) & (ct.c.role == 'local')).values(role='trade'))
    _cur['at'] = 0


def _cur_by_code(c, code):
    return db.get(c, 'currency', code=str(code).upper()) if code else None


def rate(c, src, dst, day=None, rtype='M') -> float | None:
    """src → dst 的汇率（1 src = ? dst）：直接 > 反向取倒数 > 经本位币交叉；按生效日期取不晚于 day 的最新一条。"""
    s, d = (_cur_by_code(c, src) if not isinstance(src, int) else db.get(c, 'currency', src)), (_cur_by_code(c, dst) if not isinstance(dst, int) else db.get(c, 'currency', dst))
    if not s or not d:
        return None
    if s['id'] == d['id']:
        return 1.0
    day = to_date(day) or today()
    ft = TABLES['fx_rate']

    def one(a, b):
        r = c.execute(sa.select(ft.c.rate, ft.c.quote).where((ft.c.src == a) & (ft.c.dst == b) & (ft.c.rtype == rtype) & (ft.c.valid_from <= day))
                      .order_by(ft.c.valid_from.desc(), ft.c.id.desc()).limit(1)).first()
        if not r or not r.rate:
            return None
        return float(r.rate) if (r.quote or 'direct') == 'direct' else 1 / float(r.rate)
    x = one(s['id'], d['id'])
    if x:
        return x
    y = one(d['id'], s['id'])
    if y:
        return 1 / y
    loc = db.get(c, 'currency', role='local')
    if loc and loc['id'] not in (s['id'], d['id']):
        a = one(s['id'], loc['id']) or (1 / one(loc['id'], s['id']) if one(loc['id'], s['id']) else None)
        b = one(loc['id'], d['id']) or (1 / one(d['id'], loc['id']) if one(d['id'], loc['id']) else None)
        if a and b:
            return a * b
    return None


def convert(c, amount, src, dst, day=None, rtype='M') -> float | None:
    r = rate(c, src, dst, day, rtype)
    if r is None:
        return None
    d = _cur_by_code(c, dst) if not isinstance(dst, int) else db.get(c, 'currency', dst)
    return round(fnum(amount) * r, int((d or {}).get('decimals') if (d or {}).get('decimals') is not None else 2))


@router.get('/api/mdm/fx/convert')
def api_convert(amount: float, src: str, dst: str, day: str = '', rtype: str = 'M', user=Depends(perms.require('refdata.fx_rate.read'))):
    with db.engine.connect() as c:
        r = rate(c, src, dst, day or None, rtype)
        return {'rate': r, 'amount': convert(c, amount, src, dst, day or None, rtype) if r else None}


@saved('fx_rate')
def _fx_saved(c, rid, user, op):
    r = db.get(c, 'fx_rate', rid)
    need(r['src'] != r['dst'], _tr('源币别和目标币别不能相同'))
    need(fnum(r.get('rate')) > 0, _tr('汇率要大于 0'))
    if not r.get('rtype_desc'):
        from ..schema_mdm import ENTITIES_REF
        lab = next(f.enum for e in ENTITIES_REF if e.name == 'fx_rate' for f in e.fields if f.name == 'rtype')[r['rtype']]
        quiet(c, 'fx_rate', rid, {'rtype_desc': _tr(lab)})


def fetch_realtime(c, user=None) -> dict:
    url = (db.setting(c, 'mdm_fx_url') or '').strip()
    need(url.startswith(('http://', 'https://')), _tr('还没有配置实时汇率源：系统参数 mdm_fx_url（返回 {"base": "USD", "rates": {"CNY": 7.1}}）'))
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'SmartMOM-MDM'}), timeout=10) as r:
            data = json.loads(r.read().decode('utf-8'))
    except Exception as ex:      # noqa: BLE001
        raise HTTPException(502, _tr('取实时汇率失败：{e}', e=ex))
    base = _cur_by_code(c, data.get('base') or data.get('base_code'))
    need(base, _tr('汇率源的基准币种不在币种档案里：{v}', v=data.get('base')))
    n = 0
    for code, v in (data.get('rates') or data.get('conversion_rates') or {}).items():
        dst = _cur_by_code(c, code)
        if not dst or dst['id'] == base['id'] or not v:
            continue
        db.insert(c, 'fx_rate', {'rtype': 'M', 'rtype_desc': _tr('记账 M'), 'src': base['id'], 'dst': dst['id'], 'rate': float(v), 'quote': 'direct', 'valid_from': today(),
                                 'source': 'realtime', 'synced_at': now(), 'remark': url[:180]}, raw=True)
        n += 1
    return {'n': n, 'base': base['code']}


@tool('fx_rate', 'realtime', '取实时汇率')
def _fx_tool(body, user):
    with db.engine.begin() as c:
        r = fetch_realtime(c, user)
    return {'msg': _tr('已取 {n} 个币种的实时汇率（基准 {b}）', n=r['n'], b=r['base'])}


for _e in ('currency', 'fx_rate', 'tax_rate', 'pay_term', 'bank', 'settle_method', 'bank_account', 'project'):
    def _mk(e):
        def fn(body, user):
            from . import dist
            return dist.sync_from_erp(e, user)
        return fn
    tool(_e, 'sync_erp', '从 ERP 同步')(_mk(_e))


# ───────────────────────── 付款条件 ─────────────────────────
def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    y = d.year + m // 12
    m = m % 12 + 1
    return d.replace(year=y, month=m, day=min(d.day, _cal.monthrange(y, m)[1]))


def due_date(t: dict, doc) -> date:
    """到期日：起算日（月末起算 = 当月最后一天；超过"日限"顺延一个月）+ 额外月份 + 账期天数；有固定付款日时取之后最近的那一天。"""
    d = to_date(doc) or today()
    if t.get('base') == 'eom':
        d = d.replace(day=_cal.monthrange(d.year, d.month)[1])
    if t.get('day_limit') and d.day > int(t['day_limit']):
        d = _add_months(d.replace(day=1), 1)
    d = _add_months(d, int(t.get('extra_months') or 0)) + timedelta(days=int(t.get('days') or 0))
    fd = int(t.get('fixed_day') or 0)
    if 1 <= fd <= 31:
        cand = d.replace(day=min(fd, _cal.monthrange(d.year, d.month)[1]))
        if cand < d:
            nxt = _add_months(d.replace(day=1), 1)
            cand = nxt.replace(day=min(fd, _cal.monthrange(nxt.year, nxt.month)[1]))
        d = cand
    return d


def discount(t: dict, doc, pay) -> float:
    """现金折扣 %：付款日在起算后 折扣天数 1 内 → 折扣率 1，否则 折扣天数 2 内 → 折扣率 2。"""
    d0, p = to_date(doc) or today(), to_date(pay) or today()
    days = (p - d0).days
    for k in ('1', '2'):
        dd, pct = t.get('disc_days' + k), t.get('disc_pct' + k)
        if dd and pct and days <= int(dd):
            return float(pct)
    return 0.0


def installments(t: dict, doc) -> list:
    out = []
    d0 = to_date(doc) or today()
    for part in re.split(r'[,\uff0c;\uff1b]+', str(t.get('installments') or '')):
        m = re.match(r'\s*(\d+(?:\.\d+)?)\s*%?\s*@\s*(\d+)\s*', part)
        if m:
            out.append({'pct': float(m.group(1)), 'due': (d0 + timedelta(days=int(m.group(2)))).isoformat()})
    return out


@saved('pay_term')
def _pt_saved(c, rid, user, op):
    t = db.get(c, 'pay_term', rid)
    parts = []
    for k in ('1', '2'):
        if t.get('disc_days' + k) and t.get('disc_pct' + k):
            parts.append(f"{t['disc_pct' + k]:g}/{t['disc_days' + k]}")
    txt = (', '.join(parts) + f" net {t.get('days') or 0}") if parts else ''
    ins = installments(t, today())
    if t.get('installments'):
        need(ins and abs(sum(x['pct'] for x in ins) - 100) < 0.01, _tr('分期计划的比例合计要等于 100%'))
    need(not t.get('fixed_day') or 1 <= int(t['fixed_day']) <= 31, _tr('固定付款日 1–31'))
    quiet(c, 'pay_term', rid, {'cash_disc': txt})


@router.get('/api/mdm/payterm/{tid}/due')
def api_due(tid: int, doc: str = '', pay: str = '', user=Depends(perms.require('refdata.pay_term.read'))):
    with db.engine.connect() as c:
        t = db.get(c, 'pay_term', tid)
        need(t, _tr('付款条件不存在'), 404)
        return {'due': due_date(t, doc or None).isoformat(), 'discount_pct': discount(t, doc or None, pay or None), 'installments': installments(t, doc or None)}


# ───────────────────────── 金融机构 / 银行账户 ─────────────────────────
@saved('bank')
def _bank_saved(c, rid, user, op):
    b = db.get(c, 'bank', rid)
    if b.get('swift'):
        s = b['swift'].strip().upper()
        need(re.fullmatch(r'[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?', s), _tr('SWIFT / BIC 代码要是 8 或 11 位：4 位银行 + 2 位国家 + 2 位地区 (+ 3 位分行)'))
        co = db.get(c, 'country', b['country']) if b.get('country') else None
        need(not co or s[4:6] == co['code'].upper(), _tr('SWIFT 代码里的国家（{v}）和所在国家不一致', v=s[4:6]))
        if s != b['swift']:
            quiet(c, 'bank', rid, {'swift': s})


@saved('bank_account')
def _acct_saved(c, rid, user, op):
    a = db.get(c, 'bank_account', rid)
    vals = {}
    if a.get('bank'):
        vals['swift'] = (db.get(c, 'bank', a['bank']) or {}).get('swift')
    if a.get('is_default'):
        at = TABLES['bank_account']
        c.execute(at.update().where((at.c.id != rid) & (at.c.org == a.get('org')) & (at.c.currency == a.get('currency')) & at.c.is_default.is_(True)).values(is_default=False))
    if vals:
        quiet(c, 'bank_account', rid, vals)


# ───────────────────────── 时区 / 语言 / 区划 / 行业 / 税率 ─────────────────────────
def tz_offset(name: str, when: datetime | None = None) -> tuple | None:
    """IANA 时区 → ('+08:00', 有没有夏令时)；系统没有时区库时返回 None。"""
    try:
        from zoneinfo import ZoneInfo
        z = ZoneInfo(name)
    except Exception:      # noqa: BLE001
        return None
    when = when or datetime.utcnow()
    off = z.utcoffset(when)
    jan, jul = z.utcoffset(datetime(when.year, 1, 15)), z.utcoffset(datetime(when.year, 7, 15))
    mins = int(off.total_seconds() // 60)
    sign = '+' if mins >= 0 else '-'
    return f'{sign}{abs(mins) // 60:02d}:{abs(mins) % 60:02d}', jan != jul


@saved('time_zone')
def _tz_saved(c, rid, user, op):
    r = db.get(c, 'time_zone', rid)
    got = tz_offset(r['code'])
    if got and (r.get('utc_offset') != got[0] or bool(r.get('dst')) != got[1]):
        quiet(c, 'time_zone', rid, {'utc_offset': got[0], 'dst': got[1]})
    elif r.get('utc_offset'):
        need(re.fullmatch(r'[+-]\d{2}:\d{2}', r['utc_offset']), _tr('UTC 偏移写成 +08:00 这样'))


@saved('language')
def _lang_saved(c, rid, user, op):
    r = db.get(c, 'language', rid)
    need(re.fullmatch(r'[a-z]{2}', r.get('iso') or ''), _tr('ISO 639-1 代码是两位小写字母，如 zh、en、vi'))
    vals = {'ui': r['code'] in UI_LANGS}
    if r.get('is_default'):
        lt = TABLES['language']
        c.execute(lt.update().where((lt.c.id != rid) & lt.c.is_default.is_(True)).values(is_default=False))
    quiet(c, 'language', rid, vals)


@router.get('/api/mdm/languages')
def api_languages():
    """界面语言切换用（免登录）：语言档案里启用的、界面有翻译的语言；没有语言档案时返回空（前端显示全部）。"""
    try:
        with db.engine.connect() as c:
            rows = db.rows(c, 'language', order=TABLES['language'].c.code)
    except Exception:      # noqa: BLE001
        rows = []
    on = [r for r in rows if r['code'] in UI_LANGS and r.get('md_status') not in ('frozen', 'archived', 'draft')]
    return {'enabled': [r['code'] for r in on], 'default': next((r['code'] for r in on if r.get('is_default')), None),
            'rtl': [r['code'] for r in rows if r.get('direction') == 'rtl']}


tree_saved('admin_region')
tree_saved('industry', leaf_field='is_leaf')
counter('industry', 'items_n', 'customer', 'industry')


@saved('admin_region')
def _region_saved(c, rid, user, op):
    r = db.get(c, 'admin_region', rid)
    if r.get('parent'):
        p = db.get(c, 'admin_region', r['parent'])
        if p and p.get('country') and not r.get('country'):
            quiet(c, 'admin_region', rid, {'country': p['country']})
        need(not p or int(p.get('level') or 1) < int(r.get('level') or 2) or not r.get('level'), _tr('下级区划的层级要比上级大'))
        if p and not r.get('level'):
            quiet(c, 'admin_region', rid, {'level': str(int(p.get('level') or 1) + 1)})


@saved('industry')
def _ind_count(c, rid, user, op):
    it = TABLES
    n = count(c, 'customer', it['customer'].c.industry == rid) + count(c, 'supplier', it['supplier'].c.industry == rid)
    quiet(c, 'industry', rid, {'items_n': n})


@saved('tax_rate')
def _tax_saved(c, rid, user, op):
    r = db.get(c, 'tax_rate', rid)
    need(0 <= fnum(r.get('rate'), -1) <= 100, _tr('税率在 0–100 之间'))


# ───────────────────────── 项目 ─────────────────────────
def project_spent(c, pid) -> float:
    pt = TABLES['purchase_order']
    po = c.execute(sa.select(sa.func.coalesce(sa.func.sum(pt.c.amount), 0)).where((pt.c.project == pid) & (pt.c.status.notin_(('draft', 'cancelled'))))).scalar() or 0
    wt, ct = TABLES['work_order'], TABLES.get('wo_cost')
    wo = 0.0
    if ct is not None and 'total' in ct.c:
        wo = c.execute(sa.select(sa.func.coalesce(sa.func.sum(ct.c.total), 0)).select_from(ct.join(wt, wt.c.id == ct.c.work_order)).where(wt.c.project == pid)).scalar() or 0
    return round(float(po) + float(wo), 2)


@saved('project')
def _proj_saved(c, rid, user, op):
    p = db.get(c, 'project', rid)
    a, b = to_date(p.get('start')), to_date(p.get('plan_end'))
    need(not (a and b) or b >= a, _tr('计划结束不能早于开始日期'))
    quiet(c, 'project', rid, {'spent': project_spent(c, rid)})


@action('project', 'refresh')
def _proj_refresh(c, p, body, user):
    v = project_spent(c, p['id'])
    db.update(c, 'project', p['id'], {'spent': v}, raw=True)
    pct = f' ({v / p["budget"] * 100:.0f}%)' if p.get('budget') else ''
    return {'msg': _tr('已发生 {v}{p}', v=v, p=pct)}


def _proj_from_doc(ent):
    def fn(c, rid, user, op):
        r = db.get(c, ent, rid)
        if r.get('project'):
            quiet(c, 'project', r['project'], {'spent': project_spent(c, r['project'])})
    return fn


saved('purchase_order')(_proj_from_doc('purchase_order'))
saved('work_order')(_proj_from_doc('work_order'))


@tick(3600, 'mdm_project_spent')
def _proj_tick():
    with db.engine.begin() as c:
        for p in db.rows(c, 'project'):
            v = project_spent(c, p['id'])
            if fnum(p.get('spent')) != v:
                db.update(c, 'project', p['id'], {'spent': v}, raw=True)


# ───────────────────────── 事件类型（开放平台事件目录的扩展） ─────────────────────────
TYPE_JS = {'str': 'string', 'text': 'string', 'int': 'integer', 'float': 'number', 'bool': 'boolean', 'date': 'string', 'datetime': 'string', 'enum': 'string',
           'ref': 'integer', 'json': 'object'}


def gen_schema(entity: str) -> dict:
    """按实体字段生成事件载荷草稿（JSON Schema）：{event, entity, id, code, version, data: {字段…}}。"""
    e = BY_NAME.get(entity)
    need(e, _tr('没有这个实体：{e}', e=entity))
    from .. import secretfields
    props, secret = {}, secretfields.every(entity)
    for f in e.fields:
        if f.name in secret:
            continue
        p = {'type': TYPE_JS.get(f.t, 'string'), 'title': f.label}
        if f.t == 'date':
            p['format'] = 'date'
        if f.t == 'datetime':
            p['format'] = 'date-time'
        if f.enum:
            p['enum'] = list(f.enum)
        if f.t == 'ref':
            p['description'] = f'{f.ref}.id'
        props[f.name] = p
    return {'$schema': 'https://json-schema.org/draft/2020-12/schema', 'type': 'object', 'required': ['event', 'entity', 'id'],
            'properties': {'event': {'type': 'string'}, 'entity': {'type': 'string', 'const': entity}, 'id': {'type': 'integer'}, 'code': {'type': 'string'},
                           'version': {'type': 'integer'}, 'data': {'type': 'object', 'properties': props, 'required': [f.name for f in e.fields if f.req]}}}


def _entity_of_event(r):
    if r.get('entity'):
        return r['entity']
    m = re.match(r'(?:entity|mdm)\.(\w+)\.', r.get('code') or '')
    return m.group(1) if m and m.group(1) in BY_NAME else None


@action('open_event_type', 'gen_schema')
def _ev_gen(c, r, body, user):
    ent = body.get('entity') or _entity_of_event(r)
    need(ent, _tr('请指定对应实体（事件编码是 entity.<实体>.* 时自动识别）'))
    sch = gen_schema(ent)
    db.update(c, 'open_event_type', r['id'], {'schema': sch, 'entity': ent, 'sample': r.get('sample') or {'event': r['code'], 'entity': ent, 'id': 1, 'version': 1, 'data': {}}},
              raw=True)
    return {'msg': _tr('已按 {e} 的 {n} 个字段生成载荷草稿', e=BY_NAME[ent].label, n=len(sch['properties']['data']['properties']))}


@action('open_event_type', 'new_version')
def _ev_version(c, r, body, user):
    cur = r.get('version') or 'v1'
    m = re.match(r'v?(\d+)', cur, re.I)
    nv = f'v{int(m.group(1)) + 1}' if m else cur + '.1'
    db.insert(c, 'event_type_version', {'event_type': r['id'], 'version': cur, 'schema': r.get('schema'), 'note': body.get('note') or _tr('升版前快照'),
                                        'by': (user or {}).get('username'), 'time': now()}, raw=True)
    db.update(c, 'open_event_type', r['id'], {'version': nv}, raw=True)
    return {'msg': _tr('载荷版本 {a} → {b}（旧版本结构已存档）', a=cur, b=nv)}


@tick(21600, 'mdm_event_retention')
def purge_events():
    """事件保留期：超过事件类型"保留期"的已投递事件（和投递记录）清掉；还在投递中的不动。"""
    from ..schema_erp import T_
    et, dt = T_['erp_event'], T_['erp_delivery']
    n = 0
    with db.engine.begin() as c:
        for r in db.rows(c, 'open_event_type'):
            days = int(r.get('retention_days') or 0)
            if days <= 0:
                continue
            cut = now() - timedelta(days=days)
            ids = [x.id for x in c.execute(sa.select(et.c.id).where((et.c.event == r['code']) & (et.c.created_at < cut)).limit(5000)).all()]
            if not ids:
                continue
            busy = {x.event for x in c.execute(sa.select(dt.c.event).where(dt.c.event.in_(ids) & dt.c.status.in_(('pending', 'retry', 'sending')))).all()}
            done = [i for i in ids if i not in busy]
            if done:
                c.execute(dt.delete().where(dt.c.event.in_(done)))
                c.execute(et.delete().where(et.c.id.in_(done)))
                n += len(done)
    return n
