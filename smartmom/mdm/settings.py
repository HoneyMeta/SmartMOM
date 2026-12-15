"""主数据应用设置（mdm_setting）：建档规则、发布策略、分发策略、冻结与归档策略、查重规则、客商统一、编码规则引用、同步与告警、工艺与日历、
组织管控、ERP 对接、治理策略。每个配置项 = 配置键 + 生效范围（全局 / 指定实体）+ 当前值（空 = 默认值）。

    settings.get(c, 'publish.mode', 'material')   → 'auto' / 'manual'：指定了这个实体的配置项优先，其次全局的，最后内置默认值。
内置项第一次启动时写进库（builtin=True，可以改当前值，不能删）；改了建档 / 变更审批开关会同步维护审批流程（impl/flows 的 approval_flow）。
"""
from ..i18n import _tr
import json
import time

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..schema import BY_NAME, TABLES
from .common import deleted, saved

# (配置编码, 配置名称, 配置域, 配置键, 类型, 默认值, 可选值, 适用单据, 责任角色, 说明)
BUILTIN = [
    ('CR-001', '建档需审批', 'create', 'create.approval', 'switch', 'false', None, '', 'manager', '开启后：新建的档案先是草稿，"提交审核"走审批流程（审批中心处理）'),
    ('CR-002', '物料 / 客户 / 供应商建档审批', 'create', 'create.approval', 'switch', 'false', None, 'material,customer,supplier', 'manager',
     '这三类档案单独的建档审批开关（覆盖全局）'),
    ('CR-003', '已发布档案变更需审批', 'create', 'create.change_approval', 'switch', 'false', None, '', 'manager', '开启后：修改已发布的档案要先审批，批完才写入'),
    ('CR-004', '审批人角色', 'create', 'create.approver', 'text', 'manager', None, '', 'admin', '自动建的默认审批流程用哪个角色审批'),
    ('PB-001', '审批通过后的发布方式', 'publish', 'publish.mode', 'enum', 'auto', {'auto': '自动发布', 'manual': '人工确认发布'}, '', 'manager',
     '自动：审批通过即发布；人工：停在审核中，由责任角色点"发布"'),
    ('PB-002', '待发布提醒角色', 'publish', 'publish.role', 'text', 'manager', None, '', 'manager', '人工发布时提醒谁'),
    ('DS-001', '分发失败重试次数', 'distribute', 'dist.retries', 'number', '3', None, '', 'admin', '超过次数记为放弃并进例外处理'),
    ('DS-002', '重试间隔（分钟，按次数翻倍）', 'distribute', 'dist.retry_min', 'number', '5', None, '', 'admin', '第 n 次失败后等 间隔 × 2^(n-1) 分钟再试'),
    ('DS-003', '回执等待（分钟）', 'distribute', 'dist.receipt_min', 'number', '30', None, '', 'admin', '发送成功后多久没收到回执算超时并告警'),
    ('DS-004', '超时告警角色', 'distribute', 'dist.alert_role', 'text', 'admin', None, '', 'admin', ''),
    ('FZ-001', '冻结档能否被新单据引用', 'freeze', 'freeze.reference', 'enum', 'block', {'block': '禁止引用', 'allow': '允许引用'}, '', 'manager',
     '禁止：新建 / 修改单据时选了已冻结的档案会被拦下；已有单据不受影响'),
    ('FZ-002', '冻结后自动归档天数', 'freeze', 'freeze.archive_days', 'number', '365', None, '', 'manager', '0 = 不自动归档'),
    ('FZ-003', '归档数据保留年数', 'freeze', 'archive.keep_years', 'number', '10', None, '', 'manager', '归档档案的保留期（系统管理 › 数据留存按它清理）'),
    ('DP-001', '实时查重处置', 'dedup', 'dedup.realtime', 'enum', 'warn', {'off': '不查', 'warn': '提示并记候选', 'block': '阻止保存', 'task': '建治理任务'}, '', 'manager',
     '新建档案时和已有档案比对'),
    ('DP-002', '判重阈值', 'dedup', 'dedup.threshold', 'number', '0.85', None, '', 'manager', '相似度 ≥ 阈值算疑似重复'),
    ('DP-003', '人工判定下限', 'dedup', 'dedup.gray', 'number', '0.7', None, '', 'manager', '介于下限和阈值之间的进例外处理由人判定'),
    ('DP-004', '客户 / 供应商匹配字段', 'dedup', 'dedup.fields', 'json', '{"name": 0.6, "tax_no": 0.4}', None, 'customer,supplier', 'manager', '字段 → 权重'),
    ('DP-005', '物料匹配字段', 'dedup', 'dedup.fields', 'json', '{"name": 0.6, "spec": 0.4}', None, 'material', 'manager', '字段 → 权重'),
    ('DP-006', '人员匹配字段', 'dedup', 'dedup.fields', 'json', '{"name": 0.7, "phone": 0.3}', None, 'employee', 'manager', '字段 → 权重'),
    ('PT-001', '客商统一识别', 'partner', 'partner.unify', 'enum', 'hint', {'off': '不识别', 'hint': '提示（建治理任务）', 'link': '自动关联对应客商'}, '', 'manager',
     '同一家公司既是客户又是供应商时（税号相同或名称相同）'),
    ('PT-002', '客商匹配依据', 'partner', 'partner.match', 'enum', 'tax_or_name', {'tax': '只按税号', 'tax_or_name': '税号或名称'}, '', 'manager', ''),
    ('CD-001', '各域编码规则', 'coderef', 'coderef.rule', 'text', '', None, '', 'admin', '编码规则统一在 系统 › 编码规则 按单据维护；引用关系见 系统 › 引用关系'),
    ('SY-001', '每日对账（用户 ↔ 人员 ↔ 组织）', 'sync', 'sync.daily', 'switch', 'true', None, '', 'admin', '每天对一次并记同步日志'),
    ('SY-002', '差异告警角色', 'sync', 'sync.alert_role', 'text', 'admin', None, '', 'admin', '对账有差异时通知'),
    ('SY-003', '离职人员自动停用账号', 'sync', 'sync.disable_left', 'switch', 'false', None, '', 'admin', '人员填了离职日期且已过，关联的登录账号自动停用'),
    ('CL-001', '默认工厂日历', 'calendar', 'cal.default', 'text', '', None, '', 'planner', '工厂没指定日历时用哪一个（日历编码）；空 = 标记为默认的日历'),
    ('CL-002', '日工时取数口径', 'calendar', 'cal.hours_basis', 'enum', 'shift', {'shift': '按班次时段扣休息', 'fixed': '按固定日工时'}, '', 'planner', ''),
    ('CL-003', '固定日工时', 'calendar', 'cal.fixed_hours', 'number', '8', None, '', 'planner', '取数口径 = 按固定日工时时用'),
    ('CL-004', '标准工时取数口径', 'calendar', 'cal.std_time_basis', 'enum', 'std_time', {'std_time': '标准工时库优先', 'route': '工艺路线节拍'}, '', 'planner',
     '工作中心负荷 / 产能计算用'),
    ('CL-005', '跨零点班次归属', 'calendar', 'cal.midnight', 'enum', 'start', {'start': '归开班日', 'end': '归下班日'}, '', 'planner', '班制没指定时用'),
    ('OG-001', '客户 / 供应商按使用组织隔离', 'org', 'org.isolate', 'switch', 'false', None, 'customer,supplier', 'admin',
     '开启后：填了"使用组织"的客户 / 供应商只对数据范围包含该组织所属工厂的人可见；没填的共享'),
    ('ER-001', 'ERP 同步冲突处理', 'erp', 'erp.conflict', 'enum', 'manual', {'erp': 'ERP 为准', 'mdm': '主数据为准', 'manual': '进例外处理'}, '', 'admin',
     '本地改过、ERP 也改了时'),
    ('ER-002', 'ERP 同步方向', 'erp', 'erp.direction', 'enum', 'in', {'in': 'ERP → 主数据', 'out': '主数据 → ERP', 'both': '双向'}, '', 'admin', ''),
    ('GV-001', '合并必须审批', 'govern', 'govern.merge_approval', 'switch', 'true', None, '', 'manager', '开启后执行合并先走审批流程'),
    ('GV-002', '被并档处理方式', 'govern', 'govern.merge_mode', 'enum', 'freeze', {'freeze': '冻结并标记并入', 'delete': '删除'}, '', 'manager', ''),
    ('GV-003', '治理任务 SLA（小时）', 'govern', 'govern.task_sla_h', 'number', '48', None, '', 'manager', ''),
    ('GV-004', '完整性达标线 %', 'govern', 'govern.complete_target', 'number', '95', None, '', 'manager', '低于达标线的检查批次 = 待返工'),
]
DEFAULTS = {}
for _r in BUILTIN:
    DEFAULTS.setdefault(_r[3], _r[5])
