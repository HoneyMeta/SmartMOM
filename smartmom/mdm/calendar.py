"""工厂日历计算（给排班 / 排产 / 产能 / 公式 / 计划日历复用）。

    from smartmom.mdm import calendar as cal
    cal.is_workday(c, day, scope)          → True / False；没有维护任何工厂日历时 None（调用方按自己的老规则）
    cal.work_hours(c, day, scope)          → 当天可用工时 h（班次时段 − 休息 − 检修；半天按半天工时；例外可直接改工时）
    cal.shifts_of_day(c, day, scope)       → [{code, name, start, end, hours}]（班制轮转 + 例外改班）
    cal.workdays_between(c, a, b, scope)   → a..b（含两端）的工作日数，b < a 时为负
    cal.add_workdays(c, day, n, scope)     → 往后（n<0 往前）数 n 个工作日
    cal.windows(c, start, days, scope)     → [(开始, 结束, 班次编码)]：排产用的可用时段（跨零点按班制的归属日）
    cal.day_info(c, day, scope)            → 当天完整说明（工作日 / 半天 / 节假日 / 调休 / 休息日 / 例外，原因、班次、工时、加班上限、检修时段）
scope：None（默认日历）、{'plant'|'workshop'|'line'|'work_center': id}、('line', id) 或 'line:3'。

取哪本日历：工作中心的日历 > 适用对象链上最具体的日历例外的"继承自" > 工厂的"工厂日历" > 应用设置 cal.default > 标记为默认的日历。
一天怎么算（后面的覆盖前面的）：周工作日 / 半工作日 → 休息日规则（周期）→ 节假日（日历的节假日来源国家；"调休上班"变工作日）→
日历例外（工厂 → 车间 → 产线 → 工作中心，越具体越后算）→ 班制（班次序列按循环天数轮转，多班组错开）→ 维护窗口 / 检修时段扣工时。
"""
from ..i18n import _tr
import re
import threading
import time
from datetime import date, datetime, timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends

from .. import db, perms
from ..schema import TABLES
from .common import quiet, count, depth, fnum, need, saved, deleted, tick, to_date, today

router = APIRouter()
EPOCH = date(2024, 1, 1)
REST = {'R', 'REST', 'OFF', chr(0x4f11), '-'}          # chr(0x4f11) = 休
_cache: dict = {}
_lock = threading.Lock()
TTL = 5.0


def invalidate(*_):
    with _lock:
        _cache.clear()


def _hm(s):
    try:
        h, m = str(s).strip().split(':')[:2]
        return int(h) * 60 + int(m)
    except (ValueError, AttributeError):
        return None


def _spans(text):
    """'12:00-12:30,17:30-18:00' → [(720, 750), (1050, 1080)]（分钟）。"""
    out = []
    for part in re.split(r'[,\uff0c;\uff1b\s]+', str(text or '')):
        if '-' not in part:
            continue
        a, b = part.split('-', 1)
        x, y = _hm(a), _hm(b)
        if x is not None and y is not None:
            out.append((x, y if y > x else y + 1440))
    return out


def shift_minutes(s) -> tuple:
    """班次 → (开始分钟, 结束分钟（跨零点 > 1440）, 净工时 h)。休息 = max(休息 min, 休息时段合计)。"""
    a, b = _hm(s.get('start') or '00:00'), _hm(s.get('end') or '00:00')
    if a is None or b is None:
        return 0, 0, 0.0
    if b <= a:
        b += 1440
    brk = 0
    for x, y in _spans(s.get('breaks')):
        if x < a:                     # 跨零点班次里零点以后的休息
            x, y = x + 1440, y + 1440
        brk += max(0, min(y, b) - max(x, a))
    rest = max(int(s.get('break_min') or 0), brk)
    return a, b, round(max(0, b - a - rest) / 60, 2)


