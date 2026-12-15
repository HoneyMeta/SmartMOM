"""运维：数据留存（到期删除 / 归档）、文件列表与附件回收站、系统健康检查（定时巡检、问题派给责任人）、定时任务一览、维护窗口提前通知、日程提醒。"""
import json
import logging
import os
import re
import shutil
from datetime import timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..i18n import _tr

log = logging.getLogger('mes.sysadmin')
PROTECTED = {'sys_user', 'setting', 'audit_log', 'schema_migration', 'company_info', 'retention_policy'}


# ───────────────────────── 数据留存 ─────────────────────────
def _expired(c, pol, limit=2000):
    from ..schema import BY_NAME, TABLES
    from ..rules import formula as FX
    ent = pol['entity']
    if ent not in TABLES or ent in PROTECTED:
        raise HTTPException(400, _tr('这个对象不能设留存策略：{e}', e=ent))
    t = TABLES[ent]
    df = pol.get('date_field') or 'created_at'
    if df not in t.c:
        raise HTTPException(400, _tr('{e} 没有字段 {f}', e=ent, f=df))
    cut = db.clock.now() - timedelta(days=int(pol['keep_days'] or 0))
    rows = [dict(r) for r in c.execute(sa.select(t).where(t.c[df].isnot(None) & (t.c[df] < cut)).order_by(t.c.id).limit(limit)).mappings()]
    if pol.get('condition'):
        rows = [r for r in rows if FX._bool(FX.evaluate(pol['condition'], rec=r, entity=ent, c=c))]
    # 被别的单据引用的不处理（和通用删除一样）
    refs = [(o.name, f.name) for o in BY_NAME.values() for f in o.fields if f.t == 'ref' and f.ref == ent and o.name in TABLES]
    out = []
    for r in rows:
        if any(c.execute(sa.select(sa.func.count()).select_from(TABLES[o]).where(TABLES[o].c[fn] == r['id'])).scalar() for o, fn in refs):
            continue
        out.append(r)
    return out


def retention_run(c, pol, dry=False) -> dict:
    rows = _expired(c, pol)
    if dry:
        return {'count': len(rows), 'sample': [r.get('code') or r['id'] for r in rows[:10]]}
    ent = pol['entity']
    if pol.get('action') == 'archive' and rows:
        d = os.path.join(db.DATA, 'archive', ent)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, db.clock.now().strftime('%Y%m%d-%H%M%S') + '.jsonl'), 'a', encoding='utf-8') as f:
            for r in rows:
                f.write(json.dumps({k: db.jsonable(v) for k, v in r.items()}, ensure_ascii=False) + '\n')
    for r in rows:
        db.delete(c, ent, r['id'])
    db.update(c, 'retention_policy', pol['id'], {'last_run': db.clock.now(), 'last_count': len(rows)}, raw=True)
    return {'count': len(rows)}


def retention_due() -> int:
    n = 0
    with db.engine.begin() as c:
        for p in db.rows(c, 'retention_policy'):
            if p.get('status') != 'active' or (p.get('last_run') and (db.clock.now() - p['last_run']).total_seconds() < 86400):
                continue
            try:
                with c.begin_nested():
                    n += retention_run(c, p)['count']
            except Exception:   # noqa: BLE001
                log.exception('retention %s', p.get('entity'))
    return n


# ───────────────────────── 文件与回收站 ─────────────────────────
def files_dir():
    d = os.path.join(db.DATA, 'cf_files')
    os.makedirs(d, exist_ok=True)
    return d


def trash_dir():
    d = os.path.join(files_dir(), '.trash')
    os.makedirs(d, exist_ok=True)
    return d


TOKEN = re.compile(r'^[0-9a-f]{24}$')


