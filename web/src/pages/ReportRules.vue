<template>
  <div class="page rr">
    <HmPageHead :title="$t('nav.reportRules')" :sub="$t('reportRules.sub')">
      <el-button v-if="d?.can_edit" type="primary" :loading="busy" :disabled="!dirty" data-test="rr-save" @click="save">{{ $t('common.save') }}</el-button>
    </HmPageHead>
    <HmSkeleton v-if="!d" variant="table" :rows="4" />
    <template v-else>
      <el-alert v-if="!d.can_edit" type="info" :closable="false" show-icon :title="$t('reportRules.readOnly')" class="mb" />
      <HmCard :title="$t('reportRules.before')">
        <div class="r"><div class="t"><b>{{ $t('reportRules.requireOwner') }}</b><p>{{ $t('reportRules.requireOwnerNote') }}</p></div>
          <el-switch v-model="r.require_owner" :disabled="!d.can_edit" data-test="rr-owner" /></div>
        <div class="r"><div class="t"><b>{{ $t('reportRules.requireStart') }}</b><p>{{ $t('reportRules.requireStartNote') }}</p></div>
          <el-switch v-model="r.require_start" :disabled="!d.can_edit" data-test="rr-start" /></div>
        <div class="r"><div class="t"><b>{{ $t('reportRules.requireClock') }}</b><p>{{ $t('reportRules.requireClockNote') }}</p></div>
          <el-switch v-model="r.require_clock" :disabled="!d.can_edit" data-test="rr-clock" /></div>
        <p class="note">{{ $t('reportRules.autoNote') }}</p>
      </HmCard>
      <HmCard :title="$t('reportRules.over')" class="mt">
        <div class="r"><div class="t"><b>{{ $t('reportRules.overPct') }}</b><p>{{ $t('reportRules.overPctNote') }}</p></div>
          <span class="pct"><el-input-number v-model="r.over_pct" :min="0" :max="100" :precision="2" :step="1" :disabled="!d.can_edit" data-test="rr-over" /> %</span></div>
        <div class="ex" data-test="rr-example">{{ $t('reportRules.example') }}
          <el-input-number v-model="plan" size="small" :min="1" :precision="0" :controls="false" style="width: 90px" data-test="rr-plan" />
          {{ $t('reportRules.exampleOut', [limit, limit - (plan || 0)]) }}</div>
        <p class="note">{{ $t('reportRules.upstreamNote') }}</p>
        <p class="note">{{ $t('reportRules.receiptNote') }}</p>
      </HmCard>
      <HmCard :title="$t('reportRules.own')" :sub="$t('reportRules.ownSub')" flush class="mt">
        <template #actions><el-button v-if="can(pagePerm('/e/material'))" link type="primary" size="small" @click="router.push('/e/material')">{{ $t('reportRules.toMaterials') }}</el-button></template>
        <el-table :data="d.materials" size="small" data-test="rr-own" @row-click="(m: any) => router.push('/e/material?id=' + m.id)">
          <template #empty><span class="muted">{{ $t('reportRules.ownNone') }}</span></template>
          <el-table-column prop="code" :label="$t('common.code')" width="180" />
          <el-table-column prop="name" :label="$t('common.name')" min-width="200" />
          <el-table-column :label="$t('reportRules.overPct')" width="150" align="right"><template #default="{ row }"><span class="hm-num">{{ row.pct }} %</span></template></el-table-column>
        </el-table>
      </HmCard>
    </template>
  </div>
</template>

<script setup lang="ts">
// Production reporting settings: assigned tasks belong to the assignee, start before reporting, clock in before reporting, how many more than planned may be reported
// (GET / PUT /api/production/report_rules; the reporting pages and the server take the limit from the same place: services/report_rules.py)
import { ElMessage, ElMessageBox } from 'element-plus';
import { computed, onMounted, reactive, ref } from 'vue';
import { onBeforeRouteLeave, useRouter } from 'vue-router';
import { get, put } from '../api';
import { can, pagePerm } from '../perm';
import { $t } from '../i18n';

const router = useRouter();
const d = ref<any>(null), busy = ref(false), plan = ref(100);
const r = reactive({ require_owner: true, require_start: true, require_clock: false, over_pct: 0 });
const dirty = computed(() => !!d.value && (['require_owner', 'require_start', 'require_clock', 'over_pct'] as const).some((k) => (r[k] ?? 0) !== d.value.rules[k]));
// Same rounding as the server: the extra pieces are counted first, a fraction is dropped
const limit = computed(() => (plan.value || 0) + Math.floor((plan.value || 0) * (r.over_pct || 0) / 100 + 1e-9));
async function load() { d.value = await get('/api/production/report_rules'); Object.assign(r, d.value.rules); }
async function save() {
  busy.value = true;
  try {
    const x = await put('/api/production/report_rules', { ...r, over_pct: r.over_pct ?? 0 });
    ElMessage.success(x.msg); await load();
  } finally { busy.value = false; }
}
onMounted(load);
onBeforeRouteLeave(async () => {
  if (!dirty.value || !d.value?.can_edit) return true;
  try { await ElMessageBox.confirm($t('agentEditor.youHaveUnsavedChangesThat'), $t('common.hint'), { confirmButtonText: $t('agentEditor.saveLeave'), cancelButtonText: $t('agentEditor.donTSave'), distinguishCancelAndClose: true }); await save(); return true; }
  catch (a: any) { return a === 'cancel'; }
});
</script>

<style scoped>
.mb { margin-bottom: 12px; } .mt { margin-top: var(--hm-gap); }
.r { display: flex; align-items: center; justify-content: space-between; gap: 24px; padding: 10px 0; border-bottom: 1px solid var(--hm-hairline); }
.t { max-width: 760px; } .t p { margin: 4px 0 0; color: var(--hm-text-3); font-size: var(--hm-fs-xs); line-height: 1.6; }
.pct { white-space: nowrap; }
.ex { margin: 12px 0 4px; padding: 8px 12px; background: var(--hm-surface-2); border-radius: var(--hm-r-md); font-size: var(--hm-fs-sm); }
.note { margin: 8px 0 0; color: var(--hm-text-3); font-size: var(--hm-fs-xs); line-height: 1.6; }
</style>
