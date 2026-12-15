<template>
  <div class="page es">
    <HmPageHead :title="$t('mesEsop.title')" :sub="$t('mesEsop.sub')" />
    <el-tabs v-model="tab" data-test="es-tabs" @tab-change="load">
      <el-tab-pane :label="$t('mesEsop.list')" name="list" /><el-tab-pane :label="$t('mesEsop.matrix')" name="matrix" /><el-tab-pane :label="$t('mesEsop.reads')" name="reads" />
    </el-tabs>
    <template v-if="tab === 'list'">
      <HmToolbar>
        <el-radio-group v-model="st"><el-radio-button value="">{{ $t('common.all') }}</el-radio-button><el-radio-button v-for="(v, k) in ST" :key="k" :value="k">{{ v }}</el-radio-button></el-radio-group>
        <template #right><el-button @click="router.push('/e/kb_doc')">{{ $t('mesEsop.authorInKb') }}</el-button><el-button @click="router.push('/e/param_pack')">{{ $t('mesEsop.params') }}</el-button></template>
      </HmToolbar>
      <HmCard flush class="mt">
        <el-table :data="docs.filter((x) => !st || x.esop_status === st)" size="small" data-test="es-list">
          <el-table-column prop="esop_no" :label="$t('mesEsop.no')" width="110" /><el-table-column prop="title" :label="$t('common.name')" min-width="180" />
          <el-table-column prop="product__label" :label="$t('common.product')" min-width="130" /><el-table-column prop="process__label" :label="$t('common.operation')" width="120" />
          <el-table-column prop="steps" :label="$t('mesEsop.steps')" width="60" align="right" /><el-table-column prop="version" :label="$t('mesEsop.version')" width="60" />
          <el-table-column prop="language" :label="$t('mesEsop.language')" width="70" />
          <el-table-column :label="$t('common.status')" width="90"><template #default="{ row }"><HmTag :tone="row.esop_status === 'published' ? 'ok' : row.esop_status === 'disabled' ? 'neutral' : 'warn'">{{ ST[row.esop_status] }}</HmTag></template></el-table-column>
          <el-table-column :label="$t('mesEsop.pushRead')" width="90" align="right"><template #default="{ row }">{{ row.pushed }} / {{ row.read }}</template></el-table-column>
          <el-table-column prop="updated_by" :label="$t('mesEsop.updatedBy')" width="100" />
          <el-table-column label="" width="230"><template #default="{ row }">
            <el-button link type="primary" size="small" data-test="es-push" :disabled="row.esop_status === 'disabled'" @click="push(row)">{{ $t('mesEsop.push') }}</el-button>
            <el-button v-if="row.esop_status !== 'published'" link size="small" @click="setSt(row, 'published')">{{ $t('mesEsop.publish') }}</el-button>
            <el-button v-if="row.esop_status === 'published'" link size="small" @click="setSt(row, 'disabled')">{{ $t('mesEsop.disable') }}</el-button>
            <el-button link size="small" @click="router.push('/e/kb_doc?id=' + row.id)">{{ $t('common.view') }}</el-button>
          </template></el-table-column>
        </el-table>
      </HmCard>
    </template>
    <template v-else-if="tab === 'matrix' && mx">
      <div class="grid g4"><HmKpi :label="$t('mesEsop.coverage')" :value="mx.coverage" unit="%" />
        <HmKpi v-for="w in mx.workshops" :key="w.name" :label="w.name" :value="w.pct" unit="%" :hint="`${w.covered}/${w.total}`" /></div>
      <HmCard :title="$t('mesEsop.matrixTitle')" flush class="mt"><div class="tw"><table class="mx" data-test="es-matrix">
        <thead><tr><th>{{ $t('mesEsop.productProcess') }}</th><th v-for="c in mx.columns" :key="c.key">{{ c.label }}</th></tr></thead>
        <tbody><tr v-for="r in mx.rows" :key="r.product"><th>{{ r.product }}</th>
          <td v-for="c in mx.columns" :key="c.key" :class="r.cells[c.key] === undefined ? 'na' : r.cells[c.key] ? 'ok' : 'gap'">{{ r.cells[c.key] === undefined ? '' : r.cells[c.key] || '✕' }}</td></tr></tbody>
      </table></div></HmCard>
      <div class="two mt">
        <HmCard :title="$t('mesEsop.queue')" flush><el-table :data="mx.queue" size="small"><el-table-column prop="product" :label="$t('common.product')" /><el-table-column prop="process" :label="$t('common.operation')" width="120" />
          <el-table-column prop="active_ops" :label="$t('mesEsop.activeOps')" width="90" align="right" /></el-table></HmCard>
        <HmCard :title="$t('mesEsop.pushes')" flush><el-table :data="mx.pushes" size="small"><el-table-column prop="doc__label" :label="$t('mesEsop.doc')" />
          <el-table-column prop="workstation__label" :label="$t('common.workstation')" width="140" /><el-table-column prop="version" :label="$t('mesEsop.version')" width="60" />
          <el-table-column :label="$t('common.time')" width="110"><template #default="{ row }">{{ (row.time || '').slice(5, 16) }}</template></el-table-column></el-table></HmCard>
      </div>
    </template>
    <template v-else-if="tab === 'reads' && rd">
      <HmToolbar>
        <el-select v-model="team" clearable :placeholder="$t('common.teams')" style="width: 140px" @change="load"><el-option v-for="t in teams" :key="t.id" :label="t.name" :value="t.id" /></el-select>
        <template #right><el-button data-test="es-remind" @click="remind()">{{ $t('mesEsop.remindAll') }}</el-button></template>
      </HmToolbar>
      <HmCard flush class="mt"><div class="tw"><table class="mx" data-test="es-reads">
        <thead><tr><th>{{ $t('mesEsop.worker') }}</th><th v-for="c in rd.columns" :key="c.key" :title="c.title">{{ c.label }}</th><th>{{ $t('mesEsop.unread') }}</th><th>{{ $t('mesEsop.score') }}</th><th></th></tr></thead>
        <tbody><tr v-for="r in rd.rows" :key="r.id"><th>{{ r.name }}</th>
          <td v-for="c in rd.columns" :key="c.key" :class="'r-' + r.cells[c.key].status" @click="cell(r, c)">{{ RS[r.cells[c.key].status] }}<small v-if="r.cells[c.key].score != null"> {{ r.cells[c.key].score }}</small></td>
          <td class="hm-num">{{ r.unread }}</td><td class="hm-num">{{ r.score ?? '—' }}</td>
          <td><el-button v-if="r.unread" link size="small" @click="remind(r.id)">{{ $t('mesEsop.remind') }}</el-button></td></tr></tbody>
      </table></div></HmCard>
      <p class="muted small">{{ $t('mesEsop.readsHint') }}</p>
    </template>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage, ElMessageBox } from 'element-plus';
import { onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { ent, get, post } from '../api';

const router = useRouter();
const tab = ref('list'), st = ref(''), docs = ref<any[]>([]), mx = ref<any>(null), rd = ref<any>(null), team = ref<number | null>(null), teams = ref<any[]>([]);
const ST: Record<string, string> = ent('kb_doc')?.fields.find((f: any) => f.name === 'esop_status')?.enum || {};
const RS: Record<string, string> = { read: $t('mesEsop.rRead'), unread: $t('mesEsop.rUnread'), outdated: $t('mesEsop.rOutdated'), banned: $t('mesEsop.rBanned') };
async function load() {
  if (tab.value === 'list') docs.value = (await get('/api/mes/esop/list')).items;
  else if (tab.value === 'matrix') mx.value = await get('/api/mes/esop/matrix');
  else rd.value = await get('/api/mes/esop/reads' + (team.value ? '?team=' + team.value : ''));
}
async function push(row: any) {
  const ws = (await ElMessageBox.prompt($t('mesEsop.pushAsk'), row.title, { inputPlaceholder: 'WS-CNC1,WS-CNC2' })).value;
  const r = await post(`/api/mes/esop/${row.id}/push`, { workstations: (ws || '').split(',').map((x: string) => x.trim()).filter(Boolean) }); ElMessage.success(r.msg); load();
}
async function setSt(row: any, s: string) { await post(`/api/mes/esop/${row.id}/status`, { status: s }); load(); }
async function remind(emp?: number) { const r = await post('/api/mes/esop/remind', emp ? { employee: emp } : {}); ElMessage.success(r.msg); }
async function cell(r: any, c: any) {
  const x = r.cells[c.key];
  const cmd = await ElMessageBox.confirm(`${r.name} · ${c.title}`, $t('mesEsop.readAction'), { confirmButtonText: x.status === 'banned' ? $t('mesEsop.lift') : $t('mesEsop.proxyConfirm'),
    cancelButtonText: $t('mesEsop.ban'), distinguishCancelAndClose: true }).then(() => 'ok').catch((a) => (a === 'cancel' ? 'ban' : null));
  if (cmd === 'ok' && x.status === 'banned') await post('/api/mes/esop/ban', { employee: r.id, doc: c.id, lift: true });
  else if (cmd === 'ok') await post('/api/mes/esop/proxy', { doc: c.id, employees: [r.id] });
  else if (cmd === 'ban') await post('/api/mes/esop/ban', { employee: r.id, doc: c.id });
  if (cmd) load();
}
onMounted(async () => { teams.value = (await get('/api/e/team?size=200')).items; load(); });
</script>

<style scoped>
.mt { margin-top: var(--hm-gap); } .muted { color: var(--hm-text-3); } .small { font-size: var(--hm-fs-xs); }
.tw { overflow: auto; max-height: calc(100vh - 380px); }
.mx { border-collapse: collapse; width: 100%; font-size: var(--hm-fs-sm); } .mx th, .mx td { border: 1px solid var(--hm-border); padding: 6px 8px; text-align: center; white-space: nowrap; }
.mx thead th { background: var(--hm-surface-2); position: sticky; top: 0; } .mx tbody th { text-align: left; font-weight: 500; background: var(--hm-surface-2); }
.mx td.ok, .mx td.r-read { background: var(--hm-run-soft); color: var(--hm-run-ink); } .mx td.gap, .mx td.r-banned { background: var(--hm-fault-soft); color: var(--hm-fault-ink); }
.mx td.r-unread, .mx td.r-outdated { background: var(--hm-idle-soft); color: var(--hm-idle-ink); cursor: pointer; } .mx td.na { background: var(--hm-surface-3); }
.mx td { cursor: pointer; }
.two { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; } @media (max-width: 1000px) { .two { grid-template-columns: 1fr; } }
</style>
