"""品质维护与 SPC 基础：红牌（按批次 → 批次冻结单，按序列号 → 零件冻结；启用 / 单项放行 / 解除）、保质期方案（写回物料保质期 / 临期预警天数）、
加急物料关闭；SPC 样本（计量型：均值 / 极差 / 标准差，计数型：不良率）按规格限判超规格、按判异规则（8 条常用规则）判异，超规格可自动登记不合格品；
规格限“按样本计算控制限”（X̄-R：A2 / D3 / D4 取控制图系数表）。
"""
import math
import statistics

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..i18n import _tr
from ..schema import TABLES
from .common import now, num, on_save, who

# 常用控制图系数（n = 2…10）：A2 d2 D3 D4 A3 c4 B3 B4 Ã2 E2
COEF = {2: (1.880, 1.128, 0, 3.267, 2.659, 0.7979, 0, 3.267, 1.880, 2.660), 3: (1.023, 1.693, 0, 2.574, 1.954, 0.8862, 0, 2.568, 1.187, 1.772),
        4: (0.729, 2.059, 0, 2.282, 1.628, 0.9213, 0, 2.266, 0.796, 1.457), 5: (0.577, 2.326, 0, 2.114, 1.427, 0.9400, 0, 2.089, 0.691, 1.290),
        6: (0.483, 2.534, 0, 2.004, 1.287, 0.9515, 0.030, 1.970, 0.548, 1.184), 7: (0.419, 2.704, 0.076, 1.924, 1.182, 0.9594, 0.118, 1.882, 0.508, 1.109),
        8: (0.373, 2.847, 0.136, 1.864, 1.099, 0.9650, 0.185, 1.815, 0.433, 1.054), 9: (0.337, 2.970, 0.184, 1.816, 1.032, 0.9693, 0.239, 1.761, 0.412, 1.010),
        10: (0.308, 3.078, 0.223, 1.777, 0.975, 0.9727, 0.284, 1.716, 0.362, 0.975)}
COEF_COLS = ('a2', 'd2', 'd3', 'd4', 'a3', 'c4', 'b3', 'b4', 'a2m', 'e2')
# 默认判异规则：(编码, 名称, 模板, 适用图, n, m, k)
RULES = [('R1', '1 点超出 3σ', 'beyond', 'x', 1, None, 3), ('R2', '连续 9 点在中心线同一侧', 'run', 'x', 9, None, None),
         ('R3', '连续 6 点递增或递减', 'trend', 'x', 6, None, None), ('R4', '连续 14 点上下交替', 'alternate', 'x', 14, None, None),
         ('R5', '3 点中有 2 点超出 2σ（同侧）', 'zone_a', 'x', 2, 3, 2), ('R6', '5 点中有 4 点超出 1σ（同侧）', 'zone_b', 'x', 4, 5, 1),
         ('R7', '连续 15 点在 1σ 以内', 'stratify', 'x', 15, None, 1), ('R8', '连续 8 点在 1σ 以外（两侧）', 'mixture', 'x', 8, None, 1)]


def coef(c, n):
    r = db.get(c, 'bp_spc_coef', n=int(n)) if n else None
    if r and r.get('a2') is not None:
        return r
    base = COEF.get(int(n or 5)) or COEF[5]
    return dict(zip(COEF_COLS, base))


# ───────────────────────── 红牌 ─────────────────────────
def _lock_item(c, card, it, user):
    if it['kind'] == 'lot':
        h = db.get(c, 'lot_hold', lot=it['value'], status='hold')
        if not h:
            from ..services.gates import _after_hold
            hid = db.insert(c, 'lot_hold', {'lot': it['value'], 'material': card['material'], 'reason': _tr('红牌 {c}：{r}', c=card['code'], r=card['reason'])[:190]}, raw=True)
            _after_hold(c, hid, user)
            h = db.get(c, 'lot_hold', hid)
        db.update(c, 'bp_red_card_item', it['id'], {'state': 'locked', 'hold': h['id']}, raw=True)
        return True
    p = db.get(c, 'part', sn=it['value'])
    if not p:
        return False
    pe = TABLES['part_event']
    c.execute(pe.insert().values(sn=p['sn'], t=now(), station=_tr('质量'), event='hold', data={'prev': p['status'], 'red_card': card['code']}, created_at=now(), updated_at=now()))
    db.update(c, 'part', p['id'], {'status': 'hold'}, raw=True)
    db.update(c, 'bp_red_card_item', it['id'], {'state': 'locked', 'prev': p['status']}, raw=True)
    return True


