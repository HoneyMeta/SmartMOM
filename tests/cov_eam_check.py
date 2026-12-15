"""设备运维与健康覆盖（eam 主题，smartmom/eam_ext）回归测试：不需要启动服务、不需要大模型。

    python tests/cov_eam_check.py

A 新实体增删改查（通用接口）、/api/meta 的 lifecycle / action_forms
B 基础设置：树形防环、维护团队人数、模具类型计数器、寿命策略摘要、设备 BOM 发布校验 / 实例化 / 同步差异 / AI 部件
C 检查项判定与规则摘要、一句话规则、SOP 起草检查项、模板复制
D 计划生成工单（按设备 / 按路线）、执行 / 提交 / 异常 → 整改 / 故障申报、复核、记录状态闭环、逾期、补录
E 故障申报 → 维修工单（docflow）、维修申请审批拦截、费用；领用申请审批 / 出库反写；备件入库验收
F 工装模具领还（状态 / 移模 / 客户授权 / 寿命拦截）、模次寿命与通知
G 安全作业：作业许可前置条件、LOTO 解锁条件 / 能量隔离、特种设备检验、证书到期、事故分级、隐患
H 资产：验收转固、调拨 / 外借归还、报废处置损益、折旧、期间对账
I 告警规则：触发 / 持续 / 恢复 / 冷却、一句话规则、FastBee 告警转规则
J 物联网：模拟平台同步 / 对应 / 拉取；真实 HTTP 走开放平台连接器（本地模拟 FastBee 服务）；监控点应用；实例监控 / 历史 / 看板
K 运维分析：可靠性、维修 / 成本 / 工时统计、效能对标；报表数据集
L 设备健康：算法恢复内置、一句话特征、特征修订、模型发布校验 / 批量实例 / 审批、线性 / 指数退化 RUL 与区间、威布尔、健康分与快照、劣化 / 风险 / 数据健康
M 诊断案例（告警并入 / 合并 / 关闭原因码）、维护建议 → docflow 下推维修 / 保养工单 → 回写、模型评估回测、备件需求预测与请购、价值追踪、关键度
N 组态：运行时数据、分享链接、复制、大屏参数配置；产品固件、指令权限与指令记录
"""
import json
import os
import sys
import tempfile
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix='hm_cov_eam_')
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
from smartmom.schema_eam_ext import ENTITIES_EAM_P1, ENTITIES_EAM_P2  # noqa: E402
from smartmom.eam_ext import (alarm as AL, asset as AS, common as CM, inspect as IN, iot as IO, repair as RP, reports as RE, safety as SF,  # noqa: E402
                              settings as ST, tooling as TL)

with db.engine.begin() as c:
    ADMIN = {**db.get(c, 'sys_user', username='admin'), 'role_list': ['admin'], 'role': 'admin'}
    MAINT = {**db.get(c, 'sys_user', username='maint'), 'role_list': ['maint'], 'role': 'maint'}
    OPER = {**db.get(c, 'sys_user', username='operator'), 'role_list': ['operator'], 'role': 'operator'}
NOW = clock.now()
TODAY = NOW.date()


def get(entity, *conds, **kw):
    with db.engine.connect() as c:
        if conds:
            r = db.rows(c, entity, *conds, limit=1, **kw)
            return r[0] if r else None
        return db.get(c, entity, **kw)


def rows(entity, *conds, **kw):
    with db.engine.connect() as c:
        return db.rows(c, entity, *conds, **kw)


def act(entity, rid, name, body=None, user=ADMIN):
    return crud.do_action(entity, rid, name, body or {}, user)


def new(entity, body, user=ADMIN):
    return crud.create(entity, body, user)['id']


def eqid(code):
    return get('equipment', code=code)['id']


# ───────────────────────── A ─────────────────────────
section('A 新实体增删改查 / meta')
ok('演示数据已写入（eam_demo）', get('setting', key='eam_demo') is not None)
REQ = {
    'equip_bom_line': lambda: {'bom': new('equip_bom', {'name': 'TB'}), 'part_code': 'X1', 'part_name': 'P'},
    'equip_struct_line': lambda: {'struct': rows('equip_struct')[0]['id'], 'part_code': 'ZZ', 'part_name': 'P'},
    'check_template_item': lambda: {'tpl': new('check_template', {'name': 'T', 'kind': 'spot'}), 'item': rows('check_item', kind='spot')[0]['id']},
    'patrol_point_eq': lambda: {'point': rows('patrol_point')[0]['id'], 'equipment': eqid('CNC1')},
    'patrol_route_point': lambda: {'route': rows('patrol_route')[0]['id'], 'point': rows('patrol_point')[0]['id']},
    'maint_plan_eq': lambda: {'plan': rows('maint_plan')[0]['id'], 'equipment': eqid('CNC1')},
    'check_result': lambda: {'wo': rows('maint_record', kind='spot')[0]['id']},
    'spare_request_line': lambda: {'request': new('spare_request', {'purpose': 'T'}), 'spare': rows('spare_part')[0]['id'], 'qty': 1},
    'tooling_txn': lambda: {'kind': 'return', 'tooling': get('tooling', code='MB-450-02')['id'], 'place': 'A-02'},
    'work_permit': {'area': 'T', 'valid_from': NOW.isoformat(sep=' '), 'valid_to': (NOW + timedelta(hours=2)).isoformat(sep=' ')},
    'loto': lambda: {'equipment': eqid('CNC4')},
    'loto_point': lambda: {'loto': rows('loto')[0]['id'], 'point': 'T'},
    'special_insp': lambda: {'se': rows('special_equipment')[0]['id']},
    'asset_transfer': lambda: {'asset': get('fixed_asset', code='FA-00001')['id'], 'to_dept': 'X'},
    'asset_scrap': lambda: {'asset': get('fixed_asset', code='FA-00002')['id'], 'reason': 'T'},
    'iot_thing': lambda: {'product': rows('iot_product')[0]['id'], 'identifier': 'tt', 'name': 'T'},
    'monitor_binding': lambda: {'template': get('device_template', code='cnc')['id']},
    'monitor_point': lambda: {'binding': rows('monitor_binding')[0]['id'], 'identifier': 'tt'},
    'eval_cond': lambda: {'rule': rows('eval_rule')[0]['id'], 'point': 'temp', 'v1': 1},
    'safety_cert': lambda: {'employee': rows('employee')[0]['id'], 'valid_to': (TODAY + timedelta(days=100)).isoformat()},
    'fault_report': lambda: {'equipment': eqid('CNC1')},
}
n_ok, bad = 0, []
for e in ENTITIES_EAM_P1 + ENTITIES_EAM_P2:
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
            good = crud.get_(e.name, rid, ADMIN)['item']['id'] == rid
        else:
            rid = crud.create(e.name, body, ADMIN)['id']
            g = crud.get_(e.name, rid, ADMIN)
            upd = next((f for f in e.fields if f.t == 'str' and not f.ro and not f.unique and f.name not in ('code',) and f.name not in body and not f.req), None)
            good = True
            if upd:
                crud.update_(e.name, rid, {upd.name: 'U'}, ADMIN)
                good = crud.get_(e.name, rid, ADMIN)['item'][upd.name] == 'U'
            if e.name not in ('tooling_txn', 'fixed_asset'):          # 领还单会改模具状态、资产卡片有入账流水：不删
                crud.delete_(e.name, rid, ADMIN)
                good = good and get(e.name, id=rid) is None
        n_ok += good
        if not good:
            bad.append(e.name)
    except Exception as ex:      # noqa: BLE001
        bad.append(f'{e.name}: {getattr(ex, "detail", ex)}')
ok(f'每个新实体都能增删改查（{n_ok}/{len(ENTITIES_EAM_P1 + ENTITIES_EAM_P2)}）', not bad, bad)
meta = {e['name']: e for e in spec_json()}
ok('meta：整改单带 lifecycle（状态 → 可做的动作）', meta['rectification'].get('lifecycle', {}).get('actions', {}).get('accept', {}).get('from') == ['review'])
ok('meta：故障申报“转维修工单”带参数表单', any(f['name'] == 'assignee' for f in meta['fault_report'].get('action_forms', {}).get('to_repair', [])))
ok('meta：维修工单补了来源业务 / 审批 / 费用字段', {'src_biz', 'approval', 'total_cost'} <= {f['name'] for f in meta['repair_order']['fields']})
ok('meta：点检保养计划类型加了巡检', 'patrol' in next(f for f in BY_NAME['maint_plan'].fields if f.name == 'mtype').enum)

# ───────────────────────── B ─────────────────────────
section('B 基础设置 / 设备 BOM')
p1 = new('equip_category', {'name': 'P1'})
p2 = new('equip_category', {'name': 'P2', 'parent': p1})
r, d = raises(lambda: crud.update_('equip_category', p1, {'parent': p2}, ADMIN))
ok('设备分类：上级不能是自己的下级', r, d)
t = get('team', code='T-MAINT')
ok('维护团队：人数按员工自动算、标“维护团队”', t and t['members'] >= 1 and t['is_maint'], t and t['members'])
r = crud.list_('team', type('R', (), {'query_params': {'view': 'maint'}})(), 1, 20, ADMIN)
ok('维护团队视图只出维护团队', r['total'] >= 1 and all(x['is_maint'] for x in r['items']))
tt = get('tooling_type', code='TT-PATTERN')
res = act('tooling_type', tt['id'], 'set_counter', {'value': 4000, 'force': True})
ok('模具类型“设置计数器”套到该类型的模具', all(x['maint_every'] == 4000 for x in rows('tooling', tooling_type=tt['id'])), res['msg'])
pol = get('tooling_policy', code='LP-CUST')
ok('寿命策略：适用条件摘要', pol['cond_text'] and '客户' in pol['cond_text'], pol['cond_text'])
r, d = raises(lambda: new('tooling_policy', {'code': 'BAD', 'name': 'x', 'watch_pct': 90, 'yellow_pct': 80, 'red_pct': 95}))
ok('寿命策略：阈值顺序校验', r, d)
bom = get('equip_bom', status='published')
ok('设备 BOM：演示已发布并实例化到 CNC', bom and bom['parts'] >= 8 and bom['instances'] >= 4, bom and (bom['parts'], bom['instances']))
b2 = new('equip_bom', {'name': 'T-BOM', 'template': get('device_template', code='cnc')['id']})
for pc, pp in (('A', 'C'), ('B', 'A'), ('C', 'B')):
    new('equip_bom_line', {'bom': b2, 'part_code': pc, 'part_name': pc, 'parent_code': pp})
