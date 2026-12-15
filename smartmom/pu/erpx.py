"""接入内置 ERP：全部是包装（install() 里调，可重复），没装本模块时 ERP 行为不变。

- 取价 core.purchase_price：合同价 → 价目表 → 供货清单 → 历史价 → 物料单价（多了数量 / 日期参数，按数量取阶梯价）。
- 采购订单保存前 BEFORE_SAVE['purchase_order']：冻结“下单”、分级 / 分类不允许下新单、必须已准入、缺阻断证照、品类认可暂停 / 撤销；按数量取价；单据类型 / 付款条件默认。
- 采购订单审批 / 下发：冻结“下单”、订单审批限额；取消：释放单据转换占用。请购审批：申请审批限额。
- 收货送检：冻结“收货”、容差策略（阻止 / 警告；接管 ERP 的超收比例检查）。采购发票：冻结“开票”。付款：冻结“付款”。凭证：冻结“记账”的供应商跳过。
- 单据转换生成的 ERP 单据：按 ERP 规则补默认值（价格、税率、到货日期、仓库、工厂）并重算金额。
"""
from .. import db
from ..i18n import _tr
from . import common as K


def _done(fn):
    return getattr(fn, '_pu', False)


def price_of(c, supplier, material, q=0, on=None, _orig=None):
    from . import source as S
    if supplier:
        for fn in (S.contract_price, S.price_from_lists):
            r = fn(c, supplier, material, q, on)
            if r:
                return r
        from ..erp import core
        it = core.supplier_item(c, supplier, material)
        if it and it.get('price') is not None:
            return float(it['price']), it.get('tax_rate'), _tr('供货清单')
        h = S.history_price(c, supplier, material)
        if h:
            return h
    if _orig:
        return _orig(c, supplier, material)
    m = db.get(c, 'material', int(material)) or {}
    return float(m.get('price') or 0), None, _tr('物料单价')


def wrap_price():
    from ..erp import core
    if _done(core.purchase_price):
        return
    orig = core.purchase_price

    def purchase_price(c, supplier, material, q=0, on=None):
        """采购取价：合同价 → 价目表 → 供货清单 → 历史价 → 物料单价。返回 (未税单价, 税率|None, 来源)。"""
        return price_of(c, supplier, material, q, on, _orig=orig)
    purchase_price._pu = True
    purchase_price._orig = orig
    core.purchase_price = purchase_price


def order_gates(c, supplier, lines):
    """下单前的采购侧检查（409，X-Gate 说明原因）。"""
    from fastapi import HTTPException
    from . import master
    K.check_step(c, supplier, 'order')
    why = master.grade_block(c, supplier)
    if why:
        raise HTTPException(409, _tr('{s}：{w}', s=K.sup_label(c, supplier), w=why), headers={'X-Gate': 'pu_grade'})
    if K.on(c, 'pu_onboard_required') and not K._onboarded(c, supplier):
        raise HTTPException(409, _tr('{s} 还没有通过准入（准入冻结策略：须先准入再下单）', s=K.sup_label(c, supplier)), headers={'X-Gate': 'pu_onboard'})
    if K.on(c, 'pu_cert_block'):
        miss = master.missing_block_certs(c, supplier)
        if miss:
            raise HTTPException(409, _tr('{s} 缺少有效证照：{m}（缺失时阻断下单）', s=K.sup_label(c, supplier), m=_tr('、').join(miss)), headers={'X-Gate': 'pu_cert'})
    if K.on(c, 'pu_cat_block'):
        for ln in lines:
            if ln.get('material'):
                why = master.cat_block(c, supplier, ln['material'])
                if why:
                    raise HTTPException(409, _tr('{m}：{w}', m=K.mat_label(c, ln['material']), w=why), headers={'X-Gate': 'pu_category'})


def _default_terms(c, h):
    from . import master
    if not h.get('doc_type'):
        h['doc_type'] = master.default_doc_type(c, 'purchase_order')
    if not h.get('pay_term'):
        k = db.get(c, 'pu_contract', h['pu_contract']) if h.get('pu_contract') else None
        s = db.get(c, 'supplier', h['supplier']) if h.get('supplier') else None
        h['pay_term'] = (k or {}).get('pay_term') or (s or {}).get('pay_term')
    if not h.get('incoterm') and h.get('pu_contract'):
        h['incoterm'] = (db.get(c, 'pu_contract', h['pu_contract']) or {}).get('incoterm')


