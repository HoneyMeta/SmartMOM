"""质量：设备自动检验入库、不合格品闭环、SPC、检验单判定、8D。"""
from ..i18n import _tr
import math
from datetime import datetime, timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException

from .. import audit, crud, db
from ..auth import current_user
from ..crud import HOOKS, action, view
from ..db import clock
from ..schema import TABLES

router = APIRouter()

# ---------------- 不合格品"待处理"的唯一口径 ----------------
# 待处置（open）和评审中/返修中（reviewing）都算"待处理"；只有关闭的不算。首页计数、提醒、日报、不合格品页"待处理"视图都用这里，
# 以前首页按"未关闭"计数、页面却按 status=open 过滤，返修中的单子（reviewing）只计数不显示，造成"首页 359 条、列表为空"。
NCR_PENDING_STATUS = ('open', 'reviewing')
NCR_PENDING_LINK = '/e/ncr?view=pending'


@view('ncr', 'pending', '待处理（待处置 + 评审/返修中）')
def ncr_pending(t=None):
    t = TABLES['ncr'] if t is None else t
    return sa.or_(t.c.status.in_(NCR_PENDING_STATUS), t.c.status.is_(None))


@view('ncr', 'closed', '已关闭')
def ncr_closed(t=None):
    t = TABLES['ncr'] if t is None else t
    return t.c.status == 'closed'


@view('ncr', 'rework', '返修中')
def ncr_in_rework(t=None):
    t = TABLES['ncr'] if t is None else t
    return (t.c.status == 'reviewing') & (t.c.disposition == 'rework')


def ncr_pending_count(c) -> int:
    nt = TABLES['ncr']
    return c.execute(sa.select(sa.func.count()).select_from(nt).where(ncr_pending(nt))).scalar() or 0


@router.get('/api/quality/ncr/counts')
def ncr_counts(user=Depends(current_user)):
    """不合格品页签计数：和首页用同一个口径。"""
    nt = TABLES['ncr']
    with db.engine.connect() as c:
        n = lambda cond: c.execute(sa.select(sa.func.count()).select_from(nt).where(cond)).scalar() or 0     # noqa: E731
        return {'pending': n(ncr_pending(nt)), 'open': n(nt.c.status == 'open'), 'rework': n(ncr_in_rework(nt)),
                'reviewing': n(nt.c.status == 'reviewing'), 'closed': n(ncr_closed(nt)), 'all': n(sa.true()), 'link': NCR_PENDING_LINK}


CAUSE_KEYS = [('毛刺返修', 'D09'), ('冷隔', 'D03'), ('球化', 'D04'), ('内腔', 'D05'), ('残余毛刺', 'D06'), ('缸孔', 'D07'), ('断刀', 'D08'), ('误报', 'D10'),
              ('气孔', 'D01'), ('缩松', 'D02')]


def defect_id(c, cause: str):
    for k, code in CAUSE_KEYS:
        if k in (cause or ''):
            r = db.get(c, 'defect_code', code=code)
            return r['id'] if r else None
    return None


def _template(c, char_or_code):
    return db.get(c, 'insp_template', code=char_or_code)


# ---------------- 设备自动检验 ----------------
def auto_measure(c, part, station, char, value, ts):
    """在线测量（如 CNC 测头测缸孔）：每台设备每小时一张检验单，逐件追加测量值。"""
    it = db.get(c, 'insp_item', char=char)
    lo, hi = (it['lo'], it['hi']) if it else (None, None)
    ok = (lo is None or value >= lo) and (hi is None or value <= hi)
    rt = TABLES['insp_record']
    hour = ts.replace(minute=0, second=0, microsecond=0)
    tpl = it['template'] if it else None
    rid = c.execute(sa.select(rt.c.id).where((rt.c.station == station) & (rt.c.source == 'auto') & (rt.c.time == hour) & (rt.c.itype == 'IPQC'))).scalar()
    if rid:
        c.execute(rt.update().where(rt.c.id == rid).values(qty_sample=rt.c.qty_sample + 1, qty_ng=rt.c.qty_ng + (0 if ok else 1),
                                                          result=sa.case((rt.c.qty_ng + (0 if ok else 1) > 0, 'NG'), else_='OK'), updated_at=ts))
    else:
        rid = db.insert(c, 'insp_record', {'template': tpl, 'itype': 'IPQC', 'work_order': part.get('work_order'), 'station': station, 'qty_sample': 1,
                                           'qty_ng': 0 if ok else 1, 'result': 'OK' if ok else 'NG', 'time': hour, 'source': 'auto',
                                           'remark': _tr('{station} 在线测量（每小时汇总）', station=station)}, raw=True)
    c.execute(TABLES['insp_value'].insert().values(record=rid, item=it['id'] if it else None, char=char, value=value, text=part['sn'], ok=ok,
                                                   created_at=ts, updated_at=ts))


