// Presentation mode ("Step mode"). Switched on under System › Interface Settings › Presentation Mode or from the
// user menu (per user, stored on the server: /api/present/state). A presenter panel docked at the bottom (PresentPanel.vue) walks
// through the system one step at a time; each step opens its page and spotlights the parts it talks about, one after another.
//
// Two routes, both run on the guided-tour engine (../engine.ts, Guide kind 'present'):
//   main  hand-written chapters (smartmom/present/narration.json → routes.main); a step can pick its record at run time (pick:
//         first matching record through /api/e/<entity>, e.g. a work order in production) and says so when there is none;
//   full  every page of the current menu scheme in menu order (system → group → page, or group → section → page by domain),
//         with a short intro per system / group; narration = smartmom/present/pages.json (what it does / key points) plus live facts
//         from /api/meta (columns, states, buttons) in the current wording, so it always matches the running system. Pages added later
//         (other packages) get a generic step automatically.
// Narration is Chinese only (it comes from the server); the panel chrome is translated.
import { reactive, watch } from 'vue';
import { ent, get, put, session } from '../../api';
import { implState } from '../../impl/state';
import { bySystem, findNav, findSys, navState, pinnedNav, systemGroups, visibleNav, visibleSystems, type NavItem } from '../../layout/nav';
import { worded } from '../../layout/docWording';
import { addGuideSource, ensureOverlay, go, next, prev, spotTo, startGuide, stopTour, tour, type Guide, type GuidePoint, type GuideStep } from '../engine';
import { guideForPath } from '../guides';

export type RouteKey = 'main' | 'full';
export const ROUTES: RouteKey[] = ['main', 'full'];
/** One outline row: level 1 = chapter / system, level 2 = group, level 3 = page (index = step index). */
export interface OutlineRow { i: number; level: number; title: string; id: string }

export const pres = reactive({
  ready: false, enabled: false, route: 'main' as RouteKey, steps: {} as Record<string, string>,
  prefs: { collapsed: false, scale: 1 } as { collapsed: boolean; scale: number },
  content: null as any, outline: false, error: '',
  /** steps per route as last built (the panel and the settings page show the counts) */
  counts: { main: 0, full: 0 } as Record<RouteKey, number>,
});

// ───────────────────────── content & state (server) ─────────────────────────
let contentP: Promise<any> | null = null;
export function loadContent() {
  if (!contentP) contentP = get('/api/present/content', true).then((c) => { pres.content = c; return c; }).catch((e) => { contentP = null; pres.error = String(e?.message || e); throw e; });
  return contentP;
}
export async function loadState() {
  const st = await get('/api/present/state', true).catch(() => null);
  if (st) Object.assign(pres, { enabled: !!st.enabled, route: st.route === 'full' ? 'full' : 'main', steps: st.steps || {},
    prefs: { collapsed: !!st.prefs?.collapsed, scale: Number(st.prefs?.scale) || 1 } });
  pres.ready = true;
  return st;
}
const save = (body: any) => put('/api/present/state', body).catch(() => { /* keep going offline */ });

// ───────────────────────── helpers ─────────────────────────
const fill = (s: string, v: Record<string, any>) => String(s || '').replace(/\{(\w+)\}/g, (m, k) => (v[k] === undefined || v[k] === null ? m : String(v[k])));
const sel = (s: string) => ({ sel: s });
/** Every presentation step starts from a clean page: close a detail drawer / dialog left open by the previous step (or by the presenter). */
const CLOSE = { sel: '.el-drawer__close-btn, .el-dialog__headerbtn', if: '.el-drawer, .el-overlay-dialog' };
const withClose = (c: any) => [CLOSE, ...(c ? (Array.isArray(c) ? c : [c]) : [])];
/** Targets in narration.json: "CSS selector" | { tour } | { sel } | an array of those (first visible wins). */
function tgt(t: any): any {
  if (!t) return undefined;
  if (Array.isArray(t)) return t.map(tgt);
  return typeof t === 'string' ? sel(t) : t;
}
const pathOnly = (p: string) => String(p || '').split('?')[0];
/** Where a page sits in the current menu scheme: "System › Group › Page" (by system) or "Group › Page" (by domain). */
export function locOf(path: string): string {
  if (!path) return '';
  if (pathOnly(path) === '/') return pinnedNav()[0]?.label || '/';
  if (bySystem()) {
    const s = findSys(path);
    if (s) return [s.sysLabel, s.groupLabel, s.label].filter(Boolean).join(' › ');
  }
  const n: any = findNav(path);
  return n ? [n.group, n.label].filter(Boolean).join(' › ') : '';
}
/** The page a step is on (its own route, else the nearest previous one). */
export function stepRoute(g: Guide | null, i: number): string {
  for (let k = i; g && k >= 0; k--) if (g.steps[k]?.route) return g.steps[k].route!;
  return '';
}
/** Narration with {loc} / {label} filled for the current scheme. */
export function sayOf(s: GuideStep | null): string {
  if (!s) return '';
  const r = s._route || stepRoute(tour.def, tour.i);
  return fill(s.do, { loc: locOf(r) || '—', label: (bySystem() ? findSys(r)?.label : (findNav(r) as any)?.label) || s.title });
}

