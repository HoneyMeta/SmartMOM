"""报表管理：基础平台的查询（都是在已有台账上取数的只读视图，没有新表）。一个通用页面 /bp/q/<键>（web/src/pages/BpQuery.vue）显示，
接口 GET /api/bp/q/<键>?<筛选>&page=&size=、导出 GET /api/bp/q/<键>.csv。

  doc_log       单据日志查询          审计日志里的单据动作（提交 / 审核 / 退单 / 关单 / 投产 …）
  mat_log       物料日志查询          出入库流水按 物料 + 批次 算出事件前 / 后数量
  out_doc       出库单查询            出库流水按单据汇总（所有出库类单据一处查）
  wo_prep_mat   工单备料查询          工单用料清单：需求 / 已领 / 已消耗 / 待领
  wo_prep_sum   工单备料汇总查询      多张工单按物料汇总待领量和可用库存
  wo_prep_merge 合并工单备料汇总查询  同上，“不合并物料”按工单分开列
  wo_loss       工单物料损耗查询      实领（领 − 退）对比标准用量（BOM × 完工 + 报废）
  vstock        物料虚拟库存查询      线边虚拟库存 = 已领 − 已消耗（按工单 / 物料）
  vstock_txn    虚拟库存交易查询      领料 / 退料到线边的交易
  exc_doc       异常单查询            安灯 / 异常单：类型、异常信息、层级、响应 / 解除用时
  exc_sum       异常单汇总查询        按异常类型汇总：次数、未解除、平均响应 / 解除分钟、超时次数
  sop           产品作业指导书查询    按产品查作业指导书（知识库 ESOP + 受控文件）
  spc_samples   项目样本数据查询      SPC 样本 + 检验记录里带特性代码的测量值
"""
import csv
import io
from collections import defaultdict
from datetime import datetime, timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db, perms
from ..crud import label_of
from ..i18n import _tr
from ..schema import BY_NAME, TABLES

QUERIES: dict = {}


def q(key, title, perm, cols, filters=()):
    """登记一个查询：cols = [(键, 中文名, 类型 str|num|int|dt|date|bool)]，filters = [(键, 中文名, 类型 text|date_from|date_to|ref:<实体>|enum, 选项)]。"""
    def deco(fn):
        QUERIES[key] = {'title': title, 'perm': perm, 'cols': cols, 'filters': list(filters), 'fn': fn}
        return fn
    return deco


DATE = [('from', '开始日期', 'date_from'), ('to', '结束日期', 'date_to')]


def _rng(p, col):
    conds = []
    if p.get('from'):
        conds.append(col >= datetime.fromisoformat(str(p['from'])[:10]))
    if p.get('to'):
        conds.append(col < datetime.fromisoformat(str(p['to'])[:10]) + timedelta(days=1))
    return conds


def _labels(c, ent, ids):
    ids = {i for i in ids if i}
    if not ids:
        return {}
    t = TABLES[ent]
    return {r['id']: label_of(dict(r)) for r in c.execute(sa.select(t).where(t.c.id.in_(ids))).mappings()}


def _int(v):
    try:
        return int(v) if v not in (None, '') else None
    except (TypeError, ValueError):
        return None


# ───────────────────────── 单据 / 物料日志 ─────────────────────────
@q('doc_log', '单据日志查询', 'system.audit.view',
   [('time', '时间', 'dt'), ('user', '用户', 'str'), ('doc', '单据类型', 'str'), ('code', '单据', 'str'), ('action', '操作', 'str'), ('source', '来源', 'str')],
   DATE + [('entity', '单据类型（实体名）', 'text'), ('user', '用户', 'text'), ('kw', '单号', 'text')])
