"""仓储单据：通用引擎（五维状态、提交 / 审核 / 驳回 / 撤回 / 过账 / 作废 / 关闭 / 冻结 / 红冲、合计、明细默认值）+ 各单据过账：

  生产入库（需检入待检）、其他入库（批号规则 / 货主 / 序列号）、其他出库（按出库策略分配、设备领用回写维修工单）、报废（金额定档逐级审批、挂 NCR）、
  直接调拨（一步 / 两步：调出 → 在途仓 → 调入、在途损耗）、调拨申请（下推调拨单）、移库、库存调整（数量 / 批次 / 状态）、状态转换、组装拆卸（BOM 带子件、成本平衡）、
  属性变更（批号 / 货主）、盘盈盘亏、初始库存单（审核写入期初）、库存冻结（按物料 / 批次 / 库位 / 库区 / 仓库）。
"""
import sqlalchemy as sa
from fastapi import HTTPException

from .. import crud, db
from ..crud import action
from ..i18n import _tr
from ..schema import BY_NAME, TABLES
from ..schema_wm import DOCS, LIFECYCLE, RED_DOCS, STD_LC
from . import common as K, params as P, stockops as S

DONE_WORD = {'submitted': '提交', 'approved': '审核', 'void': '作废'}
ON_SAVE: dict = {}       # 实体 → [fn(c, id, user, op)]


def saved(*ents):
    def deco(fn):
        for e in ents:
            ON_SAVE.setdefault(e, []).append(fn)
        return fn
    return deco


def ln_of(ent):
    return ent + '_line'


def dlines(c, ent, rid):
    return K.lines(c, ln_of(ent), 'doc', rid)


def lc_of(ent):
    """动作 → (字段, 可执行取值)：通用表 + 单据自己的覆盖（None = 没有这个动作）。"""
    out = dict(STD_LC) if ent in DOCS else {}
    for a, v in (LIFECYCLE.get(ent) or {}).items():
        if v is None:
            out.pop(a, None)
        else:
            out[a] = v
    if ent not in RED_DOCS:
        out.pop('red', None)
    return out


def once_of(ent, act):
    """只能执行一次的过账类动作的第二个条件 (字段, 可执行取值, 提示)：状态流转表只看一个字段，“过账 / 调出”之后单据状态还是“已审核”，
    要再看执行状态 / 在途进度，否则再点一次（或网络重试）会再记一遍账。"""
    if act == 'post' and ent in DOCS:
        return 'exec_status', (None, 'todo'), _tr('单据已过账，不能重复过账')
    if act == 'out' and ent == 'wm_transfer':
        return 'transit', (None, 'wait_out'), _tr('调拨单已调出，不能重复调出')
    return None


def check_once(ent, act, row):
    once = once_of(ent, act)
    if once and row.get(once[0]) not in once[1]:
        raise HTTPException(409, once[2])


def check_state(ent, act, row):
    """按状态流转表检查（接口直接调动作也拦）；冻结的单据除了解冻都不能动，关闭的不能过账；已过账 / 已调出的不能再执行。"""
    check_once(ent, act, row)
    lc = lc_of(ent)
    if act in lc:
        f, ok = lc[act]
        if row.get(f) not in ok:
            fdef = next((x for x in BY_NAME[ent].fields if x.name == f), None)
            cur = row.get(f)
            if isinstance(cur, bool) and fdef is not None:          # 布尔字段：显示“字段名：是 / 否”
                lab = _tr('{f}：{v}', f=_tr(fdef.label), v=_tr('是') if cur else _tr('否'))
            else:
                lab = _tr((fdef.enum or {}).get(cur, cur)) if fdef is not None and fdef.enum and cur in fdef.enum else (cur if cur not in (None, '') else '—')
            raise HTTPException(409, _tr('当前状态“{s}”不能执行这个操作', s=lab))
    if ent in DOCS:
        if row.get('frz_status') == 'frozen' and act not in ('unfreeze', 'ai'):
            raise HTTPException(409, _tr('单据已冻结，先解冻'))
        if row.get('close_status') in ('closed', 'final') and act in ('post', 'out', 'in', 'loss', 'submit', 'approve'):
            raise HTTPException(409, _tr('单据已关闭'))


# ───────────────────────── 合计与默认值 ─────────────────────────
def recalc(c, ent, rid):
    h = db.get(c, ent, rid)
    if not h:
        return
    ls = dlines(c, ent, rid)
    lt = TABLES[ln_of(ent)]
    cols = lt.c
    lots, locs, sns, near = set(), set(), 0, None
    qty = amt = 0.0
    for ln in ls:
        m = K.mat(c, ln['material'])
        upd = {}
        if 'unit' in cols and not ln.get('unit') and m.get('unit'):
            upd['unit'] = m['unit']
        q = float(ln.get('qty') or 0)
        if 'unit_cost' in cols and 'amount' in cols:
            uc = ln.get('unit_cost')
            if uc in (None, '') and ent not in ('wm_misc_in', 'wm_init'):
                uc = K.unit_cost(c, ln['material'])
                upd['unit_cost'] = K.r4(uc)
            a = K.r2(abs(q) * float(uc or 0))
            if a != (ln.get('amount') or 0):
                upd['amount'] = a
            amt += a
        if upd:
            c.execute(lt.update().where(lt.c.id == ln['id']).values(**upd))
        qty += q
        if ln.get('lot'):
            lots.add(ln['lot'])
        for f in ('location', 'from_loc', 'to_loc'):
            if ln.get(f):
                locs.add(ln[f])
        sns += len(K.split_sns(ln.get('sns')))
        if ln.get('expiry') and (near is None or ln['expiry'] < near):
            near = ln['expiry']
    vals = {'line_count': len(ls), 'qty_total': K.r4(qty), 'amount': K.r2(amt), 'base_amount': K.r2(amt * float(h.get('rate') or 1))}
    hc = TABLES[ent].c
    for k, v in (('lot_n', len(lots)), ('loc_n', len(locs)), ('sn_n', sns), ('near_expiry', near)):
        if k in hc:
            vals[k] = v
    extra = RECALC.get(ent)
    if extra:
        vals.update(extra(c, h, dlines(c, ent, rid)) or {})
    vals = {k: v for k, v in vals.items() if k in hc and h.get(k) != v}
    if vals:
        db.update(c, ent, rid, vals, raw=True)


RECALC: dict = {}


def _recalc(ent):
    def deco(fn):
        RECALC[ent] = fn
        return fn
    return deco


def _line_defaults(c, ent, rid):
    """明细默认值：仓库 = 表头仓库、库区 = 库位所属库区、单位。"""
    lt = TABLES[ent]
    ln = db.get(c, ent, rid)
    if not ln or not ln.get('doc'):
        return None
    pent = ent[:-5]
    h = db.get(c, pent, ln['doc']) or {}
    upd = {}
    cols = lt.c
    if 'warehouse' in cols and not ln.get('warehouse'):
        upd['warehouse'] = h.get('warehouse') or h.get('from_wh')
    if 'location' in cols and not ln.get('location') and h.get('default_loc'):
        upd['location'] = h['default_loc']
    if 'area' in cols and not ln.get('area') and (ln.get('location') or upd.get('location')):
        upd['area'] = K.loc_area(c, ln.get('location') or upd.get('location'))
    if 'from_area' in cols and ln.get('from_loc') and not ln.get('from_area'):
        upd['from_area'] = K.loc_area(c, ln['from_loc'])
    if 'to_area' in cols and ln.get('to_loc') and not ln.get('to_area'):
        upd['to_area'] = K.loc_area(c, ln['to_loc'])
    if 'state' in cols and not ln.get('state'):
        upd['state'] = 'good'
    if ent == 'wm_scrap_line' and not ln.get('state'):
        upd['state'] = 'ng'
    if ent == 'wm_adjust_line' and ln.get('count_adj_line') and ln.get('qty_after') is None:      # 盘盈盘亏单下推（BOTP-35）：调整后 = 当前账面 ± 差异
        cl = db.get(c, 'wm_count_adj_line', ln['count_adj_line']) or {}
        ca = db.get(c, 'wm_count_adj', cl.get('doc')) or {}
        wh = ln.get('warehouse') or upd.get('warehouse') or h.get('warehouse')
        rows = S.stock_rows(c, ln['material'], wh, ln.get('lot'), ln.get('location')) if ln.get('location') else S.stock_rows(c, ln['material'], wh, ln.get('lot'))
        book = sum(float(r['qty'] or 0) for r in rows)
        upd['qty_after'] = K.r4(book + float(ln.get('qty') or 0) * (1 if ca.get('doc_type') == 'gain' else -1))
    upd = {k: v for k, v in upd.items() if v is not None}
    if upd:
        c.execute(lt.update().where(lt.c.id == rid).values(**upd))
    return pent, ln['doc']


def on_save(c, entity, rid, user, op):
    """通用新增 / 修改之后：明细补默认值、表头重算；初始库存单的仓库要先启用。"""
    if entity.startswith('wm_') and entity.endswith('_line') and entity[:-5] in DOCS + ('wm_init',):
        r = _line_defaults(c, entity, rid)
        if r:
            recalc(c, *r)
            return
    if entity in DOCS + ('wm_init',):
        h = db.get(c, entity, rid)
        if op == 'create' and not h.get('doc_date'):
            db.update(c, entity, rid, {'doc_date': K.today()}, raw=True)
        recalc(c, entity, rid)
    for fn in ON_SAVE.get(entity, ()):
        fn(c, rid, user, op)


def guard(entity, op, body, user, row):
    """动作：按状态流转表检查；修改：只有草稿能改（冻结 / 关闭的不能改）；明细：表头不是草稿不能增删改。"""
    if entity.endswith('_line') and entity[:-5] in DOCS + ('wm_init',) and op in ('create', 'update', 'delete'):
        pid = (row or {}).get('doc') or (body or {}).get('doc')
        if pid:
            with db.engine.connect() as c:
                h = db.get(c, entity[:-5], int(pid))
            if h and h.get('status') not in ('draft', None):
                raise HTTPException(409, _tr('单据 {c} 不是草稿，明细不能再改（先撤回 / 驳回）', c=h.get('code')))
        return None
    if entity in DOCS + ('wm_init',) and op == 'update' and row:
        if row.get('status') not in ('draft', None) and set(body or {}) - {'remark', 'red_reason', 'appr_note'}:
            raise HTTPException(409, _tr('单据已{s}，不能再改（先撤回 / 驳回）', s=_tr(DONE_WORD.get(row['status'], row['status']))))
    if op in ('create', 'update', 'delete') or not row:
        return None
    if entity in DOCS or entity in LIFECYCLE or entity == 'wm_init':
        check_state(entity, op, row)
    return None


