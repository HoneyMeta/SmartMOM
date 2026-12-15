"""制造运营基础平台补齐（bp）的公共部分：时间、操作人、保存 / 动作钩子登记、小工具。"""
from datetime import date, datetime

from fastapi import HTTPException

from .. import db
from ..db import clock
from ..i18n import _tr

ON_SAVE: dict = {}          # 实体 -> [fn(c, id, user, 'create'|'update')]
ON_ACTION: dict = {}        # (实体, 动作) -> [fn(c, 行, 请求体, 用户, 结果)]：已有实体的动作之后（同一事务）
U = {'username': 'admin', 'name': '系统管理员', 'role': 'admin', 'role_list': ['admin']}


def on_save(*ents):
    def deco(fn):
        for e in ents:
            ON_SAVE.setdefault(e, []).append(fn)
        return fn
    return deco


def after(entity, *acts):
    def deco(fn):
        for a in acts:
            ON_ACTION.setdefault((entity, a), []).append(fn)
        return fn
    return deco


def now() -> datetime:
    return clock.now().replace(microsecond=0)


def today() -> date:
    return clock.now().date()


def who(user) -> str:
    return (user or {}).get('name') or (user or {}).get('username') or _tr('系统')


def num(v, d=0.0) -> float:
    try:
        return float(v) if v not in (None, '') else d
    except (TypeError, ValueError):
        return d


def need(row, msg):
    if not row:
        raise HTTPException(400, msg)
    return row


def label(c, ent, rid) -> str:
    if not rid:
        return ''
    r = db.get(c, ent, rid)
    if not r:
        return f'#{rid}'
    return ' '.join(str(x) for x in (r.get('code') or r.get('sn') or r.get('lpn') or r.get('imei'), r.get('name')) if x) or f'#{rid}'
