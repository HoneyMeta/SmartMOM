"""组织架构：组织树（全路径、业务职能、结构版本）、岗位（所属企业、汇报关系）、人员（关联登录用户、开通账号）、班组人数；
用户 ↔ 人员 ↔ 组织的每日对账（同步日志 mdm_recon）、组织结构按版本下发与对照（结构同步 mdm_struct_sync）。

  POST /api/mdm/tool/mdm_recon/run           立即对账
  POST /api/mdm/tool/mdm_struct_sync/push {target}   成批下发组织结构（快照 → 和上次下发给这个目标的版本比较 → 按订阅分发）
  POST /api/e/mdm_struct_sync/{id}/do/replay  重放
"""
from ..i18n import _tr
from datetime import timedelta

import sqlalchemy as sa

from .. import db
from ..crud import action, label_of
from ..schema import TABLES
from .common import (quiet, count, counter, need, notify, now, saved, deleted, tick, today, tool, who)

router = None
FUNC = [('f_purchase', '采购'), ('f_sales', '销售'), ('f_prod', '生产'), ('f_stock', '库存'), ('f_qc', '质检'), ('f_outsource', '委外'), ('f_plan', '计划'),
        ('f_rd', '研发'), ('f_equip', '设备')]


# ───────────────────────── 组织 ─────────────────────────
def _path(c, rid, seen=None):
    seen = seen or set()
    r = db.get(c, 'org_unit', rid)
    if not r:
        return ''
    need(rid not in seen, _tr('上级组织不能形成循环'))
    seen.add(rid)
    up = _path(c, r['parent'], seen) if r.get('parent') else ''
    return f"{up} / {r['name']}" if up else r['name']


def _refresh_org(c, rid, depth_=0):
    r = db.get(c, 'org_unit', rid)
    funcs = _tr('、').join(_tr(lab) for k, lab in FUNC if r.get(k))
    quiet(c, 'org_unit', rid, {'path': _path(c, rid), 'functions': funcs})
    if depth_ < 12:
        for ch in db.rows(c, 'org_unit', parent=rid):
            _refresh_org(c, ch['id'], depth_ + 1)


def org_version(c) -> int:
    return int(db.setting(c, 'mdm_org_version') or 0)


def _bump(c):
    v = org_version(c) + 1
    db.set_setting(c, 'mdm_org_version', v, _tr('组织结构版本（组织新增 / 修改 / 删除时 +1）'))
    return v


@saved('org_unit')
def _org_saved(c, rid, user, op):
    _refresh_org(c, rid)
    v = _bump(c)
    quiet(c, 'org_unit', rid, {'version': v})


@deleted('org_unit')
def _org_deleted(c, row):
    _bump(c)


counter('cost_center', 'orgs_n', 'org_unit', 'cost_center')


@action('org_unit', 'push_all')
def _org_push(c, r, body, user):
    from . import dist
    ids = [x['id'] for x in db.rows(c, 'org_unit')]
    n = dist.enqueue(c, 'org_unit', ids, 'manual', user, force=True)
    return {'msg': _tr('已排入 {n} 个订阅的分发（{k} 个组织）', n=n, k=len(ids)) if n else _tr('还没有订阅组织的下游系统：请先在"分发订阅"里配置')}


def company_of(c, org_id):
    seen = set()
    cur = db.get(c, 'org_unit', org_id) if org_id else None
    while cur and cur['id'] not in seen:
        seen.add(cur['id'])
        if cur.get('otype') in ('legal', 'group', 'branch'):
            return cur
        cur = db.get(c, 'org_unit', cur['parent']) if cur.get('parent') else None
    return None


# ───────────────────────── 岗位 / 人员 / 班组 ─────────────────────────
@saved('job_post')
def _post_saved(c, rid, user, op):
    p = db.get(c, 'job_post', rid)
    seen, cur = {rid}, p
    while cur and cur.get('reports_to'):
        need(cur['reports_to'] not in seen, _tr('汇报关系不能形成循环'))
        seen.add(cur['reports_to'])
        cur = db.get(c, 'job_post', cur['reports_to'])
    if p.get('role'):
        from .. import perms
        need(p['role'] in perms.roles(), _tr('没有这个角色：{v}', v=p['role']))
    co = company_of(c, p.get('dept'))
    quiet(c, 'job_post', rid, {'company': label_of(co) if co else ''})


