<template>
  <div ref="host" class="scada-host" :class="{ edit: editable }">
    <div class="scada" :style="{ width: W + 'px', height: H + 'px', background: view.bg || '#0f1b2d', transform: `scale(${scale})`, ...bgStyle }" data-test="scada-canvas"
         @pointerdown.self="emit('select', null)">
      <div v-for="w in widgets" :key="w.id" class="wg" :class="['t-' + w.type, { sel: editable && selected === w.id }]"
           :style="{ left: w.x + 'px', top: w.y + 'px', width: w.w + 'px', height: w.h + 'px' }" :data-wid="w.id"
           @pointerdown.stop="down($event, w, 'move')">
        <!-- text -->
        <div v-if="w.type === 'text'" class="txt" :style="{ fontSize: (w.props.fontSize || 18) + 'px', color: w.props.color || '#e6f1ff' }">{{ w.props.text }}</div>
        <!-- value -->
        <div v-else-if="w.type === 'value'" class="tile">
          <span class="lab">{{ lab(w) }}</span>
          <span class="val" :style="{ color: w.props.color || '#7fdbff' }">{{ num(w) }}<small>{{ isNum(w) ? w.props.unit || '' : '' }}</small></span>
        </div>
        <!-- lamp -->
        <div v-else-if="w.type === 'lamp'" class="tile row">
          <i class="lamp" :style="{ background: on(w) ? (w.props.onColor || '#2ecc40') : (w.props.offColor || '#5b6b80'), boxShadow: on(w) ? `0 0 12px ${w.props.onColor || '#2ecc40'}` : 'none' }" />
          <span class="lab">{{ lab(w) }}</span>
        </div>
        <!-- gauge -->
        <div v-else-if="w.type === 'gauge'" class="tile">
          <svg viewBox="0 0 100 62" class="gauge">
            <path d="M10 55 A40 40 0 0 1 90 55" class="g-bg" />
            <path d="M10 55 A40 40 0 0 1 90 55" class="g-fg" :style="{ stroke: w.props.color || '#39cccc', strokeDasharray: `${ratio(w) * 125.7} 200` }" />
            <text x="50" y="50" text-anchor="middle" class="g-v">{{ num(w) }}</text>
          </svg>
          <span class="lab">{{ lab(w) }} <small>{{ w.props.unit || '' }}</small></span>
        </div>
        <!-- bar -->
        <div v-else-if="w.type === 'bar'" class="tile">
          <span class="lab">{{ lab(w) }} <b>{{ num(w) }}{{ w.props.unit || '' }}</b></span>
          <div class="bar"><div :style="{ width: ratio(w) * 100 + '%', background: w.props.color || '#39cccc' }" /></div>
        </div>
        <!-- trend line -->
        <div v-else-if="w.type === 'chart'" class="tile chart">
          <span class="lab">{{ eqCode(w) }} {{ lab(w) }} · {{ w.props.hours || 2 }}h</span>
          <svg viewBox="0 0 300 100" preserveAspectRatio="none" class="line"><polyline :points="line(w)" :style="{ stroke: w.props.color || '#39cccc' }" /></svg>
        </div>
        <!-- image -->
        <img v-else-if="w.type === 'image'" :src="w.props.src" class="img" alt="" draggable="false" />
        <!-- shape -->
        <div v-else-if="w.type === 'rect'" class="rect" :style="{ background: w.props.color || '#13263d', borderColor: w.props.border || 'transparent' }" />
        <!-- equipment card -->
        <div v-else-if="w.type === 'equip'" class="tile eqc" :class="'s-' + (eqOf(w).status || 'offline')">
          <b>{{ eqOf(w).code || '—' }}</b><span class="lab">{{ eqOf(w).name || '' }}</span>
          <span class="small">{{ eqOf(w).health !== null && eqOf(w).health !== undefined ? $t('eamScada.healthN', [eqOf(w).health]) : '' }}</span>
        </div>
        <!-- hotspot: transparent clickable area over the background (run mode: opens props.link / the bound device) -->
        <div v-else-if="w.type === 'hotspot'" class="hot" :class="{ run: !editable, st: devState(w) }" :data-test="`scada-hot-${w.id}`"
             @click="!editable && emit('hotspot', w)"><span class="hl">{{ w.props.label || '' }}</span></div>
        <i v-if="editable && selected === w.id" class="rs" @pointerdown.stop="down($event, w, 'resize')" />
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../../i18n';
// SCADA canvas: renders scada_view.canvas widgets (text / value / lamp / gauge / bar / chart / image / rect / equip) scaled to the container width.
// editable = designer mode: click selects, drag moves, the corner handle resizes (10 px grid). data = /api/eam/scada/{id}/data (values / series / equipment).
import { computed, onMounted, onUnmounted, ref } from 'vue';