def shift_capacity_hours(shifts):
    """未指定日历时的单机日工时。每天重复的班次按时间并集计，同一时段最多计一次。"""
    from ..services.scheduling import subtract
    windows = []
    valid = False
    for s in shifts:
        if s.get('active') is False:
            continue
        a, b = _hm(s.get('start')), _hm(s.get('end'))
        if a is None or b is None or not 0 <= a < 1440 or not 0 <= b <= 1440:
            continue
        valid = True
        if b <= a:
            b += 1440
        # 切掉明确的休息时段。跨午夜的休息既可能从前一天延续下来，也可能在次日凌晨。
        cuts = [(x + d, y + d) for x, y in _spans(s.get('breaks')) for d in (-1440, 0, 1440)]
        parts = subtract([(a, b)], cuts)
        available = sum(y - x for x, y in parts)
        if not available:
            continue
        # 只有休息分钟、没有具体时点的部分按比例扣除。与明确的休息时段取较大值。
        net = max(0, b - a - (s.get('break_min') or 0))
        rate = min(1.0, net / available)
        for x, y in parts:
            if x < 1440:
                windows.append((x, min(y, 1440), rate))
            if y > 1440:
                windows.append((max(0, x - 1440), y - 1440, rate))
    if not valid:
        return 8.0
    bounds = sorted({t for x, y, _ in windows for t in (x, y)})
    minutes = sum((end - start) * max((r for x, y, r in windows if x <= start < y), default=0)
                  for start, end in zip(bounds, bounds[1:]))
    return minutes / 60


def _ints(text, lo=1, hi=7):
    out = set()
    for x in re.split(r'[,\uff0c\s]+', str(text or '')):
        x = x.strip()
        if '-' in x:
            p, q = x.split('-', 1)
            if p.isdigit() and q.isdigit():
                out.update(range(int(p), int(q) + 1))
        elif x.isdigit():
            out.add(int(x))
    return {v for v in out if lo <= v <= hi}


def seq_of(p) -> list[str]:
    return [x.strip() for x in re.split(r'[,\uff0c]', str(p.get('sequence') or '')) if x.strip()]


def pattern_codes(p, d: date, team=None) -> list[str]:
    """班制在某天开哪些班：多班组时每个班组错开 循环天数 ÷ 班组数 天，取并集（team 给定时只看那一个班组）。"""
    seq = seq_of(p)
    if not seq:
        return []
    n = len(seq)
    teams = max(1, int(p.get('teams') or 1))
    off = n // teams if teams > 1 else 0
    idx = (d - (to_date(p.get('anchor')) or EPOCH)).days
    out = []
    for k in ([team] if team is not None else range(teams)):
        for code in seq[(idx - k * off) % n].split('+'):
            code = code.strip()
            if code and code.upper() not in REST and code not in out:
                out.append(code)
    return out


# ───────────────────────── 适用对象 ─────────────────────────
def chain(c, scope) -> dict:
    """scope → {plant, workshop, line, work_center}（向上补齐）。"""
    if scope is None or scope == '':
        return {}
    if isinstance(scope, str):
        lv, _, v = scope.partition(':')
        scope = {lv: v}
    elif isinstance(scope, (tuple, list)):
        scope = {scope[0]: scope[1]}
    out = {}
    for lv in ('work_center', 'line', 'workshop', 'plant'):
        v = scope.get(lv)
        if v in (None, ''):
            continue
        r = db.get(c, lv, int(v)) if str(v).isdigit() else db.get(c, lv, code=str(v))
        if r:
            out[lv] = r['id']
    if out.get('work_center'):
        wc = db.get(c, 'work_center', out['work_center'])
        out.setdefault('workshop', wc.get('workshop'))
        out.setdefault('plant', wc.get('plant'))
    if out.get('line'):
        ln = db.get(c, 'line', out['line'])
        out.setdefault('workshop', ln.get('workshop'))
    if out.get('workshop'):
        ws = db.get(c, 'workshop', out['workshop'])
        if ws:
            out.setdefault('plant', ws.get('plant'))
    return {k: v for k, v in out.items() if v}


def _usable(r) -> bool:
    return (r.get('md_status') or 'published') not in ('frozen', 'archived', 'draft')


