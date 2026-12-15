"""开放平台 / 集成中心接口：OAuth2 令牌、OpenAPI 文档、SDK、调用监控、依赖拓扑、目录同步、投递记录与重投；集成概览、失败原因分析。"""
import json
import urllib.parse

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from .. import db
from ..auth import principal
from ..i18n import _tr
from ..perms import declare, require
from . import apps, integ

router = APIRouter()
P_OPEN = declare('open.manage', '开放平台：应用审核、API 开放、监控、SDK', '开放平台')
P_INT = declare('integ.manage', '集成中心：连接器、作业、重试与转人工', '集成中心')


@router.post('/oauth/token')
async def oauth_token(request: Request):
    """OAuth2 客户端凭证：grant_type=client_credentials、client_id、client_secret（表单或 JSON；也支持 HTTP Basic）。"""
    raw = await request.body()
    ct = request.headers.get('content-type', '')
    try:
        body = json.loads(raw or b'{}') if 'json' in ct else dict(urllib.parse.parse_qsl(raw.decode('utf-8')))
    except ValueError:
        body = {}
    authz = request.headers.get('authorization', '')
    if authz.lower().startswith('basic '):
        import base64
        try:
            cid, _, sec = base64.b64decode(authz[6:]).decode().partition(':')
            body.setdefault('client_id', cid)
            body.setdefault('client_secret', sec)
        except Exception:   # noqa: BLE001
            pass
    if body.get('grant_type', 'client_credentials') != 'client_credentials':
        return JSONResponse({'error': 'unsupported_grant_type'}, status_code=400)
    ip = request.client.host if request.client else None
    try:
        return apps.issue_token(body.get('client_id') or '', body.get('client_secret') or '', ip)
    except HTTPException as ex:
        return JSONResponse({'error': 'invalid_client', 'error_description': ex.detail}, status_code=ex.status_code)


@router.get('/api/open/openapi.json')
def openapi_json(request: Request):
    return apps.openapi_doc(request.app)


@router.get('/api/open/sdk/{lang}')
def sdk(lang: str, request: Request, user=Depends(principal)):
    if lang not in ('python', 'typescript'):
        raise HTTPException(404, _tr('只提供 python / typescript'))
    name, text = apps.sdk(lang, apps.openapi_doc(request.app))
    return Response(text, media_type='text/plain; charset=utf-8', headers={'Content-Disposition': f'attachment; filename="{name}"'})


@router.post('/api/open/catalog/sync')
def catalog_sync(request: Request, user=Depends(require(P_OPEN))):
    return {'ok': True, 'added': apps.sync_catalog(request.app)}


@router.get('/api/open/stats')
def open_stats(hours: int = 24, user=Depends(require(P_OPEN))):
    with db.engine.connect() as c:
        return apps.stats(c, max(1, min(hours, 24 * 31)))


@router.get('/api/open/topology')
def open_topology(days: int = 7, user=Depends(require(P_OPEN))):
    with db.engine.connect() as c:
        return apps.topology(c, max(1, min(days, 90)))


@router.get('/api/open/apps/{aid}/deliveries')
def app_deliveries(aid: int, user=Depends(require(P_OPEN))):
    with db.engine.connect() as c:
        return {'items': apps.deliveries(c, aid)}


@router.post('/api/open/deliveries/{did}/retry')
def delivery_retry(did: int, user=Depends(require(P_OPEN))):
    from ..erp.integration import T as ET
    dt = ET['erp_delivery']
    with db.engine.begin() as c:
        n = c.execute(dt.update().where(dt.c.id == did).values(status='pending', next_try=db.clock_wall())).rowcount
    if not n:
        raise HTTPException(404, _tr('记录不存在'))
    return {'ok': True}


@router.get('/api/int/overview')
def int_overview(user=Depends(require(P_INT))):
    from datetime import timedelta
    from ..schema import TABLES
    now = db.clock.now()
    with db.engine.connect() as c:
        rt = TABLES['int_run']
        runs = {r[0]: r[1] for r in c.execute(sa.select(rt.c.status, sa.func.count()).where(rt.c.started >= now - timedelta(hours=24)).group_by(rt.c.status)).all()}
        certs = [{'name': r['name'], 'not_after': db.jsonable(r['not_after']), 'days': (r['not_after'] - now).days} for r in db.rows(c, 'int_cert')
                 if r.get('not_after') and (r['not_after'] - now).days <= int(r.get('remind_days') or 30)]
        jobs = [{'id': j['id'], 'code': j['code'], 'name': j['name'], 'kind': j['kind'], 'last_run': db.jsonable(j.get('last_run')), 'last_status': j.get('last_status'),
                 'watermark': j.get('watermark'), 'every_min': j.get('every_min'), 'status': j.get('status')} for j in db.rows(c, 'int_job')]
        conns = [{'code': x['code'], 'name': x['name'], 'ctype': x['ctype'], 'status': x['status'], 'last_result': x.get('last_result')} for x in db.rows(c, 'int_connector')]
        manual = c.execute(sa.select(sa.func.count()).select_from(rt).where(rt.c.status == 'manual')).scalar() or 0
    return {'runs24': runs, 'jobs': jobs, 'connectors': conns, 'certs': certs, 'manual': manual}


@router.get('/api/int/failures')
def int_failures(days: int = 30, user=Depends(require(P_INT))):
    with db.engine.connect() as c:
        return integ.failure_analysis(c, max(1, min(days, 365)))


@router.post('/api/int/operations/{oid}/try')
def op_try(oid: int, body: dict = Body(default={}), user=Depends(require(P_INT))):
    with db.engine.begin() as c:
        op = db.get(c, 'int_operation', oid)
        if not op:
            raise HTTPException(404, _tr('记录不存在'))
        try:
            res = integ.call_op(c, op, body.get('vars') or {}, 'try')
        except Exception as ex:   # noqa: BLE001
            return {'ok': False, 'error': str(ex)[:500]}
    return {'ok': True, 'result': res if isinstance(res, (dict, list, str, int, float, type(None))) else str(res)}
