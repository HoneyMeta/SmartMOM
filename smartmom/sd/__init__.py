"""客户与销售（sd；说明见 docs/dev/sd.md）。

  common.py   参数、取数小工具、经营档案 / 伙伴功能 / 默认地址、在库与预留、通知
  crm.py      客户经营档案评估（生命周期 / 分级 / 业绩）、地址与伙伴功能默认、证照、黑名单、价格策略；接入内置 ERP（取价、订单保存前、订单确认、发货过账、信用）
  credit.py   信用占用口径、额度（正式 + 临时）、逾期、信用检查规则与信用政策、冻结 / 解冻 / 临时额度
  orders.py   库存预留、可承诺量、客户确认、订单变更 / 取消申请、签收回单、补发订单、交期预警
  quote.py    询价、价格 BOM、模拟报价、报价版本与成本测算、销售合同与回款计划
  service.py  投诉策略与超时升级、对账收款策略与催收、证照到期
  ai_sd.py    AI 分析（规则版 + 大模型版）
  api.py      销售工作台接口
  seed_sd.py  演示数据
install(app) 在 app.build_app() 里调用一次。
"""
from ..i18n import _tr

DATASETS = (('sd_cust_profile', '客户经营档案', '销售管理', 'calc_at'), ('sd_credit', '信用额度', '销售管理', 'eval_at'), ('sd_inquiry', '客户询价', '销售管理', 'inquiry_date'),
            ('sd_contract', '销售合同', '销售管理', 'sign_date'), ('sd_pod', '签收回单', '销售管理', 'sign_date'), ('sd_dunning_log', '催收记录', '销售管理', 'time'),
            ('sd_reserve', '库存预留', '销售管理', 'expires'))
# 删除时连明细一起删（只在还没生效的状态）：实体 → (状态字段, 允许删除的状态 | None = 任何状态, [(明细实体, 外键)])
CASCADE = {'sd_price_bom': ('status', ('draft', 'void'), [('sd_price_bom_line', 'pbom')]), 'sd_quote_sim': ('code', None, [('sd_quote_sim_line', 'sim')]),
           'sd_contract': ('status', ('draft', 'terminated'), [('sd_contract_line', 'contract'), ('sd_pay_plan', 'contract')]),
           'sd_reissue': ('status', ('draft', 'void'), [('sd_reissue_line', 'reissue')]), 'sd_reserve': ('status', ('released', 'expired', 'consumed'), []),
           'sd_order_change': ('status', ('draft', 'rejected'), [])}


def _on_save(c, entity, rid, user, op):
    from . import crm
    for fn in crm.ON_SAVE.get(entity, ()):
        fn(c, rid, user, op)


def _spec(out):
    from ..schema_sd import ACTION_FORMS, LIFECYCLE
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
    """动作：按状态流转表检查当前状态（接口直接调也一样）；删除：草稿单据连明细一起删，已生效的不能删。"""
    from fastapi import HTTPException
    if op != 'delete':
        from ..schema_sd import LIFECYCLE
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
        raise HTTPException(400, _tr('已生效的单据不能删除，请用“作废 / 释放 / 终止”'))
    with db.engine.begin() as c:
        for ent, fk in kids:
            t = TABLES[ent]
            c.execute(t.delete().where(t.c[fk] == row['id']))
    return None


def _ai_action(entity):
    def fn(c, row, body, user):
        from . import ai_sd
        return {'msg': _tr('AI 分析完成'), 'text': ai_sd.analyze(c, entity, row)}
    return fn


def jobs():
    """后台作业（每 30 分钟）：证照到期、信用重算、催收、预留到期、投诉超时、合同执行；每天一次：客户评估、交期预警。"""
    from .. import db
    from . import common as K, credit, crm, orders, quote, service
    with db.engine.begin() as c:
        if K.p(c, 'sd_jobs') != '1':
            return
        service.cert_job(c)
        credit.recalc_all(c)
        service.dunning(c)
        orders.expire_reserves(c)
        service.complaint_timeouts(c)
        quote.refresh_all(c)
        if db.setting(c, 'sd_daily') != K.today().isoformat():
            crm.evaluate_all(c)
            due = orders.due_warnings(c)
            if due:
                K.notify(c, _tr('交期预警：{n} 行订单备货不够', n=len(due)), '\n'.join(f"{d['code']} #{d['seq']} {K.mat_label(c, d['material'])} {d['due']}: {d['have']:g}/{d['left']:g}"
                                                                          for d in due[:20]), role='sales', link='/sales/workbench', level='warn')
            db.set_setting(c, 'sd_daily', K.today().isoformat(), _tr('销售：今天的日作业已跑'))


def install(app):
    import asyncio
    import logging
    from .. import crud, schema
    from ..erp import core as _core, sales as _sales  # noqa: F401  （先登记内置 ERP 的动作，再包装）
    from . import api, credit, crm, orders, quote, service  # noqa: F401  （登记实体动作和钩子）
    from .ai_sd import FEATURE, FN
    log = logging.getLogger('mes.sd')
    app.include_router(api.router)
    for lst, fn in ((crud.SAVE_HOOKS, _on_save), (crud.GUARDS, _guard), (crud.ACTION_HOOKS, quote.on_quote_action)):
        if fn not in lst:
            lst.append(fn)
    if _spec not in schema.SPEC_HOOKS:
        schema.SPEC_HOOKS.append(_spec)
    for ent in FN:
        crud.ACTIONS[(ent, 'ai')] = _ai_action(ent)
    crm.wrap_price()
    crm.wrap_before_so()
    crm.wrap_actions()
    from ..impl import reports
    for key, label, module, tf in DATASETS:
        reports.dataset(key, label, module, key, time=tf)
    from ..services import ai_switch
    if not any(f[0] == FEATURE[0] for f in ai_switch.FEATURES):
        ai_switch.FEATURES.append(FEATURE)
        ai_switch.LABEL[FEATURE[0]] = FEATURE[1]

    @app.on_event('startup')
    async def _sd_start():
        async def loop():
            await asyncio.sleep(150)
            while True:
                try:
                    await asyncio.to_thread(jobs)
                except Exception:   # noqa: BLE001
                    log.exception('sd jobs')
                await asyncio.sleep(1800)
        asyncio.create_task(loop())
