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
        <el-button v-if="can('production.wo_op.dispatch')" type="primary" :disabled="!sel.length" data-test="dp-send" @click="openBatch">{{ $t('mesDispatch.batchSend', [sel.length]) }}</el-button>
      </template>
    </HmToolbar>
    <div v-if="counts.conflict" class="conf mt"><el-icon><WarningFilled /></el-icon>{{ $t('mesDispatch.conflicts', [counts.conflict]) }}</div>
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
        <el-table-column :label="$t('common.status')" :width="stW"><template #default="{ row }"><HmTag :tone="row.conflict ? 'bad' : row.status === 'running' ? 'primary' : 'neutral'">{{ row.conflict ? $t('mesDispatch.conflict') : OS[row.status] }}</HmTag></template></el-table-column>
        <el-table-column :label="$t('mesDispatch.dispatch')" :width="dsW" fixed="right"><template #default="{ row }"><HmTag :tone="DT[row.dispatch]">{{ DS[row.dispatch] }}</HmTag></template></el-table-column>
        <!-- Same buttons in the same place on every row: what the task cannot do right now is greyed out (hover: why) instead of missing -->
        <el-table-column :label="$t('common.actions')" :width="opsW" fixed="right" class-name="ops-col"><template #default="{ row }">
          <div class="ops" data-test="dp-ops" :style="{ gridTemplateColumns: opsCols }">
            <span v-for="b in ops(row)" :key="b.slot" :title="b.why"><el-button link type="primary" size="small" :disabled="!!b.why" :data-test="'dp-' + b.key" @click="b.run()">{{ b.label }}</el-button></span>
            <el-dropdown trigger="click" data-test="dp-more" @command="(c: string) => more(row, c)"><el-button link type="primary" size="small">{{ $t('common.more') }}<el-icon class="el-icon--right"><ArrowDown /></el-icon></el-button>
              <template #dropdown><el-dropdown-menu>
                <el-dropdown-item v-for="m in menu(row)" :key="m.key" :command="m.key" :disabled="!!m.why" :title="m.why" :data-test="'dp-more-' + m.key">{{ m.label }}</el-dropdown-item>
              </el-dropdown-menu></template></el-dropdown>
          </div>
        </template></el-table-column>
      </el-table>
    </HmCard>

    <el-dialog v-model="asg.open" :title="$t(asg.mode === 'reassign' ? 'mesDispatch.reassignTitle' : 'mesDispatch.assignTitle', [asg.row?.wo_code, asg.row?.seq])" width="min(560px, 96vw)" data-test="dp-assign-dlg">
      <p v-if="asg.mode === 'reassign'" class="now" data-test="dp-now">{{ $t(started(asg.row) ? 'mesDispatch.reassignStarted' : 'mesDispatch.reassignHint', [asg.row?.assignee__label]) }}</p>
      <p class="muted">{{ $t('mesDispatch.recommendHint') }}</p>
      <button type="button" v-for="r in asg.rec" :key="r.employee" class="rec" :class="{ on: asg.emp === r.employee }" :disabled="asg.mode === 'reassign' && r.employee === asg.row?.assignee" @click="asg.emp = r.employee">
        <b>{{ r.code }} {{ r.name }}</b><span class="muted">{{ r.why }}</span>
      </button>
      <el-select v-model="asg.emp" :loading="asg.loading" filterable style="width:100%; margin-top: 8px" :placeholder="$t('mesDispatch.orPick')"><el-option v-for="e in emps" :key="e.id" :label="`${e.code} ${e.name}`" :value="e.id" /></el-select>
      <template #footer><el-button @click="asg.open = false">{{ $t('common.cancel') }}</el-button><el-button type="primary" :disabled="!canAssign" :loading="asg.sending" data-test="dp-assign-ok" @click="doAssign">{{ $t(asg.mode === 'reassign' ? 'mesDispatch.reassign' : 'mesDispatch.assign') }}</el-button></template>
    </el-dialog>

    <!-- Several tasks at once: everybody gets what suits them, or all of them go to one person -->
    <el-dialog v-model="bat.open" :title="$t('mesDispatch.batchTitle', [bat.ids.length])" width="min(520px, 96vw)" data-test="dp-batch-dlg">
      <el-radio-group v-model="bat.mode" class="bat">
        <el-radio value="rec" data-test="dp-batch-rec">{{ $t('mesDispatch.batchRec') }}<div class="muted">{{ $t('mesDispatch.batchRecNote') }}</div></el-radio>
        <el-radio value="one" data-test="dp-batch-one">{{ $t('mesDispatch.batchOne') }}</el-radio>
      </el-radio-group>
      <el-select v-if="bat.mode === 'one'" v-model="bat.emp" filterable style="width:100%; margin-top: 8px" :placeholder="$t('mesDispatch.pickEmployee')" data-test="dp-batch-emp"><el-option v-for="e in emps" :key="e.id" :label="`${e.code} ${e.name}`" :value="e.id" /></el-select>
      <template #footer><el-button @click="bat.open = false">{{ $t('common.cancel') }}</el-button><el-button type="primary" :disabled="bat.mode === 'one' && !bat.emp" :loading="bat.busy" data-test="dp-batch-ok" @click="sendSel">{{ $t('mesDispatch.assign') }}</el-button></template>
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
import { useRoute, useRouter } from 'vue-router';
import { call, ent, get, post } from '../api';
import { actPerm, can } from '../perm';
import { pillPx, widest } from '../tableWidth';

