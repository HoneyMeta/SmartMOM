"""审计日志：谁、何时、对哪个对象做了什么、改前 → 改后、来源（界面/接口/AI/智能体/导入/采集）、客户端 IP。说明见 docs/dev/foundation.md「审计」。

- 自动：请求 / 智能体 / AI 动作里通过 db.insert / db.update / db.delete 的写入都会自动记一条（crud 通用接口也走这里）；
  采集写入不逐条记，每 10 分钟记一条批量汇总（collector_batch）。
- 手动：服务里直接 c.execute(t.update()…) 改了业务数据的，自己调 audit(conn, '动作', '实体', id, diff={字段: [旧, 新]}, detail={…})。
- 只追加：表上有触发器，已封存的行不能改、任何行不能删；每行封存时按顺序编号（seq）并算哈希链
  hash = sha256(prev_hash + 规范化内容)，verify() 从头核对，改一行、删一行、插一行都能发现。
- 封存（seal）在后台每 2 秒跑一次（多进程用数据库咨询锁），查询和核对前也会先封存。
"""
from .i18n import _tr
import hashlib
import json
import threading
from datetime import datetime

import sqlalchemy as sa

from . import context, db, secretfields
from .schema import BY_NAME, STAMP_BY, TABLES, audit_t
from .secretfields import HASH_FIELDS

SENSITIVE = {'password', 'token', 'api_key', 'secret'} | HASH_FIELDS
SKIP_ENTITIES = {'part_event', 'ai_log', 'tag_latest', 'tag_sample'}       # 高频的系统流水，不逐条审计
_seal_lock = threading.Lock()


def _safe(v):
    """转成可存 JSON 的值（datetime → 字符串），敏感字段打码。"""
    if v is None:
        return None
    return json.loads(json.dumps(v, ensure_ascii=False, default=lambda x: db.jsonable(x) if isinstance(x, datetime) or hasattr(x, 'isoformat') else str(x)))


def scrub(v):
    """操作参数里的密码、密钥不进审计（重置密码的参数…）；连接地址只遮密码。查询审计时也过一遍：旧版本记下的明文不再显示。"""
    if isinstance(v, dict):
        return {k: ('***' if x else x) if k != 'token' and (k in SENSITIVE or secretfields.setting_secret(k)) else scrub(x) for k, x in v.items()}          # token：上传文件的标识，不是密钥
    if isinstance(v, (list, tuple)):
        return [scrub(x) for x in v]
    return secretfields.scrub(v)


def _scrub_diff(conn, entity, entity_id, diff: dict) -> dict:
    """改动里的密钥只记改过，不记内容：哈希、口令类参数、连接选项、凭据；连接地址只遮密码。"""
    if entity == 'setting' and 'value' in diff:
        k = next((x for x in diff.get('key') or () if x), None) or conn.execute(sa.select(TABLES['setting'].c.key).where(TABLES['setting'].c.id == entity_id)).scalar()
        diff = {**diff, 'value': ['***' if x else x for x in diff['value']] if secretfields.setting_secret(k) else [secretfields.scrub(x) for x in diff['value']]}
    cfg = secretfields.every(entity) if entity else ()
    return {k: ['***', '***'] if k in SENSITIVE else [secretfields.shown(k, x, entity) for x in v] if k in cfg and isinstance(v, (list, tuple)) else v for k, v in diff.items()}


def _who(user):
    if isinstance(user, str):
        return user
    u = user if user is not None else context.actor()
    return (u or {}).get('username') or 'system'


def audit(conn, action: str, entity: str | None = None, entity_id: int | None = None, diff: dict | None = None, detail=None,
          target: str | None = None, user=None, source: str | None = None, kind: str | None = None):
    """记一条审计。conn 用业务写入的同一个事务（回滚就一起没了）。user 缺省取当前请求的人；source 缺省取当前上下文。"""
    if diff and entity == 'setting' and 'value' in diff:          # 口令、密码类参数：只记改过
        k = (diff.get('key') or [None])[-1] or (diff.get('key') or [None])[0] or conn.execute(sa.select(TABLES['setting'].c.key).where(TABLES['setting'].c.id == entity_id)).scalar()
        if secretfields.setting_secret(k):
            diff = {**diff, 'value': ['***' if x else x for x in diff['value']]}
    if diff:
        diff = _scrub_diff(conn, entity, entity_id, diff)
    conn.execute(audit_t.insert().values(
        time=db.clock_wall(), user=_who(user)[:80], kind=(kind or action)[:40], action=(action or '')[:60], entity=entity, entity_id=entity_id,
        target=(target or (f'{entity}:{entity_id}' if entity else ''))[:190], diff=_safe(diff), detail=scrub(_safe(detail)),
        source=(source or context.current_source())[:20], ip=context.ip()))


