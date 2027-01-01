"""通用增删改查：/api/e/<实体>，以及实体动作 /api/e/<实体>/<id>/do/<动作>。

5.0：每个接口自动检查权限点（<模块>.<实体>.read/create/update/delete/<动作>，见 perms.py）和数据范围（列表只出范围内的，
单条读写范围外的 404/403）；写入自动记审计（db.insert/update/delete 记改前改后，实体动作另记一条带参数和改动的 action）。
登录用户和 API 密钥都能调。"""
from .i18n import _tr
import csv
import io
import re

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse

from . import audit, context, db, idem, perms, secretfields
from .auth import principal
from .schema import BY_NAME, STAMP_BY, TABLES
from .secretfields import HASH_FIELDS, MASK, WRITE_ONLY          # noqa: F401  （别的模块从 crud 取）

router = APIRouter()
ACTIONS: dict = {}          # (实体, 动作) -> fn(conn, row, body, user) -> dict|None
HOOKS: dict = {}            # (实体, 'after_save') -> fn(conn, id, user)
SAVE_HOOKS: list = []       # fn(conn, 实体, id, 用户, 'create'|'update')：通用接口新增 / 修改之后（在 HOOKS 的 after_save 之后，同一事务）
# M3 可配置（smartmom/impl）：自定义字段的筛选 / 排序 / 搜索 / 导出列 / 引用标签；写入前的守卫（必填、审批流程）
EXT_FILTER = None           # fn(实体, 表, 字段, 'eq'|'ge'|'lt', 值) -> 条件 | None
EXT_SORT = None             # fn(实体, 表, 字段) -> 排序表达式 | None
EXT_SEARCH = None           # fn(实体, 表, 关键词) -> [条件]
EXT_COLS = None             # fn(实体) -> [(键, 中文名, 取值函数(行))]
HIDDEN = None               # fn(实体, 用户) -> {字段名}：表单配置里对这个用户的角色隐藏的字段，导出 CSV 时不出这些列（impl/forms.py 挂上）
LABEL_HOOKS: list = []      # fn(conn, 实体, 行列表)：补 <字段>__label；会遮盖 / 去掉字段的钩子标 fn.masks = True（修改记录的旧值、新值也过一遍，见 _mask_rows）
GUARDS: list = []           # fn(实体, 操作, 请求体, 用户, 当前行|None) -> None 继续 | dict 直接作为响应返回（如"已提交审批"）；可抛 HTTPException
CREATORS: dict = {}         # 实体 -> fn(请求体, 用户) -> 响应：新建要走专门流程的实体（报工记录 = 正式报工：检查报工规则、累加到工序），通用新增接口直接交给它
SAVE_HOOKS: list = []       # fn(conn, 实体, id, 用户, 'create'|'update')：通用接口新增 / 修改之后（在 HOOKS 的 after_save 之后，同一事务）
BEFORE_UPDATE: list = []    # fn(conn, 实体, 改前的行, 要写的字段, 用户)：通用接口修改写库之前（同一事务；可抛 HTTPException 拦下，也可往字段里补值一起写），
#                             如不合格品改成关闭时回写数量
DELETE_HOOKS: list = []     # fn(conn, 实体, 当前行)：通用接口删除之前（同一事务；可抛 HTTPException 拦下）
AFTER_DELETE: list = []     # fn(conn, 实体, 删掉的行)：通用接口删除之后（同一事务），如删了工序后重排剩下的工序
ACTION_HOOKS: list = []     # fn(conn, 实体, 行, 动作, 请求体, 用户, 动作结果)：实体动作执行之后（同一事务；如单据转换的反写、自动生单）
# 命名视图：(实体, 视图名) -> (中文名, fn(table) -> SQL 条件)。列表接口 ?view=<名> 使用；首页计数等也调同一个函数，口径一致
VIEWS: dict = {}


def view(entity, name, label):
    def deco(fn):
        VIEWS[(entity, name)] = (label, fn)
        return fn
    return deco


def action(entity, name):
    def deco(fn):
        ACTIONS[(entity, name)] = fn
        return fn
    return deco


def label_of(r: dict) -> str:
    for a, b in (('code', 'name'), ('sn', None), ('username', 'name'), ('title', None), ('name', None), ('code', None), ('ladle', None)):
        if r.get(a):
            if b and r.get(b) and str(r[b]).startswith(f'{r[a]} '):      # 名称里已带编号（AGV / "AGV 车队"）：不重复成 "AGV AGV 车队"
                return str(r[b])
            return f"{r[a]} {r[b]}" if b and r.get(b) and r.get(b) != r.get(a) else str(r[a])
    return f"#{r['id']}"


def attach_labels(conn, entity: str, items: list[dict]):
    e = BY_NAME[entity]
    for f in e.fields:
        if f.t != 'ref':
            continue
        ids = {r[f.name] for r in items if r.get(f.name)}
        if not ids:
            continue
        t = TABLES[f.ref]
        lab = {r['id']: label_of(dict(r)) for r in conn.execute(sa.select(t).where(t.c.id.in_(ids))).mappings()}
        for r in items:
            if r.get(f.name):
                r[f.name + '__label'] = lab.get(r[f.name], f'#{r[f.name]}')
    picks = [f for f in e.fields if f.pick in ('role', 'channel', 'empcode')]
    if picks and items:
        _pick_labels(conn, items, picks)
    keys = [f for f in e.fields if f.t == 'str' and _key_kind(entity, f)]
    if keys and items:
        _key_labels(conn, entity, items, keys)
    _stamp_labels(conn, e, items)
    for h in LABEL_HOOKS:
        h(conn, entity, items)
    return secretfields.mask_rows(entity, items, context.actor())          # 哈希不出通用接口，密钥遮住（smartmom/secretfields.py）


def _stamp_labels(conn, e, items):
    """创建人 / 修改人（created_by / updated_by，存的是账号）补 __label：账号的姓名，后台任务写的 system 显示“系统”。
    同名的是业务字段的（停机计划的“登记人”…）按那个字段自己的显示，不管。"""
    own = {f.name for f in e.fields}
    ks = [k for k in STAMP_BY if k not in own]
    vals = {r.get(k) for r in items for k in ks if r.get(k)}
    if not vals:
        return
    t = TABLES['sys_user']
    names = {a: b for a, b in conn.execute(sa.select(t.c.username, t.c.name).where(t.c.username.in_(vals - {'system'}))) if b} if vals - {'system'} else {}
    for r in items:
        for k in ks:
            v = r.get(k)
            if v:
                r[k + '__label'] = _tr('系统') if v == 'system' else names.get(v, v)


def _split(v) -> list:
    return [x.strip() for x in str(v or '').replace(chr(0xff0c), ',').split(',') if x.strip()]


