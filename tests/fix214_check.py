"""2.0.14: vouchers always balance (a cent lost to rounding goes to the last credit line; unbalanced ones cannot be exported)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from assistant_testlib import db, finish, ok, section  # noqa: E402

from fastapi import HTTPException  # noqa: E402

from smartmom.erp import core, voucher  # noqa: E402


def err(f, *a):
    try:
        f(*a)
    except HTTPException as ex:
        return str(ex.detail)
    return ''


section('voucher rounding')
ls = [{'debit': 33.33, 'credit': 0}, {'debit': 33.33, 'credit': 0}, {'debit': 33.33, 'credit': 0}, {'debit': 0, 'credit': 100.0}]
ok('a rounding difference goes to the last credit line', voucher._settle_tail(ls) == (99.99, 99.99) and ls[-1]['credit'] == 99.99, ls)
ls = [{'debit': 100.0, 'credit': 0}, {'debit': 0, 'credit': 90.0}]
ok('a real difference is not hidden', voucher._settle_tail(ls) == (100.0, 90.0), ls)
with db.engine.begin() as c:
    day = core.today()
    per = core.period_of(day)
    vid = voucher._save(c, 'T-1', day, 'adjust', 'T-1', 'x', [{'account_code': '1', 'account_name': 'a', 'debit': 10.0, 'credit': 0}, {'account_code': '2', 'account_name': 'b', 'debit': 0, 'credit': 10.0}])
    db.update(c, 'voucher', vid, {'credit': 9.99}, raw=True)
    vl = db.rows(c, 'voucher_line', voucher=vid)[-1]
    db.update(c, 'voucher_line', vl['id'], {'credit': 9.99}, raw=True)
    e = err(voucher.export, c, 'excel', None, [vid], False)
    ok('an unbalanced voucher cannot be exported', '不平' in e, e)
    voucher._fix_tails(c, per)
    v = db.get(c, 'voucher', vid)
    ok('a one-cent difference from an earlier version is repaired when the period is generated again', v['debit'] == v['credit'] == 10.0, v)
finish()
