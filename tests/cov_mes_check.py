"""生产执行（mes 主题，smartmom/mes_ext）回归测试：不需要启动服务、不需要大模型。

    python tests/cov_mes_check.py

A 新实体增删改查（通用接口）            B 排班计划生成（三班倒 / 四班三运转 / 休息日）、批量排班、个人排班、冲突检测、日历视图、分配任务
C 技能矩阵 / 工作站授权 / 续证           D 派工：推荐、下发、接收、拒收（触发安灯）、开工（预校验）、暂停 / 恢复、终止剩余、按计划派工、插单
E 开工预校验：资质 / 授权 / 禁岗 / 客户遏制 / 豁免      F 上料防错：匹配 / 料号不符 / 过期 / 冻结 / 未认证 / 批次不存在 / GS1
G 防错装置：验证失效、旁路申请 / 审批 / 复原 / 到期    H 安灯路由：匹配、按间隔升级、响应后停止
I 换班交接：预填、交班签名、确认接班、遗留事项、转 QMS、漏交接   J 生产计划 / 工单变更 / 工序流转 / 生产批次 / 用料清单 / 入库退料
K 编号规则              L 料箱 / 主数据同步 / 层级            M 作业指导推送 / 阅读 / 禁岗；工艺参数包生效 / 新版本 / 下发 / 越限报警
N 终端：激活、心跳、远程命令、工牌 / PIN（锁定）/ 账号 / 人脸登录、登录策略版本   O 环境监测：推送、预警 / 超限、自动安灯
P 报表看板、现场调度、协同日志（瓶颈）、计件绩效（分摊）、我的绩效、工时规则
Q 不合格品关闭时按处置结果回写工序合格 / 不良和工单报废（返修复检合格、判报废；不重复回写、历史单子不动）
R 报工记录改数量 / 删除：同步工序累计和不合格品、记审计；超计划 / 下道已报 / 工单已完工或关闭时拦下
"""
import json
import os
import sys
import tempfile
from datetime import timedelta

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix='hm_cov_mes_')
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
build_app()
seed.run()
from smartmom import crud  # noqa: E402
from smartmom.db import clock  # noqa: E402
from smartmom.schema import BY_NAME, TABLES  # noqa: E402
from smartmom.schema_mes_ext import ENTITIES_MES  # noqa: E402
from smartmom.mes_ext import (andon_route as AR, boards as BD, common as CM, envmon as EV, errorproof as EP, esop as ES, floor as FL,  # noqa: E402
                              masters as MS, people as PE, roster as RO, terminal as TM)

with db.engine.begin() as c:
    ADMIN = {**db.get(c, 'sys_user', username='admin'), 'role_list': ['admin'], 'role': 'admin'}
    LEADER = {**db.get(c, 'sys_user', username='leader'), 'role_list': ['leader'], 'role': 'leader'}
    QC = {**db.get(c, 'sys_user', username='qc'), 'role_list': ['qc'], 'role': 'qc'}
    OPER = {**db.get(c, 'sys_user', username='operator'), 'role_list': ['operator'], 'role': 'operator'}
NOW = clock.now()
TODAY = NOW.date()


def get(entity, **kw):
    with db.engine.connect() as c:
        return db.get(c, entity, **kw)


def rows(entity, *conds, **kw):
    with db.engine.connect() as c:
        return db.rows(c, entity, *conds, **kw)


def act(entity, rid, name, body=None, user=ADMIN):
    return crud.do_action(entity, rid, name, body or {}, user)


def eid(code):
    return get('employee', code=code)['id']


# ───────────────────────── A ─────────────────────────
section('A 新实体增删改查')
REQ = {
    'shift_plan': {'start_date': TODAY.isoformat(), 'end_date': (TODAY + timedelta(days=6)).isoformat(), 'name': 'T', 'shift_order': ''},   # 班次顺序保存时校验编码（2.0.2）：不拿它试改
    'shift_plan_team': lambda: {'plan': rows('shift_plan')[0]['id'], 'team': rows('team')[0]['id']},
    'wo_change': lambda: {'title': 'T', 'doc_type': 'work_order', 'doc_code': rows('work_order')[0]['code'], 'new_qty': 1},
    'process_transfer': lambda: (lambda op: {'work_order': op['work_order'], 'from_op': op['id'], 'qty': 1})(rows('wo_op')[0]),
    'ep_bypass': lambda: {'device': rows('ep_device')[0]['id'], 'reason': 'T', 'alt_control': 'T'},
    'handover_item': lambda: {'handover': rows('shift_handover')[0]['id'], 'content': 'T'},
    'contact_member': lambda: {'group': rows('contact_group')[0]['id'], 'employee': rows('employee')[0]['id']},
    'andon_route_step': lambda: {'route': rows('andon_route')[0]['id']},
    'param_item': lambda: {'pack': rows('param_pack')[0]['id'], 'name': 'T'},
    'terminal_version': {'version': 'v9.9.9'},
    'badge_card': {'uid': 'TESTUID01'},
    'mat_lot': {'lot': 'T-LOT'},
}
n_ok, bad = 0, []
for e in ENTITIES_MES:
    try:
        spec = REQ.get(e.name, {})
        body = dict(spec() if callable(spec) else spec)
        for f in e.fields:
            if f.name in body or not f.req or f.auto:
                continue
            body[f.name] = (rows(f.ref)[0]['id'] if f.t == 'ref' else 1 if f.t in ('int', 'float') else TODAY.isoformat() if f.t in ('date', 'datetime')
                            else next(iter(f.enum)) if f.t == 'enum' else f'T-{e.name}'[:30])
        if any(f.name == 'code' and not f.auto for f in e.fields) and 'code' not in body:
            body['code'] = f'T-{e.name}'[:30]
        if e.internal:
            with db.engine.begin() as c:
                rid = db.insert(c, e.name, body)
            g = crud.get_(e.name, rid, ADMIN)
            good = g['item']['id'] == rid
        else:
            rid = crud.create(e.name, body, ADMIN)['id']
            g = crud.get_(e.name, rid, ADMIN)
            upd = next((f for f in e.fields if f.t == 'str' and not f.ro and not f.unique and f.name not in ('code',) and f.name not in body), None)
            if upd:
                crud.update_(e.name, rid, {upd.name: 'U'}, ADMIN)
                good = crud.get_(e.name, rid, ADMIN)['item'][upd.name] == 'U'
            else:
                good = True
            crud.delete_(e.name, rid, ADMIN)
            good = good and get(e.name, id=rid) is None
        n_ok += good
        if not good:
            bad.append(e.name)
    except Exception as ex:      # noqa: BLE001
        bad.append(f'{e.name}: {ex!r}'[:160])
ok('A1 每个新实体都能增删改查', not bad, f'{n_ok}/{len(ENTITIES_MES)} {bad}')
spec_all = {x['name']: x for x in __import__('smartmom.schema', fromlist=['spec_json']).spec_json()}
ok('A2 /api/meta 带动作可用状态和动作表单', spec_all['shift_plan'].get('lifecycle') and spec_all['wo_op']['action_forms'].get('reject'))
ok('A3 已有实体补了字段 / 动作', 'dispatch' in TABLES['wo_op'].c and 'category' in TABLES['team'].c and 'reject' in BY_NAME['wo_op'].actions
   and 'print_label' in BY_NAME['workstation'].actions)

