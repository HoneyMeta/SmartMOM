<template>
  <div class="page" data-test="docflow-rules">
    <HmPageHead :title="$t('docflow.rulesTitle')" :sub="$t('docflow.rulesSub')">
      <el-button @click="router.push('/e/doc_link')">{{ $t('docflow.linkQuery') }}</el-button>
      <el-button @click="router.push('/e/doc_exception')">{{ $t('docflow.exceptions') }}</el-button>
    </HmPageHead>
    <HmToolbar>
      <el-input v-model="q" :placeholder="$t('docflow.searchRules')" clearable style="width:240px" />
      <el-select v-model="ent" :placeholder="$t('docflow.docType')" clearable filterable style="width:200px">
        <el-option v-for="e in entities" :key="e.name" :label="e.label" :value="e.name" />
      </el-select>
    </HmToolbar>
    <div class="hm-card flush">
      <HmEmpty v-if="!shown.length" compact :title="$t('docflow.noRules')" :desc="$t('docflow.noRulesDesc')" />
      <table v-else class="hm-table" data-test="docflow-rule-table">
        <thead><tr><th>{{ $t('docflow.rule') }}</th><th>{{ $t('docflow.source') }} → {{ $t('docflow.target') }}</th><th>{{ $t('docflow.control') }}</th>
          <th>{{ $t('docflow.enabled') }}</th><th class="num">{{ $t('docflow.overPct') }}</th><th>{{ $t('docflow.autoClose') }}</th><th>{{ $t('docflow.dedupe') }}</th><th>{{ $t('docflow.autoGen') }}</th></tr></thead>
        <tbody>
          <tr v-for="r in shown" :key="r.code" :class="{ broken: r.broken }" :data-test="'docflow-rule-' + r.code">
            <td><b>{{ r.label }}</b><div class="small muted hm-mono">{{ r.code }}<span v-if="r.botp"> · {{ r.botp }}</span></div>
              <div v-if="r.broken" class="small err">{{ r.broken }}</div></td>
            <td>{{ r.source_label }} → {{ r.target_label }}<div class="small muted">{{ r.lines ? $t('docflow.byLine') : $t('docflow.wholeDoc') }}</div></td>
            <td class="small">
              <div v-if="r.qty">{{ $t('docflow.qtyCtl0', [r.qty[0], r.qty[1]]) }}</div>
              <div v-if="r.done">{{ $t('docflow.writeBack0At1', [r.done, r.on === 'create' ? $t('docflow.onCreate') : r.on]) }}</div>
              <div v-if="r.close">{{ $t('docflow.closeTo0', [r.close[0] + ' = ' + r.close[1]]) }}</div>
              <div v-if="r.auto">{{ $t('docflow.autoOn0', [r.auto.replace('action:', '')]) }}</div>
              <div v-if="Object.keys(r.match || {}).length" class="muted">{{ $t('docflow.match0', [Object.keys(r.match).join(', ')]) }}</div>
            </td>
            <td><el-switch v-model="r.cfg.enabled" :disabled="!canCfg" size="small" @change="saveCfg(r, { enabled: r.cfg.enabled })" /></td>
            <td class="num"><el-input-number v-model="r.overPct" :min="0" :max="100" :controls="false" size="small" style="width:70px" :disabled="!canCfg || !r.lines"
              @change="saveCfg(r, { over_pct: r.overPct })" /></td>
            <td><el-switch v-model="r.cfg.auto_close" :disabled="!canCfg || !r.close" size="small" @change="saveCfg(r, { auto_close: r.cfg.auto_close })" /></td>
            <td><el-switch v-model="r.cfg.dedupe" :disabled="!canCfg || !!r.lines" size="small" @change="saveCfg(r, { dedupe: r.cfg.dedupe })" /></td>
            <td><el-switch v-model="r.cfg.auto_on" :disabled="!canCfg || !r.auto" size="small" @change="saveCfg(r, { auto_on: r.cfg.auto_on })" /></td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// Document conversion rules (smartmom/docflow): registered by the business modules; per-rule settings (enable, over-conversion, auto-close, de-duplication, auto-generation).
import { ElMessage } from 'element-plus';
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get, put } from '../api';
import { can } from '../perm';

const router = useRouter();
const items = ref<any[]>([]), q = ref(''), ent = ref('');
const canCfg = computed(() => can('config.docflow.manage'));
const entities = computed(() => {
  const m = new Map<string, string>();
  for (const r of items.value) { m.set(r.source, r.source_label); m.set(r.target, r.target_label); }
  return [...m.entries()].map(([name, label]) => ({ name, label })).sort((a, b) => a.label.localeCompare(b.label));
});
const shown = computed(() => items.value.filter((r) => (!ent.value || r.source === ent.value || r.target === ent.value)
  && (!q.value || `${r.code} ${r.label} ${r.source_label} ${r.target_label} ${r.botp}`.toLowerCase().includes(q.value.toLowerCase()))));
async function load() {
  items.value = (await get('/api/docflow/rules')).items.map((r: any) => ({ ...r, overPct: Math.round((r.cfg?.over || 0) * 1000) / 10 }));
}
async function saveCfg(r: any, patch: any) {
  const res = await put('/api/docflow/cfg/' + encodeURIComponent(r.code), patch);
  r.cfg = res.cfg; r.overPct = Math.round((res.cfg.over || 0) * 1000) / 10; ElMessage.success($t('common.saved'));
}
onMounted(load);
</script>

<style scoped>
.flush { padding: 0; overflow: auto; }
tr.broken td { background: rgba(220, 38, 38, .04); } .err { color: var(--hm-danger, #dc2626); }
</style>
