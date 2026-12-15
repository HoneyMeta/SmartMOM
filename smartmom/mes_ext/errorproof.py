"""现场防错：上料防错（扫码 → 料号 / 批次 / 效期 / 合格供方 / 冻结批次 → 匹配或拦截）、防错装置（验证打卡、失效上报、修复）、
防错旁路单（申请 → 审批 → 旁路中 → 复原 / 到期；记录旁路期间批次）、样品（送检 / 归还 / 销毁、到期预警）。

接口：
  POST /api/mes/feed/scan {station, code, wo_op?, work_order?, employee?}   上料扫码校验（权限 mes.feed.scan）
  GET  /api/mes/feed/list?station=&blocked=1&days=                          上料防错记录
  POST /api/mes/ep/trigger {device, n}                                       防错装置触发计数（网关 / PLC 推送，equipment.ts.write）
扫码格式：GS1（(01)… (10)批次 (17)效期 YYMMDD）、"料号|批次|效期|供应商"、"料号*批次"、批次号（查批次档案 / 库存）、料号。
"""
from ..i18n import _tr
import re
from datetime import date, timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException

from .. import db, perms
from ..auth import current_user
from ..crud import action, attach_labels, out
from ..schema import TABLES
from ..schema_mes_ext import FEED_RESULT
from .common import (dt_of, employee_of, need, notify, now, raise_andon, saved, tick, to_date, today, who)

router = APIRouter()
P_SCAN = perms.declare('mes.feed.scan', '上料防错扫码', '生产执行')
TRIG_REMARK = '防错装置今日触发计数的日期'
REMINDED: set = set()       # 本进程已提醒过的（重启后可能再提醒一次）
GS1 = re.compile(r'\((\d{2,4})\)([^()]+)')


def parse_code(c, code: str) -> dict:
    """扫码内容 → {material, lot, expiry, supplier}（尽量识别，识别不出的字段为空）。"""
    s = (code or '').strip()
    res = {'material': None, 'lot': None, 'expiry': None, 'supplier': None}
    if not s:
        return res
    if '(' in s and GS1.search(s):
        ai = dict(GS1.findall(s))
        m = db.get(c, 'material', code=ai.get('01', '').lstrip('0') or '-') or db.get(c, 'material', code=ai.get('01', '') or '-') or db.get(c, 'material', code=ai.get('240', '') or '-')
        res['material'] = m
        res['lot'] = ai.get('10')
        if ai.get('17') and len(ai['17']) == 6:
            try:
                res['expiry'] = date(2000 + int(ai['17'][:2]), int(ai['17'][2:4]), int(ai['17'][4:6]) or 1)
            except ValueError:
                pass
    elif '|' in s or '*' in s:
        parts = [x.strip() for x in re.split(r'[|*]', s)]
        res['material'] = db.get(c, 'material', code=parts[0])
        res['lot'] = parts[1] if len(parts) > 1 and parts[1] else None
        if len(parts) > 2 and parts[2]:
            res['expiry'] = to_date(parts[2])
        if len(parts) > 3 and parts[3]:
            res['supplier'] = parts[3]
    else:
        m = db.get(c, 'material', code=s)
        if m:
            res['material'] = m
        else:
            res['lot'] = s
    if res['lot']:
        ml = db.get(c, 'mat_lot', lot=res['lot'])
        if ml:
            res['material'] = res['material'] or (db.get(c, 'material', ml['material']) if ml['material'] else None)
            res['expiry'] = res['expiry'] or ml['expiry']
            res['supplier'] = res['supplier'] or ml['supplier']
            res['lot_row'] = ml
        if not res['material']:
            st = db.get(c, 'stock', lot=res['lot'])
            if st:
                res['material'] = db.get(c, 'material', st['material'])
    return res


def _bom_need(c, wo):
    rows = db.rows(c, 'wo_bom', work_order=wo['id'])
    if rows:
        allowed = {r['material'] for r in rows} | {r['substitute'] for r in rows if r['substitute']}
        req = rows
    else:
        req = db.rows(c, 'bom', product=wo['product'])
        allowed = {r['component'] for r in req}
    return allowed, req


def _lot_exists(c, lot, mat_id):
    if db.get(c, 'mat_lot', lot=lot):
        return True
    st = TABLES['stock']
    if c.execute(sa.select(st.c.id).where((st.c.lot == lot) & ((st.c.material == mat_id) if mat_id else sa.true())).limit(1)).first():
        return True
    try:
        rl = TABLES['receipt_line']
        return c.execute(sa.select(rl.c.id).where(rl.c.lot == lot).limit(1)).first() is not None
    except KeyError:
        return False


