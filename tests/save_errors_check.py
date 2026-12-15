"""Save errors name the field and the value; PostgreSQL id sequences that are behind the data are moved forward.

    python tests/save_errors_check.py                 # SQLite
    python tests/save_errors_check.py --db pg         # PostgreSQL: FC_PG=postgresql+psycopg://user:password@host:port (the user must be able to create databases)

1 integrity_msg: one message per kind of constraint (PostgreSQL SQLSTATE + detail, SQLite error text)
2 create / update through the generic API: a real duplicate says which field; a table without unique fields never says "duplicate code"
3 PostgreSQL only: rows imported with their ids leave the sequence behind → create retries once and succeeds; db.init() aligns all sequences
"""
import json
import os
import sys
import tempfile

sys.stdout.reconfigure(encoding='utf-8')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix='mom_save_')
os.environ['MOM_DATA'] = TMP
os.environ['MOM_LANG'] = 'zh'
PG = '--db' in sys.argv and sys.argv[sys.argv.index('--db') + 1] == 'pg'

import sqlalchemy as sa  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from smartmom import db, seed  # noqa: E402

results = []


def ok(name, cond, detail=''):
    results.append(bool(cond))
    print(('PASS ' if cond else 'FAIL ') + name, '' if cond else str(detail)[:300])


def raises(fn, code=400):
    try:
        fn()
    except HTTPException as ex:
        return ex.status_code == code, ex.detail
    return False, 'no error'


adm = dbname = None
if PG:
    base = (os.environ.get('FC_PG') or '').rstrip('/')
    if not base:
        sys.exit('FC_PG=postgresql+psycopg://user:password@host:port is needed')
    dbname = f'save_errors_{os.getpid()}'
    adm = sa.create_engine(base + '/postgres', isolation_level='AUTOCOMMIT')
    with adm.connect() as c:
        c.execute(sa.text(f'CREATE DATABASE "{dbname}"'))
    URL = f'{base}/{dbname}'
else:
    URL = 'sqlite:///' + os.path.join(TMP, 'mes.db').replace('\\', '/')
db.init(URL)
from smartmom.app import build_app  # noqa: E402
APP = build_app()
from smartmom import crud  # noqa: E402

with db.engine.begin() as c:
    seed.ensure_users(c, only_admin=True)
    ADMIN = dict(db.get(c, 'sys_user', username='admin'))
ADMIN.update({'role': 'admin', 'role_list': ['admin']})
print('DB:', db.engine.dialect.name)


# ---------- 1 ----------
class _Diag:
    def __init__(self, **k):
        self.__dict__.update({'message_detail': None, 'column_name': None, 'constraint_name': None, **k})


class _Orig(Exception):
    def __init__(self, state, **k):
        super().__init__('x')
        self.sqlstate, self.diag = state, _Diag(**k)


class _Ex(Exception):
    def __init__(self, orig):
        super().__init__(str(orig))
        self.orig = orig


M = crud.integrity_msg
cases = [
    (M('insp_item', _Ex(_Orig('23505', message_detail='Key (id)=(10) already exists.'))), '自动编号'),
    (M('insp_template', _Ex(_Orig('23505', message_detail='Key (code)=(T-1) already exists.'))), '编码重复：T-1'),
    (M('insp_template', _Ex(_Orig('23505', message_detail='键值"(code)=(T-1)" 已经存在'))), '编码重复：T-1'),
    (M('insp_template', _Ex(_Orig('23502', column_name='name'))), '请填写名称'),
    (M('insp_item', _Ex(_Orig('23503', message_detail='Key (template)=(999) is not present in table "insp_template".'))), '模板选的记录不存在'),
    (M('insp_item', _Ex(_Orig('23514', constraint_name='ck'))), '有字段的值不符合要求'),
    (M('insp_item', _Ex(_Orig('40001'))), '保存没成功'),
    (M('insp_template', _Ex(Exception('UNIQUE constraint failed: insp_template.code'))), '编码重复'),
    (M('insp_template', _Ex(Exception('NOT NULL constraint failed: insp_template.name'))), '请填写名称'),
]
bad = [(got, want) for got, want in cases if want not in str(got)]
ok('1a 按约束类型分开提示（主键 / 唯一字段带值 / 必填 / 引用 / 检查 / 其他）', not bad, bad)
d = json.load(open(os.path.join(ROOT, 'smartmom', 'locale', 'en.json'), encoding='utf-8'))
need = ['保存没成功：自动编号和已有数据冲突，请再保存一次', '{label}重复：{v}', '{label}重复', '有必填的字段没填', '{label}选的记录不存在',
        '引用的记录不存在', '有字段的值不符合要求', '保存没成功：{e}']
