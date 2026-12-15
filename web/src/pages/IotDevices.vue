<template>
  <div class="page" data-test="iot-devices">
    <!-- list -->
    <template v-if="!id">
      <HmPageHead :title="$t('iotNav.devices')" :sub="$t('iot.devSub')">
        <el-button type="primary" data-test="iot-dev-new" @click="openEdit(null)"><el-icon><Plus /></el-icon>{{ $t('iot.newDevice') }}</el-button>
        <el-button @click="router.push('/e/thing_group')"><el-icon><FolderOpened /></el-icon>{{ $t('iotNav.groups') }}</el-button>
      </HmPageHead>
      <div class="grid g4">
        <HmKpi :label="$t('iot.kDevices')" :value="L?.items.length" format="int" :loading="!L" />
        <HmKpi :label="$t('iot.kOnline')" :value="L ? L.counts.online || 0 : null" format="int" status="ok" :loading="!L" />
        <HmKpi :label="$t('iot.kOffline')" :value="L ? L.counts.offline || 0 : null" format="int" :status="L?.counts.offline ? 'bad' : ''" :loading="!L" />
        <HmKpi :label="$t('iot.kNever')" :value="L ? (L.counts.never || 0) + (L.counts.disabled || 0) : null" format="int" :loading="!L" />
      </div>
      <HmToolbar class="mt">
        <el-input v-model="q" size="small" clearable :placeholder="$t('iot.searchDev')" style="width: 220px" data-test="iot-dev-q" />
        <el-segmented v-model="st" size="small" :options="[{ label: $t('iot.all'), value: '' }, ...['online', 'offline', 'never', 'disabled'].map((v) => ({ label: enumLab('thing_device', 'state', v), value: v }))]" />
        <el-select v-model="prod" size="small" clearable :placeholder="$t('iot.product')" style="width: 180px">
          <el-option v-for="x in L?.products || []" :key="x.id" :label="x.name" :value="x.id" /></el-select>
        <el-tree-select v-model="grp" size="small" clearable check-strictly :data="groupTree" :placeholder="$t('iot.group')" style="width: 180px" />
        <template #right><el-button size="small" @click="loadList"><el-icon><Refresh /></el-icon></el-button></template>
      </HmToolbar>
      <HmCard flush class="mt-s">
        <el-table :data="filtered" size="small" v-loading="!L" data-test="iot-dev-list" @row-click="(r: any) => router.push(`/iot/devices/${r.id}`)">
          <el-table-column :label="$t('iot.code')" width="130"><template #default="{ row }"><span class="hm-mono">{{ row.code }}</span></template></el-table-column>
          <el-table-column prop="name" :label="$t('iot.name')" min-width="150" />
          <el-table-column :label="$t('iot.product')" min-width="130"><template #default="{ row }">{{ String(row.product__label || '').replace(/^\S+ /, '') }}</template></el-table-column>
          <el-table-column :label="$t('iot.state')" width="150"><template #default="{ row }">
            <HmTag :tone="STATE_TONE[row.state] || 'neutral'">{{ enumLab('thing_device', 'state', row.state) }}</HmTag><span class="small t3 ml">{{ row.age_s !== null ? ago(row.age_s) : '' }}</span></template></el-table-column>
          <el-table-column :label="$t('iot.latest')" min-width="220"><template #default="{ row }">
            <span v-for="x in row.preview" :key="x.id" class="kv">{{ x.name }} <b>{{ x.text }}</b></span>
            <HmTag v-if="row.pending" tone="amber">{{ $t('iot.pendingN', [row.pending]) }}</HmTag></template></el-table-column>
          <el-table-column :label="$t('iot.equipment')" min-width="130"><template #default="{ row }">{{ row.equipment__label || '—' }}</template></el-table-column>
          <el-table-column :label="$t('iot.group')" width="110"><template #default="{ row }">{{ String(row.grp__label || '—').replace(/^\S+ /, '') }}</template></el-table-column>
          <el-table-column prop="fw_version" :label="$t('iot.fw')" width="80" />
        </el-table>
        <HmEmpty v-if="L && !filtered.length" plain :title="$t('iot.noDevices')" />
      </HmCard>
    </template>

    <!-- detail -->
    <template v-else-if="D_">
      <HmPageHead :title="D_.item.name" :sub="`${D_.item.code} · ${D_.product?.name || ''}${D_.item.equipment__label ? ' · ' + D_.item.equipment__label : ''}`">
        <template #meta><HmTag :tone="STATE_TONE[D_.item.state] || 'neutral'" data-test="iot-dev-state">{{ enumLab('thing_device', 'state', D_.item.state) }}</HmTag>
          <span class="small t3 ml">{{ $t('iot.lastSeen', [D_.item.last_seen || '—', ago(D_.age_s)]) }}</span></template>
        <el-button @click="openEdit(D_.item)">{{ $t('iot.edit') }}</el-button>
        <el-button v-if="D_.item.equipment" @click="router.push(`/eam/iot/history?equipment=${D_.item.equipment}`)"><el-icon><TrendCharts /></el-icon>{{ $t('iot.historyCurve') }}</el-button>
        <el-button @click="router.push(`/iot/products/${D_.item.product}`)">{{ $t('iot.product') }}</el-button>
        <el-button @click="router.push('/iot/devices')">{{ $t('iot.backList') }}</el-button>
      </HmPageHead>
      <el-tabs v-model="tab" data-test="iot-dev-tabs">
        <el-tab-pane :label="$t('iot.tabShadow')" name="shadow">
          <HmCard flush>
            <el-table :data="D_.shadow" size="small" data-test="iot-shadow">
              <el-table-column :label="$t('iot.property')" min-width="140"><template #default="{ row }">{{ row.name }} <span class="hm-mono small t3">{{ row.id }}</span></template></el-table-column>
              <el-table-column :label="$t('iot.reported')" min-width="140"><template #default="{ row }"><b class="hm-num">{{ row.text ?? '—' }}</b></template></el-table-column>
              <el-table-column :label="$t('iot.reportedAt')" width="130"><template #default="{ row }">{{ short(row.reported_t) }}</template></el-table-column>
              <el-table-column :label="$t('iot.desired')" min-width="150"><template #default="{ row }">
                <template v-if="row.desired !== null && row.desired !== undefined">
                  <HmTag :tone="row.delta ? 'amber' : 'ok'">{{ show(row, row.desired) }}</HmTag>
                  <span class="small t3 ml">{{ row.desired_by }}</span>
                  <el-button v-if="canEditDev" link size="small" @click="clearDesired(row.id)">{{ $t('iot.clear') }}</el-button>
                </template><span v-else class="t3">—</span></template></el-table-column>
              <el-table-column :label="$t('iot.access')" width="96"><template #default="{ row }">{{ row.access === 'rw' ? $t('iot.rw') : $t('iot.ro') }}</template></el-table-column>
              <el-table-column width="90" fixed="right"><template #default="{ row }">
                <el-button v-if="row.access === 'rw' && D_.can_command" link type="primary" size="small" :data-test="`iot-write-${row.id}`" @click="openCmd('set', row)">{{ $t('iot.write') }}</el-button></template></el-table-column>
            </el-table>
          </HmCard>
          <p class="small t3">{{ $t('iot.shadowNote') }}</p>
        </el-tab-pane>
        <el-tab-pane :label="$t('iot.tabServices', [D_.tsl.services.length])" name="svc">
          <div class="svcs">
            <div v-for="s in D_.tsl.services" :key="s.id" class="svc">
              <div><b>{{ s.name }}</b> <span class="hm-mono small t3">{{ s.id }}</span> <HmTag v-if="s.danger" tone="bad">{{ $t('iot.danger') }}</HmTag></div>
              <div class="small t3">{{ (s.input || []).map((x: any) => x.name).join(', ') || $t('iot.noInputs') }}</div>
              <el-button size="small" :type="s.danger ? 'danger' : 'primary'" plain :disabled="!D_.can_command" :data-test="`iot-invoke-${s.id}`" @click="openCmd('invoke', s)">{{ $t('iot.invoke') }}</el-button>
            </div>
            <HmEmpty v-if="!D_.tsl.services.length" compact :title="$t('iot.noServices')" />
          </div>
        </el-tab-pane>
        <el-tab-pane :label="$t('iot.tabEvents')" name="ev">
          <HmCard flush>
            <el-table :data="D_.events" size="small" data-test="iot-dev-events">
              <el-table-column :label="$t('iot.time')" width="140"><template #default="{ row }">{{ short(row.t) }}</template></el-table-column>
              <el-table-column :label="$t('iot.event')" min-width="130"><template #default="{ row }"><HmTag :tone="LEVEL_TONE[row.level] || 'neutral'">{{ row.name }}</HmTag></template></el-table-column>
              <el-table-column :label="$t('iot.data')" min-width="220"><template #default="{ row }"><span class="hm-mono small">{{ JSON.stringify(row.data || {}) }}</span></template></el-table-column>
              <el-table-column prop="source" :label="$t('iot.source')" width="90" />
            </el-table>
          </HmCard>
        </el-tab-pane>
        <el-tab-pane :label="$t('iot.tabCmds')" name="cmd">
          <HmCard flush><CmdTable :rows="D_.commands" /></HmCard>
        </el-tab-pane>
        <el-tab-pane :label="$t('iot.tabAccess')" name="access">
          <div class="grid split">
            <HmCard :title="$t('iot.credTitle')">
              <template v-if="D_.product?.protocol === 'mqtt'">
                <p v-if="D_.cred" class="small">{{ $t('iot.credInfo', [D_.cred.username, D_.cred.rotated_at || D_.cred.created_at, D_.cred.last_auth_at || '—', D_.cred.last_auth_ok === false ? $t('iot.authFail') : $t('iot.authOk')]) }}</p>
                <p v-else class="small t3">{{ $t('iot.noCred') }}</p>
                <el-button v-if="D_.can_cred" type="primary" size="small" data-test="iot-cred-make" @click="makeCred">{{ D_.cred ? $t('iot.rotateCred') : $t('iot.makeCred') }}</el-button>
                <el-popconfirm v-if="D_.can_cred && D_.cred" :title="$t('iot.revokeQ')" @confirm="revokeCred"><template #reference><el-button size="small" type="danger" plain>{{ $t('iot.revoke') }}</el-button></template></el-popconfirm>
                <div v-if="secret" class="secret" data-test="iot-cred-secret">
                  <el-alert type="warning" :closable="false" show-icon :title="$t('iot.secretOnce')" />
                  <dl><dt>{{ $t('iot.username') }}</dt><dd class="hm-mono">{{ secret.username }}</dd><dt>{{ $t('iot.password') }}</dt><dd class="hm-mono">{{ secret.password }}</dd>
                    <dt>{{ $t('iot.broker') }}</dt><dd class="hm-mono">{{ secret.broker || '—' }}</dd></dl>
                </div>
              </template>
              <p v-else class="small t3">{{ D_.product?.protocol === 'tags' ? $t('iot.accessTags') : $t('iot.accessSim') }}</p>
            </HmCard>
            <HmCard :title="$t('iot.topicsTitle')">
              <table class="tp"><tr v-for="(t, k) in D_.topics" :key="k"><td>{{ k }}</td><td class="hm-mono">{{ t }}</td></tr></table>
              <p class="small t3">{{ $t('iot.linkIs', [D_.link.connected ? $t('iot.connected') : $t('iot.notConnected'), D_.link.url || D_.link.status || '—']) }}</p>
            </HmCard>
          </div>
        </el-tab-pane>
        <el-tab-pane :label="$t('iot.tabDebug')" name="debug">
          <HmCard :title="$t('iot.debugTitle')" :sub="$t('iot.debugSub')">
            <el-form label-width="90px" size="small">
              <el-form-item :label="$t('iot.props')"><el-input v-model="dbgProps" type="textarea" :rows="3" class="hm-mono" :placeholder="dbgPh" data-test="iot-debug-props" /></el-form-item>
              <el-form-item :label="$t('iot.event')"><el-select v-model="dbgEvent" clearable style="width: 220px"><el-option v-for="e in D_.tsl.events" :key="e.id" :label="`${e.name} (${e.id})`" :value="e.id" /></el-select></el-form-item>
              <el-form-item><el-button type="primary" :disabled="!canEditDev" data-test="iot-debug-send" @click="debugSend">{{ $t('iot.debugSend') }}</el-button></el-form-item>
            </el-form>
          </HmCard>
        </el-tab-pane>
        <el-tab-pane v-if="D_.ota.length" :label="$t('iot.tabOta')" name="ota">
          <HmCard flush>
            <el-table :data="D_.ota" size="small">
              <el-table-column :label="$t('iot.task')" min-width="160"><template #default="{ row }">{{ row.task__label }}</template></el-table-column>
              <el-table-column :label="$t('iot.version')" width="150"><template #default="{ row }">{{ row.from_ver || '—' }} → {{ row.to_ver }}</template></el-table-column>
              <el-table-column :label="$t('iot.state')" width="100"><template #default="{ row }"><HmTag :tone="OTA_TONE[row.state] || 'neutral'">{{ enumLab('thing_ota_item', 'state', row.state) }}</HmTag></template></el-table-column>
              <el-table-column :label="$t('iot.progress')" width="140"><template #default="{ row }"><el-progress :percentage="row.progress || 0" :stroke-width="8" /></template></el-table-column>
              <el-table-column prop="msg" :label="$t('iot.detail')" min-width="140" />
            </el-table>
          </HmCard>
        </el-tab-pane>
        <el-tab-pane v-if="D_.videos.length" :label="$t('iot.tabVideo')" name="video">
          <div class="vids"><div v-for="v in D_.videos" :key="v.id"><b>{{ v.name }}</b><VideoPlayer :ch="v" :player="player" /></div></div>
        </el-tab-pane>
      </el-tabs>
      <CommandDialog v-model="showCmd" :device="D_.item" :kind="cmdKind" :def="cmdDef" :current="cmdCur" @done="onCmdDone" />
    </template>
    <el-skeleton v-else :rows="6" animated />

    <!-- device basic info -->
    <el-dialog v-model="showEdit" :title="ef.id ? $t('iot.editDevice') : $t('iot.newDevice')" width="540px" data-test="iot-dev-dlg">
      <el-form label-width="100px" size="small">
        <el-form-item :label="$t('iot.code')"><el-input v-model="ef.code" :disabled="!!ef.id" :placeholder="$t('iot.devCodePh')" data-test="iot-dev-code" /></el-form-item>
        <el-form-item :label="$t('iot.name')"><el-input v-model="ef.name" data-test="iot-dev-name" /></el-form-item>
        <el-form-item :label="$t('iot.product')"><el-select v-model="ef.product" style="width: 100%" :disabled="!!ef.id" data-test="iot-dev-product">
          <el-option v-for="x in products" :key="x.id" :label="`${x.code} ${x.name}`" :value="x.id" /></el-select></el-form-item>
        <el-form-item :label="$t('iot.equipment')"><RefSelect v-model="ef.equipment" entity="equipment" :label="ef.equipment__label" /></el-form-item>
        <el-form-item :label="$t('iot.group')"><el-tree-select v-model="ef.grp" clearable check-strictly :data="groupTree" style="width: 100%" /></el-form-item>
        <el-form-item :label="$t('iot.location')"><el-input v-model="ef.location" /></el-form-item>
        <el-form-item :label="$t('iot.enabled')"><el-switch v-model="ef.enabled" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="showEdit = false">{{ $t('iot.cancel') }}</el-button>
        <el-button type="primary" :disabled="!ef.code || !ef.name || !ef.product" data-test="iot-dev-save" @click="saveDevice">{{ $t('iot.save') }}</el-button></template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
