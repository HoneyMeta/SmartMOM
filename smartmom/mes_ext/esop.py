"""作业规范：作业指导（ESOP，知识库里的作业指导书）发布清单 / 推送工作站 / 覆盖矩阵 / 阅读确认（提醒、禁岗培训、代确认）；
工艺参数包（参数行、生效、复制为新版本、下发工作站 → 写进工艺步骤参数让工位终端显示、从 IoT 物模型导入、越限报警）。

接口：
  GET  /api/mes/esop/list                       发布清单（含推送 / 阅读统计）
  POST /api/mes/esop/{id}/status {status}       草稿 / 审核中 / 已发布 / 已停用
  POST /api/mes/esop/{id}/push {workstations?}  推送工作站（空 = 工序匹配的全部工位）
  GET  /api/mes/esop/matrix                     覆盖矩阵（产品 × 工序）、工作站推送记录、车间覆盖率、SOP 优先级队列（在产却没有 SOP 的工序）
  GET  /api/mes/esop/reads?team=                工人 × SOP 阅读矩阵
  POST /api/mes/esop/read {doc, employee?, score?}   阅读确认（工位终端 / 本人）
  POST /api/mes/esop/proxy {doc, employees}     批量代确认（班长）
  POST /api/mes/esop/remind {employee?, doc?}   提醒未读
  POST /api/mes/esop/ban {employee, doc, lift?} 禁岗 + 培训（开工预校验会拦截）
  GET  /api/mes/esop/station?ws=&employee=      工位终端：推到本工位的作业指导和我的阅读状态
"""
from ..i18n import _tr
from collections import defaultdict
from datetime import timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends

from .. import db, perms
from ..auth import current_user
from ..crud import action, attach_labels, out
from ..schema import TABLES
from .common import deleted, employee_of, need, notify, notify_employee, now, saved, station_equipment, tick, today, who

router = APIRouter()
P_ESOP = perms.declare('esop.esop.manage', '作业指导发布 / 推送 / 禁岗', '作业规范')


def _sops(c):
    kt = TABLES['kb_doc']
    return db.rows(c, 'kb_doc', sa.or_(kt.c.kind == 'sop', kt.c.kind.is_(None)), order=kt.c.id)


def _ver(d):
    return d.get('version') or 'v1'


@router.get('/api/mes/esop/list')
def esop_list(user=Depends(perms.require('ai.kb_doc.read'))):
    with db.engine.connect() as c:
        docs = _sops(c)
        attach_labels(c, 'kb_doc', docs)
        pushes = defaultdict(int)
        for p in db.rows(c, 'esop_push', status='pushed'):
            pushes[p['doc']] += 1
        reads = defaultdict(int)
        for r in db.rows(c, 'esop_read', status='read'):
            reads[r['doc']] += 1
        for d in docs:
            d.pop('content', None)
            d['esop_status'] = d.get('esop_status') or ('published' if (d.get('ctrl_status') in (None, 'effective')) else 'draft')
            d['pushed'] = pushes[d['id']]
            d['read'] = reads[d['id']]
    return {'items': out(docs)}


@router.post('/api/mes/esop/{did}/status')
def esop_status(did: int, body: dict = Body(...), user=Depends(perms.require(P_ESOP))):
    st = body.get('status')
    need(st in ('draft', 'review', 'published', 'disabled'), _tr('状态不对'))
    with db.engine.begin() as c:
        d = db.get(c, 'kb_doc', did)
        need(d, _tr('作业指导不存在'), 404)
        db.update(c, 'kb_doc', did, {'esop_status': st, 'updated_by': who(user), 'esop_no': d.get('esop_no') or f'ESOP-{did:04d}'}, raw=True)
        if st == 'disabled':
            c.execute(TABLES['esop_push'].update().where(TABLES['esop_push'].c.doc == did).values(status='revoked'))
    return {'ok': True}


def push(c, d, codes, user):
    ws_t = TABLES['workstation']
    if codes:
        wss = [w for w in (db.get(c, 'workstation', code=x) for x in codes) if w]
    else:
        procs = {d['process']} if d['process'] else set()
        groups = {s['station_group'] for s in db.rows(c, 'route_step') if s['process'] in procs and s['station_group']}
        wss = [w for w in db.rows(c, 'workstation', order=ws_t.c.code) if (w['process'] in procs) or (w['group'] or w['code']) in groups]
    n = 0
    for w in wss:
        old = db.rows(c, 'esop_push', doc=d['id'], workstation=w['id'], status='pushed')
        for o in old:
            db.update(c, 'esop_push', o['id'], {'status': 'revoked'}, raw=True)
        db.insert(c, 'esop_push', {'doc': d['id'], 'workstation': w['id'], 'version': _ver(d), 'time': now(), 'by': who(user), 'status': 'pushed'}, raw=True)
        n += 1
    if d.get('esop_status') != 'published':
        db.update(c, 'kb_doc', d['id'], {'esop_status': 'published', 'esop_no': d.get('esop_no') or f"ESOP-{d['id']:04d}"}, raw=True)
    return n, wss


