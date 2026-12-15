"""绩效管理：评估模板（维度 / 评分项 / 权重 / 否决项 / 及格线 / 等级线）、评估记录（按模板逐项打分、得分率、等级、否决、结论、评估后分级 →
调级单）、绩效指标（六类指标的权重与评分口径，可用规则公式）、绩效记分卡（扩展质量的供应商绩效：IATF 16949 六类指标、环比、触发 SCAR /
降级、出具与发送）、特殊运费、分级与调级（引用记分卡、审批、生效回写供应商分级与份额）。"""
from datetime import timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action, view
from ..i18n import _tr
from ..schema import TABLES
from . import common as K
from .common import saved

ORDER = ['phase_out', 'watch', 'approved', 'preferred', 'strategic']          # 分级从低到高
SPECIAL_IDX = {'none': 0, 'watch': 1, 'cs1': 2, 'cs2': 3, 'nbh': 4}


def grade_for_level(level, cur=None, veto=False):
    """绩效 / 评估等级 → 建议分级：A 优选（已是战略的保持）、B 合格、C 观察、D 淘汰中；否决 → 淘汰中。"""
    if veto or level == 'D':
        return 'phase_out'
    if level == 'A':
        return 'strategic' if cur == 'strategic' else 'preferred'
    return {'B': 'approved', 'C': 'watch'}.get(level, cur or 'approved')


# ───────────────────────── 评估模板 ─────────────────────────
@saved('pu_eval_tpl_item')
def _tpli_saved(c, rid, user, op):
    tpl_recount(c, db.get(c, 'pu_eval_tpl_item', rid)['tpl'])


@saved('pu_eval_tpl')
def _tpl_saved(c, rid, user, op):
    tpl_recount(c, rid)


def tpl_recount(c, tid):
    ls = K.lines(c, 'pu_eval_tpl_item', 'tpl', tid)
    K.quiet(c, 'pu_eval_tpl', tid, {'n_items': len(ls), 'w_sum': K.r2(sum(K.num(x.get('weight')) for x in ls)), 'full': K.r2(sum(K.num(x.get('full')) for x in ls))})


@action('pu_eval_tpl', 'check')
def _tpl_check(c, t, body, user):
    tpl_recount(c, t['id'])
    t = db.get(c, 'pu_eval_tpl', t['id'])
    if abs(K.num(t['w_sum']) - 100) > 0.01:
        raise HTTPException(400, _tr('权重合计 {w:g}，应为 100', w=t['w_sum'] or 0))
    K.parse_grade_lines(t.get('grade_lines'))
    return {'msg': _tr('权重合计 100；{n} 个评分项，其中否决项 {v} 个', n=t['n_items'], v=sum(1 for x in K.lines(c, 'pu_eval_tpl_item', 'tpl', t['id']) if x.get('veto')))}


# ───────────────────────── 评估记录 ─────────────────────────
@saved('pu_eval')
def _ev_saved(c, rid, user, op):
    e = db.get(c, 'pu_eval', rid)
    tpl = db.get(c, 'pu_eval_tpl', e['tpl']) if e.get('tpl') else {}
    vals = {'tpl_ver': (tpl or {}).get('version'), 'pass_line': (tpl or {}).get('pass_line')}
    if op == 'create':
        vals['grade_before'] = (db.get(c, 'supplier', e['supplier']) or {}).get('strategy')
    K.quiet(c, 'pu_eval', rid, vals)
    if op == 'create' and tpl and not K.lines(c, 'pu_eval_line', 'eval', rid):
        load_items(c, rid)
    compute(c, rid, suggest=op == 'create')


@saved('pu_eval_line')
def _evl_saved(c, rid, user, op):
    x = db.get(c, 'pu_eval_line', rid)
    if x.get('full') and K.num(x['score']) > K.num(x['full']) + 1e-9:
        raise HTTPException(400, _tr('“{i}”实得分 {s:g} 超过满分 {f:g}', i=x['item'], s=x['score'], f=x['full']))
    K.quiet(c, 'pu_eval_line', rid, {'rate': round(K.num(x['score']) / K.num(x['full']) * 100, 1) if K.num(x.get('full')) else None})
    compute(c, x['eval'])


