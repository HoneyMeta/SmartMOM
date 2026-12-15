<template>
  <div class="page pc">
    <HmPageHead :title="$t('mesPrecheck.title')" :sub="$t('mesPrecheck.sub')" />
    <el-tabs v-model="tab" data-test="pc-tabs" @tab-change="load">
      <el-tab-pane :label="$t('mesPrecheck.records')" name="records" /><el-tab-pane :label="$t('mesPrecheck.batch')" name="batch" />
    </el-tabs>
    <template v-if="tab === 'records'">
      <HmToolbar>
        <el-radio-group v-model="res" @change="load"><el-radio-button value="">{{ $t('common.all') }}</el-radio-button>
          <el-radio-button v-for="(v, k) in RES" :key="k" :value="k">{{ v }}</el-radio-button></el-radio-group>
        <template #right><el-button type="primary" data-test="pc-run" @click="runOne">{{ $t('mesPrecheck.run') }}</el-button></template>
      </HmToolbar>
      <HmCard flush class="mt">
        <el-table :data="rows" size="small" height="calc(100vh - 300px)" data-test="pc-table" @row-click="openRec">
          <el-table-column prop="code" :label="$t('mesPrecheck.recordNo')" width="120" /><el-table-column prop="station" :label="$t('common.workstation')" width="110" />
          <el-table-column prop="equipment__label" :label="$t('common.equipment')" min-width="120" show-overflow-tooltip />
          <el-table-column prop="shift__label" :label="$t('common.shift')" width="80" /><el-table-column prop="employee__label" :label="$t('common.operator')" width="100" />
          <el-table-column :label="$t('common.template')" width="110"><template #default="{ row }">{{ E('template', row.template) }}</template></el-table-column>
          <el-table-column prop="n_items" :label="$t('mesPrecheck.items')" width="70" align="right" />
          <el-table-column :label="$t('mesPrecheck.kitting')" width="70" align="right"><template #default="{ row }">{{ row.kitting_pct == null ? '—' : row.kitting_pct + '%' }}</template></el-table-column>
          <el-table-column prop="n_pass" :label="$t('mesPrecheck.passed')" width="60" align="right" />
          <el-table-column :label="$t('common.result')" width="110"><template #default="{ row }"><HmTag :tone="TONE[row.result]">{{ RES[row.result] }}</HmTag></template></el-table-column>
          <el-table-column :label="$t('common.time')" width="110"><template #default="{ row }">{{ (row.time || '').slice(5, 16) }}</template></el-table-column>
        </el-table>
      </HmCard>
    </template>
    <template v-else>
      <HmToolbar>
        <span class="muted">{{ $t('mesPrecheck.batchHint') }}</span>
        <template #right><el-button type="primary" :disabled="!sel.length" data-test="pc-batch" @click="batch">{{ $t('mesPrecheck.batchRun', [sel.length]) }}</el-button></template>
      </HmToolbar>
      <HmCard flush class="mt">
        <el-table :data="stations" size="small" height="calc(100vh - 300px)" data-test="pc-stations" @selection-change="(s: any[]) => (sel = s)">
          <el-table-column type="selection" width="38" />
          <el-table-column prop="station" :label="$t('common.workstation')" width="120" /><el-table-column prop="equipment" :label="$t('common.equipment')" min-width="150" />
          <el-table-column :label="$t('mesPrecheck.lastRecord')" width="120"><template #default="{ row }">{{ row.check?.code || '—' }}</template></el-table-column>
          <el-table-column prop="operator" :label="$t('common.operator')" width="110" />
          <el-table-column :label="$t('common.time')" width="110"><template #default="{ row }">{{ (row.time || '').slice(5, 16) }}</template></el-table-column>
          <el-table-column :label="$t('common.result')" width="110"><template #default="{ row }"><HmTag v-if="row.result" :tone="TONE[row.result]">{{ RES[row.result] }}</HmTag></template></el-table-column>
          <el-table-column :label="$t('mesPrecheck.notify')" width="100"><template #default="{ row }">{{ row.notify && row.notify !== 'none' ? E('notify', row.notify) : '' }}</template></el-table-column>
          <el-table-column label="" width="230"><template #default="{ row }">
            <el-button v-if="row.check && ['fail', 'warn'].includes(row.result)" link size="small" @click="act(row.check, 'notify')">{{ $t('mesPrecheck.notifyFix') }}</el-button>
            <el-button v-if="row.check && row.result === 'fail'" link size="small" @click="act(row.check, 'waive')">{{ $t('mesPrecheck.waive') }}</el-button>
            <el-button link type="primary" size="small" @click="proxy(row)">{{ $t('mesPrecheck.proxy') }}</el-button>
            <el-button v-if="row.check" link size="small" @click="openRec(row.check)">{{ $t('common.details') }}</el-button>
          </template></el-table-column>
        </el-table>
      </HmCard>
    </template>

    <el-dialog v-model="dlg" :title="cur ? `${cur.code || ''} ${cur.station || ''}` : ''" width="min(640px, 96vw)" data-test="pc-dlg">
      <template v-if="cur">
        <div class="res" :class="'r-' + cur.result">{{ RES[cur.result] }}</div>
        <div v-for="i in cur.items || []" :key="i.key" class="it" :class="'s-' + i.status">
          <span class="ic">{{ i.status === 'pass' ? '✓' : i.status === 'warn' ? '!' : '✕' }}</span>
          <div><b>{{ i.name }}</b> <small class="muted">{{ i.source }}</small><div>{{ i.detail }}</div></div>
        </div>
        <div v-if="explain" class="ex"><el-icon><MagicStick /></el-icon>{{ explain }}</div>
      </template>
      <template #footer>
        <el-button v-if="cur?.id && cur.result !== 'pass'" data-test="pc-explain" @click="doExplain"><el-icon><MagicStick /></el-icon>{{ $t('mesPrecheck.explain') }}</el-button>
        <el-button v-if="cur?.id && ['fail', 'warn'].includes(cur.result)" @click="act(cur, 'recheck')">{{ $t('mesPrecheck.recheck') }}</el-button>
        <el-button v-if="cur?.id && cur.result === 'fail'" type="warning" @click="act(cur, 'waive')">{{ $t('mesPrecheck.waive') }}</el-button>
        <el-button type="primary" @click="dlg = false">{{ $t('common.close') }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage, ElMessageBox } from 'element-plus';
