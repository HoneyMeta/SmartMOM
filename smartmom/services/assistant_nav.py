"""菜单问答（不需要大模型）："X 在哪个菜单 / 怎么找到 X / 应用某行业模板后哪些菜单或数据变了"。

- AI 关着（总开关关、没配置大模型、今日额度用完、演示回放里没录制）时，右下角助手照样能答这类问题：POST /api/assistant/nav，
  或聊天接口在没有大模型时走这里（assistant._offline）。
- AI 开着时，大模型用同一份实现的两个工具：find_page（按说法找页面，assistant.find_pages）和 pack_changes（本模块）。

数据来源：
  菜单     浏览器随消息发来的菜单（web/src/layout/navSearch.ts navCatalog()：当前用户看得到的页面）+ 行业模板模块自带的菜单
           （moduleMenus()：{模块: [页面]}，没启用的模块也列出来，才能回答"应用后会多哪些菜单"）。没发来时用 assistant.page_catalog 的内置清单。
  行业模板 smartmom/impl/packs.py 的包定义（只读）：modules / enums / config / reports / kpis / device_templates / maint_templates / demo。

和 A 包（第二套菜单、行业模板变化清单接口）的衔接点（合并时看这里）：
  - 菜单只通过 navx = {'nav': [...], 'synonyms': [...], 'modules': {...}} 进来，换成新菜单方案时前端照样发 navCatalog() 即可；
  - pack_changes(code) 只读 packs.pack_out / packs.load_all；A 包的变化清单接口落地后可以在 _pack_data() 里改成直接用它。
"""
from ..i18n import _tr
import re

from ..schema import BY_NAME
from . import nav_search

# 问"在哪"的说法（中文按 _tr 走目录，其他语言直接写在正则里）
NAV_ZH = ('在哪', '哪里', '哪儿', '哪个菜单', '什么菜单', '哪些菜单', '菜单', '入口', '怎么找', '找不到', '怎么打开', '打开', '进入', '页面')
NAV_RX = re.compile(r'\bwhere\b|\bwhich menu|\bmenu\b|\bfind\b|\bopen\b|\bpage\b|ở đâu|menu nào|\btìm\b|\bmở\b|trang nào', re.I)
PACK_ZH = ('行业模板', '行业包', '行业套件', '模板', '套件')
PACK_RX = re.compile(r'template|\bpacks?\b|\bkits?\b|mẫu ngành|gói ngành|bộ ngành', re.I)
CHANGE_ZH = ('变', '新增', '增加', '多了', '多出', '添加', '改了', '带来', '应用后', '应用了', '启用后', '哪些', '什么')
CHANGE_RX = re.compile(r'chang|\badd|\bnew\b|\bafter\b|\bapply|thay đổi|\bthêm\b|\bmới\b|sau khi', re.I)


def _has(q, words):
    return any(_tr(w) in q or w in q for w in words)


def is_nav(q: str) -> bool:
    q = q or ''
    return _has(q, NAV_ZH) or bool(NAV_RX.search(q))


def is_pack_question(q: str) -> bool:
    q = q or ''
    return _has(q, PACK_ZH) or bool(PACK_RX.search(q))


def is_pack_change(q: str) -> bool:
    """"应用行业模板后哪些菜单变了"：说到行业模板 + 变化 / 新增 / 哪些。只问"行业模板在哪个菜单"不算（那是找页面）。"""
    q = q or ''
    return is_pack_question(q) and (_has(q, CHANGE_ZH) or bool(CHANGE_RX.search(q)))


# ───────────────────────── 菜单 ─────────────────────────
def clean_modules(mm) -> dict:
    """前端发来的 {模块: [{path, label, group}]}（navSearch.ts moduleMenus()）。"""
    out = {}
    if not isinstance(mm, dict):
        return out
    for k, items in list(mm.items())[:60]:
        if isinstance(k, str) and isinstance(items, list):
            out[k[:40]] = nav_search.clean_catalog(items)[:60]
    return out


