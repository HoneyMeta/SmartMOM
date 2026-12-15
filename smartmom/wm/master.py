"""仓储基础数据与已有单据的仓储扩展：

  启用仓库 / 结束初始化（warehouse 扩展）、库区占用率与编码示例、库位在库量、库存组织（plant 扩展）下辖仓库数、物料品牌关联物料数、物料赋码（生成 / 生效 / 打印）、
  物料仓储策略（同步计划参数、批量套用模板）、收发类型事务数；
  销售退货入库（送检 / 判定并入库：合格良品、让步、不良入不良库存，RMA 进度）、采购退货出库与委外退货出库（按原入库批次冲减，可退余额）、
  委外发料（回货超期）、检验判定 → 状态转换单（BOTP-20，自动过账）、采购入库的序列号登记。
"""
import sqlalchemy as sa
from fastapi import HTTPException

from .. import crud, db
from ..crud import action
from ..i18n import _tr
from ..schema import BY_NAME, TABLES
from . import common as K, params as P, stockops as S


SRET_DONE = {'shipped': '退出', 'cancelled': '取消'}


# ───────────────────────── 启用仓库 / 结束初始化 ─────────────────────────
def init_stats(c, wh):
    t = TABLES['wm_init']
    docs = db.rows(c, 'wm_init', t.c.warehouse == wh, t.c.status != 'void')
    db.update(c, 'warehouse', wh, {'wm_init_docs': len(docs), 'wm_init_qty': K.r4(sum(float(d.get('qty_total') or 0) for d in docs if d['status'] == 'approved')),
                                   'wm_init_amount': K.r2(sum(float(d.get('amount') or 0) for d in docs if d['status'] == 'approved'))}, raw=True)


@action('warehouse', 'wm_enable')
def _wh_enable(c, w, body, user):
    K.need(w.get('wm_enable') != 'on', _tr('仓库已启用'), 409)
    probs = []
    if not w.get('inv_org'):
        probs.append(_tr('没填所属库存组织'))
    if w.get('md_status') in ('draft', 'review'):
        probs.append(_tr('仓库档案还没发布'))
    K.need(not probs, _tr('启用检查不通过：{p}', p='; '.join(probs)), 409)
    db.update(c, 'warehouse', w['id'], {'wm_enable': 'on', 'wm_enabled_at': K.now(), 'wm_enabled_by': K.who(user), 'wm_init': 'doing'}, raw=True)
    init_stats(c, w['id'])
    return {'msg': _tr('已启用，进入初始化：录入初始库存单，审核写入期初后“结束初始化”')}


@action('warehouse', 'wm_finish_init')
def _wh_finish(c, w, body, user):
    K.need(w.get('wm_init') == 'doing', _tr('仓库不在初始化中'), 409)
    t = TABLES['wm_init']
    left = db.rows(c, 'wm_init', t.c.warehouse == w['id'], t.c.status.in_(('draft', 'submitted')))
    K.need(not left, _tr('还有 {n} 张初始库存单没审核：{c}', n=len(left), c=', '.join(x['code'] for x in left[:5])), 409)
    init_stats(c, w['id'])
    db.update(c, 'warehouse', w['id'], {'wm_init': 'done', 'wm_init_at': K.now(), 'wm_init_by': K.who(user)}, raw=True)
    return {'msg': _tr('期初已封存，仓库可以正常作业')}