// ───────────────────────── main route (hand-written) ─────────────────────────
async function pick(p: any, base: string) {
  const none = { route: base || undefined, note: p.none || '' };
  if (!p?.entity) return none;
  for (const where of (p.where?.length ? p.where : [{}])) {
    const qs = new URLSearchParams({ size: '1', page: '1' });
    for (const [k, v] of Object.entries(where || {})) qs.set('f_' + k, String(v));
    const r = await get(`/api/e/${p.entity}?${qs}`, true).catch(() => null);
    const row = r?.items?.[0];
    if (row) return { route: fill(p.to || `/e/${p.entity}?id={id}`, row), note: p.found ? fill(p.found, row) : '' };
  }
  return none;
}
function mainGuide(c: any): Guide {
  const R = c.routes.main, steps: GuideStep[] = [];
  for (const ch of R.chapters || []) for (const st of ch.steps || []) {
    const s: GuideStep = { id: st.id, title: st.title, do: st.say || '', route: st.route, target: tgt(st.target), click: withClose(st.click),
      points: (st.points || []).map((p: any): GuidePoint => (typeof p === 'string' ? { text: p } : { text: p.text, target: tgt(p.target), click: p.click })),
      ol: [ch.title], chapter: ch.title, ai: !!st.ai };
    if (st.pick) s.resolve = async () => { const r = await pick(st.pick, st.route); s._route = r.route || st.route; return r; };
    steps.push(s);
  }
  return { key: 'present:main', kind: 'present', title: R.title, desc: R.desc || '', steps, outro: R.outro };
}

// ───────────────────────── full route (generated from the menu + /api/meta) ─────────────────────────
const SIDE_ITEM = (path: string) => [sel(`[data-test=side-nav] a.item[data-path="${path}"]`), sel('[data-test=side-nav] a.item.active'), sel('[data-test=side-nav]')];
const HEAD = [{ tour: 'page-head' }, sel('.hm-main .page-head'), sel('.hm-main h2')];
const MAIN = sel('#hm-main');
const LIST_SEP = '\u3001';          // the Chinese enumeration comma: the narration is Chinese whatever the UI language
const join = (xs: string[], n = 8) => xs.filter(Boolean).slice(0, n).join(LIST_SEP) + (xs.length > n ? ' …' : '');

