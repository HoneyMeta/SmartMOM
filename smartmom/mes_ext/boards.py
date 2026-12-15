"""报表与看板（服务端给出已翻译的列和行，前端 MesBoard 通用渲染）：生产报表、质量报表、库存报表、班组看板、停机统计、人员绩效、SPC 监控；
现场调度（指挥中心 / 收件箱 / 交接监控）；协同日志（跨车间流转、在制、瓶颈识别、催办、推送至现场）。

接口：
  GET  /api/mes/board/{kind}?frm=&to=     kind = production | quality | inventory | team | downtime | performance | spc
  POST /api/mes/spc/dispose {char, station, action: ncr|andon, note}
  GET  /api/mes/command                    现场调度总览
  POST /api/mes/command/station {station, action: pause|resume, note}     工位暂停 / 恢复
  POST /api/mes/command/urge {andon? | wo_op? | item?}                    一键催收 / 催办
  POST /api/mes/command/send_pending                                       下发今天的待发任务
  POST /api/mes/inbox {station, content, kind, level}                      现场发消息给班长
  POST /api/mes/inbox/{id}/reply {text, status?}  /assign {to}  /read {ids}
  POST /api/mes/handover_item/{id}/assign {owner}
  GET  /api/mes/collab   GET /api/mes/collab/{wo}   POST /api/mes/collab/{wo}/urge {workshop, note}   POST /api/mes/collab/{wo}/push {note}
  GET  /api/mes/collab.csv
"""
from ..i18n import _tr
import csv
import io
from collections import defaultdict
from datetime import timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import PlainTextResponse

from .. import db, perms
from ..auth import current_user
from ..crud import attach_labels, label_of, out
from ..schema import TABLES
from .common import (current_shift, dt_of, need, notify, notify_employee, now, raise_andon, shift_window, table_out, to_date, today, who)

router = APIRouter()
P_CMD = perms.declare('mes.board.command', '现场调度：工位暂停 / 恢复、催办、回复、转派', '生产执行')


def _rng(frm, to, days=7):
    d1 = to_date(to) or today()
    d0 = to_date(frm) or d1 - timedelta(days=days - 1)
    return d0, d1


def _pct(a, b, digits=1):
    return round(a / b * 100, digits) if b else None


# ───────────────────────── 生产报表 ─────────────────────────
C_DAILY = [('day', '日期'), ('wo', '工单'), ('process', '工序'), ('station', '工作站'), ('n', '报工次数', {'num': True}), ('good', '合格', {'num': True}),
           ('work_scrap', '工废', {'num': True}), ('mat_scrap', '料废', {'num': True}), ('yield', '良率', {'num': True, 'unit': '%'})]
C_PLAN = [('wo', '工单'), ('product', '产品'), ('qty', '计划量', {'num': True}), ('done', '已完成', {'num': True}), ('rate', '达成率', {'num': True, 'unit': '%'}),
          ('due', '交期'), ('finish', '计划完工'), ('dev', '偏差（天）', {'num': True}), ('status', '状态', {'tag': True})]
C_MOLD = [('mold', '模具'), ('type', '工艺类型'), ('busy', '排程占用 (h)', {'num': True}), ('setup', '准备 (h)', {'num': True}),
          ('maint', '保养窗口 (h)', {'num': True}), ('util', '利用率', {'num': True, 'unit': '%'}), ('tasks', '占用任务数', {'num': True}), ('status', '状态', {'tag': True})]
C_CHG = [('mold', '模具'), ('type', '工艺类型'), ('n', '换模次数', {'num': True}), ('total', '换模合计 (h)', {'num': True}), ('avg', '平均每次 (h)', {'num': True}),
         ('max', '最长一次 (h)', {'num': True}), ('share', '占排程占用', {'num': True, 'unit': '%'})]
TOOL_T = {'pattern': '模板/模具', 'core_box': '芯盒', 'fixture': '夹具', 'gauge': '检具', 'other': '其他'}
WO_ST = {'draft': '草稿', 'released': '已下达', 'in_progress': '生产中', 'completed': '已完工', 'closed': '已关闭', 'cancelled': '已取消'}
TOOL_ST = {'available': '可用', 'in_use': '在用', 'maint': '保养/维修中', 'scrapped': '报废'}


def board_production(c, d0, d1):
    rt = TABLES['report']
    a, b = dt_of(d0), dt_of(d1) + timedelta(days=1)
    reps = db.rows(c, 'report', rt.c.start >= a, rt.c.start < b)
    attach_labels(c, 'report', reps)
    defects = {d['id']: d for d in db.rows(c, 'defect_code')}
    agg = defaultdict(lambda: {'n': 0, 'good': 0, 'work_scrap': 0, 'mat_scrap': 0})
    for r in reps:
        k = (r['start'].date().isoformat(), (r.get('work_order__label') or '—').split(' ')[0], (r.get('process__label') or '').split(' ', 1)[-1],
             (r.get('equipment__label') or '').split(' ')[0])
        x = agg[k]
        x['n'] += 1
        x['good'] += r['qty_good'] or 0
        d = defects.get(r['defect'])
        if d and d['process'] and r['process'] and d['process'] != r['process']:
            x['mat_scrap'] += r['qty_ng'] or 0
        else:
            x['work_scrap'] += r['qty_ng'] or 0
    daily = [{'day': k[0], 'wo': k[1], 'process': k[2], 'station': k[3], **v, 'yield': _pct(v['good'], v['good'] + v['work_scrap'] + v['mat_scrap'])}
             for k, v in sorted(agg.items(), reverse=True)]
    wt, ot = TABLES['work_order'], TABLES['wo_op']
    wos = db.rows(c, 'work_order', wt.c.status.in_(('released', 'in_progress', 'completed')), order=wt.c.due, limit=300)
    attach_labels(c, 'work_order', wos)
    plan = []
    for w in wos:
        fin = c.execute(sa.select(sa.func.max(ot.c.plan_end)).where(ot.c.work_order == w['id'])).scalar()
        dev = (fin.date() - w['due'].date()).days if fin and w['due'] else None
        tone = 'bad' if dev and dev > 0 else 'ok' if w['status'] == 'completed' else 'info'
        plan.append({'wo': w['code'], 'product': w.get('product__label'), 'qty': w['qty'], 'done': w['qty_done'] or 0, 'rate': _pct(w['qty_done'] or 0, w['qty']),
                     'due': db.jsonable(w['due'])[:10] if w['due'] else '', 'finish': db.jsonable(fin)[:16] if fin else '', 'dev': dev,
                     'status': _tr(WO_ST.get(w['status'], w['status'])), 'status_tone': tone, 'link': f"/e/work_order?id={w['id']}"})
    hours = (b - a).total_seconds() / 3600
    molds, chg = [], []
    dp, mv = TABLES['downtime_plan'], TABLES['mold_move']
    for t in db.rows(c, 'tooling', order=TABLES['tooling'].c.code):
        ops = db.rows(c, 'wo_op', ot.c.tooling == t['id'], ot.c.plan_start < b, ot.c.plan_end > a) if 'tooling' in ot.c else []
        if not ops and t['station_group']:
            ops = db.rows(c, 'wo_op', ot.c.station_group == t['station_group'], ot.c.plan_start < b, ot.c.plan_end > a)
        busy = sum((min(b, o['plan_end']) - max(a, o['plan_start'])).total_seconds() / 3600 for o in ops if o['plan_start'] and o['plan_end'])
        setup = sum((o['setup_min'] or 0) for o in ops) / 60
        maint = 0.0
        if t['equipment']:
            for x in db.rows(c, 'downtime_plan', dp.c.equipment == t['equipment'], dp.c.start < b, dp.c.end > a, dp.c.kind == 'maint'):
                maint += (min(b, x['end']) - max(a, x['start'])).total_seconds() / 3600
        avail = max(1.0, hours - maint)
        u = _pct(busy + setup, avail)
        molds.append({'mold': f"{t['code']} {t['name']}", 'type': _tr(TOOL_T.get(t['ttype'], t['ttype'] or '')), 'busy': round(busy, 1), 'setup': round(setup, 1),
                      'maint': round(maint, 1), 'util': u, 'tasks': len(ops), 'status': _tr(TOOL_ST.get(t['status'], t['status'] or '')),
                      'status_tone': 'warn' if t['status'] == 'maint' else 'ok' if t['status'] == 'in_use' else 'neutral'})
        moves = [x for x in db.rows(c, 'mold_move', tooling=t['id']) if x['time'] and a <= x['time'] < b and x['reason'] == 'changeover']
        durs = [o['setup_min'] / 60 for o in ops if o['setup_min']] or [0.5 for _ in moves]
        n = max(len(moves), len([o for o in ops if o['setup_min']]))
        if n:
            chg.append({'mold': f"{t['code']} {t['name']}", 'type': _tr(TOOL_T.get(t['ttype'], t['ttype'] or '')), 'n': n, 'total': round(sum(durs), 2),
                        'avg': round(sum(durs) / len(durs), 2) if durs else None, 'max': round(max(durs), 2) if durs else None, 'share': _pct(sum(durs), busy) if busy else None})
    tot_good = sum(r['good'] for r in daily)
    tot = tot_good + sum(r['work_scrap'] + r['mat_scrap'] for r in daily)
    return {'kpis': [{'label': _tr('报工次数'), 'value': sum(r['n'] for r in daily)}, {'label': _tr('合格'), 'value': tot_good},
                     {'label': _tr('良率'), 'value': _pct(tot_good, tot), 'unit': '%'}, {'label': _tr('在制工单'), 'value': len(plan)}],
            'tabs': [{'key': 'daily', 'label': _tr('生产日报'), **table_out(C_DAILY, daily)}, {'key': 'plan', 'label': _tr('计划达成'), **table_out(C_PLAN, plan)},
                     {'key': 'mold', 'label': _tr('模具利用率'), **table_out(C_MOLD, molds)}, {'key': 'changeover', 'label': _tr('换模时长'), **table_out(C_CHG, chg)}]}


