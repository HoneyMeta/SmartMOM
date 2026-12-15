"""基础设置：设备分类 / 故障代码 / 备件类型 / 模具分类（树：防环）、维护团队人数、模具类型“设置计数器”、寿命策略摘要、
设备 BOM（结构模板：发布校验、修订新版本、实例化）、设备结构实例（同步差异、运行小时累计）、AI 生成部件（规则版 + 大模型版）。"""
from ..i18n import _tr
from datetime import timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..schema import TABLES
from .common import deleted, fnum, llm_json, need, now, saved, split_list, state, tick, who

TREES = ('equip_category', 'fault_code', 'spare_type', 'tooling_category')


# ───────────────────────── 树形档案：上级不能是自己或自己的下级 ─────────────────────────
def check_tree(c, entity, rid):
    seen = {rid}
    r = db.get(c, entity, rid)
    p = r.get('parent') if r else None
    while p:
        if p in seen:
            raise HTTPException(400, _tr('上级不能是自己或自己的下级'))
        seen.add(p)
        x = db.get(c, entity, p)
        p = x.get('parent') if x else None


def _tree_hook(entity):
    def fn(c, rid, user, op):
        check_tree(c, entity, rid)
    return fn


for _e in TREES:
    saved(_e)(_tree_hook(_e))


@action('fault_code', 'enable')
def _fc_enable(c, r, body, user):
    db.update(c, 'fault_code', r['id'], {'status': 'active'}, raw=True)


@action('fault_code', 'disable')
def _fc_disable(c, r, body, user):
    db.update(c, 'fault_code', r['id'], {'status': 'disabled'}, raw=True)


# ───────────────────────── 维护团队：人数 = 该班组的员工数 ─────────────────────────
def count_members(c, team_id=None):
    et = TABLES['employee']
    q = sa.select(et.c.team, sa.func.count()).where(et.c.team.isnot(None)).group_by(et.c.team)
    cnt = dict(c.execute(q).all())
    teams = [db.get(c, 'team', team_id)] if team_id else db.rows(c, 'team')
    for t in teams:
        if t and (t.get('members') or 0) != cnt.get(t['id'], 0):
            db.update(c, 'team', t['id'], {'members': cnt.get(t['id'], 0)}, raw=True)


@saved('employee')
def _emp_saved(c, rid, user, op):
    count_members(c)


@deleted('employee')
def _emp_deleted(c, row):
    count_members(c)


@saved('team')
def _team_saved(c, rid, user, op):
    if op == 'create':
        db.update(c, 'team', rid, {'created_by': who(user)}, raw=True)
    count_members(c, rid)


# ───────────────────────── 模具分类 / 类型 / 寿命策略 ─────────────────────────
def count_types(c):
    tt = TABLES['tooling_type']
    cnt = dict(c.execute(sa.select(tt.c.category, sa.func.count()).where(tt.c.category.isnot(None)).group_by(tt.c.category)).all())
    for r in db.rows(c, 'tooling_category'):
        if (r.get('types') or 0) != cnt.get(r['id'], 0):
            db.update(c, 'tooling_category', r['id'], {'types': cnt.get(r['id'], 0)}, raw=True)


@saved('tooling_type')
def _tt_saved(c, rid, user, op):
    count_types(c)


@deleted('tooling_type')
def _tt_deleted(c, row):
    count_types(c)


