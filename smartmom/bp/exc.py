"""异常维护：异常类型（各节点通知配置）→ 异常信息 → 异常触发（安灯：带异常类型 / 异常信息 / 层级）→ 签到（响应）→ 预解除 → 解除 / 退回；
消息通知单（任意业务事件发通知：站内消息给角色 / 账号 / 联系组成员 + 外部通道企业微信 / 钉钉 / 飞书 / 公众号 / Webhook，结果写回单据）；
手表（佩戴人 + 推送通道，测试推送）；暂停记录（损耗工时）确认。外部通道复用 系统 › 消息通道（smartmom/sysadmin/channels.py）。
"""
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..i18n import _tr
from ..schema import TABLES
from ..schema_bp import STAGE
from .common import after, now, on_save, who

STAGE_OF = {'respond': 'sign', 'pre_close': 'pre_close', 'close': 'close'}


def _usernames_of_group(c, group_id) -> list:
    out = []
    for m in db.rows(c, 'contact_member', group=group_id):
        emp = db.get(c, 'employee', m['employee']) if m.get('employee') else None
        if not emp:
            continue
        u = emp.get('login_user') or (db.get(c, 'sys_user', employee=emp['id']) or {}).get('username')
        if u and u not in out:
            out.append(u)
    return out


def deliver(c, ch, title, content='', to=None) -> tuple:
    """外部通道同步发一条，结果记进消息发送记录（用同一个事务写记录：SQLite 下另开事务会和当前写事务互相等）。返回 (成功, 说明)。"""
    import json as _json
    from ..sysadmin import channels as C
    cfg = ch.get('config') or {}
    if isinstance(cfg, str):
        try:
            cfg = _json.loads(cfg)
        except ValueError:
            cfg = {}
    t = ch.get('ctype') or 'inbox'
    try:
        if t in ('webhook', 'wecom', 'dingtalk', 'feishu'):
            if not cfg.get('url'):
                raise RuntimeError(_tr('没有配置地址（url）'))
            C._post(cfg['url'], C._payload(t, title, content))
        elif t == 'wechat_mp':
            C._wechat_mp(cfg, to, title, content)
        elif t == 'email':
            C._email(cfg, to or cfg.get('to') or [], title, content)
        elif t == 'sms':
            if not cfg.get('url'):
                raise RuntimeError(_tr('没有配置地址（url）'))
            C._post(cfg['url'], {'to': to or cfg.get('to') or [], 'text': f'{title} {content}'[:300], 'template': cfg.get('template')})
        good, msg = True, _tr('已发送')
    except Exception as ex:   # noqa: BLE001
        good, msg = False, str(ex)[:300]
    db.insert(c, 'msg_log', {'channel': ch.get('code'), 'ctype': t, 'to': str(to or cfg.get('to') or '')[:190], 'title': (title or '')[:190],
                             'result': 'ok' if good else 'fail', 'error': '' if good else msg[:190], 'time': now()}, raw=True)
    return good, msg


def dispatch(c, title, content='', channel=None, group=None, roles='', users='', link=None) -> dict:
    """发一条通知：站内消息（角色 / 账号 / 联系组成员）+ 外部通道（同步发，结果算进返回值）。返回 {inbox, ok, fail, lines}。"""
    lines, inbox, ok, fail = [], 0, 0, 0
    rs = [x.strip() for x in str(roles or '').replace(chr(0xff0c), ',').split(',') if x.strip()]
    us = [x.strip() for x in str(users or '').replace(chr(0xff0c), ',').split(',') if x.strip()]
    if group:
        us += [u for u in _usernames_of_group(c, group) if u not in us]
    for r in rs:
        db.insert(c, 'notice', {'title': title[:190], 'content': content or '', 'to_role': r, 'channel': 'inbox', 'level': 'warn', 'link': link, 'source': _tr('消息通知单'),
                                'read': False, 'time': now()}, raw=True)
        inbox += 1
    for u in us:
        db.insert(c, 'notice', {'title': title[:190], 'content': content or '', 'to_user': u, 'channel': 'inbox', 'level': 'warn', 'link': link, 'source': _tr('消息通知单'),
                                'read': False, 'time': now()}, raw=True)
        inbox += 1
    if inbox:
        lines.append(_tr('站内消息 {n} 条', n=inbox))
    ch = db.get(c, 'msg_channel', channel) if channel else None
    if ch and ch.get('ctype') != 'inbox':
        if ch.get('status') != 'active':
            fail += 1
            lines.append(_tr('通道 {c} 已停用', c=ch['code']))
        else:
            good, msg = deliver(c, ch, title, content or '')
            ok, fail = ok + (1 if good else 0), fail + (0 if good else 1)
            lines.append(_tr('{c}：{m}', c=ch['code'], m=msg if not good else _tr('已发送')))
    return {'inbox': inbox, 'ok': ok, 'fail': fail, 'lines': lines}


