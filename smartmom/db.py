"""数据库访问：SQLAlchemy Core。默认 SQLite（data/mes.db），生产换 PostgreSQL 只改 db_url。

所有写操作都在事件循环线程里同步执行（单进程），采集和接口不会并发写同一行。
"""
from .env import get as env_get
from .i18n import _tr
import json
import os
import re
import threading
import time
from datetime import date, datetime, timedelta

import sqlalchemy as sa

from . import i18n as _i18n

from .schema import BY_NAME, STAMP_BY, TABLES, metadata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 可写数据目录：默认 <ROOT>/data；环境变量 MOM_DATA（旧名 HM_DATA）挪到别处（测试副本、多套部署）
DATA = os.path.abspath(env_get('MOM_DATA')) if env_get('MOM_DATA') else os.path.join(ROOT, 'data')
engine: sa.Engine = None  # type: ignore


def init(url: str | None = None, migrate_db: bool = True):
    """建引擎并把库升级到最新（migrations.upgrade），再做漂移检查。MOM_DB（旧名 MES_DB）选库：
    sqlite:///路径（默认 <数据目录>/mes.db）或 postgresql+psycopg://用户:密码@主机:端口/库。"""
    global engine
    from . import compat
    url = url or env_get('MOM_DB') or 'sqlite:///' + os.path.join(DATA, 'mes.db').replace('\\', '/')
    if url.startswith('sqlite:///'):
        os.makedirs(os.path.dirname(url[10:]) or '.', exist_ok=True)
    if url.startswith('sqlite'):
        engine = sa.create_engine(url, connect_args={'check_same_thread': False, 'timeout': float(env_get('MOM_SQLITE_TIMEOUT', 30))})

        @sa.event.listens_for(engine, 'connect')
        def _pragma(conn, _):
            c = conn.cursor()
            c.execute('PRAGMA journal_mode=WAL')
            c.execute('PRAGMA synchronous=NORMAL')
            c.close()
            compat.sqlite_register(conn)
    else:
        engine = sa.create_engine(url, pool_size=int(env_get('MOM_DB_POOL', 10)), max_overflow=20, pool_pre_ping=True, pool_recycle=1800)
    if migrate_db:
        from . import migrations
        migrations.upgrade(engine)
        problems = migrations.check(engine)
        if problems:
            raise RuntimeError(_tr('数据库结构和 schema.py 不一致（改了 schema.py 却没写迁移？见 docs/dev/foundation.md「迁移」）：\n  ')
                               + '\n  '.join(problems))
        if engine.dialect.name == 'postgresql':
            align_sequences(engine)
        ensure_stamps(engine)
    return engine


def ensure_stamps(eng):
    """每张业务表都有创建人 / 修改人列（created_by / updated_by）：库里缺的补上，再挂到 schema 的表定义上（schema.attach_stamps）。
    每次启动都核对一遍（迁移 v5000 之后才新建的表也照样有）；PostgreSQL 一条查询、SQLite 每表一次 PRAGMA，补列用 IF NOT EXISTS（多进程同时启动不冲突）。"""
    from . import schema
    with eng.begin() as c:
        tables = set(sa.inspect(c).get_table_names())
        if eng.dialect.name == 'postgresql':
            have = {(t, k) for t, k in c.execute(sa.text("SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = current_schema()"
                                                          " AND column_name IN ('created_by', 'updated_by')"))}
        else:
            have = {(t, r[1]) for t in tables for r in c.exec_driver_sql(f'PRAGMA table_info("{t}")') if r[1] in STAMP_BY}
        for e in schema.ENTITIES:
            t = TABLES.get(e.name)
            if t is None or t.metadata is not schema.metadata or e.name not in tables:
                continue
            names = {f.name for f in e.fields}
            for k in STAMP_BY:
                if k not in names and (e.name, k) not in have:
                    c.execute(sa.text(f'ALTER TABLE "{e.name}" ADD COLUMN {"IF NOT EXISTS " if eng.dialect.name == "postgresql" else ""}"{k}" VARCHAR(80)'))
                    have.add((e.name, k))
    schema.attach_stamps(have)


def is_pg(conn_or_engine=None) -> bool:
    return (conn_or_engine or engine).dialect.name == 'postgresql'


