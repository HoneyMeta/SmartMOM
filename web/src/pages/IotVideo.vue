<template>
  <div class="page" data-test="iot-video">
    <HmPageHead :title="$t('iotNav.video')" :sub="$t('iot.videoSub')">
      <el-segmented v-model="cols" size="small" :options="[1, 2, 3, 4].map((n) => ({ label: $t('iot.colsN', [n]), value: n }))" />
      <el-button @click="router.push('/e/thing_video')"><el-icon><Setting /></el-icon>{{ $t('iot.manageChannels') }}</el-button>
    </HmPageHead>
    <div class="grid-v" :style="{ gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))` }">
      <HmCard v-for="v in enabled" :key="v.id" :data-test="`iot-video-${v.code}`">
        <template #title><b>{{ v.name }}</b></template>
        <template #actions><el-button link size="small" @click="refs[v.id]?.reload()"><el-icon><Refresh /></el-icon></el-button>
          <el-button link size="small" @click="refs[v.id]?.fullscreen()"><el-icon><FullScreen /></el-icon></el-button></template>
        <VideoPlayer :ref="(el: any) => (refs[v.id] = el)" :ch="v" :player="player" />
        <div class="meta small t3">
          <span>{{ enumLab('thing_video', 'stype', v.stype) }}</span><span v-if="v.location">· {{ v.location }}</span>
          <el-button v-if="v.equipment" link size="small" @click="router.push(`/e/equipment?id=${v.equipment}`)">{{ v.equipment__label }}</el-button>
          <el-button v-if="v.device" link size="small" @click="router.push(`/iot/devices/${v.device}`)">{{ v.device__label }}</el-button>
        </div>
      </HmCard>
    </div>
    <HmEmpty v-if="data && !enabled.length" :title="$t('iot.noVideo')" :desc="$t('iot.noVideoDesc')" />
    <p class="small t3 mt">{{ $t('iot.videoNote') }}</p>
  </div>
</template>

<script setup lang="ts">
// Camera channels (/iot/video): a wall of players (HLS / HTTP-FLV / MP4 / MJPEG / camera web page) linked to equipment and IoT devices. Channels are
// maintained in the generic list /e/thing_video. No streaming server or GB28181 here: the URL must already be playable in a browser.
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get } from '../api';
import VideoPlayer from '../iot/VideoPlayer.vue';
import { enumLab } from '../iot/common';

const router = useRouter();
const data = ref<any>(null), cols = ref(2), refs = ref<Record<number, any>>({});
const enabled = computed(() => (data.value?.items || []).filter((v: any) => v.enabled !== false));
const player = computed(() => data.value?.player || { hls_js: '', flv_js: '' });
onMounted(async () => { data.value = await get('/api/iot/videos'); });
</script>

<style scoped>
.grid-v { display: grid; gap: 12px; }
.meta { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; margin-top: 6px; }
</style>