# ───────────────────────── 库区 / 库位 / 库存组织 / 品牌 / 收发类型 ─────────────────────────
def area_stats(c, aid=None):
    at, lt, st = TABLES['storage_area'], TABLES['location'], TABLES['stock']
    areas = db.rows(c, 'storage_area', *([at.c.id == aid] if aid else []))
    for a in areas:
        locs = [r[0] for r in c.execute(sa.select(lt.c.id).where(lt.c.area == a['id'])).all()]
        occ = {r[0] for r in c.execute(sa.select(st.c.location).where(st.c.location.in_(locs or [-1]) & (st.c.qty > 0)).distinct()).all()}
        cap = int(a.get('wm_cap') or len(locs) or 0)
        rule = a.get('wm_code_rule')
        sample = None
        if rule:
            try:
                sample = rule.format(area=a['code'], row=1, col=1, level=1, n=1, wh=K.code_of(c, 'warehouse', a['warehouse']))
            except (KeyError, IndexError, ValueError):
                sample = _tr('规则不对：{r}', r=rule)[:190]
        db.update(c, 'storage_area', a['id'], {'wm_occ_pct': K.r2(len(occ) / cap * 100) if cap else 0, 'wm_free': max(0, cap - len(occ)),
                                               'wm_code_sample': sample, 'wm_cap': a.get('wm_cap') or len(locs) or None}, raw=True)
    for l in db.rows(c, 'location', *([lt.c.area == aid] if aid else []), limit=5000):
        q = float(c.execute(sa.select(sa.func.coalesce(sa.func.sum(st.c.qty), 0)).where(st.c.location == l['id'])).scalar() or 0)
        if (l.get('wm_qty') or 0) != K.r4(q) or l.get('wm_lock') is None:
            db.update(c, 'location', l['id'], {'wm_qty': K.r4(q), 'wm_occ': q > 1e-9, 'wm_lock': l.get('wm_lock') or 'none'}, raw=True)
    return len(areas)


def org_stats(c):
    wt = TABLES['warehouse']
    for p in db.rows(c, 'plant'):
        n = c.execute(sa.select(sa.func.count()).select_from(wt).where(wt.c.inv_org == p['id'])).scalar() if 'inv_org' in wt.c else 0
        if (p.get('wm_wh_n') or 0) != n:
            db.update(c, 'plant', p['id'], {'wm_wh_n': n}, raw=True)


def brand_stats(c):
    mt = TABLES['material']
    for b in db.rows(c, 'wm_brand'):
        n = c.execute(sa.select(sa.func.count()).select_from(mt).where(mt.c.wm_brand == b['id'])).scalar()
        if (b.get('items_n') or 0) != n:
            db.update(c, 'wm_brand', b['id'], {'items_n': n}, raw=True)


def rd_stats(c):
    t = TABLES['stock_txn']
    cnt = dict(c.execute(sa.select(t.c.wm_rd, sa.func.count()).where(t.c.wm_rd.isnot(None)).group_by(t.c.wm_rd)).all())
    for r in db.rows(c, 'wm_rd_type'):
        if (r.get('txn_n') or 0) != cnt.get(r['id'], 0):
            db.update(c, 'wm_rd_type', r['id'], {'txn_n': cnt.get(r['id'], 0)}, raw=True)


def classify_backlog(c, limit=5000):
    """还没归类的老流水按原因归到收发类型。"""
    t = TABLES['stock_txn']
    n = 0
    for tid, reason in c.execute(sa.select(t.c.id, t.c.reason).where(t.c.wm_rd.is_(None) & t.c.reason.isnot(None)).order_by(t.c.id.desc()).limit(limit)).all():
        rid = S.classify(c, reason)
        if rid:
            c.execute(t.update().where(t.c.id == tid).values(wm_rd=rid))
            n += 1
    return n


# ───────────────────────── 物料赋码 ─────────────────────────
def barcode_for(c, btype, biz_code, biz_name='', material=None, fmt='code128', template=None, content=None, user=None):
    code = content or biz_code
    if db.get(c, 'wm_barcode', code=code):
        return None
    m = K.mat(c, material) if material else {}
    return db.insert(c, 'wm_barcode', {'code': code, 'fmt': fmt, 'btype': btype, 'content': content or code, 'biz_code': biz_code, 'biz_name': (biz_name or '')[:190],
                                       'material': material, 'mtype': m.get('mtype'), 'unit': m.get('unit'), 'template': template, 'printed': 0, 'active': True,
                                       'active_date': K.today(), 'created_by': K.who(user)})


