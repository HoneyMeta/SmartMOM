<template>
  <div class="page">
    <HmPageHead :title="$t('qms.rkTitle')" :sub="$t('qms.rkSub')">
      <el-button type="primary" @click="router.push('/e/risk_item?new=1')"><el-icon><Plus /></el-icon>{{ $t('qms.rkNew') }}</el-button>
      <el-button @click="router.push('/e/risk_item')"><el-icon><List /></el-icon>{{ $t('qms.rkList') }}</el-button>
    </HmPageHead>
    <div class="grid split">
      <HmCard :title="$t('qms.rkMatrix')" :sub="$t('qms.rkMatrixSub')">
        <div v-if="m" class="mx" data-test="risk-matrix">
          <div class="ylab">{{ $t('qms.rkLikelihood') }}</div>
          <div class="cells">
            <template v-for="l in [5, 4, 3, 2, 1]" :key="l">
              <div class="axis">{{ l }}</div>
              <div v-for="i in [1, 2, 3, 4, 5]" :key="i" class="cell" :class="['lv-' + m.levels[`${l}-${i}`], { sel: sel === `${l}-${i}` }]" role="button" tabindex="0"
                @click="sel = `${l}-${i}`" @keyup.enter="sel = `${l}-${i}`">
                <span class="sc">{{ l * i }}</span><b v-if="(m.cells[`${l}-${i}`] || []).length" class="cnt">{{ m.cells[`${l}-${i}`].length }}</b>
              </div>
            </template>
            <div /><div v-for="i in [1, 2, 3, 4, 5]" :key="'x' + i" class="axis">{{ i }}</div>
          </div>
          <div class="xlab">{{ $t('qms.rkImpact') }}</div>
        </div>
        <div class="legend"><span v-for="(v, k) in LV" :key="k" :class="'lv-' + k">{{ v }}</span></div>
      </HmCard>
      <HmCard :title="sel ? $t('qms.rkCell', [sel.split('-')[0], sel.split('-')[1]]) : $t('qms.rkAll')">
        <el-table :data="list" size="small" @row-click="(r: any) => router.push('/e/risk_item?id=' + r.id)">
          <el-table-column prop="code" :label="$t('qms.code')" width="120" /><el-table-column prop="title" :label="$t('qms.rkDesc')" min-width="220" />
          <el-table-column :label="$t('qms.rkLevel')" width="90"><template #default="{ row }"><span :class="'pill lv-' + row.level">{{ LV[row.level] || '—' }}</span></template></el-table-column>
          <el-table-column :label="$t('qms.status')" width="100"><template #default="{ row }">{{ ST[row.status] || row.status }}</template></el-table-column>
        </el-table>
      </HmCard>
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get } from '../api';

const router = useRouter();
const m = ref<any>(null), sel = ref('');
const LV: Record<string, string> = { low: $t('qms.lvLow'), medium: $t('qms.lvMedium'), high: $t('qms.lvHigh'), extreme: $t('qms.lvExtreme') };
const ST: Record<string, string> = { identified: $t('qms.rsIdentified'), mitigating: $t('qms.rsMitigating'), monitoring: $t('qms.rsMonitoring'), mitigated: $t('qms.rsMitigated'), closed: $t('qms.rsClosed') };
const list = computed(() => {
  if (!m.value) return [];
  const all = Object.values(m.value.cells).flat() as any[];
  return sel.value ? (m.value.cells[sel.value] || []) : all.sort((a, b) => ['extreme', 'high', 'medium', 'low'].indexOf(a.level) - ['extreme', 'high', 'medium', 'low'].indexOf(b.level));
});
onMounted(async () => { m.value = await get('/api/qms/risk/matrix'); });
</script>

<style scoped>
.split { grid-template-columns: minmax(0, 1fr) minmax(0, 1.1fr); align-items: start; }
@media (max-width: 1023px) { .split { grid-template-columns: minmax(0, 1fr); } }
.mx { display: grid; grid-template-columns: 22px 1fr; grid-template-rows: 1fr auto; gap: 4px; }
.ylab { writing-mode: vertical-rl; transform: rotate(180deg); text-align: center; color: var(--hm-text-3); font-size: var(--hm-fs-xs); }
.xlab { grid-column: 2; text-align: center; color: var(--hm-text-3); font-size: var(--hm-fs-xs); }
.cells { display: grid; grid-template-columns: 24px repeat(5, minmax(0, 1fr)); gap: 4px; }
.axis { display: flex; align-items: center; justify-content: center; color: var(--hm-text-3); font-size: var(--hm-fs-xs); }
.cell { aspect-ratio: 1.4; border-radius: 6px; position: relative; cursor: pointer; display: flex; align-items: center; justify-content: center; border: 2px solid transparent; }
.cell.sel { border-color: var(--hm-text-1); }
.cell .sc { position: absolute; left: 6px; top: 4px; font-size: 11px; opacity: .7; }
.cell .cnt { font-size: 20px; }
.lv-low { background: var(--hm-run-soft); color: var(--hm-run-ink); } .lv-medium { background: var(--hm-idle-soft); color: var(--hm-idle-ink); }
.lv-high { background: var(--hm-fault-soft); color: var(--hm-fault-ink); } .lv-extreme { background: var(--hm-fault); color: #fff; }
.legend { display: flex; gap: 8px; margin-top: 10px; } .legend span, .pill { padding: 1px 8px; border-radius: 10px; font-size: var(--hm-fs-xs); }
</style>
