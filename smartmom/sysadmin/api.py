"""系统管理中心接口：特性开关、系统公告、应用中心、翻译管理、日程、文件与回收站、健康检查、定时任务、配置引用分析、有效权限查询。"""
from datetime import datetime, timedelta

from fastapi import APIRouter, Body, Depends, HTTPException

from .. import db, perms
from ..auth import principal
from ..i18n import _tr
from ..perms import declare, require
from . import misc, ops

router = APIRouter()
P_ADMIN = declare('system.admin.ops', '系统运维：文件与回收站、健康检查、定时任务、翻译管理', '系统')


@router.get('/api/sysadmin/flags')
def flags(user=Depends(principal)):
    with db.engine.connect() as c:
        return misc.flags_for(c, user)


@router.get('/api/sysadmin/announcements')
def announcements(user=Depends(principal)):
    with db.engine.connect() as c:
        return {'items': misc.active_announcements(c, user)}


@router.get('/api/sysadmin/apps')
def apps(user=Depends(principal)):
    with db.engine.connect() as c:
        return misc.apps(c)


@router.put('/api/sysadmin/apps/{aid}')
def app_toggle(aid: int, body: dict = Body(...), user=Depends(require('system.app_def.update'))):
    with db.engine.begin() as c:
        a = db.get(c, 'app_def', aid)
        if not a:
            raise HTTPException(404, _tr('记录不存在'))
        if a.get('nav_key') == 'system' and body.get('enabled') is False:
            raise HTTPException(400, _tr('系统应用不能停用'))
        db.update(c, 'app_def', aid, {k: body[k] for k in ('enabled', 'sort') if k in body})
        return misc.apps(c)


@router.get('/api/sysadmin/i18n/web')
def i18n_web(lang: str = 'en'):
    """界面覆盖译文（不需要登录：界面启动时先取）。"""
    try:
        with db.engine.connect() as c:
            return misc.web_overrides(c, lang)
    except Exception:   # noqa: BLE001
        return {}


@router.get('/api/sysadmin/i18n/search')
def i18n_search(q: str, user=Depends(require(P_ADMIN))):
    with db.engine.connect() as c:
        ov = {(r['scope'], r['lang'], r['source']): r for r in db.rows(c, 'translation_override')}
    items = misc.search_texts(q)
    for it in items:
        it['override'] = {lg: {'id': ov[(it['scope'], lg, it['source'])]['id'], 'text': ov[(it['scope'], lg, it['source'])]['text']}
                          for lg in ('en', 'vi', 'zh-TW') if (it['scope'], lg, it['source']) in ov}
    return {'items': items}


@router.post('/api/sysadmin/i18n/override')
def i18n_override(body: dict = Body(...), user=Depends(require(P_ADMIN))):
    lang, scope, src, text = body.get('lang'), body.get('scope') or 'backend', (body.get('source') or '').strip(), (body.get('text') or '').strip()
    if lang not in ('en', 'vi', 'zh-TW') or not src:
        raise HTTPException(400, _tr('参数不对'))
    with db.engine.begin() as c:
        row = db.get(c, 'translation_override', lang=lang, scope=scope, source=src)
        if not text:
            if row:
                db.delete(c, 'translation_override', row['id'])
        elif row:
            db.update(c, 'translation_override', row['id'], {'text': text})
        else:
            db.insert(c, 'translation_override', {'lang': lang, 'scope': scope, 'source': src, 'text': text})
        misc.load_overrides(c)
    return {'ok': True}


@router.get('/api/sysadmin/calendar')
def calendar(start: str, end: str, user=Depends(principal)):
    s, e = db.parse_dt(start), db.parse_dt(end)
    if not s or not e:
        raise HTTPException(400, _tr('日期不对'))
    with db.engine.connect() as c:
        return {'items': misc.calendar_feed(c, user, s, e)}


@router.get('/api/sysadmin/files')
def files(trash: bool = False, q: str = '', user=Depends(require(P_ADMIN))):
    fs = ops.list_files(trash, q)
    return {'items': fs[:1000], 'total': len(fs), 'bytes': sum(f['size'] for f in fs)}


@router.get('/api/sysadmin/files/{token}/refs')
def file_refs(token: str, user=Depends(require(P_ADMIN))):
    with db.engine.connect() as c:
        return {'items': ops.file_refs(c, token)}


@router.post('/api/sysadmin/files/{token}/delete')
def file_delete(token: str, user=Depends(require(P_ADMIN))):
    ops.move_file(token, True, user)
    return {'ok': True}


@router.post('/api/sysadmin/files/{token}/restore')
def file_restore(token: str, user=Depends(require(P_ADMIN))):
    ops.move_file(token, False, user)
    return {'ok': True}


@router.post('/api/sysadmin/files/purge')
def file_purge(body: dict = Body(default={}), user=Depends(require(P_ADMIN))):
    return {'ok': True, 'purged': ops.purge_trash(body.get('days'))}


@router.post('/api/sysadmin/health/run')
def health_run(user=Depends(require(P_ADMIN))):
    return ops.health_run(user)


