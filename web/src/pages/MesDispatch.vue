<template>
  <div class="page dp">
    <HmPageHead :title="$t('mesDispatch.title')" :sub="$t('mesDispatch.sub')" />
    <HmToolbar>
      <el-radio-group v-model="ds" data-test="dp-filter" @change="load">
        <el-radio-button value="">{{ $t('common.all') }}</el-radio-button>
        <el-radio-button v-for="(v, k) in DS" :key="k" :value="k">{{ v }} <small>{{ counts[k] || 0 }}</small></el-radio-button>
      </el-radio-group>
      <el-date-picker v-model="day" type="date" value-format="YYYY-MM-DD" :placeholder="$t('common.date')" clearable style="width: 150px" @change="load" />
      <el-input v-model="q" :placeholder="$t('mesDispatch.search')" clearable style="width: 180px" @change="load" />
      <template #right>
        <el-button v-if="can('production.wo_op.dispatch')" data-test="dp-auto" @click="auto">{{ $t('mesDispatch.byPlan') }}</el-button>
        <el-button v-if="can('production.wo_op.dispatch')" type="primary" :disabled="!sel.length" data-test="dp-send" @click="sendSel">{{ $t('mesDispatch.batchSend', [sel.length]) }}</el-button>
      </template>
    </HmToolbar>
    <div v-if="counts.conflict" class="warn mt"><el-icon><WarningFilled /></el-icon>{{ $t('mesDispatch.conflicts', [counts.conflict]) }}</div>
    <HmCard flush class="mt">
      <el-table :data="rows" size="small" height="calc(100vh - 290px)" data-test="dp-table" @selection-change="(s: any[]) => (sel = s)">
        <el-table-column type="selection" width="38" />
        <el-table-column :label="$t('common.workOrder')" width="128"><template #default="{ row }"><b class="hm-mono">{{ row.wo_code }}</b><el-tag v-if="row.inserted" size="small" type="danger" class="ins">{{ $t('mesDispatch.inserted') }}</el-tag></template></el-table-column>
        <el-table-column prop="product" :label="$t('common.product')" min-width="140" show-overflow-tooltip />
        <el-table-column prop="seq" :label="$t('mesDispatch.seq')" width="56" />
        <el-table-column prop="process_name" :label="$t('common.operation')" width="100" />
        <el-table-column prop="station_group" :label="$t('mesDispatch.workCenter')" width="90" />
        <el-table-column :label="$t('common.workstation')" width="110"><template #default="{ row }">{{ row.workstation__label || '—' }}</template></el-table-column>
        <el-table-column :label="$t('common.shift')" width="70"><template #default="{ row }">{{ (row.shift__label || '').split(' ').pop() || '—' }}</template></el-table-column>
        <el-table-column :label="$t('common.operator')" width="100"><template #default="{ row }">{{ (row.assignee__label || '').split(' ').pop() || '—' }}</template></el-table-column>
        <el-table-column :label="$t('common.quantity')" width="90" align="right"><template #default="{ row }"><span class="hm-num">{{ row.qty_good || 0 }}/{{ row.qty_plan }}</span></template></el-table-column>
        <el-table-column :label="$t('common.start')" width="96"><template #default="{ row }"><span class="hm-num">{{ (row.plan_start || '').slice(5, 16) }}</span></template></el-table-column>
        <el-table-column :label="$t('mesDispatch.hours')" width="60" align="right"><template #default="{ row }">{{ row.hours ?? '—' }}</template></el-table-column>
        <el-table-column :label="$t('mesDispatch.mold')" width="90"><template #default="{ row }">{{ (row.tooling__label || '').split(' ')[0] || '—' }}</template></el-table-column>
        <el-table-column :label="$t('common.status')" width="80"><template #default="{ row }"><HmTag :tone="row.conflict ? 'bad' : row.status === 'running' ? 'primary' : 'neutral'">{{ row.conflict ? $t('mesDispatch.conflict') : OS[row.status] }}</HmTag></template></el-table-column>
        <el-table-column :label="$t('mesDispatch.dispatch')" width="84"><template #default="{ row }"><HmTag :tone="DT[row.dispatch]">{{ DS[row.dispatch] }}</HmTag></template></el-table-column>
        <el-table-column label="" width="220" fixed="right"><template #default="{ row }">
          <el-button v-if="['pending', 'rejected'].includes(row.dispatch)" link type="primary" size="small" data-test="dp-assign" @click="openAssign(row)">{{ $t('mesDispatch.assign') }}</el-button>
          <el-button v-if="row.dispatch === 'sent'" link size="small" @click="act(row, 'accept')">{{ $t('mesDispatch.accept') }}</el-button>
          <el-button v-if="['accepted', 'sent', 'pending'].includes(row.dispatch) && row.status !== 'running'" link type="primary" size="small" data-test="dp-start" @click="start(row)">{{ $t('mesDispatch.start') }}</el-button>
          <el-button v-if="row.dispatch !== 'paused' && row.dispatch !== 'terminated'" link size="small" @click="openPause(row)">{{ $t('mesDispatch.pause') }}</el-button>
          <el-button v-if="row.dispatch === 'paused'" link type="primary" size="small" @click="act(row, 'resume')">{{ $t('mesDispatch.resume') }}</el-button>
          <el-dropdown trigger="click" @command="(c: string) => more(row, c)"><el-button link size="small">⋯</el-button>
            <template #dropdown><el-dropdown-menu>
              <el-dropdown-item command="edit">{{ $t('mesDispatch.adjust') }}</el-dropdown-item>
              <el-dropdown-item command="insert">{{ $t('mesDispatch.insert') }}</el-dropdown-item>
              <el-dropdown-item command="reject">{{ $t('mesDispatch.reject') }}</el-dropdown-item>
              <el-dropdown-item command="cancel">{{ $t('mesDispatch.cancel') }}</el-dropdown-item>
              <el-dropdown-item command="terminate">{{ $t('mesDispatch.terminate') }}</el-dropdown-item>
            </el-dropdown-menu></template></el-dropdown>
        </template></el-table-column>
      </el-table>
    </HmCard>

    <el-dialog v-model="asg.open" :title="$t('mesDispatch.assignTitle', [asg.row?.wo_code, asg.row?.seq])" width="min(560px, 96vw)" data-test="dp-assign-dlg">
      <p class="muted">{{ $t('mesDispatch.recommendHint') }}</p>
      <div v-for="r in asg.rec" :key="r.employee" class="rec" :class="{ on: asg.emp === r.employee }" @click="asg.emp = r.employee">
        <b>{{ r.code }} {{ r.name }}</b><span class="muted">{{ r.why }}</span>
      </div>
      <el-select v-model="asg.emp" filterable style="width:100%; margin-top: 8px" :placeholder="$t('mesDispatch.orPick')"><el-option v-for="e in emps" :key="e.id" :label="`${e.code} ${e.name}`" :value="e.id" /></el-select>
      <template #footer><el-button @click="asg.open = false">{{ $t('common.cancel') }}</el-button><el-button type="primary" :disabled="!asg.emp" data-test="dp-assign-ok" @click="doAssign">{{ $t('mesDispatch.assignSend') }}</el-button></template>
    </el-dialog>

    <el-dialog v-model="ps.open" :title="ps.mode === 'reject' ? $t('mesDispatch.reject') : $t('mesDispatch.pause')" width="min(520px, 96vw)" data-test="dp-reason-dlg">
      <div class="chips"><button v-for="(v, k) in ps.mode === 'reject' ? reasons : pauses" :key="k" class="chip" :class="{ on: ps.reason === k }" @click="ps.reason = k">{{ v }}</button></div>
      <el-input-number v-if="ps.mode === 'pause'" v-model="ps.min" :min="1" :max="600" style="margin-top: 10px" /> <span v-if="ps.mode === 'pause'" class="muted">{{ $t('common.min') }}</span>
      <el-input v-model="ps.note" type="textarea" :rows="2" :placeholder="$t('common.notes')" style="margin-top: 10px" />
      <template #footer><el-button @click="ps.open = false">{{ $t('common.cancel') }}</el-button><el-button type="primary" :disabled="!ps.reason" data-test="dp-reason-ok" @click="doReason">{{ $t('common.confirm') }}</el-button></template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage, ElMessageBox } from 'element-plus';
