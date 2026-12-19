"""开放服务中心 + 集成服务中心（说明见 docs/dev/openplat.md）。

  apps.py   开放应用 / 令牌 / 网关检查 / 调用日志 / API 目录 / OpenAPI / SDK / 监控 / 拓扑 / 事件目录与应用订阅
  integ.py  连接器与操作、证书、映射与转换、集成作业（导出 / 导入 / 调用 / 编排）、重试与转人工、对账、消息追踪、失败分析
  api.py    接口
install(app) 在 app.build_app() 里调用一次。
"""
import time

from ..i18n import _tr

# 报表数据集（集成量报表、开放分析、集成告警的指标源）
DATASETS = (('int_run', '集成作业记录', '集成中心', 'started'), ('api_call_log', 'API 调用日志', '开放平台', 'time'))


def _on_save(c, entity, rid, user, op):
    from .. import db
    from . import apps, integ
    if entity == 'open_subscription':
        apps.sync_subscription(c, rid)
    elif entity == 'open_app':
        apps.invalidate()
        for s in db.rows(c, 'open_subscription'):
            if s['app'] == rid:
                apps.sync_subscription(c, s['id'])
    elif entity == 'int_cert':
        r = db.get(c, entity, rid)
        if r.get('pem') and 'BEGIN CERTIFICATE' in r['pem']:
            try:
                db.update(c, entity, rid, integ.parse_cert(r['pem']), raw=True)
            except Exception:   # noqa: BLE001
                from fastapi import HTTPException
                raise HTTPException(400, _tr('证书内容解析不了，请贴 PEM 格式（-----BEGIN CERTIFICATE-----）'))
    elif entity == 'int_operation':
        r = db.get(c, entity, rid)
        try:
            integ.body_of(r or {}, {})          # 请求体模板必须是合法 JSON
        except RuntimeError as ex:
            from fastapi import HTTPException
            raise HTTPException(400, str(ex))
    if op in ('create', 'update') and entity not in ('open_subscription', 'open_app', 'int_cert'):
        apps.entity_event(c, entity, rid, 'created' if op == 'create' else 'updated')


def _on_delete(c, entity, row):
    from ..erp.integration import T as ET
    from . import apps
    if entity == 'open_subscription' and row.get('webhook'):
        wt = ET['erp_webhook']
        c.execute(wt.update().where(wt.c.id == row['webhook']).values(enabled=False))
    else:
        apps.entity_event(c, entity, row['id'], 'deleted')


def _app_action(kind):
    def fn(c, row, body, user):
        from fastapi import HTTPException
        from .. import db
        from . import apps
        who = (user or {}).get('name') or (user or {}).get('username')
        if kind == 'approve':
            if row['status'] == 'approved':
                raise HTTPException(400, _tr('已经通过了'))
            db.update(c, 'open_app', row['id'], {'status': 'approved', 'approved_by': who, 'approved_at': db.clock.now()}, raw=True)
            if not row.get('secret_hash'):
                s = apps.new_secret(c, row['id'])
                return {'msg': _tr('已通过。Client ID：{i}，Client Secret：{s}（只显示这一次，请马上保存）', i=row['code'], s=s), 'secret': s}
            return {'msg': _tr('已通过')}
        if kind == 'rotate_secret':
            s = apps.new_secret(c, row['id'])
            return {'msg': _tr('新的 Client Secret：{s}（只显示这一次；旧密钥和已签发的令牌立即失效）', s=s), 'secret': s}
        st = {'reject': 'rejected', 'suspend': 'suspended', 'resume': 'approved'}[kind]
        db.update(c, 'open_app', row['id'], {'status': st}, raw=True)
        apps.invalidate()
        return {'msg': _tr('已更新')}
    return fn


