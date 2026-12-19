<template>
  <div class="pp" data-test="pack-preview">
    <div v-if="tiles" class="tiles" data-test="pack-tiles">
      <div v-for="p in packs" :key="p.code" class="tile" :class="{ on: chosen.includes(p.code), done: p.applied }" role="checkbox" tabindex="0"
        :aria-checked="chosen.includes(p.code)" :data-test="'pack-tile-' + p.code" @click="toggle(p.code)" @keydown.enter.space.prevent="toggle(p.code)">
        <div class="th"><el-checkbox :model-value="chosen.includes(p.code)" :data-test="'pack-check-' + p.code" @click.stop @change="toggle(p.code)" />
          <b>{{ p.name }}</b><span class="grow" /><HmTag v-if="p.applied" tone="ok">{{ $t('packPreview.applied2') }}</HmTag></div>
        <div class="small muted">{{ p.industry }}</div>
        <div v-if="(p.requires || []).filter((r: string) => r !== 'common').length" class="small req">{{ $t('packPreview.includes0', [(p.requires || []).filter((r: string) => r !== 'common').map(nameOf).join($t('common.k42'))]) }}</div>
      </div>
    </div>
    <div class="sel">
      <el-checkbox-group v-if="!tiles" v-model="chosen" data-test="pack-choose">
        <el-checkbox v-for="p in packs" :key="p.code" :value="p.code" :data-test="'pack-check-' + p.code">{{ p.name }}<span v-if="p.applied" class="muted small">{{ $t('packPreview.applied') }}</span></el-checkbox>
      </el-checkbox-group>
      <span v-else class="small muted" data-test="pack-chosen">{{ chosen.length ? $t('packPreview.chosen0', [chosen.map(nameOf).join($t('common.k42'))]) : $t('packPreview.clickTilesToChoose') }}</span>
      <el-switch v-model="demo" :active-text="$t('packPreview.includeDemoData')" data-test="pack-demo" />
      <span class="small muted demo-hint">{{ demo ? $t('packChg.demoOnHint') : $t('packChg.demoOffHint') }}</span>
      <el-button :loading="busy" :disabled="!chosen.length" data-test="pack-preview-btn" @click="preview">{{ $t('common.preview') }}</el-button>
      <el-button v-if="canApply" type="primary" :loading="applying || busy" :disabled="!chosen.length" data-test="pack-apply-btn" @click="apply">{{ $t('packPreview.apply') }}</el-button>
    </div>
    <template v-if="rep">
      <el-alert v-if="!rep.ok" type="error" :closable="false" show-icon :title="$t('packPreview.previewFailed') + rep.error" />
      <el-alert v-else type="success" :closable="false" show-icon data-test="pack-preview-ok"
        :title="$t('packPreview.willAdd0Skip1', [sum.create, sum.skip, sum.deferred ? $t('packPreview.n0DeferredUntilEquipmentIs', [sum.deferred]) : '', rep.reports, rep.packs.map(nameOf).join(' → '),
          sum.settings ? $t('packPreview.settings0', [sum.settings]) : ''])" />
      <!-- Exact change list of this (rolled-back) run: menus, options, data, KPIs / reports, templates, demo plant -->
      <PackChanges v-if="rep.ok && rep.changes" :changes="rep.changes" :packs="packs" mode="preview" />
      <table v-else-if="rep.ok" class="hm-table dense" data-test="pack-steps">
        <thead><tr><th>{{ $t('common.template') }}</th><th>{{ $t('common.content') }}</th><th class="num">{{ $t('common.row') }}</th><th class="num">{{ $t('common.add') }}</th><th class="num">{{ $t('common.skip') }}</th><th class="num">{{ $t('packPreview.deferred') }}</th></tr></thead>
        <tbody><tr v-for="(s, i) in rep.steps" :key="i"><td>{{ packLabel(s.pack) }}</td><td>{{ s.step }}</td><td class="num">{{ s.rows }}</td><td class="num">{{ s.create }}</td>
          <td class="num">{{ s.skip }}</td><td class="num">{{ s.deferred || '' }}</td></tr></tbody>
      </table>
    </template>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// Industry template preview + apply (shared by the Industry Templates page and Setup Wizard): preview = backend runs it for real in a transaction, then rolls back