# ───────────────────────── 通用动作 ─────────────────────────
def need_appr(c, ent):
    return ent in P.plist(c, 'wm_appr_docs')


def _approve_now(c, r, user, note=None):
    db.update(c, r['_ent'], r['id'], {'status': 'approved', 'appr_status': 'approved' if r.get('appr_status') == 'pending' else 'none',
                                      'approver': K.who(user), 'approved_at': K.now(), **({'appr_note': note} if note and 'appr_note' in TABLES[r['_ent']].c else {})},
              raw=True)


def submit(ent):
    def fn(c, r, body, user):
        r = {**r, '_ent': ent}
        ls = dlines(c, ent, r['id'])
        K.need(ls, _tr('单据没有明细'))
        for ln in ls:
            q = ln.get('qty') if 'qty' in ln else ln.get('qty_after')
            if ent != 'wm_adjust':
                K.need(q not in (None, '') and float(q) > 0, _tr('第 {n} 行数量要大于 0', n=ln.get('seq') or ln['id']))
        recalc(c, ent, r['id'])
        CHECK.get(ent, lambda *a: None)(c, db.get(c, ent, r['id']), dlines(c, ent, r['id']), user)
        if need_appr(c, ent):
            vals = {'status': 'submitted', 'appr_status': 'pending'}
            if ent == 'wm_scrap':
                vals.update(_scrap_level(c, db.get(c, ent, r['id'])))
            db.update(c, ent, r['id'], vals, raw=True)
            K.notify(c, _tr('{l} {code} 待审批', l=_tr(BY_NAME[ent].label), code=r['code']), '', role=_appr_role(c, ent, r), link=f'/e/{ent}')
            return {'msg': _tr('已提交，等待审批')}
        _approve_now(c, {**r, 'appr_status': 'none'}, user)
        return {'msg': _tr('已提交（无需审批，已自动审核）')}
    return fn


def _appr_role(c, ent, r):
    if ent == 'wm_scrap':
        chain = _scrap_chain(c, float(r.get('amount') or 0))
        return chain[0] if chain else 'warehouse'
    return 'manager' if ent in ('wm_adjust', 'wm_count_adj', 'wm_attr_change') else 'warehouse'


def unsubmit(ent):
    def fn(c, r, body, user):
        db.update(c, ent, r['id'], {'status': 'draft', 'appr_status': 'withdrawn'}, raw=True)
        return {'msg': _tr('已撤回')}
    return fn


def approve(ent):
    def fn(c, r, body, user):
        if P.on(c, 'wm_dual_check') and ent in ('wm_status_conv', 'wm_attr_change'):
            creator = _creator(c, ent, r['id'])
            K.need(not creator or creator != (user or {}).get('username'), _tr('双人复核：审核人不能是制单人'), 409)
            db.update(c, ent, r['id'], {'checker2': K.who(user)}, raw=True)
        if ent == 'wm_scrap':
            return _scrap_approve(c, r, body, user)
        _approve_now(c, {**r, '_ent': ent}, user, body.get('note'))
        if ent == 'wm_count_adj' and P.on(c, 'wm_cnt_auto_adj'):
            pass
        return {'msg': _tr('已审核')}
    return fn


def reject(ent):
    def fn(c, r, body, user):
        vals = {'status': 'draft', 'appr_status': 'rejected'}
        if 'appr_note' in TABLES[ent].c:
            vals['appr_note'] = body.get('note') or ''
        if ent == 'wm_scrap':
            vals['appr_done'] = 0
        db.update(c, ent, r['id'], vals, raw=True)
        return {'msg': _tr('已驳回')}
    return fn


def post(ent):
    def fn(c, r, body, user):
        from . import guards
        check_once(ent, 'post', r)          # 程序内部代为过账（发货作业、收货完成）不经过接口守卫，这里再拦一次
        guards.period_check(c, r.get('doc_date'), _tr(BY_NAME[ent].label))
        ls = dlines(c, ent, r['id'])
        for chk in PRE_POST.get(ent, ()):
            chk(c, r, ls, user)
        res = POST[ent](c, r, ls, body, user) or {}
        db.update(c, ent, r['id'], {'exec_status': 'done', 'posted_by': K.who(user), 'posted_at': K.now()}, raw=True)
        recalc(c, ent, r['id'])
        return {'msg': res.get('msg') or _tr('已过账'), **{k: v for k, v in res.items() if k != 'msg'}}
    return fn


def void(ent):
    def fn(c, r, body, user):
        K.need(r.get('exec_status') in (None, 'todo'), _tr('已执行的单据不能作废，请用“红冲”'), 409)
        db.update(c, ent, r['id'], {'status': 'void', 'remark': ((r.get('remark') or '') + ' ' + (body.get('note') or '')).strip() or None}, raw=True)
        return {'msg': _tr('已作废')}
    return fn


def close(ent):
    def fn(c, r, body, user):
        db.update(c, ent, r['id'], {'close_status': 'closed'}, raw=True)
        return {'msg': _tr('已关闭')}
    return fn


def freeze(ent):
    def fn(c, r, body, user):
        db.update(c, ent, r['id'], {'frz_status': 'frozen'}, raw=True)
        return {'msg': _tr('已冻结')}
    return fn


def unfreeze(ent):
    def fn(c, r, body, user):
        db.update(c, ent, r['id'], {'frz_status': 'normal'}, raw=True)
        return {'msg': _tr('已解冻')}
    return fn


def red(ent):
    """红冲：生成一张红字单据（同样的明细，反方向过账），原单记红冲单号。"""
    def fn(c, r, body, user):
        K.need(not r.get('is_red'), _tr('红字单据不能再红冲'), 409)
        K.need(not r.get('red_code'), _tr('已红冲（{c}）', c=r.get('red_code')), 409)
        hd = {k: v for k, v in r.items() if k not in ('id', 'code', 'created_at', 'updated_at', 'status', 'appr_status', 'exec_status', 'approver', 'approved_at',
                                                       'posted_by', 'posted_at', 'red_code')}
        hd.update({'red_of': r['id'], 'is_red': True, 'red_reason': body.get('reason') or r.get('red_reason') or _tr('红冲'), 'doc_date': K.today(),
                   'status': 'approved', 'appr_status': 'none', 'approver': K.who(user), 'approved_at': K.now()})
        if 'transit' in hd:
            hd['transit'] = 'wait_out'
        nid = db.insert(c, ent, hd)
        for ln in dlines(c, ent, r['id']):
            d = {k: v for k, v in ln.items() if k not in ('id', 'created_at', 'updated_at')}
            d['doc'] = nid
            for k in ('qty_out', 'qty_in', 'qty_transit', 'qty_loss', 'qty_alloc', 'qty_done'):
                if k in d:
                    d[k] = 0
            db.insert(c, ln_of(ent), d, raw=True)
        nr = db.get(c, ent, nid)
        REVERSE[ent](c, nr, r, dlines(c, ent, nid), user)
        db.update(c, ent, nid, {'exec_status': 'done', 'posted_by': K.who(user), 'posted_at': K.now()}, raw=True)
        db.update(c, ent, r['id'], {'red_code': nr['code'], 'red_reason': hd['red_reason']}, raw=True)
        recalc(c, ent, nid)
        return {'msg': _tr('已红冲：{c}', c=nr['code']), 'id': nid, 'code': nr['code']}
    return fn


def _creator(c, ent, rid):
    from ..schema import audit_t
    try:
        r = c.execute(sa.select(audit_t.c.user).where((audit_t.c.entity == ent) & (audit_t.c.entity_id == rid) & (audit_t.c.action == 'create'))
                      .order_by(audit_t.c.id).limit(1)).first()
        return r[0] if r else None
    except Exception:   # noqa: BLE001 —— 审计表结构不同时不做双人复核的制单人比对
        return None


POST: dict = {}
REVERSE: dict = {}
CHECK: dict = {}
PRE_POST: dict = {}          # 单据 -> [fn(c, 抬头, 明细, 用户)]：过账前的检查（同一事务，可抛 HTTPException 拦下；别的模块挂上，所有过账入口都走）


def _post(ent):
    def deco(fn):
        POST[ent] = fn
        return fn
    return deco


def register():
    for ent in DOCS:
        for a, mk in (('submit', submit), ('unsubmit', unsubmit), ('approve', approve), ('reject', reject), ('void', void), ('close', close),
                      ('freeze', freeze), ('unfreeze', unfreeze)):
            if a in BY_NAME[ent].actions:
                crud.ACTIONS[(ent, a)] = mk(ent)
        if ent in POST and 'post' in BY_NAME[ent].actions:
            crud.ACTIONS[(ent, 'post')] = post(ent)
        if ent in RED_DOCS:
            crud.ACTIONS[(ent, 'red')] = red(ent)


# ───────────────────────── 批次 / 序列号 / 成本小工具 ─────────────────────────
def gen_lot(c, ent, h, ln, m, wh):
    """入库没填批次：启用批次管理的物料（或单据要求自动生成）按批号规则生成。"""
    if ln.get('lot'):
        return ln['lot']
    mtype = m.get('mtype')
    auto = (h.get('lot_gen') == 'auto') or (m.get('lot_ctrl') and P.on(c, 'wm_lot_auto', wh=wh, mtype=mtype))
    if not auto:
        return None
    rule = h.get('lot_rule') or P.p(c, 'wm_lot_rule', mtype=mtype)
    if rule:
        v = K.rule_code(c, rule, ent, {**h, 'material': m.get('id')}, 'mat_lot', 'lot')
        if v:
            return v
    return f"{h['code']}-{ln.get('seq') or ln['id']}"


def insp_type(want):
    """检验类型：质量模块扩展了 FQC / RQC 时用它，否则退回 OQC / IQC。"""
    try:
        from ..schema_qms_ext import EXT_ENUM
        if want in (EXT_ENUM.get(('insp_record', 'itype')) or {}):
            return want
    except ImportError:
        pass
    return {'FQC': 'OQC', 'RQC': 'IQC'}.get(want, want)


def upsert_lot(c, material, lot, mfg=None, expiry=None, supplier=None, qty=0.0, shelf_days=None):
    if not lot:
        return
    r = db.get(c, 'mat_lot', lot=lot, material=material)
    if not expiry and mfg and shelf_days:
        expiry = K.add_days(mfg, int(shelf_days))
    if r:
        upd = {k: v for k, v in (('mfg_date', mfg), ('expiry', expiry), ('supplier', supplier)) if v and not r.get(k)}
        upd['qty'] = K.r4(float(r.get('qty') or 0) + float(qty or 0))
        db.update(c, 'mat_lot', r['id'], upd, raw=True)
    else:
        db.insert(c, 'mat_lot', {'lot': lot, 'material': material, 'mfg_date': mfg, 'expiry': expiry, 'supplier': supplier, 'qty': qty, 'status': 'ok'}, raw=True)


