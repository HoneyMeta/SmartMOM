"""规则引擎：严重度规则（自动判定 / 强制 CAPA / 升级）、时限与通知规则（8D 分步时限、超时升级、模拟命中、冲突检查）、
让步会签路由 + 让步接收（有序会签、客户批准、接收回写 NCR）、处理方式（报废 / 返修记质量成本、触发 CAPA、让步需审批）、
缺陷原因 / 后果的频次统计、录入位置（业务端录入的对象在 QMS 里只读）。"""
from ..i18n import _tr
import time
from datetime import timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import crud, db
from ..crud import action
from ..db import clock
from ..schema import BY_NAME, TABLES
from ..schema_qms_ext import SIGN_ROLES
from . import common as K


# ───────────────────────── 严重度规则 ─────────────────────────
def ncr_attrs(c, n: dict) -> dict:
    d = db.get(c, 'defect_code', n['defect']) if n.get('defect') else None
    m = db.get(c, 'material', n['material']) if n.get('material') else None
    wo = db.get(c, 'work_order', n['work_order']) if n.get('work_order') else None
    return {'defect_sev': (d or {}).get('severity'), 'severity': (d or {}).get('severity'), 'defect': (d or {}).get('code'), 'qty': n.get('qty') or 0,
            'source': n.get('source'), 'station': n.get('station'), 'material': (m or {}).get('code'), 'customer': (wo or {}).get('customer'),
            'disposition': n.get('disposition')}


def classify(c, n: dict, rules=None):
    rules = rules if rules is not None else db.rows(c, 'severity_rule', order=TABLES['severity_rule'].c.seq)
    a = ncr_attrs(c, n)
    hit = None
    for r in rules:
        conds = K.norm_conditions(r.get('conditions'))
        if not conds and not r.get('defect_sev'):
            continue
        if r.get('defect_sev') and r['defect_sev'] != a['defect_sev']:
            continue
        if K.match(conds, a):
            hit = r
            break
    if not hit:
        hit = next((r for r in rules if not K.norm_conditions(r.get('conditions')) and not r.get('defect_sev')), None)
    return hit, a


def apply_severity(c, ncr_id, user=None) -> dict | None:
    n = db.get(c, 'ncr', ncr_id)
    if not n:
        return None
    r, a = classify(c, n)
    if not r:
        return None
    out = {'rule': r['code'], 'capa': None, 'escalated': False}
    if n.get('sev_rule') != r['id']:
        db.update(c, 'ncr', ncr_id, {'sev_rule': r['id']}, raw=True)
    if r['capa'] == 'mandatory' and n['status'] != 'closed' and not db.get(c, 'report_8d', ncr=ncr_id):
        rid = _ensure_8d(c, n)
        m = (r.get('method') or '8d').lower().replace(' ', '')
        db.update(c, 'report_8d', rid, {'method': m if m in ('8d', '5why', 'a3', 'pdca', 'dmaic') else '8d'}, raw=True)
        out['capa'] = rid
        K.notify(c, 'qc', _tr('{code} 判为「{lv}」：已自动发起 CAPA（8D）', code=n['code'], lv=r['name']), r.get('rule') or '', level='warn', link=f'/e/report_8d?id={rid}')
    if (r.get('escalate_n') or 0) > 0 and n.get('defect'):
        nt = TABLES['ncr']
        since = clock.now() - timedelta(days=r.get('escalate_days') or 7)
        cnt = c.execute(sa.select(sa.func.count()).select_from(nt).where((nt.c.defect == n['defect']) & (nt.c.found_at >= since))).scalar() or 0
        if cnt >= r['escalate_n']:
            title = _tr('质量升级：缺陷 {d} {days} 天内 {n} 次（{lv}）', d=a.get('defect') or '', days=r.get('escalate_days') or 7, n=cnt, lv=r['name'])
            ntc = TABLES['notice']
            day0 = clock.now().replace(hour=0, minute=0, second=0)
            if not c.execute(sa.select(ntc.c.id).where((ntc.c.title == title) & (ntc.c.time >= day0)).limit(1)).first():
                K.notify(c, r.get('escalate_to') or 'manager', title, _tr('最近一张：{code}', code=n['code']), level='urgent', link=f'/e/ncr?id={ncr_id}')
            out['escalated'] = True
    return out


