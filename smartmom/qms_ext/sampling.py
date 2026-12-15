"""抽样：GB/T 2828.1-2012 / ISO 2859-1 计数抽样（一次抽样）+ 宽严度转换 + 跳检。

查表（不近似）：
  表 1   批量 × 检验水平（S-1…S-4、I、II、III）→ 样本量字码 A…R
  表 2-A 正常检验一次抽样：字码 → 样本量（2…2000），字码 × AQL（0.010…1000）→ Ac/Re 或箭头（↓ 用下面第一个方案，↑ 用上面第一个方案，
         箭头后的方案连样本量一起换）
  表 2-B 加严检验（多一行 S = 3150）；表 2-C 放宽检验（样本量 2…800，Ac/Re 同正常检验的数列）
三张表都是"对角线"结构：每一行 0/1 出现的列比上一行左移一格，往右依次是箭头和 1/2、2/3、3/4、5/6、7/8（加严 8/9）…；
下面用每行 0/1 所在列 + 数列生成整张表（结果和标准逐格一致，tests/cov_qms_check.py 抽查了常用格）。

转移规则（标准 9.3）：
  正常 → 加严：连续不超过 5 批中有 2 批不接收；      加严 → 正常：连续 5 批接收；
  正常 → 放宽：转移得分 ≥ 30（Ac ≥ 2 时按严一级 AQL 也能接收 +3，否则清零；Ac 0/1 接收 +2，否则清零），并且生产稳定、主管批准
               （默认要人点"转放宽（确认）"；勾"自动放宽"则自动转）；
  放宽 → 正常：有一批不接收；                         加严检验累计 5 批不接收 → 暂停检验（供方改进后"恢复检验"回到加严）。
跳检：连续达标批数达到后进入跳检，跳检期间每 N 批检 1 批；任何一批不合格立即恢复逐批检验并重新鉴定。
"""
from ..i18n import _tr
import math

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..db import clock
from ..schema import TABLES
from ..schema_qms_ext import AQLS, SEVERITY
from . import common as K

LETTERS = 'ABCDEFGHJKLMNPQR'
N_NORMAL = [2, 3, 5, 8, 13, 20, 32, 50, 80, 125, 200, 315, 500, 800, 1250, 2000]
N_REDUCED = [2, 2, 2, 3, 5, 8, 13, 20, 32, 50, 80, 125, 200, 315, 500, 800]
LOT_MAX = [8, 15, 25, 50, 90, 150, 280, 500, 1200, 3200, 10000, 35000, 150000, 500000, None]
TABLE1 = {'S-1': 'AAAABBBBCCCCDDD', 'S-2': 'AAABBBCCCDDDEEE', 'S-3': 'AABBCCDDEEFFGGH', 'S-4': 'AABCCDEEFGGHJJK',
          'I': 'AABCCDEFGHJKLMN', 'II': 'ABCDEFGHJKLMNPQ', 'III': 'BCDEFGHJKLMNPQR'}
UP, DOWN = 'up', 'down'
SEQ_N = [(0, 1), UP, DOWN, (1, 2), (2, 3), (3, 4), (5, 6), (7, 8), (10, 11), (14, 15), (21, 22), (30, 31), (44, 45)]
SEQ_T = [(0, 1), DOWN, (1, 2), (2, 3), (3, 4), (5, 6), (8, 9), (12, 13), (18, 19), (27, 28), (41, 42)]
AC_SEQ = [0, 1, 2, 3, 5, 7, 10, 14, 21, 30, 44]


def code_letter(lot: int, level: str = 'II') -> str:
    if level not in TABLE1:
        raise ValueError(_tr('检验水平不对：{v}', v=level))
    lot = max(2, int(lot))
    for i, mx in enumerate(LOT_MAX):
        if mx is None or lot <= mx:
            return TABLE1[level][i]
    return TABLE1[level][-1]