def auto_inspection(c, part, station, result, cause, ts):
    tpl = db.get(c, 'insp_template', code='T-ENDO')
    rid = db.insert(c, 'insp_record', {'template': tpl['id'] if tpl else None, 'itype': 'IPQC', 'work_order': part.get('work_order'), 'sn': part['sn'],
                                       'station': station, 'qty_sample': 1, 'qty_ng': 1 if result == 'NG' else 0, 'result': result or 'pending',
                                       'time': ts, 'source': 'auto', 'remark': cause}, raw=True)
    c.execute(TABLES['insp_value'].insert().values(record=rid, char='ENDO', text=cause or 'OK', ok=result == 'OK', created_at=ts, updated_at=ts))
    nt = TABLES['ncr']
    rw = TABLES['rework']
    if result == 'NG':
        # 返修后复检仍不合格：返修单记上复检结论（完整记录），再按新的不合格登记
        r = c.execute(sa.select(rw.c.id).where((rw.c.sn == part['sn']) & (rw.c.result == 'doing')).order_by(rw.c.id.desc()).limit(1)).scalar()
        if r:
            c.execute(rw.update().where(rw.c.id == r).values(result='fail', recheck=rid, recheck_result='NG', recheck_by=station or _tr('检测站'), recheck_at=ts,
                                                           finished_at=sa.func.coalesce(rw.c.finished_at, ts), updated_at=ts))
        db.insert(c, 'ncr', {'sn': part['sn'], 'work_order': part.get('work_order'), 'material': part.get('product'), 'qty': 1,
                             'defect': defect_id(c, cause), 'station': station, 'found_at': ts, 'found_by': _tr('内窥检测站'), 'source': 'auto',
                             'disposition': 'pending', 'status': 'open', 'root_cause': cause}, raw=True)
    else:
        # 返修后复检合格：关闭返修和 NCR
        r = c.execute(sa.select(rw).where((rw.c.sn == part['sn']) & (rw.c.result == 'doing')).order_by(rw.c.id.desc()).limit(1)).mappings().first()
        if r:
            c.execute(rw.update().where(rw.c.id == r['id']).values(result='ok', updated_at=ts, remark=_tr('复检合格'), recheck=rid, recheck_result='OK',
                                                                  recheck_by=station or _tr('检测站'), recheck_at=ts, finished_at=r['finished_at'] or ts))
            if r['ncr']:
                c.execute(nt.update().where(nt.c.id == r['ncr']).values(status='closed', closed_at=ts, action=_tr('返修后复检合格')))


def on_rework(c, part, station, reason, ts):
    nt = TABLES['ncr']
    n = c.execute(sa.select(nt).where((nt.c.sn == part['sn']) & (nt.c.status != 'closed')).order_by(nt.c.id.desc()).limit(1)).mappings().first()
    if n:
        c.execute(nt.update().where(nt.c.id == n['id']).values(disposition='rework', status='reviewing', updated_at=ts))
    db.insert(c, 'rework', {'ncr': n['id'] if n else None, 'sn': part['sn'], 'station': _tr('去毛刺单元'), 'result': 'doing', 'time': ts,
                            'remark': _tr('自动返修：{reason}', reason=reason)}, raw=True)


def on_scrap(c, part, station, cause, ts):
    nt = TABLES['ncr']
    n = c.execute(sa.select(nt).where((nt.c.sn == part['sn']) & (nt.c.status != 'closed')).order_by(nt.c.id.desc()).limit(1)).mappings().first()
    if n:
        c.execute(nt.update().where(nt.c.id == n['id']).values(disposition='scrap', status='closed', closed_at=ts, action=_tr('判废：{cause}', cause=cause)))
        rw = TABLES['rework']
        c.execute(rw.update().where((rw.c.sn == part['sn']) & (rw.c.result == 'doing')).values(result='fail', updated_at=ts))
    else:
        db.insert(c, 'ncr', {'sn': part['sn'], 'work_order': part.get('work_order'), 'material': part.get('product'), 'qty': 1,
                             'defect': defect_id(c, cause), 'station': station, 'found_at': ts, 'found_by': station, 'source': 'auto',
                             'disposition': 'scrap', 'status': 'closed', 'root_cause': cause, 'closed_at': ts, 'action': _tr('系统判废')}, raw=True)


