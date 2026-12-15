"""Frontend i18n check (no server needed): python tests/i18n_web_check.py
(The backend counterpart is tests/i18n_check.py.)

1. No CJK characters in web/src code (.vue .ts .js .css .html .json) outside web/src/locales/zh-CN.json / zh-TW.json
   (so vi.json must not keep Chinese text or full-width punctuation either).
   Data that must match Chinese text coming from the backend or from CAD files is written with backslash-u escapes.
   ALLOW lists exact (file, substring) exceptions.
2. en.json and zh-CN.json have the same keys, and the same {n} placeholders per key; en.json has no CJK.
3. Every literal $t('ns.key') used in web/src exists in en.json.
4. vi.json / zh-TW.json: no keys that en.json does not have, same {n} placeholders as en.json; zh-TW.json has every zh-CN key
   and matches `python tools/gen_zh_tw.py` (when OpenCC is installed). Keys missing from vi.json fall back to English:
   reported as a warning with the count, not a failure.
Exit code 1 on any failure.
"""
import json, os, re, sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'web', 'src')
CJK = re.compile(r'[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]')
EXTS = ('.vue', '.ts', '.js', '.css', '.html', '.json')
SKIP = {os.path.normpath('locales/zh-CN.json'), os.path.normpath('locales/zh-TW.json')}
ALLOW = [  # (relative path, substring that may contain CJK)
]

fails = {'cjk': [], 'locale': [], 'missing': [], 'langs': []}
used = set()
for dp, dn, fn in os.walk(ROOT):
    for f in fn:
        if not f.endswith(EXTS):
            continue
        p = os.path.join(dp, f)
        rel = os.path.normpath(os.path.relpath(p, ROOT))
        src = open(p, encoding='utf-8').read()
        used.update(re.findall(r"\$t\('(\w+\.\w+)'", src))
        if rel in SKIP:
            continue
        for i, line in enumerate(src.split('\n'), 1):
            if CJK.search(line) and not any(rel == os.path.normpath(a) and s in line for a, s in ALLOW):
                fails['cjk'].append('CJK %s:%d: %s' % (rel.replace(os.sep, '/'), i, line.strip()[:120]))
for html in ('index.html',):
    p = os.path.join(ROOT, '..', html)
    for i, line in enumerate(open(p, encoding='utf-8').read().split('\n'), 1):
        if CJK.search(line): fails['cjk'].append('CJK web/%s:%d: %s' % (html, i, line.strip()[:120]))

loc = os.path.join(ROOT, 'locales')
en = json.load(open(os.path.join(loc, 'en.json'), encoding='utf-8'))
zh = json.load(open(os.path.join(loc, 'zh-CN.json'), encoding='utf-8'))
flat = lambda d: {ns + '.' + k: v for ns, kv in d.items() for k, v in kv.items()}
fe, fz = flat(en), flat(zh)
for k in sorted(set(fe) ^ set(fz)):
    fails['locale'].append('KEY only in %s: %s' % ('en' if k in fe else 'zh-CN', k))
ph = lambda s: sorted(re.findall(r'\{\d+\}', s))
for k in sorted(set(fe) & set(fz)):
    if ph(fe[k]) != ph(fz[k]):
        fails['locale'].append('PLACEHOLDER mismatch %s: %r / %r' % (k, fe[k], fz[k]))
    if CJK.search(fe[k]):
        fails['locale'].append('CJK in en.json %s: %r' % (k, fe[k]))
for k in sorted(used - set(fe)):
    fails['missing'].append('MISSING key used in code: %s' % k)

# 4. vi / zh-TW
warn = []
for name, ref in (('vi', fe), ('zh-TW', fz)):
    p = os.path.join(loc, name + '.json')
    if not os.path.exists(p):
        fails['langs'].append('MISSING locale file %s.json' % name)
        continue
    fl = flat(json.load(open(p, encoding='utf-8')))
    for k in sorted(set(fl) - set(fe)):
        fails['langs'].append('KEY only in %s.json: %s' % (name, k))
    for k in sorted(set(fl) & set(fe)):
        if ph(fl[k]) != ph(fe[k]):
            fails['langs'].append('PLACEHOLDER mismatch %s %s: %r / en %r' % (name, k, fl[k], fe[k]))
    miss = sorted(set(ref) - set(fl))
    if name == 'zh-TW':
        fails['langs'] += ['KEY missing in zh-TW.json (run python tools/gen_zh_tw.py): %s' % k for k in miss]
    elif miss:
        warn.append('%s.json: %d of %d keys missing (fall back to English): %s' % (name, len(miss), len(fe), ', '.join(miss[:8]) + (' ...' if len(miss) > 8 else '')))
    else:
        print('%s.json: all %d keys translated' % (name, len(fe)))
sys.path.insert(0, os.path.join(ROOT, '..', '..', 'tools'))
try:
    import gen_zh_tw
    if gen_zh_tw.zhtw().available():
        if open(gen_zh_tw.OUT, encoding='utf-8').read() != gen_zh_tw.build():
            fails['langs'].append('zh-TW.json is out of date: run python tools/gen_zh_tw.py')
    else:
        warn.append('OpenCC not installed: zh-TW.json not compared with zh-CN.json (pip install opencc-python-reimplemented)')
except SystemExit:
    warn.append('OpenCC not installed: zh-TW.json not compared with zh-CN.json (pip install opencc-python-reimplemented)')
for w in warn:
    print('WARN', w)

allf = [x for v in fails.values() for x in v]
for f in allf[:200]:
    print('FAIL', f)
print('%d/4 i18n web checks passed (%d keys, %d used in code)' % (sum(1 for v in fails.values() if not v), len(fe), len(used)))
sys.exit(1 if allf else 0)