_cache = {'at': 0.0, 'rows': []}


def invalidate():
    _cache['at'] = 0.0


def _rows(c):
    if time.time() - _cache['at'] > 3:
        t = TABLES['mdm_setting']
        try:
            _cache['rows'] = [dict(r) for r in c.execute(sa.select(t).where(t.c.status == 'active').order_by(t.c.id)).mappings()]
        except Exception:      # noqa: BLE001
            _cache['rows'] = []
        _cache['at'] = time.time()
    return _cache['rows']


def _ents(r):
    return [x.strip() for x in str(r.get('entities') or '').replace(chr(0xff0c), ',').split(',') if x.strip()]


def get(c, key, entity=None, default=None):
    """配置值（字符串）：指定实体的 > 全局的 > 内置默认值。"""
    rows = [r for r in _rows(c) if r['key'] == key]
    hit = None
    if entity:          # 列了这个实体的配置项里，列得越少越具体（只列它一个的优先），同样具体取后建的
        cand = [r for r in rows if entity in _ents(r)]
        hit = min(cand, key=lambda r: (len(_ents(r)), -r['id'])) if cand else None
    if hit is None:
        hit = next((r for r in rows if not _ents(r)), None)
    if hit is None:
        return DEFAULTS.get(key, default)
    v = hit.get('value')
    return v if v not in (None, '') else (hit.get('default_value') if hit.get('default_value') not in (None, '') else DEFAULTS.get(key, default))


