<template>
  <div class="page" data-test="config-refs">
    <HmPageHead :title="$t('configRefs.title')" :sub="$t('configRefs.sub')" />
    <HmToolbar>
      <el-select v-model="ent" clearable filterable :placeholder="$t('configRefs.allObjects')" style="width:260px" @change="load">
        <el-option v-for="e in entities" :key="e.name" :label="e.label + ' · ' + e.name" :value="e.name" />
      </el-select>
      <el-input v-model="q" clearable :placeholder="$t('configRefs.search')" style="width:220px" />
    </HmToolbar>
    <div class="hm-card flush">
      <HmEmpty v-if="!shown.length" compact :title="$t('configRefs.none')" />
      <table v-else class="hm-table dense"><thead><tr><th>{{ $t('configRefs.object') }}</th><th>{{ $t('configRefs.kind') }}</th><th>{{ $t('configRefs.name') }}</th><th>{{ $t('configRefs.detail') }}</th></tr></thead>
        <tbody><tr v-for="(r, i) in shown" :key="i"><td>{{ r.label }}<div class="hm-mono small muted">{{ r.entity }}</div></td><td>{{ r.kind }}</td>
          <td><a class="lnk" :href="r.link" @click.prevent="router.push(r.link)">{{ r.name }}</a></td><td class="small hm-mono">{{ r.detail }}</td></tr></tbody></table>
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// Configuration reference analysis: which custom fields, forms, flows, reports and rules use an object, so changes can be judged before they are made.
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get, session } from '../api';

const router = useRouter();
const items = ref<any[]>([]), ent = ref(''), q = ref('');
const entities = computed(() => (session.meta?.entities || []).filter((e: any) => !e.internal).map((e: any) => ({ name: e.name, label: e.label })));
const shown = computed(() => items.value.filter((r) => !q.value || Object.values(r).join(' ').toLowerCase().includes(q.value.toLowerCase())));
async function load() { items.value = (await get('/api/sysadmin/config_refs?entity=' + encodeURIComponent(ent.value || ''))).items; }
onMounted(load);
</script>

<style scoped>
.flush { padding: 0; overflow: auto; }
</style>
