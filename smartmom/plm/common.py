"""研发与工艺覆盖的公共部分：参数（物料 / BOM / 变更 / 文档控制策略）、取数小工具、通知、保存钩子登记。"""
from datetime import date, datetime, timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..db import clock
from ..i18n import _tr
from ..schema import TABLES

PARAMS = {
    'plm_mat_need_category': ('1', 'material', '物料控制：发布物料版本前物料必须有分类：1 = 是'),
    'plm_mat_need_drawing': ('0', 'material', '物料控制：发布物料版本必须关联图纸：1 = 是'),
    'plm_mat_block_grade': ('X', 'material', '物料控制：设计 BOM 里不允许用的优选等级（物料“优选等级”，逗号分隔；空 = 不检查）'),
    'plm_bom_need_released': ('1', 'bom', 'BOM 控制：发布设计 BOM 时子件必须有已发布的物料版本（没有版本记录的物料不查）：1 = 是'),
    'plm_bom_compliance': ('warn', 'bom', 'BOM 控制：发布前做物质合规校验：block = 不符合不能发布；warn = 只提示；off = 不做'),
    'plm_bom_max_level': ('8', 'bom', 'BOM 控制：最大展开层数（防循环引用）'),
    'plm_chg_need_ecn': ('1', 'change', '变更控制：已有发布版本时，新版本发布必须关联 ECN：1 = 是'),
    'plm_chg_ecn_effective': ('0', 'change', '变更控制：关联的 ECN 必须已生效才能发布：1 = 是'),
    'plm_doc_need_effective': ('1', 'doc', '文档控制：设计 BOM / 物料版本引用的图纸必须是生效的受控文件：1 = 是'),
    'plm_cert_warn_days': ('60', 'doc', '认证资料到期前这些天提醒'),
    'plm_decl_valid_days': ('730', 'doc', '材料成分申报默认有效天数'),
    'plm_jobs': ('1', 'doc', '后台作业（认证到期、申报过期、项目任务逾期与进度）：0 = 关闭'),
}
GROUPS = {'material': '物料控制策略', 'bom': 'BOM 控制策略', 'change': '变更控制策略', 'doc': '文档控制策略'}
ON_SAVE: dict = {}


def on_save(*ents):
    def deco(fn):
        for e in ents:
            ON_SAVE.setdefault(e, []).append(fn)
        return fn
    return deco


def p(c, key):
    v = db.setting(c, key)
    return PARAMS[key][0] if v in (None, '') else str(v)


def pf(c, key) -> float:
    try:
        return float(p(c, key))
    except ValueError:
        return float(PARAMS[key][0])


def who(user):
    return (user or {}).get('name') or (user or {}).get('username') or _tr('系统')


def num(v, d=0.0):
    try:
        return float(v) if v not in (None, '') else d
    except (TypeError, ValueError):
        return d


def r2(v):
    return round(float(v or 0) + 0.0, 2)


def r4(v):
    return round(float(v or 0) + 0.0, 4)


def today() -> date:
    return clock.now().date()


def as_date(v):
    if v in (None, ''):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise HTTPException(400, _tr('日期格式不对：{v}（应为 YYYY-MM-DD）', v=v))


def add_days(d, n):
    return (as_date(d) or today()) + timedelta(days=n)


def need(cond, msg, code=400):
    if not cond:
        raise HTTPException(code, msg)


def lines(c, entity, fk, pid):
    t = TABLES[entity]
    q = sa.select(t).where(t.c[fk] == pid)
    if 'seq' in t.c:
        q = q.order_by(t.c.seq, t.c.id)
    return [dict(r) for r in c.execute(q).mappings()]


def mat_label(c, mid):
    m = db.get(c, 'material', mid) if mid else None
    return f"{(m or {}).get('code') or ''} {(m or {}).get('name') or ''}".strip()


def code_of(c, ent, rid):
    r = db.get(c, ent, rid) if rid else None
    return (r or {}).get('code') or ''


def notify(c, title, content='', role='engineer', link=None, level='info'):
    try:
        from ..sysadmin import channels
        channels.send(c, 'inbox', title, content, role=role, link=link, level=level)
    except Exception:   # noqa: BLE001
        db.insert(c, 'notice', {'title': title[:190], 'content': content, 'to_role': role, 'channel': 'inbox', 'level': level, 'link': link,
                                'source': _tr('研发'), 'read': False, 'time': clock.now()}, raw=True)


def bom_children(c, mid):
    """一层子件：有生效制造 BOM 同步来的 bom 行就用它（[(子件, 单件用量)]）。"""
    bt = TABLES['bom']
    return [(r['component'], float(r['qty'] or 0)) for r in db.rows(c, 'bom', bt.c.product == mid)]


def explode(c, mid, max_level=8):
    """多层展开：{物料: 单件累计用量}（不含产品自己），遇到循环或超层数抛 409。"""
    out = {}

    def walk(m, q, path, lvl):
        if lvl > max_level:
            raise HTTPException(409, _tr('BOM 超过 {n} 层（或有循环引用）：{p}', n=max_level, p=' → '.join(code_of(c, 'material', x) for x in path)))
        for comp, qq in bom_children(c, m):
            if comp in path:
                raise HTTPException(409, _tr('BOM 有循环引用：{p}', p=' → '.join(code_of(c, 'material', x) for x in path + [comp])))
            out[comp] = out.get(comp, 0.0) + q * qq
            walk(comp, q * qq, path + [comp], lvl + 1)
    walk(mid, 1.0, [mid], 1)
    return out
