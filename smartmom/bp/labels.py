"""标签体系：编码规则引擎（固定字符 / 编码元素（截取 + 转换）/ 日期 / 流水号（进制、位数、起始、间距、按前缀分组））、实物标签校验、号码池、
产品 / 客户 / 工单标签类型 → 生成标签号进生产标签台账；原材料：字段对照码 + 二维码规则解析供应商条码 → LPN 注册（打印 / 使用 / 作废）。

    gen(c, rule_id, qty, ctx=None, commit=True) -> [标签号]     ctx = context_of(c, work_order=…) 或 {'material': 行, …}
    check(c, check_id, value, ctx=None) -> [不通过的原因]
    parse(c, qr_id, raw) -> {字段: 值}                           register_lpn(c, data, user) -> LPN 行
"""
import json
import math
import re
from datetime import datetime

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db, perms
from ..crud import action
from ..i18n import _tr
from ..schema import TABLES
from ..schema_bp import RM_FIELD
from . import policy
from .common import now, on_save, today, who

RADIX_CH = {'10': '0123456789', '16': '0123456789ABCDEF', '36': '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ', '34': '0123456789ABCDEFGHJKLMNPQRSTUVWXYZ'}
ONE = '0123456789ABCDEFGHIJKLMNOPQRSTUV'       # 一位日期码：月 1-9ABC、日 1-9A-V
P_REPRINT = 'label.reprint'


# ───────────────────────── 取值上下文 ─────────────────────────
def context_of(c, work_order=None, material=None, customer=None, line=None) -> dict:
    """编码元素的取值来源：work_order / material / line / workshop / plant / customer 各一行。"""
    ctx = {}
    wo = db.get(c, 'work_order', work_order) if work_order else None
    if wo:
        ctx['work_order'] = wo
        material = material or wo['product']
        line = line or wo.get('line')
        if not customer:
            from .prep import _customer_of
            customer = _customer_of(c, wo)
    if material:
        ctx['material'] = db.get(c, 'material', material) or {}
    if line:
        ctx['line'] = db.get(c, 'line', line) or {}
        if ctx['line'].get('workshop'):
            ctx['workshop'] = db.get(c, 'workshop', ctx['line']['workshop']) or {}
            if ctx['workshop'].get('plant'):
                ctx['plant'] = db.get(c, 'plant', ctx['workshop']['plant']) or {}
    if customer:
        ctx['customer'] = db.get(c, 'customer', customer) or {}
    return ctx


def _field(ctx, path):
    t, _, f = (path or '').strip().partition('.')
    v = (ctx.get(t) or {}).get(f or 'code')
    return '' if v is None else str(v)


def _expr(ctx, s):
    return re.sub(r'\{([a-z_]+\.[a-z_]+)\}', lambda m: _field(ctx, m.group(1)), s or '')


def element_value(c, el_id, ctx) -> str:
    el = db.get(c, 'bp_lb_element', el_id) or {}
    if el.get('etype') == 'fixed':
        return el.get('expr') or ''
    if el.get('etype') == 'expr':
        return _expr(ctx, el.get('expr'))
    return _field(ctx, el.get('source'))


def _cut(v, start, length):
    if not start and not length:
        return v
    s = int(start or 1)
    i = s - 1 if s > 0 else len(v) + s
    return v[max(0, i):max(0, i) + int(length)] if length else v[max(0, i):]


def _convert(c, conv_id, v):
    if not conv_id:
        return v
    ls = db.rows(c, 'bp_lb_convert_line', convert=conv_id, order=TABLES['bp_lb_convert_line'].c.seq)
    for ln in ls:
        if v == ln['from_val']:
            return ln['to_val']
    for ln in ls:
        v = v.replace(ln['from_val'], ln['to_val'])
    return v


def fmt_date(fmt, d=None) -> str:
    d = d or today()
    out = []
    for tok in re.findall(r'YYYY|YY|WW|MM|DD|Y|M|D|.', fmt or 'YYMMDD'):
        out.append({'YYYY': f'{d.year:04d}', 'YY': f'{d.year % 100:02d}', 'WW': f'{d.isocalendar()[1]:02d}', 'MM': f'{d.month:02d}', 'DD': f'{d.day:02d}',
                    'Y': str(d.year % 10), 'M': ONE[d.month], 'D': ONE[d.day]}.get(tok, tok))
    return ''.join(out)


