<template>
  <div class="page">
    <HmPageHead :title="$t('mdm.homeTitle')" :sub="$t('mdm.homeSub')">
      <el-button @click="router.push('/mdm/calendar')"><el-icon><Calendar /></el-icon>{{ $t('mdm.calendar') }}</el-button>
      <el-button @click="router.push('/mdm/dedup')"><el-icon><CopyDocument /></el-icon>{{ $t('mdm.dedup') }}</el-button>
      <el-button :loading="busy" data-test="mdm-quality-run" @click="load(true)"><el-icon><Refresh /></el-icon>{{ $t('mdm.runQuality') }}</el-button>
    </HmPageHead>
    <HmSkeleton v-if="!d" variant="table" :rows="6" />
    <template v-else>
      <div class="grid g6" data-test="mdm-kpis">
        <HmKpi :label="$t('mdm.kTotal')" :value="d.total" format="int" to="/mdm" />
        <HmKpi :label="$t('mdm.kPending')" :value="d.kpi.pending_approval" format="int" to="/approvals" />
        <HmKpi :label="$t('mdm.kDist')" :value="d.kpi.dist_rate" unit="%" :digits="1" :hint="$t('mdm.kDistHint', [d.kpi.dist_total, d.kpi.dist_failed])" to="/e/mdm_dist" />
        <HmKpi :label="$t('mdm.kSync')" :value="d.kpi.sync_diff" format="int" to="/e/mdm_recon?tab=diff" />
        <HmKpi :label="$t('mdm.kGov')" :value="d.kpi.tasks_open + d.kpi.exceptions_open" format="int" :hint="$t('mdm.kGovHint', [d.kpi.tasks_open, d.kpi.exceptions_open, d.kpi.dup_pending])" to="/e/mdm_task" />
        <HmKpi :label="$t('mdm.kQuality')" :value="d.kpi.quality" :digits="1" to="/e/validation_rule?f_purpose=quality" />
      </div>
      <div class="grid g4 mt" data-test="mdm-domains">
        <div v-for="dm in d.domains" :key="dm.key" class="hm-card dom">
          <div class="dh"><span class="dt">{{ dm.label }}</span><span class="dn hm-num">{{ dm.total }}</span></div>
          <div class="bar" :title="barTitle(dm)">
            <span v-for="s in ST" :key="s" :class="'b-' + s" :style="{ flex: dm.status[s] || 0 }" />
          </div>
          <div class="ents">
            <a v-for="e in dm.entities" :key="e.name" class="lnk" @click="router.push('/e/' + e.name)">{{ e.label }} <span class="muted hm-num">{{ e.n }}</span></a>
          </div>
        </div>
      </div>
      <div class="legend muted small"><span v-for="s in ST" :key="s"><i :class="'b-' + s" />{{ STN[s] }}</span></div>
      <div class="grid g2 mt">
        <HmCard :title="$t('mdm.approvals')" :sub="$t('mdm.approvalsSub')">
          <HmEmpty v-if="!d.approvals.length" compact :title="$t('mdm.noApprovals')" />
          <ul v-else class="lst" data-test="mdm-approvals">
            <li v-for="a in d.approvals" :key="a.id" @click="router.push('/approvals')"><HmTag tone="warn">{{ $t('mdm.pending') }}</HmTag>
              <span class="t">{{ a.title }}</span><span class="muted small hm-num">{{ a.requester }} · {{ String(a.created_at || '').slice(5, 16) }}</span></li>
          </ul>
        </HmCard>
        <HmCard :title="$t('mdm.sync')" :sub="$t('mdm.syncSub')">
          <HmEmpty v-if="!d.recon.length && !d.struct" compact :title="$t('mdm.noSync')" />
          <ul v-else class="lst" data-test="mdm-recon">
            <li v-for="r in d.recon" :key="r.obj" @click="router.push('/e/mdm_recon?f_obj=' + r.obj)">
              <HmTag :tone="r.result === 'ok' ? 'ok' : 'bad'">{{ r.result === 'ok' ? $t('mdm.same') : $t('mdm.diffN', [r.n_diff]) }}</HmTag>
              <span class="t">{{ OBJ[r.obj] || r.obj }}</span><span class="muted small hm-num">{{ String(r.time || '').slice(5, 16) }}</span></li>
            <li v-if="d.struct" @click="router.push('/e/mdm_struct_sync')"><HmTag :tone="d.struct.result === 'ok' ? 'ok' : d.struct.result === 'pending' ? 'neutral' : 'warn'">{{ SS[d.struct.result] || d.struct.result }}</HmTag>
              <span class="t">{{ $t('mdm.struct') }} {{ d.struct.code }}</span><span class="muted small hm-num">{{ String(d.struct.time || '').slice(5, 16) }}</span></li>
          </ul>
        </HmCard>
      </div>
      <div class="grid g2 mt">
        <HmCard :title="$t('mdm.quality')" :sub="$t('mdm.qualitySub')">
          <HmEmpty v-if="!d.quality.length" compact :title="$t('mdm.noQuality')" />
          <el-table v-else :data="d.quality" size="small" data-test="mdm-quality">
            <el-table-column prop="label" :label="$t('mdm.domain')" min-width="120" />
            <el-table-column :label="$t('mdm.score')" width="200"><template #default="{ row }">
              <el-progress :percentage="Math.max(0, Math.min(100, row.score ?? 0))" :status="row.ok ? 'success' : 'warning'" :format="() => (row.score ?? '—') + ''" />
            </template></el-table-column>
            <el-table-column :label="$t('mdm.rules')" min-width="160"><template #default="{ row }"><span class="muted small">{{ row.rules.map((x: any) => x.name + ' ' + x.pass_pct + '%').join('; ') }}</span></template></el-table-column>
          </el-table>
        </HmCard>
        <HmCard :title="$t('mdm.complete')" :sub="$t('mdm.completeSub')">
          <HmEmpty v-if="!d.completeness.length" compact :title="$t('mdm.noComplete')" />
          <el-table v-else :data="d.completeness" size="small" data-test="mdm-complete" @row-click="() => router.push('/e/mdm_completeness')">
            <el-table-column prop="label" :label="$t('mdm.domain')" min-width="120" />
            <el-table-column :label="$t('mdm.rate')" width="200"><template #default="{ row }">
              <el-progress :percentage="Math.max(0, Math.min(100, row.rate ?? 0))" :status="row.status === 'rework' ? 'exception' : 'success'" />
            </template></el-table-column>
            <el-table-column :label="$t('mdm.checkedAt')" width="120"><template #default="{ row }"><span class="hm-num muted">{{ String(row.time || '').slice(5, 16) }}</span></template></el-table-column>
          </el-table>
        </HmCard>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get } from '../api';

