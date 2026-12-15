"""单据转换接口：规则目录、下推、选单、候选行、单据关系。权限：下推 / 选单 = 目标单的新增权限 + 源单的查看权限；规则参数 = config.docflow.manage。"""
from fastapi import APIRouter, Body, Depends, HTTPException

from .. import db, perms
from ..auth import principal
from ..i18n import _tr
from ..perms import declare
from . import RULES, candidates, cfg, links, pull, push, source_lines

router = APIRouter()
P_CFG = declare('config.docflow.manage', '单据转换参数（启用、超额、自动关闭、自动生单）', '配置')


def _can(user, entity, op):
    return perms.can(user, perms.entity_perm(entity, op))


def _rule_json(c, r, user):
    from ..schema import BY_NAME
    lab = lambda e: _tr(BY_NAME[e].label) if e in BY_NAME else e  # noqa: E731
    return {'code': r.code, 'label': _tr(r.label), 'source': r.source, 'source_label': lab(r.source), 'target': r.target, 'target_label': lab(r.target),
            'lines': list(r.lines) if r.lines else None, 'qty': list(r.qty) if r.qty else None, 'done': r.done, 'on': r.on, 'over': r.over,
            'close': list(r.close[:2]) if r.close else None, 'auto': r.auto, 'botp': r.botp, 'match': r.match, 'multi': r.multi,
            'head': {k: (v if isinstance(v, str) else '(fn)') for k, v in r.head.items()}, 'line': {k: (v if isinstance(v, str) else '(fn)') for k, v in r.line.items()},
            'broken': getattr(r, 'broken', None), 'cfg': cfg(c, r),
            'can': not getattr(r, 'broken', None) and _can(user, r.target, 'create') and _can(user, r.source, 'read')}


@router.get('/api/docflow/rules')
def rules(entity: str = '', user=Depends(principal)):
    """entity 给了：push = 本单能下推出去的规则，pull = 本单能从别的单选单的规则；不给：全部规则。"""
    with db.engine.connect() as c:
        rs = [r for r in RULES.values()]
        if not entity:
            return {'items': [_rule_json(c, r, user) for r in rs]}
        from . import _is_doc
        return {'push': [_rule_json(c, r, user) for r in rs if r.source == entity and not getattr(r, 'broken', None)],
                'pull': [_rule_json(c, r, user) for r in rs if r.target == entity and not getattr(r, 'broken', None)], 'doc': _is_doc(entity)}


def _need(user, code):
    r = RULES.get(code)
    if not r:
        raise HTTPException(404, _tr('没有这条单据转换规则：{c}', c=code))
    if getattr(r, 'broken', None):
        raise HTTPException(400, _tr('单据转换规则“{c}”配置有误，已停用：{e}', c=code, e=r.broken))
    if not (_can(user, r.target, 'create') and _can(user, r.source, 'read')):
        from ..schema import BY_NAME
        raise HTTPException(403, _tr('没有权限：需要{t}的新增权限', t=_tr(BY_NAME[r.target].label)))
    return r


@router.get('/api/docflow/source_lines')
def get_source_lines(rule: str, source_id: int, user=Depends(principal)):
    _need(user, rule)
    with db.engine.connect() as c:
        return {'items': source_lines(c, rule, source_id)}


@router.get('/api/docflow/candidates')
def get_candidates(rule: str, target_id: int | None = None, q: str = '', user=Depends(principal)):
    _need(user, rule)
    with db.engine.connect() as c:
        return {'items': candidates(c, rule, target_id=target_id, q=q or None)}


@router.post('/api/docflow/push')
def do_push(body: dict = Body(...), user=Depends(principal)):
    r = _need(user, body.get('rule') or '')
    with db.engine.begin() as c:
        tid = push(c, r.code, int(body['source_id']), lines=body.get('lines') or None, user=user, target_id=body.get('target_id'))
        t = db.get(c, r.target, tid)
    return {'ok': True, 'target': r.target, 'target_id': tid, 'target_code': (t or {}).get('code'), 'msg': _tr('已生成 {l} {c}', l=_tr(r.label), c=(t or {}).get('code') or tid)}


@router.post('/api/docflow/pull')
def do_pull(body: dict = Body(...), user=Depends(principal)):
    r = _need(user, body.get('rule') or '')
    with db.engine.begin() as c:
        tid = pull(c, r.code, body.get('lines') or [], target_id=body.get('target_id'), user=user)
        t = db.get(c, r.target, tid)
    return {'ok': True, 'target': r.target, 'target_id': tid, 'target_code': (t or {}).get('code')}


@router.get('/api/docflow/links')
def get_links(entity: str, id: int, user=Depends(principal)):
    from ..schema import BY_NAME
    if entity not in BY_NAME:
        raise HTTPException(404, _tr('没有这个实体'))
    perms.check(user, perms.entity_perm(entity, 'read'))
    with db.engine.connect() as c:
        out = links(c, entity, id)
    for k in ('up', 'down'):
        out[k] = [x for x in out[k] if _can(user, x['entity'], 'read')]
    return out


@router.put('/api/docflow/cfg/{code}')
def set_cfg(code: str, body: dict = Body(...), user=Depends(perms.require(P_CFG))):
    if code not in RULES:
        raise HTTPException(404, _tr('没有这条单据转换规则：{c}', c=code))
    keys = ('enabled', 'over_pct', 'auto_close', 'dedupe', 'auto_on', 'remark')
    data = {k: body[k] for k in keys if k in body}
    with db.engine.begin() as c:
        row = db.get(c, 'doc_rule_cfg', rule=code)
        if row:
            db.update(c, 'doc_rule_cfg', row['id'], data)
        else:
            db.insert(c, 'doc_rule_cfg', {'rule': code, **data})
        return {'ok': True, 'cfg': cfg(c, RULES[code])}
