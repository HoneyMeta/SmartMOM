"""主数据补充：料箱（装箱 / 清空 / 移位）、料箱类别 / 类型 / 物料分类的层级和计数、主数据中心订阅同步、工站标签打印。

主数据中心（MDM）订阅：
  POST /api/mes/mdm/sync {entity}           从系统参数 mes_mdm_url 拉取（GET <url>/<实体>，返回 [{code, name, parent, …}] 或 {items: [...]}），按编码新增 / 更新
  POST /api/mes/mdm/push/{entity} {items}   主数据中心推送（API 密钥 erp.api.write）
  可同步的实体：box_category、box_type、material_category
  GET  /api/mes/ws_label/{id}.html          工站标签（二维码 + 编码 + 名称 + 标签），浏览器打印
"""
from ..i18n import _tr
import html
import json
import urllib.error
import urllib.request

import sqlalchemy as sa

from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import HTMLResponse

from .. import db, perms
from ..crud import action
from ..schema import BY_NAME, TABLES
from .common import need, now, saved, who

router = APIRouter()
SYNC_REMARK = '主数据最近同步时间'
MDM_REMARK = '主数据中心地址（料箱类别 / 类型、物料分类订阅同步）'
SYNC = {'box_category': ('box', ('name', 'parent', 'sort', 'status', 'remark')), 'box_type': ('box', ('name', 'category', 'size', 'max_kg', 'coded', 'ledger', 'materials', 'status')),
        'material_category': ('master', ('name', 'kind', 'parent', 'sort', 'enabled', 'remark'))}


def _level(c, entity, rid, depth=0):
    r = db.get(c, entity, rid)
    if not r or not r.get('parent') or depth > 10:
        return 1
    need(r['parent'] != rid, _tr('上级不能是自己'))
    return 1 + _level(c, entity, r['parent'], depth + 1)


def _set_level(entity):
    def fn(c, rid, user, op):
        lv = _level(c, entity, rid)
        need(lv <= 10, _tr('层级太深（循环引用？）'))
        db.update(c, entity, rid, {'level': lv}, raw=True)
    return fn


for _e in ('box_category', 'material_category'):
    saved(_e)(_set_level(_e))


@saved('box_type')
def _type_saved(c, rid, user, op):
    t = db.get(c, 'box_type', rid)
    if t['category']:
        bt = TABLES['box_type']
        n = c.execute(sa.select(sa.func.count()).select_from(bt).where(bt.c.category == t['category'])).scalar()
        db.update(c, 'box_category', t['category'], {'types_n': n}, raw=True)


@saved('box')
def _box_saved(c, rid, user, op):
    b = db.get(c, 'box', rid)
    vals = {}
    if b['btype']:
        t = db.get(c, 'box_type', b['btype'])
        if t:
            if not b['category']:
                vals['category'] = t['category']
            if not b['size']:
                vals['size'] = t['size']
            if not b['max_kg']:
                vals['max_kg'] = t['max_kg']
    if vals:
        db.update(c, 'box', rid, vals, raw=True)


@action('box', 'load')
def _box_load(c, b, body, user):
    need(body.get('material'), _tr('请选择物料'))
    q = float(body.get('qty') or 0)
    need(q > 0, _tr('请填数量'))
    t = db.get(c, 'box_type', b['btype']) if b['btype'] else None
    if t and t['materials']:
        m = db.get(c, 'material', int(body['material']))
        allowed = [x.strip() for x in t['materials'].split(',') if x.strip()]
        need(m and m['code'] in allowed, _tr('这种料箱只能装 {a}', a=', '.join(allowed)))
    if b['max_kg']:
        m = db.get(c, 'material', int(body['material']))
        if m and m['weight_kg']:
            need(q * m['weight_kg'] <= b['max_kg'] + 1e-9, _tr('超过最大承重 {k} kg', k=b['max_kg']))
    db.update(c, 'box', b['id'], {'material': int(body['material']), 'load_qty': q, 'lot': body.get('lot') or None,
                                  'work_order': int(body['work_order']) if body.get('work_order') else None, 'status': 'in_use'}, raw=True)
    return {'msg': _tr('已装箱')}


@action('box', 'unload')
def _box_unload(c, b, body, user):
    db.update(c, 'box', b['id'], {'material': None, 'load_qty': None, 'lot': None, 'work_order': None, 'status': 'idle'}, raw=True)
    return {'msg': _tr('已清空')}


@action('box', 'move')
def _box_move(c, b, body, user):
    need(body.get('location'), _tr('请填新位置'))
    db.update(c, 'box', b['id'], {'location': body['location']}, raw=True)
    return {'msg': _tr('已移到 {l}', l=body['location'])}


# ───────────────────────── 主数据中心同步 ─────────────────────────
def upsert(c, entity, items) -> dict:
    fields = SYNC[entity][1]
    fdef = {f.name: f for f in BY_NAME[entity].fields}
    n_new = n_upd = 0
    pending = []
    for it in items:
        code = str(it.get('code') or '').strip()
        if not code:
            continue
        row = {}
        for k in fields:
            if k not in it:
                continue
            v = it[k]
            f = fdef.get(k)
            if f and f.t == 'ref':
                if v in (None, ''):
                    row[k] = None
                    continue
                tgt = db.get(c, f.ref, code=str(v))
                if not tgt:
                    pending.append((code, k, str(v)))
                    continue
                row[k] = tgt['id']
            else:
                row[k] = v
        row['ext_id'] = str(it.get('id') or code) if 'ext_id' in fdef else None
        if row.get('ext_id') is None:
            row.pop('ext_id', None)
        cur = db.get(c, entity, code=code)
        if cur:
            db.update(c, entity, cur['id'], row)
            n_upd += 1
        else:
            db.insert(c, entity, {'code': code, 'name': it.get('name') or code, **row})
            n_new += 1
    for code, k, v in pending:          # 上级在同一批里后出现的
        tgt = db.get(c, fdef[k].ref, code=v)
        cur = db.get(c, entity, code=code)
        if tgt and cur:
            db.update(c, entity, cur['id'], {k: tgt['id']}, raw=True)
    if 'level' in TABLES[entity].c:
        for r in db.rows(c, entity):
            db.update(c, entity, r['id'], {'level': _level(c, entity, r['id'])}, raw=True)
    return {'new': n_new, 'updated': n_upd}