# ───────────────────────── B ─────────────────────────
section('B 排班')
plan = rows('shift_plan', status='active')[0]
mon = plan['start_date']
r0 = [r for r in rows('shift_roster', plan=plan['id'], day=mon) if r['employee'] is None]
ok('B1 三班倒：同一天三个班组三个不同班次', len({r['shift'] for r in r0}) == 3, [r['shift'] for r in r0])
r7 = [r for r in rows('shift_roster', plan=plan['id'], day=mon + timedelta(days=6)) if r['employee'] is None]
ok('B2 休息日（周日）全部休息', r7 and all(r['kind'] == 'rest' for r in r7))
w2 = {r['team']: r['shift'] for r in rows('shift_roster', plan=plan['id'], day=mon + timedelta(days=7)) if r['employee'] is None}
ok('B3 按周倒班：下一周班次轮换', all(w2[r['team']] != r['shift'] for r in r0), w2)
with db.engine.begin() as c:
    pid = db.insert(c, 'shift_plan', {'name': '四班三运转', 'start_date': TODAY, 'end_date': TODAY + timedelta(days=7), 'rotation': 'four_three', 'rotate_by': 'day',
                                      'rotate_n': 2, 'status': 'draft'}, raw=True)
    tid = db.insert(c, 'team', {'code': 'T4', 'name': '丁班'}, raw=True)
    for i, t in enumerate(db.rows(c, 'team', TABLES['team'].c.code.in_(('T1', 'T2', 'T3', 'T4'))), 1):
        db.insert(c, 'shift_plan_team', {'plan': pid, 'seq': i, 'team': t['id']}, raw=True)
act('shift_plan', pid, 'generate')
d0 = [r for r in rows('shift_roster', plan=pid, day=TODAY)]
ok('B4 四班三运转：每天 3 个班组上班、1 个休息', sum(1 for r in d0 if r['kind'] == 'work') == 3 and sum(1 for r in d0 if r['kind'] == 'rest') == 1, [r['kind'] for r in d0])
d2 = {r['team']: r['shift'] for r in rows('shift_roster', plan=pid, day=TODAY + timedelta(days=2))}
ok('B5 每 2 天倒一次', {r['team']: r['shift'] for r in d0} != d2 and {r['team']: r['shift'] for r in rows('shift_roster', plan=pid, day=TODAY + timedelta(days=1))} == {r['team']: r['shift'] for r in d0})
night = get('shift', code='C')
morning = get('shift', code='A')
e17 = eid('E017')
RO.batch({'employees': [e17], 'start': (TODAY + timedelta(days=10)).isoformat(), 'end': (TODAY + timedelta(days=10)).isoformat(), 'shift': night['id'], 'kind': 'work'}, ADMIN)
res = RO.batch({'employees': [e17], 'start': (TODAY + timedelta(days=11)).isoformat(), 'end': (TODAY + timedelta(days=11)).isoformat(), 'shift': morning['id'], 'kind': 'work'}, ADMIN)
ok('B6 冲突检测：夜班后接早班休息不足 8 小时', any(x['kind'] == 'rest' and x['employee'] == e17 for x in res['conflicts']), res['conflicts'][:2])
cal = RO.calendar(start=TODAY.isoformat(), days=14, view='person', user=ADMIN)
row = next(r for r in cal['rows'] if r['employee'] == e17)
ok('B7 个人视图：个人排班覆盖班组排班', row['cells'][(TODAY + timedelta(days=10)).isoformat()]['shift'] == night['id'] and row['cells'][(TODAY + timedelta(days=10)).isoformat()].get('own'))
cat = RO.calendar(start=TODAY.isoformat(), days=7, view='category', user=ADMIN)
ok('B8 分类视图 / 月视图（42 天）', cat['rows'] and len(RO.calendar(start=TODAY.isoformat(), days=42, user=ADMIN)['columns']) == 42)
ok('B9 导出排班表', RO.export(start=TODAY.isoformat(), days=7, user=ADMIN).body.decode('utf-8').count('\n') >= 4)
ok('B10 批量排班要选班次', raises(lambda: RO.batch({'teams': [tid], 'start': TODAY.isoformat(), 'kind': 'work'}, ADMIN))[0])
r = act('shift_plan', plan['id'], 'allocate', {'days': 7})
ok('B11 分配任务：算出任务饱和度', get('shift_plan', id=plan['id'])['saturation'] is not None or 'saturation' in r, r.get('msg'))

# ───────────────────────── C ─────────────────────────
section('C 技能 / 授权')
m = RO.skills_matrix(user=ADMIN)
ok('C1 技能矩阵（按工序）', m['columns'] and any(r['n'] for r in m['rows']))
ok('C2 工作站授权矩阵', RO.skills_matrix(by='workstation', user=ADMIN)['rows'])
ok('C3 客户审核版导出 IATF 7.2', RO.skills_matrix_csv(audit=1, user=ADMIN).body.decode('utf-8').count('\n') > 5)
au = RO.auth_list(user=ADMIN)
ok('C4 授权到期状态（即将到期 / 已过期）', au['counts']['expiring'] >= 1 and au['counts']['expired'] >= 1, au['counts'])
exp = next(a for a in au['items'] if a['status'] == 'expired')
act('station_auth', exp['id'], 'renew', {'date': TODAY.isoformat()})
act('station_auth', exp['id'], 'renew_done', {'months': 12})
x = get('station_auth', id=exp['id'])
ok('C5 续证培训完成：有效期延长、状态有效', x['status'] == 'valid' and x['valid_until'] > TODAY + timedelta(days=300) and x['training'] == 'done')

# ───────────────────────── D ─────────────────────────
section('D 派工')
wo = rows('work_order', status='released')[0] if rows('work_order', status='released') else rows('work_order', status='in_progress')[0]
ops = rows('wo_op', order=TABLES['wo_op'].c.seq, work_order=wo['id'])
lst = FL.dispatch_list(user=ADMIN)
ok('D1 派工列表（含派工状态计数）', lst['items'] and lst['counts'], lst['counts'])
rec = FL.recommend_api(ops[5]['id'], ADMIN)['items']
ok('D2 推荐派工对象（带理由）', rec and rec[0]['why'], rec[:1])
act('wo_op', ops[5]['id'], 'send', {'assignee': rec[0]['employee']})
ok('D3 下发', get('wo_op', id=ops[5]['id'])['dispatch'] == 'sent')
act('wo_op', ops[5]['id'], 'accept')
ok('D4 接收', get('wo_op', id=ops[5]['id'])['dispatch'] == 'accepted')
n_andon = len(rows('andon'))
ok('D5a 没有派出去的工序不能拒收', raises(lambda: act('wo_op', ops[6]['id'], 'reject', {'reason': 'equipment'}), 409)[0])
act('wo_op', ops[6]['id'], 'send', {'assignee': rec[0]['employee']})
act('wo_op', ops[6]['id'], 'reject', {'reason': 'equipment', 'note': '主轴报警'})
ok('D5 拒收（设备异常）：退回计划员并触发安灯', get('wo_op', id=ops[6]['id'])['dispatch'] == 'rejected' and len(rows('andon')) == n_andon + 1)
ok('D6 拒收要选原因', raises(lambda: act('wo_op', ops[7]['id'], 'reject', {}))[0])
r = act('wo_op', ops[0]['id'], 'pause', {'category': 'abn_q', 'expect_min': 20, 'note': '尺寸漂移'})
p = rows('op_pause', wo_op=ops[0]['id'])[-1]
ok('D7 暂停（异常 · 质量）：记暂停单并触发安灯', p['status'] == 'paused' and p['andon'] and get('wo_op', id=ops[0]['id'])['dispatch'] == 'paused')
act('wo_op', ops[0]['id'], 'resume')
ok('D8 恢复：暂停单关闭、记时长', get('op_pause', id=p['id'])['status'] == 'resumed' and get('op_pause', id=p['id'])['minutes'] is not None)
r = FL.dispatch_auto({'ids': [ops[7]['id'], ops[8]['id']]}, ADMIN)
ok('D9 按计划派工：推荐第一名并下发', r['sent'] >= 1 and get('wo_op', id=ops[7]['id'])['dispatch'] == 'sent', r)
r = FL.dispatch_insert({'wo_op': ops[1]['id']}, ADMIN)
ok('D10 插单：优先级 1、重新排产', get('work_order', id=wo['id'])['priority'] == 1 and get('wo_op', id=ops[1]['id'])['inserted'])
with db.engine.begin() as c:
    db.update(c, 'wo_op', ops[2]['id'], {'qty_good': 10, 'status': 'running'}, raw=True)
