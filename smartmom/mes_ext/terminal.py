"""现场终端：上岗登录（人脸识别 / 刷工牌 NFC·RFID / PIN 码 / 账号密码）、登录策略（方式开关、PIN / 锁屏规则、人脸服务、版本历史、下发）、
终端注册（激活码）、心跳与健康监控、远程命令（重启 / 锁屏 / 解锁 / 推版本 / 诊断 / 取日志）、版本管理。

工牌读卡器一般是 USB 键盘模式（刷卡 = 输入卡号 + 回车），工位终端的扫码框直接收；安卓平板的 Chrome 也可以用 Web NFC。
人脸识别对接外部人脸服务（登录策略里配地址：POST {url}/identify {image: base64, threshold} → {employee_code, score}；
POST {url}/enroll {employee_code, images: [...]} → {id}）；没配地址时：演示库用"演示比对"（按已采集的人脸库 + 排班 / 工号提示匹配），
正式库提示先配置人脸服务。

接口：
  POST /api/mes/terminal/login {method, uid | emp_code+pin | image(+emp_hint) | username+password, terminal?, workstations?, clock?}
  POST /api/mes/terminal/logout {employee, workstations}
  GET/PUT /api/mes/login/policy   GET /api/mes/login/policy/versions   POST /api/mes/login/policy/push
  POST /api/mes/login/pin {employee, pin}   POST /api/mes/login/unlock {employee}   GET /api/mes/login/log?hours=24
  POST /api/mes/login/face/enroll {employee, images}
  POST /api/mes/terminal/activate {code, model, version}            → {terminal, token}
  POST /api/mes/terminal/heartbeat {terminal, token, version, user, health}   → {commands, policy_version, locked}
  POST /api/mes/terminal/cmd_result {terminal, token, id, ok, result}
  POST /api/mes/terminal/codes {n, workstation, ui_tpl, policy, days}   生成激活码
  POST /api/mes/terminal/batch {ids, cmd, args}                         批量命令
  GET  /api/mes/terminal/health                                          异常告警 / SLA / 心跳热力图
"""
from ..i18n import _tr
import hashlib
import json
import secrets
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException, Request

from .. import auth, db, perms
from ..auth import current_user
from ..crud import action, attach_labels, out
from ..schema import TABLES
from .common import current_shift, employee_of, need, notify, now, saved, setting_json, tick, today, who

router = APIRouter()
P_POLICY = perms.declare('terminal.policy.manage', '登录策略、人脸库、工牌发卡、PIN 解锁', '现场终端')
P_TERM = perms.declare('terminal.device.manage', '终端注册、激活码、远程命令、版本推送', '现场终端')
POLICY = {'methods': {'face': True, 'badge': True, 'pin': True, 'password': True}, 'pin_len': 6, 'pin_max_fail': 5, 'lock_min': 15, 'pin_expire_days': 0,
          'pin_reset': 'leader', 'screen_lock_min': 10, 'auto_logout_min': 480, 'face_threshold': 0.8, 'face_url': '', 'face_liveness': True, 'clock_on_login': True,
          'version': 0}
CMDS = {'restart': '远程重启', 'lock': '锁屏', 'unlock': '解锁', 'push_ver': '推送版本', 'diagnose': '远程诊断', 'logs': '查日志', 'policy': '下发登录策略',
        'ui_tpl': '切换 UI 模板'}
CARD_ST = {'lost': '挂失', 'void': '作废', 'expired': '过期'}
POLICY_REMARK = '现场终端登录策略（生产执行）'
METHOD = {'face': '人脸识别', 'badge': '刷工牌', 'pin': 'PIN 码', 'password': '账号密码'}


def policy(c) -> dict:
    p = setting_json(c, 'mes_login_policy', json.loads(json.dumps(POLICY)))
    p['methods'] = {**POLICY['methods'], **(p.get('methods') or {})}
    return p


def _log(c, terminal, emp, method, ok, reason='', status=None):
    db.insert(c, 'term_login_log', {'time': now(), 'terminal': terminal or '', 'emp_code': (emp or {}).get('code') or '', 'name': (emp or {}).get('name') or '', 'method': method,
                               'ok': ok, 'reason': reason[:190], 'status': status or ('ok' if ok else 'fail')}, raw=True)


def _cred(c, emp_id):
    r = db.get(c, 'emp_cred', employee=emp_id)
    if not r:
        rid = db.insert(c, 'emp_cred', {'employee': emp_id, 'fails': 0}, raw=True)
        r = db.get(c, 'emp_cred', rid)
    return r


