"""主数据中心演示数据（只在演示库、只写一次；名字都是虚构的）：班制 / 工厂日历 / 节假日（2026 年中国、越南法定假日）/ 休息日 / 日历例外、组织树 / 岗位 /
成本中心、工作中心、库区、仓库属性、制造 BOM（V1 生效 + V2 草稿）、替代方案、标准工时、检具 / 刀具类型分类、载具、客户 / 供应商分类与注册信息、
客商统一与疑似重复、项目、银行账户、汇率、分发订阅、交叉引用、值映射、质量规则、文件型 ERP 对接（从 ERP 同步）。"""
import json
import os
from datetime import date, timedelta

from .. import db
from ..db import clock
from ..schema import TABLES

PUB = {'md_status': 'published', 'md_source': 'manual', 'md_version': 1}


def _id(c, entity, code):
    r = db.get(c, entity, code=code)
    return r['id'] if r else None


def _ins(c, entity, row, key='code'):
    r = db.get(c, entity, **{key: row[key]})
    if r:
        return r['id']
    return db.insert(c, entity, {**PUB, **row} if 'md_status' in TABLES[entity].c and 'md_status' not in row else row, raw=True)


def _uscc(p17):
    from .refdata import USCC_CHARS, USCC_W
    t = sum(USCC_CHARS.index(ch) * w for ch, w in zip(p17, USCC_W))
    return p17 + USCC_CHARS[(31 - t % 31) % 31]


def _mst(p9):
    from .refdata import VN_MST_W
    while True:
        t = sum(int(ch) * w for ch, w in zip(p9, VN_MST_W))
        k = 10 - t % 11
        if k != 10:
            return p9 + str(k % 10)
        p9 = str(int(p9) + 1).zfill(9)


