<template>
  <!-- A text field with master data behind it (schema.py PICKS): units, currencies, roles, job posts, operations, people, inspection types. Pick from the list, no typing.
       The stored value stays text (unit / currency / role code, name; several joined with a half-width comma), so the code that reads it is unchanged.
       A value that is no longer in the list still shows as it is, so editing a record never drops it.
       kind "values" (schema.py VALUES): an open list - common values to pick from, and a new value can be typed.
       Customers, suppliers, departments (names; the code beside them) and periods (recent months / quarters / halves / years) are open lists too:
       a party or a period without a master record can still be typed.
       Kinds that follow another field of the form (ctx, cascade.ts): lot = batches of the chosen material in stock (in the chosen warehouse / bin),
       status = the status values of the chosen object, field = its fields, act = its actions, dsfield / dsnum = the fields / number fields of the chosen report dataset.
       entity = business objects (entity names), entity:all = also the internal ones (logs, vouchers); flow = approval flows (code stored, name shown), flowname = their names (open list). -->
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
import { enumOpts } from '../enumOpts';

// path = entity.field, for kind "values" (the suggestions belong to the field)
const props = defineProps<{ modelValue: any; kind: string; many?: boolean; path?: string; ctx?: Record<string, any> }>();
const emit = defineEmits(['update:modelValue']);
const loading = ref(false), q = ref(''), remote = ref<Record<string, Opt[]>>({});
const FREE = ['values', 'customer', 'supplier', 'dept', 'lot', 'status', 'flowname'];
const free = computed(() => FREE.includes(props.kind) || props.kind.startsWith('period'));

const src = computed(() => (props.kind === 'values' ? `values?f=${encodeURIComponent(props.path || '')}`
  : props.kind === 'lot' ? (props.ctx?.material ? 'lot?' + ['material', 'warehouse', 'location'].filter((k) => props.ctx?.[k]).map((k) => `${k}=${props.ctx?.[k]}`).join('&') : '')
  : props.kind));
// Report datasets (alert rules): one request for the page
let dsCache: Promise<any[]> | null = null;
const datasets = ref<any[]>([]);
async function loadDatasets() {
  dsCache = dsCache || get('/api/impl/reports/datasets', true).then((r: any) => r.datasets || []).catch(() => { dsCache = null; return []; });
  datasets.value = await dsCache;
}

async function open() {
  q.value = '';
  if (['dataset', 'dsfield', 'dsnum'].includes(props.kind)) return loadDatasets();
  // roles, objects, statuses and the options of an option field are in /api/meta; periods are made here
  if (['role', 'entity', 'entity:all', 'status', 'field', 'act'].includes(props.kind) || props.kind.startsWith('enum:') || props.kind.startsWith('period') || !src.value) return;
  const k = src.value;
  if (!cache[k] || Date.now() - cache[k].at > 60_000) cache[k] = { at: Date.now(), p: get(`/api/pick/${k}`, true).catch(() => { delete cache[k]; return []; }) };
  loading.value = true;
  try { remote.value = { ...remote.value, [k]: await cache[k].p }; } finally { loading.value = false; }
}
onMounted(open);

