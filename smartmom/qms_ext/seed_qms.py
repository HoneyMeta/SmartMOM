"""质量体系的标准预置（任何安装都可以在「质量体系 › 仪表板」或 POST /api/qms/presets 装入，已有的不覆盖）和演示数据（只在演示库、只补一次）。"""
from datetime import timedelta

import sqlalchemy as sa

from .. import db
from ..i18n import _tr
from ..db import clock
from ..schema import TABLES


def _ensure(c, entity, row, key='code'):
    r = db.get(c, entity, **{key: row[key]})
    if r:
        return r['id'], False
    return db.insert(c, entity, row, raw=True), True


def _many(c, entity, rows, key='code'):
    n = 0
    ids = {}
    for row in rows:
        rid, new = _ensure(c, entity, row, key)
        ids[row[key]] = rid
        n += new
    return ids, n


# ───────────────────────── 标准预置 ─────────────────────────
INSP_TYPES = [('IQC', '来料检验', 'IQC', '采购收货', 'qc', '每批', '来料检验台', 'Ac/Re 判定', 'block', 'deny'),
              ('IPQC', '过程巡检', 'IPQC', '工单开工 / 定时', 'qc', '每 2 小时', '巡检 PDA', '全项合格', 'hold', 'deny'),
              ('PQC', '过程检验', 'PQC', '工序完工', 'operator', '每批', '工位终端', '全项合格', 'block', 'deny'),
              ('FQC', '成品检验', 'FQC', '完工入库', 'qc', '每批', '成品检验台', 'Ac/Re 判定', 'block', 'deny'),
              ('OQC', '出货检验', 'OQC', '出货通知', 'qc', '每批', '出货检验台', 'Ac/Re 判定', 'block', 'customer'),
              ('SQC', '供应商检验', 'SQC', '供方出货报告', 'supplier', '每批', '供应商门户', '报告审核', 'none', 'allow'),
              ('FAI', '首件检验', 'FAI', '开工 / 换型 / 维修后', 'qc', '首件', '首检台', '全项合格', 'block', 'deny'),
              ('RQC', '退料检验', 'RQC', '生产退料 / 客户退货', 'qc', '每批', '退料检验台', '全项合格', 'hold', 'allow')]
PLANS = [('SP-AQL10-II', 'AQL 1.0 一般水平 II', 'aql', '1.0', 'II', None, None, 'IQC'), ('SP-AQL065-II', 'AQL 0.65 一般水平 II', 'aql', '0.65', 'II', None, None, 'IQC'),
         ('SP-AQL25-II', 'AQL 2.5 一般水平 II（外观）', 'aql', '2.5', 'II', None, None, 'IQC'), ('SP-AQL10-S3', 'AQL 1.0 特殊水平 S-3（破坏性试验）', 'aql', '1.0', 'S-3', None, None, 'IQC'),
         ('SP-C0', '零接收（C=0，关键特性）', 'c0', '0.65', 'II', None, None, 'OQC'), ('SP-FIX5', '固定 5 件', 'fixed', '1.0', 'II', 5, None, 'IPQC'),
         ('SP-PCT10', '按批量 10%（5–50 件）', 'percent', '1.0', 'II', None, 10, 'FQC')]
SEVERITY = [('CR', '致命 Critical', 'critical', '安全特性不合格、可能导致召回或违反法规', 10, 'reject', 'mandatory', '8D', 1, 30, 'manager', '#c0392b', 10, None),
            ('BATCH', '批量不良', None, '同一单不合格数量 ≥ 50', 5, 'review', 'mandatory', '8D', 0, 7, 'manager', '#e67e22', 15, [{'f': 'qty', 'op': '>=', 'v': 50}]),
            ('MA', '严重 Major', 'major', '影响装配或功能，客户可感知', 3, 'review', 'suggested', '5Why', 3, 7, 'manager', '#e67e22', 20, None),
            ('MI', '轻微 Minor', 'minor', '外观等轻微缺陷，不影响使用', 1, 'record', 'no', '', 5, 7, 'qc', '#f1c40f', 30, None)]
DISPOSALS = [('RW', '返工/返修', '在厂内返工后复检', 'rework', 'internal', False, False, True, 10), ('SC', '报废', '不能返修的报废处理', 'scrap', 'internal', False, False, True, 20),
             ('CON', '让步接收', '偏离规格但不影响使用，经会签批准后接收', 'concession', 'internal', True, False, False, 30),
             ('RT', '拒收/退货', '来料不合格退回供应商', 'return', 'supplier', False, True, True, 40),
             ('DG', '降级使用', '改作次级用途', 'downgrade', 'internal', True, False, True, 50), ('SORT', '挑选', '100% 挑选，合格品放行', 'sort', 'internal', False, False, True, 60)]
CATEGORIES = [('QC-01', '尺寸', '超差', '孔径超差、壁厚不足', 'IATF 16949 8.6'), ('QC-02', '外观', '表面缺陷', '划伤、磕碰、锈蚀', 'IATF 16949 8.6'),
              ('QC-03', '材料', '理化性能', '硬度、金相不合格', 'IATF 16949 8.6.2'), ('QC-04', '铸造', '内部缺陷', '气孔、缩松、夹渣', 'IATF 16949 8.7'),
              ('QC-05', '装配', '功能', '泄漏、异响', 'IATF 16949 8.6.2'), ('QC-06', '标识', '包装标识', '标签错误、混料', 'IATF 16949 8.5.2')]
NPI = [('NPI-1', '项目策划', 'p1', '项目管理', '项目部', '客户需求、RFQ、可行性', '项目计划、设计目标、初始 BOM', 'G1 立项', 30, '可行性评审通过、项目计划批准'),
       ('NPI-2', '产品设计', 'p2', '研发', '技术部', '设计输入、DFMEA 模板', 'DFMEA、图纸、样件控制计划', 'G2 设计冻结', 60, '设计评审通过、DFMEA 高风险项有措施'),
       ('NPI-3', '过程设计', 'p3', '工艺', '工艺部', '图纸、过程流程', 'PFMEA、试生产控制计划、作业指导书', 'G3 过程冻结', 60, 'PFMEA / 控制计划一致、MSA 计划'),
       ('NPI-4', '产品和过程确认', 'p4', '质量', '质量部', '试生产', 'PPAP、Run@Rate、初始能力研究', 'G4 PPAP 批准', 45, 'PPAP 批准、Ppk ≥ 1.67'),
       ('NPI-5', '量产与反馈', 'p5', '质量', '质量部', '量产数据', '经验教训、持续改进', 'G5 项目关闭', 90, '量产 90 天无重大客诉')]
FOURM = [('4M-01', 'man', '关键岗位人员变更', 'medium', 'yes', False, False, False, False, '人员资质确认后上岗'),
         ('4M-02', 'machine', '设备更换 / 大修', 'high', 'yes', True, True, True, True, '设备验收 + 首件 + 能力研究'),
         ('4M-03', 'machine', '模具 / 工装维修更换', 'medium', 'yes', True, True, False, False, '首件全尺寸'),
         ('4M-04', 'material', '供应商变更', 'high', 'yes', True, True, True, True, '供应商准入审核、PPAP'),
         ('4M-05', 'material', '材料牌号变更', 'high', 'yes', True, True, True, True, '材料试验报告'),
         ('4M-06', 'method', '工艺参数变更', 'medium', 'safety', True, False, False, True, '工艺窗口验证'),
         ('4M-07', 'method', '工艺路线 / 工序顺序变更', 'high', 'yes', True, True, True, True, 'PFMEA / 控制计划更新'),
         ('4M-08', 'measure', '检具 / 量具变更', 'low', 'no', False, False, False, False, 'MSA'),
         ('4M-09', 'env', '生产场地变更', 'high', 'yes', True, True, True, True, '客户批准')]
