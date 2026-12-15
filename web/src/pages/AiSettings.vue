<template>
  <div class="page" data-test="ai-settings">
    <HmPageHead :title="$t('common.aiFeatures')" :sub="$t('aiSettings.costPolicySub')">
      <template v-if="isAdmin">
        <el-button :disabled="busy" data-test="ai-all-demand" @click="setAll(true)">{{ $t('aiSettings.turnOnDemand') }}</el-button>
        <el-button :disabled="busy" @click="setAll(false)">{{ $t('aiSettings.turnAllOff') }}</el-button>
      </template>
    </HmPageHead>
    <el-alert v-if="!isAdmin" type="info" :closable="false" show-icon :title="$t('aiSettings.onlyAdministratorsCanChangeAi')" style="margin-bottom:14px" />
    <el-alert v-if="s && (s.demo || s.record) && !s.demo_ui" type="warning" :closable="false" show-icon :title="$t('aiSettings.demoStillOn')" style="margin-bottom:14px" data-test="ai-demo-left">
      <el-button v-if="isAdmin" size="small" type="warning" plain @click="save({ demo: false, record: false })">{{ $t('aiSettings.turnDemoOff') }}</el-button>
    </el-alert>

    <div v-if="s" class="top grid">
      <div class="master hm-card" :class="{ on: s.global }">
        <div class="mt">
          <span class="spk" aria-hidden="true" />
          <div class="mtx"><b>{{ $t('aiSettings.aiMasterSwitch') }}</b><small>{{ s.global ? $t('aiSettings.masterOnHint') : $t('aiSettings.masterOffHint') }}</small></div>
          <el-switch v-model="s.global" size="large" :disabled="!isAdmin || busy" data-test="ai-global" @change="save({ global: s.global })" />
        </div>
        <div class="llm">
          <span>{{ $t('common.llm') }}</span><b :class="s.llm_configured ? 'ok' : 'warn'">{{ s.llm_configured ? $t('aiSettings.configured') : $t('aiSettings.notConfigured') }}</b>
          <span v-if="s.model" class="hm-mono">{{ s.model }}</span>
          <span class="muted">{{ $t('aiSettings.theLlmConnectionIsConfigured') }}</span>
        </div>
      </div>
      <div class="usage hm-card" data-test="ai-usage">
        <div class="uh"><b>{{ $t('aiSettings.todayUsage') }}</b><span class="muted small">{{ u.day }}</span>
          <HmTag v-if="u.exceeded" tone="warn">{{ $t('aiSettings.quotaReached') }}</HmTag></div>
        <div class="bar"><span>{{ $t('aiSettings.calls') }}</span><el-progress :percentage="Math.round((u.calls_pct || 0) * 100)" :status="u.calls_pct >= 1 ? 'exception' : undefined" :stroke-width="8" />
          <b class="hm-num" data-test="ai-usage-calls">{{ u.calls }} / {{ u.limits?.calls }}</b></div>
        <div class="bar"><span>Token</span><el-progress :percentage="Math.round((u.tokens_pct || 0) * 100)" :status="u.tokens_pct >= 1 ? 'exception' : undefined" :stroke-width="8" />
          <b class="hm-num">{{ fmtN(u.tokens) }} / {{ fmtN(u.limits?.tokens) }}</b></div>
        <p v-if="u.exceeded" class="small warnt">{{ u.reason }}</p>
        <p v-else-if="byFeat" class="small muted">{{ $t('aiSettings.byFeature', [byFeat]) }}</p>
        <p v-if="u.refused" class="small muted">{{ $t('aiSettings.refusedToday', [u.refused]) }}</p>
        <div class="bud">
          <span>{{ $t('aiSettings.dailyLimit') }}</span>
          <el-input-number v-model="bud.calls" :min="1" :max="100000" :step="50" size="small" controls-position="right" :disabled="!isAdmin" data-test="ai-budget-calls" />
          <span class="muted small">{{ $t('aiSettings.callsUnit') }}</span>
          <el-input-number v-model="bud.tokens" :min="1000" :max="200000000" :step="50000" size="small" controls-position="right" :disabled="!isAdmin" data-test="ai-budget-tokens" />
          <span class="muted small">token</span>
          <el-button v-if="isAdmin" size="small" :disabled="busy || !budChanged" data-test="ai-budget-save" @click="save({ budget: { ...bud } })">{{ $t('common.save') }}</el-button>
        </div>
      </div>
    </div>

    <div v-if="s" class="mode-row">
      <div class="mode hm-card">
        <b>{{ $t('common.runMode') }}</b>
        <el-radio-group v-model="modeSel" :disabled="!isAdmin || busy || !s.global" data-test="ai-mode" @change="setMode">
          <el-radio-button value="live">{{ $t('aiSettings.liveLlm') }}</el-radio-button>
          <el-radio-button value="demo">{{ $t('watchFeed.demoMode') }}</el-radio-button>
          <el-radio-button value="record">{{ $t('aiSettings.recordDemo') }}</el-radio-button>
        </el-radio-group>
        <p class="muted small">{{ MODE_TIP[modeSel] }}</p>
        <p v-if="isAdmin" class="small rec">{{ $t('aiSettings.recorded') }} <b class="hm-num">{{ recCount }}</b> {{ $t('aiSettings.demoAnswers') }}<span v-if="recByFeat" class="muted">{{ $t('aiSettings.n0', [recByFeat]) }}</span></p>
      </div>
    </div>

    <template v-if="s">
      <section v-for="k in KINDS" :key="k" class="grp" :class="k" :data-test="'ai-kind-' + k">
        <div class="gh"><b>{{ kindLabel(k) }}</b>
          <HmTag v-if="k === 'background'" tone="warn" data-test="ai-bg-warning">{{ $t('aiSettings.bgWarning') }}</HmTag>
          <span class="muted small">{{ KIND_TIP[k] }}</span></div>
        <div class="feats grid">
          <div v-for="f in s.labels.filter((x: any) => (x.kind || 'demand') === k)" :key="f.key" class="feat hm-card" :class="{ on: s.features[f.key], eff: s.effective[f.key], bg: k === 'background' }">
            <div class="fh">
              <b>{{ f.label }}</b>
              <HmTag :tone="s.effective[f.key] ? (k === 'background' ? 'warn' : 'ok') : s.features[f.key] ? 'warn' : 'neutral'">{{ s.effective[f.key] ? $t('common.available') : s.features[f.key] ? $t('aiSettings.waitingForMasterSwitch') : $t('common.off') }}</HmTag>
              <span class="grow" />
              <el-switch v-model="s.features[f.key]" :disabled="!isAdmin || busy" :data-test="'ai-feat-' + f.key" @change="save({ features: { [f.key]: s.features[f.key] } })" />
            </div>
            <p class="fd">{{ f.desc }}</p>
            <p v-if="k === 'background' && s.features[f.key]" class="fd warnt">{{ $t('aiSettings.bgWarning') }}</p>
          </div>
        </div>
      </section>
    </template>
    <HmSkeleton v-else variant="table" :rows="6" />
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage } from 'element-plus';
import { computed, onMounted, ref } from 'vue';
import { setAiSwitches } from '../ai';
import { call, get, session } from '../api';
import { refreshShell } from '../layout/shell';