def gen_material_codes(c, body, user):
    """按物料生成物料码（有标签模板按模板的码制）。"""
    mt = TABLES['material']
    conds = []
    if body.get('mtype'):
        conds.append(mt.c.mtype == body['mtype'])
    tpl = db.get(c, 'label_template', code=body['template']) if body.get('template') else None
    fmt = body.get('fmt') or 'code128'
    n = 0
    for m in db.rows(c, 'material', *conds, limit=int(K.num(body.get('limit'), 500))):
        if barcode_for(c, 'material', m['code'], m['name'], m['id'], fmt, (tpl or {}).get('id'), user=user):
            n += 1
    return n


def gen_lot_codes(c, body, user):
    n = 0
    for r in db.rows(c, 'mat_lot', limit=int(K.num(body.get('limit'), 500))):
        m = K.mat(c, r.get('material'))
        if barcode_for(c, 'lot', r['lot'], f"{m.get('code') or ''} {m.get('name') or ''}", r.get('material'), body.get('fmt') or 'qr', content=f"{m.get('code') or ''}|{r['lot']}",
                       user=user):
            n += 1
    return n


def gen_location_codes(c, body, user):
    n = 0
    lt = TABLES['location']
    for l in db.rows(c, 'location', *([lt.c.warehouse == int(body['warehouse'])] if body.get('warehouse') else []), limit=2000):
        if barcode_for(c, 'location', l['code'], l.get('name') or '', fmt=body.get('fmt') or 'code128', user=user):
            n += 1
    return n


@action('wm_barcode', 'activate')
def _bc_on(c, b, body, user):
    db.update(c, 'wm_barcode', b['id'], {'active': True, 'active_date': K.today()}, raw=True)
    return {'msg': _tr('已生效')}


@action('wm_barcode', 'deactivate')
def _bc_off(c, b, body, user):
    db.update(c, 'wm_barcode', b['id'], {'active': False}, raw=True)
    return {'msg': _tr('已失效')}


@action('wm_barcode', 'print')
def _bc_print(c, b, body, user):
    n = max(1, int(K.num(body.get('copies'), 1)))
    db.update(c, 'wm_barcode', b['id'], {'printed': int(b.get('printed') or 0) + n}, raw=True)
    return {'msg': _tr('打印页已生成'), 'url': f"/api/wm/print/barcodes?ids={b['id']}&copies={n}"}


def barcode_sheet(c, ids, copies=1):
    """条码打印页（HTML，浏览器打印）：码制按条码格式，有标签模板时按模板尺寸。"""
    from .. import labelrender
    out = []
    for b in db.rows(c, 'wm_barcode', TABLES['wm_barcode'].c.id.in_(ids)):
        tpl = db.get(c, 'label_template', b['template']) if b.get('template') else None
        w, h = float((tpl or {}).get('width_mm') or 60), float((tpl or {}).get('height_mm') or 30)
        sym = {'ean13': 'code128'}.get(b['fmt'], b['fmt'])
        doc = {'width_mm': w, 'height_mm': h, 'elements': [
            {'type': 'barcode', 'x': 2, 'y': 2, 'w': w - 4 if sym == 'code128' else min(w, h) - 10, 'h': h - 12 if sym == 'code128' else min(w, h) - 10,
             'symbology': sym, 'data': b.get('content') or b['code'], 'hr': False},
            {'type': 'text', 'x': 2, 'y': h - 8, 'w': w - 4, 'h': 6, 'text': f"{b['code']}  {(b.get('biz_name') or '')[:24]}", 'size': 2.6}]}
        try:
            svg = labelrender.render_svg(doc, {})
        except Exception as ex:   # noqa: BLE001
            svg = f'<div>{b["code"]}: {ex}</div>'
        out += [f'<div class="lb">{svg}</div>'] * max(1, int(copies))
    return ('<!doctype html><html><head><meta charset="utf-8"><title>Barcodes</title><style>body{margin:8mm;font-family:sans-serif}'
            '.lb{display:inline-block;margin:2mm;border:1px dashed #bbb;page-break-inside:avoid}@media print{.lb{border:0}}</style></head><body>' + ''.join(out) + '</body></html>')


