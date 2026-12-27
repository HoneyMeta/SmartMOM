"""物料与工艺：物料 / 产品分类（层级、末级、挂接数量）、制造 BOM（抬头 + 明细、版本状态、生效 / 失效、复制新版本、版本比较，生效版本同步到 bom
供 MRP / 齐套 / 用料清单使用）、物料替代方案（优先级 / 比例 / 混用 按库存分配）、标准工时库（从工艺路线生成、单件标准工时）。

  GET  /api/mdm/mbom/compare?a=&b=                 两个 BOM 版本的差异（新增 / 删除 / 用量或属性变化）
  GET  /api/mdm/substitute?material=&qty=&product=&day=   按替代方案分配：主料 / 替代料各用多少（看库存）
  POST /api/mdm/tool/std_time/from_route           从工艺路线生成 / 刷新标准工时（来源 = 工艺路线的只读）
  POST /api/mdm/tool/mbom/from_bom                 把还没有制造 BOM 的产品现有 BOM 建成 V1（生效）
"""
from ..i18n import _tr
import re
from collections import defaultdict

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException

from .. import db, perms
from ..crud import action, label_of
from ..schema import TABLES
from .common import quiet, acted, count, counter, deleted, fnum, need, saved, to_date, today, tool, tree_saved

router = APIRouter()

# ───────────────────────── 分类 ─────────────────────────
tree_saved('material_category', leaf_field='is_leaf')
counter('material_category', 'items_n', 'material', 'category')


@saved('material_category')
def _cat_count(c, rid, user, op):
    r = db.get(c, 'material_category', rid)
    mt = TABLES['material']
    n = count(c, 'material', (mt.c.product_category == rid) if r.get('kind') == 'product' else (mt.c.category == rid))
    quiet(c, 'material_category', rid, {'items_n': n})


@saved('material')
def _mat_saved(c, rid, user, op):
    m = db.get(c, 'material', rid)
    for f in ('category', 'product_category'):
        if m.get(f):
            cat = db.get(c, 'material_category', m[f])
            if cat:
                mt = TABLES['material']
                quiet(c, 'material_category', cat['id'], {'items_n': count(c, 'material', mt.c[f] == cat['id'])})
    if m.get('can_sell') is False and m.get('mtype') == 'fg' and op == 'create':
        quiet(c, 'material', rid, {'can_sell': True})


# ───────────────────────── 制造 BOM ─────────────────────────
counter('mbom', 'lines_n', 'mbom_line', 'mbom')


@saved('mbom')
def _mbom_saved(c, rid, user, op):
    b = db.get(c, 'mbom', rid)
    need(fnum(b.get('base_qty'), 0) > 0, _tr('基准数量要大于 0'))
    a, z = to_date(b.get('valid_from')), to_date(b.get('valid_to'))
    need(not (a and z) or z >= a, _tr('失效日期不能早于生效日期'))
    t = TABLES['mbom']
    dup = c.execute(sa.select(t.c.id).where((t.c.product == b['product']) & (t.c.version == b['version']) & (t.c.usage == b['usage'])
                                            & (sa.func.coalesce(t.c.plant, 0) == (b.get('plant') or 0)) & (t.c.id != rid)).limit(1)).first()
    need(dup is None, _tr('这个产品已经有版本 {v} 了', v=b['version']))
    if not b.get('base_unit'):
        quiet(c, 'mbom', rid, {'base_unit': (db.get(c, 'material', b['product']) or {}).get('unit')})