def _pick_labels(conn, items, fields):
    """角色、消息通道、工号字段（schema.PICKS）补 <字段>__label：列表和详情显示角色名、通道名称、姓名，不显示编码。"""
    from . import i18n
    from .schema import ROLES
    for kind, en in (('channel', 'msg_channel'), ('empcode', 'employee')):
        fs = [f for f in fields if f.pick == kind]
        vals = {(r.get(f.name) or '').strip() for f in fs for r in items} - {''}
        if not vals or en not in TABLES:
            continue
        t = TABLES[en]
        names = {a: b for a, b in conn.execute(sa.select(t.c.code, t.c.name).where(t.c.code.in_(vals))) if b}
        if kind == 'channel':
            names['inbox'] = _tr('站内消息')
        for f in fs:
            for r in items:
                n = names.get((r.get(f.name) or '').strip())
                if n:
                    r[f.name + '__label'] = n
    fields = [f for f in fields if f.pick == 'role']
    if not fields:
        return
    roles = {**ROLES, **{k: v['name'] for k, v in perms.roles().items()}}
    sep = chr(0x3001) if i18n.lang().startswith('zh') else ', '
    for f in fields:
        for r in items:
            xs = _split(r.get(f.name))
            if xs:
                r[f.name + '__label'] = sep.join(_tr(roles.get(x) or x) for x in xs)


# 币种下拉：主数据「币种」里启用的在前，再列 ISO 4217 在用的代码（常用的带名称）
CURRENCY_NAMES = {'CNY': '人民币', 'USD': '美元', 'EUR': '欧元', 'GBP': '英镑', 'JPY': '日元', 'HKD': '港元', 'TWD': '新台币', 'KRW': '韩元', 'SGD': '新加坡元',
                  'MYR': '马来西亚林吉特', 'THB': '泰铢', 'VND': '越南盾', 'IDR': '印尼盾', 'INR': '印度卢比', 'AUD': '澳元', 'CAD': '加元', 'CHF': '瑞士法郎',
                  'MXN': '墨西哥比索', 'BRL': '巴西雷亚尔'}
CURRENCY_CODES = [*CURRENCY_NAMES, *(x for x in (
    'AED AFN ALL AMD ANG AOA ARS AWG AZN BAM BBD BDT BHD BIF BMD BND BOB BSD BTN BWP BYN BZD CDF CLP COP CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB FJD FKP '
    'GEL GHS GIP GMD GNF GTQ GYD HNL HTG HUF ILS IQD IRR ISK JMD JOD KES KGS KHR KMF KPW KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR '
    'MVR MWK MZN NAD NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SHP SLE SOS SRD SSP STN SVC SYP SZL TJS TMT TND '
    'TOP TRY TTD TZS UAH UGX UYU UZS VES VUV WST XAF XCD XOF XPF YER ZAR ZMW ZWG').split())]


def _key_kind(entity, f):
    """存键的下拉字段（schema.PICKS / VALUES_ENT）：enum:<实体>.<字段> 选项的键、entity 实体名、flow 审批流程编码；不是的返回 None。"""
    from .schema import VALUES_ENT
    p = getattr(f, 'pick', None) or ''
    if p.startswith('enum:') or p in ('entity', 'entity:all', 'flow'):
        return p
    return 'entity' if p == 'values' and f'{entity}.{f.name}' in VALUES_ENT else None


def _key_labels(conn, entity, items, fields):
    """存键的字段补 <字段>__label：选项名、实体的中文名、流程名称（多选的用顿号 / 逗号连起来）。认不出的键不补，列表里照原样显示。"""
    from . import i18n
    sep = chr(0x3001) if i18n.lang().startswith('zh') else ', '
    flows = None
    for f in fields:
        kind = _key_kind(entity, f)
        if kind.startswith('enum:'):
            en, fn = kind[5:].split('.')
            fd = next((x for x in BY_NAME[en].fields if x.name == fn), None) if en in BY_NAME else None
            names = {k: _tr(v) for k, v in ((fd.enum or {}) if fd is not None else {}).items()}
        elif kind == 'flow':
            if flows is None:
                from .schema_impl import T as _IT
                t = _IT.get('approval_flow')
                flows = {a: b for a, b in conn.execute(sa.select(t.c.code, t.c.name)) if a and b} if t is not None else {}
            names = flows
        else:
            names = None
        for r in items:
            xs = _split(r.get(f.name))
            got = [(_tr(BY_NAME[x].label) if x in BY_NAME else None) if names is None else names.get(x) for x in xs]
            if xs and any(got):
                r[f.name + '__label'] = sep.join(g or x for g, x in zip(got, xs))


