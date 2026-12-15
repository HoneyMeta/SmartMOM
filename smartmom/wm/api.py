"""仓储接口：

  GET  /api/wm/params?page=          参数页（上架策略 / 出库策略 / 作业流程 / 库存控制策略 / 盘点规则 / 库存参数 / 序列号控制 / 序列号规则 / 预警设置 / 设备对接）
  PUT  /api/wm/params {键: 值}        保存；POST /api/wm/params/reset {page} 恢复默认（连覆盖一起清）
  GET  /api/wm/overview              工作台总览：业务流转关系图各节点的待办数 + 仪表板 6 个指标
  POST /api/wm/refresh {which?}      重新计算报表快照
  POST /api/wm/rcs/callback          RCS 回调（设备对接 › 回调口令：请求头 X-RCS-Token）
  GET  /api/wm/print/barcodes?ids=   条码打印页；GET /api/wm/print/pack/{发货作业 id} 装箱单；GET /api/wm/print/lots?ids= 批次标签
  GET  /api/wm/shortage.csv          缺料清单导出
列表右上角的工具按钮（生成收货待办、批量确认、按规则组波次、生成补货任务、按物料生成条码、批量审批、重新计算、期末结账 …）走 POST /api/mdm/tool/<实体>/<键>。
"""
import csv
import io

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse

from .. import db, perms
from ..auth import principal
from ..i18n import _tr
from ..schema import BY_NAME, TABLES
from ..schema_wm import DOCS
from . import common as K, params as P

router = APIRouter()
PACK_COLS = ('行号', '物料', '批次号', '库位', '数量')
SHORT_COLS = ('物料', '现存量', '可用量', '已预留合计', '安全库存', '缺口数量', '供给状态', '最早需求日期')
SHEET_COLS = ('行号', '库位', '物料', '批次号', '单位', '账面数量', '实盘数量', '差异数量', '盘点人')
P_SET = perms.declare('warehouse.wm_settings.update', '仓储参数（上架 / 出库 / 作业流程 / 管控 / 盘点 / 库存参数 / 序列号 / 预警 / 设备对接）', '仓储物流')
P_RCS = perms.declare('warehouse.wm_rcs.callback', 'RCS 回调（设备回报搬运任务 / 机器人状态 / 告警）', '仓储物流')


@router.get('/api/wm/params')
def params_get(page: str = '', user=Depends(principal)):
    with db.engine.connect() as c:
        items = P.describe(c, page or None)
    return {'pages': [{'key': k, 'label': _tr(v), 'desc': _tr(P.PAGE_DESC[k]), 'groups': [{'key': g, 'label': _tr(x)} for g, x in P.GROUPS[k].items()]}
                      for k, v in P.PAGES.items()], 'items': items, 'can_edit': perms.can(user, P_SET)}


@router.put('/api/wm/params')
def params_put(body: dict = Body(...), user=Depends(perms.require(P_SET))):
    with db.engine.begin() as c:
        P.save(c, body or {}, user)
    return {'ok': True, 'msg': _tr('已保存')}


@router.post('/api/wm/params/reset')
def params_reset(body: dict = Body(...), user=Depends(perms.require(P_SET))):
    with db.engine.begin() as c:
        n = P.reset(c, (body or {}).get('page') or '')
    return {'ok': True, 'msg': _tr('已恢复默认（{n} 项）', n=n)}


@router.post('/api/wm/params/override')
def params_override(body: dict = Body(...), user=Depends(perms.require(P_SET))):
    """按仓库 / 物料类型 / 单据覆盖：{key, warehouse?, mtype?, doc?, value}；value 为空 = 删掉这条覆盖。"""
    k = (body or {}).get('key')
    with db.engine.begin() as c:
        if k not in P.PARAMS:
            raise HTTPException(400, _tr('没有这个参数：{k}', k=k))
        t = TABLES['wm_param_ovr']
        wh = int(body['warehouse']) if body.get('warehouse') else None
        cond = (t.c.key == k) & K_eq(t.c.warehouse, wh) & K_eq(t.c.mtype, body.get('mtype') or None) & K_eq(t.c.doc, body.get('doc') or None)
        cur = c.execute(sa.select(t.c.id).where(cond)).first()
        if body.get('value') in (None, ''):
            if cur:
                db.delete(c, 'wm_param_ovr', cur[0])
            return {'ok': True, 'msg': _tr('已删除覆盖')}
        v = P.validate(c, k, body['value'])
        row = {'key': k, 'warehouse': wh, 'mtype': body.get('mtype') or None, 'doc': body.get('doc') or None, 'value': v, 'by': K.who(user)}
        if cur:
            db.update(c, 'wm_param_ovr', cur[0], row)
        else:
            db.insert(c, 'wm_param_ovr', row)
    return {'ok': True, 'msg': _tr('已保存覆盖')}


def K_eq(col, v):
    return col.is_(None) if v in (None, '') else col == v