def run(c):
    from . import calendar as CAL, common as CM, material as MA
    today = clock.now().date()
    cn, vn = _id(c, 'country', 'CN'), _id(c, 'country', 'VN')
    # ── 班次 / 班制 / 节假日 / 日历 ──
    for s in db.rows(c, 'shift'):
        a, b, h = CAL.shift_minutes(s)
        db.update(c, 'shift', s['id'], {'hours': h, 'cross_day': b > 1440, 'stype': {'A': 'day', 'B': 'middle', 'C': 'night'}.get(s['code'], 'other'), 'shift_group': '三班制',
                                        **PUB}, raw=True)
    p3 = _ins(c, 'shift_pattern', {'code': 'SP-3X8', 'name': '三班倒（每天三班）', 'shift_group': '三班制', 'mode': 'three', 'sequence': 'A+B+C', 'cycle_days': 1, 'teams': 1,
                                   'handover': '07:00,15:00,23:00', 'midnight': 'start', 'scope': 'plant', 'rest_rule': '按工厂日历休息'})
    _ins(c, 'shift_pattern', {'code': 'SP-4-3', 'name': '四班三运转', 'shift_group': '三班制', 'mode': 'four_three', 'sequence': 'A,A,B,B,C,C,R,R', 'cycle_days': 8, 'teams': 4,
                              'anchor': date(2026, 1, 5), 'handover': '07:00,15:00,23:00', 'midnight': 'start', 'scope': 'team', 'rest_rule': '每个班组两早两中两夜再休两天'})
    pday = _ins(c, 'shift_pattern', {'code': 'SP-DAY', 'name': '常白班', 'shift_group': '白班', 'mode': 'fixed', 'sequence': 'A', 'cycle_days': 1, 'teams': 1, 'handover': '07:00',
                                     'midnight': 'start', 'scope': 'workshop'})
    CN26 = [('CN26-01', '元旦', '2026-01-01', '2026-01-03', 'holiday'), ('CN26-01W', '元旦调休上班', '2026-01-04', '2026-01-04', 'workday'),
            ('CN26-02', '春节', '2026-02-15', '2026-02-23', 'holiday'), ('CN26-02W1', '春节调休上班', '2026-02-14', '2026-02-14', 'workday'),
            ('CN26-02W2', '春节调休上班', '2026-02-28', '2026-02-28', 'workday'), ('CN26-04', '清明节', '2026-04-04', '2026-04-06', 'holiday'),
            ('CN26-05', '劳动节', '2026-05-01', '2026-05-05', 'holiday'), ('CN26-05W', '劳动节调休上班', '2026-05-09', '2026-05-09', 'workday'),
            ('CN26-06', '端午节', '2026-06-19', '2026-06-21', 'holiday'), ('CN26-09', '中秋节', '2026-09-25', '2026-09-27', 'holiday'),
            ('CN26-10', '国庆节', '2026-10-01', '2026-10-07', 'holiday'), ('CN26-10W1', '国庆节调休上班', '2026-09-20', '2026-09-20', 'workday'),
            ('CN26-10W2', '国庆节调休上班', '2026-10-10', '2026-10-10', 'workday'), ('CN27-01', '元旦', '2027-01-01', '2027-01-01', 'holiday')]
    VN26 = [('VN26-01', '越南元旦', '2026-01-01', '2026-01-01', 'holiday'), ('VN26-TET', '越南春节（Tết）', '2026-02-16', '2026-02-20', 'holiday'),
            ('VN26-HUNG', '雄王忌日', '2026-04-26', '2026-04-26', 'holiday'), ('VN26-0430', '南方解放日', '2026-04-30', '2026-04-30', 'holiday'),
            ('VN26-0501', '越南劳动节', '2026-05-01', '2026-05-01', 'holiday'), ('VN26-0902', '越南国庆节', '2026-09-01', '2026-09-02', 'holiday'),
            ('VN27-01', '越南元旦', '2027-01-01', '2027-01-01', 'holiday')]
    for rows, country in ((CN26, cn), (VN26, vn)):
        for code, name, a, b, kind in rows:
            da, dbb = date.fromisoformat(a), date.fromisoformat(b)
            _ins(c, 'holiday', {'code': code, 'name': name, 'country': country, 'start': da, 'end': dbb, 'days': (dbb - da).days + 1, 'kind': kind, 'year': da.year})
    cal = _ins(c, 'factory_calendar', {'code': 'CAL-GR', 'name': '铸造厂工厂日历', 'shift_group': '三班制', 'workdays': '1,2,3,4,5,6', 'halfdays': '', 'pattern': p3,
                                       'ot_rule': '工作日每天最多加班 3 小时，周日最多 8 小时', 'ot_max_day': 3, 'maint_window': 'M1 08:00-12:00',
                                       'holiday_country': cn, 'is_default': False})       # 挂在工厂上；不设为默认日历（没指定对象的排班 / 公式仍按原规则）
    _ins(c, 'factory_calendar', {'code': 'CAL-VN', 'name': '越南工厂日历', 'shift_group': '白班', 'workdays': '1,2,3,4,5,6', 'halfdays': '6', 'half_hours': 4, 'pattern': pday,
                                 'holiday_country': vn, 'is_default': False})
    nxt_sat = today + timedelta(days=(5 - today.weekday()) % 7 or 7)
    _ins(c, 'calendar_dayoff', {'code': 'DO-SAT2', 'name': '隔周六轮休', 'calendar': cal, 'start': nxt_sat, 'cycle': '2week', 'remark': '每两周休一个周六'})
    _ins(c, 'calendar_dayoff', {'code': 'DO-MAINT', 'name': '月度设备保养日', 'calendar': cal, 'start': date(today.year, today.month, 1) + timedelta(days=14), 'cycle': 'month',
                                'remark': '每月 15 日全厂保养'})
    plant = db.get(c, 'plant', code='GR')
    if plant:
        db.update(c, 'plant', plant['id'], {'calendar': cal, 'country': cn, 'timezone': _id(c, 'time_zone', 'Asia/Shanghai'), 'en_name': 'Steering Housing Foundry',
                                            'ptype': 'prod', 'erp_code': '1000', 'erp_tax': 'J1', **PUB}, raw=True)
    wsm, wsf, lmach = db.get(c, 'workshop', code='WS-M'), db.get(c, 'workshop', code='WS-F'), db.get(c, 'line', code='L-MACH')
    y_end = date(today.year, 12, 28)
    if wsm:
        ex = _ins(c, 'calendar_exception', {'code': 'EX-WSM-YE', 'name': '机加车间年底检修', 'level': 'workshop', 'workshop': wsm['id'], 'inherit': cal, 'pattern': p3})
        db.insert(c, 'calendar_exception_day', {'exception': ex, 'start': y_end, 'end': y_end + timedelta(days=2), 'etype': 'off', 'note': '年底设备大修'}, raw=True)
        db.insert(c, 'calendar_exception_day', {'exception': ex, 'start': today + timedelta(days=9), 'etype': 'maint', 'window': '08:00-12:00', 'note': '加工中心精度校验'}, raw=True)
        CAL.refresh_exception(c, ex)
    if lmach:
        ex = _ins(c, 'calendar_exception', {'code': 'EX-LMACH-OT', 'name': '机加区赶单加班', 'level': 'line', 'line': lmach['id']})
        sun = today + timedelta(days=(6 - today.weekday()) % 7 or 7)
        db.insert(c, 'calendar_exception_day', {'exception': ex, 'start': sun, 'etype': 'shift', 'shifts': 'A,B', 'note': '周日两班赶交期'}, raw=True)
        db.insert(c, 'calendar_exception_day', {'exception': ex, 'start': sun + timedelta(days=7), 'etype': 'work', 'hours': 8, 'note': '周日白班加班'}, raw=True)
        CAL.refresh_exception(c, ex)
    if wsf:
        ex = _ins(c, 'calendar_exception', {'code': 'EX-WSF-2S', 'name': '铸造车间限电改两班', 'level': 'workshop', 'workshop': wsf['id']})
        db.insert(c, 'calendar_exception_day', {'exception': ex, 'start': today + timedelta(days=3), 'end': today + timedelta(days=5), 'etype': 'shift', 'shifts': 'A,B',
                                                'note': '错峰用电'}, raw=True)
        CAL.refresh_exception(c, ex)
    # ── 组织 / 岗位 / 成本中心 ──
    g = _ins(c, 'org_unit', {'code': 'ORG-G', 'name': '某装备集团', 'otype': 'group', 'en_name': 'Demo Equipment Group', 'sort': 1})
    lg = _ins(c, 'org_unit', {'code': 'ORG-L1', 'name': '某转向器壳体铸造有限公司', 'otype': 'legal', 'parent': g, 'tax_no': _uscc('91410700MA4K00001'), 'legal_rep': '周明',
                              'reg_address': '河南省新乡市示范园区 1 号', 'company_type': '有限责任公司', 'acct_type': 'independent', 'erp_code': '1000', 'currency': 'CNY',
                              'f_purchase': True, 'f_sales': True, 'sort': 2})
    lv = _ins(c, 'org_unit', {'code': 'ORG-L2', 'name': '某壳体（越南）有限公司', 'otype': 'legal', 'parent': g, 'tax_no': _mst('230012345'), 'legal_rep': 'Nguyễn Văn An',
                              'reg_address': 'KCN Quế Võ, Bắc Ninh', 'company_type': '有限责任公司', 'acct_type': 'independent', 'erp_code': '2000', 'currency': 'VND', 'sort': 3})
    pl = _ins(c, 'org_unit', {'code': 'ORG-P1', 'name': '铸造厂', 'otype': 'plant', 'parent': lg, 'plant': plant['id'] if plant else None, 'f_prod': True, 'f_stock': True,
                              'f_plan': True, 'area': 26000, 'site': '一号、二号厂房', 'sort': 4})
    depts = {}
    for code, name, flags in (('ORG-PROD', '生产部', ('f_prod', 'f_plan')), ('ORG-QA', '质量部', ('f_qc',)), ('ORG-EQ', '设备部', ('f_equip',)),
                              ('ORG-WH', '仓储部', ('f_stock',)), ('ORG-PUR', '采购部', ('f_purchase', 'f_outsource')), ('ORG-SAL', '销售部', ('f_sales',)),
                              ('ORG-TECH', '技术部', ('f_rd',))):
        depts[code] = _ins(c, 'org_unit', {'code': code, 'name': name, 'otype': 'dept', 'parent': pl, **{f: True for f in flags}, 'sort': 10 + len(depts)})
    _ins(c, 'org_unit', {'code': 'ORG-P2', 'name': '越南装配厂', 'otype': 'plant', 'parent': lv, 'f_prod': True, 'sort': 30})
    ccs = {}
    for code, name, typ, org in (('CC-F', '铸造车间成本中心', 'prod', 'ORG-PROD'), ('CC-M', '机加车间成本中心', 'prod', 'ORG-PROD'), ('CC-Q', '质量成本中心', 'aux', 'ORG-QA'),
                                 ('CC-ADM', '管理费用成本中心', 'mgmt', None)):
        ccs[code] = _ins(c, 'cost_center', {'code': code, 'name': name, 'ctype': typ, 'org': depts.get(org) or lg})
    db.update(c, 'org_unit', depts['ORG-PROD'], {'cost_center': ccs['CC-F']}, raw=True)
    db.update(c, 'org_unit', depts['ORG-QA'], {'cost_center': ccs['CC-Q']}, raw=True)
    from . import org as OG
    for oid in [g, lg, lv, pl] + list(depts.values()):
        OG._refresh_org(c, oid)
    posts = {}
    for code, name, fam, grade, dept, role, up in (('JP-SUP', '车间主任', 'mgmt', 'M2', 'ORG-PROD', 'manager', None), ('JP-LEAD', '班组长', 'prod', 'P3', 'ORG-PROD', 'leader', 'JP-SUP'),
                                                   ('JP-OP', '操作工', 'prod', 'P1', 'ORG-PROD', 'operator', 'JP-LEAD'), ('JP-PLAN', '计划员', 'mgmt', 'P2', 'ORG-PROD', 'planner', 'JP-SUP'),
                                                   ('JP-QC', '质检员', 'qa', 'P2', 'ORG-QA', 'qc', None), ('JP-MT', '设备员', 'tech', 'P2', 'ORG-EQ', 'maint', None),
                                                   ('JP-WH', '仓管员', 'support', 'P1', 'ORG-WH', 'warehouse', None), ('JP-ENG', '工艺工程师', 'tech', 'P3', 'ORG-TECH', 'engineer', None)):
        posts[code] = _ins(c, 'job_post', {'code': code, 'name': name, 'family': fam, 'grade': grade, 'dept': depts[dept], 'role': role, 'reports_to': posts.get(up),
                                           'company': '某转向器壳体铸造有限公司', 'sort': len(posts) + 1})
    KEY = [('班长', 'JP-LEAD'), ('计划', 'JP-PLAN'), ('质检', 'JP-QC'), ('设备', 'JP-MT'), ('维修', 'JP-MT'), ('仓', 'JP-WH'), ('工艺', 'JP-ENG'), ('主任', 'JP-SUP')]
    for i, e in enumerate(db.rows(c, 'employee', order=TABLES['employee'].c.id)):
        jp = next((p for k, p in KEY if k in (e.get('post') or '')), 'JP-OP')
        org_ = {'JP-QC': 'ORG-QA', 'JP-MT': 'ORG-EQ', 'JP-WH': 'ORG-WH', 'JP-ENG': 'ORG-TECH'}.get(jp, 'ORG-PROD')
        vals = {'job_post': posts[jp], 'org': depts[org_], 'ptype': 'formal' if i % 7 else 'contract', 'hire_date': date(2020 + i % 6, 1 + i % 12, 1 + i % 27),
                'card_no': f'C{10000 + i}', **PUB}
        u = db.get(c, 'sys_user', employee=e['id'])
        vals['login_user'] = u['username'] if u else ''
        vals['sync_status'] = 'ok' if u else 'none'
        db.update(c, 'employee', e['id'], vals, raw=True)
    last = db.rows(c, 'employee', order=TABLES['employee'].c.id.desc(), limit=1)
    if last:
        db.update(c, 'employee', last[0]['id'], {'leave_date': today - timedelta(days=5), 'org': None}, raw=True)
    for t in db.rows(c, 'team'):
        db.update(c, 'team', t['id'], {'workshop': wsf['id'] if wsf else None, 'plant': plant['id'] if plant else None, 'dept': depts['ORG-PROD'], 'pattern': p3,
                                       'members_n': CM.count(c, 'employee', TABLES['employee'].c.team == t['id']), **PUB}, raw=True)
    # ── 工作中心 / 仓库 / 库区 ──
    wcs = {}
    for code, name, ws, typ, cap, par, lines in (('WC-MELT', '熔炼中心', wsf, 'machine', 3.0, 2, ('L-MELT',)), ('WC-MOLD', '造型浇注中心', wsf, 'line', 120, 1, ('L-MOLD',)),
                                                 ('WC-CLEAN', '清理中心', wsf, 'cell', 80, 1, ('L-CLEAN',)), ('WC-CNC', '机加中心', wsm, 'machine', 6, 4, ('L-MACH',)),
                                                 ('WC-INSP', '检测中心', wsm, 'labor', 30, 1, ('L-INSP',))):
        if not ws:
            continue
        wid = _ins(c, 'work_center', {'code': code, 'name': name, 'workshop': ws['id'], 'plant': plant['id'] if plant else None, 'wctype': typ, 'capacity': cap,
                                      'cap_unit': 't/h' if code == 'WC-MELT' else '件/h', 'parallel': par, 'util_pct': 85, 'calendar': cal, 'pattern': p3,
                                      'cost_center': ccs['CC-F'] if ws is wsf else ccs['CC-M'], 'proc_cat': '铸造' if ws is wsf else '机加'})
        wcs[code] = wid
        for lc in lines:
            ln = db.get(c, 'line', code=lc)
            if ln:
                for w in db.rows(c, 'workstation', line=ln['id']):
                    db.update(c, 'workstation', w['id'], {'work_center': wid}, raw=True)
                    if w.get('equipment'):
                        db.update(c, 'equipment', w['equipment'], {'work_center': wid}, raw=True)
    for st in db.rows(c, 'route_step'):
        grp = st.get('station_group') or ''
        w = db.get(c, 'workstation', group=grp) or db.get(c, 'workstation', code=grp) or db.get(c, 'workstation', code='WS-' + grp)
        if w and w.get('work_center'):
            db.update(c, 'route_step', st['id'], {'work_center': w['work_center']}, raw=True)
    keepers = [e['id'] for e in db.rows(c, 'employee', job_post=posts['JP-WH'])] or [None]
    for w in db.rows(c, 'warehouse'):
        db.update(c, 'warehouse', w['id'], {'inv_org': plant['id'] if plant else None, 'keeper': keepers[0], 'kind': 'line' if w['wtype'] == 'wip' else 'physical',
                                            'erp_code': None if w['code'] == 'W-AUX' else w['code'].replace('W-', 'WH'), 'loc_mgmt': True, 'allow_neg': True, **PUB}, raw=True)
    _ins(c, 'warehouse', {'code': 'W-OS', 'name': '委外加工虚仓', 'wtype': 'blank', 'kind': 'consign', 'consigned': True, 'inv_org': plant['id'] if plant else None,
                          'erp_code': 'WH-OS', 'loc_mgmt': False, 'allow_neg': True})
    areas = {}
    for code, name, wh, typ, restrict in (('SA-RAW-A', '原材料存储区', 'W-RAW', 'store', False), ('SA-FG-A', '成品存储区', 'W-FG', 'store', False),
                                          ('SA-FG-QC', '成品待检区', 'W-FG', 'qc', True), ('SA-FG-HOLD', '成品隔离区', 'W-FG', 'hold', True), ('SA-LINE', '机加线边区', 'W-LINE', 'line', False)):
        wid = _id(c, 'warehouse', wh)
        if wid:
            areas[code] = _ins(c, 'storage_area', {'code': code, 'name': name, 'warehouse': wid, 'atype': typ, 'mix_lot': typ != 'qc', 'restrict_out': restrict})
    for loc in db.rows(c, 'location'):
        w = db.get(c, 'warehouse', loc['warehouse']) if loc.get('warehouse') else None
        area = {'W-RAW': 'SA-RAW-A', 'W-FG': 'SA-FG-A', 'W-LINE': 'SA-LINE'}.get((w or {}).get('code'))
        db.update(c, 'location', loc['id'], {'area': areas.get(area), 'ltype': 'shelf', **PUB}, raw=True)
    if areas.get('SA-FG-QC'):
        from .facility import _gen_locs
        _gen_locs(c, db.get(c, 'storage_area', areas['SA-FG-QC']), {'pattern': 'QC-{r}-{c:02}', 'rows': 2, 'cols': 4, 'levels': 1, 'capacity': 40}, None)
    # ── 物料 / 分类 / BOM / 替代 / 标准工时 ──
    pc = _ins(c, 'material_category', {'code': 'PC-STEER', 'name': '转向系统壳体', 'kind': 'product', 'level': 1, 'sort': 50, 'scope': '销售分析', 'enabled': True})
    _ins(c, 'material_category', {'code': 'PC-STEER-HV', 'name': '重卡转向器壳体', 'kind': 'product', 'parent': pc, 'level': 2, 'sort': 51, 'scope': '销售分析', 'enabled': True})
    hs = _id(c, 'hs_code', '8708')
    for m in db.rows(c, 'material'):
        vals = {**PUB, 'erp_code': '10' + m['code'].replace('-', '')[:8], 'abc': 'A' if m['mtype'] == 'fg' else 'B' if m['mtype'] == 'semi' else 'C',
                'lot_ctrl': m['mtype'] in ('raw', 'semi', 'fg'), 'insp_mode': 'full' if m['mtype'] == 'fg' else 'sample', 'origin': cn, 'can_buy': m['mtype'] in ('raw', 'aux'),
                'can_sell': m['mtype'] == 'fg', 'can_make': m['mtype'] in ('fg', 'semi'), 'can_stock': True, 'attr': 'make' if m['mtype'] in ('fg', 'semi') else 'buy',
                'stock_unit': m.get('unit'), 'lifecycle': 'active'}
        if m['mtype'] == 'fg':
            vals.update(hs_code=hs, product_category=_id(c, 'material_category', 'PC-STEER-HV'), plan_strategy='mto', lot_rule='lfl', delivery_days=14, sales_unit=m.get('unit'))
        db.update(c, 'material', m['id'], vals, raw=True)
    r = MA._from_bom_c(c)
    sg = db.get(c, 'material', code='SGH-450')
    v1 = db.get(c, 'mbom', product=sg['id'], version='V1') if sg else None
    if v1:
        res = MA._copy(c, v1, {'version': 'V2'}, None)
        ln = db.rows(c, 'mbom_line', mbom=res['id'], order=TABLES['mbom_line'].c.seq)
        if ln:
            db.update(c, 'mbom_line', ln[0]['id'], {'qty': round((ln[0]['qty'] or 1) * 0.96, 4), 'loss_pct': 3}, raw=True)
        carb = db.get(c, 'material', code='CM-CARB')
        if carb:
            db.insert(c, 'mbom_line', {'mbom': res['id'], 'seq': 90, 'component': carb['id'], 'qty': 0.02, 'per_qty': 1, 'unit': carb.get('unit'), 'supply': 'backflush', 'backflush_at': 'report'},
                      raw=True)
        db.update(c, 'mbom', res['id'], {'lines_n': CM.count(c, 'mbom_line', TABLES['mbom_line'].c.mbom == res['id'])}, raw=True)
    pig, stl, ret = db.get(c, 'material', code='CM-PIG'), db.get(c, 'material', code='CM-STEEL'), db.get(c, 'material', code='CM-RET')
    if pig and stl:
        sp = _ins(c, 'sub_plan', {'code': 'SB-PIG', 'name': '生铁不足时用废钢 + 回炉料替代', 'main': pig['id'], 'strategy': 'priority', 'mode': 'partial', 'scope': 'all',
                                  'remark': '废钢增碳后按 1 : 1.05 替代'})
        db.insert(c, 'sub_plan_item', {'plan': sp, 'priority': 1, 'material': stl['id'], 'ratio': 1.05, 'prob_pct': 30, 'stype': 'ratio'}, raw=True)
        if ret:
            db.insert(c, 'sub_plan_item', {'plan': sp, 'priority': 2, 'material': ret['id'], 'ratio': 1.0, 'prob_pct': 20, 'stype': 'equal'}, raw=True)
        db.update(c, 'sub_plan', sp, {'items_n': CM.count(c, 'sub_plan_item', TABLES['sub_plan_item'].c.plan == sp)}, raw=True)
        for ln in db.rows(c, 'mbom_line', component=pig['id']):
            db.update(c, 'mbom_line', ln['id'], {'sub_plan': sp}, raw=True)
    MA.from_routes(c)
    if wcs.get('WC-CNC'):
        db.insert(c, 'std_time', {'code': 'ST-CNC-M1', 'name': 'SGH-450 粗精镗（测时）', 'material': sg['id'] if sg else None, 'work_center': wcs['WC-CNC'], 'setup_min': 25,
                                  'run_s': 410, 'base_qty': 1, 'change_min': 30, 'basis': 'piece', 'tsource': 'measured', 'allow_pct': 8, 'rating': 1.05, 'obs_n': 20,
                                  'measured_on': today - timedelta(days=12), 'measured_by': '工艺部', 'std_s': round(410 * 1.05 * 1.08, 3), **PUB}, raw=True)
    # ── 检具 / 刀具 / 载具 ──
    gc = {}
    for code, name, parent in (('GC-DIM', '尺寸量具', None), ('GC-CAL', '卡尺类', 'GC-DIM'), ('GC-IND', '指示表类', 'GC-DIM'), ('GC-THR', '螺纹量规', None), ('GC-CMM', '坐标测量', None)):
        gc[code] = _ins(c, 'gauge_category', {'code': code, 'name': name, 'parent': gc.get(parent), 'level': 2 if parent else 1, 'scope': '计量室'})
    gt = {}
    for code, name, cat, days, kw in (('GT-CAL', '数显卡尺', 'GC-CAL', 365, '卡尺'), ('GT-BORE', '内径百分表', 'GC-IND', 180, '百分表'), ('GT-THR', '螺纹塞规', 'GC-THR', 180, '塞规'),
                                      ('GT-CMM', '三坐标测量机', 'GC-CMM', 365, '三坐标')):
        gt[code] = _ins(c, 'gauge_type', {'code': code, 'name': name, 'category': gc[cat], 'cal_days': days, 'life_mode': 'cal', 'process': '检测', 'check_req': '使用前校零'})
        for g_ in db.rows(c, 'gauge'):
            if kw in (g_['name'] or ''):
                db.update(c, 'gauge', g_['id'], {'gauge_type': gt[code]}, raw=True)
    tc = {}
    for code, name in (('TC-MILL', '铣削刀具'), ('TC-HOLE', '孔加工刀具'), ('TC-THREAD', '螺纹刀具')):
        tc[code] = _ins(c, 'tool_category', {'code': code, 'name': name, 'level': 1, 'scope': '机加'})
    for code, name, cat, life, kw in (('TT-FACE', '面铣刀', 'TC-MILL', 800, '面铣'), ('TT-BORE', '镗刀', 'TC-HOLE', 500, '镗刀'), ('TT-DRILL', '钻头', 'TC-HOLE', 1200, '钻头'),
                                      ('TT-TAP', '丝锥', 'TC-THREAD', 600, '丝锥')):
        tid = _ins(c, 'tool_type', {'code': code, 'name': name, 'category': tc[cat], 'default_life': life, 'life_unit': '件', 'life_mode': 'count', 'process': '机加'})
        for t_ in db.rows(c, 'tool'):
            if kw in (t_['name'] or ''):
                db.update(c, 'tool', t_['id'], {'tool_type': tid}, raw=True)
    for code, carrier in (('BC-01', 'box'), ('BC-0101', 'box'), ('BC-02', 'rack')):
        bc = db.get(c, 'box_category', code=code)
        if bc:
            db.update(c, 'box_category', bc['id'], {'carrier': carrier, **PUB}, raw=True)
    bplt = _ins(c, 'box_category', {'code': 'BC-03', 'name': '托盘', 'carrier': 'pallet', 'level': 1, 'sort': 30, 'status': 'on'})
    _ins(c, 'box_category', {'code': 'BC-04', 'name': '周转车', 'carrier': 'cart', 'level': 1, 'sort': 40, 'status': 'on'})
    rack = db.get(c, 'box_type', code='BT-RACK')
    if rack:
        db.update(c, 'box_type', rack['id'], {'carrier': 'rack', 'capacity': 24, 'process': '机加', **PUB}, raw=True)
    tplt = _ins(c, 'box_type', {'code': 'BT-PLT', 'name': '1200×1000 川字托盘', 'category': bplt, 'carrier': 'pallet', 'size': '1200×1000×150', 'max_kg': 1000, 'capacity': 1000,
                                'coded': True, 'ledger': 'unit', 'status': 'on', 'life_mode': 'time', 'check_req': '每月检查破损'})
    for i in range(1, 4):
        _ins(c, 'box', {'code': f'PLT-{i:04d}', 'name': '川字托盘', 'btype': tplt, 'category': bplt, 'carrier': 'pallet', 'size': '1200×1000×150', 'max_kg': 1000, 'capacity': 1000,
                        'qty': 1, 'status': 'idle', 'location': '成品库', 'turnover': 'loop', 'ledger': 'normal'})
    for b in db.rows(c, 'box'):
        if not b.get('md_status'):
            db.update(c, 'box', b['id'], PUB, raw=True)
    # ── 客商 ──
    cats = {}
    for code, name, kind, parent, dim in (('PCC-OEM', '整车厂', 'customer', None, 'channel'), ('PCC-OEM-HT', '重卡整车厂', 'customer', 'PCC-OEM', 'industry'),
                                          ('PCC-AM', '售后市场', 'customer', None, 'channel'), ('PCS-RAW', '原材料供应商', 'supplier', None, 'category'),
                                          ('PCS-RAW-MET', '金属炉料', 'supplier', 'PCS-RAW', 'category'), ('PCS-AUX', '辅料供应商', 'supplier', None, 'category')):
        cats[code] = _ins(c, 'partner_category', {'code': code, 'name': name, 'kind': kind, 'parent': cats.get(parent), 'dim': dim, 'level': 2 if parent else 1,
                                                  'is_leaf': True, 'sort': len(cats) + 1, 'prefix': 'C' if kind == 'customer' else 'S'})
        if parent:
            db.update(c, 'partner_category', cats[parent], {'is_leaf': False}, raw=True)
    hn, ind = _id(c, 'admin_region', '410000'), _id(c, 'industry', 'C36')
    net60 = _id(c, 'pay_term', 'NET60')
    for i, cu in enumerate(db.rows(c, 'customer', order=TABLES['customer'].c.id)):
        db.update(c, 'customer', cu['id'], {'category_ref': cats['PCC-OEM-HT'], 'country': cn, 'reg_country': cn, 'region': hn, 'industry': ind, 'pay_term': net60,
                                            'tax_no': cu.get('tax_no') or _uscc(f'9141010{i + 1}MA0000{i + 1:03d}'), 'value_grade': 'AB'[i % 2], 'credit_rating': 'AA',
                                            'cert': 'certified', 'nature': '民营', 'size': 'large', **PUB}, raw=True)
    for i, su in enumerate(db.rows(c, 'supplier', order=TABLES['supplier'].c.id)):
        if su.get('category') not in ('raw', 'aux'):         # 委外等别的主题的演示供应商只补公共分组
            db.update(c, 'supplier', su['id'], PUB, raw=True)
            continue
        db.update(c, 'supplier', su['id'], {'category_ref': cats['PCS-RAW-MET'] if su.get('category') == 'raw' else cats['PCS-AUX'], 'country': cn, 'region': hn,
                                            'tax_no': su.get('tax_no') or _uscc(f'9141070{i + 1}MA1000{i + 1:03d}'), 'strategy': 'approved' if i else 'strategic',
                                            'pay_term': _id(c, 'pay_term', 'NET30'), **PUB}, raw=True)
    c1 = db.get(c, 'customer', code='C001')
    if c1:
        _ins(c, 'customer', {'code': 'C009', 'name': '北辰重型汽车股份有限公司', 'short_name': '北辰汽车（待合并）', 'contact': '采购部', 'phone': c1.get('phone'), 'country': cn,
                             'category_ref': cats['PCC-OEM-HT'], 'active': True, 'md_source': 'import', 'pay_type': 'net', 'terms_days': 60})
        _ins(c, 'supplier', {'code': 'S009', 'name': c1['name'], 'short_name': '北辰重卡（回收）', 'category': 'raw', 'tax_no': c1.get('tax_no'), 'country': cn,
                             'category_ref': cats['PCS-RAW-MET'], 'active': True, 'biz_roles': '废料回收', 'pay_type': 'net', 'terms_days': 30})
    # ── 项目 / 银行账户 / 汇率 ──
    mgr = db.rows(c, 'employee', job_post=posts['JP-ENG'], limit=1) or db.rows(c, 'employee', limit=1)
    _ins(c, 'project', {'code': 'PRJ-520', 'name': 'SGH-520 新品导入', 'ptype': 'npi', 'customer': c1['id'] if c1 else None, 'manager': mgr[0]['id'], 'stage': 'exec',
                        'start': today - timedelta(days=60), 'plan_end': today + timedelta(days=45), 'budget': 600000, 'obj_type': 'tooling', 'obj': 'MB-520-01'})
    _ins(c, 'project', {'code': 'PRJ-AUTO', 'name': '机加线自动化改造', 'ptype': 'capex', 'manager': mgr[0]['id'], 'stage': 'plan', 'start': today - timedelta(days=10),
                        'plan_end': today + timedelta(days=120), 'budget': 1500000, 'obj_type': 'equipment'})
    po = db.rows(c, 'purchase_order', limit=1)
    if po:
        db.update(c, 'purchase_order', po[0]['id'], {'project': _id(c, 'project', 'PRJ-520')}, raw=True)
    cny, usd, vnd, eur = (_id(c, 'currency', x) for x in ('CNY', 'USD', 'VND', 'EUR'))
    for no, name, org, bank, cur, typ, dflt in (('4100 0000 0000 0001 234', '某转向器壳体铸造有限公司', lg, 'ICBC', cny, 'basic', True),
                                                ('4100 0000 0000 0002 345', '某转向器壳体铸造有限公司', lg, 'BOC', usd, 'foreign', True),
                                                ('0011 0000 1234 567', '某壳体（越南）有限公司', lv, 'VCB', vnd, 'basic', True)):
        if not db.get(c, 'bank_account', account_no=no):
            bk = db.get(c, 'bank', code=bank)
            db.insert(c, 'bank_account', {'account_no': no, 'account_name': name, 'org': org, 'bank': bk['id'] if bk else None, 'currency': cur, 'atype': typ,
                                          'swift': (bk or {}).get('swift'), 'purpose': '货款收付', 'is_default': dflt, 'status': 'active', 'opened': date(2021, 3, 1)}, raw=True)
    for src, dst, rate, rtype in ((usd, cny, 7.12, 'M'), (eur, cny, 7.75, 'M'), (cny, vnd, 3480, 'M'), (usd, cny, 7.0, 'P'), (cny, usd, 0.1404, 'G')):
        if src and dst and not db.get(c, 'fx_rate', src=src, dst=dst, rtype=rtype):
            db.insert(c, 'fx_rate', {'rtype': rtype, 'rtype_desc': {'M': '记账 M', 'P': '计划 P', 'G': '本位币→集团币'}[rtype], 'src': src, 'dst': dst, 'rate': rate, 'quote': 'direct',
                                     'valid_from': date(today.year, today.month, 1), 'source': 'manual', 'remark': '演示汇率，不是实时牌价'}, raw=True)
    # ── 分发 / 交叉引用 / 值映射 ──
    _ins(c, 'mdm_subscription', {'code': 'SUB-ERP-MAT', 'domain': 'material', 'domain_label': '物料', 'subscriber': 'ERP', 'stype': 'erp', 'mode': 'push', 'external': True,
                                 'status': 'active', 'on_change': True})
    _ins(c, 'mdm_subscription', {'code': 'SUB-SAP-ORG', 'domain': 'org_unit', 'domain_label': '组织', 'subscriber': 'SAP', 'stype': 'erp', 'mode': 'manual', 'external': True,
                                 'status': 'active'})
    _ins(c, 'mdm_subscription', {'code': 'SUB-WMS-LOC', 'domain': 'location', 'domain_label': '库位', 'subscriber': 'WMS', 'stype': 'webhook', 'url': 'http://127.0.0.1:9/wms/hook',
                                 'mode': 'manual', 'external': True, 'status': 'active', 'secret': 'demo-secret'})
    for code, sap in (('SGH-450', '400000101'), ('SGH-520', '400000102'), ('CM-PIG', '100000201'), ('CM-STEEL', '100000202')):
        m = db.get(c, 'material', code=code)
        if m:
            from .dist import upsert_xref
            upsert_xref(c, 'material', m['id'], 'SAP', sap)
            upsert_xref(c, 'material', m['id'], 'Kingdee', '01.' + code)
    for code, name, mp in (('VM-UOM', '单位代码映射（SAP → 本系统）', {'PC': '件', 'ST': '件', 'KG': 'kg', 'TO': 't', 'SET': '套'}),
                           ('VM-MTYPE', '物料类型映射（SAP → 本系统）', {'ROH': 'raw', 'HALB': 'semi', 'FERT': 'fg', 'HIBE': 'aux'})):
        if not db.get(c, 'int_transform', code=code):
            db.insert(c, 'int_transform', {'code': code, 'name': name, 'kind': 'map', 'config': {'map': mp, 'default': ''}, 'description': '主数据中心 · 值映射'}, raw=True)
    # ── 设置 / 质量规则 / 文件型 ERP 对接 ──
    from . import settings as ST
    ST.set_value(c, 'create.approval', 'true', 'supplier')
    for code, name, ent, expr, dim, msg in (('DQ-MAT-SPEC', '物料规格必填', 'material', 'NOT(ISBLANK(spec))', 'complete', '物料没有规格型号'),
                                            ('DQ-CUS-TAX', '客户税号 18 位', 'customer', 'LEN(tax_no) = 18', 'valid', '客户税号不是 18 位统一社会信用代码'),
                                            ('DQ-SUP-CNT', '供应商国家必填', 'supplier', 'NOT(ISBLANK(country))', 'complete', '供应商没有国家 / 地区'),
                                            ('DQ-EMP-ORG', '人员所属组织必填', 'employee', 'NOT(ISBLANK(org))', 'consistent', '人员没有所属组织')):
        if not db.get(c, 'validation_rule', code=code):
            db.insert(c, 'validation_rule', {'code': code, 'name': name, 'purpose': 'quality', 'entity': ent, 'expression': expr, 'trigger': 'schedule', 'level': 'warn',
                                             'message': msg, 'status': 'active', 'dq_dim': dim, 'authority': '主数据中心', 'weight': 1, 'dq_target': 95}, raw=True)
    drop = os.path.join(db.DATA, 'erp_drop')
    os.makedirs(drop, exist_ok=True)
    if not db.get(c, 'int_connector', code='ERP-FILE'):
        cid = db.insert(c, 'int_connector', {'code': 'ERP-FILE', 'name': 'ERP 文件交换目录', 'ctype': 'file', 'config': {'dir': drop}, 'status': 'active'}, raw=True)
        for ent, pat in (('currency', 'currency*.json'), ('cost_center', 'cost_center*.json'), ('customer', 'customer*.json')):
            oid = db.insert(c, 'int_operation', {'connector': cid, 'code': f'OP-ERP-{ent}'.upper(), 'name': f'读 ERP {ent}', 'method': 'READ', 'path': pat}, raw=True)
            db.insert(c, 'int_job', {'code': f'JOB-ERP-{ent}'.upper(), 'name': f'ERP {ent} 导入', 'kind': 'import', 'entity': ent, 'connector': cid, 'operation': oid,
                                     'status': 'active', 'every_min': 0}, raw=True)
    with open(os.path.join(drop, 'cost_center-demo.json'), 'w', encoding='utf-8') as f:
        json.dump([{'code': 'CC-ADM', 'name': '管理费用成本中心', 'ctype': 'mgmt'}, {'code': 'CC-SAL', 'name': '销售费用成本中心', 'ctype': 'sales'}], f, ensure_ascii=False)
    CM.recount_all(c)


