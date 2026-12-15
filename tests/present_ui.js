// Presentation mode walkthrough, Playwright, pinned to zh-CN (one English check at the end).
// Usage (B machine, against YOUR throwaway instance, never a shared one):
//   MES_URL=http://127.0.0.1:8945 VF_URL=http://127.0.0.1:9 node tests/present_ui.js        SHOTS_DIR = screenshot folder
// Covers: switch on (settings page), keyboard ← → PageUp PageDown, typing guard, spotlight + caption, clicking a key point, the contents
// drawer (jump), persistence after reload, collapse to one line, full route = every menu page (both menu schemes), runtime pick,
// English UI note, switch off from the user menu. Restores the menu scheme and this user's presentation state at the end.
const path = require('path');
const fs = require('fs');
const { chromium } = require(path.join(process.env.APPDATA, 'npm', 'node_modules', 'playwright'));

const BASE = (process.env.MES_URL || '').replace(/\/$/, '');
if (!BASE || /:(8900|8910|8911|8800)(\/|$)/.test(BASE)) { console.log('REFUSING: set MES_URL to your own throwaway instance (got ' + (BASE || 'nothing') + ')'); process.exit(2); }
const OUT = process.env.SHOTS_DIR || path.join(__dirname, '..', 'data', 'ui_shots', 'present');
fs.mkdirSync(OUT, { recursive: true });
const results = [];
const ok = (name, cond, detail = '') => { results.push([name, !!cond]); console.log((cond ? 'PASS ' : 'FAIL ') + name, cond ? '' : String(detail).slice(0, 300)); };
async function api(method, p, body, token) {
  const r = await fetch(BASE + p, { method, headers: { 'Content-Type': 'application/json', 'X-Lang': 'zh-CN', ...(token ? { Authorization: 'Bearer ' + token } : {}) }, body: body ? JSON.stringify(body) : undefined });
  return { status: r.status, j: await r.json().catch(() => ({})) };
}

