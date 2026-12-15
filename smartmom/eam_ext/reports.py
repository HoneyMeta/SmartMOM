"""运维分析（只读汇总，不另存数据；口径和维修工单 / 点检保养工单 / 设备状态 / 报警 / OEE 一致）：

  可靠性分析（按车间）：设备数、MTBF、千时故障率、MTTR、可用率、OEE、平均健康分（二期健康评估）、本月告警、评价
  维修统计（按设备）   ：维修次数、累计工时、累计费用、MTTR
  成本统计（按设备）   ：维修次数、备件费、人工费、外委费、总计、占比
  工时统计（按人员）   ：班组、工种、本月工单、总工时、正常 / 加班 / 外出工时、平均响应、工时利用率
  效能对标（同型号设备）：健康分、OEE、时间利用率、空载功率、本月故障、MTBF、与标杆差距、评价
报表设计器：登记设备运维 / 安全 / 资产 / 物联网 / PHM 的数据集（register_datasets）。
"""
from ..i18n import _tr
from collections import defaultdict
from datetime import datetime, timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Depends

from .. import db, perms
from ..schema import TABLES
from .common import fnum, now

router = APIRouter()
P_VIEW = 'page.eam.analysis'


def _period(days):
    e = now()
    return e - timedelta(days=int(days or 30)), e


def _scope_eqs(c, user):
    sc = perms.scope_cond(user, 'equipment')
    return db.rows(c, 'equipment', *([sc] if sc is not None else []), order=TABLES['equipment'].c.code)


def workshop_of(c, e, cache):
    if e.get('workshop'):
        return e['workshop']
    if e.get('line'):
        if e['line'] not in cache:
            ln = db.get(c, 'line', e['line'])
            cache[e['line']] = (ln or {}).get('workshop')
        return cache[e['line']]
    return None


def run_down_hours(c, eids, s, e):
    """各设备在区间内的运行 / 停机小时（设备状态记录）。"""
    st = TABLES['equip_state']
    run, down, span = defaultdict(float), defaultdict(float), defaultdict(float)
    t = now()
    for eid, state, a, b in c.execute(sa.select(st.c.equipment, st.c.state, st.c.start, st.c.end).where(
            st.c.equipment.in_(eids or [-1]), st.c.start < e, sa.or_(st.c.end.is_(None), st.c.end > s))).all():
        a2, b2 = max(a, s), min(b or t, e)
        if b2 <= a2:
            continue
        h = (b2 - a2).total_seconds() / 3600
        if state != 'Planned':
            span[eid] += h
        if state == 'Executing':
            run[eid] += h
        elif state == 'Stopped':
            down[eid] += h
    return run, down, span


def repairs(c, eids, s, e):
    rt = TABLES['repair_order']
    return db.rows(c, 'repair_order', rt.c.equipment.in_(eids or [-1]), rt.c.reported_at >= s, rt.c.reported_at < e)


def _health(c, eids):
    if 'health_snapshot' not in TABLES:
        return {}
    from . import phm
    return phm.latest_scores(c, eids)


def _oee(c, eqs, s, e):
    """设备 → (OEE, 缺数据原因)：缺因子时 OEE 为空、带原因；没有状态记录的也是空。"""
    from ..services.equipment import OEE_WHY, oee_of
    out = {}
    for eq in eqs:
        try:
            o = oee_of(c, eq, max(s, e - timedelta(days=7)), e)
        except Exception:      # noqa: BLE001
            o = None
        out[eq['id']] = (o['OEE'], o['reason']) if o else (None, _tr(OEE_WHY['state']))
    return out


