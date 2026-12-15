<template>
  <div class="page fd">
    <HmPageHead :title="$t('mesFeeding.title')" :sub="$t('mesFeeding.sub')" />
    <HmCard class="scan">
      <div class="row">
        <el-select v-model="station" filterable :placeholder="$t('common.workstation')" style="width: 200px" data-test="fd-station">
          <el-option v-for="w in wss" :key="w.code" :label="`${w.code} ${w.name}`" :value="w.code" />
        </el-select>
        <el-select v-model="emp" filterable clearable :placeholder="$t('common.operator')" style="width: 180px"><el-option v-for="e in emps" :key="e.id" :label="`${e.code} ${e.name}`" :value="e.id" /></el-select>
        <ScanInput :placeholder="$t('mesFeeding.scanHint')" :global="false" data-test="fd-scan" @scan="scan" />
      </div>
      <div v-if="last" class="res" :class="last.ok ? 'ok' : 'bad'" data-test="fd-result">
        <b>{{ last.label }}</b><span>{{ last.msg }}</span><small class="muted">{{ last.work_order }} {{ last.lot || '' }} {{ last.expiry ? '· ' + last.expiry : '' }}</small>
      </div>
      <p class="muted small">{{ $t('mesFeeding.formats') }}</p>
    </HmCard>
    <HmToolbar class="mt">
      <el-checkbox v-model="blocked" data-test="fd-blocked" @change="load">{{ $t('mesFeeding.blockedOnly') }}</el-checkbox>
      <span class="muted">{{ $t('mesFeeding.counts', [counts.ok || 0, total - (counts.ok || 0)]) }}</span>
      <template #right><el-button @click="load"><el-icon><Refresh /></el-icon>{{ $t('common.refresh') }}</el-button></template>
    </HmToolbar>
    <HmCard flush class="mt">
      <el-table :data="rows" size="small" height="calc(100vh - 420px)" data-test="fd-table">
        <el-table-column prop="code" :label="$t('mesFeeding.record')" width="130" /><el-table-column prop="station" :label="$t('common.workstation')" width="100" />
        <el-table-column :label="$t('common.workOrder')" width="130"><template #default="{ row }">{{ (row.work_order__label || '').split(' ')[0] }}</template></el-table-column>
        <el-table-column :label="$t('mesFeeding.scanned')" min-width="160"><template #default="{ row }">{{ row.material__label || row.scan }}</template></el-table-column>
        <el-table-column prop="bom_req" :label="$t('mesFeeding.bomReq')" min-width="140" show-overflow-tooltip />
        <el-table-column :label="$t('mesFeeding.lot')" width="150"><template #default="{ row }">{{ row.lot || '—' }}<small v-if="row.supplier" class="muted"> {{ row.supplier }}</small></template></el-table-column>
        <el-table-column :label="$t('common.result')" width="140"><template #default="{ row }"><HmTag :tone="row.result === 'ok' ? 'ok' : 'bad'">{{ R[row.result] }}</HmTag></template></el-table-column>
        <el-table-column prop="msg" :label="$t('common.description')" min-width="200" show-overflow-tooltip />
        <el-table-column prop="employee__label" :label="$t('common.operator')" width="100" />
        <el-table-column :label="$t('common.time')" width="100"><template #default="{ row }">{{ (row.time || '').slice(5, 16) }}</template></el-table-column>
      </el-table>
    </HmCard>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { computed, onMounted, ref } from 'vue';
import { call, ent, get } from '../api';
import ScanInput from '../components/biz/ScanInput.vue';

const R: Record<string, string> = ent('feed_check')?.fields.find((f: any) => f.name === 'result')?.enum || {};
const station = ref(''), emp = ref<number | null>(null), wss = ref<any[]>([]), emps = ref<any[]>([]), rows = ref<any[]>([]), counts = ref<any>({}), blocked = ref(false), last = ref<any>(null);
const total = computed(() => Object.values(counts.value).reduce((a: number, b: any) => a + Number(b), 0));
async function load() { const r = await get(`/api/mes/feed/list?blocked=${blocked.value ? 1 : 0}`); rows.value = r.items; counts.value = r.counts; }
async function scan(code: string) {
  if (!station.value) { last.value = { ok: false, label: $t('mesFeeding.pickStation'), msg: '' }; return; }
  try { last.value = await call('POST', '/api/mes/feed/scan', { station: station.value, code, employee: emp.value || undefined }, true); } catch (e: any) { last.value = { ok: false, label: $t('common.error'), msg: e?.message || String(e) }; }
  load();
}
onMounted(async () => {
  const o = await get('/api/station/options');
  wss.value = o.workstations.filter((w: any) => w.equipment); emps.value = o.employees; emp.value = o.me || null;
  station.value = wss.value.find((w: any) => w.code.includes('CNC'))?.code || wss.value[0]?.code || '';
  load();
});
</script>

<style scoped>
.mt { margin-top: var(--hm-gap); } .row { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; } .row > :last-child { flex: 1; min-width: 240px; }
.res { margin-top: 12px; padding: 12px 14px; border-radius: var(--hm-r-md); display: flex; flex-direction: column; gap: 2px; font-size: var(--hm-fs-lg); }
.res.ok { background: var(--hm-run-soft); color: var(--hm-run-ink); } .res.bad { background: var(--hm-fault-soft); color: var(--hm-fault-ink); }
.muted { color: var(--hm-text-3); } .small { font-size: var(--hm-fs-xs); margin: 8px 0 0; }
</style>
