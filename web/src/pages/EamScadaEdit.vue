<template>
  <div class="page" data-test="scada-edit">
    <HmPageHead :title="v ? $t('eamScada.editTitle', [v.name]) : $t('eamScada.title')" :sub="$t('eamScada.editSub')">
      <el-button type="primary" :loading="saving" data-test="scada-save" @click="save">{{ $t('eamScada.save') }}</el-button>
      <el-button @click="saveRun">{{ $t('eamScada.saveRun') }}</el-button>
      <el-button @click="router.push('/eam/scada')">{{ $t('eamScada.list') }}</el-button>
    </HmPageHead>
    <div v-if="v" class="ed">
      <HmCard :title="$t('eamScada.palette')" class="pal">
        <el-button v-for="t in TYPES" :key="t" size="small" class="pb" :data-test="`scada-add-${t}`" @click="add(t)">{{ $t(`eamScada.w_${t}`) }}</el-button>
        <p class="t3 small">{{ $t('eamScada.paletteNote') }}</p>
      </HmCard>
      <div class="mid">
        <ScadaCanvas :view="v" :data="data" editable :selected="sel" @select="(id: any) => (sel = id)" @change="dirty = true" />
      </div>
      <HmCard :title="w ? $t(`eamScada.w_${w.type}`) : $t('eamScada.canvas')" class="props" data-test="scada-props">
        <el-form v-if="!w" label-width="80px" size="small">
          <el-form-item :label="$t('eamScada.name')"><el-input v-model="v.name" @input="dirty = true" /></el-form-item>
          <el-form-item :label="$t('eamScada.kind')"><el-select v-model="v.kind" @change="dirty = true">
            <el-option v-for="k in ['free', 'scene', 'template', 'screen']" :key="k" :label="$t(`eamScada.k_${k}`)" :value="k" /></el-select></el-form-item>
          <el-form-item :label="$t('eamScada.width')"><el-input-number v-model="v.width" :min="400" :max="3840" :step="10" @change="dirty = true" /></el-form-item>
          <el-form-item :label="$t('eamScada.height')"><el-input-number v-model="v.height" :min="300" :max="2160" :step="10" @change="dirty = true" /></el-form-item>
          <el-form-item :label="$t('eamScada.bg')"><el-color-picker v-model="v.bg" @change="dirty = true" /></el-form-item>
          <el-form-item :label="$t('iot.bgImage')"><el-input v-model="v.canvas.bgImage" clearable :placeholder="$t('iot.bgImagePh')" data-test="scada-bgimage" @input="dirty = true" />
            <el-radio-group v-model="v.canvas.bgFit" size="small" class="mt-xs" @change="dirty = true"><el-radio-button value="cover">cover</el-radio-button>
              <el-radio-button value="contain">contain</el-radio-button><el-radio-button value="100% 100%">{{ $t('iot.stretch') }}</el-radio-button></el-radio-group></el-form-item>
          <el-form-item :label="$t('eamScada.refresh')"><el-input-number v-model="v.refresh_s" :min="2" :max="600" @change="dirty = true" /></el-form-item>
          <el-form-item :label="$t('eamScada.desc')"><el-input v-model="v.description" type="textarea" :rows="2" @input="dirty = true" /></el-form-item>
          <el-form-item :label="$t('eamScada.publish')"><el-switch v-model="published" @change="dirty = true" /></el-form-item>
        </el-form>
        <el-form v-else label-width="80px" size="small" @input="dirty = true" @change="dirty = true">
          <el-form-item label="X / Y"><el-input-number v-model="w.x" :step="10" controls-position="right" class="n2" /><el-input-number v-model="w.y" :step="10" controls-position="right" class="n2" /></el-form-item>
          <el-form-item :label="$t('eamScada.wh')"><el-input-number v-model="w.w" :step="10" :min="20" controls-position="right" class="n2" /><el-input-number v-model="w.h" :step="10" :min="20" controls-position="right" class="n2" /></el-form-item>
          <template v-if="w.type === 'text'">
            <el-form-item :label="$t('eamScada.text')"><el-input v-model="w.props.text" /></el-form-item>
            <el-form-item :label="$t('eamScada.fontSize')"><el-input-number v-model="w.props.fontSize" :min="8" :max="120" /></el-form-item>
          </template>
          <el-form-item v-if="BOUND.includes(w.type) && w.type !== 'equip'" :label="$t('iot.bindTo')">
            <el-radio-group :model-value="w.props.device ? 'dev' : 'eq'" size="small" data-test="scada-bind" @update:model-value="setBind">
              <el-radio-button value="eq">{{ $t('iot.bindPoint') }}</el-radio-button><el-radio-button value="dev">{{ $t('iot.bindDevice') }}</el-radio-button></el-radio-group></el-form-item>
          <template v-if="(BOUND.includes(w.type) && w.props.device) || w.type === 'hotspot'">
            <el-form-item :label="$t('iot.device')">
              <el-select v-model="w.props.device" filterable clearable data-test="scada-device" @change="pickDev">
                <el-option v-for="d in devs" :key="d.id" :label="d.code + ' ' + d.name" :value="d.id" /></el-select></el-form-item>
            <el-form-item v-if="w.type !== 'hotspot'" :label="$t('iot.property')">
              <el-select v-model="w.props.prop" filterable data-test="scada-prop" @change="setPropUnit">
                <el-option v-for="p in propsOf(w.props.device)" :key="p.id" :label="p.name + ' (' + p.id + ')'" :value="p.id" /></el-select></el-form-item>
          </template>
          <template v-if="w.type === 'hotspot'">
            <el-form-item :label="$t('eamScada.label')"><el-input v-model="w.props.label" /></el-form-item>
            <el-form-item :label="$t('iot.link')"><el-input v-model="w.props.link" :placeholder="$t('iot.linkPh')" /></el-form-item>
          </template>
          <template v-if="BOUND.includes(w.type) && !w.props.device">
            <el-form-item :label="$t('eamScada.equip')">
              <el-select v-model="w.props.equipment" filterable @change="pickEq">
                <el-option v-for="e in eqs" :key="e.id" :label="`${e.code} ${e.name}`" :value="e.id" /></el-select></el-form-item>
            <el-form-item :label="$t('eamScada.point')">
              <el-select v-model="w.props.path" filterable allow-create data-test="scada-point" @change="setUnit">
                <el-option v-for="p in ptsOf(w.props.equipment)" :key="p.name" :label="p.name" :value="p.name" /></el-select></el-form-item>
          </template>
          <template v-if="['value', 'lamp', 'gauge', 'bar', 'chart'].includes(w.type)">
            <el-form-item :label="$t('eamScada.label')"><el-input v-model="w.props.label" /></el-form-item>
          </template>
          <template v-if="['value', 'gauge', 'bar'].includes(w.type)">
            <el-form-item :label="$t('eamScada.unit')"><el-input v-model="w.props.unit" /></el-form-item>
            <el-form-item :label="$t('eamScada.decimals')"><el-input-number v-model="w.props.decimals" :min="0" :max="6" /></el-form-item>
          </template>
          <template v-if="['gauge', 'bar'].includes(w.type)">
            <el-form-item :label="$t('eamScada.range')"><el-input-number v-model="w.props.lo" controls-position="right" class="n2" /><el-input-number v-model="w.props.hi" controls-position="right" class="n2" /></el-form-item>
          </template>
          <el-form-item v-if="w.type === 'chart'" :label="$t('eamScada.hours')"><el-input-number v-model="w.props.hours" :min="1" :max="720" /></el-form-item>
          <el-form-item v-if="w.type === 'lamp'" :label="$t('eamScada.onColor')"><el-color-picker v-model="w.props.onColor" /></el-form-item>
          <el-form-item v-if="w.type === 'image'" :label="$t('eamScada.src')"><el-input v-model="w.props.src" placeholder="https://… / /models/…" /></el-form-item>
          <el-form-item v-if="w.type === 'rect'" :label="$t('eamScada.border')"><el-color-picker v-model="w.props.border" /></el-form-item>
          <el-form-item v-if="w.type !== 'image' && w.type !== 'equip' && w.type !== 'hotspot'" :label="$t('eamScada.color')"><el-color-picker v-model="w.props.color" /></el-form-item>
          <el-form-item>
            <el-button size="small" @click="dup">{{ $t('eamScada.dup') }}</el-button>
            <el-button size="small" @click="front">{{ $t('eamScada.front') }}</el-button>
            <el-button size="small" type="danger" @click="remove">{{ $t('eamScada.del') }}</el-button>
          </el-form-item>
        </el-form>
      </HmCard>
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// SCADA designer (independent / scene / template SCADA): drag widgets on a free canvas, bind each to equipment + point path, save into scada_view.canvas.
import { computed, onMounted, onUnmounted, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { ElMessage } from 'element-plus';
import { get, put } from '../api';
import ScadaCanvas from '../components/eam/ScadaCanvas.vue';

const route = useRoute(), router = useRouter();
const TYPES = ['text', 'value', 'lamp', 'gauge', 'bar', 'chart', 'equip', 'rect', 'image', 'hotspot'];
const BOUND = ['value', 'lamp', 'gauge', 'bar', 'chart', 'equip'];
const SIZE: Record<string, [number, number]> = { text: [360, 50], value: [200, 110], lamp: [200, 70], gauge: [200, 160], bar: [300, 70], chart: [480, 200], equip: [220, 110], rect: [400, 300], image: [240, 160],
  hotspot: [300, 200] };
const id = String(route.params.id);
const v = ref<any>(null), data = ref<any>(null), sel = ref<string | null>(null), saving = ref(false), dirty = ref(false);
const eqs = ref<any[]>([]), pts = ref<Record<string, any[]>>({});
const w = computed(() => (v.value?.canvas?.widgets || []).find((x: any) => x.id === sel.value) || null);
const published = computed({ get: () => v.value?.status === 'published', set: (b: boolean) => { v.value.status = b ? 'published' : 'draft'; } });

async function load() {
  const r = await get(`/api/eam/scada/${id}/data`);
  v.value = { ...r.view, canvas: { bgFit: 'cover', ...(r.view.canvas || {}), widgets: (r.view.canvas?.widgets || []).map((x: any) => ({ ...x, props: { ...(x.props || {}) } })) } };
  data.value = r;
  for (const x of v.value.canvas.widgets) if (x.props.equipment) await loadPts(x.props.equipment);
  for (const x of v.value.canvas.widgets) if (x.props.device) await loadDevTsl(x.props.device);
}
async function loadPts(eid: number) {
  if (!eid || pts.value[eid]) return;
  pts.value = { ...pts.value, [eid]: (await get(`/api/e/tag_point?size=500&f_equipment=${eid}`)).items };
}
const ptsOf = (eid: number) => pts.value[eid] || [];
function pickEq(eid: number) { loadPts(eid); dirty.value = true; }
function setUnit(p: string) {
  const x = ptsOf(w.value?.props.equipment).find((q: any) => q.name === p);
  if (w.value && x?.unit && !w.value.props.unit) w.value.props.unit = x.unit;
  if (w.value && !w.value.props.label) w.value.props.label = p.split('/').pop();
  dirty.value = true;
}
function nextId(t: string) {
  const ids = new Set((v.value.canvas.widgets || []).map((x: any) => x.id));
  let i = 1; while (ids.has(`${t}${i}`)) i++;
  return `${t}${i}`;
}
function add(t: string) {
  const [ww, hh] = SIZE[t];
  const last = sel.value && w.value ? w.value.props.equipment : (eqs.value[0]?.id || null);
  const x = { id: nextId(t), type: t, x: 40, y: 40, w: ww, h: hh,
    props: t === 'text' ? { text: $t('eamScada.newText'), fontSize: 24, color: '#e6f1ff' } : BOUND.includes(t) ? { equipment: last, path: '', decimals: 1, hours: 2, lo: 0, hi: 100 }
      : t === 'rect' ? { color: '#13263d', border: '#2e5b8a' } : t === 'hotspot' ? { label: '', link: '', device: null } : { src: '' } };
  v.value.canvas.widgets.push(x);
  if (last) loadPts(last);
  sel.value = x.id; dirty.value = true;
}
function dup() {
  if (!w.value) return;
  const x = JSON.parse(JSON.stringify(w.value)); x.id = nextId(x.type); x.x += 20; x.y += 20;
  v.value.canvas.widgets.push(x); sel.value = x.id; dirty.value = true;
}
function front() {
  const arr = v.value.canvas.widgets, i = arr.findIndex((x: any) => x.id === sel.value);
  if (i >= 0) { arr.push(arr.splice(i, 1)[0]); dirty.value = true; }
}
function remove() {
  v.value.canvas.widgets = v.value.canvas.widgets.filter((x: any) => x.id !== sel.value);
  sel.value = null; dirty.value = true;
}
// IoT device property binding (smartmom/iot): devices from /api/iot/devices, properties from the device's thing model
const devs = ref<any[]>([]), devTsl = ref<Record<number, any[]>>({});
async function loadDevTsl(did: number) {
  if (!did || devTsl.value[did]) return;
  const r = await get(`/api/iot/devices/${did}`, true).catch(() => null);
  if (r) devTsl.value = { ...devTsl.value, [did]: r.tsl.properties };
}
const propsOf = (did: number) => devTsl.value[did] || [];
function pickDev(did: number) { loadDevTsl(did); dirty.value = true; }
function setPropUnit(pid: string) {
  const p = propsOf(w.value?.props.device).find((x: any) => x.id === pid);
  if (w.value && p) {
    if (p.unit && !w.value.props.unit) w.value.props.unit = p.unit;
    if (!w.value.props.label) w.value.props.label = p.name;
    if (p.min !== undefined && p.max !== undefined) { w.value.props.lo = p.min; w.value.props.hi = p.max; }
  }
  dirty.value = true;
}
function setBind(mode: string) {
  if (!w.value) return;
  if (mode === 'dev') { w.value.props.device = devs.value[0]?.id || null; w.value.props.prop = ''; if (w.value.props.device) loadDevTsl(w.value.props.device); }
  else { delete w.value.props.device; delete w.value.props.prop; }
  dirty.value = true;
}
async function save() {
  saving.value = true;
  try {
    const b = v.value;
    await put(`/api/e/scada_view/${id}`, { name: b.name, kind: b.kind, width: b.width, height: b.height, bg: b.bg, refresh_s: b.refresh_s, description: b.description,
      status: b.status, canvas: b.canvas });
    dirty.value = false;
    ElMessage.success($t('eamScada.saved'));
    data.value = await get(`/api/eam/scada/${id}/data`);
  } finally { saving.value = false; }
}
async function saveRun() { await save(); router.push(`/eam/scada/${id}`); }
function key(ev: KeyboardEvent) {
  const tag = (ev.target as HTMLElement)?.tagName;
  if (sel.value && (ev.key === 'Delete') && !['INPUT', 'TEXTAREA'].includes(tag)) remove();
}
onMounted(async () => {
  eqs.value = (await get('/api/e/equipment?size=500')).items;
  devs.value = (await get('/api/iot/devices', true).catch(() => ({ items: [] }))).items;
  await load();
  window.addEventListener('keydown', key);
});
onUnmounted(() => window.removeEventListener('keydown', key));
</script>

<style scoped>
.ed { display: grid; grid-template-columns: 150px minmax(0, 1fr) 300px; gap: 12px; align-items: start; }
@media (max-width: 1200px) { .ed { grid-template-columns: minmax(0, 1fr); } }
.pal :deep(.el-button + .el-button) { margin-left: 0; }
.pb { width: 100%; margin-bottom: 6px; }
.mid { background: #08111d; border-radius: 8px; padding: 8px; min-width: 0; }
.n2 { width: 96px; margin-right: 6px; }
</style>
