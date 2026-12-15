"""基础平台补齐的预置和演示数据。
presets(c)：任何安装都写（只补缺的）——控制图系数（n = 2…10）、8 条判异规则。
run(c)：只在演示库、第一次（还没有产前准备项类型）——准备项类型 / 准备项、工艺段 + 工艺段策略、标签元素 / 规则 / 校验 / 类型 / 号码池 / 产品与客户标签、
原材料字段对照码 / 二维码规则 / 两个 LPN、异常类型 / 信息 / 通知单 / 手表、产品指定路线 / 工序岗位·工装·物料 / 自定义参数 / 待料区 / 软件版本、
职等、包装规格、SKU、不合并 / 加急物料、承运商、送货地点、责任归属、待检位置、保质期方案、红牌（制单中）、SPC 规格限 + 样本、货架、设备组，
并给已下达的演示工单带出需求、建产前准备确认单。演示数据只取库里已有的东西（第一种成品、它的工艺路线 / 工序、产线、客户），不写死编码。
"""
import logging
from datetime import timedelta

from .. import db
from ..i18n import _tr, seed_text
from ..schema import TABLES
from . import common as K, exc, flows, labels, misc, policy, prep, quality  # noqa: F401  （导入即登记动作和钩子，种子在建应用之前也可能跑）

log = logging.getLogger('mes.bp')
U = K.U


def _ins(c, ent, data):
    rid = db.insert(c, ent, data)
    for fn in K.ON_SAVE.get(ent, ()):
        fn(c, rid, U, 'create')
    return rid


def presets(c):
    policy.install()
    from ..mdm import settings
    settings.ensure_presets(c)
    for n, vals in quality.COEF.items():
        if not db.get(c, 'bp_spc_coef', n=n):
            db.insert(c, 'bp_spc_coef', {'n': n, **dict(zip(quality.COEF_COLS, vals))}, raw=True)
    for code, name, tpl, data, n, m, k in quality.RULES:
        if not db.get(c, 'bp_spc_rule', code=code):
            db.insert(c, 'bp_spc_rule', {'code': code, 'name': _tr(name), 'tpl': tpl, 'data': data, 'n': n, 'm': m, 'k': k, 'enabled': True}, raw=True)


