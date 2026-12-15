"""安全作业：作业许可证（提交时检查前置条件、审批 / 驳回 / 关闭、到期自动过期）、特种设备（检验计划 / 结果、剩余天数、到期提醒）、
上锁挂牌 LOTO（锁定点、解锁前置条件、超时、能量隔离遗漏检查）、事故事件（5W2H、等级辅助判定）、隐患排查（风险分级、超期）、安全培训证书（有效期、到期提醒）。"""
from ..i18n import _tr
import re
from datetime import timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..schema import TABLES
from .common import fnum, llm_json, need, notify, now, saved, state, tick, to_date, today, who

# 作业类型 → 需要的证书类型（安全培训）、最长有效小时
PERMIT_CERT = {'hot': ('hot', 'welder'), 'height': ('height',), 'confined': ('confined',), 'electric': ('electrician',), 'lifting': ('lifting',)}
PERMIT_MAX_H = {'hot': 8, 'height': 12, 'confined': 8, 'electric': 24, 'lifting': 12, 'other': 24}
# 设备类型 → 应隔离的能量（LOTO 遗漏检查）
ENERGY_OF = {'die_casting': {'electric', 'hydraulic', 'thermal'}, 'injection': {'electric', 'hydraulic', 'thermal'}, 'cnc': {'electric', 'mechanical'},
             'furnace': {'electric', 'thermal'}, 'compressor': {'electric', 'pneumatic'}, 'robot_cell': {'electric', 'mechanical', 'pneumatic'},
             'conveyor': {'electric', 'mechanical'}, 'molding': {'electric', 'hydraulic', 'mechanical'}, 'shotblast': {'electric', 'mechanical'}}
ENERGY_WORDS = {'electric': ('电', 'electric'), 'mechanical': ('机械', 'mechanical'), 'hydraulic': ('液压', 'hydraulic'), 'pneumatic': ('气', 'pneumatic', 'air'),
                'thermal': ('热', '温', 'thermal', 'steam'), 'chemical': ('化学', 'chemical')}
ENERGY_LABEL = {'electric': '电气', 'mechanical': '机械', 'hydraulic': '液压', 'pneumatic': '气动', 'thermal': '热能', 'chemical': '化学'}
CERT_LABEL = {'electrician': '电工证', 'welder': '焊工证', 'height': '高处作业证', 'confined': '有限空间作业证', 'lifting': '起重作业证', 'hot': '动火作业证'}


# ───────────────────────── 作业许可证 ─────────────────────────
def permit_check(c, p) -> dict:
    """前置条件：有效期合理、作业人员持有效证书、电气 / 密闭空间作业有在锁 LOTO、动火 / 密闭空间有气体检测、关联工单还开着。"""
    items = []

    def add(ok, text):
        items.append({'ok': bool(ok), 'text': text})
    vf, vt = p.get('valid_from'), p.get('valid_to')
    add(vf and vt and vt > vf, _tr('有效期已填写且结束晚于开始'))
    if vf and vt:
        h = (vt - vf).total_seconds() / 3600
        mx = PERMIT_MAX_H.get(p.get('ptype') or 'other', 24)
        add(h <= mx, _tr('有效期 {h:.1f} 小时，不超过 {m} 小时', h=h, m=mx))
    need_cert = PERMIT_CERT.get(p.get('ptype') or '')
    if need_cert:
        emp = p.get('applicant_emp')
        ct = TABLES['safety_cert']
        ok = False
        if emp:
            ok = bool(db.rows(c, 'safety_cert', ct.c.employee == emp, ct.c.cert_type.in_(need_cert), ct.c.valid_to >= (vt or now()).date(), limit=1))
        add(ok, _tr('作业人员持有效{v}', v=_tr('或').join(_tr(CERT_LABEL[x]) for x in need_cert)))
    if p.get('ptype') in ('electric', 'confined') and p.get('equipment'):
        lt = TABLES['loto']
        lk = db.rows(c, 'loto', lt.c.equipment == p['equipment'], lt.c.status == 'locked', limit=1)
        add(lk or (p.get('loto') and (db.get(c, 'loto', p['loto']) or {}).get('status') == 'locked'), _tr('设备已上锁挂牌（LOTO）'))
    if p.get('ptype') in ('hot', 'confined'):
        add(bool((p.get('gas_test') or '').strip()), _tr('已做气体检测并记录结果'))
    add(bool((p.get('measures') or '').strip()), _tr('已填写安全措施'))
    if p.get('repair_order'):
        ro = db.get(c, 'repair_order', p['repair_order'])
        add(ro and ro['status'] not in ('verified',), _tr('关联维修工单还在进行'))
    return {'ok': all(x['ok'] for x in items), 'items': items, 'at': db.jsonable(now())}


