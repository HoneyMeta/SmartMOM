"""讲解模式接口。

GET  /api/present/state     当前用户的讲解状态 {enabled, route, steps: {main: 步骤 id, full: 步骤 id}, prefs: {collapsed, scale}}
PUT  /api/present/state     改其中几项（只认上面这些键，值不对的忽略），返回改后的状态
GET  /api/present/content   讲解词 {routes: narration.json（主线章节 + 完整讲解的句式）, pages: pages.json（逐页说明）}。讲解词只有中文；界面是繁体中文时转成繁体。
                            用非 application/json 的类型返回，响应语言过滤（i18n.install）不去逐词翻译它，英文 / 越南语界面看到的也是完整的中文讲解词。
"""
import json
import os
from datetime import datetime

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends
from fastapi.responses import Response

from .. import db, i18n
from ..auth import current_user
from ..schema_present import T

router = APIRouter()
HERE = os.path.dirname(os.path.abspath(__file__))
ROUTES = ('main', 'full')
MEDIA = 'application/vnd.smartmom.present+json; charset=utf-8'


def _blank():
    return {'enabled': False, 'route': 'main', 'steps': {}, 'prefs': {}}


def _out(r):
    if not r:
        return _blank()
    return {'enabled': bool(r['enabled']), 'route': r['route'] if r['route'] in ROUTES else 'main',
            'steps': dict(r['steps'] or {}), 'prefs': dict(r['prefs'] or {})}


def _row(c, username):
    t = T['present_state']
    r = c.execute(sa.select(t).where(t.c.username == username)).mappings().first()
    return dict(r) if r else None


def get_state(c, username) -> dict:
    return _out(_row(c, username))


def clean(body: dict, cur: dict) -> dict:
    """合并一次修改：enabled 布尔；route 只能 main / full；steps 每条路线一个步骤 id（字符串，最长 300，空 = 清掉）；
    prefs.collapsed 布尔、prefs.scale 0.8–1.6。别的键、类型不对的值都忽略。"""
    out = {**cur, 'steps': dict(cur.get('steps') or {}), 'prefs': dict(cur.get('prefs') or {})}
    if isinstance(body.get('enabled'), bool):
        out['enabled'] = body['enabled']
    if body.get('route') in ROUTES:
        out['route'] = body['route']
    for k, v in (body.get('steps') or {}).items() if isinstance(body.get('steps'), dict) else ():
        if k in ROUTES and isinstance(v, str):
            if v:
                out['steps'][k] = v[:300]
            else:
                out['steps'].pop(k, None)
    p = body.get('prefs') if isinstance(body.get('prefs'), dict) else {}
    if isinstance(p.get('collapsed'), bool):
        out['prefs']['collapsed'] = p['collapsed']
    if isinstance(p.get('scale'), (int, float)) and not isinstance(p.get('scale'), bool):
        out['prefs']['scale'] = round(min(1.6, max(0.8, float(p['scale']))), 2)
    return out


def save_state(c, username, body: dict) -> dict:
    t = T['present_state']
    cur = _row(c, username)
    new = clean(body, _out(cur))
    vals = {'enabled': new['enabled'], 'route': new['route'], 'steps': new['steps'], 'prefs': new['prefs'], 'updated_at': datetime.now()}
    if cur:
        c.execute(t.update().where(t.c.id == cur['id']).values(**vals))
    else:
        c.execute(t.insert().values(username=username, **vals))
    return new


@router.get('/api/present/state')
def state(user=Depends(current_user)):
    with db.engine.connect() as c:
        return get_state(c, user['username'])


@router.put('/api/present/state')
def set_state(body: dict = Body(...), user=Depends(current_user)):
    with db.engine.begin() as c:
        return save_state(c, user['username'], body if isinstance(body, dict) else {})


def _load(name):
    with open(os.path.join(HERE, name), encoding='utf-8') as f:
        return json.load(f)


def content(language: str | None = None) -> dict:
    out = {'routes': _load('narration.json'), 'pages': _load('pages.json')}
    if (language or i18n.lang()) == 'zh-TW':
        from .. import zhtw

        def walk(x):
            if isinstance(x, str):
                return zhtw.to_tw(x)
            if isinstance(x, list):
                return [walk(v) for v in x]
            if isinstance(x, dict):
                return {k: walk(v) for k, v in x.items()}
            return x
        out = walk(out)
    return out


@router.get('/api/present/content')
def get_content(user=Depends(current_user)):
    return Response(json.dumps(content(), ensure_ascii=False, separators=(',', ':')).encode('utf-8'), media_type=MEDIA)
