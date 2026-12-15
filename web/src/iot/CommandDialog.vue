<template>
  <el-dialog :model-value="modelValue" :title="kind === 'set' ? $t('iot.cmdSetTitle', [def?.name || '']) : $t('iot.cmdInvokeTitle', [def?.name || ''])" width="520px"
             data-test="iot-cmd-dlg" @update:model-value="close">
    <div class="small t3 mb">{{ device?.code }} · {{ device?.name }}</div>
    <el-form v-if="!pv && !sent" label-width="110px" size="small">
      <template v-if="kind === 'set'">
        <el-form-item :label="$t('iot.newValue')">
          <ValueInput v-model="val" :p="def" data-test="iot-cmd-value" />
          <span v-if="current !== undefined" class="small t3 ml">{{ $t('iot.currentIs', [show(def, current)]) }}</span>
        </el-form-item>
      </template>
      <template v-else>
        <el-form-item v-for="p in def?.input || []" :key="p.id" :label="p.name + (p.required ? ' *' : '')">
          <ValueInput v-model="args[p.id]" :p="p" />
        </el-form-item>
        <p v-if="!(def?.input || []).length" class="small t3">{{ $t('iot.noInputs') }}</p>
      </template>
    </el-form>
    <!-- step 2: confirmation -->
    <div v-if="pv && !sent" class="pv" data-test="iot-cmd-preview">
      <el-alert v-if="pv.danger" type="error" :closable="false" show-icon :title="$t('iot.dangerTip')" class="mb" />
      <el-alert v-if="pv.offline" type="warning" :closable="false" show-icon :title="$t('iot.offlineTip')" class="mb" />
      <dl>
        <dt>{{ $t('iot.cmdContent') }}</dt><dd><b>{{ pv.summary }}</b></dd>
        <dt>{{ $t('iot.device') }}</dt><dd>{{ pv.device.code }} {{ pv.device.name }} · {{ pv.product }}</dd>
        <dt>{{ $t('iot.channel') }}</dt><dd>{{ enumLab('thing_cmd', 'channel', pv.channel) }} <span class="hm-mono small t3">{{ pv.target }}</span></dd>
        <dt>{{ $t('iot.authBy') }}</dt><dd>{{ pv.via === 'grant' ? $t('iot.byGrant') : $t('iot.byPerm') }}</dd>
      </dl>
      <p class="small t3">{{ $t('iot.confirmTip', [pv.expires_s]) }}</p>
    </div>
    <div v-if="sent" class="pv" data-test="iot-cmd-result">
      <div class="row"><HmTag :tone="CMD_TONE[sent.status] || 'neutral'" data-test="iot-cmd-status">{{ enumLab('thing_cmd', 'status', sent.status) }}</HmTag>
        <span class="hm-mono">{{ sent.code }}</span><span>{{ sent.summary }}</span></div>
      <p v-if="sent.error" class="err small">{{ sent.error }}</p>
      <p v-if="sent.result" class="small t3 hm-mono">{{ JSON.stringify(sent.result) }}</p>
    </div>
    <template #footer>
      <el-button @click="close(false)">{{ sent ? $t('iot.close') : $t('iot.cancel') }}</el-button>
      <el-button v-if="pv && !sent" @click="pv = null">{{ $t('iot.back') }}</el-button>
      <el-button v-if="!pv && !sent" type="primary" :loading="busy" data-test="iot-cmd-preview-btn" @click="prepare">{{ $t('iot.preview') }}</el-button>
      <el-button v-if="pv && !sent" :type="pv.danger ? 'danger' : 'primary'" :loading="busy" data-test="iot-cmd-confirm" @click="confirm">{{ $t('iot.confirmSend') }}</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
// Command dialog (two steps): value / service arguments → preview (POST /api/iot/commands/prepare: summary, channel, target, who authorises it) →
// confirm (POST /api/iot/commands with the confirm token) → the command record, polled until the device acknowledges or it times out.
import { onUnmounted, ref, watch } from 'vue';
import { get, post } from '../api';
import { CMD_TONE, enumLab, show } from './common';
import ValueInput from './ValueInput.vue';

const props = defineProps<{ modelValue: boolean; device: any; kind: 'set' | 'invoke'; def: any; current?: any }>();
const emit = defineEmits(['update:modelValue', 'done']);
const val = ref<any>(null), args = ref<Record<string, any>>({}), pv = ref<any>(null), sent = ref<any>(null), busy = ref(false);
let timer: any = null;
watch(() => props.modelValue, (v) => {
  if (!v) return;
  pv.value = null; sent.value = null; args.value = {};
  val.value = props.current !== undefined && props.current !== null ? props.current : props.def?.type === 'bool' ? true : null;
});
const params = () => (props.kind === 'set' ? { value: val.value } : { ...args.value });
async function prepare() {
  busy.value = true;
  try { pv.value = await post('/api/iot/commands/prepare', { device: props.device.id, kind: props.kind, identifier: props.def.id, params: params() }); }
  finally { busy.value = false; }
}
async function confirm() {
  busy.value = true;
  try {
    const r = await post('/api/iot/commands', { device: props.device.id, kind: props.kind, identifier: props.def.id, params: params(), confirm: pv.value.confirm });
    sent.value = r.cmd;
    emit('done', r.cmd);
    poll(10);
  } finally { busy.value = false; }
}
function poll(n: number) {
  clearTimeout(timer);
  if (!sent.value || n <= 0 || !['pending', 'sent'].includes(sent.value.status)) return;
  timer = setTimeout(async () => {
    try { sent.value = (await get(`/api/iot/commands/${sent.value.code}`, true)).item; emit('done', sent.value); } catch { /* keep the last state */ }
    poll(n - 1);
  }, 1500);
}
function close(v: any) { clearTimeout(timer); emit('update:modelValue', !!v && v !== false ? v : false); }
onUnmounted(() => clearTimeout(timer));
</script>

<style scoped>
.mb { margin-bottom: 10px; }
.ml { margin-left: 8px; }
.pv dl { display: grid; grid-template-columns: 90px 1fr; gap: 6px 10px; margin: 0 0 8px; }
.pv dt { color: var(--hm-text-3); }
.pv dd { margin: 0; }
.row { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.err { color: var(--hm-fault-ink); }
</style>