def load_items(c, eid):
    e = db.get(c, 'pu_eval', eid)
    have = {x['item'] for x in K.lines(c, 'pu_eval_line', 'eval', eid)}
    n = 0
    for it in K.lines(c, 'pu_eval_tpl_item', 'tpl', e['tpl']):
        if it['item'] in have:
            continue
        db.insert(c, 'pu_eval_line', {'eval': eid, 'seq': it['seq'], 'dim': it.get('dim'), 'item': it['item'], 'weight': it.get('weight'), 'full': it.get('full'),
                                      'score': 0, 'criteria': it.get('criteria'), 'veto': it.get('veto')}, raw=True)
        n += 1
    return n


def compute(c, eid, suggest=True):
    e = db.get(c, 'pu_eval', eid)
    tpl = db.get(c, 'pu_eval_tpl', e['tpl']) if e.get('tpl') else {}
    ls = K.lines(c, 'pu_eval_line', 'eval', eid)
    wsum = sum(K.num(x.get('weight')) for x in ls)
    scored = [x for x in ls if K.num(x.get('full'))]
    if wsum:
        rate = round(sum(K.num(x.get('weight')) * K.num(x['score']) / K.num(x['full']) for x in scored) / wsum * 100, 1)
    else:
        full = sum(K.num(x['full']) for x in scored)
        rate = round(sum(K.num(x['score']) for x in scored) / full * 100, 1) if full else None
    veto = any(x.get('veto') and K.num(x.get('full')) and K.num(x['score']) / K.num(x['full']) < 0.6 for x in ls)
    level = K.level_of(rate, (tpl or {}).get('grade_lines') or 'A:90,B:80,C:60') if ls else None
    pl = K.num((tpl or {}).get('pass_line'), 60)
    if not ls:
        concl = None
    elif veto:
        concl = 'veto'
    elif rate is not None and rate >= pl:
        concl = 'pass' if level in ('A', 'B') else 'conditional'
    else:
        concl = 'fail'
    vals = {'n_items': len(ls), 'full': K.r2(sum(K.num(x.get('full')) for x in ls)), 'score': K.r2(sum(K.num(x['score']) for x in ls)), 'rate': rate, 'level': level,
            'veto': veto, 'conclusion': concl}
    if ls and level and (not e.get('grade_after') or (suggest and e['status'] == 'draft')):     # 草稿里按得分给建议分级；改表头可以手工覆盖
        vals['grade_after'] = grade_for_level(level, e.get('grade_before'), veto)
    if not e.get('valid_to') and e.get('eval_date'):
        vals['valid_to'] = e['eval_date'] + timedelta(days=365)
    K.quiet(c, 'pu_eval', eid, vals)
    return db.get(c, 'pu_eval', eid)


@action('pu_eval', 'load')
def _ev_load(c, e, body, user):
    n = load_items(c, e['id'])
    compute(c, e['id'])
    return {'msg': _tr('已带出 {n} 个评分项', n=n)}


@action('pu_eval', 'compute')
def _ev_compute(c, e, body, user):
    e = compute(c, e['id'])
    return {'msg': _tr('得分率 {r}%，等级 {l}，结论“{c}”，建议分级“{g}”', r=e.get('rate') if e.get('rate') is not None else '—', l=e.get('level') or '—',
                       c=K.enum_label('pu_eval', 'conclusion', e.get('conclusion')), g=K.enum_label('pu_eval', 'grade_after', e.get('grade_after')))}


@action('pu_eval', 'submit')
def _ev_submit(c, e, body, user):
    e = compute(c, e['id'])
    K.need(e['n_items'], _tr('评估记录没有评分项'))
    db.update(c, 'pu_eval', e['id'], {'status': 'submitted'}, raw=True)
    return {'msg': _tr('已提交审批')}