import { onMounted, ref } from 'vue';
import { useRoute } from 'vue-router';
import { ent, get, post } from '../api';

const route = useRoute();
const tab = ref(String(route.query.tab || 'records')), res = ref(''), rows = ref<any[]>([]), stations = ref<any[]>([]), sel = ref<any[]>([]);
const dlg = ref(false), cur = ref<any>(null), explain = ref('');
const E = (f: string, v: any) => ent('start_check')?.fields.find((x: any) => x.name === f)?.enum?.[v] ?? v ?? '—';
const RES: Record<string, string> = { pass: E('result', 'pass'), warn: E('result', 'warn'), fail: E('result', 'fail'), waived: E('result', 'waived') };
const TONE: Record<string, string> = { pass: 'ok', warn: 'warn', fail: 'bad', waived: 'info' };

async function load() {
  if (tab.value === 'records') rows.value = (await get('/api/e/start_check?size=200' + (res.value ? '&f_result=' + res.value : ''))).items;
  else stations.value = (await get('/api/mes/precheck/stations')).items;
}
function openRec(r: any) { cur.value = r; explain.value = r.explain || ''; dlg.value = true; }
async function act(r: any, a: string) {
  let body: any = {};
  if (a === 'waive' || a === 'notify') body = { note: (await ElMessageBox.prompt(a === 'waive' ? $t('mesPrecheck.waiveReason') : $t('mesPrecheck.fixRequest'), r.code)).value };
  const x = await post(`/api/e/start_check/${r.id}/do/${a}`, body); ElMessage.success(x.msg); dlg.value = false; load();
}
async function runOne() {
  const st = (await ElMessageBox.prompt($t('mesPrecheck.whichStation'), $t('mesPrecheck.run'), { inputPlaceholder: 'WS-CNC1' })).value;
  if (!st) return;
  const r = await post('/api/mes/precheck', { station: st.trim() }); openRec(r); load();
}
async function batch() { const r = await post('/api/mes/precheck/batch', { stations: sel.value.map((s) => s.station) }); ElMessage.success(r.msg); load(); }
async function proxy(row: any) { const r = await post('/api/mes/precheck/batch', { stations: [row.station] }); ElMessage.success(r.msg); load(); }
async function doExplain() { const r = await post(`/api/mes/precheck/${cur.value.id}/explain`, {}); explain.value = r.text; }
onMounted(load);
</script>

<style scoped>
.mt { margin-top: var(--hm-gap); } .muted { color: var(--hm-text-3); }
.res { font-size: 20px; font-weight: 700; margin-bottom: 10px; } .res.r-pass { color: var(--hm-run-ink); } .res.r-warn { color: var(--hm-idle-ink); } .res.r-fail { color: var(--hm-fault-ink); }
.it { display: flex; gap: 10px; padding: 8px 0; border-bottom: 1px solid var(--hm-hairline); }
.ic { width: 26px; height: 26px; border-radius: 50%; display: inline-flex; align-items: center; justify-content: center; font-weight: 700; flex: none; color: #fff; background: var(--hm-run); }
.s-warn .ic { background: var(--hm-idle); } .s-fail .ic { background: var(--hm-fault); }
.ex { margin-top: 12px; padding: 10px; background: var(--hm-primary-soft); border-radius: var(--hm-r-sm); display: flex; gap: 6px; }
</style>