@router.post('/api/mes/esop/{did}/push')
def esop_push(did: int, body: dict = Body(default={}), user=Depends(perms.require(P_ESOP))):
    with db.engine.begin() as c:
        d = db.get(c, 'kb_doc', did)
        need(d, _tr('作业指导不存在'), 404)
        need(d.get('esop_status') != 'disabled', _tr('已停用的作业指导不能推送'))
        n, wss = push(c, d, [x for x in (body.get('workstations') or []) if x], user)
        need(n, _tr('没有匹配的工作站：请指定工作站，或给作业指导填工序'))
        notify(c, _tr('作业指导已更新：{t} {v}', t=d['title'], v=_ver(d)), _tr('推送到 {w}，请上岗前阅读确认', w=', '.join(w['code'] for w in wss)[:150]), role='operator',
               link='/station', source=_tr('作业指导'))
    return {'ok': True, 'msg': _tr('已推送到 {n} 个工作站', n=n)}


@router.get('/api/mes/esop/matrix')
def esop_matrix(user=Depends(perms.require('ai.kb_doc.read'))):
    with db.engine.connect() as c:
        docs = [d for d in _sops(c) if (d.get('esop_status') or 'published') == 'published']
        procs = db.rows(c, 'process', order=TABLES['process'].c.code)
        prods = db.rows(c, 'material', TABLES['material'].c.mtype.in_(('fg', 'semi')), order=TABLES['material'].c.code)
        routes = db.rows(c, 'route', status='active')
        steps = defaultdict(set)
        for s in db.rows(c, 'route_step'):
            steps[s['route']].add(s['process'])
        used = {p['id'] for p in procs if any(p['id'] in v for v in steps.values())} or {p['id'] for p in procs}
        cols = [{'key': f"p{p['id']}", 'label': p['name'], 'id': p['id']} for p in procs if p['id'] in used]
        rows = []
        gap = []
        wo_procs = defaultdict(int)
        ot, wt = TABLES['wo_op'], TABLES['work_order']
        for o in c.execute(sa.select(ot.c.process, wt.c.product).join(wt, wt.c.id == ot.c.work_order).where(wt.c.status.in_(('released', 'in_progress')))).all():
            wo_procs[(o[1], o[0])] += 1
        for m in prods:
            r = {'product': f"{m['code']} {m['name']}", 'cells': {}}
            mine = {p for rt in routes if rt['product'] == m['id'] for p in steps[rt['id']]}
            for col in cols:
                if col['id'] not in mine:
                    continue
                n = sum(1 for d in docs if d['process'] == col['id'] and d['product'] in (None, m['id']))
                r['cells'][col['key']] = n
                if not n:
                    gap.append({'product': r['product'], 'process': col['label'], 'active_ops': wo_procs.get((m['id'], col['id']), 0)})
            if r['cells']:
                rows.append(r)
        pushes = db.rows(c, 'esop_push', order=TABLES['esop_push'].c.id.desc(), limit=50)
        attach_labels(c, 'esop_push', pushes)
        ws = db.rows(c, 'workstation')
        covered = {p['workstation'] for p in db.rows(c, 'esop_push', status='pushed')}
        by_shop = defaultdict(lambda: [0, 0])
        lines = {ln['id']: ln for ln in db.rows(c, 'line')}
        shops = {s['id']: s['name'] for s in db.rows(c, 'workshop')}
        for w in ws:
            if not w['equipment']:
                continue
            k = shops.get((lines.get(w['line']) or {}).get('workshop'), _tr('未分配'))
            by_shop[k][1] += 1
            by_shop[k][0] += w['id'] in covered
    cells = [v for r in rows for v in r['cells'].values()]
    gap.sort(key=lambda x: -x['active_ops'])
    return {'columns': cols, 'rows': rows, 'coverage': round(sum(1 for v in cells if v) / len(cells) * 100, 1) if cells else None,
            'pushes': out(pushes), 'workshops': [{'name': k, 'covered': v[0], 'total': v[1], 'pct': round(v[0] / v[1] * 100, 1) if v[1] else None} for k, v in by_shop.items()],
            'queue': gap[:30]}


