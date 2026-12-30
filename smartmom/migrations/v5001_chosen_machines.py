"""wo_op.machines_fixed: the planner chose the machines of an operation, scheduling keeps them. Machine names the scheduler made up for operations
without a workstation ("P" + operation id, or the name of a station group nobody belongs to) are cleared; the next scheduling run fills in real ones.
Running it again changes nothing."""
import sqlalchemy as sa

TITLE = 'Planned machines: remember the ones chosen by hand, clear made-up names'


def up(op):
    if not op.has_column('wo_op', 'machines_fixed'):
        op.add_column('wo_op', 'machines_fixed')
    op.run(_machines, 'wo_op.machines: clear names that are not machines')


def _machines(conn):
    from ..schema import TABLES
    o, w, e = (TABLES[k] for k in ('wo_op', 'workstation', 'equipment'))
    known = {x for (x,) in conn.execute(sa.select(w.c.code).union(sa.select(w.c.group), sa.select(e.c.code))) if x}
    bad = [r.id for r in conn.execute(sa.select(o.c.id, o.c.machines, o.c.process, o.c.station_group).where(o.c.machines.isnot(None), o.c.machines != ''))
           if r.machines not in known and r.machines in (f'P{r.process}', r.station_group)]
    for i in range(0, len(bad), 500):
        conn.execute(o.update().where(o.c.id.in_(bad[i:i + 500])).values(machines=None))