@K.on_save('ncr')
def _ncr_saved(c, rid, user, op):
    apply_severity(c, rid, user)
    recount_causes(c)


def scan_ncr(c, limit=200) -> int:
    """后台：设备自动判废、来料检验等直接写库的不合格品也按严重度规则判定（按 id 往后扫）。"""
    last = int(db.setting(c, 'qms_ncr_scan', 0) or 0)
    nt = TABLES['ncr']
    ids = [r[0] for r in c.execute(sa.select(nt.c.id).where(nt.c.id > last).order_by(nt.c.id).limit(limit))]
    if not ids:
        return 0
    rules = db.rows(c, 'severity_rule', order=TABLES['severity_rule'].c.seq)
    if rules:
        for i in ids:
            apply_severity(c, i)
    db.set_setting(c, 'qms_ncr_scan', ids[-1], _tr('质量体系：严重度规则已判定到的不合格品 id'))
    return len(ids)


def recount_causes(c):
    nt = TABLES['ncr']
    for r in db.rows(c, 'defect_cause'):
        n, last = c.execute(sa.select(sa.func.count(), sa.func.max(nt.c.found_at)).where(nt.c.cause == r['id'])).first()
        if (n or 0) != (r['freq'] or 0) or last != r.get('last_seen'):
            db.update(c, 'defect_cause', r['id'], {'freq': n or 0, 'last_seen': last}, raw=True)
    dt = TABLES['defect_code']
    for e in db.rows(c, 'defect_effect'):
        ids = [x[0] for x in c.execute(sa.select(dt.c.id).where(dt.c.effect == e['id']))]
        n, last = (c.execute(sa.select(sa.func.count(), sa.func.max(nt.c.found_at)).where(nt.c.defect.in_(ids))).first() if ids else (0, None))
        if (n or 0) != (e['hits'] or 0) or last != e.get('last_seen'):
            db.update(c, 'defect_effect', e['id'], {'hits': n or 0, 'last_seen': last}, raw=True)


# ───────────────────────── 时限与通知规则 ─────────────────────────
def _rule_rows(c, entity, **where):
    return [r for r in db.rows(c, entity, **where) if r.get('status', 'active') == 'active']


def _rule_fill(entity):
    def fn(c, rid, user, op):
        r = db.get(c, entity, rid)
        try:
            conds = K.norm_conditions(r.get('conditions'))
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        vals = {'n_cond': len(conds)}
        if entity == 'concession_route':
            ch = K.jl(r.get('chain')) or []
            if isinstance(ch, str):
                ch = [x.strip() for x in ch.split(',') if x.strip()]
            bad = [x for x in ch if x not in SIGN_ROLES]
            if bad:
                raise HTTPException(400, _tr('会签角色不认识：{v}（可用 {all}）', v=', '.join(bad), all=', '.join(SIGN_ROLES)))
            vals['chain'] = ch
            vals['chain_text'] = ' → '.join(_tr(SIGN_ROLES[x]) for x in ch)
        else:
            esc = K.jl(r.get('escalation')) or []
            vals['chain_text'] = ' → '.join(_tr('{h}h {to}', h=x.get('after_h'), to=x.get('to')) for x in esc if isinstance(x, dict)) or _tr('不升级')
        db.update(c, entity, rid, vals, raw=True)
    return fn


K.ON_SAVE.setdefault('qms_timing_rule', []).append(_rule_fill('qms_timing_rule'))
K.ON_SAVE.setdefault('concession_route', []).append(_rule_fill('concession_route'))


