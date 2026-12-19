"""行业模板（行业包）：版本化的数据，不是代码。一个包 = smartmom/packs/<编码>/pack.json（+ 可选的演示数据 demo.json 和附件 files/）。
格式说明见 docs/dev/config.md「行业模板」。内置：common 通用（总是先应用）、foundry 铸造、machining 机加、injection 注塑、assembly 装配。

包里有：
  enums            枚举选项（工序类型、设备类型、车间类型、缺陷类别…）：只有启用了这个包，它的选项才出现（4.7 的铸造 / 机加选项归铸造 / 机加包）
  modules          可选模块（foundry 炉次 / 配料 / 球化，machining 刀具 / NC 程序…）：菜单、导入器、报表数据集按它显示
  device_templates 适用的设备类型模板（M2 的 device_template 编码）
  maint_templates  按设备类型的点检保养计划模板（导入设备后自动建）
  kpis / reports   默认 KPI、报表集（应用时建成共享报表）
  config           配置数据（工序、缺陷代码、检验模板、SOP…）：步骤列表，每步走通用导入框架
  demo             演示数据（demo.json：steps + after_equipment）
  publisher / license / sku   发布方（缺省 SmartMOM）、授权（free | commercial，缺省 free）、商品编码（可选）：只是元数据，列表 / 预览里带出
应用 = 一个事务：依赖的包（requires）先、配置数据、（可选）演示数据、报表、导入设备后的数据；已有的不覆盖（"只新增"），
预览 = 同样跑一遍再回滚，报告每一步新增 / 跳过多少。应用记录在 pack_applied。
变化清单（report['changes']，预览和应用都有，应用时存进 pack_applied.summary）：出现哪些可选模块（菜单）、哪些字段加了哪些选项、
每一步建了哪个实体多少条（带列表链接 data_link）、报表 / KPI / 设备模板 / 点检保养模板、演示数据建了什么。界面：web/src/impl/PackChanges.vue。
nav_content()：已应用模板建的数据链接，给"按系统"菜单里行业套件的"模板带来的数据"一组。
"""
from ..env import get as env_get
from ..i18n import _tr
from .. import i18n as _i18n
import copy
import json
import os
import re
import threading
import time
import urllib.parse
import uuid
from datetime import datetime, timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import audit, context, db
from ..schema import BY_NAME, TABLES

LICENSES = ('free', 'commercial')                 # pack.json 的 license：free 开源免费 / commercial 商业授权（缺省 free）；publisher 缺省 SmartMOM；sku 可选
PACK_DIR = env_get('MOM_PACKS') or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'packs')
DEMO_PACKS = ['foundry', 'machining']           # 演示（seed）用的行业模板：示范工厂 = 铸造 + 机加
_lock = threading.Lock()
_cache = {'at': 0.0, 'applied': None}


class PackError(Exception):
    pass


# ───────────────────────── 读包 ─────────────────────────
_packs: dict = {}


LOCAL_DIR = os.path.join(db.DATA, 'packs')       # 本企业自己的模板：<数据目录>/packs/<编码>/pack.json
OFFICIAL = ('smartmom', 'honeymeta', 'official')


def load_all(refresh=False) -> dict:
    if _packs and not refresh:
        return _packs
    out = {}
    for root, local in ((PACK_DIR, False), (LOCAL_DIR, True)):
        if not os.path.isdir(root):
            continue
        for d in sorted(os.listdir(root)):
            p = os.path.join(root, d, 'pack.json')
            if os.path.isfile(p):
                try:
                    with open(p, encoding='utf-8') as f:
                        pk = json.load(f)
                except (OSError, ValueError):
                    continue
                if local and pk.get('code') in out:          # 本企业包不能顶替内置包
                    continue
                pk['_dir'] = os.path.join(root, d)
                pk['_local'] = local
                out[pk['code']] = pk
    _packs.clear()
    _packs.update(out)
    return _packs


def tier_of(pk) -> str:
    """官方 / 伙伴 / 本企业：本企业 = 数据目录里的包；包头写了 tier 就用它；否则发布者是 SmartMOM / 蜂元（或没写）= 官方，别的 = 伙伴。"""
    if pk.get('_local'):
        return 'local'
    if pk.get('tier') in ('official', 'partner', 'local'):
        return pk['tier']
    pub = str(pk.get('publisher') or '').strip().lower()
    return 'official' if not pub or any(x in pub for x in OFFICIAL) or '蜂元' in pub else 'partner'


def get(code) -> dict:
    p = load_all().get(code)
    if not p:
        raise HTTPException(404, _tr('没有行业模板 {code}', code=code))
    return _localized(p)


def _localized(p):
    """Packs are authored in Chinese; in a catalogue language (UI language en / vi, or seeding in one) their texts come from
    locale/data-<lang>.json (vi falls back to English per string)."""
    from .. import i18n
    if i18n.seeding_en() or i18n.data_lang(i18n.lang()):
        return i18n.seed_value(p)
    return p


