"""诊断案例、维护建议、故障模式、关键度：

  诊断案例   多条告警并成一次调查（同一设备同一时间只开一个案例：告警规则动作“报警 + 诊断案例”自动并入进行中的案例）；
             AI 汇总证据（告警、劣化特征、预测、维修履历）并推荐故障模式（规则：现象 / 数据特征关键字匹配；配了大模型再润色）；提维护建议、关闭（结论 + 原因码 + 避免停机小时）、合并
  维护建议   告警 / 案例 / 预测的统一处置出口：提交 → 审核 → 下推 EAM（docflow MS-WX 维修工单 / MS-BY 保养工单）→ 回写 EAM 单号与状态 → 完成（同时关预测结果）
  故障模式   命中 / 误报次数按已关闭案例统计
  关键度     五个维度（生产 / 安全 / 质量 / 维修成本 / 无冗余，1～5 分，空 = 按设备等级 / 安全等级推）加权 → A / B / C；可用公式覆盖
"""
from ..i18n import _tr
import re
from datetime import timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import crud, db
from ..crud import action
from ..schema import TABLES
from .common import deleted, fnum, llm_json, need, notify, now, saved, state, who

OPEN = ('investigating', 'suggested')
WORD = re.compile('[a-z]{3,}|[' + chr(0x4e00) + '-' + chr(0x9fff) + ']{2}')          # 英文词 / 两个汉字一组
COLON = re.compile('[:' + chr(0xff1a) + ']')
LV_RANK = {'info': 1, 'warn': 2, 'critical': 3}


# ───────────────────────── 诊断案例 ─────────────────────────
def open_case(c, eid):
    ct = TABLES['phm_case']
    r = db.rows(c, 'phm_case', ct.c.equipment == eid, ct.c.status.in_(OPEN), order=ct.c.id.desc(), limit=1)
    return r[0] if r else None


def case_counts(c, cid):
    al = db.rows(c, 'phm_case_alarm', case=cid)
    top = max((x.get('level') for x in al if x.get('level')), key=lambda v: LV_RANK.get(v, 0), default=None)
    db.update(c, 'phm_case', cid, {'alarms': len(al), 'top_level': top}, raw=True)


@saved('phm_case')
def _case_saved(c, rid, user, op):
    k = db.get(c, 'phm_case', rid)
    if op == 'create':
        ct = TABLES['phm_case']
        other = db.rows(c, 'phm_case', ct.c.equipment == k['equipment'], ct.c.status.in_(OPEN), ct.c.id != rid, limit=1)
        if other:
            raise HTTPException(400, _tr('这台设备已有进行中的诊断案例 {code}，同一设备同一时间只开一个：把告警并入它', code=other[0]['code']))
        db.update(c, 'phm_case', rid, {'opened_at': k.get('opened_at') or now(), 'owner': k.get('owner') or who(user), 'status': 'investigating'}, raw=True)


@saved('phm_case_alarm')
def _ca_saved(c, rid, user, op):
    x = db.get(c, 'phm_case_alarm', rid)
    if x.get('alarm') and not x.get('msg'):
        a = db.get(c, 'alarm', x['alarm'])
        db.update(c, 'phm_case_alarm', rid, {'msg': (a or {}).get('msg'), 't': (a or {}).get('start') or now(), 'level': x.get('level') or 'warn'}, raw=True)
    case_counts(c, x['case'])


@deleted('phm_case_alarm')
def _ca_deleted(c, row):
    case_counts(c, row['case'])


def on_alarm(c, alarm, rule=None) -> int:
    """告警规则动作“报警 + 诊断案例”：并入这台设备进行中的案例，没有就开一个。返回案例 id。"""
    k = open_case(c, alarm['equipment'])
    if not k:
        eq = db.get(c, 'equipment', alarm['equipment'])
        cid = db.insert(c, 'phm_case', {'title': _tr('{e} {r}', e=(eq or {}).get('code') or '', r=(rule or {}).get('name') or (alarm.get('msg') or '')[:40]),
                                        'equipment': alarm['equipment'], 'status': 'investigating', 'opened_at': now(), 'owner': _tr('系统')})
        notify(c, _tr('新诊断案例：{t}', t=db.get(c, 'phm_case', cid)['title']), role='maint', level='warn', link=f'/e/phm_case?id={cid}')
    else:
        cid = k['id']
    if not db.get(c, 'phm_case_alarm', case=cid, alarm=alarm['id']):
        db.insert(c, 'phm_case_alarm', {'case': cid, 'alarm': alarm['id'], 'rule': (rule or {}).get('id'), 't': alarm.get('start') or now(),
                                        'level': (rule or {}).get('level') or 'warn', 'msg': alarm.get('msg')}, raw=True)
    case_counts(c, cid)
    return cid


