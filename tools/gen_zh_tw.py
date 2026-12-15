"""Generate web/src/locales/zh-TW.json (Traditional Chinese, Taiwan phrasing) from zh-CN.json.

    python tools/gen_zh_tw.py            rewrite zh-TW.json
    python tools/gen_zh_tw.py --check    exit 1 if zh-TW.json is out of date

Uses the same conversion as the backend (smartmom/zhtw.py: OpenCC s2twp + the factory terms in
smartmom/locale/zh-TW-terms.json). Rerun after changing zh-CN.json; do not edit zh-TW.json by hand (add a term instead).
Needs `pip install opencc-python-reimplemented`.
"""
import importlib.util
import io
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, 'web', 'src', 'locales', 'zh-CN.json')
OUT = os.path.join(ROOT, 'web', 'src', 'locales', 'zh-TW.json')


def zhtw():
    spec = importlib.util.spec_from_file_location('zhtw', os.path.join(ROOT, 'smartmom', 'zhtw.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not mod.available():
        sys.exit('opencc-python-reimplemented is not installed')
    return mod


def build() -> str:
    to_tw = zhtw().to_tw
    with io.open(SRC, encoding='utf-8') as f:
        src = json.load(f)

    def walk(o):
        if isinstance(o, dict):
            return {k: walk(v) for k, v in o.items()}
        return to_tw(o) if isinstance(o, str) else o
    return json.dumps(walk(src), ensure_ascii=False, indent=1) + '\n'


def main():
    text = build()
    old = io.open(OUT, encoding='utf-8').read() if os.path.exists(OUT) else ''
    if '--check' in sys.argv:
        print('zh-TW.json up to date' if old == text else 'zh-TW.json is out of date: run python tools/gen_zh_tw.py')
        return 0 if old == text else 1
    with io.open(OUT, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)
    print('written', os.path.relpath(OUT, ROOT))
    return 0


if __name__ == '__main__':
    sys.exit(main())
