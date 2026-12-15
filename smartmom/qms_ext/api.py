"""质量体系接口：

  GET  /api/qms/dashboard                         质量仪表板：KPI、计数、预警、我的待办、质量目标
  GET  /api/qms/sampling/calc?lot=&aql=&level=&severity=&plan=   抽样计算（GB/T 2828.1 查表；给 plan = 按抽样方案）
  GET  /api/qms/sampling/table?severity=           一次抽样方案表（字码 × AQL）
  GET  /api/qms/sampling/recommend?material=&supplier=   按来料历史推荐方案（规则版 + 大模型说明）
  POST /api/qms/rules/simulate {kind, attrs}       模拟命中：timing 时限与通知 / concession 让步会签 / severity 严重度 / trigger 测量触发
  GET  /api/qms/rules/conflicts?kind=              冲突检查（同优先级可能同时命中、被覆盖永不命中）
  GET  /api/qms/risk/matrix                        风险矩阵 5 × 5
  GET  /api/qms/copq?year=   POST /api/qms/copq/collect {period}   质量成本报表 / 自动归集
  GET  /api/qms/training/matrix                    岗位资质矩阵
  GET  /api/qms/calendar?month=   POST /api/qms/lpa/plan {month, lines?}   审核日历 / 分层审核月计划
  POST /api/qms/perf/compute {period}              供应商绩效（全部供方）
  POST /api/qms/safety/sync {product?}             从 PFMEA 关键特性同步产品安全特性
  POST /api/qms/insp/claim {code}                  扫码领检
  POST /api/qms/surveys/launch {period}            发起客户满意度调研
  POST /api/qms/presets                            装入标准预置（检验类型、严重度、处理方式、NPI 阶段、PPAP 等级、4M 类型、样品类型、指标库…）
  POST /api/qms/jobs/run                           立即跑一遍后台作业（严重度判定、检验计划、测量触发、预警、超期升级、到期提醒）
  GET  /api/qms/8d/{id}/print                      8D 报告（可打印 / 另存 PDF）
"""
from ..i18n import _tr
import html

from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import HTMLResponse

from .. import db, perms
from ..auth import current_user
from ..schema_qms_ext import AQLS, D_STAGE
from . import common as K

router = APIRouter()
P_DASH = 'page.qms'
P_JOBS = perms.declare('qms.jobs.run', '质量体系：立即运行后台作业', '质量体系')
P_PRESET = perms.declare('qms.presets.load', '质量体系：装入标准预置', '质量体系')


@router.get('/api/qms/dashboard')
def dashboard(user=Depends(perms.require(P_DASH))):
    from . import metrics
    with db.engine.connect() as c:
        return metrics.dashboard(c, user)


@router.get('/api/qms/sampling/calc')
def sampling_calc(lot: int, aql: str = '1.0', level: str = 'II', severity: str = 'normal', plan: int = 0, user=Depends(perms.require('page.qms.sampling'))):
    from . import sampling
    try:
        with db.engine.connect() as c:
            if plan:
                p = db.get(c, 'sampling_plan', plan)
                if not p:
                    raise HTTPException(404, _tr('没有这个抽样方案'))
                out = sampling.plan_for(c, p, lot, severity)
            else:
                out = sampling.aql_plan(lot, aql, level, severity)
    except ValueError as ex:
        raise HTTPException(400, str(ex))
    if out.get('ac') is not None:
        out['tighter_ac'] = sampling.tighter_ac(int(out['ac']))
    return out


@router.get('/api/qms/sampling/table')
def sampling_table(severity: str = 'normal', user=Depends(perms.require('page.qms.sampling'))):
    from . import sampling as S
    sev = severity if severity in ('normal', 'tightened', 'reduced') else 'normal'
    rows = []
    letters = S.LETTERS + ('S' if sev == 'tightened' else '')
    for r, L in enumerate(letters):
        cells = []
        for a in range(len(AQLS)):
            n, cell = S._cell(sev, r, a)
            if cell == S.UP and r == 0:              # 第一行没有"上面的方案"：和查表一样往下找
                cell = S.DOWN
            elif cell == S.DOWN and r == len(letters) - 1 and sev != 'tightened':
                cell = S.UP
            cells.append(list(cell) if isinstance(cell, tuple) else cell)
        rows.append({'letter': L, 'n': n, 'cells': cells})
    return {'severity': sev, 'aqls': AQLS, 'rows': rows, 'table1': S.TABLE1, 'lot_max': S.LOT_MAX}