def demo_of(code) -> dict | None:
    pk = get(code)
    ref = pk.get('demo')
    if not ref:
        return None
    p = os.path.join(get(ref)['_dir'], 'demo.json')
    if not os.path.isfile(p):
        return None
    with open(p, encoding='utf-8') as f:
        d = json.load(f)
    d['_dir'] = get(ref)['_dir']
    d['_from'] = ref
    return _localized(d)


def closure(codes) -> list:
    """依赖展开 + 排序：common 最先，然后按 requires 拓扑序。"""
    order, seen = [], set()

    def visit(c, stack=()):
        if c in seen:
            return
        if c in stack:
            raise PackError(_tr('行业模板循环依赖：{join}', join=" → ".join(stack + (c,))))
        for r in get(c).get('requires') or []:
            visit(r, stack + (c,))
        seen.add(c)
        order.append(c)
    for c in ['common'] + list(codes):
        if c in load_all():
            visit(c)
    return order


# ───────────────────────── 已应用 ─────────────────────────
def T():
    from ..schema_impl import T as _T
    return _T['pack_applied']


def applied(conn=None, refresh=False) -> list:
    """已应用的包（按应用顺序，去重）：[{pack, version, demo, applied_at…}]。"""
    if not refresh and conn is None and _cache['applied'] is not None and time.time() - _cache['at'] < 5:
        return _cache['applied']
    def q(c):
        rows = [dict(r) for r in c.execute(sa.select(T()).order_by(T().c.id)).mappings()]
        out = {}
        for r in rows:
            prev = out.get(r['pack'])
            out[r['pack']] = {**r, 'demo': bool(r['demo']) or bool(prev and prev['demo'])}
        return list(out.values())
    try:
        if conn is not None:
            return q(conn)
        with db.engine.connect() as c:
            res = q(c)
    except Exception:
        res = []
    _cache['applied'], _cache['at'] = res, time.time()
    return res


def applied_codes(conn=None) -> list:
    return [r['pack'] for r in applied(conn)]


def enabled_modules(conn=None) -> set:
    mods = set()
    for code in applied_codes(conn):
        if code in load_all():
            mods |= set(get(code).get('modules') or [])
    return mods


def kpis() -> list:
    out = []
    for code in applied_codes():
        if code in load_all():
            out += [{**k, 'pack': code} for k in get(code).get('kpis') or []]
    return out


# ───────────────────────── 枚举 ─────────────────────────
_orig: dict = {}            # 'entity.field' -> schema 里原来的选项（第一次刷新时记下）


def _field(path):
    ent, fn = path.split('.')
    e = BY_NAME.get(ent)
    return next((f for f in e.fields if f.name == fn), None) if e else None


def refresh_enums(conn=None):
    """选项 = schema 里的（去掉"属于某个包但这个包没启用"的）+ 已启用包的。原地改字段的 enum 字典，/api/meta、导入、导出都跟着变。"""
    allp = load_all()
    owned: dict = {}
    for pk in allp.values():
        for path, opts in (pk.get('enums') or {}).items():
            owned.setdefault(path, set()).update(opts)
    active: dict = {}
    for code in applied_codes(conn):
        for path, opts in (allp.get(code, {}).get('enums') or {}).items():
            active.setdefault(path, {}).update(opts)
    with _lock:
        for path in set(owned) | set(active):
            f = _field(path)
            if f is None or f.enum is None:
                continue
            if path not in _orig:
                _orig[path] = dict(f.enum)
            base = _orig[path]
            new = {k: v for k, v in base.items() if k not in owned.get(path, set()) or k in active.get(path, {})}
            for k, v in active.get(path, {}).items():
                new.setdefault(k, v)
            f.enum.clear()
            f.enum.update(new)


_enum_at = {'t': 0.0}


def _spec(out):
    """/api/meta 前刷新（多进程：别的进程应用了包，最多 5 秒后这里也变）。"""
    if time.time() - _enum_at['t'] > 5:
        _enum_at['t'] = time.time()
        try:
            refresh_enums()
        except Exception:
            pass
    mods = enabled_modules()
    for e in out:
        e['pack_modules'] = sorted(mods)
        break


# ───────────────────────── 值里的相对时间 ─────────────────────────
_REL = re.compile(r'^@(now|today|hour|day)(?:([+-]\d+(?:\.\d+)?)([hdm]?))?(?:\s+(\d{1,2}):(\d{2}))?$')


