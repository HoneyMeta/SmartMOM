"""生产执行覆盖的演示数据（只在演示库 demo_seed=1、第一次时写；已有排班计划就跳过）。名字都是虚构的。"""
from datetime import timedelta

from .. import auth, db
from ..db import clock
from ..i18n import seed_text
from ..schema import TABLES


def _id(c, entity, **kw):
    r = db.get(c, entity, **kw)
    return r['id'] if r else None


def run(c):
    from ..services.production import release
    from . import errorproof, floor, roster
    now = clock.now()
    today = now.date()
    sys = {'username': 'system', 'name': '系统', 'role_list': ['admin'], 'employee': None}
    leader = {'username': 'leader', 'name': '班长张强', 'role_list': ['leader'], 'employee': _id(c, 'employee', code='E001')}

    # 班组类别 / 班组
    cats = {}
    for code, name, rule, ot in (('TC-PROD', '生产组', 'piece', 1.5), ('TC-QC', '质检组', 'hourly', 1.5), ('TC-MAINT', '维修组', 'monthly', 2.0)):
        cats[code] = db.insert(c, 'team_category', {'code': code, 'name': name, 'pay_rule': rule, 'ot_rate': ot, 'sort': len(cats)}, raw=True)
    for t in db.rows(c, 'team'):
        db.update(c, 'team', t['id'], {'category': cats['TC-PROD'], 'headcount': 8}, raw=True)
    # 排班计划：三班倒，按周倒班，本周一开始 5 周
    teams = db.rows(c, 'team', order=TABLES['team'].c.code)
    start = today - timedelta(days=today.weekday())
    pid = db.insert(c, 'shift_plan', {'name': '铸造机加三班倒', 'category': cats['TC-PROD'], 'start_date': start, 'end_date': start + timedelta(days=34),
                                      'rotation': 'three', 'rotate_by': 'week', 'rotate_n': 1, 'rest_days': '7', 'status': 'draft'}, raw=True)
    for i, t in enumerate(teams, 1):
        db.insert(c, 'shift_plan_team', {'plan': pid, 'seq': i, 'team': t['id'], 'first_shift': t['shift']}, raw=True)
    p = db.get(c, 'shift_plan', pid)
    roster.generate(c, p)
    db.update(c, 'shift_plan', pid, {'status': 'active'}, raw=True)
    db.insert(c, 'shift_plan', {'name': '质检白班', 'category': cats['TC-QC'], 'start_date': start, 'end_date': start + timedelta(days=27), 'rotation': 'fixed',
                                'rotate_by': 'week', 'rest_days': '6,7', 'status': 'draft'}, raw=True)
    # 个人排班：一人请假、一人加班
    e = db.get(c, 'employee', code='E007')
    if e:
        db.insert(c, 'shift_roster', {'day': today + timedelta(days=2), 'team': e['team'], 'employee': e['id'], 'kind': 'leave', 'hours': 0, 'remark': '事假'}, raw=True)
    # 技能证书 / 工作站授权
    sk = db.rows(c, 'skill')
    for i, s in enumerate(sk):
        db.update(c, 'skill', s['id'], {'cert_name': '岗位上岗证', 'cert_no': f'SG-{2026}{i + 1:03d}', 'cert_date': today - timedelta(days=300),
                                        'valid_until': today + timedelta(days=20 if i % 7 == 0 else 400), 'iatf': i % 3 == 0}, raw=True)
    for code, ws, lv, days in (('E006', 'WS-CNC1', '3', 300), ('E006', 'WS-CNC2', '3', 300), ('E007', 'WS-CNC1', '3', 18), ('E008', 'WS-CNC3', '4', 200),
                               ('E017', 'WS-CNC1', '2', -5), ('E020', 'WS-CNC2', '3', 180), ('E009', 'WS-DEB1', '2', 120)):
        emp, w = db.get(c, 'employee', code=code), db.get(c, 'workstation', code=ws)
        if emp and w:
            db.insert(c, 'station_auth', {'employee': emp['id'], 'workstation': w['id'], 'level': lv, 'cert_no': f"WA-{code}-{ws[-4:]}", 'auth_date': today - timedelta(days=200),
                                          'valid_until': today + timedelta(days=days), 'auth_by': '工艺工程师郑凯', 'status': roster.auth_status(today + timedelta(days=days))}, raw=True)
    # 计件单价
    for pcode, price in (('P60', 3.5), ('P70', 1.2), ('P30', 2.0), ('P50', 0.8), ('P80', 0.6)):
        pr = db.get(c, 'process', code=pcode)
        if pr:
            db.insert(c, 'piece_rate', {'process': pr['id'], 'price': price, 'currency': 'CNY', 'effective': today.replace(day=1), 'maintainer': '计划员李娜', 'status': 'on'}, raw=True)
    # 工单：新建一张演示工单并下达（生成工序、排产）；原有的演示工单保持草稿
    fg0 = db.get(c, 'material', code='SGH-450')
    wo = None
    if fg0:
        wid = db.insert(c, 'work_order', {'product': fg0['id'], 'qty': 300, 'due': now + timedelta(days=5), 'priority': 3, 'status': 'draft', 'remark': '生产执行演示'})
        wo = db.get(c, 'work_order', wid)
    if wo and wo['status'] == 'draft':
        try:
            release(c, wo, {}, sys)
        except Exception:      # noqa: BLE001  没有工艺路线等：跳过
            pass
        wo = db.get(c, 'work_order', wo['id'])
    ops = db.rows(c, 'wo_op', order=TABLES['wo_op'].c.seq, work_order=wo['id']) if wo else []
    # 派工：前两道下发 / 接收
    for i, o in enumerate(ops[:4]):
        rec = floor.recommend(c, o, 1)
        if rec:
            db.update(c, 'wo_op', o['id'], {'assignee': rec[0]['employee'], 'dispatch': 'accepted' if i == 0 else 'sent', 'sent_at': now,
                                            'accepted_at': now if i == 0 else None}, raw=True)
    if len(ops) > 4:
        db.update(c, 'wo_op', ops[4]['id'], {'dispatch': 'rejected', 'reject_reason': '模具未到位：备用模板还在保养'}, raw=True)
    # 生产计划
    fg = db.get(c, 'material', code='SGH-450') or db.rows(c, 'material', mtype='fg', limit=1)[0]
    fg2 = db.get(c, 'material', code='SGH-520') or fg
    so = db.rows(c, 'sales_order', limit=1)
    db.insert(c, 'production_plan', {'name': 'SGH-450 十二月备货', 'source': 'forecast', 'product': fg['id'], 'unit': fg['unit'], 'spec': fg['spec'], 'qty': 2400,
                                     'due': today + timedelta(days=30), 'lead_days': 5, 'status': 'confirmed'}, raw=True)
    db.insert(c, 'production_plan', {'name': 'SGH-520 客户订单', 'source': 'sales', 'so_code': so[0]['code'] if so else '', 'so_id': so[0]['id'] if so else None,
                                     'product': fg2['id'], 'unit': fg2['unit'], 'qty': 600, 'due': today + timedelta(days=14), 'lead_days': 3, 'status': 'draft'}, raw=True)
    # 工单变更
    if wo:
        db.insert(c, 'wo_change', {'title': '客户追加 100 件', 'doc_type': 'work_order', 'doc_code': wo['code'], 'source': 'customer', 'category': 'qty',
                                   'new_qty': (wo['qty'] or 0) + 100, 'reason': '客户周计划调整', 'applicant': '计划员李娜', 'applied_at': now, 'status': 'approving'}, raw=True)
    # 用料清单
    if wo:
        try:
            floor.expand_bom(c, wo['id'])
        except Exception:      # noqa: BLE001
            pass
    # 物料批次档案
    for lot, mcode, sup, exp, st in (('LOT-PIG-2611A', 'CM-PIG', '某生铁贸易有限公司', 365, 'ok'), ('LOT-NODU-2610', 'AUX-NODU', '某冶金材料有限公司', -3, 'ok'),
                                     ('LOT-INOC-2611', 'AUX-INOC', '某冶金材料有限公司', 120, 'hold'), ('LOT-SHOT-2611', 'AUX-SHOT', '某铸造材料有限公司', 400, 'ok')):
        m = db.get(c, 'material', code=mcode)
        if m:
            db.insert(c, 'mat_lot', {'lot': lot, 'material': m['id'], 'supplier': sup, 'mfg_date': today - timedelta(days=30), 'expiry': today + timedelta(days=exp),
                                     'qty': 100, 'status': st}, raw=True)
    # 生产批次：一个在制批次拆成两批
    if wo:
        lid = db.insert(c, 'prod_lot', {'code': f"PL-{wo['code'][-6:]}-01", 'work_order': wo['id'], 'product': wo['product'], 'qty': 200, 'mode': 'new', 'day': today,
                                        'status': 'wip'}, raw=True)
        floor._lot_split(c, db.get(c, 'prod_lot', lid), {'qtys': '120,80'}, sys)
    # 样品 / 客户遏制
    for code, st, days in (('first', 'stock', 90), ('retain', 'stock', 5), ('seal', 'inspect', 365)):
        db.insert(c, 'mes_sample', {'product': fg['id'], 'lot': 'H261120-03', 'stype': code, 'qty': 1 if code != 'retain' else 3, 'location': '质检室样品柜 A-2',
                                    'keeper': '质检员孙敏', 'retain_until': today + timedelta(days=days), 'status': st}, raw=True)
    db.insert(c, 'containment', {'customer': '某汽车转向系统公司', 'product': fg['id'], 'lots': 'H261115-01,H261115-02', 'level': 'cs1',
                                 'reason': '客户反馈油道毛刺', 'measures': '内窥检测 100% 复判；交叉孔加做一次毛刷去毛刺', 'start': today - timedelta(days=3),
                                 'end': today + timedelta(days=27), 'owner': '质检员孙敏', 'status': 'active'}, raw=True)
    # 开工预检 / 上料防错
    for st in ('WS-CNC1', 'WS-MOLD1'):
        w, eq, op = floor._station_ctx(c, st)
        emp = db.get(c, 'employee', op['assignee']) if op and op['assignee'] else db.get(c, 'employee', code='E006')
        floor.precheck(c, op, emp, eq, st, leader)
    if wo:
        errorproof.check_feed(c, 'WS-CNC1', 'SGH-450-B', wo=wo, emp=db.get(c, 'employee', code='E006'), user=leader)
        errorproof.check_feed(c, 'WS-CNC1', 'AUX-SHOT|LOT-SHOT-2611', wo=wo, emp=db.get(c, 'employee', code='E006'), user=leader)
        errorproof.check_feed(c, 'WS-CNC1', 'CM-PIG|LOT-PIG-2611A', wo=wo, emp=db.get(c, 'employee', code='E006'), user=leader)
    # 防错装置 / 旁路
    devs = {}
    for code, name, ws, typ, char, st in (('EP-CNC1-01', '夹具到位传感器', 'WS-CNC1', 'fixture', 'BORE_DIA', 'online'), ('EP-CNC2-01', '换刀计数防错', 'WS-CNC2', 'torque', 'THREAD', 'online'),
                                          ('EP-INS1-01', '内窥标准件比对', 'WS-INS1', 'vision', 'ENDO_PORE', 'online'), ('EP-DEB1-01', '毛刷磨损检测', 'WS-DEB1', 'sensor', 'ENDO_BURR', 'online')):
        w = db.get(c, 'workstation', code=ws)
        devs[code] = db.insert(c, 'ep_device', {'code': code, 'name': name, 'workstation': w['id'] if w else None, 'etype': typ, 'char': char, 'freq': 'shift',
                                                'status': st, 'trig_today': 3, 'last_verify': now - timedelta(hours=3), 'last_result': 'ok'}, raw=True)
    d = db.get(c, 'ep_device', devs['EP-DEB1-01'])
    errorproof._ep_fail(c, d, {'note': seed_text('毛刷磨损检测信号不稳定，标准样件未报警')}, leader)
    db.insert(c, 'ep_bypass', {'device': d['id'], 'station': 'WS-DEB1', 'reason': '传感器备件到货前临时旁路', 'alt_control': '按控制计划：每 20 件内窥抽检 1 件交叉孔毛刺，记入检验单',
                               'applicant': '班长张强', 'start': now, 'end': now + timedelta(hours=24), 'daily_verify': True, 'status': 'pending'}, raw=True)
    db.update(c, 'ep_device', d['id'], {'status': 'bypass_pending'}, raw=True)
    # 安灯：联系组、告警人员、路由策略、模板
    groups = {}
    for name, cat, codes in (('设备维修组', 'equipment', ('E012', 'E001')), ('质量响应组', 'quality', ('E011', 'E013')), ('车间管理组', 'manage', ('E001', 'E015', 'E016'))):
        gid = db.insert(c, 'contact_group', {'name': name, 'category': cat}, raw=True)
        for i, code in enumerate(codes, 1):
            emp = db.get(c, 'employee', code=code)
            if emp:
                db.insert(c, 'contact_member', {'group': gid, 'seq': i, 'employee': emp['id'], 'role': emp['post'], 'phone': f'1380000{i:04d}'}, raw=True)
        from .andon_route import refresh_group
        refresh_group(c, gid)
        groups[cat] = gid
    for code, ch in (('E001', 'inbox,sms'), ('E012', 'inbox,sms,voice'), ('E011', 'inbox,wechat'), ('E013', 'inbox'), ('E015', 'inbox,dingtalk')):
        emp = db.get(c, 'employee', code=code)
        if emp:
            db.insert(c, 'alert_person', {'employee': emp['id'], 'phone': '13800000000', 'role': emp['post'], 'workshop': _id(c, 'workshop', code='WS-M'),
                                          'channels': ch, 'enabled': True, 'delivery_rate': 100.0}, raw=True)
    rid = db.insert(c, 'andon_route', {'name': '设备 / 物料安灯升级', 'atypes': 'equipment,material', 'priority': 1, 'stop_on_ack': True, 'enabled': True}, raw=True)
    for i, (ch, g, roles, w, n) in enumerate((('inbox', groups['equipment'], 'leader', 5, 1), ('inbox,sms', groups['equipment'], 'maint', 10, 2),
                                              ('inbox,voice', groups['manage'], 'manager', 0, 1)), 1):
        db.insert(c, 'andon_route_step', {'route': rid, 'seq': i, 'channels': ch, 'group': g, 'roles': roles, 'wait_min': w, 'repeat': n}, raw=True)
    rid2 = db.insert(c, 'andon_route', {'name': '质量安灯', 'atypes': 'quality', 'priority': 2, 'stop_on_ack': True, 'enabled': True}, raw=True)
    db.insert(c, 'andon_route_step', {'route': rid2, 'seq': 1, 'channels': 'inbox,wechat', 'group': groups['quality'], 'roles': 'qc', 'wait_min': 10, 'repeat': 1}, raw=True)
    db.insert(c, 'andon_route_step', {'route': rid2, 'seq': 2, 'channels': 'inbox,sms', 'group': groups['manage'], 'wait_min': 0, 'repeat': 1}, raw=True)
    from .andon_route import refresh_route
    refresh_route(c, rid)
    refresh_route(c, rid2)
    db.insert(c, 'andon_tpl', {'code': 'TPL-DEF', 'name': '通用安灯通知', 'title_tpl': '【{atype}安灯】{station} {description}',
                               'body_tpl': '安灯 {code}：{raised_by} 发起，已 {minutes} 分钟。请尽快到 {station} 处理。', 'enabled': True}, raw=True)
    # 编号规则（示例：换班交接单用 HO + 年月 + 4 位流水）
    from ..cfgcenter import core as cfg_core
    for ent, name, segs, st in (('shift_handover', '换班交接单号', [{'type': 'const', 'value': 'HO'}, {'type': 'date', 'format': 'yyMM'}, {'type': 'seq', 'width': 4}], 'active'),
                                ('andon', '安灯单号（示例，未启用）', [{'type': 'const', 'value': 'AD-'}, {'type': 'date', 'format': 'yyyyMMdd'}, {'type': 'seq', 'width': 4}], 'disabled')):
        if not any(r['entity'] == ent for r in db.rows(c, 'code_rule')):
            txt, reset = cfg_core.describe(segs)
            db.insert(c, 'code_rule', {'entity': ent, 'name': name, 'segments': segs, 'pattern_text': txt, 'reset': reset,
                                       'sample': cfg_core.sample(c, ent, segs), 'status': st})
    cfg_core._rules['at'] = None
    # 换班交接：一张已完成、一张有遗留
    e1, e2 = db.get(c, 'employee', code='E006'), db.get(c, 'employee', code='E017')
    s1 = db.get(c, 'shift', code='A')
    db.insert(c, 'shift_handover', {'code': 'HO' + now.strftime('%y%m') + '0001', 'workstations': 'WS-CNC1,WS-CNC2', 'day': today - timedelta(days=1),
                                         'shift': s1['id'] if s1 else None, 'from_emp': e1['id'] if e1 else None, 'to_emp': e2['id'] if e2 else None,
                                         'qty_good': 845, 'qty_ng': 15, 'yield_pct': 98.3, 'oee': 92.1, 'attendance': '2 人', 'status': 'done',
                                         'handed_at': now - timedelta(hours=20), 'received_at': now - timedelta(hours=20), 'from_sign': '赵磊', 'to_sign': '黄伟',
                                         'summary': '合格 845，不良 15，良率 98.3%。无遗留事项'}, raw=True)
    h2 = db.insert(c, 'shift_handover', {'code': 'HO' + now.strftime('%y%m') + '0002', 'workstations': 'WS-CNC1,WS-CNC2', 'day': today, 'shift': s1['id'] if s1 else None,
                                         'from_emp': e2['id'] if e2 else None, 'to_emp': e1['id'] if e1 else None, 'qty_good': 812, 'qty_ng': 9, 'yield_pct': 98.9,
                                         'oee': 90.4, 'attendance': '2 人', 'status': 'pending', 'handed_at': now - timedelta(hours=1), 'received_at': now - timedelta(minutes=50),
                                         'from_sign': '黄伟', 'to_sign': '赵磊', 'open_items': 2}, raw=True)
    for kind, content in (('task', '派工任务剩余 120 件，预计下一班 10:30 完工'), ('equipment', 'CNC2 主轴温升偏高，已报设备员观察')):
        db.insert(c, 'handover_item', {'handover': h2, 'workstation': 'WS-CNC2', 'kind': kind, 'content': content, 'raised_by': e2['id'] if e2 else None,
                                       'raised_at': now - timedelta(hours=1), 'due': now + timedelta(hours=3), 'owner': e1['id'] if e1 else None, 'status': 'open'}, raw=True)
    # 料箱
    bc = {}
    for code, name, parent in (('BC-01', '周转箱', None), ('BC-0101', '塑料周转箱', 'BC-01'), ('BC-02', '工位器具', None)):
        bc[code] = db.insert(c, 'box_category', {'code': code, 'name': name, 'parent': bc.get(parent), 'level': 2 if parent else 1, 'status': 'on'}, raw=True)
    bt = db.insert(c, 'box_type', {'code': 'BT-600', 'name': '600×400 物流箱', 'category': bc['BC-0101'], 'size': '600×400×280', 'max_kg': 60, 'coded': True,
                                   'ledger': 'unit', 'materials': 'SGH-450,SGH-450-B', 'status': 'on'}, raw=True)
    db.insert(c, 'box_type', {'code': 'BT-RACK', 'name': '壳体专用料架', 'category': bc['BC-02'], 'size': '1200×1000×900', 'max_kg': 300, 'coded': True, 'ledger': 'unit',
                              'materials': 'SGH-450,SGH-520', 'status': 'on'}, raw=True)
    db.update(c, 'box_category', bc['BC-0101'], {'types_n': 1}, raw=True)
    db.update(c, 'box_category', bc['BC-02'], {'types_n': 1}, raw=True)
    for i in range(1, 6):
        db.insert(c, 'box', {'code': f'BX-{i:04d}', 'name': '600×400 物流箱', 'btype': bt, 'category': bc['BC-0101'], 'size': '600×400×280', 'max_kg': 60, 'qty': 1,
                             'status': 'in_use' if i <= 2 else 'idle', 'location': '机加线边 L-MACH' if i <= 2 else '空箱区',
                             'material': fg['id'] if i <= 2 else None, 'load_qty': 6 if i <= 2 else None}, raw=True)
    # 物料分类 / 工站类别 / 工装类型
    mc = {}
    for code, name, kind, parent in (('MC-FG', '成品', 'product', None), ('MC-SEMI', '半成品', 'semi', None), ('MC-RAW', '原材料', 'material', None),
                                     ('MC-RAW-METAL', '金属炉料', 'material', 'MC-RAW'), ('MC-AUX', '辅料', 'aux', None)):
        mc[code] = db.insert(c, 'material_category', {'code': code, 'name': name, 'kind': kind, 'parent': mc.get(parent), 'level': 2 if parent else 1, 'enabled': True,
                                                      'sort': len(mc)}, raw=True)
    for code, name, mode in (('WC-CNC', '机加工位', 'auto'), ('WC-CAST', '铸造工位', 'auto'), ('WC-INSP', '检测工位', 'scan'), ('WC-BUF', '缓存工位', 'manual')):
        db.insert(c, 'ws_category', {'code': code, 'name': name, 'report_mode': mode, 'need_check': code in ('WC-CNC', 'WC-CAST')}, raw=True)
    for code, name, kind, cyc in (('TT-PATTERN', '造型模板', 'shots', 5000), ('TT-FIXTURE', '液压夹具', 'days', 30), ('TT-GAUGE', '检具', 'days', 180)):
        db.insert(c, 'tooling_type', {'code': code, 'name': name, 'coded': True, 'maint_kind': kind, 'maint_cycle': cyc}, raw=True)
    # 作业指导：发布 / 推送 / 阅读
    for d in db.rows(c, 'kb_doc', kind='sop'):
        db.update(c, 'kb_doc', d['id'], {'esop_no': f"ESOP-{d['id']:04d}", 'esop_status': 'published', 'language': 'zh-CN', 'steps': 6, 'updated_by': '工艺工程师郑凯'}, raw=True)
    cnc_sop = db.get(c, 'kb_doc', title='CNC 换刀作业指导')
    if cnc_sop:
        from .esop import mark_read, push as esop_push
        esop_push(c, db.get(c, 'kb_doc', cnc_sop['id']), [], sys)
        for code, score in (('E006', 95), ('E007', 88), ('E008', None)):
            emp = db.get(c, 'employee', code=code)
            if emp and score:
                mark_read(c, cnc_sop['id'], emp['id'], score)
    # 工艺参数包
    p60 = db.get(c, 'process', code='P60')
    pk = db.insert(c, 'param_pack', {'product': fg['id'], 'process': p60['id'] if p60 else None, 'version': 1, 'status': 'draft', 'author': '工艺工程师郑凯', 'ppap': 'PPAP-450-03',
                                     'stations': 'WS-CNC1,WS-CNC2', 'esop': cnc_sop['id'] if cnc_sop else None}, raw=True)
    for i, (name, std, lo, hi, unit, tag) in enumerate((('主轴转速', 3200, 3000, 3400, 'rpm', 'spindle_speed'), ('进给速度', 800, 700, 900, 'mm/min', 'feed'),
                                                         ('切削液浓度', 6, 5, 8, '%', None), ('主轴负载', 55, None, 85, '%', 'spindle_load')), 1):
        db.insert(c, 'param_item', {'pack': pk, 'seq': i, 'name': name, 'pcode': tag or f'P{i}', 'std': std, 'lo': lo, 'hi': hi, 'unit': unit, 'tag': tag,
                                    'enabled': True, 'alarm': bool(tag)}, raw=True)
    from .esop import _count, _pp_activate
    _count(c, pk)
    _pp_activate(c, db.get(c, 'param_pack', pk), {}, sys)
    # 终端 / 版本 / 激活码 / 工牌 / 人脸 / PIN
    for v, st, notes, days in (('v2.2.5', 'archived', '首个现场版本', 120), ('v2.2.8', 'archived', '修复刷卡偶发重复上岗', 60), ('v2.3.1', 'current', '开工预校验、换班交接双签、离线缓存报工', 10)):
        db.insert(c, 'terminal_version', {'version': v, 'rel_date': today - timedelta(days=days), 'notes': notes, 'size_mb': 42.5, 'status': st,
                                          'coverage': 100.0 if st == 'current' else 0}, raw=True)
    for code, ws, st, ver in (('TRM-WS-CNC1-001', 'WS-CNC1', 'online', 'v2.3.1'), ('TRM-WS-MOLD1-002', 'WS-MOLD1', 'offline', 'v2.2.8')):
        w = db.get(c, 'workstation', code=ws)
        db.insert(c, 'terminal', {'code': code, 'model': '工业平板 15.6 寸', 'workstation': w['id'] if w else None, 'workshop': _id(c, 'workshop', code='WS-M'),
                                  'ui_tpl': 'standard', 'policy': 'default', 'status': st, 'version': ver, 'heartbeat': now - timedelta(minutes=1 if st == 'online' else 90),
                                  'health': {'cpu': 23, 'mem': 41, 'beats': [], 'online_min': 3000}}, raw=True)
    db.insert(c, 'terminal_code', {'code': 'A1B2-C3D4-E5F6', 'workstation': _id(c, 'workstation', code='WS-CNC2'), 'ui_tpl': 'standard', 'policy': 'default',
                                   'valid_until': today + timedelta(days=7), 'status': 'new', 'created_by': '设备员周涛'}, raw=True)
    for i, code in enumerate(('E006', 'E007', 'E008', 'E017', 'E001'), 1):
        emp = db.get(c, 'employee', code=code)
        if not emp:
            continue
        db.insert(c, 'badge_card', {'uid': f'04A1B2C{i:03d}', 'employee': emp['id'], 'issued': today - timedelta(days=100), 'expiry': today + timedelta(days=600),
                                    'status': 'active'}, raw=True)
        db.insert(c, 'face_profile', {'employee': emp['id'], 'state': 'ok' if i != 4 else 'redo', 'photos': 3, 'collector': '设备员周涛', 'collected_at': now - timedelta(days=30),
                                      'matches': 40 + i, 'fails': i % 2, 'success_rate': 97.5}, raw=True)
        db.insert(c, 'emp_cred', {'employee': emp['id'], 'pin_hash': auth.hash_pw('258036'), 'pin_set_at': now - timedelta(days=10), 'fails': 0}, raw=True)
    # 环境监测
    for code, area, t, h, dust, noise, eq in (('ENV-F01', '铸造车间 熔炼区', 34.5, 48, 6.2, 86, 'FUR1'), ('ENV-F02', '铸造车间 清理区', 31.0, 52, 9.6, 92, 'SHOT1'),
                                              ('ENV-M01', '机加车间', 24.5, 55, 0.8, 72, 'CNC1')):
        pid_ = db.insert(c, 'env_point', {'code': code, 'area': area, 'workshop': _id(c, 'workshop', code='WS-F' if code.startswith('ENV-F') else 'WS-M'),
                                          'equipment': _id(c, 'equipment', code=eq), 'temp_lo': 5, 'temp_hi': 38, 'hum_lo': 30, 'hum_hi': 75, 'dust_hi': 8, 'noise_hi': 90,
                                          'warn_pct': 90, 'auto_andon': False}, raw=True)
        from .envmon import _limits_txt, update_point
        pt = db.get(c, 'env_point', pid_)
        db.update(c, 'env_point', pid_, {'limits_txt': _limits_txt(pt)}, raw=True)
        update_point(c, pt, {'temp': t, 'humidity': h, 'dust': dust, 'noise': noise})
    # 现场消息 / 协同日志
    db.insert(c, 'floor_msg', {'station': 'WS-CNC2', 'from_user': 'CNC 操作工赵磊', 'to_role': 'leader', 'kind': 'text', 'title': 'CNC2 切削液快用完',
                               'content': 'CNC2 切削液液位低，请安排加注', 'level': 'p2', 'status': 'new', 'read': False, 'time': now - timedelta(minutes=12)}, raw=True)
    if wo:
        db.insert(c, 'collab_log', {'work_order': wo['id'], 'workshop': '机加车间', 'kind': 'note', 'content': '铸造毛坯已到机加线边，机加开始', 'by': '计划员李娜',
                                    'time': now - timedelta(hours=2)}, raw=True)
    # 入库申请
    if wo:
        db.insert(c, 'wms_request', {'kind': 'return', 'work_order': wo['id'], 'material': _id(c, 'material', code='AUX-SHOT'), 'qty': 1.5,
                                     'warehouse': _id(c, 'warehouse', code='W-AUX'), 'wms_status': 'draft', 'by': '仓管员吴芳'}, raw=True)