import { ElMessage, ElMessageBox } from 'element-plus';
import { computed, ref, watch } from 'vue';
import { post } from '../api';
import PackChanges from './PackChanges.vue';

const props = defineProps<{ packs: any[]; initial?: string[]; canApply?: boolean; demoDefault?: boolean; tiles?: boolean }>();
const emit = defineEmits(['applied']);
const chosen = ref<string[]>(props.initial || []), demo = ref(!!props.demoDefault), rep = ref<any>(null), busy = ref(false), applying = ref(false);
watch(() => props.initial, (v) => { if (v) chosen.value = [...v]; });
watch([chosen, demo], () => { rep.value = null; }, { deep: true });
const nameOf = (c: string) => props.packs.find((p) => p.code === c)?.name || (c === 'common' ? $t('packPreview.general') : c);
const packLabel = (s: string) => /\u00b7(Demo|\u6f14\u793a)$/.test(s || '') ? nameOf(s.replace(/\u00b7(Demo|\u6f14\u793a)$/, '')) + $t('packPreview.demo2') : nameOf(s);
// Totals of the change list (same numbers the application record shows afterwards); system parameters are counted separately
const sum = computed(() => rep.value?.changes?.totals || (rep.value?.steps || []).reduce((a: any, s: any) => ({ create: a.create + (s.create || 0), skip: a.skip + (s.skip || 0),
  deferred: a.deferred + (s.deferred || 0), settings: 0 }), { create: 0, skip: 0, deferred: 0, settings: 0 }));
function toggle(c: string) { chosen.value = chosen.value.includes(c) ? chosen.value.filter((x) => x !== c) : [...chosen.value, c]; }
async function preview() { busy.value = true; try { rep.value = await post('/api/impl/packs/preview', { packs: chosen.value, demo: demo.value }); } finally { busy.value = false; } }
async function apply() {
  if (!rep.value) await preview();
  if (!rep.value?.ok) return;
  await ElMessageBox.confirm($t('packPreview.apply01ExistingData', [chosen.value.map(nameOf).join($t('common.k42')), demo.value ? $t('packPreview.withDemoData') : '']), $t('packPreview.applyIndustryTemplate'));
  applying.value = true;
  try { const r = await post('/api/impl/packs/apply', { packs: chosen.value, demo: demo.value }); ElMessage.success($t('packPreview.applied2')); emit('applied', r); rep.value = null; } finally { applying.value = false; }
}
defineExpose({ preview });
</script>

<style scoped>
.pp { display: flex; flex-direction: column; gap: 10px; }
.sel { display: flex; align-items: center; gap: 14px; flex-wrap: wrap; }
.tiles { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 8px; }
.tile { border: 1px solid var(--hm-border); border-radius: var(--hm-r-md); padding: 8px 10px; display: flex; flex-direction: column; gap: 2px; cursor: pointer; user-select: none; transition: border-color .15s, background .15s; }
.tile:hover { border-color: var(--hm-primary, #2563eb); }
.tile:focus-visible { outline: 2px solid var(--hm-primary, #2563eb); outline-offset: 1px; }
.tile.on { border-color: var(--hm-primary, #2563eb); background: var(--hm-primary-soft, rgba(37, 99, 235, .06)); }
.tile .th { display: flex; align-items: center; gap: 6px; } .tile .th :deep(.el-checkbox) { height: auto; margin-right: 0; }
.tile .req { color: var(--hm-text-2); } .grow { flex: 1; }
.demo-hint { max-width: 420px; line-height: 1.4; }
</style>
