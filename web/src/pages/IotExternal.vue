<template>
  <div class="page" data-test="iot-external">
    <HmPageHead :title="$t('iotNav.external')" :sub="$t('iot.extSub')">
      <el-button type="primary" @click="router.push('/e/iot_platform')"><el-icon><Plus /></el-icon>{{ $t('iot.newConnector') }}</el-button>
    </HmPageHead>
    <el-alert type="info" :closable="false" show-icon :title="$t('iot.extTip')" class="mb" />
    <div class="cards">
      <HmCard v-for="p in data?.items || []" :key="p.id" :data-test="`iot-ext-${p.code}`">
        <template #title><b>{{ p.name }}</b></template>
        <template #actions><HmTag tone="primary">{{ data.types[p.ptype] || p.ptype }}</HmTag><HmTag :tone="p.enabled ? 'ok' : 'neutral'">{{ p.enabled ? $t('iot.enabled') : $t('iot.disabled') }}</HmTag></template>
        <div class="small t3">{{ p.code }} · {{ p.base_url || $t('iot.builtinMock') }}</div>
        <div class="small">{{ p.status || '—' }} · {{ $t('iot.lastSyncPoll', [short(p.last_sync), short(p.last_poll)]) }}</div>
        <div class="cnt">
          <span v-for="k in ['iot_product', 'iot_device', 'iot_group', 'iot_alert', 'iot_firmware']" :key="k" class="ck" @click="router.push(`/e/${k}?f_platform=${p.id}`)">
            <b>{{ p.counts[k] }}</b>{{ entLab(k) }}</span>
          <span class="ck"><b>{{ p.counts.mapped }}</b>{{ $t('iot.mappedEquip') }}</span><span class="ck"><b>{{ p.counts.online }}</b>{{ $t('iot.kOnline') }}</span>
        </div>
        <div class="ops">
          <el-button size="small" :data-test="`iot-ext-test-${p.code}`" @click="act(p, 'test')">{{ $t('iot.connTest') }}</el-button>
          <el-button size="small" @click="act(p, 'sync')">{{ $t('iot.sync') }}</el-button>
          <el-button size="small" @click="act(p, 'poll')">{{ $t('iot.poll') }}</el-button>
          <el-button size="small" link @click="router.push(`/e/iot_platform?id=${p.id}`)">{{ $t('iot.edit') }}</el-button>
        </div>
      </HmCard>
    </div>
    <HmEmpty v-if="data && !data.items.length" :title="$t('iot.noConnectors')" :desc="$t('iot.noConnectorsDesc')" />
    <HmCard :title="$t('iot.mirrorTitle')" class="mt">
      <div class="links">
        <el-button v-for="k in MIRROR" :key="k" size="small" @click="router.push(`/e/${k}`)">{{ entLab(k) }}</el-button>
      </div>
      <p class="small t3">{{ $t('iot.mirrorNote') }}</p>
    </HmCard>
  </div>
</template>

<script setup lang="ts">
// External IoT platform integration (/iot/external): connectors to an IoT platform a customer already runs (connector types, one of which is FastBee,
// smartmom/eam_ext/iot.py): connection test, sync (products / thing models / devices / groups / alert settings / firmware mirrored locally), telemetry
// poll into the point table. SmartMOM's own IoT platform does not depend on any of this.
import { onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { ElMessage } from 'element-plus';
import { ent, get, post } from '../api';
import { short } from '../iot/common';

const router = useRouter();
const data = ref<any>(null);
const MIRROR = ['iot_platform', 'iot_category', 'iot_product', 'iot_thing', 'iot_device', 'iot_group', 'iot_alert', 'iot_firmware', 'monitor_binding', 'iot_command_perm', 'iot_command_log'];
const entLab = (k: string) => ent(k)?.label || k;
async function load() { data.value = await get('/api/iot/external'); }
async function act(p: any, a: string) { const r = await post(`/api/e/iot_platform/${p.id}/do/${a}`, {}); ElMessage.success(r.msg || 'OK'); load(); }
onMounted(load);
</script>

<style scoped>
.mb { margin-bottom: 10px; }
.cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(420px, 1fr)); gap: 12px; }
.cnt { display: flex; flex-wrap: wrap; gap: 8px; margin: 8px 0; }
.ck { display: inline-flex; gap: 4px; align-items: baseline; font-size: 12px; padding: 2px 8px; border: 1px solid var(--hm-border); border-radius: 12px; cursor: pointer; }
.ck b { font-size: 14px; }
.ops { display: flex; gap: 4px; flex-wrap: wrap; }
.links { display: flex; flex-wrap: wrap; gap: 6px; }
</style>
