"""物联网平台演示数据（只在演示库、只补一次：系统参数 iot_demo = 1）。

  产品  P-CNC 数控机床监测终端（采集点表接入：属性映射到加工中心已有的采集点，由现有的采集 / 模拟数据喂值）
        P-ENV 车间环境监测仪、P-AIRC 空压机控制器（内置模拟器：一直在线，能写属性 / 调服务 / OTA）
        P-GW  MQTT 边缘网关（本平台 MQTT：有接入凭证，没有真设备时离线）
  分组  全厂 → 机加车间 / 动力站 / 环境监测
  固件  空压机控制器 1.2.0（已升级完的任务记录）、1.3.0；环境监测仪 2.1.0（待升级）
  联动  PM2.5 超标开排风扇 / 恢复关风扇、空压机过热事件 → 安灯 + 维修工单、网关离线 → 通知、每天 08:00 空压机加载
  组态  物联网演示大屏（背景图 + 热点 + 绑定设备属性的数值 / 仪表 / 指示灯 / 曲线）
  视频  两个演示通道（公网测试流，需要外网）
演示库不允许向真实协议写（iot_live_write = 0），免得往虚拟工厂写值。
"""
import hashlib
import urllib.parse

from .. import db
from ..db import clock
from . import devices as D, model as M, ota as O

