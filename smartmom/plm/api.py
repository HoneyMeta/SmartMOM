"""研发工作台接口：总览、设计 BOM 比较、BOM 展开（多层）、合规矩阵、研发项目看板、模具开发看板、参数、AI 分析。"""
from collections import defaultdict

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException

from .. import db, perms
from ..crud import attach_labels, out
from ..i18n import _tr
from ..schema import TABLES
from . import ai_plm, bom, common as K, comply

router = APIRouter()
R = perms.require('plm.plm_ebom.read')


def _count(c, ent, *conds):
    t = TABLES[ent]
    q = sa.select(sa.func.count()).select_from(t)
    if conds:
        q = q.where(sa.and_(*conds))
    return c.execute(q).scalar() or 0


@router.get('/api/plm/overview')
def overview(user=Depends(R)):
    with db.engine.connect() as c:
        T = TABLES
        k = {'ebom_draft': _count(c, 'plm_ebom', T['plm_ebom'].c.status.in_(('draft', 'review'))), 'ebom_released': _count(c, 'plm_ebom', T['plm_ebom'].c.status == 'released'),
             'ebom_no_mbom': _count(c, 'plm_ebom', T['plm_ebom'].c.status == 'released', T['plm_ebom'].c.mbom.is_(None)),
             'mv_draft': _count(c, 'plm_mat_version', T['plm_mat_version'].c.status.in_(('draft', 'review'))),
             'char_gap': _count(c, 'plm_design_char', sa.or_(T['plm_design_char'].c.pfmea.is_(None), T['plm_design_char'].c.in_cp.is_(False))),
             'mold_req': _count(c, 'plm_mold_request', T['plm_mold_request'].c.status.in_(('submitted', 'approved'))),
             'trial_open': _count(c, 'plm_mold_trial', T['plm_mold_trial'].c.result == 'pending'),
             'comp_fail': _count(c, 'plm_comp_check', T['plm_comp_check'].c.result.in_(('fail', 'incomplete'))),
             'cert_alert': _count(c, 'plm_cert', T['plm_cert'].c.status.in_(('expiring', 'expired'))),
             'task_overdue': _count(c, 'plm_proj_task', T['plm_proj_task'].c.overdue.is_(True)),
             'req_open': _count(c, 'plm_requirement', T['plm_requirement'].c.status.in_(('new', 'analyzing', 'accepted')))}
        et = T['plm_ebom']
        recent = attach_labels(c, 'plm_ebom', db.rows(c, 'plm_ebom', order=et.c.id.desc(), limit=12))
    return {'kpi': k, 'eboms': out(recent)}


@router.get('/api/plm/ebom/compare')
def ebom_compare(a: int, b: int, user=Depends(R)):
    with db.engine.connect() as c:
        K.need(db.get(c, 'plm_ebom', a) and db.get(c, 'plm_ebom', b), _tr('设计 BOM 不存在'), 404)
        return bom.compare(c, a, b)


@router.get('/api/plm/explode/{material}')
def explode(material: int, user=Depends(R)):
    """多层展开（按 bom 表，即生效的制造 BOM）：每个物料的累计单件用量、是否叶子、当前版本、优选等级、申报状态。"""
    with db.engine.connect() as c:
        ex = K.explode(c, material, int(K.pf(c, 'plm_bom_max_level')))
        rows = []
        for m, q in ex.items():
            mm = db.get(c, 'material', m) or {}
            d = comply.latest_decl(c, m)
            rows.append({'material': m, 'label': K.mat_label(c, m), 'qty': K.r4(q), 'leaf': not K.bom_children(c, m), 'rev': mm.get('plm_rev'), 'grade': mm.get('pref_grade'),
                         'lifecycle': mm.get('lifecycle'), 'decl': d['code'] if d else None})
    return {'product': material, 'rows': rows}


@router.get('/api/plm/compliance')
def compliance(product: int | None = None, user=Depends(R)):
    with db.engine.connect() as c:
        if product:
            mats = comply.leaf_parts(c, product)
        else:
            mats = sorted({d['material'] for d in db.rows(c, 'plm_declaration')} | {r['material'] for r in db.rows(c, 'reg_compliance') if r['material']})
        return comply.matrix(c, mats[:300])


@router.get('/api/plm/projects')
def projects(user=Depends(R)):
    """研发项目看板：有阶段的项目 → 阶段（计划 / 实际、状态、进度）、逾期任务数。"""
    with db.engine.connect() as c:
        st, tt = TABLES['plm_proj_stage'], TABLES['plm_proj_task']
        by = defaultdict(list)
        for s in db.rows(c, 'plm_proj_stage', order=st.c.seq):
            by[s['project']].append(s)
        res = []
        for pid, ss in by.items():
            p = db.get(c, 'project', pid)
            if not p:
                continue
            od = _count(c, 'plm_proj_task', tt.c.project == pid, tt.c.overdue.is_(True))
            res.append({'id': pid, 'code': p['code'], 'name': p['name'], 'progress': p.get('progress'), 'cur_stage': p.get('cur_stage'), 'start': str(p.get('start') or ''),
                        'plan_end': str(p.get('plan_end') or ''), 'overdue': od, 'stages': out(ss)})
    return res


@router.get('/api/plm/molds')
def molds(user=Depends(R)):
    """模具开发看板：开模申请 → 模具 → 试模轮次 / 合格率 / 未关问题 → 成本对预算。"""
    from .design import trial_summary
    with db.engine.connect() as c:
        res = []
        for r in attach_labels(c, 'plm_mold_request', db.rows(c, 'plm_mold_request', order=TABLES['plm_mold_request'].c.id.desc(), limit=100)):
            cost = db.rows(c, 'plm_mold_cost', request=r['id'], limit=1)
            res.append({**out([r])[0], 'trials': trial_summary(c, r['tooling']) if r['tooling'] else [], 'cost': out(cost)[0] if cost else None})
    return res


@router.get('/api/plm/params')
def params_get(user=Depends(R)):
    with db.engine.connect() as c:
        return [{'key': k, 'value': K.p(c, k), 'default': d, 'group': g, 'group_label': _tr(K.GROUPS[g]), 'label': _tr(lbl)} for k, (d, g, lbl) in K.PARAMS.items()]


@router.put('/api/plm/params')
def params_put(body: dict = Body(...), user=Depends(perms.require('system.setting.update'))):
    with db.engine.begin() as c:
        for k, v in (body or {}).items():
            if k not in K.PARAMS:
                raise HTTPException(400, _tr('没有这个参数：{k}', k=k))
            db.set_setting(c, k, str(v), _tr(K.PARAMS[k][2])[:190])
    return {'ok': True, 'msg': _tr('已保存')}


@router.post('/api/plm/ai/{entity}/{rid}')
def ai(entity: str, rid: int, user=Depends(R)):
    if entity not in ai_plm.FN:
        raise HTTPException(404, _tr('没有这个分析'))
    with db.engine.connect() as c:
        row = db.get(c, entity, rid)
        if not row:
            raise HTTPException(404, _tr('记录不存在'))
        return {'text': ai_plm.analyze(c, entity, row)}
