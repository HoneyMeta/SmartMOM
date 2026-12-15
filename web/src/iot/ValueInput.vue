<template>
  <span class="vi">
  <el-switch v-if="p?.type === 'bool'" :model-value="!!modelValue" :active-text="(p.enum || {})['true'] || $t('iot.on')" :inactive-text="(p.enum || {})['false'] || $t('iot.off')"
             @update:model-value="(v: any) => emit('update:modelValue', v)" />
  <el-select v-else-if="p?.type === 'enum'" :model-value="modelValue === null || modelValue === undefined ? '' : String(modelValue)" style="width: 220px"
             @update:model-value="(v: any) => emit('update:modelValue', v)">
    <el-option v-for="(lab, k) in p.enum || {}" :key="k" :label="`${lab} (${k})`" :value="String(k)" />
  </el-select>
  <el-input-number v-else-if="p?.type === 'int' || p?.type === 'float'" :model-value="modelValue ?? undefined" :min="p.min ?? -Infinity" :max="p.max ?? Infinity"
                   :step="p.step || (p.type === 'int' ? 1 : 0.1)" :precision="p.type === 'int' ? 0 : undefined" controls-position="right" style="width: 200px"
                   @update:model-value="(v: any) => emit('update:modelValue', v)" />
  <el-input v-else :model-value="modelValue ?? ''" style="width: 260px" @update:model-value="(v: any) => emit('update:modelValue', v)" />
  <span v-if="p?.unit && (p.type === 'int' || p.type === 'float')" class="u">{{ p.unit }}</span>
  <span v-if="(p?.type === 'int' || p?.type === 'float') && (p.min !== undefined || p.max !== undefined)" class="u small">[{{ p.min ?? '—' }}, {{ p.max ?? '—' }}]</span>
  </span>
</template>

<script setup lang="ts">
// Input for one thing-model value (property or service parameter): switch for bool, select for enum, number box with range for int / float, text otherwise.
defineProps<{ modelValue: any; p: any }>();
const emit = defineEmits(['update:modelValue']);
</script>

<style scoped>
.vi { display: inline-flex; align-items: center; flex-wrap: wrap; }
.u { margin-left: 6px; color: var(--hm-text-3); }
</style>