class Cal:
    """一个适用对象的日历上下文（读一次库，算多天）。"""

    def __init__(self, c, scope=None):
        self.c = c
        self.chain = chain(c, scope)
        self.shifts = {s['code']: s for s in db.rows(c, 'shift')}
        self.patterns = {p['id']: p for p in db.rows(c, 'shift_pattern')}
        self.excs = self._exceptions()
        self.cal = self._calendar()
        self.pattern = None
        for e in self.excs:
            if e.get('pattern'):
                self.pattern = self.patterns.get(e['pattern'])
        if not self.pattern and self.cal and self.cal.get('pattern'):
            self.pattern = self.patterns.get(self.cal['pattern'])
        if self.cal:
            self.workdays = _ints(self.cal.get('workdays')) if self.cal.get('workdays') not in (None, '') else {1, 2, 3, 4, 5}
            self.halfdays = _ints(self.cal.get('halfdays'))
            country = self.cal.get('holiday_country')
            ht = TABLES['holiday']
            self.holidays = [h for h in db.rows(c, 'holiday', ht.c.country == country) if _usable(h)] if country else []
            dt_ = TABLES['calendar_dayoff']
            self.dayoffs = db.rows(c, 'calendar_dayoff', sa.or_(dt_.c.calendar == self.cal['id'], dt_.c.calendar.is_(None)))
            from . import settings
            self.basis = settings.get(c, 'cal.hours_basis') or 'shift'
            self.fixed_h = settings.number(c, 'cal.fixed_hours', default=8.0)
            self.midnight = (self.pattern or {}).get('midnight') or settings.get(c, 'cal.midnight') or 'start'
        self._days: dict = {}
        self.c = None          # 之后不再用连接（上下文会被缓存、跨请求复用）

    def _exceptions(self):
        out = []
        for lv in ('plant', 'workshop', 'line', 'work_center'):
            if not self.chain.get(lv):
                continue
            et = TABLES['calendar_exception']
            for e in db.rows(self.c, 'calendar_exception', (et.c.level == lv) & (et.c[lv] == self.chain[lv]), order=et.c.id):
                if _usable(e):
                    e['lines'] = db.rows(self.c, 'calendar_exception_day', exception=e['id'], order=TABLES['calendar_exception_day'].c.start)
                    out.append(e)
        return out

    def _calendar(self):
        c = self.c
        if self.chain.get('work_center'):
            wc = db.get(c, 'work_center', self.chain['work_center'])
            if wc and wc.get('calendar'):
                r = db.get(c, 'factory_calendar', wc['calendar'])
                if r and _usable(r):
                    return r
        for e in reversed(self.excs):
            if e.get('inherit'):
                r = db.get(c, 'factory_calendar', e['inherit'])
                if r and _usable(r):
                    return r
        if self.chain.get('plant'):
            p = db.get(c, 'plant', self.chain['plant'])
            if p and p.get('calendar'):
                r = db.get(c, 'factory_calendar', p['calendar'])
                if r and _usable(r):
                    return r
        return default_calendar(c)

    # ─────────── 一天 ───────────
    def day(self, d: date) -> dict:
        if d in self._days:
            return self._days[d]
        info = self._day(d)
        self._days[d] = info
        return info

    def _day(self, d):
        if not self.cal:
            return {'date': d.isoformat(), 'calendar': None, 'workday': d.isoweekday() <= 5, 'known': False, 'half': False, 'kind': 'work' if d.isoweekday() <= 5 else 'rest',
                    'reason': _tr('没有工厂日历：按周一到周五'), 'shifts': [], 'hours': 0.0, 'maint': [], 'exception': None}
        wd = d.isoweekday()
        work, half, kind, reason = wd in self.workdays or wd in self.halfdays, wd in self.halfdays and wd not in self.workdays, 'work', ''
        if not work:
            kind, reason = 'rest', _tr('周休')
        if half:
            kind, reason = 'half', _tr('半工作日')
        for r in self.dayoffs:
            if dayoff_hit(r, d):
                work, half, kind, reason = False, False, 'dayoff', r['name']
        for h in self.holidays:
            a, b = to_date(h['start']), to_date(h['end']) or to_date(h['start'])
            if a and a <= d <= b:
                if h.get('kind') == 'workday':
                    work, half, kind, reason = True, False, 'makeup', _tr('调休上班：{n}', n=h['name'])
                else:
                    work, half, kind, reason = False, False, 'holiday', h['name']
        codes, hours_override, maint, exc = None, None, [], None
        for e in self.excs:
            for ln in e['lines']:
                a, b = to_date(ln['start']), to_date(ln['end']) or to_date(ln['start'])
                if not (a and a <= d <= b):
                    continue
                exc = e['code']
                t = ln['etype']
                note = ln.get('note') or e['name']
                if t == 'off':
                    work, half, kind, reason, codes, hours_override = False, False, 'exc_off', note, None, None
                elif t == 'work':
                    work, half, kind, reason = True, False, 'exc_work', note
                    if ln.get('hours'):
                        hours_override = float(ln['hours'])
                elif t == 'shift':
                    work, half, kind, reason = True, False, 'exc_shift', note
                    if ln.get('pattern'):
                        p = self.patterns.get(ln['pattern'])
                        codes = pattern_codes(p, d) if p else codes
                    if ln.get('shifts'):
                        codes = [x.strip() for x in re.split(r'[,\uff0c+]', ln['shifts']) if x.strip()]
                elif t == 'hours':
                    hours_override = float(ln.get('hours') or 0)
                    kind, reason = 'exc_hours', note
                    if hours_override <= 0:
                        work, half = False, False
                    else:
                        work = True
                elif t == 'maint':
                    sp = _spans(ln.get('window'))
                    if not sp:
                        work, half, kind, reason = False, False, 'exc_maint', note
                    else:
                        maint += sp
                        kind, reason = ('exc_maint', note) if kind in ('work', 'half') else (kind, reason)
        maint += maint_hits(self.cal.get('maint_window'), d)
        shifts = []
        if work:
            if codes is None:
                if self.pattern:
                    codes = pattern_codes(self.pattern, d)
                    if not codes:
                        work, kind, reason = False, 'pattern_rest', _tr('班制轮休')
                elif self.cal.get('shifts'):
                    codes = [x.strip() for x in re.split(r'[,\uff0c+]', self.cal['shifts']) if x.strip()]
                else:
                    codes = [s['code'] for s in sorted(self.shifts.values(), key=lambda s: s.get('start') or '') if s.get('active') is not False]
            for code in codes or []:
                s = self.shifts.get(code)
                if not s:
                    continue
                a, b, h = shift_minutes(s)
                shifts.append({'code': code, 'name': s['name'], 'start': s.get('start'), 'end': s.get('end'), 'a': a, 'b': b, 'hours': h})
        if half and shifts:
            left, keep = float(self.cal.get('half_hours') or 4) * 60, []
            for s in shifts:
                if left <= 0:
                    break
                span = min(s['b'] - s['a'], left)
                keep.append({**s, 'b': s['a'] + span, 'hours': round(span / 60, 2), 'end': _fmt(s['a'] + span)})
                left -= span
            shifts = keep
        for s in shifts:          # 检修时段从班次里扣掉
            cut = sum(max(0, min(y, s['b']) - max(x, s['a'])) for x, y in maint)
            if cut:
                s['hours'] = round(max(0.0, s['hours'] - cut / 60), 2)
        hours = round(sum(s['hours'] for s in shifts), 2) if work else 0.0
        if work and self.basis == 'fixed':
            hours = float(self.cal.get('half_hours') or 4) if half else self.fixed_h
        if hours_override is not None:
            hours = hours_override
        if work and not shifts and hours_override is None and self.basis != 'fixed':
            work, kind = False, 'no_shift'
            reason = reason or _tr('没有可用班次')
        return {'date': d.isoformat(), 'calendar': self.cal['code'], 'known': True, 'workday': bool(work), 'half': bool(half and work), 'kind': kind if work or kind != 'work' else 'rest',
                'reason': reason, 'shifts': [{k: v for k, v in s.items() if k not in ('a', 'b')} for s in shifts], '_spans': [(s['a'], s['b'], s['code']) for s in shifts],
                'hours': hours, 'ot_max': self.cal.get('ot_max_day'), 'maint': [f'{_fmt(x)}-{_fmt(y)}' for x, y in maint], 'exception': exc}


