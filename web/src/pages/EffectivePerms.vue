<template>
  <div class="page" data-test="effective-perms">
    <HmPageHead :title="$t('effPerms.title')" :sub="$t('effPerms.sub')" />
    <HmToolbar>
      <RefSelect v-model="uid" entity="sys_user" style="width:260px" @update:model-value="load" />
      <el-input v-model="q" clearable :placeholder="$t('effPerms.search')" style="width:220px" />
    </HmToolbar>
    <template v-if="d">
      <div class="meta small">
        <span>{{ $t('effPerms.roles0', [d.roles.join(', ') || '—']) }}</span><span>{{ $t('effPerms.scope0', [d.scope || '—']) }}</span>
        <span v-if="d.acting_roles.length || d.acting_users.length">{{ $t('effPerms.acting0', [[...d.acting_roles, ...d.acting_users].join(', ')]) }}</span>
        <span>{{ $t('effPerms.count0', [d.perms.length]) }}</span>
      </div>
      <div class="hm-card flush">
        <table class="hm-table dense"><thead><tr><th>{{ $t('effPerms.group') }}</th><th>{{ $t('effPerms.perm') }}</th><th>{{ $t('effPerms.code') }}</th></tr></thead>
          <tbody><tr v-for="p in shown" :key="p.perm"><td class="small muted">{{ p.group }}</td><td>{{ p.label }}</td><td class="hm-mono small">{{ p.perm }}</td></tr></tbody></table>
      </div>
    </template>
    <HmEmpty v-else compact :title="$t('effPerms.pickUser')" />
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// Effective permissions: what one account can finally do after all its roles are merged, its data scope and current delegations.
import { computed, ref } from 'vue';
import { get } from '../api';
import RefSelect from '../components/RefSelect.vue';

const uid = ref<number | null>(null), d = ref<any>(null), q = ref('');
const shown = computed(() => (d.value?.perms || []).filter((p: any) => !q.value || `${p.group} ${p.label} ${p.perm}`.toLowerCase().includes(q.value.toLowerCase())));
async function load() {
  if (!uid.value) { d.value = null; return; }
  const u = await get('/api/e/sys_user/' + uid.value);
  d.value = await get('/api/sysadmin/effective_perms?username=' + encodeURIComponent(u.item.username));
}
</script>

<style scoped>
.flush { padding: 0; overflow: auto; } .meta { display: flex; gap: 18px; flex-wrap: wrap; margin: 8px 0; }
</style>
