"""编码规则（编码段：固定值 / 日期 / 流水 / 字段值 / 分隔符）、打印模板与印章、字典（选项扩展）。"""
import base64
import html
import json
import logging
import mimetypes
import os
import re

import sqlalchemy as sa

from .. import db, secretfields
from ..i18n import _tr

log = logging.getLogger('mes.cfgcenter')

# ───────────────────────── 编码规则 ─────────────────────────
SEG_TYPES = [
    ('const', '固定值', 'value', 'PO', '固定的前缀、后缀或中间段'),
    ('date', '日期', 'format：yyyyMMdd / yyMMdd / yyMM / yyyy', '261128', '单据日期；流水号在日期变化时自动从 1 开始'),
    ('seq', '流水号', 'width（位数）', '001', '前面各段都相同时递增；一条规则只能有一个流水段'),
    ('field', '字段值', 'field（字段名）、length（截取位数）', 'P1', '取单据上的字段；引用字段取对方的编码'),
    ('sep', '分隔符', 'value', '-', '段之间的连接符'),
]
_rules: dict = {'at': None, 'map': {}}


def seed_seg_types(c):
    have = {r['code'] for r in db.rows(c, 'code_seg_type')}
    for code, name, params, ex, desc in SEG_TYPES:
        if code not in have:
            db.insert(c, 'code_seg_type', {'code': code, 'name': name, 'params': params, 'example': ex, 'description': desc, 'builtin': True})


def _fmt_date(fmt, when):
    f = (fmt or 'yyMMdd').replace('yyyy', '%Y').replace('yy', '%y').replace('MM', '%m').replace('dd', '%d')
    return when.strftime(f)


def _segs(rule):
    s = rule.get('segments') or []
    if isinstance(s, str):
        try:
            s = json.loads(s)
        except ValueError:
            s = []
    return [x for x in s if isinstance(x, dict) and x.get('type')]


def validate(segs):
    from fastapi import HTTPException
    if not segs:
        raise HTTPException(400, _tr('编码规则至少要一个段'))
    seqs = [s for s in segs if s['type'] == 'seq']
    if len(seqs) != 1:
        raise HTTPException(400, _tr('编码规则要有且只有一个流水段'))
    for s in segs:
        if s['type'] not in {x[0] for x in SEG_TYPES}:
            raise HTTPException(400, _tr('不认识的编码段类型：{t}', t=s['type']))
        if s['type'] == 'seq' and not (1 <= int(s.get('width') or 3) <= 8):
            raise HTTPException(400, _tr('流水号位数要在 1～8 之间'))


def _field_val(c, entity, rec, s):
    from ..schema import BY_NAME
    fn = s.get('field') or ''
    v = (rec or {}).get(fn)
    f = next((x for x in BY_NAME[entity].fields if x.name == fn), None) if entity in BY_NAME else None
    if f is not None and f.t == 'ref' and v and c is not None:
        r = db.get(c, f.ref, int(v))
        v = (r or {}).get('code') or (r or {}).get('name') or v
    v = '' if v is None else str(v)
    n = int(s.get('length') or 0)
    return (v[:n] if n else v).upper()


def parts(c, entity, rec, segs, when):
    """(流水号前面的文字, 位数, 流水号后面的文字)。"""
    pre, post, width, seen = [], [], 3, False
    for s in segs:
        if s['type'] == 'seq':
            width, seen = int(s.get('width') or 3), True
            continue
        if s['type'] in ('const', 'sep'):
            txt = str(s.get('value') or '')
        elif s['type'] == 'date':
            txt = _fmt_date(s.get('format'), when)
        else:
            txt = _field_val(c, entity, rec, s)
        (post if seen else pre).append(txt)
    return ''.join(pre), width, ''.join(post)