# ---------------- 人工检验单：按项目上下限自动判定 ----------------
def judge_record(c, rid, user=None):
    vals = db.rows(c, 'insp_value', record=rid)
    if not vals:
        return
    items = {i['id']: i for i in db.rows(c, 'insp_item', TABLES['insp_item'].c.id.in_([v['item'] for v in vals if v['item']]))} if vals else {}
    ng = 0
    for v in vals:
        it = items.get(v['item'])
        ok = v['ok']
        if it and v['value'] is not None:
            ok = (it['lo'] is None or v['value'] >= it['lo']) and (it['hi'] is None or v['value'] <= it['hi'])
            c.execute(TABLES['insp_value'].update().where(TABLES['insp_value'].c.id == v['id']).values(ok=ok))
        if ok is False:
            ng += 1
    rec = db.get(c, 'insp_record', rid)
    res = 'NG' if ng else 'OK'
    db.update(c, 'insp_record', rid, {'qty_ng': max(rec['qty_ng'] or 0, 1 if ng else 0), 'result': res}, raw=True)
    if ng and rec['sn'] and not db.get(c, 'ncr', sn=rec['sn'], status='open'):
        db.insert(c, 'ncr', {'sn': rec['sn'], 'lot': rec['lot'], 'work_order': rec['work_order'], 'qty': 1, 'station': rec['station'],
                             'found_at': rec['time'] or clock.now(), 'found_by': _tr('检验员'), 'source': 'manual', 'disposition': 'pending', 'status': 'open'}, raw=True)


def put_values(c, rec, values, now) -> list:
    """写入一张检验单的检验值（原来的先删掉），返回还没有填写的项目名称，没填的不留空行。
    有上下限的要有实测值（量不了的可以直接给 ok=false），没有上下限的要选合格 / 不合格或者写文字结果；没写文字结果的带检验标准。"""
    t = TABLES['insp_value']
    c.execute(t.delete().where(t.c.record == rec['id']))
    left = []
    for v in values or []:
        it = db.get(c, 'insp_item', int(v['item'])) if v.get('item') else None
        val, text = v.get('value'), (v.get('text') or '').strip() or None
        val = float(val) if val not in (None, '') else None
        limits = it is not None and (it['lo'] is not None or it['hi'] is not None)
        ok = None if val is not None else v['ok'] if v.get('ok') is not None else True if text else None
        if val is None and (ok is None or (limits and ok)):
            left.append(it['name'] if it else '')
            continue
        if text is None and it and not limits and val is None:
            text = it['std']
        c.execute(t.insert().values(record=rec['id'], item=it['id'] if it else None, char=it['char'] if it else None, value=val, text=text, ok=ok,
                                    gauge=int(v['gauge']) if v.get('gauge') else rec.get('gauge'), created_at=now, updated_at=now))
    return left


@router.post('/api/quality/record/{rid}/values')
def save_values(rid: int, body: dict, user=Depends(current_user)):
    """检验录入：[{item, value|ok|text}] → 自动判定。还有没填的项目：已经有不合格就判不合格，否则保持待判。返回 left = 没填的项数。"""
    with db.engine.begin() as c:
        rec = db.get(c, 'insp_record', rid)
        if not rec:
            raise HTTPException(404, _tr('检验单不存在'))
        from .iatf import check_gauges
        check_gauges(c, body.get('values', []), rec)          # 量具必须有效（IATF：过期锁定的量具不能用于检验）
        left = put_values(c, rec, body.get('values'), rec['time'] or clock.now())
        judge_record(c, rid, user)
        res = db.get(c, 'insp_record', rid)['result']
        if left and res != 'NG' or left and len(left) == len(body['values']):
            res = 'pending'
            db.update(c, 'insp_record', rid, {'result': res}, raw=True)
        if rec.get('task') in ('todo', 'claimed', 'done'):          # 判完的任务不再算待检
            task = 'done' if res in ('OK', 'NG') else 'claimed' if rec['task'] == 'done' else rec['task']
            if task != rec['task']:
                db.update(c, 'insp_record', rid, {'task': task}, raw=True)
            if rec.get('group'):
                from ..qms_ext.insp import refresh_group
                refresh_group(c, rec['group'])
        return {'ok': True, 'record': res, 'left': len(left)}


