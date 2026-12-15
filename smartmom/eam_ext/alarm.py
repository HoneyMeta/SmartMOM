"""评估规则（eval_rule）· 测点告警：对象（设备模型 / 设备分类 / IoT 产品 / 单台设备）× 条件（测点 + 取值方式 + 比较）× 触发 / 降噪（持续时间、
窗口内次数、冷却）× 动作（报警记录、报警 + 诊断案例、报警 + 故障申报、仅通知）。

后台每 30 秒评估一次：测点最新值取 tag_latest（采集 / FastBee 拉取都会写），窗口聚合取时序库（smartmom/ts.py）。条件满足 → 记报警（已有的报警记录 alarm，
和设备监控 / 首页提醒同一张表）+ 触发记录；恢复 → 结束报警。健康评分规则（obj = health）由二期健康评估用。
一句话生成规则：POST /api/eam/rules/draft {text}（规则版解析；配了大模型先问大模型）。
"""
from ..i18n import _tr
import asyncio
import logging
import re
import time
from collections import defaultdict, deque
from datetime import timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException

from .. import db, perms
from ..crud import action, attach_labels, out
from ..schema import TABLES
from .common import deleted, fnum, llm_json, need, notify, now, saved, state, who

router = APIRouter()
log = logging.getLogger('mes.eam.rules')
OPS = {'gt': '>', 'ge': '≥', 'lt': '<', 'le': '≤', 'eq': '=', 'ne': '≠', 'between': '∈', 'outside': '∉', 'stale': '⌛'}
AGG = {'last': '', 'avg': '平均', 'max': '最大', 'min': '最小', 'delta': '变化量'}
LEVEL = {'info': '提示', 'warn': '预警', 'critical': '严重'}
INTERVAL_S = 30
_state: dict = {}          # (rule, equipment) -> {'since': 首次满足时刻, 'edges': deque, 'prev': bool}


def _cond_text(cd) -> str:
    a = _tr(AGG.get(cd.get('agg') or 'last', '')) if (cd.get('agg') or 'last') != 'last' else ''
    p = cd['point'] + (_tr('（{a} {s}s）', a=a, s=cd.get('agg_s') or 300) if a else '')
    op = cd.get('op') or 'gt'
    if op == 'between':
        return f"{p} ∈ [{fnum(cd.get('v1')):g}, {fnum(cd.get('v2')):g}]"
    if op == 'outside':
        return f"{p} ∉ [{fnum(cd.get('v1')):g}, {fnum(cd.get('v2')):g}]"
    if op == 'stale':
        return _tr('{p} 无数据超过 {s}s', p=p, s=f"{fnum(cd.get('v1')):g}")
    return f"{p} {OPS[op]} {fnum(cd.get('v1')):g}"


def summary(c, r) -> str:
    conds = db.rows(c, 'eval_cond', rule=r['id'], order=TABLES['eval_cond'].c.seq)
    j = _tr(' 且 ') if (r.get('logic') or 'all') == 'all' else _tr(' 或 ')
    s = j.join(_cond_text(x) for x in conds)
    if r.get('expr'):
        s = (s + j if s else '') + r['expr']
    if r.get('duration_s'):
        s += _tr('，持续 {n}s', n=r['duration_s'])
    if (r.get('count_n') or 1) > 1:
        s += _tr('，{w}s 内 {n} 次', w=r.get('window_s') or 3600, n=r['count_n'])
    return s


# ───────────────────────── 规则对象 → 设备，测点解析 ─────────────────────────
SUBJECT_HOOKS: list = []   # fn(conn, 规则) -> [(主体键, 设备台账行或代用行, 额外测点 | None, 物联网设备行 | None)] | None（物联网平台：规则对象是物联网产品 / 设备 / 分组时）


def subjects(c, r) -> list[tuple]:
    """规则的评估主体：默认是设备台账（键 ('e', id)）；物联网平台挂的钩子能换成物联网设备（键 ('d', id)，测点 = 台账测点 + 设备影子）。"""
    for h in SUBJECT_HOOKS:
        res = h(c, r)
        if res is not None:
            return res
    return [(('e', e['id']), e, None, None) for e in targets(c, r)]


