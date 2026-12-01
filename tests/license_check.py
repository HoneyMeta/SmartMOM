"""Licence check (offline): python tests/license_check.py

Every Python package SmartMOM installs - requirements.txt, replayer/requirements.txt and everything they pull in - must be under
a licence that allows the commercial edition to be shipped and run closed source. Reads the INSTALLED distributions
(importlib.metadata), walks Requires-Dist (extras and environment markers evaluated for this machine), classifies each licence
and prints a table.

Licence source, in this order: License-Expression (PEP 639), "License ::" classifiers, the License field.
An SPDX "A OR B" passes when one of the alternatives passes; for "A AND B" every part must pass.
FAIL:
  - GPL or AGPL, any version (a GPL licence with the GCC runtime library exception is not GPL for this purpose and is not flagged);
  - LGPL, unless the package is in LGPL_OK (used unmodified as a separately installed library; listed in THIRD-PARTY-NOTICES.md);
  - an unknown or missing licence (review it, then add the package to REVIEWED with the licence from its LICENSE file);
  - a required package that is not installed (its licence cannot be checked).
"""
import os
import re
import sys
from importlib import metadata

try:
    from packaging.markers import default_environment
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name
except ImportError:              # pip vendors packaging
    from pip._vendor.packaging.markers import default_environment
    from pip._vendor.packaging.requirements import Requirement
    from pip._vendor.packaging.utils import canonicalize_name

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REQ_FILES = ['requirements.txt', os.path.join('replayer', 'requirements.txt')]
# LGPL packages used unmodified as separately installed libraries (THIRD-PARTY-NOTICES.md explains the conditions)
LGPL_OK = {'psycopg', 'psycopg-binary', 'asyncua'}
# Packages whose metadata does not state the licence clearly; licence read from the package's LICENSE file by hand
REVIEWED: dict[str, str] = {}

PERMISSIVE = {'MIT', 'MIT-0', 'BSD', 'Apache-2.0', 'ISC', 'PSF-2.0', 'HPND', 'Zlib', 'Unlicense', 'Public-Domain', 'ZPL', '0BSD',
              'CC0-1.0', 'Unicode', 'BSL-1.0', 'MPL-2.0', 'Python-2.0'}
RULES = [            # (pattern, class); checked in this order, a licence text can match several
    (r'AGPL|Affero', 'AGPL'),
    (r'LGPL|Lesser General Public|Library General Public', 'LGPL'),
    (r'(?<![A-Za-z])GPL|GNU General Public', 'GPL'),
    (r'MIT-CMU|HPND|Historical Permission', 'HPND'),
    (r'MIT-0', 'MIT-0'),
    (r'(?<![A-Za-z])MIT(?![A-Za-z])|Expat|Permission is hereby granted, free of charge', 'MIT'),
    (r'Apache', 'Apache-2.0'),
    (r'0BSD', '0BSD'),
    (r'BSD|Redistribution and use in source and binary forms', 'BSD'),
    (r'(?<![A-Za-z])ISC(?![A-Za-z])', 'ISC'),
    (r'PSF|Python Software Foundation', 'PSF-2.0'),
    (r'Python-2\.0', 'Python-2.0'),
    (r'MPL|Mozilla Public', 'MPL-2.0'),
    (r'Unlicense', 'Unlicense'),
    (r'CC0', 'CC0-1.0'),
    (r'Public Domain', 'Public-Domain'),
    (r'Zope Public|ZPL', 'ZPL'),
    (r'(?<![A-Za-z])Zlib(?![A-Za-z])', 'Zlib'),
    (r'Unicode', 'Unicode'),
    (r'BSL-1\.0|Boost Software', 'BSL-1.0'),
]
GCC_EXC = re.compile(r'GCC[- ]?(runtime library )?exception|GCC-exception', re.I)


def classes(text: str) -> set:
    """Licence classes named in one licence text (an SPDX id, a classifier, or a licence field)."""
    found = set()
    for pat, cls in RULES:
        if re.search(pat, text, re.I if cls in ('MIT', 'BSD', 'Apache-2.0', 'MPL-2.0', 'Unlicense') else 0):
            found.add(cls)
    if 'LGPL' in found or 'AGPL' in found:
        rest = re.sub(r'AGPL|LGPL|Affero General Public|Lesser General Public|Library General Public', '', text)
        if not re.search(r'(?<![A-Za-z])GPL|GNU General Public', rest):
            found.discard('GPL')
    if 'GPL' in found and GCC_EXC.search(text):
        found.discard('GPL')        # GPL-3.0-with-GCC-exception (runtime libraries bundled in wheels): no copyleft on the program
    return found


def verdict(cl: set, name: str) -> str | None:
    """None = ok, otherwise the reason."""
    if not cl:
        return 'unknown licence'
    if 'AGPL' in cl:
        return 'AGPL'
    if 'GPL' in cl:
        return 'GPL'
    if 'LGPL' in cl and name not in LGPL_OK:
        return 'LGPL (not in LGPL_OK)'
    bad = cl - PERMISSIVE - {'LGPL'}
    return f'not on the permissive list: {sorted(bad)}' if bad else None


