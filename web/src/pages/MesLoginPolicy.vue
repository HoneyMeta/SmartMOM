<template>
  <div class="page lp">
    <HmPageHead :title="$t('mesLogin.title')" :sub="$t('mesLogin.sub')" />
    <el-tabs v-model="tab" data-test="lp-tabs" @tab-change="load">
      <el-tab-pane :label="$t('mesLogin.methods')" name="policy" /><el-tab-pane :label="$t('mesLogin.faces')" name="faces" />
      <el-tab-pane :label="$t('mesLogin.cards')" name="cards" /><el-tab-pane :label="$t('mesLogin.log')" name="log" />
    </el-tabs>
    <template v-if="tab === 'policy' && pol">
      <HmToolbar>
        <span class="muted">{{ $t('mesLogin.version', [pol.version]) }}</span>
        <template #right>
          <el-button @click="showVers">{{ $t('mesLogin.history') }}</el-button>
          <el-button data-test="lp-push" @click="pushPol">{{ $t('mesLogin.pushToTerminals') }}</el-button>
          <el-button type="primary" data-test="lp-save" @click="savePol">{{ $t('mesLogin.save') }}</el-button>
        </template>
      </HmToolbar>
      <div class="two mt">
        <HmCard :title="$t('mesLogin.methods')">
          <div v-for="(v, k) in methods" :key="k" class="sw"><span>{{ v }}</span><el-switch v-model="pol.methods[k]" :data-test="'lp-m-' + k" /></div>
          <el-form label-width="170px" class="mt">
            <el-form-item :label="$t('mesLogin.faceUrl')"><el-input v-model="pol.face_url" placeholder="http://face-service:8080" /></el-form-item>
            <el-form-item :label="$t('mesLogin.faceThreshold')"><el-input-number v-model="pol.face_threshold" :min="0.5" :max="0.99" :step="0.01" /></el-form-item>
            <el-form-item :label="$t('mesLogin.liveness')"><el-switch v-model="pol.face_liveness" /></el-form-item>
            <el-form-item :label="$t('mesLogin.clockOnLogin')"><el-switch v-model="pol.clock_on_login" /></el-form-item>
          </el-form>
        </HmCard>
        <HmCard :title="$t('mesLogin.pinRules')">
          <el-form label-width="170px">
            <el-form-item :label="$t('mesLogin.pinLen')"><el-input-number v-model="pol.pin_len" :min="4" :max="8" /></el-form-item>
            <el-form-item :label="$t('mesLogin.maxFail')"><el-input-number v-model="pol.pin_max_fail" :min="1" :max="20" /></el-form-item>
            <el-form-item :label="$t('mesLogin.lockMin')"><el-input-number v-model="pol.lock_min" :min="1" :max="1440" /></el-form-item>
            <el-form-item :label="$t('mesLogin.pinExpire')"><el-input-number v-model="pol.pin_expire_days" :min="0" :max="3650" /></el-form-item>
            <el-form-item :label="$t('mesLogin.screenLock')"><el-input-number v-model="pol.screen_lock_min" :min="0" :max="240" /></el-form-item>
            <el-form-item :label="$t('mesLogin.autoLogout')"><el-input-number v-model="pol.auto_logout_min" :min="0" :max="1440" /></el-form-item>
          </el-form>
        </HmCard>
      </div>
    </template>
    <template v-else-if="tab === 'faces'">
      <HmToolbar><template #right><el-button type="primary" data-test="lp-face-new" @click="openCam()">{{ $t('mesLogin.collectNew') }}</el-button></template></HmToolbar>
      <HmCard flush class="mt">
        <el-table :data="faces" size="small" data-test="lp-faces">
          <el-table-column prop="employee__label" :label="$t('common.employees')" min-width="140" />
          <el-table-column :label="$t('mesLogin.state')" width="100"><template #default="{ row }"><HmTag :tone="row.state === 'ok' ? 'ok' : row.state === 'redo' ? 'warn' : 'neutral'">{{ E('face_profile', 'state', row.state) }}</HmTag></template></el-table-column>
          <el-table-column prop="photos" :label="$t('mesLogin.photos')" width="80" align="right" /><el-table-column prop="collector" :label="$t('mesLogin.collector')" width="100" />
          <el-table-column :label="$t('mesLogin.collectedAt')" width="110"><template #default="{ row }">{{ (row.collected_at || '').slice(0, 10) }}</template></el-table-column>
          <el-table-column :label="$t('mesLogin.lastMatch')" width="110"><template #default="{ row }">{{ (row.last_match || '').slice(5, 16) }}</template></el-table-column>
          <el-table-column :label="$t('mesLogin.rate')" width="90" align="right"><template #default="{ row }">{{ row.success_rate ?? '—' }}</template></el-table-column>
          <el-table-column label="" width="150"><template #default="{ row }"><el-button link type="primary" size="small" @click="openCam(row.employee)">{{ $t('mesLogin.recollect') }}</el-button>
            <el-button link size="small" @click="act('face_profile', row, 'redo')">{{ $t('mesLogin.markRedo') }}</el-button></template></el-table-column>
        </el-table>
      </HmCard>
    </template>
    <template v-else-if="tab === 'cards'">
      <HmToolbar><template #right><el-button @click="exportCards">{{ $t('mesLogin.exportList') }}</el-button><el-button type="primary" data-test="lp-card-new" @click="newCard">{{ $t('mesLogin.issueCard') }}</el-button></template></HmToolbar>
      <HmCard flush class="mt">
        <el-table :data="cards" size="small" data-test="lp-cards">
          <el-table-column prop="uid" :label="$t('mesLogin.uid')" width="150" /><el-table-column prop="employee__label" :label="$t('common.employees')" min-width="140" />
          <el-table-column prop="issued" :label="$t('mesLogin.issued')" width="110" /><el-table-column prop="expiry" :label="$t('mesLogin.expiry')" width="110" />
          <el-table-column :label="$t('common.status')" width="80"><template #default="{ row }"><HmTag :tone="row.status === 'active' ? 'ok' : 'bad'">{{ E('badge_card', 'status', row.status) }}</HmTag></template></el-table-column>
          <el-table-column :label="$t('mesLogin.lastUsed')" width="110"><template #default="{ row }">{{ (row.last_used || '').slice(5, 16) }}</template></el-table-column>
          <el-table-column label="" width="150"><template #default="{ row }">
            <el-button v-if="row.status === 'active'" link size="small" @click="act('badge_card', row, 'lost')">{{ $t('mesLogin.lost') }}</el-button>
            <el-button link type="primary" size="small" @click="reissue(row)">{{ $t('mesLogin.reissue') }}</el-button></template></el-table-column>
        </el-table>
      </HmCard>
    </template>
    <template v-else-if="tab === 'log' && lg">
      <HmCard v-if="lg.locked.length" :title="$t('mesLogin.lockedNow')" flush>
        <el-table :data="lg.locked" size="small"><el-table-column prop="name" :label="$t('common.employees')" /><el-table-column prop="locked_until" :label="$t('mesLogin.lockedUntil')" width="170" />
          <el-table-column label="" width="120"><template #default="{ row }"><el-button link type="primary" size="small" data-test="lp-unlock" @click="unlock(row.employee)">{{ $t('mesLogin.unlockNow') }}</el-button></template></el-table-column></el-table>
      </HmCard>
      <HmCard :title="$t('mesLogin.recent', [lg.fails])" flush class="mt">
        <el-table :data="lg.items" size="small" data-test="lp-log">
          <el-table-column :label="$t('common.time')" width="120"><template #default="{ row }">{{ (row.time || '').slice(5, 19) }}</template></el-table-column>
          <el-table-column prop="terminal" :label="$t('mesLogin.terminal')" width="160" /><el-table-column prop="emp_code" :label="$t('mesLogin.empNo')" width="90" />
          <el-table-column prop="name" :label="$t('common.name')" width="100" />
          <el-table-column :label="$t('common.method')" width="100"><template #default="{ row }">{{ methods[row.method] || row.method }}</template></el-table-column>
          <el-table-column prop="reason" :label="$t('mesLogin.failReason')" min-width="180" />
          <el-table-column :label="$t('common.status')" width="90"><template #default="{ row }"><HmTag :tone="row.ok ? 'ok' : 'bad'">{{ E('term_login_log', 'status', row.status) }}</HmTag></template></el-table-column>
        </el-table>
      </HmCard>
    </template>

    <el-dialog v-model="cam.open" :title="$t('mesLogin.collectFace')" width="min(560px, 96vw)" data-test="lp-cam" @closed="stopCam">
      <el-select v-model="cam.emp" filterable style="width:100%" :placeholder="$t('common.employees')"><el-option v-for="e in emps" :key="e.id" :label="`${e.code} ${e.name}`" :value="e.id" /></el-select>
      <video ref="video" class="vid" autoplay playsinline muted />
      <div class="shots"><img v-for="(s, i) in cam.shots" :key="i" :src="s" /></div>
      <p class="muted small">{{ cam.err || $t('mesLogin.camHint') }}</p>
      <template #footer><el-button @click="snap">{{ $t('mesLogin.snap') }}</el-button>
        <el-button type="primary" :disabled="!cam.emp" data-test="lp-cam-ok" @click="enroll">{{ $t('mesLogin.upload', [cam.shots.length]) }}</el-button></template>
    </el-dialog>
    <el-dialog v-model="vers.open" :title="$t('mesLogin.history')" width="min(640px, 96vw)">
      <el-table :data="vers.items" size="small"><el-table-column prop="version" :label="$t('mesLogin.ver')" width="70" /><el-table-column prop="by" :label="$t('mesLogin.by')" width="100" />
        <el-table-column :label="$t('common.time')" width="150"><template #default="{ row }">{{ row.time }}</template></el-table-column>
        <el-table-column :label="$t('mesLogin.pushed')" width="80"><template #default="{ row }">{{ row.pushed ? '✓' : '' }}</template></el-table-column><el-table-column prop="note" :label="$t('common.notes')" /></el-table>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage, ElMessageBox } from 'element-plus';
