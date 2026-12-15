<template>
  <div class="page mb">
    <HmPageHead :title="TITLE[kind] || kind" :sub="SUB[kind] || ''" />
    <HmToolbar>
      <el-date-picker v-if="kind !== 'team' && kind !== 'spc'" v-model="rng" type="daterange" value-format="YYYY-MM-DD" :range-separator="$t('mesBoard.to')"
        style="width: 260px" data-test="mb-range" @change="load" />
      <el-select v-if="kind === 'team'" v-model="shift" :placeholder="$t('common.shift')" clearable style="width: 160px" data-test="mb-shift" @change="load">
        <el-option v-for="s in d?.shifts || []" :key="s.id" :label="s.name" :value="s.id" />
      </el-select>
      <template #right>
        <el-button v-if="kind === 'performance'" data-test="mb-export" @click="exportPerf"><el-icon><Download /></el-icon>{{ $t('mesBoard.exportPieceDetail') }}</el-button>
        <el-button v-if="kind === 'performance' && can('roster.payroll.push')" type="primary" plain data-test="mb-push" @click="pushPay">{{ $t('mesBoard.pushPayroll') }}</el-button>
        <el-button v-if="kind === 'performance'" @click="router.push('/e/piece_rate')">{{ $t('mesBoard.pieceRates') }}</el-button>
        <el-button @click="load"><el-icon><Refresh /></el-icon>{{ $t('common.refresh') }}</el-button>
      </template>
    </HmToolbar>
    <div v-if="d?.kpis?.length" class="grid g4 mt">
      <HmKpi v-for="k in d.kpis" :key="k.label" :label="k.label" :value="k.value" :unit="k.unit" />
    </div>
    <el-tabs v-if="d" v-model="tab" class="mt" data-test="mb-tabs">
      <el-tab-pane v-for="t in d.tabs" :key="t.key" :label="`${t.label} (${t.rows.length})`" :name="t.key">
        <HmCard flush>
          <HmDataTable :columns="t.columns" :rows="t.rows" max-height="calc(100vh - 330px)" :clickable="t.rows.some((r: any) => r.link)" :data-test="'mb-table-' + t.key"
            @row-click="(r: any) => r.link && router.push(r.link)">
            <template v-for="c in t.columns.filter((x: any) => x.tag)" :key="c.key" #[`cell-${c.key}`]="{ row }">
              <HmTag v-if="row[c.key]" :tone="row[c.key + '_tone'] || 'neutral'">{{ row[c.key] }}</HmTag>
            </template>
          </HmDataTable>
        </HmCard>
        <div v-if="kind === 'spc' && t.rows.length" class="acts">
          <span class="muted">{{ $t('mesBoard.disposeHint') }}</span>
          <el-select v-model="spcRow" :placeholder="$t('mesBoard.characteristic')" style="width: 260px" filterable>
            <el-option v-for="r in t.rows" :key="r.char_code + r.station" :label="`${r.char} · ${r.station} · ${r.status}`" :value="r" />
          </el-select>
          <el-button :disabled="!spcRow" data-test="mb-spc-ncr" @click="dispose('ncr')">{{ $t('mesBoard.openNcr') }}</el-button>
          <el-button :disabled="!spcRow" type="danger" plain @click="dispose('andon')">{{ $t('mesBoard.qualityAndon') }}</el-button>
        </div>
      </el-tab-pane>
    </el-tabs>
    <HmSkeleton v-else variant="table" :rows="8" />
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage } from 'element-plus';
import { computed, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { get, post, tok } from '../api';
import { can } from '../perm';

const route = useRoute(), router = useRouter();
const kind = computed(() => String(route.params.kind || route.meta.kind || 'production'));
const TITLE: Record<string, string> = { production: $t('mesBoard.production'), quality: $t('mesBoard.quality'), inventory: $t('mesBoard.inventory'), team: $t('mesBoard.team'),
  downtime: $t('mesBoard.downtime'), performance: $t('mesBoard.performance'), spc: $t('mesBoard.spc') };
const SUB: Record<string, string> = { production: $t('mesBoard.productionSub'), quality: $t('mesBoard.qualitySub'), inventory: $t('mesBoard.inventorySub'),
  team: $t('mesBoard.teamSub'), downtime: $t('mesBoard.downtimeSub'), performance: $t('mesBoard.performanceSub'), spc: $t('mesBoard.spcSub') };
const d = ref<any>(null), tab = ref(''), rng = ref<string[] | null>(null), shift = ref<number | null>(null), spcRow = ref<any>(null);

async function load() {
  const qs = new URLSearchParams();
  if (rng.value) { qs.set('frm', rng.value[0]); qs.set('to', rng.value[1]); }
  if (shift.value) qs.set('shift', String(shift.value));
  d.value = await get(`/api/mes/board/${kind.value}?${qs}`);
  if (!d.value.tabs.some((t: any) => t.key === tab.value)) tab.value = d.value.tabs[0]?.key || '';
  if (!rng.value && d.value.from) rng.value = [d.value.from, d.value.to];
  if (d.value.shift && !shift.value) shift.value = d.value.shift.id;
}
function exportPerf() {
  const qs = new URLSearchParams(rng.value ? { frm: rng.value[0], to: rng.value[1] } : {});
  window.open(`/api/mes/perf.csv?${qs}&token=${tok()}`);
}
async function pushPay() {
  const r = await post('/api/mes/perf/push', rng.value ? { frm: rng.value[0], to: rng.value[1] } : {});
  (r.event ? ElMessage.success : ElMessage.warning)(r.msg);
}
async function dispose(action: string) {
  const r = await post('/api/mes/spc/dispose', { char: spcRow.value.char_code, station: spcRow.value.station, action });
  ElMessage.success(r.msg);
}
watch(kind, () => { d.value = null; rng.value = null; load(); }, { immediate: true });
</script>

<style scoped>
.mt { margin-top: var(--hm-gap); }
.acts { display: flex; gap: 8px; align-items: center; margin-top: 10px; flex-wrap: wrap; }
.muted { color: var(--hm-text-3); }
</style>
