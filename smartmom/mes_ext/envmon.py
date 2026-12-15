"""环境监测：点位（车间 / 区域）、温度 / 湿度 / 粉尘 / 噪声、限值与预警比例、状态（正常 / 预警 / 超限 / 无数据）、超限自动安灯。

数据来源两种：① 点位映射到采集设备的点位（tag_latest，采集器写入），后台每分钟取一次；② 网关推送 POST /api/mes/env/push。
每个点位最多每 5 分钟记一条读数（趋势用）。

接口：
  POST /api/mes/env/push {points: [{code, temp, humidity, dust, noise, t?}]}   网关推送（equipment.ts.write）
  GET  /api/mes/env/overview                                                     看板：各点位 + 近 24 小时超限次数
  GET  /api/mes/env/{id}/trend?hours=24
"""
from ..i18n import _tr
from datetime import timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends

from .. import db, perms
from ..crud import action, attach_labels, out
from ..schema import TABLES
from .common import FW_COMMA, need, now, raise_andon, saved, tick, who

router = APIRouter()
KEYS = ('temp', 'humidity', 'dust', 'noise')
LIM = {'temp': ('temp_lo', 'temp_hi'), 'humidity': ('hum_lo', 'hum_hi'), 'dust': (None, 'dust_hi'), 'noise': (None, 'noise_hi')}
NAMES = {'temp': '温度', 'humidity': '湿度', 'dust': '粉尘', 'noise': '噪声'}
ENV_ST = {'ok': '正常', 'warn': '预警', 'over': '超限', 'nodata': '无数据'}


def judge(p, vals) -> tuple[str, list]:
    if all(vals.get(k) is None for k in KEYS):
        return 'nodata', []
    st, why = 'ok', []
    wp = (p.get('warn_pct') or 90) / 100
    for k in KEYS:
        v = vals.get(k)
        if v is None:
            continue
        lo_k, hi_k = LIM[k]
        lo, hi = p.get(lo_k) if lo_k else None, p.get(hi_k)
        if (hi is not None and v > hi) or (lo is not None and v < lo):
            st = 'over'
            why.append(_tr('{n} {v} 超限', n=_tr(NAMES[k]), v=v))
        elif hi is not None and v >= hi * wp and st != 'over':
            st = 'warn'
            why.append(_tr('{n} {v} 接近上限 {h}', n=_tr(NAMES[k]), v=v, h=hi))
    return st, why


def _limits_txt(p):
    parts = []
    for k in KEYS:
        lo_k, hi_k = LIM[k]
        lo, hi = p.get(lo_k) if lo_k else None, p.get(hi_k)
        if lo is not None or hi is not None:
            parts.append(f"{_tr(NAMES[k])} {'' if lo is None else lo}~{'' if hi is None else hi}")
    return ' / '.join(parts)


@saved('env_point')
def _pt_saved(c, rid, user, op):
    p = db.get(c, 'env_point', rid)
    db.update(c, 'env_point', rid, {'limits_txt': _limits_txt(p)[:190]}, raw=True)


def update_point(c, p, vals, t=None, by=None):
    t = t or now()
    st, why = judge(p, vals)
    upd = {k: vals.get(k) for k in KEYS if vals.get(k) is not None}
    upd.update({'status': st, 'updated': t})
    if st == 'over' and p.get('auto_andon', True):
        a = db.get(c, 'andon', p['andon']) if p.get('andon') else None
        if not a or a['status'] == 'closed':
            aid = raise_andon(c, 'safety', _tr('环境超限：{c} {a} {w}', c=p['code'], a=p['area'] or '', w=_tr('，').join(why)), equipment=p.get('equipment'),
                              station=p['code'], by=by or _tr('环境监测'), source='auto')
            upd['andon'] = aid
    db.update(c, 'env_point', p['id'], upd, raw=True)
    rt = TABLES['env_reading']
    last = c.execute(sa.select(sa.func.max(rt.c.t)).where(rt.c.point == p['id'])).scalar()
    if st != 'nodata' and (not last or last <= t - timedelta(minutes=5) or st != p['status']):
        db.insert(c, 'env_reading', {'point': p['id'], 't': t, **{k: vals.get(k) for k in KEYS}, 'status': st}, raw=True)
    return st