SAMPLE_TYPES = [('ST-LIM', '限度样', 6, 3, 'approve', 'extend', 'IATF 16949 8.6.4'), ('ST-STD', '标准样', 12, 3, 'approve', 'extend', '企业标准'),
                ('ST-CUST', '客户封样', 12, 5, 'approve', 'return', '客户要求'), ('ST-FAI', '首件留样', 0, 1, 'produce', 'destroy', '首件管理规定'),
                ('ST-PPAP', 'PPAP 样件', 0, 15, 'approve', 'archive', 'AIAG PPAP 第 4 版'), ('ST-NG', '不良留样 / NG 样', 0, 1, 'receive', 'destroy', '不合格品控制程序'),
                ('ST-SHIP', '出货留样', 0, 2, 'ship', 'destroy', '出货检验规程')]
METRICS = [('IQC_PASS', '来料批合格率', '%', 'ratio', 'higher', 'qms', 'iqc_pass'), ('FPY', '一次合格率', '%', 'ratio', 'higher', 'qms', 'fpy'),
           ('CUST_PPM', '客户 PPM', 'PPM', 'ppm', 'lower', 'qms', 'customer_ppm'), ('CUST_COMPLAINT', '客诉次数', '次', 'count', 'lower', 'qms', 'complaint_count'),
           ('CAPA_ONTIME', '8D 及时率', '%', 'ratio', 'higher', 'qms', 'capa_ontime'), ('SUP_PPM', '来料 PPM', 'PPM', 'ppm', 'lower', 'qms', 'supplier_ppm'),
           ('OTD', '准时交付率', '%', 'ratio', 'higher', 'qms', 'otd'), ('SCRAP', '报废率', '%', 'ratio', 'lower', 'qms', 'scrap_rate'),
           ('COPQ', '质量损失金额', '元', 'amount', 'lower', 'qms', 'copq_amount'), ('AUDIT_SCORE', '客户稽核得分', '分', 'score', 'higher', 'portal', None),
           ('GQI', '客户质量指数 GQI', '分', 'score', 'higher', 'portal', None)]
RECORDS = [('RC-INSP', '检验记录', 'electronic', 3, 'create', '系统（检验记录）', '质量部', '按检验单号 / 批次查询', 'delete', 'insp_record'),
           ('RC-8D', '8D / 纠正措施记录', 'electronic', 15, 'close', '系统（8D 报告）', '质量部', '按编号 / 客户查询', 'archive', 'report_8d'),
           ('RC-CAL', '量具校准记录', 'both', 5, 'create', '计量室档案柜 + 系统', '质量部', '按量具编号查询', 'shred', 'gauge_cal'),
           ('RC-TRN', '培训记录', 'electronic', 3, 'create', '系统（培训记录）', '人事部', '按员工查询', 'delete', 'training_record'),
           ('RC-AUD', '内审记录', 'both', 3, 'close', '体系办档案柜', '体系办', '按审核编号查询', 'shred', 'qms_audit'),
           ('RC-PPAP', 'PPAP 文件', 'both', 15, 'eol', '技术档案室', '技术部', '按零件号查询', 'archive', None)]
TIMING = [('TR-STRAT', '战略客户投诉', 'complaint', [{'f': 'customer_grade', 'op': '=', 'v': 'strategic'}], 90, 'qc,manager', 'inbox', 12,
           [{'after_h': 24, 'to': 'manager'}, {'after_h': 72, 'to': 'admin'}], 1, 5, 20, 45),
          ('TR-CUST-MAJ', '客户抱怨（严重）', 'complaint', [{'f': 'severity', 'op': 'in', 'v': ['major', 'critical']}], 80, 'qc', 'inbox', 24,
           [{'after_h': 48, 'to': 'manager'}], 1, 7, 30, 60),
          ('TR-CUST', '客户抱怨（一般）', 'complaint', [], 50, 'qc', 'inbox', 48, [{'after_h': 96, 'to': 'manager'}], 2, 10, 30, 60),
          ('TR-NCR-CR', '厂内不合格（致命 / 严重）', 'ncr', [{'f': 'severity', 'op': 'in', 'v': ['critical', 'major']}], 70, 'qc', 'inbox', 24, [{'after_h': 72, 'to': 'manager'}], 1, 7, 30, 45),
          ('TR-NCR', '厂内不合格', 'ncr', [], 10, 'qc', 'inbox', 48, [], 3, 14, 45, 60),
          ('TR-AUDIT', '审核发现', 'audit', [], 10, 'qc', 'inbox', 72, [], 7, 15, 30, 60),
          ('TR-SUP', '来料异常', 'supplier', [], 10, 'qc', 'inbox', 24, [{'after_h': 72, 'to': 'manager'}], 2, 7, 30, 60)]
ROUTES = [('CR-CRIT', '致命缺陷直判拒收', [{'f': 'severity', 'op': '=', 'v': 'critical'}], 100, True, [], 'none', True),
          ('CR-SAFE', '安全特性让步', [{'f': 'char_class', 'op': '=', 'v': 'safety'}], 90, True, ['dev', 'mfg', 'qa', 'manager'], 'approve', False),
          ('CR-STRAT', '战略客户产品', [{'f': 'customer_grade', 'op': '=', 'v': 'strategic'}], 80, False, ['dev', 'qa', 'sales'], 'approve', False),
          ('CR-URG', '紧急放行', [{'f': 'biz', 'op': '=', 'v': 'urgent'}], 70, False, ['pc', 'qa', 'manager'], 'notify', False),
          ('CR-SURF', '表面处理偏离', [{'f': 'content', 'op': '=', 'v': 'surface'}], 60, False, ['mfg', 'qa'], 'none', False),
          ('CR-DIM', '尺寸偏离', [{'f': 'content', 'op': '=', 'v': 'dimension'}], 50, False, ['dev', 'mfg', 'qa'], 'none', False),
          ('CR-RAW', '原材料让步', [{'f': 'product_class', 'op': '=', 'v': 'raw'}], 40, False, ['qa', 'pc'], 'none', False),
          ('CR-DEF', '默认路由', [], 10, False, ['mfg', 'qa'], 'none', False)]
ALERTS = [('AL-IQC', '来料批合格率低于 95%', 'iqc_pass', 'lt', 95, 30, 'qc', 24, 'manager'), ('AL-NCR', '一周不合格品超过 20 张', 'ncr_count', 'gt', 20, 7, 'qc', 24, 'manager'),
          ('AL-PPM', '客户 PPM 超过 100', 'customer_ppm', 'gt', 100, 90, 'qc,manager', 48, 'admin'), ('AL-8D', '有超期未关闭的 8D', 'capa_overdue', 'gt', 0, 30, 'qc', 24, 'manager')]
METHODS = [('M-CAL', '卡尺测量', 'measure', '0.02 mm', '外形尺寸', '卡尺'), ('M-CMM', '三坐标测量', 'measure', '0.002 mm', '全尺寸 / 首件', '三坐标'),
           ('M-VIS', '目视检验', 'visual', '—', '外观（对照限度样）', ''), ('M-HRD', '布氏硬度', 'lab', '±3 HBW', '材料硬度', '硬度计'),
           ('M-LEAK', '气密试验', 'function', '0.1 cc/min', '壳体泄漏', '气密检测仪'), ('M-XRAY', 'X 光探伤', 'ndt', '—', '内部气孔 / 缩松', 'X 光机')]
