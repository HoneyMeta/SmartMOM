<template>
  <div class="page" data-test="iot-overview">
    <HmPageHead :title="$t('iot.ovTitle')" :sub="$t('iot.ovSub')">
      <el-button @click="router.push('/iot/products')"><el-icon><Box /></el-icon>{{ $t('iotNav.products') }}</el-button>
      <el-button @click="router.push('/iot/devices')"><el-icon><Cpu /></el-icon>{{ $t('iotNav.devices') }}</el-button>
      <el-button @click="router.push('/iot/access')"><el-icon><Connection /></el-icon>{{ $t('iotNav.access') }}</el-button>
      <el-button data-test="iot-ov-board" @click="router.push('/board/IOT-OPS')"><el-icon><DataBoard /></el-icon>{{ $t('iot.opsBoard') }}</el-button>
    </HmPageHead>
    <div class="grid g4">
      <HmKpi :label="$t('iot.kDevices')" :value="d?.devices" format="int" :loading="!d" to="/iot/devices" />
      <HmKpi :label="$t('iot.kOnline')" :value="d ? d.by_state.online || 0 : null" format="int" status="ok" :hint="d?.online_rate !== null && d ? $t('iot.rateN', [Math.round((d.online_rate || 0) * 100)]) : ''" :loading="!d" />
      <HmKpi :label="$t('iot.kOffline')" :value="d ? d.by_state.offline || 0 : null" format="int" :status="d?.by_state.offline ? 'bad' : ''" :hint="d ? $t('iot.neverN', [d.by_state.never || 0]) : ''" :loading="!d" />
      <HmKpi :label="$t('iot.kCmd24')" :value="d ? sum(d.commands_24h) : null" format="int" :hint="d ? $t('iot.cmdHint', [d.commands_24h.acked || 0, (d.commands_24h.failed || 0) + (d.commands_24h.timeout || 0)]) : ''" :loading="!d" to="/iot/commands" />
    </div>
    <div class="grid g4 mt-s">
      <HmKpi :label="$t('iot.kOta')" :value="d?.ota_running" format="int" :loading="!d" to="/iot/ota" />
      <HmKpi :label="$t('iot.kRules')" :value="d?.rules.active" format="int" :hint="d ? $t('iot.ofN', [d.rules.total]) : ''" :loading="!d" to="/iot/linkage" />
      <HmKpi :label="$t('iot.kEvents24')" :value="d ? sum(d.events_24h) : null" format="int" :status="d?.events_24h.fault ? 'bad' : ''" :loading="!d" />
      <HmKpi :label="$t('iot.kLink')" :value="d ? (d.link.connected ? $t('iot.connected') : $t('iot.notConnected')) : null" :status="d?.link.connected ? 'ok' : 'warn'"
             :hint="d?.link.url || d?.link.status || ''" :loading="!d" to="/iot/access" />
    </div>

    <HmCard :title="$t('iot.productsTitle')" class="mt">
      <div class="prods">
        <div v-for="p in d?.products || []" :key="p.id" class="pc" :data-test="`iot-ov-prod-${p.code}`" @click="router.push(`/iot/products/${p.id}`)">
          <div class="ph"><b>{{ p.name }}</b><HmTag :tone="PROTO_TONE[p.protocol] || 'neutral'">{{ protoLab(p.protocol) }}</HmTag></div>
          <div class="small t3">{{ p.code }} · {{ enumLab('thing_product', 'status', p.status) }}</div>
          <div class="pn"><span>{{ $t('iot.propsN', [p.props]) }}</span><span>{{ $t('iot.svcsN', [p.services]) }}</span><span>{{ $t('iot.evsN', [p.events]) }}</span>
            <b>{{ $t('iot.devsN', [p.devices]) }}</b></div>
        </div>
        <HmEmpty v-if="d && !d.products.length" compact :title="$t('iot.noProducts')" />
      </div>
    </HmCard>

    <div class="grid split mt">
      <HmCard :title="$t('iot.recentEvents')" flush>
        <el-table :data="d?.events || []" size="small" max-height="320" data-test="iot-ov-events" @row-click="(r: any) => router.push(`/iot/devices/${r.device}`)">
          <el-table-column :label="$t('iot.time')" width="120"><template #default="{ row }">{{ short(row.t) }}</template></el-table-column>
          <el-table-column :label="$t('iot.device')" min-width="120"><template #default="{ row }">{{ row.device__label }}</template></el-table-column>
          <el-table-column :label="$t('iot.event')" min-width="110"><template #default="{ row }"><HmTag :tone="LEVEL_TONE[row.level] || 'neutral'">{{ row.name }}</HmTag></template></el-table-column>
        </el-table>
      </HmCard>
      <HmCard :title="$t('iot.recentCmds')" flush>
        <el-table :data="d?.recent_commands || []" size="small" max-height="320" data-test="iot-ov-cmds">
          <el-table-column :label="$t('iot.time')" width="120"><template #default="{ row }">{{ short(row.created_at) }}</template></el-table-column>
          <el-table-column :label="$t('iot.device')" min-width="110"><template #default="{ row }">{{ String(row.device__label || '').split(' ')[0] }}</template></el-table-column>
          <el-table-column prop="summary" :label="$t('iot.cmdContent')" min-width="140" show-overflow-tooltip />
          <el-table-column :label="$t('iot.status')" width="90"><template #default="{ row }"><HmTag :tone="CMD_TONE[row.status] || 'neutral'">{{ enumLab('thing_cmd', 'status', row.status) }}</HmTag></template></el-table-column>
        </el-table>
      </HmCard>
    </div>
    <HmCard :title="$t('iot.recentFires')" flush class="mt">
      <el-table :data="d?.fires || []" size="small" max-height="260" data-test="iot-ov-fires">
        <el-table-column :label="$t('iot.time')" width="120"><template #default="{ row }">{{ short(row.t) }}</template></el-table-column>
        <el-table-column :label="$t('iot.rule')" min-width="160"><template #default="{ row }">{{ row.rule__label }}</template></el-table-column>
        <el-table-column :label="$t('iot.device')" width="150"><template #default="{ row }">{{ row.thing_device__label || row.equipment__label || '—' }}</template></el-table-column>
        <el-table-column prop="detail" :label="$t('iot.detail')" min-width="220" show-overflow-tooltip />
      </el-table>
    </HmCard>
    <div class="tiles mt">
      <div class="tile" @click="router.push('/eam/scada')"><el-icon><DataBoard /></el-icon><b>{{ $t('iot.tileScada') }}</b><span class="small t3">{{ $t('iot.screensN', [d?.screens ?? 0]) }}</span></div>
      <div class="tile" @click="router.push('/iot/video')"><el-icon><VideoCamera /></el-icon><b>{{ $t('iotNav.video') }}</b><span class="small t3">{{ $t('iot.videosN', [d?.videos ?? 0]) }}</span></div>
      <div class="tile" @click="router.push('/iot/external')"><el-icon><Link /></el-icon><b>{{ $t('iotNav.external') }}</b><span class="small t3">{{ $t('iot.extN', [d?.external ?? 0]) }}</span></div>
      <div class="tile" @click="router.push('/eam/iot/history')"><el-icon><TrendCharts /></el-icon><b>{{ $t('iot.tileHistory') }}</b><span class="small t3">{{ $t('iot.tileHistorySub') }}</span></div>
    </div>
  </div>
