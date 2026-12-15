"""产品与物模型（TSL）：属性 / 服务 / 事件的规整与校验、取值转换、JSON 导入导出、属性 → 采集点映射。

物模型 JSON（thing_product.tsl）：
  {"properties": [{"id", "name", "type": int|float|bool|enum|text, "unit", "min", "max", "step", "enum": {"值": "显示"},
                   "access": "r"|"rw", "tag": "采集点路径（读）", "wtag": "写入点路径（空 = 同 tag）", "role": 点位用途, "history": true, "desc"}],
   "services":   [{"id", "name", "input": [参数], "output": [参数], "call": "async"|"sync", "danger": false, "tag": "写入点路径（采集点表接入时）",
                   "value": 写入的固定值（没有输入参数时）, "desc"}],
   "events":     [{"id", "name", "level": info|warn|fault, "output": [参数], "desc"}]}
  参数：{"id", "name", "type", "unit", "min", "max", "enum", "required"}
导出文件：{"format": "smartmom-thing-model/1", "product": {code, name, node_type, protocol}, "properties": …, "services": …, "events": …}
"""
from ..i18n import _tr
import json
import re

from fastapi import HTTPException

from .. import db

FORMAT = 'smartmom-thing-model/1'
DTYPES = {'int': '整数', 'float': '小数', 'bool': '布尔', 'enum': '枚举', 'text': '文本'}
ACCESS = {'r': '只读', 'rw': '读写'}
CALL = {'async': '异步', 'sync': '同步'}
LEVELS = ('info', 'warn', 'fault')
ROLES = ('state', 'alarm', 'count', 'power', 'energy', 'load', 'temp', 'vib', 'pressure', 'current', 'quality', 'other')
IDENT = re.compile(r'^[A-Za-z_][A-Za-z0-9_]{0,47}$')
TYPE_ALIAS = {'integer': 'int', 'int32': 'int', 'long': 'int', 'double': 'float', 'decimal': 'float', 'number': 'float', 'boolean': 'bool',
              'string': 'text', 'str': 'text', 'enumeration': 'enum'}


def _num(v):
    if v in (None, ''):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _enum(v):
    if isinstance(v, dict):
        return {str(k): str(x) for k, x in v.items() if str(k) != ''}
    if isinstance(v, list):          # [{"value": "1", "text": "运行"}] 或 ["停", "运行"]
        out = {}
        for i, x in enumerate(v):
            if isinstance(x, dict):
                k = x.get('value', x.get('id', i))
                out[str(k)] = str(x.get('text') or x.get('name') or x.get('label') or k)
            else:
                out[str(i)] = str(x)
        return out
    return {}


def norm_param(p: dict, errs: list, where: str) -> dict | None:
    if not isinstance(p, dict):
        errs.append(_tr('{w}：参数格式不对', w=where))
        return None
    pid = str(p.get('id') or p.get('identifier') or '').strip()
    if not IDENT.match(pid):
        errs.append(_tr('{w}：标识符“{i}”不合法（字母或下划线开头，只能有字母、数字、下划线，最长 48）', w=where, i=pid))
        return None
    t = str(p.get('type') or p.get('dtype') or 'float').lower()
    t = TYPE_ALIAS.get(t, t)
    if t not in DTYPES:
        errs.append(_tr('{w}：{i} 的数据类型“{t}”不支持', w=where, i=pid, t=t))
        t = 'text'
    out = {'id': pid, 'name': str(p.get('name') or pid)[:60], 'type': t}
    if p.get('unit'):
        out['unit'] = str(p['unit'])[:20]
    lo, hi = _num(p.get('min')), _num(p.get('max'))
    if t in ('int', 'float'):
        if lo is not None:
            out['min'] = lo
        if hi is not None:
            out['max'] = hi
        if lo is not None and hi is not None and lo > hi:
            errs.append(_tr('{w}：{i} 的最小值大于最大值', w=where, i=pid))
        st = _num(p.get('step'))
        if st:
            out['step'] = st
    if t == 'enum':
        out['enum'] = _enum(p.get('enum') or p.get('enumList'))
        if not out['enum']:
            errs.append(_tr('{w}：枚举 {i} 没有可选值', w=where, i=pid))
    elif t == 'bool' and p.get('enum'):
        out['enum'] = _enum(p.get('enum'))
    if p.get('required'):
        out['required'] = True
    if p.get('desc'):
        out['desc'] = str(p['desc'])[:200]
    return out