@action('pu_eval', 'approve')
def _ev_approve(c, e, body, user):
    db.update(c, 'pu_eval', e['id'], {'status': 'approved'}, raw=True)
    s = db.get(c, 'supplier', e['supplier']) or {}
    mode = K.p(c, 'pu_eval_apply')
    msg = _tr('已审核')
    if e.get('grade_after') and e['grade_after'] != s.get('strategy') and mode != 'off':
        if mode == 'direct':
            db.update(c, 'supplier', e['supplier'], {'strategy': e['grade_after']}, raw=True)
            K.refresh_supplier(c, e['supplier'])
            msg += _tr('；供应商分级已改为“{g}”', g=K.enum_label('pu_eval', 'grade_after', e['grade_after']))
        else:
            gid = db.insert(c, 'pu_grade_change', {'supplier': e['supplier'], 'new_grade': e['grade_after'], 'basis': 'eval', 'period': e.get('period'), 'basis_no': e['code'],
                                                   'eval': e['id'], 'perf_score': e.get('rate'), 'perf_level': e.get('level'), 'eff_date': K.today(),
                                                   'note': _tr('评估 {c}：得分率 {r}%，结论“{k}”', c=e['code'], r=e.get('rate'), k=K.enum_label('pu_eval', 'conclusion', e.get('conclusion'))),
                                                   'status': 'draft'})
            _gc_saved(c, gid, user, 'create')
            db.update(c, 'pu_eval', e['id'], {'grade_change': gid}, raw=True)
            msg += _tr('；已起草调级单 {c}', c=K.label(c, 'pu_grade_change', gid))
    return {'msg': msg}


@action('pu_eval', 'void')
def _ev_void(c, e, body, user):
    db.update(c, 'pu_eval', e['id'], {'status': 'void'}, raw=True)
    return {'msg': _tr('已作废')}


def schedule(c, body, user) -> int:
    """按模板批量排期：给在册供应商（可按分类）建本期评估记录草稿（同一供应商同一期间同一类型只建一张）。"""
    tpl = db.get(c, 'pu_eval_tpl', int(body['tpl'])) if body.get('tpl') else None
    K.need(tpl, _tr('请选择评估模板'))
    period = body.get('period') or str(K.today().year)
    etype = body.get('etype') or tpl.get('scope') or 'annual'
    t, st = TABLES['pu_eval'], TABLES['supplier']
    conds = [st.c.active.isnot(False), st.c.qual != 'blocked']
    if body.get('category'):
        conds.append(st.c.category_ref == int(body['category']))
    n = 0
    for s in db.rows(c, 'supplier', *conds):
        if db.rows(c, 'pu_eval', t.c.supplier == s['id'], t.c.period == period, t.c.etype == etype, t.c.status != 'void', limit=1):
            continue
        eid = db.insert(c, 'pu_eval', {'supplier': s['id'], 'etype': etype, 'period': period, 'eval_date': K.as_date(body.get('eval_date')) or K.today(), 'tpl': tpl['id'],
                                       'status': 'draft', 'lead_dept': body.get('lead_dept') or _tr('采购部')})
        _ev_saved(c, eid, user, 'create')
        n += 1
    return n


# ───────────────────────── 绩效指标 / 记分卡 ─────────────────────────
EVENT_CATS = ('disrupt', 'freight', 'field', 'special')     # 按事件计的指标：0 次 / 无特殊状态只有本期交过货才算数据


def kpi_score(c, k, actual):
    """指标得分 0~100：填了评分公式按公式（变量 actual / target），否则按类别的默认口径。没有实测值 → None（不打分，不参与加权）。"""
    if actual is None:
        return None
    tgt = k.get('target')
    if (k.get('formula') or '').strip():
        try:
            from ..rules import formula
            v = formula.evaluate(k['formula'], rec={'actual': actual, 'target': tgt}, c=c)
            return round(max(0.0, min(100.0, float(v))), 1)
        except Exception:   # noqa: BLE001 —— 公式写错时退回默认口径
            pass
    if k['cat'] == 'special':
        return [100.0, 80.0, 60.0, 40.0, 0.0][min(4, int(actual))]
    if (k.get('direction') or 'low') == 'high':
        t = K.num(tgt, 100) or 100
        return round(min(100.0, actual / t * 100), 1)
    t = K.num(tgt)
    if t <= 0:
        return round(max(0.0, 100 - 25 * actual), 1)
    return 100.0 if actual <= t else round(max(0.0, t / actual * 100), 1)