@router.get('/api/pick/{kind}')
def pick_options(kind: str, f: str = '', material: int = 0, warehouse: int = 0, location: int = 0, user=Depends(principal)):
    """表单下拉的选项（schema.PICKS）：uom 计量单位（启用的）、currency 币种、post 岗位档案的名称、process 工序的名称（员工的岗位、技能）、
    person 人名（员工和账号的姓名）、insp_type 检验类型；customer / supplier / dept 客户、供应商、组织的名称（编码放在旁边）；
    channel 站内消息和消息通道的编码、empcode 员工工号、machine 工位上的设备；lot 物料有库存的批次（material=，可加 warehouse= / location=；没有库存记录时列物料批次档案）；
    values 开放词表字段的常用值（f=实体.字段，schema.VALUES）；flow / flowname 审批流程的编码 / 名称。
    登录就能取：填单的人不一定有读「计量单位」的权限，这里只给编码和名称；客户、供应商、组织要有那张表的读权限，没有就返回空。角色的选项前端直接用 /api/meta 的 roles。"""
    if kind == 'values':
        with db.engine.connect() as c:
            return _value_options(c, f, user)
    if kind == 'person':          # 员工档案（没离职的）和账号（启用的）的姓名；存的是姓名，同名的只列一次
        import datetime as _dt
        people: dict = {}
        et, ut, today = TABLES['employee'], TABLES['sys_user'], _dt.date.today()
        cols = [et.c.code, et.c.name] + ([et.c.leave_date] if 'leave_date' in et.c else [])
        with db.engine.connect() as c:
            for r in c.execute(sa.select(*cols).order_by(et.c.id).limit(20000)):
                left = r[2] if len(r) > 2 else None
                if r[1] and r[1].strip() and not (isinstance(left, _dt.date) and left <= today):
                    people.setdefault(r[1].strip(), r[0] or '')
            for a, b in c.execute(sa.select(ut.c.username, ut.c.name).where(ut.c.active.isnot(False)).order_by(ut.c.username).limit(5000)):
                if (b or a or '').strip():
                    people.setdefault((b or a).strip(), a)
        return [{'value': n, 'label': n, 'sub': s or ''} for n, s in people.items()]
    if kind in ('customer', 'supplier', 'dept'):          # 存名称，同名的只列一次；编码放在旁边，按编码也能搜
        en = 'org_unit' if kind == 'dept' else kind
        if not perms.can(user, perms.entity_perm(en, 'read')):          # 往来单位名单只给能读这张表的（小权限的 API 密钥、自定义角色拿不到）；表单里仍可直接输入
            return []
        t = TABLES[en]
        q = sa.select(t.c.code, t.c.name).order_by(t.c.id).limit(20000)
        for col in ('active', 'enabled'):          # 停用的不列
            if col in t.c:
                q = q.where(t.c[col].isnot(False))
        named: dict = {}
        with db.engine.connect() as c:
            for a, b in c.execute(q):
                if (b or '').strip():
                    named.setdefault(b.strip(), a or '')
        return [{'value': n, 'label': n, 'sub': a} for n, a in named.items()]
    if kind == 'lot':             # 批次跟着物料走：有库存的（数量要能读库存才显示）
        if not material:
            return []
        st = TABLES['stock']
        q = sa.select(st.c.lot, sa.func.sum(st.c.qty)).where((st.c.material == material) & st.c.lot.isnot(None) & (st.c.lot != '') & (st.c.qty > 0))
        q = q.where(st.c.warehouse == warehouse) if warehouse else q
        q = q.where(st.c.location == location) if location else q
        show = perms.can(user, perms.entity_perm('stock', 'read'))
        with db.engine.connect() as c:
            res = [{'value': n, 'label': n, 'sub': f'{float(k or 0):g}' if show else ''} for n, k in c.execute(q.group_by(st.c.lot).order_by(st.c.lot).limit(500))]
            if not res and 'mat_lot' in TABLES:
                mt = TABLES['mat_lot']
                res = [{'value': n, 'label': n} for (n,) in c.execute(sa.select(mt.c.lot).where(mt.c.material == material).distinct().order_by(mt.c.lot.desc()).limit(200)) if n]
        return res
    if kind == 'channel':         # 站内消息 + 消息通道（存编码；发送时按编码或类型找通道）
        t = TABLES['msg_channel']
        with db.engine.connect() as c:
            rows = c.execute(sa.select(t.c.code, t.c.name, t.c.ctype).order_by(t.c.id)).all()
        return [{'value': 'inbox', 'label': _tr('站内消息'), 'sub': 'inbox'}] + [{'value': a, 'label': b or a, 'sub': f'{a} · {ct}' if ct else a}
                                                                               for a, b, ct in rows if a and a != 'inbox']
    if kind == 'machine':         # 排产设备：工位上绑的设备（存设备编码），没绑设备的工位存工位编码；旁边写工位组
        wt, et = TABLES['workstation'], TABLES['equipment']
        with db.engine.connect() as c:
            rows = c.execute(sa.select(wt.c.code, wt.c.name, wt.c.group, et.c.code, et.c.name)
                             .select_from(wt.outerjoin(et, et.c.id == wt.c.equipment)).order_by(wt.c.group, wt.c.code)).all()
        seen: dict = {}
        for wc, wn, g, ec, en in rows:
            seen.setdefault(ec or wc, (f'{ec or wc} {(en if ec else wn) or ""}'.strip(), g or wc))
        return [{'value': k, 'label': a, 'sub': b} for k, (a, b) in seen.items()]
    if kind == 'empcode':         # 员工工号（存工号，显示姓名）
        t = TABLES['employee']
        with db.engine.connect() as c:
            rows = c.execute(sa.select(t.c.code, t.c.name).order_by(t.c.id).limit(20000)).all()
        return [{'value': a, 'label': b or a, 'sub': a} for a, b in rows if a]
    if kind == 'insp_type':       # 检验类型：存编码（IQC、IPQC…）
        t = TABLES['insp_type']
        q = sa.select(t.c.code, t.c.name).order_by(t.c.id)
        with db.engine.connect() as c:
            rows = c.execute(q.where(sa.or_(t.c.status.is_(None), t.c.status != 'disabled')) if 'status' in t.c else q).all()
        return [{'value': a, 'label': b or a, 'sub': a if b and b != a else ''} for a, b in rows if a]
    if kind == 'uom':
        t = TABLES['uom']
        q = sa.select(t.c.code, t.c.name).order_by(t.c.id)
        with db.engine.connect() as c:
            rows = c.execute(q.where(t.c.active.isnot(False)) if 'active' in t.c else q).all()
        from . import i18n
        opts = {}
        for a, b in rows:
            if not i18n.is_zh():          # 预置的计数单位编码是中文：英文界面给英文写法，和字段默认值（件 → pcs）、英文演示数据一致，不把中文编码存进英文数据
                a, b = i18n.UNIT_EN.get(a, a), i18n.seed_value(b) if a not in i18n.UNIT_EN else ''
            if a:
                opts.setdefault(a, a if not b or b == a else f'{a} {b}')
        return [{'value': a, 'label': x} for a, x in opts.items()]
    if kind == 'currency':
        from . import i18n
        t = TABLES['currency']
        with db.engine.connect() as c:
            own = {r.code: (r.name if i18n.is_zh() else i18n.seed_value(r.name)) for r in c.execute(sa.select(t.c.code, t.c.name).order_by(t.c.id)) if r.code}
        names = {**{x: _tr(n) for x, n in CURRENCY_NAMES.items()}, **own}
        return [{'value': x, 'label': f'{x} {names[x]}' if names.get(x) else x} for x in dict.fromkeys([*own, *CURRENCY_CODES])]
    if kind in ('flow', 'flowname'):      # 审批流程（系统 › 审批流程）：flow 存编码、显示名称；flowname 存名称（同名的只列一次）
        from .schema_impl import T as _IT
        t = _IT.get('approval_flow')
        with db.engine.connect() as c:
            rows = c.execute(sa.select(t.c.code, t.c.name).order_by(t.c.id)).all() if t is not None else []
        if kind == 'flow':
            return [{'value': a, 'label': b or a, 'sub': a if b and b != a else ''} for a, b in rows if a]
        flows: dict = {}
        for a, b in rows:
            if (b or '').strip():
                flows.setdefault(b.strip(), a or '')
        return [{'value': n, 'label': n, 'sub': a} for n, a in flows.items()]
    if kind in ('post', 'process'):           # 存的是名称：同名的只列一次
        t = TABLES['job_post' if kind == 'post' else 'process']
        seen: dict = {}
        with db.engine.connect() as c:
            for a, b in c.execute(sa.select(t.c.code, t.c.name).order_by(t.c.id)):
                if b:
                    seen.setdefault(b.strip(), a)
            if kind == 'post':          # 没建岗位档案的工厂：名单里已经用着的岗位也能选
                et = TABLES['employee']
                for (b,) in c.execute(sa.select(et.c.post).where(et.c.post.isnot(None)).group_by(et.c.post).order_by(sa.func.min(et.c.id))):
                    if b.strip():
                        seen.setdefault(b.strip(), '')
        return [{'value': n, 'label': n, 'sub': a or ''} for n, a in seen.items()]
    raise HTTPException(404, _tr('没有这个接口'))


