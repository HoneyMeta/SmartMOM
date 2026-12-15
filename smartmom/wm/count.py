"""盘点：方案 → 盘点单（生成 / 开盘时快照账面、明盘 / 暗盘、冻结库位或全仓）→ 录入 → 超阈值复盘（第 2 / 3 轮，判定以最后一轮 / 两轮一致为准）
→ 审核 → 下推盘盈 / 盘亏单（BOTP-34）→ 调账过账 → 差异报告；循环盘点计划（ABC 频次排期，后台按期生成盘点单）。"""
import random
from collections import Counter
from datetime import date, timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import crud, db
from ..crud import action
from ..i18n import _tr
from ..schema import TABLES
from ..schema_wm import DIFF_REASON
from . import common as K, params as P, stockops as S

NO_REASON = '未填原因'
PROG_DONE = {'entered': '录入完成', 'posted': '过账'}
STEP = {'weekly': 7, 'monthly': 30, 'quarterly': 91, 'halfyear': 182, 'yearly': 365, 'once': 0}
PER_YEAR = {'weekly': 52, 'monthly': 12, 'quarterly': 4, 'halfyear': 2, 'yearly': 1, 'once': 1}


def _split(v):
    return [x.strip() for x in (v or '').replace(chr(0xff0c), ',').split(',') if x.strip()]


# ───────────────────────── 方案 ─────────────────────────
def _plan_simple(ent):
    from .docs import _approve_now

    def submit(c, r, body, user):
        if ent == 'wm_count_plan' and not K.lines(c, 'wm_count_plan_line', 'doc', r['id']):
            db.insert(c, 'wm_count_plan_line', {'doc': r['id'], 'seq': 10, 'warehouse': r['warehouse'], 'freeze': r.get('freeze') != 'none'}, raw=True)
        refresh_plan(c, r['id']) if ent == 'wm_count_plan' else None
        if ent in P.plist(c, 'wm_appr_docs'):
            db.update(c, ent, r['id'], {'status': 'submitted', 'appr_status': 'pending'}, raw=True)
            return {'msg': _tr('已提交，等待审批')}
        _approve_now(c, {**r, '_ent': ent, 'appr_status': 'none'}, user)
        if ent == 'wm_cycle_plan':
            schedule(c, db.get(c, ent, r['id']))
        return {'msg': _tr('已提交（无需审批，已自动审核）')}

    def approve(c, r, body, user):
        _approve_now(c, {**r, '_ent': ent}, user)
        if ent == 'wm_cycle_plan':
            schedule(c, db.get(c, ent, r['id']))
        return {'msg': _tr('已审核')}

    def reject(c, r, body, user):
        db.update(c, ent, r['id'], {'status': 'draft', 'appr_status': 'rejected'}, raw=True)
        return {'msg': _tr('已驳回')}

    def void(c, r, body, user):
        db.update(c, ent, r['id'], {'status': 'void'}, raw=True)
        return {'msg': _tr('已作废')}
    for a, fn in (('submit', submit), ('approve', approve), ('reject', reject), ('void', void)):
        crud.ACTIONS[(ent, a)] = fn


_plan_simple('wm_count_plan')
_plan_simple('wm_cycle_plan')


def scope_rows(c, wh, area=None, mtypes=(), abc=(), areas=()):
    st, lt, mt = TABLES['stock'], TABLES['location'], TABLES['material']
    q = sa.select(st).where(st.c.warehouse == wh)
    ids = set()
    if area:
        ids.add(area)
    for code in areas:
        a = db.get(c, 'storage_area', code=code)
        if a:
            ids.add(a['id'])
    if ids:
        q = q.where(st.c.location.in_(sa.select(lt.c.id).where(lt.c.area.in_(ids))))
    if mtypes:
        q = q.where(st.c.material.in_(sa.select(mt.c.id).where(mt.c.mtype.in_(list(mtypes)))))
    if abc and 'abc' in mt.c:
        q = q.where(st.c.material.in_(sa.select(mt.c.id).where(mt.c.abc.in_(list(abc)))))
    return [dict(r) for r in c.execute(q.order_by(st.c.location, st.c.material, st.c.lot)).mappings() if abs(float(r['qty'] or 0)) > 1e-9]


def refresh_plan(c, pid):
    p = db.get(c, 'wm_count_plan', pid)
    lt = TABLES['wm_count_plan_line']
    mats, locs, lines, qty, amt, areas = set(), set(), 0, 0.0, 0.0, set()
    for ln in K.lines(c, 'wm_count_plan_line', 'doc', pid):
        rows = scope_rows(c, ln['warehouse'], ln.get('area'), _split(ln.get('mtype')) or _split(p.get('mtypes')), [ln['abc']] if ln.get('abc') else _split(p.get('abc')),
                          _split(p.get('areas')))
        lm, ll = {r['material'] for r in rows}, {r['location'] for r in rows if r['location']}
        bq = sum(float(r['qty'] or 0) for r in rows)
        ba = sum(float(r['qty'] or 0) * K.unit_cost(c, r['material']) for r in rows)
        ct = TABLES['wm_count']
        last = c.execute(sa.select(sa.func.max(ct.c.count_date)).where((ct.c.warehouse == ln['warehouse']) & (ct.c.progress == 'posted'))).scalar()
        c.execute(lt.update().where(lt.c.id == ln['id']).values(est_lines=len(rows), mat_n=len(lm), loc_n=len(ll), book_qty=K.r4(bq), book_amount=K.r2(ba), last_count=last))
        mats |= lm
        locs |= ll
        lines += len(rows)
        qty += bq
        amt += ba
        if ln.get('area'):
            areas.add(ln['area'])
    ct = TABLES['wm_count']
    n = c.execute(sa.select(sa.func.count()).select_from(ct).where(ct.c.plan == pid)).scalar()
    db.update(c, 'wm_count_plan', pid, {'mat_n': len(mats), 'loc_n': len(locs), 'est_lines': int(lines * float(p.get('sample_pct') or 100) / 100), 'book_qty': K.r4(qty),
                                        'book_amount': K.r2(amt), 'count_n': n, 'area_n': len(areas) or len(_split(p.get('areas')))}, raw=True)