def install(app):
    import asyncio
    import logging
    from fastapi import HTTPException
    from fastapi.responses import JSONResponse
    from starlette.responses import Response as SResponse
    from .. import auth, crud, db
    from . import api, apps, integ
    log = logging.getLogger('mes.openplat')
    app.include_router(api.router)
    if apps.principal_of not in auth.BEARER_HOOKS:
        auth.BEARER_HOOKS.append(apps.principal_of)
    for lst, fn in ((crud.SAVE_HOOKS, _on_save), (crud.DELETE_HOOKS, _on_delete), (crud.LABEL_HOOKS, apps.field_policy_hook)):
        if fn not in lst:
            lst.append(fn)
    from ..impl import reports
    for key, label, module, tf in DATASETS:
        reports.dataset(key, label, module, key, time=tf)
    for a in ('approve', 'reject', 'suspend', 'resume', 'rotate_secret'):
        crud.ACTIONS[('open_app', a)] = _app_action(a)

    def _test(c, row, body, user):
        ok, msg = integ.test_connector(c, row)
        db.update(c, 'int_connector', row['id'], {'last_test': db.clock.now(), 'last_result': msg[:190]}, raw=True)
        if not ok:
            raise HTTPException(400, _tr('连接失败：{m}', m=msg))
        return {'msg': msg}

    def _try(c, row, body, user):
        try:
            res = integ.call_op(c, row, body.get('vars') or {}, 'try')
        except Exception as ex:   # noqa: BLE001
            raise HTTPException(400, _tr('试调失败：{m}', m=str(ex)[:300]))
        import json
        return {'msg': _tr('试调成功：{r}', r=json.dumps(res, ensure_ascii=False, default=str)[:300]), 'result': res if isinstance(res, (dict, list, str, int, float)) else str(res)}

    def _run(c, row, body, user):
        # 在动作的事务外跑（作业有自己的事务，失败也要留下记录）
        import threading
        res = {}

        def go():
            res.update(integ.run_job(row['id'], user=user))
        th = threading.Thread(target=go)
        th.start()
        th.join(timeout=120)
        if not res:
            return {'msg': _tr('作业还在运行，稍后看作业记录')}
        return {'msg': _tr('{s}：共 {t} 条，成功 {o}，失败 {f}{e}', s=res['status'], t=res['total'], o=res['ok'], f=res['failed'], e=(_tr('；') + res['error'][:120]) if res.get('error') else ''),
                **res}

    def _flow(c, row, body, user):
        try:
            res = integ.run_flow(c, row, body.get('vars') or {}, row['code'])
        except Exception as ex:   # noqa: BLE001
            raise HTTPException(400, _tr('编排运行失败：{m}', m=str(ex)[:300]))
        import json
        return {'msg': _tr('完成：{r}', r=json.dumps(res, ensure_ascii=False, default=str)[:300])}

    def _retry(c, row, body, user):
        jid = integ.retry_run(c, row, user)
        import threading
        threading.Thread(target=integ.run_job, args=(jid,), kwargs={'user': user, 'attempt': (row.get('attempt') or 1) + 1}, daemon=True).start()
        return {'msg': _tr('已重新运行')}
    crud.ACTIONS[('int_connector', 'test')] = _test
    crud.ACTIONS[('int_operation', 'try')] = _try
    crud.ACTIONS[('int_job', 'run')] = _run
    crud.ACTIONS[('int_flow', 'run')] = _flow
    crud.ACTIONS[('int_run', 'retry')] = _retry
    crud.ACTIONS[('int_run', 'manual')] = lambda c, row, body, user: (db.update(c, 'int_run', row['id'], {'status': 'manual'}, raw=True) or {'msg': _tr('已转人工')})
    crud.ACTIONS[('int_run', 'resolve')] = lambda c, row, body, user: (db.update(c, 'int_run', row['id'], {'status': 'resolved'}, raw=True) or {'msg': _tr('已标记处理')})

    @app.middleware('http')
    async def _open_gateway(request, call_next):
        tok = request.headers.get('authorization', '')
        tok = tok[7:].strip() if tok.lower().startswith('bearer ') else ''
        if not tok.startswith(apps.TOKEN_PREFIX):
            return await call_next(request)
        d = apps.read_token(tok)
        ip = request.client.host if request.client else None
        path, method = request.url.path, request.method
        if not d:
            return await call_next(request)            # 交给鉴权报 401
        t0 = time.time()
        try:
            await asyncio.to_thread(apps.gate, d['a'], method, path, ip)
        except HTTPException as ex:
            await asyncio.to_thread(apps.log_call, d['a'], method, path, ex.status_code, (time.time() - t0) * 1000, 0, ip, str(ex.detail), request.url.query)
            return JSONResponse({'detail': ex.detail}, status_code=ex.status_code)
        resp = await call_next(request)
        body = b''
        async for chunk in resp.body_iterator:
            body += chunk
        out = SResponse(content=body, status_code=resp.status_code, headers=dict(resp.headers), media_type=resp.media_type)
        await asyncio.to_thread(apps.log_call, d['a'], method, path, resp.status_code, (time.time() - t0) * 1000, len(body), ip,
                                body[:300].decode('utf-8', 'replace') if resp.status_code >= 400 else '', request.url.query, body[:2000].decode('utf-8', 'replace'))
        return out

    @app.on_event('startup')
    async def _op_start():
        try:
            apps.sync_catalog(app)
            with db.engine.begin() as c:
                apps.seed_events(c)
                # 日志保留 / 报文保留：没有策略时各建一条（系统 › 数据留存策略里可改）
                have = {r['entity'] for r in db.rows(c, 'retention_policy')}
                for ent, name, days in (('api_call_log', _tr('API 调用日志保留'), 90), ('int_message', _tr('集成报文保留'), 30)):
                    if ent not in have:
                        db.insert(c, 'retention_policy', {'entity': ent, 'name': name, 'date_field': 'time', 'keep_days': days, 'action': 'delete', 'status': 'active'})
        except Exception:   # noqa: BLE001
            log.exception('openplat start')

        async def loop():
            await asyncio.sleep(75)
            n = 0
            while True:
                for fn in (integ.due_jobs,) + ((integ.cert_remind, apps.deprecation_notice, apps.dead_letters, apps.sandbox_reset) if n % 12 == 0 else ()):
                    try:
                        await asyncio.to_thread(fn)
                    except Exception:   # noqa: BLE001
                        log.exception('openplat loop %s', getattr(fn, '__name__', fn))
                n += 1
                await asyncio.sleep(60)
        asyncio.create_task(loop())
