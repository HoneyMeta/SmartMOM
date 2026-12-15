<template>
  <div class="page" data-test="app-center">
    <HmPageHead :title="$t('appCenter.title')" :sub="$t('appCenter.sub')">
      <el-button @click="router.push('/e/app_category')">{{ $t('appCenter.categories') }}</el-button>
    </HmPageHead>
    <div v-for="(apps, cat) in byCat" :key="cat" class="cat">
      <h3>{{ cat || $t('appCenter.uncategorized') }}</h3>
      <div class="cards">
        <div v-for="a in apps" :key="a.id" class="card" :class="{ off: !a.enabled }" :data-test="'app-' + a.code">
          <div class="h"><el-icon class="ic"><component :is="a.icon || 'Grid'" /></el-icon><b>{{ a.name }}</b><span class="grow" />
            <el-switch v-model="a.enabled" :disabled="a.nav_key === 'system' || !canEdit" size="small" @change="toggle(a)" /></div>
          <div class="small muted">{{ a.description || a.entry }}</div>
          <div class="f"><el-button link type="primary" size="small" :disabled="!a.enabled" @click="router.push(a.entry)">{{ $t('appCenter.open') }}</el-button>
            <span class="small muted">v{{ a.version }}</span></div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// App center: business apps by category; switching an app off hides its menu group for everyone.
import { ElMessage } from 'element-plus';
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get, put } from '../api';
import { can } from '../perm';
import { loadSys } from '../sysadmin';

const router = useRouter();
const items = ref<any[]>([]);
const canEdit = computed(() => can('system.app_def.update'));
const byCat = computed(() => { const m: Record<string, any[]> = {}; for (const a of items.value) (m[a.category] ||= []).push(a); return m; });
async function load() { items.value = (await get('/api/sysadmin/apps')).items; }
async function toggle(a: any) {
  try { await put('/api/sysadmin/apps/' + a.id, { enabled: a.enabled }); ElMessage.success($t('common.saved')); await loadSys(); } catch { a.enabled = !a.enabled; }
}
onMounted(load);
</script>

<style scoped>
.cat h3 { font-size: var(--hm-fs-md); margin: 14px 0 8px; }
.cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 10px; }
.card { border: 1px solid var(--hm-border); border-radius: var(--hm-r-md); padding: 10px 12px; background: var(--hm-surface); display: flex; flex-direction: column; gap: 4px; }
.card.off { opacity: .55; } .h { display: flex; align-items: center; gap: 8px; } .ic { font-size: 18px; color: var(--hm-primary); } .grow { flex: 1; }
.f { display: flex; justify-content: space-between; align-items: center; margin-top: 4px; }
</style>
