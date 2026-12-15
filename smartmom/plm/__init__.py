"""研发与工艺（plm；说明见 docs/dev/plm.md）。

  common.py  参数（物料 / BOM / 变更 / 文档控制策略）、BOM 展开、通知、保存钩子登记
  bom.py     设计 BOM（发布前检查、发布、转制造 BOM、新版本、比较、从现有 BOM 带出）、物料版本
  design.py  设计特殊特性（推 FMEA、核对控制计划）、工序资源、开模申请、模具成本、试模验收与问题
  config.py  特性库、配置 BOM（选配条件）、产品变体生成
  comply.py  受限物质、材料成分申报、物质合规校验、合规矩阵、认证资料
  proj.py    研发项目（套用阶段模板、阶段评审、任务、进度）、需求管理
  ai_plm.py  AI 分析（规则版 + 大模型版）
  api.py     研发工作台接口
  seed_plm.py 演示数据
install(app) 在 app.build_app() 里调用一次。
"""
from ..i18n import _tr

DATASETS = (('plm_ebom', '设计 BOM', '研发与工艺', 'released_at'), ('plm_mat_version', '物料版本', '研发与工艺', 'released_at'),
            ('plm_comp_check', '物质合规校验', '研发与工艺', 'run_at'), ('plm_mold_trial', '试模验收', '研发与工艺', 'trial_date'),
            ('plm_proj_task', '研发项目任务', '研发与工艺', 'due'), ('plm_requirement', '需求管理', '研发与工艺', 'created_at'))
CASCADE = {'plm_ebom': ('status', ('draft', 'review', 'obsolete'), [('plm_ebom_line', 'ebom')]), 'plm_cbom': ('status', ('draft', 'obsolete'), [('plm_cbom_line', 'cbom')]),
           'plm_feature': ('status', None, [('plm_feature_value', 'feature')]), 'plm_declaration': ('status', ('draft', 'expired'), [('plm_decl_line', 'decl')]),
           'plm_mold_trial': ('result', ('pending', 'fail'), [('plm_mold_issue', 'trial')]), 'plm_stage_tpl': ('status', None, [('plm_stage_tpl_line', 'tpl')]),
           'plm_mat_version': ('status', ('draft', 'review'), [])}


def _on_save(c, entity, rid, user, op):
    from . import common
    for fn in common.ON_SAVE.get(entity, ()):
        fn(c, rid, user, op)


def _spec(out):
    from ..schema_plm import ACTION_FORMS, LIFECYCLE
    forms = {}
    for k, v in ACTION_FORMS.items():
        ent, act = k.split('.', 1)
        forms.setdefault(ent, {})[act] = [{**f, 'label': _tr(f['label']), **({'enum': {a: _tr(b) for a, b in f['enum'].items()}} if f.get('enum') else {})} for f in v]
    for e in out:
        lc = LIFECYCLE.get(e['name'])
        if lc and not e.get('lifecycle'):
            e['lifecycle'] = {'field': lc[0], 'states': {}, 'final': [], 'actions': {a: {'from': fr, 'to': None} for a, fr in lc[1].items()}}
        if e['name'] in forms:
            e['action_forms'] = {**(e.get('action_forms') or {}), **forms[e['name']]}


def _guard(entity, op, body, user, row):
    """动作：按状态流转表检查当前状态（接口直接调也一样）；删除：草稿单据连明细一起删，已发布的不能删。"""
    from fastapi import HTTPException
    if op != 'delete':
        from ..schema_plm import LIFECYCLE
        lc = LIFECYCLE.get(entity)
        if row and lc and op in lc[1] and row.get(lc[0]) not in lc[1][op]:
            from ..schema import BY_NAME
            f = next((x for x in BY_NAME[entity].fields if x.name == lc[0]), None)
            cur = row.get(lc[0])
            lab = _tr((f.enum or {}).get(cur, cur)) if f is not None and f.enum else cur
            raise HTTPException(409, _tr('当前状态“{s}”不能执行这个操作', s=lab))
        return None
    if entity not in CASCADE or not row:
        return None
    from .. import db
    from ..schema import TABLES
    field, okst, kids = CASCADE[entity]
    if okst is not None and row.get(field) not in okst:
        raise HTTPException(400, _tr('已发布 / 已生效的不能删除，请用“作废”'))
    with db.engine.begin() as c:
        for ent, fk in kids:
            t = TABLES[ent]
            c.execute(t.delete().where(t.c[fk] == row['id']))
    return None


def _ai_action(entity):
    def fn(c, row, body, user):
        from . import ai_plm
        return {'msg': _tr('AI 分析完成'), 'text': ai_plm.analyze(c, entity, row)}
    return fn


def jobs():
    """后台作业（每 30 分钟）：认证资料到期、成分申报过期、研发项目进度与任务逾期。"""
    from .. import db
    from . import common as K, comply, proj
    with db.engine.begin() as c:
        if K.p(c, 'plm_jobs') != '1':
            return
        comply.jobs(c)
        proj.jobs(c)


def install(app):
    import asyncio
    import logging
    from .. import crud, schema
    from . import api, bom, comply, config, design, proj  # noqa: F401  （登记实体动作和钩子）
    from .ai_plm import FEATURE, FN
    log = logging.getLogger('mes.plm')
    app.include_router(api.router)
    for lst, fn in ((crud.SAVE_HOOKS, _on_save), (crud.GUARDS, _guard)):
        if fn not in lst:
            lst.append(fn)
    if _spec not in schema.SPEC_HOOKS:
        schema.SPEC_HOOKS.append(_spec)
    for ent in FN:
        crud.ACTIONS[(ent, 'ai')] = _ai_action(ent)
    from ..impl import reports
    for key, label, module, tf in DATASETS:
        reports.dataset(key, label, module, key, time=tf)
    from ..services import ai_switch
    if not any(f[0] == FEATURE[0] for f in ai_switch.FEATURES):
        ai_switch.FEATURES.append(FEATURE)
        ai_switch.LABEL[FEATURE[0]] = FEATURE[1]

    @app.on_event('startup')
    async def _plm_start():
        async def loop():
            await asyncio.sleep(160)
            while True:
                try:
                    await asyncio.to_thread(jobs)
                except Exception:   # noqa: BLE001
                    log.exception('plm jobs')
                await asyncio.sleep(1800)
        asyncio.create_task(loop())
