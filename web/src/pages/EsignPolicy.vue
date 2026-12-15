<template>
  <div class="page" data-test="esign-policy">
    <HmPageHead :title="$t('esignPolicy.title')" :sub="$t('esignPolicy.sub')">
      <el-button @click="router.push('/e/esign')">{{ $t('esignPolicy.records') }}</el-button>
    </HmPageHead>
    <div class="hm-card flush">
      <table class="hm-table"><thead><tr><th>{{ $t('esignPolicy.point') }}</th><th>{{ $t('esignPolicy.meaning') }}</th><th class="hm-mono">{{ $t('esignPolicy.key') }}</th><th>{{ $t('esignPolicy.required') }}</th></tr></thead>
        <tbody><tr v-for="p in items" :key="p.key"><td>{{ p.label }}</td><td>{{ p.meaning }}</td><td class="hm-mono small">{{ p.key }}</td>
          <td><el-switch v-model="p.on" :disabled="!canEdit" @change="save" /></td></tr></tbody></table>
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// E-signature policy: which signature points (first article release, lot release, ECN approval, gauge release, 8D close, document approval, complaint close) require a signature.
import { ElMessage } from 'element-plus';
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get, put } from '../api';
import { can } from '../perm';

const router = useRouter();
const items = ref<any[]>([]);
const canEdit = computed(() => can('system.role.manage'));
async function save() { await put('/api/esign/points', Object.fromEntries(items.value.map((p) => [p.key, p.on]))); ElMessage.success($t('common.saved')); }
onMounted(async () => { items.value = await get('/api/esign/points'); });
</script>

<style scoped>
.flush { padding: 0; overflow: auto; }
</style>
