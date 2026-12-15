<template>
  <div class="page" data-test="plm-workbench">
    <HmPageHead :title="$t('plmWb.title')" :sub="$t('plmWb.sub')" />
    <el-tabs v-model="tab" @tab-change="load">
      <el-tab-pane :label="$t('plmWb.tabOverview')" name="overview" />
      <el-tab-pane :label="$t('plmWb.tabCompare')" name="compare" />
      <el-tab-pane :label="$t('plmWb.tabExplode')" name="explode" />
      <el-tab-pane :label="$t('plmWb.tabComply')" name="comply" />
      <el-tab-pane :label="$t('plmWb.tabProjects')" name="projects" />
      <el-tab-pane :label="$t('plmWb.tabMolds')" name="molds" />
      <el-tab-pane :label="$t('plmWb.tabParams')" name="params" />
    </el-tabs>

    <template v-if="tab === 'overview'">
      <div class="kpis">
        <HmKpi :label="$t('plmWb.kDraft')" :value="ov.kpi?.ebom_draft ?? 0" to="/e/plm_ebom" />
        <HmKpi :label="$t('plmWb.kNoMbom')" :value="ov.kpi?.ebom_no_mbom ?? 0" to="/e/plm_ebom" />
        <HmKpi :label="$t('plmWb.kMv')" :value="ov.kpi?.mv_draft ?? 0" to="/e/plm_mat_version" />
        <HmKpi :label="$t('plmWb.kChar')" :value="ov.kpi?.char_gap ?? 0" to="/e/plm_design_char" />
        <HmKpi :label="$t('plmWb.kMold')" :value="(ov.kpi?.mold_req ?? 0) + ' / ' + (ov.kpi?.trial_open ?? 0)" to="/e/plm_mold_trial" />
        <HmKpi :label="$t('plmWb.kComply')" :value="ov.kpi?.comp_fail ?? 0" to="/e/plm_comp_check" />
        <HmKpi :label="$t('plmWb.kCert')" :value="ov.kpi?.cert_alert ?? 0" to="/e/plm_cert" />
        <HmKpi :label="$t('plmWb.kTask')" :value="ov.kpi?.task_overdue ?? 0" to="/e/plm_proj_task" />
        <HmKpi :label="$t('plmWb.kReq')" :value="ov.kpi?.req_open ?? 0" to="/e/plm_requirement" />
      </div>
      <HmCard :title="$t('plmWb.recent')" flush>
        <table class="hm-table dense"><thead><tr><th>{{ $t('plmWb.code') }}</th><th>{{ $t('plmWb.product') }}</th><th>{{ $t('plmWb.version') }}</th><th>{{ $t('plmWb.status') }}</th>
          <th class="num">{{ $t('plmWb.lines') }}</th><th>{{ $t('plmWb.mbom') }}</th><th>{{ $t('plmWb.released') }}</th></tr></thead>
          <tbody><tr v-for="b in ov.eboms || []" :key="b.id"><td><a class="lnk" href="#" @click.prevent="router.push('/e/plm_ebom?id=' + b.id)">{{ b.code }}</a></td><td>{{ b.product__label }}</td>
            <td>{{ b.version }}</td><td><HmTag :tone="b.status === 'released' ? 'ok' : b.status === 'obsolete' ? undefined : 'warn'">{{ RST[b.status] || b.status }}</HmTag></td>
            <td class="num">{{ b.lines_n }}</td><td>{{ b.mbom__label || '—' }}</td><td class="small">{{ b.released_at || '' }}</td></tr></tbody></table>
      </HmCard>
    </template>

    <template v-else-if="tab === 'compare'">
      <div class="bar"><div style="width: 280px"><RefSelect v-model="ca" entity="plm_ebom" /></div><span>→</span><div style="width: 280px"><RefSelect v-model="cb" entity="plm_ebom" /></div>
        <el-button type="primary" :disabled="!ca || !cb" @click="load">{{ $t('plmWb.compare') }}</el-button></div>
      <HmEmpty v-if="!rows.length" :title="$t('plmWb.noDiff')" />
      <table v-else class="hm-table dense" data-test="plm-compare"><thead><tr><th>{{ $t('plmWb.change') }}</th><th>{{ $t('plmWb.component') }}</th><th class="num">{{ $t('plmWb.oldQty') }}</th>
        <th class="num">{{ $t('plmWb.newQty') }}</th></tr></thead>
        <tbody><tr v-for="r in rows" :key="r.material"><td><HmTag :tone="r.kind === 'add' ? 'ok' : r.kind === 'del' ? 'bad' : 'warn'">{{ KIND[r.kind] }}</HmTag></td><td>{{ r.label }}</td>
          <td class="num">{{ num(r.old) }}</td><td class="num">{{ num(r.new) }}</td></tr></tbody></table>
    </template>

    <template v-else-if="tab === 'explode'">
      <div class="bar"><div style="width: 320px"><RefSelect v-model="prod" entity="material" /></div><el-button type="primary" :disabled="!prod" @click="load">{{ $t('plmWb.show') }}</el-button></div>
      <table v-if="rows.length" class="hm-table dense" data-test="plm-explode"><thead><tr><th>{{ $t('plmWb.component') }}</th><th class="num">{{ $t('plmWb.cumQty') }}</th><th>{{ $t('plmWb.leaf') }}</th>
        <th>{{ $t('plmWb.rev') }}</th><th>{{ $t('plmWb.grade') }}</th><th>{{ $t('plmWb.lifecycle') }}</th><th>{{ $t('plmWb.decl') }}</th></tr></thead>
        <tbody><tr v-for="r in rows" :key="r.material"><td>{{ r.label }}</td><td class="num">{{ num(r.qty) }}</td><td>{{ r.leaf ? '✓' : '' }}</td><td>{{ r.rev || '—' }}</td>
          <td><HmTag v-if="r.grade" :tone="r.grade === 'X' ? 'bad' : r.grade === 'A' ? 'ok' : undefined">{{ r.grade }}</HmTag></td><td>{{ LC[r.lifecycle] || r.lifecycle || '' }}</td>
          <td class="small">{{ r.decl || '—' }}</td></tr></tbody></table>
      <HmEmpty v-else :title="$t('plmWb.pickProduct')" />
    </template>

    <template v-else-if="tab === 'comply'">
      <div class="bar"><div style="width: 320px"><RefSelect v-model="prod" entity="material" /></div><el-button @click="load">{{ $t('plmWb.show') }}</el-button>
        <span class="muted small">{{ $t('plmWb.complyHint') }}</span></div>
      <table class="hm-table dense" data-test="plm-comply"><thead><tr><th>{{ $t('plmWb.material') }}</th><th v-for="g in mx.regs || []" :key="g.key">{{ g.label }}</th><th>{{ $t('plmWb.decl') }}</th>
        <th>{{ $t('plmWb.validTo') }}</th></tr></thead>
        <tbody><tr v-for="r in mx.rows || []" :key="r.material"><td>{{ r.label }}</td>
          <td v-for="g in mx.regs || []" :key="g.key"><HmTag :tone="r[g.key] === 'pass' ? 'ok' : r[g.key] === 'fail' ? 'bad' : 'warn'">{{ CST[r[g.key]] }}</HmTag></td>
          <td class="small">{{ r.decl || '—' }}</td><td class="small">{{ r.decl_valid_to || '' }}</td></tr></tbody></table>
    </template>

    <template v-else-if="tab === 'projects'">
      <HmEmpty v-if="!rows.length" :title="$t('plmWb.noProj')" />
      <HmCard v-for="p in rows" :key="p.id" :title="p.code + ' ' + p.name" class="mb">
        <p class="muted small">{{ $t('plmWb.projLine0', [p.start, p.plan_end, pct(p.progress), p.cur_stage || '—', p.overdue]) }}</p>
        <div class="stages"><div v-for="s in p.stages" :key="s.id" class="stage" :class="s.status">
          <b>{{ s.name }}</b><span class="small">{{ s.plan_start }} ~ {{ s.plan_end }}</span>
          <div class="meter"><i :style="{ width: Math.min(100, s.progress || 0) + '%' }" /></div><span class="small">{{ SST[s.status] || s.status }} · {{ pct(s.progress) }}</span></div></div>
      </HmCard>
    </template>

    <template v-else-if="tab === 'molds'">
      <table class="hm-table dense" data-test="plm-molds"><thead><tr><th>{{ $t('plmWb.request') }}</th><th>{{ $t('plmWb.product') }}</th><th>{{ $t('plmWb.status') }}</th><th>{{ $t('plmWb.tooling') }}</th>
        <th>{{ $t('plmWb.trials') }}</th><th class="num">{{ $t('plmWb.cost') }}</th><th class="num">{{ $t('plmWb.budget') }}</th><th class="num">{{ $t('plmWb.perPiece') }}</th></tr></thead>
        <tbody><tr v-for="r in rows" :key="r.id"><td><a class="lnk" href="#" @click.prevent="router.push('/e/plm_mold_request?id=' + r.id)">{{ r.code }}</a></td><td>{{ r.product__label }}</td>
          <td><HmTag>{{ MST[r.status] || r.status }}</HmTag></td><td>{{ r.tooling__label || '—' }}</td>
          <td class="small"><span v-for="t in r.trials" :key="t.round" class="trial" :class="t.result">#{{ t.round }} {{ pct(t.yield) }}<template v-if="t.open"> · {{ t.open }}!</template></span></td>
          <td class="num" :class="{ bad: r.cost && r.cost.variance > 0 }">{{ money(r.cost?.total) }}</td><td class="num">{{ money(r.cost?.budget) }}</td><td class="num">{{ num(r.cost?.per_piece) }}</td></tr></tbody></table>
    </template>

    <template v-else-if="tab === 'params'">
      <div class="grid">
        <HmCard v-for="g in groups" :key="g.key" :title="g.label">
          <div v-for="p in g.items" :key="p.key" class="param"><div class="lbl">{{ p.label }}</div>
            <div class="val"><el-input v-model="vals[p.key]" size="small" @input="dirty = true" /><span class="muted small">{{ p.key }} · {{ $t('plmWb.default0', [p.default]) }}</span></div></div>
        </HmCard>
      </div>
      <el-button type="primary" :disabled="!dirty" class="mt" @click="saveParams">{{ $t('plmWb.save') }}</el-button>
    </template>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { computed, onMounted, reactive, ref } from 'vue';