@saved('employee')
def _emp_saved(c, rid, user, op):
    e = db.get(c, 'employee', rid)
    u = db.get(c, 'sys_user', employee=rid)
    vals = {'login_user': u['username'] if u else ''}
    if e.get('job_post') and not e.get('post'):
        vals['post'] = db.get(c, 'job_post', e['job_post'])['name']
    if not e.get('org') and e.get('team'):
        t = db.get(c, 'team', e['team'])
        if t and t.get('dept'):
            vals['org'] = t['dept']
    quiet(c, 'employee', rid, vals)


@saved('sys_user')
def _user_saved(c, rid, user, op):
    """账号改名或换了人员：人员档案上的"关联登录用户"跟着改。"""
    u = db.get(c, 'sys_user', rid)
    e = db.get(c, 'employee', u['employee']) if u and u.get('employee') else None
    if e and e.get('login_user') != u['username']:
        quiet(c, 'employee', e['id'], {'login_user': u['username']})


counter('team', 'members_n', 'employee', 'team')


@saved('team')
def _team_saved(c, rid, user, op):
    t = db.get(c, 'team', rid)
    vals = {'members_n': count(c, 'employee', TABLES['employee'].c.team == rid)}
    if t.get('workshop') and not t.get('plant'):
        ws = db.get(c, 'workshop', t['workshop'])
        vals['plant'] = ws.get('plant') if ws else None
    if t.get('leader_emp') and not t.get('leader'):
        vals['leader'] = db.get(c, 'employee', t['leader_emp'])['name']
    quiet(c, 'team', rid, vals)


@action('employee', 'open_user')
def _open_user(c, e, body, user):
    """开通登录账号：账号 = 工号（大小写照工号），角色 = 岗位的默认应用角色（没有就是操作工），演示环境初始密码 honey123；
    正式安装没有传密码时随机生成一个，只在返回里显示这一次。"""
    import secrets
    from .. import auth, i18n
    need(not db.get(c, 'sys_user', employee=e['id']), _tr('这个人员已经有登录账号了'))
    uname = (body.get('username') or e['code'] or '').strip()
    need(uname and not count(c, 'sys_user', sa.func.lower(TABLES['sys_user'].c.username) == uname.lower()), _tr('账号 {u} 已被占用', u=uname))
    role = (db.get(c, 'job_post', e['job_post']) or {}).get('role') if e.get('job_post') else None
    given = body.get('password') or ('honey123' if i18n.demo_mode() else '')
    need(not given or i18n.demo_mode() or len(given) >= 8, _tr('新密码至少 8 位'))
    pw = given or secrets.token_urlsafe(9)
    db.insert(c, 'sys_user', {'username': uname, 'name': e['name'], 'roles': role or 'operator', 'employee': e['id'], 'active': True,
                              'password_hash': auth.hash_pw(pw)}, raw=True)
    db.update(c, 'employee', e['id'], {'login_user': uname, 'sync_status': 'ok'}, raw=True)
    if not given:
        return {'msg': _tr('已开通账号 {u}（角色 {r}），初始密码 {p}（只显示这一次，请转告本人尽快修改）', u=uname, r=role or 'operator', p=pw), 'secret': pw}
    return {'msg': _tr('已开通账号 {u}（角色 {r}）', u=uname, r=role or 'operator')}