@action('tooling_type', 'set_counter')
def _tt_counter(c, r, body, user):
    """把类型的保养计数器（和默认设计寿命）套到该类型的全部模具 / 工装：保养周期为空的才填，已手工设的不动（body.force=true 全部覆盖）。"""
    v = body.get('value')
    every = int(fnum(v, 0)) if v not in (None, '') else (r.get('maint_cycle') if r.get('maint_kind') in (None, 'shots') else None)
    need(every and every > 0, _tr('请填保养计数器（模次 / 件），或在类型上设“按模次”的保养周期'))
    force = bool(body.get('force'))
    n = 0
    for t in db.rows(c, 'tooling', tooling_type=r['id']):
        vals = {}
        if force or not t.get('maint_every'):
            vals['maint_every'] = every
        if r.get('default_life') and (force or not t.get('life_shots')):
            vals['life_shots'] = r['default_life']
        if r.get('life_unit') and not t.get('life_unit'):
            vals['life_unit'] = r['life_unit']
        if vals:
            db.update(c, 'tooling', t['id'], vals, raw=True)
            n += 1
    if v not in (None, '') and r.get('maint_kind') in (None, 'shots'):
        db.update(c, 'tooling_type', r['id'], {'maint_cycle': every, 'maint_kind': 'shots'}, raw=True)
    return {'msg': _tr('已把保养计数器 {v} 套到 {n} 套模具 / 工装', v=every, n=n)}


@saved('tooling_policy')
def _pol_saved(c, rid, user, op):
    r = db.get(c, 'tooling_policy', rid)
    parts = []
    if r.get('cond_category'):
        x = db.get(c, 'tooling_category', r['cond_category'])
        parts.append(_tr('分类 = {v}', v=x['name'] if x else r['cond_category']))
    if r.get('cond_type'):
        x = db.get(c, 'tooling_type', r['cond_type'])
        parts.append(_tr('类型 = {v}', v=x['name'] if x else r['cond_type']))
    if r.get('cond_owner') and r['cond_owner'] != 'any':
        parts.append(_tr('权属 = 客户') if r['cond_owner'] == 'customer' else _tr('权属 = 本方'))
    w, y, red = fnum(r.get('watch_pct'), 70), fnum(r.get('yellow_pct'), 85), fnum(r.get('red_pct'), 95)
    if not (0 < w <= y <= red <= 200):
        raise HTTPException(400, _tr('阈值要满足 0 < 关注 ≤ 黄警 ≤ 红警'))
    db.update(c, 'tooling_policy', rid, {'cond_text': _tr('；').join(parts) or _tr('全部')}, raw=True)


# ───────────────────────── 设备 BOM（结构模板） ─────────────────────────
def bom_counts(c, bom_id):
    lines = db.rows(c, 'equip_bom_line', bom=bom_id)
    inst = c.execute(sa.select(sa.func.count()).select_from(TABLES['equip_struct']).where(TABLES['equip_struct'].c.bom == bom_id)).scalar() or 0
    db.update(c, 'equip_bom', bom_id, {'parts': len(lines), 'key_parts': sum(1 for x in lines if x.get('key')), 'instances': inst}, raw=True)


@saved('equip_bom_line')
def _bl_saved(c, rid, user, op):
    ln = db.get(c, 'equip_bom_line', rid)
    b = db.get(c, 'equip_bom', ln['bom'])
    if b and b['status'] != 'draft':
        raise HTTPException(400, _tr('已发布 / 作废的 BOM 不能改部件：先“修订为新版本”'))
    if not ln.get('seq'):
        mx = max([x.get('seq') or 0 for x in db.rows(c, 'equip_bom_line', bom=ln['bom'])] or [0])
        db.update(c, 'equip_bom_line', rid, {'seq': mx + 10}, raw=True)
    bom_counts(c, ln['bom'])


@deleted('equip_bom_line')
def _bl_deleted(c, row):
    bom_counts(c, row['bom'])


def validate_tree(lines) -> list[str]:
    errs = []
    codes = {}
    for ln in lines:
        k = (ln.get('part_code') or '').strip()
        if not k:
            errs.append(_tr('第 {n} 行没有部件编码', n=ln.get('seq') or ln['id']))
        elif k in codes:
            errs.append(_tr('部件编码重复：{k}', k=k))
        codes[k] = ln
    for k, ln in codes.items():
        p = (ln.get('parent_code') or '').strip()
        if p and p not in codes:
            errs.append(_tr('部件 {k} 的上级 {p} 不在清单里', k=k, p=p))
        seen, cur = {k}, p
        while cur:
            if cur in seen:
                errs.append(_tr('部件 {k} 的上级关系成环', k=k))
                break
            seen.add(cur)
            cur = (codes.get(cur) or {}).get('parent_code') or ''
    return errs


