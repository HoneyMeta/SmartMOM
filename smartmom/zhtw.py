"""Simplified → Traditional Chinese (Taiwan phrasing) for the zh-TW UI language.

OpenCC's `s2twp` conversion (pure-Python port `opencc-python-reimplemented`, Apache-2.0, OpenCC dictionaries Apache-2.0),
with a small set of manufacturing terms kept as Taiwanese factories write them (`locale/zh-TW-terms.json`): s2twp's
phrase table is written for software texts (设备→裝置, 参数→引數, 项目→專案, 权限→許可權…), which reads wrong in a MOM.
The terms are matched on the Simplified text first, the rest goes through OpenCC.

No imports from the package, so tools/gen_zh_tw.py can load this file on its own.
"""
import functools
import json
import os
import re

_HAN = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]')
TERMS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'locale', 'zh-TW-terms.json')
_ST: dict = {}


def _setup():
    if 'cc' not in _ST:
        try:
            from opencc import OpenCC
            _ST['cc'] = OpenCC('s2twp')
        except ImportError:          # dependency missing: zh-TW shows Simplified Chinese rather than failing
            _ST['cc'] = None
        try:
            with open(TERMS_FILE, encoding='utf-8') as f:
                terms = {k: v for k, v in json.load(f).items() if not k.startswith('_')}
        except FileNotFoundError:
            terms = {}
        # The kept Traditional forms map to themselves, so converting an already converted text changes nothing
        # (s2twp would otherwise turn 設備 into 裝置 on a second pass: labels go through tr_obj and the response filter).
        terms = {**{v: v for v in terms.values()}, **terms}
        _ST['terms'] = terms
        _ST['rx'] = re.compile('|'.join(re.escape(k) for k in sorted(terms, key=len, reverse=True))) if terms else None
    return _ST['cc'], _ST['rx'], _ST['terms']


def available() -> bool:
    return _setup()[0] is not None


@functools.lru_cache(maxsize=65536)
def _convert(s: str) -> str:
    cc, rx, terms = _setup()
    if cc is None:
        return s
    if rx is None:
        return cc.convert(s)
    out, pos = [], 0
    for m in rx.finditer(s):
        if m.start() > pos:
            out.append(cc.convert(s[pos:m.start()]))
        out.append(terms[m.group(0)])
        pos = m.end()
    if pos < len(s):
        out.append(cc.convert(s[pos:]))
    return ''.join(out)


def to_tw(s):
    """Convert a Simplified Chinese string; anything without Han characters is returned unchanged."""
    if not isinstance(s, str) or not _HAN.search(s):
        return s
    return _convert(s)


@functools.lru_cache(maxsize=4096)
def _back(s: str) -> str:
    if 'back' not in _ST:
        try:
            from opencc import OpenCC
            _ST['back'] = OpenCC('tw2sp')
        except ImportError:
            _ST['back'] = None
    cc = _ST['back']
    return cc.convert(s) if cc else s


def to_cn(s):
    """Traditional (Taiwan) → Simplified: user input in zh-TW matched against Simplified patterns and recordings."""
    if not isinstance(s, str) or not _HAN.search(s):
        return s
    return _back(s)