def make_code(c, entity, rec):
    """db.CODE_HOOK：这种单据有启用的编码规则就按规则出号，否则返回 None（用内置格式）。"""
    rule = active_rules(c).get(entity)
    if not rule:
        return None
    segs = _segs(rule)
    try:
        validate(segs)
    except Exception:   # noqa: BLE001
        return None
    pre, w, post = parts(c, entity, rec, segs, db.clock.now())
    esc = lambda x: x.replace('{', '{{').replace('}', '}}')  # noqa: E731
    return db.next_code(c, entity, esc(pre) + '{n:0%d}' % w + esc(post))


def active_rules(c) -> dict:
    now = db.clock_wall()
    if _rules['at'] is None or (now - _rules['at']).total_seconds() > 3:
        try:
            _rules['map'] = {r['entity']: r for r in db.rows(c, 'code_rule') if r.get('status') == 'active'}
        except Exception:   # noqa: BLE001
            _rules['map'] = {}
        _rules['at'] = now
    return _rules['map']


def describe(segs) -> tuple:
    """(规则文字, 归零周期)。"""
    names = {x[0]: x[1] for x in SEG_TYPES}
    txt = []
    reset = _tr('不归零')
    for s in segs:
        t = s['type']
        if t in ('const', 'sep'):
            txt.append(str(s.get('value') or ''))
        elif t == 'date':
            f = s.get('format') or 'yyMMdd'
            txt.append('{' + f + '}')
            reset = _tr('每天') if 'dd' in f else _tr('每月') if 'MM' in f else _tr('每年')
        elif t == 'seq':
            txt.append('{' + _tr('流水 {w} 位', w=s.get('width') or 3) + '}')
        else:
            txt.append('{' + _tr(names['field']) + ':' + str(s.get('field') or '') + '}')
    return ''.join(txt), reset


def sample(c, entity, segs) -> str:
    rec = {}
    from ..schema import TABLES
    if entity in TABLES:
        t = TABLES[entity]
        rec = dict(c.execute(sa.select(t).order_by(t.c.id.desc()).limit(1)).mappings().first() or {})
    pre, w, post = parts(c, entity, rec, segs, db.clock.now())
    return pre + '1'.zfill(w) + post


# ───────────────────────── 打印模板 ─────────────────────────
_TAG = re.compile(r'\{\{\s*([#/]?)([\w.]+)\s*\}\}')


def _val(f, row):
    v = row.get(f.name) if f else None
    if f is None:
        return v
    if f.t == 'ref':
        return row.get(f.name + '__label') or v
    if f.t == 'enum':
        return _tr((f.enum or {}).get(v, v)) if v is not None else v
    if f.t == 'bool':
        return '✓' if v else ''
    return v


def _render(tpl, ctx, fields, lines, line_fields):
    def rep_scalar(m, row, flds):
        flag, key = m.group(1), m.group(2)
        if flag:
            return m.group(0)
        if key in ctx and row is ctx['__row']:
            v = ctx[key]
        else:
            base = key[:-7] if key.endswith('__label') else key
            f = flds.get(base)
            v = row.get(key) if key.endswith('__label') else (_val(f, row) if f else row.get(key, ctx.get(key)))
        if isinstance(v, float):
            v = ('%.4f' % v).rstrip('0').rstrip('.')
        return html.escape('' if v is None else str(v))
    out = []
    pos = 0
    loop = re.compile(r'\{\{\s*#lines\s*\}\}(.*?)\{\{\s*/lines\s*\}\}', re.S)
    for m in loop.finditer(tpl):
        out.append(_TAG.sub(lambda x: rep_scalar(x, ctx['__row'], fields), tpl[pos:m.start()]))
        body = m.group(1)
        for i, ln in enumerate(lines, 1):
            lr = {**ln, '_no': i}
            out.append(_TAG.sub(lambda x: rep_scalar(x, lr, line_fields), body))
        pos = m.end()
    out.append(_TAG.sub(lambda x: rep_scalar(x, ctx['__row'], fields), tpl[pos:]))
    return ''.join(out)