# ───────────────────────── 对账（同步日志） ─────────────────────────
def run_recon(c, user=None) -> list[int]:
    """用户 ↔ 人员 ↔ 组织对账：每类对象一条同步日志；人员的"同步状态"按结果刷新；有差异按设置通知。"""
    from . import settings
    et, ut = TABLES['employee'], TABLES['sys_user']
    emps = {e['id']: e for e in db.rows(c, 'employee')}
    users = db.rows(c, 'sys_user')
    t0 = today()
    diff_ue, diff_eo, diff_op = [], [], []
    linked = {}
    for u in users:
        if u.get('employee'):
            linked.setdefault(u['employee'], []).append(u)
            e = emps.get(u['employee'])
            if not e:
                diff_ue.append({'user': u['username'], 'issue': _tr('账号关联的人员不存在')})
            elif e.get('leave_date') and e['leave_date'] <= t0 and u.get('active') is not False:
                if settings.flag(c, 'sync.disable_left'):
                    db.update(c, 'sys_user', u['id'], {'active': False}, raw=True)
                    diff_ue.append({'user': u['username'], 'employee': e['code'], 'issue': _tr('人员已离职，账号已自动停用'), 'fixed': True})
                else:
                    diff_ue.append({'user': u['username'], 'employee': e['code'], 'issue': _tr('人员已离职，账号仍启用')})
            elif e.get('login_user') and e['login_user'] != u['username']:
                diff_ue.append({'user': u['username'], 'employee': e['code'], 'issue': _tr('人员档案上的关联用户和账号不一致')})
    for eid, us in linked.items():
        if len(us) > 1:
            diff_ue.append({'employee': (emps.get(eid) or {}).get('code'), 'issue': _tr('一个人员关联了 {n} 个账号', n=len(us))})
    orgs = {o['id']: o for o in db.rows(c, 'org_unit')}
    for e in emps.values():
        if orgs and not e.get('org'):
            diff_eo.append({'employee': e['code'], 'issue': _tr('没有所属组织')})
        elif e.get('org') and e['org'] in orgs and orgs[e['org']].get('md_status') in ('frozen', 'archived'):
            diff_eo.append({'employee': e['code'], 'issue': _tr('所属组织已冻结')})
    for o in orgs.values():
        if o.get('otype') == 'plant' and not o.get('plant'):
            diff_op.append({'org': o['code'], 'issue': _tr('工厂类组织没有对应工厂')})
    bad_emp = {d['employee'] for d in diff_ue + diff_eo if d.get('employee')}
    for e in emps.values():
        st = 'diff' if e['code'] in bad_emp else ('ok' if e['id'] in linked or not users else 'none')
        if e.get('sync_status') != st:
            db.update(c, 'employee', e['id'], {'sync_status': st}, raw=True)
    ids = []
    for obj, diffs, n in (('user_emp', diff_ue, len(users)), ('emp_org', diff_eo, len(emps)), ('org_plant', diff_op, len(orgs))):
        ids.append(db.insert(c, 'mdm_recon', {'time': now(), 'obj': obj, 'direction': 'both', 'result': 'diff' if diffs else 'ok', 'n_checked': n, 'n_diff': len(diffs),
                                              'detail': diffs[:200], 'by': who(user)}, raw=True))
    tot = len(diff_ue) + len(diff_eo) + len(diff_op)
    if tot:
        notify(c, _tr('主数据对账发现 {n} 处差异', n=tot), _tr('用户 ↔ 人员 {a}，人员 ↔ 组织 {b}，组织 ↔ 工厂 {d}', a=len(diff_ue), b=len(diff_eo), d=len(diff_op)),
               role=settings.get(c, 'sync.alert_role') or 'admin', level='warn', link='/e/mdm_recon?f_result=diff')
    return ids


@tool('mdm_recon', 'run', '立即对账')
def _recon_tool(body, user):
    with db.engine.begin() as c:
        ids = run_recon(c, user)
        rows = [db.get(c, 'mdm_recon', i) for i in ids]
    n = sum(r['n_diff'] for r in rows)
    return {'msg': _tr('对账完成：{n} 处差异', n=n) if n else _tr('对账完成：全部一致'), 'ids': ids}


@tick(3600, 'mdm_recon_daily')
def _recon_daily():
    from . import settings
    with db.engine.begin() as c:
        if not settings.flag(c, 'sync.daily'):
            return
        rt = TABLES['mdm_recon']
        last = c.execute(sa.select(sa.func.max(rt.c.time))).scalar()
        if last and now() - last < timedelta(hours=23):
            return
        run_recon(c)


