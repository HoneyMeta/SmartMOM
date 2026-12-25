<template>
  <!-- remote-show-suffix: keep the dropdown arrow, so it reads as a pick list like the other selects.
       Clearing emits null, not undefined: JSON drops undefined, so an emptied reference would not be saved. -->
  <el-select :model-value="modelValue" filterable remote remote-show-suffix clearable :remote-method="search" :loading="loading" :placeholder="$t('refSelect.typeToSearch')" style="width:100%"
    @update:model-value="(v: any) => emit('update:modelValue', v === undefined ? null : v)" @visible-change="(v: boolean) => v && (stale || !opts.length) && search('')">
    <el-option v-for="o in opts" :key="o.id" :label="o.label" :value="o.id" />
  </el-select>
</template>

<script setup lang="ts">
import { onMounted, ref, watch } from 'vue';
import { get } from '../api';
import { codeName } from '../design/format';
import { filterQs, type ByFilter } from './cascade';

// filter: only the records under the parent chosen in the form (cascade.ts). When nothing is linked to that parent yet, all records are offered,
// so the field can still be filled. entity may change with another field (source document type -> source document).
const props = defineProps<{ modelValue: any; entity: string; label?: string; filter?: ByFilter }>();
const emit = defineEmits(['update:modelValue']);
const opts = ref<any[]>([]), loading = ref(false), stale = ref(false);
const lab = (r: any) => (r.code && r.name ? codeName(r.code, r.name) : r.sn || r.name || r.code || r.title || r.username || `#${r.id}`);
async function search(q: string) {
  if (!props.entity) { opts.value = []; return; }
  loading.value = true;
  try {
    const base = `/api/e/${props.entity}?size=50&q=${encodeURIComponent(q)}`, fq = filterQs(props.filter || null);
    let items = (await get(base + fq, true)).items;
    if (fq && !items.length && !q) items = (await get(base, true)).items;
    const cur = opts.value.find((o) => o.id === props.modelValue);
    opts.value = items.map((r: any) => ({ id: r.id, label: lab(r) }));
    if (cur && !opts.value.some((o) => o.id === cur.id)) opts.value.unshift(cur);      // keep showing the current value by its name
    stale.value = false;
  } finally { loading.value = false; }
}
onMounted(() => { if (props.modelValue) opts.value = [{ id: props.modelValue, label: props.label || `#${props.modelValue}` }]; });
watch(() => [props.entity, props.filter?.col, props.filter?.value], () => { stale.value = true; });
</script>
