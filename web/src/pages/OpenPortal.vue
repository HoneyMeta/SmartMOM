<template>
  <div class="page" data-test="open-portal">
    <HmPageHead :title="$t('openPortal.title')" :sub="$t('openPortal.sub')">
      <el-button :loading="busy" @click="sync">{{ $t('openPortal.sync') }}</el-button>
    </HmPageHead>
    <el-tabs v-model="tab">
      <el-tab-pane :label="$t('openPortal.catalog')" name="cat">
        <HmToolbar>
          <el-segmented v-model="st" :options="[{ label: $t('openPortal.all'), value: '' }, { label: ST.open, value: 'open' }, { label: ST.internal, value: 'internal' }, { label: ST.deprecated, value: 'deprecated' }]" />
          <el-input v-model="q" clearable :placeholder="$t('openPortal.search')" style="width:260px" />
          <span class="small muted">{{ $t('openPortal.count0', [shown.length]) }}</span>
        </HmToolbar>
        <div class="hm-card flush"><table class="hm-table dense" data-test="api-table">
          <thead><tr><th>{{ $t('openPortal.method') }}</th><th>{{ $t('openPortal.path') }}</th><th>{{ $t('openPortal.summary') }}</th><th>{{ $t('openPortal.version') }}</th><th>{{ $t('openPortal.status') }}</th><th /></tr></thead>
          <tbody><tr v-for="a in shown.slice(0, 300)" :key="a.id">
            <td><span class="m" :class="a.method">{{ a.method }}</span></td><td class="hm-mono small">{{ a.path }}</td><td class="small">{{ a.summary }}</td><td>{{ a.version }}</td>
            <td><el-select v-model="a.status" size="small" style="width:110px" @change="setStatus(a)"><el-option v-for="(v, k) in ST" :key="k" :label="v" :value="k" /></el-select>
              <span v-if="a.sunset" class="small muted"> {{ $t('openPortal.sunset0', [a.sunset]) }}</span></td>
            <td><el-button link size="small" type="primary" @click="router.push('/e/open_api?id=' + a.id)">{{ $t('openPortal.edit') }}</el-button>
              <el-button v-if="a.status !== 'internal'" link size="small" @click="debugOf(a)">{{ $t('openPortal.try') }}</el-button></td></tr></tbody></table></div>
      </el-tab-pane>
      <el-tab-pane :label="$t('openPortal.docs')" name="doc">
        <div class="bar"><a class="lnk" href="/api/open/openapi.json" target="_blank">openapi.json</a>
          <el-button size="small" @click="dl('python')">{{ $t('openPortal.sdkPy') }}</el-button><el-button size="small" @click="dl('typescript')">{{ $t('openPortal.sdkTs') }}</el-button></div>
        <HmCard :title="$t('openPortal.auth')"><pre class="code">POST /oauth/token
Content-Type: application/x-www-form-urlencoded

grant_type=client_credentials&amp;client_id=…&amp;client_secret=…

→ { "access_token": "oat_…", "token_type": "Bearer", "expires_in": 7200 }
Authorization: Bearer oat_…</pre></HmCard>
        <HmEmpty v-if="!Object.keys(doc.paths || {}).length" compact :title="$t('openPortal.noOpen')" />
        <div v-for="(ops, p) in doc.paths" :key="p" class="ep">
          <div v-for="(op, m) in ops" :key="m" class="op"><span class="m" :class="String(m).toUpperCase()">{{ String(m).toUpperCase() }}</span> <b class="hm-mono">{{ p }}</b>
            <HmTag v-if="op.deprecated" tone="warn">{{ ST.deprecated }}</HmTag><span class="small muted"> {{ op.summary }}</span>
            <div v-if="(op.parameters || []).length" class="small params">{{ $t('openPortal.params') }}: <span v-for="pa in op.parameters" :key="pa.name" class="hm-mono">{{ pa.name }}<i>({{ pa.in }}{{ pa.required ? ', ' + $t('openPortal.required') : '' }})</i> </span></div></div>
        </div>
      </el-tab-pane>
      <el-tab-pane :label="$t('openPortal.console')" name="dbg">
        <HmCard>
          <el-form label-width="110px">
            <el-form-item :label="$t('openPortal.api')"><el-select v-model="dbg.api" filterable style="width:100%" @change="pickApi"><el-option v-for="a in openApis" :key="a.id" :label="a.method + ' ' + a.path" :value="a.id" /></el-select></el-form-item>
            <el-form-item :label="$t('openPortal.url')"><el-input v-model="dbg.url" class="hm-mono" /></el-form-item>
            <el-form-item :label="$t('openPortal.identity')"><el-radio-group v-model="dbg.as"><el-radio value="me">{{ $t('openPortal.asMe') }}</el-radio><el-radio value="app">{{ $t('openPortal.asApp') }}</el-radio></el-radio-group></el-form-item>
            <template v-if="dbg.as === 'app'"><el-form-item label="client_id"><el-input v-model="dbg.cid" /></el-form-item><el-form-item label="client_secret"><el-input v-model="dbg.sec" show-password /></el-form-item></template>
            <el-form-item v-if="dbg.method !== 'GET'" :label="$t('openPortal.body')"><el-input v-model="dbg.body" type="textarea" :rows="5" class="hm-mono" /></el-form-item>
          </el-form>
          <el-button type="primary" :loading="dbg.busy" data-test="dbg-send" @click="send">{{ $t('openPortal.send') }}</el-button>
          <div v-if="dbg.res" class="res"><HmTag :tone="dbg.res.status < 400 ? 'ok' : 'bad'">{{ dbg.res.status }}</HmTag> <span class="small muted">{{ dbg.res.ms }} ms</span>
            <pre class="code">{{ dbg.res.text }}</pre></div>
        </HmCard>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// API portal: catalog synced from the routes (internal / open / deprecated), OpenAPI document of the open ones, SDK download, debug console.
