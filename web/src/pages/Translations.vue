<template>
  <div class="page" data-test="translations">
    <HmPageHead :title="$t('translations.title')" :sub="$t('translations.sub')" />
    <HmToolbar>
      <el-input v-model="q" clearable :placeholder="$t('translations.search')" style="width:300px" data-test="tr-search" @change="search" />
      <el-button type="primary" @click="search">{{ $t('translations.find') }}</el-button>
      <span class="small muted">{{ $t('translations.hint') }}</span>
    </HmToolbar>
    <div class="hm-card flush">
      <HmEmpty v-if="!items.length" compact :title="q ? $t('translations.none') : $t('translations.typeToSearch')" />
      <table v-else class="hm-table dense"><thead><tr><th>{{ $t('translations.scope') }}</th><th>{{ $t('translations.source') }}</th><th>English</th><th>Tiếng Việt</th><th>{{ $t('translations.tw') }}</th></tr></thead>
        <tbody><tr v-for="it in items" :key="it.scope + it.source">
          <td><HmTag tone="neutral">{{ it.scope === 'web' ? $t('translations.ui') : $t('translations.backend') }}</HmTag></td>
          <td class="small">{{ it.zh }}<div v-if="it.scope === 'web'" class="hm-mono muted small">{{ it.source }}</div></td>
          <td v-for="lg in ['en', 'vi', 'zh-TW']" :key="lg" class="cell">
            <el-input v-model="it.edit[lg]" size="small" type="textarea" :autosize="{ minRows: 1, maxRows: 4 }" :placeholder="lg === 'en' ? it.en : lg === 'vi' ? it.vi : ''" :class="{ ov: it.override?.[lg] }" />
            <div class="ca"><el-button link size="small" type="primary" @click="save(it, lg)">{{ $t('common.save') }}</el-button>
              <el-button v-if="it.override?.[lg]" link size="small" @click="it.edit[lg] = ''; save(it, lg)">{{ $t('translations.reset') }}</el-button></div>
          </td></tr></tbody></table>
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// Translation management: find a text and override its English / Vietnamese / Traditional Chinese translation; overrides win over the catalogues.
import { ElMessage } from 'element-plus';
import { ref } from 'vue';
import { get, post } from '../api';

const q = ref(''), items = ref<any[]>([]);
async function search() {
  if (!q.value.trim()) return;
  items.value = (await get('/api/sysadmin/i18n/search?q=' + encodeURIComponent(q.value))).items.map((x: any) => ({
    ...x, edit: { en: x.override?.en?.text || '', vi: x.override?.vi?.text || '', 'zh-TW': x.override?.['zh-TW']?.text || '' } }));
}
async function save(it: any, lg: string) {
  await post('/api/sysadmin/i18n/override', { lang: lg, scope: it.scope, source: it.source, text: it.edit[lg] });
  it.override = { ...(it.override || {}), [lg]: it.edit[lg] ? { text: it.edit[lg] } : undefined };
  ElMessage.success($t('translations.saved'));
}
</script>

<style scoped>
.flush { padding: 0; overflow: auto; } .cell { min-width: 200px; } .ca { display: flex; gap: 4px; }
.ov :deep(textarea) { border-color: var(--hm-primary); }
</style>
