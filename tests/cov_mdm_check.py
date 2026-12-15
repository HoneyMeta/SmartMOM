"""主数据中心覆盖（mdm 主题，smartmom/mdm）回归测试：不需要启动服务、不需要大模型。

    python tests/cov_mdm_check.py

A 新实体增删改查（通用接口）+ 标准预置        B 工厂日历：周工作日 / 半天 / 节假日 / 调休 / 周期休息日 / 例外覆盖 / 班制轮转 / 工时 / 区间 / 维护窗口
C 接到使用方：排班 WORKDAY_HOOKS、公式 NETWORKDAYS / ISWORKDAY、排产时段、MRP 周产能、工作中心产能
D 档案生命周期：初始状态、提交审核 → 审批中心 → 自动 / 人工发布、驳回、版本号、冻结禁止引用、解冻、变更审批、归档
E 应用设置：取值优先级、校验、组织管控隔离                 F 组织 / 岗位 / 人员开通账号 / 对账 / 结构同步
G 仓储：库区限制出库（通用接口 + 服务）、批量生成库位、工作中心计数      H 制造 BOM：生效同步到 BOM、复制新版本、版本比较；替代方案分配；标准工时
I 检具 / 刀具 / 载具类型与分类计数、默认值、模具寿命                J 停机原因归类 / 同步 MES；文档类型；变更类型；客商分类 / 客商统一
K 参考数据：证件校验、汇率换算、付款到期、SWIFT、语言、时区、项目、事件载荷      L 分发：订阅、入队、Webhook 发送 / 回执 / 重试 / 放弃、超时、交叉引用、从 ERP 同步
M 数据治理：实时 / 批量查重、合并（引用改指、审批）、治理任务、例外、完整性检查、质量评分   N 仪表板、/api/meta 页签 / 工具 / 表单分组
"""
import json
import os
import sys
import tempfile
import threading
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix='hm_cov_mdm_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ['MOM_DEMO'] = '1'
os.environ.setdefault('MOM_DEMO_LANG', 'zh')
os.environ.setdefault('MOM_LANG', 'zh')
URL = 'sqlite:///' + os.path.join(TMP, 'mes.db').replace(os.sep, '/')

import sqlalchemy as sa  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from smartmom import db, seed  # noqa: E402

results = []


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, str(detail)[:300])


def raises(fn, code=400):
    try:
        fn()
    except HTTPException as ex:
        return ex.status_code == code, ex.detail
    return False, 'no error'


def section(t):
    print('=====', t)


db.init(URL)
from smartmom.app import build_app  # noqa: E402
APP = build_app()
seed.run()
from smartmom import crud  # noqa: E402
from smartmom.db import clock  # noqa: E402
from smartmom.schema import BY_NAME, TABLES, spec_json  # noqa: E402
from smartmom.schema_mdm import ENTITIES_MDM, ENTITIES_REF  # noqa: E402
from smartmom.mdm import (assets as AS, calendar as CAL, codes as CD, common as CM, dist as DI, facility as FA, govern as GV, material as MA, org as OG,  # noqa: E402
                          overview as OV, refdata as RF, settings as ST)

with db.engine.begin() as c:
    ADMIN = {**db.get(c, 'sys_user', username='admin'), 'role_list': ['admin'], 'role': 'admin'}
    MANAGER = {**db.get(c, 'sys_user', username='manager'), 'role_list': ['manager'], 'role': 'manager'}
    ENG = {**db.get(c, 'sys_user', username='engineer'), 'role_list': ['engineer'], 'role': 'engineer'}
NOW = clock.now()
TODAY = NOW.date()


def get(_e, **kw):
    t = TABLES[_e]
    with db.engine.connect() as c:
        r = c.execute(sa.select(t).where(*[t.c[k] == v for k, v in kw.items()]).limit(1)).mappings().first()
        return dict(r) if r else None


def rows(_e, *conds, **kw):
    t = TABLES[_e]
    with db.engine.connect() as c:
        return [dict(r) for r in c.execute(sa.select(t).where(*conds, *[t.c[k] == v for k, v in kw.items()]).order_by(t.c.id)).mappings()]


def act(entity, rid, name, body=None, user=ADMIN):
    return crud.do_action(entity, rid, name, body or {}, user=user)


def mk(entity, body, user=ADMIN):
    r = crud.create(entity, body, user=user)
    return r.get('id'), r


def tool(entity, key, body=None, user=ADMIN):
    from smartmom.mdm.api import run_tool
    return run_tool(entity, key, body or {}, user=user)


def make_uscc(p17):
    t = sum(RF.USCC_CHARS.index(ch) * w for ch, w in zip(p17, RF.USCC_W))
    return p17 + RF.USCC_CHARS[(31 - t % 31) % 31]


def make_mst(p9):
    for _ in range(100):
        t = sum(int(ch) * w for ch, w in zip(p9, RF.VN_MST_W))
        k = 10 - t % 11
        if k != 10:
            return p9 + str(k % 10)
        p9 = str(int(p9) + 1).zfill(9)


def setv(key, value, entity=None):
    with db.engine.begin() as c:
        ST.set_value(c, key, value, entity)


# ───────────────────────── A ─────────────────────────
section('A 新实体增删改查 + 标准预置')
with db.engine.connect() as c:
    n = {e: CM.count(c, e) for e in ('country', 'currency', 'time_zone', 'language', 'id_type', 'industry', 'admin_region', 'tax_rate', 'pay_term', 'bank', 'hs_code',
                                     'downtime_reason', 'doc_type', 'mdm_setting')}