def _value_options(c, path: str, user) -> list:
    """开放词表字段（schema.VALUES）的常用值：内置的几项（按界面语言）、「字典」里给它加的、这个字段和相关字段（VALUE_SRC）填过的值
    （按用得多少排，每个字段取前 200 个）。填过的值要能读那张表才给。表单里也能直接输入新值。
    VALUE_SRC 里的 '@entity' = 全部业务对象的实体名；存实体名的字段（VALUES_ENT 和用到 '@entity' 的）显示实体的中文名，实体名放在旁边。"""
    from .schema import ENTITIES, VALUES, VALUE_SRC, VALUES_ENT, VALUES_MANY, VALUES_NOUSED
    if path not in VALUES:
        raise HTTPException(404, _tr('没有这个接口'))
    out_: dict = {}
    for x in VALUES[path]:
        out_.setdefault(x if path in VALUES_ENT else _tr(x), None)
    if '@entity' in VALUE_SRC.get(path, []):
        for e in ENTITIES:
            if not e.internal:
                out_.setdefault(e.name, None)
    if 'dict_item' in TABLES:
        dt = TABLES['dict_item']
        for (lab,) in c.execute(sa.select(dt.c.label).where((dt.c.path == path) & dt.c.active.isnot(False)).order_by(dt.c.sort, dt.c.id)):
            if lab and lab.strip():
                out_.setdefault(lab.strip(), None)
    for src in ([] if path in VALUES_NOUSED else [path]) + [s for s in VALUE_SRC.get(path, []) if s != '@entity']:
        en, fn = src.split('.')
        rule = en == 'code_rule'          # 编码规则的名称：填单的人多半读不了编码规则，名称不敏感，登录就给；停用的规则选了不起作用，不列
        if en not in TABLES or fn not in TABLES[en].c or not (rule or perms.can(user, perms.entity_perm(en, 'read'))):
            continue
        col = TABLES[en].c[fn]
        n = sa.func.count()
        cond = col.isnot(None) & (col != '')
        if rule:
            cond &= sa.func.coalesce(TABLES[en].c.status, 'active') == 'active'
        for v, _k in c.execute(sa.select(col, n).where(cond).group_by(col).order_by(n.desc()).limit(200)):
            for x in (_split(str(v).replace(chr(0x3001), ',')) if path in VALUES_MANY else [str(v).strip()]):
                if x:
                    out_.setdefault(x, None)
    from .cfgcenter import core as _cc
    off = _cc.dict_hidden(c, path)          # 「字典」里设成不显示的（内置值、加过的值）：下拉里不列，表单里照样能直接输入
    if path in VALUES_ENT or '@entity' in VALUE_SRC.get(path, []):
        return [{'value': x, 'label': _tr(BY_NAME[x].label), 'sub': x} if x in BY_NAME else {'value': x, 'label': x} for x in out_ if x not in off]
    return [{'value': x, 'label': x} for x in out_ if x not in off]


def out(items):
    return [{k: db.jsonable(v) for k, v in r.items()} for r in items]


def _ent(entity):
    if entity not in BY_NAME:
        raise HTTPException(404, _tr('没有实体 {entity}', entity=entity))
    return BY_NAME[entity], TABLES[entity]


_SQLITE_STATE = {'UNIQUE': '23505', 'NOT NULL': '23502', 'CHECK': '23514', 'FOREIGN KEY': '23503'}


def integrity_msg(entity: str, ex) -> str:
    """数据库约束冲突 → 写明是哪个字段、什么问题。以前一律提示“编码重复”，没有唯一字段的表（检验项目）撞了主键也这么报，
    让人以为是填的值有问题。PostgreSQL 看 SQLSTATE 和错误详情里的“(列)=(值)”（中英文服务器都是这个格式），SQLite 看错误文字。"""
    o = getattr(ex, 'orig', None)
    diag = getattr(o, 'diag', None)
    state = getattr(o, 'sqlstate', None)
    cols, val = [], None
    m = re.search(r'\(([^()]*)\)=\((.*)\)', getattr(diag, 'message_detail', None) or '')
    if m:
        cols, val = [x.strip().strip('"') for x in m.group(1).split(',')], m.group(2)
    if not cols and getattr(diag, 'column_name', None):
        cols = [diag.column_name]
    if not state:
        m = re.search(r'(UNIQUE|NOT NULL|CHECK|FOREIGN KEY) constraint failed:?[ \t]*([^\n]*)', str(o or ex))
        if m:
            state = _SQLITE_STATE[m.group(1)]
            if state in ('23505', '23502'):
                cols = [x.strip().split('.')[-1] for x in m.group(2).split(',') if x.strip()]
    labels = {f.name: f.label for f in BY_NAME[entity].fields} if entity in BY_NAME else {}
    names = chr(0x3001).join(_tr(labels.get(x, x)) for x in cols)          # 顿号
    if state == '23505':
        if cols == ['id']:
            return _tr('保存没成功：自动编号和已有数据冲突，请再保存一次')
        if val is not None and len(val) <= 60:
            return _tr('{label}重复：{v}', label=names or _tr('编码'), v=val)
        return _tr('{label}重复', label=names or _tr('编码'))
    if state == '23502':
        return _tr('请填写{label}', label=names) if names else _tr('有必填的字段没填')
    if state == '23503':
        return _tr('{label}选的记录不存在', label=names) if names else _tr('引用的记录不存在')
    if state == '23514':
        return _tr('有字段的值不符合要求')
    return _tr('保存没成功：{e}', e=str(o or ex).strip().splitlines()[0][:200] if str(o or ex).strip() else '')


def guard(entity, op, body, user, row=None):
    """写入前的守卫（GUARDS）：返回 dict 时调用方直接把它作为响应（如"已提交审批"），不执行写入。别的服务代用户写实体时也可以调。"""
    for g in GUARDS:
        r = g(entity, op, body, user, row)
        if r is not None:
            return r
    return None


# 有这个动作的权限，或者有右边这个动作的权限就能做：能派工的人就能撤回派工（任务派工页的撤回也只要派工权限；以前建的角色不用逐个补勾）
ACT_PERM = {('wo_op', 'recall'): 'dispatch', ('wo_op', 'reassign'): 'dispatch'}


def _need(user, entity, op):
    perms.check(user, perms.entity_perm(entity, op))


def _scoped(user, entity, row, write=False):
    """单条记录的数据范围检查：读不到 → 404（不暴露存在），写不了 → 403。"""
    if not perms.in_scope(user, entity, row):
        raise HTTPException(403 if write else 404, _tr('不在你的数据范围内') if write else _tr('记录不存在'))


def _plain_value(col, v):
    """Filter value of a column that is not a form field (id, created_at ...), by the type of the column: PostgreSQL does not compare a number
    or a time with text."""
    try:
        if isinstance(col.type, sa.Integer):
            return int(v)
        if isinstance(col.type, sa.DateTime):
            d = db.parse_dt(v)
            if d is None:
                raise ValueError(v)
            return d
    except (TypeError, ValueError):
        raise HTTPException(400, _tr('筛选值不对：{v}', v=v))
    return v