# ───────────────────────── 物料仓储策略 ─────────────────────────
def policy_sync(c, pid):
    """计划参数（安全库存 / 最高 / 再订货点 / 经济批量 / 提前期）从物料 / 物料计划参数带过来（只读），金额按当前单价。"""
    p = db.get(c, 'wm_mat_policy', pid)
    m = K.mat(c, p['material'])
    mp = db.get(c, 'mat_plan', material=p['material']) if 'mat_plan' in TABLES else None
    uc = K.unit_cost(c, p['material'])
    safety = float((mp or {}).get('safety_stock') or m.get('safety_stock') or 0)
    mx = float(m.get('max_stock') or 0)
    vals = {'safety': safety or None, 'max_stock': mx or None, 'reorder': m.get('reorder_point') or (mp or {}).get('reorder_point'),
            'eoq': (mp or {}).get('eoq') or (mp or {}).get('lot_size') or (mp or {}).get('fixed_lot'), 'lead_ref': (mp or {}).get('lead_days') or m.get('buy_lead_days'),
            'unit_cost': K.r4(uc), 'safety_amount': K.r2(safety * uc), 'max_amount': K.r2(mx * uc), 'abc': p.get('abc') or m.get('abc'),
            'shelf_days': p.get('shelf_days') or m.get('shelf_days'), 'warn_days': p.get('warn_days') or m.get('expiry_warn_days'),
            'imported': p.get('origin') == 'import' or bool(p.get('imported'))}
    db.update(c, 'wm_mat_policy', pid, {k: v for k, v in vals.items() if v is not None or k in ('safety', 'max_stock')}, raw=True)


@action('wm_mat_policy', 'sync_plan')
def _pol_sync(c, p, body, user):
    policy_sync(c, p['id'])
    return {'msg': _tr('已同步计划参数')}


def policy_saved(c, rid, user, op):
    p = db.get(c, 'wm_mat_policy', rid)
    t = TABLES['wm_mat_policy']
    dup = db.rows(c, 'wm_mat_policy', t.c.material == p['material'], t.c.inv_org == p['inv_org'], t.c.id != rid, limit=1)
    if dup:
        raise HTTPException(409, _tr('物料 {m} 在这个库存组织已有仓储策略 {c}', m=K.mat_label(c, p['material']), c=dup[0]['code']))
    if op == 'create' and not p.get('created_by'):
        db.update(c, 'wm_mat_policy', rid, {'created_by': K.who(user)}, raw=True)
    policy_sync(c, rid)


def policy_template(c, body, user):
    """批量套用模板：把模板策略（编码）的管控字段套到 物料类型 / ABC 分类 匹配的物料（没有策略的新建）。"""
    tpl = db.get(c, 'wm_mat_policy', code=body.get('template'))
    K.need(tpl, _tr('没有模板策略 {c}', c=body.get('template')))
    mt = TABLES['material']
    conds = []
    if body.get('mtype'):
        conds.append(mt.c.mtype == body['mtype'])
    if body.get('abc') and 'abc' in mt.c:
        conds.append(mt.c.abc == body['abc'])
    keys = ('origin', 'issue_rule', 'lot_alloc', 'over_pct', 'allow_neg', 'count_freeze', 'count_cycle', 'lot_level', 'warn_days', 'enabled')
    n = 0
    t = TABLES['wm_mat_policy']
    for m in db.rows(c, 'material', *conds, limit=1000):
        if m['id'] == tpl['material']:
            continue
        cur = db.rows(c, 'wm_mat_policy', t.c.material == m['id'], t.c.inv_org == tpl['inv_org'], limit=1)
        vals = {k: tpl[k] for k in keys}
        if cur:
            db.update(c, 'wm_mat_policy', cur[0]['id'], vals)
            pid = cur[0]['id']
        else:
            pid = db.insert(c, 'wm_mat_policy', {**vals, 'material': m['id'], 'inv_org': tpl['inv_org'], 'eff_date': K.today(), 'created_by': K.who(user)})
        policy_sync(c, pid)
        n += 1
    return n