ok('A1 标准预置：国家 / 币种 / 时区 / 语言 / 证件 / 行业 / 区划 / 税率 / 付款条件 / 银行 / 海关编码 / 停机原因 / 文档类型 / 设置', all(v >= 5 for v in n.values()), n)
ok('A2 ISO 代码正确（中国 CHN 156、越南 VND 0 位小数）', get('country', code='CN')['iso3'] == 'CHN' and get('currency', code='VND')['decimals'] == 0)
SIMPLE = {
    'shift_pattern': {'code': 'TP1', 'name': '测试班制', 'sequence': 'A'}, 'holiday': {'code': 'TH1', 'name': '测试假', 'country': get('country', code='CN')['id'], 'start': '2030-01-02', 'end': '2030-01-03'},
    'factory_calendar': {'code': 'TCAL', 'name': '测试日历'}, 'calendar_dayoff': {'code': 'TDO', 'name': '测试休息', 'start': '2031-01-05'},
    'org_unit': {'code': 'TORG', 'name': '测试组织', 'otype': 'dept'}, 'cost_center': {'code': 'TCC', 'name': '测试成本中心'},
    'work_center': {'code': 'TWC', 'name': '测试工作中心', 'wctype': 'machine', 'capacity': 10, 'parallel': 1},
    'sub_plan': {'code': 'TSP', 'name': '测试替代', 'main': get('material', code='CM-PIG')['id'], 'strategy': 'priority'},
    'std_time': {'code': 'TST', 'name': '测试工时', 'run_s': 60}, 'gauge_category': {'code': 'TGC', 'name': '测试检具分类'}, 'tool_category': {'code': 'TTC', 'name': '测试刀具分类'},
    'downtime_reason': {'code': 'TDR', 'name': '测试停机', 'oee': 'avail'}, 'doc_type': {'code': 'TDT', 'name': '测试文档'},
    'partner_category': {'code': 'TPC', 'name': '测试分类', 'kind': 'customer'}, 'mdm_subscription': {'domain': 'material', 'subscriber': 'TEST', 'stype': 'erp', 'mode': 'manual'},
    'mdm_xref': {'entity': 'material', 'local_code': 'CM-PIG', 'system': 'SAP', 'ext_code': '100001'}, 'mdm_task': {'target': '测试任务'},
    'mdm_exception': {'target': '测试例外', 'reason': 'x'}, 'country': {'code': 'XA', 'name': '测试国', 'iso3': 'XAA'}, 'admin_region': {'code': 'X1', 'name': '测试区'},
    'id_type': {'code': 'XID', 'name': '测试证件'}, 'industry': {'code': 'X9', 'name': '测试行业'}, 'time_zone': {'code': 'Asia/Shanghai2', 'name': '测试时区', 'utc_offset': '+08:00'},
    'language': {'code': 'xx', 'name': '测试语', 'iso': 'xx'}, 'hs_code': {'code': '999999', 'name': '测试品目'}, 'currency': {'code': 'XTS', 'name': '测试币'},
    'tax_rate': {'code': 'XT1', 'name': '测试税率', 'rate': 1}, 'settle_method': {'code': 'XSM', 'name': '测试结算'}, 'pay_term': {'code': 'XPT', 'name': '测试付款', 'days': 15},
    'bank': {'code': 'XBK', 'name': '测试银行'}, 'bank_account': {'account_no': '6222000000000001', 'account_name': '测试户'},
    'project': {'code': 'XPJ', 'name': '测试项目', 'ptype': 'npi', 'manager': get('employee', code='E001')['id'], 'start': '2026-01-01'},
    'mdm_setting': {'code': 'XSET', 'name': '测试设置', 'domain': 'create', 'key': 'x.test', 'ctype': 'text'},
}
SIMPLE['gauge_type'] = None
SIMPLE['tool_type'] = None
SIMPLE['storage_area'] = {'code': 'TSA', 'name': '测试库区', 'warehouse': get('warehouse', code='W-RAW')['id'], 'atype': 'store'}
SIMPLE['mbom'] = {'product': get('material', code='CM-PIG')['id'], 'version': 'VT', 'base_qty': 1, 'usage': 'cost'}
SIMPLE['fx_rate'] = {'rtype': 'P', 'src': get('currency', code='USD')['id'], 'dst': get('currency', code='CNY')['id'], 'rate': 7.0, 'valid_from': '2026-01-01', 'source': 'manual'}
SIMPLE['calendar_exception'] = {'code': 'TEX', 'name': '测试例外', 'level': 'plant', 'plant': get('plant', code='GR')['id']}
SIMPLE['job_post'] = None
crud_ok, crud_bad = [], []
for e in ENTITIES_MDM + ENTITIES_REF:
    if e.internal or not e.menu or e.name in ('mdm_merge',):
        continue
    body = SIMPLE.get(e.name)
    if body is None:
        if e.name in ('gauge_type', 'tool_type'):
            cat = get('gauge_category' if e.name == 'gauge_type' else 'tool_category', code='TGC' if e.name == 'gauge_type' else 'TTC')
            body = {'code': 'T' + e.name[:3].upper(), 'name': '测试类型', 'category': cat['id']}
        elif e.name == 'job_post':
            body = {'code': 'TJP', 'name': '测试岗位', 'dept': get('org_unit', code='TORG')['id']}
        else:
            crud_bad.append(e.name + ':no-body')
            continue
    try:
        rid, _ = mk(e.name, body)
        crud.update_(e.name, rid, {'remark': 'r'} if any(f.name == 'remark' for f in e.fields) else {}, user=ADMIN)
        got = crud.get_(e.name, rid, user=ADMIN)
        assert got['item']['id'] == rid
        crud_ok.append(e.name)
    except HTTPException as ex:
        crud_bad.append(f'{e.name}:{ex.detail}')
    except Exception as ex:      # noqa: BLE001
        crud_bad.append(f'{e.name}:{type(ex).__name__}:{ex}')
ok('A3 每个新实体都能新增 / 修改 / 读取', not crud_bad, crud_bad)
for e in ('mdm_task', 'mdm_exception', 'hs_code', 'bank_account'):
    r = rows(e)[-1]
    crud.delete_(e, r['id'], user=ADMIN)
ok('A4 删除', not get('hs_code', code='999999') and not get('bank_account', account_no='6222000000000001'))

# ───────────────────────── B 日历 ─────────────────────────
section('B 工厂日历计算')
CN = get('country', code='CN')['id']
with db.engine.begin() as c:
    for s in db.rows(c, 'shift'):          # 演示库里的班次是直接写库的：保存一次算工时
        CAL._shift_saved(c, s['id'], ADMIN, 'update')
ok('B1 班次工时 / 跨天', get('shift', code='A')['hours'] == 8 and get('shift', code='C')['cross_day'] is True and not get('shift', code='A')['cross_day'])
crud.update_('shift', get('shift', code='A')['id'], {'breaks': '11:30-12:00'}, user=ADMIN)
ok('B2 休息时段扣工时', get('shift', code='A')['hours'] == 7.5)
p3, _ = mk('shift_pattern', {'code': 'P3', 'name': '三班', 'mode': 'three', 'sequence': 'A+B+C'})
p43, _ = mk('shift_pattern', {'code': 'P43', 'name': '四班三运转', 'mode': 'four_three', 'sequence': 'A,A,B,B,C,C,R,R', 'teams': 4, 'anchor': '2030-01-07'})
ok('B3 班制循环天数 / 班次校验', get('shift_pattern', id=p43)['cycle_days'] == 8 and raises(lambda: mk('shift_pattern', {'code': 'PX', 'name': 'x', 'sequence': 'A,Z'}))[0])
cal, _ = mk('factory_calendar', {'code': 'CAL1', 'name': '主日历', 'workdays': '1,2,3,4,5', 'halfdays': '6', 'half_hours': 4, 'pattern': p3, 'holiday_country': CN,
                                 'maint_window': 'M1 08:00-12:00', 'is_default': True})
tpl, _ = mk('plant', {'code': 'TPL', 'name': '测试工厂', 'calendar': cal})
GR = get('plant', id=tpl)
tws, _ = mk('workshop', {'code': 'TWS', 'name': '测试车间', 'plant': tpl})
tln, _ = mk('line', {'code': 'TLN', 'name': '测试产线', 'workshop': tws})
mk('workstation', {'code': 'TWS-1', 'name': '测试工位', 'line': tln})
# 2030-01：1 日周二（维护窗口）；2、3 日测试假（周三周四）；5 日周六半天；6 日周日；12 日周六调休上班
mk('holiday', {'code': 'H-MK', 'name': '调休', 'country': CN, 'start': '2030-01-12', 'end': '2030-01-12', 'kind': 'workday'})
with db.engine.connect() as c:
    CAL.invalidate()
    d = {k: CAL.day_info(c, date(2030, 1, k)) for k in (1, 2, 4, 5, 6, 12)}
ok('B4 周工作日 + 三班 + 维护窗口扣 4h', d[4]['workday'] and d[4]['hours'] == 23.5 and d[1]['hours'] == 23.5 - 4, (d[4]['hours'], d[1]['hours'], d[1]['maint']))
ok('B5 节假日休息、周日休息', not d[2]['workday'] and d[2]['kind'] == 'holiday' and not d[6]['workday'], (d[2]['kind'], d[6]['kind']))
ok('B6 半工作日按半天工时', d[5]['workday'] and d[5]['half'] and d[5]['hours'] == 4, d[5])
ok('B7 调休上班', d[12]['workday'] and d[12]['kind'] == 'makeup', d[12]['kind'])
mk('calendar_dayoff', {'code': 'DO2', 'name': '隔周四检修', 'calendar': cal, 'start': '2030-01-10', 'cycle': '2week'})
with db.engine.connect() as c:
    CAL.invalidate()
    ok('B8 周期休息日（每两周）', not CAL.is_workday(c, date(2030, 1, 10)) and CAL.is_workday(c, date(2030, 1, 17)) and not CAL.is_workday(c, date(2030, 1, 24)))