def targets(c, r) -> list[dict]:
    et = TABLES['equipment']
    if r.get('equipment'):
        e = db.get(c, 'equipment', r['equipment'])
        return [e] if e else []
    conds = []
    if r.get('template'):
        t = db.get(c, 'device_template', r['template'])
        if t:
            conds.append(sa.or_(et.c.template == t['code'], sa.and_(et.c.template.is_(None), et.c.etype == t['code'])))
    if r.get('category'):
        conds.append(et.c.category == r['category'])
    if r.get('product'):
        ids = [d['equipment'] for d in db.rows(c, 'iot_device', product=r['product']) if d.get('equipment')]
        conds.append(et.c.id.in_(ids or [-1]))
    return db.rows(c, 'equipment', *conds, order=et.c.code)


def points_of(c, eid) -> dict:
    """设备的测点：{点位路径: {'num', 'ts', 'role'}}（最新值 + 采集点用途）。"""
    tl = db.metadata.tables['tag_latest']
    out_ = {}
    for name, num, value, ts in c.execute(sa.select(tl.c.name, tl.c.num, tl.c.value, tl.c.ts).where(tl.c.equipment == eid)).all():
        v = num
        if v is None:
            v = fnum(value, None)
        out_[name] = {'num': v, 'ts': ts, 'role': None}
    for tp in db.rows(c, 'tag_point', equipment=eid):
        if tp.get('name') in out_:
            out_[tp['name']]['role'] = tp.get('role')
        elif tp.get('name'):
            out_[tp['name']] = {'num': None, 'ts': None, 'role': tp.get('role')}
    return out_


def resolve(spec: str, pts: dict) -> str | None:
    s = (spec or '').strip()
    if not s:
        return None
    if s.lower().startswith('role:'):
        role = s.split(':', 1)[1].strip()
        hits = [k for k, v in pts.items() if v.get('role') == role]
        return sorted(hits, key=lambda k: (pts[k]['num'] is None, k))[0] if hits else None
    if s in pts:
        return s
    low = s.lower()
    for k in pts:
        if k.lower().endswith('/' + low) or k.lower() == low:
            return k
    for k in pts:
        if low in k.lower():
            return k
    return None


def _window(c, eid, name, seconds):
    from .. import ts
    from ..schema import ts_point_t
    if eid is None:          # 没关联设备台账的物联网设备：只有最新值，没有窗口聚合
        return []
    key = c.execute(sa.select(ts_point_t.c.key).where((ts_point_t.c.equipment == eid) & (ts_point_t.c.name == name)).limit(1)).scalar()
    if not key:
        return []
    try:
        return [x['value'] for x in ts.raw(key, now() - timedelta(seconds=int(seconds or 300)), now() + timedelta(seconds=1), limit=5000) if x['value'] is not None]
    except (KeyError, ValueError):
        return []


def cond_value(c, cd, eid, pts):
    name = resolve(cd['point'], pts)
    if not name:
        return None, None, None
    agg = cd.get('agg') or 'last'
    p = pts[name]
    if cd.get('op') == 'stale':
        age = (now() - p['ts']).total_seconds() if p.get('ts') else 1e9
        return name, age, True
    if agg == 'last':
        return name, p.get('num'), p.get('num') is not None
    vals = _window(c, eid, name, cd.get('agg_s') or 300)
    if not vals:
        return name, p.get('num'), p.get('num') is not None
    v = {'avg': sum(vals) / len(vals), 'max': max(vals), 'min': min(vals), 'delta': vals[-1] - vals[0]}[agg]
    return name, v, True


def compare(op, v, a, b=None) -> bool:
    if v is None:
        return False
    a = fnum(a, 0)
    b = fnum(b, a)
    lo, hi = min(a, b), max(a, b)
    return {'gt': v > a, 'ge': v >= a, 'lt': v < a, 'le': v <= a, 'eq': abs(v - a) < 1e-9, 'ne': abs(v - a) >= 1e-9,
            'between': lo <= v <= hi, 'outside': v < lo or v > hi, 'stale': v > a}.get(op or 'gt', False)