def _face_call(url, path, payload):
    req = urllib.request.Request(url.rstrip('/') + path, data=json.dumps(payload).encode(), method='POST',
                                 headers={'Content-Type': 'application/json', 'User-Agent': 'SmartMOM-Face/1.0'})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode('utf-8'))
    except (urllib.error.URLError, ValueError, OSError) as ex:
        raise HTTPException(502, _tr('人脸服务连不上：{e}', e=str(ex)[:150]))


def _face_identify(c, pol, image, hint):
    """返回 (员工, 分数, 原因)。"""
    from .. import i18n
    if pol.get('face_url'):
        r = _face_call(pol['face_url'], '/identify', {'image': image, 'threshold': pol.get('face_threshold', 0.8), 'liveness': pol.get('face_liveness', True)})
        emp = employee_of(c, r.get('employee_code')) if r.get('employee_code') else None
        score = float(r.get('score') or 0)
        if not emp or score < float(pol.get('face_threshold', 0.8)):
            return None, score, r.get('reason') or _tr('没有匹配的人脸（相似度 {s}）', s=round(score, 2))
        return emp, score, ''
    if not i18n.demo_mode():
        raise HTTPException(400, _tr('还没有配置人脸识别服务（登录策略 → 人脸服务地址）'))
    # 演示比对：图像必须有内容；按工号提示或当前班次排班里已采集人脸的人匹配
    need(image and len(image) > 200, _tr('没有拍到人脸，请正对摄像头'))
    cand = []
    if hint:
        e = employee_of(c, hint)
        if e:
            cand = [e]
    if not cand:
        s = current_shift(c)
        teams = {r['team'] for r in db.rows(c, 'shift_roster', day=today(), employee=None) if r['shift'] == (s or {}).get('id') and r['kind'] != 'rest'}
        cand = [e for e in db.rows(c, 'employee') if e['team'] in teams]
    prof = {p['employee']: p for p in db.rows(c, 'face_profile', state='ok')}
    for e in cand:
        if e['id'] in prof:
            return e, 0.93, ''
    return None, 0.0, _tr('人脸库里没有匹配的人（请先采集人脸）')


@router.post('/api/mes/terminal/login')
def terminal_login(body: dict = Body(...), user=Depends(current_user)):
    err = []          # 失败也要把失败次数 / 锁定 / 登录记录提交了再报错；用 403 不用 401（401 会让工位终端的设备账号被登出）
    res = _login(body, err)
    if err:
        raise HTTPException(err[0][0], err[0][1])
    return res


