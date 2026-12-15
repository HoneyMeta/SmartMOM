"""组态（独立组态 / 场景组态 / 模板组态）与大屏参数配置：

  画面 scada_view.canvas = {"bgImage": 背景图地址, "widgets": [{id, type, x, y, w, h, props}]}；type = text 文本 / value 数值 / lamp 指示灯 / gauge 仪表 / chart 曲线 /
       bar 进度条 / image 图片 / rect 色块 / equip 设备卡片 / hotspot 热点（运行时点了跳到 props.link，或打开 props.device 的设备页）
  绑定 props.equipment + props.path（设备的点位路径）；数值 / 指示灯 / 仪表 / 进度条取最新值（tag_latest），曲线取时序库最近 props.hours 小时
       或 props.device + props.prop（物联网平台的设备属性，取设备影子；曲线取这个属性的时序，smartmom/iot/api.py scada_values），键 "dev:<设备>|<属性>"
  接口 GET /api/eam/scada/{id}/data（运行时数据）、POST …/{id}/share（分享令牌）、GET /api/eam/scada/public/{token}（免登录只读：只返回画面上绑定的测点）
       POST /api/eam/scada/screen（大屏参数配置：选设备和变量 → 自动排版生成大屏画面，返回链接）
"""
from ..i18n import _tr
import secrets
from datetime import timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException

from .. import db, perms
from ..crud import action
from ..schema import TABLES
from .common import fnum, jload, need, now, saved

router = APIRouter()
BOUND = ('value', 'lamp', 'gauge', 'chart', 'bar', 'equip')


def widgets(v) -> list:
    cv = jload(v.get('canvas'), {}) or {}
    return [w for w in (cv.get('widgets') or []) if isinstance(w, dict)]


@saved('scada_view')
def _view_saved(c, rid, user, op):
    v = db.get(c, 'scada_view', rid)
    eqs = {int(w['props']['equipment']) for w in widgets(v) if isinstance(w.get('props'), dict) and str(w['props'].get('equipment') or '').isdigit()}
    eqs |= {f"d{w['props']['device']}" for w in widgets(v) if isinstance(w.get('props'), dict) and str(w['props'].get('device') or '').isdigit()}
    if (v.get('devices') or 0) != len(eqs):
        db.update(c, 'scada_view', rid, {'devices': len(eqs)}, raw=True)


@action('scada_view', 'share')
def _view_share(c, r, body, user):
    tok = r.get('share_token') or secrets.token_urlsafe(18)
    db.update(c, 'scada_view', r['id'], {'share_token': tok, 'status': 'published'}, raw=True)
    return {'msg': _tr('分享链接：/scada/share/{t}', t=tok), 'token': tok, 'url': f'/scada/share/{tok}'}


@action('scada_view', 'unshare')
def _view_unshare(c, r, body, user):
    db.update(c, 'scada_view', r['id'], {'share_token': None}, raw=True)


@action('scada_view', 'copy')
def _view_copy(c, r, body, user):
    nid = db.insert(c, 'scada_view', {'name': _tr('{n}（副本）', n=r['name']), 'kind': 'free' if r.get('kind') == 'template' else r.get('kind'), 'width': r.get('width'),
                                      'height': r.get('height'), 'bg': r.get('bg'), 'refresh_s': r.get('refresh_s'), 'canvas': jload(r.get('canvas'), {}),
                                      'description': r.get('description'), 'status': 'draft'})
    _view_saved(c, nid, user, 'create')
    return {'msg': _tr('已复制'), 'id': nid, 'url': f'/eam/scada/{nid}/edit'}


def view_data(c, v) -> dict:
    """画面上绑定测点的最新值 + 曲线数据：{"<设备>|<点位>": {value, ts, unit}}, {"<部件 id>": [[t, v]...]}。"""
    from .. import ts
    from ..schema import ts_point_t
    tl = db.metadata.tables['tag_latest']
    vals, series, eqinfo = {}, {}, {}
    ws = [w for w in widgets(v) if w.get('type') in BOUND and isinstance(w.get('props'), dict)]
    for w in ws:
        p = w['props']
        eid = int(fnum(p.get('equipment'), 0))
        if not eid:
            continue
        if eid not in eqinfo:
            e = db.get(c, 'equipment', eid)
            eqinfo[eid] = {'code': (e or {}).get('code'), 'name': (e or {}).get('name'), 'status': (e or {}).get('status'), 'health': (e or {}).get('health_score')}
        path = p.get('path')
        if not path:
            continue
        k = f'{eid}|{path}'
        if k not in vals:
            r = c.execute(sa.select(tl.c.num, tl.c.value, tl.c.ts).where(tl.c.equipment == eid, tl.c.name == path).order_by(tl.c.ts.desc()).limit(1)).first()
            vals[k] = {'value': (r[0] if r[0] is not None else r[1]) if r else None, 'ts': db.jsonable(r[2]) if r else None}
        if w['type'] == 'chart':
            key = c.execute(sa.select(ts_point_t.c.key).where(ts_point_t.c.equipment == eid, ts_point_t.c.name == path).limit(1)).scalar()
            hrs = fnum(p.get('hours'), 2) or 2
            pts = []
            if key:
                try:
                    if hrs > 12:
                        pts = [[x['bucket'], x['avg']] for x in ts.rollup(key, now() - timedelta(hours=hrs), now(), '1h')]
                    else:
                        pts = [[x['ts'], x['value']] for x in ts.raw(key, now() - timedelta(hours=hrs), now() + timedelta(seconds=1), limit=2000)]
                except (KeyError, ValueError):
                    pts = []
            series[w.get('id') or k] = pts
    try:          # 物联网平台：绑定设备属性的控件
        from ..iot.api import scada_values
        dv, ds = scada_values(c, [w for w in widgets(v) if w.get('type') in BOUND + ('hotspot',)])
        vals.update(dv)
        series.update(ds)
    except ImportError:
        pass
    return {'values': vals, 'series': series, 'equipment': {str(k): v_ for k, v_ in eqinfo.items()}, 'now': db.jsonable(now())}


