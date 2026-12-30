<template>
  <nav class="hm-nav" :class="{ collapsed }" :aria-label="$t('sideNav.mainMenu')" data-test="side-nav">
    <div v-if="!collapsed" class="search">
      <el-icon class="si"><Search /></el-icon>
      <input ref="inp" v-model="q" class="sq" :placeholder="$t('sideNav.filterMenu')" :aria-label="$t('sideNav.filterMenu')" data-test="nav-search" @keydown.enter.prevent="goFirst" @keydown.esc="q = ''" @keydown.down.prevent="focusFirst" />
      <kbd v-if="!q" class="kh">/</kbd>
      <button v-else class="clr" :aria-label="$t('aiDock.clear')" @click="q = ''"><el-icon><Close /></el-icon></button>
    </div>

    <el-scrollbar class="scroll">
      <!-- Search results -->
      <div v-if="!collapsed && q" class="results" data-test="nav-results">
        <!-- The full menu name always shows (wraps if long); beside it only the menu group, the whole path on hover -->
        <a v-for="it in hits" :key="it.path" class="item" :href="it.path" :class="{ active: isActive(it.path), off: off(it) }" :title="it.group ? `${it.group} › ${it.label}` : it.label" @click.prevent="go(it)">
          <span class="lbl" v-html="hl(it.label)" /><span class="grp">{{ it.group }}</span>
          <span class="fav" :class="{ on: isFav(it.path) }" role="button" :title="isFav(it.path) ? $t('sideNav.unfav') : $t('sideNav.addFav')" @click.stop.prevent="toggleFav(it)"><el-icon><StarFilled v-if="isFav(it.path)" /><Star v-else /></el-icon></span>
        </a>
        <div v-if="!hits.length" class="none">{{ $t('sideNav.noMatchingMenuItemsPress') }} <kbd>Ctrl</kbd>+<kbd>K</kbd> {{ $t('sideNav.toSearchRecordsOrAsk') }}</div>
      </div>

      <!-- Expanded -->
      <template v-else-if="!collapsed">
        <div v-if="sysMode && curSys" class="sys-h" data-test="nav-system">
          <button class="sys-b" :title="$t('navSys.switchSystem')" data-test="nav-system-switch" @click.stop="navState.switcher = true">
            <el-icon class="sys-i"><component :is="curSys.icon" /></el-icon><span class="sys-l">{{ curSys.label }}</span><el-icon class="sys-c"><Switch /></el-icon>
          </button>
          <a v-for="it in pinned" :key="it.path" class="item pin" :href="it.path" :class="{ active: isActive(it.path) }" @click.prevent="go(it)"><el-icon><House /></el-icon><span class="lbl">{{ it.label }}</span></a>
        </div>
        <!-- Favourite menu items (star on any item; saved per user on the server, /api/home/prefs/fav) -->
        <section v-if="favItems.length" class="grp-sec fav-sec" :class="{ open: !openSet.has('_fav_shut') }" data-test="nav-fav">
          <div class="fh"><button class="gh" :aria-expanded="!openSet.has('_fav_shut')" @click="toggle('_fav_shut')" @dragover.prevent @drop.prevent="dropFav('')">
            <el-icon class="gi fav-i"><StarFilled /></el-icon><span class="gl">{{ $t('sideNav.favorites') }}</span>
            <el-icon class="chev"><ArrowRight /></el-icon>
          </button>
          <button class="fm" :title="$t('favs.manage')" :aria-label="$t('favs.manage')" data-test="nav-fav-manage" @click="favOpen = true"><el-icon><Setting /></el-icon></button></div>
          <!-- Drag an item to change the order or put it into a group; the rest (groups, own names) is in the dialog -->
          <div v-show="!openSet.has('_fav_shut')" class="items">
            <template v-for="g in favGroups" :key="'fg:' + g.name">
              <button v-if="g.name" class="fg" :class="{ open: !openSet.has('_favg_' + g.name) }" :data-test="'nav-favg-' + g.name" @click="toggle('_favg_' + g.name)" @dragover.prevent @drop.prevent="dropFav(g.name)">
                <el-icon class="chev"><ArrowRight /></el-icon><span>{{ g.name }}</span></button>
              <a v-for="it in g.name && openSet.has('_favg_' + g.name) ? [] : g.items" :key="it.path" class="item" :href="it.path" draggable="true" :data-test="'nav-favi-' + it.path"
                :class="{ active: isActive(it.path), sub: !!g.name, 'd-up': dropAt.p === it.path && !dropAt.after, 'd-down': dropAt.p === it.path && dropAt.after }"
                :title="[it.own ? it.menu : '', it.group || ''].filter(Boolean).join(' \u00b7 ') || it.label" @click.prevent="go(it)"
                @dragstart="favDrag = it.path" @dragend="favDrag = dropAt.p = ''" @dragover.prevent="(e) => overFav(e, it.path)" @drop.prevent="dropFav(g.name, it.path)">
                <span class="lbl">{{ it.label }}</span>
                <span class="fav on" role="button" :title="$t('sideNav.unfav')" @click.stop.prevent="toggleFav(it)"><el-icon><StarFilled /></el-icon></span>
              </a>
            </template>
          </div>
        </section>
        <section v-for="g in nav" :key="g.key" class="grp-sec" :class="{ open: openSet.has(g.key), cur: g.key === curGroup }" :data-grp="g.key">
          <button class="gh" :aria-expanded="openSet.has(g.key)" @click="toggle(g.key)">
            <el-icon class="gi"><component :is="g.icon" /></el-icon><span class="gl">{{ g.label }}</span>
            <el-icon class="chev"><ArrowRight /></el-icon>
          </button>
          <div v-show="openSet.has(g.key)" class="items">
            <template v-for="(it, i) in g.items" :key="it.path">
              <div v-if="it.section && it.section !== g.items[i - 1]?.section" class="sec">{{ it.section }}</div>
              <a class="item" :href="it.path" :data-path="it.path" :class="{ active: isActive(it.path), off: off(it), dyn: it.dyn }" :title="off(it) ? offTitle(it) : ''" @click.prevent="go(it)">
                <span class="lbl">{{ it.label }}</span><el-icon v-if="off(it)" class="lock"><Lock /></el-icon>
                <span class="fav" :class="{ on: isFav(it.path) }" role="button" :data-test="'nav-fav-' + it.path" :title="isFav(it.path) ? $t('sideNav.unfav') : $t('sideNav.addFav')" @click.stop.prevent="toggleFav(it)"><el-icon><StarFilled v-if="isFav(it.path)" /><Star v-else /></el-icon></span>
              </a>
            </template>
          </div>
        </section>
      </template>

      <!-- Collapsed: icon rail + hover flyout -->
      <template v-else>
        <template v-if="sysMode">
          <button class="rail" :aria-label="$t('navSys.switchSystem')" :title="curSys?.label" @click="navState.switcher = true"><el-icon><component :is="curSys?.icon || 'Grid'" /></el-icon></button>
          <button v-for="it in pinned" :key="it.path" class="rail" :class="{ cur: isActive(it.path) }" :aria-label="it.label" :title="it.label" @click="go(it)"><el-icon><House /></el-icon></button>
        </template>
        <el-popover v-if="favItems.length" placement="right-start" :width="210" trigger="hover" :show-after="80" :hide-after="120" popper-class="hm-nav-pop" :offset="6">
          <template #reference>
            <button class="rail" :aria-label="$t('sideNav.favorites')" @click="go(favItems[0])"><el-icon><StarFilled /></el-icon></button>
          </template>
          <div class="pop-h">{{ $t('sideNav.favorites') }}</div>
          <template v-for="g in favGroups" :key="'fp:' + g.name">
            <div v-if="g.name && g.items.length" class="pop-sec">{{ g.name }}</div>
            <a v-for="it in g.items" :key="it.path" class="item" :href="it.path" :class="{ active: isActive(it.path) }" @click.prevent="go(it)"><span class="lbl">{{ it.label }}</span></a>
          </template>
        </el-popover>
        <el-popover v-for="g in nav" :key="g.key" placement="right-start" :width="210" trigger="hover" :show-after="80" :hide-after="120" popper-class="hm-nav-pop" :offset="6">
          <template #reference>
            <button class="rail" :class="{ cur: g.key === curGroup }" :aria-label="g.label" @click="go(g.items[0])"><el-icon><component :is="g.icon" /></el-icon></button>
          </template>
          <div class="pop-h">{{ g.label }}</div>
          <template v-for="(it, i) in g.items" :key="it.path">
            <div v-if="it.section && it.section !== g.items[i - 1]?.section" class="pop-sec">{{ it.section }}</div>
            <a class="item" :href="it.path" :class="{ active: isActive(it.path), off: off(it) }" @click.prevent="go(it)">
              <span class="lbl">{{ it.label }}</span><el-icon v-if="off(it)" class="lock"><Lock /></el-icon>
            </a>
          </template>
        </el-popover>
      </template>
    </el-scrollbar>

    <button class="fold" :aria-label="collapsed ? $t('sideNav.expandMenu') : $t('sideNav.collapseMenu')" :title="collapsed ? $t('sideNav.expandMenu') : $t('sideNav.collapseMenu')" data-test="nav-fold" @click="$emit('toggle')">
      <el-icon><Expand v-if="collapsed" /><Fold v-else /></el-icon><span v-if="!collapsed">{{ $t('sideNav.collapseMenu') }}</span>
    </button>
    <FavManager v-model="favOpen" :label="favLabel" />
  </nav>
