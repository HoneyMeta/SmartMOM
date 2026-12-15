<template>
  <div class="pr">
    <div v-for="(r, i) in rows" :key="i" class="row">
      <el-input v-model="r.id" size="small" class="c-id hm-mono" placeholder="id" @input="emitNow" />
      <el-input v-model="r.name" size="small" class="c-n" :placeholder="$t('iot.name')" @input="emitNow" />
      <el-select v-model="r.type" size="small" class="c-t" @change="emitNow"><el-option v-for="t in ['int', 'float', 'bool', 'enum', 'text']" :key="t" :label="t" :value="t" /></el-select>
      <el-input v-if="r.type === 'enum'" v-model="r._enum" size="small" class="c-e" placeholder="1=A;2=B" @input="emitNow" />
      <el-input v-else v-model="r.unit" size="small" class="c-e" :placeholder="$t('iot.unit')" @input="emitNow" />
      <el-checkbox v-model="r.required" size="small" @change="emitNow">{{ $t('iot.required') }}</el-checkbox>
      <el-button link type="danger" size="small" @click="rows.splice(i, 1); emitNow()"><el-icon><Delete /></el-icon></el-button>
    </div>
    <el-button size="small" @click="rows.push({ id: '', name: '', type: 'float' }); emitNow()"><el-icon><Plus /></el-icon>{{ $t('iot.addParam') }}</el-button>
  </div>
</template>

<script setup lang="ts">
// Editor for service input / output and event output parameters: id, name, type, unit (or enum "1=A;2=B"), required.
import { ref, watch } from 'vue';
import { enumText, parseEnum } from './common';

const props = defineProps<{ modelValue: any[] }>();
const emit = defineEmits(['update:modelValue']);
const rows = ref<any[]>([]);
watch(() => props.modelValue, (v) => {
  if (v === undefined || JSON.stringify(v) === JSON.stringify(out())) return;
  rows.value = (v || []).map((x: any) => ({ ...x, _enum: enumText(x.enum) }));
}, { immediate: true });
function out() {
  return rows.value.filter((r) => r.id).map((r) => {
    const x: any = { id: r.id, name: r.name || r.id, type: r.type || 'float' };
    if (r.type === 'enum') x.enum = parseEnum(r._enum); else if (r.unit) x.unit = r.unit;
    if (r.required) x.required = true;
    return x;
  });
}
function emitNow() { emit('update:modelValue', out()); }
</script>

<style scoped>
.pr { width: 100%; }
.row { display: flex; gap: 6px; align-items: center; margin-bottom: 6px; }
.c-id { width: 110px; } .c-n { width: 110px; } .c-t { width: 80px; } .c-e { width: 120px; }
</style>
