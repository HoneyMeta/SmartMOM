<template>
  <!-- A text field with master data behind it (schema.py PICKS): units, currencies, roles, job posts, operations, people, inspection types. Pick from the list, no typing.
       The stored value stays text (unit / currency / role code, name; several joined with a half-width comma), so the code that reads it is unchanged.
       A value that is no longer in the list still shows as it is, so editing a record never drops it.
       kind "values" (schema.py VALUES): an open list - common values to pick from, and a new value can be typed. -->
  <el-select :model-value="many ? list : (modelValue ?? '')" :multiple="many" filterable :filter-method="(v: string) => (q = v)" clearable :loading="loading"
    :allow-create="free" :default-first-option="free" :placeholder="free ? $t('pickSelect.pickOrType') : undefined"
    style="width:100%" @update:model-value="set" @visible-change="(v: boolean) => v && open()">
    <el-option v-for="o in shown" :key="o.value" :label="o.label" :value="o.value"><span>{{ o.label }}</span><span v-if="o.sub" class="sub">{{ o.sub }}</span></el-option>
  </el-select>
</template>

<script lang="ts">
// Units, currencies, job posts, operations, people and inspection types come from /api/pick/<kind>, the common values of an open list from
// /api/pick/values?f=<entity>.<field> (open to every signed-in user). Shared by all pickers on the page; fetched again after a minute,
// so a unit just added on the units page shows up without reloading the page.
type Opt = { value: string; label: string; sub?: string };
const cache: Record<string, { at: number; p: Promise<Opt[]> }> = {};
</script>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { ent, get, session } from '../api';

// path = entity.field, for kind "values" (the suggestions belong to the field)
const props = defineProps<{ modelValue: any; kind: string; many?: boolean; path?: string }>();
const emit = defineEmits(['update:modelValue']);
const loading = ref(false), q = ref(''), remote = ref<Opt[]>([]);
const free = computed(() => props.kind === 'values');

async function open() {
  q.value = '';
  if (props.kind === 'role' || props.kind.startsWith('enum:')) return;          // roles and the options of an option field are in /api/meta
  const k = free.value ? `values?f=${encodeURIComponent(props.path || '')}` : props.kind;
  if (!cache[k] || Date.now() - cache[k].at > 60_000) cache[k] = { at: Date.now(), p: get(`/api/pick/${k}`, true).catch(() => { delete cache[k]; return []; }) };
  loading.value = true;
  try { remote.value = await cache[k].p; } finally { loading.value = false; }
}
onMounted(open);

// kind "enum:<entity>.<field>": the options of another option field (/api/meta), e.g. the material ABC classes
function enumOpts(): Opt[] {
  const [e, f] = props.kind.slice(5).split('.');
  const fd = ent(e)?.fields?.find((x: any) => x.name === f);
  return Object.entries(fd?.enum || {}).map(([k, v]) => ({ value: k, label: String(v) }));
}
const opts = computed<Opt[]>(() => (props.kind === 'role' ? Object.entries(session.meta?.roles || {}).map(([k, v]) => ({ value: k, label: String(v || k), sub: k }))
  : props.kind.startsWith('enum:') ? enumOpts() : remote.value));
// Search by the shown name or by the code
const shown = computed(() => {
  const k = q.value.trim().toLowerCase();
  return k ? opts.value.filter((o) => o.label.toLowerCase().includes(k) || o.value.toLowerCase().includes(k)) : opts.value;
});

// Values typed by hand before they became a list (skills, PPE) were often joined with \u3001: split those too, unless the whole piece is one of the options
const list = computed(() => String(props.modelValue ?? '').split(/[,\uFF0C]/)
  .flatMap((x) => ((props.kind === 'process' || free.value) && !opts.value.some((o) => o.value === x.trim()) ? x.split('\u3001') : [x])).map((x) => x.trim()).filter(Boolean));
function set(v: any) {
  emit('update:modelValue', Array.isArray(v) ? v.map((x) => String(x).trim()).filter(Boolean).join(',') : typeof v === 'string' ? v.trim() : (v ?? ''));
}
</script>

<style scoped>
.sub { float: right; margin: 0 14px 0 12px; color: var(--hm-text-3); font-size: 12px; }
</style>
