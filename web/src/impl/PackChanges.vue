<template>
  <!-- What an industry template changes (preview = exact, from a rolled-back run; after applying = what it did): menus / systems, dropdown options,
       data rows with links, KPIs and reports, equipment / maintenance templates, demo plant. Backend: smartmom/impl/packs.py _changes(). -->
  <div class="pc" data-test="pack-changes">
    <section class="sec" data-test="chg-menus">
      <h4><el-icon><Menu /></el-icon>{{ $t('packChg.menus') }}</h4>
      <p v-if="kits.length" class="small">{{ $t('packChg.kitSystems0', [kits.map((k) => k.label).join($t('common.k42'))]) }}<span v-if="!sysMode" class="muted"> {{ $t('packChg.kitSystemsDomain') }}</span>
        <template v-if="sysMode && mode === 'applied'"><a v-for="k in kitLinks" :key="k.key" :href="k.first" class="kl" :data-test="'chg-kit-' + k.key" @click.prevent="openKit(k)">{{ $t('packChg.openKit0', [k.label]) }}</a></template></p>
      <template v-if="menus.length">
        <p class="small">{{ $t('packChg.newMenus0', [menus.length]) }}</p>
        <ul class="links"><li v-for="m in menus" :key="m.path"><a :href="m.path" @click.prevent="go(m.path)">{{ m.label }}</a><span class="muted small"> · {{ m.where }}</span></li></ul>
      </template>
      <p v-else class="small" data-test="chg-no-menus">{{ $t('packChg.noMenus') }}<template v-if="kits.length"> {{ $t('packChg.noMenusKit0', [kits.map((k) => k.label).join($t('common.k42'))]) }}</template></p>
    </section>

    <section v-if="enums.length" class="sec" data-test="chg-enums">
      <h4><el-icon><List /></el-icon>{{ $t('packChg.options') }}</h4>
      <ul class="links"><li v-for="e in enums" :key="e.path">
        <a :href="'/e/' + e.entity" @click.prevent="go('/e/' + e.entity)">{{ e.entityLabel }}</a> › {{ $t('packChg.enumLine01', [e.fieldLabel, e.labels.length]) }}<span class="opts">{{ e.labels.join($t('common.k42')) }}</span>
      </li></ul>
    </section>

    <section class="sec" data-test="chg-data">
      <h4><el-icon><Coin /></el-icon>{{ $t('packChg.data') }}</h4>
      <table v-if="data.length" class="hm-table dense" data-test="pack-steps">
        <thead><tr><th>{{ $t('packChg.from') }}</th><th>{{ $t('packChg.dataCol') }}</th><th class="num">{{ $t('packChg.rows') }}</th><th class="num">{{ $t('common.add') }}</th><th class="num">{{ $t('packChg.existing') }}</th><th class="num">{{ $t('packPreview.deferred') }}</th><th /></tr></thead>
        <tbody><tr v-for="(s, i) in data" :key="i" :class="{ demo: s.demo }">
          <td class="small">{{ nameOf(s.pack_code || s.pack) }}<HmTag v-if="s.demo" tone="amber" class="ml">{{ $t('implPacks.demoData') }}</HmTag></td>
          <td>{{ entLabel(s.entity) || s.entity }}<span v-if="entLabel(s.entity) && s.step && s.step !== entLabel(s.entity) && s.step !== s.entity" class="muted small"> · {{ s.step }}</span></td>
          <td class="num">{{ s.rows }}</td><td class="num"><b v-if="s.create">{{ s.create }}</b><span v-else class="muted">0</span></td><td class="num">{{ (s.skip || 0) + (s.update || 0) }}</td><td class="num">{{ s.deferred || '' }}</td>
          <td><a v-if="s.path && mode === 'applied'" :href="s.path" class="small" @click.prevent="go(s.path)">{{ $t('packChg.open') }}</a><span v-else-if="s.path" class="small muted">{{ entLabel(s.entity) }}</span></td>
        </tr></tbody>
      </table>
      <p v-else class="small muted">{{ $t('packChg.noData') }}</p>
      <p v-if="mode === 'preview'" class="small muted">{{ $t('packChg.previewNote') }}</p>
    </section>

    <section v-if="c.kpis?.length || c.reports?.length" class="sec" data-test="chg-kpis">
      <h4><el-icon><DataAnalysis /></el-icon>{{ $t('packChg.kpisReports') }}</h4>
      <p v-if="c.kpis?.length" class="small">{{ $t('packChg.kpis0', [c.kpis.length, c.kpis.map((k: any) => k.label).join($t('common.k42'))]) }}
        <a href="/impl/packs" @click.prevent="go('/impl/packs')">{{ $t('packChg.kpisWhere') }}</a></p>
      <p v-if="c.reports?.length" class="small">{{ $t('packChg.reports0', [c.reports.length]) }}</p>
      <ul v-if="c.reports?.length" class="links"><li v-for="r in c.reports" :key="r.pack + r.name">
        <a v-if="r.id && mode === 'applied'" :href="'/impl/reports?id=' + r.id" @click.prevent="go('/impl/reports?id=' + r.id)">{{ r.name }}</a><span v-else>{{ r.name }}</span>
        <span class="muted small"> · {{ $t('packChg.reportWhere') }}</span></li></ul>
    </section>

    <section v-if="c.device_templates?.length || c.maint_templates?.length" class="sec" data-test="chg-equip">
      <h4><el-icon><SetUp /></el-icon>{{ $t('packChg.equipTemplates') }}</h4>
      <p v-if="c.maint_templates?.length" class="small">{{ $t('packChg.maintTemplates0', [maintText]) }}
        <a href="/equipment/maint" @click.prevent="go('/equipment/maint')">{{ $t('packChg.maintWhere') }}</a></p>
      <p v-if="c.device_templates?.length" class="small">{{ $t('packChg.deviceTemplates0', [c.device_templates.map((t: any) => t.name).join($t('common.k42'))]) }}
        <span v-if="missingTpl" class="muted">{{ $t('packChg.deviceTemplatesMissing0', [missingTpl]) }}</span></p>
    </section>

    <section class="sec" data-test="chg-demo">
      <h4><el-icon><OfficeBuilding /></el-icon>{{ $t('packChg.demo') }}</h4>
      <template v-if="c.demo?.length">
        <p v-for="d in c.demo" :key="d.pack" class="small" data-test="chg-demo-line">{{ $t('packChg.demoLine0', [d.plant || d.name, d.master_rows, d.work_orders]) }}</p>
      </template>
      <p v-else class="small muted">{{ $t('packChg.noDemo') }}</p>
    </section>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { computed } from 'vue';
