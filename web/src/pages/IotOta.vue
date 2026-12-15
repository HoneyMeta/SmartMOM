<template>
  <div class="page" data-test="iot-ota">
    <HmPageHead :title="$t('iotNav.ota')" :sub="$t('iot.otaSub')">
      <el-button type="primary" data-test="iot-ota-new" @click="openTask"><el-icon><Plus /></el-icon>{{ $t('iot.newTask') }}</el-button>
      <el-button data-test="iot-fw-new" @click="openFw"><el-icon><Upload /></el-icon>{{ $t('iot.newFw') }}</el-button>
    </HmPageHead>
    <el-tabs v-model="tab">
      <el-tab-pane :label="$t('iot.tasks')" name="tasks">
        <HmCard flush>
          <el-table :data="data?.tasks || []" size="small" highlight-current-row data-test="iot-ota-tasks" @row-click="openDetail">
            <el-table-column :label="$t('iot.code')" width="140"><template #default="{ row }"><span class="hm-mono">{{ row.code }}</span></template></el-table-column>
            <el-table-column prop="name" :label="$t('iot.name')" min-width="170" />
            <el-table-column :label="$t('iot.firmware')" min-width="150"><template #default="{ row }">{{ row.firmware__label }}</template></el-table-column>
            <el-table-column :label="$t('iot.scope')" width="110"><template #default="{ row }">{{ enumLab('thing_ota', 'scope', row.scope) }}</template></el-table-column>
            <el-table-column :label="$t('iot.status')" width="90"><template #default="{ row }"><HmTag :tone="OTA_TONE[row.status] || 'neutral'">{{ enumLab('thing_ota', 'status', row.status) }}</HmTag></template></el-table-column>
            <el-table-column :label="$t('iot.progress')" min-width="190"><template #default="{ row }">
              <div class="pg"><el-progress :percentage="row.total ? Math.round(((row.ok || 0) + (row.failed || 0)) / row.total * 100) : 0" :stroke-width="8" :status="row.failed ? 'warning' : row.status === 'done' ? 'success' : undefined" />
                <span class="small t3">{{ $t('iot.otaCounts', [row.ok || 0, row.failed || 0, row.running || 0, row.total || 0]) }}</span></div></template></el-table-column>
            <el-table-column :label="$t('iot.startedAt')" width="120"><template #default="{ row }">{{ short(row.started_at) }}</template></el-table-column>
          </el-table>
          <HmEmpty v-if="data && !data.tasks.length" plain :title="$t('iot.noTasks')" />
        </HmCard>
      </el-tab-pane>
      <el-tab-pane :label="$t('iot.fwPackages')" name="fw">
        <HmCard flush>
          <el-table :data="data?.firmware || []" size="small" data-test="iot-fw-list">
            <el-table-column prop="code" :label="$t('iot.code')" width="80" />
            <el-table-column :label="$t('iot.product')" min-width="140"><template #default="{ row }">{{ row.product__label }}</template></el-table-column>
            <el-table-column prop="version" :label="$t('iot.version')" width="100" />
            <el-table-column prop="name" :label="$t('iot.name')" min-width="150" />
            <el-table-column :label="$t('iot.file')" min-width="200"><template #default="{ row }">
              <span v-if="row.file_name">{{ row.file_name }} · {{ kb(row.size) }} <span class="hm-mono small t3" :title="row.sha256">{{ String(row.sha256 || '').slice(0, 12) }}…</span></span>
              <span v-else class="t3">{{ $t('iot.noFile') }}</span></template></el-table-column>
            <el-table-column :label="$t('iot.status')" width="90"><template #default="{ row }"><HmTag :tone="row.status === 'released' ? 'ok' : 'neutral'">{{ enumLab('thing_firmware', 'status', row.status) }}</HmTag></template></el-table-column>
            <el-table-column width="200" fixed="right"><template #default="{ row }">
              <el-button v-if="row.status === 'draft'" link type="primary" size="small" :data-test="`iot-fw-upload-${row.code}`" @click="pickFile(row)">{{ $t('iot.uploadFile') }}</el-button>
              <el-button v-if="row.status === 'draft' && row.sha256" link type="primary" size="small" :data-test="`iot-fw-release-${row.code}`" @click="fwAct(row, 'release')">{{ $t('iot.release') }}</el-button>
              <el-button v-if="row.status === 'released'" link size="small" @click="fwAct(row, 'obsolete')">{{ $t('iot.obsolete') }}</el-button>
              <el-button v-if="row.sha256" link size="small" @click="download(row)">{{ $t('iot.download') }}</el-button></template></el-table-column>
          </el-table>
        </HmCard>
      </el-tab-pane>
    </el-tabs>
    <input ref="fileIn" type="file" style="display: none" @change="onFile" />

    <!-- task detail -->
    <el-drawer v-model="showDetail" :title="det ? `${det.item.code} ${det.item.name}` : ''" size="760px" data-test="iot-ota-detail">
      <template v-if="det">
        <div class="row mb">
          <HmTag :tone="OTA_TONE[det.item.status] || 'neutral'">{{ enumLab('thing_ota', 'status', det.item.status) }}</HmTag>
          <span>{{ det.item.firmware__label }}</span>
          <span class="sp" />
          <el-button v-if="det.item.status === 'draft'" type="primary" size="small" data-test="iot-ota-start" @click="taskAct('start')">{{ $t('iot.start') }}</el-button>
          <el-button v-if="det.item.status === 'running'" size="small" type="danger" plain data-test="iot-ota-cancel" @click="taskAct('cancel')">{{ $t('iot.cancelTask') }}</el-button>
          <el-button v-if="det.items.some((x: any) => ['failed', 'timeout', 'cancelled'].includes(x.state))" size="small" data-test="iot-ota-retry" @click="taskAct('retry')">{{ $t('iot.retryFailed') }}</el-button>
        </div>
        <el-table :data="det.items" size="small" data-test="iot-ota-items">
          <el-table-column :label="$t('iot.device')" min-width="150"><template #default="{ row }">{{ row.device__label }}</template></el-table-column>
          <el-table-column :label="$t('iot.version')" width="130"><template #default="{ row }">{{ row.from_ver || '—' }} → {{ row.to_ver }}</template></el-table-column>
          <el-table-column :label="$t('iot.state')" width="90"><template #default="{ row }"><HmTag :tone="OTA_TONE[row.state] || 'neutral'">{{ enumLab('thing_ota_item', 'state', row.state) }}</HmTag></template></el-table-column>
          <el-table-column :label="$t('iot.progress')" width="130"><template #default="{ row }"><el-progress :percentage="row.progress || 0" :stroke-width="8" /></template></el-table-column>
          <el-table-column prop="attempts" :label="$t('iot.attempts')" width="60" align="right" />
          <el-table-column prop="msg" :label="$t('iot.detail')" min-width="140" show-overflow-tooltip />
        </el-table>
        <p class="small t3">{{ $t('iot.otaNote') }}</p>
      </template>
    </el-drawer>

    <!-- new task -->
    <el-dialog v-model="showTask" :title="$t('iot.newTask')" width="560px" data-test="iot-ota-dlg">
      <el-form label-width="110px" size="small">
        <el-form-item :label="$t('iot.name')"><el-input v-model="tf.name" data-test="iot-ota-name" /></el-form-item>
        <el-form-item :label="$t('iot.firmware')"><el-select v-model="tf.firmware" style="width: 100%" data-test="iot-ota-fw" @change="loadDevs">
          <el-option v-for="f in released" :key="f.id" :label="`${f.product__label} · ${f.version}`" :value="f.id" /></el-select></el-form-item>
        <el-form-item :label="$t('iot.scope')"><el-radio-group v-model="tf.scope">
          <el-radio-button v-for="o in enumOpts('thing_ota', 'scope')" :key="o.value" :value="o.value">{{ o.label }}</el-radio-button></el-radio-group></el-form-item>
        <el-form-item v-if="tf.scope === 'devices'" :label="$t('iot.devices')"><el-select v-model="tf.devices" multiple filterable style="width: 100%" data-test="iot-ota-devs">
          <el-option v-for="d in fwDevs" :key="d.id" :label="`${d.code} ${d.name} (${d.fw_version || '—'})`" :value="d.id" /></el-select></el-form-item>
        <el-form-item v-if="tf.scope === 'group'" :label="$t('iot.group')"><el-select v-model="tf.grp" style="width: 100%">
          <el-option v-for="g in groups" :key="g.id" :label="g.name" :value="g.id" /></el-select></el-form-item>
        <el-form-item :label="$t('iot.timeoutMin')"><el-input-number v-model="tf.timeout_min" :min="1" :max="1440" /></el-form-item>
        <el-form-item :label="$t('iot.maxRetry')"><el-input-number v-model="tf.max_retry" :min="0" :max="10" /></el-form-item>
        <el-form-item :label="$t('iot.startNow')"><el-switch v-model="tf.start" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="showTask = false">{{ $t('iot.cancel') }}</el-button>
        <el-button type="primary" :disabled="!tf.name || !tf.firmware" data-test="iot-ota-save" @click="saveTask">{{ $t('iot.save') }}</el-button></template>
    </el-dialog>

    <!-- new firmware -->
    <el-dialog v-model="showFw" :title="$t('iot.newFw')" width="520px" data-test="iot-fw-dlg">
      <el-form label-width="90px" size="small">
        <el-form-item :label="$t('iot.product')"><el-select v-model="ff.product" style="width: 100%" data-test="iot-fw-product">
          <el-option v-for="x in products" :key="x.id" :label="`${x.code} ${x.name}`" :value="x.id" /></el-select></el-form-item>
        <el-form-item :label="$t('iot.version')"><el-input v-model="ff.version" placeholder="1.0.0" data-test="iot-fw-version" /></el-form-item>
        <el-form-item :label="$t('iot.name')"><el-input v-model="ff.name" /></el-form-item>
        <el-form-item :label="$t('iot.notes')"><el-input v-model="ff.notes" type="textarea" :rows="3" /></el-form-item>
      </el-form>
      <p class="small t3">{{ $t('iot.fwNote') }}</p>
      <template #footer><el-button @click="showFw = false">{{ $t('iot.cancel') }}</el-button>
        <el-button type="primary" :disabled="!ff.product || !ff.version" data-test="iot-fw-save" @click="saveFw">{{ $t('iot.save') }}</el-button></template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