def status_guard(entity, op, body, user, row):
    """库存状态：系统内置的 5 个基础状态不能删、基础状态不能改。"""
    if entity != 'wm_stock_status' or not row or not row.get('builtin'):
        return None
    if op == 'delete':
        raise HTTPException(409, _tr('系统内置状态不能删除，可以停用'))
    if op == 'update' and (body or {}).get('base') not in (None, row['base']):
        raise HTTPException(409, _tr('系统内置状态的基础状态不能改'))
    return None


def state_flags(c, state) -> dict:
    """库存状态的管控开关（可销售 / 可采购 / 可移动 / 计入可用 / 可发出）。"""
    r = db.get(c, 'wm_stock_status', code=state) or {}
    return {k: r.get(k) is not False for k in ('can_sell', 'can_buy', 'can_move', 'in_avail', 'can_issue')} if r else {}


# ───────────────────────── 销售退货入库 ─────────────────────────
@action('sales_return', 'wm_inspect')
def _sr_inspect(c, r, body, user):
    K.need(r['status'] == 'draft', _tr('退货单已处理'), 409)
    from .docs import insp_type
    ls = K.lines(c, 'return_line', 'sales_return', r['id'])
    K.need(ls, _tr('退货单没有明细'))
    q = sum(float(x['qty'] or 0) for x in ls)
    iid = db.insert(c, 'insp_record', {'itype': insp_type('RQC'), 'lot': ls[0].get('lot') or r.get('wm_orig_lot'), 'qty_sample': int(min(q, 5) or 1), 'qty_ng': 0,
                                       'result': 'pending', 'time': K.now(), 'source': 'manual', 'station': _tr('退货检验'),
                                       'remark': _tr('销售退货 {code} · {c} × {q:g}', code=r['code'], c=K.code_of(c, 'customer', r['customer']), q=q)}, raw=True)
    db.update(c, 'sales_return', r['id'], {'wm_insp': 'inspecting', 'wm_insp_record': iid, 'wm_rma_st': 'inspecting'}, raw=True)
    return {'msg': _tr('已送检：检验单 {c}；判定后点“判定并入库”', c=K.code_of(c, 'insp_record', iid))}


@action('sales_return', 'wm_judge')
def _sr_judge(c, r, body, user):
    """判定并入库：合格 / 让步 → 良品入库；不合格 → 按处理方式（退回入库进不良库存 / 返修 / 报废开 NCR）。"""
    K.need(r['status'] == 'draft', _tr('退货单已处理'), 409)
    res = body.get('result')
    if not res and r.get('wm_insp_record'):
        ins = db.get(c, 'insp_record', r['wm_insp_record']) or {}
        res = {'OK': 'ok', 'NG': 'ng'}.get(ins.get('result'))
        K.need(res, _tr('退货检验单还没判定'), 409)
    res = res or 'ok'
    K.need(res in ('ok', 'concession', 'ng'), _tr('检验结论只能是合格 / 让步接收 / 不合格'))
    from . import serial
    for ln in K.lines(c, 'return_line', 'sales_return', r['id']):
        if ln.get('wm_sns'):
            serial.handle(c, 'sales_return', 'in', {**ln, 'sns': ln['wm_sns']}, K.mat(c, ln['material']), float(ln['qty']), r.get('warehouse'), None, ln.get('lot'), r['code'])
    state = 'ng' if res == 'ng' else 'good'
    with S.ctx(state=state, rd='sales_return', doc=('sales_return', r['id'])):
        out = crud.run_action(c, 'sales_return', r, 'receive', {'reship': body.get('reship')}, user) or {}
    db.update(c, 'sales_return', r['id'], {'wm_insp': res, 'wm_rma_st': 'stored' if r.get('disposition') == 'restock' else 'received'}, raw=True)
    return {'msg': (out.get('msg') or _tr('已收货')) + (_tr('；不合格入不良库存') if state == 'ng' and r.get('disposition') == 'restock' else '')}