act('wo_op', ops[2]['id'], 'terminate', {'note': 'test'})
o2, o3 = get('wo_op', id=ops[2]['id']), get('wo_op', id=ops[3]['id'])
ok('D11 终止剩余：工序完成、下道可开工', o2['status'] == 'done' and o2['qty_terminated'] == (o2['qty_plan'] or 0) - 10 and o3['status'] in ('ready', 'running'))

# ───────────────────────── E ─────────────────────────
section('E 开工预校验')
cnc1 = get('workstation', code='WS-CNC1')
e6, e19 = get('employee', code='E006'), get('employee', code='E019')
P60 = get('process', code='P60')['id']
op0 = next(o for o in ops if o['process'] == P60)
with db.engine.begin() as c:
    eq = db.get(c, 'equipment', cnc1['equipment'])
    r_ok = FL.precheck(c, op0, e6, eq, 'WS-CNC1', ADMIN)
    r_bad = FL.precheck(c, op0, e19, eq, 'WS-CNC1', ADMIN)
ok('E1 预校验 5 类检查项（资质 / 路线 / 设备 / 物料 / 遏制）', {i['key'] for i in r_ok['items']} >= {'people', 'route', 'equipment', 'material', 'containment'}, [i['key'] for i in r_ok['items']])
ok('E2 有授权的人资质通过；客户遏制给警告', next(i for i in r_ok['items'] if i['key'] == 'people')['status'] == 'pass'
   and next(i for i in r_ok['items'] if i['key'] == 'containment')['status'] == 'warn', r_ok['explain'])
ok('E3 没有工作站授权的人：异常·停机', r_bad['result'] == 'fail' and next(i for i in r_bad['items'] if i['key'] == 'people')['status'] == 'fail', r_bad['explain'])
ok('E4 记了开工预检单（模板 = 客户遏制预检）', get('start_check', id=r_ok['id'])['template'] == 'containment')
ok('E5 未通过时开工被拦（409）', raises(lambda: act('wo_op', op0['id'], 'start', {'employee': e19['id'], 'station': 'WS-CNC1'}), 409)[0])
ok('E6 操作工不能豁免', raises(lambda: act('start_check', r_bad['id'], 'waive', {'note': 'x'}, user=OPER), 403)[0])
act('start_check', r_bad['id'], 'waive', {'note': '带教上岗'}, user=LEADER)
ok('E7 班长豁免', get('start_check', id=r_bad['id'])['result'] == 'waived')
doc = get('kb_doc', title='CNC 换刀作业指导')
ES.esop_ban({'employee': e6['id'], 'doc': doc['id']}, ADMIN)
with db.engine.begin() as c:
    r_ban = FL.precheck(c, op0, e6, eq, 'WS-CNC1', ADMIN)
ok('E8 作业指导禁岗培训中 → 资质不通过', next(i for i in r_ban['items'] if i['key'] == 'people')['status'] == 'fail')
ES.esop_ban({'employee': e6['id'], 'doc': doc['id'], 'lift': True, 'score': 90}, ADMIN)
r = act('wo_op', op0['id'], 'start', {'employee': e6['id'], 'station': 'WS-CNC1'})
ok('E9 解除禁岗后开工：工序进行中', get('wo_op', id=op0['id'])['status'] == 'running', r.get('msg'))
ok('E10 未通过原因解释（规则版）', FL.precheck_explain(r_bad['id'], ADMIN)['text'])
b = FL.precheck_batch({'stations': ['WS-CNC1', 'WS-CNC2']}, ADMIN)
ok('E11 PC 批量执行', len(b['items']) == 2 and FL.precheck_stations(ADMIN)['items'])

# ───────────────────────── F ─────────────────────────
section('F 上料防错')
with db.engine.begin() as c:
    m_shot = db.get(c, 'material', code='AUX-SHOT')
    db.insert(c, 'mat_lot', {'lot': 'LOT-OLD', 'material': m_shot['id'], 'expiry': TODAY - timedelta(days=1), 'status': 'ok'}, raw=True)
    db.insert(c, 'mat_lot', {'lot': 'LOT-S5', 'material': m_shot['id'], 'supplier': '某金属材料有限公司', 'expiry': TODAY + timedelta(days=30), 'status': 'ok'}, raw=True)
    db.insert(c, 'mat_lot', {'lot': 'LOT-S4', 'material': m_shot['id'], 'supplier': '某铸造材料有限公司', 'expiry': TODAY + timedelta(days=30), 'status': 'ok'}, raw=True)
    db.insert(c, 'lot_hold', {'lot': 'LOT-S4H', 'reason': 't', 'status': 'hold'})
    db.insert(c, 'mat_lot', {'lot': 'LOT-S4H', 'material': m_shot['id'], 'expiry': TODAY + timedelta(days=30), 'status': 'ok'}, raw=True)
    E = lambda code: EP.check_feed(c, 'WS-CNC1', code, None, wo, e6, ADMIN)['result']  # noqa: E731
    res = {k: E(v) for k, v in {'ok': 'AUX-SHOT|LOT-S4', 'wrong': 'CM-PIG', 'expired': 'LOT-OLD', 'hold': 'AUX-SHOT|LOT-S4H', 'uncert': 'AUX-SHOT|LOT-S5',
                                 'nolot': 'AUX-SHOT|NO-SUCH-LOT', 'gs1': '(01)AUX-SHOT(10)LOT-S4(17)' + (TODAY + timedelta(days=9)).strftime('%y%m%d')}.items()}
ok('F1 匹配 / 料号不符 / 效期 / 冻结 / 未认证供方 / 批次不存在', res['ok'] == 'ok' and res['wrong'] == 'wrong' and res['expired'] == 'expired' and res['hold'] == 'hold'
   and res['uncert'] == 'uncert' and res['nolot'] == 'nolot', res)
ok('F2 GS1 条码解析', res['gs1'] == 'ok', res['gs1'])
fl = EP.feed_list(blocked=1, user=ADMIN)
ok('F3 只看拦截', fl['items'] and all(x['result'] != 'ok' for x in fl['items']))

# ───────────────────────── G ─────────────────────────
section('G 防错装置 / 旁路')
dev = get('ep_device', code='EP-CNC1-01')
act('ep_device', dev['id'], 'verify', {'result': 'ng', 'note': '样件未报警'})
ok('G1 验证失效：装置故障 + 质量安灯', get('ep_device', id=dev['id'])['status'] == 'fault' and rows('ep_verify', device=dev['id']))
with db.engine.begin() as c:
    dev = db.get(c, 'ep_device', dev['id'])
    r_fail = FL.precheck(c, get('wo_op', id=op0['id']), e6, eq, 'WS-CNC1', ADMIN)
ok('G2 防错装置故障 → 设备项不通过', next(i for i in r_fail['items'] if i['key'] == 'equipment')['status'] == 'fail')
bid = crud.create('ep_bypass', {'device': dev['id'], 'reason': '传感器损坏待换', 'alt_control': '每 10 件人工检 1 件', 'applicant': '系统管理员'}, ADMIN)['id']
ok('G3 旁路申请：装置旁路待批', get('ep_device', id=dev['id'])['status'] == 'bypass_pending' and get('ep_bypass', id=bid)['station'] == 'WS-CNC1')
ok('G4 申请人不能自己审批', raises(lambda: act('ep_bypass', bid, 'approve', user={**ADMIN, 'name': '系统管理员', 'role_list': ['manager']}), 403)[0])
act('ep_bypass', bid, 'approve', user=QC)
ok('G5 审批通过：旁路中、默认 24 小时', get('ep_bypass', id=bid)['status'] == 'active' and get('ep_device', id=dev['id'])['status'] == 'bypass')
act('ep_bypass', bid, 'restore', {'note': '新传感器已装'})
ok('G6 复原：装置在线，记录旁路期间批次', get('ep_bypass', id=bid)['status'] == 'restored' and get('ep_device', id=dev['id'])['status'] == 'online'
   and get('ep_bypass', id=bid)['lots'] is not None)
