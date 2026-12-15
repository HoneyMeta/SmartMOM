<template>
  <!-- Presenter panel (presentation mode): docked at the bottom of the window, collapsible to one line; large text for a projector.
       The page above stays usable; the spotlight and its caption are drawn by the tour overlay (../TourOverlay.vue). -->
  <div v-if="show" ref="root" class="pp" :class="{ col: collapsed }" :style="{ '--pp-k': String(pres.prefs.scale || 1) }" role="region" :aria-label="$t('present.badge')"
    data-test="present-panel" :data-route="pres.route" :data-step="on ? tour.i : -1" :data-step-id="cur?.id || ''" :data-finished="tour.finished ? 1 : 0">
    <div class="pp-bar">
      <span class="pp-badge"><i class="dot" aria-hidden="true" />{{ $t('present.badge') }}</span>
      <button class="pp-route" :title="$t('present.outline')" data-test="present-route" @click="openOutline">{{ routeTitle }}</button>
      <span v-if="chapter && !collapsed" class="pp-ch">› {{ chapter }}</span>
      <b v-if="collapsed && cur" class="pp-t1" data-test="present-title-1">{{ cur.title }}</b>
      <span class="grow" />
      <span v-if="loc && !collapsed" class="pp-loc" :title="loc" data-test="present-loc">{{ $t('present.where') }}{{ loc }}</span>
      <span v-if="on" class="pp-n hm-num" data-test="present-count">{{ $t('present.stepN', [Math.min(tour.i + 1, total), total]) }}</span>
      <span v-if="on" class="pp-prog" aria-hidden="true"><i :style="{ width: pct + '%' }" /></span>
      <template v-if="collapsed && on">
        <button class="pp-ib" :disabled="!tour.i" :title="$t('present.prev')" :aria-label="$t('present.prev')" data-test="present-prev-1" @click="prevStep">◀</button>
        <button class="pp-ib" :title="$t('present.next')" :aria-label="$t('present.next')" data-test="present-next-1" @click="nextStep">▶</button>
      </template>
      <button class="pp-ib" data-test="present-outline" @click="openOutline">{{ $t('present.outline') }}</button>
      <template v-if="!collapsed">
        <button class="pp-ib" :title="$t('present.smaller')" :aria-label="$t('present.smaller')" data-test="present-smaller" @click="zoom(-0.1)">A−</button>
        <button class="pp-ib" :title="$t('present.larger')" :aria-label="$t('present.larger')" data-test="present-larger" @click="zoom(0.1)">A+</button>
      </template>
      <button class="pp-ib" :title="collapsed ? $t('present.expand') : $t('present.collapse')" data-test="present-collapse" @click="setPrefs({ collapsed: !collapsed })">
        {{ collapsed ? $t('present.expand') : $t('present.collapse') }}</button>
      <button class="pp-ib x" :title="$t('present.close')" :aria-label="$t('present.close')" data-test="present-close" @click="close">✕</button>
    </div>

    <div v-if="!collapsed" class="pp-body">
      <div v-if="pres.error && !on" class="pp-main"><p class="pp-say">{{ $t('present.loadFail', [pres.error]) }}</p>
        <button class="pp-b pri" @click="retry">{{ $t('present.retry') }}</button></div>
      <div v-else-if="!on" class="pp-main"><p class="pp-say muted">{{ $t('present.loading') }}</p></div>
      <template v-else-if="tour.finished">
        <div class="pp-main" data-test="present-done">
          <h3>{{ $t('present.done') }}</h3>
          <p class="pp-say">{{ tour.def?.outro || $t('present.doneSay') }}</p>
        </div>
        <div class="pp-nav">
          <button class="pp-b pri" data-test="present-again" @click="restart">{{ $t('present.again') }}</button>
          <button class="pp-b" @click="openOutline">{{ $t('present.outline') }}</button>
          <button class="pp-b" @click="switchRoute(other)">{{ other === 'main' ? $t('present.routeMain') : $t('present.routeFull') }}</button>
        </div>
      </template>
      <template v-else-if="cur">
        <div class="pp-main">
          <h3 data-test="present-title">{{ cur.title }}</h3>
          <p class="pp-say" data-test="present-say">{{ say }}</p>
          <div v-if="tour.note" class="pp-note" data-test="present-note">{{ tour.note }}</div>
          <div v-if="cur.ai" class="pp-note ai" data-test="present-ai-note">{{ $t('present.aiNote') }}</div>
          <div v-if="!isZh" class="pp-lang" data-test="present-zh-only">{{ $t('present.zhOnly') }}</div>
        </div>
        <ol v-if="cur.points?.length" class="pp-pts" :aria-label="$t('present.points')" data-test="present-points">
          <li v-for="(p, k) in cur.points" :key="k" :class="{ on: k === tour.spot }" :data-test="'present-point-' + k" @click="pickPoint(k)">
            <span class="no hm-num">{{ k + 1 }}</span><span>{{ p.text }}</span></li>
        </ol>
        <div class="pp-nav">
          <button class="pp-b" :disabled="!tour.i" data-test="present-prev" @click="prevStep">◀ {{ $t('present.prev') }}</button>
          <button class="pp-b pri" data-test="present-next" @click="nextStep">{{ $t('present.next') }} ▶</button>
          <button v-if="cur.points?.length > 1" class="pp-l" data-test="present-hold" @click="tour.spotHold = !tour.spotHold">{{ tour.spotHold ? $t('present.playSpot') : $t('present.holdSpot') }}</button>
          <span class="pp-keys">{{ $t('present.keysShort') }}</span>
        </div>
      </template>
    </div>

    <el-drawer v-model="pres.outline" :title="$t('present.outline')" direction="rtl" :size="drawerW" append-to-body :z-index="3400" class="pp-drawer" data-test="present-outline-drawer">
      <el-segmented v-model="olRoute" :options="ROUTES.map((r) => ({ label: r === 'main' ? $t('present.routeMain') : $t('present.routeFull'), value: r }))" class="ol-seg" data-test="present-ol-route" />
      <el-input v-model="olQ" :placeholder="$t('present.searchOutline')" clearable class="ol-q" data-test="present-ol-search" />
      <div class="ol" data-test="present-ol-list">
        <a v-for="r in olRows" :key="r.id" class="ol-r" :class="['l' + r.level, { cur: olRoute === pres.route && on && r.i === tour.i && r.level === leafLevel }]"
          :data-test="'present-ol-' + r.i + '-' + r.level" href="#" @click.prevent="pick(r)">
          <span v-if="r.level === leafLevel" class="ol-n hm-num">{{ r.i + 1 }}</span>{{ r.title }}</a>
      </div>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { $t, isZh } from '../../i18n';
