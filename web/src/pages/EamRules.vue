<template>
  <div class="page" data-test="eam-rules">
    <HmPageHead :title="$t('eamRules.title')" :sub="$t('eamRules.sub')">
      <el-button @click="router.push('/e/eval_rule?f_obj=point_alarm')"><el-icon><List /></el-icon>{{ $t('eamRules.list') }}</el-button>
      <el-button @click="router.push('/e/alarm')"><el-icon><Bell /></el-icon>{{ $t('eamRules.alarms') }}</el-button>
    </HmPageHead>
    <HmCard :title="$t('eamRules.draftTitle')" :sub="$t('eamRules.draftSub')">
      <el-input v-model="text" type="textarea" :rows="2" :placeholder="$t('eamRules.placeholder')" data-test="er-text" />
      <div class="row">
        <div class="rs"><RefSelect v-model="tpl" entity="device_template" /></div>
        <div class="rs"><RefSelect v-model="eq" entity="equipment" /></div>
        <span class="t3 small">{{ $t('eamRules.scopeHint') }}</span>
        <span class="sp" />
        <el-button type="primary" :loading="busy" :disabled="!text.trim()" data-test="er-draft" @click="draft">{{ $t('eamRules.draft') }}</el-button>
      </div>
      <div v-if="res" class="res" data-test="er-res">
        <HmTag :tone="res.by === 'llm' ? 'primary' : 'neutral'">{{ res.by === 'llm' ? $t('eamRules.byLlm') : $t('eamRules.byRule') }}</HmTag>
        <b class="hm-mono">{{ res.code }}</b> {{ res.summary }}
        <el-button link type="primary" @click="router.push(`/e/eval_rule?id=${res.id}`)">{{ $t('eamRules.open') }}</el-button>
        <el-button link type="primary" @click="test(res.id)">{{ $t('eamRules.test') }}</el-button>
      </div>
      <div v-if="testRes" class="res"><span>{{ testRes.msg }}</span></div>
    </HmCard>
    <div class="grid split mt">
      <HmCard :title="$t('eamRules.active')" flush>
        <el-table :data="rules" size="small" data-test="er-rules" @row-click="(r: any) => router.push(`/e/eval_rule?id=${r.id}`)">
          <el-table-column prop="code" :label="$t('eamRules.code')" width="90" />
          <el-table-column prop="name" :label="$t('eamRules.name')" min-width="130" />
          <el-table-column prop="summary" :label="$t('eamRules.summary')" min-width="200" show-overflow-tooltip />
          <el-table-column prop="affected" :label="$t('eamRules.affected')" width="80" align="right" />
          <el-table-column prop="fire_count" :label="$t('eamRules.fires')" width="80" align="right" />
          <el-table-column :label="$t('eamRules.status')" width="80"><template #default="{ row }"><span class="tag-st" :class="row.status === 'active' ? 'st-ok' : 'st-draft'">{{ stLab(row.status) }}</span></template></el-table-column>
        </el-table>
      </HmCard>
      <HmCard :title="$t('eamRules.recent')" flush>
        <el-table :data="fires" size="small" data-test="er-fires">
          <el-table-column :label="$t('eamRules.time')" width="110"><template #default="{ row }">{{ String(row.t || '').slice(5, 16) }}</template></el-table-column>
          <el-table-column :label="$t('eamRules.rule')" min-width="110"><template #default="{ row }">{{ row.rule__label }}</template></el-table-column>
          <el-table-column :label="$t('eamRules.equip')" width="110"><template #default="{ row }">{{ String(row.equipment__label || '').split(' ')[0] }}</template></el-table-column>
          <el-table-column prop="detail" :label="$t('eamRules.detail')" min-width="160" show-overflow-tooltip />
          <el-table-column :label="$t('eamRules.cleared')" width="90"><template #default="{ row }">{{ row.cleared_at ? String(row.cleared_at).slice(11, 16) : $t('eamRules.ongoing') }}</template></el-table-column>
        </el-table>
      </HmCard>
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage } from 'element-plus';
import { onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { ent, get, post } from '../api';
import RefSelect from '../components/RefSelect.vue';

const router = useRouter();
const text = ref(''), tpl = ref<any>(null), eq = ref<any>(null), busy = ref(false), res = ref<any>(null), testRes = ref<any>(null), rules = ref<any[]>([]), fires = ref<any[]>([]);
const stLab = (v: string) => ((ent('eval_rule')?.fields || []).find((f: any) => f.name === 'status')?.enum || {})[v] || v;
async function load() {
  rules.value = (await get('/api/e/eval_rule?f_obj=point_alarm&size=50')).items;
  fires.value = (await get('/api/eam/rules/fires?days=7')).items;
}
async function draft() {
  busy.value = true;
  try { res.value = await post('/api/eam/rules/draft', { text: text.value, template: tpl.value, equipment: eq.value }); ElMessage.success(res.value.msg); testRes.value = null; load(); } finally { busy.value = false; }
}
async function test(id: number) { testRes.value = await post(`/api/e/eval_rule/${id}/do/test`, {}); }
onMounted(load);
</script>

<style scoped>
.row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; margin-top: 8px; }
.rs { width: 200px; }
.sp { flex: 1; }
.res { margin-top: 10px; display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.split { grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr); align-items: start; }
@media (max-width: 1279px) { .split { grid-template-columns: minmax(0, 1fr); } }
</style>
