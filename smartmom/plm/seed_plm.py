"""研发与工艺覆盖的演示数据（只在演示库、只补一次）：受限物质（RoHS 10 项 + 部分 REACH SVHC / ELV）、标准法规、特殊特性库、工艺分类、项目阶段模板（APQP 五阶段）；
SGH-450：物料版本 A（已发布）、设计 BOM A（从现有 BOM 带出并发布 → 转制造 BOM 草稿）、设计特殊特性（推到 DFMEA）、工序资源；
研发项目（套用模板）+ 需求；开模申请（批准 → 建模具）、模具成本、两轮试模（第一轮不通过带问题）；特性库 + 配置 BOM + 一个变体；材料成分申报 + 物质合规校验；认证资料。"""
import logging
from datetime import timedelta

from .. import crud, db
from ..i18n import _tr
from ..schema import TABLES
from . import bom as B, common as K, comply, config, design, proj  # noqa: F401  （导入即登记各实体的动作，种子在建应用之前也可能跑）

log = logging.getLogger('mes.plm')
U = {'username': 'admin', 'name': _tr('系统管理员'), 'role': 'admin', 'role_list': ['admin']}

SUBSTANCES = [  # (编码, 名称, CAS, EC, 清单, 限值 ppm)
    ('RH-PB', '铅', '7439-92-1', '231-100-4', 'rohs', 1000), ('RH-HG', '汞', '7439-97-6', '231-106-7', 'rohs', 1000), ('RH-CD', '镉', '7440-43-9', '231-152-8', 'rohs', 100),
    ('RH-CR6', '六价铬', '18540-29-9', '', 'rohs', 1000), ('RH-PBB', '多溴联苯 PBB', '59536-65-1', '', 'rohs', 1000), ('RH-PBDE', '多溴二苯醚 PBDE', '32534-81-9', '', 'rohs', 1000),
    ('RH-DEHP', '邻苯二甲酸二（2-乙基己基）酯 DEHP', '117-81-7', '204-211-0', 'rohs', 1000), ('RH-BBP', '邻苯二甲酸丁苄酯 BBP', '85-68-7', '201-622-7', 'rohs', 1000),
    ('RH-DBP', '邻苯二甲酸二丁酯 DBP', '84-74-2', '201-557-4', 'rohs', 1000), ('RH-DIBP', '邻苯二甲酸二异丁酯 DIBP', '84-69-5', '201-553-2', 'rohs', 1000),
    ('SV-HBCDD', '六溴环十二烷 HBCDD', '25637-99-4', '247-148-4', 'reach', 1000), ('SV-SCCP', '短链氯化石蜡 SCCP', '85535-84-8', '287-476-5', 'reach', 1000),
    ('SV-DMF', 'N,N-二甲基甲酰胺 DMF', '68-12-2', '200-679-5', 'reach', 1000), ('SV-PFOA', '全氟辛酸 PFOA', '335-67-1', '206-397-9', 'reach', 1000),
    ('EL-PB', '铅（ELV，铝合金豁免 2(c)）', '7439-92-1', '231-100-4', 'elv', 1000), ('EL-CD', '镉（ELV）', '7440-43-9', '231-152-8', 'elv', 100),
]
REGS = [('EU 2011/65/EU', 'RoHS 指令（含 (EU) 2015/863 修订）', 'regulation', '欧盟', '欧洲议会和理事会', '2015/863', '2019-07-22'),
        ('EC 1907/2006', 'REACH 法规（化学品注册、评估、授权和限制）', 'regulation', '欧盟', '欧洲议会和理事会', '2024', '2007-06-01'),
        ('2000/53/EC', 'ELV 报废车辆指令', 'regulation', '欧盟', '欧洲议会和理事会', '附件 II 2023', '2000-10-21'),
        ('GB/T 30512-2014', '汽车禁用物质要求', 'standard', '中国', '国家标准化管理委员会', '2014', '2014-05-01'),
        ('IATF 16949:2016', '汽车生产件及相关服务件组织的质量管理体系要求', 'standard', '全球', 'IATF', '2016', '2016-10-01'),
        ('AIAG-VDA FMEA', 'FMEA 手册（第一版）', 'standard', '全球', 'AIAG / VDA', '2019', '2019-06-01')]


