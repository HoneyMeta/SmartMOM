"""设备运维与健康的演示数据（只在演示库 demo_seed=1、只补一次：系统参数 eam_demo）。名字都是虚构的。
smartmom/seed.py 在演示数据流程的最后调 run(c)（此时还没 build_app：这里自己登记单据转换规则、调保存钩子）。"""
from datetime import date, datetime, timedelta

import sqlalchemy as sa

from .. import crud, db
from ..db import clock
from ..schema import TABLES

SYS = {'username': 'system', 'name': '系统', 'role_list': ['admin'], 'roles': 'admin', 'employee': None}


def _ins(c, entity, row, user=None):
    from .common import on_save
    rid = db.insert(c, entity, row)
    on_save(c, entity, rid, user or SYS, 'create')
    return rid


def _id(c, entity, **kw):
    r = db.get(c, entity, **kw)
    return r['id'] if r else None


def _act(c, entity, rid, act, body=None, user=None):
    return crud.run_action(c, entity, db.get(c, entity, rid), act, body or {}, user or SYS)


def run(c):
    if db.setting(c, 'demo_seed') != '1' or not db.rows(c, 'equipment', limit=1):
        return
    if db.setting(c, 'eam_demo') != '1':
        _p1(c)
    if db.setting(c, 'eam_demo2') != '1':
        from . import seed_phm
        seed_phm.run(c)
        db.set_setting(c, 'eam_demo2', '1', '设备健康（PHM）演示数据已写入')