r, d = raises(lambda: act('equip_bom', b2, 'publish'))
ok('设备 BOM：上级成环不能发布', r and '成环' in str(d), d)
res = act('equip_bom', bom['id'], 'revise')
nb = res['id']
new('equip_bom_line', {'bom': nb, 'part_code': 'NEW-1', 'part_name': '新增部件', 'key': True})
act('equip_bom', nb, 'publish')
ok('设备 BOM：修订新版本发布后旧版作废、实例标“模板有新版本”', get('equip_bom', id=bom['id'])['status'] == 'obsolete'
   and get('equip_struct', bom=bom['id'])['status'] == 'outdated')
st = get('equip_struct', equipment=eqid('CNC2'))
res = act('equip_struct', st['id'], 'sync')
ok('设备结构实例：同步给出差异（新增部件）、保留运行小时', 'NEW-1' in res['added'] and get('equip_struct_line', struct=st['id'], part_code='SPD-BRG')['run_hours'] == 13900, res['msg'])
b3 = new('equip_bom', {'name': '空压机结构', 'template': get('device_template', code='compressor')['id']})
res = act('equip_bom', b3, 'ai_parts')
ok('AI 生成部件（规则版：按设备类别部件库）', get('equip_bom', id=b3)['parts'] >= 5 and res['by'] == 'rule', res['msg'])
with db.engine.begin() as c:
    db.insert(c, 'equip_state', {'equipment': eqid('CNC2'), 'state': 'Executing', 'start': NOW - timedelta(hours=3), 'end': NOW - timedelta(hours=1)}, raw=True)
    db.set_setting(c, 'eam_run_hours_at', db.jsonable(NOW - timedelta(hours=4)))
ST.accumulate_run_hours()
ok('运行小时累计到设备和结构部件', (get('equipment', id=eqid('CNC2'))['run_hours'] or 0) >= 2 and
   get('equip_struct_line', struct=st['id'], part_code='SPD-BRG')['run_hours'] >= 13901)

# ───────────────────────── C ─────────────────────────
section('C 检查项 / 模板')
ok('规则摘要：数字上下限', get('check_item', code='CI-S02')['rule_text'].startswith('20') and '60' in get('check_item', code='CI-S02')['rule_text'])
it_num, it_judge, it_sel = get('check_item', code='CI-S03'), get('check_item', code='CI-S04'), get('check_item', code='CI-S01')
ok('判定：数字超下限 = 异常、范围内 = 正常', IN.judge(it_num, 0.4) == 'abnormal' and IN.judge(it_num, 0.6) == 'ok')
ok('判定：判断型 / 单选型', IN.judge(it_judge, None, '是') == 'ok' and IN.judge(it_judge, None, '否') == 'abnormal' and IN.judge(it_sel, None, '低') == 'abnormal'
   and IN.judge(it_sel, None, '正常') == 'ok')
x = IN.parse_rule_sentence('液压油位在 1/3 到 2/3 之间，低于 1/3 转维修')
ok('一句话 → 判定规则（区间、异常转维修）', x['dtype'] == 'number' and abs(x['lo'] - 0.3333) < 0.01 and x['abn_action'] == 'repair', x)
x = IN.parse_rule_sentence('主轴温度不超过 60℃')
ok('一句话 → 上限 + 单位', x.get('hi') == 60 and x.get('unit') == '℃', x)
tp = new('check_template', {'name': 'SOP 模板', 'kind': 'maint'})
res = act('check_template', tp, 'ai_items', {'text': '1. 检查液压油位在 1/3 到 2/3 之间\n2. 清洁散热器滤网\n3. 主轴径跳不大于 0.01 mm，超差转维修\n4. 拍照记录保养后状态'})
ok('按 SOP 起草检查项（规则版）', get('check_template', id=tp)['items'] == 4, res['msg'])
r, d = raises(lambda: new('check_template_item', {'tpl': tp, 'item': get('check_item', code='CI-S01')['id']}))
ok('模板只能加同类型的检查项', r, d)
tpl = get('check_template', code='TPL-SPOT-CNC')
res = act('check_template', tpl['id'], 'copy')
ok('模板复制为新版本（草稿）', get('check_template', id=res['id'])['version'] == 'V1.1' and get('check_template', id=res['id'])['items'] == tpl['items'])

sop = get('kb_doc', title='加工中心一级保养作业指导书')
ok('标准作业库：作业指导书带结构化字段', sop and sop['sop_type'] == 'maint' and sop['std_hours'] == 2.0 and sop['check_items'])
res = act('kb_doc', sop['id'], 'sop_to_template', {'kind': 'maint'})
ok('按作业指导书生成保养模板（检查项来自 SOP）', get('check_template', id=res['id'])['items'] == 5 and get('check_template', id=res['id'])['std_minutes'] == 120, res['msg'])
res = act('kb_doc', sop['id'], 'sop_copy')
ok('作业指导书复制为新版本（草稿）', get('kb_doc', id=res['id'])['version'] == 'V1.1' and get('kb_doc', id=res['id'])['esop_status'] == 'draft')

# ───────────────────────── D ─────────────────────────
section('D 计划 → 工单 → 执行 → 整改')
spot = get('maint_plan', code='PL-SPOT-CNC')
ok('演示点检计划：每日生成（4 台设备）、下次生成时间', spot['next_gen'] and spot['orders'] >= 4, (spot['orders'], spot['next_gen']))
nt = IN.next_time(None, {'freq': 'weekly', 'weekday': 1, 'exec_time': '09:00'}, datetime(2026, 11, 25, 10, 0))
ok('频率：每周一 09:00 的下一次', nt == datetime(2026, 11, 30, 9, 0), nt)
nt = IN.next_time(None, {'freq': 'monthly', 'monthday': 31, 'exec_time': '08:00'}, datetime(2026, 2, 1, 9, 0))
ok('频率：每月 31 日（小月取月末）', nt == datetime(2026, 2, 28, 8, 0), nt)
with db.engine.begin() as c:
    p = db.get(c, 'maint_plan', spot['id'])
    slot = NOW.replace(second=0, microsecond=0) + timedelta(minutes=1)
    ids = IN.generate(c, p, slot)
    again = IN.generate(c, db.get(c, 'maint_plan', spot['id']), slot)
ok('按设备生成：每台设备一张，同一时间点不重复', len(ids) == 4 and not again, ids)
o = get('maint_record', id=ids[0])
lines = rows('check_result', wo=o['id'])
ok('工单铺好逐项结果行（来自模板）', o['items_total'] == 6 and len(lines) == 6 and o['code'].startswith('DJ'), o['code'])
r, d = raises(lambda: act('maint_record', o['id'], 'submit', {}, MAINT))
ok('必填项没录不能提交', r, d)
vals = {'CI-S01': {'text': '正常'}, 'CI-S02': {'value': 75}, 'CI-S03': {'value': 0.6}, 'CI-S04': {'text': '是'}, 'CI-S05': {'text': '否'}}
payload = []
for ln in lines:
    code = get('check_item', id=ln['item'])['code']
    if code in vals:
        payload.append({'id': ln['id'], **vals[code]})
res = IN.work_results(o['id'], {'lines': payload, 'work_hours': 0.3}, MAINT)
ok('录结果：自动判定、状态变执行中', res['order']['status'] == 'doing' and res['order']['abnormal'] == 2, res['order']['abnormal'])
res = act('maint_record', o['id'], 'submit', {}, MAINT)
o = get('maint_record', id=o['id'])
fr = get('fault_report', wo=o['id'])
rect = get('rectification', wo=o['id'])
ok('提交 → 待复核；主轴温升超限（转维修）→ 故障申报；导轨清洁（整改）→ 整改单', o['status'] == 'review' and fr and rect and o['record_status'] == 'open', res['msg'])
act('maint_record', o['id'], 'review', {'note': 'ok'})
act('rectification', rect['id'], 'start', {}, MAINT)
r, d = raises(lambda: act('rectification', rect['id'], 'submit', {}, MAINT))
ok('整改：没写整改结果不能提交', r, d)
act('rectification', rect['id'], 'submit', {'done_note': '已清洁'}, MAINT)
act('rectification', rect['id'], 'accept', {'note': '合格'})
ok('整改关闭后，故障申报还没处理：记录仍“异常待闭环”', get('maint_record', id=o['id'])['record_status'] == 'open')
act('fault_report', fr['id'], 'close', {'note': '复测正常'})
ok('故障申报关闭 → 记录“异常已闭环”', get('maint_record', id=o['id'])['record_status'] == 'closed')
pat = get('maint_plan', code='PL-PAT-01')
with db.engine.begin() as c:
    pid = IN.generate(c, db.get(c, 'maint_plan', pat['id']), NOW.replace(second=0, microsecond=0) + timedelta(minutes=2))[0]
po = get('maint_record', id=pid)
pl = rows('check_result', wo=pid)
ok('巡检按路线生成：每个巡检点 × 设备 × 模板项，路线进度 0/3', po['kind'] == 'patrol' and po['code'].startswith('XJ') and po['progress'] == '0/3'
   and len({x['point'] for x in pl}) == 3, (po['progress'], len(pl)))