# ---------------- NCR 处置 ----------------
@action('ncr', 'rework')
def _ncr_rework(c, r, body, user):
    db.update(c, 'ncr', r['id'], {'disposition': 'rework', 'status': 'reviewing'}, raw=True)
    db.insert(c, 'rework', {'ncr': r['id'], 'sn': r['sn'], 'station': body.get('station') or _tr('返修台'), 'result': 'doing', 'time': clock.now(),
                            'remark': body.get('remark') or _tr('{v} 安排返修', v=user['name'] or user['username'])}, raw=True)


@action('ncr', 'scrap')
def _ncr_scrap(c, r, body, user):
    db.update(c, 'ncr', r['id'], {'disposition': 'scrap', 'status': 'closed', 'closed_at': clock.now(), 'action': body.get('remark') or _tr('评审判废')}, raw=True)
    if r['sn']:
        pt = TABLES['part']
        c.execute(pt.update().where(pt.c.sn == r['sn']).values(status='scrap', scrap_cause=_tr('NCR 判废')))
    post_ncr_qty(c, r, user)


@action('ncr', 'concession')
def _ncr_con(c, r, body, user):
    db.update(c, 'ncr', r['id'], {'disposition': 'concession', 'status': 'closed', 'closed_at': clock.now(),
                                  'action': body.get('remark') or _tr('让步接收（{v}）', v=user['name'] or user['username'])}, raw=True)
    post_ncr_qty(c, r, user)


@action('ncr', 'close')
def _ncr_close(c, r, body, user):
    if r['disposition'] == 'rework':
        # 返修的单子：必须有返修记录、返修完成且复检合格，才能关闭（返修复检记录完整）
        rws = db.rows(c, 'rework', order=TABLES['rework'].c.id.desc(), ncr=r['id'])
        if not rws:
            raise HTTPException(409, _tr('这张单子处置为返修，但还没有返修记录，不能关闭'))
        last = rws[0]
        if last['recheck_result'] != 'OK':
            raise HTTPException(409, _tr('返修单 {code} 还没有复检合格（{v}），不能关闭；请先在返修记录里点"返修完成"再"复检"', code=last['code'], v=_tr('复检不合格') if last['recheck_result'] == 'NG' else _tr('待复检')))
    db.update(c, 'ncr', r['id'], {'status': 'closed', 'closed_at': clock.now()}, raw=True)
    post_ncr_qty(c, r, user)


# ---------------- 不合格品关闭：按处置结果回写工序 / 工单数量 ----------------
# 只回写报工时登记的不良（ncr.report → 那条报工的工序，这些件在报工时记进了那道工序的“不良”）：
#   返修复检合格 / 让步接收 → 回到那道工序的合格（不良相应减少；够计划数本道完成、下道可开工）；判报废 → 工单报废数。
# ncr.post_good / post_scrap 记已经回写了多少：重复关闭、重开后再关闭只补差额，不会重复回写；每次回写记审计（工序 / 工单，改前 → 改后）。
# 不回写：设备采集登记的不合格品（那条线的数量按零件事件累计：复检合格再过一次检测站、报废事件加工单报废，回写会重复计数）、
# 检验 / 来料 / 委外 / 手工登记的（这些件不在报工累计里）；2.0.1 之前就关闭的单子是历史数据，不补回写。
# 降级使用、挑选等扩展处置不知道最终合格多少，不回写。
NCR_GOOD_DISP = ('rework', 'concession')


def _qty(v):
    try:
        return int(float(v or 0))
    except (TypeError, ValueError):
        return 0


def ncr_report(c, n):
    """不合格品对应的报工记录：报工时登记的直接记在 ncr.report；2.0.1 之前登记的按“同一工单、发现时间 = 报工时间、数量 = 报工不良数”
    找回（报工和它登记的不合格品是同一时刻写进去的）。"""
    if n.get('report'):
        return db.get(c, 'report', n['report'])
    if n.get('source') != 'manual' or not n.get('work_order') or not n.get('found_at'):
        return None
    rt = TABLES['report']
    r = c.execute(sa.select(rt).where((rt.c.work_order == n['work_order']) & (rt.c.start == n['found_at']) & (rt.c.qty_ng == _qty(n.get('qty')))
                                      & (rt.c.source != 'auto')).order_by(rt.c.id).limit(1)).mappings().first()
    return dict(r) if r else None


