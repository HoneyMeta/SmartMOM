<template>
  <el-button size="small" data-test="rec-history" @click="open"><el-icon><Clock /></el-icon>{{ $t('recordHistory.title') }}</el-button>
  <el-drawer v-model="show" :title="$t('recordHistory.titleOf', [title || ''])" size="560px" append-to-body>
    <div v-loading="busy" class="rh">
      <p class="small muted">{{ $t('recordHistory.note') }}</p>
      <el-empty v-if="!busy && !items.length" :description="$t('recordHistory.empty')" :image-size="70" />
      <el-timeline v-else>
        <el-timeline-item v-for="x in items" :key="x.id" :timestamp="x.time" placement="top" :type="TYPE[x.action] || 'primary'" data-test="rec-history-item">
          <div class="rh-h">
            <b>{{ x.user }}</b> <span>{{ actText(x) }}</span>
            <span v-if="x.entity !== entity" class="muted"> · {{ ent(x.entity)?.label || x.entity }} {{ x.name }}</span>
            <span v-if="x.source && x.source !== 'ui'" class="src">{{ sources[x.source] || x.source }}</span>
          </div>
          <table v-if="x.action !== 'create' && x.action !== 'delete' && keys(x).length" class="rh-dt">
            <tbody><tr v-for="k in keys(x)" :key="k"><td class="k">{{ fieldLabel(x.entity, k) }}</td><td class="old">{{ val(x, k, 0) }}</td><td class="arr">&rarr;</td><td>{{ val(x, k, 1) }}</td></tr></tbody>
          </table>
          <div v-else-if="(x.action === 'create' || x.action === 'delete') && keys(x).length" class="small muted">{{ summary(x) }}</div>
          <div v-else-if="x.detail && typeof x.detail === 'object' && !x.detail.action" class="small muted">{{ detailText(x.detail) }}</div>
        </el-timeline-item>
      </el-timeline>
      <p v-if="more" class="small muted" data-test="rec-history-more">{{ $t('recordHistory.more', [items.length]) }}</p>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
// "Change history" of one record: its own entries and those of its lines (incl. deleted lines) from the operation log, newest first
// (GET /api/e/{entity}/{id}/history; whoever can read the record can read its history; secret fields only show "changed").
import { $t } from '../i18n';
import { ref, watch } from 'vue';
import { ent, get } from '../api';

const props = defineProps<{ entity: string; id: number; title?: string }>();
const show = ref(false), busy = ref(false), more = ref(false), items = ref<any[]>([]), sources = ref<Record<string, string>>({});
const TYPE: Record<string, any> = { create: 'success', delete: 'danger', update: 'primary' };
const ACT: Record<string, string> = { create: $t('common.add'), update: $t('common.edit2'), delete: $t('common.delete') };
const HIDE = new Set(['updated_by', 'created_by', 'md_by', 'md_version']);

// Another record in the drawer: close and forget, and a late answer for the previous record is dropped (never shown under the new title)
let turn = 0;
watch(() => [props.entity, props.id], () => { turn++; show.value = busy.value = more.value = false; items.value = []; });
async function open() {
  const my = ++turn;
  show.value = busy.value = true; more.value = false; items.value = [];
  try {
    const r = await get(`/api/e/${props.entity}/${props.id}/history`);
    if (my === turn) { items.value = r.items || []; more.value = !!r.more; sources.value = r.sources || {}; }
  } finally { if (my === turn) busy.value = false; }
}
function actText(x: any) { return ACT[x.action] || ent(x.entity)?.actions?.[x.action] || x.action; }
const keys = (x: any) => (x.diff && typeof x.diff === 'object' ? Object.keys(x.diff).filter((k) => !HIDE.has(k)) : []);
function fieldLabel(entity: string, k: string) { return ent(entity)?.fields?.find((f: any) => f.name === k)?.label || k; }
const fmt = (v: any) => (v === null || v === undefined || v === '' ? '\u2014' : typeof v === 'object' ? JSON.stringify(v) : v === true ? '\u2713' : v === false ? '\u2717' : String(v));
// value as shown on the page: referenced record by name (resolved by the server: refs), option by its label
function val(x: any, k: string, i: number) {
  const v = x.diff[k][i], r = x.refs?.[k]?.[i];
  if (r) return r;
  const f = ent(x.entity)?.fields?.find((y: any) => y.name === k);
  return fmt(f?.enum && v != null && f.enum[v] !== undefined ? f.enum[v] : v);
}
function summary(x: any) {
  const ks = keys(x);
  return (x.action === 'create' ? $t('adminAudit.created0Fields', [ks.length]) : $t('adminAudit.deleted0FieldsBefore', [ks.length])) + ': '
    + ks.slice(0, 6).map((k) => `${fieldLabel(x.entity, k)} ${val(x, k, x.action === 'create' ? 1 : 0)}`).join(', ') + (ks.length > 6 ? ' \u2026' : '');
}
function detailText(d: any) { return Object.entries(d).filter(([, v]) => v !== null && typeof v !== 'object').slice(0, 5).map(([k, v]) => `${k}=${v}`).join(' '); }
</script>

<style scoped>
.rh { min-height: 120px; }
.rh-h { font-size: var(--hm-fs-sm); line-height: 1.6; }
.src { margin-left: 6px; font-size: var(--hm-fs-2xs); padding: 0 5px; border-radius: 3px; background: var(--hm-surface-3); color: var(--hm-text-3); }
.rh-dt { margin-top: 4px; border-collapse: collapse; font-size: var(--hm-fs-xs); width: 100%; }
.rh-dt td { padding: 2px 6px 2px 0; vertical-align: top; word-break: break-all; }
.rh-dt .k { color: var(--hm-text-3); white-space: nowrap; width: 1%; }
.rh-dt .old { color: var(--hm-text-3); text-decoration: line-through; width: 38%; }
.rh-dt .arr { color: var(--hm-text-3); width: 1%; }
.small { font-size: var(--hm-fs-xs); } .muted { color: var(--hm-text-3); }
</style>
