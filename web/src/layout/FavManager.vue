<template>
  <!-- Favourites: order (drag or arrows), groups, own names -->
  <el-dialog :model-value="modelValue" :title="$t('favs.manage')" width="min(680px, 96vw)" append-to-body destroy-on-close data-test="fav-manager" @update:model-value="(v: boolean) => emit('update:modelValue', v)">
    <p class="muted small">{{ $t('favs.note') }}</p>
    <div v-for="g in ['', ...groups]" :key="'g:' + g" class="grp" :data-test="'fm-group-' + (g || 'none')" @dragover.prevent @drop.prevent="drop(g)">
      <div class="gh">
        <template v-if="g">
          <el-icon class="muted"><Folder /></el-icon>
          <el-input :model-value="g" size="small" maxlength="30" class="gn" data-test="fm-group-name" @change="(v: string) => renameGroup(g, v)" />
          <span class="grow" />
          <el-button link :disabled="groups.indexOf(g) === 0" :title="$t('favs.up')" @click="shiftGroup(g, -1)"><el-icon><ArrowUp /></el-icon></el-button>
          <el-button link :disabled="groups.indexOf(g) === groups.length - 1" :title="$t('favs.down')" @click="shiftGroup(g, 1)"><el-icon><ArrowDown /></el-icon></el-button>
          <el-button link :title="$t('favs.removeGroup')" data-test="fm-group-del" @click="removeGroup(g)"><el-icon><Delete /></el-icon></el-button>
        </template>
        <span v-else class="muted small">{{ $t('favs.noGroup') }}</span>
      </div>
      <div v-for="(x, i) in of(g)" :key="x.p" class="it" :class="{ over: over === x.p }" draggable="true" :data-test="'fm-item-' + x.p"
        @dragstart="drag = x.p" @dragend="drag = over = ''" @dragover.prevent="over = x.p" @drop.stop.prevent="dropOn(x)">
        <el-icon class="hd" :title="$t('favs.dragHint')"><Rank /></el-icon>
        <el-input :model-value="x.n || ''" size="small" maxlength="40" :placeholder="label(x)" clearable class="nm" data-test="fm-name" @update:model-value="(v: string) => (x.n = v)" />
        <span class="muted small or" :title="label(x)">{{ x.n ? label(x) : '' }}</span>
        <el-select :model-value="x.g || ''" :empty-values="[null, undefined]" size="small" class="gs" data-test="fm-move" @update:model-value="(v: string) => (items = moveFav(items, x.p, v))">
          <el-option value="" :label="$t('favs.noGroup')" /><el-option v-for="n in groups" :key="n" :value="n" :label="n" /></el-select>
        <el-button link :disabled="i === 0" :title="$t('favs.up')" data-test="fm-up" @click="shift(g, i, -1)"><el-icon><ArrowUp /></el-icon></el-button>
        <el-button link :disabled="i === of(g).length - 1" :title="$t('favs.down')" data-test="fm-down" @click="shift(g, i, 1)"><el-icon><ArrowDown /></el-icon></el-button>
        <el-button link :title="$t('sideNav.unfav')" data-test="fm-del" @click="items = items.filter((y) => y.p !== x.p)"><el-icon><Close /></el-icon></el-button>
      </div>
      <p v-if="g && !of(g).length" class="muted small none">{{ $t('favs.empty') }}</p>
    </div>
    <div class="new"><el-input v-model="fresh" size="small" maxlength="30" :placeholder="$t('favs.groupName')" style="width: 220px" data-test="fm-new-name" @keydown.enter.prevent="addGroup" />
      <el-button size="small" :disabled="!fresh.trim() || groups.length >= GROUP_MAX" data-test="fm-new" @click="addGroup"><el-icon><Plus /></el-icon>{{ $t('favs.newGroup') }}</el-button></div>
    <template #footer><el-button @click="emit('update:modelValue', false)">{{ $t('common.cancel') }}</el-button>
      <el-button type="primary" :loading="busy" data-test="fm-save" @click="save">{{ $t('common.save') }}</el-button></template>
  </el-dialog>
