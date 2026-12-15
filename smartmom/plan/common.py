"""计划管理覆盖的公共部分：参数、周次、工作日（有工厂日历时按日历）、工艺工时、工作中心可用工时与已占负荷。"""
import math
from collections import defaultdict
from datetime import date, datetime, time, timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..db import clock
from ..i18n import _tr
from ..schema import TABLES

# 参数（系统参数表；计划工作台 › 参数）。键 → (默认值, 分组, 说明)
PARAMS = {
    'plan_horizon_days': ('90', 'mrp', 'MRP 计划期（天）'),
    'plan_include_fc': ('1', 'mrp', 'MRP 是否计入预测需求'),
    'plan_include_safety': ('1', 'mrp', 'MRP 是否补足安全库存'),
    'plan_fc_rule': ('week', 'mrp', '预测消耗规则：week = 同一周订单冲减（MRP 原有口径）；backward / forward / both = 按预测消耗的前后向窗口；none = 不冲销'),
    'plan_fc_bwd': ('7', 'mrp', '预测后向消耗天数（订单日期之前的预测）'),
    'plan_fc_fwd': ('7', 'mrp', '预测前向消耗天数（订单日期之后的预测）'),
    'plan_mps_weeks': ('12', 'fence', '主生产计划默认覆盖周数'),
    'plan_dtf_days': ('14', 'fence', '需求时界（天）：时界内只认订单，不认预测'),
    'plan_ptf_days': ('21', 'fence', '计划时界（天）：时界内已确认的主计划冻结，重算不改'),
    'plan_freeze_weeks': ('2', 'fence', '下达时默认冻结周数'),
    'plan_eff_pct': ('85', 'cap', '设备效率 %（可用工时 = 理论工时 × 效率 − 计划停机）'),
    'plan_ot_hours': ('10', 'cap', '每台设备每周最多加班工时'),
    'plan_os_premium_pct': ('15', 'cap', '转委外的额外成本（占加工成本的 %，模拟用）'),
    'plan_ot_rate': ('60', 'cap', '加班费率（元 / 工时，模拟用）'),
    'plan_jobs': ('1', 'exc', '后台作业（例外扫描、负荷重算、预测冲销）：0 = 关闭'),
}
GROUPS = {'mrp': '需求运算参数', 'fence': '计划时界', 'cap': '产能参数', 'exc': '例外与作业'}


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


def need(cond, msg):
    if not cond:
        raise HTTPException(400, msg)


def lines(c, entity, fk, pid):
    t = TABLES[entity]
    q = sa.select(t).where(t.c[fk] == pid)
    if 'seq' in t.c:
        q = q.order_by(t.c.seq, t.c.id)
    return [dict(r) for r in c.execute(q).mappings()]


def monday(d):
    d = as_date(d) or today()
    return d - timedelta(days=d.weekday())


def week_label(d):
    y, w, _ = (as_date(d) or today()).isocalendar()
    return f'{y}-W{w:02d}'


def week_of(label):
    """'2026-W49' → 那周周一。"""
    try:
        y, w = str(label).upper().split('-W')
        return date.fromisocalendar(int(y), int(w), 1)
    except (ValueError, TypeError):
        raise HTTPException(400, _tr('周次格式不对：{v}（应为 2026-W49）', v=label))


def is_workday(c, d) -> bool:
    """工作日：有工厂日历（主数据主题的 smartmom.mdm.calendar）就按日历，否则周一到周五。"""
    try:
        from ..mdm import calendar as cal          # noqa: F401  （主数据主题合并后才有）
        v = cal.is_workday(c, d, None)
        if v is not None:
            return bool(v)
    except Exception:   # noqa: BLE001
        pass
    return d.weekday() < 5


def workdays(c, start, end) -> int:
    n, d = 0, start
    while d <= end:
        n += 1 if is_workday(c, d) else 0
        d += timedelta(days=1)
    return n


def shift_hours(c) -> float:
    from ..erp.mrp import _shift_hours
    return _shift_hours(c)


def route_steps(c, mid):
    r = db.get(c, 'route', product=mid, status='active') or db.get(c, 'route', product=mid)
    if not r:
        return []
    t = TABLES['route_step']
    return db.rows(c, 'route_step', t.c.route == r['id'], order=t.c.seq)


def unit_hours(c, mid) -> dict:
    """{工作中心（工位组）: 每件工时}，按工艺路线标准节拍。"""
    res = defaultdict(float)
    for s in route_steps(c, mid):
        res[s['station_group'] or '—'] += (s['std_cycle_s'] or 0) / 3600
    return dict(res)


def group_machines(c) -> dict:
    from ..services.production import group_capacity
    return group_capacity(c)