def default_template(entity, hide=(), hide_lines=()) -> str:
    """没有打印模板时按字段生成的打印页。hide / hide_lines：表单配置里对当前角色隐藏的字段（主表 / 明细），不打印。"""
    from ..schema import BY_NAME
    e = BY_NAME[entity]
    fs = [f for f in e.fields if f.t not in ('json', 'file') and f.name not in secretfields.every(entity) and f.name not in hide]
    rows = ''.join(f'<tr><th>{html.escape(_tr(f.label))}</th><td>{{{{{f.name}}}}}</td></tr>' for f in fs)
    out = f'<h2>{{{{company}}}}</h2><h3>{html.escape(_tr(e.label))}</h3><table class="kv">{rows}</table>'
    if e.children:
        ch = BY_NAME.get(e.children[0][0])
        if ch:
            cf = [f for f in ch.fields if f.t not in ('json', 'file', 'text') and f.name != e.children[0][1] and f.name not in hide_lines][:10]
            out += (f'<h4>{html.escape(_tr(ch.label))}</h4><table class="grid"><tr><th>#</th>' + ''.join(f'<th>{html.escape(_tr(f.label))}</th>' for f in cf) + '</tr>'
                    + '{{#lines}}<tr><td>{{_no}}</td>' + ''.join(f'<td>{{{{{f.name}}}}}</td>' for f in cf) + '</tr>{{/lines}}</table>')
    out += '<p class="foot">{{printed_by}} · {{now}}</p>'
    return out


BASE_CSS = ('body{font-family:"Microsoft YaHei","PingFang SC",Arial,sans-serif;font-size:12px;color:#111;margin:16px}h2{font-size:16px;margin:0 0 4px}h3{font-size:15px;margin:4px 0 10px}'
            'h4{font-size:13px;margin:12px 0 6px}table{border-collapse:collapse;width:100%}th,td{border:1px solid #999;padding:4px 6px;text-align:left;vertical-align:top}'
            'table.kv th{width:22%;background:#f3f4f6;font-weight:normal}table.grid th{background:#f3f4f6}.foot{margin-top:14px;color:#666;font-size:11px}'
            '.stamp{position:fixed;width:120px;height:120px;opacity:.85}.stamp.br{right:40px;bottom:40px}.stamp.bl{left:40px;bottom:40px}.stamp.tr{right:40px;top:40px}'
            '@media print{.noprint{display:none}}')


def _stamp_html(tpl):
    st = (tpl or {}).get('stamp') or {}
    if isinstance(st, str):
        try:
            st = json.loads(st)
        except ValueError:
            st = {}
    tok = st.get('token') if isinstance(st, dict) else None
    if not tok or not re.match(r'^[0-9a-f]{24}$', tok):
        return ''
    p = os.path.join(db.DATA, 'cf_files', tok)
    if not os.path.isfile(p):
        return ''
    mime = mimetypes.guess_type(st.get('name') or '')[0] or 'image/png'
    if not mime.startswith('image/'):
        return ''
    with open(p, 'rb') as f:
        data = base64.b64encode(f.read()).decode()
    return f'<img class="stamp {html.escape(tpl.get("stamp_pos") or "br")}" src="data:{mime};base64,{data}" alt="">'


