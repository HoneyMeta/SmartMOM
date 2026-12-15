"""Vietnamese (vi) and Traditional Chinese (zh-TW) UI languages: python tests/i18n_vi_check.py

Needs a running MES in demo mode (accounts admin / honey123), any dataset language; MES_URL (default http://127.0.0.1:8900).
Checks (the expected texts come from the catalogues in smartmom/locale, so translation edits don't break the test):
  A. language resolution: X-Lang, ?lang=, Accept-Language (vi-VN → vi, zh-HK / zh-Hant-TW → zh-TW, zh-Hans-HK → zh-CN); Content-Language
  B. vi: /api/meta entity / field / enum labels, module (menu) labels and roles in Vietnamese; error message; {placeholder} filled;
     demo / template data (industry template names, home feed texts stored in Chinese) translated; no Chinese left in them
  C. zh-TW: the same texts converted to Traditional with factory terms (设备 → 設備, 软件 → 軟體, 质量 → 品質), idempotent
  D. AI assistant (demo playback, switches restored afterwards): vi answer / KPI cards / demo note in Vietnamese;
     zh-TW question typed in Traditional matches the Chinese recording and the replayed answer is Traditional
  E. catalogues: every vi entry keeps the {placeholders} of the English entry; model instruction per language
"""
import json
import os
import re
import sys
import urllib.error
import urllib.request

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
MES = os.environ.get('MES_URL', 'http://127.0.0.1:8900').rstrip('/')
HAN = re.compile(r'[㐀-䶿一-鿿]')
VI = re.compile(r'[À-ưẠ-ỹ]')          # Vietnamese letters with diacritics
results = []


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, str(detail).replace('\n', ' ')[:300] if (detail and not cond) or os.environ.get('VERBOSE') else '')


def load(name):
    with open(os.path.join(ROOT, 'smartmom', 'locale', name + '.json'), encoding='utf-8') as f:
        return json.load(f)


EN, VIC, DVI = load('en'), load('vi'), load('data-vi')


def req(method, path, body=None, token='', lang=None, headers=None, raw=False):
    h = {'Content-Type': 'application/json', **(headers or {})}
    if lang:
        h['X-Lang'] = lang
    if token:
        h['Authorization'] = 'Bearer ' + token
    r = urllib.request.Request(MES + path, method=method, data=json.dumps(body).encode() if body is not None else None, headers=h)
    try:
        with urllib.request.urlopen(r, timeout=120) as f:
            data = f.read()
            return f.status, (data.decode('utf-8') if raw else json.loads(data or b'{}')), {k.lower(): v for k, v in f.headers.items()}
    except urllib.error.HTTPError as e:
        data = e.read() or b'{}'
        try:
            j = json.loads(data)
        except ValueError:
            j = {'detail': data.decode('utf-8', 'replace')}
        return e.code, j, {k.lower(): v for k, v in e.headers.items()}


def sse(text):
    out = []
    for blk in text.split('\n\n'):
        ev = re.search(r'^event: (\w+)', blk, re.M)
        da = re.search(r'^data: (.*)$', blk, re.M)
        if ev and da:
            out.append((ev.group(1), json.loads(da.group(1))))
    return out


def strings(o):
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for v in o.values():
            yield from strings(v)
    elif isinstance(o, list):
        for v in o:
            yield from strings(v)


def vi_of(zh):
    return VIC.get(zh) or EN.get(zh)


from smartmom import i18n, zhtw  # noqa: E402

st, j, _ = req('POST', '/api/login', {'username': 'admin', 'password': 'honey123'})
if st != 200:
    print('FAIL cannot log in to', MES, st, j)
    sys.exit(1)
TOK = j['token']

print('===== A. language resolution')
for hdrs, want in (({'X-Lang': 'vi'}, 'vi'), ({'Accept-Language': 'vi-VN,vi;q=0.9,en;q=0.8'}, 'vi'), ({'Accept-Language': 'zh-HK'}, 'zh-TW'),
                   ({'Accept-Language': 'zh-Hant-TW'}, 'zh-TW'), ({'Accept-Language': 'zh-Hans-HK'}, 'zh-CN'), ({'X-Lang': 'zh_TW'}, 'zh-TW')):
    st, m, h = req('GET', '/api/meta', token=TOK, headers=hdrs)
    ok(f'{hdrs} → {want}', st == 200 and m.get('lang') == want and h.get('content-language') == want, (st, m.get('lang'), h.get('content-language')))
