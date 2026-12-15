<template>
  <div class="page" data-test="plan-workbench">
    <HmPageHead :title="$t('planWb.title')" :sub="$t('planWb.sub')">
      <el-button :loading="busy === 'fc'" @click="post2('/api/plan/fc/recalc', 'fc')">{{ $t('planWb.reconsume') }}</el-button>
      <el-button :loading="busy === 'load'" @click="post2('/api/plan/load/recalc', 'load')">{{ $t('planWb.recalcLoad') }}</el-button>
      <el-button :loading="busy === 'scan'" @click="post2('/api/plan/exceptions/scan', 'scan')">{{ $t('planWb.scan') }}</el-button>
      <el-button type="primary" :loading="busy === 'gen'" @click="post2('/api/plan/mps/generate', 'gen')">{{ $t('planWb.genMps') }}</el-button>
    </HmPageHead>
    <el-tabs v-model="tab" @tab-change="load">
      <el-tab-pane :label="$t('planWb.tabMps')" name="mps" />
      <el-tab-pane :label="$t('planWb.tabLoad')" name="load" />
      <el-tab-pane :label="$t('planWb.tabRccp')" name="rccp" />
      <el-tab-pane :label="$t('planWb.tabSummary')" name="summary" />
      <el-tab-pane :label="$t('planWb.tabNet')" name="net" />
      <el-tab-pane :label="$t('planWb.tabSafety')" name="safety" />
      <el-tab-pane :label="$t('planWb.tabAch')" name="ach" />
      <el-tab-pane :label="$t('planWb.tabOrders')" name="orders" />
      <el-tab-pane :label="$t('planWb.tabDelays')" name="delays" />
      <el-tab-pane :label="$t('planWb.tabCal')" name="cal" />
      <el-tab-pane :label="$t('planWb.tabParams')" name="params" />
    </el-tabs>

    <template v-if="tab === 'mps'">
      <div class="kpis">
        <HmKpi :label="$t('planWb.kMps')" :value="ov.kpi?.mps ?? 0" to="/e/mps" />
        <HmKpi :label="$t('planWb.kOpen')" :value="ov.kpi?.mps_open ?? 0" />
        <HmKpi :label="$t('planWb.kExc')" :value="ov.kpi?.exc_total ?? 0" to="/e/pl_exception" />
        <HmKpi :label="$t('planWb.kOver')" :value="ov.kpi?.load_over ?? 0" to="/e/pl_load" />
        <HmKpi :label="$t('planWb.kCtp')" :value="ov.kpi?.ctp_open ?? 0" to="/e/pl_ctp" />
        <HmKpi :label="$t('planWb.kFcOver')" :value="ov.kpi?.fc_over ?? 0" to="/e/pl_fc_consume" />
      </div>
      <p v-if="ov.kpi?.run" class="muted small">{{ $t('planWb.lastRun0', [ov.kpi.run.code, ov.kpi.run.run_at]) }}
        <el-button link size="small" type="primary" @click="router.push('/mrp')">{{ $t('planWb.openMrp') }}</el-button></p>
      <HmEmpty v-if="!ov.mps?.length" :title="$t('planWb.noMps')" />
      <table v-else class="hm-table dense" data-test="plan-mps"><thead><tr><th>{{ $t('planWb.code') }}</th><th>{{ $t('planWb.material') }}</th><th>{{ $t('planWb.period') }}</th>
        <th class="num">{{ $t('planWb.gross') }}</th><th class="num">{{ $t('planWb.planQty') }}</th><th class="num">{{ $t('planWb.released') }}</th><th class="num">ATP</th>
        <th class="num">{{ $t('planWb.loadPct') }}</th><th>{{ $t('planWb.status') }}</th><th /></tr></thead>
        <tbody><tr v-for="m in ov.mps" :key="m.id"><td><a class="lnk" :href="'/e/mps?id=' + m.id" @click.prevent="router.push('/e/mps?id=' + m.id)">{{ m.code }}</a> <span class="muted small">{{ m.version }}</span></td>
          <td>{{ m.material__label }}</td><td class="small">{{ m.period }}</td><td class="num">{{ num(m.gross) }}</td><td class="num">{{ num(m.plan_qty) }}</td><td class="num">{{ num(m.released) }}</td>
          <td class="num">{{ num(m.atp) }}</td><td class="num"><HmTag v-if="m.cap_status" :tone="tone(m.cap_status)">{{ pct(m.load_pct) }}</HmTag></td>
          <td><HmTag>{{ PST[m.plan_status] || m.plan_status }}</HmTag></td>
          <td><el-button link size="small" type="primary" @click="compareOf(m)">{{ $t('planWb.compare') }}</el-button></td></tr></tbody></table>
      <HmCard v-if="cmp.length" :title="$t('planWb.compareTitle0', [cmpOf])" flush class="mt">
        <table class="hm-table dense"><thead><tr><th>{{ $t('planWb.sim') }}</th><th>{{ $t('planWb.adjust') }}</th><th class="num">{{ $t('planWb.output') }}</th><th class="num">{{ $t('planWb.loadPct') }}</th>
          <th class="num">{{ $t('planWb.ontime') }}</th><th class="num">{{ $t('planWb.late') }}</th><th class="num">{{ $t('planWb.stockAmt') }}</th><th class="num">{{ $t('planWb.extra') }}</th><th /></tr></thead>
          <tbody><tr v-for="s in cmp" :key="s.id" :class="{ best: s.verdict === 'adopted' }"><td>{{ s.code }} {{ s.name }}</td><td>{{ ADJ[s.adjust] || s.adjust }}</td><td class="num">{{ num(s.plan_total) }}</td>
            <td class="num">{{ pct(s.load_pct) }}</td><td class="num">{{ pct(s.ontime_pct) }}</td><td class="num">{{ s.late_orders }}</td><td class="num">{{ money(s.stock_amt) }}</td><td class="num">{{ money(s.extra_cost) }}</td>
            <td><HmTag v-if="s.verdict === 'adopted'" tone="ok">{{ VERD.adopted }}</HmTag></td></tr></tbody></table>
      </HmCard>
    </template>

    <template v-else-if="tab === 'load'">
      <p class="muted small">{{ $t('planWb.loadHint') }}</p>
      <HmEmpty v-if="!loadRows.length" :title="$t('planWb.noLoad')" />
      <div v-else class="heat" data-test="plan-heat">
        <table class="hm-table dense"><thead><tr><th>{{ $t('planWb.center') }}</th><th v-for="w in weeks" :key="w" class="num">{{ w.slice(5) }}</th></tr></thead>
          <tbody><tr v-for="g in centers" :key="g"><td>{{ g }}</td>
            <td v-for="w in weeks" :key="w" class="num cell" :class="cls(cell(g, w))" :title="cell(g, w) ? $t('planWb.cellTip0', [num(cell(g, w).total_h), num(cell(g, w).avail_h)]) : ''"
              @click="cell(g, w) && router.push('/e/pl_load?id=' + cell(g, w).id)">{{ cell(g, w) ? Math.round(cell(g, w).load_pct) + '%' : '' }}<span v-if="cell(g, w)?.bottleneck" class="bn">●</span></td></tr></tbody></table>
      </div>
    </template>

    <template v-else-if="tab === 'rccp'">
      <table class="hm-table dense"><thead><tr><th>{{ $t('planWb.center') }}</th><th>{{ $t('planWb.week') }}</th><th class="num">{{ $t('planWb.availH') }}</th><th class="num">{{ $t('planWb.mpsH') }}</th>
        <th class="num">{{ $t('planWb.otherH') }}</th><th class="num">{{ $t('planWb.mpsPct') }}</th><th class="num">{{ $t('planWb.loadPct') }}</th></tr></thead>
        <tbody><tr v-for="(r, i) in rows" :key="i"><td>{{ r.center }}</td><td>{{ r.week }}</td><td class="num">{{ num(r.avail_h) }}</td><td class="num">{{ num(r.mps_h) }}</td><td class="num">{{ num(r.other_h) }}</td>
          <td class="num">{{ pct(r.mps_pct) }}</td><td class="num"><HmTag :tone="tone(r.judge)">{{ pct(r.pct) }}</HmTag></td></tr></tbody></table>
    </template>

    <template v-else-if="tab === 'summary'">
      <table class="hm-table dense"><thead><tr><th>{{ $t('planWb.material') }}</th><th class="num">{{ $t('planWb.onhand') }}</th><th class="num">{{ $t('planWb.demand') }}</th>
        <th class="num">{{ $t('planWb.supply') }}</th><th class="num">{{ $t('planWb.planned') }}</th><th class="num">{{ $t('planWb.gap') }}</th><th class="num">{{ $t('planWb.endBal') }}</th><th /></tr></thead>
        <tbody><tr v-for="r in rows" :key="r.material"><td>{{ r.material__label }}</td><td class="num">{{ num(r.onhand) }}</td><td class="num">{{ num(r.demand) }}</td><td class="num">{{ num(r.supply) }}</td>
          <td class="num">{{ num(r.planned) }}</td><td class="num" :class="{ bad: r.gap > 0 }">{{ num(r.gap) }}</td><td class="num">{{ num(r.end) }}</td>
          <td><el-button link size="small" type="primary" @click="router.push('/e/pl_element?f_material=' + r.material)">{{ $t('planWb.detail') }}</el-button></td></tr></tbody></table>
    </template>

    <template v-else-if="tab === 'net'">
      <HmEmpty v-if="!rows.length" :title="$t('planWb.noNet')" />
      <table v-else class="hm-table dense"><thead><tr><th>{{ $t('planWb.material') }}</th><th>{{ $t('planWb.week') }}</th><th class="num">{{ $t('planWb.opening') }}</th><th class="num">{{ $t('planWb.demand') }}</th>
        <th class="num">{{ $t('planWb.supply') }}</th><th class="num">{{ $t('planWb.netReq') }}</th><th class="num">{{ $t('planWb.planned') }}</th><th /></tr></thead>
        <tbody><tr v-for="r in rows" :key="r.id"><td>{{ r.material__label }}</td><td>{{ r.period }} <HmTag v-if="r.overdue" tone="bad">{{ $t('planWb.overdue') }}</HmTag></td>
          <td class="num">{{ num(r.opening) }}</td><td class="num">{{ num(r.demand) }}</td><td class="num">{{ num(r.supply) }}</td><td class="num bad">{{ num(r.shortage) }}</td><td class="num">{{ num(r.planned) }}</td>
          <td><el-button link size="small" @click="ai('pl_balance', r.id)">AI</el-button></td></tr></tbody></table>
    </template>

    <template v-else-if="tab === 'safety'">
      <table class="hm-table dense"><thead><tr><th>{{ $t('planWb.material') }}</th><th class="num">{{ $t('planWb.safety') }}</th><th class="num">{{ $t('planWb.onhand') }}</th>
        <th class="num">{{ $t('planWb.avgDaily') }}</th><th class="num">{{ $t('planWb.sd') }}</th><th class="num">{{ $t('planWb.lead') }}</th><th class="num">{{ $t('planWb.cover') }}</th>
        <th class="num">{{ $t('planWb.suggest') }}</th><th>{{ $t('planWb.status') }}</th></tr></thead>
        <tbody><tr v-for="r in rows" :key="r.material"><td><span class="hm-mono">{{ r.code }}</span> {{ r.name }}</td><td class="num">{{ num(r.safety) }}</td><td class="num">{{ num(r.onhand) }}</td>
          <td class="num">{{ num(r.avg_daily) }}</td><td class="num">{{ num(r.sd) }}</td><td class="num">{{ r.lead }}</td><td class="num">{{ num(r.cover_days) }}</td><td class="num">{{ num(r.suggest) }}</td>
          <td><HmTag :tone="r.status === 'below' ? 'bad' : r.status === 'over' ? 'warn' : 'ok'">{{ SAFE[r.status] }}</HmTag> <span class="small muted">{{ r.advice }}</span></td></tr></tbody></table>
    </template>

    <template v-else-if="tab === 'ach'">
      <HmEmpty v-if="!rows.length" :title="$t('planWb.noAch')" />
      <table v-else class="hm-table dense"><thead><tr><th>MPS</th><th>{{ $t('planWb.material') }}</th><th>{{ $t('planWb.week') }}</th><th class="num">{{ $t('planWb.planQty') }}</th>
        <th class="num">{{ $t('planWb.actual') }}</th><th class="num">{{ $t('planWb.rate') }}</th><th class="num">{{ $t('planWb.gap') }}</th></tr></thead>
        <tbody><tr v-for="(r, i) in rows" :key="i"><td>{{ r.mps }}</td><td>{{ r.material__label }}</td><td>{{ r.week }}</td><td class="num">{{ num(r.plan) }}</td><td class="num">{{ num(r.actual) }}</td>
          <td class="num"><HmTag :tone="(r.rate ?? 0) >= 95 ? 'ok' : (r.rate ?? 0) >= 80 ? 'warn' : 'bad'">{{ pct(r.rate) }}</HmTag></td><td class="num">{{ num(r.gap) }}</td></tr></tbody></table>
    </template>

    <template v-else-if="tab === 'orders'">
      <table class="hm-table dense" data-test="plan-orders"><thead><tr><th>{{ $t('planWb.so') }}</th><th>{{ $t('planWb.material') }}</th><th class="num">{{ $t('planWb.qty') }}</th>
        <th class="num">{{ $t('planWb.shipped') }}</th><th>{{ $t('planWb.due') }}</th><th>{{ $t('planWb.promise') }}</th><th>{{ $t('planWb.wo') }}</th><th>{{ $t('planWb.risk') }}</th></tr></thead>
        <tbody><tr v-for="(r, i) in rows" :key="i"><td>{{ r.so }}#{{ r.seq }}</td><td>{{ r.material__label }}</td><td class="num">{{ num(r.qty) }}</td><td class="num">{{ num(r.shipped) }}</td>
          <td>{{ r.due }}</td><td>{{ r.promise || '' }}</td><td class="small">{{ r.wo || '—' }} <span class="muted">{{ r.wo_status ? (WOST[r.wo_status] || r.wo_status) : '' }}</span></td>
          <td><HmTag :tone="r.risk === 'late' ? 'bad' : r.risk === 'risk' ? 'warn' : 'ok'">{{ RISK[r.risk] }}</HmTag> <span v-if="r.short" class="small bad">{{ $t('planWb.short') }}</span></td></tr></tbody></table>
    </template>

    <template v-else-if="tab === 'delays'">
      <p class="muted small">{{ $t('planWb.delaysHint0', [delays.count ?? 0]) }}</p>
      <table class="hm-table dense"><thead><tr><th>{{ $t('planWb.kind') }}</th><th>{{ $t('planWb.who') }}</th><th class="num">{{ $t('planWb.n') }}</th><th class="num">{{ $t('planWb.avgDelay') }}</th>
        <th class="num">{{ $t('planWb.maxDelay') }}</th><th>{{ $t('planWb.refs') }}</th></tr></thead>
        <tbody><tr v-for="(g, i) in delays.groups || []" :key="i"><td>{{ KIND[g.kind] }}</td><td>{{ g.who }}</td><td class="num">{{ g.n }}</td><td class="num">{{ num(g.avg) }}</td><td class="num">{{ g.max }}</td>
          <td class="small hm-mono">{{ g.refs }}</td></tr></tbody></table>
    </template>

    <template v-else-if="tab === 'cal'">
      <div class="bar"><el-input-number v-model="year" :min="2020" :max="2040" size="small" @change="load" />
        <span class="small">{{ $t('planWb.calStat0', [cal.workdays, cal.restdays, cal.ratio, cal.shift_hours, cal.shifts]) }}</span>
        <HmTag>{{ cal.source === 'factory' ? $t('planWb.calFactory') : $t('planWb.calWeekday') }}</HmTag></div>
      <div class="months">
        <div v-for="(mdays, mi) in months" :key="mi" class="month"><b>{{ mi + 1 }}</b>
          <div class="days"><i v-for="k in pad(mdays)" :key="'p' + k" /><span v-for="d in mdays" :key="d.d" :class="{ rest: !d.w, today: d.d === todayIso }" :title="d.d">{{ +d.d.slice(8) }}</span></div></div>
      </div>
    </template>

    <template v-else-if="tab === 'params'">
      <div class="grid">
        <HmCard v-for="g in groups" :key="g.key" :title="g.label">
          <div v-for="p in g.items" :key="p.key" class="param"><div class="lbl">{{ p.label }}</div>
            <div class="val"><el-input v-model="vals[p.key]" size="small" :placeholder="p.default" @input="dirty = true" /><span class="hm-mono small muted">{{ p.key }}</span></div></div>
        </HmCard>
      </div>
      <div class="bar"><el-button type="primary" :disabled="!dirty" @click="saveParams">{{ $t('common.save') }}</el-button>
        <el-button link type="primary" @click="router.push('/e/pl_exc_rule')">{{ $t('planWb.excRules') }}</el-button>
        <el-button link type="primary" @click="router.push('/e/mat_plan')">{{ $t('planWb.matPlan') }}</el-button></div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// Planning workbench: MPS list and scenario comparison, capacity load heat map, rough-cut (MPS view), supply/demand summary,