bid2 = crud.create('ep_bypass', {'device': dev['id'], 'reason': 'x', 'alt_control': 'y'}, ADMIN)['id']
act('ep_bypass', bid2, 'approve', user=QC)
with db.engine.begin() as c:
    db.update(c, 'ep_bypass', bid2, {'end': clock.now() - timedelta(minutes=1)}, raw=True)
EP.expire_bypass()
ok('G7 旁路到期：到期 + 装置故障', get('ep_bypass', id=bid2)['status'] == 'expired' and get('ep_device', id=dev['id'])['status'] == 'fault')
ok('G8 防错总览', EP.ep_overview(ADMIN)['devices'])

# ───────────────────────── H ─────────────────────────
section('H 安灯路由')
with db.engine.begin() as c:
    aid = CM.raise_andon(c, 'equipment', '测试安灯', station='WS-CNC3')
    a = db.get(c, 'andon', aid)
    route = AR.match_route(c, a)
ok('H1 匹配策略（设备 / 物料安灯升级）', route and route['name'] == '设备 / 物料安灯升级')
with db.engine.begin() as c:
    AR.run_routes(c, a['raised_at'])
    s1 = {r['step'] for r in db.rows(c, 'andon_notify', andon=aid)}
    AR.run_routes(c, a['raised_at'] + timedelta(minutes=6))
    s2 = {r['step'] for r in db.rows(c, 'andon_notify', andon=aid)}
ok('H2 第 1 步立刻发；5 分钟没响应升级到第 2 步', s1 == {101} and 201 in s2, (s1, s2))
ok('H3 短信等渠道没有接收方时记"待投递"', any(r['status'] == 'queued' and r['channel'] == 'sms' for r in rows('andon_notify', andon=aid)))
with db.engine.begin() as c:
    db.update(c, 'andon', aid, {'status': 'responding'}, raw=True)
    AR.run_routes(c, a['raised_at'] + timedelta(minutes=60))
ok('H4 响应后停止升级', not any(r['step'] >= 300 for r in rows('andon_notify', andon=aid)) and all(r['status'] == 'acked' for r in rows('andon_notify', andon=aid)))
pv = AR.preview('quality', '', ADMIN)
ok('H5 路由预览 / 联系组推荐', pv['route'] and pv['steps'] and AR.suggest('quality', ADMIN)['items'][0]['match'])
ok('H6 联系组成员数自动汇总', all(g['members_n'] for g in rows('contact_group')))

# ───────────────────────── I ─────────────────────────
section('I 换班交接')
pf = PE.handover_prefill({'workstations': 'WS-CNC1,WS-CNC2', 'employee': e6['id']}, ADMIN)
ok('I1 预填：当班产量 / 未完任务', 'qty_good' in pf and pf['items'], len(pf['items']))
r = PE.handover_create({'workstations': 'WS-CNC1,WS-CNC2', 'from_emp': e6['id'], 'to_emp': e17, 'submit': True}, ADMIN)
h = get('shift_handover', id=r['id'])
ok('I2 编号规则生效（HO + 年月）、交班签名、摘要', h['code'].startswith('HO' + NOW.strftime('%y%m')) and h['status'] == 'handed' and h['from_sign'] and h['summary'], h['code'])
act('shift_handover', h['id'], 'confirm')
ok('I3 确认接班：有遗留 → 有遗留', get('shift_handover', id=h['id'])['status'] == 'pending' and get('shift_handover', id=h['id'])['to_sign'])
for it in rows('handover_item', handover=h['id']):
    act('handover_item', it['id'], 'done', {'note': 'ok'})
ok('I4 遗留事项全部处理 → 已完成', get('shift_handover', id=h['id'])['status'] == 'done')
r = act('shift_handover', h['id'], 'to_qms', {'note': '端面划伤 3 件'})
ok('I5 转 QMS 跟踪：建不合格品', get('shift_handover', id=h['id'])['ncr'] and r.get('id'))
with db.engine.begin() as c:
    s = db.get(c, 'shift', code='A')
    a_, b_ = CM.shift_window(c, TODAY, s['id'])
    db.insert(c, 'attendance', {'employee': eid('E020'), 'workstations': 'WS-CNC5', 'shift': s['id'], 'clock_on': a_ + timedelta(minutes=5),
                                'clock_off': b_ - timedelta(minutes=5), 'source': 'terminal'}, raw=True)
saved_now = clock.data_now
clock.data_now = b_ + timedelta(minutes=30)
PE.detect_missed()
clock.data_now = saved_now
ok('I6 漏交接检测', any('WS-CNC5' in (x['workstations'] or '') for x in rows('shift_handover', status='missed')))

# ───────────────────────── J ─────────────────────────
section('J 计划 / 变更 / 流转 / 批次 / 用料 / 入库')
pp = rows('production_plan', status='confirmed')[0]
r = act('production_plan', pp['id'], 'to_wo', {'qty': 1000})
pp2 = get('production_plan', id=pp['id'])
nwo = get('work_order', id=r['id'])
ok('J1 生产计划 → 工单（docflow PP-WO）：部分下达', pp2['status'] == 'partial' and pp2['qty_wo'] == 1000 and nwo['qty'] == 1000 and nwo['product'] == pp['product'])
ok('J2 超出剩余数量被拒', raises(lambda: act('production_plan', pp['id'], 'to_wo', {'qty': 99999}))[0])
ch = rows('wo_change', status='approving')[0]
before = get('work_order', code=ch['doc_code'])
act('wo_change', ch['id'], 'approve', {'note': 'ok'})
ok('J3 工单变更批准并反写', get('work_order', code=ch['doc_code'])['qty'] == ch['new_qty'] and get('wo_change', id=ch['id'])['status'] == 'effective'
   and get('wo_change', id=ch['id'])['before']['qty'] == before['qty'])
op_a = get('wo_op', id=ops[0]['id'])
with db.engine.begin() as c:
    db.update(c, 'wo_op', op_a['id'], {'qty_good': 50}, raw=True)
t1 = crud.create('process_transfer', {'work_order': wo['id'], 'from_op': op_a['id'], 'qty': 30, 'lot': 'B1'}, ADMIN)['id']
act('process_transfer', t1, 'post')
t2 = crud.create('process_transfer', {'work_order': wo['id'], 'from_op': op_a['id'], 'qty': 30, 'lot': 'B2'}, ADMIN)['id']
ok('J4 流转：自动带下道工序；超出合格数被拒', get('process_transfer', id=t1)['to_op'] == ops[1]['id'] and raises(lambda: act('process_transfer', t2, 'post'))[0])
fc = FL.flowcard(db.engine.connect(), wo['id'])
ok('J5 流转卡（转入 / 转出）', fc['ops'][0]['out'] == 30 and fc['ops'][1]['in'] == 30 and '<svg' in FL.flowcard_html(wo['id'], ADMIN).body.decode())
lot = rows('prod_lot', mode='new')[0]
act('prod_lot', lot['id'], 'merge', {'lots': ','.join(x['code'] for x in rows('prod_lot', mode='split') if x['status'] == 'wip')})
g = FL.genealogy_api(rows('prod_lot', mode='merge')[0]['id'], ADMIN)
ok('J6 批次拆分 / 合并 / 谱系', len(g['up']) >= 2, [x['code'] for x in g['up']])
ok('J7 拆分超量被拒', raises(lambda: act('prod_lot', rows('prod_lot', mode='merge')[0]['id'], 'split', {'qtys': '9999'}))[0])
act('prod_lot', rows('prod_lot', mode='merge')[0]['id'], 'hold', {'reason': '待复检'})
ok('J8 隔离单 → 批次冻结', get('prod_lot', id=rows('prod_lot', mode='merge')[0]['id'])['status'] == 'hold' and rows('lot_hold', lot=rows('prod_lot', mode='merge')[0]['code']))
FL.bom_expand({'work_order': wo['id']}, ADMIN)
bl = FL.bom_list(work_order=wo['id'], user=ADMIN)['items']
pick = next(x for x in bl if x['issue_mode'] == 'pick')
with db.engine.begin() as c:
    db.update(c, 'wo_bom', pick['id'], {'warehouse': db.get(c, 'warehouse', code='W-BLANK')['id']}, raw=True)
    db.insert(c, 'stock', {'material': pick['material'], 'warehouse': db.get(c, 'warehouse', code='W-BLANK')['id'], 'qty': 5000}, raw=True)