@router.post('/api/mes/mdm/sync')
def mdm_sync(body: dict = Body(...), user=Depends(perms.require('box.box_category.update', 'box.box_type.update', any_of=True))):
    ent = body.get('entity')
    need(ent in SYNC, _tr('只能同步：{e}', e=', '.join(SYNC)))
    perms.check(user, f'{SYNC[ent][0]}.{ent}.update')
    with db.engine.connect() as c:
        base = (db.setting(c, 'mes_mdm_url') or '').rstrip('/')
    need(base, _tr('还没有配置主数据中心地址（系统参数 mes_mdm_url），也可以由主数据中心推送到 /api/mes/mdm/push/<实体>'))
    try:
        with urllib.request.urlopen(urllib.request.Request(f'{base}/{ent}', headers={'Accept': 'application/json', 'User-Agent': 'SmartMOM-MDM/1.0'}), timeout=15) as r:
            data = json.loads(r.read().decode('utf-8'))
    except (urllib.error.URLError, ValueError, OSError) as ex:
        raise HTTPException(502, _tr('主数据中心连不上：{e}', e=str(ex)[:200]))
    items = data.get('items') if isinstance(data, dict) else data
    need(isinstance(items, list), _tr('主数据中心返回的不是列表'))
    with db.engine.begin() as c:
        res = upsert(c, ent, items)
        db.set_setting(c, f'mes_mdm_synced_{ent}', now().strftime('%Y-%m-%d %H:%M:%S'), SYNC_REMARK)
    return {'ok': True, **res, 'msg': _tr('已同步：新增 {a}，更新 {b}', a=res['new'], b=res['updated'])}


@router.get('/api/mes/mdm/config')
def mdm_config(user=Depends(perms.require('box.box_category.read'))):
    with db.engine.connect() as c:
        return {'url': db.setting(c, 'mes_mdm_url') or '', 'synced': {e: db.setting(c, f'mes_mdm_synced_{e}') for e in SYNC}, 'entities': list(SYNC)}


@router.put('/api/mes/mdm/config')
def mdm_config_put(body: dict = Body(...), user=Depends(perms.require('system.setting.update'))):
    url = (body.get('url') or '').strip()
    need(not url or url.startswith(('http://', 'https://')), _tr('地址要以 http:// 或 https:// 开头'))
    with db.engine.begin() as c:
        db.set_setting(c, 'mes_mdm_url', url, MDM_REMARK)
    return {'ok': True}


@router.post('/api/mes/mdm/push/{entity}')
def mdm_push(entity: str, body: dict = Body(...), user=Depends(perms.require('erp.api.write'))):
    need(entity in SYNC, _tr('只能同步：{e}', e=', '.join(SYNC)))
    with db.engine.begin() as c:
        res = upsert(c, entity, body.get('items') or [])
    return {'ok': True, **res}


# ───────────────────────── 工站标签 ─────────────────────────
@action('workstation', 'print_label')
def _ws_label(c, w, body, user):
    return {'msg': _tr('标签已生成'), 'url': f"/api/mes/ws_label/{w['id']}.html"}


@router.get('/api/mes/ws_label/{wid}.html', response_class=HTMLResponse)
def ws_label(wid: int, user=Depends(perms.require('master.workstation.read'))):
    from ..barcode import qr
    with db.engine.connect() as c:
        w = db.get(c, 'workstation', wid)
        need(w, _tr('工位不存在'), 404)
        line = db.get(c, 'line', w['line']) if w['line'] else None
        cat = db.get(c, 'ws_category', w['category']) if w.get('category') else None
    m = qr(w['code'])
    n = len(m)
    rects = ''.join(f'<rect x="{x}" y="{y}" width="1" height="1"/>' for y, row in enumerate(m) for x, v in enumerate(row) if v)
    e = html.escape
    return HTMLResponse(f"""<!doctype html><html><head><meta charset="utf-8"><title>{e(w['code'])}</title>
<style>body{{font-family:sans-serif}}.l{{width:90mm;height:50mm;border:1px solid #000;display:flex;gap:4mm;padding:4mm;box-sizing:border-box}}
b{{font-size:22px}}p{{margin:2mm 0}}@media print{{button{{display:none}}}}</style></head><body><div class="l">
<svg xmlns="http://www.w3.org/2000/svg" viewBox="-2 -2 {n + 4} {n + 4}" width="150" height="150">{''.join(rects)}</svg>
<div><b>{e(w['code'])}</b><p>{e(w['name'] or '')}</p><p>{e((line or {}).get('name') or '')} {e((cat or {}).get('name') or '')}</p><p>{e(w.get('tags') or '')}</p></div></div>
<button onclick="print()">{e(_tr('打印'))}</button></body></html>""")