def _unlock_item(c, card, it, user, state, note=''):
    if it['kind'] == 'lot' and it.get('hold'):
        h = db.get(c, 'lot_hold', it['hold'])
        others = [x for x in db.rows(c, 'bp_red_card_item', hold=it['hold'], state='locked') if x['id'] != it['id']]
        if h and h['status'] == 'hold' and not others:
            from ..services.gates import _hold_release
            _hold_release(c, h, {'note': note or _tr('红牌 {c} 解除', c=card['code'])}, user)
    elif it['kind'] == 'sn':
        p = db.get(c, 'part', sn=it['value'])
        if p and p['status'] == 'hold':
            db.update(c, 'part', p['id'], {'status': it.get('prev') or 'wip'}, raw=True)
            pe = TABLES['part_event']
            c.execute(pe.insert().values(sn=p['sn'], t=now(), station=_tr('质量'), event='release', data={'status': it.get('prev') or 'wip', 'red_card': card['code']},
                                         created_at=now(), updated_at=now()))
    db.update(c, 'bp_red_card_item', it['id'], {'state': state, 'by': who(user), 'at': now()}, raw=True)


def _card_count(c, cid):
    n = len(db.rows(c, 'bp_red_card_item', card=cid, state='locked'))
    db.update(c, 'bp_red_card', cid, {'locked_n': n}, raw=True)
    return n


@action('bp_red_card', 'activate')
def _rc_activate(c, r, body, user):
    if r['rtype'] == 'material' and not db.rows(c, 'bp_red_card_item', card=r['id'], limit=1):
        st = TABLES['stock']
        lots = sorted({x for x in c.execute(sa.select(st.c.lot).where((st.c.material == r['material']) & (st.c.qty > 0) & st.c.lot.isnot(None))).scalars() if x})
        for lot in lots:
            db.insert(c, 'bp_red_card_item', {'card': r['id'], 'kind': 'lot', 'value': lot, 'state': 'pending'}, raw=True)
    items = db.rows(c, 'bp_red_card_item', card=r['id'], state='pending')
    if not items and r['rtype'] != 'material':
        raise HTTPException(400, _tr('请先在红牌范围里加批次或序列号'))
    miss = [it['value'] for it in items if not _lock_item(c, r, it, user)]
    n = _card_count(c, r['id'])
    db.update(c, 'bp_red_card', r['id'], {'status': 'active', 'enabled_by': who(user), 'enabled_at': now()}, raw=True)
    return {'msg': _tr('已启用，锁定 {n} 项', n=n) + (_tr('；没找到：{v}', v=', '.join(miss[:5])) if miss else '')}


@action('bp_red_card', 'release')
def _rc_release(c, r, body, user):
    for it in db.rows(c, 'bp_red_card_item', card=r['id'], state='locked'):
        _unlock_item(c, r, it, user, 'released', body.get('note'))
    _card_count(c, r['id'])
    db.update(c, 'bp_red_card', r['id'], {'status': 'released', 'released_by': who(user), 'released_at': now(), 'release_note': (body.get('note') or '')[:190] or None},
              raw=True)
    return {'msg': _tr('已解除')}


@action('bp_red_card_item', 'pass_one')
def _rc_pass(c, it, body, user):
    card = db.get(c, 'bp_red_card', it['card'])
    _unlock_item(c, card, it, user, 'passed', body.get('note'))
    _card_count(c, card['id'])
    return {'msg': _tr('已放行 {v}', v=it['value'])}


@on_save('bp_red_card_item')
def _rc_item_saved(c, rid, user, op):
    it = db.get(c, 'bp_red_card_item', rid)
    card = db.get(c, 'bp_red_card', it['card'])
    if op == 'create' and card and card['status'] == 'active':          # 启用后再加的范围立即锁定
        _lock_item(c, card, it, user)
        _card_count(c, card['id'])


def red_card_of(c, lot=None, sn=None):
    """这个批次 / 序列号是否在启用的红牌里（给扫码 / 出库等环节查询用）。"""
    t = TABLES['bp_red_card_item']
    v = lot or sn
    if not v:
        return None
    r = c.execute(sa.select(t).where((t.c.value == str(v)) & (t.c.state == 'locked')).limit(1)).mappings().first()
    return db.get(c, 'bp_red_card', r['card']) if r else None


# ───────────────────────── 保质期 / 加急 ─────────────────────────
@on_save('material')
def _mat_shelf(c, rid, user, op):
    m = db.get(c, 'material', rid)
    if not m.get('bp_shelf'):
        return
    p = db.get(c, 'bp_shelf_life', m['bp_shelf'])
    if p and (m.get('shelf_days') != p['days'] or m.get('expiry_warn_days') != p['warn_days']):
        db.update(c, 'material', rid, {'shelf_days': p['days'], 'expiry_warn_days': p['warn_days']}, raw=True)