ENV_TSL = {
    'properties': [
        {'id': 'temp', 'name': '温度', 'type': 'float', 'unit': '℃', 'min': 10, 'max': 45, 'role': 'temp'},
        {'id': 'humidity', 'name': '湿度', 'type': 'float', 'unit': '%RH', 'min': 20, 'max': 90},
        {'id': 'pm25', 'name': 'PM2.5', 'type': 'float', 'unit': 'µg/m³', 'min': 0, 'max': 150},
        {'id': 'noise', 'name': '噪声', 'type': 'float', 'unit': 'dB', 'min': 40, 'max': 100},
        {'id': 'fan', 'name': '排风扇', 'type': 'bool', 'access': 'rw', 'enum': {'true': '开', 'false': '关'}},
        {'id': 'fan_level', 'name': '风机档位', 'type': 'enum', 'access': 'rw', 'enum': {'0': '停', '1': '低速', '2': '中速', '3': '高速'}},
    ],
    'services': [
        {'id': 'calibrate', 'name': '零点校准', 'input': [{'id': 'sensor', 'name': '传感器', 'type': 'enum', 'enum': {'pm25': 'PM2.5', 'noise': '噪声'}, 'required': True}],
         'output': [{'id': 'result', 'name': '结果', 'type': 'text'}]},
        {'id': 'reboot', 'name': '重启', 'danger': True},
    ],
    'events': [
        {'id': 'env_alarm', 'name': '环境超标', 'level': 'warn', 'output': [{'id': 'pm25', 'name': 'PM2.5', 'type': 'float'}]},
        {'id': 'sensor_fault', 'name': '传感器故障', 'level': 'fault'},
    ],
}
AIRC_TSL = {
    'properties': [
        {'id': 'pressure', 'name': '排气压力', 'type': 'float', 'unit': 'MPa', 'min': 0.5, 'max': 0.9, 'role': 'pressure', 'tag': 'Ctrl/Pressure'},
        {'id': 'discharge_temp', 'name': '排气温度', 'type': 'float', 'unit': '℃', 'min': 60, 'max': 110, 'role': 'temp', 'tag': 'Ctrl/DischargeTemp'},
        {'id': 'motor_current', 'name': '电机电流', 'type': 'float', 'unit': 'A', 'min': 30, 'max': 90, 'role': 'current', 'tag': 'Ctrl/MotorCurrent'},
        {'id': 'run_mode', 'name': '运行模式', 'type': 'enum', 'access': 'rw', 'role': 'state', 'enum': {'0': '停机', '1': '卸载', '2': '加载'}, 'tag': 'Ctrl/RunMode'},
        {'id': 'pressure_set', 'name': '压力设定', 'type': 'float', 'unit': 'MPa', 'min': 0.55, 'max': 0.85, 'step': 0.01, 'access': 'rw', 'tag': 'Ctrl/PressureSet'},
        {'id': 'run_hours', 'name': '累计运行', 'type': 'float', 'unit': 'h', 'min': 0, 'max': 50000, 'role': 'count', 'history': False},
    ],
    'services': [
        {'id': 'load_unload', 'name': '加载 / 卸载', 'input': [{'id': 'mode', 'name': '模式', 'type': 'enum', 'enum': {'1': '卸载', '2': '加载'}, 'required': True}]},
        {'id': 'reset_alarm', 'name': '复位报警'},
    ],
    'events': [
        {'id': 'overheat', 'name': '排气温度过高', 'level': 'fault', 'output': [{'id': 'discharge_temp', 'name': '排气温度', 'type': 'float', 'unit': '℃'}]},
        {'id': 'maint_due', 'name': '保养到期', 'level': 'info'},
    ],
}
GW_TSL = {
    'properties': [
        {'id': 'cpu', 'name': 'CPU 占用', 'type': 'float', 'unit': '%', 'min': 0, 'max': 100},
        {'id': 'mem', 'name': '内存占用', 'type': 'float', 'unit': '%', 'min': 0, 'max': 100},
        {'id': 'uptime', 'name': '运行时长', 'type': 'int', 'unit': 's', 'min': 0},
        {'id': 'children', 'name': '子设备在线数', 'type': 'int', 'min': 0, 'max': 64},
    ],
    'services': [{'id': 'reboot', 'name': '重启网关', 'danger': True}, {'id': 'sync_time', 'name': '校时'}],
    'events': [{'id': 'child_lost', 'name': '子设备掉线', 'level': 'warn', 'output': [{'id': 'child', 'name': '子设备', 'type': 'text'}]}],
}
CNC_TSL = {
    'properties': [
        {'id': 'spindle_temp', 'name': '主轴温度', 'type': 'float', 'unit': '℃', 'min': 0, 'max': 120, 'role': 'temp', 'tag': 'Spindle/Temp'},
        {'id': 'spindle_vib', 'name': '主轴振动', 'type': 'float', 'unit': 'mm/s', 'min': 0, 'max': 20, 'role': 'vib', 'tag': 'Spindle/Vib'},
        {'id': 'spindle_current', 'name': '主轴电流', 'type': 'float', 'unit': 'A', 'min': 0, 'max': 60, 'role': 'current', 'tag': 'Spindle/Current'},
        {'id': 'run_state', 'name': '运行状态', 'type': 'enum', 'enum': {'0': '停机', '1': '运行'}, 'role': 'state', 'tag': 'Common/RunState'},
    ],
    'services': [], 'events': [],
}
# 演示大屏的背景：简化的车间平面（不含文字，标签用文本控件）
BG_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="900" viewBox="0 0 1600 900">'
          '<rect width="1600" height="900" fill="#0b1726"/>'
          '<g fill="none" stroke="#2e5b8a" stroke-width="3">'
          '<rect x="40" y="110" width="700" height="360" rx="10"/><rect x="780" y="110" width="780" height="360" rx="10"/>'
          '<rect x="40" y="500" width="1520" height="360" rx="10"/></g>'
          '<g fill="#13263d" stroke="#3d6f9f" stroke-width="2">'
          '<rect x="90" y="190" width="170" height="110" rx="6"/><rect x="300" y="190" width="170" height="110" rx="6"/><rect x="510" y="190" width="170" height="110" rx="6"/>'
          '<circle cx="960" cy="290" r="80"/><rect x="1180" y="220" width="300" height="150" rx="8"/>'
          '<rect x="100" y="580" width="420" height="220" rx="8"/><rect x="600" y="580" width="420" height="220" rx="8"/></g>'
          '<g stroke="#1f3a57" stroke-width="2" stroke-dasharray="8 6"><line x1="740" y1="290" x2="880" y2="290"/><line x1="1040" y1="290" x2="1180" y2="290"/></g>'
          '</svg>')


def _ins(c, entity, row):
    return db.insert(c, entity, row)