def navx_of(body: dict) -> dict:
    return {'nav': nav_search.clean_catalog(body.get('nav')), 'synonyms': nav_search.clean_synonyms(body.get('nav_synonyms')),
            'modules': clean_modules(body.get('nav_modules'))}


def _catalog(user, navx):
    from .assistant import page_catalog
    return page_catalog(user, (navx or {}).get('nav') or None)


def menus_of(user, path: str, navx=None) -> list:
    """某个页面地址在左侧菜单里的位置（可能有几处）：[{path, menu}]。"""
    out, seen = [], set()
    for e in _catalog(user, navx):
        p = e['path']
        if p == path or p.startswith(path + '?'):
            m = nav_search.menu_path(e)
            if m not in seen:
                seen.add(m)
                out.append({'path': p, 'menu': m})
    return out


def entity_menus(user, entity: str, navx=None) -> list:
    return menus_of(user, f'/e/{entity}', navx)


def _menu_txt(ms) -> str:
    return _tr('、').join(m['menu'] for m in ms[:3]) if ms else _tr('（左侧菜单里看不到：没有权限或不在菜单里）')


# ───────────────────────── 行业模板 ─────────────────────────
def match_packs(q: str) -> list:
    """问题里提到的行业模板（编码、名称，当前语言的名称也认）。"通用"太常见，要说"通用模板 / common"才算。"""
    from ..impl import packs
    q0 = (q or '').lower()
    out = []
    for code, raw in packs.load_all().items():
        names = {code.lower(), str(raw.get('name') or '').lower()}
        try:
            names.add(str(packs.get(code).get('name') or '').lower())
        except Exception:
            pass
        if code == 'common':
            names = {n + _tr('模板') for n in names} | {'common'}
        if any(len(n) >= 2 and n in q0 for n in names if n):
            out.append(code)
    out.sort(key=lambda c: -max(len(n) for n in (c, str(packs.load_all()[c].get('name') or ''))))
    return out


def _rows_hint(rows, n=3):
    vals = []
    for r in (rows or [])[:n]:
        if isinstance(r, dict):
            v = r.get('name') or r.get('title') or r.get('code') or r.get('label')
            if v:
                vals.append(str(v))
    return _tr('、').join(vals)


def pack_changes(code: str, navx=None, user=None) -> dict:
    """应用一个行业模板会带来什么、在哪些菜单里能看到（结构化，给工具结果和规则版回答共用）。"""
    from ..impl import importer as I
    from ..impl import packs
    allp = packs.load_all()
    if code not in allp:
        raise ValueError(_tr('没有行业模板 {code}', code=code))
    raw = allp[code]
    pk = packs.pack_out(code)
    user = user or {'role_list': ['admin'], 'username': 'admin'}
    mods = pk.get('modules') or []
    mod_menus = []
    for m in mods:
        for e in ((navx or {}).get('modules') or {}).get(m, []):
            mod_menus.append({'module': m, 'path': e['path'], 'title': e['label'], 'menu': nav_search.menu_path(e)})
    data = []
    for st in raw.get('config') or []:
        if 'settings' in st:
            data.append({'what': _tr('系统参数'), 'entity': 'setting', 'rows': len(st['settings']), 'menus': entity_menus(user, 'setting', navx), 'examples': ''})
            continue
        ent = None
        if 'import' in st:
            try:
                ent = I.get(st['import']).entity
            except Exception:
                ent = None
            ent = ent or (st['import'] if st['import'] in BY_NAME else None)      # 自己写库的导入器（检验模板 = 模板 + 检验项）：按导入器名找实体
        ent = ent or st.get('entity')
        if not ent or ent not in BY_NAME:
            continue
        data.append({'what': BY_NAME[ent].label, 'entity': ent, 'rows': len(st.get('rows') or []), 'menus': entity_menus(user, ent, navx),
                     'examples': _rows_hint(st.get('rows'))})
    enums = []
    for path, opts in (pk.get('enums') or {}).items():
        ent, _, fn = path.partition('.')
        e = BY_NAME.get(ent)
        f = next((x for x in e.fields if x.name == fn), None) if e else None
        if not f:
            continue
        enums.append({'field': f'{e.label} · {f.label}', 'entity': ent, 'options': [str(v) for v in (opts or {}).values()], 'menus': entity_menus(user, ent, navx)})
    rep_menus = menus_of(user, '/impl/reports', navx)
    pack_menus = menus_of(user, '/impl/packs', navx)
    d = pk.get('demo')
    return {'code': code, 'name': pk.get('name'), 'description': pk.get('description') or '', 'applied': bool(pk.get('applied')),
            'applied_at': pk.get('applied_at'), 'modules': mods, 'module_menus': mod_menus, 'module_menus_known': bool((navx or {}).get('modules')),
            'data': data, 'enums': enums,
            'reports': {'names': [r['name'] for r in pk.get('reports') or []], 'menus': rep_menus},
            'kpis': {'names': [k.get('name') or k.get('label') or '' for k in pk.get('kpis') or []], 'menus': pack_menus},
            'device_templates': {'names': [t.get('name') or t.get('code') for t in pk.get('device_templates') or []], 'menus': entity_menus(user, 'device_template', navx)},
            'maint_templates': {'n': len(pk.get('maint_templates') or []), 'menus': entity_menus(user, 'maint_plan', navx)},
            'demo': ({'name': d.get('name'), 'steps': d.get('steps') or [], 'applied': bool(pk.get('applied_demo'))} if d else None),
            'requires': pk.get('requires') or [], 'pack_page': pack_menus}