def event_attrs(c, r8: dict) -> dict:
    """8D 的事件属性（给时限规则匹配）：来源事件、严重度、客户、工序、缺陷。"""
    a = {'event': 'ncr', 'source': r8.get('source')}
    if r8.get('complaint'):
        cm = db.get(c, 'complaint', r8['complaint']) or {}
        a.update({'event': 'complaint', 'severity': cm.get('severity'), 'customer': cm.get('customer')})
        cu = db.get(c, 'customer', code=cm.get('customer')) or db.get(c, 'customer', name=cm.get('customer')) if cm.get('customer') else None
        a['customer_grade'] = 'strategic' if cu and (cu.get('credit_limit') or 0) >= 1e6 else 'general'
    elif r8.get('ncr'):
        n = db.get(c, 'ncr', r8['ncr']) or {}
        a.update(ncr_attrs(c, n))
    elif r8.get('source') == 'audit':
        a['event'] = 'audit'
    elif r8.get('source') in ('iqc', 'supplier'):
        a['event'] = 'supplier'
    elif r8.get('source') == 'spc':
        a['event'] = 'spc'
    if r8.get('defect') and not a.get('defect'):
        d = db.get(c, 'defect_code', r8['defect']) or {}
        a.update({'defect': d.get('code'), 'severity': a.get('severity') or d.get('severity')})
    return a


def timing_for(c, attrs):
    rules = [r for r in _rule_rows(c, 'qms_timing_rule') if r['event'] == attrs.get('event')]
    return K.best_rule(rules, attrs)


def deadlines(rule, start):
    s = K.as_date(start) or K.today()
    return {'d3_due': s + timedelta(days=rule.get('d13_days') or 1), 'd4_due': s + timedelta(days=rule.get('d4_days') or 7),
            'd7_due': s + timedelta(days=rule.get('d57_days') or 30), 'd8_due': s + timedelta(days=rule.get('d8_days') or 60)}


def apply_timing(c, rid, force=False) -> dict | None:
    r8 = db.get(c, 'report_8d', rid)
    if not r8 or (r8.get('timing_rule') and not force):
        return None
    hit, _ = timing_for(c, event_attrs(c, r8))
    if not hit:
        return None
    dl = deadlines(hit, r8.get('created_at'))
    vals = {**dl, 'timing_rule': hit['id']}
    if not r8.get('due') or force:
        vals['due'] = dl['d8_due']
    db.update(c, 'report_8d', rid, vals, raw=True)
    K.notify(c, hit.get('notify') or 'qc', _tr('{code} 按「{rule}」排期：D3 {d3}、D4 {d4}、D7 {d7}、D8 {d8}', code=r8['code'], rule=hit['name'], d3=dl['d3_due'], d4=dl['d4_due'],
                                              d7=dl['d7_due'], d8=dl['d8_due']),
             _tr('初始响应 {h} 小时内', h=hit.get('response_h') or 24), channel=hit.get('channel') or 'inbox', link=f'/e/report_8d?id={rid}')
    return {'rule': hit['code'], **{k: db.jsonable(v) for k, v in dl.items()}}