def _cost(c, ln, mid):
    basis = P.p(c, 'wm_cost_basis')
    if basis == 'doc' and ln.get('unit_cost') not in (None, ''):
        return float(ln['unit_cost'])
    if basis == 'std':
        try:
            from ..erp import cost
            v = cost._std(c, mid)
            if v:
                return v
        except Exception:   # noqa: BLE001
            pass
    return K.unit_cost(c, mid)


def _qc_state(c, ent, wh, m):
    mode = P.p(c, 'wm_flow_qc', wh=wh, doc=ent)
    if mode == 'force':
        return 'qc'
    if mode == 'skip':
        return 'good'
    return 'qc' if ent == 'wm_prod_in' and m.get('insp_mode') in ('sample', 'full') else 'good'


def _alloc_out(c, ln, wh, m, h, qty):
    """出库行没指定批次 / 库位：按出库策略分配 → [(库位, 批次, 数量)]。"""
    from . import strategy
    if ln.get('lot') and ln.get('location'):
        return [(ln['location'], ln['lot'], qty)]
    res, short = strategy.allocate(c, m['id'], qty, wh, lot=ln.get('lot'), loc=ln.get('location'), rule=h.get('pick_rule'), state=ln.get('state') or 'good',
                                   doc=h.get('_ent'))
    if short > 1e-9:
        res.append((ln.get('location'), ln.get('lot'), short))      # 不够的按原样过账（允许负库存时通过，否则过账检查会拦）
    return res


# ───────────────────────── 生产入库 ─────────────────────────
@_post('wm_prod_in')
def _post_prod_in(c, h, ls, body, user):
    from . import serial
    wo = db.get(c, 'work_order', h['work_order']) or {}
    qc_lines = 0
    for ln in ls:
        m = K.mat(c, ln['material'])
        wh = ln.get('warehouse') or h['warehouse']
        lot = gen_lot(c, 'wm_prod_in', h, ln, m, wh) or (wo.get('code') and f"{wo['code']}-{ln.get('seq') or ln['id']}")
        state = ln.get('state') if ln.get('state') not in (None, 'good') else _qc_state(c, 'wm_prod_in', wh, m)
        q = float(ln['qty'])
        sns = serial.handle(c, 'wm_prod_in', 'in', ln, m, q, wh, ln.get('location'), lot, h['code'], extra={'wo': wo.get('code'), 'fg_lot': lot})
        S.post(c, 'in', m['id'], q, wh, lot=lot, loc=ln.get('location'), ref=h['code'], who=K.who(user), reason=_tr('生产入库'), state=state, rd='prod',
               doc=('wm_prod_in', h['id']), cost=_cost(c, ln, m['id']))
        upsert_lot(c, m['id'], lot, ln.get('mfg_date') or K.today(), ln.get('expiry'), qty=q, shelf_days=m.get('shelf_days'))
        upd = {'lot': lot, 'state': state, 'qty_accept': ln.get('qty_accept') or q}
        if sns is not None:
            upd['sns'] = '\n'.join(sns)
        if state == 'qc':
            iid = db.insert(c, 'insp_record', {'itype': insp_type('FQC'), 'work_order': wo.get('id'), 'lot': lot,
                                                'qty_sample': int(min(q, 5) or 1), 'qty_ng': 0, 'result': 'pending', 'time': K.now(), 'source': 'manual',
                                                'station': _tr('成品检验'), 'remark': _tr('生产入库 {code} · {m} × {q:g}（待检）', code=h['code'], m=K.mat_label(c, m['id']), q=q)},
                            raw=True)
            upd['insp_record'] = iid
            qc_lines += 1
        db.update(c, 'wm_prod_in_line', ln['id'], upd, raw=True)
    if h.get('doc_type') not in ('byproduct', 'rework'):
        from ..erp import integration
        integration.emit_stocked(c, 'wm_prod_in', h['code'], wo, [{**x, 'warehouse': x.get('warehouse') or h['warehouse'], 'produce_date': x.get('mfg_date')}
                                                                     for x in dlines(c, 'wm_prod_in', h['id'])])
    vals = {'to_qc': qc_lines > 0}
    if qc_lines:
        vals['insp_record'] = dlines(c, 'wm_prod_in', h['id'])[0].get('insp_record')
    db.update(c, 'wm_prod_in', h['id'], vals, raw=True)
    if h.get('wms_request'):
        r = db.get(c, 'wms_request', h['wms_request'])
        if r and r.get('wms_status') not in ('done', 'rejected'):
            db.update(c, 'wms_request', r['id'], {'wms_status': 'done', 'done_at': K.now(), 'wms_ref': h['code'], 'submitted_at': r.get('submitted_at') or K.now()}, raw=True)
    return {'msg': _tr('已入库') + (_tr('，{n} 行入待检（成品检验单已开）', n=qc_lines) if qc_lines else '')}


@_recalc('wm_prod_in')
def _rc_prod_in(c, h, ls):
    q = sum(float(x.get('qty') or 0) for x in ls)
    sc = sum(float(x.get('qty_scrap') or 0) for x in ls)
    rj = sum(float(x.get('qty_reject') or 0) for x in ls)
    tot = q + sc + rj
    return {'qty_scrap': K.r4(sc), 'pass_rate': K.r2(q / tot * 100) if tot else None}


@saved('wm_prod_in')
def _prod_in_saved(c, rid, user, op):
    """从报工 / 入库申请生成的：自动带出一行（工单产品 × 报工合格数 / 申请数量）。"""
    h = db.get(c, 'wm_prod_in', rid)
    if op != 'create' or dlines(c, 'wm_prod_in', rid):
        return
    wo = db.get(c, 'work_order', h['work_order']) if h.get('work_order') else None
    q, lot = None, None
    if h.get('report'):
        rp = db.get(c, 'report', h['report']) or {}
        q = rp.get('qty_good')
        if not wo and rp.get('work_order'):
            wo = db.get(c, 'work_order', rp['work_order'])
            db.update(c, 'wm_prod_in', rid, {'work_order': wo['id']}, raw=True)
    if h.get('wms_request'):
        rq = db.get(c, 'wms_request', h['wms_request']) or {}
        q, lot = rq.get('qty'), rq.get('lot')
        if rq.get('warehouse') and not h.get('warehouse'):
            db.update(c, 'wm_prod_in', rid, {'warehouse': rq['warehouse']}, raw=True)
    if wo and q:
        db.insert(c, 'wm_prod_in_line', {'doc': rid, 'seq': 10, 'material': wo['product'], 'qty': q, 'lot': lot, 'warehouse': h.get('warehouse'), 'state': 'good'})
        recalc(c, 'wm_prod_in', rid)


# ───────────────────────── 其他入库 ─────────────────────────
def _in_lines(c, ent, h, ls, user, rd, reason, reverse=False):
    from . import serial
    n = 0
    for ln in ls:
        m = K.mat(c, ln['material'])
        wh = ln.get('warehouse') or h['warehouse']
        q = float(ln['qty'])
        if reverse:
            S.post(c, 'out', m['id'], q, wh, lot=ln.get('lot'), loc=ln.get('location'), ref=h['code'], who=K.who(user), reason=_tr('红冲：') + reason,
                   state=ln.get('state') or 'good', rd=rd, doc=(ent, h['id']), owner_type=ln.get('owner_type') or h.get('owner_type'), owner=h.get('owner'),
                   bypass=('held', 'nongood'))
            serial.handle(c, ent, 'out', ln, m, q, wh, ln.get('location'), ln.get('lot'), h['code'], cancel=True)
            n += 1
            continue
        lot = gen_lot(c, ent, h, ln, m, wh)
        state = ln.get('state') or 'good'
        if state == 'good' and _qc_state(c, ent, wh, m) == 'qc':
            state = 'qc'
        sns = serial.handle(c, ent, 'in', ln, m, q, wh, ln.get('location'), lot, h['code'])
        S.post(c, 'in', m['id'], q, wh, lot=lot, loc=ln.get('location'), ref=h['code'], who=K.who(user), reason=reason, state=state, rd=ln.get('rd_type') or rd,
               doc=(ent, h['id']), cost=_cost(c, ln, m['id']), owner_type=ln.get('owner_type') or h.get('owner_type'), owner=h.get('owner'))
        upsert_lot(c, m['id'], lot, ln.get('mfg_date'), ln.get('expiry'), qty=q, shelf_days=m.get('shelf_days'))
        upd = {'lot': lot, 'state': state}
        if sns is not None:
            upd['sns'] = '\n'.join(sns)
        db.update(c, ln_of(ent), ln['id'], upd, raw=True)
        n += 1
    return n


@_post('wm_misc_in')
def _post_misc_in(c, h, ls, body, user):
    n = _in_lines(c, 'wm_misc_in', h, ls, user, 'misc_in', _tr('其他入库：{r}', r=h.get('reason') or _tr(BY_NAME['wm_misc_in'].fields[1].enum.get(h['doc_type'], ''))))
    return {'msg': _tr('已入库 {n} 行', n=n)}


def _rev_misc_in(c, nr, orig, ls, user):
    _in_lines(c, 'wm_misc_in', nr, ls, user, 'misc_in', _tr('其他入库'), reverse=True)


REVERSE['wm_misc_in'] = _rev_misc_in


# ───────────────────────── 其他出库 ─────────────────────────
def _out_lines(c, ent, h, ls, user, rd, reason, reverse=False, bypass=(), state_default='good'):
    from . import serial
    n = 0
    for ln in ls:
        m = K.mat(c, ln['material'])
        wh = ln.get('warehouse') or h['warehouse']
        q = float(ln['qty'])
        st = ln.get('state') or state_default
        if reverse:
            S.post(c, 'in', m['id'], q, wh, lot=ln.get('lot'), loc=ln.get('location'), ref=h['code'], who=K.who(user), reason=_tr('红冲：') + reason, state=st,
                   rd=rd, doc=(ent, h['id']), owner_type=h.get('owner_type'))
            serial.handle(c, ent, 'in', ln, m, q, wh, ln.get('location'), ln.get('lot'), h['code'], restore=True)
            n += 1
            continue
        plan = _alloc_out(c, ln, wh, m, {**h, '_ent': ent}, q)
        serial.handle(c, ent, 'out', ln, m, q, wh, ln.get('location'), ln.get('lot'), h['code'], cancel=(ent == 'wm_scrap'))
        first = None
        for loc, lot, x in plan:
            S.post(c, 'out', m['id'], x, wh, lot=lot, loc=loc, ref=h['code'], who=K.who(user), reason=reason, state=st, rd=ln.get('rd_type') or rd,
                   doc=(ent, h['id']), owner_type=h.get('owner_type'), bypass=bypass)
            first = first or (loc, lot)
        upd = {}
        if first and not ln.get('lot') and first[1]:
            upd['lot'] = first[1]
        if first and not ln.get('location') and first[0]:
            upd['location'] = first[0]
        if 'qty_done' in TABLES[ln_of(ent)].c:
            upd['qty_done'] = q
        if upd:
            db.update(c, ln_of(ent), ln['id'], upd, raw=True)
        n += 1
    return n


