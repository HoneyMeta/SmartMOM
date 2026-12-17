// Pinned to zh-CN. "By system" menu scheme + industry template change list, Playwright walkthrough with screenshots.
// Usage (B machine, a demo instance running): MES_URL=http://127.0.0.1:8941 node tests/nav_ui.js      SHOTS_DIR = screenshot folder
// Starts from "by domain", switches to "by system" on the scheme page, and sets back what it was at the end. Applies the Assembly template with demo data.
const path = require('path');
const fs = require('fs');
const { chromium } = require(path.join(process.env.APPDATA, 'npm', 'node_modules', 'playwright'));

const BASE = (process.env.MES_URL || 'http://127.0.0.1:8900').replace(/\/$/, '');
const OUT = process.env.SHOTS_DIR || path.join(__dirname, '..', 'data', 'ui_shots', 'nav');
fs.mkdirSync(OUT, { recursive: true });
const results = [];
const ok = (name, cond, detail = '') => { results.push([name, !!cond]); console.log((cond ? 'PASS ' : 'FAIL ') + name, cond ? '' : detail); };
async function api(method, p, body, token) {
  const r = await fetch(BASE + p, { method, headers: { 'Content-Type': 'application/json', 'X-Lang': 'zh-CN', ...(token ? { Authorization: 'Bearer ' + token } : {}) }, body: body ? JSON.stringify(body) : undefined });
  return { status: r.status, j: await r.json().catch(() => ({})) };
}