pt1 = pl[0]['point']
IN.work_results(pid, {'lines': [{'id': x['id'], 'result': 'ok', 'text': '正常'} for x in pl if x['point'] == pt1]}, MAINT)
ok('巡检进度按巡检点', get('maint_record', id=pid)['progress'] == '1/3', get('maint_record', id=pid)['progress'])
new('rectification', {'content': 'T', 'deadline': (NOW - timedelta(hours=1)).isoformat(sep=' ')})
with db.engine.begin() as c:
    db.update(c, 'maint_record', ids[1], {'due_time': NOW - timedelta(hours=1)}, raw=True)
IN.overdue_tick()
ok('逾期：工单 / 整改过了截止时间标“已逾期”', get('maint_record', id=ids[1])['status'] == 'overdue' and rows('rectification', status='overdue'))
res = IN.work_new({'kind': 'spot', 'makeup': True, 'all_ok': True, 'equipments': [eqid('CNC1'), eqid('CNC2')], 'tpl': spot['tpl']}, MAINT)
mk = [get('maint_record', id=i) for i in res['ids']]
ok('批量补录：全部正常、直接归档', len(mk) == 2 and all(m['status'] == 'closed' and m['record_status'] == 'normal' and m['source'] == 'makeup' for m in mk))
with db.engine.begin() as c:
    db.update(c, 'maint_plan', spot['id'], {'next_gen': NOW - timedelta(minutes=5)}, raw=True)
n0 = len(rows('maint_record', plan=spot['id']))
IN.plan_tick()
ok('后台到点生成（plan_tick）', len(rows('maint_record', plan=spot['id'])) == n0 + 4 and get('maint_plan', id=spot['id'])['next_gen'] > NOW)
legacy = rows('maint_plan', TABLES['maint_plan'].c.freq.is_(None))
if legacy:
    n1 = len(rows('maint_record', plan=legacy[0]['id']))
    act('maint_plan', legacy[0]['id'], 'execute', {'result': 'ok'})
    ok('老计划（没设频率）“执行”照旧：直接记一条记录', len(rows('maint_record', plan=legacy[0]['id'])) == n1 + 1)

# ───────────────────────── E ─────────────────────────
section('E 故障与维修 / 备件')
f1 = new('fault_report', {'equipment': eqid('CNC4'), 'severity': 'urgent', 'description': '主轴报警 ALM-102', 'symptom': get('fault_code', code='P-VIB')['id']})
res = act('fault_report', f1, 'to_repair', {'req_type': 'emergency'})
ro = get('repair_order', id=res['id'])
link = get('doc_link', rule='FR-WX', src_id=f1)
ok('故障申报 → 维修工单（docflow FR-WX）：带设备 / 故障 / 来源，申报改“已转维修工单”', ro and ro['fault_report'] == f1 and ro['src_biz'] == 'fault'
   and get('fault_report', id=f1)['status'] == 'converted' and link, ro and ro['fault'])
r, d = raises(lambda: act('fault_report', f1, 'to_repair'))
ok('同一张申报不能重复转', r, d)
rq = new('repair_order', {'equipment': eqid('CNC1'), 'fault': '导轨润滑不良', 'req_type': 'improve'})
ok('填了申请类型 = 维修申请，待审批', get('repair_order', id=rq)['approval'] == 'pending')
r, d = raises(lambda: act('repair_order', rq, 'assign', {'assignee': rows('employee')[0]['id']}))
ok('维修申请没审批不能派工', r, d)
act('repair_order', rq, 'approve', {'note': '同意'})
act('repair_order', rq, 'assign', {'assignee': get('employee', code='E012')['id']})
act('repair_order', rq, 'start')
sr = act('repair_order', rq, 'to_spare', {}, MAINT)
sp = get('spare_part', code='SP-LUB-FLT')
q0 = sp['qty']
new('spare_request_line', {'request': sr['id'], 'spare': sp['id'], 'qty': 2})
new('spare_request_line', {'request': sr['id'], 'spare': get('spare_part', code='SP-BRG-7014')['id'], 'qty': 999})
res = act('spare_request', sr['id'], 'approve', {'note': 'ok'})
ok('领用申请审批：库存校验提示不足', '库存不足' in res['msg'] and not res['check']['ok'], res['msg'])
res = act('spare_request', sr['id'], 'issue', {}, ADMIN)
s = get('spare_request', id=sr['id'])
ok('出库：够的先出、已出库数量回写、仍是“已通过”', get('spare_part', id=sp['id'])['qty'] == q0 - 2 and s['status'] == 'approved'
   and get('spare_request_line', request=sr['id'], spare=sp['id'])['issued_qty'] == 2, res['msg'])
ok('出库生成的备件领用关联申请和维修工单', get('spare_txn', spare_request=sr['id'])['repair_order'] == rq)
act('repair_order', rq, 'finish', {'cause': '油管堵', 'solution': '疏通'})
ro = get('repair_order', id=rq)
ok('修复完成：工时、备件费、人工费、合计', ro['parts_cost'] > 0 and ro['total_cost'] >= ro['parts_cost'] and ro['work_hours'] is not None, (ro['parts_cost'], ro['labor_cost'], ro['total_cost']))
r, d = raises(lambda: act('spare_request', new('spare_request', {'purpose': 'x'}), 'approve'))
ok('没有明细的领用申请不能审批', r, d)
tin = get('spare_txn', src_no='PO-DEMO-0018')
q1 = get('spare_part', id=tin['spare'])['qty']
ok('备件入库（填了入库类型）先待验收、不过账', tin['status'] == 'draft' and tin['balance'] is None)
res = RP.spare_in_accept({'ids': [tin['id']]}, ADMIN)
ok('验收后过账、库存增加', get('spare_txn', id=tin['id'])['status'] == 'posted' and get('spare_part', id=tin['spare'])['qty'] == q1 + tin['qty'], res['msg'])

# ───────────────────────── F ─────────────────────────
section('F 工装模具')
m = get('tooling', code='MB-450-02')
res = new('tooling_txn', {'kind': 'borrow', 'tooling': m['id'], 'equipment': eqid('MOLD1')})
m2 = get('tooling', id=m['id'])
ok('领用上机：模具在用、所在设备、移模记录', m2['status'] == 'in_use' and m2['equipment'] == eqid('MOLD1') and get('mold_move', tooling=m['id']) is not None)
r, d = raises(lambda: new('tooling_txn', {'kind': 'borrow', 'tooling': m['id'], 'equipment': eqid('MOLD1')}))
ok('在用的模具不能再领用', r, d)
new('tooling_txn', {'kind': 'return', 'tooling': m['id'], 'place': '模具库 A-02'})
ok('归还入库：可用、之前的领用单结案', get('tooling', id=m['id'])['status'] == 'available' and get('tooling_txn', id=res)['status'] == 'returned')
cm = get('tooling', code='MB-680-C1')
with db.engine.begin() as c:
    db.update(c, 'tooling', cm['id'], {'life_shots': 50000}, raw=True)          # B 节“设置计数器”覆盖过设计寿命：恢复客户认定的 5 万模
TL.life_tick()
ok('客户模具送修发出：在外（演示）', cm['status'] == 'out')
new('tooling_txn', {'kind': 'repair_in', 'tooling': cm['id'], 'place': '模具库 B-03'})
r, d = raises(lambda: new('tooling_txn', {'kind': 'borrow', 'tooling': cm['id'], 'equipment': eqid('MOLD1')}))
ok('客户模具红警 + 策略“禁止领用” → 拦截', r and '禁止' in str(d), d)
with db.engine.begin() as c:
    db.update(c, 'tooling', cm['id'], {'auth_no': None}, raw=True)
r, d = raises(lambda: new('tooling_txn', {'kind': 'repair_out', 'tooling': cm['id'], 'place': 'X'}))
ok('客户模具出厂送修要客户授权编号', r, d)
lf = TL.tooling_life(user=ADMIN)
row = next(x for x in lf['items'] if x['code'] == 'MB-680-C1')
ok('模次寿命：比例 / 剩余 / 策略 / 红警', row['level'] == 'red' and row['policy'] == 'LP-CUST' and row['remain'] == 2200, row)
res = TL.tooling_notice(cm['id'], {}, ADMIN)
ok('发寿命事先通知（站内通知计划 / 销售）', res['ok'] and rows('notice', sa.literal(True), to_role='sales'), res['msg'])
res = act('tooling', cm['id'], 'publish')
ok('发布到主数据中心（记发布时间 / ERP 事件）', get('tooling', id=cm['id'])['published_at'] is not None, res['msg'])

# ───────────────────────── G ─────────────────────────
section('G 安全作业')
wp = get('work_permit', ptype='electric')
res = act('work_permit', wp['id'], 'precheck')
ok('作业许可前置条件：电工证 + LOTO + 措施都满足', res['check']['ok'], res['msg'])
wp2 = new('work_permit', {'ptype': 'confined', 'area': '储气罐内', 'valid_from': NOW.isoformat(sep=' '), 'valid_to': (NOW + timedelta(hours=12)).isoformat(sep=' '),
                          'applicant_emp': get('employee', code='E002')['id'], 'equipment': eqid('AIR1')})
r, d = raises(lambda: act('work_permit', wp2, 'submit'))
ok('密闭空间：超时长、没证、没 LOTO、没气体检测 → 不能提交', r and '有效期' in str(d) and '气体' in str(d), d)
act('work_permit', wp['id'], 'submit')
act('work_permit', wp['id'], 'approve', {'note': 'ok'})
ok('提交 → 批准', get('work_permit', id=wp['id'])['status'] == 'approved')
lt = get('loto', equipment=eqid('CNC3'))
res = act('loto', lt['id'], 'check_energy')
ok('LOTO 能量隔离检查（加工中心：电气 + 机械）', not res['check']['missing'], res['msg'])
r, d = raises(lambda: act('loto', lt['id'], 'unlock', {'confirm': 'yes'}))
ok('锁具没摘 / 关联工单没完工 → 不能解锁', r, d)
for ptn in rows('loto_point', loto=lt['id']):
    crud.update_('loto_point', ptn['id'], {'removed': True}, ADMIN)
