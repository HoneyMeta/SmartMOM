"""过程管理引擎：扫码工位 + 看板。

扫码工位 = 一串步骤（ps_process / ps_step，制造运营基础平台 › 过程管理引擎维护里能看能改）：每一步等操作工扫一个码，
执行这一步的声明式动作（logic.py：按扫到的值查记录、和参照记录比对、新建 / 修改记录、通知）——都通过 = OK（绿色、短提示音、计数），
任何一个判 NG = 这一步的改动全部回滚，执行 NG 动作（如记一条 NG 上料记录、通知班组长），红色、长提示音，按 ng_policy 停在本步重扫 / 回到第一步 / 跳到某步。
每次扫码记一条过程执行记录（ps_log）。会话（ps_session）记当前步骤、已查到的记录（变量）、OK / NG 计数。
页面：电脑 /ps/run/<编码>、手机 / PDA /m/ps/<编码>；/ps 是所有扫码工位的入口。

看板 = 指标卡（数据集上的一个汇总值，如 NG 率 = NG（%）的平均）+ 图表（和报表一样的查询），按 refresh_s 自动刷新；页面 /board/<编码>。
"""
from ..i18n import _tr
from .. import i18n as _i18n
import copy

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException

from .. import auth, db, schema
from ..perms import declare, require
from . import logic

router = APIRouter()
P_RUN = declare('production.ps.run', '扫码工位：扫码执行', '生产管理')
PERIODS = ('today', '7d', '30d', 'all')


# ───────────────────────── 扫码工位：运行 ─────────────────────────
def _process(c, code) -> dict:
    p = db.get(c, 'ps_process', code=code) if not str(code).isdigit() else db.get(c, 'ps_process', int(code))
    if not p or p.get('status') != 'active':
        raise HTTPException(404, _tr('没有启用的扫码工位 {c}', c=code))
    p['steps'] = db.rows(c, 'ps_step', process=p['id'], order=schema.TABLES['ps_step'].c.seq)
    return p


def _step(p, key):
    return next((s for s in p['steps'] if s['key'] == key), None) or (p['steps'][0] if p['steps'] else None)


def _next_key(p, s):
    if s.get('next'):
        return s['next']
    keys = [x['key'] for x in p['steps']]
    i = keys.index(s['key'])
    if i + 1 < len(keys):
        return keys[i + 1]
    return p.get('loop_to') or keys[0]


def _jsonvars(v):
    out = {}
    for k, x in (v or {}).items():
        if k in ('scan', 'now', 'today', 'user', 'ng_message'):
            continue
        out[k] = db.jsonable(x) if not isinstance(x, dict) else {kk: db.jsonable(vv) for kk, vv in x.items()}
    return out


def view(c, sess, p, last=None) -> dict:
    vars_ = dict(sess.get('vars') or {})
    st = _step(p, sess.get('step'))
    lt = schema.TABLES['ps_log']
    hist = [{k: db.jsonable(v) for k, v in r.items() if k in ('id', 'step', 'value', 'result', 'message', 'time')}
            for r in c.execute(sa.select(lt).where(lt.c.session == sess['id']).order_by(lt.c.id.desc()).limit(8)).mappings()]
    keys = [x['key'] for x in p['steps']]
    return _i18n.tr_obj({
        'session': sess['id'], 'process': {'code': p['code'], 'name': p['name'], 'desc': p.get('desc') or '', 'counters': p.get('counters', True), 'sounds': p.get('sounds', True)},
        'step': {'key': st['key'], 'name': st['name'], 'prompt': logic.render(st.get('prompt') or '', vars_) or st['name'], 'index': keys.index(st['key']) + 1, 'total': len(keys)},
        'steps': [{'key': x['key'], 'name': x['name'], 'cur': x['key'] == st['key']} for x in p['steps']],
        'display': [{'label': d['label'], 'value': logic.render(d['value'], vars_)} for d in p.get('display') or []],
        'counters': {'ok': sess.get('ok') or 0, 'ng': sess.get('ng') or 0}, 'last': last, 'history': hist,
    }, frozenset({'key', 'code', 'value', 'result', 'time', 'session', 'id'}))


def _session(c, sid, user):
    t = _T('ps_session')
    s = c.execute(sa.select(t).where(t.c.id == int(sid))).mappings().first()
    if not s:
        raise HTTPException(404, _tr('扫码会话不存在，请重新打开工位'))
    return dict(s)


def _T(name):
    from ..schema_process import T
    return T[name]