def escalate_8d(c) -> int:
    """后台：按时限规则的初始响应和升级链检查未关闭的 8D（同一步只通知一次）。"""
    t = TABLES['report_8d']
    now = clock.now()
    n = 0
    ntc = TABLES['notice']
    for r8 in db.rows(c, 'report_8d', t.c.timing_rule.isnot(None), t.c.status != 'closed'):
        rule = db.get(c, 'qms_timing_rule', r8['timing_rule'])
        if not rule or not r8.get('created_at'):
            continue
        age_h = (now - r8['created_at']).total_seconds() / 3600
        steps = []
        if not (r8.get('d1') or r8.get('d2')) and age_h >= (rule.get('response_h') or 24):
            steps.append((_tr('{code} 超过初始响应时限 {h} 小时未响应', code=r8['code'], h=rule.get('response_h') or 24), rule.get('notify') or 'qc'))
        for x in K.jl(rule.get('escalation')) or []:
            if isinstance(x, dict) and x.get('after_h') is not None and age_h >= float(x['after_h']) and (r8.get('stage') or 'd1') < 'd8':
                steps.append((_tr('{code} 已 {h} 小时未关闭：升级给 {to}', code=r8['code'], h=x['after_h'], to=x.get('to')), x.get('to') or 'manager'))
        for d, key in (('d3_due', 'd4'), ('d4_due', 'd5'), ('d7_due', 'd8')):
            due = r8.get(d)
            if due and K.today() > due and not r8.get(key if key != 'd8' else 'd7'):
                steps.append((_tr('{code} {d} 已逾期（{due}）', code=r8['code'], d=d.replace('_due', '').upper(), due=due), rule.get('notify') or 'qc'))
        for title, to in steps:
            if not c.execute(sa.select(ntc.c.id).where(ntc.c.title == title).limit(1)).first():
                K.notify(c, to, title, '', level='urgent', link=f"/e/report_8d?id={r8['id']}", channel=rule.get('channel') or 'inbox')
                n += 1
    return n


def simulate(c, kind, attrs) -> dict:
    if kind == 'timing':
        hit, hits = timing_for(c, {'event': attrs.get('event') or 'ncr', **attrs})
        return {'hit': _rule_out(hit), 'hits': [_rule_out(x) for x in hits], 'deadlines': {k: db.jsonable(v) for k, v in deadlines(hit, K.today()).items()} if hit else None}
    if kind == 'concession':
        hit, hits = K.best_rule(_rule_rows(c, 'concession_route'), attrs)
        return {'hit': _rule_out(hit), 'hits': [_rule_out(x) for x in hits], 'chain': [_tr(SIGN_ROLES.get(x, x)) for x in (K.jl((hit or {}).get('chain')) or [])],
                'direct_reject': bool(hit and hit.get('direct_reject')), 'customer': (hit or {}).get('customer')}
    if kind == 'severity':
        rules = db.rows(c, 'severity_rule', order=TABLES['severity_rule'].c.seq)
        hit = None
        for r in rules:
            if r.get('defect_sev') and r['defect_sev'] != attrs.get('defect_sev'):
                continue
            if (K.norm_conditions(r.get('conditions')) or r.get('defect_sev')) and K.match(r.get('conditions'), attrs):
                hit = r
                break
        return {'hit': _rule_out(hit), 'capa': (hit or {}).get('capa'), 'handling': (hit or {}).get('handling')}
    if kind == 'trigger':
        from . import insp
        return insp.simulate(c, attrs)
    raise HTTPException(400, _tr('不支持的规则类型：{k}', k=kind))


def _rule_out(r):
    if not r:
        return None
    return {'id': r['id'], 'code': r.get('code'), 'name': r.get('name'), 'priority': r.get('priority'), 'conditions': K.cond_text(r.get('conditions'))}


def check_conflicts(c, kind) -> list:
    if kind == 'timing':
        out = []
        rows = _rule_rows(c, 'qms_timing_rule')
        for ev in {r['event'] for r in rows}:
            out += K.conflicts([r for r in rows if r['event'] == ev])
        return out
    if kind == 'concession':
        return K.conflicts(_rule_rows(c, 'concession_route'))
    raise HTTPException(400, _tr('不支持的规则类型：{k}', k=kind))


# ───────────────────────── 让步接收 ─────────────────────────
SIGNERS = {'dev': ['engineer'], 'mfg': ['leader', 'manager'], 'qa': ['qc'], 'sales': ['sales', 'salesman'], 'pc': ['planner'], 'manager': ['manager'], 'customer': []}


def con_attrs(c, r):
    m = db.get(c, 'material', r['material']) if r.get('material') else None
    return {'severity': r.get('severity'), 'content': r.get('content'), 'char_class': r.get('char_class'), 'product_class': r.get('product_class'),
            'customer_grade': r.get('customer_grade'), 'biz': r.get('biz'), 'customer': r.get('customer'), 'qty': r.get('qty') or 0, 'material': (m or {}).get('code')}


