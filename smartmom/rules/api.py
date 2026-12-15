"""流程与规则接口：函数目录、公式试算、规则目录（全部规则一张表）、生命周期目录。"""
import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException

from .. import db, perms
from ..auth import principal
from ..i18n import _tr
from ..secretfields import HASH_FIELDS
from . import formula as FX

router = APIRouter()


@router.get('/api/rules/functions')
def functions(user=Depends(principal)):
    return {'items': FX.catalog()}


@router.post('/api/rules/formula/test')
def formula_test(body: dict = Body(...), user=Depends(principal)):
    """试算：expression + 可选 entity / record_id（取这条记录做上下文）/ vars（额外变量）。"""
    from ..schema import BY_NAME
    expr = body.get('expression') or ''
    entity, rid = body.get('entity') or None, body.get('record_id')
    with db.engine.connect() as c:
        rec = {}
        if entity:
            if entity not in BY_NAME:
                raise HTTPException(400, _tr('没有这个实体：{e}', e=entity))
            perms.check(user, perms.entity_perm(entity, 'read'))
            if rid:
                rec = db.get(c, entity, int(rid)) or {}
                if not rec:
                    raise HTTPException(404, _tr('记录不存在'))
        try:
            v = FX.evaluate(expr, rec=rec, entity=entity, vars=body.get('vars') or {}, c=c, user=user)
        except FX.FormulaError as ex:
            return {'ok': False, 'error': str(ex), 'refs': FX.refs(expr)}
    return {'ok': True, 'value': db.jsonable(v) if not isinstance(v, list) else [db.jsonable(x) for x in v], 'type': type(v).__name__, 'refs': FX.refs(expr)}


@router.get('/api/rules/fields')
def fields(entity: str, user=Depends(principal)):
    """编辑器的字段面板：实体字段 + 引用字段可下钻的一层 + 明细列（lines.x）。"""
    from ..schema import BY_NAME
    e = BY_NAME.get(entity)
    if not e:
        raise HTTPException(404, _tr('没有这个实体：{e}', e=entity))
    out = [{'name': f.name, 'label': _tr(f.label), 't': f.t, 'ref': f.ref} for f in e.fields if f.name not in HASH_FIELDS]
    if e.children:
        ch = BY_NAME.get(e.children[0][0])
        if ch:
            out += [{'name': 'lines.' + f.name, 'label': _tr(ch.label) + ' · ' + _tr(f.label), 't': 'list'} for f in ch.fields if f.t in ('int', 'float', 'str', 'enum', 'ref', 'date')]
    return {'items': out, 'label': _tr(e.label)}


def _lab(entity):
    from ..schema import BY_NAME
    e = BY_NAME.get(entity or '')
    return _tr(e.label) if e else (entity or '')