def _supplier_of(c, lot, mat_id):
    try:
        rl, pr = TABLES['receipt_line'], TABLES['purchase_receipt']
        r = c.execute(sa.select(pr.c.supplier).join(rl, rl.c.purchase_receipt == pr.c.id).where(rl.c.lot == lot).limit(1)).first()
        if r and r[0]:
            s = db.get(c, 'supplier', r[0])
            return s
    except KeyError:
        pass
    return None


def check_feed(c, station, code, op=None, wo=None, emp=None, user=None) -> dict:
    from .floor import _station_ctx
    if not op and not wo:
        _, _, op = _station_ctx(c, station)
    if op and not wo:
        wo = db.get(c, 'work_order', op['work_order'])
    need(wo, _tr('工作站 {s} 现在没有在做的工单', s=station))
    p = parse_code(c, code)
    m = p['material']
    allowed, req = _bom_need(c, wo)
    req_txt = ', '.join(sorted({(db.get(c, 'material', x) or {}).get('code') or '' for x in allowed}))[:190]
    result, msg = 'ok', ''
    sup_row = None
    if not m:
        result, msg = 'wrong', _tr('不认识的料号 / 批次：{c}', c=code)
    elif m['id'] not in allowed:
        result, msg = 'wrong', _tr('{m} 不在工单 {wo} 的 BOM 里（要求：{r}）', m=m['code'], wo=wo['code'], r=req_txt)
    elif p['lot'] and not _lot_exists(c, p['lot'], m['id']):
        result, msg = 'nolot', _tr('批次 {l} 在仓库里查不到', l=p['lot'])
    elif p['expiry'] and p['expiry'] < today():
        result, msg = 'expired', _tr('批次 {l} 已过期（效期 {d}）', l=p['lot'] or '', d=p['expiry'].isoformat())
    else:
        from ..services.gates import lot_held
        held = p['lot'] and (lot_held(c, p['lot']) or (p.get('lot_row') or {}).get('status') == 'hold')
        if held:
            result, msg = 'hold', _tr('批次 {l} 冻结中，不能投料', l=p['lot'])
        else:
            sup_row = None
            if p['supplier']:
                sup_row = db.get(c, 'supplier', code=p['supplier']) or db.get(c, 'supplier', name=p['supplier'])
            elif p['lot']:
                sup_row = _supplier_of(c, p['lot'], m['id'])
            if sup_row:
                asl = db.get(c, 'supplier_material', supplier=sup_row['id'], material=m['id'])
                if not asl or not asl['approved'] or (asl['valid_to'] and asl['valid_to'] < today()):
                    result, msg = 'uncert', _tr('{s} 不是 {m} 的合格供方（或认证已过期）', s=sup_row['name'], m=m['code'])
    if result == 'ok':
        msg = _tr('{m} 与 BOM 一致', m=m['code']) + (_tr('，批次 {l}', l=p['lot']) if p['lot'] else '')
    rid = db.insert(c, 'feed_check', {'station': station, 'work_order': wo['id'], 'wo_op': op['id'] if op else None, 'scan': code[:190], 'material': m['id'] if m else None,
                                      'bom_req': req_txt, 'lot': p['lot'], 'supplier': (sup_row or {}).get('name') or p['supplier'], 'expiry': p['expiry'],
                                      'result': result, 'msg': msg[:190], 'employee': emp['id'] if emp else None, 'time': now()}, raw=True)
    if result != 'ok':
        eq = db.get(c, 'equipment', code=station)
        notify(c, _tr('上料拦截：{s} {m}', s=station, m=_tr(FEED_RESULT[result])), msg, role='leader', level='warn', link='/mes/feeding', source=_tr('上料防错'))
        if db.setting(c, 'mes_feed_andon', '1') == '1':
            raise_andon(c, 'material', _tr('上料防错拦截：{m}', m=msg), equipment=eq['id'] if eq else None, station=station, by=who(user), source='auto')
    return {'id': rid, 'result': result, 'label': _tr(FEED_RESULT[result]), 'msg': msg, 'ok': result == 'ok', 'work_order': wo['code'],
            'material': m['code'] if m else None, 'lot': p['lot'], 'expiry': db.jsonable(p['expiry'])}


@router.post('/api/mes/feed/scan')
def feed_scan(body: dict = Body(...), user=Depends(perms.require(P_SCAN))):
    need(body.get('code'), _tr('请扫码'))
    need(body.get('station'), _tr('请选择工作站'))
    with db.engine.begin() as c:
        op = db.get(c, 'wo_op', int(body['wo_op'])) if body.get('wo_op') else None
        wo = db.get(c, 'work_order', int(body['work_order'])) if body.get('work_order') else None
        emp = employee_of(c, body.get('employee') or user.get('employee'))
        return check_feed(c, body['station'], str(body['code']), op, wo, emp, user)


