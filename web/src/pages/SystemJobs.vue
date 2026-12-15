<template>
  <div class="page" data-test="system-jobs">
    <HmPageHead :title="$t('sysJobs.title')" :sub="$t('sysJobs.sub')" />
    <div class="hm-card flush">
      <table class="hm-table dense"><thead><tr><th>{{ $t('sysJobs.name') }}</th><th>{{ $t('sysJobs.kind') }}</th><th>{{ $t('sysJobs.schedule') }}</th><th>{{ $t('sysJobs.enabled') }}</th>
        <th>{{ $t('sysJobs.last') }}</th><th>{{ $t('sysJobs.next') }}</th></tr></thead>
        <tbody><tr v-for="(j, i) in items" :key="i"><td><a v-if="j.link" class="lnk" :href="j.link" @click.prevent="router.push(j.link)">{{ j.name }}</a><span v-else>{{ j.name }}</span></td>
          <td>{{ j.kind }}</td><td class="small">{{ j.schedule }}</td><td><HmTag :tone="j.enabled ? 'ok' : 'neutral'">{{ j.enabled ? $t('sysJobs.on') : $t('sysJobs.off') }}</HmTag></td>
          <td class="hm-mono small">{{ j.last || '—' }}</td><td class="hm-mono small">{{ j.next || '—' }}</td></tr></tbody></table>
    </div>
  </div>
</template>

<script setup lang="ts">
// Scheduled jobs: backups, health checks, retention, recycle bin, patrols, alert rules, scheduled reports, AI skills.
import { onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get } from '../api';

const router = useRouter();
const items = ref<any[]>([]);
onMounted(async () => { items.value = (await get('/api/sysadmin/jobs')).items; });
</script>

<style scoped>
.flush { padding: 0; overflow: auto; }
</style>