def _radix(n, radix, width):
    ch = RADIX_CH.get(str(radix or '10'), RADIX_CH['10'])
    b = len(ch)
    s = ''
    while True:
        n, r = divmod(n, b)
        s = ch[r] + s
        if n == 0:
            break
    if width and len(s) > width:
        raise HTTPException(409, _tr('流水号超出 {w} 位', w=width))
    return s.rjust(width or 0, ch[0])


# ───────────────────────── 生成 ─────────────────────────
def gen(c, rule_id, qty=1, ctx=None, commit=True) -> list:
    rule = db.get(c, 'bp_lb_rule', rule_id)
    if not rule:
        raise HTTPException(400, _tr('没有这个编码规则'))
    segs = db.rows(c, 'bp_lb_rule_seg', rule=rule_id, order=TABLES['bp_lb_rule_seg'].c.seq)
    if not segs:
        raise HTTPException(400, _tr('编码规则 {c} 还没有编码段', c=rule['code']))
    ctx = ctx or {}
    parts = []          # (类型, 值或段)
    for s in segs:
        if s['seg'] == 'fixed':
            parts.append(('s', s['value'] or ''))
        elif s['seg'] == 'element':
            parts.append(('s', _convert(c, s.get('convert'), _cut(element_value(c, s['element'], ctx), s.get('cut_start'), s.get('cut_len')))))
        elif s['seg'] == 'date':
            parts.append(('s', _convert(c, s.get('convert'), fmt_date(s.get('date_fmt')))))
        else:
            parts.append(('n', s))
    ser = next((p[1] for p in parts if p[0] == 'n'), None)
    prefix = ''.join(p[1] for p in parts[:next((i for i, p in enumerate(parts) if p[0] == 'n'), len(parts))])
    out = []
    if ser is None:
        code = ''.join(p[1] for p in parts)
        out = [code] * int(qty)
    else:
        key = prefix if ser.get('serial_by_prefix') is not False else ''
        t = TABLES['bp_lb_serial']
        row = c.execute(sa.select(t).where((t.c.rule == rule_id) & (t.c.prefix == key)).limit(1)).mappings().first()
        start, step = int(ser.get('serial_start') or 1), int(ser.get('serial_step') or 1)
        cur = row['cur'] if row else start - step
        for _ in range(int(qty)):
            cur += step
            n = _radix(cur, ser.get('radix'), int(ser.get('serial_len') or 0))
            out.append(''.join(n if p[0] == 'n' else p[1] for p in parts))
        if commit:
            if row:
                c.execute(t.update().where(t.c.id == row['id']).values(cur=cur, at=now()))
            else:
                db.insert(c, 'bp_lb_serial', {'rule': rule_id, 'prefix': key, 'cur': cur, 'at': now()}, raw=True)
    fl = int(rule.get('fixed_len') or 0)
    bad = [x for x in out if fl and len(x) != fl]
    if bad:
        raise HTTPException(409, _tr('生成的标签号 {v} 长度 {n} 不等于规则固定长度 {f}', v=bad[0], n=len(bad[0]), f=fl))
    return out


def check(c, check_id, value, ctx=None) -> list:
    r = db.get(c, 'bp_lb_check', check_id)
    if not r:
        return []
    v, errs = str(value or ''), []
    if r.get('prefix') and not v.startswith(r['prefix']):
        errs.append(_tr('前缀应为 {p}', p=r['prefix']))
    if r.get('suffix') and not v.endswith(r['suffix']):
        errs.append(_tr('后缀应为 {p}', p=r['suffix']))
    if r.get('length') and len(v) != int(r['length']):
        errs.append(_tr('长度应为 {n}（实际 {m}）', n=r['length'], m=len(v)))
    if r.get('cut_value'):
        want = _expr(ctx or {}, r['cut_value'])
        got = _cut(v, r.get('cut_start'), r.get('cut_len'))
        if got != want:
            errs.append(_tr('截取部分应为 {w}（实际 {g}）', w=want, g=got))
    if r.get('regex'):
        try:
            if not re.fullmatch(r['regex'], v):
                errs.append(_tr('不符合正则 {r}', r=r['regex']))
        except re.error:
            errs.append(_tr('正则表达式写错了'))
    return errs


