<template>
  <!-- Workstation terminal extensions (production execution coverage): on-duty login (face / badge / PIN / password), start-up pre-check,
       task reject / pause / resume, shift handover with dual signatures, my performance, personal settings, work instruction read confirmation,
       terminal agent (activation, heartbeat, remote commands, screen lock). Mounted by pages/Station.vue. -->
  <div>
    <!-- On-duty login -->
    <el-dialog v-model="lg.open" :title="$t('mesStation.loginTitle')" width="min(620px, 96vw)" class="tdlg" append-to-body data-test="ms-login" @closed="stopCam">
      <div class="meth">
        <button v-for="m in METHODS" :key="m.k" class="mb" :class="{ on: lg.method === m.k }" :disabled="pol && pol.methods && pol.methods[m.k] === false" :data-test="'ms-m-' + m.k" @click="pickMethod(m.k)">
          <el-icon><component :is="m.icon" /></el-icon>{{ m.label }}</button>
      </div>
      <div v-if="lg.method === 'face'" class="pane">
        <video ref="video" class="vid" autoplay playsinline muted /><p class="muted">{{ lg.camErr || $t('mesStation.faceHint') }}</p>
        <el-select v-model="lg.hint" filterable clearable :placeholder="$t('mesStation.empHint')" style="width:100%"><el-option v-for="e in employees" :key="e.id" :label="`${e.code} ${e.name}`" :value="e.code" /></el-select>
      </div>
      <div v-else-if="lg.method === 'badge'" class="pane">
        <p class="muted">{{ $t('mesStation.badgeHint') }}</p>
        <ScanInput big :placeholder="$t('mesStation.badgePh')" :global="lg.open && lg.method === 'badge'" data-test="ms-badge" @scan="(c: string) => login({ uid: c })" />
        <el-button v-if="nfcOk" style="margin-top: 8px" @click="readNfc">{{ $t('mesStation.nfc') }}</el-button>
      </div>
      <div v-else-if="lg.method === 'pin'" class="pane">
        <el-select v-model="lg.code" filterable :placeholder="$t('mesStation.empNo')" style="width:100%" data-test="ms-pin-emp"><el-option v-for="e in employees" :key="e.id" :label="`${e.code} ${e.name}`" :value="e.code" /></el-select>
        <div class="pin hm-num" data-test="ms-pin-dots">{{ '●'.repeat(lg.pin.length) }}<span class="muted">{{ '○'.repeat(Math.max(0, (pol?.pin_len || 6) - lg.pin.length)) }}</span></div>
        <div class="pad"><button v-for="k in PAD" :key="k" class="pk" :data-test="'ms-pin-' + k" @click="press(k)">{{ k === 'C' ? $t('mesStation.clear') : k === 'B' ? '⌫' : k }}</button></div>
      </div>
      <div v-else class="pane">
        <el-input v-model="lg.user" :placeholder="$t('mesStation.account')" size="large" />
        <el-input v-model="lg.pw" type="password" show-password :placeholder="$t('mesStation.password')" size="large" style="margin-top: 8px" @keyup.enter="login({ username: lg.user, password: lg.pw })" />
      </div>
      <div v-if="lg.err" class="err" data-test="ms-login-err">{{ lg.err }}</div>
      <template #footer>
        <button class="big" @click="lg.open = false">{{ $t('common.cancel') }}</button>
        <button v-if="lg.method === 'face'" class="big primary" data-test="ms-face-go" @click="faceGo">{{ $t('mesStation.startFace') }}</button>
        <button v-if="lg.method === 'pin'" class="big primary" :disabled="!lg.code || lg.pin.length < (pol?.pin_len || 6)" data-test="ms-pin-go" @click="login({ emp_code: lg.code, pin: lg.pin })">{{ $t('mesStation.onDuty') }}</button>
        <button v-if="lg.method === 'password'" class="big primary" @click="login({ username: lg.user, password: lg.pw })">{{ $t('mesStation.onDuty') }}</button>
      </template>
    </el-dialog>

    <!-- Start-up pre-check -->
    <el-dialog v-model="pc.open" :title="$t('mesStation.precheckTitle')" width="min(640px, 96vw)" class="tdlg" append-to-body data-test="ms-precheck">
      <p class="muted">{{ $t('mesStation.precheckSub') }}</p>
      <div v-if="pc.r" class="res" :class="'r-' + pc.r.result">{{ RES[pc.r.result] || pc.r.result }}</div>
      <div v-for="i in pc.r?.items || []" :key="i.key" class="it" :class="'s-' + i.status">
        <span class="ic">{{ i.status === 'pass' ? '✓' : i.status === 'warn' ? '!' : '✕' }}</span><div><b>{{ i.name }}</b> <small class="muted">{{ i.source }}</small><div>{{ i.detail }}</div></div>
      </div>
      <div v-if="pc.explain" class="ex">{{ pc.explain }}</div>
      <template #footer>
        <button v-if="pc.r && pc.r.result !== 'pass'" class="big" @click="explain">{{ $t('mesStation.why') }}</button>
        <button class="big" @click="pc.open = false">{{ $t('common.close') }}</button>
        <button v-if="pc.op && pc.r && pc.r.result !== 'fail'" class="big primary" data-test="ms-start" @click="startOp">{{ $t('mesStation.startNow') }}</button>
      </template>
    </el-dialog>

    <!-- Reject / pause -->
    <el-dialog v-model="rs.open" :title="rs.mode === 'reject' ? $t('mesStation.rejectTitle', [rs.title]) : $t('mesStation.pauseTitle')" width="min(600px, 96vw)" class="tdlg" append-to-body data-test="ms-reason">
      <p class="muted">{{ rs.mode === 'reject' ? $t('mesStation.rejectSub') : $t('mesStation.pauseSub') }}</p>
      <div class="chips"><button v-for="(v, k) in rs.mode === 'reject' ? reasons : pauses" :key="k" class="chip" :class="{ on: rs.reason === k }" :data-test="'ms-r-' + k" @click="rs.reason = k">{{ v }}</button></div>
      <div v-if="rs.mode === 'pause'" class="st"><button @click="rs.min = Math.max(5, rs.min - 5)">−</button><input v-model.number="rs.min" type="number" /><button @click="rs.min += 5">+</button></div>
      <template #footer><button class="big" @click="rs.open = false">{{ $t('common.cancel') }}</button>
        <button class="big primary" :disabled="!rs.reason" data-test="ms-reason-ok" @click="doReason">{{ rs.mode === 'reject' ? $t('mesStation.confirmReject') : $t('mesStation.confirmPause') }}</button></template>
    </el-dialog>

    <!-- Shift handover -->
    <el-dialog v-model="ho.open" :title="$t('mesStation.handoverTitle')" width="min(760px, 96vw)" class="tdlg" append-to-body data-test="ms-handover">
      <el-steps :active="ho.step" finish-status="success" simple class="steps"><el-step :title="$t('mesStation.hoStep1')" /><el-step :title="$t('mesStation.hoStep2')" />
        <el-step :title="$t('mesStation.hoStep3')" /><el-step :title="$t('mesStation.hoStep4')" /></el-steps>
      <template v-if="ho.step === 0 && ho.f">
        <div class="kv4"><div><dt>{{ $t('common.good') }}</dt><dd class="hm-num">{{ ho.f.qty_good }}</dd></div><div><dt>{{ $t('common.defective') }}</dt><dd class="hm-num">{{ ho.f.qty_ng }}</dd></div>
          <div><dt>{{ $t('mesStation.yield') }}</dt><dd class="hm-num">{{ ho.f.yield_pct ?? '—' }}%</dd></div><div><dt>OEE</dt><dd class="hm-num">{{ ho.f.oee ?? '—' }}%</dd></div></div>
        <div class="muted">{{ ho.f.shift_name }} · {{ ho.f.attendance }}</div>
        <h4>{{ $t('mesStation.openItems') }}</h4>
        <div v-for="(it, i) in ho.items" :key="i" class="hi"><el-select v-model="it.kind" style="width: 130px"><el-option v-for="(v, k) in itemKinds" :key="k" :label="v" :value="k" /></el-select>
          <el-input v-model="it.content" /><button class="lnk" @click="ho.items.splice(i, 1)">✕</button></div>
        <button class="lnk" @click="ho.items.push({ kind: 'other', content: '' })">+ {{ $t('mesStation.addItem') }}</button>
        <el-select v-model="ho.to" filterable :placeholder="$t('mesStation.incoming')" style="width:100%; margin-top: 10px" data-test="ms-ho-to"><el-option v-for="e in employees" :key="e.id" :label="`${e.code} ${e.name}`" :value="e.id" /></el-select>
      </template>
      <template v-else-if="ho.step >= 1 && ho.code">
        <div class="done"><b class="hm-mono">{{ ho.code }}</b> · {{ ho.step >= 3 ? $t('mesStation.hoDone') : $t('mesStation.hoWaiting') }}</div>
        <p v-if="ho.summary" class="ex">{{ ho.summary }}</p>
      </template>
      <div v-if="ho.pending.length" class="pend"><h4>{{ $t('mesStation.toAccept') }}</h4>
        <div v-for="h in ho.pending" :key="h.id" class="spot"><div><b class="hm-mono">{{ h.code }}</b> {{ h.workstations }} · {{ h.from_emp__label }}<div class="muted">{{ h.summary }}</div></div>
          <button class="big ok" data-test="ms-ho-accept" @click="accept(h)">{{ $t('mesStation.acceptSign') }}</button></div></div>
      <template #footer><button class="big" @click="ho.open = false">{{ $t('common.close') }}</button>
        <button v-if="ho.step === 0" class="big primary" :disabled="!ho.f" data-test="ms-ho-submit" @click="submitHo">{{ $t('mesStation.submitLock') }}</button></template>
    </el-dialog>

    <!-- Me: performance / settings -->
    <el-dialog v-model="me.open" :title="emp ? `${emp.name} · ${emp.code}` : $t('mesStation.me')" width="min(640px, 96vw)" class="tdlg" append-to-body data-test="ms-me">
      <el-tabs v-model="me.tab">
        <el-tab-pane :label="$t('mesStation.myPerf')" name="perf">
          <template v-if="me.perf">
            <div class="kv4"><div><dt>{{ $t('mesStation.monthQty') }}</dt><dd class="hm-num">{{ me.perf.qty }}</dd></div><div><dt>{{ $t('mesStation.yield') }}</dt><dd class="hm-num">{{ me.perf.yield ?? '—' }}%</dd></div>
              <div><dt>{{ $t('mesStation.hours') }}</dt><dd class="hm-num">{{ me.perf.hours }}</dd></div><div><dt>{{ $t('mesStation.andons') }}</dt><dd class="hm-num">{{ me.perf.andons }}</dd></div></div>
            <el-radio-group v-model="me.metric" size="large" @change="loadPerf"><el-radio-button value="qty">{{ $t('mesStation.byQty') }}</el-radio-button><el-radio-button value="yield">{{ $t('mesStation.byYield') }}</el-radio-button>
              <el-radio-button value="attendance">{{ $t('mesStation.byAttendance') }}</el-radio-button></el-radio-group>
            <div v-for="r in me.perf.ranking" :key="r.employee" class="rk" :class="{ me: r.me }"><b>{{ r.rank }}</b><span>{{ r.name }}</span><span class="hm-num">{{ r.pieces }} · {{ r.yield ?? '—' }}% · {{ r.days }}d</span></div>
          </template>
        </el-tab-pane>
        <el-tab-pane :label="$t('mesStation.settings')" name="settings">
          <h4>{{ $t('mesStation.fontSize') }}</h4>
          <el-radio-group v-model="me.font" size="large" @change="applyFont"><el-radio-button value="1">{{ $t('mesStation.fStd') }}</el-radio-button><el-radio-button value="1.12">{{ $t('mesStation.fLarge') }}</el-radio-button>
            <el-radio-button value="1.25">{{ $t('mesStation.fXl') }}</el-radio-button></el-radio-group>
          <h4>{{ $t('mesStation.language') }}</h4><LangSwitch />
          <h4>{{ $t('mesStation.notify') }}</h4><el-switch v-model="me.sound" @change="saveSound" /> <span class="muted">{{ $t('mesStation.sound') }}</span>
          <h4>{{ $t('mesStation.terminalInfo') }}</h4>
          <dl class="ti"><dt>{{ $t('mesStation.terminalId') }}</dt><dd>{{ agent.code || '—' }}</dd><dt>{{ $t('common.workstation') }}</dt><dd>{{ wsCodes.join(', ') }}</dd>
            <dt>{{ $t('mesStation.appVersion') }}</dt><dd>{{ APP_VER }}</dd><dt>{{ $t('mesStation.uiTpl') }}</dt><dd>{{ agent.tpl || 'standard' }}</dd></dl>
          <div v-if="!agent.code" class="act"><el-input v-model="me.code" :placeholder="$t('mesStation.activationCode')" style="width: 220px" /><el-button @click="activate">{{ $t('mesStation.activate') }}</el-button></div>
          <h4>{{ $t('mesStation.myPin') }}</h4><div class="act"><el-input v-model="me.pin" type="password" :placeholder="$t('mesStation.newPin')" style="width: 200px" maxlength="8" /><el-button @click="setPin">{{ $t('common.save') }}</el-button></div>
        </el-tab-pane>
      </el-tabs>
      <template #footer><button class="big danger" data-test="ms-logout" @click="logout">{{ $t('mesStation.offDuty') }}</button><button class="big" @click="me.open = false">{{ $t('common.close') }}</button></template>
    </el-dialog>

    <!-- Work instructions pushed to this station -->
    <el-dialog v-model="es.open" :title="$t('mesStation.esopTitle')" width="min(760px, 96vw)" class="tdlg" append-to-body data-test="ms-esop">
      <div v-for="x in es.items" :key="x.id" class="spot"><div><b>{{ x.title }}</b> <small class="muted">{{ x.esop_no }} {{ x.version }}</small><div class="exc">{{ x.content }}</div></div>
        <div class="sb"><span v-if="x.status === 'read'" class="okt">✓ {{ $t('mesStation.read') }}</span><span v-else-if="x.status === 'banned'" class="bad">{{ $t('mesStation.banned') }}</span>
          <button v-else class="big primary" data-test="ms-esop-read" @click="readDoc(x)">{{ $t('mesStation.confirmRead') }}</button></div></div>
      <HmEmpty v-if="!es.items.length" compact :title="$t('mesStation.noEsop')" />
    </el-dialog>

    <!-- Remote screen lock -->
    <div v-if="agent.locked" class="lock" data-test="ms-lock"><div><el-icon :size="48"><Lock /></el-icon><h2>{{ $t('mesStation.locked') }}</h2><p>{{ agent.code }}</p></div></div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../../i18n';