def _fmt(m):
    m = int(m) % 1440
    return f'{m // 60:02d}:{m % 60:02d}'


def dayoff_hit(r, d: date) -> bool:
    a = to_date(r.get('start'))
    if not a:
        return False
    b = to_date(r.get('end')) or a
    until = to_date(r.get('until'))
    if until and d > until:
        return False
    if d < a:
        return False
    cyc = r.get('cycle') or 'none'
    if cyc == 'none':
        return a <= d <= b
    span = (b - a).days
    if cyc in ('week', '2week'):
        k = 7 if cyc == 'week' else 14
        return ((d - a).days % k) <= span
    if cyc == 'month':
        for back in range(span + 1):
            x = d - timedelta(days=back)
            if x.day == a.day:
                return True
        return False
    if cyc == 'year':
        for back in range(span + 1):
            x = d - timedelta(days=back)
            if (x.month, x.day) == (a.month, a.day):
                return True
    return False


def maint_hits(text, d: date) -> list:
    """维护窗口：W6 20:00-24:00（每周六）、M1 08:00-12:00（每月 1 日）、MW1-7 08:00-16:00（每月第 1 个周日），多个用分号隔开。"""
    out = []
    for part in re.split(r'[;\uff1b\n]+', str(text or '')):
        m = re.match(r'\s*(W(\d)|M(\d{1,2})|MW(\d)-(\d))\s+(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})', part, re.I)
        if not m:
            continue
        ok = False
        if m.group(2):
            ok = d.isoweekday() == int(m.group(2))
        elif m.group(3):
            ok = d.day == int(m.group(3))
        elif m.group(4):
            ok = d.isoweekday() == int(m.group(5)) and (d.day - 1) // 7 + 1 == int(m.group(4))
        if ok:
            a, b = _hm(m.group(6)), _hm(m.group(7))
            out.append((a, b if b > a else b + 1440))
    return out


