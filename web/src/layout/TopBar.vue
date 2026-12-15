<template>
  <header class="hm-top" data-test="top-bar">
    <div class="brand" :class="{ narrow: navCollapsed }">
      <button class="burger" :aria-label="$t('topBar.menu')" :aria-expanded="navDrawer" aria-controls="hm-navigation" @click="$emit('burger')"><el-icon><Menu /></el-icon></button>
      <a class="logo" href="/" @click.prevent="router.push('/')" :aria-label="$t('topBar.smartmomHome')">
        <img src="/brand/mark.svg" alt="" width="28" height="28" />
        <b v-if="!navCollapsed" class="bt">{{ $t('common.smartmom') }}</b>
      </a>
    </div>

    <!-- System menu scheme: "All systems" switcher, like an app switcher -->
    <el-popover v-if="sysMode" v-model:visible="navState.switcher" placement="bottom-start" width="min(780px, calc(100vw - 24px))" trigger="click" popper-class="hm-sys-pop">
      <template #reference>
        <button class="sysw" data-test="sys-switcher" :aria-label="$t('navSys.allSystems')" :title="$t('navSys.allSystems')">
          <el-icon class="swi"><Grid /></el-icon><b class="swc">{{ curLabel || $t('navSys.allSystems') }}</b><el-icon class="dd"><ArrowDown /></el-icon>
        </button>
      </template>
      <div class="sw-h"><b>{{ $t('navSys.allSystems') }}</b></div>
      <SystemTiles compact @picked="navState.switcher = false" />
    </el-popover>

    <button class="cmd" data-test="cmd-bar" :aria-label="$t('topBar.searchAnythingOrAskAi')" @click="$emit('palette')">
      <el-icon class="ci"><Search /></el-icon>
      <span class="ph">{{ $t('topBar.searchAnythingOrAskAi2') }}</span>
      <kbd>Ctrl K</kbd>
    </button>

    <div class="right">
      <el-tooltip :content="shell.dataClock ? $t('topBar.dataClockBasedOnThe') : $t('topBar.dataClockNoShopFloor')" placement="bottom">
        <span class="clock" data-test="data-clock" :class="{ live: shell.dataClock, stale: !shell.ok }">
          <i class="pd" :class="{ 'hm-pulse': shell.dataClock && shell.ok }" />
          <span class="t hm-num">{{ (shell.now || '').slice(11, 19) || '--:--:--' }}</span>
          <span class="d hm-num">{{ (shell.now || '').slice(5, 10) }}</span>
        </span>
      </el-tooltip>
      <el-tooltip :content="connTip" placement="bottom">
        <span class="conn" data-test="conn-status" :class="connCls" @click="router.push('/system')">
          <i class="pd" /><span class="cl">{{ $t('statusStrip.collection') }}</span><span class="hm-num">{{ shell.collect.online }}/{{ shell.collect.total }}</span>
        </span>
      </el-tooltip>
      <el-tooltip :content="$t('topBar.activeEquipmentAlarms')" placement="bottom">
        <button class="ib" :class="{ hot: shell.alarms > 0 }" data-test="alarm-count" :aria-label="$t('topBar.activeAlarms')" @click="router.push('/e/alarm')">
          <el-icon><WarningFilled /></el-icon><span class="hm-num cnt">{{ shell.alarms }}</span>
        </button>
      </el-tooltip>
      <el-tooltip v-if="shell.approvals !== null" :content="$t('topBar.approvalCenterItemsWaitingFor')" placement="bottom">
        <el-badge :value="shell.approvals || ''" :hidden="!shell.approvals" class="bdg" data-test="approval-badge">
          <button class="ib" :aria-label="$t('common.approvalCenter')" @click="router.push('/approvals')"><el-icon><Stamp /></el-icon><span class="apl">{{ $t('topBar.approvals') }}</span></button>
        </el-badge>
      </el-tooltip>
      <el-popover placement="bottom-end" :width="340" trigger="click" @show="loadNotices">
        <template #reference>
          <el-badge :value="shell.unread || ''" :hidden="!shell.unread" class="bdg"><button class="ib" :aria-label="$t('common.notifications')" data-test="notices"><el-icon><Bell /></el-icon></button></el-badge>
        </template>
        <div class="nt">
          <div class="nth"><b>{{ $t('common.notifications') }}</b><span class="grow" /><el-button link size="small" @click="readAll" v-if="shell.unread">{{ $t('topBar.markAllRead') }}</el-button></div>
          <div v-for="n in notices" :key="n.id" class="nti click" :class="{ unread: !n.read }" @click="openNotice(n)">
            <div><b>{{ n.title }}</b></div><div class="muted small">{{ (n.time || '').slice(5, 16) }} · {{ n.source || '' }}</div>
          </div>
          <div v-if="!notices.length" class="muted small" style="padding:8px">{{ $t('topBar.noNotifications') }}</div>
        </div>
      </el-popover>
      <LangSwitch v-if="!mobile" compact />
      <el-tooltip :content="$t('theme.darkMode')" placement="bottom">
        <span class="dm" data-test="dark-mode">
          <span class="dm-t" @click="toggleDark()">{{ $t('theme.darkMode') }}</span>
          <el-switch :model-value="themeState.dark" size="small" :active-action-icon="Moon" :inactive-action-icon="Sunny"
            :aria-label="$t('theme.darkMode')" data-test="dark-mode-switch" @change="(v: any) => toggleDark(Boolean(v))" />
        </span>
      </el-tooltip>
      <button class="ai-btn" :class="{ on: aiState.dockOpen, off: !aiOn() }" :aria-pressed="aiState.dockOpen" data-test="ai-toggle"
        :title="aiState.dockOpen ? $t('topBar.collapseAiPanel') : $t('aiDock.openAiPanel')" @click="openAiDock(!aiState.dockOpen)">
        <span>AI</span><em v-if="aiState.items.length" class="hm-num">{{ aiState.items.length }}</em>
      </button>
      <el-dropdown trigger="click" @command="onCmd">
        <button class="user" data-test="user-menu" :aria-label="session.user?.name"><span class="av">{{ (session.user?.name || '?').slice(0, 1) }}</span><span class="un">{{ session.user?.name }}</span><el-icon class="dd"><ArrowDown /></el-icon></button>
        <template #dropdown>
          <el-dropdown-menu>
            <div class="uh"><b>{{ session.user?.name }}</b><span>{{ roleText }}</span><span class="co">{{ session.user?.company }}</span></div>
            <div v-if="mobile" class="user-language"><LangSwitch compact /></div>
            <el-dropdown-item command="pw" divided><el-icon><Key /></el-icon>{{ $t('topBar.changePassword') }}</el-dropdown-item>
            <el-dropdown-item command="m"><el-icon><Iphone /></el-icon>{{ $t('topBar.mobile') }}</el-dropdown-item>
            <el-dropdown-item command="ai"><el-icon><MagicStick /></el-icon>{{ $t('commandPalette.aiFeatureSettings') }}</el-dropdown-item>
            <el-dropdown-item command="hover-bar" data-test="menu-hover-bar"><el-icon><ChatDotRound /></el-icon>{{ aiState.hoverBarEnabled ? $t('aiLayer.hoverBarMenuOff') : $t('aiLayer.hoverBarMenuOn') }}</el-dropdown-item>
            <el-dropdown-item command="present" data-test="menu-present"><el-icon><Promotion /></el-icon>{{ pres.enabled ? $t('present.menuOff') : $t('present.menuOn') }}</el-dropdown-item>
            <el-dropdown-item command="out" divided><el-icon><SwitchButton /></el-icon>{{ $t('commandPalette.signOut') }}</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
    </div>
  </header>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage, ElMessageBox } from 'element-plus';