@action('wm_count_plan', 'generate')
def _plan_generate(c, p, body, user):
    lines = K.lines(c, 'wm_count_plan_line', 'doc', p['id']) or [{'warehouse': p['warehouse'], 'area': None, 'mtype': None, 'abc': None}]
    ids = []
    for ln in lines:
        cid = new_count(c, ln['warehouse'], plan=p, area=ln.get('area'), mtypes=ln.get('mtype') or p.get('mtypes'), abc=ln.get('abc') or p.get('abc'),
                        method='cycle' if p['method'] == 'cycle' else 'full', blind=p.get('blind'), freeze=p.get('freeze') or 'location', sample=p.get('sample_pct'))
        ids.append(cid)
    nxt = K.today() + timedelta(days=STEP.get(p.get('freq') or 'once', 0)) if STEP.get(p.get('freq') or 'once') else None
    db.update(c, 'wm_count_plan', p['id'], {'last_gen': K.today(), 'next_gen': nxt}, raw=True)
    refresh_plan(c, p['id'])
    return {'msg': _tr('已生成 {n} 张盘点单：{c}', n=len(ids), c=', '.join(K.code_of(c, 'wm_count', i) for i in ids))}


def new_count(c, wh, plan=None, area=None, mtypes=None, abc=None, method='full', blind=None, freeze=None, sample=None, slot=None, cdate=None):
    blind = P.on(c, 'wm_cnt_blind', wh=wh) if blind is None else bool(blind)
    freeze = freeze or P.p(c, 'wm_cnt_freeze', wh=wh)
    cid = db.insert(c, 'wm_count', {'plan': (plan or {}).get('id'), 'method': method, 'count_date': cdate or K.today(), 'progress': 'todo', 'warehouse': wh, 'area': area,
                                    'mtypes': mtypes, 'abc': abc, 'blind': blind, 'freeze_mode': freeze, 'round': 1, 'cycle_slot': slot,
                                    'scope_desc': _scope_desc(c, wh, area, mtypes, abc, sample), 'inv_org': (db.get(c, 'warehouse', wh) or {}).get('inv_org'),
                                    'status': 'draft', 'appr_status': 'none', 'remark': _tr('抽盘 {p:g}%', p=float(sample)) if sample and float(sample) < 100 else None})
    if not plan or (plan or {}).get('snapshot_at') != 'start':
        snapshot(c, db.get(c, 'wm_count', cid), sample)
    return cid


def _scope_desc(c, wh, area, mtypes, abc, sample):
    parts = [K.wh_label(c, wh)]
    if area:
        parts.append(K.code_of(c, 'storage_area', area))
    if mtypes:
        parts.append(_tr('物料类型 {m}', m=mtypes))
    if abc:
        parts.append(_tr('{a} 类', a=abc))
    return ' / '.join(parts)[:190]


def snapshot(c, h, sample=None):
    """生成盘点明细：账面数量快照（暗盘时先藏在 book_snap，提交盘点结果后再显示）。"""
    lt = TABLES['wm_count_line']
    c.execute(lt.delete().where(lt.c.doc == h['id']))
    rows = scope_rows(c, h['warehouse'], h.get('area'), _split(h.get('mtypes')), _split(h.get('abc')))
    pct = float(sample or 100)
    if pct < 100 and rows:
        k = max(1, int(round(len(rows) * pct / 100)))
        rnd = random.Random(h['id'])
        rows = sorted(rnd.sample(rows, k), key=lambda r: (r['location'] or 0, r['material'], r['lot'] or ''))
    for i, r in enumerate(rows):
        q = K.r4(r['qty'])
        db.insert(c, 'wm_count_line', {'doc': h['id'], 'seq': (i + 1) * 10, 'material': r['material'], 'unit': K.mat(c, r['material']).get('unit'),
                                       'warehouse': r['warehouse'], 'area': K.loc_area(c, r['location']), 'location': r['location'], 'lot': r['lot'], 'state': 'good',
                                       'book_qty': None if h.get('blind') else q, 'book_snap': q, 'unit_cost': K.r4(K.unit_cost(c, r['material'])), 'recount_n': 0}, raw=True)
    db.update(c, 'wm_count', h['id'], {'line_n': len(rows), 'book_total': K.r4(sum(float(r['qty'] or 0) for r in rows))}, raw=True)
    return len(rows)