const router = useRouter();
const d = ref<any>(null), busy = ref(false);
const ST = ['published', 'review', 'draft', 'frozen', 'other'];
const STN: Record<string, string> = { published: $t('mdm.stPublished'), review: $t('mdm.stReview'), draft: $t('mdm.stDraft'), frozen: $t('mdm.stFrozen'), other: $t('mdm.stOther') };
const OBJ: Record<string, string> = { user_emp: $t('mdm.objUserEmp'), emp_org: $t('mdm.objEmpOrg'), org_plant: $t('mdm.objOrgPlant'), erp: $t('mdm.objErp') };
const SS: Record<string, string> = { ok: $t('mdm.ssOk'), diff: $t('mdm.ssDiff'), pending: $t('mdm.ssPending'), fail: $t('mdm.ssFail') };
const barTitle = (dm: any) => ST.map((s) => `${STN[s]} ${dm.status[s] || 0}`).join(' · ');
async function load(run = false) {
  busy.value = run;
  try {
    if (run) await get('/api/mdm/quality?run=1');
    d.value = await get('/api/mdm/overview');
  } finally { busy.value = false; }
}
onMounted(() => load());
</script>

<style scoped>
.dom { padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; }
.dh { display: flex; align-items: baseline; justify-content: space-between; } .dt { font-weight: 600; } .dn { font-size: 22px; font-weight: 600; }
.bar { display: flex; height: 6px; border-radius: 3px; overflow: hidden; background: var(--hm-surface-3); }
.b-published { background: var(--hm-run); } .b-review { background: var(--hm-setup); } .b-draft { background: var(--hm-idle); } .b-frozen { background: var(--hm-fault); } .b-other { background: var(--hm-offline); }
.ents { display: flex; flex-wrap: wrap; gap: 4px 12px; font-size: var(--hm-fs-sm); } .lnk { cursor: pointer; color: var(--hm-text-2); } .lnk:hover { color: var(--hm-text); }
.legend { display: flex; gap: 14px; margin-top: 6px; } .legend i { display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin-right: 4px; vertical-align: -1px; }
.lst { list-style: none; margin: 0; padding: 0; max-height: 320px; overflow: auto; }
.lst li { display: flex; gap: 8px; align-items: center; padding: 6px 2px; border-bottom: 1px solid var(--hm-hairline); cursor: pointer; flex-wrap: wrap; } .lst li .t { font-weight: 500; }
</style>
