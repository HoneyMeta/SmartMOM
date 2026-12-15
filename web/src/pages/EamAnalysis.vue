<template>
  <div class="page" data-test="eam-analysis">
    <HmPageHead :title="$t('eamAna.title')" :sub="$t('eamAna.sub')">
      <el-segmented v-model="days" :options="[7, 30, 90].map((x) => ({ label: $t('eamAna.lastDays', [x]), value: x }))" @change="load" />
      <el-button @click="router.push('/impl/reports')"><el-icon><DataAnalysis /></el-icon>{{ $t('eamAna.designer') }}</el-button>
    </HmPageHead>
    <el-tabs v-model="tab" data-test="ea-tabs" @tab-change="load">
      <el-tab-pane name="reliability" :label="$t('eamAna.reliability')">
        <HmCard flush>
          <el-table :data="data.reliability?.rows || []" size="small" v-loading="busy" data-test="ea-rel">
            <el-table-column prop="workshop" :label="$t('eamAna.workshop')" min-width="120" />
            <el-table-column prop="equipment" :label="$t('eamAna.equipCount')" width="80" align="right" />
            <el-table-column :label="$t('eamAna.mtbf')" width="110" align="right"><template #default="{ row }"><span class="hm-num">{{ fmtNum(row.mtbf_h) }}</span></template></el-table-column>
            <el-table-column :label="$t('eamAna.failRate')" width="110" align="right"><template #default="{ row }"><span class="hm-num">{{ fmtNum(row.fail_per_1000h) }}</span></template></el-table-column>
            <el-table-column :label="$t('eamAna.mttr')" width="100" align="right"><template #default="{ row }"><span class="hm-num">{{ fmtNum(row.mttr_h) }}</span></template></el-table-column>
            <el-table-column :label="$t('eamAna.availability')" width="90" align="right"><template #default="{ row }"><span class="hm-num">{{ fmtPct(row.availability) }}</span></template></el-table-column>
            <el-table-column :label="$t('eamAna.oee')" width="80" align="right"><template #default="{ row }"><span class="hm-num">{{ fmtPct(row.oee) }}</span></template></el-table-column>
            <el-table-column :label="$t('eamAna.health')" width="90" align="right"><template #default="{ row }"><span class="hm-num">{{ fmtNum(row.health) }}</span></template></el-table-column>
            <el-table-column prop="alarms_month" :label="$t('eamAna.alarmsMonth')" width="100" align="right" />
            <el-table-column :label="$t('eamAna.rating')" width="90"><template #default="{ row }"><HmTag :tone="row.rating === 'good' ? 'ok' : row.rating === 'watch' ? 'warn' : 'bad'">{{ $t(`eamAna.rate_${row.rating}`) }}</HmTag></template></el-table-column>
          </el-table>
        </HmCard>
        <p class="t3 small">{{ $t('eamAna.relNote') }}</p>
      </el-tab-pane>
      <el-tab-pane name="repairs" :label="$t('eamAna.repairs')">
        <HmCard flush>
          <el-table :data="data.repairs?.rows || []" size="small" v-loading="busy" data-test="ea-rep">
            <el-table-column prop="rank" :label="$t('eamAna.rank')" width="60" />
            <el-table-column prop="code" :label="$t('eamAna.code')" width="100" />
            <el-table-column prop="name" :label="$t('eamAna.name')" min-width="130" />
            <el-table-column prop="workshop" :label="$t('eamAna.workshop')" width="110" />
            <el-table-column prop="count" :label="$t('eamAna.count')" width="80" align="right" />
            <el-table-column :label="$t('eamAna.hours')" width="100" align="right"><template #default="{ row }"><span class="hm-num">{{ fmtNum(row.hours) }}</span></template></el-table-column>
            <el-table-column :label="$t('eamAna.cost')" width="110" align="right"><template #default="{ row }"><span class="hm-num">{{ fmtNum(row.cost, 0) }}</span></template></el-table-column>
            <el-table-column :label="$t('eamAna.mttr')" width="90" align="right"><template #default="{ row }"><span class="hm-num">{{ fmtNum(row.mttr_h) }}</span></template></el-table-column>
            <el-table-column label="" width="80"><template #default="{ row }"><el-button link type="primary" size="small" @click="router.push(`/e/repair_order?f_equipment=${row.equipment_id}`)">{{ $t('eamAna.detail') }}</el-button></template></el-table-column>
          </el-table>
        </HmCard>
      </el-tab-pane>
      <el-tab-pane name="costs" :label="$t('eamAna.costs')">
        <HmCard flush>
          <el-table :data="data.costs?.rows || []" size="small" v-loading="busy" data-test="ea-cost" show-summary :summary-method="costSum">
            <el-table-column type="index" width="50" />
            <el-table-column prop="name" :label="$t('eamAna.equipment')" min-width="130" />
            <el-table-column prop="code" :label="$t('eamAna.code')" width="100" />
            <el-table-column prop="count" :label="$t('eamAna.count')" width="80" align="right" />
            <el-table-column prop="parts" :label="$t('eamAna.parts')" width="100" align="right" />
            <el-table-column prop="labor" :label="$t('eamAna.labor')" width="100" align="right" />
            <el-table-column prop="outsource" :label="$t('eamAna.outsource')" width="100" align="right" />
            <el-table-column prop="total" :label="$t('eamAna.total')" width="110" align="right" />
            <el-table-column :label="$t('eamAna.share')" width="90" align="right"><template #default="{ row }"><span class="hm-num">{{ fmtPct(row.share) }}</span></template></el-table-column>
          </el-table>
        </HmCard>
      </el-tab-pane>
      <el-tab-pane name="labor" :label="$t('eamAna.labor2')">
        <HmCard flush>
          <el-table :data="data.labor?.rows || []" size="small" v-loading="busy" data-test="ea-labor">
            <el-table-column prop="employee" :label="$t('eamAna.person')" width="100" />
            <el-table-column prop="team" :label="$t('eamAna.team')" width="110" />
            <el-table-column prop="post" :label="$t('eamAna.post')" min-width="110" />
            <el-table-column prop="orders" :label="$t('eamAna.orders')" width="80" align="right" />
            <el-table-column prop="hours" :label="$t('eamAna.totalHours')" width="90" align="right" />
            <el-table-column prop="normal" :label="$t('eamAna.normalHours')" width="90" align="right" />
            <el-table-column prop="overtime" :label="$t('eamAna.overtime')" width="90" align="right" />
            <el-table-column prop="out" :label="$t('eamAna.outHours')" width="90" align="right" />
            <el-table-column :label="$t('eamAna.resp')" width="100" align="right"><template #default="{ row }"><span class="hm-num">{{ fmtNum(row.resp_min) }}</span></template></el-table-column>
            <el-table-column :label="$t('eamAna.util')" width="100" align="right"><template #default="{ row }"><span class="hm-num">{{ fmtPct(row.utilization) }}</span></template></el-table-column>
          </el-table>
        </HmCard>
      </el-tab-pane>
      <el-tab-pane name="benchmark" :label="$t('eamAna.benchmark')">
        <HmToolbar><el-select v-model="tpl" size="small" style="width: 220px" @change="load">
          <el-option v-for="t in data.benchmark?.templates || []" :key="t.code" :label="`${t.name} (${t.n})`" :value="t.code" /></el-select></HmToolbar>
        <HmCard flush class="mt-s">
          <el-table :data="data.benchmark?.rows || []" size="small" v-loading="busy" data-test="ea-bench">
            <el-table-column prop="rank" :label="$t('eamAna.rank')" width="60" />
            <el-table-column :label="$t('eamAna.equipment')" min-width="140"><template #default="{ row }">{{ row.code }} {{ row.name }}</template></el-table-column>
            <el-table-column prop="place" :label="$t('eamAna.place')" min-width="130" />
            <el-table-column :label="$t('eamAna.health')" width="80" align="right"><template #default="{ row }">{{ fmtNum(row.health) }}</template></el-table-column>
            <el-table-column :label="$t('eamAna.oee')" width="80" align="right"><template #default="{ row }"><span :title="row.oee_reason || undefined">{{ fmtPct(row.oee) }}</span></template></el-table-column>
            <el-table-column :label="$t('eamAna.timeUtil')" width="90" align="right"><template #default="{ row }">{{ fmtPct(row.util) }}</template></el-table-column>
            <el-table-column :label="$t('eamAna.idleKw')" width="90" align="right"><template #default="{ row }">{{ fmtNum(row.idle_kw) }}</template></el-table-column>
            <el-table-column prop="fails_month" :label="$t('eamAna.failsMonth')" width="90" align="right" />
            <el-table-column :label="$t('eamAna.mtbf')" width="100" align="right"><template #default="{ row }">{{ fmtNum(row.mtbf_h) }}</template></el-table-column>
            <el-table-column :label="$t('eamAna.gap')" width="90" align="right"><template #default="{ row }">{{ row.gap === null || row.gap === undefined ? '—' : fmtPct(row.gap) }}</template></el-table-column>
            <el-table-column :label="$t('eamAna.rating')" width="100"><template #default="{ row }"><HmTag v-if="row.rating" :tone="row.rating === 'best' || row.rating === 'near' ? 'ok' : row.rating === 'gap' ? 'warn' : 'bad'">{{ $t(`eamAna.rate_${row.rating}`) }}</HmTag><span v-else class="t3" :title="row.oee_reason || undefined">—</span></template></el-table-column>
          </el-table>
        </HmCard>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { onMounted, reactive, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { get } from '../api';
import { fmtNum, fmtPct } from '../design/format';
import './aiActions';

const route = useRoute(), router = useRouter();
const tab = ref(String(route.query.tab || 'reliability')), days = ref(30), busy = ref(false), tpl = ref('');
const data = reactive<Record<string, any>>({});
const URL: Record<string, string> = { reliability: 'reliability', repairs: 'repairs', costs: 'costs', labor: 'labor', benchmark: 'benchmark' };
async function load() {
  busy.value = true;
  try {
    data[tab.value] = await get(`/api/eam/analysis/${URL[tab.value]}?days=${days.value}${tab.value === 'benchmark' && tpl.value ? '&template=' + encodeURIComponent(tpl.value) : ''}`);
    if (tab.value === 'benchmark') tpl.value = data.benchmark.template;
  } finally { busy.value = false; }
}
function costSum({ columns, data: rows }: any) {
  return columns.map((c: any, i: number) => (i === 1 ? $t('eamAna.sum') : ['parts', 'labor', 'outsource', 'total', 'count'].includes(c.property)
    ? fmtNum(rows.reduce((s: number, r: any) => s + (+r[c.property] || 0), 0), 0) : ''));
}
watch(() => route.query.tab, (v) => { if (v && v !== tab.value) { tab.value = String(v); load(); } });
onMounted(load);
</script>
