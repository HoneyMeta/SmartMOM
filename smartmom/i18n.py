"""Internationalisation: request language + message catalogues (English default; zh-CN, zh-TW, vi).

Message ids are the original Chinese source texts (the product was written in Chinese). Catalogue languages translate the
ids through `smartmom/locale/<lang>.json`: `en.json` (Chinese id → English), `vi.json` (Chinese id → Vietnamese; a missing
entry falls back to English, then to the Chinese source). `zh-CN.json` holds optional zh-CN overrides. zh-TW is the zh-CN
text converted to Traditional Chinese with Taiwan phrasing (smartmom/zhtw.py, OpenCC s2twp). Code calls
`_tr('...', name=value)`; `str.format` placeholders are named. Module-level data (schema labels, enum labels, templates)
stays as data and is translated where it is served (`tr_obj`, /api/meta, the JSON response filter below).

Language of a request: header `X-Lang` > query `?lang=` > `Accept-Language` > server default.
Server default (background jobs, notices, seeding): env `MOM_LANG`, else the demo dataset language in demo mode, else `en`.
Flags: `MOM_DEMO=1` demo mode (demo accounts + demo data), `MOM_DEMO_LANG=en|zh|vi` demo dataset language (default en;
zh-TW uses the zh dataset, shown in Traditional Chinese).
"""
import contextlib
import contextvars
import functools
import json
import os
import re
import sys
from urllib.parse import parse_qs

from .zhtw import to_tw

LANGS = ('en', 'zh-CN', 'zh-TW', 'vi')
# Languages translated from the Chinese source through catalogues, with the per-string fallback chain.
CHAIN = {'en': ('en',), 'vi': ('vi', 'en')}
FOREIGN = tuple(CHAIN)
_LANG = contextvars.ContextVar('mom_lang', default=None)
_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'locale')
_CAT: dict = {}
OVERRIDES: dict = {'en': {}, 'vi': {}, 'zh-TW': {}}   # 系统管理 › 翻译管理：管理员改过的译文，优先于消息目录（smartmom/sysadmin/misc.py 加载）
_KW = re.compile(r'\{([A-Za-z_][A-Za-z0-9_]*)')


def _load(name):
    if name not in _CAT:
        try:
            with open(os.path.join(_DIR, name + '.json'), encoding='utf-8') as f:
                _CAT[name] = json.load(f)
        except FileNotFoundError:
            _CAT[name] = {}
    return _CAT[name]


def register_data(language, table) -> None:
    """Extra data translations supplied at run time (the optional `i18n` block of a demo factory file): merged into the
    in-memory data catalogue and phrase table of `language`, so site-specific names never have to go into locale/."""
    language = norm(language)
    if language not in CHAIN or not isinstance(table, dict):
        return
    data = _load('data-' + language)
    new = {k: v for k, v in table.items() if isinstance(k, str) and isinstance(v, str) and v and not k.startswith('_') and data.get(k) != v}
    if new:
        data.update(new)
        _load('phrases-' + language).update(new)
        _PH.clear()


def norm(v) -> str | None:
    v = (v or '').strip().lower().replace('_', '-')
    if v.startswith('zh'):
        parts = v.split('-')[1:]
        if 'hant' in parts or ('hans' not in parts and any(p in ('tw', 'hk', 'mo') for p in parts)):
            return 'zh-TW'
        return 'zh-CN'
    if v.startswith('vi'):
        return 'vi'
    if v.startswith('en'):
        return 'en'
    return None


def _flag(name) -> bool:
    return os.environ.get(name, '').strip().lower() in ('1', 'true', 'yes', 'on')


def demo_mode() -> bool:
    """Demo mode (demo accounts, demo dataset). Off by default: production installs start with the admin set-up step."""
    return _flag('MOM_DEMO')


def demo_lang() -> str:
    return norm(os.environ.get('MOM_DEMO_LANG')) or 'en'


def default_lang() -> str:
    return norm(os.environ.get('MOM_LANG')) or (demo_lang() if demo_mode() else 'en')


def lang() -> str:
    return _LANG.get() or default_lang()