def _sup_keys(c, sid):
    s = db.get(c, 'supplier', sid) or {}
    return [x for x in (s.get('name'), s.get('code')) if x] or ['-']


def actuals(c, sid, st, en) -> dict:
    """六类指标的实测值：来料 PPM / 批次合格率（质量绩效口径）、顾客干扰次数（客诉 / 保修来源的 SCAR）、准时交付率与平均延误、特殊运费、
    特殊状态等级、现场表现次数（供应商稽核发现项 + 现场 / 保修 SCAR）。"""
    from ..qms_ext import metrics
    q = metrics.supplier_score(c, sid, st, en)
    sc = TABLES['scar']
    keys = _sup_keys(c, sid)
    scars = db.rows(c, 'scar', sc.c.supplier.in_(keys), sc.c.issued >= st, sc.c.issued < en)
    disrupt = sum(1 for x in scars if x.get('source_type') in ('complaint', 'warranty'))
    rl, pr, pl = TABLES['receipt_line'], TABLES['purchase_receipt'], TABLES['po_line']
    delays = []
    for r in c.execute(sa.select(pr.c.receive_date, pl.c.due).select_from(rl.join(pr, pr.c.id == rl.c.purchase_receipt).join(pl, pl.c.id == rl.c.po_line)).where(
            (pr.c.supplier == sid) & (pr.c.receive_date >= st) & (pr.c.receive_date < en) & pr.c.status.in_(('done', 'inspecting')))):
        if r.due and r.receive_date and r.receive_date > r.due:
            delays.append((r.receive_date - r.due).days)
    ft = TABLES['pu_freight']
    fr = db.rows(c, 'pu_freight', ft.c.supplier == sid, ft.c.date >= st, ft.c.date < en, ft.c.cause == 'supplier')
    at, ff = TABLES['qms_audit'], TABLES['audit_finding']
    field = int(c.execute(sa.select(sa.func.count()).select_from(ff.join(at, at.c.id == ff.c.audit)).where(
        (at.c.supplier == sid) & (sa.func.coalesce(at.c.actual_date, at.c.plan_date) >= st) & (sa.func.coalesce(at.c.actual_date, at.c.plan_date) < en)
        & ff.c.severity.in_(('major', 'minor')))).scalar() or 0) + sum(1 for x in scars if x.get('source_type') in ('audit', 'ncr'))
    s = db.get(c, 'supplier', sid) or {}
    return {'lots': (q.get('detail') or {}).get('lots') or 0, 'conform': q.get('ppm'), 'pass_rate': q.get('pass_rate'), 'disrupt': disrupt, 'delivery': q.get('otd'),
            'delay': round(sum(delays) / len(delays), 1) if delays else 0.0, 'freight': len(fr), 'freight_amt': K.r2(sum(K.num(x['amount']) for x in fr)),
            'special': SPECIAL_IDX.get(s.get('pu_special') or 'none', 0), 'special_code': s.get('pu_special') or 'none', 'field': field}