@on_save('bp_shelf_life')
def _plan_saved(c, rid, user, op):
    p = db.get(c, 'bp_shelf_life', rid)
    mt = TABLES['material']
    c.execute(mt.update().where(mt.c.bp_shelf == rid).values(shelf_days=p['days'], expiry_warn_days=p['warn_days']))


def recheck_extend(c, plan_id, times) -> int:
    """第 times 次超期复检合格后延长多少天（没配 = 0，超过最多次数 = 不允许，返回 -1）。"""
    p = db.get(c, 'bp_shelf_life', plan_id)
    if not p or times > (p['max_recheck'] or 0):
        return -1
    st = next((s for s in db.rows(c, 'bp_shelf_life_step', plan=plan_id) if s['times'] == times), None)
    return st['extend_days'] if st else 0


@action('bp_urgent', 'close')
def _urgent_close(c, r, body, user):
    db.update(c, 'bp_urgent', r['id'], {'status': 'closed'}, raw=True)
    return {'msg': _tr('已关闭')}


def is_urgent(c, material_id, po=None) -> bool:
    for r in db.rows(c, 'bp_urgent', material=material_id, status='open'):
        if not r.get('po') or not po or r['po'] == po:
            return True
    return False


# ───────────────────────── SPC ─────────────────────────
def _vals(s):
    out = []
    for x in str(s or '').replace(chr(0xff0c), ',').replace(';', ',').replace(' ', ',').split(','):
        x = x.strip()
        if x:
            try:
                out.append(float(x))
            except ValueError:
                raise HTTPException(400, _tr('测量值 {v} 不是数字', v=x))
    return out


def spec_for(c, s):
    if s.get('spec'):
        return db.get(c, 'bp_spc_spec', s['spec'])
    cand = [x for x in db.rows(c, 'bp_spc_spec', char=s.get('char'), enabled=True)] if s.get('char') else []
    cand.sort(key=lambda x: (x['material'] != s.get('material'), x['material'] is not None, x['scope'] != 'item'))
    return next((x for x in cand if x['material'] in (None, s.get('material'))), None)


def limits(c, spec, upto_id=None):
    """X̄-R 控制限：规格限上的标准控制限（启用时）或最近 总组数 个样本算出来的。返回 (x_cl, x_ucl, x_lcl, r_cl, r_ucl, r_lcl, sigma) 或 None。"""
    if spec and spec.get('fixed_cl') and spec.get('x_cl') is not None:
        sig = ((spec.get('x_ucl') or spec['x_cl']) - spec['x_cl']) / 3 or None
        return spec['x_cl'], spec.get('x_ucl'), spec.get('x_lcl'), spec.get('r_cl'), spec.get('r_ucl'), spec.get('r_lcl'), sig
    t = TABLES['bp_spc_sample']
    q = sa.select(t.c.mean, t.c.range, t.c.n).where((t.c.spec == spec['id']) & (t.c.kind == 'var') & t.c.mean.isnot(None))
    if upto_id:
        q = q.where(t.c.id <= upto_id)
    rows = c.execute(q.order_by(t.c.id.desc()).limit(int(spec.get('groups') or 25))).all()
    if len(rows) < 2:
        return None
    xbar = statistics.fmean(r[0] for r in rows)
    rbar = statistics.fmean(r[1] or 0 for r in rows)
    k = coef(c, rows[0][2] or spec.get('n') or 5)
    a2, d3, d4 = k['a2'] or 0.577, k['d3'] or 0, k['d4'] or 2.114
    return xbar, xbar + a2 * rbar, xbar - a2 * rbar, rbar, d4 * rbar, d3 * rbar, a2 * rbar / 3 if rbar else None


def judge(pts, cl, sig, rules) -> list:
    """判异：pts = 按时间顺序的点（最后一个是当前点），返回触发的规则编码。"""
    if not pts or cl is None or not sig:
        return []
    z = [(p - cl) / sig for p in pts]
    hit = []
    for r in rules:
        n, m, k = int(r.get('n') or 1), int(r.get('m') or 0), num(r.get('k'), 3)
        tpl = r['tpl']
        tail = z[-max(n, m, 1):]
        if tpl == 'beyond' and abs(z[-1]) > k:
            hit.append(r['code'])
        elif tpl == 'run' and len(z) >= n and (all(v > 0 for v in z[-n:]) or all(v < 0 for v in z[-n:])):
            hit.append(r['code'])
        elif tpl == 'trend' and len(pts) >= n and (all(pts[-n + i] < pts[-n + i + 1] for i in range(n - 1)) or all(pts[-n + i] > pts[-n + i + 1] for i in range(n - 1))):
            hit.append(r['code'])
        elif tpl == 'alternate' and len(pts) >= n and all((pts[-n + i + 1] - pts[-n + i]) * (pts[-n + i + 2] - pts[-n + i + 1]) < 0 for i in range(n - 2)):
            hit.append(r['code'])
        elif tpl in ('zone_a', 'zone_b') and len(z) >= m and m:
            lim = k
            if sum(1 for v in tail if v > lim) >= n or sum(1 for v in tail if v < -lim) >= n:
                hit.append(r['code'])
        elif tpl == 'stratify' and len(z) >= n and all(abs(v) < k for v in z[-n:]):
            hit.append(r['code'])
        elif tpl == 'mixture' and len(z) >= n and all(abs(v) > k for v in z[-n:]):
            hit.append(r['code'])
    return hit