@router.get('/api/mes/feed/list')
def feed_list(station: str = '', blocked: int = 0, days: int = 7, user=Depends(perms.require('mes.feed_check.read'))):
    t = TABLES['feed_check']
    cond = [t.c.time >= dt_of(today() - timedelta(days=max(1, days)))]
    if station:
        cond.append(t.c.station == station)
    if blocked:
        cond.append(t.c.result != 'ok')
    with db.engine.connect() as c:
        rows = db.rows(c, 'feed_check', *cond, order=t.c.id.desc(), limit=500)
        attach_labels(c, 'feed_check', rows)
        tot = c.execute(sa.select(t.c.result, sa.func.count()).where(cond[0]).group_by(t.c.result)).all()
    return {'items': out(rows), 'counts': dict(tot)}


# ───────────────────────── 防错装置 / 旁路 ─────────────────────────
def _verify(c, d, kind, result, user, note=''):
    s = None
    from .common import current_shift
    s = current_shift(c)
    db.insert(c, 'ep_verify', {'device': d['id'], 'time': now(), 'shift': s['name'] if s else '', 'result': result, 'kind': kind, 'by': who(user), 'remark': note[:190]}, raw=True)


def _active_bypass(c, did):
    return db.rows(c, 'ep_bypass', device=did, status='active')


@action('ep_device', 'verify')
def _ep_verify(c, d, body, user):
    res = body.get('result') or 'ok'
    need(res in ('ok', 'ng'), _tr('结果只能是通过 / 失效'))
    _verify(c, d, 'verify', res, user, body.get('note') or '')
    vals = {'last_verify': now(), 'last_result': res}
    if res == 'ng':
        vals['status'] = 'fault'
        _fault(c, d, body.get('note') or _tr('验证打卡失效'), user)
    db.update(c, 'ep_device', d['id'], vals, raw=True)
    return {'msg': _tr('验证通过') if res == 'ok' else _tr('验证失效：装置已置为故障，已通知质量并触发安灯')}


def _fault(c, d, note, user):
    ws = db.get(c, 'workstation', d['workstation']) if d['workstation'] else None
    eq = db.get(c, 'equipment', ws['equipment']) if ws and ws['equipment'] else None
    raise_andon(c, 'quality', _tr('防错装置失效：{c} {n}', c=d['code'], n=note), equipment=eq['id'] if eq else None, station=ws['code'] if ws else None, by=who(user))
    notify(c, _tr('防错装置失效：{c} {n}', c=d['code'], n=d['name']), note + _tr('\n失效期间生产的产品需要追溯复检；如需继续生产请申请旁路并执行替代控制方法'), role='qc',
           level='urgent', link=f"/e/ep_device?id={d['id']}", source=_tr('防错验证'))


@action('ep_device', 'fail')
def _ep_fail(c, d, body, user):
    note = body.get('note') or ''
    need(note, _tr('请写失效描述'))
    _verify(c, d, 'fail', 'ng', user, note)
    db.update(c, 'ep_device', d['id'], {'status': 'fault', 'last_result': 'ng'}, raw=True)
    _fault(c, d, note, user)
    return {'msg': _tr('已上报失效，装置置为故障')}


@action('ep_device', 'repair')
def _ep_repair(c, d, body, user):
    _verify(c, d, 'repair', 'ok', user, body.get('note') or '')
    st = 'bypass' if _active_bypass(c, d['id']) else 'online'
    db.update(c, 'ep_device', d['id'], {'status': st, 'last_verify': now(), 'last_result': 'ok'}, raw=True)
    return {'msg': _tr('已修复并验证') + (_tr('（还有生效的旁路单，请复原）') if st == 'bypass' else '')}


@saved('ep_bypass')
def _bp_saved(c, rid, user, op):
    b = db.get(c, 'ep_bypass', rid)
    d = db.get(c, 'ep_device', b['device'])
    ws = db.get(c, 'workstation', d['workstation']) if d and d['workstation'] else None
    vals = {'station': ws['code'] if ws else None}
    if op == 'create':
        need((b['reason'] or '').strip() and (b['alt_control'] or '').strip(), _tr('请写旁路原因和替代控制方法'))
        vals.update({'applicant': b['applicant'] or who(user), 'status': 'pending'})
        db.update(c, 'ep_device', d['id'], {'status': 'bypass_pending'}, raw=True)
        notify(c, _tr('防错旁路待审批：{c}', c=d['code']), b['reason'] or '', role='qc', level='warn', link=f'/e/ep_bypass?id={rid}', source=_tr('防错验证'))
    db.update(c, 'ep_bypass', rid, vals, raw=True)