def _map(p):
    out_ = {}
    for x in (p.get('tag_map') or '').replace(FW_COMMA, ',').split(','):
        if '=' in x:
            k, v = x.split('=', 1)
            if k.strip() in KEYS and v.strip():
                out_[k.strip()] = v.strip()
    return out_


@tick(60, 'env_poll')
def poll():
    from ..schema import tag_latest
    with db.engine.begin() as c:
        for p in db.rows(c, 'env_point'):
            m = _map(p)
            if not p['equipment'] or not m:
                continue
            vals = {}
            for k, tag in m.items():
                v = c.execute(sa.select(tag_latest.c.num).where((tag_latest.c.equipment == p['equipment']) & (tag_latest.c.name == tag))).scalar()
                if v is not None:
                    vals[k] = round(float(v), 2)
            if vals:
                update_point(c, p, vals)


@router.post('/api/mes/env/push')
def push(body: dict = Body(...), user=Depends(perms.require('equipment.ts.write'))):
    from ..db import parse_dt
    n, res = 0, []
    with db.engine.begin() as c:
        for x in body.get('points') or []:
            p = db.get(c, 'env_point', code=str(x.get('code') or ''))
            if not p:
                res.append({'code': x.get('code'), 'error': _tr('点位不存在')})
                continue
            vals = {k: float(x[k]) for k in KEYS if x.get(k) not in (None, '')}
            st = update_point(c, p, vals, parse_dt(x.get('t')) or now())
            res.append({'code': p['code'], 'status': st})
            n += 1
    return {'ok': True, 'n': n, 'items': res}


@action('env_point', 'andon')
def _andon(c, p, body, user):
    aid = raise_andon(c, 'safety', _tr('环境异常：{c} {a} {n}', c=p['code'], a=p['area'] or '', n=body.get('note') or p['limits_txt'] or ''), equipment=p['equipment'],
                      station=p['code'], by=who(user))
    db.update(c, 'env_point', p['id'], {'andon': aid}, raw=True)
    return {'msg': _tr('已触发安灯')}


@action('env_point', 'refresh')
def _refresh(c, p, body, user):
    vals = {k: p[k] for k in KEYS}
    st = update_point(c, p, vals, by=who(user))
    return {'msg': _tr('状态：{s}', s=_tr(ENV_ST[st]))}


@router.get('/api/mes/env/overview')
def overview(user=Depends(perms.require('envmon.env_point.read'))):
    t = now()
    rt = TABLES['env_reading']
    with db.engine.connect() as c:
        ps = db.rows(c, 'env_point', order=TABLES['env_point'].c.code)
        attach_labels(c, 'env_point', ps)
        for p in ps:
            p['over24'] = c.execute(sa.select(sa.func.count()).select_from(rt).where((rt.c.point == p['id']) & (rt.c.t >= t - timedelta(hours=24)) & (rt.c.status == 'over'))).scalar()
            p['stale'] = bool(p['updated'] and p['updated'] < t - timedelta(minutes=15))
    return {'items': out(ps), 'counts': {k: sum(1 for p in ps if p['status'] == k) for k in ('ok', 'warn', 'over', 'nodata')}}


@router.get('/api/mes/env/{pid}/trend')
def trend(pid: int, hours: int = 24, user=Depends(perms.require('envmon.env_point.read'))):
    rt = TABLES['env_reading']
    with db.engine.connect() as c:
        p = db.get(c, 'env_point', pid)
        need(p, _tr('点位不存在'), 404)
        rows = db.rows(c, 'env_reading', rt.c.point == pid, rt.c.t >= now() - timedelta(hours=max(1, min(hours, 24 * 31))), order=rt.c.t)
    return {'point': out([p])[0], 'items': out(rows)}