# ───────────────────────── 质量报表 ─────────────────────────
C_IQC = [('code', 'IQC 单号'), ('lot', '来料批次'), ('material', '物料'), ('supplier', '供应商'), ('qty', '到货量', {'num': True}), ('sample', '抽检数', {'num': True}),
         ('ng', '不合格', {'num': True}), ('result', '结论', {'tag': True}), ('wo', '关联 MES 工单'), ('inspector', '检验员 (QMS)'), ('time', '时间')]
C_PQC = [('code', 'PQC 单号'), ('wo', '工单'), ('process', '工序'), ('station', '工作站'), ('sample', '抽检数', {'num': True}), ('ok', '合格', {'num': True}),
         ('defect', '不良项'), ('result', '结论', {'tag': True}), ('action', '触发动作'), ('inspector', '检验员'), ('time', '时间')]
C_OQC = [('code', 'OQC 单号'), ('wo', '工单'), ('product', '产品'), ('lot', '批次'), ('sample', '抽检', {'num': True}), ('ng', '不良', {'num': True}),
         ('result', '结论', {'tag': True}), ('inspector', '检验员'), ('time', '时间')]
C_NCR = [('code', 'NCR 单号'), ('source', '来源'), ('ref', '关联工单/批次'), ('desc', '不合格描述'), ('qty', '数量', {'num': True}), ('disp', '处置决议'),
         ('impact', 'MES 影响'), ('status', '状态', {'tag': True}), ('time', '提出时间')]
C_SPC = [('char', '关键特性'), ('station', '工序/工作站'), ('spec', '规格'), ('xbar', '当前 X-bar', {'num': True}), ('r', 'R', {'num': True}), ('cpk', 'Cpk', {'num': True}),
         ('points', '失控点数', {'num': True}), ('status', '状态', {'tag': True})]
C_CMP = [('code', '客诉单号'), ('customer', '客户'), ('product', '客户产品号'), ('desc', '问题描述'), ('lots', '批次/工单'), ('qty', '影响数量', {'num': True}),
         ('stage', '8D 阶段'), ('mes', 'MES 反查'), ('time', '提出日期')]
RES = {'OK': '合格', 'NG': '不合格', 'pending': '待判'}
DISP = {'pending': '待处置', 'rework': '返修', 'scrap': '报废', 'concession': '让步接收', 'return': '退供应商'}
NCR_ST = {'open': '待处理', 'reviewing': '评审中', 'closed': '已关闭'}
C8D = {'draft': '草稿', 'review': '评审', 'closed': '关闭'}


def spc_rows(c, user=None):
    from ..services.quality import spc
    it = TABLES['insp_item']
    rows = []
    for item in db.rows(c, 'insp_item', it.c.char.isnot(None)):
        vt, rt = TABLES['insp_value'], TABLES['insp_record']
        stations = [r[0] for r in c.execute(sa.select(rt.c.station).join(vt, vt.c.record == rt.c.id).where(vt.c.char == item['char']).distinct()).all()] or ['']
        for st in stations[:6]:
            try:
                d = spc(char=item['char'], station=st or '', n=125, sub=5, user=user)
            except Exception:      # noqa: BLE001
                continue
            if not d.get('enough'):
                continue
            pts = len({x['i'] for x in d['rules']})
            last_bad = any(x['i'] >= len(d['xbar']) - 5 for x in d['rules'])
            cpk = d.get('Cpk')
            tone = 'bad' if last_bad else 'warn' if (pts or (cpk is not None and cpk < 1.33)) else 'ok'
            rows.append({'char': f"{item['char']} {item['name']}", 'char_code': item['char'], 'station': st or _tr('全部'),
                         'spec': f"{'' if item['lo'] is None else item['lo']} ~ {'' if item['hi'] is None else item['hi']} {item['unit'] or ''}",
                         'xbar': round(d['xbar'][-1], 4), 'r': round(d['r'][-1], 4), 'cpk': cpk, 'points': pts,
                         'status': _tr('失控') if tone == 'bad' else _tr('预警') if tone == 'warn' else _tr('受控'), 'status_tone': tone,
                         'link': f"/quality/spc?char={item['char']}" + (f'&station={st}' if st else '')})
    seen, res = set(), []
    for r in rows:
        k = (r['char_code'], r['station'])
        if k not in seen:
            seen.add(k)
            res.append(r)
    return res


