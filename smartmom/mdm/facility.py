"""车间与仓储：工厂（日历 / 时区 / 法人）、工作中心（关联工序 / 工作站数、日历产能）、仓库（库存组织、性质、ERP 编码）、库区（限制出库）、
库位（按规则批量生成、限制出库）。

  GET  /api/mdm/work_center/{id}/capacity?start=&days=14   每天：日历工时 × 并行能力数 × 利用率 = 可用工时；负荷 = 已排产的工单工序
  POST /api/e/storage_area/{id}/do/gen_locs {pattern, rows, cols, levels, capacity}   批量生成库位（草稿），如 A-{r:02}-{c:02}-{l}
限制出库：库区或库位勾了"限制出库"时，出库 / 移库记录（stock_txn）从这里出就拦下（crud 守卫 + warehouse 服务的出库入口）。
"""
from ..i18n import _tr
import re
from datetime import timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException

from .. import db, perms
from ..crud import action
from ..schema import TABLES
from .common import quiet, count, counter, fnum, need, saved, to_date, today

router = APIRouter()


# ───────────────────────── 工作中心 ─────────────────────────
@saved('work_center')
def _wc_saved(c, rid, user, op):
    w = db.get(c, 'work_center', rid)
    need(int(w.get('parallel') or 0) >= 1, _tr('并行能力数至少为 1'))
    need(0 < fnum(w.get('util_pct'), 85) <= 100, _tr('利用率要在 0–100 之间'))
    vals = {'ws_n': count(c, 'workstation', TABLES['workstation'].c.work_center == rid),
            'ops_n': count(c, 'route_step', TABLES['route_step'].c.work_center == rid)}
    if w.get('workshop') and not w.get('plant'):
        ws = db.get(c, 'workshop', w['workshop'])
        vals['plant'] = (ws or {}).get('plant')
    quiet(c, 'work_center', rid, vals)


counter('work_center', 'ws_n', 'workstation', 'work_center')
counter('work_center', 'ops_n', 'route_step', 'work_center')


def capacity(c, wc_id, start=None, days=14) -> dict:
    """工作中心产能：每天 日历工时 × 并行能力数 × 利用率；负荷 = 排在这些工作站 / 工位组上的工单工序时长。"""
    from . import calendar
    w = db.get(c, 'work_center', wc_id)
    need(w, _tr('工作中心不存在'), 404)
    d0 = to_date(start) or today()
    par, util = max(1, int(w.get('parallel') or 1)), fnum(w.get('util_pct'), 85) / 100
    groups = {x['group'] or x['code'] for x in db.rows(c, 'workstation', work_center=wc_id)}
    load = {}
    if groups:
        ot = TABLES['wo_op']
        q = sa.select(ot.c.plan_start, ot.c.plan_end).where(ot.c.station_group.in_(groups) & (ot.c.status != 'done') & ot.c.plan_start.isnot(None)
                                                             & (ot.c.plan_start < db.clock.now().replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=days + 1)))
        for a, b in c.execute(q).all():
            if a and b:
                load[a.date()] = load.get(a.date(), 0) + (b - a).total_seconds() / 3600
    out = []
    for i in range(days):
        d = d0 + timedelta(days=i)
        h = calendar.work_hours(c, d, {'work_center': wc_id})
        if h is None:
            sh = sum(calendar.shift_minutes(s)[2] for s in db.rows(c, 'shift') if s.get('active') is not False)
            h = sh if d.isoweekday() <= 5 else 0
        avail = round(h * par * util, 2)
        out.append({'date': d.isoformat(), 'hours': h, 'available': avail, 'load': round(load.get(d, 0), 2),
                    'load_pct': round(load.get(d, 0) / avail * 100, 1) if avail else None, 'output': round(avail * fnum(w.get('capacity')), 1)})
    return {'work_center': w['code'], 'parallel': par, 'util_pct': util * 100, 'days': out,
            'total_available': round(sum(x['available'] for x in out), 1), 'total_load': round(sum(x['load'] for x in out), 1)}


@router.get('/api/mdm/work_center/{wid}/capacity')
def api_capacity(wid: int, start: str = '', days: int = 14, user=Depends(perms.require('mdm.work_center.read'))):
    with db.engine.connect() as c:
        return capacity(c, wid, start or None, max(1, min(days, 92)))


# ───────────────────────── 仓库 / 库区 / 库位 ─────────────────────────
counter('storage_area', 'locs_n', 'location', 'area')