// kind "enum:<entity>.<field>": the options of another option field (/api/meta), e.g. the material ABC classes
function enumFieldOpts(): Opt[] {
  const [e, f] = props.kind.slice(5).split('.');
  const fd = ent(e)?.fields?.find((x: any) => x.name === f);
  return enumOpts(fd, props.many ? list.value : props.modelValue).map(([k, v]) => ({ value: k, label: v }));
}
// kind "period" / "period:month": this year's and last year's periods, newest first (2026-10, 2026Q3, 2026H1, 2026); typing another one is fine
const periodOpts = computed<Opt[]>(() => {
  const d = new Date(), y = d.getFullYear(), m = d.getMonth() + 1, out: string[] = [];
  for (let i = 0; i < 13; i++) { const k = new Date(y, m - 1 - i, 1); out.push(`${k.getFullYear()}-${String(k.getMonth() + 1).padStart(2, '0')}`); }
  if (props.kind === 'period') {
    for (let i = 0; i < 5; i++) { const q = Math.floor((m - 1) / 3) - i, yy = y + Math.floor(q / 4); out.push(`${yy}Q${((q % 4) + 4) % 4 + 1}`); }
    out.push(`${y}H${m > 6 ? 2 : 1}`, m > 6 ? `${y}H1` : `${y - 1}H2`, String(y), String(y - 1));
  }
  return out.map((x) => ({ value: x, label: x }));
});
// Objects (entity names), the status values of the chosen object, the fields of the chosen dataset
const entityOpts = computed<Opt[]>(() => (session.meta?.entities || []).filter((e: any) => props.kind === 'entity:all' || !e.internal)
  .map((e: any) => ({ value: e.name, label: e.label, sub: e.name })));
const statusOpts = computed<Opt[]>(() => {
  const fd = ent(props.ctx?.entity || '')?.fields?.find((x: any) => x.name === (props.ctx?.field || 'status'));
  return Object.entries(fd?.enum || {}).map(([k, v]) => ({ value: k, label: String(v), sub: k }));
});
const fieldOpts = computed<Opt[]>(() => (ent(props.ctx?.entity || '')?.fields || []).filter((x: any) => x.name !== 'password_hash').map((x: any) => ({ value: x.name, label: x.label, sub: x.name })));
const actOpts = computed<Opt[]>(() => Object.entries(ent(props.ctx?.entity || '')?.actions || {}).map(([k, v]) => ({ value: k, label: String(v), sub: k })));
const dsOpts = computed<Opt[]>(() => {
  if (props.kind === 'dataset') return datasets.value.map((d: any) => ({ value: d.key, label: d.label, sub: d.key }));
  const d = datasets.value.find((x: any) => x.key === props.ctx?.dataset);
  return (d?.fields || []).filter((x: any) => props.kind !== 'dsnum' || x.t === 'num')
    .map((x: any) => ({ value: String(x.key).replace(/__label$/, ''), label: x.label, sub: String(x.key).replace(/__label$/, '') }));
});

const opts = computed<Opt[]>(() => (props.kind === 'role' ? Object.entries(session.meta?.roles || {}).map(([k, v]) => ({ value: k, label: String(v || k), sub: k }))
  : props.kind.startsWith('enum:') ? enumFieldOpts() : props.kind.startsWith('period') ? periodOpts.value
  : props.kind.startsWith('entity') ? entityOpts.value : props.kind === 'status' ? statusOpts.value
  : props.kind === 'field' ? fieldOpts.value : props.kind === 'act' ? actOpts.value : ['dataset', 'dsfield', 'dsnum'].includes(props.kind) ? dsOpts.value
  : remote.value[src.value] || []));
// Search by the shown name, by the code or by the text beside it
const shown = computed(() => {
  const k = q.value.trim().toLowerCase();
  return k ? opts.value.filter((o) => o.label.toLowerCase().includes(k) || o.value.toLowerCase().includes(k) || (o.sub || '').toLowerCase().includes(k)) : opts.value;
});

// Values typed by hand before they became a list (skills, PPE) were often joined with \u3001: split those too, unless the whole piece is one of the options
const list = computed(() => String(props.modelValue ?? '').split(/[,\uFF0C]/)
  .flatMap((x) => ((props.kind === 'process' || props.kind === 'person' || free.value) && !opts.value.some((o) => o.value === x.trim()) ? x.split('\u3001') : [x])).map((x) => x.trim()).filter(Boolean));
function set(v: any) {
  emit('update:modelValue', Array.isArray(v) ? v.map((x) => String(x).trim()).filter(Boolean).join(',') : typeof v === 'string' ? v.trim() : (v ?? ''));
}
</script>

<style scoped>
.sub { float: right; margin: 0 14px 0 12px; color: var(--hm-text-3); font-size: 12px; }
</style>