@saved('mbom_line')
def _mbom_line_saved(c, rid, user, op):
    ln = db.get(c, 'mbom_line', rid)
    b = db.get(c, 'mbom', ln['mbom'])
    need(ln['component'] != b['product'], _tr('子件不能是产品自己'))
    need(fnum(ln.get('qty'), 0) > 0, _tr('用量要大于 0'))
    if not ln.get('unit'):
        quiet(c, 'mbom_line', rid, {'unit': (db.get(c, 'material', ln['component']) or {}).get('unit')})
    if ln.get('per_qty') is None:
        quiet(c, 'mbom_line', rid, {'per_qty': 1})
    need(fnum(ln.get('per_qty'), 1) > 0, _tr('基数要大于 0'))
    if ln.get('seq') is None:          # 行号不填：接着最大的往后排 10
        lt = TABLES['mbom_line']
        mx = c.execute(sa.select(sa.func.max(lt.c.seq)).where((lt.c.mbom == ln['mbom']) & (lt.c.id != rid))).scalar() or 0
        quiet(c, 'mbom_line', rid, {'seq': mx + 10})
        ln['seq'] = mx + 10
    moved = c.info.get('mbom_line_keys') or set()
    if op == 'create' or rid in moved:          # 修改时只在动了行号 / 子件 / 工序 / 有效期时检查：以前导入的重复行改别的字段照常能保存
        moved.discard(rid)
        _line_unique(c, ln)
    if _synced(b):
        sync_bom(c, b['id'])


def _overlap(a, b) -> bool:
    """两行的有效期有没有重叠（空 = 不限）：按日期先后换料的两行（旧料用到某天、新料从那天起）不算重复。"""
    a0, a1, b0, b1 = (to_date(x) for x in (a.get('valid_from'), a.get('valid_to'), b.get('valid_from'), b.get('valid_to')))
    return not ((a1 and b0 and a1 < b0) or (b1 and a0 and b1 < a0))


def _line_unique(c, ln):
    """同一个制造 BOM 里：行号不能重复；同一子件分到同一道工序（都没分工序也算同一道）只能有一行，数量合在一行里填——
    拆成两行领料会乱。同一子件用在不同工序可以各建一行（装桌板 4 颗螺丝、装桌腿 8 颗）。"""
    others = [o for o in _lines(c, ln['mbom']) if o['id'] != ln['id']]
    if ln.get('seq') is not None:
        d = next((o for o in others if o['seq'] == ln['seq']), None)
        need(d is None, _tr('行号 {n} 在这个 BOM 里已经有了', n=ln['seq']))
    for o in others:
        if o['component'] == ln['component'] and (o.get('process') or None) == (ln.get('process') or None) and _overlap(o, ln):
            m = db.get(c, 'material', ln['component']) or {}
            p = db.get(c, 'process', ln['process']) if ln.get('process') else None
            where = _tr('工序 {p}', p=label_of(p)) if p else _tr('未分配工序')
            raise HTTPException(400, _tr('子件 {m}（{w}）在行号 {n} 已经有了：同一子件分到同一道工序只能有一行，用量合在一行里填',
                                         m=label_of(m) if m else ln['component'], w=where, n=o['seq']))


@deleted('mbom_line')
def _mbom_line_deleted(c, row):
    """生效版本删明细行：bom 里那份跟着去掉，否则 MRP / 领料还按删掉的行算，制造 BOM 也因为“还被引用”删不掉。"""
    b = db.get(c, 'mbom', row['mbom']) if row.get('mbom') else None
    if b and _synced(b):
        sync_bom(c, b['id'])


LINE_KEYS = ('seq', 'component', 'process', 'valid_from', 'valid_to')


def base_changed(c, entity, cur, data, user):
    """crud.BEFORE_UPDATE：生效版本改了抬头的基准数量，按新的基准数量重新同步（不大于 0 的由 _mbom_saved 拦下，整个事务回滚）。
    BOM 明细行改了行号 / 子件 / 工序 / 有效期：记下来，保存后查重（_mbom_line_saved）。"""
    if entity == 'mbom_line':
        moved = c.info.setdefault('mbom_line_keys', set())          # c.info 跟着连接回连接池：没动这几个字段时去掉上次失败的请求可能留下的标记
        hit = any(k in data and str(db.jsonable(data[k]) or '') != str(db.jsonable(cur.get(k)) or '') for k in LINE_KEYS)
        (moved.add if hit else moved.discard)(cur['id'])
        return
    if entity == 'mbom' and 'base_qty' in data and _synced(cur):
        new = fnum(data['base_qty'], 0)
        if new > 0 and new != fnum(cur.get('base_qty'), 1):
            sync_bom(c, cur['id'], base=new)