def scorecard(c, pid):
    """记分卡六类指标记分（质量原有的“计算”不动）：按“绩效指标”的权重和口径计算得分、加权综合得分、等级、环比、趋势、是否触发 SCAR / 降级。
    没有数据的指标不打分（得分空、备注写明），综合得分只按有数据的指标加权；本期没交货时，按事件计的指标是 0 次 / 无特殊状态也不算数据。
    一项数据都没有：综合得分 / 等级为空，处置“数据不足”，不触发 SCAR / 降级，按得分排名时排最后。"""
    p = db.get(c, 'supplier_perf', pid)
    st, en = K.period_bounds(p['period'])
    a = actuals(c, p['supplier'], st, en)
    kpis = [k for k in db.rows(c, 'pu_kpi', status='active')]
    K.need(kpis, _tr('还没有启用的绩效指标（应用设置 › 绩效指标）'))
    have = {x.get('kpi'): x for x in K.lines(c, 'pu_perf_line', 'perf', pid)}
    seq, tot, wsum, by_cat = 0, 0.0, 0.0, {}
    auto_notes = (_tr('无数据，不计分'), _tr('本期没有交货，不计分'))
    for k in sorted(kpis, key=lambda x: (list(KPI_ORDER).index(x['cat']) if x['cat'] in KPI_ORDER else 9, x['code'])):
        act = a.get(k['cat'])
        idle = not a['lots'] and k['cat'] in EVENT_CATS and act is not None and not act      # 没交货：0 次说明不了表现
        s = None if idle else kpi_score(c, k, act)
        w = K.num(k['weight'])
        if s is not None:
            tot += w * s
            wsum += w
            by_cat.setdefault(k['cat'], []).append(s)
        seq += 10
        tgt = k.get('target')
        met = None if s is None else ((act >= K.num(tgt)) if (k.get('direction') == 'high' and tgt is not None) else (act <= K.num(tgt)) if tgt is not None else s >= 80)
        vals = {'seq': seq, 'kpi': k['id'], 'code': k['code'], 'name': k['name'], 'basis': k.get('basis'), 'weight': w, 'target': tgt, 'actual': act, 'score': s,
                'weighted': round(w * s / 100, 2) if s is not None else None, 'met': None if met is None else bool(met)}
        note = None if s is not None else auto_notes[1] if idle else auto_notes[0]
        if note or (have.get(k['id']) or {}).get('note') in auto_notes:          # 手填的备注不动
            vals['note'] = note
        if k['id'] in have:
            K.quiet(c, 'pu_perf_line', have[k['id']]['id'], vals)
        else:
            db.insert(c, 'pu_perf_line', {'perf': pid, **vals}, raw=True)
    score = round(tot / wsum, 1) if wsum else None
    level = K.level_of(score, K.p(c, 'pu_kpi_grade'))
    t = TABLES['supplier_perf']
    prev = db.get(c, 'supplier_perf', supplier=p['supplier'], period=K.prev_period(p['period']))
    ps = (prev or {}).get('pu_score6')
    delta = round(score - ps, 1) if (score is not None and ps is not None) else None
    trend = None if delta is None else 'up' if delta > 1 else 'down' if delta < -1 else 'flat'
    scar = score is not None and score < K.pf(c, 'pu_kpi_scar_below')
    down = level is not None and level >= K.p(c, 'pu_kpi_down_level')
    acts = []
    if scar:
        acts.append(_tr('发 SCAR'))
    if down:
        acts.append(_tr('降级'))
    if trend == 'down':
        acts.append(_tr('约谈改善'))
    avg = lambda k_: round(sum(by_cat[k_]) / len(by_cat[k_]), 1) if by_cat.get(k_) else None  # noqa: E731
    K.quiet(c, 'supplier_perf', pid, {'pu_s_conform': avg('conform'), 'pu_n_disrupt': a['disrupt'], 'pu_s_disrupt': avg('disrupt'), 'pu_delay': a['delay'],
                                      'pu_s_delivery': avg('delivery'), 'pu_n_freight': a['freight'], 'pu_freight_amt': a['freight_amt'], 'pu_s_freight': avg('freight'),
                                      'pu_special': a['special_code'], 'pu_s_special': avg('special'), 'pu_n_field': a['field'], 'pu_s_field': avg('field'),
                                      'pu_score6': score, 'pu_level6': level, 'pu_prev': ps, 'pu_delta': delta, 'pu_trend': trend, 'pu_trig_scar': scar, 'pu_trig_down': down,
                                      'pu_action': _tr('、').join(acts) or (_tr('数据不足') if score is None else _tr('维持'))})
    _ = t
    return db.get(c, 'supplier_perf', pid)


KPI_ORDER = ('conform', 'disrupt', 'delivery', 'freight', 'special', 'field')


