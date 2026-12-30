<template>
  <!-- Condition of a validation rule: picked from lists (field, comparison, value or another field); a formula for anything the lists cannot say. -->
  <div class="rb" data-test="rule-builder">
    <p v-if="!known(entity)" class="muted small">{{ $t('ruleBuilder.pickObject') }}</p>
    <template v-else>
      <el-radio-group :model-value="mode" size="small" @update:model-value="switchTo">
        <el-radio-button value="pick" data-test="rb-pick">{{ $t('ruleBuilder.modePick') }}</el-radio-button>
        <el-radio-button value="formula" data-test="rb-formula">{{ $t('ruleBuilder.modeFormula') }}</el-radio-button>
      </el-radio-group>
      <template v-if="mode === 'pick'">
        <p class="muted small hint">{{ $t('ruleBuilder.hint') }}
          <template v-if="rule.conds.length > 1"><el-select v-model="rule.all" size="small" style="width: 130px" data-test="rb-join" @change="push"><el-option :value="true" :label="$t('ruleBuilder.all')" /><el-option :value="false" :label="$t('ruleBuilder.any')" /></el-select></template></p>
        <div v-for="(c, i) in rule.conds" :key="i" class="c" :data-test="'rb-cond-' + i">
          <el-select-v2 v-model="c.f" :options="groups" filterable class="f" :placeholder="$t('ruleBuilder.field')" :height="300" data-test="rb-field" @change="() => fieldChanged(c)" />
          <el-select v-model="c.op" class="o" data-test="rb-op" @change="() => opChanged(c)"><el-option v-for="[k, v] in opsOf(d(c))" :key="k" :value="k" :label="v" /></el-select>
          <template v-if="!noValue(c.op)">
            <el-select v-if="canCompareField(c.op) && (isNum(d(c)) || isDate(d(c)) || d(c)?.t === 'str')" v-model="c.kind" class="k" data-test="rb-kind" @change="() => { c.v = null; c.pct = 100; push(); }">
              <el-option value="val" :label="$t('ruleBuilder.fixed')" /><el-option value="field" :label="$t('ruleBuilder.otherField')" /><el-option v-if="isDate(d(c))" value="today" :label="$t('common.today')" /></el-select>
            <template v-if="c.kind === 'field'">
              <el-select-v2 v-model="c.v" :options="sameKind(c)" filterable class="f" :height="300" data-test="rb-other" @change="push" />
              <span v-if="isNum(d(c))" class="pct">&times; <el-input-number v-model="c.pct" :min="0.01" :max="100000" :controls="false" style="width: 74px" data-test="rb-pct" @change="push" /> %</span>
            </template>
            <template v-else-if="c.kind === 'val'">
              <el-select v-if="d(c)?.t === 'enum'" v-model="c.v" :multiple="c.op === 'in' || c.op === 'notin'" class="v" data-test="rb-val" @change="push"><el-option v-for="[k, v] in enumOpts(d(c), c.v)" :key="k" :value="k" :label="v" /></el-select>
              <span v-else-if="d(c)?.t === 'ref'" class="v"><RefSelect :key="c.f + refN" v-model="c.v" :entity="d(c)!.ref!" :label="names[`${d(c)!.ref}:${c.v}`]" data-test="rb-val" @update:model-value="() => { push(); loadName(c); }" /></span>
              <el-input-number v-else-if="isNum(d(c))" v-model="c.v" :controls="false" class="v" data-test="rb-val" @change="push" />
              <el-date-picker v-else-if="isDate(d(c))" v-model="c.v" type="date" value-format="YYYY-MM-DD" class="v" data-test="rb-val" @change="push" />
              <el-input v-else v-model="c.v" class="v" data-test="rb-val" @input="push" />
            </template>
          </template>
          <el-button link :aria-label="$t('common.delete')" data-test="rb-del" @click="rule.conds.splice(i, 1); push()"><el-icon><Delete /></el-icon></el-button>
        </div>
        <el-button size="small" data-test="rb-add" @click="add"><el-icon><Plus /></el-icon>{{ $t('ruleBuilder.add') }}</el-button>
        <p v-if="unfinished" class="warn small" data-test="rb-unfinished">{{ $t('ruleBuilder.unfinished', [unfinished]) }}</p>
        <p v-else-if="rule.conds.length" class="pv" data-test="rb-words">{{ $t('ruleBuilder.passWhen') }} {{ words(rule, entity, names) }}</p>
      </template>
      <template v-else>
        <el-input :model-value="modelValue" type="textarea" :rows="3" class="hm-mono mt" data-test="rb-text" @update:model-value="(v: string) => emit('update:modelValue', v)" />
        <p class="muted small hint">{{ $t('ruleBuilder.formulaHint') }} <router-link to="/config/formulas" target="_blank">{{ $t('nav.formulaEditor') }}</router-link></p>
      </template>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue';
import { ElMessageBox } from 'element-plus';
import { get } from '../api';
import { codeName } from '../design/format';
import { enumOpts } from '../enumOpts';
import { $t } from '../i18n';
import RefSelect from './RefSelect.vue';
import { build, canCompareField, complete, fieldDef, fieldGroups, isDate, isNum, known, noValue, opsOf, parse, words, type Cond, type Rule } from './ruleExpr';