const router = useRouter();
const DS: Record<string, string> = { pending: $t('mesDispatch.dsPending'), sent: $t('mesDispatch.dsSent'), accepted: $t('mesDispatch.dsAccepted'), rejected: $t('mesDispatch.dsRejected'),
  paused: $t('mesDispatch.dsPaused'), terminated: $t('mesDispatch.dsTerminated') };
const DT: Record<string, string> = { pending: 'warn', sent: 'info', accepted: 'ok', rejected: 'bad', paused: 'warn', terminated: 'neutral' };
const OS: Record<string, string> = { waiting: $t('common.waitingToStart'), ready: $t('common.readyToStart'), running: $t('common.inProgress'), done: $t('common.done') };
const rows = ref<any[]>([]), counts = ref<any>({}), sel = ref<any[]>([]), ds = ref(''), day = ref(''), q = ref(''), emps = ref<any[]>([]);
const ownerOnly = ref(true);          // reporting settings: assigned tasks are accepted, started and reported by the assignee only
const asg = reactive<any>({ open: false, mode: 'assign', row: null, rec: [], emp: null, loading: false, sending: false });
const canAssign = computed(() => !asg.loading && !asg.sending && !!asg.emp && !(asg.mode === 'reassign' && asg.emp === asg.row?.assignee));
let assignRequest = 0;
function dispatchResult(r: any) {
  if (r.skipped?.length || r.locked?.length) ElMessage.warning(r.msg);
  else ElMessage.success(r.msg || $t('common.completed'));
}
const ps = reactive<any>({ open: false, mode: 'pause', row: null, reason: '', min: 30, note: '' });
const enumOf = (e: string, f: string) => ent(e)?.action_forms?.[f]?.[0]?.enum || {};
const reasons = computed(() => enumOf('wo_op', 'reject'));
const pauses = computed(() => enumOf('wo_op', 'pause'));