@action('supplier_perf', 'pu_score')
def _perf_score(c, p, body, user):
    p = scorecard(c, p['id'])
    return {'msg': _tr('综合得分 {s}，等级 {l}，{a}', s=p['pu_score6'] if p['pu_score6'] is not None else '—', l=p['pu_level6'] or '—', a=p.get('pu_action') or '')}


@action('supplier_perf', 'pu_issue')
def _perf_issue(c, p, body, user):
    if p.get('pu_score6') is None:
        p = scorecard(c, p['id'])
    made = []
    s = db.get(c, 'supplier', p['supplier']) or {}
    if p.get('pu_trig_scar'):
        sid = db.insert(c, 'scar', {'supplier': s.get('name') or s.get('code'), 'problem': _tr('{p} 记分卡综合得分 {v}（等级 {l}），低于要求', p=p['period'], v=p['pu_score6'], l=p['pu_level6']),
                                    'issued': K.today(), 'due': K.today() + timedelta(days=14), 'status': 'issued', 'source_type': 'audit', 'source_ref': _tr('记分卡 {p}', p=p['period'])})
        made.append(K.label(c, 'scar', sid))
    if p.get('pu_trig_down'):
        gid = db.insert(c, 'pu_grade_change', {'supplier': p['supplier'], 'new_grade': grade_for_level(p['pu_level6'], s.get('strategy')), 'basis': 'scorecard',
                                               'period': p['period'], 'basis_no': _tr('记分卡 {p}', p=p['period']), 'eff_date': K.today(),
                                               'note': _tr('记分卡触发降级：综合得分 {v}', v=p['pu_score6']), 'status': 'draft'})
        _gc_saved(c, gid, user, 'create')
        _cite(c, db.get(c, 'pu_grade_change', gid), p)
        made.append(K.label(c, 'pu_grade_change', gid))
    db.update(c, 'supplier_perf', p['id'], {'pu_stage6': 'issued', 'pu_action': ((p.get('pu_action') or '') + (' → ' + ', '.join(made) if made else ''))[:190]}, raw=True)
    return {'msg': _tr('已出具') + (_tr('；已起草 {v}', v=', '.join(made)) if made else '')}


@action('supplier_perf', 'pu_send')
def _perf_send(c, p, body, user):
    dash = lambda v: '—' if v is None else v      # noqa: E731 —— 无数据的指标不打分
    txt = '\n'.join(f"{x['code']} {x['name']}: {dash(x.get('actual'))} → {dash(x.get('score'))}" for x in K.lines(c, 'pu_perf_line', 'perf', p['id']))
    n = K.notify_supplier(c, p['supplier'], 'perf', _tr('{p} 绩效记分卡：综合得分 {s}，等级 {l}', p=p['period'], s=p.get('pu_score6'), l=p.get('pu_level6')), txt,
                          link=f"/e/supplier_perf?id={p['id']}")
    db.update(c, 'supplier_perf', p['id'], {'pu_stage6': 'sent'}, raw=True)
    return {'msg': _tr('已发送供应商（联系人 {n} 人）', n=n)}


def gen_scorecards(c, period, ptype='quarter') -> list:
    """生成记分卡：先按质量口径计算（有收货的供应商建 / 更新供应商绩效），再做六类指标记分。"""
    from ..qms_ext import metrics
    rows = metrics.compute_perf(c, period)
    out = []
    for r in rows:
        db.update(c, 'supplier_perf', r['id'], {'pu_ptype': ptype}, raw=True)
        out.append(scorecard(c, r['id']))
    return out


@view('supplier_perf', 'pu_cd', 'C / D 级')
def _v_perf_cd(t):
    return t.c.pu_level6.in_(('C', 'D'))


