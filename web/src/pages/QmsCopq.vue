<template>
  <div class="page">
    <HmPageHead :title="$t('qms.cqTitle')" :sub="$t('qms.cqSub')">
      <el-select v-model="year" style="width: 110px" @change="load"><el-option v-for="y in years" :key="y" :label="String(y)" :value="y" /></el-select>
      <el-date-picker v-model="period" type="month" value-format="YYYY-MM" style="width: 140px" />
      <el-button v-if="can('qms.copq_entry.create')" type="primary" :loading="busy" data-test="copq-collect" @click="collect"><el-icon><Coin /></el-icon>{{ $t('qms.cqCollect') }}</el-button>
      <el-button @click="router.push('/e/copq_entry')"><el-icon><List /></el-icon>{{ $t('qms.cqEntries') }}</el-button>
    </HmPageHead>
    <template v-if="r">
      <div class="grid g4">
        <HmKpi v-for="c in r.categories" :key="c.category" :label="CAT[c.category]" :value="c.ytd" format="num" :digits="0" unit="CNY"
          :hint="$t('qms.cqShare', [c.share]) + (c.yoy != null ? ' · ' + $t('qms.cqYoy', [c.yoy]) : '')" />
      </div>
      <div class="grid split mt">
        <HmCard :title="$t('qms.cqByQuarter')" :sub="$t('qms.cqTotal', [fmt(r.total, 0), r.failure_share ?? '—'])">
          <Chart :option="opt" :height="280" :ai="$t('qms.cqTitle')" />
        </HmCard>
        <HmCard :title="$t('qms.cqItems')" flush>
          <el-table :data="r.items" size="small" max-height="420" data-test="copq-items">
            <el-table-column :label="$t('qms.cqCategory')" width="110" show-overflow-tooltip><template #default="{ row }">{{ CAT[row.category] }}</template></el-table-column>
            <el-table-column prop="item" :label="$t('qms.cqItem')" min-width="170" show-overflow-tooltip />
            <el-table-column v-for="q in 4" :key="q" :label="'Q' + q" width="72" align="right"><template #default="{ row }"><span class="hm-num">{{ fmt(row.q[q - 1], 0) }}</span></template></el-table-column>
            <el-table-column :label="$t('qms.cqYtd')" width="96" align="right"><template #default="{ row }"><b class="hm-num">{{ fmt(row.ytd, 0) }}</b></template></el-table-column>
            <el-table-column :label="$t('qms.cqShareCol')" width="72" align="right"><template #default="{ row }"><span class="hm-num">{{ row.share }}%</span></template></el-table-column>
            <el-table-column :label="$t('qms.cqYoyCol')" width="80" align="right"><template #default="{ row }"><span class="hm-num" :class="{ up: row.yoy > 0 }">{{ row.yoy == null ? '—' : row.yoy + '%' }}</span></template></el-table-column>
          </el-table>
        </HmCard>
      </div>
    </template>
    <HmSkeleton v-else variant="table" :rows="6" />
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage } from 'element-plus';
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import Chart from '../components/Chart.vue';
import { fmt, get, post, session } from '../api';
import { can } from '../perm';

const router = useRouter();
const now = new Date(String(session.now || '').replace(' ', 'T') || Date.now());
const year = ref(isNaN(now.getFullYear()) ? new Date().getFullYear() : now.getFullYear());
const years = computed(() => [0, 1, 2].map((k) => year.value - k + (k === 0 ? 0 : 0)).concat([]).sort((a, b) => b - a));
const period = ref(`${year.value}-${String((isNaN(now.getMonth()) ? new Date().getMonth() : now.getMonth()) + 1).padStart(2, '0')}`);
const r = ref<any>(null), busy = ref(false);
const CAT: Record<string, string> = { prevention: $t('qms.cqPrevention'), appraisal: $t('qms.cqAppraisal'), internal: $t('qms.cqInternal'), external: $t('qms.cqExternal') };
const opt = computed(() => r.value ? {
  tooltip: { trigger: 'axis' }, legend: { top: 0 }, grid: { left: 50, right: 12, top: 30, bottom: 24 },
  xAxis: { type: 'category', data: ['Q1', 'Q2', 'Q3', 'Q4'] }, yAxis: { type: 'value' },
  series: r.value.categories.map((c: any) => ({ name: CAT[c.category], type: 'bar', stack: 'c', data: c.q })),
} : {});
async function load() { r.value = await get('/api/qms/copq?year=' + year.value); }
async function collect() {
  busy.value = true;
  try { const x = await post('/api/qms/copq/collect', { period: period.value }); ElMessage.success($t('qms.cqCollected', [x.total])); await load(); } finally { busy.value = false; }
}
onMounted(load);
</script>

<style scoped>
.split { grid-template-columns: minmax(0, 1fr) minmax(0, 1.4fr); align-items: start; }
@media (max-width: 1279px) { .split { grid-template-columns: minmax(0, 1fr); } }
.up { color: var(--hm-fault-ink); }
</style>