import { computed, ref } from 'vue';
import { useRouter } from 'vue-router';
import { aiOn, aiState, openAiDock, setHoverBarEnabled, toast } from '../ai';
import { get, post, session } from '../api';
import { refreshShell, shell } from './shell';
import { Moon, Sunny } from '@element-plus/icons-vue';
import LangSwitch from '../components/LangSwitch.vue';
import { implState } from '../impl/state';
import { bySystem, curSystem, navState, visibleSystems } from './nav';
import SystemTiles from './SystemTiles.vue';
import { pres, setEnabled } from '../tour/present/present';          // presentation mode quick switch
import { themeState, toggleDark } from '../design/theme';                // light / dark switch (one dark palette)

defineProps<{ navCollapsed: boolean; mobile: boolean; navDrawer: boolean }>();
defineEmits<{ palette: []; burger: [] }>();
const router = useRouter();
const notices = ref<any[]>([]);
const sysMode = computed(() => bySystem());
const curLabel = computed(() => (navState.cur, session.user, implState.packs, implState.modules, visibleSystems().find((s) => s.key === curSystem())?.label || ''));
const roleText = computed(() => (session.user?.role_list || []).map((r: string) => session.meta?.roles[r] || r).join($t('common.k42')));
const connCls = computed(() => (!shell.ok ? 'bad' : !shell.collect.total ? 'off' : shell.collect.online === shell.collect.total ? 'good' : shell.collect.online ? 'warn' : 'bad'));
const connTip = computed(() => !shell.ok ? $t('topBar.canTReachTheSmartmom') : shell.sources.filter((s) => s.enabled).map((s) => $t('common.n012', [s.name, s.status || $t('common.notConnected')])).join($t('common.k764')) || $t('topBar.noDataSourcesEnabled'));

