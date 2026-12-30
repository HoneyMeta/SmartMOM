"""报工规则（生产 › 报工设置）：派了工的任务是不是只由本人接收、开工、报工；报工前要不要先开工；报工人要不要先上工；合格数最多可以比计划多做百分之几。

存在 setting 表：report_require_owner（默认 1）、report_require_start（默认 1）、report_require_clock（默认 0）、report_over_pct（默认 0）；物料上填了“允许超产 %”的
按物料的来。从旧版本升级来的库，迁移 v5002 把前两项写成 0：升级以后怎么报工和以前一样，要用再到页面上打开。
报工和更正（gates.py）、接收和开工（op_rules.py）、工位终端（shopfloor.py）都从这里取，界面显示的“最多还能报几件”和服务端拦的是同一个数。
设备自动报工不经过这些规则。
"""
from ..i18n import _tr
import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException

from .. import audit, db, perms
from ..auth import current_user
from ..schema import TABLES

router = APIRouter()
P_MANAGE = perms.declare('config.report_rule.manage', '报工设置（本人报工、先开工、先上工、允许超产）', '生产执行')
P_CORRECT = perms.declare('execution.report.correct', '报工更正、补报（替别人报工）', '生产执行')
P_BEHALF = perms.declare('execution.op.on_behalf', '代操作工接收、拒收、开工', '生产执行')
SWITCHES = ('require_owner', 'require_start', 'require_clock')
DEFAULTS = {'require_owner': True, 'require_start': True, 'require_clock': False, 'over_pct': 0.0}
KEYS = {k: 'report_' + k for k in DEFAULTS}
REMARK = {'require_owner': '报工设置：派了工的任务只由本人接收、开工、报工（1 是，0 否）', 'require_start': '报工设置：先开工才能报工（1 是，0 否）',
          'require_clock': '报工设置：报工人要先上工（1 是，0 否）', 'over_pct': '报工设置：合格数允许超过计划的百分比'}
MAX_PCT = 100.0


def _pct(v):
    try:
        return max(0.0, float(v))
    except (TypeError, ValueError):
        return None


def rules(c) -> dict:
    r = {}
    for k, d in DEFAULTS.items():
        v = db.setting(c, KEYS[k])
        if k == 'over_pct':
            r[k] = _pct(v) or 0.0
        else:
            r[k] = d if v in (None, '') else str(v).strip().lower() in ('1', 'true', 'yes', 'on')
    return r


def limit_of(plan, pct) -> int:
    """合格数上限：计划 + 计划 × 比例，零头舍掉。先算多出来的件数再加，100 × 1.15 这类小数误差不会少一件。"""
    plan = int(plan or 0)
    return plan + int(plan * (pct or 0) / 100 + 1e-9)


def pct_of(c, product, default=None) -> float:
    """这个产品允许超产的百分比：物料上填了的按物料，没填的按全厂。"""
    if product:
        mt = TABLES['material']
        own = c.execute(sa.select(mt.c.over_report_pct).where(mt.c.id == product)).scalar()
        if own is not None:
            return _pct(own) or 0.0
    return rules(c)['over_pct'] if default is None else default


def op_limit(c, op, wo, default=None) -> int:
    return limit_of(op.get('qty_plan'), pct_of(c, (wo or {}).get('product'), default))


def clocked_in(c, employee) -> bool:
    at = TABLES['attendance']
    return bool(employee) and c.execute(sa.select(at.c.id).where((at.c.employee == int(employee)) & at.c.clock_off.is_(None)).limit(1)).first() is not None


@router.get('/api/production/report_rules')
def rules_get(user=Depends(current_user)):
    mt = TABLES['material']
    with db.engine.connect() as c:
        r = rules(c)
        own = [{'id': m.id, 'code': m.code, 'name': m.name, 'pct': m.over_report_pct}
               for m in c.execute(sa.select(mt.c.id, mt.c.code, mt.c.name, mt.c.over_report_pct).where(mt.c.over_report_pct.isnot(None)).order_by(mt.c.code).limit(200))]
    return {'rules': r, 'defaults': DEFAULTS, 'materials': own if perms.can(user, perms.entity_perm('material', 'read')) else [], 'can_edit': perms.can(user, P_MANAGE)}


@router.put('/api/production/report_rules')
def rules_put(body: dict = Body(...), user=Depends(perms.require(P_MANAGE))):
    with db.engine.begin() as c:
        cur = rules(c)
        new = {k: bool(body.get(k, cur[k])) for k in SWITCHES}
        try:
            new['over_pct'] = float(body.get('over_pct', cur['over_pct']) or 0)
        except (TypeError, ValueError):
            raise HTTPException(400, _tr('允许超产的百分比要填数字'))
        if not 0 <= new['over_pct'] <= MAX_PCT:
            raise HTTPException(400, _tr('允许超产的百分比要在 0–{n} 之间', n=int(MAX_PCT)))
        diff = {k: [cur[k], v] for k, v in new.items() if v != cur[k]}
        for k in diff:
            db.set_setting(c, KEYS[k], f"{new[k]:g}" if k == 'over_pct' else int(new[k]), REMARK[k])
        if diff:
            audit.audit(c, 'report_rules', 'setting', None, diff=diff, detail={'action': _tr('报工设置')}, user=user)
    return {'ok': True, 'rules': new, 'msg': _tr('已保存')}
