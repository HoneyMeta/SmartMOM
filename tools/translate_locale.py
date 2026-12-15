"""Machine-translate missing UI strings into a catalogue language (default Vietnamese) with an OpenAI-compatible model.

    python tools/translate_locale.py <what> [--lang vi] [--glossary g.json] [--model m] [--check]
      what: web      web/src/locales/<lang>.json   from web/src/locales/zh-CN.json (source) + en.json (reference)
            backend  smartmom/locale/<lang>.json   from smartmom/locale/en.json (ids are the Chinese source)
            data     smartmom/locale/data-<lang>.json     from data-en.json      (demo / template data)
            phrases  smartmom/locale/phrases-<lang>.json  from phrases-en.json   (word-by-word fallback for data)
            all      all four
      --check    no model calls: report coverage, drop invalid entries (see below) and exit
      --glossary optional JSON {"中文术语": "translation"} or {"中文术语": {"<lang>": "...", "en": "..."}}: terms found in a
                 chunk are sent with it

Incremental: keys that already have a valid translation are kept; run it again after adding strings. Entries are valid when
they keep the placeholders / HTML tags / line breaks of the English reference ({0}, {name}, {{, <b>, \\n, %s) and contain no
Chinese characters (unless the English reference does). Invalid model output is dropped, so the app falls back to English.
Model: config/llm.local.json ({"base_url", "api_key", "model"}) or MOM_LLM_BASE_URL / MOM_LLM_API_KEY / MOM_LLM_MODEL.
Env TR_N (strings per request, default 30), TR_PAR (parallel requests, default 4).
"""
import argparse
import io
import json
import os
import re
import sys
import threading
import time
import unicodedata
import urllib.request
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOC = os.path.join(ROOT, 'smartmom', 'locale')
WEB = os.path.join(ROOT, 'web', 'src', 'locales')
NAMES = {'vi': 'Vietnamese'}
HAN = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]')
PH = re.compile(r'\{\{|\}\}|\{[^{}]*\}|</?[A-Za-z][^<>]*>|\n|%s|%d')
SKIP = re.compile(r'^[\W\d_]*$|^[A-Z0-9][A-Z0-9 /&+.\-]{0,12}$|^https?://')   # symbols, numbers, short abbreviations, URLs

# Full-width punctuation the model sometimes keeps from the Chinese source -> ASCII (Latin-script languages only).
_FW = re.compile(r'[\u3000-\u303f\uff00-\uffef]')
_OPEN = {'（': '(', '「': '"', '『': '"', '【': '['}
_CLOSE = {'）': ')', '」': '"', '』': '"', '】': ']'}
_SEP = {'、': ',', '，': ',', '；': ';', '。': '.', '：': ':', '！': '!', '？': '?'}


def ascii_punct(v: str, en: str) -> str:
    if not _FW.search(v) or _FW.search(en):
        return v
    out = []
    for i, ch in enumerate(v):
        nxt = v[i + 1] if i + 1 < len(v) else ''
        prev = out[-1][-1:] if out else ''
        if ch in _OPEN:
            out.append((' ' if prev and not prev.isspace() and prev not in '(["' else '') + _OPEN[ch])
        elif ch in _CLOSE:
            out.append(_CLOSE[ch] + (' ' if nxt and nxt.isalnum() else ''))
        elif ch in _SEP:
            out.append(_SEP[ch] + (' ' if nxt and not nxt.isspace() else ''))
        elif ch == '　':
            out.append(' ')
        else:
            out.append(unicodedata.normalize('NFKC', ch) if _FW.match(ch) else ch)
    s = re.sub(r'(?<=\S)  +', ' ', ''.join(out))
    return s if v[-1:].isspace() else s.rstrip()