// OTA (/iot/ota): upgrade tasks (devices / group / all devices of a product) with per-device progress, start / cancel / retry; firmware packages
// (upload → SHA-256 + size, release, obsolete, download). Devices report progress over MQTT (<prefix><device>/ota/progress); the simulator steps through it.
import { computed, onMounted, onUnmounted, ref } from 'vue';
import { ElMessage } from 'element-plus';
import { $t } from '../i18n';
import { get, post, session, tok } from '../api';
import { OTA_TONE, enumLab, enumOpts, short } from '../iot/common';

const data = ref<any>(null), tab = ref('tasks'), products = ref<any[]>([]), groups = ref<any[]>([]);
const released = computed(() => (data.value?.firmware || []).filter((f: any) => f.status === 'released'));
const kb = (n: number) => (n > 1024 * 1024 ? (n / 1024 / 1024).toFixed(1) + ' MB' : Math.round((n || 0) / 1024) + ' KB');
async function load() { data.value = await get('/api/iot/ota', true); if (showDetail.value && det.value) refreshDetail(); }
let timer: any = null;
onMounted(async () => {
  load(); timer = setInterval(load, 4000);
  const r = await get('/api/iot/devices', true); products.value = r.products; groups.value = r.groups;
});
onUnmounted(() => clearInterval(timer));

