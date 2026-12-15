<template>
  <div class="page" data-test="iot-linkage">
    <HmPageHead :title="$t('iotNav.linkage')" :sub="$t('iot.lkSub')">
      <el-button type="primary" data-test="iot-lk-new" @click="openEdit(null)"><el-icon><Plus /></el-icon>{{ $t('iot.newRule') }}</el-button>
      <el-button @click="router.push('/eam/rules')">{{ $t('iot.allRules') }}</el-button>
    </HmPageHead>
    <div class="rules">
      <div v-for="r in data?.items || []" :key="r.id" class="rc" :class="{ off: r.status !== 'active' }" :data-test="`iot-lk-${r.code}`">
        <div class="rh"><b>{{ r.name }}</b><HmTag :tone="r.status === 'active' ? 'ok' : 'neutral'">{{ enumLab('eval_rule', 'status', r.status) }}</HmTag></div>
        <div class="flow">
          <span class="step when"><el-icon><Aim /></el-icon>{{ whenText(r) }}</span>
          <span v-if="r.conds.length && r.trigger !== 'point'" class="step if"><el-icon><Filter /></el-icon>{{ r.summary }}</span>
          <span class="step then"><el-icon><Promotion /></el-icon>{{ thenText(r) }}</span>
        </div>
        <div class="small t3">{{ r.code }} · {{ targetText(r) }} · {{ $t('iot.firesN', [r.fire_count || 0]) }}{{ r.last_fire ? ' · ' + short(r.last_fire) : '' }}</div>
        <div class="ops">
          <el-button v-if="r.status !== 'active'" size="small" type="primary" plain :data-test="`iot-lk-on-${r.code}`" @click="act(r, 'activate')">{{ $t('iot.enable') }}</el-button>
          <el-button v-else size="small" :data-test="`iot-lk-off-${r.code}`" @click="act(r, 'disable')">{{ $t('iot.disable') }}</el-button>
          <el-button size="small" @click="openEdit(r)">{{ $t('iot.edit') }}</el-button>
          <el-button size="small" :data-test="`iot-lk-run-${r.code}`" @click="run(r)">{{ $t('iot.runOnce') }}</el-button>
          <el-button v-if="r.trigger === 'point'" size="small" link @click="test(r)">{{ $t('iot.test') }}</el-button>
        </div>
      </div>
      <HmEmpty v-if="data && !data.items.length" :title="$t('iot.noRules')" />
    </div>
    <HmCard :title="$t('iot.recentFires')" flush class="mt">
      <el-table :data="data?.fires || []" size="small" max-height="320" data-test="iot-lk-fires">
        <el-table-column :label="$t('iot.time')" width="120"><template #default="{ row }">{{ short(row.t) }}</template></el-table-column>
        <el-table-column :label="$t('iot.rule')" min-width="170"><template #default="{ row }">{{ row.rule__label }}</template></el-table-column>
        <el-table-column :label="$t('iot.device')" width="150"><template #default="{ row }">{{ row.thing_device__label || row.equipment__label || '—' }}</template></el-table-column>
        <el-table-column prop="detail" :label="$t('iot.detail')" min-width="240" show-overflow-tooltip />
        <el-table-column :label="$t('iot.results')" width="220"><template #default="{ row }">
          <HmTag v-if="row.alarm" tone="warn">{{ $t('iot.rAlarm') }}</HmTag> <HmTag v-if="row.command" tone="primary">{{ $t('iot.rCmd') }}</HmTag>
          <HmTag v-if="row.andon" tone="bad">{{ $t('iot.rAndon') }}</HmTag> <HmTag v-if="row.repair_order" tone="amber">{{ $t('iot.rRepair') }}</HmTag></template></el-table-column>
        <el-table-column :label="$t('iot.cleared')" width="110"><template #default="{ row }">{{ row.cleared_at ? short(row.cleared_at) : '—' }}</template></el-table-column>
      </el-table>
    </HmCard>

    <el-dialog v-model="show" :title="f.id ? $t('iot.editRule') : $t('iot.newRule')" width="760px" top="5vh" data-test="iot-lk-dlg">
      <el-form label-width="110px" size="small">
        <el-form-item :label="$t('iot.ruleName')"><el-input v-model="f.name" data-test="iot-lk-name" /></el-form-item>
        <div class="sec">{{ $t('iot.secWhen') }}</div>
        <el-form-item :label="$t('iot.trigger')"><el-radio-group v-model="f.trigger" data-test="iot-lk-trigger">
          <el-radio-button v-for="o in enumOpts('eval_rule', 'trigger')" :key="o.value" :value="o.value">{{ o.label }}</el-radio-button></el-radio-group></el-form-item>
        <el-form-item :label="$t('iot.target')">
          <el-select v-model="f.thing_product" clearable :placeholder="$t('iot.product')" class="third" data-test="iot-lk-product" @change="loadTsl">
            <el-option v-for="x in products" :key="x.id" :label="x.name" :value="x.id" /></el-select>
          <el-select v-model="f.thing_device" clearable filterable :placeholder="$t('iot.device')" class="third" data-test="iot-lk-device" @change="loadTsl">
            <el-option v-for="d in devices.filter((x: any) => !f.thing_product || x.product === f.thing_product)" :key="d.id" :label="`${d.code} ${d.name}`" :value="d.id" /></el-select>
          <el-select v-model="f.thing_group" clearable :placeholder="$t('iot.group')" class="third">
            <el-option v-for="g in groups" :key="g.id" :label="g.name" :value="g.id" /></el-select>
        </el-form-item>
        <el-form-item v-if="f.trigger === 'event'" :label="$t('iot.event')"><el-select v-model="f.event_ident" clearable filterable allow-create :placeholder="$t('iot.anyEvent')" style="width: 260px">
          <el-option v-for="e in tsl.events" :key="e.id" :label="`${e.name} (${e.id})`" :value="e.id" /></el-select></el-form-item>
        <template v-if="f.trigger === 'schedule'">
          <el-form-item :label="$t('iot.atTimes')"><el-input v-model="f.at_times" placeholder="08:00, 20:00" style="width: 200px" />
            <span class="small t3 ml">{{ $t('iot.orEvery') }}</span><el-input-number v-model="f.every_min" :min="0" :max="1440" controls-position="right" style="width: 120px" />
            <span class="small t3 ml">{{ $t('iot.minutes') }}</span></el-form-item>
          <el-form-item :label="$t('iot.weekdays')"><el-input v-model="f.weekdays" placeholder="1-5" style="width: 120px" /><span class="small t3 ml">{{ $t('iot.weekdaysHelp') }}</span></el-form-item>
        </template>
        <div class="sec">{{ f.trigger === 'point' ? $t('iot.secIf') : $t('iot.secIfOpt') }}</div>
        <div v-for="(cd, i) in f.conds" :key="i" class="cond">
          <el-select v-model="cd.point" filterable allow-create :placeholder="$t('iot.property')" style="width: 190px" :data-test="`iot-lk-cond-point-${i}`">
            <el-option v-for="p in tsl.properties" :key="p.id" :label="`${p.name} (${p.id})`" :value="p.id" /></el-select>
          <el-select v-model="cd.agg" style="width: 110px"><el-option v-for="o in enumOpts('eval_cond', 'agg')" :key="o.value" :label="o.label" :value="o.value" /></el-select>
          <el-select v-model="cd.op" style="width: 110px" :data-test="`iot-lk-cond-op-${i}`"><el-option v-for="o in enumOpts('eval_cond', 'op')" :key="o.value" :label="o.label" :value="o.value" /></el-select>
          <el-input-number v-model="cd.v1" controls-position="right" style="width: 110px" :data-test="`iot-lk-cond-v1-${i}`" />
          <el-input-number v-if="cd.op === 'between' || cd.op === 'outside'" v-model="cd.v2" controls-position="right" style="width: 110px" />
          <el-button link type="danger" @click="f.conds.splice(i, 1)"><el-icon><Delete /></el-icon></el-button>
        </div>
        <el-button size="small" class="addc" data-test="iot-lk-add-cond" @click="f.conds.push({ point: '', agg: 'last', op: 'gt', v1: 0 })"><el-icon><Plus /></el-icon>{{ $t('iot.addCond') }}</el-button>
        <el-form-item v-if="f.trigger === 'point'" :label="$t('iot.durationCool')"><el-input-number v-model="f.duration_s" :min="0" controls-position="right" style="width: 110px" />
          <span class="small t3 ml">s · </span><el-input-number v-model="f.cooldown_min" :min="0" controls-position="right" style="width: 110px" /><span class="small t3 ml">min</span></el-form-item>
        <el-form-item v-else :label="$t('iot.cooldown')"><el-input-number v-model="f.cooldown_min" :min="0" controls-position="right" style="width: 110px" /><span class="small t3 ml">min</span></el-form-item>
        <div class="sec">{{ $t('iot.secThen') }}</div>
        <el-form-item :label="$t('iot.alarmAction')">
          <el-select v-model="f.action" style="width: 200px" data-test="iot-lk-action"><el-option v-for="o in enumOpts('eval_rule', 'action')" :key="o.value" :label="o.label" :value="o.value" /></el-select>
          <el-select v-model="f.level" style="width: 110px" class="ml"><el-option v-for="o in enumOpts('eval_rule', 'level')" :key="o.value" :label="o.label" :value="o.value" /></el-select>
          <el-input v-model="f.notify_role" :placeholder="$t('iot.notifyRole')" style="width: 120px" class="ml" /></el-form-item>
        <el-form-item :label="$t('iot.alsoDo')"><el-checkbox v-model="f.do_andon" data-test="iot-lk-andon">{{ $t('iot.doAndon') }}</el-checkbox><el-checkbox v-model="f.do_repair">{{ $t('iot.doRepair') }}</el-checkbox>
          <el-select v-model="f.channel" clearable :placeholder="$t('iot.channelMsg')" style="width: 200px" class="ml"><el-option v-for="ch in data?.channels || []" :key="ch.id" :label="ch.name" :value="ch.id" /></el-select></el-form-item>
        <el-form-item :label="$t('iot.sendCmd')">
          <el-select v-model="f.cmd_device" clearable filterable :placeholder="$t('iot.cmdTargetSame')" style="width: 200px" @change="loadCmdTsl">
            <el-option v-for="d in devices" :key="d.id" :label="`${d.code} ${d.name}`" :value="d.id" /></el-select>
          <el-select v-model="f.cmd_ident" clearable filterable :placeholder="$t('iot.cmdIdent')" style="width: 180px" class="ml" data-test="iot-lk-cmd">
            <el-option v-for="x in cmdChoices" :key="x.id" :label="`${x.name} (${x.id})`" :value="x.id" /></el-select>
          <el-input v-model="f.cmd_value" :placeholder="$t('iot.cmdValuePh')" style="width: 160px" class="ml" data-test="iot-lk-cmd-value" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="show = false">{{ $t('iot.cancel') }}</el-button>
        <el-button type="primary" :disabled="!f.name" data-test="iot-lk-save" @click="save">{{ $t('iot.save') }}</el-button></template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