const props = withDefaults(defineProps<{ view: any; data?: any; editable?: boolean; selected?: string | null; fit?: 'width' | 'contain' }>(),
  { data: null, editable: false, selected: null, fit: 'width' });
const emit = defineEmits(['select', 'change', 'hotspot']);
const host = ref<HTMLElement>(), scale = ref(1);
const W = computed(() => +props.view.width || 1600), H = computed(() => +props.view.height || 900);
const widgets = computed<any[]>(() => (props.view.canvas?.widgets || []).filter((w: any) => w && typeof w === 'object'));
let ro: ResizeObserver | null = null;
function fitNow() {
  const el = host.value; if (!el) return;
  const sw = el.clientWidth / W.value;
  scale.value = props.fit === 'contain' ? Math.min(sw, (window.innerHeight - el.getBoundingClientRect().top - 8) / H.value) : sw;
  el.style.height = H.value * scale.value + 'px';
}
onMounted(() => { fitNow(); ro = new ResizeObserver(fitNow); if (host.value) ro.observe(host.value); });
onUnmounted(() => ro?.disconnect());
defineExpose({ refit: fitNow });

// binding: equipment + point path ("<equipment>|<path>") or an IoT device property ("dev:<device>|<property>", value from the device shadow)
const key = (w: any) => (w.props.device ? `dev:${w.props.device}|${w.props.prop}` : `${w.props.equipment}|${w.props.path}`);
const raw = (w: any) => props.data?.values?.[key(w)]?.value;
const lab = (w: any) => w.props.label || w.props.path || w.props.prop || '';
const isNum = (w: any) => { const v = raw(w); return typeof v === 'number' || (v !== null && v !== undefined && v !== '' && typeof v !== 'boolean' && Number.isFinite(Number(v))); };
function num(w: any) {
  const v = raw(w);
  if (v === null || v === undefined || v === '') return '—';
  const t = props.data?.values?.[key(w)]?.text;
  if (typeof v === 'boolean' || (t && !Number.isFinite(Number(v)))) return t ?? String(v);
  const n = Number(v);
  return Number.isFinite(n) ? n.toFixed(w.props.decimals ?? 1) : String(v);
}
const devState = (w: any) => (w.props.device ? Object.entries(props.data?.values || {}).find(([k]) => k.startsWith(`dev:${w.props.device}|`))?.[1] as any : null)?.state === 'offline';
const bgStyle = computed(() => { const u = props.view.canvas?.bgImage; return u ? { backgroundImage: `url("${String(u).replace(/"/g, '%22')}")`, backgroundSize: props.view.canvas?.bgFit || 'cover', backgroundPosition: 'center', backgroundRepeat: 'no-repeat' } : {}; });
function on(w: any) {
  const v = raw(w);
  if (v === false || String(v).toLowerCase() === 'false') return false;
  return v === true || (typeof v === 'number' && v > 0) || ['true', 'on', 'running', 'run', '1'].includes(String(v).toLowerCase()) || (Number(v) > 0);
}
function ratio(w: any) {
  const lo = +(w.props.lo ?? 0), hi = +(w.props.hi ?? 100), v = Number(raw(w));
  if (!Number.isFinite(v) || hi <= lo) return 0;
  return Math.max(0, Math.min(1, (v - lo) / (hi - lo)));
}
function line(w: any) {
  const s: any[] = props.data?.series?.[w.id] || [];
  const ys = s.map((p) => Number(p[1])).filter((v) => Number.isFinite(v));
  if (ys.length < 2) return '';
  const lo = Math.min(...ys), hi = Math.max(...ys), n = ys.length - 1;
  return ys.map((v, i) => `${(i / n) * 300},${96 - ((v - lo) / (hi - lo || 1)) * 92}`).join(' ');
}
const eqOf = (w: any) => props.data?.equipment?.[String(w.props.equipment)] || {};
const eqCode = (w: any) => eqOf(w).code || '';