# ───────────────────────── 工作台总览 ─────────────────────────
NODES = [
    # (节点键, 分组, 名称, 路由, 实体, 计数条件)
    ('purchase_receipt', 'in', '采购入库', '/purchase/receipts', 'purchase_receipt', ('status', ['draft', 'inspecting'])),
    ('wm_prod_in', 'in', '生产入库', '/e/wm_prod_in', 'wm_prod_in', ('exec_status', ['todo'])),
    ('os_receipt', 'in', '委外入库', '/e/os_receipt', 'os_receipt', ('status', ['draft', 'inspecting'])),
    ('sales_return', 'in', '销售退货入库', '/e/sales_return', 'sales_return', ('status', ['draft'])),
    ('wm_misc_in', 'in', '其他入库', '/e/wm_misc_in', 'wm_misc_in', ('exec_status', ['todo'])),
    ('wm_init', 'in', '初始库存', '/e/wm_init', 'wm_init', ('status', ['draft', 'submitted'])),
    ('wm_rcv_task', 'job', '收货作业', '/e/wm_rcv_task', 'wm_rcv_task', ('task_status', ['todo', 'doing', 'hold'])),
    ('wm_putaway', 'job', '上架作业', '/e/wm_putaway', 'wm_putaway', ('task_status', ['todo', 'doing', 'hold'])),
    ('stock', 'ledger', '即时库存', '/e/stock', 'stock', None),
    ('stock_txn', 'ledger', '出入库流水', '/e/stock_txn', 'stock_txn', None),
    ('wm_avail', 'ledger', '可用库存', '/e/wm_avail', 'wm_avail', ('supply', ['short', 'tight'])),
    ('wm_lot_ledger', 'ledger', '批次台账', '/e/wm_lot_ledger', 'wm_lot_ledger', None),
    ('wm_wave', 'job', '波次', '/e/wm_wave', 'wm_wave', ('wave_status', ['draft', 'released', 'picking'])),
    ('wm_pick', 'job', '拣货作业', '/e/wm_pick', 'wm_pick', ('task_status', ['todo', 'doing', 'hold'])),
    ('wm_ship_task', 'job', '发货作业', '/e/wm_ship_task', 'wm_ship_task', ('task_status', ['todo', 'doing', 'hold'])),
    ('delivery_order', 'out', '销售出库', '/sales/deliveries', 'delivery_order', ('status', ['draft'])),
    ('material_issue', 'out', '生产领料', '/e/material_issue', 'material_issue', None),
    ('os_issue', 'out', '委外发料', '/e/os_issue', 'os_issue', ('status', ['draft', 'approved'])),
    ('supplier_return', 'out', '采购退货出库', '/e/supplier_return', 'supplier_return', ('status', ['draft'])),
    ('wm_misc_out', 'out', '其他出库', '/e/wm_misc_out', 'wm_misc_out', ('exec_status', ['todo'])),
    ('wm_scrap', 'out', '报废', '/e/wm_scrap', 'wm_scrap', ('exec_status', ['todo'])),
    ('wm_transfer', 'adj', '调拨', '/e/wm_transfer', 'wm_transfer', ('transit', ['wait_out', 'transit', 'partial', 'diff'])),
    ('wm_move', 'adj', '移库', '/e/wm_move', 'wm_move', ('exec_status', ['todo'])),
    ('wm_adjust', 'adj', '库存调整', '/e/wm_adjust', 'wm_adjust', ('exec_status', ['todo'])),
    ('wm_status_conv', 'adj', '状态转换', '/e/wm_status_conv', 'wm_status_conv', ('exec_status', ['todo'])),
    ('wm_freeze', 'adj', '库存冻结', '/e/wm_freeze', 'wm_freeze', ('exec', ['active'])),
    ('wm_replen', 'adj', '补货任务', '/e/wm_replen', 'wm_replen', ('task_status', ['todo', 'doing'])),
    ('wm_count', 'count', '盘点单', '/e/wm_count', 'wm_count', ('progress', ['todo', 'counting', 'recount', 'entered'])),
    ('wm_recount', 'count', '复盘任务', '/e/wm_recount', 'wm_recount', ('progress', ['todo', 'counting'])),
    ('wm_count_adj', 'count', '盘盈盘亏', '/e/wm_count_adj', 'wm_count_adj', ('exec_status', ['todo'])),
    ('wm_count_report', 'count', '差异报告', '/e/wm_count_report', 'wm_count_report', ('adj_status', ['none', 'open'])),
    ('wm_expiry', 'trace', '效期预警', '/e/wm_expiry', 'wm_expiry', ('level', ['expired', 'd7', 'd30'])),
    ('part', 'trace', '序列号台账', '/e/part?tab=wm_in', 'part', ('wm_state', ['in'])),
    ('trace', 'trace', '正向 / 反向追溯', '/trace', None, None),
]
GROUP_LABEL = {'in': '入库单据', 'job': '仓内作业', 'ledger': '库存账', 'out': '出库单据', 'adj': '调拨与调整', 'count': '盘点', 'trace': '批次与追溯'}


