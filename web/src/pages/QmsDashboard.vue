<template>
  <div class="page">
    <HmPageHead :title="$t('qms.dashTitle')" :sub="$t('qms.dashSub')">
      <template #meta><HmTag tone="neutral" class="hm-num">{{ d?.now || '' }}</HmTag></template>
      <el-button @click="router.push('/qms/calendar')"><el-icon><Calendar /></el-icon>{{ $t('qms.calendar') }}</el-button>
      <el-button @click="router.push('/qms/rules')"><el-icon><Operation /></el-icon>{{ $t('qms.rulesSim') }}</el-button>
      <el-button v-if="can('qms.presets.load')" :loading="busy === 'presets'" data-test="qms-presets" @click="presets"><el-icon><Box /></el-icon>{{ $t('qms.loadPresets') }}</el-button>
      <el-button v-if="can('qms.jobs.run')" type="primary" :loading="busy === 'jobs'" data-test="qms-jobs" @click="jobs"><el-icon><Refresh /></el-icon>{{ $t('qms.runJobs') }}</el-button>
    </HmPageHead>
    <HmSkeleton v-if="!d" variant="table" :rows="6" />
    <template v-else>
      <div class="grid g6" data-test="qms-kpis">
        <HmKpi v-for="k in d.kpis" :key="k.key" :label="k.name" :value="k.value" :unit="k.unit" :digits="k.unit === 'PPM' ? 0 : 1"
          :hint="k.den != null ? $t('qms.numDen', [k.num ?? 0, k.den ?? 0]) : (k.num != null ? String(k.num) : '')" />
      </div>
      <div class="grid g4 mt counts">
        <div v-for="c in COUNTS" :key="c.k" class="hm-card cnt" :class="{ hot: (d.counts[c.k] || 0) > 0 && c.hot }" role="button" tabindex="0"
          @click="router.push(c.to)" @keyup.enter="router.push(c.to)">
          <div class="n hm-num">{{ d.counts[c.k] ?? 0 }}</div><div class="l">{{ c.label }}</div>
        </div>
      </div>
      <div class="grid g2 mt">
        <HmCard :title="$t('qms.alerts')" :sub="$t('qms.alertsSub')">
          <HmEmpty v-if="!d.alerts.length" compact :title="$t('qms.noAlerts')" />
          <ul v-else class="lst" data-test="qms-alerts">
            <li v-for="(a, i) in d.alerts" :key="i" @click="a.link && router.push(a.link)">
              <HmTag :tone="a.state === 'escalated' || a.state === 'urgent' ? 'bad' : 'warn'">{{ STATE[a.state] || a.state }}</HmTag>
              <span class="t">{{ a.title }}</span><span class="muted small">{{ a.text }}</span>
            </li>
          </ul>
        </HmCard>
        <HmCard :title="$t('qms.todos')" :sub="$t('qms.todosSub')">
          <HmEmpty v-if="!d.todos.length" compact :title="$t('qms.noTodos')" />
          <ul v-else class="lst" data-test="qms-todos">
            <li v-for="(t, i) in d.todos" :key="i" @click="router.push(t.link)">
              <HmTag tone="primary">{{ KIND[t.kind] || t.kind }}</HmTag><span class="t">{{ t.title }}</span>
              <span v-if="t.due" class="muted small hm-num">{{ $t('qms.due', [String(t.due).slice(0, 10)]) }}</span>
            </li>
          </ul>
        </HmCard>
      </div>
      <HmCard class="mt" :title="$t('qms.tools')" :sub="$t('qms.toolsSub')">
        <div class="tools">
          <div class="tool"><span class="tl">{{ $t('qms.toolClaim') }}</span>
            <el-input v-model="t.code" size="small" style="width: 170px" :placeholder="$t('qms.toolClaimPh')" data-test="qms-claim-code" @keyup.enter="claim" />
            <el-button size="small" :disabled="!t.code" @click="claim">{{ $t('qms.toolClaimBtn') }}</el-button></div>
          <div v-if="can('qms.supplier_perf.create')" class="tool"><span class="tl">{{ $t('qms.toolPerf') }}</span>
            <el-date-picker v-model="t.month" type="month" value-format="YYYY-MM" size="small" style="width: 130px" />
            <el-button size="small" @click="perf">{{ $t('qms.toolRun') }}</el-button></div>
          <div v-if="can('qms.satisfaction_survey.create')" class="tool"><span class="tl">{{ $t('qms.toolSurvey') }}</span>
            <el-input v-model="t.period" size="small" style="width: 110px" placeholder="2026H2" />
            <el-button size="small" @click="survey">{{ $t('qms.toolRun') }}</el-button></div>
          <div v-if="can('qms.product_safety.create')" class="tool"><span class="tl">{{ $t('qms.toolSafety') }}</span>
            <el-button size="small" @click="safety">{{ $t('qms.toolRun') }}</el-button></div>
        </div>
      </HmCard>
      <HmCard class="mt" :title="$t('qms.objectives')" :sub="$t('qms.objectivesSub', [d.objectives.met, d.objectives.total, d.objectives.missed])">
        <el-table :data="d.objectives.items" size="small" @row-click="(r: any) => router.push('/e/quality_objective?id=' + r.id)">
          <el-table-column prop="code" :label="$t('qms.code')" width="100" />
          <el-table-column prop="title" :label="$t('qms.objective')" min-width="220" />
          <el-table-column :label="$t('qms.current')" width="110" align="right"><template #default="{ row }"><span class="hm-num">{{ fmt(row.current, 2) }}</span></template></el-table-column>
          <el-table-column :label="$t('qms.target')" width="110" align="right"><template #default="{ row }"><span class="hm-num">{{ fmt(row.target, 2) }}</span></template></el-table-column>
          <el-table-column :label="$t('qms.attain')" width="200"><template #default="{ row }">
            <el-progress v-if="row.attain != null" :percentage="Math.min(100, row.attain)" :status="row.status === 'met' ? 'success' : row.status === 'missed' ? 'exception' : 'warning'" :format="() => row.attain + '%'" />
          </template></el-table-column>
          <el-table-column :label="$t('qms.status')" width="100"><template #default="{ row }"><HmTag :tone="row.status === 'met' ? 'ok' : row.status === 'missed' ? 'bad' : row.status === 'watch' ? 'warn' : 'neutral'">{{ OBJ[row.status] }}</HmTag></template></el-table-column>
        </el-table>
      </HmCard>
    </template>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage } from 'element-plus';
