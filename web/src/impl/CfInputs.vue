<template>
  <!-- Custom fields of an entity (M3) for pages with their own forms (reporting dialogs…): role-based required / hidden / read-only like EntityPage -->
  <div v-if="fields.length" class="cfi" :class="{ big }" data-test="cf-inputs">
    <div v-for="f in fields" :key="f.name" class="cf" :data-field="f.name">
      <label>{{ f.label }}<i v-if="f.req" class="req">*</i></label>
      <template v-if="f.roRole"><span class="muted">{{ text(f) }}</span></template>
      <div v-else-if="f.t === 'enum' && big && Object.keys(f.enum || {}).length <= 12" class="opts">
        <button v-for="(l, k) in f.enum" :key="k" type="button" class="op" :class="{ on: modelValue[f.name] === k }" :data-test="'cf-' + f.name + '-' + k" @click="set(f.name, modelValue[f.name] === k ? null : k)">{{ l }}</button>
      </div>
      <el-select v-else-if="f.t === 'enum'" :model-value="modelValue[f.name]" clearable :size="big ? 'large' : 'default'" style="width:100%" :data-test="'cf-' + f.name" @update:model-value="(v: any) => set(f.name, v)">
        <el-option v-for="(l, k) in f.enum" :key="k" :label="l" :value="k" /></el-select>
      <RefSelect v-else-if="f.t === 'ref'" :model-value="modelValue[f.name]" :entity="f.ref" @update:model-value="(v: any) => set(f.name, v)" />
      <el-input-number v-else-if="f.t === 'float' || f.t === 'int'" :model-value="modelValue[f.name]" :controls="false" style="width:100%" @update:model-value="(v: any) => set(f.name, v)" />
      <el-date-picker v-else-if="f.t === 'date'" :model-value="modelValue[f.name]" type="date" value-format="YYYY-MM-DD" style="width:100%" @update:model-value="(v: any) => set(f.name, v)" />
      <CfFile v-else-if="f.t === 'file'" :model-value="modelValue[f.name]" @update:model-value="(v: any) => set(f.name, v)" />
      <el-input v-else :model-value="modelValue[f.name]" :size="big ? 'large' : 'default'" :data-test="'cf-' + f.name" @update:model-value="(v: any) => set(f.name, v)" />
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { ent } from '../api';
import RefSelect from '../components/RefSelect.vue';
import CfFile from './CfFile.vue';
import { layoutGroups } from './forms';

const props = withDefaults(defineProps<{ entity: string; modelValue: Record<string, any>; big?: boolean }>(), { big: false });
const emit = defineEmits<{ 'update:modelValue': [v: Record<string, any>] }>();
const fields = computed(() => layoutGroups(ent(props.entity), (ent(props.entity)?.fields || []).filter((f: any) => f.cf)).flatMap((g: any) => g.fields));
const set = (k: string, v: any) => emit('update:modelValue', { ...props.modelValue, [k]: v });
const text = (f: any) => { const v = props.modelValue[f.name]; return v === null || v === undefined || v === '' ? '—' : f.enum?.[v] || v; };
/** Labels of role-required custom fields that are still empty (call before submitting). */
function missing(): string[] { return fields.value.filter((f: any) => f.req && !f.roRole && [null, undefined, ''].includes(props.modelValue[f.name])).map((f: any) => f.label); }
defineExpose({ missing, fields });
</script>

<style scoped>
.cfi { display: grid; grid-template-columns: 1fr 1fr; gap: 8px 12px; margin-top: 10px; }
.cfi.big { grid-template-columns: 1fr; }
.cf label { display: block; font-size: var(--hm-fs-xs); color: var(--hm-text-2); margin-bottom: 4px; } .req { color: var(--hm-fault-ink); font-style: normal; margin-left: 2px; }
.opts { display: flex; flex-wrap: wrap; gap: 8px; }
.op { min-width: 56px; padding: 10px 14px; font-size: 18px; border: 1px solid var(--hm-border); border-radius: var(--hm-r-md); background: var(--hm-surface); cursor: pointer; }
.op.on { background: var(--hm-primary); color: #fff; border-color: var(--hm-primary); }
.muted { color: var(--hm-text-3); }
</style>
