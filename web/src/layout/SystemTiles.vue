<template>
  <!-- "All systems" (system menu scheme): one tile per system the user can see; kit systems appear once their industry template is applied -->
  <div class="sys-tiles" :class="{ compact }" data-test="sys-tiles">
    <section v-for="sec in sections" :key="sec.key" class="system-group">
      <div class="sh">{{ sec.label }}</div>
      <div class="grid">
        <button v-for="s in sec.items" :key="s.key" class="st" :class="{ cur: s.key === cur }" :data-sys="s.key" :title="s.desc" @click="pick(s)">
          <span class="si"><el-icon><component :is="s.icon" /></el-icon></span>
          <span class="sx"><b>{{ s.label }}</b><small v-if="!compact">{{ s.desc }}</small></span>
        </button>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { computed } from 'vue';
import { useRouter } from 'vue-router';
import { session } from '../api';
import { implState } from '../impl/state';
import { sys } from '../sysadmin';
import { curSystem, navState, setCurSystem, visibleSystems } from './nav';

defineProps<{ compact?: boolean }>();
const emit = defineEmits<{ picked: [key: string] }>();
const router = useRouter();
const PLATFORM = ['ai', 'open', 'sys'];
const list = computed(() => (session.user, session.meta, implState.packs, implState.modules, implState.content, sys.disabledNav, navState.cur, visibleSystems()));
const cur = computed(() => (navState.cur, list.value, curSystem()));
const sections = computed(() => [
  { key: 'biz', label: $t('navSys.secBusiness'), items: list.value.filter((s) => !s.kit && !PLATFORM.includes(s.key)) },
  { key: 'kit', label: $t('navSys.secKits'), items: list.value.filter((s) => !!s.kit) },
  { key: 'plat', label: $t('navSys.secPlatform'), items: list.value.filter((s) => PLATFORM.includes(s.key)) },
].filter((section) => section.items.length));
function pick(s: { key: string; first: string }) {
  setCurSystem(s.key);
  emit('picked', s.key);
  if (s.first) router.push(s.first);
}
</script>

<style scoped>
.sys-tiles { display: flex; flex-direction: column; gap: 12px; }
.sh { margin-bottom: 5px; font-size: var(--hm-fs-xs); font-weight: 600; color: var(--hm-text-2); }
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 204px), 1fr));
  gap: 1px;
  border: 1px solid var(--hm-border);
  border-radius: var(--hm-r-md);
  background: var(--hm-surface);
  overflow: hidden;
}
.compact { max-height: min(520px, 70dvh); overflow-y: auto; }
.compact .grid { grid-template-columns: repeat(auto-fit, minmax(min(100%, 166px), 1fr)); }
.st {
  display: flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
  min-height: 52px;
  padding: 8px 11px;
  border: 0;
  box-shadow: 0 0 0 1px var(--hm-border);
  background: var(--hm-surface);
  color: var(--hm-text);
  text-align: left;
  cursor: pointer;
  font: inherit;
  transition: background-color var(--hm-dur-1), color var(--hm-dur-1);
}
.compact .st { min-height: 40px; }
.st:hover { background: var(--hm-surface-3); }
.st:focus-visible { position: relative; z-index: 1; outline: 2px solid var(--hm-primary); outline-offset: -2px; }
.st.cur { background: var(--hm-primary-soft); color: var(--hm-primary-press); }
.si { display: inline-flex; flex: none; font-size: 17px; color: var(--hm-text-2); }
.st.cur .si { color: var(--hm-primary); }
.sx { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.sx b { font-size: var(--hm-fs-sm); font-weight: 600; line-height: 1.35; overflow-wrap: anywhere; }
.sx small { font-size: var(--hm-fs-xs); color: var(--hm-text-2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

@media (max-width: 700px) {
  .grid, .compact .grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .st:last-child:nth-child(odd) { grid-column: 1 / -1; }
  .st, .compact .st { min-height: 44px; padding: 6px 8px; }
  .sx small { display: none; }
}
</style>
