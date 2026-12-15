"""产前准备与工单扩展：产前准备项 → 工单产前准备确认单（人工确认 / 系统检查 / 豁免）→ 投产前检查（策略 prod.prep_gate），
工单“投产”动作，工单需求（工装 / 人员 / 标签类型 / 软件版本）从产品主数据带出，产品指定工艺路线自动带入工单。

流程：工单下达（策略 prod.prep_on_release 开着时自动建确认单 + 带出需求）→ 各角色在确认单上逐项确认 / 系统检查 → 状态“已确认”（或豁免）
→ 工单“投产”（released → in_progress）/ 工位开工预检（多一项“产前准备”）按策略放行或拦下。
"""
import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..i18n import _tr
from ..schema import TABLES
from . import policy
from .common import after, now, on_save, today, who

DONE = ('ok', 'na')


# ───────────────────────── 适用准备项 ─────────────────────────
def _line_workshop(c, line_id):
    ln = db.get(c, 'line', line_id) if line_id else None
    return ln['workshop'] if ln else None


def applicable(c, wo) -> list:
    """这张工单适用的准备项（启用的；产品 / 产线 / 车间 / 工艺段为空 = 不限；频率：换产品时 / 每天首单按产线上一张工单判断）。"""
    ws = _line_workshop(c, wo.get('line'))
    phase = policy.phase_of_wo(c, wo)
    out = []
    for it in db.rows(c, 'bp_prep_item', enabled=True, order=TABLES['bp_prep_item'].c.seq):
        if it['product'] and it['product'] != wo['product']:
            continue
        if it['line'] and it['line'] != wo.get('line'):
            continue
        if it['workshop'] and it['workshop'] != ws:
            continue
        if it['phase'] and it['phase'] != phase:
            continue
        if it['freq'] in ('product', 'day') and wo.get('line') and not _freq_due(c, it, wo):
            continue
        t = db.get(c, 'bp_prep_type', it['ptype'])
        if t and t.get('enabled') is False:
            continue
        out.append(it)
    return out


def _freq_due(c, it, wo) -> bool:
    wt, pt, lt = TABLES['work_order'], TABLES['bp_wo_prep'], TABLES['bp_wo_prep_line']
    prev = c.execute(sa.select(wt).where((wt.c.line == wo['line']) & (wt.c.id != wo['id']) & wt.c.status.in_(('released', 'in_progress', 'completed', 'closed')))
                     .order_by(wt.c.released_at.desc(), wt.c.id.desc()).limit(1)).mappings().first()
    if it['freq'] == 'product':
        return not prev or prev['product'] != wo['product']
    # 每天首单：今天这条产线还没有哪张确认单把这一项确认过
    rows = c.execute(sa.select(lt.c.at).select_from(lt.join(pt, pt.c.id == lt.c.prep)).where((pt.c.line == wo['line']) & (lt.c.item == it['id'])
                                                                                          & lt.c.result.in_(DONE) & lt.c.at.isnot(None))).scalars().all()
    return not any(a.date() == today() for a in rows if a)


# ───────────────────────── 确认单 ─────────────────────────
def sheet_of(c, wo_id):
    return db.get(c, 'bp_wo_prep', work_order=wo_id)


def generate(c, wo, user=None) -> dict:
    """建（或补齐）这张工单的产前准备确认单；没有适用的准备项时工单的产前准备状态 = 无需确认。"""
    items = applicable(c, wo)
    sh = sheet_of(c, wo['id'])
    if not items and not sh:
        db.update(c, 'work_order', wo['id'], {'bp_prep': 'none'}, raw=True)
        return {'id': None, 'added': 0}
    if not sh:
        rid = db.insert(c, 'bp_wo_prep', {'work_order': wo['id'], 'product': wo['product'], 'line': wo.get('line'), 'status': 'pending'}, raw=True)
        sh = db.get(c, 'bp_wo_prep', rid)
    have = {r['item'] for r in db.rows(c, 'bp_wo_prep_line', prep=sh['id'])}
    n = 0
    for it in items:
        if it['id'] in have:
            continue
        db.insert(c, 'bp_wo_prep_line', {'prep': sh['id'], 'seq': it['seq'], 'item': it['id'], 'ptype': it['ptype'], 'content': (it.get('content') or it['name'])[:190],
                                         'auto': it['auto'] or 'none', 'required': bool(it['required']), 'result': 'pending'}, raw=True)
        n += 1
    recount(c, sh['id'])
    return {'id': sh['id'], 'added': n}