@action('ep_bypass', 'approve')
def _bp_approve(c, b, body, user):
    need(b['status'] == 'pending', _tr('只有待审批的旁路单能审批'))
    need(not b['applicant'] or b['applicant'] != who(user) or (user and 'admin' in (user.get('role_list') or [])), _tr('申请人不能审批自己的旁路单'), 403)
    start = b['start'] or now()
    end = b['end'] or start + timedelta(hours=24)
    need(end > start, _tr('到期时间要晚于生效时间'))
    db.update(c, 'ep_bypass', b['id'], {'status': 'active', 'approver': who(user), 'start': start, 'end': end}, raw=True)
    db.update(c, 'ep_device', b['device'], {'status': 'bypass'}, raw=True)
    return {'msg': _tr('旁路已生效，到 {t} 为止，按替代控制方法执行', t=end.strftime('%m-%d %H:%M'))}


@action('ep_bypass', 'reject')
def _bp_reject(c, b, body, user):
    db.update(c, 'ep_bypass', b['id'], {'status': 'rejected', 'approver': who(user)}, raw=True)
    d = db.get(c, 'ep_device', b['device'])
    if d['status'] == 'bypass_pending':
        db.update(c, 'ep_device', d['id'], {'status': 'fault' if d['last_result'] == 'ng' else 'online'}, raw=True)
    return {'msg': _tr('已驳回')}


def bypass_lots(c, b, end=None) -> list[str]:
    """旁路期间在这个工作站生产的批次 / 工单（追溯用）。"""
    ws = db.get(c, 'workstation', code=b['station']) if b['station'] else None
    if not ws or not ws['equipment'] or not b['start']:
        return []
    rt, pe, pt = TABLES['report'], TABLES['part_event'], TABLES['part']
    a, e = b['start'], end or b['end'] or now()
    wos = {r[0] for r in c.execute(sa.select(rt.c.work_order).where((rt.c.equipment == ws['equipment']) & (rt.c.start >= a) & (rt.c.start <= e))).all() if r[0]}
    eq = db.get(c, 'equipment', ws['equipment'])
    sns = [r[0] for r in c.execute(sa.select(pe.c.sn).where((pe.c.station == eq['code']) & (pe.c.t >= a) & (pe.c.t <= e)).limit(5000)).all()]
    heats = {r[0] for r in c.execute(sa.select(pt.c.heat).where(pt.c.sn.in_(sns or ['-']))).all() if r[0]}
    codes = [w['code'] for w in db.rows(c, 'work_order', TABLES['work_order'].c.id.in_(wos or {-1}))]
    return sorted(heats) + codes


@action('ep_bypass', 'restore')
def _bp_restore(c, b, body, user):
    lots = bypass_lots(c, b, now())
    db.update(c, 'ep_bypass', b['id'], {'status': 'restored', 'restored_at': now(), 'lots': lots}, raw=True)
    d = db.get(c, 'ep_device', b['device'])
    _verify(c, d, 'verify', 'ok', user, body.get('note') or _tr('旁路复原验证'))
    db.update(c, 'ep_device', d['id'], {'status': 'online', 'last_verify': now(), 'last_result': 'ok'}, raw=True)
    return {'msg': _tr('已复原，旁路期间涉及 {n} 个批次 / 工单', n=len(lots))}


@tick(60, 'ep_bypass_expire')
def expire_bypass():
    t = now()
    with db.engine.begin() as c:
        bt = TABLES['ep_bypass']
        for b in db.rows(c, 'ep_bypass', bt.c.status == 'active', bt.c.end < t):
            lots = bypass_lots(c, b)
            db.update(c, 'ep_bypass', b['id'], {'status': 'expired', 'lots': lots}, raw=True)
            db.update(c, 'ep_device', b['device'], {'status': 'fault'}, raw=True)
            d = db.get(c, 'ep_device', b['device'])
            notify(c, _tr('防错旁路已到期：{c}', c=d['code']), _tr('装置还没复原，已置为故障；请修复验证后复原，或重新申请旁路'), role='qc', level='urgent',
                   link=f"/e/ep_bypass?id={b['id']}", source=_tr('防错验证'))
        # 旁路要求每日验证：24 小时内没有验证打卡就提醒
        for b in db.rows(c, 'ep_bypass', bt.c.status == 'active', bt.c.daily_verify.is_(True)):
            vt = TABLES['ep_verify']
            last = c.execute(sa.select(sa.func.max(vt.c.time)).where(vt.c.device == b['device'])).scalar()
            if (not last or last < t - timedelta(hours=24)) and b['start'] and b['start'] < t - timedelta(hours=24):
                key = f"bp:{b['id']}:{t.date()}"
                if key not in REMINDED:
                    REMINDED.add(key)
                    notify(c, _tr('旁路中的防错装置今天还没验证：{c}', c=b['station'] or ''), '', role='leader', level='warn', link='/mes/errorproof', source=_tr('防错验证'))