def start(code, user, workstation=None) -> dict:
    with db.engine.begin() as c:
        p = _process(c, code)
        if not p['steps']:
            raise HTTPException(400, _tr('扫码工位 {c} 没有步骤', c=code))
        now = db.clock_wall()
        sid = c.execute(_T('ps_session').insert().values(process=p['id'], workstation=int(workstation) if workstation else None, user=user['username'],
                                                         step=p['steps'][0]['key'], vars={}, ok=0, ng=0, created_at=now, updated_at=now)).inserted_primary_key[0]
        return view(c, _session(c, sid, user), p)


def reset(sid, user) -> dict:
    with db.engine.begin() as c:
        s = _session(c, sid, user)
        p = _process(c, s['process'])
        c.execute(_T('ps_session').update().where(_T('ps_session').c.id == s['id']).values(step=p['steps'][0]['key'], vars={}, updated_at=db.clock_wall()))
        return view(c, _session(c, sid, user), p)


def _log(c, p, s, step, value, result, msg, user):
    db.insert(c, 'ps_log', {'process': p['id'], 'workstation': s.get('workstation'), 'session': s['id'], 'step': step['key'], 'value': str(value)[:200],
                            'result': result, 'message': str(msg or '')[:200], 'user': user['username'], 'time': db.clock.now()}, raw=True)


def scan(sid, value, user) -> dict:
    """执行当前步骤：都通过 = OK / 下一步；判 NG = 回滚这一步，执行 NG 动作并记录。"""
    value = str(value if value is not None else '').strip()
    if not value:
        raise HTTPException(400, _tr('扫码内容是空的'))
    with db.engine.connect() as c0:
        s = _session(c0, sid, user)
        p = _process(c0, s['process'])
    st = _step(p, s['step'])
    vars_ = {**(s.get('vars') or {}), **logic.base_vars(user, scan=value)}
    ops = []
    if st.get('behavior'):
        with db.engine.connect() as c0:
            b = db.get(c0, 'ps_behavior', int(st['behavior']))
        ops += (b or {}).get('ops') or []
    ops += st.get('ops') or []
    try:
        with db.engine.begin() as c:
            logic.run(c, ops, vars_, user)
            nk = _next_key(p, st)
            done_cycle = nk != s['step'] and [x['key'] for x in p['steps']].index(st['key']) == len(p['steps']) - 1
            result = 'ok' if (st.get('count') or done_cycle) else 'next'
            msg = logic.render(st.get('ok_text') or '', vars_) or (_tr('OK') if result == 'ok' else _tr('{n}：{v}', n=st['name'], v=value))
            _log(c, p, s, st, value, result, msg, user)
            c.execute(_T('ps_session').update().where(_T('ps_session').c.id == s['id']).values(
                step=nk, vars=_jsonvars(vars_), ok=(s.get('ok') or 0) + (1 if result == 'ok' else 0), updated_at=db.clock_wall()))
            last = {'result': result, 'message': msg, 'value': value, 'step': st['name']}
            return view(c, _session(c, sid, user), p, last)
    except logic.Ng as ng:
        vars_['ng_message'] = ng.message
        note = ''
        with db.engine.begin() as c:
            try:
                with c.begin_nested():
                    logic.run(c, (st.get('on_ng') or []) + (p.get('on_ng') or []), vars_, user)
            except (logic.Ng, HTTPException, ValueError, KeyError) as ex:        # NG 动作本身出错：照样记 NG，提示里带上
                note = str(getattr(ex, 'message', None) or getattr(ex, 'detail', None) or ex)
            pol = st.get('ng_policy') or 'stay'
            keep = dict(s.get('vars') or {})
            if pol == 'restart':
                nk, keep = p['steps'][0]['key'], {}
            elif pol == 'goto':
                nk = st.get('ng_goto') or st['key']
            else:
                nk = st['key']
            _log(c, p, s, st, value, 'ng', ng.message, user)
            c.execute(_T('ps_session').update().where(_T('ps_session').c.id == s['id']).values(step=nk, vars=keep, ng=(s.get('ng') or 0) + 1, updated_at=db.clock_wall()))
            last = {'result': 'ng', 'message': ng.message, 'value': value, 'step': st['name'], 'note': note}
            return view(c, _session(c, sid, user), p, last)


