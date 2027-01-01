"""Units of measure: the everyday counting units spare parts and packaging are kept in were missing, so a new spare part could not be entered in 条 or 支."""
TITLE = 'Units of measure: more counting units'

UNITS = ('只', '条', '支', '根', '块', '片', '张', '把', '卷', '桶', '袋', '盒', '瓶', '对', '双')


def up(op):
    if op.has_table('uom'):
        op.run(_units, 'uom: counting units')


def _units(conn):
    from datetime import datetime

    import sqlalchemy as sa

    from ..schema import TABLES
    t = TABLES['uom']
    have = {str(x).strip() for r in conn.execute(sa.select(t.c.code, t.c.name)).all() for x in r if x}
    now = datetime.now().replace(microsecond=0)
    for u in UNITS:
        if u not in have:
            conn.execute(t.insert().values(code=u, name=u, category='count', ratio=1, precision=0, active=True, created_at=now, updated_at=now))