@saved('location')
def _loc_saved(c, rid, user, op):
    r = db.get(c, 'location', rid)
    if r.get('area'):
        a = db.get(c, 'storage_area', r['area'])
        if a and r.get('warehouse') and a['warehouse'] != r['warehouse']:
            raise HTTPException(400, _tr('库位的仓库和所属库区的仓库不一致'))
        if a and not r.get('warehouse'):
            quiet(c, 'location', rid, {'warehouse': a['warehouse']})


@action('storage_area', 'gen_locs')
def _gen_locs(c, a, body, user):
    """按规则批量生成库位：编码模板里 {r} 排、{c} 列、{l} 层（可写 {r:02}），默认 <库区编码>-{r:02}-{c:02}-{l}；已存在的编码跳过；新库位是草稿。"""
    pat = (body.get('pattern') or '').strip() or a['code'] + '-{r:02}-{c:02}-{l}'
    rows, cols, lvls = (max(1, int(fnum(body.get(k), 1))) for k in ('rows', 'cols', 'levels'))
    need(rows * cols * lvls <= 2000, _tr('一次最多生成 2000 个库位'))
    cap = int(fnum(body.get('capacity'), 0)) or None
    made = skipped = 0
    seq = count(c, 'location', TABLES['location'].c.area == a['id'])
    for r_ in range(1, rows + 1):
        for c_ in range(1, cols + 1):
            for l_ in range(1, lvls + 1):
                try:
                    code = pat.format(r=r_, c=c_, l=l_)
                except (KeyError, ValueError, IndexError):
                    raise HTTPException(400, _tr('编码模板不对：{v}（可用 {r} {c} {l}）', v=pat, r='{r}', c='{c}', l='{l}'))
                if db.get(c, 'location', code=code):
                    skipped += 1
                    continue
                seq += 1
                db.insert(c, 'location', {'code': code, 'name': code, 'warehouse': a['warehouse'], 'area': a['id'], 'capacity': cap, 'ltype': 'shelf',
                                          'mix_lot': a.get('mix_lot') is not False, 'restrict_out': bool(a.get('restrict_out')), 'pick_seq': seq,
                                          'md_status': 'draft', 'md_source': 'manual', 'md_version': 1}, raw=True)
                made += 1
    db.update(c, 'storage_area', a['id'], {'locs_n': count(c, 'location', TABLES['location'].c.area == a['id'])}, raw=True)
    return {'msg': _tr('已生成 {n} 个库位（草稿），跳过已存在 {k} 个', n=made, k=skipped), 'created': made}


def restricted(c, warehouse=None, location=None) -> str | None:
    """出库限制：库位或它所在库区勾了"限制出库" → 返回原因文字；否则 None。"""
    if location:
        loc = db.get(c, 'location', int(location))
        if loc:
            if loc.get('restrict_out'):
                return _tr('库位 {v} 限制出库', v=loc['code'])
            if loc.get('area'):
                a = db.get(c, 'storage_area', loc['area'])
                if a and a.get('restrict_out'):
                    return _tr('库位 {v} 所在库区 {a} 限制出库', v=loc['code'], a=a['code'])
    return None


def guard(entity, op, body, user, row):
    """crud.GUARDS：出库 / 移库从限制出库的库位（或库区）出时拦下。"""
    if entity != 'stock_txn' or op != 'create' or not body:
        return None
    if body.get('ttype') in ('out', 'transfer') and body.get('location'):
        with db.engine.connect() as c:
            why = restricted(c, body.get('warehouse'), body.get('location'))
        if why:
            raise HTTPException(400, why + _tr('：请先解除限制或换库位'))
    return None


def move_guard(c, ttype, wh, loc):
    """services.warehouse.MOVE_GUARDS：服务里的出库 / 移库（扫码出库、发料、发货…）同样受限制出库约束。"""
    if ttype in ('out', 'transfer') and loc:
        why = restricted(c, wh, loc)
        if why:
            raise HTTPException(400, why + _tr('：请先解除限制或换库位'))


@saved('warehouse')
def _wh_saved(c, rid, user, op):
    w = db.get(c, 'warehouse', rid)
    if w.get('erp_code'):
        need(re.match(r'^[A-Za-z0-9_.\-]+$', w['erp_code']), _tr('ERP 仓库编码只能是字母、数字、点、下划线和横线'))


@saved('plant')
def _plant_saved(c, rid, user, op):
    p = db.get(c, 'plant', rid)
    if p.get('legal'):
        o = db.get(c, 'org_unit', p['legal'])
        need(o and o.get('otype') in ('legal', 'group', 'branch'), _tr('所属法人要选组织类型为 法人 / 集团 / 分公司 的组织'))