import { ElMessage } from 'element-plus';
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue';
import { call, ent, get, post } from '../../api';
import ScanInput from '../biz/ScanInput.vue';
import LangSwitch from '../LangSwitch.vue';

const props = defineProps<{ wsCodes: string[]; d: any; employees: any[]; empId: number | null }>();
const emit = defineEmits<{ employee: [id: number | null]; reload: [] }>();
const APP_VER = 'v2.3.1';
const K_TERM = 'hm_term_agent', K_FONT = 'hm_term_font', K_SOUND = 'hm_term_sound';
const rd = (k: string) => { try { return localStorage.getItem(k) || ''; } catch { return ''; } };
const wr = (k: string, v: string) => { try { if (v) localStorage.setItem(k, v); else localStorage.removeItem(k); } catch { /* */ } };
const METHODS = [{ k: 'face', label: $t('mesStation.mFace'), icon: 'Camera' }, { k: 'badge', label: $t('mesStation.mBadge'), icon: 'Postcard' },
  { k: 'pin', label: $t('mesStation.mPin'), icon: 'Key' }, { k: 'password', label: $t('mesStation.mPassword'), icon: 'User' }];
const PAD = ['1', '2', '3', '4', '5', '6', '7', '8', '9', 'C', '0', 'B'];
const RES: Record<string, string> = ent('start_check')?.fields.find((f: any) => f.name === 'result')?.enum || {};
const reasons = computed(() => ent('wo_op')?.action_forms?.reject?.[0]?.enum || {});
const pauses = computed(() => ent('wo_op')?.action_forms?.pause?.[0]?.enum || {});
const itemKinds = computed(() => ent('handover_item')?.fields.find((f: any) => f.name === 'kind')?.enum || {});
const emp = computed(() => props.d?.employee || props.employees.find((e) => e.id === props.empId) || null);
const pol = ref<any>(null), nfcOk = typeof (window as any).NDEFReader !== 'undefined';
const lg = reactive<any>({ open: false, method: 'badge', code: '', pin: '', user: '', pw: '', hint: '', err: '', camErr: '' });
const pc = reactive<any>({ open: false, r: null, op: null, explain: '' });
const rs = reactive<any>({ open: false, mode: 'reject', op: null, title: '', reason: '', min: 30 });
const ho = reactive<any>({ open: false, step: 0, f: null, items: [], to: null, code: '', summary: '', id: null, pending: [] });
const me = reactive<any>({ open: false, tab: 'perf', perf: null, metric: 'qty', font: rd(K_FONT) || '1', sound: rd(K_SOUND) !== '0', code: '', pin: '' });
const es = reactive<any>({ open: false, items: [] });
const agent = reactive<any>({ code: '', token: '', tpl: '', locked: false, logs: [] as string[] });
const video = ref<HTMLVideoElement | null>(null);
let stream: MediaStream | null = null, hb = 0;