def board_quality(c, d0, d1, user=None):
    a, b = dt_of(d0), dt_of(d1) + timedelta(days=1)
    rt = TABLES['insp_record']
    recs = db.rows(c, 'insp_record', rt.c.time >= a, rt.c.time < b, order=rt.c.time.desc(), limit=500)
    attach_labels(c, 'insp_record', recs)
    vals = defaultdict(list)
    for v in db.rows(c, 'insp_value', TABLES['insp_value'].c.record.in_([r['id'] for r in recs] or [-1]), ok=False):
        vals[v['record']].append(v['char'] or '')
    iqc, pqc, oqc = [], [], []
    rl = TABLES['receipt_line'] if 'receipt_line' in TABLES else None
    for r in recs:
        tone = 'ok' if r['result'] == 'OK' else 'bad' if r['result'] == 'NG' else 'warn'
        base = {'code': r['code'], 'inspector': (r.get('inspector__label') or '').split(' ')[-1], 'time': db.jsonable(r['time'])[5:16] if r['time'] else '',
                'result': _tr(RES.get(r['result'], r['result'] or '')), 'result_tone': tone, 'wo': (r.get('work_order__label') or '').split(' ')[0], 'link': f"/e/insp_record?id={r['id']}"}
        if r['itype'] == 'IQC':
            line = db.get(c, 'receipt_line', insp_record=r['id']) if rl is not None else None
            pr = db.get(c, 'purchase_receipt', line['purchase_receipt']) if line else None
            sup = db.get(c, 'supplier', pr['supplier']) if pr and pr.get('supplier') else None
            mat = db.get(c, 'material', line['material']) if line else None
            iqc.append({**base, 'lot': r['lot'] or (line or {}).get('lot') or '', 'material': f"{mat['code']} {mat['name']}" if mat else '', 'supplier': (sup or {}).get('name') or '',
                        'qty': (line or {}).get('qty'), 'sample': r['qty_sample'], 'ng': r['qty_ng']})
        elif r['itype'] in ('IPQC', 'patrol', 'FAI'):
            pqc.append({**base, 'process': r['itype'], 'station': r['station'] or '', 'sample': r['qty_sample'], 'ok': (r['qty_sample'] or 0) - (r['qty_ng'] or 0),
                        'defect': ', '.join(vals.get(r['id'], []))[:60], 'action': _tr('开不合格品') if r['result'] == 'NG' else ''})
        elif r['itype'] == 'OQC':
            wo = db.get(c, 'work_order', r['work_order']) if r['work_order'] else None
            oqc.append({**base, 'product': label_of(db.get(c, 'material', wo['product'])) if wo else '', 'lot': r['lot'] or '', 'sample': r['qty_sample'], 'ng': r['qty_ng']})
    nt = TABLES['ncr']
    ncrs = db.rows(c, 'ncr', nt.c.found_at >= a, nt.c.found_at < b, order=nt.c.found_at.desc(), limit=300)
    attach_labels(c, 'ncr', ncrs)
    ncr = [{'code': n['code'], 'source': n['station'] or '', 'ref': ((n.get('work_order__label') or '').split(' ')[0] or n['lot'] or n['sn'] or ''),
            'desc': n.get('defect__label') or (n['root_cause'] or '')[:40], 'qty': n['qty'], 'disp': _tr(DISP.get(n['disposition'], n['disposition'] or '')),
            'impact': _tr('冻结批次') if n['lot'] and db.get(c, 'lot_hold', lot=n['lot'], status='hold') else '',
            'status': _tr(NCR_ST.get(n['status'], n['status'])), 'status_tone': 'ok' if n['status'] == 'closed' else 'warn', 'time': db.jsonable(n['found_at'])[5:16] if n['found_at'] else '',
            'link': f"/e/ncr?id={n['id']}"} for n in ncrs]
    cmp_ = []
    if 'complaint' in TABLES:
        for x in db.rows(c, 'complaint', order=TABLES['complaint'].c.id.desc(), limit=100):
            r8 = db.get(c, 'report_8d', x['report_8d']) if x['report_8d'] else None
            cmp_.append({'code': x['code'], 'customer': x['customer'], 'product': label_of(db.get(c, 'material', x['material'])) if x['material'] else '', 'desc': (x['description'] or '')[:50],
                         'lots': x['lots'] or '', 'qty': x['qty'], 'stage': _tr(C8D.get(r8['status'], r8['status'])) if r8 else '—',
                         'mes': _tr('{n} 张冻结', n=x['holds'] or 0), 'time': db.jsonable(x['received_at'])[:10] if x['received_at'] else '', 'link': '/iatf/complaints'})
    spc_ = spc_rows(c, user)
    tot = len(recs)
    return {'kpis': [{'label': _tr('检验单'), 'value': tot}, {'label': _tr('合格率'), 'value': _pct(sum(1 for r in recs if r['result'] == 'OK'), tot), 'unit': '%'},
                     {'label': _tr('不合格品'), 'value': len(ncr)}, {'label': _tr('失控特性'), 'value': sum(1 for r in spc_ if r['status_tone'] == 'bad')}],
            'tabs': [{'key': 'iqc', 'label': _tr('IQC 来料'), **table_out(C_IQC, iqc)}, {'key': 'pqc', 'label': _tr('PQC 过程'), **table_out(C_PQC, pqc)},
                     {'key': 'oqc', 'label': _tr('OQC 出货'), **table_out(C_OQC, oqc)}, {'key': 'ncr', 'label': _tr('NCR 处置'), **table_out(C_NCR, ncr)},
                     {'key': 'spc', 'label': _tr('SPC 控制图'), **table_out(C_SPC, spc_)}, {'key': 'complaint', 'label': _tr('客诉/8D'), **table_out(C_CMP, cmp_)}]}


# ───────────────────────── 库存报表 ─────────────────────────
C_KIT = [('wo', '工单'), ('product', '产品'), ('qty', '需生产', {'num': True}), ('items', 'BOM 物料项', {'num': True}), ('cover', '最低覆盖率', {'num': True, 'unit': '%'}),
         ('short', '缺口物料'), ('status', '状态', {'tag': True})]
C_LINE = [('wh', '仓库/线边'), ('material', '物料'), ('lot', '批次'), ('qty', '当前余量', {'num': True}), ('safety', '安全线', {'num': True}),
          ('rate', '消耗速率 /天', {'num': True}), ('days', '预计耗尽（天）', {'num': True}), ('status', '状态', {'tag': True})]
C_LOT = [('material', '物料'), ('lot', '批次'), ('supplier', '供应商'), ('in_at', '入库'), ('stock', '当前库存', {'num': True}), ('wos', '已投工单'),
         ('hold', '冻结'), ('status', '状态', {'tag': True})]
C_ETA = [('po', '采购单'), ('material', '物料'), ('supplier', '供应商'), ('qty', '数量', {'num': True}), ('date', '承诺到货'), ('status', '状态', {'tag': True}),
         ('wait', '等待工单'), ('impact', '影响')]
C_DIFF = [('code', '盘点单'), ('time', '盘点日'), ('wh', '仓库/线边'), ('material', '物料'), ('diff', '差异', {'num': True}), ('amount', '差异金额', {'num': True}),
          ('reason', '原因调查 (MES 反查)')]