</template>

<script setup lang="ts">
import { ElMessage } from 'element-plus';
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { aiOffText, aiOn } from '../ai';
import { session } from '../api';
import { $t } from '../i18n';
import { implState } from '../impl/state';
import { sys } from '../sysadmin';
import FavManager from './FavManager.vue';
import { changeFavs, FAV_MAX, favs, loadFavs, moveFav, type Fav } from './favs';
import { allNav, bySystem, curSystem, findNav, navState, pinnedNav, setCurSystem, systemForRoute, visibleNav, visibleSystems, type NavItem } from './nav';

const props = defineProps<{ collapsed: boolean }>();
// Menu filtered by permissions. System scheme: the current system's groups only, with the system name and the pinned home page on top
const deps = () => [session.user, session.meta, navState.scheme, navState.cur, implState.modules, implState.packs, implState.content, sys.disabledNav];
const nav = computed(() => (deps(), visibleNav()));
const sysMode = computed(() => bySystem());
const curSys = computed(() => (deps(), visibleSystems().find((s) => s.key === curSystem())));
const pinned = computed(() => (deps(), sysMode.value ? pinnedNav() : []));
const emit = defineEmits<{ toggle: []; navigate: [] }>();
const route = useRoute(), router = useRouter();
const q = ref(''), inp = ref<HTMLInputElement>();
const K = 'hm_nav_open';
const openSet = reactive(new Set<string>((() => { try { return JSON.parse(localStorage.getItem(K) || '["home","prod","quality","equip"]'); } catch { return ['home']; } })()));
const curGroup = computed(() => (deps(), findNav(bySystem() ? route.fullPath : route.path)?.groupKey || (route.path.startsWith('/agents') ? (bySystem() ? 'ai_auto' : 'ai') : '')));
watch(curGroup, (g) => { if (g && !openSet.has(g)) { openSet.add(g); save(); } }, { immediate: true });
// System scheme: a page of another system (Ctrl+K, a link) switches the menu to that system; a newly shown system opens its first group
watch(() => [route.fullPath, navState.scheme], () => { if (bySystem()) { const s = systemForRoute(route.fullPath); if (s) setCurSystem(s); } }, { immediate: true });
watch(() => (deps(), sysMode.value ? curSystem() : ''), (k) => { const gs = nav.value; if (k && gs.length && !gs.some((g) => openSet.has(g.key))) { openSet.add(gs[0].key); save(); } }, { immediate: true });
function save() { try { localStorage.setItem(K, JSON.stringify([...openSet])); } catch { /* */ } }
function toggle(k: string) { openSet.has(k) ? openSet.delete(k) : openSet.add(k); save(); }