// Devices (/iot/devices, /iot/devices/:id): list with state (data freshness), latest values, pending desired values; detail with the device shadow
// (reported vs desired, write a property), services (invoke), events, commands, MQTT access (credential shown once, rotate / revoke; topics),
// debugging (report properties / an event as if the device sent them), OTA history, linked camera channels.
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { ElMessage } from 'element-plus';
import { $t } from '../i18n';
import { del, get, post, put } from '../api';
import { can } from '../perm';
import RefSelect from '../components/RefSelect.vue';
import CommandDialog from '../iot/CommandDialog.vue';
import CmdTable from '../iot/CmdTable.vue';
import VideoPlayer from '../iot/VideoPlayer.vue';
import { LEVEL_TONE, OTA_TONE, STATE_TONE, ago, enumLab, short, show } from '../iot/common';

const route = useRoute(), router = useRouter();
const id = computed(() => (route.params.id ? +route.params.id : 0));
const L = ref<any>(null), q = ref(''), st = ref(''), prod = ref<any>(null), grp = ref<any>(null);
const D_ = ref<any>(null), tab = ref(String(route.query.tab || 'shadow')), player = ref<any>({ hls_js: '', flv_js: '' });
const canEditDev = computed(() => can('iot.thing_device.update'));
const products = ref<any[]>([]), groups = ref<any[]>([]);
const groupTree = computed(() => {
  const by = (pid: any): any[] => groups.value.filter((g) => (g.parent || null) === pid).map((g) => ({ value: g.id, label: g.name, children: by(g.id) }));
  return by(null);
});
const filtered = computed(() => (L.value?.items || []).filter((d: any) => (!st.value || d.state === st.value) && (!prod.value || d.product === prod.value)
  && (!q.value || `${d.code} ${d.name} ${d.equipment__label || ''} ${d.location || ''}`.toLowerCase().includes(q.value.toLowerCase()))));
