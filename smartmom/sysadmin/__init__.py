"""系统管理中心 / 业务配置中心（基础配置）：消息通道与模板、特性开关、系统公告与维护窗口、登录日志 / 在线会话 / 登录终端、角色互斥、权限交接、
敏感字段脱敏、个人信息同意、数据留存、文件与回收站、系统健康检查、定时任务、企业信息、应用中心、行业标准对照、翻译管理、日程、配置引用分析、有效权限查询。
说明见 docs/dev/sysadmin.md。install(app) 在 app.build_app() 里调用一次。
"""
from ..i18n import _tr


def _on_save(c, entity, rid, user, op):
    from .. import db
    from . import misc, security
    if entity == 'consent_record':
        security.consent_on_save(c, entity, rid, user, op)
    elif entity == 'translation_override':
        misc.load_overrides(c)
    elif entity == 'company_info':
        r = db.get(c, entity, rid)
        if r and r.get('name'):
            db.set_setting(c, 'company', r['name'], _tr('公司名称'))
    elif entity == 'cal_event' and op == 'create':
        db.update(c, entity, rid, {'owner': (user or {}).get('username')}, raw=True)
    elif entity in ('mask_rule',):
        security._mask_cache['at'] = 0


def install(app):
    import asyncio
    import logging
    from .. import audit, auth, crud, db, idem
    from . import api, channels, misc, ops, security
    log = logging.getLogger('mes.sysadmin')
    app.include_router(api.router)
    for lst, fn in ((auth.LOGIN_CHECKS, security.login_check), (auth.LOGIN_HOOKS, security.login_hook), (auth.SESSION_CHECKS, security.session_check),
                    (crud.LABEL_HOOKS, security.mask_hook), (crud.SAVE_HOOKS, _on_save)):
        if fn not in lst:
            lst.append(fn)
    if security.sod_guard not in crud.GUARDS:
        i = next((k for k, g in enumerate(crud.GUARDS) if getattr(g, '__module__', '').endswith('.flows')), len(crud.GUARDS))
        crud.GUARDS.insert(i, security.sod_guard)

    def _test(c, row, body, user):
        ok, msg = channels.deliver(row, _tr('测试消息'), _tr('这是一条来自智能 MOM 的测试消息。'))
        db.update(c, 'msg_channel', row['id'], {'last_test': db.clock.now(), 'last_result': msg[:190]}, raw=True)
        if not ok:
            from fastapi import HTTPException
            raise HTTPException(400, _tr('发送失败：{m}', m=msg))
        return {'msg': msg}

    def _ret(dry):
        def fn(c, row, body, user):
            r = ops.retention_run(c, row, dry=dry)
            return {'msg': (_tr('到期可处理 {n} 条', n=r['count']) if dry else _tr('已处理 {n} 条', n=r['count'])), **r}
        return fn
    crud.ACTIONS[('msg_channel', 'test')] = _test
    crud.ACTIONS[('user_session', 'revoke')] = lambda c, row, body, user: security.revoke(c, row, user)
    crud.ACTIONS[('role_conflict', 'scan')] = lambda c, row, body, user: security.sod_scan(c, row, user)
    crud.ACTIONS[('handover', 'execute')] = lambda c, row, body, user: security.execute_handover(c, row, user)
    crud.ACTIONS[('consent_record', 'withdraw')] = lambda c, row, body, user: security.consent_withdraw(c, row, user)
    crud.ACTIONS[('retention_policy', 'dry_run')] = _ret(True)
    crud.ACTIONS[('retention_policy', 'run')] = _ret(False)

    @app.on_event('startup')
    async def _sysadmin_start():
        try:
            with db.engine.begin() as c:
                misc.seed_apps(c)
                misc.seed_std(c)
            misc.load_overrides()
        except Exception:   # noqa: BLE001
            log.exception('sysadmin seed')
        try:
            api.nav_scheme_from_env()          # MOM_NAV_SCHEME=system|domain: menu scheme set at start (demo reset scripts), docs/dev/nav.md
        except Exception:   # noqa: BLE001
            log.exception('nav scheme')

        async def loop():
            await asyncio.sleep(120)
            n = 0
            while True:
                for fn in (ops.calendar_remind, ops.maint_notice, ops.health_due) + ((ops.retention_due, ops.purge_trash, idem.purge, audit.purge_due) if n % 12 == 0 else ()):
                    try:
                        await asyncio.to_thread(fn)
                    except Exception:   # noqa: BLE001
                        log.exception('sysadmin loop %s', getattr(fn, '__name__', fn))
                n += 1
                await asyncio.sleep(300)
        asyncio.create_task(loop())