def _cur(chain):
    return next((i for i, s in enumerate(chain) if s.get('status') == 'pending'), None)


def _chain_text(chain):
    return ' → '.join(f"{_tr(SIGN_ROLES.get(s['role'], s['role']))}{'✓' if s.get('status') == 'signed' else '✗' if s.get('status') == 'rejected' else ''}" for s in chain)


@K.on_save('concession_req')
def _con_saved(c, rid, user, op):
    r = db.get(c, 'concession_req', rid)
    vals = {}
    if op == 'create':
        vals['applicant'] = K.who(user)
    if r.get('ncr') and not r.get('material'):
        n = db.get(c, 'ncr', r['ncr'])
        vals.update({'material': n.get('material'), 'qty': r.get('qty') or n.get('qty')})
    if r.get('status') == 'draft':
        hit, _ = K.best_rule(_rule_rows(c, 'concession_route'), con_attrs(c, {**r, **vals}))
        vals.update({'route': hit['id'] if hit else None, 'route_cond': K.cond_text(hit.get('conditions')) if hit else _tr('未命中路由')})
    if vals:
        db.update(c, 'concession_req', rid, vals, raw=True)


@action('concession_req', 'submit')
def _con_submit(c, r, body, user):
    K.need(r, 'draft')
    hit, _ = K.best_rule(_rule_rows(c, 'concession_route'), con_attrs(c, r))
    if not hit:
        raise HTTPException(409, _tr('没有命中任何让步会签路由：请先在「让步会签路由」里配置'))
    if hit.get('direct_reject'):
        db.update(c, 'concession_req', r['id'], {'route': hit['id'], 'route_cond': K.cond_text(hit.get('conditions')), 'status': 'rejected', 'verdict': 'reject',
                                                 'current': _tr('直判拒收')}, raw=True)
        return {'msg': _tr('命中「{n}」：直判拒收，不进入会签', n=hit['name'])}
    roles = [x for x in (K.jl(hit.get('chain')) or []) if x != 'customer']
    chain = [{'role': x, 'status': 'pending'} for x in roles]
    need_cust = hit.get('customer') == 'approve' or 'customer' in (K.jl(hit.get('chain')) or [])
    vals = {'route': hit['id'], 'route_cond': K.cond_text(hit.get('conditions')), 'chain': chain, 'chain_text': _chain_text(chain) + (' → ' + _tr('客户') if need_cust else ''),
            'status': 'pending' if chain else ('approving' if need_cust else 'approved'),
            'current': _tr(SIGN_ROLES[chain[0]['role']]) if chain else (_tr('客户') if need_cust else '—'), 'cust_approval': 'pending' if need_cust else 'na',
            'verdict': 'pending' if (chain or need_cust) else 'accept'}
    db.update(c, 'concession_req', r['id'], vals, raw=True)
    if r.get('ncr'):
        db.update(c, 'ncr', r['ncr'], {'concession': r['id'], 'status': 'reviewing'}, raw=True)
    if chain:
        K.notify(c, ','.join(SIGNERS.get(chain[0]['role']) or ['qc']), _tr('让步申请 {code} 待会签（{role}）', code=r['code'], role=_tr(SIGN_ROLES[chain[0]['role']])),
                 r.get('deviation') or '', level='warn', link=f"/e/concession_req?id={r['id']}")
    return {'msg': _tr('已提交，会签链：{v}', v=_chain_text(chain) or _tr('（无内部会签）'))}


def _can_sign(user, role):
    if user is None:
        return True
    rl = user.get('role_list') or [x.strip() for x in (user.get('roles') or '').split(',') if x.strip()]
    return bool({'admin', 'manager'} & set(rl)) or bool(set(SIGNERS.get(role) or []) & set(rl))


