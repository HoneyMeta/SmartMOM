<template>
  <div class="page cl">
    <HmPageHead :title="$t('mesCollab.title')" :sub="$t('mesCollab.sub')" />
    <HmToolbar>
      <el-radio-group v-model="st"><el-radio-button value="">{{ $t('common.all') }}</el-radio-button><el-radio-button v-for="s in statuses" :key="s" :value="s">{{ s }}</el-radio-button></el-radio-group>
      <template #right>
        <el-button data-test="cl-export" @click="exportCsv"><el-icon><Download /></el-icon>{{ $t('mesCollab.export') }}</el-button>
        <el-button @click="load"><el-icon><Refresh /></el-icon>{{ $t('common.refresh') }}</el-button>
      </template>
    </HmToolbar>
    <div v-if="d" class="grid g4 mt"><HmKpi v-for="k in d.kpis" :key="k.label" :label="k.label" :value="k.value" /></div>
    <HmCard v-if="d" flush class="mt">
      <HmDataTable :columns="d.columns" :rows="rows" clickable max-height="calc(100vh - 340px)" data-test="cl-table" @row-click="open">
        <template #cell-status="{ row }"><HmTag :tone="row.status_tone">{{ row.status }}</HmTag></template>
      </HmDataTable>
    </HmCard>
    <el-drawer v-model="dr" :title="det ? $t('mesCollab.flowOf', [det.work_order.code]) : ''" size="min(760px, 96vw)">
      <template v-if="det">
        <div class="acts">
          <el-select v-model="shop" :placeholder="$t('common.workshop')" style="width: 160px"><el-option v-for="s in shops" :key="s" :label="s" :value="s" /></el-select>
          <el-button type="primary" plain data-test="cl-urge" @click="urge">{{ $t('mesCollab.urge') }}</el-button>
          <el-button data-test="cl-push" @click="push">{{ $t('mesCollab.push') }}</el-button>
          <el-button @click="router.push('/e/work_order?id=' + det.work_order.id)">{{ $t('common.workOrder') }}</el-button>
        </div>
        <div class="flow">
          <div v-for="f in det.flow" :key="f.seq" class="st" :class="'s-' + f.status">
            <div class="h"><b>{{ f.seq }} {{ f.process }}</b><small>{{ f.shop }}</small></div>
            <div class="hm-num">{{ $t('mesCollab.goodOfPlan', [f.good || 0, f.plan]) }}<span v-if="f.ng"> · {{ $t('common.defective') }} {{ f.ng }}</span></div>
            <div v-if="f.waiting" class="wt">{{ $t('mesCollab.waiting', [f.waiting]) }}</div>
            <div v-for="r in f.repairs" :key="r.id"><el-link type="danger" @click="router.push('/e/repair_order?id=' + r.id)">{{ $t('mesCollab.repair', [r.code]) }}</el-link></div>
            <small class="muted">{{ f.assignee }}</small>
          </div>
        </div>
        <h4>{{ $t('mesCollab.relatedNcr') }}</h4>
        <el-tag v-for="n in det.ncrs" :key="n.id" class="tg" @click="router.push('/e/ncr?id=' + n.id)">{{ n.code }}</el-tag><span v-if="!det.ncrs.length" class="muted">—</span>
        <h4>{{ $t('mesCollab.log') }}</h4>
        <div v-for="l in det.logs" :key="l.id" class="lg"><span class="muted hm-num">{{ (l.time || '').slice(5, 16) }}</span> <HmTag tone="neutral">{{ KIND[l.kind] || l.kind }}</HmTag> {{ l.content }} <small class="muted">{{ l.by }}</small></div>
      </template>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage } from 'element-plus';
import { computed, onMounted, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { get, post, tok } from '../api';

const route = useRoute(), router = useRouter();
const d = ref<any>(null), st = ref(''), dr = ref(false), det = ref<any>(null), shop = ref('');
const KIND: Record<string, string> = { urge: $t('mesCollab.kUrge'), push: $t('mesCollab.kPush'), note: $t('mesCollab.kNote'), bottleneck: $t('mesCollab.kBottleneck') };
const statuses = computed(() => [...new Set((d.value?.rows || []).map((r: any) => r.status))] as string[]);
const rows = computed(() => (d.value?.rows || []).filter((r: any) => !st.value || r.status === st.value));
const shops = computed(() => [...new Set((det.value?.flow || []).map((f: any) => f.shop))] as string[]);
async function load() { d.value = await get('/api/mes/collab'); if (route.query.wo) open({ id: Number(route.query.wo) }); }
async function open(r: any) { det.value = await get('/api/mes/collab/' + r.id); shop.value = det.value.flow.find((f: any) => f.waiting)?.shop || ''; dr.value = true; }
async function urge() { const r = await post(`/api/mes/collab/${det.value.work_order.id}/urge`, { workshop: shop.value }); ElMessage.success(r.msg); open(det.value.work_order); }
async function push() { const r = await post(`/api/mes/collab/${det.value.work_order.id}/push`, {}); ElMessage.success(r.msg); open(det.value.work_order); }
function exportCsv() { window.open('/api/mes/collab.csv?token=' + tok()); }
onMounted(load);
</script>

<style scoped>
.mt { margin-top: var(--hm-gap); }
.acts { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 12px; }
.flow { display: flex; gap: 8px; flex-wrap: wrap; }
.st { border: 1px solid var(--hm-border); border-radius: var(--hm-r-md); padding: 8px 10px; min-width: 150px; background: var(--hm-surface-2); }
.st.s-running { border-color: var(--hm-primary); } .st.s-done { background: var(--hm-run-soft); }
.st .h { display: flex; justify-content: space-between; gap: 8px; } .wt { color: var(--hm-idle-ink); font-weight: 600; }
.tg { margin: 0 6px 6px 0; cursor: pointer; } .lg { padding: 4px 0; border-bottom: 1px solid var(--hm-hairline); }
.muted { color: var(--hm-text-3); }
</style>