const s = ref<any>(null), busy = ref(false), modeSel = ref('live'), recs = ref<any[]>([]);
const bud = ref<{ calls: number; tokens: number }>({ calls: 300, tokens: 400000 });
const isAdmin = computed(() => (session.user?.role_list || []).includes('admin'));
const KINDS = ['demand', 'background', 'local'];
const KIND_TIP: Record<string, string> = { demand: $t('aiSettings.kindDemandTip'), background: $t('aiSettings.kindBackgroundTip'), local: $t('aiSettings.kindLocalTip') };
const kindLabel = (k: string) => s.value?.kinds?.find((x: any) => x.key === k)?.label || k;
const MODE_TIP: Record<string, string> = {
  live: $t('aiSettings.callsTheRealLlmUses'),
  demo: $t('aiSettings.replaysRecordedAiAnswersWithout'),
  record: $t('aiSettings.callsTheRealLlmAnd'),
};
// Today's usage and the daily limit (GET /api/ai/switches → usage, budget)
const u = computed(() => s.value?.usage || {});
const budChanged = computed(() => !!s.value && (bud.value.calls !== s.value.budget?.calls || bud.value.tokens !== s.value.budget?.tokens));
const fmtN = (n: any) => (typeof n === 'number' ? n.toLocaleString() : '—');
const byFeat = computed(() => Object.entries(u.value.by || {}).filter(([, v]: any) => v.calls)
  .map(([k, v]: any) => `${s.value?.labels.find((x: any) => x.key === k)?.label || k} ${v.calls}`).join($t('common.k42')));
const recCount = computed(() => recs.value.length);
const recByFeat = computed(() => {
  const c: Record<string, number> = {};
  for (const r of recs.value) c[r.feature] = (c[r.feature] || 0) + 1;
  return Object.entries(c).map(([k, n]) => `${s.value?.labels.find((x: any) => x.key === k)?.label || k} ${n}`).join($t('common.k42'));
});

