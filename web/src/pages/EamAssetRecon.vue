<template>
  <div class="page" data-test="eam-asset-recon">
    <HmPageHead :title="$t('eamAsset.title')" :sub="$t('eamAsset.sub')">
      <el-button @click="router.push('/e/fixed_asset')"><el-icon><Tickets /></el-icon>{{ $t('eamAsset.cards') }}</el-button>
      <el-button @click="router.push('/e/asset_ledger')"><el-icon><List /></el-icon>{{ $t('eamAsset.ledger') }}</el-button>
      <el-button v-perm:disable="'asset.depr.run'" type="primary" :loading="busy" data-test="ar-depr" @click="depr">{{ $t('eamAsset.depr') }}</el-button>
    </HmPageHead>
    <el-tabs v-model="tab">
      <el-tab-pane name="recon" :label="$t('eamAsset.recon')">
        <HmToolbar>
          <el-date-picker v-model="span" type="daterange" size="small" value-format="YYYY-MM-DD" :start-placeholder="$t('eamAsset.from')" :end-placeholder="$t('eamAsset.to')" />
          <el-button type="primary" size="small" data-test="ar-run" @click="load">{{ $t('eamAsset.run') }}</el-button>
          <template #right><HmTag v-if="d" :tone="d.diff.length ? 'bad' : 'ok'">{{ d.diff.length ? $t('eamAsset.diff0', [d.diff.length]) : $t('eamAsset.balanced') }}</HmTag></template>
        </HmToolbar>
        <div v-if="d" class="grid g4 mt-s">
          <HmKpi :label="$t('eamAsset.opening')" :value="d.total.opening" :digits="0" />
          <HmKpi v-for="(v, k) in d.total.by_type" :key="k" :label="ctype(k as string)" :value="v" :digits="0" />
          <HmKpi :label="$t('eamAsset.closing')" :value="d.total.closing" :digits="0" />
        </div>
        <HmCard flush class="mt-s">
          <el-table :data="d?.rows || []" size="small" data-test="ar-table" @row-click="(r: any) => openAsset(r.asset)">
            <el-table-column prop="asset" :label="$t('eamAsset.asset')" width="110" />
            <el-table-column prop="name" :label="$t('eamAsset.name')" min-width="140" />
            <el-table-column prop="dept" :label="$t('eamAsset.dept')" width="110" />
            <el-table-column :label="$t('eamAsset.opening')" width="120" align="right"><template #default="{ row }">{{ fmtNum(row.opening, 2) }}</template></el-table-column>
            <el-table-column :label="$t('eamAsset.moves')" min-width="200"><template #default="{ row }">
              <span v-for="(v, k) in row.moves" :key="k" class="kv">{{ ctype(k as string) }} <b>{{ fmtNum(v, 2) }}</b></span></template></el-table-column>
            <el-table-column :label="$t('eamAsset.closing')" width="120" align="right"><template #default="{ row }">{{ fmtNum(row.closing, 2) }}</template></el-table-column>
            <el-table-column :label="$t('eamAsset.card')" width="120" align="right"><template #default="{ row }">{{ fmtNum(row.card_net, 2) }}</template></el-table-column>
            <el-table-column label="" width="70"><template #default="{ row }"><HmTag :tone="row.ok ? 'ok' : 'bad'">{{ row.ok ? $t('eamAsset.ok') : $t('eamAsset.bad') }}</HmTag></template></el-table-column>
          </el-table>
        </HmCard>
      </el-tab-pane>
      <el-tab-pane name="asset" :label="$t('eamAsset.byAsset')">
        <HmToolbar><div class="rs"><RefSelect v-model="aid" entity="fixed_asset" /></div></HmToolbar>
        <HmCard v-if="h" :title="`${h.asset.code} ${h.asset.name}`" :sub="$t('eamAsset.netNow0', [fmtNum(h.asset.net, 2)])" flush class="mt-s">
          <el-table :data="h.items" size="small">
            <el-table-column prop="code" :label="$t('eamAsset.serial')" width="140" />
            <el-table-column prop="date" :label="$t('eamAsset.date')" width="110" />
            <el-table-column :label="$t('eamAsset.ctype')" width="90"><template #default="{ row }">{{ ctype(row.ctype) }}</template></el-table-column>
            <el-table-column prop="src" :label="$t('eamAsset.src')" width="140" />
            <el-table-column :label="$t('eamAsset.before')" width="120" align="right"><template #default="{ row }">{{ fmtNum(row.before_net, 2) }}</template></el-table-column>
            <el-table-column :label="$t('eamAsset.amount')" width="120" align="right"><template #default="{ row }">{{ fmtNum(row.amount, 2) }}</template></el-table-column>
            <el-table-column :label="$t('eamAsset.after')" width="120" align="right"><template #default="{ row }">{{ fmtNum(row.after_net, 2) }}</template></el-table-column>
            <el-table-column prop="dept" :label="$t('eamAsset.dept')" width="110" />
            <el-table-column prop="handler" :label="$t('eamAsset.handler')" width="90" />
            <el-table-column prop="remark" :label="$t('eamAsset.remark')" min-width="140" />
          </el-table>
        </HmCard>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage, ElMessageBox } from 'element-plus';
import { onMounted, ref, watch } from 'vue';
import { useRouter } from 'vue-router';
import { ent, get, post } from '../api';
import RefSelect from '../components/RefSelect.vue';
import { fmtNum } from '../design/format';

const router = useRouter();
const tab = ref('recon'), span = ref<any>(null), d = ref<any>(null), busy = ref(false), aid = ref<any>(null), h = ref<any>(null);
const ctype = (k: string) => ((ent('asset_ledger')?.fields || []).find((f: any) => f.name === 'ctype')?.enum || {})[k] || k;
async function load() {
  const qs = span.value?.length === 2 ? `start=${span.value[0]}&end=${span.value[1]}` : '';
  d.value = await get(`/api/eam/asset/reconcile?${qs}`);
}
async function depr() {
  const last = new Date(new Date().getFullYear(), new Date().getMonth(), 0);
  const def = `${last.getFullYear()}-${String(last.getMonth() + 1).padStart(2, '0')}`;
  const { value } = await ElMessageBox.prompt($t('eamAsset.period'), $t('eamAsset.depr'), { inputValue: def, inputPattern: /^\d{4}-\d{2}$/ });
  busy.value = true;
  try { const r = await post('/api/eam/asset/depreciate', { period: value }); ElMessage.success(r.msg); load(); } finally { busy.value = false; }
}
async function openAsset(code: string) {
  const r = await get(`/api/e/fixed_asset?q=${encodeURIComponent(code)}&size=1`);
  if (r.items[0]) { aid.value = r.items[0].id; tab.value = 'asset'; }
}
watch(aid, async (v) => { h.value = v ? await get(`/api/eam/asset/${v}/history`) : null; });
onMounted(load);
</script>

<style scoped>
.rs { width: 260px; }
.kv { display: inline-block; margin-right: 10px; font-size: 12px; }
</style>