// ---- login ----
async function openLogin() {
  Object.assign(lg, { open: true, err: '', pin: '', code: emp.value?.code || '' });
  pol.value = pol.value || (await get('/api/mes/login/policy', true).catch(() => null))?.policy;
  const first = METHODS.find((m) => !pol.value || pol.value.methods?.[m.k] !== false)?.k || 'badge';
  pickMethod(pol.value?.methods?.[lg.method] === false ? first : lg.method);
}
async function pickMethod(m: string) {
  lg.method = m; lg.err = ''; stopCam();
  if (m === 'face') {
    try { stream = await navigator.mediaDevices.getUserMedia({ video: true }); setTimeout(() => { if (video.value) video.value.srcObject = stream; }, 50); lg.camErr = ''; } catch { lg.camErr = $t('mesStation.noCamera'); }
  }
}
function stopCam() { stream?.getTracks().forEach((t) => t.stop()); stream = null; }
function press(k: string) {
  if (k === 'C') lg.pin = ''; else if (k === 'B') lg.pin = lg.pin.slice(0, -1); else if (lg.pin.length < (pol.value?.pin_len || 6)) lg.pin += k;
  if (lg.code && lg.pin.length === (pol.value?.pin_len || 6)) login({ emp_code: lg.code, pin: lg.pin });
}
function faceGo() {
  let img = '';
  if (video.value && stream) { const c = document.createElement('canvas'); c.width = 320; c.height = 240; c.getContext('2d')?.drawImage(video.value, 0, 0, 320, 240); img = c.toDataURL('image/jpeg', 0.8).split(',')[1]; }
  else img = 'x'.repeat(600);          // no camera on this device: the face service (or demo matcher) decides
  login({ image: img, emp_hint: lg.hint || undefined });
}
async function readNfc() {
  try { const r = new (window as any).NDEFReader(); await r.scan(); r.onreading = (ev: any) => login({ uid: String(ev.serialNumber || '').replace(/:/g, '') }); } catch (e: any) { lg.err = String(e?.message || e); }
}
async function login(body: any) {
  lg.err = '';
  try {
    const r = await call('POST', '/api/mes/terminal/login', { method: lg.method, terminal: agent.code || undefined, workstations: props.wsCodes.join(','), ...body }, true);
    ElMessage.success(r.msg); lg.open = false; stopCam(); emit('employee', r.employee.id); emit('reload');
    setTimeout(() => openPrecheck(), 300);
  } catch (e: any) { lg.err = e?.message || String(e); lg.pin = ''; }
}
// ---- pre-check / start ----
function curOp() { return props.d?.machines?.find((m: any) => m.current)?.current || null; }
async function openPrecheck(m?: any) {
  const op = m?.current || curOp();
  pc.workstation = m?.workstation || props.wsCodes[0];
  pc.op = op; pc.explain = ''; pc.r = null; pc.open = true;
  pc.r = await post('/api/mes/precheck', { station: m?.workstation || props.wsCodes[0], wo_op: op?.id, employee: props.empId || emp.value?.id });
}
async function explain() { const r = await post(`/api/mes/precheck/${pc.r.id}/explain`, {}); pc.explain = r.text; }
async function startOp() {
  try { const r = await call('POST', `/api/e/wo_op/${pc.op.id}/do/start`, { ...terminalContext(pc.workstation), station: pc.workstation }, true); ElMessage.success(r.msg); pc.open = false; emit('reload'); }
  catch (e: any) { ElMessage.error(e?.message || String(e)); }
}
// ---- reject / pause ----
const terminalContext = (workstation: string) => ({ source: 'terminal', employee: props.empId || emp.value?.id, workstation });
function openReject(m: any) { Object.assign(rs, { open: true, workstation: m.workstation, mode: 'reject', op: m.current, title: m.current.work_order_code, reason: '' }); }
function openPause(m: any) { Object.assign(rs, { open: true, workstation: m.workstation, mode: 'pause', op: m.current, title: '', reason: '', min: 30 }); }
async function acceptOp(m: any) { const r = await post(`/api/e/wo_op/${m.current.id}/do/accept`, terminalContext(m.workstation)); ElMessage.success(r.msg); emit('reload'); }
async function resume(m: any) { const r = await post(`/api/e/wo_op/${m.current.id}/do/resume`, terminalContext(m.workstation)); ElMessage.success(r.msg); emit('reload'); }
async function doReason() {
  const body = rs.mode === 'reject' ? { reason: rs.reason } : { category: rs.reason, expect_min: rs.min };
  const r = await post(`/api/e/wo_op/${rs.op.id}/do/${rs.mode}`, { ...body, ...terminalContext(rs.workstation) }); ElMessage.success(r.msg); rs.open = false; emit('reload');
}
// ---- handover ----
async function openHandover() {
  Object.assign(ho, { open: true, step: 0, f: null, items: [], to: null, code: '', summary: '', id: null, pending: [] });
  const [f, pend] = await Promise.all([post('/api/mes/handover/prefill', { workstations: props.wsCodes.join(','), employee: props.empId || emp.value?.id }),
    get('/api/e/shift_handover?f_status=handed&size=20')]);
  ho.f = f; ho.items = f.items.map((x: any) => ({ ...x }));
  ho.pending = pend.items.filter((h: any) => (h.workstations || '').split(',').some((w: string) => props.wsCodes.includes(w)) || h.to_emp === (props.empId || emp.value?.id));
}
async function submitHo() {
  const r = await post('/api/mes/handover', { workstations: props.wsCodes.join(','), from_emp: props.empId || emp.value?.id, to_emp: ho.to, items: ho.items, submit: true });
  const h = await get('/api/e/shift_handover/' + r.id);
  Object.assign(ho, { step: 2, code: r.code, id: r.id, summary: h.item.summary });
}
async function accept(h: any) { const r = await post(`/api/e/shift_handover/${h.id}/do/confirm`, {}); ElMessage.success(r.msg); ho.pending = ho.pending.filter((x: any) => x.id !== h.id); ho.step = 3; }
// ---- me ----
async function openMe() { me.open = true; me.tab = 'perf'; loadPerf(); }
async function loadPerf() { me.perf = await get(`/api/mes/me/perf?employee=${props.empId || emp.value?.id || 0}&metric=${me.metric}`, true).catch(() => null); }
function applyFont() { wr(K_FONT, me.font); (document.body.style as any).zoom = me.font; }
function saveSound() { wr(K_SOUND, me.sound ? '1' : '0'); }
async function logout() {
  const e = props.empId || emp.value?.id; if (!e) { me.open = false; return; }
  const r = await post('/api/mes/terminal/logout', { employee: e, terminal: agent.code || undefined, workstations: props.wsCodes.join(',') }); ElMessage.success(r.msg);
  me.open = false; emit('employee', null); emit('reload');
}
async function setPin() { const r = await post('/api/mes/login/pin', { employee: props.empId || emp.value?.id, pin: me.pin }); ElMessage.success(r.msg); me.pin = ''; }
// ---- work instructions ----
async function openEsop() { es.items = (await get(`/api/mes/esop/station?ws=${props.wsCodes.join(',')}&employee=${props.empId || emp.value?.id || 0}`)).items; es.open = true; }
async function readDoc(x: any) { await post('/api/mes/esop/read', { doc: x.id, employee: props.empId || emp.value?.id }); x.status = 'read'; }
// ---- terminal agent ----
function loadAgent() { try { Object.assign(agent, JSON.parse(rd(K_TERM) || '{}')); } catch { /* */ } }
async function activate() {
  const r = await post('/api/mes/terminal/activate', { code: me.code.trim(), model: navigator.userAgent.slice(0, 60), version: APP_VER });
  Object.assign(agent, { code: r.terminal, token: r.token, tpl: r.ui_tpl }); wr(K_TERM, JSON.stringify({ code: r.terminal, token: r.token, tpl: r.ui_tpl })); ElMessage.success(r.terminal); beat();
}
async function beat() {
  if (!agent.code || !agent.token) return;
  const mem = (performance as any).memory;
  try {
    const r = await call('POST', '/api/mes/terminal/heartbeat', { terminal: agent.code, token: agent.token, version: APP_VER, user: emp.value?.name || '',
      health: { mem: mem ? Math.round(mem.usedJSHeapSize / mem.jsHeapSizeLimit * 100) : null, net: (navigator as any).connection?.effectiveType || '', ua: navigator.userAgent.slice(0, 80), screen: `${screen.width}x${screen.height}` } }, true);
    agent.locked = r.locked; agent.tpl = r.ui_tpl;
    for (const c of r.commands) await runCmd(c);
  } catch { /* offline: the server marks the terminal offline after the timeout */ }
}
async function runCmd(c: any) {
  let result: any = 'ok';
  if (c.cmd === 'lock') agent.locked = true;
  else if (c.cmd === 'unlock') agent.locked = false;
  else if (c.cmd === 'diagnose') result = { ua: navigator.userAgent, online: navigator.onLine, lang: navigator.language, screen: `${screen.width}x${screen.height}`, ws: props.wsCodes, t: new Date().toISOString() };
  else if (c.cmd === 'logs') result = agent.logs.slice(-200).join('\n') || 'no logs';
  else if (c.cmd === 'policy') { pol.value = (await get('/api/mes/login/policy', true).catch(() => null))?.policy; result = 'policy v' + (pol.value?.version ?? '?'); }
  await call('POST', '/api/mes/terminal/cmd_result', { terminal: agent.code, token: agent.token, id: c.id, ok: true, result }, true).catch(() => undefined);
  if (c.cmd === 'restart' || c.cmd === 'push_ver') setTimeout(() => location.reload(), 500);
}
const origErr = console.error;
onMounted(() => {
  loadAgent(); applyFont();
  console.error = (...a: any[]) => { agent.logs.push(new Date().toISOString() + ' ' + a.map(String).join(' ')); if (agent.logs.length > 500) agent.logs.shift(); origErr(...a); };
  beat(); hb = window.setInterval(beat, 60000);
});
onUnmounted(() => { clearInterval(hb); stopCam(); console.error = origErr; (document.body.style as any).zoom = ''; });
defineExpose({ openLogin, openPrecheck, acceptOp, openReject, openPause, resume, openHandover, openMe, openEsop });
</script>