@action('concession_req', 'sign')
def _con_sign(c, r, body, user):
    K.need(r, 'pending', 'signing')
    chain = list(K.jl(r.get('chain')) or [])
    i = _cur(chain)
    if i is None:
        raise HTTPException(409, _tr('会签已完成'))
    role = chain[i]['role']
    if not _can_sign(user, role):
        raise HTTPException(403, _tr('当前卡点是「{v}」，你不能代签', v=_tr(SIGN_ROLES.get(role, role))))
    chain[i] = {**chain[i], 'status': 'signed', 'by': K.who(user), 'at': db.jsonable(clock.now()), 'note': body.get('note') or ''}
    nxt = _cur(chain)
    ctext = _chain_text(chain) + (' → ' + _tr('客户') if r.get('cust_approval') == 'pending' else '')
    if nxt is not None:
        vals = {'chain': chain, 'chain_text': ctext, 'status': 'signing', 'current': _tr(SIGN_ROLES[chain[nxt]['role']])}
        K.notify(c, ','.join(SIGNERS.get(chain[nxt]['role']) or ['qc']), _tr('让步申请 {code} 待会签（{role}）', code=r['code'], role=_tr(SIGN_ROLES[chain[nxt]['role']])),
                 r.get('deviation') or '', level='warn', link=f"/e/concession_req?id={r['id']}")
    elif r.get('cust_approval') == 'pending':
        vals = {'chain': chain, 'chain_text': ctext, 'status': 'approving', 'current': _tr('客户')}
    else:
        vals = {'chain': chain, 'chain_text': ctext, 'status': 'approved', 'current': _tr('会签完成'), 'verdict': 'accept'}
    db.update(c, 'concession_req', r['id'], vals, raw=True)
    return {'msg': _tr('已会签：{v}', v=_chain_text(chain))}


@action('concession_req', 'reject')
def _con_reject(c, r, body, user):
    K.need(r, 'pending', 'signing', 'approving', 'approved')
    chain = list(K.jl(r.get('chain')) or [])
    i = _cur(chain)
    if i is not None:
        chain[i] = {**chain[i], 'status': 'rejected', 'by': K.who(user), 'at': db.jsonable(clock.now()), 'note': body.get('note') or ''}
    db.update(c, 'concession_req', r['id'], {'chain': chain, 'chain_text': _chain_text(chain), 'status': 'rejected', 'verdict': 'reject', 'current': _tr('已驳回')}, raw=True)
    if r.get('ncr'):
        db.update(c, 'ncr', r['ncr'], {'status': 'open'}, raw=True)
    return {'msg': _tr('已驳回')}


@action('concession_req', 'customer_ok')
def _con_cust_ok(c, r, body, user):
    K.need(r, 'approving')
    db.update(c, 'concession_req', r['id'], {'cust_approval': 'approved', 'status': 'approved', 'verdict': 'accept', 'current': _tr('会签完成')}, raw=True)
    return {'msg': _tr('客户已批准，可以接收')}


@action('concession_req', 'customer_ng')
def _con_cust_ng(c, r, body, user):
    K.need(r, 'approving')
    db.update(c, 'concession_req', r['id'], {'cust_approval': 'rejected', 'status': 'rejected', 'verdict': 'reject', 'current': _tr('客户拒绝')}, raw=True)
    if r.get('ncr'):
        db.update(c, 'ncr', r['ncr'], {'status': 'open'}, raw=True)
    return {'msg': _tr('客户拒绝，让步不成立')}


@action('concession_req', 'receive')
def _con_receive(c, r, body, user):
    K.need(r, 'approved')
    db.update(c, 'concession_req', r['id'], {'status': 'accepted', 'current': _tr('已接收')}, raw=True)
    if r.get('ncr'):
        n = db.get(c, 'ncr', r['ncr'])
        if n and n['status'] != 'closed':
            db.update(c, 'ncr', n['id'], {'disposition': 'concession', 'status': 'closed', 'closed_at': clock.now(), 'concession': r['id'],
                                          'action': _tr('让步接收 {code}：{v}', code=r['code'], v=r.get('conditions') or r.get('deviation') or '')[:2000]}, raw=True)
            from ..services.quality import post_ncr_qty
            post_ncr_qty(c, n, user)            # 报工登记的不良：让步接收的件回到那道工序的合格数
    return {'msg': _tr('已接收') + (_tr('，NCR 已按让步接收关闭') if r.get('ncr') else '')}