def _meta(p):
    try:
        with open(p + '.json', encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def list_files(trash=False, q='') -> list:
    d = trash_dir() if trash else files_dir()
    out = []
    for name in os.listdir(d):
        if not TOKEN.match(name):
            continue
        p = os.path.join(d, name)
        m = _meta(p)
        if q and q.lower() not in (m.get('name') or '').lower():
            continue
        out.append({'token': name, 'name': m.get('name') or name, 'size': os.path.getsize(p), 'by': m.get('by'), 'at': m.get('at'), 'deleted_at': m.get('deleted_at'),
                    'deleted_by': m.get('deleted_by'), 'ext': os.path.splitext(m.get('name') or '')[1].lower()})
    out.sort(key=lambda x: x.get('deleted_at') or x.get('at') or '', reverse=True)
    return out


def file_refs(c, token) -> list:
    """哪些记录引用了这个文件（文件型字段 / 自定义字段里存着它的令牌）。"""
    from ..schema import BY_NAME, TABLES
    out = []
    for e in BY_NAME.values():
        t = TABLES.get(e.name)
        if t is None:
            continue
        cols = [t.c[f.name] for f in e.fields if f.t in ('file', 'json') and f.name in t.c] + ([t.c.ext] if 'ext' in t.c else [])
        for col in cols:
            try:
                ids = [r.id for r in c.execute(sa.select(t.c.id).where(sa.cast(col, sa.Text).like(f'%{token}%')).limit(20))]
            except Exception:   # noqa: BLE001
                continue
            out += [{'entity': e.name, 'label': _tr(e.label), 'id': i} for i in ids]
    return out


def move_file(token, to_trash: bool, user=None):
    if not TOKEN.match(token or ''):
        raise HTTPException(404, _tr('文件不存在'))
    src_d, dst_d = (files_dir(), trash_dir()) if to_trash else (trash_dir(), files_dir())
    p = os.path.join(src_d, token)
    if not os.path.isfile(p):
        raise HTTPException(404, _tr('文件不存在'))
    m = _meta(p)
    if to_trash:
        m.update({'deleted_at': db.jsonable(db.clock_wall()), 'deleted_by': (user or {}).get('username')})
    else:
        m.pop('deleted_at', None)
        m.pop('deleted_by', None)
    shutil.move(p, os.path.join(dst_d, token))
    if os.path.exists(p + '.json'):
        os.remove(p + '.json')
    with open(os.path.join(dst_d, token + '.json'), 'w', encoding='utf-8') as f:
        json.dump(m, f, ensure_ascii=False)
    return m


def purge_trash(days=None) -> int:
    with db.engine.connect() as c:
        days = int(days if days is not None else (db.setting(c, 'trash_keep_days') or 30))
    cut = db.clock_wall() - timedelta(days=days)
    n = 0
    for f in list_files(trash=True):
        at = db.parse_dt(f.get('deleted_at'))
        if at is None or at <= cut:
            p = os.path.join(trash_dir(), f['token'])
            for x in (p, p + '.json'):
                if os.path.exists(x):
                    os.remove(x)
            n += 1
    return n


# ───────────────────────── 健康检查 ─────────────────────────
def _item(key, name, status, detail, role=None, link=None):
    return {'key': key, 'name': name, 'status': status, 'detail': detail, 'role': role, 'link': link}


def health_items(c) -> list:
    from .. import migrations
    from ..schema import TABLES, approval_t
    now = db.clock.now()
    items = []
    try:
        probs = migrations.check(db.engine)
        items.append(_item('schema', _tr('数据库结构'), 'fail' if probs else 'ok', _tr('{n} 处和 schema 不一致', n=len(probs)) if probs else _tr('与 schema 一致'), 'admin', '/system'))
    except Exception as ex:   # noqa: BLE001
        items.append(_item('schema', _tr('数据库结构'), 'warn', str(ex)[:200], 'admin', '/system'))
    try:
        du = shutil.disk_usage(db.DATA)
        free = du.free / du.total * 100
        items.append(_item('disk', _tr('磁盘空间'), 'fail' if free < 5 else 'warn' if free < 10 else 'ok', _tr('剩余 {p}%（{g} GB）', p=round(free, 1), g=round(du.free / 2 ** 30, 1)),
                           'admin', '/system'))
    except OSError:
        pass
    try:
        from .. import backup
        bd = backup.backup_dir() if hasattr(backup, 'backup_dir') else os.path.join(db.DATA, 'backups')
        fs = [os.path.join(bd, f) for f in os.listdir(bd)] if os.path.isdir(bd) else []
        newest = max((os.path.getmtime(f) for f in fs), default=None)
        if newest is None:
            items.append(_item('backup', _tr('备份'), 'warn', _tr('还没有备份'), 'admin', '/system/backups'))
        else:
            age = (db.clock_wall().timestamp() - newest) / 3600
            items.append(_item('backup', _tr('备份'), 'fail' if age > 72 else 'warn' if age > 26 else 'ok', _tr('最近一次备份在 {h} 小时前', h=round(age, 1)), 'admin', '/system/backups'))
    except Exception:   # noqa: BLE001
        pass
    n = c.execute(sa.select(sa.func.count()).select_from(approval_t).where((approval_t.c.status == 'pending') & (approval_t.c.created_at < now - timedelta(hours=48)))).scalar() or 0
    items.append(_item('approvals', _tr('超过 48 小时的待审批'), 'warn' if n else 'ok', _tr('{n} 张', n=n), 'manager', '/approvals'))
    for ent, name, cond, role, link in (('doc_exception', _tr('单据生成异常'), lambda t: t.c.status == 'open', 'manager', '/e/doc_exception'),
                                         ('alert_event', _tr('未处理的预警'), lambda t: t.c.state.in_(('open', 'escalated')), 'manager', '/e/alert_event'),
                                         ('sla_breach', _tr('未处理的 SLA 超时'), lambda t: t.c.resolved.isnot(True), 'manager', '/e/sla_breach')):
        if ent in TABLES:
            t = TABLES[ent]
            k = c.execute(sa.select(sa.func.count()).select_from(t).where(cond(t))).scalar() or 0
            items.append(_item(ent, name, 'warn' if k else 'ok', _tr('{n} 条', n=k), role, link))
    off = []
    if 'login_terminal' in TABLES:     # 登记的登录终端：超过离线判定时间没有活动
        for t in db.rows(c, 'login_terminal'):
            if t.get('status') == 'active' and t.get('last_seen') and (now - t['last_seen']).total_seconds() > int(t.get('offline_min') or 30) * 60:
                off.append(t['code'])
    if 'terminal' in TABLES:           # 现场终端（smartmom/mes_ext）：离线 / 异常
        off += [t['code'] for t in db.rows(c, 'terminal') if t.get('status') in ('offline', 'abnormal')]
    if 'login_terminal' in TABLES or 'terminal' in TABLES:
        items.append(_item('terminal', _tr('离线终端'), 'warn' if off else 'ok', ', '.join(off[:10]) or _tr('无'), 'admin',
                           '/e/login_terminal' if 'login_terminal' in TABLES else '/mes/terminals'))
    us = db.rows(c, 'sys_user')
    noroles = [u['username'] for u in us if u.get('active') and not (u.get('roles') or '').strip()]
    items.append(_item('users', _tr('没有角色的账号'), 'warn' if noroles else 'ok', ', '.join(noroles[:10]) or _tr('无'), 'admin', '/e/sys_user'))
    if 'validation_rule' in TABLES:
        bad = [r['code'] for r in db.rows(c, 'validation_rule') if r.get('status') == 'active' and r.get('trigger') == 'schedule'
               and (r.get('last_failed') or 0) > (r.get('threshold') or 0)]
        items.append(_item('patrol', _tr('巡检不合格的规则'), 'warn' if bad else 'ok', ', '.join(bad[:10]) or _tr('无'), 'manager', '/e/validation_rule'))
    return items


def health_run(user=None, dispatch=True) -> dict:
    with db.engine.begin() as c:
        items = health_items(c)
        cnt = {k: sum(1 for i in items if i['status'] == k) for k in ('ok', 'warn', 'fail')}
        st = 'fail' if cnt['fail'] else 'warn' if cnt['warn'] else 'ok'
        rid = db.insert(c, 'health_run', {'time': db.clock.now(), 'status': st, **cnt, 'items': items, 'by': (user or {}).get('username') or 'system'}, raw=True)
        if dispatch:
            role_default = db.setting(c, 'health_notify_role') or None
            for i in items:
                if i['status'] in ('warn', 'fail'):
                    db.insert(c, 'notice', {'title': _tr('健康检查：{n}（{d}）', n=i['name'], d=i['detail'])[:190], 'content': '', 'to_role': i.get('role') or role_default,
                                            'channel': 'inbox', 'level': 'error' if i['status'] == 'fail' else 'warn', 'link': i.get('link'), 'source': _tr('系统健康检查'),
                                            'read': False, 'time': db.clock.now()}, raw=True)
    return {'id': rid, 'status': st, **cnt, 'items': items}


def health_due() -> bool:
    from ..schema import TABLES
    t = TABLES['health_run']
    with db.engine.connect() as c:
        every = float(db.setting(c, 'health_every_h') or 24)
        last = c.execute(sa.select(sa.func.max(t.c.time))).scalar()
    if every <= 0 or (last and (db.clock.now() - last).total_seconds() < every * 3600):
        return False
    health_run()
    return True


# ───────────────────────── 维护窗口提前通知 / 日程提醒 ─────────────────────────
def maint_notice() -> int:
    n = 0
    with db.engine.begin() as c:
        ahead = float(db.setting(c, 'maint_notice_h') or 24)
        now = db.clock.now()
        for a in db.rows(c, 'announcement', level='maint'):
            if not a.get('active') or not a.get('start') or a['start'] < now or a['start'] > now + timedelta(hours=ahead):
                continue
            title = _tr('维护窗口预告：{t}（{s}）', t=a['title'], s=a['start'].strftime('%m-%d %H:%M'))[:190]
            if db.get(c, 'notice', title=title):
                continue
            roles = [x.strip() for x in (a.get('roles') or '').split(',') if x.strip()] or [None]
            for r in roles:
                db.insert(c, 'notice', {'title': title, 'content': a.get('content') or '', 'to_role': r, 'channel': 'inbox', 'level': 'warn', 'link': '/',
                                        'source': _tr('系统公告'), 'read': False, 'time': now}, raw=True)
            n += 1
    return n


def calendar_remind() -> int:
    n = 0
    with db.engine.begin() as c:
        now = db.clock.now()
        from ..schema import TABLES
        t = TABLES['cal_event']
        for e in c.execute(sa.select(t).where((t.c.reminded.isnot(True)) & (t.c.start >= now) & (t.c.start <= now + timedelta(hours=24)))).mappings():
            if e['start'] - timedelta(minutes=int(e.get('remind_min') or 0)) > now:
                continue
            people = {e.get('owner')} | {x.strip() for x in (e.get('participants') or '').split(',') if x.strip()}
            for u in people - {None, ''}:
                db.insert(c, 'notice', {'title': _tr('日程提醒：{t}（{s}）', t=e['title'], s=e['start'].strftime('%H:%M'))[:190], 'content': e.get('location') or '',
                                        'to_user': u, 'channel': 'inbox', 'level': 'info', 'link': '/workbench/calendar', 'source': _tr('日程'), 'read': False, 'time': now}, raw=True)
            c.execute(t.update().where(t.c.id == e['id']).values(reminded=True))
            n += 1
    return n


# ───────────────────────── 定时任务一览 ─────────────────────────
def jobs(c) -> list:
    from ..schema import TABLES
    out = []
    bk_on = db.setting(c, 'backup_enabled')
    out.append({'name': _tr('每日定时备份'), 'kind': _tr('系统'), 'schedule': db.setting(c, 'backup_time') or '02:30', 'enabled': bk_on not in ('0', 'false'), 'link': '/system/backups'})
    out.append({'name': _tr('系统健康检查'), 'kind': _tr('系统'), 'schedule': _tr('每 {h} 小时', h=db.setting(c, 'health_every_h') or 24), 'enabled': True, 'link': '/system/health',
                'last': db.jsonable(c.execute(sa.select(sa.func.max(TABLES['health_run'].c.time))).scalar())})
    out.append({'name': _tr('数据留存'), 'kind': _tr('系统'), 'schedule': _tr('每天'), 'enabled': any(p.get('status') == 'active' for p in db.rows(c, 'retention_policy')),
                'link': '/e/retention_policy'})
    out.append({'name': _tr('回收站清理'), 'kind': _tr('系统'), 'schedule': _tr('保留 {d} 天', d=db.setting(c, 'trash_keep_days') or 30), 'enabled': True, 'link': '/system/files'})
    for r in db.rows(c, 'validation_rule', trigger='schedule'):
        out.append({'name': r['name'], 'kind': _tr('业务巡检'), 'schedule': _tr('每小时'), 'enabled': r.get('status') == 'active', 'last': db.jsonable(r.get('last_run')),
                    'link': '/e/validation_rule'})
    for r in db.rows(c, 'alert_rule'):
        out.append({'name': r['name'], 'kind': _tr('预警规则'), 'schedule': _tr('每 {m} 分钟', m=r.get('interval_min') or 15), 'enabled': r.get('status') == 'active',
                    'last': db.jsonable(r.get('last_eval')), 'link': '/e/alert_rule'})
    try:
        from ..impl.reports import T as RT
        for r in c.execute(sa.select(RT()).where(RT().c.schedule.isnot(None))).mappings():
            s = r.get('schedule') or {}
            if isinstance(s, dict) and s.get('enabled', True) and s.get('freq'):
                out.append({'name': r['name'], 'kind': _tr('定时报表'), 'schedule': f"{s.get('freq')} {s.get('time') or ''}".strip(), 'enabled': True, 'link': '/impl/reports'})
    except Exception:   # noqa: BLE001
        pass
    try:
        from ..schema import ai_skill_t
        for r in c.execute(sa.select(ai_skill_t).where(ai_skill_t.c.next_run_at.isnot(None))).mappings():
            out.append({'name': r.get('name') or '', 'kind': _tr('AI 技能'), 'schedule': json.dumps(r.get('schedule'), ensure_ascii=False)[:60], 'enabled': True,
                        'last': db.jsonable(r.get('last_run_at')), 'next': db.jsonable(r.get('next_run_at')), 'link': '/ai/skills'})
    except Exception:   # noqa: BLE001
        pass
    return out
