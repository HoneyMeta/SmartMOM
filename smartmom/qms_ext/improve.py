"""不合格与改进 / 安全与追溯：CAPA（8D 扩展：阶段、时限、有效性验证）、SCAR（回复 / 验证 / 关闭）、保修索赔（失效分析、NTF、理赔记质量成本）、
经验教训（回写 PFMEA、横向展开、发布进知识库）、召回事件（复用客诉影响分析与批次冻结）、产品安全特性（从 PFMEA / 控制计划同步、最近检测）、
法规符合性（到期状态）、CSR 文件（条款统计）、PFMEA / 控制计划的统计列、分层审核得分。"""
from ..i18n import _tr
from datetime import timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import crud, db
from ..crud import action
from ..db import clock
from ..schema import TABLES
from . import common as K

WC_CONCL = {'true': '真失效', 'ntf': '未复现（NTF）', 'misuse': '使用不当'}
D_KEYS = ['d1', 'd2', 'd3', 'd4', 'd5', 'd6', 'd7', 'd8']


# ───────────────────────── CAPA（8D） ─────────────────────────
def refresh_8d(c, rid):
    r = db.get(c, 'report_8d', rid)
    if not r:
        return
    stage = 'd8' if r['status'] == 'closed' else next((k for k in D_KEYS if not (r.get(k) or '').strip()), 'd8')
    vals = {}
    if r.get('stage') != stage:
        vals['stage'] = stage
    if not r.get('source'):
        if r.get('complaint'):
            vals['source'] = 'complaint'
        elif r.get('ncr'):
            vals['source'] = 'ncr'
    if not r.get('source_ref'):
        ref = (db.get(c, 'complaint', r['complaint']) or {}).get('code') if r.get('complaint') else (db.get(c, 'ncr', r['ncr']) or {}).get('code') if r.get('ncr') else None
        if ref:
            vals['source_ref'] = ref
    if vals:
        db.update(c, 'report_8d', rid, vals, raw=True)
    if not r.get('timing_rule'):
        from . import rules
        rules.apply_timing(c, rid)


@K.on_save('report_8d')
def _8d_saved(c, rid, user, op):
    refresh_8d(c, rid)


@K.on_action('report_8d', 'ai_draft', 'close', 'submit_review')
def _8d_acted(c, row, body, user, res):
    refresh_8d(c, row['id'])


@action('report_8d', 'verify')
def _8d_verify(c, r, body, user):
    ok = (body.get('result') or 'effective') == 'effective'
    db.update(c, 'report_8d', r['id'], {'effect': 'effective' if ok else 'ineffective', 'verified_at': clock.now(), 'verified_by': K.who(user),
                                        'd6': ((r.get('d6') or '') + ('\n' if r.get('d6') else '') + (body.get('note') or ''))[:4000] or r.get('d6')}, raw=True)
    if not ok:
        K.notify(c, r.get('owner') or 'qc', _tr('{code} 有效性验证不通过：请重新分析根因（D4）和永久措施（D5）', code=r['code']), body.get('note') or '', level='warn',
                 link=f"/e/report_8d?id={r['id']}")
    return {'msg': _tr('有效性验证：{v}', v=_tr('有效') if ok else _tr('无效'))}


@action('report_8d', 'export_8d')
def _8d_export(c, r, body, user):
    return {'msg': _tr('已生成 8D 报告（新窗口打开，可打印 / 另存 PDF）'), 'open': f"/api/qms/8d/{r['id']}/print"}


@action('report_8d', 'apply_timing')
def _8d_timing(c, r, body, user):
    from . import rules
    out = rules.apply_timing(c, r['id'], force=True)
    if not out:
        raise HTTPException(409, _tr('没有命中的时限与通知规则'))
    return {'msg': _tr('按 {rule} 排期：D3 {d3}、D4 {d4}、D7 {d7}、D8 {d8}', rule=out['rule'], d3=out['d3_due'], d4=out['d4_due'], d7=out['d7_due'], d8=out['d8_due'])}


K.form('report_8d', 'verify', K.fld('result', '验证结论', 'enum', enum={'effective': '有效', 'ineffective': '无效'}, default='effective'), K.fld('note', '验证说明', 'text'))