# ───────────────────────── 采购退货出库 / 委外退货出库：按原入库批次冲减 ─────────────────────────
def _receipt_lot_left(c, rl):
    """原收货行的批次可退余额 = 合格入库 − 已退（库存退货）。"""
    srl = TABLES['supplier_return_line']
    sr = TABLES['supplier_return']
    done = float(c.execute(sa.select(sa.func.coalesce(sa.func.sum(srl.c.qty), 0)).select_from(srl.join(sr, sr.c.id == srl.c.supplier_return)).where(
        (srl.c.receipt_line == rl['id']) & (sr.c.status == 'shipped') & (sr.c.kind == 'stock'))).scalar() or 0)
    return float(rl.get('qty_accepted') if rl.get('qty_accepted') is not None else rl.get('qty') or 0) - done


def sret_saved(c, rid, user, op):
    r = db.get(c, 'supplier_return', rid)
    left = 0.0
    for ln in K.lines(c, 'supplier_return_line', 'supplier_return', rid):
        rl = db.get(c, 'receipt_line', ln['receipt_line']) if ln.get('receipt_line') else None
        if rl:
            left += _receipt_lot_left(c, rl)
    vals = {'wm_lot_left': K.r4(left), 'wm_orig_in': K.code_of(c, 'purchase_receipt', r.get('purchase_receipt')) or None}
    db.update(c, 'supplier_return', rid, vals, raw=True)


@action('supplier_return', 'wm_ship_lot')
def _sret_ship_lot(c, r, body, user):
    K.need(r['status'] == 'draft', _tr('退供单已{s}', s=_tr(SRET_DONE.get(r['status'], r['status']))), 409)
    lt = TABLES['supplier_return_line']
    for ln in K.lines(c, 'supplier_return_line', 'supplier_return', r['id']):
        rl = db.get(c, 'receipt_line', ln['receipt_line']) if ln.get('receipt_line') else None
        if r['kind'] == 'stock' and rl:
            left = _receipt_lot_left(c, rl)
            K.need(float(ln['qty']) <= left + 1e-9, _tr('第 {n} 行超过原入库批次 {lot} 的可退余额 {l:g}', n=ln['id'], lot=rl.get('lot') or '-', l=left), 409)
            if not ln.get('lot') and rl.get('lot'):
                c.execute(lt.update().where(lt.c.id == ln['id']).values(lot=rl['lot']))
    with S.ctx(bypass=('held', 'nongood', 'expired'), rd='purchase_return', doc=('supplier_return', r['id'])):
        out = crud.run_action(c, 'supplier_return', db.get(c, 'supplier_return', r['id']), 'ship', {}, user) or {}
    sret_saved(c, r['id'], user, 'update')
    return {'msg': (out.get('msg') or _tr('已退货出库')) + _tr('（按原入库批次冲减）')}


def osr_saved(c, rid, user, op):
    r = db.get(c, 'os_return', rid)
    rc = db.get(c, 'os_receipt', r['receipt']) if r.get('receipt') else None
    if not rc:
        return
    ng = sum(float(x.get('qty_ng') or 0) for x in K.lines(c, 'os_receipt_line', 'receipt', rc['id']))
    t = TABLES['os_return']
    done = float(c.execute(sa.select(sa.func.coalesce(sa.func.sum(t.c.qty_return), 0)).where((t.c.receipt == rc['id']) & t.c.status.in_(('shipped', 'closed')) & (t.c.id != rid))).scalar() or 0)
    db.update(c, 'os_return', rid, {'wm_orig_in': rc['code'], 'wm_lot_left': K.r4(ng - done)}, raw=True)