async function loadNotices() { const r = await get('/api/notices', true).catch(() => ({ items: [], unread: 0 })); notices.value = r.items; shell.unread = r.unread; }
async function readAll() { await post('/api/notices/read', {}); loadNotices(); }
async function openNotice(x: any) { if (!x.read) await post('/api/notices/read', { ids: [x.id] }); if (x.link) router.push(x.link); loadNotices(); refreshShell(); }
// The floating AI toolbar over table rows and selected text: switched off by its own close button, on and off again here (kept in the browser)
function toggleHoverBar() {
  const next = !aiState.hoverBarEnabled;
  setHoverBarEnabled(next);
  toast(next ? $t('aiLayer.hoverBarTurnedOn') : $t('aiLayer.hoverBarTurnedOff'), next ? 'success' : 'info', 1800);
}
async function onCmd(c: string) {
  if (c === 'out') { session.token = ''; session.user = null; localStorage.removeItem('mes_token'); router.push('/login'); }
  if (c === 'm') router.push('/m');
  if (c === 'ai') router.push('/system/ai');
  if (c === 'present') setEnabled(!pres.enabled);
  if (c === 'hover-bar') toggleHoverBar();
  if (c === 'pw') {
    const { value: old } = await ElMessageBox.prompt($t('topBar.currentPassword'), $t('topBar.changePassword'), { inputType: 'password' });
    const { value: nw } = await ElMessageBox.prompt($t('topBar.newPasswordAtLeast6'), $t('topBar.changePassword'), { inputType: 'password' });
    await post('/api/me/password', { old, new: nw }); ElMessage.success($t('topBar.changed'));
  }
}
</script>

<style scoped>
.hm-top { grid-area: top; display: flex; align-items: center; gap: 12px; height: var(--hm-top-h); padding: 0 12px 0 0; background: var(--hm-surface);
  border-bottom: 1px solid var(--hm-border); position: relative; z-index: var(--hm-z-shell); }