// Row buttons: dispatch work only. Accepting, rejecting and starting belong to the operator (terminal, phone); somebody with the permission to act for
// operators (everybody, when the settings do not reserve assigned tasks for the assignee) finds them under More. Three fixed places (assign or reassign / withdraw / pause or resume) + More. Same rules as the server (mes_ext/floor.py)
const started = (r: any) => ['running', 'done'].includes(r?.status) || !!r?.act_start;
const behalf = computed(() => !ownerOnly.value || can('execution.op.on_behalf'));
const why = (act: string, ok: boolean, r: any) => (!can(actPerm('wo_op', act)) ? $t('perm.noPermission') : ok ? '' : started(r) && r.dispatch !== 'paused' && r.dispatch !== 'terminated' ? OS.running : DS[r.dispatch] || '');
function ops(r: any) {
  const d = r.dispatch, open = ['pending', 'rejected'].includes(d) || (!r.assignee && d === 'accepted'), out = !!r.assignee && (['sent', 'accepted', 'paused'].includes(d) || (d === 'pending' && started(r)));
  return [
    out ? { slot: 1, key: 'reassign', label: $t('mesDispatch.reassign'), why: why('dispatch', r.status !== 'done', r), run: () => openAssign(r, 'reassign') }
      : { slot: 1, key: 'assign', label: $t('mesDispatch.assign'), why: why('dispatch', open && r.status !== 'done' && (!started(r) || !r.assignee || d === 'rejected'), r), run: () => openAssign(r) },
    { slot: 2, key: 'cancel', label: $t('mesDispatch.cancel'), why: why('dispatch', ['sent', 'accepted'].includes(d) && !started(r), r), run: () => recall(r) },
    d === 'paused' ? { slot: 3, key: 'resume', label: $t('mesDispatch.resume'), why: why('resume', true, r), run: () => act(r, 'resume') }
      : { slot: 3, key: 'pause', label: $t('mesDispatch.pause'), why: why('pause', started(r) && r.status !== 'done' && d === 'accepted', r), run: () => openPause(r) },
  ];
}
function menu(r: any) {
  const d = r.dispatch, items = [
    { key: 'edit', label: $t('mesDispatch.adjust'), why: '' },
    { key: 'insert', label: $t('mesDispatch.insert'), why: can('production.work_order.update') ? '' : $t('perm.noPermission') },
    { key: 'terminate', label: $t('mesDispatch.terminate'), why: why('terminate', d !== 'terminated' && r.status !== 'done', r) },
  ];
  if (behalf.value) items.push(
    { key: 'accept', label: $t('mesDispatch.acceptFor'), why: why('accept', d === 'sent' && !started(r), r) },
    { key: 'reject', label: $t('mesDispatch.rejectFor'), why: why('reject', d === 'sent' && !started(r), r) },
    { key: 'start', label: $t('mesDispatch.startFor'), why: why('start', ['sent', 'accepted'].includes(d) && r.status !== 'running', r) });
  return items;
}
// Column widths follow the longest label of each place (languages, large screens)
const T = (...k: string[]) => Math.ceil(widest(k.map((x) => $t('mesDispatch.' + x)))) + 4;
const slots = computed(() => [T('assign', 'reassign'), T('cancel'), T('pause', 'resume'), Math.ceil(widest([$t('common.more')])) + 24]);
const opsCols = computed(() => slots.value.map((w) => w + 'px').join(' ')), opsW = computed(() => Math.max(150, slots.value.reduce((a, b) => a + b, 0) + 3 * 14 + 24));
const stW = computed(() => Math.max(80, pillPx([...Object.values(OS), $t('mesDispatch.conflict')], false) + 20)), dsW = computed(() => Math.max(84, pillPx(Object.values(DS), false) + 20));

