"""计划管理（plan；说明见 docs/dev/plan.md）。

  common.py   参数、周次、工作日（有工厂日历按日历）、工艺工时、工作中心可用工时与已占负荷
  mps.py      主生产计划（时界、ATP、负荷）、确认、下达与冻结 / 回滚、变更、计划模拟
  capacity.py 产能负荷（工作中心 × 周）、加班 / 转委外测算、产能可承诺（ATP / CTP）
  mrpx.py     MRP 扩展：预测消耗、主计划与确认的计划订单作为供应、委外在途 / 用料、供需明细与平衡表、例外消息、计划订单动作
  ai_plan.py  AI 分析（规则版 + 大模型版）
  api.py      计划工作台接口
  seed_plan.py 演示数据
install(app) 在 app.build_app() 里调用一次。
"""
from ..i18n import _tr

DATASETS = (('mps', '主生产计划', '计划 MRP', 'start'), ('pl_load', '产能负荷', '计划 MRP', 'start'), ('pl_exception', '计划例外消息', '计划 MRP', 'created_at'),
            ('pl_balance', '供需平衡表', '计划 MRP', 'start'), ('pl_fc_consume', '预测消耗', '计划 MRP', 'fc_date'), ('pl_ctp', '产能可承诺', '计划 MRP', 'want_date'))
CASCADE = {'mps': ('plan_status', ('draft', 'simulated'), [('mps_line', 'mps')]), 'pl_sim': ('verdict', None, [('pl_sim_week', 'sim')]),
           'pl_release': ('status', ('draft', 'rolled_back'), [('pl_release_week', 'rel')]), 'pl_ctp': ('status', None, [('pl_ctp_line', 'ctp')]),
           'pl_exception': ('status', None, [('pl_exc_log', 'exc')])}


def _on_save(c, entity, rid, user, op):
    from . import mps
    for fn in mps.ON_SAVE.get(entity, ()):
        fn(c, rid, user, op)


def _spec(out):
    from ..schema_plan import ACTION_FORMS, LIFECYCLE
    forms = {}
    for k, v in ACTION_FORMS.items():
        ent, act = k.split('.', 1)
        forms.setdefault(ent, {})[act] = [{**f, 'label': _tr(f['label']), **({'enum': {a: _tr(b) for a, b in f['enum'].items()}} if f.get('enum') else {})} for f in v]
    for e in out:
        lc = LIFECYCLE.get(e['name'])
        if lc and lc[1] and not e.get('lifecycle'):
            e['lifecycle'] = {'field': lc[0], 'states': {}, 'final': [], 'actions': {a: {'from': fr, 'to': None} for a, fr in lc[1].items()}}
        if e['name'] in forms:
            e['action_forms'] = {**(e.get('action_forms') or {}), **forms[e['name']]}


def _guard(entity, op, body, user, row):
    if op != 'delete' or entity not in CASCADE or not row:
        return None
    from fastapi import HTTPException
    from .. import db
    from ..schema import TABLES
    field, okst, kids = CASCADE[entity]
    if okst is not None and row.get(field) not in okst:
        raise HTTPException(400, _tr('已确认 / 已下达的不能删除'))
    with db.engine.begin() as c:
        for ent, fk in kids:
            t = TABLES[ent]
            c.execute(t.delete().where(t.c[fk] == row['id']))
    return None


def _ai_action(entity):
    def fn(c, row, body, user):
        from . import ai_plan
        return {'msg': _tr('AI 分析完成'), 'text': ai_plan.analyze(c, entity, row)}
    return fn


def _fc_action(kind):
    def fn(c, row, body, user):
        from .. import db
        from . import mrpx
        if kind == 'recalc':
            if row['frozen']:
                db.update(c, 'pl_fc_consume', row['id'], {'frozen': False}, raw=True)
            mrpx.consume(c)
            r = db.get(c, 'pl_fc_consume', row['id'])
            return {'msg': _tr('已重新冲销：消耗 {a:g}，剩余 {b:g}', a=r['consumed'] or 0, b=r['remaining'] or 0)}
        db.update(c, 'pl_fc_consume', row['id'], {'frozen': kind == 'freeze'}, raw=True)
        return {'msg': _tr('已冻结冲销结果') if kind == 'freeze' else _tr('已解冻')}
    return fn


def jobs():
    """后台作业（每 30 分钟）：预测冲销、负荷重算、例外扫描。"""
    from .. import db
    from . import capacity, common as K, mrpx
    with db.engine.begin() as c:
        if K.p(c, 'plan_jobs') != '1':
            return
        mrpx.consume(c)
        capacity.recalc(c)
        mrpx.scan(c)


def install(app):
    import asyncio
    import logging
    from .. import crud, schema
    from . import api, capacity, mps, mrpx  # noqa: F401  （登记实体动作和钩子）
    from .ai_plan import FN
    log = logging.getLogger('mes.plan')
    app.include_router(api.router)
    for lst, fn in ((crud.SAVE_HOOKS, _on_save), (crud.GUARDS, _guard)):
        if fn not in lst:
            lst.append(fn)
    if _spec not in schema.SPEC_HOOKS:
        schema.SPEC_HOOKS.append(_spec)
    for ent in FN:
        crud.ACTIONS[(ent, 'ai')] = _ai_action(ent)
    for k in ('recalc', 'freeze', 'unfreeze'):
        crud.ACTIONS[('pl_fc_consume', k)] = _fc_action(k)
    mrpx.register()
    from ..impl import reports
    for key, label, module, tf in DATASETS:
        reports.dataset(key, label, module, key, time=tf)
    from ..services import ai_switch
    from .ai_plan import FEATURE
    if not any(f[0] == FEATURE[0] for f in ai_switch.FEATURES):
        ai_switch.FEATURES.append(FEATURE)
        ai_switch.LABEL[FEATURE[0]] = FEATURE[1]

    @app.on_event('startup')
    async def _plan_start():
        async def loop():
            await asyncio.sleep(120)
            while True:
                try:
                    await asyncio.to_thread(jobs)
                except Exception:   # noqa: BLE001
                    log.exception('plan jobs')
                await asyncio.sleep(1800)
        asyncio.create_task(loop())
