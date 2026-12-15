"""产品配置：特性库 / 特性值、配置 BOM（每行一个选配条件）、产品变体（按选配算出用到的行 → 生成变体物料和变体 EBOM）。

选配条件写法：`特性=值`、`特性!=值`、`特性 IN (值1,值2)`，用 AND / OR 组合（AND 优先），空 = 所有变体都用；数值特性可以用 `>`、`<`、`>=`、`<=`。"""
import re

from fastapi import HTTPException

from .. import db
from ..crud import action
from ..i18n import _tr
from ..schema import TABLES
from . import common as K
from .common import on_save

ATOM = re.compile(r'^\s*([A-Za-z0-9_\-]+)\s*(!=|>=|<=|=|>|<|\bIN\b)\s*(.+?)\s*$', re.I)


def _atom(a, choice):
    m = ATOM.match(a)
    if not m:
        raise HTTPException(400, _tr('选配条件看不懂：{a}', a=a))
    f, op, v = m.group(1).upper(), m.group(2).upper(), m.group(3).strip()
    have = choice.get(f)
    if op == 'IN':
        vals = {x.strip().upper() for x in v.strip('()').split(',') if x.strip()}
        hv = {str(x).upper() for x in (have if isinstance(have, list) else [have])} if have is not None else set()
        return bool(hv & vals)
    if op in ('>', '<', '>=', '<='):
        try:
            x, y = float(have), float(v)
        except (TypeError, ValueError):
            return False
        return {'>': x > y, '<': x < y, '>=': x >= y, '<=': x <= y}[op]
    hv = {str(x).upper() for x in (have if isinstance(have, list) else [have])} if have is not None else set()
    return (v.upper() in hv) if op == '=' else (v.upper() not in hv)


def match(cond, choice):
    cond = (cond or '').strip()
    if not cond:
        return True
    for part in re.split(r'\s+OR\s+', cond, flags=re.I):
        if all(_atom(a, choice) for a in re.split(r'\s+AND\s+', part, flags=re.I) if a.strip()):
            return True
    return False


def _features(c, cb):
    codes = [x.strip().upper() for x in (cb['features'] or '').replace('，', ',').split(',') if x.strip()]
    out = []
    for code in codes:
        f = db.get(c, 'plm_feature', code=code)
        K.need(f, _tr('特性 {c} 不存在', c=code))
        out.append(f)
    return out


@on_save('plm_cbom_line')
def _cl_saved(c, rid, user, op):
    ln = db.get(c, 'plm_cbom_line', rid)
    cb = db.get(c, 'plm_cbom', ln['cbom'])
    K.need(ln['component'] != cb['product'], _tr('子件不能是产品自己'))
    if ln['cond']:
        fs = {f['code'].upper() for f in _features(c, cb)}
        for part in re.split(r'\s+(?:AND|OR)\s+', ln['cond'], flags=re.I):
            m = ATOM.match(part)
            K.need(m, _tr('选配条件看不懂：{a}', a=part))
            K.need(m.group(1).upper() in fs, _tr('条件里的特性 {f} 不在这个配置 BOM 的适用特性里', f=m.group(1)))


@action('plm_cbom', 'release')
def _cb_release(c, cb, body, user):
    K.need(K.lines(c, 'plm_cbom_line', 'cbom', cb['id']), _tr('还没有明细'))
    _features(c, cb)
    db.update(c, 'plm_cbom', cb['id'], {'status': 'released'}, raw=True)
    db.update(c, 'material', cb['product'], {'variants': True}, raw=True)
    return {'msg': _tr('配置 BOM 已发布')}


