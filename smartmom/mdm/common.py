"""公用：保存 / 删除 / 动作钩子分发、后台周期任务、列表工具按钮（同步 / 生成 / 重试…）、计数器（挂接数量 / 实例数量）、层级、通知、档案生命周期。

档案生命周期（"公共"分组，字段见 schema_mdm.md_fields）：
  草稿 --提交审核--> 审核中 --(审批通过)--> [发布策略 自动 → 已发布；人工 → 审核中·已审核，点"发布"] --冻结--> 已冻结 --解冻--> 已发布
  - 要不要审批：建档规则 create.approval（按实体）或已经给 (实体, md_approve) 配了审批流程；要审批时自动建一条默认流程（审批人 = 设置里的责任角色），
    审批单进审批中心，批完由 md_approve 执行器继续；驳回回到草稿。
  - 发布：版本号 = 第一次发布为 1，之后每次改已发布档案 / 重新发布 +1；发布和改已发布档案会按分发订阅入队（mdm/dist.py）。
  - 新建档案的初始状态：要审批的域 = 草稿，否则 = 已发布（不改变没开审批的现有用法）。
"""
from ..i18n import _tr
import asyncio
import logging
import time
from datetime import date, datetime, timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..db import clock, parse_dt
from ..schema import BY_NAME, TABLES

log = logging.getLogger('mdm')
SAVE: dict = {}          # 实体 -> [fn(conn, id, user, op)]
DELETE: dict = {}        # 实体 -> [fn(conn, 已删除的行)]
ACTED: dict = {}         # (实体, 动作) -> [fn(conn, 行, 请求体, 用户, 结果)]
TICKS: list = []         # [(间隔秒, fn(), 名称)]
TOOLS: dict = {}         # 实体 -> {键: (中文名, fn(body, user) -> dict, 参数表单, 权限点)}
COUNTERS: list = []      # [(父实体, 字段, 子实体, 外键, 额外条件 fn(t) | None)]
_last: dict = {}


# ───────────────────────── 钩子分发 ─────────────────────────
def saved(*entities):
    def deco(fn):
        for e in entities:
            SAVE.setdefault(e, []).append(fn)
        return fn
    return deco


def deleted(*entities):
    def deco(fn):
        for e in entities:
            DELETE.setdefault(e, []).append(fn)
        return fn
    return deco


def acted(entity, *actions):
    def deco(fn):
        for a in actions:
            ACTED.setdefault((entity, a), []).append(fn)
        return fn
    return deco


def tick(seconds, name=None):
    def deco(fn):
        TICKS.append((seconds, fn, name or fn.__name__))
        return fn
    return deco


def tool(entity, key, label, form=None, perm=None):
    """列表工具按钮（页面右上角，如"同步 MES""从 ERP 同步""按规则批量生成"）：POST /api/mdm/tool/<实体>/<键>，fn(body, user) 自己开事务。"""
    def deco(fn):
        from .. import perms
        p = perm or perms.entity_perm(entity, key)
        perms.declare(p, f'{BY_NAME[entity].label} · {label}', BY_NAME[entity].module)
        TOOLS.setdefault(entity, {})[key] = (label, fn, form or [], p)
        return fn
    return deco


def on_save(c, entity, rid, user, op):
    if entity in LIFECYCLE_ENTITIES:
        lc_saved(c, entity, rid, user, op)
    for fn in SAVE.get(entity, ()):
        fn(c, rid, user, op)
    for parent, field, child, fk, cond in COUNTERS:
        if child == entity:
            r = db.get(c, entity, rid)
            if r and r.get(fk):
                recount(c, parent, field, child, fk, r[fk], cond)


def on_delete(c, entity, row):
    fns = DELETE.get(entity)
    cnt = [x for x in COUNTERS if x[2] == entity]
    if not fns and not cnt:
        return
    db.delete(c, entity, row['id'])
    for fn in fns or ():
        fn(c, row)
    for parent, field, child, fk, cond in cnt:
        if row.get(fk):
            recount(c, parent, field, child, fk, row[fk], cond)


def on_action(c, entity, row, act, body, user, res):
    for fn in ACTED.get((entity, act), ()):
        fn(c, row, body, user, res)


def run_ticks(force=False):
    now = time.time()
    done = []
    for sec, fn, name in TICKS:
        if not force and now - _last.get(name, 0) < sec:
            continue
        _last[name] = now
        try:
            fn()
            done.append(name)
        except Exception:      # noqa: BLE001
            log.exception('mdm tick %s', name)
    return done


async def loop():
    await asyncio.sleep(25)
    while True:
        try:
            await asyncio.to_thread(run_ticks)
        except Exception:      # noqa: BLE001
            log.exception('mdm loop')
        await asyncio.sleep(15)