@_post('wm_misc_out')
def _post_misc_out(c, h, ls, body, user):
    from . import tasks
    picks = tasks.picks_of(c, 'wm_misc_out', h['id'])
    if picks:                                  # 走了波次拣货：按实拣的库位 / 批次出库
        return tasks.post_by_picks(c, 'wm_misc_out', h, user)
    n = _out_lines(c, 'wm_misc_out', h, ls, user, 'misc_out', _tr('其他出库：{p}', p=h.get('purpose') or _tr(BY_NAME['wm_misc_out'].fields[1].enum.get(h['doc_type'], ''))))
    _eam_back(c, h, ls, user)
    return {'msg': _tr('已出库 {n} 行', n=n)}


def _eam_back(c, h, ls, user):
    """设备备件领用：回写维修工单的“更换备件”。"""
    if h.get('repair_order') and h.get('eam_back') is not False:
        ro = db.get(c, 'repair_order', h['repair_order'])
        if ro:
            txt = '; '.join(f"{K.mat(c, ln['material']).get('code')}×{float(ln['qty']):g}" for ln in ls)
            db.update(c, 'repair_order', ro['id'], {'parts_used': (((ro.get('parts_used') or '') + '; ') if ro.get('parts_used') else '') + f"{h['code']}: {txt}"[:190]},
                      raw=True)


def _rev_by_txns(c, ent, nr, orig, user, rd, reason):
    """按原单实际过账的流水逐条反向（一行分到多个批次 / 库位、走过波次拣货的都能原样冲回）。返回冲回的流水条数。"""
    t = TABLES['stock_txn']
    n = 0
    for x in db.rows(c, 'stock_txn', t.c.wm_doc == ent, t.c.wm_doc_id == orig['id'], t.c.ttype.in_(('in', 'out')), order=t.c.id):
        S.post(c, 'in' if x['ttype'] == 'out' else 'out', x['material'], float(x['qty']), x['warehouse'], lot=x.get('lot'), loc=x.get('location'), ref=nr['code'],
               who=K.who(user), reason=_tr('红冲：') + reason, state=x.get('wm_state') or 'good', rd=rd, doc=(ent, nr['id']), bypass=('nongood',), no_putaway=True)
        n += 1
    return n


def _rev_misc_out(c, nr, orig, ls, user):
    from . import serial
    if not _rev_by_txns(c, 'wm_misc_out', nr, orig, user, 'misc_out', _tr('其他出库')):
        _out_lines(c, 'wm_misc_out', nr, ls, user, 'misc_out', _tr('其他出库'), reverse=True)
        return
    for ln in ls:
        m = K.mat(c, ln['material'])
        serial.handle(c, 'wm_misc_out', 'in', ln, m, float(ln['qty']), ln.get('warehouse') or nr['warehouse'], ln.get('location'), ln.get('lot'), nr['code'], restore=True)


REVERSE['wm_misc_out'] = _rev_misc_out


@_recalc('wm_misc_out')
def _rc_misc_out(c, h, ls):
    return {'net_kg': K.r4(sum(float(x.get('net_kg') or 0) for x in ls)) or None, 'gross_kg': K.r4(sum(float(x.get('gross_kg') or 0) for x in ls)) or None}


# ───────────────────────── 报废单（金额定档逐级审批） ─────────────────────────
def _scrap_chain(c, amount):
    chain = []
    for part in P.p(c, 'wm_scrap_levels').split(';'):
        if ':' not in part:
            continue
        lim, role = part.split(':', 1)
        chain.append(role.strip())
        if lim.strip() == '*' or amount <= K.num(lim.strip(), 0):
            break
    return chain or ['warehouse']


def _scrap_level(c, h):
    chain = _scrap_chain(c, float(h.get('amount') or 0))
    from ..schema import ROLES
    from .. import perms
    names = {**ROLES, **{k: v['name'] for k, v in perms.roles().items()}} if hasattr(perms, 'roles') else ROLES
    return {'appr_level': len(chain), 'appr_chain': ' → '.join(_tr(names.get(r, r)) for r in chain), 'appr_done': 0}


def _scrap_approve(c, r, body, user):
    h = db.get(c, 'wm_scrap', r['id'])
    chain = _scrap_chain(c, float(h.get('amount') or 0))
    step = int(h.get('appr_done') or 0)
    role = chain[min(step, len(chain) - 1)]
    K.need(K.has_role(user, role) or K.has_role(user, 'manager'), _tr('这一级（第 {n} 级）要 {r} 审批', n=step + 1, r=role), 403)
    step += 1
    if step >= len(chain):
        db.update(c, 'wm_scrap', r['id'], {'appr_done': step}, raw=True)
        _approve_now(c, {**h, '_ent': 'wm_scrap'}, user)
        return {'msg': _tr('已审核（{n} 级审批完成）', n=step)}
    db.update(c, 'wm_scrap', r['id'], {'appr_done': step, 'approver': K.who(user)}, raw=True)
    K.notify(c, _tr('报废单 {code} 待第 {n} 级审批', code=h['code'], n=step + 1), '', role=chain[step], link='/e/wm_scrap')
    return {'msg': _tr('第 {n} 级已批，转第 {m} 级（{r}）', n=step, m=step + 1, r=chain[step])}


@_post('wm_scrap')
def _post_scrap(c, h, ls, body, user):
    n = _out_lines(c, 'wm_scrap', h, ls, user, 'scrap', _tr('报废：{r}', r=h.get('reason') or ''), bypass=('held', 'expired', 'nongood'), state_default='ng')
    if h.get('ncr'):
        ncr = db.get(c, 'ncr', h['ncr'])
        if ncr and ncr.get('disposition') in (None, 'pending'):
            db.update(c, 'ncr', ncr['id'], {'disposition': 'scrap'}, raw=True)
    return {'msg': _tr('已报废出库 {n} 行', n=n)}


@_recalc('wm_scrap')
def _rc_scrap(c, h, ls):
    w = 0.0
    lt = TABLES['wm_scrap_line']
    for ln in ls:
        uk = ln.get('unit_kg') or K.mat(c, ln['material']).get('weight_kg') or 0
        x = K.r4(float(uk or 0) * float(ln.get('qty') or 0))
        w += x
        if x != (ln.get('weight') or 0):
            c.execute(lt.update().where(lt.c.id == ln['id']).values(weight=x))
    out = {'weight_total': K.r4(w)}
    if h.get('status') == 'draft':
        out.update(_scrap_level(c, {**h, 'amount': sum(float(x.get('amount') or 0) for x in ls)}))
    return out


# ───────────────────────── 直接调拨 ─────────────────────────
def _two_step(c, h):
    return h.get('doc_type') in ('two', 'org') or (h.get('doc_type') != 'one' and P.p(c, 'wm_tf_mode', wh=h.get('from_wh')) == 'two')


@action('wm_transfer', 'out')
def _tf_out(c, h, body, user):
    from . import guards, serial
    check_state('wm_transfer', 'out', h)
    guards.period_check(c, h.get('doc_date'), _tr('调拨'))
    K.need(h['from_wh'] != h['to_wh'] or any(ln.get('to_loc') for ln in dlines(c, 'wm_transfer', h['id'])), _tr('调出和调入是同一个仓库：同仓换库位请用移库单'))
    ls = dlines(c, 'wm_transfer', h['id'])
    two = _two_step(c, h)
    tw = K.transit_wh(c) if two else None
    lt = TABLES['wm_transfer_line']
    for ln in ls:
        m = K.mat(c, ln['material'])
        q = float(ln['qty'])
        st = ln.get('state') or 'good'
        serial.handle(c, 'wm_transfer', 'move', ln, m, q, h['from_wh'], ln.get('from_loc'), ln.get('lot'), h['code'], to_wh=(tw or h['to_wh']), to_loc=ln.get('to_loc'))
        if two:
            S.post(c, 'transfer', m['id'], q, h['from_wh'], to_wh=tw, lot=ln.get('lot'), loc=ln.get('from_loc'), ref=h['code'], who=K.who(user),
                   reason=_tr('调拨调出 → 在途'), state=st, to_state='transit', rd='transfer', doc=('wm_transfer', h['id']), no_putaway=True)
            db.insert(c, 'wm_transit', {'ttype': 'transfer', 'transfer': h['id'], 'transfer_line': ln['id'], 'src_code': h['code'], 'logistics': 'transit',
                                        'progress': 'transit', 'from_wh': h['from_wh'], 'to_wh': h['to_wh'], 'material': m['id'], 'lot': ln.get('lot'), 'state': st,
                                        'qty_out': q, 'qty_in': 0, 'qty_transit': q, 'qty_loss': 0, 'out_date': K.today(), 'eta': h.get('eta') or K.add_days(K.today(), P.pi(c, 'wm_tf_std_days', wh=h['from_wh'])),
                                        'std_days': P.pi(c, 'wm_tf_std_days', wh=h['from_wh']), 'carrier': h.get('carrier'), 'resp': h.get('resp') or 'carrier',
                                        'owner_type': h.get('owner_type') or 'own', 'unit_cost': ln.get('unit_cost'), 'amount': ln.get('amount')})
            c.execute(lt.update().where(lt.c.id == ln['id']).values(qty_out=q, qty_transit=q))
        else:
            S.post(c, 'transfer', m['id'], q, h['from_wh'], to_wh=h['to_wh'], lot=ln.get('lot'), loc=ln.get('from_loc'), to_loc=ln.get('to_loc'), ref=h['code'],
                   who=K.who(user), reason=_tr('直接调拨'), state=st, rd='transfer', doc=('wm_transfer', h['id']))
            c.execute(lt.update().where(lt.c.id == ln['id']).values(qty_out=q, qty_in=q, qty_transit=0))
    vals = {'out_date': K.today(), 'posted_by': K.who(user), 'posted_at': K.now()}
    if two:
        vals.update({'transit': 'transit', 'exec_status': 'partial'})
    else:
        vals.update({'transit': 'done', 'exec_status': 'done', 'in_date': K.today()})
    db.update(c, 'wm_transfer', h['id'], vals, raw=True)
    recalc(c, 'wm_transfer', h['id'])
    return {'msg': _tr('已调出，货在途（{n} 行）', n=len(ls)) if two else _tr('已调拨（一步完成）')}