def board_inventory(c, d0, d1):
    wt = TABLES['work_order']
    wos = db.rows(c, 'work_order', wt.c.status.in_(('draft', 'released', 'in_progress')), order=wt.c.due, limit=200)
    attach_labels(c, 'work_order', wos)
    stock = defaultdict(float)
    for s in db.rows(c, 'stock'):
        stock[s['material']] += s['qty'] or 0
    mats = {m['id']: m for m in db.rows(c, 'material')}
    kit = []
    for w in wos:
        bom = db.rows(c, 'bom', product=w['product'])
        if not bom:
            continue
        covers, short = [], []
        for b in bom:
            need_ = b['qty'] * (w['qty'] - (w['qty_done'] or 0))
            cov = min(1.0, stock[b['component']] / need_) if need_ > 0 else 1.0
            covers.append(cov)
            if cov < 1:
                short.append((mats.get(b['component']) or {}).get('code') or '')
        mn = min(covers) if covers else 1.0
        st, tone = (_tr('可下达'), 'ok') if mn >= 1 else (_tr('可下达 ⚠'), 'warn') if mn >= 0.5 else (_tr('不能下达'), 'bad')
        kit.append({'wo': w['code'], 'product': w.get('product__label'), 'qty': w['qty'] - (w['qty_done'] or 0), 'items': len(bom), 'cover': round(mn * 100, 1),
                    'short': ', '.join(short)[:80], 'status': st, 'status_tone': tone, 'link': f"/e/work_order?id={w['id']}"})
    a = dt_of(today() - timedelta(days=7))
    it = TABLES['material_issue']
    use = defaultdict(float)
    for x in db.rows(c, 'material_issue', it.c.time >= a, kind='issue'):
        use[x['material']] += (x['qty'] or 0) / 7
    whs = {w['id']: w for w in db.rows(c, 'warehouse')}
    line = []
    for s in db.rows(c, 'stock'):
        wh = whs.get(s['warehouse']) or {}
        if wh.get('wtype') not in ('wip', 'raw') or not (s['qty'] or 0):
            continue
        m = mats.get(s['material']) or {}
        rate = use.get(s['material'], 0)
        days = round(s['qty'] / rate, 1) if rate else None
        tone = 'bad' if (m.get('safety_stock') and s['qty'] < m['safety_stock']) or (days is not None and days < 1) else 'warn' if days is not None and days < 3 else 'ok'
        line.append({'wh': wh.get('name'), 'material': f"{m.get('code')} {m.get('name')}", 'lot': s['lot'] or '', 'qty': round(s['qty'], 2), 'safety': m.get('safety_stock'),
                     'rate': round(rate, 2), 'days': days, 'status': _tr('低于安全线') if tone == 'bad' else _tr('关注') if tone == 'warn' else _tr('正常'), 'status_tone': tone})
    lots = []
    for ml in db.rows(c, 'mat_lot', order=TABLES['mat_lot'].c.id.desc(), limit=200):
        m = mats.get(ml['material']) or {}
        wos_ = sorted({(db.get(c, 'work_order', x['work_order']) or {}).get('code') or '' for x in db.rows(c, 'material_issue', lot=ml['lot']) if x['work_order']})
        held = db.get(c, 'lot_hold', lot=ml['lot'], status='hold')
        st = ml['status']
        if ml['expiry'] and ml['expiry'] < today():
            st = 'expired'
        lots.append({'material': f"{m.get('code')} {m.get('name')}", 'lot': ml['lot'], 'supplier': ml['supplier'] or '', 'in_at': db.jsonable(ml['mfg_date']) or '',
                     'stock': sum((s['qty'] or 0) for s in db.rows(c, 'stock', lot=ml['lot'])), 'wos': ', '.join(wos_)[:80], 'hold': held['code'] if held else '',
                     'status': _tr(LOT_ST[st]), 'status_tone': 'ok' if st == 'ok' and not held else 'bad', 'link': f"/e/mat_lot?id={ml['id']}"})
    eta = []
    if 'po_line' in TABLES:
        pl, po = TABLES['po_line'], TABLES['purchase_order']
        short_mats = defaultdict(list)
        for k in db.rows(c, 'wo_kitting', TABLES['wo_kitting'].c.status != 'ready'):
            short_mats[k['material']].append((db.get(c, 'work_order', k['work_order']) or {}).get('code') or '')
        for ln in db.rows(c, 'po_line', limit=300):
            rem = (ln.get('qty') or 0) - (ln.get('qty_received') or 0)
            if rem <= 0:
                continue
            p = db.get(c, 'purchase_order', ln['purchase_order']) if ln.get('purchase_order') else None
            if not p or ln.get('status') != 'open' or p.get('status') in ('closed', 'cancelled', 'draft'):
                continue
            sup = db.get(c, 'supplier', p['supplier']) if p.get('supplier') else None
            m = mats.get(ln['material']) or {}
            dd = ln.get('due') or p.get('due')
            late = dd and dd < today()
            eta.append({'po': p['code'], 'material': f"{m.get('code')} {m.get('name')}", 'supplier': (sup or {}).get('name') or '', 'qty': rem, 'date': db.jsonable(dd) or '',
                        'status': _tr('逾期') if late else _tr('在途'), 'status_tone': 'bad' if late else 'info', 'wait': ', '.join(short_mats.get(ln['material'], []))[:60],
                        'impact': _tr('影响 {n} 张工单', n=len(short_mats.get(ln['material'], []))) if short_mats.get(ln['material']) else ''})
    st_t = TABLES['stock_txn']
    diff = []
    for x in db.rows(c, 'stock_txn', st_t.c.ttype == 'adjust', st_t.c.time >= dt_of(d0), order=st_t.c.time.desc(), limit=200):
        m = mats.get(x['material']) or {}
        diff.append({'code': x['code'], 'time': db.jsonable(x['time'])[:10] if x['time'] else '', 'wh': (whs.get(x['warehouse']) or {}).get('name'),
                     'material': f"{m.get('code')} {m.get('name')}", 'diff': x['qty'], 'amount': round((x['qty'] or 0) * (m.get('price') or 0), 2),
                     'reason': x['reason'] or _tr('领料 {n} 次', n=len(db.rows(c, 'material_issue', material=x['material'], limit=50)))})
    return {'kpis': [{'label': _tr('不能下达的工单'), 'value': sum(1 for k in kit if k['status_tone'] == 'bad')},
                     {'label': _tr('低于安全线'), 'value': sum(1 for x in line if x['status_tone'] == 'bad')},
                     {'label': _tr('在途逾期'), 'value': sum(1 for x in eta if x['status_tone'] == 'bad')}, {'label': _tr('冻结 / 过期批次'), 'value': sum(1 for x in lots if x['status_tone'] == 'bad')}],
            'tabs': [{'key': 'kit', 'label': _tr('工单备料状态'), **table_out(C_KIT, kit)}, {'key': 'line', 'label': _tr('线边库 / 工作站余料'), **table_out(C_LINE, line)},
                     {'key': 'lot', 'label': _tr('物料批次追溯'), **table_out(C_LOT, lots)}, {'key': 'eta', 'label': _tr('在途物料 ETA'), **table_out(C_ETA, eta)},
                     {'key': 'diff', 'label': _tr('盘点差异'), **table_out(C_DIFF, diff)}]}


# ───────────────────────── 班组看板 / 停机统计 / 绩效 ─────────────────────────
C_TEAM = [('team', '班组'), ('leader', '班长'), ('shift', '班次'), ('expected', '应到', {'num': True}), ('actual', '实到', {'num': True}), ('plan', '计划产量', {'num': True}),
          ('done', '实际产量', {'num': True}), ('rate', '达成率', {'num': True, 'unit': '%'}), ('ng_rate', '不良率', {'num': True, 'unit': '%'}), ('andon', '异常呼叫', {'num': True})]
C_DOWN = [('code', '设备编号'), ('name', '设备名称'), ('station', '工作站'), ('status', '状态', {'tag': True}), ('wo', '当前工单'), ('cycle', '节拍（s）', {'num': True}),
          ('oee', 'OEE', {'num': True, 'unit': '%'}), ('oee_note', 'OEE 说明'), ('dur', '状态持续 (min)', {'num': True}), ('source', '数据来源')]
C_REASON = [('reason', '停机原因'), ('n', '次数', {'num': True}), ('min', '时长 (min)', {'num': True}), ('share', '占比', {'num': True, 'unit': '%'})]
C_PERSON = [('rank', '排名', {'num': True}), ('name', '人员'), ('team', '班组'), ('reports', '报工单', {'num': True}), ('good', '合格', {'num': True}),
            ('mat_scrap', '料废（计件）', {'num': True}), ('work_scrap', '工废（不计件）', {'num': True}), ('pieces', '计件数量', {'num': True}),
            ('yield', '良率', {'num': True, 'unit': '%'}), ('amount', '计件金额', {'num': True}), ('hours', '工时 (h)', {'num': True})]
C_TEAMP = [('team', '班组'), ('people', '人数', {'num': True}), ('reports', '报工单', {'num': True}), ('pieces', '计件数量', {'num': True}), ('work_scrap', '工废', {'num': True}),
           ('yield', '良率', {'num': True, 'unit': '%'}), ('amount', '计件金额', {'num': True}), ('per_capita', '人均金额', {'num': True}), ('hours', '工时 (h)', {'num': True})]
C_RATE = [('process', '工序'), ('product', '产品'), ('price', '单价', {'num': True}), ('currency', '币种'), ('effective', '生效日期'), ('maintainer', '维护人'), ('status', '状态', {'tag': True})]
EQ_ST = {'running': '运行', 'idle': '待机', 'setup': '换型', 'down': '停机', 'offline': '离线'}
LOT_ST = {'ok': '正常', 'hold': '冻结', 'expired': '过期'}
PAUSE_CAT_L = {'plan_change': '计划 · 换模', 'plan_maint': '计划 · 保养', 'wait_mat': '非计划 · 等料', 'people': '非计划 · 人员', 'abn_eq': '异常 · 设备', 'abn_q': '异常 · 质量'}


