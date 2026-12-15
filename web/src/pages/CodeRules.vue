<template>
  <div class="page" data-test="code-rules">
    <HmPageHead :title="$t('codeRules.title')" :sub="$t('codeRules.sub')">
      <el-button @click="router.push('/e/code_seg_type')">{{ $t('codeRules.segTypes') }}</el-button>
    </HmPageHead>
    <div class="cols">
      <HmCard :title="$t('codeRules.documents')" flush class="list">
        <el-input v-model="q" size="small" clearable :placeholder="$t('codeRules.search')" class="lq" />
        <div v-for="e in shownEnts" :key="e.name" class="li" :class="{ on: cur?.entity === e.name }" :data-test="'cr-ent-' + e.name" @click="pick(e)">
          <div>{{ e.label }} <HmTag v-if="rules[e.name]" :tone="rules[e.name].status === 'active' ? 'ok' : 'neutral'">{{ rules[e.name].status === 'active' ? $t('codeRules.custom') : $t('codeRules.off') }}</HmTag></div>
          <div class="small muted hm-mono">{{ rules[e.name]?.pattern_text || e.builtin }}</div>
        </div>
      </HmCard>
      <HmCard v-if="cur" :title="cur.label" class="ed">
        <el-form label-width="90px">
          <el-form-item :label="$t('codeRules.name')"><el-input v-model="cur.name" /></el-form-item>
          <el-form-item :label="$t('codeRules.status')"><el-switch v-model="cur.on" :active-text="$t('codeRules.useRule')" :inactive-text="$t('codeRules.useBuiltin0', [cur.builtin])" /></el-form-item>
        </el-form>
        <table class="hm-table dense"><thead><tr><th>#</th><th>{{ $t('codeRules.segType') }}</th><th>{{ $t('codeRules.params') }}</th><th /></tr></thead>
          <tbody><tr v-for="(s, i) in cur.segments" :key="i">
            <td>{{ i + 1 }}</td>
            <td><el-select v-model="s.type" size="small" style="width:130px" @change="preview"><el-option v-for="t in types" :key="t.type" :label="t.name" :value="t.type" /></el-select></td>
            <td>
              <el-input v-if="s.type === 'const' || s.type === 'sep'" v-model="s.value" size="small" style="width:160px" @change="preview" />
              <el-select v-else-if="s.type === 'date'" v-model="s.format" size="small" style="width:160px" @change="preview">
                <el-option v-for="f in ['yyyyMMdd', 'yyMMdd', 'yyyyMM', 'yyMM', 'yyyy', 'yy']" :key="f" :label="f" :value="f" /></el-select>
              <el-input-number v-else-if="s.type === 'seq'" v-model="s.width" :min="1" :max="8" size="small" @change="preview" />
              <span v-else class="fld"><el-select v-model="s.field" size="small" filterable style="width:160px" @change="preview"><el-option v-for="f in fields" :key="f.name" :label="f.label" :value="f.name" /></el-select>
                <el-input-number v-model="s.length" :min="0" :max="20" size="small" :placeholder="$t('codeRules.length')" @change="preview" /></span>
            </td>
            <td class="acts"><el-button link size="small" :disabled="i === 0" @click="move(i, -1)">↑</el-button><el-button link size="small" :disabled="i === cur.segments.length - 1" @click="move(i, 1)">↓</el-button>
              <el-button link size="small" type="danger" @click="cur.segments.splice(i, 1); preview()">{{ $t('common.delete') }}</el-button></td></tr></tbody></table>
        <div class="bar"><el-button size="small" @click="cur.segments.push({ type: 'const', value: '' })">{{ $t('codeRules.addSeg') }}</el-button><span class="grow" />
          <span v-if="pv" class="pv" data-test="cr-sample">{{ $t('codeRules.sample0', [pv.sample]) }} · {{ $t('codeRules.reset0', [pv.reset]) }}</span><span v-if="err" class="err">{{ err }}</span></div>
        <div class="bar"><el-button type="primary" :loading="busy" data-test="cr-save" @click="save">{{ $t('common.save') }}</el-button></div>
      </HmCard>
      <HmEmpty v-else compact :title="$t('codeRules.pick')" />
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// Numbering rules: per document type, segments of fixed text, date, sequence, field value and separators; preview before saving.
import { ElMessage } from 'element-plus';
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { call, ent, get, post, put } from '../api';

const router = useRouter();
const types = ref<any[]>([]), ents = ref<any[]>([]), rules = ref<Record<string, any>>({}), q = ref('');
const cur = ref<any>(null), pv = ref<any>(null), err = ref(''), busy = ref(false);
const shownEnts = computed(() => ents.value.filter((e) => !q.value || `${e.label} ${e.name}`.toLowerCase().includes(q.value.toLowerCase())));
const fields = computed(() => (ent(cur.value?.entity)?.fields || []).filter((f: any) => ['str', 'ref', 'enum'].includes(f.t) && f.name !== 'code'));
async function load() {
  const m = await get('/api/cfg/code_rules/meta');
  types.value = m.types; ents.value = m.entities;
  rules.value = Object.fromEntries((await get('/api/e/code_rule?size=500')).items.map((r: any) => [r.entity, r]));
}
function pick(e: any) {
  const r = rules.value[e.name];
  cur.value = { entity: e.name, label: e.label, builtin: e.builtin, id: r?.id, name: r?.name || e.label, on: r ? r.status === 'active' : true,
    segments: JSON.parse(JSON.stringify(r?.segments || [{ type: 'const', value: e.builtin.split('{')[0] }, { type: 'date', format: 'yyMMdd' }, { type: 'seq', width: 3 }])) };
  preview();
}
function move(i: number, d: number) { const s = cur.value.segments; [s[i], s[i + d]] = [s[i + d], s[i]]; preview(); }
async function preview() {
  err.value = ''; pv.value = null;
  try { pv.value = await call('POST', '/api/cfg/code_rules/preview', { entity: cur.value.entity, segments: cur.value.segments }, true); } catch (e: any) { err.value = e?.message || String(e); }
}
async function save() {
  busy.value = true;
  try {
    const body = { entity: cur.value.entity, name: cur.value.name, segments: cur.value.segments, status: cur.value.on ? 'active' : 'disabled' };
    if (cur.value.id) await put('/api/e/code_rule/' + cur.value.id, body); else cur.value.id = (await post('/api/e/code_rule', body)).id;
    ElMessage.success($t('common.saved')); await load();
  } finally { busy.value = false; }
}
onMounted(load);
</script>

<style scoped>
.cols { display: grid; grid-template-columns: 300px minmax(0, 1fr); gap: var(--hm-gap); align-items: start; } @media (max-width: 900px) { .cols { grid-template-columns: 1fr; } }
.lq { margin: 8px; width: calc(100% - 16px); }
.li { padding: 7px 12px; border-top: 1px solid var(--hm-hairline); cursor: pointer; } .li:hover { background: var(--hm-surface-3); } .li.on { background: var(--hm-primary-soft); }
.bar { display: flex; gap: 8px; align-items: center; margin-top: 10px; flex-wrap: wrap; } .grow { flex: 1; }
.pv { font-family: var(--hm-font-mono); background: var(--hm-surface-2); padding: 4px 8px; border-radius: var(--hm-r-sm); } .err { color: var(--hm-danger, #dc2626); }
.fld { display: inline-flex; gap: 6px; } .acts { white-space: nowrap; }
</style>
