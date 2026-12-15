<template>
  <div class="page" data-test="out-workbench">
    <HmPageHead :title="$t('outWb.title')" :sub="$t('outWb.sub')">
      <el-button :loading="busy === 'chase'" @click="chaseRefresh">{{ $t('outWb.refreshChase') }}</el-button>
      <el-button :loading="busy === 'settle'" @click="genSettle">{{ $t('outWb.genSettle') }}</el-button>
      <el-button @click="router.push('/out/settings')">{{ $t('outWb.settings') }}</el-button>
      <el-button type="primary" @click="router.push('/e/outsource_order?new=1')">{{ $t('outWb.newOrder') }}</el-button>
    </HmPageHead>
    <el-tabs v-model="tab" @tab-change="load">
      <el-tab-pane :label="$t('outWb.tabOverview')" name="overview" />
      <el-tab-pane :label="$t('outWb.tabDashboard')" name="dashboard" />
      <el-tab-pane :label="$t('outWb.tabKit')" name="kit" />
      <el-tab-pane :label="$t('outWb.tabDemand')" name="demand" />
      <el-tab-pane :label="$t('outWb.tabOps')" name="ops" />
      <el-tab-pane :label="$t('outWb.tabExec')" name="exec" />
      <el-tab-pane :label="$t('outWb.tabOntime')" name="ontime" />
      <el-tab-pane :label="$t('outWb.tabLoss')" name="loss" />
      <el-tab-pane :label="$t('outWb.tabWip')" name="wip" />
      <el-tab-pane :label="$t('outWb.tabAging')" name="aging" />
    </el-tabs>

    <!-- overview: the document flow, each node with its open count -->
    <template v-if="tab === 'overview'">
      <div class="flow" data-test="out-flow">
        <template v-for="(row, ri) in FLOW" :key="ri">
          <div class="flow-row">
            <template v-for="(k, i) in row" :key="k">
              <span v-if="i" class="arrow">→</span>
              <a class="node" :class="{ hot: node(k)?.n }" :href="node(k)?.path" @click.prevent="router.push(node(k)?.path || '/out')">
                <b>{{ node(k)?.label }}</b><span class="n">{{ node(k)?.n ?? 0 }}</span><small>{{ node(k)?.hint }}</small>
              </a>
            </template>
          </div>
        </template>
      </div>
      <p class="muted small">{{ $t('outWb.flowHint') }}</p>
    </template>

    <template v-else-if="tab === 'dashboard'">
      <div class="kpis">
        <HmKpi :label="$t('outWb.kOpen')" :value="k.orders_open ?? 0" to="/e/outsource_order" />
        <HmKpi :label="$t('outWb.kOverdue')" :value="k.overdue ?? 0" to="/e/os_chase" />
        <HmKpi :label="$t('outWb.kWip')" :value="money(k.wip_amount)" />
        <HmKpi :label="$t('outWb.kOntime')" :value="pct(k.ontime_rate)" />
        <HmKpi :label="$t('outWb.kNg')" :value="pct(k.ng_rate)" />
        <HmKpi :label="$t('outWb.kOverLoss')" :value="(k.over_loss ?? 0) + ' / ' + money(k.over_amount)" to="/e/os_loss" />
        <HmKpi :label="$t('outWb.kStock')" :value="money(k.stock_amount)" to="/e/os_stock" />
        <HmKpi :label="$t('outWb.kAged')" :value="k.stock_aged ?? 0" />
        <HmKpi :label="$t('outWb.kUnsettled')" :value="money(k.unsettled)" to="/e/os_settle" />
        <HmKpi :label="$t('outWb.kPayable')" :value="money(k.payable)" />
        <HmKpi :label="$t('outWb.kChases')" :value="k.chases ?? 0" to="/e/os_chase" />
      </div>
      <HmCard :title="$t('outWb.byMode')">
        <span v-for="(n, m) in dash.by_mode || {}" :key="m" class="mode"><HmTag>{{ MODE[m] || m }}</HmTag> {{ n }}</span>
      </HmCard>
    </template>

    <template v-else-if="tab === 'kit'">
      <div class="bar"><el-button type="primary" :loading="busy === 'kit'" data-test="kit-run" @click="runKit">{{ $t('outWb.runKit') }}</el-button>
        <span class="muted small">{{ $t('outWb.kitHint') }}</span></div>
      <HmEmpty v-if="!kits.items?.length" :title="$t('outWb.noKit')" />
      <HmCard v-for="x in kits.items || []" :key="x.id" flush class="kit">
        <div class="kit-head">
          <b>{{ x.order__label }}</b><span class="muted">{{ x.supplier }} · {{ x.product__label }}</span>
          <HmTag :tone="x.kit_status === 'ok' ? 'ok' : x.kit_status === 'partial' ? 'warn' : 'bad'">{{ KIT[x.kit_status] || x.kit_status }}</HmTag>
          <span>{{ $t('outWb.kitSets0', [num(x.kit_sets), num(x.qty_total)]) }}</span>
          <span v-if="x.short_count" class="bad">{{ $t('outWb.kitShort0', [x.short_count, money(x.short_amount)]) }}</span>
          <span v-if="x.earliest" class="muted">{{ $t('outWb.kitEarliest0', [x.earliest]) }}</span>
          <span class="sp" />
          <el-button v-if="x.short_count" link size="small" type="primary" @click="kitAct(x, 'shortage')">{{ $t('outWb.kitShortage') }}</el-button>
          <el-button v-if="x.kit_sets > 0" link size="small" type="primary" @click="kitAct(x, 'release_kit')">{{ $t('outWb.kitRelease') }}</el-button>
          <el-button v-if="x.short_count" link size="small" @click="kitAct(x, 'notify_buyer')">{{ $t('outWb.kitNotify') }}</el-button>
        </div>
        <p v-if="x.suggestion" class="sugg">{{ x.suggestion }}</p>
        <table class="hm-table dense"><thead><tr><th>{{ $t('outWb.component') }}</th><th class="num">{{ $t('outWb.perSet') }}</th><th class="num">{{ $t('outWb.need') }}</th>
          <th class="num">{{ $t('outWb.sup') }}</th><th class="num">{{ $t('outWb.own') }}</th><th class="num">{{ $t('outWb.transit') }}</th><th class="num">{{ $t('outWb.short') }}</th>
          <th class="num">{{ $t('outWb.sets') }}</th><th>{{ $t('outWb.judge') }}</th><th>{{ $t('outWb.note') }}</th></tr></thead>
          <tbody><tr v-for="l in kits.lines?.[x.id] || []" :key="l.id"><td>{{ l.component__label }}</td><td class="num">{{ num(l.per_set) }}</td><td class="num">{{ num(l.need) }}</td>
            <td class="num">{{ num(l.sup) }}</td><td class="num">{{ num(l.own) }}</td><td class="num">{{ num(l.transit) }}</td><td class="num" :class="{ bad: l.short > 0 }">{{ num(l.short) }}</td>
            <td class="num">{{ num(l.sets) }}</td><td><HmTag :tone="l.judge === 'ok' ? 'ok' : l.judge === 'partial' ? 'warn' : 'bad'">{{ KIT[l.judge] || l.judge }}</HmTag></td>
            <td class="small muted">{{ l.note || '' }}</td></tr></tbody></table>
      </HmCard>
    </template>

    <template v-else-if="tab === 'demand'">
      <p class="muted small">{{ $t('outWb.demandHint') }}</p>
      <HmEmpty v-if="!demand.length" :title="$t('outWb.noDemand')" />
      <table v-else class="hm-table dense" data-test="out-demand"><thead><tr><th>{{ $t('outWb.material') }}</th><th class="num">{{ $t('outWb.netQty') }}</th><th>{{ $t('outWb.needDate') }}</th>
        <th>{{ $t('outWb.releaseDate') }}</th><th class="num">{{ $t('outWb.overdueDays') }}</th><th>{{ $t('outWb.supplier') }}</th><th>{{ $t('outWb.orders') }}</th><th /></tr></thead>
        <tbody><tr v-for="x in demand" :key="x.id"><td><span class="hm-mono">{{ x.code }}</span> {{ x.name }}</td><td class="num">{{ num(x.net) }} {{ x.unit }}</td><td>{{ x.need_date }}</td>
          <td>{{ x.release_date }}</td><td class="num" :class="{ bad: x.overdue > 0 }">{{ x.overdue || '' }}</td><td>{{ x.supplier || '—' }}</td><td class="hm-mono small">{{ (x.orders || []).join(', ') }}</td>
          <td><el-button v-if="x.status !== 'released'" link size="small" type="primary" @click="toOrder(x)">{{ $t('outWb.toOrder') }}</el-button>
            <el-button link size="small" @click="explain(x)">{{ $t('outWb.explain') }}</el-button></td></tr></tbody></table>
    </template>

    <template v-else-if="tab === 'ops'">
      <p class="muted small">{{ $t('outWb.opsHint') }}</p>
      <HmEmpty v-if="!ops.length" :title="$t('outWb.noOps')" />
      <table v-else class="hm-table dense" data-test="out-ops"><thead><tr><th>{{ $t('outWb.op') }}</th><th>{{ $t('outWb.suppliers') }}</th><th class="num">{{ $t('outWb.orders') }}</th>
        <th class="num">{{ $t('outWb.qIn') }}</th><th class="num">{{ $t('outWb.qOut') }}</th><th class="num">{{ $t('outWb.qWip') }}</th><th class="num">{{ $t('outWb.qNg') }}</th>
        <th class="num">{{ $t('outWb.pct') }}</th><th class="num">{{ $t('outWb.wipHours') }}</th><th /></tr></thead>
        <tbody><template v-for="x in ops" :key="x.op_name"><tr :class="{ hot: x.bottleneck }" @click="open[x.op_name] = !open[x.op_name]">
          <td>{{ x.op_name }} <HmTag v-if="x.bottleneck" tone="bad">{{ $t('outWb.bottleneck') }}</HmTag></td><td class="small">{{ x.suppliers }}</td><td class="num">{{ x.orders }}</td>
          <td class="num">{{ num(x.qty_in) }}</td><td class="num">{{ num(x.qty_out) }}</td><td class="num">{{ num(x.qty_wip) }}</td><td class="num">{{ num(x.qty_ng) }}</td>
          <td class="num">{{ pct(x.pct) }}</td><td class="num">{{ num(x.wip_hours) }}</td><td class="small muted">{{ open[x.op_name] ? '▾' : '▸' }}</td></tr>
          <tr v-for="(dd, i) in open[x.op_name] ? x.detail : []" :key="x.op_name + i" class="sub"><td class="hm-mono small">{{ dd.progress }}</td><td class="small">{{ dd.supplier }}</td><td />
            <td class="num">{{ num(dd.qty_in) }}</td><td class="num">{{ num(dd.qty_out) }}</td><td class="num">{{ num(dd.qty_wip) }}</td><td /><td /><td class="num small" :class="{ bad: dd.delay > 0 }">{{ dd.delay ? $t('outWb.late0', [dd.delay]) : '' }}</td><td /></tr>
        </template></tbody></table>
    </template>

    <template v-else-if="tab === 'exec'">
      <table class="hm-table dense"><thead><tr><th>{{ $t('outWb.supplier') }}</th><th class="num">{{ $t('outWb.orders') }}</th><th class="num">{{ $t('outWb.qty') }}</th><th class="num">{{ $t('outWb.back') }}</th>
        <th class="num">{{ $t('outWb.good') }}</th><th class="num">{{ $t('outWb.execRate') }}</th><th class="num">{{ $t('outWb.yield') }}</th><th class="num">{{ $t('outWb.ontimeClose') }}</th></tr></thead>
        <tbody><tr v-for="x in rows" :key="x.supplier"><td>{{ x.supplier }}</td><td class="num">{{ x.orders }}</td><td class="num">{{ num(x.qty) }}</td><td class="num">{{ num(x.back) }}</td>
          <td class="num">{{ num(x.ok) }}</td><td class="num">{{ pct(x.exec_rate) }}</td><td class="num">{{ pct(x.yield) }}</td><td class="num">{{ pct(x.ontime_close) }}</td></tr></tbody></table>
    </template>

    <template v-else-if="tab === 'ontime'">
      <table class="hm-table dense"><thead><tr><th>{{ $t('outWb.supplier') }}</th><th class="num">{{ $t('outWb.batches') }}</th><th class="num">{{ $t('outWb.ontimeBatches') }}</th>
        <th class="num">{{ $t('outWb.ontimeRate') }}</th><th class="num">{{ $t('outWb.avgDelay') }}</th></tr></thead>
        <tbody><tr v-for="x in rows" :key="x.supplier"><td>{{ x.supplier }}</td><td class="num">{{ x.batches }}</td><td class="num">{{ x.ontime }}</td>
          <td class="num"><HmTag :tone="x.rate >= 95 ? 'ok' : x.rate >= 80 ? 'warn' : 'bad'">{{ pct(x.rate) }}</HmTag></td><td class="num">{{ num(x.avg_delay) }}</td></tr></tbody></table>
    </template>

    <template v-else-if="tab === 'loss'">
      <div class="grid">
        <HmCard :title="$t('outWb.lossBySupplier')" flush>
          <table class="hm-table dense"><thead><tr><th>{{ $t('outWb.supplier') }}</th><th class="num">{{ $t('outWb.items') }}</th><th class="num">{{ $t('outWb.overItems') }}</th>
            <th class="num">{{ $t('outWb.usePct') }}</th><th class="num">{{ $t('outWb.overAmt') }}</th></tr></thead>
            <tbody><tr v-for="x in loss.suppliers || []" :key="x.supplier"><td>{{ x.supplier }}</td><td class="num">{{ x.items }}</td><td class="num">{{ x.over_items }}</td>
              <td class="num">{{ pct(x.use_pct) }}</td><td class="num">{{ money(x.over_amt) }}</td></tr></tbody></table>
        </HmCard>
        <HmCard :title="$t('outWb.lossTop')" flush>
          <table class="hm-table dense"><thead><tr><th>{{ $t('outWb.component') }}</th><th>{{ $t('outWb.order') }}</th><th class="num">{{ $t('outWb.overQty') }}</th><th class="num">{{ $t('outWb.overAmt') }}</th><th /></tr></thead>
            <tbody><tr v-for="x in loss.top || []" :key="x.id"><td>{{ x.component__label }}</td><td class="small">{{ x.order__label }}</td><td class="num">{{ num(x.over_qty) }}</td>
              <td class="num">{{ money(x.over_amt) }}</td><td><el-button link size="small" type="primary" @click="router.push('/e/os_loss?id=' + x.id)">{{ $t('outWb.open') }}</el-button></td></tr></tbody></table>
        </HmCard>
      </div>
    </template>

    <template v-else-if="tab === 'wip'">
      <div class="grid">
        <HmCard :title="$t('outWb.wipBy')" flush>
          <table class="hm-table dense"><thead><tr><th>{{ $t('outWb.supplier') }}</th><th>{{ $t('outWb.material') }}</th><th class="num">{{ $t('outWb.orders') }}</th>
            <th class="num">{{ $t('outWb.wipQty') }}</th><th class="num">{{ $t('outWb.amount') }}</th></tr></thead>
            <tbody><tr v-for="x in wip.rows || []" :key="x.supplier + x.material"><td>{{ x.supplier }}</td><td><span class="hm-mono">{{ x.code }}</span> {{ x.name }}</td><td class="num">{{ x.orders }}</td>
              <td class="num">{{ num(x.qty) }}</td><td class="num">{{ money(x.amount) }}</td></tr></tbody></table>
        </HmCard>
        <HmCard :title="$t('outWb.stockAt')" flush>
          <table class="hm-table dense"><tbody><tr v-for="x in wip.stock || []" :key="x.supplier"><td>{{ x.supplier }}</td><td class="num">{{ money(x.amount) }}</td></tr></tbody></table>
        </HmCard>
      </div>
    </template>

    <template v-else-if="tab === 'aging'">
      <table class="hm-table dense" data-test="out-aging"><thead><tr><th>{{ $t('outWb.supplier') }}</th><th class="num">{{ AGE.d30 }}</th><th class="num">{{ AGE.d60 }}</th><th class="num">{{ AGE.d90 }}</th>
        <th class="num">{{ AGE.d90p }}</th><th class="num">{{ $t('outWb.amount') }}</th><th class="num">{{ $t('outWb.items') }}</th><th class="num">{{ $t('outWb.maxAge') }}</th></tr></thead>
        <tbody><tr v-for="x in rows" :key="x.supplier"><td><a class="lnk" href="/e/os_stock" @click.prevent="router.push('/e/os_stock?q=' + encodeURIComponent(x.supplier))">{{ x.supplier }}</a></td>
          <td class="num">{{ money(x.d30) }}</td><td class="num">{{ money(x.d60) }}</td><td class="num">{{ money(x.d90) }}</td><td class="num" :class="{ bad: x.d90p > 0 }">{{ money(x.d90p) }}</td>
          <td class="num">{{ money(x.amount) }}</td><td class="num">{{ x.items }}</td><td class="num">{{ x.max_age }}</td></tr></tbody></table>
    </template>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// Subcontracting workbench: document flow with open counts, KPIs, kitting analysis, MRP subcontracting demand, operation board,