</template>

<script setup lang="ts">
import { ElMessage } from 'element-plus';
import { ref, watch } from 'vue';
import { $t } from '../i18n';
import { changeFavs, favs, GROUP_MAX, moveFav, type Fav } from './favs';

const props = defineProps<{ modelValue: boolean; label: (x: Fav) => string }>();
const emit = defineEmits(['update:modelValue']);
const items = ref<Fav[]>([]), groups = ref<string[]>([]), fresh = ref(''), busy = ref(false), drag = ref(''), over = ref('');
let opened = new Set<string>();       // what the list held when the dialog was opened
const of = (g: string) => items.value.filter((x) => (x.g || '') === g);
watch(() => props.modelValue, (v) => { if (v) { opened = new Set(favs.items.map((x) => x.p)); items.value = favs.items.map((x) => ({ ...x })); groups.value = [...favs.groups]; fresh.value = ''; } }, { immediate: true });
function shift(g: string, i: number, dir: number) { const xs = of(g), o = xs[i + dir]; if (o) items.value = moveFav(items.value, xs[i].p, g, o.p, dir > 0); }
function shiftGroup(g: string, dir: number) { const a = [...groups.value], i = a.indexOf(g); a.splice(i, 1); a.splice(i + dir, 0, g); groups.value = a; }
function renameGroup(g: string, v: string) {
  const n = v.trim();
  if (!n || n === g) return;
  if (groups.value.includes(n)) { ElMessage.warning($t('favs.sameName')); return; }
  groups.value = groups.value.map((x) => (x === g ? n : x)); items.value = items.value.map((x) => (x.g === g ? { ...x, g: n } : x));
}
function removeGroup(g: string) { groups.value = groups.value.filter((x) => x !== g); items.value = items.value.map((x) => (x.g === g ? { ...x, g: undefined } : x)); }
function addGroup() {
  const n = fresh.value.trim();
  if (!n || groups.value.length >= GROUP_MAX) return;
  if (groups.value.includes(n)) { ElMessage.warning($t('favs.sameName')); return; }
  groups.value.push(n); fresh.value = '';
}
function drop(g: string) { if (drag.value) items.value = moveFav(items.value, drag.value, g); drag.value = over.value = ''; }
function dropOn(x: Fav) {
  const from = items.value.findIndex((y) => y.p === drag.value), to = items.value.findIndex((y) => y.p === x.p);
  if (drag.value) items.value = moveFav(items.value, drag.value, x.g, x.p, from >= 0 && from < to && (items.value[from].g || '') === (x.g || ''));
  drag.value = over.value = '';
}
async function save() {
  busy.value = true;
  const mine = items.value.map((x) => ({ ...x, n: x.n?.trim() || undefined })), gs = groups.value;
  // Starred or removed elsewhere (another tab) while this was open: keep that change
  const okk = await changeFavs((now) => ({ items: [...mine.filter((x) => now.some((y) => y.p === x.p)), ...now.filter((x) => !opened.has(x.p))], groups: gs })).finally(() => { busy.value = false; });
  if (okk) emit('update:modelValue', false); else ElMessage.error($t('sideNav.favFailed'));
}
</script>

<style scoped>
.grp { border: 1px solid var(--hm-hairline); border-radius: var(--hm-r-md); padding: 6px 8px; margin-top: 8px; } .gh { display: flex; align-items: center; gap: 6px; min-height: 26px; } .gn { width: 220px; }
.it { display: flex; align-items: center; gap: 6px; padding: 3px 4px; border-radius: var(--hm-r-sm); border-top: 2px solid transparent; } .it:hover { background: var(--hm-surface-3); } .it.over { border-top-color: var(--hm-primary); }
.hd { cursor: grab; color: var(--hm-text-3); } .nm { width: 210px; } .or { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; } .gs { width: 130px; }
.it :deep(.el-button + .el-button), .gh :deep(.el-button + .el-button) { margin-left: 2px; }
.grow { flex: 1; } .none { margin: 4px 0 2px 22px; } .new { display: flex; gap: 8px; margin-top: 10px; }
</style>