def _lock(c, h, on=True):
    lt = TABLES['location']
    if h.get('freeze_mode') != 'location':
        return
    locs = {ln['location'] for ln in K.lines(c, 'wm_count_line', 'doc', h['id']) if ln.get('location')}
    if h.get('area'):
        locs |= {r[0] for r in c.execute(sa.select(lt.c.id).where(lt.c.area == h['area'])).all()}
    if not locs:
        return
    if on:
        c.execute(lt.update().where(lt.c.id.in_(locs) & ((lt.c.wm_lock.is_(None)) | (lt.c.wm_lock == 'none'))).values(wm_lock='count', wm_lock_ref=h['code']))
    else:
        c.execute(lt.update().where((lt.c.wm_lock == 'count') & (lt.c.wm_lock_ref == h['code'])).values(wm_lock='none', wm_lock_ref=None))


@action('wm_count', 'start')
def _count_start(c, h, body, user):
    if not K.lines(c, 'wm_count_line', 'doc', h['id']):
        snapshot(c, h)
    _lock(c, db.get(c, 'wm_count', h['id']), True)
    db.update(c, 'wm_count', h['id'], {'progress': 'counting', 'status': 'submitted'}, raw=True)
    if h.get('cycle_slot'):
        db.update(c, 'wm_cycle_slot', h['cycle_slot'], {'slot_status': 'counting'}, raw=True)
    fm = h.get('freeze_mode')
    return {'msg': _tr('已开始盘点：{n} 行', n=len(K.lines(c, 'wm_count_line', 'doc', h['id']))) + (_tr('，盘点库位已冻结') if fm == 'location' else _tr('，全仓冻结') if fm == 'warehouse' else '')}


def _line_diff(c, h, ln, count_qty=None):
    book = float(ln.get('book_snap') if ln.get('book_snap') is not None else ln.get('book_qty') or 0)
    cq = float(ln.get('count_qty') if count_qty is None else count_qty)
    d = K.r4(cq - book)
    pct = K.r2(abs(d) / book * 100) if book else (100.0 if abs(d) > 1e-9 else 0.0)
    m = K.mat(c, ln['material'])
    thr = P.pf(c, 'wm_cnt_recount_pct', wh=h['warehouse'], mtype=m.get('mtype'))
    thq = P.pf(c, 'wm_cnt_recount_qty', wh=h['warehouse'], mtype=m.get('mtype'))
    over = abs(d) > 1e-9 and (pct > thr + 1e-9 or (thq > 0 and abs(d) >= thq))
    return {'book_qty': K.r4(book), 'diff_qty': d, 'diff_abs': abs(d), 'diff_pct': pct, 'over': over,
            'diff_amount': K.r2(d * float(ln.get('unit_cost') or K.unit_cost(c, ln['material'])))}


def refresh_count(c, cid):
    h = db.get(c, 'wm_count', cid)
    ls = K.lines(c, 'wm_count_line', 'doc', cid)
    done = [x for x in ls if x.get('count_qty') is not None]
    diff = [x for x in done if abs(float(x.get('diff_qty') or 0)) > 1e-9]
    book = sum(float(x.get('book_snap') if x.get('book_snap') is not None else x.get('book_qty') or 0) for x in ls)
    vals = {'line_n': len(ls), 'diff_n': len(diff), 'book_total': K.r4(book), 'count_total': K.r4(sum(float(x['count_qty'] or 0) for x in done)),
            'diff_total': K.r4(sum(float(x.get('diff_qty') or 0) for x in done)), 'diff_amount': K.r2(sum(float(x.get('diff_amount') or 0) for x in done)),
            'accuracy': K.r2((len(done) - len(diff)) / len(done) * 100) if done else None}
    db.update(c, 'wm_count', cid, vals, raw=True)


@action('wm_count', 'finish')
def _count_finish(c, h, body, user):
    ls = K.lines(c, 'wm_count_line', 'doc', h['id'])
    K.need(ls, _tr('盘点单没有明细'))
    miss = [x for x in ls if x.get('count_qty') is None]
    K.need(not miss or body.get('zero_missing'), _tr('还有 {n} 行没录实盘数量', n=len(miss)))
    lt = TABLES['wm_count_line']
    over = 0
    for ln in ls:
        cq = ln.get('count_qty') if ln.get('count_qty') is not None else 0
        d = _line_diff(c, h, ln, cq)
        over += 1 if d['over'] else 0
        c.execute(lt.update().where(lt.c.id == ln['id']).values(count_qty=cq, count_time=ln.get('count_time') or K.now(), counter=ln.get('counter') or K.who(user), **d))
    refresh_count(c, h['id'])
    maxr = P.pi(c, 'wm_cnt_max_round', wh=h['warehouse'])
    if over and (h.get('round') or 1) < maxr:
        rid = make_recount(c, db.get(c, 'wm_count', h['id']), user, mode='auto')
        db.update(c, 'wm_count', h['id'], {'progress': 'recount'}, raw=True)
        return {'msg': _tr('已提交：{n} 行差异超过复盘阈值，已生成复盘任务 {c}', n=over, c=K.code_of(c, 'wm_recount', rid))}
    db.update(c, 'wm_count', h['id'], {'progress': 'entered'}, raw=True)
    return {'msg': _tr('已提交盘点结果：差异 {n} 行，可以审核', n=db.get(c, 'wm_count', h['id'])['diff_n'])}