import { onMounted, reactive, ref } from 'vue';
import { ent, get, post, put, tok } from '../api';

const tab = ref('policy'), pol = ref<any>(null), methods = ref<Record<string, string>>({}), faces = ref<any[]>([]), cards = ref<any[]>([]), lg = ref<any>(null), emps = ref<any[]>([]);
const cam = reactive<any>({ open: false, emp: null, shots: [], err: '' }), vers = reactive<any>({ open: false, items: [] });
const video = ref<HTMLVideoElement | null>(null);
let stream: MediaStream | null = null;
const E = (e: string, f: string, v: any) => ent(e)?.fields.find((x: any) => x.name === f)?.enum?.[v] ?? v ?? '—';
async function load() {
  if (tab.value === 'policy') { const r = await get('/api/mes/login/policy'); pol.value = r.policy; methods.value = r.methods; }
  else if (tab.value === 'faces') faces.value = (await get('/api/e/face_profile?size=500')).items;
  else if (tab.value === 'cards') cards.value = (await get('/api/e/badge_card?size=500')).items;
  else lg.value = await get('/api/mes/login/log?hours=24');
}
async function savePol() { const note = (await ElMessageBox.prompt($t('mesLogin.changeNote'), $t('mesLogin.save'))).value; const r = await put('/api/mes/login/policy', { ...pol.value, note }); ElMessage.success($t('mesLogin.saved', [r.version])); load(); }
async function pushPol() { const r = await post('/api/mes/login/policy/push', {}); ElMessage.success(r.msg); }
async function showVers() { vers.items = (await get('/api/mes/login/policy/versions')).items; vers.open = true; }
async function act(e: string, row: any, a: string, body: any = {}) { const r = await post(`/api/e/${e}/${row.id}/do/${a}`, body); ElMessage.success(r.msg); load(); }
async function reissue(row: any) { const uid = (await ElMessageBox.prompt($t('mesLogin.newUid'), row.employee__label)).value; if (uid) await act('badge_card', row, 'reissue', { uid }); }
async function newCard() {
  const v = (await ElMessageBox.prompt($t('mesLogin.newCardAsk'), $t('mesLogin.issueCard'), { inputPlaceholder: 'E006 04A1B2C9F0' })).value || '';
  const [code, uid] = v.trim().split(/\s+/);
  const e = emps.value.find((x) => x.code === code);
  if (!e || !uid) { ElMessage.warning($t('mesLogin.newCardAsk')); return; }
  await post('/api/e/badge_card', { uid, employee: e.id }); ElMessage.success($t('common.saved')); load();
}
function exportCards() { window.open('/api/e/badge_card.csv?token=' + tok()); }
async function unlock(emp: number) { const r = await post('/api/mes/login/unlock', { employee: emp }); ElMessage.success(r.msg); load(); }
async function openCam(emp?: number) {
  Object.assign(cam, { open: true, emp: emp || null, shots: [], err: '' });
  try { stream = await navigator.mediaDevices.getUserMedia({ video: true }); setTimeout(() => { if (video.value) video.value.srcObject = stream; }, 50); } catch { cam.err = $t('mesLogin.noCamera'); }
}
function stopCam() { stream?.getTracks().forEach((t) => t.stop()); stream = null; }
function snap() {
  if (!video.value || !stream) { cam.shots.push(''); return; }
  const c = document.createElement('canvas'); c.width = 320; c.height = 240; c.getContext('2d')?.drawImage(video.value, 0, 0, 320, 240);
  cam.shots.push(c.toDataURL('image/jpeg', 0.8));
}
async function enroll() {
  const r = await post('/api/mes/login/face/enroll', { employee: cam.emp, images: cam.shots.filter(Boolean).map((s: string) => s.split(',')[1]), photos: cam.shots.length || 1 });
  ElMessage.success(r.msg); cam.open = false; load();
}
onMounted(async () => { emps.value = (await get('/api/station/options')).employees; load(); });
</script>

<style scoped>
.mt { margin-top: var(--hm-gap); } .muted { color: var(--hm-text-3); } .small { font-size: var(--hm-fs-xs); }
.two { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; } @media (max-width: 1000px) { .two { grid-template-columns: 1fr; } }
.sw { display: flex; justify-content: space-between; align-items: center; padding: 8px 0; border-bottom: 1px solid var(--hm-hairline); }
.vid { width: 100%; max-height: 300px; background: #111; border-radius: var(--hm-r-md); margin-top: 10px; }
.shots { display: flex; gap: 6px; margin-top: 6px; } .shots img { width: 80px; border-radius: 4px; }
</style>
