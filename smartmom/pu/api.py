"""采购工作台接口（/api/pu/*）：总览 / 仪表板、资质合规看板（批量催办、举证包）、支出 / 价差 / 交付 / 价格趋势、订单跟踪、对账开票状态、报表中心与订阅、
付款交货条件、参数、取价试算、批量作业（生成记分卡、评估排期、跑后台作业）、AI 分析。"""
from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import HTMLResponse

from .. import db, perms
from ..crud import out
from ..i18n import _tr
from . import ai_pu, common as K, report as RP

router = APIRouter()
R_PO = perms.require('purchase.purchase_order.read')
W_PO = perms.require('purchase.purchase_order.update')


@router.get('/api/pu/overview')
def overview(user=Depends(R_PO)):
    with db.engine.connect() as c:
        return RP.overview(c, user)


def _run(key, **kw):
    with db.engine.begin() as c:
        return RP.run(c, key, **kw)


@router.get('/api/pu/compliance')
def compliance(user=Depends(R_PO)):
    return _run('compliance')


@router.post('/api/pu/compliance/remind')
def compliance_remind(body: dict = Body(default={}), user=Depends(W_PO)):
    with db.engine.begin() as c:
        n = RP.remind_all(c, only_due=not body.get('all'))
    return {'ok': True, 'msg': _tr('已发送换证提醒 {n} 件', n=n), 'n': n}


@router.get('/api/pu/compliance/evidence/{sid}', response_class=HTMLResponse)
def compliance_evidence(sid: int, user=Depends(R_PO)):
    with db.engine.connect() as c:
        if not db.get(c, 'supplier', sid):
            raise HTTPException(404, _tr('记录不存在'))
        return HTMLResponse(RP.evidence_html(c, sid))


@router.get('/api/pu/spend')
def spend(dim: str = 'supplier', days: int = 365, user=Depends(R_PO)):
    return _run('spend', dim=dim, days=days)


@router.get('/api/pu/variance')
def variance(days: int = 90, user=Depends(R_PO)):
    return _run('variance', days=days)


@router.get('/api/pu/delivery')
def delivery(days: int = 90, user=Depends(R_PO)):
    return _run('delivery', days=days)


@router.get('/api/pu/trend')
def trend(months: int = 6, user=Depends(R_PO)):
    return _run('trend', months=months)


@router.get('/api/pu/tracking')
def tracking(open_only: bool = True, supplier: int | None = None, user=Depends(R_PO)):
    return _run('tracking', open_only=open_only, supplier=supplier)


@router.get('/api/pu/recon')
def recon(user=Depends(R_PO)):
    return _run('recon')


@router.get('/api/pu/reports')
def reports(user=Depends(R_PO)):
    with db.engine.connect() as c:
        return RP.catalog(c)


@router.post('/api/pu/reports/{key}/push')
def report_push(key: str, body: dict = Body(default={}), user=Depends(W_PO)):
    if key not in dict((k, 1) for k, *_ in RP.CATALOG):
        raise HTTPException(404, _tr('没有这张报表'))
    with db.engine.begin() as c:
        title, txt = RP.summary(c, key)
        from ..sysadmin import channels
        channels.send(c, body.get('channel') or 'inbox', title, txt, role=body.get('role') or None, user=body.get('user') or user.get('username'), link='/purchase/workbench?tab=' + key)
    return {'ok': True, 'msg': _tr('已推送：{t}', t=title)}


@router.get('/api/pu/terms')
def terms(user=Depends(R_PO)):
    with db.engine.connect() as c:
        return RP.terms(c)


@router.get('/api/pu/params')
def params_get(user=Depends(R_PO)):
    with db.engine.connect() as c:
        out_ = []
        for k, (dv, g, lab) in K.PARAMS.items():
            row = db.get(c, 'setting', key=k) or {}
            v = K.p(c, k)
            out_.append({'key': k, 'label': _tr(lab), 'group': g, 'group_label': _tr(K.GROUPS[g]), 'default': dv, 'value': v,
                         'type': 'switch' if dv in ('0', '1') else 'number' if dv.replace('.', '', 1).isdigit() else 'text', 'builtin': True, 'editable': True,
                         'role': 'admin', 'changed': v != dv, 'updated_at': db.jsonable(row.get('updated_at'))})
        return out_


@router.put('/api/pu/params')
def params_put(body: dict = Body(...), user=Depends(perms.require('system.setting.update'))):
    bad = [k for k in body if k not in K.PARAMS]
    if bad:
        raise HTTPException(400, _tr('未知参数：{k}', k=', '.join(bad)))
    with db.engine.begin() as c:
        for k, v in body.items():
            db.set_setting(c, k, str(v), _tr(K.PARAMS[k][2])[:190])
    return {'ok': True, 'msg': _tr('已保存 {n} 个参数', n=len(body))}


@router.get('/api/pu/price')
def price(supplier: int, material: int, qty: float = 1, date: str = '', user=Depends(R_PO)):
    from ..erp import core
    with db.engine.connect() as c:
        p, tr, src = core.purchase_price(c, supplier, material, qty, date or None)
        from . import source
        return {'price': p, 'tax_rate': tr, 'source': src, 'contract': source.contract_price(c, supplier, material, qty, date or None),
                'price_list': source.price_from_lists(c, supplier, material, qty, date or None), 'history': source.history_price(c, supplier, material),
                'frozen': K.frozen_steps(c, supplier)}


@router.post('/api/pu/scorecards')
def scorecards(body: dict = Body(default={}), user=Depends(perms.require('qms.supplier_perf.update'))):
    from . import perf
    with db.engine.begin() as c:
        rows = perf.gen_scorecards(c, body.get('period') or K.cur_quarter(), body.get('ptype') or 'quarter')
    return {'ok': True, 'msg': _tr('已生成 {n} 张记分卡', n=len(rows)), 'items': out(rows)}


@router.post('/api/pu/eval/schedule')
def eval_schedule(body: dict = Body(...), user=Depends(perms.require('purchase.pu_eval.create'))):
    from . import perf
    with db.engine.begin() as c:
        n = perf.schedule(c, body, user)
    return {'ok': True, 'msg': _tr('已排期 {n} 张评估记录', n=n), 'n': n}


@router.post('/api/pu/jobs/run')
def jobs_run(user=Depends(W_PO)):
    from . import run_jobs
    res = run_jobs(force=True)
    return {'ok': True, 'msg': _tr('后台作业已运行'), 'result': res}


@router.post('/api/pu/ai/{entity}/{rid}')
def ai(entity: str, rid: int, user=Depends(R_PO)):
    if entity not in ai_pu.FN:
        raise HTTPException(404, _tr('没有这类分析'))
    with db.engine.connect() as c:
        r = db.get(c, entity, rid)
        if not r:
            raise HTTPException(404, _tr('记录不存在'))
        return {'text': ai_pu.analyze(c, entity, r)}