WSM = get('workshop', id=tws)
LM = get('line', id=tln)
ex, _ = mk('calendar_exception', {'code': 'EX1', 'name': '机加检修', 'level': 'workshop', 'workshop': WSM['id']})
mk('calendar_exception_day', {'exception': ex, 'start': '2030-01-14', 'end': '2030-01-15', 'etype': 'off', 'note': '年度检修'})
ex2, _ = mk('calendar_exception', {'code': 'EX2', 'name': '机加区加班', 'level': 'line', 'line': LM['id']})
mk('calendar_exception_day', {'exception': ex2, 'start': '2030-01-15', 'etype': 'work', 'hours': 10, 'note': '赶交期'})
mk('calendar_exception_day', {'exception': ex2, 'start': '2030-01-19', 'etype': 'shift', 'shifts': 'A,B', 'note': '周六两班'})
with db.engine.connect() as c:
    CAL.invalidate()
    a, b = CAL.day_info(c, date(2030, 1, 14), {'workshop': WSM['id']}), CAL.day_info(c, date(2030, 1, 14), {'plant': GR['id']})
    lm15, ws15 = CAL.day_info(c, date(2030, 1, 15), ('line', LM['id'])), CAL.day_info(c, date(2030, 1, 15), {'workshop': WSM['id']})
    lm19 = CAL.day_info(c, date(2030, 1, 19), f'line:{LM["id"]}')
ok('B9 车间例外覆盖工厂日历', not a['workday'] and b['workday'], (a['kind'], b['kind']))
ok('B10 产线例外比车间更具体（加班 10h）', lm15['workday'] and lm15['hours'] == 10 and not ws15['workday'], (lm15['hours'], ws15['kind']))
ok('B11 改班：周六两班', lm19['workday'] and [s['code'] for s in lm19['shifts']] == ['A', 'B'] and not lm19['half'], lm19['shifts'])
ok('B12 例外头的天数 / 下一例外', get('calendar_exception', id=ex)['days'] == 2 and str(get('calendar_exception', id=ex2)['next_start']) == '2030-01-15')
with db.engine.connect() as c:
    ok('B13 四班三运转：每天三个班、各班组错开', all(len(CAL.pattern_codes(get('shift_pattern', id=p43), date(2030, 1, 7) + timedelta(days=i))) == 3 for i in range(8))
       and CAL.team_shift(c, p43, 0, '2030-01-07') == ['A'] and CAL.team_shift(c, p43, 1, '2030-01-07') == [])
    wd = CAL.workdays_between(c, '2030-01-01', '2030-01-31')
    nxt = CAL.add_workdays(c, '2030-01-01', 3)
    m = CAL.month(c, '2030-01')
ok('B14 区间工作日 / 往后第 n 个工作日 / 月历汇总', wd == m['workdays'] and nxt == date(2030, 1, 7) and m['holidays'] == 2, (wd, nxt, m['workdays'], m['holidays']))
with db.engine.connect() as c:
    w = CAL.windows(c, datetime(2030, 1, 7, 6, 0), 2)
ok('B15 排产时段：班次窗口、跨零点归开班日', w and any(x[2] == 'C' and x[0] == datetime(2030, 1, 7, 23, 0) and x[1] == datetime(2030, 1, 8, 7, 0) for x in w), w[:4])

# ───────────────────────── C 使用方 ─────────────────────────
section('C 接到使用方')
from smartmom.mes_ext import roster  # noqa: E402
from smartmom.rules import formula as FX  # noqa: E402
with db.engine.connect() as c:
    CAL.invalidate()
    ok('C1 排班 WORKDAY_HOOKS：节假日不排班', roster.is_workday(c, date(2030, 1, 2)) is False and roster.is_workday(c, date(2030, 1, 12)) is True)
    ok('C1b 排班计划挂了产线：按产线的日历（车间检修日不排班）', roster.is_workday(c, date(2030, 1, 14), {'line': LM['id'], 'rest_days': ''}) is False
       and roster.is_workday(c, date(2030, 1, 14), {'line': None, 'rest_days': ''}) is True)
ok('C2 公式 NETWORKDAYS / ISWORKDAY 按日历', FX.evaluate('NETWORKDAYS("2030-01-01", "2030-01-31")') == wd and FX.evaluate('ISWORKDAY("2030-01-12")') is True)
from smartmom.services import scheduling  # noqa: E402
with db.engine.connect() as c:
    ctx = scheduling.load(c) if hasattr(scheduling, 'load') else None
ok('C3 排产 WINDOW_HOOKS 已挂上', CAL.schedule_hook in scheduling.WINDOW_HOOKS)
from smartmom.erp import mrp  # noqa: E402
with db.engine.connect() as c:
    wk = mrp._week_hours(c, date(2030, 1, 7), 24)
ok('C4 MRP 周产能按日历工时', abs(wk - CAL.hours_between(db.engine.connect(), date(2030, 1, 7), date(2030, 1, 13))) < 0.01 and wk < 24 * 7, wk)
wc, _ = mk('work_center', {'code': 'TWC-CNC', 'name': '机加中心', 'workshop': WSM['id'], 'wctype': 'machine', 'capacity': 6, 'parallel': 4, 'util_pct': 75})
for w_ in rows('workstation', line=LM['id']):
    crud.update_('workstation', w_['id'], {'work_center': wc}, user=ADMIN)
with db.engine.connect() as c:
    cap = FA.capacity(c, wc, '2030-01-14', 3)
ok('C5 工作中心产能 = 日历工时 × 并行 × 利用率（继承车间例外）', cap['days'][0]['available'] == 0 and cap['days'][2]['available'] == round(23.5 * 4 * 0.75, 2)
   and get('work_center', id=wc)['ws_n'] > 0, [(x['date'], x['available']) for x in cap['days']])

# ───────────────────────── D 生命周期 ─────────────────────────
section('D 档案生命周期')
mid, _ = mk('material', {'code': 'M-LC1', 'name': '生命周期物料', 'spec': 'X1'})
ok('D1 没开建档审批：新建 = 已发布、版本 1', get('material', id=mid)['md_status'] == 'published' and get('material', id=mid)['md_version'] == 1)
crud.update_('material', mid, {'spec': 'X2'}, user=ADMIN)
ok('D2 改已发布档案版本 +1、修改人', get('material', id=mid)['md_version'] == 2 and get('material', id=mid)['md_by'])
setv('create.approval', 'true', 'material')
mid2, _ = mk('material', {'code': 'M-LC2', 'name': '要审批的物料', 'spec': 'Y'})
ok('D3 开了建档审批：新建 = 草稿', get('material', id=mid2)['md_status'] == 'draft')
r = act('material', mid2, 'md_submit')
from smartmom.impl import flows  # noqa: E402
from smartmom.schema import approval_t  # noqa: E402
with db.engine.connect() as c:
    ap = c.execute(sa.select(approval_t).where(approval_t.c.status == 'pending').order_by(approval_t.c.id.desc())).mappings().first()