def run(c):
    if db.setting(c, 'demo_seed') != '1' or db.setting(c, 'iot_demo') == '1':
        return
    now = clock.now()
    eqs = {e['code']: e for e in db.rows(c, 'equipment')}
    db.set_setting(c, 'iot_live_write', '0', '演示库：指令只下发到模拟器 / 本平台 MQTT 设备，不往真实协议（虚拟工厂）写')
    db.set_setting(c, 'iot_topic_prefix', 'mom/', '物联网平台接入设置')
    # 分组
    g_all = _ins(c, 'thing_group', {'code': 'G-PLANT', 'name': '全厂', 'remark': '演示：全部物联网设备'})
    g_mach = _ins(c, 'thing_group', {'code': 'G-MACH', 'name': '机加车间', 'parent': g_all})
    g_power = _ins(c, 'thing_group', {'code': 'G-POWER', 'name': '动力站', 'parent': g_all})
    g_env = _ins(c, 'thing_group', {'code': 'G-ENV', 'name': '环境监测', 'parent': g_all})
    # 产品
    cnc_t = db.get(c, 'device_template', code='cnc')
    air_t = db.get(c, 'device_template', code='compressor')
    prods = {}
    for code, name, proto, node, tsl, tpl, vendor, model, off, desc in (
            ('P-CNC', '数控机床监测终端', 'tags', 'direct', CNC_TSL, cnc_t, '华辰数控装备', 'HC-IoT-200', 900, '属性映射到加工中心已有的采集点（主轴温度 / 振动 / 电流、运行状态），只读'),
            ('P-ENV', '车间环境监测仪', 'sim', 'direct', ENV_TSL, None, '演示', 'ENV-6', 60, '温湿度、PM2.5、噪声；排风扇可远程开关（内置模拟器）'),
            ('P-AIRC', '空压机控制器', 'sim', 'direct', AIRC_TSL, air_t, '鑫源空压设备', 'XY-CTRL-3', 60, '排气压力 / 温度、电机电流；压力设定、加载卸载（内置模拟器）'),
            ('P-GW', 'MQTT 边缘网关', 'mqtt', 'gateway', GW_TSL, None, '演示', 'EG-100', 120, '按本平台 MQTT 主题接入，用设备凭证认证')):
        pid = _ins(c, 'thing_product', {'code': code, 'name': name, 'protocol': proto, 'node_type': node, 'template': (tpl or {}).get('id'), 'vendor': vendor,
                                        'model': model, 'offline_s': off, 'description': desc, 'status': 'dev'})
        M.save_tsl(c, db.get(c, 'thing_product', pid), tsl, force=True)
        db.update(c, 'thing_product', pid, {'status': 'published'}, raw=True)
        prods[code] = db.get(c, 'thing_product', pid)
    # 设备
    devs = {}

    def dev(code, name, prod, grp, eq=None, loc=None, fw=None):
        did = _ins(c, 'thing_device', {'code': code, 'name': name, 'product': prods[prod]['id'], 'grp': grp, 'equipment': (eqs.get(eq) or {}).get('id') if eq else None,
                                       'location': loc, 'fw_version': fw, 'enabled': True})
        d = db.get(c, 'thing_device', did)
        D.sync_points(c, d, prods[prod])
        devs[code] = d
        return d
    for i, (ec, nm) in enumerate((('CNC1', 'CNC1 监测终端'), ('CNC2', 'CNC2 监测终端'), ('CNC3', 'CNC3 监测终端')), 1):
        if ec in eqs:
            dev(f'CNC-T0{i}', nm, 'P-CNC', g_mach, ec, '机加车间', '3.4.1')
    dev('ENV-01', '机加车间环境监测仪', 'P-ENV', g_env, None, '机加车间 东侧', '2.0.1')
    dev('ENV-02', '铸造车间环境监测仪', 'P-ENV', g_env, None, '铸造车间 浇注区', '2.0.1')
    dev('AIRC-01', '1# 空压机控制器', 'P-AIRC', g_power, 'AIR1', '动力区 1 号房', '1.2.0')
    gw = dev('GW-01', '机加车间边缘网关', 'P-GW', g_mach, None, '机加车间 配电柜', '1.0.4')
    D.cred_make(c, gw, 'demo')
    for p in prods.values():
        D.recount(c, product_id=p['id'])
    for g in (g_all, g_mach, g_power, g_env):
        D.recount(c, group_id=g)
    # 固件与升级记录
    fws = {}
    for prod, ver, notes, st in (('P-AIRC', '1.2.0', '加载 / 卸载逻辑优化；排气温度滤波', 'released'), ('P-AIRC', '1.3.0', '新增保养到期事件；压力设定步长 0.01 MPa', 'released'),
                                 ('P-ENV', '2.1.0', 'PM2.5 传感器温漂补偿；低功耗模式', 'released')):
        fid = _ins(c, 'thing_firmware', {'name': f"{prods[prod]['name']} {ver}", 'product': prods[prod]['id'], 'version': ver, 'notes': notes, 'status': 'draft'})
        fw = db.get(c, 'thing_firmware', fid)
        data = (f'SMARTMOM-DEMO-FIRMWARE {prod} {ver}\n'.encode('ascii') + hashlib.sha256(ver.encode()).digest() * 512)
        O.save_file(c, fw, f"{prod.lower()}-{ver}.bin", data)
        O.release(c, db.get(c, 'thing_firmware', fid))
        fws[(prod, ver)] = db.get(c, 'thing_firmware', fid)
    t0 = now.replace(microsecond=0)
    tid = _ins(c, 'thing_ota', {'name': '空压机控制器升级到 1.2.0', 'firmware': fws[('P-AIRC', '1.2.0')]['id'], 'scope': 'devices', 'devices': [devs['AIRC-01']['id']],
                                'timeout_min': 30, 'max_retry': 2})
    db.update(c, 'thing_ota', tid, {'status': 'done', 'product': prods['P-AIRC']['id'], 'total': 1, 'ok': 1, 'failed': 0, 'running': 0, 'created_by': 'demo',
                                    'started_at': t0.replace(hour=9, minute=0) if t0.hour >= 10 else t0, 'finished_at': t0}, raw=True)
    _ins(c, 'thing_ota_item', {'task': tid, 'device': devs['AIRC-01']['id'], 'from_ver': '1.1.5', 'to_ver': '1.2.0', 'state': 'success', 'progress': 100, 'attempts': 1,
                               'msg': '升级成功', 'notified_at': t0, 'reported_at': t0, 'finished_at': t0, 'token': hashlib.sha256(b'demo-ota').hexdigest()[:24]})
    # 指令授权：班组长可以开关环境监测仪的排风扇（每人 20 次）
    _ins(c, 'thing_grant', {'product': prods['P-ENV']['id'], 'identifier': 'fan', 'role': 'leader', 'times_left': 20, 'active': True, 'remark': '班组长现场开关排风扇'})
    # 场景联动（评估规则的扩展）
    from . import linkage as L
    from ..eam_ext import alarm
    rules = [
        {'name': '车间 PM2.5 超标自动开排风扇', 'trigger': 'point', 'thing_product': prods['P-ENV']['id'], 'level': 'warn', 'action': 'none', 'cooldown_min': 30,
         'duration_s': 30, 'cmd_ident': 'fan', 'cmd_value': 'true', 'conds': [{'point': 'pm25', 'agg': 'last', 'op': 'gt', 'v1': 100}]},
        {'name': 'PM2.5 恢复后关排风扇', 'trigger': 'point', 'thing_product': prods['P-ENV']['id'], 'level': 'info', 'action': 'none', 'cooldown_min': 30,
         'duration_s': 60, 'cmd_ident': 'fan', 'cmd_value': 'false', 'conds': [{'point': 'pm25', 'agg': 'last', 'op': 'lt', 'v1': 50}]},
        {'name': '空压机过热：安灯 + 维修工单', 'trigger': 'event', 'thing_product': prods['P-AIRC']['id'], 'event_ident': 'overheat', 'level': 'critical',
         'action': 'alarm', 'do_andon': True, 'do_repair': True, 'cooldown_min': 60},
        {'name': '边缘网关离线通知设备员', 'trigger': 'offline', 'thing_device': gw['id'], 'level': 'warn', 'action': 'notify', 'notify_role': 'maint', 'cooldown_min': 30},
        {'name': '每天 08:00 空压机加载', 'trigger': 'schedule', 'thing_product': prods['P-AIRC']['id'], 'at_times': '08:00', 'weekdays': '1-6', 'level': 'info',
         'action': 'none', 'cmd_ident': 'load_unload', 'cmd_value': '{"mode": 2}'},
    ]
    for r in rules:
        rid = L.save(c, r)
        db.update(c, 'eval_rule', rid, {'status': 'active'}, raw=True)
        alarm.refresh_rule(c, rid)
    # 组态大屏
    e1, a1 = devs['ENV-01']['id'], devs['AIRC-01']['id']
    W = [{'id': 'title', 'type': 'text', 'x': 40, 'y': 24, 'w': 900, 'h': 60, 'props': {'text': '物联网平台 · 车间运行大屏', 'fontSize': 34, 'color': '#e6f1ff'}},
         {'id': 't_mach', 'type': 'text', 'x': 60, 'y': 120, 'w': 300, 'h': 40, 'props': {'text': '机加车间', 'fontSize': 20, 'color': '#9fb3c8'}},
         {'id': 't_air', 'type': 'text', 'x': 800, 'y': 120, 'w': 300, 'h': 40, 'props': {'text': '动力站 · 空压机', 'fontSize': 20, 'color': '#9fb3c8'}},
         {'id': 't_env', 'type': 'text', 'x': 60, 'y': 510, 'w': 400, 'h': 40, 'props': {'text': '环境监测', 'fontSize': 20, 'color': '#9fb3c8'}},
         {'id': 'g_press', 'type': 'gauge', 'x': 860, 'y': 200, 'w': 200, 'h': 170, 'props': {'device': a1, 'prop': 'pressure', 'label': '排气压力', 'unit': 'MPa', 'lo': 0.5,
                                                                                              'hi': 0.9, 'decimals': 2, 'color': '#39cccc'}},
         {'id': 'v_temp', 'type': 'value', 'x': 1200, 'y': 235, 'w': 260, 'h': 110, 'props': {'device': a1, 'prop': 'discharge_temp', 'label': '排气温度', 'unit': '℃', 'decimals': 1,
                                                                                               'color': '#ffb347'}},
         {'id': 'l_run', 'type': 'lamp', 'x': 1200, 'y': 380, 'w': 260, 'h': 60, 'props': {'device': a1, 'prop': 'run_mode', 'label': '空压机运行', 'onColor': '#2ecc40'}},
         {'id': 'v_pm', 'type': 'value', 'x': 120, 'y': 600, 'w': 180, 'h': 100, 'props': {'device': e1, 'prop': 'pm25', 'label': 'PM2.5', 'unit': 'µg/m³', 'decimals': 0,
                                                                                            'color': '#7fdbff'}},
         {'id': 'v_tmp', 'type': 'value', 'x': 320, 'y': 600, 'w': 180, 'h': 100, 'props': {'device': e1, 'prop': 'temp', 'label': '温度', 'unit': '℃', 'decimals': 1,
                                                                                             'color': '#7fdbff'}},
         {'id': 'l_fan', 'type': 'lamp', 'x': 120, 'y': 720, 'w': 380, 'h': 60, 'props': {'device': e1, 'prop': 'fan', 'label': '排风扇', 'onColor': '#2ecc40'}},
         {'id': 'c_pm', 'type': 'chart', 'x': 600, 'y': 580, 'w': 900, 'h': 220, 'props': {'device': e1, 'prop': 'pm25', 'label': 'PM2.5', 'hours': 2, 'color': '#39cccc'}},
         {'id': 'h_air', 'type': 'hotspot', 'x': 860, 'y': 190, 'w': 620, 'h': 270, 'props': {'label': '空压机控制器', 'device': a1, 'link': f'/iot/devices/{a1}'}},
         {'id': 'h_env', 'type': 'hotspot', 'x': 100, 'y': 580, 'w': 420, 'h': 220, 'props': {'label': '环境监测仪', 'device': e1, 'link': f'/iot/devices/{e1}'}}]
    for i, (code, run, temp) in enumerate((('CNC-T01', 'CNC1 运行', 'CNC1 主轴温度'), ('CNC-T02', 'CNC2 运行', 'CNC2 主轴温度'),
                                            ('CNC-T03', 'CNC3 运行', 'CNC3 主轴温度'))):
        if code in devs:
            W.append({'id': f'l_cnc{i}', 'type': 'lamp', 'x': 100 + 210 * i, 'y': 215, 'w': 150, 'h': 60,
                      'props': {'device': devs[code]['id'], 'prop': 'run_state', 'label': run, 'onColor': '#2ecc40'}})
            W.append({'id': f'v_cnc{i}', 'type': 'value', 'x': 90 + 210 * i, 'y': 320, 'w': 170, 'h': 100,
                      'props': {'device': devs[code]['id'], 'prop': 'spindle_temp', 'label': temp, 'unit': '℃', 'decimals': 1, 'color': '#7fdbff'}})
            W.append({'id': f'h_cnc{i}', 'type': 'hotspot', 'x': 90 + 210 * i, 'y': 190, 'w': 170, 'h': 110,
                      'props': {'label': code, 'device': devs[code]['id'], 'link': f"/iot/devices/{devs[code]['id']}"}})
    bg = 'data:image/svg+xml;utf8,' + urllib.parse.quote(BG_SVG)
    sid = _ins(c, 'scada_view', {'name': '物联网平台演示大屏', 'kind': 'screen', 'width': 1600, 'height': 900, 'bg': '#0b1726', 'refresh_s': 5,
                                 'canvas': {'bgImage': bg, 'widgets': W}, 'status': 'published', 'description': '背景图 + 热点；数值 / 仪表 / 指示灯 / 曲线绑定物联网设备属性'})
    from ..eam_ext import scada
    scada._view_saved(c, sid, None, 'create')
    # 视频通道（演示地址是公网测试流，需要外网；现场换成 NVR / 流媒体服务器的地址）
    _ins(c, 'thing_video', {'code': 'CAM-AIR', 'name': '空压站摄像头', 'location': '动力区 1 号房', 'equipment': (eqs.get('AIR1') or {}).get('id'), 'device': a1,
                            'stype': 'hls', 'url': 'https://test-streams.mux.dev/x36xhzz/x36xhzz.m3u8', 'enabled': True, 'sort': 1, 'remark': '演示：公网测试流'})
    _ins(c, 'thing_video', {'code': 'CAM-MACH', 'name': '机加车间全景', 'location': '机加车间', 'equipment': (eqs.get('CNC1') or {}).get('id'), 'stype': 'mp4',
                            'url': 'https://test-videos.co.uk/vids/bigbuckbunny/mp4/h264/360/Big_Buck_Bunny_360_10s_1MB.mp4', 'enabled': True, 'sort': 2,
                            'remark': '演示：公网测试视频'})
    # 物联网运行看板（C2 的看板模板，/board/IOT-OPS；数据集在 iot/reports.py）
    if not db.get(c, 'board_def', code='IOT-OPS'):
        db.insert(c, 'board_def', {'code': 'IOT-OPS', 'name': '物联网运行看板', 'refresh_s': 15, 'period': 'today', 'status': 'active', 'source': 'iot',
                                   'desc': '今天上报的设备、下发的指令和确认情况、设备事件',
                                   'tiles': [{'label': '今天在线的设备', 'dataset': 'thing_device', 'measure': {'agg': 'count'},
                                              'filters': [{'field': 'state', 'op': '=', 'value': 'online'}], 'unit': '', 'digits': 0},
                                             {'label': '今天的指令', 'dataset': 'thing_cmd', 'measure': {'agg': 'count'}, 'filters': [], 'unit': '', 'digits': 0},
                                             {'label': '失败 / 超时的指令', 'dataset': 'thing_cmd', 'measure': {'agg': 'count'},
                                              'filters': [{'field': 'status', 'op': 'in', 'value': ['failed', 'timeout']}], 'unit': '', 'digits': 0, 'good': 'down'},
                                             {'label': '今天的设备事件', 'dataset': 'thing_event', 'measure': {'agg': 'count'}, 'filters': [], 'unit': '', 'digits': 0}],
                                   'charts': [{'title': '指令（按状态）', 'dataset': 'thing_cmd', 'chart': 'bar',
                                               'config': {'group': [{'field': 'status'}], 'measures': [{'agg': 'count', 'label': '指令数'}], 'filters': []}},
                                              {'title': '设备事件（按设备）', 'dataset': 'thing_event', 'chart': 'bar',
                                               'config': {'group': [{'field': 'device__label'}], 'measures': [{'agg': 'count', 'label': '事件数'}], 'filters': []}}]},
                  raw=True)
    db.set_setting(c, 'iot_demo', '1', '物联网平台的演示数据已写入')