# ───────────── PostgreSQL 自增序列：落后于表里已有的最大 id 时推上去 ─────────────
# 带着 id 导入过数据（数据库工具导入、从别的库拷数据）后，序列还停在旧位置：新增时拿到已被占用的 id，撞主键。
# 以前提示“编码重复”，再保存一次又成功（失败的那次也让序列前进了一格），看起来像跟填的值有关。
_SEQ_SQL = """
SELECT c.relname AS tbl, a.attname AS col, pg_get_serial_sequence(quote_ident(n.nspname) || '.' || quote_ident(c.relname), a.attname) AS seq
FROM pg_index i JOIN pg_class c ON c.oid = i.indrelid JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = i.indkey[0]
WHERE i.indisprimary AND i.indnatts = 1 AND c.relkind = 'r' AND n.nspname = current_schema()"""


def _seq_behind(conn, tbl: str, col: str, seq: str):
    """(表里最大 id, 序列下一个值)；序列下一个值 <= 最大 id 就是落后了。"""
    q = conn.dialect.identifier_preparer.quote
    return conn.execute(sa.text(f'SELECT (SELECT max({q(col)}) FROM {q(tbl)}), '
                                f'(SELECT CASE WHEN is_called THEN last_value + 1 ELSE last_value END FROM {seq})')).one()


def fix_seq(conn, table: str) -> bool:
    """一张表：序列落后就推到最大 id（下一个新增拿最大 id + 1）。推过返回 True。只管 PostgreSQL。"""
    if conn.dialect.name != 'postgresql':
        return False
    r = conn.execute(sa.text(_SEQ_SQL + ' AND c.relname = :t'), {'t': table}).first()
    if not r or not r.seq:
        return False
    mx, nxt = _seq_behind(conn, r.tbl, r.col, r.seq)
    if mx is None or mx < nxt:
        return False
    conn.execute(sa.text('SELECT setval(:s, :m)'), {'s': r.seq, 'm': mx})
    import logging
    logging.getLogger('mes.db').warning('ID sequence of %s was behind the data (max id %s, next %s): moved to %s', table, mx, nxt, mx)
    return True


def align_sequences(eng=None) -> list:
    """启动时（PostgreSQL）：所有表的自增序列对齐到已有最大 id（只往前推，不往回拨）。返回推过的表。出错只记日志，不挡启动。"""
    import logging
    log = logging.getLogger('mes.db')
    eng = eng or engine
    moved = []
    if eng.dialect.name != 'postgresql':
        return moved
    try:
        with eng.begin() as c:
            for r in c.execute(sa.text(_SEQ_SQL)).all():
                if not r.seq:
                    continue
                mx, nxt = _seq_behind(c, r.tbl, r.col, r.seq)
                if mx is not None and mx >= nxt:
                    c.execute(sa.text('SELECT setval(:s, :m)'), {'s': r.seq, 'm': mx})
                    moved.append(f'{r.tbl} ({nxt} -> {mx + 1})')
    except Exception as ex:   # noqa: BLE001
        log.warning('ID sequence check skipped: %s', ex)
        return moved
    if moved:
        log.warning('ID sequences were behind the data and have been moved: %s', ', '.join(moved))
    return moved


def migrate(eng):
    """4.7 的临时补列，5.0 起由版本化迁移（smartmom/migrations）取代。保留这个名字给老脚本调用：等同执行全部待执行迁移。"""
    from . import migrations
    return [a for r in migrations.upgrade(eng) for a in r.get('actions', [])]