// execution / on-time / loss / WIP reports and supplier stock aging. Documents themselves are generic entity pages (/e/os_*).
import { ElMessage, ElMessageBox } from 'element-plus';
import { h, onMounted, reactive, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { get, post, session } from '../api';

const router = useRouter(), route = useRoute();
const tab = ref(String(route.query.tab || 'overview')), busy = ref('');
const ov = ref<any>({}), dash = ref<any>({}), k = ref<any>({}), kits = ref<any>({}), demand = ref<any[]>([]), ops = ref<any[]>([]), rows = ref<any[]>([]);
const loss = ref<any>({}), wip = ref<any>({}), open = reactive<Record<string, boolean>>({});
const enumOf = (e: string, f: string) => (session.meta?.entities || []).find((x: any) => x.name === e)?.fields?.find((x: any) => x.name === f)?.enum || {};
const MODE = enumOf('outsource_order', 'mode'), KIT = enumOf('os_kit', 'kit_status'), AGE = enumOf('os_stock', 'age_band');
const FLOW = [['order', 'bom', 'issue', 'stock'], ['progress', 'receipt', 'dispose'], ['loss', 'deduct', 'settle'], ['chase']];
const node = (key: string) => (ov.value.nodes || []).find((n: any) => n.key === key);
const num = (v: any) => (v === null || v === undefined || v === '' ? '—' : Number(v).toLocaleString(undefined, { maximumFractionDigits: 2 }));
const money = (v: any) => (v === null || v === undefined ? '—' : Number(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
const pct = (v: any) => (v === null || v === undefined ? '—' : Number(v).toFixed(1) + '%');
const textBox = (title: string, text: string) => ElMessageBox.alert(h('div', { style: 'white-space: pre-wrap; line-height: 1.6' }, text), title);

async function load() {
  router.replace({ query: { ...route.query, tab: tab.value } });
  const t = tab.value;
  if (t === 'overview') ov.value = await get('/api/out/overview');
  else if (t === 'dashboard') { dash.value = await get('/api/out/dashboard'); k.value = dash.value.kpi || {}; }
  else if (t === 'kit') kits.value = await get('/api/out/kit');
  else if (t === 'demand') demand.value = await get('/api/out/demand');
  else if (t === 'ops') ops.value = await get('/api/out/op_board');
  else if (t === 'exec') rows.value = await get('/api/out/exec_rate');
  else if (t === 'ontime') rows.value = await get('/api/out/ontime');
  else if (t === 'loss') loss.value = await get('/api/out/loss_analysis');
  else if (t === 'wip') wip.value = await get('/api/out/wip');
  else if (t === 'aging') rows.value = await get('/api/out/stock/aging');
}
async function runKit() { busy.value = 'kit'; try { const r = await post('/api/out/kit/run', {}); ElMessage.success(r.msg); kits.value = await get('/api/out/kit'); } finally { busy.value = ''; } }
async function kitAct(x: any, a: string) { const r = await post(`/api/e/os_kit/${x.id}/do/${a}`, {}); ElMessage.success(r.msg); if (a !== 'notify_buyer') kits.value = await get('/api/out/kit'); }
async function toOrder(x: any) { const r = await post(`/api/out/demand/${x.id}/to_order`, {}); ElMessage.success(r.msg); demand.value = await get('/api/out/demand'); }
async function explain(x: any) { const r = await post(`/api/out/ai/mrp_suggestion/${x.id}`, {}); textBox($t('outWb.explain'), r.text); }
async function chaseRefresh() { busy.value = 'chase'; try { ElMessage.success((await post('/api/out/chase/refresh', {})).msg); load(); } finally { busy.value = ''; } }
async function genSettle() { busy.value = 'settle'; try { ElMessage.success((await post('/api/out/settle/generate', {})).msg); load(); } finally { busy.value = ''; } }
onMounted(load);
</script>

<style scoped>
.flow { display: flex; flex-direction: column; gap: 14px; margin: 8px 0 12px; }
.flow-row { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.arrow { color: var(--hm-text-3); font-size: 18px; }
.node { display: flex; flex-direction: column; min-width: 140px; padding: 10px 12px; border: 1px solid var(--hm-border); border-radius: 10px; background: var(--hm-surface); text-decoration: none; color: inherit; }
.node:hover { border-color: var(--hm-primary); } .node.hot { border-color: var(--hm-primary); box-shadow: 0 0 0 2px rgba(16, 185, 129, .12); }
.node .n { font-size: 22px; font-weight: 600; margin: 2px 0; } .node small { color: var(--hm-text-3); }
.kpis { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: var(--hm-gap); margin-bottom: var(--hm-gap); } @media (max-width: 900px) { .kpis { grid-template-columns: 1fr 1fr; } }
.grid { display: grid; grid-template-columns: 1fr 1fr; gap: var(--hm-gap); } @media (max-width: 1000px) { .grid { grid-template-columns: 1fr; } }
.mode { margin-right: 16px; } .bar { display: flex; gap: 12px; align-items: center; margin-bottom: 10px; }
.kit { margin-bottom: 10px; } .kit-head { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; padding: 8px 12px; } .sp { flex: 1; }
.sugg { margin: 0 12px 8px; color: var(--hm-text-2); font-size: 13px; }
.bad { color: #dc2626; } tr.hot td { background: rgba(220, 38, 38, .05); } tr.sub td { background: var(--hm-surface-2, rgba(0, 0, 0, .02)); } tbody tr { cursor: default; }
</style>
