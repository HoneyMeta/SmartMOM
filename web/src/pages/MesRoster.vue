<template>
  <div class="page ro">
    <HmPageHead :title="$t('mesRoster.title')" :sub="$t('mesRoster.sub')" />
    <el-tabs v-model="tab" data-test="ro-tabs" @tab-change="onTab">
      <el-tab-pane :label="$t('mesRoster.calendar')" name="calendar" /><el-tab-pane :label="$t('mesRoster.plans')" name="plans" />
      <el-tab-pane :label="$t('mesRoster.skills')" name="skills" /><el-tab-pane :label="$t('mesRoster.auth')" name="auth" />
    </el-tabs>

    <template v-if="tab === 'calendar'">
      <HmToolbar>
        <el-radio-group v-model="view" data-test="ro-view" @change="load"><el-radio-button value="team">{{ $t('mesRoster.byTeam') }}</el-radio-button>
          <el-radio-button value="person">{{ $t('mesRoster.byPerson') }}</el-radio-button><el-radio-button value="category">{{ $t('mesRoster.byCategory') }}</el-radio-button></el-radio-group>
        <el-radio-group v-model="span" @change="load"><el-radio-button value="week">{{ $t('mesRoster.week') }}</el-radio-button><el-radio-button value="month">{{ $t('mesRoster.month') }}</el-radio-button></el-radio-group>
        <el-button-group><el-button data-test="ro-prev" @click="shiftBy(-1)">←</el-button><el-button @click="goToday">{{ $t('common.today') }}</el-button><el-button data-test="ro-next" @click="shiftBy(1)">→</el-button></el-button-group>
        <b class="hm-num">{{ d?.start }} ~ {{ d?.end }}</b>
        <el-select v-model="team" clearable filterable :placeholder="$t('common.teams')" style="width: 140px" @change="load"><el-option v-for="t in teams" :key="t.id" :label="t.name" :value="t.id" /></el-select>
        <template #right>
          <el-button data-test="ro-export" @click="exportCsv"><el-icon><Download /></el-icon>{{ $t('mesRoster.exportRoster') }}</el-button>
          <el-button v-if="can('roster.shift_roster.create')" type="primary" data-test="ro-batch" @click="openBatch()">{{ $t('mesRoster.batch') }}</el-button>
        </template>
      </HmToolbar>
      <HmCard v-if="d && span === 'week'" flush class="mt">
        <div class="tw"><table class="cal" data-test="ro-cal">
          <thead><tr><th>{{ view === 'person' ? $t('mesRoster.person') : view === 'category' ? $t('mesRoster.category') : $t('common.teams') }}</th>
            <th v-for="c in d.columns" :key="c.day" :class="{ td: c.today, we: c.dow >= 6 }">{{ c.label }}</th></tr></thead>
          <tbody><tr v-for="r in d.rows" :key="r.id">
            <th><div>{{ r.key }}</div><small class="muted">{{ r.sub }}</small></th>
            <td v-for="c in d.columns" :key="c.day" :class="{ td: c.today }" @click="view !== 'category' && openCell(r, c)">
              <template v-if="r.cells[c.day]?.summary"><span v-for="(n, k) in r.cells[c.day].summary" :key="k" class="sum">{{ k }} ×{{ n }}</span></template>
              <span v-else-if="r.cells[c.day]" class="cell" :class="['k-' + r.cells[c.day].kind, 's-' + (r.cells[c.day].code || ''), { own: r.cells[c.day].own }]">
                {{ r.cells[c.day].kind === 'work' ? r.cells[c.day].name : d.kinds[r.cells[c.day].kind] }}<small v-if="r.cells[c.day].kind !== 'rest' && r.cells[c.day].time">{{ r.cells[c.day].time }}</small>
              </span>
              <span v-else class="muted">—</span>
            </td>
          </tr></tbody>
        </table></div>
        <HmEmpty v-if="!d.rows.length" compact :title="$t('mesRoster.noRoster')" />
      </HmCard>
      <HmCard v-else-if="d" class="mt">
        <div class="mrow"><el-select v-model="monthRow" filterable style="width: 240px" :placeholder="view === 'person' ? $t('mesRoster.person') : $t('common.teams')">
          <el-option v-for="r in d.rows" :key="r.id" :label="r.key" :value="r.id" /></el-select></div>
        <div class="month" data-test="ro-month">
          <div v-for="w in WEEKHEAD" :key="w" class="mh">{{ w }}</div>
          <div v-for="c in d.columns" :key="c.day" class="md" :class="{ td: c.today, out: c.day.slice(5, 7) !== monthKey }" @click="mrow && openCell(mrow, c)">
            <b>{{ Number(c.day.slice(8)) }}</b>
            <template v-if="mrow?.cells[c.day]"><span class="cell" :class="'k-' + mrow.cells[c.day].kind">{{ mrow.cells[c.day].kind === 'work' ? mrow.cells[c.day].name : d.kinds[mrow.cells[c.day].kind] }}</span></template>
          </div>
        </div>
      </HmCard>
      <HmCard v-if="d?.conflicts?.length" :title="$t('mesRoster.conflicts', [d.conflicts.length])" class="mt">
        <div v-for="(x, i) in d.conflicts" :key="i" class="cf"><el-icon><WarningFilled /></el-icon>{{ x.msg }}</div>
      </HmCard>
    </template>

    <template v-else-if="tab === 'plans'">
      <HmToolbar><template #right><el-button type="primary" @click="router.push('/e/shift_plan?new=1')">{{ $t('mesRoster.newPlan') }}</el-button></template></HmToolbar>
      <HmCard flush class="mt">
        <el-table :data="plans" size="small" data-test="ro-plans">
          <el-table-column prop="code" :label="$t('mesRoster.planNo')" width="130" /><el-table-column prop="name" :label="$t('common.name')" min-width="150" />
          <el-table-column :label="$t('mesRoster.validity')" width="200"><template #default="{ row }">{{ row.start_date }} ~ {{ row.end_date }}</template></el-table-column>
          <el-table-column :label="$t('mesRoster.rotation')" width="150"><template #default="{ row }">{{ E('shift_plan', 'rotation', row.rotation) }} · {{ E('shift_plan', 'rotate_by', row.rotate_by) }}</template></el-table-column>
          <el-table-column prop="people" :label="$t('mesRoster.people')" width="70" align="right" />
          <el-table-column :label="$t('mesRoster.load')" width="90" align="right"><template #default="{ row }">{{ row.saturation == null ? '—' : row.saturation + '%' }}</template></el-table-column>
          <el-table-column :label="$t('common.status')" width="90"><template #default="{ row }"><HmTag :tone="row.status === 'active' ? 'ok' : row.status === 'draft' ? 'neutral' : 'warn'">{{ E('shift_plan', 'status', row.status) }}</HmTag></template></el-table-column>
          <el-table-column label="" width="300"><template #default="{ row }">
            <el-button size="small" link type="primary" @click="router.push('/e/shift_plan?id=' + row.id)">{{ $t('common.edit') }}</el-button>
            <el-button size="small" link type="primary" data-test="ro-gen" @click="planAct(row, 'generate')">{{ $t('mesRoster.generate') }}</el-button>
            <el-button v-if="row.status === 'draft'" size="small" link type="primary" @click="planAct(row, 'activate')">{{ $t('common.confirm') }}</el-button>
            <el-button v-if="row.status === 'active'" size="small" link type="primary" @click="planAct(row, 'allocate', { days: 7 })">{{ $t('mesRoster.allocate') }}</el-button>
            <el-button v-if="row.status !== 'disabled'" size="small" link @click="planAct(row, 'disable')">{{ $t('mesRoster.disable') }}</el-button>
          </template></el-table-column>
        </el-table>
      </HmCard>
    </template>

    <template v-else-if="tab === 'skills'">
      <HmToolbar>
        <el-radio-group v-model="by" @change="loadSkills"><el-radio-button value="process">{{ $t('common.operation') }}</el-radio-button><el-radio-button value="workstation">{{ $t('common.workstation') }}</el-radio-button></el-radio-group>
        <el-select v-model="team" clearable :placeholder="$t('common.teams')" style="width: 140px" @change="loadSkills"><el-option v-for="t in teams" :key="t.id" :label="t.name" :value="t.id" /></el-select>
        <template #right>
          <el-button @click="exportSkills(0)"><el-icon><Download /></el-icon>{{ $t('mesRoster.exportExcel') }}</el-button>
          <el-button data-test="ro-iatf" @click="exportSkills(1)">{{ $t('mesRoster.auditExport') }}</el-button>
          <el-button @click="router.push('/e/skill')">{{ $t('mesRoster.editSkills') }}</el-button>
        </template>
      </HmToolbar>
      <HmCard v-if="sm" flush class="mt"><div class="tw"><table class="cal sk" data-test="ro-skill">
        <thead><tr><th>{{ $t('mesRoster.empNo') }}</th><th>{{ $t('common.name') }}</th><th>{{ $t('common.teams') }}</th><th v-for="c in sm.columns" :key="c.key">{{ c.label }}</th><th>{{ $t('mesRoster.skillCount') }}</th></tr></thead>
        <tbody><tr v-for="r in sm.rows" :key="r.id"><td class="hm-mono">{{ r.code }}</td><td>{{ r.name }}</td><td>{{ r.team }}</td>
          <td v-for="c in sm.columns" :key="c.key"><span v-if="r.cells[c.key]" class="lv" :class="'st-' + r.cells[c.key].status" :title="r.cells[c.key].until || ''">L{{ r.cells[c.key].level }}<i v-if="r.cells[c.key].iatf">★</i></span></td>
          <td class="hm-num">{{ r.n }}</td></tr></tbody>
      </table></div></HmCard>
      <p class="muted small">{{ $t('mesRoster.skillLegend') }}</p>
    </template>

    <template v-else>
      <HmToolbar>
        <el-radio-group v-model="authSt"><el-radio-button value="">{{ $t('common.all') }}</el-radio-button><el-radio-button value="expiring">{{ $t('mesRoster.expiring', [au?.counts.expiring || 0]) }}</el-radio-button>
          <el-radio-button value="expired">{{ $t('mesRoster.expired', [au?.counts.expired || 0]) }}</el-radio-button></el-radio-group>
        <template #right>
          <el-button v-if="can('roster.station_auth.renew')" type="primary" :disabled="!authSel.length" data-test="ro-renew" @click="renew">{{ $t('mesRoster.renewNow', [authSel.length]) }}</el-button>
          <el-button @click="router.push('/e/station_auth?new=1')">{{ $t('mesRoster.newAuth') }}</el-button>
        </template>
      </HmToolbar>
      <HmCard flush class="mt">
        <el-table :data="authRows" size="small" data-test="ro-auth" @selection-change="(s: any[]) => (authSel = s)">
          <el-table-column type="selection" width="40" />
          <el-table-column prop="employee__label" :label="$t('common.employees')" min-width="120" /><el-table-column prop="workstation__label" :label="$t('common.workstation')" min-width="140" />
          <el-table-column :label="$t('mesRoster.level')" width="70"><template #default="{ row }">L{{ row.level }}</template></el-table-column>
          <el-table-column prop="cert_no" :label="$t('mesRoster.certNo')" width="140" /><el-table-column prop="valid_until" :label="$t('mesRoster.validUntil')" width="110" />
          <el-table-column :label="$t('common.status')" width="100"><template #default="{ row }"><HmTag :tone="row.status === 'valid' ? 'ok' : row.status === 'expiring' ? 'warn' : 'bad'">{{ E('station_auth', 'status', row.status) }}</HmTag></template></el-table-column>
          <el-table-column :label="$t('mesRoster.training')" width="100"><template #default="{ row }">{{ E('station_auth', 'training', row.training) }} {{ row.training_date || '' }}</template></el-table-column>
        </el-table>
      </HmCard>
    </template>

    <el-dialog v-model="bt.open" :title="bt.title || $t('mesRoster.batch')" width="min(560px, 96vw)" data-test="ro-batch-dlg">
      <el-form label-width="100px">
        <el-form-item :label="$t('common.teams')"><el-select v-model="bt.teams" multiple filterable style="width:100%"><el-option v-for="t in teams" :key="t.id" :label="t.name" :value="t.id" /></el-select></el-form-item>
        <el-form-item :label="$t('mesRoster.person')"><el-select v-model="bt.employees" multiple filterable style="width:100%"><el-option v-for="e in emps" :key="e.id" :label="`${e.code} ${e.name}`" :value="e.id" /></el-select></el-form-item>
        <el-form-item :label="$t('common.date')"><el-date-picker v-model="bt.range" type="daterange" value-format="YYYY-MM-DD" style="width:100%" /></el-form-item>
        <el-form-item :label="$t('mesRoster.weekdays')"><el-checkbox-group v-model="bt.weekdays"><el-checkbox v-for="(w, i) in WEEKHEAD2" :key="i" :value="i + 1">{{ w }}</el-checkbox></el-checkbox-group></el-form-item>
        <el-form-item :label="$t('common.type')"><el-radio-group v-model="bt.kind"><el-radio-button v-for="(v, k) in d?.kinds || {}" :key="k" :value="k">{{ v }}</el-radio-button></el-radio-group></el-form-item>
        <el-form-item v-if="bt.kind !== 'rest' && bt.kind !== 'leave'" :label="$t('common.shift')"><el-select v-model="bt.shift" style="width:100%"><el-option v-for="s in d?.shifts || []" :key="s.id" :label="`${s.name} ${s.time}`" :value="s.id" /></el-select></el-form-item>
        <el-form-item :label="$t('common.notes')"><el-input v-model="bt.remark" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="bt.open = false">{{ $t('common.cancel') }}</el-button><el-button type="primary" data-test="ro-batch-ok" @click="saveBatch">{{ $t('common.save') }}</el-button></template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage } from 'element-plus';
