"""Every business table gets who created a record and who changed it last (created_by / updated_by, the account name; background jobs
write "system"). From now on db.insert / db.update fill them in. db.ensure_stamps checks the columns at every start (tables made by
later migrations get them too) and only then adds them to the schema tables: older migrations read whole rows of those tables.

Existing rows are filled from the audit log, which has recorded the account of every create and update made by a person (screen,
API key, agent, import) since the audit log exists: created_by = the account of the first "create" entry of that record, updated_by =
the account of the latest create / update / entity action (release, close ...). Rows the audit log knows nothing about (demo data,
collector writes, records made at start-up) stay empty. Only empty values are filled; tables whose created_by is a business field of
their own (e.g. the registrant of a downtime plan) are left alone. Running it again changes nothing.
"""
import sqlalchemy as sa

TITLE = 'Creator and last editor on every business table (existing rows filled from the audit log)'


def up(op):
    from .. import schema
    tables = {}
    for e in schema.ENTITIES:
        t = schema.metadata.tables.get(e.name)       # runtime (studio) documents are not here: impl/runtime.create_tables adds the columns at start-up
        if t is None or not op.has_table(e.name) or e.name in op._views:
            continue
        own = {f.name for f in e.fields}
        cols = [k for k in schema.STAMP_BY if k not in own]
        for k in cols:                               # not in the schema tables yet (db.ensure_stamps attaches them after all migrations)
            op.add_column(e.name, sa.Column(k, sa.String(80)))
        if cols:
            tables[e.name] = (cols, set(e.actions or {}))
    if tables and op.has_table('audit_log') and op.has_column('audit_log', 'entity_id'):
        op.run(lambda c: _backfill(c, tables), f'fill created_by / updated_by of {len(tables)} tables from the audit log')


def _backfill(c, tables):
    au = sa.table('audit_log', sa.column('id'), sa.column('user'), sa.column('entity'), sa.column('entity_id'), sa.column('action'))
    first, last = {}, {}
    q = sa.select(au.c.entity, au.c.entity_id, au.c.action, au.c.user).where(au.c.entity.isnot(None) & au.c.entity_id.isnot(None)).order_by(au.c.id)
    for ent, eid, act, user in c.execute(q):
        if ent not in tables or not user:
            continue
        key = (ent, int(eid))
        if act == 'delete':              # SQLite can give a deleted id to a new row: start over for that id
            first.pop(key, None)
            last.pop(key, None)
        elif act == 'create':
            first.setdefault(key, user)
            last[key] = user
        elif act == 'update' or act in tables[ent][1]:
            last[key] = user
    for name, (cols, _) in tables.items():
        for col, src in (('created_by', first), ('updated_by', last)):
            if col not in cols:
                continue
            rows = [{'i': k[1], 'v': str(v)[:80]} for k, v in src.items() if k[0] == name]
            stmt = sa.text(f'UPDATE "{name}" SET "{col}" = :v WHERE id = :i AND "{col}" IS NULL')
            for i in range(0, len(rows), 1000):
                c.execute(stmt, rows[i:i + 1000])
