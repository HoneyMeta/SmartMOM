<template>
  <!-- Presentation mode settings (System › Interface Settings › Presentation Mode): per user, stored on the server -->
  <div class="page" data-test="present-settings">
    <HmPageHead :title="$t('present.page')" :sub="$t('present.pageSub')" />
    <HmCard>
      <div class="sw">
        <el-switch :model-value="pres.enabled" size="large" :loading="busy" data-test="present-switch" @change="(v: any) => toggle(!!v)" />
        <div><b>{{ $t('present.switchLabel') }}</b>
          <div class="small muted">{{ pres.enabled ? $t('present.isOn') : $t('present.isOff') }}</div></div>
      </div>
      <div v-if="!isZh" class="small muted mt">{{ $t('present.zhOnly') }}</div>
    </HmCard>

    <div class="routes">
      <div v-for="r in ROUTES" :key="r" class="rc" :class="{ on: pres.route === r }" role="radio" tabindex="0" :aria-checked="pres.route === r" :data-test="'present-route-' + r"
        @click="chooseRoute(r)" @keydown.enter.space.prevent="chooseRoute(r)">
        <div class="rh"><span class="dot" :class="{ on: pres.route === r }" /><b>{{ r === 'main' ? $t('present.routeMain') : $t('present.routeFull') }}</b>
          <HmTag v-if="counts[r]" tone="neutral" class="hm-num">{{ $t('present.nSteps', [counts[r]]) }}</HmTag>
          <HmTag v-if="pres.route === r && pres.enabled" tone="ok">{{ $t('present.current') }}</HmTag></div>
        <p class="small muted">{{ r === 'main' ? $t('present.routeMainDesc') : $t('present.routeFullDesc') }}</p>
        <ol v-if="r === 'main' && chapters.length" class="small lst" data-test="present-chapters"><li v-for="c in chapters" :key="c.i">{{ c.title }}</li></ol>
        <div v-if="lastOf(r)" class="small last" :data-test="'present-last-' + r">{{ $t('present.resume', [lastOf(r)!.n, lastOf(r)!.title]) }}</div>
        <div class="acts" @click.stop>
          <el-button size="small" type="primary" :data-test="'present-start-' + r" @click="begin(r, 0)">{{ $t('present.startHere') }}</el-button>
          <el-button v-if="lastOf(r)" size="small" :data-test="'present-resume-' + r" @click="begin(r)">{{ $t('present.continue') }}</el-button>
        </div>
      </div>
    </div>

    <HmCard :title="$t('present.tipsTitle')">
      <ul class="tips">
        <li>{{ $t('present.tip1') }}</li><li>{{ $t('present.tip2') }}</li><li>{{ $t('present.tip3') }}</li><li>{{ $t('present.tip4') }}</li><li>{{ $t('present.tip5') }}</li>
      </ul>
      <div class="small scheme" data-test="present-scheme">{{ $t('present.schemeNote', [bySystem() ? $t('navSys.schemeSystem') : $t('navSys.schemeDomain')]) }}
        <el-button v-if="can('system.admin.ops')" link type="primary" size="small" @click="router.push('/system/nav-scheme')">{{ $t('present.schemeLink') }}</el-button></div>
      <div class="acts"><el-button size="small" data-test="present-reset" @click="reset">{{ $t('present.reset') }}</el-button></div>
    </HmCard>
  </div>
</template>

<script setup lang="ts">
import { $t, isZh } from '../i18n';
import { ElMessage } from 'element-plus';
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { bySystem } from '../layout/nav';
import { can } from '../perm';
import { buildRoute, loadContent, loadState, outline, pres, resetProgress, routeGuide, ROUTES, setEnabled, switchRoute, type RouteKey } from '../tour/present/present';

const router = useRouter();
const busy = ref(false);
const counts = computed(() => pres.counts);
const chapters = computed(() => (pres.content ? outline('main').filter((r) => r.level === 1) : []));
/** The step this user stopped at on a route (number and title), if any. */
function lastOf(r: RouteKey) {
  const id = pres.steps[r];
  if (!id || !pres.content) return null;
  const g = routeGuide(r), i = g ? g.steps.findIndex((s) => s.id === id) : -1;
  return g && i > 0 ? { n: i + 1, title: g.steps[i].title } : null;
}
async function toggle(v: boolean) {
  busy.value = true;
  try { await setEnabled(v); } finally { busy.value = false; }
}
async function chooseRoute(r: RouteKey) { await switchRoute(r); }
async function begin(r: RouteKey, at?: number) {
  if (!pres.enabled) await setEnabled(true, false);
  await switchRoute(r, at);
}
async function reset() { await resetProgress(); ElMessage.success($t('present.resetDone')); }
onMounted(async () => {
  if (!pres.ready) await loadState();
  try { await loadContent(); buildRoute('main'); buildRoute('full'); } catch { /* the panel shows the error */ }
});
</script>

<style scoped>
.sw { display: flex; align-items: center; gap: 14px; }
.mt { margin-top: 8px; }
.routes { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: var(--hm-sp-4); margin: var(--hm-sp-4) 0; }
.rc { border: 1px solid var(--hm-border); border-radius: var(--hm-r-lg); background: var(--hm-surface); padding: 14px 16px; cursor: pointer; transition: border-color var(--hm-dur-1); }
.rc:hover { border-color: var(--hm-primary); }
.rc.on { border-color: #f59e0b; box-shadow: 0 0 0 3px rgba(245, 158, 11, .18); }
.rh { display: flex; align-items: center; gap: 8px; }
.dot { width: 12px; height: 12px; border-radius: 50%; border: 2px solid var(--hm-border-strong); flex: none; }
.dot.on { border-color: #f59e0b; background: radial-gradient(#f59e0b 45%, transparent 50%); }
.lst { margin: 6px 0 0; padding-left: 20px; line-height: 1.7; }
.last { margin-top: 8px; color: #92400e; }
.acts { margin-top: 10px; display: flex; gap: 8px; }
.tips { margin: 0; padding-left: 20px; line-height: 1.9; }
.scheme { margin-top: 8px; color: var(--hm-text-2); }
</style>
