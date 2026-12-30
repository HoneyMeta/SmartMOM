"""业务配置中心 · 流程与规则的引擎：校验规则（保存 / 动作前拦截、定时巡检）、字段默认值矩阵、SLA 计时与超时升级、预警规则、审批代理。"""
import json
import logging
from datetime import timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..i18n import _tr
from . import formula as FX

log = logging.getLogger('mes.rules')
_cache = {'at': None, 'val': None, 'dm': None}


def _rows(c, entity, **where):
    return db.rows(c, entity, **where)


def _active(c, entity, **where):
    return [r for r in _rows(c, entity, **where) if r.get('status') == 'active']


def invalidate():
    _cache['at'] = None


def _rules(c):
    """启用的校验规则和默认值矩阵（3 秒缓存，改、删规则时清）。用墙上时间：数据时钟在采集停了以后不走，缓存会一直不过期。"""
    now = db.clock_wall()
    if _cache['at'] is None or (now - _cache['at']).total_seconds() > 3:
        _cache['val'] = _active(c, 'validation_rule')
        _cache['dm'] = _active(c, 'default_matrix')
        _cache['at'] = now
    return _cache['val'], _cache['dm']


def _user_brief(user):
    return {k: (user or {}).get(k) for k in ('username', 'name', 'role_list')}


# ───────────────────────── 校验规则 ─────────────────────────
def check_record(c, rule, rec, entity, user=None):
    """一条规则对一条记录：True = 合格。表达式出错算不合格并带原因。"""
    try:
        return FX._bool(FX.evaluate(rule['expression'], rec=rec, entity=entity, c=c, user=_user_brief(user))), None
    except FX.FormulaError as ex:
        return False, str(ex)


def _msg(rule, err=None):
    m = rule.get('message') or _tr('不满足校验规则“{n}”', n=rule.get('name') or rule.get('code'))
    return m + (_tr('（公式出错：{e}）', e=err) if err else '')


def _run(c, vals, entity, op, rec, user) -> list[str]:
    """这一步要判的规则：“阻止”的抛 400；返回“提醒”的说明。"""
    warns = []
    for r in vals:
        if r['entity'] != entity:
            continue
        if r['trigger'] == 'save' and op in ('create', 'update') or (r['trigger'] == 'action' and op == (r.get('action') or '')):
            ok, err = check_record(c, r, rec, entity, user)
            if not ok:
                if r['level'] == 'error':
                    raise HTTPException(400, _msg(r, err))
                warns.append(_msg(r, err))
    return warns


def _tell(c, entity, warns, user, rid=None):
    for w in warns:
        db.insert(c, 'notice', {'title': w[:190], 'content': _tr('校验规则提醒'), 'to_user': (user or {}).get('username'), 'channel': 'inbox', 'level': 'warn',
                                'link': f'/e/{entity}' + (f'?id={rid}' if rid else ''), 'source': _tr('校验规则'), 'read': False, 'time': db.clock.now()}, raw=True)


def check_saved(c, entity, rid, user):
    """单据服务（采购、销售、收付款）自己写入、不经过 crud.GUARDS 的：写完、金额算好以后在同一个事务里判“保存时”的规则。系统自动生成的（没有用户）不判。"""
    if user is None or not sa.inspect(c).has_table('validation_rule'):
        return
    vals, _dm = _rules(c)
    if any(r['entity'] == entity for r in vals):
        _tell(c, entity, _run(c, vals, entity, 'update', db.get(c, entity, rid), user), user, rid)


def guard(entity, op, body, user, row):
    """crud.GUARDS：保存时（create / update）和执行动作前的校验规则；默认值矩阵在新建时补默认值。"""
    if user is None or entity in ('validation_rule', 'formula_def', 'default_matrix', 'rule_run'):
        return None
    if op in ('read', 'delete'):
        return None
    with db.engine.connect() as c:
        if not sa.inspect(c).has_table('validation_rule'):
            return None
        vals, dms = _rules(c)
        if op == 'create':
            apply_defaults(c, entity, body, user, dms)
        warns = _run(c, vals, entity, op, {**(row or {}), **(body or {})}, user)
    if warns:
        with db.engine.begin() as c2:
            _tell(c2, entity, warns, user)
    return None