def _p1(c):
    from . import alarm, asset, flows_eam, inspect, iot, repair, safety, settings, tooling  # noqa: F401  （登记动作、钩子）
    flows_eam.register()
    repair.install_hooks()
    from ..services import equipment as _eq, exec_outsource  # noqa: F401
    now = clock.now()
    today = now.date()
    eqs = {e['code']: e for e in db.rows(c, 'equipment')}
    emp = {e['name']: e['id'] for e in db.rows(c, 'employee')}
    maint_user = {'username': 'maint', 'name': '设备员周涛', 'role_list': ['maint'], 'roles': 'maint', 'employee': emp.get('周涛')}

    # ───────── 基础设置 ─────────
    cat = {}
    for code, name, parent in (('EC-PROD', '生产设备', None), ('EC-MACH', '机加设备', 'EC-PROD'), ('EC-CAST', '铸造设备', 'EC-PROD'),
                               ('EC-POWER', '动力设备', None), ('EC-INSP', '检测设备', None), ('EC-LOGI', '物流设备', None), ('EC-SPEC', '特种设备', None)):
        cat[code] = _ins(c, 'equip_category', {'code': code, 'name': name, 'parent': cat.get(parent), 'active': True})
    mf = {}
    for code, name, tel, web, ct, ph in (('MF-HC', '华辰数控装备', '400-800-1101', 'https://huachen-cnc.example.com', '何经理', '138-0000-1101'),
                                         ('MF-ZY', '中源感应炉', '400-800-2202', 'https://zhongyuan-furnace.example.com', '杜工', '138-0000-2202'),
                                         ('MF-XY', '鑫源空压设备', '400-800-3303', 'https://xinyuan-air.example.com', '邱经理', '138-0000-3303')):
        mf[code] = _ins(c, 'manufacturer', {'code': code, 'name': name, 'service_phone': tel, 'website': web, 'contact': ct, 'phone': ph, 'title': '售后经理',
                                            'email': f'service@{web.split("//")[1]}', 'status': 'active'})
    etype_cat = {'cnc': ('EC-MACH', 'MF-HC', 'A', 'important'), 'furnace': ('EC-CAST', 'MF-ZY', 'A', 'high'), 'treatment': ('EC-CAST', None, 'B', 'important'),
                 'molding': ('EC-CAST', None, 'A', 'important'), 'sand': ('EC-CAST', None, 'B', 'normal'), 'cooling': ('EC-CAST', None, 'C', 'normal'),
                 'shotblast': ('EC-CAST', None, 'B', 'normal'), 'deburr': ('EC-MACH', None, 'C', 'normal'), 'inspection': ('EC-INSP', None, 'B', 'normal'),
                 'warehouse': ('EC-LOGI', None, 'B', 'normal'), 'agv': ('EC-LOGI', None, 'C', 'normal'), 'receiving': ('EC-LOGI', None, 'C', 'normal')}
    ws = {w['wtype']: w['id'] for w in db.rows(c, 'workshop')}
    if not eqs.get('AIR1'):
        aid = db.insert(c, 'equipment', {'code': 'AIR1', 'name': '1# 螺杆空压机', 'etype': 'compressor', 'status': 'idle', 'model': 'XY-55A', 'rated_kw': 55,
                                         'location': '空压站', 'install_date': today - timedelta(days=900)})
        eqs['AIR1'] = db.get(c, 'equipment', aid)
    etype_cat['compressor'] = ('EC-POWER', 'MF-XY', 'A', 'important')
    for e in eqs.values():
        k = etype_cat.get(e['etype'])
        if not k:
            continue
        vals = {'category': cat[k[0]], 'grade': k[2], 'safety_level': k[3], 'manufacturer': mf.get(k[1]) if k[1] else None,
                'brand': {'MF-HC': '华辰', 'MF-ZY': '中源', 'MF-XY': '鑫源'}.get(k[1]), 'spec': e.get('model'), 'dept': '设备部', 'owner': emp.get('周涛'),
                'workshop': ws.get('machining') if e['etype'] in ('cnc', 'deburr', 'inspection') else ws.get('foundry')}
        db.update(c, 'equipment', e['id'], {k2: v for k2, v in vals.items() if v is not None})
    for t in db.rows(c, 'device_template'):
        k = etype_cat.get(t['code'])
        if k:
            db.update(c, 'device_template', t['id'], {'category_ref': cat[k[0]], 'grade': k[2], 'safety_level': k[3], 'manufacturer': mf.get(k[1]) if k[1] else None,
                                                     'brand': {'MF-HC': '华辰', 'MF-ZY': '中源', 'MF-XY': '鑫源'}.get(k[1]), 'status': 'active'})
    if not db.get(c, 'device_template', code='compressor'):
        db.insert(c, 'device_template', {'code': 'compressor', 'name': '螺杆空压机', 'category': '公用', 'category_ref': cat['EC-POWER'], 'brand': '鑫源', 'spec': 'XY-55A',
                                         'grade': 'A', 'safety_level': 'important', 'manufacturer': mf['MF-XY'], 'status': 'active', 'version': 1,
                                         'points': [{'name': 'discharge_pressure', 'role': 'pressure', 'unit': 'MPa', 'key': True},
                                                    {'name': 'discharge_temp', 'role': 'temp', 'unit': '℃', 'key': True}]})
    db.update(c, 'equipment', eqs['AIR1']['id'], {'template': 'compressor'})
    fc = {}
    for code, name, lvl, parent in (('P-VIB', '振动 / 异响', 'symptom', None), ('P-TMP', '温度异常', 'symptom', None), ('P-PRS', '压力异常', 'symptom', None),
                                    ('P-LEK', '泄漏', 'symptom', None), ('P-ELE', '电气故障', 'symptom', None),
                                    ('C-BRG', '轴承磨损', 'cause', 'P-VIB'), ('C-LOOSE', '紧固件松动', 'cause', 'P-VIB'), ('C-COOL', '冷却不良', 'cause', 'P-TMP'),
                                    ('C-SEAL', '密封件老化', 'cause', 'P-LEK'), ('C-VALVE', '阀件卡滞', 'cause', 'P-PRS'),
                                    ('A-BRG', '更换轴承', 'action', 'C-BRG'), ('A-TIGHT', '紧固并加防松', 'action', 'C-LOOSE'), ('A-SEAL', '更换密封件', 'action', 'C-SEAL')):
        fc[code] = _ins(c, 'fault_code', {'code': code, 'name': name, 'level': lvl, 'parent': fc.get(parent), 'status': 'active'})
    cc = {}
    for code, name, s, p, m in (('CC-SPOT', '点检', True, False, False), ('CC-SAFE', '安全检查', True, True, False), ('CC-LUBE', '润滑保养', True, False, True),
                                ('CC-POWER', '动力系统', False, True, True), ('CC-PREC', '精度性能', False, False, True)):
        cc[code] = _ins(c, 'check_category', {'code': code, 'name': name, 'for_spot': s, 'for_patrol': p, 'for_maint': m, 'active': True})
    stp = {}
    for code, name, parent in (('ST-BRG', '轴承', None), ('ST-SEAL', '密封件', None), ('ST-HYD', '液压件', None), ('ST-ELE', '电气元件', None), ('ST-FLT', '过滤器', None)):
        stp[code] = _ins(c, 'spare_type', {'code': code, 'name': name, 'parent': stp.get(parent), 'status': 'active'})
    for sp in db.rows(c, 'spare_part'):
        t = 'ST-BRG' if '轴承' in sp['name'] else 'ST-SEAL' if '密封' in sp['name'] else 'ST-FLT' if '滤' in sp['name'] else 'ST-ELE' if '阀' in sp['name'] else None
        if t:
            db.update(c, 'spare_part', sp['id'], {'ptype': stp[t], 'active': True})
    tc = {}
    for code, name, scope in (('MC-PAT', '铸造模板', 'mold'), ('MC-DIE', '压铸模', 'mold'), ('MC-FIX', '机加夹具', 'fixture'), ('MC-GAUGE', '检具', 'gauge')):
        tc[code] = _ins(c, 'tooling_category', {'code': code, 'name': name, 'scope': scope, 'code_rule': code.split('-')[1] + '-', 'status': 'active'})
    for code, cat_, unit, life in (('TT-PATTERN', 'MC-PAT', 'shots', 60000), ('TT-FIXTURE', 'MC-FIX', 'pieces', 200000), ('TT-GAUGE', 'MC-GAUGE', 'days', None)):
        r = db.get(c, 'tooling_type', code=code)
        if r:
            db.update(c, 'tooling_type', r['id'], {'category': tc[cat_], 'life_unit': unit, 'default_life': life, 'status': 'active',
                                                  'key_spec': '型腔 2' if code == 'TT-PATTERN' else None})
    settings.count_types(c)
    for t in db.rows(c, 'tooling'):
        tt = 'TT-PATTERN' if t['ttype'] == 'pattern' else 'TT-FIXTURE' if t['ttype'] == 'fixture' else None
        vals = {'category': tc['MC-PAT'] if t['ttype'] == 'pattern' else tc['MC-FIX'] if t['ttype'] == 'fixture' else None,
                'life_unit': 'shots' if t['ttype'] == 'pattern' else 'pieces', 'acquire': 'self_made' if t['ttype'] == 'pattern' else 'purchase', 'set_no': 'S1'}
        if tt:
            vals['tooling_type'] = _id(c, 'tooling_type', code=tt)
        if t['ttype'] == 'fixture':
            vals['check_valid_to'] = today + timedelta(days=10 if t['code'].endswith('02') else 120)
        db.update(c, 'tooling', t['id'], {k: v for k, v in vals.items() if v is not None})
    # 一套客户模具（客户出资，带客户授权编号）
    if not db.get(c, 'tooling', code='MB-680-C1'):
        db.insert(c, 'tooling', {'code': 'MB-680-C1', 'name': 'SGH-680 客户模板 1#', 'ttype': 'pattern', 'shots': 47800, 'life_shots': 50000, 'maint_every': 5000,
                                 'last_maint_shots': 45000, 'status': 'available', 'location': '模具库 B-03', 'customer_asset': True, 'owner': '远航汽车部件',
                                 'acquire': 'customer', 'auth_no': 'YH-AUTH-2026-018', 'category': tc['MC-PAT'], 'cavities': 2, 'cavities_cust': 2,
                                 'tooling_type': _id(c, 'tooling_type', code='TT-PATTERN'), 'life_unit': 'shots'})
    for code, name, kind, owner, pr, w, y, r_, rem, prep, chk, over in (
            ('LP-MOLD', '本方模具通用策略', 'mold', 'self', 20, 70, 85, 95, 3000, 30, None, 'notify'),
            ('LP-CUST', '客户模具策略（提前通知客户）', 'mold', 'customer', 10, 60, 80, 95, 5000, 45, None, 'block'),
            ('LP-FIX', '机加夹具策略', 'fixture', 'any', 30, 75, 90, 100, None, None, 90, 'notify')):
        _ins(c, 'tooling_policy', {'code': code, 'name': name, 'kind': kind, 'cond_owner': owner, 'priority': pr, 'watch_pct': w, 'yellow_pct': y, 'red_pct': r_,
                                   'remain_threshold': rem, 'prep_days': prep, 'check_days': chk, 'over_life': over, 'status': 'active'})
    ppe = {}
    for code, name, s, p, m, txt in (('PPE-SPOT', '点检基础防护', True, True, False, '安全帽,护目镜,防滑安全鞋'), ('PPE-ELEC', '电气作业防护', False, False, True, '绝缘手套,安全鞋,护目镜'),
                                     ('PPE-PATROL', '夜间巡检防护', False, True, False, '反光背心,对讲机,安全帽')):
        ppe[code] = _ins(c, 'ppe_requirement', {'code': code, 'name': name, 'for_spot': s, 'for_patrol': p, 'for_maint': m, 'ppe': txt, 'status': 'active'})
    env = {}
    for code, name, s, p, m, txt in (('ENV-SPOT', '点检环境要求', True, False, False, '照度不低于300lx；地面无积油积水；设备周边通道畅通'),
                                     ('ENV-PATROL', '巡检环境要求', False, True, False, '巡检路线无障碍物遮挡；现场噪声及粉尘在可接受范围；通风与照明正常'),
                                     ('ENV-MAINT', '保养环境要求', False, False, True, '设备已停机并挂牌；作业区域完成隔离警示；现场备件与工具摆放有序')):
        env[code] = _ins(c, 'env_requirement', {'code': code, 'name': name, 'for_spot': s, 'for_patrol': p, 'for_maint': m, 'standard': txt, 'status': 'active'})
    nt = {}
    for code, ident, name, s, p, m, txt in (('NT-SPOT', 'N-SAFE-01', '点检注意事项', True, False, False, '点检前确认设备处于安全状态；严禁跨越防护栏进行检查；异常情况及时拍照记录并上报'),
                                            ('NT-PATROL', 'N-PAT-01', '巡检注意事项', False, True, False, '按既定路线逐项巡查；发现跑冒滴漏及时标记；夜间巡检需双人同行'),
                                            ('NT-MAINT', 'N-MNT-01', '保养注意事项', False, False, True, '保养前执行断电上锁；拆卸部件按顺序摆放；复位后进行空载试运行确认')):
        nt[code] = _ins(c, 'safety_note', {'code': code, 'ident': ident, 'name': name, 'for_spot': s, 'for_patrol': p, 'for_maint': m, 'content': txt, 'status': 'active'})
    for cat_, code, name, desc, scenes in (('false_alarm', 'FA-SENSOR', '传感器故障误报', '测点硬件 / 通讯异常导致的误报', 'alarm,case,prediction'),
                                           ('false_alarm', 'FA-PROCESS', '工艺正常波动', '换型 / 冷机启动等正常工况', 'alarm,case'),
                                           ('close', 'CL-FIXED', '已维修处理', '已按维护建议处理并验证', 'case,suggestion'),
                                           ('close', 'CL-WATCH', '继续观察', '暂不处理，提高监测频次', 'case,prediction'),
                                           ('reject', 'RJ-NOWIN', '无可执行窗口', '生产紧，计划停机时再处理', 'suggestion'),
                                           ('ignore', 'IG-DUP', '重复', '与已有案例 / 建议重复', 'alarm,prediction,suggestion')):
        _ins(c, 'disposal_reason', {'category': cat_, 'code': code, 'name': name, 'desc': desc, 'scenes': scenes, 'status': 'active'})
    # 维护团队（班组类别“维修组”，生产执行主题建的）
    tcat = _id(c, 'team_category', code='TC-MAINT')
    tid = _id(c, 'team', code='T-MAINT') or db.insert(c, 'team', {'code': 'T-MAINT', 'name': '设备维修组', 'leader': '周涛', 'category': tcat, 'is_maint': True, 'alias': '设备维护一组',
                                                                  'workshop': ws.get('machining'), 'leader_emp': emp.get('周涛'), 'status': 'active', 'created_by': '系统'})
    for n in ('周涛',):
        if emp.get(n):
            db.update(c, 'employee', emp[n], {'team': tid})
    settings.count_members(c)

    # ───────── 设备 BOM：CNC 模板发布并实例化到 CNC1–CNC4 ─────────
    cnc_t = db.get(c, 'device_template', code='cnc')
    if cnc_t:
        bid = _ins(c, 'equip_bom', {'name': '加工中心标准结构', 'template': cnc_t['id'], 'category': cat['EC-MACH'], 'version': 'V1', 'status': 'draft'})
        _act(c, 'equip_bom', bid, 'ai_parts')
        brg = _id(c, 'spare_part', code='SP-BRG-7014')
        for ln in db.rows(c, 'equip_bom_line', bom=bid):
            if ln['part_code'] == 'SPD-BRG' and brg:
                db.update(c, 'equip_bom_line', ln['id'], {'spare': brg})
        _act(c, 'equip_bom', bid, 'publish')
        _act(c, 'equip_bom', bid, 'instantiate')
        # CNC2 主轴轴承已运行很久（演示：部件临近寿命 → 备件需求）
        st = db.get(c, 'equip_struct', equipment=eqs['CNC2']['id']) if eqs.get('CNC2') else None
        if st:
            for ln in db.rows(c, 'equip_struct_line', struct=st['id']):
                if ln['part_code'] in ('SPD-BRG', 'SPD'):
                    db.update(c, 'equip_struct_line', ln['id'], {'run_hours': 13900 if ln['part_code'] == 'SPD-BRG' else 13900, 'status': 'warn' if ln['part_code'] == 'SPD-BRG' else 'ok'})

    # ───────── 检查项 / 模板 / 巡检点与路线 / 计划 ─────────
    items = {}
    for code, name, kind, cat_, dt, unit, lo, hi, std, opts, good, act in (
            ('CI-S01', '主轴润滑油位', 'spot', 'CC-LUBE', 'single', '', None, None, None, '高,正常,低', '高,正常', 'rectify'),
            ('CI-S02', '主轴温升', 'spot', 'CC-SPOT', 'number', '℃', 20, 60, None, None, None, 'repair'),
            ('CI-S03', '气源压力', 'spot', 'CC-SPOT', 'number', 'MPa', 0.5, 0.7, None, None, None, 'rectify'),
            ('CI-S04', '防护门 / 急停功能正常', 'spot', 'CC-SAFE', 'judge', '', None, None, '是', None, None, 'repair'),
            ('CI-S05', '导轨与工作台清洁', 'spot', 'CC-SPOT', 'judge', '', None, None, '是', None, None, 'rectify'),
            ('CI-S06', '异常部位拍照', 'spot', 'CC-SPOT', 'photo', '', None, None, None, None, None, 'none'),
            ('CI-P01', '排气压力', 'patrol', 'CC-POWER', 'number', 'MPa', 0.6, 0.8, None, None, None, 'repair'),
            ('CI-P02', '有无跑冒滴漏', 'patrol', 'CC-POWER', 'judge', '', None, None, '无', None, None, 'rectify'),
            ('CI-P03', '运行声音', 'patrol', 'CC-POWER', 'single', '', None, None, None, '正常,轻微异响,明显异响', '正常', 'repair'),
            ('CI-P04', '安全通道畅通', 'patrol', 'CC-SAFE', 'judge', '', None, None, '是', None, None, 'notify'),
            ('CI-P05', '冷却水温度', 'patrol', 'CC-POWER', 'number', '℃', None, 35, None, None, None, 'rectify'),
            ('CI-M01', '更换主轴润滑油', 'maint', 'CC-LUBE', 'judge', '', None, None, '已完成', None, None, 'rectify'),
            ('CI-M02', '清洗冷却液箱滤网', 'maint', 'CC-LUBE', 'judge', '', None, None, '已完成', None, None, 'rectify'),
            ('CI-M03', '检查并紧固电气端子', 'maint', 'CC-PREC', 'judge', '', None, None, '已完成', None, None, 'repair'),
            ('CI-M04', '主轴径跳', 'maint', 'CC-PREC', 'number', 'mm', None, 0.005, None, None, None, 'repair'),
            ('CI-M05', '保养后试运行记录', 'maint', 'CC-PREC', 'text', '', None, None, None, None, None, 'none')):
        items[code] = _ins(c, 'check_item', {'code': code, 'name': name, 'kind': kind, 'category': cc[cat_], 'dtype': dt, 'unit': unit or None, 'lo': lo, 'hi': hi,
                                             'std': std, 'options': opts, 'normal_opts': good, 'abn_action': act, 'status': 'active',
                                             'cycle': '每月' if kind == 'maint' else None})
    tpl = {}
    for code, name, kind, its, mins, ppe_, env_, nt_, lvl in (
            ('TPL-SPOT-CNC', '加工中心日常点检', 'spot', ['CI-S01', 'CI-S02', 'CI-S03', 'CI-S04', 'CI-S05', 'CI-S06'], 15, 'PPE-SPOT', 'ENV-SPOT', 'NT-SPOT', None),
            ('TPL-PAT-AIR', '空压站巡检', 'patrol', ['CI-P01', 'CI-P02', 'CI-P03', 'CI-P05'], 10, 'PPE-PATROL', 'ENV-PATROL', 'NT-PATROL', None),
            ('TPL-PAT-GEN', '车间通用巡检', 'patrol', ['CI-P02', 'CI-P04'], 5, 'PPE-PATROL', 'ENV-PATROL', 'NT-PATROL', None),
            ('TPL-MNT-CNC1', '加工中心一级保养', 'maint', ['CI-M01', 'CI-M02', 'CI-M03', 'CI-M04', 'CI-M05'], 120, 'PPE-ELEC', 'ENV-MAINT', 'NT-MAINT', 'l1')):
        tpl[code] = _ins(c, 'check_template', {'code': code, 'name': name, 'kind': kind, 'template': (cnc_t or {}).get('id') if 'CNC' in code else None, 'std_minutes': mins,
                                               'ppe': ppe[ppe_], 'env': env[env_], 'note': nt[nt_], 'level': lvl, 'version': 'V1.0', 'status': 'draft',
                                               'materials': '主轴润滑油 2 L；滤芯 1 个' if kind == 'maint' else None, 'tools': '扭力扳手；千分表' if kind == 'maint' else '手电筒；点检锤'})
        for i, it in enumerate(its, 1):
            _ins(c, 'check_template_item', {'tpl': tpl[code], 'seq': i * 10, 'item': items[it], 'required': it not in ('CI-S06', 'CI-M05')})
        _act(c, 'check_template', tpl[code], 'activate')
    # 标准作业库：作业指导书（知识库）补结构化字段
    for title, st_, hrs, quota, safe, checks, content in (
            ('加工中心一级保养作业指导书', 'maint', 2.0, '主轴润滑油 2 L；润滑泵滤芯 1 个', '断电上锁挂牌；绝缘手套',
             '1. 更换主轴润滑油；2. 清洗冷却液箱滤网；3. 检查并紧固电气端子；4. 主轴径跳不大于 0.005 mm，超差转维修；5. 保养后试运行记录',
             '一、准备：确认设备已停机并完成上锁挂牌，准备润滑油、滤芯、扭力扳手、千分表。二、步骤：按检查项逐项执行，记录主轴径跳。三、复位：空载试运行 10 分钟，确认无异响。'),
            ('空压机日常点检作业指导书', 'spot', 0.3, '', '安全帽；护目镜',
             '1. 排气压力在 0.6 到 0.8 MPa 之间；2. 有无跑冒滴漏；3. 运行声音正常', '每班开机后 30 分钟内完成；异常拍照并上报。')):
        _ins(c, 'kb_doc', {'title': title, 'kind': 'sop', 'content': content, 'version': 'V1.0', 'sop_type': st_, 'std_hours': hrs, 'spare_quota': quota or None,
                           'safety_req': safe, 'check_items': checks, 'sop_template': _id(c, 'device_template', code='cnc' if st_ == 'maint' else 'compressor'),
                           'esop_status': 'published', 'tags': 'EAM', 'updated': now})
    pts = {}
    for code, name, wt, area, eq_codes, tp in (('PT-001', '空压站', 'foundry', '动力区 1 号房', ['AIR1'], 'TPL-PAT-AIR'),
                                               ('PT-002', '机加 CNC 区', 'machining', '机加车间 A 区', ['CNC1', 'CNC2', 'CNC3', 'CNC4'], 'TPL-PAT-GEN'),
                                               ('PT-003', '熔炼区', 'foundry', '铸造车间 熔炼平台', ['FUR1', 'FUR2'], 'TPL-PAT-GEN')):
        pts[code] = _ins(c, 'patrol_point', {'code': code, 'name': name, 'workshop': ws.get(wt), 'area': area, 'status': 'active'})
        for ec in eq_codes:
            if eqs.get(ec):
                _ins(c, 'patrol_point_eq', {'point': pts[code], 'equipment': eqs[ec]['id'], 'tpl': tpl[tp]})
    rid = _ins(c, 'patrol_route', {'code': 'RT-001', 'name': '动力与机加巡检路线', 'est_minutes': 40, 'status': 'active'})
    for i, p in enumerate(('PT-001', 'PT-002', 'PT-003'), 1):
        _ins(c, 'patrol_route_point', {'route': rid, 'seq': i * 10, 'point': pts[p], 'minutes': 10})
    cnc_ids = [eqs[x]['id'] for x in ('CNC1', 'CNC2', 'CNC3', 'CNC4') if eqs.get(x)]
    plan_spot = _ins(c, 'maint_plan', {'code': 'PL-SPOT-CNC', 'name': '加工中心日常点检', 'mtype': 'spot', 'equipment': cnc_ids[0] if cnc_ids else None, 'tpl': tpl['TPL-SPOT-CNC'],
                                       'freq': 'daily', 'exec_time': '08:30', 'valid_from': today - timedelta(days=30), 'valid_to': today + timedelta(days=335),
                                       'team': tid, 'owner': emp.get('赵磊'), 'executors': '赵磊、钱明', 'due_hours': 8, 'status': 'active', 'cycle_days': 1})
    for eid in cnc_ids[1:]:
        _ins(c, 'maint_plan_eq', {'plan': plan_spot, 'equipment': eid})
    plan_pat = _ins(c, 'maint_plan', {'code': 'PL-PAT-01', 'name': '动力与机加每班巡检', 'mtype': 'patrol', 'route': rid, 'tpl': tpl['TPL-PAT-GEN'], 'freq': 'shift',
                                      'valid_from': today - timedelta(days=30), 'team': tid, 'owner': emp.get('周涛'), 'executors': '周涛', 'due_hours': 4,
                                      'gen_rule': 'by_route', 'status': 'active', 'cycle_days': 1})
    plan_mnt = _ins(c, 'maint_plan', {'code': 'PL-MNT-CNC', 'name': '加工中心月度一级保养', 'mtype': 'maint', 'equipment': cnc_ids[0] if cnc_ids else None,
                                      'tpl': tpl['TPL-MNT-CNC1'], 'level': 'l1', 'freq': 'monthly', 'monthday': 1, 'exec_time': '09:00',
                                      'valid_from': today - timedelta(days=60), 'team': tid, 'owner': emp.get('周涛'), 'executors': '周涛', 'due_hours': 24,
                                      'status': 'active', 'cycle_days': 30})
    for eid in cnc_ids[1:]:
        _ins(c, 'maint_plan_eq', {'plan': plan_mnt, 'equipment': eid})
    # 今天的点检工单：一张已执行（有异常 → 整改）、一张执行中；巡检工单一张已关闭；保养工单一张待执行
    p = db.get(c, 'maint_plan', plan_spot)
    slot = datetime.combine(today, datetime.min.time()) + timedelta(hours=8, minutes=30)
    ids = inspect.generate(c, p, slot)
    db.update(c, 'maint_plan', plan_spot, {'next_gen': inspect.next_time(c, p, slot)})
    if ids:
        o = db.get(c, 'maint_record', ids[0])
        vals = {'CI-S01': ('text', '正常'), 'CI-S02': ('value', 48), 'CI-S03': ('value', 0.42), 'CI-S04': ('text', '是'), 'CI-S05': ('text', '否')}
        lines = []
        for ln in db.rows(c, 'check_result', wo=o['id']):
            it = db.get(c, 'check_item', ln['item']) if ln.get('item') else None
            v = vals.get((it or {}).get('code'))
            if v:
                lines.append({'id': ln['id'], v[0]: v[1], 'note': '气压表读数偏低' if it['code'] == 'CI-S03' else None})
        _act(c, 'maint_record', o['id'], 'start', {}, maint_user)
        inspect.save_results(c, db.get(c, 'maint_record', o['id']), lines, maint_user)
        _act(c, 'maint_record', o['id'], 'submit', {}, maint_user)
        if len(ids) > 1:
            _act(c, 'maint_record', ids[1], 'start', {}, maint_user)
    pp = db.get(c, 'maint_plan', plan_pat)
    pids = inspect.generate(c, pp, now - timedelta(hours=3))
    if pids:
        lines = [{'id': ln['id'], 'result': 'ok', 'text': '正常', **({'value': 0.71} if ln.get('item') == items['CI-P01'] else {})}
                 for ln in db.rows(c, 'check_result', wo=pids[0])]
        inspect.save_results(c, db.get(c, 'maint_record', pids[0]), lines, maint_user)
        _act(c, 'maint_record', pids[0], 'submit', {}, maint_user)
        _act(c, 'maint_record', pids[0], 'review', {'note': '巡检到位'})
    db.update(c, 'maint_plan', plan_pat, {'next_gen': inspect.next_time(c, pp, now)})
    pm = db.get(c, 'maint_plan', plan_mnt)
    inspect.generate(c, pm, datetime.combine(today.replace(day=1), datetime.min.time()) + timedelta(hours=9))
    db.update(c, 'maint_plan', plan_mnt, {'next_gen': inspect.next_time(c, pm, now)})

    # ───────── 故障申报 / 维修申请 / 领用 / 备件入库 ─────────
    if eqs.get('CNC3'):
        f1 = _ins(c, 'fault_report', {'source': 'manual', 'equipment': eqs['CNC3']['id'], 'severity': 'important', 'symptom': fc['P-VIB'], 'reporter': '钱明',
                                      'reported_at': now - timedelta(hours=5), 'abnormal_item': '主轴异响', 'description': '加工时主轴有周期性异响，高速段明显', 'status': 'pending'})
        _act(c, 'fault_report', f1, 'to_repair', {'assignee': emp.get('周涛'), 'req_type': 'breakdown'}, maint_user)
    if eqs.get('FUR2'):
        _ins(c, 'fault_report', {'source': 'andon', 'equipment': eqs['FUR2']['id'], 'severity': 'urgent', 'symptom': fc['P-TMP'], 'reporter': '林峰',
                                 'reported_at': now - timedelta(minutes=40), 'abnormal_item': '冷却水温高', 'description': '2# 中频炉冷却水回水温度报警', 'status': 'pending'})
    if eqs.get('SHOT1'):
        ro = _ins(c, 'repair_order', {'equipment': eqs['SHOT1']['id'], 'fault': '抛头叶片磨损，抛丸效果下降', 'reported_by': '何军', 'reported_at': now - timedelta(hours=2),
                                      'level': 'normal', 'status': 'reported', 'req_type': 'improve', 'team': tid, 'expect_by': now + timedelta(days=2)})
    fr = db.rows(c, 'repair_order', TABLES['repair_order'].c.fault_report.isnot(None), limit=1)
    if fr:
        sr = db.get(c, 'spare_request', _act(c, 'repair_order', fr[0]['id'], 'to_spare', {}, maint_user)['id'])
        brg = _id(c, 'spare_part', code='SP-BRG-7014')
        if brg:
            _ins(c, 'spare_request_line', {'request': sr['id'], 'spare': brg, 'qty': 2})
            db.update(c, 'spare_request', sr['id'], {'priority': 'urgent', 'expect_at': now + timedelta(hours=4)})
            _act(c, 'spare_request', sr['id'], 'approve', {'note': '同意'}, maint_user)
            _act(c, 'spare_request', sr['id'], 'issue', {}, {'username': 'wh', 'name': '仓管员吴芳', 'role_list': ['warehouse'], 'employee': emp.get('吴芳')})
    sr2 = _ins(c, 'spare_request', {'source': 'manual', 'requester': '周涛', 'equipment': (eqs.get('DEB1') or {}).get('id'), 'purpose': '去毛刺单元毛刷例行更换',
                                    'expect_at': now + timedelta(days=1), 'priority': 'normal', 'status': 'pending'}, maint_user)
    br = _id(c, 'spare_part', code='SP-BRUSH')
    if br:
        _ins(c, 'spare_request_line', {'request': sr2, 'spare': br, 'qty': 6})
    lub = _id(c, 'spare_part', code='SP-LUB-FLT')
    if lub:
        _ins(c, 'spare_txn', {'spare': lub, 'kind': 'in', 'qty': 10, 'in_type': 'purchase', 'src_no': 'PO-DEMO-0018', 'supplier': '某液压件公司', 'acceptor': '吴芳',
                              'remark': '采购到货待验收'})
        tt = db.rows(c, 'spare_txn', TABLES['spare_txn'].c.src_no == 'PO-DEMO-0018')
        for x in tt:
            repair._spare_txn_after_save(c, x['id'], SYS)

    # ───────── 工装模具领还 ─────────
    mb = db.get(c, 'tooling', code='MB-520-01')
    if mb and eqs.get('MOLD1'):
        _ins(c, 'tooling_txn', {'kind': 'borrow', 'tooling': mb['id'], 'equipment': eqs['MOLD1']['id'], 'handler': '张强', 'time': now - timedelta(days=3)})
        _ins(c, 'tooling_txn', {'kind': 'return', 'tooling': mb['id'], 'place': '模具库 A-01', 'handler': '张强', 'time': now - timedelta(days=1)})
    cm = db.get(c, 'tooling', code='MB-680-C1')
    if cm:
        _ins(c, 'tooling_txn', {'kind': 'repair_out', 'tooling': cm['id'], 'place': '某模具修复厂', 'auth_no': 'YH-AUTH-2026-018', 'handler': '张强',
                                'time': now - timedelta(days=2), 'expect_return': today + timedelta(days=5)})

    # ───────── 安全作业 ─────────
    for e_name, ctype, no, org, d in (('周涛', 'electrician', 'DG-2024-0112', '市应急管理局', 400), ('周涛', 'height', 'GC-2023-0871', '市应急管理局', 20),
                                      ('林峰', 'hot', 'DH-2025-0330', '市应急管理局', 200), ('吴芳', 'forklift', 'CC-2022-1180', '市市场监管局', -12)):
        if emp.get(e_name):
            _ins(c, 'safety_cert', {'employee': emp[e_name], 'cert_type': ctype, 'cert_no': no, 'issuer': org, 'valid_to': today + timedelta(days=d),
                                    'train_date': today - timedelta(days=700)})
    for code, name, cat_, ecode, cert, last, nxt in (('SE-31370123', '1# 储气罐', 'vessel', 'AIR1', 'R-2023-0456', today - timedelta(days=345), today + timedelta(days=20)),
                                                     ('SE-41100345', '10t 桥式起重机', 'crane', None, 'Q-2022-0098', today - timedelta(days=380), today - timedelta(days=15)),
                                                     ('SE-51200987', '3t 电动叉车', 'forklift', None, 'C-2024-0321', today - timedelta(days=120), today + timedelta(days=245))):
        _ins(c, 'special_equipment', {'code': code, 'name': name, 'category': cat_, 'equipment': (eqs.get(ecode) or {}).get('id') if ecode else None, 'use_cert': cert,
                                      'insp_org': '市特种设备检验研究院', 'last_insp': last, 'next_insp': nxt, 'warn_days': 30})
    if eqs.get('CNC3'):
        lt = _ins(c, 'loto', {'equipment': eqs['CNC3']['id'], 'energy': 'elec_mech', 'repair_order': (fr[0]['id'] if fr else None), 'authorizer': '周涛', 'locked_by': '周涛',
                              'locked_at': now - timedelta(hours=1), 'expect_unlock': now + timedelta(hours=5)}, maint_user)
        for i, (pt_, en, lk) in enumerate((('主电源隔离开关 QS1', '电气', 'L-07'), ('主轴锁止销', '机械', 'L-08')), 1):
            _ins(c, 'loto_point', {'loto': lt, 'seq': i, 'point': pt_, 'energy': en, 'lock_no': lk, 'tag_no': f'T-{lk[2:]}', 'isolated': True})
    if eqs.get('CNC3'):
        _ins(c, 'work_permit', {'ptype': 'electric', 'area': '机加车间 CNC3', 'equipment': eqs['CNC3']['id'], 'repair_order': (fr[0]['id'] if fr else None),
                                'content': '更换 CNC3 主轴轴承，拆装主轴电机接线', 'applicant': '周涛', 'applicant_emp': emp.get('周涛'), 'valid_from': now,
                                'valid_to': now + timedelta(hours=8), 'measures': '断电上锁挂牌；验电；专人监护', 'status': 'draft'}, maint_user)
    _ins(c, 'work_permit', {'ptype': 'hot', 'area': '铸造车间 浇注平台', 'content': '浇注平台护栏焊接修复', 'applicant': '林峰', 'applicant_emp': emp.get('林峰'),
                            'valid_from': now - timedelta(days=1), 'valid_to': now - timedelta(days=1) + timedelta(hours=6), 'measures': '清理易燃物；配灭火器；动火监护',
                            'gas_test': '可燃气体 0% LEL', 'status': 'closed', 'approver': '王厂长'})
    _ins(c, 'safety_incident', {'itype': 'near_miss', 'grade': 'D', 'location': '机加车间 A 区通道', 'occurred_at': now - timedelta(days=4), 'injury': '无',
                                'investigation': 'What：叉车转弯时与行人差点碰撞；Where：A 区通道拐角；Why：拐角视线盲区、无反光镜；How：增加凸面镜和限速标识',
                                'owner': '周涛', 'status': 'investigating'})
    for loc, src, risk, desc, mea, d in (('空压站 储气罐旁', 'patrol', 'mid', '排水阀附近地面积水', '加装排水槽，排水阀改自动', 5),
                                         ('铸造车间 浇注平台', 'audit', 'high', '平台东侧护栏一段缺失', '立即设置临时围挡，焊接修复护栏', 1),
                                         ('机加车间 配电柜', 'spot', 'low', '配电柜门标识脱落', '补贴电气危险标识', -2)):
        _ins(c, 'hazard', {'location': loc, 'source': src, 'risk': risk, 'description': desc, 'measures': mea, 'owner': '周涛', 'plan_date': today + timedelta(days=d),
                           'status': 'planned'})

    # ───────── 资产 ─────────
    for code, ecode, name, orig, months, days in (('FA-00001', 'CNC1', '1# 加工中心', 680000, 120, 900), ('FA-00002', 'CNC2', '2# 加工中心', 680000, 120, 900),
                                                  ('FA-00003', 'FUR1', '1# 中频炉', 1250000, 180, 1500), ('FA-00004', 'AIR1', '1# 螺杆空压机', 156000, 96, 900)):
        if eqs.get(ecode):
            _ins(c, 'fixed_asset', {'code': code, 'name': name, 'category': '机器设备', 'equipment': eqs[ecode]['id'], 'acquire': 'purchase', 'source_doc': f'PO-2024-{code[-3:]}',
                                    'qty': 1, 'original': orig, 'currency': 'CNY', 'acq_date': today - timedelta(days=days), 'life_months': months, 'residual_pct': 5,
                                    'dept': '机加车间' if ecode.startswith('CNC') else '铸造车间' if ecode.startswith('FUR') else '动力站', 'custodian': '周涛', 'location': ecode})
            db.update(c, 'equipment', eqs[ecode]['id'], {'asset_no': code})
    # 补折旧：前两个月
    m1 = today.replace(day=1) - timedelta(days=1)
    m2 = m1.replace(day=1) - timedelta(days=1)
    for m in (m2, m1):
        asset.depreciate(c, m.strftime('%Y-%m'))
    a1 = _ins(c, 'asset_accept', {'name': '三坐标测量机', 'category': '检测设备', 'acquire': 'purchase', 'source_doc': 'PO-DEMO-0021', 'qty': 1, 'original': 420000,
                                  'dept': '质量部', 'location': '计量室', 'custodian': '孙敏', 'conclusion': 'pass', 'life_months': 120})
    _act(c, 'asset_accept', a1, 'capitalize', {'cap_date': today.isoformat()}, maint_user)
    _ins(c, 'asset_accept', {'name': '激光打标机', 'category': '机器设备', 'acquire': 'purchase', 'source_doc': 'PO-DEMO-0024', 'qty': 1, 'original': 86000, 'dept': '机加车间',
                             'location': '机加车间 B 区', 'conclusion': 'recheck', 'life_months': 96})
    fa4 = _id(c, 'fixed_asset', code='FA-00004')
    if fa4:
        _ins(c, 'asset_transfer', {'asset': fa4, 'ttype': 'internal', 'to_dept': '铸造车间', 'to_custodian': '林峰', 'to_loc': '铸造车间 空压站'})
    fa3 = _id(c, 'fixed_asset', code='FA-00003')
    if fa3:
        s = _ins(c, 'asset_scrap', {'asset': fa3, 'method': 'sale', 'reason': '炉体变形、能耗高，更换为新型中频炉', 'proceeds': 120000, 'status': 'draft'})
        _act(c, 'asset_scrap', s, 'appraise', {'appraisal': '炉体与线圈老化，修复费用高于残值，建议出售处置'})

    # ───────── 物联网（FastBee 模拟）：同步、对应设备、补 30 天历史、监控点、告警规则 ─────────
    anchor = (now - timedelta(days=45)).replace(microsecond=0)
    db.set_setting(c, 'eam_mock_anchor', db.jsonable(anchor), 'FastBee 模拟设备 FB-CNC-02 开始劣化的时间（演示）')
    iot.MOCK_ANCHOR['t'] = anchor
    pf = _ins(c, 'iot_platform', {'code': 'FBDEMO', 'name': 'FastBee 演示平台', 'ptype': 'mock', 'poll_s': 60, 'enabled': True})
    p = db.get(c, 'iot_platform', pf)
    iot.sync(c, p)
    mp = {'FB-CNC-01': 'CNC1', 'FB-CNC-02': 'CNC2', 'FB-CNC-03': 'CNC3', 'FB-AIR-01': 'AIR1'}
    for d in db.rows(c, 'iot_device', platform=pf):
        ec = mp.get(d['serial'])
        if ec and eqs.get(ec):
            _act(c, 'iot_device', d['id'], 'map', {'equipment': eqs[ec]['id']})
    for pr in db.rows(c, 'iot_product', platform=pf):
        tcode = 'cnc' if 'CNC' in pr['name'] else 'compressor'
        t = db.get(c, 'device_template', code=tcode)
        if t:
            db.update(c, 'iot_product', pr['id'], {'template': t['id']})
            for th in db.rows(c, 'iot_thing', product=pr['id']):
                db.update(c, 'iot_thing', th['id'], {'path': {'spindle_temp': 'Spindle/Temp', 'spindle_vib': 'Spindle/Vib', 'spindle_current': 'Spindle/Current',
                                                              'run_state': 'Common/RunState'}.get(th['identifier'], th['identifier'])})
            b = _ins(c, 'monitor_binding', {'template': t['id'], 'product': pr['id']})
            _act(c, 'monitor_binding', b, 'load_things')
            for m in db.rows(c, 'monitor_point', binding=b):
                if m['identifier'] in ('spindle_temp',):
                    db.update(c, 'monitor_point', m['id'], {'lo': 20, 'hi': 65})
            _act(c, 'monitor_binding', b, 'apply')
    backfill(c, p, days=30)
    iot.poll(c, db.get(c, 'iot_platform', pf))
    r1 = _ins(c, 'eval_rule', {'code': 'ER-001', 'name': '主轴温度过高', 'obj': 'point_alarm', 'template': (cnc_t or {}).get('id'), 'level': 'critical', 'logic': 'all',
                               'duration_s': 60, 'cooldown_min': 30, 'action': 'alarm_fault', 'status': 'draft'})
    _ins(c, 'eval_cond', {'rule': r1, 'seq': 1, 'point': 'Spindle/Temp', 'agg': 'last', 'op': 'gt', 'v1': 65})
    _act(c, 'eval_rule', r1, 'activate')
    r2 = _ins(c, 'eval_rule', {'code': 'ER-002', 'name': '主轴振动持续偏高', 'obj': 'point_alarm', 'template': (cnc_t or {}).get('id'), 'level': 'warn', 'logic': 'all',
                               'duration_s': 0, 'cooldown_min': 60, 'action': 'alarm_case', 'status': 'draft'})
    _ins(c, 'eval_cond', {'rule': r2, 'seq': 1, 'point': 'Spindle/Vib', 'agg': 'avg', 'agg_s': 1800, 'op': 'gt', 'v1': 2.6})
    _act(c, 'eval_rule', r2, 'activate')
    r3 = _ins(c, 'eval_rule', {'code': 'ER-003', 'name': '空压机排气压力异常', 'obj': 'point_alarm', 'equipment': (eqs.get('AIR1') or {}).get('id'), 'level': 'warn',
                               'logic': 'all', 'duration_s': 120, 'action': 'alarm', 'status': 'draft'})
    _ins(c, 'eval_cond', {'rule': r3, 'seq': 1, 'point': 'discharge_pressure', 'agg': 'last', 'op': 'outside', 'v1': 0.6, 'v2': 0.85})
    _act(c, 'eval_rule', r3, 'activate')
    for a in db.rows(c, 'iot_alert', platform=pf, limit=1):
        _act(c, 'iot_alert', a['id'], 'to_rule')

    # ───────── 报表设计器预置 / 打印模板 ─────────
    _reports(c)
    _prints(c)
    db.set_setting(c, 'eam_demo', '1', '设备运维与健康的演示数据已写入')