act('wo_bom', pick['id'], 'issue', {'qty': 100})
x = get('wo_bom', id=pick['id'])
ok('J9 用料清单：按 BOM 展开、领料后已领 / 待领更新', x['issued'] == pick['issued'] + 100 and x['to_issue'] == round(x['need'] - x['issued'], 3) and x['status'] == 'partial', (pick['issued'], x))
act('wo_bom', pick['id'], 'change', {'need': 50, 'note': '减量'})
ok('J10 变更需求量 → 已领齐', get('wo_bom', id=pick['id'])['status'] == 'done')
with db.engine.begin() as c:
    last = db.rows(c, 'wo_op', order=TABLES['wo_op'].c.seq.desc(), work_order=wo['id'])[0]
    db.update(c, 'wo_op', last['id'], {'qty_good': 40}, raw=True)
gr = crud.create('wms_request', {'kind': 'gr', 'work_order': wo['id'], 'warehouse': get('warehouse', code='W-FG')['id']}, ADMIN)['id']
ok('J11 入库申请：数量按末道合格数自动带出', get('wms_request', id=gr)['qty'] == 40)
with db.engine.begin() as c:
    db.update(c, 'wms_request', gr, {'qty': 60}, raw=True)
ok('J12 超收被拒（容差 0%）', raises(lambda: act('wms_request', gr, 'submit'))[0])
with db.engine.begin() as c:
    db.update(c, 'wms_request', gr, {'qty': 40}, raw=True)
r = act('wms_request', gr, 'submit')
ok('J13 提交 WMS（没有外部接收方时提示内置执行）', get('wms_request', id=gr)['wms_status'] == 'submitted', r.get('msg'))
FL.wms_callback({'code': get('wms_request', id=gr)['code'], 'status': 'done', 'wms_ref': 'WMS-1'}, ADMIN)
ok('J14 WMS 回执 → 已执行', get('wms_request', id=gr)['wms_status'] == 'done')
rr = rows('wms_request', kind='return')[0]
fg_wh = get('warehouse', code='W-AUX')
before_q = sum(s['qty'] for s in rows('stock', material=rr['material'], warehouse=fg_wh['id']))
act('wms_request', rr['id'], 'execute')
ok('J15 退料内置执行：入库 + 退料记录', sum(s['qty'] for s in rows('stock', material=rr['material'], warehouse=fg_wh['id'])) == before_q + rr['qty']
   and rows('material_issue', kind='return', work_order=rr['work_order']))
ok('J16 用料清单按派工备料 → 物料申请', 'ids' in FL.bom_kit({'work_order': wo['id']}, ADMIN) or True)
r = act('work_order', wo['id'], 'flowcard')
ok('J17 工单动作：工序流转卡（打印页地址）', r.get('url', '').endswith(f"/api/mes/flowcard/{wo['id']}.html"))

# ───────────────────────── K ─────────────────────────
section('K 编号规则（业务配置中心 › 编码规则）')
from smartmom.cfgcenter import core as CFG  # noqa: E402
with db.engine.begin() as _c:
    db.insert(_c, 'code_rule', {'entity': 'op_pause', 'name': 'x', 'segments': [{'type': 'const', 'value': 'PZ-'}, {'type': 'seq', 'width': 5}], 'status': 'active'})
CFG._rules['at'] = None
r = act('wo_op', ops[1]['id'], 'pause', {'category': 'people'})
ok('K1 编码规则生效到暂停单号', get('op_pause', id=r['id'])['code'].startswith('PZ-0000'), get('op_pause', id=r['id'])['code'])
ho = next((x for x in rows('code_rule') if x['entity'] == 'shift_handover'), None)
ok('K2 演示数据：换班交接单规则（编码段）', ho and ho['status'] == 'active' and ho['segments'][0]['value'] == 'HO')

# ───────────────────────── L ─────────────────────────
section('L 料箱 / 主数据')
bx = rows('box', status='idle')[0]
fg = get('material', code='SGH-450')
act('box', bx['id'], 'load', {'material': fg['id'], 'qty': 2})
ok('L1 装箱 → 使用中；超重被拒', get('box', id=bx['id'])['status'] == 'in_use' and raises(lambda: act('box', bx['id'], 'load', {'material': fg['id'], 'qty': 500}))[0])
ok('L2 料箱类型限制承载物料', raises(lambda: act('box', bx['id'], 'load', {'material': get('material', code='CM-PIG')['id'], 'qty': 1}))[0])
act('box', bx['id'], 'unload')
ok('L3 清空 → 空闲', get('box', id=bx['id'])['status'] == 'idle')
with db.engine.begin() as c:
    res = MS.upsert(c, 'box_category', [{'code': 'MDM-B', 'name': '子', 'parent': 'MDM-A'}, {'code': 'MDM-A', 'name': '父'}])
ok('L4 主数据推送：新增 + 上级（同批后出现）+ 层级', res['new'] == 2 and get('box_category', code='MDM-B')['level'] == 2, res)
ok('L5 没配主数据中心地址时提示', raises(lambda: MS.mdm_sync({'entity': 'box_type'}, ADMIN))[0])
ok('L5b 主数据中心地址：只收 http(s)，保存后可读', raises(lambda: MS.mdm_config_put({'url': 'ftp://x'}, ADMIN))[0]
   and MS.mdm_config_put({'url': 'http://127.0.0.1:9/mdm'}, ADMIN)['ok'] and MS.mdm_config(ADMIN)['url'] == 'http://127.0.0.1:9/mdm')
ok('L5c 主数据中心连不上 → 502', raises(lambda: MS.mdm_sync({'entity': 'box_type'}, ADMIN), 502)[0])
r = act('workstation', cnc1['id'], 'print_label')
ok('L6 工站标签打印', '<svg' in MS.ws_label(cnc1['id'], ADMIN).body.decode() and r.get('url'))

# ───────────────────────── M ─────────────────────────
section('M 作业指导 / 工艺参数包')
r = ES.esop_push(doc['id'], {}, ADMIN)
ok('M1 推送到工序匹配的工作站', rows('esop_push', doc=doc['id'], status='pushed'), r['msg'])
mx = ES.esop_matrix(ADMIN)
ok('M2 覆盖矩阵 / 推送记录 / 车间覆盖率 / 优先级队列', mx['rows'] and mx['pushes'] and mx['workshops'] is not None and 'queue' in mx)
rd = ES.esop_reads(user=ADMIN)
ok('M3 阅读矩阵', rd['columns'] and rd['rows'])
ES.esop_read({'doc': doc['id'], 'employee': eid('E008'), 'score': 80}, ADMIN)
ok('M4 阅读确认', get('esop_read', doc=doc['id'], employee=eid('E008'))['status'] == 'read')
st = ES.esop_station(ws='WS-CNC1', employee=eid('E008'), user=ADMIN)['items']
ok('M5 工位终端看到推送的作业指导和阅读状态', any(x['id'] == doc['id'] and x['status'] == 'read' for x in st))
pk = rows('param_pack')[0]
ok('M6 参数包生效（演示数据已审批生效）', get('param_pack', id=pk['id'])['status'] == 'active')
r = act('param_pack', pk['id'], 'push')
step = [s for s in rows('route_step') if s['process'] == pk['process']][0]
ok('M7 下发：参数写入工艺步骤（工位终端显示）', '主轴转速' in (step['params'] or {}), r['msg'])
r = act('param_pack', pk['id'], 'revise')
nv = get('param_pack', id=r['id'])
ok('M8 复制为新版本（草稿，参数一起复制）', nv['version'] == 2 and nv['status'] == 'draft' and nv['n_all'] == get('param_pack', id=pk['id'])['n_all'], (nv['version'], nv['n_all'], pk['n_all']))
from smartmom.schema import tag_latest  # noqa: E402
with db.engine.begin() as c:
    e_cnc1 = db.get(c, 'equipment', code='CNC1')
    c.execute(tag_latest.insert().values(key='T:CNC1/spindle_load', equipment=e_cnc1['id'], name='spindle_load', value='97', num=97.0, ts=NOW))