@router.get('/api/qms/sampling/recommend')
def sampling_recommend(material: int, supplier: int = 0, user=Depends(perms.require('page.qms.sampling'))):
    from . import ai_qms, sampling
    with db.engine.connect() as c:
        rec = sampling.recommend(c, material, supplier or None)
    text, by = ai_qms.sampling_explain(rec)
    return {**rec, 'text': text, 'by': by}


@router.post('/api/qms/rules/simulate')
def rules_simulate(body: dict = Body(...), user=Depends(perms.require('page.qms.rules'))):
    from . import rules
    with db.engine.connect() as c:
        return rules.simulate(c, body.get('kind') or 'timing', body.get('attrs') or {})


@router.get('/api/qms/rules/conflicts')
def rules_conflicts(kind: str = 'timing', user=Depends(perms.require('page.qms.rules'))):
    from . import rules
    with db.engine.connect() as c:
        out = rules.check_conflicts(c, kind)
    return {'kind': kind, 'conflicts': out, 'ok': not out}


@router.get('/api/qms/risk/matrix')
def risk_matrix(user=Depends(perms.require('qms.risk_item.read'))):
    from . import process
    with db.engine.connect() as c:
        return process.risk_matrix(c)


@router.get('/api/qms/copq')
def copq(year: int = 0, user=Depends(perms.require('qms.copq_entry.read'))):
    from . import metrics
    with db.engine.connect() as c:
        return metrics.copq_report(c, year or K.today().year)


@router.post('/api/qms/copq/collect')
def copq_collect(body: dict = Body(default={}), user=Depends(perms.require('qms.copq_entry.create'))):
    from . import metrics
    with db.engine.begin() as c:
        return metrics.collect(c, body.get('period') or None)


@router.get('/api/qms/training/matrix')
def training_matrix(user=Depends(perms.require('master.skill.read'))):
    from . import training
    with db.engine.connect() as c:
        return training.matrix(c)


@router.get('/api/qms/calendar')
def qms_calendar(month: str = '', user=Depends(perms.require('page.qms.calendar'))):
    from . import audits
    m = month or K.today().strftime('%Y-%m')
    with db.engine.connect() as c:
        return {'month': m, 'events': audits.calendar_events(c, m)}


@router.post('/api/qms/lpa/plan')
def lpa_plan(body: dict = Body(default={}), user=Depends(perms.require('quality.lpa_audit.create'))):
    from . import audits
    m = body.get('month') or K.today().strftime('%Y-%m')
    with db.engine.begin() as c:
        return audits.lpa_plan(c, m, body.get('lines') or None)


@router.post('/api/qms/perf/compute')
def perf_compute(body: dict = Body(default={}), user=Depends(perms.require('qms.supplier_perf.create'))):
    from . import metrics
    with db.engine.begin() as c:
        rows = metrics.compute_perf(c, body.get('period') or K.today().strftime('%Y-%m'), body.get('supplier'))
    return {'ok': True, 'n': len(rows), 'items': [{k: db.jsonable(v) for k, v in r.items()} for r in rows]}


@router.post('/api/qms/safety/sync')
def safety_sync(body: dict = Body(default={}), user=Depends(perms.require('qms.product_safety.create'))):
    from . import improve
    with db.engine.begin() as c:
        n = improve.sync_safety(c, body.get('product') or None)
        for r in db.rows(c, 'product_safety'):
            improve.refresh_safety(c, r)
    return {'ok': True, 'created': n}