def _synced(b) -> bool:
    """只有生效的生产版本同步到 bom；成本 / 计划 / 维修用途的版本不动生产用的那份。"""
    return b.get('vstatus') == 'active' and (b.get('usage') or 'prod') == 'prod'


def line_usage(ln, base=1) -> float:
    """每 1 个产品的用量 = 明细用量 ÷ 明细基数 ÷ 抬头基准数量（25.63 kg / 1000 个 → 0.02563）。"""
    return round(fnum(ln.get('qty'), 0) / (fnum(ln.get('per_qty'), 1) or 1) / (fnum(base, 1) or 1), 8)


def _lines(c, mid):
    return db.rows(c, 'mbom_line', mbom=mid, order=TABLES['mbom_line'].c.seq)


def sync_bom(c, mid, base=None) -> int:
    """生效版本 → bom（MRP / 齐套 / 用料清单读的那张表）：这个产品的 BOM 行换成本版本的明细（用量 = 明细用量 ÷ 基数 ÷ 基准数量）。"""
    b = db.get(c, 'mbom', mid)
    bt = TABLES['bom']
    c.execute(bt.delete().where(bt.c.product == b['product']))
    base = base or fnum(b.get('base_qty'), 1) or 1
    n = 0
    d0 = today()
    for ln in _lines(c, mid):
        a, z = to_date(ln.get('valid_from')), to_date(ln.get('valid_to'))
        if (a and a > d0) or (z and z < d0):
            continue
        db.insert(c, 'bom', {'product': b['product'], 'component': ln['component'], 'qty': line_usage(ln, base), 'unit': ln.get('unit'),
                             'remark': f"{b['code']} {b['version']}#{ln.get('seq') or ''}", 'mbom': mid, 'loss_pct': ln.get('loss_pct')}, raw=True)
        n += 1
    db.update(c, 'mbom', mid, {'sync_status': 'ok'}, raw=True)
    return n


@action('mbom', 'activate')
def _activate(c, b, body, user):
    need(b['vstatus'] in ('draft', 'inactive'), _tr('只有草稿 / 失效的版本可以生效'))
    need(_lines(c, b['id']), _tr('还没有 BOM 明细行'))
    t = TABLES['mbom']
    old = db.rows(c, 'mbom', (t.c.product == b['product']) & (t.c.usage == b['usage']) & (t.c.vstatus == 'active') & (t.c.id != b['id']))
    for o in old:
        db.update(c, 'mbom', o['id'], {'vstatus': 'inactive', 'valid_to': o.get('valid_to') or today()}, raw=True)
    db.update(c, 'mbom', b['id'], {'vstatus': 'active', 'valid_from': b.get('valid_from') or today()}, raw=True)
    n = sync_bom(c, b['id']) if b.get('usage') == 'prod' else 0
    return {'msg': _tr('版本 {v} 已生效（{n} 行同步到 BOM），旧版本 {o} 个已失效', v=b['version'], n=n, o=len(old))}


@action('mbom', 'deactivate')
def _deactivate(c, b, body, user):
    need(b['vstatus'] == 'active', _tr('只有生效的版本可以失效'))
    db.update(c, 'mbom', b['id'], {'vstatus': 'inactive', 'valid_to': today()}, raw=True)
    if b.get('usage') == 'prod':
        bt = TABLES['bom']
        c.execute(bt.delete().where(bt.c.mbom == b['id']))
    return {'msg': _tr('已失效')}


