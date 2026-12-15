<template>
  <div class="page" data-test="iot-commands">
    <HmPageHead :title="$t('iotNav.commands')" :sub="$t('iot.cmdSub')">
      <el-button @click="router.push('/e/thing_grant')"><el-icon><Key /></el-icon>{{ $t('iotNav.grants') }}</el-button>
    </HmPageHead>
    <el-alert v-if="data && !data.live_write" type="info" :closable="false" show-icon :title="$t('iot.liveOffTip')" class="mb" />
    <div class="cols">
      <HmCard :title="$t('iot.compose')" class="cmp">
        <el-form label-width="80px" size="small">
          <el-form-item :label="$t('iot.device')">
            <el-select v-model="devId" filterable style="width: 100%" data-test="iot-cmp-device" @change="pickDev">
              <el-option v-for="d in devices" :key="d.id" :label="`${d.code} ${d.name}`" :value="d.id">
                <span>{{ d.code }} {{ d.name }}</span><HmTag :tone="STATE_TONE[d.state] || 'neutral'" class="fr">{{ enumLab('thing_device', 'state', d.state) }}</HmTag></el-option>
            </el-select></el-form-item>
          <el-form-item :label="$t('iot.kind')"><el-radio-group v-model="kind"><el-radio-button value="set">{{ $t('iot.kindSet') }}</el-radio-button>
            <el-radio-button value="invoke">{{ $t('iot.kindInvoke') }}</el-radio-button></el-radio-group></el-form-item>
          <el-form-item :label="kind === 'set' ? $t('iot.property') : $t('iot.service')">
            <el-select v-model="ident" filterable style="width: 100%" :disabled="!dev" data-test="iot-cmp-ident">
              <el-option v-for="x in choices" :key="x.id" :label="`${x.name} (${x.id})`" :value="x.id" /></el-select></el-form-item>
          <el-form-item><el-button type="primary" :disabled="!dev || !def" data-test="iot-cmp-next" @click="showCmd = true">{{ $t('iot.next') }}</el-button></el-form-item>
        </el-form>
        <p class="small t3">{{ $t('iot.composeNote') }}</p>
      </HmCard>
      <HmCard :title="$t('iot.cmdLog')" flush class="log">
        <template #actions>
          <el-segmented v-model="status" size="small" :options="[{ label: $t('iot.all'), value: '' }, ...['sent', 'acked', 'failed', 'timeout'].map((v) => ({ label: enumLab('thing_cmd', 'status', v), value: v }))]" @change="load" />
        </template>
        <CmdTable :rows="data?.items || []" show-device />
      </HmCard>
    </div>
    <CommandDialog v-if="dev" v-model="showCmd" :device="dev" :kind="kind" :def="def" :current="kind === 'set' ? cur : undefined" @done="load" />
  </div>
</template>

<script setup lang="ts">
// Command console (/iot/commands): pick a device and a writable property / a service → the two-step command dialog; command log with status
// (pending / sent / acknowledged / failed / timed out), refreshed every 5 s. Who may send: permission "send device commands" or a command grant.
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { get } from '../api';
import CmdTable from '../iot/CmdTable.vue';
import CommandDialog from '../iot/CommandDialog.vue';
import { STATE_TONE, enumLab } from '../iot/common';

const router = useRouter(), route = useRoute();
const data = ref<any>(null), status = ref(''), devices = ref<any[]>([]), devId = ref<any>(route.query.device ? +route.query.device : null);
const dev = ref<any>(null), tsl = ref<any>(null), kind = ref<'set' | 'invoke'>('set'), ident = ref(''), showCmd = ref(false), rep = ref<any>({});
const choices = computed(() => (kind.value === 'set' ? (tsl.value?.properties || []).filter((p: any) => p.access === 'rw') : tsl.value?.services || []));
const def = computed(() => choices.value.find((x: any) => x.id === ident.value) || null);
const cur = computed(() => (rep.value[ident.value] || {}).v);
watch(kind, () => { ident.value = ''; });
async function pickDev() {
  if (!devId.value) { dev.value = null; return; }
  const r = await get(`/api/iot/devices/${devId.value}`);
  dev.value = r.item; tsl.value = r.tsl; rep.value = Object.fromEntries(r.shadow.map((s: any) => [s.id, { v: s.reported }]));
  ident.value = '';
}
async function load() { data.value = await get('/api/iot/commands?limit=200' + (status.value ? `&status=${status.value}` : ''), true); }
let timer: any = null;
onMounted(async () => {
  load(); timer = setInterval(load, 5000);
  devices.value = (await get('/api/iot/devices')).items;
  if (devId.value) pickDev();
});
onUnmounted(() => clearInterval(timer));
</script>

<style scoped>
.cols { display: grid; grid-template-columns: 340px minmax(0, 1fr); gap: 12px; align-items: start; }
@media (max-width: 1100px) { .cols { grid-template-columns: minmax(0, 1fr); } }
.mb { margin-bottom: 10px; }
.fr { float: right; margin-top: 5px; }
</style>