@router.post('/api/qms/insp/claim')
def insp_claim(body: dict = Body(...), user=Depends(perms.require('quality.insp_record.claim'))):
    from . import insp
    with db.engine.begin() as c:
        return {'ok': True, **insp.claim_by_code(c, body.get('code') or '', user)}


@router.post('/api/qms/surveys/launch')
def surveys_launch(body: dict = Body(default={}), user=Depends(perms.require('qms.satisfaction_survey.create'))):
    from . import phase2
    with db.engine.begin() as c:
        n = phase2.launch_surveys(c, body.get('period') or K.today().strftime('%Y') + ('H1' if K.today().month <= 6 else 'H2'), body.get('customers') or None)
    return {'ok': True, 'created': n}


@router.post('/api/qms/presets')
def presets(user=Depends(perms.require(P_PRESET))):
    from . import seed_qms
    with db.engine.begin() as c:
        return {'ok': True, 'created': seed_qms.presets(c)}


@router.post('/api/qms/jobs/run')
def jobs_run(user=Depends(perms.require(P_JOBS))):
    from . import jobs
    return jobs.run_all(force=True)


@router.get('/api/qms/8d/{rid}/print', response_class=HTMLResponse)
def print_8d(rid: int, user=Depends(perms.require('quality.report_8d.read'))):
    with db.engine.connect() as c:
        r = db.get(c, 'report_8d', rid)
        if not r:
            raise HTTPException(404, _tr('记录不存在'))
        ncr = db.get(c, 'ncr', r['ncr']) if r.get('ncr') else None
        dfc = db.get(c, 'defect_code', r['defect']) if r.get('defect') else None
    e = html.escape
    head = [(_tr('编号'), r['code']), (_tr('标题'), r['title']), (_tr('来源'), r.get('source_ref') or (ncr or {}).get('code') or ''), (_tr('缺陷'), (dfc or {}).get('name') or ''),
            (_tr('负责人'), r.get('owner') or ''), (_tr('截止日期'), db.jsonable(r.get('due')) or ''), (_tr('当前阶段'), _tr(D_STAGE.get(r.get('stage') or '', '')) if r.get('stage') else ''),
            (_tr('有效性'), {'pending': _tr('待验证'), 'effective': _tr('有效'), 'ineffective': _tr('无效')}.get(r.get('effect') or 'pending', ''))]
    rows = ''.join(f'<tr><th>{e(k)}</th><td>{e(str(v))}</td></tr>' for k, v in head)
    secs = ''.join(f"<h3>{e(_tr(D_STAGE[k]))}</h3><div class='d'>{e(r.get(k) or '—')}</div>" for k in D_STAGE)
    page = (f"<!doctype html><html><head><meta charset='utf-8'><title>8D {e(r['code'])}</title><style>body{{font-family:sans-serif;margin:24px;color:#222}}"
            f"table{{border-collapse:collapse;width:100%}}th,td{{border:1px solid #999;padding:4px 8px;text-align:left;font-size:13px}}th{{width:18%;background:#f3f3f3}}"
            f"h1{{font-size:20px}}h3{{font-size:15px;margin:16px 0 4px;border-bottom:1px solid #ccc}}.d{{white-space:pre-wrap;font-size:13px;min-height:2em}}"
            f"@media print{{button{{display:none}}}}</style></head><body><button onclick='print()'>{e(_tr('打印 / 另存 PDF'))}</button>"
            f"<h1>{e(_tr('8D 报告'))} {e(r['code'])}</h1><table>{rows}</table>{secs}</body></html>")
    return HTMLResponse(page)


@router.get('/api/qms/options')
def options(user=Depends(current_user)):
    from ..schema_qms_ext import CALCS, EVENTS, MT_EVENTS, SIGN_ROLES
    return {'calcs': {k: _tr(v) for k, v in CALCS.items()}, 'events': {k: _tr(v) for k, v in EVENTS.items()}, 'mt_events': {k: _tr(v) for k, v in MT_EVENTS.items()},
            'sign_roles': {k: _tr(v) for k, v in SIGN_ROLES.items()}, 'aqls': AQLS}
