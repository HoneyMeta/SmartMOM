"""NCR quantities written back on close: ncr.report - the production report that registered the defect; ncr.post_good / post_scrap - how many
pieces were written back to that operation (good) / work order (scrap) when the NCR was closed, so a second close only posts the difference.
Old rows stay empty: NCRs closed before this version were never written back and are left as they are."""
TITLE = 'NCR: link to production report, quantities written back on close'


def up(op):
    for col in ('report', 'post_good', 'post_scrap'):
        op.add_column('ncr', col, backfill=None)