def _aql_idx(aql) -> int:
    s = str(aql).strip()
    for i, a in enumerate(AQLS):
        if s == a or (_f(s) is not None and abs(_f(s) - float(a)) < 1e-9):
            return i
    raise ValueError(_tr('AQL 不在标准系列里：{v}', v=aql))


def _f(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _cell(sev, r, a):
    """(样本量, Ac/Re 元组 | 箭头)。r = 字码行（加严多一行 16 = S），a = AQL 列。"""
    if sev == 'tightened':
        if r == 16:            # 加严表最后一行 S：只有 AQL 0.010 一格
            return 3150, ((1, 2) if a == 0 else UP)
        d = a - (16 - r)
        cell = DOWN if d < 0 else UP if d >= len(SEQ_T) or (d >= 9 and r > 4) else SEQ_T[d]
        return N_NORMAL[r], cell
    if sev == 'reduced':
        n = N_REDUCED[r]
        rr = N_NORMAL.index(n)
        d = a - (13 - rr)
        cell = DOWN if d < 0 else UP if d >= len(SEQ_N) or (d >= 11 and rr > 4) else SEQ_N[d]
        return n, cell
    d = a - (14 - r)
    cell = DOWN if d < 0 else UP if d >= len(SEQ_N) or (d >= 11 and r > 4) else SEQ_N[d]
    return N_NORMAL[r], cell


def single_plan(letter: str, aql, severity: str = 'normal') -> dict:
    """字码 + AQL + 宽严档 → {letter, n, ac, re, arrow}（按箭头找到实际使用的方案，字码随之改变）。"""
    sev = severity if severity in ('normal', 'tightened', 'reduced') else 'normal'
    a = _aql_idx(aql)
    r0 = r = LETTERS.index(letter)
    last = 16 if sev == 'tightened' else 15
    seen, path = set(), []
    while True:
        n, cell = _cell(sev, r, a)
        if isinstance(cell, tuple):
            return {'letter': 'S' if r == 16 else LETTERS[r], 'n': n, 'ac': cell[0], 're': cell[1], 'from_letter': LETTERS[r0], 'arrow': path[0] if path else None}
        if (r, cell) in seen:
            break
        seen.add((r, cell))
        path.append(cell)
        if cell == UP:
            r = r - 1 if r > 0 else r + 1
        else:
            r = r + 1 if r < last else r - 1
    # 放宽表 A–C 同为 2 件：箭头在同样本量的行之间来回时，往下找第一格方案
    for rr in range(r0, last + 1):
        n, cell = _cell(sev, rr, a)
        if isinstance(cell, tuple):
            return {'letter': LETTERS[rr], 'n': n, 'ac': cell[0], 're': cell[1], 'from_letter': LETTERS[r0], 'arrow': DOWN}
    raise ValueError(_tr('查不到抽样方案'))


def aql_plan(lot: int, aql, level='II', severity='normal') -> dict:
    lot = int(lot or 0)
    if lot <= 0:
        raise ValueError(_tr('批量要大于 0'))
    letter = code_letter(lot, level)
    p = single_plan(letter, aql, severity)
    p.update({'lot': lot, 'aql': str(aql), 'level': level, 'severity': severity, 'full': p['n'] >= lot})
    if p['full']:
        p['n'] = lot            # 样本量 ≥ 批量：100% 检验
    return p


def tighter_ac(ac: int) -> int:
    """严一级 AQL 时的接收数（同一样本量）：Ac 数列往前一个。"""
    if ac in AC_SEQ:
        i = AC_SEQ.index(ac)
        return AC_SEQ[i - 1] if i > 0 else 0
    return max(0, ac - 1)


def plan_for(c, plan: dict, lot: int, severity='normal') -> dict:
    """按抽样方案记录算本批的样本量 / Ac / Re。"""
    st = plan.get('stype') or 'aql'
    lot = int(lot or 0)
    if st == 'full' or lot <= 1:
        return {'n': max(1, lot), 'ac': 0, 're': 1, 'letter': '', 'full': True, 'severity': severity, 'lot': lot}
    if st == 'fixed':
        n = min(int(plan.get('fixed_n') or 5), lot)
        ac = int(plan.get('ac') or 0)
        return {'n': n, 'ac': ac, 're': ac + 1, 'letter': '', 'full': n >= lot, 'severity': severity, 'lot': lot}
    if st == 'percent':
        n = math.ceil(lot * float(plan.get('percent') or 10) / 100.0)
        if plan.get('min_n'):
            n = max(n, int(plan['min_n']))
        if plan.get('max_n'):
            n = min(n, int(plan['max_n']))
        n = min(max(1, n), lot)
        ac = int(plan.get('ac') or 0)
        return {'n': n, 'ac': ac, 're': ac + 1, 'letter': '', 'full': n >= lot, 'severity': severity, 'lot': lot}
    p = aql_plan(lot, plan.get('aql') or '1.0', plan.get('level') or 'II', severity if plan.get('switching', True) is not False else 'normal')
    if st == 'c0':
        p['ac'], p['re'] = 0, 1
    return p


# ───────────────────────── 宽严度转换 ─────────────────────────
def switch_row(c, material, supplier=None, plan=None, create=True):
    t = TABLES['sampling_switch']
    q = sa.select(t).where(t.c.material == material)
    q = q.where(t.c.supplier == supplier) if supplier else q.where(t.c.supplier.is_(None))
    r = c.execute(q.limit(1)).mappings().first()
    if r:
        r = dict(r)
        if plan and not r.get('plan'):
            db.update(c, 'sampling_switch', r['id'], {'plan': plan}, raw=True)
            r['plan'] = plan
        return r
    if not create:
        return None
    rid = db.insert(c, 'sampling_switch', {'material': material, 'supplier': supplier, 'plan': plan, 'severity': 'normal', 'ok_run': 0, 'ng_recent': 0, 'score': 0,
                                           'tighten_ng': 0, 'history': [], 'reduce_score': 30, 'auto_reduce': False}, raw=True)
    return db.get(c, 'sampling_switch', rid)


def _segment(hist):
    """最近一次转档之后的批次。"""
    out = []
    for x in hist:
        if x.get('switch'):
            out = []
        else:
            out.append(x)
    return out


def _switch(c, row, to, reason, hist):
    hist = hist + [{'switch': to, 't': db.jsonable(clock.now()), 'reason': reason}]
    vals = {'severity': to, 'last_switch': clock.now(), 'last_reason': reason, 'ok_run': 0, 'ng_recent': 0, 'score': 0, 'can_reduce': False,
            'need_tighten': False, 'history': hist[-30:]}
    if to != 'stopped':
        vals['tighten_ng'] = 0
    db.update(c, 'sampling_switch', row['id'], vals, raw=True)
    K.notify(c, 'qc', _tr('抽样宽严转档：{m} → {to}', m=_mat_label(c, row['material']), to=_tr(SEVERITY[to])),
             reason, level='warn' if to in ('tightened', 'stopped') else 'info', link=f"/e/sampling_switch?id={row['id']}")
    return {'to': to, 'reason': reason}


def _mat_label(c, mid):
    m = db.get(c, 'material', mid) if mid else None
    return f"{m['code']} {m['name']}" if m else '-'


def record_lot(c, row: dict, accepted: bool, n_ng: int = 0, ac: int = 0, lot: str = '') -> dict:
    """一批的检验结论写进宽严档案，按转移规则转档。返回 {severity, switched?}。"""
    sev = row.get('severity') or 'normal'
    hist = list(K.jl(row.get('history')) or [])
    hist.append({'t': db.jsonable(clock.now()), 'lot': lot, 'ok': bool(accepted), 'ng': int(n_ng or 0), 'ac': int(ac or 0), 'sev': sev})
    seg = _segment(hist)
    vals = {'history': hist[-30:]}
    switched = None
    if sev == 'normal':
        last5 = seg[-5:]
        rej = sum(1 for x in last5 if not x['ok'])
        score = row.get('score') or 0
        if accepted:
            score = (score + 3 if int(n_ng or 0) <= tighter_ac(int(ac)) else 0) if int(ac or 0) >= 2 else score + 2
        else:
            score = 0
        run = 0
        for x in reversed(seg):
            if not x['ok']:
                break
            run += 1
        vals.update({'score': score, 'ng_recent': rej, 'ok_run': run, 'need_tighten': rej >= 2, 'can_reduce': score >= (row.get('reduce_score') or 30)})
        db.update(c, 'sampling_switch', row['id'], vals, raw=True)
        if rej >= 2:
            switched = _switch(c, row, 'tightened', _tr('连续 {n} 批中 {k} 批不接收（正常 → 加严）', n=len(last5), k=rej), hist)
        elif vals['can_reduce'] and row.get('auto_reduce'):
            switched = _switch(c, row, 'reduced', _tr('转移得分 {s} ≥ {t}（正常 → 放宽，自动）', s=score, t=row.get('reduce_score') or 30), hist)
        elif vals['can_reduce'] and not row.get('can_reduce'):
            K.notify(c, 'qc', _tr('{m} 满足放宽条件（转移得分 {s}），请确认是否转放宽', m=_mat_label(c, row['material']), s=score), '', link=f"/e/sampling_switch?id={row['id']}")
    elif sev == 'tightened':
        if accepted:
            run = (row.get('ok_run') or 0) + 1
            vals.update({'ok_run': run})
            db.update(c, 'sampling_switch', row['id'], vals, raw=True)
            if run >= 5:
                switched = _switch(c, row, 'normal', _tr('加严检验连续 5 批接收（加严 → 正常）'), hist)
        else:
            tn = (row.get('tighten_ng') or 0) + 1
            vals.update({'ok_run': 0, 'tighten_ng': tn})
            db.update(c, 'sampling_switch', row['id'], vals, raw=True)
            if tn >= 5:
                switched = _switch(c, row, 'stopped', _tr('加严检验累计 5 批不接收：暂停检验，待供方改进'), hist)
    elif sev == 'reduced':
        run = ((row.get('ok_run') or 0) + 1) if accepted else 0
        vals.update({'ok_run': run})
        db.update(c, 'sampling_switch', row['id'], vals, raw=True)
        if not accepted:
            switched = _switch(c, row, 'normal', _tr('放宽检验出现不接收批（放宽 → 正常）'), hist)
    else:
        db.update(c, 'sampling_switch', row['id'], vals, raw=True)
    return {'severity': (switched or {}).get('to') or sev, 'switched': switched}


def _manual(to, allow=None, msg=''):
    def fn(c, r, body, user):
        if allow and r['severity'] not in allow:
            raise HTTPException(409, _tr('当前档不能做这一步'))
        if to == 'reduced' and not r.get('can_reduce') and not body.get('force'):
            raise HTTPException(409, _tr('还不满足放宽条件（转移得分 {s} / {t}）', s=r.get('score') or 0, t=r.get('reduce_score') or 30))
        res = _switch(c, r, to, (body.get('reason') or '') or _tr(msg) + _tr('（{who} 手工）', who=K.who(user)), list(K.jl(r.get('history')) or []))
        return {'msg': _tr('已转为：{v}', v=_tr(SEVERITY[res['to']]))}
    return fn


action('sampling_switch', 'to_normal')(_manual('normal', ('tightened', 'reduced'), '转正常'))
action('sampling_switch', 'to_tightened')(_manual('tightened', ('normal', 'reduced'), '转加严'))
action('sampling_switch', 'to_reduced')(_manual('reduced', ('normal',), '转放宽'))
action('sampling_switch', 'resume')(_manual('tightened', ('stopped',), '供方改进后恢复检验（加严）'))
K.states('sampling_switch', 'severity', to_normal=['tightened', 'reduced'], to_tightened=['normal', 'reduced'], to_reduced=['normal'], resume=['stopped'])
K.form('sampling_switch', 'to_reduced', K.fld('reason', '批准说明'))


# ───────────────────────── 跳检 ─────────────────────────
def skip_rule_of(c, material, supplier):
    t = TABLES['skip_rule']
    rows = db.rows(c, 'skip_rule', t.c.material == material, t.c.status == 'active')
    for r in rows:
        if r['supplier'] == supplier:
            return r
    return next((r for r in rows if not r['supplier']), None)


def skip_decide(c, material, supplier) -> dict | None:
    """来一批：跳检中且不在"每 N 批检 1 批"的那一批 → 跳过（返回规则）。"""
    r = skip_rule_of(c, material, supplier)
    if not r or not r['skipping']:
        return None
    n = (r['lot_no'] or 0) + 1
    db.update(c, 'skip_rule', r['id'], {'lot_no': n, 'last_lot': clock.now()}, raw=True)
    every = max(1, int(r['skip_every'] or 1))
    return None if n % every == 0 else r


def skip_result(c, material, supplier, accepted: bool):
    r = skip_rule_of(c, material, supplier)
    if not r:
        return
    if accepted:
        run = (r['ok_run'] or 0) + 1
        vals = {'ok_run': run, 'last_lot': clock.now()}
        if not r['skipping'] and run >= (r['qualify_n'] or 10):
            vals.update({'skipping': True, 'lot_no': 0})
            K.notify(c, 'qc', _tr('{m} 连续 {n} 批合格，进入跳检（每 {k} 批检 1 批）', m=_mat_label(c, material), n=run, k=r['skip_every'] or 1), '',
                     link=f"/e/skip_rule?id={r['id']}")
        db.update(c, 'skip_rule', r['id'], vals, raw=True)
    else:
        db.update(c, 'skip_rule', r['id'], {'ok_run': 0, 'skipping': False, 'lot_no': 0, 'last_lot': clock.now()}, raw=True)
        if r['skipping']:
            K.notify(c, 'qc', _tr('{m} 跳检期间出现不合格：恢复逐批检验并重新鉴定', m=_mat_label(c, material)), '', level='warn', link=f"/e/skip_rule?id={r['id']}")


@action('skip_rule', 'reset')
def _skip_reset(c, r, body, user):
    db.update(c, 'skip_rule', r['id'], {'ok_run': 0, 'skipping': False, 'lot_no': 0}, raw=True)
    return {'msg': _tr('已重新鉴定：恢复逐批检验')}


# ───────────────────────── 接入来料检验 ─────────────────────────
def template_plan(c, tpl_id):
    tpl = db.get(c, 'insp_template', tpl_id) if tpl_id else None
    if tpl and tpl.get('sampling_plan'):
        p = db.get(c, 'sampling_plan', tpl['sampling_plan'])
        if p and p['status'] == 'active':
            return p
    if tpl and tpl.get('insp_type'):
        it = db.get(c, 'insp_type', tpl['insp_type'])
        if it and it.get('sampling_plan'):
            p = db.get(c, 'sampling_plan', it['sampling_plan'])
            if p and p['status'] == 'active':
                return p
    return None


def apply_to_record(c, rec_id, material, supplier, lot_qty, lot_code=''):
    """给一张来料检验单定样本量：先看跳检，再按方案 + 宽严档查表。返回 {'skipped': bool, ...}。"""
    rec = db.get(c, 'insp_record', rec_id)
    plan = template_plan(c, rec.get('template'))
    if not plan:
        return {'skipped': False, 'plan': None}
    sk = skip_decide(c, material, supplier)
    if sk:
        db.update(c, 'insp_record', rec_id, {'result': 'OK', 'task': 'skipped', 'qty_sample': 0, 'sampling_plan': plan['id'], 'lot_qty': int(lot_qty or 0),
                                             'remark': ((rec.get('remark') or '') + _tr('；跳检放行（每 {k} 批检 1 批）', k=sk['skip_every'] or 1))[:190]}, raw=True)
        return {'skipped': True, 'plan': plan['id']}
    sw = switch_row(c, material, supplier, plan['id']) if plan.get('switching', True) is not False else None
    sev = (sw or {}).get('severity') or 'normal'
    if sev == 'stopped':
        K.notify(c, 'qc', _tr('{m} 处于"暂停检验"：本批需要质量负责人决定是否接收', m=_mat_label(c, material)), '', level='urgent', link=f"/e/insp_record?id={rec_id}")
        sev = 'tightened'
    p = plan_for(c, plan, int(lot_qty or 0), sev)
    db.update(c, 'insp_record', rec_id, {'qty_sample': p['n'], 'ac': p['ac'], 're': p['re'], 'sample_code': p.get('letter') or '', 'severity': sev,
                                         'lot_qty': int(lot_qty or 0), 'sampling_plan': plan['id'], 'task': rec.get('task') or 'todo'}, raw=True)
    return {'skipped': False, 'plan': plan['id'], **p}


def lot_decided(c, rec: dict, material, supplier):
    """来料检验单判定后（入库时）：结果计入宽严档案和跳检；每张单只计一次。"""
    if rec.get('switched') or rec.get('task') == 'skipped' or rec.get('result') not in ('OK', 'NG') or not rec.get('sampling_plan'):
        return None
    plan = db.get(c, 'sampling_plan', rec['sampling_plan'])
    out = None
    if plan and plan.get('switching', True) is not False:
        sw = switch_row(c, material, supplier, plan['id'])
        out = record_lot(c, sw, rec['result'] == 'OK', rec.get('qty_ng') or 0, rec.get('ac') or 0, rec.get('lot') or rec.get('code'))
    skip_result(c, material, supplier, rec['result'] == 'OK')
    db.update(c, 'insp_record', rec['id'], {'switched': True}, raw=True)
    return out


def _receipt_lines(c, rid):
    from ..erp import core
    return core.lines_of(c, 'purchase_receipt', rid)


def after_post(c, r, body, user, res):
    """采购收货"收货送检"之后：每张来料检验单按抽样方案定样本量 / 跳检；全部跳检时直接按检验结果入库。"""
    lines = _receipt_lines(c, r['id'])
    n_insp = n_skip = 0
    for ln in lines:
        if not ln.get('insp_record'):
            continue
        n_insp += 1
        x = apply_to_record(c, ln['insp_record'], ln['material'], r['supplier'], ln['qty'], ln.get('lot'))
        if x.get('skipped'):
            n_skip += 1
        from . import insp as INS
        INS.assign_record(c, ln['insp_record'])
    if n_insp and n_skip == n_insp:
        from ..crud import ACTIONS
        rr = db.get(c, 'purchase_receipt', r['id'])
        if rr['status'] == 'inspecting':
            out = ACTIONS[('purchase_receipt', 'settle')](c, rr, {}, user)
            return {**(res or {}), 'msg': _tr('全部跳检放行：') + (out or {}).get('msg', ''), 'skipped': n_skip}
    if n_skip:
        return {**(res or {}), 'msg': (res or {}).get('msg', '') + _tr('（其中 {n} 张跳检放行）', n=n_skip), 'skipped': n_skip}
    return res


def after_settle(c, r, body, user, res):
    for ln in _receipt_lines(c, r['id']):
        if ln.get('insp_record'):
            rec = db.get(c, 'insp_record', ln['insp_record'])
            if rec:
                lot_decided(c, rec, ln['material'], r['supplier'])
    return res


@action('insp_record', 'aql_judge')
def _aql_judge(c, rec, body, user):
    if rec.get('ac') is None:
        raise HTTPException(400, _tr('这张检验单没有按抽样方案定 Ac/Re'))
    ng = int(body.get('qty_ng') if body.get('qty_ng') not in (None, '') else (rec.get('qty_ng') or 0))
    res = 'OK' if ng <= int(rec['ac']) else 'NG'
    db.update(c, 'insp_record', rec['id'], {'qty_ng': ng, 'result': res, 'task': 'done', 'inspector': rec.get('inspector'), 'time': rec.get('time') or clock.now()}, raw=True)
    return {'msg': _tr('样本 {n} 件，不合格 {ng} 件，Ac={ac} / Re={re}：{v}', n=rec.get('qty_sample') or 0, ng=ng, ac=rec['ac'], re=rec.get('re'),
                       v=_tr('接收') if res == 'OK' else _tr('拒收'))}


K.form('insp_record', 'aql_judge', K.fld('qty_ng', '样本中不合格数', 'int'))


# ───────────────────────── 推荐方案（规则版 + 大模型说明） ─────────────────────────
def history(c, material, supplier=None, n=20):
    """该物料（可按供方）最近 n 批来料检验结论：经收货明细找检验单。"""
    rt, rl, pr = TABLES['insp_record'], TABLES['receipt_line'], TABLES['purchase_receipt']
    q = (sa.select(rt.c.id, rt.c.result, rt.c.qty_ng, rt.c.qty_sample, rt.c.time).select_from(rl.join(rt, rt.c.id == rl.c.insp_record).join(pr, pr.c.id == rl.c.purchase_receipt))
         .where((rl.c.material == material) & rt.c.result.in_(('OK', 'NG'))))
    if supplier:
        q = q.where(pr.c.supplier == supplier)
    return [dict(x) for x in c.execute(q.order_by(rt.c.id.desc()).limit(n)).mappings()]


def recommend(c, material, supplier=None) -> dict:
    rows = history(c, material, supplier)
    lots = len(rows)
    rej = sum(1 for x in rows if x['result'] == 'NG')
    rate = rej / lots if lots else None
    sev_row = switch_row(c, material, supplier, create=False)
    if lots < 5:
        rec = {'stype': 'aql', 'aql': '1.0', 'level': 'II', 'why': _tr('历史批次不足 5 批：按正常检验、一般检验水平 II、AQL 1.0 起步，满 10 批后再评估')}
    elif rej == 0 and lots >= 10:
        rec = {'stype': 'aql', 'aql': '1.0', 'level': 'II', 'skip': True,
               'why': _tr('最近 {n} 批全部合格：保持 AQL 1.0 / 水平 II，可启用跳检（连续 10 批合格后每 3 批检 1 批）并允许转放宽', n=lots)}
    elif rate is not None and rate >= 0.2:
        rec = {'stype': 'aql', 'aql': '0.65', 'level': 'III', 'why': _tr('最近 {n} 批不合格 {k} 批（{p:.0f}%）：收紧到 AQL 0.65、水平 III，并对供方发 SCAR', n=lots, k=rej, p=rate * 100)}
    elif rate is not None and rate >= 0.1:
        rec = {'stype': 'aql', 'aql': '1.0', 'level': 'III', 'why': _tr('最近 {n} 批不合格 {k} 批：提高检验水平到 III，保持 AQL 1.0', n=lots, k=rej)}
    else:
        rec = {'stype': 'aql', 'aql': '1.0', 'level': 'II', 'why': _tr('最近 {n} 批不合格 {k} 批：维持正常检验 AQL 1.0 / 水平 II', n=lots, k=rej)}
    return {'material': material, 'supplier': supplier, 'lots': lots, 'rejected': rej, 'rate': rate, 'severity': (sev_row or {}).get('severity') or 'normal',
            'recommend': rec}