def make_recount(c, h, user, mode='manual', counter=None, due_days=2):
    lt = TABLES['wm_count_line']
    ls = [x for x in K.lines(c, 'wm_count_line', 'doc', h['id']) if x.get('over') or (mode == 'manual' and abs(float(x.get('diff_qty') or 0)) > 1e-9)]
    K.need(ls, _tr('没有需要复盘的差异行'))
    rnd = int(h.get('round') or 1) + 1
    rid = db.insert(c, 'wm_recount', {'count': h['id'], 'mode': mode, 'warehouse': h['warehouse'], 'round': rnd, 'dispatch_date': K.today(),
                                      'due_date': K.today() + timedelta(days=int(due_days or 2)), 'progress': 'counting', 'area': h.get('area'), 'counter': counter,
                                      'threshold': P.pf(c, 'wm_cnt_recount_pct', wh=h['warehouse']), 'status': 'submitted', 'inv_org': h.get('inv_org')})
    for i, ln in enumerate(ls):
        db.insert(c, 'wm_recount_line', {'doc': rid, 'seq': (i + 1) * 10, 'count_line': ln['id'], 'material': ln['material'], 'unit': ln.get('unit'),
                                         'warehouse': ln['warehouse'], 'area': ln.get('area'), 'location': ln.get('location'), 'lot': ln.get('lot'), 'state': ln.get('state'),
                                         'book_qty': None if h.get('blind') else ln.get('book_qty'), 'first_qty': ln.get('count_qty'), 'first_diff': ln.get('diff_qty'),
                                         'reason': ln.get('reason')}, raw=True)
    d = [x for x in ls]
    db.update(c, 'wm_recount', rid, {'line_n': len(ls), 'first_diff_n': len(d), 'first_diff_total': K.r4(sum(float(x.get('diff_qty') or 0) for x in d)),
                                     'first_diff_amount': K.r2(sum(float(x.get('diff_amount') or 0) for x in d)), 'loc_n': len({x['location'] for x in ls if x.get('location')}),
                                     'mat_n': len({x['material'] for x in ls}), 'lot_n': len({x['lot'] for x in ls if x.get('lot')})}, raw=True)
    db.update(c, 'wm_count', h['id'], {'round': rnd}, raw=True)
    return rid


@action('wm_count', 'recount')
def _count_recount(c, h, body, user):
    rid = make_recount(c, h, user, 'manual', body.get('counter'), K.num(body.get('due_days'), 2))
    db.update(c, 'wm_count', h['id'], {'progress': 'recount'}, raw=True)
    return {'msg': _tr('已发起复盘 {c}', c=K.code_of(c, 'wm_recount', rid))}


@action('wm_recount', 'submit')
def _recount_submit(c, r, body, user):
    h = db.get(c, 'wm_count', r['count'])
    ls = K.lines(c, 'wm_recount_line', 'doc', r['id'])
    K.need(all(x.get('qty') is not None for x in ls), _tr('还有复盘行没录复盘数量'))
    rl, cl = TABLES['wm_recount_line'], TABLES['wm_count_line']
    verdict_mode = P.p(c, 'wm_cnt_verdict', wh=r['warehouse'])
    still = consist = 0
    for x in ls:
        cln = db.get(c, 'wm_count_line', x['count_line']) or {}
        book = float(cln.get('book_snap') if cln.get('book_snap') is not None else cln.get('book_qty') or 0)
        d = K.r4(float(x['qty']) - book)
        same = abs(float(x['qty']) - float(x.get('first_qty') or 0)) <= 1e-6
        consist += 1 if same else 0
        dd = _line_diff(c, h, cln, float(x['qty']))
        still += 1 if dd['over'] else 0
        c.execute(rl.update().where(rl.c.id == x['id']).values(book_qty=K.r4(book), diff=d, diff_pct=dd['diff_pct'], first_diff=K.r4(float(x.get('first_qty') or 0) - book),
                                                               diff_amount=dd['diff_amount']))
        take = verdict_mode == 'last' or same
        if take:
            c.execute(cl.update().where(cl.c.id == cln['id']).values(count_qty=float(x['qty']), recount_n=int(cln.get('recount_n') or 0) + 1,
                                                                    reason=x.get('reason') or cln.get('reason'), **dd))
        else:
            c.execute(cl.update().where(cl.c.id == cln['id']).values(recount_n=int(cln.get('recount_n') or 0) + 1))
    n = len(ls)
    verdict = 'recount' if verdict_mode == 'last' else ('recount' if consist == n else 'next')
    maxr = P.pi(c, 'wm_cnt_max_round', wh=r['warehouse'])
    now = K.now()
    db.update(c, 'wm_recount', r['id'], {'progress': 'entered', 'still_n': still, 'consist_n': consist, 'consist_pct': K.r2(consist / n * 100) if n else None,
                                         'diff_total': K.r4(sum(float(x.get('qty') or 0) - float(x.get('book_qty') or 0) for x in K.lines(c, 'wm_recount_line', 'doc', r['id']))),
                                         'diff_amount': K.r2(sum(float(x.get('diff_amount') or 0) for x in K.lines(c, 'wm_recount_line', 'doc', r['id']))),
                                         'verdict': verdict, 'status': 'approved',
                                         'overdue_days': max(0, (K.today() - r['due_date']).days) if r.get('due_date') else 0}, raw=True)
    refresh_count(c, h['id'])
    if verdict == 'next' and int(r.get('round') or 2) < maxr:          # 只有“两轮一致才采信”且不一致时才再复盘；以最后一轮为准 / 两轮一致 = 差异确认
        nid = make_recount(c, db.get(c, 'wm_count', h['id']), user, 'auto', r.get('counter'))
        return {'msg': _tr('复盘已提交：有 {s} 行两轮不一致，已生成第 {n} 轮 {c}', s=n - consist, n=int(r.get('round') or 2) + 1, c=K.code_of(c, 'wm_recount', nid))}
    if verdict == 'next':          # 已到最多轮次：以最后一轮为准
        for x in K.lines(c, 'wm_recount_line', 'doc', r['id']):
            cln = db.get(c, 'wm_count_line', x['count_line'])
            c.execute(cl.update().where(cl.c.id == cln['id']).values(count_qty=float(x['qty']), **_line_diff(c, h, cln, float(x['qty']))))
        refresh_count(c, h['id'])
    db.update(c, 'wm_count', h['id'], {'progress': 'entered'}, raw=True)
    return {'msg': _tr('复盘已提交，盘点单可以审核')}


