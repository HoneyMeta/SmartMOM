"""计划管理覆盖的演示数据（只在演示库、只补一次）：例外规则、预测冲销、成品主生产计划（一张确认并下达前两周、一张草稿）、
计划模拟（基准 + 加班方案）、下推 MRP（供需明细 / 平衡表 / 例外）、产能负荷、产能可承诺试算、主计划变更草稿、确认锁定一张计划订单。"""
from datetime import timedelta

from .. import crud, db
from ..i18n import _tr
from ..schema import TABLES
from . import capacity, common as K, mps as MPS, mrpx

U = {'username': 'admin', 'name': _tr('系统管理员'), 'role': 'admin', 'role_list': ['admin']}


def _act(c, ent, rid, name, body=None):
    return crud.ACTIONS[(ent, name)](c, db.get(c, ent, rid), body or {}, U)


def run(c):
    mats = {m['code']: m for m in db.rows(c, 'material')}
    if 'SGH-450' not in mats:
        return
    mrpx.register()
    mrpx.seed_rules(c)
    mrpx.consume(c)
    fg = [mats[k] for k in ('SGH-450', 'SGH-520') if k in mats]
    ids = []
    for m in fg:
        rid = db.insert(c, 'mps', {'material': m['id'], 'start': K.monday(K.today()), 'source': 'make', 'priority': 'high' if m['code'] == 'SGH-450' else 'mid',
                                   'abc': 'A' if m['code'] == 'SGH-450' else 'B'})
        MPS.calc(c, rid)
        ids.append(rid)
    if not ids:
        return
    m1 = db.get(c, 'mps', ids[0])
    if (m1['plan_qty'] or 0) <= 0:          # 演示库订单少时给前四周排一点量，保证有东西看
        for x in K.lines(c, 'mps_line', 'mps', m1['id'])[:4]:
            db.update(c, 'mps_line', x['id'], {'plan_qty': 120, 'manual': True, 'open_qty': 120}, raw=True)
        MPS.calc(c, m1['id'])
    sid = _act(c, 'mps', m1['id'], 'simulate')['id']
    _act(c, 'pl_sim', sid, 'copy', {'adjust': 'overtime', 'ot_hours': 10})
    _act(c, 'mps', m1['id'], 'confirm')
    rel = db.insert(c, 'pl_release', {'mps': m1['id']})
    r = db.get(c, 'pl_release', rel)
    ls = [x for x in K.lines(c, 'mps_line', 'mps', m1['id']) if (x['open_qty'] or 0) > 0]
    if ls:
        db.update(c, 'pl_release', rel, {'week_from': ls[0]['week'], 'week_to': ls[min(1, len(ls) - 1)]['week'], 'freeze_weeks': 1}, raw=True)
        MPS.do_release(c, db.get(c, 'pl_release', rel), U)
    _act(c, 'mps', m1['id'], 'to_mrp')
    capacity.recalc(c)
    mrpx.scan(c)
    st = TABLES['mrp_suggestion']
    sg = db.rows(c, 'mrp_suggestion', st.c.kind == 'make', st.c.status == 'new', limit=1)
    if sg:
        _act(c, 'mrp_suggestion', sg[0]['id'], 'firm')
    cust = db.rows(c, 'customer', limit=1)
    cid = db.insert(c, 'pl_ctp', {'inquiry_no': 'RFQ-2611-08', 'customer': cust[0]['id'] if cust else None, 'material': fg[0]['id'], 'qty': 600,
                                  'want_date': K.today() + timedelta(days=12), 'priority': 'high'})
    capacity.ctp_calc(c, db.get(c, 'pl_ctp', cid))
    lines = K.lines(c, 'mps_line', 'mps', m1['id'])
    if len(lines) > 3:
        x = lines[3]
        db.insert(c, 'mps_change', {'mps': m1['id'], 'line': x['id'], 'week': x['week'], 'old_qty': x['plan_qty'], 'new_qty': (x['plan_qty'] or 0) + 60,
                                    'reason': _tr('客户追加订单，第 4 周加产 60 件'), 'applicant': _tr('计划员')})
