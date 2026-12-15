<template>
  <div class="page" data-test="eam-tlife">
    <HmPageHead :title="$t('eamTool.title')" :sub="$t('eamTool.sub')">
      <el-button @click="router.push('/e/tooling')"><el-icon><Tickets /></el-icon>{{ $t('eamTool.register') }}</el-button>
      <el-button @click="router.push('/e/tooling_txn')"><el-icon><Switch /></el-icon>{{ $t('eamTool.txns') }}</el-button>
      <el-button @click="router.push('/e/tooling_policy')"><el-icon><Setting /></el-icon>{{ $t('eamTool.policies') }}</el-button>
    </HmPageHead>
    <div class="grid g4">
      <HmKpi :label="$t('eamTool.total')" :value="d?.items.length" format="int" :loading="!d" />
      <HmKpi :label="$t('eamTool.lv_watch')" :value="d ? d.counts.watch || 0 : null" format="int" :loading="!d" />
      <HmKpi :label="$t('eamTool.lv_yellow')" :value="d ? d.counts.yellow || 0 : null" format="int" :status="d?.counts.yellow ? 'warn' : ''" :loading="!d" />
      <HmKpi :label="$t('eamTool.lv_red')" :value="d ? d.counts.red || 0 : null" format="int" :status="d?.counts.red ? 'bad' : 'ok'" :loading="!d" />
    </div>
    <HmToolbar class="mt">
      <el-segmented v-model="kind" :options="[{ label: $t('eamTool.all'), value: '' }, { label: $t('eamTool.mold'), value: 'mold' }, { label: $t('eamTool.fixture'), value: 'fixture' }]" size="small" @change="load" />
      <el-segmented v-model="level" :options="[{ label: $t('eamTool.all'), value: '' }, ...['red', 'yellow', 'watch', 'ok'].map((l) => ({ label: $t(`eamTool.lv_${l}`), value: l }))]" size="small" @change="load" />
    </HmToolbar>
    <HmCard flush class="mt-s">
      <el-table :data="d?.items || []" size="small" v-loading="!d" data-test="tl-table"
        v-ai-rows="{ entity: 'tooling', rows: () => d?.items || [], label: (r: any) => `${r.code} ${r.name}`, data: (r: any) => ({ [$t('eamTool.life')]: r.life, [$t('eamTool.used')]: r.used, [$t('eamTool.remain')]: r.remain, [$t('eamTool.monthly')]: r.monthly, [$t('eamTool.level')]: $t(`eamTool.lv_${r.level}`) }) }">
        <el-table-column :label="$t('eamTool.code')" min-width="140"><template #default="{ row }"><b class="hm-mono">{{ row.code }}</b><br><span class="muted small">{{ row.name }}</span></template></el-table-column>
        <el-table-column :label="$t('eamTool.part')" min-width="110"><template #default="{ row }">{{ row.product__label || '—' }}</template></el-table-column>
        <el-table-column :label="$t('eamTool.owner')" width="90"><template #default="{ row }"><HmTag :tone="row.owner_kind === 'customer' ? 'primary' : 'neutral'">{{ row.owner_kind === 'customer' ? $t('eamTool.customer') : $t('eamTool.self') }}</HmTag></template></el-table-column>
        <el-table-column :label="$t('eamTool.life')" width="90" align="right"><template #default="{ row }"><span class="hm-num">{{ fmtNum(row.life) }}</span></template></el-table-column>
        <el-table-column :label="$t('eamTool.used')" width="90" align="right"><template #default="{ row }"><span class="hm-num">{{ fmtNum(row.used) }}</span></template></el-table-column>
        <el-table-column :label="$t('eamTool.ratio')" min-width="130"><template #default="{ row }">
          <div class="lf"><i :class="row.level" :style="{ width: Math.min(100, (row.ratio || 0) * 100) + '%' }" /></div><span class="hm-num small">{{ fmtPct(row.ratio, 1) }}</span></template></el-table-column>
        <el-table-column :label="$t('eamTool.remain')" width="90" align="right"><template #default="{ row }"><span class="hm-num">{{ fmtNum(row.remain) }}</span></template></el-table-column>
        <el-table-column :label="$t('eamTool.monthly')" width="100" align="right"><template #default="{ row }"><span class="hm-num">{{ fmtNum(row.monthly) }}</span></template></el-table-column>
        <el-table-column :label="$t('eamTool.months')" width="90" align="right"><template #default="{ row }"><span class="hm-num">{{ row.months_left ?? '—' }}</span></template></el-table-column>
        <el-table-column :label="$t('eamTool.policy')" min-width="120" show-overflow-tooltip><template #default="{ row }">{{ row.policy_name || $t('eamTool.defaultPolicy') }}</template></el-table-column>
        <el-table-column :label="$t('eamTool.level')" width="80"><template #default="{ row }"><HmTag :tone="tone(row.level)">{{ $t(`eamTool.lv_${row.level}`) }}</HmTag></template></el-table-column>
        <el-table-column :label="$t('eamTool.action')" min-width="200" show-overflow-tooltip prop="action" />
        <el-table-column label="" width="170" fixed="right"><template #default="{ row }">
          <el-button link type="primary" size="small" :disabled="row.level === 'ok'" data-test="tl-notice" @click="notice(row)">{{ $t('eamTool.notice') }}</el-button>
          <el-button link size="small" @click="printLife(row)">{{ $t('eamTool.print') }}</el-button></template></el-table-column>
      </el-table>
    </HmCard>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage, ElMessageBox } from 'element-plus';
import { onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get, post, tok } from '../api';
import { fmtNum, fmtPct } from '../design/format';
import './aiActions';

const router = useRouter();
const d = ref<any>(null), kind = ref(''), level = ref('');
const tone = (l: string) => (l === 'red' ? 'bad' : l === 'yellow' ? 'warn' : l === 'watch' ? 'primary' : 'ok');
async function load() { d.value = null; d.value = await get(`/api/eam/tooling/life?kind=${kind.value}&level=${level.value}`); }
async function notice(row: any) {
  const { value } = await ElMessageBox.prompt($t('eamTool.noticeNote'), `${row.code} ${row.name}`, { inputValue: '' });
  const r = await post(`/api/eam/tooling/${row.id}/notice`, { note: value });
  ElMessage.success(r.msg);
}
async function printLife(row: any) {
  const t = (await get('/api/cfg/print/templates?entity=tooling', true)).items || [];
  const tpl = t.find((x: any) => !x.is_default) || t[0];
  window.open(`/api/cfg/print/tooling/${row.id}?${tpl ? 'tpl=' + tpl.id + '&' : ''}token=${tok()}`, '_blank');
}
onMounted(load);
</script>

<style scoped>
.lf { height: 5px; border-radius: 3px; background: var(--hm-surface-3); overflow: hidden; margin: 2px 0; }
.lf i { display: block; height: 100%; border-radius: 3px; background: var(--hm-run); } .lf i.watch { background: var(--hm-primary); } .lf i.yellow { background: var(--hm-idle); } .lf i.red { background: var(--hm-fault); }
</style>
