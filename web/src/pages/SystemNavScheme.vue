<template>
  <!-- Menu scheme: by system (default) or by domain; stored in the settings table (nav_scheme), MOM_NAV_SCHEME=system|domain sets it at server start -->
  <div class="page" data-test="nav-scheme">
    <HmPageHead :title="$t('navSys.schemePage')" :sub="$t('navSys.schemeSub')" />
    <el-alert v-if="d.env" type="info" :closable="false" show-icon :title="$t('navSys.schemeEnv0', [d.env])" class="mb" data-test="scheme-env" />
    <div class="opts">
      <div v-for="o in OPTS" :key="o.key" class="opt" :class="{ on: pick === o.key }" role="radio" tabindex="0" :aria-checked="pick === o.key" :data-test="'scheme-' + o.key"
        @click="pick = o.key" @keydown.enter.space.prevent="pick = o.key">
        <div class="oh"><span class="dot" :class="{ on: pick === o.key }" /><b>{{ o.label }}</b><HmTag v-if="o.key === NAV_DEFAULT" tone="neutral">{{ $t('navSys.default') }}</HmTag>
          <HmTag v-if="d.scheme === o.key" tone="ok">{{ $t('navSys.inUse') }}</HmTag></div>
        <p class="small muted">{{ o.desc }}</p>
        <ol class="small lst"><li v-for="x in o.list" :key="x.label">{{ x.label }}<span v-if="x.note" class="muted"> {{ x.note }}</span></li></ol>
      </div>
    </div>
    <div class="acts">
      <el-button type="primary" :loading="busy" :disabled="pick === d.scheme" data-test="scheme-save" @click="save">{{ $t('common.save') }}</el-button>
      <span class="small muted">{{ $t('navSys.schemeSaveHint') }}</span>
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage } from 'element-plus';
import { onMounted, ref } from 'vue';
import { get, put } from '../api';
import { NAV, NAV_DEFAULT, setNavScheme } from '../layout/nav';
import { SYSTEMS } from '../layout/navSystems';

const d = ref<any>({ scheme: NAV_DEFAULT, env: '' }), pick = ref<string>(NAV_DEFAULT), busy = ref(false);
const OPTS = [
  { key: 'domain', label: $t('navSys.schemeDomain'), desc: $t('navSys.schemeDomainDesc'), list: NAV.map((g) => ({ label: g.label, note: '' })) },
  { key: 'system', label: $t('navSys.schemeSystem'), desc: $t('navSys.schemeSystemDesc'), list: SYSTEMS.map((s) => ({ label: s.label, note: s.kit ? $t('navSys.kitNote') : '' })) },
];
async function load() { d.value = await get('/api/sysadmin/nav_scheme'); pick.value = d.value.scheme; }
async function save() {
  busy.value = true;
  try {
    d.value = await put('/api/sysadmin/nav_scheme', { scheme: pick.value });
    setNavScheme(d.value.scheme);
    ElMessage.success($t('common.saved'));
  } finally { busy.value = false; }
}
onMounted(load);
</script>

<style scoped>
.mb { margin-bottom: 10px; }
.opts { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
@media (max-width: 900px) { .opts { grid-template-columns: 1fr; } }
.opt { border: 1px solid var(--hm-border); background: var(--hm-surface); border-radius: var(--hm-r-lg); padding: 12px 14px; cursor: pointer; }
.opt:hover { border-color: var(--hm-primary); } .opt:focus-visible { box-shadow: var(--hm-focus); outline: none; }
.opt.on { border-color: var(--hm-primary); background: var(--hm-primary-soft); }
.oh { display: flex; align-items: center; gap: 8px; } .oh b { font-size: var(--hm-fs-lg); }
.dot { width: 14px; height: 14px; border-radius: 50%; border: 2px solid var(--hm-border-strong); flex: none; }
.dot.on { border-color: var(--hm-primary); background: radial-gradient(var(--hm-primary) 45%, transparent 50%); }
.lst { margin: 6px 0 0; padding-left: 20px; columns: 2; column-gap: 20px; line-height: 1.75; }
.acts { display: flex; align-items: center; gap: 12px; margin-top: 12px; }
</style>