def report_ncr(c, r):
    """反过来：这条报工登记的不合格品（ncr.report；2.0.1 之前的按“同一工单、发现时间 = 报工时间、数量 = 报工不良数”找）。"""
    nt = TABLES['ncr']
    n = db.rows(c, 'ncr', order=nt.c.id, limit=1, report=r['id'])
    if not n and r.get('work_order') and r.get('start') and _qty(r.get('qty_ng')):
        n = db.rows(c, 'ncr', nt.c.report.is_(None), order=nt.c.id, limit=1, work_order=r['work_order'], found_at=r['start'], qty=_qty(r.get('qty_ng')),
                    source='manual')
    return n[0] if n else None


def ncr_target(c, n):
    """关闭的不合格品应回写的 (合格, 报废) 件数；没关闭返回 None。"""
    if n.get('status') != 'closed':
        return None
    q = _qty(n.get('qty'))
    d = n.get('disposition')
    if d == 'rework':          # 返修：最后一次复检合格才算回到合格
        last = db.rows(c, 'rework', order=TABLES['rework'].c.id.desc(), limit=1, ncr=n['id'])
        return (q, 0) if last and last[0]['recheck_result'] == 'OK' else (0, 0)
    if d in NCR_GOOD_DISP:
        return (q, 0)
    if d == 'scrap':
        return (0, q)
    return (0, 0)


def ncr_post(c, before, after, user=None):
    """按改后的样子（after）回写数量，before 是改前的行。返回要一起存进 ncr 的 {report, post_good, post_scrap}；不回写的返回 None。"""
    tgt = ncr_target(c, after)
    if tgt is None:
        return None
    if before.get('status') == 'closed' and before.get('post_good') is None and before.get('post_scrap') is None:
        return None            # 2.0.1 之前就关闭了的（历史数据）：当时没回写，现在补填原因、再点关闭都不动
    rp = ncr_report(c, before)
    op = db.get(c, 'wo_op', rp['wo_op']) if rp and rp.get('wo_op') else None
    if not op or op['work_order'] != before.get('work_order'):
        return None
    dg, ds = tgt[0] - _qty(before.get('post_good')), tgt[1] - _qty(before.get('post_scrap'))
    now = clock.now()
    detail = {'action': _tr('不合格品处置回写'), 'ncr': before.get('code'), 'disposition': after.get('disposition'), 'qty': _qty(after.get('qty')),
              'report': rp.get('code')}
    if dg:
        opt = TABLES['wo_op']
        g0, n0 = _qty(op['qty_good']), _qty(op['qty_ng'])
        g1, n1 = g0 + dg, max(0, n0 - dg)
        vals = {'qty_good': g1, 'qty_ng': n1, 'updated_at': now}
        diff = {'qty_good': [g0, g1], 'qty_ng': [n0, n1]}
        if dg > 0 and op['status'] != 'done' and g1 >= (op['qty_plan'] or 0):          # 和报工一样：合格够计划数本道完成，下道可开工
            vals.update(status='done', act_end=now)
            diff['status'] = [op['status'], 'done']
        c.execute(opt.update().where(opt.c.id == op['id']).values(**vals))
        if vals.get('status') == 'done':
            nxt = db.rows(c, 'wo_op', opt.c.seq > op['seq'], order=opt.c.seq, limit=1, work_order=op['work_order'])
            if nxt and nxt[0]['status'] == 'waiting':
                db.update(c, 'wo_op', nxt[0]['id'], {'status': 'ready'}, raw=True)
        audit.audit(c, 'ncr_post', 'wo_op', op['id'], diff=diff, detail=detail, user=user)
    if ds:
        wot = TABLES['work_order']
        wo = db.get(c, 'work_order', op['work_order'])
        s0 = _qty(wo['qty_scrap'])
        s1 = max(0, s0 + ds)
        c.execute(wot.update().where(wot.c.id == wo['id']).values(qty_scrap=s1, updated_at=now))
        audit.audit(c, 'ncr_post', 'work_order', wo['id'], diff={'qty_scrap': [s0, s1]}, detail=detail, user=user)
    return {'report': rp['id'], 'post_good': tgt[0], 'post_scrap': tgt[1]}


