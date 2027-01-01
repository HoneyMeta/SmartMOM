"""Lots received on purchase receipts before this update get their lot record (mat_lot): material, supplier and received quantity. Production date
and expiry stay empty, so no stock turns into expired stock by this migration. Lots that already have a record are left alone.
Running it again changes nothing."""
from collections import defaultdict
from datetime import datetime

import sqlalchemy as sa

TITLE = 'Lot records for lots received on purchase receipts'


def up(op):
    if all(op.has_table(t) for t in ('mat_lot', 'receipt_line', 'purchase_receipt', 'supplier')):
        op.run(_lots, 'mat_lot: records for received lots that have none')


def _lots(conn):
    from ..schema import TABLES
    ln, pr, su, ml = (TABLES[k] for k in ('receipt_line', 'purchase_receipt', 'supplier', 'mat_lot'))
    have = {(r.lot, r.material) for r in conn.execute(sa.select(ml.c.lot, ml.c.material))}
    qty, sup = defaultdict(float), {}
    q = sa.select(ln.c.lot, ln.c.material, ln.c.qty_accepted, su.c.name).select_from(
        ln.join(pr, pr.c.id == ln.c.purchase_receipt).outerjoin(su, su.c.id == pr.c.supplier))
    q = q.where(ln.c.lot.isnot(None), ln.c.lot != '', ln.c.material.isnot(None), ln.c.qty_accepted > 0).order_by(ln.c.id)
    for r in conn.execute(q):
        k = (r.lot, r.material)
        if k not in have:
            qty[k] += float(r.qty_accepted)
            sup.setdefault(k, r.name)
    now = datetime.now().replace(microsecond=0)
    stamp = {k: now for k in ('created_at', 'updated_at') if k in ml.c}
    new = [{'lot': lot, 'material': mat, 'supplier': sup[lot, mat], 'qty': round(v, 4), 'status': 'ok', **stamp} for (lot, mat), v in qty.items()]
    for i in range(0, len(new), 500):
        conn.execute(ml.insert(), new[i:i + 500])
