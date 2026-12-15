"""序列号：控制（按单据类型：必录 / 可选 / 跟随 / 不控 × 动作：采集 / 生成 / 校验 / 注销）+ 规则（唯一性范围、校验时点、生成规则、状态机）+ 台账（扩展一件一码 part）。

只对勾选了“序列号管理”（material.sn_ctrl）的物料生效；库存参数“序列号管理启用”关掉或库存组织没启用序列号管理时全部不控。
"""
import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..i18n import _tr
from ..schema import TABLES
from . import common as K, params as P

STATES = {'in': '在库', 'out': '已出库', 'delivered': '已交付客户', 'service': '售后处理中', 'scrapped': '已注销'}


def active(c, m, wh=None) -> bool:
    if not m or not m.get('sn_ctrl') or not P.on(c, 'wm_sn_on'):
        return False
    if wh:
        w = db.get(c, 'warehouse', wh) or {}
        org = db.get(c, 'plant', w['inv_org']) if w.get('inv_org') else None
        if org is not None and org.get('wm_sn_on') is False:
            return False
    return True


def mode(c, ent) -> str:
    k = 'wm_sn_' + ent
    return P.p(c, k) if k in P.PARAMS else 'none'


def allowed(c, a, b) -> bool:
    if a == b:
        return True
    pairs = {tuple(x.split('>', 1)) for x in P.plist(c, 'wm_sn_states') if '>' in x}
    return (a, b) in pairs


def _org(c, wh):
    w = db.get(c, 'warehouse', wh) if wh else None
    return (w or {}).get('inv_org')


def find(c, sn):
    return db.get(c, 'part', sn=sn)


def unique_clash(c, sn, material, wh):
    """按唯一性范围查重：返回冲突的在库序列号（没有冲突 None）。"""
    p = find(c, sn)
    if not p:
        return None
    scope = P.p(c, 'wm_sn_scope')
    if p.get('wm_state') in (None, 'scrapped') and P.on(c, 'wm_sn_reuse'):
        return None
    if scope == 'global':
        return p
    if scope in ('material', 'org_material') and p.get('product') not in (None, material):
        raise HTTPException(409, _tr('序列号 {sn} 已被物料 {m} 使用（序列号台账按一件一码全局登记）', sn=sn, m=K.mat_label(c, p['product'])))
    if scope in ('org', 'org_material') and _org(c, p.get('wm_warehouse')) not in (None, _org(c, wh)):
        return None
    return p


def generate(c, m, n, extra=None):
    rule = P.p(c, 'wm_sn_rule')
    out = []
    for _ in range(int(n)):
        v = K.rule_code(c, rule, 'part', {'product': m['id']}, 'part', 'sn') if rule else None
        if not v:
            v = K.seq_code(c, 'part', 'sn', f"{m.get('code') or 'SN'}-{K.today().strftime('%y%m%d')}-", 4)
        db.insert(c, 'part', {'sn': v, 'product': m['id'], 'status': 'wip', 'wm_state': None, 'born_at': K.now(), 'wm_source': 'make'}, raw=True)
        out.append(v)
    return out


def _count_ok(sns, qty, must):
    q = float(qty or 0)
    if must and abs(len(sns) - q) > 1e-9:
        return False
    return len(sns) <= q + 1e-9