def pack_text(d: dict) -> str:
    """pack_changes 的结果 → 一段给人看的 Markdown（规则版回答；AI 开着时模型自己组织语言）。"""
    lines = [_tr('**{name}**（{code}）：', name=d['name'], code=d['code'])
             + (_tr('已应用（{at}）。', at=(d.get('applied_at') or '')[:16]) if d['applied'] else _tr('还没有应用（在 {menu} 里可以预览、应用）。', menu=_menu_txt(d['pack_page'])))]
    if d['module_menus']:
        lines.append(_tr('- 自带菜单（应用后出现）：') + _tr('、').join(f"{m['menu']}" for m in d['module_menus']))
    elif d['modules'] and not d['module_menus_known']:
        lines.append(_tr('- 自带模块：{mods}（对应的菜单应用后才出现在左侧菜单）', mods=_tr('、').join(d['modules'])))
    else:
        lines.append(_tr('- 自带菜单：没有。这个模板不加新菜单，它的内容加到下面这些已有菜单里。'))
    for x in d['data']:
        lines.append(_tr('- {what} {rows} 条', what=x['what'], rows=x['rows']) + (_tr('（如 {ex}）', ex=x['examples']) if x.get('examples') else '')
                     + ' → ' + _menu_txt(x['menus']))
    for x in d['enums']:
        opts = _tr('、').join(x['options'][:6]) + ('…' if len(x['options']) > 6 else '')
        lines.append(_tr('- 下拉选项「{field}」新增 {n} 个（{opts}）', field=x['field'], n=len(x['options']), opts=opts) + ' → ' + _menu_txt(x['menus']))
    if d['reports']['names']:
        lines.append(_tr('- 报表 {n} 张（{names}）', n=len(d['reports']['names']), names=_tr('、').join(d['reports']['names'])) + ' → ' + _menu_txt(d['reports']['menus']))
    if d['kpis']['names']:
        lines.append(_tr('- KPI {n} 个（{names}）', n=len(d['kpis']['names']), names=_tr('、').join(d['kpis']['names'][:6]))
                     + ' → ' + _tr('{menu}（页面上的 KPI 一栏）', menu=_menu_txt(d['kpis']['menus'])))
    if d['device_templates']['names']:
        lines.append(_tr('- 设备类型模板 {n} 个', n=len(d['device_templates']['names'])) + ' → ' + _menu_txt(d['device_templates']['menus']))
    if d['maint_templates']['n']:
        lines.append(_tr('- 点检保养模板：导入设备后按设备类型自动建保养计划') + ' → ' + _menu_txt(d['maint_templates']['menus']))
    if d.get('demo'):
        lines.append(_tr('- 演示数据「{name}」：应用时勾选"同时导入演示数据"才有', name=d['demo']['name'] or '')
                     + (_tr('（已导入）') if d['demo']['applied'] else ''))
    return '\n'.join(lines)