def backfill(c, p, days=30):
    """FastBee 模拟设备的历史（days 天，每小时一个汇总）→ 时序库的小时汇总 ts_1h（历史记录曲线、劣化 / 剩余寿命演示用）。
    只写小时汇总不写原始值：原始值从第一次拉取开始，汇总作业的水位不会被拉回到 30 天前（TimescaleDB 下小时汇总是连续聚合，改写原始值）。"""
    from .. import compat, ts
    from ..schema import ts_1h_t
    from . import iot
    t1 = clock.now().replace(minute=0, second=0, microsecond=0)
    t0 = t1 - timedelta(days=days)
    timescale = ts.mode() == 'timescale'
    for d in db.rows(c, 'iot_device', platform=p['id']):
        if not d.get('equipment'):
            continue
        paths = iot._paths(c, d)
        raw, agg = [], []
        for ident, info in paths.items():
            key = f"FB:{d['serial']}/{info['path']}"
            pid = ts.point(key, equipment=d['equipment'], name=info['path'], unit=info.get('unit'), conn=c)
            h = t0
            while h < t1:
                vals = [iot.mock_value(int(d['ext_id']), ident, h + timedelta(minutes=m)) for m in (0, 15, 30, 45)]
                vals = [v for v in vals if v is not None]
                if vals:
                    if timescale:
                        raw += [(key, h + timedelta(minutes=15 * i), v) for i, v in enumerate(vals)]
                    else:
                        agg.append({'bucket': h, 'point': pid, 'n': len(vals), 'vmin': min(vals), 'vmax': max(vals), 'vavg': round(sum(vals) / len(vals), 4),
                                    'vfirst': vals[0], 'vlast': vals[-1]})
                h += timedelta(hours=1)
        if raw:
            ts.write(raw, conn=c)
        if agg:
            compat.insert_ignore(c, ts_1h_t, agg, keys=['bucket', 'point'])