@action('wm_transfer', 'in')
def _tf_in(c, h, body, user):
    from . import serial
    check_state('wm_transfer', 'in', h)
    tw = K.transit_wh(c)
    lt = TABLES['wm_transfer_line']
    want = {int(k): float(v) for k, v in (body.get('lines') or {}).items()} if isinstance(body.get('lines'), dict) else {}
    n = 0
    for ln in dlines(c, 'wm_transfer', h['id']):
        left = float(ln.get('qty_transit') or 0)
        if left <= 1e-9:
            continue
        q = min(left, want.get(ln['id'], left))
        if q <= 1e-9:
            continue
        m = K.mat(c, ln['material'])
        st = ln.get('state') or 'good'
        S.post(c, 'transfer', m['id'], q, tw, to_wh=h['to_wh'], lot=ln.get('lot'), to_loc=ln.get('to_loc'), ref=h['code'], who=K.who(user), reason=_tr('调拨调入'),
               state='transit', to_state=st, rd='transfer', doc=('wm_transfer', h['id']), bypass=('nongood',))
        serial.handle(c, 'wm_transfer', 'move', ln, m, q, tw, None, ln.get('lot'), h['code'], to_wh=h['to_wh'], to_loc=ln.get('to_loc'))
        c.execute(lt.update().where(lt.c.id == ln['id']).values(qty_in=K.r4(float(ln.get('qty_in') or 0) + q), qty_transit=K.r4(left - q)))
        tr = db.get(c, 'wm_transit', transfer_line=ln['id'])
        if tr:
            qi, qt = K.r4(float(tr['qty_in'] or 0) + q), K.r4(float(tr['qty_transit'] or 0) - q)
            db.update(c, 'wm_transit', tr['id'], {'qty_in': qi, 'qty_transit': max(0.0, qt), 'logistics': 'arrived',
                                                  'progress': 'done' if qt <= 1e-9 and not tr['qty_loss'] else 'diff' if qt <= 1e-9 else 'partial'}, raw=True)
        n += 1
    K.need(n, _tr('没有在途的数量可以调入'))
    _tf_progress(c, h['id'])
    return {'msg': _tr('已调入 {n} 行', n=n)}


@action('wm_transfer', 'loss')
def _tf_loss(c, h, body, user):
    check_state('wm_transfer', 'loss', h)
    tw = K.transit_wh(c)
    ls = [x for x in dlines(c, 'wm_transfer', h['id']) if float(x.get('qty_transit') or 0) > 1e-9]
    K.need(ls, _tr('没有在途的数量'))
    seq = body.get('line')
    ln = next((x for x in ls if seq and str(x.get('seq')) == str(int(K.num(seq)))), ls[0])
    q = K.num(body.get('qty'))
    K.need(0 < q <= float(ln['qty_transit']) + 1e-9, _tr('损耗数量要在 0 和在途数量 {t:g} 之间', t=float(ln['qty_transit'])))
    S.post(c, 'out', ln['material'], q, tw, lot=ln.get('lot'), ref=h['code'], who=K.who(user), reason=_tr('在途损耗：{r}', r=body.get('reason') or ''), state='transit',
           rd='transfer_loss', doc=('wm_transfer', h['id']), bypass=('nongood', 'neg'))
    lt = TABLES['wm_transfer_line']
    c.execute(lt.update().where(lt.c.id == ln['id']).values(qty_loss=K.r4(float(ln.get('qty_loss') or 0) + q), qty_transit=K.r4(float(ln['qty_transit']) - q)))
    tr = db.get(c, 'wm_transit', transfer_line=ln['id'])
    if tr:
        qt = K.r4(float(tr['qty_transit'] or 0) - q)
        db.update(c, 'wm_transit', tr['id'], {'qty_loss': K.r4(float(tr['qty_loss'] or 0) + q), 'qty_transit': max(0.0, qt),
                                              'progress': 'diff' if qt <= 1e-9 else tr['progress'], 'remark': body.get('reason') or tr.get('remark')}, raw=True)
    _tf_progress(c, h['id'])
    return {'msg': _tr('已登记在途损耗 {q:g}', q=q)}


def _tf_progress(c, tid):
    ls = dlines(c, 'wm_transfer', tid)
    qt = sum(float(x.get('qty_transit') or 0) for x in ls)
    qi = sum(float(x.get('qty_in') or 0) for x in ls)
    ql = sum(float(x.get('qty_loss') or 0) for x in ls)
    if qt > 1e-9:
        st = 'partial' if qi > 1e-9 else 'transit'
        ex = 'partial'
    else:
        st = 'diff' if ql > 1e-9 else 'done'
        ex = 'done'
    vals = {'transit': st, 'exec_status': ex}
    if qt <= 1e-9:
        vals['in_date'] = K.today()
    db.update(c, 'wm_transfer', tid, vals, raw=True)
    recalc(c, 'wm_transfer', tid)


@_recalc('wm_transfer')
def _rc_tf(c, h, ls):
    od = h.get('out_date')
    days = ((h.get('in_date') or K.today()) - od).days if od else 0
    return {'qty_out': K.r4(sum(float(x.get('qty_out') or 0) for x in ls)), 'qty_in': K.r4(sum(float(x.get('qty_in') or 0) for x in ls)),
            'qty_transit': K.r4(sum(float(x.get('qty_transit') or 0) for x in ls)), 'qty_loss': K.r4(sum(float(x.get('qty_loss') or 0) for x in ls)), 'transit_days': days}


def _rev_tf(c, nr, orig, ls, user):
    """红冲调拨（只对已全部调入的）：从调入仓调回调出仓。"""
    K.need(orig.get('transit') in ('done', 'diff'), _tr('还有在途的调拨不能红冲'), 409)
    for ln in ls:
        q = float(ln['qty'])
        S.post(c, 'transfer', ln['material'], q, orig['to_wh'], to_wh=orig['from_wh'], lot=ln.get('lot'), loc=ln.get('to_loc'), to_loc=ln.get('from_loc'),
               ref=nr['code'], who=K.who(user), reason=_tr('红冲：直接调拨'), state=ln.get('state') or 'good', rd='transfer', doc=('wm_transfer', nr['id']))
    db.update(c, 'wm_transfer', nr['id'], {'transit': 'done', 'out_date': K.today(), 'in_date': K.today()}, raw=True)


REVERSE['wm_transfer'] = _rev_tf


@action('wm_transfer', 'close')
def _tf_close(c, h, body, user):
    db.update(c, 'wm_transfer', h['id'], {'close_status': 'closed', **({'transit': 'done'} if h.get('transit') == 'diff' else {})}, raw=True)
    return {'msg': _tr('已关闭')}


# ───────────────────────── 调拨申请 ─────────────────────────
@_recalc('wm_transfer_req')
def _rc_req(c, h, ls):
    lt = TABLES['wm_transfer_req_line']
    appr = pushed = 0.0
    for ln in ls:
        ap = ln.get('qty_approved') if ln.get('qty_approved') not in (None, '') else ln.get('qty')
        left = max(0.0, float(ap or 0) - float(ln.get('qty_pushed') or 0))
        upd = {}
        if ln.get('qty_approved') in (None, ''):
            upd['qty_approved'] = ap
        if K.r4(left) != (ln.get('qty_left') or 0):
            upd['qty_left'] = K.r4(left)
        if upd:
            c.execute(lt.update().where(lt.c.id == ln['id']).values(**upd))
        appr += float(ap or 0)
        pushed += float(ln.get('qty_pushed') or 0)
    codes = ''
    try:
        dl = TABLES['doc_link']
        codes = ','.join(sorted({r[0] for r in c.execute(sa.select(dl.c.tgt_code).where((dl.c.src_entity == 'wm_transfer_req_line') & (dl.c.src_id == h['id']))).all() if r[0]}))
    except Exception:   # noqa: BLE001
        pass
    return {'qty_approved': K.r4(appr), 'pushed': pushed > 1e-9, 'transfer_codes': codes[:190] or None,
            'exec_status': 'done' if appr and pushed >= appr - 1e-9 else 'partial' if pushed > 1e-9 else 'todo'}


@saved('wm_transfer')
def _tf_from_req(c, rid, user, op):
    """从调拨申请下推的调拨单：表头记申请单；申请重算已下推。"""
    h = db.get(c, 'wm_transfer', rid)
    if h.get('req'):
        recalc(c, 'wm_transfer_req', h['req'])


@saved('wm_transfer_line')
def _tfl_saved(c, rid, user, op):
    ln = db.get(c, 'wm_transfer_line', rid)
    if ln and ln.get('req_line'):
        rl = db.get(c, 'wm_transfer_req_line', ln['req_line'])
        if rl:
            h = db.get(c, 'wm_transfer', ln['doc'])
            if h and not h.get('req'):
                db.update(c, 'wm_transfer', h['id'], {'req': rl['doc']}, raw=True)
            recalc(c, 'wm_transfer_req', rl['doc'])


# ───────────────────────── 移库 ─────────────────────────
@_post('wm_move')
def _post_move(c, h, ls, body, user):
    from . import serial
    n = 0
    for ln in ls:
        K.need(ln.get('from_loc') and ln.get('to_loc'), _tr('第 {n} 行要填移出库位和移入库位', n=ln.get('seq')))
        K.need(ln['from_loc'] != ln['to_loc'], _tr('第 {n} 行移出和移入是同一个库位', n=ln.get('seq')))
        for f in ('from_loc', 'to_loc'):
            l = db.get(c, 'location', ln[f]) or {}
            K.need(not l.get('warehouse') or l['warehouse'] == h['warehouse'], _tr('第 {n} 行库位 {l} 不在移库仓库（跨仓请用调拨单）', n=ln.get('seq'), l=l.get('code')))
        q = float(ln['qty'])
        S.post(c, 'transfer', ln['material'], q, h['warehouse'], lot=ln.get('lot'), loc=ln['from_loc'], to_loc=ln['to_loc'], ref=h['code'], who=K.who(user),
               reason=_tr('移库：{r}', r=h.get('reason') or ''), state=ln.get('state') or 'good', rd='move', doc=('wm_move', h['id']))
        serial.handle(c, 'wm_move', 'move', ln, K.mat(c, ln['material']), q, h['warehouse'], ln['from_loc'], ln.get('lot'), h['code'], to_wh=h['warehouse'],
                      to_loc=ln['to_loc'])
        n += 1
    db.update(c, 'wm_move', h['id'], {'txn_n': n}, raw=True)
    return {'msg': _tr('已移库 {n} 行', n=n)}