// net requirements, safety stock analysis, MPS achievement, order tracking, delay analysis, planning calendar and parameters.
import { ElMessage, ElMessageBox } from 'element-plus';
import { computed, h, onMounted, reactive, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { get, post, put, session } from '../api';

const router = useRouter(), route = useRoute();
const tab = ref(String(route.query.tab || 'mps')), busy = ref('');
const ov = ref<any>({}), rows = ref<any[]>([]), loadRows = ref<any[]>([]), cmp = ref<any[]>([]), cmpOf = ref(''), delays = ref<any>({}), cal = ref<any>({});
const year = ref(new Date().getFullYear()), params = ref<any[]>([]), vals = reactive<Record<string, string>>({}), dirty = ref(false);
const enumOf = (e: string, f: string) => (session.meta?.entities || []).find((x: any) => x.name === e)?.fields?.find((x: any) => x.name === f)?.enum || {};
const PST = enumOf('mps', 'plan_status'), ADJ = enumOf('pl_sim', 'adjust'), VERD = enumOf('pl_sim', 'verdict'), WOST = enumOf('work_order', 'status');
const SAFE: Record<string, string> = { below: $t('planWb.safeBelow'), ok: $t('planWb.safeOk'), over: $t('planWb.safeOver') };
const RISK: Record<string, string> = { late: $t('planWb.riskLate'), risk: $t('planWb.riskRisk'), ok: $t('planWb.riskOk') };
const KIND: Record<string, string> = { po: $t('planWb.kindPo'), os: $t('planWb.kindOs'), wo: $t('planWb.kindWo') };
const num = (v: any) => (v === null || v === undefined || v === '' ? '—' : Number(v).toLocaleString(undefined, { maximumFractionDigits: 2 }));
const money = (v: any) => (v === null || v === undefined ? '—' : Number(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
const pct = (v: any) => (v === null || v === undefined ? '—' : Number(v).toFixed(1) + '%');
const tone = (s: string) => (s === 'over' ? 'bad' : s === 'tight' ? 'warn' : 'ok');
const todayIso = new Date().toISOString().slice(0, 10);
const weeks = computed(() => [...new Set(loadRows.value.map((r) => r.week))]);
const centers = computed(() => [...new Set(loadRows.value.map((r) => r.center))]);
const cell = (g: string, w: string) => loadRows.value.find((r) => r.center === g && r.week === w);
const cls = (r: any) => (!r ? '' : r.judge === 'over' ? 'c-over' : r.judge === 'tight' ? 'c-tight' : r.judge === 'normal' ? 'c-ok' : 'c-low');
const months = computed(() => { const m: any[][] = Array.from({ length: 12 }, () => []); for (const d of cal.value.days || []) m[+d.d.slice(5, 7) - 1].push(d); return m; });
const pad = (mdays: any[]) => (mdays.length ? (new Date(mdays[0].d + 'T00:00:00').getDay() + 6) % 7 : 0);
const groups = computed(() => { const out: any[] = []; for (const p of params.value) { let g = out.find((x) => x.key === p.group); if (!g) out.push((g = { key: p.group, label: p.group_label, items: [] })); g.items.push(p); } return out; });

async function load() {
  router.replace({ query: { ...route.query, tab: tab.value } });
  const t = tab.value;
  if (t === 'mps') ov.value = await get('/api/plan/overview');
  else if (t === 'load') loadRows.value = await get('/api/plan/load');
  else if (t === 'rccp') rows.value = await get('/api/plan/rccp');
  else if (t === 'summary') rows.value = await get('/api/plan/summary');
  else if (t === 'net') rows.value = await get('/api/plan/net');
  else if (t === 'safety') rows.value = await get('/api/plan/safety');
  else if (t === 'ach') rows.value = await get('/api/plan/achievement');
  else if (t === 'orders') rows.value = await get('/api/plan/orders');
  else if (t === 'delays') delays.value = await get('/api/plan/delays');
  else if (t === 'cal') cal.value = await get('/api/plan/calendar?year=' + year.value);
  else if (t === 'params') { params.value = await get('/api/plan/params'); for (const p of params.value) vals[p.key] = p.value; dirty.value = false; }
}
async function post2(url: string, key: string) { busy.value = key; try { ElMessage.success((await post(url, {})).msg); await load(); } finally { busy.value = ''; } }
async function compareOf(m: any) { cmp.value = await get('/api/plan/sim/compare?mps=' + m.id); cmpOf.value = m.code; if (!cmp.value.length) ElMessage.info($t('planWb.noSim')); }
async function ai(ent: string, id: number) { const r = await post(`/api/plan/ai/${ent}/${id}`, {}); ElMessageBox.alert(h('div', { style: 'white-space: pre-wrap; line-height: 1.6' }, r.text), 'AI'); }
async function saveParams() {
  const body: Record<string, string> = {};
  for (const p of params.value) if (vals[p.key] !== p.value) body[p.key] = vals[p.key];
  ElMessage.success((await put('/api/plan/params', body)).msg); await load();
}
onMounted(load);
</script>

<style scoped>
.kpis { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: var(--hm-gap); margin-bottom: 8px; } @media (max-width: 1100px) { .kpis { grid-template-columns: repeat(3, 1fr); } }
.mt { margin-top: var(--hm-gap); } tr.best td { background: rgba(16, 185, 129, .06); } .bad { color: #dc2626; }
.heat { overflow-x: auto; } .cell { cursor: pointer; min-width: 52px; } .c-over { background: rgba(220, 38, 38, .22); } .c-tight { background: rgba(245, 158, 11, .22); }
.c-ok { background: rgba(16, 185, 129, .14); } .c-low { background: rgba(148, 163, 184, .12); } .bn { color: #dc2626; margin-left: 2px; font-size: 9px; }
.bar { display: flex; gap: 12px; align-items: center; margin: 8px 0; }
.months { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; } @media (max-width: 1000px) { .months { grid-template-columns: repeat(2, 1fr); } }
.month b { display: block; margin-bottom: 4px; } .days { display: grid; grid-template-columns: repeat(7, 1fr); gap: 2px; }
.days span { font-size: 11px; text-align: center; padding: 2px 0; border-radius: 3px; background: rgba(16, 185, 129, .1); }
.days span.rest { background: rgba(148, 163, 184, .2); color: var(--hm-text-3); } .days span.today { outline: 2px solid var(--hm-primary); }
.grid { display: grid; grid-template-columns: 1fr 1fr; gap: var(--hm-gap); } @media (max-width: 1000px) { .grid { grid-template-columns: 1fr; } }
.param { display: grid; grid-template-columns: 1fr 200px; gap: 10px; padding: 6px 0; border-bottom: 1px dashed var(--hm-border); } .param:last-child { border-bottom: 0; }
.lbl { font-size: 13px; } .val { display: flex; flex-direction: column; gap: 2px; }
</style>
