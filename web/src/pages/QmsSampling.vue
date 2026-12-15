<template>
  <div class="page">
    <HmPageHead :title="$t('qms.smpTitle')" :sub="$t('qms.smpSub')">
      <el-button @click="router.push('/e/sampling_plan')"><el-icon><Document /></el-icon>{{ $t('qms.smpPlans') }}</el-button>
      <el-button @click="router.push('/e/sampling_switch')"><el-icon><Switch /></el-icon>{{ $t('qms.smpSwitch') }}</el-button>
      <el-button @click="router.push('/e/skip_rule')"><el-icon><DArrowRight /></el-icon>{{ $t('qms.smpSkip') }}</el-button>
    </HmPageHead>
    <div class="grid split">
      <HmCard :title="$t('qms.smpCalc')" :sub="$t('qms.smpCalcSub')">
        <el-form label-width="120px" class="calc">
          <el-form-item :label="$t('qms.smpByPlan')">
            <el-select v-model="f.plan" clearable filterable style="width:100%" :placeholder="$t('qms.smpByPlanPh')" data-test="smp-plan">
              <el-option v-for="p in plans" :key="p.id" :label="`${p.code} ${p.name}`" :value="p.id" /></el-select>
          </el-form-item>
          <el-form-item :label="$t('qms.smpLot')"><el-input-number v-model="f.lot" :min="1" :controls="false" style="width:100%" data-test="smp-lot" /></el-form-item>
          <template v-if="!f.plan">
            <el-form-item label="AQL"><el-select v-model="f.aql" filterable style="width:100%"><el-option v-for="a in aqls" :key="a" :label="a" :value="a" /></el-select></el-form-item>
            <el-form-item :label="$t('qms.smpLevel')"><el-select v-model="f.level" style="width:100%"><el-option v-for="l in LEVELS" :key="l" :label="l" :value="l" /></el-select></el-form-item>
          </template>
          <el-form-item :label="$t('qms.smpSeverity')">
            <el-radio-group v-model="f.severity"><el-radio-button v-for="(v, k) in SEV" :key="k" :value="k">{{ v }}</el-radio-button></el-radio-group>
          </el-form-item>
          <el-form-item><el-button type="primary" :loading="busy" data-test="smp-run" @click="calc">{{ $t('qms.smpRun') }}</el-button></el-form-item>
        </el-form>
        <div v-if="r" class="res" data-test="smp-result">
          <div class="big"><span>{{ $t('qms.smpN') }}</span><b class="hm-num">{{ r.n }}</b></div>
          <div class="big"><span>Ac</span><b class="hm-num ok">{{ r.ac }}</b></div>
          <div class="big"><span>Re</span><b class="hm-num bad">{{ r.re }}</b></div>
          <div class="big" v-if="r.letter"><span>{{ $t('qms.smpLetter') }}</span><b class="hm-num">{{ r.letter }}</b></div>
          <p class="muted small">
            <template v-if="r.arrow">{{ $t('qms.smpArrow', [r.from_letter, r.arrow === 'up' ? '↑' : '↓', r.letter]) }} </template>
            <template v-if="r.full">{{ $t('qms.smpFull') }} </template>
            {{ $t('qms.smpRule', [r.ac, r.re]) }}
            <template v-if="r.tighter_ac != null && r.ac >= 2">{{ $t('qms.smpScore', [r.tighter_ac]) }}</template>
          </p>
        </div>
      </HmCard>
      <HmCard :title="$t('qms.smpRec')" :sub="$t('qms.smpRecSub')">
        <el-form label-width="90px">
          <el-form-item :label="$t('qms.material')"><RefSelect v-model="rc.material" entity="material" /></el-form-item>
          <el-form-item :label="$t('qms.supplier')"><RefSelect v-model="rc.supplier" entity="supplier" /></el-form-item>
          <el-form-item><el-button :disabled="!rc.material" :loading="rc.busy" @click="recommend"><el-icon><MagicStick /></el-icon>{{ $t('qms.smpRecRun') }}</el-button></el-form-item>
        </el-form>
        <div v-if="rc.r" class="rec" data-test="smp-rec">
          <p><HmTag tone="primary">AQL {{ rc.r.recommend.aql }}</HmTag> <HmTag>{{ rc.r.recommend.level }}</HmTag> <HmTag :tone="rc.r.severity === 'tightened' ? 'warn' : 'neutral'">{{ SEV[rc.r.severity] || rc.r.severity }}</HmTag>
            <HmTag v-if="rc.r.recommend.skip" tone="ok">{{ $t('qms.smpSkipOk') }}</HmTag></p>
          <p class="muted small">{{ $t('qms.smpHist', [rc.r.lots, rc.r.rejected]) }}</p>
          <div class="md">{{ rc.r.text }}</div>
        </div>
      </HmCard>
    </div>
    <HmCard class="mt" :title="$t('qms.smpTable')" :sub="$t('qms.smpTableSub')">
      <el-radio-group v-model="tsev" size="small" @change="loadTable"><el-radio-button v-for="(v, k) in SEV3" :key="k" :value="k">{{ v }}</el-radio-button></el-radio-group>
      <div class="tbl-wrap">
        <table v-if="table" class="aql" data-test="smp-table">
          <thead><tr><th>{{ $t('qms.smpLetter') }}</th><th>n</th><th v-for="a in table.aqls" :key="a">{{ a }}</th></tr></thead>
          <tbody><tr v-for="row in table.rows" :key="row.letter" :class="{ cur: r && r.letter === row.letter && tsev === f.severity }">
            <th>{{ row.letter }}</th><td class="hm-num">{{ row.n }}</td>
            <td v-for="(cell, i) in row.cells" :key="i" :class="{ arrow: !Array.isArray(cell), hit: hitCell(row.letter, i) }">{{ Array.isArray(cell) ? `${cell[0]} ${cell[1]}` : (cell === 'up' ? '↑' : '↓') }}</td>
          </tr></tbody>
        </table>
      </div>
    </HmCard>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { onMounted, reactive, ref } from 'vue';
