"""工装模具：领用与归还（领用上机 / 归还入库 / 送修发出 / 送修返回，联动模具状态、所在设备、位置和移模记录）、寿命策略匹配与档位、
模次寿命（寿命比例、剩余、月均用量、还能用几个月、建议动作、寿命事先通知、寿命记录表）、点检有效期、发布到主数据中心（ERP / 开放平台事件）。"""
from ..i18n import _tr
from datetime import timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException

from .. import db, perms
from ..crud import action, attach_labels, out
from ..schema import TABLES
from .common import fnum, need, notify, now, saved, tick, today, who

router = APIRouter()
P_NOTICE = perms.declare('eam.tooling.notice', '发模具寿命事先通知', '设备运维')
MOLD_T = ('pattern', 'core_box', 'die')
OVER_LIFE = {'block': '禁止领用', 'notify': '通知后可用', 'allow': '允许继续'}
TXN_STATUS = {'borrow': 'on_machine', 'return': 'in_stock', 'repair_out': 'out', 'repair_in': 'in_stock'}


def kind_of(t) -> str:
    return 'fixture' if (t.get('ttype') in ('fixture', 'gauge')) else 'mold'


def owner_kind(t) -> str:
    return 'customer' if t.get('customer_asset') or t.get('acquire') == 'customer' else 'self'


# ───────────────────────── 寿命策略 ─────────────────────────
def match_policy(c, t):
    """匹配寿命策略：对象（模具 / 工装）一致，分类 / 类型 / 权属满足，优先级数字小的先。"""
    pt = TABLES['tooling_policy']
    for p in db.rows(c, 'tooling_policy', pt.c.status == 'active', order=(pt.c.priority, pt.c.id)):
        if p.get('kind') and p['kind'] != kind_of(t):
            continue
        if p.get('cond_category') and p['cond_category'] != t.get('category'):
            continue
        if p.get('cond_type') and p['cond_type'] != t.get('tooling_type'):
            continue
        if p.get('cond_owner') not in (None, 'any') and p['cond_owner'] != owner_kind(t):
            continue
        return p
    return None


def monthly_use(c, t) -> float | None:
    """月均用量：每日快照的模次增量，折成 30 天。"""
    snaps = db.rows(c, 'tooling_txn', tooling=t['id'], order=TABLES['tooling_txn'].c.time)
    pts = [(x['time'], x['shots']) for x in snaps if x.get('time') and x.get('shots') is not None]
    if t.get('shots') is not None:
        pts.append((now(), t['shots']))
    pts = [p for p in pts if p[0] >= now() - timedelta(days=180)]
    if len(pts) >= 2 and pts[-1][0] > pts[0][0]:
        d = (pts[-1][0] - pts[0][0]).total_seconds() / 86400
        inc = (pts[-1][1] or 0) - (pts[0][1] or 0)
        if d >= 1 and inc > 0:
            return round(inc / d * 30, 1)
    return None


def life_info(c, t) -> dict:
    life, used = t.get('life_shots'), t.get('shots') or 0
    p = match_policy(c, t)
    ratio = round(used / life, 4) if life else None
    remain = (life - used) if life else None
    mu = monthly_use(c, t)
    months = round(remain / mu, 1) if remain is not None and mu else None
    w, y, r = (fnum(p.get('watch_pct'), 70), fnum(p.get('yellow_pct'), 85), fnum(p.get('red_pct'), 95)) if p else (70, 85, 95)
    level = 'ok'
    if ratio is not None:
        pct = ratio * 100
        level = 'red' if pct >= r else 'yellow' if pct >= y else 'watch' if pct >= w else 'ok'
    if p and p.get('remain_threshold') and remain is not None and remain <= p['remain_threshold'] and level in ('ok', 'watch'):
        level = 'yellow'
    prep = (p or {}).get('prep_days')
    if months is not None and prep and months * 30 <= prep and level in ('ok', 'watch'):
        level = 'yellow'
    act = {'ok': _tr('正常使用'), 'watch': _tr('关注：安排下次保养时检查型腔磨损'),
           'yellow': _tr('黄警：启动备模（备模周期 {d} 天），通知客户 / 采购', d=prep or '—'),
           'red': _tr('红警：停止排产，按策略处理（{v}）', v=_tr(OVER_LIFE.get((p or {}).get('over_life') or 'notify', '')))}[level]
    return {'id': t['id'], 'code': t['code'], 'name': t['name'], 'kind': kind_of(t), 'owner_kind': owner_kind(t), 'owner': t.get('owner'),
            'product': t.get('product'), 'life': life, 'used': used, 'ratio': ratio, 'remain': remain, 'monthly': mu, 'months_left': months,
            'policy': p['code'] if p else None, 'policy_name': p['name'] if p else None, 'thresholds': [w, y, r], 'level': level, 'action': act,
            'life_unit': t.get('life_unit') or 'shots', 'status': t.get('status'), 'equipment': t.get('equipment')}


