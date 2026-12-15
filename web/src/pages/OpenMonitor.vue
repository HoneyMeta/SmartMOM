<template>
  <div class="page" data-test="open-monitor">
    <HmPageHead :title="$t('openMon.title')" :sub="$t('openMon.sub')">
      <el-segmented v-model="hours" :options="[{ label: '24h', value: 24 }, { label: '7d', value: 168 }, { label: '30d', value: 720 }]" @change="load" />
    </HmPageHead>
    <div class="kpis">
      <HmKpi :label="$t('openMon.calls')" :value="s.total?.calls ?? 0" />
      <HmKpi :label="$t('openMon.okPct')" :value="s.total?.ok_pct" unit="%" />
      <HmKpi :label="$t('openMon.avg')" :value="s.total?.avg_ms" unit="ms" />
      <HmKpi :label="$t('openMon.p95')" :value="s.total?.p95_ms" unit="ms" />
    </div>
    <div class="grid">
      <HmCard :title="$t('openMon.byApp')" flush>
        <table class="hm-table dense"><thead><tr><th>{{ $t('openMon.app') }}</th><th class="num">{{ $t('openMon.calls') }}</th><th class="num">{{ $t('openMon.okPct') }}</th><th class="num">P95</th></tr></thead>
          <tbody><tr v-for="a in s.apps || []" :key="a.app" :class="{ on: app === a.app }" @click="pickApp(a.app)"><td class="hm-mono">{{ a.app }}</td><td class="num">{{ a.calls }}</td><td class="num">{{ a.ok_pct }}</td><td class="num">{{ a.p95_ms }}</td></tr></tbody></table>
      </HmCard>
      <HmCard :title="$t('openMon.byApi')" flush>
        <table class="hm-table dense"><thead><tr><th>API</th><th class="num">{{ $t('openMon.calls') }}</th><th class="num">{{ $t('openMon.okPct') }}</th><th class="num">P95</th></tr></thead>
          <tbody><tr v-for="a in s.apis || []" :key="a.method + a.path"><td class="hm-mono small">{{ a.method }} {{ a.path }}</td><td class="num">{{ a.calls }}</td><td class="num">{{ a.ok_pct }}</td><td class="num">{{ a.p95_ms }}</td></tr></tbody></table>
      </HmCard>
    </div>
    <HmCard :title="$t('openMon.topology')">
      <HmEmpty v-if="!topo.nodes?.length" compact :title="$t('openMon.noCalls')" />
      <svg v-else :viewBox="`0 0 900 ${svgH}`" class="topo" data-test="topology">
        <line v-for="(e, i) in topo.edges" :key="i" :x1="pos[e.from]?.x + 150" :y1="pos[e.from]?.y + 12" :x2="pos[e.to]?.x" :y2="pos[e.to]?.y + 12" :stroke-width="Math.min(6, 1 + Math.log2(e.calls + 1))" class="edge"><title>{{ e.calls }}</title></line>
        <g v-for="n in topo.nodes" :key="n.id" :transform="`translate(${pos[n.id].x},${pos[n.id].y})`"><rect width="150" height="24" rx="5" :class="'n ' + n.kind" /><text x="8" y="16">{{ n.label }}</text></g>
      </svg>
    </HmCard>
    <HmCard :title="$t('openMon.deliveries')">
      <div class="bar"><el-select v-model="appId" filterable clearable :placeholder="$t('openMon.pickApp')" style="width:260px" @change="loadDel"><el-option v-for="a in apps" :key="a.id" :label="a.code + ' ' + a.name" :value="a.id" /></el-select>
        <el-button link type="primary" @click="router.push('/e/api_call_log')">{{ $t('openMon.logs') }}</el-button></div>
      <table v-if="del.length" class="hm-table dense"><thead><tr><th>{{ $t('openMon.event') }}</th><th>{{ $t('openMon.doc') }}</th><th>{{ $t('openMon.status') }}</th><th class="num">{{ $t('openMon.attempts') }}</th><th>{{ $t('openMon.error') }}</th><th /></tr></thead>
        <tbody><tr v-for="x in del" :key="x.id"><td class="hm-mono small">{{ x.ev }}</td><td>{{ x.doc_code }}</td><td><HmTag :tone="x.status === 'dead' ? 'bad' : x.status === 'sent' ? 'ok' : 'warn'">{{ x.status }}</HmTag></td>
          <td class="num">{{ x.attempts }}</td><td class="small">{{ x.last_error }}</td><td><el-button v-if="x.status !== 'sent'" link size="small" type="primary" @click="retry(x)">{{ $t('openMon.retry') }}</el-button></td></tr></tbody></table>
      <HmEmpty v-else compact :title="$t('openMon.noDeliveries')" />
    </HmCard>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// API monitoring: calls / success rate / latency per app and API, dependency topology app → API group → business object, event deliveries with retry.
import { ElMessage } from 'element-plus';
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get, post } from '../api';

const router = useRouter();
const hours = ref(24), s = ref<any>({}), topo = ref<any>({ nodes: [], edges: [] }), apps = ref<any[]>([]), appId = ref<number | null>(null), app = ref(''), del = ref<any[]>([]);
const pos = computed(() => {
  const cols: Record<string, any[]> = { app: [], api: [], object: [] }, out: Record<string, { x: number; y: number }> = {};
  for (const n of topo.value.nodes || []) cols[n.kind]?.push(n);
  const X: Record<string, number> = { app: 10, api: 375, object: 740 };
  for (const k of Object.keys(cols)) cols[k].forEach((n, i) => { out[n.id] = { x: X[k], y: 10 + i * 34 }; });
  return out;
});
const svgH = computed(() => 30 + 34 * Math.max(1, ...['app', 'api', 'object'].map((k) => (topo.value.nodes || []).filter((n: any) => n.kind === k).length)));
async function load() {
  s.value = await get('/api/open/stats?hours=' + hours.value);
  topo.value = await get('/api/open/topology?days=' + Math.max(1, Math.round(hours.value / 24)));
}
function pickApp(code: string) { app.value = code; const a = apps.value.find((x) => x.code === code); if (a) { appId.value = a.id; loadDel(); } }
async function loadDel() { del.value = appId.value ? (await get(`/api/open/apps/${appId.value}/deliveries`)).items : []; }
async function retry(x: any) { await post(`/api/open/deliveries/${x.id}/retry`, {}); ElMessage.success($t('openMon.queued')); loadDel(); }
onMounted(async () => { apps.value = (await get('/api/e/open_app?size=500')).items; await load(); });
</script>

<style scoped>
.kpis { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: var(--hm-gap); margin-bottom: var(--hm-gap); } @media (max-width: 800px) { .kpis { grid-template-columns: 1fr 1fr; } }
.grid { display: grid; grid-template-columns: 1fr 1fr; gap: var(--hm-gap); margin-bottom: var(--hm-gap); } @media (max-width: 1000px) { .grid { grid-template-columns: 1fr; } }
tr.on td { background: var(--hm-primary-soft); }
.topo { width: 100%; max-height: 520px; } .edge { stroke: var(--hm-border-strong); }
.n { fill: var(--hm-surface-2); stroke: var(--hm-border); } .n.app { fill: var(--hm-primary-soft); } .n.object { fill: rgba(21, 163, 74, .1); }
text { font-size: 11px; fill: var(--hm-text); } .bar { display: flex; gap: 10px; align-items: center; margin-bottom: 8px; }
</style>