# ───────────────────────── 消息通知单 ─────────────────────────
def notice_text(c, r) -> tuple:
    title = r.get('title') or ''
    bits = []
    for f, ent in (('work_order', 'work_order'), ('line', 'line'), ('equipment', 'equipment'), ('material', 'material'), ('process', 'process')):
        if r.get(f):
            x = db.get(c, ent, r[f]) or {}
            bits.append(f"{x.get('code') or ''} {x.get('name') or ''}".strip())
    if r.get('station'):
        bits.append(r['station'])
    if r.get('ref_code'):
        bits.append(_tr('来源单据 {c}', c=r['ref_code']))
    content = (r.get('content') or '') + ('\n' + ' · '.join(b for b in bits if b) if bits else '')
    return f"[L{r.get('level') or 1}] {title}", content.strip()


@action('bp_notice_doc', 'send')
def _send(c, r, body, user):
    if not (r.get('roles') or r.get('users') or r.get('group') or r.get('channel')):
        raise HTTPException(400, _tr('请至少选一个接收方：接收角色 / 接收账号 / 联系组 / 消息通道'))
    title, content = notice_text(c, r)
    res = dispatch(c, title, content, r.get('channel'), r.get('group'), r.get('roles'), r.get('users'), link=f"/e/bp_notice_doc?id={r['id']}")
    st = 'sent' if not res['fail'] else ('partial' if res['ok'] or res['inbox'] else 'failed')
    db.update(c, 'bp_notice_doc', r['id'], {'status': st, 'sent_n': (r.get('sent_n') or 0) + res['inbox'] + res['ok'], 'sent_by': who(user), 'sent_at': now(),
                                            'result': '\n'.join(res['lines'])[:2000]}, raw=True)
    return {'msg': _tr('；').join(res['lines']) or _tr('已发送'), 'status': st}


def raise_notice(c, info, title, content='', ref_type=None, ref_code=None, user=None, **refs) -> int:
    """业务事件按异常信息自动开一张消息通知单并发送（接收方取异常类型“触发”节点的通知配置）。"""
    et = db.get(c, 'bp_exc_type', info['etype']) if info.get('etype') else None
    cfg = next((x for x in db.rows(c, 'bp_exc_notify', etype=et['id'], order=TABLES['bp_exc_notify'].c.seq) if x['stage'] == 'trigger'), None) if et else None
    data = {'exc_info': info['id'], 'level': info.get('level') or 1, 'title': title[:190], 'content': content, 'ref_type': ref_type, 'ref_code': ref_code,
            'channel': (cfg or {}).get('channel'), 'group': (cfg or {}).get('group'), 'roles': (cfg or {}).get('roles') or ('qc' if info.get('source') == 'quality' else 'leader'),
            'status': 'draft', **{k: v for k, v in refs.items() if v}}
    rid = db.insert(c, 'bp_notice_doc', data, raw=True)
    _send(c, db.get(c, 'bp_notice_doc', rid), {}, user)
    return rid


@on_save('ncr')
def _ncr_saved(c, rid, user, op):
    if op != 'create':
        return
    info = next((x for x in db.rows(c, 'bp_exc_info', auto_on='ncr', enabled=True)), None)
    if not info:
        return
    n = db.get(c, 'ncr', rid)
    raise_notice(c, info, _tr('不合格品 {c}', c=n['code']), n.get('sn') or n.get('lot') or '', 'ncr', n['code'], user, work_order=n.get('work_order'),
                 material=n.get('material'), station=n.get('station'))


# ───────────────────────── 安灯：异常类型 / 信息、预解除、退回、各节点通知 ─────────────────────────
@on_save('andon')
def _andon_saved(c, rid, user, op):
    a = db.get(c, 'andon', rid)
    upd = {}
    info = db.get(c, 'bp_exc_info', a['bp_einfo']) if a.get('bp_einfo') else None
    if info and not a.get('bp_etype'):
        upd['bp_etype'] = info['etype']
    et = db.get(c, 'bp_exc_type', upd.get('bp_etype') or a.get('bp_etype')) if (upd.get('bp_etype') or a.get('bp_etype')) else None
    if et and op == 'create':
        upd['atype'] = et['category'] or a['atype']
        upd['bp_level'] = (info or {}).get('level') or 1
        if not a.get('description') and info:
            upd['description'] = info['name']
    if upd:
        db.update(c, 'andon', rid, upd, raw=True)
    if op == 'create' and et:
        notify_stage(c, db.get(c, 'andon', rid), 'trigger')
        if info and info.get('auto_on') == 'andon':
            raise_notice(c, info, _tr('异常 {c}：{d}', c=a['code'], d=a.get('description') or info['name']), '', 'andon', a['code'], user,
                         equipment=a.get('equipment'), station=a.get('station'))