def capa_from(c, title, source, ref, defect=None, ncr=None, complaint=None, party='internal', owner=None):
    vals = {'title': title[:190], 'source': source, 'source_ref': ref, 'defect': defect, 'ncr': ncr, 'status': 'draft', 'party': party, 'owner': owner}
    if complaint:
        vals['complaint'] = complaint
    rid = db.insert(c, 'report_8d', vals, raw=True)
    refresh_8d(c, rid)
    return rid


# ───────────────────────── SCAR ─────────────────────────
@action('scar', 'respond')
def _scar_respond(c, r, body, user):
    if r['status'] not in ('issued',):
        raise HTTPException(409, _tr('当前状态不能做这一步'))
    resp = body.get('response') or r.get('response')
    if not (resp or '').strip():
        raise HTTPException(400, _tr('请填写供应商回复（8D）'))
    db.update(c, 'scar', r['id'], {'response': resp, 'status': 'responded', 'responded_at': clock.now(), 'stage': 'd6'}, raw=True)
    return {'msg': _tr('已登记供应商回复，待验证')}


@action('scar', 'verify_ok')
def _scar_ok(c, r, body, user):
    if r['status'] != 'responded':
        raise HTTPException(409, _tr('当前状态不能做这一步'))
    db.update(c, 'scar', r['id'], {'status': 'verified', 'verified_by': K.who(user), 'stage': 'd8'}, raw=True)
    return {'msg': _tr('验证通过，待归档')}


@action('scar', 'verify_ng')
def _scar_ng(c, r, body, user):
    if r['status'] != 'responded':
        raise HTTPException(409, _tr('当前状态不能做这一步'))
    db.update(c, 'scar', r['id'], {'status': 'issued', 'stage': 'd4', 'response': (r.get('response') or '') + '\n' + _tr('【验证不通过】') + (body.get('note') or '')}, raw=True)
    return {'msg': _tr('验证不通过，退回供应商重新回复')}


@action('scar', 'close')
def _scar_close(c, r, body, user):
    if r['status'] != 'verified':
        raise HTTPException(409, _tr('验证通过后才能关闭'))
    db.update(c, 'scar', r['id'], {'status': 'closed', 'closed_at': clock.now()}, raw=True)
    return {'msg': _tr('已关闭归档')}


K.states('scar', respond=['issued'], verify_ok=['responded'], verify_ng=['responded'], close=['verified'])
K.form('scar', 'respond', K.fld('response', '供应商回复（8D）', 'text'))
K.form('scar', 'verify_ng', K.fld('note', '不通过原因', 'text'))


def scar_from(c, supplier_name, problem, source_type, ref, material=None, ncr=None, severity='major', days=14):
    rid = db.insert(c, 'scar', {'supplier': supplier_name, 'problem': problem, 'source_type': source_type, 'source_ref': ref, 'material': material, 'ncr': ncr,
                                'severity': severity, 'issued': K.today(), 'due': K.today() + timedelta(days=days), 'status': 'issued', 'stage': 'd1'}, raw=True)
    return rid


# ───────────────────────── 保修 ─────────────────────────
@action('warranty_claim', 'ai_draft')
def _wc_ai(c, r, body, user):
    from . import ai_qms
    text, by = ai_qms.warranty_text(c, r)
    db.update(c, 'warranty_claim', r['id'], {'analysis': text, 'ai_generated': True}, raw=True)
    return {'msg': _tr('已起草失效分析与索赔结论（{by}），请工程师核对', by=_tr('大模型') if by == 'ai' else _tr('规则'))}