def _doc_log(c, p):
    from ..schema import audit_t as t
    conds = [t.c.entity.isnot(None), t.c.action.notin_(('create', 'update', 'delete', 'login', 'logout', 'read', 'export'))] + _rng(p, t.c.time)
    if p.get('entity'):
        conds.append(t.c.entity == p['entity'])
    if p.get('user'):
        conds.append(t.c.user == p['user'])
    rows = [dict(r) for r in c.execute(sa.select(t.c.time, t.c.user, t.c.entity, t.c.entity_id, t.c.action, t.c.detail, t.c.source).where(*conds)
                                        .order_by(t.c.time.desc()).limit(2000)).mappings()]
    by = defaultdict(set)
    for r in rows:
        if r['entity'] in TABLES:
            by[r['entity']].add(r['entity_id'])
    labs = {e: _labels(c, e, ids) for e, ids in by.items()}
    out = []
    for r in rows:
        code = labs.get(r['entity'], {}).get(r['entity_id']) or f"#{r['entity_id']}"
        if p.get('kw') and p['kw'] not in code:
            continue
        e = BY_NAME.get(r['entity'])
        act = (r['detail'] or {}).get('action') if isinstance(r['detail'], dict) else None
        out.append({'time': r['time'], 'user': r['user'], 'doc': _tr(e.label) if e else r['entity'], 'code': code,
                    'action': _tr(act) if act else (e.actions.get(r['action']) and _tr(e.actions[r['action']])) if e else r['action'], 'source': r['source']})
    return out


@q('mat_log', '物料日志查询', 'warehouse.stock_txn.read',
   [('time', '时间', 'dt'), ('material', '物料', 'str'), ('lot', '批次', 'str'), ('ttype', '事件', 'str'), ('qty', '数量', 'num'), ('before', '事件前数量', 'num'),
    ('after', '事件后数量', 'num'), ('warehouse', '仓库', 'str'), ('ref', '关联单据', 'str'), ('who', '经办人', 'str')],
   DATE + [('material', '物料', 'ref:material'), ('lot', '批次', 'text')])
def _mat_log(c, p):
    t = TABLES['stock_txn']
    conds = []
    if _int(p.get('material')):
        conds.append(t.c.material == _int(p['material']))
    if p.get('lot'):
        conds.append(t.c.lot == p['lot'])
    rows = [dict(r) for r in c.execute(sa.select(t).where(*conds).order_by(t.c.time, t.c.id).limit(20000)).mappings()]
    sign = {'in': 1, 'out': -1, 'adjust': 1}
    bal = defaultdict(float)
    ttype = BY_NAME['stock_txn'].fields
    tl = next((f.enum for f in ttype if f.name == 'ttype'), {}) or {}
    ml = _labels(c, 'material', [r['material'] for r in rows])
    wl = _labels(c, 'warehouse', [r['warehouse'] for r in rows])
    t0 = datetime.fromisoformat(str(p['from'])[:10]) if p.get('from') else None
    t1 = datetime.fromisoformat(str(p['to'])[:10]) + timedelta(days=1) if p.get('to') else None
    out = []
    for r in rows:
        k = (r['material'], r['lot'] or '')
        before = bal[k]
        d = (r['qty'] or 0) * sign.get(r['ttype'], 0)
        bal[k] = before + d
        if (t0 and r['time'] and r['time'] < t0) or (t1 and r['time'] and r['time'] >= t1):
            continue
        out.append({'time': r['time'], 'material': ml.get(r['material']), 'lot': r['lot'], 'ttype': _tr(tl.get(r['ttype'], r['ttype'] or '')), 'qty': r['qty'],
                    'before': round(before, 4), 'after': round(bal[k], 4), 'warehouse': wl.get(r['warehouse']), 'ref': r['ref_doc'] or r.get('wm_doc'), 'who': r['employee']})
    return out[::-1]


@q('out_doc', '出库单查询', 'warehouse.stock_txn.read',
   [('doc', '出库单号', 'str'), ('reason', '出库类型', 'str'), ('time', '出库时间', 'dt'), ('warehouse', '仓库', 'str'), ('lines', '行数', 'int'), ('qty', '数量合计', 'num'),
    ('materials', '物料', 'str'), ('who', '经办人', 'str')],
   DATE + [('warehouse', '仓库', 'ref:warehouse'), ('kw', '单号 / 类型', 'text')])
