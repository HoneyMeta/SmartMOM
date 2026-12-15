<template>
  <div class="page" data-test="wm-settings">
    <HmPageHead :title="$t('wm.setTitle')" :sub="cur?.desc || $t('wm.setSub')">
      <el-button @click="router.push('/wm')">{{ $t('wm.back') }}</el-button>
      <el-popconfirm :title="$t('wm.resetConfirm')" @confirm="reset">
        <template #reference><el-button :disabled="!canEdit" data-test="wm-reset">{{ $t('wm.reset') }}</el-button></template>
      </el-popconfirm>
      <el-button type="primary" :loading="saving" :disabled="!dirty || !canEdit" data-test="wm-save" @click="save">{{ $t('common.save') }}</el-button>
    </HmPageHead>
    <div class="layout">
      <nav class="hm-card pages" data-test="wm-pages">
        <button v-for="p in pages" :key="p.key" type="button" :class="{ on: page === p.key }" :data-test="'wm-page-' + p.key" @click="pick(p.key)">{{ p.label }}</button>
      </nav>
      <div class="main">
        <div class="ent-tabs" role="tablist">
          <button type="button" :class="{ on: grp === '' }" @click="grp = ''">{{ $t('wm.all') }}</button>
          <button v-for="g in cur?.groups || []" :key="g.key" type="button" :class="{ on: grp === g.key }" :data-test="'wm-grp-' + g.key" @click="grp = g.key">{{ g.label }}</button>
        </div>
        <div class="hm-card">
          <el-table :data="shown" size="small" data-test="wm-params" style="width:100%">
            <el-table-column :label="$t('wm.pName')" min-width="200">
              <template #default="{ row }"><div class="pl">{{ row.label }}</div><div class="hm-mono small muted">{{ row.key }}</div></template>
            </el-table-column>
            <el-table-column :label="$t('wm.pValue')" min-width="230">
              <template #default="{ row }">
                <span v-if="row.type === 'ref'" class="muted">{{ $t('wm.refOnly') }}</span>
                <el-switch v-else-if="row.type === 'bool'" v-model="vals[row.key]" active-value="1" inactive-value="0" :disabled="!canEdit" @change="dirty = true" />
                <el-select v-else-if="row.type === 'enum'" v-model="vals[row.key]" size="small" style="width:100%" :disabled="!canEdit" @change="dirty = true">
                  <el-option v-for="(v, k) in row.options" :key="k" :label="v" :value="k" />
                </el-select>
                <el-input v-else v-model="vals[row.key]" size="small" :disabled="!canEdit" :data-test="'wm-p-' + row.key" @input="dirty = true" />
                <div v-if="row.changed" class="small muted">{{ $t('wm.default0', [optLabel(row, row.default)]) }}</div>
              </template>
            </el-table-column>
            <el-table-column :label="$t('wm.pScope')" min-width="160">
              <template #default="{ row }">
                <HmTag tone="neutral">{{ $t('wm.global') }}</HmTag>
                <el-button v-if="row.scope.length" link type="primary" size="small" :data-test="'wm-ovr-' + row.key" @click="openOvr(row)">
                  {{ row.overrides.length ? $t('wm.overridesN', [row.overrides.length]) : $t('wm.addOverride') }}</el-button>
              </template>
            </el-table-column>
            <el-table-column :label="$t('wm.pStatus')" width="80"><template #default="{ row }"><HmTag tone="ok">{{ row.status }}</HmTag></template></el-table-column>
            <el-table-column :label="$t('wm.pDesc')" min-width="260"><template #default="{ row }"><span class="small">{{ row.desc }}</span></template></el-table-column>
          </el-table>
        </div>
        <div class="muted small links">
          {{ $t('wm.related') }}
          <el-button link type="primary" size="small" @click="router.push('/config/code-rules')">{{ $t('wm.codeRules') }}</el-button>
          <el-button link type="primary" size="small" @click="router.push('/config/dicts')">{{ $t('wm.dicts') }}</el-button>
          <el-button link type="primary" size="small" @click="router.push('/system/docflow')">{{ $t('wm.docflow') }}</el-button>
          <el-button link type="primary" size="small" @click="router.push('/e/wm_stock_status')">{{ $t('wm.stockStatus') }}</el-button>
          <el-button link type="primary" size="small" @click="router.push('/e/wm_rd_type')">{{ $t('wm.rdTypes') }}</el-button>
        </div>
      </div>
    </div>

    <el-dialog v-model="ovrOpen" :title="$t('wm.ovrTitle', [ovr.row?.label || ''])" width="min(640px, 96vw)" destroy-on-close>
      <el-table :data="ovr.row?.overrides || []" size="small">
        <el-table-column :label="$t('wm.ovrWh')"><template #default="{ row }">{{ whName(row.warehouse) }}</template></el-table-column>
        <el-table-column prop="mtype" :label="$t('wm.ovrMtype')" />
        <el-table-column prop="doc" :label="$t('wm.ovrDoc')" />
        <el-table-column :label="$t('wm.pValue')"><template #default="{ row }">{{ optLabel(ovr.row, row.value) }}</template></el-table-column>
        <el-table-column width="70"><template #default="{ row }"><el-button link type="danger" size="small" @click="delOvr(row)">{{ $t('wm.remove') }}</el-button></template></el-table-column>
      </el-table>
      <div class="ovr-new">
        <RefSelect v-if="ovr.row?.scope.includes('wh')" v-model="ovr.warehouse" entity="warehouse" :placeholder="$t('wm.ovrWh')" />
        <el-select v-if="ovr.row?.scope.includes('mtype')" v-model="ovr.mtype" clearable :placeholder="$t('wm.ovrMtype')">
          <el-option v-for="(v, k) in mtypes" :key="k" :label="v" :value="k" />
        </el-select>
        <el-input v-if="ovr.row?.scope.includes('doc')" v-model="ovr.doc" :placeholder="$t('wm.ovrDocHint')" />
        <el-select v-if="ovr.row?.type === 'enum' || ovr.row?.type === 'bool'" v-model="ovr.value" :placeholder="$t('wm.pValue')">
          <el-option v-for="(v, k) in ovr.row?.options" :key="k" :label="v" :value="k" />
        </el-select>
        <el-input v-else v-model="ovr.value" :placeholder="$t('wm.pValue')" />
        <el-button type="primary" :disabled="!canEdit" data-test="wm-ovr-add" @click="addOvr">{{ $t('wm.addOverride') }}</el-button>
      </div>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// Warehouse settings (smartmom/wm/params.py): putaway / outbound strategy, work flow, inventory control, count rules, inventory parameters,