@_recalc('wm_move')
def _rc_move(c, h, ls):
    lt = TABLES['wm_move_line']
    cross = False
    for ln in ls:
        fa, ta = K.loc_area(c, ln.get('from_loc')), K.loc_area(c, ln.get('to_loc'))
        x = bool(fa and ta and fa != ta)
        cross = cross or x
        upd = {k: v for k, v in (('from_area', fa), ('to_area', ta), ('cross_area', x)) if ln.get(k) != v and v is not None}
        if upd:
            c.execute(lt.update().where(lt.c.id == ln['id']).values(**upd))
    return {'cross_area': cross}


@saved('wm_move')
def _move_defaults(c, rid, user, op):
    """表头填了移出 / 移入库位：明细没填的按表头带。"""
    h = db.get(c, 'wm_move', rid)
    lt = TABLES['wm_move_line']
    for ln in dlines(c, 'wm_move', rid):
        upd = {}
        if not ln.get('from_loc') and h.get('from_loc'):
            upd['from_loc'] = h['from_loc']
        if not ln.get('to_loc') and h.get('to_loc'):
            upd['to_loc'] = h['to_loc']
        if upd:
            c.execute(lt.update().where(lt.c.id == ln['id']).values(**upd))


# ───────────────────────── 库存调整 ─────────────────────────
@_recalc('wm_adjust')
def _rc_adjust(c, h, ls):
    lt = TABLES['wm_adjust_line']
    net = amt = 0.0
    up = down = False
    for ln in ls:
        wh = ln.get('warehouse') or h['warehouse']
        rows = S.stock_rows(c, ln['material'], wh, ln.get('lot'), ln.get('location')) if ln.get('location') else S.stock_rows(c, ln['material'], wh, ln.get('lot'))
        book = sum(float(r['qty'] or 0) for r in rows)
        if h.get('doc_type') == 'state':
            book = S.good_at(c, ln['material'], wh, ln.get('location') if ln.get('location') else ..., ln.get('lot')) if (ln.get('state') or 'good') == 'good' else \
                S.states_at(c, ln['material'], wh, ln.get('location') if ln.get('location') else ..., ln.get('lot')).get(ln.get('state'), 0.0)
        after = float(ln.get('qty_after') or 0)
        d = after - book if h.get('doc_type') == 'qty' else after
        uc = float(ln.get('unit_cost') or K.unit_cost(c, ln['material']))
        upd = {'qty_before': K.r4(book) if h.get('exec_status') != 'done' else ln.get('qty_before'), 'qty': K.r4(d) if h.get('exec_status') != 'done' else ln.get('qty'),
               'amount': K.r2((d if h.get('doc_type') == 'qty' else 0) * uc)}
        if ln.get('unit_cost') in (None, ''):
            upd['unit_cost'] = K.r4(uc)
        c.execute(lt.update().where(lt.c.id == ln['id']).values(**upd))
        if h.get('doc_type') == 'qty':
            net += upd['qty'] or 0
            amt += upd['amount']
            up, down = up or (upd['qty'] or 0) > 0, down or (upd['qty'] or 0) < 0
    return {'qty_net': K.r4(net), 'amount_net': K.r2(amt), 'direction': 'mixed' if up and down else 'up' if up else 'down' if down else 'none',
            'need_appr': need_appr(c, 'wm_adjust'), 'qty_total': K.r4(sum(abs(float(x.get('qty') or 0)) for x in dlines(c, 'wm_adjust', h['id'])))}


@_post('wm_adjust')
def _post_adjust(c, h, ls, body, user):
    if h.get('count_adj'):
        ca = db.get(c, 'wm_count_adj', h['count_adj']) or {}
        K.need(not ca.get('stock_updated'), _tr('盘盈盘亏单 {c} 已调账过账，这张调整单不能再过账（请作废）', c=ca.get('code')), 409)
    recalc(c, 'wm_adjust', h['id'])
    ls = dlines(c, 'wm_adjust', h['id'])
    n = 0
    for ln in ls:
        wh = ln.get('warehouse') or h['warehouse']
        st = ln.get('state') or 'good'
        if h['doc_type'] == 'qty':
            d = float(ln.get('qty') or 0)
            if abs(d) < 1e-9:
                continue
            S.post(c, 'adjust', ln['material'], d, wh, lot=ln.get('lot'), loc=ln.get('location'), ref=h['code'], who=K.who(user), reason=_tr('库存调整：{r}', r=h['reason']),
                   state=st, rd='adjust', doc=('wm_adjust', h['id']), cost=ln.get('unit_cost'), bypass=('lock',) if h.get('count_adj') else ())
        elif h['doc_type'] == 'lot':
            K.need(ln.get('new_lot') and ln['new_lot'] != ln.get('lot'), _tr('第 {n} 行要填调整后批次', n=ln.get('seq')))
            q = float(ln.get('qty_after') or 0)
            S.post(c, 'out', ln['material'], q, wh, lot=ln.get('lot'), loc=ln.get('location'), ref=h['code'], who=K.who(user), reason=_tr('批次调整：{a} → {b}', a=ln.get('lot') or '-', b=ln['new_lot']),
                   state=st, rd='adjust', doc=('wm_adjust', h['id']), bypass=('held', 'nongood'))
            S.post(c, 'in', ln['material'], q, wh, lot=ln['new_lot'], loc=ln.get('location'), ref=h['code'], who=K.who(user), reason=_tr('批次调整：{a} → {b}', a=ln.get('lot') or '-', b=ln['new_lot']),
                   state=st, rd='adjust', doc=('wm_adjust', h['id']), no_putaway=True)
            old = S._lot_info(c, ln['material'], ln.get('lot'))
            upsert_lot(c, ln['material'], ln['new_lot'], old.get('mfg_date'), old.get('expiry'), old.get('supplier'), q)
        else:
            K.need(ln.get('new_state') and ln['new_state'] != st, _tr('第 {n} 行要填调整后状态', n=ln.get('seq')))
            S.change_state(c, ln['material'], wh, ln.get('location'), ln.get('lot'), st, ln['new_state'], float(ln.get('qty_after') or 0), h['code'], K.who(user))
        n += 1
    db.update(c, 'wm_adjust', h['id'], {'txn_n': n * (2 if h['doc_type'] == 'lot' else 1)}, raw=True)
    if h.get('count_adj'):          # 盘盈盘亏单下推来的：调整单过账 = 盘盈盘亏单调账完成（库存台账已更新），盘点单随之转已过账
        ca = db.get(c, 'wm_count_adj', h['count_adj'])
        if ca and not ca.get('stock_updated'):
            db.update(c, 'wm_count_adj', ca['id'], {'stock_updated': True, 'exec_status': 'done', 'posted_by': K.who(user), 'posted_at': K.now()}, raw=True)
            if ca.get('count'):
                from . import count
                count.after_adj_posted(c, ca['count'])
    return {'msg': _tr('已过账 {n} 行', n=n)}


# ───────────────────────── 状态转换 ─────────────────────────
PATHS = {'good': ['qc', 'ng', 'frozen'], 'qc': ['good', 'ng', 'frozen'], 'ng': ['good', 'qc', 'frozen'], 'frozen': ['good', 'qc', 'ng']}


@_recalc('wm_status_conv')
def _rc_conv(c, h, ls):
    from ..schema_wm import STATE
    lt = TABLES['wm_status_conv_line']
    impact = set()
    for ln in ls:
        fs, ts = ln.get('from_state') or h.get('from_state') or 'qc', ln.get('to_state') or h.get('to_state') or 'good'
        im = 'up' if ts == 'good' and fs != 'good' else 'down' if fs == 'good' and ts != 'good' else 'none'
        impact.add(im)
        upd = {k: v for k, v in (('from_state', fs), ('to_state', ts), ('avail_impact', im)) if ln.get(k) != v}
        if upd:
            c.execute(lt.update().where(lt.c.id == ln['id']).values(**upd))
    fs = h.get('from_state') or 'qc'
    return {'avail_impact': (impact - {'none'} or {'none'}).pop() if len(impact - {'none'}) <= 1 else 'none',
            'paths': ' / '.join(_tr(STATE[fs]) + ' → ' + _tr(STATE[t]) for t in PATHS.get(fs, []))}


def _check_conv(c, h, ls, user):
    """启用质量模块时，手工把待检转良品只限质检角色，并必填例外原因。"""
    if h.get('source') != 'manual' or not P.on(c, 'wm_qc_role'):
        return
    if any((ln.get('from_state') or h.get('from_state')) == 'qc' and (ln.get('to_state') or h.get('to_state')) == 'good' for ln in ls):
        K.need(K.has_role(user, 'qc', 'manager'), _tr('手工把待检转良品只限质检员（应由检验判定自动生成）'), 403)
        K.need(h.get('exc_reason'), _tr('手工待检转良品要填例外原因'))


CHECK['wm_status_conv'] = _check_conv


@_post('wm_status_conv')
def _post_conv(c, h, ls, body, user):
    n = 0
    for ln in ls:
        wh = ln.get('warehouse') or h['warehouse']
        fs, ts = ln.get('from_state') or h.get('from_state'), ln.get('to_state') or h.get('to_state')
        S.change_state(c, ln['material'], wh, ln.get('location'), ln.get('lot'), fs, ts, float(ln['qty']), h['code'], K.who(user))
        n += 1
    vals = {}
    if any((ln.get('to_state') or h.get('to_state')) == 'good' for ln in ls):
        vals = {'releaser': K.who(user), 'released_at': K.now()}
    if vals:
        db.update(c, 'wm_status_conv', h['id'], vals, raw=True)
    return {'msg': _tr('已转换 {n} 行', n=n)}


# ───────────────────────── 组装拆卸 ─────────────────────────
@action('wm_assembly', 'from_bom')
def _asm_from_bom(c, h, body, user):
    K.need(h.get('status') == 'draft', _tr('只有草稿能带出子件'), 409)
    bt = TABLES['bom']
    comps = [dict(r) for r in c.execute(sa.select(bt).where(bt.c.product == h['product'])).mappings()]
    src = 'bom'
    if not comps and 'mbom' in TABLES:
        mb = db.rows(c, 'mbom', TABLES['mbom'].c.product == h['product'], limit=1)
        if mb:
            from ..mdm.material import line_usage
            comps = [{'component': x['component'], 'qty': line_usage(x, mb[0].get('base_qty'))} for x in K.lines(c, 'mbom_line', 'mbom', mb[0]['id'])]
            src = 'mbom'
            db.update(c, 'wm_assembly', h['id'], {'bom_code': mb[0].get('code'), 'bom_ver': mb[0].get('version')}, raw=True)
    K.need(comps, _tr('{m} 没有 BOM', m=K.mat_label(c, h['product'])))
    lt = TABLES['wm_assembly_line']
    c.execute(lt.delete().where(lt.c.doc == h['id']))
    pq = float(h.get('product_qty') or 1)
    for i, b in enumerate(comps):
        uq = float(b.get('qty') or 1)
        db.insert(c, 'wm_assembly_line', {'doc': h['id'], 'seq': (i + 1) * 10, 'material': b['component'], 'unit_qty': uq, 'qty_plan': K.r4(uq * pq),
                                          'qty': K.r4(uq * pq), 'warehouse': h['warehouse'], 'state': 'good'}, raw=True)
    db.update(c, 'wm_assembly', h['id'], {'bom_src': src}, raw=True)
    recalc(c, 'wm_assembly', h['id'])
    return {'msg': _tr('已带出 {n} 个子件', n=len(comps))}