@router.get('/api/sysadmin/health')
def health_list(user=Depends(require(P_ADMIN))):
    with db.engine.connect() as c:
        rows = sorted(db.rows(c, 'health_run'), key=lambda r: -r['id'])[:30]
        cfg = {k: db.setting(c, k) for k in ('health_every_h', 'health_notify_role', 'maint_notice_h', 'terminal_roles', 'trash_keep_days')}
    return {'items': [{k: db.jsonable(v) for k, v in r.items()} for r in rows], 'settings': cfg}


@router.put('/api/sysadmin/settings')
def set_settings(body: dict = Body(...), user=Depends(require(P_ADMIN))):
    keys = {'health_every_h': _tr('健康检查周期（小时，0 = 不自动）'), 'health_notify_role': _tr('健康检查问题默认派给的角色'), 'maint_notice_h': _tr('维护窗口提前几小时通知'),
            'terminal_roles': _tr('只能从登记终端登录的角色（逗号分隔）'), 'trash_keep_days': _tr('回收站保留天数'), 'file_max_mb': _tr('上传文件大小上限（MB）'),
            'file_ext_allow': _tr('允许上传的扩展名（逗号分隔，空 = 不限）')}
    with db.engine.begin() as c:
        for k, v in body.items():
            if k in keys:
                db.set_setting(c, k, '' if v is None else str(v), keys[k])
    return {'ok': True}


# ───────── Menu scheme: "system" (default) or "domain"; settings table key nav_scheme ─────────
NAV_SCHEMES = ('domain', 'system')
NAV_DEFAULT = 'system'          # shown while MOM_NAV_SCHEME is unset and nothing is stored (web: nav.ts NAV_DEFAULT)


def nav_scheme_from_env():
    """MOM_NAV_SCHEME=system|domain writes the scheme into the settings table when the server starts (it stays changeable on the page)."""
    from ..env import get as env_get
    v = (env_get('MOM_NAV_SCHEME') or '').strip().lower()
    if v in NAV_SCHEMES:
        with db.engine.begin() as c:
            if db.setting(c, 'nav_scheme') != v:
                db.set_setting(c, 'nav_scheme', v, _tr('菜单方案（domain 按业务域 / system 按系统）'))
    return v


def _nav_scheme(c):
    from ..env import get as env_get
    v = db.setting(c, 'nav_scheme') or NAV_DEFAULT
    return {'scheme': v if v in NAV_SCHEMES else NAV_DEFAULT, 'env': (env_get('MOM_NAV_SCHEME') or '').strip().lower()}


@router.get('/api/sysadmin/nav_scheme')
def nav_scheme(user=Depends(principal)):
    with db.engine.connect() as c:
        return _nav_scheme(c)


@router.put('/api/sysadmin/nav_scheme')
def set_nav_scheme(body: dict = Body(...), user=Depends(require(P_ADMIN))):
    v = str(body.get('scheme') or '').strip().lower()
    if v not in NAV_SCHEMES:
        raise HTTPException(400, _tr('菜单方案只能是 {list}', list=' / '.join(NAV_SCHEMES)))
    with db.engine.begin() as c:
        db.set_setting(c, 'nav_scheme', v, _tr('菜单方案（domain 按业务域 / system 按系统）'))
        from .. import audit
        audit.audit(c, 'nav_scheme', 'setting', None, target='setting:nav_scheme', detail={'scheme': v})
        return _nav_scheme(c)


@router.get('/api/sysadmin/jobs')
def jobs(user=Depends(require(P_ADMIN))):
    with db.engine.connect() as c:
        return {'items': ops.jobs(c)}


@router.get('/api/sysadmin/config_refs')
def config_refs(entity: str = '', user=Depends(principal)):
    with db.engine.connect() as c:
        return {'items': misc.config_refs(c, entity or None)}


@router.get('/api/sysadmin/effective_perms')
def effective_perms(username: str, user=Depends(require('system.role.manage'))):
    """有效权限查询：某个账号最终有哪些权限点（按角色合并后）、数据范围、此刻代理的角色。"""
    from .. import auth
    u = auth.user_by_name(username)
    if not u:
        raise HTTPException(404, _tr('没有这个账号'))
    from ..schema import BY_NAME
    granted = []
    for pid, (label, group) in sorted(perms.FEATURES.items()):
        if perms.can(u, pid):
            granted.append({'perm': pid, 'label': _tr(label), 'group': _tr(group)})
    for e in BY_NAME.values():
        ops_ = ['read'] + ([] if e.internal else ['create', 'update', 'delete']) + list((e.actions or {}).keys())
        for op in ops_:
            pid = perms.entity_perm(e.name, op)
            if perms.can(u, pid):
                granted.append({'perm': pid, 'label': _tr(e.label) + ' · ' + _tr(perms.OPS.get(op) or (e.actions or {}).get(op) or op), 'group': _tr(e.module)})
    ar, au = auth.acting(u)
    return {'username': u['username'], 'name': u.get('name'), 'roles': u.get('role_list') or [], 'scope': perms.scope_label(perms.user_scope(u)),
            'patterns': perms.effective_perms(u), 'perms': granted, 'acting_roles': sorted(ar), 'acting_users': sorted(au)}


_ = (datetime, timedelta)