def is_zh() -> bool:
    """Chinese UI (Simplified or Traditional)."""
    return lang() in ('zh-CN', 'zh-TW')


def data_lang(language) -> str | None:
    """The catalogue language data is written in for UI language `language` (None: the Chinese source)."""
    return language if language in CHAIN else None


@contextlib.contextmanager
def use(language):
    tok = _LANG.set(norm(language) or 'en')
    try:
        yield
    finally:
        _LANG.reset(tok)


def _lookup(s, language):
    ov = OVERRIDES.get(language)
    if ov and s in ov:
        return ov[s]
    if language in ('zh-CN', 'zh-TW'):
        return _load('zh-CN').get(s, s)
    for name in CHAIN.get(language, ('en',)):
        out = _load(name).get(s)
        if out is not None:
            return out
    return None


def _importing() -> bool:
    """True while a module body is being executed by the import system: data built at import time (entity definitions,
    label tables made by helper functions) keeps the source text and is translated where it is served."""
    f = sys._getframe(2)
    while f is not None:
        if f.f_code.co_filename.startswith('<frozen importlib'):
            return True
        f = f.f_back
    return False


def label(v, language=None):
    """A label passed as a placeholder value (enum label, module name): catalogue / runtime label in `language`."""
    language = language or lang()
    if not isinstance(v, str):
        return v
    for name in CHAIN.get(language, ()):
        out = OVERRIDES[name].get(v) or _load(name).get(v)
        if out:
            return out
    return v


def _tr(_s, /, **kw):
    """Translate message id `_s` into the current language and format named placeholders."""
    language = 'zh-CN' if _importing() else lang()
    out = _lookup(_s, language)
    if out is None:                       # no translation yet: fall back to the source text
        out = _s
    elif language in CHAIN and kw:        # labels passed as values (enum labels, module names) are translated too
        kw = {k: label(v, language) for k, v in kw.items()}
    if kw:
        try:
            out = out.format(**kw)
        except (KeyError, IndexError, ValueError):
            en = _load('en').get(_s) if language == 'vi' else None
            try:
                out = (en or _s).format(**kw)
            except (KeyError, IndexError, ValueError):
                out = _s.format(**kw)
    return to_tw(out) if language == 'zh-TW' else out


tr = _tr


def _data_text(x, language):
    """A data / label string in a catalogue language: message catalogue, demo data catalogue, runtime labels, then the
    phrase fallback (falling back to English per string)."""
    for name in CHAIN[language]:
        out = OVERRIDES[name].get(x) or _load(name).get(x) or _load('data-' + name).get(x)
        if out:
            return out
    if isinstance(x, str) and _CJK.search(x):
        out = _from_template(x, language)
        if out is not None:
            return out
    return phrase(x, language)


# Texts formatted in Chinese earlier and stored (AI Watch findings, notices written by background jobs in the server language):
# matched against the catalogue's message templates, the placeholder values translated as data, and formatted again in the
# target language ("「气孔」8 小时内 20 条不合格品" → "“Rỗ khí” có 20 sản phẩm không phù hợp trong 8 giờ").
_TPL: dict = {}
_PH_RX = re.compile(r'(\{[^{}]*\})')


def _templates():
    if 'list' not in _TPL:
        out = []
        for msgid in _load('en'):
            if '{' not in msgid or '{{' in msgid or not _CJK.search(msgid):
                continue
            parts = _PH_RX.split(msgid)
            lits, names = [p for p in parts[0::2] if p], [p[1:-1] for p in parts[1::2]]
            if not lits or not all(n.isidentifier() for n in names):
                continue
            key = max(lits, key=len)
            if len(key) < 2 or sum(map(len, lits)) < 3:
                continue
            out.append((key, sum(map(len, lits)), msgid, parts))
        _TPL['list'] = out
        _TPL['rx'] = {}
    return _TPL['list']


