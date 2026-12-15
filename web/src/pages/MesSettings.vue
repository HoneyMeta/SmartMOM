<template>
  <div class="page st">
    <HmPageHead :title="$t('mesSettings.title')" :sub="$t('mesSettings.sub')" />
    <HmCard v-if="r" class="frm">
      <el-form label-width="240px" data-test="st-form">
        <el-form-item v-for="(lab, k) in labels" :key="k" :label="lab">
          <el-switch v-if="typeof defaults[k] === 'boolean'" v-model="r[k]" />
          <el-input-number v-else v-model="r[k]" :min="0" :step="k.startsWith('ot_') ? 0.1 : 1" :precision="k.startsWith('ot_') || k.endsWith('hours') ? 2 : 0" />
          <small class="muted"> {{ $t('mesSettings.default', [String(defaults[k])]) }}</small>
        </el-form-item>
      </el-form>
      <div class="acts"><el-button data-test="st-reset" @click="reset">{{ $t('common.resetToDefault') }}</el-button><el-button type="primary" data-test="st-save" @click="save">{{ $t('common.save') }}</el-button></div>
      <p class="muted small">{{ $t('mesSettings.note') }}</p>
    </HmCard>
    <HmCard v-if="mdm" :title="$t('mesSettings.mdm')" class="frm mt">
      <p class="muted small">{{ $t('mesSettings.mdmHint') }}</p>
      <div class="row"><el-input v-model="mdm.url" placeholder="https://mdm.example.com/api" data-test="st-mdm-url" /><el-button @click="saveMdm">{{ $t('common.save') }}</el-button></div>
      <div v-for="e in mdm.entities" :key="e" class="row">
        <span class="lab">{{ ENT[e] || e }}</span><small class="muted">{{ mdm.synced[e] ? $t('mesSettings.lastSync', [mdm.synced[e]]) : $t('mesSettings.neverSynced') }}</small>
        <span class="grow" /><el-button size="small" :data-test="'st-sync-' + e" @click="sync(e)">{{ $t('mesSettings.subscribe') }}</el-button>
      </div>
    </HmCard>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage } from 'element-plus';
import { onMounted, ref } from 'vue';
import { ent, get, post, put } from '../api';

const r = ref<any>(null), labels = ref<Record<string, string>>({}), defaults = ref<any>({}), mdm = ref<any>(null);
const ENT: Record<string, string> = Object.fromEntries(['box_category', 'box_type', 'material_category'].map((e) => [e, ent(e)?.label || e]));
async function load() {
  const x = await get('/api/mes/hour_rule'); r.value = x.rule; labels.value = x.labels; defaults.value = x.defaults;
  mdm.value = await get('/api/mes/mdm/config', true).catch(() => null);
}
async function save() { await put('/api/mes/hour_rule', r.value); ElMessage.success($t('common.saved')); load(); }
async function reset() { await post('/api/mes/hour_rule/reset', {}); ElMessage.success($t('common.saved')); load(); }
async function saveMdm() { await put('/api/mes/mdm/config', { url: mdm.value.url }); ElMessage.success($t('common.saved')); }
async function sync(e: string) { const x = await post('/api/mes/mdm/sync', { entity: e }); ElMessage.success(x.msg); load(); }
onMounted(load);
</script>

<style scoped>
.frm { max-width: 760px; } .mt { margin-top: var(--hm-gap); } .acts { display: flex; gap: 8px; justify-content: flex-end; }
.row { display: flex; gap: 8px; align-items: center; margin: 8px 0; } .lab { min-width: 120px; } .grow { flex: 1; }
.muted { color: var(--hm-text-3); } .small { font-size: var(--hm-fs-xs); }
</style>