ro3 = get('repair_order', id=lt['repair_order'])
act('repair_order', ro3['id'], 'start')
act('repair_order', ro3['id'], 'finish', {'cause': 'x', 'solution': 'y'})
act('loto', lt['id'], 'unlock', {'confirm': 'yes'})
ok('条件满足后解锁', get('loto', id=lt['id'])['status'] == 'unlocked')
se = get('special_equipment', code='SE-41100345')
ok('特种设备：已超期、剩余天数为负', se['status'] == 'overdue' and se['days_left'] < 0, (se['status'], se['days_left']))
act('special_equipment', se['id'], 'urgent', {'org': '检验院'})
si = get('special_insp', se=se['id'])
crud.update_('special_insp', si['id'], {'insp_date': TODAY.isoformat(), 'result': 'pass'}, ADMIN)
se = get('special_equipment', id=se['id'])
ok('检验合格 → 下次检验 + 1 年、状态“在检有效”', se['status'] == 'valid' and se['days_left'] >= 364, (se['status'], se['days_left']))
vs = get('special_equipment', code='SE-31370123')
ok('即将到期（30 天内）', vs['status'] == 'due', vs['status'])
act('special_equipment', vs['id'], 'schedule', {'plan_date': (TODAY + timedelta(days=3)).isoformat()})
ok('安排检验：关联设备排了停机计划（排产避开）', get('downtime_plan', TABLES['downtime_plan'].c.reason.like('%' + vs['code'] + '%')) is not None)
ok('证书：过期 / 即将到期状态', get('safety_cert', cert_no='CC-2022-1180')['status'] == 'expired' and get('safety_cert', cert_no='GC-2023-0871')['status'] == 'expiring')
inc = get('safety_incident', itype='near_miss')
res = act('safety_incident', inc['id'], 'ai_grade')
ok('事故事件：AI 辅助分级（规则版）', res['grade'] == 'D', res['msg'])
hz = new('hazard', {'location': '配电房', 'description': '配电柜带电裸露线头', 'plan_date': (TODAY - timedelta(days=1)).isoformat()})
res = act('hazard', hz, 'ai_risk')
SF.safety_tick()
ok('隐患：风险分级 + 超期', get('hazard', id=hz)['risk'] == 'high' and get('hazard', id=hz)['status'] == 'overdue', res['msg'])

# ───────────────────────── H ─────────────────────────
section('H 资产')
aa = get('asset_accept', status='capitalized')
fa = get('fixed_asset', id=aa['asset'])
ok('验收转固 → 资产卡片 + 入账流水（docflow AA-FA）', fa and fa['original'] == 420000 and get('asset_ledger', asset=fa['id'], ctype='in') and get('doc_link', rule='AA-FA'))
aa2 = get('asset_accept', status='accepting')
r, d = raises(lambda: act('asset_accept', aa2['id'], 'capitalize'))
ok('结论不是合格不能转固', r, d)
fa1 = get('fixed_asset', code='FA-00001')
ok('折旧：两个月直线法', fa1['accum_depr'] > 0 and abs(fa1['net'] - (fa1['original'] - fa1['accum_depr'])) < 0.01, (fa1['accum_depr'], fa1['net']))
tr = get('asset_transfer', status='pending')
act('asset_transfer', tr['id'], 'confirm', {'received_by': '林峰'})
fa4 = get('fixed_asset', id=tr['asset'])
ok('调拨接收确认：部门 / 保管人 / 位置更新、流水', fa4['dept'] == '铸造车间' and fa4['custodian'] == '林峰' and get('asset_ledger', asset=fa4['id'], ctype='transfer'))
ln = new('asset_transfer', {'asset': fa4['id'], 'ttype': 'lend', 'to_dept': '兄弟厂'})
act('asset_transfer', ln, 'confirm')
ok('外借：资产“外借”、单据“在外”', get('fixed_asset', id=fa4['id'])['status'] == 'lent' and get('asset_transfer', id=ln)['status'] == 'out')
act('asset_transfer', ln, 'confirm')
ok('外借归还：回原部门', get('fixed_asset', id=fa4['id'])['status'] == 'in_use' and get('fixed_asset', id=fa4['id'])['dept'] == '铸造车间')
sc = get('asset_scrap', status='liability')
ok('报废：未到一半使用年限 → 先责任认定', sc is not None)
r, d = raises(lambda: act('asset_scrap', sc['id'], 'approve'))
ok('责任认定前不能批准', r, d)
act('asset_scrap', sc['id'], 'confirm_liability', {'liability': '正常老化，无人员责任'})
act('asset_scrap', sc['id'], 'approve')
res = act('asset_scrap', sc['id'], 'dispose')
sc = get('asset_scrap', id=sc['id'])
fa3 = get('fixed_asset', id=sc['asset'])
ok('报废：审批 → 处置、算损益、资产已处置、设备报废', fa3['status'] == 'scrapped' and fa3['net'] == 0 and abs(sc['gain_loss'] - (120000 - sc['net'])) < 0.01
   and get('equipment', id=fa3['equipment'])['status'] == 'scrapped', res['msg'])
rc = AS.reconcile(start=(TODAY.replace(day=1) - timedelta(days=70)).isoformat(), end=TODAY.isoformat(), user=ADMIN)
ok('期间对账：期初 + 变动 = 期末，全部相符', rc['rows'] and not rc['diff'], rc['diff'][:2])
with db.engine.begin() as c:
    r1 = AS.depreciate(c, (TODAY.replace(day=1) - timedelta(days=1)).strftime('%Y-%m'))
ok('同一期间不重复折旧', r1['assets'] == 0, r1)

# ───────────────────────── I ─────────────────────────
section('I 告警规则')
tl = db.metadata.tables['tag_latest']


def set_tag(eid, name, v):
    with db.engine.begin() as c:
        r = c.execute(tl.update().where(tl.c.key == f'T:{eid}/{name}').values(num=v, value=str(v), ts=clock.now()))
        if not r.rowcount:
            c.execute(tl.insert().values(key=f'T:{eid}/{name}', equipment=eid, name=name, num=v, value=str(v), ts=clock.now()))


e4 = eqid('CNC4')
rid = new('eval_rule', {'name': 'T 温度', 'equipment': e4, 'level': 'critical', 'action': 'alarm_fault', 'cooldown_min': 0})
new('eval_cond', {'rule': rid, 'point': 'Test/Temp', 'op': 'gt', 'v1': 70})
act('eval_rule', rid, 'activate')
set_tag(e4, 'Test/Temp', 65)
AL.run_once()
ok('没超阈值不触发', get('rule_fire', rule=rid) is None)
set_tag(e4, 'Test/Temp', 75)
st1 = AL.run_once()
fire = get('rule_fire', rule=rid)
al = get('alarm', id=fire['alarm']) if fire else None
ok('超阈值 → 报警记录 + 故障申报 + 触发次数', fire and al and al['end'] is None and fire['fault_report'] and get('eval_rule', id=rid)['fire_count'] == 1, st1)
AL.run_once()
ok('持续超限不重复触发', len(rows('rule_fire', rule=rid)) == 1)
set_tag(e4, 'Test/Temp', 60)
AL.run_once()
ok('恢复 → 结束报警', get('alarm', id=fire['alarm'])['end'] is not None and get('rule_fire', id=fire['id'])['cleared_at'] is not None)
rid2 = new('eval_rule', {'name': 'T 持续', 'equipment': e4, 'duration_s': 3600})
new('eval_cond', {'rule': rid2, 'point': 'role:temp', 'op': 'gt', 'v1': 50})
new('eval_cond', {'rule': rid2, 'point': 'Test/Temp', 'op': 'between', 'v1': 0, 'v2': 100})
act('eval_rule', rid2, 'activate')
AL.run_once()
ok('持续时间未到不触发', get('rule_fire', rule=rid2) is None)
x = AL.parse_rule('主轴温度超过 80 度持续 5 分钟报严重并转维修')
ok('一句话规则（规则版）', x['level'] == 'critical' and x['duration_s'] == 300 and x['action'] == 'alarm_fault' and x['conds'][0]['v1'] == 80, x)
res = AL.rule_draft({'text': '空压机排气压力低于 0.6 或高于 0.85 MPa', 'equipment': eqid('AIR1')}, ADMIN)
ok('一句话 → 规则草稿（超出范围）', get('eval_cond', rule=res['id'])['op'] == 'outside', res['msg'])
res = act('eval_rule', get('eval_rule', code='ER-001')['id'], 'test')
ok('试算：对设备模型下的每台设备算一遍', len(res['rows']) >= 4, res['msg'])

# ───────────────────────── J ─────────────────────────
section('J 物联网 FastBee')
pf = get('iot_platform', code='FBDEMO')
ok('模拟平台同步：分类 / 产品 / 物模型 / 设备 / 分组 / 告警', len(rows('iot_category', platform=pf['id'])) == 2 and len(rows('iot_product', platform=pf['id'])) == 2
   and len(rows('iot_device', platform=pf['id'])) == 4 and len(rows('iot_alert', platform=pf['id'])) == 2)
d2 = get('iot_device', serial='FB-CNC-02')
ok('设备对应到设备台账（FastBee ID 回写）', d2['equipment'] == eqid('CNC2') and get('equipment', id=eqid('CNC2'))['fastbee_id'] == '5002')
with db.engine.begin() as c:
    st2 = IO.poll(c, get('iot_platform', id=pf['id']))
from smartmom.schema import ts_point_t  # noqa: E402
with db.engine.connect() as c:
    n_fb = c.execute(sa.select(sa.func.count()).select_from(ts_point_t).where(ts_point_t.c.key.like('FB:FB-CNC-02/%'))).scalar()
