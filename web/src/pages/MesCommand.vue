<template>
  <div class="page cm">
    <HmPageHead :title="$t('mesCommand.title')" :sub="$t('mesCommand.sub')">
      <template #meta><span class="muted hm-num">{{ (d?.now || '').slice(11, 16) }}</span></template>
    </HmPageHead>
    <div v-if="d" class="grid g6 kp">
      <HmKpi :label="$t('mesCommand.sentNotAccepted')" :value="d.counts.sent" :status="d.counts.sent ? 'warn' : ''" />
      <HmKpi :label="$t('mesCommand.toSend')" :value="d.counts.pending" />
      <HmKpi :label="$t('mesCommand.p0')" :value="d.counts.p0" :status="d.counts.p0 ? 'bad' : ''" />
      <HmKpi :label="$t('mesCommand.p1')" :value="d.counts.p1" :status="d.counts.p1 ? 'warn' : ''" />
      <HmKpi :label="$t('mesCommand.dailyToReview')" :value="d.counts.daily" />
      <HmKpi :label="$t('mesCommand.checksFailed')" :value="d.counts.checks_failed" :status="d.counts.checks_failed ? 'warn' : ''" />
    </div>
    <el-tabs v-model="tab" class="mt" data-test="cm-tabs">
      <el-tab-pane :label="$t('mesCommand.center')" name="center">
        <div class="bar">
          <el-button data-test="cm-urge" @click="urgeAll">{{ $t('mesCommand.urgeAll') }}</el-button>
          <el-button type="primary" plain data-test="cm-send" @click="sendPending">{{ $t('mesCommand.sendPending') }}</el-button>
          <el-button @click="router.push('/mes/collab')">{{ $t('nav.mesCollab') }}</el-button>
          <el-button @click="router.push('/mes/precheck?tab=batch')">{{ $t('mesCommand.batchCheck', [d?.counts.checks_failed || 0]) }}</el-button>
          <el-button @click="router.push('/labor/daily')">{{ $t('mesCommand.batchReview', [d?.counts.daily || 0]) }}</el-button>
          <el-button @click="router.push('/quality/fai')">{{ $t('mesCommand.faiCenter', [d?.counts.fai || 0]) }}</el-button>
        </div>
        <div class="two">
          <HmCard :title="$t('mesCommand.running')" flush>
            <el-table :data="d?.stations || []" size="small" data-test="cm-stations">
              <el-table-column prop="wo" :label="$t('common.workOrder')" width="130" /><el-table-column prop="station" :label="$t('common.workstation')" width="110" />
              <el-table-column prop="process" :label="$t('common.operation')" /><el-table-column prop="good" :label="$t('common.good')" width="70" align="right" />
              <el-table-column prop="ng" :label="$t('common.defective')" width="60" align="right" />
              <el-table-column :label="$t('mesCommand.yield')" width="70" align="right"><template #default="{ row }">{{ row.yield ?? '—' }}</template></el-table-column>
              <el-table-column label="" width="110"><template #default="{ row }">
                <el-button v-if="!row.paused" link size="small" @click="station(row, 'pause')">{{ $t('mesCommand.pauseStation') }}</el-button>
                <el-button v-else link type="primary" size="small" @click="station(row, 'resume')">{{ $t('mesCommand.resumeStation') }}</el-button>
              </template></el-table-column>
            </el-table>
          </HmCard>
          <HmCard :title="$t('mesCommand.suggestions')">
            <div v-for="(s, i) in d?.suggestions || []" :key="i" class="sg" :class="'l-' + s.level" data-test="cm-sugg">
              <div><HmTag :tone="s.level === 'p0' ? 'bad' : 'warn'">{{ s.level.toUpperCase() }}</HmTag> <span class="muted">{{ $t('mesCommand.confidence', [s.conf]) }}</span></div>
              <div>{{ s.text }}</div>
              <div class="sa">
                <el-button v-if="s.kind === 'andon'" size="small" @click="urge({ andon: s.id })">{{ $t('mesCommand.escalate') }}</el-button>
                <el-button v-if="s.kind === 'reassign'" size="small" type="primary" plain @click="reassign(s)">{{ $t('mesCommand.reassign') }}</el-button>
                <el-button v-if="s.kind === 'pause'" size="small" @click="router.push('/e/op_pause?id=' + s.id)">{{ $t('common.view') }}</el-button>
                <el-button v-if="s.kind === 'check'" size="small" @click="router.push('/e/start_check?id=' + s.id)">{{ $t('common.view') }}</el-button>
              </div>
            </div>
            <HmEmpty v-if="!d?.suggestions?.length" compact :title="$t('mesCommand.noSuggestions')" />
          </HmCard>
        </div>
      </el-tab-pane>
      <el-tab-pane :label="$t('mesCommand.inbox', [d?.counts.unread || 0])" name="inbox">
        <div class="bar"><el-button @click="markRead">{{ $t('mesCommand.markAllRead') }}</el-button></div>
        <div v-for="m in d?.inbox || []" :key="m.id" class="msg" :class="['l-' + m.level, { read: m.read, done: m.status === 'done' }]" data-test="cm-msg">
          <div class="mh"><HmTag :tone="m.level === 'p0' ? 'bad' : m.level === 'p1' ? 'warn' : 'neutral'">{{ m.kind === 'andon' ? $t('common.andon') : KIND[m.kind] || m.kind }}</HmTag>
            <b>{{ m.title }}</b><span class="muted">{{ m.station }} · {{ m.from }} · {{ (m.time || '').slice(5, 16) }}</span><span class="grow" /><HmTag :tone="m.status === 'done' ? 'ok' : 'neutral'">{{ MST[m.status] }}</HmTag></div>
          <div v-if="m.content && m.content !== m.title" class="mc">{{ m.content }}</div>
          <div v-if="m.reply" class="rp">↳ {{ m.reply }}</div>
          <div v-if="m.status !== 'done'" class="sa">
            <template v-if="m.kind === 'andon'"><el-button size="small" @click="router.push('/e/andon?id=' + m.andon)">{{ $t('mesCommand.respond') }}</el-button>
              <el-button size="small" @click="urge({ andon: m.andon })">{{ $t('mesCommand.escalate') }}</el-button></template>
            <template v-else>
              <el-button v-for="q in QUICK" :key="q" size="small" @click="reply(m, q)">{{ q }}</el-button>
              <el-button size="small" type="primary" plain data-test="cm-reply" @click="reply(m)">{{ $t('mesCommand.reply') }}</el-button>
              <el-button size="small" @click="assign(m)">{{ $t('mesCommand.transfer') }}</el-button>
            </template>
          </div>
        </div>
        <HmEmpty v-if="!d?.inbox?.length" compact :title="$t('mesCommand.inboxEmpty')" />
      </el-tab-pane>
      <el-tab-pane :label="$t('mesCommand.handover')" name="handover">
        <HmCard flush>
          <el-table :data="d?.handover_items || []" size="small" data-test="cm-items">
            <el-table-column prop="workstation" :label="$t('common.workstation')" width="140" />
            <el-table-column :label="$t('common.type')" width="100"><template #default="{ row }">{{ E('handover_item', 'kind', row.kind) }}</template></el-table-column>
            <el-table-column prop="content" :label="$t('mesCommand.item')" min-width="200" />
            <el-table-column prop="raised_by__label" :label="$t('mesCommand.raisedBy')" width="100" />
            <el-table-column :label="$t('mesCommand.raisedAt')" width="110"><template #default="{ row }">{{ (row.raised_at || '').slice(5, 16) }}</template></el-table-column>
            <el-table-column :label="$t('mesCommand.due')" width="110"><template #default="{ row }">{{ (row.due || '').slice(5, 16) }}</template></el-table-column>
            <el-table-column prop="owner__label" :label="$t('mesCommand.owner')" width="100" />
            <el-table-column :label="$t('common.status')" width="80"><template #default="{ row }">{{ E('handover_item', 'status', row.status) }}</template></el-table-column>
            <el-table-column label="" width="150"><template #default="{ row }">
              <el-button link size="small" @click="urge({ item: row.id })">{{ $t('mesCommand.urge') }}</el-button>
              <el-button link size="small" @click="assignItem(row)">{{ $t('mesCommand.assign') }}</el-button>
              <el-button link type="primary" size="small" @click="router.push('/e/shift_handover?id=' + row.handover)">{{ $t('common.view') }}</el-button>
            </template></el-table-column>
          </el-table>
        </HmCard>
        <HmCard v-if="d?.handovers?.length" :title="$t('mesCommand.missedOrWaiting')" flush class="mt">
          <el-table :data="d.handovers" size="small"><el-table-column prop="code" :label="$t('mesCommand.handoverNo')" width="140" /><el-table-column prop="workstations" :label="$t('common.workstation')" />
            <el-table-column prop="day" :label="$t('common.date')" width="110" /><el-table-column prop="shift__label" :label="$t('common.shift')" width="100" />
            <el-table-column :label="$t('common.status')" width="100"><template #default="{ row }"><HmTag :tone="row.status === 'missed' ? 'bad' : 'warn'">{{ E('shift_handover', 'status', row.status) }}</HmTag></template></el-table-column>
            <el-table-column label="" width="160"><template #default="{ row }"><el-button link type="primary" size="small" @click="router.push('/e/shift_handover?id=' + row.id)">{{ $t('mesCommand.fillIn') }}</el-button></template></el-table-column>
          </el-table>
        </HmCard>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage, ElMessageBox } from 'element-plus';