def render_print(c, entity, rid, tpl=None, user=None) -> str:
    from ..crud import attach_labels
    from ..schema import BY_NAME, TABLES
    from .. import perms
    e = BY_NAME[entity]
    row = db.get(c, entity, rid)
    if not row or user and not perms.in_scope(user, entity, row):          # 数据范围以外的单据按“不存在”
        from fastapi import HTTPException
        raise HTTPException(404, _tr('记录不存在'))
    attach_labels(c, entity, [row])
    lines, lf = [], {}
    if e.children:
        ch, fk = e.children[0][0], e.children[0][1]
        t = TABLES[ch]
        lines = [dict(x) for x in c.execute(sa.select(t).where(t.c[fk] == rid).order_by(*([t.c.seq] if 'seq' in t.c else [t.c.id]))).mappings()]
        attach_labels(c, ch, lines)
        lf = {f.name: f for f in BY_NAME[ch].fields}
    ctx = {'__row': row, 'company': db.setting(c, 'company') or '', 'today': db.clock.now().strftime('%Y-%m-%d'), 'now': db.clock.now().strftime('%Y-%m-%d %H:%M'),
           'printed_by': (user or {}).get('name') or (user or {}).get('username') or '', '_title': _tr(e.label)}
    html_ = (tpl or {}).get('html')
    if not html_:          # 按字段生成的打印页：对这个角色隐藏的字段不打印（打印模板是管理员专门设计的，照模板打印）
        from ..impl import forms
        html_ = default_template(entity, forms.hidden_for(entity, user), forms.hidden_for(e.children[0][0], user) if e.children else ())
    body = _render(html_, ctx, {f.name: f for f in e.fields}, lines, lf)
    size = {'A4': 'A4', 'A5': 'A5', 'letter': 'letter', '80mm': '80mm auto'}.get((tpl or {}).get('paper') or 'A4', 'A4')
    orient = '' if size == '80mm auto' else (' landscape' if (tpl or {}).get('orientation') == 'landscape' else ' portrait')
    title = html.escape(f"{_tr(e.label)} {row.get('code') or row.get('name') or rid}")
    return (f'<!doctype html><html><head><meta charset="utf-8"><title>{title}</title><style>@page{{size:{size}{orient};margin:12mm}}{BASE_CSS}{(tpl or {}).get("css") or ""}</style></head>'
            f'<body>{body}{_stamp_html(tpl)}<script>window.onload=function(){{setTimeout(function(){{window.print()}},300)}}</script></body></html>')


# ───────────────────────── 字典（选项扩展） ─────────────────────────
_added: dict = {}            # path → 字典加进去的键（重新应用前先拿掉）
_hidden: set = set()         # 设过 hide 的字段路径（重新应用时没有停用项了就清掉）


def _dict_state(items) -> dict:
    """path → {键: (名称, 是否显示)}：同一个键有几条字典项时，有一条启用就算显示（名称取启用的那条）。"""
    by: dict = {}
    for it in sorted(items, key=lambda x: (x.get('sort') or 0, x.get('id') or 0)):
        cur = by.setdefault(it['path'], {}).get(it['key'])
        on = it.get('active') is not False
        if cur is None or (on and not cur[1]):
            by[it['path']][it['key']] = (it['label'], on)
    return by


def apply_dict(c=None):
    """字典项并进字段的选项（在行业模板刷新选项之后）。启用的加进选项（和已有的同键 = 改名称）；停用的名称照样留着（以前存了这个值的记录
    还显示名称），只是不在下拉里列：记进字段的 hide（前端按它过滤）。内置 / 行业模板的选项“不显示”就是一条同键、停用的字典项（set_shown）。"""
    from ..schema import BY_NAME
    own = c is None
    if own:
        c = db.engine.connect()
    try:
        if not sa.inspect(c).has_table('dict_item'):
            return 0
        items = db.rows(c, 'dict_item')
    finally:
        if own:
            c.close()
    n = 0
    by = _dict_state(items)
    for path in set(by) | set(_added) | _hidden:
        ent, _, fn = path.partition('.')
        e = BY_NAME.get(ent)
        f = next((x for x in (e.fields if e else []) if x.name == fn), None)
        if f is None or f.enum is None:          # 开放词表（pick values）的“不显示”在 crud._value_options 里过滤
            continue
        for k in _added.get(path, set()):
            f.enum.pop(k, None)
        _added[path] = set()
        hide = []
        for k, (label, on) in (by.get(path) or {}).items():
            if k not in f.enum:
                _added[path].add(k)
                f.enum[k] = label
            elif on:
                f.enum[k] = label
            if on:
                n += 1
            else:
                hide.append(k)
        f.hide = hide or None
        (_hidden.add if hide else _hidden.discard)(path)
    return n


def dict_hidden(c, path: str) -> set:
    """开放词表字段在「字典」里设成不显示的值（原文和译文都算）。"""
    if not sa.inspect(c).has_table('dict_item'):
        return set()
    st = _dict_state(db.rows(c, 'dict_item', path=path)).get(path) or {}
    off = {k for k, (_l, on) in st.items() if not on}
    return off | {_tr(k) for k in off}


