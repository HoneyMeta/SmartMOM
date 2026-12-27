<template>
  <div class="page mt0">
    <HmPageHead :title="$t('mesMaterials.title')" :sub="$t('mesMaterials.sub')" />
    <HmToolbar>
      <el-select v-model="wo" filterable clearable :placeholder="$t('common.workOrder')" style="width: 200px" @change="load"><el-option v-for="w in wos" :key="w.id" :label="`${w.code} ${w.product__label || ''}`" :value="w.id" /></el-select>
      <el-radio-group v-model="st" @change="load"><el-radio-button value="">{{ $t('common.all') }}</el-radio-button><el-radio-button value="to_issue,partial,issuing">{{ $t('mesMaterials.toIssue') }}</el-radio-button>
        <el-radio-button value="backflush">{{ E('status', 'backflush') }}</el-radio-button></el-radio-group>
      <template #right>
        <el-button data-test="mm-expand" @click="expand">{{ $t('mesMaterials.expand') }}</el-button>
        <el-button type="primary" :disabled="!wo" data-test="mm-kit" @click="kit">{{ $t('mesMaterials.kitByDispatch') }}</el-button>
      </template>
    </HmToolbar>
    <HmCard flush class="mt">
      <el-table :data="rows" size="small" height="calc(100vh - 260px)" data-test="mm-table">
        <el-table-column :label="$t('common.workOrder')" width="120"><template #default="{ row }">{{ (row.work_order__label || '').split(' ')[0] }}</template></el-table-column>
        <el-table-column prop="product" :label="$t('common.product')" min-width="130" show-overflow-tooltip />
        <el-table-column :label="$t('mesMaterials.woStatus')" width="80"><template #default="{ row }">{{ WS[row.wo_status] || row.wo_status }}</template></el-table-column>
        <el-table-column :label="$t('mesMaterials.inputOp')" width="100"><template #default="{ row }">{{ (row.wo_op__label || '').split(' ').slice(-1)[0] || '—' }}</template></el-table-column>
        <el-table-column prop="material__label" :label="$t('common.material')" min-width="150" show-overflow-tooltip />
        <el-table-column prop="unit" :label="$t('common.unit')" width="50" />
        <el-table-column :label="$t('mesMaterials.mode')" width="80"><template #default="{ row }">{{ E('issue_mode', row.issue_mode) }}</template></el-table-column>
        <el-table-column prop="loss_pct" :label="$t('mesMaterials.loss')" width="60" align="right" />
        <el-table-column prop="std_qty" :label="$t('mesMaterials.std')" width="70" align="right" />
        <el-table-column prop="need" :label="$t('mesMaterials.need')" width="80" align="right" />
        <el-table-column prop="issued" :label="$t('mesMaterials.issued')" width="70" align="right" />
        <el-table-column prop="consumed" :label="$t('mesMaterials.consumed')" width="70" align="right" />
        <el-table-column prop="balance" :label="$t('mesMaterials.balance')" width="70" align="right" />
        <el-table-column prop="to_issue" :label="$t('mesMaterials.toIssueQty')" width="70" align="right" />
        <el-table-column prop="warehouse__label" :label="$t('mesMaterials.wh')" width="100" />
        <el-table-column prop="lots" :label="$t('mesMaterials.lots')" width="100" show-overflow-tooltip />
        <el-table-column :label="$t('common.status')" width="104"><template #default="{ row }"><HmTag :tone="row.status === 'done' ? 'ok' : row.status === 'partial' ? 'warn' : 'neutral'">{{ E('status', row.status) }}</HmTag></template></el-table-column>
        <el-table-column label="" width="150" fixed="right"><template #default="{ row }">
          <el-button v-if="['to_issue', 'partial', 'issuing'].includes(row.status)" link type="primary" size="small" @click="act(row, 'issue')">{{ $t('mesMaterials.issue') }}</el-button>
          <el-button link size="small" @click="act(row, 'change')">{{ $t('mesMaterials.change') }}</el-button>
          <el-button link size="small" @click="router.push('/e/wo_bom?id=' + row.id)">{{ $t('mesMaterials.substitute') }}</el-button>
        </template></el-table-column>
      </el-table>
    </HmCard>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage, ElMessageBox } from 'element-plus';
import { onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { ent, get, post } from '../api';

const router = useRouter();
const rows = ref<any[]>([]), wos = ref<any[]>([]), wo = ref<number | null>(null), st = ref('');
const E = (f: string, v: any) => ent('wo_bom')?.fields.find((x: any) => x.name === f)?.enum?.[v] ?? v ?? '—';
const WS: Record<string, string> = ent('work_order')?.fields.find((x: any) => x.name === 'status')?.enum || {};
async function load() { rows.value = (await get(`/api/mes/wo_bom/list?work_order=${wo.value || 0}&status=${st.value}`)).items; }
async function expand() { const r = await post('/api/mes/wo_bom/expand', wo.value ? { work_order: wo.value } : {}); ElMessage.success(r.msg); load(); }
async function kit() { const r = await post('/api/mes/wo_bom/kit', { work_order: wo.value }); ElMessage.success(r.msg); }
async function act(row: any, a: string) {
  const body: any = {};
  if (a === 'issue') body.qty = (await ElMessageBox.prompt($t('mesMaterials.issueAsk'), row.material__label, { inputValue: String(row.to_issue || '') })).value;
  if (a === 'change') body.need = (await ElMessageBox.prompt($t('mesMaterials.changeAsk'), row.material__label, { inputValue: String(row.need || '') })).value;
  const r = await post(`/api/e/wo_bom/${row.id}/do/${a}`, body); ElMessage.success(r.msg); load();
}
onMounted(async () => { wos.value = (await get('/api/e/work_order?size=300')).items.filter((w: any) => ['released', 'in_progress', 'draft'].includes(w.status)); load(); });
</script>

<style scoped>
.mt { margin-top: var(--hm-gap); }
</style>