import { computed, onMounted, reactive, ref } from 'vue';
import { useRouter } from 'vue-router';
import { call, ent, get, post } from '../api';
import { can } from '../perm';

const router = useRouter();
const DS: Record<string, string> = { pending: $t('mesDispatch.dsPending'), sent: $t('mesDispatch.dsSent'), accepted: $t('mesDispatch.dsAccepted'), rejected: $t('mesDispatch.dsRejected'),
  paused: $t('mesDispatch.dsPaused'), terminated: $t('mesDispatch.dsTerminated') };
const DT: Record<string, string> = { pending: 'warn', sent: 'info', accepted: 'ok', rejected: 'bad', paused: 'warn', terminated: 'neutral' };
const OS: Record<string, string> = { waiting: $t('common.waitingToStart'), ready: $t('common.readyToStart'), running: $t('common.inProgress'), done: $t('common.done') };
const rows = ref<any[]>([]), counts = ref<any>({}), sel = ref<any[]>([]), ds = ref(''), day = ref(''), q = ref(''), emps = ref<any[]>([]);
const asg = reactive<any>({ open: false, row: null, rec: [], emp: null });
const ps = reactive<any>({ open: false, mode: 'pause', row: null, reason: '', min: 30, note: '' });
const enumOf = (e: string, f: string) => ent(e)?.action_forms?.[f]?.[0]?.enum || {};
const reasons = computed(() => enumOf('wo_op', 'reject'));
const pauses = computed(() => enumOf('wo_op', 'pause'));