def bump_version(v: str) -> str:
    """版本号加一：V2 → V3，V2.10 → V2.11（小版本只加小号），A → B；认不出的返回空。"""
    m = re.fullmatch(r'([A-Za-z]*)(\d+)(?:\.(\d+))?', (v or '').strip())
    if m:
        p, major, minor = m.group(1), int(m.group(2)), m.group(3)
        return f'{p}{major}.{int(minor) + 1}' if minor is not None else f'{p}{major + 1}'
    if re.fullmatch(r'[A-Ya-y]', (v or '').strip()):
        return chr(ord(v.strip()) + 1)
    return ''


def _versions(c, product, usage, plant=None):
    return {(r['version'] or '').strip().upper(): r for r in db.rows(c, 'mbom', product=product, usage=usage) if (r.get('plant') or 0) == (plant or 0)}


def _next_version(c, product, usage, src='', plant=None):
    """没填版本号时：从复制的版本往上加一（V2 → V3）；那个号已经有了，就接在同一产品 / 用途的最大大版本后面。"""
    have = _versions(c, product, usage, plant)
    nxt = bump_version(src)
    if nxt and nxt.upper() not in have:
        return nxt
    nums = [int(m.group(1)) for v in have if (m := re.fullmatch(r'V(\d+)(?:\.\d+)?', v))]
    n = (max(nums) + 1) if nums else len(have) + 1
    while f'V{n}' in have:
        n += 1
    return f'V{n}'


@action('mbom', 'copy')
def _copy(c, b, body, user):
    """复制为新版本：版本号可以自己填（V2.1 这样的小版本也行），不填按 _next_version 取；同一产品、同一用途里版本号不能重复。"""
    v = (body.get('version') or '').strip()[:40] or _next_version(c, b['product'], b['usage'], b['version'], b.get('plant'))
    old = _versions(c, b['product'], b['usage'], b.get('plant')).get(v.upper())
    if old:
        raise HTTPException(400, _tr('版本 {v} 已经有了（{code}），请换一个版本号', v=v, code=old['code']))
    row = {k: b[k] for k in ('product', 'plant', 'base_qty', 'lot_min', 'lot_max', 'usage', 'ebom', 'route', 'btype', 'base_unit', 'md_dept', 'md_owner')}
    nid = db.insert(c, 'mbom', {**row, 'version': v, 'vstatus': 'draft', 'alt_version': b['version'], 'md_status': 'draft', 'md_version': 1})
    for ln in _lines(c, b['id']):
        db.insert(c, 'mbom_line', {k: ln[k] for k in ('seq', 'component', 'qty', 'per_qty', 'unit', 'loss_pct', 'supply', 'backflush_at', 'sub_plan', 'valid_from', 'valid_to',
                                                       'phantom', 'process')} | {'mbom': nid}, raw=True)
    db.update(c, 'mbom', nid, {'lines_n': count(c, 'mbom_line', TABLES['mbom_line'].c.mbom == nid)}, raw=True)
    return {'msg': _tr('已复制为新版本 {v}（草稿）', v=v), 'id': nid}