// Favourite menu items (frequently used menus): favs.ts. The name shown is the user's own one, else the current menu name (language / renamed items),
// else the saved one if the item is not in the menu any more
type FavItem = NavItem & { group?: string; own?: boolean; menu?: string };
const favSet = computed(() => new Set(favs.items.map((x) => x.p)));
const isFav = (p: string) => favSet.value.has(p);
const byPath = computed(() => {
  const all = (deps(), allNav()) as any[], m = new Map(all.map((it) => [it.path, it]));
  for (const g of nav.value) for (const it of g.items) if (!m.has(it.path)) m.set(it.path, { ...it, group: g.label });
  return m;
});
const favLabel = (x: Fav) => byPath.value.get(x.p)?.label || x.l;
const favItem = (x: Fav): FavItem => ({ ...(byPath.value.get(x.p) || { path: x.p }), label: x.n || favLabel(x), own: !!x.n, menu: favLabel(x) }) as FavItem;
const favItems = computed(() => favs.items.map(favItem));
const favGroups = computed(() => ['', ...favs.groups].map((name) => ({ name, items: favs.items.filter((x) => (x.g || '') === name).map(favItem) })));
const favOpen = ref(false), favDrag = ref(''), dropAt = reactive({ p: '', after: false });
async function toggleFav(it: NavItem) {
  const had = isFav(it.path);
  if (!had && favs.items.length >= FAV_MAX) { ElMessage.warning($t('sideNav.favMax', [FAV_MAX])); return; }
  const okk = await changeFavs((items) => ({ items: had ? items.filter((x) => x.p !== it.path) : items.some((x) => x.p === it.path) ? items : [...items, { p: it.path, l: it.label }] }));
  if (!okk) ElMessage.error($t('sideNav.favFailed'));
  else if (!had && openSet.delete('_fav_shut')) save();          // open by default; shown again when something is added
}
function overFav(e: DragEvent, p: string) { const r = (e.currentTarget as HTMLElement).getBoundingClientRect(); dropAt.p = favDrag.value && favDrag.value !== p ? p : ''; dropAt.after = e.clientY > r.top + r.height / 2; }
async function dropFav(group: string, other?: string) {
  const p = favDrag.value, after = dropAt.after;
  favDrag.value = dropAt.p = '';
  if (p && !(await changeFavs((items) => ({ items: moveFav(items, p, group, other, after) })))) ElMessage.error($t('sideNav.favFailed'));
}
watch(() => session.user?.username, () => { loadFavs(); });