<style scoped>
.meth { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; }
.mb { min-height: 64px; border: 2px solid var(--hm-border); border-radius: var(--hm-r-md); background: var(--hm-surface); font: inherit; font-size: 16px; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 4px; cursor: pointer; }
.mb.on { border-color: var(--hm-primary); background: var(--hm-primary-soft); } .mb:disabled { opacity: .4; cursor: not-allowed; }
.pane { margin-top: 12px; } .vid { width: 100%; max-height: 260px; background: #111; border-radius: var(--hm-r-md); }
.pin { font-size: 34px; letter-spacing: 10px; text-align: center; margin: 12px 0; }
.pad { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; } .pk { height: 60px; font-size: 24px; border: 1px solid var(--hm-border-strong); border-radius: var(--hm-r-md); background: var(--hm-surface); cursor: pointer; }
.err { margin-top: 10px; padding: 10px; border-radius: var(--hm-r-sm); background: var(--hm-fault-soft); color: var(--hm-fault-ink); font-weight: 500; }
.res { font-size: 22px; font-weight: 700; margin: 6px 0 10px; } .res.r-pass { color: var(--hm-run-ink); } .res.r-warn { color: var(--hm-idle-ink); } .res.r-fail { color: var(--hm-fault-ink); }
.it { display: flex; gap: 10px; padding: 8px 0; border-bottom: 1px solid var(--hm-hairline); }
.ic { width: 28px; height: 28px; border-radius: 50%; display: inline-flex; align-items: center; justify-content: center; font-weight: 700; flex: none; color: #fff; background: var(--hm-run); }
.s-warn .ic { background: var(--hm-idle); } .s-fail .ic { background: var(--hm-fault); }
.ex { margin-top: 10px; padding: 10px; background: var(--hm-primary-soft); border-radius: var(--hm-r-sm); }
.chips { display: flex; flex-wrap: wrap; gap: 8px; margin: 10px 0; }
.chip { border: 1px solid var(--hm-border-strong); background: var(--hm-surface); border-radius: var(--hm-r-pill); padding: 12px 18px; font: inherit; font-size: 16px; cursor: pointer; }
.chip.on { border-color: var(--hm-primary); background: var(--hm-primary-soft); color: var(--hm-primary); font-weight: 600; }
.st { display: flex; height: 56px; border: 1px solid var(--hm-border-strong); border-radius: var(--hm-r-md); overflow: hidden; max-width: 260px; }
.st button { width: 56px; border: 0; background: var(--hm-surface-2); font-size: 24px; cursor: pointer; } .st input { flex: 1; min-width: 0; border: 0; text-align: center; font-size: 24px; }
.steps { margin-bottom: 12px; }
.kv4 { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin: 8px 0; } .kv4 dt { font-size: var(--hm-fs-xs); color: var(--hm-text-3); } .kv4 dd { margin: 0; font-size: 26px; font-weight: 600; }
.hi { display: flex; gap: 6px; align-items: center; margin-bottom: 6px; }
.lnk { border: 0; background: none; color: var(--hm-primary); cursor: pointer; font: inherit; padding: 4px; }
.done { font-size: 18px; margin: 10px 0; } .pend { margin-top: 12px; }
.spot { display: flex; gap: 12px; align-items: center; justify-content: space-between; padding: 10px 0; border-bottom: 1px solid var(--hm-hairline); } .sb { flex: none; }
.exc { margin-top: 4px; color: var(--hm-text-2); white-space: pre-wrap; max-height: 140px; overflow: auto; }
.rk { display: grid; grid-template-columns: 36px 1fr auto; gap: 8px; padding: 6px 4px; border-bottom: 1px solid var(--hm-hairline); } .rk.me { background: var(--hm-primary-soft); font-weight: 600; }
.ti { display: grid; grid-template-columns: 130px 1fr; gap: 4px 10px; } .ti dt { color: var(--hm-text-3); } .ti dd { margin: 0; }
.act { display: flex; gap: 8px; margin-top: 6px; }
.okt { color: var(--hm-run-ink); font-weight: 600; } .bad { color: var(--hm-fault-ink); font-weight: 600; }
.lock { position: fixed; inset: 0; z-index: 5000; background: rgba(10, 14, 20, .92); color: #fff; display: flex; align-items: center; justify-content: center; text-align: center; }
.muted { color: var(--hm-text-3); }
.big { min-height: 56px; border-radius: var(--hm-r-md); border: 1px solid var(--hm-border-strong); background: var(--hm-surface); font: inherit; font-size: 18px; font-weight: 600; cursor: pointer; padding: 0 20px; }
.big.primary { background: var(--hm-primary); border-color: var(--hm-primary); color: #fff; } .big.danger { background: var(--hm-fault); border-color: var(--hm-fault); color: #fff; }
.big.ok { background: var(--hm-run); border-color: var(--hm-run); color: #fff; } .big:disabled { opacity: .5; cursor: not-allowed; }
</style>