def recount(c, prep_id):
    sh = db.get(c, 'bp_wo_prep', prep_id)
    ls = db.rows(c, 'bp_wo_prep_line', prep=prep_id)
    done = sum(1 for x in ls if x['result'] in DONE)
    open_ = sum(1 for x in ls if x['required'] and x['result'] not in DONE)
    vals = {'items_n': len(ls), 'done_n': done, 'open_n': open_}
    if sh['status'] != 'waived':
        st = 'done' if ls and open_ == 0 else 'partial' if done else 'pending'
        vals['status'] = st
        if st == 'done' and sh['status'] != 'done':
            vals['confirmed_at'] = now()
            vals['confirmed_by'] = next((x['by'] for x in sorted(ls, key=lambda x: x['at'] or now(), reverse=True) if x['by']), None)
    db.update(c, 'bp_wo_prep', prep_id, vals, raw=True)
    db.update(c, 'work_order', sh['work_order'], {'bp_prep': vals.get('status', sh['status'])}, raw=True)
    return vals


def _check_one(c, wo, ln) -> tuple:
    """系统检查一项：(结果, 说明)。"""
    a = ln['auto']
    if a == 'kitting':
        kit = db.rows(c, 'wo_kitting', work_order=wo['id'])
        if kit:
            short = [k for k in kit if k['status'] != 'ready']
            return ('ng', _tr('{n} 种物料未齐套', n=len(short))) if short else ('ok', _tr('物料已齐套'))
        bom = db.rows(c, 'wo_bom', work_order=wo['id'])
        if bom:
            need = [b for b in bom if b['issue_mode'] == 'pick' and (b['need'] or 0) > (b['issued'] or 0)]
            return ('ng', _tr('还有 {n} 种物料待领', n=len(need))) if need else ('ok', _tr('用料清单已领齐'))
        return 'pending', _tr('没有齐套 / 用料数据，请人工确认')
    if a == 'route':
        r = db.get(c, 'route', wo['route']) if wo.get('route') else None
        return ('ok', _tr('工艺路线 {c} 生效', c=r['code'])) if r and r['status'] == 'active' else ('ng', _tr('工单没有生效的工艺路线'))
    if a == 'param':
        packs = db.rows(c, 'param_pack', product=wo['product'])
        if not packs:
            return 'na', _tr('该产品没有工艺参数包要求')
        return ('ok', _tr('参数包已生效')) if any(p['status'] == 'active' for p in packs) else ('ng', _tr('工艺参数包没有生效版本'))
    if a in ('tooling', 'post', 'label', 'soft'):
        ent, src = {'tooling': ('bp_wo_tool_req', 'bp_op_tool'), 'post': ('bp_wo_post_req', 'bp_op_post'), 'label': ('bp_wo_lbtype', 'bp_prod_label'),
                    'soft': ('bp_wo_soft', 'bp_soft_ver')}[a]
        if db.rows(c, ent, work_order=wo['id'], limit=1):
            return 'ok', _tr('工单已指定')
        if db.rows(c, src, product=wo['product'], limit=1):
            return 'ng', _tr('产品有要求但工单还没带出（点工单的“带出工单需求”）')
        return 'na', _tr('该产品没有这项要求')
    if a == 'esop':
        docs = [d for d in db.rows(c, 'kb_doc', product=wo['product']) if d.get('esop_status') not in ('draft', 'review', 'disabled')]
        ctrl = [d for d in db.rows(c, 'ctrl_doc', product=wo['product']) if d['status'] == 'effective']
        if ctrl or docs:
            return 'ok', _tr('作业指导书已发布')
        return 'ng', _tr('没有找到已发布的作业指导书')
    if a == 'equipment':
        if not wo.get('line'):
            return 'pending', _tr('工单没有产线，请人工确认')
        eqs = [e['id'] for e in db.rows(c, 'equipment', line=wo['line'])]
        rt = TABLES['repair_order']
        open_ = db.rows(c, 'repair_order', rt.c.status.in_(('reported', 'assigned', 'repairing')), rt.c.equipment.in_(eqs or [0]))
        return ('ng', _tr('产线有 {n} 张未完维修单', n=len(open_))) if open_ else ('ok', _tr('产线设备无未完维修单'))
    return 'pending', ''


