"""基础平台接口：

  GET  /api/bp/q                          查询目录（报表管理）
  GET  /api/bp/q/{key}?<筛选>&page=&size=  查询结果（分页）；GET /api/bp/q/{key}.csv 导出
  POST /api/bp/labels/gen {rule | lb_type, work_order?, material?, qty, preview?}   按编码规则生成标签号（preview = 不占流水号）
  POST /api/bp/labels/check {check, value, material?, work_order?}                 实物标签校验
  POST /api/bp/rm/parse {raw, qr?, register?}                                       解析原材料条码（不指定规则 = 逐个启用的规则试），可顺手注册 LPN
  GET  /api/bp/wo/{id}/prep                                                         工单的产前准备：确认单 + 明细 + 投产检查结果
  GET  /api/bp/policy?phase=                                                        策略取值（组织 / 工艺段）
"""
import math

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse

from .. import db, perms
from ..auth import principal
from ..crud import attach_labels, out
from ..i18n import _tr
from . import labels as L, policy, prep, queries

router = APIRouter()


@router.get('/api/bp/q')
def q_catalog(user=Depends(principal)):
    return {'items': [{'key': k, 'title': _tr(v['title']), 'perm': v['perm']} for k, v in queries.QUERIES.items() if perms.can(user, v['perm'])]}


@router.get('/api/bp/q/{key}.csv')
def q_csv(key: str, request: Request, user=Depends(principal)):
    rows = queries.run(key, dict(request.query_params), user)
    return PlainTextResponse(queries.to_csv(key, rows), media_type='text/csv; charset=utf-8',
                             headers={'Content-Disposition': f'attachment; filename="{key}.csv"'})


@router.get('/api/bp/q/{key}')
def q_run(key: str, request: Request, page: int = 1, size: int = 50, user=Depends(principal)):
    m = queries.meta(key)
    rows = queries.run(key, dict(request.query_params), user)
    size = max(1, min(500, size))
    page = max(1, min(page, max(1, math.ceil(len(rows) / size))))
    return {**m, 'total': len(rows), 'page': page, 'items': out(rows[(page - 1) * size:page * size])}


@router.post('/api/bp/labels/gen')
def labels_gen(body: dict = Body(...), user=Depends(principal)):
    preview = bool(body.get('preview'))
    perms.check(user, 'label.bp_lb_rule.read' if preview else 'label.bp_label.create')
    qty = max(1, min(500, int(float(body.get('qty') or 1))))
    with db.engine.begin() as c:
        rule = body.get('rule')
        if not rule and body.get('lb_type'):
            rule = (db.get(c, 'bp_lb_type', int(body['lb_type'])) or {}).get('rule')
        if not rule:
            raise HTTPException(400, _tr('请指定编码规则或生产标签类型'))
        ctx = L.context_of(c, work_order=int(body['work_order']) if body.get('work_order') else None, material=int(body['material']) if body.get('material') else None)
        codes = L.gen(c, int(rule), 1 if preview else qty, ctx, commit=not preview)
    return {'codes': codes, 'preview': preview}


@router.post('/api/bp/labels/check')
def labels_check(body: dict = Body(...), user=Depends(principal)):
    perms.check(user, 'label.bp_lb_check.read')
    with db.engine.connect() as c:
        ctx = L.context_of(c, work_order=int(body['work_order']) if body.get('work_order') else None, material=int(body['material']) if body.get('material') else None)
        errs = L.check(c, int(body['check']), body.get('value'), ctx)
    return {'ok': not errs, 'errors': errs}


@router.post('/api/bp/rm/parse')
def rm_parse(body: dict = Body(...), user=Depends(principal)):
    reg = bool(body.get('register'))
    perms.check(user, 'label.bp_lpn.create' if reg else 'label.bp_rm_qr.read')
    with db.engine.begin() as c:
        rules = [db.get(c, 'bp_rm_qr', int(body['qr']))] if body.get('qr') else db.rows(c, 'bp_rm_qr', enabled=True)
        last = None
        for r in rules:
            if not r:
                continue
            try:
                data = L.parse(c, r['id'], body.get('raw'))
            except HTTPException as ex:
                last = ex
                continue
            if not body.get('qr') and not data.get('material') and not data.get('sup_part'):
                continue
            res = {'qr': r['code'], 'data': {k: v for k, v in data.items() if not k.startswith('_')}}
            if reg:
                lp = L.register_lpn(c, r, data, user)
                res['lpn'] = out(attach_labels(c, 'bp_lpn', [lp]))[0]
            return res
    raise last or HTTPException(400, _tr('没有哪条二维码规则能解析这个条码'))


@router.get('/api/bp/wo/{wid}/prep')
def wo_prep(wid: int, user=Depends(principal)):
    perms.check(user, 'production.work_order.read')
    with db.engine.connect() as c:
        wo = db.get(c, 'work_order', wid)
        if not wo:
            raise HTTPException(404, _tr('记录不存在'))
        sh = prep.sheet_of(c, wid)
        lines = attach_labels(c, 'bp_wo_prep_line', db.rows(c, 'bp_wo_prep_line', prep=sh['id'])) if sh else []
        st, det = prep.gate(c, wo)
        return {'sheet': out([sh])[0] if sh else None, 'lines': out(lines), 'gate': {'status': st, 'detail': det},
                'mode': policy.for_wo(c, 'prod.prep_gate', wo)}


@router.get('/api/bp/policy')
def policy_values(phase: int | None = None, user=Depends(principal)):
    with db.engine.connect() as c:
        return {'items': [{'key': k, 'name': _tr(r[1]), 'value': policy.get(c, k, phase), 'org': policy.get(c, k)} for k, r in policy.KEYS.items()]}
