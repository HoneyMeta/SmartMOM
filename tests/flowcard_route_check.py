"""Run with python tests/flowcard_route_check.py."""
import sys
from pathlib import Path

from starlette.routing import Match

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from smartmom.mes_ext import floor  # noqa: E402

for suffix, expected in [('', floor.flowcard_api), ('.html', floor.flowcard_html)]:
    path = '/api/mes/flowcard/226' + suffix
    scope = {'type': 'http', 'method': 'GET', 'path': path}
    route = next(r for r in floor.router.routes if r.matches(scope)[0] == Match.FULL)
    assert route.endpoint is expected, f'{path} matched {route.name}, expected {expected.__name__}'
    print(f'PASS GET {path} -> {route.name}')