@router.get('/api/wm/overview')
def overview(user=Depends(principal)):
    out = []
    with db.engine.connect() as c:
        for key, grp, label, path, ent, cond in NODES:
            n = None
            if ent and perms.can(user, perms.entity_perm(ent, 'read')):
                t = TABLES[ent]
                q = sa.select(sa.func.count()).select_from(t)
                if cond:
                    q = q.where(t.c[cond[0]].in_(cond[1]))
                n = c.execute(q).scalar()
            out.append({'key': key, 'group': grp, 'group_label': _tr(GROUP_LABEL[grp]), 'label': _tr(label), 'path': path, 'n': n})
        st = TABLES['stock']
        amt = float(c.execute(sa.select(sa.func.coalesce(sa.func.sum(st.c.wm_amount), 0))).scalar() or 0)
        tot = float(c.execute(sa.select(sa.func.coalesce(sa.func.sum(st.c.qty), 0))).scalar() or 0)
        av = float(c.execute(sa.select(sa.func.coalesce(sa.func.sum(st.c.wm_avail), 0))).scalar() or 0)
        pend = 0
        for e in DOCS + ('wm_count_plan', 'wm_cycle_plan'):
            t = TABLES[e]
            pend += c.execute(sa.select(sa.func.count()).select_from(t).where(t.c.appr_status == 'pending')).scalar() or 0
        tt = TABLES['wm_transfer']
        transit = c.execute(sa.select(sa.func.count()).select_from(tt).where(tt.c.transit.in_(('transit', 'partial')))).scalar()
        warn = 0
        for e, f, vals in (('wm_expiry', 'level', ('expired', 'd7', 'd30')), ('wm_rpt_safety', 'supply', ('short', 'tight')), ('wm_rpt_stale', 'suggest', ('scrap',))):
            t = TABLES[e]
            warn += c.execute(sa.select(sa.func.count()).select_from(t).where(t.c[f].in_(vals))).scalar() or 0
        topush = 0
        for e in ('wm_transfer_req_line',):
            t = TABLES[e]
            topush += c.execute(sa.select(sa.func.count()).select_from(t).where(t.c.qty_left > 0)).scalar() or 0
        cl = TABLES['wm_count_line']
        topush += c.execute(sa.select(sa.func.count()).select_from(cl).where((cl.c.diff_abs > 0) & (sa.func.coalesce(cl.c.qty_adj, 0) < cl.c.diff_abs))).scalar() or 0
        kpi = [{'key': 'appr', 'label': _tr('待我审批'), 'value': pend, 'path': '/approvals'},
               {'key': 'amount', 'label': _tr('在库库存金额'), 'value': K.r2(amt), 'path': '/e/stock'},
               {'key': 'avail', 'label': _tr('可用库存占比 %'), 'value': K.r2(av / tot * 100) if tot else 0, 'path': '/e/wm_avail'},
               {'key': 'transit', 'label': _tr('在途调拨单'), 'value': transit, 'path': '/e/wm_transfer?tab=transit'},
               {'key': 'warn', 'label': _tr('库存预警项'), 'value': warn, 'path': '/e/wm_expiry'},
               {'key': 'push', 'label': _tr('待下推行数'), 'value': topush, 'path': '/e/wm_transfer_req'}]
        at = db.setting(c, 'wm_rpt_at')
    return {'nodes': out, 'kpi': kpi, 'groups': [{'key': k, 'label': _tr(v)} for k, v in GROUP_LABEL.items()], 'rpt_at': at}


@router.post('/api/wm/refresh')
def refresh(body: dict = Body(default={}), user=Depends(principal)):
    from . import reports
    with db.engine.begin() as c:
        out = reports.refresh_all(c, (body or {}).get('which'))
    return {'ok': True, 'msg': _tr('已重新计算'), 'counts': out}


# ───────────────────────── RCS 回调 ─────────────────────────
@router.post('/api/wm/rcs/callback')
def rcs_callback(request: Request, body: dict = Body(...)):
    from . import device
    with db.engine.connect() as c:
        tok = P.p(c, 'wm_rcs_token')
    if tok:
        if request.headers.get('x-rcs-token') != tok:
            raise HTTPException(401, _tr('回调口令不对'))
    else:
        perms.check(principal(request), P_RCS)
    with db.engine.begin() as c:
        return device.callback(c, body or {})


# ───────────────────────── 打印 / 导出 ─────────────────────────
@router.get('/api/wm/print/barcodes', response_class=HTMLResponse)
def print_barcodes(ids: str = '', copies: int = 1, user=Depends(perms.require('warehouse.wm_barcode.read'))):
    from . import master
    idl = [int(x) for x in ids.split(',') if x.strip().isdigit()]
    with db.engine.connect() as c:
        return HTMLResponse(master.barcode_sheet(c, idl, copies))