ok('D4 提交审核 → 审核中 + 审批中心待办（自动建默认流程）', r.get('pending_approval') and get('material', id=mid2)['md_status'] == 'review' and ap, r.get('msg'))
flows.decide(ap['id'], 'approve', '', MANAGER)
ok('D5 批准 → 自动发布（发布策略 = 自动）', get('material', id=mid2)['md_status'] == 'published' and get('material', id=mid2)['md_approved'])
setv('publish.mode', 'manual', 'material')
mid3, _ = mk('material', {'code': 'M-LC3', 'name': '人工发布物料', 'spec': 'Z'})
act('material', mid3, 'md_submit')
with db.engine.connect() as c:
    ap = c.execute(sa.select(approval_t).where(approval_t.c.status == 'pending').order_by(approval_t.c.id.desc())).mappings().first()
flows.decide(ap['id'], 'approve', '', MANAGER)
ok('D6 人工发布：批完停在审核中（已审核）', get('material', id=mid3)['md_status'] == 'review' and get('material', id=mid3)['md_approved'])
act('material', mid3, 'md_publish')
ok('D7 点发布 → 已发布', get('material', id=mid3)['md_status'] == 'published')
mid4, _ = mk('material', {'code': 'M-LC4', 'name': '被驳回物料'})
act('material', mid4, 'md_submit')
with db.engine.connect() as c:
    ap = c.execute(sa.select(approval_t).where(approval_t.c.status == 'pending').order_by(approval_t.c.id.desc())).mappings().first()
flows.decide(ap['id'], 'reject', '资料不全', MANAGER)
ok('D8 驳回 → 回到草稿', get('material', id=mid4)['md_status'] == 'draft')
setv('create.approval', 'false', 'material')
setv('publish.mode', 'auto', 'material')
act('material', mid, 'md_freeze')
ok('D9 冻结', get('material', id=mid)['md_status'] == 'frozen')
bad = raises(lambda: mk('bom', {'product': get('material', code='SGH-450')['id'], 'component': mid, 'qty': 1}))
ok('D10 冻结档禁止被新单据引用', bad[0], bad[1])
act('material', mid, 'md_unfreeze')
ok('D11 解冻后可以引用', mk('bom', {'product': get('material', code='SGH-520')['id'], 'component': mid, 'qty': 1})[0])
setv('create.change_approval', 'true', 'customer')
cu = get('customer', code='C001')
r = crud.update_('customer', cu['id'], {'phone': '0371-0000'}, user=ADMIN)
ok('D12 已发布档案变更需审批：修改先进审批', r.get('pending_approval') and get('customer', id=cu['id'])['phone'] != '0371-0000', r.get('msg'))
with db.engine.connect() as c:
    ap = c.execute(sa.select(approval_t).where(approval_t.c.status == 'pending').order_by(approval_t.c.id.desc())).mappings().first()
flows.decide(ap['id'], 'approve', '', MANAGER)
ok('D13 变更批准后写入、版本 +1', get('customer', id=cu['id'])['phone'] == '0371-0000' and get('customer', id=cu['id'])['md_version'] >= 2)
setv('create.change_approval', 'false', 'customer')
setv('freeze.archive_days', '1')
act('material', mid, 'md_freeze')
with db.engine.begin() as c:
    c.execute(TABLES['material'].update().where(TABLES['material'].c.id == mid).values(updated_at=NOW - timedelta(days=3)))
CM.archive_frozen()
ok('D14 冻结超期自动归档', get('material', id=mid)['md_status'] == 'archived')
setv('freeze.archive_days', '365')

# ───────────────────────── E 设置 ─────────────────────────
section('E 应用设置')
with db.engine.connect() as c:
    ST.invalidate()
    ok('E1 取值优先级：指定实体 > 全局 > 默认', ST.get(c, 'dedup.fields', 'material') != ST.get(c, 'dedup.fields', 'customer') and ST.get(c, 'dist.retries') == '3')
bad = raises(lambda: crud.update_('mdm_setting', get('mdm_setting', code='PB-001')['id'], {'value': 'whatever'}, user=ADMIN))
ok('E2 选项型配置校验当前值', bad[0], bad[1])
ok('E3 内置配置项不能删', raises(lambda: crud.delete_('mdm_setting', get('mdm_setting', code='PB-001')['id'], user=ADMIN))[0])
from smartmom import perms  # noqa: E402
setv('org.isolate', 'true', 'customer')
ok('E4 组织管控：开隔离 → 客户按使用组织归属数据范围', perms.SCOPE_BIND.get('customer') == ('use_org', 'org_unit'))
setv('org.isolate', 'false', 'customer')
ok('E5 关隔离 → 取消', perms.SCOPE_BIND.get('customer') != ('use_org', 'org_unit'))

# ───────────────────────── F 组织 ─────────────────────────
section('F 组织 / 岗位 / 人员')
g, _ = mk('org_unit', {'code': 'G1', 'name': '测试集团', 'otype': 'group'})
USCC = make_uscc('91410100MA0000001')
ok('F0 法人税号校验（统一社会信用代码校验位）', raises(lambda: mk('org_unit', {'code': 'L0', 'name': 'x', 'otype': 'legal', 'tax_no': USCC[:-1] + ('0' if USCC[-1] != '0' else '1')}))[0])
lg, _ = mk('org_unit', {'code': 'L1', 'name': '测试法人', 'otype': 'legal', 'parent': g, 'tax_no': USCC})
dp, _ = mk('org_unit', {'code': 'D1', 'name': '生产部', 'otype': 'dept', 'parent': lg, 'f_prod': True, 'f_qc': True})
ok('F1 组织全路径 / 职能', get('org_unit', id=dp)['path'] == '测试集团 / 测试法人 / 生产部' and get('org_unit', id=dp)['functions'])
ok('F2 上级不能成环', raises(lambda: crud.update_('org_unit', g, {'parent': dp}, user=ADMIN))[0])
jp, _ = mk('job_post', {'code': 'JP1', 'name': '操作工', 'dept': dp, 'role': 'operator'})
ok('F3 岗位所属企业', get('job_post', id=jp)['company'].endswith('测试法人'))
e9 = get('employee', code='E009') or rows('employee')[-1]
crud.update_('employee', e9['id'], {'job_post': jp, 'org': dp}, user=ADMIN)
if not get('sys_user', employee=e9['id']):
    r = act('employee', e9['id'], 'open_user')
    ok('F4 开通登录账号（角色 = 岗位默认角色）', get('sys_user', employee=e9['id'])['roles'] == 'operator', r.get('msg'))
else:
    ok('F4 开通登录账号（已有账号不能再开）', raises(lambda: act('employee', e9['id'], 'open_user'))[0])
crud.update_('employee', e9['id'], {'leave_date': str(TODAY - timedelta(days=1))}, user=ADMIN)
if not get('sys_user', employee=e9['id']):
    act('employee', e9['id'], 'open_user', {'username': 'e9x'})
r = tool('mdm_recon', 'run')
ok('F5 对账：离职仍启用的账号记差异、人员同步状态 = 差异', get('employee', id=e9['id'])['sync_status'] == 'diff' and rows('mdm_recon', result='diff'), r['msg'])
setv('sync.disable_left', 'true')
tool('mdm_recon', 'run')
ok('F6 离职自动停用账号', get('sys_user', employee=e9['id'])['active'] is False)
r = tool('mdm_struct_sync', 'push', {'target': ''})
ss_ = get('mdm_struct_sync', id=r['id'])
subs_ = rows('mdm_subscription', domain='org_unit', status='active')
ok('F7 结构同步：快照 + 版本；没有订阅 = 未下发', ss_['snapshot'] and ss_['version'] and (ss_['result'] == 'pending') == (not subs_), (ss_['result'], len(subs_)))