import { onMounted, onUnmounted, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { ent, get, post } from '../api';

const route = useRoute(), router = useRouter();
const tab = ref(String(route.query.tab || 'center')), d = ref<any>(null), emps = ref<any[]>([]);
const KIND: Record<string, string> = { text: $t('mesCommand.kText'), video: $t('mesCommand.kVideo'), system: $t('mesCommand.kSystem') };
const MST: Record<string, string> = { new: $t('mesCommand.sNew'), doing: $t('mesCommand.sDoing'), done: $t('mesCommand.sDone'), auto: $t('mesCommand.sAuto') };
const QUICK = [$t('mesCommand.q1'), $t('mesCommand.q2'), $t('mesCommand.q3')];
const E = (e: string, f: string, v: any) => ent(e)?.fields.find((x: any) => x.name === f)?.enum?.[v] ?? v ?? '—';
let timer = 0;

async function load() { d.value = await get('/api/mes/command', true).catch(() => d.value); }
async function station(row: any, action: string) { const r = await post('/api/mes/command/station', { wo_op: row.wo_op, action }); ElMessage.success(r.msg || $t('common.completed')); load(); }
async function urge(body: any) { const r = await post('/api/mes/command/urge', body); ElMessage.success(r.msg); load(); }
async function urgeAll() { await urge({}); }
async function sendPending() { const r = await post('/api/mes/command/send_pending', {}); ElMessage.success(r.msg); load(); }
async function reply(m: any, text?: string) {
  const t = text || (await ElMessageBox.prompt($t('mesCommand.reply'), m.title)).value;
  if (!t) return;
  await post(`/api/mes/inbox/${m.id}/reply`, { text: t }); ElMessage.success($t('common.completed')); load();
}
async function assign(m: any) {
  const to = (await ElMessageBox.prompt($t('mesCommand.transferTo'), m.title, { inputPlaceholder: 'maint / qc / leader / username' })).value;
  if (to) { await post(`/api/mes/inbox/${m.id}/assign`, { to }); load(); }
}
async function markRead() { await post('/api/mes/inbox/read', {}); load(); }
async function assignItem(row: any) {
  const v = (await ElMessageBox.prompt($t('mesCommand.ownerCode'), row.content)).value;
  const e = emps.value.find((x) => x.code === v || x.name === v);
  if (!e) { ElMessage.warning($t('mesCommand.noSuchEmployee')); return; }
  await post(`/api/mes/handover_item/${row.id}/assign`, { owner: e.id }); load();
}
async function reassign(s: any) { const r = await post(`/api/e/wo_op/${s.id}/do/send`, { assignee: s.employee }); ElMessage.success(r.msg); load(); }
onMounted(async () => { emps.value = (await get('/api/station/options')).employees; load(); timer = window.setInterval(load, 20000); });
onUnmounted(() => clearInterval(timer));
</script>

<style scoped>
.mt { margin-top: var(--hm-gap); } .kp { margin-top: 4px; }
.g6 { grid-template-columns: repeat(6, minmax(0, 1fr)); } @media (max-width: 1000px) { .g6 { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
.bar { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 10px; }
.two { display: grid; grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr); gap: 12px; } @media (max-width: 1000px) { .two { grid-template-columns: 1fr; } }
.sg { border-left: 3px solid var(--hm-idle); padding: 6px 10px; margin-bottom: 8px; background: var(--hm-surface-2); border-radius: var(--hm-r-sm); }
.sg.l-p0 { border-color: var(--hm-fault); } .sa { margin-top: 6px; display: flex; gap: 6px; flex-wrap: wrap; }
.msg { border: 1px solid var(--hm-border); border-radius: var(--hm-r-md); padding: 8px 12px; margin-bottom: 8px; background: var(--hm-surface); }
.msg.l-p0 { border-left: 4px solid var(--hm-fault); } .msg.l-p1 { border-left: 4px solid var(--hm-idle); } .msg.read { opacity: .85; } .msg.done { opacity: .6; }
.mh { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; } .mc { margin-top: 4px; color: var(--hm-text-2); } .rp { margin-top: 4px; color: var(--hm-run-ink); }
.grow { flex: 1; } .muted { color: var(--hm-text-3); }
</style>