class Clock:
    """业务时间。接真实设备时就是服务器时间：设备自己的时钟常常不准，停机、断线以后也没有新数据，不能让业务时间跟着偏或者停住。
    接仿真（虚拟工厂、回放器）时跟着仿真时间走：仿真可以加速，也可以重置。认定是仿真的依据，满足一条就算：消息里带运行编号 run；数据时间一直跑得比实际快（1.5 倍以上）。
    环境变量 MOM_DATA_CLOCK：auto（默认）按上面判断；data 一律跟采集数据走；wall 一律用服务器时间。"""
    NEAR, IDLE = 600, 600       # 秒：仿真时间和实际时间相差不大、又停了这么久，就回到服务器时间
    data_now: datetime | None = None
    sim = False
    seen = False                # 收到过采集数据（状态栏用）
    _behind = 0                 # 连续收到明显更早的时间的次数
    _fed = None                 # 最近一次推进业务时间：(单调时钟, 数据时间比实际快多少秒)
    _win = None                 # 判断是不是仿真：当前 5 秒窗口 [开始, 最大提前量]，上一个窗口的提前量，连续变大的次数
    _lead = None
    _grow = 0

    def now(self) -> datetime:
        d, f = self.data_now, self._fed
        if d is None or (f and abs(f[1]) <= self.NEAR and time.monotonic() - f[0] > self.IDLE):
            return datetime.now().replace(microsecond=0)
        return d

    def observe(self, ts: datetime | None, run=None):
        """采集到一条带时间的数据。真实设备的时间不影响业务时间；认定是仿真以后才跟着走。"""
        if not ts:
            return
        self.seen = True
        mode = (env_get('MOM_DATA_CLOCK') or 'auto').strip().lower()
        if mode == 'wall':
            return
        if not self.sim and (mode == 'data' or (isinstance(run, int) and not isinstance(run, bool)) or self._faster(ts)):
            self.sim = True
        if self.sim:
            self.feed(ts)

    def _faster(self, ts) -> bool:
        """数据时间是不是一直比实际跑得快。每 5 秒看一次提前量，连续 4 次变大才算；某台设备的时钟快几个小时，提前量是不变的，不算。"""
        m, lead = time.monotonic(), (ts - datetime.now()).total_seconds()
        w = self._win
        if w is None:
            self._win = [m, lead]
            return False
        w[1] = max(w[1], lead)
        if m - w[0] < 5:
            return False
        self._grow = self._grow + 1 if self._lead is not None and w[1] > 0 and w[1] - self._lead >= 0.5 * (m - w[0]) else 0
        self._lead, self._win = w[1], None
        return self._grow >= 4

    def feed(self, ts: datetime):
        """业务时间推进到 ts（仿真）。"""
        if not ts:
            return
        if self.data_now is None or ts > self.data_now:
            self._set(ts)
        elif (self.data_now - ts).total_seconds() > 2 * 3600:
            # 数据源重置（如虚拟工厂点了"重置"，仿真时间回到起点）：持续收到早 2 小时以上的时间，就跟着回退
            self._behind += 1
            if self._behind >= 30:
                self._set(ts)
        else:
            self._behind = 0

    def reset(self, ts: datetime | None):
        """The data source started a new simulation run (a sim_reset event or a new run number): follow its clock at once,
        also backwards, instead of waiting for 30 earlier timestamps. Not with MOM_DATA_CLOCK=wall."""
        if ts and (env_get('MOM_DATA_CLOCK') or 'auto').strip().lower() != 'wall':
            self.sim = self.seen = True
            self._set(ts)

    def _set(self, ts):
        self.data_now, self._behind = ts, 0
        self._fed = (time.monotonic(), (ts - datetime.now()).total_seconds())


clock = Clock()


def clock_wall() -> datetime:
    """墙上时间（审计、备份、API 密钥用；业务数据用 clock.now() 数据时钟）。"""
    return datetime.now().replace(microsecond=0)


def parse_dt(v):
    if v is None or v == '':
        return None
    if isinstance(v, datetime):
        return v
    if isinstance(v, date):
        return datetime(v.year, v.month, v.day)
    s = str(v).replace('T', ' ').replace('Z', '')[:19]
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    return None


EXT_COERCE = None      # M3：fn(实体, 行) -> 自定义字段字典 | None（impl/cf.py 挂上）
EXT_WRITE = None       # M3：fn(conn, 实体, id, 自定义字段字典) -> 改前的值（写 ext 列；impl/cf.py 挂上）


def coerce(entity: str, row: dict) -> dict:
    """把前端传来的值按字段类型转换。"""
    e = BY_NAME[entity]
    out = {}
    for f in e.fields:
        if f.name not in row:
            continue
        v = row[f.name]
        if v == '' and f.t not in ('str', 'text'):
            v = None
        try:
            if v is None:
                pass
            elif f.t in ('int', 'ref'):
                v = int(float(v))
            elif f.t == 'float':
                v = float(v)
            elif f.t == 'bool':
                v = v if isinstance(v, bool) else str(v).lower() in ('1', 'true', 'yes', 'on', '是')
            elif f.t == 'datetime':
                v = parse_dt(v)
            elif f.t == 'date':
                d = parse_dt(v)
                v = d.date() if d else None
            elif f.t == 'json' and isinstance(v, str):
                v = json.loads(v) if v.strip() else None
        except (TypeError, ValueError):
            raise ValueError(_tr('{label} 格式不对：{v}', label=f.label, v=v))
        out[f.name] = v
    if EXT_COERCE is not None:          # M3 自定义字段：行里的 x_… → ext（impl/cf.py）
        x = EXT_COERCE(entity, row)
        if x is not None:
            out['ext'] = x
    return out


_code_lock = threading.Lock()
_code_issued: dict = {}          # (实体, 前缀) -> 本进程最近发出的流水号（还没提交的事务也算）