@action('os_return', 'wm_ship_lot')
def _osr_ship_lot(c, r, body, user):
    """委外退货出库：按原委外入库批次从库存扣回（不良品在库时扣不良库存），再走委外的“退货出库”。"""
    K.need(r['status'] == 'approved', _tr('委外退货单要先审核'), 409)
    osr_saved(c, r['id'], user, 'update')
    r = db.get(c, 'os_return', r['id'])
    rc = db.get(c, 'os_receipt', r['receipt']) if r.get('receipt') else None
    q = float(r.get('qty_return') or r.get('qty_ng') or 0)
    if r.get('wm_lot_left') is not None:
        K.need(q <= float(r['wm_lot_left']) + 1e-9, _tr('退回数量 {q:g} 超过原委外入库的可退余额 {l:g}', q=q, l=float(r['wm_lot_left'])), 409)
    moved = 0.0
    if rc and r.get('material') and q > 0:
        lots = [x.get('lot') for x in K.lines(c, 'os_receipt_line', 'receipt', rc['id']) if x.get('material') == r['material']]
        lot = next((x for x in lots if x), None)
        wh = rc['warehouse']
        for st in ('ng', 'good'):
            have = S.states_at(c, r['material'], wh, ..., lot).get('ng', 0.0) if st == 'ng' else S.good_at(c, r['material'], wh, ..., lot)
            take = min(have, q - moved)
            if take > 1e-9:
                S.post(c, 'out', r['material'], take, wh, lot=lot, ref=r['code'], who=K.who(user), reason=_tr('委外退货出库 {s}', s=r.get('supplier') or ''),
                       state=st, rd='purchase_return', doc=('os_return', r['id']), bypass=('held', 'nongood', 'expired'))
                moved += take
    out = crud.run_action(c, 'os_return', db.get(c, 'os_return', r['id']), 'ship', {}, user) or {}
    return {'msg': (out.get('msg') or '') + (_tr('；已按原入库批次扣库存 {q:g}', q=moved) if moved else _tr('；不良品没在库存里（检验后直接隔离），只登记退出'))}


def os_issue_overdue(c):
    t = TABLES['os_issue']
    today = K.today()
    for r in db.rows(c, 'os_issue', t.c.status == 'posted', t.c.kind != 'return', limit=2000):
        eta = r.get('wm_eta')
        if not eta:
            o = db.get(c, 'outsource_order', r['order']) or {}
            eta = K.as_date(o.get('due')) or K.as_date(o.get('plan_finish'))
        o = db.get(c, 'outsource_order', r['order']) or {}
        back = o.get('status') in ('received', 'closed', 'done')
        od = bool(eta and eta < today and not back)
        if r.get('wm_overdue') != od or (eta and r.get('wm_eta') != eta):
            db.update(c, 'os_issue', r['id'], {'wm_overdue': od, 'wm_eta': eta}, raw=True)


# ───────────────────────── 检验判定 → 状态转换（QMS 联动） ─────────────────────────
def on_inspection(c, entity, row, act, body, user, res):
    if entity != 'insp_record':
        return
    qms_release(c, db.get(c, 'insp_record', row['id']), user)


def insp_saved(c, rid, user, op):
    qms_release(c, db.get(c, 'insp_record', rid), user)