def diff_of(before: dict | None, after: dict | None, keys=None, skip=()) -> dict:
    """{字段: [旧, 新]}，只含变化的字段；忽略 updated_at / created_at / *__label 和 skip 里的列。"""
    before, after = before or {}, after or {}
    ks = keys if keys is not None else set(before) | set(after)
    out = {}
    for k in ks:
        if k in ('updated_at', 'created_at', 'id') or k.endswith('__label') or k in skip:
            continue
        a, b = before.get(k), after.get(k)
        if db.jsonable(a) != db.jsonable(b) and not (a in (None, '') and b in (None, '')):
            out[k] = [db.jsonable(a), db.jsonable(b)]
    return out


def auto_enabled() -> bool:
    """自动审计只在"有人在操作"时开：HTTP 请求、智能体运行、AI 动作、导入。后台采集 / 定时任务不逐条记。"""
    ctx = context.get()
    return bool(ctx.get('actor')) and ctx.get('source') != 'collector'


def record(conn, op: str, entity: str, rid, before: dict | None, after: dict | None):
    """db.insert / update / delete 调用：自动审计。"""
    if entity in SKIP_ENTITIES or not auto_enabled():
        return
    if op == 'update' and context.get().get('audit_skip') == (entity, rid):
        return
    e = BY_NAME.get(entity)
    skip = {k for k in STAMP_BY if not e or not any(f.name == k for f in e.fields)}     # 创建人 / 修改人列：审计行自己记了谁（是业务字段的照常记）
    if op == 'update':
        d = diff_of(before, {**(before or {}), **(after or {})}, keys=set(after or {}), skip=skip)
        if not d:
            return
    else:
        d = diff_of(None, after, skip=skip) if op == 'create' else diff_of(before, None, skip=skip)
    audit(conn, op, entity, rid, diff=d)


# ───────────────────────── 哈希链 ─────────────────────────
def _canon(r: dict, seq: int) -> str:
    keys = ('time', 'user', 'kind', 'target', 'entity', 'entity_id', 'action', 'diff', 'detail', 'source', 'ip')
    body = {k: (db.jsonable(r.get(k)) if k == 'time' else r.get(k)) for k in keys}
    body['seq'] = seq
    return json.dumps(body, ensure_ascii=False, sort_keys=True, default=str, separators=(',', ':'))


def _hash(prev: str, r: dict, seq: int) -> str:
    return hashlib.sha256(((prev or '') + _canon(r, seq)).encode('utf-8')).hexdigest()


def seal(engine=None, batch=5000) -> int:
    """给还没封存的行按 id 顺序编号并接上哈希链。返回封存的行数。"""
    eng = engine or db.engine
    n = 0
    with _seal_lock:
        while True:
            with eng.begin() as c:
                from .compat import advisory_lock
                advisory_lock(c, 'honeymes.audit.seal')
                last = c.execute(sa.select(audit_t.c.seq, audit_t.c.hash).where(audit_t.c.seq.is_not(None)).order_by(audit_t.c.seq.desc()).limit(1)).first()
                seq, prev = (last[0], last[1]) if last else (0, '')
                rows = [dict(r) for r in c.execute(sa.select(audit_t).where(audit_t.c.seq.is_(None)).order_by(audit_t.c.id).limit(batch)).mappings()]
                for r in rows:
                    seq += 1
                    h = _hash(prev, r, seq)
                    c.execute(audit_t.update().where(audit_t.c.id == r['id']).values(seq=seq, prev_hash=prev, hash=h))
                    prev = h
                n += len(rows)
            if len(rows) < batch:
                return n