def applied_summary(user, navx=None) -> str:
    """没点名哪个模板时："应用行业模板后哪些菜单变了" → 已应用的每个模板一行。"""
    from ..impl import packs
    lines = []
    for code in packs.applied_codes():
        if code == 'common' or code not in packs.load_all():
            continue
        d = pack_changes(code, navx, user)
        n_data = sum(x['rows'] for x in d['data'])
        menus = _tr('、').join(m['menu'] for m in d['module_menus'][:4]) if d['module_menus'] else _tr('没有新菜单')
        lines.append(_tr('- **{name}**：{menus}；基础数据 {n} 条，报表 {r} 张', name=d['name'], menus=menus, n=n_data, r=len(d['reports']['names'])))
    page = _menu_txt(menus_of(user, '/impl/packs', navx))
    if not lines:
        return _tr('现在还没有应用任何行业模板（通用模板除外）。在 {page} 里可以预览每个模板会带来什么，再应用。', page=page)
    return _tr('已应用的行业模板和它们带来的变化：') + '\n' + '\n'.join(lines) + '\n' + _tr('问某一个模板（例如"应用装配模板后哪些菜单变了"）可以看到逐项明细；也可以在 {page} 里预览。', page=page)


# ───────────────────────── 回答 ─────────────────────────
def answer(user, q: str, navx=None) -> dict:
    """不需要大模型的菜单问答。返回 {kind: pack|packs|nav|none, text, pages, packs}。"""
    from .assistant import find_pages
    navx = navx or {}
    q = (q or '').strip()
    pages = find_pages(user, q, navx.get('nav') or None, navx.get('synonyms') or None, limit=6) if q else []
    codes = match_packs(q)
    if codes and (is_nav(q) or is_pack_change(q) or is_pack_question(q)):
        ds = [pack_changes(c, navx, user) for c in codes[:2]]
        text = '\n\n'.join(pack_text(d) for d in ds)
        extra = [p for p in pages if p['path'] not in {m['path'] for d in ds for m in d['module_menus']}][:4]
        if extra:
            text += '\n\n' + _tr('名字相关的菜单：') + _tr('、').join(p['menu'] for p in extra)
        return {'kind': 'pack', 'text': text, 'pages': ([{'path': m['path'], 'title': m['title'], 'menu': m['menu']} for d in ds for m in d['module_menus']] + extra)[:8],
                'packs': ds}
    if is_pack_change(q):
        return {'kind': 'packs', 'text': applied_summary(user, navx), 'pages': [p for p in pages if p['path'].startswith('/impl/packs')][:2] or pages[:2], 'packs': []}
    if pages:
        top = pages[0].get('score') or 0
        if top >= 70:                     # 问题里说了页面名字：只留和它差不多相关的，不列一串沾边的
            pages = [p for p in pages if (p.get('score') or 0) >= 0.6 * top]
        text = _tr('「{q}」可能在这些菜单里：', q=q[:40]) + '\n' + '\n'.join(f"{i}. {p['menu']} ({p['path']})" for i, p in enumerate(pages, 1))
        return {'kind': 'nav', 'text': text, 'pages': pages, 'packs': []}
    return {'kind': 'none', 'text': _tr('没有找到和「{q}」相关的菜单。可以换个说法，或按 Ctrl+K 搜索页面。', q=q[:40]), 'pages': [], 'packs': []}
