"""Manufacturing BOM lines get their own base quantity (mbom_line.per_qty, existing lines = 1: same usage as before), and the copy of
active BOMs that MRP and picking read (table bom) loses the rows whose detail line was already deleted: deleting a line did not update
that copy, so demand was still calculated from it and the BOM could not be deleted.
A row whose line number still exists is kept (somebody may have edited that row). Running it again changes nothing."""
TITLE = 'BOM lines: base quantity per line; remove leftovers of deleted lines from the synced BOM'


def up(op):
    if op.has_table('mbom_line') and not op.has_column('mbom_line', 'per_qty'):
        op.add_column('mbom_line', 'per_qty')
    if op.has_column('mbom_line', 'per_qty'):
        op.execute('UPDATE mbom_line SET per_qty = 1 WHERE per_qty IS NULL', desc='mbom_line.per_qty = 1')
    if op.has_table('bom') and op.has_column('bom', 'mbom') and op.has_table('mbom_line'):
        op.execute('DELETE FROM bom WHERE mbom IS NOT NULL AND NOT EXISTS'
                   ' (SELECT 1 FROM mbom_line WHERE mbom_line.mbom = bom.mbom'
                   ' AND (mbom_line.component = bom.component OR bom.remark LIKE \'%#\' || mbom_line.seq))',
                   desc='bom: rows of deleted detail lines')