def _login(body, err):
    method = body.get('method') or 'badge'
    need(method in METHOD, _tr('登录方式不对'))
    term = body.get('terminal') or ''
    with db.engine.begin() as c:
        pol = policy(c)
        if not pol['methods'].get(method, True):
            raise HTTPException(403, _tr('登录策略没有启用"{m}"', m=_tr(METHOD[method])))
        emp, reason = None, ''
        if method == 'badge':
            uid = str(body.get('uid') or '').strip().upper()
            need(uid, _tr('请刷工牌'))
            card = db.get(c, 'badge_card', uid=uid)
            if not card:
                emp_try = employee_of(c, uid)          # 读卡器写的是工号的工牌
                if emp_try and not db.rows(c, 'badge_card', employee=emp_try['id']):
                    emp = emp_try
                else:
                    reason = _tr('卡号 {u} 没有登记', u=uid)
            elif card['status'] != 'active':
                reason = _tr('工牌已{s}', s=_tr(CARD_ST.get(card['status'], card['status'])))
            elif card['expiry'] and card['expiry'] < today():
                db.update(c, 'badge_card', card['id'], {'status': 'expired'}, raw=True)
                reason = _tr('工牌已过期')
            else:
                emp = db.get(c, 'employee', card['employee'])
                db.update(c, 'badge_card', card['id'], {'last_used': now()}, raw=True)
        elif method == 'pin':
            emp = employee_of(c, body.get('emp_code'))
            pin = str(body.get('pin') or '')
            if not emp:
                reason = _tr('工号不存在')
            else:
                cr = _cred(c, emp['id'])
                if cr['locked_until'] and cr['locked_until'] > now():
                    _log(c, term, emp, method, False, _tr('已锁定'), 'locked')
                    err.append((423, _tr('连续输错，已锁定到 {t}；请找班长解锁', t=cr['locked_until'].strftime('%H:%M'))))
                    return None
                if not cr['pin_hash']:
                    reason = _tr('还没有设置 PIN 码')
                    emp = None
                elif not auth.check_pw(pin, cr['pin_hash']):
                    fails = (cr['fails'] or 0) + 1
                    vals = {'fails': fails}
                    if fails >= int(pol.get('pin_max_fail') or 5):
                        vals.update({'locked_until': now() + timedelta(minutes=int(pol.get('lock_min') or 15)), 'fails': 0})
                    db.update(c, 'emp_cred', cr['id'], vals, raw=True)
                    reason = _tr('PIN 码不对（第 {n} 次）', n=fails)
                    _log(c, term, emp, method, False, reason, 'locked' if 'locked_until' in vals else 'fail')
                    if 'locked_until' in vals:
                        notify(c, _tr('终端 PIN 锁定：{n}', n=emp['name']), _tr('连续输错 {k} 次', k=fails), role='leader', level='warn', link='/mes/login-policy',
                               source=_tr('登录策略'))
                    err.append((403, reason))
                    return None
                elif pol.get('pin_expire_days') and cr['pin_set_at'] and cr['pin_set_at'] < now() - timedelta(days=int(pol['pin_expire_days'])):
                    reason = _tr('PIN 码已过期，请重设')
                    emp = None
                else:
                    db.update(c, 'emp_cred', cr['id'], {'fails': 0}, raw=True)
        elif method == 'face':
            emp, score, reason = _face_identify(c, pol, body.get('image') or '', body.get('emp_hint'))
            if emp:
                fp = db.get(c, 'face_profile', employee=emp['id'])
                if fp:
                    m, f = (fp['matches'] or 0) + 1, fp['fails'] or 0
                    db.update(c, 'face_profile', fp['id'], {'last_match': now(), 'matches': m, 'success_rate': round(m / (m + f) * 100, 1)}, raw=True)
            elif body.get('emp_hint'):
                e = employee_of(c, body['emp_hint'])
                fp = db.get(c, 'face_profile', employee=e['id']) if e else None
                if fp:
                    m, f = fp['matches'] or 0, (fp['fails'] or 0) + 1
                    db.update(c, 'face_profile', fp['id'], {'fails': f, 'success_rate': round(m / (m + f) * 100, 1)}, raw=True)
        else:
            u = db.get(c, 'sys_user', username=(body.get('username') or '').strip())
            if not u or not u['active'] or not auth.check_pw(body.get('password') or '', u['password_hash']):
                reason = _tr('账号或密码不对')
            elif not u['employee']:
                reason = _tr('账号没有关联员工')
            else:
                emp = db.get(c, 'employee', u['employee'])
        if not emp:
            _log(c, term, None if method != 'pin' else employee_of(c, body.get('emp_code')), method, False, reason)
            err.append((403, reason or _tr('登录失败')))
            return None
        _log(c, term, emp, method, True)
        att = None
        if body.get('clock', pol.get('clock_on_login', True)) and body.get('workstations'):
            at = TABLES['attendance']
            open_ = db.rows(c, 'attendance', at.c.clock_off.is_(None), employee=emp['id'])
            if open_:
                db.update(c, 'attendance', open_[0]['id'], {'workstations': body['workstations']}, raw=True)
                att = open_[0]['id']
            else:
                s = current_shift(c)
                att = db.insert(c, 'attendance', {'employee': emp['id'], 'workstations': body['workstations'], 'shift': s['id'] if s else None, 'clock_on': now(),
                                                  'source': 'terminal'}, raw=True)
        if term:
            t = db.get(c, 'terminal', code=term)
            if t:
                db.update(c, 'terminal', t['id'], {'cur_user': emp['name']}, raw=True)
        team = db.get(c, 'team', emp['team']) if emp['team'] else None
        sk = [s for s in db.rows(c, 'skill', employee=emp['id']) if not s['valid_until'] or s['valid_until'] >= today()]
    return {'ok': True, 'employee': {'id': emp['id'], 'code': emp['code'], 'name': emp['name'], 'post': emp['post'], 'team': (team or {}).get('name'),
                                     'skills': len(sk), 'level': max((int(s['level'] or 2) for s in sk), default=None)},
            'attendance': att, 'method': method, 'msg': _tr('{n} 已上岗', n=emp['name'])}