def default_calendar(c):
    from . import settings
    code = settings.get(c, 'cal.default')
    if code:
        r = db.get(c, 'factory_calendar', code=code)
        if r and _usable(r):
            return r
    ct = TABLES['factory_calendar']
    for r in db.rows(c, 'factory_calendar', ct.c.is_default.is_(True), order=ct.c.id):
        if _usable(r):
            return r
    return None


def ctx(c, scope=None) -> Cal:
    key = repr(scope)
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < TTL:
            return hit[1]
    cx = Cal(c, scope)
    with _lock:
        _cache[key] = (time.time(), cx)
    return cx


def has_calendar(c) -> bool:
    return ctx(c, None).cal is not None or bool(count(c, 'factory_calendar'))


# ───────────────────────── 对外函数 ─────────────────────────
def day_info(c, day, scope=None) -> dict:
    info = dict(ctx(c, scope).day(to_date(day)))
    info.pop('_spans', None)
    return info


def is_workday(c, day, scope=None):
    cx = ctx(c, scope)
    if not cx.cal:
        return None
    return cx.day(to_date(day))['workday']


def work_hours(c, day, scope=None):
    cx = ctx(c, scope)
    if not cx.cal:
        return None
    return cx.day(to_date(day))['hours']


def shifts_of_day(c, day, scope=None) -> list:
    return list(ctx(c, scope).day(to_date(day))['shifts'])


def workdays_between(c, a, b, scope=None):
    cx = ctx(c, scope)
    if not cx.cal:
        return None
    a, b = to_date(a), to_date(b)
    sign = 1
    if b < a:
        a, b, sign = b, a, -1
    n, d = 0, a
    while d <= b:
        n += cx.day(d)['workday']
        d += timedelta(days=1)
    return n * sign