# ───────────────────────── 结构同步 ─────────────────────────
def snapshot(c) -> list[dict]:
    return [{'code': o['code'], 'name': o['name'], 'otype': o['otype'], 'parent': (db.get(c, 'org_unit', o['parent']) or {}).get('code') if o.get('parent') else None,
             'erp_code': o.get('erp_code'), 'cost_center': (db.get(c, 'cost_center', o['cost_center']) or {}).get('code') if o.get('cost_center') else None}
            for o in db.rows(c, 'org_unit', order=TABLES['org_unit'].c.code) if o.get('md_status') not in ('frozen', 'archived')]


def diff(old: list, new: list) -> dict:
    a, b = {x['code']: x for x in old or []}, {x['code']: x for x in new or []}
    return {'added': sorted(set(b) - set(a)), 'removed': sorted(set(a) - set(b)), 'changed': sorted(k for k in set(a) & set(b) if a[k] != b[k])}


def push_structure(c, target, user=None, snap=None, replay_of=None) -> int:
    """组织结构按版本下发：比较上次成功下发给这个目标的快照；按"组织"的分发订阅推送；没有订阅 = 未下发。另和 ERP 编码对照：没有 ERP 组织编码的记差异。"""
    from . import dist
    st = TABLES['mdm_struct_sync']
    snap = snap if snap is not None else snapshot(c)
    last = c.execute(sa.select(st).where((st.c.target == target) & (st.c.result.in_(('ok', 'diff')))).order_by(st.c.id.desc()).limit(1)).mappings().first()
    d = diff(last['snapshot'] if last else [], snap)
    no_erp = [x['code'] for x in snap if not x.get('erp_code') and x['otype'] in ('legal', 'plant', 'dept', 'branch')]
    subs = [s for s in dist.subscriptions(c, 'org_unit') if not target or s['subscriber'] == target]
    if subs:
        codes = set(d['added']) | set(d['changed']) if last and not replay_of else {x['code'] for x in snap}
        ids = [o['id'] for o in db.rows(c, 'org_unit') if o['code'] in codes]
        dist.enqueue(c, 'org_unit', ids, 'struct', user, force=True, only=[s['id'] for s in subs])
        result = 'diff' if no_erp else 'ok'
    else:
        result = 'pending'
    v = org_version(c)
    content = _tr('组织 {n} 个（新增 {a} / 删除 {r} / 变更 {ch}）', n=len(snap), a=len(d['added']), r=len(d['removed']), ch=len(d['changed']))
    return db.insert(c, 'mdm_struct_sync', {'time': now(), 'target': target or _tr('全部订阅方'), 'direction': 'out', 'content': content, 'version': v, 'result': result,
                                            'detail': {**d, 'no_erp_code': no_erp, 'subscribers': [s['subscriber'] for s in subs], 'replay_of': replay_of},
                                            'snapshot': snap, 'by': who(user)}, raw=True)


@tool('mdm_struct_sync', 'push', '成批下发', form=[{'name': 'target', 'label': '下发目标（订阅方，空 = 全部）'}])
def _struct_tool(body, user):
    with db.engine.begin() as c:
        rid = push_structure(c, (body.get('target') or '').strip(), user)
        r = db.get(c, 'mdm_struct_sync', rid)
    return {'msg': r['content'] + ' · ' + {'ok': _tr('已下发'), 'diff': _tr('已下发，有 ERP 对照差异'), 'pending': _tr('没有订阅方，未下发')}.get(r['result'], ''), 'id': rid}


@action('mdm_struct_sync', 'replay')
def _replay(c, r, body, user):
    rid = push_structure(c, r['target'] if r['target'] != _tr('全部订阅方') else '', user, snap=r['snapshot'], replay_of=r['code'])
    return {'msg': _tr('已重放批次 {v}', v=r['code']), 'id': rid}
