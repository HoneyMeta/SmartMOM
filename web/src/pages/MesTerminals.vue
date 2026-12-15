<template>
  <div class="page tm">
    <HmPageHead :title="$t('mesTerminals.title')" :sub="$t('mesTerminals.sub')" />
    <el-tabs v-model="tab" data-test="tm-tabs" @tab-change="load">
      <el-tab-pane :label="$t('mesTerminals.list')" name="list" /><el-tab-pane :label="$t('mesTerminals.codes')" name="codes" />
      <el-tab-pane :label="$t('mesTerminals.health')" name="health" /><el-tab-pane :label="$t('mesTerminals.versions')" name="versions" />
    </el-tabs>
    <template v-if="tab === 'list'">
      <HmToolbar>
        <el-radio-group v-model="st"><el-radio-button value="">{{ $t('common.all') }}</el-radio-button><el-radio-button v-for="(v, k) in TS" :key="k" :value="k">{{ v }}</el-radio-button></el-radio-group>
        <template #right>
          <el-button :disabled="!sel.length" @click="batch('restart')">{{ $t('mesTerminals.batchRestart') }}</el-button>
          <el-button :disabled="!sel.length" @click="batch('push_ver')">{{ $t('mesTerminals.batchPush') }}</el-button>
          <el-button :disabled="!sel.length" data-test="tm-lock" @click="batch('lock')">{{ $t('mesTerminals.batchLock') }}</el-button>
          <el-button :disabled="!sel.length" @click="switchTpl">{{ $t('mesTerminals.switchTpl') }}</el-button>
          <el-button type="primary" @click="tab = 'codes'; load()">{{ $t('mesTerminals.register') }}</el-button>
        </template>
      </HmToolbar>
      <HmCard flush class="mt">
        <el-table :data="terms.filter((t) => !st || t.status === st)" size="small" data-test="tm-table" @selection-change="(s: any[]) => (sel = s)">
          <el-table-column type="selection" width="38" />
          <el-table-column prop="code" :label="$t('mesTerminals.id')" width="170" /><el-table-column prop="model" :label="$t('mesTerminals.model')" width="140" />
          <el-table-column prop="workstation__label" :label="$t('common.workstation')" min-width="140" /><el-table-column prop="workshop__label" :label="$t('common.workshop')" width="110" />
          <el-table-column prop="ui_tpl" :label="$t('mesTerminals.uiTpl')" width="90" /><el-table-column prop="policy" :label="$t('mesTerminals.policy')" width="80" />
          <el-table-column :label="$t('common.status')" width="80"><template #default="{ row }"><HmTag :tone="TT[row.status]">{{ TS[row.status] }}</HmTag><span v-if="row.locked" class="lk">🔒</span></template></el-table-column>
          <el-table-column prop="cur_user" :label="$t('mesTerminals.user')" width="90" /><el-table-column prop="version" :label="$t('mesTerminals.version')" width="80" />
          <el-table-column :label="$t('mesTerminals.heartbeat')" width="110"><template #default="{ row }">{{ (row.heartbeat || '').slice(5, 16) }}</template></el-table-column>
          <el-table-column label="" width="200"><template #default="{ row }">
            <el-button link size="small" @click="cmd(row, 'diagnose')">{{ $t('mesTerminals.diagnose') }}</el-button>
            <el-button link size="small" @click="cmd(row, 'logs')">{{ $t('mesTerminals.logs') }}</el-button>
            <el-button link size="small" @click="cmd(row, row.locked ? 'unlock' : 'lock')">{{ row.locked ? $t('mesTerminals.unlock') : $t('mesTerminals.lock') }}</el-button>
            <el-button link type="primary" size="small" @click="router.push('/e/terminal?id=' + row.id)">{{ $t('common.details') }}</el-button>
          </template></el-table-column>
        </el-table>
      </HmCard>
    </template>
    <template v-else-if="tab === 'codes'">
      <HmToolbar>
        <el-select v-model="gen.workstation" filterable clearable :placeholder="$t('mesTerminals.prebind')" style="width: 200px"><el-option v-for="w in wss" :key="w.id" :label="`${w.code} ${w.name}`" :value="w.id" /></el-select>
        <el-input-number v-model="gen.n" :min="1" :max="50" style="width: 110px" /><el-input-number v-model="gen.days" :min="1" :max="90" style="width: 110px" /><span class="muted">{{ $t('mesTerminals.days') }}</span>
        <template #right><el-button type="primary" data-test="tm-gen" @click="genCodes">{{ $t('mesTerminals.generate') }}</el-button></template>
      </HmToolbar>
      <HmCard flush class="mt">
        <el-table :data="codes" size="small" data-test="tm-codes">
          <el-table-column :label="$t('mesTerminals.code')" width="170"><template #default="{ row }"><b class="hm-mono">{{ row.code }}</b></template></el-table-column>
          <el-table-column prop="workstation__label" :label="$t('mesTerminals.prebind')" min-width="140" /><el-table-column prop="ui_tpl" :label="$t('mesTerminals.uiTpl')" width="90" />
          <el-table-column prop="policy" :label="$t('mesTerminals.policy')" width="80" /><el-table-column prop="valid_until" :label="$t('mesTerminals.validUntil')" width="110" />
          <el-table-column :label="$t('common.status')" width="80"><template #default="{ row }">{{ E('terminal_code', 'status', row.status) }}</template></el-table-column>
          <el-table-column :label="$t('mesTerminals.usedAt')" width="110"><template #default="{ row }">{{ (row.used_at || '').slice(5, 16) }}</template></el-table-column>
          <el-table-column prop="terminal__label" :label="$t('mesTerminals.usedBy')" width="160" /><el-table-column prop="created_by" :label="$t('mesTerminals.createdBy')" width="100" />
          <el-table-column label="" width="170"><template #default="{ row }">
            <el-button link size="small" @click="copy(row.code)">{{ $t('common.copy') }}</el-button>
            <el-button v-if="row.status === 'new'" link size="small" @click="act('terminal_code', row, 'void')">{{ $t('common.void') }}</el-button>
            <el-button link size="small" @click="act('terminal_code', row, 'regen')">{{ $t('mesTerminals.regen') }}</el-button>
          </template></el-table-column>
        </el-table>
      </HmCard>
    </template>
    <template v-else-if="tab === 'health' && hl">
      <div class="grid g4"><HmKpi v-for="(v, k) in hl.counts" :key="k" :label="TS[k] || k" :value="v" :status="k === 'offline' && v ? 'bad' : k === 'abnormal' && v ? 'warn' : ''" /></div>
      <div class="two mt">
        <HmCard :title="$t('mesTerminals.alerts')"><div v-for="(a, i) in hl.alerts" :key="i" class="al"><span class="muted hm-num">{{ a.t }}</span> <b>{{ a.terminal }}</b> {{ a.msg }}</div>
          <HmEmpty v-if="!hl.alerts.length" compact :title="$t('mesTerminals.noAlerts')" /></HmCard>
        <HmCard :title="$t('mesTerminals.sla')"><div v-for="s in hl.sla" :key="s.terminal" class="sl"><span>{{ s.terminal }}</span><div class="pb"><b :style="{ width: s.sla + '%' }" /></div><span class="hm-num">{{ s.sla }}%</span></div></HmCard>
      </div>
      <HmCard :title="$t('mesTerminals.heat')" class="mt"><div v-for="h in hl.heat" :key="h.terminal" class="hr"><span class="hm-mono">{{ h.terminal }}</span>
        <div class="cells"><i v-for="(x, i) in h.cells" :key="i" :class="{ on: x }" /></div></div></HmCard>
      <HmCard :title="$t('mesTerminals.commands')" flush class="mt"><el-table :data="hl.commands" size="small"><el-table-column prop="terminal__label" :label="$t('mesTerminals.id')" width="170" />
        <el-table-column prop="cmd" :label="$t('mesTerminals.cmd')" width="100" /><el-table-column prop="status" :label="$t('common.status')" width="80" /><el-table-column prop="by" :label="$t('mesTerminals.by')" width="100" />
        <el-table-column :label="$t('common.time')" width="110"><template #default="{ row }">{{ (row.time || '').slice(5, 16) }}</template></el-table-column>
        <el-table-column prop="result" :label="$t('common.result')" show-overflow-tooltip /></el-table></HmCard>
    </template>
    <template v-else-if="tab === 'versions'">
      <HmToolbar><template #right><el-button type="primary" @click="router.push('/e/terminal_version?new=1')">{{ $t('mesTerminals.upload') }}</el-button></template></HmToolbar>
      <HmCard flush class="mt">
        <el-table :data="vers" size="small" data-test="tm-versions">
          <el-table-column prop="version" :label="$t('mesTerminals.version')" width="100" /><el-table-column prop="rel_date" :label="$t('mesTerminals.relDate')" width="110" />
          <el-table-column prop="notes" :label="$t('mesTerminals.notes')" min-width="220" /><el-table-column prop="size_mb" :label="$t('mesTerminals.size')" width="80" align="right" />
          <el-table-column :label="$t('mesTerminals.coverage')" width="90" align="right"><template #default="{ row }">{{ row.coverage ?? 0 }}%</template></el-table-column>
          <el-table-column :label="$t('common.status')" width="80"><template #default="{ row }"><HmTag :tone="row.status === 'current' ? 'ok' : 'neutral'">{{ E('terminal_version', 'status', row.status) }}</HmTag></template></el-table-column>
          <el-table-column label="" width="160"><template #default="{ row }">
            <el-button link type="primary" size="small" data-test="tm-vpush" @click="act('terminal_version', row, 'push', {})">{{ $t('mesTerminals.push') }}</el-button>
            <el-button v-if="['archived', 'partial'].includes(row.status)" link size="small" @click="act('terminal_version', row, 'rollback')">{{ $t('mesTerminals.rollback') }}</el-button>
          </template></el-table-column>
        </el-table>
      </HmCard>
    </template>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage, ElMessageBox } from 'element-plus';