@router.post('/api/mes/terminal/logout')
def terminal_logout(body: dict = Body(...), user=Depends(current_user)):
    with db.engine.begin() as c:
        emp = employee_of(c, body.get('employee'))
        need(emp, _tr('员工不存在'))
        at = TABLES['attendance']
        for r in db.rows(c, 'attendance', at.c.clock_off.is_(None), employee=emp['id']):
            db.update(c, 'attendance', r['id'], {'clock_off': now(), 'hours': round(max(0.0, (now() - r['clock_on']).total_seconds()) / 3600, 2)}, raw=True)
        if body.get('terminal'):
            t = db.get(c, 'terminal', code=body['terminal'])
            if t:
                db.update(c, 'terminal', t['id'], {'cur_user': None}, raw=True)
    return {'ok': True, 'msg': _tr('{n} 已下岗', n=emp['name'])}


@router.get('/api/mes/login/policy')
def policy_get(user=Depends(current_user)):
    with db.engine.connect() as c:
        p = policy(c)
        faces = defaultdict(int)
        for f in db.rows(c, 'face_profile'):
            faces[f['state']] += 1
        cards = defaultdict(int)
        for b in db.rows(c, 'badge_card'):
            cards[b['status']] += 1
    p = {**p, 'face_url': '***' if p.get('face_url') and not perms.can(user, P_POLICY) else p.get('face_url')}
    return {'policy': p, 'faces': dict(faces), 'cards': dict(cards), 'methods': {k: _tr(v) for k, v in METHOD.items()}}


@router.put('/api/mes/login/policy')
def policy_put(body: dict = Body(...), user=Depends(perms.require(P_POLICY))):
    with db.engine.begin() as c:
        cur = policy(c)
        new = {**cur}
        for k, v in POLICY.items():
            if k in body and k != 'version':
                if k == 'methods':
                    new[k] = {m: bool((body[k] or {}).get(m, cur['methods'].get(m, True))) for m in POLICY['methods']}
                elif isinstance(v, bool):
                    new[k] = bool(body[k])
                elif isinstance(v, (int, float)):
                    try:
                        new[k] = type(v)(float(body[k]))
                    except (TypeError, ValueError):
                        raise HTTPException(400, _tr('{k} 要填数字', k=k))
                else:
                    new[k] = str(body[k] or '')
        need(any(new['methods'].values()), _tr('至少要启用一种登录方式'))
        need(4 <= int(new['pin_len']) <= 8, _tr('PIN 位数要在 4–8 之间'))
        new['version'] = int(cur.get('version') or 0) + 1
        db.set_setting(c, 'mes_login_policy', json.dumps(new, ensure_ascii=False), POLICY_REMARK)
        db.insert(c, 'login_policy_ver', {'version': new['version'], 'content': new, 'note': body.get('note') or '', 'by': who(user), 'time': now(), 'pushed': False}, raw=True)
    return {'ok': True, 'version': new['version']}


@router.get('/api/mes/login/policy/versions')
def policy_versions(user=Depends(current_user)):
    with db.engine.connect() as c:
        rows = db.rows(c, 'login_policy_ver', order=TABLES['login_policy_ver'].c.id.desc(), limit=50)
    return {'items': out(rows)}


@router.post('/api/mes/login/policy/push')
def policy_push(user=Depends(perms.require(P_POLICY))):
    with db.engine.begin() as c:
        p = policy(c)
        n = 0
        for t in db.rows(c, 'terminal'):
            if t['status'] != 'inactive':
                db.insert(c, 'terminal_cmd', {'terminal': t['id'], 'cmd': 'policy', 'args': {'version': p['version']}, 'status': 'queued', 'by': who(user), 'time': now()}, raw=True)
                n += 1
        v = db.get(c, 'login_policy_ver', version=p['version'])
        if v:
            db.update(c, 'login_policy_ver', v['id'], {'pushed': True}, raw=True)
    return {'ok': True, 'msg': _tr('已下发到 {n} 台终端（策略 v{v}）', n=n, v=p['version'])}


@router.post('/api/mes/login/pin')
def set_pin(body: dict = Body(...), user=Depends(current_user)):
    """设置 / 重置 PIN：本人设自己的，或有登录策略权限的人重置别人的。"""
    with db.engine.begin() as c:
        emp = employee_of(c, body.get('employee') or user.get('employee'))
        need(emp, _tr('员工不存在'))
        if emp['id'] != user.get('employee'):
            perms.check(user, P_POLICY)
        pol = policy(c)
        pin = str(body.get('pin') or '')
        need(pin.isdigit() and len(pin) == int(pol['pin_len']), _tr('PIN 码要是 {n} 位数字', n=pol['pin_len']))
        need(len(set(pin)) > 1 and pin not in ('123456', '654321', '12345678'), _tr('PIN 码太简单'))
        cr = _cred(c, emp['id'])
        db.update(c, 'emp_cred', cr['id'], {'pin_hash': auth.hash_pw(pin), 'pin_set_at': now(), 'fails': 0, 'locked_until': None}, raw=True)
    return {'ok': True, 'msg': _tr('PIN 码已设置')}