def compare(c, a_id, b_id) -> dict:
    a, b = db.get(c, 'mbom', a_id), db.get(c, 'mbom', b_id)
    need(a and b, _tr('BOM 版本不存在'), 404)
    keys = ('qty', 'per_qty', 'unit', 'loss_pct', 'supply', 'backflush_at', 'sub_plan', 'phantom', 'process')

    def idx(mid):
        out = {}
        for ln in _lines(c, mid):
            out.setdefault(ln['component'], ln)
        return out
    la, lb = idx(a_id), idx(b_id)
    mats = {m['id']: m for m in db.rows(c, 'material', TABLES['material'].c.id.in_(set(la) | set(lb)))} if (la or lb) else {}
    rows = []
    for mid in sorted(set(la) | set(lb), key=lambda x: (mats.get(x) or {}).get('code') or ''):
        x, y = la.get(mid), lb.get(mid)
        kind = 'added' if not x else 'removed' if not y else ('changed' if any((x.get(k) or None) != (y.get(k) or None) for k in keys) else 'same')
        rows.append({'component': label_of(mats[mid]) if mid in mats else f'#{mid}', 'kind': kind, 'a': {k: (x or {}).get(k) for k in keys} if x else None,
                     'b': {k: (y or {}).get(k) for k in keys} if y else None,
                     'changes': [k for k in keys if x and y and (x.get(k) or None) != (y.get(k) or None)]})
    head = [k for k in ('base_qty', 'route', 'lot_min', 'lot_max', 'btype') if (a.get(k) or None) != (b.get(k) or None)]
    return {'a': {'code': a['code'], 'version': a['version'], 'vstatus': a['vstatus']}, 'b': {'code': b['code'], 'version': b['version'], 'vstatus': b['vstatus']},
            'header_changes': head, 'rows': rows, 'summary': {k: sum(1 for r in rows if r['kind'] == k) for k in ('added', 'removed', 'changed', 'same')}}


@action('mbom', 'compare')
def _compare_act(c, b, body, user):
    other = body.get('other')
    if not other:
        t = TABLES['mbom']
        o = c.execute(sa.select(t.c.id).where((t.c.product == b['product']) & (t.c.id != b['id'])).order_by(t.c.id.desc()).limit(1)).first()
        need(o, _tr('这个产品只有一个版本，没有可比较的'))
        other = o.id
    r = compare(c, int(other), b['id'])
    s = r['summary']
    return {'msg': _tr('{a} → {b}：新增 {x}、删除 {y}、变化 {z}', a=r['a']['version'], b=r['b']['version'], x=s['added'], y=s['removed'], z=s['changed']),
            'compare': r, 'open': f"/mdm/bom-compare?a={other}&b={b['id']}"}


@router.get('/api/mdm/mbom/compare')
def api_compare(a: int, b: int, user=Depends(perms.require('mdm.mbom.read'))):
    with db.engine.connect() as c:
        return compare(c, a, b)


def _from_bom_c(c) -> int:
    """把 bom 表里还没有制造 BOM 的产品，建成 V1（生效）。"""
    made = 0
    bt = TABLES['bom']
    have = {r.product for r in c.execute(sa.select(TABLES['mbom'].c.product)).all()}
    by = defaultdict(list)
    for r in db.rows(c, 'bom', order=bt.c.id):
        if r['product'] not in have:
            by[r['product']].append(r)
    for pid, lines in by.items():
        mid = db.insert(c, 'mbom', {'product': pid, 'base_qty': 1, 'version': 'V1', 'vstatus': 'active', 'usage': 'prod', 'btype': 'std', 'valid_from': today(),
                                    'md_status': 'published', 'md_source': 'mes', 'md_version': 1, 'sync_status': 'ok',
                                    'base_unit': (db.get(c, 'material', pid) or {}).get('unit')})
        for i, r in enumerate(lines, 1):
            db.insert(c, 'mbom_line', {'mbom': mid, 'seq': i * 10, 'component': r['component'], 'qty': r['qty'], 'per_qty': 1, 'unit': r.get('unit'), 'supply': 'pick'}, raw=True)
            db.update(c, 'bom', r['id'], {'mbom': mid}, raw=True)
        db.update(c, 'mbom', mid, {'lines_n': len(lines)}, raw=True)
        made += 1
    return made


@tool('mbom', 'from_bom', '从现有 BOM 建版本')
def _from_bom(body, user):
    with db.engine.begin() as c:
        made = _from_bom_c(c)
    return {'msg': _tr('已为 {n} 个产品建了制造 BOM V1', n=made)}


@tool('material', 'sync_plm', '同步 PLM')
def _mat_plm(body, user):
    from . import dist
    return dist.sync_from_erp('material', user, system='PLM')


