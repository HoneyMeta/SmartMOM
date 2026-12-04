"""Report exports: report_export.audience - who may download the file. Scheduled reports are generated per recipient group
(same roles and data scope) instead of once with the owner's rights; old rows keep audience empty."""
TITLE = 'Report exports: who may download'


def up(op):
    op.add_column('report_export', 'audience', backfill=False)
