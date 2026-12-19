<template>
  <div class="page" data-test="impl-packs">
    <HmPageHead :title="$t('common.industryTemplates')" :sub="$t('implPacks.anIndustryTemplateOperationTypes')">
      <el-button v-if="d.can_apply" type="primary" data-test="pack-open-preview" @click="openPreview([])">{{ $t('implPacks.previewApply') }}</el-button>
    </HmPageHead>
    <el-segmented v-model="tier" :options="TIERS.map((t) => ({ label: `${TIER[t]} ${count(t)}`, value: t }))" class="tiers" data-test="pack-tiers" />
    <div class="cards">
      <HmEmpty v-if="!shown.length" compact :title="tier === 'local' ? $t('implPacks.noLocalPacks') : $t('implPacks.noPartnerPacks')" :desc="tier === 'local' ? $t('implPacks.noLocalPacksDesc') : ''" />
      <div v-for="p in shown" :key="p.code" class="pc" :class="{ on: p.applied }" :data-test="'pack-' + p.code">
        <div class="ph"><b>{{ p.name }}</b><span class="muted small">v{{ p.version }}</span><span class="grow" />
          <HmTag v-if="p.applied" tone="ok">{{ $t('implPacks.applied0', [p.applied_demo ? $t('implPacks.withDemo') : '']) }}</HmTag><HmTag v-else tone="neutral">{{ $t('implPacks.notApplied') }}</HmTag></div>
        <div class="small ind">{{ p.industry }}</div>
        <div class="badges" :data-test="'pack-badges-' + p.code"><HmTag :tone="p.tier === 'official' ? 'primary' : p.tier === 'partner' ? 'amber' : 'ok'">{{ TIER[p.tier] }}</HmTag>
          <span v-if="p.publisher" class="small muted">{{ $t('implPacks.publisher0', [pubName(p)]) }}</span>
          <HmTag :tone="p.license === 'commercial' ? 'amber' : 'neutral'">{{ p.license === 'commercial' ? $t('implPacks.commercial') : $t('implPacks.free') }}</HmTag>
          <span v-if="p.sku" class="small muted hm-mono">SKU {{ p.sku }}</span></div>
        <div class="small muted dsc">{{ p.description }}</div>
        <div class="chips"><HmTag v-for="m in p.modules" :key="m" tone="primary">{{ $t('implPacks.modules0', [MOD[m] || m]) }}</HmTag><HmTag tone="neutral">KPI {{ p.kpis.length }}</HmTag>
          <HmTag tone="neutral">{{ $t('implPacks.reports0', [p.reports.length]) }}</HmTag><HmTag v-if="p.demo" tone="amber">{{ $t('implPacks.demo0', [p.demo.name]) }}</HmTag></div>
        <div class="pa"><el-button size="small" :data-test="'pack-detail-' + p.code" @click="detail = p; dd = true">{{ $t('common.details2') }}</el-button>
          <el-button v-if="d.can_apply" size="small" type="primary" plain :data-test="'pack-preview-' + p.code" @click="openPreview([p.code])">{{ $t('implPacks.previewApply') }}</el-button></div>
      </div>
    </div>

    <div class="grid two">
      <HmCard :title="$t('implPacks.enabledKpis')" :sub="$t('implPacks.n0ItemsFromAppliedIndustry', [d.kpis?.length || 0])">
        <table class="hm-table dense"><thead><tr><th>{{ $t('common.kpi') }}</th><th>{{ $t('coplan.target') }}</th><th>{{ $t('common.description') }}</th></tr></thead>
          <tbody><tr v-for="k in d.kpis" :key="k.pack + k.key"><td>{{ k.label }}</td><td class="hm-num">{{ k.dir === 'down' ? '≤' : '≥' }} {{ k.target }} {{ k.unit }}</td><td class="small muted wrap">{{ k.desc }}</td></tr></tbody></table>
      </HmCard>
      <HmCard :title="$t('implPacks.applicationHistory')" :sub="$t('packChg.historySub')" flush>
        <table class="hm-table dense" data-test="pack-history">
          <thead><tr><th style="width:132px">{{ $t('common.time') }}</th><th style="width:80px">{{ $t('common.operator') }}</th><th>{{ $t('packChg.whatApplied') }}</th><th>{{ $t('packChg.whatChanged') }}</th></tr></thead>
          <tbody><tr v-for="a in apps" :key="a.key" :data-test="'pack-app-' + a.key">
            <td class="small hm-num">{{ (a.time || '').slice(0, 16) }}</td><td class="small">{{ a.by }}</td>
            <td>{{ a.packs.map((p) => nameOf(p.pack) + (p.demo ? $t('packChg.withDemoShort') : '')).join($t('common.k42')) }}</td>
            <td><template v-if="a.changes"><span class="small">{{ changeLine(a.changes) }}</span>
              <el-button link type="primary" size="small" :data-test="'pack-app-open-' + a.key" @click="showChanges(a)">{{ $t('packChg.details') }}</el-button></template>
              <span v-else class="small muted">{{ $t('packChg.noRecord') }}</span></td>
          </tr></tbody>
        </table>
      </HmCard>
    </div>

    <el-drawer v-model="dd" :title="detail ? `${detail.name} v${detail.version}` : ''" :size="innerWidth < 900 ? '100%' : '760px'" data-test="pack-drawer">
      <template v-if="detail">
        <el-tabs>
          <el-tab-pane :label="$t('implPacks.overview')">
            <p>{{ detail.description }}</p>
            <el-alert type="info" :closable="false" class="mb" :title="$t('packChg.drawerHint')">
              <el-button size="small" type="primary" plain data-test="pack-drawer-preview" @click="dd = false; openPreview([detail.code])">{{ $t('packChg.previewWhat') }}</el-button>
            </el-alert>
            <p class="small muted">{{ $t('implPacks.dependsOn0OptionalModules', [(detail.requires || []).map(nameOf).join($t('common.k42')) || '—', detail.modules.map((m: string) => MOD[m] || m).join($t('common.k42')) || '—']) }}</p>
            <h4>{{ $t('implPacks.enumOptions') }}</h4>
            <table class="hm-table dense"><tbody><tr v-for="(opts, path) in detail.enums" :key="path"><td style="width:110px">{{ ENUM_CN[path] || path }}</td><td>{{ Object.values(opts).join($t('common.k42')) }}</td></tr></tbody></table>
          </el-tab-pane>
          <el-tab-pane :label="$t('common.equipmentTypeTemplates')">
            <table class="hm-table dense"><thead><tr><th>{{ $t('implPacks.templateCode') }}</th><th>{{ $t('common.name') }}</th><th>{{ $t('common.equipmentType') }}</th><th>{{ $t('implPacks.templateLibrary') }}</th></tr></thead>
              <tbody><tr v-for="t in detail.device_templates" :key="t.code"><td class="hm-mono">{{ t.code }}</td><td>{{ t.name }}</td><td>{{ t.etype }}</td>
                <td><HmTag :tone="t.installed ? 'ok' : 'neutral'">{{ t.library ? (t.installed ? $t('implPacks.exists') : $t('implPacks.notInTemplateLibrary')) : $t('implPacks.templateLibraryNotEnabled') }}</HmTag></td></tr></tbody></table>
            <p class="small muted">{{ $t('implPacks.equipmentTypeTemplatesTagSets') }}</p>
            <ul class="small"><li v-for="m in detail.maint_templates" :key="m.key">{{ $t('common.n012', [m.key === 'D' ? $t('implPacks.dailyInspectionRounds') : m.key === 'M' ? $t('implPacks.monthlyPm') : m.key, Object.keys(m.items_by_type || {}).join($t('common.k42')) || (m.types || []).join($t('common.k42'))]) }}</li></ul>
          </el-tab-pane>
          <el-tab-pane :label="$t('implPacks.kpisReports')">
            <table class="hm-table dense"><tbody><tr v-for="k in detail.kpis" :key="k.key"><td>{{ k.label }}</td><td class="hm-num">{{ k.dir === 'down' ? '≤' : '≥' }} {{ k.target }} {{ k.unit }}</td><td class="small muted">{{ k.desc }}</td></tr></tbody></table>
            <h4>{{ $t('implPacks.reportSetBecomesSharedReports') }}</h4>
            <ul><li v-for="r in detail.reports" :key="r.name">{{ r.name }} <span class="muted small">{{ $t('implPacks.n01', [r.dataset, r.chart]) }}</span></li></ul>
          </el-tab-pane>
          <el-tab-pane :label="$t('implPacks.configurationData')">
            <table class="hm-table dense"><tbody><tr v-for="(s, i) in detail.config" :key="i"><td>{{ s.what }}</td><td class="num">{{ $t('common.n03', [s.rows]) }}</td></tr></tbody></table>
          </el-tab-pane>
          <el-tab-pane v-if="detail.demo" :label="$t('implPacks.demoData')">
            <p><b>{{ detail.demo.name }}</b></p><p class="small">{{ detail.demo.description }}</p>
            <table class="hm-table dense"><tbody><tr v-for="(s, i) in detail.demo.steps" :key="i"><td>{{ s.what }}</td><td class="num">{{ $t('common.n03', [s.rows]) }}</td></tr></tbody></table>
          </el-tab-pane>
        </el-tabs>
      </template>
    </el-drawer>

    <el-dialog v-model="pdlg" :title="$t('implPacks.previewApplyIndustryTemplate')" width="min(900px, 96vw)" append-to-body data-test="pack-dialog">
      <PackPreview :packs="industry" :initial="initial" :can-apply="d.can_apply" @applied="onApplied" />
    </el-dialog>

    <!-- After applying, and from the application history: exactly what changed (menus, options, data, KPIs / reports, templates, demo plant) -->
    <el-dialog v-model="cdlg.open" :title="cdlg.title" width="min(860px, 96vw)" append-to-body data-test="pack-changes-dlg">
      <PackChanges v-if="cdlg.changes" :changes="cdlg.changes" :packs="d.packs" mode="applied" @navigate="cdlg.open = false" />
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { computed, onMounted, reactive, ref } from 'vue';
import { get, loadSession } from '../api';
import PackPreview from '../impl/PackPreview.vue';
import PackChanges from '../impl/PackChanges.vue';
import { loadImplState } from '../impl/state';