@tool('mbom', 'sync_plm', '同步 PLM')
def _mbom_plm(body, user):
    from . import dist
    return dist.sync_from_erp('mbom', user, system='PLM')


# ───────────────────────── 物料替代方案 ─────────────────────────
counter('sub_plan', 'items_n', 'sub_plan_item', 'plan')


@saved('sub_plan')
def _plan_saved(c, rid, user, op):
    p = db.get(c, 'sub_plan', rid)
    need(p.get('scope') != 'product' or p.get('product'), _tr('适用范围是"指定产品"时要选适用产品'))
    refs = db.rows(c, 'mbom_line', sub_plan=rid)
    txt = ', '.join(f"{(db.get(c, 'mbom', x['mbom']) or {}).get('code', '')}#{x.get('seq') or ''}" for x in refs[:20])
    quiet(c, 'sub_plan', rid, {'bom_lines': txt})


@saved('sub_plan_item')
def _plan_item_saved(c, rid, user, op):
    it = db.get(c, 'sub_plan_item', rid)
    p = db.get(c, 'sub_plan', it['plan'])
    need(it['material'] != p['main'], _tr('替代料不能和主料相同'))
    need(fnum(it.get('ratio'), 1) > 0, _tr('替代比例要大于 0'))


@saved('mbom_line')
def _line_plan(c, rid, user, op):
    ln = db.get(c, 'mbom_line', rid)
    if ln.get('sub_plan'):
        p = db.get(c, 'sub_plan', ln['sub_plan'])
        need(p and p['main'] == ln['component'], _tr('替代料组的主料要和这一行的子件相同'))
        _plan_saved(c, ln['sub_plan'], user, 'update')


def plans_for(c, material, product=None, day=None):
    d = to_date(day) or today()
    out = []
    for p in db.rows(c, 'sub_plan', main=material):
        if (p.get('md_status') or 'published') not in ('published', 'review'):
            continue
        if p.get('scope') == 'product' and product and p.get('product') != product:
            continue
        if p.get('scope') == 'product' and not product:
            continue
        a, z = to_date(p.get('md_from')), to_date(p.get('md_to'))
        if (a and a > d) or (z and z < d):
            continue
        items = [i for i in db.rows(c, 'sub_plan_item', plan=p['id'], order=TABLES['sub_plan_item'].c.priority)
                 if not ((to_date(i.get('valid_from')) and to_date(i['valid_from']) > d) or (to_date(i.get('valid_to')) and to_date(i['valid_to']) < d))]
        if items:
            out.append({**p, 'items': items})
    return out


def _stock(c, material):
    st = TABLES['stock']
    return float(c.execute(sa.select(sa.func.coalesce(sa.func.sum(st.c.qty), 0)).where(st.c.material == material)).scalar() or 0)