async function load() {
  const qs = new URLSearchParams();
  if (ds.value) qs.set('dispatch', ds.value);
  if (day.value) qs.set('day', day.value);
  if (q.value) qs.set('q', q.value);
  const r = await get('/api/mes/dispatch/list?' + qs);
  rows.value = r.items; counts.value = r.counts;
}
async function act(row: any, a: string, body: any = {}) {
  const r = await post(`/api/e/wo_op/${row.id}/do/${a}`, body); ElMessage.success(r.msg || $t('common.completed')); load();
}
async function start(row: any) {
  try { const r = await call('POST', `/api/e/wo_op/${row.id}/do/start`, {}, true); ElMessage.success(r.msg); load(); } catch (e: any) {
    if (!can('errorproof.start_check.waive_any')) { ElMessage.error(e?.message || String(e)); return; }
    await ElMessageBox.confirm(`${e?.message || e}\n\n${$t('mesDispatch.forceStart')}`, $t('mesDispatch.precheckFailed'), { type: 'warning' });
    await act(row, 'start', { force: true });
  }
}
async function openAssign(row: any) {
  Object.assign(asg, { open: true, row, rec: [], emp: row.assignee || null });
  asg.rec = (await get('/api/mes/dispatch/recommend?wo_op=' + row.id)).items;
  if (!asg.emp && asg.rec[0]) asg.emp = asg.rec[0].employee;
}
async function doAssign() { await act(asg.row, 'send', { assignee: asg.emp }); asg.open = false; }
function openPause(row: any) { Object.assign(ps, { open: true, mode: 'pause', row, reason: '', min: 30, note: '' }); }
async function doReason() {
  if (ps.mode === 'reject') await act(ps.row, 'reject', { reason: ps.reason, note: ps.note });
  else await act(ps.row, 'pause', { category: ps.reason, expect_min: ps.min, note: ps.note });
  ps.open = false;
}
async function more(row: any, c: string) {
  if (c === 'edit') router.push(`/e/wo_op?id=${row.id}`);
  else if (c === 'insert') { const r = await post('/api/mes/dispatch/insert', { wo_op: row.id }); ElMessage.success(r.msg); load(); }
  else if (c === 'reject') Object.assign(ps, { open: true, mode: 'reject', row, reason: '', note: '' });
  else if (c === 'cancel') { const r = await post('/api/mes/dispatch/cancel', { ids: [row.id] }); ElMessage.success(r.msg); load(); }
  else if (c === 'terminate') { await ElMessageBox.confirm($t('mesDispatch.terminateConfirm', [(row.qty_plan || 0) - (row.qty_good || 0)]), row.wo_code); await act(row, 'terminate', {}); }
}
async function sendSel() { const r = await post('/api/mes/dispatch/send', { ids: sel.value.map((x) => x.id) }); ElMessage.success(r.msg); load(); }
async function auto() { const r = await post('/api/mes/dispatch/auto', { day: day.value || undefined, ids: sel.value.length ? sel.value.map((x) => x.id) : undefined }); ElMessage.success(r.msg); load(); }
onMounted(async () => { emps.value = (await get('/api/station/options')).employees; load(); });
</script>

<style scoped>
.mt { margin-top: var(--hm-gap); }
.warn { display: flex; gap: 6px; align-items: center; color: var(--hm-idle-ink); background: var(--hm-idle-soft); padding: 6px 10px; border-radius: var(--hm-r-sm); }
.ins { margin-left: 4px; }
.rec { display: flex; flex-direction: column; padding: 8px 10px; border: 1px solid var(--hm-border); border-radius: var(--hm-r-sm); margin-bottom: 6px; cursor: pointer; }
.rec.on { border-color: var(--hm-primary); background: var(--hm-primary-soft); }
.chips { display: flex; flex-wrap: wrap; gap: 8px; }
.chip { border: 1px solid var(--hm-border-strong); background: var(--hm-surface); border-radius: var(--hm-r-pill); padding: 8px 14px; font: inherit; cursor: pointer; }
.chip.on { border-color: var(--hm-primary); background: var(--hm-primary-soft); color: var(--hm-primary); }
.muted { color: var(--hm-text-3); }
</style>