def flag(c, key, entity=None) -> bool:
    return str(get(c, key, entity) or '').strip().lower() in ('1', 'true', 'yes', 'on', chr(0x662f), chr(0x5f00))


def number(c, key, entity=None, default=0.0) -> float:
    try:
        return float(get(c, key, entity))
    except (TypeError, ValueError):
        return default


def jsonv(c, key, entity=None, default=None):
    v = get(c, key, entity)
    if isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v) if v else default
    except ValueError:
        return default


def need_approval(c, entity) -> bool:
    return flag(c, 'create.approval', entity)


def ensure_presets(c) -> int:
    t = TABLES['mdm_setting']
    have = {r[0] for r in c.execute(sa.select(t.c.code)).all()}
    n = 0
    for code, name, dom, key, ct, dv, opts, ents, role, rem in BUILTIN:
        if code in have:
            continue
        db.insert(c, 'mdm_setting', {'code': code, 'name': name, 'domain': dom, 'key': key, 'ctype': ct, 'default_value': dv, 'value': '', 'options': opts,
                                     'scope': 'entity' if ents else 'global', 'entities': ents, 'builtin': True, 'editable': True, 'role': role, 'status': 'active',
                                     'remark': rem}, raw=True)
        n += 1
    invalidate()
    return n


def set_value(c, key, value, entity=None):
    """测试 / 演示用：改一个配置项的当前值（指定实体时改 / 建那一条）。"""
    t = TABLES['mdm_setting']
    rows = [dict(r) for r in c.execute(sa.select(t).where(t.c.key == key)).mappings()]
    hit = next((r for r in rows if (_ents(r) == [entity] if entity else not _ents(r))), None)
    if hit is None:
        base = rows[0] if rows else {'name': key, 'domain': key.split('.')[0], 'ctype': 'text'}
        from ..schema_mdm import SETTING_DOMAIN
        dom = base.get('domain') if base.get('domain') in SETTING_DOMAIN else 'create'
        db.insert(c, 'mdm_setting', {'code': f"{key}:{entity or '*'}"[:60], 'name': base['name'], 'domain': dom, 'key': key, 'ctype': base.get('ctype') or 'text',
                                     'value': str(value), 'scope': 'entity' if entity else 'global', 'entities': entity or '', 'status': 'active', 'editable': True},
                  raw=True)
    else:
        db.update(c, 'mdm_setting', hit['id'], {'value': str(value), 'status': 'active'}, raw=True)
    invalidate()
    after_change(c, key)


# ───────────────────────── 审批流程联动 ─────────────────────────
def _flow_t():
    from ..schema_impl import T
    return T['approval_flow']


