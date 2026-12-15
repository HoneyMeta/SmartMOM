<template>
  <div class="page" data-test="system-health">
    <HmPageHead :title="$t('sysHealth.title')" :sub="$t('sysHealth.sub')">
      <el-button type="primary" :loading="busy" data-test="health-run" @click="run">{{ $t('sysHealth.runNow') }}</el-button>
    </HmPageHead>
    <div class="grid">
      <HmCard :title="last ? $t('sysHealth.latest0', [last.time]) : $t('sysHealth.noRun')">
        <table v-if="last" class="hm-table dense"><thead><tr><th>{{ $t('sysHealth.item') }}</th><th>{{ $t('sysHealth.result') }}</th><th>{{ $t('sysHealth.detail') }}</th><th>{{ $t('sysHealth.owner') }}</th></tr></thead>
          <tbody><tr v-for="i in last.items" :key="i.key"><td><a v-if="i.link" class="lnk" :href="i.link" @click.prevent="router.push(i.link)">{{ i.name }}</a><span v-else>{{ i.name }}</span></td>
            <td><HmTag :tone="i.status === 'ok' ? 'ok' : i.status === 'warn' ? 'warn' : 'bad'">{{ ST[i.status] }}</HmTag></td><td class="small">{{ i.detail }}</td><td class="small muted">{{ i.role }}</td></tr></tbody></table>
      </HmCard>
      <HmCard :title="$t('sysHealth.settings')">
        <el-form label-width="190px">
          <el-form-item :label="$t('sysHealth.every')"><el-input-number v-model="cfg.health_every_h" :min="0" :max="168" /></el-form-item>
          <el-form-item :label="$t('sysHealth.notifyRole')"><el-input v-model="cfg.health_notify_role" placeholder="admin" /></el-form-item>
          <el-form-item :label="$t('sysHealth.maintNotice')"><el-input-number v-model="cfg.maint_notice_h" :min="0" :max="168" /></el-form-item>
          <el-form-item :label="$t('sysHealth.terminalRoles')"><el-input v-model="cfg.terminal_roles" placeholder="operator" /></el-form-item>
          <el-button type="primary" @click="save">{{ $t('common.save') }}</el-button>
        </el-form>
        <h4>{{ $t('sysHealth.history') }}</h4>
        <div v-for="r in hist" :key="r.id" class="hr" @click="last = r"><span class="hm-mono">{{ r.time }}</span>
          <HmTag :tone="r.status === 'ok' ? 'ok' : r.status === 'warn' ? 'warn' : 'bad'">{{ ST[r.status] }}</HmTag><span class="small muted">{{ r.ok }} / {{ r.warn }} / {{ r.fail }}</span></div>
      </HmCard>
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// System health check: schema, disk, backups, overdue approvals, exceptions, offline terminals, users without roles…; problems go to the owner role.
import { ElMessage } from 'element-plus';
import { onMounted, reactive, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get, post, put } from '../api';

const router = useRouter();
const ST: Record<string, string> = { ok: $t('sysHealth.ok'), warn: $t('sysHealth.warn'), fail: $t('sysHealth.fail') };
const hist = ref<any[]>([]), last = ref<any>(null), busy = ref(false);
const cfg = reactive<any>({ health_every_h: 24, health_notify_role: '', maint_notice_h: 24, terminal_roles: '' });
async function load() {
  const r = await get('/api/sysadmin/health');
  hist.value = r.items; last.value = r.items[0] || null;
  for (const k of Object.keys(cfg)) if (r.settings?.[k] !== null && r.settings?.[k] !== undefined && r.settings[k] !== '') cfg[k] = typeof cfg[k] === 'number' ? Number(r.settings[k]) : r.settings[k];
}
async function run() { busy.value = true; try { await post('/api/sysadmin/health/run', {}); await load(); } finally { busy.value = false; } }
async function save() { await put('/api/sysadmin/settings', cfg); ElMessage.success($t('common.saved')); }
onMounted(load);
</script>

<style scoped>
.grid { display: grid; grid-template-columns: minmax(0, 2fr) minmax(280px, 1fr); gap: var(--hm-gap); align-items: start; }
@media (max-width: 1000px) { .grid { grid-template-columns: 1fr; } }
.hr { display: flex; gap: 8px; align-items: center; padding: 4px 0; cursor: pointer; border-top: 1px solid var(--hm-hairline); }
h4 { margin: 14px 0 6px; font-size: var(--hm-fs-sm); }
</style>
