"""安灯通知：联系组（成员）、告警人员（渠道偏好、送达率）、路由策略（同一安灯按顺序、间隔走哪些渠道，没响应就升级）、通知模板。

路由引擎（后台每 15 秒）：未关闭的安灯 → 按优先级找第一条匹配的策略（安灯类型 + 工位范围）→ 第 1 步立刻发；每步按"等待 min"间隔发"次数"次，
发完还没人响应进入下一步；响应后（状态不再是"待响应"）停止升级。
渠道：inbox 站内信直接写通知；sms / voice / wechat / dingtalk 发业务事件 andon.notify（Webhook / 对接器转短信网关、语音、企业微信、钉钉），
没有接收方时记为"待投递"。

接口：
  GET  /api/mes/andon/route/preview?atype=&station=     这个安灯会走哪条策略、每一步什么时候发给谁
  GET  /api/mes/andon/route/suggest?atype=               按安灯类型推荐联系组
  GET  /api/mes/andon/{id}/notify                        某个安灯的通知记录
  POST /api/mes/andon/route/run                          立刻跑一遍路由（测试 / 手动）
"""
from ..i18n import _tr
from datetime import timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Depends

from .. import db, perms
from ..crud import attach_labels, out
from ..schema import TABLES
from .common import FW_COMMA, deleted, emit, now, saved, tick

router = APIRouter()
ATYPE = {'equipment': '设备', 'quality': '质量', 'material': '物料', 'safety': '安全', 'other': '其他'}
CH_LABEL = {'inbox': '站内信', 'sms': '短信', 'voice': '语音', 'wechat': '企业微信', 'dingtalk': '钉钉'}
CAT_FOR = {'equipment': ('equipment',), 'material': ('equipment',), 'quality': ('quality',), 'safety': ('manage', 'other'), 'other': ('manage', 'other')}


def _split(s):
    return [x.strip() for x in str(s or '').replace(FW_COMMA, ',').split(',') if x.strip()]


def refresh_group(c, gid):
    g = db.get(c, 'contact_group', gid)
    if not g:
        return
    ms = db.rows(c, 'contact_member', order=TABLES['contact_member'].c.seq, group=gid)
    names = [(db.get(c, 'employee', m['employee']) or {}).get('name') or '' for m in ms]
    db.update(c, 'contact_group', gid, {'members_n': len(ms), 'members_txt': _tr('、').join(n for n in names if n)[:190]}, raw=True)


@saved('contact_group')
def _group_saved(c, rid, user, op):
    refresh_group(c, rid)


@saved('contact_member')
def _member_saved(c, rid, user, op):
    m = db.get(c, 'contact_member', rid)
    if m:
        if not m['phone']:
            ap = db.get(c, 'alert_person', employee=m['employee'])
            e = db.get(c, 'employee', m['employee'])
            ph = (ap or {}).get('phone') or (e or {}).get('phone')
            if ph:
                db.update(c, 'contact_member', rid, {'phone': ph}, raw=True)
        refresh_group(c, m['group'])


@deleted('contact_member')
def _member_deleted(c, row):
    refresh_group(c, row['group'])


@deleted('andon_route_step')
def _step_deleted(c, row):
    refresh_route(c, row['route'])


def refresh_route(c, route_id):
    r = db.get(c, 'andon_route', route_id)
    if not r:
        return
    steps = db.rows(c, 'andon_route_step', order=TABLES['andon_route_step'].c.seq, route=r['id'])
    txt = ' -> '.join(f"{i}. " + '+'.join(_tr(CH_LABEL.get(ch, ch)) for ch in _split(s['channels'])) + f" {s['wait_min'] or 0}min x{s['repeat'] or 1}"
                      for i, s in enumerate(steps, 1))
    db.update(c, 'andon_route', r['id'], {'steps_txt': txt[:190]}, raw=True)


@saved('andon_route')
def _route_saved(c, rid, user, op):
    refresh_route(c, rid)


@saved('andon_route_step')
def _step_saved(c, rid, user, op):
    st = db.get(c, 'andon_route_step', rid)
    if st:
        refresh_route(c, st['route'])