@router.post('/api/mes/login/unlock')
def unlock(body: dict = Body(...), user=Depends(perms.require(P_POLICY))):
    with db.engine.begin() as c:
        emp = employee_of(c, body.get('employee'))
        need(emp, _tr('员工不存在'))
        cr = _cred(c, emp['id'])
        db.update(c, 'emp_cred', cr['id'], {'fails': 0, 'locked_until': None}, raw=True)
        _log(c, '', emp, 'pin', True, _tr('{u} 解锁', u=who(user)), 'unlocked')
    return {'ok': True, 'msg': _tr('已解锁')}


@router.get('/api/mes/login/log')
def login_log(hours: int = 24, user=Depends(perms.require('terminal.term_login_log.read'))):
    lt = TABLES['term_login_log']
    with db.engine.connect() as c:
        rows = db.rows(c, 'term_login_log', lt.c.time >= now() - timedelta(hours=max(1, hours)), order=lt.c.id.desc(), limit=500)
        locked = [dict(r, name=(db.get(c, 'employee', r['employee']) or {}).get('name')) for r in db.rows(c, 'emp_cred') if r['locked_until'] and r['locked_until'] > now()]
    return {'items': out(rows), 'locked': out(locked), 'fails': sum(1 for r in rows if not r['ok'])}


@router.post('/api/mes/login/face/enroll')
def face_enroll(body: dict = Body(...), user=Depends(perms.require(P_POLICY))):
    imgs = [x for x in body.get('images') or [] if x]
    with db.engine.begin() as c:
        emp = employee_of(c, body.get('employee'))
        need(emp, _tr('员工不存在'))
        pol = policy(c)
        ext = None
        if pol.get('face_url'):
            need(imgs, _tr('请拍照采集'))
            r = _face_call(pol['face_url'], '/enroll', {'employee_code': emp['code'], 'images': imgs})
            ext = str(r.get('id') or emp['code'])
        fp = db.get(c, 'face_profile', employee=emp['id'])
        vals = {'state': 'ok', 'photos': max(len(imgs), int(body.get('photos') or 0) or 1), 'collector': who(user), 'collected_at': now(), 'ext_id': ext}
        if fp:
            db.update(c, 'face_profile', fp['id'], vals, raw=True)
        else:
            db.insert(c, 'face_profile', {'employee': emp['id'], **vals}, raw=True)
    return {'ok': True, 'msg': _tr('已采集 {n} 的人脸', n=emp['name'])}


@action('face_profile', 'collect')
def _fp_collect(c, f, body, user):
    db.update(c, 'face_profile', f['id'], {'state': 'ok', 'photos': int(float(body.get('photos') or 3)), 'collector': who(user), 'collected_at': now()}, raw=True)
    return {'msg': _tr('已记录采集（在终端用摄像头采集时自动上传到人脸服务）')}


@action('face_profile', 'redo')
def _fp_redo(c, f, body, user):
    db.update(c, 'face_profile', f['id'], {'state': 'redo'}, raw=True)
    return {'msg': _tr('已标记重采')}


@action('badge_card', 'lost')
def _bc_lost(c, b, body, user):
    db.update(c, 'badge_card', b['id'], {'status': 'lost'}, raw=True)
    return {'msg': _tr('已挂失，这张卡不能再登录')}


@action('badge_card', 'reissue')
def _bc_reissue(c, b, body, user):
    uid = str(body.get('uid') or '').strip().upper()
    need(uid, _tr('请填新卡号'))
    need(not db.get(c, 'badge_card', uid=uid), _tr('卡号已登记'))
    db.update(c, 'badge_card', b['id'], {'status': 'void'}, raw=True)
    rid = db.insert(c, 'badge_card', {'uid': uid, 'employee': b['employee'], 'issued': today(), 'expiry': b['expiry'], 'status': 'active'}, raw=True)
    return {'msg': _tr('已补卡 {u}，旧卡作废', u=uid), 'id': rid}


@saved('badge_card')
def _bc_saved(c, rid, user, op):
    b = db.get(c, 'badge_card', rid)
    vals = {'uid': (b['uid'] or '').strip().upper()}
    if not b['issued']:
        vals['issued'] = today()
    db.update(c, 'badge_card', rid, vals, raw=True)