const props = defineProps<{ modelValue: any; entity: string; lines?: boolean }>();
const emit = defineEmits(['update:modelValue']);
const rule = reactive<Rule>({ all: true, conds: [] }), mode = ref<'pick' | 'formula'>('pick'), names = reactive<Record<string, string>>({}), refN = ref(0);
const blankCond = (): Cond => ({ f: '', op: '', kind: 'val', v: null, pct: 100 });
const d = (c: Cond) => (c.f ? fieldDef(props.entity, c.f) : null);
const toOpt = (g: { label: string; options: any[] }) => ({ label: g.label, options: g.options.map((x) => ({ value: x.name, label: x.label })) });
const groups = computed(() => fieldGroups(props.entity, props.lines).map(toOpt).filter((g) => g.options.length));
// Another field to compare with: one of the same kind (numbers with numbers, dates with dates)
const sameKind = (c: Cond) => {
  const x = d(c), same = (y: any) => (isNum(x) ? isNum(y) : isDate(x) ? isDate(y) : y.t === 'str') && y.name !== c.f;
  return fieldGroups(props.entity, props.lines).map((g) => toOpt({ label: g.label, options: g.options.filter(same) })).filter((g) => g.options.length);
};
const unfinished = computed(() => rule.conds.findIndex((c) => !complete(c)) + 1);
let sent: string | null = null;          // the text this component wrote itself: no need to read it back
function push() {
  // Nothing half-finished gets saved: until every condition is complete the text stays empty, and the form asks for it
  sent = unfinished.value || !rule.conds.length ? '' : build(rule, props.entity);
  emit('update:modelValue', sent);
}
function read() {
  if (!known(props.entity)) return;
  const r = parse(props.modelValue || '', props.entity);
  mode.value = r ? 'pick' : 'formula';
  Object.assign(rule, r || { all: true, conds: [] });
  if (!rule.conds.length && r) rule.conds.push(blankCond());
  for (const c of rule.conds) loadName(c);
}
async function loadName(c: Cond) {
  const x = d(c);
  if (x?.t !== 'ref' || c.kind !== 'val' || !c.v || names[`${x.ref}:${c.v}`]) return;
  try { const it = (await get(`/api/e/${x.ref}?size=1&f_id=${c.v}`, true)).items[0]; if (it) { names[`${x.ref}:${c.v}`] = it.code && it.name ? codeName(it.code, it.name) : it.name || it.code || it.sn; refN.value++; } } catch { /* the number still shows */ }
}
function add() { rule.conds.push(blankCond()); push(); }
function fieldChanged(c: Cond) {
  const ops = opsOf(d(c));
  if (!ops.some(([k]) => k === c.op)) c.op = ops[0][0];
  c.kind = 'val'; c.v = c.op === 'in' || c.op === 'notin' ? [] : null; c.pct = 100;
  push();
}
function opChanged(c: Cond) {
  const many = c.op === 'in' || c.op === 'notin';
  if (many !== Array.isArray(c.v)) c.v = many ? (c.v ? [c.v] : []) : c.v?.[0] ?? null;
  if (!canCompareField(c.op)) c.kind = 'val';
  push();
}
async function switchTo(m: any) {
  if (m === 'formula') { mode.value = 'formula'; return; }
  const r = parse(props.modelValue || '', props.entity);
  if (!r) {
    try { await ElMessageBox.confirm($t('ruleBuilder.cannotShow'), $t('ruleBuilder.modePick')); } catch { return; }
    Object.assign(rule, { all: true, conds: [blankCond()] }); mode.value = 'pick'; push(); return;
  }
  Object.assign(rule, r.conds.length ? r : { all: true, conds: [blankCond()] }); mode.value = 'pick';
}
// Another object: its fields are different, so the conditions start again
watch(() => props.entity, (a, b) => { if (b && a !== b && known(b)) { Object.assign(rule, { all: true, conds: [blankCond()] }); mode.value = 'pick'; push(); } else read(); });
watch(() => props.modelValue, (v) => { if ((v || '') !== (sent || '')) { sent = v || ''; if (mode.value === 'pick') read(); } });
read();
</script>

<style scoped>
.rb { width: 100%; } .hint { margin: 6px 0; } .mt { margin-top: 8px; }
.c { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-bottom: 6px; padding: 6px 8px; border: 1px solid var(--hm-hairline); border-radius: var(--hm-r-md); background: var(--hm-surface-2); }
.f { width: 200px; } .o { width: 150px; } .k { width: 130px; } .v { width: 170px; display: inline-block; } .v :deep(.el-input__wrapper) { width: 100%; }
.pct { white-space: nowrap; color: var(--hm-text-2); }
.pv { margin: 8px 0 0; font-size: var(--hm-fs-sm); color: var(--hm-text-2); line-height: 1.6; } .warn { color: var(--hm-amber-ink); margin: 6px 0 0; }
</style>