def preview(c, rule_id, ctx=None) -> str:
    try:
        return gen(c, rule_id, 1, ctx, commit=False)[0]
    except HTTPException as ex:
        return f'⚠ {ex.detail}'


def _refresh_preview(c, rule_id):
    if rule_id and db.rows(c, 'bp_lb_rule_seg', rule=rule_id, limit=1):
        db.update(c, 'bp_lb_rule', rule_id, {'preview': preview(c, rule_id, _demo_ctx(c))[:190]}, raw=True)


@on_save('bp_lb_rule')
def _rule_saved(c, rid, user, op):
    _refresh_preview(c, rid)


@on_save('bp_lb_rule_seg')
def _seg_saved(c, rid, user, op):
    _refresh_preview(c, (db.get(c, 'bp_lb_rule_seg', rid) or {}).get('rule'))


def _demo_ctx(c):
    wo = db.rows(c, 'work_order', order=TABLES['work_order'].c.id.desc(), limit=1)
    return context_of(c, work_order=wo[0]['id']) if wo else {}


@action('bp_lb_rule', 'preview')
def _rule_preview(c, r, body, user):
    p = preview(c, r['id'], _demo_ctx(c))
    db.update(c, 'bp_lb_rule', r['id'], {'preview': p[:190]}, raw=True)
    return {'msg': _tr('预览：{p}（按最近一张工单取值，不占流水号）', p=p)}


@action('bp_lb_rule', 'trial')
def _rule_trial(c, r, body, user):
    qty = max(1, min(50, int(float(body.get('qty') or 3))))
    ctx = context_of(c, work_order=int(body['work_order'])) if body.get('work_order') else _demo_ctx(c)
    codes = gen(c, r['id'], qty, ctx, commit=True)
    return {'msg': _tr('已生成并占用 {n} 个流水号', n=len(codes)), 'text': '\n'.join(codes), 'codes': codes}


@action('bp_lb_check', 'test')
def _check_test(c, r, body, user):
    ctx = context_of(c, material=int(body['material'])) if body.get('material') else {}
    errs = check(c, r['id'], body.get('value'), ctx)
    return {'msg': _tr('校验通过') if not errs else _tr('不通过：{e}', e=_tr('；').join(errs)), 'ok': not errs, 'errors': errs}


# ───────────────────────── 号码池 ─────────────────────────
def pool_recount(c, pid):
    ns = db.rows(c, 'bp_lb_pool_no', pool=pid)
    used = sum(1 for x in ns if x['assigned'])
    db.update(c, 'bp_lb_pool', pid, {'total': len(ns), 'used': used, 'free': len(ns) - used}, raw=True)


@action('bp_lb_pool', 'import_nos')
def _pool_import(c, r, body, user):
    nos = [x.strip() for x in str(body.get('nos') or '').replace(',', '\n').splitlines() if x.strip()]
    if not nos and body.get('count'):
        start, cnt, width = int(float(body.get('start') or 1)), int(float(body['count'])), int(float(body.get('width') or 6))
        if cnt > 100000:
            raise HTTPException(400, _tr('一次最多导入 100000 个'))
        nos = [f"{body.get('prefix') or ''}{str(start + i).rjust(width, '0')}" for i in range(cnt)]
    if not nos:
        raise HTTPException(400, _tr('请填写号码或号段'))
    t = TABLES['bp_lb_pool_no']
    have = set(c.execute(sa.select(t.c.no).where(t.c.no.in_(nos))).scalars())
    add = [n for n in dict.fromkeys(nos) if n not in have]
    if add:
        c.execute(t.insert(), [{'pool': r['id'], 'no': n, 'assigned': False, 'created_at': now(), 'updated_at': now()} for n in add])
    pool_recount(c, r['id'])
    return {'msg': _tr('导入 {n} 个号码（重复跳过 {m} 个）', n=len(add), m=len(nos) - len(add))}