import { useRouter } from 'vue-router';
import { session } from '../api';
import { ALL_NAV, bySystem, MODULE_OF, setCurSystem, visibleSystems } from '../layout/nav';
import { SYSTEMS } from '../layout/navSystems';

const props = defineProps<{ changes: any; packs?: any[]; mode?: 'preview' | 'applied' }>();
const emit = defineEmits<{ navigate: [] }>();
const router = useRouter();
const c = computed(() => props.changes || {});
const sysMode = computed(() => bySystem());
const nameOf = (code: string) => (props.packs || []).find((p) => p.code === code)?.name || (code === 'common' ? $t('packPreview.general') : code);
const ent = (name: string) => session.meta?.entities?.find((e: any) => e.name === name);
const entLabel = (name: string) => ent(name)?.label || '';
// Kit systems of the "by system" menu that these templates switch on
const kits = computed(() => SYSTEMS.filter((s) => s.kit && (s.kit.packs.some((p) => (c.value.packs || []).includes(p)) || s.kit.modules.some((m) => (c.value.modules || []).includes(m)))));
// Menu pages of the optional modules (same for both menu schemes; the "where" follows the scheme in use)
const menus = computed(() => Object.entries(MODULE_OF).filter(([, m]) => (c.value.modules || []).includes(m)).map(([path]) => {
  const n = ALL_NAV.find((x) => x.path === path);
  const k = kits.value.find((s) => s.groups.some((g) => g.items.some((i) => i.path === path)));
  return { path, label: n?.label || path, where: sysMode.value && k ? k.label : n?.group || '' };
}));
const enums = computed(() => (c.value.enums || []).map((e: any) => {
  const [en, fn] = String(e.path).split('.');
  const E = ent(en), F = E?.fields?.find((f: any) => f.name === fn);
  return { path: e.path, entity: en, entityLabel: E?.label || en, fieldLabel: F?.label || fn, labels: Object.values(e.options || {}) as string[] };
}));
const data = computed(() => (c.value.data || []).filter((s: any) => s.entity));
const KEYS: Record<string, string> = { D: $t('implPacks.dailyInspectionRounds'), M: $t('implPacks.monthlyPm') };
const maintText = computed(() => (c.value.maint_templates || []).map((m: any) => $t('packChg.maintItem01', [KEYS[m.key] || m.name || m.key, (m.types || []).map(etype).join($t('common.k42'))])).join($t('common.k42')));
function etype(k: string) {
  const f = ent('equipment')?.fields?.find((x: any) => x.name === 'etype');
  return f?.enum?.[k] || k;
}
const missingTpl = computed(() => (c.value.device_templates || []).filter((t: any) => !t.installed).length);
function go(p: string) { emit('navigate'); router.push(p); }
// After applying (system menu): open the kit system that just appeared
const kitLinks = computed(() => visibleSystems().filter((s) => kits.value.some((k) => k.key === s.key) && s.first));
function openKit(k: { key: string; first: string }) { setCurSystem(k.key); go(k.first); }
</script>

<style scoped>
.pc { display: flex; flex-direction: column; gap: 4px; }
.sec { border-top: 1px solid var(--hm-hairline); padding: 8px 0 4px; }
.sec:first-child { border-top: 0; padding-top: 2px; }
h4 { margin: 0 0 6px; font-size: var(--hm-fs-md); display: flex; align-items: center; gap: 6px; }
h4 .el-icon { color: var(--hm-primary); }
p { margin: 2px 0 6px; line-height: 1.6; }
.links { margin: 0 0 6px; padding-left: 18px; line-height: 1.8; font-size: var(--hm-fs-sm); }
.opts { color: var(--hm-text-2); margin-left: 4px; }
tr.demo td { background: rgba(217, 130, 43, .05); }
.ml { margin-left: 6px; } .kl { margin-left: 8px; }
</style>