@router.get('/api/wm/print/lots', response_class=HTMLResponse)
def print_lots(ids: str = '', copies: int = 1, user=Depends(perms.require('warehouse.wm_lot_ledger.read'))):
    from . import master
    idl = [int(x) for x in ids.split(',') if x.strip().isdigit()]
    with db.engine.begin() as c:
        bids = []
        for r in db.rows(c, 'wm_lot_ledger', TABLES['wm_lot_ledger'].c.id.in_(idl)):
            m = K.mat(c, r['material'])
            b = db.get(c, 'wm_barcode', code=f"{m.get('code') or ''}|{r['lot']}") or db.get(c, 'wm_barcode', code=r['lot'])
            bid = b['id'] if b else master.barcode_for(c, 'lot', r['lot'], f"{m.get('code') or ''} {m.get('name') or ''}", r['material'], 'qr', content=f"{m.get('code') or ''}|{r['lot']}",
                                                       user=user)
            if bid:
                bids.append(bid)
        return HTMLResponse(master.barcode_sheet(c, bids, copies))


@router.get('/api/wm/print/pack/{tid}', response_class=HTMLResponse)
def print_pack(tid: int, user=Depends(perms.require('warehouse.wm_ship_task.read'))):
    import html
    with db.engine.connect() as c:
        t = db.get(c, 'wm_ship_task', tid)
        if not t:
            raise HTTPException(404, _tr('记录不存在'))
        pt = TABLES['wm_pick']
        picks = db.rows(c, 'wm_pick', pt.c.src_entity == t['src_entity'], pt.c.src_id == t['src_id'], pt.c.task_status == 'done')
        rows = ''.join(f"<tr><td>{i + 1}</td><td>{html.escape(K.mat_label(c, p['material']))}</td><td>{html.escape(p.get('lot') or '')}</td>"
                       f"<td>{html.escape(K.code_of(c, 'location', p.get('act_loc')))}</td><td style='text-align:right'>{float(p['qty_act'] or 0):g}</td></tr>" for i, p in enumerate(picks))
        head = (f"<h2>{html.escape(_tr('装箱单'))} {html.escape(t['code'])}</h2><p>{html.escape(_tr('来源单号'))}: {html.escape(t.get('src_code') or '')} · "
                f"{html.escape(_tr('客户'))}: {html.escape(t.get('customer') or '')} · {html.escape(_tr('箱数'))}: {t.get('boxes') or 0} · "
                f"{html.escape(_tr('实测毛重 kg'))}: {t.get('gross_kg') or 0} · {html.escape(_tr('承运商'))}: {html.escape(t.get('carrier') or '')} · "
                f"{html.escape(_tr('运单号'))}: {html.escape(t.get('waybill') or '')}</p>")
        th = ''.join(f'<th>{html.escape(_tr(x))}</th>' for x in PACK_COLS)
    return HTMLResponse('<!doctype html><html><head><meta charset="utf-8"><title>Packing list</title><style>body{font-family:sans-serif;margin:12mm}'
                        'table{border-collapse:collapse;width:100%}td,th{border:1px solid #999;padding:4px 6px;font-size:12px}</style></head><body>'
                        f'{head}<table><thead><tr>{th}</tr></thead><tbody>{rows}</tbody></table></body></html>')


def _sheet(c, title, sub, rows, blind):
    """盘点表（HTML，浏览器打印）：按库位排序；暗盘不印账面数量；实盘 / 差异 / 盘点人留空给现场手写（已录入的印出来）。"""
    import html
    e = html.escape
    body = []
    for i, r in enumerate(sorted(rows, key=lambda x: (x['loc'] or '', x['mat'], x['lot'] or ''))):
        book = '' if blind or r['book'] is None else f"{float(r['book']):g}"
        cnt = '' if r.get('count') is None else f"{float(r['count']):g}"
        diff = '' if r.get('diff') is None or blind else f"{float(r['diff']):g}"
        body.append(f"<tr><td>{i + 1}</td><td>{e(r['loc'] or '')}</td><td>{e(r['mat'])}</td><td>{e(r['lot'] or '')}</td><td>{e(r.get('unit') or '')}</td>"
                    f"<td class='n'>{book}</td><td class='n w'>{cnt}</td><td class='n'>{diff}</td><td class='w'>{e(r.get('counter') or '')}</td></tr>")
    th = ''.join(f'<th>{e(_tr(x))}</th>' for x in SHEET_COLS)
    sign = '<p class="sign">' + e(_tr('签字：盘点人 ________ 复核人 ________ 仓管员 ________')) + '</p>'
    return ('<!doctype html><html><head><meta charset="utf-8"><title>Count sheet</title><style>body{font-family:sans-serif;margin:12mm}'
            'table{border-collapse:collapse;width:100%}td,th{border:1px solid #999;padding:4px 6px;font-size:12px}td.n{text-align:right}'
            'td.w{min-width:70px}.sign{margin-top:14px}.pg{page-break-after:always}</style></head><body>'
            f"<div class='pg'><h2>{e(title)}</h2><p>{e(sub)}</p><table><thead><tr>{th}</tr></thead><tbody>{''.join(body)}</tbody></table>{sign}</div></body></html>")