const isActive = (p: string) => (p.includes('?') ? route.fullPath === p : route.path === p) || (p === '/agents' && route.path.startsWith('/agents/'));
const off = (it: NavItem) => !!it.feature && !aiOn(it.feature);
const offTitle = (it: NavItem) => aiOffText(it.feature);
function go(it: NavItem) { q.value = ''; router.push(it.path); emit('navigate'); }

const norm = (s: string) => s.toLowerCase().replace(/\s+/g, '');
const hits = computed(() => {
  const k = norm(q.value);
  if (!k) return [];
  return (deps(), allNav()).map((it) => {
    const l = norm(it.label), kw = norm(it.kw || '') + norm(it.path) + norm(it.group);
    const score = l.startsWith(k) ? 3 : l.includes(k) ? 2 : kw.includes(k) ? 1 : 0;
    return { it, score };
  }).filter((x) => x.score).sort((a, b) => b.score - a.score).map((x) => x.it).slice(0, 30);
});
const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' } as any)[c]);
function hl(label: string) {
  const k = q.value.trim();
  const i = k ? label.toLowerCase().indexOf(k.toLowerCase()) : -1;
  return i < 0 ? esc(label) : esc(label.slice(0, i)) + '<mark>' + esc(label.slice(i, i + k.length)) + '</mark>' + esc(label.slice(i + k.length));
}
function goFirst() { if (hits.value[0]) go(hits.value[0]); }
function focusFirst() { (document.querySelector('.hm-nav .results .item') as HTMLElement | null)?.focus(); }

// "/" focuses the menu search (when not in an input)
function onKey(e: KeyboardEvent) {
  if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey) return;
  const t = e.target as HTMLElement;
  if (t && (t.closest('input, textarea, [contenteditable=true]'))) return;
  if (props.collapsed) return;
  e.preventDefault(); inp.value?.focus();
}
onMounted(() => { document.addEventListener('keydown', onKey); loadFavs(); });
onUnmounted(() => document.removeEventListener('keydown', onKey));
defineExpose({ focusSearch: () => inp.value?.focus() });
</script>