def build_query(entity, params: dict, user=None):
    e, t = _ent(entity)
    q = sa.select(t)
    conds = []
    secret = secretfields.unsearchable(entity, user)          # 看不到的字段也不能拿来筛选、排序、搜索
    sc = perms.scope_cond(user, entity, t)
    if sc is not None:
        conds.append(sc)
    vname = (params.get('view') or '').strip()
    if vname:
        if (entity, vname) not in VIEWS:
            raise HTTPException(400, _tr('{label}没有视图 {vname}', label=e.label, vname=vname))
        conds.append(VIEWS[(entity, vname)][1](t))
    kw = (params.get('q') or '').strip()
    if kw:
        cols = [t.c[f.name] for f in e.fields if f.search] or [t.c[f.name] for f in e.fields if f.t == 'str' and f.name not in secret][:3]
        conds.append(sa.or_(*[c.ilike(f'%{kw}%') for c in cols], *(EXT_SEARCH(entity, t, kw) if EXT_SEARCH else [])))
    via = (params.get('via') or '').strip()
    if via:       # 经过中间表筛（联动下拉，schema.HIER）：via=<中间实体>.<指向上级的列>.<指向本实体的列>:<上级 id>，如 route_step.route.process:5
        try:
            spec, val = via.rsplit(':', 1)
            le, lc, tc = spec.split('.')
            lt, val = TABLES[le], int(val)
            if lc not in lt.c or tc not in lt.c:
                raise KeyError(lc)
        except (ValueError, KeyError):
            raise HTTPException(400, _tr('筛选值不对：{v}', v=via))
        if user is None or perms.can(user, perms.entity_perm(le, 'read')):
            conds.append(t.c.id.in_(sa.select(lt.c[tc]).where(lt.c[lc] == val)))
    lines = (params.get('lines') or '').strip()
    if lines:     # 某张单据明细行里引用到的记录（联动下拉，schema.CASCADE_BY 的 lines@）：lines=<单据实体>:<单据 id>，如 purchase_receipt:5 → 收货明细里的物料
        try:
            pe, pid = lines.rsplit(':', 1)
            pid = int(pid)
            kids = BY_NAME[pe].children
        except (ValueError, KeyError):
            raise HTTPException(400, _tr('筛选值不对：{v}', v=lines))
        kids = [k for k in kids if k[0].endswith('_line')] or kids
        subs = []
        for ce, fk in kids:
            if ce not in BY_NAME or ce not in TABLES or (user is not None and not perms.can(user, perms.entity_perm(ce, 'read'))):
                continue
            ct = TABLES[ce]
            for cf in BY_NAME[ce].fields:
                if cf.t == 'ref' and cf.ref == entity and cf.name != fk and fk in ct.c:
                    subs.append(sa.select(ct.c[cf.name]).where(ct.c[fk] == pid))
        if subs:
            conds.append(t.c.id.in_(sa.union(*subs) if len(subs) > 1 else subs[0]))
    same = (params.get('same') or '').strip()
    if same:      # 和某条记录这一列相同的（联动下拉的 same:）：same=<列>:<记录 id>，如 inv_org:3 → 和 3 号仓库同一库存组织的仓库；那条记录这一列为空时不筛
        try:
            col, rid = same.rsplit(':', 1)
            rid = int(rid)
            if col not in t.c or col in secret:
                raise KeyError(col)
        except (ValueError, KeyError):
            raise HTTPException(400, _tr('筛选值不对：{v}', v=same))
        sub = sa.select(t.c[col]).where(t.c.id == rid).scalar_subquery()
        conds.append(sa.or_(sub.is_(None), t.c[col] == sub))
    for k, v in params.items():
        if k.startswith('f_') and v not in ('', None):
            name = k[2:]
            op = 'eq'
            if name.endswith('__from'):
                name, op = name[:-6], 'ge'
            elif name.endswith('__to'):
                name, op = name[:-4], 'lt'
            if name.startswith('x_') and EXT_FILTER is not None:      # 自定义字段
                try:
                    xc = EXT_FILTER(entity, t, name, op, v)
                except (TypeError, ValueError):
                    raise HTTPException(400, _tr('筛选值不对：{v}', v=v))
                if xc is not None:
                    conds.append(xc)
                continue
            if name not in t.c or name in secret:
                continue
            f = next((x for x in e.fields if x.name == name), None)
            val = db.coerce(entity, {name: v})[name] if f else _plain_value(t.c[name], v)
            conds.append(t.c[name] == val if op == 'eq' else t.c[name] >= val if op == 'ge' else t.c[name] < val)
    for c in conds:
        q = q.where(c)
    sort = params.get('sort') or e.order
    desc = sort.startswith('-')
    col = t.c.get(sort.lstrip('-'), t.c.id) if sort.lstrip('-') not in secret else t.c.id
    if sort.lstrip('-').startswith('x_') and EXT_SORT is not None:
        col = EXT_SORT(entity, t, sort.lstrip('-'))
        col = t.c.id if col is None else col
    if sort.lstrip('-').startswith('x_'):          # 自定义字段：空值排最后（PostgreSQL 降序默认空值在前）
        q = q.order_by(col.desc().nulls_last() if desc else col.asc().nulls_last(), t.c.id.desc() if desc else t.c.id.asc())
    else:      # 降序时空值排最后（和 SQLite 一致；PostgreSQL 降序默认空值在前，按得分排名时“数据不足”的会排到第一）
        q = q.order_by(col.desc().nulls_last() if desc else col.asc(), t.c.id.desc() if desc else t.c.id.asc())
    return q, conds, t


@router.get('/api/e/{entity}')
def list_(entity: str, request: Request, page: int = 1, size: int = 20, user=Depends(principal)):
    if entity.endswith('.csv') and entity[:-4] in BY_NAME:      # /api/e/<实体>.csv 会先匹配到这里（路由顺序）：转给导出
        return export(entity[:-4], request, user)
    _ent(entity)
    _need(user, entity, 'read')
    params = dict(request.query_params)
    q, conds, t = build_query(entity, params, user)
    with db.engine.connect() as c:
        cnt = sa.select(sa.func.count()).select_from(t)
        for x in conds:
            cnt = cnt.where(x)
        total = c.execute(cnt).scalar()
        size = max(1, min(size, 2000))
        items = [dict(r) for r in c.execute(q.limit(size).offset((page - 1) * size)).mappings()]
        attach_labels(c, entity, items)
    return {'total': total, 'items': out(items)}