def _mode(blind):
    return _tr('暗盘') if blind else _tr('明盘')


@router.get('/api/wm/print/count', response_class=HTMLResponse)
def print_count(ids: str = '', plan: int = 0, user=Depends(perms.require('warehouse.wm_count.read'))):
    """盘点单的盘点表：ids = 盘点单 id（逗号分隔），或 plan = 盘点方案 id（方案下全部盘点单，一单一页）。"""
    t = TABLES['wm_count']
    with db.engine.connect() as c:
        idl = [int(x) for x in ids.split(',') if x.strip().isdigit()]
        cnts = db.rows(c, 'wm_count', t.c.plan == plan) if plan else db.rows(c, 'wm_count', t.c.id.in_(idl))
        if not cnts:
            raise HTTPException(404, _tr('记录不存在'))
        pages = []
        for h in cnts:
            rows = [{'loc': K.code_of(c, 'location', ln.get('location')), 'mat': K.mat_label(c, ln['material']), 'lot': ln.get('lot'), 'unit': ln.get('unit'),
                     'book': ln.get('book_snap') if ln.get('book_snap') is not None else ln.get('book_qty'), 'count': ln.get('count_qty'), 'diff': ln.get('diff_qty'),
                     'counter': ln.get('counter')} for ln in K.lines(c, 'wm_count_line', 'doc', h['id'])]
            sub = _tr('仓库：{w} · 盘点日期：{d} · {m}', w=K.wh_label(c, h.get('warehouse')), d=h.get('count_date') or '', m=_mode(h.get('blind')))
            pages.append(_sheet(c, _tr('盘点表 {code}', code=h['code']), sub, rows, bool(h.get('blind'))))
    head = pages[0].split('<body>', 1)[0]
    inner = ''.join(p.split('<body>', 1)[1].rsplit('</body>', 1)[0] for p in pages)
    return HTMLResponse(head + '<body>' + inner + '</body></html>')


@router.get('/api/wm/print/stock_sheet', response_class=HTMLResponse)
def print_stock_sheet(warehouse: int = 0, blind: int = 0, user=Depends(perms.require('warehouse.stock.read'))):
    """按即时库存打印盘点表（还没建盘点单时现场先盘）：一个仓库的全部在库行。"""
    st = TABLES['stock']
    with db.engine.connect() as c:
        K.need(warehouse and db.get(c, 'warehouse', warehouse), _tr('请选仓库'))
        rows = [{'loc': K.code_of(c, 'location', r.get('location')), 'mat': K.mat_label(c, r['material']), 'lot': r.get('lot'),
                 'unit': (K.mat(c, r['material']) or {}).get('unit'), 'book': r['qty']} for r in db.rows(c, 'stock', st.c.warehouse == warehouse, st.c.qty != 0)]
        sub = _tr('仓库：{w} · 打印时间：{d} · {m}', w=K.wh_label(c, warehouse), d=K.now().strftime('%Y-%m-%d %H:%M'), m=_mode(blind))
        return HTMLResponse(_sheet(c, _tr('盘点表'), sub, rows, bool(blind)))


@router.get('/api/wm/shortage.csv', response_class=PlainTextResponse)
def shortage_csv(user=Depends(perms.require('warehouse.wm_avail.read'))):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([_tr(x) for x in SHORT_COLS])
    from ..schema_wm import ENTITIES_WM
    sup = next(f for f in next(e for e in ENTITIES_WM if e.name == 'wm_avail').fields if f.name == 'supply').enum
    with db.engine.connect() as c:
        t = TABLES['wm_avail']
        for r in db.rows(c, 'wm_avail', t.c.supply.in_(('short', 'tight')), order=t.c.gap.desc()):
            w.writerow([K.mat_label(c, r['material']), r['onhand'], r['avail'], r['reserved'], r['safety'], r['gap'], _tr(sup.get(r['supply'], '')), db.jsonable(r.get('earliest'))])
    return PlainTextResponse('﻿' + buf.getvalue(), media_type='text/csv; charset=utf-8', headers={'Content-Disposition': 'attachment; filename=shortage.csv'})


# ───────────────────────── 列表工具按钮（POST /api/mdm/tool/<实体>/<键>） ─────────────────────────
from ..mdm.common import tool  # noqa: E402
from . import count, device, docs, master, reports, strategy, tasks  # noqa: E402

def tx(fn):
    def run(body, user):
        with db.engine.begin() as c:
            return fn(c, body or {}, user)
    return run