def pool_take(c, pid, qty, wo_id, user) -> list:
    t = TABLES['bp_lb_pool_no']
    rows = c.execute(sa.select(t.c.id, t.c.no).where((t.c.pool == pid) & (t.c.assigned.is_(False))).order_by(t.c.id).limit(int(qty))).all()
    if len(rows) < int(qty):
        raise HTTPException(409, _tr('号码池剩余 {n} 个，不够分配 {q} 个', n=len(rows), q=qty))
    c.execute(t.update().where(t.c.id.in_([x[0] for x in rows])).values(assigned=True, work_order=wo_id, assigned_by=who(user), assigned_at=now()))
    pool_recount(c, pid)
    return [x[1] for x in rows]


@action('bp_lb_pool', 'assign')
def _pool_assign(c, r, body, user):
    if not body.get('work_order') or not body.get('qty'):
        raise HTTPException(400, _tr('请选择工单并填写个数'))
    nos = pool_take(c, r['id'], int(float(body['qty'])), int(body['work_order']), user)
    return {'msg': _tr('已分配 {n} 个：{a} … {b}', n=len(nos), a=nos[0], b=nos[-1])}


# ───────────────────────── 工单标签 ─────────────────────────
def gen_for_wo(c, row, qty, user) -> list:
    """按工单标签类型生成标签号（规则：行上的 > 标签类型的；号码池方式从号码池分配），记进生产标签台账。"""
    wo = db.get(c, 'work_order', row['work_order'])
    lt = db.get(c, 'bp_lb_type', row['lb_type']) or {}
    std = int(row.get('std_qty') or lt.get('std_qty') or 1)
    if not qty:
        qty = math.ceil((wo['qty'] or 0) / max(1, std)) - int(row.get('generated') or 0)
    qty = int(qty)
    if qty <= 0:
        raise HTTPException(409, _tr('这张工单的标签已经生成够了'))
    if qty > 5000:
        raise HTTPException(400, _tr('一次最多生成 5000 个'))
    if lt.get('gen') == 'pool' and lt.get('pool'):
        codes = pool_take(c, lt['pool'], qty, wo['id'], user)
    else:
        rule = row.get('rule') or lt.get('rule')
        if not rule:
            raise HTTPException(400, _tr('没有编码规则：请在工单标签类型或生产标签类型上指定'))
        codes = gen(c, rule, qty, context_of(c, work_order=wo['id']), commit=True)
    chk = row.get('check') or lt.get('check')
    if chk:          # 生成后先按实物标签校验规则自检，规则配得不一致时当场发现
        ctx = context_of(c, work_order=wo['id'])
        bad = [(x, check(c, chk, x, ctx)) for x in codes[:3]]
        bad = [b for b in bad if b[1]]
        if bad:
            raise HTTPException(409, _tr('生成的标签号 {v} 不符合校验规则：{e}', v=bad[0][0], e=_tr('；').join(bad[0][1])))
    t = TABLES['bp_label']
    dup = set(c.execute(sa.select(t.c.code).where(t.c.code.in_(codes))).scalars())
    if dup:
        raise HTTPException(409, _tr('标签号 {v} 已存在（规则流水号被改小了？）', v=sorted(dup)[0]))
    c.execute(t.insert(), [{'code': x, 'lb_type': row['lb_type'], 'use': row.get('use') or lt.get('use') or 'sn', 'work_order': wo['id'], 'product': wo['product'],
                            'qty': std, 'status': 'new', 'print_n': 0, 'by': who(user), 'at': now(), 'created_at': now(), 'updated_at': now()} for x in codes])
    db.update(c, 'bp_wo_lbtype', row['id'], {'generated': int(row.get('generated') or 0) + len(codes)}, raw=True)
    return codes