@router.get('/api/mes/esop/reads')
def esop_reads(team: int = 0, user=Depends(perms.require('esop.esop_read.read'))):
    with db.engine.connect() as c:
        docs = [d for d in _sops(c) if (d.get('esop_status') or 'published') == 'published'][:12]
        et = TABLES['employee']
        emps = db.rows(c, 'employee', *([et.c.team == team] if team else []), order=et.c.code)
        reads = {(r['doc'], r['employee']): r for r in db.rows(c, 'esop_read')}
        rows = []
        for e in emps:
            cells, unread = {}, 0
            for d in docs:
                r = reads.get((d['id'], e['id']))
                st = r['status'] if r and (r['version'] or 'v1') == _ver(d) else ('outdated' if r else 'unread')
                cells[f"d{d['id']}"] = {'status': st, 'score': (r or {}).get('score'), 'at': db.jsonable((r or {}).get('read_at'))}
                unread += st in ('unread', 'outdated')
            scores = [x['score'] for x in cells.values() if x['score'] is not None]
            rows.append({'id': e['id'], 'name': f"{e['code']} {e['name']}", 'cells': cells, 'unread': unread, 'score': round(sum(scores) / len(scores)) if scores else None})
    return {'columns': [{'key': f"d{d['id']}", 'label': f"{d.get('esop_no') or d['title']} {_ver(d)}", 'id': d['id'], 'title': d['title']} for d in docs], 'rows': rows}


def mark_read(c, did, emp_id, score=None, by=None, status='read'):
    d = db.get(c, 'kb_doc', did)
    need(d, _tr('作业指导不存在'), 404)
    r = db.get(c, 'esop_read', doc=did, employee=emp_id)
    vals = {'doc': did, 'employee': emp_id, 'version': _ver(d), 'read_at': now(), 'status': status, 'by': by}
    if score is not None and score != '':
        vals['score'] = int(float(score))
    if r:
        db.update(c, 'esop_read', r['id'], vals, raw=True)
        return r['id']
    return db.insert(c, 'esop_read', vals, raw=True)


@router.post('/api/mes/esop/read')
def esop_read(body: dict = Body(...), user=Depends(current_user)):
    with db.engine.begin() as c:
        emp = employee_of(c, body.get('employee') or user.get('employee'))
        need(emp, _tr('请先上岗（选择员工）'))
        cur = db.get(c, 'esop_read', doc=int(body['doc']), employee=emp['id'])
        need(not cur or cur['status'] != 'banned', _tr('禁岗培训中：请先参加培训，由班长解除'))
        mark_read(c, int(body['doc']), emp['id'], body.get('score'))
    return {'ok': True, 'msg': _tr('已确认阅读')}


@router.post('/api/mes/esop/proxy')
def esop_proxy(body: dict = Body(...), user=Depends(perms.require('esop.esop_read.create'))):
    n = 0
    with db.engine.begin() as c:
        for e in body.get('employees') or []:
            mark_read(c, int(body['doc']), int(e), body.get('score'), by=who(user))
            n += 1
    return {'ok': True, 'msg': _tr('已代确认 {n} 人', n=n)}


@router.post('/api/mes/esop/remind')
def esop_remind(body: dict = Body(default={}), user=Depends(perms.require('esop.esop_read.read'))):
    with db.engine.begin() as c:
        r = esop_reads(user=user)
        n = 0
        for row in r['rows']:
            if body.get('employee') and int(body['employee']) != row['id']:
                continue
            miss = [col['title'] for col in r['columns'] if row['cells'][col['key']]['status'] in ('unread', 'outdated')
                    and (not body.get('doc') or int(body['doc']) == col['id'])]
            if miss:
                notify_employee(c, row['id'], _tr('请阅读作业指导：{t}', t=_tr('、').join(miss)[:150]), level='warn', link='/station', source=_tr('作业指导'))
                n += 1
    return {'ok': True, 'msg': _tr('已提醒 {n} 人', n=n)}


@router.post('/api/mes/esop/ban')
def esop_ban(body: dict = Body(...), user=Depends(perms.require(P_ESOP))):
    with db.engine.begin() as c:
        emp = int(body['employee'])
        if body.get('lift'):
            mark_read(c, int(body['doc']), emp, body.get('score'), by=who(user), status='read')
            msg = _tr('已解除禁岗')
        else:
            mark_read(c, int(body['doc']), emp, body.get('score'), by=who(user), status='banned')
            d = db.get(c, 'kb_doc', int(body['doc']))
            notify_employee(c, emp, _tr('禁岗培训：{t}', t=d['title']), _tr('考核未通过，培训合格前不能在相关工序开工'), level='urgent', source=_tr('作业指导'))
            msg = _tr('已禁岗并安排培训')
    return {'ok': True, 'msg': msg}