def recommend_modes(c, k, texts) -> list:
    """故障模式推荐（规则版）：案例的告警内容、劣化特征和故障模式的现象 / 数据特征 / 名称按词重叠打分；同设备分类优先。"""
    eq = db.get(c, 'equipment', k['equipment']) or {}
    hay = ' '.join(texts).lower()
    words = set(WORD.findall(hay))
    out_ = []
    for fm in db.rows(c, 'fault_mode'):
        src = ' '.join(str(fm.get(f) or '') for f in ('name', 'symptoms', 'features', 'part_type')).lower()
        fw = set(WORD.findall(src))
        hit = len(words & fw)
        if fm.get('category') and fm['category'] == eq.get('category'):
            hit += 1
        if hit:
            out_.append((hit, fm))
    out_.sort(key=lambda x: -x[0])
    return [{'id': fm['id'], 'code': fm['code'], 'name': fm['name'], 'score': s, 'handling': fm.get('handling')} for s, fm in out_[:3]]


@action('phm_case', 'summarize')
def _case_summarize(c, r, body, user):
    """汇总证据：告警（按规则 / 内容计数）、近 7 天偏离最大的特征、进行中的预测、近 90 天维修；推荐故障模式、首要假设、置信度。"""
    from . import phm
    t = now()
    alarms = db.rows(c, 'phm_case_alarm', case=r['id'], order=TABLES['phm_case_alarm'].c.t)
    ev = []
    by = {}
    for a in alarms:
        key = COLON.split(a.get('msg') or '')[0] if a.get('msg') else ''
        by[key] = by.get(key, 0) + 1
    for k_, n in sorted(by.items(), key=lambda kv: -kv[1]):
        ev.append(('alarm', _tr('{m}（{n} 次）', m=k_ or _tr('告警'), n=n), n))
    feats = []
    pts = phm.eq_points(c, r['equipment'])
    for f in db.rows(c, 'phm_feature', status='active'):
        ser, name = phm.daily_series(c, f, r['equipment'], 30, pts=pts)
        if len(ser) < 8:
            continue
        base = sum(v for _, v in ser[:7]) / 7
        cur = sum(v for _, v in ser[-7:]) / len(ser[-7:])
        dev = (cur - base) / abs(base) if abs(base) > 1e-9 else 0
        if abs(dev) >= 0.1:
            feats.append((abs(dev), f, name, cur, base, dev))
    feats.sort(key=lambda x: -x[0])
    for _, f, name, cur, base, dev in feats[:3]:
        ev.append(('feature', _tr('{f}（{p}）近 7 天 {c:.3g}，基准 {b:.3g}，偏离 {d:+.0%}', f=f['name'], p=name, c=cur, b=base, d=dev), round(dev, 4)))
    pt = TABLES['phm_prediction']
    for p in db.rows(c, 'phm_prediction', pt.c.equipment == r['equipment'], pt.c.status.in_(('pending', 'suggested'))):
        ev.append(('prediction', _tr('预测 {code}：{part} 剩余寿命 {d} 天，风险 {k}', code=p['code'], part=p.get('part') or '', d=p.get('rul_days') if p.get('rul_days') is not None else '—',
                                     k=_tr(phm.RISK_L.get(p.get('risk') or 'low', ''))), p.get('rul_days')))
    rt = TABLES['repair_order']
    for ro in db.rows(c, 'repair_order', rt.c.equipment == r['equipment'], rt.c.reported_at >= t - timedelta(days=90), order=rt.c.reported_at.desc(), limit=3):
        ev.append(('repair', _tr('维修 {code}（{d}）：{f}', code=ro['code'], d=db.jsonable(ro['reported_at'])[:10], f=ro.get('fault') or ''), None))
    have = {(x['kind'], x['content']) for x in db.rows(c, 'phm_case_evidence', case=r['id'])}
    for kind, txt, val in ev:
        if (kind, txt[:190]) not in have:
            db.insert(c, 'phm_case_evidence', {'case': r['id'], 'kind': kind, 'content': txt[:190], 'value': val if isinstance(val, (int, float)) else None, 't': t}, raw=True)
    modes = recommend_modes(c, r, [a.get('msg') or '' for a in alarms] + [f[1]['name'] + ' ' + (f[2] or '') for f in feats] + [r.get('title') or ''])
    top = modes[0] if modes else None
    conf = round(min(0.95, 0.35 + 0.1 * len(alarms) + 0.15 * len(feats[:3]) + (0.1 if top else 0)), 2)
    hyp = _tr('疑似{m}', m=top['name']) if top else (_tr('{f}持续劣化', f=feats[0][1]['name']) if feats else _tr('证据不足，继续观察'))
    summary = _tr('告警 {a} 条；劣化特征 {f} 个；进行中预测 {p} 个；近 90 天维修 {r} 次。首要假设：{h}。', a=len(alarms), f=len(feats[:3]),
                  p=sum(1 for x in ev if x[0] == 'prediction'), r=sum(1 for x in ev if x[0] == 'repair'), h=hyp)
    by_ = 'rule'
    js = None if (body or {}).get('rule_only') else llm_json(_tr('设备诊断案例的证据如下，请给出简洁的诊断结论（失效原因、首要假设）。证据：\n{e}\n候选故障模式：{m}\n输出 JSON：{{"cause":"…","hypothesis":"…","summary":"…"}}',
                      e='\n'.join(x[1] for x in ev), m=_tr('、').join(m['name'] for m in modes)))
    vals = {'summary': summary, 'hypothesis': hyp[:190], 'confidence': conf, 'fault_mode': (top or {}).get('id') or r.get('fault_mode')}
    if isinstance(js, dict) and js.get('hypothesis'):
        by_ = 'llm'
        vals.update(hypothesis=str(js['hypothesis'])[:190], cause=str(js.get('cause') or '')[:190] or r.get('cause'), summary=(str(js.get('summary') or '') or summary)[:2000])
    elif top and not r.get('cause'):
        vals['cause'] = (db.get(c, 'fault_mode', top['id']) or {}).get('mechanism', '')[:190] or None
    db.update(c, 'phm_case', r['id'], vals, raw=True)
    return {'msg': (_tr('大模型') if by_ == 'llm' else _tr('规则')) + _tr('：{s}', s=vals['summary'][:200]), 'modes': modes, 'by': by_}