def run(c):
    if db.rows(c, 'bp_prep_type', limit=1):
        return
    mt = TABLES['material']
    fg = next(iter(db.rows(c, 'material', mt.c.mtype == 'fg', order=mt.c.id, limit=1)), None)
    raw = db.rows(c, 'material', mt.c.mtype == 'raw', order=mt.c.id, limit=3)
    if not fg:
        return
    route = db.get(c, 'route', product=fg['id'], status='active') or next(iter(db.rows(c, 'route', limit=1)), None)
    steps = db.rows(c, 'route_step', route=route['id'], order=TABLES['route_step'].c.seq) if route else []
    procs = [s['process'] for s in steps] or [p['id'] for p in db.rows(c, 'process', limit=3)]
    line = next(iter(db.rows(c, 'line', limit=1)), None)
    ws = next(iter(db.rows(c, 'workshop', limit=1)), None)
    cust = next(iter(db.rows(c, 'customer', limit=1)), None)
    wh = next(iter(db.rows(c, 'warehouse', limit=1)), None)
    posts = db.rows(c, 'job_post', limit=3)
    ttypes = db.rows(c, 'tooling_type', limit=2)

    # 职等
    grades = {lv: _ins(c, 'bp_grade', {'code': f'G{lv}', 'name': _tr(n), 'level': lv}) for lv, n in ((1, '初级'), (2, '中级'), (3, '高级'), (4, '技师'), (5, '高级技师'))}

    # 工艺段 + 工序归属
    phases = {}
    for i, (code, n, pt) in enumerate((('PH-CAST', '铸造段', 'process'), ('PH-MACH', '机加段', 'process'), ('PH-QC', '检验包装段', 'pack'))):
        phases[code] = _ins(c, 'bp_phase', {'code': code, 'name': _tr(n), 'ptype': pt, 'res': 'line', 'sort': i + 1})
    for p in db.rows(c, 'process'):
        ph = {'melting': 'PH-CAST', 'treatment': 'PH-CAST', 'molding': 'PH-CAST', 'cooling': 'PH-CAST', 'cleaning': 'PH-CAST', 'machining': 'PH-MACH', 'deburr': 'PH-MACH',
              'inspection': 'PH-QC', 'storage': 'PH-QC'}.get(p['ptype'])
        if ph:
            db.update(c, 'process', p['id'], {'bp_phase': phases[ph]}, raw=True)
    policy.fill_phase(c, phases['PH-MACH'])
    pp = db.get(c, 'bp_phase_param', phase=phases['PH-MACH'], key='prod.prep_gate')
    if pp:
        db.update(c, 'bp_phase_param', pp['id'], {'value': 'warn'}, raw=True)

    # 产前准备
    ty = {k: _ins(c, 'bp_prep_type', {'code': k, 'name': _tr(n), 'role': r, 'sort': i}) for i, (k, n, r) in enumerate(
        (('PT-MAT', '物料', 'warehouse'), ('PT-TOOL', '工装 / 模具', 'maint'), ('PT-DOC', '技术文件', 'engineer'), ('PT-PEOPLE', '人员', 'leader'),
         ('PT-EQ', '设备', 'maint'), ('PT-QC', '质量', 'qc')))}
    for i, (code, n, t, auto, req, content) in enumerate((
            ('PI-01', '物料齐套', 'PT-MAT', 'kitting', True, '按用料清单领料到线边，缺料要有预计到料时间'),
            ('PI-02', '工艺路线生效', 'PT-DOC', 'route', True, '工单的工艺路线是生效版本'),
            ('PI-03', '作业指导书已发布', 'PT-DOC', 'esop', True, '工位能看到这个产品的作业指导书'),
            ('PI-04', '工装需求已指定', 'PT-TOOL', 'tooling', False, '工单带出了产品工序工装，模具 / 夹具已到位'),
            ('PI-05', '人员已排班并具备资质', 'PT-PEOPLE', 'post', True, '岗位人数满足工单人员需求'),
            ('PI-06', '设备点检完成', 'PT-EQ', 'equipment', True, '产线设备没有未完维修单，当班点检已做'),
            ('PI-07', '首件检具已校准', 'PT-QC', 'none', True, '首件要用的量检具在校准有效期内'),
            ('PI-08', '标签类型已指定', 'PT-QC', 'label', False, '工单带出了产品 / 客户标签类型'))):
        _ins(c, 'bp_prep_item', {'code': code, 'name': _tr(n), 'ptype': ty[t], 'auto': auto, 'required': req, 'content': _tr(content), 'seq': (i + 1) * 10, 'freq': 'wo'})

    # 产出品标签
    el = {k: _ins(c, 'bp_lb_element', {'code': k, 'name': _tr(n), 'etype': et, 'source': src, 'expr': ex}) for k, n, et, src, ex in (
        ('E-PROD', '产品编码', 'field', 'material.code', None), ('E-LINE', '产线编码', 'field', 'line.code', None), ('E-WO', '工单号', 'field', 'work_order.code', None),
        ('E-PLANT', '工厂代码', 'fixed', None, 'ZZ'))}
    conv = _ins(c, 'bp_lb_convert', {'code': 'CV-LINE', 'name': _tr('产线编码转一位码'), 'element': el['E-LINE']})
    if line:
        _ins(c, 'bp_lb_convert_line', {'convert': conv, 'seq': 1, 'from_val': line['code'], 'to_val': 'A'})
    r_sn = _ins(c, 'bp_lb_rule', {'code': 'LR-SN', 'name': _tr('产品序列号'), 'scope': 'product', 'fixed_len': 0})
    for seq, seg in enumerate(({'seg': 'element', 'element': el['E-PLANT']}, {'seg': 'element', 'element': el['E-PROD'], 'cut_start': -3, 'cut_len': 3},
                               {'seg': 'date', 'date_fmt': 'YYMMDD'}, {'seg': 'serial', 'serial_len': 4, 'radix': '10', 'serial_start': 1, 'serial_step': 1,
                                                                    'serial_by_prefix': True}), 1):
        _ins(c, 'bp_lb_rule_seg', {'rule': r_sn, 'seq': seq * 10, **seg})
    r_box = _ins(c, 'bp_lb_rule', {'code': 'LR-BOX', 'name': _tr('包装箱号'), 'scope': 'pack', 'fixed_len': 0})
    for seq, seg in enumerate(({'seg': 'fixed', 'value': 'BX'}, {'seg': 'date', 'date_fmt': 'YMD'}, {'seg': 'serial', 'serial_len': 4, 'radix': '36', 'serial_start': 1,
                                                                                                  'serial_step': 1, 'serial_by_prefix': True}), 1):
        _ins(c, 'bp_lb_rule_seg', {'rule': r_box, 'seq': seq * 10, **seg})
    r_lpn = _ins(c, 'bp_lb_rule', {'code': 'LR-LPN', 'name': _tr('原材料 LPN'), 'scope': 'raw', 'fixed_len': 0})
    for seq, seg in enumerate(({'seg': 'fixed', 'value': 'R'}, {'seg': 'date', 'date_fmt': 'YYMMDD'}, {'seg': 'serial', 'serial_len': 5, 'radix': '10', 'serial_start': 1,
                                                                                                         'serial_step': 1, 'serial_by_prefix': True}), 1):
        _ins(c, 'bp_lb_rule_seg', {'rule': r_lpn, 'seq': seq * 10, **seg})
    chk = _ins(c, 'bp_lb_check', {'code': 'LC-SN', 'name': _tr('产品序列号校验'), 'prefix': 'ZZ', 'length': 15, 'regex': r'ZZ.{3}\d{10}'})
    spb = _ins(c, 'bp_lb_spcl', {'code': 'SP-BOX', 'name': _tr('箱标')})
    _ins(c, 'bp_lb_spcl', {'code': 'SP-PLT', 'name': _tr('栈板标')})
    t_sn = _ins(c, 'bp_lb_type', {'code': 'LT-SN', 'name': _tr('产品序列号标签'), 'use': 'sn', 'gen': 'rule', 'rule': r_sn, 'check': chk, 'std_qty': 1})
    t_box = _ins(c, 'bp_lb_type', {'code': 'LT-BOX', 'name': _tr('包装箱标签'), 'use': 'box', 'spcl': spb, 'gen': 'rule', 'rule': r_box, 'std_qty': 20})
    pool = _ins(c, 'bp_lb_pool', {'code': 'NP-CUST', 'name': _tr('客户提供序列号'), 'customer': cust['id'] if cust else None})
    from ..crud import ACTIONS
    ACTIONS[('bp_lb_pool', 'import_nos')](c, db.get(c, 'bp_lb_pool', pool), {'prefix': 'CN', 'start': 1, 'count': 50, 'width': 6}, U)
    t_cust = _ins(c, 'bp_lb_type', {'code': 'LT-CSN', 'name': _tr('客户序列号标签'), 'use': 'sn', 'gen': 'pool', 'pool': pool, 'std_qty': 1})
    db.update(c, 'bp_phase', phases['PH-QC'], {'lb_type': t_box}, raw=True)
    _ins(c, 'bp_prod_label', {'product': fg['id'], 'seq': 10, 'use': 'sn', 'lb_type': t_sn, 'std_qty': 1, 'process': procs[-1] if procs else None})
    _ins(c, 'bp_prod_label', {'product': fg['id'], 'seq': 20, 'use': 'box', 'lb_type': t_box, 'std_qty': 20})
    if cust:
        _ins(c, 'bp_cust_label', {'customer': cust['id'], 'product': fg['id'], 'seq': 10, 'use': 'sn', 'lb_type': t_cust, 'std_qty': 1})

    # 原材料：字段对照码 + 二维码规则 + LPN
    mp = _ins(c, 'bp_rm_map', {'code': 'FM-STD', 'name': _tr('通用标识符对照'), 'kind': 'supplier'})
    for i, (k, f) in enumerate((('P', 'material'), ('1P', 'sup_part'), ('Q', 'qty'), ('1T', 'lot'), ('9D', 'dc'), ('V', 'supplier'), ('K', 'po'), ('S', 'lpn')), 1):
        _ins(c, 'bp_rm_map_line', {'map': mp, 'seq': i * 10, 'key': k, 'field': f})
    m0 = raw[0] if raw else fg
    q1 = _ins(c, 'bp_rm_qr', {'code': 'QR-KEY', 'name': _tr('标识符格式（P / Q / 1T …）'), 'fmt': 'keyed', 'sep': ';', 'map': mp, 'gen_lpn': True, 'lpn_kind': 'detail',
                              'lpn_rule': r_lpn, 'sample': f"P{m0['code']};Q500;1T{K.today().strftime('%y%m%d')}A;9D{K.today().strftime('%y%W')};KPO-001"})
    q2 = _ins(c, 'bp_rm_qr', {'code': 'QR-CSV', 'name': _tr('逗号分隔（物料,批次,数量,日期）'), 'fmt': 'delimited', 'sep': ',', 'date_fmt': 'YYYYMMDD', 'gen_lpn': True,
                              'lpn_kind': 'detail', 'lpn_rule': r_lpn, 'sample': f"{m0['code']},L{K.today().strftime('%y%m%d')}01,200,{K.today().strftime('%Y%m%d')}"})
    for i, f in enumerate(('material', 'lot', 'qty', 'mfg_date'), 1):
        _ins(c, 'bp_rm_qr_seg', {'qr': q2, 'seq': i * 10, 'field': f, 'pos': i})
    for q in (q1, q2):
        r = db.get(c, 'bp_rm_qr', q)
        labels.register_lpn(c, r, labels.parse(c, q, r['sample']), U)
    labels.batch_simple(c, 5, None, 'simple', U)

    # 异常维护
    et = {}
    for code, n, cat, rep, resp, close in (('EX-EQ', '设备异常', 'equipment', True, 10, 120), ('EX-QC', '质量异常', 'quality', False, 15, 240),
                                           ('EX-MAT', '物料异常', 'material', False, 15, 60), ('EX-SAFE', '安全异常', 'safety', False, 5, 60)):
        et[code] = _ins(c, 'bp_exc_type', {'code': code, 'name': _tr(n), 'category': cat, 'mode': 'andon', 'sign': 'click', 'resp_min': resp, 'close_min': close,
                                           'auto_repair': rep, 'auto_fai': code == 'EX-EQ'})
        for i, (st, roles) in enumerate((('trigger', 'leader'), ('pre_close', 'leader'), ('close', 'manager' if code == 'EX-SAFE' else 'leader')), 1):
            _ins(c, 'bp_exc_notify', {'etype': et[code], 'seq': i * 10, 'stage': st, 'roles': roles})
    infos = {}
    for code, n, t, src, lv in (('EI-001', '设备故障停机', 'EX-EQ', 'device', 1), ('EI-002', '模具 / 夹具损坏', 'EX-EQ', 'manual', 1), ('EI-101', '首件不合格', 'EX-QC', 'quality', 2),
                                ('EI-102', '过程检验超差', 'EX-QC', 'quality', 1), ('EI-201', '线边缺料', 'EX-MAT', 'manual', 1), ('EI-202', '来料不良', 'EX-MAT', 'quality', 1),
                                ('EI-301', '安全隐患', 'EX-SAFE', 'manual', 2)):
        infos[code] = _ins(c, 'bp_exc_info', {'code': code, 'name': _tr(n), 'etype': et[t], 'source': src, 'level': lv, 'auto_on': 'none'})
    nd = _ins(c, 'bp_notice_doc', {'exc_info': infos['EI-201'], 'level': 1, 'title': _tr('线边缺料：请仓库补料'), 'content': _tr('A 线 2 号工位缺铝锭，预计 30 分钟停线'),
                                   'line': line['id'] if line else None, 'material': m0['id'], 'roles': 'warehouse,leader'})
    from ..crud import ACTIONS as A
    A[('bp_notice_doc', 'send')](c, db.get(c, 'bp_notice_doc', nd), {}, U)
    _ins(c, 'bp_notice_doc', {'exc_info': infos['EI-101'], 'level': 2, 'title': _tr('首件不合格：暂停量产'), 'content': _tr('孔径超上限 0.02，等待工艺确认'),
                              'roles': 'qc,engineer', 'ref_type': 'first_article'})
    emp = next(iter(db.rows(c, 'employee', limit=1)), None)
    _ins(c, 'bp_watch', {'imei': '861234567890123', 'name': _tr('班长手表 1'), 'brand': 'Generic', 'employee': emp['id'] if emp else None})

    # 工艺扩展
    if route:
        _ins(c, 'bp_route_assign', {'product': fg['id'], 'route': route['id'], 'line': line['id'] if line else None, 'workshop': ws['id'] if ws else None, 'is_default': True})
    for i, pid in enumerate(procs[:4], 1):
        if posts:
            _ins(c, 'bp_op_post', {'product': fg['id'], 'route': route['id'] if route else None, 'seq': i * 10, 'process': pid, 'post': posts[(i - 1) % len(posts)]['id'],
                                   'grade': grades[2], 'headcount': 1 + (i % 2)})
            if route:
                _ins(c, 'bp_route_post', {'route': route['id'], 'seq': i * 10, 'process': pid, 'post': posts[(i - 1) % len(posts)]['id'], 'grade': grades[1], 'headcount': 1})
        if ttypes and i <= 2:
            _ins(c, 'bp_op_tool', {'product': fg['id'], 'route': route['id'] if route else None, 'seq': i * 10, 'process': pid, 'tooling_type': ttypes[(i - 1) % len(ttypes)]['id'],
                                   'main': True, 'qty': 1})
        if raw and i == 1:
            for j, m in enumerate(raw[:2], 1):
                _ins(c, 'bp_op_mat', {'product': fg['id'], 'route': route['id'] if route else None, 'seq': j * 10, 'process': pid, 'material': m['id'], 'main': True,
                                      'qty': 1, 'per_qty': 1})
    for w in db.rows(c, 'workstation', limit=4):
        if w.get('process'):
            _ins(c, 'bp_proc_station', {'process': w['process'], 'workstation': w['id'], 'priority': 1})
    for code, n, dt, std, unit, lo, hi in (('TP-POUR', '浇注温度', 'number', '1380–1420', '℃', 1380, 1420), ('TP-RPM', '主轴转速', 'number', '≤ 8000', 'rpm', None, 8000),
                                           ('TP-TORQ', '拧紧扭矩', 'number', '25 ± 2', 'N·m', 23, 27), ('TP-COOL', '冷却液类型', 'enum', '', '', None, None)):
        _ins(c, 'bp_param_def', {'code': code, 'name': _tr(n), 'dtype': dt, 'std': std, 'unit': unit, 'lo': lo, 'hi': hi, 'options': _tr('乳化液,合成液') if dt == 'enum' else None})
    for code, n in (('WA-01', '机加线待料区'), ('WA-02', '装配线待料区')):
        _ins(c, 'bp_wait_area', {'code': code, 'name': _tr(n), 'workshop': ws['id'] if ws else None, 'line': line['id'] if line else None})
    _ins(c, 'bp_soft_ver', {'product': fg['id'], 'soft_code': 'CMM-PRG', 'version': 'V2.1', 'status': 'active', 'valid_from': K.today() - timedelta(days=30),
                            'file_name': f"{fg['code']}_cmm_v21.prg", 'checksum': '9F3A21C7', 'process': procs[-1] if procs else None})

    # 物料 / 供需
    sp = _ins(c, 'bp_spec', {'code': 'PK-BOX', 'name': _tr('箱装（20 件 / 箱，40 箱 / 托）')})
    _ins(c, 'bp_spec_line', {'spec': sp, 'unit': _tr('箱'), 'pack_qty': 20, 'store_limit': 40, 'is_default': True})
    _ins(c, 'bp_spec_line', {'spec': sp, 'unit': _tr('托'), 'pack_qty': 800, 'store_limit': 2, 'is_default': False})
    db.update(c, 'material', fg['id'], {'bp_spec': sp}, raw=True)
    st = _ins(c, 'bp_sku_type', {'code': 'SK-GRD', 'name': _tr('分档'), 'special': 'grade', 'source': 'receipt'})
    for v in ('A', 'B', 'C'):
        _ins(c, 'bp_sku_value', {'stype': st, 'value': v, 'name': _tr('{v} 档', v=v)})
    sku = _ins(c, 'bp_sku', {'code': f"{m0['code']}-A", 'name': seed_text('{m} A 档').format(m=m0['name']), 'material': m0['id'], 'is_default': True})
    _ins(c, 'bp_sku_attr', {'sku': sku, 'stype': st, 'value': 'A'})
    if len(raw) > 1:
        _ins(c, 'bp_nomerge', {'material': raw[1]['id'], 'reason': _tr('按炉号 / 批次专用，不和别的工单合并备料')})
    _ins(c, 'bp_urgent', {'material': m0['id'], 'po': 'PO-DEMO-01', 'need_by': K.today() + timedelta(days=2), 'reason': _tr('客户插单，来料优先检验入库'), 'by': _tr('计划员')})
    for code, n, ph in (('TC-SF', '顺丰速运', '95338'), ('TC-DB', '德邦物流', '95353')):
        _ins(c, 'bp_carrier', {'code': code, 'name': _tr(n), 'phone': ph})
    for code, n, dock in (('DL-01', '原材料仓收货口', 'D1'), ('DL-02', '辅料仓收货口', 'D2')):
        _ins(c, 'bp_dn_loc', {'code': code, 'name': _tr(n), 'warehouse': wh['id'] if wh else None, 'dock': dock, 'hours': '08:00-17:00'})

    # 品质维护
    for code, n, k in (('RA-SUP', '供应商责任', 'supplier'), ('RA-PRC', '制程责任', 'process'), ('RA-DSN', '设计责任', 'design'), ('RA-EQ', '设备责任', 'equipment'),
                       ('RA-OP', '人员操作', 'people'), ('RA-LOG', '物流搬运', 'logistics')):
        _ins(c, 'bp_resp', {'code': code, 'name': _tr(n), 'kind': k})
    for code, n, k in (('IL-IQC', '来料待检区', 'iqc'), ('IL-FQC', '成品待检区', 'fqc'), ('IL-RET', '退料待检区', 'return')):
        _ins(c, 'bp_insp_loc', {'code': code, 'name': _tr(n), 'kind': k, 'warehouse': wh['id'] if wh else None})
    sl = _ins(c, 'bp_shelf_life', {'code': 'SL-180', 'name': _tr('180 天（可复检两次）'), 'days': 180, 'warn_days': 30, 'max_recheck': 2})
    _ins(c, 'bp_shelf_life_step', {'plan': sl, 'times': 1, 'extend_days': 90})
    _ins(c, 'bp_shelf_life_step', {'plan': sl, 'times': 2, 'extend_days': 30})
    _ins(c, 'bp_shelf_life', {'code': 'SL-365', 'name': _tr('一年（不可复检）'), 'days': 365, 'warn_days': 60, 'max_recheck': 0})
    rc = _ins(c, 'bp_red_card', {'name': _tr('来料硬度偏高，暂停使用'), 'material': m0['id'], 'rtype': 'lot', 'reason': _tr('供应商通知该批次热处理异常')})
    _ins(c, 'bp_red_card_item', {'card': rc, 'kind': 'lot', 'value': 'L-DEMO-RED'})

    # SPC
    ch = next((i['char'] for i in db.rows(c, 'insp_item') if i.get('char') and i.get('lo') is not None and i.get('hi') is not None), None)
    it = db.get(c, 'insp_item', char=ch) if ch else None
    spec = _ins(c, 'bp_spc_spec', {'scope': 'material', 'char': ch or 'BORE_DIA', 'item_name': (it or {}).get('name') or _tr('孔径'), 'material': fg['id'],
                                   'usl': (it or {}).get('hi') or 50.02, 'lsl': (it or {}).get('lo') or 49.98, 'sl': round((((it or {}).get('hi') or 50.02) + ((it or {}).get('lo') or 49.98)) / 2, 4),
                                   'n': 5, 'groups': 25, 'unit': (it or {}).get('unit') or 'mm'})
    sp_row = db.get(c, 'bp_spc_spec', spec)
    mid, half = sp_row['sl'], (sp_row['usl'] - sp_row['lsl']) / 2
    import random
    rnd = random.Random(7)
    for i in range(12):
        vals = [round(mid + rnd.gauss(0, half / 5), 4) for _ in range(5)]
        _ins(c, 'bp_spc_sample', {'kind': 'var', 'spec': spec, 'material': fg['id'], 'values': ','.join(str(v) for v in vals), 'time': K.now() - timedelta(hours=12 - i)})
    _ins(c, 'bp_spc_spec', {'scope': 'item', 'char': 'SURF_DEFECT', 'item_name': _tr('表面缺陷'), 'process': procs[-1] if procs else None, 'spec_type': 'upper', 'usl': 0.02, 'n': 50})

    # 仓储 / 设备
    if wh:
        rk = _ins(c, 'bp_rack', {'code': 'RK-A01', 'name': _tr('A 区 1 号货架'), 'warehouse': wh['id'], 'rtype': 'shelf', 'layers': 3, 'cols': 4})
        from ..crud import ACTIONS as A2
        A2[('bp_rack', 'gen_locs')](c, db.get(c, 'bp_rack', rk), {}, U)
    eqs = db.rows(c, 'equipment', limit=3)
    if eqs:
        g = _ins(c, 'bp_dev_group', {'code': 'DG-CNC', 'name': _tr('加工中心组'), 'line': eqs[0].get('line')})
        for e in eqs:
            _ins(c, 'bp_dev_group_item', {'group': g, 'equipment': e['id']})

    # 已下达的演示工单：带出需求 + 产前准备确认单
    wt = TABLES['work_order']
    for wo in db.rows(c, 'work_order', wt.c.status.in_(('released', 'in_progress')), order=wt.c.id, limit=6):
        prep.requirements(c, wo, U)
        prep.generate(c, wo, U)
        sh = prep.sheet_of(c, wo['id'])
        if sh:
            prep.auto_check(c, sh['id'], U)
    log.info('bp demo seeded')
