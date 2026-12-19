<template>
  <!-- A text field with master data behind it (schema.py PICKS): units, currencies, roles, job posts, operations. Pick from the list, no typing.
       The stored value stays text (unit / currency / role code; several joined with a half-width comma), so the code that reads it is unchanged.
       A value that is no longer in the list still shows as it is, so editing a record never drops it. -->
  <el-select :model-value="many ? list : (modelValue ?? '')" :multiple="many" filterable :filter-method="(v: string) => (q = v)" clearable :loading="loading"
    style="width:100%" @update:model-value="set" @visible-change="(v: boolean) => v && open()">
    <el-option v-for="o in shown" :key="o.value" :label="o.label" :value="o.value"><span>{{ o.label }}</span><span v-if="o.sub" class="sub">{{ o.sub }}</span></el-option>
  </el-select>
</template>

<script lang="ts">
// Units, currencies, job posts and operations come from /api/pick/<kind> (open to every signed-in user). Shared by all pickers on the page; fetched again after a minute,
// so a unit just added on the units page shows up without reloading the page.
type Opt = { value: string; label: string; sub?: string };
const cache: Record<string, { at: number; p: Promise<Opt[]> }> = {};
</script>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { get, session } from '../api';

const props = defineProps<{ modelValue: any; kind: string; many?: boolean }>();
const emit = defineEmits(['update:modelValue']);
const loading = ref(false), q = ref(''), remote = ref<Opt[]>([]);

async function open() {
  q.value = '';
  const k = props.kind;
  if (k === 'role') return;          // roles are in /api/meta
  if (!cache[k] || Date.now() - cache[k].at > 60_000) cache[k] = { at: Date.now(), p: get(`/api/pick/${k}`, true).catch(() => { delete cache[k]; return []; }) };
  loading.value = true;
  try { remote.value = await cache[k].p; } finally { loading.value = false; }
}
onMounted(open);

const opts = computed<Opt[]>(() => (props.kind === 'role' ? Object.entries(session.meta?.roles || {}).map(([k, v]) => ({ value: k, label: String(v || k), sub: k })) : remote.value));
// Search by the shown name or by the code
const shown = computed(() => {
  const k = q.value.trim().toLowerCase();
  return k ? opts.value.filter((o) => o.label.toLowerCase().includes(k) || o.value.toLowerCase().includes(k)) : opts.value;
});

// Skills typed by hand before they became a list were often joined with \u3001: split those too, unless the whole piece is one of the options
const list = computed(() => String(props.modelValue ?? '').split(/[,\uFF0C]/)
  .flatMap((x) => (props.kind === 'process' && !opts.value.some((o) => o.value === x.trim()) ? x.split('\u3001') : [x])).map((x) => x.trim()).filter(Boolean));
function set(v: any) { emit('update:modelValue', Array.isArray(v) ? v.join(',') : (v ?? '')); }
</script>

<style scoped>
.sub { float: right; margin: 0 14px 0 12px; color: var(--hm-text-3); font-size: 12px; }
</style>
