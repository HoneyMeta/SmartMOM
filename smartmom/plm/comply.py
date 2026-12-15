"""合规：受限物质清单、材料成分申报（按 CAS 号对上受限物质、确认后有有效期）、物质合规校验（产品按 BOM 多层展开，每个物料取最新有效申报逐项比限值；
质量模块的法规符合性检测报告不合格也算超限）、合规矩阵、认证资料到期。"""
from collections import defaultdict

from .. import db
from ..crud import action
from ..db import clock
from ..i18n import _tr
from ..schema import TABLES
from . import common as K
from .common import on_save

REG_LABEL = {'rohs': 'RoHS', 'reach': 'REACH SVHC', 'elv': 'ELV', 'pops': 'POPs', 'tsca': 'TSCA', 'gadsl': 'GADSL', 'other': 'Other'}


@on_save('plm_decl_line')
def _dl_saved(c, rid, user, op):
    ln = db.get(c, 'plm_decl_line', rid)
    upd = {}
    if not ln['substance'] and ln['cas']:
        s = db.get(c, 'plm_substance', cas=ln['cas'].strip())
        if s:
            upd['substance'] = s['id']
    s = db.get(c, 'plm_substance', ln['substance'] or upd.get('substance')) if (ln['substance'] or upd.get('substance')) else None
    if s:
        if not ln['cas']:
            upd['cas'] = s['cas']
        if not ln['name']:
            upd['name'] = s['name']
    if upd:
        db.update(c, 'plm_decl_line', rid, upd, raw=True)


@action('plm_declaration', 'confirm')
def _confirm(c, d, body, user):
    K.need(K.lines(c, 'plm_decl_line', 'decl', d['id']) or d['compliance'], _tr('申报单还没有成分明细'))
    db.update(c, 'plm_declaration', d['id'], {'status': 'confirmed', 'decl_date': d['decl_date'] or K.today(),
                                              'valid_to': d['valid_to'] or K.add_days(None, int(K.pf(c, 'plm_decl_valid_days')))}, raw=True)
    return {'msg': _tr('已确认')}


def latest_decl(c, mid):
    t = TABLES['plm_declaration']
    today = K.today()
    for d in db.rows(c, 'plm_declaration', t.c.material == mid, t.c.status == 'confirmed', order=t.c.id.desc()):
        if not d['valid_to'] or d['valid_to'] >= today:
            return d
    return None


def check_parts(c, mats, reg=None):
    """每个物料：有效申报逐项比限值 + 质量模块法规符合性报告。返回 {parts, declared, missing[], violations[]}。"""
    subs = {s['id']: s for s in db.rows(c, 'plm_substance', status='active')}
    by_cas = defaultdict(list)                  # 同一个 CAS 号可能在多个清单里（RoHS 和 ELV 都管铅）
    for s in subs.values():
        if s['cas']:
            by_cas[s['cas'].strip()].append(s)
    rc = TABLES['reg_compliance']
    viol, missing, declared = [], [], 0
    for mid in dict.fromkeys(mats):
        d = latest_decl(c, mid)
        reports = [r for r in db.rows(c, 'reg_compliance', rc.c.material == mid) if not reg or r['regulation'] == reg]
        if d:
            declared += 1
            for ln in K.lines(c, 'plm_decl_line', 'decl', d['id']):
                cands = ([subs[ln['substance']]] if ln['substance'] in subs else []) + by_cas.get((ln['cas'] or '').strip(), [])
                for s in {x['id']: x for x in cands}.values():
                    if (reg and s['reg'] != reg) or s['limit_ppm'] is None:
                        continue
                    if (ln['ppm'] or 0) > s['limit_ppm'] + 1e-9 and not (ln['exemption'] or '').strip():
                        viol.append({'material': mid, 'material_label': K.mat_label(c, mid), 'substance': f"{s['name']} ({s['cas'] or '-'})", 'ppm': ln['ppm'] or 0,
                                     'limit': s['limit_ppm'], 'reg': REG_LABEL.get(s['reg'], s['reg']), 'decl': d['code']})
        for r in reports:
            if r['result'] == 'fail':
                viol.append({'material': mid, 'material_label': K.mat_label(c, mid), 'substance': r['reg_detail'] or r['regulation'], 'ppm': 0, 'limit': 0,
                             'reg': REG_LABEL.get(r['regulation'], r['regulation']), 'decl': r['code']})
        if not d and not any(r['result'] == 'pass' and (not r['expiry'] or r['expiry'] >= K.today()) for r in reports):
            missing.append({'material': mid, 'material_label': K.mat_label(c, mid)})
    return {'parts': len(dict.fromkeys(mats)), 'declared': declared, 'missing': missing, 'violations': viol}