@action('equip_bom', 'publish')
def _bom_publish(c, r, body, user):
    state(r, 'draft')
    lines = db.rows(c, 'equip_bom_line', bom=r['id'])
    need(lines, _tr('BOM 还没有部件'))
    errs = validate_tree(lines)
    if errs:
        raise HTTPException(400, _tr('不能发布：') + _tr('；').join(errs[:5]))
    db.update(c, 'equip_bom', r['id'], {'status': 'published', 'effective': r.get('effective') or now().date()}, raw=True)
    # 同一设备模型的旧版本：作废；用旧版本实例化的设备标“模板有新版本”
    bt = TABLES['equip_bom']
    if r.get('template'):
        for o in db.rows(c, 'equip_bom', bt.c.template == r['template'], bt.c.id != r['id'], bt.c.status == 'published'):
            db.update(c, 'equip_bom', o['id'], {'status': 'obsolete'}, raw=True)
            for s in db.rows(c, 'equip_struct', bom=o['id']):
                db.update(c, 'equip_struct', s['id'], {'status': 'outdated'}, raw=True)
    bom_counts(c, r['id'])
    return {'msg': _tr('已发布 {code} {v}（{n} 个部件）', code=r['code'], v=r['version'], n=len(lines))}


@action('equip_bom', 'revise')
def _bom_revise(c, r, body, user):
    base = r['code'].split('-V')[0]
    ver = int(fnum((r.get('version') or 'V1').lstrip('Vv'), 1)) + 1
    while db.get(c, 'equip_bom', code=f'{base}-V{ver}'):
        ver += 1
    nid = db.insert(c, 'equip_bom', {'code': f'{base}-V{ver}', 'name': r['name'], 'template': r['template'], 'category': r['category'], 'version': f'V{ver}',
                                     'status': 'draft', 'remark': r.get('remark')}, raw=True)
    for ln in db.rows(c, 'equip_bom_line', bom=r['id'], order=TABLES['equip_bom_line'].c.seq):
        db.insert(c, 'equip_bom_line', {**{k: ln[k] for k in ('seq', 'part_code', 'part_name', 'parent_code', 'part_type', 'qty', 'unit', 'spare', 'key', 'life_hours', 'remark')},
                                        'bom': nid}, raw=True)
    bom_counts(c, nid)
    return {'msg': _tr('已建新版本 V{v}（草稿）', v=ver), 'id': nid}


@action('equip_bom', 'obsolete')
def _bom_obsolete(c, r, body, user):
    state(r, 'published')
    db.update(c, 'equip_bom', r['id'], {'status': 'obsolete'}, raw=True)


def equipment_of_template(c, tpl_id):
    t = db.get(c, 'device_template', tpl_id) if tpl_id else None
    if not t:
        return []
    et = TABLES['equipment']
    return db.rows(c, 'equipment', sa.or_(et.c.template == t['code'], sa.and_(et.c.template.is_(None), et.c.etype == t['code'])), order=et.c.code)


def instantiate(c, bom, eq, user=None) -> int:
    """按 BOM 给一台设备建 / 刷新结构实例，返回实例 id。"""
    st = db.get(c, 'equip_struct', equipment=eq['id'])
    if st:
        sync(c, st, bom)
        return st['id']
    sid = db.insert(c, 'equip_struct', {'equipment': eq['id'], 'template': bom.get('template'), 'bom': bom['id'], 'bom_version': bom.get('version'),
                                        'status': 'active', 'instantiated_at': now()}, raw=True)
    for ln in db.rows(c, 'equip_bom_line', bom=bom['id'], order=TABLES['equip_bom_line'].c.seq):
        db.insert(c, 'equip_struct_line', {'struct': sid, **{k: ln[k] for k in ('seq', 'part_code', 'part_name', 'parent_code', 'part_type', 'qty', 'spare', 'key', 'life_hours')},
                                           'run_hours': 0, 'installed_on': eq.get('install_date') or now().date(), 'status': 'ok'}, raw=True)
    struct_counts(c, sid)
    return sid