def allocate(c, material, qty, product=None, day=None, stock=None) -> dict:
    """按替代方案分配需求量（主料的单位）：
    按优先级 = 先用主料库存，不够再按优先级用替代料（替代料数量 = 主料数量 × 比例），还不够的算主料缺口；
    按比例 = 按"使用概率%"把需求拆给主料和替代料（主料占 100 − 替代合计）；
    混用 = 同按优先级，但替代料按概率封顶。stock：{物料 id: 可用量}，不给就取库存表。"""
    qty = fnum(qty)
    plans = plans_for(c, material, product, day)
    st = dict(stock or {})

    def avail(m):
        if m not in st:
            st[m] = _stock(c, m)
        return max(0.0, st[m])
    main = db.get(c, 'material', material)
    lines = []
    if not plans:
        have = avail(material)
        lines.append({'material': material, 'label': label_of(main), 'role': 'main', 'qty': qty, 'from_stock': min(have, qty), 'short': max(0.0, qty - have)})
        return {'plan': None, 'strategy': None, 'lines': lines, 'short': max(0.0, qty - have)}
    p = plans[0]
    items = p['items']
    mats = {m['id']: m for m in db.rows(c, 'material', TABLES['material'].c.id.in_([i['material'] for i in items] + [material]))}
    if p['strategy'] == 'ratio':
        sub_pct = sum(fnum(i.get('prob_pct')) for i in items)
        need(sub_pct <= 100, _tr('替代料使用概率合计超过 100%'))
        parts = [(material, 1.0, (100 - sub_pct) / 100, 'main')] + [(i['material'], fnum(i.get('ratio'), 1), fnum(i.get('prob_pct')) / 100, 'sub') for i in items]
        short = 0.0
        for m, ratio, share, role in parts:
            if share <= 0:
                continue
            q_main = qty * share
            q = q_main * ratio
            have = avail(m)
            lines.append({'material': m, 'label': label_of(mats.get(m) or {'id': m}), 'role': role, 'main_qty': round(q_main, 4), 'qty': round(q, 4),
                          'from_stock': round(min(have, q), 4), 'short': round(max(0.0, q - have), 4)})
            short += max(0.0, q - have) / ratio
        return {'plan': p['code'], 'strategy': p['strategy'], 'lines': lines, 'short': round(short, 4)}
    left = qty
    use_main = min(avail(material), left)
    lines.append({'material': material, 'label': label_of(main), 'role': 'main', 'main_qty': round(use_main, 4), 'qty': round(use_main, 4), 'from_stock': round(use_main, 4),
                  'short': 0.0})
    left -= use_main
    for i in items:
        if left <= 1e-9:
            break
        ratio = fnum(i.get('ratio'), 1)
        cap_main = left if p['strategy'] == 'priority' or not i.get('prob_pct') else min(left, qty * fnum(i['prob_pct']) / 100)
        have_main = avail(i['material']) / ratio
        take = min(cap_main, have_main)
        if take <= 0:
            continue
        lines.append({'material': i['material'], 'label': label_of(mats.get(i['material']) or {'id': i['material']}), 'role': 'sub', 'priority': i['priority'],
                      'main_qty': round(take, 4), 'qty': round(take * ratio, 4), 'from_stock': round(take * ratio, 4), 'short': 0.0})
        left -= take
    if left > 1e-9:
        lines[0]['qty'] = round(lines[0]['qty'] + left, 4)
        lines[0]['main_qty'] = round(lines[0]['main_qty'] + left, 4)
        lines[0]['short'] = round(left, 4)
    return {'plan': p['code'], 'strategy': p['strategy'], 'lines': lines, 'short': round(max(0.0, left), 4)}


@router.get('/api/mdm/substitute')
def api_substitute(material: int, qty: float = 1, product: int | None = None, day: str = '', user=Depends(perms.require('mdm.sub_plan.read'))):
    with db.engine.connect() as c:
        return allocate(c, material, qty, product, day or None)


@acted('wo_bom', 'substitute')
def _wo_bom_sub(c, row, body, user, res):
    """生产执行的用料清单"替代"：主料配了替代方案时，只能选方案里的替代料（拦下来回滚）。"""
    r = db.get(c, 'wo_bom', row['id'])
    if not r.get('substitute'):
        return
    wo = db.get(c, 'work_order', r['work_order'])
    plans = plans_for(c, r['material'], (wo or {}).get('product'))
    if not plans:
        return
    ok = {i['material']: i for p in plans for i in p['items']}
    if r['substitute'] not in ok:
        raise HTTPException(400, _tr('物料替代方案 {p} 里没有这个替代料', p=plans[0]['code']))
    ratio = fnum(ok[r['substitute']].get('ratio'), 1)
    if ratio != 1:
        db.update(c, 'wo_bom', r['id'], {'remark': _tr('替代料（方案 {p}，1 : {r}）', p=plans[0]['code'], r=ratio)}, raw=True)


@tool('sub_plan', 'sync_plm', '同步 PLM')
def _sub_plm(body, user):
    from . import dist
    return dist.sync_from_erp('sub_plan', user, system='PLM')