def _out_doc(c, p):
    t = TABLES['stock_txn']
    conds = [t.c.ttype == 'out'] + _rng(p, t.c.time)
    if _int(p.get('warehouse')):
        conds.append(t.c.warehouse == _int(p['warehouse']))
    rows = [dict(r) for r in c.execute(sa.select(t).where(*conds).order_by(t.c.time.desc()).limit(20000)).mappings()]
    grp = {}
    for r in rows:
        k = r.get('wm_doc') or r['ref_doc'] or r['code']
        g = grp.setdefault(k, {'doc': k, 'reason': r['reason'], 'time': r['time'], 'warehouse': r['warehouse'], 'lines': 0, 'qty': 0.0, 'mats': set(), 'who': r['employee']})
        g['lines'] += 1
        g['qty'] += r['qty'] or 0
        g['mats'].add(r['material'])
    ml = _labels(c, 'material', {m for g in grp.values() for m in g['mats']})
    wl = _labels(c, 'warehouse', [g['warehouse'] for g in grp.values()])
    out = []
    for g in grp.values():
        row = {**g, 'warehouse': wl.get(g['warehouse']), 'qty': round(g['qty'], 4), 'materials': _tr('、').join(ml.get(m, '') for m in list(g['mats'])[:3])
               + (_tr(' 等 {n} 种', n=len(g['mats'])) if len(g['mats']) > 3 else '')}
        row.pop('mats')
        if p.get('kw') and p['kw'] not in f"{row['doc']} {row['reason'] or ''}":
            continue
        out.append(row)
    return out


# ───────────────────────── 工单备料 / 损耗 / 线边虚拟库存 ─────────────────────────
KIT = {'ready': '齐套', 'partial': '部分', 'short': '缺料'}
WO_ST = {'released': '已下达', 'in_progress': '生产中', 'completed': '已完工', 'closed': '已关闭'}
WO_F = [('work_order', '工单', 'ref:work_order'), ('status', '工单状态', 'enum', {k: WO_ST[k] for k in ('released', 'in_progress', 'completed')})]


def _wos(c, p):
    wt = TABLES['work_order']
    if _int(p.get('work_order')):
        return db.rows(c, 'work_order', id=_int(p['work_order']))
    st = [p['status']] if p.get('status') else ['released', 'in_progress']
    return db.rows(c, 'work_order', wt.c.status.in_(st), order=wt.c.id.desc(), limit=500)


@q('wo_prep_mat', '工单备料查询', 'production.work_order.read',
   [('wo', '工单', 'str'), ('product', '产品', 'str'), ('material', '物料', 'str'), ('mode', '发料方式', 'str'), ('need', '需求', 'num'), ('issued', '已领', 'num'),
    ('consumed', '已消耗', 'num'), ('to_issue', '待领', 'num'), ('kit', '齐套', 'str')], WO_F)
def _wo_prep(c, p):
    out = []
    mode = next((f.enum for f in BY_NAME['wo_bom'].fields if f.name == 'issue_mode'), {})
    for wo in _wos(c, p):
        bom = db.rows(c, 'wo_bom', work_order=wo['id'])
        kit = {k['material']: k for k in db.rows(c, 'wo_kitting', work_order=wo['id'])}
        ml = _labels(c, 'material', [b['material'] for b in bom] + list(kit) + [wo['product']])
        for b in bom:
            k = kit.get(b['material'])
            need, iss = b['need'] or 0, b['issued'] or 0
            out.append({'wo': wo['code'], 'product': ml.get(wo['product']), 'material': ml.get(b['material']), 'mode': _tr(mode.get(b['issue_mode'], b['issue_mode'] or '')),
                        'need': need, 'issued': iss, 'consumed': b['consumed'] or 0, 'to_issue': max(0.0, round(need - iss, 4)),
                        'kit': _tr(KIT.get((k or {}).get('status'), '')) if k else ''})
        for m, k in kit.items():
            if not any(b['material'] == m for b in bom):
                out.append({'wo': wo['code'], 'product': ml.get(wo['product']), 'material': ml.get(m), 'mode': '', 'need': k['qty_need'], 'issued': k['qty_ready'],
                            'consumed': None, 'to_issue': max(0.0, round((k['qty_need'] or 0) - (k['qty_ready'] or 0), 4)),
                            'kit': _tr(KIT.get(k['status'], ''))})
    return out