def struct_counts(c, sid):
    lines = [x for x in db.rows(c, 'equip_struct_line', struct=sid) if x.get('status') != 'removed']
    db.update(c, 'equip_struct', sid, {'parts': len(lines), 'key_parts': sum(1 for x in lines if x.get('key'))}, raw=True)


@action('equip_bom', 'instantiate')
def _bom_inst(c, r, body, user):
    state(r, 'published')
    if body.get('equipment'):
        eqs = [db.get(c, 'equipment', int(body['equipment']))]
    else:
        eqs = equipment_of_template(c, r.get('template'))
    eqs = [e for e in eqs if e]
    need(eqs, _tr('没有可实例化的设备：选一台设备，或给设备台账填上这个设备模型'))
    for e in eqs:
        instantiate(c, r, e, user)
    bom_counts(c, r['id'])
    return {'msg': _tr('已实例化到 {n} 台设备', n=len(eqs))}


def latest_bom(c, template_id):
    bt = TABLES['equip_bom']
    return c.execute(sa.select(bt).where((bt.c.template == template_id) & (bt.c.status == 'published')).order_by(bt.c.id.desc()).limit(1)).mappings().first()


def sync(c, st, bom=None) -> dict:
    """结构实例对齐到 BOM（默认该设备模型最新发布版）：补缺的部件、更新名称 / 数量 / 备件 / 关键 / 寿命，模板里删掉的标“模板已删除”；
    已运行小时、安装日期、序列号保留。返回差异 {added, changed, removed}。"""
    bom = dict(bom) if bom else (dict(latest_bom(c, st['template'])) if st.get('template') and latest_bom(c, st['template']) else
                                 db.get(c, 'equip_bom', st['bom']) if st.get('bom') else None)
    need(bom, _tr('找不到可同步的 BOM 模板'))
    have = {x['part_code']: x for x in db.rows(c, 'equip_struct_line', struct=st['id'])}
    tpl = db.rows(c, 'equip_bom_line', bom=bom['id'], order=TABLES['equip_bom_line'].c.seq)
    added, changed, removed = [], [], []
    keys = ('part_name', 'parent_code', 'part_type', 'qty', 'spare', 'key', 'life_hours', 'seq')
    for ln in tpl:
        cur = have.get(ln['part_code'])
        if cur is None:
            db.insert(c, 'equip_struct_line', {'struct': st['id'], **{k: ln[k] for k in keys}, 'part_code': ln['part_code'], 'run_hours': 0,
                                               'installed_on': now().date(), 'status': 'ok'}, raw=True)
            added.append(ln['part_code'])
        else:
            diff = {k: ln[k] for k in keys if (cur.get(k) or None) != (ln[k] or None)}
            if cur.get('status') == 'removed':
                diff['status'] = 'ok'
            if diff:
                db.update(c, 'equip_struct_line', cur['id'], diff, raw=True)
                changed.append(ln['part_code'])
    codes = {x['part_code'] for x in tpl}
    for k, cur in have.items():
        if k not in codes and cur.get('status') != 'removed':
            db.update(c, 'equip_struct_line', cur['id'], {'status': 'removed'}, raw=True)
            removed.append(k)
    txt = _tr('同步到 {code} {v}：新增 {a}，变更 {b}，模板已删除 {r}', code=bom['code'], v=bom.get('version') or '', a=len(added), b=len(changed), r=len(removed))
    if added or changed or removed:
        txt += '\n' + '\n'.join(([_tr('新增：') + _tr('、').join(added[:20])] if added else []) + ([_tr('变更：') + _tr('、').join(changed[:20])] if changed else [])
                                + ([_tr('模板已删除：') + _tr('、').join(removed[:20])] if removed else []))
    db.update(c, 'equip_struct', st['id'], {'bom': bom['id'], 'bom_version': bom.get('version'), 'status': 'active', 'diff': txt}, raw=True)
    struct_counts(c, st['id'])
    bom_counts(c, bom['id'])
    return {'added': added, 'changed': changed, 'removed': removed, 'text': txt}


