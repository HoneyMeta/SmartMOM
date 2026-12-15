"""Page lookup for the AI assistant (find_page tool, and suggestions when go_to_page is given a path that doesn't exist).

The browser sends the real menu with every chat message (web/src/layout/navSearch.ts: navCatalog() = the pages this user can open,
industry-template modules included only when enabled) plus the locale's synonym groups. Without it (old clients, API calls) we fall
back to the assistant's built-in page list + entity pages. Scoring is the same as navSearch.ts: exact label > label contains >
keywords/group/path contain > shared character pairs; synonym hits count 90 %.
"""
import re

_PUNCT = re.compile(r'[\W_]+')          # spaces and punctuation of any script; letters, digits and CJK stay


def norm(s):
    return _PUNCT.sub('', str(s or '').lower())


def _grams(s):
    n = norm(s)
    out = {n[i:i + 2] for i in range(len(n) - 1)}
    return out or ({n} if n else set())


def clean_catalog(nav):
    """Validate the client-sent menu: [{path, label, group, kw}] (sizes capped; paths must be app routes).
    The full menu has ~670 entries (2026-11) — the old cap of 600 silently dropped the last groups (System › Industry Templates…)."""
    out = []
    for x in (nav or [])[:3000] if isinstance(nav, list) else []:
        if not isinstance(x, dict):
            continue
        path, label = str(x.get('path') or '')[:200], str(x.get('label') or '')[:80]
        if not path.startswith('/') or '//' in path or not label:
            continue
        out.append({'path': path, 'label': label, 'group': str(x.get('group') or '')[:40], 'kw': str(x.get('kw') or '')[:300]})
    return out


def clean_synonyms(groups):
    out = []
    for g in (groups or [])[:80] if isinstance(groups, list) else []:
        if isinstance(g, list):
            g = [str(w).strip().lower()[:40] for w in g[:20] if str(w).strip()]
            if len(g) > 1:
                out.append(g)
    return out


def expand(q, synonyms):
    nq = norm(q)
    terms = [nq]
    for g in synonyms or []:
        if any(norm(w) and norm(w) in nq for w in g):
            terms += g
    return terms


def _tokens(s):
    """Label / keyword tokens: CJK words of 2+ characters, Latin words of 3+ letters."""
    return [t for t in (norm(x) for x in re.split(r'[\W_]+', str(s or '').lower())) if len(t) >= (2 if re.search(r'[^\x00-\x7f]', t) else 3)]


def score(terms, e):
    lab = norm(e['label'])
    hay = norm(e['label'] + e.get('group', '') + e.get('kw', '') + e['path'])
    hg = _grams(hay)
    q0 = norm(terms[0]) if terms else ''
    # reverse direction: the question mentions this page's own keywords ("机加、注塑、铸造在哪里设置" → Industry Templates)
    k = sum(1 for t in set(_tokens(e['label'] + ' ' + e.get('kw', ''))) if t in q0)
    best = min(55.0, 20.0 + 10 * k) if k else 0.0
    for i, t in enumerate(terms):
        nt = norm(t)
        if not nt:
            continue
        if nt == lab:
            s = 100.0
        elif len(lab) >= 2 and lab in nt:          # "帮我打开工单" mentions the page name
            s = 70.0 + min(len(lab), 20)
        elif nt in lab:
            s = 60.0 + min(len(nt), 20)
        elif nt in hay:
            s = 40.0 + min(len(nt), 20)
        else:
            g = _grams(nt)
            s = 30.0 * len(g & hg) / len(g) if g else 0.0
        best = max(best, s * 0.9 if i else s)
    return best


def search(q, catalog, synonyms=None, limit=6, min_score=12):
    terms = expand(q, synonyms)
    hits = sorted(((score(terms, e), e) for e in catalog), key=lambda x: -x[0])
    return [dict(e, score=round(s, 1)) for s, e in hits if s >= min_score][:limit]


def menu_path(e):
    return f"{e['group']} › {e['label']}" if e.get('group') else e['label']