def jload(p, default=None):
    try:
        with io.open(p, encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        if default is None:
            raise
        return default


def jsave(p, data, indent=1):
    tmp = p + '.tmp'
    with io.open(tmp, 'w', encoding='utf-8', newline='\n') as f:
        f.write(json.dumps(data, ensure_ascii=False, indent=indent) + '\n')
    os.replace(tmp, p)


def flat(d):
    return {ns + '.' + k: v for ns, kv in d.items() for k, v in kv.items()}


def nest(o, shape):
    """Flat 'ns.key' map → nested, in the key order of `shape` (en.json)."""
    out = {}
    for ns, kv in shape.items():
        sub = {k: o[ns + '.' + k] for k in kv if ns + '.' + k in o}
        if sub:
            out[ns] = sub
    return out


def valid(v, en) -> bool:
    if not isinstance(v, str):
        return False
    if not en.strip():
        return v == en
    if not v.strip():
        return False
    if sorted(PH.findall(v)) != sorted(PH.findall(en)):
        return False
    return not (HAN.search(v) and not HAN.search(en))


def job_spec(what, lg):
    """(items [(key, chinese, english)], existing translations, writer)"""
    if what == 'web':
        zh, en = flat(jload(os.path.join(WEB, 'zh-CN.json'))), jload(os.path.join(WEB, 'en.json'))
        fe = flat(en)
        out_p = os.path.join(WEB, lg + '.json')
        items = [(k, zh.get(k, ''), v) for k, v in fe.items() if isinstance(v, str)]
        have = flat(jload(out_p, {}))
        return items, have, lambda done: jsave(out_p, nest(done, en))
    src = {'backend': 'en.json', 'data': 'data-en.json', 'phrases': 'phrases-en.json'}[what]
    en = jload(os.path.join(LOC, src))
    out_p = os.path.join(LOC, src.replace('en.json', lg + '.json'))
    items = [(k, k, v) for k, v in en.items() if isinstance(v, str)]
    return items, jload(out_p, {}), lambda done: jsave(out_p, {k: done[k] for k, _, _ in items if k in done}, indent=0)   # same layout as en.json


def model_cfg(args):
    p = os.path.join(ROOT, 'config', 'llm.local.json')
    cfg = jload(p, {}) if os.path.exists(p) else {}
    cfg = {'base_url': os.environ.get('MOM_LLM_BASE_URL') or cfg.get('base_url'), 'api_key': os.environ.get('MOM_LLM_API_KEY') or cfg.get('api_key'),
           'model': args.model or os.environ.get('MOM_LLM_MODEL') or cfg.get('model')}
    if not (cfg['base_url'] and cfg['api_key'] and cfg['model']):
        sys.exit('no model configured (config/llm.local.json or MOM_LLM_* variables)')
    return cfg


def glossary(p, lg):
    if not p:
        return {}
    g = jload(p)
    return {k: (v.get(lg) if isinstance(v, dict) else v) for k, v in g.items() if (v.get(lg) if isinstance(v, dict) else v)}


def run(what, args):
    lg = args.lang
    items, have, write = job_spec(what, lg)
    en_of = {k: e for k, _, e in items}
    have = {k: ascii_punct(v, en_of[k]) if isinstance(v, str) and k in en_of else v for k, v in have.items()}
    done = {k: v for k, v in have.items() if k in en_of and valid(v, en_of[k])}
    dropped = len(have) - len(done)
    for k, z, e in items:
        if k not in done and (not e.strip() or SKIP.match(e)):
            done[k] = e
    todo = [it for it in items if it[0] not in done]
    print(f'{what}: {len(items)} strings, {len(done)} translated, {len(todo)} missing, {dropped} invalid dropped', flush=True)
    if args.check or not todo:
        write(done)
        return
    cfg = model_cfg(args)
    gl = glossary(args.glossary, lg)
    terms = sorted((k for k in gl if 2 <= len(k) <= 12), key=len, reverse=True)
    name = NAMES.get(lg, lg)
    system = (f'You translate UI strings of SmartMOM, a manufacturing operations management (MOM/MES) web app, into {name} for factory '
              'users (die casting, machining, assembly): shop-floor operators, team leaders, quality and maintenance engineers, managers. '
              f'Rules: natural, concise {name} UI wording; keep every placeholder exactly as in the source ({{0}}, {{name}}, {{{{, }}}}, '
              'HTML tags, line breaks, %s); keep product names and standard abbreviations (SmartMOM, AI, OEE, SPC, MSA, PFMEA, FMEA, 8D, '
              'PPAP, APQP, IATF, ERP, MES, MOM, MRP, ECN, NCR, FAI, KPI, SOP, MQTT, OPC UA, Modbus, API, MCP, RAG, CNC, AGV, Cpk, GR&R) '
              'untranslated; use the glossary terms when they fit. The Chinese text is the original, the English is a reference '
              f'translation. Return ONLY a JSON object mapping each id to its {name} text.')
    lock = threading.Lock()

    def call(msgs):
        body = json.dumps({'model': cfg['model'], 'messages': msgs, 'temperature': 0.2}).encode('utf-8')
        req = urllib.request.Request(cfg['base_url'].rstrip('/') + '/chat/completions', data=body,
                                     headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + cfg['api_key']})
        with urllib.request.urlopen(req, timeout=600) as r:
            return json.loads(r.read().decode('utf-8'))['choices'][0]['message']['content']

    def job(ci, chunk):
        ids = {str(i): it for i, it in enumerate(chunk)}
        text = ' '.join(z for _, z, _ in chunk)
        glos = '\n'.join(f'{t} = {gl[t]}' for t in [t for t in terms if t in text][:60])
        payload = {i: {'zh': z, 'en': e} for i, (_, z, e) in ids.items()}
        msgs = [{'role': 'system', 'content': system},
                {'role': 'user', 'content': ('Glossary:\n' + glos + '\n\n' if glos else '') + 'Strings:\n' + json.dumps(payload, ensure_ascii=False)}]
        for attempt in range(4):
            try:
                m = re.search(r'\{.*\}', call(msgs), re.S)
                res = json.loads(m.group(0))
                got = 0
                with lock:
                    for i, (k, z, e) in ids.items():
                        v = ascii_punct(res[i], e) if isinstance(res.get(i), str) else None
                        if valid(v, e):
                            done[k] = v
                            got += 1
                    write(done)
                print(f'  chunk {ci}: {got}/{len(chunk)}', flush=True)
                return
            except Exception as ex:  # noqa: BLE001 - network / model output; retried
                print(f'  chunk {ci}: retry {attempt} ({type(ex).__name__})', flush=True)
                time.sleep(5 + 10 * attempt)

    n = int(os.environ.get('TR_N', '30'))
    chunks = [todo[i:i + n] for i in range(0, len(todo), n)]
    with ThreadPoolExecutor(int(os.environ.get('TR_PAR', '4'))) as ex:
        for i, c in enumerate(chunks):
            ex.submit(job, i, c)
    write(done)
    print(f'{what}: {len(done)}/{len(items)} translated', flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('what', choices=('web', 'backend', 'data', 'phrases', 'all'))
    ap.add_argument('--lang', default='vi')
    ap.add_argument('--glossary')
    ap.add_argument('--model')
    ap.add_argument('--check', action='store_true')
    args = ap.parse_args()
    for w in (('web', 'backend', 'data', 'phrases') if args.what == 'all' else (args.what,)):
        run(w, args)


if __name__ == '__main__':
    main()