/** Live facts of an entity page in at most 4 points: toolbar (+ filters), tabs, list (+ states), detail buttons (+ child tables). */
function entityPoints(T: any, name: string): GuidePoint[] {
  const e = worded(ent(name));
  if (!e) return [];
  const pts: GuidePoint[] = [], f = (e.fields || []);
  const enums = f.filter((x: any) => x.t === 'enum' && !x.cf).map((x: any) => x.label).slice(0, 3);
  const filters = enums.length ? fill(T.filters, { list: join(enums) }) : '';
  if (e.internal) pts.push({ text: T.internal + filters, target: HEAD });
  else pts.push({ text: (bySystem() ? T.toolbar_sys : T.toolbar_dom) + filters, target: { tour: 'ent-toolbar' } });
  if ((e.tabs || []).length > 1) pts.push({ text: fill(T.tabs, { list: join(e.tabs.map((t: any) => t.label)) }), target: sel('[data-test=ent-tabs]') });
  const cols = f.filter((x: any) => x.list !== false && x.name !== 'password_hash').map((x: any) => x.label);
  const stf = f.find((x: any) => x.name === (e.lifecycle?.field || 'status') && x.enum);
  pts.push({ text: fill(T.columns, { list: join(cols, 6), n: cols.length }) + (stf ? fill(T.states, { list: Object.values(stf.enum).join(' → ') }) : ''),
    target: { tour: 'ent-table' } });
  const acts = Object.values(e.actions || {}) as string[];
  const kids = (e.children || []).map((c: any) => ent(c[0])?.label).filter(Boolean);
  if (acts.length || kids.length) pts.push({ text: [acts.length ? fill(T.actions, { list: join(acts, 8) }) : '', kids.length ? fill(T.children, { list: join(kids, 4) }) : ''].filter(Boolean).join('').replace(/^\uff1b/, ''),
    target: [{ sel: '.el-drawer [data-tour=ent-actions]' }, { tour: 'ent-table' }],
    click: { sel: '.hm-main .el-table__body tr.el-table__row td:not(.el-table-column--selection)', unless: '.el-drawer [data-tour=ent-actions]' } });
  return pts;
}
function pagePoints(T: any, it: NavItem, loc: string): GuidePoint[] {
  const pts: GuidePoint[] = [{ text: fill(T.where, { loc }), target: SIDE_ITEM(it.path) }];
  const d = pres.content?.pages?.[it.path];
  if (d?.more) pts.push({ text: fill(T.more, { more: d.more }), target: HEAD });
  const m = pathOnly(it.path).match(/^\/e\/(\w+)$/);
  if (m && ent(m[1])) pts.push(...entityPoints(T, m[1]));
  else {
    // A page with its own guided tour: its parts become the points (reuse of guides.ts)
    const g = guideForPath(it.path);
    for (const st of (g && g.key !== 'entity' ? g.steps.slice(1) : []).slice(0, 4)) pts.push({ text: st.title, target: st.target });
    if (pts.length < 3) pts.push({ text: T.main_area, target: [...HEAD, MAIN] });
  }
  return pts.slice(0, 6);
}
function pageStep(T: any, it: NavItem, loc: string, ol: string[], ids: Set<string>): GuideStep {
  const d = pres.content?.pages?.[it.path] || pres.content?.pages?.[pathOnly(it.path)];
  let id = 'p:' + it.path;
  for (let k = 2; ids.has(id); k++) id = `p:${it.path}#${k}`;
  ids.add(id);
  return { id, title: it.label, do: d?.do ? fill(T.say, { label: it.label, loc, do: d.do }) : fill(T.generic, { label: it.label, loc }),
    route: it.path, _route: it.path, points: pagePoints(T, it, loc), ol, page: true, lv: 3, click: withClose(null) };
}
function groupPoints(F: any, key: string, label: string, items: NavItem[]): GuidePoint[] {
  return [{ text: fill(F.group.point, { group: label }), target: [sel(`[data-test=side-nav] [data-grp="${key}"]`), sel('[data-test=side-nav]')] },
    { text: fill(F.group.point2, { list: join(items.map((x) => x.label), 10) }) }, { text: F.group.point3 }];
}
function fullGuide(c: any): Guide {
  const F = c.routes.full, T = F.page, steps: GuideStep[] = [], ids = new Set<string>();
  steps.push({ id: 'start', title: F.start.title, do: F.start.say, route: '/', target: bySystem() ? sel('[data-test=home-systems]') : sel('[data-test=side-nav]'),
    points: (F.start.points || []).map((t: string) => ({ text: t })), ol: [F.start.title], lv: 1 });
  if (bySystem()) {
    const pin = pinnedNav()[0];          // the home page sits above every system's menu
    if (pin) steps.push(pageStep(T, pin, pin.label, [F.start.title], ids));
    for (const s of visibleSystems()) {
      const gs = systemGroups(s.key), n = gs.reduce((a, g) => a + g.items.length, 0);
      steps.push({ id: 's:' + s.key, title: fill(F.system.title, { sys: s.label }), do: fill(F.system.say, { sys: s.label, desc: s.desc || '', groups: gs.length, pages: n, list: join(gs.map((g) => g.label), 12) }),
        route: '/', target: [sel(`[data-test=home-systems] [data-sys="${s.key}"]`), sel('[data-test=home-systems]')],
        points: [{ text: fill(F.system.point, { sys: s.label }), target: [sel(`[data-test=home-systems] [data-sys="${s.key}"]`), sel('[data-test=sys-switcher]')] },
          { text: fill(F.system.point2, { list: join(gs.map((g) => g.label), 12) }) }, { text: fill(F.system.point3, { pages: n }) }], ol: [s.label], sys: s.key, lv: 1, ot: s.label });
      for (const g of gs) {
        steps.push({ id: `g:${s.key}:${g.key}`, title: fill(F.group.title, { sys: s.label, group: g.label }),
          do: fill(F.group.say, { sys: s.label, group: g.label, pages: g.items.length, list: join(g.items.map((x) => x.label), 10) }),
          route: g.items[0]?.path, points: groupPoints(F, g.key, g.label, g.items), ol: [s.label, g.label], lv: 2, ot: g.label });
        for (const it of g.items) steps.push(pageStep(T, it, [s.label, g.label, it.label].join(' › '), [s.label, g.label], ids));
      }
    }
  } else {
    for (const g of visibleNav()) {
      const secs = [...new Set(g.items.map((x) => x.section || ''))].filter(Boolean);
      steps.push({ id: 'g:' + g.key, title: fill(F.domain_group.title, { group: g.label }),
        do: fill(F.domain_group.say, { group: g.label, pages: g.items.length, sections: secs.length ? fill(F.domain_group.sections, { list: join(secs, 12) }) : '' }),
        route: g.items[0]?.path, points: groupPoints(F, g.key, g.label, g.items), ol: [g.label], lv: 1, ot: g.label });
      let sec = '';
      for (const it of g.items) {
        if ((it.section || '') !== sec) {
          sec = it.section || '';
          const inSec = g.items.filter((x) => (x.section || '') === sec);
          if (sec) steps.push({ id: `sec:${g.key}:${sec}`, title: fill(F.group.title, { sys: g.label, group: sec }),
            do: fill(F.group.say, { sys: g.label, group: sec, pages: inSec.length, list: join(inSec.map((x) => x.label), 10) }), route: it.path,
            points: groupPoints(F, g.key, sec, inSec), ol: [g.label, sec], lv: 2, ot: sec });
        }
        steps.push(pageStep(T, it, [g.label, it.label].join(' › '), [g.label, sec || g.label], ids));
      }
    }
  }
  steps.push({ id: 'end', title: F.end.title, do: F.end.say, route: '/', points: (F.end.points || []).map((t: string) => ({ text: t })), ol: [F.end.title], lv: 1 });
  return { key: 'present:full', kind: 'present', title: F.title, desc: F.desc || '', steps, outro: F.end.say };
}