def downtime_hours(c, group, start, end) -> float:
    """工作中心在 [start, end] 的计划停机工时（设备停机计划，按设备所在工位组）。"""
    et, ws, dp = TABLES['equipment'], TABLES['workstation'], TABLES['downtime_plan']
    if 'workstation' not in et.c:
        return 0.0
    a, b = datetime.combine(start, time(0)), datetime.combine(end + timedelta(days=1), time(0))
    q = sa.select(dp.c.start, dp.c.end).select_from(dp.join(et, et.c.id == dp.c.equipment).join(ws, ws.c.id == et.c.workstation)).where(
        (sa.func.coalesce(ws.c.group, ws.c.code) == group) & (dp.c.start < b) & (dp.c.end > a))
    h = 0.0
    for s, e in c.execute(q):
        h += max(0.0, (min(e, b) - max(s, a)).total_seconds() / 3600)
    return h


def capacity(c, group, start, end, eff=None):
    """可用工时 = 设备数 × 每天班次工时 × 工作日 × 效率 − 计划停机。返回 dict。"""
    n = max(1, group_machines(c).get(group, 1))
    days = workdays(c, start, end)
    sh = shift_hours(c)
    theory = n * sh * days
    eff = pf(c, 'plan_eff_pct') if eff is None else eff
    down = downtime_hours(c, group, start, end)
    return {'machines': n, 'workdays': days, 'shift_h': r2(sh), 'theory_h': r2(theory), 'eff_pct': eff, 'down_h': r2(down), 'avail_h': r2(max(0.0, theory * eff / 100 - down))}


def released_load(c, start, end):
    """已下达占用：{工作中心: (工时, 单据数)}。工序有排产时间的按排产区间算；没有的（含草稿工单）按（数量 − 完工）× 标准节拍落在交期那周。"""
    res = defaultdict(lambda: [0.0, set()])
    opt, wot = TABLES['wo_op'], TABLES['work_order']
    a, b = datetime.combine(start, time(0)), datetime.combine(end + timedelta(days=1), time(0))
    q = sa.select(opt.c.station_group, opt.c.plan_start, opt.c.plan_end, opt.c.machines, wot.c.id).join(wot, wot.c.id == opt.c.work_order).where(
        wot.c.status.in_(('released', 'in_progress')) & (opt.c.status != 'done'))
    seen = set()
    for g, s, e, mach, wid in c.execute(q):
        seen.add(wid)
        if not s or not e:
            continue
        ov = (min(e, b) - max(s, a)).total_seconds() / 3600
        if ov <= 0:
            continue
        n = len([x for x in (mach or '').split(',') if x]) or 1
        res[g or '—'][0] += ov * n
        res[g or '—'][1].add(wid)
    for w in db.rows(c, 'work_order', wot.c.status.in_(('draft', 'released', 'in_progress'))):       # 草稿工单（主计划 / MRP 下达的）也占产能
        if w['id'] in seen:
            continue
        d = as_date(w['due'])
        if not d or not (start <= d <= end):
            continue
        left = max(0.0, (w['qty'] or 0) - (w['qty_done'] or 0))
        for g, h in unit_hours(c, w['product']).items():
            res[g][0] += left * h
            res[g][1].add(w['id'])
    return {g: (v[0], len(v[1])) for g, v in res.items()}


def load_class(pct) -> str:
    if pct is None:
        return 'low'
    return 'low' if pct < 60 else 'normal' if pct <= 90 else 'tight' if pct <= 100 else 'over'


def lot(c, mid, qty):
    """按物料计划参数取批量（最小批量 / 批量倍数 / 整数）。"""
    from ..erp.mrp import lot_qty, plan_params
    return lot_qty(qty, plan_params(c, mid))


def onhand(c, mid) -> float:
    """现存 = 合格可用（统一算法 wm/usable.py：不算待检 / 不良 / 冻结，扣已预留）。主计划、可承诺、安全库存分析都自己把销售订单当需求，
    给有效销售订单留的库存不再扣（so_demand）。"""
    from ..wm.usable import avail_of
    return avail_of(c, mid, so_demand=True)


def so_open(c, mid, upto=None):
    """未发的销售交货计划：[(日期, 数量, 单号, so_line id)]。"""
    so, sl, sch = TABLES['sales_order'], TABLES['so_line'], TABLES['so_schedule']
    q = sa.select(sch.c.due, sch.c.qty, sch.c.qty_shipped, so.c.code, sl.c.id).join(sl, sl.c.id == sch.c.so_line).join(so, so.c.id == sl.c.sales_order).where(
        so.c.status.in_(('confirmed', 'partial', 'credit_hold')) & (sl.c.status == 'open') & (sl.c.material == mid))
    out = []
    for d, q_, sh, code, lid in c.execute(q):
        left = (q_ or 0) - (sh or 0)
        d = as_date(d) or today()
        if left > 1e-9 and (upto is None or d <= upto):
            out.append((d, left, code, lid))
    return sorted(out)


def notify(c, title, content='', role='planner', link=None, level='info'):
    try:
        from ..sysadmin import channels
        channels.send(c, 'inbox', title, content, role=role, link=link, level=level)
    except Exception:   # noqa: BLE001
        db.insert(c, 'notice', {'title': title[:190], 'content': content, 'to_role': role, 'channel': 'inbox', 'level': level, 'link': link,
                                'source': _tr('计划'), 'read': False, 'time': clock.now()}, raw=True)


def ceil_int(v):
    return int(math.ceil(v - 1e-9))
