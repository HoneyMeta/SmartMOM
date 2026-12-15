<template>
  <span class="docflow" data-test="docflow">
    <el-dropdown v-if="pushRules.length" trigger="click" @command="openPush" data-test="docflow-push">
      <el-button size="small" type="primary" plain>{{ $t('docflow.push') }}<el-icon class="el-icon--right"><ArrowDown /></el-icon></el-button>
      <template #dropdown><el-dropdown-menu>
        <el-dropdown-item v-for="r in pushRules" :key="r.code" :command="r" :disabled="!r.can" :data-test="'docflow-push-' + r.code">{{ r.target_label }}<span class="muted small"> · {{ r.label }}</span></el-dropdown-item>
      </el-dropdown-menu></template>
    </el-dropdown>
    <el-dropdown v-if="pullRules.length" trigger="click" @command="openPull" data-test="docflow-pull">
      <el-button size="small" plain>{{ $t('docflow.pull') }}<el-icon class="el-icon--right"><ArrowDown /></el-icon></el-button>
      <template #dropdown><el-dropdown-menu>
        <el-dropdown-item v-for="r in pullRules" :key="r.code" :command="r" :disabled="!r.can" :data-test="'docflow-pull-' + r.code">{{ r.source_label }}<span class="muted small"> · {{ r.label }}</span></el-dropdown-item>
      </el-dropdown-menu></template>
    </el-dropdown>
    <el-button v-if="rules.doc || pushRules.length || pullRules.length" size="small" data-test="docflow-links" @click="openLinks">{{ $t('docflow.links') }}</el-button>

    <!-- Push: source lines with remaining quantity -->
    <el-dialog v-model="pushOpen" :title="cur ? $t('docflow.pushTo0', [cur.target_label]) : ''" width="min(760px, 96vw)" append-to-body destroy-on-close>
      <div v-if="cur" class="small muted hint">{{ cur.label }}<span v-if="cur.botp"> · {{ cur.botp }}</span><span v-if="cur.done"> · {{ $t('docflow.writesBack') }}</span></div>
      <el-table v-if="cur?.lines" ref="pushTbl" :data="srcLines" size="small" border max-height="420" @selection-change="(v: any[]) => (pushSel = v)">
        <el-table-column type="selection" width="40" :selectable="(r: any) => r.remain > 0" />
        <el-table-column prop="seq" :label="$t('docflow.line')" width="60" />
        <el-table-column :label="$t('common.material')" min-width="160"><template #default="{ row }">{{ row.material__label || row.material || '—' }}</template></el-table-column>
        <el-table-column prop="qty" :label="$t('docflow.qty')" width="90" align="right" />
        <el-table-column prop="used" :label="$t('docflow.converted')" width="90" align="right" />
        <el-table-column :label="$t('docflow.thisTime')" width="140"><template #default="{ row }">
          <el-input-number v-model="row.take" :min="0" :controls="false" size="small" style="width:110px" :disabled="row.remain <= 0" />
        </template></el-table-column>
      </el-table>
      <p v-else-if="cur" class="small">{{ $t('docflow.wholeDocument') }}</p>
      <template #footer><el-button @click="pushOpen = false">{{ $t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="busy" data-test="docflow-push-ok" @click="doPush">{{ $t('docflow.generate') }}</el-button></template>
    </el-dialog>

    <!-- Pull: candidate source lines -->
    <el-dialog v-model="pullOpen" :title="cur ? $t('docflow.pullFrom0', [cur.source_label]) : ''" width="min(820px, 96vw)" append-to-body destroy-on-close>
      <div class="bar"><el-input v-model="pq" size="small" clearable :placeholder="$t('docflow.searchSourceNo')" style="width:220px" @change="loadCand" /></div>
      <el-table :data="cands" size="small" border max-height="420" v-loading="busy" @selection-change="(v: any[]) => (pullSel = v)">
        <el-table-column type="selection" width="40" />
        <el-table-column prop="src_code" :label="$t('docflow.sourceNo')" min-width="140" />
        <el-table-column v-if="cur?.lines" prop="seq" :label="$t('docflow.line')" width="60" />
        <el-table-column v-if="cur?.lines" :label="$t('common.material')" min-width="160"><template #default="{ row }">{{ row.material__label || row.material || '—' }}</template></el-table-column>
        <el-table-column v-if="cur?.lines" prop="remain" :label="$t('docflow.remaining')" width="90" align="right" />
        <el-table-column v-if="cur?.lines" :label="$t('docflow.thisTime')" width="140"><template #default="{ row }">
          <el-input-number v-model="row.take" :min="0" :controls="false" size="small" style="width:110px" />
        </template></el-table-column>
      </el-table>
      <template #footer><el-button @click="pullOpen = false">{{ $t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="busy" :disabled="!pullSel.length" data-test="docflow-pull-ok" @click="doPull">{{ $t('docflow.addSelected') }}</el-button></template>
    </el-dialog>

    <!-- Links: upstream / downstream documents -->
    <el-dialog v-model="linksOpen" :title="$t('docflow.links')" width="min(720px, 96vw)" append-to-body>
      <div v-for="k in ['up', 'down']" :key="k" class="lk">
        <h4>{{ k === 'up' ? $t('docflow.upstream') : $t('docflow.downstream') }}</h4>
        <div v-if="!(lk as any)[k]?.length" class="small muted">{{ $t('docflow.none') }}</div>
        <table v-else class="hm-table dense"><thead><tr><th>{{ $t('docflow.docType') }}</th><th>{{ $t('docflow.docNo') }}</th><th class="num">{{ $t('docflow.qty') }}</th><th>{{ $t('docflow.rule') }}</th></tr></thead>
          <tbody><tr v-for="x in (lk as any)[k]" :key="x.entity + x.id"><td>{{ x.label }}</td>
            <td><a class="lnk" :href="'/e/' + x.entity + '?id=' + x.id" @click.prevent="go(x)">{{ x.code || '#' + x.id }}</a></td>
            <td class="num">{{ x.lines ? x.qty : '' }}</td><td class="small muted">{{ (x.rules || []).join(', ') || $t('docflow.byReference') }}</td></tr></tbody></table>
      </div>
    </el-dialog>
  </span>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// Document conversion (smartmom/docflow): push to a downstream document, pull lines from upstream documents, show upstream / downstream links.
