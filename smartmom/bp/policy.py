"""策略：组织策略（主数据应用设置里 配置域 = 组织管控 的配置项）+ 工艺段策略（bp_phase_param，按工艺段覆盖）。

    policy.get(c, 'prod.prep_gate')                 → 组织级取值（没改过 = 内置默认值）
    policy.get(c, 'prod.prep_gate', phase=3)        → 工艺段 3 改过就用它的，否则组织级
    policy.for_wo(c, 'prod.prep_gate', work_order)  → 按工单所属工艺段（工艺路线第一道工序的工艺段）取

策略项第一次启动时写进主数据应用设置（内置、可改值不可删）；工艺段策略页面的“带出全部策略”给某个工艺段生成一套可覆盖的行。
"""
from .. import db
from ..i18n import _tr
from ..schema import TABLES

# (配置编码, 名称, 键, 类型, 默认值, 可选值, 分类, 责任角色, 说明)；分类给工艺段策略用
CATALOG = [
    ('OG-101', '投产前检查产前准备确认', 'prod.prep_gate', 'enum', 'off', {'off': '不检查', 'warn': '提醒但允许投产', 'block': '未确认不能投产'}, 'prod', 'planner',
     '工单“投产”和工位开工预检时看工单产前准备确认单：必须项都完成（或已豁免）才算通过'),
    ('OG-102', '工单关单前入库数须达到合格完工数', 'prod.close_need_in', 'switch', 'false', None, 'prod', 'planner',
     '开启后：生产入库单确认入库的数量合计少于工单完工数时，工单不能关单'),
    ('OG-103', '生产入库前须有合格的成品检验', 'prod.in_need_fqc', 'switch', 'false', None, 'quality', 'qc',
     '开启后：生产入库单确认入库前，这张工单要有结论为合格的成品检验（FQC）单（先检后入）；关闭时按仓库设置入待检、入库后检验'),
    ('OG-104', '下达工单时自动建产前准备确认单', 'prod.prep_on_release', 'switch', 'true', None, 'prod', 'planner',
     '工单下达后按适用的产前准备项生成确认单，并带出工装 / 人员 / 标签 / 软件需求'),
    ('OG-105', 'LPN 只允许打印一次（补打要有补打权限）', 'label.lpn_print_once', 'switch', 'false', None, 'label', 'warehouse',
     '开启后：已打印过的 LPN 再打印需要“标签补打”权限，并记审计'),
]
KEYS = {r[2]: r for r in CATALOG}


def install():
    """把策略项登记进主数据应用设置的内置项（ensure_presets 首次启动时写库）。"""
    from ..mdm import settings as S
    have = {r[0] for r in S.BUILTIN}
    for code, name, key, ct, dv, opts, cls, role, rem in CATALOG:
        if code not in have:
            S.BUILTIN.append((code, name, 'org', key, ct, dv, opts, '', role, rem))
        S.DEFAULTS.setdefault(key, dv)


def get(c, key, phase=None, default=None):
    """策略值（字符串）：工艺段覆盖 > 组织级 > 内置默认。"""
    if phase:
        t = TABLES['bp_phase_param']
        r = c.execute(t.select().where((t.c.phase == phase) & (t.c.key == key) & (t.c.enabled.is_(True))).limit(1)).mappings().first()
        if r and r['value'] not in (None, ''):
            return str(r['value'])
    from ..mdm import settings as S
    v = S.get(c, key)
    if v in (None, ''):
        return KEYS[key][4] if key in KEYS else default
    return str(v)


def on(c, key, phase=None) -> bool:
    return str(get(c, key, phase)).lower() in ('1', 'true', 'yes', 'on', 'block', 'warn')


def phase_of_wo(c, wo):
    """工单所属工艺段：工艺路线第一道带工艺段的工序；都没有 = None。"""
    route = (wo or {}).get('route')
    if not route:
        return None
    st, pt = TABLES['route_step'], TABLES['process']
    q = (st.join(pt, pt.c.id == st.c.process)).select().with_only_columns(pt.c.bp_phase).where((st.c.route == route) & pt.c.bp_phase.isnot(None)).order_by(st.c.seq).limit(1)
    return c.execute(q).scalar()


def for_wo(c, key, wo):
    return get(c, key, phase_of_wo(c, wo))


def fill_phase(c, phase_id, user=None) -> int:
    """给一个工艺段带出全部策略行（已有的跳过），组织级取值一并显示。"""
    have = {r['key'] for r in db.rows(c, 'bp_phase_param', phase=phase_id)}
    n = 0
    for code, name, key, ct, dv, opts, cls, role, rem in CATALOG:
        if key in have:
            continue
        db.insert(c, 'bp_phase_param', {'phase': phase_id, 'key': key, 'name': _tr(name), 'cls': cls, 'ctype': ct, 'value': '', 'org_value': get(c, key),
                                        'options': {k: _tr(v) for k, v in (opts or {}).items()} or None, 'remark': _tr(rem), 'enabled': True}, raw=True)
        n += 1
    return n


def refresh_org_values(c):
    """工艺段策略行上显示的“组织策略取值”跟着组织级配置走（列表打开前 / 后台作业刷新）。"""
    for r in db.rows(c, 'bp_phase_param'):
        v = get(c, r['key'])
        if v != r.get('org_value'):
            db.update(c, 'bp_phase_param', r['id'], {'org_value': v}, raw=True)