@action('wm_count', 'approve')
def _count_approve(c, h, body, user):
    db.update(c, 'wm_count', h['id'], {'status': 'approved', 'appr_status': 'approved' if h.get('appr_status') == 'pending' else 'none', 'approver': K.who(user),
                                       'approved_at': K.now()}, raw=True)
    h = db.get(c, 'wm_count', h['id'])
    rid = report(c, h)
    msg = _tr('已审核')
    if not h.get('diff_n'):
        _finish_posted(c, h)
        return {'msg': msg + _tr('：账实相符，盘点完成')}
    if P.on(c, 'wm_cnt_auto_adj', wh=h['warehouse']):
        res = to_adj(c, h, user)
        msg += ' · ' + res
    return {'msg': msg, 'report': rid}


def _flow():
    try:
        from .. import docflow
        return docflow
    except ImportError:
        return None


def to_adj(c, h, user):
    """按差异下推盘盈 / 盘亏单（单据转换 BOTP-34）。"""
    ls = K.lines(c, 'wm_count_line', 'doc', h['id'])
    gain = [x for x in ls if float(x.get('diff_qty') or 0) > 1e-9 and float(x.get('diff_abs') or 0) - float(x.get('qty_adj') or 0) > 1e-9]
    loss = [x for x in ls if float(x.get('diff_qty') or 0) < -1e-9 and float(x.get('diff_abs') or 0) - float(x.get('qty_adj') or 0) > 1e-9]
    K.need(gain or loss, _tr('没有要调账的差异（已全部开过调账单）'))
    df = _flow()
    codes = {}
    for kind, rows in (('gain', gain), ('loss', loss)):
        if not rows:
            continue
        if df is not None and 'WM-CNT-ADJ' in df.RULES:
            tid = df.push(c, 'WM-CNT-ADJ', h['id'], lines=[{'id': x['id'], 'qty': float(x['diff_abs']) - float(x.get('qty_adj') or 0)} for x in rows], user=user)
        else:
            tid = db.insert(c, 'wm_count_adj', {'count': h['id'], 'warehouse': h['warehouse'], 'doc_date': K.today()})
            cl = TABLES['wm_count_line']
            for i, x in enumerate(rows):
                db.insert(c, 'wm_count_adj_line', {'doc': tid, 'seq': (i + 1) * 10, 'material': x['material'], 'qty': x['diff_abs'], 'warehouse': x['warehouse'],
                                                   'location': x.get('location'), 'lot': x.get('lot'), 'count_line': x['id'], 'book_qty': x.get('book_qty'),
                                                   'count_qty': x.get('count_qty'), 'unit_cost': x.get('unit_cost')})
                c.execute(cl.update().where(cl.c.id == x['id']).values(qty_adj=x['diff_abs']))
        db.update(c, 'wm_count_adj', tid, {'doc_type': kind, 'count': h['id'], 'warehouse': h['warehouse'], 'doc_date': K.today(),
                                           'reason': _top_reason(rows), 'inv_org': h.get('inv_org')}, raw=True)
        from .docs import recalc
        recalc(c, 'wm_count_adj', tid)
        codes[kind] = K.code_of(c, 'wm_count_adj', tid)
    db.update(c, 'wm_count', h['id'], {'gain_code': codes.get('gain') or h.get('gain_code'), 'loss_code': codes.get('loss') or h.get('loss_code')}, raw=True)
    rp = db.get(c, 'wm_count_report', count=h['id'])
    if rp:
        db.update(c, 'wm_count_report', rp['id'], {'adj_status': 'open', 'adj_type': 'count_adj', 'adj_code': ','.join(codes.values())[:190]}, raw=True)
    return _tr('已生成调账单：{c}', c=', '.join(codes.values()))


def _top_reason(rows):
    cnt = Counter(x.get('reason') for x in rows if x.get('reason'))
    return _tr(DIFF_REASON.get(cnt.most_common(1)[0][0], '')) if cnt else None


@action('wm_count', 'to_adj')
def _count_to_adj(c, h, body, user):
    return {'msg': to_adj(c, h, user)}


@action('wm_count', 'print_sheet')
def _count_sheet(c, h, body, user):
    return {'msg': _tr('盘点表已生成'), 'url': f"/api/wm/print/count?ids={h['id']}"}


@action('wm_count_plan', 'print_sheet')
def _plan_sheet(c, h, body, user):
    K.need(db.rows(c, 'wm_count', TABLES['wm_count'].c.plan == h['id'], limit=1), _tr('这个方案还没生成盘点单'))
    return {'msg': _tr('盘点表已生成'), 'url': f"/api/wm/print/count?plan={h['id']}"}