def add_workdays(c, day, n, scope=None):
    cx = ctx(c, scope)
    d = to_date(day)
    if not cx.cal:
        return None
    step = 1 if n >= 0 else -1
    left = abs(int(n))
    guard_ = 0
    while left > 0 and guard_ < 3660:
        d += timedelta(days=step)
        guard_ += 1
        if cx.day(d)['workday']:
            left -= 1
    return d


def hours_between(c, a, b, scope=None):
    cx = ctx(c, scope)
    if not cx.cal:
        return None
    a, b = to_date(a), to_date(b)
    tot, d = 0.0, a
    while d <= b:
        tot += cx.day(d)['hours']
        d += timedelta(days=1)
    return round(tot, 2)


def windows(c, start: datetime, days: int, scope=None):
    """排产可用时段：[(开始, 结束, 班次编码)]，按日历的班次 / 半天 / 例外；检修时段从时段里切掉。没有日历时 None。"""
    cx = ctx(c, scope)
    if not cx.cal:
        return None
    out = []
    d0 = start.date() - timedelta(days=1)
    for i in range(days + 2):
        d = d0 + timedelta(days=i)
        info = cx.day(d)
        if not info['workday']:
            continue
        base = datetime(d.year, d.month, d.day)
        cuts = _spans(','.join(info['maint']))
        for a, b, code in info['_spans']:
            shift_d = -1440 if (cx.midnight == 'end' and b > 1440) else 0
            segs = [(a, b)]
            for x, y in cuts:
                nxt = []
                for p, q in segs:
                    if y <= p or x >= q:
                        nxt.append((p, q))
                        continue
                    if x > p:
                        nxt.append((p, x))
                    if y < q:
                        nxt.append((y, q))
                segs = nxt
            for p, q in segs:
                out.append((base + timedelta(minutes=p + shift_d), base + timedelta(minutes=q + shift_d), code))
    out.sort()
    return out


def month(c, ym: str, scope=None) -> dict:
    y, m = [int(x) for x in str(ym)[:7].split('-')]
    d = date(y, m, 1)
    cx = ctx(c, scope)
    days = []
    while d.month == m:
        info = dict(cx.day(d))
        info.pop('_spans', None)
        days.append(info)
        d += timedelta(days=1)
    work = [x for x in days if x['workday']]
    return {'calendar': (cx.cal or {}).get('code'), 'calendar_name': (cx.cal or {}).get('name'), 'pattern': (cx.pattern or {}).get('code'), 'chain': cx.chain,
            'days': days, 'workdays': len(work), 'halfdays': sum(1 for x in work if x['half']), 'hours': round(sum(x['hours'] for x in work), 2),
            'holidays': sum(1 for x in days if x['kind'] == 'holiday'), 'exceptions': sum(1 for x in days if x['exception'])}


def team_shift(c, pattern_id, team_index: int, day) -> list:
    """某个班组在某天上哪个班（四班三运转等：班组 k 错开 k × 循环天数 ÷ 班组数 天）。"""
    p = db.get(c, 'shift_pattern', pattern_id)
    return pattern_codes(p, to_date(day), team=team_index) if p else []


# ───────────────────────── 保存时的计算与校验 ─────────────────────────
@saved('shift')
def _shift_saved(c, rid, user, op):
    s = db.get(c, 'shift', rid)
    need(_hm(s.get('start')) is not None and _hm(s.get('end')) is not None, _tr('开始 / 结束要写成 HH:MM'))
    a, b, h = shift_minutes(s)
    quiet(c, 'shift', rid, {'hours': h, 'cross_day': b > 1440})
    invalidate()


@saved('shift_pattern')
def _pattern_saved(c, rid, user, op):
    p = db.get(c, 'shift_pattern', rid)
    seq = seq_of(p)
    need(seq, _tr('请填写班次序列'))
    codes = {s['code'] for s in db.rows(c, 'shift')}
    bad = sorted({x.strip() for item in seq for x in item.split('+') if x.strip() and x.strip().upper() not in REST and x.strip() not in codes})
    need(not bad, _tr('班次序列里这些班次不存在：{v}', v=', '.join(bad)))
    teams = max(1, int(p.get('teams') or 1))
    need(teams <= len(seq), _tr('轮转班组数不能大于循环天数'))
    quiet(c, 'shift_pattern', rid, {'cycle_days': len(seq)})
    invalidate()


