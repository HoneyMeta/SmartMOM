"""采购与供应商（pu；说明见 docs/dev/pu.md）。

  common.py   参数、取数小工具、保存钩子登记、通知（站内 + 供应商联系人）、供应商冻结状态（冻结单 / 黑名单 / 主数据冻结）、审批限额
  master.py   地点与地址、联系人、银行账户核验、证照类型与资质证照、供货品类认可、采购员与职责、单据类型、分类与分级、组织与采购组
  risk.py     准入申请、现场稽核（质量的审核计划）、冻结与解冻、黑名单
  source.py   询价、供应商报价、询比价、采购价目表、采购合同、变更管理
  execute.py  到货通知、容差策略、付款申请、催货
  perf.py     评估模板、评估记录、绩效指标与记分卡（质量的供应商绩效）、特殊运费、分级与调级
  erpx.py     接入内置 ERP（取价、订单保存 / 审批、收货、发票、付款、凭证的包装）
  flows_pu.py 单据转换规则（docflow）
  report.py   工作台取数：总览、仪表板、资质合规看板、支出 / 价差 / 交付 / 价格趋势、订单跟踪、对账开票状态、报表中心与订阅
  ai_pu.py    AI 分析（规则版 + 大模型版）
  api.py      /api/pu/*
  seed_pu.py  标准预置 + 演示数据
install(app) 在 app.build_app() 里调用一次。
"""
from ..i18n import _tr

DATASETS = (('pu_onboard', '准入申请', '采购管理', 'apply_date'), ('pu_cert', '资质证照', '采购管理', 'valid_to'), ('pu_rfq', '询价单', '采购管理', 'rfq_date'),
            ('pu_quote', '供应商报价', '采购管理', 'quote_date'), ('pu_compare', '询比价', '采购管理', 'cmp_date'), ('pu_contract', '采购合同', '采购管理', 'sign_date'),
            ('pu_price_list', '采购价目表', '采购管理', 'valid_from'), ('pu_asn', '到货通知', '采购管理', 'ship_date'), ('pu_pay_req', '付款申请', '采购管理', 'apply_date'),
            ('pu_eval', '评估记录', '采购管理', 'eval_date'), ('pu_grade_change', '分级与调级', '采购管理', 'eff_date'), ('pu_freeze', '冻结与解冻', '采购管理', 'eff_date'),
            ('pu_blacklist', '黑名单', '采购管理', 'eff_date'), ('pu_change', '采购变更', '采购管理', 'apply_time'))
# 删除时连明细一起删（只在还没生效的状态）：实体 → (状态字段, 允许删除的状态 | None = 任何状态, [(明细实体, 外键)])
CASCADE = {
    'pu_site': ('code', None, [('pu_site_day', 'site')]),
    'pu_onboard': ('status', ('draft', 'rejected', 'void'), [('pu_onboard_item', 'onboard')]),
    'pu_cert_type': ('code', None, [('pu_cert_type_cat', 'ctype')]),
    'pu_rfq': ('status', ('draft', 'failed'), [('pu_rfq_line', 'rfq'), ('pu_rfq_sup', 'rfq')]),
    'pu_quote': ('status', ('draft', 'void'), [('pu_quote_line', 'quote')]),
    'pu_compare': ('status', ('pending', 'abandoned', 'rebid'), [('pu_compare_line', 'cmp')]),
    'pu_price_list': ('status', ('draft', 'void'), [('pu_price_line', 'pl')]),
    'pu_contract': ('status', ('draft', 'terminated'), [('pu_contract_line', 'contract')]),
    'pu_change': ('status', ('draft', 'rejected'), [('pu_change_line', 'chg')]),
    'pu_asn': ('status', ('draft', 'void'), [('pu_asn_line', 'asn')]),
    'pu_pay_req': ('status', ('draft', 'void'), [('pu_pay_req_line', 'pay_req')]),
    'pu_eval_tpl': ('code', None, [('pu_eval_tpl_item', 'tpl')]),
    'pu_eval': ('status', ('draft', 'void'), [('pu_eval_line', 'eval')]),
    'pu_grade_change': ('status', ('draft', 'withdrawn', 'rejected'), [('pu_grade_change_line', 'gc')]),
    'pu_freeze': ('status', ('draft', 'void'), [('pu_freeze_line', 'freeze')]),
    'pu_blacklist': ('stage', ('draft', 'withdrawn'), [('pu_blacklist_log', 'bl')]),
    'bank_account': ('account_no', None, [('pu_bank_check', 'account')]),
}


# 明细实体 → 指向表头的字段（新建时没填行号就按 10、20 … 续上）
LINE_FK = {'pu_site_day': 'site', 'pu_bank_check': 'account', 'pu_onboard_item': 'onboard', 'pu_cert_type_cat': 'ctype', 'pu_rfq_line': 'rfq', 'pu_quote_line': 'quote',
           'pu_compare_line': 'cmp', 'pu_price_line': 'pl', 'pu_contract_line': 'contract', 'pu_change_line': 'chg', 'pu_asn_line': 'asn', 'pu_pay_req_line': 'pay_req',
           'pu_eval_tpl_item': 'tpl', 'pu_eval_line': 'eval', 'pu_grade_change_line': 'gc', 'pu_freeze_line': 'freeze'}


