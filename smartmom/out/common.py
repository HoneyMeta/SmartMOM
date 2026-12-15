"""委外管理覆盖的公共部分：参数、供应商、行汇总、供应商库存记账（台账 + 流水 + 委外仓库存同步）、价目表取价、资格校验。"""
from datetime import date, datetime, timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..db import clock
from ..i18n import _tr
from ..schema import TABLES

# 参数（系统参数表 setting；委外设置页 /out/settings 维护）。键 → (默认值, 分组, 说明)
PARAMS = {
    'os_modes': ('issue,buyout,direct,oper', 'mode', '启用的委外模式（逗号分隔：issue 发料 / buyout 买断 / direct 直发 / oper 工序委外）'),
    'os_fee_doc': ('receipt', 'mode', '加工费承载单据：receipt = 委外入库单计费、结算单汇总；settle = 只在结算单按价目表计费'),
    'os_need_formula': ('with_loss', 'backflush', '应发数量算法：with_loss = 委外数量 × 单位用量 × (1 + 标准损耗)；net = 不含损耗'),
    'os_bf_point': ('receipt', 'backflush', '组件出账时点：receipt = 回货入库时倒冲；issue = 发料即耗用（领用发料）'),
    'os_bf_basis': ('actual', 'backflush', '倒冲数量口径：actual = 供应商报的实耗（没报按标准）；std = 一律按标准耗用'),
    'os_loss_tol_pct': ('0.5', 'loss', '超耗容差（占标准耗用的 %）：容差内不判超耗、不扣款'),
    'os_loss_near_pct': ('80', 'loss', '“接近上限”的界线：实际损耗达到标准损耗量的这个百分比'),
    'os_deduct_base': ('std_cost', 'loss', '超耗扣款单价口径：std_cost = 组件标准成本；price = 物料单价'),
    'os_dual_review': ('1', 'loss', '超耗扣款双人复核：1 = 复核人不能是初审人'),
    'os_age_warn_days': ('90', 'stock', '供应商库存账龄预警天数'),
    'os_recon_days': ('30', 'stock', '供应商库存对账周期（天）：超过没对账的提醒'),
    'os_recon_tol_pct': ('0.5', 'stock', '对账差异容差 %：差异在容差内视为一致'),
    'os_insp_required': ('1', 'param', '回货必须先检验再入库'),
    'os_insp_aql': ('1.0', 'param', '回货检验 AQL（GB/T 2828.1 一般检验水平 II 正常检验）'),
    'os_qualify_check': ('warn', 'param', '下委外单时校验可委外物料资格：block = 拦截；warn = 提醒计划员；off = 不校验'),
    'os_chase_days': ('3', 'param', '临期预警：距计划完工不到这些天'),
    'os_jobs': ('1', 'param', '后台作业（催货预警、账龄 / 对账提醒、资格 / 价目临期）：0 = 关闭'),
}
GROUPS = {'mode': '委外模式', 'backflush': '倒冲策略', 'loss': '损耗管控', 'stock': '供应商库存策略', 'param': '委外参数'}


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


def num(v, d=0.0) -> float:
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


def need(cond, msg):
    if not cond:
        raise HTTPException(400, msg)


def lines(c, entity, fk, pid):
    t = TABLES[entity]
    q = sa.select(t).where(t.c[fk] == pid)
    if 'seq' in t.c:
        q = q.order_by(t.c.seq, t.c.id)
    return [dict(r) for r in c.execute(q).mappings()]


def by_order(c, entity, oid, *conds, **where):
    """按委外单过滤（字段名 order 和 db.rows 的排序参数同名，不能用关键字过滤）。"""
    return db.rows(c, entity, TABLES[entity].c.order == oid, *conds, **where)


def order_of(c, oid):
    o = db.get(c, 'outsource_order', oid) if oid else None
    if not o:
        raise HTTPException(404, _tr('委外订单不存在'))
    return o


def supplier_id(c, text):
    """委外单上的供应商是文字（编码或名称）：解析成供应商主数据 id（没有就 None）。"""
    if not text:
        return None
    from ..services.exec_erp import supplier_id as sid
    return sid(c, text)


def supplier_name(c, sid):
    s = db.get(c, 'supplier', sid) if sid else None
    return (s or {}).get('name') or (s or {}).get('code') or ''


