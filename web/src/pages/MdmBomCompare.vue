<template>
  <div class="page">
    <HmPageHead :title="$t('mdmBom.title')" :sub="$t('mdmBom.sub')">
      <el-select v-model="a" filterable :placeholder="$t('mdmBom.from')" style="width: 260px" data-test="bom-a" @change="load">
        <el-option v-for="b in boms" :key="b.id" :label="lab(b)" :value="b.id" />
      </el-select>
      <el-icon><Right /></el-icon>
      <el-select v-model="b" filterable :placeholder="$t('mdmBom.to')" style="width: 260px" data-test="bom-b" @change="load">
        <el-option v-for="x in boms" :key="x.id" :label="lab(x)" :value="x.id" />
      </el-select>
      <el-button @click="router.push('/e/mbom')">{{ $t('mdmBom.list') }}</el-button>
    </HmPageHead>
    <HmEmpty v-if="!r" :title="$t('mdmBom.pick')" />
    <template v-else>
      <div class="grid g4" data-test="bom-sum">
        <HmKpi :label="$t('mdmBom.added')" :value="r.summary.added" format="int" />
        <HmKpi :label="$t('mdmBom.removed')" :value="r.summary.removed" format="int" />
        <HmKpi :label="$t('mdmBom.changed')" :value="r.summary.changed" format="int" />
        <HmKpi :label="$t('mdmBom.same')" :value="r.summary.same" format="int" />
      </div>
      <p v-if="r.header_changes.length" class="muted">{{ $t('mdmBom.header', [r.header_changes.map((k: string) => F[k] || k).join(', ')]) }}</p>
      <HmCard class="mt">
        <el-table :data="r.rows" size="small" data-test="bom-rows" :row-class-name="({ row }: any) => 'r-' + row.kind">
          <el-table-column prop="component" :label="$t('mdmBom.component')" min-width="200" />
          <el-table-column :label="$t('mdmBom.kind')" width="90"><template #default="{ row }"><HmTag :tone="TONE[row.kind]">{{ KIND[row.kind] }}</HmTag></template></el-table-column>
          <el-table-column :label="r.a.version" min-width="160"><template #default="{ row }"><span class="hm-num">{{ cell(row.a) }}</span></template></el-table-column>
          <el-table-column :label="r.b.version" min-width="160"><template #default="{ row }"><span class="hm-num">{{ cell(row.b) }}</span></template></el-table-column>
          <el-table-column :label="$t('mdmBom.changes')" min-width="160"><template #default="{ row }">{{ row.changes.map((k: string) => F[k] || k).join(', ') }}</template></el-table-column>
        </el-table>
      </HmCard>
    </template>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { onMounted, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { ent, get } from '../api';

const router = useRouter(), route = useRoute();
const boms = ref<any[]>([]), a = ref<number | null>(Number(route.query.a) || null), b = ref<number | null>(Number(route.query.b) || null), r = ref<any>(null);
const KIND: Record<string, string> = { added: $t('mdmBom.kAdded'), removed: $t('mdmBom.kRemoved'), changed: $t('mdmBom.kChanged'), same: $t('mdmBom.kSame') };
const TONE: Record<string, string> = { added: 'ok', removed: 'bad', changed: 'warn', same: 'neutral' };
const F: Record<string, string> = Object.fromEntries([...(ent('mbom_line')?.fields || []), ...(ent('mbom')?.fields || [])].map((f: any) => [f.name, f.label]));
const lab = (x: any) => `${x.code} · ${x.product__label || ''} ${x.version}`;
const cell = (x: any) => (x ? `${x.qty}${x.unit ? ' ' + x.unit : ''}${(x.per_qty ?? 1) !== 1 ? ' / ' + x.per_qty : ''}${x.loss_pct ? ' +' + x.loss_pct + '%' : ''}` : '—');
async function load() {
  if (!a.value || !b.value) return;
  r.value = await get(`/api/mdm/mbom/compare?a=${a.value}&b=${b.value}`);
  router.replace({ query: { a: String(a.value), b: String(b.value) } });
}
onMounted(async () => { boms.value = (await get('/api/e/mbom?size=500&sort=product')).items; load(); });
</script>

<style scoped>
:deep(.r-added) td { background: var(--hm-run-soft); } :deep(.r-removed) td { background: var(--hm-fault-soft); } :deep(.r-changed) td { background: var(--hm-idle-soft); }
</style>