@action('concession_req', 'ai_draft')
def _con_ai(c, r, body, user):
    from . import ai_qms
    text, by = ai_qms.concession_text(c, r)
    db.update(c, 'concession_req', r['id'], {'reason': text, 'ai_generated': True}, raw=True)
    return {'msg': _tr('已起草申请说明（{by}），请核对后提交', by=_tr('大模型') if by == 'ai' else _tr('规则'))}


K.states('concession_req', ai_draft=['draft'], submit=['draft'], sign=['pending', 'signing'], reject=['pending', 'signing', 'approving', 'approved'],
         customer_ok=['approving'], customer_ng=['approving'], receive=['approved'])
K.form('concession_req', 'sign', K.fld('note', '会签意见'))
K.form('concession_req', 'reject', K.fld('note', '驳回原因'))


# ───────────────────────── 处理方式：接到不合格品处置动作上 ─────────────────────────
def disposal_cfg(c, disp):
    rows = db.rows(c, 'disposal_method', disp=disp, order=TABLES['disposal_method'].c.seq)
    return rows[0] if rows else None


def _ensure_8d(c, n, source='ncr'):
    if db.get(c, 'report_8d', ncr=n['id']):
        return None
    d = db.get(c, 'defect_code', n['defect']) if n.get('defect') else None
    rid = db.insert(c, 'report_8d', {'title': _tr('{v}（{code}）', v=d['name'] if d else _tr('质量问题'), code=n['code']), 'ncr': n['id'], 'defect': n.get('defect'),
                                     'status': 'draft', 'source': source, 'source_ref': n['code']}, raw=True)
    from . import improve
    improve.refresh_8d(c, rid)
    return rid


def _after_disp(disp, item):
    def fn(c, n, body, user, res):
        cfg = disposal_cfg(c, disp)
        if not cfg:
            return res
        n = db.get(c, 'ncr', n['id'])
        extra = []
        if cfg.get('cost') and not n.get('copq_posted'):
            from . import metrics
            amt = metrics.ncr_cost(c, n, disp)
            if amt:
                metrics.post_copq(c, 'internal', _tr(item), amt, n['code'], material=n.get('material'), remark=_tr('不合格品处置：{v}', v=cfg['name']))
                db.update(c, 'ncr', n['id'], {'disposal': cfg['id'], 'copq_posted': True}, raw=True)
                extra.append(_tr('计质量成本 {v:.2f} 元', v=amt))
        elif not n.get('disposal'):
            db.update(c, 'ncr', n['id'], {'disposal': cfg['id']}, raw=True)
        if cfg.get('capa'):
            rid = _ensure_8d(c, n)
            if rid:
                extra.append(_tr('已发起 8D'))
        if extra and isinstance(res, dict):
            res['msg'] = (res.get('msg') or _tr('完成')) + _tr('（{v}）', v=_tr('，').join(extra))
        elif extra:
            res = {'msg': _tr('完成') + _tr('（{v}）', v=_tr('，').join(extra))}
        return res
    return fn


