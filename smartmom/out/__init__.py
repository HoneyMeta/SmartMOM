"""委外管理（out；说明见 docs/dev/out.md）。

  common.py  参数、供应商、供应商库存记账（台账 + 流水 + 委外仓库存同步）、价目表取价、资格校验
  docs.py    用料清单、发料 / 补料 / 退料、委外入库（检验 → 入库 → 倒冲）、不良品处置、委外退货、返工委外、订单变更；委外单补的动作
  ledger.py  损耗台账、超耗扣款（双人复核）、委外结算（→ 应付 / 供应商发票）、供应商库存对账与账龄
  track.py   进度跟踪、逾期催货、齐套分析、委外需求（MRP 建议）、可委外物料资格、委外价目表
  ai_out.py  AI 分析（规则版 + 大模型版）
  api.py     工作台 / 报表 / 参数接口
  seed_out.py 演示数据
install(app) 在 app.build_app() 里调用一次。
"""
from ..i18n import _tr

# 报表数据集（报表设计器 / 报表中心 / 预警规则的指标源）
DATASETS = (('os_receipt', '委外入库', '委外加工', 'receipt_date'), ('os_loss', '委外损耗台账', '委外加工', 'calc_at'), ('os_settle', '委外结算单', '委外加工', 'settle_date'),
            ('os_stock', '供应商库存', '委外加工', 'last_txn'), ('os_progress', '委外进度', '委外加工', 'doc_date'), ('outsource_order', '委外单', '委外加工', 'created_at'))


def _on_save(c, entity, rid, user, op):
    from . import docs
    for fn in docs.ON_SAVE.get(entity, ()):
        fn(c, rid, user, op)


def _spec(out):
    from ..schema_out import ACTION_FORMS, LIFECYCLE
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


def _rules():
    try:
        from .. import docflow
    except ImportError:     # 没有单据转换模块时只是没有“下推”按钮
        return
    R = docflow.rule
    R('OS-BOM', '委外单 → 委外用料清单', source='outsource_order', target='os_bom', head={'order': '@id', 'product': 'material', 'qty': 'qty', 'process': 'process'},
      botp='BOTP-31')
    R('OS-ISS', '委外单 → 委外发料单', source='outsource_order', target='os_issue', head={'order': '@id', 'kind': ('=', 'issue')}, multi=True)
    R('OS-RCV', '委外单 → 委外入库', source='outsource_order', target='os_receipt', head={'order': '@id', 'warehouse': 'warehouse'}, multi=True, botp='BOTP-09')
    R('OS-PRG', '委外单 → 委外进度跟踪', source='outsource_order', target='os_progress', head={'order': '@id', 'priority': 'priority', 'plan_start': 'plan_start'})
    R('OS-SUP', '委外入库 → 委外补料', source='os_receipt', target='os_issue', head={'order': 'order', 'receipt': '@id', 'kind': ('=', 'supplement'), 'resp': ('=', 'supplier')},
      multi=True, botp='BOTP-44')
    R('OS-DSP', '委外入库 → 不良品处置', source='os_receipt', target='os_dispose', head={'receipt': '@id', 'order': 'order', 'qty_ng': 'qty_ng', 'insp_record': 'insp_record'},
      multi=True, botp='BOTP-33')
    R('OS-RET', '不良品处置 → 委外退货', source='os_dispose', target='os_return', head={'dispose': '@id', 'receipt': 'receipt', 'order': 'order', 'material': 'material',
                                                                                   'defect': 'defect'}, multi=True, botp='BOTP-14')
    R('OS-RWK', '不良品处置 → 返工委外', source='os_dispose', target='os_rework', head={'dispose': '@id', 'receipt': 'receipt', 'order': 'order', 'material': 'material',
                                                                                    'supplier': 'supplier', 'qty': 'qty_rework'}, multi=True)


# 删除单据表头时一起删掉的明细（只在还没生效的状态）：实体 → (状态字段, 允许删除的状态 | None = 任何状态, [(明细实体, 外键)])
CASCADE = {
    'os_bom': ('status', ('draft', 'void'), [('os_bom_line', 'bom')]),
    'os_issue': ('status', ('draft', 'void'), [('os_issue_line', 'issue')]),
    'os_receipt': ('status', ('draft', 'inspecting', 'void'), [('os_receipt_line', 'receipt'), ('os_receipt_use', 'receipt')]),
    'os_dispose': ('status', ('draft', 'void'), [('os_dispose_line', 'dispose')]),
    'os_return': ('status', ('draft', 'void'), [('os_return_line', 'ret')]),
    'os_price': ('status', ('draft',), [('os_price_tier', 'price')]),
    'os_qualify': ('status', ('draft', 'revoked'), [('os_qualify_sup', 'qualify')]),
    'os_settle': ('status', ('draft', 'void'), [('os_settle_line', 'settle')]),
    'os_progress': ('biz_status', None, [('os_progress_op', 'progress')]),
    'os_chase': ('chase_status', None, [('os_chase_log', 'chase')]),
}


