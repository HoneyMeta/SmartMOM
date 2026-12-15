<template>
  <div class="page fx" data-test="formula-editor">
    <HmPageHead :title="$t('formulaEditor.title')" :sub="$t('formulaEditor.sub')">
      <el-button type="primary" data-test="fx-new" @click="newOne"><el-icon><Plus /></el-icon>{{ $t('formulaEditor.new') }}</el-button>
    </HmPageHead>
    <div class="cols">
      <HmCard :title="$t('formulaEditor.formulas')" flush class="list">
        <el-input v-model="q" size="small" clearable :placeholder="$t('formulaEditor.search')" class="lq" />
        <div v-for="f in shownList" :key="f.id" class="li" :class="{ on: cur.id === f.id }" :data-test="'fx-item-' + f.code" @click="pick(f)">
          <div><b class="hm-mono">{{ f.code }}</b> {{ f.name }}</div>
          <div class="small muted ell hm-mono">{{ f.expression }}</div>
          <div v-if="f.used_by" class="small muted">{{ $t('formulaEditor.usedBy0', [f.used_by]) }}</div>
        </div>
        <HmEmpty v-if="!shownList.length" compact :title="$t('formulaEditor.none')" />
      </HmCard>

      <HmCard :title="cur.id ? cur.code + ' ' + (cur.name || '') : $t('formulaEditor.new')" class="ed">
        <el-form label-width="96px">
          <div class="row2">
            <el-form-item :label="$t('formulaEditor.name')" required><el-input v-model="cur.name" data-test="fx-name" /></el-form-item>
            <el-form-item :label="$t('formulaEditor.entity')">
              <el-select v-model="cur.entity" clearable filterable style="width:100%" :placeholder="$t('formulaEditor.generic')" data-test="fx-entity" @change="loadFields">
                <el-option v-for="e in entities" :key="e.name" :label="e.label + ' · ' + e.name" :value="e.name" />
              </el-select>
            </el-form-item>
          </div>
          <el-form-item :label="$t('formulaEditor.expression')" required>
            <el-input ref="exprEl" v-model="cur.expression" type="textarea" :rows="5" class="hm-mono" data-test="fx-expr" @input="dirty = true" />
          </el-form-item>
          <div class="row2">
            <el-form-item :label="$t('formulaEditor.rtype')"><el-select v-model="cur.rtype" style="width:100%">
              <el-option v-for="(v, k) in RT" :key="k" :label="v" :value="k" /></el-select></el-form-item>
            <el-form-item :label="$t('formulaEditor.description')"><el-input v-model="cur.description" /></el-form-item>
          </div>
        </el-form>
        <div class="bar">
          <el-button type="primary" :loading="busy" data-test="fx-save" @click="save">{{ $t('common.save') }}</el-button>
          <el-input-number v-model="testId" :controls="false" :placeholder="$t('formulaEditor.recordId')" size="default" style="width:130px" :disabled="!cur.entity" />
          <el-button data-test="fx-test" @click="test">{{ $t('formulaEditor.test') }}</el-button>
          <span v-if="res" class="res" :class="{ err: !res.ok }" data-test="fx-result">{{ res.ok ? $t('formulaEditor.result0', [fmt(res.value)]) : res.error }}</span>
          <span class="grow" />
          <el-popconfirm v-if="cur.id" :title="$t('formulaEditor.confirmDelete')" @confirm="remove"><template #reference><el-button type="danger" plain>{{ $t('common.delete') }}</el-button></template></el-popconfirm>
        </div>
        <div v-if="res?.refs?.funcs?.length" class="small muted refs">{{ $t('formulaEditor.funcsUsed0', [res.refs.funcs.join(', ')]) }}</div>
      </HmCard>

      <HmCard :title="$t('formulaEditor.palette')" flush class="pal">
        <el-tabs v-model="tab" class="ptabs">
          <el-tab-pane :label="$t('formulaEditor.functions')" name="fn">
            <el-input v-model="fq" size="small" clearable :placeholder="$t('formulaEditor.searchFn')" class="lq" />
            <div v-for="(fs, cat) in byCat" :key="cat" class="cat">
              <div class="ch">{{ cat }}</div>
              <div v-for="f in fs" :key="f.name" class="fn" :title="f.desc + '\n' + f.example" :data-test="'fx-fn-' + f.name" @click="insert(f.name + '()', -1)">
                <span class="hm-mono">{{ f.sig }}</span><span class="small muted">{{ f.desc }}</span>
              </div>
            </div>
          </el-tab-pane>
          <el-tab-pane :label="$t('formulaEditor.fields')" name="fd" :disabled="!cur.entity">
            <div v-for="f in fields" :key="f.name" class="fn" @click="insert(f.name)"><span class="hm-mono">{{ f.name }}</span><span class="small muted">{{ f.label }}</span></div>
            <HmEmpty v-if="!fields.length" compact :title="$t('formulaEditor.pickEntity')" />
          </el-tab-pane>
        </el-tabs>
      </HmCard>
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// Formula editor (smartmom/rules/formula.py): ~90 Excel-like functions shared by validation rules, default values and alert rules.
import { ElMessage } from 'element-plus';
import { computed, nextTick, onMounted, ref } from 'vue';
import { del, get, post, put, session } from '../api';