const guides: Partial<Record<RouteKey, Guide>> = {};
addGuideSource(() => Object.values(guides) as Guide[]);
/** The route as last built (built now if it wasn't yet). */
export const routeGuide = (r: RouteKey) => guides[r] || buildRoute(r);
export function buildRoute(r: RouteKey): Guide | null {
  const c = pres.content;
  if (!c?.routes) return null;
  const g = r === 'main' ? mainGuide(c) : fullGuide(c);
  guides[r] = g;
  pres.counts[r] = g.steps.length;
  return g;
}
/** Outline of a route for the "Contents" drawer. Main: chapter (level 1) → step (2). Full: system / domain group (1) → group / section (2) → page (3). */
export function outline(r: RouteKey, fresh = false): OutlineRow[] {
  const g = fresh ? buildRoute(r) : routeGuide(r);
  if (!g) return [];
  const out: OutlineRow[] = [];
  let ch = '';
  g.steps.forEach((s, i) => {
    if (r === 'main') {
      if (s.chapter !== ch) { ch = s.chapter; out.push({ i, level: 1, title: ch, id: 'ch:' + i }); }
      out.push({ i, level: 2, title: s.title, id: s.id });
    } else out.push({ i, level: s.lv || 3, title: s.ot || s.title, id: s.id });
  });
  return out;
}