@action('phm_case', 'suggest')
def _case_suggest(c, r, body, user):
    state(r, 'investigating')
    fm = db.get(c, 'fault_mode', r['fault_mode']) if r.get('fault_mode') else None
    act_ = body.get('action') or (fm or {}).get('handling') or r.get('hypothesis') or r['title']
    sid = db.insert(c, 'maint_suggestion', {'stype': body.get('stype') or 'repair', 'source': 'case', 'source_no': r['code'], 'case': r['id'], 'equipment': r['equipment'],
                                            'action': act_, 'priority': 'urgent' if r.get('top_level') == 'critical' else 'important', 'status': 'pending',
                                            'submitted_at': now(), 'due': now() + timedelta(days=3)})
    db.update(c, 'phm_case', r['id'], {'status': 'suggested', 'suggestion': sid}, raw=True)
    s = db.get(c, 'maint_suggestion', sid)
    notify(c, _tr('维护建议 {code} 待审核', code=s['code']), role='maint', link=f'/e/maint_suggestion?id={sid}')
    return {'msg': _tr('已提维护建议 {code}', code=s['code']), 'id': sid, 'url': f'/e/maint_suggestion?id={sid}'}


def mode_stats(c, fm_id):
    if not fm_id:
        return
    ct = TABLES['phm_case']
    rows = db.rows(c, 'phm_case', ct.c.fault_mode == fm_id, ct.c.status == 'closed')
    db.update(c, 'fault_mode', fm_id, {'hits': sum(1 for k in rows if k.get('conclusion') in ('confirmed', 'avoided')),
                                       'false_hits': sum(1 for k in rows if k.get('conclusion') == 'false_alarm')}, raw=True)