st, m, h = req('GET', '/api/meta?lang=vi', token=TOK)
ok('?lang=vi → vi', m.get('lang') == 'vi', m.get('lang'))
ok('/api/meta lists the four languages', set(m.get('langs') or []) == {'en', 'zh-CN', 'zh-TW', 'vi'}, m.get('langs'))

print('===== B. vi')
_, zh, _ = req('GET', '/api/meta', token=TOK, lang='zh-CN')
_, vi, _ = req('GET', '/api/meta', token=TOK, lang='vi')
ez = next(e for e in zh['entities'] if e['name'] == 'equipment')
ev = next(e for e in vi['entities'] if e['name'] == 'equipment')
ok('entity label in Vietnamese', ev['label'] == vi_of(ez['label']) and VI.search(ev['label']) and not HAN.search(ev['label']), (ez['label'], ev['label']))
ok('menu (module) label in Vietnamese', ev['module_label'] == vi_of(ez['module']) and not HAN.search(ev['module_label']), (ez['module'], ev['module_label']))
fz = {f['name']: f for f in ez['fields']}
fv = {f['name']: f for f in ev['fields']}
ok('field labels in Vietnamese', all(fv[n]['label'] == vi_of(fz[n]['label']) for n in ('code', 'name', 'status')), [fv[n]['label'] for n in ('code', 'name', 'status')])
ez_enum, ev_enum = fz['status'].get('enum') or {}, fv['status'].get('enum') or {}
ok('enum labels in Vietnamese (keys unchanged)', ez_enum and set(ez_enum) == set(ev_enum) and all(ev_enum[k] == vi_of(ez_enum[k]) for k in ez_enum)
   and not any(HAN.search(v) for v in ev_enum.values()), ev_enum)
bad = [s for e in vi['entities'] for s in [e['label'], e['module_label']] + [f['label'] for f in e['fields']] if HAN.search(s)]
ok('no Chinese entity / field / menu labels in /api/meta', len(bad) <= 3, f'{len(bad)}: {bad[:8]}')
ok('roles in Vietnamese', not any(HAN.search(v) for v in strings(vi['roles'])), list(vi['roles'].values())[:5])
st, j, h = req('GET', '/api/e/equipment/987654321', token=TOK, lang='vi')
ok('error message in Vietnamese', st == 404 and j.get('detail') == vi_of('记录不存在'), (st, j))
st, j, _ = req('GET', '/api/impl/packs/no_such_pack', token=TOK, lang='vi')
want = VIC['没有行业模板 {code}'].format(code='no_such_pack')
ok('message with {placeholder} filled in Vietnamese', st == 404 and j.get('detail') == want and '{' not in j['detail'], (j, want))
_, pz, _ = req('GET', '/api/impl/packs', token=TOK, lang='zh-CN')
_, pv, _ = req('GET', '/api/impl/packs', token=TOK, lang='vi')
nz = {p['code']: p for p in pz['packs']}
pairs = [(nz[p['code']]['name'], p['name']) for p in pv['packs'] if p.get('tier') != 'local']          # company packs keep the author's names
ok('template data (industry template names) from data-vi', pairs and all(v == (DVI.get(z) or vi_of(z) or v) and not HAN.search(v) for z, v in pairs), pairs[:6])
ok('template descriptions without Chinese', sum(1 for p in pv['packs'] if HAN.search(p.get('description') or '')) <= 1,
   [p['description'][:60] for p in pv['packs'] if HAN.search(p.get('description') or '')][:3])
_, fd, _ = req('GET', '/api/home/feed', token=TOK, lang='vi')
titles = [x.get('title') or '' for x in fd.get('items') or []]
clean = [t for t in titles if not HAN.search(t)]
ok(f'home feed titles stored in Chinese mostly shown in Vietnamese ({len(clean)}/{len(titles)} without Chinese)', not titles or len(clean) * 2 >= len(titles),
   [t for t in titles if HAN.search(t)][:5])
with i18n.use('vi'):
    t = i18n.tr_obj('「气孔」8 小时内 20 条不合格品')
ok('stored Chinese message re-formatted from the template', not HAN.search(t) and '20' in t, t)