def ensure_flow(entity, action='md_approve', condition=None, enabled=True):
    """给 (实体, 动作) 建 / 启用默认审批流程（一步：设置里的审批人角色）。"""
    from ..impl import flows
    ft = _flow_t()
    code = f'MDM-{entity}-{action}'[:60]
    with db.engine.begin() as c:
        role = get(c, 'create.approver', entity) or 'manager'
        cur = c.execute(sa.select(ft).where(ft.c.code == code)).mappings().first()
        steps = [{'name': _tr('主数据审核'), 'type': 'role', 'approver': role, 'condition': []}]
        if cur:
            c.execute(ft.update().where(ft.c.id == cur['id']).values(enabled=enabled, updated_at=db.clock.now()))
        elif enabled:
            lab = BY_NAME[entity].label
            name = (_tr('{e}建档审核', e=lab) if action == 'md_approve' else _tr('{e}变更审核', e=lab))
            c.execute(ft.insert().values(code=code, name=name, entity=entity, action=action, enabled=True, condition=condition or [], steps=steps,
                                         remark=_tr('主数据中心按建档规则自动维护'), created_by='mdm', created_at=db.clock.now(), updated_at=db.clock.now()))
    flows.invalidate()


def after_change(c, key):
    """改了设置之后：变更审批开关 → 维护 (实体, update) 的审批流程；组织管控 → 重新登记数据范围归属。"""
    if key == 'create.change_approval':
        _sync_change_flows(c)
    if key == 'org.isolate':
        apply_org_control(c)


def _sync_change_flows(c):
    from . import common
    ft = _flow_t()
    want = {e for e in common.lc_entities() if flag(c, 'create.change_approval', e)}
    have = {r.entity: r for r in c.execute(sa.select(ft.c.id, ft.c.entity, ft.c.enabled).where(ft.c.code.like('MDM-%-update'))).all()}
    from ..impl import flows
    role = get(c, 'create.approver') or 'manager'
    for ent in common.lc_entities():
        on = ent in want
        if ent in have:
            if bool(have[ent].enabled) != on:
                c.execute(ft.update().where(ft.c.id == have[ent].id).values(enabled=on, updated_at=db.clock.now()))
        elif on:
            c.execute(ft.insert().values(code=f'MDM-{ent}-update'[:60], name=_tr('{e}变更审核', e=BY_NAME[ent].label), entity=ent, action='update', enabled=True,
                                         condition=[{'field': 'md_status', 'op': '=', 'value': 'published'}],
                                         steps=[{'name': _tr('主数据变更审核'), 'type': 'role', 'approver': role, 'condition': []}],
                                         remark=_tr('主数据中心按建档规则自动维护'), created_by='mdm', created_at=db.clock.now(), updated_at=db.clock.now()))
    flows.invalidate()


def apply_org_control(c):
    """组织管控：隔离的实体按"使用组织"归属（组织 → 所属工厂），数据范围里没有那个工厂的人看不到；共享的取消归属。"""
    from .. import perms
    perms.bind_scope('org_unit', 'plant', 'plant')
    for ent in ('customer', 'supplier'):
        if flag(c, 'org.isolate', ent):
            perms.SCOPE_BIND[ent] = ('use_org', 'org_unit')
        elif perms.SCOPE_BIND.get(ent) == ('use_org', 'org_unit'):
            perms.SCOPE_BIND.pop(ent, None)


@saved('mdm_setting')
def _setting_saved(c, rid, user, op):
    r = db.get(c, 'mdm_setting', rid)
    if r.get('ctype') == 'json' and r.get('value'):
        try:
            json.loads(r['value'])
        except ValueError:
            raise HTTPException(400, _tr('当前值不是合法的 JSON'))
    opts = r.get('options') or {}
    if r.get('ctype') == 'enum' and r.get('value') and opts and r['value'] not in opts:
        raise HTTPException(400, _tr('当前值只能是：{v}', v=', '.join(f'{k} ({_tr(v)})' for k, v in opts.items())))
    ents = _ents(r)
    bad = [x for x in ents if x not in BY_NAME]
    if bad:
        raise HTTPException(400, _tr('没有这些单据：{v}', v=', '.join(bad)))
    invalidate()
    after_change(c, r['key'])


@deleted('mdm_setting')
def _setting_deleted(c, row):
    if row.get('builtin'):
        raise HTTPException(400, _tr('系统内置的配置项不能删除，可以停用或改当前值'))
    invalidate()
    after_change(c, row['key'])