def handle(c, ent, direction, ln, m, qty, wh, loc, lot, ref, extra=None, to_wh=None, to_loc=None, cancel=False, restore=False):
    """单据过账时处理明细的序列号；返回最终的序列号列表（不受控时 None）。"""
    if not active(c, m, wh):
        return None
    md = mode(c, ent)
    if md == 'none':
        return None
    sns = K.split_sns(ln.get('sns') or ln.get('wm_sns'))
    if len(set(sns)) != len(sns):
        raise HTTPException(400, _tr('第 {n} 行序列号有重复', n=ln.get('seq') or ln.get('id')))
    must = md == 'must'
    gen = ent == 'wm_prod_in'
    now, today = K.now(), K.today()
    pt = TABLES['part']
    if direction == 'in':
        if not sns and gen and float(qty).is_integer():
            sns = generate(c, m, int(qty), extra)
        if must and not sns:
            raise HTTPException(400, _tr('{m} 要录序列号（序列号控制：必录），第 {n} 行数量 {q:g}', m=K.mat_label(c, m['id']), n=ln.get('seq') or '', q=float(qty)))
        if not _count_ok(sns, qty, must):
            raise HTTPException(400, _tr('第 {n} 行序列号 {k} 个，和数量 {q:g} 不一致', n=ln.get('seq') or '', k=len(sns), q=float(qty)))
        for sn in sns:
            p = find(c, sn)
            if restore and p:
                _set(c, p, 'in', wh=wh, loc=loc, ref=ref)
                continue
            if p and p.get('wm_state') is None and p.get('product') == m['id']:      # 刚生成 / 生产在制的一件一码：入库
                c.execute(pt.update().where(pt.c.id == p['id']).values(status='fg', wm_state='in', wm_warehouse=wh, wm_location=loc, heat=lot or p.get('heat'),
                                                                       wm_in_date=today, wm_in_doc=ref, wm_fg_lot=(extra or {}).get('fg_lot') or lot,
                                                                       wm_source=p.get('wm_source') or 'make', updated_at=now))
                continue
            clash = unique_clash(c, sn, m['id'], wh)
            if clash and clash.get('wm_state') == 'in':
                raise HTTPException(409, _tr('序列号 {sn} 已在库（{w}），不能重复入库', sn=sn, w=K.code_of(c, 'warehouse', clash.get('wm_warehouse'))))
            if p:
                if not allowed(c, p.get('wm_state') or 'out', 'in'):
                    raise HTTPException(409, _tr('序列号 {sn} 当前“{s}”，不能入库', sn=sn, s=_tr(STATES.get(p.get('wm_state'), p.get('wm_state') or ''))))
                _set(c, p, 'in', wh=wh, loc=loc, ref=ref)
            else:
                src = 'customer' if ent == 'sales_return' else 'make' if ent == 'wm_prod_in' else 'buy'
                if ent == 'sales_return':
                    raise HTTPException(409, _tr('序列号 {sn} 没有出库记录，不能做退货入库', sn=sn))
                db.insert(c, 'part', {'sn': sn, 'product': m['id'], 'status': 'fg', 'heat': lot, 'born_at': now, 'wm_state': 'in', 'wm_warehouse': wh, 'wm_location': loc,
                                      'wm_in_date': today, 'wm_in_doc': ref, 'wm_source': src, 'wm_fg_lot': lot}, raw=True)
        return sns
    if direction == 'out':
        if must and not sns:
            raise HTTPException(400, _tr('{m} 出库要扫序列号（序列号控制：必录）', m=K.mat_label(c, m['id'])))
        if not _count_ok(sns, qty, must):
            raise HTTPException(400, _tr('第 {n} 行序列号 {k} 个，和数量 {q:g} 不一致', n=ln.get('seq') or '', k=len(sns), q=float(qty)))
        to = 'scrapped' if cancel else 'delivered' if ent in ('delivery_order', 'wm_ship_task') else 'out'
        for sn in sns:
            p = find(c, sn)
            if not p or p.get('product') not in (None, m['id']):
                raise HTTPException(409, _tr('序列号 {sn} 不是 {m} 的', sn=sn, m=K.mat_label(c, m['id'])))
            if p.get('wm_state') != 'in' and not cancel:
                raise HTTPException(409, _tr('序列号 {sn} 当前“{s}”，不在库', sn=sn, s=_tr(STATES.get(p.get('wm_state'), p.get('wm_state') or ''))))
            if p.get('wm_warehouse') and wh and p['wm_warehouse'] != wh and not cancel:
                raise HTTPException(409, _tr('序列号 {sn} 在 {w}，不在出库仓库', sn=sn, w=K.code_of(c, 'warehouse', p['wm_warehouse'])))
            if not allowed(c, p.get('wm_state') or 'in', to):
                raise HTTPException(409, _tr('序列号 {sn} 不能从“{a}”变为“{b}”（序列号规则 › 状态机）', sn=sn, a=_tr(STATES.get(p.get('wm_state'), '')), b=_tr(STATES[to])))
            _set(c, p, to, ref=ref, customer=(extra or {}).get('customer'))
        return sns
    if direction == 'move':
        for sn in sns:
            p = find(c, sn)
            if not p or p.get('wm_state') != 'in':
                raise HTTPException(409, _tr('序列号 {sn} 不在库', sn=sn))
            c.execute(pt.update().where(pt.c.id == p['id']).values(wm_warehouse=to_wh or wh, wm_location=to_loc, updated_at=now))
        return sns
    return sns


def _set(c, p, state, wh=None, loc=None, ref='', customer=None):
    pt = TABLES['part']
    vals = {'wm_state': state, 'updated_at': K.now()}
    if state == 'in':
        vals.update({'status': 'fg', 'wm_warehouse': wh, 'wm_location': loc, 'wm_in_date': K.today(), 'wm_in_doc': ref})
    elif state in ('out', 'delivered'):
        vals.update({'status': 'shipped', 'wm_out_doc': ref, 'wm_out_date': K.today(), 'wm_location': None})
        if customer:
            vals['wm_customer'] = customer
        if state == 'delivered' and not p.get('wm_warranty'):
            vals['wm_warranty'] = K.add_days(K.today(), 365)
    elif state == 'scrapped':
        vals.update({'status': 'scrap', 'wm_out_doc': ref, 'wm_out_date': K.today()})
    c.execute(pt.update().where(pt.c.id == p['id']).values(**vals))


def check_line(c, ent, ln):
    """校验时点 = 保存明细时：保存就查重复 / 个数 / 在库（过账时还会再查一遍）。"""
    if P.p(c, 'wm_sn_check_at') != 'save' or not ln.get('sns'):
        return
    m = K.mat(c, ln.get('material'))
    if not active(c, m):
        return
    sns = K.split_sns(ln['sns'])
    if len(set(sns)) != len(sns):
        raise HTTPException(400, _tr('序列号有重复'))
    if not _count_ok(sns, ln.get('qty'), False):
        raise HTTPException(400, _tr('序列号个数多于数量'))