@action('phm_case', 'close')
def _case_close(c, r, body, user):
    state(r, 'investigating', 'suggested')
    con = body.get('conclusion') or 'avoided'
    need(con in ('confirmed', 'avoided', 'false_alarm', 'watch'), _tr('关闭结论不对'))
    rs = db.get(c, 'disposal_reason', int(body['reason'])) if body.get('reason') else None
    if con == 'false_alarm':
        need(rs and rs['category'] == 'false_alarm', _tr('误报要选“误报”类的处置原因'))
    else:
        need(rs, _tr('请选处置原因'))
    fm = db.get(c, 'fault_mode', r['fault_mode']) if r.get('fault_mode') else None
    av = fnum(body.get('avoided_h'), 0) or (fnum((fm or {}).get('downtime_h'), 0) if con == 'avoided' else 0)
    db.update(c, 'phm_case', r['id'], {'status': 'closed', 'conclusion': con, 'reason': rs['id'], 'avoided_h': av or None, 'closed_at': now(),
                                       'feedback': body.get('feedback') or r.get('feedback')}, raw=True)
    for a in db.rows(c, 'phm_case_alarm', case=r['id']):
        al = db.get(c, 'alarm', a['alarm']) if a.get('alarm') else None
        if al and not al.get('ack_by'):
            db.update(c, 'alarm', al['id'], {'ack_by': who(user), 'ack_at': now(), 'note': _tr('案例 {code} 已关闭', code=r['code'])}, raw=True)
    mode_stats(c, r.get('fault_mode'))
    return {'msg': _tr('案例已关闭')}


@action('phm_case', 'merge')
def _case_merge(c, r, body, user):
    state(r, 'investigating', 'suggested')
    tid = int(body.get('target') or 0)
    need(tid and tid != r['id'], _tr('请选要合并到的案例'))
    tgt = db.get(c, 'phm_case', tid)
    need(tgt and tgt['status'] in OPEN, _tr('目标案例不是进行中的'))
    for a in db.rows(c, 'phm_case_alarm', case=r['id']):
        db.update(c, 'phm_case_alarm', a['id'], {'case': tid}, raw=True)
    for e in db.rows(c, 'phm_case_evidence', case=r['id']):
        db.update(c, 'phm_case_evidence', e['id'], {'case': tid}, raw=True)
    db.update(c, 'phm_case', r['id'], {'status': 'merged', 'merged_into': tid, 'closed_at': now()}, raw=True)
    case_counts(c, tid)
    case_counts(c, r['id'])
    return {'msg': _tr('已合并到 {code}', code=tgt['code'])}


# ───────────────────────── 维护建议 → EAM ─────────────────────────
def register_flows():
    from .. import docflow
    from .flows_eam import L
    docflow.rule('MS-WX', L['MS-WX'], source='maint_suggestion', target='repair_order',
                 head={'equipment': 'equipment', 'fault': lambda s: (s.get('action') or '')[:190] or _tr('维护建议 {code}', code=s.get('code')), 'reported_by': ('=', 'PHM'),
                       'reported_at': lambda s: now(), 'level': lambda s: 'urgent' if s.get('priority') == 'urgent' else 'normal', 'status': ('=', 'reported'),
                       'src_biz': ('=', 'phm'), 'req_type': lambda s: 'improve' if s.get('stype') == 'inspect' else 'breakdown', 'approval': ('=', 'approved'),
                       'expect_by': 'due', 'suggestion': '@id'}, multi=False)
    docflow.rule('MS-BY', L['MS-BY'], source='maint_suggestion', target='maint_record',
                 head={'kind': ('=', 'maint'), 'source': lambda s: 'predict' if s.get('source') == 'prediction' else 'suggestion', 'status': ('=', 'pending'),
                       'equipment': 'equipment', 'plan_time': lambda s: now(), 'due_time': lambda s: s.get('due') or now() + timedelta(days=3),
                       'notes': lambda s: (s.get('action') or '')[:190], 'suggestion': '@id'}, multi=False)