def norm_tsl(tsl) -> tuple[dict, list[str]]:
    """规整物模型：返回 (物模型, 错误列表)。标识符在属性 / 服务 / 事件里都不能重复。"""
    if isinstance(tsl, str):
        try:
            tsl = json.loads(tsl or '{}')
        except ValueError:
            return {'properties': [], 'services': [], 'events': []}, [_tr('物模型不是合法的 JSON')]
    tsl = tsl if isinstance(tsl, dict) else {}
    errs: list[str] = []
    seen: set = set()
    props, svcs, evs = [], [], []
    for p in tsl.get('properties') or []:
        x = norm_param(p, errs, _tr('属性'))
        if not x:
            continue
        if x['id'] in seen:
            errs.append(_tr('标识符重复：{i}', i=x['id']))
            continue
        seen.add(x['id'])
        x['access'] = 'rw' if str(p.get('access') or p.get('rw') or 'r').lower() in ('rw', 'w', 'write', 'readwrite', 'true', '1') else 'r'
        for k in ('tag', 'wtag'):
            if p.get(k):
                x[k] = str(p[k]).strip()[:200]
        role = str(p.get('role') or '').strip()
        if role in ROLES:
            x['role'] = role
        x['history'] = p.get('history') is not False
        props.append(x)
    for s in tsl.get('services') or tsl.get('functions') or []:
        x = norm_param({**s, 'type': 'text'}, errs, _tr('服务')) if isinstance(s, dict) else None
        if not x:
            continue
        if x['id'] in seen:
            errs.append(_tr('标识符重复：{i}', i=x['id']))
            continue
        seen.add(x['id'])
        x.pop('type', None)
        x.pop('unit', None)
        x['input'] = [y for y in (norm_param(q, errs, _tr('服务 {i} 输入', i=x['id'])) for q in s.get('input') or s.get('inputs') or []) if y]
        x['output'] = [y for y in (norm_param(q, errs, _tr('服务 {i} 输出', i=x['id'])) for q in s.get('output') or s.get('outputs') or []) if y]
        x['call'] = 'sync' if str(s.get('call') or '') == 'sync' else 'async'
        if s.get('danger'):
            x['danger'] = True
        if s.get('tag'):
            x['tag'] = str(s['tag']).strip()[:200]
        if s.get('value') not in (None, ''):
            x['value'] = s['value']
        svcs.append(x)
    for e in tsl.get('events') or []:
        x = norm_param({**e, 'type': 'text'}, errs, _tr('事件')) if isinstance(e, dict) else None
        if not x:
            continue
        if x['id'] in seen:
            errs.append(_tr('标识符重复：{i}', i=x['id']))
            continue
        seen.add(x['id'])
        x.pop('type', None)
        x.pop('unit', None)
        x['level'] = e.get('level') if e.get('level') in LEVELS else 'info'
        x['output'] = [y for y in (norm_param(q, errs, _tr('事件 {i} 输出', i=x['id'])) for q in e.get('output') or e.get('outputs') or []) if y]
        evs.append(x)
    return {'properties': props, 'services': svcs, 'events': evs}, errs


def tsl_of(product) -> dict:
    t = (product or {}).get('tsl')
    if isinstance(t, str):
        try:
            t = json.loads(t)
        except ValueError:
            t = None
    t = t if isinstance(t, dict) else {}
    return {'properties': list(t.get('properties') or []), 'services': list(t.get('services') or []), 'events': list(t.get('events') or [])}


def find(tsl: dict, ident: str):
    """(类别, 定义)：类别 = property / service / event；没有返回 (None, None)。"""
    for kind, key in (('property', 'properties'), ('service', 'services'), ('event', 'events')):
        for x in tsl.get(key) or []:
            if x.get('id') == ident:
                return kind, x
    return None, None


def coerce(p: dict, v, check_range=True):
    """按参数定义把值转成对应类型；不合法抛 ValueError（带中文说明）。"""
    t = p.get('type') or 'float'
    name = p.get('name') or p.get('id')
    if v is None or v == '':
        raise ValueError(_tr('{n} 没有填值', n=name))
    if t == 'bool':
        if isinstance(v, bool):
            return v
        s = str(v).strip().lower()
        if s in ('1', 'true', 'on', 'yes', '开', '是'):
            return True
        if s in ('0', 'false', 'off', 'no', '关', '否'):
            return False
        for k, lab in (p.get('enum') or {}).items():
            if s == str(lab).lower():
                return str(k).lower() in ('1', 'true')
        raise ValueError(_tr('{n} 要填 true / false', n=name))
    if t == 'enum':
        en = p.get('enum') or {}
        s = str(v)
        if s.endswith('.0') and s[:-2] in en:
            s = s[:-2]
        if s in en:
            return int(s) if re.fullmatch(r'-?\d+', s) else s
        for k, lab in en.items():
            if s == lab:
                return int(k) if re.fullmatch(r'-?\d+', k) else k
        raise ValueError(_tr('{n} 只能是：{v}', n=name, v=', '.join(f'{k}={x}' for k, x in en.items())))
    if t in ('int', 'float'):
        try:
            x = float(v)
        except (TypeError, ValueError):
            raise ValueError(_tr('{n} 要填数字', n=name))
        if t == 'int':
            if not float(x).is_integer():
                raise ValueError(_tr('{n} 要填整数', n=name))
            x = int(x)
        if check_range:
            lo, hi = p.get('min'), p.get('max')
            if lo is not None and x < lo or hi is not None and x > hi:
                raise ValueError(_tr('{n} 超出范围 [{a}, {b}]', n=name, a=_fmt(lo), b=_fmt(hi)))
        return x
    return str(v)[:500]