def post_ncr_qty(c, before, user=None):
    """处置动作把不合格品关闭之后调用（before 是动作执行前的行）。"""
    after = db.get(c, 'ncr', before['id'])
    vals = ncr_post(c, before, after, user) if after else None
    if vals:
        db.update(c, 'ncr', before['id'], vals, raw=True)
    return vals


def _ncr_before_update(c, entity, row, data, user):
    """通用表单改不合格品（直接把状态改成已关闭、关闭后改数量 / 处置）：同一事务里按改后的样子回写，回写数随这次修改一起存。"""
    if entity == 'ncr':
        vals = ncr_post(c, row, {**row, **data}, user)
        if vals:
            data.update(vals)


if _ncr_before_update not in crud.BEFORE_UPDATE:
    crud.BEFORE_UPDATE.append(_ncr_before_update)


@action('ncr', 'to8d')
def _ncr_8d(c, r, body, user):
    d = db.get(c, 'defect_code', r['defect']) if r['defect'] else None
    rid = db.insert(c, 'report_8d', {'title': _tr('{v}（{code}）', v=d['name'] if d else _tr('质量问题'), code=r['code']), 'ncr': r['id'], 'defect': r['defect'], 'status': 'draft'}, raw=True)
    return {'id': rid, 'msg': _tr('已创建 8D 报告，可以点"AI 起草"')}


@action('report_8d', 'ai_draft')
def _8d_ai(c, r, body, user):
    from . import cross
    draft = cross.draft_8d(c, r)
    db.update(c, 'report_8d', r['id'], {**draft, 'ai_generated': True}, raw=True)
    return {'msg': _tr('已生成草稿，请评审修改')}


# ---------------- SPC ----------------
A2 = {2: 1.880, 3: 1.023, 4: 0.729, 5: 0.577, 6: 0.483}
D3 = {2: 0, 3: 0, 4: 0, 5: 0, 6: 0}
D4 = {2: 3.267, 3: 2.574, 4: 2.282, 5: 2.114, 6: 2.004}
d2 = {2: 1.128, 3: 1.693, 4: 2.059, 5: 2.326, 6: 2.534}


def western_electric(xs, cl, sigma):
    """判异规则（前四条）：返回 [(索引, 规则说明)]。"""
    out = []
    for i, x in enumerate(xs):
        if abs(x - cl) > 3 * sigma:
            out.append((i, _tr('规则1：超出控制限')))
        if i >= 8 and all((v - cl) > 0 for v in xs[i - 8:i + 1]) or i >= 8 and all((v - cl) < 0 for v in xs[i - 8:i + 1]):
            out.append((i, _tr('规则2：连续 9 点在中心线同侧')))
        if i >= 5:
            w = xs[i - 5:i + 1]
            if all(w[k] < w[k + 1] for k in range(5)) or all(w[k] > w[k + 1] for k in range(5)):
                out.append((i, _tr('规则3：连续 6 点递增或递减')))
        if i >= 2:
            w = xs[i - 2:i + 1]
            if sum(1 for v in w if v - cl > 2 * sigma) >= 2 or sum(1 for v in w if cl - v > 2 * sigma) >= 2:
                out.append((i, _tr('规则5：3 点中 2 点在 2σ 外')))
    return out


