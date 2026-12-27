"""Rough-cut capacity and the planning calendar count the hours of one machine: shifts of different teams that overlap do not add hours.

    python tests/shift_capacity_check.py
"""
import math
import os
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from smartmom.erp import mrp  # noqa: E402
from smartmom.mdm.calendar import shift_capacity_hours  # noqa: E402
from smartmom.plan import common  # noqa: E402


def shift(start, end, rest=0, breaks='', active=True):
    return dict(start=start, end=end, break_min=rest, breaks=breaks, active=active)


def check(hours, *shifts):
    for order in (shifts, shifts[::-1]):
        actual = shift_capacity_hours(order)
        assert math.isclose(actual, hours) and 0 <= actual <= 24, (hours, actual, order)


day, evening, night = shift('07:00', '15:00'), shift('15:00', '23:00'), shift('23:00', '07:00')
split = [shift('08:00', '20:00', 60), shift('20:00', '08:00', 60)]
mixed = [day, evening, night, *split, *split, shift('08:00', '20:00'), shift('20:00', '08:00')]
check(8)
check(8, shift(None, None), shift('09:00', '21:00', active=False))
check(6.5, shift('07:00', '14:30', 60))
check(24, day, evening, night)
check(24, *mixed)
check(22, *split, *split)
check(8, night, shift('01:00', '04:00'))
check(11, night, shift('04:00', '10:00'))
check(23, shift('00:00', '00:00', 60))
check(7, shift('22:00', '06:00', 30, '23:30-00:15,02:00-02:15'))
check(7, shift('22:00', '06:00', 60, '01:00-01:30'))
check(7, shift('07:00', '15:00', 0, '12:00-12:40,12:20-13:00'))
check(8, shift('07:00', '15:00', 0, '12:00-13:00'), shift('12:00', '13:00'))
check(0, shift('07:00', '08:00', 90))
with patch.object(mrp.db, 'rows', return_value=mixed):
    assert mrp._shift_hours(None) == 24 and common.shift_hours(None) == 24
print('PASS shift capacity: coverage, rest, midnight and overlap')
