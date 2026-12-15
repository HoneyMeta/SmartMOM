<template>
  <div class="page" v-if="m">
    <HmPageHead :title="navTitle || m.title" :sub="$t('bpQuery.sub')">
      <template #meta><HmTag tone="neutral" class="hm-num" data-test="bpq-total">{{ $t('entityPage.n0Records', [total]) }}</HmTag></template>
    </HmPageHead>
    <HmToolbar>
      <template v-for="f in m.filters" :key="f.key">
        <el-date-picker v-if="f.t === 'date_from' || f.t === 'date_to'" v-model="flt[f.key]" type="date" value-format="YYYY-MM-DD" :placeholder="f.label" class="bpq-f" />
        <div v-else-if="f.t === 'ref'" class="bpq-ref"><RefSelect v-model="flt[f.key]" :entity="f.ref" /></div>
        <el-select v-else-if="f.t === 'enum'" v-model="flt[f.key]" :placeholder="f.label" clearable class="bpq-f">
          <el-option v-for="(v, k) in f.enum" :key="k" :label="v" :value="k" />
        </el-select>
        <el-input v-else v-model="flt[f.key]" :placeholder="f.label" clearable class="bpq-f" @change="load(1)" />
      </template>
      <el-button type="primary" data-test="bpq-search" @click="load(1)"><el-icon><Search /></el-icon>{{ $t('bpQuery.query') }}</el-button>
      <el-button link type="primary" @click="reset">{{ $t('entityPage.clearFilters') }}</el-button>
      <template #right>
        <el-button data-test="bpq-export" @click="exportCsv"><el-icon><Download /></el-icon>{{ $t('common.export') }}</el-button>
      </template>
    </HmToolbar>
    <div class="hm-card bpq-card">
      <el-table :data="rows" v-loading="loading" stripe style="width:100%" :height="tableH">
        <template #empty><HmEmpty compact icon="search" :title="$t('adminAudit.noMatchingRecords')" /></template>
        <el-table-column v-for="col in m.cols" :key="col.key" :prop="col.key" :label="col.label" :min-width="colW(col)" :align="col.t === 'num' || col.t === 'int' ? 'right' : undefined"
          show-overflow-tooltip>
          <template #default="{ row }"><span :class="{ mono: col.t === 'num' || col.t === 'int' || col.t === 'dt' }">{{ fmt(row[col.key], col.t) }}</span></template>
        </el-table-column>
      </el-table>
      <div class="bpq-pg">
        <el-pagination v-model:current-page="page" v-model:page-size="size" :total="total" :page-sizes="[50, 100, 200, 500]" layout="total, sizes, prev, pager, next"
          @current-change="load()" @size-change="load(1)" />
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
// Base-platform report queries (smartmom/bp/queries.py): one page for every /bp/q/<key> menu item. Read-only views over existing ledgers.
import { $t } from '../i18n';
import { computed, reactive, ref, watch } from 'vue';
import { useRoute } from 'vue-router';
import { get, tok } from '../api';
import RefSelect from '../components/RefSelect.vue';
import { ALL_NAV } from '../layout/nav';

const props = defineProps<{ qkey: string }>();
const route = useRoute();
const m = ref<any>(null), rows = ref<any[]>([]), total = ref(0), page = ref(1), size = ref(50), loading = ref(false);
const flt = reactive<Record<string, any>>({});
const navTitle = computed(() => ALL_NAV.find((x) => x.path === route.path)?.label || '');
const tableH = 'max(320px, calc(100vh - 318px * var(--hm-scale)))';
const colW = (c: any) => (c.t === 'dt' ? 150 : c.t === 'num' || c.t === 'int' ? 100 : c.t === 'bool' ? 80 : 130);
function fmt(v: any, t: string) {
  if (v === null || v === undefined || v === '') return '—';
  if (t === 'bool') return v ? '✓' : '—';
  if (t === 'dt') return String(v).slice(0, 16).replace('T', ' ');
  if (t === 'num') return Math.abs(+v) >= 100 ? (+v).toFixed(1) : String(+(+v).toFixed(4));
  return String(v);
}
function qs(extra: Record<string, string> = {}) {
  const q = new URLSearchParams(extra);
  for (const [k, v] of Object.entries(flt)) if (v !== '' && v !== null && v !== undefined) q.set(k, String(v));
  return q;
}
async function load(p?: number) {
  if (p) page.value = p;
  loading.value = true;
  try {
    const r = await get(`/api/bp/q/${props.qkey}?${qs({ page: String(page.value), size: String(size.value) })}`);
    m.value = r; rows.value = r.items; total.value = r.total;
  } finally { loading.value = false; }
}
function reset() { for (const k of Object.keys(flt)) flt[k] = ''; load(1); }
function exportCsv() { window.open(`/api/bp/q/${props.qkey}.csv?${qs()}&token=${tok()}`); }
watch(() => props.qkey, () => { for (const k of Object.keys(flt)) delete flt[k]; for (const [k, v] of Object.entries(route.query)) flt[k] = String(v); load(1); }, { immediate: true });
</script>

<style scoped>
.bpq-f { width: calc(150px * var(--hm-scale)); } .bpq-ref { width: calc(190px * var(--hm-scale)); }
.bpq-card { margin-top: var(--hm-gap); padding: 0; overflow: hidden; }
.bpq-pg { padding: 8px 12px; display: flex; justify-content: flex-end; border-top: 1px solid var(--hm-border); background: var(--hm-surface-2); }
</style>