def next_code(conn, entity: str, pattern: str, when: datetime | None = None) -> str:
    """按格式生成单号：{d}=yymmdd，{n:03}=当天流水。

    流水号按"数值"取最大再加一：流水超过位数（NCR 一天上千条 → NCR2611041000）后按字符串排序会把 999 排在 1000 前面，
    以前因此一直生成同一个号、插入撞唯一约束丢数据。生成后再查一次库，已存在就往后顺延（数据时钟回退、手工录入的号都不会撞）。
    另外记住本进程发出去的最大流水号（加锁）：两个并发事务（接口线程 + 采集）都还没提交时也不会拿到同一个号。"""
    if conn.dialect.name == 'postgresql':
        # 多进程 / 多实例：同一实体同一前缀的取号在事务内串行（事务结束才释放，后来的事务等前一个提交后再取最大值）。
        # 必须在进程锁外面拿：否则"等咨询锁的线程"占着进程锁，持有咨询锁的事务再取号就死锁了。同一连接重复加锁可重入。
        when = when or clock.now()
        prefix = pattern.split('{n')[0].format(d=when.strftime('%y%m%d'))
        conn.execute(sa.text('SELECT pg_advisory_xact_lock(hashtext(:k))'), {'k': f'code:{entity}:{prefix}'})
    with _code_lock:
        code, key, n = _next_code(conn, entity, pattern, when)
        _code_issued[key] = n
        return code


def _next_code(conn, entity, pattern, when):
    when = when or clock.now()
    d = when.strftime('%y%m%d')
    prefix = pattern.split('{n')[0].format(d=d)
    tail = pattern[len(pattern.split('{n')[0]):]
    suffix = tail[tail.index('}') + 1:] if '}' in tail else ''          # 流水号后面的固定部分（目前的格式都没有）
    t = TABLES[entity]
    like = prefix.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
    # 同前缀里最长的号流水最大：先按长度、再按字符串倒序取一批，挑出"前缀 + 纯数字"的
    cand = conn.execute(sa.select(t.c.code).where(t.c.code.like(like, escape='\\'))
                        .order_by(sa.func.length(t.c.code).desc(), t.c.code.desc()).limit(50)).scalars().all()
    num = re.compile(re.escape(prefix) + r'(\d+)' + re.escape(suffix) + '$')
    nums = [int(m.group(1)) for m in (num.match(x or '') for x in cand) if m]
    if not nums and len(cand) == 50:            # 前 50 个都是带别的尾巴的号：退回全量扫描
        nums = [int(m.group(1)) for m in (num.match(x or '') for x in conn.execute(sa.select(t.c.code).where(t.c.code.like(like, escape='\\'))).scalars()) if m]
    key = (entity, prefix + '\0' + suffix)
    n = max(max(nums) + 1 if nums else 1, _code_issued.get(key, 0) + 1)
    for _ in range(1000):
        code = pattern.format(d=d, n=n)
        if conn.execute(sa.select(t.c.id).where(t.c.code == code).limit(1)).first() is None:
            return code, key, n
        n += 1
    return code, key, n


CODE_HOOK = None          # fn(conn, 实体, 行) -> 单号 | None：配置了编码规则的单据按规则出号（smartmom/cfgcenter）


def who() -> str:
    """当前操作人的账号：请求里登录的用户 / API 密钥、智能体和导入所代表的用户；没有人（采集、定时任务、启动初始化）记 system。
    写进每张业务表的 created_by / updated_by，和审计日志的“操作人”是同一个值。"""
    from . import context
    u = context.actor()
    return str((u or {}).get('username') or 'system')[:80]


def stamp(entity: str, data: dict, create: bool):
    """写创建人 / 修改人（STAMP_BY）。不是这个实体业务字段的列由系统维护：新增时两列都是当前账号，修改时只改 updated_by、created_by 不动——
    调用方传进来的值（复制单据时整行带过来的、外部系统同步来的）一律不用。是业务字段的（如停机计划的“登记人”）照用户填的，空着才补当前账号。"""
    t = TABLES.get(entity)
    if t is None or not any(k in t.c for k in STAMP_BY):
        return
    names = {f.name for f in BY_NAME[entity].fields}
    w = who()
    for k in STAMP_BY:
        if k not in t.c:
            continue
        if k in names:
            if create and not data.get(k):
                data[k] = w
        elif create or k == 'updated_by':
            data[k] = w
        else:
            data.pop(k, None)