def patrol(c, rule, user=None, limit=5000) -> dict:
    """定时巡检 / 立即巡检：扫这个实体最近 limit 条记录，统计不合格，超过阈值就通知。"""
    from ..schema import TABLES
    if rule['entity'] not in TABLES:
        raise HTTPException(400, _tr('没有这个实体：{e}', e=rule['entity']))
    t = TABLES[rule['entity']]
    recs = [dict(x) for x in c.execute(sa.select(t).order_by(t.c.id.desc()).limit(limit)).mappings()]
    bad = []
    for r in recs:
        ok, err = check_record(c, rule, r, rule['entity'], user)
        if not ok:
            bad.append({'id': r['id'], 'code': r.get('code') or r.get('name') or ('#%s' % r['id']), **({'error': err} if err else {})})
    now = db.clock.now()
    db.insert(c, 'rule_run', {'rule': rule['code'], 'entity': rule['entity'], 'checked': len(recs), 'failed': len(bad), 'samples': bad[:50], 'time': now,
                              'by': (user or {}).get('username') or 'system'}, raw=True)
    db.update(c, 'validation_rule', rule['id'], {'last_run': now, 'last_checked': len(recs), 'last_failed': len(bad)}, raw=True)
    if len(bad) > int(rule.get('threshold') or 0) and rule.get('notify_role'):
        db.insert(c, 'notice', {'title': _tr('巡检“{n}”：{k} 条不合格', n=rule['name'], k=len(bad))[:190], 'content': _msg(rule), 'to_role': rule['notify_role'],
                                'channel': 'inbox', 'level': 'warn', 'link': f"/e/rule_run?f_rule={rule['code']}", 'source': _tr('校验规则'), 'read': False, 'time': now}, raw=True)
    return {'checked': len(recs), 'failed': len(bad), 'samples': bad[:20]}


def patrol_due(now=None) -> int:
    """后台：触发时机 = 定时巡检 的规则每小时一次。"""
    now = now or db.clock.now()
    n = 0
    with db.engine.begin() as c:
        for r in _active(c, 'validation_rule', trigger='schedule'):
            if r.get('last_run') and (now - r['last_run']).total_seconds() < 3600:
                continue
            try:
                patrol(c, r)
                n += 1
            except Exception:   # noqa: BLE001
                log.exception('patrol %s', r.get('code'))
    return n


# ───────────────────────── 字段默认值矩阵 ─────────────────────────
def lookup_default(dm, rec):
    cells = dm.get('cells') or {}
    if isinstance(cells, str):
        try:
            cells = json.loads(cells)
        except ValueError:
            return None
    rv = '' if not dm.get('row_field') else str(rec.get(dm['row_field']) if rec.get(dm['row_field']) is not None else '')
    cv = '' if not dm.get('col_field') else str(rec.get(dm['col_field']) if rec.get(dm['col_field']) is not None else '')
    keys = [f'{rv}|{cv}', f'{rv}|*', f'*|{cv}', '*|*'] if dm.get('col_field') else [rv, '*']
    for k in keys:
        if k in cells:
            return cells[k], True
    return None, False


def apply_defaults(c, entity, body, user, dms=None):
    dms = dms if dms is not None else _active(c, 'default_matrix')
    for dm in dms:
        if dm['entity'] != entity or body.get(dm['field']) not in (None, ''):
            continue
        v, hit = lookup_default(dm, body)
        if not hit:
            continue
        if isinstance(v, str) and v.startswith('='):
            try:
                v = FX.evaluate(v[1:], rec=body, entity=entity, c=c, user=_user_brief(user))
            except FX.FormulaError as ex:
                log.warning('default matrix %s: %s', dm.get('code'), ex)
                continue
        body[dm['field']] = v


# ───────────────────────── SLA ─────────────────────────
def _esc(rule):
    e = rule.get('escalation') or []
    if isinstance(e, str):
        try:
            e = json.loads(e)
        except ValueError:
            e = []
    return sorted([x for x in e if isinstance(x, dict)], key=lambda x: float(x.get('after_h') or 0))