@action('warranty_claim', 'decide')
def _wc_decide(c, r, body, user):
    K.need(r, 'analyzing', 'decided')
    con = body.get('conclusion') or r.get('conclusion')
    if not con or con == 'pending':
        raise HTTPException(400, _tr('请选择分析结论'))
    liab = body.get('liability') or r.get('liability')
    if con in ('ntf', 'misuse') and liab in (None, '', 'pending'):
        liab = 'customer' if con == 'misuse' else 'none'
    vals = {'conclusion': con, 'cause': body.get('cause') or r.get('cause'), 'liability': liab, 'status': 'decided'}
    if body.get('accepted_amount') not in (None, ''):
        vals['accepted_amount'] = float(body['accepted_amount'])
    elif con in ('ntf', 'misuse') or liab in ('customer', 'none'):
        vals['accepted_amount'] = 0.0
    db.update(c, 'warranty_claim', r['id'], vals, raw=True)
    return {'msg': _tr('已判定：{v}', v=_tr(WC_CONCL.get(con, con)))}


@action('warranty_claim', 'settle')
def _wc_settle(c, r, body, user):
    K.need(r, 'decided')
    amt = float(body['accepted_amount']) if body.get('accepted_amount') not in (None, '') else float(r.get('accepted_amount') or 0)
    vals = {'accepted_amount': amt, 'status': 'settled'}
    msg = [_tr('理赔 {v:.2f} 元', v=amt)]
    if not r.get('copq_posted'):
        from . import metrics
        total = amt + float(r.get('analysis_cost') or 0)
        if total > 0:
            metrics.post_copq(c, 'external', _tr('保修索赔'), total, r['code'], material=r.get('material'), remark=r.get('failure_mode'))
            msg.append(_tr('已计外部失败成本 {v:.2f} 元', v=total))
        vals['copq_posted'] = True
    if r.get('liability') == 'supplier' and r.get('supplier'):
        sp = db.get(c, 'supplier', r['supplier'])
        sid = scar_from(c, sp['name'], _tr('保修 {code}：{v}', code=r['code'], v=r.get('failure_mode') or ''), 'warranty', r['code'], material=r.get('material'))
        msg.append(_tr('已向 {s} 发 SCAR {code}（索赔追偿）', s=sp['name'], code=db.get(c, 'scar', sid)['code']))
    db.update(c, 'warranty_claim', r['id'], vals, raw=True)
    return {'msg': _tr('，').join(msg)}


@action('warranty_claim', 'to8d')
def _wc_8d(c, r, body, user):
    if r.get('report_8d'):
        raise HTTPException(409, _tr('已经发起过 8D'))
    rid = capa_from(c, _tr('保修失效：{v}（{code}）', v=r.get('failure_mode') or '', code=r['code']), 'warranty', r['code'], complaint=r.get('complaint'))
    db.update(c, 'warranty_claim', r['id'], {'report_8d': rid}, raw=True)
    return {'msg': _tr('已发起 8D'), 'id': rid}


@action('warranty_claim', 'close')
def _wc_close(c, r, body, user):
    K.need(r, 'settled', 'decided')
    db.update(c, 'warranty_claim', r['id'], {'status': 'closed'}, raw=True)
    return {'msg': _tr('已关闭')}


K.states('warranty_claim', ai_draft=['analyzing', 'decided'], decide=['analyzing', 'decided'], settle=['decided'], to8d=['analyzing', 'decided', 'settled'],
         close=['decided', 'settled'])
K.form('warranty_claim', 'decide', K.fld('conclusion', '分析结论', 'enum', enum={'true': '真失效', 'ntf': '未复现（NTF）', 'misuse': '使用不当'}),
       K.fld('cause', '原因类别', 'enum', enum={'process': '工艺问题', 'material': '原料问题', 'design': '设计问题', 'supplier': '外购件', 'usage': '使用问题', 'unknown': '未定'}),
       K.fld('liability', '责任', 'enum', enum={'us': '我方', 'supplier': '供应商', 'customer': '客户', 'shared': '共同', 'none': '无责'}),
       K.fld('accepted_amount', '理赔金额'))
K.form('warranty_claim', 'settle', K.fld('accepted_amount', '理赔金额'))


