<template>
  <div class="page" data-test="dictionaries">
    <HmPageHead :title="$t('dicts.title')" :sub="$t('dicts.sub')" />
    <div class="cols">
      <HmCard :title="$t('dicts.lists')" flush class="list">
        <el-input v-model="q" size="small" clearable :placeholder="$t('dicts.search')" class="lq" />
        <div v-for="d in shown" :key="d.path" class="li" :class="{ on: cur?.path === d.path }" @click="cur = d">
          <div>{{ d.entity_label }} · {{ d.field_label }}</div><div class="small muted hm-mono">{{ d.path }} · {{ d.options.length }}</div>
        </div>
      </HmCard>
      <HmCard v-if="cur" :title="cur.entity_label + ' · ' + cur.field_label">
        <table class="hm-table dense"><thead><tr><th>{{ $t('dicts.key') }}</th><th>{{ $t('dicts.label') }}</th><th>{{ $t('dicts.source') }}</th><th>{{ $t('dicts.shown') }}</th></tr></thead>
          <tbody><tr v-for="o in cur.options" :key="o.key" :class="{ off: !o.shown }"><td class="hm-mono">{{ o.key }}</td><td>{{ o.label }}</td>
            <td><HmTag :tone="o.source === 'dict' ? 'primary' : o.source === 'pack' ? 'amber' : 'neutral'">{{ SRC[o.source] }}</HmTag></td>
            <td><el-tooltip :content="$t('dicts.roTip')" :disabled="!cur.ro" placement="left"><el-switch :model-value="o.shown" size="small" :disabled="cur.ro || busy === o.key"
              :data-test="'dict-show-' + o.raw" @update:model-value="(v: any) => setShown(o, !!v)" /></el-tooltip></td></tr></tbody></table>
        <p class="small muted">{{ cur.ro ? $t('dicts.roTip') : $t('dicts.shownTip') }}</p>
        <p v-if="cur.free" class="small muted">{{ $t('dicts.free') }}</p>
        <div class="add"><el-input v-if="!cur.free" v-model="nk" size="small" :placeholder="$t('dicts.key')" style="width:140px" /><el-input v-model="nl" size="small" :placeholder="$t('dicts.label')" style="width:200px" />
          <el-button size="small" type="primary" :disabled="!(nk || cur.free) || !nl" data-test="dict-add" @click="add">{{ $t('dicts.add') }}</el-button></div>
      </HmCard>
      <HmEmpty v-else compact :title="$t('dicts.pick')" />
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// Dictionaries: every option list of the system (built-in, from industry templates, added here); any option can be hidden from drop-downs ("shown" switch).
import { ElMessage } from 'element-plus';
import { computed, onMounted, ref } from 'vue';
import { get, loadSession, post } from '../api';

const items = ref<any[]>([]), q = ref(''), cur = ref<any>(null), nk = ref(''), nl = ref('');
const SRC: Record<string, string> = { builtin: $t('dicts.builtin'), pack: $t('dicts.pack'), dict: $t('dicts.added') };
const shown = computed(() => items.value.filter((d) => !q.value || `${d.entity_label} ${d.field_label} ${d.path}`.toLowerCase().includes(q.value.toLowerCase())));
async function load() {
  items.value = (await get('/api/cfg/dicts')).items;
  if (cur.value) cur.value = items.value.find((d) => d.path === cur.value.path) || null;
}
async function add() {
  // open lists (cur.free): the stored value is the label itself
  await post('/api/e/dict_item', { path: cur.value.path, key: (cur.value.free ? nl.value : nk.value).trim(), label: nl.value.trim(), active: true });
  nk.value = ''; nl.value = ''; ElMessage.success($t('common.saved')); await load(); loadSession();
}
// "Shown" switch: a hidden option is not offered in drop-downs (forms, filters, batch edit); records that already have it keep showing it
const busy = ref('');
async function setShown(o: any, show: boolean) {
  busy.value = o.key;
  try { await post('/api/cfg/dicts/show', { path: cur.value.path, key: o.raw ?? o.key, show }); } catch { /* message shown by the api layer */ }
  finally { busy.value = ''; }
  await load(); loadSession();
}
onMounted(load);
</script>

<style scoped>
.cols { display: grid; grid-template-columns: 320px minmax(0, 1fr); gap: var(--hm-gap); align-items: start; } @media (max-width: 900px) { .cols { grid-template-columns: 1fr; } }
.lq { margin: 8px; width: calc(100% - 16px); } .list { max-height: calc(100vh - 200px); overflow: auto; }
.li { padding: 7px 12px; border-top: 1px solid var(--hm-hairline); cursor: pointer; } .li:hover { background: var(--hm-surface-3); } .li.on { background: var(--hm-primary-soft); }
tr.off td { color: var(--hm-text-3); } .add { display: flex; gap: 8px; margin-top: 10px; flex-wrap: wrap; }
</style>