def match_route(c, andon):
    station = (andon.get('station') or '').upper()
    if not station and andon.get('equipment'):
        station = ((db.get(c, 'equipment', andon['equipment']) or {}).get('code') or '').upper()
    for r in db.rows(c, 'andon_route', order=(TABLES['andon_route'].c.priority, TABLES['andon_route'].c.id), enabled=True):
        types = _split(r['atypes'])
        if types and andon['atype'] not in types:
            continue
        sts = [x.upper() for x in _split(r['stations'])]
        if sts and not any(station.startswith(x) for x in sts):
            continue
        return r
    return None


def schedule_of(steps):
    """[(步骤序号, 第几次, 距发起的分钟, 步骤)]"""
    out_, t = [], 0
    for i, s in enumerate(steps, 1):
        w, n = max(0, s['wait_min'] or 0), max(1, s['repeat'] or 1)
        for k in range(n):
            out_.append((i, k + 1, t, s))
            t += w if w else 1
    return out_


def recipients(c, step, andon):
    """步骤的接收人：联系组成员 + 接收角色的账号 + 启用的告警人员（按接收安灯类型）。返回 [(用户名|None, 员工 id|None, 电话, 名字, 角色)]。"""
    res = []
    seen = set()
    if step['group']:
        for m in db.rows(c, 'contact_member', order=TABLES['contact_member'].c.seq, group=step['group']):
            e = db.get(c, 'employee', m['employee'])
            u = db.get(c, 'sys_user', employee=m['employee'])
            key = ('e', m['employee'])
            if key not in seen:
                seen.add(key)
                res.append((u['username'] if u else None, m['employee'], m['phone'] or (e or {}).get('phone'), (e or {}).get('name'), None))
    for role in _split(step['roles']):
        if ('r', role) not in seen:
            seen.add(('r', role))
            res.append((None, None, None, role, role))
    return res


def render(c, andon, minutes):
    from ..sysadmin.channels import fill
    eq = db.get(c, 'equipment', andon['equipment']) if andon['equipment'] else None
    vals = {'code': andon['code'], 'atype': _tr(ATYPE.get(andon['atype'], andon['atype'])), 'station': andon['station'] or (eq or {}).get('code') or '',
            'equipment': (eq or {}).get('name') or '', 'description': andon['description'] or '', 'raised_by': andon['raised_by'] or '', 'minutes': int(minutes)}
    tpl = None
    for t in db.rows(c, 'andon_tpl', enabled=True):
        types = _split(t['atypes'])
        if not types or andon['atype'] in types:
            tpl = t
            break
    try:
        title = fill(tpl['title_tpl'] if tpl and tpl['title_tpl'] else _tr('【{atype}】{station} {description}'), vals)
        body = fill(tpl['body_tpl'] if tpl and tpl['body_tpl'] else _tr('安灯 {code}，{raised_by} 发起，已 {minutes} 分钟未响应'), vals)
    except (KeyError, ValueError, IndexError):
        title, body = f"[{vals['atype']}] {vals['station']} {vals['description']}", vals['code']
    return title[:190], body


def send_step(c, andon, route, idx, attempt, step, minutes):
    title, body = render(c, andon, minutes)
    if minutes:
        title = _tr('[升级 {i}] ', i=idx) + title
    n = 0
    for uname, emp, phone, name, role in recipients(c, step, andon):
        ap = db.get(c, 'alert_person', employee=emp) if emp else None
        types = _split((ap or {}).get('atypes'))
        if ap and ap.get('enabled') is not False and types and andon['atype'] not in types:
            continue             # 告警人员的“接收安灯类型”不含这类安灯：不发给他
        own = [x for x in _split((ap or {}).get('channels')) if x != 'inbox']   # 告警人员列了外部渠道：外部渠道只走他列的
        for ch in _split(step['channels']) or ['inbox']:
            status = 'sent'
            if ch != 'inbox' and own and ch not in own:
                continue
            if ch == 'inbox':
                c.execute(TABLES['notice'].insert().values(title=title, content=body, to_role=role, to_user=uname, channel='inbox', level='urgent' if idx > 1 else 'warn',
                                                           link=f"/e/andon?id={andon['id']}", source=_tr('安灯路由'), read=False, time=now(), created_at=now(), updated_at=now()))
            else:
                if ap and not ap['enabled']:
                    continue
                eid = emit(c, 'andon.notify', 'andon', andon['code'], {'channel': ch, 'to': name, 'phone': phone or (ap or {}).get('phone'), 'role': role,
                                                                       'title': title, 'content': body, 'step': idx, 'attempt': attempt},
                           key=f"andon.notify:{andon['id']}:{idx}:{attempt}:{ch}:{emp or role}")
                status = 'sent' if eid else 'queued'
            db.insert(c, 'andon_notify', {'andon': andon['id'], 'route': route['id'], 'step': idx * 100 + attempt, 'channel': ch, 'to': name or role or '', 'title': title,
                                          'content': body, 'status': status, 'time': now()}, raw=True)
            n += 1
    return n