def resolve(v):
    """"@now" "@today+7" "@hour+8h" "@hour+2d" "@day+1 08:00" → 相对数据时钟的时间（演示数据的计划时间、到期日）。"""
    if isinstance(v, dict):
        return {k: resolve(x) for k, x in v.items()}
    if isinstance(v, list):
        return [resolve(x) for x in v]
    if not isinstance(v, str) or not v.startswith('@'):
        return v
    m = _REL.match(v)
    if not m:
        return v
    now = db.clock.now()
    base, n, unit, hh, mm = m.groups()
    t = {'now': now, 'today': now.replace(hour=0, minute=0, second=0, microsecond=0), 'hour': now.replace(minute=0, second=0, microsecond=0),
         'day': now.replace(hour=0, minute=0, second=0, microsecond=0)}[base]
    if n:
        k = float(n)
        unit = unit or ('d' if base in ('today', 'day') else 'h')
        t = t + (timedelta(hours=k) if unit == 'h' else timedelta(minutes=k) if unit == 'm' else timedelta(days=k))
    if hh is not None:
        t = t.replace(hour=int(hh), minute=int(mm))
    if base == 'today' and hh is None:
        return t.date().isoformat()
    return t.strftime('%Y-%m-%d %H:%M:%S')


# ───────────────────────── 执行步骤 ─────────────────────────
def _adhoc(entity, keys):
    """包里的"实体"步骤：按实体全部字段（含系统维护的字段）导入，用于没有登记导入器的实体（数据源、NC 程序…）。"""
    from ..secretfields import HASH_FIELDS
    from .importer import Col, Importer
    e = BY_NAME[entity]
    cols = [Col(f.name, f.label, f.t, enum=f.enum, ref=f.ref) for f in e.fields if f.name not in HASH_FIELDS]
    return Importer(key=f'_pack_{entity}', label=e.label, entity=entity, columns=cols, keys=tuple(keys or ()), perms=())


def _run_import(c, imp, rows, mode, skip_missing=False, label=''):
    from . import importer as I
    rows = [resolve(dict(r)) for r in rows]
    keys = imp.keys
    if mode == 'append':
        imp = copy.copy(imp)
        imp.keys, imp.find = (), (lambda ctx, v: None)
        mode = 'create'
    with context.source('import'):
        ctx = I.Ctx(c, imp, mode, None)
        res_rows = I.validate(ctx, [dict(r) for r in rows])
        dropped = 0
        if skip_missing:
            keep = []
            for r in res_rows:
                if r.errors and all(_i18n.matches(e['msg'], '{label}：找不到{label2}「{v}」') for e in r.errors):
                    dropped += 1
                    continue
                keep.append(r)
            res_rows = keep
        bad = [r for r in res_rows if r.errors]
        if bad:
            raise PackError(_tr('{v}：第 {n} 行 {join}', v=label or imp.label, n=bad[0].n, join=_tr('；').join(e['msg'] for e in bad[0].errors))
                            + (_tr('（共 {len} 行有错）', len=len(bad)) if len(bad) > 1 else ''))
        done = I.write_rows(ctx, res_rows)
    _ = keys
    return {'step': label or imp.label, 'rows': len(rows), **done, 'deferred': dropped, 'notes': ctx.notes}


def run_step(c, step, pdir) -> dict:
    from . import importer as I
    mode = step.get('mode') or 'create'
    if 'import' in step:
        imp = I.get(step['import'])
        return _run_import(c, imp, step.get('rows') or [], mode, step.get('skip_missing'), imp.label)
    if 'entity' in step:
        imp = _adhoc(step['entity'], step.get('keys') or ['code'])
        return _run_import(c, imp, step.get('rows') or [], mode, step.get('skip_missing'), BY_NAME[step['entity']].label)
    if 'settings' in step:
        n = 0
        for k, v in step['settings'].items():
            val, rem = (v if isinstance(v, list) else [v, ''])[:2]
            if db.setting(c, k) is None:
                db.set_setting(c, k, resolve(val), rem or '')
                n += 1
        return {'step': _tr('系统参数'), 'rows': len(step['settings']), 'create': n, 'update': 0, 'skip': len(step['settings']) - n}
    if 'files' in step:
        from ..services import drawings
        n = 0
        for f in step['files']:
            d = db.get(c, 'kb_doc', title=f['kb'])
            if not d or d.get('file_name'):
                continue
            with open(os.path.join(pdir, f['file']), 'rb') as fh:
                drawings.save_file(c, d['id'], os.path.basename(f['file']), fh.read())
            n += 1
        return {'step': _tr('图纸 / 附件'), 'rows': len(step['files']), 'create': n, 'update': 0, 'skip': len(step['files']) - n}
    raise PackError(_tr('不认识的步骤：{list}', list=list(step)))


