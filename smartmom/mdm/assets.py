"""设备与工装：设备主档（采集点挂载数、工作中心）、模具主档（寿命剩余、寿命预警）、检具 / 刀具类型与分类（层级、关联类型数、实例数量、
类型带出默认校准周期 / 寿命）、载具（扩展料箱的类别 / 类型 / 台账：载具种类 料箱 / 托盘 / 料架 / 周转车…，实例数量）。
"同步 EAM"按钮走集成中心作业（dist.sync_from_erp，系统 = EAM）。"""
from ..i18n import _tr

import sqlalchemy as sa

from .. import db
from ..schema import TABLES
from .common import quiet, counter, fnum, need, notify, saved, tick, tool, tree_saved

# ───────────────────────── 设备 / 模具 ─────────────────────────
counter('equipment', 'points_n', 'tag_point', 'equipment')


def tool_life(r) -> tuple:
    life, used = int(r.get('life_shots') or 0), int(r.get('shots') or 0)
    left = life - used if life else None
    warn = bool(life and used >= life * fnum(r.get('warn_pct'), 90) / 100)
    return left, warn


@saved('tooling')
def _tooling_saved(c, rid, user, op):
    r = db.get(c, 'tooling', rid)
    left, warn = tool_life(r)
    quiet(c, 'tooling', rid, {'life_left': left})


@tick(900, 'mdm_tooling_life')
def _tooling_tick():
    """模次由采集 / 报工更新（不走通用接口）：定时刷新寿命剩余，到预警阈值的提醒设备员（每套每天一次）。"""
    with db.engine.begin() as c:
        key = 'mdm_tooling_warned'
        done = set((db.setting(c, key) or '').split(','))
        day = db.clock.now().date().isoformat()
        if not (db.setting(c, key + '_day') == day):
            done = set()
        for r in db.rows(c, 'tooling'):
            left, warn = tool_life(r)
            if (r.get('life_left') or None) != left:
                db.update(c, 'tooling', r['id'], {'life_left': left}, raw=True)
            if warn and r['code'] not in done and r.get('status') != 'scrapped':
                notify(c, _tr('模具 {v} 寿命到预警线：已用 {u} / 上限 {l}', v=r['code'], u=r.get('shots') or 0, l=r.get('life_shots')), role='maint', level='warn',
                       link=f"/e/tooling?id={r['id']}")
                done.add(r['code'])
        db.set_setting(c, key, ','.join(sorted(x for x in done if x)))
        db.set_setting(c, key + '_day', day)


for _e, _sys in (('equipment', 'EAM'), ('tooling', 'EAM'), ('box', 'EAM'), ('gauge_type', 'EAM'), ('tool_type', 'EAM')):
    def _mk(e, s):
        def fn(body, user):
            from . import dist
            return dist.sync_from_erp(e, user, system=s)
        return fn
    tool(_e, 'sync_eam', '同步 EAM')(_mk(_e, _sys))

# ───────────────────────── 检具 / 刀具 ─────────────────────────
for _cat, _typ, _inst, _fk in (('gauge_category', 'gauge_type', 'gauge', 'gauge_type'), ('tool_category', 'tool_type', 'tool', 'tool_type')):
    tree_saved(_cat)
    counter(_cat, 'types_n', _typ, 'category')
    counter(_typ, 'items_n', _inst, _fk)


def _cat_items(cat, typ, inst, fk):
    def fn(c, rid, user, op):
        r = db.get(c, typ, rid)
        if r and r.get('category'):
            tt, it = TABLES[typ], TABLES[inst]
            ids = [x.id for x in c.execute(sa.select(tt.c.id).where(tt.c.category == r['category'])).all()]
            from .common import count
            quiet(c, cat, r['category'], {'items_n': count(c, inst, it.c[fk].in_(ids)) if ids else 0})
    return fn


saved('gauge_type')(_cat_items('gauge_category', 'gauge_type', 'gauge', 'gauge_type'))
saved('tool_type')(_cat_items('tool_category', 'tool_type', 'tool', 'tool_type'))


@saved('gauge')
def _gauge_saved(c, rid, user, op):
    """量检具选了检具类型：没填校准周期时带出类型的默认校准周期。"""
    g = db.get(c, 'gauge', rid)
    if g.get('gauge_type'):
        t = db.get(c, 'gauge_type', g['gauge_type'])
        if t and op == 'create' and t.get('cal_days') and (not g.get('cal_interval_days') or g['cal_interval_days'] == 365):
            quiet(c, 'gauge', rid, {'cal_interval_days': t['cal_days']})
        _cat_items('gauge_category', 'gauge_type', 'gauge', 'gauge_type')(c, g['gauge_type'], user, op)


@saved('tool')
def _tool_saved(c, rid, user, op):
    """刀具选了刀具类型：没填寿命时带出类型的默认寿命。"""
    r = db.get(c, 'tool', rid)
    if r.get('tool_type'):
        t = db.get(c, 'tool_type', r['tool_type'])
        if t and not r.get('life_limit') and t.get('default_life'):
            quiet(c, 'tool', rid, {'life_limit': t['default_life'], 'ttype': r.get('ttype') or t['name']})
        _cat_items('tool_category', 'tool_type', 'tool', 'tool_type')(c, r['tool_type'], user, op)


# ───────────────────────── 载具（扩展料箱） ─────────────────────────
counter('box_type', 'items_n', 'box', 'btype')
counter('box_category', 'items_n', 'box', 'category')


@saved('box')
def _carrier_saved(c, rid, user, op):
    b = db.get(c, 'box', rid)
    vals = {}
    if b.get('btype'):
        t = db.get(c, 'box_type', b['btype'])
        if t and t.get('carrier') and (b.get('carrier') or 'box') == 'box' and t['carrier'] != 'box':
            vals['carrier'] = t['carrier']
        if t and not b.get('capacity') and t.get('capacity'):
            vals['capacity'] = t['capacity']
    if b.get('ledger') == 'scrapped' and b.get('status') != 'scrapped':
        vals['status'] = 'scrapped'
    if vals:
        quiet(c, 'box', rid, vals)


@saved('box_type')
def _carrier_type_saved(c, rid, user, op):
    t = db.get(c, 'box_type', rid)
    if t.get('category'):
        cat = db.get(c, 'box_category', t['category'])
        need(cat, _tr('所属类别不存在'))
        if cat.get('carrier') and (t.get('carrier') or 'box') == 'box' and cat['carrier'] != 'box':
            quiet(c, 'box_type', rid, {'carrier': cat['carrier']})