// designer: move / resize on a 10 px grid
let drag: any = null;
const snap = (v: number) => Math.round(v / 10) * 10;
function down(ev: PointerEvent, w: any, mode: 'move' | 'resize') {
  if (!props.editable) return;
  emit('select', w.id);
  drag = { w, mode, x0: ev.clientX, y0: ev.clientY, x: w.x, y: w.y, ww: w.w, hh: w.h };
  window.addEventListener('pointermove', move);
  window.addEventListener('pointerup', up, { once: true });
}
function move(ev: PointerEvent) {
  if (!drag) return;
  const dx = (ev.clientX - drag.x0) / scale.value, dy = (ev.clientY - drag.y0) / scale.value, w = drag.w;
  if (drag.mode === 'move') { w.x = Math.max(0, Math.min(W.value - w.w, snap(drag.x + dx))); w.y = Math.max(0, Math.min(H.value - w.h, snap(drag.y + dy))); }
  else { w.w = Math.max(20, snap(drag.ww + dx)); w.h = Math.max(20, snap(drag.hh + dy)); }
}
function up() { window.removeEventListener('pointermove', move); if (drag) emit('change'); drag = null; }
</script>

<style scoped>
.scada-host { position: relative; width: 100%; overflow: hidden; }
.scada { position: absolute; left: 0; top: 0; transform-origin: 0 0; border-radius: 6px; overflow: hidden; color: #e6f1ff; font-family: inherit; }
.wg { position: absolute; box-sizing: border-box; }
.edit .wg { cursor: move; outline: 1px dashed rgba(127, 219, 255, .25); }
.edit .wg.sel { outline: 2px solid #7fdbff; z-index: 5; }
.rs { position: absolute; right: -6px; bottom: -6px; width: 12px; height: 12px; background: #7fdbff; border-radius: 2px; cursor: nwse-resize; }
.txt { width: 100%; height: 100%; display: flex; align-items: center; font-weight: 600; white-space: nowrap; overflow: hidden; }
.tile { width: 100%; height: 100%; box-sizing: border-box; padding: 10px 12px; border-radius: 8px; background: rgba(19, 38, 61, .85); border: 1px solid rgba(46, 91, 138, .6);
  display: flex; flex-direction: column; justify-content: center; gap: 4px; overflow: hidden; }
.tile.row { flex-direction: row; align-items: center; gap: 12px; }
.lab { font-size: 14px; color: #9fb3c8; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.val { font-size: 34px; font-weight: 700; font-variant-numeric: tabular-nums; line-height: 1.1; }
.val small { font-size: 14px; margin-left: 4px; color: #9fb3c8; font-weight: 400; }
.lamp { width: 26px; height: 26px; border-radius: 50%; flex: none; }
.gauge { width: 100%; flex: 1; min-height: 0; }
.g-bg, .g-fg { fill: none; stroke-width: 9; stroke-linecap: round; }
.g-bg { stroke: rgba(255, 255, 255, .12); }
.g-v { fill: #e6f1ff; font-size: 16px; font-weight: 700; }
.bar { height: 14px; border-radius: 7px; background: rgba(255, 255, 255, .1); overflow: hidden; }
.bar > div { height: 100%; border-radius: 7px; }
.chart .line { width: 100%; flex: 1; min-height: 0; }
.line polyline { fill: none; stroke-width: 2; vector-effect: non-scaling-stroke; }
.img { width: 100%; height: 100%; object-fit: contain; }
.rect { width: 100%; height: 100%; border: 2px solid transparent; border-radius: 8px; box-sizing: border-box; }
.hot { width: 100%; height: 100%; border-radius: 8px; box-sizing: border-box; }
.edit .hot { border: 2px dashed rgba(255, 200, 80, .7); background: rgba(255, 200, 80, .08); }
.hot.run { cursor: pointer; }
.hot.run:hover { background: rgba(127, 219, 255, .12); outline: 2px solid rgba(127, 219, 255, .6); }
.hot.st { box-shadow: inset 0 0 0 2px rgba(255, 65, 54, .7); }
.hl { position: absolute; left: 6px; top: 4px; font-size: 12px; color: #ffd27f; opacity: 0; }
.edit .hl, .hot.run:hover .hl { opacity: 1; }
.eqc { border-left: 6px solid #5b6b80; }
.eqc b { font-size: 20px; }
.eqc.s-running { border-left-color: #2ecc40; } .eqc.s-idle { border-left-color: #f0ad4e; } .eqc.s-down { border-left-color: #ff4136; } .eqc.s-setup { border-left-color: #0074d9; }
.small { font-size: 12px; color: #9fb3c8; }
</style>