import { onMounted, reactive, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { ent, get, post } from '../api';

const route = useRoute(), router = useRouter();
const tab = ref(String(route.query.tab || 'list')), st = ref(''), terms = ref<any[]>([]), sel = ref<any[]>([]), codes = ref<any[]>([]), vers = ref<any[]>([]), hl = ref<any>(null), wss = ref<any[]>([]);
const gen = reactive<any>({ workstation: null, n: 1, days: 7 });
const E = (e: string, f: string, v: any) => ent(e)?.fields.find((x: any) => x.name === f)?.enum?.[v] ?? v ?? '—';
const TS: Record<string, string> = ent('terminal')?.fields.find((f: any) => f.name === 'status')?.enum || {};
const TT: Record<string, string> = { online: 'ok', abnormal: 'warn', offline: 'bad', inactive: 'neutral' };
async function load() {
  if (tab.value === 'list') terms.value = (await get('/api/e/terminal?size=500&sort=code')).items;
  else if (tab.value === 'codes') codes.value = (await get('/api/e/terminal_code?size=200')).items;
  else if (tab.value === 'health') hl.value = await get('/api/mes/terminal/health');
  else vers.value = (await get('/api/e/terminal_version?size=100')).items;
}
async function act(e: string, row: any, a: string, body: any = {}) { const r = await post(`/api/e/${e}/${row.id}/do/${a}`, body); ElMessage.success(r.msg); load(); }
async function cmd(row: any, c: string) { await act('terminal', row, c); }
async function batch(c: string) {
  let args: any = {};
  if (c === 'push_ver') args = { version: (await ElMessageBox.prompt($t('mesTerminals.version'), $t('mesTerminals.batchPush'), { inputPlaceholder: 'v2.3.1' })).value };
  const r = await post('/api/mes/terminal/batch', { ids: sel.value.map((x) => x.id), cmd: c, args }); ElMessage.success(r.msg); load();
}
async function switchTpl() {
  const t = (await ElMessageBox.prompt($t('mesTerminals.uiTpl'), $t('mesTerminals.switchTpl'), { inputValue: 'standard' })).value;
  const r = await post('/api/mes/terminal/batch', { ids: sel.value.map((x) => x.id), cmd: 'ui_tpl', args: { ui_tpl: t } }); ElMessage.success(r.msg); load();
}
async function genCodes() { const r = await post('/api/mes/terminal/codes', { ...gen }); ElMessage.success(`${r.msg}: ${r.codes.join(', ')}`); load(); }
function copy(c: string) { navigator.clipboard?.writeText(c).then(() => ElMessage.success($t('common.copied'))).catch(() => undefined); }
onMounted(async () => { wss.value = (await get('/api/e/workstation?size=500&sort=code')).items; load(); });
</script>

<style scoped>
.mt { margin-top: var(--hm-gap); } .muted { color: var(--hm-text-3); } .lk { margin-left: 4px; }
.two { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; } @media (max-width: 1000px) { .two { grid-template-columns: 1fr; } }
.al { padding: 4px 0; border-bottom: 1px solid var(--hm-hairline); }
.sl { display: grid; grid-template-columns: 170px 1fr 60px; gap: 8px; align-items: center; padding: 3px 0; }
.pb { height: 8px; border-radius: 4px; background: var(--hm-surface-3); overflow: hidden; } .pb b { display: block; height: 100%; background: var(--hm-run); }
.hr { display: grid; grid-template-columns: 170px 1fr; gap: 8px; align-items: center; padding: 3px 0; }
.cells { display: grid; grid-template-columns: repeat(60, 1fr); gap: 1px; } .cells i { height: 14px; background: var(--hm-fault-soft); border-radius: 2px; } .cells i.on { background: var(--hm-run); }
</style>