@router.get('/api/rules/catalog')
def catalog(user=Depends(principal)):
    """规则目录：校验规则、默认值矩阵、预警规则、SLA、单据转换规则、审批流程、一句话自动化，统一成一张表。
    kind：check 编码与校验 / alert 预警 / flow 单据流转 / other 其他。"""
    from .. import docflow
    from ..schema import TABLES
    from ..schema_rules import CMP, LEVEL, RULE_ST, TRIGGER
    out = []
    with db.engine.connect() as c:
        for r in db.rows(c, 'validation_rule'):
            out.append({'kind': 'check', 'code': r['code'], 'name': r['name'], 'type': _tr('校验规则'), 'object': _lab(r['entity']), 'scope': r.get('domain') or '',
                        'trigger': _tr(TRIGGER.get(r['trigger'], r['trigger'])) + (f" · {r['action']}" if r.get('action') else ''), 'cond': r['expression'],
                        'action': _tr(LEVEL.get(r['level'], r['level'])), 'priority': 1 if r['level'] == 'error' else 2, 'page': f"/e/validation_rule?id={r['id']}",
                        'status': _tr(RULE_ST.get(r['status'], r['status']))})
        for r in db.rows(c, 'default_matrix'):
            out.append({'kind': 'check', 'code': r['code'], 'name': r['name'], 'type': _tr('字段默认值'), 'object': _lab(r['entity']), 'scope': r['field'],
                        'trigger': _tr('新建时'), 'cond': ' × '.join(x for x in (r.get('row_field'), r.get('col_field')) if x), 'action': _tr('填默认值'),
                        'priority': 3, 'page': f"/e/default_matrix?id={r['id']}", 'status': _tr(RULE_ST.get(r['status'], r['status']))})
        for r in db.rows(c, 'alert_rule'):
            out.append({'kind': 'alert', 'code': r['code'], 'name': r['name'], 'type': _tr('预警规则'), 'object': r['dataset'], 'scope': r.get('group_by') or _tr('整体'),
                        'trigger': _tr('每 {m} 分钟', m=r.get('interval_min') or 15),
                        'cond': f"{r.get('agg')}({r.get('measure') or '*'}) {r.get('compare')} {r.get('threshold')} × {r.get('periods') or 1}",
                        'action': _tr('通知 {w}', w=r.get('notify_role') or r.get('notify_user') or ''), 'priority': {'critical': 1, 'warn': 2}.get(r.get('level'), 3),
                        'page': f"/e/alert_rule?id={r['id']}", 'status': _tr(RULE_ST.get(r['status'], r['status']))})
        for r in db.rows(c, 'sla_rule'):
            out.append({'kind': 'alert', 'code': r['code'], 'name': r['name'], 'type': 'SLA', 'object': _lab(r.get('entity')) or _tr('审批'), 'scope': r.get('flow') or '',
                        'trigger': _tr('超过 {h} 小时', h=r['limit_h']), 'cond': r.get('status_values') or '', 'action': r.get('escalation_text') or '',
                        'priority': 2, 'page': f"/e/sla_rule?id={r['id']}", 'status': _tr(RULE_ST.get(r['status'], r['status']))})
        for r in docflow.RULES.values():
            out.append({'kind': 'flow', 'code': r.code, 'name': _tr(r.label), 'type': _tr('单据转换'), 'object': _lab(r.source) + ' → ' + _lab(r.target),
                        'scope': r.botp or '', 'trigger': (r.auto or '').replace('action:', '') or _tr('手工下推 / 选单'),
                        'cond': '/'.join(r.qty) if r.qty else '', 'action': (_tr('反写 {f}', f=r.done) if r.done else ''), 'priority': 3, 'page': '/system/docflow',
                        'status': _tr('已停用') if getattr(r, 'broken', None) else _tr('已启用')})
        from ..impl import flows
        for r in c.execute(sa.select(flows.T('approval_flow'))).mappings():
            out.append({'kind': 'flow', 'code': r['code'], 'name': r['name'], 'type': _tr('审批流程'), 'object': _lab(r['entity']), 'scope': '',
                        'trigger': r.get('action') or '', 'cond': flows.cond_text(r.get('condition'), r['entity']) if r.get('condition') else '',
                        'action': _tr('{n} 步审批', n=len(r.get('steps') or [])), 'priority': 2, 'page': '/impl/flows',
                        'status': _tr('已启用') if r.get('enabled') else _tr('已停用')})
        if 'ai_automation' in TABLES or True:
            from ..schema import ai_automation_t as at
            for r in c.execute(sa.select(at)).mappings():
                out.append({'kind': 'alert', 'code': 'AU-%s' % r['id'], 'name': r['name'], 'type': _tr('一句话自动化'), 'object': '', 'scope': '',
                            'trigger': _tr('事件 / 定时'), 'cond': (r.get('text') or '')[:120], 'action': '', 'priority': 3, 'page': '/ai/automations',
                            'status': r.get('status') or ''})
    _ = CMP
    return {'items': out}


@router.get('/api/rules/lifecycles')
def lifecycles(user=Depends(principal)):
    """生命周期目录：有状态字段的实体（状态 + 动作）。"""
    from ..schema import ENTITIES
    out = []
    for e in ENTITIES:
        st = next((f for f in e.fields if f.name == 'status' and f.t == 'enum' and f.enum), None)
        if not st or e.internal:
            continue
        out.append({'entity': e.name, 'label': _tr(e.label), 'module': _tr(e.module), 'states': [_tr(v) for v in st.enum.values()],
                    'initial': _tr(st.enum.get(st.default, st.default)) if st.default else None,
                    'actions': [_tr(v) for v in (e.actions or {}).values()]})
    return {'items': out}