@router.get('/api/eam/analysis/reliability')
def reliability(days: int = 30, user=Depends(perms.require(P_VIEW))):
    s, e = _period(days)
    with db.engine.connect() as c:
        eqs = _scope_eqs(c, user)
        cache = {}
        groups = defaultdict(list)
        for x in eqs:
            groups[workshop_of(c, x, cache)].append(x)
        ids = [x['id'] for x in eqs]
        run, down, span = run_down_hours(c, ids, s, e)
        reps = repairs(c, ids, s, e)
        by_eq = defaultdict(list)
        for r in reps:
            by_eq[r['equipment']].append(r)
        oee = _oee(c, eqs, s, e)
        health = _health(c, ids)
        al = TABLES['alarm']
        m0 = now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        alarms = dict(c.execute(sa.select(al.c.equipment, sa.func.count()).where(al.c.equipment.in_(ids or [-1]), al.c.start >= m0).group_by(al.c.equipment)).all())
        rows = []
        for ws, lst in sorted(groups.items(), key=lambda kv: (kv[0] is None, kv[0] or 0)):
            w = db.get(c, 'workshop', ws) if ws else None
            le = [x['id'] for x in lst]
            fails = sum(len(by_eq[i]) for i in le)
            rh = sum(run[i] for i in le)
            hours = rh if rh > 0 else len(le) * (e - s).total_seconds() / 3600 * 0.6
            dts = [fnum(r.get('downtime_min'), 0) / 60 for i in le for r in by_eq[i] if r.get('downtime_min')]
            mttr = round(sum(dts) / len(dts), 2) if dts else None
            mtbf = round(hours / fails, 1) if fails else None
            sp = sum(span[i] for i in le)
            avail = round(1 - sum(down[i] for i in le) / sp, 4) if sp > 0 else (round(mtbf / (mtbf + mttr), 4) if mtbf and mttr else None)
            oe = [oee[i][0] for i in le if i in oee and oee[i][0] is not None]     # 平均只算 OEE 完整的设备
            hs = [health[i] for i in le if i in health]
            ev = 'good' if (avail or 0) >= 0.95 and (not mtbf or mtbf >= 200) else 'watch' if (avail if avail is not None else 1) >= 0.9 else 'improve'
            rows.append({'workshop': (w or {}).get('name') or _tr('未分配车间'), 'workshop_id': ws, 'equipment': len(le), 'mtbf_h': mtbf,
                         'fail_per_1000h': round(fails / hours * 1000, 2) if hours else None, 'mttr_h': mttr, 'availability': avail,
                         'oee': round(sum(oe) / len(oe), 3) if oe else None, 'health': round(sum(hs) / len(hs), 1) if hs else None,
                         'alarms_month': sum(alarms.get(i, 0) for i in le), 'failures': fails, 'run_h': round(rh, 1), 'rating': ev})
    return {'from': db.jsonable(s), 'to': db.jsonable(e), 'rows': rows}


@router.get('/api/eam/analysis/repairs')
def repair_stats(days: int = 30, user=Depends(perms.require(P_VIEW))):
    s, e = _period(days)
    with db.engine.connect() as c:
        eqs = {x['id']: x for x in _scope_eqs(c, user)}
        cache = {}
        by = defaultdict(list)
        for r in repairs(c, list(eqs), s, e):
            by[r['equipment']].append(r)
        rows = []
        for eid, lst in by.items():
            x = eqs[eid]
            ws = workshop_of(c, x, cache)
            hrs = sum(fnum(r.get('work_hours'), 0) or fnum(r.get('downtime_min'), 0) / 60 for r in lst)
            dts = [fnum(r['downtime_min'], 0) / 60 for r in lst if r.get('downtime_min')]
            rows.append({'equipment_id': eid, 'code': x['code'], 'name': x['name'], 'workshop': (db.get(c, 'workshop', ws) or {}).get('name') if ws else None,
                         'count': len(lst), 'hours': round(hrs, 2), 'cost': round(sum(fnum(r.get('total_cost'), 0) for r in lst), 2),
                         'mttr_h': round(sum(dts) / len(dts), 2) if dts else None, 'open': sum(1 for r in lst if r['status'] not in ('done', 'verified'))})
    rows.sort(key=lambda r: (-r['count'], -r['hours']))
    for i, r in enumerate(rows, 1):
        r['rank'] = i
    return {'from': db.jsonable(s), 'to': db.jsonable(e), 'rows': rows}


