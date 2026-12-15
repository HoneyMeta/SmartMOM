<template>
  <div class="page" data-test="system-files">
    <HmPageHead :title="$t('sysFiles.title')" :sub="$t('sysFiles.sub0', [total, size(bytes)])" />
    <HmToolbar>
      <el-segmented v-model="tab" :options="[{ label: $t('sysFiles.files'), value: 'files' }, { label: $t('sysFiles.trash'), value: 'trash' }, { label: $t('sysFiles.config'), value: 'cfg' }]" @change="load" />
      <el-input v-if="tab !== 'cfg'" v-model="q" clearable :placeholder="$t('sysFiles.search')" style="width:220px" @change="load" />
      <template #right><el-popconfirm v-if="tab === 'trash'" :title="$t('sysFiles.purgeConfirm')" @confirm="purge"><template #reference><el-button type="danger" plain>{{ $t('sysFiles.purgeAll') }}</el-button></template></el-popconfirm></template>
    </HmToolbar>
    <div v-if="tab !== 'cfg'" class="hm-card flush">
      <HmEmpty v-if="!items.length" compact :title="$t('sysFiles.none')" />
      <table v-else class="hm-table dense"><thead><tr><th>{{ $t('sysFiles.name') }}</th><th class="num">{{ $t('sysFiles.size') }}</th><th>{{ $t('sysFiles.by') }}</th>
        <th>{{ tab === 'trash' ? $t('sysFiles.deletedAt') : $t('sysFiles.at') }}</th><th /></tr></thead>
        <tbody><tr v-for="f in items" :key="f.token">
          <td>{{ f.name }}</td><td class="num">{{ size(f.size) }}</td><td>{{ tab === 'trash' ? f.deleted_by : f.by }}</td><td class="hm-mono">{{ tab === 'trash' ? f.deleted_at : f.at }}</td>
          <td class="acts">
            <template v-if="tab === 'files'"><a class="lnk" :href="'/api/impl/files/' + f.token + '?token=' + tok()" target="_blank">{{ $t('sysFiles.open') }}</a>
              <el-button link type="primary" size="small" @click="refs(f)">{{ $t('sysFiles.refs') }}</el-button>
              <el-popconfirm :title="$t('sysFiles.deleteConfirm')" @confirm="act(f, 'delete')"><template #reference><el-button link type="danger" size="small">{{ $t('common.delete') }}</el-button></template></el-popconfirm></template>
            <el-button v-else link type="primary" size="small" @click="act(f, 'restore')">{{ $t('sysFiles.restore') }}</el-button>
          </td></tr></tbody></table>
    </div>
    <HmCard v-else :title="$t('sysFiles.config')">
      <el-form label-width="180px" style="max-width:620px">
        <el-form-item :label="$t('sysFiles.maxMb')"><el-input-number v-model="cfg.file_max_mb" :min="1" :max="500" /></el-form-item>
        <el-form-item :label="$t('sysFiles.extAllow')"><el-input v-model="cfg.file_ext_allow" :placeholder="$t('sysFiles.extHint')" /></el-form-item>
        <el-form-item :label="$t('sysFiles.trashDays')"><el-input-number v-model="cfg.trash_keep_days" :min="1" :max="3650" /></el-form-item>
        <el-form-item :label="$t('sysFiles.storage')"><span class="small muted">{{ $t('sysFiles.storageLocal') }}</span></el-form-item>
        <el-button type="primary" @click="saveCfg">{{ $t('common.save') }}</el-button>
      </el-form>
    </HmCard>
    <el-dialog v-model="refsOpen" :title="$t('sysFiles.refs')" width="min(560px, 96vw)">
      <HmEmpty v-if="!refItems.length" compact :title="$t('sysFiles.noRefs')" />
      <div v-for="r in refItems" :key="r.entity + r.id"><a class="lnk" :href="'/e/' + r.entity + '?id=' + r.id">{{ r.label }} #{{ r.id }}</a></div>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// Files and recycle bin: uploaded attachments, who references them, soft delete / restore / purge, upload limits.
import { ElMessage } from 'element-plus';
import { onMounted, reactive, ref } from 'vue';
import { get, post, put, tok } from '../api';

const tab = ref('files'), q = ref(''), items = ref<any[]>([]), total = ref(0), bytes = ref(0);
const cfg = reactive<any>({ file_max_mb: 20, file_ext_allow: '', trash_keep_days: 30 });
const refsOpen = ref(false), refItems = ref<any[]>([]);
const size = (n: number) => n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : n >= 1024 ? (n / 1024).toFixed(1) + ' KB' : n + ' B';
async function load() {
  if (tab.value === 'cfg') {
    const h = await get('/api/sysadmin/health');
    Object.assign(cfg, { trash_keep_days: Number(h.settings?.trash_keep_days || 30) });
    return;
  }
  const r = await get(`/api/sysadmin/files?trash=${tab.value === 'trash'}&q=${encodeURIComponent(q.value)}`);
  items.value = r.items; total.value = r.total; bytes.value = r.bytes;
}
async function act(f: any, a: string) { await post(`/api/sysadmin/files/${f.token}/${a}`, {}); ElMessage.success($t('common.completed')); load(); }
async function purge() { const r = await post('/api/sysadmin/files/purge', { days: 0 }); ElMessage.success($t('sysFiles.purged0', [r.purged])); load(); }
async function refs(f: any) { refItems.value = (await get(`/api/sysadmin/files/${f.token}/refs`)).items; refsOpen.value = true; }
async function saveCfg() { await put('/api/sysadmin/settings', cfg); ElMessage.success($t('common.saved')); }
onMounted(load);
</script>

<style scoped>
.flush { padding: 0; overflow: auto; } .acts { white-space: nowrap; display: flex; gap: 8px; align-items: center; }
</style>