<style scoped>
.hm-nav { display: flex; flex-direction: column; min-height: 0; height: 100%; background: var(--hm-surface); border-right: 1px solid var(--hm-border); }
.search { position: relative; margin: 10px 10px 6px; }
.si { position: absolute; left: 9px; top: 50%; transform: translateY(-50%); color: var(--hm-text-3); font-size: 14px; }
.sq { width: 100%; height: 30px; border: 1px solid var(--hm-border); border-radius: var(--hm-r-md); background: var(--hm-surface-2); padding: 0 26px 0 30px; font: inherit; font-size: var(--hm-fs-sm); color: var(--hm-text); outline: none; transition: border-color var(--hm-dur-1), box-shadow var(--hm-dur-1), background var(--hm-dur-1); }
.sq:focus { border-color: var(--hm-primary); background: var(--hm-surface); box-shadow: var(--hm-focus); }
.kh { position: absolute; right: 8px; top: 50%; transform: translateY(-50%); }
.clr { position: absolute; right: 4px; top: 50%; transform: translateY(-50%); border: 0; background: transparent; color: var(--hm-text-3); cursor: pointer; display: grid; place-items: center; width: 22px; height: 22px; border-radius: 50%; }
.clr:hover { background: var(--hm-surface-3); }
kbd { font-family: var(--hm-font-mono); font-size: 10px; border: 1px solid var(--hm-border-strong); border-bottom-width: 2px; border-radius: 3px; padding: 0 4px; background: var(--hm-kbd-bg); color: var(--hm-text-3); line-height: 14px; }
.scroll { flex: 1; min-height: 0; }
.scroll :deep(.el-scrollbar__view) { padding: 2px 8px 10px; }

.grp-sec { margin-top: 2px; }
.gh { width: 100%; display: flex; align-items: center; gap: 9px; border: 0; background: transparent; cursor: pointer; padding: 7px 8px; border-radius: var(--hm-r-md);
  font: inherit; font-size: var(--hm-fs-sm); color: var(--hm-text-2); font-weight: 600; letter-spacing: .02em; }
.gh:hover { background: var(--hm-surface-3); color: var(--hm-text); }
.gi { font-size: 16px; color: var(--hm-text-3); } .cur .gi { color: var(--hm-primary); } .cur .gh { color: var(--hm-text); }
.gl { flex: 1; text-align: left; }
.chev { font-size: 11px; color: var(--hm-text-3); transition: transform var(--hm-dur-2) var(--hm-ease); } .open .chev { transform: rotate(90deg); }
.items { padding: 1px 0 4px 18px; position: relative; }
.items::before { content: ''; position: absolute; left: 16px; top: 2px; bottom: 6px; width: 1px; background: var(--hm-border); }
.item { display: flex; align-items: center; gap: 6px; padding: 5px 8px 5px 14px; border-radius: var(--hm-r-sm); color: var(--hm-text-2); font-size: var(--hm-fs-sm); text-decoration: none !important;
  position: relative; line-height: 20px; cursor: pointer; }