</template>

<script setup lang="ts">
// IoT platform overview (/iot): device states, products, last 24 h commands / events, OTA in progress, linkage rules and their fires, MQTT link. GET /api/iot/overview every 10 s.
import { onMounted, onUnmounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get } from '../api';
import { CMD_TONE, LEVEL_TONE, PROTO_TONE, enumLab, protoLab, short } from '../iot/common';

const router = useRouter();
const d = ref<any>(null);
const sum = (o: any) => Object.values(o || {}).reduce((a: number, b: any) => a + (+b || 0), 0);
let timer: any = null;
async function load() { try { d.value = await get('/api/iot/overview', true); } catch { /* keep */ } }
onMounted(() => { load(); timer = setInterval(load, 10000); });
onUnmounted(() => clearInterval(timer));
</script>

<style scoped>
.prods { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 10px; }
.pc { border: 1px solid var(--hm-border); border-radius: var(--hm-r-md); padding: 10px 12px; cursor: pointer; display: flex; flex-direction: column; gap: 4px; }
.pc:hover { border-color: var(--hm-primary); }
.ph { display: flex; justify-content: space-between; gap: 6px; align-items: center; }
.ph b { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pn { display: flex; gap: 10px; font-size: 12px; color: var(--hm-text-2); flex-wrap: wrap; }
.tiles { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 10px; }
.tile { border: 1px solid var(--hm-border); border-radius: var(--hm-r-md); padding: 12px; cursor: pointer; display: flex; flex-direction: column; gap: 4px; background: var(--hm-surface); }
.tile:hover { border-color: var(--hm-primary); }
.tile .el-icon { font-size: 20px; color: var(--hm-primary); }
</style>