// Scene linkage (/iot/linkage) = alert rules (eval_rule) with IoT targets: when (point conditions / device event / online / offline / schedule) →
// optional conditions → then (alarm / notify / message channel / andon / repair order / command). Same engine as the equipment alert rules (/eam/rules).
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { ElMessage } from 'element-plus';
import { $t } from '../i18n';
import { get, post, put } from '../api';
import { enumLab, enumOpts, short } from '../iot/common';

const router = useRouter();
const data = ref<any>(null), products = ref<any[]>([]), devices = ref<any[]>([]), groups = ref<any[]>([]);
async function load() { data.value = await get('/api/iot/linkage'); }
onMounted(async () => {
  load();
  const r = await get('/api/iot/devices', true); products.value = r.products; devices.value = r.items; groups.value = r.groups;
});
const devName = (id: any) => (devices.value.find((d) => d.id === id) || {}).code || `#${id}`;
const prodName = (id: any) => (products.value.find((d) => d.id === id) || {}).name || `#${id}`;
function targetText(r: any) {
  return [r.thing_product ? prodName(r.thing_product) : '', r.thing_device ? devName(r.thing_device) : '', r.thing_group__label || ''].filter(Boolean).join(' / ')
    || r.equipment__label || r.template__label || $t('iot.allEquip');
}
function whenText(r: any) {
  if (r.trigger === 'event') return $t('iot.whenEvent', [r.event_ident || $t('iot.anyEvent')]);
  if (r.trigger === 'schedule') return r.every_min ? $t('iot.whenEvery', [r.every_min]) : $t('iot.whenAt', [r.at_times || '', r.weekdays || $t('iot.everyDay')]);
  if (r.trigger === 'online' || r.trigger === 'offline') return enumLab('eval_rule', 'trigger', r.trigger);
  return r.summary || enumLab('eval_rule', 'trigger', 'point');
}
function thenText(r: any) {
  const a = [r.action !== 'none' ? enumLab('eval_rule', 'action', r.action) : ''];
  if (r.do_andon) a.push($t('iot.doAndon'));
  if (r.do_repair) a.push($t('iot.doRepair'));
  if (r.channel) a.push(r.channel__label || $t('iot.channelMsg'));
  if (r.cmd_ident) a.push($t('iot.thenCmd', [r.cmd_ident, r.cmd_value ?? '']));
  return a.filter(Boolean).join(' + ') || '—';
}
async function act(r: any, a: string) { const x = await post(`/api/e/eval_rule/${r.id}/do/${a}`, {}); if (x.msg) ElMessage.success(x.msg); load(); }
async function run(r: any) { const x = await post(`/api/iot/linkage/${r.id}/run`, {}); (x.fired ? ElMessage.success : ElMessage.warning)(x.msg); load(); }
async function test(r: any) { const x = await post(`/api/e/eval_rule/${r.id}/do/test`, {}); ElMessage.info(x.msg); }