def processes(c=None) -> list:
    if c is None:
        with db.engine.connect() as conn:
            return processes(conn)
    out = []
    bt = schema.TABLES['ps_binding']
    for p in db.rows(c, 'ps_process', status='active', order=schema.TABLES['ps_process'].c.code):
        steps = db.rows(c, 'ps_step', process=p['id'], order=schema.TABLES['ps_step'].c.seq)
        binds = [dict(r) for r in c.execute(sa.select(bt).where((bt.c.process == p['id']) & (bt.c.active.is_(True)))).mappings()]
        from ..crud import attach_labels
        attach_labels(c, 'ps_binding', binds)
        out.append({'code': p['code'], 'name': p['name'], 'desc': p.get('desc') or '', 'steps': [s['name'] for s in steps], 'path': '/ps/run/' + p['code'],
                    'source': p.get('source') or '', 'bindings': [{'workstation': b.get('workstation'), 'label': b.get('workstation__label') or b.get('line__label') or ''} for b in binds]})
    return _i18n.tr_obj(out, frozenset({'code', 'path', 'source', 'workstation'}))


# ───────────────────────── 看板 ─────────────────────────
def _time_filter(ds_key, period):
    from . import reports
    if period == 'all':
        return []
    ds = reports.DATASETS.get(ds_key)
    f = (ds.time if ds else None) or 'created_at'
    if period == 'today':
        return [{'field': f, 'op': 'today'}]
    return [{'field': f, 'op': 'last_days', 'value': 7 if period == '7d' else 30}]


def board(code, user, period=None) -> dict:
    from . import reports
    with db.engine.connect() as c:
        b = db.get(c, 'board_def', code=code)
    if not b or b.get('status') != 'active':
        raise HTTPException(404, _tr('没有启用的看板 {c}', c=code))
    per = period if period in PERIODS else (b.get('period') or 'today')
    tiles, charts = [], []
    for t in b.get('tiles') or []:
        item = {'label': t['label'], 'unit': t.get('unit') or '', 'good': t.get('good'), 'value': None}
        try:
            res = reports.run(t['dataset'], {'measures': [t['measure']], 'filters': list(t.get('filters') or []) + _time_filter(t['dataset'], per)}, user)
            v = res['rows'][0][0] if res.get('rows') else None
            item['value'] = round(float(v), int(t.get('digits') or 0)) if v is not None else None
        except (HTTPException, KeyError, ValueError, TypeError) as ex:
            item['error'] = str(getattr(ex, 'detail', None) or ex)
        tiles.append(item)
    for ch in b.get('charts') or []:
        item = {'title': ch['title'], 'chart': ch['chart']}
        try:
            cfg = copy.deepcopy(ch['config'])
            cfg['filters'] = list(cfg.get('filters') or []) + _time_filter(ch['dataset'], per)
            item['res'] = reports.run(ch['dataset'], cfg, user, limit=200)
        except (HTTPException, KeyError, ValueError) as ex:
            item['error'] = str(getattr(ex, 'detail', None) or ex)
        charts.append(item)
    return _i18n.tr_obj({'code': b['code'], 'name': b['name'], 'desc': b.get('desc') or '', 'refresh_s': b.get('refresh_s') or 30, 'period': per, 'tiles': tiles, 'charts': charts,
                         'at': db.jsonable(db.clock.now())}, frozenset({'code', 'period', 'chart', 'at', 'res', 'good'}))


# ───────────────────────── 接口 ─────────────────────────
@router.get('/api/ps/processes')
def api_processes(user=Depends(auth.current_user)):
    return processes()


@router.post('/api/ps/sessions')
def api_start(body: dict = Body(...), user=Depends(require(P_RUN))):
    return start(str(body.get('process') or ''), user, body.get('workstation'))


@router.post('/api/ps/sessions/{sid}/scan')
def api_scan(sid: int, body: dict = Body(...), user=Depends(require(P_RUN))):
    return scan(sid, body.get('value'), user)


@router.post('/api/ps/sessions/{sid}/reset')
def api_reset(sid: int, user=Depends(require(P_RUN))):
    return reset(sid, user)


@router.get('/api/ps/boards')
def api_boards(user=Depends(auth.current_user)):
    with db.engine.connect() as c:
        return _i18n.tr_obj([{'code': b['code'], 'name': b['name'], 'desc': b.get('desc') or '', 'path': '/board/' + b['code']}
                             for b in db.rows(c, 'board_def', status='active', order=schema.TABLES['board_def'].c.code)], frozenset({'code', 'path'}))


@router.get('/api/ps/boards/{code}')
def api_board(code: str, period: str = '', user=Depends(auth.current_user)):
    return board(code, user, period or None)


def install(app):
    app.include_router(router)