// Mounted once in App.vue (outside the shell, so it also stays on the full-screen pages: workstation terminal, phone, shop-floor display).
// Its height is published as --hm-present-h: the shell (Layout.vue) shrinks by it and dialogs / drawers stop above it.
import { ElMessage } from 'element-plus';
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useRoute } from 'vue-router';
import { session } from '../../api';
import { stopTour, tour } from '../engine';
import { initPresent, jump, locOf, nextStep, onPresentKey, outline, pickPoint, pres, prevStep, restart, ROUTES, sayOf, setEnabled, setPrefs, startRoute, stepRoute, switchRoute,
  type OutlineRow, type RouteKey } from './present';

const route = useRoute();
const root = ref<HTMLElement | null>(null);
const on = computed(() => tour.on && tour.def?.kind === 'present');
const show = computed(() => !!session.user && pres.enabled && !route.path.startsWith('/login'));
const collapsed = computed(() => !!pres.prefs.collapsed);
const cur = computed<any>(() => (on.value && !tour.finished ? tour.def.steps[tour.i] : null));
const total = computed(() => (on.value ? tour.def.steps.length : 0));
const pct = computed(() => (total.value ? Math.round((Math.min(tour.i + 1, total.value) / total.value) * 100) : 0));
const routeTitle = computed(() => (pres.route === 'main' ? $t('present.routeMain') : $t('present.routeFull')));
const chapter = computed(() => (cur.value ? (cur.value.ol || []).filter((x: string) => x && x !== cur.value.title).join(' › ') : ''));
const say = computed(() => (route.fullPath, sayOf(cur.value)));
const loc = computed(() => (route.fullPath, cur.value ? locOf(route.fullPath) || locOf(cur.value._route || stepRoute(tour.def, tour.i)) : ''));
const other = computed<RouteKey>(() => (pres.route === 'main' ? 'full' : 'main'));
const drawerW = computed(() => (innerWidth < 700 ? '100%' : '460px'));