import { useRouter } from 'vue-router';
import RefSelect from '../components/RefSelect.vue';
import { get } from '../api';

const router = useRouter();
const LEVELS = ['S-1', 'S-2', 'S-3', 'S-4', 'I', 'II', 'III'];
const SEV: Record<string, string> = { normal: $t('qms.sevNormal'), tightened: $t('qms.sevTightened'), reduced: $t('qms.sevReduced') };
const SEV3 = SEV;
const f = reactive<any>({ plan: null, lot: 1000, aql: '1.0', level: 'II', severity: 'normal' });
const r = ref<any>(null), busy = ref(false), plans = ref<any[]>([]), aqls = ref<string[]>([]), table = ref<any>(null), tsev = ref('normal');
const rc = reactive<any>({ material: null, supplier: null, busy: false, r: null });
async function calc() {
  busy.value = true;
  try {
    const qs = new URLSearchParams({ lot: String(f.lot || 1), aql: f.aql, level: f.level, severity: f.severity, plan: String(f.plan || 0) });
    r.value = await get('/api/qms/sampling/calc?' + qs);
    if (tsev.value !== f.severity) { tsev.value = f.severity; await loadTable(); }
  } finally { busy.value = false; }
}
async function loadTable() { table.value = await get('/api/qms/sampling/table?severity=' + tsev.value); }
function hitCell(letter: string, i: number) { return !!r.value && !f.plan && r.value.letter === letter && table.value?.aqls[i] === f.aql && tsev.value === f.severity; }
async function recommend() {
  rc.busy = true;
  try { rc.r = await get(`/api/qms/sampling/recommend?material=${rc.material}&supplier=${rc.supplier || 0}`); } finally { rc.busy = false; }
}
onMounted(async () => {
  const [o, p] = await Promise.all([get('/api/qms/options'), get('/api/e/sampling_plan?size=200')]);
  aqls.value = o.aqls; plans.value = p.items;
  await Promise.all([calc(), loadTable()]);
});
</script>

<style scoped>
.split { grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr); align-items: start; }
@media (max-width: 1023px) { .split { grid-template-columns: minmax(0, 1fr); } }
.res { display: flex; flex-wrap: wrap; gap: 18px; align-items: baseline; border-top: 1px solid var(--hm-hairline); padding-top: 10px; }
.res .big { display: flex; flex-direction: column; } .res .big span { color: var(--hm-text-3); font-size: var(--hm-fs-xs); }
.res .big b { font-size: 26px; } .res .ok { color: var(--hm-run-ink); } .res .bad { color: var(--hm-fault-ink); }
.res p { flex-basis: 100%; margin: 0; }
.md { white-space: pre-wrap; line-height: 1.6; font-size: 13px; }
.tbl-wrap { overflow: auto; margin-top: 8px; max-height: 520px; }
table.aql { border-collapse: collapse; font-size: 12px; }
table.aql th, table.aql td { border: 1px solid var(--hm-border); padding: 2px 5px; text-align: center; white-space: nowrap; }
table.aql thead th { position: sticky; top: 0; background: var(--hm-surface-2); }
table.aql td.arrow { color: var(--hm-text-3); }
table.aql tr.cur th { background: var(--hm-setup-soft); }
table.aql td.hit { background: var(--hm-setup); color: #fff; font-weight: 600; }
</style>