def _avail(c, mids):
    """物料 → 库存分项（统一算法 wm/usable.py）：onhand 在库、avail 合格可用（不算待检 / 不良 / 冻结，扣已预留）、unusable 其中不可用。"""
    from ..wm.usable import usable
    return usable(c, mids) if mids else {}


def _sum(c, p, merge):
    nomerge = {r['material'] for r in db.rows(c, 'bp_nomerge', enabled=True)} if merge else set()
    agg = {}
    for wo in _wos(c, p):
        for b in db.rows(c, 'wo_bom', work_order=wo['id']):
            left = max(0.0, (b['need'] or 0) - (b['issued'] or 0))
            key = (b['material'], wo['code'] if b['material'] in nomerge else '')
            a = agg.setdefault(key, {'material': b['material'], 'wos': [], 'need': 0.0, 'issued': 0.0, 'to_issue': 0.0, 'merged': not key[1]})
            a['wos'].append(wo['code'])
            a['need'] += b['need'] or 0
            a['issued'] += b['issued'] or 0
            a['to_issue'] += left
    ml = _labels(c, 'material', [k[0] for k in agg])
    av = _avail(c, [k[0] for k in agg])
    out = []
    for (m, _w), a in sorted(agg.items(), key=lambda x: (x[0][0], x[0][1])):
        x = av.get(m) or {}
        out.append({'material': ml.get(m), 'wos': ', '.join(sorted(set(a['wos'])))[:300], 'n': len(set(a['wos'])), 'need': round(a['need'], 4), 'issued': round(a['issued'], 4),
                    'to_issue': round(a['to_issue'], 4), 'stock': round(x.get('onhand') or 0, 4), 'unusable': round(x.get('unusable') or 0, 4),
                    'avail': round(x.get('avail') or 0, 4), 'short': round(max(0.0, a['to_issue'] - (x.get('avail') or 0)), 4),
                    'merged': _tr('合并') if a['merged'] else _tr('不合并（按工单）')})
    return out


SUM_COLS = [('material', '物料', 'str'), ('n', '工单数', 'int'), ('wos', '工单', 'str'), ('need', '需求', 'num'), ('issued', '已领', 'num'), ('to_issue', '待领', 'num'),
            ('stock', '库存', 'num'), ('unusable', '其中不可用', 'num'), ('avail', '可用', 'num'), ('short', '缺口', 'num')]


@q('wo_prep_sum', '工单备料汇总查询', 'production.work_order.read', SUM_COLS, WO_F)
def _wo_sum(c, p):
    return _sum(c, p, False)


@q('wo_prep_merge', '合并工单备料汇总查询', 'production.work_order.read', SUM_COLS + [('merged', '合并方式', 'str')], WO_F)
def _wo_merge(c, p):
    return _sum(c, p, True)


@q('wo_loss', '工单物料损耗查询', 'production.work_order.read',
   [('wo', '工单', 'str'), ('material', '物料', 'str'), ('std', '标准用量', 'num'), ('actual', '实际领用', 'num'), ('loss', '损耗量', 'num'), ('loss_pct', '损耗率 %', 'num')],
   [('work_order', '工单', 'ref:work_order'), ('status', '工单状态', 'enum', {k: WO_ST[k] for k in ('in_progress', 'completed', 'closed')})])
def _wo_loss(c, p):
    wt = TABLES['work_order']
    wos = db.rows(c, 'work_order', id=_int(p['work_order'])) if _int(p.get('work_order')) else \
        db.rows(c, 'work_order', wt.c.status.in_([p['status']] if p.get('status') else ['in_progress', 'completed', 'closed']), order=wt.c.id.desc(), limit=300)
    out = []
    for wo in wos:
        made = (wo['qty_done'] or 0) + (wo['qty_scrap'] or 0)
        bom = {b['component']: b['qty'] or 0 for b in db.rows(c, 'bom', product=wo['product'])}
        iss = defaultdict(float)
        for m in db.rows(c, 'material_issue', work_order=wo['id']):
            iss[m['material']] += (m['qty'] or 0) * (1 if m['kind'] == 'issue' else -1)
        mats = set(bom) | set(iss)
        ml = _labels(c, 'material', mats)
        for m in mats:
            std = round(bom.get(m, 0) * made, 4)
            act = round(iss.get(m, 0), 4)
            if not std and not act:
                continue
            out.append({'wo': wo['code'], 'material': ml.get(m), 'std': std, 'actual': act, 'loss': round(act - std, 4),
                        'loss_pct': round((act - std) / std * 100, 2) if std else None})
    return out