// editor
const show = ref(false), f = ref<any>({ conds: [] }), tsl = ref<any>({ properties: [], services: [], events: [] }), cmdTsl = ref<any>(null);
const cmdChoices = computed(() => {
  const t = cmdTsl.value || tsl.value;
  return [...(t.properties || []).filter((p: any) => p.access === 'rw'), ...(t.services || [])];
});
async function tslOf(devId: any, prodId: any) {
  const pid = prodId || (devices.value.find((d) => d.id === devId) || {}).product;
  if (!pid) return { properties: [], services: [], events: [] };
  return (await get(`/api/iot/products/${pid}`, true)).tsl;
}
async function loadTsl() { tsl.value = await tslOf(f.value.thing_device, f.value.thing_product); }
async function loadCmdTsl() { cmdTsl.value = f.value.cmd_device ? await tslOf(f.value.cmd_device, null) : null; }
function openEdit(r: any) {
  f.value = r ? { ...r, conds: (r.conds || []).map((c: any) => ({ ...c })) }
    : { name: '', trigger: 'point', level: 'warn', action: 'alarm', notify_role: 'maint', cooldown_min: 10, duration_s: 0, conds: [{ point: '', agg: 'last', op: 'gt', v1: 0 }] };
  show.value = true; loadTsl(); loadCmdTsl();
}
async function save() {
  const b: any = { ...f.value };
  for (const k of ['thing_product', 'thing_device', 'thing_group', 'channel', 'cmd_device']) if (!b[k]) b[k] = null;
  const r = b.id ? await put(`/api/iot/linkage/${b.id}`, b) : await post('/api/iot/linkage', b);
  ElMessage.success(r.msg); show.value = false; load();
}
</script>