@router.get('/api/mes/esop/station')
def esop_station(ws: str = '', employee: int = 0, user=Depends(current_user)):
    with db.engine.connect() as c:
        ids = [w['id'] for w in (db.get(c, 'workstation', code=x.strip()) for x in ws.split(',') if x.strip()) if w]
        pushes = db.rows(c, 'esop_push', TABLES['esop_push'].c.workstation.in_(ids or [-1]), status='pushed')
        emp = employee or user.get('employee')
        res = []
        for did in sorted({p['doc'] for p in pushes}):
            d = db.get(c, 'kb_doc', did)
            if not d:
                continue
            r = db.get(c, 'esop_read', doc=did, employee=emp) if emp else None
            st = r['status'] if r and (r['version'] or 'v1') == _ver(d) else 'unread'
            res.append({'id': d['id'], 'title': d['title'], 'esop_no': d.get('esop_no'), 'version': _ver(d), 'status': st, 'content': (d['content'] or '')[:1500],
                        'file_type': d.get('file_type')})
    return {'items': res}


# ───────────────────────── 工艺参数包 ─────────────────────────
@saved('param_item')
def _item_saved(c, rid, user, op):
    it = db.get(c, 'param_item', rid)
    _count(c, it['pack'])


@deleted('param_item')
def _item_deleted(c, row):
    _count(c, row['pack'])


@saved('param_pack')
def _pack_saved(c, rid, user, op):
    p = db.get(c, 'param_pack', rid)
    if not p['author']:
        db.update(c, 'param_pack', rid, {'author': who(user)}, raw=True)
    _count(c, rid)


def _count(c, pid):
    items = db.rows(c, 'param_item', pack=pid)
    db.update(c, 'param_pack', pid, {'n_all': len(items), 'n_on': sum(1 for i in items if i['enabled'] is not False)}, raw=True)


def _siblings(c, p):
    pt = TABLES['param_pack']
    cond = [pt.c.product == p['product'], pt.c.id != p['id']]
    for k in ('process', 'tooling', 'equipment'):
        cond.append(pt.c[k] == p[k] if p[k] else pt.c[k].is_(None))
    return db.rows(c, 'param_pack', *cond)


@action('param_pack', 'activate')
def _pp_activate(c, p, body, user):
    need(db.rows(c, 'param_item', pack=p['id']), _tr('参数包里还没有参数'))
    for s in _siblings(c, p):
        if s['status'] == 'active':
            db.update(c, 'param_pack', s['id'], {'status': 'obsolete'}, raw=True)
    db.update(c, 'param_pack', p['id'], {'status': 'active', 'effective': p['effective'] or today()}, raw=True)
    return {'msg': _tr('已生效（V{v}），旧版本已作废', v=p['version'])}


@action('param_pack', 'revise')
def _pp_revise(c, p, body, user):
    v = max([s['version'] or 1 for s in _siblings(c, p)] + [p['version'] or 1]) + 1
    nid = db.insert(c, 'param_pack', {**{k: p[k] for k in ('product', 'process', 'route', 'tooling', 'equipment', 'ppap', 'stations', 'esop')}, 'version': v,
                                      'status': 'draft', 'author': who(user), 'change_note': body.get('note') or ''}, raw=True)
    for it in db.rows(c, 'param_item', pack=p['id']):
        db.insert(c, 'param_item', {k: it[k] for k in ('seq', 'name', 'pcode', 'std', 'lo', 'hi', 'unit', 'tag', 'enabled', 'alarm')} | {'pack': nid}, raw=True)
    _count(c, nid)
    n = db.get(c, 'param_pack', nid)
    return {'msg': _tr('已复制为新版本 {c} V{v}（草稿）', c=n['code'], v=v), 'id': nid}


@action('param_pack', 'obsolete')
def _pp_obsolete(c, p, body, user):
    db.update(c, 'param_pack', p['id'], {'status': 'obsolete'}, raw=True)
    return {'msg': _tr('已作废')}


def _fmt(it):
    rng = '' if it['lo'] is None and it['hi'] is None else f" ({'' if it['lo'] is None else it['lo']}–{'' if it['hi'] is None else it['hi']})"
    return f"{'' if it['std'] is None else it['std']} {it['unit'] or ''}".strip() + rng