@q('vstock', '物料虚拟库存查询', 'production.work_order.read',
   [('wo', '工单', 'str'), ('line', '产线', 'str'), ('material', '物料', 'str'), ('issued', '已领到线边', 'num'), ('consumed', '已消耗', 'num'), ('balance', '线边结余', 'num')],
   WO_F)
def _vstock(c, p):
    out = []
    for wo in _wos(c, p):
        ml = None
        for b in db.rows(c, 'wo_bom', work_order=wo['id']):
            bal = round((b['issued'] or 0) - (b['consumed'] or 0), 4)
            if not bal:
                continue
            ml = ml or _labels(c, 'material', [x['material'] for x in db.rows(c, 'wo_bom', work_order=wo['id'])])
            out.append({'wo': wo['code'], 'line': label_of(db.get(c, 'line', wo['line'])) if wo.get('line') and db.get(c, 'line', wo['line']) else '',
                        'material': ml.get(b['material']), 'issued': b['issued'] or 0, 'consumed': b['consumed'] or 0, 'balance': bal})
    return out


@q('vstock_txn', '虚拟库存交易查询', 'production.material_issue.read',
   [('time', '时间', 'dt'), ('code', '单号', 'str'), ('kind', '交易', 'str'), ('wo', '工单', 'str'), ('material', '物料', 'str'), ('qty', '数量', 'num'), ('lot', '批次', 'str')],
   DATE + [('work_order', '工单', 'ref:work_order'), ('material', '物料', 'ref:material')])
def _vstock_txn(c, p):
    t = TABLES['material_issue']
    conds = _rng(p, t.c.time)
    if _int(p.get('work_order')):
        conds.append(t.c.work_order == _int(p['work_order']))
    if _int(p.get('material')):
        conds.append(t.c.material == _int(p['material']))
    rows = [dict(r) for r in c.execute(sa.select(t).where(*conds).order_by(t.c.time.desc(), t.c.id.desc()).limit(5000)).mappings()]
    ml = _labels(c, 'material', [r['material'] for r in rows])
    wl = _labels(c, 'work_order', [r['work_order'] for r in rows])
    return [{'time': r['time'], 'code': r['code'], 'kind': _tr('领料（入线边）') if r['kind'] == 'issue' else _tr('退料（出线边）'), 'wo': wl.get(r['work_order']),
             'material': ml.get(r['material']), 'qty': r['qty'], 'lot': r['lot']} for r in rows]


# ───────────────────────── 异常 ─────────────────────────
def _mins(a, b):
    return round((b - a).total_seconds() / 60, 1) if a and b else None


@q('exc_doc', '异常单查询', 'production.andon.read',
   [('code', '异常单号', 'str'), ('etype', '异常类型', 'str'), ('info', '异常信息', 'str'), ('level', '层级', 'int'), ('station', '工位 / 设备', 'str'), ('status', '状态', 'str'),
    ('raised_at', '触发时间', 'dt'), ('resp_min', '响应用时 min', 'num'), ('close_min', '解除用时 min', 'num'), ('responder', '处理人', 'str')],
   DATE + [('etype', '异常类型', 'ref:bp_exc_type'), ('status', '状态', 'enum', {'open': '待响应', 'responding': '处理中', 'pre_closed': '预解除', 'closed': '已关闭'})])