def esc_text(rule) -> str:
    parts = []
    for x in _esc(rule):
        who = x.get('role') or x.get('user') or ''
        parts.append(_tr('超时 {h} 小时 → {w}', h=x.get('after_h') or 0, w=who))
    return _tr('；').join(parts)


def sla_check(now=None) -> int:
    """后台：超过时限的审批 / 单据按升级路径逐级通知（每级只通知一次），记 SLA 超时记录；处理完的自动标已处理。"""
    from ..schema import TABLES, approval_t
    now = now or db.clock.now()
    n = 0
    with db.engine.begin() as c:
        bt = TABLES['sla_breach']
        for r in _active(c, 'sla_rule'):
            lim = float(r.get('limit_h') or 0)
            items = []
            if r['scope'] == 'approval':
                q = sa.select(approval_t).where(approval_t.c.status == 'pending')
                for a in c.execute(q).mappings():
                    if r.get('flow') and r['flow'] not in (a.get('title') or '') + json.dumps(a.get('fields') or '', ensure_ascii=False):
                        continue
                    items.append(('approval', a['id'], '#%s' % a['id'], a.get('title') or '', a.get('created_at'), a.get('assignee_role')))
                pend = {x[1] for x in items}
                for b in c.execute(sa.select(bt).where((bt.c.rule == r['code']) & (bt.c.entity == 'approval') & (bt.c.resolved.isnot(True)))).mappings():
                    if b['record_id'] not in pend:
                        c.execute(bt.update().where(bt.c.id == b['id']).values(resolved=True, resolved_at=now))
            else:
                if r.get('entity') not in TABLES:
                    continue
                t = TABLES[r['entity']]
                sf, tf = r.get('status_field') or 'status', r.get('time_field') or 'created_at'
                if sf not in t.c or tf not in t.c:
                    continue
                vals = [v.strip() for v in (r.get('status_values') or '').split(',') if v.strip()]
                q = sa.select(t).where(t.c[tf].isnot(None))
                if vals:
                    q = q.where(t.c[sf].in_(vals))
                cur = {}
                for x in c.execute(q.limit(5000)).mappings():
                    cur[x['id']] = x
                    items.append((r['entity'], x['id'], x.get('code') or '#%s' % x['id'], x.get('name') or x.get('title') or '', x[tf], None))
                for b in c.execute(sa.select(bt).where((bt.c.rule == r['code']) & (bt.c.entity == r['entity']) & (bt.c.resolved.isnot(True)))).mappings():
                    if b['record_id'] not in cur:
                        c.execute(bt.update().where(bt.c.id == b['id']).values(resolved=True, resolved_at=now))
            steps = _esc(r) or [{'after_h': 0}]
            for ent, rid, code, title, start, assignee in items:
                if not start:
                    continue
                age = (now - start).total_seconds() / 3600
                over = age - lim
                if over < 0:
                    continue
                lv = max(i for i, s in enumerate(steps) if over >= float(s.get('after_h') or 0)) + 1 if any(over >= float(s.get('after_h') or 0) for s in steps) else 0
                if not lv:
                    continue
                b = c.execute(sa.select(bt).where((bt.c.rule == r['code']) & (bt.c.entity == ent) & (bt.c.record_id == rid) & (bt.c.resolved.isnot(True)))).mappings().first()
                if b and (b['level'] or 0) >= lv:
                    c.execute(bt.update().where(bt.c.id == b['id']).values(overdue_h=round(over, 2)))
                    continue
                st = steps[lv - 1]
                to_role = st.get('role') or (assignee if assignee and not str(assignee).startswith('user:') else None)
                to_user = st.get('user') or (str(assignee)[5:] if assignee and str(assignee).startswith('user:') else None)
                link = '/approvals' if ent == 'approval' else f'/e/{ent}?id={rid}'
                db.insert(c, 'notice', {'title': _tr('超时（{h} 小时）：{t}', h=round(over, 1), t=(title or code))[:190],
                                        'content': _tr('SLA“{n}”：时限 {l} 小时，已升级到第 {v} 级', n=r['name'], l=lim, v=lv), 'to_role': to_role, 'to_user': to_user,
                                        'channel': 'inbox', 'level': 'warn' if lv == 1 else 'error', 'link': link, 'source': 'SLA', 'read': False, 'time': now}, raw=True)
                who = to_role or to_user or ''
                if b:
                    c.execute(bt.update().where(bt.c.id == b['id']).values(level=lv, overdue_h=round(over, 2), notified=((b['notified'] or '') + ',' + who).strip(','), time=now))
                else:
                    db.insert(c, 'sla_breach', {'rule': r['code'], 'entity': ent, 'record_id': rid, 'code': code, 'title': (title or '')[:190], 'level': lv,
                                                'overdue_h': round(over, 2), 'notified': who, 'time': now, 'resolved': False}, raw=True)
                n += 1
    return n