# ───────────────────────── 分级与调级 ─────────────────────────
@saved('pu_grade_change')
def _gc_saved(c, rid, user, op):
    g = db.get(c, 'pu_grade_change', rid)
    s = db.get(c, 'supplier', g['supplier']) or {}
    cur = g.get('cur_grade') or s.get('strategy') or 'approved'
    i, j = ORDER.index(cur) if cur in ORDER else 2, ORDER.index(g['new_grade']) if g.get('new_grade') in ORDER else 2
    t = TABLES['pu_cat_supply']
    caps = [K.num(x['share_cap']) for x in db.rows(c, 'pu_cat_supply', t.c.supplier == g['supplier']) if x.get('share_cap') is not None]
    before = max(caps) if caps else None
    vals = {'cur_grade': cur, 'direction': 'out' if g.get('new_grade') == 'phase_out' and cur != 'phase_out' else 'up' if j > i else 'down' if j < i else 'keep',
            'share_before': before, 'share_delta': K.r2(K.num(g['share_after']) - K.num(before)) if g.get('share_after') is not None and before is not None else None}
    if op == 'create':
        vals['applicant'] = g.get('applicant') or K.who(user)
    K.quiet(c, 'pu_grade_change', rid, vals)


def _cite(c, g, p):
    prev = db.get(c, 'supplier_perf', supplier=p['supplier'], period=K.prev_period(p['period']))
    pv = {x.get('kpi'): x for x in K.lines(c, 'pu_perf_line', 'perf', prev['id'])} if prev else {}
    for x in K.lines(c, 'pu_grade_change_line', 'gc', g['id']):
        db.delete(c, 'pu_grade_change_line', x['id'])
    ls = K.lines(c, 'pu_perf_line', 'perf', p['id'])
    for x in ls:
        pr = (pv.get(x.get('kpi')) or {}).get('score')
        db.insert(c, 'pu_grade_change_line', {'gc': g['id'], 'seq': x['seq'], 'code': x['code'], 'item': x['name'], 'weight': x['weight'], 'basis': x.get('basis'),
                                              'target': x.get('target'), 'actual': x.get('actual'), 'score': x['score'], 'prev': pr,
                                              'delta': round(x['score'] - pr, 1) if pr is not None and x['score'] is not None else None, 'weighted': x.get('weighted'),
                                              'met': x.get('met')}, raw=True)
    scored = [x for x in ls if x['score'] is not None]          # 无数据的指标不打分，不算“最低分”
    worst = min(scored, key=lambda x: x['score']) if scored else None
    s = db.get(c, 'supplier', p['supplier']) or {}
    sug = grade_for_level(p.get('pu_level6'), s.get('strategy'))
    db.update(c, 'pu_grade_change', g['id'], {'basis': 'scorecard', 'perf': p['id'], 'period': p['period'], 'basis_no': g.get('basis_no') or _tr('记分卡 {p}', p=p['period']),
                                              'perf_score': p.get('pu_score6'), 'perf_level': p.get('pu_level6'), 'q_score': p.get('pu_s_conform'), 'd_score': p.get('pu_s_delivery'),
                                              'new_grade': g.get('new_grade') if g.get('status') != 'draft' else sug, 'n_items': len(ls),
                                              'w_sum': K.r2(sum(K.num(x['weight']) for x in ls)), 'weighted_sum': K.r2(sum(K.num(x.get('weighted')) for x in ls)),
                                              'n_met': sum(1 for x in ls if x.get('met')),
                                              'n_down': sum(1 for x in scored if (pv.get(x.get('kpi')) or {}).get('score') is not None and x['score'] < pv[x['kpi']]['score']),
                                              'worst': f"{worst['name']} {worst['score']:g}" if worst else None,
                                              'basis_text': _tr('综合得分 {s}、等级 {l} → 建议“{g}”（A 优选 / B 合格 / C 观察 / D 淘汰中）',
                                                                s=p['pu_score6'] if p.get('pu_score6') is not None else '—', l=p.get('pu_level6') or '—',
                                                                g=K.enum_label('pu_grade_change', 'new_grade', sug))}, raw=True)
    _gc_saved(c, g['id'], None, 'update')