def auto_check(c, prep_id, user=None) -> int:
    sh = db.get(c, 'bp_wo_prep', prep_id)
    wo = db.get(c, 'work_order', sh['work_order'])
    n = 0
    for ln in db.rows(c, 'bp_wo_prep_line', prep=prep_id):
        if (ln['auto'] or 'none') == 'none' or ln['result'] in DONE and ln['by'] != _tr('系统检查'):
            continue
        res, det = _check_one(c, wo, ln)
        if res == 'pending':
            db.update(c, 'bp_wo_prep_line', ln['id'], {'detail': det[:190]}, raw=True)
            continue
        db.update(c, 'bp_wo_prep_line', ln['id'], {'result': res, 'detail': det[:190], 'by': _tr('系统检查'), 'at': now()}, raw=True)
        n += 1
    recount(c, prep_id)
    return n


def gate(c, wo) -> tuple:
    """投产前检查：('pass'|'warn'|'fail', 说明)。策略关闭 / 没有适用准备项 = pass。"""
    mode = policy.for_wo(c, 'prod.prep_gate', wo)
    if mode not in ('warn', 'block'):
        return 'pass', ''
    sh = sheet_of(c, wo['id'])
    if not sh:
        if not applicable(c, wo):
            return 'pass', _tr('没有适用的产前准备项')
        return ('fail' if mode == 'block' else 'warn'), _tr('还没有产前准备确认单')
    if sh['status'] in ('done', 'waived'):
        return 'pass', _tr('产前准备已确认') if sh['status'] == 'done' else _tr('产前准备已豁免：{n}', n=sh.get('waive_note') or '')
    return ('fail' if mode == 'block' else 'warn'), _tr('产前准备还有 {n} 项必须项未完成（{c}）', n=sh['open_n'] or 0, c=sh['code'])


# ───────────────────────── 确认单动作 ─────────────────────────
@action('bp_wo_prep', 'generate')
def _gen(c, r, body, user):
    wo = db.get(c, 'work_order', r['work_order'])
    res = generate(c, wo, user)
    return {'msg': _tr('带出 {n} 项准备项', n=res['added'])}


@action('bp_wo_prep', 'auto_check')
def _auto(c, r, body, user):
    n = auto_check(c, r['id'], user)
    sh = db.get(c, 'bp_wo_prep', r['id'])
    return {'msg': _tr('系统检查了 {n} 项；还有 {m} 项必须项未完成', n=n, m=sh['open_n'] or 0)}


@action('bp_wo_prep', 'confirm_all')
def _confirm_all(c, r, body, user):
    auto_check(c, r['id'], user)
    n = 0
    for ln in db.rows(c, 'bp_wo_prep_line', prep=r['id'], result='pending'):
        if (ln['auto'] or 'none') != 'none':
            continue
        db.update(c, 'bp_wo_prep_line', ln['id'], {'result': 'ok', 'by': who(user), 'at': now()}, raw=True)
        n += 1
    v = recount(c, r['id'])
    return {'msg': _tr('确认 {n} 项；还有 {m} 项必须项未完成', n=n, m=v['open_n'])}


@action('bp_wo_prep', 'waive')
def _waive(c, r, body, user):
    note = (body.get('note') or '').strip()
    if not note:
        raise HTTPException(400, _tr('请写豁免理由'))
    db.update(c, 'bp_wo_prep', r['id'], {'status': 'waived', 'waive_note': note[:190], 'confirmed_by': who(user), 'confirmed_at': now()}, raw=True)
    db.update(c, 'work_order', r['work_order'], {'bp_prep': 'waived'}, raw=True)
    return {'msg': _tr('已豁免')}