async function loadList() {
  L.value = await get('/api/iot/devices' + (grp.value ? `?group=${grp.value}` : ''));
  groups.value = L.value.groups; products.value = L.value.products;
}
watch(grp, () => { if (!id.value) loadList(); });
async function load() {
  D_.value = await get(`/api/iot/devices/${id.value}`);
  if (D_.value.videos.length && !player.value.hls_js) player.value = (await get('/api/iot/videos', true)).player;
}
let timer: any = null;
function tick() { if (id.value) load().catch(() => {}); else loadList().catch(() => {}); }
watch(id, () => { D_.value = null; tick(); });
onMounted(async () => {
  tick(); timer = setInterval(tick, 5000);
  if (!products.value.length) { const r = await get('/api/iot/devices', true).catch(() => null); if (r) { groups.value = r.groups; products.value = r.products; } }
});
onUnmounted(() => clearInterval(timer));

// create / edit
const showEdit = ref(false), ef = ref<any>({});
function openEdit(row: any) { ef.value = row ? { ...row } : { code: '', name: '', product: prod.value || null, enabled: true, grp: grp.value || null }; showEdit.value = true; }
async function saveDevice() {
  const b = { code: ef.value.code, name: ef.value.name, product: ef.value.product, equipment: ef.value.equipment || null, grp: ef.value.grp || null, location: ef.value.location,
    enabled: ef.value.enabled !== false };
  if (ef.value.id) { await put(`/api/e/thing_device/${ef.value.id}`, b); showEdit.value = false; load(); }
  else { const r = await post('/api/e/thing_device', b); showEdit.value = false; router.push(`/iot/devices/${r.id}`); }
}