@tick(3600, 'eam_tooling_life')
def life_tick():
    """刷新寿命档位和点检状态；新进入黄警 / 红警的提醒设备员（客户模具同时提醒发事先通知）。"""
    d = today()
    with db.engine.begin() as c:
        for t in db.rows(c, 'tooling'):
            info = life_info(c, t)
            vals = {}
            if info['level'] != t.get('life_level'):
                vals['life_level'] = info['level']
                if info['level'] in ('yellow', 'red'):
                    notify(c, _tr('{code} {name} 寿命{lv}：已用 {pct:.0f}%', code=t['code'], name=t['name'], lv=_tr('红警') if info['level'] == 'red' else _tr('黄警'),
                                  pct=(info['ratio'] or 0) * 100), content=info['action'], role='maint', level='warn', link='/eam/tooling/life')
            cv = t.get('check_valid_to')
            if cv:
                cs = 'expired' if cv < d else 'expiring' if (cv - d).days <= 15 else 'valid'
                if cs != t.get('check_status'):
                    vals['check_status'] = cs
            if vals:
                db.update(c, 'tooling', t['id'], vals, raw=True)


@router.get('/api/eam/tooling/life')
def tooling_life(kind: str = '', level: str = '', user=Depends(perms.require('equipment.tooling.read'))):
    with db.engine.connect() as c:
        tools = db.rows(c, 'tooling', order=TABLES['tooling'].c.code)
        sc = perms.scope_cond(user, 'tooling')
        if sc is not None:
            ids = {x['id'] for x in db.rows(c, 'tooling', sc)}
            tools = [t for t in tools if t['id'] in ids]
        attach_labels(c, 'tooling', tools)
        rows = []
        for t in tools:
            info = life_info(c, t)
            if kind and info['kind'] != kind:
                continue
            if level and info['level'] != level:
                continue
            info['product__label'] = t.get('product__label')
            info['equipment__label'] = t.get('equipment__label')
            rows.append(info)
    cnt = {}
    for r in rows:
        cnt[r['level']] = cnt.get(r['level'], 0) + 1
    rows.sort(key=lambda r: ({'red': 0, 'yellow': 1, 'watch': 2, 'ok': 3}[r['level']], -(r['ratio'] or 0)))
    return {'items': rows, 'counts': cnt}


@router.post('/api/eam/tooling/{tid}/notice')
def tooling_notice(tid: int, body: dict = Body(default={}), user=Depends(perms.require(P_NOTICE))):
    """寿命事先通知：客户模具发给客户（消息通道 EAM-CUSTOMER 配置了就外发）+ 站内通知销售 / 计划；本方模具通知采购。"""
    with db.engine.begin() as c:
        t = db.get(c, 'tooling', tid)
        need(t, _tr('记录不存在'), 404)
        info = life_info(c, t)
        title = _tr('模具寿命事先通知：{code} {name}', code=t['code'], name=t['name'])
        content = _tr('设计寿命 {life}，已生产 {used}（{pct:.0f}%），剩余 {remain}；月均 {mu}，预计还能用 {m} 个月。建议：{a}', life=info['life'] or '—', used=info['used'],
                      pct=(info['ratio'] or 0) * 100, remain=info['remain'] if info['remain'] is not None else '—', mu=info['monthly'] or '—',
                      m=info['months_left'] if info['months_left'] is not None else '—', a=info['action'])
        if body.get('note'):
            content += '\n' + str(body['note'])
        sent_ext = False
        try:
            from ..sysadmin import channels
            ch = db.get(c, 'msg_channel', code='EAM-CUSTOMER')
            if ch and ch.get('status') == 'active' and info['owner_kind'] == 'customer':
                sent_ext = bool(channels.send(c, 'EAM-CUSTOMER', title, content))
        except Exception:      # noqa: BLE001
            pass
        for role in (('planner', 'sales') if info['owner_kind'] == 'customer' else ('buyer', 'planner')):
            notify(c, title, content, role=role, level='warn', link='/eam/tooling/life')
        db.update(c, 'tooling', tid, {'remark': ((t.get('remark') or '') + _tr('\n{d} 已发寿命事先通知', d=today().isoformat())).strip()[:190]}, raw=True)
    return {'ok': True, 'msg': _tr('已发寿命事先通知') + (_tr('（已外发给客户）') if sent_ext else ''), 'content': content}