def evaluate(c, r, eq, conds=None, pts=None) -> dict:
    """一条规则对一台设备：{'ok': 条件成立, 'detail': 文本, 'value': 第一个条件的值, 'missing': 找不到的测点}。"""
    conds = conds if conds is not None else db.rows(c, 'eval_cond', rule=r['id'], order=TABLES['eval_cond'].c.seq)
    pts = pts if pts is not None else points_of(c, eq['id'])
    res, parts, missing, first = [], [], [], None
    env = {}
    for cd in conds:
        name, v, have = cond_value(c, cd, eq['id'], pts)
        if not name:
            missing.append(cd['point'])
            res.append(False)
            continue
        hit = compare(cd.get('op'), v, cd.get('v1'), cd.get('v2'))
        res.append(bool(hit and have))
        if first is None:
            first = v
        env[name.split('/')[-1]] = v
        env[cd['point'].split('/')[-1].split(':')[-1]] = v
        parts.append(f"{name} = {fnum(v):.3g}" if v is not None else f'{name} = —')
    if r.get('expr'):
        for k, v in pts.items():
            env.setdefault(k.split('/')[-1], v.get('num'))
        try:
            from ..rules import formula
            res.append(bool(formula.evaluate(r['expr'], vars={k.replace(' ', '_'): v for k, v in env.items()}, rec={}, c=c)))
        except Exception as ex:      # noqa: BLE001
            res.append(False)
            parts.append(_tr('公式出错：{e}', e=str(ex)[:80]))
    if not res:
        ok = False
    else:
        ok = all(res) if (r.get('logic') or 'all') == 'all' else any(res)
    return {'ok': ok, 'detail': _tr('；').join(parts), 'value': first, 'missing': missing}


# ───────────────────────── 保存：摘要、条件数、影响设备 ─────────────────────────
def refresh_rule(c, rid):
    r = db.get(c, 'eval_rule', rid)
    if not r:
        return
    conds = db.rows(c, 'eval_cond', rule=rid)
    n = 0
    for _sk, e, extra, _dev in subjects(c, r)[:500]:
        pts = {**(points_of(c, e['id']) if e.get('id') else {}), **(extra or {})}
        if (conds and all(resolve(cd['point'], pts) for cd in conds)) or (not conds and (r.get('trigger') or 'point') != 'point'):
            n += 1
    db.update(c, 'eval_rule', rid, {'summary': summary(c, r)[:190], 'conds': len(conds), 'affected': n}, raw=True)


@saved('eval_rule')
def _rule_saved(c, rid, user, op):
    r = db.get(c, 'eval_rule', rid)
    if op == 'update' and r.get('status') == 'active':
        db.update(c, 'eval_rule', rid, {'version': (r.get('version') or 1) + 1}, raw=True)
    refresh_rule(c, rid)


@saved('eval_cond')
def _cond_saved(c, rid, user, op):
    cd = db.get(c, 'eval_cond', rid)
    if cd.get('op') in ('between', 'outside') and cd.get('v2') is None:
        raise HTTPException(400, _tr('“介于 / 超出范围”要填两个阈值'))
    if not cd.get('seq'):
        db.update(c, 'eval_cond', rid, {'seq': max([x.get('seq') or 0 for x in db.rows(c, 'eval_cond', rule=cd['rule'])] or [0]) + 1}, raw=True)
    refresh_rule(c, cd['rule'])


@deleted('eval_cond')
def _cond_deleted(c, row):
    refresh_rule(c, row['rule'])


@action('eval_rule', 'activate')
def _rule_on(c, r, body, user):
    need(db.rows(c, 'eval_cond', rule=r['id'], limit=1) or r.get('expr') or (r.get('trigger') or 'point') != 'point', _tr('规则还没有条件'))
    db.update(c, 'eval_rule', r['id'], {'status': 'active'}, raw=True)
    refresh_rule(c, r['id'])


@action('eval_rule', 'disable')
def _rule_off(c, r, body, user):
    db.update(c, 'eval_rule', r['id'], {'status': 'disabled'}, raw=True)
    for f in db.rows(c, 'rule_fire', TABLES['rule_fire'].c.rule == r['id'], TABLES['rule_fire'].c.cleared_at.is_(None)):
        _clear(c, f)


@action('eval_rule', 'test')
def _rule_test(c, r, body, user):
    """试算：对规则对象下的每台设备算一遍，不触发。"""
    conds = db.rows(c, 'eval_cond', rule=r['id'], order=TABLES['eval_cond'].c.seq)
    rows = []
    for _sk, e, extra, _dev in subjects(c, r)[:200]:
        x = evaluate(c, r, e, conds, {**(points_of(c, e['id']) if e.get('id') else {}), **(extra or {})})
        rows.append({'equipment': e['code'], 'ok': x['ok'], 'detail': x['detail'], 'missing': x['missing']})
    hit = [x for x in rows if x['ok']]
    return {'msg': _tr('试算 {n} 台设备：{h} 台满足条件', n=len(rows), h=len(hit)) + (_tr('：') + _tr('、').join(x['equipment'] for x in hit[:10]) if hit else ''),
            'rows': rows}


