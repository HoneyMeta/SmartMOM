<template>
  <div class="page" data-test="out-settings">
    <HmPageHead :title="$t('outSet.title')" :sub="$t('outSet.sub')">
      <el-button @click="router.push('/out')">{{ $t('outSet.back') }}</el-button>
      <el-button type="primary" :loading="saving" :disabled="!dirty" data-test="out-save" @click="save">{{ $t('common.save') }}</el-button>
    </HmPageHead>
    <div class="grid">
      <HmCard v-for="g in groups" :key="g.key" :title="g.label">
        <div v-for="p in g.items" :key="p.key" class="param">
          <div class="lbl">{{ p.label }}</div>
          <div class="val">
            <el-input v-model="vals[p.key]" size="small" :placeholder="p.default" :data-test="'p-' + p.key" @input="dirty = true" />
            <span class="hm-mono small muted">{{ p.key }}<template v-if="vals[p.key] !== p.default"> · {{ $t('outSet.default0', [p.default]) }}</template></span>
          </div>
        </div>
      </HmCard>
      <HmCard :title="$t('outSet.docTypes')" flush>
        <table class="hm-table dense"><thead><tr><th>{{ $t('outSet.code') }}</th><th>{{ $t('outSet.name') }}</th><th class="num">{{ $t('outSet.levels') }}</th></tr></thead>
          <tbody><tr v-for="d in docTypes" :key="d.code"><td class="hm-mono">{{ d.code }}</td><td>{{ d.name }}</td><td class="num">{{ d.levels }}</td></tr></tbody></table>
        <div class="pad muted small">{{ $t('outSet.docTypesHint') }}
          <el-button link type="primary" size="small" @click="router.push('/impl/flows')">{{ $t('outSet.flows') }}</el-button></div>
      </HmCard>
      <HmCard :title="$t('outSet.related')">
        <div class="links">
          <el-button link type="primary" @click="router.push('/config/code-rules')">{{ $t('outSet.codeRules') }}</el-button>
          <el-button link type="primary" @click="router.push('/config/dicts')">{{ $t('outSet.dicts') }}</el-button>
          <el-button link type="primary" @click="router.push('/e/os_qualify')">{{ $t('outSet.qualify') }}</el-button>
          <el-button link type="primary" @click="router.push('/e/os_price')">{{ $t('outSet.prices') }}</el-button>
          <el-button link type="primary" @click="router.push('/system/docflow')">{{ $t('outSet.docflow') }}</el-button>
        </div>
        <p class="muted small">{{ $t('outSet.relatedHint') }}</p>
      </HmCard>
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// Subcontracting settings: enabled modes and fee document, backflush policy, loss control, supplier stock policy, other parameters;
// document types map to the order's subcontract mode and their approval levels come from approval flows.
import { ElMessage } from 'element-plus';
import { computed, onMounted, reactive, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get, put } from '../api';

const router = useRouter();
const items = ref<any[]>([]), docTypes = ref<any[]>([]), vals = reactive<Record<string, string>>({}), dirty = ref(false), saving = ref(false);
const groups = computed(() => {
  const out: any[] = [];
  for (const p of items.value) {
    let g = out.find((x) => x.key === p.group);
    if (!g) out.push((g = { key: p.group, label: p.group_label, items: [] }));
    g.items.push(p);
  }
  return out;
});
async function load() {
  const r = await get('/api/out/params');
  items.value = r.items; docTypes.value = r.doc_types;
  for (const p of r.items) vals[p.key] = p.value;
  dirty.value = false;
}
async function save() {
  saving.value = true;
  try {
    const body: Record<string, string> = {};
    for (const p of items.value) if (vals[p.key] !== p.value) body[p.key] = vals[p.key];
    ElMessage.success((await put('/api/out/params', body)).msg);
    await load();
  } finally { saving.value = false; }
}
onMounted(load);
</script>

<style scoped>
.grid { display: grid; grid-template-columns: 1fr 1fr; gap: var(--hm-gap); } @media (max-width: 1000px) { .grid { grid-template-columns: 1fr; } }
.param { display: grid; grid-template-columns: 1fr 220px; gap: 10px; padding: 6px 0; border-bottom: 1px dashed var(--hm-border); } .param:last-child { border-bottom: 0; }
.lbl { font-size: 13px; line-height: 1.5; } .val { display: flex; flex-direction: column; gap: 2px; }
.pad { padding: 8px 12px; } .links { display: flex; flex-wrap: wrap; gap: 8px; }
</style>