@action('wm_count', 'pda')
def _count_pda(c, h, body, user):
    db.update(c, 'wm_count', h['id'], {'remark': ((h.get('remark') or '') + ' ' + _tr('已下发 PDA {d}', d=body.get('device') or '')).strip()}, raw=True)
    return {'msg': _tr('已登记下发 PDA（终端在“现场终端”登录后按盘点单录入）')}


@action('wm_recount', 'pda')
def _recount_pda(c, r, body, user):
    db.update(c, 'wm_recount', r['id'], {'remark': ((r.get('remark') or '') + ' ' + _tr('已下发 PDA {d}', d=body.get('device') or '')).strip()}, raw=True)
    return {'msg': _tr('已登记下发 PDA')}


@action('wm_recount', 'void')
def _recount_void(c, r, body, user):
    db.update(c, 'wm_recount', r['id'], {'progress': 'posted', 'status': 'void'}, raw=True)
    return {'msg': _tr('已作废')}


@action('wm_count', 'void')
def _count_void(c, h, body, user):
    _lock(c, h, False)
    db.update(c, 'wm_count', h['id'], {'status': 'void', 'progress': 'posted'}, raw=True)
    return {'msg': _tr('已作废，库位已解冻')}


def after_adj_posted(c, cid):
    """盘盈 / 盘亏单都过账了：盘点单 → 已过账，解冻库位，报告 / 循环排期回写。"""
    h = db.get(c, 'wm_count', cid)
    if not h:
        return
    at = TABLES['wm_count_adj']
    adjs = db.rows(c, 'wm_count_adj', at.c.count == cid, at.c.status != 'void')
    if adjs and all(a.get('exec_status') == 'done' or a.get('stock_updated') for a in adjs):
        _finish_posted(c, h)
        rp = db.get(c, 'wm_count_report', count=cid)
        if rp:
            db.update(c, 'wm_count_report', rp['id'], {'adj_status': 'posted', 'posted': True, 'adj_amount': K.r2(sum(float(a.get('diff_amount') or 0) for a in adjs))}, raw=True)


def _finish_posted(c, h):
    _lock(c, h, False)
    db.update(c, 'wm_count', h['id'], {'progress': 'posted'}, raw=True)
    if h.get('cycle_slot'):
        s = db.get(c, 'wm_cycle_slot', h['cycle_slot'])
        if s:
            db.update(c, 'wm_cycle_slot', s['id'], {'slot_status': 'done', 'act_date': K.today(), 'act_lines': h.get('line_n'), 'diff_lines': h.get('diff_n'),
                                                    'diff_pct': K.r2(float(h.get('diff_n') or 0) / float(h['line_n']) * 100) if h.get('line_n') else 0}, raw=True)
            refresh_cycle(c, s['doc'])
    rp = db.get(c, 'wm_count_report', count=h['id'])
    if rp and not h.get('diff_n'):
        db.update(c, 'wm_count_report', rp['id'], {'adj_status': 'no_diff', 'posted': True}, raw=True)