@action('equip_struct', 'sync')
def _st_sync(c, r, body, user):
    d = sync(c, r)
    return {'msg': d['text'].split('\n')[0], **d}


@saved('equip_struct')
def _st_saved(c, rid, user, op):
    st = db.get(c, 'equip_struct', rid)
    if op == 'create' and not db.rows(c, 'equip_struct_line', struct=rid):
        eq = db.get(c, 'equipment', st['equipment'])
        bom = db.get(c, 'equip_bom', st['bom']) if st.get('bom') else None
        if not bom and eq and eq.get('template'):
            t = db.get(c, 'device_template', code=eq['template'])
            bom = latest_bom(c, t['id']) if t else None
        if bom:
            db.update(c, 'equip_struct', rid, {'template': bom['template'], 'instantiated_at': now()}, raw=True)
            sync(c, db.get(c, 'equip_struct', rid), bom)
    struct_counts(c, rid)


@saved('equip_struct_line')
def _stl_saved(c, rid, user, op):
    ln = db.get(c, 'equip_struct_line', rid)
    life = fnum(ln.get('life_hours'), 0)
    if life > 0 and ln.get('status') in (None, 'ok', 'warn', 'replace'):
        r = fnum(ln.get('run_hours'), 0) / life
        stt = 'replace' if r >= 1 else 'warn' if r >= 0.9 else 'ok'
        if stt != ln.get('status'):
            db.update(c, 'equip_struct_line', rid, {'status': stt}, raw=True)
    struct_counts(c, ln['struct'])


@tick(3600, 'eam_run_hours')
def accumulate_run_hours():
    """按设备状态记录累计运行小时（Executing），加到设备台账和结构实例的部件上；部件到 90% / 100% 设计寿命改状态并提醒。"""
    st = TABLES['equip_state']
    with db.engine.begin() as c:
        last = db.setting(c, 'eam_run_hours_at')
        end = now().replace(minute=0, second=0, microsecond=0)
        start = db.parse_dt(last) if last else end - timedelta(hours=1)
        if not start or start >= end:
            return
        start = max(start, end - timedelta(days=7))
        add = {}
        for r in c.execute(sa.select(st.c.equipment, st.c.start, st.c.end).where((st.c.state == 'Executing') & (st.c.start < end)
                                                                                   & sa.or_(st.c.end.is_(None), st.c.end > start))).all():
            a, b = max(r[1], start), min(r[2] or end, end)
            if b > a:
                add[r[0]] = add.get(r[0], 0) + (b - a).total_seconds() / 3600
        for eid, h in add.items():
            eq = db.get(c, 'equipment', eid)
            if not eq:
                continue
            db.update(c, 'equipment', eid, {'run_hours': round(fnum(eq.get('run_hours'), 0) + h, 2)}, raw=True)
            s = db.get(c, 'equip_struct', equipment=eid)
            if s:
                for ln in db.rows(c, 'equip_struct_line', struct=s['id']):
                    if ln.get('status') == 'removed':
                        continue
                    rh = round(fnum(ln.get('run_hours'), 0) + h, 2)
                    life = fnum(ln.get('life_hours'), 0)
                    stt = ('replace' if rh >= life else 'warn' if rh >= life * 0.9 else 'ok') if life else ln.get('status')
                    db.update(c, 'equip_struct_line', ln['id'], {'run_hours': rh, 'status': stt}, raw=True)
                    if stt != ln.get('status') and stt in ('warn', 'replace'):
                        from .common import notify
                        notify(c, _tr('{eq} 的部件 {p} 运行 {h:.0f} h，已到设计寿命的 {pct:.0f}%', eq=eq['code'], p=ln['part_name'] or ln['part_code'], h=rh,
                                      pct=rh / life * 100), role='maint', level='warn', link=f'/e/equip_struct?id={s["id"]}')
        db.set_setting(c, 'eam_run_hours_at', db.jsonable(end), _tr('设备运行小时累计到的时间'))