def f(name, label, t='str', **k):
    return {'name': name, 'label': label, 't': t, **k}

tool('wm_rcv_task', 'gen', '生成收货待办')(tx(lambda c, b, u: {'msg': _tr('已生成 {n} 条收货待办', n=tasks.gen_all_rcv(c))}))

def batch_lot(c, b, u):
    codes = K.split_sns(b.get('codes'))
    K.need(b.get('lot') and codes, _tr('请填批次号和作业待办号'))
    t = TABLES['wm_rcv_task']
    n = c.execute(t.update().where(t.c.code.in_(codes) & t.c.task_status.in_(('todo', 'doing', 'hold'))).values(
        lot=b['lot'], mfg_date=K.as_date(b.get('mfg_date')), lot_ok=True)).rowcount
    return {'msg': _tr('已录入 {n} 条待办的批次', n=n)}
tool('wm_rcv_task', 'batch_lot', '批量录入批次', [f('codes', '作业待办号', 'text', hint='逗号或换行分隔'), f('lot', '批次号'), f('mfg_date', '生产日期', hint='YYYY-MM-DD')])(tx(batch_lot))
tool('wm_putaway', 'sweep', '补生成上架任务')(tx(lambda c, b, u: {'msg': _tr('已生成 {n} 个上架任务', n=tasks.sweep_putaway(c))}))

def pa_batch(c, b, u):
    t = TABLES['wm_putaway']
    n = 0
    for r in db.rows(c, 'wm_putaway', t.c.task_status.in_(('todo', 'doing')), t.c.sug_loc.isnot(None), limit=200):
        try:
            with c.begin_nested():
                tasks.putaway_confirm(c, r, r['sug_loc'], None, '', u)
            n += 1
        except HTTPException:
            continue
    return {'msg': _tr('已按建议库位确认 {n} 个上架任务', n=n)}
tool('wm_putaway', 'batch_confirm', '批量确认上架')(tx(pa_batch))

def wave_rule(c, b, u):
    K.need(b.get('warehouse'), _tr('请选出库仓库'))
    ids = tasks.wave_by_rule(c, int(b['warehouse']), b.get('rule') or 'customer', K.as_date(b.get('cutoff')), b.get('carrier'), u)
    return {'msg': _tr('已生成 {n} 个波次', n=len(ids)) if ids else _tr('没有可以组波次的出库单')}
tool('wm_wave', 'by_rule', '按规则组波次', [f('warehouse', '出库仓库', 'ref', ref='warehouse'), f('rule', '波次规则', 'enum', enum={'customer': '按客户', 'carrier': '按承运商', 'source': '按单据类型'}, default='customer'),
                                        f('cutoff', '截止发运时间', hint='YYYY-MM-DD'), f('carrier', '承运商')])(tx(wave_rule))

def pick_batch(c, b, u):
    t = TABLES['wm_pick']
    n = 0
    for p in db.rows(c, 'wm_pick', t.c.task_status.in_(('todo', 'doing')), limit=300):
        try:
            with c.begin_nested():
                tasks.pick_confirm(c, p, None, None, '', u)
            n += 1
        except HTTPException:
            continue
    return {'msg': _tr('已按应拣数量确认 {n} 个拣货任务', n=n)}
tool('wm_pick', 'batch_confirm', '批量确认拣货')(tx(pick_batch))

def to_ship(c, b, u):
    t = TABLES['wm_pick']
    docs_ = {(p['src_entity'], p['src_id']) for p in db.rows(c, 'wm_pick', t.c.task_status == 'done', t.c.shipped.isnot(True))}
    n = sum(1 for e, i in docs_ if tasks.to_ship(c, e, i, u, force=bool(b.get('force'))))
    return {'msg': _tr('已转发货作业台 {n} 单', n=n)}
tool('wm_pick', 'to_ship', '转发货作业台', [f('force', '有未完成拣货也转（部分发运）', 'enum', enum={'': '否', '1': '是'}, default='')])(tx(to_ship))
tool('wm_replen', 'gen', '生成补货任务')(tx(lambda c, b, u: {'msg': _tr('已生成 {n} 个补货任务', n=tasks.gen_replen(c))}))

def rp_batch(c, b, u):
    t = TABLES['wm_replen']
    n = 0
    for r in db.rows(c, 'wm_replen', t.c.task_status.in_(('todo', 'doing')), limit=200):
        try:
            with c.begin_nested():
                tasks.replen_confirm(c, r, None, u)
            n += 1
        except HTTPException:
            continue
    return {'msg': _tr('已确认 {n} 个补货任务', n=n)}
tool('wm_replen', 'batch_confirm', '批量确认补货')(tx(rp_batch))
tool('wm_robot', 'refresh_all', '刷新状态')(tx(lambda c, b, u: {'msg': _tr('已刷新 {n} 台', n=sum(1 for r in db.rows(c, 'wm_robot') if device._robot_refresh(c, r, {}, u)))}))