# ───────────────────────── 差异报告 ─────────────────────────
def report(c, h):
    ls = K.lines(c, 'wm_count_line', 'doc', h['id'])
    thr = P.pf(c, 'wm_cnt_recount_pct', wh=h['warehouse'])
    tgt = P.pf(c, 'wm_cnt_target', wh=h['warehouse'])
    book_amt = sum(float(x.get('book_qty') or 0) * float(x.get('unit_cost') or 0) for x in ls)
    gain = [x for x in ls if float(x.get('diff_qty') or 0) > 1e-9]
    loss = [x for x in ls if float(x.get('diff_qty') or 0) < -1e-9]
    diff = gain + loss
    reasons = Counter(x.get('reason') or 'none' for x in diff)
    acc = K.r2((len(ls) - len(diff)) / len(ls) * 100) if ls else 100
    top = reasons.most_common(1)[0][0] if reasons else None
    mix = '; '.join(f"{_tr(DIFF_REASON.get(k, NO_REASON)) if k != 'none' else _tr(NO_REASON)} {v}" for k, v in reasons.most_common())
    sug = []
    if acc < tgt:
        sug.append(_tr('账实相符率 {a}% 低于目标 {t}%：', a=acc, t=tgt))
    if reasons.get('unrecorded'):
        sug.append(_tr('出入库未及时登记：收发货口实行扫码即过账，日结核对单据。'))
    if reasons.get('location'):
        sug.append(_tr('放错库位：上架 / 移库强制扫库位码，按上架策略推荐库位。'))
    if reasons.get('miscount'):
        sug.append(_tr('错盘漏盘：改用暗盘 + 双人复盘，按库位顺序生成盘点表。'))
    if reasons.get('none'):
        sug.append(_tr('有 {n} 行差异没填原因，过账前补齐责任与原因。', n=reasons['none']))
    if not sug:
        sug.append(_tr('账实相符，保持现有作业规范。'))
    vals = {'count': h['id'], 'plan': h.get('plan'), 'count_date': h.get('count_date'), 'method': h.get('method'), 'blind': h.get('blind'), 'round': h.get('round'),
            'warehouse': h['warehouse'], 'area': h.get('area'), 'scope': h.get('scope_desc'), 'line_n': len(ls), 'diff_n': len(diff),
            'diff_line_pct': K.r2(len(diff) / len(ls) * 100) if ls else 0, 'recount_n': sum(1 for x in ls if (x.get('recount_n') or 0) > 0), 'threshold': thr,
            'book_qty': K.r4(sum(float(x.get('book_qty') or 0) for x in ls)), 'count_qty': K.r4(sum(float(x.get('count_qty') or 0) for x in ls)),
            'diff_qty': K.r4(sum(float(x.get('diff_qty') or 0) for x in ls)), 'gain_qty': K.r4(sum(float(x['diff_qty']) for x in gain)),
            'loss_qty': K.r4(-sum(float(x['diff_qty']) for x in loss)), 'book_amount': K.r2(book_amt), 'diff_amount': K.r2(sum(float(x.get('diff_amount') or 0) for x in ls)),
            'gain_amount': K.r2(sum(float(x.get('diff_amount') or 0) for x in gain)), 'loss_amount': K.r2(-sum(float(x.get('diff_amount') or 0) for x in loss)),
            'amount_diff_pct': K.r2(abs(sum(float(x.get('diff_amount') or 0) for x in ls)) / book_amt * 100) if book_amt else 0,
            'max_line_pct': max([float(x.get('diff_pct') or 0) for x in ls] or [0]), 'currency': h.get('currency') or 'CNY', 'accuracy': acc, 'target': tgt,
            'gap': K.r2(acc - tgt), 'acc_basis': _tr('无差异行数 ÷ 盘点行数'), 'top_reason': _tr(DIFF_REASON.get(top, NO_REASON)) if top and top != 'none' else (_tr(NO_REASON) if top else None),
            'reason_n': len(reasons), 'reason_mix': mix or None, 'adj_status': 'none' if diff else 'no_diff', 'suggest': '\n'.join(sug), 'cutoff': K.today(), 'gen_at': K.now()}
    rp = db.get(c, 'wm_count_report', count=h['id'])
    if rp:
        db.update(c, 'wm_count_report', rp['id'], vals, raw=True)
        rid = rp['id']
        lt = TABLES['wm_count_report_line']
        c.execute(lt.delete().where(lt.c.doc == rid))
    else:
        rid = db.insert(c, 'wm_count_report', vals)
    for i, x in enumerate(ls):
        if abs(float(x.get('diff_qty') or 0)) < 1e-9:
            continue
        db.insert(c, 'wm_count_report_line', {'doc': rid, 'seq': (i + 1) * 10, 'material': x['material'], 'warehouse': x['warehouse'], 'location': x.get('location'),
                                              'lot': x.get('lot'), 'state': x.get('state'), 'book_qty': x.get('book_qty'), 'count_qty': x.get('count_qty'),
                                              'diff_qty': x.get('diff_qty'), 'diff_pct': x.get('diff_pct'), 'over': bool(x.get('over')), 'round': (x.get('recount_n') or 0) + 1,
                                              'reason': x.get('reason'), 'unit_cost': x.get('unit_cost'), 'diff_amount': x.get('diff_amount'),
                                              'adj_to': _tr('盘盈单') if float(x['diff_qty']) > 0 else _tr('盘亏单')}, raw=True)
    return rid


@action('wm_count_report', 'make_adj')
def _rp_make_adj(c, rp, body, user):
    h = db.get(c, 'wm_count', rp['count'])
    K.need(h and h.get('status') == 'approved', _tr('盘点单还没审核'))
    return {'msg': to_adj(c, h, user)}


@action('wm_count_report', 'refresh')
def _rp_refresh(c, rp, body, user):
    report(c, db.get(c, 'wm_count', rp['count']))
    return {'msg': _tr('已重新生成')}


# ───────────────────────── 循环盘点计划 ─────────────────────────
def _abc_freq(c, plan):
    return P.p(c, 'wm_cnt_freq_' + (plan.get('abc') or 'C'), wh=plan.get('warehouse'))


def schedule(c, plan, start=None):
    """按频次排本年的盘点期次（已盘的期次保留）。"""
    year = int(plan.get('year') or K.today().year)
    freq = plan.get('freq') or _abc_freq(c, plan)
    step = STEP.get(freq, 91) or 365
    st = TABLES['wm_cycle_slot']
    keep = [s for s in K.lines(c, 'wm_cycle_slot', 'doc', plan['id']) if s['slot_status'] in ('done', 'counting')]
    c.execute(st.delete().where((st.c.doc == plan['id']) & st.c.slot_status.in_(('plan', 'overdue', 'skip'))))
    d = K.as_date(start) or max(K.today(), date(year, 1, 1)) if year == K.today().year else date(year, 1, 1)
    end = date(year, 12, 31)
    seq = max([s['seq'] for s in keep] or [0])
    n = 0
    while d <= end:
        seq += 1
        db.insert(c, 'wm_cycle_slot', {'doc': plan['id'], 'seq': seq, 'plan_date': d, 'blind': plan.get('blind'), 'slot_status': 'plan'}, raw=True)
        n += 1
        d += timedelta(days=step)
    refresh_cycle(c, plan['id'])
    return n