def std_cost(c, mid):
    """组件标准成本：有标准成本表用它（最新一条），否则物料单价。"""
    if not mid:
        return 0.0
    if 'std_cost' in TABLES:
        t = TABLES['std_cost']
        cols = t.c
        if 'material' in cols:
            q = sa.select(t).where(cols.material == mid).order_by(t.c.id.desc()).limit(1)
            r = c.execute(q).mappings().first()
            for k in ('unit_cost', 'cost', 'total'):
                if r and k in r and r[k]:
                    return float(r[k])
    m = db.get(c, 'material', mid)
    return float((m or {}).get('price') or 0)


def is_outsource_wh(c, wid):
    w = db.get(c, 'warehouse', wid) if wid else None
    return bool(w and w.get('wtype') == 'outsource')


def own_wh(c, mid=None):
    """本方发料仓：原材料 / 半成品 / 在制仓里随便一个（不是委外仓）。"""
    from ..services.exec_outsource import _src_wh
    return _src_wh(c, {'warehouse': None, 'material': mid})


def onhand(c, mid, own=True):
    """本方可用量：非委外仓的库存合计（own=False 时只算委外仓）。"""
    st, wt = TABLES['stock'], TABLES['warehouse']
    cond = (wt.c.wtype != 'outsource') | wt.c.wtype.is_(None) if own else (wt.c.wtype == 'outsource')
    q = sa.select(sa.func.coalesce(sa.func.sum(st.c.qty), 0)).select_from(st.join(wt, wt.c.id == st.c.warehouse)).where((st.c.material == mid) & cond)
    return float(c.execute(q).scalar() or 0)


# ───────────────────────── 供应商库存 ─────────────────────────
def _age_band(days):
    return 'd30' if days <= 30 else 'd60' if days <= 60 else 'd90' if days <= 90 else 'd90p'


def stock_row(c, supplier, mid):
    """供应商 × 组件的台账（没有就建）。supplier = 委外单上的供应商文字。"""
    st = TABLES['os_stock']
    r = c.execute(sa.select(st).where((st.c.supplier == supplier) & (st.c.material == mid))).mappings().first()
    if r:
        return dict(r)
    m = db.get(c, 'material', mid) or {}
    rid = db.insert(c, 'os_stock', {'supplier': supplier, 'supplier_id': supplier_id(c, supplier), 'material': mid, 'unit': m.get('unit'),
                                    'std_cost': std_cost(c, mid), 'period': today().strftime('%Y-%m')})
    return db.get(c, 'os_stock', rid)


def post_stock(c, supplier, mid, ttype, qty, ref='', order=None, lot=None, remark='', move=True, src_wh=None, user=None):
    """供应商库存记一笔：issue / supplement 入账（本方仓 → 委外仓），backflush / scrap 出账（委外仓出库），return 出账（委外仓 → 本方仓），adjust ±。
    同步更新委外仓（OS-供应商）的库存，保证库存报表和供应商台账一致。返回新结存。"""
    from ..services.exec_outsource import os_warehouse
    from ..services.warehouse import move as wmove
    q = float(qty or 0)
    if abs(q) < 1e-12:
        return None
    s = stock_row(c, supplier, mid)
    inn = q if ttype in ('issue', 'supplement') or (ttype == 'adjust' and q > 0) else 0.0
    out = q if ttype in ('backflush', 'return', 'scrap') else (-q if ttype == 'adjust' and q < 0 else 0.0)
    bal = (s['balance'] or 0) + inn - out
    if bal < -1e-6 and ttype in ('return',):
        raise HTTPException(409, _tr('供应商 {s} 处 {m} 只有 {b:g}，不够退料 {q:g}', s=supplier, m=_mat(c, mid), b=s['balance'] or 0, q=q))
    osw = os_warehouse(c, supplier)
    w = who(user)
    if move:
        if ttype in ('issue', 'supplement'):
            src = src_wh or own_wh(c, mid)
            if src:
                wmove(c, 'transfer', mid, q, src, to_wh=osw, lot=lot, ref=ref, who=w, reason=_tr('委外发料 {s}', s=supplier))
            else:
                wmove(c, 'in', mid, q, osw, lot=lot, ref=ref, who=w, reason=_tr('委外发料 {s}', s=supplier))
        elif ttype == 'return':
            wmove(c, 'transfer', mid, q, osw, to_wh=src_wh or own_wh(c, mid), lot=lot, ref=ref, who=w, reason=_tr('委外退料 {s}', s=supplier))
        elif ttype in ('backflush', 'scrap'):
            wmove(c, 'out', mid, q, osw, lot=lot, ref=ref, who=w, reason=_tr('委外倒冲 {s}', s=supplier) if ttype == 'backflush' else _tr('委外超耗报废 {s}', s=supplier))
        elif ttype == 'adjust':
            wmove(c, 'adjust', mid, q, osw, lot=lot, ref=ref, who=w, reason=_tr('供应商库存对账调整'))
    now = clock.now()
    cost = s['std_cost'] or std_cost(c, mid)
    db.insert(c, 'os_stock_txn', {'stock': s['id'], 'time': now, 'ttype': ttype, 'ref_doc': ref, 'order': order, 'qty_in': inn, 'qty_out': out, 'balance': r4(bal),
                                  'lot': lot, 'std_cost': cost, 'amount': r2((inn - out) * cost), 'remark': remark or None}, raw=True)
    vals = {'qty_in': r4((s['qty_in'] or 0) + inn), 'balance': r4(bal), 'amount': r2(bal * cost), 'last_txn': now, 'txn_count': (s['txn_count'] or 0) + 1,
            'qty_out': r4((s['qty_out'] or 0) + out)}
    if ttype == 'backflush':
        vals['qty_bf'] = r4((s['qty_bf'] or 0) + out)
    elif ttype == 'return':
        vals['qty_return'] = r4((s['qty_return'] or 0) + out)
    elif ttype == 'scrap':
        vals['qty_scrap'] = r4((s['qty_scrap'] or 0) + out)
    if inn and not s['first_issue']:
        vals['first_issue'] = now.date()
    if s['recon_status'] in ('confirmed', 'archived'):
        vals['recon_status'] = 'pending'          # 有新发生：下次要重新对账
    db.update(c, 'os_stock', s['id'], vals, raw=True)
    refresh_age(c, s['id'])
    return bal


