"""Rename check (1.0.0: HoneyMOM -> SmartMOM): the old env var names still work.

    python tests/compat_check.py

- the deprecated `honeymom` alias package was removed in 1.2.0 (announced in 1.0.0 and 1.1.0); `python -m smartmom ...` works
- MOM_API_KEY falls back to HONEYMOM_API_KEY, then HONEYMES_API_KEY; the new name wins
"""
import importlib.util
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
results = []


def ok(name, cond, detail=''):
    results.append(bool(cond))
    print(('PASS ' if cond else 'FAIL ') + name + (f'  ({detail})' if detail != '' else ''), flush=True)


spec = importlib.util.find_spec('honeymom')       # another checkout on the path may still have it; this repository must not
ok('the honeymom alias package is gone (removed in 1.2.0)', not os.path.exists(os.path.join(ROOT, 'honeymom'))
   and (spec is None or not os.path.abspath(spec.origin or '').startswith(ROOT + os.sep)), spec and spec.origin)

from smartmom import env  # noqa: E402
saved = {k: os.environ.pop(k, None) for k in ('MOM_API_KEY', 'HONEYMOM_API_KEY', 'HONEYMES_API_KEY')}
try:
    os.environ['HONEYMES_API_KEY'] = 'k-mes'
    ok('MOM_API_KEY <- HONEYMES_API_KEY', env.get('MOM_API_KEY') == 'k-mes')
    os.environ['HONEYMOM_API_KEY'] = 'k-mom'
    ok('MOM_API_KEY <- HONEYMOM_API_KEY (before HONEYMES_API_KEY)', env.get('MOM_API_KEY') == 'k-mom')
    os.environ['MOM_API_KEY'] = 'k-new'
    ok('MOM_API_KEY wins', env.get('MOM_API_KEY') == 'k-new')
    ok('single legacy names still work (MOM_DATA <- HM_DATA)', env.LEGACY['MOM_DATA'] == 'HM_DATA')
finally:
    for k, v in saved.items():
        os.environ.pop(k, None)
        if v is not None:
            os.environ[k] = v


def run_module(mod, *args):
    # runpy with the repository first on sys.path, so this works with any interpreter setup (also embedded Pythons
    # that ignore PYTHONPATH and the current directory)
    code = f'import runpy, sys; sys.path.insert(0, {ROOT!r}); sys.argv = [{mod!r}] + {list(args)!r}; runpy.run_module({mod!r}, run_name="__main__", alter_sys=True)'
    return subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)


r = run_module('smartmom', '--help')
ok('python -m smartmom --help', r.returncode == 0 and 'serve' in r.stdout, r.returncode)

n = sum(results)
print(f'\n{n}/{len(results)} passed')
sys.exit(0 if n == len(results) else 1)