# ───────────────────────── 引擎 ─────────────────────────
def _fire(c, r, eq, x, dev=None):
    t = now()
    msg = _tr('[{code}] {name}（{lv}）：{d}', code=r['code'], name=r['name'], lv=_tr(LEVEL.get(r.get('level') or 'warn', '')), d=x['detail'])[:190]
    aid = None
    act = r.get('action') or 'alarm'
    if act not in ('notify', 'none'):
        aid = db.insert(c, 'alarm', {'equipment': eq.get('id'), 'msg': msg, 'start': t}, raw=True)
    fid = db.insert(c, 'rule_fire', {'rule': r['id'], 'equipment': eq.get('id'), 't': t, 'detail': x['detail'][:190], 'value': x['value'], 'alarm': aid,
                                     'thing_device': (dev or {}).get('id')}, raw=True)
    db.update(c, 'eval_rule', r['id'], {'fire_count': (r.get('fire_count') or 0) + 1, 'last_fire': t}, raw=True)
    if act == 'alarm_fault' and aid:
        from .repair import fault_from_alarm
        frid = fault_from_alarm(c, db.get(c, 'alarm', aid), severity='urgent' if r.get('level') == 'critical' else 'important')
        db.update(c, 'rule_fire', fid, {'fault_report': frid}, raw=True)
    if act == 'alarm_case' and aid:
        try:
            from . import phm_case
            phm_case.on_alarm(c, db.get(c, 'alarm', aid), r)
        except ImportError:
            pass
    if (r.get('level') in ('warn', 'critical') and act != 'none') or act == 'notify':
        notify(c, _tr('{e} {m}', e=eq.get('code') or '', m=msg), role=r.get('notify_role') or 'maint', level='urgent' if r.get('level') == 'critical' else 'warn',
               link=f"/e/eval_rule?id={r['id']}")
    if r.get('cmd_ident'):          # 场景联动：下发指令——物联网平台的设备优先（COMMAND_HOOKS），没有时走外部物联网平台连接器对应的设备
        done = False
        for h in COMMAND_HOOKS:
            done = h(c, r, eq, dev, fid) or done
        if not done and eq.get('id'):
            from . import iot
            xdev = db.get(c, 'iot_device', equipment=eq['id'])
            if xdev:
                try:
                    iot.send_command(c, xdev, r['cmd_ident'], r.get('cmd_value'), f"rule:{r['code']}")
                except HTTPException as ex:
                    log.warning('eam rule command %s: %s', r['code'], ex.detail)
    for h in FIRE_HOOKS:
        h(c, r, eq, fid)
    return fid


FIRE_HOOKS: list = []      # fn(conn, 规则, 设备, 触发记录 id)：二期诊断 / 健康用；物联网平台：安灯 / 维修工单 / 消息通道
COMMAND_HOOKS: list = []   # fn(conn, 规则, 设备台账行, 物联网设备行 | None, 触发记录 id) -> True = 已下发（物联网平台）


def _clear(c, f):
    t = now()
    db.update(c, 'rule_fire', f['id'], {'cleared_at': t}, raw=True)
    if f.get('alarm'):
        a = db.get(c, 'alarm', f['alarm'])
        if a and not a.get('end'):
            db.update(c, 'alarm', a['id'], {'end': t, 'dur_s': round((t - a['start']).total_seconds(), 1) if a.get('start') else None}, raw=True)