@router.get('/api/eam/analysis/costs')
def cost_stats(days: int = 30, user=Depends(perms.require(P_VIEW))):
    from .repair import parts_cost
    s, e = _period(days)
    with db.engine.connect() as c:
        eqs = {x['id']: x for x in _scope_eqs(c, user)}
        by = defaultdict(lambda: {'count': 0, 'parts': 0.0, 'labor': 0.0, 'outsource': 0.0})
        for r in repairs(c, list(eqs), s, e):
            b = by[r['equipment']]
            b['count'] += 1
            b['parts'] += fnum(r.get('parts_cost'), 0) or parts_cost(c, r['id'])
            b['labor'] += fnum(r.get('labor_cost'), 0)
            b['outsource'] += fnum(r.get('outsource_cost'), 0)
        tt = TABLES['spare_txn']           # 保养 / 点检工单上的备件消耗也算进备件费
        for eid, q, p in c.execute(sa.select(tt.c.equipment, tt.c.qty, tt.c.price).where(tt.c.kind == 'issue', tt.c.maint_record.isnot(None), tt.c.time >= s,
                                                                                          tt.c.equipment.in_(list(eqs) or [-1]))).all():
            by[eid]['parts'] += fnum(q, 0) * fnum(p, 0)
        total = sum(b['parts'] + b['labor'] + b['outsource'] for b in by.values())
        rows = []
        for eid, b in by.items():
            x = eqs.get(eid)
            if not x:
                continue
            t = b['parts'] + b['labor'] + b['outsource']
            rows.append({'equipment_id': eid, 'name': x['name'], 'code': x['code'], 'count': b['count'], 'parts': round(b['parts'], 2), 'labor': round(b['labor'], 2),
                         'outsource': round(b['outsource'], 2), 'total': round(t, 2), 'share': round(t / total, 4) if total else None})
    rows.sort(key=lambda r: -r['total'])
    return {'from': db.jsonable(s), 'to': db.jsonable(e), 'rows': rows, 'total': round(total, 2)}


@router.get('/api/eam/analysis/labor')
def labor_stats(days: int = 30, user=Depends(perms.require(P_VIEW))):
    """维护人员工时：点检 / 巡检 / 保养工单（执行人、工时）+ 维修工单（维修人、实际工时 / 停机时长）。8:00–17:00 以外开工的算加班，委外维修算外出。"""
    s, e = _period(days)
    mt, rt = TABLES['maint_record'], TABLES['repair_order']
    with db.engine.connect() as c:
        by = defaultdict(lambda: {'orders': 0, 'hours': 0.0, 'normal': 0.0, 'overtime': 0.0, 'out': 0.0, 'resp': [], 'kinds': defaultdict(int)})
        for o in db.rows(c, 'maint_record', mt.c.executor.isnot(None), mt.c.end_time >= s, mt.c.end_time < e):
            b = by[o['executor']]
            h = fnum(o.get('work_hours'), 0)
            b['orders'] += 1
            b['hours'] += h
            st = o.get('start_time') or o.get('end_time')
            if st and (st.hour < 8 or st.hour >= 17 or st.weekday() >= 5):
                b['overtime'] += h
            else:
                b['normal'] += h
            b['kinds'][o.get('kind') or 'spot'] += 1
        for r in db.rows(c, 'repair_order', rt.c.assignee.isnot(None), rt.c.reported_at >= s, rt.c.reported_at < e):
            b = by[r['assignee']]
            h = fnum(r.get('work_hours'), 0) or fnum(r.get('downtime_min'), 0) / 60
            b['orders'] += 1
            b['hours'] += h
            if r.get('req_type') == 'outsource':
                b['out'] += h
            elif r.get('start') and (r['start'].hour < 8 or r['start'].hour >= 17 or r['start'].weekday() >= 5):
                b['overtime'] += h
            else:
                b['normal'] += h
            if r.get('start') and r.get('reported_at'):
                b['resp'].append((r['start'] - r['reported_at']).total_seconds() / 60)
            b['kinds']['repair'] += 1
        workdays = max(1, sum(1 for i in range((e.date() - s.date()).days) if (s.date() + timedelta(days=i)).weekday() < 5))
        kind_lab = {'spot': _tr('点检'), 'patrol': _tr('巡检'), 'maint': _tr('保养'), 'repair': _tr('维修')}
        rows = []
        for emp, b in by.items():
            em = db.get(c, 'employee', emp)
            if not em:
                continue
            tm = db.get(c, 'team', em['team']) if em.get('team') else None
            main = max(b['kinds'].items(), key=lambda kv: kv[1])[0] if b['kinds'] else ''
            rows.append({'employee': em['name'], 'code': em['code'], 'team': (tm or {}).get('name'), 'post': em.get('post') or kind_lab.get(main, ''),
                         'orders': b['orders'], 'hours': round(b['hours'], 2), 'normal': round(b['normal'], 2), 'overtime': round(b['overtime'], 2),
                         'out': round(b['out'], 2), 'resp_min': round(sum(b['resp']) / len(b['resp']), 1) if b['resp'] else None,
                         'utilization': round(b['hours'] / (workdays * 8), 4), 'kinds': dict(b['kinds'])})
    rows.sort(key=lambda r: -r['hours'])
    return {'from': db.jsonable(s), 'to': db.jsonable(e), 'workdays': workdays, 'rows': rows}