.item:hover { background: var(--hm-surface-3); color: var(--hm-text); }
.item:focus-visible { box-shadow: var(--hm-focus); }
.item.active { background: var(--hm-primary-soft); color: var(--hm-primary-press); font-weight: 600; }
.item.active::before { content: ''; position: absolute; left: -2px; top: 6px; bottom: 6px; width: 3px; border-radius: 2px; background: var(--hm-primary); }
.item.off { color: var(--hm-text-3); } .item .lbl { flex: 1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.lock { font-size: 12px; color: var(--hm-text-3); }
.fav { flex: none; display: grid; place-items: center; width: 18px; height: 18px; border-radius: 4px; color: var(--hm-text-3); font-size: 13px; opacity: 0; transition: opacity var(--hm-dur-1); }
.item:hover .fav, .fav.on { opacity: 1; } .fav.on { color: #d9822b; } .fav:hover { background: var(--hm-surface); color: #d9822b; }
.fav-i { color: #d9822b !important; }
.fh { position: relative; } .fm { position: absolute; right: 26px; top: 50%; transform: translateY(-50%); display: grid; place-items: center; width: 22px; height: 22px; border: 0; border-radius: 4px; background: transparent;
  color: var(--hm-text-3); cursor: pointer; opacity: 0; } .fh:hover .fm, .fm:focus-visible { opacity: 1; } .fm:hover { background: var(--hm-surface); color: var(--hm-text); }
.fg { display: flex; align-items: center; gap: 6px; width: 100%; border: 0; background: transparent; padding: 5px 8px 3px 12px; font: inherit; font-size: var(--hm-fs-2xs); color: var(--hm-text-3); cursor: pointer; text-align: left; }
.fg:hover { color: var(--hm-text); } .fg .chev { transform: none; } .fg.open .chev { transform: rotate(90deg); } .item.sub { padding-left: 24px; }
.item.d-up { box-shadow: inset 0 2px 0 var(--hm-primary); } .item.d-down { box-shadow: inset 0 -2px 0 var(--hm-primary); }
@media (hover: none) { .fav, .fm { opacity: .55; } }          /* touch screen: no hover, the star always shows */
.item.dyn .lbl { color: var(--hm-text-2); }
.sys-h { margin: 2px 0 6px; padding-bottom: 6px; border-bottom: 1px solid var(--hm-border); }
.sys-b { width: 100%; display: flex; align-items: center; gap: 8px; border: 0; background: transparent; border-radius: var(--hm-r-md); padding: 8px; cursor: pointer;
  font: inherit; font-size: var(--hm-fs-sm); font-weight: 700; color: var(--hm-text); text-align: left; }
.sys-b:hover { background: var(--hm-surface-3); }
.sys-i { color: var(--hm-text-2); font-size: 16px; } .sys-l { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; } .sys-c { color: var(--hm-text-3); font-size: 13px; }
.item.pin { margin-top: 4px; padding-left: 8px; gap: 8px; }
.sec { font-size: var(--hm-fs-2xs); color: var(--hm-text-3); padding: 6px 8px 2px 14px; letter-spacing: .04em; }
.results .item { padding-left: 10px; flex-wrap: wrap; row-gap: 0; }
.results .item .lbl { flex: 1 1 auto; white-space: normal; overflow: visible; overflow-wrap: anywhere; }
.results .grp { margin-left: auto; max-width: 100%; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-size: var(--hm-fs-2xs); color: var(--hm-text-3); }
.results :deep(mark) { background: rgba(217, 130, 43, .2); color: inherit; border-radius: 2px; padding: 0 1px; }
.none { font-size: var(--hm-fs-xs); color: var(--hm-text-3); padding: 10px 8px; line-height: 1.8; }

.rail { width: 40px; height: 38px; margin: 2px auto; display: grid; place-items: center; border: 0; background: transparent; border-radius: var(--hm-r-md); color: var(--hm-text-2); cursor: pointer; font-size: 18px; }
.rail:hover { background: var(--hm-surface-3); color: var(--hm-text); }
.rail.cur { background: var(--hm-primary-soft); color: var(--hm-primary); }
.collapsed .scroll :deep(.el-scrollbar__view) { padding: 8px 0; display: flex; flex-direction: column; align-items: center; }

.fold { display: flex; align-items: center; gap: 8px; margin: 6px 8px 8px; padding: 6px 10px; border: 0; background: transparent; border-radius: var(--hm-r-md); color: var(--hm-text-3); cursor: pointer; font: inherit; font-size: var(--hm-fs-xs); }
.fold:hover { background: var(--hm-surface-3); color: var(--hm-text); }
.collapsed .fold { justify-content: center; margin: 6px auto 8px; width: 40px; padding: 6px 0; }
</style>

<style>
.hm-nav-pop.el-popper { padding: 6px !important; border-radius: 10px !important; }
.hm-nav-pop .pop-h { font-size: 11px; color: var(--hm-text-3); padding: 4px 8px 6px; letter-spacing: .06em; }
.hm-nav-pop .pop-sec { font-size: 10px; color: var(--hm-text-3); padding: 6px 8px 2px; }
.hm-nav-pop .item { display: flex; align-items: center; gap: 6px; padding: 5px 8px; border-radius: 5px; color: var(--hm-text-2); font-size: 13px; text-decoration: none; cursor: pointer; }
.hm-nav-pop .item:hover { background: var(--hm-surface-3); color: var(--hm-text); }
.hm-nav-pop .item.active { background: var(--hm-primary-soft); color: var(--hm-primary-press); font-weight: 600; }
.hm-nav-pop .item.off { color: var(--hm-text-3); } .hm-nav-pop .item .lbl { flex: 1; }
</style>
