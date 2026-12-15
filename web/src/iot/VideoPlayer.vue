<template>
  <div ref="box" class="vp" :class="{ fs: full }" data-test="iot-video-player">
    <iframe v-if="ch.stype === 'web'" :src="ch.url" class="media" allow="autoplay; fullscreen" referrerpolicy="no-referrer" />
    <img v-else-if="ch.stype === 'mjpeg'" :src="ch.url" class="media" alt="" />
    <video v-else ref="vid" class="media" muted autoplay playsinline controls :poster="ch.snapshot || undefined" />
    <div v-if="err" class="err small">{{ err }}</div>
  </div>
</template>

<script setup lang="ts">
// Camera channel player: HLS (.m3u8: native where the browser can, otherwise hls.js), HTTP-FLV (mpegts.js), MP4, MJPEG (<img>) or the camera / NVR web page
// (iframe). The player scripts are loaded on demand from the URLs in /api/iot/videos: by default the copies bundled in web/public/vendor/ (hls.js 1.5.20,
// mpegts.js 1.8.0, served by this server, no internet needed); system settings iot_hls_js / iot_flv_js override them. No streaming server here: the URL
// must already be playable by a browser.
import { onMounted, onUnmounted, ref, watch } from 'vue';
import { $t } from '../i18n';

const props = defineProps<{ ch: any; player: { hls_js: string; flv_js: string } }>();
const vid = ref<HTMLVideoElement>(), box = ref<HTMLElement>(), err = ref(''), full = ref(false);
let inst: any = null;
const loaded: Record<string, Promise<void>> = (window as any).__hmPlayerScripts || ((window as any).__hmPlayerScripts = {});
function script(url: string) {
  if (!loaded[url]) {
    loaded[url] = new Promise((res, rej) => {
      const s = document.createElement('script');
      s.src = url; s.async = true; s.onload = () => res(); s.onerror = () => rej(new Error(url));
      document.head.appendChild(s);
    });
  }
  return loaded[url];
}
async function start() {
  stop();
  err.value = '';
  const v = vid.value, ch = props.ch;
  if (!v || !ch?.url) return;
  try {
    if (ch.stype === 'hls') {
      if (v.canPlayType('application/vnd.apple.mpegurl')) { v.src = ch.url; return; }
      await script(props.player.hls_js);
      const Hls = (window as any).Hls;
      if (!Hls?.isSupported()) { err.value = $t('iot.videoNoHls'); return; }
      inst = new Hls(); inst.loadSource(ch.url); inst.attachMedia(v);
    } else if (ch.stype === 'flv') {
      await script(props.player.flv_js);
      const mp = (window as any).mpegts;
      if (!mp?.isSupported()) { err.value = $t('iot.videoNoFlv'); return; }
      inst = mp.createPlayer({ type: 'flv', isLive: true, url: ch.url }); inst.attachMediaElement(v); inst.load(); inst.play()?.catch?.(() => {});
    } else {
      v.src = ch.url;
    }
  } catch { err.value = $t('iot.videoScriptFail'); }
}
function stop() { try { inst?.destroy?.(); } catch { /* ignore */ } inst = null; }
function fullscreen() { box.value?.requestFullscreen?.(); }
function onFs() { full.value = document.fullscreenElement === box.value; }
defineExpose({ fullscreen, reload: start });
watch(() => [props.ch?.url, props.ch?.stype], start);
onMounted(() => { start(); document.addEventListener('fullscreenchange', onFs); });
onUnmounted(() => { stop(); document.removeEventListener('fullscreenchange', onFs); });
</script>

<style scoped>
.vp { position: relative; background: #05090f; border-radius: 6px; overflow: hidden; aspect-ratio: 16 / 9; }
.vp.fs { aspect-ratio: auto; }
.media { width: 100%; height: 100%; border: 0; object-fit: contain; display: block; background: #05090f; }
.err { position: absolute; left: 8px; bottom: 8px; right: 8px; color: #ffb3b3; background: rgba(0, 0, 0, .55); padding: 4px 8px; border-radius: 4px; }
</style>