def _maint_tpl(c, eid):
    e = db.get(c, 'equipment', eid) or {}
    t = db.get(c, 'device_template', code=e.get('template') or e.get('etype') or '#')
    ct = TABLES['check_template']
    rows = db.rows(c, 'check_template', ct.c.kind == 'maint', ct.c.status == 'active', *([ct.c.template == t['id']] if t else []), order=ct.c.id, limit=1)
    return rows[0] if rows else None


@action('maint_suggestion', 'approve')
def _sug_approve(c, r, body, user):
    """审核通过 → 下推 EAM：维修 / 更换 / 检查 → 维修工单；保养 → 保养工单（按设备模型的保养模板铺保养项）；备件准备 → 领用申请。"""
    from .. import docflow
    state(r, 'pending')
    if r['stype'] == 'spare':
        sid = db.insert(c, 'spare_request', {'source': 'manual', 'equipment': r['equipment'], 'purpose': (r.get('action') or '')[:190], 'priority': r.get('priority') or 'normal',
                                             'status': 'pending', 'node': _tr('设备主管审批'), 'requester': who(user)})
        ent, rid = 'spare_request', sid
    elif r['stype'] == 'maint':
        rid = docflow.push(c, 'MS-BY', r['id'], user=user)
        ent = 'maint_record'
        tpl = _maint_tpl(c, r['equipment'])
        from .inspect import PREFIX, recount, tpl_items, _line
        o = db.get(c, 'maint_record', rid)
        vals = {'code': o['code'] if o['code'].startswith('BY') else db.next_code(c, 'maint_record', PREFIX['maint'])}
        if tpl:
            vals.update(tpl=tpl['id'], level=tpl.get('level'))
            for i, it in enumerate(tpl_items(c, tpl['id']), 1):
                db.insert(c, 'check_result', {**_line(it, i, r['equipment'], None, it['required']), 'wo': rid}, raw=True)
        db.update(c, 'maint_record', rid, vals, raw=True)
        recount(c, rid)
    else:
        rid = docflow.push(c, 'MS-WX', r['id'], user=user)
        ent = 'repair_order'
    doc = db.get(c, ent, rid)
    db.update(c, 'maint_suggestion', r['id'], {'status': 'issued', 'reviewer': who(user), 'reviewed_at': now(), 'eam_doc': doc['code'], 'eam_entity': ent, 'eam_id': rid,
                                               'eam_status': _status_label(ent, doc.get('status'))}, raw=True)
    if r.get('case'):
        db.update(c, 'phm_case', r['case'], {'suggestion': r['id']}, raw=True)
    return {'msg': _tr('已下发 EAM：{code}', code=doc['code']), 'id': rid, 'url': f'/e/{ent}?id={rid}'}


@action('maint_suggestion', 'reject')
def _sug_reject(c, r, body, user):
    state(r, 'pending')
    need(body.get('reason'), _tr('请选驳回原因'))
    db.update(c, 'maint_suggestion', r['id'], {'status': 'rejected', 'reason': int(body['reason']), 'reviewer': who(user), 'reviewed_at': now(),
                                               'eam_status': (body.get('note') or '')[:190] or None}, raw=True)
    if r.get('prediction'):
        p = db.get(c, 'phm_prediction', r['prediction'])
        if p and p['status'] == 'suggested':
            db.update(c, 'phm_prediction', p['id'], {'status': 'pending', 'suggestion': None}, raw=True)
    if r.get('case'):
        k = db.get(c, 'phm_case', r['case'])
        if k and k['status'] == 'suggested':
            db.update(c, 'phm_case', k['id'], {'status': 'investigating'}, raw=True)


def _status_label(ent, st):
    from ..schema import BY_NAME
    f = next((x for x in BY_NAME[ent].fields if x.name == 'status'), None)
    return _tr((f.enum or {}).get(st, st or '')) if f else (st or '')


DONE = {'repair_order': ('done', 'verified'), 'maint_record': ('review', 'closed'), 'spare_request': ('issued',)}