// serial number control / rules, alerts and device integration. Values are global; parameters with a scope can be overridden per warehouse /
// material type / document (most specific wins).
import { ElMessage } from 'element-plus';
import { computed, onMounted, reactive, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { ent, get, post, put } from '../api';
import RefSelect from '../components/RefSelect.vue';

const router = useRouter(), route = useRoute();
const pages = ref<any[]>([]), items = ref<any[]>([]), vals = reactive<Record<string, string>>({});
const page = ref(String(route.query.page || 'putaway')), grp = ref(''), dirty = ref(false), saving = ref(false), canEdit = ref(false);
const whs = ref<Record<number, string>>({});
const cur = computed(() => pages.value.find((p) => p.key === page.value));
const shown = computed(() => items.value.filter((x) => x.page === page.value && (!grp.value || x.group === grp.value)));
const mtypes = computed(() => (ent('material')?.fields || []).find((f: any) => f.name === 'mtype')?.enum || {});
const optLabel = (row: any, v: any) => (row?.options && row.options[v]) || v || '—';
const whName = (id: any) => (id ? whs.value[id] || '#' + id : '—');
async function load() {
  const r = await get('/api/wm/params');
  pages.value = r.pages; items.value = r.items; canEdit.value = r.can_edit;
  for (const p of r.items) vals[p.key] = p.value;
  dirty.value = false;
  if (ovr.row) ovr.row = r.items.find((x: any) => x.key === ovr.row.key);
}
function pick(k: string) { page.value = k; grp.value = ''; router.replace({ query: { page: k } }); }
watch(page, () => { grp.value = ''; });
async function save() {
  saving.value = true;
  try {
    const body: Record<string, string> = {};
    for (const p of items.value) if (p.type !== 'ref' && vals[p.key] !== p.value) body[p.key] = vals[p.key];
    ElMessage.success((await put('/api/wm/params', body)).msg);
    await load();
  } finally { saving.value = false; }
}
async function reset() { ElMessage.success((await post('/api/wm/params/reset', { page: page.value })).msg); await load(); }
const ovrOpen = ref(false), ovr = reactive<any>({ row: null, warehouse: null, mtype: '', doc: '', value: '' });
async function openOvr(row: any) {
  Object.assign(ovr, { row, warehouse: null, mtype: '', doc: '', value: row.value });
  try { const r = await get('/api/e/warehouse?size=200', true); whs.value = Object.fromEntries(r.items.map((w: any) => [w.id, `${w.code} ${w.name}`])); } catch { /* names optional */ }
  ovrOpen.value = true;
}
async function addOvr() {
  ElMessage.success((await post('/api/wm/params/override', { key: ovr.row.key, warehouse: ovr.warehouse, mtype: ovr.mtype, doc: ovr.doc, value: ovr.value })).msg);
  await load();
}
async function delOvr(row: any) {
  ElMessage.success((await post('/api/wm/params/override', { key: ovr.row.key, warehouse: row.warehouse, mtype: row.mtype, doc: row.doc, value: '' })).msg);
  await load();
}
onMounted(load);
</script>

<style scoped>
.layout { display: grid; grid-template-columns: 190px 1fr; gap: var(--hm-gap); } @media (max-width: 900px) { .layout { grid-template-columns: 1fr; } }
.pages { display: flex; flex-direction: column; padding: 6px; gap: 2px; align-self: start; }
.pages button { text-align: left; border: 0; background: none; padding: 7px 10px; border-radius: 6px; font: inherit; color: var(--hm-text); cursor: pointer; }
.pages button.on { background: var(--hm-text); color: var(--hm-surface); }
.main { min-width: 0; display: flex; flex-direction: column; gap: var(--hm-gap); }
.ent-tabs { display: flex; flex-wrap: wrap; gap: 4px; }
.ent-tabs button { border: 1px solid var(--hm-border); background: var(--hm-surface); color: var(--hm-text-2); border-radius: 999px; padding: 3px 12px; font: inherit; font-size: var(--hm-fs-sm); cursor: pointer; }
.ent-tabs button.on { background: var(--hm-text); color: var(--hm-surface); border-color: var(--hm-text); }
.pl { font-size: 13px; } .links { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; }
.ovr-new { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; } .ovr-new > * { flex: 1 1 140px; }
</style>