.brand { width: var(--hm-nav-w); flex: none; display: flex; align-items: center; padding-left: 14px; height: 100%; transition: width var(--hm-dur-3) var(--hm-ease); }
.brand.narrow { width: var(--hm-nav-w-collapsed); padding-left: 16px; }
.burger { display: none; border: 0; background: transparent; font-size: 20px; color: var(--hm-text-2); cursor: pointer; margin-right: 6px; }
.logo { display: flex; align-items: center; gap: 10px; text-decoration: none !important; color: var(--hm-text); }
.logo img { width: 28px; height: 28px; flex: none; }
.bt { font-size: var(--hm-fs-lg); font-weight: 650; white-space: nowrap; }

.sysw { flex: none; display: inline-flex; align-items: center; gap: 6px; height: 34px; padding: 0 10px; border: 1px solid var(--hm-border); border-radius: var(--hm-r-md); background: var(--hm-surface);
  cursor: pointer; font: inherit; font-size: var(--hm-fs-sm); color: var(--hm-text-2); max-width: 300px; min-width: 0; }
.sysw:hover { border-color: var(--hm-primary); color: var(--hm-text); }
.swi { color: var(--hm-text-2); font-size: 16px; } .swc { color: var(--hm-text); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
.sysw .dd { font-size: 11px; color: var(--hm-text-3); }
.sw-h { padding: 2px 0 10px; }
.cmd { flex: 1 1 auto; max-width: 560px; height: 34px; display: flex; align-items: center; gap: 8px; padding: 0 8px 0 12px; border: 1px solid var(--hm-border); border-radius: var(--hm-r-md);
  background: var(--hm-surface-2); cursor: text; font: inherit; color: var(--hm-text-3); transition: border-color var(--hm-dur-1), box-shadow var(--hm-dur-1), background var(--hm-dur-1); min-width: 0; }
.cmd:hover { border-color: var(--hm-border-strong); background: var(--hm-surface); }
.cmd:focus-visible { border-color: var(--hm-primary); box-shadow: var(--hm-focus); }
.ci { font-size: 15px; } .ph { flex: 1; text-align: left; font-size: var(--hm-fs-sm); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
kbd { font-family: var(--hm-font-mono); font-size: var(--hm-fs-xs); color: var(--hm-text-2); white-space: nowrap; }

.right { margin-left: auto; display: flex; align-items: center; gap: 4px; flex: none; }
.clock { display: inline-flex; align-items: baseline; gap: 6px; padding: 4px 8px; }
.clock .t { font-size: 15px; font-weight: 600; color: var(--hm-text); letter-spacing: .02em; } .clock .d { font-size: 11px; color: var(--hm-text-3); }
.pd { width: 7px; height: 7px; border-radius: 50%; background: var(--hm-offline); display: inline-block; align-self: center; color: rgba(21, 163, 74, .4); }
.clock.live .pd { background: var(--hm-run); } .clock.stale .pd { background: var(--hm-fault); }
.conn { display: inline-flex; align-items: center; gap: 5px; padding: 4px 7px; border-radius: var(--hm-r-sm); font-size: var(--hm-fs-xs); cursor: pointer; color: var(--hm-text-2); }
.conn:hover { background: var(--hm-surface-3); }
.conn.good .pd { background: var(--hm-run); } .conn.warn .pd { background: var(--hm-idle); } .conn.bad .pd { background: var(--hm-fault); } .conn.bad { color: var(--hm-fault-ink); }
.cl { color: var(--hm-text-3); }
.ib { display: inline-flex; align-items: center; gap: 4px; height: 32px; min-width: 32px; justify-content: center; padding: 0 8px; border: 0; border-radius: var(--hm-r-md); background: transparent; color: var(--hm-text-2); cursor: pointer; font: inherit; font-size: var(--hm-fs-sm); }
.ib:hover { background: var(--hm-surface-3); color: var(--hm-text); }
.ib .el-icon { font-size: 17px; }
.ib.hot { color: var(--hm-fault-ink); } .ib.hot .cnt { font-weight: 700; }
.cnt { font-size: 13px; }
.bdg :deep(.el-badge__content) { top: 6px; right: 14px; padding-inline: 4px; }
.apl { font-size: var(--hm-fs-sm); }
.ai-btn { display: inline-flex; align-items: center; gap: 5px; height: 32px; padding: 0 9px; border-radius: var(--hm-r-md); cursor: pointer; font: inherit; font-weight: 650; font-size: var(--hm-fs-sm);
  color: var(--hm-text-2); border: 1px solid var(--hm-border); background: var(--hm-surface); }
.ai-btn:hover { background: var(--hm-surface-3); }
.ai-btn.on { border-color: var(--hm-primary); background: var(--hm-primary-soft); color: var(--hm-primary-press); }
.ai-btn.off:not(.on) { color: var(--hm-text-3); }
.ai-btn em { font-style: normal; font-size: var(--hm-fs-xs); }
.user { display: inline-flex; align-items: center; gap: 7px; height: 34px; padding: 0 6px 0 4px; margin-left: 4px; border: 0; border-radius: var(--hm-r-pill); background: transparent; cursor: pointer; font: inherit; color: var(--hm-text); }
.user:hover { background: var(--hm-surface-3); }
.av { width: 26px; height: 26px; border-radius: 50%; display: grid; place-items: center; font-size: var(--hm-fs-sm); font-weight: 650; color: var(--hm-text-2); background: var(--hm-surface-3); }
.un { font-size: var(--hm-fs-sm); } .dd { font-size: 11px; color: var(--hm-text-3); }
.uh { display: flex; flex-direction: column; padding: 8px 16px 6px; font-size: 12px; color: var(--hm-text-3); gap: 1px; } .uh b { font-size: 13.5px; color: var(--hm-text); } .uh .co { font-size: 11px; }
.user-language { padding: 0 12px 6px; }
.nt { max-height: 420px; overflow: auto; } .nth { display: flex; align-items: center; padding: 0 2px 6px; border-bottom: 1px solid var(--hm-border); }
.nti { padding: 6px 4px; border-bottom: 1px solid var(--hm-hairline); font-size: 13px; } .nti.unread b { color: var(--hm-primary-press); } .nti:hover { background: var(--hm-surface-2); }
.dm { display: inline-flex; align-items: center; gap: 6px; height: 32px; padding: 0 6px; font-size: var(--hm-fs-xs); color: var(--hm-text-2); white-space: nowrap; }
.dm-t { cursor: pointer; user-select: none; }
.dm-t:hover { color: var(--hm-text); }

/* below 1600px: the switch alone (label in the tooltip), and the clock's date gives back the switch's room, so the search box
   keeps the width it had before the switch */
@media (max-width: 1599px) { .dm-t, .clock .d { display: none; } .dm { padding: 0; } }
@media (max-width: 1399px) { .cmd kbd { display: none; } }
@media (max-width: 1279px) { .apl, .un, .cl, .clock .d { display: none; } }
@media (max-width: 1023px) {
  .swc, .cmd .ph, kbd { display: none; }
  .brand { width: auto; padding-left: 10px; }
  .cmd { flex: none; width: 36px; justify-content: center; padding: 0; }
}
@media (max-width: 700px) {
  .hm-top { gap: 5px; padding: 0 6px; }
  .brand { gap: 3px; padding: 0; }
  .burger { display: grid; place-items: center; width: 32px; height: 38px; padding: 0; margin: 0; }
  .bt, .conn, .clock, .user .dd { display: none; }
  .sysw { gap: 4px; padding-inline: 6px; }
  .right { gap: 1px; }
  .ib { padding-inline: 5px; }
  .bdg :deep(.el-badge__content) { top: 4px; right: 15px; padding-inline: 4px; }
  .ai-btn, .user { margin: 0; }
  .user { padding-inline: 3px; }
}
</style>