def run_routes(c, t=None) -> int:
    t = t or now()
    at, nt = TABLES['andon'], TABLES['andon_notify']
    sent = 0
    for a in db.rows(c, 'andon', at.c.status != 'closed', at.c.raised_at >= t - timedelta(hours=24)):
        route = match_route(c, a)
        if not route:
            continue
        done = {(r['step']) for r in db.rows(c, 'andon_notify', nt.c.andon == a['id'], nt.c.route == route['id'])}
        if a['status'] != 'open' and route['stop_on_ack']:
            c.execute(nt.update().where((nt.c.andon == a['id']) & nt.c.status.in_(('sent', 'queued'))).values(status='acked'))
            continue
        steps = db.rows(c, 'andon_route_step', order=TABLES['andon_route_step'].c.seq, route=route['id'])
        el = (t - (a['raised_at'] or t)).total_seconds() / 60
        for idx, attempt, off, s in schedule_of(steps):
            key = idx * 100 + attempt
            if off <= el and key not in done:
                sent += send_step(c, a, route, idx, attempt, s, el)
    # 告警人员送达率
    if sent:
        for ap in db.rows(c, 'alert_person'):
            e = db.get(c, 'employee', ap['employee'])
            if not e:
                continue
            rows = db.rows(c, 'andon_notify', to=e['name'])
            if rows:
                ok = sum(1 for r in rows if r['status'] in ('sent', 'acked'))
                db.update(c, 'alert_person', ap['id'], {'delivery_rate': round(ok / len(rows) * 100, 1)}, raw=True)
    return sent


@tick(15, 'andon_route')
def _tick():
    with db.engine.begin() as c:
        run_routes(c)


@router.post('/api/mes/andon/route/run')
def run_api(user=Depends(perms.require('andonx.andon_route.update'))):
    with db.engine.begin() as c:
        return {'sent': run_routes(c)}


@router.get('/api/mes/andon/route/preview')
def preview(atype: str = 'equipment', station: str = '', user=Depends(perms.require('andonx.andon_route.read'))):
    with db.engine.connect() as c:
        r = match_route(c, {'atype': atype, 'station': station, 'equipment': None})
        if not r:
            return {'route': None, 'steps': []}
        steps = db.rows(c, 'andon_route_step', order=TABLES['andon_route_step'].c.seq, route=r['id'])
        plan = []
        for idx, attempt, off, s in schedule_of(steps):
            who_ = [x[3] for x in recipients(c, s, {'atype': atype})]
            plan.append({'step': idx, 'attempt': attempt, 'at_min': off, 'channels': [_tr(CH_LABEL.get(ch, ch)) for ch in _split(s['channels'])], 'to': who_})
    return {'route': {'id': r['id'], 'name': r['name']}, 'steps': plan}


@router.get('/api/mes/andon/route/suggest')
def suggest(atype: str = 'equipment', user=Depends(perms.require('andonx.contact_group.read'))):
    with db.engine.connect() as c:
        gs = db.rows(c, 'contact_group')
    cats = CAT_FOR.get(atype, ('other',))
    best = [g for g in gs if g['category'] in cats] + [g for g in gs if g['category'] not in cats]
    return {'items': [{'id': g['id'], 'name': g['name'], 'category': g['category'], 'members': g['members_txt'], 'match': g['category'] in cats} for g in best]}


@router.get('/api/mes/andon/{aid}/notify')
def andon_notify(aid: int, user=Depends(perms.require('andonx.andon_notify.read'))):
    with db.engine.connect() as c:
        rows = db.rows(c, 'andon_notify', order=TABLES['andon_notify'].c.id, andon=aid)
        attach_labels(c, 'andon_notify', rows)
    return {'items': out(rows)}
