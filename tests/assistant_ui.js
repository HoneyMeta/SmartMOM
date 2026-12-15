// Assistant + AI settings UI walk-through (C1, Playwright, zh-CN): node tests/assistant_ui.js
//   MES_URL (default http://127.0.0.1:8900 — point it at a throwaway instance); screenshots in SHOTS_DIR (default data/ui_shots/assistant).
// Checks: AI off → the dock still answers "where is X" from the menu (page chips, no console errors); the admin turns AI on from the
// dock title bar; with no model configured the chat answers offline and says why; attaching a file shows a ready chip;
// System → AI Features shows today's usage, the daily limit, three feature groups and the background warning.
// Restores the original AI switches at the end.
const path = require('path');
const fs = require('fs');
const { chromium } = require(path.join(process.env.APPDATA, 'npm', 'node_modules', 'playwright'));

const BASE = (process.env.MES_URL || 'http://127.0.0.1:8900').replace(/\/$/, '');
const OUT = process.env.SHOTS_DIR || path.join(__dirname, '..', 'data', 'ui_shots', 'assistant');
fs.mkdirSync(OUT, { recursive: true });
const results = [];
const ok = (name, cond, detail = '') => { results.push([name, !!cond]); console.log((cond ? 'PASS ' : 'FAIL ') + name, cond ? '' : String(detail).slice(0, 300)); };
async function api(method, p, body, token) {
  const r = await fetch(BASE + p, { method, headers: { 'Content-Type': 'application/json', 'X-Lang': 'zh-CN', ...(token ? { Authorization: 'Bearer ' + token } : {}) }, body: body ? JSON.stringify(body) : undefined });
  return r.json();
}

(async () => {
  const tok = (await api('POST', '/api/login', { username: 'admin', password: 'honey123' })).token;
  const SW0 = await api('GET', '/api/ai/switches', null, tok);
  await api('PUT', '/api/ai/switches', { global: false }, tok);
  const browser = await chromium.launch({ executablePath: 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe', args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'] });
  const errors = [];
  try {
    const ctx = await browser.newContext({ viewport: { width: 1600, height: 960 }, locale: 'zh-CN' });
    await ctx.addInitScript((t) => {
      if (!sessionStorage.getItem('init')) {
        sessionStorage.setItem('init', '1'); localStorage.setItem('mes_token', t); localStorage.setItem('hm_lang', 'zh-CN'); localStorage.setItem('mes_assist_open', '1');
        localStorage.removeItem('mes_assist_thread');
      }
    }, tok);
    const page = await ctx.newPage();
    page.on('pageerror', (e) => errors.push(String(e)));
    page.on('console', (m) => { if (m.type() === 'error' && !/403|Failed to load resource/.test(m.text())) errors.push(m.text()); });
    await page.goto(BASE + '/', { waitUntil: 'networkidle' });
    await page.waitForSelector('[data-test=assistant-panel]', { timeout: 30000 });

    // AI off: navigation answered from the menu
    ok('AI off: off bar shown, input still there', await page.isVisible('[data-test=dock-off]') && await page.isVisible('[data-test=assistant-input]'));
    await page.fill('[data-test=assistant-input]', '行业模板在哪个菜单');
    await page.keyboard.press('Enter');
    await page.waitForSelector('[data-test=dock-pages] a', { timeout: 20000 });
    const chip = await page.textContent('[data-test=dock-pages] a');
    ok('AI off: answer with a menu chip for 行业模板', /行业模板/.test(chip || ''), chip);
    const txt = await page.textContent('[data-test=assistant-panel] .msgs');
    ok('AI off: says AI is off', /AI 总开关没有打开/.test(txt || ''), (txt || '').slice(-200));
    await page.screenshot({ path: path.join(OUT, '01-dock-ai-off.png') });
    await page.click('[data-test=dock-pages] a');
    await page.waitForURL(/\/impl\/packs/, { timeout: 15000 }).catch(() => {});
    ok('menu chip opens the page', /\/impl\/packs/.test(page.url()), page.url());

    // admin turns AI on from the dock
    await page.click('[data-test=dock-ai-on]');
    await page.waitForFunction(() => !document.querySelector('[data-test=dock-off]'), null, { timeout: 15000 });
    const sw = await api('GET', '/api/ai/switches', null, tok);
    ok('dock button turned the master switch on', sw.global === true, sw.global);
    ok('dock shows the attach button when AI is on', await page.isVisible('[data-test=dock-attach]'));

    // no model configured on this instance → offline answer with the reason
    if (!sw.llm_configured) {
      await page.fill('[data-test=assistant-input]', '帮我写一首诗');
      await page.keyboard.press('Enter');
      await page.waitForSelector('[data-test=dock-suggest] a', { timeout: 30000 });
      const t2 = await page.textContent('[data-test=assistant-panel] .msgs');
      ok('no model: says it is not configured + suggestions', /没有配置大模型/.test(t2 || ''), (t2 || '').slice(-300));
    }
    // attach a file
    const csv = path.join(OUT, '物料.csv');
    fs.writeFileSync(csv, '料号,品名,单位\nM-UI-1,测试物料,件\n');
    await page.setInputFiles('[data-test=dock-file-input]', csv);
    await page.waitForSelector('[data-test=dock-uploads] .fchip.ready', { timeout: 20000 });
    ok('attachment uploaded (ready chip)', await page.isVisible('[data-test=dock-uploads] .fchip.ready'));
    await page.screenshot({ path: path.join(OUT, '02-dock-attachment.png') });

    // settings page
    await page.goto(BASE + '/system/ai', { waitUntil: 'networkidle' });
    await page.waitForSelector('[data-test=ai-usage]', { timeout: 20000 });
    ok('settings: usage card with calls', /\d+ \/ \d+/.test(await page.textContent('[data-test=ai-usage-calls]') || ''));
    ok('settings: three feature groups', (await page.$$('[data-test^=ai-kind-]')).length === 3);
    ok('settings: background warning tag', /持续消耗额度/.test(await page.textContent('[data-test=ai-kind-background]') || ''));
    ok('settings: background features off', !(await page.isChecked('[data-test=ai-feat-watch] input').catch(() => false)));
    await page.fill('[data-test=ai-budget-calls] input', '250');
    await page.keyboard.press('Tab');
    await page.click('[data-test=ai-budget-save]');
    await page.waitForTimeout(800);
    ok('settings: daily limit saved', (await api('GET', '/api/ai/switches', null, tok)).budget.calls === 250);
    await page.screenshot({ path: path.join(OUT, '03-ai-settings.png'), fullPage: true });
    ok('no page errors', errors.length === 0, errors.join(' | '));
  } finally {
    await api('PUT', '/api/ai/switches', { global: SW0.global, features: SW0.features, budget: SW0.budget }, tok);
    await browser.close();
  }
  const bad = results.filter((r) => !r[1]);
  console.log(bad.length ? `FAILED ${bad.length}` : `ALL PASS ${results.length}`);
  process.exit(bad.length ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