@saved('holiday')
def _holiday_saved(c, rid, user, op):
    h = db.get(c, 'holiday', rid)
    a, b = to_date(h['start']), to_date(h['end'])
    need(a and b and b >= a, _tr('结束日期不能早于开始日期'))
    quiet(c, 'holiday', rid, {'days': h.get('days') or (b - a).days + 1, 'year': a.year})
    invalidate()


@saved('factory_calendar')
def _cal_saved(c, rid, user, op):
    r = db.get(c, 'factory_calendar', rid)
    for k in ('workdays', 'halfdays'):
        v = str(r.get(k) or '').strip()
        need(not v or _ints(v), _tr('{k} 要写成 1–7 的数字，逗号分隔', k=k))
    for part in re.split(r'[;\uff1b\n]+', str(r.get('maint_window') or '')):
        need(not part.strip() or re.match(r'\s*(W\d|M\d{1,2}|MW\d-\d)\s+\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2}', part, re.I),
             _tr('维护窗口格式不对：{v}（例：W6 20:00-24:00）', v=part.strip()))
    if r.get('is_default'):
        ct = TABLES['factory_calendar']
        c.execute(ct.update().where((ct.c.id != rid) & (ct.c.is_default.is_(True))).values(is_default=False))
    invalidate()


@saved('calendar_dayoff')
def _dayoff_saved(c, rid, user, op):
    r = db.get(c, 'calendar_dayoff', rid)
    a, b = to_date(r['start']), to_date(r.get('end'))
    need(not b or b >= a, _tr('结束日期不能早于开始日期'))
    if (r.get('cycle') or 'none') in ('week', '2week') and b:
        need((b - a).days < (7 if r['cycle'] == 'week' else 14), _tr('循环的休息日跨度要小于循环周期'))
    invalidate()


def refresh_exception(c, eid):
    e = db.get(c, 'calendar_exception', eid)
    if not e:
        return
    lines = db.rows(c, 'calendar_exception_day', exception=eid, order=TABLES['calendar_exception_day'].c.start)
    n = sum(((to_date(x['end']) or to_date(x['start'])) - to_date(x['start'])).days + 1 for x in lines if x.get('start'))
    t0 = today()
    nxt = next((x for x in lines if (to_date(x['end']) or to_date(x['start'])) >= t0), None)
    lv = e.get('level') or 'workshop'
    from ..crud import label_of
    tgt = db.get(c, lv, e[lv]) if e.get(lv) else None
    db.update(c, 'calendar_exception', eid, {'days': n, 'target': label_of(tgt) if tgt else '', 'next_start': nxt['start'] if nxt else None,
                                             'next_end': (nxt['end'] or nxt['start']) if nxt else None, 'next_note': (nxt.get('note') or '') if nxt else '',
                                             'etype': nxt['etype'] if nxt else None}, raw=True)


@saved('calendar_exception')
def _exc_saved(c, rid, user, op):
    e = db.get(c, 'calendar_exception', rid)
    lv = e.get('level') or 'workshop'
    need(e.get(lv), _tr('适用层级是{v}时要选{v}', v={'plant': _tr('工厂'), 'workshop': _tr('车间'), 'line': _tr('产线'), 'work_center': _tr('工作中心')}[lv]))
    refresh_exception(c, rid)
    invalidate()


@saved('calendar_exception_day')
def _excday_saved(c, rid, user, op):
    r = db.get(c, 'calendar_exception_day', rid)
    a, b = to_date(r['start']), to_date(r.get('end'))
    need(not b or b >= a, _tr('结束日期不能早于开始日期'))
    if r['etype'] == 'maint' and r.get('window'):
        need(_spans(r['window']), _tr('时段要写成 HH:MM-HH:MM'))
    refresh_exception(c, r['exception'])
    invalidate()