def verify(engine=None, batch=5000, seal_first=True) -> dict:
    """从头核对哈希链。返回 {ok, checked, unsealed, problem: {seq, id, reason} | None}。"""
    eng = engine or db.engine
    if seal_first:
        seal(eng)
    checked, prev, expect, purged = 0, '', 1, 0
    with eng.connect() as c:
        unsealed = c.execute(sa.select(sa.func.count()).select_from(audit_t).where(audit_t.c.seq.is_(None))).scalar()
        first = c.execute(sa.select(audit_t.c.seq, audit_t.c.prev_hash).where(audit_t.c.seq.is_not(None)).order_by(audit_t.c.seq).limit(1)).first()
        if first and first[0] > 1:          # older entries removed by the retention purge: only accepted with the purge's own (sealed) entry naming that boundary
            if not _anchored(c, first[0] - 1, first[1] or ''):
                return {'ok': False, 'checked': 0, 'unsealed': unsealed, 'purged': 0,
                        'problem': {'seq': 1, 'id': None, 'reason': _tr('前 {n} 条不在了，也没有按保留期限清理的记录：有记录被删除', n=first[0] - 1)}}
            prev, expect, purged = first[1] or '', first[0], first[0] - 1
        while True:
            rows = [dict(r) for r in c.execute(sa.select(audit_t).where(audit_t.c.seq >= expect).order_by(audit_t.c.seq).limit(batch)).mappings()]
            for r in rows:
                if r['seq'] != expect:
                    return {'ok': False, 'checked': checked, 'unsealed': unsealed, 'purged': purged,
                            'problem': {'seq': expect, 'id': None, 'reason': _tr('缺第 {expect} 条（下一条是第 {seq} 条）：有记录被删除', expect=expect, seq=r["seq"])}}
                if (r['prev_hash'] or '') != prev:
                    return {'ok': False, 'checked': checked, 'unsealed': unsealed, 'purged': purged,
                            'problem': {'seq': r['seq'], 'id': r['id'], 'reason': _tr('前序哈希对不上：前面的记录被改过或删过')}}
                if _hash(prev, r, r['seq']) != r['hash']:
                    return {'ok': False, 'checked': checked, 'unsealed': unsealed, 'purged': purged,
                            'problem': {'seq': r['seq'], 'id': r['id'], 'reason': _tr('内容哈希不符：这条记录封存后被改过')}}
                prev, expect = r['hash'], expect + 1
                checked += 1
            if len(rows) < batch:
                break
    return {'ok': True, 'checked': checked, 'unsealed': unsealed, 'purged': purged, 'problem': None}


# ───────────────────────── 保留期限 ─────────────────────────
# 系统设置 audit.keep_days：0 = 一直保留（默认）；设了就每天把超过期限的记录先归档到 data/audit_archive/*.jsonl.gz（原样，带编号和哈希，
# 需要时能拿回来核对），再从表里删掉，最后记一条 audit_purge（删到第几条、那条的哈希）。核对从剩下的第一条接着往后核，
# 第一条前面缺的必须有这样一条清理记录对得上，不然照样报"有记录被删除"。
KEEP_KEY, PURGED_KEY, MIN_KEEP = 'audit.keep_days', 'audit.purged_at', 30


def keep_days(c) -> int:
    try:
        return max(0, int(float(db.setting(c, KEEP_KEY, 0) or 0)))
    except (TypeError, ValueError):
        return 0


def _anchored(c, upto: int, h: str) -> bool:
    rows = c.execute(sa.select(audit_t.c.detail).where(audit_t.c.kind == 'audit_purge', audit_t.c.seq.is_not(None)).order_by(audit_t.c.seq.desc()).limit(50)).all()
    return any(isinstance(d, dict) and d.get('upto_seq') == upto and (d.get('upto_hash') or '') == h for (d,) in rows)


def _guard_off(c):
    """同一个事务里临时拿掉只追加保护（事务回滚就跟没动过一样），删完 _guard_on 装回去。
    SQLite 的驱动只在增删改之前自动开事务，DROP TRIGGER 会立刻生效：先自己 BEGIN IMMEDIATE，中途出错保护才会跟着回滚回来，别的连接也看不到没有保护的时刻。"""
    if db.is_pg(c):
        c.execute(sa.text('ALTER TABLE audit_log DISABLE TRIGGER audit_log_guard'))
    else:
        if not c.connection.dbapi_connection.in_transaction:
            c.exec_driver_sql('BEGIN IMMEDIATE')
        c.execute(sa.text('DROP TRIGGER IF EXISTS audit_log_no_delete'))


def _guard_on(c):
    if db.is_pg(c):
        c.execute(sa.text('ALTER TABLE audit_log ENABLE TRIGGER audit_log_guard'))
    else:
        from .migrations.v0002_foundation import SQLITE_AUDIT_GUARD
        c.execute(sa.text(SQLITE_AUDIT_GUARD[1]))


