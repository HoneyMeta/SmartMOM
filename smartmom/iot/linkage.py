"""场景联动 = 评估规则（eval_rule，smartmom/eam_ext/alarm.py）的扩展，不是另一套引擎。

规则对象可以是物联网产品 / 设备 / 设备分组（thing_product / thing_device / thing_group）：评估主体换成这些设备，测点 = 设备台账的测点 + 设备影子的属性
（按标识符和映射点位都能写条件）。触发方式（trigger）：
  point     测点条件（原来的方式，后台每 30 秒评估；持续时间 / 次数窗口 / 冷却照旧；条件不再满足时恢复）
  event     设备事件（event_ident 为空 = 任何事件）；发生时马上评估附加条件（有的话）再触发
  online / offline   设备上线 / 离线；离线触发的记录在设备重新上线时恢复
  schedule  定时：at_times（HH:MM，多个逗号分隔，过点 10 分钟内补触发）或 every_min（每 N 分钟），weekdays 限星期几
动作：原来的（报警 / 报警 + 诊断案例 / 报警 + 故障申报 / 仅通知）+ 不生成报警 + 发起安灯（do_andon）+ 建维修工单（do_repair）+ 消息通道（channel）
+ 下发指令（cmd_ident / cmd_value；目标 cmd_device，空 = 触发的设备或设备台账对应的物联网设备）。
"""
from ..i18n import _tr
import json
import logging
import re
from datetime import timedelta

from fastapi import HTTPException

from .. import db
from ..schema import TABLES
from . import devices as D, model as M

log = logging.getLogger('mes.iot.linkage')
SCHED_GRACE_MIN = 10


def _num(v):
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def shadow_points(dev, prod) -> dict:
    """设备影子 → 评估规则的测点：{标识符 / 映射点位: {'num', 'ts', 'role'}}。"""
    rep, _ = D.shadow(dev)
    out = {}
    for p in M.tsl_of(prod)['properties']:
        r = rep.get(p['id'])
        if not r:
            continue
        x = {'num': _num(r.get('v')), 'ts': db.parse_dt(r.get('t')), 'role': p.get('role')}
        out[p['id']] = x
        if p.get('tag'):
            out.setdefault(p['tag'], x)
    return out


def _eqrow(c, dev):
    eq = db.get(c, 'equipment', dev['equipment']) if dev.get('equipment') else None
    return eq or {'id': None, 'code': dev['code'], 'name': dev['name']}


def has_iot_target(r) -> bool:
    return bool(r.get('thing_product') or r.get('thing_device') or r.get('thing_group'))


def subjects_hook(c, r):
    if not has_iot_target(r):
        return None
    prods = {}
    out = []
    for d in D.devices_of(c, product=r.get('thing_product'), device=r.get('thing_device'), group=r.get('thing_group')):
        if d.get('enabled') is False:
            continue
        prod = prods.get(d['product']) or prods.setdefault(d['product'], D.product(c, d))
        out.append((('d', d['id']), _eqrow(c, d), shadow_points(d, prod), d))
    return out


def matches(c, r, dev) -> bool:
    if has_iot_target(r):
        if r.get('thing_device') and r['thing_device'] != dev['id']:
            return False
        if r.get('thing_product') and r['thing_product'] != dev['product']:
            return False
        if r.get('thing_group') and dev.get('grp') not in D.group_ids(c, r['thing_group']):
            return False
        return True
    if not dev.get('equipment'):
        return False
    from ..eam_ext import alarm
    return any(e['id'] == dev['equipment'] for e in alarm.targets(c, r))