@deleted('calendar_exception_day')
def _excday_deleted(c, row):
    refresh_exception(c, row['exception'])
    invalidate()


for _e in ('holiday', 'factory_calendar', 'calendar_dayoff', 'shift_pattern', 'calendar_exception', 'shift', 'plant', 'work_center'):
    deleted(_e)(invalidate)
saved('plant', 'work_center')(invalidate)


@tick(3600, 'mdm_cal_next')
def _next_tick():
    with db.engine.begin() as c:
        for e in db.rows(c, 'calendar_exception'):
            refresh_exception(c, e['id'])


# ───────────────────────── 接到现有使用方 ─────────────────────────
def roster_hook(c, d, plan=None):
    """生产执行排班（mes_ext.roster.WORKDAY_HOOKS）：计划挂了产线 → 按产线（车间 / 工厂）的日历；否则按默认日历；都没有 → None（按计划自己的休息日）。"""
    scope = {'line': plan['line']} if plan and plan.get('line') else None
    return is_workday(c, d, scope)


def formula_hook(d):
    """规则引擎公式 NETWORKDAYS / ISWORKDAY（rules.formula.WORKDAY_HOOKS）。"""
    with db.engine.connect() as c:
        return is_workday(c, d)


def schedule_hook(c, start, days, shifts=None):
    """有限产能排产（services.scheduling.WINDOW_HOOKS）：按日历的班次时段。"""
    return windows(c, start, days)


def capacity_hook(c, week_start, days=7):
    """MRP 周产能（erp.mrp.CAPACITY_HOOKS）：一周的日历工时。"""
    return hours_between(c, week_start, to_date(week_start) + timedelta(days=days - 1))


# ───────────────────────── 接口 ─────────────────────────
def _scope_arg(scope):
    return scope or None


@router.get('/api/mdm/calendar/month')
def api_month(ym: str = '', scope: str = '', user=Depends(perms.require('calendar.factory_calendar.read'))):
    with db.engine.connect() as c:
        return month(c, ym or today().isoformat()[:7], _scope_arg(scope))


@router.get('/api/mdm/calendar/day')
def api_day(day: str = '', scope: str = '', user=Depends(perms.require('calendar.factory_calendar.read'))):
    with db.engine.connect() as c:
        return day_info(c, day or today(), _scope_arg(scope))


@router.get('/api/mdm/calendar/scopes')
def api_scopes(user=Depends(perms.require('calendar.factory_calendar.read'))):
    """月历页的适用对象：工厂 / 车间 / 产线 / 工作中心（带各自用的日历）。"""
    from ..crud import label_of
    out = []
    with db.engine.connect() as c:
        for lv in ('plant', 'workshop', 'line', 'work_center'):
            for r in db.rows(c, lv, order=TABLES[lv].c.code):
                cx = ctx(c, f'{lv}:{r["id"]}')
                out.append({'key': f'{lv}:{r["id"]}', 'level': lv, 'label': label_of(r), 'calendar': (cx.cal or {}).get('code'),
                            'exceptions': len(cx.excs)})
        dc = default_calendar(c)
        return {'scopes': out, 'default': (dc or {}).get('code'), 'calendars': [{'id': r['id'], 'code': r['code'], 'name': r['name']} for r in db.rows(c, 'factory_calendar')]}


@router.post('/api/mdm/calendar/workdays')
def api_workdays(body: dict = Body(...), user=Depends(perms.require('calendar.factory_calendar.read'))):
    """区间计算：{start, end, scope} → 工作日数、工时；{start, n, scope} → 往后第 n 个工作日。"""
    sc = _scope_arg(body.get('scope'))
    with db.engine.connect() as c:
        if body.get('n') not in (None, ''):
            d = add_workdays(c, body.get('start') or today(), int(body['n']), sc)
            return {'date': d.isoformat() if d else None}
        a, b = body.get('start') or today(), body.get('end') or today()
        return {'workdays': workdays_between(c, a, b, sc), 'hours': hours_between(c, a, b, sc)}
