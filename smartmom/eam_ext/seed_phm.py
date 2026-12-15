"""设备健康（PHM）演示数据：算法类型、特征、故障模式、预测模型（主轴轴承线性退化 / 空压机威布尔）与实例、健康评分规则、关键度、停机损失费率、
诊断案例（进行中 + 已关闭）、维护建议（已下发并完成）、历史预测（模型评估用）、组态大屏、指令权限。名字都是虚构的。"""
from datetime import timedelta

from .. import db
from ..db import clock
from ..schema import TABLES
from .seed_eam import SYS, _act, _id, _ins


def run(c):
    from . import alarm, phm, phm_case, scada  # noqa: F401  （登记动作、钩子）
    from . import flows_eam
    flows_eam.register()
    phm_case.install_hooks()
    phm.ensure_algos(c)
    now = clock.now()
    eqs = {e['code']: e for e in db.rows(c, 'equipment')}
    cnc_t = db.get(c, 'device_template', code='cnc')
    air_t = db.get(c, 'device_template', code='compressor')
    cat_mach = _id(c, 'equip_category', code='EC-MACH')

    # 特征库
    ft = {}
    for code, name, cat, calc, role, win, unit, part in (
            ('FT-TEMP-MEAN', '主轴温度日均值', 'time', 'mean', 'temp', 24, '℃', '主轴'), ('FT-VIB-RMS', '主轴振动均方根', 'time', 'rms', 'vib', 24, 'mm/s', '主轴'),
            ('FT-VIB-P2P', '主轴振动峰峰值', 'time', 'p2p', 'vib', 24, 'mm/s', '主轴'), ('FT-CUR-MEAN', '主轴电流均值', 'time', 'mean', 'current', 24, 'A', '主轴'),
            ('FT-PRS-MIN', '排气压力最小值', 'time', 'min', 'pressure', 24, 'MPa', '主机'), ('FT-TEMP-SLOPE', '温度上升斜率', 'trend', 'slope', 'temp', 168, '℃/天', '主轴')):
        ft[code] = _ins(c, 'phm_feature', {'code': code, 'name': name, 'category': cat, 'calc': calc, 'input_role': role, 'window_h': win, 'unit': unit, 'part_type': part,
                                           'version': 'V1', 'status': 'active'})
    # 故障模式
    fm = {}
    for code, name, fcode, part, sym, feats, mech, hand, risk, mttr, dt in (
            ('FM-001', '主轴轴承磨损', 'P-VIB', '主轴', '主轴振动逐步升高、温升偏高、高速段异响', 'FT-VIB-RMS, FT-TEMP-MEAN', '润滑不良 / 预紧力变化导致滚道磨损，振动能量上升',
             '在维护窗口更换主轴轴承（SP-BRG-7014 × 2），重新调整预紧并做动平衡', 'high', 8, 16),
            ('FM-002', '主轴冷却不良', 'P-TMP', '主轴', '主轴温度持续偏高、振动正常', 'FT-TEMP-MEAN, FT-TEMP-SLOPE', '冷却液流量不足或散热器堵塞', '清洗冷却系统滤网，检查冷却泵流量', 'mid', 3, 4),
            ('FM-003', '空压机油气分离器堵塞', 'P-PRS', '主机', '排气压力下降、排气温度升高', 'FT-PRS-MIN', '分离器滤芯压差变大', '更换油气分离器滤芯', 'mid', 2, 6)):
        fm[code] = _ins(c, 'fault_mode', {'code': code, 'name': name, 'fault_code': _id(c, 'fault_code', code=fcode), 'category': cat_mach if part == '主轴' else _id(c, 'equip_category', code='EC-POWER'),
                                          'part_type': part, 'symptoms': sym, 'features': feats, 'mechanism': mech, 'handling': hand, 'risk': risk, 'mttr_h': mttr, 'downtime_h': dt})
    # 预测模型：主轴轴承剩余寿命（线性退化）、主轴健康指数、空压机（威布尔）
    pm1 = _ins(c, 'phm_model', {'code': 'PM-001', 'name': '主轴轴承剩余寿命', 'version': 'V1', 'algo': _id(c, 'phm_algo', code='ALG-LIN'), 'output': 'rul', 'category': cat_mach,
                                'template': (cnc_t or {}).get('id'), 'part_type': '主轴轴承', 'fault_mode': fm['FM-001'], 'suggested_fields': 'Spindle/Vib, Spindle/Temp',
                                'horizon_days': 60, 'lookback_days': 30, 'min_points': 48, 'preset_rul_h': 15000})
    _ins(c, 'phm_model_feature', {'model': pm1, 'feature': ft['FT-VIB-RMS'], 'weight': 0.6, 'fail_value': 4.0, 'warn_value': 3.0})
    _ins(c, 'phm_model_feature', {'model': pm1, 'feature': ft['FT-TEMP-MEAN'], 'weight': 0.4, 'fail_value': 65, 'warn_value': 58})
    _act(c, 'phm_model', pm1, 'publish')
    pm2 = _ins(c, 'phm_model', {'code': 'PM-002', 'name': '主轴健康指数', 'version': 'V1', 'algo': _id(c, 'phm_algo', code='ALG-HI'), 'output': 'health', 'category': cat_mach,
                                'template': (cnc_t or {}).get('id'), 'part_type': '主轴', 'horizon_days': 30, 'lookback_days': 30})
    _ins(c, 'phm_model_feature', {'model': pm2, 'feature': ft['FT-CUR-MEAN'], 'weight': 1, 'fail_value': 30})
    _ins(c, 'phm_model_feature', {'model': pm2, 'feature': ft['FT-VIB-P2P'], 'weight': 1, 'fail_value': 6})
    pm3 = _ins(c, 'phm_model', {'code': 'PM-003', 'name': '空压机故障概率（威布尔）', 'version': 'V1', 'algo': _id(c, 'phm_algo', code='ALG-WBL'), 'output': 'probability',
                                'template': (air_t or {}).get('id'), 'part_type': '主机', 'fault_mode': fm['FM-003'], 'horizon_days': 90, 'preset_rul_h': 8000})
    _act(c, 'phm_model', pm3, 'publish')
    _act(c, 'phm_model', pm1, 'batch_instances')
    _act(c, 'phm_model', pm3, 'batch_instances')
    inst = {}
    for i in db.rows(c, 'phm_instance'):
        e = db.get(c, 'equipment', i['equipment'])
        inst[(i['model'], e['code'])] = i['id']
    # 历史：CNC1 三个月前有过一次预测 → 之后确实报修（命中）；CNC4 一次预测后没有故障（误报）；CNC3 一次人工标了误报，一个月前的故障没被预测到（漏报）
    for code, ago, fail_after, status in (('CNC1', 95, 20, 'closed'), ('CNC4', 120, None, 'closed'), ('CNC3', 150, None, 'false')):
        e = eqs.get(code)
        if not e or (pm1, code) not in inst:
            continue
        t0 = now - timedelta(days=ago)
        pid = db.insert(c, 'phm_prediction', {'equipment': e['id'], 'template': (cnc_t or {}).get('id'), 'part': '主轴', 'instance': inst[(pm1, code)], 'model': pm1,
                                              'rul_days': 25, 'fail_at': t0 + timedelta(days=25), 'risk': 'mid', 'status': status, 'horizon_days': 60, 'confidence': 0.72,
                                              'completeness': 0.97, 'health': 68, 'created_at': t0, 'outcome': 'pending'}, raw=True)
        if fail_after:
            db.insert(c, 'repair_order', {'equipment': e['id'], 'fault': '主轴轴承异响，拆检滚道剥落', 'reported_by': '周涛', 'reported_at': t0 + timedelta(days=fail_after),
                                          'level': 'urgent', 'status': 'verified', 'src_biz': 'manual', 'start': t0 + timedelta(days=fail_after, hours=1),
                                          'end': t0 + timedelta(days=fail_after, hours=9), 'downtime_min': 480, 'work_hours': 8, 'total_cost': 12600,
                                          'cause': '轴承润滑不良', 'solution': '更换主轴轴承'}, raw=True)
    if eqs.get('CNC3'):
        db.insert(c, 'repair_order', {'equipment': eqs['CNC3']['id'], 'fault': '主轴温升报警停机', 'reported_by': '钱明', 'reported_at': now - timedelta(days=30), 'level': 'urgent',
                                      'status': 'verified', 'src_biz': 'manual', 'downtime_min': 300, 'work_hours': 5, 'total_cost': 3800, 'cause': '冷却液不足',
                                      'solution': '补液并清洗滤网'}, raw=True)
    # 现在的数据跑一遍：CNC2（演示劣化设备）会出预测结果
    for (m, code), iid in inst.items():
        if code in ('CNC1', 'CNC2', 'CNC3', 'AIR1'):
            phm.run_instance(c, db.get(c, 'phm_instance', iid))
    # 健康趋势：用模型算出的每天健康指数补 30 天的健康快照（健康评估页的趋势线），之后由每小时的健康快照作业接着写
    for e in [eqs[x] for x in ('CNC1', 'CNC2', 'CNC3') if eqs.get(x)]:
        iid = inst.get((pm1, e['code']))
        if not iid:
            continue
        seq, _c, _u = phm.health_index(c, db.get(c, 'phm_model', pm1), e['id'])
        for t_, hi, _d in seq[:-1]:
            sc = round(max(0.0, 100 * (1 - min(1.0, hi))), 1)
            db.insert(c, 'health_snapshot', {'equipment': e['id'], 't': t_, 'score': sc, 'grade': phm.grade_of(sc), 'risk': phm.risk_of(None, 60, sc, 'A'),
                                             'criticality': 'A', 'contributors': [{'kind': 'model', 'text': 'PM-001', 'deduct': round(100 - sc, 1)}]}, raw=True)
    # 健康评分规则 + 关键度 + 停机损失费率
    hr = _ins(c, 'eval_rule', {'code': 'ER-H01', 'name': '主轴温度偏高扣分', 'obj': 'health', 'template': (cnc_t or {}).get('id'), 'deduct': 15, 'weight': 1, 'status': 'draft'})
    _ins(c, 'eval_cond', {'rule': hr, 'seq': 1, 'point': 'Spindle/Temp', 'agg': 'last', 'op': 'gt', 'v1': 55})
    _act(c, 'eval_rule', hr, 'activate')
    for code, ecode, pr in (('AIR1', 'AIR1', 4), ('CNC2', 'CNC2', 5)):
        if eqs.get(ecode):
            db.update(c, 'equipment', eqs[ecode]['id'], {'crit_prod': pr, 'crit_redund': 5})
    cr = _ins(c, 'criticality_rule', {'code': 'CR01', 'name': '设备关键度评估（标准口径）', 'status': 'active'})
    _act(c, 'criticality_rule', cr, 'evaluate')
    ws = {w['wtype']: w['id'] for w in db.rows(c, 'workshop')}
    for code, name, lvl, w, rate in (('DT-PLANT', '全厂停机损失', 'plant', None, 3000), ('DT-MACH', '机加车间停机损失', 'workshop', ws.get('machining'), 4500)):
        db.insert(c, 'cost_rate', {'code': code, 'name': name, 'kind': 'downtime', 'basis': 'downtime_hour', 'rate': rate, 'level': lvl, 'workshop': w, 'currency': 'CNY',
                                   'valid_from': (now - timedelta(days=365)).date(), 'remark': '每小时停机损失（价值追踪用）'})
    # 诊断案例：CNC2 进行中（振动告警并入）；CNC1 已关闭（避免了非计划停机）
    if eqs.get('CNC2'):
        rule = db.get(c, 'eval_rule', code='ER-002')
        for h in (30, 20, 6):
            aid = db.insert(c, 'alarm', {'equipment': eqs['CNC2']['id'], 'msg': '[ER-002] 主轴振动持续偏高（预警）：Spindle/Vib = 2.9', 'start': now - timedelta(hours=h),
                                         'end': now - timedelta(hours=h - 1), 'dur_s': 3600}, raw=True)
            phm_case.on_alarm(c, db.get(c, 'alarm', aid), rule)
        k = db.get(c, 'phm_case', equipment=eqs['CNC2']['id'])
        db.update(c, 'phm_case', k['id'], {'title': 'CNC2 主轴振动持续升高', 'owner': '周涛'})
        _act(c, 'phm_case', k['id'], 'summarize', {'rule_only': True})
    if eqs.get('CNC1'):
        cid = db.insert(c, 'phm_case', {'title': 'CNC1 主轴温升异常', 'equipment': eqs['CNC1']['id'], 'status': 'investigating', 'opened_at': now - timedelta(days=40), 'owner': '周涛',
                                        'fault_mode': fm['FM-002'], 'hypothesis': '主轴冷却不良', 'confidence': 0.8, 'created_at': now - timedelta(days=40), 'alarms': 0}, raw=True)
        db.insert(c, 'phm_case_evidence', {'case': cid, 'kind': 'trend', 'content': '主轴温度 7 天均值比基准高 18%', 'value': 0.18, 't': now - timedelta(days=40)}, raw=True)
        s = _act(c, 'phm_case', cid, 'suggest', {'stype': 'repair', 'action': '清洗主轴冷却系统滤网，检查冷却泵流量'})
        res = _act(c, 'maint_suggestion', s['id'], 'approve')
        ro = db.get(c, 'repair_order', res['id'])
        user = {'username': 'maint', 'name': '设备员周涛', 'role_list': ['maint'], 'employee': _id(c, 'employee', code='E012')}
        _act(c, 'repair_order', ro['id'], 'start', {}, user)
        _act(c, 'repair_order', ro['id'], 'finish', {'cause': '冷却滤网堵塞', 'solution': '清洗滤网、冷却泵流量恢复'}, user)
        _act(c, 'repair_order', ro['id'], 'verify', {}, user)
        _act(c, 'phm_case', cid, 'close', {'conclusion': 'avoided', 'reason': _id(c, 'disposal_reason', code='CL-FIXED'), 'feedback': '提前清洗，避免主轴过热停机'})
        db.update(c, 'phm_case', cid, {'closed_at': now - timedelta(days=38)})
        db.update(c, 'repair_order', ro['id'], {'reported_at': now - timedelta(days=39, hours=4), 'start': now - timedelta(days=39, hours=3), 'end': now - timedelta(days=39),
                                                'created_at': now - timedelta(days=39, hours=4), 'downtime_min': 90, 'work_hours': 3, 'total_cost': 650}, raw=True)
        for sid in [x['id'] for x in db.rows(c, 'maint_suggestion', case=cid)]:
            db.update(c, 'maint_suggestion', sid, {'created_at': now - timedelta(days=39, hours=5)}, raw=True)
    # 预测 → 维护建议（待审）
    pt = TABLES['phm_prediction']
    for p in db.rows(c, 'phm_prediction', pt.c.status == 'pending', pt.c.model == pm1, limit=1):
        _act(c, 'phm_prediction', p['id'], 'to_suggestion', {'stype': 'replace'})
    # 组态：大屏 + 独立组态
    from .scada import build_screen
    if eqs.get('CNC1'):
        build_screen(c, {'name': '机加车间主轴监测大屏', 'equipment': [eqs[x]['id'] for x in ('CNC1', 'CNC2', 'CNC3') if eqs.get(x)],
                         'points': ['Spindle/Temp', 'Spindle/Vib', 'Spindle/Current'], 'hours': 2, 'share': True})
    if eqs.get('AIR1'):
        e = eqs['AIR1']['id']
        ws_ = [{'id': 't', 'type': 'text', 'x': 30, 'y': 20, 'w': 500, 'h': 50, 'props': {'text': '空压站组态', 'fontSize': 28, 'color': '#e6f1ff'}},
               {'id': 'box', 'type': 'rect', 'x': 30, 'y': 90, 'w': 420, 'h': 300, 'props': {'color': '#13263d', 'border': '#2e5b8a'}},
               {'id': 'eq', 'type': 'equip', 'x': 50, 'y': 110, 'w': 200, 'h': 100, 'props': {'equipment': e, 'path': 'discharge_pressure'}},
               {'id': 'lamp', 'type': 'lamp', 'x': 280, 'y': 120, 'w': 150, 'h': 80, 'props': {'equipment': e, 'path': 'run_state', 'label': '运行', 'onColor': '#2ecc40'}},
               {'id': 'p', 'type': 'gauge', 'x': 50, 'y': 230, 'w': 180, 'h': 150, 'props': {'equipment': e, 'path': 'discharge_pressure', 'label': '排气压力', 'unit': 'MPa', 'lo': 0, 'hi': 1}},
               {'id': 'tp', 'type': 'value', 'x': 250, 'y': 230, 'w': 180, 'h': 100, 'props': {'equipment': e, 'path': 'discharge_temp', 'label': '排气温度', 'unit': '℃', 'decimals': 1}},
               {'id': 'ch', 'type': 'chart', 'x': 480, 'y': 90, 'w': 620, 'h': 300, 'props': {'equipment': e, 'path': 'discharge_pressure', 'hours': 24, 'color': '#39cccc'}}]
        _ins(c, 'scada_view', {'name': '空压站组态', 'kind': 'scene', 'width': 1140, 'height': 420, 'bg': '#0f1b2d', 'refresh_s': 5, 'canvas': {'widgets': ws_}, 'status': 'published',
                               'description': '空压机运行状态、排气压力 / 温度'})
    # 指令权限：操作工可以给 FB-CNC-01 下发 3 次“复位报警”
    d = db.get(c, 'iot_device', serial='FB-CNC-01')
    if d:
        db.insert(c, 'iot_command_perm', {'identifier': 'reset_alarm', 'device': d['id'], 'user': 'operator', 'times_left': 3, 'valid_from': now - timedelta(days=1),
                                          'valid_to': now + timedelta(days=30), 'remark': '班长授权'})
    _ = SYS