# ───────────────────────── 预警规则 ─────────────────────────
def measure(rule, user=None) -> list:
    """按规则算指标：[(对象, 值)]（不分对象时对象 = ''）。用报表引擎（只读）。"""
    from ..impl import reports
    flt = rule.get('filters') or []
    if isinstance(flt, str):
        try:
            flt = json.loads(flt)
        except ValueError:
            flt = []
    ds = reports.get_ds(rule['dataset'])
    if rule.get('window_h') and ds.time:
        flt = list(flt) + [{'field': ds.time, 'op': 'last_days', 'value': float(rule['window_h']) / 24.0}]
    m = {'agg': rule.get('agg') or 'count'}
    if rule.get('measure'):
        m['field'] = rule['measure']
    cfg = {'filters': flt, 'measures': [m]}
    if rule.get('group_by'):
        keys = {f['key'] for f in ds.fields()}
        g = rule['group_by']
        cfg['group'] = [{'field': g if g in keys or g + '__label' not in keys else g + '__label'}]
    res = reports.run(rule['dataset'], cfg, user or {'username': 'system', 'role_list': ['admin'], 'role': 'admin'}, limit=500)
    out = []
    for r in res.get('rows') or []:
        out.append((str(r[0]) if rule.get('group_by') and len(r) > 1 else '', float(r[-1] or 0)))
    if not rule.get('group_by') and not out:
        out = [('', 0.0)]
    return out


def eval_alert(c, rule, now=None) -> dict:
    now = now or db.clock.now()
    from ..schema import TABLES
    st, et = TABLES['alert_state'], TABLES['alert_event']
    vals = measure(rule)
    fired, closed = 0, 0
    seen = set()
    for obj, v in vals:
        seen.add(obj)
        hit = FX._cmp(v, rule.get('compare') or '>', float(rule['threshold']))
        s = c.execute(sa.select(st).where((st.c.rule == rule['code']) & (st.c.object == obj))).mappings().first()
        streak = ((s['streak'] or 0) + 1) if (s and hit) else (1 if hit else 0)
        if s:
            c.execute(st.update().where(st.c.id == s['id']).values(streak=streak))
        else:
            sid = db.insert(c, 'alert_state', {'rule': rule['code'], 'object': obj, 'streak': streak}, raw=True)
            s = {'id': sid, 'last_fire': None}
        ev = c.execute(sa.select(et).where((et.c.rule == rule['code']) & (et.c.object == obj) & et.c.state.in_(('open', 'escalated', 'acked')))).mappings().first()
        if not hit:
            if ev:
                c.execute(et.update().where(et.c.id == ev['id']).values(state='closed', closed_at=now, value=v))
                closed += 1
            continue
        if streak < int(rule.get('periods') or 1):
            continue
        if ev:
            upd = {'value': v, 'last_at': now, 'hits': (ev['hits'] or 0) + 1}
            esc_n = int(rule.get('escalate_after') or 0)
            if esc_n and ev['state'] == 'open' and (ev['hits'] or 0) + 1 >= esc_n and rule.get('escalate_role'):
                upd['state'] = 'escalated'
                _notify(c, rule, obj, v, now, role=rule['escalate_role'], escalated=True)
            c.execute(et.update().where(et.c.id == ev['id']).values(**upd))
            continue
        last = s.get('last_fire') if isinstance(s, dict) else None
        if last and (now - last).total_seconds() < float(rule.get('silence_h') or 0) * 3600:
            continue
        db.insert(c, 'alert_event', {'rule': rule['code'], 'rule_name': rule['name'], 'object': obj, 'value': v, 'threshold': rule['threshold'], 'level': rule.get('level') or 'warn',
                                     'state': 'open', 'hits': 1, 'first_at': now, 'last_at': now}, raw=True)
        c.execute(st.update().where(st.c.id == s['id']).values(last_fire=now))
        _notify(c, rule, obj, v, now)
        fired += 1
    db.update(c, 'alert_rule', rule['id'], {'last_eval': now, 'last_value': vals[0][1] if vals else None}, raw=True)
    return {'values': [{'object': o, 'value': v} for o, v in vals[:50]], 'fired': fired, 'closed': closed}


