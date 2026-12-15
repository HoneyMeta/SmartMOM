<template>
  <div v-if="shown.length" class="ann" data-test="announcements">
    <div v-for="a in shown" :key="a.id" class="it" :class="a.level">
      <el-icon class="ic"><Bell v-if="a.level !== 'maint'" /><Tools v-else /></el-icon>
      <b>{{ a.title }}</b>
      <span v-if="a.level === 'maint'" class="small">{{ a.upcoming ? $t('announce.upcoming0', [fmt(a.start), fmt(a.end)]) : $t('announce.ongoing0', [fmt(a.end)]) }}</span>
      <span v-if="a.content" class="small muted ell">{{ a.content }}</span>
      <span class="grow" />
      <button class="x" :aria-label="$t('announce.dismiss')" @click="dismiss(a.id)"><el-icon><Close /></el-icon></button>
    </div>
  </div>
</template>

<script setup lang="ts">
// Top-of-page banner for system announcements and maintenance windows; dismissed ones stay hidden in this browser.
import { computed, ref } from 'vue';
import { sys } from '../sysadmin';

const K = 'hm_ann_dismissed';
const gone = ref<number[]>((() => { try { return JSON.parse(localStorage.getItem(K) || '[]'); } catch { return []; } })());
const shown = computed(() => sys.announcements.filter((a: any) => !gone.value.includes(a.id)));
const fmt = (s: string) => (s || '').slice(5, 16);
function dismiss(id: number) { gone.value = [...gone.value, id]; try { localStorage.setItem(K, JSON.stringify(gone.value.slice(-200))); } catch { /* */ } }
</script>

<style scoped>
.ann { display: flex; flex-direction: column; gap: 4px; margin-bottom: 8px; }
.it { display: flex; align-items: center; gap: 8px; padding: 6px 10px; border-radius: var(--hm-r-md); background: var(--hm-primary-soft); font-size: var(--hm-fs-sm); }
.it.warn { background: rgba(217, 130, 43, .12); } .it.maint { background: rgba(220, 38, 38, .08); }
.ic { color: var(--hm-text-2); } .ell { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 40vw; } .grow { flex: 1; }
.x { border: 0; background: transparent; cursor: pointer; color: var(--hm-text-3); display: grid; place-items: center; }
</style>