def resolve(c, cb, choice):
    """补默认值、校验，返回 (规范化的选配 {特性: 值}, 说明文字, 物料编码后缀列表)。"""
    norm, text, suffix = {}, [], []
    fv = TABLES['plm_feature_value']
    for f in _features(c, cb):
        code = f['code'].upper()
        vals = db.rows(c, 'plm_feature_value', fv.c.feature == f['id'], order=fv.c.seq)
        v = choice.get(code) if code in choice else choice.get(f['code'])
        if v in (None, '', []):
            d = next((x for x in vals if x['is_default']), None)
            K.need(d or f['ftype'] == 'number', _tr('特性 {f} 没有选值', f=f['name']))
            v = d['code'] if d else None
        if f['ftype'] == 'number':
            K.need(v is not None, _tr('特性 {f} 要填数值', f=f['name']))
            norm[code] = float(v)
            text.append(f"{f['name']}={v:g}{f['unit'] or ''}" if isinstance(v, (int, float)) else f"{f['name']}={v}")
            suffix.append(str(v))
            continue
        vs = v if isinstance(v, list) else [v]
        if f['ftype'] == 'option':
            K.need(len(vs) == 1, _tr('特性 {f} 只能选一个值', f=f['name']))
        names = []
        for one in vs:
            hit = next((x for x in vals if x['code'].upper() == str(one).upper()), None)
            K.need(hit, _tr('特性 {f} 没有值 {v}', f=f['name'], v=one))
            names.append(hit['name'])
            suffix.append(hit['suffix'] or hit['code'])
        norm[code] = [x.upper() for x in map(str, vs)] if f['ftype'] == 'multi' else str(vs[0]).upper()
        text.append(f"{f['name']}={'/'.join(names)}")
    return norm, ', '.join(text), suffix


@action('plm_variant', 'generate')
def _generate(c, v, body, user):
    cb = db.get(c, 'plm_cbom', v['cbom'])
    K.need(cb and cb['status'] == 'released', _tr('配置 BOM 还没发布'), 409)
    choice = {str(k).upper(): x for k, x in (v['choice'] or {}).items()}
    norm, text, suffix = resolve(c, cb, choice)
    lines = [ln for ln in K.lines(c, 'plm_cbom_line', 'cbom', cb['id']) if match(ln['cond'], norm)]
    K.need(lines, _tr('这个选配没有用到任何一行'), 409)
    base = db.get(c, 'material', cb['product'])
    code = (base['code'] + '-' + '-'.join(s for s in suffix if s))[:60]
    mt = TABLES['material']
    m = db.rows(c, 'material', mt.c.code == code, limit=1)
    if m:
        mid = m[0]['id']
    else:
        mid = db.insert(c, 'material', {'code': code, 'name': _tr('{n}（{t}）', n=base['name'], t=text)[:190], 'spec': text[:190], 'unit': base['unit'], 'mtype': base['mtype'],
                                        'category': base.get('category'), 'price': base.get('price'), 'can_sell': True, 'lifecycle': 'new'}, raw=True)
    et = TABLES['plm_ebom']
    ver = 'A'
    while db.rows(c, 'plm_ebom', et.c.product == mid, et.c.version == ver, limit=1):
        ver = chr(ord(ver) + 1)
    eid = db.insert(c, 'plm_ebom', {'product': mid, 'version': ver, 'base_qty': 1, 'status': 'draft', 'remark': _tr('配置 BOM {c} 选配：{t}', c=cb['code'], t=text)})
    for i, ln in enumerate(lines):
        db.insert(c, 'plm_ebom_line', {'ebom': eid, 'seq': (i + 1) * 10, 'component': ln['component'], 'qty': ln['qty'], 'unit': (db.get(c, 'material', ln['component']) or {}).get('unit'),
                                       'special': 'none', 'remark': ln['cond'] or None}, raw=True)
    db.update(c, 'plm_ebom', eid, {'lines_n': len(lines)}, raw=True)
    db.update(c, 'plm_variant', v['id'], {'choice': norm, 'choice_text': text[:190], 'material': mid, 'ebom': eid, 'lines_n': len(lines), 'status': 'generated'}, raw=True)
    return {'msg': _tr('已生成变体物料 {m} 和设计 BOM（{n} 行，草稿）', m=code, n=len(lines)), 'id': mid}