def _exc_doc(c, p):
    t = TABLES['andon']
    conds = _rng(p, t.c.raised_at)
    if _int(p.get('etype')):
        conds.append(t.c.bp_etype == _int(p['etype']))
    if p.get('status'):
        conds.append(t.c.status == p['status'])
    rows = [dict(r) for r in c.execute(sa.select(t).where(*conds).order_by(t.c.raised_at.desc()).limit(3000)).mappings()]
    et = _labels(c, 'bp_exc_type', [r['bp_etype'] for r in rows])
    ei = _labels(c, 'bp_exc_info', [r['bp_einfo'] for r in rows])
    eq = _labels(c, 'equipment', [r['equipment'] for r in rows])
    st = next((f.enum for f in BY_NAME['andon'].fields if f.name == 'status'), {})
    at = next((f.enum for f in BY_NAME['andon'].fields if f.name == 'atype'), {})
    return [{'code': r['code'], 'etype': et.get(r['bp_etype']) or _tr(at.get(r['atype'], r['atype'] or '')), 'info': ei.get(r['bp_einfo']) or r['description'],
             'level': r.get('bp_level') or 1, 'station': r['station'] or eq.get(r['equipment']), 'status': _tr(st.get(r['status'], r['status'])), 'raised_at': r['raised_at'],
             'resp_min': _mins(r['raised_at'], r['response_at']), 'close_min': _mins(r['raised_at'], r['closed_at']), 'responder': r['responder']} for r in rows]


@q('exc_sum', '异常单汇总查询', 'production.andon.read',
   [('etype', '异常类型', 'str'), ('n', '次数', 'int'), ('open', '未解除', 'int'), ('resp_avg', '平均响应 min', 'num'), ('close_avg', '平均解除 min', 'num'),
    ('resp_late', '响应超时', 'int'), ('close_late', '解除超时', 'int')], DATE)
def _exc_sum(c, p):
    t = TABLES['andon']
    rows = [dict(r) for r in c.execute(sa.select(t).where(*_rng(p, t.c.raised_at))).mappings()]
    types = {r['id']: r for r in db.rows(c, 'bp_exc_type')}
    at = next((f.enum for f in BY_NAME['andon'].fields if f.name == 'atype'), {})
    g = defaultdict(list)
    for r in rows:
        g[('t', r['bp_etype']) if r.get('bp_etype') else ('a', r['atype'])].append(r)
    out = []
    for (kind, k), rs in g.items():
        ty = types.get(k) if kind == 't' else None
        resp = [m for m in (_mins(r['raised_at'], r['response_at']) for r in rs) if m is not None]
        clo = [m for m in (_mins(r['raised_at'], r['closed_at']) for r in rs) if m is not None]
        out.append({'etype': (f"{ty['code']} {ty['name']}" if ty else _tr(at.get(k, k or ''))), 'n': len(rs), 'open': sum(1 for r in rs if r['status'] != 'closed'),
                    'resp_avg': round(sum(resp) / len(resp), 1) if resp else None, 'close_avg': round(sum(clo) / len(clo), 1) if clo else None,
                    'resp_late': sum(1 for m in resp if ty and ty.get('resp_min') and m > ty['resp_min']),
                    'close_late': sum(1 for m in clo if ty and ty.get('close_min') and m > ty['close_min'])})
    return sorted(out, key=lambda x: -x['n'])


# ───────────────────────── 作业指导书 / SPC 样本 ─────────────────────────
@q('sop', '产品作业指导书查询', 'page.mes.esop',
   [('product', '产品', 'str'), ('process', '工序', 'str'), ('doc', '文件', 'str'), ('version', '版本', 'str'), ('status', '状态', 'str'), ('source', '来源', 'str')],
   [('product', '产品', 'ref:material'), ('kw', '文件名', 'text')])