@saved('work_permit')
def _wp_saved(c, rid, user, op):
    p = db.get(c, 'work_permit', rid)
    if op == 'create' and not p.get('applicant'):
        db.update(c, 'work_permit', rid, {'applicant': who(user)}, raw=True)
    if p.get('applicant_emp') is None and (user or {}).get('employee') and op == 'create':
        db.update(c, 'work_permit', rid, {'applicant_emp': user['employee']}, raw=True)


@action('work_permit', 'precheck')
def _wp_precheck(c, r, body, user):
    chk = permit_check(c, r)
    db.update(c, 'work_permit', r['id'], {'check': chk}, raw=True)
    bad = [x['text'] for x in chk['items'] if not x['ok']]
    return {'msg': _tr('前置条件全部满足') if not bad else _tr('不满足：{v}', v=_tr('；').join(bad)), 'check': chk}


@action('work_permit', 'submit')
def _wp_submit(c, r, body, user):
    state(r, 'draft', 'rejected')
    chk = permit_check(c, r)
    db.update(c, 'work_permit', r['id'], {'check': chk}, raw=True)
    bad = [x['text'] for x in chk['items'] if not x['ok']]
    if bad:
        raise HTTPException(400, _tr('前置条件不满足，不能提交：{v}', v=_tr('；').join(bad)))
    db.update(c, 'work_permit', r['id'], {'status': 'pending', 'node': _tr('安全员审批')}, raw=True)
    notify(c, _tr('作业许可 {code} 待审批：{a}', code=r['code'], a=r.get('area') or ''), role='manager', level='warn', link=f"/e/work_permit?id={r['id']}")


@action('work_permit', 'approve')
def _wp_approve(c, r, body, user):
    state(r, 'pending')
    chk = permit_check(c, r)
    bad = [x['text'] for x in chk['items'] if not x['ok']]
    if bad:
        raise HTTPException(400, _tr('前置条件不满足，不能批准：{v}', v=_tr('；').join(bad)))
    db.update(c, 'work_permit', r['id'], {'status': 'approved', 'node': None, 'approver': who(user), 'check': chk}, raw=True)


@action('work_permit', 'reject')
def _wp_reject(c, r, body, user):
    state(r, 'pending')
    need(body.get('note'), _tr('请写驳回原因'))
    db.update(c, 'work_permit', r['id'], {'status': 'rejected', 'node': None, 'approver': who(user), 'measures': (r.get('measures') or '') + _tr('\n驳回：{n}', n=body['note'])},
              raw=True)


@action('work_permit', 'close')
def _wp_close(c, r, body, user):
    state(r, 'approved', 'expired')
    db.update(c, 'work_permit', r['id'], {'status': 'closed', 'closed_at': now()}, raw=True)


# ───────────────────────── 特种设备 ─────────────────────────
def se_status(r) -> tuple:
    nx = to_date(r.get('next_insp'))
    if not nx:
        return None, None
    left = (nx - today()).days
    st = 'overdue' if left < 0 else 'due' if left <= int(r.get('warn_days') or 30) else 'valid'
    return left, st


@saved('special_equipment')
def _se_saved(c, rid, user, op):
    r = db.get(c, 'special_equipment', rid)
    left, st = se_status(r)
    db.update(c, 'special_equipment', rid, {'days_left': left, 'status': st}, raw=True)


def _schedule(c, r, body, urgent):
    pd = to_date(body.get('plan_date')) or (today() + timedelta(days=1 if urgent else 7))
    iid = db.insert(c, 'special_insp', {'se': r['id'], 'plan_date': pd, 'org': body.get('org') or r.get('insp_org'), 'urgent': urgent, 'status': 'planned'}, raw=True)
    notify(c, _tr('{u}特种设备检验：{code} {name}，计划 {d}', u=_tr('紧急') if urgent else '', code=r['code'], name=r['name'], d=pd.isoformat()),
           role='maint', level='urgent' if urgent else 'info', link=f"/e/special_equipment?id={r['id']}")
    if r.get('equipment'):          # 检验当天排一段设备停机计划（排产避开）
        st = db.parse_dt(pd.isoformat() + ' 08:00')
        db.insert(c, 'downtime_plan', {'equipment': r['equipment'], 'kind': 'maint', 'start': st, 'end': st + timedelta(hours=8),
                                       'reason': _tr('特种设备检验 {code}', code=r['code']), 'created_by': _tr('设备运维')}, raw=True)
    return {'msg': _tr('已安排检验：{d}', d=pd.isoformat()), 'id': iid}