# ───────────────────────── 动作 ─────────────────────────
def command_hook(c, r, eq, dev, fid) -> bool:
    """下发指令：目标 = cmd_device > 触发的设备 > 设备台账对应的物联网设备；找到目标就算本平台处理了（下发失败记在触发记录详情里）。"""
    from . import commands as C
    ident = r['cmd_ident']
    target = db.get(c, 'thing_device', r['cmd_device']) if r.get('cmd_device') else dev
    if not target and eq.get('id'):          # 设备台账对应的本平台设备里，物模型有这个标识符的那台
        target = next((d for d in db.rows(c, 'thing_device', equipment=eq['id'])
                       if M.find(M.tsl_of(D.product(c, d)), ident)[0] in ('property', 'service')), None)
    if not target:
        return False
    kind, d = M.find(M.tsl_of(D.product(c, target)), ident)
    raw = r.get('cmd_value')
    if kind == 'service':
        try:
            params = json.loads(raw) if raw and str(raw).strip().startswith('{') else ({'value': raw} if raw not in (None, '') else {})
        except ValueError:
            params = {'value': raw}
        k = 'invoke'
    else:
        params, k = {'value': raw}, 'set'
    try:
        cmd = C.execute(c, target, k, ident, params, source='rule', rule=r['id'])
        db.update(c, 'rule_fire', fid, {'command': cmd['id']}, raw=True)
    except HTTPException as ex:
        f = db.get(c, 'rule_fire', fid)
        db.update(c, 'rule_fire', fid, {'detail': ((f or {}).get('detail') or '') + _tr('；指令没下发：{e}', e=ex.detail)[:120]}, raw=True)
        log.warning('linkage command %s: %s', r.get('code'), ex.detail)
    return True


def fire_hook(c, r, eq, fid):
    """安灯 / 维修工单 / 消息通道。"""
    if not (r.get('do_andon') or r.get('do_repair') or r.get('channel')):
        return
    f = db.get(c, 'rule_fire', fid) or {}
    dev = db.get(c, 'thing_device', f['thing_device']) if f.get('thing_device') else None
    who = dev['code'] if dev else (eq.get('code') or '')
    text = _tr('[{code}] {name}：{d}', code=r['code'], name=r['name'], d=f.get('detail') or '')[:180]
    vals = {}
    if r.get('do_andon'):
        from ..mes_ext.common import raise_andon
        vals['andon'] = raise_andon(c, 'equipment', _tr('{w} {t}', w=who, t=text)[:190], equipment=eq.get('id'), by=_tr('场景联动'), source='auto')
    if r.get('do_repair'):
        if eq.get('id'):
            vals['repair_order'] = db.insert(c, 'repair_order', {'equipment': eq['id'], 'fault': text, 'reported_by': _tr('场景联动'), 'reported_at': f.get('t') or D.now(),
                                                                 'level': 'urgent' if r.get('level') == 'critical' else 'normal', 'status': 'reported'}, raw=True)
        else:
            log.info('linkage %s: no equipment for repair order (%s)', r.get('code'), who)
    if r.get('channel'):
        ch = db.get(c, 'msg_channel', r['channel'])
        if ch:
            from ..sysadmin import channels
            channels.send(c, ch['code'], _tr('{w} {n}', w=who, n=r['name'])[:190], text, role=r.get('notify_role') or 'maint',
                          link=f"/iot/linkage?id={r['id']}", level='urgent' if r.get('level') == 'critical' else 'warn')
    if vals:
        db.update(c, 'rule_fire', fid, vals, raw=True)


# ───────────────────────── 事件 / 上线 / 离线 / 定时 ─────────────────────────
def active_rules(c, trigger) -> list[dict]:
    rt = TABLES['eval_rule']
    return db.rows(c, 'eval_rule', rt.c.status == 'active', rt.c.trigger == trigger)