import { ElMessage } from 'element-plus';
import { computed, onMounted, reactive, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get, post, put, session, tok } from '../api';

const router = useRouter();
const ST: Record<string, string> = { internal: $t('openPortal.internal'), open: $t('openPortal.open'), deprecated: $t('openPortal.deprecated') };
const tab = ref('cat'), items = ref<any[]>([]), q = ref(''), st = ref(''), busy = ref(false), doc = ref<any>({});
const shown = computed(() => items.value.filter((a) => (!st.value || a.status === st.value) && (!q.value || `${a.method} ${a.path} ${a.summary}`.toLowerCase().includes(q.value.toLowerCase()))));
const openApis = computed(() => items.value.filter((a) => a.status !== 'internal'));
const dbg = reactive<any>({ api: null, url: '', method: 'GET', as: 'me', cid: '', sec: '', body: '{}', busy: false, res: null });
async function load() {
  items.value = (await get('/api/e/open_api?size=2000&sort=path')).items;
  doc.value = await get('/api/open/openapi.json');
}
async function sync() { busy.value = true; try { const r = await post('/api/open/catalog/sync', {}); ElMessage.success($t('openPortal.synced0', [r.added])); await load(); } finally { busy.value = false; } }
async function setStatus(a: any) { await put('/api/e/open_api/' + a.id, { status: a.status }); ElMessage.success($t('common.saved')); doc.value = await get('/api/open/openapi.json'); }
function dl(lang: string) { window.open(`/api/open/sdk/${lang}?token=${tok()}`, '_blank'); }
function pickApi(id: number) { const a = items.value.find((x) => x.id === id); if (a) { dbg.method = a.method; dbg.url = a.path.replace('{entity}', 'material'); } }
function debugOf(a: any) { tab.value = 'dbg'; dbg.api = a.id; pickApi(a.id); }
async function send() {
  dbg.busy = true; dbg.res = null;
  try {
    let bearer = session.token;
    if (dbg.as === 'app') {
      const r = await fetch('/oauth/token', { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: new URLSearchParams({ grant_type: 'client_credentials', client_id: dbg.cid, client_secret: dbg.sec }) });
      const d = await r.json(); if (!r.ok) { dbg.res = { status: r.status, ms: 0, text: JSON.stringify(d, null, 1) }; return; }
      bearer = d.access_token;
    }
    const t0 = performance.now();
    const r = await fetch(dbg.url, { method: dbg.method, headers: { Authorization: 'Bearer ' + bearer, 'Content-Type': 'application/json' }, body: dbg.method === 'GET' ? undefined : dbg.body });
    const text = await r.text();
    let pretty = text; try { pretty = JSON.stringify(JSON.parse(text), null, 1); } catch { /* not json */ }
    dbg.res = { status: r.status, ms: Math.round(performance.now() - t0), text: pretty.slice(0, 20000) };
  } finally { dbg.busy = false; }
}
onMounted(load);
</script>

<style scoped>
.flush { padding: 0; overflow: auto; max-height: calc(100vh - 290px); } .bar { display: flex; gap: 10px; align-items: center; margin-bottom: 10px; }
.m { font-family: var(--hm-font-mono); font-size: 11px; padding: 1px 6px; border-radius: 3px; background: var(--hm-surface-3); } .m.GET { background: rgba(21, 163, 74, .12); } .m.POST { background: rgba(37, 99, 235, .12); }
.m.PUT, .m.PATCH { background: rgba(217, 130, 43, .15); } .m.DELETE { background: rgba(220, 38, 38, .12); }
.ep { border-top: 1px solid var(--hm-hairline); padding: 8px 0; } .op { margin: 2px 0; } .params { margin: 2px 0 0 52px; color: var(--hm-text-2); } .params i { color: var(--hm-text-3); font-style: normal; }
.code { background: var(--hm-surface-2); padding: 8px 10px; border-radius: var(--hm-r-sm); font-size: 12px; white-space: pre-wrap; word-break: break-all; max-height: 420px; overflow: auto; }
.res { margin-top: 12px; }
</style>
