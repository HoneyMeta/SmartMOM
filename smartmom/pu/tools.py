"""列表右上角的工具按钮（通用页，走主数据的 /api/mdm/tool/<实体>/<键>）：批量核验证照、发送换证提醒、生成记分卡、按模板批量排期、批量提交付款申请。"""
from .. import db
from ..i18n import _tr
from ..mdm.common import tool
from ..schema import TABLES
from . import common as K

F_VERIFY = [{'name': 'supplier', 'label': '供应商（空 = 全部待核验）', 't': 'ref', 'ref': 'supplier'},
            {'name': 'result', 'label': '核验结论', 't': 'enum', 'enum': {'ok': '已核验', 'fail': '核验不通过'}, 'default': 'ok'}]
F_CARDS = [{'name': 'period', 'label': '考核期间', 'hint': '如 2026Q3、2026-10'},
           {'name': 'ptype', 'label': '周期类型', 't': 'enum', 'enum': {'month': '月度', 'quarter': '季度', 'half': '半年', 'year': '年度'}, 'default': 'quarter'}]
F_SCHED = [{'name': 'tpl', 'label': '评估模板', 't': 'ref', 'ref': 'pu_eval_tpl'}, {'name': 'period', 'label': '评估周期', 'hint': '如 2026'},
           {'name': 'etype', 'label': '评估类型', 't': 'enum', 'enum': {'annual': '年度评估', 'quarter': '季度评估', 'project': '专项评估'}, 'default': 'annual'},
           {'name': 'category', 'label': '供应商分类（空 = 全部）', 't': 'ref', 'ref': 'partner_category'}]


@tool('pu_cert', 'verify_all', '批量核验', form=F_VERIFY, perm='purchase.pu_cert.verify')
def verify_all(body, user):
    from . import master
    t = TABLES['pu_cert']
    with db.engine.begin() as c:
        conds = [t.c.status == 'active', t.c.verify == 'pending']
        if body.get('supplier'):
            conds.append(t.c.supplier == int(body['supplier']))
        rows = db.rows(c, 'pu_cert', *conds)
        for x in rows:
            master._cert_verify(c, x, {'result': body.get('result') or 'ok'}, user)
    return {'msg': _tr('已核验 {n} 张证照', n=len(rows))}


@tool('pu_cert', 'remind_due', '发送换证提醒', perm='purchase.pu_cert.remind')
def remind_due(body, user):
    from . import report
    with db.engine.begin() as c:
        n = report.remind_all(c, only_due=False)
    return {'msg': _tr('已发送换证提醒 {n} 件', n=n)}


@tool('supplier_perf', 'pu_gen', '生成记分卡', form=F_CARDS, perm='qms.supplier_perf.update')
def gen_cards(body, user):
    from . import perf
    with db.engine.begin() as c:
        rows = perf.gen_scorecards(c, body.get('period') or K.cur_quarter(), body.get('ptype') or 'quarter')
    return {'msg': _tr('已生成 {n} 张记分卡', n=len(rows))}


@tool('pu_eval', 'schedule', '按模板批量排期', form=F_SCHED, perm='purchase.pu_eval.create')
def schedule(body, user):
    from . import perf
    with db.engine.begin() as c:
        n = perf.schedule(c, body, user)
    return {'msg': _tr('已排期 {n} 张评估记录', n=n)}


@tool('pu_pay_req', 'submit_all', '批量提交审批', perm='purchase.pu_pay_req.submit')
def submit_all(body, user):
    from ..crud import ACTIONS, run_action
    n, bad = 0, []
    with db.engine.begin() as c:
        for r in db.rows(c, 'pu_pay_req', TABLES['pu_pay_req'].c.status == 'draft'):
            try:
                with c.begin_nested():
                    run_action(c, 'pu_pay_req', r, 'submit', {}, user, ACTIONS[('pu_pay_req', 'submit')])
                n += 1
            except Exception as ex:   # noqa: BLE001
                bad.append(f"{r['code']}: {getattr(ex, 'detail', ex)}")
    return {'msg': _tr('已提交 {n} 张', n=n) + (_tr('；{m} 张没提交：{v}', m=len(bad), v=_tr('；').join(bad[:3])) if bad else '')}


# ───────── 数据导入（系统 › 数据导入）：表头按字段中文名，引用按编码 / 名称匹配；写入后跑本模块的保存钩子（派生字段） ─────────
IMPORT_GROUP = '采购与供应商'
IMPORT_ENTITIES = [('pu_site', 120, ('code',)), ('pu_contact', 121, ('code',)), ('pu_cert_type', 122, ('code',)), ('pu_cert', 123, ('code',)),
                   ('pu_cat_supply', 124, ('code',)), ('pu_buyer', 125, ('code',)), ('pu_doc_type', 126, ('code',)), ('pu_price_line', 127, ('pl', 'material', 'moq')),
                   ('pu_quote_line', 128, ('quote', 'material')), ('pu_tolerance', 129, ('code',)), ('pu_kpi', 130, ('code',))]


def _hooked_write(ctx, values, existing):
    from .. import crud
    from ..impl.importer import default_write
    imp = ctx.imp
    res = default_write(ctx, values, existing)
    if res == 'skip':
        return res
    rid = existing['id'] if existing else None
    if rid is None:
        t = TABLES[imp.entity]
        q = t.select()
        for k in imp.keys:
            if values.get(k) is not None:
                q = q.where(t.c[k] == values[k])
        r = ctx.conn.execute(q.order_by(t.c.id.desc()).limit(1)).mappings().first()
        rid = r['id'] if r else None
    if rid:
        for h in crud.SAVE_HOOKS:
            h(ctx.conn, imp.entity, rid, getattr(ctx, 'user', None), 'update' if existing else 'create')
    return res


def register_importers():
    from ..impl.importer import REGISTRY, Importer, register
    from ..schema import BY_NAME
    for ent, order, keys in IMPORT_ENTITIES:
        if ent in REGISTRY or ent not in BY_NAME:
            continue
        register(Importer(key=ent, label=BY_NAME[ent].label, entity=ent, keys=keys, order=order, group=IMPORT_GROUP, write=_hooked_write))