def run_once() -> dict:
    """评估全部启用的测点告警规则一遍。返回 {rules, checked, fired, cleared}。"""
    t = now()
    stats = {'rules': 0, 'checked': 0, 'fired': 0, 'cleared': 0}
    rt, ft = TABLES['eval_rule'], TABLES['rule_fire']
    with db.engine.begin() as c:
        rules = db.rows(c, 'eval_rule', rt.c.status == 'active', rt.c.obj == 'point_alarm')
        active = {}
        for f in db.rows(c, 'rule_fire', ft.c.cleared_at.is_(None)):
            active[(f['rule'], ('d', f['thing_device']) if f.get('thing_device') else ('e', f['equipment']))] = f
        cache = {}
        for r in rules:
            if (r.get('trigger') or 'point') != 'point':      # 事件 / 上线 / 离线 / 定时：物联网平台在发生时触发（smartmom/iot/linkage.py）
                continue
            stats['rules'] += 1
            conds = db.rows(c, 'eval_cond', rule=r['id'], order=TABLES['eval_cond'].c.seq)
            if not conds and not r.get('expr'):
                continue
            for sk, eq, extra, dev in subjects(c, r):
                pts = cache.get(sk)
                if pts is None:
                    pts = cache[sk] = {**(points_of(c, eq['id']) if eq.get('id') else {}), **(extra or {})}
                x = evaluate(c, r, eq, conds, pts)
                stats['checked'] += 1
                k = (r['id'], sk)
                st = _state.setdefault(k, {'since': None, 'edges': deque(maxlen=50), 'prev': False})
                f = active.get(k)
                if x['ok']:
                    if not st['prev']:
                        st['since'] = t
                        st['edges'].append(t)
                    st['prev'] = True
                    if f:
                        continue
                    if r.get('duration_s') and (t - st['since']).total_seconds() < r['duration_s']:
                        continue
                    if (r.get('count_n') or 1) > 1:
                        w = r.get('window_s') or 3600
                        if sum(1 for e in st['edges'] if (t - e).total_seconds() <= w) < r['count_n']:
                            continue
                    last = r.get('last_fire')
                    if last and r.get('cooldown_min') and (t - last).total_seconds() < r['cooldown_min'] * 60 and \
                            db.rows(c, 'rule_fire', ft.c.rule == r['id'], (ft.c.thing_device == dev['id']) if dev else (ft.c.equipment == eq['id']),
                                    ft.c.t >= t - timedelta(minutes=r['cooldown_min']), limit=1):
                        continue
                    _fire(c, r, eq, x, dev)
                    r = db.get(c, 'eval_rule', r['id'])
                    stats['fired'] += 1
                else:
                    st['prev'] = False
                    st['since'] = None
                    if f:
                        _clear(c, f)
                        stats['cleared'] += 1
    return stats


async def loop():
    await asyncio.sleep(30)
    while True:
        try:
            await asyncio.to_thread(run_once)
        except Exception:      # noqa: BLE001
            log.exception('eval rules')
        await asyncio.sleep(INTERVAL_S)


# ───────────────────────── 一句话生成规则 ─────────────────────────
UNIT_WORDS = r'(?:℃|°C|度|MPa|bar|kPa|mm/s|mm|A|V|kW|%|rpm|Hz)?'
POINT_WORDS = [(r'主轴.*温|spindle.*temp', 'role:temp'), (r'温度|温升|temp', 'role:temp'), (r'振动|vib', 'role:vib'), (r'电流|current', 'role:current'),
               (r'压力|pressure', 'role:pressure'), (r'负载|load', 'role:load'), (r'功率|power', 'role:power')]


def parse_rule(text: str) -> dict:
    """规则版：“CNC 主轴温度超过 80 度持续 5 分钟报严重”“振动平均值大于 4.5 mm/s”“压力低于 0.5 或高于 0.8 MPa”。"""
    s = str(text or '')
    point = next((p for rx, p in POINT_WORDS if re.search(rx, s, re.I)), None)
    m_path = re.search(r'([A-Za-z][\w]*(?:/[\w]+)+)', s)
    if m_path:
        point = m_path.group(1)
    agg = 'avg' if re.search(r'平均', s) else 'max' if re.search(r'最大|峰值', s) else 'min' if re.search(r'最小', s) else 'last'
    n = r'(-?\d+(?:\.\d+)?)'
    cond = None
    m = re.search(r'(?:低于|小于)\s*' + n + UNIT_WORDS + r'\s*(?:或|或者)\s*(?:高于|大于|超过)\s*' + n, s)
    if m:
        cond = {'op': 'outside', 'v1': float(m.group(1)), 'v2': float(m.group(2))}
    if not cond:
        m = re.search(r'(?:介于|在)\s*' + n + UNIT_WORDS + r'\s*(?:到|至|~|～|-)\s*' + n, s)
        if m:
            cond = {'op': 'between', 'v1': float(m.group(1)), 'v2': float(m.group(2))}
    if not cond:
        for rx, op in ((r'(?:超过|高于|大于|>)\s*' + n, 'gt'), (r'(?:不低于|≥|>=)\s*' + n, 'ge'), (r'(?:低于|小于|<)\s*' + n, 'lt'), (r'(?:不高于|≤|<=)\s*' + n, 'le')):
            m = re.search(rx, s)
            if m:
                cond = {'op': op, 'v1': float(m.group(1))}
                break
    if re.search(r'无数据|断线|没数据|离线', s):
        m = re.search(n + r'\s*(秒|分钟|分|s|min)', s)
        sec = float(m.group(1)) * (60 if m and m.group(2) in ('分钟', '分', 'min') else 1) if m else 300
        cond = {'op': 'stale', 'v1': sec}
    dur = 0
    m = re.search(r'持续\s*' + n + r'\s*(秒|分钟|分|小时|s|min|h)', s)
    if m:
        dur = int(float(m.group(1)) * {'秒': 1, 's': 1, '分钟': 60, '分': 60, 'min': 60, '小时': 3600, 'h': 3600}[m.group(2)])
    level = 'critical' if re.search(r'严重|紧急|停机', s) else 'info' if re.search(r'提示|提醒', s) else 'warn'
    act = 'alarm_fault' if re.search(r'报修|故障申报|转维修', s) else 'alarm_case' if re.search(r'诊断|案例', s) else 'notify' if re.search(r'只通知|仅通知', s) else 'alarm'
    name = re.sub(r'\s+', ' ', s)[:40]
    return {'name': name, 'level': level, 'duration_s': dur, 'action': act, 'conds': [{'point': point or 'role:temp', 'agg': agg, 'agg_s': 300, **cond}] if cond else []}