import { computed, onMounted, reactive, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { ent, get, post, tok } from '../api';
import { can } from '../perm';

const route = useRoute(), router = useRouter();
const tab = ref(String(route.query.tab || 'calendar'));
const view = ref('team'), span = ref('week'), start = ref(''), team = ref<number | null>(null), d = ref<any>(null), monthRow = ref<number | null>(null);
const teams = ref<any[]>([]), emps = ref<any[]>([]), plans = ref<any[]>([]);
const by = ref('process'), sm = ref<any>(null), au = ref<any>(null), authSt = ref(''), authSel = ref<any[]>([]);
const WEEKHEAD = [$t('mesRoster.sun'), $t('mesRoster.mon'), $t('mesRoster.tue'), $t('mesRoster.wed'), $t('mesRoster.thu'), $t('mesRoster.fri'), $t('mesRoster.sat')];
const WEEKHEAD2 = [...WEEKHEAD.slice(1), WEEKHEAD[0]];
const bt = reactive<any>({ open: false, title: '', teams: [], employees: [], range: null, weekdays: [], kind: 'work', shift: null, remark: '' });
const E = (e: string, f: string, v: any) => ent(e)?.fields.find((x: any) => x.name === f)?.enum?.[v] ?? v ?? '—';
const mrow = computed(() => d.value?.rows.find((r: any) => r.id === monthRow.value) || d.value?.rows[0]);
const monthKey = ref('');
const authRows = computed(() => (au.value?.items || []).filter((r: any) => !authSt.value || r.status === authSt.value));
const iso = (x: Date) => `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}-${String(x.getDate()).padStart(2, '0')}`;

function monday(x: Date) { const y = new Date(x); y.setDate(y.getDate() - ((y.getDay() + 6) % 7)); return y; }
function base() { return start.value ? new Date(start.value + 'T00:00:00') : new Date(); }
async function load() {
  let s: Date, days = 7;
  if (span.value === 'month') {
    const b = base(); const first = new Date(b.getFullYear(), b.getMonth(), 1);
    monthKey.value = String(first.getMonth() + 1).padStart(2, '0');
    s = new Date(first); s.setDate(1 - first.getDay()); days = 42;
  } else s = monday(base());
  const qs = new URLSearchParams({ start: iso(s), days: String(days), view: view.value });
  if (team.value) qs.set('team', String(team.value));
  d.value = await get('/api/mes/roster/calendar?' + qs);
  if (span.value === 'week') start.value = d.value.start;
}
function shiftBy(n: number) {
  const b = base();
  if (span.value === 'month') b.setMonth(b.getMonth() + n, 1); else b.setDate(b.getDate() + 7 * n);
  start.value = iso(b); load();
}
function goToday() { start.value = ''; load(); }
function onTab(t: any) { router.replace({ query: { tab: t } }); if (t === 'skills') loadSkills(); if (t === 'auth') loadAuth(); if (t === 'plans') loadPlans(); }
function openBatch(prefill: any = {}) {
  Object.assign(bt, { open: true, title: '', teams: [], employees: [], range: [d.value?.start, d.value?.end], weekdays: [], kind: 'work', shift: d.value?.shifts[0]?.id, remark: '' }, prefill);
}
function openCell(r: any, c: any) {
  if (!can('roster.shift_roster.create')) return;
  const x = r.cells[c.day];
  openBatch({ title: `${r.key} · ${c.label}`, teams: r.employee ? [] : [r.team || r.id], employees: r.employee ? [r.employee] : [], range: [c.day, c.day],
    kind: x?.kind || 'work', shift: x?.shift || d.value?.shifts[0]?.id });
}
async function saveBatch() {
  if (!bt.range) { ElMessage.warning($t('mesRoster.pickDates')); return; }
  const r = await post('/api/mes/roster/batch', { teams: bt.teams, employees: bt.employees, start: bt.range[0], end: bt.range[1], weekdays: bt.weekdays, kind: bt.kind,
    shift: bt.kind === 'rest' || bt.kind === 'leave' ? null : bt.shift, remark: bt.remark });
  ElMessage.success(r.msg); if (r.conflicts?.length) ElMessage.warning($t('mesRoster.conflicts', [r.conflicts.length]));
  bt.open = false; load();
}
function exportCsv() { window.open(`/api/mes/roster/export.csv?start=${d.value.start}&days=${d.value.columns.length}&view=${view.value}&token=${tok()}`); }
async function loadPlans() { plans.value = (await get('/api/e/shift_plan?size=200')).items; }
async function planAct(row: any, a: string, body: any = {}) {
  const r = await post(`/api/e/shift_plan/${row.id}/do/${a}`, body); ElMessage.success(r.msg || $t('common.completed')); loadPlans();
}
async function loadSkills() { sm.value = await get(`/api/mes/skills/matrix?by=${by.value}&team=${team.value || 0}`); }
function exportSkills(audit: number) { window.open(`/api/mes/skills/matrix.csv?by=${by.value}&team=${team.value || 0}&audit=${audit}&token=${tok()}`); }
async function loadAuth() { au.value = await get('/api/mes/skills/auth'); authSel.value = []; }
async function renew() { const r = await post('/api/mes/skills/renew', { ids: authSel.value.map((x) => x.id) }); ElMessage.success(r.msg); loadAuth(); }
onMounted(async () => {
  teams.value = (await get('/api/e/team?size=200&sort=code')).items;
  emps.value = (await get('/api/station/options')).employees;
  load(); onTab(tab.value);
});
</script>

<style scoped>
.mt { margin-top: var(--hm-gap); }
.tw { overflow: auto; max-height: calc(100vh - 300px); }
.cal { border-collapse: collapse; width: 100%; font-size: var(--hm-fs-sm); }
.cal th, .cal td { border: 1px solid var(--hm-border); padding: 6px 8px; text-align: left; white-space: nowrap; }
.cal thead th { position: sticky; top: 0; background: var(--hm-surface-2); z-index: 1; }
.cal tbody th { background: var(--hm-surface-2); font-weight: 500; }
.cal td { cursor: pointer; min-width: 92px; } .cal .td { background: var(--hm-primary-soft); } .cal th.we { color: var(--hm-fault-ink); }
.cell { display: inline-flex; flex-direction: column; padding: 2px 8px; border-radius: var(--hm-r-sm); background: var(--hm-run-soft); color: var(--hm-run-ink); font-weight: 500; }
.cell small { font-weight: 400; font-size: 11px; opacity: .8; } .cell.own { outline: 2px dashed var(--hm-primary); }
.cell.k-rest { background: var(--hm-surface-3); color: var(--hm-text-3); } .cell.k-leave { background: var(--hm-idle-soft); color: var(--hm-idle-ink); }
.cell.k-overtime, .cell.k-duty { background: var(--hm-setup-soft, var(--hm-primary-soft)); color: var(--hm-setup-ink, var(--hm-primary)); }
.cell.s-B { background: #fff3e0; color: #8a5300; } .cell.s-C { background: #e8eaf6; color: #283593; }
.sum { display: inline-block; margin-right: 6px; font-size: 12px; }
.mrow { margin-bottom: 10px; }
.month { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 4px; }
.mh { text-align: center; font-weight: 600; color: var(--hm-text-2); padding: 4px; }
.md { min-height: 64px; border: 1px solid var(--hm-border); border-radius: var(--hm-r-sm); padding: 4px 6px; cursor: pointer; display: flex; flex-direction: column; gap: 4px; }
.md.out { opacity: .45; } .md.td { border-color: var(--hm-primary); }
.cf { display: flex; gap: 6px; align-items: center; color: var(--hm-idle-ink); padding: 4px 0; }
.lv { display: inline-block; padding: 1px 6px; border-radius: 4px; background: var(--hm-run-soft); color: var(--hm-run-ink); font-weight: 600; }
.lv.st-expiring { background: var(--hm-idle-soft); color: var(--hm-idle-ink); } .lv.st-expired { background: var(--hm-fault-soft); color: var(--hm-fault-ink); }
.lv i { font-style: normal; margin-left: 2px; color: #c58a00; }
.muted { color: var(--hm-text-3); } .small { font-size: var(--hm-fs-xs); }
</style>