def _notify(c, rule, obj, v, now, role=None, escalated=False):
    from ..impl.reports import get_ds
    title = _tr('预警：{n}{o} = {v}（阈值 {c} {t}）', n=rule['name'], o=(' · ' + obj) if obj else '', v=round(v, 4), c=rule.get('compare') or '>', t=rule['threshold'])
    if escalated:
        title = _tr('【已升级】') + title
    lv = {'info': 'info', 'warn': 'warn', 'critical': 'error'}.get(rule.get('level') or 'warn', 'warn')
    try:
        link = '/e/' + get_ds(rule['dataset']).entity
    except Exception:   # noqa: BLE001
        link = '/e/alert_event'
    db.insert(c, 'notice', {'title': title[:190], 'content': rule.get('code') or '', 'to_role': role or rule.get('notify_role') or None,
                            'to_user': None if role else (rule.get('notify_user') or None), 'channel': 'inbox', 'level': lv, 'link': link,
                            'source': _tr('预警规则'), 'read': False, 'time': now}, raw=True)
    if (rule.get('channel') or 'inbox') != 'inbox':
        try:
            from ..sysadmin import channels
            channels.send(c, rule['channel'], title, rule.get('code') or '')        # 只推外部通道（站内通知上面已写）
        except Exception:   # noqa: BLE001
            log.exception('alert channel')


def alerts_due(now=None) -> int:
    now = now or db.clock.now()
    n = 0
    with db.engine.begin() as c:
        for r in _active(c, 'alert_rule'):
            if r.get('last_eval') and (now - r['last_eval']).total_seconds() < int(r.get('interval_min') or 15) * 60:
                continue
            try:
                with c.begin_nested():
                    eval_alert(c, r, now)
                n += 1
            except Exception:   # noqa: BLE001
                log.exception('alert rule %s', r.get('code'))
    return n


# ───────────────────────── 审批代理 ─────────────────────────
def acting_for(user) -> tuple:
    """当前用户此刻在代谁审批：(角色集合, 账号集合)。"""
    if not user or not user.get('username'):
        return set(), set()
    try:
        from ..schema import TABLES
        now = db.clock.now()
        t, ut = TABLES['delegation'], TABLES['sys_user']
        with db.engine.connect() as c:
            me = c.execute(sa.select(ut.c.id).where(ut.c.username == user['username'])).scalar()
            if not me:
                return set(), set()
            ds = c.execute(sa.select(t).where((t.c.delegate == me) & (t.c.status == 'active') & (t.c.start <= now) & (t.c.end >= now))).mappings().all()
            roles, users = set(), set()
            for d in ds:
                u = c.execute(sa.select(ut).where(ut.c.id == d['delegator'])).mappings().first()
                if not u:
                    continue
                users.add(u['username'])
                from ..auth import split_roles
                rl = split_roles(u.get('roles'))          # 逗号、全角逗号、顿号都算分隔（和登录时一样）
                roles |= set(rl) - {'admin', 'manager'}
            return roles, users
    except Exception:   # noqa: BLE001
        log.exception('delegation lookup')
        return set(), set()


def end_expired(now=None) -> int:
    from ..schema import TABLES
    now = now or db.clock.now()
    t = TABLES['delegation']
    with db.engine.begin() as c:
        return c.execute(t.update().where((t.c.status == 'active') & (t.c.end < now)).values(status='ended')).rowcount or 0