def _tpl_rx(msgid, parts):
    rx = _TPL['rx'].get(msgid)
    if rx is None:
        seen, pat = set(), []
        for i, p in enumerate(parts):
            if i % 2 == 0:
                pat.append(re.escape(p))
            else:
                n = p[1:-1]
                pat.append(f'(?P={n})' if n in seen else f'(?P<{n}>.+?)')
                seen.add(n)
        rx = _TPL['rx'][msgid] = re.compile('^' + ''.join(pat) + '$', re.S)
    return rx


@functools.lru_cache(maxsize=20000)
def _from_template(s, language):
    best = None
    for key, weight, msgid, parts in _templates():
        if key in s and (best is None or weight > best[0]):
            m = _tpl_rx(msgid, parts).match(s)
            if m:
                best = (weight, msgid, m.groupdict())
    if best is None:
        return None
    _, msgid, args = best
    target = _lookup(msgid, language)
    if not target:
        return None
    args = {k: (_data_text(v, language) if _CJK.search(v) else v) for k, v in args.items()}
    try:
        return target.format(**args)
    except (KeyError, IndexError, ValueError):
        return None


def tr_obj(o, skip=frozenset()):
    """Translate every string value of a JSON-like object that is a catalogue id (exact match); in zh-TW every Chinese
    string is converted to Traditional. Keys in `skip` are left alone; dict keys are never changed."""
    language = lang()
    if language == 'zh-TW':
        one = to_tw
    elif language in CHAIN:
        def one(x):
            return _data_text(x, language)
    else:
        return o

    def walk(x):
        if isinstance(x, str):
            return one(x)
        if isinstance(x, list):
            return [walk(v) for v in x]
        if isinstance(x, tuple):
            return tuple(walk(v) for v in x)
        if isinstance(x, dict):
            return {k: (v if k in skip else walk(v)) for k, v in x.items()}
        return x
    return walk(o)


META_SKIP = frozenset({'name', 'module', 'ref', 't', 'auto', 'default', 'mkey', 'children', 'pick', 'fill', 'by', 'ref_from', 'fills', 'hide'})


def tr_meta(ents):
    """/api/meta entities: labels, hints, enum labels, action labels; `module` stays the key, `module_label` is added."""
    for e in ents:
        e['module_label'] = tr(e.get('module') or '')
    return tr_obj(ents, META_SKIP)


def llm_instruction() -> str:
    """Appended to every model call: answer in the UI language."""
    language = lang()
    if language == 'zh-CN':
        return '请用简体中文回答（界面语言是中文）。'
    if language == 'zh-TW':
        return '請用繁體中文（台灣用語）回答（介面語言是繁體中文），即使上面的資料、工具結果或指示是簡體中文；編號、數字和記錄名稱保持原樣。'
    if language == 'vi':
        return 'The user interface language is Vietnamese: always answer in Vietnamese (Tiếng Việt), including headings, table headers ' \
               'and labels, even when the data, tool results or instructions above are in Chinese or English. Keep codes, numbers and ' \
               'names of records as they are.'
    return 'The user interface language is English: always answer in English, including headings, table headers and labels, ' \
           'even when the data, tool results or instructions above are in Chinese. Keep codes, numbers and names of records as they are.'


def resolve(headers: dict, query: str) -> str:
    v = norm(headers.get(b'x-lang', b'').decode('latin-1'))
    if v:
        return v
    q = parse_qs(query or '')
    v = norm((q.get('lang') or [''])[0])
    if v:
        return v
    al = headers.get(b'accept-language', b'').decode('latin-1')
    if al:
        first = al.split(',')[0].split(';')[0]
        v = norm(first)
        if v:
            return v
    return default_lang()


# JSON responses (not the generic record API, which round-trips data through forms) get module-level labels translated.
_NO_FILTER = ('/api/e/', '/api/login', '/mcp')
FILTER_SKIP = frozenset({'module', 'writable', 'mkey', 'username', 'code', 'key', 'value', 'id', 'sql', 'token', 'password'})
FILTER_LANGS = FOREIGN + ('zh-TW',)


def _readonly_entity(path, scope):
    """GET /api/e/<entity> of a system-written (internal) entity such as alarms: never edited in forms, safe to translate."""
    if scope.get('method') != 'GET' or not path.startswith('/api/e/'):
        return False
    from .schema import BY_NAME
    e = BY_NAME.get(path[7:].split('/')[0].split('.')[0])
    return bool(e and e.internal)


