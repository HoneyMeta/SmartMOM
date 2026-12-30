"""业务配置中心 · 流程与规则（说明见 docs/dev/rules.md）。

  formula.py  公式语言（约 90 个函数），校验 / 默认值 / 预警 / 计算字段共用
  engine.py   校验规则（保存 / 动作前拦截、定时巡检）、字段默认值矩阵、SLA 超时升级、预警规则、审批代理
  api.py      函数目录、公式试算、规则目录（全部规则一张表）、生命周期目录
install(app) 在 app.build_app() 里调用一次。
"""
from ..i18n import _tr


def _who(user):
    return (user or {}).get('name') or (user or {}).get('username') or 'system'


def _on_save(c, entity, rid, user, op):
    from .. import db
    from . import engine, formula as FX
    if entity == 'formula_def':
        f = db.get(c, entity, rid)
        try:
            FX.parse(f['expression'])
        except FX.FormulaError as ex:
            from fastapi import HTTPException
            raise HTTPException(400, _tr('公式有误：{e}', e=ex))
        db.update(c, entity, rid, {'funcs': ', '.join(FX.refs(f['expression'])['funcs'])[:190]}, raw=True)
        refresh_used_by(c)
    elif entity == 'validation_rule':
        r = db.get(c, entity, rid)
        _check_entity(r['entity'])
        try:
            FX.parse(r['expression'])
        except FX.FormulaError as ex:
            from fastapi import HTTPException
            raise HTTPException(400, _tr('判定表达式有误：{e}', e=ex))
        from ..schema import BY_NAME
        from .. import perms
        db.update(c, entity, rid, {'domain': perms.MODULE_LABEL.get(perms.mkey(r['entity']), BY_NAME[r['entity']].module)}, raw=True)
        refresh_used_by(c)
    elif entity == 'default_matrix':
        r = db.get(c, entity, rid)
        _check_entity(r['entity'], r['field'], r.get('row_field'), r.get('col_field'))
        cells = r.get('cells') or {}
        db.update(c, entity, rid, {'cell_count': len(cells) if isinstance(cells, dict) else 0}, raw=True)
        refresh_used_by(c)
    elif entity == 'sla_rule':
        r = db.get(c, entity, rid)
        if r['scope'] == 'record':
            _check_entity(r.get('entity'))
        db.update(c, entity, rid, {'escalation_text': engine.esc_text(r)[:190]}, raw=True)
    elif entity == 'alert_rule':
        r = db.get(c, entity, rid)
        from ..impl import reports
        try:
            reports.get_ds(r['dataset'])
        except Exception:   # noqa: BLE001
            from fastapi import HTTPException
            raise HTTPException(400, _tr('没有这个报表数据集：{d}', d=r['dataset']))
    engine.invalidate()


def _on_delete(c, entity, row):
    from . import engine
    if entity in ('validation_rule', 'default_matrix'):
        engine.invalidate()


def _check_entity(entity, *fields):
    from fastapi import HTTPException
    from ..schema import BY_NAME
    if not entity or entity not in BY_NAME:
        raise HTTPException(400, _tr('没有这个实体：{e}', e=entity))
    names = {f.name for f in BY_NAME[entity].fields} | {'id', 'created_at'}
    for f in fields:
        if f and f not in names:
            raise HTTPException(400, _tr('{e} 没有字段 {f}', e=entity, f=f))


def refresh_used_by(c):
    """公式“被引用”= 校验规则 / 默认值矩阵 / 其他公式里出现 F("公式号") 的地方。"""
    import json
    from .. import db
    from . import formula as FX
    users: dict = {}
    for r in db.rows(c, 'validation_rule'):
        for code in FX.refs(r.get('expression') or '')['formulas']:
            users.setdefault(code, []).append(r['code'])
    for r in db.rows(c, 'default_matrix'):
        for v in (r.get('cells') or {}).values() if isinstance(r.get('cells'), dict) else []:
            if isinstance(v, str) and v.startswith('='):
                for code in FX.refs(v[1:])['formulas']:
                    users.setdefault(code, []).append(r['code'])
    for r in db.rows(c, 'formula_def'):
        for code in FX.refs(r.get('expression') or '')['formulas']:
            users.setdefault(code, []).append(r['code'])
    for f in db.rows(c, 'formula_def'):
        v = ', '.join(sorted(set(users.get(f['code'], []))))[:190]
        if (f.get('used_by') or '') != v:
            db.update(c, 'formula_def', f['id'], {'used_by': v}, raw=True)
    _ = json


