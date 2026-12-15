<template>
  <div class="page lt">
    <HmPageHead :title="$t('mesLots.title')" :sub="$t('mesLots.sub')" />
    <HmToolbar>
      <el-input v-model="q" :placeholder="$t('mesLots.search')" clearable style="width: 200px" @change="load" />
      <template #right><el-button type="primary" @click="router.push('/e/prod_lot?new=1')">{{ $t('mesLots.newLot') }}</el-button></template>
    </HmToolbar>
    <div class="two mt">
      <HmCard flush>
        <el-table :data="rows" size="small" height="calc(100vh - 260px)" highlight-current-row data-test="lt-table" @row-click="pick">
          <el-table-column prop="code" :label="$t('mesLots.lotNo')" width="160" /><el-table-column prop="source_lot" :label="$t('mesLots.source')" min-width="120" show-overflow-tooltip />
          <el-table-column :label="$t('common.workOrder')" width="120"><template #default="{ row }">{{ (row.work_order__label || '').split(' ')[0] }}</template></el-table-column>
          <el-table-column prop="qty" :label="$t('common.quantity')" width="70" align="right" />
          <el-table-column :label="$t('mesLots.mode')" width="70"><template #default="{ row }">{{ E('mode', row.mode) }}</template></el-table-column>
          <el-table-column prop="day" :label="$t('common.date')" width="100" />
          <el-table-column :label="$t('common.status')" width="80"><template #default="{ row }"><HmTag :tone="TONE[row.status]">{{ E('status', row.status) }}</HmTag></template></el-table-column>
        </el-table>
      </HmCard>
      <HmCard v-if="g" :title="$t('mesLots.genealogy', [g.lot.code])">
        <div class="acts">
          <el-button size="small" :disabled="!['wip', 'hold'].includes(g.lot.status)" data-test="lt-split" @click="act('split')">{{ $t('mesLots.split') }}</el-button>
          <el-button size="small" :disabled="g.lot.status !== 'wip'" @click="act('merge')">{{ $t('mesLots.merge') }}</el-button>
          <el-button size="small" type="warning" plain :disabled="g.lot.status !== 'wip'" @click="act('hold')">{{ $t('mesLots.hold') }}</el-button>
          <el-button size="small" :disabled="g.lot.status !== 'wip'" @click="act('finish')">{{ $t('mesLots.finish') }}</el-button>
        </div>
        <h4>{{ $t('mesLots.up') }}</h4>
        <div v-for="x in g.up" :key="'u' + x.id" class="nd">↑ <b>{{ x.code }}</b> <span class="muted">{{ E('mode', x.mode) }} · {{ x.qty }} · {{ E('status', x.status) }} → {{ x.child }}</span></div>
        <div v-if="!g.up.length" class="muted">—</div>
        <div class="me"><b>{{ g.lot.code }}</b> {{ g.lot.qty }} · {{ E('status', g.lot.status) }}</div>
        <h4>{{ $t('mesLots.down') }}</h4>
        <div v-for="x in g.down" :key="'d' + x.id" class="nd">↓ <b>{{ x.code }}</b> <span class="muted">{{ E('mode', x.mode) }} · {{ x.qty }} · {{ E('status', x.status) }} ← {{ x.parent }}</span></div>
        <div v-if="!g.down.length" class="muted">—</div>
        <p class="muted">{{ $t('mesLots.parts', [g.parts]) }}</p>
        <div v-for="h in g.holds" :key="h.id"><el-link type="warning" @click="router.push('/quality/hold')">{{ h.code }} {{ h.reason }}</el-link></div>
      </HmCard>
      <HmCard v-else><HmEmpty compact :title="$t('mesLots.pickOne')" /></HmCard>
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage, ElMessageBox } from 'element-plus';
import { onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { ent, get, post } from '../api';

const router = useRouter();
const rows = ref<any[]>([]), g = ref<any>(null), q = ref('');
const E = (f: string, v: any) => ent('prod_lot')?.fields.find((x: any) => x.name === f)?.enum?.[v] ?? v ?? '—';
const TONE: Record<string, string> = { wip: 'primary', split: 'neutral', merged: 'neutral', hold: 'bad', done: 'ok' };
async function load() { rows.value = (await get('/api/e/prod_lot?size=500' + (q.value ? '&q=' + encodeURIComponent(q.value) : ''))).items; }
async function pick(r: any) { g.value = await get(`/api/mes/lots/${r.id}/genealogy`); }
async function act(a: string) {
  const ask: Record<string, string> = { split: $t('mesLots.splitAsk'), merge: $t('mesLots.mergeAsk'), hold: $t('mesLots.holdAsk') };
  const key: Record<string, string> = { split: 'qtys', merge: 'lots', hold: 'reason' };
  const body: any = {};
  if (ask[a]) body[key[a]] = (await ElMessageBox.prompt(ask[a], g.value.lot.code)).value;
  const r = await post(`/api/e/prod_lot/${g.value.lot.id}/do/${a}`, body); ElMessage.success(r.msg);
  await load(); pick({ id: r.id && a === 'merge' ? r.id : g.value.lot.id });
}
onMounted(load);
</script>

<style scoped>
.mt { margin-top: var(--hm-gap); } .muted { color: var(--hm-text-3); }
.two { display: grid; grid-template-columns: minmax(0, 1.4fr) minmax(0, 1fr); gap: 12px; } @media (max-width: 1000px) { .two { grid-template-columns: 1fr; } }
.acts { display: flex; gap: 6px; flex-wrap: wrap; } .nd { padding: 3px 0; } .me { margin: 10px 0; padding: 8px 10px; background: var(--hm-primary-soft); border-radius: var(--hm-r-sm); }
</style>