@router.get('/api/eam/analysis/benchmark')
def benchmark(template: str = '', days: int = 30, user=Depends(perms.require(P_VIEW))):
    """效能对标：同一设备模型（设备类型模板）的设备横向比；标杆 = OEE 最高的一台。"""
    s, e = _period(days)
    with db.engine.connect() as c:
        eqs = _scope_eqs(c, user)
        groups = defaultdict(list)
        for x in eqs:
            groups[x.get('template') or x.get('etype') or ''].append(x)
        keys = sorted(k for k, v in groups.items() if len(v) >= 2 and k)
        tpl = template or (keys[0] if keys else '')
        lst = groups.get(tpl, [])
        ids = [x['id'] for x in lst]
        run, down, span = run_down_hours(c, ids, s, e)
        oee = _oee(c, lst, s, e)
        health = _health(c, ids)
        by_eq = defaultdict(list)
        for r in repairs(c, ids, s, e):
            by_eq[r['equipment']].append(r)
        m0 = now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        idle_kw = idle_power(c, ids, max(s, e - timedelta(days=7)), e)
        cache = {}
        rows = []
        for x in lst:
            fails = len(by_eq[x['id']])
            mtbf = round(run[x['id']] / fails, 1) if fails and run[x['id']] else None
            ws = workshop_of(c, x, cache)
            ln = db.get(c, 'line', x['line']) if x.get('line') else None
            rows.append({'equipment_id': x['id'], 'code': x['code'], 'name': x['name'], 'place': ' / '.join(v for v in ((db.get(c, 'workshop', ws) or {}).get('name') if ws else None,
                                                                                                                   (ln or {}).get('name')) if v),
                         'health': health.get(x['id']), 'oee': oee[x['id']][0], 'oee_reason': oee[x['id']][1],
                         'util': round(run[x['id']] / span[x['id']], 4) if span[x['id']] else None,
                         'idle_kw': idle_kw.get(x['id']), 'fails_month': sum(1 for r in by_eq[x['id']] if r['reported_at'] >= m0), 'mtbf_h': mtbf})
        best = max((r['oee'] for r in rows if r['oee'] is not None), default=None)
        rows.sort(key=lambda r: (r['oee'] is None, -(r['oee'] or 0)))          # 算不出 OEE 的排后面、不评级
        for i, r in enumerate(rows, 1):
            r['rank'] = i
            r['gap'] = round(best - r['oee'], 3) if best is not None and r['oee'] is not None else None
            r['rating'] = None if r['oee'] is None else 'best' if i == 1 else 'near' if r['gap'] <= 0.05 else 'gap' if r['gap'] <= 0.15 else 'far'
        tdesc = {t: (db.get(c, 'device_template', code=t) or {}).get('name') or t for t in keys}
    return {'template': tpl, 'templates': [{'code': k, 'name': tdesc.get(k, k), 'n': len(groups[k])} for k in keys], 'rows': rows, 'best_oee': best}