def _rules_of(c, spec):
    rules = [r for r in db.rows(c, 'bp_spc_rule', enabled=True) if r['data'] in ('x', None)]
    want = [x.strip() for x in str((spec or {}).get('rules') or '').split(',') if x.strip()]
    return [r for r in rules if not want or r['code'] in want]


@on_save('bp_spc_sample')
def _sample_saved(c, rid, user, op):
    s = db.get(c, 'bp_spc_sample', rid)
    upd = {}
    spec = spec_for(c, s)
    if spec and not s.get('spec'):
        upd['spec'] = spec['id']
    if spec and not s.get('char'):
        upd['char'] = spec['char']
    if spec and not s.get('material'):
        upd['material'] = spec.get('material')
    if not s.get('time'):
        upd['time'] = now()
    if s['kind'] == 'attr':
        n = int(s.get('n') or 0)
        if n <= 0:
            raise HTTPException(400, _tr('计数型样本要填检查数'))
        upd.update({'p': round((s.get('ng') or 0) / n, 6), 'mean': None, 'range': None, 'sd': None})
    else:
        vs = _vals(s.get('values'))
        if not vs:
            raise HTTPException(400, _tr('计量型样本要填测量值'))
        upd.update({'n': len(vs), 'mean': round(statistics.fmean(vs), 6), 'range': round(max(vs) - min(vs), 6), 'sd': round(statistics.stdev(vs), 6) if len(vs) > 1 else 0.0})
        if spec:
            out = [v for v in vs if (spec.get('usl') is not None and spec['spec_type'] != 'lower' and v > spec['usl'])
                   or (spec.get('lsl') is not None and spec['spec_type'] != 'upper' and v < spec['lsl'])]
            upd['out_spec'] = bool(out)
    db.update(c, 'bp_spc_sample', rid, upd, raw=True)
    s = db.get(c, 'bp_spc_sample', rid)
    if spec and s['kind'] == 'var':
        lim = limits(c, spec, rid)
        if lim:
            t = TABLES['bp_spc_sample']
            pts = [x for x in c.execute(sa.select(t.c.mean).where((t.c.spec == spec['id']) & (t.c.id <= rid) & t.c.mean.isnot(None)).order_by(t.c.id.desc()).limit(30)).scalars()][::-1]
            hit = judge(pts, lim[0], lim[6], _rules_of(c, spec))
            db.update(c, 'bp_spc_sample', rid, {'ooc': bool(hit), 'ooc_rules': ','.join(hit) or None}, raw=True)
        if s.get('out_spec') and spec.get('auto_ncr') and not s.get('ncr'):
            nid = db.insert(c, 'ncr', {'material': s.get('material'), 'work_order': s.get('work_order'), 'qty': 1, 'station': s.get('char'), 'found_at': now(),
                                       'found_by': who(user), 'source': 'auto', 'status': 'open', 'disposition': 'pending',
                                       'root_cause': _tr('SPC 样本 {c} 超规格：{v}', c=s['code'], v=s.get('values'))})
            db.update(c, 'bp_spc_sample', rid, {'ncr': nid}, raw=True)


@action('bp_spc_spec', 'calc_cl')
def _calc_cl(c, r, body, user):
    lim = limits(c, {**r, 'fixed_cl': False})
    if not lim:
        raise HTTPException(409, _tr('样本不够：至少要 2 组计量型样本'))
    vals = dict(zip(('x_cl', 'x_ucl', 'x_lcl', 'r_cl', 'r_ucl', 'r_lcl'), (round(v, 6) if v is not None and not math.isnan(v) else None for v in lim[:6])))
    db.update(c, 'bp_spc_spec', r['id'], {**vals, 'fixed_cl': True}, raw=True)
    return {'msg': _tr('控制限：X̄ {a} [{b}, {d}]，R {e} [{f}, {g}]，已启用标准控制限', a=vals['x_cl'], b=vals['x_lcl'], d=vals['x_ucl'], e=vals['r_cl'],
                       f=vals['r_lcl'], g=vals['r_ucl'])}