function apply(v: any) {
  s.value = JSON.parse(JSON.stringify(v));
  modeSel.value = v.demo ? 'demo' : v.record ? 'record' : 'live';
  bud.value = { calls: v.budget?.calls ?? 300, tokens: v.budget?.tokens ?? 400000 };
  setAiSwitches(v);
  refreshShell();
}
async function load() {
  apply(await get('/api/ai/switches'));
  if (isAdmin.value && s.value?.demo_ui) recs.value = (await get('/api/ai/demo/recordings', true).catch(() => ({ items: [] }))).items;
}
// Toggling several switches in a row: requests are queued and sent in order, only the last response refreshes the UI (switches aren't disabled while saving so clicks aren't swallowed; stale responses don't override newer clicks)
let chain: Promise<any> = Promise.resolve(), seq = 0;
function save(patch: any) {
  const my = ++seq;
  chain = chain.then(async () => {
    try { const v = await call('PUT', '/api/ai/switches', patch); if (my === seq) apply(v); ElMessage({ type: 'success', message: $t('common.saved'), duration: 1000, grouping: true }); }
    catch { if (my === seq) await load(); }
  });
  return chain;
}
function setMode(m: any) { save({ demo: m === 'demo', record: m === 'record' }); }
// "Turn on on-demand features": master switch + every on-demand feature; background (scheduled) features stay as they are, since they use quota without anyone using them.
async function setAll(on: boolean) {
  busy.value = true;
  try { await save(on ? { global: true, features: Object.fromEntries(s.value.labels.filter((f: any) => f.kind === 'demand').map((f: any) => [f.key, true])) } : { global: false }); }
  finally { busy.value = false; }
}
onMounted(load);
</script>

<style scoped>
.top { grid-template-columns: minmax(0, 1fr) minmax(0, 1.2fr); margin-bottom: 14px; }
.master, .mode, .usage { padding: 16px 18px; }
.mode-row { margin-bottom: 14px; }
.master { position: relative; overflow: hidden; }
.master.on { border-color: transparent; background: linear-gradient(var(--hm-surface), var(--hm-surface)) padding-box, var(--hm-ai-grad) border-box; border: 1px solid transparent; }
.mt { display: flex; align-items: center; gap: 14px; }
.spk { width: 30px; height: 30px; background: var(--hm-text-3); clip-path: polygon(50% 0, 62% 38%, 100% 50%, 62% 62%, 50% 100%, 38% 62%, 0 50%, 38% 38%); flex: none; }
.on .spk { background: var(--hm-ai-grad); }
.mtx { flex: 1; display: flex; flex-direction: column; } .mtx b { font-size: 16px; } .mtx small { color: var(--hm-text-3); font-size: 12.5px; margin-top: 2px; }
.llm { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-top: 14px; padding-top: 12px; border-top: 1px dashed var(--hm-border); font-size: 12.5px; color: var(--hm-text-2); }
.uh { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
.bar { display: grid; grid-template-columns: 52px minmax(0, 1fr) auto; align-items: center; gap: 10px; font-size: 12.5px; margin: 4px 0; }
.bud { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 10px; padding-top: 10px; border-top: 1px dashed var(--hm-border); font-size: 12.5px; }
.bud .el-input-number { width: 130px; }
.usage p { margin: 6px 0 0; line-height: 1.6; }
.warnt { color: var(--hm-amber-ink); }
.mode > b { display: block; margin-bottom: 10px; } .mode p { margin: 10px 0 0; line-height: 1.7; } .rec b { color: var(--hm-text); }
.grp { margin-bottom: 16px; }
.gh { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin: 4px 0 8px; } .gh b { font-size: 14px; }
.feats { grid-template-columns: repeat(4, minmax(0, 1fr)); }
.feat { padding: 12px 14px; transition: border-color var(--hm-dur-2), box-shadow var(--hm-dur-2); }
.feat.eff { border-color: rgba(21, 163, 74, .35); }
.feat.bg.eff { border-color: rgba(217, 119, 6, .45); }
.fh { display: flex; align-items: center; gap: 8px; } .fh b { font-size: 14px; } .grow { flex: 1; }
.fd { margin: 8px 0 0; font-size: 12px; color: var(--hm-text-3); line-height: 1.6; min-height: 38px; }
.fd.warnt { min-height: 0; margin-top: 4px; color: var(--hm-amber-ink); }
@media (max-width: 1279px) { .feats { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 900px) { .top, .feats { grid-template-columns: 1fr; } }
</style>