async function load() {
  const qs = new URLSearchParams();
  if (ds.value) qs.set('dispatch', ds.value);
  if (day.value) qs.set('day', day.value);
  if (q.value) qs.set('q', q.value);
  const r = await get('/api/mes/dispatch/list?' + qs);
  rows.value = r.items; counts.value = r.counts; ownerOnly.value = r.owner_only;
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
async function recall(row: any) {
  await ElMessageBox.confirm($t('mesDispatch.recallConfirm', [row.assignee__label]), `${row.wo_code}-${row.seq}`);
  await act(row, 'recall');
}
async function openAssign(row: any, mode = 'assign') {
  const request = ++assignRequest;
  Object.assign(asg, { open: true, mode, row, rec: [], emp: null, loading: true });
  try {
    const r = await get('/api/mes/dispatch/recommend?wo_op=' + row.id);
    if (request !== assignRequest) return;
    asg.rec = r.items;
    const refused = row.dispatch === 'rejected';          // do not offer the task again to the person who has just rejected it
    const free = (e: any) => !((mode === 'reassign' || refused) && e.employee === row.assignee);
    asg.emp = (mode === 'assign' && !refused && row.assignee) || asg.rec.find(free)?.employee || null;
  } finally { if (request === assignRequest) asg.loading = false; }
}
async function doAssign() {
  if (!canAssign.value) return;
  asg.sending = true;
  try { await act(asg.row, asg.mode === 'reassign' ? 'reassign' : 'dispatch', { assignee: asg.emp }); asg.open = false; }
  finally { asg.sending = false; }
}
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
  else if (c === 'accept') await act(row, 'accept');
  else if (c === 'start') await start(row);
  else if (c === 'terminate') { await ElMessageBox.confirm($t('mesDispatch.terminateConfirm', [(row.qty_plan || 0) - (row.qty_good || 0)]), row.wo_code); await act(row, 'terminate', {}); }
}
const bat = reactive<any>({ open: false, mode: 'rec', emp: null, ids: [], busy: false });
function openBatch() { Object.assign(bat, { open: true, mode: 'rec', emp: null, ids: sel.value.map((x) => x.id), busy: false }); }
async function sendSel() {
  bat.busy = true;
  try { const r = await post('/api/mes/dispatch/send', { ids: bat.ids, assignee: bat.mode === 'one' ? bat.emp : undefined }); dispatchResult(r); bat.open = false; load(); }
  finally { bat.busy = false; }
}
async function auto() { const r = await post('/api/mes/dispatch/auto', { day: day.value || undefined, ids: sel.value.length ? sel.value.map((x) => x.id) : undefined }); dispatchResult(r); load(); }
const route = useRoute();
onMounted(async () => { if (route.query.q) q.value = String(route.query.q); emps.value = (await get('/api/station/options')).employees; load(); });
</script>

<style scoped>
.mt { margin-top: var(--hm-gap); }
.conf { display: flex; gap: 6px; align-items: center; color: var(--hm-idle-ink); background: var(--hm-idle-soft); padding: 6px 10px; border-radius: var(--hm-r-sm); }
.ins { margin-left: 4px; }
.ops { display: grid; column-gap: 14px; align-items: center; justify-items: start; }
.ops > * { line-height: 1; } .ops :deep(.el-button) { margin: 0; padding: 2px 0; }
.rec { display: flex; flex-direction: column; width: 100%; padding: 8px 10px; background: none; color: inherit; font: inherit; text-align: start; border: 1px solid var(--hm-border); border-radius: var(--hm-r-sm); margin-bottom: 6px; cursor: pointer; }
.rec:disabled { opacity: .5; cursor: not-allowed; }
.rec.on { border-color: var(--hm-primary); background: var(--hm-primary-soft); }
.chips { display: flex; flex-wrap: wrap; gap: 8px; }
.chip { border: 1px solid var(--hm-border-strong); background: var(--hm-surface); border-radius: var(--hm-r-pill); padding: 8px 14px; font: inherit; cursor: pointer; }
.chip.on { border-color: var(--hm-primary); background: var(--hm-primary-soft); color: var(--hm-primary); }
.bat { display: grid; gap: 10px; } .bat :deep(.el-radio) { height: auto; align-items: flex-start; white-space: normal; margin: 0; } .bat .muted { font-size: 12px; margin-top: 2px; }
.muted { color: var(--hm-text-3); } .now { margin: 0 0 6px; }
</style>