@router.get('/api/e/{entity}.csv', response_class=PlainTextResponse)
def export(entity: str, request: Request, user=Depends(principal)):
    e, _ = _ent(entity)
    _need(user, entity, 'read')
    q, _, _ = build_query(entity, dict(request.query_params), user)
    with db.engine.connect() as c:
        items = attach_labels(c, entity, [dict(r) for r in c.execute(q.limit(50000)).mappings()])
    buf = io.StringIO()
    w = csv.writer(buf)
    hide = HIDDEN(entity, user) if HIDDEN else set()      # 表单配置里对这个角色隐藏的字段：列表、详情里看不到，导出也不出
    fields = [f for f in e.fields if f.name not in hide]
    xcols = [x for x in (EXT_COLS(entity) if EXT_COLS else []) if x[0] not in hide]          # 自定义字段
    w.writerow([_tr(f.label) for f in fields] + [_tr(x[1]) for x in xcols])     # column headers in the UI language
    for r in items:
        w.writerow([r.get(f.name + '__label', db.jsonable(r.get(f.name))) if f.t == 'ref' else _tr((f.enum or {}).get(r.get(f.name), db.jsonable(r.get(f.name)))) if f.enum and r.get(f.name) in f.enum else db.jsonable(r.get(f.name))
                    for f in fields] + [db.jsonable(x[2](r)) for x in xcols])
    return PlainTextResponse('﻿' + buf.getvalue(), media_type='text/csv; charset=utf-8',
                             headers={'Content-Disposition': f'attachment; filename={entity}.csv'})


@router.get('/api/e/{entity}/{rid}')
def get_(entity: str, rid: int, user=Depends(principal)):
    _ent(entity)
    _need(user, entity, 'read')
    with db.engine.connect() as c:
        r = db.get(c, entity, rid)
        if not r:
            raise HTTPException(404, _tr('记录不存在'))
        _scoped(user, entity, r)
        attach_labels(c, entity, [r])
        kids = {}
        for ch in BY_NAME[entity].children:
            child, fk = ch[0], ch[1]
            val = r.get(ch[2]) if len(ch) > 2 else rid
            ct = TABLES[child]
            items = [dict(x) for x in c.execute(sa.select(ct).where(ct.c[fk] == val).order_by(*(
                [ct.c.seq] if 'seq' in ct.c else [ct.c.id] if BY_NAME[child].order == 'id' else [ct.c.id.desc()])).limit(500)).mappings()]
            kids[child] = out(attach_labels(c, child, items))
    return {'item': out([r])[0], 'children': kids}


def _row_label(r: dict) -> str:
    """修改记录里一行的名字：有编码 / 名称用编码名称，明细行（只有顺序 / 行号）用"第 N 行"。"""
    lb = label_of(r)
    if lb.startswith('#') and r.get('seq') is not None:
        return _tr('第 {n} 行', n=r['seq'])
    return lb


def _mask_rows(c, entity: str, rows: list, user):
    """不经 attach_labels 出去的行（修改记录里的旧值、新值）按同样的规矩遮：角色隐藏的字段去掉，脱敏规则、开放应用的字段策略、演示环境、密钥照旧。原地改。"""
    hide = HIDDEN(entity, user) if HIDDEN else ()
    for r in rows:
        for k in hide:
            r.pop(k, None)
    for h in LABEL_HOOKS:
        if getattr(h, 'masks', False):
            h(c, entity, rows)
    return secretfields.mask_rows(entity, rows, user)


def _mask_diffs(c, items, user):
    """修改记录的 diff 逐个字段过 _mask_rows：看这条记录时遮住或看不到的字段，在它的修改记录里也一样。"""
    by: dict = {}
    for x in items:
        if isinstance(x['diff'], dict):
            d = {k: v for k, v in x['diff'].items() if isinstance(v, (list, tuple)) and len(v) == 2}
            by.setdefault(x['entity'], []).append((x, [{**{k: v[i] for k, v in d.items()}, 'id': x['entity_id']} for i in (0, 1)]))
    for entity, xs in by.items():
        _mask_rows(c, entity, [r for _x, two in xs for r in two], user)
        for x, (a, b) in xs:
            x['diff'] = {k: [a[k], b[k]] for k in x['diff'] if k != 'id' and k in a and k in b}


@router.get('/api/e/{entity}/{rid}/history')
def history_(entity: str, rid: int, size: int = 300, user=Depends(principal)):
    """修改记录：这条记录和它的明细行（含已删掉的行）的新建、修改、删除和动作（下达、派工…），从操作日志里取，最新的在前。
    能看这条记录的人就能看它的修改记录；这个人看记录时遮住 / 看不到的字段，这里也一样；密码、密钥类的改动只显示改过。
    最多给 size 条，more = 还有更早的没列出来。"""
    _ent(entity)
    _need(user, entity, 'read')
    t = audit.audit_t
    size = max(1, min(int(size or 300), 1000))
    with db.engine.connect() as c:
        r = db.get(c, entity, rid)
        if not r:
            raise HTTPException(404, _tr('记录不存在'))
        _scoped(user, entity, r)
        conds, names = [sa.and_(t.c.entity == entity, t.c.entity_id == rid)], {(entity, rid): label_of(_mask_rows(c, entity, [dict(r)], user)[0])}
        for ch in BY_NAME[entity].children:
            child, fk = ch[0], ch[1]
            if len(ch) > 2 or child not in TABLES:
                continue
            ct = TABLES[child]
            rows = [dict(x) for x in c.execute(sa.select(ct).where(ct.c[fk] == rid).limit(2000)).mappings()]
            ids = {x['id'] for x in rows}
            names.update({(child, x['id']): _row_label(x) for x in _mask_rows(c, child, rows, user)})
            # 已删掉的行：删除那条记下了删前的值（含所属单据），按 "所属单据": [id, 找——不能只翻最近的若干条删除，明细删得多的厂会漏
            for eid, diff in c.execute(sa.select(t.c.entity_id, t.c.diff).where(t.c.entity == child, t.c.action == 'delete', sa.cast(t.c.diff, sa.Text).like(f'%"{fk}": [{rid},%'))
                                       .order_by(t.c.id.desc()).limit(2000)).all():
                before = {k: v[0] for k, v in diff.items() if isinstance(v, (list, tuple)) and v} if isinstance(diff, dict) else {}
                if eid and before.get(fk) == rid:
                    ids.add(eid)
                    names.setdefault((child, eid), _row_label(_mask_rows(c, child, [{**before, 'id': eid}], user)[0]))
            if ids:
                conds.append(sa.and_(t.c.entity == child, t.c.entity_id.in_(sorted(ids))))
        items = [dict(x) for x in c.execute(sa.select(t).where(sa.or_(*conds)).order_by(t.c.id.desc()).limit(size + 1)).mappings()]
        more, out_items = len(items) > size, []
        for x in items[:size]:
            diff = audit._scrub_diff(c, x['entity'], x['entity_id'], x['diff']) if isinstance(x['diff'], dict) else x['diff']
            out_items.append({'id': x['id'], 'time': db.jsonable(x['time']), 'user': x['user'], 'action': x['action'] or x['kind'], 'source': x['source'],
                              'entity': x['entity'], 'entity_id': x['entity_id'], 'name': names.get((x['entity'], x['entity_id'])) or f"#{x['entity_id']}",
                              'diff': diff, 'detail': {k: v for k, v in audit.scrub(x['detail']).items() if k != 'body'} if isinstance(x['detail'], dict) else None})          # 动作的原始参数不给：里面的字段没有脱敏
        _mask_diffs(c, out_items, user)
        _diff_refs(c, out_items)
    return {'items': out_items, 'more': more, 'sources': context.SOURCES}