def _fmt(v):
    if v is None:
        return '—'
    return f'{v:g}' if isinstance(v, (int, float)) else str(v)


def display(p: dict, v) -> str:
    """值 → 显示文本（枚举取显示名，带单位）。"""
    if v is None:
        return '—'
    en = p.get('enum') or {}
    if en:
        k = str(v).lower() if isinstance(v, bool) else str(v)
        if k.endswith('.0'):
            k = k[:-2]
        if k in en:
            return en[k]
    u = p.get('unit') or ''
    if isinstance(v, float):
        return f'{v:.4g}{(" " + u) if u else ""}'
    return f'{v}{(" " + u) if u else ""}'


def counts(tsl: dict) -> dict:
    return {'props': len(tsl.get('properties') or []), 'services': len(tsl.get('services') or []), 'events': len(tsl.get('events') or [])}


def save_tsl(c, product: dict, tsl, user=None, force=False) -> dict:
    """保存物模型（校验 + 版本号 + 计数）。已发布的产品要先取消发布（force=True 时跳过，如导入演示数据）。"""
    if product.get('status') == 'published' and not force:
        raise HTTPException(400, _tr('已发布的产品不能改物模型：先“取消发布”'))
    norm, errs = norm_tsl(tsl)
    if errs:
        raise HTTPException(400, _tr('物模型有错误：{e}', e=_tr('；').join(errs[:8])))
    db.update(c, 'thing_product', product['id'], {'tsl': norm, 'tsl_version': (product.get('tsl_version') or 0) + 1, **counts(norm)}, raw=True)
    return norm


def export_doc(product: dict) -> dict:
    t = tsl_of(product)
    return {'format': FORMAT, 'product': {k: product.get(k) for k in ('code', 'name', 'node_type', 'protocol', 'vendor', 'model', 'description')},
            'version': product.get('tsl_version') or 0, **t}


def import_doc(doc) -> dict:
    """导入文件 → 物模型（接受我们的导出格式，或直接是 {properties, services, events}）。"""
    if isinstance(doc, str):
        try:
            doc = json.loads(doc)
        except ValueError:
            raise HTTPException(400, _tr('文件不是合法的 JSON'))
    if not isinstance(doc, dict):
        raise HTTPException(400, _tr('文件内容不是物模型'))
    if not any(k in doc for k in ('properties', 'services', 'events', 'functions')):
        raise HTTPException(400, _tr('文件里没有 properties / services / events'))
    return {'properties': doc.get('properties') or [], 'services': doc.get('services') or doc.get('functions') or [], 'events': doc.get('events') or []}


def merge(cur: dict, new: dict) -> dict:
    """合并导入：同标识符的用新的，新的追加在后面。"""
    out = {}
    for key in ('properties', 'services', 'events'):
        by = {x.get('id'): x for x in cur.get(key) or [] if isinstance(x, dict)}
        order = [x.get('id') for x in cur.get(key) or [] if isinstance(x, dict)]
        for x in new.get(key) or []:
            if not isinstance(x, dict):
                continue
            i = x.get('id') or x.get('identifier')
            if i not in by:
                order.append(i)
            by[i] = x
        out[key] = [by[i] for i in order if i in by]
    return out


# ───────────────────────── 属性 → 采集点映射 ─────────────────────────
def template_points(c, product) -> list[dict]:
    """产品对应设备类型模板的点位（名称 / 用途 / 单位），给映射下拉用。"""
    if not product.get('template'):
        return []
    t = db.get(c, 'device_template', product['template'])
    pts = (t or {}).get('points') or []
    if isinstance(pts, str):
        try:
            pts = json.loads(pts)
        except ValueError:
            pts = []
    return [{'name': p.get('name'), 'role': p.get('role'), 'unit': p.get('unit'), 'desc': p.get('desc') or p.get('meaning')} for p in pts
            if isinstance(p, dict) and p.get('name') and not any(ch in p['name'] for ch in '{*')]


def suggest_tag(prop: dict, points: list[dict]) -> str | None:
    """按标识符 / 名称 / 用途猜对应的采集点路径。"""
    pid, name, role = prop.get('id', '').lower(), (prop.get('name') or '').lower(), prop.get('role')
    best, score = None, 0
    for p in points:
        n = (p.get('name') or '')
        nl = n.lower()
        last = nl.split('/')[-1]
        s = 0
        if last == pid or nl == pid:
            s = 5
        elif pid and (pid in nl.replace('/', '_') or last.replace('_', '') == pid.replace('_', '')):
            s = 4
        elif name and name in (p.get('desc') or '').lower():
            s = 3
        elif role and role != 'other' and p.get('role') == role:
            s = 2
        if s > score:
            best, score = n, s
    return best