@router.get('/api/quality/spc')
def spc(char: str = 'BORE_DIA', station: str = '', n: int = 125, sub: int = 5, user=Depends(current_user)):
    vt, rt = TABLES['insp_value'], TABLES['insp_record']
    with db.engine.connect() as c:
        q = sa.select(vt.c.value, vt.c.created_at, vt.c.text, rt.c.station).join(rt, rt.c.id == vt.c.record).where((vt.c.char == char) & vt.c.value.isnot(None))
        if station:
            q = q.where(rt.c.station == station)
        data = list(reversed(c.execute(q.order_by(vt.c.id.desc()).limit(n)).all()))
        it = db.get(c, 'insp_item', char=char)
        stations = [r[0] for r in c.execute(sa.select(rt.c.station).join(vt, vt.c.record == rt.c.id).where(vt.c.char == char).distinct()).all() if r[0]]
        chars = [r[0] for r in c.execute(sa.select(TABLES['insp_item'].c.char, TABLES['insp_item'].c.name).where(TABLES['insp_item'].c.char.isnot(None))).all()]
    xs = [float(d[0]) for d in data]
    if len(xs) < sub * 4:
        return {'enough': False, 'count': len(xs), 'stations': stations, 'chars': chars}
    groups = [xs[i:i + sub] for i in range(0, len(xs) - len(xs) % sub, sub)]
    xbar = [sum(g) / len(g) for g in groups]
    rng = [max(g) - min(g) for g in groups]
    xbb, rbar = sum(xbar) / len(xbar), sum(rng) / len(rng)
    sigma_w = rbar / d2[sub]
    mean = sum(xs) / len(xs)
    sd = math.sqrt(sum((x - mean) ** 2 for x in xs) / (len(xs) - 1))
    lsl, usl = (it['lo'], it['hi']) if it else (None, None)
    cap = {}
    if lsl is not None and usl is not None:
        cap = {'Cp': (usl - lsl) / (6 * sigma_w), 'Cpk': min(usl - xbb, xbb - lsl) / (3 * sigma_w),
               'Pp': (usl - lsl) / (6 * sd), 'Ppk': min(usl - mean, mean - lsl) / (3 * sd)}
    rules = western_electric(xbar, xbb, sigma_w / math.sqrt(sub))
    hist = {}
    if xs:
        lo, hi = min(xs + ([lsl] if lsl is not None else [])), max(xs + ([usl] if usl is not None else []))
        bins = 20
        w = (hi - lo) / bins or 1
        cnt = [0] * bins
        for x in xs:
            cnt[min(bins - 1, int((x - lo) / w))] += 1
        hist = {'edges': [lo + i * w for i in range(bins + 1)], 'counts': cnt}
    return {'enough': True, 'count': len(xs), 'char': char, 'name': it['name'] if it else char, 'unit': it['unit'] if it else '', 'lsl': lsl, 'usl': usl,
            'xbar': xbar, 'r': rng, 'xbb': xbb, 'rbar': rbar, 'ucl_x': xbb + A2[sub] * rbar, 'lcl_x': xbb - A2[sub] * rbar,
            'ucl_r': D4[sub] * rbar, 'lcl_r': D3[sub] * rbar, 'mean': mean, 'sd': sd, 'sigma_w': sigma_w, **{k: round(v, 3) for k, v in cap.items()},
            'rules': [{'i': i, 'rule': r} for i, r in rules], 'hist': hist, 'stations': stations, 'chars': chars,
            'times': [db.jsonable(data[min(len(data) - 1, i * sub + sub - 1)][1]) for i in range(len(groups))], 'sub': sub}


@router.get('/api/quality/summary')
def summary(days: int = 7, user=Depends(current_user)):
    """质量概览：不良分布、各工位不良率、NCR 状态。"""
    nt, dt = TABLES['ncr'], TABLES['defect_code']
    since = clock.now() - timedelta(days=days)
    with db.engine.connect() as c:
        pareto = [{'name': r[0] or _tr('未分类'), 'n': r[1]} for r in c.execute(
            sa.select(dt.c.name, sa.func.count()).select_from(nt.outerjoin(dt, dt.c.id == nt.c.defect)).where(nt.c.found_at >= since)
            .group_by(dt.c.name).order_by(sa.func.count().desc())).all()]
        status = {r[0]: r[1] for r in c.execute(sa.select(nt.c.status, sa.func.count()).group_by(nt.c.status)).all()}
        disp = {r[0]: r[1] for r in c.execute(sa.select(nt.c.disposition, sa.func.count()).where(nt.c.found_at >= since).group_by(nt.c.disposition)).all()}
        rt = TABLES['insp_record']
        fpy = c.execute(sa.select(sa.func.sum(rt.c.qty_sample), sa.func.sum(rt.c.qty_ng)).where((rt.c.time >= since) & (rt.c.sn.isnot(None)))).first()
    return {'pareto': pareto, 'status': status, 'disposition': disp,
            'endo': {'total': fpy[0] or 0, 'ng': fpy[1] or 0, 'rate': round((fpy[1] or 0) / max(1, fpy[0] or 0), 4)}}


def _after_template_item(c, rid, user):
    pass


HOOKS[('insp_record', 'after_save')] = lambda c, rid, user: None
