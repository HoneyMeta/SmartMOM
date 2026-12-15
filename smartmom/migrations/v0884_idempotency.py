"""Idempotency keys (smartmom/idem.py): idem_request keeps key + user + request digest + first result for warehouse writes with quantities,
so a retried or repeated request with the same Idempotency-Key header is booked once."""
TITLE = 'Idempotency keys for warehouse writes'


def up(op):
    op.create_table('idem_request')