def insert(conn, entity: str, row: dict, raw=False) -> int:
    e, t = BY_NAME[entity], TABLES[entity]
    row = _i18n.seed_row(row)
    data = row if raw else coerce(entity, row)
    for f in e.fields:
        if f.auto and not data.get(f.name):
            data[f.name] = ((CODE_HOOK(conn, entity, data) if CODE_HOOK is not None and f.name == 'code' else None)   # 业务配置中心 › 编码规则
                            or next_code(conn, entity, f.auto))
        if f.name not in data and f.default is not None:
            data[f.name] = f.default
    now = clock.now()
    data.setdefault('created_at', now)
    data['updated_at'] = now
    stamp(entity, data, create=True)
    xt = data.pop('ext', None)  # M3 insert：自定义字段不在表定义里，单独写 ext 列
    rid = conn.execute(t.insert().values(**data)).inserted_primary_key[0]
    if xt and EXT_WRITE is not None:
        EXT_WRITE(conn, entity, rid, xt)
        data = {**data, **xt}
    _audit(conn, 'create', entity, rid, None, data)
    return rid


def insert_safe(conn, entity: str, row: dict, raw=False) -> int:
    """界面新增用：PostgreSQL 上插入时撞了唯一约束，先看是不是自增序列落后（撞的是主键）——是就推上序列再插一次。
    插入包在保存点里，失败不会弄坏整个事务。别的唯一冲突（真的编码重复）照常抛出。SQLite 不会有这个问题，直接插。"""
    if conn.dialect.name != 'postgresql':
        return insert(conn, entity, row, raw)
    for attempt in (0, 1):
        try:
            with conn.begin_nested():
                return insert(conn, entity, dict(row), raw)
        except sa.exc.IntegrityError as ex:
            if attempt or getattr(ex.orig, 'sqlstate', None) != '23505' or not fix_seq(conn, TABLES[entity].name):
                raise
    raise AssertionError('unreachable')


def update(conn, entity: str, rid: int, row: dict, raw=False):
    t = TABLES[entity]
    row = _i18n.seed_row(row)
    data = row if raw else coerce(entity, row)
    before = get(conn, entity, rid) if _audit_on() else None
    data['updated_at'] = clock.now()
    stamp(entity, data, create=False)
    xt = data.pop('ext', None)  # M3 update：自定义字段只改传进来的键
    conn.execute(t.update().where(t.c.id == rid).values(**data))
    if xt and EXT_WRITE is not None:
        old = EXT_WRITE(conn, entity, rid, xt)
        if before is not None:
            before, data = {**before, **{k: old.get(k) for k in xt}}, {**data, **xt}
    if before is not None:
        _audit(conn, 'update', entity, rid, before, data)


def delete(conn, entity: str, rid: int):
    """删除一条（自动审计改前内容）。"""
    t = TABLES[entity]
    before = get(conn, entity, rid) if _audit_on() else None
    conn.execute(t.delete().where(t.c.id == rid))
    if before is not None:
        _audit(conn, 'delete', entity, rid, before, None)


def _audit_on():
    from . import audit
    return audit.auto_enabled()


def _audit(conn, op, entity, rid, before, after):
    from . import audit
    audit.record(conn, op, entity, rid, before, after)


def get(conn, entity: str, rid=None, **where) -> dict | None:
    t = TABLES[entity]
    q = sa.select(t)
    if rid is not None:
        q = q.where(t.c.id == rid)
    for k, v in _i18n.seed_row(where).items():
        q = q.where(t.c[k] == v)
    r = conn.execute(q.limit(1)).mappings().first()
    return dict(r) if r else None


def rows(conn, entity: str, *conds, order=None, limit=None, **where) -> list[dict]:
    t = TABLES[entity]
    q = sa.select(t)
    for c in conds:
        q = q.where(c)
    for k, v in _i18n.seed_row(where).items():
        q = q.where(t.c[k] == v)
    if order is not None:
        q = q.order_by(*order) if isinstance(order, (tuple, list)) else q.order_by(order)
    if limit:
        q = q.limit(limit)
    return [dict(r) for r in conn.execute(q).mappings()]


def setting(conn, key, default=None):
    r = get(conn, 'setting', key=key)
    return r['value'] if r else default


def set_setting(conn, key, value, remark=''):
    r = get(conn, 'setting', key=key)
    if r:
        update(conn, 'setting', r['id'], {'value': str(value)}, raw=True)
    else:
        insert(conn, 'setting', {'key': key, 'value': str(value), 'remark': remark}, raw=True)


def jsonable(v):
    if isinstance(v, datetime):
        return v.strftime('%Y-%m-%d %H:%M:%S')
    if isinstance(v, date):
        return v.isoformat()
    return v


def day_range(d: date | str | None = None):
    if d is None:
        d = clock.now().date()
    if isinstance(d, str):
        d = parse_dt(d).date()
    s = datetime(d.year, d.month, d.day)
    return s, s + timedelta(days=1)