function zoom(d: number) { setPrefs({ scale: Math.round(Math.min(1.6, Math.max(0.8, (pres.prefs.scale || 1) + d)) * 10) / 10 }); }
async function close() {
  await setEnabled(false);
  ElMessage.info({ message: $t('present.offToast'), duration: 3000 });
}
function retry() { pres.error = ''; startRoute(pres.route); }

// Contents drawer: both routes, filtered by a search box; the spotlight pauses while it is open
const olRoute = ref<RouteKey>(pres.route), olQ = ref('');
const leafLevel = computed(() => (olRoute.value === 'main' ? 2 : 3));
const olAll = ref<OutlineRow[]>([]);
// the running route's outline matches the running steps; the other route is rebuilt from the current menu
const olOf = (r: RouteKey) => outline(r, !(on.value && tour.def?.key === 'present:' + r));
function openOutline() { olRoute.value = pres.route; olAll.value = olOf(olRoute.value); pres.outline = true; }
watch(olRoute, (r) => { olAll.value = olOf(r); });
watch(() => pres.outline, (v) => { tour.pause = v; });
const olRows = computed(() => {
  const q = olQ.value.trim().toLowerCase();
  return q ? olAll.value.filter((r) => r.title.toLowerCase().includes(q)) : olAll.value;
});
function pick(r: OutlineRow) {
  pres.outline = false;
  jump(olRoute.value, r.i);
}

// Publish the panel height (the shell shrinks by it) while it is shown
let ro: ResizeObserver | null = null;
function publish() {
  const h = show.value && root.value ? Math.ceil(root.value.getBoundingClientRect().height) : 0;
  document.documentElement.style.setProperty('--hm-present-h', h + 'px');
  document.documentElement.classList.toggle('hm-presenting', h > 0);
}
watch([show, root], () => {
  ro?.disconnect();
  if (root.value) { ro = new ResizeObserver(publish); ro.observe(root.value); }
  publish();
}, { flush: 'post' });

// Sign-in: load this user's state once and resume; sign-out: stop
let inited = '';
watch(() => [session.user?.username, route.path] as const, ([u, p]) => {
  if (!u) { inited = ''; if (tour.def?.kind === 'present') stopTour(); return; }
  if (inited === u || String(p).startsWith('/login')) return;
  inited = u;
  initPresent();
}, { immediate: true });

onMounted(() => window.addEventListener('keydown', onPresentKey));
onBeforeUnmount(() => { window.removeEventListener('keydown', onPresentKey); ro?.disconnect(); });
</script>

<style scoped>
.pp { position: fixed; left: 0; right: 0; bottom: 0; z-index: 3200; --k: var(--pp-k, 1); background: #fffdf7; border-top: 3px solid #f59e0b;
  box-shadow: 0 -6px 24px rgba(15, 27, 45, .16); font-family: var(--hm-font); color: var(--hm-text); display: flex; flex-direction: column; max-height: 40vh; }