def writeback(c, ent, rid):
    """EAM 单据状态变了 → 回写维护建议的 EAM 状态；完成时建议改“已完成”，预测结果关闭，案例记反馈。"""
    doc = db.get(c, ent, rid)
    if not doc:
        return
    sid = doc.get('suggestion')
    if not sid:
        st = TABLES['maint_suggestion']
        x = db.rows(c, 'maint_suggestion', st.c.eam_entity == ent, st.c.eam_id == rid, limit=1)
        sid = x[0]['id'] if x else None
    if not sid:
        return
    s = db.get(c, 'maint_suggestion', sid)
    if not s or s['status'] in ('rejected',):
        return
    done = doc.get('status') in DONE.get(ent, ())
    vals = {'eam_status': _status_label(ent, doc.get('status'))}
    if done and s['status'] != 'done':
        vals['status'] = 'done'
        if s.get('prediction'):
            db.update(c, 'phm_prediction', s['prediction'], {'status': 'closed', 'result': _tr('EAM {code} 已完成', code=doc.get('code'))}, raw=True)
        if s.get('case'):
            k = db.get(c, 'phm_case', s['case'])
            if k and not k.get('feedback'):
                db.update(c, 'phm_case', k['id'], {'feedback': _tr('EAM {code} 已完成：{v}', code=doc.get('code'), v=doc.get('solution') or doc.get('notes') or '')[:2000]},
                          raw=True)
    elif not done and s['status'] == 'issued' and doc.get('status') not in ('reported', 'pending', None):
        vals['status'] = 'processing'
    db.update(c, 'maint_suggestion', sid, vals, raw=True)


def _wb_action(c, entity, row, act, body, user, res):
    if entity in DONE:
        writeback(c, entity, row['id'])


def install_hooks():
    if _wb_action not in crud.ACTION_HOOKS:
        crud.ACTION_HOOKS.append(_wb_action)
    register_flows()


# ───────────────────────── 关键度 ─────────────────────────
def crit_dims(e) -> dict:
    g = {'A': 5, 'B': 3, 'C': 1}.get(e.get('grade') or '', 3)
    sl = {'high': 5, 'important': 4, 'normal': 2}.get(e.get('safety_level') or '', 2)
    return {'prod': e.get('crit_prod') or g, 'safety': e.get('crit_safety') or sl, 'quality': e.get('crit_quality') or max(1, g - 1),
            'cost': e.get('crit_cost') or (4 if fnum(e.get('rated_kw'), 0) >= 50 else 2), 'redund': e.get('crit_redund') or (4 if g >= 5 else 2)}


def crit_of(rule, e) -> tuple:
    d = crit_dims(e)
    w = {k: fnum(rule.get('w_' + k), 0) for k in ('prod', 'safety', 'quality', 'cost', 'redund')}
    sw = sum(w.values()) or 1
    score = round(sum(w[k] * d[k] for k in w) / sw, 2)
    lv = 'A' if score >= fnum(rule.get('th_a'), 3.8) else 'B' if score >= fnum(rule.get('th_b'), 2.6) else 'C'
    if rule.get('formula'):
        from ..rules import formula
        try:
            v = formula.evaluate(rule['formula'], vars={**d, 'score': score, 'grade': e.get('grade') or '', 'safety_level': e.get('safety_level') or ''}, rec={})
            if str(v).strip().upper() in ('A', 'B', 'C'):
                lv = str(v).strip().upper()
        except Exception:      # noqa: BLE001
            pass
    return lv, score


@action('criticality_rule', 'evaluate')
def _crit_eval(c, r, body, user):
    n = {'A': 0, 'B': 0, 'C': 0}
    for e in db.rows(c, 'equipment'):
        lv, sc = crit_of(r, e)
        n[lv] += 1
        if (e.get('criticality'), e.get('crit_score')) != (lv, sc):
            db.update(c, 'equipment', e['id'], {'criticality': lv, 'crit_score': sc}, raw=True)
    txt = _tr('A 类 {a}、B 类 {b}、C 类 {c} 台', a=n['A'], b=n['B'], c=n['C'])
    db.update(c, 'criticality_rule', r['id'], {'evaluated_at': now(), 'result': txt}, raw=True)
    return {'msg': _tr('已评估：{t}', t=txt), 'counts': n}


@saved('criticality_rule')
def _crit_saved(c, rid, user, op):
    r = db.get(c, 'criticality_rule', rid)
    if fnum(r.get('th_a'), 0) < fnum(r.get('th_b'), 0):
        raise HTTPException(400, _tr('A 类分数线不能低于 B 类'))