def _on_save(c, entity, rid, user, op):
    from . import common
    if op == 'create' and entity in LINE_FK:
        from .. import db
        r = db.get(c, entity, rid)
        if r and r.get('seq') in (None, 0) and r.get(LINE_FK[entity]):
            db.update(c, entity, rid, {'seq': common.next_seq(c, entity, LINE_FK[entity], r[LINE_FK[entity]])}, raw=True)
    for fn in common.ON_SAVE.get(entity, ()):
        if getattr(fn, 'with_entity', False):
            fn(c, entity, rid, user, op)
        else:
            fn(c, rid, user, op)


def _spec(out):
    """/api/meta：页签、默认表单分组、动作可用状态（lifecycle）、动作参数表单（action_forms）。"""
    from ..schema_pu import ACTION_FORMS, EXT_LIFECYCLE, FORMS, LIFECYCLE, TABS
    forms = {}
    for k, v in ACTION_FORMS.items():
        ent, act = k.split('.', 1)
        forms.setdefault(ent, {})[act] = [{**f, 'label': _tr(f['label']), **({'enum': {a: _tr(b) for a, b in f['enum'].items()}} if f.get('enum') else {})} for f in v]
    for e in out:
        n = e['name']
        tabs = TABS.get(n)
        if n == 'qms_audit' and e.get('tabs'):          # 质量自己定了页签就不覆盖
            tabs = None
        if tabs:
            e['tabs'] = [{'key': k, 'label': _tr(lab), **({'filter': x['filter']} if x.get('filter') else {}), **({'view': x['view']} if x.get('view') else {})}
                         for k, lab, x in tabs]
        groups = FORMS.get(n)
        if groups and not (e.get('form') or {}).get('groups'):
            e['form'] = {**(e.get('form') or {}), 'groups': [{'title': _tr(t), 'fields': fs} for t, fs in groups]}
        lc = LIFECYCLE.get(n)
        if lc:
            life = e.get('lifecycle') or {'field': lc[0], 'states': {}, 'final': [], 'actions': {}}
            for a, fr in lc[1].items():
                life['actions'][a] = {'from': fr, 'to': None, 'field': lc[0]}
            e['lifecycle'] = life
        if n in EXT_LIFECYCLE:
            life = e.get('lifecycle') or {'field': next(iter(EXT_LIFECYCLE[n].values()))[0], 'states': {}, 'final': [], 'actions': {}}
            for a, (fld, fr) in EXT_LIFECYCLE[n].items():
                life.setdefault('actions', {})[a] = {'from': fr, 'to': None, 'field': fld}
            e['lifecycle'] = life
        if n in forms:
            e['action_forms'] = {**(e.get('action_forms') or {}), **forms[n]}


def _state_check(entity, op, row):
    from fastapi import HTTPException
    from ..schema_pu import EXT_LIFECYCLE, LIFECYCLE
    lc = LIFECYCLE.get(entity)
    fld, allowed = None, None
    if lc and op in lc[1]:
        fld, allowed = lc[0], lc[1][op]
    elif op in EXT_LIFECYCLE.get(entity, {}):
        fld, allowed = EXT_LIFECYCLE[entity][op]
    if fld is None or row is None or row.get(fld) in allowed:
        return
    from ..schema import BY_NAME
    f = next((x for x in BY_NAME[entity].fields if x.name == fld), None)
    cur = row.get(fld)
    lab = _tr((f.enum or {}).get(cur, cur)) if f is not None and f.enum else cur
    raise HTTPException(409, _tr('当前状态“{s}”不能执行这个操作', s=lab))


def _guard(entity, op, body, user, row):
    """动作：按状态流转表检查（接口直接调也拦）；删除：草稿单据连明细一起删、已生效的不能删；供应商：和生效中的黑名单同名 / 同税号拦下；
    通用接口新建付款单：供应商付款冻结拦下。"""
    from fastapi import HTTPException
    from .. import db
    if op not in ('create', 'update', 'delete'):
        _state_check(entity, op, row)
        return None
    if entity == 'supplier' and op in ('create', 'update') and body and (body.get('name') or body.get('tax_no')):
        from . import risk
        with db.engine.connect() as c:
            hit = risk.blacklist_hit(c, body.get('name'), body.get('tax_no'), exclude=(row or {}).get('id'))
        if hit:
            raise HTTPException(409, _tr('和黑名单 {b} 的供应商 {s} 同名或同税号，不能建档', b=hit[0]['code'], s=hit[1].get('name') or ''), headers={'X-Gate': 'pu_blacklist'})
    if entity == 'ap_payment' and op == 'create' and body and body.get('supplier'):
        from . import common as K
        with db.engine.connect() as c:
            K.check_step(c, int(body['supplier']), 'payment')
    if op != 'delete' or entity not in CASCADE or not row:
        return None
    from ..schema import TABLES
    field, okst, kids = CASCADE[entity]
    if okst is not None and row.get(field) not in okst:
        raise HTTPException(400, _tr('已生效的单据不能删除，请用“作废 / 撤回 / 终止”'))
    with db.engine.begin() as c:
        for ent, fk in kids:
            t = TABLES[ent]
            c.execute(t.delete().where(t.c[fk] == row['id']))
    return None