import { ElMessage } from 'element-plus';
import { computed, ref, watch } from 'vue';
import { useRouter } from 'vue-router';
import { get, post } from '../api';

const props = defineProps<{ entity: string; id: number }>();
const emit = defineEmits(['changed']);
const router = useRouter();
const CACHE: Record<string, any> = (window as any).__hmDocflow || ((window as any).__hmDocflow = {});
const rules = ref<any>({ push: [], pull: [] });
const pushRules = computed(() => rules.value.push || []), pullRules = computed(() => rules.value.pull || []);
const cur = ref<any>(null), busy = ref(false);
const pushOpen = ref(false), srcLines = ref<any[]>([]), pushSel = ref<any[]>([]), pushTbl = ref<any>();
const pullOpen = ref(false), cands = ref<any[]>([]), pullSel = ref<any[]>([]), pq = ref('');
const linksOpen = ref(false), lk = ref<any>({ up: [], down: [] });

async function loadRules() {
  if (!CACHE[props.entity]) CACHE[props.entity] = get('/api/docflow/rules?entity=' + encodeURIComponent(props.entity)).catch(() => ({ push: [], pull: [] }));
  rules.value = await CACHE[props.entity];
}
watch(() => props.entity, loadRules, { immediate: true });

async function openPush(r: any) {
  cur.value = r; srcLines.value = []; pushSel.value = [];
  if (r.lines) {
    srcLines.value = (await get(`/api/docflow/source_lines?rule=${encodeURIComponent(r.code)}&source_id=${props.id}`)).items.map((x: any) => ({ ...x, take: x.remain }));
    if (!srcLines.value.some((x) => x.remain > 0)) { ElMessage.info($t('docflow.nothingLeft')); return; }
  }
  pushOpen.value = true;
  setTimeout(() => srcLines.value.forEach((x) => x.remain > 0 && pushTbl.value?.toggleRowSelection(x, true)), 0);
}
async function doPush() {
  const r = cur.value;
  const lines = r.lines ? pushSel.value.filter((x) => x.take > 0).map((x) => ({ id: x.id, qty: x.take })) : undefined;
  if (r.lines && !lines?.length) { ElMessage.warning($t('docflow.selectLines')); return; }
  busy.value = true;
  try {
    const res = await post('/api/docflow/push', { rule: r.code, source_id: props.id, lines });
    ElMessage.success(res.msg || $t('docflow.generated')); pushOpen.value = false; emit('changed');
    router.push(`/e/${res.target}?id=${res.target_id}`);
  } finally { busy.value = false; }
}
async function openPull(r: any) {
  cur.value = r; pq.value = ''; pullSel.value = []; pullOpen.value = true; await loadCand();
}
async function loadCand() {
  busy.value = true;
  try {
    const qs = new URLSearchParams({ rule: cur.value.code, target_id: String(props.id), q: pq.value });
    cands.value = (await get('/api/docflow/candidates?' + qs)).items.map((x: any) => ({ ...x, take: x.remain }));
  } finally { busy.value = false; }
}
async function doPull() {
  busy.value = true;
  try {
    await post('/api/docflow/pull', { rule: cur.value.code, target_id: props.id, lines: pullSel.value.map((x) => ({ id: x.id, qty: cur.value.lines ? x.take : undefined })) });
    ElMessage.success($t('docflow.added')); pullOpen.value = false; emit('changed');
  } finally { busy.value = false; }
}
async function openLinks() {
  lk.value = await get(`/api/docflow/links?entity=${encodeURIComponent(props.entity)}&id=${props.id}`); linksOpen.value = true;
}
function go(x: any) { linksOpen.value = false; router.push(`/e/${x.entity}?id=${x.id}`); }
</script>

<style scoped>
.docflow { display: inline-flex; gap: 6px; flex-wrap: wrap; align-items: center; }
.hint { margin-bottom: 8px; } .bar { margin-bottom: 8px; }
.lk h4 { margin: 8px 0 6px; font-size: var(--hm-fs-sm); }
</style>
