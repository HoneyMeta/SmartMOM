<template>
  <div class="page" data-test="eam-scada">
    <HmPageHead :title="$t('eamScada.title')" :sub="$t('eamScada.sub')">
      <el-button type="primary" data-test="scada-new" @click="showNew = true"><el-icon><Plus /></el-icon>{{ $t('eamScada.new') }}</el-button>
      <el-button data-test="scada-screen" @click="openScreen"><el-icon><DataBoard /></el-icon>{{ $t('eamScada.screenCfg') }}</el-button>
      <el-button @click="router.push('/e/scada_view')">{{ $t('eamScada.table') }}</el-button>
    </HmPageHead>
    <el-segmented v-model="kind" :options="['', 'free', 'scene', 'template', 'screen'].map((k) => ({ label: $t(`eamScada.k_${k || 'all'}`), value: k }))" @change="load" />
    <div class="cards mt" v-loading="busy">
      <HmCard v-for="v in items" :key="v.id" hoverable class="vc" :data-test="`scada-card-${v.code}`">
        <div class="vh"><b>{{ v.name }}</b><HmTag :tone="v.status === 'published' ? 'ok' : 'neutral'">{{ lab('status', v.status) }}</HmTag></div>
        <div class="t3 small">{{ v.code }} · {{ lab('kind', v.kind) }} · {{ $t('eamScada.devicesN', [v.devices || 0]) }}</div>
        <div class="t2 small desc">{{ v.description || '' }}</div>
        <div v-if="v.share_token" class="small share"><el-icon><Link /></el-icon><a :href="`/scada/share/${v.share_token}`" target="_blank">{{ $t('eamScada.shareLink') }}</a></div>
        <div class="ops">
          <el-button size="small" type="primary" @click="router.push(`/eam/scada/${v.id}`)">{{ $t('eamScada.run') }}</el-button>
          <el-button size="small" @click="router.push(`/eam/scada/${v.id}/edit`)">{{ $t('eamScada.edit') }}</el-button>
          <el-button size="small" @click="doAct(v, v.share_token ? 'unshare' : 'share')">{{ v.share_token ? $t('eamScada.unshare') : $t('eamScada.share') }}</el-button>
          <el-button size="small" @click="doAct(v, 'copy')">{{ $t('eamScada.copy') }}</el-button>
          <el-popconfirm :title="$t('eamScada.delConfirm')" @confirm="remove(v)"><template #reference><el-button size="small" type="danger" link>{{ $t('eamScada.del') }}</el-button></template></el-popconfirm>
        </div>
      </HmCard>
      <HmEmpty v-if="!busy && !items.length" :title="$t('eamScada.empty')" />
    </div>

    <el-dialog v-model="showNew" :title="$t('eamScada.new')" width="420px">
      <el-form label-width="90px">
        <el-form-item :label="$t('eamScada.name')"><el-input v-model="nf.name" /></el-form-item>
        <el-form-item :label="$t('eamScada.kind')"><el-select v-model="nf.kind" style="width: 100%">
          <el-option v-for="k in ['free', 'scene', 'template']" :key="k" :label="$t(`eamScada.k_${k}`)" :value="k" /></el-select></el-form-item>
        <el-form-item :label="$t('eamScada.size')"><el-input-number v-model="nf.width" :min="400" :max="3840" :step="10" /> × <el-input-number v-model="nf.height" :min="300" :max="2160" :step="10" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="showNew = false">{{ $t('eamScada.cancel') }}</el-button><el-button type="primary" :disabled="!nf.name" @click="create">{{ $t('eamScada.create') }}</el-button></template>
    </el-dialog>

    <!-- big-screen setup: pick equipment and variables, auto-layout a screen, return its link -->
    <el-dialog v-model="showScreen" :title="$t('eamScada.screenCfg')" width="620px" data-test="scada-screen-dlg">
      <el-form label-width="100px">
        <el-form-item :label="$t('eamScada.name')"><el-input v-model="sf.name" /></el-form-item>
        <el-form-item :label="$t('eamScada.equipment')">
          <el-select v-model="sf.equipment" multiple filterable style="width: 100%" @change="loadPoints">
            <el-option v-for="e in eqs" :key="e.id" :label="`${e.code} ${e.name}`" :value="e.id" /></el-select></el-form-item>
        <el-form-item :label="$t('eamScada.points')">
          <el-select v-model="sf.points" multiple filterable allow-create style="width: 100%" :placeholder="$t('eamScada.pointsPh')">
            <el-option v-for="p in pts" :key="p.name" :label="`${p.name} (${p.n}${p.unit ? ' · ' + p.unit : ''})`" :value="p.name" /></el-select></el-form-item>
        <el-form-item :label="$t('eamScada.hours')"><el-input-number v-model="sf.hours" :min="1" :max="168" /></el-form-item>
        <el-form-item :label="$t('eamScada.refresh')"><el-input-number v-model="sf.refresh_s" :min="2" :max="600" /></el-form-item>
        <el-form-item :label="$t('eamScada.shareQ')"><el-switch v-model="sf.share" /></el-form-item>
      </el-form>
      <p class="t3 small">{{ $t('eamScada.screenNote') }}</p>
      <div v-if="made" class="made" data-test="scada-made">
        <div>{{ made.msg }}</div>
        <div><el-button link type="primary" @click="router.push(made.url)">{{ made.url }}</el-button></div>
        <div v-if="made.share_url"><a :href="made.share_url" target="_blank">{{ origin + made.share_url }}</a></div>
      </div>
      <template #footer><el-button @click="showScreen = false">{{ $t('eamScada.close') }}</el-button>
        <el-button type="primary" :disabled="!sf.equipment.length || !sf.points.length" @click="makeScreen">{{ $t('eamScada.generate') }}</el-button></template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { onMounted, reactive, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { ElMessage } from 'element-plus';
import { del, ent, get, post } from '../api';

const route = useRoute(), router = useRouter();
const kind = ref(String(route.query.kind || '')), busy = ref(false), items = ref<any[]>([]);
const showNew = ref(false), showScreen = ref(false), made = ref<any>(null);
const nf = reactive({ name: '', kind: 'free', width: 1600, height: 900 });
const sf = reactive<any>({ name: $t('eamScada.screenDefault'), equipment: [], points: [], hours: 2, refresh_s: 5, share: true });
const eqs = ref<any[]>([]), pts = ref<any[]>([]);
const origin = location.origin;
const lab = (f: string, v: string) => ((ent('scada_view')?.fields || []).find((x: any) => x.name === f)?.enum || {})[v] || v;
async function load() {
  busy.value = true;
  try { items.value = (await get(`/api/e/scada_view?size=200${kind.value ? '&f_kind=' + kind.value : ''}`)).items; } finally { busy.value = false; }
}
async function create() {
  const r = await post('/api/e/scada_view', { ...nf, canvas: { widgets: [] }, status: 'draft' });
  showNew.value = false;
  router.push(`/eam/scada/${r.id}/edit`);
}
async function doAct(v: any, a: string) {
  const r = await post(`/api/e/scada_view/${v.id}/do/${a}`, {});
  if (r.msg) ElMessage.success(r.msg);
  load();
}
async function remove(v: any) { await del(`/api/e/scada_view/${v.id}`); load(); }
async function openScreen() {
  made.value = null; showScreen.value = true;
  if (!eqs.value.length) eqs.value = (await get('/api/e/equipment?size=500')).items;
}
async function loadPoints() {
  const cnt: Record<string, any> = {};
  for (const e of sf.equipment) {
    for (const p of (await get(`/api/e/tag_point?size=500&f_equipment=${e}`)).items) {
      cnt[p.name] = cnt[p.name] || { name: p.name, unit: p.unit, n: 0 };
      cnt[p.name].n++;
    }
  }
  pts.value = Object.values(cnt).sort((a: any, b: any) => b.n - a.n || a.name.localeCompare(b.name));
}
async function makeScreen() {
  made.value = await post('/api/eam/scada/screen', sf);
  load();
}
onMounted(() => { load(); if (route.query.screen) openScreen(); });
</script>

<style scoped>
.cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 12px; }
.vc .vh { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 4px; }
.desc { min-height: 18px; margin: 6px 0; }
.share { display: flex; align-items: center; gap: 4px; margin-bottom: 6px; }
.ops { display: flex; flex-wrap: wrap; gap: 4px; align-items: center; }
.made { padding: 10px 12px; border-radius: 8px; background: var(--hm-surface-2); display: grid; gap: 4px; word-break: break-all; }
</style>