const d = ref<any>({ packs: [] }), detail = ref<any>(null), dd = ref(false), pdlg = ref(false), initial = ref<string[]>([]);
const innerWidth = window.innerWidth;
const MOD: Record<string, string> = { foundry: $t('implPacks.foundry'), machining: $t('common.machining'), injection: $t('implPacks.injectionMolding'), assembly: $t('implPacks.assembly') };
const ENUM_CN: Record<string, string> = { 'process.ptype': $t('packPreview.operationTypes'), 'equipment.etype': $t('common.equipmentType'), 'workshop.wtype': $t('packPreview.workshopTypes'), 'defect_code.category': $t('packPreview.defectCategories'), 'tooling.ttype': $t('packPreview.toolingTypes') };
// Application history: rows of one application share summary.batch; the first row carries the change list (older rows: one line each)
const apps = computed(() => {
  const out: { key: string; time: string; by: string; packs: { pack: string; demo: boolean }[]; changes: any }[] = [];
  for (const r of d.value.history || []) {
    const key = r.summary?.batch || `r${r.id}`;
    let a = out.find((x) => x.key === key);
    if (!a) { a = { key, time: r.applied_at, by: r.applied_by, packs: [], changes: null }; out.push(a); }
    if (!a.packs.some((p) => p.pack === r.pack && p.demo === !!r.demo)) a.packs.unshift({ pack: r.pack, demo: !!r.demo });
    if (r.summary?.changes) a.changes = r.summary.changes;
  }
  return out;
});
const cdlg = reactive<any>({ open: false, title: '', changes: null });
function showChanges(a: any) { Object.assign(cdlg, { open: true, title: $t('packChg.changesOf0', [a.packs.map((p: any) => nameOf(p.pack)).join($t('common.k42'))]), changes: a.changes }); }
// Same totals as the preview title (changes.totals since 2.0.2; older records: the data rows of the change list)
function changeLine(ch: any) {
  const created = ch.totals ? ch.totals.create : (ch.data || []).reduce((n: number, s: any) => n + (s.create || 0), 0);
  const opts = (ch.enums || []).reduce((n: number, e: any) => n + Object.keys(e.options || {}).length, 0);
  return $t('packChg.line012', [created, opts, (ch.reports || []).length]) + (ch.totals?.settings ? $t('packChg.lineSettings0', [ch.totals.settings]) : '')
    + ((ch.demo || []).length ? $t('packChg.lineDemo0', [ch.demo.map((x: any) => x.plant || x.name).join($t('common.k42'))]) : '');
}
const industry = computed(() => (d.value.packs || []).filter((p: any) => p.kind !== 'base'));
// Package market: official / partner / company (the server's own <data>/packs folder). Header fields publisher / license / sku may be missing.
const TIERS = ['official', 'partner', 'local'];
const TIER: Record<string, string> = { official: $t('implPacks.tierOfficial'), partner: $t('implPacks.tierPartner'), local: $t('implPacks.tierLocal') };
const tier = ref('official');
const shown = computed(() => industry.value.filter((p: any) => (p.tier || 'official') === tier.value));
const count = (t: string) => industry.value.filter((p: any) => (p.tier || 'official') === t).length;
// Our own templates carry publisher "SmartMOM" in pack.json: show the product name of this edition in the UI language
const pubName = (p: any) => (/^(smartmom|honeymeta)$/i.test(String(p.publisher || '').trim()) ? $t('common.smartmom') : p.publisher);
const nameOf = (c: string) => (d.value.packs || []).find((p: any) => p.code === c)?.name || c;
async function load() { d.value = await get('/api/impl/packs'); if (!count(tier.value) && count('local')) tier.value = 'local'; }
function openPreview(codes: string[]) { initial.value = codes; pdlg.value = true; }
async function onApplied(r: any) {
  pdlg.value = false; await load(); await loadImplState(true); await loadSession();
  if (r?.changes) Object.assign(cdlg, { open: true, title: $t('packChg.appliedTitle0', [(r.changes.packs || r.packs || []).map(nameOf).join($t('common.k42'))]), changes: r.changes });
}
onMounted(load);
</script>

<style scoped>
.cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 12px; margin-bottom: 12px; }
.pc { background: var(--hm-surface); border: 1px solid var(--hm-border); border-radius: var(--hm-r-lg); padding: 12px 14px; display: flex; flex-direction: column; gap: 6px; }
.pc.on { border-color: rgba(21, 163, 74, .4); }
.ph { display: flex; align-items: center; gap: 8px; } .ph b { font-size: var(--hm-fs-lg); }
.ind { color: var(--hm-text-2); } .dsc { display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
.chips { display: flex; gap: 6px; flex-wrap: wrap; } .pa { display: flex; justify-content: flex-end; gap: 6px; }
.badges { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; } .tiers { margin: var(--hm-gap) 0 10px; } .mt { margin-top: 10px; }
/* minmax(0, 1fr): a wide table scrolls inside its card instead of widening the column and pushing the page sideways */
.two { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); } .fl { float: left; } @media (max-width: 1100px) { .two { grid-template-columns: minmax(0, 1fr); } }
h4 { margin: 14px 0 6px; } .mb { margin-bottom: 10px; }
</style>