def refresh_cycle(c, pid):
    plan = db.get(c, 'wm_cycle_plan', pid)
    slots = K.lines(c, 'wm_cycle_slot', 'doc', pid)
    today = K.today()
    st = TABLES['wm_cycle_slot']
    for s in slots:
        if s['slot_status'] == 'plan' and s['plan_date'] < today and not s.get('count'):
            c.execute(st.update().where(st.c.id == s['id']).values(slot_status='overdue'))
            s['slot_status'] = 'overdue'
    freq = plan.get('freq') or _abc_freq(c, plan)
    want = _abc_freq(c, plan)
    done = [s for s in slots if s['slot_status'] == 'done']
    nxt = [s for s in slots if s['slot_status'] in ('plan', 'overdue')]
    nxt.sort(key=lambda s: s['plan_date'])
    od = [s for s in slots if s['slot_status'] == 'overdue']
    lines_tot = sum(int(s.get('act_lines') or 0) for s in done)
    diff_tot = sum(int(s.get('diff_lines') or 0) for s in done)
    mt = TABLES['material']
    rows = scope_rows(c, plan['warehouse'], None, _split(plan.get('mtype')), [plan['abc']] if plan.get('abc') else [])
    db.update(c, 'wm_cycle_plan', pid, {
        'fits_abc': freq == want, 'freq_basis': _tr('{a} 类按盘点规则 {f}', a=plan.get('abc'), f=_tr(P.PERIOD.get(want, want))),
        'due_n': len(slots), 'done_n': len(done), 'left_n': len(slots) - len(done), 'done_pct': K.r2(len(done) / len(slots) * 100) if slots else 0,
        'last_date': max([s['act_date'] for s in done if s.get('act_date')] or [None]) if done else None, 'next_date': nxt[0]['plan_date'] if nxt else None,
        'days_to_next': (nxt[0]['plan_date'] - today).days if nxt else None, 'overdue_days': max([(today - s['plan_date']).days for s in od] or [0]),
        'basis': _tr('每 {d} 天一期', d=STEP.get(freq, 0)), 'mat_n': len({r['material'] for r in rows}), 'loc_n': len({r['location'] for r in rows if r['location']}),
        'lines_per': len(rows), 'count_n': sum(1 for s in slots if s.get('count')), 'lines_total': lines_tot, 'diff_total': diff_tot,
        'accuracy': K.r2((lines_tot - diff_tot) / lines_tot * 100) if lines_tot else None}, raw=True)


@action('wm_cycle_plan', 'schedule')
def _cy_schedule(c, plan, body, user):
    n = schedule(c, plan, body.get('start'))
    return {'msg': _tr('已排期 {n} 期', n=n)}


def gen_slot(c, plan, slot):
    cid = new_count(c, plan['warehouse'], area=None, mtypes=plan.get('mtype'), abc=plan.get('abc'), method='cycle', blind=slot.get('blind') or plan.get('blind'),
                    freeze='location' if plan.get('freeze') is not False else 'none', sample=plan.get('sample_pct'), slot=slot['id'], cdate=slot['plan_date'])
    h = db.get(c, 'wm_count', cid)
    db.update(c, 'wm_cycle_slot', slot['id'], {'count': cid, 'plan_lines': h.get('line_n'), 'slot_status': 'counting'}, raw=True)
    return cid


@action('wm_cycle_plan', 'gen_now')
def _cy_gen_now(c, plan, body, user):
    slots = [s for s in K.lines(c, 'wm_cycle_slot', 'doc', plan['id']) if s['slot_status'] in ('plan', 'overdue') and not s.get('count')]
    K.need(slots, _tr('没有待盘的期次，先“重新排期”'))
    cid = gen_slot(c, plan, sorted(slots, key=lambda s: s['plan_date'])[0])
    refresh_cycle(c, plan['id'])
    return {'msg': _tr('已生成盘点单 {c}', c=K.code_of(c, 'wm_count', cid))}


def cycle_job(c):
    """到期（含提前天数）的期次自动生成盘点单。"""
    n = 0
    for plan in db.rows(c, 'wm_cycle_plan', TABLES['wm_cycle_plan'].c.status == 'approved'):
        if not P.on(c, 'wm_cnt_cycle_auto', wh=plan['warehouse']):
            continue
        lead = P.pi(c, 'wm_cnt_lead_days', wh=plan['warehouse'])
        for s in K.lines(c, 'wm_cycle_slot', 'doc', plan['id']):
            if s['slot_status'] in ('plan', 'overdue') and not s.get('count') and s['plan_date'] <= K.today() + timedelta(days=lead):
                gen_slot(c, plan, s)
                n += 1
        refresh_cycle(c, plan['id'])
    return n


def guard_line(entity, op, body, user, row):
    """盘点 / 复盘明细：只在盘点中（复盘中）能录。"""
    if entity not in ('wm_count_line', 'wm_recount_line') or op not in ('create', 'update', 'delete'):
        return None
    pid = (row or {}).get('doc') or (body or {}).get('doc')
    if not pid:
        return None
    with db.engine.connect() as c:
        h = db.get(c, 'wm_count' if entity == 'wm_count_line' else 'wm_recount', int(pid))
    if h and h.get('progress') not in ('todo', 'counting', 'recount'):
        raise HTTPException(409, _tr('{c} 已{s}，明细不能再改', c=h.get('code'), s=_tr(PROG_DONE.get(h.get('progress'), h.get('progress') or ''))))
    if entity == 'wm_count_line' and h and h.get('progress') == 'recount' and op == 'update' and 'count_qty' in (body or {}):
        raise HTTPException(409, _tr('正在复盘：在复盘任务里录复盘数量'))
    return None