def idle_power(c, ids, s, e) -> dict:
    """空载功率：设备待机（Idle）期间功率测点（用途 power）的平均值 kW。"""
    from ..schema import ts_point_t, ts_raw_t
    st = TABLES['equip_state']
    out_ = {}
    for eid in ids:
        tp = db.rows(c, 'tag_point', equipment=eid, role='power', limit=1)
        if not tp:
            continue
        key = c.execute(sa.select(ts_point_t.c.id).where((ts_point_t.c.equipment == eid) & (ts_point_t.c.name == tp[0]['name'])).limit(1)).scalar()
        if not key:
            continue
        vals = []
        for a, b in c.execute(sa.select(st.c.start, st.c.end).where(st.c.equipment == eid, st.c.state == 'Idle', st.c.start < e,
                                                                    sa.or_(st.c.end.is_(None), st.c.end > s)).limit(200)).all():
            r = c.execute(sa.select(sa.func.avg(ts_raw_t.c.value)).where(ts_raw_t.c.point == key, ts_raw_t.c.ts >= max(a, s), ts_raw_t.c.ts < min(b or e, e))).scalar()
            if r is not None:
                vals.append(float(r))
        if vals:
            out_[eid] = round(sum(vals) / len(vals), 2)
    return out_


# 报表设计器数据集：(键, 中文名, 模块, 实体, 参数)
DATASETS = [
    ('rectification', '整改单', '设备', 'rectification', dict(time='deadline', joins=[('equipment', 'etype', '设备类型')], desc='点检 / 巡检 / 保养异常的整改闭环')),
    ('check_result', '检查结果', '设备', 'check_result', dict(time='done_at', joins=[('wo', 'kind', '工单类型'), ('equipment', 'etype', '设备类型')], desc='逐项点检 / 巡检 / 保养结果')),
    ('fault_report', '故障申报', '设备', 'fault_report', dict(time='reported_at', joins=[('equipment', 'etype', '设备类型'), ('symptom', 'name', '故障现象')])),
    ('spare_request', '领用申请', '设备', 'spare_request', dict(time='expect_at')),
    ('tooling_txn', '模具领用与归还', '设备', 'tooling_txn', dict(time='time', joins=[('tooling', 'ttype', '模具类型')])),
    ('work_permit', '作业许可证', '安全', 'work_permit', dict(time='valid_from')),
    ('safety_incident', '事故事件', '安全', 'safety_incident', dict(time='occurred_at')),
    ('hazard', '隐患排查', '安全', 'hazard', dict(time='plan_date')),
    ('safety_cert', '安全培训', '安全', 'safety_cert', dict(time='valid_to', joins=[('employee', 'name', '姓名')])),
    ('special_equipment', '特种设备', '安全', 'special_equipment', dict(time='next_insp')),
    ('fixed_asset', '资产卡片', '资产', 'fixed_asset', dict(time='acq_date')),
    ('asset_ledger', '资产变动台账', '资产', 'asset_ledger', dict(time='date', joins=[('asset', 'category', '资产类别')])),
    ('iot_hourly', '物联网变量小时汇总', '物联网', 'iot_hourly', dict(time='hour', joins=[('equipment', 'etype', '设备类型')], desc='测点每小时的平均 / 最小 / 最大 / 末值')),
    ('iot_device', '物联网设备', '物联网', 'iot_device', dict(time='last_report')),
    ('phm_prediction', '预测结果', '设备健康', 'phm_prediction', dict(time='created_at', joins=[('equipment', 'etype', '设备类型')], desc='剩余寿命、风险、处理状态')),
    ('phm_case', '诊断案例', '设备健康', 'phm_case', dict(time='opened_at', joins=[('fault_mode', 'name', '故障模式')])),
    ('maint_suggestion', '维护建议', '设备健康', 'maint_suggestion', dict(time='submitted_at')),
    ('health_snapshot', '健康快照', '设备健康', 'health_snapshot', dict(time='t', joins=[('equipment', 'etype', '设备类型')], desc='每小时的设备健康分与等级')),
    ('rule_fire', '规则触发记录', '设备健康', 'rule_fire', dict(time='t', joins=[('rule', 'name', '规则名称'), ('equipment', 'etype', '设备类型')])),
]


def register_datasets():
    from ..impl import reports
    for key, label, module, entity, kw in DATASETS:
        reports.dataset(key, label, module, entity, **kw)