def _view_out(v):
    return {k: db.jsonable(v.get(k)) for k in ('id', 'code', 'name', 'kind', 'width', 'height', 'bg', 'refresh_s', 'status', 'description')} | {'canvas': jload(v.get('canvas'), {}) or {}}


@router.get('/api/eam/scada/{vid}/data')
def scada_data(vid: int, user=Depends(perms.require('iot.scada_view.read'))):
    with db.engine.connect() as c:
        v = db.get(c, 'scada_view', vid)
        need(v, _tr('记录不存在'), 404)
        return {'view': _view_out(v), **view_data(c, v)}


@router.get('/api/eam/scada/public/{token}')
def scada_public(token: str):
    """分享链接（免登录、只读）：只返回这个画面和它绑定的测点数据。"""
    if not token or len(token) < 16:
        raise HTTPException(404, _tr('链接无效'))
    with db.engine.connect() as c:
        v = db.get(c, 'scada_view', share_token=token)
        if not v:
            raise HTTPException(404, _tr('链接无效或已取消分享'))
        return {'view': _view_out(v), **view_data(c, v)}


@router.post('/api/eam/scada/screen')
def make_screen(body: dict = Body(...), user=Depends(perms.require('iot.scada_view.create'))):
    """大屏参数配置：{name, equipment: [id], points: [点位路径], hours?, share?} → 每台设备一行：设备卡片 + 每个变量一个数值块 + 第一个变量的曲线；返回链接。"""
    with db.engine.begin() as c:
        return build_screen(c, body, user)


def build_screen(c, body, user=None) -> dict:
    eids = [int(x) for x in body.get('equipment') or [] if str(x).isdigit()]
    paths = [str(p) for p in body.get('points') or [] if p]
    need(eids, _tr('请选设备'))
    need(paths, _tr('请选变量'))
    W = 1920
    tile_w, tile_h, gap = 200, 110, 16
    ws = [{'id': 'title', 'type': 'text', 'x': 24, 'y': 16, 'w': 900, 'h': 56, 'props': {'text': body.get('name') or _tr('设备运行大屏'), 'fontSize': 34, 'color': '#e6f1ff'}}]
    y = 90
    if True:
        for eid in eids:
            e = db.get(c, 'equipment', eid)
            if not e:
                continue
            pts_have = {r['name']: r for r in db.rows(c, 'tag_point', equipment=eid)}
            ws.append({'id': f'eq{eid}', 'type': 'equip', 'x': 24, 'y': y, 'w': 220, 'h': tile_h, 'props': {'equipment': eid, 'path': next((p for p in paths if p in pts_have), paths[0])}})
            x = 24 + 220 + gap
            for i, p in enumerate(paths):
                unit = (pts_have.get(p) or {}).get('unit') or ''
                ws.append({'id': f'v{eid}_{i}', 'type': 'value', 'x': x, 'y': y, 'w': tile_w, 'h': tile_h,
                           'props': {'equipment': eid, 'path': p, 'label': p.split('/')[-1], 'unit': unit, 'decimals': 2, 'color': '#7fdbff'}})
                x += tile_w + gap
            ws.append({'id': f'c{eid}', 'type': 'chart', 'x': x, 'y': y, 'w': max(360, W - x - 24), 'h': tile_h,
                       'props': {'equipment': eid, 'path': paths[0], 'hours': fnum(body.get('hours'), 2) or 2, 'color': '#39cccc'}})
            y += tile_h + gap
        vid = db.insert(c, 'scada_view', {'name': body.get('name') or _tr('设备运行大屏'), 'kind': 'screen', 'width': W, 'height': max(600, y + 40), 'bg': '#0b1726',
                                          'refresh_s': int(fnum(body.get('refresh_s'), 5) or 5), 'canvas': {'widgets': ws}, 'status': 'published',
                                          'description': _tr('大屏参数配置生成：{n} 台设备 × {m} 个变量', n=len(eids), m=len(paths))})
        _view_saved(c, vid, user, 'create')
        tok = None
        if body.get('share'):
            tok = secrets.token_urlsafe(18)
            db.update(c, 'scada_view', vid, {'share_token': tok}, raw=True)
    return {'ok': True, 'id': vid, 'url': f'/eam/scada/{vid}', 'share_url': f'/scada/share/{tok}' if tok else None, 'msg': _tr('已生成大屏')}
