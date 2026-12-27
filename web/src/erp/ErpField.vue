<template>
  <RefSelect v-if="f?.t === 'ref'" :model-value="modelValue" :entity="f.ref" :label="label" :filter="refFilter(f, form, head)" @update:model-value="out" />
  <PickSelect v-else-if="f?.pick" :model-value="modelValue" :kind="f.pick" :many="f.many" :path="entity + '.' + name" :ctx="byCtx(f, form, head)" @update:model-value="out" />
  <el-select v-else-if="f?.t === 'enum'" :model-value="modelValue" clearable style="width: 100%" @update:model-value="out">
    <el-option v-for="[k, lab] in enumOpts(f, modelValue)" :key="k" :label="lab" :value="k" />
  </el-select>
  <el-date-picker v-else-if="f?.t === 'date'" :model-value="modelValue" type="date" value-format="YYYY-MM-DD" style="width: 100%" @update:model-value="out" />
  <el-date-picker v-else-if="f?.t === 'datetime'" :model-value="modelValue" type="datetime" value-format="YYYY-MM-DD HH:mm:ss" style="width: 100%"
    @update:model-value="out" />
  <el-input-number v-else-if="f?.t === 'int' || f?.t === 'float'" :model-value="modelValue ?? undefined" :controls="false" style="width: 100%"
    @update:model-value="out" />
  <el-switch v-else-if="f?.t === 'bool'" :model-value="!!modelValue" @update:model-value="out" />
  <el-input v-else :model-value="modelValue" :type="f?.t === 'text' ? 'textarea' : 'text'" :rows="2" @update:model-value="out" />
</template>

<script setup lang="ts">
// One field of an ERP document form: control chosen by the type in the entity schema (/api/meta) (reference → RefSelect, unit / currency / role → PickSelect, options → dropdown, date, number, switch, text).
import { computed } from 'vue';
import RefSelect from '../components/RefSelect.vue';
import PickSelect from '../components/PickSelect.vue';
import { byCtx, refFilter } from '../components/cascade';
import { enumOpts } from '../enumOpts';
import { field } from './docs';

// form: the document (header) or the line this field belongs to; head: the header, for a line whose parent field is left empty
const props = defineProps<{ modelValue: any; entity: string; name: string; label?: string; form?: any; head?: any }>();
const emit = defineEmits(['update:modelValue']);
const f = computed(() => field(props.entity, props.name));
// A cleared dropdown / date gives undefined, which JSON drops: pass null so the emptied field is saved
const out = (v: any) => emit('update:modelValue', v === undefined ? null : v);
</script>