def _maint_templates(codes) -> list:
    """合并各包的点检保养模板（同 key 合并：items_by_type 合并、types / skip_types 并集，其余后来的覆盖）。"""
    by: dict = {}
    order = []
    for code in codes:
        for t in _localized(load_all().get(code) or {}).get('maint_templates') or []:
            k = t['key']
            if k not in by:
                by[k] = {'items_by_type': {}, 'types': [], 'skip_types': []}
                order.append(k)
            cur = by[k]
            for kk, vv in t.items():
                if kk == 'items_by_type':
                    cur['items_by_type'].update(vv)
                elif kk in ('types', 'skip_types'):
                    cur[kk] = cur[kk] + [x for x in vv if x not in cur[kk]]
                else:
                    cur[kk] = vv
    return [by[k] for k in order]


def after_equipment(conn=None) -> dict:
    """导入设备之后（虚拟工厂导入、设备导入、接入中心）：按设备类型建点检保养计划；演示数据里依赖设备的记录（夹具、NC 程序、停机计划）。
    幂等：已有的跳过；设备还没有的记录留到下次。"""
    if conn is None:
        with db.engine.begin() as c:
            return after_equipment(c)
    c = conn
    codes = applied_codes(c)
    tpls = _maint_templates(codes)
    today = db.clock.now().date()
    n = 0
    if tpls:
        for e in db.rows(c, 'equipment', order=TABLES['equipment'].c.id):
            for t in tpls:
                if e['etype'] in (t.get('skip_types') or []):
                    continue
                # 有 default_items 的模板对所有设备类型（除 skip_types）；否则只对 types 里列出的类型
                if not t.get('default_items') and e['etype'] not in (t.get('types') or []):
                    continue
                # 只有覆盖项（没有 code）的模板：可能基础包没套用（旧库升级），用默认编码规则
                code = (t.get('code') or 'MP-{code}-' + str(t.get('key') or 'PM')).format(code=e['code'])
                if db.get(c, 'maint_plan', code=code):
                    continue
                items = (t.get('items_by_type') or {}).get(e['etype']) or t.get('items') or t.get('default_items') or _tr('外观、紧固、润滑')
                due = today + timedelta(days=int(t.get('next_due_days') or 0) + (e['id'] % int(t['stagger']) if t.get('stagger') else 0))
                db.insert(c, 'maint_plan', {'code': code, 'name': t['name'].format(name=e['name'], code=e['code']), 'equipment': e['id'], 'mtype': t.get('mtype') or 'spot',
                                            'cycle_days': t.get('cycle_days') or 1, 'items': items, 'next_due': due}, raw=True)
                n += 1
    steps = []
    done_demo = set()
    for r in applied(c):
        if not r['demo'] or r['pack'] not in load_all():
            continue
        d = demo_of(r['pack'])
        if not d or d['_from'] in done_demo:
            continue
        done_demo.add(d['_from'])
        if db.rows(c, 'equipment', limit=1):
            for st in d.get('after_equipment') or []:
                steps.append(run_step(c, st, d['_dir']))
    return {'maint_plans': n, 'steps': steps}


# ───────────────────────── 变化清单 ─────────────────────────
IMPORT_ENTITY = {'opening_stock': 'stock', 'route': 'route', 'insp_template': 'insp_template'}     # 导入器没写目标实体的：列表页用哪个实体


def step_entity(step) -> str | None:
    """一步配置 / 演示数据写进哪个实体（列表链接用）：实体步骤 / 导入器的实体；附件进知识库；系统参数没有列表。"""
    from . import importer as I
    if 'entity' in step:
        return step['entity']
    if 'import' in step:
        imp = I.get(step['import'])
        return imp.entity or IMPORT_ENTITY.get(step['import']) or (step['import'] if step['import'] in BY_NAME else None)
    if 'files' in step:
        return 'kb_doc'
    return None


def _owned_values() -> dict:
    """'实体.字段' → {选项值或它的中文名: 选项值}：包自带的选项（模板文件里的行可能写选项名而不是值）。"""
    out: dict = {}
    for pk in load_all().values():
        for path, opts in (pk.get('enums') or {}).items():
            m = out.setdefault(path, {})
            for k, v in opts.items():
                m[k] = k
                m.setdefault(v, k)
    return out


def data_link(entity, rows) -> str:
    """模板这一步建的数据在哪看：/e/<实体>，能收窄就收窄——这些行共用一个模板自带的选项（?f_<字段>=…），或者编码 / 标题有共同前缀、
    标签有共同的词（?q=…，列表页把它填进搜索框）。"""
    if not entity or entity not in BY_NAME:
        return ''
    base = '/e/' + entity
    rows = [r for r in rows or [] if isinstance(r, dict)]
    if not rows:
        return base
    owned = _owned_values()
    for f in BY_NAME[entity].fields:
        own = owned.get(f'{entity}.{f.name}')
        if not own:
            continue
        vals = {own.get(r.get(f.name), r.get(f.name)) for r in rows}
        if len(vals) == 1 and next(iter(vals)) in own:
            return f'{base}?f_{f.name}={urllib.parse.quote(str(next(iter(vals))))}'
    key = next((k for k in ('code', 'tpl_code', 'title') if all(r.get(k) for r in rows)), None)
    vals = [str(r[key]) for r in rows] if key else []
    pre = vals[0] if len(set(vals)) == 1 else os.path.commonprefix(vals).rstrip('0123456789')
    if len(pre.strip()) < 2:
        tags = [{t.strip() for t in re.split(r'[,;\s]+', str(r.get('tags') or '')) if t.strip()} for r in rows]
        common = set.intersection(*tags) if tags and all(tags) else set()
        pre = sorted(common, key=lambda t: (-len(t), t))[0] if common else ''
    pre = pre.strip()
    return f'{base}?q={urllib.parse.quote(pre)}' if len(pre) >= 2 else base