@action('pu_grade_change', 'cite')
def _gc_cite(c, g, body, user):
    if body.get('perf') not in (None, ''):
        p = db.get(c, 'supplier_perf', int(body['perf']))
    else:
        t = TABLES['supplier_perf']
        rs = db.rows(c, 'supplier_perf', t.c.supplier == g['supplier'], t.c.pu_score6.isnot(None), order=t.c.id.desc(), limit=1)
        p = rs[0] if rs else None
    K.need(p and p['supplier'] == g['supplier'], _tr('这个供应商还没有记分卡（先在绩效记分卡里“六类指标记分”）'))
    if p.get('pu_score6') is None:
        p = scorecard(c, p['id'])
    _cite(c, g, p)
    g = db.get(c, 'pu_grade_change', g['id'])
    return {'msg': _tr('已引用记分卡 {p}：综合得分 {s}，建议分级“{n}”', p=p['period'], s=p.get('pu_score6'), n=K.enum_label('pu_grade_change', 'new_grade', g['new_grade']))}


@action('pu_grade_change', 'submit')
def _gc_submit(c, g, body, user):
    db.update(c, 'pu_grade_change', g['id'], {'status': 'submitted'}, raw=True)
    return {'msg': _tr('已提交调级审批')}


def apply_grade(c, g, user=None):
    vals = {'strategy': g['new_grade']}
    if g['new_grade'] == 'phase_out':
        vals['pu_special'] = 'nbh'
    db.update(c, 'supplier', g['supplier'], vals, raw=True)
    if g.get('share_after') is not None:
        t = TABLES['pu_cat_supply']
        for x in db.rows(c, 'pu_cat_supply', t.c.supplier == g['supplier'], t.c.status.in_(('valid', 'expiring'))):
            db.update(c, 'pu_cat_supply', x['id'], {'share_cap': g['share_after']}, raw=True)
    db.update(c, 'pu_grade_change', g['id'], {'status': 'effective'}, raw=True)
    K.refresh_supplier(c, g['supplier'])


@action('pu_grade_change', 'approve')
def _gc_approve(c, g, body, user):
    db.update(c, 'pu_grade_change', g['id'], {'status': 'approved', 'approver': K.who(user), 'approve_date': K.today()}, raw=True)
    if g['eff_date'] <= K.today():
        apply_grade(c, db.get(c, 'pu_grade_change', g['id']), user)
        return {'msg': _tr('已批准并生效：供应商分级 = “{g}”', g=K.enum_label('pu_grade_change', 'new_grade', g['new_grade']))}
    return {'msg': _tr('已批准，{d} 生效', d=g['eff_date'])}


@action('pu_grade_change', 'reject')
def _gc_reject(c, g, body, user):
    db.update(c, 'pu_grade_change', g['id'], {'status': 'rejected', 'remark': ((g.get('remark') or '') + ' ' + _tr('[驳回：{v}]', v=body.get('reason') or '')).strip()}, raw=True)
    return {'msg': _tr('已驳回')}


@action('pu_grade_change', 'withdraw')
def _gc_withdraw(c, g, body, user):
    db.update(c, 'pu_grade_change', g['id'], {'status': 'withdrawn'}, raw=True)
    return {'msg': _tr('已撤回')}


@action('pu_grade_change', 'notify')
def _gc_notify(c, g, body, user):
    n = K.notify_supplier(c, g['supplier'], 'perf', _tr('供应商分级调整通知 {c}', c=g['code']),
                          _tr('分级由“{a}”调整为“{b}”，{d} 生效。{n}', a=K.enum_label('pu_grade_change', 'cur_grade', g.get('cur_grade')),
                              b=K.enum_label('pu_grade_change', 'new_grade', g['new_grade']), d=g['eff_date'], n=g.get('note') or ''))
    db.update(c, 'pu_grade_change', g['id'], {'notified': True}, raw=True)
    return {'msg': _tr('已通知供应商（联系人 {n} 人）', n=n)}


def grade_job(c):
    t = TABLES['pu_grade_change']
    n = 0
    for g in db.rows(c, 'pu_grade_change', t.c.status == 'approved', t.c.eff_date <= K.today()):
        apply_grade(c, g)
        n += 1
    return n
