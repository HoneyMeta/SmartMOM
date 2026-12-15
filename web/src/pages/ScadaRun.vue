<template>
  <div :class="shared ? 'share' : 'page'" data-test="scada-run">
    <HmPageHead v-if="!shared" :title="d?.view?.name || $t('eamScada.title')" :sub="d ? $t('eamScada.runSub', [d.view.code, String(d.now).slice(11, 19), d.view.refresh_s || 5]) : ''">
      <el-button v-if="canEdit" @click="router.push(`/eam/scada/${id}/edit`)"><el-icon><Edit /></el-icon>{{ $t('eamScada.edit') }}</el-button>
      <el-button @click="full"><el-icon><FullScreen /></el-icon>{{ $t('eamScada.fullscreen') }}</el-button>
      <el-button @click="router.push('/eam/scada')">{{ $t('eamScada.list') }}</el-button>
    </HmPageHead>
    <div v-else class="bar"><b>{{ d?.view?.name }}</b><span>{{ d ? String(d.now).slice(0, 19) : '' }}</span></div>
    <div ref="box" class="box">
      <ScadaCanvas v-if="d" ref="cv" :view="d.view" :data="d" :fit="shared || fs ? 'contain' : 'width'" @hotspot="onHot" />
      <HmEmpty v-else-if="err" :title="err" />
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// SCADA / big-screen runner: /eam/scada/:id (signed in) and /scada/share/:token (share link, no sign-in, read-only). Polls the bound points every refresh_s seconds.
import { computed, onMounted, onUnmounted, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { call, get } from '../api';
import { can } from '../perm';
import ScadaCanvas from '../components/eam/ScadaCanvas.vue';

const route = useRoute(), router = useRouter();
const shared = computed(() => !!route.params.token);
const id = computed(() => String(route.params.id || ''));
const d = ref<any>(null), err = ref(''), box = ref<HTMLElement>(), cv = ref<any>(), fs = ref(false);
const canEdit = computed(() => can('iot.scada_view.update'));
let timer: any = null;
async function load() {
  try {
    d.value = shared.value ? await call('GET', `/api/eam/scada/public/${encodeURIComponent(String(route.params.token))}`, undefined, true) : await get(`/api/eam/scada/${id.value}/data`, true);
    err.value = '';
  } catch (e: any) { err.value = e.message || $t('eamScada.loadFail'); }
  clearTimeout(timer);
  timer = setTimeout(load, Math.max(2, +(d.value?.view?.refresh_s || 5)) * 1000);
}
// hotspot: open its link (or the bound IoT device); on a share link (no sign-in) hotspots do nothing
function onHot(w: any) {
  if (shared.value) return;
  const to = w.props?.link || (w.props?.device ? `/iot/devices/${w.props.device}` : '');
  if (!to) return;
  if (document.fullscreenElement) document.exitFullscreen?.();
  if (/^https?:/.test(to)) window.open(to, '_blank'); else router.push(to);
}
function full() {
  box.value?.requestFullscreen?.();
}
function onFs() { fs.value = !!document.fullscreenElement; setTimeout(() => cv.value?.refit(), 50); }
onMounted(() => { load(); document.addEventListener('fullscreenchange', onFs); });
onUnmounted(() => { clearTimeout(timer); document.removeEventListener('fullscreenchange', onFs); });
</script>

<style scoped>
.share { min-height: 100vh; background: #08111d; padding: 8px; box-sizing: border-box; }
.bar { display: flex; justify-content: space-between; color: #9fb3c8; padding: 2px 6px 8px; font-size: 13px; }
.bar b { color: #e6f1ff; }
.box { background: #08111d; border-radius: 8px; }
.box:fullscreen { padding: 8px; }
</style>