def _diff_refs(c, items):
    """改动里的引用字段（派给谁、哪道工序…）带上名字：refs = {字段: [旧的名字, 新的名字]}。"""
    want = {}
    for x in items:
        e = BY_NAME.get(x['entity'])
        if not e or not isinstance(x['diff'], dict):
            continue
        for f in e.fields:
            v = x['diff'].get(f.name)
            if f.t == 'ref' and f.ref in TABLES and isinstance(v, (list, tuple)):
                for y in v:
                    if isinstance(y, int):
                        want.setdefault(f.ref, set()).add(y)
    names = {}
    for ref, ids in want.items():
        t = TABLES[ref]
        for r in c.execute(sa.select(t).where(t.c.id.in_(sorted(ids)))).mappings():
            names[(ref, r['id'])] = label_of(dict(r))
    for x in items:
        e = BY_NAME.get(x['entity'])
        if not e or not isinstance(x['diff'], dict):
            continue
        refs = {f.name: [names.get((f.ref, y)) for y in x['diff'][f.name]] for f in e.fields
                if f.t == 'ref' and isinstance(x['diff'].get(f.name), (list, tuple))}
        x['refs'] = {k: v for k, v in refs.items() if any(v)}


def _drop_masked(entity, body, cur=None) -> dict:
    """读出来是 ****** 的字段原样带回来 = 不改（secretfields.keep）。"""
    try:
        return secretfields.drop_masked(entity, body, cur)
    except ValueError as ex:
        raise HTTPException(400, str(ex))


@router.post('/api/e/{entity}')
def create(entity: str, body: dict = Body(...), user=Depends(principal), request: Request = None, response: Response = None):
    e, _ = _ent(entity)
    if e.internal:
        raise HTTPException(400, _tr('{label}由系统自动记录，不能手工新增', label=e.label))
    _need(user, entity, 'create')
    body = _drop_masked(entity, body)
    _scoped(user, entity, body, write=True)
    if entity in CREATORS:
        return CREATORS[entity](body, user)
    g = guard(entity, 'create', body, user)
    if g is not None:
        return g
    key = idem.key_of(request) if entity in idem.CREATES else None          # 新建即过账的（手工出入库记录…）：同一个幂等键只记一次
    with db.engine.begin() as c:
        ik = idem.claim(c, key, user, 'POST', f'/api/e/{entity}', body)
        if ik and ik.replay is not None:
            idem.replayed(response)
            return ik.replay
        for f in e.fields:
            if f.req and body.get(f.name) in (None, '') and not f.auto:
                raise HTTPException(400, _tr('请填写{label}', label=f.label))
        try:
            rid = db.insert_safe(c, entity, {k: v for k, v in body.items() if k not in ('id', 'created_at', 'updated_at')})
        except sa.exc.IntegrityError as ex:
            raise HTTPException(400, integrity_msg(entity, ex))
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        h = HOOKS.get((entity, 'after_save'))
        if h:
            h(c, rid, user)
        for h in SAVE_HOOKS:
            h(c, entity, rid, user, 'create')
        res = {'ok': True, 'id': rid}
        src_id = request.query_params.get('copy_from') if request is not None else None
        if src_id:          # 复制：表单里是主表的值，明细（子表）在这里从原记录一起复制，同一事务
            try:
                src = db.get(c, entity, int(src_id))
            except ValueError:
                src = None
            if not src:
                raise HTTPException(404, _tr('记录不存在'))
            _need(user, entity, 'read')
            _scoped(user, entity, src)
            res['copied'] = copy_children(c, entity, src, db.get(c, entity, rid), user)
        return ik.save(c, res) if ik else res


# 复制记录时一起复制的明细（子表）：外键必填、自己没有唯一编码的子表，就是这条记录的明细行（检验项目、工艺步骤、订单明细…）。
# 有自己编码的子表（报工记录、维修工单、库位…）是关联的业务记录，不复制；下面这些形同明细，实为生成的数据或履历，也不复制。
COPY_SKIP = {'wo_op',              # 工单工序：下达时按工艺路线生成
             'mold_move', 'ctrl_doc_rev', 'poka_check', 'contingency_drill', 'special_insp', 'os_chase_log', 'pu_bank_check',   # 履历
             'bp_lb_pool_no',      # 号码池里的号码不能重号
             'ps_binding',         # 工位只绑一个过程
             'ecn_wo'}             # 变更涉及的在制工单：那一次的履历
# 明细照抄，但这些字段留默认值：订单明细生成过的工单属于原订单；任务、检查项的结果从头做起
COPY_FRESH = {'so_line': {'work_order'}, 'ecn_task': {'status'}, 'handover_item': {'status'},
              'lesson_deploy': {'status'}, 'mgmt_review_action': {'status'}, 'plm_mold_issue': {'status'}, 'pu_onboard_item': {'result'},
              'bp_wo_prep_line': {'result'}}


def copy_kids(entity) -> list:
    """复制 entity 的记录时一起复制的子表：[(子实体, 外键字段, 父表上对应的字段)]。"""
    kids = []
    for ch in BY_NAME[entity].children:
        ce = BY_NAME.get(ch[0])
        if ce is None or ce.internal or ce.name in COPY_SKIP:
            continue
        fk = next((f for f in ce.fields if f.name == ch[1]), None)
        if fk is None or not fk.req or any(f.unique for f in ce.fields):
            continue
        kids.append((ch[0], ch[1], ch[2] if len(ch) > 2 else 'id'))
    return kids