@tick(300, 'ep_trig_reset')
def reset_trig():
    k = 'mes_ep_trig_day'
    with db.engine.begin() as c:
        if db.setting(c, k) != today().isoformat():
            c.execute(TABLES['ep_device'].update().values(trig_today=0))
            db.set_setting(c, k, today().isoformat(), TRIG_REMARK)


@router.post('/api/mes/ep/trigger')
def ep_trigger(body: dict = Body(...), user=Depends(perms.require('equipment.ts.write'))):
    with db.engine.begin() as c:
        d = db.get(c, 'ep_device', code=str(body.get('device') or ''))
        need(d, _tr('防错装置不存在'), 404)
        db.update(c, 'ep_device', d['id'], {'trig_today': (d['trig_today'] or 0) + int(body.get('n') or 1)}, raw=True)
    return {'ok': True}


@router.get('/api/mes/ep/overview')
def ep_overview(user=Depends(perms.require('errorproof.ep_device.read'))):
    with db.engine.connect() as c:
        ds = db.rows(c, 'ep_device', order=TABLES['ep_device'].c.code)
        attach_labels(c, 'ep_device', ds)
        bps = db.rows(c, 'ep_bypass', order=TABLES['ep_bypass'].c.id.desc(), limit=200)
        attach_labels(c, 'ep_bypass', bps)
        vt = TABLES['ep_verify']
        due = []
        for d in ds:
            per = {'shift': 12, 'day': 24, 'week': 24 * 7}.get(d['freq'] or 'shift', 12)
            if d['status'] != 'off' and (not d['last_verify'] or d['last_verify'] < now() - timedelta(hours=per)):
                due.append(d['id'])
        recent = db.rows(c, 'ep_verify', vt.c.time >= now() - timedelta(days=7), order=vt.c.time.desc(), limit=200)
        attach_labels(c, 'ep_verify', recent)
    counts = {k: sum(1 for d in ds if d['status'] == k) for k in ('online', 'fault', 'bypass', 'bypass_pending', 'off')}
    return {'devices': out(ds), 'bypasses': out(bps), 'verify_due': due, 'recent': out(recent), 'counts': counts,
            'bypass_active': sum(1 for b in bps if b['status'] in ('pending', 'active'))}


# ───────────────────────── 样品 ─────────────────────────
@action('mes_sample', 'send')
def _sp_send(c, r, body, user):
    db.update(c, 'mes_sample', r['id'], {'status': 'inspect', 'inspect_to': body.get('to') or r['inspect_to'], 'sent_at': now()}, raw=True)
    return {'msg': _tr('已送检')}


@action('mes_sample', 'back')
def _sp_back(c, r, body, user):
    db.update(c, 'mes_sample', r['id'], {'status': 'stock', 'back_at': now()}, raw=True)
    return {'msg': _tr('已归还入库')}


@action('mes_sample', 'destroy')
def _sp_destroy(c, r, body, user):
    db.update(c, 'mes_sample', r['id'], {'status': 'destroyed', 'remark': body.get('note') or r['remark']}, raw=True)
    return {'msg': _tr('已销毁')}


def _sample_warn(t):
    return (t.c.status == 'stock') & t.c.retain_until.isnot(None) & (t.c.retain_until <= today() + timedelta(days=7))


from ..crud import view as _view  # noqa: E402
_view('mes_sample', 'warn', '到期预警')(_sample_warn)
_view('feed_check', 'blocked', '只看拦截')(lambda t: t.c.result != 'ok')


@tick(3600, 'sample_warn')
def sample_warn():
    with db.engine.begin() as c:
        t = TABLES['mes_sample']
        rows = db.rows(c, 'mes_sample', _sample_warn(t))
        key = f'sample:{today()}'
        if rows and key not in REMINDED:
            REMINDED.add(key)
            notify(c, _tr('{n} 个样品 7 天内到留存期限', n=len(rows)), _tr('、').join(r['code'] for r in rows[:10]), role='qc', level='warn',
                   link='/e/mes_sample?view=warn', source=_tr('样品管理'))