def _sop(c, p):
    out = []
    pid = _int(p.get('product'))
    kb = db.rows(c, 'kb_doc', product=pid) if pid else [r for r in db.rows(c, 'kb_doc') if r.get('product')]
    cd = db.rows(c, 'ctrl_doc', product=pid) if pid else [r for r in db.rows(c, 'ctrl_doc') if r.get('product')]
    ml = _labels(c, 'material', [r['product'] for r in kb + cd])
    pl = _labels(c, 'process', [r.get('process') for r in kb + cd])
    est = next((f.enum for f in BY_NAME['kb_doc'].fields if f.name == 'esop_status'), {}) or {}
    for r in kb:
        out.append({'product': ml.get(r['product']), 'process': pl.get(r.get('process')), 'doc': f"{r.get('esop_no') or ''} {r['title']}".strip(), 'version': r.get('version'),
                    'status': _tr(est.get(r.get('esop_status'), r.get('esop_status') or '')), 'source': _tr('作业指导（ESOP）')})
    cst = next((f.enum for f in BY_NAME['ctrl_doc'].fields if f.name == 'status'), {}) or {}
    for r in cd:
        out.append({'product': ml.get(r['product']), 'process': pl.get(r.get('process')), 'doc': f"{r['code']} {r['title']}", 'version': r.get('cur_rev'),
                    'status': _tr(cst.get(r['status'], r['status'] or '')), 'source': _tr('受控文件')})
    if p.get('kw'):
        out = [r for r in out if p['kw'] in (r['doc'] or '')]
    return out


@q('spc_samples', '项目样本数据查询', 'quality.insp_record.read',
   [('time', '时间', 'dt'), ('char', '特性代码', 'str'), ('source', '来源', 'str'), ('ref', '单据', 'str'), ('n', '样本数', 'int'), ('value', '测量值 / 均值', 'num'),
    ('range', '极差', 'num'), ('out_spec', '超规格', 'bool'), ('ooc', '判异', 'bool')],
   DATE + [('char', '特性代码', 'text')])
def _spc_samples(c, p):
    t = TABLES['bp_spc_sample']
    conds = _rng(p, t.c.time)
    if p.get('char'):
        conds.append(t.c.char == p['char'])
    out = [{'time': r['time'], 'char': r['char'], 'source': _tr('SPC 样本'), 'ref': r['code'], 'n': r['n'], 'value': r['mean'] if r['kind'] == 'var' else r['p'],
            'range': r['range'], 'out_spec': bool(r['out_spec']), 'ooc': bool(r['ooc'])}
           for r in (dict(x) for x in c.execute(sa.select(t).where(*conds).order_by(t.c.time.desc()).limit(3000)).mappings())]
    vt, rt = TABLES['insp_value'], TABLES['insp_record']
    conds = [vt.c.char.isnot(None), vt.c.value.isnot(None)] + _rng(p, rt.c.time)
    if p.get('char'):
        conds.append(vt.c.char == p['char'])
    for r in c.execute(sa.select(vt.c.char, vt.c.value, vt.c.ok, rt.c.code, rt.c.time).select_from(vt.join(rt, rt.c.id == vt.c.record)).where(*conds)
                       .order_by(rt.c.time.desc()).limit(3000)).mappings():
        out.append({'time': r['time'], 'char': r['char'], 'source': _tr('检验记录'), 'ref': r['code'], 'n': 1, 'value': r['value'], 'range': None,
                    'out_spec': r['ok'] is False, 'ooc': None})
    out.sort(key=lambda x: x['time'] or datetime.min, reverse=True)
    return out


# ───────────────────────── 接口 ─────────────────────────
def meta(key):
    d = QUERIES.get(key)
    if not d:
        raise HTTPException(404, _tr('没有这个查询'))
    return {'key': key, 'title': _tr(d['title']), 'cols': [{'key': k, 'label': _tr(lab), 't': t} for k, lab, t in d['cols']],
            'filters': [{'key': f[0], 'label': _tr(f[1]), 't': f[2].split(':')[0], **({'ref': f[2].split(':', 1)[1]} if f[2].startswith('ref:') else {}),
                         **({'enum': {a: _tr(b) for a, b in f[3].items()}} if len(f) > 3 else {})} for f in d['filters']], 'perm': d['perm']}


def run(key, params, user):
    d = QUERIES.get(key)
    if not d:
        raise HTTPException(404, _tr('没有这个查询'))
    perms.check(user, d['perm'])
    with db.engine.connect() as c:
        return d['fn'](c, params)


def to_csv(key, rows) -> str:
    m = meta(key)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([x['label'] for x in m['cols']])
    for r in rows:
        w.writerow([db.jsonable(r.get(x['key'])) if r.get(x['key']) is not None else '' for x in m['cols']])
    return '﻿' + buf.getvalue()