# ───────────────────────── AI 生成设备结构（部件清单） ─────────────────────────
# 规则版：按设备类别 / 类型关键字的常见部件库（部件编码、名称、上级、类别、关键、设计寿命 h）
PART_LIB = {
    'cnc': [('SPD', '主轴单元', '', '主轴', True, 20000), ('SPD-BRG', '主轴轴承', 'SPD', '主轴', True, 15000), ('SPD-MTR', '主轴电机', 'SPD', '电气', True, 30000),
            ('AX-X', 'X 轴进给', '', '传动', True, 25000), ('AX-X-BS', 'X 轴滚珠丝杠', 'AX-X', '传动', False, 20000), ('AX-Y', 'Y 轴进给', '', '传动', True, 25000),
            ('AX-Z', 'Z 轴进给', '', '传动', True, 25000), ('ATC', '刀库 / 换刀机构', '', '机械', True, 18000), ('HYD', '液压站', '', '液压', False, 12000),
            ('LUB', '润滑系统', '', '润滑', False, 8000), ('COOL', '冷却系统', '', '冷却', False, 8000), ('ELEC', '电气柜', '', '电气', True, 40000)],
    'die_casting': [('INJ', '压射系统', '', '液压', True, 15000), ('INJ-ACC', '蓄能器', 'INJ', '液压', True, 10000), ('CLP', '合模机构', '', '机械', True, 30000),
                    ('HYD', '液压站', '', '液压', True, 12000), ('HYD-PMP', '液压泵', 'HYD', '液压', True, 10000), ('LUB', '润滑系统', '', '润滑', False, 6000),
                    ('MTC', '模温机', '', '热工', False, 15000), ('ELEC', '电气柜', '', '电气', True, 40000)],
    'furnace': [('COIL', '感应线圈', '', '电气', True, 8000), ('LIN', '炉衬', '', '耐材', True, 2000), ('PWR', '中频电源', '', '电气', True, 30000),
                ('CW', '冷却水系统', '', '冷却', True, 10000), ('TILT', '倾炉机构', '', '液压', False, 15000)],
    'compressor': [('AIR-END', '主机（机头）', '', '机械', True, 40000), ('MTR', '电机', '', '电气', True, 50000), ('OIL-SEP', '油气分离器', '', '过滤', False, 4000),
                   ('AIR-FLT', '空气滤清器', '', '过滤', False, 2000), ('OIL-FLT', '油滤', '', '过滤', False, 2000), ('COOL', '冷却器', '', '冷却', False, 20000)],
    'robot_cell': [('J1', '一轴减速机', '', '传动', True, 30000), ('J2', '二轴减速机', '', '传动', True, 30000), ('J3', '三轴减速机', '', '传动', True, 30000),
                   ('CABLE', '本体线缆', '', '电气', False, 15000), ('CTRL', '控制柜', '', '电气', True, 50000), ('GRIP', '末端夹爪', '', '机械', False, 8000)],
    'injection': [('INJ', '射出单元', '', '液压', True, 20000), ('SCR', '螺杆料筒', 'INJ', '机械', True, 15000), ('HEAT', '加热圈', 'INJ', '电气', False, 6000),
                  ('CLP', '合模单元', '', '机械', True, 30000), ('HYD', '液压站', '', '液压', True, 12000), ('ELEC', '电气柜', '', '电气', True, 40000)],
    'conveyor': [('BELT', '输送带', '', '机械', True, 10000), ('DRV', '驱动电机减速机', '', '传动', True, 25000), ('ROLL', '托辊', '', '机械', False, 15000),
                 ('SNS', '光电传感器', '', '电气', False, 20000)],
}
GENERIC_PARTS = [('MAIN', '主体结构', '', '机械', False, 50000), ('DRV', '驱动单元', '', '传动', True, 25000), ('ELEC', '电气控制', '', '电气', True, 40000),
                 ('LUB', '润滑系统', '', '润滑', False, 8000)]