def _guard(entity, op, body, user, row):
    """通用删除：草稿单据连明细一起删；已生效的不能删（作废）。"""
    if op != 'delete' or entity not in CASCADE or not row:
        return None
    from fastapi import HTTPException
    from .. import db
    from ..schema import TABLES
    field, okst, kids = CASCADE[entity]
    if okst is not None and row.get(field) not in okst:
        raise HTTPException(400, _tr('已生效的单据不能删除，请用“作废”'))
    with db.engine.begin() as c:
        for ent, fk in kids:
            t = TABLES[ent]
            c.execute(t.delete().where(t.c[fk] == row['id']))
    return None


def _ai_action(entity):
    def fn(c, row, body, user):
        from . import ai_out
        txt = ai_out.analyze(c, entity, row)
        return {'msg': _tr('AI 分析完成'), 'text': txt}
    return fn


def jobs():
    """后台作业（每 10 分钟）：催货预警、资格 / 价目到期、供应商库存账龄与对账提醒。"""
    from datetime import timedelta
    from .. import db
    from . import common as K, track
    with db.engine.begin() as c:
        if K.p(c, 'os_jobs') != '1':
            return
        track.refresh_chase(c)
        track.qualify_job(c)
        track.price_job(c)
        days = K.pf(c, 'os_recon_days')
        due = db.clock.now() - timedelta(days=days)
        late = [s for s in db.rows(c, 'os_stock') if (s['balance'] or 0) > 0 and s['recon_status'] in ('pending', 'confirmed', 'archived')
                and (s['recon_at'] is None or s['recon_at'] < due) and s['first_issue'] and (K.today() - s['first_issue']).days >= days]
        flag = db.setting(c, 'os_recon_notified') or ''
        if late and flag != K.today().isoformat():
            K.notify(c, _tr('供应商库存待对账：{n} 条', n=len(late)), ', '.join(sorted({s['supplier'] for s in late}))[:500], role='buyer', link='/e/os_stock')
            db.set_setting(c, 'os_recon_notified', K.today().isoformat(), _tr('委外：今天已提醒对账'))
        for s in db.rows(c, 'os_stock'):
            if (s['balance'] or 0) > 0:
                K.refresh_age(c, s['id'])


def install(app):
    import asyncio
    import logging
    from .. import crud, schema
    from . import api, docs, ledger, track  # noqa: F401  （登记实体动作和钩子）
    from .ai_out import FEATURE, KINDS
    log = logging.getLogger('mes.out')
    app.include_router(api.router)
    docs.ON_SAVE.setdefault('os_settle', [])
    if ledger._settle_saved not in docs.ON_SAVE['os_settle']:
        docs.ON_SAVE['os_settle'].append(ledger._settle_saved)
    for lst, fn in ((crud.SAVE_HOOKS, _on_save), (crud.ACTION_HOOKS, ledger.on_invoice_void), (crud.GUARDS, _guard)):
        if fn not in lst:
            lst.append(fn)
    if _spec not in schema.SPEC_HOOKS:
        schema.SPEC_HOOKS.append(_spec)
    for ent in KINDS:
        crud.ACTIONS[(ent, 'ai')] = _ai_action(ent)
    _rules()
    from ..impl import reports
    for key, label, module, tf in DATASETS:
        reports.dataset(key, label, module, key, time=tf)
    from ..services import ai_switch
    if not any(f[0] == FEATURE[0] for f in ai_switch.FEATURES):
        ai_switch.FEATURES.append(FEATURE)
        ai_switch.LABEL[FEATURE[0]] = FEATURE[1]
    ledger.install_erp()

    @app.on_event('startup')
    async def _out_start():
        async def loop():
            await asyncio.sleep(90)
            while True:
                try:
                    await asyncio.to_thread(jobs)
                except Exception:   # noqa: BLE001
                    log.exception('out jobs')
                await asyncio.sleep(600)
        asyncio.create_task(loop())