ok('拉取遥测：时序 + 最新值 + 采集点（按监控点路径）', st2['devices'] == 4 and get('tag_point', equipment=eqid('CNC2'), name='Spindle/Temp') is not None and n_fb >= 3, (st2, n_fb))
mon = IO.iot_monitor(user=ADMIN)
ok('设备实例监控：FastBee ID、最新上报、联网状态', any(r['code'] == 'CNC2' and r['fastbee_id'] == '5002' and r['net'] == 'online' for r in mon['items']))
with db.engine.connect() as c:
    key = c.execute(sa.select(ts_point_t.c.key).where(ts_point_t.c.key == 'FB:FB-CNC-02/Spindle/Temp')).scalar()
h = IO.iot_history(key, (NOW - timedelta(days=10)).isoformat(sep=' '), None, 'auto', ADMIN)
ok('历史记录：30 天演示历史按小时汇总', h['interval'] == '1h' and len(h['series'][key]) >= 200, (h['interval'], len(h['series'][key])))
ok('历史导出 CSV', IO.iot_history_csv(key, '', '', 'raw', ADMIN).body.decode('utf-8-sig').count('\n') >= 2)
ck = IO.cockpit(user=ADMIN)
ok('全场运行看板', ck['equipment'] >= 17 and ck['iot']['devices'] == 4 and 'spot' in ck['work_today'], ck['iot'])
res = act('iot_product', get('iot_product', ext_id='102')['id'], 'make_template')
ok('产品 → 设备模型点位', len(get('device_template', id=res['id'])['points']) >= 3, res['msg'])
mb = rows('monitor_binding')[0]
ok('产品监控点设置：监控点数、应用到设备', mb['points'] >= 4 and mb['last_sync'] is not None, mb['points'])
al_ = get('iot_alert', ext_id='32')
res = act('iot_alert', al_['id'], 'to_rule')
ok('FastBee 告警配置 → 评估规则', get('eval_cond', rule=res['id'])['op'] == 'lt', res['msg'])