@action('special_equipment', 'schedule')
def _se_sched(c, r, body, user):
    return _schedule(c, r, body, False)


@action('special_equipment', 'urgent')
def _se_urgent(c, r, body, user):
    return _schedule(c, r, body, True)


@saved('special_insp')
def _si_saved(c, rid, user, op):
    i = db.get(c, 'special_insp', rid)
    if i.get('insp_date') and i.get('result'):
        vals = {'status': 'done'}
        if not i.get('next_date') and i['result'] != 'fail':
            vals['next_date'] = i['insp_date'] + timedelta(days=365)
        db.update(c, 'special_insp', rid, vals, raw=True)
        i = db.get(c, 'special_insp', rid)
        se = db.get(c, 'special_equipment', i['se'])
        sv = {'last_insp': i['insp_date']}
        if i.get('next_date'):
            sv['next_insp'] = i['next_date']
        if i.get('org'):
            sv['insp_org'] = i['org']
        db.update(c, 'special_equipment', se['id'], sv, raw=True)
        _se_saved(c, se['id'], user, 'update')
        if i['result'] == 'fail':
            notify(c, _tr('特种设备 {code} 检验不合格，立即停用整改', code=se['code']), role='maint', level='urgent', link=f"/e/special_equipment?id={se['id']}")


# ───────────────────────── LOTO ─────────────────────────
@saved('loto')
def _loto_saved(c, rid, user, op):
    r = db.get(c, 'loto', rid)
    if op == 'create':
        vals = {'locked_by': r.get('locked_by') or who(user), 'locked_at': r.get('locked_at') or now(), 'status': 'locked'}
        if not r.get('expect_unlock'):
            vals['expect_unlock'] = (r.get('locked_at') or now()) + timedelta(hours=8)
        db.update(c, 'loto', rid, vals, raw=True)


def energy_check(c, r) -> dict:
    eq = db.get(c, 'equipment', r['equipment'])
    want = set(ENERGY_OF.get((eq or {}).get('template') or '', set()) or ENERGY_OF.get((eq or {}).get('etype') or '', set()))
    have = set()
    e = r.get('energy') or ''
    if e == 'elec_mech':
        have |= {'electric', 'mechanical'}
    elif e:
        have.add(e)
    for p in db.rows(c, 'loto_point', loto=r['id']):
        txt = f"{p.get('point') or ''} {p.get('energy') or ''}".lower()
        for k, words in ENERGY_WORDS.items():
            if any(w in txt for w in words):
                have.add(k)
    miss = sorted(want - have)
    pts = db.rows(c, 'loto_point', loto=r['id'])
    return {'want': sorted(want), 'have': sorted(have), 'missing': miss, 'points': len(pts), 'unverified': sum(1 for p in pts if not p.get('isolated'))}


@action('loto', 'check_energy')
def _loto_check(c, r, body, user):
    js = None
    chk = energy_check(c, r)
    if not chk['want']:
        eq = db.get(c, 'equipment', r['equipment'])
        js = llm_json(_tr('设备“{n}”（类型 {t}）做上锁挂牌，已隔离：{h}。还应隔离哪些能量？输出 JSON：{{"missing":["electric|mechanical|hydraulic|pneumatic|thermal|chemical"]}}',
                          n=(eq or {}).get('name') or '', t=(eq or {}).get('etype') or '', h=','.join(chk['have'])))
        if isinstance(js, dict) and isinstance(js.get('missing'), list):
            chk['missing'] = [x for x in js['missing'] if x in ENERGY_LABEL and x not in chk['have']]
    msg = _tr('能量隔离齐全') if not chk['missing'] else _tr('可能遗漏：{v}', v=_tr('、').join(_tr(ENERGY_LABEL[x]) for x in chk['missing']))
    if chk['unverified']:
        msg += _tr('；{n} 个锁定点还没确认隔离', n=chk['unverified'])
    return {'msg': msg, 'check': chk}