def _act(c, ent, rid, name, body=None):
    return crud.ACTIONS[(ent, name)](c, db.get(c, ent, rid), body or {}, U)


def _ins(c, ent, data):
    rid = db.insert(c, ent, data)
    for fn in K.ON_SAVE.get(ent, ()):
        fn(c, rid, U, 'create')
    return rid


def _try(what, fn):
    try:
        return fn()
    except Exception:   # noqa: BLE001
        log.warning('plm demo: %s', what, exc_info=True)
        return None


def run(c):
    mats = {m['code']: m for m in db.rows(c, 'material')}
    fg = mats.get('SGH-450')
    if not fg:
        return
    subs = {code: _ins(c, 'plm_substance', {'code': code, 'name': _tr(n), 'cas': cas, 'ec_no': ec or None, 'reg': reg, 'limit_ppm': lim, 'basis': 'homogeneous'})
            for code, n, cas, ec, reg, lim in SUBSTANCES}
    db.update(c, 'plm_substance', subs['EL-PB'], {'exemption': _tr('附件 II 2(c)(i)：机加用铝合金含铅 ≤ 0.4%')}, raw=True)
    for code, n, kind, region, issuer, ver, eff in REGS:
        _ins(c, 'plm_regulation', {'code': code, 'name': _tr(n), 'kind': kind, 'region': _tr(region), 'issuer': _tr(issuer), 'version': ver, 'effective': K.as_date(eff), 'status': 'effective'})
    for code, n, cls, sym, d in (('CC-S', '安全 / 法规关键特性', 'CC', '◆', '失效会影响安全或法规符合性'), ('SC-F', '功能重要特性', 'SC', '▲', '失效会影响装配或主要功能'),
                                 ('HI', '高影响特性', 'HI', 'HI', '客户关注的外观 / 噪声等'), ('SR', '安全法规特性', 'SR', 'S', '法规强制检验项')):
        _ins(c, 'plm_special_char', {'code': code, 'name': _tr(n), 'cls': cls, 'symbol': sym, 'definition': _tr(d), 'control': _tr('控制计划写明测量方法与频次；CC 要 SPC 或 100% 检验')})
    pc = {k: _ins(c, 'plm_proc_category', {'code': k, 'name': _tr(n)}) for k, n in (('PC-CAST', '铸造'), ('PC-MACH', '机加工'), ('PC-HEAT', '热处理'), ('PC-FIN', '清理与表面处理'),
                                                                                    ('PC-QC', '检验'))}
    for p in db.rows(c, 'process'):
        cat = {'melting': 'PC-CAST', 'molding': 'PC-CAST', 'cooling': 'PC-CAST', 'machining': 'PC-MACH', 'treatment': 'PC-HEAT', 'cleaning': 'PC-FIN', 'deburr': 'PC-FIN',
               'inspection': 'PC-QC'}.get(p['ptype'])
        if cat:
            db.update(c, 'process', p['id'], {'proc_category': pc[cat]}, raw=True)
    tpl = _ins(c, 'plm_stage_tpl', {'code': 'TPL-APQP', 'name': _tr('APQP 五阶段'), 'ptype': 'npi', 'remark': _tr('按 AIAG APQP 手册')})
    for i, (n, days, dl, gate) in enumerate((('计划和确定项目', 15, '设计目标与可靠性目标\n初始材料清单\n初始特殊特性清单', '项目可行性、目标成本确认'),
                                              ('产品设计和开发', 30, 'DFMEA\n设计 BOM 发布\n图纸与规范\n样件控制计划', '设计评审通过'),
                                              ('过程设计和开发', 30, 'PFMEA\n工艺流程图\n试生产控制计划\n模具验收', '过程能力策划完成'),
                                              ('产品和过程确认', 20, '试生产\nMSA / 初始过程能力\nPPAP 提交', 'PPAP 批准'),
                                              ('反馈、评定和纠正措施', 10, '量产交付评审\n经验教训', '转量产'))):
        db.insert(c, 'plm_stage_tpl_line', {'tpl': tpl, 'seq': (i + 1) * 10, 'name': _tr(n), 'days': days, 'deliverables': _tr(dl), 'gate': _tr(gate)})

    # 物料版本 / 设计 BOM
    mv = _ins(c, 'plm_mat_version', {'material': fg['id'], 'version': 'A', 'effective': K.today() - timedelta(days=200), 'change_desc': _tr('首版量产')})
    if not fg.get('category'):
        cat = db.rows(c, 'material_category', limit=1)
        if cat:
            db.update(c, 'material', fg['id'], {'category': cat[0]['id']}, raw=True)
    _try('mat version', lambda: _act(c, 'plm_mat_version', mv, 'release'))
    eb = _ins(c, 'plm_ebom', {'product': fg['id'], 'version': 'A', 'mat_version': mv, 'remark': _tr('首版设计 BOM')})
    _try('ebom from bom', lambda: _act(c, 'plm_ebom', eb, 'from_bom'))
    comps = [ln['component'] for ln in K.lines(c, 'plm_ebom_line', 'ebom', eb)]

    # 材料成分申报（叶子物料：一个含铅铝合金用豁免、一个缺申报）+ 合规校验
    leaves = _try('leaves', lambda: comply.leaf_parts(c, fg['id'])) or comps
    sup = db.rows(c, 'supplier', limit=1)
    for i, m in enumerate(leaves[:-1] if len(leaves) > 1 else leaves):
        d = _ins(c, 'plm_declaration', {'material': m, 'supplier': sup[0]['id'] if sup else None, 'decl_date': K.today() - timedelta(days=60), 'fmt': 'ipc1752' if i % 2 else 'fmd',
                                        'mass_g': 1000})
        _ins(c, 'plm_decl_line', {'decl': d, 'seq': 10, 'part': _tr('基体'), 'cas': '7439-92-1', 'ppm': 1500 if i == 0 else 200,
                                  'exemption': _tr('RoHS 附件 III 6(b)：铝合金含铅 ≤ 0.4%') if i == 0 else None})
        _ins(c, 'plm_decl_line', {'decl': d, 'seq': 20, 'part': _tr('基体'), 'cas': '7440-43-9', 'ppm': 5})
        _act(c, 'plm_declaration', d, 'confirm')
    chk = _ins(c, 'plm_comp_check', {'product': fg['id']})
    _try('comp check', lambda: _act(c, 'plm_comp_check', chk, 'run'))
    db.set_setting(c, 'plm_bom_compliance', 'warn', 'demo')
    _try('ebom release', lambda: _act(c, 'plm_ebom', eb, 'release'))
    _try('to mbom', lambda: _act(c, 'plm_ebom', eb, 'to_mbom'))
    eb2 = _try('ebom v2', lambda: _act(c, 'plm_ebom', eb, 'new_version'))
    if eb2 and comps:
        ln = K.lines(c, 'plm_ebom_line', 'ebom', eb2['id'])[0]
        db.update(c, 'plm_ebom_line', ln['id'], {'qty': (ln['qty'] or 1) * 1.05, 'remark': _tr('B 版：加厚安装座，用量 +5%')}, raw=True)
        db.update(c, 'plm_ebom', eb2['id'], {'remark': _tr('B 版：安装座加厚（客户要求提高刚度）')}, raw=True)
    _ins(c, 'plm_mat_version', {'material': fg['id'], 'version': 'B', 'change_desc': _tr('安装座加厚 1.5 mm，待 ECN 生效后发布')})

    # 设计特殊特性 → DFMEA
    lib = {r['code']: r['id'] for r in db.rows(c, 'plm_special_char')}
    for n, cls, lo, hi, u, src in (('安装孔位置度', 'CC-S', 0, 0.1, 'mm', 'customer'), ('壳体气密性（泄漏量）', 'SC-F', 0, 3, 'mL/min', 'customer'),
                                   ('内孔圆度', 'SC-F', 0, 0.02, 'mm', 'dfmea')):
        dc = _ins(c, 'plm_design_char', {'product': fg['id'], 'name': _tr(n), 'lib': lib[cls], 'lo': lo, 'hi': hi, 'unit': u, 'source': src})
        if n != '内孔圆度':
            _try('to fmea', lambda: _act(c, 'plm_design_char', dc, 'to_fmea'))
        _try('sync', lambda: _act(c, 'plm_design_char', dc, 'sync'))

    # 工序资源
    eqs = db.rows(c, 'equipment', limit=3)
    tls = db.rows(c, 'tooling', limit=2)
    gs = db.rows(c, 'gauge', limit=2)
    procs = {p['ptype']: p for p in db.rows(c, 'process')}
    for pt, rt, ref in (('molding', 'tooling', tls[0] if tls else None), ('molding', 'equipment', eqs[0] if eqs else None), ('machining', 'equipment', eqs[-1] if eqs else None),
                        ('inspection', 'gauge', gs[0] if gs else None)):
        if procs.get(pt) and ref:
            _ins(c, 'plm_op_resource', {'process': procs[pt]['id'], 'rtype': rt, rt: ref['id'], 'qty': 1, 'required': True})

    # 研发项目 + 需求
    mgr = db.rows(c, 'employee', limit=1)
    if mgr:
        pid = db.insert(c, 'project', {'code': 'PRJ-EV-ST07', 'name': _tr('新能源转向器壳体 EV-ST-07 开发'), 'ptype': 'npi', 'manager': mgr[0]['id'], 'start': K.today() - timedelta(days=40),
                                       'stage': 'exec', 'budget': 850000, 'md_status': 'published', 'md_source': 'plm', 'md_version': 1})
        _act(c, 'project', pid, 'apply_tpl', {'tpl': 'TPL-APQP'})
        st = TABLES['plm_proj_stage']
        s1 = db.rows(c, 'plm_proj_stage', st.c.project == pid, order=st.c.seq)
        for t in db.rows(c, 'plm_proj_task', stage=s1[0]['id']):
            _act(c, 'plm_proj_task', t['id'], 'finish')
        _try('gate', lambda: _act(c, 'plm_proj_stage', s1[0]['id'], 'pass_gate', {'note': _tr('目标成本与可行性确认')}))
        t2 = db.rows(c, 'plm_proj_task', stage=s1[1]['id'])
        if t2:
            _act(c, 'plm_proj_task', t2[0]['id'], 'finish')
            db.update(c, 'plm_proj_task', t2[-1]['id'], {'due': K.today() - timedelta(days=3)}, raw=True)
        proj.refresh(c, pid)
        for title, src, rtype, pri, acc in (('壳体减重 15%（铝合金薄壁化）', 'customer', 'performance', 'must', '单件质量 ≤ 2.55 kg'),
                                             ('满足 GB/T 30512 与 ELV 禁用物质要求', 'regulation', 'compliance', 'must', '物质合规校验通过'),
                                             ('气密性泄漏 ≤ 3 mL/min', 'customer', 'reliability', 'must', '100% 气密检测')):
            r = _ins(c, 'plm_requirement', {'project': pid, 'product': fg['id'], 'title': _tr(title), 'source': src, 'rtype': rtype, 'priority': pri, 'acceptance': _tr(acc)})
            _act(c, 'plm_requirement', r, 'accept')

    # 开模申请 → 模具 → 试模 → 成本
    mr = _ins(c, 'plm_mold_request', {'product': fg['id'], 'reason': 'capacity', 'ttype': 'pattern', 'cavities': 2, 'life_shots': 80000, 'budget': 260000, 'maker': _tr('某模具有限公司'),
                                      'need_by': K.today() + timedelta(days=45), 'remark': _tr('产能提升：新增一副两腔模板')})
    _act(c, 'plm_mold_request', mr, 'submit')
    _act(c, 'plm_mold_request', mr, 'approve')
    tid = _act(c, 'plm_mold_request', mr, 'to_tooling')['id']
    mc = db.rows(c, 'plm_mold_cost', request=mr, limit=1)
    if mc:
        db.update(c, 'plm_mold_cost', mc[0]['id'], {'design': 18000, 'material': 96000, 'machining': 112000, 'trial': 15000, 'modify': 26000, 'payer': 'split', 'reimbursed': 80000},
                  raw=True)
        design.cost_calc(c, db.get(c, 'plm_mold_cost', mc[0]['id']))
    t1 = _ins(c, 'plm_mold_trial', {'tooling': tid, 'round': 1, 'trial_date': K.today() - timedelta(days=10), 'equipment': eqs[0]['id'] if eqs else None,
                                    'params': {_tr('浇注温度 °C'): 705, _tr('节拍 s'): 95}, 'sample_qty': 30, 'ok_qty': 24, 'cycle_s': 98})
    for i, (iss, sev, cause, act_) in enumerate((('分型面飞边', 'minor', '合模面磨损', '修配合模面'), ('安装座缩松', 'major', '冷却不足', '增加冷却水道'))):
        db.insert(c, 'plm_mold_issue', {'trial': t1, 'seq': (i + 1) * 10, 'issue': _tr(iss), 'severity': sev, 'cause': _tr(cause), 'action': _tr(act_), 'status': 'open'})
    design._trial_refresh(c, t1)
    _act(c, 'plm_mold_trial', t1, 'reject', {'note': _tr('缩松超标，修模后再试')})
    t2 = _act(c, 'plm_mold_trial', t1, 'next_round')['id']
    db.update(c, 'plm_mold_trial', t2, {'sample_qty': 30, 'ok_qty': 29, 'cycle_s': 95, 'trial_date': K.today() - timedelta(days=2)}, raw=True)
    it = TABLES['plm_mold_issue']
    for i in db.rows(c, 'plm_mold_issue', it.c.trial == t2, it.c.severity == 'major'):
        db.update(c, 'plm_mold_issue', i['id'], {'status': 'done'}, raw=True)
    design._trial_refresh(c, t2)

    # 产品配置
    f_coat = _ins(c, 'plm_feature', {'code': 'COAT', 'name': _tr('表面处理'), 'ftype': 'option'})
    for i, (code, n, suf, dft) in enumerate((('NONE', '不处理', '', True), ('ECOAT', '电泳', 'E', False))):
        db.insert(c, 'plm_feature_value', {'feature': f_coat, 'code': code, 'name': _tr(n), 'suffix': suf or None, 'is_default': dft, 'seq': i + 1})
    f_mkt = _ins(c, 'plm_feature', {'code': 'MKT', 'name': _tr('市场'), 'ftype': 'option'})
    for i, (code, n, suf, dft) in enumerate((('CN', '国内', 'CN', True), ('EU', '欧洲', 'EU', False))):
        db.insert(c, 'plm_feature_value', {'feature': f_mkt, 'code': code, 'name': _tr(n), 'suffix': suf, 'is_default': dft, 'seq': i + 1})
    coat = mats.get('ECOAT-01')
    if not coat:
        cid_ = db.insert(c, 'material', {'code': 'ECOAT-01', 'name': _tr('电泳漆（阴极）'), 'unit': 'kg', 'mtype': 'aux', 'price': 38}, raw=True)
        coat = db.get(c, 'material', cid_)
    cb = _ins(c, 'plm_cbom', {'product': fg['id'], 'features': 'COAT,MKT', 'remark': _tr('SGH-450 选配：表面处理 × 市场')})
    for i, m in enumerate(comps):
        db.insert(c, 'plm_cbom_line', {'cbom': cb, 'seq': (i + 1) * 10, 'component': m, 'qty': 1})
    db.insert(c, 'plm_cbom_line', {'cbom': cb, 'seq': 90, 'component': coat['id'], 'qty': 0.08, 'cond': 'COAT=ECOAT', 'remark': _tr('电泳才用')})
    _act(c, 'plm_cbom', cb, 'release')
    v = _ins(c, 'plm_variant', {'cbom': cb, 'choice': {'COAT': 'ECOAT', 'MKT': 'EU'}})
    _try('variant', lambda: _act(c, 'plm_variant', v, 'generate'))

    # 认证资料
    _ins(c, 'plm_cert', {'code': 'IATF-0412345', 'ctype': 'iatf', 'issuer': 'IATF / TÜV', 'valid_from': K.today() - timedelta(days=900), 'valid_to': K.today() + timedelta(days=40)})
    _ins(c, 'plm_cert', {'code': 'PPAP-SGH450-A', 'product': fg['id'], 'ctype': 'customer', 'issuer': _tr('北辰重卡 SQE'), 'valid_from': K.today() - timedelta(days=200)})
    B._released_version(c, fg['id'])