# ───────────────────────── 经验教训 ─────────────────────────
@action('lesson_learned', 'extract')
def _ll_extract(c, r, body, user):
    r8 = db.get(c, 'report_8d', r['report_8d']) if r.get('report_8d') else db.get(c, 'report_8d', code=r.get('source_ref')) if r.get('source_ref') else None
    if not r8:
        raise HTTPException(400, _tr('请先选来源 8D 报告'))
    from . import ai_qms
    d, by = ai_qms.lesson_extract(c, r8)
    vals = {'report_8d': r8['id'], 'source_ref': r8['code'], 'failure_mode': d['failure_mode'][:190] or r.get('failure_mode'), 'root_cause': d['root_cause'],
            'action': d['action'], 'ai_generated': True}
    if not r.get('product') and r8.get('ncr'):
        n = db.get(c, 'ncr', r8['ncr'])
        wo = db.get(c, 'work_order', n['work_order']) if n and n.get('work_order') else None
        vals['product'] = (n or {}).get('material') or (wo or {}).get('product')
    db.update(c, 'lesson_learned', r['id'], vals, raw=True)
    return {'msg': _tr('已从 {code} 提炼失效模式、根因和措施（{by}）', code=r8['code'], by=_tr('大模型') if by == 'ai' else _tr('规则'))}


@action('lesson_learned', 'writeback')
def _ll_writeback(c, r, body, user):
    if not r.get('pfmea'):
        raise HTTPException(400, _tr('请先选要回写的 FMEA'))
    pt = TABLES['pfmea_row']
    rows = db.rows(c, 'pfmea_row', pt.c.pfmea == r['pfmea'])
    fm = (r.get('failure_mode') or '').strip()
    hit = next((x for x in rows if (x.get('failure_mode') or '').strip().lower() == fm.lower()), None)
    note = _tr('【经验教训 {code}】', code=r['code'])
    if hit:
        vals = {'cause': ((hit.get('cause') or '') + (_tr('；') if hit.get('cause') else '') + (r.get('root_cause') or ''))[:190],
                'actions': ((hit.get('actions') or '') + '\n' + note + (r.get('action') or '')).strip()[:4000]}
        db.update(c, 'pfmea_row', hit['id'], vals, raw=True)
        rid = hit['id']
        msg = _tr('已补进 PFMEA 条目（失效模式相同）')
    else:
        seq = max([x.get('seq') or 0 for x in rows] or [0]) + 10
        rid = db.insert(c, 'pfmea_row', {'pfmea': r['pfmea'], 'seq': seq, 'failure_mode': fm[:190], 'cause': (r.get('root_cause') or '')[:190],
                                         'prevention': (r.get('action') or '')[:190], 'actions': note + (r.get('action') or ''), 'severity': 7, 'occurrence': 3,
                                         'detection': 4, 'action_status': 'open'}, raw=True)
        msg = _tr('已在 PFMEA 新增条目（S7 / O3 / D4，请评审）')
    h = crud.HOOKS.get(('pfmea_row', 'after_save'))
    if h:
        h(c, rid, user)
    recount_fmea(c, r['pfmea'])
    db.update(c, 'lesson_learned', r['id'], {'pfmea_row': rid, 'fmea_status': 'done'}, raw=True)
    return {'msg': msg}


def _similar_products(c, r):
    mt = TABLES['material']
    fam = (r.get('family') or '').strip()
    out = []
    if fam:
        out = db.rows(c, 'material', sa.or_(mt.c.name.ilike(f'%{fam}%'), mt.c.code.ilike(f'%{fam}%'), mt.c.spec.ilike(f'%{fam}%')), mt.c.mtype.in_(('fg', 'semi')), limit=20)
    if r.get('product'):
        out = [x for x in out if x['id'] != r['product']]
    return out


