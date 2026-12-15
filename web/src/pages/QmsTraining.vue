<template>
  <div class="page">
    <HmPageHead :title="$t('qms.trTitle')" :sub="$t('qms.trSub')">
      <template #meta>
        <HmTag v-if="m" :tone="m.expiring ? 'warn' : 'neutral'">{{ $t('qms.trExpiring', [m.expiring]) }}</HmTag>
        <HmTag v-if="m" :tone="m.expired ? 'bad' : 'neutral'">{{ $t('qms.trExpired', [m.expired]) }}</HmTag>
      </template>
      <el-button v-for="l in LINKS" :key="l.to" @click="router.push(l.to)">{{ l.label }}</el-button>
    </HmPageHead>
    <div class="hm-card flush">
      <el-input v-model="q" clearable class="q" :placeholder="$t('qms.trSearch')"><template #prefix><el-icon><Search /></el-icon></template></el-input>
      <el-table v-if="m" :data="rows" size="small" stripe :height="'calc(100vh - 260px)'" data-test="qual-matrix">
        <el-table-column :label="$t('qms.trEmp')" min-width="130" fixed><template #default="{ row }"><b>{{ row.name }}</b> <span class="muted small">{{ row.code }}</span></template></el-table-column>
        <el-table-column prop="dept" :label="$t('qms.trDept')" width="110" />
        <el-table-column prop="post" :label="$t('qms.trPost')" width="110" />
        <el-table-column :label="$t('qms.trProc')" min-width="160"><template #default="{ row }"><span class="small">{{ row.processes.join(', ') || '—' }}</span></template></el-table-column>
        <el-table-column v-for="c in COLS" :key="c.k" :label="c.l" width="100" align="center">
          <template #default="{ row }"><span v-if="row[c.k]" :class="'dot st-' + row[c.k]" :title="ST[row[c.k]]">{{ ST[row[c.k]] }}</span><span v-else class="muted">—</span></template>
        </el-table-column>
        <el-table-column :label="$t('qms.trCert')" width="90" align="center"><template #default="{ row }"><HmTag v-if="row.cert" :tone="TONE[row.cert]">{{ ST[row.cert] }}</HmTag></template></el-table-column>
        <el-table-column :label="$t('qms.trWarn')" width="80" align="right"><template #default="{ row }"><b v-if="row.warn" class="warn hm-num">{{ row.warn }}</b></template></el-table-column>
        <el-table-column :label="$t('qms.trAuth')" width="90" align="center"><template #default="{ row }"><HmTag :tone="row.authorized ? 'ok' : 'bad'">{{ row.authorized ? $t('qms.trYes') : $t('qms.trNo') }}</HmTag></template></el-table-column>
      </el-table>
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get } from '../api';

const router = useRouter();
const m = ref<any>(null), q = ref('');
const COLS = [{ k: 'iqc_oqc', l: 'IQC/OQC' }, { k: 'spc_msa', l: 'SPC/MSA' }, { k: 'fmea_8d', l: '8D/FMEA/CP' }, { k: 'ehs', l: 'EHS/RBA' }, { k: 'auditor', l: $t('qms.trAuditor') }];
const ST: Record<string, string> = { valid: $t('qms.qsValid'), expiring: $t('qms.qsExpiring'), expired: $t('qms.qsExpired'), suspended: $t('qms.qsSuspended') };
const TONE: Record<string, any> = { valid: 'ok', expiring: 'warn', expired: 'bad', suspended: 'bad' };
const LINKS = [{ to: '/e/skill', label: $t('qms.trSkills') }, { to: '/e/training_plan', label: $t('qms.trPlans') }, { to: '/e/training_request', label: $t('qms.trRequests') },
  { to: '/e/training_record', label: $t('qms.trRecords') }, { to: '/e/training_eval', label: $t('qms.trEvals') }];
const rows = computed(() => (m.value?.rows || []).filter((r: any) => !q.value || `${r.name} ${r.code} ${r.post || ''} ${r.dept || ''}`.toLowerCase().includes(q.value.toLowerCase())));
onMounted(async () => { m.value = await get('/api/qms/training/matrix'); });
</script>

<style scoped>
.flush { padding: 0; overflow: hidden; } .q { width: 260px; margin: 10px; }
.dot { font-size: var(--hm-fs-xs); padding: 1px 6px; border-radius: 9px; }
.st-valid { background: var(--hm-run-soft); color: var(--hm-run-ink); } .st-expiring { background: var(--hm-idle-soft); color: var(--hm-idle-ink); }
.st-expired, .st-suspended { background: var(--hm-fault-soft); color: var(--hm-fault-ink); }
.warn { color: var(--hm-idle-ink); }
</style>