def _reports(c):
    from ..schema import metadata
    rt = metadata.tables.get('report_def')
    if rt is None:
        return
    t = clock.now()
    for name, ds, cfg, chart in (
            ('设备维修费用（按设备）', 'repair_order', {'group': [{'field': 'equipment'}], 'measures': [{'field': 'total_cost', 'agg': 'sum'}, {'field': 'id', 'agg': 'count'}],
                                                  'filters': [{'field': 'reported_at', 'op': 'last_days', 'value': 30}]}, 'bar'),
            ('整改单闭环情况', 'rectification', {'group': [{'field': 'status'}], 'measures': [{'field': 'id', 'agg': 'count'}]}, 'pie'),
            ('主轴温度小时均值', 'iot_hourly', {'group': [{'field': 'hour', 'bucket': 'hour'}], 'measures': [{'field': 'vavg', 'agg': 'avg'}],
                                         'filters': [{'field': 'point', 'op': '=', 'value': 'Spindle/Temp'}, {'field': 'hour', 'op': 'last_days', 'value': 7}]}, 'line')):
        c.execute(rt.insert().values(name=name, dataset=ds, config=cfg, chart=chart, owner='admin', shared_roles=['*'], source='eam', remark='设备运维演示报表',
                                     created_at=t, updated_at=t))