@action('lesson_learned', 'deploy')
def _ll_deploy(c, r, body, user):
    have = {(x.get('product'), x.get('line'), x['target']) for x in db.rows(c, 'lesson_deploy', lesson=r['id'])}
    due = K.today() + timedelta(days=int(body.get('days') or 30))
    n = 0
    for m in _similar_products(c, r):
        key = (m['id'], None, f"{m['code']} {m['name']}")
        if key not in have:
            db.insert(c, 'lesson_deploy', {'lesson': r['id'], 'target': key[2], 'product': m['id'], 'due': due, 'status': 'open'}, raw=True)
            n += 1
    # 没有同族产品时，横向展开到各条产线（同样的工艺风险）
    for ln in ([] if n or body.get('products_only') else db.rows(c, 'line', order=TABLES['line'].c.code)):
        key = (None, ln['id'], f"{ln['code']} {ln['name']}")
        if key not in have:
            db.insert(c, 'lesson_deploy', {'lesson': r['id'], 'target': key[2], 'line': ln['id'], 'due': due, 'status': 'open'}, raw=True)
            n += 1
    if not n and not have:
        raise HTTPException(409, _tr('没找到可以横向展开的同族产品或产线：请填"适用产品族"，或在横向展开里手工加对象'))
    db.update(c, 'lesson_learned', r['id'], {'deploy_status': 'doing'}, raw=True)
    K.notify(c, 'engineer', _tr('经验教训 {code} 横向展开：{n} 项待落实', code=r['code'], n=n), r.get('failure_mode') or '', link=f"/e/lesson_learned?id={r['id']}")
    return {'msg': _tr('已生成 {n} 项横向展开任务', n=n)}


def _deploy_refresh(c, lesson_id):
    rows = db.rows(c, 'lesson_deploy', lesson=lesson_id)
    if rows and all(x['status'] in ('done', 'na') for x in rows):
        db.update(c, 'lesson_learned', lesson_id, {'deploy_status': 'done'}, raw=True)


@action('lesson_deploy', 'done')
def _ld_done(c, r, body, user):
    db.update(c, 'lesson_deploy', r['id'], {'status': 'done', 'evidence': body.get('evidence') or r.get('evidence')}, raw=True)
    _deploy_refresh(c, r['lesson'])
    return {'msg': _tr('已确认落实')}


@K.on_save('lesson_deploy')
def _ld_saved(c, rid, user, op):
    r = db.get(c, 'lesson_deploy', rid)
    _deploy_refresh(c, r['lesson'])


K.form('lesson_deploy', 'done', K.fld('evidence', '落实证据', 'text'))
K.states('lesson_deploy', done=['open'])


@action('lesson_learned', 'publish')
def _ll_publish(c, r, body, user):
    if not (r.get('root_cause') or '').strip() or not (r.get('action') or '').strip():
        raise HTTPException(400, _tr('根因和措施填完才能发布'))
    content = _tr('## 失效模式\n{fm}\n\n## 根因\n{rc}\n\n## 措施\n{ac}\n\n来源：{src} {ref}；适用产品族：{fam}', fm=r['failure_mode'], rc=r['root_cause'], ac=r['action'],
                  src=r.get('source') or '', ref=r.get('source_ref') or '', fam=r.get('family') or '—')
    title = _tr('经验教训 {code}：{fm}', code=r['code'], fm=r['failure_mode'])[:190]
    if r.get('kb_doc') and db.get(c, 'kb_doc', r['kb_doc']):
        db.update(c, 'kb_doc', r['kb_doc'], {'title': title, 'content': content, 'updated': clock.now()}, raw=True)
        kid = r['kb_doc']
    else:
        kid = db.insert(c, 'kb_doc', {'title': title, 'tags': _tr('经验教训') + (',' + r['family'] if r.get('family') else ''), 'content': content, 'kind': 'standard',
                                      'product': r.get('product'), 'updated': clock.now()}, raw=True)
    db.update(c, 'lesson_learned', r['id'], {'kb_doc': kid, 'status': 'published'}, raw=True)
    return {'msg': _tr('已发布到知识库（AI 助手和知识库问答可以检索到）')}


K.states('lesson_learned', extract=['draft'], writeback=['draft', 'published'], deploy=['draft', 'published'], publish=['draft', 'published'])
K.form('lesson_learned', 'deploy', K.fld('days', '完成期限（天）', 'int', default='30'))


# ───────────────────────── 召回事件 ─────────────────────────
def _recall_seeds(c, r):
    from ..services import complaint as CM
    s = {'sns': set(CM._split(r.get('sns'))), 'lots': set(CM._split(r.get('lots'))), 'packages': set(), 'loads': set()}
    if r.get('complaint'):
        cm = db.get(c, 'complaint', r['complaint'])
        if cm:
            for k, v in CM.seeds(c, cm).items():
                s[k] |= set(v)
    return s