def _annotate(r, step) -> dict:
    ent = step_entity(step)
    r['entity'] = ent
    r['path'] = data_link(ent, step.get('rows') or []) if ent else ''
    return r


def demo_info(d) -> dict:
    """演示数据一句话说清：另建哪个示范工厂、多少条主数据、几张工单（行数按演示文件，已有的不会重复建）。"""
    plant, master, wo = '', 0, 0
    for st in (d.get('steps') or []) + (d.get('after_equipment') or []):
        rows = st.get('rows') or []
        ent = step_entity(st)
        if ent == 'plant' and rows and not plant:
            plant = rows[0].get('name') or rows[0].get('code') or ''
        if ent == 'work_order':
            wo += len(rows)
        elif ent and 'files' not in st:
            master += len(rows)
    return {'pack': d.get('_from'), 'name': d.get('name') or '', 'plant': plant, 'master_rows': master, 'work_orders': wo, 'description': d.get('description') or ''}


def _changes(c, order, report, demos, new_enums, fresh) -> dict:
    """这次应用（或预览）会改变什么：给人看的清单（界面 PackChanges.vue 组织成句子和链接）。
    fresh：这次新应用或点名要应用的模板（已应用过的依赖如"通用"不算，它的步骤只在真建了数据时列出）。"""
    from ..schema_impl import T as _T
    rt = _T['report_def']
    data = []
    for s in report['steps']:
        if not s.get('entity') or not (s.get('demo') or s.get('pack_code') in fresh or s.get('create')):
            continue
        data.append({k: s.get(k) for k in ('pack', 'pack_code', 'demo', 'step', 'entity', 'path', 'rows', 'create', 'update', 'skip', 'deferred')})
    # 一共新增多少：预览标题和应用记录都用这一份（2.0.2：以前预览按全部步骤数、记录按这份清单数，系统参数这种没有列表页的步骤只算进了预览）
    totals = {'create': sum(s.get('create') or 0 for s in data), 'skip': sum((s.get('skip') or 0) + (s.get('update') or 0) for s in data),
              'deferred': sum(s.get('deferred') or 0 for s in data),
              'settings': sum(s.get('create') or 0 for s in report['steps'] if not s.get('entity'))}
    order = [code for code in order if code in fresh]
    reps = []
    for code in order:
        raw = load_all()[code].get('reports') or []           # 报表按包里的名字建（_install_reports），界面语言的名字可能不同：按位置对应
        have = {r['name']: r['id'] for r in c.execute(sa.select(rt.c.id, rt.c.name).where(rt.c.source == f'pack:{code}')).mappings()}
        for i, r in enumerate(get(code).get('reports') or []):
            rid = have.get(raw[i]['name']) if i < len(raw) else None
            reps.append({'pack': code, 'name': r['name'], 'dataset': r.get('dataset'), 'id': rid or have.get(r['name'])})
    return {
        'packs': order, 'modules': report.get('modules') or [],
        'enums': [{'path': p, 'options': opts} for p, opts in new_enums.items()],
        'data': data, 'totals': totals, 'reports': reps,
        'kpis': [{'pack': code, 'key': k.get('key'), 'label': k.get('label'), 'target': k.get('target'), 'unit': k.get('unit'), 'dir': k.get('dir')}
                 for code in order for k in get(code).get('kpis') or []],
        'device_templates': [{'pack': t['pack'], 'code': t.get('code'), 'name': t.get('name'), 'etype': t.get('etype'), 'installed': t.get('installed')}
                             for t in device_templates_status(order)],
        'maint_templates': [{'pack': code, 'key': m.get('key'), 'name': m.get('name') or '', 'types': list((m.get('items_by_type') or {}).keys()) or list(m.get('types') or [])}
                            for code in order for m in get(code).get('maint_templates') or []],
        'demo': [demo_info(d) for d in demos],
        'after_equipment': report.get('after_equipment') or None,
    }