def install(app):
    import asyncio
    import logging
    from .. import auth, crud, db
    from ..impl import flows
    from . import api, engine
    log = logging.getLogger('mes.rules')
    app.include_router(api.router)
    if engine.guard not in crud.GUARDS:
        i = next((k for k, g in enumerate(crud.GUARDS) if getattr(g, '__module__', '').endswith('.flows')), len(crud.GUARDS))
        crud.GUARDS.insert(i, engine.guard)
    if _on_save not in crud.SAVE_HOOKS:
        crud.SAVE_HOOKS.append(_on_save)
    if _on_delete not in crud.AFTER_DELETE:
        crud.AFTER_DELETE.append(_on_delete)
    if engine.acting_for not in auth.ACTING_HOOKS:
        auth.ACTING_HOOKS.append(engine.acting_for)

    def _run(c, row, body, user):
        r = engine.patrol(c, row, user)
        return {'msg': _tr('检查 {n} 条，不合格 {k} 条', n=r['checked'], k=r['failed']), **r}

    def _test(c, row, body, user):
        from ..schema import TABLES
        import sqlalchemy as sa
        t = TABLES[row['entity']]
        recs = [dict(x) for x in c.execute(sa.select(t).order_by(t.c.id.desc()).limit(50)).mappings()]
        bad = [x.get('code') or x['id'] for x in recs if not engine.check_record(c, row, x, row['entity'], user)[0]]
        return {'msg': _tr('试算最近 {n} 条：不合格 {k} 条{s}', n=len(recs), k=len(bad), s=(_tr('（') + _tr('、').join(map(str, bad[:8])) + _tr('）')) if bad else '')}

    def _alert_run(c, row, body, user):
        r = engine.eval_alert(c, row)
        vals = _tr('；').join(f"{v['object'] or _tr('整体')} = {round(v['value'], 4)}" for v in r['values'][:6])
        return {'msg': _tr('指标：{v}；新触发 {f} 条，恢复 {k} 条', v=vals or '—', f=r['fired'], k=r['closed'])}
    crud.ACTIONS[('validation_rule', 'run')] = _run
    crud.ACTIONS[('validation_rule', 'test')] = _test
    crud.ACTIONS[('alert_rule', 'run')] = _alert_run
    crud.ACTIONS[('alert_event', 'ack')] = lambda c, row, body, user: (db.update(c, 'alert_event', row['id'], {'state': 'acked', 'ack_by': _who(user)}, raw=True)
                                                                      or {'msg': _tr('已确认')})
    crud.ACTIONS[('sla_breach', 'resolve')] = lambda c, row, body, user: (db.update(c, 'sla_breach', row['id'], {'resolved': True, 'resolved_at': db.clock.now()}, raw=True)
                                                                         or {'msg': _tr('已标记处理')})
    crud.ACTIONS[('delegation', 'cancel')] = lambda c, row, body, user: (db.update(c, 'delegation', row['id'], {'status': 'cancelled'}, raw=True)
                                                                        or {'msg': _tr('已撤销')})
    _ = flows

    @app.on_event('startup')
    async def _rules_loop():
        async def loop():
            await asyncio.sleep(90)
            while True:
                for fn in (engine.end_expired, engine.patrol_due, engine.sla_check, engine.alerts_due):
                    try:
                        await asyncio.to_thread(fn)
                    except Exception:   # noqa: BLE001
                        log.exception('rules loop %s', fn.__name__)
                await asyncio.sleep(300)
        asyncio.create_task(loop())