BASES = [('GB/T 2828.1-2012', '计数抽样检验程序 第 1 部分：按接收质量限检索的逐批检验抽样计划', 'national', '国家市场监督管理总局', '2012-11-05', '2012'),
         ('ISO 2859-1:1999', 'Sampling procedures for inspection by attributes — Part 1', 'international', 'ISO', '1999-11-15', '1999'),
         ('IATF 16949:2016', '汽车生产件及相关服务件组织的质量管理体系要求', 'international', 'IATF', '2016-10-01', '2016'),
         ('GB/T 1348-2019', '球墨铸铁件', 'national', '国家市场监督管理总局', '2019-08-30', '2019'),
         ('Q/HM 0301-2026', '壳体类铸件检验规范', 'enterprise', '质量部', '2026-01-10', 'A')]


# AIAG PPAP 第 4 版 18 个要素：(代码, 名称, 各等级要求 1–5；S 提交 / R 保存备查)
PPAP_ELEMENTS = [
    ('E01', '设计记录', 'RSSSR'), ('E02', '工程变更文件', 'RSSSR'), ('E03', '顾客工程批准', 'RRSSR'), ('E04', '设计 FMEA', 'RRSSR'),
    ('E05', '过程流程图', 'RRSSR'), ('E06', '过程 FMEA', 'RRSSR'), ('E07', '控制计划', 'RRSSR'), ('E08', '测量系统分析（MSA）', 'RRSSR'),
    ('E09', '全尺寸测量结果', 'RSSSR'), ('E10', '材料 / 性能试验结果', 'RSSSR'), ('E11', '初始过程研究（Cpk / Ppk）', 'RRSSR'),
    ('E12', '合格实验室文件', 'RSSSR'), ('E13', '外观批准报告（AAR）', 'SSSSR'), ('E14', '生产件样品', 'RSSSR'), ('E15', '标准样品', 'RRRRR'),
    ('E16', '检查辅具', 'RRRRR'), ('E17', '顾客特殊要求符合记录', 'RRSSR'), ('E18', '零件提交保证书（PSW）', 'SSSSR')]


def presets(c) -> dict:
    from ..schema_qms_ext import EXT  # noqa: F401
    made = {}
    _, made['insp_basis'] = _many(c, 'insp_basis', [{'code': a, 'name': b, 'btype': t, 'publisher': p, 'publish_date': db.parse_dt(d).date(), 'version': v, 'status': 'valid'}
                                                    for a, b, t, p, d, v in BASES])
    basis = {r['code']: r['id'] for r in db.rows(c, 'insp_basis')}
    _, made['insp_method'] = _many(c, 'insp_method', [{'code': a, 'name': b, 'mtype': t, 'precision': p, 'scenario': s, 'gauge_type': g, 'status': 'active',
                                                       'basis': basis.get('Q/HM 0301-2026')} for a, b, t, p, s, g in METHODS])
    plans, made['sampling_plan'] = _many(c, 'sampling_plan', [{'code': a, 'name': b, 'stype': t, 'aql': q, 'level': lv, 'fixed_n': fx, 'percent': pc, 'min_n': 5 if pc else None,
                                                               'max_n': 50 if pc else None, 'ac': 0 if t in ('fixed', 'percent') else None, 'module': mod, 'standard': 'GB/T 2828.1-2012',
                                                               'switching': t == 'aql', 'status': 'active'} for a, b, t, q, lv, fx, pc, mod in PLANS])
    plan_of = {'IQC': plans.get('SP-AQL10-II'), 'FQC': plans.get('SP-PCT10'), 'OQC': plans.get('SP-AQL065-II'), 'IPQC': plans.get('SP-FIX5'), 'RQC': plans.get('SP-AQL10-II')}
    _, made['insp_type'] = _many(c, 'insp_type', [{'code': a, 'name': b, 'stage': st, 'driver': dr, 'executor': ex, 'freq': fq, 'sampling_plan': plan_of.get(a), 'workbench': wb,
                                                   'judge_rule': jr, 'release': rl, 'urgent': ur, 'version': 'V1', 'preset': True, 'status': 'active'}
                                                  for a, b, st, dr, ex, fq, wb, jr, rl, ur in INSP_TYPES])
    _, made['severity_rule'] = _many(c, 'severity_rule', [{'code': a, 'name': b, 'defect_sev': ds, 'rule': ru, 'weight': w, 'handling': h, 'capa': cp, 'method': m, 'escalate_n': en,
                                                           'escalate_days': ed, 'escalate_to': et, 'color': col, 'seq': seq, 'conditions': cond}
                                                          for a, b, ds, ru, w, h, cp, m, en, ed, et, col, seq, cond in SEVERITY])
    _, made['disposal_method'] = _many(c, 'disposal_method', [{'code': a, 'name': b, 'desc': d, 'disp': dp, 'dclass': dc, 'need_approval': na, 'capa': cp, 'cost': co, 'seq': s}
                                                              for a, b, d, dp, dc, na, cp, co, s in DISPOSALS])
    _, made['issue_category'] = _many(c, 'issue_category', [{'code': a, 'level1': b, 'level2': l2, 'defects': d, 'clause': cl, 'status': 'active'} for a, b, l2, d, cl in CATEGORIES])
    _, made['npi_stage'] = _many(c, 'npi_stage', [{'code': a, 'name': b, 'phase': ph, 'function': f, 'dept': dp, 'inputs': i, 'outputs': o, 'gate': g, 'days': d, 'criteria': cr,
                                                   'seq': (k + 1) * 10, 'status': 'active'} for k, (a, b, ph, f, dp, i, o, g, d, cr) in enumerate(NPI)])
    lv_names = {'1': '仅提交 PSW', '2': 'PSW + 样件 + 部分数据', '3': 'PSW + 样件 + 全部数据', '4': 'PSW + 客户规定的要求', '5': 'PSW + 样件 + 全部数据（现场评审）'}
    scen = {'1': '外观件、低风险零件', '2': '一般零件', '3': '默认等级（新零件、工程变更）', '4': '按客户特殊要求', '5': '安全件、客户现场评审'}
    made['ppap_level_cfg'] = 0
    for k, lv in enumerate('12345'):
        if db.get(c, 'ppap_level_cfg', level=lv):
            continue
        db.insert(c, 'ppap_level_cfg', {'level': lv, 'name': lv_names[lv], 'scenario': scen[lv], 'content': '、'.join(f'{e[0]} {e[1]}' for e in PPAP_ELEMENTS if e[2][k] == 'S'),
                                        'sample': '生产件样品' if lv in '235' else '不要求', 'retention': '全部要素保存备查', 'review': '工程变更、停产 12 个月以上复产时重新提交',
                                        'std_version': 'AIAG PPAP 第 4 版', 'reqs': {e[0]: e[2][k] for e in PPAP_ELEMENTS}, 'status': 'active'}, raw=True)
        made['ppap_level_cfg'] += 1
    _, made['change_type_4m'] = _many(c, 'change_type_4m', [{'code': a, 'category': cat, 'subclass': s, 'risk': rk, 'fai': f, 'tighten': t, 'tighten_lots': 3, 'trace': tr,
                                                             'notify_customer': nc, 'to_ecr': ecr, 'linkage': lk, 'status': 'active'} for a, cat, s, rk, f, t, tr, nc, ecr, lk in FOURM])
    _, made['sample_type'] = _many(c, 'sample_type', [{'code': a, 'name': b, 'review_months': rm, 'keep_years': ky, 'start': st, 'dispose': dp, 'basis': bs, 'status': 'active'}
                                                      for a, b, rm, ky, st, dp, bs in SAMPLE_TYPES])
    _, made['quality_metric'] = _many(c, 'quality_metric', [{'code': a, 'name': b, 'unit': u, 'mtype': t, 'direction': d, 'source': s, 'calc': cl, 'owner': '质量部', 'status': 'active'}
                                                            for a, b, u, t, d, s, cl in METRICS])
    for m in db.rows(c, 'quality_metric'):
        if m.get('calc') and not m.get('formula'):
            from .metrics import FORMULA
            db.update(c, 'quality_metric', m['id'], {'formula': FORMULA.get(m['calc'])}, raw=True)
    _, made['record_class'] = _many(c, 'record_class', [{'code': a, 'name': b, 'carrier': ca, 'years': y, 'start': st, 'location': lo, 'dept': dp, 'retrieval': rt, 'destroy': ds,
                                                         'entity': en} for a, b, ca, y, st, lo, dp, rt, ds, en in RECORDS])
    _, made['qms_timing_rule'] = _many(c, 'qms_timing_rule', [{'code': a, 'name': b, 'event': ev, 'conditions': co, 'n_cond': len(co), 'priority': p, 'notify': nt, 'channel': ch,
                                                               'response_h': rh, 'escalation': es, 'chain_text': ' → '.join(f"{x['after_h']}h {x['to']}" for x in es) or '不升级',
                                                               'd13_days': d1, 'd4_days': d4, 'd57_days': d5, 'd8_days': d8, 'version': 'V1', 'status': 'active'}
                                                              for a, b, ev, co, p, nt, ch, rh, es, d1, d4, d5, d8 in TIMING])
    from ..schema_qms_ext import SIGN_ROLES
    _, made['concession_route'] = _many(c, 'concession_route', [{'code': a, 'name': b, 'conditions': co, 'n_cond': len(co), 'priority': p, 'mandatory': mand, 'chain': ch,
                                                                 'chain_text': ' → '.join(SIGN_ROLES[x] for x in ch), 'customer': cu, 'direct_reject': dr, 'status': 'active'}
                                                                for a, b, co, p, mand, ch, cu, dr in ROUTES])
    _, made['qms_alert_rule'] = _many(c, 'qms_alert_rule', [{'code': a, 'name': b, 'metric': m, 'op': op, 'threshold': th, 'days': d, 'notify': nt, 'channel': 'inbox', 'escalate_h': eh,
                                                             'escalate_to': et, 'state': 'ok', 'status': 'active'} for a, b, m, op, th, d, nt, eh, et in ALERTS])
    _, made['qms_entry_point'] = _many(c, 'qms_entry_point', [
        {'code': 'EP-IQC', 'entity': 'insp_record', 'entity_label': '检验记录', 'location': 'qms', 'behavior': '可新增 / 修改', 'maintain': 'WMS 收货 / 来料检验台', 'ops': 'create,update'},
        {'code': 'EP-FAI', 'entity': 'first_article', 'entity_label': '首检', 'location': 'qms', 'behavior': '可新增 / 修改', 'maintain': 'MES 工位终端', 'ops': 'create'},
        {'code': 'EP-NCR', 'entity': 'ncr', 'entity_label': '不合格品', 'location': 'qms', 'behavior': '可新增 / 修改', 'maintain': 'MES 工位终端', 'ops': 'create'}])
    from .rules import _rule_fill
    for ent in ('qms_timing_rule', 'concession_route'):
        fill = _rule_fill(ent)
        for r in db.rows(c, ent):
            fill(c, r['id'], None, 'update')
    return {k: v for k, v in made.items() if v}