# ───────────────────────── 应用 / 预览 ─────────────────────────
def _apply(c, codes, demo, user) -> dict:
    allp = load_all()
    for code in codes:
        if code not in allp:
            raise PackError(_tr('没有行业模板 {code}', code=code))
    order = closure(codes)
    have = {r['pack']: r for r in applied(c)}
    demos = []
    if demo:
        for code in order:
            d = demo_of(code)
            if d and d['_from'] not in [x['_from'] for x in demos]:
                for r in d.get('requires') or []:
                    if r not in order:
                        order += [x for x in closure([r]) if x not in order]
                demos.append(d)
    report = {'packs': order, 'steps': [], 'reports': 0, 'enums': {}, 'modules': []}
    now = db.clock_wall()
    new_enums: dict = {}         # 这次真正新出现的选项（应用前字段里还没有的）
    for code in order:
        for path, opts in (allp[code].get('enums') or {}).items():
            f = _field(path)
            cur = set(f.enum or {}) if f else set()
            for k, v in (get(code).get('enums') or {}).get(path, opts).items():
                if k not in cur:
                    new_enums.setdefault(path, {})[k] = v
    inserted = []                # 这次插入的 pack_applied 行（应用完把变化清单写进 summary）
    for code in order:
        pk = allp[code]
        if code not in have or code in codes:      # 再次应用已应用的模板也记一行：应用记录里能看到每次变了什么
            res = c.execute(T().insert().values(pack=code, version=pk.get('version'), demo=False, summary=None, applied_by=(user or {}).get('username') or 'system',
                                                applied_at=now))
            inserted.append(res.inserted_primary_key[0])
        for path, opts in (pk.get('enums') or {}).items():
            report['enums'].setdefault(path, {}).update(opts)
        report['modules'] += [m for m in pk.get('modules') or [] if m not in report['modules']]
    _cache['at'] = 0.0
    refresh_enums(c)
    for code in order:
        pk = allp[code]
        for st in pk.get('config') or []:
            r = run_step(c, st, pk['_dir'])
            r.update(pack=code, pack_code=code, demo=False)
            report['steps'].append(_annotate(r, st))
    for d in demos:
        for st in d.get('steps') or []:
            r = run_step(c, st, d['_dir'])
            r.update(pack=d['_from'] + _tr('·演示'), pack_code=d['_from'], demo=True)
            report['steps'].append(_annotate(r, st))
        res = c.execute(T().insert().values(pack=d['_from'], version=allp[d['_from']].get('version'), demo=True, summary={'demo': d.get('name')},
                                            applied_by=(user or {}).get('username') or 'system', applied_at=now))
        inserted.append(res.inserted_primary_key[0])
        for r in d.get('requires') or []:
            if not any(x['pack'] == r and x['demo'] for x in applied(c)):
                res = c.execute(T().insert().values(pack=r, version=allp[r].get('version'), demo=True, summary={'demo': d.get('name'), 'via': d['_from']},
                                                    applied_by=(user or {}).get('username') or 'system', applied_at=now))
                inserted.append(res.inserted_primary_key[0])
    report['reports'] = _install_reports(c, order, user)
    if db.rows(c, 'equipment', limit=1):
        report['after_equipment'] = after_equipment(c)
    report['new_enums'] = new_enums
    report['changes'] = _changes(c, order, report, demos, new_enums, [x for x in order if x not in have or x in codes])
    # 应用记录：这次插入的行带同一个批次号，第一行存整次的变化清单（预览在回滚的事务里，不留痕）
    batch = uuid.uuid4().hex[:12]
    for i, rid in enumerate(inserted):
        row = c.execute(sa.select(T().c.summary).where(T().c.id == rid)).first()
        summ = {**(row[0] or {}), 'batch': batch, 'requested': list(codes), 'with_demo': bool(demo)}
        if i == 0:
            summ['changes'] = report['changes']
        c.execute(T().update().where(T().c.id == rid).values(summary=summ))
    report['batch'] = batch
    _cache['at'] = 0.0
    return report


def _install_reports(c, codes, user) -> int:
    from ..schema_impl import T as _T
    rt = _T['report_def']
    n = 0
    for code in codes:
        for r in load_all()[code].get('reports') or []:
            if c.execute(sa.select(rt.c.id).where((rt.c.name == r['name']) & (rt.c.source == f'pack:{code}'))).first():
                continue
            c.execute(rt.insert().values(name=r['name'], dataset=r['dataset'], config=r.get('config') or {}, chart=r.get('chart') or 'table',
                                         owner=(user or {}).get('username') or 'admin', shared_roles=r.get('shared_roles') or ['*'], schedule=None,
                                         source=f'pack:{code}', remark=r.get('remark') or _tr('行业模板「{name}」自带', name=load_all()[code]["name"]),
                                         created_at=db.clock_wall(), updated_at=db.clock_wall()))
            n += 1
    return n