def install(app):
    """Pure ASGI middleware: sets the request language, echoes Content-Language, translates catalogue labels in JSON responses."""
    class _LangMw:
        def __init__(self, inner):
            self.inner = inner

        async def __call__(self, scope, receive, send):
            if scope.get('type') not in ('http', 'websocket'):
                return await self.inner(scope, receive, send)
            hdrs = dict(scope.get('headers') or [])
            language = resolve(hdrs, scope.get('query_string', b'').decode('latin-1'))
            tok = _LANG.set(language)
            path = scope.get('path', '')
            filt = language in FILTER_LANGS and scope.get('type') == 'http' and path.startswith('/api/') and \
                (not path.startswith(_NO_FILTER) or _readonly_entity(path, scope))
            state = {'start': None, 'body': [], 'json': False}

            async def send2(msg):
                if msg['type'] == 'http.response.start':
                    headers = [h for h in msg.get('headers', []) if h[0].lower() != b'content-language'] + [(b'content-language', language.encode())]
                    msg = {**msg, 'headers': headers}
                    ctype = dict((k.lower(), v) for k, v in headers).get(b'content-type', b'')
                    if filt and ctype.startswith(b'application/json'):
                        state['start'], state['json'] = msg, True
                        return
                    return await send(msg)
                if msg['type'] == 'http.response.body' and state['json']:
                    state['body'].append(msg.get('body', b''))
                    if msg.get('more_body'):
                        return
                    raw = b''.join(state['body'])
                    try:
                        raw = json.dumps(tr_obj(json.loads(raw), FILTER_SKIP), ensure_ascii=False, separators=(',', ':')).encode('utf-8')
                    except Exception:
                        pass
                    start = state['start']
                    headers = [h for h in start['headers'] if h[0].lower() != b'content-length'] + [(b'content-length', str(len(raw)).encode())]
                    await send({**start, 'headers': headers})
                    return await send({'type': 'http.response.body', 'body': raw})
                return await send(msg)
            try:
                return await self.inner(scope, receive, send2)
            finally:
                _LANG.reset(tok)
    app.add_middleware(_LangMw)


# ---------------- demo / template data in a catalogue language ----------------
# Seeding (demo dataset, industry templates, built-in label templates, the demo delivery package) writes through db.insert/update.
# With `seed_translation(<lang>)` active every Chinese string value is looked up in locale/data-<lang>.json (then <lang>.json,
# then the English catalogues for vi) as it is written, and lookups (db.get / db.rows) by Chinese values are translated the
# same way, so seed code that finds rows by name keeps working. The Chinese demo dataset is the source; locale/data-en.json
# and data-vi.json are the English / Vietnamese datasets next to it.
_SEED = contextvars.ContextVar('mom_seed_tr', default=None)
SEED_MISSES: set = set()
_CJK = re.compile(r'[　-〿一-鿿＀-￯]')


@contextlib.contextmanager
def seed_translation(on=True):
    """on: a catalogue language ('en' / 'vi'), True = the UI language if it is one (else English), False / None = off."""
    if on is True:
        on = data_lang(lang()) or 'en'
    elif on:
        on = data_lang(norm(on))
    tok = _SEED.set(on or None)
    try:
        yield
    finally:
        _SEED.reset(tok)


def demo_data():
    """Runtime writes of demo data (e.g. auto-approved demo FAI): in the dataset language of the demo."""
    return seed_translation(_SEED.get() or (demo_mode() and data_lang(demo_lang())))


def seeding_en() -> bool:
    """Seeded values are being translated (into seed_lang()). Name kept from when English was the only target."""
    return bool(_SEED.get())


def seed_lang() -> str | None:
    return _SEED.get()


