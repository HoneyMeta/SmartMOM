<template>
  <div class="page" data-test="lifecycles">
    <HmPageHead :title="$t('lifecycles.title')" :sub="$t('lifecycles.sub')" />
    <HmToolbar>
      <el-input v-model="q" :placeholder="$t('lifecycles.search')" clearable style="width:240px" />
    </HmToolbar>
    <div class="hm-card flush">
      <table class="hm-table dense" data-test="lifecycle-table">
        <thead><tr><th>{{ $t('lifecycles.model') }}</th><th>{{ $t('lifecycles.object') }}</th><th>{{ $t('lifecycles.chain') }}</th><th>{{ $t('lifecycles.actions') }}</th></tr></thead>
        <tbody><tr v-for="r in shown" :key="r.entity">
          <td class="hm-mono"><a class="lnk" :href="'/e/' + r.entity" @click.prevent="router.push('/e/' + r.entity)">{{ r.entity }}</a></td>
          <td>{{ r.label }}<div class="small muted">{{ r.module }}</div></td>
          <td><span v-for="(s, i) in r.states" :key="s" class="st" :class="{ init: s === r.initial }">{{ s }}<span v-if="i < r.states.length - 1" class="arr">→</span></span></td>
          <td class="small">{{ r.actions.join(', ') || '—' }}</td></tr></tbody>
      </table>
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// Lifecycle catalog: state chains of documents and master data (status values and actions).
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get } from '../api';

const router = useRouter();
const items = ref<any[]>([]), q = ref('');
const shown = computed(() => items.value.filter((r) => !q.value || `${r.entity} ${r.label} ${r.states.join(' ')}`.toLowerCase().includes(q.value.toLowerCase())));
onMounted(async () => { items.value = (await get('/api/rules/lifecycles')).items; });
</script>

<style scoped>
.flush { padding: 0; overflow: auto; }
.st { white-space: nowrap; font-size: var(--hm-fs-sm); } .st.init { font-weight: 600; color: var(--hm-primary); } .arr { color: var(--hm-text-3); margin: 0 4px; }
</style>