def notify_stage(c, a, stage) -> int:
    """按安灯的异常类型在某个节点（触发 / 签到 / 预解除 / 解除…）的通知配置发通知，记进安灯通知记录。"""
    if not a.get('bp_etype'):
        return 0
    n = 0
    for cfg in db.rows(c, 'bp_exc_notify', etype=a['bp_etype'], order=TABLES['bp_exc_notify'].c.seq):
        if cfg['stage'] != stage:
            continue
        title = _tr('【{s}】{c} {d}', s=_tr(STAGE[stage]), c=a['code'], d=a.get('description') or '')
        res = dispatch(c, title, a.get('close_note') or '', cfg.get('channel'), cfg.get('group'), cfg.get('roles'), '', link='/andon')
        db.insert(c, 'andon_notify', {'andon': a['id'], 'channel': (db.get(c, 'msg_channel', cfg['channel']) or {}).get('code') if cfg.get('channel') else 'inbox',
                                      'to': (cfg.get('roles') or '')[:190], 'title': title[:190], 'content': '\n'.join(res['lines']),
                                      'status': 'failed' if res['fail'] and not res['ok'] else 'sent', 'time': now()}, raw=True)
        n += 1
    return n


@action('andon', 'pre_close')
def _pre_close(c, a, body, user):
    if a['status'] not in ('open', 'responding'):
        raise HTTPException(409, _tr('当前状态不能预解除'))
    db.update(c, 'andon', a['id'], {'status': 'pre_closed', 'pre_closed_at': now(), 'responder': a.get('responder') or who(user),
                                     'close_note': body.get('note') or a.get('close_note')}, raw=True)
    notify_stage(c, db.get(c, 'andon', a['id']), 'pre_close')
    return {'msg': _tr('已预解除，等发起人确认解除')}


@action('andon', 'reopen')
def _reopen(c, a, body, user):
    if a['status'] != 'pre_closed':
        raise HTTPException(409, _tr('只有预解除的安灯可以退回'))
    db.update(c, 'andon', a['id'], {'status': 'responding', 'close_note': _tr('退回：{n}', n=body.get('note') or '')[:190]}, raw=True)
    return {'msg': _tr('已退回处理人')}


@after('andon', 'respond', 'close')
def _andon_after(c, row, body, user, res):
    a = db.get(c, 'andon', row['id'])
    act = 'close' if a['status'] == 'closed' else 'respond'
    notify_stage(c, a, STAGE_OF[act])
    et = db.get(c, 'bp_exc_type', a['bp_etype']) if a.get('bp_etype') else None
    if act == 'close' and et and et.get('auto_fai') and a.get('equipment'):
        ws = db.get(c, 'workstation', equipment=a['equipment'])
        ot = TABLES['wo_op']
        op = c.execute(ot.select().where((ot.c.status == 'running') & (ot.c.station_group == ((ws or {}).get('group') or (ws or {}).get('code') or '-'))).limit(1)).mappings().first()
        if op and not db.rows(c, 'first_article', work_order=op['work_order'], status='pending', limit=1):
            db.insert(c, 'first_article', {'work_order': op['work_order'], 'wo_op': op['id'], 'process': op['process'], 'equipment': a['equipment'], 'trigger': 'repair',
                                           'status': 'pending', 'requested_by': who(user), 'requested_at': now(), 'remark': _tr('异常 {c} 解除后首检', c=a['code'])}, raw=True)


@on_save('andon')
def _andon_repair(c, rid, user, op):
    """异常类型勾了“自动建维修单”：设备类安灯触发时开一张维修单。"""
    if op != 'create':
        return
    a = db.get(c, 'andon', rid)
    et = db.get(c, 'bp_exc_type', a['bp_etype']) if a.get('bp_etype') else None
    if et and et.get('auto_repair') and a.get('equipment') and not db.rows(c, 'repair_order', equipment=a['equipment'], status='reported', limit=1):
        db.insert(c, 'repair_order', {'equipment': a['equipment'], 'status': 'reported', 'fault': (a.get('description') or et['name'])[:190],
                                      'reported_by': a.get('raised_by') or who(user), 'reported_at': now()})


# ───────────────────────── 手表 / 暂停记录 ─────────────────────────
@action('bp_watch', 'test')
def _watch_test(c, r, body, user):
    if not r.get('channel'):
        raise HTTPException(400, _tr('请先选推送通道'))
    ch = db.get(c, 'msg_channel', r['channel'])
    good, msg = deliver(c, ch, _tr('手表测试推送'), _tr('IMEI {i} · {n}', i=r['imei'], n=r['name']))
    db.update(c, 'bp_watch', r['id'], {'status': 'online' if good else r.get('status') or 'offline', 'last_online': now() if good else r.get('last_online')}, raw=True)
    if not good:
        raise HTTPException(502, _tr('推送失败：{m}', m=msg))
    return {'msg': _tr('已推送')}


@action('op_pause', 'confirm')
def _pause_confirm(c, r, body, user):
    if r.get('confirmed'):
        return {'msg': _tr('已确认过')}
    db.update(c, 'op_pause', r['id'], {'confirmed': True, 'confirmed_by': who(user), 'confirmed_at': now()}, raw=True)
    return {'msg': _tr('已确认')}
