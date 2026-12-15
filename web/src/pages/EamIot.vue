<template>
  <div class="page" data-test="eam-iot">
    <HmPageHead :title="tab === 'history' ? $t('eamIot.historyTitle') : $t('eamIot.monitorTitle')" :sub="tab === 'history' ? $t('eamIot.historySub') : $t('eamIot.monitorSub')">
      <el-button @click="router.push('/iot/devices')"><el-icon><Cpu /></el-icon>{{ $t('iotNav.devices') }}</el-button>
      <el-button @click="router.push('/iot/external')"><el-icon><Connection /></el-icon>{{ $t('iotNav.external') }}</el-button>
      <el-button @click="router.push(tab === 'history' ? '/eam/iot/monitor' : '/eam/iot/history')">{{ tab === 'history' ? $t('eamIot.monitorTitle') : $t('eamIot.historyTitle') }}</el-button>
    </HmPageHead>

    <template v-if="tab !== 'history'">
      <div class="grid g4">
        <HmKpi :label="$t('eamIot.total')" :value="mon?.items.length" format="int" :loading="!mon" />
        <HmKpi :label="$t('eamIot.online')" :value="mon ? mon.counts.online || 0 : null" format="int" status="ok" :loading="!mon" />
        <HmKpi :label="$t('eamIot.offline')" :value="mon ? (mon.counts.offline || 0) + (mon.counts.inactive || 0) : null" format="int" :status="mon?.counts.offline ? 'warn' : ''" :loading="!mon" />
        <HmKpi :label="$t('eamIot.lastRefresh')" :value="mon?.now?.slice(11, 19)" :loading="!mon" />
      </div>
      <HmToolbar class="mt">
        <el-input v-model="q" size="small" clearable :placeholder="$t('eamIot.search')" style="width: 220px" @change="loadMon" />
        <el-segmented v-model="net" :options="[{ label: $t('eamIot.all'), value: '' }, { label: $t('eamIot.online'), value: 'online' }, { label: $t('eamIot.offline'), value: 'offline' }]" size="small" @change="loadMon" />
        <template #right><el-button size="small" @click="loadMon"><el-icon><Refresh /></el-icon></el-button></template>
      </HmToolbar>
      <HmCard flush class="mt-s">
        <el-table :data="mon?.items || []" size="small" v-loading="!mon" data-test="iot-mon">
          <el-table-column :label="$t('eamIot.equipId')" width="100"><template #default="{ row }"><span class="hm-mono">{{ row.code }}</span></template></el-table-column>
          <el-table-column prop="name" :label="$t('eamIot.equipName')" min-width="130" />
          <el-table-column :label="$t('eamIot.etype')" width="100"><template #default="{ row }">{{ etypeLab(row.etype) }}</template></el-table-column>
          <el-table-column prop="spec" :label="$t('eamIot.spec')" width="100" />
          <el-table-column prop="workshop" :label="$t('eamIot.workshop')" width="120" />
          <el-table-column prop="location" :label="$t('eamIot.location')" width="110" />
          <el-table-column :label="$t('iot.iotDevice')" width="130"><template #default="{ row }">
            <el-button v-if="row.thing_device" link type="primary" size="small" @click.stop="router.push(`/iot/devices/${row.thing_device}`)">{{ row.thing_code }}</el-button>
            <span v-else class="hm-mono">{{ row.fastbee_id || '—' }}</span></template></el-table-column>
          <el-table-column :label="$t('eamIot.lastReport')" width="140"><template #default="{ row }"><span class="hm-num">{{ row.last_report || '—' }}</span></template></el-table-column>
          <el-table-column :label="$t('eamIot.netRun')" width="150"><template #default="{ row }">
            <span class="tag-st" :class="row.net === 'online' ? 'st-ok' : 'st-offline'">{{ netLab(row.net) }}</span>
            <span class="tag-st ml" :class="'st-' + row.run">{{ runLab(row.run) }}</span></template></el-table-column>
          <el-table-column :label="$t('eamIot.latest')" min-width="200"><template #default="{ row }">
            <span v-for="(v, k) in row.latest" :key="k" class="kv">{{ k }}=<b>{{ v }}</b></span></template></el-table-column>
          <el-table-column label="" width="90" fixed="right"><template #default="{ row }">
            <el-button link type="primary" size="small" @click="router.push(`/eam/iot/history?equipment=${row.id}`)">{{ $t('eamIot.history') }}</el-button></template></el-table-column>
        </el-table>
        <HmEmpty v-if="mon && !mon.items.length" plain :title="$t('eamIot.noDevices')" :desc="$t('eamIot.noDevicesDesc')" />
      </HmCard>
    </template>

    <template v-else>
      <HmToolbar>
        <div class="rs"><RefSelect v-model="eq" entity="equipment" /></div>
        <el-select v-model="keys" multiple size="small" collapse-tags :placeholder="$t('eamIot.points')" style="width: 320px" data-test="iot-points">
          <el-option v-for="p in points" :key="p.key" :label="p.name + (p.unit ? ` (${p.unit})` : '')" :value="p.key" /></el-select>
        <el-segmented v-model="range" :options="RANGES.map((r) => ({ label: $t(`eamIot.r_${r}`), value: r }))" size="small" />
        <el-date-picker v-model="span" type="datetimerange" size="small" value-format="YYYY-MM-DD HH:mm:ss" :start-placeholder="$t('eamIot.from')" :end-placeholder="$t('eamIot.to')" style="width: 340px" />
        <el-button type="primary" size="small" :disabled="!keys.length" data-test="iot-query" @click="loadHist">{{ $t('eamIot.query') }}</el-button>
        <template #right><el-button size="small" :disabled="!keys.length" @click="exportCsv">{{ $t('eamIot.export') }}</el-button></template>
      </HmToolbar>
      <HmCard class="mt-s" :title="hist ? $t('eamIot.interval0', [hist.interval]) : ''">
        <Chart v-if="hist" :option="opt" :height="360" :ai="$t('eamIot.historyTitle')" />
        <HmEmpty v-else compact :title="$t('eamIot.pickPoints')" />
      </HmCard>
      <HmCard v-if="hist" flush class="mt">
        <el-table :data="tableRows" size="small" max-height="360">
          <el-table-column prop="t" :label="$t('eamIot.time')" width="160" />
          <el-table-column v-for="k in Object.keys(hist.series)" :key="k" :label="shortKey(k)" min-width="120" align="right"><template #default="{ row }"><span class="hm-num">{{ row[k] ?? '' }}</span></template></el-table-column>
        </el-table>
      </HmCard>
    </template>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { ent, get, tok } from '../api';