<style scoped>
.rules { display: grid; grid-template-columns: repeat(auto-fill, minmax(380px, 1fr)); gap: 12px; }
.rc { border: 1px solid var(--hm-border); border-radius: var(--hm-r-md); padding: 12px; background: var(--hm-surface); display: flex; flex-direction: column; gap: 8px; }
.rc.off { opacity: .75; }
.rh { display: flex; justify-content: space-between; gap: 8px; align-items: center; }
.flow { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.step { display: inline-flex; align-items: center; gap: 4px; padding: 3px 8px; border-radius: 12px; font-size: 12px; }
.when { background: var(--hm-primary-soft); color: var(--hm-primary); }
.if { background: var(--hm-surface-3); color: var(--hm-text-2); }
.then { background: var(--hm-run-soft); color: var(--hm-run-ink); }
.ops { display: flex; gap: 4px; flex-wrap: wrap; }
.sec { font-weight: 600; margin: 12px 0 6px; color: var(--hm-text-2); border-bottom: 1px solid var(--hm-border); padding-bottom: 4px; }
.cond { display: flex; gap: 6px; align-items: center; margin: 0 0 6px 110px; }
.addc { margin: 0 0 10px 110px; }
.third { width: 32%; margin-right: 1%; }
.ml { margin-left: 6px; }
</style>