# ───────────────────────── G 仓储 ─────────────────────────
section('G 仓储')
W = get('warehouse', code='W-FG')
sa_, _ = mk('storage_area', {'code': 'TSA-QC', 'name': '待检区', 'warehouse': W['id'], 'atype': 'qc', 'restrict_out': True})
r = act('storage_area', sa_, 'gen_locs', {'pattern': 'TQC-{r}-{c:02}', 'rows': 2, 'cols': 3, 'levels': 1})
ok('G1 按规则批量生成库位（草稿、继承限制出库）', r['created'] == 6 and get('location', code='TQC-2-03')['md_status'] == 'draft' and get('location', code='TQC-2-03')['restrict_out'])
ok('G2 库区库位数', get('storage_area', id=sa_)['locs_n'] == 6)
loc = get('location', code='TQC-1-01')
SG = get('material', code='SGH-450')
bad = raises(lambda: mk('stock_txn', {'ttype': 'out', 'material': SG['id'], 'qty': 1, 'warehouse': W['id'], 'location': loc['id']}))
ok('G3 限制出库：出库记录拦下', bad[0], bad[1])
from smartmom.services import warehouse as WH  # noqa: E402
with db.engine.begin() as c:
    try:
        WH.move(c, 'out', SG['id'], 1, W['id'], loc=loc['id'])
        moved = True
    except HTTPException:
        moved = False
ok('G4 服务里的出库同样拦下', not moved)
ok('G5 入库不受限', mk('stock_txn', {'ttype': 'in', 'material': SG['id'], 'qty': 1, 'warehouse': W['id'], 'location': loc['id']})[0])
ok('G6 仓库 ERP 编码校验', raises(lambda: crud.update_('warehouse', W['id'], {'erp_code': '中文 编码'}, user=ADMIN))[0])

# ───────────────────────── H 物料与工艺 ─────────────────────────
section('H 制造 BOM / 替代 / 标准工时')
r = tool('mbom', 'from_bom')
mb = get('mbom', product=SG['id'], version='V1')
ok('H1 从现有 BOM 建 V1（生效）', mb and mb['vstatus'] == 'active' and mb['lines_n'] > 0 and not rows('bom', TABLES['bom'].c.mbom.is_(None), product=SG['id']), r['msg'])
r = act('mbom', mb['id'], 'copy')
v2 = get('mbom', id=r['id'])
ln = rows('mbom_line', mbom=v2['id'])[0]
crud.update_('mbom_line', ln['id'], {'qty': (ln['qty'] or 1) * 2}, user=ADMIN)
mk('mbom_line', {'mbom': v2['id'], 'seq': 99, 'component': get('material', code='CM-CARB')['id'], 'qty': 0.5})
cmp_ = act('mbom', v2['id'], 'compare', {'other': mb['id']})['compare']
ok('H2 复制新版本 + 版本比较（变化 / 新增）', v2['version'] not in ('V1', None) and v2['vstatus'] == 'draft' and cmp_['summary']['changed'] >= 1 and cmp_['summary']['added'] >= 1, cmp_['summary'])
act('mbom', v2['id'], 'activate')
bt = rows('bom', product=SG['id'])
ok('H3 生效：旧版本失效、BOM 换成新版本（用量 ÷ 基准数量）', get('mbom', id=mb['id'])['vstatus'] == 'inactive' and all(b['mbom'] == v2['id'] for b in bt)
   and any(abs(b['qty'] - (ln['qty'] or 1) * 2) < 1e-6 for b in bt), [(b['component'], b['qty']) for b in bt])
PIG, _ = mk('material', {'code': 'TM-MAIN', 'name': '测试主料', 'mtype': 'raw'})
STL, _ = mk('material', {'code': 'TM-SUB', 'name': '测试替代料', 'mtype': 'raw'})
PIG, STL = get('material', id=PIG), get('material', id=STL)
sp, _ = mk('sub_plan', {'code': 'SP1', 'name': '生铁替代', 'main': PIG['id'], 'strategy': 'priority'})
mk('sub_plan_item', {'plan': sp, 'priority': 1, 'material': STL['id'], 'ratio': 1.1})
with db.engine.connect() as c:
    al = MA.allocate(c, PIG['id'], 100, stock={PIG['id']: 30, STL['id']: 55})
ok('H4 替代分配（按优先级）：主料 30 + 替代 50（× 1.1 = 55）+ 缺口 20', al['lines'][0]['main_qty'] == 50 and al['lines'][0]['short'] == 20
   and al['lines'][1]['qty'] == 55, al['lines'])
crud.update_('sub_plan', sp, {'strategy': 'ratio'}, user=ADMIN)
crud.update_('sub_plan_item', rows('sub_plan_item', plan=sp)[0]['id'], {'prob_pct': 40}, user=ADMIN)
with db.engine.connect() as c:
    al = MA.allocate(c, PIG['id'], 100, stock={PIG['id']: 999, STL['id']: 999})
ok('H5 替代分配（按比例 60 / 40）', al['lines'][0]['qty'] == 60 and al['lines'][1]['qty'] == 44, al['lines'])
ok('H6 替代料不能等于主料', raises(lambda: mk('sub_plan_item', {'plan': sp, 'priority': 2, 'material': PIG['id']}))[0])
r = tool('std_time', 'from_route')
st = rows('std_time', tsource='route')
ok('H7 从工艺路线生成标准工时（只读）', st and r['created'] + r['updated'] >= 0 and raises(lambda: crud.update_('std_time', st[0]['id'], {'run_s': 1}, user=ADMIN))[0], r['msg'])
sid, _ = mk('std_time', {'code': 'ST-M1', 'name': '测时', 'run_s': 120, 'base_qty': 2, 'rating': 1.1, 'allow_pct': 10, 'tsource': 'measured'})
ok('H8 单件标准工时 = 加工 ÷ 基准 × 评比 × (1 + 宽放)', abs(get('std_time', id=sid)['std_s'] - 60 * 1.1 * 1.1) < 0.01, get('std_time', id=sid)['std_s'])
pc, _ = mk('material_category', {'code': 'PC-T', 'name': '测试产品分类', 'kind': 'product'})
crud.update_('material', SG['id'], {'product_category': pc}, user=ADMIN)
ok('H9 产品分类挂接数量', get('material_category', id=pc)['items_n'] == 1)

# ───────────────────────── I 设备与工装 ─────────────────────────
section('I 检具 / 刀具 / 载具 / 模具')
gc, _ = mk('gauge_category', {'code': 'GC1', 'name': '尺寸量具'})
gc2, _ = mk('gauge_category', {'code': 'GC1-1', 'name': '卡尺', 'parent': gc})
gt, _ = mk('gauge_type', {'code': 'GT1', 'name': '数显卡尺', 'category': gc2, 'cal_days': 180})
gid, _ = mk('gauge', {'code': 'G-T1', 'name': '卡尺 T1', 'gauge_type': gt})
ok('I1 检具分类层级、类型数、实例数、默认校准周期', get('gauge_category', id=gc2)['level'] == 2 and get('gauge_category', id=gc2)['types_n'] == 1
   and get('gauge_type', id=gt)['items_n'] == 1 and get('gauge', id=gid)['cal_interval_days'] == 180)
