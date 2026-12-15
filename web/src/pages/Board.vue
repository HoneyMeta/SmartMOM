<template>
  <!-- Board (page template): KPI tiles + charts over report datasets, auto refresh; /board lists them, /board/<code> shows one -->
  <div class="page board" :class="{ fs: full }" data-test="board-page">
    <template v-if="!code">
      <HmPageHead :title="$t('pboard.list')" :sub="$t('pboard.listSub')"><el-button @click="router.push('/e/board_def')">{{ $t('pboard.maintain') }}</el-button></HmPageHead>
      <HmEmpty v-if="loaded && !list.length" :title="$t('pboard.none')" :desc="$t('pboard.noneDesc')" />
      <div class="cards">
        <div v-for="b in list" :key="b.code" class="pc" :data-test="'board-open-' + b.code" @click="router.push(b.path)">
          <div class="pch"><el-icon><DataBoard /></el-icon><b>{{ b.name }}</b></div><div class="small muted">{{ b.desc }}</div>
        </div>
      </div>
    </template>
    <template v-else-if="d">
      <HmPageHead :title="d.name" :sub="d.desc">
        <template #meta><span class="small muted" data-test="board-at">{{ $t('pboard.updated0', [(d.at || '').slice(11, 19), left]) }}</span></template>
        <el-segmented v-model="period" :options="PERIODS" size="small" data-test="board-period" @change="load" />
        <el-button size="small" @click="load"><el-icon><Refresh /></el-icon></el-button>
        <el-button size="small" @click="toggleFull"><el-icon><FullScreen /></el-icon></el-button>
      </HmPageHead>
      <div class="tiles" data-test="board-tiles">
        <div v-for="t in d.tiles" :key="t.label" class="tile" :class="tone(t)" :data-test="'board-tile-' + t.label">
          <div class="tl">{{ t.label }}</div>
          <div class="tv"><b class="hm-num">{{ t.value ?? '—' }}</b><span class="tu">{{ t.unit }}</span></div>
          <div v-if="t.error" class="small err">{{ t.error }}</div>
        </div>
      </div>
      <div class="charts">
        <HmCard v-for="(ch, i) in d.charts" :key="i" :title="ch.title" :data-test="'board-chart-' + i">
          <ReportView v-if="ch.res && ch.res.rows?.length" :res="ch.res" :chart="ch.chart" :height="full ? 340 : 260" :title="ch.title" />
          <HmEmpty v-else compact :title="ch.error || $t('pboard.noData')" />
        </HmCard>
      </div>
    </template>
    <el-skeleton v-else :rows="6" animated />
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// Board: GET /api/ps/boards/<code>?period=… every refresh_s seconds (impl/procengine.py board()).
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { get } from '../api';
import ReportView from '../impl/ReportView.vue';

const route = useRoute(), router = useRouter();
const code = computed(() => String(route.params.code || ''));
const PERIODS = [{ label: $t('pboard.today'), value: 'today' }, { label: $t('pboard.d7'), value: '7d' }, { label: $t('pboard.d30'), value: '30d' }, { label: $t('pboard.all'), value: 'all' }];
const d = ref<any>(null), list = ref<any[]>([]), loaded = ref(false), period = ref(''), left = ref(0), full = ref(false);
let timer = 0;
function tone(t: any) {
  if (t.value == null || !t.good) return '';
  return t.good === 'down' ? (t.value > 0 ? 'warn' : 'good') : '';
}
async function load() {
  if (!code.value) { list.value = await get('/api/ps/boards'); loaded.value = true; return; }
  const r = await get(`/api/ps/boards/${code.value}` + (period.value ? `?period=${period.value}` : ''), true).catch(() => null);
  if (r) { d.value = r; if (!period.value) period.value = r.period; left.value = r.refresh_s; }
}
function tick() {
  if (!code.value || !d.value) return;
  left.value -= 1;
  if (left.value <= 0) load();
}
function toggleFull() {
  full.value = !full.value;
  try { if (full.value) document.documentElement.requestFullscreen?.(); else document.exitFullscreen?.(); } catch { /* not allowed */ }
}
watch(code, () => { d.value = null; period.value = ''; load(); });
onMounted(() => { load(); timer = window.setInterval(tick, 1000); });
onUnmounted(() => clearInterval(timer));
</script>

<style scoped>
.cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 12px; margin-top: var(--hm-gap); }
.pc { background: var(--hm-surface); border: 1px solid var(--hm-border); border-radius: var(--hm-r-lg); padding: 14px; cursor: pointer; display: flex; flex-direction: column; gap: 6px; }
.pc:hover { border-color: var(--hm-primary); } .pch { display: flex; gap: 8px; align-items: center; font-size: var(--hm-fs-lg); } .pch .el-icon { color: var(--hm-primary); }
.tiles { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 12px; margin: var(--hm-gap) 0; }
.tile { background: var(--hm-surface); border: 1px solid var(--hm-border); border-radius: var(--hm-r-lg); padding: 14px 16px; }
.tile.warn { border-color: rgba(220, 38, 38, .45); } .tile.warn .tv b { color: #dc2626; } .tile.good .tv b { color: #15a34a; }
.tl { font-size: var(--hm-fs-sm); color: var(--hm-text-2); } .tv { display: flex; align-items: baseline; gap: 4px; margin-top: 4px; }
.tv b { font-size: 36px; line-height: 1.1; } .tu { color: var(--hm-text-3); }
.charts { display: grid; grid-template-columns: repeat(auto-fit, minmax(420px, 1fr)); gap: var(--hm-gap); }
.fs { padding: 16px; } .err { color: var(--hm-fault-ink); } .small { font-size: var(--hm-fs-xs); } .muted { color: var(--hm-text-3); }
</style>