def leaf_parts(c, product):
    """产品按 BOM 多层展开后的外购 / 原材料（没有下层 BOM 的物料）；没有 BOM 时就是产品自己。"""
    ex = K.explode(c, product, int(K.pf(c, 'plm_bom_max_level')))
    if not ex:
        return [product]
    return [m for m in ex if not K.bom_children(c, m)]


@action('plm_comp_check', 'run')
def _run(c, x, body, user):
    parts = leaf_parts(c, x['product'])
    res = check_parts(c, parts, x['reg'])
    result = 'fail' if res['violations'] else 'incomplete' if res['missing'] else 'pass'
    summ = _tr('{p} 个物料：有申报 {d}，缺申报 {m}，超限 {v} 项', p=res['parts'], d=res['declared'], m=len(res['missing']), v=len(res['violations']))
    db.update(c, 'plm_comp_check', x['id'], {'run_at': clock.now(), 'parts': res['parts'], 'declared': res['declared'], 'missing': len(res['missing']),
                                             'violations': len(res['violations']), 'result': result, 'detail': res, 'summary': summ}, raw=True)
    if result == 'fail':
        K.notify(c, _tr('物质合规不符合：{m}', m=K.mat_label(c, x['product'])), summ, role='qc', link='/e/plm_comp_check', level='warn')
    return {'msg': summ, 'result': result}


def matrix(c, mats):
    """合规矩阵：物料 × 法规 → pass / fail / unknown（申报 + 检测报告）。"""
    regs = sorted({s['reg'] for s in db.rows(c, 'plm_substance', status='active')} | {'rohs', 'reach'})
    out = []
    rc = TABLES['reg_compliance']
    for mid in mats:
        row = {'material': mid, 'label': K.mat_label(c, mid)}
        d = latest_decl(c, mid)
        for reg in regs:
            r = check_parts(c, [mid], reg)
            reps = [x for x in db.rows(c, 'reg_compliance', rc.c.material == mid, rc.c.regulation == reg)]
            row[reg] = 'fail' if r['violations'] else 'pass' if (d or any(x['result'] == 'pass' for x in reps)) else 'unknown'
        row['decl'] = d['code'] if d else None
        row['decl_valid_to'] = str(d['valid_to']) if d and d['valid_to'] else None
        out.append(row)
    return {'regs': [{'key': r, 'label': REG_LABEL.get(r, r)} for r in regs], 'rows': out}


# ───────────────────────── 认证资料 ─────────────────────────
def cert_calc(c, x):
    days = (x['valid_to'] - K.today()).days if x['valid_to'] else None
    st = 'valid' if days is None or days > K.pf(c, 'plm_cert_warn_days') else ('expiring' if days >= 0 else 'expired')
    db.update(c, 'plm_cert', x['id'], {'days_left': days, 'status': st}, raw=True)
    return st


@on_save('plm_cert')
def _cert_saved(c, rid, user, op):
    cert_calc(c, db.get(c, 'plm_cert', rid))


def jobs(c):
    n = defaultdict(int)
    for x in db.rows(c, 'plm_cert'):
        old = x['status']
        st = cert_calc(c, x)
        if st != old and st in ('expiring', 'expired'):
            K.notify(c, _tr('认证资料{s}：{c}', s=_tr('即将到期') if st == 'expiring' else _tr('已过期'), c=x['code']), K.mat_label(c, x['product']), role='qc', link='/e/plm_cert', level='warn')
            n['cert'] += 1
    t = TABLES['plm_declaration']
    for d in db.rows(c, 'plm_declaration', t.c.status == 'confirmed', t.c.valid_to < K.today()):
        db.update(c, 'plm_declaration', d['id'], {'status': 'expired'}, raw=True)
        n['decl'] += 1
    return dict(n)