(async () => {
  const tok = (await api('POST', '/api/login', { username: 'admin', password: 'honey123' })).j.token;
  const scheme0 = (await api('GET', '/api/sysadmin/nav_scheme', null, tok)).j.scheme || 'domain';
  const state0 = (await api('GET', '/api/present/state', null, tok)).j;
  await api('PUT', '/api/sysadmin/nav_scheme', { scheme: 'system' }, tok);
  await api('PUT', '/api/present/state', { enabled: false, route: 'main', steps: { main: '', full: '' }, prefs: { collapsed: false, scale: 1 } }, tok);
  const browser = await chromium.launch({ executablePath: 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe', args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'] });
  const ctx = await browser.newContext({ viewport: { width: 1600, height: 960 }, locale: 'zh-CN' });
  await ctx.addInitScript(([tk]) => {
    if (window.top !== window) return;
    localStorage.setItem('mes_token', tk); if (!localStorage.getItem('hm_lang')) localStorage.setItem('hm_lang', 'zh-CN');
    localStorage.setItem('mes_assist_open', '0'); localStorage.setItem('hm_welcomed:admin', '1');
  }, [tok]);
  const page = await ctx.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  const shot = (n) => page.screenshot({ path: path.join(OUT, n + '.png') });
  const panel = '[data-test=present-panel]';
  const stepId = () => page.getAttribute(panel, 'data-step-id');
  const stepNo = async () => +(await page.getAttribute(panel, 'data-step'));
  const settle = async () => { await page.waitForTimeout(300); await page.waitForFunction(() => document.querySelector('[data-test=tour-overlay]')?.getAttribute('data-busy') === '0', null, { timeout: 15000 }).catch(() => {}); await page.waitForTimeout(500); };
  const key = async (k) => { await page.keyboard.press(k); await settle(); };
  try {
    // 1. Settings page: off by default, both routes described, switch on
    await page.goto(BASE + '/system/present');
    await page.waitForSelector('[data-test=present-switch]');
    await page.waitForSelector('[data-test=present-chapters] li');
    ok('settings page: off by default, no panel', (await page.locator(panel).count()) === 0);
    const chapters = await page.locator('[data-test=present-chapters] li').count();
    ok('settings page lists the chapters of the main route', chapters >= 8, chapters);
    await shot('01-settings');
    await page.click('[data-test=present-switch]');
    await page.waitForSelector(panel);
    await page.waitForFunction(() => document.querySelector('[data-test=present-panel]')?.getAttribute('data-step') === '0', null, { timeout: 20000 });
    await settle();
    ok('switching on shows the presenter panel at step 1 of the main route', (await page.getAttribute(panel, 'data-route')) === 'main' && (await stepId()) === 'open-hello');
    ok('switch is stored on the server', (await api('GET', '/api/present/state', null, tok)).j.enabled === true);
    const count = await page.textContent('[data-test=present-count]');
    ok('progress "第 1 / N 步" with 60-80 steps', /第 1 \/ (\d+) 步/.test(count) && +count.match(/\/ (\d+)/)[1] >= 60 && +count.match(/\/ (\d+)/)[1] <= 80, count);
    await shot('02-panel-start');

    // 2. Keyboard / clicker: → PageDown ← PageUp
    await key('ArrowRight');
    ok('→ goes to the next step', (await stepNo()) === 1);
    await key('PageDown');
    ok('PageDown goes to the next step and opens its page', (await stepNo()) === 2 && new URL(page.url()).pathname === '/e/work_order', page.url());
    await key('ArrowLeft');
    ok('← goes back', (await stepNo()) === 1);
    await key('PageUp');
    ok('PageUp goes back', (await stepNo()) === 0);
    // typing guard: keys in an input don't turn pages
    await page.click('[data-test=nav-search]');
    await page.keyboard.press('ArrowRight');
    await page.keyboard.press('PageDown');
    await page.waitForTimeout(500);
    ok('keys typed in an input do not turn pages', (await stepNo()) === 0);
    await page.keyboard.press('Escape');
    await page.click('[data-test=present-title]');

    // 3. Spotlight + caption, points one after another, clicking a point
    await page.click('[data-test=present-next]'); await settle();
    await page.click('[data-test=present-next]'); await settle();
    ok('Next button opens the work order page (step open-page)', (await stepId()) === 'open-page' && new URL(page.url()).pathname === '/e/work_order');
    await page.waitForSelector('[data-test=tour-spot]', { timeout: 8000 }).catch(() => {});
    ok('spotlight and caption are visible', (await page.locator('[data-test=tour-spot]').isVisible()) && (await page.locator('[data-test=tour-caption]').isVisible()));
    const cap0 = await page.textContent('[data-test=tour-caption]');
    await page.waitForFunction(() => +(document.querySelector('[data-test=tour-overlay]')?.getAttribute('data-spot') || 0) >= 1, null, { timeout: 15000 }).catch(() => {});
    ok('the spotlight moves on to the next part by itself', +(await page.getAttribute('[data-test=tour-overlay]', 'data-spot')) >= 1 && (await page.textContent('[data-test=tour-caption]')) !== cap0);
    await shot('03-spotlight');
    await page.click('[data-test=present-point-3]');
    await page.waitForTimeout(1500);
    ok('clicking a key point spotlights it (opens the record detail for "buttons")', (await page.getAttribute('[data-test=tour-overlay]', 'data-spot')) === '3'
      && (await page.locator('.el-drawer [data-tour=ent-actions]').isVisible()));
    await shot('04-point-detail');

    // 4. Contents drawer: jump to the production chapter (runtime pick of a record)
    await page.click('[data-test=present-outline]');
    await page.waitForSelector('[data-test=present-ol-list] a');
    await page.waitForTimeout(800);
    await shot('05-outline');
    const target = await page.evaluate(() => (window).__hmTour.tour.def.steps.findIndex((s) => s.id === 'prod-prep'));
    await page.click(`[data-test=present-ol-${target}-2]`);
    await settle();
    ok('outline jumps to "工单产前准备项确认"', (await stepId()) === 'prod-prep' && new URL(page.url()).pathname === '/e/bp_wo_prep', page.url());
    const picked = new URL(page.url()).searchParams.get('id');
    const note = await page.locator('[data-test=present-note]').count();
    ok('runtime pick opens the first matching record (or explains why there is none)', !!picked || note === 1, page.url());
    await shot('06-prod-prep');

    // 5. Persistence: reload continues at the same step (per user and route, on the server)
    await page.waitForTimeout(1200);
    const srv = (await api('GET', '/api/present/state', null, tok)).j;
    ok('current step stored on the server per route', srv.steps?.main === 'prod-prep', JSON.stringify(srv));
    await page.reload();
    await page.waitForSelector(panel);
    await page.waitForFunction(() => document.querySelector('[data-test=present-panel]')?.getAttribute('data-step-id') === 'prod-prep', null, { timeout: 20000 }).catch(() => {});
    ok('after a reload the presentation continues at the same step', (await stepId()) === 'prod-prep');

    // 6. Collapse to one line, keys still work, expand again
    await page.click('[data-test=present-collapse]');
    await page.waitForTimeout(400);
    const h = (await page.locator(panel).boundingBox()).height;
    ok('collapsed panel is one line', h < 64, h);
    await shot('07-collapsed');
    await key('ArrowRight');
    ok('keys work while collapsed', (await stepId()) === 'prod-start');
    await page.click('[data-test=present-collapse]');
    await page.waitForTimeout(300);
    ok('collapse state is stored', (await api('GET', '/api/present/state', null, tok)).j.prefs?.collapsed === false);

    // 7. AI chapter: the dock opens; AI is off -> the panel reminds to switch it on
    await page.evaluate(() => (window).__hmTour.go((window).__hmTour.tour.def.steps.findIndex((s) => s.id === 'ai-dock')));
    await settle();
    ok('AI step opens the assistant panel and reminds to switch AI on', (await page.locator('[data-test=assistant-panel]').isVisible()) && (await page.locator('[data-test=present-ai-note]').isVisible()));
    await shot('08-ai');

    // 8. Full route covers every page of the menu (by system)
    await page.click('[data-test=present-outline]');
    await page.waitForSelector('[data-test=present-ol-route]');
    await page.locator('[data-test=present-ol-route] .el-segmented__item').nth(1).click();
    await page.waitForTimeout(900);
    await shot('09-outline-full');
    await page.locator('[data-test=present-ol-list] a.l3').nth(3).click();
    await settle();
    ok('outline switches to the full route', (await page.getAttribute(panel, 'data-route')) === 'full');
    const cover = async () => page.evaluate(() => {
      const P = (window).__hmPresent, g = P.buildRoute('full'), pages = new Set(g.steps.filter((s) => s.page).map((s) => s.route));
      const menu = P.menuPaths();
      return { n: g.steps.length, pages: pages.size, menu: menu.length, missing: menu.filter((p) => !pages.has(p)).slice(0, 5) };
    });
    let cv = await cover();
    ok('full route (by system): a page step for every menu page', cv.missing.length === 0 && cv.pages >= 600 && cv.n > cv.pages, JSON.stringify(cv));
    await shot('10-full-page');
    const pts = await page.locator('[data-test=present-points] li').allTextContents();
    ok('a full-route page step reads its location, columns and states from the running system', pts.some((t) => t.includes('位置')) && pts.some((t) => t.includes('列')), pts.join(' | '));
    // by domain
    await api('PUT', '/api/sysadmin/nav_scheme', { scheme: 'domain' }, tok);
    await page.reload();
    await page.waitForSelector(panel);
    await page.waitForTimeout(2500);
    cv = await cover();
    ok('full route (by domain): a page step for every menu page', cv.missing.length === 0 && cv.pages >= 600, JSON.stringify(cv));
    await shot('11-full-domain');
    await api('PUT', '/api/sysadmin/nav_scheme', { scheme: 'system' }, tok);

    // 9. English UI: chrome translated, one-line note that the narration is Chinese
    await page.evaluate(() => localStorage.setItem('hm_lang', 'en'));
    await page.reload();
    await page.waitForSelector('[data-test=present-zh-only]', { timeout: 20000 }).catch(() => {});
    ok('English UI: "Step n / N" and the Chinese-narration note', /Step \d+ \/ \d+/.test(await page.textContent('[data-test=present-count]')) && (await page.locator('[data-test=present-zh-only]').isVisible()));
    await shot('12-english');
    await page.evaluate(() => localStorage.setItem('hm_lang', 'zh-CN'));
    await page.reload();
    await page.waitForSelector(panel);

    // 10. Switch off from the user menu
    await page.click('[data-test=user-menu]');
    await page.click('[data-test=menu-present]');
    await page.waitForTimeout(800);
    ok('user menu switches the presentation off', (await page.locator(panel).count()) === 0 && (await api('GET', '/api/present/state', null, tok)).j.enabled === false);
    ok('no page errors', errors.length === 0, errors.slice(0, 3).join(' | '));
  } catch (e) {
    ok('walkthrough ran to the end', false, e.stack || e);
    await shot('99-error').catch(() => {});
  } finally {
    await api('PUT', '/api/sysadmin/nav_scheme', { scheme: scheme0 }, tok);
    await api('PUT', '/api/present/state', { enabled: !!state0.enabled, route: state0.route || 'main', steps: { main: state0.steps?.main || '', full: state0.steps?.full || '' },
      prefs: { collapsed: !!state0.prefs?.collapsed, scale: state0.prefs?.scale || 1 } }, tok);
    await browser.close();
  }
  const pass = results.filter((r) => r[1]).length;
  console.log(`${pass}/${results.length} presentation-mode UI checks passed; screenshots in ${OUT}`);
  process.exit(pass === results.length ? 0 : 1);
})();