@action('param_pack', 'push')
def _pp_push(c, p, body, user):
    need(p['status'] == 'active', _tr('只有生效中的参数包能下发'))
    stations = body.get('stations') or p['stations'] or ''
    items = [i for i in db.rows(c, 'param_item', order=TABLES['param_item'].c.seq, pack=p['id']) if i['enabled'] is not False]
    params = {i['name']: _fmt(i) for i in items}
    n_steps = 0
    route = db.get(c, 'route', p['route']) if p['route'] else db.get(c, 'route', product=p['product'], status='active')
    if route and p['process']:
        for s in db.rows(c, 'route_step', route=route['id'], process=p['process']):
            db.update(c, 'route_step', s['id'], {'params': {**(s['params'] or {}), **params}}, raw=True)
            n_steps += 1
    db.update(c, 'param_pack', p['id'], {'pushed_at': now(), 'stations': stations[:190]}, raw=True)
    for eq in station_equipment(c, stations):
        notify(c, _tr('工艺参数已下发：{c} V{v} → {e}', c=p['code'], v=p['version'], e=eq['code']), _tr('、').join(f'{k} {v}' for k, v in params.items())[:500],
               role='operator', link='/station', source=_tr('工艺参数'))
    if p['esop']:
        d = db.get(c, 'kb_doc', p['esop'])
        if d:
            push(c, d, [x.strip() for x in stations.split(',') if x.strip()], user)
    return {'msg': _tr('已下发：{n} 个参数写入工艺步骤（工位终端显示），越限报警已启用', n=len(params)) if n_steps else _tr('已下发 {n} 个参数（没有匹配的工艺步骤）', n=len(params))}


@action('param_pack', 'import_iot')
def _pp_import(c, p, body, user):
    eid = int(body.get('equipment') or p['equipment'] or 0)
    need(eid, _tr('请选择设备'))
    have = {i['tag'] for i in db.rows(c, 'param_item', pack=p['id'])}
    tags = db.rows(c, 'tag_point', equipment=eid)
    from ..schema import tag_latest
    latest = {r.name: r.num for r in c.execute(sa.select(tag_latest.c.name, tag_latest.c.num).where(tag_latest.c.equipment == eid)).all()}
    n = 0
    seq = len(have) + 1
    for t in tags:
        if t['role'] not in ('temp', 'load', 'power', 'quality', 'other') or t['name'] in have:
            continue
        v = latest.get(t['name'])
        db.insert(c, 'param_item', {'pack': p['id'], 'seq': seq, 'name': t['desc'] or t['name'], 'pcode': t['name'], 'std': v, 'unit': t['unit'], 'tag': t['name'],
                                    'enabled': True, 'alarm': False}, raw=True)
        seq += 1
        n += 1
    _count(c, p['id'])
    return {'msg': _tr('已从物模型导入 {n} 个参数（请补上下限后再启用报警）', n=n)}


ALARM_PREFIX = '工艺参数越限'


@tick(60, 'param_limits')
def check_limits():
    """生效且已下发的参数包：采集点最新值超出上下限 → 报警；回到范围 → 结束报警。"""
    from ..schema import tag_latest
    t = now()
    with db.engine.begin() as c:
        at = TABLES['alarm']
        packs = db.rows(c, 'param_pack', TABLES['param_pack'].c.pushed_at.isnot(None), status='active')
        for p in packs:
            eqs = [db.get(c, 'equipment', p['equipment'])] if p['equipment'] else station_equipment(c, p['stations'])
            for it in db.rows(c, 'param_item', pack=p['id']):
                if not it['tag'] or not it['alarm'] or it['enabled'] is False or (it['lo'] is None and it['hi'] is None):
                    continue
                for eq in [e for e in eqs if e]:
                    v = c.execute(sa.select(tag_latest.c.num).where((tag_latest.c.equipment == eq['id']) & (tag_latest.c.name == it['tag']))).scalar()
                    prefix = _tr('{p}：{n}', p=_tr(ALARM_PREFIX), n=it['name'])
                    open_ = db.rows(c, 'alarm', at.c.end.is_(None), at.c.msg.like(prefix + '%'), equipment=eq['id'])
                    bad = v is not None and ((it['lo'] is not None and v < it['lo']) or (it['hi'] is not None and v > it['hi']))
                    if bad and not open_:
                        db.insert(c, 'alarm', {'equipment': eq['id'], 'msg': (prefix + f" {v:g} [{'' if it['lo'] is None else it['lo']}, {'' if it['hi'] is None else it['hi']}]")[:190],
                                               'start': t}, raw=True)
                    elif not bad and open_ and v is not None:
                        for a in open_:
                            db.update(c, 'alarm', a['id'], {'end': t, 'dur_s': (t - a['start']).total_seconds()}, raw=True)