# ───────────────────────── 终端注册 / 心跳 / 命令 ─────────────────────────
def _hash(tok):
    return hashlib.sha256(tok.encode()).hexdigest()


def _term(c, code, token):
    t = db.get(c, 'terminal', code=str(code or ''))
    if not t or not token or t['token_hash'] != _hash(token):
        raise HTTPException(403, _tr('终端未激活或令牌不对'))
    return t


@router.post('/api/mes/terminal/codes')
def gen_codes(body: dict = Body(default={}), user=Depends(perms.require(P_TERM))):
    n = max(1, min(int(body.get('n') or 1), 50))
    codes = []
    with db.engine.begin() as c:
        for _ in range(n):
            code = '-'.join(secrets.token_hex(2).upper() for _ in range(3))
            db.insert(c, 'terminal_code', {'code': code, 'workstation': int(body['workstation']) if body.get('workstation') else None, 'ui_tpl': body.get('ui_tpl') or 'standard',
                                           'policy': body.get('policy') or 'default', 'valid_until': today() + timedelta(days=int(body.get('days') or 7)), 'status': 'new',
                                           'created_by': who(user)}, raw=True)
            codes.append(code)
    return {'ok': True, 'codes': codes, 'msg': _tr('已生成 {n} 个激活码', n=n)}


@action('terminal_code', 'void')
def _tc_void(c, r, body, user):
    db.update(c, 'terminal_code', r['id'], {'status': 'void'}, raw=True)
    return {'msg': _tr('已作废')}


@action('terminal_code', 'regen')
def _tc_regen(c, r, body, user):
    code = '-'.join(secrets.token_hex(2).upper() for _ in range(3))
    db.update(c, 'terminal_code', r['id'], {'status': 'void'}, raw=True)
    rid = db.insert(c, 'terminal_code', {'code': code, 'workstation': r['workstation'], 'ui_tpl': r['ui_tpl'], 'policy': r['policy'], 'valid_until': today() + timedelta(days=7),
                                         'status': 'new', 'created_by': who(user)}, raw=True)
    return {'msg': _tr('新激活码 {c}', c=code), 'id': rid}


@router.post('/api/mes/terminal/activate')
def activate(request: Request, body: dict = Body(...), user=Depends(current_user)):
    with db.engine.begin() as c:
        code = db.get(c, 'terminal_code', code=str(body.get('code') or '').strip().upper())
        need(code and code['status'] == 'new', _tr('激活码不对或已使用'))
        need(not code['valid_until'] or code['valid_until'] >= today(), _tr('激活码已过期'))
        tok = secrets.token_urlsafe(24)
        ws = db.get(c, 'workstation', code['workstation']) if code['workstation'] else None
        shop = None
        if ws and ws['line']:
            ln = db.get(c, 'line', ws['line'])
            shop = ln['workshop'] if ln else None
        tid = body.get('terminal')
        t = db.get(c, 'terminal', code=tid) if tid else None
        vals = {'model': (body.get('model') or '')[:190], 'workstation': code['workstation'], 'workshop': shop, 'ui_tpl': code['ui_tpl'], 'policy': code['policy'],
                'status': 'online', 'version': body.get('version') or '', 'heartbeat': now(), 'token_hash': _hash(tok),
                'ip': request.client.host if request.client else None}
        if t:
            db.update(c, 'terminal', t['id'], vals, raw=True)
            rid = t['id']
        else:
            n = len(db.rows(c, 'terminal')) + 1
            term_code = f"TRM-{(ws or {}).get('code') or 'X'}-{n:03d}"[:60]
            while db.get(c, 'terminal', code=term_code):
                n += 1
                term_code = f"TRM-{(ws or {}).get('code') or 'X'}-{n:03d}"[:60]
            rid = db.insert(c, 'terminal', {'code': term_code, **vals}, raw=True)
        db.update(c, 'terminal_code', code['id'], {'status': 'used', 'used_at': now(), 'terminal': rid}, raw=True)
        t = db.get(c, 'terminal', rid)
    return {'ok': True, 'terminal': t['code'], 'token': tok, 'workstation': (ws or {}).get('code'), 'ui_tpl': t['ui_tpl']}


