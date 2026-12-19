"""客户与销售覆盖的公共部分：参数、取数小工具、客户经营档案 / 伙伴功能查找、通知。"""
from datetime import date, datetime, timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..db import clock
from ..i18n import _tr
from ..schema import TABLES

PARAMS = {
    'sd_credit_basis': ('ship', 'credit', '信用占用口径：ship = 发货口径（已发货未收款 + 未交订单，内置 ERP 原口径）；invoice = 开票口径（已开票未收 + 已发货未开票 − 预收 + 未交订单）；receivable = 只算应收'),
    'sd_credit_draft': ('0', 'credit', '草稿订单也占用信用：1 = 是'),
    'sd_credit_warn_pct': ('10', 'credit', '可用额度低于额度的这个 % 时信用状态 = 预警'),
    'sd_min_price_mode': ('warn', 'order', '低于最低限价：block = 不能保存；warn = 提醒销售经理；off = 不检查'),
    'sd_moq_mode': ('warn', 'order', '低于最小订货量 / 不是订货倍数：block / warn / off'),
    'sd_reserve_days': ('14', 'order', '库存预留默认有效天数'),
    'sd_reserve_strict': ('1', 'order', '发货时不能动用别的订单预留的库存：1 = 拦截'),
    'sd_due_warn_days': ('3', 'order', '交期预警：距交期不到这些天还没备齐'),
    'sd_cert_warn_days': ('30', 'customer', '客户证照到期前这些天提醒'),
    'sd_dormant_days': ('180', 'customer', '多久没下单算休眠（天）'),
    'sd_lost_days': ('365', 'customer', '多久没下单算流失（天）'),
    'sd_grade_a': ('1000000', 'customer', 'A 级客户：近 12 个月销售额不低于'),
    'sd_grade_b': ('300000', 'customer', 'B 级客户：近 12 个月销售额不低于'),
    'sd_grade_c': ('50000', 'customer', 'C 级客户：近 12 个月销售额不低于（再低为 D）'),
    'sd_jobs': ('1', 'customer', '后台作业（证照到期、信用重算、催收、对账、客户评估、投诉超时、交期预警）：0 = 关闭'),
}
GROUPS = {'credit': '信用政策与占用口径', 'order': '订单与发货', 'customer': '客户经营'}


def p(c, key):
    v = db.setting(c, key)
    return PARAMS[key][0] if v in (None, '') else str(v)


def pf(c, key) -> float:
    try:
        return float(p(c, key))
    except ValueError:
        return float(PARAMS[key][0])


def who(user):
    return (user or {}).get('name') or (user or {}).get('username') or _tr('系统')


def num(v, d=0.0):
    try:
        return float(v) if v not in (None, '') else d
    except (TypeError, ValueError):
        return d


def r2(v):
    return round(float(v or 0) + 0.0, 2)


def r4(v):
    return round(float(v or 0) + 0.0, 4)


def today() -> date:
    return clock.now().date()


def as_date(v):
    if v in (None, ''):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise HTTPException(400, _tr('日期格式不对：{v}（应为 YYYY-MM-DD）', v=v))


def need(cond, msg, code=400):
    if not cond:
        raise HTTPException(code, msg)


def lines(c, entity, fk, pid):
    t = TABLES[entity]
    q = sa.select(t).where(t.c[fk] == pid)
    if 'seq' in t.c:
        q = q.order_by(t.c.seq, t.c.id)
    return [dict(r) for r in c.execute(q).mappings()]


def cust_label(c, cid):
    cu = db.get(c, 'customer', cid) if cid else None
    return (cu or {}).get('short_name') or (cu or {}).get('name') or (cu or {}).get('code') or ''


def mat_label(c, mid):
    m = db.get(c, 'material', mid) if mid else None
    return f"{(m or {}).get('code') or ''} {(m or {}).get('name') or ''}".strip()


def profile(c, cid):
    return db.get(c, 'sd_cust_profile', customer=cid) if cid else None


def partner_of(c, cid, fn):
    """伙伴功能：客户的默认收货方 / 开票方 / 付款方（生效期内）；没有就是客户自己。"""
    if not cid:
        return None
    t = TABLES['sd_partner_fn']
    d = today()
    rows = [r for r in db.rows(c, 'sd_partner_fn', t.c.customer == cid, t.c.func == fn)
            if (not r['valid_from'] or r['valid_from'] <= d) and (not r['valid_to'] or r['valid_to'] >= d)]
    rows.sort(key=lambda r: (not r['is_default'], r['id']))
    return rows[0]['partner'] if rows else cid


def default_address(c, cid, kind='ship'):
    t = TABLES['sd_address']
    rows = [r for r in db.rows(c, 'sd_address', t.c.customer == cid, t.c.status == 'active') if r['kind'] in (kind, 'both')]
    rows.sort(key=lambda r: (not r['is_default'], r['id']))
    return rows[0] if rows else None


def addr_text(a):
    if not a:
        return ''
    return ' '.join(x for x in [a.get('name'), a.get('region'), a.get('address'), a.get('contact'), a.get('phone')] if x)


def notify(c, title, content='', role='sales', link=None, level='info'):
    try:
        from ..sysadmin import channels
        channels.send(c, 'inbox', title, content, role=role, link=link, level=level)
    except Exception:   # noqa: BLE001
        db.insert(c, 'notice', {'title': title[:190], 'content': content, 'to_role': role, 'channel': 'inbox', 'level': level, 'link': link,
                                'source': _tr('销售'), 'read': False, 'time': clock.now()}, raw=True)


def onhand(c, mid, wh=None) -> float:
    st, wt = TABLES['stock'], TABLES['warehouse']
    cond = (st.c.material == mid) & ((wt.c.wtype != 'outsource') | wt.c.wtype.is_(None))
    if wh:
        cond = cond & (st.c.warehouse == wh)
    q = sa.select(sa.func.coalesce(sa.func.sum(st.c.qty), 0)).select_from(st.join(wt, wt.c.id == st.c.warehouse)).where(cond)
    return max(0.0, float(c.execute(q).scalar() or 0))


def free(c, mid, clamp=True) -> float:
    """空闲库存（销售预留、可承诺试算、交期预警、预留总览用）= 合格可用（wm/usable.py：去掉待检 / 不良 / 冻结（含质量冻结批次）/ 在途状态和拣货分配，
    不计委外仓、调拨在途仓）再减去全部有效的销售预留。仓储参数“可用量扣减销售预留”关掉时 usable 不扣销售预留，这里照样扣：预留不能叠着预留。
    clamp=False：预留超过合格可用时返回负数（新建预留的检查要把自己加回去再比）。"""
    from ..wm.usable import usable
    x = usable(c, [mid]).get(int(mid)) if mid else None
    if not x:
        return 0.0
    v = x['net'] + (x['reserved'] - x['alloc']) - x['soft']
    return max(0.0, v) if clamp else v


def reserved(c, mid, wh=None, exclude_so=None) -> float:
    t = TABLES['sd_reserve']
    conds = [t.c.material == mid, t.c.status == 'active']
    if wh:
        conds.append(t.c.warehouse == wh)
    if exclude_so:
        conds.append(t.c.sales_order != exclude_so)
    q = sa.select(sa.func.coalesce(sa.func.sum(t.c.qty - sa.func.coalesce(t.c.qty_used, 0)), 0)).where(sa.and_(*conds))
    return max(0.0, float(c.execute(q).scalar() or 0))


def add_days(d, n):
    return (as_date(d) or today()) + timedelta(days=n)