def board_team(c, d0, d1, shift=0):
    t = now()
    s = db.get(c, 'shift', shift) if shift else current_shift(c, t)
    day = t.date()
    a, b = shift_window(c, day, s['id']) if s else (dt_of(day), dt_of(day) + timedelta(days=1))
    rt, at, an, ot = TABLES['report'], TABLES['attendance'], TABLES['andon'], TABLES['wo_op']
    att = db.rows(c, 'attendance', at.c.clock_on < b, sa.or_(at.c.clock_off.is_(None), at.c.clock_off > a))
    reps = db.rows(c, 'report', rt.c.start >= a, rt.c.start < b)
    ans = db.rows(c, 'andon', an.c.raised_at >= a, an.c.raised_at < b)
    emps = db.rows(c, 'employee')
    rows = []
    for tm in db.rows(c, 'team', order=TABLES['team'].c.code):
        mem = {e['id'] for e in emps if e['team'] == tm['id']}
        names = {e['name'] for e in emps if e['team'] == tm['id']}
        ros = db.get(c, 'shift_roster', team=tm['id'], day=day, employee=None)
        expected = len(mem) if (not ros or ros['kind'] in ('work', 'overtime', 'duty')) else 0
        if ros and ros['shift'] and s and ros['shift'] != s['id']:
            expected = 0
        actual = len({x['employee'] for x in att if x['employee'] in mem})
        stations = {y.strip() for x in att if x['employee'] in mem for y in (x['workstations'] or '').split(',') if y.strip()}
        eq_ids = {w['equipment'] for w in db.rows(c, 'workstation', TABLES['workstation'].c.code.in_(stations or {'-'})) if w['equipment']}
        mine = [r for r in reps if r['employee'] in mem or r['equipment'] in eq_ids]
        done = sum(r['qty_good'] or 0 for r in mine)
        ng = sum(r['qty_ng'] or 0 for r in mine)
        ops = db.rows(c, 'wo_op', ot.c.assignee.in_(mem or {-1}), ot.c.plan_start < b, ot.c.plan_end > a)
        plan = 0
        for o in ops:
            dur = (o['plan_end'] - o['plan_start']).total_seconds() or 1
            ov = max(0, (min(b, o['plan_end']) - max(a, o['plan_start'])).total_seconds())
            plan += (o['qty_plan'] or 0) * ov / dur
        andon = sum(1 for x in ans if x['raised_by'] in names or x['equipment'] in eq_ids)
        if not expected and not actual and not done:
            continue
        rows.append({'team': tm['name'], 'leader': tm['leader'] or '', 'shift': s['name'] if s else '', 'expected': expected, 'actual': actual, 'plan': round(plan),
                     'done': done, 'rate': _pct(done, plan) if plan else None, 'ng_rate': _pct(ng, done + ng), 'andon': andon})
    return {'kpis': [{'label': _tr('应到'), 'value': sum(r['expected'] for r in rows)}, {'label': _tr('实到'), 'value': sum(r['actual'] for r in rows)},
                     {'label': _tr('实际产量'), 'value': sum(r['done'] for r in rows)}, {'label': _tr('异常呼叫'), 'value': sum(r['andon'] for r in rows)}],
            'shift': {'id': s['id'], 'name': s['name']} if s else None, 'shifts': [{'id': x['id'], 'name': x['name']} for x in db.rows(c, 'shift')],
            'tabs': [{'key': 'team', 'label': _tr('班组看板'), **table_out(C_TEAM, rows)}]}


def board_downtime(c, d0, d1):
    from ..services.equipment import oee_of
    t = now()
    a, b = dt_of(d0), min(t, dt_of(d1) + timedelta(days=1))
    st, ot, wt = TABLES['equip_state'], TABLES['wo_op'], TABLES['work_order']
    rows = []
    for e in db.rows(c, 'equipment', TABLES['equipment'].c.etype.notin_(('other', 'crew', 'agv')), order=TABLES['equipment'].c.code):
        ws = db.get(c, 'workstation', equipment=e['id'])
        since = c.execute(sa.select(st.c.start).where((st.c.equipment == e['id']) & st.c.end.is_(None)).order_by(st.c.id.desc()).limit(1)).scalar()
        cur = None
        if ws:
            g = ws['group'] or ws['code']
            cur = c.execute(sa.select(wt.c.code).join(ot, ot.c.work_order == wt.c.id).where((ot.c.station_group == g) & (ot.c.status == 'running')).limit(1)).scalar()
        o = oee_of(c, e, t - timedelta(hours=24), t)
        rows.append({'code': e['code'], 'name': e['name'], 'station': ws['code'] if ws else '', 'status': _tr(EQ_ST.get(e['status'], e['status'] or '—')),
                     'status_tone': {'running': 'ok', 'idle': 'warn', 'setup': 'info', 'down': 'bad'}.get(e['status'], 'neutral'), 'wo': cur or '',
                     'cycle': e['ideal_cycle_s'], 'oee': round(o['OEE'] * 100, 1) if o and o.get('OEE') is not None else None,
                     'oee_note': (o.get('reason') or '') if o else '',
                     'dur': round((t - since).total_seconds() / 60) if since else None, 'source': e['source'] or _tr('手工'), 'link': f"/e/equipment?id={e['id']}"})
    reasons = defaultdict(lambda: [0, 0.0])
    for x in db.rows(c, 'equip_state', st.c.start < b, sa.or_(st.c.end.is_(None), st.c.end > a), st.c.state.in_(('Stopped', 'down', 'Down', 'stopped'))):
        k = x['reason'] or _tr('设备停机（未填原因）')
        reasons[k][0] += 1
        reasons[k][1] += ((min(b, x['end'] or b) - max(a, x['start'])).total_seconds()) / 60
    pt = TABLES['op_pause']
    for x in db.rows(c, 'op_pause', pt.c.start < b, sa.or_(pt.c.end.is_(None), pt.c.end > a)):
        k = _tr(PAUSE_CAT_L.get(x['category'], x['category']))
        reasons[k][0] += 1
        reasons[k][1] += ((min(b, x['end'] or b) - max(a, x['start'])).total_seconds()) / 60
    tot = sum(v[1] for v in reasons.values())
    rs = [{'reason': k, 'n': v[0], 'min': round(v[1]), 'share': _pct(v[1], tot)} for k, v in sorted(reasons.items(), key=lambda kv: -kv[1][1])]
    full = [r['oee'] for r in rows if r['oee'] is not None]          # 平均只算 OEE 完整的设备；一台都没有时显示空，不显示 0
    return {'kpis': [{'label': _tr('运行'), 'value': sum(1 for r in rows if r['status_tone'] == 'ok')}, {'label': _tr('停机'), 'value': sum(1 for r in rows if r['status_tone'] == 'bad')},
                     {'label': _tr('停机时长 (min)'), 'value': round(tot)},
                     {'label': _tr('平均 OEE'), 'value': round(sum(full) / len(full), 1) if full else None, 'unit': '%'}],
            'tabs': [{'key': 'state', 'label': _tr('设备状态'), **table_out(C_DOWN, rows)}, {'key': 'reason', 'label': _tr('停机原因'), **table_out(C_REASON, rs)}]}


def board_performance(c, d0, d1):
    from .people import perf
    pr = perf(c, d0, d1)
    tm = perf(c, d0, d1, 'team')
    rates = db.rows(c, 'piece_rate', order=TABLES['piece_rate'].c.process)
    attach_labels(c, 'piece_rate', rates)
    rr = [{'process': (r.get('process__label') or '').split(' ', 1)[-1], 'product': r.get('product__label') or _tr('全部'), 'price': r['price'], 'currency': r['currency'],
           'effective': db.jsonable(r['effective']) or '', 'maintainer': r['maintainer'] or '', 'status': _tr('生效') if r['status'] == 'on' else _tr('停用'),
           'status_tone': 'ok' if r['status'] == 'on' else 'neutral', 'link': f"/e/piece_rate?id={r['id']}"} for r in rates]
    return {'kpis': [{'label': _tr('计件人数'), 'value': len(pr)}, {'label': _tr('计件数量'), 'value': sum(r['pieces'] for r in pr)},
                     {'label': _tr('计件金额'), 'value': round(sum(r['amount'] for r in pr), 2)}, {'label': _tr('工时 (h)'), 'value': round(sum(r['hours'] for r in pr), 1)}],
            'tabs': [{'key': 'person', 'label': _tr('人员计件'), **table_out(C_PERSON, pr)}, {'key': 'team', 'label': _tr('班组计件'), **table_out(C_TEAMP, tm)},
                     {'key': 'rate', 'label': _tr('计件单价'), **table_out(C_RATE, rr)}]}


def board_spc(c, user=None):
    rows = spc_rows(c, user)
    return {'kpis': [{'label': _tr('受控'), 'value': sum(1 for r in rows if r['status_tone'] == 'ok')}, {'label': _tr('预警'), 'value': sum(1 for r in rows if r['status_tone'] == 'warn')},
                     {'label': _tr('失控'), 'value': sum(1 for r in rows if r['status_tone'] == 'bad')}],
            'tabs': [{'key': 'spc', 'label': _tr('SPC 监控'), **table_out(C_SPC, rows), 'actions': ['dispose']}]}