@action('recall_event', 'analyze')
def _rc_analyze(c, r, body, user):
    from ..services import complaint as CM
    s = _recall_seeds(c, r)
    if not any(s.values()):
        raise HTTPException(400, _tr('请先填零件码 / 批次，或关联客户投诉'))
    imp = CM.analyze(c, s['sns'], s['lots'], s['packages'], s['loads'], r.get('material'))
    scope = _tr('批次 {h} 个 · 零件 {p} 件 · 已发运 {s}（{k} 个客户）· 在厂 {i}', h=len(imp['heats']), p=imp['parts_total'], s=imp['shipped']['count'],
                k=len(imp['shipped']['customers']), i=imp['in_house']['count'])
    db.update(c, 'recall_event', r['id'], {'impact': imp, 'scope': scope, 'status': 'analyzing' if r['status'] == 'open' else r['status']}, raw=True)
    return {'msg': scope}


@action('recall_event', 'contain')
def _rc_contain(c, r, body, user):
    imp = K.jl(r.get('impact')) or None
    if not imp:
        _rc_analyze(c, r, {}, user)
        imp = db.get(c, 'recall_event', r['id'])['impact']
    hook = crud.HOOKS.get(('lot_hold', 'after_save'))
    n = 0
    for lot in imp.get('heats') or []:
        if db.get(c, 'lot_hold', lot=lot, status='hold'):
            continue
        hid = db.insert(c, 'lot_hold', {'lot': lot, 'material': r.get('material'), 'reason': _tr('召回 {code}：{v}', code=r['code'], v=(r.get('title') or '')[:60])})
        if hook:
            hook(c, hid, user)
        n += 1
    db.update(c, 'recall_event', r['id'], {'holds': (r.get('holds') or 0) + n, 'status': 'containing'}, raw=True)
    return {'msg': _tr('已冻结 {n} 个批次', n=n)}


@action('recall_event', 'notify')
def _rc_notify(c, r, body, user):
    imp = K.jl(r.get('impact')) or {}
    txt = _tr('{t}\n影响：{s}\n已发运客户：{cs}', t=r.get('title') or '', s=r.get('scope') or '—', cs=', '.join((imp.get('shipped') or {}).get('customers') or {}) or '—')
    n = K.notify(c, 'qc,manager,warehouse,sales', _tr('召回 / 安全事件 {code}', code=r['code']), txt, level='urgent' if r.get('severity') == 'critical' else 'warn',
                 link=f"/e/recall_event?id={r['id']}")
    return {'msg': _tr('已通知 {n} 个角色', n=n)}


@action('recall_event', 'close')
def _rc_close(c, r, body, user):
    if not (r.get('actions') or '').strip():
        raise HTTPException(400, _tr('请先填写处理措施'))
    db.update(c, 'recall_event', r['id'], {'status': 'closed'}, raw=True)
    return {'msg': _tr('已关闭')}


K.states('recall_event', analyze=['open', 'analyzing', 'containing'], contain=['open', 'analyzing', 'containing'], notify=['open', 'analyzing', 'containing'],
         close=['analyzing', 'containing'])


# ───────────────────────── 产品安全特性 ─────────────────────────
def sync_safety(c, product=None) -> int:
    """PFMEA / 控制计划里的关键特性 CC → 安全特性台账（没登记的补上）。"""
    n = 0
    pf = TABLES['pfmea']
    for f in db.rows(c, 'pfmea', *( [pf.c.product == product] if product else [])):
        if not f.get('product'):
            continue
        for row in db.rows(c, 'pfmea_row', pfmea=f['id'], special='CC'):
            if db.get(c, 'product_safety', pfmea_row=row['id']):
                continue
            ci = db.get(c, 'cp_item', pfmea_row=row['id'])
            code = f"PS-{f['code']}-{row['seq'] or row['id']}"
            if db.get(c, 'product_safety', code=code):
                continue
            spec = (f"{row['lo']}~{row['hi']} {row.get('unit') or ''}".strip() if row.get('lo') is not None or row.get('hi') is not None else (row.get('product_char') or ''))
            db.insert(c, 'product_safety', {'code': code, 'product': f['product'], 'description': (row.get('product_char') or row.get('failure_mode') or row.get('char') or '')[:190],
                                            'spec': spec[:190], 'control': ((ci or {}).get('control_method') or row.get('prevention') or '')[:190],
                                            'insp': ((ci or {}).get('method') or row.get('detection_ctrl') or '')[:190], 'pfmea_row': row['id'], 'cp_item': (ci or {}).get('id'),
                                            'char': row.get('char'), 'fmea_ref': f"{f['code']} #{row['seq'] or row['id']}", 'status': 'pending'}, raw=True)
            n += 1
    return n