import { ElMessage } from 'element-plus';
import { useRoute, useRouter } from 'vue-router';
import { get, put, session } from '../api';
import RefSelect from '../components/RefSelect.vue';

const router = useRouter(), route = useRoute();
const tab = ref(String(route.query.tab || 'overview'));
const ov = ref<any>({}), rows = ref<any[]>([]), mx = ref<any>({});
const ca = ref<any>(null), cb = ref<any>(null), prod = ref<any>(null);
const params = ref<any[]>([]), vals = reactive<Record<string, string>>({}), dirty = ref(false);
const enumOf = (e: string, f: string) => (session.meta?.entities || []).find((x: any) => x.name === e)?.fields?.find((x: any) => x.name === f)?.enum || {};
const RST = enumOf('plm_ebom', 'status'), SST = enumOf('plm_proj_stage', 'status'), MST = enumOf('plm_mold_request', 'status'), LC = enumOf('material', 'lifecycle');
const KIND: Record<string, string> = { add: $t('plmWb.kAdd'), del: $t('plmWb.kDel'), chg: $t('plmWb.kChg') };
const CST: Record<string, string> = { pass: $t('plmWb.cPass'), fail: $t('plmWb.cFail'), unknown: $t('plmWb.cUnknown') };
const num = (v: any) => (v === null || v === undefined || v === '' ? '—' : Number(v).toLocaleString(undefined, { maximumFractionDigits: 4 }));
const money = (v: any) => (v === null || v === undefined ? '—' : Number(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
const pct = (v: any) => (v === null || v === undefined ? '—' : Number(v).toFixed(1) + '%');
const groups = computed(() => { const out: any[] = []; for (const p of params.value) { let g = out.find((x) => x.key === p.group); if (!g) out.push((g = { key: p.group, label: p.group_label, items: [] })); g.items.push(p); } return out; });

async function load() {
  router.replace({ query: { ...route.query, tab: tab.value } });
  const t = tab.value;
  if (t === 'overview') ov.value = await get('/api/plm/overview');
  else if (t === 'compare') rows.value = ca.value && cb.value ? await get(`/api/plm/ebom/compare?a=${ca.value}&b=${cb.value}`) : [];
  else if (t === 'explode') rows.value = prod.value ? (await get('/api/plm/explode/' + prod.value)).rows : [];
  else if (t === 'comply') mx.value = await get('/api/plm/compliance' + (prod.value ? '?product=' + prod.value : ''));
  else if (t === 'projects') rows.value = await get('/api/plm/projects');
  else if (t === 'molds') rows.value = await get('/api/plm/molds');
  else if (t === 'params') { params.value = await get('/api/plm/params'); for (const p of params.value) vals[p.key] = p.value; dirty.value = false; }
}
async function saveParams() {
  const body: Record<string, string> = {};
  for (const p of params.value) if (vals[p.key] !== p.value) body[p.key] = vals[p.key];
  ElMessage.success((await put('/api/plm/params', body)).msg); await load();
}
onMounted(load);
</script>

<style scoped>
.kpis { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: var(--hm-gap); margin-bottom: 8px; } @media (max-width: 1100px) { .kpis { grid-template-columns: repeat(3, 1fr); } }
.bar { display: flex; gap: 12px; align-items: center; margin: 8px 0; flex-wrap: wrap; } .mt { margin-top: var(--hm-gap); } .mb { margin-bottom: var(--hm-gap); } .bad { color: #dc2626; }
.stages { display: grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); gap: 8px; }
.stage { border: 1px solid var(--hm-border); border-radius: 6px; padding: 8px; display: flex; flex-direction: column; gap: 4px; }
.stage.passed { background: rgba(16, 185, 129, .08); } .stage.active { border-color: var(--hm-primary); } .stage.rejected { background: rgba(220, 38, 38, .08); }
.meter { width: 100%; height: 6px; border-radius: 3px; background: rgba(148, 163, 184, .25); overflow: hidden; } .meter i { display: block; height: 100%; background: var(--hm-primary); }
.trial { display: inline-block; margin-right: 8px; } .trial.fail { color: #dc2626; } .trial.pass, .trial.conditional { color: #059669; }
.grid { display: grid; grid-template-columns: 1fr 1fr; gap: var(--hm-gap); } @media (max-width: 1000px) { .grid { grid-template-columns: 1fr; } }
.param { display: grid; grid-template-columns: 1fr 200px; gap: 10px; padding: 6px 0; border-bottom: 1px dashed var(--hm-border); } .param:last-child { border-bottom: 0; }
.lbl { font-size: 13px; } .val { display: flex; flex-direction: column; gap: 2px; }
</style>