@router.get('/api/mes/board/{kind}')
def board(kind: str, frm: str = '', to: str = '', shift: int = 0, user=Depends(current_user)):
    perms.check(user, 'page.mes.board.' + kind)
    d0, d1 = _rng(frm, to, 30 if kind == 'performance' else 7)
    with db.engine.connect() as c:
        if kind == 'production':
            r = board_production(c, d0, d1)
        elif kind == 'quality':
            r = board_quality(c, d0, d1, user)
        elif kind == 'inventory':
            r = board_inventory(c, d0, d1)
        elif kind == 'team':
            r = board_team(c, d0, d1, shift)
        elif kind == 'downtime':
            r = board_downtime(c, d0, d1)
        elif kind == 'performance':
            r = board_performance(c, d0, d1)
        elif kind == 'spc':
            r = board_spc(c, user)
        else:
            raise HTTPException(404, _tr('没有这个报表'))
    return {'kind': kind, 'from': d0.isoformat(), 'to': d1.isoformat(), **r}


@router.post('/api/mes/spc/dispose')
def spc_dispose(body: dict = Body(...), user=Depends(perms.require('quality.ncr.create'))):
    """判异处置：开不合格品（NCR）或发质量安灯。"""
    act = body.get('action') or 'ncr'
    with db.engine.begin() as c:
        txt = _tr('SPC 判异：{ch} {st} {n}', ch=body.get('char') or '', st=body.get('station') or '', n=body.get('note') or '')
        if act == 'andon':
            eq = db.get(c, 'equipment', code=body.get('station') or '-')
            rid = raise_andon(c, 'quality', txt, equipment=eq['id'] if eq else None, station=body.get('station'), by=who(user))
            return {'ok': True, 'msg': _tr('已发质量安灯'), 'id': rid}
        rid = db.insert(c, 'ncr', {'station': body.get('station') or '', 'found_at': now(), 'found_by': who(user), 'qty': 1, 'source': 'manual', 'root_cause': txt[:1000],
                                   'status': 'open', 'disposition': 'pending'})
        return {'ok': True, 'msg': _tr('已开不合格品 {c}', c=db.get(c, 'ncr', rid)['code']), 'id': rid}


# ───────────────────────── 现场调度 ─────────────────────────
def _suggestions(c, items):
    """规则版调度建议（带置信度）：安灯超时没响应 → 升级；预检失败 → 通知整改 / 豁免；暂停超过预计时长 → 恢复或改派；拒收任务 → 改派推荐人。"""
    out_ = []
    t = now()
    for a in db.rows(c, 'andon', status='open'):
        m = (t - a['raised_at']).total_seconds() / 60 if a['raised_at'] else 0
        if m >= 10:
            out_.append({'kind': 'andon', 'id': a['id'], 'level': 'p0' if m >= 20 else 'p1', 'conf': 92 if m >= 20 else 78,
                         'text': _tr('安灯 {c} 已 {m} 分钟没人响应：建议升级到车间主任 / 维修组', c=a['code'], m=int(m))})
    for p in db.rows(c, 'op_pause', status='paused'):
        m = (t - p['start']).total_seconds() / 60
        if p['expect_min'] and m > p['expect_min']:
            out_.append({'kind': 'pause', 'id': p['id'], 'level': 'p1', 'conf': 85, 'text': _tr('{s} 暂停已 {m} 分钟，超过预计 {e} 分钟：确认能否恢复或改派', s=p['station'] or '', m=int(m), e=p['expect_min'])})
    from .floor import recommend
    for o in db.rows(c, 'wo_op', dispatch='rejected', limit=20):
        rec = recommend(c, o, 1)
        if rec:
            out_.append({'kind': 'reassign', 'id': o['id'], 'level': 'p1', 'conf': 80, 'employee': rec[0]['employee'],
                         'text': _tr('拒收任务 #{i}（{r}）：建议改派 {n}（{w}）', i=o['id'], r=o['reject_reason'] or '', n=rec[0]['name'], w=rec[0]['why'])})
    for r in items.get('checks_failed', []):
        out_.append({'kind': 'check', 'id': r['id'], 'level': 'p1', 'conf': 75, 'text': _tr('{s} 开工预检未通过：{e}', s=r['station'], e=(r['explain'] or '')[:60])})
    return out_[:20]


@router.get('/api/mes/command')
def command(user=Depends(current_user)):
    perms.check(user, 'page.mes.command')
    t = now()
    d0 = dt_of(today())
    with db.engine.connect() as c:
        ot, wt, rt = TABLES['wo_op'], TABLES['work_order'], TABLES['report']
        ops = [dict(r) for r in c.execute(sa.select(ot, wt.c.code.label('wo_code')).join(wt, wt.c.id == ot.c.work_order)
                                          .where(wt.c.status.in_(('released', 'in_progress')) & (ot.c.status != 'done'))).mappings()]
        attach_labels(c, 'wo_op', ops)
        wss = {w['group'] or w['code']: w for w in db.rows(c, 'workstation')}
        stations = []
        for o in ops:
            if o['status'] != 'running' and (o.get('dispatch') or 'pending') != 'paused':
                continue
            w = wss.get(o['station_group'])
            good = c.execute(sa.select(sa.func.coalesce(sa.func.sum(rt.c.qty_good), 0), sa.func.coalesce(sa.func.sum(rt.c.qty_ng), 0))
                             .where((rt.c.wo_op == o['id']) & (rt.c.start >= d0))).first()
            stations.append({'wo_op': o['id'], 'wo': o['wo_code'], 'station': (w or {}).get('code') or o['station_group'], 'process': (o.get('process__label') or '').split(' ', 1)[-1],
                             'good': int(good[0]), 'ng': int(good[1]), 'yield': _pct(int(good[0]), int(good[0]) + int(good[1])), 'paused': (o.get('dispatch') == 'paused'),
                             'assignee': o.get('assignee__label') or ''})
        counts = {'sent': sum(1 for o in ops if o.get('dispatch') == 'sent'), 'pending': sum(1 for o in ops if (o.get('dispatch') or 'pending') == 'pending' and o['plan_start']
                                                                                         and o['plan_start'] < d0 + timedelta(days=1)),
                  'rejected': sum(1 for o in ops if o.get('dispatch') == 'rejected')}
        fm = TABLES['floor_msg']
        msgs = db.rows(c, 'floor_msg', fm.c.time >= t - timedelta(days=3), order=fm.c.id.desc(), limit=100)
        attach_labels(c, 'floor_msg', msgs)
        andons = db.rows(c, 'andon', TABLES['andon'].c.status != 'closed', order=TABLES['andon'].c.id.desc(), limit=50)
        attach_labels(c, 'andon', andons)
        sc = TABLES['start_check']
        failed = db.rows(c, 'start_check', sc.c.time >= t - timedelta(hours=12), sc.c.result == 'fail', order=sc.c.id.desc(), limit=30)
        daily_pending = db.rows(c, 'worker_daily', status='submitted', limit=50)
        attach_labels(c, 'worker_daily', daily_pending)
        hi = TABLES['handover_item']
        items = db.rows(c, 'handover_item', hi.c.status != 'done', order=hi.c.id.desc(), limit=100)
        attach_labels(c, 'handover_item', items)
        missed = db.rows(c, 'shift_handover', TABLES['shift_handover'].c.status.in_(('missed', 'handed')), order=TABLES['shift_handover'].c.id.desc(), limit=30)
        attach_labels(c, 'shift_handover', missed)
        fai = db.rows(c, 'first_article', status='pending', limit=30)
        attach_labels(c, 'first_article', fai)
        sug = _suggestions(c, {'checks_failed': failed})
    inbox = [{'id': m['id'], 'kind': m['kind'], 'title': m['title'] or (m['content'] or '')[:40], 'content': m['content'], 'station': m['station'], 'from': m['from_user'],
              'level': m['level'], 'status': m['status'], 'read': m['read'], 'reply': m['reply'], 'time': db.jsonable(m['time'])} for m in msgs]
    inbox += [{'id': f"a{a['id']}", 'andon': a['id'], 'kind': 'andon', 'title': f"{a['code']} {a['description']}", 'station': a['station'] or a.get('equipment__label'),
               'from': a['raised_by'], 'level': 'p0' if a['status'] == 'open' and a['raised_at'] and (t - a['raised_at']).total_seconds() > 1200 else 'p1',
               'status': 'new' if a['status'] == 'open' else 'doing', 'read': False, 'time': db.jsonable(a['raised_at'])} for a in andons]
    inbox.sort(key=lambda x: x['time'] or '', reverse=True)
    return {'now': db.jsonable(t), 'stations': stations, 'counts': {**counts, 'p0': sum(1 for x in inbox if x['level'] == 'p0' and x['status'] != 'done'),
                                                                      'p1': sum(1 for x in inbox if x['level'] == 'p1' and x['status'] != 'done'),
                                                                      'unread': sum(1 for x in inbox if not x['read'] and x['status'] != 'done'),
                                                                      'daily': len(daily_pending), 'checks_failed': len(failed), 'fai': len(fai)},
            'inbox': inbox[:120], 'suggestions': sug, 'daily_pending': out(daily_pending), 'checks_failed': out(failed), 'fai_pending': out(fai),
            'handover_items': out(items), 'handovers': out(missed)}