@router.post('/api/mes/terminal/heartbeat')
def heartbeat(request: Request, body: dict = Body(...), user=Depends(current_user)):
    with db.engine.begin() as c:
        t = _term(c, body.get('terminal'), body.get('token'))
        h = body.get('health') or {}
        hist = list(((t['health'] or {}).get('beats')) or [])[-59:]
        hist.append(now().strftime('%H:%M'))
        st = 'abnormal' if (float(h.get('cpu') or 0) > 90 or float(h.get('mem') or 0) > 90 or h.get('error')) else 'online'
        db.update(c, 'terminal', t['id'], {'heartbeat': now(), 'status': st, 'version': body.get('version') or t['version'], 'cur_user': body.get('user') or t['cur_user'],
                                           'health': {**{k: h.get(k) for k in ('cpu', 'mem', 'net', 'error', 'ua', 'screen')}, 'beats': hist,
                                                      'online_min': int(((t['health'] or {}).get('online_min')) or 0) + 1},
                                           'ip': request.client.host if request.client else t['ip']}, raw=True)
        ct = TABLES['terminal_cmd']
        cmds = db.rows(c, 'terminal_cmd', ct.c.status == 'queued', order=ct.c.id, terminal=t['id'])
        for x in cmds:
            db.update(c, 'terminal_cmd', x['id'], {'status': 'sent'}, raw=True)
        p = policy(c)
        t2 = db.get(c, 'terminal', t['id'])
    return {'ok': True, 'commands': [{'id': x['id'], 'cmd': x['cmd'], 'args': x['args'] or {}} for x in cmds], 'policy_version': p['version'], 'locked': bool(t2['locked']),
            'ui_tpl': t2['ui_tpl'], 'screen_lock_min': p['screen_lock_min'], 'auto_logout_min': p['auto_logout_min'], 'methods': p['methods'], 'pin_len': p['pin_len']}


@router.post('/api/mes/terminal/cmd_result')
def cmd_result(body: dict = Body(...), user=Depends(current_user)):
    with db.engine.begin() as c:
        t = _term(c, body.get('terminal'), body.get('token'))
        x = db.get(c, 'terminal_cmd', int(body.get('id') or 0))
        need(x and x['terminal'] == t['id'], _tr('命令不存在'), 404)
        res = body.get('result')
        db.update(c, 'terminal_cmd', x['id'], {'status': 'done' if body.get('ok', True) else 'failed', 'done_at': now(),
                                               'result': res if isinstance(res, str) else json.dumps(res, ensure_ascii=False)[:20000]}, raw=True)
        if x['cmd'] == 'lock':
            db.update(c, 'terminal', t['id'], {'locked': True}, raw=True)
        elif x['cmd'] == 'unlock':
            db.update(c, 'terminal', t['id'], {'locked': False}, raw=True)
        elif x['cmd'] == 'push_ver' and body.get('ok', True):
            db.update(c, 'terminal', t['id'], {'version': (x['args'] or {}).get('version') or t['version']}, raw=True)
            _coverage(c)
    return {'ok': True}


def queue(c, t, cmd, args=None, user=None):
    need(cmd in CMDS, _tr('没有这个命令'))
    return db.insert(c, 'terminal_cmd', {'terminal': t['id'], 'cmd': cmd, 'args': args or {}, 'status': 'queued', 'by': who(user), 'time': now()}, raw=True)


def _cmd_action(cmd):
    def fn(c, t, body, user):
        args = {}
        if cmd == 'push_ver':
            v = body.get('version') or (db.get(c, 'terminal_version', status='current') or {}).get('version')
            need(v, _tr('请填版本号'))
            args = {'version': v}
        if cmd == 'lock':
            db.update(c, 'terminal', t['id'], {'locked': True}, raw=True)
        if cmd == 'unlock':
            db.update(c, 'terminal', t['id'], {'locked': False}, raw=True)
        queue(c, t, cmd, args, user)
        return {'msg': _tr('已下发命令：{c}（终端下次心跳时执行）', c=_tr(CMDS[cmd]))}
    return fn


for _c in ('restart', 'lock', 'unlock', 'push_ver', 'diagnose', 'logs'):
    action('terminal', _c)(_cmd_action(_c))


@router.post('/api/mes/terminal/batch')
def batch(body: dict = Body(...), user=Depends(perms.require(P_TERM))):
    cmd = body.get('cmd')
    n = 0
    with db.engine.begin() as c:
        for i in body.get('ids') or []:
            t = db.get(c, 'terminal', int(i))
            if not t:
                continue
            if cmd == 'ui_tpl':
                db.update(c, 'terminal', t['id'], {'ui_tpl': (body.get('args') or {}).get('ui_tpl') or 'standard'}, raw=True)
            _cmd_action(cmd)(c, t, body.get('args') or {}, user) if cmd in ('restart', 'lock', 'unlock', 'push_ver', 'diagnose', 'logs') else queue(c, t, cmd, body.get('args'), user)
            n += 1
    return {'ok': True, 'msg': _tr('已下发到 {n} 台终端', n=n)}