const list = ref<any[]>([]), q = ref(''), fq = ref(''), tab = ref('fn');
const funcs = ref<any[]>([]), fields = ref<any[]>([]);
const cur = ref<any>({ rtype: 'number' }), res = ref<any>(null), busy = ref(false), dirty = ref(false), testId = ref<number | undefined>();
const exprEl = ref<any>();
const RT = computed(() => (session.meta?.entities || []).find((e: any) => e.name === 'formula_def')?.fields?.find((f: any) => f.name === 'rtype')?.enum || {});
const entities = computed(() => (session.meta?.entities || []).filter((e: any) => !e.internal).map((e: any) => ({ name: e.name, label: e.label })));
const shownList = computed(() => list.value.filter((f) => !q.value || `${f.code} ${f.name} ${f.expression}`.toLowerCase().includes(q.value.toLowerCase())));
const byCat = computed(() => {
  const out: Record<string, any[]> = {};
  const k = fq.value.trim().toLowerCase();
  for (const f of funcs.value) if (!k || `${f.name} ${f.desc}`.toLowerCase().includes(k)) (out[f.cat] ||= []).push(f);
  return out;
});
const fmt = (v: any) => Array.isArray(v) ? '[' + v.join(', ') + ']' : v === null || v === undefined ? 'NULL' : typeof v === 'boolean' ? (v ? 'TRUE' : 'FALSE') : String(v);

async function load() { list.value = (await get('/api/e/formula_def?size=500&sort=code')).items; }
async function loadFields() { fields.value = cur.value.entity ? (await get('/api/rules/fields?entity=' + cur.value.entity)).items : []; }
function pick(f: any) { cur.value = { ...f }; res.value = null; dirty.value = false; testId.value = undefined; loadFields(); }
function newOne() { cur.value = { rtype: 'number', expression: '', name: '' }; res.value = null; fields.value = []; }
function insert(txt: string, back = 0) {
  const ta = exprEl.value?.textarea as HTMLTextAreaElement | undefined;
  const s = cur.value.expression || '', a = ta ? ta.selectionStart : s.length, b = ta ? ta.selectionEnd : s.length;
  cur.value.expression = s.slice(0, a) + txt + s.slice(b);
  nextTick(() => { if (ta) { ta.focus(); const p = a + txt.length + back; ta.setSelectionRange(p, p); } });
}
async function test() {
  res.value = await post('/api/rules/formula/test', { expression: cur.value.expression, entity: cur.value.entity || null, record_id: testId.value || null });
}
async function save() {
  if (!cur.value.name || !cur.value.expression) { ElMessage.warning($t('formulaEditor.nameAndExpr')); return; }
  busy.value = true;
  try {
    const body = { name: cur.value.name, expression: cur.value.expression, entity: cur.value.entity || null, rtype: cur.value.rtype, description: cur.value.description || '' };
    if (cur.value.id) await put('/api/e/formula_def/' + cur.value.id, body);
    else { const r = await post('/api/e/formula_def', body); cur.value.id = r.id; }
    ElMessage.success($t('common.saved')); await load();
    const f = list.value.find((x) => x.id === cur.value.id); if (f) cur.value = { ...f };
  } finally { busy.value = false; }
}
async function remove() { await del('/api/e/formula_def/' + cur.value.id); ElMessage.success($t('common.deleted')); newOne(); load(); }
onMounted(async () => { funcs.value = (await get('/api/rules/functions')).items; await load(); });
</script>

<style scoped>
.cols { display: grid; grid-template-columns: 260px minmax(0, 1fr) 320px; gap: var(--hm-gap); align-items: start; }
@media (max-width: 1200px) { .cols { grid-template-columns: 1fr; } }
.lq { margin: 8px; width: calc(100% - 16px); }
.li { padding: 8px 12px; border-top: 1px solid var(--hm-hairline); cursor: pointer; } .li:hover { background: var(--hm-surface-3); }
.li.on { background: var(--hm-primary-soft); } .ell { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.row2 { display: grid; grid-template-columns: 1fr 1fr; gap: 0 12px; } @media (max-width: 700px) { .row2 { grid-template-columns: 1fr; } }
.bar { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; } .grow { flex: 1; }
.res { font-family: var(--hm-font-mono); background: var(--hm-surface-2); padding: 4px 8px; border-radius: var(--hm-r-sm); } .res.err { color: var(--hm-danger, #dc2626); }
.refs { margin-top: 8px; }
.pal { max-height: calc(100vh - 180px); overflow: auto; } .ptabs { padding: 0 8px; }
.cat .ch { font-size: var(--hm-fs-2xs); color: var(--hm-text-3); padding: 8px 4px 2px; letter-spacing: .04em; }
.fn { display: flex; flex-direction: column; padding: 4px 6px; border-radius: var(--hm-r-sm); cursor: pointer; } .fn:hover { background: var(--hm-surface-3); }
</style>
