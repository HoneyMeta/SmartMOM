<template>
  <div class="page ep">
    <HmPageHead :title="$t('mesErrorproof.title')" :sub="$t('mesErrorproof.sub')" />
    <div v-if="d" class="grid g4"><HmKpi :label="E('ep_device', 'status', 'online')" :value="d.counts.online" />
      <HmKpi :label="E('ep_device', 'status', 'fault')" :value="d.counts.fault" :status="d.counts.fault ? 'bad' : ''" />
      <HmKpi :label="E('ep_device', 'status', 'bypass')" :value="d.counts.bypass + d.counts.bypass_pending" :status="d.counts.bypass ? 'warn' : ''" />
      <HmKpi :label="$t('mesErrorproof.verifyDue')" :value="d.verify_due.length" :status="d.verify_due.length ? 'warn' : ''" /></div>
    <el-tabs v-model="tab" class="mt" data-test="ep-tabs">
      <el-tab-pane :label="$t('mesErrorproof.devices')" name="devices">
        <HmToolbar><template #right><el-button type="primary" @click="router.push('/e/ep_device?new=1')">{{ $t('mesErrorproof.newDevice') }}</el-button></template></HmToolbar>
        <HmCard flush class="mt">
          <el-table :data="d?.devices || []" size="small" data-test="ep-devices">
            <el-table-column :label="$t('mesErrorproof.device')" min-width="170"><template #default="{ row }"><b class="hm-mono">{{ row.code }}</b> {{ row.name }}</template></el-table-column>
            <el-table-column prop="workstation__label" :label="$t('common.workstation')" width="130" />
            <el-table-column :label="$t('common.type')" width="110"><template #default="{ row }">{{ E('ep_device', 'etype', row.etype) }}</template></el-table-column>
            <el-table-column prop="char" :label="$t('mesErrorproof.char')" width="110" />
            <el-table-column :label="$t('mesErrorproof.lastVerify')" width="150"><template #default="{ row }">
              <span :class="{ due: d.verify_due.includes(row.id) }">{{ (row.last_verify || '—').slice(5, 16) }}</span> <HmTag v-if="row.last_result" :tone="row.last_result === 'ok' ? 'ok' : 'bad'">{{ E('ep_device', 'last_result', row.last_result) }}</HmTag></template></el-table-column>
            <el-table-column prop="trig_today" :label="$t('mesErrorproof.trigToday')" width="80" align="right" />
            <el-table-column :label="$t('common.status')" width="100"><template #default="{ row }"><HmTag :tone="TONE[row.status]">{{ E('ep_device', 'status', row.status) }}</HmTag></template></el-table-column>
            <el-table-column label="" width="240"><template #default="{ row }">
              <el-button link type="primary" size="small" data-test="ep-verify" @click="verify(row)">{{ $t('mesErrorproof.verify') }}</el-button>
              <el-button link size="small" @click="fail(row)">{{ $t('mesErrorproof.fail') }}</el-button>
              <el-button v-if="row.status !== 'online'" link size="small" @click="act('ep_device', row, 'repair', { note: '' })">{{ $t('mesErrorproof.repair') }}</el-button>
              <el-button v-if="!['bypass', 'bypass_pending'].includes(row.status)" link size="small" @click="newBypass(row)">{{ $t('mesErrorproof.bypassReq') }}</el-button>
              <el-button link size="small" @click="router.push('/e/ep_device?id=' + row.id)">{{ $t('mesErrorproof.records') }}</el-button>
            </template></el-table-column>
          </el-table>
        </HmCard>
      </el-tab-pane>
      <el-tab-pane :label="$t('mesErrorproof.bypasses', [d?.bypass_active || 0])" name="bypass">
        <HmCard flush>
          <el-table :data="d?.bypasses || []" size="small" data-test="ep-bypasses">
            <el-table-column prop="code" :label="$t('mesErrorproof.bypassNo')" width="120" /><el-table-column prop="device__label" :label="$t('mesErrorproof.device')" min-width="150" />
            <el-table-column prop="station" :label="$t('common.workstation')" width="100" /><el-table-column prop="reason" :label="$t('common.reason')" min-width="150" show-overflow-tooltip />
            <el-table-column prop="alt_control" :label="$t('mesErrorproof.altControl')" min-width="180" show-overflow-tooltip />
            <el-table-column prop="applicant" :label="$t('mesErrorproof.applicant')" width="90" /><el-table-column prop="approver" :label="$t('mesErrorproof.approver')" width="90" />
            <el-table-column :label="$t('mesErrorproof.window')" width="170"><template #default="{ row }">{{ (row.start || '').slice(5, 16) }} → {{ (row.end || '').slice(5, 16) }}</template></el-table-column>
            <el-table-column :label="$t('mesErrorproof.dailyVerify')" width="80"><template #default="{ row }">{{ row.daily_verify ? '✓' : '—' }}</template></el-table-column>
            <el-table-column :label="$t('mesErrorproof.lots')" width="120" show-overflow-tooltip><template #default="{ row }">{{ (row.lots || []).join(', ') }}</template></el-table-column>
            <el-table-column :label="$t('common.status')" width="90"><template #default="{ row }"><HmTag :tone="BT[row.status]">{{ E('ep_bypass', 'status', row.status) }}</HmTag></template></el-table-column>
            <el-table-column label="" width="170"><template #default="{ row }">
              <template v-if="row.status === 'pending'"><el-button link type="primary" size="small" data-test="ep-approve" @click="act('ep_bypass', row, 'approve')">{{ $t('mesErrorproof.approve') }}</el-button>
                <el-button link size="small" @click="act('ep_bypass', row, 'reject', { note: $t('common.rejected') })">{{ $t('common.reject') }}</el-button></template>
              <el-button v-if="row.status === 'active'" link type="primary" size="small" @click="act('ep_bypass', row, 'restore', { note: '' })">{{ $t('mesErrorproof.restore') }}</el-button>
              <el-button link size="small" @click="router.push('/e/ep_bypass?id=' + row.id)">{{ $t('common.details') }}</el-button>
            </template></el-table-column>
          </el-table>
        </HmCard>
      </el-tab-pane>
    </el-tabs>
    <el-dialog v-model="bp.open" :title="$t('mesErrorproof.bypassReq') + ' · ' + (bp.dev?.code || '')" width="min(560px, 96vw)" data-test="ep-bypass-dlg">
      <el-form label-width="120px">
        <el-form-item :label="$t('common.reason')" required><el-input v-model="bp.reason" type="textarea" :rows="2" /></el-form-item>
        <el-form-item :label="$t('mesErrorproof.altControl')" required><el-input v-model="bp.alt" type="textarea" :rows="3" /></el-form-item>
        <el-form-item :label="$t('mesErrorproof.window')"><el-date-picker v-model="bp.rng" type="datetimerange" value-format="YYYY-MM-DD HH:mm:ss" style="width:100%" /></el-form-item>
        <el-form-item :label="$t('mesErrorproof.dailyVerify')"><el-switch v-model="bp.daily" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="bp.open = false">{{ $t('common.cancel') }}</el-button><el-button type="primary" :disabled="!bp.reason || !bp.alt" data-test="ep-bypass-ok" @click="saveBypass">{{ $t('common.save') }}</el-button></template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage, ElMessageBox } from 'element-plus';