def refresh_safety(c, r):
    vals = {}
    if r.get('pfmea_row'):
        row = db.get(c, 'pfmea_row', r['pfmea_row'])
        f = db.get(c, 'pfmea', row['pfmea']) if row else None
        if f:
            vals['fmea_ref'] = f"{f['code']} #{row['seq'] or row['id']}"
        if row and not r.get('char'):
            vals['char'] = row.get('char')
    ch = vals.get('char') or r.get('char')
    if ch:
        vt, rt = TABLES['insp_value'], TABLES['insp_record']
        last = c.execute(sa.select(vt.c.ok, rt.c.time, vt.c.created_at).join(rt, rt.c.id == vt.c.record).where(vt.c.char == ch).order_by(vt.c.id.desc()).limit(1)).first()
        if last:
            vals['last_check'] = last[1] or last[2]
            vals['last_result'] = 'OK' if last[0] is not False else 'NG'
            vals['status'] = 'controlled' if last[0] is not False else 'risk'
    if vals:
        db.update(c, 'product_safety', r['id'], vals, raw=True)
    return vals


@K.on_save('product_safety')
def _ps_saved(c, rid, user, op):
    refresh_safety(c, db.get(c, 'product_safety', rid))


@action('product_safety', 'refresh')
def _ps_refresh(c, r, body, user):
    n = sync_safety(c, r['product'])
    v = refresh_safety(c, r)
    return {'msg': _tr('最近检测：{t}（{res}）', t=db.jsonable(v.get('last_check')) or '—', res=v.get('last_result') or '—')
            + (_tr('；从 PFMEA 同步了 {n} 条关键特性', n=n) if n else '')}


# ───────────────────────── 法规符合性 / 检验依据：到期状态 ─────────────────────────
def expiry_state(d, warn_days=60, valid='valid'):
    d = K.as_date(d)
    if not d:
        return valid
    left = (d - K.today()).days
    return 'expired' if left < 0 else 'expiring' if left <= warn_days else valid


@K.on_save('reg_compliance')
def _rg_saved(c, rid, user, op):
    r = db.get(c, 'reg_compliance', rid)
    st = 'fail' if r.get('result') == 'fail' else 'partial' if r.get('result') == 'partial' else expiry_state(r.get('expiry'))
    if st != r.get('status'):
        db.update(c, 'reg_compliance', rid, {'status': st}, raw=True)


@K.on_save('insp_basis')
def _basis_saved(c, rid, user, op):
    r = db.get(c, 'insp_basis', rid)
    if r.get('status') == 'obsolete':
        return
    st = expiry_state(r.get('expiry'))
    if st != r.get('status'):
        db.update(c, 'insp_basis', rid, {'status': st}, raw=True)


@action('insp_basis', 'obsolete')
def _basis_obsolete(c, r, body, user):
    db.update(c, 'insp_basis', r['id'], {'status': 'obsolete'}, raw=True)
    return {'msg': _tr('已作废')}


K.states('insp_basis', obsolete=['valid', 'expiring', 'expired'])