def _coverage(c):
    ts = [t for t in db.rows(c, 'terminal') if t['status'] != 'inactive']
    for v in db.rows(c, 'terminal_version'):
        cov = round(sum(1 for t in ts if t['version'] == v['version']) / len(ts) * 100, 1) if ts else 0
        db.update(c, 'terminal_version', v['id'], {'coverage': cov}, raw=True)


@action('terminal_version', 'push')
def _tv_push(c, v, body, user):
    ids = [x.strip() for x in str(body.get('terminals') or '').split(',') if x.strip()]
    ts = [t for t in db.rows(c, 'terminal') if t['status'] != 'inactive' and (not ids or t['code'] in ids)]
    for t in ts:
        queue(c, t, 'push_ver', {'version': v['version']}, user)
    if not ids:
        for o in db.rows(c, 'terminal_version', status='current'):
            if o['id'] != v['id']:
                db.update(c, 'terminal_version', o['id'], {'status': 'archived'}, raw=True)
        db.update(c, 'terminal_version', v['id'], {'status': 'current', 'rel_date': v['rel_date'] or today()}, raw=True)
    else:
        db.update(c, 'terminal_version', v['id'], {'status': 'partial', 'rel_date': v['rel_date'] or today()}, raw=True)
    _coverage(c)
    return {'msg': _tr('已向 {n} 台终端推送 {v}', n=len(ts), v=v['version'])}


@action('terminal_version', 'rollback')
def _tv_rollback(c, v, body, user):
    return _tv_push(c, v, {}, user) | {'msg': _tr('已回退到 {v}', v=v['version'])}


@tick(30, 'terminal_offline')
def offline():
    t = now()
    with db.engine.begin() as c:
        tt = TABLES['terminal']
        for r in db.rows(c, 'terminal', tt.c.status.in_(('online', 'abnormal')), tt.c.heartbeat < t - timedelta(seconds=120)):
            db.update(c, 'terminal', r['id'], {'status': 'offline'}, raw=True)
            h = dict(r['health'] or {})
            alerts = list(h.get('alerts') or [])[-19:]
            alerts.append({'t': t.strftime('%Y-%m-%d %H:%M'), 'msg': _tr('离线（心跳超时）')})
            h['alerts'] = alerts
            db.update(c, 'terminal', r['id'], {'health': h}, raw=True)


@router.get('/api/mes/terminal/health')
def health(user=Depends(perms.require('terminal.terminal.read'))):
    t = now()
    with db.engine.connect() as c:
        ts = db.rows(c, 'terminal', order=TABLES['terminal'].c.code)
        attach_labels(c, 'terminal', ts)
        cmds = db.rows(c, 'terminal_cmd', TABLES['terminal_cmd'].c.time >= t - timedelta(hours=24), order=TABLES['terminal_cmd'].c.id.desc(), limit=200)
        attach_labels(c, 'terminal_cmd', cmds)
    alerts = []
    heat = []
    month_min = max(1, (t - t.replace(day=1, hour=0, minute=0, second=0)).total_seconds() / 60)
    for x in ts:
        h = x['health'] or {}
        for a in h.get('alerts') or []:
            if a['t'] >= (t - timedelta(hours=24)).strftime('%Y-%m-%d %H:%M'):
                alerts.append({'terminal': x['code'], **a})
        if x['status'] == 'abnormal':
            alerts.append({'terminal': x['code'], 't': db.jsonable(x['heartbeat']), 'msg': _tr('资源告警 CPU {c}% 内存 {m}%', c=h.get('cpu'), m=h.get('mem'))})
        beats = set(h.get('beats') or [])
        heat.append({'terminal': x['code'], 'status': x['status'], 'cells': [(t - timedelta(minutes=59 - i)).strftime('%H:%M') in beats for i in range(60)]})
        x['sla'] = round(min(100.0, (h.get('online_min') or 0) * 100 / month_min), 1)
    return {'alerts': sorted(alerts, key=lambda a: a['t'], reverse=True)[:100], 'heat': heat,
            'sla': [{'terminal': x['code'], 'sla': x['sla'], 'status': x['status']} for x in ts], 'commands': out(cmds),
            'counts': {k: sum(1 for x in ts if x['status'] == k) for k in ('online', 'abnormal', 'offline', 'inactive')}}
