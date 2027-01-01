"""仓储覆盖的公共部分：取数小工具、单据明细、物料 / 仓库标签、通知、成本单价、销售预留（客户与销售主题有 sd_reserve 时）。"""
import logging
from datetime import date, datetime, timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..db import clock
from ..i18n import _tr
from ..schema import TABLES

log = logging.getLogger('mes.wm')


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


def now() -> datetime:
    return clock.now()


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
    q = q.order_by(t.c.seq, t.c.id) if 'seq' in t.c else q.order_by(t.c.id)
    return [dict(r) for r in c.execute(q).mappings()]


def mat(c, mid) -> dict:
    return (db.get(c, 'material', mid) if mid else None) or {}


def mat_label(c, mid):
    m = mat(c, mid)
    return f"{m.get('code') or ''} {m.get('name') or ''}".strip() or f'#{mid}'


def code_of(c, entity, rid):
    r = db.get(c, entity, rid) if rid else None
    return (r or {}).get('code') or ''


def wh_label(c, wid):
    w = db.get(c, 'warehouse', wid) if wid else None
    return f"{(w or {}).get('code') or ''} {(w or {}).get('name') or ''}".strip()


def loc_by_code(c, wh, code):
    """库位编码 → 库位（同仓库优先）。"""
    if not code:
        return None
    t = TABLES['location']
    v = str(code).strip()
    # 大小写按原样的优先；没有再不分大小写找（手输、有的扫码枪会改大小写）
    for w in (*([(t.c.code == v) & (t.c.warehouse == wh), (sa.func.lower(t.c.code) == v.lower()) & (t.c.warehouse == wh)] if wh else []), t.c.code == v, sa.func.lower(t.c.code) == v.lower()):
        r = c.execute(sa.select(t).where(w).limit(1)).mappings().first()
        if r:
            return dict(r)
    return None


def loc_area(c, loc):
    l = db.get(c, 'location', loc) if loc else None
    return (l or {}).get('area')


def unit_cost(c, mid) -> float:
    """当前移动平均单价（内置 ERP 的存货计价；没有就标准成本 / 物料单价）。"""
    if not mid:
        return 0.0
    try:
        from ..erp import cost
        return float(cost.avg_cost(c, mid) or 0)
    except Exception:   # noqa: BLE001
        return float(mat(c, mid).get('price') or 0)


def reserved(c, mid, wh=None, exclude_so=None) -> float:
    """销售订单的有效预留（客户与销售主题的 sd_reserve；没有这张表时 0）。"""
    if 'sd_reserve' not in TABLES:
        return 0.0
    t = TABLES['sd_reserve']
    conds = [t.c.material == mid, t.c.status == 'active']
    if wh:
        conds.append(t.c.warehouse == wh)
    if exclude_so:
        conds.append(t.c.sales_order != exclude_so)
    q = sa.select(sa.func.coalesce(sa.func.sum(t.c.qty - sa.func.coalesce(t.c.qty_used, 0)), 0)).where(sa.and_(*conds))
    return max(0.0, float(c.execute(q).scalar() or 0))


def notify(c, title, content='', role='warehouse', link=None, level='info'):
    """站内通知（走系统管理的消息通道：站内 + 按通道配置转发）。"""
    try:
        from ..sysadmin import channels
        channels.send(c, 'inbox', title, content, role=role, link=link, level=level)
    except Exception:   # noqa: BLE001 —— 通道没装 / 失败时直接写站内信
        db.insert(c, 'notice', {'title': title[:190], 'content': content, 'to_role': role, 'channel': 'inbox', 'level': level, 'link': link,
                                'source': _tr('仓储'), 'read': False, 'time': clock.now()}, raw=True)


def transit_wh(c) -> int:
    """在途虚拟仓（两步调拨的调出 → 调入之间）：没有就建一个。"""
    w = db.get(c, 'warehouse', code='WM-TRANSIT')
    if w:
        return w['id']
    data = {'code': 'WM-TRANSIT', 'name': _tr('调拨在途仓'), 'wtype': 'wip'}
    cols = TABLES['warehouse'].c
    if 'kind' in cols:
        data['kind'] = 'virtual'
    if 'loc_mgmt' in cols:
        data['loc_mgmt'] = False
    if 'allow_neg' in cols:
        data['allow_neg'] = False
    return db.insert(c, 'warehouse', data, raw=True)


def has_role(user, *roles):
    rl = set((user or {}).get('role_list') or []) | {(user or {}).get('role')}
    return bool(rl & set(roles)) or 'admin' in rl


def days_between(a, b):
    a, b = as_date(a), as_date(b)
    return (b - a).days if a and b else None


def add_days(d, n):
    return (as_date(d) or today()) + timedelta(days=n)


def split_sns(v) -> list:
    if not v:
        return []
    if isinstance(v, (list, tuple)):
        return [str(x).strip() for x in v if str(x).strip()]
    import re
    return [x.strip() for x in re.split(r'[\s,;' + chr(0xff0c) + chr(0xff1b) + ']+', str(v)) if x.strip()]


def seq_code(c, table, col, prefix, width=4, suffix=''):
    """在 table.col 里找同前缀的最大流水号 + 1（批号、序列号这类不是 code 字段的号）。"""
    import re
    t = TABLES[table]
    esc = chr(92)
    like = prefix.replace(esc, esc * 2).replace('%', esc + '%').replace('_', esc + '_') + '%'
    rx = re.compile(re.escape(prefix) + r'(\d+)' + re.escape(suffix) + '$')
    vals = c.execute(sa.select(t.c[col]).where(t.c[col].like(like, escape=esc))).scalars()
    nums = [int(m.group(1)) for m in (rx.match(v or '') for v in vals) if m]
    return f"{prefix}{(max(nums) + 1 if nums else 1):0{width}d}{suffix}"


def rule_code(c, rule, entity, rec, table, col):
    """按“编码规则”（cfgcenter code_rule，按适用单据或规则名称找，只认启用的）出号：流水号在 table.col 里续；规则不可用返回 None。"""
    try:
        from ..cfgcenter import core
        t = TABLES['code_rule']          # 编码规则没有编码列：按适用单据或规则名称找（db.get 的 entity 参数是表名，不能当条件用）
        r = (c.execute(sa.select(t).where(t.c.entity == rule).limit(1)).mappings().first()
             or c.execute(sa.select(t).where(t.c.name == rule).limit(1)).mappings().first())
        if not r or (r.get('status') or 'active') != 'active':
            return None
        pre, w, post = core.parts(c, entity, rec, core._segs(dict(r)), clock.now())
        return seq_code(c, table, col, pre, w, post)
    except Exception:   # noqa: BLE001 —— 编码规则不可用时退回默认
        return None