.pp-bar { display: flex; align-items: center; gap: 8px; min-height: 40px; padding: 4px 12px; font-size: calc(14px * var(--k)); border-bottom: 1px solid #f3e3bd; flex: none; flex-wrap: nowrap; overflow: hidden; }
.col .pp-bar { border-bottom: 0; }
.pp-badge { display: inline-flex; align-items: center; gap: 6px; font-weight: 700; color: #b45309; white-space: nowrap; }
.pp-badge .dot { width: 9px; height: 9px; border-radius: 50%; background: #f59e0b; box-shadow: 0 0 0 3px rgba(245, 158, 11, .25); }
.pp-route { border: 0; background: none; font: inherit; font-weight: 600; color: var(--hm-text); cursor: pointer; padding: 0 2px; white-space: nowrap; }
.pp-route:hover { color: var(--hm-primary); }
.pp-ch { color: var(--hm-text-2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; max-width: 40%; }
.pp-t1 { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pp-loc { color: var(--hm-text-3); font-size: .9em; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 34%; }
.pp-n { font-weight: 700; white-space: nowrap; }
.pp-prog { width: 90px; height: 6px; border-radius: 3px; background: #f3e3bd; overflow: hidden; flex: none; }
.pp-prog i { display: block; height: 100%; background: #f59e0b; transition: width .3s var(--hm-ease); }
.pp-ib { border: 1px solid #e7d3a6; background: #fff; color: var(--hm-text); border-radius: 6px; height: calc(28px * var(--k)); padding: 0 10px; font: inherit; font-size: .92em; cursor: pointer; white-space: nowrap; flex: none; }
.pp-ib:hover:not(:disabled) { border-color: #f59e0b; color: #b45309; }
.pp-ib:disabled { opacity: .4; cursor: default; }
.pp-ib.x { padding: 0 8px; }
.grow { flex: 1; }
.pp-body { display: grid; grid-template-columns: minmax(0, 1fr) minmax(240px, 34%) auto; gap: 16px; padding: 8px 16px 10px; overflow: auto; min-height: 0; }
.pp-main h3 { margin: 0 0 4px; font-size: calc(23px * var(--k)); line-height: 1.3; font-weight: 700; }
.pp-say { margin: 0; font-size: calc(18px * var(--k)); line-height: 1.7; color: #1f2937; white-space: pre-line; }
.pp-say.muted { color: var(--hm-text-3); }
.pp-note { margin-top: 8px; font-size: calc(15px * var(--k)); color: #92400e; background: #fef3c7; border-radius: 6px; padding: 6px 10px; }
.pp-note.ai { color: #5b21b6; background: #ede9fe; }
.pp-lang { margin-top: 6px; font-size: calc(13px * var(--k)); color: var(--hm-text-3); }
.pp-pts { margin: 0; padding: 0; list-style: none; display: flex; flex-direction: column; gap: 3px; font-size: calc(15px * var(--k)); line-height: 1.45; }
.pp-pts li { display: flex; gap: 8px; align-items: flex-start; padding: 4px 10px; border-radius: 8px; cursor: pointer; border: 1px solid transparent; color: var(--hm-text-2); }
.pp-pts li:hover { background: #fff7e6; }
.pp-pts li.on { background: #fef3c7; border-color: #f59e0b; color: #1f2937; font-weight: 600; }
.pp-pts .no { flex: none; width: 1.5em; height: 1.5em; border-radius: 50%; background: #f3e3bd; color: #92400e; display: inline-flex; align-items: center; justify-content: center; font-size: .8em; margin-top: .15em; }
.pp-pts li.on .no { background: #f59e0b; color: #fff; }
.pp-nav { display: flex; flex-direction: column; gap: 8px; align-items: stretch; justify-content: flex-start; min-width: calc(150px * var(--k)); }
.pp-b { border: 1px solid #e7d3a6; background: #fff; color: var(--hm-text); border-radius: 10px; height: calc(46px * var(--k)); padding: 0 18px; font: inherit; font-size: calc(18px * var(--k)); font-weight: 600; cursor: pointer; }
.pp-b:hover:not(:disabled) { border-color: #f59e0b; color: #b45309; }
.pp-b:disabled { opacity: .4; cursor: default; }
.pp-b.pri { background: #f59e0b; border-color: #f59e0b; color: #fff; }
.pp-b.pri:hover { background: #d97706; color: #fff; }
.pp-l { border: 0; background: none; color: var(--hm-text-3); font: inherit; font-size: calc(13px * var(--k)); cursor: pointer; text-decoration: underline; }
.pp-keys { font-size: calc(12px * var(--k)); color: var(--hm-text-3); text-align: center; }
.ol-seg { width: 100%; margin-bottom: 10px; }
.ol-q { margin-bottom: 10px; }
.ol { display: flex; flex-direction: column; }
.ol-r { display: block; padding: 4px 8px; border-radius: 6px; color: var(--hm-text-2); text-decoration: none; font-size: 14px; line-height: 1.5; }
.ol-r:hover { background: var(--hm-primary-soft); color: var(--hm-primary); text-decoration: none; }
.ol-r.l1 { font-weight: 700; color: var(--hm-text); margin-top: 10px; font-size: 15px; }
.ol-r.l2 { padding-left: 18px; font-weight: 600; color: var(--hm-text); }
.ol-r.l3 { padding-left: 34px; }
.ol-r.cur { background: #fef3c7; color: #92400e; font-weight: 700; }
.ol-n { display: inline-block; min-width: 2.6em; color: var(--hm-text-3); font-size: 12px; }
@media (max-width: 900px) {
  .pp-body { grid-template-columns: 1fr; }
  .pp-nav { flex-direction: row; flex-wrap: wrap; }
  .pp-loc, .pp-ch, .pp-prog { display: none; }
}
</style>

<style>
/* While presenting, dialogs and drawers end above the presenter panel */
html.hm-presenting .el-overlay { bottom: var(--hm-present-h, 0px); }
</style>