def qms_release(c, ins, user=None):
    """检验判合格 / 不合格：这个批次的待检库存转良品 / 不良（生成状态转换单，参数开着时直接过账）。"""
    if not ins or ins.get('result') not in ('OK', 'NG') or not ins.get('lot'):
        return None
    sc = TABLES['wm_status_conv']
    if db.rows(c, 'wm_status_conv', sc.c.insp_record == ins['id'], limit=1):
        return None
    ov = TABLES['wm_stock_state']
    rows = db.rows(c, 'wm_stock_state', ov.c.lot == ins['lot'], ov.c.state == 'qc')
    if not rows:
        return None
    wh = rows[0]['warehouse']
    if not P.on(c, 'wm_flow_qms_auto', wh=wh):
        return None
    to = 'good' if ins['result'] == 'OK' else 'ng'
    vals = {'doc_date': K.today(), 'doc_type': 'release' if to == 'good' else 'to_ng', 'warehouse': wh, 'from_state': 'qc', 'to_state': to, 'source': 'qms',
            'reason': _tr('检验判定 {c}：{r}', c=ins['code'], r=_tr('合格') if to == 'good' else _tr('不合格')), 'insp_record': ins['id'],
            'insp_result': 'ok' if to == 'good' else 'ng', 'inspector': K.code_of(c, 'employee', ins.get('inspector')) or None, 'insp_time': ins.get('time'),
            'qty_sample': ins.get('qty_sample'), 'qty_ng': ins.get('qty_ng'), 'need_report': True}
    df = None
    try:
        from .. import docflow
        df = docflow if 'WM-INSP-CONV' in docflow.RULES else None
    except ImportError:
        pass
    cid = df.push(c, 'WM-INSP-CONV', ins['id'], user=user) if df else db.insert(c, 'wm_status_conv', vals)
    db.update(c, 'wm_status_conv', cid, vals, raw=True)
    for i, r in enumerate(rows):
        db.insert(c, 'wm_status_conv_line', {'doc': cid, 'seq': (i + 1) * 10, 'material': r['material'], 'warehouse': r['warehouse'], 'location': r['location'],
                                             'area': K.loc_area(c, r['location']), 'lot': r['lot'], 'from_state': 'qc', 'to_state': to, 'qty': r['qty'],
                                             'insp_result': vals['insp_result']}, raw=True)
    from . import docs
    docs.recalc(c, 'wm_status_conv', cid)
    if P.on(c, 'wm_flow_qms_post', wh=wh):
        h = db.get(c, 'wm_status_conv', cid)
        docs._approve_now(c, {**h, '_ent': 'wm_status_conv', 'appr_status': 'none'}, user or {'name': _tr('质量判定'), 'username': 'system'})
        docs.post('wm_status_conv')(c, db.get(c, 'wm_status_conv', cid), {}, user or {'name': _tr('质量判定'), 'username': 'system'})
    for pl in db.rows(c, 'wm_prod_in_line', TABLES['wm_prod_in_line'].c.insp_record == ins['id']):
        db.update(c, 'wm_prod_in_line', pl['id'], {'state': to}, raw=True)
    return cid


# ───────────────────────── 采购入库的序列号 ─────────────────────────
def on_erp_action(c, entity, row, act, body, user, res):
    if entity == 'purchase_receipt' and act == 'settle':
        from . import serial
        r = db.get(c, 'purchase_receipt', row['id'])
        for ln in K.lines(c, 'receipt_line', 'purchase_receipt', row['id']):
            if ln.get('wm_sns') and (ln.get('qty_accepted') or 0) > 0:
                serial.handle(c, 'purchase_receipt', 'in', {**ln, 'sns': ln['wm_sns']}, K.mat(c, ln['material']), float(ln['qty_accepted']),
                              ln.get('warehouse') or r.get('warehouse'), None, ln.get('lot'), r['code'])
    if entity in ('purchase_receipt', 'os_receipt', 'sales_return') and act in ('post', 'settle', 'receive', 'cancel', 'void'):
        from . import tasks
        rt = TABLES['wm_rcv_task']
        h = db.get(c, entity, row['id'])
        if h and not tasks._src_open(entity, h):
            c.execute(rt.update().where((rt.c.src_entity == entity) & (rt.c.src_id == row['id']) & rt.c.task_status.in_(('todo', 'doing', 'hold')))
                      .values(task_status='cancelled', stage_note=_tr('来源单据已直接过账 / 作废，待办关闭')))
