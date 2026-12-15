"""主数据仪表板：七大域主档数（按状态）、待审批的建档 / 变更 / 合并、分发成功率（近 30 天）、同步差异、治理待办、数据质量评分。

  GET /api/mdm/overview
"""
from ..i18n import _tr
from datetime import timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Depends

from .. import db, perms
from ..schema import BY_NAME, TABLES
from .common import count, now

router = APIRouter()
perms.declare('page.mdm', '主数据仪表板', '主数据中心')
# 七大页：(键, 中文名, [实体])
DOMAINS = [('material', '物料与工艺', ['material', 'mbom', 'sub_plan', 'std_time']), ('partner', '客户与供应商', ['customer', 'supplier']),
           ('org', '组织架构', ['org_unit', 'job_post', 'employee', 'team']), ('site', '车间与仓储', ['plant', 'work_center', 'warehouse', 'storage_area', 'location']),
           ('asset', '设备与工装', ['equipment', 'tooling', 'gauge_type', 'tool_type', 'box']), ('calendar', '班次与日历', ['shift', 'shift_pattern', 'factory_calendar', 'holiday']),
           ('ref', '参考数据', ['country', 'currency', 'tax_rate', 'pay_term', 'bank', 'downtime_reason', 'doc_type'])]


def overview(c) -> dict:
    doms = []
    for key, lab, ents in DOMAINS:
        st = {'published': 0, 'review': 0, 'draft': 0, 'frozen': 0, 'other': 0}
        total = 0
        for e in ents:
            if e not in TABLES:
                continue
            t = TABLES[e]
            total += count(c, e)
            if 'md_status' in t.c:
                for s, n in c.execute(sa.select(t.c.md_status, sa.func.count()).group_by(t.c.md_status)).all():
                    st[s if s in st else 'other'] += n
        doms.append({'key': key, 'label': _tr(lab), 'total': total, 'status': st, 'entities': [{'name': e, 'label': _tr(BY_NAME[e].label), 'n': count(c, e)} for e in ents
                                                                                              if e in TABLES]})
    from ..schema_impl import T
    it = T['approval_flow_inst']
    pend = [dict(r) for r in c.execute(sa.select(it.c.id, it.c.title, it.c.entity, it.c.action, it.c.created_at, it.c.requester).where(
        (it.c.status == 'pending') & (it.c.action.in_(('md_approve', 'merge_approve')) | it.c.flow_name.like('%MDM%') | it.c.entity.in_(_lc()) & (it.c.action == 'update'))
    ).order_by(it.c.id.desc()).limit(20)).mappings()]
    dt = TABLES['mdm_dist_item']
    since = now() - timedelta(days=30)
    cnt = dict(c.execute(sa.select(dt.c.status, sa.func.count()).where(dt.c.id.in_(
        sa.select(dt.c.id).select_from(dt.join(TABLES['mdm_dist'], TABLES['mdm_dist'].c.id == dt.c.batch)).where(TABLES['mdm_dist'].c.time >= since))).group_by(dt.c.status)).all())
    sent = sum(cnt.values())
    okn = cnt.get('acked', 0) + cnt.get('sent', 0)
    rt = TABLES['mdm_recon']
    last = {}
    for r in db.rows(c, 'mdm_recon', order=rt.c.id.desc(), limit=50):
        last.setdefault(r['obj'], r)
    sync_diff = sum((r.get('n_diff') or 0) for r in last.values())
    ss = TABLES['mdm_struct_sync']
    struct_last = c.execute(sa.select(ss.c.code, ss.c.result, ss.c.time).order_by(ss.c.id.desc()).limit(1)).first()
    xt, tt, dup = TABLES['mdm_exception'], TABLES['mdm_task'], TABLES['mdm_dup']
    from .govern import quality
    try:
        q = quality(c)
    except Exception:      # noqa: BLE001
        q = []
    ck = TABLES['mdm_completeness']
    comp = {}
    for r in db.rows(c, 'mdm_completeness', order=ck.c.id.desc(), limit=100):
        comp.setdefault(r['entity'], {'entity': r['entity'], 'label': _tr(BY_NAME[r['entity']].label) if r['entity'] in BY_NAME else r['entity'], 'rate': r['rate'],
                                      'status': r['status'], 'time': db.jsonable(r['time'])})
    return {
        'domains': doms, 'total': sum(d['total'] for d in doms),
        'kpi': {'pending_approval': len(pend), 'dist_total': sent, 'dist_rate': round(okn / sent * 100, 1) if sent else None, 'dist_failed': cnt.get('failed', 0) + cnt.get('dead', 0),
                'sync_diff': sync_diff, 'tasks_open': count(c, 'mdm_task', tt.c.status.in_(('todo', 'doing'))),
                'exceptions_open': count(c, 'mdm_exception', xt.c.status.in_(('open', 'doing'))), 'dup_pending': count(c, 'mdm_dup', dup.c.verdict == 'pending'),
                'quality': round(sum(x['score'] for x in q if x['score'] is not None) / len([x for x in q if x['score'] is not None]), 1) if any(x['score'] is not None for x in q) else None},
        'approvals': [{k: db.jsonable(v) for k, v in r.items()} for r in pend],
        'recon': [{'obj': k, 'result': v['result'], 'n_diff': v['n_diff'], 'time': db.jsonable(v['time'])} for k, v in last.items()],
        'struct': {'code': struct_last.code, 'result': struct_last.result, 'time': db.jsonable(struct_last.time)} if struct_last else None,
        'quality': q, 'completeness': list(comp.values()),
    }


def _lc():
    from .common import lc_entities
    return list(lc_entities())


@router.get('/api/mdm/overview')
def api_overview(user=Depends(perms.require('page.mdm'))):
    with db.engine.begin() as c:
        return overview(c)