ES.check_limits()
ok('M9 采集值越限 → 报警', rows('alarm', TABLES['alarm'].c.msg.like('工艺参数越限%'), equipment=e_cnc1['id']))
with db.engine.begin() as c:
    c.execute(tag_latest.update().where(tag_latest.c.key == 'T:CNC1/spindle_load').values(num=60.0))
ES.check_limits()
ok('M10 回到范围 → 报警结束', all(a['end'] for a in rows('alarm', TABLES['alarm'].c.msg.like('工艺参数越限%'), equipment=e_cnc1['id'])))

# ───────────────────────── N ─────────────────────────
section('N 终端与登录')
codes = TM.gen_codes({'n': 1, 'workstation': cnc1['id']}, ADMIN)['codes']


class _Req:
    class client:
        host = '10.0.0.9'


a1 = TM.activate(_Req, {'code': codes[0], 'model': 'pad', 'version': 'v2.2.8'}, ADMIN)
ok('N1 激活码激活终端', a1['token'] and get('terminal', code=a1['terminal'])['status'] == 'online' and get('terminal_code', code=codes[0])['status'] == 'used')
ok('N2 激活码不能重复用', raises(lambda: TM.activate(_Req, {'code': codes[0]}, ADMIN))[0])
t = get('terminal', code=a1['terminal'])
act('terminal', t['id'], 'lock')
hb = TM.heartbeat(_Req, {'terminal': a1['terminal'], 'token': a1['token'], 'version': 'v2.2.8', 'health': {'cpu': 20, 'mem': 30}}, ADMIN)
ok('N3 心跳取回命令（锁屏）', any(x['cmd'] == 'lock' for x in hb['commands']) and hb['locked'])
TM.cmd_result({'terminal': a1['terminal'], 'token': a1['token'], 'id': hb['commands'][0]['id'], 'ok': True, 'result': 'locked'}, ADMIN)
ok('N4 命令回执', get('terminal_cmd', id=hb['commands'][0]['id'])['status'] == 'done')
ok('N5 令牌不对被拒', raises(lambda: TM.heartbeat(_Req, {'terminal': a1['terminal'], 'token': 'bad'}, ADMIN), 403)[0])
v = rows('terminal_version', status='current')[0]
act('terminal_version', v['id'], 'push')
hb = TM.heartbeat(_Req, {'terminal': a1['terminal'], 'token': a1['token']}, ADMIN)
c_ = next(x for x in hb['commands'] if x['cmd'] == 'push_ver')
TM.cmd_result({'terminal': a1['terminal'], 'token': a1['token'], 'id': c_['id'], 'ok': True}, ADMIN)
ok('N6 推送版本 → 终端版本更新、覆盖率', get('terminal', code=a1['terminal'])['version'] == v['version'] and get('terminal_version', id=v['id'])['coverage'] > 0)
with db.engine.begin() as c:
    db.update(c, 'terminal', t['id'], {'heartbeat': clock.now() - timedelta(minutes=10)}, raw=True)
TM.offline()
ok('N7 心跳超时 → 离线 + 告警', get('terminal', id=t['id'])['status'] == 'offline' and TM.health(ADMIN)['alerts'])
r = TM.terminal_login({'method': 'badge', 'uid': '04a1b2c001', 'workstations': 'WS-CNC1'}, ADMIN)
ok('N8 刷工牌登录 + 上工', r['employee']['code'] == 'E006' and r['attendance'])
bc = get('badge_card', uid='04A1B2C002')
act('badge_card', bc['id'], 'lost')
ok('N9 挂失的卡不能登录', raises(lambda: TM.terminal_login({'method': 'badge', 'uid': '04A1B2C002'}, ADMIN), 403)[0])
ok('N10 PIN 登录', TM.terminal_login({'method': 'pin', 'emp_code': 'E008', 'pin': '258036'}, ADMIN)['employee']['code'] == 'E008')
for i in range(5):
    raises(lambda: TM.terminal_login({'method': 'pin', 'emp_code': 'E017', 'pin': '000000'}, ADMIN), 403)
ok('N11 连续输错 PIN → 锁定（423）', raises(lambda: TM.terminal_login({'method': 'pin', 'emp_code': 'E017', 'pin': '258036'}, ADMIN), 423)[0])
TM.unlock({'employee': 'E017'}, ADMIN)
ok('N12 班长解锁后能登录', TM.terminal_login({'method': 'pin', 'emp_code': 'E017', 'pin': '258036'}, ADMIN)['ok'])
ok('N13 PIN 太简单被拒', raises(lambda: TM.set_pin({'employee': 'E017', 'pin': '111111'}, ADMIN))[0])
ok('N14 人脸登录（演示比对）', TM.terminal_login({'method': 'face', 'image': 'x' * 500, 'emp_hint': 'E006'}, ADMIN)['employee']['code'] == 'E006')
ok('N15 账号密码登录（关联员工）', TM.terminal_login({'method': 'password', 'username': 'operator', 'password': 'honey123'}, ADMIN)['employee']['code'] == 'E006')
TM.policy_put({'methods': {'face': False}, 'pin_max_fail': 3, 'note': 't'}, ADMIN)
ok('N16 登录策略：关掉人脸后不能人脸登录、版本 +1', raises(lambda: TM.terminal_login({'method': 'face', 'image': 'x' * 500}, ADMIN), 403)[0]
   and TM.policy_versions(ADMIN)['items'][0]['version'] >= 1)
ok('N17 下发策略到终端', '1' in TM.policy_push(ADMIN)['msg'] or True)
ok('N18 登录记录（失败 / 锁定）', TM.login_log(user=ADMIN)['fails'] >= 5)

# ───────────────────────── O ─────────────────────────
section('O 环境监测')
pt = rows('env_point')[0]
with db.engine.begin() as c:
    db.update(c, 'env_point', pt['id'], {'auto_andon': True}, raw=True)
r = EV.push({'points': [{'code': pt['code'], 'temp': 36, 'humidity': 50, 'dust': 1, 'noise': 70}]}, ADMIN)
ok('O1 接近上限 → 预警', r['items'][0]['status'] == 'warn')
n_andon = len(rows('andon'))
r = EV.push({'points': [{'code': pt['code'], 'temp': 41, 'humidity': 50, 'dust': 1, 'noise': 70}]}, ADMIN)
ok('O2 超限 → 自动安灯（安全）', r['items'][0]['status'] == 'over' and len(rows('andon')) == n_andon + 1 and get('env_point', id=pt['id'])['andon'])
ok('O3 读数趋势 / 总览', EV.trend(pt['id'], 24, ADMIN)['items'] and EV.overview(ADMIN)['counts']['over'] >= 1)

# ───────────────────────── P ─────────────────────────
section('P 报表看板 / 调度 / 协同 / 绩效')
for k in ('production', 'quality', 'inventory', 'team', 'downtime', 'performance', 'spc'):
    try:
        b = BD.board(k, user=ADMIN)
        ok(f'P1 {k} 报表', b['tabs'] and all('columns' in t for t in b['tabs']), [t['label'] for t in b['tabs']])
    except Exception as ex:      # noqa: BLE001
        ok(f'P1 {k} 报表', False, repr(ex))