def _on_action(c, entity, row, act, body, user, res):
    from . import execute, risk
    risk.on_audit_action(c, entity, row, act, body, user, res)
    execute.after_receipt(c, entity, row, act, body, user, res)
    if entity == 'purchase_req' and act == 'approve':
        _req_head(c, row['id'])


def _req_head(c, rid=None):
    """请购单当“询价来源行”：已批准的请购 pu_head = 本单 id（单据转换按它找行）；不是已批准的清掉。"""
    import sqlalchemy as sa
    from .. import db
    from ..schema import TABLES
    t = TABLES['purchase_req']
    cond = (t.c.id == rid) if rid else sa.true()
    c.execute(t.update().where(cond & (t.c.status == 'approved') & t.c.pu_head.is_(None)).values(pu_head=t.c.id))
    c.execute(t.update().where(cond & (t.c.status.notin_(('approved', 'ordered'))) & t.c.pu_head.isnot(None)).values(pu_head=None))
    _ = db


def _ai_action(entity):
    def fn(c, row, body, user):
        from . import ai_pu
        return {'msg': _tr('AI 分析完成'), 'text': ai_pu.analyze(c, entity, row)}
    return fn


def run_jobs(force=False) -> dict:
    """后台作业：请购询价来源、证照到期与自动冻结、冻结生效 / 到期自动解冻、询价截止、价目表 / 合同到期、付款逾期、调级生效、订阅推送。"""
    from .. import db
    from . import common as K, execute, master, perf, report, risk, source
    res = {}
    with db.engine.begin() as c:
        if not force and K.p(c, 'pu_jobs') != '1':
            return {}
        _req_head(c)
        res['certs'] = master.cert_job(c)
        res['freeze'] = risk.freeze_job(c)
        source.rfq_job(c)
        source.pl_job(c)
        source.contract_job(c)
        execute.pay_job(c)
        res['grades'] = perf.grade_job(c)
        res['subs'] = report.sub_job(c)
        for s in db.rows(c, 'supplier'):
            K.refresh_supplier(c, s['id'])
    return res


def setup():
    """登记实体动作、保存 / 删除 / 动作钩子、守卫、/api/meta 说明、内置 ERP 包装、报表数据集、AI 开关（可重复调；不需要 app，演示数据在建 app 之前也调它）。"""
    from .. import crud, schema
    from ..erp import core as _core, finance as _fin, purchase as _pur  # noqa: F401  （先登记内置 ERP 的动作和钩子，再包装）
    from . import erpx, execute, flows_pu, master, perf, report, risk, source, tools  # noqa: F401  （登记实体动作和钩子）
    from .ai_pu import FEATURE, FN
    for lst, fn in ((crud.SAVE_HOOKS, _on_save), (crud.SAVE_HOOKS, erpx.line_hook), (crud.GUARDS, _guard), (crud.ACTION_HOOKS, _on_action)):
        if fn not in lst:
            lst.append(fn)
    if _spec not in schema.SPEC_HOOKS:
        schema.SPEC_HOOKS.append(_spec)
    for ent in FN:
        if ent == 'supplier_perf':
            crud.ACTIONS[(ent, 'pu_ai')] = _ai_action(ent)
        else:
            crud.ACTIONS[(ent, 'ai')] = _ai_action(ent)
    erpx.install()
    tools.register_importers()
    from ..impl import reports
    for key, label, module, tf in DATASETS:
        reports.dataset(key, label, module, key, time=tf)
    from ..services import ai_switch
    if not any(f[0] == FEATURE[0] for f in ai_switch.FEATURES):
        ai_switch.FEATURES.append(FEATURE)
        ai_switch.LABEL[FEATURE[0]] = FEATURE[1]


def install(app):
    import asyncio
    import logging
    from . import api
    log = logging.getLogger('mes.pu')
    setup()
    app.include_router(api.router)

    @app.on_event('startup')
    async def _pu_start():
        from .. import db
        from . import seed_pu
        try:
            with db.engine.begin() as c:
                seed_pu.presets(c)
        except Exception:      # noqa: BLE001
            log.exception('pu presets')

        async def loop():
            await asyncio.sleep(120)
            while True:
                try:
                    await asyncio.to_thread(run_jobs)
                except Exception:   # noqa: BLE001
                    log.exception('pu jobs')
                await asyncio.sleep(900)
        asyncio.create_task(loop())
