"""Reporting rules: material.over_report_pct (allowed over-production per material, empty = factory setting). Correcting a production report now needs its own
permission: the built-in planner and team leader roles get it, and so does every role made here that could change reports before. A database that already has production
reports keeps reporting as before: "assigned tasks belong to the assignee" and "start before reporting" are written as off, unless they were set already.
Running it again changes nothing."""
from datetime import datetime

import sqlalchemy as sa

TITLE = 'Reporting rules: over-production per material, permission to correct reports, existing databases report as before'
PERM = 'execution.report.correct'


def up(op):
    if not op.has_column('material', 'over_report_pct'):
        op.add_column('material', 'over_report_pct')
    op.run(_grant, 'roles: correct and back-fill reports')
    op.run(_keep, 'report settings: as before for a database in use')


def _grant(conn):
    from .. import perms
    from ..schema import role_t
    now = datetime.now().replace(microsecond=0)
    need = [perms.entity_perm('report', 'update'), perms.entity_perm('report', 'delete')]
    for r in conn.execute(sa.select(role_t.c.id, role_t.c.code, role_t.c.perms, role_t.c.builtin)).all():
        have = list(r.perms or [])
        gets = r.code in ('planner', 'leader') if r.builtin else any(perms.grants(have, p) for p in need)
        if not gets or perms.grants(have, PERM):
            continue
        conn.execute(role_t.update().where(role_t.c.id == r.id).values(perms=have + [PERM], updated_at=now))


def _keep(conn):
    from .. import db
    from ..schema import TABLES
    if conn.execute(sa.select(TABLES['report'].c.id).limit(1)).first() is None:
        return
    for k, note in (('report_require_owner', '报工设置：派了工的任务只由本人接收、开工、报工（1 是，0 否）'), ('report_require_start', '报工设置：先开工才能报工（1 是，0 否）')):
        if db.setting(conn, k) is None:
            db.set_setting(conn, k, 0, note)