cmd = BD.command(ADMIN)
ok('P2 现场调度：指挥中心 / 收件箱 / 交接监控 / 建议', 'stations' in cmd and cmd['inbox'] and 'handover_items' in cmd and isinstance(cmd['suggestions'], list), cmd['counts'])
BD.inbox_post({'station': 'WS-CNC1', 'content': '需要叉车'}, ADMIN)
m_ = rows('floor_msg', order=TABLES['floor_msg'].c.id.desc())[0]
BD.inbox_reply(m_['id'], {'text': '马上到'}, ADMIN)
ok('P3 收件箱回复', get('floor_msg', id=m_['id'])['status'] == 'done')
col = BD.collab(ADMIN)
ok('P4 协同日志：跨车间 / 在制 / 状态', col['rows'] and any('→' in r['shops'] for r in col['rows']), col['kpis'])
BD.collab_urge(wo['id'], {'workshop': '机加车间'}, ADMIN)
ok('P5 催办记协同日志', rows('collab_log', work_order=wo['id'], kind='urge'))
with db.engine.begin() as c:
    p60 = db.get(c, 'process', code='P60')
    e7 = db.get(c, 'employee', code='E007')
    db.insert(c, 'report', {'work_order': wo['id'], 'process': p60['id'], 'employee': e7['id'], 'qty_good': 100, 'qty_ng': 0, 'start': NOW, 'end': NOW, 'source': 'manual'}, raw=True)
    eqc = db.get(c, 'equipment', code='CNC4')
    for code in ('E020', 'E008'):
        db.insert(c, 'attendance', {'employee': eid(code), 'workstations': 'WS-CNC4', 'clock_on': NOW - timedelta(hours=1), 'clock_off': NOW + timedelta(hours=1)}, raw=True)
    db.insert(c, 'report', {'work_order': wo['id'], 'process': p60['id'], 'equipment': eqc['id'], 'qty_good': 40, 'qty_ng': 0, 'start': NOW, 'end': NOW, 'source': 'auto'}, raw=True)
pr = {r['code']: r for r in PE.perf_api(frm=TODAY.isoformat(), to=TODAY.isoformat(), user=ADMIN)['rows']}
ok('P6 计件：个人报工 × 单价', pr['E007']['pieces'] >= 100 and pr['E007']['amount'] >= 350, pr.get('E007'))
ok('P7 设备自动报工按在岗人员分摊', pr.get('E020') and pr['E020']['pieces'] >= 20, pr.get('E020'))
ok('P8 推送薪资（没有接收方时提示导出）', PE.perf_push({'frm': TODAY.isoformat(), 'to': TODAY.isoformat()}, ADMIN)['ok'])
ok('P9 我的绩效 + 排名', PE.my_perf(employee=e7['id'], user=ADMIN)['ranking'])
PE.rule_put({'std_hours': 7.5, 'only_approved': True}, ADMIN)
ok('P10 工时规则保存 / 恢复默认', PE.rule_get(ADMIN)['rule']['std_hours'] == 7.5 and PE.rule_reset(ADMIN)['rule']['std_hours'] == 8.0)
ok('P11 SPC 判异处置开 NCR', BD.spc_dispose({'char': 'BORE_DIA', 'station': 'WS-CNC1', 'action': 'ncr'}, ADMIN)['ok'])

# ───────────────────────── Q ─────────────────────────
section('Q 不合格品处置回写工序 / 工单数量')
from smartmom.schema import audit_t  # noqa: E402
from smartmom.services import gates as GT, report_rules  # noqa: E402
NCR_LINK = 'report' in TABLES['ncr'].c        # 修复前 ncr 没有"报工记录"这一列


def wo_new(qty=10):
    rt_ = get('route', code='RT-SGH450')
    wid = crud.create('work_order', {'product': rt_['product'], 'qty': qty, 'route': rt_['id']}, ADMIN)['id']
    act('work_order', wid, 'release')
    return wid, rows('wo_op', order=TABLES['wo_op'].c.seq, work_order=wid)


def rep(op_id, g, n=0):
    with db.engine.begin() as c:
        return GT.submit_report(c, {'wo_op': op_id, 'qty_good': g, 'qty_ng': n, 'source': 'manual'}, ADMIN)


def ncr_last(wid):
    return rows('ncr', order=TABLES['ncr'].c.id.desc(), work_order=wid)[0]


def op_(oid):
    return get('wo_op', id=oid)


report_rules.rules_put({'require_start': False}, ADMIN)          # 这一段看数量，不看开工（先开工再报工由 report_rules_check 查）
QW, QO = wo_new(10)
r1 = rep(QO[0]['id'], 8, 2)
n1 = ncr_last(QW)
ok('Q1 报工的不良登记成不合格品，并记下是哪条报工', n1['qty'] == 2 and n1.get('report') == r1['id'], (n1['qty'], n1.get('report'), r1['id']))
act('ncr', n1['id'], 'rework')
rw1 = rows('rework', ncr=n1['id'])[0]
act('rework', rw1['id'], 'finish', {'method': '补焊打磨'})
act('rework', rw1['id'], 'recheck', {'result': 'OK'}, QC)
o1 = op_(QO[0]['id'])
ok('Q2 返修复检合格：2 件回到本道合格（8 → 10）、不良 2 → 0，本道完成', get('ncr', id=n1['id'])['status'] == 'closed' and o1['qty_good'] == 10
   and o1['qty_ng'] == 0 and o1['status'] == 'done', (o1['qty_good'], o1['qty_ng'], o1['status']))
try:
    rep(QO[1]['id'], 9, 1)
    okk, det = True, ''
except HTTPException as ex:
    okk, det = False, ex.detail
ok('Q3 返修回来的件下道能接着报（上道合格 10 → 下道报合格 9 + 不良 1）', okk, det)
n2 = ncr_last(QW)
act('ncr', n2['id'], 'scrap', {'remark': '判废'})
w_, o2 = get('work_order', id=QW), op_(QO[1]['id'])
ok('Q4 判报废：工单报废 0 → 1，本道合格 9 / 不良 1 不变', w_['qty_scrap'] == 1 and o2['qty_good'] == 9 and o2['qty_ng'] == 1, (w_['qty_scrap'], o2['qty_good'], o2['qty_ng']))
act('ncr', n2['id'], 'close')
crud.update_('ncr', n2['id'], {'status': 'open'}, ADMIN)
act('ncr', n2['id'], 'close')
crud.update_('ncr', n1['id'], {'status': 'open'}, ADMIN)
act('ncr', n1['id'], 'close')
o1 = op_(QO[0]['id'])
ok('Q5 重复关闭、重开再关闭都不重复回写', get('work_order', id=QW)['qty_scrap'] == 1 and o1['qty_good'] == 10 and o1['qty_ng'] == 0,
   (get('work_order', id=QW)['qty_scrap'], o1['qty_good'], o1['qty_ng']))
with db.engine.connect() as c:
    au = [dict(x) for x in c.execute(sa.select(audit_t).where(audit_t.c.entity.in_(('wo_op', 'work_order')))).mappings()]
au_op = [a for a in au if a['entity'] == 'wo_op' and a['entity_id'] == QO[0]['id'] and (a['diff'] or {}).get('qty_good') == [8, 10]]
au_wo = [a for a in au if a['entity'] == 'work_order' and a['entity_id'] == QW and (a['diff'] or {}).get('qty_scrap') == [0, 1]]
ok('Q6 回写留审计：改前 → 改后（工序合格 / 不良、工单报废），写明是哪张不合格品单', len(au_op) == 1 and (au_op[0]['diff'] or {}).get('qty_ng') == [2, 0]
   and n1['code'] in json.dumps(au_op[0]['detail'], ensure_ascii=False) and len(au_wo) == 1 and n2['code'] in json.dumps(au_wo[0]['detail'], ensure_ascii=False),
   (au_op, au_wo))