def fire_now(c, r, dev, detail, value=None, one_shot=True, manual=False) -> int | None:
    """事件类触发：附加条件（有就评估）→ 冷却 → 触发（_fire：报警 / 通知 / 指令 / 安灯 / 工单 / 通道）。one_shot = 触发记录马上恢复（报警保留给人确认）。"""
    from ..eam_ext import alarm
    ft = TABLES['rule_fire']
    t = D.now()
    eq = _eqrow(c, dev) if dev else {'id': None, 'code': '', 'name': ''}
    conds = db.rows(c, 'eval_cond', rule=r['id'], order=TABLES['eval_cond'].c.seq)
    x = {'ok': True, 'detail': detail, 'value': value, 'missing': []}
    if conds or r.get('expr'):
        pts = {**(alarm.points_of(c, eq['id']) if eq.get('id') else {}), **(shadow_points(dev, D.product(c, dev)) if dev else {})}
        y = alarm.evaluate(c, r, eq, conds, pts)
        if not y['ok']:
            return None
        x['detail'] = _tr('{a}；{b}', a=detail, b=y['detail']) if y['detail'] else detail
    if r.get('cooldown_min') and not manual:          # 手动触发（演示 / 调试）不看冷却
        who = (ft.c.thing_device == dev['id']) if dev else ft.c.thing_device.is_(None)
        if db.rows(c, 'rule_fire', ft.c.rule == r['id'], who, ft.c.t >= t - timedelta(minutes=r['cooldown_min']), limit=1):
            return None
    fid = alarm._fire(c, r, eq, x, dev)
    if one_shot:
        db.update(c, 'rule_fire', fid, {'cleared_at': t}, raw=True)
    return fid


def on_event(c, dev, ident, data, eid):
    if str(ident).startswith('$'):
        return
    for r in active_rules(c, 'event'):
        if r.get('event_ident') and r['event_ident'] != ident:
            continue
        if matches(c, r, dev):
            fire_now(c, r, dev, _tr('{d} 事件 {e}：{v}', d=dev['code'], e=ident, v=json.dumps(data, ensure_ascii=False, default=str)[:80] if data else ''),
                     _num((data or {}).get('value')) if isinstance(data, dict) else _num(data))


def on_state(c, dev, old, new):
    from ..eam_ext import alarm
    ft = TABLES['rule_fire']
    if new == 'online':          # 离线触发的记录：设备回来了就恢复
        for f in db.rows(c, 'rule_fire', ft.c.thing_device == dev['id'], ft.c.cleared_at.is_(None)):
            r = db.get(c, 'eval_rule', f['rule'])
            if r and r.get('trigger') == 'offline':
                alarm._clear(c, f)
    if new not in ('online', 'offline') or old == 'never' and new == 'offline':
        return
    for r in active_rules(c, new):
        if matches(c, r, dev):
            fire_now(c, r, dev, _tr('{d} {s}', d=dev['code'], s=_tr('上线') if new == 'online' else _tr('离线')), one_shot=new == 'online')