KEYWORDS = {'cnc': ('cnc', '加工中心', '数控', '机床', 'machining'), 'die_casting': ('压铸', 'die'), 'furnace': ('炉', 'furnace'), 'compressor': ('空压', 'compressor'),
            'robot_cell': ('机器人', 'robot'), 'injection': ('注塑', 'injection'), 'conveyor': ('输送', 'conveyor')}


def rule_parts(c, bom, text=''):
    t = db.get(c, 'device_template', bom['template']) if bom.get('template') else None
    cat = db.get(c, 'equip_category', bom['category']) if bom.get('category') else None
    hay = ' '.join(str(x or '') for x in ((t or {}).get('code'), (t or {}).get('name'), (t or {}).get('category'), (cat or {}).get('name'), bom.get('name'))).lower()
    lib = next((PART_LIB[k] for k, kws in KEYWORDS.items() if any(w.lower() in hay for w in kws)), GENERIC_PARTS)
    parts = [{'part_code': a, 'part_name': _tr(b), 'parent_code': p, 'part_type': _tr(ty), 'key': k, 'life_hours': h} for a, b, p, ty, k, h in lib]
    # 用户贴的部件清单：每行一个部件（“编码 名称”或只有名称）
    for i, line in enumerate(split_list(text)):
        bits = line.split(None, 1)
        code, name = (bits[0], bits[1]) if len(bits) == 2 and len(bits[0]) <= 20 and bits[0].isascii() else (f'P{i + 1:02d}', line)
        if not any(p['part_name'] == name for p in parts):
            parts.append({'part_code': code, 'part_name': name, 'parent_code': '', 'part_type': '', 'key': False, 'life_hours': None})
    return parts


@action('equip_bom', 'ai_parts')
def _bom_ai(c, r, body, user):
    state(r, 'draft')
    text = body.get('text') or ''
    parts = None
    t = db.get(c, 'device_template', r['template']) if r.get('template') else None
    js = llm_json(_tr('给设备“{n}”（设备类型：{t}）生成标准部件结构（BOM 模板）。资料：{x}\n输出 JSON：{{"parts":[{{"part_code":"英文短码","part_name":"部件名","parent_code":"上级编码或空",'
                      '"part_type":"类别","key":true/false,"life_hours":数字}}]}}，10～20 个部件。', n=r['name'], t=(t or {}).get('name') or '', x=text[:3000]))
    if isinstance(js, dict) and isinstance(js.get('parts'), list) and js['parts']:
        parts = [p for p in js['parts'] if isinstance(p, dict) and p.get('part_code') and p.get('part_name')]
        if validate_tree([{'id': i, **p} for i, p in enumerate(parts)]):
            parts = None
    by = 'llm' if parts else 'rule'
    parts = parts or rule_parts(c, r, text)
    have = {x['part_code'] for x in db.rows(c, 'equip_bom_line', bom=r['id'])}
    seq = max([x.get('seq') or 0 for x in db.rows(c, 'equip_bom_line', bom=r['id'])] or [0])
    n = 0
    for p in parts:
        if p['part_code'] in have:
            continue
        seq += 10
        db.insert(c, 'equip_bom_line', {'bom': r['id'], 'seq': seq, 'part_code': str(p['part_code'])[:60], 'part_name': str(p['part_name'])[:120],
                                        'parent_code': p.get('parent_code') or None, 'part_type': p.get('part_type') or None, 'qty': 1, 'unit': _tr('件'),
                                        'key': bool(p.get('key')), 'life_hours': fnum(p.get('life_hours'), 0) or None}, raw=True)
        n += 1
    bom_counts(c, r['id'])
    return {'msg': (_tr('大模型') if by == 'llm' else _tr('规则')) + _tr('：已加入 {n} 个部件，请核对后发布', n=n), 'by': by}