def refresh_age(c, sid):
    """账龄：结存按先进先出对应到入账流水，最早一笔未耗完的入账距今的天数。"""
    s = db.get(c, 'os_stock', sid)
    bal = s['balance'] or 0
    if bal <= 1e-9:
        db.update(c, 'os_stock', sid, {'age_days': 0, 'age_band': 'd30'}, raw=True)
        return
    tt = TABLES['os_stock_txn']
    ins = [dict(r) for r in c.execute(sa.select(tt.c.time, tt.c.qty_in).where((tt.c.stock == sid) & (tt.c.qty_in > 0)).order_by(tt.c.time.desc(), tt.c.id.desc())).mappings()]
    left, oldest = bal, None
    for r in ins:                       # 从最新的入账往前数，直到凑够结存：最后一笔就是结存里最老的
        oldest = r['time']
        left -= r['qty_in'] or 0
        if left <= 1e-9:
            break
    days = max(0, (clock.now() - oldest).days) if oldest else 0
    db.update(c, 'os_stock', sid, {'age_days': days, 'age_band': _age_band(days)}, raw=True)


def refresh_period(c, sid, period=None):
    """按期间重算期初 / 本期发生 / 期末（period = YYYY-MM，默认本月）。"""
    period = period or today().strftime('%Y-%m')
    y, m = int(period[:4]), int(period[5:7])
    start = datetime(y, m, 1)
    tt = TABLES['os_stock_txn']
    rows = [dict(r) for r in c.execute(sa.select(tt).where(tt.c.stock == sid).order_by(tt.c.time, tt.c.id)).mappings()]
    opening = sum((r['qty_in'] or 0) - (r['qty_out'] or 0) for r in rows if r['time'] < start)
    cur = [r for r in rows if r['time'] >= start]
    agg = {'issue': 0.0, 'backflush': 0.0, 'return': 0.0, 'scrap': 0.0}
    qin = qout = 0.0
    for r in cur:
        qin += r['qty_in'] or 0
        qout += r['qty_out'] or 0
        if r['ttype'] in agg:
            agg[r['ttype']] += (r['qty_out'] or 0)
    bal = opening + qin - qout
    s = db.get(c, 'os_stock', sid)
    cost = s['std_cost'] or 0
    db.update(c, 'os_stock', sid, {'period': period, 'opening': r4(opening), 'qty_in': r4(qin), 'qty_out': r4(qout), 'qty_bf': r4(agg['backflush']),
                                   'qty_return': r4(agg['return']), 'qty_scrap': r4(agg['scrap']), 'balance': r4(bal), 'amount': r2(bal * cost)}, raw=True)
    refresh_age(c, sid)