@router.post('/api/mes/command/station')
def cmd_station(body: dict = Body(...), user=Depends(perms.require(P_CMD))):
    from .floor import _op_pause, _op_resume, _station_ctx
    from ..crud import run_action
    with db.engine.begin() as c:
        w, eq, op = _station_ctx(c, body.get('station') or '')
        if body.get('wo_op'):
            op = db.get(c, 'wo_op', int(body['wo_op']))
        need(op, _tr('这个工位没有在做的任务'))
        if body.get('action') == 'resume':
            r = run_action(c, 'wo_op', op, 'resume', {}, user, _op_resume)
        else:
            r = run_action(c, 'wo_op', op, 'pause', {'category': body.get('category') or 'people', 'note': body.get('note') or _tr('班长暂停'),
                                                     'expect_min': body.get('expect_min') or 15}, user, _op_pause)
    return {'ok': True, **(r or {})}


@router.post('/api/mes/command/urge')
def cmd_urge(body: dict = Body(...), user=Depends(perms.require(P_CMD))):
    with db.engine.begin() as c:
        if body.get('andon'):
            a = db.get(c, 'andon', int(body['andon']))
            need(a, _tr('安灯不存在'), 404)
            from .andon_route import match_route, send_step
            r = match_route(c, a)
            steps = db.rows(c, 'andon_route_step', order=TABLES['andon_route_step'].c.seq, route=r['id']) if r else []
            if r and steps:
                send_step(c, a, r, len(steps), 9, steps[-1], (now() - a['raised_at']).total_seconds() / 60 if a['raised_at'] else 0)
            else:
                notify(c, _tr('催办安灯 {c}：{d}', c=a['code'], d=a['description']), '', role='leader', level='urgent', link=f"/e/andon?id={a['id']}", source=_tr('现场调度'))
            return {'ok': True, 'msg': _tr('已催办')}
        if body.get('wo_op'):
            o = db.get(c, 'wo_op', int(body['wo_op']))
            need(o, _tr('任务不存在'), 404)
            if o['assignee']:
                wo = db.get(c, 'work_order', o['work_order'])
                notify_employee(c, o['assignee'], _tr('请尽快接收任务：{wo}-{s}', wo=wo['code'], s=o['seq']), level='warn', link='/station', source=_tr('现场调度'))
            return {'ok': True, 'msg': _tr('已催收')}
        if body.get('item'):
            it = db.get(c, 'handover_item', int(body['item']))
            need(it, _tr('事项不存在'), 404)
            if it['owner']:
                notify_employee(c, it['owner'], _tr('请处理交接遗留：{t}', t=it['content']), level='warn', link='/mes/command?tab=handover', source=_tr('现场调度'))
            return {'ok': True, 'msg': _tr('已催办')}
        # 一键催收：所有已下发未接收的任务
        n = 0
        for o in db.rows(c, 'wo_op', dispatch='sent'):
            if o['assignee']:
                wo = db.get(c, 'work_order', o['work_order'])
                notify_employee(c, o['assignee'], _tr('请尽快接收任务：{wo}-{s}', wo=wo['code'], s=o['seq']), level='warn', link='/station', source=_tr('现场调度'))
                n += 1
    return {'ok': True, 'msg': _tr('已催收 {n} 个任务', n=n)}


@router.post('/api/mes/command/send_pending')
def cmd_send_pending(user=Depends(perms.require(P_CMD, 'production.wo_op.dispatch'))):
    from .floor import dispatch_auto
    return dispatch_auto({'day': today().isoformat()}, user=user)


@router.post('/api/mes/inbox')
def inbox_post(body: dict = Body(...), user=Depends(current_user)):
    need((body.get('content') or '').strip(), _tr('请写内容'))
    with db.engine.begin() as c:
        rid = db.insert(c, 'floor_msg', {'station': body.get('station') or '', 'from_user': who(user), 'to_role': body.get('to_role') or 'leader', 'kind': body.get('kind') or 'text',
                                         'title': (body.get('title') or body['content'])[:60], 'content': body['content'], 'level': body.get('level') or 'p2', 'status': 'new',
                                         'read': False, 'time': now()}, raw=True)
        notify(c, _tr('现场消息：{s} {t}', s=body.get('station') or '', t=body['content'][:60]), body['content'], role=body.get('to_role') or 'leader',
               level='warn' if body.get('level') in ('p0', 'p1') else 'info', link='/mes/command?tab=inbox', source=_tr('现场调度'))
    return {'ok': True, 'id': rid}


@router.post('/api/mes/inbox/{mid}/reply')
def inbox_reply(mid: int, body: dict = Body(...), user=Depends(perms.require(P_CMD))):
    with db.engine.begin() as c:
        m = db.get(c, 'floor_msg', mid)
        need(m, _tr('消息不存在'), 404)
        db.update(c, 'floor_msg', mid, {'reply': body.get('text') or '', 'replied_by': who(user), 'replied_at': now(), 'read': True,
                                        'status': body.get('status') or 'done'}, raw=True)
        u = db.get(c, 'sys_user', username=m['from_user']) or db.get(c, 'sys_user', name=m['from_user'])
        notify(c, _tr('班长回复：{t}', t=(body.get('text') or '')[:60]), body.get('text') or '', user=u['username'] if u else None, role=None if u else 'operator',
               link='/station', source=_tr('现场调度'))
    return {'ok': True}


@router.post('/api/mes/inbox/{mid}/assign')
def inbox_assign(mid: int, body: dict = Body(...), user=Depends(perms.require(P_CMD))):
    with db.engine.begin() as c:
        m = db.get(c, 'floor_msg', mid)
        need(m, _tr('消息不存在'), 404)
        to = body.get('to') or ''
        need(to, _tr('请选择转派对象'))
        db.update(c, 'floor_msg', mid, {'assignee': to, 'status': 'doing', 'read': True}, raw=True)
        u = db.get(c, 'sys_user', username=to)
        notify(c, _tr('转派给你：{t}', t=m['title'] or ''), m['content'] or '', user=u['username'] if u else None, role=None if u else to, link='/mes/command?tab=inbox',
               source=_tr('现场调度'))
    return {'ok': True}


@router.post('/api/mes/inbox/read')
def inbox_read(body: dict = Body(default={}), user=Depends(perms.require(P_CMD))):
    with db.engine.begin() as c:
        ids = [int(x) for x in body.get('ids') or [] if str(x).isdigit()]
        fm = TABLES['floor_msg']
        q = fm.update().values(read=True)
        c.execute(q.where(fm.c.id.in_(ids)) if ids else q.where(fm.c.read.is_(False)))
    return {'ok': True}


@router.post('/api/mes/handover_item/{iid}/assign')
def item_assign(iid: int, body: dict = Body(...), user=Depends(perms.require(P_CMD))):
    with db.engine.begin() as c:
        it = db.get(c, 'handover_item', iid)
        need(it, _tr('事项不存在'), 404)
        need(body.get('owner'), _tr('请选择负责人'))
        db.update(c, 'handover_item', iid, {'owner': int(body['owner'])}, raw=True)
        notify_employee(c, int(body['owner']), _tr('交接遗留指派给你：{t}', t=it['content']), level='warn', source=_tr('现场调度'))
    return {'ok': True}


# ───────────────────────── 协同日志 ─────────────────────────
C_COLLAB = [('wo', '工单'), ('product', '产品'), ('qty', '计划数', {'num': True}), ('shops', '跨车间'), ('progress', '工序进度'), ('wip', '在制 WIP', {'num': True}),
            ('shipped', '已出货', {'num': True}), ('bottleneck', '瓶颈车间'), ('finish', '计划完成'), ('status', '状态', {'tag': True})]


