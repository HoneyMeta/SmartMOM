"""2.0.2 修复回归测试（设置里写了、但以前不生效的几项）：不需要启动服务、不需要大模型。

    python tests/fix202_check.py

A 停用的班次不参与排产（日历的班次清单里写了也不排）
B 排班计划的班次顺序认全角逗号、顿号，保存时检查编码
C 账号角色串认全角逗号、顿号
D 告警人员的“接收安灯类型”和“通信渠道”在安灯路由里生效
"""
import json
import os
import sys
import tempfile
import threading
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix='hm_fix202_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ['MOM_LANG'] = 'zh'
URL = 'sqlite:///' + os.path.join(TMP, 'mes.db').replace('\\', '/')

from fastapi import HTTPException  # noqa: E402

from smartmom import db, seed  # noqa: E402

results = []


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, str(detail)[:300])


def tx_raises(fn, code=400):
    """在自己的事务里跑 fn(c)；抛 HTTPException 时整个事务回滚。返回 (是否按预期报错, 原因)。"""
    try:
        with db.engine.begin() as c:
            fn(c)
    except HTTPException as ex:
        return ex.status_code == code, ex.detail
    return False, 'no error'


def raises(fn, code=400):
    try:
        fn()
    except HTTPException as ex:
        return ex.status_code == code, ex.detail
    return False, 'no error'


db.init(URL)
from smartmom.app import build_app  # noqa: E402
APP = build_app()
from smartmom import auth, crud  # noqa: E402

with db.engine.begin() as c:
    seed.ensure_users(c, only_admin=True)
    ADMIN = dict(db.get(c, 'sys_user', username='admin'))
ADMIN.update({'role': 'admin', 'role_list': ['admin']})

# ── A 停用的班次不参与排产 ──
from smartmom.mdm import calendar as mcal  # noqa: E402
from smartmom.services import scheduling  # noqa: E402
with db.engine.begin() as c:
    db.insert(c, 'shift', {'code': 'S1', 'name': '早班', 'start': '06:00', 'end': '14:00', 'active': True, 'break_min': 0}, raw=True)
    db.insert(c, 'shift', {'code': 'S2', 'name': '中班', 'start': '14:00', 'end': '22:00', 'active': False, 'break_min': 0}, raw=True)
    db.insert(c, 'factory_calendar', {'code': 'CAL-A', 'name': '默认日历', 'workdays': '1,2,3,4,5,6,7', 'shifts': 'S1,S2', 'is_default': True}, raw=True)
mcal.invalidate()
with db.engine.connect() as c:
    cal_codes = {w[2] for w in (mcal.windows(c, datetime.now(), 3) or [])}
    sch_codes = {w[2] for w in scheduling.load_context(c, datetime.now())['windows']}
ok('A1 日历的班次清单写了停用的班次：日历本身照样给出它的时段', {'S1', 'S2'} <= cal_codes, cal_codes)
ok('A2 排产去掉停用班次的时段，启用的照排', 'S1' in sch_codes and 'S2' not in sch_codes, sch_codes)

# ── B 排班计划班次顺序 ──
from smartmom.mes_ext import roster  # noqa: E402
with db.engine.begin() as c:
    db.insert(c, 'shift', {'code': 'D', 'name': '白班', 'start': '08:00', 'end': '16:00', 'active': True, 'break_min': 0}, raw=True)
    db.insert(c, 'shift', {'code': 'N', 'name': '夜班', 'start': '20:00', 'end': '04:00', 'active': True, 'break_min': 0}, raw=True)
    sp = db.insert(c, 'shift_plan', {'code': 'PB1', 'name': '排班', 'start_date': date(2027, 3, 1), 'end_date': date(2027, 3, 31), 'shift_order': 'N、D'}, raw=True)
    roster._plan_saved(c, sp, ADMIN, 'update')
    order = [s['code'] for s in roster._shifts(c, db.get(c, 'shift_plan', sp))]
rr, det = tx_raises(lambda c: (db.update(c, 'shift_plan', sp, {'shift_order': 'D，X9'}, raw=True), roster._plan_saved(c, sp, ADMIN, 'update')))
ok('B1 班次顺序认顿号 / 全角逗号；编码不存在保存报错', order == ['N', 'D'] and roster.order_codes('A，B、C,D') == ['A', 'B', 'C', 'D'] and rr and 'X9' in str(det), (order, det))

# ── C 角色串 ──
with db.engine.begin() as c:
    db.insert(c, 'sys_user', {'username': 'u20', 'name': '二十', 'roles': 'qc，admin、leader', 'password_hash': auth.hash_pw('x' * 10), 'active': True}, raw=True)
u20 = auth.user_by_name('u20')
ok('C1 账号角色串认全角逗号、顿号', auth.split_roles('qc，leader、admin, x') == ['qc', 'leader', 'admin', 'x'] and u20['role_list'] == ['qc', 'admin', 'leader'],
   u20['role_list'])
from smartmom.sysadmin import security  # noqa: E402
with db.engine.connect() as c:
    needs = seed.needs_admin(c)
ok('C2 角色判断都走同一个拆分（安全策略按角色、是否已有管理员）', security._roles_of({'roles': 'qc、leader'}) == {'qc', 'leader'} and not needs, needs)

# ── D 告警人员的接收类型和渠道 ──
from smartmom.mes_ext import andon_route  # noqa: E402
with db.engine.begin() as c:
    emp = db.insert(c, 'employee', {'code': 'E1', 'name': '张三'}, raw=True)
    grp = db.insert(c, 'contact_group', {'name': '设备组'}, raw=True)
    db.insert(c, 'contact_member', {'group': grp, 'employee': emp, 'seq': 1}, raw=True)
    db.insert(c, 'alert_person', {'employee': emp, 'channels': 'sms', 'atypes': 'quality', 'enabled': True}, raw=True)
    rt = db.insert(c, 'andon_route', {'name': 'R1', 'enabled': True}, raw=True)
    a1 = db.insert(c, 'andon', {'code': 'AD1', 'atype': 'equipment', 'description': '停机', 'status': 'open', 'raised_at': db.clock.now()}, raw=True)
    a2 = db.insert(c, 'andon', {'code': 'AD2', 'atype': 'quality', 'description': '尺寸', 'status': 'open', 'raised_at': db.clock.now()}, raw=True)
    step = {'group': grp, 'roles': '', 'channels': 'inbox,voice'}
    n_eq = andon_route.send_step(c, db.get(c, 'andon', a1), db.get(c, 'andon_route', rt), 1, 1, step, 0)
    n_q = andon_route.send_step(c, db.get(c, 'andon', a2), db.get(c, 'andon_route', rt), 1, 1, step, 0)
    chs = [x['channel'] for x in db.rows(c, 'andon_notify', andon=a2)]
ok('D1 告警人员“接收安灯类型”：别的类型不发给他', n_eq == 0, n_eq)
ok('D2 告警人员列了外部渠道：路由的外部渠道只走他列的（voice 不发，站内照发）', n_q == 1 and chs == ['inbox'], (n_q, chs))

n = sum(1 for _, x in results if x)
print(f'\n{n}/{len(results)} passed')
sys.exit(0 if n == len(results) else 1)