def pm_check(c, b, u):
    probs = device.check_points(c)
    return {'msg': _tr('映射校验通过') if not probs else _tr('发现 {n} 个问题', n=len(probs)), 'text': '\n'.join(probs) if probs else None}
tool('wm_point_map', 'check', '校验映射')(tx(pm_check))

def cb_test(c, b, u):
    code = b.get('carry')
    K.need(code, _tr('请填搬运任务号'))
    res = device.callback(c, {'type': 'task', 'code': code, 'status': b.get('status') or 'done', 'arrived': b.get('arrived'), 'robot': b.get('robot')})
    return {'msg': _tr('回调已处理：{r}', r=res)}
tool('wm_rcs_log', 'cb_test', '回调测试', [f('carry', '搬运任务号'), f('status', '回报状态', 'enum', enum={'running': '执行中', 'paused': '暂停', 'done': '完成', 'failed': '失败'},
                                                                    default='done'), f('arrived', '实际到达点位'), f('robot', '机器人编号')])(tx(cb_test))
tool('wm_barcode', 'gen_material', '按物料生成', [f('mtype', '物料类型', 'enum', enum={'raw': '原材料', 'semi': '半成品', 'fg': '成品', 'aux': '辅料', 'consumable': '易耗品'}),
                                             f('fmt', '条码格式', 'enum', enum={'code128': 'Code128', 'qr': 'QR', 'datamatrix': 'DataMatrix'}, default='code128'),
                                             f('template', '标签模板编码')])(tx(lambda c, b, u: {'msg': _tr('已生成 {n} 个物料码', n=master.gen_material_codes(c, b, u))}))
tool('wm_barcode', 'gen_lot', '按批次生成')(tx(lambda c, b, u: {'msg': _tr('已生成 {n} 个批次码', n=master.gen_lot_codes(c, b, u))}))
tool('wm_barcode', 'gen_location', '按库位生成', [f('warehouse', '仓库', 'ref', ref='warehouse')])(tx(lambda c, b, u: {'msg': _tr('已生成 {n} 个库位码', n=master.gen_location_codes(c, b, u))}))
tool('wm_barcode', 'settings', '条码设置')(lambda b, u: {'msg': _tr('标签模板'), 'url': '/exec/labels'})

def bc_print(c, b, u):
    t = TABLES['wm_barcode']
    rows = db.rows(c, 'wm_barcode', t.c.active.isnot(False), *([t.c.btype == b['btype']] if b.get('btype') else []), limit=int(K.num(b.get('limit'), 60)))
    for r in rows:
        db.update(c, 'wm_barcode', r['id'], {'printed': int(r.get('printed') or 0) + 1}, raw=True)
    return {'msg': _tr('打印页已生成（{n} 个）', n=len(rows)), 'url': '/api/wm/print/barcodes?ids=' + ','.join(str(r['id']) for r in rows)}
tool('wm_barcode', 'batch_print', '批量打印', [f('btype', '条码类型', 'enum', enum={'material': '物料码', 'lot': '批次码', 'location': '库位码', 'sn': '序列号码'}),
                                          f('limit', '最多张数', 'num', default='60')])(tx(bc_print))
tool('wm_mat_policy', 'template', '批量套用模板', [f('template', '模板策略编码'), f('mtype', '物料类型', 'enum', enum={'raw': '原材料', 'semi': '半成品', 'fg': '成品', 'aux': '辅料', 'consumable': '易耗品'}),
                                             f('abc', 'ABC 分类', 'enum', enum={'A': 'A', 'B': 'B', 'C': 'C'})])(tx(lambda c, b, u: {'msg': _tr('已套用到 {n} 个物料', n=master.policy_template(c, b, u))}))

def batch_approve(ent):
    def fn(c, b, u):
        from .. import crud
        t = TABLES[ent]
        codes = K.split_sns(b.get('codes'))
        conds = [t.c.status == 'submitted']
        if codes:
            conds.append(t.c.code.in_(codes))
        n, fail = 0, []
        perms.check(u, perms.entity_perm(ent, 'approve'))
        for r in db.rows(c, ent, *conds, limit=200):
            try:
                with c.begin_nested():
                    crud.run_action(c, ent, r, 'approve', {}, u)
                n += 1
            except HTTPException as ex:
                fail.append(f"{r['code']}: {ex.detail}")
        return {'msg': _tr('已审核 {n} 张', n=n) + (_tr('，{m} 张没通过', m=len(fail)) if fail else ''), 'text': '\n'.join(fail) if fail else None}
    return fn
for ent in DOCS + ('wm_count_plan', 'wm_cycle_plan'):
    if 'approve' in BY_NAME[ent].actions:
        tool(ent, 'batch_approve', '批量审批', [f('codes', '单号', 'text', hint='逗号或换行分隔；空 = 全部待审批')], perm=perms.entity_perm(ent, 'approve'))(tx(batch_approve(ent)))