def _mat(c, mid):
    m = db.get(c, 'material', mid) if mid else None
    return f"{(m or {}).get('code') or ''} {(m or {}).get('name') or ''}".strip()


# ───────────────────────── 价目表取价 ─────────────────────────
def price_for(c, sid, mid, process=None, qty=0, on=None):
    """委外加工单价：生效中的价目（供应商 × 物料 × 工序，工序没配的也算），按优先级、生效日最近；阶梯价按数量落档。
    返回 (不含税单价, 税率 %, 来源价目编号) 或 None。"""
    if not sid or not mid:
        return None
    on = as_date(on) or today()
    pt = TABLES['os_price']
    rows = [dict(r) for r in c.execute(sa.select(pt).where((pt.c.supplier == sid) & (pt.c.material == mid) & (pt.c.status == 'active'))).mappings()]
    rows = [r for r in rows if (not r['eff_from'] or r['eff_from'] <= on) and (not r['eff_to'] or r['eff_to'] >= on)
            and (not r['process'] or not process or r['process'] == process)]
    if not rows:
        return None
    rows.sort(key=lambda r: (0 if (process and r['process'] == process) else 1, r['priority'] or 99, -(r['eff_from'] or date(2000, 1, 1)).toordinal()))
    best = rows[0]
    price, tax = best['base_price'] or 0, best['tax_rate'] if best['tax_rate'] is not None else 13
    if best['pricing'] == 'tier':
        for t in lines(c, 'os_price_tier', 'price', best['id']):
            lo, hi = t['qty_from'] or 0, t['qty_to']
            if qty + 1e-9 >= lo and (hi in (None, 0) or qty <= hi + 1e-9):
                price = t['unit_price']
                tax = t['tax_rate'] if t['tax_rate'] is not None else tax
                break
    return float(price), float(tax), best['code']


# ───────────────────────── 可委外物料资格 ─────────────────────────
def qualified(c, mid, sid=None, process=None, on=None):
    """(是否有资格, 说明)：物料（+ 工序）有“允许委外、已认可、未过期”的资格；给了供应商还要它在资格明细里且认可有效。没建资格的物料视为不管控。"""
    on = as_date(on) or today()
    qt = TABLES['os_qualify']
    qs = [dict(r) for r in c.execute(sa.select(qt).where(qt.c.material == mid)).mappings()]
    if process:
        qs = [q for q in qs if not q['process'] or q['process'] == process] or qs
    if not qs:
        return True, ''
    ok = [q for q in qs if q['allowed'] and q['status'] == 'approved' and (not q['eff_to'] or q['eff_to'] >= on)]
    if not ok:
        return False, _tr('物料 {m} 没有有效的委外资格（未认可 / 已过期 / 不允许委外）', m=_mat(c, mid))
    if sid:
        for q in ok:
            for s in lines(c, 'os_qualify_sup', 'qualify', q['id']):
                if s['supplier'] == sid and s['status'] in ('approved', 'trial') and (not s['eff_to'] or s['eff_to'] >= on):
                    return True, ''
            if q['default_supplier'] == sid:
                return True, ''
        return False, _tr('供应商 {s} 不在物料 {m} 的委外资格名单里（或认可已过期）', s=supplier_name(c, sid), m=_mat(c, mid))
    return True, ''


def notify(c, title, content='', role='planner', link=None, level='info'):
    """站内通知（走系统管理的消息通道：站内 + 按通道配置转发）。"""
    try:
        from ..sysadmin import channels
        channels.send(c, 'inbox', title, content, role=role, link=link, level=level)
    except Exception:   # noqa: BLE001 —— 通道没装 / 失败时直接写站内信
        db.insert(c, 'notice', {'title': title[:190], 'content': content, 'to_role': role, 'channel': 'inbox', 'level': level, 'link': link,
                                'source': _tr('委外'), 'read': False, 'time': clock.now()}, raw=True)


def period_of(d=None):
    d = as_date(d) or today()
    return d.strftime('%Y-%m')


def days_between(a, b):
    a, b = as_date(a), as_date(b)
    return (b - a).days if a and b else None


def add_days(d, n):
    return (as_date(d) or today()) + timedelta(days=n)