def _line_act(res):
    def fn(c, r, body, user):
        sh = db.get(c, 'bp_wo_prep', r['prep'])
        if sh and sh['status'] == 'waived':
            raise HTTPException(409, _tr('确认单已豁免'))
        db.update(c, 'bp_wo_prep_line', r['id'], {'result': res, 'by': who(user), 'at': now(), 'note': (body.get('note') or r.get('note') or '')[:190] or None}, raw=True)
        recount(c, r['prep'])
        return {'msg': _tr('已更新')}
    return fn


for _a in ('ok', 'ng', 'na'):
    action('bp_wo_prep_line', _a)(_line_act(_a))


@on_save('bp_wo_prep')
def _prep_saved(c, rid, user, op):
    sh = db.get(c, 'bp_wo_prep', rid)
    wo = db.get(c, 'work_order', sh['work_order'])
    if op == 'create':
        if db.rows(c, 'bp_wo_prep', TABLES['bp_wo_prep'].c.id != rid, work_order=sh['work_order'], limit=1):
            raise HTTPException(400, _tr('这张工单已经有产前准备确认单'))
        db.update(c, 'bp_wo_prep', rid, {'product': wo['product'], 'line': wo.get('line')}, raw=True)
        generate(c, wo, user)
    else:
        recount(c, rid)


@on_save('bp_wo_prep_line')
def _line_saved(c, rid, user, op):
    ln = db.get(c, 'bp_wo_prep_line', rid)
    it = db.get(c, 'bp_prep_item', ln['item'])
    if op == 'create' and it:
        db.update(c, 'bp_wo_prep_line', rid, {'ptype': it['ptype'], 'content': (it.get('content') or it['name'])[:190], 'auto': it['auto'] or 'none',
                                              'required': bool(it['required'])}, raw=True)
    if ln['result'] in DONE and not ln['by']:
        db.update(c, 'bp_wo_prep_line', rid, {'by': who(user), 'at': now()}, raw=True)
    recount(c, ln['prep'])


# ───────────────────────── 工单：投产 / 带出需求 ─────────────────────────
@action('work_order', 'start')
def _wo_start(c, wo, body, user):
    if wo['status'] != 'released':
        raise HTTPException(409, _tr('只有已下达的工单可以投产'))
    st, det = gate(c, wo)
    if st == 'fail':
        raise HTTPException(409, _tr('不能投产：{d}', d=det))
    db.update(c, 'work_order', wo['id'], {'status': 'in_progress', 'started_at': now()}, raw=True)
    return {'msg': _tr('已投产') + (_tr('（提醒：{d}）', d=det) if st == 'warn' else '')}


def requirements(c, wo, user=None) -> dict:
    """从产品主数据带出工单需求：工装（产品工序工装）、人员（产品工序岗位，没有就按工艺工序岗位）、标签类型（产品标签 + 客户标签）、软件版本。
    来源 = 产品 / 客户的行重新生成；手工 / 变更加的行保留。"""
    out = {}
    route = wo.get('route')

    def fit(r):
        return r.get('enabled') is not False and (not r.get('route') or not route or r['route'] == route)

    def regen(ent, rows):
        t = TABLES[ent]
        c.execute(t.delete().where((t.c.work_order == wo['id']) & t.c.source.in_(('product', 'customer'))))
        for r in rows:
            db.insert(c, ent, {'work_order': wo['id'], **r}, raw=True)
        out[ent] = len(rows)
    regen('bp_wo_tool_req', [{'seq': r['seq'], 'process': r['process'], 'tooling_type': r['tooling_type'], 'main': r['main'], 'qty': r['qty'] or 1, 'source': 'product'}
                             for r in db.rows(c, 'bp_op_tool', product=wo['product']) if fit(r)])
    posts = [r for r in db.rows(c, 'bp_op_post', product=wo['product']) if fit(r)]
    if not posts and route:
        posts = db.rows(c, 'bp_route_post', route=route)
    regen('bp_wo_post_req', [{'seq': r['seq'], 'process': r['process'], 'post': r['post'], 'grade': r.get('grade'), 'headcount': r['headcount'] or 1, 'source': 'product'}
                             for r in posts])
    labels = [dict(r, source='product') for r in db.rows(c, 'bp_prod_label', product=wo['product']) if r.get('enabled') is not False]
    cust = _customer_of(c, wo)
    if cust:
        labels += [dict(r, source='customer') for r in db.rows(c, 'bp_cust_label', customer=cust) if r.get('enabled') is not False
                   and r['product'] in (None, wo['product'])]
    regen('bp_wo_lbtype', [{'seq': r['seq'], 'use': r['use'], 'lb_type': r['lb_type'], 'rule': r.get('rule'), 'check': r.get('check'), 'std_qty': r.get('std_qty'),
                            'template': r.get('template'), 'source': r['source']} for r in labels])
    softs = [r for r in db.rows(c, 'bp_soft_ver', product=wo['product'], status='active')
             if (not r['valid_from'] or r['valid_from'] <= today()) and (not r['valid_to'] or r['valid_to'] >= today())]
    regen('bp_wo_soft', [{'soft_code': r['soft_code'], 'version': r['version'], 'file_name': r.get('file_name'), 'checksum': r.get('checksum'),
                          'process': r.get('process'), 'source': 'product'} for r in softs])
    return out