import { onMounted, reactive, ref } from 'vue';
import { useRouter } from 'vue-router';
import { fmt, get, post } from '../api';
import { can } from '../perm';

const router = useRouter();
const d = ref<any>(null), busy = ref('');
const t = reactive<any>({ code: '', month: '', period: '' });
const COUNTS = [
  { k: 'ncr_open', label: $t('qms.cntNcr'), to: '/e/ncr', hot: true }, { k: 'capa_open', label: $t('qms.cntCapa'), to: '/e/report_8d', hot: false },
  { k: 'capa_overdue', label: $t('qms.cntCapaOverdue'), to: '/e/report_8d', hot: true }, { k: 'findings_open', label: $t('qms.cntFindings'), to: '/e/audit_finding', hot: true },
  { k: 'concession_open', label: $t('qms.cntConcession'), to: '/e/concession_req', hot: true }, { k: 'insp_todo', label: $t('qms.cntInsp'), to: '/e/insp_record?f_result=pending', hot: false },
  { k: 'scar_open', label: $t('qms.cntScar'), to: '/e/scar', hot: false }, { k: 'risk_high', label: $t('qms.cntRisk'), to: '/qms/risk', hot: true },
];
const STATE: Record<string, string> = { alert: $t('qms.stAlert'), escalated: $t('qms.stEscalated'), warn: $t('qms.stWarn'), urgent: $t('qms.stUrgent') };
const KIND: Record<string, string> = { concession: $t('qms.kConcession'), capa: 'CAPA', finding: $t('qms.kFinding'), insp: $t('qms.kInsp'), poka: $t('qms.kPoka'),
  drill: $t('qms.kDrill'), sample: $t('qms.kSample') };
const OBJ: Record<string, string> = { met: $t('qms.objMet'), watch: $t('qms.objWatch'), missed: $t('qms.objMissed'), pending: $t('qms.objPending') };
async function load() {
  d.value = await get('/api/qms/dashboard');
  const now = String(d.value.now || '');
  if (!t.month) t.month = now.slice(0, 7);
  if (!t.period && now) t.period = now.slice(0, 4) + (Number(now.slice(5, 7)) <= 6 ? 'H1' : 'H2');
}
async function presets() {
  busy.value = 'presets';
  try { const r = await post('/api/qms/presets'); ElMessage.success($t('qms.presetsDone', [Object.values(r.created || {}).reduce((a: number, b: any) => a + Number(b), 0)])); await load(); }
  finally { busy.value = ''; }
}
async function jobs() {
  busy.value = 'jobs';
  try { await post('/api/qms/jobs/run'); ElMessage.success($t('qms.jobsDone')); await load(); } finally { busy.value = ''; }
}
async function claim() {
  const r = await post('/api/qms/insp/claim', { code: t.code.trim() }); ElMessage.success(r.msg); t.code = ''; router.push('/e/insp_record?id=' + r.id);
}
async function perf() { const r = await post('/api/qms/perf/compute', t.month ? { period: t.month } : {}); ElMessage.success($t('qms.toolPerfDone', [r.n])); }
async function survey() { const r = await post('/api/qms/surveys/launch', t.period ? { period: t.period } : {}); ElMessage.success($t('qms.toolSurveyDone', [r.created])); }
async function safety() { const r = await post('/api/qms/safety/sync', {}); ElMessage.success($t('qms.toolSafetyDone', [r.created])); }
onMounted(load);
</script>

<style scoped>
.counts .cnt { padding: 10px 14px; cursor: pointer; display: flex; align-items: baseline; gap: 10px; }
.counts .cnt .n { font-size: 24px; font-weight: 600; }
.counts .cnt .l { color: var(--hm-text-2); }
.counts .cnt.hot .n { color: var(--hm-fault); }
.lst { list-style: none; margin: 0; padding: 0; max-height: 340px; overflow: auto; }
.lst li { display: flex; gap: 8px; align-items: center; padding: 6px 2px; border-bottom: 1px solid var(--hm-hairline); cursor: pointer; flex-wrap: wrap; }
.lst li .t { font-weight: 500; }
.tools { display: flex; flex-wrap: wrap; gap: 14px 26px; } .tool { display: flex; align-items: center; gap: 6px; } .tool .tl { color: var(--hm-text-2); }
</style>
