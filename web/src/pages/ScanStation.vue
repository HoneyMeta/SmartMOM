<template>
  <!-- Scan station (process engine page template): steps defined in Process engine maintenance; PC /ps/run/<code>, PDA /m/ps/<code>, launcher /ps -->
  <div class="ps" :class="{ mob: mobile, page: !mobile }" data-test="scan-station">
    <template v-if="!code">
      <HmPageHead v-if="!mobile" :title="$t('pstation.launcher')" :sub="$t('pstation.launcherSub')">
        <el-button @click="router.push('/e/ps_process')">{{ $t('pstation.maintain') }}</el-button>
      </HmPageHead>
      <div v-else class="mbar"><button class="lnk" @click="router.push('/m')">‹ {{ $t('pstation.back') }}</button><b>{{ $t('pstation.launcher') }}</b></div>
      <HmEmpty v-if="loaded && !list.length" :title="$t('pstation.noStations')" :desc="$t('pstation.noStationsDesc')" />
      <div class="cards">
        <div v-for="p in list" :key="p.code" class="pc" :data-test="'ps-open-' + p.code" @click="router.push((mobile ? '/m/ps/' : '/ps/run/') + p.code)">
          <div class="pch"><el-icon><Aim /></el-icon><b>{{ p.name }}</b></div>
          <div class="small muted">{{ p.desc }}</div>
          <div class="chips"><span v-for="(s, i) in p.steps" :key="i" class="chip">{{ i + 1 }}. {{ s }}</span></div>
          <div v-if="p.bindings?.length" class="small muted">{{ $t('pstation.boundTo0', [p.bindings.map((b: any) => b.label).join(', ')]) }}</div>
        </div>
      </div>
    </template>

    <template v-else-if="v">
      <div v-if="mobile" class="mbar"><button class="lnk" @click="router.push('/m/ps')">‹ {{ $t('pstation.back') }}</button><b>{{ v.process.name }}</b></div>
      <HmPageHead v-else :title="v.process.name" :sub="v.process.desc">
        <template #meta><HmTag tone="neutral">{{ $t('pstation.stepOf01', [v.step.index, v.step.total]) }}</HmTag></template>
        <el-button size="small" data-test="ps-sound" @click="sound = !sound"><el-icon><component :is="sound ? 'Bell' : 'MuteNotification'" /></el-icon>{{ sound ? $t('pstation.soundOn') : $t('pstation.soundOff') }}</el-button>
        <el-button size="small" data-test="ps-reset" @click="reset"><el-icon><RefreshLeft /></el-icon>{{ $t('pstation.restart') }}</el-button>
      </HmPageHead>
      <div class="steps" data-test="ps-steps"><span v-for="(s, i) in v.steps" :key="s.key" class="st" :class="{ cur: s.cur }"><i>{{ i + 1 }}</i>{{ s.name }}</span></div>
      <div class="lay">
        <div class="main">
          <div class="panel" :class="last?.result || 'idle'" data-test="ps-panel">
            <div class="res" data-test="ps-result">{{ last ? RES[last.result] : $t('pstation.ready') }}</div>
            <div v-if="last" class="msg" data-test="ps-message">{{ last.message }}</div>
            <div v-if="last?.note" class="note">{{ last.note }}</div>
            <div v-if="last" class="val small">{{ $t('pstation.scanned01', [last.step, last.value]) }}</div>
          </div>
          <div class="prompt" data-test="ps-prompt"><el-icon><Aim /></el-icon>{{ v.step.prompt }}</div>
          <ScanInput ref="scanRef" big :placeholder="v.step.prompt" :hint="$t('pstation.hint')" data-test="ps-scan" @scan="onScan" />
          <div v-if="mobile" class="mact"><button class="btn" data-test="ps-reset" @click="reset">{{ $t('pstation.restart') }}</button><button class="btn" @click="sound = !sound">{{ sound ? $t('pstation.soundOn') : $t('pstation.soundOff') }}</button></div>
        </div>
        <div class="side">
          <div class="box" data-test="ps-display">
            <div v-for="d in v.display" :key="d.label" class="kv"><span class="k">{{ d.label }}</span><b class="v">{{ d.value }}</b></div>
            <HmEmpty v-if="!v.display.length" compact :title="$t('pstation.noInfo')" />
          </div>
          <div v-if="v.process.counters" class="cnt" data-test="ps-counters">
            <div class="c ok"><b class="hm-num">{{ v.counters.ok }}</b><span>OK</span></div>
            <div class="c ng"><b class="hm-num">{{ v.counters.ng }}</b><span>NG</span></div>
          </div>
          <div class="box hist" data-test="ps-history">
            <div class="hh small muted">{{ $t('pstation.recent') }}</div>
            <div v-for="h in v.history" :key="h.id" class="hr"><HmTag :tone="h.result === 'ng' ? 'bad' : h.result === 'ok' ? 'ok' : 'neutral'">{{ RES[h.result] }}</HmTag>
              <span class="hm-mono small">{{ h.value }}</span><span class="small muted ell">{{ h.message }}</span></div>
          </div>
        </div>
      </div>
    </template>
    <el-skeleton v-else :rows="6" animated />
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// Scan station: start a session, then every scan runs the current step on the server (procengine.scan): OK = green + short beep, NG = red + long buzz,
// the step's changes are rolled back and its NG actions logged. Works with a barcode scanner (keyboard wedge), the camera, or typing.
import { computed, nextTick, onMounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { call, get } from '../api';
import ScanInput from '../components/biz/ScanInput.vue';

const props = defineProps<{ mobile?: boolean }>();
const route = useRoute(), router = useRouter();
const mobile = computed(() => props.mobile || route.path.startsWith('/m/'));
const code = computed(() => String(route.params.code || ''));
const RES: Record<string, string> = { ok: 'OK', ng: 'NG', next: $t('pstation.next') };
const list = ref<any[]>([]), loaded = ref(false), v = ref<any>(null), scanRef = ref<any>(), busy = ref(false);
const last = computed(() => v.value?.last || null);
const sound = ref(true);
let ctx: AudioContext | null = null;

function beep(kind: string) {
  if (!sound.value || !v.value?.process?.sounds) return;
  try {
    ctx = ctx || new (window.AudioContext || (window as any).webkitAudioContext)();
    const tones = kind === 'ng' ? [[220, 0, 0.35], [180, 0.4, 0.45]] : kind === 'ok' ? [[880, 0, 0.12], [1320, 0.13, 0.12]] : [[660, 0, 0.08]];
    for (const [f, at, d] of tones) {
      const o = ctx.createOscillator(), g = ctx.createGain();
      o.type = kind === 'ng' ? 'sawtooth' : 'sine'; o.frequency.value = f;
      g.gain.value = 0.12; o.connect(g); g.connect(ctx.destination);
      o.start(ctx.currentTime + at); o.stop(ctx.currentTime + at + d);
    }
  } catch { /* no audio */ }
}
async function start() {
  v.value = null;
  v.value = await call('POST', '/api/ps/sessions', { process: code.value });
  focus();
}
function focus() { nextTick(() => scanRef.value?.focus?.()); }
async function onScan(val: string) {
  if (!v.value || busy.value) return;
  busy.value = true;
  try {
    v.value = await call('POST', `/api/ps/sessions/${v.value.session}/scan`, { value: val });
    beep(v.value.last?.result);
    scanRef.value?.set?.('');
  } finally { busy.value = false; focus(); }
}
async function reset() { if (v.value) { v.value = await call('POST', `/api/ps/sessions/${v.value.session}/reset`, {}); focus(); } }
async function load() {
  if (code.value) { await start(); return; }
  list.value = await get('/api/ps/processes'); loaded.value = true;
}
watch(code, load);
onMounted(load);
</script>

<style scoped>
.ps.mob { min-height: 100vh; background: var(--hm-bg, #f6f7f9); padding: 0 12px 16px; }
.mbar { display: flex; align-items: center; gap: 10px; padding: 12px 0; } .mbar b { font-size: 17px; }
.lnk { border: 0; background: none; color: var(--hm-primary); font-size: 15px; padding: 4px 0; cursor: pointer; }
.cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 12px; margin-top: var(--hm-gap); }
.pc { background: var(--hm-surface); border: 1px solid var(--hm-border); border-radius: var(--hm-r-lg); padding: 14px; cursor: pointer; display: flex; flex-direction: column; gap: 6px; }
.pc:hover { border-color: var(--hm-primary); } .pch { display: flex; gap: 8px; align-items: center; font-size: var(--hm-fs-lg); } .pch .el-icon { color: var(--hm-primary); }
.chips { display: flex; gap: 6px; flex-wrap: wrap; } .chip { font-size: var(--hm-fs-xs); padding: 2px 8px; border-radius: 999px; background: var(--hm-surface-2); border: 1px solid var(--hm-hairline); }
.steps { display: flex; gap: 8px; flex-wrap: wrap; margin: 10px 0; }
.st { display: inline-flex; align-items: center; gap: 6px; padding: 4px 12px 4px 4px; border-radius: 999px; border: 1px solid var(--hm-border); background: var(--hm-surface); font-size: var(--hm-fs-sm); color: var(--hm-text-2); }
.st i { font-style: normal; width: 20px; height: 20px; border-radius: 50%; background: var(--hm-surface-3, #e5e7eb); display: inline-flex; align-items: center; justify-content: center; font-size: 12px; }
.st.cur { border-color: var(--hm-primary); color: var(--hm-primary); font-weight: 600; } .st.cur i { background: var(--hm-primary); color: #fff; }
.lay { display: grid; grid-template-columns: 1fr 340px; gap: var(--hm-gap); align-items: start; }
.mob .lay { grid-template-columns: 1fr; }
.panel { border-radius: var(--hm-r-lg); padding: 26px 24px; min-height: 190px; display: flex; flex-direction: column; justify-content: center; gap: 8px; color: #fff; transition: background .15s; }
.panel.idle { background: #475569; } .panel.next { background: #2563eb; } .panel.ok { background: #15a34a; } .panel.ng { background: #dc2626; animation: ngflash .5s 2; }
@keyframes ngflash { 50% { background: #7f1d1d; } }
.res { font-size: 56px; font-weight: 800; line-height: 1; letter-spacing: 1px; } .mob .res { font-size: 44px; }
.msg { font-size: 22px; font-weight: 600; line-height: 1.35; } .mob .msg { font-size: 18px; }
.note { font-size: 13px; opacity: .9; } .val { opacity: .85; }
.prompt { display: flex; align-items: center; gap: 8px; font-size: 20px; font-weight: 600; margin: 16px 0 10px; color: var(--hm-text-1); } .prompt .el-icon { color: var(--hm-primary); }
.box { background: var(--hm-surface); border: 1px solid var(--hm-border); border-radius: var(--hm-r-lg); padding: 12px 14px; margin-bottom: 12px; }
.kv { display: flex; flex-direction: column; gap: 2px; padding: 6px 0; border-bottom: 1px solid var(--hm-hairline); } .kv:last-child { border-bottom: 0; }
.kv .k { font-size: var(--hm-fs-xs); color: var(--hm-text-3); } .kv .v { font-size: var(--hm-fs-md); }
.cnt { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-bottom: 12px; }
.cnt .c { border-radius: var(--hm-r-lg); padding: 12px; display: flex; flex-direction: column; align-items: center; background: var(--hm-surface); border: 1px solid var(--hm-border); }
.cnt .c b { font-size: 40px; line-height: 1.1; } .cnt .ok b { color: #15a34a; } .cnt .ng b { color: #dc2626; } .cnt span { font-size: var(--hm-fs-sm); color: var(--hm-text-2); }
.hist .hr { display: flex; gap: 8px; align-items: center; padding: 4px 0; } .hist .hm-mono { white-space: nowrap; } .hh { margin-bottom: 4px; } .ell { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mact { display: flex; gap: 10px; margin-top: 10px; } .btn { flex: 1; padding: 12px; border-radius: 10px; border: 1px solid var(--hm-border); background: var(--hm-surface); font-size: 15px; }
.small { font-size: var(--hm-fs-xs); } .muted { color: var(--hm-text-3); }
@media (max-width: 900px) { .lay { grid-template-columns: 1fr; } }
</style>