# ───────────────────────── 领用与归还 ─────────────────────────
@saved('tooling_txn')
def _txn_saved(c, rid, user, op):
    if op != 'create':
        return
    x = db.get(c, 'tooling_txn', rid)
    t = db.get(c, 'tooling', x['tooling'])
    need(t, _tr('模具不存在'))
    k = x['kind']
    ok_ = owner_kind(t)
    vals = {'owner_kind': _tr('客户') if ok_ == 'customer' else _tr('本方'), 'shots': t.get('shots') or 0, 'handler': x.get('handler') or who(user),
            'time': x.get('time') or now(), 'status': TXN_STATUS[k]}
    tv = {}
    if k == 'borrow':
        need(t.get('status') in ('available', None, 'accepting'), _tr('{code} 当前状态是“{s}”，不能领用上机', code=t['code'], s=t.get('status') or ''))
        need(x.get('equipment'), _tr('领用上机要选设备'))
        info = life_info(c, t)
        pol = match_policy(c, t)
        if info['level'] == 'red' and (pol or {}).get('over_life') == 'block':
            raise HTTPException(400, _tr('{code} 已到寿命红警，策略“{p}”禁止领用', code=t['code'], p=pol['name']))
        if t.get('check_status') == 'expired' and kind_of(t) == 'fixture':
            raise HTTPException(400, _tr('{code} 点检已过有效期，先点检再领用', code=t['code']))
        tv = {'status': 'in_use', 'equipment': x['equipment']}
    elif k == 'return':
        tv = {'status': 'available', 'equipment': None, 'location': x.get('place') or t.get('location')}
    elif k == 'repair_out':
        if ok_ == 'customer':
            need(x.get('auth_no') or t.get('auth_no'), _tr('客户模具出厂送修要填客户授权编号'))
        tv = {'status': 'out', 'equipment': None, 'location': x.get('place') or _tr('外部送修')}
    elif k == 'repair_in':
        need(t.get('status') == 'out', _tr('{code} 不在外，不需要送修返回', code=t['code']))
        tv = {'status': 'available', 'location': x.get('place') or t.get('location'), 'last_maint_shots': t.get('shots') or 0}
    if not x.get('auth_no') and t.get('auth_no'):
        vals['auth_no'] = t['auth_no']
    db.update(c, 'tooling_txn', rid, vals, raw=True)
    db.update(c, 'tooling', t['id'], tv, raw=True)
    # 之前的“已上机 / 在外”单据结案
    tt = TABLES['tooling_txn']
    if k in ('return', 'repair_out'):
        for p in db.rows(c, 'tooling_txn', tt.c.tooling == t['id'], tt.c.id != rid, tt.c.status == 'on_machine'):
            db.update(c, 'tooling_txn', p['id'], {'status': 'returned'}, raw=True)
    if k == 'repair_in':
        for p in db.rows(c, 'tooling_txn', tt.c.tooling == t['id'], tt.c.id != rid, tt.c.status == 'out'):
            db.update(c, 'tooling_txn', p['id'], {'status': 'returned'}, raw=True)
    # 模具（不含夹具 / 检具）同时记移模记录
    if kind_of(t) == 'mold':
        reason = {'borrow': 'changeover', 'return': 'storage', 'repair_out': 'maint', 'repair_in': 'storage'}[k]
        db.insert(c, 'mold_move', {'tooling': t['id'], 'from_equipment': t.get('equipment'), 'to_equipment': x.get('equipment') if k == 'borrow' else None,
                                   'time': vals['time'], 'shots': t.get('shots') or 0, 'reason': reason, 'location': x.get('place'), 'by': vals['handler']}, raw=True)


# ───────────────────────── 列表视图：模具台账 / 工装夹具台账 ─────────────────────────
from .. import crud  # noqa: E402


@crud.view('tooling', 'molds', '模具')
def _v_molds(t):
    return t.c.ttype.notin_(('fixture', 'gauge'))


@crud.view('tooling', 'fixtures', '工装夹具')
def _v_fixtures(t):
    return t.c.ttype.in_(('fixture', 'gauge'))


@crud.view('team', 'maint', '维护团队')
def _v_maint_team(t):
    return t.c.is_maint.is_(True)


# ───────────────────────── 发布到主数据中心 / 打印 ─────────────────────────
@action('tooling', 'publish')
def _tooling_publish(c, r, body, user):
    from ..erp import integration
    payload = {k: db.jsonable(v) for k, v in r.items() if k != 'ext'}
    eid = integration.emit(c, 'tooling.published', 'tooling', r['code'], payload, key=f"tooling.published:{r['code']}:{db.jsonable(r.get('updated_at'))}")
    db.update(c, 'tooling', r['id'], {'published_at': now()}, raw=True)
    return {'msg': _tr('已发布到主数据中心') + (_tr('（已排队投递给订阅方）') if eid else _tr('（没有订阅方，记了发布时间）'))}