def purge(engine=None, now: datetime | None = None, days: int | None = None) -> dict:
    """按保留期限清理（见上）。返回 {count, upto_seq, file}；没设期限 / 没有到期的返回 count 0。"""
    import gzip
    import os
    from datetime import timedelta
    eng = engine or db.engine
    seal(eng)
    with eng.begin() as c:
        days = keep_days(c) if days is None else days
        if not days:
            return {'count': 0}
        days = max(days, MIN_KEEP)
        cut = (now or db.clock_wall()) - timedelta(days=days)
        # 只删编号连续的最前面一段：第一条还没到期的之前的都删（时间偶尔不是严格递增的，以编号为准）
        keep_from = c.execute(sa.select(sa.func.min(audit_t.c.seq)).where(audit_t.c.seq.is_not(None), audit_t.c.time >= cut)).scalar()
        if keep_from is None:
            keep_from = (c.execute(sa.select(sa.func.max(audit_t.c.seq))).scalar() or 0)          # everything sealed is older: keep the newest one as the chain's head
        last = c.execute(sa.select(audit_t.c.seq, audit_t.c.hash).where(audit_t.c.seq < keep_from).order_by(audit_t.c.seq.desc()).limit(1)).first()
        if not last:
            return {'count': 0}
        upto, upto_hash = last
        d = os.path.join(db.DATA, 'audit_archive')
        os.makedirs(d, exist_ok=True)
        lo = c.execute(sa.select(sa.func.min(audit_t.c.seq))).scalar()
        fn = os.path.join(d, f'audit-{lo}-{upto}-{db.clock_wall():%Y%m%d%H%M%S}.jsonl.gz')
        n, at = 0, lo
        with gzip.open(fn, 'wt', encoding='utf-8') as f:
            while True:
                rows = [dict(r) for r in c.execute(sa.select(audit_t).where(audit_t.c.seq >= at, audit_t.c.seq <= upto).order_by(audit_t.c.seq).limit(5000)).mappings()]
                for r in rows:
                    f.write(json.dumps({k: db.jsonable(v) for k, v in r.items()}, ensure_ascii=False, default=str) + '\n')
                n += len(rows)
                if len(rows) < 5000:
                    break
                at = rows[-1]['seq'] + 1
        _guard_off(c)
        c.execute(audit_t.delete().where(audit_t.c.seq.is_not(None), audit_t.c.seq <= upto))
        _guard_on(c)
        audit(c, 'audit_purge', None, None, detail={'rows': n, 'upto_seq': upto, 'upto_hash': upto_hash, 'keep_days': days,
                                                    'before': db.jsonable(cut), 'file': os.path.basename(fn)},
              target='audit_log', user='system', source='system')
        db.set_setting(c, PURGED_KEY, db.jsonable(db.clock_wall()))
    seal(eng)
    return {'count': n, 'upto_seq': upto, 'file': fn}


def purge_due() -> int:
    """后台每小时看一次，一天最多清理一次。"""
    with db.engine.connect() as c:
        if not keep_days(c):
            return 0
        last = db.setting(c, PURGED_KEY, '')
    if last:
        try:
            if (db.clock_wall() - db.parse_dt(last)).total_seconds() < 86400:
                return 0
        except Exception:   # noqa: BLE001
            pass
    return purge()['count']


# ───────────────────────── 查询 ─────────────────────────
def query(f: dict, limit=200, offset=0):
    """筛选：user / entity / entity_id / action / source / q（目标或详情关键字）/ start / end。返回 (total, rows)。"""
    seal()
    conds = []
    t = audit_t
    if f.get('user'):
        conds.append(t.c.user == f['user'])
    if f.get('entity'):
        conds.append(t.c.entity == f['entity'])
    if f.get('module'):          # 按模块查：这个模块的所有对象
        conds.append(t.c.entity.in_([e.name for e in BY_NAME.values() if e.module == f['module']] or ['-']))
    if f.get('entity_id'):
        conds.append(t.c.entity_id == int(f['entity_id']))
    if f.get('action'):
        conds.append(sa.or_(t.c.action == f['action'], t.c.kind == f['action']))
    if f.get('source'):
        conds.append(t.c.source == f['source'])
    if f.get('start'):
        conds.append(t.c.time >= db.parse_dt(f['start']))
    if f.get('end'):
        conds.append(t.c.time < db.parse_dt(f['end']))
    if f.get('q'):
        kw = f"%{str(f['q']).lower()}%"
        conds.append(sa.or_(sa.func.lower(t.c.target).like(kw), sa.func.lower(t.c.kind).like(kw), sa.func.lower(t.c.user).like(kw)))
    with db.engine.connect() as c:
        total = c.execute(sa.select(sa.func.count()).select_from(t).where(*conds)).scalar()
        rows = [dict(r) for r in c.execute(sa.select(t).where(*conds).order_by(t.c.id.desc()).limit(limit).offset(offset)).mappings()]
        for r in rows:          # 以前记下的明文（重置密码的参数、令牌）也不显示；库里的行不改，哈希链照样核对得上
            r['detail'] = scrub(r['detail'])
            if isinstance(r['diff'], dict):
                r['diff'] = _scrub_diff(c, r['entity'], r['entity_id'], r['diff'])
    return total, rows
