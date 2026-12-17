// Pinned to zh-CN. Base platform pages + "by system" toolbar / document wording, Playwright walkthrough with screenshots.
// Usage (B machine, a throwaway demo instance): MES_URL=http://127.0.0.1:8943 VF_URL=http://127.0.0.1:9 node tests/bp_ui.js     SHOTS_DIR = screenshot folder
// Sets the menu scheme to "system" for the run and back to what it was at the end.
const path = require('path');
const fs = require('fs');
const { chromium } = require(path.join(process.env.APPDATA, 'npm', 'node_modules', 'playwright'));

const BASE = (process.env.MES_URL || 'http://127.0.0.1:9').replace(/\/$/, '');
if (/:(8900|8910|8911|8800)\b/.test(BASE)) { console.log('refusing to run against a shared instance: ' + BASE); process.exit(2); }
const OUT = process.env.SHOTS_DIR || path.join(__dirname, '..', 'data', 'ui_shots', 'bp');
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
  const browser = await chromium.launch({ executablePath: 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe', args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'] });
  const errors = [];
  const ctx = await browser.newContext({ viewport: { width: 1600, height: 960 }, locale: 'zh-CN' });
  await ctx.addInitScript(([tk]) => { if (window.top !== window) return; localStorage.setItem('mes_token', tk); localStorage.setItem('hm_lang', 'zh-CN'); localStorage.setItem('mes_assist_open', '0'); localStorage.setItem('hm_welcomed:admin', '1'); }, [tok]);
  const page = await ctx.newPage();
  page.on('pageerror', (e) => errors.push(String(e)));
  const shot = (n) => page.screenshot({ path: path.join(OUT, n + '.png') });
  const setScheme = async (s) => { await api('PUT', '/api/sysadmin/nav_scheme', { scheme: s }, tok); await page.evaluate((x) => localStorage.setItem('hm_nav_scheme', x), s).catch(() => {}); };
  try {
    await page.goto(BASE + '/');
    await setScheme('system');
    // 1. Base platform menu: new groups and pages
    await page.goto(BASE + '/e/bp_wo_prep');
    await page.waitForSelector('[data-test=ent-sys-query]', { timeout: 20000 });
    const menu = await page.locator('[data-test=side-nav]').innerText();
    ok('base platform menu: prep group pages and the new / extended groups', ['产前准备项类型维护', '产前准备项维护', '工单产前准备项确认', '产出品标签维护', '异常维护',
      '统计过程控制管理', '策略维护', '报表管理'].every((t) => menu.includes(t)), menu.slice(0, 400));
    // 2. System-scheme toolbar order
    const tb = await page.locator('[data-tour=ent-toolbar]').innerText();
    const order = ['查询', '添加', '复制', '编辑', '删除', '导出', '打印'].map((t) => tb.indexOf(t));
    ok('toolbar: query / add / copy / edit / delete / export / print in that order', order.every((v, i) => v >= 0 && (i === 0 || v > order[i - 1])), tb);
    await shot('01-prep-sheet-list');
    await page.locator('.el-table__row').first().click();
    await page.waitForSelector('.el-drawer .acts');
    const acts = await page.locator('.el-drawer .acts').innerText();
    ok('prep sheet drawer: generate / system check / confirm all / waive, and copy', ['带出准备项', '系统检查', '全部确认', '豁免', '复制'].every((t) => acts.includes(t)), acts);
    await shot('02-prep-sheet-detail');
    await page.keyboard.press('Escape');
    // 3. Copy a row into a new form
    await page.locator('.el-table__row .el-checkbox').first().click();
    await page.click('[data-test=ent-sys-copy]');
    await page.waitForSelector('.el-dialog .el-form');
    ok('copy opens a new form', (await page.locator('.el-dialog__title').last().innerText()).includes('新增'));
    await page.keyboard.press('Escape');
    // 4. Document wording on a warehouse document
    await page.goto(BASE + '/e/wm_misc_in');
    await page.waitForSelector('[data-test=ent-sys-query]');
    await page.waitForSelector('.ent-card .el-table__row', { timeout: 15000 }).catch(() => {});
    await page.waitForTimeout(600);
    const body = await page.locator('.ent-card').innerText();
    ok('document states use 制单中 / 已审核 wording in the system scheme', body.includes('制单中') || body.includes('已审核') || body.includes('已提交'), body.slice(0, 300));
    const st = (await api('GET', '/api/e/wm_misc_in?size=50', null, tok)).j.items || [];
    const sub = st.find((x) => x.status === 'submitted') || st.find((x) => x.status === 'draft') || st[0];
    if (sub) {
      await page.goto(BASE + '/e/wm_misc_in?id=' + sub.id);
      await page.waitForSelector('.el-drawer .acts');
      const a2 = await page.locator('.el-drawer .acts').innerText();
      ok('document actions use the system-scheme wording (提交 / 退单 / 审核 / 关单)', ['提交', '退单', '审核', '关单', '作废'].some((t) => a2.includes(t)) && !a2.includes('撤回'), a2);
      await shot('03-doc-wording');
    }
    // 5. Work order: start production + bring requirements; WO closing list
    await page.goto(BASE + '/e/work_order?f_status=completed');
    await page.waitForSelector('[data-test=ent-sys-query]');
    ok('work order closing list opens with the completed filter', (await page.locator('.page').first().innerText()).includes('关单'));
    const wos = (await api('GET', '/api/e/work_order?size=100', null, tok)).j.items || [];
    const wo = wos.find((x) => x.status === 'released') || wos.find((x) => x.status === 'in_progress');
    if (wo) {
      await page.goto(BASE + '/e/work_order?id=' + wo.id);
      await page.waitForSelector('.el-drawer .acts');
      const a3 = await page.locator('.el-drawer .acts').innerText();
      ok('work order actions: 带出工单需求 (+ 投产 when released, 生产入库送检 when in progress)', a3.includes('带出工单需求') && (wo.status === 'released' ? a3.includes('投产') : a3.includes('生产入库送检')), a3);
      await shot('04-work-order-actions');
    }
    // 6. Report queries
    for (const k of ['exc_sum', 'wo_prep_mat', 'mat_log', 'doc_log']) {
      await page.goto(BASE + '/bp/q/' + k);
      await page.waitForSelector('[data-test=bpq-total]', { timeout: 20000 });
      ok('report query page ' + k, (await page.locator('[data-test=bpq-total]').innerText()).length > 0);
      await shot('05-query-' + k);
    }
    // 7. Label rule, red card, phase policy pages
    for (const [p, n] of [['/e/bp_lb_rule', '06-label-rules'], ['/e/bp_red_card', '07-red-card'], ['/e/bp_phase_param', '08-phase-policy'], ['/e/bp_lpn?f_kind=detail', '09-lpn'],
      ['/e/bp_spc_sample?f_kind=var', '10-spc-samples'], ['/e/bp_exc_type', '11-exception-types'], ['/e/bp_stock_qc', '12-stock-qc']]) {
      await page.goto(BASE + p);
      await page.waitForSelector('[data-test=ent-total]', { timeout: 20000 });
      await page.waitForTimeout(400);
      await shot(n);
    }
    ok('entity pages render', true);
    // 8. The "by domain" scheme keeps its own toolbar
    await setScheme('domain');
    await page.goto(BASE + '/e/bp_wo_prep');
    await page.waitForSelector('[data-tour=ent-add]');
    ok('by-domain scheme: original toolbar (no system-scheme buttons)', (await page.locator('[data-test=ent-sys-query]').count()) === 0);
    await shot('13-domain-scheme');
    ok('no page errors', errors.length === 0, errors.slice(0, 3).join(' | '));
  } catch (e) {
    ok('walkthrough finished', false, String(e).slice(0, 300));
    await shot('zz-error').catch(() => {});
  } finally {
    await api('PUT', '/api/sysadmin/nav_scheme', { scheme: before }, tok);
    await browser.close();
  }
  const n = results.filter((r) => r[1]).length;
  console.log(`\n${n}/${results.length} passed`);
  process.exit(n === results.length ? 0 : 1);
})();
