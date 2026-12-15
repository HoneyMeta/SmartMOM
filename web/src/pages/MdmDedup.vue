<template>
  <div class="page">
    <HmPageHead :title="$t('mdmDup.title')" :sub="$t('mdmDup.sub')">
      <el-select v-model="scanEnt" style="width: 160px" data-test="dup-entity">
        <el-option v-for="(v, k) in ENTS" :key="k" :label="v" :value="k" />
      </el-select>
      <el-button v-if="can('mdg.mdm_dup.scan')" :loading="busy" data-test="dup-scan" @click="scan"><el-icon><Search /></el-icon>{{ $t('mdmDup.scan') }}</el-button>
      <el-button @click="router.push('/e/mdm_merge')">{{ $t('mdmDup.merges') }}</el-button>
    </HmPageHead>
    <div class="wrap">
      <HmCard class="side" :title="$t('mdmDup.pending')" :sub="$t('mdmDup.pendingSub', [pairs.length])">
        <HmEmpty v-if="!pairs.length" compact :title="$t('mdmDup.none')" />
        <ul v-else class="lst" data-test="dup-list">
          <li v-for="p in pairs" :key="p.id" :class="{ on: cur && cur.dup.id === p.id }" @click="open(p.id)">
            <span class="t">{{ p.pair }}</span><span class="muted small">{{ ENTS[p.entity] || p.entity }} · <b class="hm-num">{{ Math.round((p.score || 0) * 100) }}%</b></span>
          </li>
        </ul>
      </HmCard>
      <HmCard v-if="cur" class="main" :title="cur.dup.pair" :sub="$t('mdmDup.compareSub')">
        <div class="sv">
          <span>{{ $t('mdmDup.survivor') }}</span>
          <el-radio-group v-model="survivor" data-test="dup-survivor" @change="flip">
            <el-radio-button :value="cur.a.id">A · {{ cur.a.label }}</el-radio-button>
            <el-radio-button :value="cur.b.id">B · {{ cur.b.label }}</el-radio-button>
          </el-radio-group>
        </div>
        <div class="refs muted small">A {{ refText(cur.a.refs) }} · B {{ refText(cur.b.refs) }}</div>
        <el-table :data="cur.rows" size="small" border max-height="480" data-test="dup-fields">
          <el-table-column prop="label" :label="$t('mdmDup.field')" width="140" />
          <el-table-column :label="'A'" min-width="180"><template #default="{ row }">
            <el-radio v-if="!row.locked && !row.same && !blank(row.a)" v-model="pick[row.field]" :value="aSide" size="small">{{ show(row.a) }}</el-radio><span v-else>{{ show(row.a) }}</span>
          </template></el-table-column>
          <el-table-column :label="'B'" min-width="180"><template #default="{ row }">
            <el-radio v-if="!row.locked && !row.same && !blank(row.b)" v-model="pick[row.field]" :value="bSide" size="small">{{ show(row.b) }}</el-radio><span v-else>{{ show(row.b) }}</span>
          </template></el-table-column>
          <el-table-column width="70"><template #default="{ row }"><HmTag v-if="row.same" tone="ok">{{ $t('mdmDup.same') }}</HmTag></template></el-table-column>
        </el-table>
        <div class="acts">
          <el-button data-test="dup-not" @click="notDup">{{ $t('mdmDup.notDup') }}</el-button>
          <el-button type="primary" :loading="busy" data-test="dup-merge" @click="merge">{{ $t('mdmDup.merge') }}</el-button>
        </div>
      </HmCard>
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage, ElMessageBox } from 'element-plus';
import { computed, onMounted, reactive, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { ent, get, post } from '../api';
import { can } from '../perm';

const router = useRouter(), route = useRoute();
const pairs = ref<any[]>([]), cur = ref<any>(null), survivor = ref<number>(0), pick = reactive<Record<string, string>>({}), busy = ref(false);
const ENTS: Record<string, string> = Object.fromEntries(['customer', 'supplier', 'material', 'employee', 'equipment', 'tooling', 'org_unit', 'warehouse', 'work_center', 'project']
  .map((e) => [e, ent(e)?.label || e]));
const scanEnt = ref('customer');
// "survivor side" = values kept from the survivor; the other side's values are copied over when picked
const aSide = computed(() => (cur.value && survivor.value === cur.value.a.id ? 'a' : 'b'));
const bSide = computed(() => (cur.value && survivor.value === cur.value.b.id ? 'a' : 'b'));
const show = (v: any) => (v === null || v === undefined || v === '' ? '—' : typeof v === 'object' ? JSON.stringify(v) : String(v));
const blank = (v: any) => v === null || v === undefined || v === '';
const refText = (r: any) => Object.entries(r || {}).map(([k, n]) => `${ent(k.split('.')[0])?.label || k.split('.')[0]} ${n}`).join(', ') || $t('mdmDup.noRefs');
// switching the survivor keeps the chosen column: 'a' (keep survivor) / 'b' (take from the other record) flip
function flip() { for (const k of Object.keys(pick)) pick[k] = pick[k] === 'a' ? 'b' : 'a'; }
async function loadPairs() { pairs.value = (await get('/api/e/mdm_dup?f_verdict=pending&size=200&sort=-score')).items; }
async function open(id: number) {
  cur.value = await get(`/api/mdm/dup/${id}/compare`);
  survivor.value = cur.value.a.id;
  for (const k of Object.keys(pick)) delete pick[k];
  for (const r of cur.value.rows) if (!r.locked && !r.same) pick[r.field] = cur.value.suggest?.[r.field] === 'b' && !blank(r.b) ? 'b' : 'a';
}
async function scan() {
  busy.value = true;
  try { const r = await post(`/api/mdm/tool/mdm_dup/scan`, { entity: scanEnt.value }); ElMessage.success(r.msg); await loadPairs(); } finally { busy.value = false; }
}
async function notDup() {
  await post(`/api/e/mdm_dup/${cur.value.dup.id}/do/reject`, {}); ElMessage.success($t('mdmDup.marked')); cur.value = null; loadPairs();
}
async function merge() {
  await ElMessageBox.confirm($t('mdmDup.mergeConfirm'), cur.value.dup.pair);
  busy.value = true;
  try {
    const fields = Object.fromEntries(Object.entries(pick).filter(([, v]) => v === 'b'));
    const r = await post('/api/mdm/merge', { dup: cur.value.dup.id, survivor_id: survivor.value, fields });
    (r.pending_approval ? ElMessage.warning : ElMessage.success)(r.msg || $t('common.completed'));
    cur.value = null; loadPairs();
  } finally { busy.value = false; }
}
onMounted(async () => { await loadPairs(); if (route.query.id) open(Number(route.query.id)); else if (pairs.value.length) open(pairs.value[0].id); });
</script>

<style scoped>
.wrap { display: grid; grid-template-columns: 320px 1fr; gap: var(--hm-gap); }
.lst { list-style: none; margin: 0; padding: 0; max-height: 620px; overflow: auto; }
.lst li { padding: 8px 6px; border-bottom: 1px solid var(--hm-hairline); cursor: pointer; display: flex; flex-direction: column; gap: 2px; }
.lst li.on { background: var(--hm-surface-3); } .lst li .t { font-weight: 500; }
.sv { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin-bottom: 6px; } .refs { margin-bottom: 8px; }
.acts { display: flex; justify-content: flex-end; gap: 8px; margin-top: 10px; }
@media (max-width: 900px) { .wrap { grid-template-columns: 1fr; } }
</style>