def spdx_verdict(expr: str, name: str):
    """SPDX expression: OR → one alternative must pass; AND → all parts must pass. Returns (classes, reason)."""
    expr = expr.strip()
    while expr.startswith('(') and expr.endswith(')') and _balanced(expr[1:-1]):
        expr = expr[1:-1].strip()
    alts = _split(expr, 'OR')
    if len(alts) > 1:
        results = [spdx_verdict(a, name) for a in alts]
        for cl, why in results:
            if why is None:
                return cl, None
        return set().union(*(r[0] for r in results)), results[0][1]
    parts = _split(expr, 'AND')
    if len(parts) > 1:
        results = [spdx_verdict(p, name) for p in parts]
        cl = set().union(*(r[0] for r in results))
        return cl, next((why for _, why in results if why), None)
    if re.search(r'WITH\s+GCC-exception', expr, re.I):
        return {'GPL-with-GCC-exception'}, None
    cl = classes(expr)
    return cl, verdict(cl, name)


def _balanced(s):
    d = 0
    for ch in s:
        d += (ch == '(') - (ch == ')')
        if d < 0:
            return False
    return d == 0


def _split(expr, op):
    out, d, cur, toks = [], 0, '', re.split(r'(\s+|\(|\))', expr)
    for t in toks:
        if t == '(':
            d += 1
        elif t == ')':
            d -= 1
        if d == 0 and t == op:
            out.append(cur.strip())
            cur = ''
        else:
            cur += t
    out.append(cur.strip())
    return [x for x in out if x]


def licence_of(dist):
    """(declared text shown in the table, source, classes, reason)."""
    md = dist.metadata
    name = canonicalize_name(md['Name'])
    if name in REVIEWED:
        cl, why = spdx_verdict(REVIEWED[name], name)
        return REVIEWED[name], 'reviewed', cl, why
    expr = (md.get('License-Expression') or '').strip()
    if expr:
        cl, why = spdx_verdict(expr, name)
        return expr, 'expression', cl, why
    cls = [c.split('::')[-1].strip() for c in (md.get_all('Classifier') or []) if c.startswith('License ::')]
    cls = [c for c in cls if c not in ('OSI Approved', 'Other/Proprietary License')] or []
    if cls:
        # several licence classifiers usually mean "choose one" (dual licensing): pass when one of them passes
        results = [(c, classes(c)) for c in cls]
        oks = [(c, cl) for c, cl in results if cl and verdict(cl, name) is None]
        if oks:
            return ' / '.join(cls), 'classifier', set().union(*(cl for _, cl in oks)), None
        cl = set().union(*(cl for _, cl in results))
        return ' / '.join(cls), 'classifier', cl, verdict(cl, name)
    lic = (md.get('License') or '').strip()
    if lic and lic.upper() not in ('UNKNOWN', 'NONE'):
        cl = classes(lic)
        return lic.splitlines()[0][:60], 'license field', cl, verdict(cl, name)
    return '', 'none', set(), 'unknown licence'


def roots():
    out = []
    for f in REQ_FILES:
        with open(os.path.join(ROOT, f), encoding='utf-8') as fh:
            for line in fh:
                line = line.split('#', 1)[0].strip()
                if line and not line.startswith('-'):
                    out.append((Requirement(line), f))
    return out


def main():
    env = default_environment()
    seen, rows, problems = {}, [], []
    todo = [(r, src) for r, src in roots()]
    while todo:
        req, via = todo.pop(0)
        key = canonicalize_name(req.name)
        if key in seen:
            new_extras = set(req.extras) - seen[key]
            if not new_extras:
                continue
            seen[key] |= new_extras
        else:
            seen[key] = set(req.extras)
        try:
            dist = metadata.distribution(req.name)
        except metadata.PackageNotFoundError:
            rows.append((key, '-', '', 'missing', '', via, 'FAIL: not installed'))
            problems.append(f'{key}: required by {via} but not installed')
            continue
        if not any(r[0] == key for r in rows):
            text, src, cl, why = licence_of(dist)
            status = 'ok' if why is None else f'FAIL: {why}'
            if why is None and 'LGPL' in cl:
                status = 'ok (LGPL_OK)'
            rows.append((key, dist.version, text, src, ', '.join(sorted(cl)), via, status))
            if why:
                problems.append(f'{key} {dist.version}: {why} ({src}: {text})')
        for r in dist.requires or []:
            rq = Requirement(r)
            extras = seen[key] or {''}
            if rq.marker and not any(rq.marker.evaluate({**env, 'extra': e}) for e in extras):
                continue
            todo.append((rq, key))
    w = [max(len(str(r[i])) for r in rows + [('package', 'version', 'declared licence', 'source', 'class', 'required by', 'status')]) for i in range(7)]
    w[2] = min(w[2], 48)
    hdr = ('package', 'version', 'declared licence', 'source', 'class', 'required by', 'status')
    print('  '.join(str(h).ljust(w[i]) for i, h in enumerate(hdr)))
    print('  '.join('-' * w[i] for i in range(7)))
    for r in sorted(rows):
        print('  '.join((str(v)[:w[i] - 1] + '…' if len(str(v)) > w[i] else str(v)).ljust(w[i]) for i, v in enumerate(r)))
    print()
    if problems:
        for p in problems:
            print('FAIL', p)
        print(f'licence check: {len(problems)} problem(s) in {len(rows)} packages')
        sys.exit(1)
    print(f'licence check: {len(rows)} packages, no GPL / AGPL, LGPL only {sorted(LGPL_OK & {r[0] for r in rows})}, no unknown licences')


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