@action('bp_wo_lbtype', 'gen')
def _wo_gen(c, r, body, user):
    codes = gen_for_wo(c, r, int(float(body['qty'])) if body.get('qty') else None, user)
    return {'msg': _tr('已生成 {n} 个标签号：{a} … {b}', n=len(codes), a=codes[0], b=codes[-1]), 'codes': codes[:200]}


@action('bp_label', 'print')
def _label_print(c, r, body, user):
    db.update(c, 'bp_label', r['id'], {'status': 'printed', 'print_n': int(r.get('print_n') or 0) + 1}, raw=True)
    return {'msg': _tr('已记打印（第 {n} 次）', n=int(r.get('print_n') or 0) + 1)}


@action('bp_label', 'scrap')
def _label_scrap(c, r, body, user):
    db.update(c, 'bp_label', r['id'], {'status': 'scrap', 'bound': (body.get('note') or '')[:190] or r.get('bound')}, raw=True)
    return {'msg': _tr('已报废')}


# ───────────────────────── 原材料：二维码解析 / LPN ─────────────────────────
def _sep(s):
    return (s or ',').replace('{GS}', '\x1d').replace('{RS}', '\x1e').replace('\\t', '\t')


def parse(c, qr_id, raw) -> dict:
    qr = db.get(c, 'bp_rm_qr', qr_id)
    if not qr:
        raise HTTPException(400, _tr('没有这个二维码规则'))
    raw = (raw or qr.get('sample') or '').strip()
    if not raw:
        raise HTTPException(400, _tr('请输入条码内容'))
    segs = db.rows(c, 'bp_rm_qr_seg', qr=qr_id, order=TABLES['bp_rm_qr_seg'].c.seq)
    out = {}
    fmt = qr.get('fmt') or 'delimited'
    if fmt == 'delimited':
        parts = raw.split(_sep(qr.get('sep')))
        for s in segs:
            i = int(s.get('pos') or 0) - 1
            if 0 <= i < len(parts):
                out[s['field']] = parts[i].strip()
    elif fmt == 'fixed':
        for s in segs:
            st, ln = int(s.get('start') or 1) - 1, int(s.get('length') or 0)
            out[s['field']] = raw[st:st + ln].strip() if ln else raw[st:].strip()
    elif fmt == 'keyed':
        keys = sorted(((m['key'], m['field'], m.get('date_fmt')) for m in db.rows(c, 'bp_rm_map_line', map=qr.get('map'))), key=lambda x: -len(x[0]))
        if not keys:
            raise HTTPException(400, _tr('标识符格式要选字段对照码'))
        for tok in re.split('[' + re.escape(_sep(qr.get('sep'))) + '\x1d\x1e]', raw):
            tok = tok.strip()
            for k, f, _df in keys:
                if tok.startswith(k):
                    out[f] = tok[len(k):]
                    break
    else:
        try:
            obj = json.loads(raw)
        except ValueError:
            raise HTTPException(400, _tr('条码内容不是 JSON'))
        names = {m['key']: m['field'] for m in db.rows(c, 'bp_rm_map_line', map=qr.get('map'))} if qr.get('map') else {}
        for k, v in obj.items():
            out[names.get(k, k)] = str(v)
    out.pop('ignore', None)
    if 'qty' in out:
        try:
            out['qty'] = float(str(out['qty']).replace(',', ''))
        except ValueError:
            out['qty'] = None
    if out.get('mfg_date'):
        df = (qr.get('date_fmt') or 'YYYYMMDD').replace('YYYY', '%Y').replace('YY', '%y').replace('MM', '%m').replace('DD', '%d')
        try:
            out['mfg_date'] = datetime.strptime(out['mfg_date'], df).date().isoformat()
        except ValueError:
            out['mfg_date'] = None
    out['_raw'] = raw
    return out