@action('loto', 'unlock')
def _loto_unlock(c, r, body, user):
    state(r, 'locked', 'timeout')
    items = []
    pts = db.rows(c, 'loto_point', loto=r['id'])
    if pts:
        left = [p['point'] for p in pts if not p.get('removed')]
        items.append({'ok': not left, 'text': _tr('锁具全部摘除') + (_tr('（未摘：{v}）', v=_tr('、').join(left)) if left else '')})
    items.append({'ok': body.get('confirm') in ('yes', True, 'true', '1'), 'text': _tr('作业人员已撤离、确认可以恢复能量')})
    for ent, f in (('repair_order', 'repair_order'), ('maint_record', 'wo')):
        if r.get(f):
            o = db.get(c, ent, r[f])
            done = o and (o['status'] in ('done', 'verified') if ent == 'repair_order' else o.get('status') in ('review', 'closed', None))
            items.append({'ok': bool(done), 'text': _tr('关联工单已完工')})
    chk = {'ok': all(x['ok'] for x in items), 'items': items}
    db.update(c, 'loto', r['id'], {'check': chk}, raw=True)
    if not chk['ok']:
        raise HTTPException(400, _tr('解锁前置条件不满足：{v}', v=_tr('；').join(x['text'] for x in items if not x['ok'])))
    db.update(c, 'loto', r['id'], {'status': 'unlocked', 'unlocked_at': now(), 'unlocked_by': who(user), 'verify': body.get('note') or r.get('verify')}, raw=True)


# ───────────────────────── 事故事件 / 隐患 ─────────────────────────
@action('safety_incident', 'investigate')
def _si_inv(c, r, body, user):
    db.update(c, 'safety_incident', r['id'], {'status': 'investigating'}, raw=True)


@action('safety_incident', 'handle')
def _si_handle(c, r, body, user):
    rect = body.get('rectification') or r.get('rectification')
    need(rect, _tr('请写整改措施'))
    need(r.get('investigation') or r.get('itype') == 'near_miss', _tr('请先完成 5W2H 调查'))
    db.update(c, 'safety_incident', r['id'], {'status': 'handled', 'rectification': rect}, raw=True)


@action('safety_incident', 'close')
def _si_close(c, r, body, user):
    state(r, 'handled')
    db.update(c, 'safety_incident', r['id'], {'status': 'closed'}, raw=True)


def grade_rule(r) -> tuple:
    txt = f"{r.get('injury') or ''} {r.get('investigation') or ''} {r.get('location') or ''}"
    if re.search(r'死亡|重伤|截肢|骨折|住院|火灾蔓延|爆炸', txt) or r.get('itype') == 'fire':
        return 'A', _tr('有重伤 / 火灾 / 爆炸迹象')
    if re.search(r'缝合|就医|工伤|轻伤|烫伤|损失.*万', txt) or r.get('itype') == 'injury':
        return 'B', _tr('有人身伤害需就医')
    if r.get('itype') in ('equipment', 'env') or re.search(r'停机|泄漏|损坏', txt):
        return 'C', _tr('设备 / 环境事件，无人员伤害')
    return 'D', _tr('未遂或轻微事件')


@action('safety_incident', 'ai_grade')
def _si_grade(c, r, body, user):
    js = llm_json(_tr('按安全事故分级（A 重大 / B 较大 / C 一般 / D 轻微）判断这个事件：类型 {t}，受伤情况 {i}，调查 {v}。输出 JSON：{{"grade":"A|B|C|D","reason":"…"}}',
                      t=r.get('itype') or '', i=r.get('injury') or '', v=(r.get('investigation') or '')[:1500]))
    if isinstance(js, dict) and js.get('grade') in ('A', 'B', 'C', 'D'):
        g, why, by = js['grade'], str(js.get('reason') or ''), 'llm'
    else:
        (g, why), by = grade_rule(r), 'rule'
    db.update(c, 'safety_incident', r['id'], {'grade': g}, raw=True)
    return {'msg': (_tr('大模型') if by == 'llm' else _tr('规则')) + _tr('：建议 {g} 级（{w}）', g=g, w=why), 'grade': g}


@action('hazard', 'start')
def _hz_start(c, r, body, user):
    db.update(c, 'hazard', r['id'], {'status': 'doing'}, raw=True)


@action('hazard', 'finish')
def _hz_finish(c, r, body, user):
    db.update(c, 'hazard', r['id'], {'status': 'done', 'done_date': today(), 'measures': (r.get('measures') or '') + (('\n' + body['note']) if body.get('note') else '')},
              raw=True)


