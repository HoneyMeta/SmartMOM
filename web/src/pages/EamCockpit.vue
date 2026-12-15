<template>
  <div class="page" data-test="eam-cockpit">
    <HmPageHead :title="$t('eamCk.title')" :sub="d ? $t('eamCk.sub0', [d.now]) : ''">
      <el-button @click="router.push('/equipment/monitor')"><el-icon><Monitor /></el-icon>{{ $t('eamCk.monitor') }}</el-button>
      <el-button @click="router.push('/eam/iot/monitor')"><el-icon><Connection /></el-icon>{{ $t('eamCk.iot') }}</el-button>
      <el-button @click="load"><el-icon><Refresh /></el-icon></el-button>
    </HmPageHead>
    <div class="grid g6" data-test="ck-kpis">
      <HmKpi :label="$t('eamCk.equipment')" :value="d?.equipment" format="int" :loading="!d" />
      <HmKpi :label="$t('eamCk.running')" :value="d ? d.by_status.running || 0 : null" format="int" status="ok" :loading="!d" />
      <HmKpi :label="$t('eamCk.down')" :value="d ? d.by_status.down || 0 : null" format="int" :status="d?.by_status.down ? 'bad' : ''" :loading="!d" />
      <HmKpi :label="$t('eamCk.iotOnline')" :value="d?.iot.rate" format="pct" :loading="!d" :hint="d ? $t('eamCk.iotN0', [d.iot.online, d.iot.devices]) : ''" />
      <HmKpi :label="$t('eamCk.alarms')" :value="d?.alarm_open" format="int" :status="d?.alarm_open ? 'warn' : 'ok'" :loading="!d" />
      <HmKpi :label="$t('eamCk.mttr')" :value="d?.mttr_min" :unit="$t('eamCk.min')" :digits="0" :loading="!d" :hint="d ? $t('eamCk.repairsMonth0', [d.repairs_month]) : ''" />
    </div>
    <div class="grid split mt">
      <HmCard :title="$t('eamCk.board')">
        <div class="cards" data-test="ck-cards">
          <div v-for="c in d?.cards || []" :key="c.id" class="eqc" :class="['s-' + c.status, { al: c.alarm }]" :title="c.alarm || ''" @click="router.push(`/e/equipment?id=${c.id}`)">
            <b class="hm-mono">{{ c.code }}</b><span class="small">{{ c.name }}</span><span class="small st">{{ runLab(c.status) }}</span></div>
        </div>
      </HmCard>
      <div class="col">
        <HmCard :title="$t('eamCk.today')">
          <div class="wo">
            <div v-for="k in ['spot', 'patrol', 'maint']" :key="k" class="wor" @click="router.push(`/eam/work/${k}`)">
              <span>{{ $t(`eamCk.k_${k}`) }}</span>
              <span class="hm-num">{{ sumOf(d?.work_today?.[k]) }}</span>
              <span class="t3 small">{{ $t('eamCk.closed0', [d?.work_today?.[k]?.closed || 0]) }}</span></div>
            <div class="wor" @click="router.push('/e/repair_order')"><span>{{ $t('eamCk.repairOpen') }}</span><span class="hm-num">{{ d?.repair_open ?? '—' }}</span><span /></div>
            <div class="wor" @click="router.push('/e/fault_report')"><span>{{ $t('eamCk.faultOpen') }}</span><span class="hm-num">{{ d?.fault_open ?? '—' }}</span><span /></div>
            <div class="wor" @click="router.push('/e/rectification')"><span>{{ $t('eamCk.rectOpen') }}</span><span class="hm-num">{{ d?.rect_open ?? '—' }}</span><span /></div>
            <div class="wor bad"><span>{{ $t('eamCk.overdue') }}</span><span class="hm-num">{{ d?.overdue ?? '—' }}</span><span /></div>
            <div class="wor"><span>{{ $t('eamCk.kwh') }}</span><span class="hm-num">{{ d?.kwh_today ?? '—' }}</span><span class="t3 small">kWh</span></div>
          </div>
        </HmCard>
        <HmCard :title="$t('eamCk.alarmList')" class="mt" flush>
          <el-table :data="d?.alarms || []" size="small" max-height="260">
            <el-table-column :label="$t('eamCk.equip')" width="110"><template #default="{ row }">{{ String(row.equipment__label || '').split(' ')[0] }}</template></el-table-column>
            <el-table-column prop="msg" :label="$t('eamCk.msg')" min-width="200" show-overflow-tooltip />
            <el-table-column :label="$t('eamCk.start')" width="110"><template #default="{ row }">{{ String(row.start || '').slice(5, 16) }}</template></el-table-column>
          </el-table>
          <HmEmpty v-if="d && !d.alarms.length" compact :title="$t('eamCk.noAlarm')" />
        </HmCard>
        <HmCard v-if="d?.risk?.length" :title="$t('eamCk.risk')" class="mt" flush>
          <el-table :data="d.risk" size="small">
            <el-table-column prop="code" :label="$t('eamCk.equip')" width="100" />
            <el-table-column prop="name" :label="$t('eamCk.name')" min-width="120" />
            <el-table-column prop="score" :label="$t('eamCk.health')" width="80" align="right" />
            <el-table-column :label="$t('eamCk.riskLevel')" width="80"><template #default="{ row }"><HmTag :tone="row.risk === 'high' ? 'bad' : row.risk === 'mid' ? 'warn' : 'ok'">{{ row.risk_label }}</HmTag></template></el-table-column>
          </el-table>
        </HmCard>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { onMounted, onUnmounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { ent, get } from '../api';
import './aiActions';

const router = useRouter();
const d = ref<any>(null);
const runLab = (v: string) => ((ent('equipment')?.fields || []).find((f: any) => f.name === 'status')?.enum || {})[v] || v;
const sumOf = (o: any) => Object.values(o || {}).reduce((s: number, v: any) => s + (+v || 0), 0);
async function load() { d.value = await get('/api/eam/cockpit'); }
let timer: any = null;
onMounted(() => { load(); timer = setInterval(load, 60000); });
onUnmounted(() => clearInterval(timer));
</script>

<style scoped>
.g6 { grid-template-columns: repeat(6, minmax(0, 1fr)); }
@media (max-width: 1100px) { .g6 { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
.split { grid-template-columns: minmax(0, 1.6fr) minmax(0, 1fr); align-items: start; }
@media (max-width: 1279px) { .split { grid-template-columns: minmax(0, 1fr); } }
.cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(118px, 1fr)); gap: 8px; }
.eqc { display: flex; flex-direction: column; gap: 2px; padding: 8px; border-radius: 8px; background: var(--hm-surface-2); cursor: pointer; border-left: 4px solid var(--hm-offline); }
.eqc.s-running { border-left-color: var(--hm-run); } .eqc.s-idle { border-left-color: var(--hm-idle); } .eqc.s-down { border-left-color: var(--hm-fault); } .eqc.s-setup { border-left-color: var(--hm-setup); }
.eqc.al { box-shadow: inset 0 0 0 1px var(--hm-fault); }
.eqc .st { color: var(--hm-text-3); }
.col { display: flex; flex-direction: column; }
.wo { display: grid; gap: 6px; }
.wor { display: grid; grid-template-columns: 1fr 70px 90px; align-items: baseline; padding: 6px 8px; border-radius: 6px; background: var(--hm-surface-2); cursor: pointer; }
.wor.bad .hm-num { color: var(--hm-fault); font-weight: 600; }
</style>
