<template>
  <div class="page" data-test="rule-catalog">
    <HmPageHead :title="$t('ruleCatalog.title')" :sub="$t('ruleCatalog.sub')">
      <el-button @click="exportCsv">{{ $t('common.export') }}</el-button>
    </HmPageHead>
    <HmToolbar>
      <el-segmented v-model="kind" :options="KINDS.map((k) => ({ label: `${KIND_LABEL[k]} ${count(k)}`, value: k }))" data-test="rule-kinds" />
      <el-input v-model="q" :placeholder="$t('ruleCatalog.search')" clearable style="width:240px" />
    </HmToolbar>
    <div class="hm-card flush">
      <HmEmpty v-if="!shown.length" compact :title="$t('ruleCatalog.none')" />
      <table v-else class="hm-table dense" data-test="rule-table">
        <thead><tr><th>{{ $t('ruleCatalog.code') }}</th><th>{{ $t('ruleCatalog.name') }}</th><th>{{ $t('ruleCatalog.type') }}</th><th>{{ $t('ruleCatalog.object') }}</th>
          <th>{{ $t('ruleCatalog.scope') }}</th><th>{{ $t('ruleCatalog.trigger') }}</th><th>{{ $t('ruleCatalog.cond') }}</th><th>{{ $t('ruleCatalog.action') }}</th>
          <th class="num">{{ $t('ruleCatalog.priority') }}</th><th>{{ $t('ruleCatalog.status') }}</th></tr></thead>
        <tbody><tr v-for="r in shown" :key="r.kind + r.type + r.code + r.name">
          <td class="hm-mono"><a class="lnk" :href="r.page" @click.prevent="router.push(r.page)">{{ r.code }}</a></td><td>{{ r.name }}</td><td>{{ r.type }}</td>
          <td>{{ r.object }}</td><td class="small">{{ r.scope }}</td><td class="small">{{ r.trigger }}</td><td class="small hm-mono cond">{{ r.cond }}</td>
          <td class="small">{{ r.action }}</td><td class="num">{{ r.priority }}</td><td>{{ r.status }}</td></tr></tbody>
      </table>
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// Rule catalog: every rule in one table — validation rules, default values, alert rules, SLA, document conversion, approval flows, automations.
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get } from '../api';

const router = useRouter();
const items = ref<any[]>([]), kind = ref('all'), q = ref('');
const KINDS = ['all', 'check', 'alert', 'flow', 'other'];
const KIND_LABEL: Record<string, string> = { all: $t('ruleCatalog.all'), check: $t('ruleCatalog.check'), alert: $t('ruleCatalog.alert'), flow: $t('ruleCatalog.flow'), other: $t('ruleCatalog.other') };
const count = (k: string) => k === 'all' ? items.value.length : items.value.filter((x) => x.kind === k).length;
const shown = computed(() => items.value.filter((x) => (kind.value === 'all' || x.kind === kind.value)
  && (!q.value || Object.values(x).join(' ').toLowerCase().includes(q.value.toLowerCase()))));
function exportCsv() {
  const cols = ['code', 'name', 'type', 'object', 'scope', 'trigger', 'cond', 'action', 'priority', 'status'];
  const esc = (v: any) => '"' + String(v ?? '').replace(/"/g, '""') + '"';
  const csv = '﻿' + [cols.join(','), ...shown.value.map((r) => cols.map((c) => esc(r[c])).join(','))].join('\n');
  const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv' })); a.download = 'rules.csv'; a.click();
}
onMounted(async () => { items.value = (await get('/api/rules/catalog')).items; });
</script>

<style scoped>
.flush { padding: 0; overflow: auto; } .cond { max-width: 320px; word-break: break-all; }
</style>
