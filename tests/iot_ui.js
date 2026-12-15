// IoT platform UI walkthrough with screenshots. Pinned to zh-CN; menus checked in both schemes. No model calls.
// Usage (B machine, against YOUR throwaway instance — never the live one; it sends commands to the built-in simulator only):
//   MES_URL=http://127.0.0.1:8946 VF_URL=http://127.0.0.1:9 SHOTS_DIR=… node tests/iot_ui.js
// Steps: overview → products / thing model (add a property, save, publish) → point mapping → devices → shadow: write a property (preview → confirm → ack)
// → invoke a service → debug event → credential (shown once) → device access: built-in broker on a test port (MQTT_TEST_PORT, default 18946, bound to
// 127.0.0.1) + a real MQTT client (Python / amqtt) as the gateway → command console → OTA task with simulator progress → scene linkage (run once, new rule)
// → SCADA screen bound to device properties (hotspot → device page) and the designer → camera channels → external platforms → menus in both schemes.
const path = require('path');
const fs = require('fs');
const { spawnSync } = require('child_process');
const { chromium } = require(path.join(process.env.APPDATA, 'npm', 'node_modules', 'playwright'));

const BASE = (process.env.MES_URL || '').replace(/\/$/, '');
if (!BASE || /:(8900|8910|8911|8800)$/.test(BASE)) { console.log('REFUSING: set MES_URL to your throwaway instance (not 8900/8910/8911/8800)'); process.exit(2); }
const OUT = process.env.SHOTS_DIR || path.join(__dirname, '..', 'data', 'ui_shots', 'iot');
const PY = process.env.PY || 'python';
const MQTT_PORT = Number(process.env.MQTT_TEST_PORT || 18946);
fs.mkdirSync(OUT, { recursive: true });
const results = [];
const ok = (name, cond, detail = '') => { results.push([name, !!cond]); console.log((cond ? 'PASS ' : 'FAIL ') + name, cond ? '' : String(detail).slice(0, 400)); };
async function api(method, p, body, token) {
  const r = await fetch(BASE + p, { method, headers: { 'Content-Type': 'application/json', 'X-Lang': 'zh-CN', ...(token ? { Authorization: 'Bearer ' + token } : {}) }, body: body ? JSON.stringify(body) : undefined });
  return { status: r.status, j: await r.json().catch(() => ({})) };
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

(async () => {
  const tok = (await api('POST', '/api/login', { username: 'admin', password: 'honey123' })).j.token;
  const before = (await api('GET', '/api/sysadmin/nav_scheme', null, tok)).j.scheme || 'domain';
  await api('PUT', '/api/sysadmin/nav_scheme', { scheme: 'system' }, tok);
  const access0 = (await api('GET', '/api/iot/access', null, tok)).j.settings;
  const browser = await chromium.launch({ executablePath: 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe', args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'] });
  const errors = [];
  const ctx = await browser.newContext({ viewport: { width: 1600, height: 960 }, locale: 'zh-CN', acceptDownloads: true });
  await ctx.addInitScript(([tk]) => { if (window.top !== window) return; localStorage.setItem('mes_token', tk); localStorage.setItem('hm_lang', 'zh-CN'); localStorage.setItem('mes_assist_open', '0'); localStorage.setItem('hm_welcomed:admin', '1'); localStorage.setItem('hm_nav_scheme', 'system'); }, [tok]);
  const page = await ctx.newPage();
  page.on('pageerror', (e) => errors.push(String(e)));
  const shot = (n) => page.screenshot({ path: path.join(OUT, n + '.png') });
  const pick = async (sel, text) => {          // open an el-select and click the option containing text
    await page.click(sel);
    const opt = page.locator('.el-select-dropdown:visible .el-select-dropdown__item', { hasText: text }).first();
    await opt.waitFor({ timeout: 10000 });
    await opt.click();
  };
  const msg = async () => { const m = page.locator('.el-message').last(); await m.waitFor({ timeout: 10000 }); return m.innerText(); };
  const devId = async (code) => (await api('GET', '/api/iot/devices', null, tok)).j.items.find((d) => d.code === code)?.id;
  try {
    // 1. overview
    await page.goto(BASE + '/iot');
    await page.waitForSelector('[data-test=iot-overview] .prods .pc');
    await page.waitForTimeout(800);
    const ov = await page.locator('[data-test=iot-overview]').innerText();
    ok('1 overview: device KPIs, products, events, commands', ov.includes('设备总数') && ov.includes('车间环境监测仪') && ov.includes('最近事件') && ov.includes('联动触发记录'), ov.slice(0, 300));
    const nav = await page.locator('[data-test=side-nav]').innerText().catch(() => '');
    ok('1 system menu: 设备联网平台 groups, no FastBee in labels', nav.includes('设备与物模型') && nav.includes('指令与联动') && nav.includes('接入中心') && nav.includes('产品与物模型') && !/FastBee/i.test(nav), nav.slice(0, 500));
    await shot('iot-overview');
    await page.click('[data-test=iot-ov-board]');
    await page.waitForSelector('[data-test=board-tiles] .tile');
    await page.waitForTimeout(1500);
    const bt = await page.locator('[data-test=board-tiles]').innerText();
    ok('1 operations board (C2 board template) with IoT tiles', bt.includes('今天在线的设备') && bt.includes('今天的指令'), bt.slice(0, 200));
    await shot('iot-board');

    // 2. products & thing model
    await page.goto(BASE + '/iot/products');
    await page.waitForSelector('[data-test=iot-prod-list] .el-table__row');
    ok('2 product list (4 demo products)', (await page.locator('[data-test=iot-prod-list] .el-table__row').count()) >= 4);
    await page.locator('[data-test=iot-prod-list] .el-table__row', { hasText: 'P-ENV' }).first().click();
    await page.waitForSelector('[data-test=iot-props] .el-table__row');
    ok('2 thing model: properties, services, events', (await page.locator('[data-test=iot-props] .el-table__row').count()) >= 6 && (await page.locator('[data-test=iot-svcs] .el-table__row').count()) === 2);
    if (await page.locator('[data-test=iot-prod-unpublish]').count()) await page.click('[data-test=iot-prod-unpublish]');
    await page.waitForSelector('[data-test=iot-prod-publish]');
    const nProps = await page.locator('[data-test=iot-props] .el-table__row').count();
    const co2 = `co2_${Date.now() % 100000}`;
    await page.click('[data-test=iot-prop-add]');
    await page.fill('[data-test=iot-item-id]', co2);
    await page.fill('[data-test=iot-item-name]', '二氧化碳');
    await page.locator('[data-test=iot-item-dlg] .el-radio-button', { hasText: '整数' }).click();
    await page.click('[data-test=iot-item-ok]');
    await page.click('[data-test=iot-tsl-save]');
    ok('2 add a property and save the thing model (version bump)', (await msg()).includes('物模型已保存'));
    await page.waitForSelector(`[data-test=iot-props] .el-table__row >> nth=${nProps}`);
    await page.click('[data-test=iot-prod-publish]');
    await page.waitForSelector('[data-test=iot-prod-unpublish]');
    ok('2 publish locks the thing model', (await page.locator('[data-test=iot-prop-add]').isDisabled()));
    await shot('iot-thing-model');
    {          // keep the demo product as it was: drop the property this walkthrough added
      const pid = (await api('GET', '/api/e/thing_product?size=50', null, tok)).j.items.find((p) => p.code === 'P-ENV').id;
      const t = (await api('GET', `/api/iot/products/${pid}`, null, tok)).j.tsl;
      await api('POST', `/api/e/thing_product/${pid}/do/unpublish`, {}, tok);
      await api('PUT', `/api/iot/products/${pid}/tsl`, { tsl: { ...t, properties: t.properties.filter((p) => !p.id.startsWith('co2_')) } }, tok);
      await api('POST', `/api/e/thing_product/${pid}/do/publish`, {}, tok);
    }
    const cnc = (await api('GET', '/api/e/thing_product?size=50', null, tok)).j.items.find((p) => p.code === 'P-CNC');
    await page.goto(BASE + `/iot/products/${cnc.id}`);
    await page.waitForSelector('[data-test=iot-prod-tabs]');
    await page.locator('.el-tabs__item', { hasText: '采集点映射' }).click();
    await page.waitForSelector('[data-test=iot-mapping] .el-table__row');
    const mp = await page.locator('[data-test=iot-mapping]').innerText();
    ok('2 point mapping: properties → equipment points with latest values', mp.includes('Spindle/Temp') && mp.includes('已有') || mp.includes('http'), mp.slice(0, 300));
    await shot('iot-mapping');

    // 3. devices, shadow, write a property (two steps), invoke, debug event, credential
    await page.goto(BASE + '/iot/devices');
    await page.waitForSelector('[data-test=iot-dev-list] .el-table__row');
    const dl = await page.locator('[data-test=iot-dev-list]').innerText();
    ok('3 device list: states and latest values', dl.includes('ENV-01') && dl.includes('在线') && dl.includes('µg/m³'), dl.slice(0, 300));
    await shot('iot-devices');
    const env1 = await devId('ENV-01');
    await page.goto(BASE + `/iot/devices/${env1}`);
    await page.waitForSelector('[data-test=iot-shadow] .el-table__row');
    await page.click('[data-test=iot-write-fan_level]');
    await page.waitForSelector('[data-test=iot-cmd-dlg] [data-test=iot-cmd-value] .el-select');
    await pick('[data-test=iot-cmd-dlg] [data-test=iot-cmd-value] .el-select', '高速');
    await page.click('[data-test=iot-cmd-preview-btn]');
    await page.waitForSelector('[data-test=iot-cmd-preview]');
    const pv = await page.locator('[data-test=iot-cmd-preview]').innerText();
    ok('3 command preview: content, channel, authorisation', pv.includes('风机档位 = 高速') && pv.includes('内置模拟器') && pv.includes('角色权限'), pv);
    await shot('iot-command-confirm');
    await page.click('[data-test=iot-cmd-confirm]');
    await page.waitForSelector('[data-test=iot-cmd-result]');
    await page.waitForFunction(() => document.querySelector('[data-test=iot-cmd-status]')?.textContent?.includes('已确认'), null, { timeout: 25000 });
    ok('3 command acknowledged by the simulator', true);
    await page.locator('[data-test=iot-cmd-dlg] .el-dialog__footer .el-button').first().click();
    await page.waitForFunction(() => /高速/.test(document.querySelector('[data-test=iot-shadow]')?.textContent || ''), null, { timeout: 15000 });
    ok('3 shadow shows the written value', true);
    await shot('iot-device-shadow');
    await page.locator('.el-tabs__item', { hasText: '服务' }).click();
    await page.click('[data-test=iot-invoke-calibrate]');
    await pick('[data-test=iot-cmd-dlg] .el-form .el-select', 'PM2.5');
    await page.click('[data-test=iot-cmd-preview-btn]');
    await page.click('[data-test=iot-cmd-confirm]');
    await page.waitForFunction(() => document.querySelector('[data-test=iot-cmd-status]')?.textContent?.includes('已确认'), null, { timeout: 25000 });
    ok('3 invoke a service with a parameter', (await page.locator('[data-test=iot-cmd-result]').innerText()).includes('零点校准'));
    await page.locator('[data-test=iot-cmd-dlg] .el-dialog__footer .el-button').first().click();
    await page.locator('.el-tabs__item', { hasText: '设备调试' }).click();
    await page.fill('[data-test=iot-debug-props]', '{"pm25": 60}');
    await page.locator('.el-tab-pane:visible .el-select').first().click();
    await page.locator('.el-select-dropdown:visible .el-select-dropdown__item', { hasText: '环境超标' }).click();
    await page.click('[data-test=iot-debug-send]');
    ok('3 debug: simulate a report and an event', (await msg()).includes('已模拟上报'));
    await page.locator('.el-tabs__item', { hasText: '事件' }).first().click();
    await page.waitForFunction(() => /环境超标/.test(document.querySelector('[data-test=iot-dev-events]')?.textContent || ''), null, { timeout: 10000 });
    ok('3 event listed', true);
    const gw = await devId('GW-01');
    await page.goto(BASE + `/iot/devices/${gw}?tab=access`);
    await page.waitForSelector('[data-test=iot-cred-make]');
    await page.click('[data-test=iot-cred-make]');
    await page.waitForSelector('[data-test=iot-cred-secret]');
    const sec = await page.locator('[data-test=iot-cred-secret]').innerText();
    const pw = sec.split('\n').map((s) => s.trim()).filter(Boolean)[sec.split('\n').map((s) => s.trim()).filter(Boolean).indexOf('密码') + 1];
    ok('3 credential shown once (user name = device code)', sec.includes('GW-01') && pw && pw.length >= 20, sec);
    await shot('iot-credential');

    // 4. device access: built-in broker on a test port + a real MQTT client as the gateway
    await page.goto(BASE + '/iot/access');
    await page.waitForSelector('[data-test=iot-acc-port]');
    await page.fill('[data-test=iot-acc-port]', String(MQTT_PORT));
    await page.locator('.el-form-item', { hasText: '绑定地址' }).locator('input').fill('127.0.0.1');
    await page.click('[data-test=iot-acc-save]');
    await msg();
    let link = null;
    for (let i = 0; i < 20 && !(link && link.connected); i += 1) { await sleep(1500); link = (await api('GET', '/api/iot/access', null, tok)).j.link; }
    ok('4 built-in broker started and the platform link connected', link && link.connected && link.broker_port === MQTT_PORT, link);
    await page.reload();
    await page.waitForSelector('[data-test=iot-acc-link]');
    await shot('iot-access');
    const script = [
      'import asyncio, json, sys',
      'from amqtt.client import MQTTClient',
      'async def main():',
      "    c = MQTTClient(client_id='GW-01-ui', config={'auto_reconnect': False})",
      `    await c.connect('mqtt://GW-01:' + sys.argv[1] + '@127.0.0.1:${MQTT_PORT}/')`,
      "    await c.publish('mom/GW-01/props', json.dumps({'cpu': 23.5, 'mem': 48, 'uptime': 7200, 'children': 4}).encode(), qos=1)",
      "    await c.publish('mom/GW-01/event', json.dumps({'id': 'child_lost', 'params': {'child': 'PLC-7'}}).encode(), qos=1)",
      '    await c.disconnect()',
      'asyncio.run(main())'].join('\n');
    const pyf = path.join(OUT, '_gw_client.py');
    fs.writeFileSync(pyf, script);
    const r = spawnSync(PY, [pyf, pw], { encoding: 'utf8', timeout: 30000 });
    ok('4 MQTT client connects with the device credential and publishes', r.status === 0, (r.stderr || '').slice(-300));
    let gwd = null;
    for (let i = 0; i < 10 && !(gwd && gwd.item.state === 'online'); i += 1) { await sleep(1000); gwd = (await api('GET', `/api/iot/devices/${gw}`, null, tok)).j; }
    ok('4 gateway online with reported values over MQTT', gwd && gwd.item.state === 'online' && gwd.shadow.some((s) => s.id === 'cpu' && s.reported === 23.5), gwd && gwd.item);
    await page.goto(BASE + `/iot/devices/${gw}`);
    await page.waitForSelector('[data-test=iot-shadow] .el-table__row');
    await shot('iot-mqtt-device');

    // 5. command console
    await page.goto(BASE + '/iot/commands');
    await page.waitForSelector('[data-test=iot-cmd-table]');
    await pick('[data-test=iot-cmp-device]', 'AIRC-01');
    await page.locator('.cmp .el-radio-button', { hasText: '调用服务' }).click();
    await pick('[data-test=iot-cmp-ident]', 'load_unload');
    await page.click('[data-test=iot-cmp-next]');
    await pick('[data-test=iot-cmd-dlg] .el-form .el-select', '加载');
    await page.click('[data-test=iot-cmd-preview-btn]');
    await page.click('[data-test=iot-cmd-confirm]');
    await page.waitForFunction(() => document.querySelector('[data-test=iot-cmd-status]')?.textContent?.includes('已确认'), null, { timeout: 25000 });
    await page.locator('[data-test=iot-cmd-dlg] .el-dialog__footer .el-button').first().click();
    await page.waitForTimeout(5500);
    const cl = await page.locator('[data-test=iot-cmd-table]').innerText();
    ok('5 command console: compose → confirm → log with status', cl.includes('加载 / 卸载') && cl.includes('已确认'), cl.slice(0, 300));
    await shot('iot-commands');

    // 6. OTA with simulator progress
    await page.goto(BASE + '/iot/ota');
    await page.waitForSelector('[data-test=iot-ota-tasks]');
    await page.click('[data-test=iot-ota-new]');
    await pick('[data-test=iot-ota-fw]', '1.3.0');
    await pick('[data-test=iot-ota-devs]', 'AIRC-01');
    await page.click('[data-test=iot-ota-dlg] .el-dialog__header');
    await page.click('[data-test=iot-ota-save]');
    await page.waitForSelector('[data-test=iot-ota-detail] [data-test=iot-ota-items] .el-table__row');
    let ota = null;
    for (let i = 0; i < 40 && !(ota && ota.status === 'done'); i += 1) { await sleep(1500); ota = (await api('GET', '/api/iot/ota', null, tok)).j.tasks[0]; }
    await page.waitForTimeout(4500);
    ok('6 OTA task: simulator reports progress to success', ota && ota.status === 'done' && ota.ok === 1, ota);
    await shot('iot-ota');
    await page.keyboard.press('Escape');
    await page.locator('.el-tabs__item', { hasText: '固件包' }).click();
    await page.waitForSelector('[data-test=iot-fw-list] .el-table__row');
    await shot('iot-firmware');

    // 7. scene linkage: run once, new rule
    await page.goto(BASE + '/iot/linkage');
    await page.waitForSelector('[data-test=iot-linkage] .rc');
    const lk = (await api('GET', '/api/iot/linkage', null, tok)).j.items.find((x) => x.trigger === 'event');
    await page.click(`[data-test=iot-lk-run-${lk.code}]`);
    ok('7 run the overheating rule once (andon + repair order)', (await msg()).includes('已触发'));
    await page.waitForTimeout(800);
    await page.reload();
    await page.waitForSelector('[data-test=iot-lk-fires] .el-table__row');
    const fr = await page.locator('[data-test=iot-lk-fires]').innerText();
    ok('7 fire record shows alarm / andon / repair order', fr.includes('安灯') && fr.includes('维修工单'), fr.slice(0, 300));
    await shot('iot-linkage');
    await page.click('[data-test=iot-lk-new]');
    const rname = `环境超标事件：发起安灯 ${Date.now() % 100000}`;
    await page.fill('[data-test=iot-lk-name]', rname);
    await page.locator('[data-test=iot-lk-trigger] .el-radio-button', { hasText: '设备事件' }).click();
    await pick('[data-test=iot-lk-product]', '车间环境监测仪');
    await page.waitForTimeout(600);
    await page.locator('[data-test=iot-lk-dlg] .cond .el-button--danger').first().click();
    await pick('[data-test=iot-lk-action]', '仅通知');
    await page.click('[data-test=iot-lk-andon]');
    await shot('iot-linkage-edit');
    await page.click('[data-test=iot-lk-save]');
    ok('7 new linkage rule saved as draft', (await msg()).includes('已保存规则'));
    await page.waitForTimeout(600);
    const nr = (await api('GET', '/api/iot/linkage', null, tok)).j.items.find((x) => x.name === rname);
    await page.click(`[data-test=iot-lk-on-${nr.code}]`);
    await page.waitForTimeout(800);
    ok('7 rule enabled', (await api('GET', '/api/iot/linkage', null, tok)).j.items.find((x) => x.id === nr.id).status === 'active');

    // 8. SCADA screen bound to device properties, hotspot → device page; designer
    const sv = (await api('GET', '/api/e/scada_view?size=50', null, tok)).j.items.find((v) => v.name === '物联网平台演示大屏');
    await page.goto(BASE + `/eam/scada/${sv.id}`);
    await page.waitForSelector('[data-test=scada-canvas] .t-value');
    await page.waitForTimeout(2500);
    const sc = await page.locator('[data-test=scada-canvas]').innerText();
    ok('8 SCADA screen shows device property values', /MPa|µg/.test(sc) && !/^—$/.test(sc), sc.slice(0, 300));
    await shot('iot-scada-screen');
    await page.click('[data-test=scada-hot-h_air]');
    await page.waitForURL(/\/iot\/devices\/\d+/, { timeout: 10000 });
    ok('8 hotspot opens the device page', /\/iot\/devices\/\d+/.test(page.url()));
    await page.goto(BASE + `/eam/scada/${sv.id}/edit`);
    await page.waitForSelector('[data-test=scada-canvas] [data-wid=g_press]');
    await page.locator('[data-test=scada-canvas] [data-wid=g_press]').dispatchEvent('pointerdown', { clientX: 10, clientY: 10, pointerId: 1 });
    await page.mouse.up();
    await page.waitForSelector('[data-test=scada-prop]');
    ok('8 designer: widget bound to a device property', (await page.locator('[data-test=scada-props]').innerText()).includes('设备属性'));
    await shot('iot-scada-edit');

    // 9. cameras, external platforms
    await page.goto(BASE + '/iot/video');
    await page.waitForSelector('[data-test=iot-video] [data-test=iot-video-player]');
    await page.waitForTimeout(3000);
    ok('9 camera channels: players for the demo channels', (await page.locator('[data-test=iot-video-player]').count()) === 2);
    await shot('iot-video');
    await page.goto(BASE + '/iot/external');
    await page.waitForSelector('[data-test=iot-ext-FBDEMO]');
    const ex = await page.locator('[data-test=iot-ext-FBDEMO]').innerText();
    ok('9 external platform connector card (FastBee only as a connector type)', ex.includes('FastBee') && ex.includes('物联网设备'), ex.slice(0, 200));
    await page.click('[data-test=iot-ext-test-FBDEMO]');
    ok('9 connector test', (await msg()).includes('连接正常'));
    await shot('iot-external');

    // 10. menus: by domain (IoT platform section)
    await page.evaluate(() => localStorage.setItem('hm_nav_scheme', 'domain'));
    await api('PUT', '/api/sysadmin/nav_scheme', { scheme: 'domain' }, tok);
    await page.goto(BASE + '/iot/devices');
    await page.waitForSelector('[data-test=iot-dev-list]');
    await page.waitForTimeout(800);
    const nav2 = await page.locator('[data-test=side-nav]').innerText().catch(() => '');
    ok('10 domain menu: section 物联网平台, no FastBee label', nav2.includes('物联网平台') && nav2.includes('场景联动') && !/FastBee/i.test(nav2), nav2.slice(0, 400));
    await shot('iot-menu-domain');
    ok('no page errors', errors.length === 0, errors.slice(0, 5).join(' | '));
  } catch (e) {
    ok('walkthrough ran without exceptions', false, e.stack || e);
    await shot('zz-error').catch(() => {});
  } finally {
    await api('PUT', '/api/sysadmin/nav_scheme', { scheme: before }, tok);
    await api('PUT', '/api/iot/access', { iot_broker_port: access0.iot_broker_port || '', iot_broker_bind: access0.iot_broker_bind || '' }, tok);
    await browser.close();
    try { fs.unlinkSync(path.join(OUT, '_gw_client.py')); } catch { /* ignore */ }
  }
  const fails = results.filter((r) => !r[1]);
  console.log(`\n${results.length - fails.length}/${results.length} passed`);
  process.exit(fails.length ? 1 : 0);
})();