(async () => {
  const tok = (await api('POST', '/api/login', { username: 'admin', password: 'honey123' })).j.token;
  const before = (await api('GET', '/api/sysadmin/nav_scheme', null, tok)).j.scheme || 'system';
  await api('PUT', '/api/sysadmin/nav_scheme', { scheme: 'domain' }, tok);      // "by system" is the default: start from the other one
  const browser = await chromium.launch({ executablePath: 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe', args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'] });
  const errors = [];
  const ctx = await browser.newContext({ viewport: { width: 1600, height: 960 }, locale: 'zh-CN' });
  await ctx.addInitScript(([tk]) => { if (window.top !== window) return; localStorage.setItem('mes_token', tk); localStorage.setItem('hm_lang', 'zh-CN'); localStorage.setItem('mes_assist_open', '0'); localStorage.setItem('hm_welcomed:admin', '1'); }, [tok]);
  const page = await ctx.newPage();
  page.on('pageerror', (e) => errors.push(String(e)));
  const shot = (n) => page.screenshot({ path: path.join(OUT, n + '.png') });
  const menuText = () => page.locator('[data-test=side-nav]').innerText();
  try {
    // 1. Admin page: switch the scheme to "by system"
    await page.goto(BASE + '/system/nav-scheme');
    await page.waitForSelector('[data-test=scheme-system]');
    await shot('01-scheme-page');
    await page.click('[data-test=scheme-system]');
    await page.click('[data-test=scheme-save]');
    await page.waitForSelector('[data-test=nav-system]', { timeout: 10000 });
    ok('scheme page switches the menu to "by system"', (await api('GET', '/api/sysadmin/nav_scheme', null, tok)).j.scheme === 'system');

    // 2. Home: systems as entry tiles
    await page.goto(BASE + '/');
    await page.waitForSelector('[data-test=home-systems] [data-sys=bs]');
    const tiles = await page.locator('[data-test=home-systems] [data-sys]').count();
    ok('home lists the systems as tiles (business + platform, no kit yet besides applied ones)', tiles >= 13, tiles);
    await shot('02-home-systems');

    // 3. Top bar "All systems" switcher → Warehouse
    await page.click('[data-test=sys-switcher]');
    await page.waitForSelector('.hm-sys-pop [data-sys=wms]');
    await shot('03-switcher');
    await page.click('.hm-sys-pop [data-sys=wms]');
    await page.waitForTimeout(800);
    let m = await menuText();
    ok('left menu shows only the current system (warehouse)', m.includes('仓库管理系统') && m.includes('盘点管理') && !m.includes('供需维护'), m.slice(0, 300));
    await shot('04-wms-menu');

    // 4. Base platform: reference-style labels + Plus marker
    await page.click('[data-test=sys-switcher]');
    await page.click('.hm-sys-pop [data-sys=bs]');
    await page.waitForTimeout(800);
    m = await menuText();
    ok('base platform groups and labels (供需维护 / 物料维护 / 工艺维护)', m.includes('供需维护') && m.includes('物料维护') && m.includes('工艺维护'), m.slice(0, 300));
    await page.locator('[data-test=side-nav] .gh', { hasText: '物料维护' }).click();
    await page.waitForTimeout(300);
    m = await menuText();
    ok('page labels of this scheme (物料信息维护)', m.includes('物料信息维护'), m.slice(0, 400));
    await shot('05-bs-menu');

    // 5. Ctrl+K covers every system; opening a page of another system switches the menu
    await page.keyboard.press('Control+k');
    await page.fill('[data-test=palette-input]', '设备维修单');
    await page.waitForTimeout(500);
    const pal = await page.locator('[data-test=palette]').innerText();
    ok('Ctrl+K finds a page of another system (system › group shown)', pal.includes('设备维修单维护') && pal.includes('企业资产管理系统'), pal.slice(0, 300));
    await shot('06-palette');
    await page.keyboard.press('Enter');
    await page.waitForTimeout(1200);
    m = await menuText();
    ok('opening it switches the menu to that system', m.includes('企业资产管理系统') && page.url().includes('/e/repair_order'), page.url());
    const crumbs = await page.locator('[data-test=breadcrumbs]').innerText();
    ok('breadcrumbs: system / group / page', crumbs.includes('企业资产管理系统') && crumbs.includes('维修管理'), crumbs);
    await shot('07-eam-page');
    // the old name still finds the relabelled page
    await page.keyboard.press('Control+k');
    await page.fill('[data-test=palette-input]', '出入库记录');
    await page.waitForTimeout(500);
    ok('old page names still find the page', (await page.locator('[data-test=palette]').innerText()).includes('物料交易查询'));
    await page.keyboard.press('Escape');

    // 6. Industry template: preview shows the exact change list; applying adds the kit system
    await page.goto(BASE + '/impl/packs');
    await page.waitForSelector('[data-test=pack-preview-assembly]');
    await page.click('[data-test=pack-preview-assembly]');
    await page.waitForSelector('[data-test=pack-dialog] [data-test=pack-preview-btn]');
    await page.click('[data-test=pack-dialog] [data-test=pack-demo]');
    await page.click('[data-test=pack-dialog] [data-test=pack-preview-btn]');
    await page.waitForSelector('[data-test=pack-dialog] [data-test=pack-changes]', { timeout: 60000 });
    const pv = await page.locator('[data-test=pack-dialog] [data-test=pack-changes]').innerText();
    ok('preview: no new menu pages, says so in plain words', pv.includes('不加新的菜单页面'), pv.slice(0, 200));
    ok('preview: new dropdown options per field', pv.includes('增加') && pv.includes('选项'), pv.slice(0, 400));
    ok('preview: demo plant in one sentence', /另建一个示范工厂：.+，含 \d+ 条主数据、\d+ 张工单；与 AI 无关/.test(pv), pv.slice(-300));
    await shot('08-pack-preview');
    await page.click('[data-test=pack-dialog] [data-test=pack-apply-btn]');
    await page.locator('.el-message-box__btns .el-button--primary').click();
    await page.waitForSelector('[data-test=pack-changes-dlg] [data-test=pack-changes]', { timeout: 120000 });
    const done = await page.locator('[data-test=pack-changes-dlg]').innerText();
    ok('after applying: the change list with links', done.includes('去看看') && done.includes('装配行业套件'), done.slice(0, 300));
    await shot('09-pack-applied');
    await page.keyboard.press('Escape');
    await page.waitForTimeout(500);
    const hist = await page.locator('[data-test=pack-history]').innerText();
    ok('application history: one line per application with what changed', hist.includes('看变化') && hist.includes('装配'), hist.slice(0, 300));
    await page.click('[data-test=sys-switcher]');
    await page.waitForSelector('.hm-sys-pop [data-sys=kit_assembly]', { timeout: 10000 });
    ok('the Assembly kit system appears in the switcher', true);
    await page.click('.hm-sys-pop [data-sys=kit_assembly]');
    await page.waitForTimeout(1000);
    m = await menuText();
    ok('the kit lists the data the template created', m.includes('模板带来的数据') && m.includes('工序'), m.slice(0, 300));
    await shot('10-kit-assembly');
  } catch (e) {
    ok('walkthrough finished', false, String(e).slice(0, 300));
    await shot('zz-error').catch(() => {});
  } finally {
    await api('PUT', '/api/sysadmin/nav_scheme', { scheme: before }, tok);
    await browser.close();
  }
  ok('no page errors', !errors.length, errors.slice(0, 5));
  const bad = results.filter((r) => !r[1]).length;
  console.log(bad ? `FAILED ${bad}` : `ALL PASS ${results.length}`);
  process.exit(bad ? 1 : 0);
})();