# ───────────────────────── 演示数据 ─────────────────────────
def _emp(c, name):
    r = db.get(c, 'employee', name=name)
    return r['id'] if r else None


def run(c):
    """演示库：装预置 + 每个新页面补几条有业务含义的记录。只做一次（系统参数 qms_demo_seed）。"""
    if db.setting(c, 'demo_seed') != '1' or db.setting(c, 'qms_demo_seed') == '1':
        return
    presets(c)
    today = clock.now().date()
    now = clock.now()
    mats = {m['code']: m for m in db.rows(c, 'material')}
    fg = mats.get('SGH-450') or next((m for m in mats.values() if m.get('mtype') == 'fg'), None)
    raw = mats.get('CM-PIG') or next((m for m in mats.values() if m.get('mtype') == 'raw'), None)
    sups = {s['code']: s for s in db.rows(c, 'supplier')}
    custs = {s['code']: s for s in db.rows(c, 'customer')}
    s1, s5 = sups.get('S001'), sups.get('S005')
    c1 = custs.get('C001')
    qc, eng, leader, maint = _emp(c, '孙敏'), _emp(c, '郑凯'), _emp(c, '张强'), _emp(c, '周涛')
    # 检验业务组
    gid, _ = _ensure(c, 'insp_group', {'code': 'G-IQC', 'name': 'IQC组', 'gtype': 'IQC', 'leader': qc, 'scope': 'IQC,RQC', 'rule': 'least', 'status': 'active'})
    _ensure(c, 'insp_group', {'code': 'G-IPQC', 'name': 'IPQC组', 'gtype': 'IPQC', 'leader': qc, 'scope': 'IPQC,PQC,patrol,FAI', 'rule': 'round', 'status': 'active'})
    _ensure(c, 'insp_group', {'code': 'G-OQC', 'name': 'OQC组', 'gtype': 'OQC', 'leader': qc, 'scope': 'OQC,FQC', 'rule': 'leader', 'status': 'active'})
    _ensure(c, 'insp_group', {'code': 'G-LAB', 'name': '实验室', 'gtype': 'LAB', 'leader': qc, 'scope': '', 'rule': 'none', 'status': 'active'})
    for e in (qc, eng):
        if e and not db.get(c, 'insp_group_member', group=gid, employee=e):
            db.insert(c, 'insp_group_member', {'group': gid, 'employee': e, 'active': True, 'load': 0}, raw=True)
    # 来料检验模板挂抽样方案
    sp = db.get(c, 'sampling_plan', code='SP-AQL10-II')
    for t in db.rows(c, 'insp_template', itype='IQC'):
        if not t.get('sampling_plan'):
            db.update(c, 'insp_template', t['id'], {'sampling_plan': sp['id'], 'insp_type': (db.get(c, 'insp_type', code='IQC') or {}).get('id')}, raw=True)
    from . import insp, sampling
    for t in db.rows(c, 'insp_template'):
        insp.recount_template(c, t['id'])
    if raw and s1:
        sw = sampling.switch_row(c, raw['id'], s1['id'], sp['id'])
        for k, ok in enumerate([True, True, False, True, True, True, False]):
            sampling.record_lot(c, db.get(c, 'sampling_switch', sw['id']), ok, 0 if ok else 3, 2, f'DEMO-{k + 1}')
        _ensure(c, 'skip_rule', {'material': raw['id'], 'supplier': s1['id'], 'skip_every': 3, 'condition': '无客诉、无未关 SCAR', 'qualify_n': 10, 'ok_run': 4, 'owner': '质量部',
                                 'status': 'active'}, key='material')
    # 检验计划 / 测量触发
    ipqc = next(iter(db.rows(c, 'insp_template', itype='IPQC', limit=1)), None) or next(iter(db.rows(c, 'insp_template', limit=1)), None)
    if ipqc:
        _ensure(c, 'insp_plan', {'code': 'PLN-001', 'name': '机加线 2 小时巡检', 'template': ipqc['id'], 'trigger': 'timed_cond', 'every_h': 2, 'dispatch': 'group',
                                 'group': db.get(c, 'insp_group', code='G-IPQC')['id'], 'condition': 'running', 'sla_h': 2, 'priority': 'normal', 'status': 'active', 'runs': 0})
        _ensure(c, 'insp_plan', {'code': 'PLN-002', 'name': '工单下达首批巡检', 'template': ipqc['id'], 'trigger': 'event', 'event': 'wo_release', 'dispatch': 'group',
                                 'sla_h': 4, 'priority': 'high', 'status': 'active', 'runs': 0})
        _ensure(c, 'measure_trigger', {'code': 'MT-001', 'name': '工单下达建巡检任务', 'event': 'wo_release', 'action': 'insp', 'template': ipqc['id'], 'src': 'MES 生产',
                                       'scope_text': '全部', 'status': 'active', 'today': 0, 'total': 0, 'fails': 0})
        _ensure(c, 'measure_trigger', {'code': 'MT-002', 'name': '每 200 件抽检', 'event': 'every_n', 'every_n': 200, 'action': 'insp', 'template': ipqc['id'], 'src': 'MES 生产',
                                       'scope_text': '全部', 'status': 'active', 'today': 0, 'total': 0, 'fails': 0})
    _ensure(c, 'measure_trigger', {'code': 'MT-003', 'name': '维修完成后首检', 'event': 'repair_done', 'action': 'fai', 'src': '设备', 'scope_text': '全部', 'status': 'active',
                                   'today': 0, 'total': 0, 'fails': 0})
    _ensure(c, 'measure_trigger', {'code': 'MT-004', 'name': '设备报警通知质量', 'event': 'alarm', 'action': 'notify', 'notify': 'qc', 'src': '设备', 'scope_text': '全部',
                                   'status': 'disabled', 'today': 0, 'total': 0, 'fails': 0})
    # 检验频率 / 缺陷原因 / 后果
    procs = db.rows(c, 'process', limit=6)
    for k, p in enumerate(procs[:3]):
        _ensure(c, 'insp_freq', {'code': f'FQ-{k + 1:02}', 'process': p['id'], 'freq': ['首末件 + 每 2 小时 5 件', '每批 3 件', '每班首件'][k],
                                 'ftype': ['per_hours', 'per_lot', 'per_shift'][k], 'n': [2, None, None][k], 'sample': [5, 3, 1][k],
                                 'char_class': ['critical', 'major', 'general'][k], 'post': '质检员', 'status': 'active'})
    for f in db.rows(c, 'insp_freq'):
        insp.recount_freq(c, f['id'])
    dcs = db.rows(c, 'defect_code', limit=6)
    for k, (cat, name, prev) in enumerate((('machine', '模具排气槽堵塞', '每班清理排气槽，模具保养计划'), ('method', '浇注温度偏低', '浇注温度下限 1380°C，超限报警'),
                                           ('material', '炉料含硫偏高', '来料光谱检验，硫含量 ≤ 0.03%'), ('man', '新员工未按 SOP 操作', '上岗前培训考核、班组长首件确认'))):
        _ensure(c, 'defect_cause', {'code': f'DC-{k + 1:02}', 'category': cat, 'name': name, 'defect': dcs[k % len(dcs)]['id'] if dcs else None, 'prevention': prev, 'freq': 0})
    for k, (name, sev, scope, loss) in enumerate((('壳体泄漏导致转向助力失效', 'critical', '终端用户', '召回、索赔'), ('装配困难、线上返修', 'major', '客户装配线', '停线、返修工时'),
                                                  ('外观不良影响验收', 'minor', '客户来料检验', '挑选费用'))):
        eid, _ = _ensure(c, 'defect_effect', {'code': f'DE-{k + 1:02}', 'name': name, 'severity': sev, 'scope': scope, 'loss': loss, 'hits': 0})
        if k < len(dcs) and not dcs[k].get('effect'):
            db.update(c, 'defect_code', dcs[k]['id'], {'effect': eid}, raw=True)
    nt0 = TABLES['ncr']
    cause1 = db.get(c, 'defect_cause', code='DC-02')
    for n in db.rows(c, 'ncr', nt0.c.cause.is_(None), limit=5):
        db.update(c, 'ncr', n['id'], {'cause': cause1['id']}, raw=True)
    from .rules import recount_causes
    recount_causes(c)
    # 防错
    wss = db.rows(c, 'workstation', limit=3)
    for k, (name, pt, fm) in enumerate([('孔位定位销', 'physical', '工件装反'), ('漏装检测光栅', 'control', '漏装密封圈'), ('扭矩不足报警灯', 'warning', '螺栓扭矩不足')]):
        ws = wss[k] if k < len(wss) else None
        _ensure(c, 'poka_yoke', {'code': f'PY-{k + 1:03}', 'name': name, 'workstation': (ws or {}).get('id'), 'ptype': pt, 'failure_mode': fm, 'freq': 'shift',
                                 'last_check': now - timedelta(hours=3 + 7 * k), 'next_check': now + timedelta(hours=5 - 7 * k), 'owner': '张强',
                                 'status': 'active' if k < 2 else 'overdue', 'check_method': '用标准件 / 缺陷件验证报警'})
    # 应急计划 / 风险
    _ensure(c, 'contingency_plan', {'code': 'CP-001', 'stype': 'equipment', 'scenario': '中频炉故障停炉', 'trigger': '熔炼设备停机超过 4 小时', 'alternative': '启用备用炉，必要时委外铸造',
                                    'notify': '停机超过 8 小时通知客户', 'risk': 'high', 'next_drill': today + timedelta(days=20), 'review_date': today + timedelta(days=200), 'owner': '周涛',
                                    'status': 'active'})
    _ensure(c, 'contingency_plan', {'code': 'CP-002', 'stype': 'supply', 'scenario': '生铁供应中断', 'trigger': '主供方断供或到货延迟 3 天', 'alternative': '切换第二供方 S005，安全库存 7 天',
                                    'notify': '影响交期时 24 小时内通知客户', 'risk': 'extreme', 'next_drill': today, 'review_date': today + timedelta(days=90), 'owner': '采购部',
                                    'status': 'active'})
    _ensure(c, 'contingency_plan', {'code': 'CP-003', 'stype': 'it', 'scenario': 'MOM 系统宕机', 'trigger': '系统不可用超过 30 分钟', 'alternative': '纸质流转卡 + 事后补录',
                                    'notify': '不需要', 'risk': 'medium', 'next_drill': today + timedelta(days=60), 'review_date': today + timedelta(days=300), 'owner': '信息部',
                                    'status': 'active'})
    cp1 = db.get(c, 'contingency_plan', code='CP-001')
    if not db.rows(c, 'contingency_drill', plan=cp1['id']):
        db.insert(c, 'contingency_drill', {'plan': cp1['id'], 'date': today - timedelta(days=345), 'participants': '熔炼班、设备科', 'result': 'pass', 'findings': '备用炉升温时间比预案多 40 分钟',
                                           'actions': '修订预案升温时间', 'by': '周涛'}, raw=True)
        db.update(c, 'contingency_plan', cp1['id'], {'last_drill': today - timedelta(days=345), 'last_result': 'pass'}, raw=True)
    from .process import risk_level
    for code, title, cat, l, i, st, mit in (('RK-DEMO1', '单一生铁供方断供导致停产', 'supply', 4, 5, 'mitigating', '开发第二供方，保持 7 天安全库存'),
                                           ('RK-DEMO2', '中频炉老化故障频发', 'equipment', 3, 4, 'monitoring', '预防性维护 + 备件储备'),
                                           ('RK-DEMO3', '熟练造型工流失', 'people', 3, 3, 'mitigating', '多能工培养，关键岗位 2 人持证'),
                                           ('RK-DEMO4', '客户新增 REACH 物质清单', 'compliance', 2, 5, 'identified', '收集供方 SVHC 声明'),
                                           ('RK-DEMO5', '壳体气孔导致泄漏客诉', 'quality', 3, 4, 'mitigated', 'X 光加严抽检、工艺窗口复核')):
        if not db.get(c, 'risk_item', title=title):
            db.insert(c, 'risk_item', {'title': title, 'category': cat, 'likelihood': l, 'impact': i, 'score': l * i, 'level': risk_level(l * i), 'mitigation': mit, 'owner': '质量部',
                                       'review_date': today + timedelta(days=30), 'status': st}, raw=True)
    # 法规符合性 / CSR 文件
    if raw:
        _ensure(c, 'reg_compliance', {'code': 'RG-DEMO1', 'level': 'customer', 'material': raw['id'], 'vendor': (s1 or {}).get('name'), 'regulation': 'reach', 'reg_detail': 'SVHC 235 项',
                                      'lab': '第三方检测机构', 'report_no': 'RPT-2026-0315', 'test_date': today - timedelta(days=330), 'expiry': today + timedelta(days=35),
                                      'result': 'pass', 'status': 'expiring'})
    if fg:
        _ensure(c, 'reg_compliance', {'code': 'RG-DEMO2', 'level': 'law', 'material': fg['id'], 'vendor': '本厂', 'regulation': 'rohs_pops', 'lab': '第三方检测机构',
                                      'report_no': 'RPT-2026-0620', 'test_date': today - timedelta(days=150), 'expiry': today + timedelta(days=215), 'result': 'pass', 'status': 'valid'})
    if c1:
        did, new = _ensure(c, 'csr_doc', {'code': 'CSR-C001', 'customer': c1['id'], 'customer_name': c1.get('short_name') or c1['name'], 'title': _tr('{c} 供应商质量手册', c=c1.get('short_name') or c1['name']),
                                          'version': 'V3.2', 'n_parts': 3, 'effective': today - timedelta(days=120), 'review': today + timedelta(days=245), 'owner': '质量部', 'status': 'active'})
        for r in db.rows(c, 'csr', customer=c1.get('short_name') or c1['name']):
            if not r.get('csr_doc'):
                db.update(c, 'csr', r['id'], {'csr_doc': did}, raw=True)
        from .improve import recount_csr
        recount_csr(c, did)
    # 供应商：审核 + 发现项 + 绩效
    if s5:
        aid, new = _ensure(c, 'qms_audit', {'code': 'AU-DEMO1', 'atype': 'supplier_admission', 'kind': 'supplier', 'standard': 'VDA 6.3', 'scope': '生铁冶炼及出厂检验', 'supplier': s5['id'],
                                            'lead': '孙敏', 'team': '郑凯', 'notify_date': today - timedelta(days=20), 'plan_date': today - timedelta(days=10),
                                            'actual_date': today - timedelta(days=10), 'status': 'rectifying', 'score': 78.0, 'rect': 'doing',
                                            'checklist': [{'clause': 'P6.1', 'q': '过程输入：来料是否按要求检验和储存', 'ok': True, 'note': ''},
                                                          {'clause': 'P6.4', 'q': '设备、工装是否满足要求并维护', 'ok': False, 'note': '光谱仪未按期校准'},
                                                          {'clause': 'P6.5', 'q': '过程绩效指标是否设定并监控', 'ok': False, 'note': '没有化学成分 SPC'}]})
        if new:
            db.insert(c, 'audit_finding', {'audit': aid, 'clause': 'P6.4', 'description': '光谱仪未按期校准', 'severity': 'major', 'due': today + timedelta(days=5), 'owner': '供方质量经理',
                                           'status': 'rectifying'}, raw=True)
            db.insert(c, 'audit_finding', {'audit': aid, 'clause': 'P6.5', 'description': '没有化学成分 SPC', 'severity': 'minor', 'due': today + timedelta(days=20),
                                           'owner': '供方质量经理', 'status': 'open'}, raw=True)
            db.update(c, 'supplier', s5['id'], {'approval': 'temporary', 'sqe': '孙敏', 'cert': 'iso9001', 'audit_due': today + timedelta(days=355)}, raw=True)
    if s1:
        db.update(c, 'supplier', s1['id'], {'cert': 'iatf', 'approval': 'approved', 'sqe': '孙敏', 'audit_due': today + timedelta(days=40), 'main_materials': '生铁'}, raw=True)
        if not db.get(c, 'scar', code='SCAR-DEMO1'):
            db.insert(c, 'scar', {'code': 'SCAR-DEMO1', 'supplier': s1['name'], 'material': (raw or {}).get('id'), 'problem': '生铁含硫量超标（0.035%，要求 ≤ 0.03%）', 'qty': 20,
                                  'issued': today - timedelta(days=12), 'due': today + timedelta(days=2), 'status': 'responded', 'severity': 'major', 'stage': 'd6',
                                  'source_type': 'iqc', 'source_ref': 'IQC', 'response': 'D4：脱硫剂加入量不足；D5：调整配比并逐炉检测', 'responded_at': now - timedelta(days=4)}, raw=True)
    _ensure(c, 'qms_audit', {'code': 'AU-DEMO2', 'atype': 'system', 'kind': 'internal', 'standard': 'IATF 16949', 'scope': '质量部、生产部、技术部', 'lead': '郑凯',
                             'notify_date': today + timedelta(days=5), 'plan_date': today + timedelta(days=15), 'status': 'plan', 'rect': 'none'})
    _ensure(c, 'qms_audit', {'code': 'AU-DEMO3', 'atype': 'process', 'kind': 'internal', 'standard': 'VDA 6.3', 'scope': '机加线', 'lead': '孙敏', 'plan_date': today - timedelta(days=30),
                             'actual_date': today - timedelta(days=30), 'status': 'closed', 'score': 92.0, 'rect': 'closed', 'mr_approved': True, 'mr_by': '王厂长'})
    from .audits import refresh_audit
    for a in db.rows(c, 'qms_audit'):
        refresh_audit(c, a['id'])
    period = (today.replace(day=1) - timedelta(days=1)).strftime('%Y-%m')
    from . import metrics
    metrics.compute_perf(c, period)
    metrics.compute_perf(c, today.strftime('%Y-%m'))
    prt = TABLES['purchase_receipt']
    for mon in sorted({x[0].strftime('%Y-%m') for x in c.execute(sa.select(prt.c.receive_date).where(prt.c.receive_date.isnot(None))) if x[0]})[-3:]:
        metrics.compute_perf(c, mon)
    # 质量目标
    for code, title, mc, tgt in (('OBJ-01', '来料批合格率 ≥ 98%', 'IQC_PASS', 98), ('OBJ-02', '一次合格率 ≥ 96%', 'FPY', 96), ('OBJ-03', '客户 PPM ≤ 50', 'CUST_PPM', 50),
                                 ('OBJ-04', '8D 按期关闭率 ≥ 90%', 'CAPA_ONTIME', 90), ('OBJ-05', '月度质量损失 ≤ 3 万元', 'COPQ', 30000)):
        m = db.get(c, 'quality_metric', code=mc)
        oid, new = _ensure(c, 'quality_objective', {'code': code, 'title': title, 'metric': m['id'], 'target': tgt, 'owner': '质量部', 'freq': 'monthly', 'days': 30, 'year': today.year,
                                                    'status': 'pending'})
        if new:
            try:
                metrics.compute_objective(c, db.get(c, 'quality_objective', oid))
            except Exception:       # noqa: BLE001
                pass
    # 质量成本
    metrics.collect(c, today.strftime('%Y-%m'))
    metrics.collect(c, period)
    for k, (cat, item, amt) in enumerate((('prevention', '质量体系维护', 8000), ('prevention', '供应商辅导', 3500), ('appraisal', '第三方型式试验', 12000),
                                          ('external', '客户索赔', 26000))):
        d = today - timedelta(days=20 + 30 * k)
        metrics.post_copq(c, cat, item, amt, f'DEMO-COPQ-{k + 1}', d=d, source='manual')
    # 记分卡
    tid, _ = _ensure(c, 'scorecard_template', {'code': 'SC-C001', 'customer': (c1 or {}).get('id'), 'period': 'monthly',
                                               'metrics': [{'metric': 'CUST_PPM', 'weight': 40, 'target': 50}, {'metric': 'CUST_COMPLAINT', 'weight': 20, 'target': 1},
                                                           {'metric': 'OTD', 'weight': 20, 'target': 98}, {'metric': 'AUDIT_SCORE', 'weight': 20, 'target': 90}],
                                               'n_metrics': 4, 'weight_sum': 100, 'grades': [{'grade': 'A', 'min': 90}, {'grade': 'B', 'min': 75}, {'grade': 'C', 'min': 0}],
                                               'grades_text': 'A ≥ 90 / B ≥ 75 / C ≥ 0', 'drop_action': '降级：发起 8D 并向客户提交改进计划', 'status': 'active'})
    if c1:
        sid, new = _ensure(c, 'customer_score', {'code': 'CS-DEMO1', 'customer': c1['id'], 'period': period, 'template': tid, 'status': 'draft'})
        if new:
            from ..crud import ACTIONS
            ACTIONS[('customer_score', 'fill')](c, db.get(c, 'customer_score', sid), {}, None)
            ln = db.get(c, 'customer_score_line', score=sid, metric='AUDIT_SCORE')
            if ln:
                db.update(c, 'customer_score_line', ln['id'], {'value': 86}, raw=True)
            ACTIONS[('customer_score', 'compute')](c, db.get(c, 'customer_score', sid), {}, None)
    # 让步 / 保修 / 经验教训
    nt = TABLES['ncr']
    n1 = next(iter(db.rows(c, 'ncr', nt.c.status != 'closed', order=nt.c.id.desc(), limit=1)), None)
    if not n1:
        dc = next(iter(db.rows(c, 'defect_code', limit=1)), None)
        nid = db.insert(c, 'ncr', {'material': (fg or {}).get('id'), 'qty': 12, 'defect': (dc or {}).get('id'), 'station': 'CNC2', 'found_at': now, 'found_by': '孙敏', 'source': 'manual',
                                   'disposition': 'pending', 'status': 'open', 'root_cause': '安装孔位置度超差'}, raw=True)
        n1 = db.get(c, 'ncr', nid)
    if n1 and not db.get(c, 'concession_req', ncr=n1['id']):
        from .rules import _con_saved, _con_submit
        rid = db.insert(c, 'concession_req', {'ncr': n1['id'], 'material': n1.get('material') or (fg or {}).get('id'), 'qty': n1.get('qty') or 10, 'deviation': '安装孔位置度超差 0.05 mm',
                                              'severity': 'minor', 'content': 'dimension', 'char_class': 'general', 'product_class': 'part', 'customer_grade': 'general',
                                              'biz': 'normal', 'conditions': '全检、特殊标签', 'valid_until': today + timedelta(days=30), 'status': 'draft', 'applicant': '孙敏'}, raw=True)
        _con_saved(c, rid, None, 'update')
        _con_submit(c, db.get(c, 'concession_req', rid), {}, None)
    if c1 and fg:
        for k, (fm, con, cause, lia, amt) in enumerate((('密封面泄漏', 'true', 'process', 'us', 3200), ('孔径磨损', 'pending', 'unknown', 'pending', 1800),
                                                         ('表面腐蚀', 'ntf', 'unknown', 'none', 900))):
            _ensure(c, 'warranty_claim', {'code': f'BX-DEMO{k + 1}', 'fail_date': today - timedelta(days=40 - 10 * k), 'customer': c1['id'], 'material': fg['id'], 'qty': 1 + k,
                                          'failure_mode': fm, 'conclusion': con, 'cause': cause, 'liability': lia, 'claim_amount': amt,
                                          'accepted_amount': amt if con == 'true' else (0 if con == 'ntf' else None), 'status': 'decided' if con != 'pending' else 'analyzing'})
    r8 = next(iter(db.rows(c, 'report_8d', order=TABLES['report_8d'].c.id.desc(), limit=1)), None)
    if not r8:
        rid = db.insert(c, 'report_8d', {'title': '壳体密封面泄漏客诉', 'status': 'draft', 'source': 'complaint', 'source_ref': '客户来函', 'method': '8d', 'party': 'internal',
                                         'owner': '孙敏', 'd1': '质量部孙敏（组长）、工艺郑凯、生产张强', 'd2': '壳体密封面气孔导致泄漏。客户装配线气密测试发现 3 件',
                                         'd3': '在库品 100% 气密复检，在途品通知客户隔离', 'd4': '浇注温度偏低、排气不畅，密封面附近产生气孔'}, raw=True)
        from . import improve as IMP
        IMP.refresh_8d(c, rid)
        r8 = db.get(c, 'report_8d', rid)
    pf = next(iter(db.rows(c, 'pfmea', limit=1)), None)
    _ensure(c, 'lesson_learned', {'code': 'LL-DEMO1', 'source': '8d', 'source_ref': (r8 or {}).get('code'), 'report_8d': (r8 or {}).get('id'), 'family': '壳体',
                                  'product': (fg or {}).get('id'), 'failure_mode': '壳体密封面气孔导致泄漏', 'root_cause': '浇注温度偏低、排气不畅',
                                  'action': '浇注温度下限提高 10°C；增加排气槽；X 光抽检加严到每炉 2 件', 'pfmea': (pf or {}).get('id'), 'fmea_status': 'todo', 'deploy_status': 'none',
                                  'recorder': '孙敏', 'status': 'draft'})
    # 培训
    tp, new = _ensure(c, 'training_plan', {'code': 'TP-DEMO1', 'topic': 'IATF 16949 内审员培训', 'ttype': 'system', 'standard': 'IATF 16949:2016', 'post': '内审员',
                                           'trainer': '外部讲师（持证）', 'plan_date': today - timedelta(days=10), 'hours': 16, 'assess': 'exam', 'retrain_months': 36, 'status': 'done'})
    if new:
        from .training import add_trainee
        for e in (qc, eng):
            if e:
                add_trainee(c, tp, e)
        for x in db.rows(c, 'training_record', plan=tp):
            db.update(c, 'training_record', x['id'], {'signed': True, 'hours': 16, 'score': 86, 'report': 'submitted', 'cert_no': f"IA-2026-{x['id']:03}"}, raw=True)
    rec1 = next(iter(db.rows(c, 'training_record', plan=tp, limit=1)), None)
    if rec1 and not db.get(c, 'training_eval', record=rec1['id']):
        db.insert(c, 'training_eval', {'record': rec1['id'], 'employee': rec1['employee'], 'post': rec1.get('post'), 'theory': 86, 'practice': 80, 'sop': 'ok',
                                       'observation': '能独立完成过程审核', 'allow': 'yes', 'retrain': False, 'status': 'tracking'}, raw=True)
    _ensure(c, 'training_plan', {'code': 'TP-DEMO2', 'topic': 'SPC / MSA 基础', 'ttype': 'skill', 'standard': 'AIAG SPC 第 2 版', 'post': '质检员', 'trainer': '质量部 郑凯',
                                 'plan_date': today + timedelta(days=7), 'hours': 4, 'assess': 'practice', 'retrain_months': 24, 'status': 'planned'})
    _ensure(c, 'training_request', {'code': 'TR-DEMO1', 'dept': '机加车间', 'supervisor': '张强', 'need': 'nc', 'reason': '孔径超差连续 3 次：操作工量具使用不规范', 'post': 'CNC 操作工',
                                    'expect': today + timedelta(days=14), 'coop': 'HR、ISO', 'status': 'confirming'})
    for e, qt, cert, until, tools in ((qc, 'inspector', 'QC-2025-011', today + timedelta(days=20), 'SPC / MSA'), (eng, 'core_tool', 'CT-2024-003', today + timedelta(days=400), 'APQP / PPAP / FMEA / MSA / SPC'),
                                      (maint, 'special', 'TZ-2023-088', today - timedelta(days=5), '')):
        if e and not db.rows(c, 'skill', employee=e, qual_type=qt, limit=1):
            from .training import _qual_status
            db.insert(c, 'skill', {'employee': e, 'level': '3', 'qual_type': qt, 'issuer': '外部机构' if qt == 'special' else '质量部', 'cert_no': cert, 'valid_until': until,
                                   'auth_scope': '起重 / 电工作业' if qt == 'special' else '检验与测量', 'standards': 'IATF 16949' if qt != 'special' else 'ISO 14001',
                                   'core_tools': tools, 'qual_status': _qual_status(until)}, raw=True)
    # 过程能力
    vt = TABLES['insp_value']
    top = c.execute(sa.select(vt.c.char, sa.func.count()).where(vt.c.char.isnot(None) & vt.c.value.isnot(None)).group_by(vt.c.char).order_by(sa.func.count().desc()).limit(1)).first()
    ch = top[0] if top else ((db.get(c, 'insp_item', char='BORE_DIA') or {}).get('char') or 'BORE_DIA')
    if not db.get(c, 'capability_study', char=ch):
        sid = db.insert(c, 'capability_study', {'char': ch, 'product': (fg or {}).get('id'), 'stype': 'ongoing', 'sub': 5, 'status': 'draft'}, raw=True)
        from ..crud import ACTIONS
        try:
            ACTIONS[('capability_study', 'calc')](c, db.get(c, 'capability_study', sid), {}, None)
        except Exception:       # noqa: BLE001
            pass
    # 产品安全
    from . import improve
    improve.sync_safety(c)
    if fg and not db.rows(c, 'product_safety', limit=1):
        _ensure(c, 'product_safety', {'code': 'PS-001', 'product': fg['id'], 'description': '转向器壳体安装孔强度（安全件）', 'spec': '抗拉 ≥ 450 MPa', 'control': '每炉化学成分 + 每班拉伸试验',
                                      'insp': '拉伸试验', 'psr': '郑凯', 'status': 'pending'})
    # 召回演练
    lots = [r['lot'] for r in db.rows(c, 'lot_hold', limit=1)] or [p['heat'] for p in db.rows(c, 'part', TABLES['part'].c.heat.isnot(None), limit=1)]
    _ensure(c, 'recall_event', {'code': 'RC-DEMO1', 'etype': 'drill', 'title': '年度召回演练：按炉次反查', 'material': (fg or {}).get('id'), 'lots': ','.join(x for x in lots if x),
                                'event_date': today - timedelta(days=3), 'dept': '质量部', 'severity': 'minor', 'status': 'open'})
    # 管理评审
    mid, new = _ensure(c, 'mgmt_review', {'code': 'MR-DEMO1', 'title': _tr('{y} 年度管理评审', y=today.year), 'rtype': 'annual', 'chair': '王厂长', 'recorder': '郑凯',
                                           'review_date': today + timedelta(days=25), 'period_from': today.replace(month=1, day=1), 'period_to': today, 'status': 'plan'})
    if new:
        from ..crud import ACTIONS
        ACTIONS[('mgmt_review', 'collect')](c, db.get(c, 'mgmt_review', mid), {}, None)
    # 二期：留样 / 实验室 / 满意度
    st = {r['code']: r['id'] for r in db.rows(c, 'sample_type')}
    from .phase2 import refresh_sample
    for k, (name, tc, start, loc) in enumerate((('壳体外观限度样', 'ST-LIM', today - timedelta(days=200), '样品柜 A-1'),
                                                ('SGH-450 客户封样', 'ST-CUST', today - timedelta(days=380), '样品柜 A-2'),
                                                ('首件留样（换模后）', 'ST-FAI', today - timedelta(days=30), '样品柜 A-3'), ('PPAP 样件', 'ST-PPAP', today - timedelta(days=500), '样品柜 A-4'))):
        sid, new = _ensure(c, 'retained_sample', {'code': f'YP-DEMO{k + 1}', 'name': name, 'stype': st.get(tc), 'material': (fg or {}).get('id'), 'lot': f'L{k + 1:03}',
                                                  'location': loc, 'start_date': start, 'status': 'stored'})
        refresh_sample(c, sid)
    _ensure(c, 'lab_capability', {'code': 'LC-01', 'item': '布氏硬度', 'standard': 'GB/T 231.1', 'equipment': '布氏硬度计', 'range': '8–650 HBW', 'accredited': False, 'status': 'active'})
    _ensure(c, 'lab_capability', {'code': 'LC-02', 'item': '化学成分（光谱）', 'standard': 'GB/T 4336', 'equipment': '直读光谱仪', 'range': 'C / Si / Mn / P / S / Mg', 'accredited': True,
                                  'status': 'active'})
    _ensure(c, 'lab_qual', {'code': 'CNAS-L0000', 'qtype': 'internal', 'issuer': '公司', 'scope': '理化试验室', 'expiry': today + timedelta(days=60), 'status': 'expiring'})
    _ensure(c, 'lab_test', {'code': 'LAB-DEMO1', 'sample': 'SGH-450 随炉试块', 'material': (fg or {}).get('id'), 'items': '抗拉强度、延伸率、硬度', 'dept': '质量部', 'tester': '孙敏',
                            'sent': today - timedelta(days=2), 'reported': today - timedelta(days=1), 'conclusion': 'OK', 'data': '抗拉 512 MPa / 延伸率 12% / 硬度 186 HBW',
                            'status': 'reported'})
    _ensure(c, 'lab_test', {'code': 'LAB-DEMO2', 'sample': '生铁入厂光谱', 'material': (raw or {}).get('id'), 'items': '化学成分', 'dept': '采购部', 'sent': today, 'status': 'requested'})
    for cu in list(custs.values())[:3]:
        _ensure(c, 'satisfaction_survey', {'code': f"MY-{cu['code']}", 'customer': cu['id'], 'period': f"{today.year}H1", 'quality': 88 if cu['code'] != 'C002' else 76,
                                           'delivery': 92, 'service': 85, 'overall': None, 'survey_date': today - timedelta(days=60), 'status': 'returned',
                                           'comments': '希望缩短 8D 回复时间' if cu['code'] == 'C002' else ''}, )
    from .phase2 import _overall
    for s in db.rows(c, 'satisfaction_survey'):
        db.update(c, 'satisfaction_survey', s['id'], {'overall': _overall(s)}, raw=True)
    db.set_setting(c, 'qms_demo_seed', '1', '质量体系演示数据已补')