def apply(codes, demo=False, user=None, conn=None) -> dict:
    """应用行业模板（一个事务；conn 给了就用调用方的事务）。"""
    from .. import i18n
    if not i18n.seeding_en() and i18n.data_lang(i18n.lang()):     # templates are written in the UI language (data from locale/data-<lang>.json)
        with i18n.seed_translation():
            return apply(codes, demo, user, conn)
    if conn is not None:
        return _apply(conn, list(codes), demo, user)
    with context.acting(user, 'import') if user is not None else context.source('import'):
        with db.engine.connect() as c:
            tx = c.begin()
            try:
                rep = _apply(c, list(codes), demo, user)
                audit.audit(c, 'pack_apply', 'pack_applied', None, detail={'packs': rep['packs'], 'demo': demo,
                                                                            'created': sum(s.get('create', 0) for s in rep['steps'])},
                            target='pack:' + ','.join(codes), user=(user or {}).get('username') or 'system', source='import')
                tx.commit()
            except PackError as ex:
                tx.rollback()
                raise HTTPException(400, str(ex))
            except Exception:
                tx.rollback()
                raise
    _cache['at'] = 0.0
    refresh_enums()
    return {'ok': True, **rep}


def preview(codes, demo=False, user=None) -> dict:
    """预览：在事务里真跑一遍再回滚（新增 / 跳过 / 延后各多少都准）；再列出枚举、模块、KPI、报表、设备模板。"""
    with db.engine.connect() as c:
        tx = c.begin()
        try:
            rep = _apply(c, list(codes), demo, user)
            ok, err = True, None
        except PackError as ex:
            rep, ok, err = {'packs': closure(codes), 'steps': []}, False, str(ex)
        finally:
            tx.rollback()
    _cache['at'] = 0.0
    refresh_enums()
    allp = load_all()
    have = set(applied_codes())
    rep['ok'], rep['error'] = ok, err
    rep['detail'] = [pack_out(code, have) for code in rep['packs']]
    rep['new_enums'] = {}
    for code in rep['packs']:
        for path, opts in (allp[code].get('enums') or {}).items():
            f = _field(path)
            cur = set(f.enum or {}) if f else set()
            add = {k: v for k, v in opts.items() if k not in cur}
            if add:
                rep['new_enums'].setdefault(path, {}).update(add)
    return rep


def device_templates_status(codes) -> list:
    """包里引用的设备类型模板在 M2 的模板库（device_template）里有没有。"""
    out = []
    have = set()
    if 'device_template' in BY_NAME:
        try:
            with db.engine.connect() as c:
                have = {r[0] for r in c.execute(sa.select(TABLES['device_template'].c.code))}
        except Exception:
            have = set()
    for code in codes:
        for t in (load_all().get(code) or {}).get('device_templates') or []:
            out.append({**t, 'pack': code, 'installed': t['code'] in have, 'library': 'device_template' in BY_NAME})
    return out


def pack_out(code, have=None) -> dict:
    pk = get(code)
    have = set(applied_codes()) if have is None else have
    d = demo_of(code)
    step_info = []
    from . import importer as I
    for st in pk.get('config') or []:
        if 'import' in st:
            step_info.append({'what': I.get(st['import']).label, 'rows': len(st.get('rows') or [])})
        elif 'entity' in st:
            step_info.append({'what': BY_NAME[st['entity']].label, 'rows': len(st.get('rows') or [])})
        elif 'settings' in st:
            step_info.append({'what': _tr('系统参数'), 'rows': len(st['settings'])})
    demo_info = []
    if d:
        for st in (d.get('steps') or []) + (d.get('after_equipment') or []):
            if 'import' in st:
                demo_info.append({'what': I.get(st['import']).label, 'rows': len(st.get('rows') or [])})
            elif 'entity' in st:
                demo_info.append({'what': BY_NAME[st['entity']].label, 'rows': len(st.get('rows') or [])})
    rec = next((r for r in applied() if r['pack'] == code), None)
    return {'code': code, 'name': pk['name'], 'version': pk.get('version'), 'kind': pk.get('kind'), 'industry': pk.get('industry'),
            'publisher': pk.get('publisher') or 'SmartMOM', 'license': pk.get('license') if pk.get('license') in LICENSES else 'free', 'sku': pk.get('sku') or None,
            'description': pk.get('description'), 'requires': pk.get('requires') or [], 'modules': pk.get('modules') or [], 'enums': pk.get('enums') or {},
            'kpis': pk.get('kpis') or [], 'reports': [{'name': r['name'], 'dataset': r['dataset'], 'chart': r.get('chart')} for r in pk.get('reports') or []],
            'device_templates': device_templates_status([code]), 'maint_templates': pk.get('maint_templates') or [], 'config': step_info,
            'demo': {'name': d.get('name'), 'description': d.get('description'), 'requires': d.get('requires') or [], 'steps': demo_info} if d else None,
            'applied': code in have, 'applied_at': db.jsonable(rec['applied_at']) if rec else None, 'applied_version': rec['version'] if rec else None,
            'applied_demo': bool(rec and rec['demo']),
            # 包头（包市场）：发布者 / 授权（free | commercial）/ SKU，可能缺省；tier = official | partner | local
            'publisher': pk.get('publisher') or '', 'license': pk.get('license') or 'free', 'sku': pk.get('sku') or '', 'tier': tier_of(pk)}