def after():
    """演示数据写完之后（各自的事务）：分发一批、对账、结构同步、查重、完整性检查、质量评分、一张待审批的供应商建档、几个已冻结 / 草稿的档案。"""
    from . import codes, dist, govern, org
    with db.engine.begin() as c:
        admin = db.get(c, 'sys_user', username='admin')
        user = {**admin, 'role_list': ['admin'], 'role': 'admin'} if admin else None
        mats = [m['id'] for m in db.rows(c, 'material')]
        dist.enqueue(c, 'material', mats, 'manual', user, force=True)
        locs = [x['id'] for x in db.rows(c, 'location', limit=3)]
        dist.enqueue(c, 'location', locs, 'manual', user, force=True)
        org.run_recon(c, user)
        org.push_structure(c, 'SAP', user)
        govern.scan(c, 'customer', user)
        govern.scan(c, 'supplier', user)
        for ent in ('material', 'customer', 'supplier', 'employee'):
            govern.run_check(c, ent, user)
        govern.quality(c, run=True)
        codes.sync_mes(c)
        if not db.get(c, 'tooling', code='MB-450-00'):     # 冻结演示用一副已退役的旧模板（别的主题的测试会借用在用的模具）
            db.insert(c, 'tooling', {'code': 'MB-450-00', 'name': 'SGH-450 旧模板（已退役）', 'ttype': 'pattern', 'shots': 50000, 'life_shots': 50000}, raw=True)
        for ent, code in (('material', 'CM-RET'), ('tooling', 'MB-450-00')):
            r = db.get(c, ent, code=code)
            if r:
                db.update(c, ent, r['id'], {'md_status': 'frozen'}, raw=True)
        loc = db.get(c, 'location', code='QC-2-04')
        if loc:
            db.update(c, 'location', loc['id'], {'md_status': 'draft'}, raw=True)
    dist.run_once()
    if user:          # 一张待提交的供应商草稿（供应商开了建档审批，点"提交审核"就进审批中心）。
        # 不在种子里直接提交：别的测试按"第一张待审批的流程单"取审批，预置一张待审批会抢到。
        with db.engine.begin() as c:
            row = db.get(c, 'supplier', code='S010')
            if not row:
                db.insert(c, 'supplier', {'code': 'S010', 'name': '某精密铸造辅料有限公司', 'short_name': '精铸辅料', 'category': 'aux', 'active': True,
                                          'md_status': 'draft', 'md_source': 'manual', 'md_version': 1, 'md_by': user.get('name')}, raw=True)
            govern.exception(c, 'sync', 'customer', None, 'C002 ← ERP', '演示：本地改过电话，ERP 也改了', {'incoming': {'phone': '0371-6000'}})