def _prints(c):
    tpl_sign = ('<div style="border:2px solid #333;padding:12px;width:320px;font-family:sans-serif">'
                '<h3 style="margin:0 0 8px">{{name}}</h3><div>编号：<b>{{code}}</b></div><div>类型：{{ttype__label}}　套号：{{set_no}}</div>'
                '<div>权属：{{owner}}　授权编号：{{auth_no}}</div><div>寿命：{{shots}} / {{life_shots}}</div><div>存放：{{location}}</div>'
                '<div style="margin-top:8px;font-size:12px;color:#666">{{company}} · {{today}}</div></div>')
    tpl_life = ('<h2>模具寿命记录表</h2><table border="1" cellspacing="0" cellpadding="6" style="border-collapse:collapse;width:100%">'
                '<tr><td>模具编号</td><td>{{code}}</td><td>名称</td><td>{{name}}</td></tr><tr><td>设计寿命</td><td>{{life_shots}}</td><td>已生产</td><td>{{shots}}</td></tr>'
                '<tr><td>保养周期</td><td>{{maint_every}}</td><td>上次保养模次</td><td>{{last_maint_shots}}</td></tr><tr><td>权属</td><td>{{owner}}</td><td>客户授权编号</td><td>{{auth_no}}</td></tr>'
                '<tr><td>寿命档位</td><td>{{life_level__label}}</td><td>打印日期</td><td>{{today}}</td></tr></table>'
                '<p style="margin-top:24px">确认人：__________　　日期：__________</p>')
    for name, html, dflt in (('模具标识牌', tpl_sign, True), ('模具寿命记录表', tpl_life, False)):
        db.insert(c, 'print_template', {'entity': 'tooling', 'name': name, 'paper': 'A4', 'orientation': 'portrait', 'html': html, 'is_default': dflt, 'status': 'active'})