def _list_field(path):
    from ..schema import BY_NAME
    ent, _, fn = (path or '').partition('.')
    e = BY_NAME.get(ent)
    f = next((x for x in (e.fields if e else []) if x.name == fn), None)
    if f is None or e.internal or not ((f.t == 'enum' and f.enum) or f.pick == 'values'):
        return None
    return f


def set_shown(c, path: str, key: str, show: bool):
    """「字典」里每个选项的“显示”开关。不显示 = 表单、筛选、批量修改的下拉里不列它；以前存了这个值的记录照常显示名称，导入和接口照收。
    字典加的选项就是改它的启用；内置 / 行业模板的选项记成一条同键、停用的字典项，再打开就启用这条（名称和原来一样）。
    系统维护的字段（只读的状态…）不能设；选项字段至少留一个能选的。"""
    from fastapi import HTTPException
    from ..schema import VALUES
    f = _list_field(path)
    if f is None:
        raise HTTPException(404, _tr('没有这个选项清单'))
    if f.ro:
        raise HTTPException(400, _tr('{label}由系统维护，选项不能隐藏', label=_tr(f.label)))
    key = str(key or '')
    rows = [r for r in db.rows(c, 'dict_item', path=path) if r['key'] == key]
    if f.pick == 'values':
        known, label = bool(rows) or key in VALUES.get(path, []), key
    else:
        known, label = key in f.enum, f.enum.get(key)
        if known and not show and not [k for k in f.enum if k != key and k not in set(f.hide or ())]:
            raise HTTPException(400, _tr('至少留一个能选的选项'))
    if not known:
        raise HTTPException(404, _tr('没有这个选项'))
    if rows:
        for r in rows:
            if bool(r.get('active')) != bool(show):
                db.update(c, 'dict_item', r['id'], {'active': bool(show)}, raw=True)
    elif not show:
        db.insert(c, 'dict_item', {'path': path, 'key': key, 'label': label, 'sort': 0, 'active': False}, raw=True)
    apply_dict(c)


def dictionaries(c) -> list:
    """全部选项字段：内置 / 行业模板 / 字典加的选项，每项带 shown（是否在下拉里列）；ro = 系统维护的字段（不能设显示）。"""
    from ..impl import packs
    from ..schema import BY_NAME, VALUES
    st = _dict_state(db.rows(c, 'dict_item'))
    out = []
    for e in BY_NAME.values():
        if e.internal:
            continue
        for f in e.fields:
            path = f'{e.name}.{f.name}'
            dk = st.get(path) or {}
            if f.pick == 'values':          # 开放词表（schema.VALUES）：内置的常用值 + 字典里加的；存进去的是名称（表单里也能直接输入）
                base = VALUES.get(path, [])
                opts = [{'key': _tr(x), 'raw': x, 'label': _tr(x), 'source': 'builtin', 'shown': dk.get(x, ('', True))[1]} for x in base]
                opts += [{'key': k, 'raw': k, 'label': lab, 'source': 'dict', 'shown': on} for k, (lab, on) in dk.items() if k not in base]
                out.append({'path': path, 'entity': e.name, 'entity_label': _tr(e.label), 'field_label': _tr(f.label), 'options': opts, 'free': True, 'ro': bool(f.ro)})
                continue
            if f.t != 'enum' or not f.enum:
                continue
            orig = packs._orig.get(path) or {}
            added, hide = _added.get(path, set()), set(f.hide or ())
            opts = [{'key': k, 'raw': k, 'label': _tr(v), 'source': 'dict' if k in added else ('builtin' if (not orig or k in orig) else 'pack'), 'shown': k not in hide}
                    for k, v in f.enum.items()]
            out.append({'path': path, 'entity': e.name, 'entity_label': _tr(e.label), 'field_label': _tr(f.label), 'options': opts, 'ro': bool(f.ro)})
    return out
