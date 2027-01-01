"""业务配置中心接口：编码规则（段类型、预览）、打印（模板列表、打印页）、字典、批量修改、列表视图、统一身份认证。"""
import urllib.parse

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import crud, db, perms
from ..auth import principal
from ..i18n import _tr
from ..perms import require
from . import core, sso

router = APIRouter()


@router.get('/api/cfg/code_rules/meta')
def code_meta(user=Depends(principal)):
    """编码段类型 + 有自动编号的单据（及内置格式）。"""
    from ..schema import BY_NAME
    ents = []
    for e in BY_NAME.values():
        f = next((x for x in e.fields if x.name == 'code' and x.auto), None)
        if f and not e.internal:
            ents.append({'name': e.name, 'label': _tr(e.label), 'builtin': f.auto})
    return {'types': [{'type': t, 'name': _tr(n), 'params': _tr(p), 'example': ex, 'desc': _tr(d)} for t, n, p, ex, d in core.SEG_TYPES], 'entities': ents}


@router.post('/api/cfg/code_rules/preview')
def code_preview(body: dict = Body(...), user=Depends(principal)):
    segs = [x for x in body.get('segments') or [] if isinstance(x, dict) and x.get('type')]
    core.validate(segs)
    with db.engine.connect() as c:
        txt, reset = core.describe(segs)
        return {'sample': core.sample(c, body.get('entity') or '', segs), 'pattern': txt, 'reset': reset}


@router.get('/api/cfg/print/templates')
def print_templates(entity: str, user=Depends(principal)):
    with db.engine.connect() as c:
        return {'items': [{'id': t['id'], 'name': t['name'], 'is_default': bool(t.get('is_default'))} for t in [x for x in db.rows(c, 'print_template') if x.get('entity') == entity]
                          if t.get('status') == 'active']}


@router.get('/api/cfg/print/{entity}/{rid}', response_class=HTMLResponse)
def print_page(entity: str, rid: int, tpl: int | None = None, plain: bool = False, user=Depends(principal)):
    """打印一张单据：tpl = 用哪个模板，不写就用默认模板；plain=1 按字段打印，不套模板。"""
    from ..schema import BY_NAME
    if entity not in BY_NAME:
        raise HTTPException(404, _tr('没有这个实体'))
    perms.check(user, perms.entity_perm(entity, 'read'))
    with db.engine.connect() as c:
        t = db.get(c, 'print_template', tpl) if tpl else None if plain else next((x for x in [x for x in db.rows(c, 'print_template') if x.get('entity') == entity] if x.get('is_default') and x.get('status') == 'active'), None)
        if t and t['entity'] != entity:
            raise HTTPException(400, _tr('模板不是这种单据的'))
        return HTMLResponse(core.render_print(c, entity, rid, t, user))


@router.get('/api/cfg/dicts')
def dicts(user=Depends(principal)):
    with db.engine.connect() as c:
        return {'items': core.dictionaries(c)}


@router.post('/api/cfg/dicts/show')
def dict_show(body: dict = Body(...), user=Depends(principal)):
    """字典里一个选项显示 / 不显示：{path, key, show}（key 用选项的 raw）。权限同修改字典项。"""
    perms.check(user, perms.entity_perm('dict_item', 'update'))
    with db.engine.begin() as c:
        core.set_shown(c, str(body.get('path') or ''), str(body.get('key') or ''), bool(body.get('show')))
    return {'ok': True}


@router.post('/api/cfg/batch/{entity}')
def batch_update(entity: str, body: dict = Body(...), user=Depends(principal)):
    """批量修改：对选中的记录逐条走通用修改（权限、数据范围、校验规则、审批流程、审计都照常）。上限：系统参数 batch_max（默认 500）。"""
    ids = [int(x) for x in body.get('ids') or []]
    values = {k: v for k, v in (body.get('values') or {}).items() if k not in ('id', 'code', 'created_at', 'updated_at')}
    if not ids or not values:
        raise HTTPException(400, _tr('请选择记录和要改的字段'))
    with db.engine.connect() as c:
        cap = int(db.setting(c, 'batch_max') or 500)
    if len(ids) > cap:
        raise HTTPException(400, _tr('一次最多改 {n} 条', n=cap))
    ok, fail, pending = 0, [], 0
    for rid in ids:
        try:
            r = crud.update_(entity, rid, dict(values), user=user)
            if isinstance(r, dict) and r.get('pending_approval'):
                pending += 1
            else:
                ok += 1
        except HTTPException as ex:
            fail.append({'id': rid, 'error': str(ex.detail)[:200]})
    return {'ok': ok, 'pending': pending, 'failed': fail, 'msg': _tr('已改 {n} 条{p}{f}', n=ok, p=_tr('，{k} 条进了审批', k=pending) if pending else '',
                                                                      f=_tr('，{k} 条失败', k=len(fail)) if fail else '')}


