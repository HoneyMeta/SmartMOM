<template>
  <div class="page" data-test="wm-overview">
    <HmPageHead :title="$t('wm.title')" :sub="$t('wm.sub')">
      <el-button :loading="busy" data-test="wm-refresh" @click="refresh"><el-icon><Refresh /></el-icon>{{ $t('wm.refresh') }}</el-button>
      <el-button @click="router.push('/wm/settings')"><el-icon><Setting /></el-icon>{{ $t('wm.settings') }}</el-button>
    </HmPageHead>
    <HmSkeleton v-if="!d" variant="table" :rows="6" />
    <template v-else>
      <div class="grid g6" data-test="wm-kpis">
        <HmKpi v-for="k in d.kpi" :key="k.key" :label="k.label" :value="k.value" :format="k.key === 'amount' ? 'compact' : k.key === 'avail' ? 'num' : 'int'"
          :unit="k.key === 'avail' ? '%' : undefined" :digits="k.key === 'avail' ? 1 : undefined" :to="k.path" />
      </div>
      <div :class="['hm-card', 'flow', { full }]" data-test="wm-flow">
        <div class="fh">
          <span class="ft">{{ $t('wm.flowTitle') }}</span>
          <span class="muted small">{{ $t('wm.flowHint') }}<template v-if="d.rpt_at"> · {{ $t('wm.rptAt', [String(d.rpt_at).replace('T', ' ').slice(5, 16)]) }}</template></span>
          <span class="grow" />
          <el-button link :aria-label="$t('wm.fullscreen')" data-test="wm-full" @click="full = !full">⤢</el-button>
        </div>
        <div class="lanes">
          <div v-for="(g, i) in MAIN" :key="g" class="lane">
            <div class="lh">{{ grp(g) }}</div>
            <button v-for="n in nodes(g)" :key="n.key" type="button" class="node" :class="{ hot: n.n }" :data-test="'wm-node-' + n.key" @click="go(n)">
              <span class="nl">{{ n.label }}</span><span v-if="n.n !== null" class="nn hm-num">{{ n.n }}</span>
            </button>
            <span v-if="i < MAIN.length - 1" class="arrow" aria-hidden="true">→</span>
          </div>
        </div>
        <div class="side">
          <div v-for="g in SIDE" :key="g" class="lane">
            <div class="lh">{{ grp(g) }}</div>
            <div class="row">
              <button v-for="n in nodes(g)" :key="n.key" type="button" class="node" :class="{ hot: n.n }" :data-test="'wm-node-' + n.key" @click="go(n)">
                <span class="nl">{{ n.label }}</span><span v-if="n.n !== null" class="nn hm-num">{{ n.n }}</span>
              </button>
            </div>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// Warehouse overview (smartmom/wm/api.py /api/wm/overview): six dashboard KPIs and the business flow of all inventory objects and documents:
// inbound documents → warehouse jobs → stock ledger → warehouse jobs → outbound documents, plus transfers/adjustments, counting and lot traceability.
// Each node shows its open count and opens its page.
import { ElMessage } from 'element-plus';
import { onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get, post } from '../api';

const router = useRouter();
const d = ref<any>(null), busy = ref(false), full = ref(false);
const MAIN = ['in', 'job', 'ledger', 'out'];
const SIDE = ['adj', 'count', 'trace'];
const grp = (k: string) => (d.value?.groups || []).find((g: any) => g.key === k)?.label || k;
const nodes = (g: string) => (d.value?.nodes || []).filter((n: any) => n.group === g);
function go(n: any) { full.value = false; router.push(n.path); }
async function load() { d.value = await get('/api/wm/overview'); }
async function refresh() {
  busy.value = true;
  try { ElMessage.success((await post('/api/wm/refresh', {})).msg); await load(); } finally { busy.value = false; }
}
onMounted(load);
</script>

<style scoped>
.grid { display: grid; gap: var(--hm-gap); } .g6 { grid-template-columns: repeat(6, minmax(0, 1fr)); }
@media (max-width: 1100px) { .g6 { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
.flow { margin-top: var(--hm-gap); padding: 12px 14px; }
.flow.full { position: fixed; inset: 0; z-index: 2000; margin: 0; overflow: auto; border-radius: 0; }
.fh { display: flex; align-items: baseline; gap: 10px; margin-bottom: 10px; } .ft { font-weight: 600; } .grow { flex: 1; }
.lanes { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 28px; }
@media (max-width: 900px) { .lanes { grid-template-columns: 1fr 1fr; } }
.lane { position: relative; display: flex; flex-direction: column; gap: 6px; }
.lh { font-size: var(--hm-fs-sm); color: var(--hm-text-2); font-weight: 600; letter-spacing: .02em; }
.arrow { position: absolute; right: -22px; top: 45%; font-size: 18px; color: var(--hm-text-3, #999); }
.node { display: flex; justify-content: space-between; align-items: center; gap: 8px; text-align: left; border: 1px solid var(--hm-border); background: var(--hm-surface);
  border-radius: 8px; padding: 7px 10px; font: inherit; cursor: pointer; color: var(--hm-text); }
.node:hover { border-color: var(--hm-primary, #409eff); }
.node.hot .nn { background: var(--hm-text); color: var(--hm-surface); }
.nn { font-size: 12px; border-radius: 999px; padding: 0 7px; background: var(--hm-border); }
.side { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 18px; margin-top: 18px; padding-top: 12px; border-top: 1px dashed var(--hm-border); }
@media (max-width: 900px) { .side { grid-template-columns: 1fr; } }
.row { display: flex; flex-wrap: wrap; gap: 6px; } .row .node { flex: 1 1 140px; }
</style>