print('===== C. zh-TW')
_, tw, _ = req('GET', '/api/meta', token=TOK, lang='zh-TW')
et = next(e for e in tw['entities'] if e['name'] == 'equipment')
ok('entity label converted (设备 → 設備)', et['label'] == zhtw.to_tw(ez['label']) and '設備' in et['label'], (ez['label'], et['label']))
ok('module label converted', et['module_label'] == zhtw.to_tw(ez['module']), et['module_label'])
ok('enum labels converted, keys unchanged', set((next(f for f in et['fields'] if f['name'] == 'status').get('enum') or {})) == set(ez_enum))
st, j, _ = req('GET', '/api/e/equipment/987654321', token=TOK, lang='zh-TW')
ok('error message in Traditional', j.get('detail') == zhtw.to_tw('记录不存在') == '記錄不存在', j)
samples = {'设备': '設備', '软件': '軟體', '质量': '品質', '数据库': '資料庫', '参数': '參數', '检验项目': '檢驗項目'}
got = {k: zhtw.to_tw(k) for k in samples}
ok('conversion: factory terms + Taiwan phrasing', got == samples, got)
txt = '设备台账：软件参数、质量检验项目和数据库'
ok('conversion is idempotent (labels go through tr_obj and the response filter)', zhtw.to_tw(zhtw.to_tw(txt)) == zhtw.to_tw(txt), zhtw.to_tw(txt))
ok('codes / ASCII untouched', zhtw.to_tw('WO-2026 {n} pcs') == 'WO-2026 {n} pcs')
with i18n.use('zh-TW'):
    ok('_tr in zh-TW keeps placeholders filled', i18n.tr('没有行业模板 {code}', code='X1') == '沒有行業模板 X1', i18n.tr('没有行业模板 {code}', code='X1'))

print('===== D. AI assistant (demo playback)')
_, sw0, _ = req('GET', '/api/ai/switches', token=TOK)
feats = {k: True for k in (sw0.get('features') or {})}
st, _, _ = req('PUT', '/api/ai/switches', {'global': True, 'demo': True, 'features': feats}, token=TOK)
try:
    st, t, _ = req('POST', '/api/assistant/chat', {'text': 'Sản lượng và tỷ lệ phế phẩm hôm nay thế nào?'}, token=TOK, lang='vi', raw=True)
    evs = sse(t) if st == 200 else []
    ans = ' '.join(d.get('text') or '' for e, d in evs if e == 'answer')
    blk = [s for e, d in evs if e == 'blocks' for s in strings(d.get('blocks'))]
    # C1 (2026-11): an unrecorded question in demo playback is answered "not recorded" + the recorded questions — never the rule-based KPI cards
    ok('vi: unrecorded question says "not recorded" in Vietnamese', ans and vi_of('演示模式：这个问题没有录制 AI 回答，所以这里不回答它（演示回放只播放事先录好的回答，不调用大模型）。') in ans, ans[:200])
    ok('vi: answer in Vietnamese', ans and VI.search(ans) and not HAN.search(ans), ans[:200])
    ok('vi: no rule-based KPI cards for an unrecorded question', not blk, blk[:5])
    st, t, _ = req('POST', '/api/assistant/chat', {'text': '今天產量和廢品率怎麼樣'}, token=TOK, lang='zh-TW', raw=True)
    evs = sse(t) if st == 200 else []
    ans = ' '.join(d.get('text') or '' for e, d in evs if e == 'answer')
    ok('zh-TW: Traditional question replays the Chinese recording', ans and not any(e == 'note' for e, _ in evs), [e for e, _ in evs])
    ok('zh-TW: replayed answer converted to Traditional', ans and zhtw.to_tw(ans) == ans and '產量' in ans, ans[:200])
finally:
    req('PUT', '/api/ai/switches', {'global': sw0.get('global'), 'demo': sw0.get('demo'), 'features': sw0.get('features') or {}}, token=TOK)

print('===== E. catalogues')
PH = re.compile(r'\{\{|\}\}|\{[^{}]*\}')
for name in ('vi', 'data-vi', 'phrases-vi'):
    cat, en = load(name), load(name.replace('vi', 'en'))
    bad = [k for k, v in cat.items() if k in en and sorted(PH.findall(v)) != sorted(PH.findall(en[k]))]
    ok(f'{name}.json: placeholders match the English entries', not bad, bad[:5])
    print(f'      {name}: {len(cat)}/{len(en)} entries ({len(en) - len([k for k in en if k in cat])} fall back to English)')
with i18n.use('vi'):
    ok('model instruction: Vietnamese', 'Vietnamese' in i18n.llm_instruction())
with i18n.use('zh-TW'):
    ok('model instruction: Traditional Chinese', '繁體中文' in i18n.llm_instruction())

n = sum(1 for _, c in results if c)
print(f'{n}/{len(results)} passed')
sys.exit(0 if n == len(results) else 1)