for ent in reports.SNAPSHOTS:
    tool(ent, 'refresh', '重新计算', perm=perms.entity_perm(ent, 'read'))(tx(lambda c, b, u, e=ent: {'msg': _tr('已重新计算：{n} 行', n=reports.SNAPSHOTS[e](c))}))

def io_close(c, b, u):
    per = (b.get('period') or '').strip()
    K.need(len(per) == 7 and per[4] == '-', _tr('期间格式：YYYY-MM'))
    n = reports.period_close(c, per, u)
    return {'msg': _tr('{p} 已期末结账（{n} 行）', p=per, n=n) if n else _tr('{p} 已经结过账', p=per)}
tool('wm_rpt_io', 'close', '期末结账', [f('period', '结账期间', hint='YYYY-MM', default=K.today().strftime('%Y-%m'))])(tx(io_close))
tool('wm_rpt_abc', 'apply', '应用分类建议')(tx(lambda c, b, u: {'msg': _tr('已更新 {n} 个物料的 ABC 分类', n=reports.apply_abc(c))}))

def fefo(c, b, u):
    """按 FEFO 重排分配：没开始拣的拣货任务取消后按先到期先出重新分配。"""
    from .. import crud
    t = TABLES['wm_pick']
    n = 0
    for p in db.rows(c, 'wm_pick', t.c.task_status == 'todo', t.c.parent.is_(None), limit=300):
        db.update(c, 'wm_pick', p['id'], {'task_status': 'cancelled', 'remark': _tr('按 FEFO 重排')}, raw=True)
        alloc, _sh = strategy.allocate(c, p['material'], float(p['qty_plan']), p['warehouse'], rule='fefo')
        for loc, lot, q in alloc:
            db.insert(c, 'wm_pick', {**{k: p[k] for k in ('wave', 'src_entity', 'src_id', 'src_code', 'src_line', 'wave_line', 'customer', 'material', 'unit', 'abc',
                                                          'warehouse', 'work_mode', 'mode_basis', 'unit_cost', 'inv_org')},
                                     'task_status': 'todo', 'lot': lot, 'sug_loc': loc, 'sug_area': K.loc_area(c, loc), 'qty_plan': q, 'qty_act': 0, 'state': 'good',
                                     'mode': 'manual', 'check_result': 'pending', 'strategy': _tr('FEFO 先到期先出')})
        n += 1
    return {'msg': _tr('已按 FEFO 重排 {n} 个拣货任务', n=n)}
tool('wm_expiry', 'fefo', '按 FEFO 重排分配')(tx(fefo))
tool('wm_avail', 'short_csv', '缺料清单导出')(lambda b, u: {'msg': _tr('缺料清单'), 'url': '/api/wm/shortage.csv'})
tool('stock', 'wm_init', '登记期初库存')(lambda b, u: {'msg': _tr('初始库存单'), 'url': '/e/wm_init'})
tool('stock', 'wm_conv', '登记状态转换申请')(lambda b, u: {'msg': _tr('状态转换单'), 'url': '/e/wm_status_conv'})
tool('stock', 'wm_count', '打印盘点表', form=[f('warehouse', '仓库', 'ref', ref='warehouse', req=True), f('blind', '盘点方式', 'enum', enum={'0': '明盘', '1': '暗盘（不印账面数量）'}, default='0')])(
    lambda b, u: {'msg': _tr('盘点表已生成'), 'url': '/api/wm/print/stock_sheet?warehouse=%d&blind=%d' % (int(K.num(b.get('warehouse'))),
                                                                                     1 if b.get('blind') in (True, 1, '1', 'true') else 0)})
tool('storage_area', 'wm_stats', '刷新占用率')(tx(lambda c, b, u: {'msg': _tr('已刷新 {n} 个库区', n=master.area_stats(c))}))
tool('wm_rd_type', 'classify', '老流水归类')(tx(lambda c, b, u: (master.rd_stats(c), {'msg': _tr('已归类 {n} 条出入库记录', n=master.classify_backlog(c))})[1]))
tool('wm_brand', 'stats', '刷新关联物料数')(tx(lambda c, b, u: (master.brand_stats(c), {'msg': _tr('已刷新')})[1]))
tool('plant', 'wm_stats', '刷新下辖仓库数')(tx(lambda c, b, u: (master.org_stats(c), {'msg': _tr('已刷新')})[1]))
tool('wm_cycle_plan', 'job', '按期生成盘点单')(tx(lambda c, b, u: {'msg': _tr('已生成 {n} 张盘点单', n=count.cycle_job(c))}))
tool('wm_freeze', 'auto', '到期解冻')(tx(lambda c, b, u: {'msg': _tr('已解冻 {n} 张', n=docs.auto_unfreeze(c))}))