@router.get('/api/cfg/views')
def views(entity: str, user=Depends(principal)):
    with db.engine.connect() as c:
        return {'items': [v for v in [x for x in db.rows(c, 'list_view') if x.get('entity') == entity] if v.get('shared') or v.get('owner') == user['username']]}


@router.post('/api/cfg/views')
def view_save(body: dict = Body(...), user=Depends(principal)):
    if not body.get('entity') or not body.get('name'):
        raise HTTPException(400, _tr('请填写视图名称'))
    if body.get('shared') and not perms.can(user, 'config.form.manage'):
        raise HTTPException(403, _tr('共享视图需要表单配置权限'))
    with db.engine.begin() as c:
        rid = db.insert(c, 'list_view', {'entity': body['entity'], 'name': str(body['name'])[:60], 'owner': user['username'], 'shared': bool(body.get('shared')),
                                         'is_default': bool(body.get('is_default')), 'config': body.get('config') or {}})
    return {'ok': True, 'id': rid}


@router.delete('/api/cfg/views/{vid}')
def view_delete(vid: int, user=Depends(principal)):
    with db.engine.begin() as c:
        v = db.get(c, 'list_view', vid)
        if not v:
            raise HTTPException(404, _tr('记录不存在'))
        if v['owner'] != user['username'] and not perms.can(user, 'config.form.manage'):
            raise HTTPException(403, _tr('只能删除自己的视图'))
        db.delete(c, 'list_view', vid)
    return {'ok': True}


# ───────────────────────── 统一身份认证 ─────────────────────────
@router.get('/api/sso/providers')
def sso_providers():
    try:
        with db.engine.connect() as c:
            return {'items': [{'code': p['code'], 'name': p['name']} for p in db.rows(c, 'sso_provider') if p.get('status') == 'active']}
    except Exception:   # noqa: BLE001
        return {'items': []}


def _cb(request: Request, code: str) -> str:
    base = str(request.base_url).rstrip('/')
    fwd = request.headers.get('x-forwarded-proto')
    if fwd:
        base = fwd + '://' + base.split('://', 1)[1]
    return f'{base}/api/sso/{code}/callback'


def _https(request: Request) -> bool:
    return (request.headers.get('x-forwarded-proto') or request.url.scheme) == 'https'


@router.get('/api/sso/{code}/login')
def sso_login(code: str, request: Request, redirect: str = '/'):
    with db.engine.connect() as c:
        p = sso.provider(c, code)
    try:
        url, ck = sso.login_url(p, _cb(request, code), redirect)
    except HTTPException:
        raise
    except Exception as ex:   # noqa: BLE001
        raise HTTPException(502, _tr('连不上统一身份认证服务器：{e}', e=str(ex)[:200]))
    resp = RedirectResponse(url, status_code=302)
    # IdP 跳回来是顶层 GET 导航，SameSite=Lax 的 cookie 会带上；只发往 /api/sso/，脚本读不到
    resp.set_cookie(sso.COOKIE, ck, max_age=sso.TTL, path='/api/sso/', httponly=True, samesite='lax', secure=_https(request))
    return resp


@router.get('/api/sso/{code}/callback')
def sso_callback(code: str, request: Request, state: str = '', error: str = ''):
    q = dict(request.query_params)

    def back(url):
        resp = RedirectResponse(url, status_code=302)
        resp.delete_cookie(sso.COOKIE, path='/api/sso/', httponly=True, samesite='lax', secure=_https(request))   # 一次一用
        return resp
    if error or not q.get('code'):
        return back('/login?sso_error=' + urllib.parse.quote(error or 'no_code'))
    with db.engine.connect() as c:
        p = sso.provider(c, code)
    try:
        tok, to = sso.callback(p, q['code'], state, _cb(request, code), request, request.cookies.get(sso.COOKIE, ''))
    except HTTPException as ex:
        return back('/login?sso_error=' + urllib.parse.quote(str(ex.detail)[:200]))
    # 令牌放在 # 后面：不发给服务器、不进代理和访问日志；登录页读到后立刻从地址栏抹掉
    return back('/login#' + urllib.parse.urlencode({'sso_token': tok, 'redirect': to}))


_ = require