def wrap_before():
    from ..erp import core
    b = core.BEFORE_SAVE
    po = b.get('purchase_order')
    if po and not _done(po):
        def before_po(c, h, lines, user, new, _o=po):
            sid = h.get('supplier')
            if sid:
                order_gates(c, sid, lines)
                for ln in lines:
                    if ln.get('material') and ln.get('price') is None:
                        p, tr, _src = core.purchase_price(c, sid, ln['material'], ln.get('qty') or 0, h.get('order_date'))
                        ln['price'] = p
                        if tr is not None and ln.get('tax_rate') is None:
                            ln['tax_rate'] = tr
            _o(c, h, lines, user, new)
            _default_terms(c, h)
        before_po._pu = True
        b['purchase_order'] = before_po
    for ent, step in (('purchase_receipt', None), ('supplier_return', None), ('ap_invoice', 'invoice')):
        orig = b.get(ent)
        if orig is not None and _done(orig):
            continue

        def mk(e, st, o):
            def fn(c, h, lines, user, new):
                if st and h.get('supplier'):
                    K.check_step(c, h['supplier'], st)
                if o:
                    o(c, h, lines, user, new)
                if not h.get('doc_type'):
                    from . import master
                    h['doc_type'] = master.default_doc_type(c, e)
            fn._pu = True
            return fn
        b[ent] = mk(ent, step, orig)


def wrap_actions():
    from ..crud import ACTIONS
    from ..erp import core, purchase  # noqa: F401  （先登记 ERP 动作再包装）

    def wrap(key, before=None, after=None):
        o = ACTIONS.get(key)
        if o is None or _done(o):
            return

        def fn(c, row, body, user):
            if before:
                before(c, row, body, user)
            res = o(c, row, body, user)
            if after:
                after(c, row, body, user, res)
            return res
        fn._pu = True
        ACTIONS[key] = fn

    def po_check(c, po, body, user):
        K.check_step(c, po['supplier'], 'order')

    def po_approve(c, po, body, user):
        order_gates(c, po['supplier'], core.lines_of(c, 'purchase_order', po['id']))
        K.check_limit(c, user, 'po', K.num(po.get('total')), _tr('采购订单 {c}', c=po['code']))

    def po_cancelled(c, po, body, user, res):
        try:
            from .. import docflow
            docflow.release(c, 'purchase_order', po['id'])
        except Exception:   # noqa: BLE001
            pass

    def req_approve(c, r, body, user):
        p = core.purchase_price(c, r.get('supplier'), r['material'], r.get('qty') or 0)[0] if r.get('material') else 0
        K.check_limit(c, user, 'req', K.num(r.get('qty')) * p, _tr('请购单 {c}', c=r['code']))
    wrap(('purchase_order', 'approve'), before=po_approve)
    wrap(('purchase_order', 'send'), before=po_check)
    wrap(('purchase_order', 'cancel'), after=po_cancelled)
    wrap(('purchase_req', 'approve'), before=req_approve)

    o = ACTIONS.get(('purchase_receipt', 'post'))
    if o is not None and not _done(o):
        def receipt_post(c, r, body, user, _o=o):
            from . import execute
            K.check_step(c, r['supplier'], 'delivery')
            took = execute.tolerance_gate(c, r)
            tok = execute.TOL_ACTIVE.set(took)
            try:
                return _o(c, r, body, user)
            finally:
                execute.TOL_ACTIVE.reset(tok)
        receipt_post._pu = True
        ACTIONS[('purchase_receipt', 'post')] = receipt_post


def wrap_setting():
    """收货已按容差策略检查过时，ERP 自带的“超收比例”检查放行（只在这次调用里，ContextVar）。"""
    from ..erp import core
    if _done(core.setting):
        return
    orig = core.setting

    def setting(c, key, default=None):
        if key == 'erp_over_receive_pct':
            from .execute import TOL_ACTIVE
            if TOL_ACTIVE.get():
                return 1e9
        return orig(c, key, default)
    setting._pu = True
    core.setting = setting


def wrap_finance():
    from ..erp import finance, voucher
    if not _done(finance.pay):
        orig = finance.pay

        def pay(c, side, body, user):
            if side == 'ap' and body.get('supplier'):
                K.check_step(c, int(body['supplier']), 'payment')
            return orig(c, side, body, user)
        pay._pu = True
        finance.pay = pay
    if not _done(voucher._save):
        vo = voucher._save
        ents = {'receipt': 'purchase_receipt', 'supplier_return': 'supplier_return', 'ap_payment': 'ap_payment'}

        def _save(c, key, vdate, stype, scode, summary, lines):
            ent = ents.get(stype)
            if ent and ':' in str(key):
                try:
                    r = db.get(c, ent, int(str(key).rsplit(':', 1)[1]))
                except ValueError:
                    r = None
                if r and r.get('supplier') and 'posting' in K.frozen_steps(c, r['supplier']):
                    return None            # 记账冻结：这张单据先不出凭证（解冻后再生成）
            return vo(c, key, vdate, stype, scode, summary, lines)
        _save._pu = True
        voucher._save = _save