def copy_children(c, entity, src: dict, dst: dict, user, depth=0, moved=None) -> int:
    """把 src 的明细复制到 dst 下（调用方的事务里，出错整体回滚）。每条明细按新建处理：权限、数据范围、守卫、保存钩子照常；
    只读字段不复制（和界面上新建一样，由保存钩子重算），自定义字段照抄。明细自己的明细（订单明细的交货计划）也复制。
    moved：已复制的 (实体, 原 id) -> 新 id；明细里别的引用字段指向它们的（交货计划上的销售订单）改指新的。返回复制的条数。"""
    from .impl import cf          # 自定义字段（ext 列，不在表定义里）
    moved = {(entity, src['id']): dst['id']} if moved is None else moved
    n = 0
    for child, fk, key in copy_kids(entity):
        ce, ct = BY_NAME[child], TABLES[child]
        rows = [dict(x) for x in c.execute(sa.select(ct).where(ct.c[fk] == src[key]).order_by(ct.c.id)).mappings()]
        if not rows:
            continue
        _need(user, child, 'create')
        xs = cf.read_many(c, child, [r['id'] for r in rows])
        skip = {'id', 'created_at', 'updated_at', 'ext', fk} | {f.name for f in ce.fields if f.ro or f.auto} | COPY_FRESH.get(child, set())
        made = []
        for r in rows:
            body = {k: v for k, v in out([r])[0].items() if k not in skip}
            body[fk] = dst[key]
            for f in ce.fields:
                if f.t == 'ref' and f.name in body and (f.ref, r.get(f.name)) in moved:
                    body[f.name] = moved[(f.ref, r[f.name])]
            _scoped(user, child, body, write=True)
            if guard(child, 'create', body, user) is not None:
                raise HTTPException(400, _tr('新建{label}要走审批，复制时不能一起复制', label=ce.label))
            try:
                nid = db.insert_safe(c, child, body)
            except sa.exc.IntegrityError:
                raise HTTPException(400, _tr('{label}里有不能重复的值，没法一起复制', label=ce.label))
            except ValueError as ex:
                raise HTTPException(400, str(ex))
            if xs.get(r['id']) and db.EXT_WRITE is not None:
                db.EXT_WRITE(c, child, nid, xs[r['id']])
            moved[(child, r['id'])] = nid
            made.append((r, nid))
        # 保存钩子等这张表的明细都建好再跑：明细之间互相引用的，逐条校验会过不去
        for r, nid in made:
            h = HOOKS.get((child, 'after_save'))
            if h:
                h(c, nid, user)
            for h in SAVE_HOOKS:
                h(c, child, nid, user, 'create')
            n += 1
        if depth < 2:
            for r, nid in made:
                n += copy_children(c, child, r, db.get(c, child, nid), user, depth + 1, moved)
    return n


@router.put('/api/e/{entity}/{rid}')
def update_(entity: str, rid: int, body: dict = Body(...), user=Depends(principal)):
    e, _ = _ent(entity)
    _need(user, entity, 'update')
    ro = {f.name for f in e.fields if f.ro}
    data = {k: v for k, v in body.items() if k not in ro and k not in ('id', 'created_at', 'updated_at') and not k.endswith('__label')}
    for f in e.fields:          # 清空字段要传 null；必填字段不能清空（没传的字段不动）
        if f.req and not f.auto and f.name in data and data[f.name] in (None, ''):
            raise HTTPException(400, _tr('请填写{label}', label=f.label))
    with db.engine.begin() as c:
        cur = db.get(c, entity, rid)
        if not cur:
            raise HTTPException(404, _tr('记录不存在'))
        _scoped(user, entity, cur, write=True)
        data = _drop_masked(entity, data, cur)
        _scoped(user, entity, {**cur, **data}, write=True)
        g = guard(entity, 'update', data, user, cur)
        if g is not None:
            return g
        for h in BEFORE_UPDATE:
            h(c, entity, cur, data, user)
        try:
            db.update(c, entity, rid, data)
        except sa.exc.IntegrityError as ex:
            raise HTTPException(400, integrity_msg(entity, ex))
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        h = HOOKS.get((entity, 'after_save'))
        if h:
            h(c, rid, user)
        for h in SAVE_HOOKS:
            h(c, entity, rid, user, 'update')
    return {'ok': True}


@router.delete('/api/e/{entity}/{rid}')
def delete_(entity: str, rid: int, user=Depends(principal)):
    e, t = _ent(entity)
    _need(user, entity, 'delete')
    with db.engine.begin() as c:
        cur = db.get(c, entity, rid)
        if not cur:
            raise HTTPException(404, _tr('记录不存在'))
        _scoped(user, entity, cur, write=True)
        g = guard(entity, 'delete', {}, user, cur)
        if g is not None:
            return g
        # 被引用的不让删
        for other in BY_NAME.values():
            for f in other.fields:
                if f.t == 'ref' and f.ref == entity:
                    ot = TABLES[other.name]
                    n = c.execute(sa.select(sa.func.count()).select_from(ot).where(ot.c[f.name] == rid)).scalar()
                    if n:
                        raise HTTPException(400, _tr('还有 {n} 条{label}引用它，不能删除', n=n, label=other.label))
        for h in DELETE_HOOKS:
            h(c, entity, cur)
        db.delete(c, entity, rid)
        for h in AFTER_DELETE:
            h(c, entity, cur)
    return {'ok': True}


@router.post('/api/e/{entity}/{rid}/do/{act}')
def do_action(entity: str, rid: int, act: str, body: dict = Body(default={}), user=Depends(principal), request: Request = None, response: Response = None):
    fn = ACTIONS.get((entity, act))
    if not fn:
        raise HTTPException(404, _tr('没有这个操作'))
    if not ((entity, act) in ACT_PERM and perms.can(user, perms.entity_perm(entity, ACT_PERM[(entity, act)]))):
        _need(user, entity, act)
    key = idem.key_of(request) if (entity, act) in idem.ACTIONS else None      # 带数量的仓储写操作：同一个幂等键只执行一次（smartmom/idem.py）
    with db.engine.begin() as c:
        ik = idem.claim(c, key, user, 'POST', f'/api/e/{entity}/{rid}/do/{act}', body or {})
        if ik and ik.replay is not None:
            idem.replayed(response)
            return ik.replay
        r = db.get(c, entity, rid)
        if not r:
            raise HTTPException(404, _tr('记录不存在'))
        _scoped(user, entity, r, write=True)
        g = guard(entity, act, body or {}, user, r)
        if g is not None:
            return ik.save(c, g) if ik else g
        res = run_action(c, entity, r, act, body or {}, user, fn)
        out_ = {'ok': True, **(res or {})}
        return ik.save(c, out_) if ik else out_


def run_action(c, entity, row, act, body, user, fn=None):
    """执行实体动作并审计（一条 action 记录：动作名、参数、这条记录的改动；动作里对同一条记录的 db.update 不再重复记）。
    别的服务要代用户执行实体动作时也调它。"""
    fn = fn or ACTIONS[(entity, act)]
    with context.audit_skip(entity, row['id']):
        res = fn(c, row, body, user)
    after = db.get(c, entity, row['id'])
    d = audit.diff_of(row, after) if after else {}
    if audit.auto_enabled() or user is not None:
        told = (body or {}).get('password') or any((res or {}).get(k) for k in ('secret', 'token', 'password'))
        keep = ('id', 'code') if told else ('msg', 'id', 'code')          # 提示里可能带着新密码、分享链接的不记
        audit.audit(c, act, entity, row['id'], diff=d, detail={'action': BY_NAME[entity].actions.get(act, act), 'body': body or None,
                                                              'result': {k: v for k, v in (res or {}).items() if k in keep} or None},
                    user=user)
    for h in ACTION_HOOKS:
        h(c, entity, after or row, act, body, user, res)
    return res