@_recalc('wm_assembly')
def _rc_asm(c, h, ls):
    lt = TABLES['wm_assembly_line']
    pq = float(h.get('product_qty') or 0)
    plan = act = cost_ = std_amt = 0.0
    for ln in ls:
        qp = K.r4(float(ln.get('unit_qty') or 0) * pq)
        uc = float(ln.get('unit_cost') or K.unit_cost(c, ln['material']))
        q = float(ln.get('qty') or 0)
        loss = K.r4(q - qp) if h.get('direction') == 'assemble' else K.r4(qp - q)
        upd = {'qty_plan': qp, 'unit_cost': K.r4(uc), 'amount': K.r2(q * uc), 'std_amount': K.r2(qp * uc), 'qty_loss': loss,
               'loss_pct': K.r2(loss / qp * 100) if qp else 0}
        c.execute(lt.update().where(lt.c.id == ln['id']).values(**upd))
        plan, act, cost_, std_amt = plan + qp, act + q, cost_ + upd['amount'], std_amt + upd['std_amount']
    std = 0.0
    try:
        from ..erp import cost as ec
        std = float(ec._std(c, h['product']) or 0)
    except Exception:   # noqa: BLE001
        std = float(K.mat(c, h['product']).get('price') or 0)
    fee, scrap = float(h.get('fee') or 0), float(h.get('scrap_loss') or 0)
    if h.get('direction') == 'assemble':
        in_amt = cost_ + fee - scrap
        uc = in_amt / pq if pq else 0
        out_amt = cost_
    else:
        out_amt = K.unit_cost(c, h['product']) * pq
        in_amt = out_amt + fee - scrap
        uc = K.unit_cost(c, h['product'])
    loss_pct = abs(act - plan) / plan * 100 if plan else 0
    return {'std_cost': K.r4(std), 'product_cost': K.r4(uc), 'product_amount': K.r2(uc * pq), 'cost_diff': K.r2((uc - std) * pq) if std else None,
            'cost_diff_pct': K.r2((uc - std) / std * 100) if std else None, 'act_loss_pct': K.r2(loss_pct),
            'loss_over': loss_pct > float(h.get('std_loss_pct') or 0) + 1e-9, 'loss_amount': K.r2(abs(cost_ - std_amt)), 'out_amount': K.r2(out_amt),
            'in_amount': K.r2(in_amt), 'balance_diff': K.r2(in_amt - out_amt - fee + scrap), 'qty_total': K.r4(act)}


@_post('wm_assembly')
def _post_asm(c, h, ls, body, user):
    from . import serial
    recalc(c, 'wm_assembly', h['id'])
    h = db.get(c, 'wm_assembly', h['id'])
    ls = dlines(c, 'wm_assembly', h['id'])
    wh = h['warehouse']
    pq = float(h['product_qty'])
    pm = K.mat(c, h['product'])
    n = 0
    if h['direction'] == 'assemble':
        for ln in ls:
            plan = _alloc_out(c, ln, ln.get('warehouse') or wh, K.mat(c, ln['material']), {**h, '_ent': 'wm_assembly'}, float(ln['qty']))
            for loc, lot, x in plan:
                S.post(c, 'out', ln['material'], x, ln.get('warehouse') or wh, lot=lot, loc=loc, ref=h['code'], who=K.who(user), reason=_tr('组装领用子件'),
                       rd='assembly_out', doc=('wm_assembly', h['id']))
                n += 1
        lot = h.get('product_lot') or f"{h['code']}-1"
        S.post(c, 'in', pm['id'], pq, wh, lot=lot, loc=h.get('product_loc'), ref=h['code'], who=K.who(user), reason=_tr('组装成品入库'), rd='assembly_in',
               doc=('wm_assembly', h['id']), cost=h.get('product_cost'))
        upsert_lot(c, pm['id'], lot, K.today(), None, qty=pq, shelf_days=pm.get('shelf_days'))
        db.update(c, 'wm_assembly', h['id'], {'product_lot': lot}, raw=True)
    else:
        S.post(c, 'out', pm['id'], pq, wh, lot=h.get('product_lot'), loc=h.get('product_loc'), ref=h['code'], who=K.who(user), reason=_tr('拆卸成品出库'), rd='assembly_out',
               doc=('wm_assembly', h['id']))
        tot_std = sum(float(x.get('std_amount') or 0) for x in ls) or 1
        for ln in ls:
            share = float(h.get('in_amount') or 0) * float(ln.get('std_amount') or 0) / tot_std
            q = float(ln['qty'])
            S.post(c, 'in', ln['material'], q, ln.get('warehouse') or wh, lot=ln.get('lot') or f"{h['code']}-{ln.get('seq')}", loc=ln.get('location'), ref=h['code'],
                   who=K.who(user), reason=_tr('拆卸子件入库'), rd='assembly_in', doc=('wm_assembly', h['id']), cost=share / q if q else None)
            n += 1
    for ln in ls:
        if ln.get('sns'):
            serial.handle(c, 'wm_assembly', 'out' if h['direction'] == 'assemble' else 'in', ln, K.mat(c, ln['material']), float(ln['qty']), wh, ln.get('location'),
                          ln.get('lot'), h['code'])
    db.update(c, 'wm_assembly', h['id'], {'txn_n': n + 1}, raw=True)
    return {'msg': _tr('已完成{d}', d=_tr('组装') if h['direction'] == 'assemble' else _tr('拆卸'))}


# ───────────────────────── 属性变更 ─────────────────────────
@_recalc('wm_attr_change')
def _rc_attr(c, h, ls):
    lt = TABLES['wm_attr_change_line']
    olds, news = set(), set()
    for ln in ls:
        upd = {}
        if not ln.get('old_lot') and h.get('old_lot'):
            upd['old_lot'] = h['old_lot']
        if not ln.get('new_lot') and h.get('new_lot'):
            upd['new_lot'] = h['new_lot']
        if not ln.get('new_owner_type') and h.get('new_owner_type'):
            upd['new_owner_type'] = h['new_owner_type']
            upd['new_owner'] = h.get('new_owner')
        x = {**ln, **upd}
        upd['lot_changed'] = bool(x.get('new_lot') and x.get('new_lot') != x.get('old_lot'))
        c.execute(lt.update().where(lt.c.id == ln['id']).values(**upd))
        if x.get('old_lot'):
            olds.add(x['old_lot'])
        if x.get('new_lot'):
            news.add(x['new_lot'])
    dims = []
    if h.get('doc_type') in ('lot', 'both'):
        dims.append(_tr('批号'))
    if h.get('doc_type') in ('owner', 'both'):
        dims.append(_tr('货主'))
    return {'dim': ' + '.join(dims), 'old_lot_n': len(olds), 'new_lot_n': len(news)}


@_post('wm_attr_change')
def _post_attr(c, h, ls, body, user):
    recalc(c, 'wm_attr_change', h['id'])
    ls = dlines(c, 'wm_attr_change', h['id'])
    n = 0
    for ln in ls:
        wh = h['warehouse']
        q = float(ln['qty'])
        st = ln.get('state') or 'good'
        lot = ln.get('old_lot')
        if h['doc_type'] in ('lot', 'both') and ln.get('new_lot') and ln['new_lot'] != lot:
            S.post(c, 'out', ln['material'], q, wh, lot=lot, loc=ln.get('location'), ref=h['code'], who=K.who(user), reason=_tr('批号变更：{a} → {b}', a=lot or '-', b=ln['new_lot']),
                   state=st, rd='attr', doc=('wm_attr_change', h['id']), owner_type=ln.get('old_owner_type'), owner=ln.get('old_owner'), bypass=('held', 'nongood'))
            S.post(c, 'in', ln['material'], q, wh, lot=ln['new_lot'], loc=ln.get('location'), ref=h['code'], who=K.who(user), reason=_tr('批号变更：{a} → {b}', a=lot or '-', b=ln['new_lot']),
                   state=st, rd='attr', doc=('wm_attr_change', h['id']), owner_type=ln.get('old_owner_type'), owner=ln.get('old_owner'), no_putaway=True)
            old = S._lot_info(c, ln['material'], lot)
            upsert_lot(c, ln['material'], ln['new_lot'], old.get('mfg_date'), old.get('expiry'), old.get('supplier'), q)
            lot = ln['new_lot']
            n += 2
        if h['doc_type'] in ('owner', 'both') and (ln.get('new_owner_type') or 'own') != (ln.get('old_owner_type') or 'own') or \
                (ln.get('new_owner') or '') != (ln.get('old_owner') or '') and h['doc_type'] in ('owner', 'both'):
            S.change_owner(c, ln['material'], wh, ln.get('location'), lot, ln.get('old_owner_type'), ln.get('old_owner'), ln.get('new_owner_type'), ln.get('new_owner'),
                           q, h['code'], K.who(user))
            n += 1
    db.update(c, 'wm_attr_change', h['id'], {'txn_n': n}, raw=True)
    return {'msg': _tr('已变更 {n} 行', n=len(ls))}


# ───────────────────────── 盘盈盘亏 ─────────────────────────
@_recalc('wm_count_adj')
def _rc_cadj(c, h, ls):
    lt = TABLES['wm_count_adj_line']
    tot = 0.0
    for ln in ls:
        uc = float(ln.get('unit_cost') or K.unit_cost(c, ln['material']))
        a = K.r2(float(ln.get('qty') or 0) * uc * (1 if h.get('doc_type') == 'gain' else -1))
        c.execute(lt.update().where(lt.c.id == ln['id']).values(unit_cost=K.r4(uc), diff_amount=a, amount=abs(a)))
        tot += a
    return {'diff_amount': K.r2(tot)}


def _pushed_adjusts(c, cadj_id):
    """盘盈盘亏单下推出去、还没作废的库存调整单（BOTP-35）。"""
    at = TABLES['wm_adjust']
    return db.rows(c, 'wm_adjust', at.c.count_adj == cadj_id, at.c.status != 'void')