// detail
const showDetail = ref(false), det = ref<any>(null);
async function openDetail(row: any) { det.value = await get(`/api/iot/ota/${row.id}`); showDetail.value = true; }
async function refreshDetail() { det.value = await get(`/api/iot/ota/${det.value.item.id}`, true).catch(() => det.value); }
async function taskAct(a: string) { const r = await post(`/api/iot/ota/${det.value.item.id}/${a}`, {}); ElMessage.success(r.msg); await refreshDetail(); load(); }

// new task
const showTask = ref(false), tf = ref<any>({}), fwDevs = ref<any[]>([]);
function openTask() { tf.value = { name: '', firmware: null, scope: 'devices', devices: [], grp: null, timeout_min: 30, max_retry: 2, start: true }; showTask.value = true; }
async function loadDevs() {
  const f = (data.value?.firmware || []).find((x: any) => x.id === tf.value.firmware);
  if (!f) return;
  fwDevs.value = (await get(`/api/iot/devices?product=${f.product}`)).items;
  if (!tf.value.name) tf.value.name = $t('iot.upgradeTo', [String(f.product__label || '').replace(/^\S+ /, ''), f.version]);
}
async function saveTask() {
  const r = await post('/api/e/thing_ota', { name: tf.value.name, firmware: tf.value.firmware, scope: tf.value.scope, devices: tf.value.devices, grp: tf.value.grp,
    timeout_min: tf.value.timeout_min, max_retry: tf.value.max_retry });
  if (tf.value.start) { const s = await post(`/api/iot/ota/${r.id}/start`, {}); ElMessage.success(s.msg); }
  showTask.value = false; await load(); openDetail({ id: r.id });
}

// firmware
const showFw = ref(false), ff = ref<any>({}), fileIn = ref<HTMLInputElement>(), fwRow = ref<any>(null);
function openFw() { ff.value = { product: null, version: '', name: '', notes: '' }; showFw.value = true; }
async function saveFw() {
  const p = products.value.find((x) => x.id === ff.value.product);
  await post('/api/e/thing_firmware', { product: ff.value.product, version: ff.value.version, name: ff.value.name || `${p?.name || ''} ${ff.value.version}`, notes: ff.value.notes });
  showFw.value = false; tab.value = 'fw'; load();
}
function pickFile(row: any) { fwRow.value = row; if (fileIn.value) { fileIn.value.value = ''; fileIn.value.click(); } }
async function onFile(ev: Event) {
  const f = (ev.target as HTMLInputElement).files?.[0];
  if (!f || !fwRow.value) return;
  const r = await fetch(`/api/iot/firmware/${fwRow.value.id}/file?filename=${encodeURIComponent(f.name)}`, { method: 'POST', body: await f.arrayBuffer(),
    headers: { 'Content-Type': 'application/octet-stream', Authorization: 'Bearer ' + session.token } });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { ElMessage.error(j.detail || r.statusText); return; }
  ElMessage.success(j.msg); load();
}
async function fwAct(row: any, a: string) { const r = await post(`/api/e/thing_firmware/${row.id}/do/${a}`, {}); ElMessage.success(r.msg); load(); }
function download(row: any) { window.open(`/api/iot/firmware/${row.id}/file?token=${tok()}`, '_blank'); }
</script>

<style scoped>
.pg { display: flex; flex-direction: column; gap: 2px; }
.row { display: flex; gap: 10px; align-items: center; }
.sp { flex: 1; }
.mb { margin-bottom: 10px; }
</style>