ok('1b 英文提示齐全', all(d.get(k) for k in need), [k for k in need if not d.get(k)])

# ---------- 2 ----------
tid = crud.create('insp_template', {'code': 'T-SE-A', 'name': '尺寸检验'}, user=ADMIN)['id']
rr, det = raises(lambda: crud.create('insp_template', {'code': 'T-SE-A', 'name': '重复'}, user=ADMIN))
ok('2a 新增：编码重复写明字段' + ('和值' if PG else ''), rr and str(det).startswith('编码重复') and (not PG or det == '编码重复：T-SE-A'), det)
t2 = crud.create('insp_template', {'code': 'T-SE-B', 'name': '另一个'}, user=ADMIN)['id']
rr, det = raises(lambda: crud.update_('insp_template', t2, {'code': 'T-SE-A'}, user=ADMIN))
ok('2b 编辑成已有的编码：同样写明', rr and str(det).startswith('编码重复'), det)
rr, det = raises(lambda: crud.create('sys_user', {'username': 'admin', 'name': 'x'}, user=ADMIN))
ok('2c 唯一字段不叫编码时用它自己的名字（账号）', rr and str(det).startswith('账号重复'), det)
crud.create('insp_item', {'template': tid, 'seq': 10, 'name': '外径'}, user=ADMIN)
ok('2d 没有唯一字段的表：同一顺序号再加一条照常保存', crud.create('insp_item', {'template': tid, 'seq': 10, 'name': '外径（复检）'}, user=ADMIN).get('id'))

# ---------- 3 ----------
if PG:
    def lag(table, n, cols, row):
        """Insert n rows with explicit ids, as a database tool does: the sequence stays where it was."""
        with db.engine.begin() as c:
            mx = c.execute(sa.text(f'SELECT coalesce(max(id), 0) FROM {table}')).scalar()
            for i in range(1, n + 1):
                c.execute(sa.text(f"INSERT INTO {table} (id, {', '.join(cols)}, created_at, updated_at) VALUES (:id, {', '.join(':' + x for x in cols)}, now(), now())"),
                          {'id': mx + i, **row(mx + i)})
            return mx + n

    def seq_next(table):
        with db.engine.connect() as c:
            s = c.execute(sa.text("SELECT pg_get_serial_sequence(:t, 'id')"), {'t': table}).scalar()
            return c.execute(sa.text(f'SELECT CASE WHEN is_called THEN last_value + 1 ELSE last_value END FROM {s}')).scalar()

    top = lag('insp_item', 3, ['template', 'seq', 'name'], lambda i: {'template': tid, 'seq': i, 'name': f'imported {i}'})
    ok('3a 序列落后（导入 3 行带 id）', seq_next('insp_item') <= top, (seq_next('insp_item'), top))
    r = crud.create('insp_item', {'template': tid, 'seq': 10, 'name': '新增'}, user=ADMIN)
    ok('3b 新增一次就成功，id 在已有之后', r['id'] > top, r)
    with db.engine.connect() as c:
        n = c.execute(sa.text('SELECT count(*) FROM insp_item WHERE template = :t'), {'t': tid}).scalar()
    ok('3c 重试没有多插', n == 6, n)
    top = lag('insp_template', 2, ['code', 'name'], lambda i: {'code': f'IMP-{i}', 'name': f'imported {i}'})
    db.engine.dispose()
    db.init(URL)
    ok('3d 启动时对齐：下一个 id = 最大 id + 1', seq_next('insp_template') == top + 1, (seq_next('insp_template'), top))
    ok('3e 再对齐一次什么都不动（不往回拨）', db.align_sequences() == [] and seq_next('insp_template') == top + 1)
    ok('3f 对齐后新增直接成功', crud.create('insp_template', {'code': 'T-SE-C', 'name': '对齐后'}, user=ADMIN)['id'] == top + 1)
    with db.engine.begin() as c:
        ok('3g 不落后时 fix_seq 返回 False', db.fix_seq(c, 'insp_template') is False)
    db.engine.dispose()
    with adm.connect() as c:
        c.execute(sa.text(f'DROP DATABASE "{dbname}" WITH (FORCE)'))
else:
    ok('3a SQLite：序列对齐不做事', db.align_sequences() == [])

print(f'\n{sum(results)}/{len(results)} passed')
sys.exit(0 if all(results) else 1)