# ───────────────────────── 标准工时 ─────────────────────────
def std_seconds(r) -> float:
    base = fnum(r.get('base_qty'), 1) or 1
    per = fnum(r.get('run_s')) / base if r.get('basis') != 'batch' else fnum(r.get('run_s')) / base
    return round(per * (fnum(r.get('rating'), 1) or 1) * (1 + fnum(r.get('allow_pct')) / 100), 3)


@saved('std_time')
def _std_saved(c, rid, user, op):
    r = db.get(c, 'std_time', rid)
    need(fnum(r.get('base_qty'), 1) > 0, _tr('基准数量要大于 0'))
    quiet(c, 'std_time', rid, {'std_s': std_seconds(r)})


def std_for(c, product, process) -> float | None:
    """取数口径（工艺与日历 › 标准工时取数口径）：标准工时库优先时先找标准工时，没有再用工艺路线节拍。"""
    from . import settings
    basis = settings.get(c, 'cal.std_time_basis')
    if basis != 'route':
        r = db.get(c, 'std_time', material=product, process=process)
        if r and r.get('std_s'):
            return float(r['std_s'])
    rt = TABLES['route']
    route = db.get(c, 'route', product=product, status='active')
    if route:
        st = db.get(c, 'route_step', route=route['id'], process=process)
        if st and st.get('std_cycle_s'):
            return float(st['std_cycle_s'])
    _ = rt
    return None


def from_routes(c, user=None) -> dict:
    made = upd = 0
    for rt in db.rows(c, 'route', status='active'):
        for st in db.rows(c, 'route_step', route=rt['id'], order=TABLES['route_step'].c.seq):
            if not st.get('std_cycle_s'):
                continue
            code = f"ST-{rt['code']}-{st['seq']}"[:60]
            proc = db.get(c, 'process', st['process'])
            row = {'name': f"{rt['name']} · {(proc or {}).get('name') or ''}"[:190], 'material': rt.get('product'), 'process': st['process'],
                   'work_center': st.get('work_center'), 'run_s': st['std_cycle_s'], 'base_qty': 1, 'tsource': 'route', 'route_ref': f"{rt['code']} {rt.get('version') or ''}#{st['seq']}"}
            cur = db.get(c, 'std_time', code=code)
            if cur:
                if any((cur.get(k) or None) != (v or None) for k, v in row.items()):
                    db.update(c, 'std_time', cur['id'], row, raw=True)
                    _std_saved(c, cur['id'], user, 'update')
                    upd += 1
            else:
                rid = db.insert(c, 'std_time', {**row, 'code': code, 'basis': 'piece', 'rating': 1, 'allow_pct': 0, 'md_status': 'published', 'md_source': 'plm',
                                                'md_version': 1}, raw=True)
                _std_saved(c, rid, user, 'create')
                made += 1
    return {'created': made, 'updated': upd}


@tool('std_time', 'from_route', '同步 PLM（从工艺路线生成）')
def _std_tool(body, user):
    with db.engine.begin() as c:
        r = from_routes(c, user)
    return {'msg': _tr('标准工时：新增 {a}、更新 {b}（来源 = 工艺路线，只读）', a=r['created'], b=r['updated']), **r}


def guard(entity, op, body, user, row):
    """crud.GUARDS：来源 = 工艺路线的标准工时只读（加工 / 基准数量 / 工序 / 物料改不了，改工艺路线后再同步）。"""
    if entity != 'std_time' or op != 'update' or not row or row.get('tsource') != 'route' or user is None:
        return None
    try:
        new = db.coerce('std_time', {k: v for k, v in (body or {}).items() if k in ('run_s', 'base_qty', 'process', 'material')})
    except ValueError:
        return None
    if any((new[k] or None) != (row.get(k) or None) for k in new):
        raise HTTPException(400, _tr('来源是工艺路线的标准工时只读：请改工艺路线后"同步 PLM"'))
    return None