@router.post('/api/eam/rules/draft')
def rule_draft(body: dict = Body(...), user=Depends(perms.require('phm.eval_rule.create'))):
    """一句话 → 告警规则草稿（建成草稿状态，确认后“启用”）。{text, template?, equipment?, category?}"""
    text = (body.get('text') or '').strip()
    need(text, _tr('请写一句话描述告警规则'))
    js = llm_json(_tr('把这句设备告警要求转成规则：“{t}”。输出 JSON：{{"name":"规则名","level":"info|warn|critical","duration_s":秒,"action":"alarm|alarm_case|alarm_fault|notify",'
                      '"conds":[{{"point":"点位路径最后一段或 role:temp|vib|current|pressure|load|power","agg":"last|avg|max|min|delta","agg_s":300,'
                      '"op":"gt|ge|lt|le|eq|ne|between|outside|stale","v1":数字,"v2":数字或null}}]}}', t=text))
    by = 'llm'
    if not isinstance(js, dict) or not js.get('conds'):
        js, by = parse_rule(text), 'rule'
    need(js.get('conds'), _tr('没识别出条件，请写清楚测点和阈值（如“主轴温度超过 80 度持续 5 分钟”）'))
    with db.engine.begin() as c:
        rid = db.insert(c, 'eval_rule', {'name': str(js.get('name') or text)[:60], 'obj': 'point_alarm', 'level': js.get('level') if js.get('level') in LEVEL else 'warn',
                                         'duration_s': int(fnum(js.get('duration_s'), 0)), 'action': js.get('action') if js.get('action') in
                                         ('alarm', 'alarm_case', 'alarm_fault', 'notify') else 'alarm', 'status': 'draft',
                                         'template': body.get('template') or None, 'equipment': body.get('equipment') or None, 'category': body.get('category') or None})
        for i, cd in enumerate(js['conds'], 1):
            if not isinstance(cd, dict) or not cd.get('point') or cd.get('op') not in OPS:
                continue
            db.insert(c, 'eval_cond', {'rule': rid, 'seq': i, 'point': str(cd['point'])[:120], 'agg': cd.get('agg') if cd.get('agg') in AGG else 'last',
                                       'agg_s': int(fnum(cd.get('agg_s'), 300)), 'op': cd['op'], 'v1': fnum(cd.get('v1'), None), 'v2': fnum(cd.get('v2'), None)})
        refresh_rule(c, rid)
        r = db.get(c, 'eval_rule', rid)
    return {'ok': True, 'id': rid, 'by': by, 'code': r['code'], 'summary': r['summary'],
            'msg': (_tr('大模型') if by == 'llm' else _tr('规则')) + _tr('：已建规则草稿 {code}：{s}', code=r['code'], s=r['summary'])}


@router.get('/api/eam/rules/fires')
def rule_fires(rule: int = 0, equipment: int = 0, days: int = 7, user=Depends(perms.require('phm.rule_fire.read'))):
    ft = TABLES['rule_fire']
    conds = [ft.c.t >= now() - timedelta(days=days)]
    if rule:
        conds.append(ft.c.rule == rule)
    if equipment:
        conds.append(ft.c.equipment == equipment)
    with db.engine.connect() as c:
        rows = attach_labels(c, 'rule_fire', db.rows(c, 'rule_fire', *conds, order=ft.c.t.desc(), limit=500))
    return {'items': out(rows)}