def _before_concession(c, n, body, user):
    cfg = disposal_cfg(c, 'concession')
    if not cfg or not cfg.get('need_approval') or body.get('_from_concession'):
        return None
    t = TABLES['concession_req']
    done = c.execute(sa.select(t.c.id).where((t.c.ncr == n['id']) & t.c.status.in_(('approved', 'accepted'))).limit(1)).first()
    if done:
        return None
    ex = c.execute(sa.select(t.c.id, t.c.code).where((t.c.ncr == n['id']) & t.c.status.in_(('draft', 'pending', 'signing', 'approving'))).limit(1)).first()
    if ex:
        return {'msg': _tr('让步接收需要会签审批：已有让步申请 {code} 在走流程', code=ex.code), 'concession': ex.id}
    rid = db.insert(c, 'concession_req', {'ncr': n['id'], 'material': n.get('material'), 'qty': n.get('qty'), 'deviation': (body.get('remark') or n.get('root_cause') or _tr('见 NCR {code}', code=n['code']))[:190],
                                          'status': 'draft', 'applicant': K.who(user)}, raw=True)
    _con_saved(c, rid, user, 'update')
    code = db.get(c, 'concession_req', rid)['code']
    db.update(c, 'ncr', n['id'], {'concession': rid, 'status': 'reviewing'}, raw=True)
    return {'msg': _tr('处理方式「{v}」需要审批：已建让步申请 {code}，在「让步接收」里提交会签，接收后 NCR 自动关闭', v=cfg['name'], code=code), 'concession': rid}


DISP_ITEM = {'scrap': '报废', 'rework': '返工/返修'}


def install_ncr_wrappers():
    K.wrap_action('ncr', 'scrap', after=_after_disp('scrap', DISP_ITEM['scrap']))
    K.wrap_action('ncr', 'rework', after=_after_disp('rework', DISP_ITEM['rework']))
    K.wrap_action('ncr', 'concession', before=_before_concession)


# ───────────────────────── 录入位置 ─────────────────────────
_EP = {'at': 0.0, 'rows': {}}


def entry_points(c=None) -> dict:
    if time.time() - _EP['at'] > 5:
        try:
            if c is not None:
                rows = db.rows(c, 'qms_entry_point')
            else:
                with db.engine.connect() as cc:
                    rows = db.rows(cc, 'qms_entry_point')
            _EP['rows'] = {r['entity']: r for r in rows}
        except Exception:       # noqa: BLE001 —— 库还没升级时不拦
            _EP['rows'] = {}
        _EP['at'] = time.time()
    return _EP['rows']


def guard(entity, op, body, user, row=None):
    ep = entry_points().get(entity)
    if not ep or ep.get('location') != 'biz' or (user or {}).get('is_api_key') or user is None:
        return None
    ops = [x.strip() for x in (ep.get('ops') or 'create,update').split(',')]
    if op in ops:
        raise HTTPException(409, _tr('{v}设为在业务端录入（{where}），QMS 里只读；要在 QMS 录入，请在「录入位置」里切换 {code}', v=_tr(BY_NAME[entity].label),
                                     where=ep.get('maintain') or _tr('业务端'), code=ep['code']))
    return None


def entry_spec(out):
    eps = entry_points()
    for e in out:
        ep = eps.get(e['name'])
        if ep and ep.get('location') == 'biz':
            e['internal'] = True
            e['entry_biz'] = ep.get('maintain') or ''


def _behavior(loc):
    return _tr('只读（在业务端录入）') if loc == 'biz' else _tr('可新增 / 修改')


@K.on_save('qms_entry_point')
def _ep_saved(c, rid, user, op):
    r = db.get(c, 'qms_entry_point', rid)
    if r['entity'] not in BY_NAME:
        raise HTTPException(400, _tr('没有业务对象 {e}', e=r['entity']))
    db.update(c, 'qms_entry_point', rid, {'entity_label': BY_NAME[r['entity']].label, 'behavior': _behavior(r['location'])}, raw=True)
    _EP['at'] = 0.0


@action('qms_entry_point', 'toggle')
def _ep_toggle(c, r, body, user):
    loc = 'qms' if r['location'] == 'biz' else 'biz'
    db.update(c, 'qms_entry_point', r['id'], {'location': loc, 'behavior': _behavior(loc)}, raw=True)
    _EP['at'] = 0.0
    return {'msg': _tr('{v}改为：{loc}', v=r.get('entity_label') or r['entity'], loc=_tr('业务端录入') if loc == 'biz' else _tr('QMS 录入'))}


def install():
    install_ncr_wrappers()
    if guard not in crud.GUARDS:
        crud.GUARDS.append(guard)