@action('hazard', 'ai_risk')
def _hz_risk(c, r, body, user):
    txt = f"{r.get('description') or ''} {r.get('location') or ''}"
    if re.search(r'高压|带电|裸露|坠落|高处|易燃|易爆|气瓶|有毒|密闭|护栏缺失|急停失效|无防护', txt):
        lv = 'high'
    elif re.search(r'漏油|积水|滑|堵塞|通道|照明|标识|松动|噪声', txt):
        lv = 'mid'
    else:
        lv = 'low'
    db.update(c, 'hazard', r['id'], {'risk': lv}, raw=True)
    return {'msg': _tr('规则：建议风险等级 {v}', v=_tr(RISK_LABEL[lv]))}


RISK_LABEL = {'high': '高', 'mid': '中', 'low': '低'}


@saved('hazard')
def _hz_saved(c, rid, user, op):
    r = db.get(c, 'hazard', rid)
    if op == 'create' and r.get('risk') == 'high':
        notify(c, _tr('高风险隐患 {code}：{l}', code=r['code'], l=r['location']), role='manager', level='urgent', link=f'/e/hazard?id={rid}')


# ───────────────────────── 安全培训证书 ─────────────────────────
def cert_status(r) -> tuple:
    vt = to_date(r.get('valid_to'))
    if not vt:
        return None, None
    left = (vt - today()).days
    return left, 'expired' if left < 0 else 'expiring' if left <= 30 else 'valid'


@saved('safety_cert')
def _cert_saved(c, rid, user, op):
    r = db.get(c, 'safety_cert', rid)
    left, st = cert_status(r)
    db.update(c, 'safety_cert', rid, {'days_left': left, 'status': st}, raw=True)


@tick(3600, 'eam_safety')
def safety_tick():
    """每小时：特种设备 / 证书剩余天数和状态，新进入“即将到期 / 已超期”的提醒；作业许可过期；LOTO 超时；隐患超期。"""
    t = now()
    with db.engine.begin() as c:
        for r in db.rows(c, 'special_equipment'):
            left, st = se_status(r)
            if (left, st) != (r.get('days_left'), r.get('status')):
                db.update(c, 'special_equipment', r['id'], {'days_left': left, 'status': st}, raw=True)
                if st in ('due', 'overdue') and st != r.get('status'):
                    notify(c, _tr('特种设备 {code} {name} {s}：下次检验 {d}', code=r['code'], name=r['name'], s=_tr('已超期') if st == 'overdue' else _tr('即将到期'),
                                  d=db.jsonable(r.get('next_insp'))), role='maint', level='warn', link=f"/e/special_equipment?id={r['id']}")
        for r in db.rows(c, 'safety_cert'):
            left, st = cert_status(r)
            if (left, st) != (r.get('days_left'), r.get('status')):
                db.update(c, 'safety_cert', r['id'], {'days_left': left, 'status': st}, raw=True)
                if st in ('expiring', 'expired') and st != r.get('status'):
                    e = db.get(c, 'employee', r['employee'])
                    notify(c, _tr('{n} 的{t}{s}（{d}）', n=(e or {}).get('name') or '', t=_tr(CERT_LABEL.get(r['cert_type'], '')) or r['cert_type'],
                                  s=_tr('已过期') if st == 'expired' else _tr('即将到期'), d=db.jsonable(r['valid_to'])), role='manager', level='warn',
                           link=f"/e/safety_cert?id={r['id']}")
        wt = TABLES['work_permit']
        for r in db.rows(c, 'work_permit', wt.c.status == 'approved', wt.c.valid_to < t):
            db.update(c, 'work_permit', r['id'], {'status': 'expired'}, raw=True)
        lt = TABLES['loto']
        for r in db.rows(c, 'loto', lt.c.status == 'locked', lt.c.expect_unlock.isnot(None), lt.c.expect_unlock < t):
            db.update(c, 'loto', r['id'], {'status': 'timeout'}, raw=True)
            notify(c, _tr('LOTO {code} 超过预计解锁时间仍未解锁', code=r['code']), role='maint', level='warn', link=f"/e/loto?id={r['id']}")
        ht = TABLES['hazard']
        for r in db.rows(c, 'hazard', ht.c.status.in_(('planned', 'doing')), ht.c.plan_date.isnot(None), ht.c.plan_date < t.date()):
            db.update(c, 'hazard', r['id'], {'status': 'overdue'}, raw=True)
            notify(c, _tr('隐患 {code} 超期未整改：{l}', code=r['code'], l=r['location']), role='manager', level='warn', link=f"/e/hazard?id={r['id']}")