def _customer_of(c, wo):
    if wo.get('sales_order'):
        so = db.get(c, 'sales_order', wo['sales_order'])
        if so and so.get('customer'):
            return so['customer']
    name = (wo.get('customer') or '').strip()
    if not name:
        return None
    ct = TABLES['customer']
    r = c.execute(sa.select(ct.c.id).where((ct.c.code == name) | (ct.c.name == name) | (ct.c.short_name == name)).limit(1)).scalar()
    return r


@action('work_order', 'bp_reqs')
def _wo_reqs(c, wo, body, user):
    if wo['status'] in ('closed', 'cancelled'):
        raise HTTPException(409, _tr('工单已关闭'))
    n = requirements(c, wo, user)
    g = generate(c, wo, user)
    return {'msg': _tr('带出工装 {a} 行、人员 {b} 行、标签类型 {l} 行、软件版本 {s} 行；产前准备确认单补 {p} 项',
                       a=n['bp_wo_tool_req'], b=n['bp_wo_post_req'], l=n['bp_wo_lbtype'], s=n['bp_wo_soft'], p=g['added'])}


@after('work_order', 'release')
def _on_release(c, row, body, user, res):
    wo = db.get(c, 'work_order', row['id'])
    if wo['status'] != 'released' or not policy.on(c, 'prod.prep_on_release', policy.phase_of_wo(c, wo)):
        return
    requirements(c, wo, user)
    generate(c, wo, user)


@on_save('work_order')
def _wo_saved(c, rid, user, op):
    """产品指定工艺路线：新建 / 修改工单没选工艺路线时，按 产品 + 产线（再看车间）带出默认的指定路线。"""
    wo = db.get(c, 'work_order', rid)
    if wo.get('route') or not wo.get('product'):
        return
    rows = [r for r in db.rows(c, 'bp_route_assign', product=wo['product'], enabled=True)]
    if not rows:
        return
    ws = _line_workshop(c, wo.get('line'))

    def score(r):
        if r['line'] and r['line'] != wo.get('line'):
            return -1
        if r['workshop'] and r['workshop'] != ws:
            return -1
        return (2 if r['line'] else 0) + (1 if r['workshop'] else 0) + (0.5 if r['is_default'] else 0)
    best = max(rows, key=score)
    if score(best) >= 0:
        db.update(c, 'work_order', rid, {'route': best['route']}, raw=True)


def precheck_item(c, op, wo):
    """工位开工预检多一项“产前准备”（mes_ext.floor.PRECHECK_HOOKS）：策略关闭时不出现。"""
    if not wo:
        return None
    if policy.for_wo(c, 'prod.prep_gate', wo) not in ('warn', 'block'):
        return None
    st, det = gate(c, wo)
    return {'key': 'prep', 'name': _tr('产前准备'), 'source': 'MES', 'status': st, 'detail': det or _tr('产前准备已确认')}