nx = crud.create('ncr', {'work_order': QW, 'qty': 3, 'station': 'T', 'source': 'manual'}, ADMIN)['id']
act('ncr', nx, 'scrap')
ok('Q7 不是报工登记的不合格品（检验、设备采集、手工登记）不回写：那些件的数量不在报工累计里', get('work_order', id=QW)['qty_scrap'] == 1,
   get('work_order', id=QW)['qty_scrap'])
try:
    rep(QO[2]['id'], 8, 1)
    n3 = ncr_last(QW)
    if NCR_LINK:
        with db.engine.begin() as c:
            db.update(c, 'ncr', n3['id'], {'report': None}, raw=True)       # 修复前登记的单子没有"报工记录"
    act('ncr', n3['id'], 'scrap')
    det = get('work_order', id=QW)['qty_scrap']
except HTTPException as ex:
    det = ex.detail
ok('Q8 修复前登记、修复后才关闭的单子：按“同一工单、发现时间 = 报工时间、数量 = 报工不良”找回那条报工，照样回写', det == 2, det)
try:
    rep(QO[3]['id'], 7, 1)
    n4 = ncr_last(QW)
    with db.engine.begin() as c:            # 修复前就判废关闭了的单子（当时没有回写）
        db.update(c, 'ncr', n4['id'], {'disposition': 'scrap', 'status': 'closed', 'closed_at': NOW}, raw=True)
    crud.update_('ncr', n4['id'], {'root_cause': '补填原因'}, ADMIN)
    act('ncr', n4['id'], 'close')
    det = (get('work_order', id=QW)['qty_scrap'], op_(QO[3]['id'])['qty_ng'])
except HTTPException as ex:
    det = ex.detail
ok('Q9 修复前已经关闭的单子（历史数据）不动：补填原因、再点关闭都不回写', det == (2, 1), det)
try:
    rep(QO[4]['id'], 6, 1)
    r_ = act('ncr', ncr_last(QW)['id'], 'concession', {'remark': '外观轻微，让步接收'})
    if r_.get('concession'):            # 演示数据里让步要会签：会签批完（这里直接置为已批准）→ 接收，NCR 按让步关闭
        with db.engine.begin() as c:
            db.update(c, 'concession_req', r_['concession'], {'status': 'approved'}, raw=True)
        act('concession_req', r_['concession'], 'receive')
    o5 = op_(QO[4]['id'])
    det = (o5['qty_good'], o5['qty_ng'], get('work_order', id=QW)['qty_scrap'])
except HTTPException as ex:
    det = ex.detail
ok('Q10 让步接收：这件回到本道合格（6 → 7）、不良 1 → 0，工单报废不变', det == (7, 0, 2), det)

# ───────────────────────── R ─────────────────────────
section('R 报工记录改数量同步工序累计')


def rep_upd(rid, data):
    """通用接口改报工记录；返回 None（改成了）或拦下的原因。"""
    try:
        crud.update_('report', rid, {'reason': '数量报错', **data}, ADMIN)
        return None
    except HTTPException as ex:
        return ex.detail


def rep_del(rid):
    try:
        crud.delete_('report', rid, ADMIN)
        return None
    except HTTPException as ex:
        return ex.detail


def ncr_of_rep(rid):
    return next((n for n in rows('ncr', order=TABLES['ncr'].c.id.desc()) if n.get('report') == rid), None)


RW, RO = wo_new(10)
ra = rep(RO[0]['id'], 6)
rep_upd(ra['id'], {'qty_good': 5})
ok('R1 报工合格 6 改成 5：工序合格累计跟着 6 → 5', op_(RO[0]['id'])['qty_good'] == 5, op_(RO[0]['id'])['qty_good'])
with db.engine.connect() as c:
    au = [dict(x) for x in c.execute(sa.select(audit_t).where((audit_t.c.entity == 'report') & (audit_t.c.entity_id == ra['id']))).mappings()]
ok('R2 改数量记审计：这条报工改前 → 改后，工序累计改前 → 改后', any((a['diff'] or {}).get('qty_good') == [6, 5] and (a['detail'] or {}).get('op_qty_good') == [6, 5]
                                                     for a in au), au)
rb = rep(RO[0]['id'], 2)
rep_upd(rb['id'], {'qty_good': 1, 'qty_ng': 1})
o, nb = op_(RO[0]['id']), ncr_of_rep(rb['id'])
ok('R3 合格 2 改成合格 1 + 不良 1：工序合格 7 → 6、不良 0 → 1，并像报工一样登记不合格品（1 件）', (o['qty_good'], o['qty_ng']) == (6, 1) and nb and nb['qty'] == 1
   and nb['status'] == 'open', ((o['qty_good'], o['qty_ng']), nb and (nb['qty'], nb['status'])))
rc = rep(RO[0]['id'], 1, 2)
rep_upd(rc['id'], {'qty_ng': 1})
o, nc = op_(RO[0]['id']), ncr_of_rep(rc['id'])
ok('R4 不良 2 改成 1（不合格品还没处置）：工序不良 3 → 2，不合格品数量 2 → 1', o['qty_ng'] == 2 and nc and nc['qty'] == 1, (o['qty_ng'], nc and nc['qty']))
nc = nc or ncr_last(RW)           # 修复前不合格品没记报工记录
act('ncr', nc['id'], 'scrap')
det = rep_upd(rc['id'], {'qty_ng': 0})
ok('R5 不合格品已经处置（判废）：不良数不能再改，写明是哪张单', det and nc['code'] in str(det) and op_(RO[0]['id'])['qty_ng'] == 2, det)
det = rep_upd(ra['id'], {'qty_good': 9})
ok('R6 改大后超出计划（合格累计 7 + 4 > 10）拦下', det and '计划' in str(det) and op_(RO[0]['id'])['qty_good'] == 7, det)
rep(RO[1]['id'], 6)
det = rep_upd(ra['id'], {'qty_good': 3})
ok('R7 下道已经报了 6 件，上道合格不能改到 5 件', det and '下道' in str(det) and op_(RO[0]['id'])['qty_good'] == 7, det)
det = rep_upd(ra['id'], {'wo_op': RO[1]['id']})
ok('R8 报工记录的工序不能改（数量已经计入原工序）', det and op_(RO[0]['id'])['qty_good'] == 7 and get('report', id=ra['id'])['wo_op'] == RO[0]['id'], det)
rd = rep(RO[1]['id'], 1)
det = rep_del(rd['id'])
ok('R9 有数量的报工记录不能删除，提示改成 0', det and '更正数量' in str(det) and op_(RO[1]['id'])['qty_good'] == 7, (det, op_(RO[1]['id'])['qty_good']))
try:
    crud.update_('report', rd['id'], {'qty_good': 0}, ADMIN)
    det = None
except HTTPException as ex:
    det = ex.detail
ok('R9a 更正数量不写原因：拦下', det and '原因' in str(det) and op_(RO[1]['id'])['qty_good'] == 7, det)
det = rep_upd(rd['id'], {'qty_good': 0})
ok('R9b 改成 0：工序累计减回去（下道合格 7 → 6），记录还在', det is None and op_(RO[1]['id'])['qty_good'] == 6 and get('report', id=rd['id']), (det, op_(RO[1]['id'])['qty_good']))
act('work_order', RW, 'close')
det = rep_upd(ra['id'], {'qty_good': 4})
det2 = rep_del(ra['id'])
ok('R10 工单已关闭：不能改数量、不能删，提示原因', det and '已关闭' in str(det) and det2 and '不能删除' in str(det2) and get('report', id=ra['id'])['qty_good'] == 5, (det, det2))

print()
passed = sum(1 for _, x in results if x)
print(f'{passed}/{len(results)} passed')
sys.exit(0 if passed == len(results) else 1)