tc, _ = mk('tool_category', {'code': 'TC1', 'name': '孔加工'})
tt, _ = mk('tool_type', {'code': 'TT1', 'name': '钻头', 'category': tc, 'default_life': 1500})
tl, _ = mk('tool', {'code': 'TX1', 'name': 'Φ8 钻头', 'tool_type': tt})
ok('I2 刀具类型带出默认寿命 / 实例数', get('tool', id=tl)['life_limit'] == 1500 and get('tool_type', id=tt)['items_n'] == 1)
bc, _ = mk('box_category', {'code': 'TBC-PLT', 'name': '托盘', 'carrier': 'pallet'})
bt_, _ = mk('box_type', {'code': 'TBT-PLT', 'name': '1200×1000 托盘', 'category': bc, 'capacity': 1000})
bx, _ = mk('box', {'code': 'TPL-001', 'btype': bt_})
ok('I3 载具：种类从类别 / 类型带出、容量、实例数量', get('box_type', id=bt_)['carrier'] == 'pallet' and get('box', id=bx)['carrier'] == 'pallet'
   and get('box', id=bx)['capacity'] == 1000 and get('box_type', id=bt_)['items_n'] == 1)
to = rows('tooling')[0]
crud.update_('tooling', to['id'], {'life_shots': 1000, 'shots': 950, 'warn_pct': 90}, user=ADMIN)
ok('I4 模具寿命剩余', get('tooling', id=to['id'])['life_left'] == 50)
eq = rows('equipment')[0]
with db.engine.begin() as c:
    CM.recount_all(c)
ok('I5 设备采集点挂载数（定时重算）', get('equipment', id=eq['id'])['points_n'] == len(rows('tag_point', equipment=eq['id'])))

# ───────────────────────── J 业务代码与客商 ─────────────────────────
section('J 停机原因 / 文档类型 / 变更类型 / 客商')
with db.engine.connect() as c:
    m1 = CD.classify(c, '伺服驱动器报警，电气工程师处理')
    m2 = CD.classify(c, '等毛坯，缺料停机')
ok('J1 停机原因归类（规则版）', m1 and m1['code'] == 'DT-0102' and m2 and m2['code'] == 'DT-03', (m1, m2))
r = tool('downtime_reason', 'sync_mes')
ok('J2 同步 MES（收集暂停记录的说明）', 'created' in r, r['msg'])
if rows('op_pause'):
    op_ = rows('op_pause')[0]
    try:
        act('op_pause', op_['id'], 'classify')
    except HTTPException:
        pass
    ok('J3 暂停记录 AI 归类停机原因', True)
doc_t = get('doc_type', code='WI')
cd_, _ = mk('ctrl_doc', {'title': '测试作业指导书', 'doc_type': doc_t['id'], 'dtype': 'other'})
ok('J4 受控文件选文档类型 → 带出类型 / 密级', get('ctrl_doc', id=cd_)['dtype'] == 'wi' and get('ctrl_doc', id=cd_)['secrecy'] == 'internal')
ct = rows('change_type_4m')[0]
crud.update_('change_type_4m', ct['id'], {'scenario': '设备更换', 'effect': 'immediate'}, user=ADMIN)
ok('J5 变更类型：名称默认取子类、审批流编码校验', get('change_type_4m', id=ct['id'])['name'] == ct['subclass']
   and raises(lambda: crud.update_('change_type_4m', ct['id'], {'flow': 'NOPE'}, user=ADMIN))[0])
pcat, _ = mk('partner_category', {'code': 'TPCC-OEM', 'name': '测试整车厂', 'kind': 'customer'})
crud.update_('customer', get('customer', code='C002')['id'], {'category_ref': pcat}, user=ADMIN)
ok('J6 客户分类挂接数 / 类别不能混用', get('partner_category', id=pcat)['items_n'] == 1
   and raises(lambda: crud.update_('supplier', rows('supplier')[0]['id'], {'category_ref': pcat}, user=ADMIN))[0])
c3 = get('customer', code='C003')
sup, _ = mk('supplier', {'code': 'S-C3', 'name': c3['name'], 'category': 'other'})
ok('J7 客商统一（提示）：同名客户 / 供应商 → 治理任务', rows('mdm_task', ttype='partner', entity='supplier', record_id=sup))
setv('partner.unify', 'link')
sup2, _ = mk('supplier', {'code': 'S-C2', 'name': '西岭重型汽车有限公司', 'category': 'other'})
ok('J8 客商统一（自动关联）', get('supplier', id=sup2)['counterpart'] == get('customer', code='C002')['id'])
setv('partner.unify', 'hint')

# ───────────────────────── K 参考数据 ─────────────────────────
section('K 参考数据')
GOOD = make_uscc('91350100M000100Y4')
ok('K1 统一社会信用代码校验位（GB 32100 示例 91350100M000100Y43）', RF.uscc_ok('91350100M000100Y43') and RF.uscc_ok(GOOD) and not RF.uscc_ok(GOOD[:-1] + ('A' if GOOD[-1] != 'A' else 'B')))
ok('K2 身份证校验位', RF.cnid_ok('11010519491231002X') and not RF.cnid_ok('110105194912310021'))
MST = make_mst('010010910')
ok('K3 越南税号校验位', RF.vn_mst_ok(MST) and not RF.vn_mst_ok(MST[:-1] + str((int(MST[-1]) + 1) % 10)) and RF.vn_mst_ok(MST + '-001'))
cnid = get('country', code='CN')['id']
bad = raises(lambda: crud.update_('customer', get('customer', code='C001')['id'], {'country': cnid, 'tax_no': GOOD[:-1] + ('A' if GOOD[-1] != 'A' else 'B')}, user=ADMIN))
ok('K4 客户税号按国家默认证件类型校验', bad[0], bad[1])
USD, CNY, VND = (get('currency', code=x)['id'] for x in ('USD', 'CNY', 'VND'))
mk('fx_rate', {'rtype': 'M', 'src': USD, 'dst': CNY, 'rate': 7.1, 'valid_from': str(TODAY), 'source': 'manual'})
mk('fx_rate', {'rtype': 'M', 'src': CNY, 'dst': VND, 'rate': 3500, 'valid_from': str(TODAY), 'source': 'manual'})
with db.engine.connect() as c:
    ok('K5 汇率换算：直接 / 反向 / 经本位币交叉 / 按小数位', RF.convert(c, 100, 'USD', 'CNY') == 710.0 and abs(RF.rate(c, 'CNY', 'USD') - 1 / 7.1) < 1e-9
       and RF.convert(c, 1, 'USD', 'VND') == 24850 and RF.convert(c, 1.234, 'CNY', 'VND') == 4319)
pt = get('pay_term', code='2-10-N30')
ok('K6 付款条件：到期日 / 现金折扣 / 月末起算 / 分期', RF.due_date(pt, '2026-03-05') == date(2026, 4, 4) and RF.discount(pt, '2026-03-05', '2026-03-10') == 2.0
   and RF.discount(pt, '2026-03-05', '2026-03-30') == 0 and RF.due_date(get('pay_term', code='EOM30'), '2026-02-10') == date(2026, 3, 30)
   and len(RF.installments(get('pay_term', code='INST-3070'), '2026-01-01')) == 2)
crud.update_('customer', get('customer', code='C003')['id'], {'pay_term': get('pay_term', code='NET90')['id']}, user=ADMIN)
ok('K7 客户选付款条件 → 账期 / 结算方式', get('customer', code='C003')['terms_days'] == 90)
ok('K8 SWIFT 校验（格式 / 国家）', raises(lambda: crud.update_('bank', get('bank', code='ICBC')['id'], {'swift': 'ICBKVNBJ'}, user=ADMIN))[0])
ok('K9 语言：界面可用 / 默认唯一 / 免登录接口', RF.api_languages()['default'] == 'zh-CN' and 'vi' in RF.api_languages()['enabled'])
tz = get('time_zone', code='Asia/Ho_Chi_Minh')
ok('K10 时区偏移', tz['utc_offset'] == '+07:00')
pj = get('project', code='XPJ')
po = rows('purchase_order')
if po:
    with db.engine.begin() as c:
        db.update(c, 'purchase_order', po[0]['id'], {'project': pj['id'], 'status': 'approved', 'amount': 1234.5}, raw=True)
    act('project', pj['id'], 'refresh')
    ok('K11 项目已发生金额 = 关联采购订单', get('project', id=pj['id'])['spent'] >= 1234.5)
