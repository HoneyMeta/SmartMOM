"""2.0.2 修复回归测试（设置里写了、但以前不生效的几项）：不需要启动服务、不需要大模型。

    python tests/fix202_check.py

A 停用的班次不参与排产（日历的班次清单里写了也不排）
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

n = sum(1 for _, x in results if x)
print(f'\n{n}/{len(results)} passed')
sys.exit(0 if n == len(results) else 1)