class FB(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        body = json.loads(self.rfile.read(n) or b'{}')
        if self.path == '/login':
            return self._send(200, {'code': 200, 'token': 'tok-1'} if body.get('password') == 'pw' else {'code': 500, 'msg': 'bad password'})
        if self.path == '/iot/runtime/service/invoke' and self.headers.get('Authorization') == 'Bearer tok-1':
            INVOKED.append(body)
            return self._send(200, IO.mock_call('INVOKE', body))
        self._send(404, {})

    def do_GET(self):
        u = urlparse(self.path)
        if self.headers.get('Authorization') != 'Bearer tok-1':
            return self._send(401, {'code': 401, 'msg': 'auth'})
        code = {'/iot/category/list': 'CATEGORY', '/iot/product/list': 'PRODUCT', '/iot/model/list': 'MODEL', '/iot/device/list': 'DEVICE', '/iot/group/list': 'GROUP',
                '/iot/alert/list': 'ALERT', '/iot/device/runningStatus': 'STATUS', '/iot/firmware/list': 'FIRMWARE'}.get(u.path)
        if not code:
            return self._send(404, {'code': 404})
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        self._send(200, IO.mock_call(code, q))


INVOKED = []
srv = HTTPServer(('127.0.0.1', 0), FB)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f'http://127.0.0.1:{srv.server_address[1]}'
rp = new('iot_platform', {'code': 'FBREAL', 'name': '真实 FastBee（本地模拟服务）', 'ptype': 'fastbee', 'base_url': base, 'username': 'admin', 'password': 'pw', 'enabled': False})
res = act('iot_platform', rp, 'test')
p = get('iot_platform', id=rp)
ok('真实平台：建开放平台连接器 + 操作、登录拿令牌、连接测试', p['connector'] and p['token'] == 'tok-1' and len(rows('int_operation', connector=p['connector'])) == 10, res['msg'])
res = act('iot_platform', rp, 'sync')
ok('真实平台同步（走连接器操作，有报文追踪）', len(rows('iot_device', platform=rp)) == 4 and rows('int_message', job=f'iot:FBREAL'), res['msg'])
ok('产品固件随平台同步（L521）', len(rows('iot_firmware', platform=rp)) == 1 and get('iot_firmware', platform=rp)['product'] is not None)
rdev = get('iot_device', platform=rp, serial='FB-CNC-01')
res = act('iot_device', rdev['id'], 'invoke', {'identifier': 'reset_alarm', 'value': 1})
ok('真实平台下发指令：POST runtime/service/invoke（serialNumber + identifier + remoteCommand）',
   INVOKED and INVOKED[-1].get('serialNumber') == 'FB-CNC-01' and INVOKED[-1].get('identifier') == 'reset_alarm', (res, INVOKED[-1:]))
with db.engine.begin() as c:
    db.update(c, 'iot_platform', rp, {'token': 'expired'}, raw=True)
    db.update(c, 'int_connector', p['connector'], {'secret': {'token': 'expired'}}, raw=True)
res = act('iot_platform', rp, 'test')
ok('令牌过期（401）自动重新登录', get('iot_platform', id=rp)['token'] == 'tok-1', res['msg'])
srv.shutdown()

# ───────────────────────── K ─────────────────────────
section('K 运维分析 / 数据集')
rel = RE.reliability(30, ADMIN)
ok('可靠性分析：按车间', rel['rows'] and all('mtbf_h' in r and 'availability' in r for r in rel['rows']), rel['rows'][0])
rep = RE.repair_stats(30, ADMIN)
ok('维修统计：排名 / 次数 / 费用 / MTTR', rep['rows'] and rep['rows'][0]['rank'] == 1)
cs = RE.cost_stats(30, ADMIN)
ok('成本统计：备件 / 人工 / 外委 / 占比', cs['rows'] and abs(sum(r['share'] or 0 for r in cs['rows']) - 1) < 0.01, cs['total'])
lb = RE.labor_stats(30, ADMIN)
ok('工时统计：按人员', lb['rows'] and any(r['employee'] == '周涛' for r in lb['rows']))
bm = RE.benchmark('cnc', 30, ADMIN)
ok('效能对标：同型号设备', bm['template'] == 'cnc' and len(bm['rows']) >= 4)
from smartmom.impl import reports as IR  # noqa: E402
ok('报表设计器数据集已登记', {'rectification', 'fault_report', 'iot_hourly', 'asset_ledger'} <= set(IR.DATASETS))
with db.engine.connect() as c:
    rd = db.metadata.tables['report_def']
    n_rd = c.execute(sa.select(sa.func.count()).select_from(rd).where(rd.c.source == 'eam')).scalar()
ok('演示报表预置（报表设计器）', n_rd >= 3, n_rd)
done = CM.run_ticks(force=True)
ok('后台任务都能跑', {'eam_plans', 'eam_overdue', 'eam_safety', 'eam_tooling_life', 'eam_iot_poll'} <= set(done), done)

# ───────────────────────── L ─────────────────────────
section('L 设备健康 PHM：特征 / 算法 / 模型 / 实例 / 预测 / 健康 / 劣化 / 风险 / 数据健康')
from smartmom.eam_ext import phm as PH, phm_case as PC, scada as SC  # noqa: E402
from smartmom import ts as TS  # noqa: E402
algos = rows('phm_algo')
ok('内置算法类型 6 个（阈值 / 线性 / 指数 / 健康指数 / 威布尔 / Z 分数）', {a['impl'] for a in algos} >= {'threshold', 'linear', 'exponential', 'health', 'weibull', 'zscore'}
   and all(a['source'] == 'builtin' for a in algos if a['code'].startswith('ALG-')))
a_lin = get('phm_algo', code='ALG-LIN')
with db.engine.begin() as c:
    db.update(c, 'phm_algo', a_lin['id'], {'name': 'x'}, raw=True)
res = act('phm_algo', a_lin['id'], 'restore')
ok('恢复内置', get('phm_algo', id=a_lin['id'])['name'] == '线性退化', res['msg'])
f1 = new('phm_feature', {'name': '测试特征', 'calc': 'mean', 'input_role': 'temp'})
res = act('phm_feature', f1, 'ai_formula', {'text': '最近 12 小时主轴振动的峰峰值，超过 3 算超限'})
f = get('phm_feature', id=f1)
ok('一句话起草特征（规则版）：峰峰值 / 振动 / 12 h / 阈值 3', f['calc'] == 'p2p' and f['input_role'] == 'vib' and f['window_h'] == 12 and f['threshold'] == 3, res)
res = act('phm_feature', f1, 'ai_formula', {'text': 'kurtosis of spindle vibration over the last 2 days'})
f = get('phm_feature', id=f1)
ok('一句话起草特征（英文）', f['calc'] == 'kurtosis' and f['input_role'] == 'vib' and f['window_h'] == 48, res)
res = act('phm_feature', f1, 'revise')
ok('特征修订：新版本草稿、旧版本作废', get('phm_feature', id=res['id'])['version'] not in ('V1', None) and get('phm_feature', id=f1)['status'] == 'obsolete', res['msg'])
cnc2, cnc3, air1 = eqid('CNC2'), eqid('CNC3'), eqid('AIR1')
with db.engine.connect() as c:
    fv, fpt, fn = PH.feature_value(c, get('phm_feature', code='FT-VIB-RMS'), cnc2)
ok('特征值：按测点类型解析到 Spindle/Vib、24 h 窗口', fv is not None and fpt == 'Spindle/Vib' and fn >= 1, (fv, fpt, fn))
xs = [0, 1, 2, 3, 4]
lr = PH.linreg(xs, [0.1 + 0.05 * x for x in xs])
ok('线性回归：斜率 / R²', lr and abs(lr[1] - 0.05) < 1e-9 and lr[2] > 0.999, lr)
pm1 = get('phm_model', code='PM-001')
ok('预测模型发布、按设备模型批量建实例（6 台加工中心，已批准）', pm1['status'] == 'published' and len(rows('phm_instance', model=pm1['id'])) == 6
   and all(i['approval'] == 'approved' for i in rows('phm_instance', model=pm1['id'])) and 'FT-VIB-RMS' in (pm1['input_req'] or ''), pm1['input_req'])
res = act('phm_model', pm1['id'], 'batch_instances')
ok('再批量建：已有的跳过', len(rows('phm_instance', model=pm1['id'])) == 6, res['msg'])
m_bad = new('phm_model', {'name': '无特征模型', 'algo': a_lin['id']})
ok('线性退化至少 1 个特征才能发布', raises(lambda: act('phm_model', m_bad, 'publish'))[0])
ok('失效值不能等于基准值', raises(lambda: new('phm_model_feature', {'model': m_bad, 'feature': get('phm_feature', code='FT-VIB-RMS')['id'], 'baseline': 3, 'fail_value': 3}))[0])
i2 = get('phm_instance', model=pm1['id'], equipment=cnc2)
ok('实例：测点自动解析、触发条件', 'Spindle/Vib' in (i2['points'] or '') and 'RUL' in (i2['trigger'] or ''), (i2['points'], i2['trigger']))
res = act('phm_instance', i2['id'], 'run')
ok('线性退化：CNC2 健康分 < 60、剩余寿命 10～60 天、P10 ≤ RUL ≤ P90、置信度', res['health'] is not None and res['health'] < 60 and 10 <= res['rul_days'] <= 60
   and res['p10'] <= res['rul_days'] <= res['p90'] and res['confidence'] > 0.5 and res['trigger'], {k: res.get(k) for k in ('health', 'rul_days', 'p10', 'p90', 'confidence')})
pr2 = get('phm_prediction', TABLES['phm_prediction'].c.equipment == cnc2, TABLES['phm_prediction'].c.status.in_(('pending', 'suggested')))
ok('预测结果：预计失效、建议维护窗口、可执行窗口、风险、备件就绪、完整率、退化曲线', pr2 and pr2['fail_at'] and pr2['win_start'] and pr2['win_end'] and pr2['win_end'] <= pr2['fail_at']
   and pr2['exec_window'] and pr2['risk'] == 'high' and pr2['spares_ready'] in ('yes', 'short', 'na') and pr2['completeness'] > 0.8 and len(pr2['series'] or []) >= 20,
   pr2 and {k: pr2.get(k) for k in ('rul_days', 'risk', 'exec_window', 'spares_ready', 'completeness')})
res3 = act('phm_instance', get('phm_instance', model=pm1['id'], equipment=cnc3)['id'], 'run')
ok('平稳的设备不外推剩余寿命（CNC3）', res3['rul_days'] is None and res3['health'] >= 90, res3['msg'])
a_exp = get('phm_algo', code='ALG-EXP')
m_exp = new('phm_model', {'name': '主轴轴承（指数退化）', 'algo': a_exp['id'], 'template': pm1['template'], 'part_type': '主轴轴承', 'horizon_days': 60, 'lookback_days': 30})
for mf in rows('phm_model_feature', model=pm1['id']):
    new('phm_model_feature', {'model': m_exp, 'feature': mf['feature'], 'weight': mf['weight'], 'fail_value': mf['fail_value']})
act('phm_model', m_exp, 'publish')
ie = new('phm_instance', {'name': '指数退化 · CNC2', 'model': m_exp, 'equipment': cnc2})
ok('新实例默认草稿、要审批', get('phm_instance', id=ie)['approval'] == 'draft')
act('phm_instance', ie, 'submit')
act('phm_instance', ie, 'approve')
ok('提交审批 → 批准上线', get('phm_instance', id=ie)['approval'] == 'approved')
rese = act('phm_instance', ie, 'run')
ok('指数退化：剩余寿命 + 区间', rese['rul_days'] is not None and 0 < rese['rul_days'] < 120 and rese['p10'] <= rese['rul_days'], {k: rese.get(k) for k in ('rul_days', 'p10', 'p90', 'confidence')})
pe = get('phm_prediction', instance=ie)
ok('忽略要选处置原因', pe and raises(lambda: act('phm_prediction', pe['id'], 'ignore'))[0])
act('phm_prediction', pe['id'], 'ignore', {'reason': get('disposal_reason', code='IG-DUP')['id']})
ok('忽略预测', get('phm_prediction', id=pe['id'])['status'] == 'ignored')
# 威布尔：AIR1 补 4 次故障（间隔 30 / 45 / 60 天）
with db.engine.begin() as c:
    for d_ in (150, 120, 75, 15):
        db.insert(c, 'repair_order', {'equipment': air1, 'fault': '排气压力低', 'reported_at': NOW - timedelta(days=d_), 'status': 'verified', 'src_biz': 'manual'}, raw=True)
resw = act('phm_instance', get('phm_instance', model=get('phm_model', code='PM-003')['id'])['id'], 'run')
ok('威布尔：β / η、时域内故障概率、中位剩余寿命', resw.get('beta') and resw.get('eta') and 0 < resw.get('prob', 0) < 1 and resw['rul_days'] is not None, resw['msg'])
with db.engine.begin() as c:
    h2 = PH.health_of(c, get('equipment', id=cnc2))
ok('设备健康：CNC2 健康分取模型健康分、等级劣化 / 危险、风险高（关键度 A）', h2['score'] < 60 and h2['grade'] in ('poor', 'danger') and h2['risk'] == 'high'
   and h2['criticality'] == 'A' and any(x['kind'] == 'model' for x in h2['contributors']), {k: h2[k] for k in ('score', 'grade', 'risk', 'criticality')})
with db.engine.connect() as c:
    n0 = c.execute(sa.select(sa.func.count()).select_from(TABLES['health_snapshot'])).scalar()
PH.health_tick()
with db.engine.connect() as c:
    n1 = c.execute(sa.select(sa.func.count()).select_from(TABLES['health_snapshot'])).scalar()
ok('每小时健康快照 + 设备台账健康分', n1 > n0 and get('equipment', id=cnc2)['health_score'] == h2['score'], (n0, n1))
hl = PH.health_list(user=ADMIN)
ok('健康评估列表：按分数升序、CNC2 在前、有趋势', hl['items'][0]['code'] == 'CNC2' and len(hl['items'][0]['trend']) >= 10 and sum(hl['counts'].values()) == len(hl['items']))
hd = PH.health_detail(cnc2, user=ADMIN)
ok('单台设备：测点实时值 + 履历 + 实例 + 30 天趋势', hd['points'] and {x['kind'] for x in hd['history']} >= {'case', 'prediction', 'alarm'} and hd['instances'] and len(hd['trend']) >= 20)
dg = PH.degradation(cnc2, 7, user=ADMIN)
vib = next((r for r in dg['rows'] if r['feature'] == 'FT-VIB-RMS'), None)
ok('劣化分析：振动均方根本周期值比基准高、判劣化、给建议', vib and vib['deviation'] > 0.2 and vib['judge'] in ('degrading', 'severe') and vib['advice'] and len(vib['series']) >= 20,
   vib and {k: vib[k] for k in ('current', 'baseline', 'deviation', 'judge')})
dg1 = PH.degradation(cnc3, 1, user=ADMIN)
ok('劣化分析：平稳设备判正常', dg1['rows'] and all(r['judge'] in ('normal', 'attention') for r in dg1['rows']), [(r['feature'], r['deviation']) for r in dg1['rows']])
slope = {x: next((r for r in PH.degradation(x, 1, user=ADMIN)['rows'] if r['feature'] == 'FT-TEMP-SLOPE'), None) for x in (cnc2, cnc3)}
ok('劣化分析：在升温的设备仍判劣化，每天升 0.03 ℃ 的不判', slope[cnc2] and slope[cnc2]['judge'] in ('degrading', 'severe') and slope[cnc3] and slope[cnc3]['judge'] == 'normal',
   {k: v and (v['current'], v['deviation'], v['judge']) for k, v in slope.items()})
rk = PH.risk_analysis(user=ADMIN)
ok('风险分析：可能性 × 关键度，车间矩阵', rk['rows'][0]['code'] == 'CNC2' and rk['rows'][0]['risk'] == 'high' and any(m['high'] >= 1 for m in rk['matrix']))
key = 'TEST:stuck'
with db.engine.begin() as c:
    TS.point(key, equipment=cnc3, name='Test/Stuck', unit='bar', conn=c)
    TS.write([(key, NOW - timedelta(minutes=5 * i), 5.0) for i in range(12)], conn=c)
dh = PH.data_health(cnc3, 24, user=ADMIN)
st_ = next((r for r in dh['rows'] if r['point'] == 'Test/Stuck'), None)
ok('数据健康：采样周期估计、卡死诊断、模型不可用', st_ and st_['status'] == 'bad' and not st_['usable'] and st_['period_s'] == 300 and any('卡死' in x for x in st_['issues']), st_)
ok('数据健康：FastBee 功能（指令）不算测点', not any(r['point'] == 'reset_alarm' for r in PH.data_health(0, 24, user=ADMIN)['rows']))

# ───────────────────────── M ─────────────────────────
section('M 诊断案例 / 维护建议 → EAM 回写 / 故障模式 / 模型评估 / 备件预测 / 价值 / 关键度')
k2 = get('phm_case', TABLES['phm_case'].c.equipment == cnc2, TABLES['phm_case'].c.status.in_(('investigating', 'suggested')))
fm1 = get('fault_mode', code='FM-001')
ok('告警规则“报警 + 诊断案例”：同设备告警并入一个案例，证据汇总、推荐故障模式', k2 and k2['alarms'] >= 3 and k2['fault_mode'] == fm1['id'] and '主轴轴承磨损' in (k2['hypothesis'] or '')
   and len(rows('phm_case_evidence', case=k2['id'])) >= 3, k2 and (k2['alarms'], k2['fault_mode'], k2['hypothesis'], len(rows('phm_case_evidence', case=k2['id']))))
ok('同一设备同时只开一个案例', raises(lambda: new('phm_case', {'title': 'x', 'equipment': cnc2}))[0])
with db.engine.begin() as c:
    aid = db.insert(c, 'alarm', {'equipment': cnc2, 'msg': '[ER-002] 主轴振动持续偏高', 'start': NOW}, raw=True)
    cid_ = PC.on_alarm(c, db.get(c, 'alarm', aid), db.get(c, 'eval_rule', code='ER-002'))
ok('新告警并入进行中的案例', cid_ == k2['id'] and get('phm_case', id=k2['id'])['alarms'] == k2['alarms'] + 1)
k4 = new('phm_case', {'title': 'CNC4 主轴异响', 'equipment': eqid('CNC4')})
res = act('phm_case', k4, 'merge', {'target': k2['id']})
ok('案例合并', get('phm_case', id=k4)['status'] == 'merged' and get('phm_case', id=k4)['merged_into'] == k2['id'], res['msg'])
sug = get('maint_suggestion', prediction=pr2['id'])
ok('预测 → 维护建议（待审，带预计失效与处置）', sug and sug['status'] == 'pending' and sug['stype'] == 'replace' and 'SP-BRG-7014' in (sug['action'] or ''), (sug or {}).get('action'))
res = act('maint_suggestion', sug['id'], 'approve')
ro = get('repair_order', id=res['id'])
ok('审核通过 → docflow 下推维修工单（来源 PHM）', ro and ro['src_biz'] == 'phm' and ro['suggestion'] == sug['id'] and get('maint_suggestion', id=sug['id'])['status'] == 'issued'
   and get('maint_suggestion', id=sug['id'])['eam_doc'] == ro['code'], res['msg'])
MU = {'username': 'maint', 'name': '设备员周涛', 'role_list': ['maint'], 'employee': get('employee', code='E012')['id']}
act('repair_order', ro['id'], 'start', {}, MU)
ok('EAM 开工 → 建议“EAM 处理中”', get('maint_suggestion', id=sug['id'])['status'] == 'processing', get('maint_suggestion', id=sug['id'])['eam_status'])
act('repair_order', ro['id'], 'finish', {'cause': '轴承磨损', 'solution': '更换主轴轴承'}, MU)
act('repair_order', ro['id'], 'verify', {}, MU)
ok('EAM 完成 → 建议“已完成”、预测结果关闭（反写）', get('maint_suggestion', id=sug['id'])['status'] == 'done' and get('phm_prediction', id=pr2['id'])['status'] == 'closed')
s_m = new('maint_suggestion', {'stype': 'maint', 'equipment': eqid('CNC1'), 'action': '主轴润滑系统保养', 'source': 'manual'})
res = act('maint_suggestion', s_m, 'approve')
mr = get('maint_record', id=res['id'])
ok('保养类建议 → 保养工单（按保养模板铺保养项）', mr and mr['kind'] == 'maint' and mr['suggestion'] == s_m and mr['code'].startswith('BY'), (res['msg'], mr and mr['tpl']))
act('phm_case', k2['id'], 'suggest', {'stype': 'inspect', 'action': '复查主轴轴承'})
s_k = get('maint_suggestion', case=k2['id'], status='pending')
ok('驳回建议要选原因', s_k and raises(lambda: act('maint_suggestion', s_k['id'], 'reject'))[0])
act('maint_suggestion', s_k['id'], 'reject', {'reason': get('disposal_reason', code='RJ-NOWIN')['id']})
ok('驳回建议后案例回到调查中', get('maint_suggestion', id=s_k['id'])['status'] == 'rejected' and get('phm_case', id=k2['id'])['status'] == 'investigating')
ok('误报关闭要选“误报”类原因', raises(lambda: act('phm_case', k2['id'], 'close', {'conclusion': 'false_alarm', 'reason': get('disposal_reason', code='CL-FIXED')['id']}))[0])
act('phm_case', k2['id'], 'close', {'conclusion': 'avoided', 'reason': get('disposal_reason', code='CL-FIXED')['id'], 'feedback': '更换轴承'})
k2c = get('phm_case', id=k2['id'])
ok('关闭案例：避免停机按故障模式折算、告警确认、故障模式命中次数', k2c['status'] == 'closed' and k2c['avoided_h'] == 16 and get('fault_mode', id=fm1['id'])['hits'] == 1
   and all(get('alarm', id=a['alarm'])['ack_by'] for a in rows('phm_case_alarm', case=k2['id'])), k2c['avoided_h'])
ev = {r['code']: r for r in PH.evaluation(12, user=ADMIN)['rows']}
e1 = ev['PM-001']
ok('模型评估（回测）：命中 / 误报 / 漏报、精确率 / 召回率、提前期、判定', e1['hit'] >= 1 and e1['false'] >= 2 and e1['miss'] >= 1 and e1['lead_days'] == 20 and e1['verdict'] == 'fail'
   and e1['precision'] < 0.7, {k: e1[k] for k in ('hit', 'false', 'miss', 'pending', 'precision', 'recall', 'lead_days', 'verdict')})
ok('模型评估报告（GB/T 43555 口径）', 'GB/T 43555' in PH.evaluation(12, user=ADMIN)['report'])
ok('预测结果回写验证结果（命中）', get('phm_prediction', TABLES['phm_prediction'].c.equipment == eqid('CNC1'), TABLES['phm_prediction'].c.model == pm1['id'])['outcome'] == 'hit')
sp = PH.spares(90, user=ADMIN)
brg = [r for r in sp['rows'] if r['spare_code'] == 'SP-BRG-7014']
ok('备件需求预测：结构部件寿命 / 保养计划来源、需求时间、累计 vs 库存、风险与建议', brg and all(r['risk'] in ('high', 'mid') for r in brg) and {r['source'] for r in sp['rows']} & {'life', 'plan'},
   [(r['source'], r['need_at'], r['cum'], r['stock'], r['risk']) for r in brg])
res = PH.spares_push({'days': 90}, user=ADMIN)
ok('备件需求推送请购单', res['ok'] and (res['codes'] or res['msg']), res['msg'])
vt = PH.value_tracking(12, user=ADMIN)
c1 = next((x for x in vt['cases'] if x['equipment'] == 'CNC1'), None)
ok('价值追踪：避免停机 × 停机损失费率（车间级优先）、策略对比、设备汇总', c1 and c1['rate'] == 4500 and c1['loss_avoided'] == c1['hours'] * 4500 and vt['strategy']['predictive']['count'] >= 1
   and vt['total']['loss'] >= 18000 and vt['by_equipment'], (c1, vt['total']))
cr = get('criticality_rule', code='CR01')
res = act('criticality_rule', cr['id'], 'evaluate')
ok('关键度评估：五个维度加权 → A / B / C', sum(res['counts'].values()) == len(rows('equipment')) and get('equipment', id=cnc2)['criticality'] == 'A' and get('equipment', id=cnc2)['crit_score'],
   res['msg'])
cr2 = new('criticality_rule', {'name': '只看安全', 'w_prod': 0, 'w_safety': 1, 'w_quality': 0, 'w_cost': 0, 'w_redund': 0, 'formula': 'IF(safety >= 5, "A", "C")'})
lv, sc_ = PC.crit_of(get('criticality_rule', id=cr2), {**get('equipment', id=cnc2), 'crit_safety': 5})
ok('关键度覆盖公式', lv == 'A', (lv, sc_))
ok('A 类分数线不能低于 B 类', raises(lambda: crud.update_('criticality_rule', cr2, {'th_a': 1, 'th_b': 2}, ADMIN))[0])
with db.engine.begin() as c:
    for i in rows('phm_instance', model=pm1['id']):
        db.update(c, 'phm_instance', i['id'], {'next_eval': NOW - timedelta(hours=1)}, raw=True)
PH.phm_tick()
ok('到点运行模型实例（后台作业）', all(i['last_run'] for i in rows('phm_instance', model=pm1['id'])))

# ───────────────────────── N ─────────────────────────
section('N 组态 / 大屏 / FastBee 其余（固件、指令权限）')
scr = get('scada_view', kind='screen')
ok('大屏参数配置生成的画面：3 台设备、分享令牌', scr and scr['devices'] == 3 and scr['share_token'] and scr['status'] == 'published', scr and scr['description'])
with db.engine.connect() as c:
    vd = SC.view_data(c, get('scada_view', id=scr['id']))
ok('运行时数据：绑定测点最新值 + 曲线', len(vd['values']) == 9 and all(v['value'] is not None for v in vd['values'].values())
   and set(vd['series']) == {f'c{e}' for e in (eqid('CNC1'), cnc2, cnc3)}, list(vd['values'].items())[:2])
pub = SC.scada_public(scr['share_token'])
ok('分享链接免登录只读', pub['view']['id'] == scr['id'] and pub['values'] and 'share_token' not in pub['view'])
ok('令牌不对 → 404', raises(lambda: SC.scada_public('x' * 24), 404)[0] and raises(lambda: SC.scada_public('short'), 404)[0])
res = act('scada_view', scr['id'], 'copy')
cp = get('scada_view', id=res['id'])
ok('复制组态（草稿副本）', cp['status'] == 'draft' and len(SC.widgets(cp)) == len(SC.widgets(scr)), res['msg'])
act('scada_view', res['id'], 'share')
tok = get('scada_view', id=res['id'])['share_token']
act('scada_view', res['id'], 'unshare')
ok('生成 / 取消分享', tok and not get('scada_view', id=res['id'])['share_token'] and raises(lambda: SC.scada_public(tok), 404)[0])
r2 = SC.make_screen({'name': '两台设备', 'equipment': [cnc2, air1], 'points': ['Spindle/Vib', 'discharge_pressure'], 'share': True}, user=ADMIN)
v2 = get('scada_view', id=r2['id'])
ok('大屏参数配置：选设备和变量 → 自动排版 + 链接', r2['share_url'] and v2['devices'] == 2 and len(SC.widgets(v2)) == 1 + 2 * 4 and r2['url'] == f"/eam/scada/{r2['id']}", r2)
ok('大屏参数配置：没选变量报错', raises(lambda: SC.make_screen({'equipment': [cnc2], 'points': []}, user=ADMIN))[0])
sv = new('scada_view', {'name': '独立组态测试', 'kind': 'free', 'canvas': {'widgets': [
    {'id': 'a', 'type': 'gauge', 'x': 0, 'y': 0, 'w': 100, 'h': 100, 'props': {'equipment': cnc2, 'path': 'Spindle/Temp'}},
    {'id': 'b', 'type': 'text', 'x': 0, 'y': 0, 'w': 100, 'h': 30, 'props': {'text': 'x'}}]}})
ok('独立组态：保存后统计关联设备', get('scada_view', id=sv)['devices'] == 1)
fw = get('iot_firmware', platform=pf['id'])
ok('产品固件（模拟平台同步）', fw and fw['version'] and fw['product'] == get('iot_product', platform=pf['id'], ext_id='101')['id'], fw)
d1 = get('iot_device', platform=pf['id'], serial='FB-CNC-01')
res = act('iot_device', d1['id'], 'invoke', {'identifier': 'reset_alarm', 'value': 1}, OPER)
pm_ = get('iot_command_perm', device=d1['id'], user='operator')
ok('指令权限：操作工按授权下发，次数扣减、有指令记录', pm_['times_left'] == 2 and get('iot_command_log', device=d1['id'], user='operator'), res['msg'])
ok('没有授权 → 403', raises(lambda: act('iot_device', d2['id'], 'invoke', {'identifier': 'reset_alarm'}, OPER), 403)[0])
ok('属性不能当指令下发', raises(lambda: act('iot_device', d1['id'], 'invoke', {'identifier': 'spindle_temp'}))[0])
rl = new('eval_rule', {'name': '主轴超温联动复位', 'equipment': eqid('CNC1'), 'level': 'warn', 'action': 'alarm', 'cmd_ident': 'reset_alarm', 'cmd_value': '1'})
with db.engine.begin() as c:
    AL._fire(c, db.get(c, 'eval_rule', rl), db.get(c, 'equipment', eqid('CNC1')), {'detail': 'Spindle/Temp = 70', 'value': 70})
ok('场景联动：规则触发时给对应物联网设备下发指令（指令记录）', get('iot_command_log', user=f"rule:{get('eval_rule', id=rl)['code']}", identifier='reset_alarm'))
ok('PHM 报表数据集已登记', {'phm_prediction', 'phm_case', 'health_snapshot'} <= set(IR.DATASETS))

# ───────────────────────── O OEE 口径 ─────────────────────────
# 三台测试机床，最近 4 小时都是运行 3h + 待机 1h（可用率 100%）：
#   T-OEE-A 没有理想节拍、没有产出；T-OEE-B 节拍 60s、合格 120 + 报废 10；T-OEE-C 没有理想节拍、合格 90 + 报废 10。
# 修复前：没节拍时性能率 = 运行 / 开动 = 75%，没产出时质量率 = 100% → A 的 OEE 75%、C 的 OEE 67.5%，都是编出来的。
section('O OEE 口径：缺数据的因子标未知，不出综合 OEE')
from smartmom.services import equipment as EQS  # noqa: E402
from smartmom.services.ai import day_kpi  # noqa: E402
from smartmom.mes_ext import boards as MB  # noqa: E402

t_now = clock.now()
t0 = t_now - timedelta(hours=4, minutes=1)


def setup_oee(c):
    ids = {}
    pe = TABLES['part_event']
    for code, ideal, good_n, bad_n in (('T-OEE-A', None, 0, 0), ('T-OEE-B', 60, 120, 10), ('T-OEE-C', None, 90, 10)):
        eid = db.insert(c, 'equipment', {'code': code, 'name': code, 'etype': 'cnc', 'ideal_cycle_s': ideal, 'status': 'running'})
        ids[code] = eid
        db.insert(c, 'equip_state', {'equipment': eid, 'state': 'Executing', 'start': t0, 'end': t0 + timedelta(hours=3), 'dur_s': 10800}, raw=True)
        db.insert(c, 'equip_state', {'equipment': eid, 'state': 'Idle', 'start': t0 + timedelta(hours=3), 'end': t0 + timedelta(hours=4), 'dur_s': 3600}, raw=True)
        for i in range(good_n + bad_n):
            ts = t0 + timedelta(minutes=1 + i)
            c.execute(pe.insert().values(sn=f'{code}-{i:03d}', t=ts, station=code, event='machined' if i < good_n else 'scrap', created_at=ts, updated_at=ts))
    return ids


with db.engine.begin() as c:
    OEQ = setup_oee(c)
with db.engine.connect() as c:
    oa, ob, oc = (EQS.oee_of(c, db.get(c, 'equipment', OEQ[k]), t_now - timedelta(hours=6), t_now) for k in ('T-OEE-A', 'T-OEE-B', 'T-OEE-C'))
ok('O1 没有理想节拍、没有产出：可用率照算 100%，性能率 / 质量率 / 综合 OEE 为空，并说明原因', oa and oa['A'] == 1.0 and oa['P'] is None and oa['Q'] is None and oa['OEE'] is None
   and '理想节拍' in (oa.get('reason') or '') and '产出' in (oa.get('reason') or ''), oa and {k: oa.get(k) for k in ('A', 'P', 'Q', 'OEE', 'reason')})
ok('O2 有理想节拍、有产出：完整 OEE = 100% × 54.2% × 92.3% = 50%，没有原因', ob and ob['A'] == 1.0 and ob['P'] == 0.542 and ob['Q'] == 0.923 and ob['OEE'] == 0.5 and not ob.get('reason'),
   ob and {k: ob.get(k) for k in ('A', 'P', 'Q', 'OEE', 'reason')})
ok('O3 没有理想节拍、有产出：质量率照算 90%，性能率和综合 OEE 为空，原因只提理想节拍', oc and oc['Q'] == 0.9 and oc['P'] is None and oc['OEE'] is None
   and '理想节拍' in (oc.get('reason') or '') and '产出' not in (oc.get('reason') or ''), oc and {k: oc.get(k) for k in ('A', 'P', 'Q', 'OEE', 'reason')})
api = EQS.oee(day='', hours=6, user=ADMIN)
ar = {r['code']: r for r in api['rows'] if r['code'].startswith('T-OEE-')}
ok('O4 OEE 分析接口：不完整的设备照样列出，OEE 为空、带原因；完整的照常', set(ar) == {'T-OEE-A', 'T-OEE-B', 'T-OEE-C'} and ar['T-OEE-A']['OEE'] is None
   and ar['T-OEE-A']['reason'] and ar['T-OEE-B']['OEE'] == 0.5, {k: (v['OEE'], v.get('reason')) for k, v in ar.items()})
with db.engine.connect() as c:
    bd = MB.board_downtime(c, t_now.date(), t_now.date())
st_rows = {r['code']: r for r in next(t for t in bd['tabs'] if t['key'] == 'state')['rows']}
avg_k = next(k for k in bd['kpis'] if k['label'] == '平均 OEE')
full = [r['oee'] for r in st_rows.values() if r['oee'] is not None]
ok('O5 设备停机看板：不完整的设备 OEE 显示空 + 说明原因；平均 OEE 只算完整设备', st_rows['T-OEE-A']['oee'] is None and st_rows['T-OEE-A'].get('oee_note')
   and st_rows['T-OEE-B']['oee'] == 50.0 and avg_k['value'] == (round(sum(full) / len(full), 1) if full else None),
   (st_rows['T-OEE-A'].get('oee'), st_rows['T-OEE-A'].get('oee_note'), avg_k))
bm = RE.benchmark(template='cnc', days=30, user=ADMIN)
brow = {r['code']: r for r in bm['rows']}
last_full = max(i for i, r in enumerate(bm['rows']) if r['oee'] is not None)
ok('O6 效能对标：不完整的设备不评级、排在有 OEE 的设备后面', brow['T-OEE-A']['oee'] is None and brow['T-OEE-A']['rating'] is None and brow['T-OEE-A'].get('oee_reason')
   and all(i > last_full for i, r in enumerate(bm['rows']) if r['oee'] is None), [(r['code'], r['oee'], r['rating']) for r in bm['rows']])
rel = RE.reliability(days=30, user=ADMIN)
ok('O7 可靠性按车间：OEE 平均只算完整设备（有空值也不报错）', rel['rows'] and all(r['oee'] is None or 0 <= r['oee'] <= 1 for r in rel['rows']))
k_ = day_kpi(None)
ko = {x['code']: x for x in k_['equipment']['oee'] if x['code'].startswith('T-OEE-')}
from smartmom.services.home import _avg_oee  # noqa: E402
full = [x['OEE'] for x in k_['equipment']['oee'] if x['OEE'] is not None]
ok('O8 驾驶舱 / 日报数据：不完整设备 OEE 为空带原因；平均 OEE 只算完整设备', 'T-OEE-A' in ko and ko['T-OEE-A']['OEE'] is None and ko['T-OEE-A'].get('reason')
   and _avg_oee(k_) == (round(sum(full) / len(full), 3) if full else None), {k: (v['OEE'], v.get('reason')) for k, v in ko.items()})
tr = EQS.oee_trend(OEQ['T-OEE-A'], hours=6, user=ADMIN)
ok('O9 每小时趋势：没数据的小时 OEE 为空，不补 0', tr['points'] and all(p['OEE'] is None for p in tr['points']), [p['OEE'] for p in tr['points']])

print()
passed = sum(1 for _, x in results if x)
print(f'{passed}/{len(results)} passed')
sys.exit(0 if passed == len(results) else 1)