def seed_value(v, language=None):
    """Translate one value written by seeding (str, or JSON-like structures) into `language` (default: the seeding language,
    else the UI language if it is a catalogue language, else English)."""
    language = language or _SEED.get() or data_lang(lang()) or 'en'
    if isinstance(v, str):
        if not _CJK.search(v):
            return v
        for name in CHAIN[language]:
            out = _load('data-' + name).get(v) or _load(name).get(v)
            if out is not None:
                return out
        SEED_MISSES.add(v)
        return phrase(v, language)
    if isinstance(v, list):
        return [seed_value(x, language) for x in v]
    if isinstance(v, dict):
        return {k: seed_value(x, language) for k, x in v.items()}
    return v


def seed_text(v):
    """A demo text that an action puts into a longer message: translate it before the message is built."""
    return seed_value(v) if _SEED.get() else v


def seed_row(row: dict) -> dict:
    if not _SEED.get():
        return row
    out = {}
    for k, v in row.items():
        if isinstance(v, str) and v[:1] in '[{':
            try:
                out[k] = json.dumps(seed_value(json.loads(v)), ensure_ascii=False)
                continue
            except ValueError:
                pass
        out[k] = seed_value(v)
    return out


# The built-in count units have Chinese codes. The unit pick list offers these in the English interface, so that English data gets no Chinese codes
UNIT_EN = {'件': 'pcs', '个': 'pcs', '套': 'sets', '台': 'units', '箱': 'boxes', '托': 'pallets',
           '只': 'pcs', '条': 'pcs', '支': 'pcs', '根': 'pcs', '块': 'pcs', '把': 'pcs', '片': 'sheets', '张': 'sheets', '卷': 'rolls', '桶': 'drums', '袋': 'bags', '盒': 'packs',
           '瓶': 'bottles', '对': 'pairs', '双': 'pairs'}


# ---------------- logic on texts that may be translated ----------------
def variants(msgid) -> set:
    """The source text and its translations (texts written earlier may be in any UI language)."""
    zh = _load('zh-CN').get(msgid, msgid)
    out = {msgid, zh, to_tw(zh)}
    for name in CHAIN:
        t = _load(name).get(msgid)
        if t:
            out.add(t)
    return out


def _rx(template):
    parts = re.split(r'\{[^{}]*\}', template)
    return re.compile('.*?'.join(re.escape(p) for p in parts), re.S)


def matches(text, msgid) -> bool:
    """True if `text` was produced from message `msgid` (any language; placeholders match anything)."""
    if not text:
        return False
    return any(_rx(v).search(text) for v in variants(msgid))


# ---------------- data text fallback (catalogue languages) ----------------
# Data that is not an exact catalogue entry (plant data from the simulator/replayer such as "1#加工中心（cnc）", alarm texts,
# composite demo names like "<device> 日常点检"): known Chinese phrases are replaced word by word (locale/phrases-<lang>.json,
# longest first; Vietnamese falls back to the English phrase) and full-width punctuation becomes ASCII. Only applied to strings
# that still contain Chinese.
_PH: dict = {}
_PUNCT = {'（': ' (', '）': ')', '，': ', ', '、': ', ', '：': ': ', '；': '; ', '。': '. ', '！': '! ', '？': '? ', '「': '"', '」': '"', '【': '[', '】': ']', '　': ' '}


def _phrase_rx(language):
    if language not in _PH:
        table = {}
        for name in reversed(CHAIN[language]):
            table.update(_load('phrases-' + name))
        keys = sorted(table, key=len, reverse=True)
        _PH[language] = (re.compile('|'.join(re.escape(k) for k in keys)) if keys else None, table)
    return _PH[language]


def phrase(s: str, language='en') -> str:
    if not isinstance(s, str) or not _CJK.search(s):
        return s
    rx, table = _phrase_rx(language if language in CHAIN else 'en')
    out = s
    if rx is not None:
        out = rx.sub(lambda m: ' ' + table[m.group(0)] + ' ', out)
    for a, b in _PUNCT.items():
        out = out.replace(a, b)
    out = re.sub(r' {2,}', ' ', out).strip()
    out = re.sub(r' ([,.:;!?)\]])', r'\1', out)
    out = re.sub(r'([(\[]) ', r'\1', out)
    return out


def phrase_en(s: str) -> str:
    return phrase(s, 'en')
