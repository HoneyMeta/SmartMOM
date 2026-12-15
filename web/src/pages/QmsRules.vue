<template>
  <div class="page">
    <HmPageHead :title="$t('qms.rlTitle')" :sub="$t('qms.rlSub')">
      <el-button v-for="(l, k) in LINKS" :key="k" @click="router.push(l.to)">{{ l.label }}</el-button>
    </HmPageHead>
    <el-tabs v-model="kind" @tab-change="reset">
      <el-tab-pane v-for="(t, k) in KINDS" :key="k" :name="k" :label="t" />
    </el-tabs>
    <div class="grid split">
      <HmCard :title="$t('qms.rlAttrs')" :sub="$t('qms.rlAttrsSub')">
        <el-form label-width="120px" data-test="rl-form">
          <el-form-item v-for="fd in FIELDS[kind]" :key="fd.k" :label="fd.l">
            <el-select v-if="fd.opts" v-model="attrs[fd.k]" clearable style="width:100%"><el-option v-for="(v, k2) in fd.opts" :key="k2" :label="v" :value="k2" /></el-select>
            <el-input v-else v-model="attrs[fd.k]" :placeholder="fd.ph || ''" />
          </el-form-item>
          <el-form-item>
            <el-button type="primary" :loading="busy" data-test="rl-sim" @click="simulate"><el-icon><Aim /></el-icon>{{ $t('qms.rlSimulate') }}</el-button>
            <el-button v-if="kind === 'timing' || kind === 'concession'" :loading="busy" data-test="rl-conflict" @click="conflicts"><el-icon><Warning /></el-icon>{{ $t('qms.rlConflicts') }}</el-button>
          </el-form-item>
        </el-form>
      </HmCard>
      <HmCard :title="$t('qms.rlResult')">
        <HmEmpty v-if="!res && !cf" compact :title="$t('qms.rlNoResult')" />
        <div v-if="res" data-test="rl-res">
          <p v-if="res.hit"><HmTag tone="ok">{{ $t('qms.rlHit') }}</HmTag> <b>{{ res.hit.code }} {{ res.hit.name }}</b> <span class="muted small">{{ res.hit.conditions }}</span></p>
          <p v-else-if="kind !== 'trigger'"><HmTag tone="warn">{{ $t('qms.rlNoHit') }}</HmTag></p>
          <template v-if="kind === 'timing' && res.deadlines">
            <el-descriptions :column="2" border size="small">
              <el-descriptions-item v-for="(v, k) in res.deadlines" :key="k" :label="DL[k] || k"><span class="hm-num">{{ v }}</span></el-descriptions-item>
            </el-descriptions>
          </template>
          <template v-if="kind === 'concession' && res.hit">
            <p v-if="res.direct_reject"><HmTag tone="bad">{{ $t('qms.rlDirectReject') }}</HmTag></p>
            <p v-else>{{ $t('qms.rlChain') }}: <b>{{ res.chain.join(' → ') || '—' }}</b> · {{ CUST[res.customer] || res.customer }}</p>
          </template>
          <template v-if="kind === 'severity' && res.hit"><p>{{ $t('qms.rlCapa') }}: <b>{{ CAPA[res.capa] || res.capa }}</b> · {{ HANDLE[res.handling] || res.handling }}</p></template>
          <el-table v-if="(res.hits || []).length" :data="res.hits" size="small" class="mt">
            <el-table-column prop="code" :label="$t('qms.code')" width="120" /><el-table-column prop="name" :label="$t('qms.name')" min-width="160" />
            <el-table-column v-if="kind !== 'trigger'" prop="priority" :label="$t('qms.priority')" width="80" />
            <el-table-column v-if="kind !== 'trigger'" prop="conditions" :label="$t('qms.conditions')" min-width="200" />
            <el-table-column v-if="kind === 'trigger'" prop="action" :label="$t('qms.action')" width="140" /><el-table-column v-if="kind === 'trigger'" prop="scope" :label="$t('qms.scope')" />
          </el-table>
          <p v-else-if="kind === 'trigger'" class="muted">{{ $t('qms.rlNoTrigger') }}</p>
        </div>
        <div v-if="cf" class="mt" data-test="rl-cf">
          <p v-if="cf.ok"><HmTag tone="ok">{{ $t('qms.rlNoConflict') }}</HmTag></p>
          <ul v-else class="cf"><li v-for="(x, i) in cf.conflicts" :key="i"><HmTag :tone="x.kind === 'shadowed' ? 'warn' : 'bad'">{{ x.kind === 'shadowed' ? $t('qms.rlShadowed') : $t('qms.rlSamePrio') }}</HmTag> {{ x.msg }}</li></ul>
        </div>
      </HmCard>
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { onMounted, reactive, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get, post } from '../api';

