<template>
  <div class="page" data-test="integration-center">
    <HmPageHead :title="$t('intCenter.title')" :sub="$t('intCenter.sub')">
      <el-button @click="router.push('/e/int_job?new=1')">{{ $t('intCenter.newJob') }}</el-button>
    </HmPageHead>
    <div class="kpis">
      <HmKpi :label="$t('intCenter.ok24')" :value="d.runs24?.ok ?? 0" />
      <HmKpi :label="$t('intCenter.fail24')" :value="(d.runs24?.fail ?? 0) + (d.runs24?.partial ?? 0)" />
      <HmKpi :label="$t('intCenter.retrying')" :value="d.runs24?.retrying ?? 0" />
      <HmKpi :label="$t('intCenter.manual')" :value="d.manual ?? 0" to="/e/int_run?f_status=manual" />
    </div>
    <HmCard :title="$t('intCenter.jobs')" flush>
      <table class="hm-table dense" data-test="int-jobs"><thead><tr><th>{{ $t('intCenter.job') }}</th><th>{{ $t('intCenter.kind') }}</th><th>{{ $t('intCenter.every') }}</th><th>{{ $t('intCenter.last') }}</th>
        <th>{{ $t('intCenter.result') }}</th><th>{{ $t('intCenter.watermark') }}</th><th /></tr></thead>
        <tbody><tr v-for="j in d.jobs || []" :key="j.id"><td><a class="lnk" :href="'/e/int_job?id=' + j.id" @click.prevent="router.push('/e/int_job?id=' + j.id)">{{ j.code }}</a> {{ j.name }}</td>
          <td>{{ KIND[j.kind] || j.kind }}</td><td>{{ j.every_min ? $t('intCenter.everyMin0', [j.every_min]) : $t('intCenter.manualOnly') }}</td><td class="hm-mono small">{{ j.last_run || '—' }}</td>
          <td><HmTag v-if="j.last_status" :tone="j.last_status === 'ok' ? 'ok' : j.last_status === 'retrying' ? 'warn' : 'bad'">{{ RUN[j.last_status] || j.last_status }}</HmTag></td>
          <td class="hm-mono small">{{ j.watermark || '—' }}</td>
          <td><el-button link size="small" type="primary" :loading="running === j.id" @click="run(j)">{{ $t('intCenter.run') }}</el-button>
            <el-button link size="small" @click="router.push('/e/int_run?q=' + j.code)">{{ $t('intCenter.runs') }}</el-button></td></tr></tbody></table>
    </HmCard>
    <div class="grid">
      <HmCard :title="$t('intCenter.connectors')" flush>
        <table class="hm-table dense"><tbody><tr v-for="x in d.connectors || []" :key="x.code"><td class="hm-mono">{{ x.code }}</td><td>{{ x.name }}</td><td class="small muted">{{ x.ctype }}</td><td class="small">{{ x.last_result || '—' }}</td></tr></tbody></table>
        <div class="pad"><el-button link type="primary" @click="router.push('/e/int_connector')">{{ $t('intCenter.manageConnectors') }}</el-button></div>
      </HmCard>
      <HmCard :title="$t('intCenter.certs')">
        <HmEmpty v-if="!(d.certs || []).length" compact :title="$t('intCenter.noCerts')" />
        <div v-for="c in d.certs || []" :key="c.name" class="cert"><b>{{ c.name }}</b> <HmTag :tone="c.days < 7 ? 'bad' : 'warn'">{{ c.days < 0 ? $t('intCenter.expired') : $t('intCenter.days0', [c.days]) }}</HmTag></div>
      </HmCard>
    </div>
    <HmCard :title="$t('intCenter.failures')">
      <div class="trend"><div v-for="t in f.trend || []" :key="t.day" class="bar" :title="t.day + ': ' + (t.job + t.api)"><i :style="{ height: Math.min(60, (t.job + t.api) * 4) + 'px' }" /><span>{{ t.day.slice(3) }}</span></div></div>
      <table class="hm-table dense"><thead><tr><th>{{ $t('intCenter.source') }}</th><th>{{ $t('intCenter.who') }}</th><th>{{ $t('intCenter.reason') }}</th><th class="num">{{ $t('intCenter.count') }}</th></tr></thead>
        <tbody><tr v-for="(g, i) in f.groups || []" :key="i"><td>{{ g.source === 'job' ? $t('intCenter.srcJob') : $t('intCenter.srcApi') }}</td><td class="hm-mono">{{ g.who }}</td><td class="small">{{ g.reason }}</td><td class="num">{{ g.count }}</td></tr></tbody></table>
    </HmCard>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// Integration center: jobs with last result and sync position, connectors, expiring certificates, failure reasons grouped and trended.
import { ElMessage } from 'element-plus';
import { onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get, post, session } from '../api';

const router = useRouter();
const d = ref<any>({}), f = ref<any>({}), running = ref<number | null>(null);
const enumOf = (e: string, fld: string) => (session.meta?.entities || []).find((x: any) => x.name === e)?.fields?.find((x: any) => x.name === fld)?.enum || {};
const KIND = enumOf('int_job', 'kind'), RUN = enumOf('int_run', 'status');
async function load() { d.value = await get('/api/int/overview'); f.value = await get('/api/int/failures?days=30'); }
async function run(j: any) {
  running.value = j.id;
  try { const r = await post(`/api/e/int_job/${j.id}/do/run`, {}); (r.status === 'ok' ? ElMessage.success : ElMessage.warning)(r.msg); await load(); } finally { running.value = null; }
}
onMounted(load);
</script>

<style scoped>
.kpis { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: var(--hm-gap); margin-bottom: var(--hm-gap); } @media (max-width: 800px) { .kpis { grid-template-columns: 1fr 1fr; } }
.grid { display: grid; grid-template-columns: 1fr 1fr; gap: var(--hm-gap); margin: var(--hm-gap) 0; } @media (max-width: 1000px) { .grid { grid-template-columns: 1fr; } }
.pad { padding: 6px 12px; } .cert { padding: 4px 0; }
.trend { display: flex; gap: 4px; align-items: flex-end; height: 80px; margin-bottom: 8px; overflow-x: auto; }
.trend .bar { display: flex; flex-direction: column; align-items: center; gap: 2px; min-width: 22px; } .trend i { width: 12px; background: rgba(220, 38, 38, .5); border-radius: 2px; display: block; }
.trend span { font-size: 9px; color: var(--hm-text-3); }
</style>