def register_lpn(c, qr, data, user, source='qr') -> dict:
    mat = db.get(c, 'material', code=data.get('material')) if data.get('material') else None
    sup = (db.get(c, 'supplier', code=data.get('supplier')) if data.get('supplier') else None) or (db.get(c, 'supplier', (qr or {}).get('supplier'))
                                                                                                  if (qr or {}).get('supplier') else None)
    lpn = data.get('lpn')
    if not lpn:
        rule = (qr or {}).get('lpn_rule')
        if rule:
            lpn = gen(c, rule, 1, context_of(c, material=mat['id'] if mat else None), commit=True)[0]
        else:
            n = c.execute(sa.select(sa.func.count()).select_from(TABLES['bp_lpn'])).scalar() or 0
            lpn = 'L' + now().strftime('%y%m%d') + f'{n + 1:06d}'
    if db.get(c, 'bp_lpn', lpn=lpn):
        raise HTTPException(409, _tr('LPN {v} 已注册', v=lpn))
    rid = db.insert(c, 'bp_lpn', {'lpn': lpn, 'kind': (qr or {}).get('lpn_kind') or 'detail', 'material': mat['id'] if mat else None, 'supplier': sup['id'] if sup else None,
                                  'sup_part': data.get('sup_part'), 'mfr_part': data.get('mfr_part'), 'origin': data.get('origin'), 'mfg_date': data.get('mfg_date'),
                                  'dc': data.get('dc'), 'lot': data.get('lot'), 'qty': data.get('qty'), 'po': data.get('po'), 'source': source, 'status': 'new',
                                  'raw': (data.get('_raw') or '')[:190]})
    return db.get(c, 'bp_lpn', rid)


@action('bp_rm_qr', 'parse')
def _qr_parse(c, r, body, user):
    data = parse(c, r['id'], body.get('raw'))
    show = {k: v for k, v in data.items() if not k.startswith('_')}
    names = {k: _tr(v) for k, v in RM_FIELD.items()}
    text = '\n'.join(_tr('{n}：{v}', n=names.get(k, k), v=v) for k, v in show.items())
    if str(body.get('register') or '0') == '1':
        lp = register_lpn(c, r, data, user)
        text += '\n' + _tr('已注册 LPN {v}', v=lp['lpn'])
    return {'msg': _tr('解析出 {n} 个字段', n=len(show)), 'text': text, 'data': show}


@action('bp_lpn', 'print')
def _lpn_print(c, r, body, user):
    if r.get('printed') and policy.on(c, 'label.lpn_print_once'):
        perms.check(user, P_REPRINT)
    db.update(c, 'bp_lpn', r['id'], {'printed': True, 'print_n': int(r.get('print_n') or 0) + 1, 'printed_by': who(user), 'printed_at': now()}, raw=True)
    return {'msg': _tr('已记打印（第 {n} 次）', n=int(r.get('print_n') or 0) + 1)}


@action('bp_lpn', 'use')
def _lpn_use(c, r, body, user):
    db.update(c, 'bp_lpn', r['id'], {'used': True, 'used_by': who(user), 'used_at': now(), 'status': 'used', 'receipt': (body.get('note') or r.get('receipt') or '')[:190] or None},
              raw=True)
    return {'msg': _tr('已登记使用')}


@action('bp_lpn', 'void')
def _lpn_void(c, r, body, user):
    db.update(c, 'bp_lpn', r['id'], {'status': 'void'}, raw=True)
    return {'msg': _tr('已作废')}


def batch_simple(c, count, rule=None, kind='simple', user=None) -> list:
    """批量生成简易序列 / 容器 LPN（先打印、后绑定物料）。"""
    count = int(count)
    if count < 1 or count > 2000:
        raise HTTPException(400, _tr('一次 1–2000 个'))
    if rule:
        codes = gen(c, int(rule), count, {}, commit=True)
    else:
        base = now().strftime('%y%m%d')
        t = TABLES['bp_lpn']
        n0 = c.execute(sa.select(sa.func.count()).select_from(t).where(t.c.lpn.like(f'S{base}%'))).scalar() or 0
        codes = [f'S{base}{n0 + i + 1:05d}' for i in range(count)]
    for x in codes:
        if db.get(c, 'bp_lpn', lpn=x):
            raise HTTPException(409, _tr('LPN {v} 已注册', v=x))
        db.insert(c, 'bp_lpn', {'lpn': x, 'kind': kind if kind in ('simple', 'pack', 'return', 'detail') else 'simple', 'source': 'batch', 'status': 'new'}, raw=True)
    return codes