const router = useRouter();
const KINDS: Record<string, string> = { timing: $t('qms.rlTiming'), concession: $t('qms.rlConcession'), severity: $t('qms.rlSeverity'), trigger: $t('qms.rlTrigger') };
const LINKS = [{ to: '/e/qms_timing_rule', label: $t('qms.rlTiming') }, { to: '/e/concession_route', label: $t('qms.rlConcession') },
  { to: '/e/severity_rule', label: $t('qms.rlSeverity') }, { to: '/e/measure_trigger', label: $t('qms.rlTrigger') }];
const SEVS = { critical: $t('qms.sevCritical'), major: $t('qms.sevMajor'), minor: $t('qms.sevMinor') };
const opts = reactive<any>({ events: {}, mt: {} });
const FIELDS: Record<string, any[]> = reactive({
  timing: [{ k: 'event', l: $t('qms.fEvent'), opts: null }, { k: 'severity', l: $t('qms.fSeverity'), opts: SEVS },
    { k: 'customer_grade', l: $t('qms.fCustGrade'), opts: { general: $t('qms.cgGeneral'), strategic: $t('qms.cgStrategic') } }, { k: 'customer', l: $t('qms.fCustomer') },
    { k: 'defect', l: $t('qms.fDefect'), ph: 'D001' }, { k: 'qty', l: $t('qms.fQty') }],
  concession: [{ k: 'severity', l: $t('qms.fSeverity'), opts: SEVS },
    { k: 'content', l: $t('qms.fContent'), opts: { dimension: $t('qms.ctDim'), surface: $t('qms.ctSurface'), appearance: $t('qms.ctAppearance'), material: $t('qms.ctMaterial'), function: $t('qms.ctFunction') } },
    { k: 'char_class', l: $t('qms.fCharClass'), opts: { safety: $t('qms.ccSafety'), critical: $t('qms.ccCritical'), major: $t('qms.ccMajor'), general: $t('qms.ccGeneral') } },
    { k: 'product_class', l: $t('qms.fProductClass'), opts: { raw: $t('qms.pcRaw'), part: $t('qms.pcPart'), assembly: $t('qms.pcAssembly') } },
    { k: 'customer_grade', l: $t('qms.fCustGrade'), opts: { general: $t('qms.cgGeneral'), strategic: $t('qms.cgStrategic') } },
    { k: 'biz', l: $t('qms.fBiz'), opts: { normal: $t('qms.bizNormal'), urgent: $t('qms.bizUrgent') } }, { k: 'qty', l: $t('qms.fQty') }],
  severity: [{ k: 'defect_sev', l: $t('qms.fDefectSev'), opts: SEVS }, { k: 'qty', l: $t('qms.fQty') }, { k: 'source', l: $t('qms.fSource'), opts: { auto: $t('qms.srcAuto'), manual: $t('qms.srcManual') } },
    { k: 'station', l: $t('qms.fStation') }],
  trigger: [{ k: 'event', l: $t('qms.fEvent'), opts: null }, { k: 'equipment', l: $t('qms.fEquipmentId') }, { k: 'process', l: $t('qms.fProcessId') }, { k: 'material', l: $t('qms.fMaterialId') }],
});
const DL: Record<string, string> = { d3_due: 'D3', d4_due: 'D4', d7_due: 'D7', d8_due: 'D8' };
const CUST: Record<string, string> = { none: $t('qms.custNone'), notify: $t('qms.custNotify'), approve: $t('qms.custApprove') };
const CAPA: Record<string, string> = { mandatory: $t('qms.capaMandatory'), suggested: $t('qms.capaSuggested'), no: $t('qms.capaNo') };
const HANDLE: Record<string, string> = { reject: $t('qms.hReject'), review: $t('qms.hReview'), record: $t('qms.hRecord') };
const kind = ref('timing'), attrs = reactive<any>({}), res = ref<any>(null), cf = ref<any>(null), busy = ref(false);
function reset() { for (const k of Object.keys(attrs)) delete attrs[k]; res.value = null; cf.value = null; if (kind.value === 'timing') attrs.event = 'ncr'; if (kind.value === 'trigger') attrs.event = 'wo_release'; }
async function simulate() {
  busy.value = true;
  try {
    const a: any = {};
    for (const [k, v] of Object.entries(attrs)) if (v !== '' && v !== null && v !== undefined) a[k] = k === 'qty' ? Number(v) : v;
    res.value = await post('/api/qms/rules/simulate', { kind: kind.value, attrs: a });
  } finally { busy.value = false; }
}
async function conflicts() {
  busy.value = true;
  try { cf.value = await get('/api/qms/rules/conflicts?kind=' + kind.value); } finally { busy.value = false; }
}
onMounted(async () => {
  const o = await get('/api/qms/options');
  FIELDS.timing[0].opts = o.events; FIELDS.trigger[0].opts = o.mt_events; opts.events = o.events;
  reset();
});
</script>

<style scoped>
.split { grid-template-columns: minmax(0, 1fr) minmax(0, 1.2fr); align-items: start; }
@media (max-width: 1023px) { .split { grid-template-columns: minmax(0, 1fr); } }
.cf { margin: 0; padding-left: 4px; list-style: none; } .cf li { padding: 4px 0; }
</style>