def refresh_expiry(c) -> int:
    n = 0
    for ent in ('reg_compliance', 'insp_basis'):
        for r in db.rows(c, ent):
            if ent == 'insp_basis' and r.get('status') == 'obsolete':
                continue
            st = ('fail' if r.get('result') == 'fail' else 'partial' if r.get('result') == 'partial' else expiry_state(r.get('expiry'))) if ent == 'reg_compliance' \
                else expiry_state(r.get('expiry'))
            if st != r.get('status'):
                db.update(c, ent, r['id'], {'status': st}, raw=True)
                n += 1
                if st in ('expiring', 'expired') and ent == 'reg_compliance':
                    K.notify(c, 'qc', _tr('法规符合性 {code} {v}（到期 {d}）', code=r['code'], v=_tr('已过期') if st == 'expired' else _tr('临近到期'), d=r.get('expiry')), '',
                             level='warn', link=f"/e/reg_compliance?id={r['id']}")
    return n


# ───────────────────────── CSR 文件 ─────────────────────────
def recount_csr(c, did):
    rows = db.rows(c, 'csr', csr_doc=did)
    db.update(c, 'csr_doc', did, {'n_clauses': len(rows), 'n_pending': sum(1 for x in rows if (x.get('clause_status') or 'pending') == 'pending')}, raw=True)


@action('csr_doc', 'recount')
def _csr_recount(c, r, body, user):
    recount_csr(c, r['id'])
    r2 = db.get(c, 'csr_doc', r['id'])
    return {'msg': _tr('条款 {n} 条，待处理 {p} 条', n=r2['n_clauses'], p=r2['n_pending'])}


@K.on_save('csr')
def _csr_saved(c, rid, user, op):
    r = db.get(c, 'csr', rid)
    if r.get('csr_doc'):
        recount_csr(c, r['csr_doc'])


@K.on_save('csr_doc')
def _csr_doc_saved(c, rid, user, op):
    recount_csr(c, rid)


# ───────────────────────── PFMEA / 控制计划统计列、LPA 得分 ─────────────────────────
def recount_fmea(c, fid):
    rows = db.rows(c, 'pfmea_row', pfmea=fid)
    db.update(c, 'pfmea', fid, {'n_modes': len({(x.get('failure_mode') or '').strip() for x in rows if x.get('failure_mode')}),
                                'n_h': sum(1 for x in rows if x.get('ap') == 'H'), 'n_m': sum(1 for x in rows if x.get('ap') == 'M'),
                                'n_l': sum(1 for x in rows if x.get('ap') == 'L')}, raw=True)


def recount_cp(c, pid):
    rows = db.rows(c, 'cp_item', plan=pid)
    db.update(c, 'control_plan', pid, {'n_items': len(rows), 'n_spc': sum(1 for x in rows if 'SPC' in (x.get('control_method') or '').upper())}, raw=True)


@K.on_save('pfmea_row')
def _fr_saved(c, rid, user, op):
    r = db.get(c, 'pfmea_row', rid)
    if r:
        recount_fmea(c, r['pfmea'])


@K.on_save('cp_item')
def _ci_saved(c, rid, user, op):
    r = db.get(c, 'cp_item', rid)
    if r:
        recount_cp(c, r['plan'])


@action('pfmea', 'recount')
def _pf_recount(c, r, body, user):
    recount_fmea(c, r['id'])
    x = db.get(c, 'pfmea', r['id'])
    return {'msg': _tr('失效模式 {n}：高 {h} / 中 {m} / 低 {l}', n=x['n_modes'], h=x['n_h'], m=x['n_m'], l=x['n_l'])}


@action('control_plan', 'recount')
def _cp_recount(c, r, body, user):
    recount_cp(c, r['id'])
    x = db.get(c, 'control_plan', r['id'])
    return {'msg': _tr('控制项 {n}，SPC {s}', n=x['n_items'], s=x['n_spc'])}


@K.on_action('pfmea', 'derive_cp')
def _pf_derived(c, row, body, user, res):
    for cp in db.rows(c, 'control_plan', pfmea=row['id']):
        recount_cp(c, cp['id'])


@K.on_action('lpa_audit', 'finish')
def _lpa_score(c, row, body, user, res):
    a = db.get(c, 'lpa_audit', row['id'])
    n = a.get('n_items') or 0
    db.update(c, 'lpa_audit', a['id'], {'score': round((n - (a.get('n_ng') or 0)) / n * 100, 1) if n else None}, raw=True)