import { onMounted, reactive, ref } from 'vue';
import { useRouter } from 'vue-router';
import { ent, get, post } from '../api';

const router = useRouter();
const d = ref<any>(null), tab = ref('devices');
const bp = reactive<any>({ open: false, dev: null, reason: '', alt: '', rng: null, daily: true });
const E = (e: string, f: string, v: any) => ent(e)?.fields.find((x: any) => x.name === f)?.enum?.[v] ?? v ?? '—';
const TONE: Record<string, string> = { online: 'ok', fault: 'bad', bypass: 'warn', bypass_pending: 'warn', off: 'neutral' };
const BT: Record<string, string> = { pending: 'warn', active: 'warn', rejected: 'neutral', restored: 'ok', expired: 'bad' };
async function load() { d.value = await get('/api/mes/ep/overview'); }
async function act(e: string, row: any, a: string, body: any = {}) { const r = await post(`/api/e/${e}/${row.id}/do/${a}`, body); ElMessage.success(r.msg); load(); }
async function verify(row: any) {
  const ok = await ElMessageBox.confirm($t('mesErrorproof.verifyAsk', [row.code]), $t('mesErrorproof.verify'), { confirmButtonText: $t('mesErrorproof.passed'), cancelButtonText: $t('mesErrorproof.failed'), distinguishCancelAndClose: true, type: 'info' })
    .then(() => 'ok').catch((a) => (a === 'cancel' ? 'ng' : null));
  if (ok) await act('ep_device', row, 'verify', { result: ok, note: '' });
}
async function fail(row: any) { const note = (await ElMessageBox.prompt($t('mesErrorproof.failDesc'), row.code)).value; await act('ep_device', row, 'fail', { note }); }
function newBypass(row: any) { Object.assign(bp, { open: true, dev: row, reason: '', alt: '', rng: null, daily: true }); }
async function saveBypass() {
  await post('/api/e/ep_bypass', { device: bp.dev.id, reason: bp.reason, alt_control: bp.alt, start: bp.rng?.[0], end: bp.rng?.[1], daily_verify: bp.daily });
  ElMessage.success($t('mesErrorproof.bypassSubmitted')); bp.open = false; tab.value = 'bypass'; load();
}
onMounted(load);
</script>

<style scoped>
.mt { margin-top: var(--hm-gap); } .due { color: var(--hm-idle-ink); font-weight: 600; }
</style>