# ───────── 单据转换生成的 ERP 单据：补默认值并重算 ─────────
def fix_doc(c, ent, rid, user=None):
    """按内置 ERP 的保存规则把单据再存一次（ASL / 价格 / 税率 / 到货日期 / 仓库 …），重算金额。"""
    from ..erp import core
    if ent not in core.DOCS:
        return
    h = db.get(c, ent, rid)
    if not h or h.get('status') not in core.EDITABLE.get(ent, ('draft',)):
        return
    lines = [{k: v for k, v in ln.items() if k not in ('created_at', 'updated_at')} for ln in core.lines_of(c, ent, rid)]
    core.save_doc(c, ent, {'lines': lines}, user, rid)


def line_hook(c, entity, rid, user, op):
    """crud.SAVE_HOOKS：单据转换（通用页“下推 / 选单”）建的采购订单行 / 收货行 → 补价格 / 税率 / 到货日期 / 仓库并重算表头。"""
    from datetime import timedelta
    from ..erp import core
    if op != 'create' or entity not in ('po_line', 'receipt_line'):
        return
    ln = db.get(c, entity, rid)
    if entity == 'po_line':
        h = db.get(c, 'purchase_order', ln['purchase_order'])
        if not h or h['status'] != 'draft':
            return
        vals = {}
        if ln.get('price') is None:
            p, tr, _src = core.purchase_price(c, h['supplier'], ln['material'], ln.get('qty') or 0, h.get('order_date'))
            vals['price'] = p
            if tr is not None and ln.get('tax_rate') is None:
                vals['tax_rate'] = tr
        if ln.get('tax_rate') is None and 'tax_rate' not in vals:
            vals['tax_rate'] = core.default_tax(c, 'purchase_order', h)
        if not ln.get('due'):
            it = core.supplier_item(c, h['supplier'], ln['material']) or {}
            vals['due'] = h.get('due') or (core.as_date(h.get('order_date')) or core.today()) + timedelta(days=int(it.get('lead_days') or 7))
        if vals:
            db.update(c, 'po_line', rid, vals, raw=True)
        hv = {}
        if not h.get('plant'):
            p = db.rows(c, 'plant', limit=1)
            hv['plant'] = p[0]['id'] if p else None
        dues = [x['due'] for x in core.lines_of(c, 'purchase_order', h['id']) if x.get('due')]
        if dues:
            hv['due'] = max(dues)
        hd = dict(h)
        _default_terms(c, hd)
        hv.update({k: hd[k] for k in ('doc_type', 'pay_term', 'incoterm') if hd.get(k) != h.get(k)})
        if hv:
            db.update(c, 'purchase_order', h['id'], hv, raw=True)
        core.recalc(c, 'purchase_order', h['id'])
    else:
        h = db.get(c, 'purchase_receipt', ln['purchase_receipt'])
        if not h or h['status'] != 'draft':
            return
        pl = db.get(c, 'po_line', ln['po_line']) if ln.get('po_line') else None
        vals = {}
        if ln.get('price') is None:
            vals['price'] = pl['price'] if pl else core.purchase_price(c, h['supplier'], ln['material'])[0]
        if ln.get('tax_rate') is None:
            vals['tax_rate'] = pl['tax_rate'] if pl and pl.get('tax_rate') is not None else core.default_tax(c, 'purchase_receipt', h)
        if vals:
            db.update(c, 'receipt_line', rid, vals, raw=True)
        if not h.get('warehouse'):
            m = db.get(c, 'material', ln['material']) or {}
            wh = core.wh_of_type(c, {'raw': 'raw', 'aux': 'aux', 'consumable': 'aux', 'semi': 'blank', 'fg': 'fg'}.get(m.get('mtype'), 'raw')) or core.wh_of_type(c, 'raw')
            db.update(c, 'purchase_receipt', h['id'], {'warehouse': wh}, raw=True)
        if not h.get('plant') and h.get('purchase_order'):
            po = db.get(c, 'purchase_order', h['purchase_order']) or {}
            if po.get('plant'):
                db.update(c, 'purchase_receipt', h['id'], {'plant': po['plant']}, raw=True)
        core.recalc(c, 'purchase_receipt', h['id'])


def install():
    wrap_price()
    wrap_before()
    wrap_actions()
    wrap_setting()
    wrap_finance()
