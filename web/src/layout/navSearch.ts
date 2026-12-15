// Fuzzy page search, shared by the command palette (Ctrl+K) and the AI assistant.
// - Synonyms and filler words come from the locale (navSearch.synonyms / navSearch.fillers), so users can say a page the way they
//   think of it ("industry kit" finds "Industry Templates").
// - The assistant sends navCatalog() + the synonym groups with every chat message: its find_page / go_to_page tools then work on the
//   real, permission-filtered menu instead of guessing URLs (backend: smartmom/services/nav_search.py uses the same scoring).
import { $t } from '../i18n';
import { ALL_NAV, MODULE_OF, navAllowed, visibleNavAll } from './nav';

export interface NavEntry { path: string; label: string; group: string; kw: string }

const split = (raw: string, sep: string) => raw.split(sep).map((w) => w.trim().toLowerCase()).filter(Boolean);
/** Synonym groups from the locale: "a|b|c;d|e" → [[a,b,c],[d,e]] */
export const synonymGroups = (): string[][] => split($t('navSearch.synonyms'), ';').map((g) => split(g, '|')).filter((g) => g.length > 1);
const fillers = (): string[] => split($t('navSearch.fillers'), '|').sort((a, b) => b.length - a.length);

const norm = (s: string) => (s || '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '');   // drop spaces / punctuation of any script
function grams(s: string) {
  const n = norm(s), out = new Set<string>();
  for (let i = 0; i < n.length - 1; i++) out.add(n.slice(i, i + 2));
  if (!out.size && n) out.add(n);
  return out;
}

/** The query itself (without filler words) + every word of each synonym group the query touches. */
export function expandQuery(q: string, groups = synonymGroups()): string[] {
  let core = norm(q);
  for (const f of fillers()) core = core.split(norm(f)).join('');
  const terms = core && core !== norm(q) ? [core, norm(q)] : [norm(q)];
  for (const g of groups) if (g.some((w) => norm(q).includes(norm(w)))) terms.push(...g);
  return terms;
}

/** 0..100: exact label > label contains > keywords/group/path contain > shared character pairs. Synonym hits count 90 %. */
export function scoreEntry(terms: string[], e: { label: string; group?: string; kw?: string; path: string }) {
  const lab = norm(e.label), hay = norm(e.label + (e.group || '') + (e.kw || '') + e.path), hg = grams(hay);
  // Reverse direction: the question mentions this page's own keywords ("machining, injection, foundry — where?" → Industry Templates)
  const q0 = norm(terms[0] || '');
  const toks = new Set((e.label + ' ' + (e.kw || '')).toLowerCase().split(/[^\p{L}\p{N}]+/u).map(norm).filter((t) => t.length >= (/[^\x00-\x7f]/.test(t) ? 2 : 3)));
  let k = 0; toks.forEach((t) => { if (q0.includes(t)) k++; });
  let best = k ? Math.min(55, 20 + 10 * k) : 0;
  terms.forEach((t, i) => {
    const nt = norm(t);
    if (!nt) return;
    let s: number;
    if (nt === lab) s = 100;
    else if (lab.length >= 2 && nt.includes(lab)) s = 70 + Math.min(lab.length, 20);   // "open work orders" mentions the page name
    else if (lab.includes(nt)) s = 60 + Math.min(nt.length, 20);
    else if (hay.includes(nt)) s = 40 + Math.min(nt.length, 20);
    else { const g = grams(nt); let k = 0; g.forEach((x) => { if (hg.has(x)) k++; }); s = g.size ? (30 * k) / g.size : 0; }
    best = Math.max(best, i ? s * 0.9 : s);
  });
  return best;
}

export function searchNav<T extends { label: string; group?: string; kw?: string; path: string }>(q: string, items: T[], limit = 8, min = 12): T[] {
  const terms = expandQuery(q);
  return items.map((it) => ({ it, s: scoreEntry(terms, it) })).filter((x) => x.s >= min).sort((a, b) => b.s - a.s).slice(0, limit).map((x) => x.it);
}

/** Pages the current user can actually open (permission + enabled industry-template modules), for the assistant.
 * System menu scheme: every system, group = "System › Group" (layout/nav.ts visibleNavAll). */
export const navCatalog = (): NavEntry[] =>
  visibleNavAll().flatMap((g) => g.items.map((it) => ({ path: it.path, label: it.label, group: g.label, kw: it.kw || '' })));

/** Menus that belong to industry-template modules, also for modules that are not enabled yet ({module: [entry]}), so the assistant can
 *  answer "which menus does template X add" (backend: smartmom/services/assistant_nav.py pack_changes). Permission-filtered. */
export function moduleMenus(): Record<string, NavEntry[]> {
  const out: Record<string, NavEntry[]> = {};
  for (const it of ALL_NAV) {
    const m = it.module || MODULE_OF[it.path];
    if (!m || !navAllowed(it)) continue;
    (out[m] ||= []).push({ path: it.path, label: it.label, group: it.group, kw: '' });
  }
  return out;
}

/** What the assistant needs to answer navigation questions (sent with every chat message and with /api/assistant/nav). */
export const navPayload = () => ({ nav: navCatalog(), nav_synonyms: synonymGroups(), nav_modules: moduleMenus() });