// commands
const showCmd = ref(false), cmdKind = ref<'set' | 'invoke'>('set'), cmdDef = ref<any>(null), cmdCur = ref<any>(undefined);
function openCmd(kind: 'set' | 'invoke', def: any) { cmdKind.value = kind; cmdDef.value = def; cmdCur.value = kind === 'set' ? def.reported : undefined; showCmd.value = true; }
function onCmdDone() { load(); }
async function clearDesired(ident: string) { await del(`/api/iot/devices/${id.value}/desired/${ident}`); load(); }

// credentials
const secret = ref<any>(null);
async function makeCred() { secret.value = await post(`/api/iot/devices/${id.value}/cred`, {}); ElMessage.warning(secret.value.msg); load(); }
async function revokeCred() { const r = await del(`/api/iot/devices/${id.value}/cred`); secret.value = null; ElMessage.success(r.msg); load(); }

// debug
const dbgProps = ref(''), dbgEvent = ref('');
const dbgPh = computed(() => JSON.stringify(Object.fromEntries((D_.value?.tsl.properties || []).slice(0, 2).map((p: any) => [p.id, p.type === 'bool' ? true : p.min ?? 1]))));
async function debugSend() {
  let props: any = null;
  if (dbgProps.value.trim()) {
    try { props = JSON.parse(dbgProps.value); } catch { ElMessage.error($t('iot.badJson')); return; }
  }
  const r = await post(`/api/iot/devices/${id.value}/debug`, { props, event: dbgEvent.value || undefined });
  ElMessage.success(r.msg + (r.unknown?.length ? ' · ' + $t('iot.unknownProps', [r.unknown.join(', ')]) : ''));
  load();
}
</script>

<style scoped>
.ml { margin-left: 6px; }
.kv { display: inline-block; margin-right: 10px; font-size: 12px; }
.svcs { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 10px; }
.svc { border: 1px solid var(--hm-border); border-radius: var(--hm-r-md); padding: 10px 12px; display: flex; flex-direction: column; gap: 6px; align-items: flex-start; }
.secret { margin-top: 10px; }
.secret dl { display: grid; grid-template-columns: 70px 1fr; gap: 4px 10px; margin: 8px 0 0; }
.secret dt { color: var(--hm-text-3); }
.secret dd { margin: 0; word-break: break-all; }
.tp td { padding: 3px 10px 3px 0; font-size: 12px; }
.vids { display: grid; grid-template-columns: repeat(auto-fill, minmax(360px, 1fr)); gap: 12px; }
</style>
