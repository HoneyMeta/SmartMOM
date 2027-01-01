"""Entry of inspection values: nothing is filled in beforehand, what is left open stays open, a first article needs every item.
Run directly with python tests/insp_values_check.py. Its own SQLite database (or MOM_DB_URL), no service needed.
"""
import os
import sys
import tempfile
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
tmp = tempfile.mkdtemp(prefix='hm_insp_values_')
os.environ.update(MOM_DATA=tmp, HM_DATA=tmp, MOM_LANG='zh', MOM_DATA_CLOCK='wall')

from fastapi import HTTPException  # noqa: E402

from smartmom import auth, db, seed  # noqa: E402

db.init(os.environ.get('MOM_DB_URL') or 'sqlite:///' + os.path.join(tmp, 'mes.db').replace(os.sep, '/'))      # MOM_DB_URL: an empty PostgreSQL database
from smartmom.app import build_app  # noqa: E402

build_app()
from smartmom import crud  # noqa: E402
from smartmom.schema import TABLES  # noqa: E402
from smartmom.services import gates, quality  # noqa: E402

with db.engine.begin() as c0:
    seed.ensure_users(c0, only_admin=True)
ADMIN = auth.user_by_name('admin')
bad, n = [], 0


def ok(name, cond, info=''):
    global n
    n += 1
    print(('PASS ' if cond else 'FAIL ') + name + ('' if cond else '  ' + str(info)[:500]))
    if not cond:
        bad.append(name)


def ins(ent, **v):
    with db.engine.begin() as c:
        return db.insert(c, ent, v, raw=True)


def upd(ent, rid, **v):
    with db.engine.begin() as c:
        db.update(c, ent, rid, v, raw=True)


def one(ent, rid):
    with db.engine.connect() as c:
        return db.get(c, ent, rid)


def refused(fn):
    try:
        fn()
    except HTTPException as ex:
        return ex.status_code, str(ex.detail)
    return 200, ''


P1 = ins('process', code='DIE', name='压铸')
M1 = ins('material', code='M1', name='M1')
T1 = ins('insp_template', code='T1', name='压铸巡检', itype='IPQC', process=P1)
I1 = ins('insp_item', template=T1, seq=1, name='外观', std='表面无裂纹、冷隔、缺料')
I2 = ins('insp_item', template=T1, seq=2, name='尺寸', char='D1', std='3.40±0.08', lo=3.32, hi=3.48)
W1 = ins('work_order', code='WO1', product=M1, qty=8000, status='in_progress')
A1 = ins('wo_op', work_order=W1, seq=10, process=P1, station_group='DIE-01', qty_plan=8000, status='running', act_start=datetime(2026, 11, 3, 8))
rid = ins('insp_record', template=T1, itype='IPQC', work_order=W1, qty_sample=1, result='pending')
G = ins('insp_group', code='G1', name='IPQC', gtype='IPQC', scope='IPQC', rule='none', status='active')
upd('insp_record', rid, task='todo', group=G)


def put(vals, i=rid):
    res = quality.save_values(i, {'values': vals}, ADMIN)
    with db.engine.connect() as c:
        return res, {v['item']: v for v in db.rows(c, 'insp_value', record=i)}, db.get(c, 'insp_record', i)


res, v, r = put([{'item': I1, 'value': None, 'ok': None}, {'item': I2, 'value': 3.41, 'ok': None}])
ok('1.1 one item left open: saved, the inspection stays pending', res == {'ok': True, 'record': 'pending', 'left': 1} and r['result'] == 'pending' and r['task'] == 'todo' and list(v) == [I2], (res, v, r))
res, v, r = put([{'item': I1, 'value': None, 'ok': True}, {'item': I2, 'value': 3.41, 'ok': None}])
ok('1.2 everything filled in: judged, the task is done', res['record'] == 'OK' and res['left'] == 0 and r['task'] == 'done', (res, r))
ok('1.3 the text of the standard is the text result', v[I1]['text'] == '表面无裂纹、冷隔、缺料' and v[I1]['ok'] is True and v[I2]['text'] is None and v[I2]['ok'] is True, v)
res, v, r = put([{'item': I1, 'ok': False}, {'item': I2, 'value': None}])
ok('1.4 not OK decides at once', res == {'ok': True, 'record': 'NG', 'left': 1} and v[I1]['ok'] is False and v[I1]['text'], (res, v))
res, v, r = put([{'item': I1, 'ok': True, 'text': '有轻微流痕，可接受'}, {'item': I2, 'value': None, 'ok': True}])
ok('1.5 a text of its own is kept; a size without a number is not OK by itself', v[I1]['text'] == '有轻微流痕，可接受' and res['record'] == 'pending' and res['left'] == 1 and r['task'] == 'claimed', (res, v, r))
res, v, r = put([{'item': I1}, {'item': I2, 'value': ''}])
ok('1.6 nothing filled in: no empty rows', v == {} and res['record'] == 'pending' and res['left'] == 2, (res, v))
res, v, r = put([{'item': I1, 'ok': True}, {'item': I2, 'value': 9.9}])
ok('1.7 out of the limits', res['record'] == 'NG' and v[I2]['ok'] is False, res)

kids = [x['item'] for x in crud.get_('insp_record', rid, ADMIN)['children']['insp_value']]
ok('1.8 the values are listed in the order of the template', kids == [I1, I2], kids)

# first article: every item, or no release
ins('insp_item', template=ins('insp_template', code='TF', name='首检', itype='FAI', process=P1), seq=1, name='外观', std='无缺料')
FT = db.engine.connect().execute(TABLES['insp_template'].select().where(TABLES['insp_template'].c.code == 'TF')).mappings().first()['id']
F2 = ins('insp_item', template=FT, seq=2, name='孔径', std='2.78-2.85', lo=2.78, hi=2.85)
with db.engine.begin() as c0:
    F1 = db.get(c0, 'insp_item', template=FT, name='外观')['id']
    fid = gates.request_fai(c0, db.get(c0, 'wo_op', A1), ADMIN)
f = one('first_article', fid)
s, d = refused(lambda: gates.fai_inspect(fid, {'values': [{'item': F1, 'ok': None}, {'item': F2, 'value': 2.8}]}, ADMIN))
ok('1.9 an item left open: refused with its name, nothing stored', s == 400 and '外观' in d and '孔径' not in d and one('first_article', fid)['status'] == 'pending', (s, d))
s, d = refused(lambda: gates.fai_inspect(fid, {'values': [{'item': F1, 'ok': True}, {'item': F2, 'value': None, 'ok': True}]}, ADMIN))
ok('1.10 the same for a size', s == 400 and '孔径' in d, (s, d))
x = gates.fai_inspect(fid, {'values': [{'item': F1, 'ok': False}, {'item': F2, 'value': 2.8}]}, ADMIN)
with db.engine.connect() as c0:
    t = db.get(c0, 'insp_value', record=f['record'], item=F1)
ok('1.11 not OK: not released, the standard is the text result', x['status'] == 'rejected' and t['text'] == '无缺料', (x, t))
print(f'{n - len(bad)} / {n} passed')
sys.exit(1 if bad else 0)