def _weekdays(s) -> set:
    out = set()
    for part in re.split(r'[,，\s]+', str(s or '').strip()):
        if not part:
            continue
        m = re.fullmatch(r'([1-7])\s*[-~]\s*([1-7])', part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            out |= set(range(min(a, b), max(a, b) + 1))
        elif part.isdigit() and 1 <= int(part) <= 7:
            out.add(int(part))
    return out


def due(r, t) -> bool:
    """定时规则这一刻该不该触发（t = 墙上时间）。"""
    wd = _weekdays(r.get('weekdays'))
    if wd and t.isoweekday() not in wd:
        return False
    last = r.get('last_sched')
    if r.get('every_min'):
        return last is None or (t - last).total_seconds() >= int(r['every_min']) * 60 - 1
    for s in re.split(r'[,，\s]+', str(r.get('at_times') or '')):
        m = re.fullmatch(r'(\d{1,2})[:：](\d{2})', s.strip())
        if not m:
            continue
        slot = t.replace(hour=min(23, int(m.group(1))), minute=min(59, int(m.group(2))), second=0, microsecond=0)
        if slot <= t < slot + timedelta(minutes=SCHED_GRACE_MIN) and (last is None or last < slot):
            return True
    return False


def check_schedules(c, t=None) -> int:
    t = t or db.clock_wall()
    n = 0
    for r in active_rules(c, 'schedule'):
        if not due(r, t):
            continue
        db.update(c, 'eval_rule', r['id'], {'last_sched': t}, raw=True)
        devs = [d for d in D.devices_of(c, product=r.get('thing_product'), device=r.get('thing_device'), group=r.get('thing_group'))
                if d.get('enabled') is not False] if has_iot_target(r) else []
        if not devs and has_iot_target(r):
            continue
        for d in devs or [None]:
            fid = fire_now(c, r, d, _tr('定时触发 {t}', t=t.strftime('%H:%M')))
            n += fid is not None
    return n


def install():
    from ..eam_ext import alarm
    if subjects_hook not in alarm.SUBJECT_HOOKS:
        alarm.SUBJECT_HOOKS.append(subjects_hook)
    if command_hook not in alarm.COMMAND_HOOKS:
        alarm.COMMAND_HOOKS.append(command_hook)
    if fire_hook not in alarm.FIRE_HOOKS:
        alarm.FIRE_HOOKS.append(fire_hook)
    if on_event not in D.EVENT_HOOKS:
        D.EVENT_HOOKS.append(on_event)
    if on_state not in D.STATE_HOOKS:
        D.STATE_HOOKS.append(on_state)


# ───────────────────────── 保存（场景联动页面） ─────────────────────────
RULE_FIELDS = ('name', 'trigger', 'thing_product', 'thing_device', 'thing_group', 'event_ident', 'at_times', 'weekdays', 'every_min', 'level', 'action',
               'notify_role', 'channel', 'do_andon', 'do_repair', 'cmd_ident', 'cmd_value', 'cmd_device', 'duration_s', 'cooldown_min', 'logic', 'expr')
COND_FIELDS = ('point', 'agg', 'agg_s', 'op', 'v1', 'v2')


def save(c, body: dict, rid=None) -> int:
    """场景联动规则 = 评估规则 + 条件，一次保存（新建是草稿，启用 / 停用走规则的动作）。"""
    from ..eam_ext import alarm
    vals = {k: body.get(k) for k in RULE_FIELDS if k in body}
    vals.update(linkage=True, obj='point_alarm')
    trig = vals.get('trigger') or 'point'
    if trig not in ('point', 'event', 'online', 'offline', 'schedule'):
        raise HTTPException(400, _tr('触发方式不对'))
    if not (vals.get('name') or '').strip():
        raise HTTPException(400, _tr('请填写规则名称'))
    if trig == 'schedule' and not (vals.get('at_times') or vals.get('every_min')):
        raise HTTPException(400, _tr('定时触发要填时间点或间隔'))
    if trig in ('event', 'online', 'offline') and not has_iot_target(vals):
        raise HTTPException(400, _tr('设备事件 / 上线 / 离线触发要选物联网产品、设备或分组'))
    conds = [x for x in body.get('conds') or [] if isinstance(x, dict) and str(x.get('point') or '').strip()]
    if trig == 'point' and not conds and not vals.get('expr'):
        raise HTTPException(400, _tr('测点条件触发至少要有一个条件'))
    for x in conds:
        if x.get('op') not in alarm.OPS:
            raise HTTPException(400, _tr('比较方式不对：{o}', o=x.get('op')))
        if x.get('op') in ('between', 'outside') and x.get('v2') in (None, ''):
            raise HTTPException(400, _tr('“介于 / 超出范围”要填两个阈值'))
    if vals.get('cmd_ident'):
        tgt = db.get(c, 'thing_device', vals['cmd_device']) if vals.get('cmd_device') else None
        prod = D.product(c, tgt) if tgt else (db.get(c, 'thing_product', vals['thing_product']) if vals.get('thing_product') else None)
        if prod and M.find(M.tsl_of(prod), vals['cmd_ident'])[0] not in ('property', 'service'):
            raise HTTPException(400, _tr('{i} 不是目标设备产品的属性或服务', i=vals['cmd_ident']))
    if rid:
        cur = db.get(c, 'eval_rule', rid)
        if not cur:
            raise HTTPException(404, _tr('记录不存在'))
        db.update(c, 'eval_rule', rid, vals)
        for x in db.rows(c, 'eval_cond', rule=rid):
            db.delete(c, 'eval_cond', x['id'])
    else:
        rid = db.insert(c, 'eval_rule', {**vals, 'status': 'draft'})
    for i, x in enumerate(conds, 1):
        db.insert(c, 'eval_cond', {'rule': rid, 'seq': i, **{k: x.get(k) for k in COND_FIELDS if x.get(k) not in (None, '')}})
    alarm.refresh_rule(c, rid)
    return rid