// ───────────────────────── start / stop / move ─────────────────────────
const indexOf = (g: Guide, id?: string) => Math.max(0, g.steps.findIndex((s) => s.id === id));
/** Start (or restart) a route at a step id (default: where this user stopped last time). */
export async function startRoute(r: RouteKey = pres.route, at?: string | number) {
  try { await loadContent(); } catch { return false; }
  await waitMeta();
  const g = buildRoute(r);
  if (!g) return false;
  pres.route = r;
  const i = typeof at === 'number' ? at : indexOf(g, at ?? pres.steps[r]);
  ensureOverlay();
  startGuide(g.key, Math.min(i, g.steps.length - 1));
  return true;
}
async function waitMeta() { for (let k = 0; k < 50 && !session.meta; k++) await new Promise((res) => setTimeout(res, 100)); }
export async function setEnabled(on: boolean, start = true) {
  pres.enabled = on;
  await save({ enabled: on });
  if (on && start) await startRoute(pres.route);
  else if (tour.def?.kind === 'present') stopTour();
}
export async function switchRoute(r: RouteKey, at?: string | number) {
  pres.route = r;
  save({ route: r });
  if (pres.enabled) await startRoute(r, at);
}
/** Jump to step i of a route (from the outline). */
export async function jump(r: RouteKey, i: number) {
  if (r !== pres.route || tour.def?.key !== 'present:' + r) await switchRoute(r, i);
  else go(i);
}
export function nextStep() { if (tour.def?.kind === 'present') next(); }
export function prevStep() { if (tour.def?.kind === 'present' && tour.i > 0) prev(); }
export function restart() { if (tour.def?.kind === 'present') go(0); }
export function pickPoint(k: number) { tour.spotHold = true; spotTo(k); }
export function setPrefs(p: Partial<{ collapsed: boolean; scale: number }>) { Object.assign(pres.prefs, p); save({ prefs: p }); }
export async function resetProgress() {
  pres.steps = {};
  await save({ steps: { main: '', full: '' } });
  if (tour.def?.kind === 'present') go(0);
}

// Remember the step per user and route (debounced), so a reload or the next session continues there
let saveT: any = null;
watch(() => [tour.def?.key, tour.i], () => {
  const k = String(tour.def?.key || '');
  if (!k.startsWith('present:') || tour.finished) return;
  const r = k.slice(8) as RouteKey, id = tour.def.steps[tour.i]?.id;
  if (!id || pres.steps[r] === id) return;
  pres.steps[r] = id;
  clearTimeout(saveT);
  saveT = setTimeout(() => save({ steps: { [r]: id } }), 600);
});
// The full route follows the menu: rebuild it (keeping the current step) when the scheme or the applied kits change
watch(() => [navState.scheme, implState.packs, implState.modules, session.meta], () => {
  if (tour.def?.key !== 'present:full' || !pres.content) return;
  const id = tour.def.steps[tour.i]?.id, g = buildRoute('full');
  if (!g) return;
  tour.def = g;
  const i = g.steps.findIndex((s) => s.id === id);
  if (i >= 0) tour.i = i; else go(0);
});

// ───────────────────────── presentation clicker / keyboard ─────────────────────────
// → / PageDown = next step, ← / PageUp = previous step. Ignored while typing (inputs, editors, selects) and for arrows on
// widgets that use them (tabs, radios, menus, sliders); PageUp / PageDown still work there (clickers send those).
const TYPING = 'input, textarea, select, [contenteditable=""], [contenteditable="true"], [role=textbox], [role=combobox], [role=spinbutton], .el-select, .el-cascader, .el-date-editor, .el-input-number, .el-autocomplete';
const ARROWS = '[role=tab], [role=radio], [role=menuitem], [role=option], [role=listbox], [role=slider], [role=tree], [role=treeitem], .el-slider, .el-segmented';
export function onPresentKey(e: KeyboardEvent) {
  if (!pres.enabled || tour.def?.kind !== 'present' || e.defaultPrevented || e.ctrlKey || e.altKey || e.metaKey || e.shiftKey) return;
  const fwd = e.key === 'ArrowRight' || e.key === 'PageDown', back = e.key === 'ArrowLeft' || e.key === 'PageUp';
  if (!fwd && !back) return;
  const el = (e.target instanceof Element ? e.target : null) || document.activeElement;
  if (el && (el.closest(TYPING) || (e.key.startsWith('Arrow') && el.closest(ARROWS)))) return;
  e.preventDefault();
  if (fwd) nextStep(); else prevStep();
}

/** After sign-in: read this user's state; resume the presentation when it is on. */
export async function initPresent() {
  const st = await loadState();
  if (st?.enabled) await startRoute(pres.route);
}

/** Every page of the current menu (for tests: the full route must have a page step for each). */
export function menuPaths(): string[] {
  if (bySystem()) return [...pinnedNav().map((i) => i.path), ...visibleSystems().flatMap((s) => systemGroups(s.key).flatMap((g) => g.items.map((i) => i.path)))];
  return visibleNav().flatMap((g) => g.items.map((i) => i.path));
}

(window as any).__hmPresent = { pres, startRoute, setEnabled, switchRoute, jump, outline, buildRoute, nextStep, prevStep, locOf, menuPaths };