# ───────────────────────── 小工具 ─────────────────────────
def now():
    return clock.now()


def today():
    return clock.now().date()


def who(user) -> str:
    if not user:
        return _tr('系统')
    return user.get('name') or user.get('username') or _tr('系统')


def need(cond, msg, code=400):
    if not cond:
        raise HTTPException(code, msg)


def to_date(v) -> date | None:
    if isinstance(v, date) and not isinstance(v, datetime):
        return v
    d = parse_dt(v)
    return d.date() if d else None


def fnum(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def label(c, entity, rid) -> str:
    if not rid:
        return ''
    from ..crud import label_of
    r = db.get(c, entity, rid)
    return label_of(r) if r else f'#{rid}'


def notify(c, title, content='', role=None, user=None, level='info', link='', source=''):
    return db.insert(c, 'notice', {'title': str(title)[:190], 'content': content, 'to_role': role, 'to_user': user, 'channel': 'inbox', 'level': level,
                                   'link': link, 'source': source or _tr('主数据中心'), 'read': False, 'time': now()}, raw=True)


def quiet(c, entity, rid, vals, raw=True):
    """派生字段（修改人、版本、计数、层级、路径、工时…）直接写表：不另记一条审计、不改修改时间（审计只记用户真正改的内容）。"""
    if vals:
        t = TABLES[entity]
        c.execute(t.update().where(t.c.id == rid).values(**vals))


def count(c, entity, *conds) -> int:
    t = TABLES[entity]
    q = sa.select(sa.func.count()).select_from(t)
    for x in conds:
        q = q.where(x)
    return c.execute(q).scalar() or 0


def recount(c, parent, field, child, fk, pid, cond=None):
    t = TABLES[child]
    conds = [t.c[fk] == pid] + ([cond(t)] if cond else [])
    if db.get(c, parent, pid) is not None:
        quiet(c, parent, pid, {field: count(c, child, *conds)})


def counter(parent, field, child, fk, cond=None):
    """父档案上的计数字段（挂接数量 / 实例数量 / 子件数…）：子档案保存 / 删除时重算；后台每 10 分钟全量重算一次（导入等不走通用接口的写入）。"""
    COUNTERS.append((parent, field, child, fk, cond))


def recount_all(c, only=None):
    n = 0
    for parent, field, child, fk, cond in COUNTERS:
        if only and parent not in only:
            continue
        t, pt = TABLES[child], TABLES[parent]
        q = sa.select(t.c[fk], sa.func.count()).where(t.c[fk].isnot(None))
        if cond:
            q = q.where(cond(t))
        got = dict(c.execute(q.group_by(t.c[fk])).all())
        for pid, cur in c.execute(sa.select(pt.c.id, pt.c[field])).all():
            v = got.get(pid, 0)
            if (cur or 0) != v:
                c.execute(pt.update().where(pt.c.id == pid).values(**{field: v}))
                n += 1
    return n


def depth(c, entity, rid, field='parent', limit=12):
    """层级（1 = 顶级）；上级成环时报错。"""
    seen, lv, cur = {rid}, 1, db.get(c, entity, rid)
    while cur and cur.get(field):
        need(cur[field] not in seen, _tr('上级不能形成循环'))
        seen.add(cur[field])
        lv += 1
        need(lv <= limit, _tr('层级太深（最多 {n} 级）', n=limit))
        cur = db.get(c, entity, cur[field])
    return lv


def tree_saved(entity, leaf_field=None, level_field='level'):
    """树形档案保存后：算层级、刷新自己和上级的"是否末级"。"""
    def fn(c, rid, user, op):
        r = db.get(c, entity, rid)
        vals = {level_field: depth(c, entity, rid)} if level_field else {}
        t = TABLES[entity]
        if leaf_field:
            vals[leaf_field] = count(c, entity, t.c.parent == rid) == 0
        quiet(c, entity, rid, vals)
        if leaf_field and r.get('parent'):
            quiet(c, entity, r['parent'], {leaf_field: False})
    saved(entity)(fn)

    def gone(c, row):
        if leaf_field and row.get('parent'):
            t = TABLES[entity]
            quiet(c, entity, row['parent'], {leaf_field: count(c, entity, t.c.parent == row['parent']) == 0})
    deleted(entity)(gone)


def setting_json(c, key, default):
    import json
    v = db.setting(c, key)
    if not v:
        return default
    try:
        d = json.loads(v)
        return {**default, **d} if isinstance(default, dict) and isinstance(d, dict) else d
    except ValueError:
        return default


def ai_text(prompt_head: str, facts, rule_text: str) -> tuple[str, str]:
    """规则版文字 + 有大模型时润色（不改数字、不编造）。返回 (文字, 'ai'|'rule')。"""
    import json
    try:
        from ..services.ai import chat_once, llm_available
        if llm_available():
            txt = chat_once(prompt_head + _tr('\n只根据下面的事实，用简洁的中文写，不要编造，数字照抄。\n事实：') + json.dumps(facts, ensure_ascii=False, default=str)
                            + _tr('\n规则版草稿：') + rule_text)
            if txt and txt.strip():
                return txt.strip(), 'ai'
    except Exception:      # noqa: BLE001
        log.exception('ai_text')
    return rule_text, 'rule'


# ───────────────────────── 档案生命周期 ─────────────────────────
LIFECYCLE_ENTITIES: set = set()


def lc_entities():
    if not LIFECYCLE_ENTITIES:
        for e in BY_NAME.values():
            if any(f.name == 'md_status' for f in e.fields):
                LIFECYCLE_ENTITIES.add(e.name)
    return LIFECYCLE_ENTITIES


def lc_saved(c, entity, rid, user, op):
    """保存钩子：修改人；新建时按建档规则定初始状态；改已发布的档案版本 +1 并按订阅分发。"""
    from . import settings
    r = db.get(c, entity, rid)
    if not r:
        return
    vals = {'md_by': who(user)} if user else {}
    if op == 'create':
        if user is not None and settings.need_approval(c, entity):
            vals['md_status'] = 'draft'
        elif (r.get('md_status') or 'published') == 'published':
            vals['md_pub_at'] = now()
        if not r.get('md_version'):
            vals['md_version'] = 1
    elif op == 'update' and r.get('md_status') == 'published' and user is not None:
        vals['md_version'] = (r.get('md_version') or 1) + 1
        from . import dist
        dist.enqueue(c, entity, [rid], 'change', user)
    if vals:
        quiet(c, entity, rid, vals)


def approve(c, entity, rid, user, note=''):
    """审核通过（审批流最后一步执行 / 不需要审批时直接）：按发布策略自动发布，或停在审核中等人工发布。"""
    from . import settings
    r = db.get(c, entity, rid)
    need(r, _tr('记录不存在'), 404)
    db.update(c, entity, rid, {'md_approved': True, **({'md_status': 'review'} if r.get('md_status') == 'draft' else {})}, raw=True)
    if settings.get(c, 'publish.mode', entity) == 'auto':
        return publish(c, entity, rid, user)
    owner = db.get(c, 'employee', r['md_owner']) if r.get('md_owner') else None
    from ..crud import label_of
    notify(c, _tr('{e} {r} 审核已通过，待发布', e=BY_NAME[entity].label, r=label_of(r)), note, role=settings.get(c, 'publish.role', entity) or 'manager',
           link=f'/e/{entity}?id={rid}')
    _ = owner
    return {'msg': _tr('审核已通过，等待人工确认发布')}


def publish(c, entity, rid, user):
    r = db.get(c, entity, rid)
    vals = {'md_status': 'published', 'md_approved': True, 'md_pub_at': now()}
    if r.get('md_pub_at'):
        vals['md_version'] = (r.get('md_version') or 1) + 1
    elif not r.get('md_version'):
        vals['md_version'] = 1
    if not r.get('md_from'):
        vals['md_from'] = today()
    db.update(c, entity, rid, vals, raw=True)
    from . import dist
    n = dist.enqueue(c, entity, [rid], 'publish', user)
    return {'msg': _tr('已发布（修改次数 {v}）', v=vals.get('md_version') or r.get('md_version') or 1) + (_tr('，已排入 {n} 个订阅的分发', n=n) if n else '')}


def act_submit(c, r, body, user, entity):
    need(r.get('md_status') in ('draft', None), _tr('只有草稿可以提交审核'))
    db.update(c, entity, r['id'], {'md_status': 'review'}, raw=True)
    return approve(c, entity, r['id'], user)


def act_publish(c, r, body, user, entity):
    need(r.get('md_status') in ('review', 'draft'), _tr('只有审核中的档案可以发布'))
    from . import settings
    if not r.get('md_approved') and settings.need_approval(c, entity):
        raise HTTPException(400, _tr('还没有审核通过：请先"提交审核"'))
    return publish(c, entity, r['id'], user)


def act_freeze(c, r, body, user, entity):
    need(r.get('md_status') == 'published', _tr('只有已发布的档案可以冻结'))
    db.update(c, entity, r['id'], {'md_status': 'frozen'}, raw=True)
    from . import dist
    dist.enqueue(c, entity, [r['id']], 'freeze', user)
    return {'msg': _tr('已冻结：新单据不能再引用它') if _freeze_blocks(c, entity) else _tr('已冻结')}


def act_unfreeze(c, r, body, user, entity):
    need(r.get('md_status') in ('frozen', 'archived'), _tr('只有已冻结 / 已归档的档案可以解冻'))
    db.update(c, entity, r['id'], {'md_status': 'published'}, raw=True)
    return {'msg': _tr('已解冻')}


def _freeze_blocks(c, entity):
    from . import settings
    return settings.get(c, 'freeze.reference', entity) == 'block'


def register_lifecycle():
    """给所有带公共分组的实体登记 提交审核 / 发布 / 冻结 / 解冻，以及审批执行器（审批中心批完后继续）。"""
    from ..crud import ACTIONS
    from ..impl import flows
    for ent in lc_entities():
        for act, fn in (('md_submit', act_submit), ('md_publish', act_publish), ('md_freeze', act_freeze), ('md_unfreeze', act_unfreeze)):
            ACTIONS[(ent, act)] = (lambda f, e: (lambda c, r, body, user: f(c, r, body, user, e)))(fn, ent)

        def _exec(body, user, rid, _e=ent):
            with db.engine.begin() as c:
                return approve(c, _e, rid, user, (body or {}).get('note') or '')
        flows.register_action(ent, 'md_approve', _tr('主数据审核'), _exec)
    if _rejected not in flows.REJECT_HOOKS:
        flows.REJECT_HOOKS.append(_rejected)


def _rejected(c, inst):
    if inst.get('action') == 'md_approve' and inst.get('entity') in LIFECYCLE_ENTITIES and inst.get('record_id'):
        db.update(c, inst['entity'], inst['record_id'], {'md_status': 'draft', 'md_approved': False}, raw=True)


def guard(entity, op, body, user, row):
    """crud.GUARDS（放在最前面）：
    1. 提交审核且这个域要审批 → 先把档案改成"审核中"，再按审批流程提交（返回"已提交审批"）；
    2. 冻结策略 = 禁止引用：新建 / 修改任何单据时，引用了已冻结 / 已归档的档案就拦下。"""
    if user is None:
        return None
    if op == 'md_submit' and entity in LIFECYCLE_ENTITIES and row:
        from ..impl import flows
        from . import settings
        with db.engine.connect() as c:
            needs = settings.need_approval(c, entity)
        if not (needs or flows.flows_for(entity, 'md_approve')):
            return None
        need(row.get('md_status') in ('draft', None), _tr('只有草稿可以提交审核'))
        if not flows.flows_for(entity, 'md_approve'):
            settings.ensure_flow(entity)
        with db.engine.begin() as c:
            db.update(c, entity, row['id'], {'md_status': 'review', 'md_approved': False}, raw=True)
        from ..crud import label_of
        res = flows.gate(entity, 'md_approve', record=row, body={}, user=user, title=_tr('主数据审核：{e} {r}', e=BY_NAME[entity].label, r=label_of(row)))
        if res is not None:
            return res
        with db.engine.begin() as c:
            return {'ok': True, **approve(c, entity, row['id'], user)}
    if op in ('create', 'update') and body:
        _check_frozen_refs(entity, body)
    return None


def _check_frozen_refs(entity, body):
    e = BY_NAME.get(entity)
    if not e:
        return
    refs = [(f, body.get(f.name)) for f in e.fields if f.t == 'ref' and f.ref in LIFECYCLE_ENTITIES and body.get(f.name) not in (None, '')]
    if not refs:
        return
    from . import settings
    with db.engine.connect() as c:
        for f, v in refs:
            try:
                rid = int(v)
            except (TypeError, ValueError):
                continue
            r = db.get(c, f.ref, rid)
            if r and r.get('md_status') in ('frozen', 'archived') and settings.get(c, 'freeze.reference', f.ref) == 'block':
                from ..crud import label_of
                raise HTTPException(400, _tr('{f}"{r}"已冻结，不能再被引用（冻结与归档策略）', f=f.label, r=label_of(r)))


@tick(3600, 'mdm_archive')
def archive_frozen():
    """冻结超过 N 天的档案自动归档（冻结与归档策略 freeze.archive_days；0 = 不归档）。"""
    from . import settings
    n = 0
    with db.engine.begin() as c:
        for ent in lc_entities():
            days = int(fnum(settings.get(c, 'freeze.archive_days', ent), 0))
            if days <= 0:
                continue
            t = TABLES[ent]
            cut = now() - timedelta(days=days)
            for r in c.execute(sa.select(t.c.id).where((t.c.md_status == 'frozen') & (t.c.updated_at < cut))).all():
                db.update(c, ent, r.id, {'md_status': 'archived'}, raw=True)
                n += 1
    return n


@tick(600, 'mdm_recount')
def _recount_tick():
    with db.engine.begin() as c:
        return recount_all(c)