def record_count(step) -> int:
    """这一步建了几条记录：一条记录占多行的导入（检验模板 + 项目、工艺路线 + 工序）按导入器的标识列去重，其余按行数。"""
    rows = [r for r in step.get('rows') or [] if isinstance(r, dict)]
    head = None
    if 'import' in step:
        from . import importer as I
        try:
            head = I.get(step['import']).head
        except Exception:  # noqa: BLE001
            head = None
    if head and rows and all(r.get(head) for r in rows):
        return len({str(r[head]) for r in rows})
    return len(rows)


def live_count(c, entity, step, user=None):
    """模板这一步建的记录现在还剩几条：按模板行的标识（导入器的标识列，或编码 / 标题）到库里找，删掉的不算；按这个人的数据范围数。
    数不了（没有能对上的标识列）返回 None，菜单就用模板里的条数。"""
    from .. import crud
    rows = [r for r in step.get('rows') or [] if isinstance(r, dict)]
    if not rows or entity not in BY_NAME:
        return None
    try:
        _, conds, t = crud.build_query(entity, {}, user)          # 只有数据范围（和列表页一样）
        head = None
        if 'import' in step:
            from . import importer as I
            try:
                head = I.get(step['import']).head
            except Exception:  # noqa: BLE001
                head = None
        if head and all(r.get(head) for r in rows):          # 一条记录占多行（检验模板 + 项目、路线 + 工序）：标识列 tpl_code / route_code 对实体的编码
            key, col = head, head if head in t.c else 'code'
        else:
            key = next((k for k in ('code', 'title', 'name') if k in t.c and all(r.get(k) for r in rows)), None)
            col = key
        if not key or col not in t.c:
            return None
        cnt = sa.select(sa.func.count()).select_from(t).where(t.c[col].in_(sorted({str(r[key]) for r in rows})))
        for x in conds:
            cnt = cnt.where(x)
        return int(c.execute(cnt).scalar() or 0)
    except Exception:   # noqa: BLE001
        return None


def nav_content(codes=None, user=None) -> dict:
    """已应用的行业模板建了哪些数据（配置数据 + 它的报表），每条带列表链接：{模板编码: [{kind, entity, label, count, tpl_count, path}]}。
    count = 模板建的记录现在还剩几条（删了就少），tpl_count = 模板建了几条。
    "按系统"菜单里行业套件的"模板带来的数据"一组用它（web/src/layout/nav.ts kitContent）。"""
    from ..schema_impl import T as _T
    rt = _T['report_def']
    out: dict = {}
    codes = applied_codes() if codes is None else codes
    try:
        with db.engine.connect() as c:
            reps = [dict(r) for r in c.execute(sa.select(rt.c.id, rt.c.name, rt.c.source).where(rt.c.source.like('pack:%'))).mappings()]
    except Exception:   # noqa: BLE001
        reps = []
    for code in codes:
        if code not in load_all() or code == 'common':
            continue
        pk = get(code)
        items = []
        for st in pk.get('config') or []:
            ent = step_entity(st)
            if not ent or ent not in BY_NAME:
                continue
            n = record_count(st)
            items.append({'kind': 'data', 'entity': ent, 'label': BY_NAME[ent].label, 'count': n, 'tpl_count': n, 'path': data_link(ent, st.get('rows') or []), '_step': st})
        for r in reps:
            if r['source'] == f'pack:{code}':
                items.append({'kind': 'report', 'label': r['name'], 'path': f"/impl/reports?id={r['id']}"})
        out[code] = items
    try:
        with db.engine.connect() as c:
            for items in out.values():
                for it in items:
                    if it['kind'] == 'data':
                        n = live_count(c, it['entity'], it['_step'], user)
                        if n is not None:
                            it['count'] = n
    except Exception:   # noqa: BLE001
        pass
    for items in out.values():
        for it in items:
            it.pop('_step', None)
    return out


def list_packs() -> list:
    have = set(applied_codes())
    return [pack_out(code, have) for code in load_all()]


def history() -> list:
    with db.engine.connect() as c:
        return [{k: db.jsonable(v) for k, v in dict(r).items()} for r in c.execute(sa.select(T()).order_by(T().c.id.desc())).mappings()]


def install():
    from .. import schema as sch
    if _spec not in sch.SPEC_HOOKS:
        sch.SPEC_HOOKS.append(_spec)
    try:
        refresh_enums()
    except Exception:
        pass


_ = datetime