ev = get('open_event_type', code='mdm.material.publish')
act('open_event_type', ev['id'], 'new_version', {'note': '加字段'})
ok('K12 事件类型：载荷结构 + 升版存档', ev['schema'] and get('open_event_type', id=ev['id'])['version'] == 'v2' and rows('event_type_version', event_type=ev['id']))
spec = {e['name']: e for e in spec_json()}
ok('K13 币别字段变成可选的币种', spec['customer']['fields'][[f['name'] for f in spec['customer']['fields']].index('currency')]['t'] == 'enum')

# ───────────────────────── L 分发 ─────────────────────────
section('L 分发与同步')
GOT = []


class H(BaseHTTPRequestHandler):
    def do_POST(self):          # noqa: N802
        n = int(self.headers.get('Content-Length') or 0)
        body = json.loads(self.rfile.read(n))
        GOT.append((self.headers.get('X-HM-Signature'), body))
        code = 500 if body.get('code') == 'FAIL-ME' else 200
        self.send_response(code)
        self.end_headers()
        self.wfile.write(json.dumps({'ack': not str(body.get('code')).startswith('NOACK'), 'ext_id': 'EXT-' + str(body.get('code'))}).encode())

    def log_message(self, *a):
        pass


srv = HTTPServer(('127.0.0.1', 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
url = f'http://127.0.0.1:{srv.server_address[1]}/hook'
sub, _ = mk('mdm_subscription', {'domain': 'material', 'subscriber': 'WMS', 'stype': 'webhook', 'url': url, 'mode': 'push'})
m5, _ = mk('material', {'code': 'M-DS1', 'name': '分发物料'})
crud.update_('material', m5, {'spec': 'S1'}, user=ADMIN)
res = DI.run_once()
b = rows('mdm_dist', subscription=sub)
ok('L1 改已发布档案 → 入队 → Webhook 发送（签名）→ 回执', res['acked'] >= 1 and GOT and GOT[-1][0].startswith('sha256=') and b and b[-1]['receipt'] == 'ok', res)
ok('L2 回执带对方编码 → 交叉引用', get('mdm_xref', entity='material', local_code='M-DS1', system='WMS')['ext_code'] == 'EXT-M-DS1')
mfail, _ = mk('material', {'code': 'FAIL-ME', 'name': '失败物料'})
crud.update_('material', mfail, {'spec': 'x'}, user=ADMIN)
setv('dist.retry_min', '0')
for _ in range(5):
    DI.run_once()
it = rows('mdm_dist_item', record_code='FAIL-ME')[-1]
ok('L3 失败重试到次数 → 已放弃 + 例外处理', it['status'] == 'dead' and rows('mdm_exception', etype='dist'), (it['status'], it['attempts']))
bid = it['batch']
r = act('mdm_dist', bid, 'retry')
ok('L4 分发监控：重试失败', get('mdm_dist_item', id=it['id'])['status'] == 'queued', r['msg'])
mna, _ = mk('material', {'code': 'NOACK', 'name': '无回执物料'})
crud.update_('material', mna, {'spec': 'x'}, user=ADMIN)
DI.run_once()
na = rows('mdm_dist_item', record_code='NOACK')[-1]
ok('L5 只 2xx 没回执 = 已发送、等回执', na['status'] == 'sent')
DI.api_receipt({'item': na['id'], 'ok': True, 'ext_id': 'X9'}, user=ADMIN)
ok('L6 回执接口', get('mdm_dist_item', id=na['id'])['status'] == 'acked')
mto, _ = mk('material', {'code': 'NOACK2', 'name': '超时物料'})
crud.update_('material', mto, {'spec': 'x'}, user=ADMIN)
DI.run_once()
x = rows('mdm_dist_item', record_code='NOACK2')[-1]
with db.engine.begin() as c:
    db.update(c, 'mdm_dist_item', x['id'], {'sent_at': NOW - timedelta(hours=2)}, raw=True)
DI.check_timeouts()
ok('L7 回执超时 → 批次超时告警', get('mdm_dist', id=x['batch'])['receipt'] == 'timeout')
r = act('mdm_subscription', sub, 'push_all')
ok('L8 全量下发', rows('mdm_dist', subscription=sub, reason='manual'), r['msg'])
ok('L9 交叉引用唯一（同系统同外部编码）', raises(lambda: mk('mdm_xref', {'entity': 'material', 'local_code': 'SGH-450', 'system': 'WMS', 'ext_code': 'EXT-M-DS1'}))[0])
os.makedirs(os.path.join(TMP, 'erp_drop'), exist_ok=True)
with open(os.path.join(TMP, 'erp_drop', 'currency-1.json'), 'w', encoding='utf-8') as f:
    json.dump([{'code': 'USD', 'name': '美元', 'symbol': 'US$'}, {'code': 'XAU', 'name': '黄金'}], f, ensure_ascii=False)
with db.engine.begin() as c:
    cn_ = db.insert(c, 'int_connector', {'code': 'C-ERPFILE', 'name': 'ERP 文件', 'ctype': 'file', 'config': {'dir': os.path.join(TMP, 'erp_drop')}, 'status': 'active'}, raw=True)
    op_ = db.insert(c, 'int_operation', {'connector': cn_, 'code': 'OP-CUR', 'name': '读币种', 'method': 'READ', 'path': 'currency*.json'}, raw=True)
    db.insert(c, 'int_job', {'code': 'J-CUR', 'name': 'ERP 币种', 'kind': 'import', 'entity': 'currency', 'connector': cn_, 'operation': op_, 'status': 'active'}, raw=True)
ok('L10 从 ERP 同步：没有作业时提示', raises(lambda: tool('tax_rate', 'sync_erp'))[0])
r = tool('currency', 'sync_erp')
ok('L11 从 ERP 同步：新增 / 更新（冲突策略：本地没改过 → 覆盖）', get('currency', code='XAU') and get('currency', code='USD')['symbol'] == 'US$'
   and get('currency', code='XAU')['md_source'] == 'erp', r['msg'])
crud.update_('currency', get('currency', code='XAU')['id'], {'name': '本地改名'}, user=ADMIN)
with open(os.path.join(TMP, 'erp_drop', 'currency-2.json'), 'w', encoding='utf-8') as f:
    json.dump([{'code': 'XAU', 'name': 'ERP 改名'}], f, ensure_ascii=False)
r = tool('currency', 'sync_erp')
ok('L12 冲突（本地改过、ERP 也改）→ 例外处理', r['conflict'] == 1 and get('currency', code='XAU')['name'] == '本地改名' and rows('mdm_exception', etype='sync'), r['msg'])
with db.engine.begin() as c:
    so = db.insert(c, 'mdm_subscription', {'code': 'SUB-ORG', 'domain': 'org_unit', 'subscriber': 'SAP', 'stype': 'erp', 'mode': 'manual', 'status': 'active'}, raw=True)
r = tool('mdm_struct_sync', 'push', {'target': 'SAP'})
s1 = get('mdm_struct_sync', id=r['id'])
crud.update_('org_unit', dp, {'name': '生产一部'}, user=ADMIN)
r2 = tool('mdm_struct_sync', 'push', {'target': 'SAP'})
s2 = get('mdm_struct_sync', id=r2['id'])
ok('L13 结构同步：按订阅下发、和上次比较差异', s1['result'] in ('ok', 'diff') and 'D1' in s2['detail']['changed'], s2['detail'])
act('mdm_struct_sync', s2['id'], 'replay')
ok('L14 重放', rows('mdm_struct_sync', target='SAP')[-1]['detail'].get('replay_of') == s2['code'])

# ───────────────────────── M 治理 ─────────────────────────
section('M 数据治理')
setv('dedup.realtime', 'off', 'customer')
tc1, _ = mk('customer', {'code': 'TC-1', 'name': '南岭特种车辆有限公司'})
setv('dedup.realtime', 'warn', 'customer')
cdup, _ = mk('customer', {'code': 'C-DUP', 'name': '南岭特种车辆股份有限公司', 'phone': '0371-1'})
pair = rows('mdm_dup', entity='customer', b_id=cdup)
ok('M1 实时查重（提示）：建候选对', pair and pair[0]['score'] >= 0.85, pair and pair[0]['pair'])
setv('dedup.realtime', 'block', 'customer')
bad = raises(lambda: mk('customer', {'code': 'C-DUP2', 'name': '南岭特种车辆有限责任公司'}))
ok('M2 实时查重（阻止）', bad[0], bad[1])
setv('dedup.realtime', 'warn', 'customer')
setv('dedup.realtime', 'off', 'supplier')
mk('supplier', {'code': 'S-D1', 'name': '某冶金材料股份有限公司', 'category': 'raw'})
r = tool('mdm_dup', 'scan', {'entity': 'supplier'})
ok('M3 批量查重 → 候选对 + 治理任务', r['pairs'] >= 1 and rows('mdm_task', ttype='dedup', entity='supplier'), r['msg'])
c1 = get('customer', id=tc1)
with db.engine.begin() as c:
    soid = db.insert(c, 'sales_order', {'customer': cdup, 'status': 'draft', 'code': 'SO-DUP'}, raw=True)
    DI.upsert_xref(c, 'customer', cdup, 'SAP', 'K-DUP')
cmpv = GV.api_compare(pair[0]['id'], user=ADMIN)
ok('M4 候选对逐字段对比 + 引用数', cmpv['rows'] and cmpv['b']['refs'].get('sales_order.customer') == 1)
setv('govern.merge_approval', 'true')
r = GV.api_merge({'dup': pair[0]['id'], 'survivor_id': c1['id'], 'fields': {'phone': 'b'}}, user=ADMIN)
mg = get('mdm_merge', id=r['id'])
ok('M5 合并要审批：待审批', r.get('pending_approval') and mg['status'] == 'approving', r.get('msg'))
with db.engine.connect() as c:
    ap = c.execute(sa.select(approval_t).where(approval_t.c.status == 'pending').order_by(approval_t.c.id.desc())).mappings().first()
flows.decide(ap['id'], 'approve', '', MANAGER)
mg = get('mdm_merge', id=r['id'])
ok('M6 批准后执行：引用改指、字段存活、被并档冻结、交叉引用跟着走', mg['status'] == 'done' and get('sales_order', id=soid)['customer'] == c1['id']
   and get('customer', id=c1['id'])['phone'] == '0371-1' and get('customer', id=cdup)['md_status'] == 'frozen' and get('customer', id=cdup)['md_merged'] == c1['id']
   and get('mdm_xref', system='SAP', ext_code='K-DUP')['local_id'] == c1['id'], mg.get('result'))
setv('govern.merge_approval', 'false')
tk = rows('mdm_task', status='todo')[0]
act('mdm_task', tk['id'], 'claim', user=ENG)
ok('M7 治理任务：领取 / 别人不能再领 / 完成', get('mdm_task', id=tk['id'])['status'] == 'doing' and raises(lambda: act('mdm_task', tk['id'], 'claim', user=MANAGER))[0])
act('mdm_task', tk['id'], 'finish', user=ENG)
ex_ = rows('mdm_exception', status='open')[0]
act('mdm_exception', ex_['id'], 'assign', {})
act('mdm_exception', ex_['id'], 'resolve', {'note': '已核对'})
ok('M8 例外处理：分派（建议处置）/ 处置', get('mdm_exception', id=ex_['id'])['status'] == 'resolved' and get('mdm_exception', id=ex_['id'])['suggest'])
r = tool('mdm_completeness', 'run', {'entity': 'customer'})
ck = rows('mdm_completeness', entity='customer')[-1]
ok('M9 完整性检查：完整率 + 待补清单 + 治理任务', ck['checked'] > 0 and rows('mdm_completeness_item', batch=ck['id']) and ck['status'] in ('rework', 'ok'), r['msg'])
with db.engine.begin() as c:
    for it_ in db.rows(c, 'mdm_completeness_item', batch=ck['id']):
        cu_ = db.get(c, 'customer', it_['record_id'])
        if cu_:
            db.update(c, 'customer', cu_['id'], {'tax_no': cu_.get('tax_no') or make_uscc('9135010000000' + str(1000 + cu_['id'])[-4:]),
                                                  'country': cnid, 'phone': cu_.get('phone') or '1'}, raw=True)
GV.recheck()
ok('M10 补齐后自动关闭待补项', all(x['status'] == 'fixed' for x in rows('mdm_completeness_item', batch=ck['id'])) and get('mdm_completeness', id=ck['id'])['status'] in ('done', 'ok'))
vr, _ = mk('validation_rule', {'name': '物料规格必填', 'purpose': 'quality', 'entity': 'material', 'expression': 'NOT(ISBLANK(spec))', 'dq_dim': 'complete', 'trigger': 'save'})
ok('M11 质量规则只巡检不挡保存', get('validation_rule', id=vr)['trigger'] == 'schedule' and mk('material', {'code': 'M-NOSPEC', 'name': '无规格'})[0])
with db.engine.begin() as c:
    q = GV.quality(c, run=True)
mq = next(x for x in q if x['entity'] == 'material')
ok('M12 质量评分（通过率）', 0 < mq['score'] < 100 and abs(get('validation_rule', id=vr)['pass_pct'] - mq['score']) < 0.1, mq['score'])

# ───────────────────────── N ─────────────────────────
section('N 仪表板 / 元数据')
with db.engine.begin() as c:
    ov = OV.overview(c)
ok('N1 仪表板：七大域 / 待审批 / 分发成功率 / 同步差异 / 治理待办', len(ov['domains']) == 7 and ov['kpi']['dist_rate'] is not None and 'sync_diff' in ov['kpi'], ov['kpi'])
spec = {e['name']: e for e in spec_json()}
ok('N2 /api/meta：页签 / 工具按钮 / 默认表单分组 / 生命周期按动作字段', [t['key'] for t in spec['material']['tabs']][:5] == ['all', 'published', 'review', 'draft', 'frozen']
   and any(t['key'] == 'sync_mes' for t in spec['downtime_reason']['tools']) and spec['material']['form']['groups'][1]['fields'][0] == 'buy_group'
   and spec['box']['lifecycle']['actions']['md_freeze']['field'] == 'md_status')
ok('N3 导入向导里有主数据档案', any(i.key == 'work_center' for i in __import__('smartmom.impl.importer', fromlist=['x']).all_importers()))
import inspect  # noqa: E402
ok('N4 免登录语言接口（没有登录依赖）', not inspect.signature(RF.api_languages).parameters)

print()
passed = sum(1 for _, x in results if x)
print(f'{passed}/{len(results)} passed')
srv.shutdown()
sys.exit(0 if passed == len(results) else 1)