@_post('wm_count_adj')
def _post_cadj(c, h, ls, body, user):
    pa = _pushed_adjusts(c, h['id'])
    K.need(not pa, _tr('已下推库存调整单 {c}，请在库存调整单过账（不能两边都过账）', c=', '.join(x['code'] for x in pa)), 409)
    sign = 1 if h['doc_type'] == 'gain' else -1
    n = 0
    with S.ctx(count=True):
        for ln in ls:
            wh = ln.get('warehouse') or h['warehouse']
            q = float(ln['qty']) * sign
            S.post(c, 'adjust', ln['material'], q, wh, lot=ln.get('lot'), loc=ln.get('location'), ref=h['code'], who=K.who(user),
                   reason=_tr('盘盈') if sign > 0 else _tr('盘亏'), state=ln.get('state') or 'good', rd='count_gain' if sign > 0 else 'count_loss',
                   doc=('wm_count_adj', h['id']), cost=ln.get('unit_cost'), bypass=('lock', 'neg', 'nongood', 'held'), no_putaway=True)
            n += 1
    db.update(c, 'wm_count_adj', h['id'], {'stock_updated': True}, raw=True)
    if h.get('count'):
        from . import count
        count.after_adj_posted(c, h['count'])
    return {'msg': _tr('已调账过账 {n} 行', n=n)}


# ───────────────────────── 初始库存单 ─────────────────────────
@action('wm_init', 'approve')
def _init_approve(c, h, body, user):
    from . import serial
    check_state('wm_init', 'approve', h)
    w = db.get(c, 'warehouse', h['warehouse']) or {}
    K.need(w.get('wm_enable') != 'off', _tr('仓库 {w} 还没启用，先“发起启用”', w=w.get('code')), 409)
    K.need(w.get('wm_init') != 'done', _tr('仓库 {w} 已结束初始化（期初已封存），不能再写期初', w=w.get('code')), 409)
    ls = K.lines(c, 'wm_init_line', 'doc', h['id'])
    K.need(ls, _tr('单据没有明细'))
    with S.ctx(init=True):
        for ln in ls:
            m = K.mat(c, ln['material'])
            q = float(ln['qty'])
            K.need(q > 0, _tr('第 {n} 行期初数量要大于 0', n=ln.get('seq')))
            sns = serial.handle(c, 'wm_init', 'in', ln, m, q, h['warehouse'], ln.get('location'), ln.get('lot'), h['code'])
            S.post(c, 'in', m['id'], q, h['warehouse'], lot=ln.get('lot'), loc=ln.get('location'), ref=h['code'], who=K.who(user), reason=_tr('期初库存'),
                   state=ln.get('state') or 'good', rd='init', doc=('wm_init', h['id']), cost=ln.get('unit_cost') if ln.get('unit_cost') not in (None, '') else None,
                   owner_type=ln.get('owner_type'), owner=ln.get('owner_code'), owner_name=ln.get('owner_name'), init=True, no_putaway=True)
            upsert_lot(c, m['id'], ln.get('lot'), ln.get('mfg_date'), ln.get('expiry'), qty=q, shelf_days=m.get('shelf_days'))
            if sns is not None:
                db.update(c, 'wm_init_line', ln['id'], {'sns': '\n'.join(sns)}, raw=True)
    db.update(c, 'wm_init', h['id'], {'status': 'approved', 'appr_status': 'none', 'exec_status': 'done', 'auditor': K.who(user), 'audited_at': K.now(),
                                      'approver': K.who(user), 'approved_at': K.now(), 'posted_by': K.who(user), 'posted_at': K.now()}, raw=True)
    recalc(c, 'wm_init', h['id'])
    from . import master
    master.init_stats(c, h['warehouse'])
    return {'msg': _tr('已写入期初 {n} 行', n=len(ls))}


@action('wm_init', 'void')
def _init_void(c, h, body, user):
    check_state('wm_init', 'void', h)
    db.update(c, 'wm_init', h['id'], {'status': 'void'}, raw=True)
    return {'msg': _tr('已作废')}


@_recalc('wm_init')
def _rc_init(c, h, ls):
    lt = TABLES['wm_init_line']
    amt = 0.0
    for ln in ls:
        uc = ln.get('unit_cost')
        if uc in (None, ''):
            uc = K.unit_cost(c, ln['material'])
        a = K.r2(float(ln.get('qty') or 0) * float(uc or 0))
        if a != (ln.get('amount') or 0):
            c.execute(lt.update().where(lt.c.id == ln['id']).values(amount=a))
        amt += a
    return {'amount': K.r2(amt), 'base_amount': K.r2(amt * float(h.get('rate') or 1))}


# ───────────────────────── 库存冻结 ─────────────────────────
def _freeze_rows(c, h):
    st = TABLES['stock']
    q = sa.select(st).where(st.c.qty > 0)
    t = h['scope_type']
    if h.get('warehouse'):
        q = q.where(st.c.warehouse == h['warehouse'])
    if t == 'material':
        K.need(h.get('material'), _tr('按物料冻结要选物料'))
        q = q.where(st.c.material == h['material'])
    elif t == 'lot':
        K.need(h.get('lot'), _tr('按批次冻结要填批次'))
        q = q.where(st.c.lot == h['lot'])
        if h.get('material'):
            q = q.where(st.c.material == h['material'])
    elif t == 'location':
        K.need(h.get('location'), _tr('按库位冻结要选库位'))
        q = q.where(st.c.location == h['location'])
    elif t == 'area':
        K.need(h.get('area'), _tr('按库区冻结要选库区'))
        lt = TABLES['location']
        q = q.where(st.c.location.in_(sa.select(lt.c.id).where(lt.c.area == h['area'])))
    else:
        K.need(h.get('warehouse'), _tr('按仓库冻结要选仓库'))
    return [dict(r) for r in c.execute(q).mappings()]


def _scope_value(c, h):
    t = h['scope_type']
    return {'material': K.mat_label(c, h.get('material')), 'lot': h.get('lot'), 'location': K.code_of(c, 'location', h.get('location')),
            'area': K.code_of(c, 'storage_area', h.get('area')), 'warehouse': K.code_of(c, 'warehouse', h.get('warehouse'))}.get(t) or ''


@action('wm_freeze', 'activate')
def _freeze_on(c, h, body, user):
    check_state('wm_freeze', 'activate', h)
    rows = _freeze_rows(c, h)
    lt = TABLES['wm_freeze_line']
    c.execute(lt.delete().where(lt.c.doc == h['id']))
    tot, mats, lots, locs = 0.0, set(), set(), set()
    for r in rows:
        good = S.good_at(c, r['material'], r['warehouse'], r['location'], r['lot'])
        if good <= 1e-9:
            continue
        S.change_state(c, r['material'], r['warehouse'], r['location'], r['lot'], 'good', 'frozen', good, h['code'], K.who(user))
        db.insert(c, 'wm_freeze_line', {'doc': h['id'], 'material': r['material'], 'warehouse': r['warehouse'], 'location': r['location'], 'lot': r['lot'],
                                        'from_state': 'good', 'qty': K.r4(good), 'qty_released': 0}, raw=True)
        tot += good
        mats.add(r['material'])
        if r['lot']:
            lots.add(r['lot'])
        if r['location']:
            locs.add(r['location'])
    vals = {'exec': 'active', 'qty': K.r4(tot), 'mat_n': len(mats), 'lot_n': len(lots), 'loc_n': len(locs), 'scope_value': _scope_value(c, h)[:190],
            'held_by': K.who(user), 'held_at': K.now()}
    if h['scope_type'] == 'lot' and not db.get(c, 'lot_hold', lot=h['lot'], status='hold'):
        hid = db.insert(c, 'lot_hold', {'lot': h['lot'], 'material': h.get('material'), 'reason': _tr('库存冻结 {code}：{r}', code=h['code'], r=h['reason'])[:190]})
        hook = crud.HOOKS.get(('lot_hold', 'after_save'))
        if hook:
            hook(c, hid, user or {'name': K.who(user), 'username': 'system'})
        vals['lot_hold'] = hid
    if h['scope_type'] in ('location', 'area'):
        ltt = TABLES['location']
        cond = (ltt.c.id == h['location']) if h['scope_type'] == 'location' else (ltt.c.area == h['area'])
        c.execute(ltt.update().where(cond & ((ltt.c.wm_lock.is_(None)) | (ltt.c.wm_lock == 'none'))).values(wm_lock='freeze', wm_lock_ref=h['code']))
    db.update(c, 'wm_freeze', h['id'], vals, raw=True)
    return {'msg': _tr('已冻结 {q:g}（{n} 个物料）', q=tot, n=len(mats))}


def freeze_release(c, h, user, note='', expired=False):
    for ln in K.lines(c, 'wm_freeze_line', 'doc', h['id']):
        left = float(ln['qty'] or 0) - float(ln['qty_released'] or 0)
        if left <= 1e-9:
            continue
        have = S.states_at(c, ln['material'], ln['warehouse'], ln['location'], ln['lot']).get('frozen', 0.0)
        q = min(left, have)
        if q > 1e-9:
            S.change_state(c, ln['material'], ln['warehouse'], ln['location'], ln['lot'], 'frozen', ln['from_state'] or 'good', q, h['code'], K.who(user))
        db.update(c, 'wm_freeze_line', ln['id'], {'qty_released': K.r4(float(ln['qty_released'] or 0) + q)}, raw=True)
    if h.get('lot_hold'):
        lh = db.get(c, 'lot_hold', h['lot_hold'])
        if lh and lh['status'] == 'hold':
            # 这张质量冻结单是本冻结单开的：随冻结单一起解冻，不再走批次放行的电子签名（直接调原动作，不调加了签名的包装）
            from ..services.gates import _hold_release
            _hold_release(c, lh, {'note': note or _tr('库存冻结 {code} 解冻', code=h['code'])}, user or {'name': K.who(user), 'username': 'system'})
    ltt = TABLES['location']
    c.execute(ltt.update().where((ltt.c.wm_lock == 'freeze') & (ltt.c.wm_lock_ref == h['code'])).values(wm_lock='none', wm_lock_ref=None))
    db.update(c, 'wm_freeze', h['id'], {'exec': 'expired' if expired else 'released', 'released_by': K.who(user), 'released_at': K.now(),
                                        'remark': ((h.get('remark') or '') + ' ' + (note or '')).strip() or None}, raw=True)


@action('wm_freeze', 'release')
def _freeze_off(c, h, body, user):
    check_state('wm_freeze', 'release', h)
    freeze_release(c, h, user, body.get('note') or '')
    return {'msg': _tr('已解冻')}


def auto_unfreeze(c):
    t = TABLES['wm_freeze']
    n = 0
    for h in db.rows(c, 'wm_freeze', t.c.exec == 'active', t.c.auto_release.isnot(None), t.c.auto_release <= K.today()):
        freeze_release(c, h, None, _tr('到期自动解冻'), expired=True)
        n += 1
    return n