def _shop_of(c, group, cache):
    if group in cache:
        return cache[group]
    w = db.get(c, 'workstation', group=group) or db.get(c, 'workstation', code=group or '-')
    ln = db.get(c, 'line', w['line']) if w and w['line'] else None
    s = db.get(c, 'workshop', ln['workshop']) if ln and ln['workshop'] else None
    cache[group] = s['name'] if s else (group or '—')
    return cache[group]


def collab_rows(c):
    wt, ot = TABLES['work_order'], TABLES['wo_op']
    wos = db.rows(c, 'work_order', wt.c.status.in_(('released', 'in_progress')), order=(wt.c.priority, wt.c.due), limit=200)
    attach_labels(c, 'work_order', wos)
    cache = {}
    ship = TABLES['shipment']
    kit = defaultdict(list)
    for k in db.rows(c, 'wo_kitting', TABLES['wo_kitting'].c.status == 'short'):
        kit[k['work_order']].append(k)
    rows = []
    for w in wos:
        ops = db.rows(c, 'wo_op', order=ot.c.seq, work_order=w['id'])
        if not ops:
            continue
        shops = []
        for o in ops:
            s = _shop_of(c, o['station_group'], cache)
            if s not in shops:
                shops.append(s)
        done = sum(1 for o in ops if o['status'] == 'done')
        wip, worst, worst_q = 0, None, 0
        prev = None
        for o in ops:
            if prev is not None:
                q = max(0, (prev['qty_good'] or 0) - (o['qty_good'] or 0) - (o['qty_ng'] or 0))
                wip += q
                if q > worst_q:
                    worst_q, worst = q, o
            prev = o
        shipped = c.execute(sa.select(sa.func.coalesce(sa.func.sum(ship.c.qty), 0)).where(ship.c.work_order == w['id'])).scalar() or 0
        fin = max((o['plan_end'] for o in ops if o['plan_end']), default=None)
        started = any(o['status'] in ('running', 'done') or (o['qty_good'] or 0) for o in ops)
        late = fin and w['due'] and fin > w['due']
        if kit.get(w['id']):
            st, tone = _tr('等料'), 'warn'
        elif not started:
            st, tone = _tr('未开始'), 'neutral'
        elif worst and worst_q >= max(10, (w['qty'] or 0) * 0.2) or late:
            st, tone = _tr('瓶颈'), 'bad'
        else:
            st, tone = _tr('正常'), 'ok'
        bott = _shop_of(c, worst['station_group'], cache) if worst and tone == 'bad' else ''
        rows.append({'id': w['id'], 'wo': w['code'], 'product': w.get('product__label'), 'qty': w['qty'], 'shops': ' → '.join(shops), 'progress': f'{done}/{len(ops)}',
                     'wip': wip, 'shipped': shipped, 'bottleneck': bott, 'finish': db.jsonable(fin)[:16] if fin else '', 'status': st, 'status_tone': tone,
                     'link': f"/mes/collab?wo={w['id']}"})
    return rows


@router.get('/api/mes/collab')
def collab(user=Depends(perms.require('mes.collab_log.read'))):
    with db.engine.connect() as c:
        rows = collab_rows(c)
    return {'kpis': [{'label': _tr('跨车间工单'), 'value': sum(1 for r in rows if '→' in r['shops'])}, {'label': _tr('瓶颈'), 'value': sum(1 for r in rows if r['status_tone'] == 'bad')},
                     {'label': _tr('等料'), 'value': sum(1 for r in rows if r['status_tone'] == 'warn')}, {'label': _tr('在制 WIP'), 'value': sum(r['wip'] for r in rows)}],
            **table_out(C_COLLAB, rows)}


@router.get('/api/mes/collab.csv', response_class=PlainTextResponse)
def collab_csv(user=Depends(perms.require('mes.collab_log.read'))):
    with db.engine.connect() as c:
        rows = collab_rows(c)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([_tr(x[1]) for x in C_COLLAB])
    for r in rows:
        w.writerow([r.get(x[0]) for x in C_COLLAB])
    return PlainTextResponse('﻿' + buf.getvalue(), media_type='text/csv; charset=utf-8', headers={'Content-Disposition': 'attachment; filename=collab.csv'})


@router.get('/api/mes/collab/{wid}')
def collab_detail(wid: int, user=Depends(perms.require('mes.collab_log.read'))):
    with db.engine.connect() as c:
        w = db.get(c, 'work_order', wid)
        need(w, _tr('工单不存在'), 404)
        cache = {}
        ops = db.rows(c, 'wo_op', order=TABLES['wo_op'].c.seq, work_order=wid)
        attach_labels(c, 'wo_op', ops)
        flow, prev = [], None
        for o in ops:
            wait = max(0, (prev['qty_good'] or 0) - (o['qty_good'] or 0) - (o['qty_ng'] or 0)) if prev else 0
            eq = None
            ws = db.get(c, 'workstation', group=o['station_group']) or db.get(c, 'workstation', code=o['station_group'] or '-')
            if ws and ws['equipment']:
                eq = db.get(c, 'equipment', ws['equipment'])
            repairs = db.rows(c, 'repair_order', TABLES['repair_order'].c.status.in_(('reported', 'assigned', 'repairing')), equipment=eq['id']) if eq else []
            flow.append({'seq': o['seq'], 'process': (o.get('process__label') or '').split(' ', 1)[-1], 'shop': _shop_of(c, o['station_group'], cache), 'status': o['status'],
                         'good': o['qty_good'], 'ng': o['qty_ng'], 'plan': o['qty_plan'], 'waiting': wait, 'assignee': o.get('assignee__label') or '',
                         'repairs': [{'id': r['id'], 'code': r['code']} for r in repairs]})
            prev = o
        ncrs = db.rows(c, 'ncr', work_order=wid, limit=20)
        logs = db.rows(c, 'collab_log', order=TABLES['collab_log'].c.id.desc(), work_order=wid, limit=50)
    return {'work_order': {'id': w['id'], 'code': w['code'], 'qty': w['qty'], 'due': db.jsonable(w['due'])}, 'flow': flow,
            'ncrs': [{'id': n['id'], 'code': n['code'], 'status': n['status']} for n in ncrs], 'logs': out(logs)}


@router.post('/api/mes/collab/{wid}/urge')
def collab_urge(wid: int, body: dict = Body(default={}), user=Depends(perms.require(P_CMD))):
    with db.engine.begin() as c:
        w = db.get(c, 'work_order', wid)
        need(w, _tr('工单不存在'), 404)
        txt = body.get('note') or _tr('请加快 {wo} 在 {s} 的流转', wo=w['code'], s=body.get('workshop') or '')
        db.insert(c, 'collab_log', {'work_order': wid, 'workshop': body.get('workshop') or '', 'kind': 'urge', 'content': txt, 'to_role': 'leader', 'by': who(user), 'time': now()}, raw=True)
        notify(c, _tr('跨车间催办：{wo}', wo=w['code']), txt, role='leader', level='warn', link=f'/mes/collab?wo={wid}', source=_tr('协同日志'))
    return {'ok': True, 'msg': _tr('已催办')}


@router.post('/api/mes/collab/{wid}/push')
def collab_push(wid: int, body: dict = Body(default={}), user=Depends(perms.require(P_CMD))):
    with db.engine.begin() as c:
        w = db.get(c, 'work_order', wid)
        need(w, _tr('工单不存在'), 404)
        txt = body.get('note') or _tr('{wo} 优先流转', wo=w['code'])
        stations = {o['station_group'] for o in db.rows(c, 'wo_op', work_order=wid) if o['status'] != 'done'}
        for s in stations:
            db.insert(c, 'floor_msg', {'station': s, 'from_user': who(user), 'to_role': 'operator', 'kind': 'system', 'title': txt[:60], 'content': txt, 'level': 'p1',
                                       'status': 'new', 'read': False, 'time': now()}, raw=True)
        db.insert(c, 'collab_log', {'work_order': wid, 'kind': 'push', 'content': txt, 'to_role': 'operator', 'by': who(user), 'time': now()}, raw=True)
    return {'ok': True, 'msg': _tr('已推送至 {n} 个工位', n=len(stations))}