import RefSelect from '../components/RefSelect.vue';
import Chart from '../components/Chart.vue';
import './aiActions';

const route = useRoute(), router = useRouter();
const tab = computed(() => String(route.meta.tab || 'monitor'));
const mon = ref<any>(null), q = ref(''), net = ref('');
const enumOf = (e: string, f: string) => (ent(e)?.fields || []).find((x: any) => x.name === f)?.enum || {};
const etypeLab = (v: string) => enumOf('equipment', 'etype')[v] || v || '—';
const runLab = (v: string) => enumOf('equipment', 'status')[v] || v || '—';
const netLab = (v: string) => enumOf('iot_device', 'status')[v] || enumOf('thing_device', 'state')[v] || v;
async function loadMon() { mon.value = await get(`/api/eam/iot/monitor?q=${encodeURIComponent(q.value)}&status=${net.value}`); }
let timer: any = null;

// history
const RANGES = ['8h', '24h', '7d', '30d'];
const eq = ref<any>(route.query.equipment ? +route.query.equipment : null), points = ref<any[]>([]), keys = ref<string[]>([]), range = ref('24h'), span = ref<any>(null), hist = ref<any>(null);
const shortKey = (k: string) => k.split('/').slice(1).join('/') || k;
watch(eq, async (v) => {
  points.value = v ? (await get(`/api/eam/iot/points?equipment=${v}`)).items : [];
  keys.value = points.value.filter((p: any) => p.dtype === 'num').slice(0, 3).map((p: any) => p.key);
  if (keys.value.length) loadHist();
}, { immediate: false });
function rangeArgs() {
  if (span.value?.length === 2) return `start=${encodeURIComponent(span.value[0])}&end=${encodeURIComponent(span.value[1])}`;
  const h = { '8h': 8, '24h': 24, '7d': 168, '30d': 720 }[range.value] || 24;
  const e = new Date(), s = new Date(e.getTime() - h * 3600e3);
  const f = (d: Date) => new Date(d.getTime() - d.getTimezoneOffset() * 60e3).toISOString().slice(0, 19).replace('T', ' ');
  return `start=${encodeURIComponent(f(s))}&end=${encodeURIComponent(f(e))}`;
}
async function loadHist() { hist.value = await get(`/api/eam/iot/history?keys=${encodeURIComponent(keys.value.join(','))}&${rangeArgs()}`); }
function exportCsv() { window.open(`/api/eam/iot/history.csv?keys=${encodeURIComponent(keys.value.join(','))}&${rangeArgs()}&token=${tok()}`, '_blank'); }
const opt = computed(() => ({ tooltip: { trigger: 'axis' }, legend: { top: 0 }, grid: { top: 36, left: 50, right: 20 }, xAxis: { type: 'time' }, yAxis: { type: 'value', scale: true },
  series: Object.entries(hist.value?.series || {}).map(([k, pts]: any) => ({ name: shortKey(k), type: 'line', showSymbol: false, data: pts.map((p: any) => [p.t, p.v]) })) }));
const tableRows = computed(() => {
  const by: Record<string, any> = {};
  for (const [k, pts] of Object.entries(hist.value?.series || {}) as any) for (const p of pts) (by[p.t] = by[p.t] || { t: p.t })[k] = p.v;
  return Object.values(by).sort((a: any, b: any) => (a.t < b.t ? 1 : -1)).slice(0, 500);
});
watch(range, () => { span.value = null; if (keys.value.length) loadHist(); });
watch(tab, (v) => { if (v !== 'history') loadMon(); });
onMounted(async () => {
  if (tab.value === 'history') { if (eq.value) { points.value = (await get(`/api/eam/iot/points?equipment=${eq.value}`)).items; keys.value = points.value.slice(0, 3).map((p: any) => p.key); if (keys.value.length) loadHist(); } }
  else { await loadMon(); timer = setInterval(() => { if (tab.value !== 'history') loadMon(); }, 30000); }
});
onUnmounted(() => clearInterval(timer));
</script>

<style scoped>
.rs { width: 220px; }
.kv { display: inline-block; margin-right: 8px; font-size: 12px; }
.ml { margin-left: 4px; }
</style>
