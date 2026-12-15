<template>
  <div class="page rag">
    <HmPageHead :title="$t('rag.knowledgeQRag')"
      :sub="$t('rag.uploadManualsStandardsAndWork')">
      <input ref="fileIn" type="file" accept=".pdf,.png,.jpg,.jpeg,.md,.txt" multiple style="display: none" data-test="rag-file" @change="pick" />
      <el-button data-test="rag-sync" :loading="busy.sync" @click="syncKb"><el-icon><Refresh /></el-icon>{{ $t('rag.syncBuiltInKnowledgeBase') }}</el-button>
      <el-button type="primary" data-test="rag-upload" :loading="busy.up" @click="fileIn?.click()"><el-icon><Upload /></el-icon>{{ $t('rag.uploadDocuments') }}</el-button>
    </HmPageHead>

    <!-- Tech stack / service status -->
    <div class="stack" data-test="rag-stack">
      <span class="chip" :class="st.up && st.milvus ? 'ok' : 'bad'"><i class="dot" />{{ st.up ? $t('rag.ragServiceOnline') : $t('rag.ragServiceOffline') }}</span>
      <span class="arrow">PaddleOCR-VL<small>{{ $t('rag.layoutParsing') }}</small></span>
      <span class="sep">→</span>
      <span class="arrow">{{ $t('rag.headerRecursiveSplit') }}<small>450 / 60</small></span>
      <span class="sep">→</span>
      <span class="arrow">bge-m3<small>{{ $t('rag.dense1024DSparse') }}</small></span>
      <span class="sep">→</span>
      <span class="arrow">Milvus 2.5<small>{{ st.vectors ?? 0 }} {{ $t('rag.vectors') }}</small></span>
      <span class="sep">→</span>
      <span class="arrow">{{ $t('rag.rrfFusion') }}<small>k = 60</small></span>
      <span class="sep">→</span>
      <span class="arrow">bge-reranker-v2-m3<small>{{ $t('rag.rerank') }}</small></span>
      <span class="sep">→</span>
      <span class="arrow">LLM<small>{{ $t('rag.answerWithSources') }}</small></span>
    </div>

    <div class="body">
      <!-- Documents and the indexing pipeline -->
      <section class="docs">
        <div class="sh">{{ $t('rag.documents') }} <small>{{ docs.length }}</small></div>
        <div v-if="!docs.length" class="muted small">{{ $t('rag.noDocumentsYetUploadOr') }}</div>
        <div class="dl">
          <div v-for="d in docs" :key="d.id" class="doc" :class="[d.status]" :data-test="'rag-doc-' + d.id" @click="openDoc(d)">
            <div class="dn"><el-icon class="di"><Document /></el-icon><span class="nm" :title="d.name">{{ d.name }}</span>
              <el-tag v-if="d.source === 'mom'" size="small" type="info" effect="plain">{{ $t('rag.mom') }}</el-tag></div>
            <div class="steps">
              <span v-for="(s, i) in STEPS" :key="s.k" class="stp" :class="stepCls(d, i)">{{ s.l }}</span>
            </div>
            <div class="dm">
              <template v-if="d.status === 'failed'"><span class="err">{{ d.error }}</span></template>
              <template v-else>
                <span v-if="d.pages">{{ d.pages }} {{ $t('rag.p') }}</span>
                <span v-if="d.chunks">{{ d.chunks }} {{ $t('rag.chunks') }}</span>
                <span v-if="d.t_ocr && d.source === 'upload'">{{ $t('rag.ocr') }} {{ d.t_ocr }}s</span>
                <span v-if="d.status !== 'done'" class="run"><el-icon class="is-loading"><Loading /></el-icon>{{ stageText(d) }}</span>
              </template>
            </div>
          </div>
        </div>
      </section>

      <!-- Q&A -->
      <section class="qa">
        <div class="msgs" ref="box" data-test="rag-msgs">
          <div v-if="!msgs.length" class="hello">
            <div class="ht">{{ $t('rag.tryAsking') }}</div>
            <button v-for="(x, i) in EXAMPLES" :key="i" class="ex" :data-test="'rag-example-' + i" @click="ask(x)">{{ x }}</button>
          </div>
          <template v-for="(m, i) in msgs" :key="i">
            <div v-if="m.role === 'user'" class="u"><span>{{ m.content }}</span></div>
            <div v-else class="a" :data-test="m.pending ? 'rag-pending' : 'rag-answer'">
              <div v-if="m.pending" class="pend">
                <el-icon class="is-loading"><Loading /></el-icon>
                <span>{{ $t('rag.searchingKnowledgeBaseAndWriting') }}</span>
                <span class="ph">{{ $t('rag.embedDenseSparseRecallRrf') }}</span>
              </div>
              <template v-else>
                <div class="ans md" v-html="render(m.content)" @click="citeClick($event, m)" />
                <div v-if="m.hits?.length" class="src" data-test="rag-sources">
                  <div class="sh2">{{ $t('rag.sources') }}</div>
                  <div v-for="(h, k) in m.hits" :key="k" class="hit" :class="{ on: m.hl === k + 1 }" :data-test="'rag-src-' + (k + 1)">
                    <div class="hh"><b class="n">{{ k + 1 }}</b><span class="dname">{{ h.doc_name }}</span><span class="pg" v-if="h.page">{{ $t('rag.pageN', [h.page]) }}</span>
                      <span class="sc" v-if="h.rerank !== undefined">{{ $t('rag.relevance') }} {{ (h.rerank * 100).toFixed(1) }}%</span></div>
                    <div class="sec" v-if="h.section">{{ h.section }}</div>
                    <div class="tx">{{ plain(h.text) }}</div>
                  </div>
                </div>
                <div class="trace">
                  <button class="tg" data-test="rag-trace" @click="m.showTrace = !m.showTrace">
                    <el-icon><component :is="m.showTrace ? 'ArrowDown' : 'ArrowRight'" /></el-icon>{{ $t('rag.howItWasRetrieved') }}
                    <span class="tm">{{ timing(m) }}</span>
                  </button>
                  <div v-if="m.showTrace" class="tb" data-test="rag-trace-body">
                    <div class="qt"><span class="lab">{{ $t('rag.sparseWeights') }}</span>
                      <span v-for="(t, k) in m.query_terms || []" :key="k" class="term" :style="{ opacity: 0.45 + Math.min(0.55, t[1] * 1.6) }">{{ t[0] }} <small>{{ t[1] }}</small></span></div>
                    <table class="tt">
                      <tr><th>#</th><th>{{ $t('rag.chunk') }}</th><th>{{ $t('rag.dense') }}</th><th>{{ $t('rag.sparse') }}</th><th>{{ $t('rag.rrfRank') }}</th><th>{{ $t('rag.rerank2') }}</th></tr>
                      <tr v-for="(h, k) in m.hits" :key="k">
                        <td>{{ k + 1 }}</td><td class="cl">{{ h.doc_name }} · {{ plain(h.text).slice(0, 26) }}…</td>
                        <td>{{ h.dense ? `#${h.dense[0]} (${h.dense[1]})` : '—' }}</td>
                        <td>{{ h.sparse ? `#${h.sparse[0]} (${h.sparse[1]})` : '—' }}</td>
                        <td>#{{ h.rrf_rank }}</td><td><b>{{ h.rerank !== undefined ? h.rerank.toFixed(3) : '—' }}</b></td>
                      </tr>
                    </table>
                    <div class="muted small">{{ $t('rag.nCandidatesRecalledTopN', [m.recall, m.hits.length, m.model || '']) }}</div>
                  </div>
                </div>
              </template>
            </div>
          </template>
        </div>
        <div class="inp">
          <el-input v-model="q" type="textarea" :autosize="{ minRows: 1, maxRows: 4 }" resize="none" data-test="rag-q"
            :placeholder="$t('rag.askAboutYourDocumentsE')" @keydown.enter.exact.prevent="ask()" />
          <el-button type="primary" data-test="rag-ask" :loading="busy.ask" @click="ask()">{{ $t('rag.ask') }}</el-button>
          <el-button v-if="msgs.length" text data-test="rag-clear" @click="msgs = []">{{ $t('rag.clear') }}</el-button>
        </div>
      </section>
    </div>

    <el-drawer v-model="dv.open" :title="dv.doc?.name" size="46%" data-test="rag-drawer">
      <el-tabs v-model="dv.tab">
        <el-tab-pane :label="$t('rag.chunksN', [dv.chunks.length])" name="chunks">
          <div v-for="(c, i) in dv.chunks" :key="c.id" class="ck">
            <div class="ckh"><b>#{{ i + 1 }}</b><span v-if="c.page">{{ $t('rag.pageN', [c.page]) }}</span><span class="muted">{{ c.section }}</span><span class="muted">{{ plain(c.text).length }} {{ $t('rag.chars') }}</span></div>
            <div class="tx">{{ plain(c.text) }}</div>
          </div>
        </el-tab-pane>
        <el-tab-pane :label="$t('rag.parsedMarkdown')" name="md"><pre class="mdraw">{{ dv.md }}</pre></el-tab-pane>
      </el-tabs>
      <template #footer>
        <el-button v-if="dv.doc?.source === 'upload'" @click="reindex(dv.doc)">{{ $t('rag.reParse') }}</el-button>
        <el-popconfirm :title="$t('rag.removeThisDocument')" @confirm="remove(dv.doc)"><template #reference><el-button type="danger" plain>{{ $t('rag.delete') }}</el-button></template></el-popconfirm>
      </template>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { ElMessage } from 'element-plus';
import { nextTick, onMounted, onUnmounted, reactive, ref } from 'vue';
import { del, get, post } from '../api';
import { $t } from '../i18n';
import { md } from '../md';

const STEPS = [{ k: 'upload', l: $t('rag.upload') }, { k: 'ocr', l: $t('rag.ocr2') }, { k: 'chunk', l: $t('rag.split') },
  { k: 'embed', l: $t('rag.embed') }, { k: 'index', l: $t('rag.index') }];
const ORDER = ['upload', 'ocr', 'chunk', 'embed', 'index', 'done'];
const EXAMPLES = [$t('rag.example1'), $t('rag.example2'), $t('rag.example3'), $t('rag.example4')];

const st = ref<any>({}), docs = ref<any[]>([]), msgs = ref<any[]>([]), q = ref('');
const busy = reactive({ up: false, ask: false, sync: false });
const fileIn = ref<HTMLInputElement>(), box = ref<HTMLElement>();
const dv = reactive<any>({ open: false, doc: null, chunks: [], md: '', tab: 'chunks' });
let timer: any = null;

const plain = (s: string) => (s || '').replace(/<\/t[dh]>\s*<t[dh][^>]*>/g, ' | ').replace(/<\/tr>/g, '\n').replace(/<[^>]+>/g, '')
  .replace(/\$\s*\\pm\s*\$/g, '±').replace(/\$([^$]{1,40})\$/g, (_, x) => x.replace(/\\pm/g, '±').replace(/\\leq/g, '≤').replace(/\\geq/g, '≥').replace(/\\%/g, '%').replace(/[{}\\]/g, ''))
  .replace(/^#+\s*/gm, '').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&amp;/g, '&').replace(/\n{2,}/g, '\n').trim();
const render = (s: string) => md(s || '').replace(/\[(\d{1,2})\]/g, '<sup class="cite" data-n="$1">$1</sup>');
function stepCls(d: any, i: number) {
  if (i === 1 && (d.source === 'mom' || /\.(md|txt)$/i.test(d.name || ''))) return 'skip';
  const cur = ORDER.indexOf(d.stage || 'upload');
  if (d.status === 'done') return 'done';
  if (d.status === 'failed') return i <= cur ? (i === cur ? 'fail' : 'done') : '';
  return i < cur ? 'done' : i === cur ? 'now' : '';
}
const stageText = (d: any) => ({ upload: $t('rag.queued'), ocr: $t('rag.paddleocrParsing'), chunk: $t('rag.splitting'),
  embed: $t('rag.embedding'), index: $t('rag.indexing') } as any)[d.stage] || '';
const timing = (m: any) => {
  const t = m.timing || {};
  return [t.embed_ms !== undefined && `${$t('rag.embed2')} ${t.embed_ms}ms`, t.hybrid_ms !== undefined && `${$t('rag.hybrid')} ${t.hybrid_ms}ms`,
    t.rerank_ms !== undefined && `${$t('rag.rerank')} ${t.rerank_ms}ms`, t.llm_ms !== undefined && `${$t('rag.llm')} ${(t.llm_ms / 1000).toFixed(1)}s`].filter(Boolean).join(' · ');
};

async function loadStatus() { st.value = await get('/api/rag/status', true).catch(() => ({ up: false })); }
async function loadDocs() {
  try { docs.value = (await get('/api/rag/docs', true)).items.sort((a: any, b: any) => (a.source === 'upload' ? 0 : 1) - (b.source === 'upload' ? 0 : 1) || b.id - a.id); } catch { docs.value = []; }
  const running = docs.value.some((d) => d.status !== 'done' && d.status !== 'failed');
  clearTimeout(timer);
  timer = setTimeout(async () => { await loadDocs(); if (!running) loadStatus(); }, running ? 2000 : 15000);
  if (running) loadStatus();
}
const b64 = (f: File) => new Promise<string>((ok, bad) => { const r = new FileReader(); r.onload = () => ok(String(r.result)); r.onerror = bad; r.readAsDataURL(f); });
async function pick(e: Event) {
  const files = Array.from((e.target as HTMLInputElement).files || []);
  if (!files.length) return;
  busy.up = true;
  try {
    for (const f of files) await post('/api/rag/upload', { name: f.name, data: await b64(f) });
    ElMessage.success($t('rag.nUploadedIndexing', [files.length]));
    await loadDocs();
  } finally { busy.up = false; (e.target as HTMLInputElement).value = ''; }
}
async function syncKb() {
  busy.sync = true;
  try { const r = await post('/api/rag/sync_kb', {}); ElMessage.success($t('rag.nDocumentsSynced', [r.synced])); await loadDocs(); } finally { busy.sync = false; }
}
async function ask(text?: string) {
  const qq = (text ?? q.value).trim();
  if (!qq || busy.ask) return;
  q.value = '';
  const history = msgs.value.filter((m) => !m.pending).map((m) => ({ role: m.role, content: m.content }));
  msgs.value.push({ role: 'user', content: qq });
  const a = reactive<any>({ role: 'assistant', pending: true, content: '' });
  msgs.value.push(a);
  busy.ask = true; scroll();
  try {
    const r = await post('/api/rag/ask', { q: qq, history });
    Object.assign(a, { pending: false, content: r.answer, hits: r.hits, timing: r.timing, query_terms: r.query_terms, recall: r.recall, model: r.model, showTrace: false, hl: 0 });
  } catch (e: any) {
    Object.assign(a, { pending: false, content: $t('rag.error') + (e?.message || e) });
  } finally { busy.ask = false; scroll(); }
}
function citeClick(e: MouseEvent, m: any) {
  const n = Number((e.target as HTMLElement)?.dataset?.n);
  if (!n) return;
  m.hl = n;
  nextTick(() => box.value?.querySelector(`.a .hit.on`)?.scrollIntoView({ behavior: 'smooth', block: 'nearest' }));
}
function scroll() { nextTick(() => box.value && (box.value.scrollTop = box.value.scrollHeight)); }
async function openDoc(d: any) {
  Object.assign(dv, { open: true, doc: d, chunks: [], md: '', tab: 'chunks' });
  const [c, m] = await Promise.all([get(`/api/rag/docs/${d.id}/chunks`, true).catch(() => ({ items: [] })), get(`/api/rag/docs/${d.id}`, true).catch(() => ({}))]);
  dv.chunks = c.items || []; dv.md = m.markdown || '';
}
async function reindex(d: any) { await post(`/api/rag/docs/${d.id}/reindex`, {}); dv.open = false; loadDocs(); }
async function remove(d: any) { await del(`/api/rag/docs/${d.id}`); dv.open = false; ElMessage.success($t('rag.deleted')); loadDocs(); loadStatus(); }

onMounted(() => { loadStatus(); loadDocs(); });
onUnmounted(() => clearTimeout(timer));
</script>

<style scoped>
.stack { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin: 4px 0 12px; padding: 10px 12px; background: var(--hm-surface); border: 1px solid var(--hm-border); border-radius: var(--hm-r-lg); }
.chip { display: inline-flex; align-items: center; gap: 6px; padding: 3px 10px; border-radius: 99px; font-size: var(--hm-fs-xs); font-weight: 600; margin-right: 6px; }
.chip.ok { background: #e7f6ec; color: #1d7a3e; } .chip.bad { background: #fdecec; color: #b3261e; }
.chip .dot { width: 8px; height: 8px; border-radius: 50%; background: currentColor; display: inline-block; }
.arrow { display: inline-flex; flex-direction: column; padding: 4px 10px; border-radius: var(--hm-r-md); background: var(--hm-primary-soft); color: var(--hm-text); font-size: var(--hm-fs-xs); font-weight: 600; line-height: 1.25; }
.arrow small { font-weight: 400; color: var(--hm-text-3); font-size: 11px; }
.sep { color: var(--hm-text-3); }
.body { display: grid; grid-template-columns: 360px minmax(0, 1fr); gap: var(--hm-gap); align-items: stretch; height: calc(100vh - 292px); min-height: 480px; }
@media (max-width: 1000px) { .body { grid-template-columns: 1fr; height: auto; } }
.docs, .qa { background: var(--hm-surface); border: 1px solid var(--hm-border); border-radius: var(--hm-r-lg); padding: 12px; min-height: 0; display: flex; flex-direction: column; }
.sh { font-weight: 700; margin-bottom: 8px; } .sh small { color: var(--hm-text-3); font-weight: 400; margin-left: 4px; }
.dl { overflow: auto; display: flex; flex-direction: column; gap: 8px; min-height: 0; }
.doc { border: 1px solid var(--hm-border); border-radius: var(--hm-r-md); padding: 9px 10px; cursor: pointer; transition: border-color .15s; }
.doc:hover { border-color: var(--hm-primary); } .doc.failed { border-color: #e8a0a0; }
.dn { display: flex; align-items: center; gap: 6px; font-weight: 600; font-size: var(--hm-fs-sm); }
.dn .nm { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 1; } .di { color: var(--hm-primary); flex: none; }
.steps { display: flex; gap: 3px; margin: 7px 0 5px; }
.stp { flex: 1; text-align: center; font-size: 11px; padding: 2px 0; border-radius: 4px; background: var(--hm-bg, #f2f3f5); color: var(--hm-text-3); }
.stp.done { background: #e7f6ec; color: #1d7a3e; } .stp.now { background: var(--hm-primary); color: #fff; animation: pulse 1.2s infinite; } .stp.fail { background: #fdecec; color: #b3261e; } .stp.skip { background: transparent; color: var(--hm-text-3); text-decoration: line-through; opacity: .6; }
@keyframes pulse { 50% { opacity: .55; } }
.dm { display: flex; flex-wrap: wrap; gap: 10px; font-size: var(--hm-fs-2xs); color: var(--hm-text-3); } .dm .run { color: var(--hm-primary); display: inline-flex; gap: 4px; align-items: center; } .err { color: #b3261e; }
.qa { padding: 0; }
.msgs { flex: 1; overflow: auto; padding: 14px 16px; min-height: 0; }
.hello .ht { color: var(--hm-text-3); margin-bottom: 8px; }
.ex { display: block; text-align: left; margin: 0 0 8px; padding: 9px 12px; border-radius: var(--hm-r-md); border: 1px dashed var(--hm-primary-soft-2, #d9c19a); background: var(--hm-primary-soft); cursor: pointer; font: inherit; color: var(--hm-text); }
.ex:hover { border-style: solid; }
.u { display: flex; justify-content: flex-end; margin: 6px 0 10px; } .u span { background: var(--hm-primary); color: #fff; padding: 8px 12px; border-radius: 12px 12px 2px 12px; max-width: 80%; }
.a { margin: 4px 0 18px; }
.pend { display: flex; align-items: center; gap: 8px; color: var(--hm-text-2); flex-wrap: wrap; } .pend .ph { color: var(--hm-text-3); font-size: var(--hm-fs-2xs); width: 100%; padding-left: 22px; }
.ans { line-height: 1.75; font-size: var(--hm-fs-sm); }
.ans :deep(.cite) { display: inline-block; min-width: 16px; padding: 0 4px; margin: 0 1px; border-radius: 8px; background: var(--hm-primary); color: #fff; font-size: 10px; line-height: 15px; text-align: center; cursor: pointer; vertical-align: super; }
.ans :deep(p) { margin: 4px 0; } .ans :deep(ol), .ans :deep(ul) { margin: 4px 0; padding-left: 22px; }
.src { margin-top: 10px; display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 8px; }
.sh2 { grid-column: 1 / -1; font-size: var(--hm-fs-xs); color: var(--hm-text-3); font-weight: 600; }
.hit { border: 1px solid var(--hm-border); border-radius: var(--hm-r-md); padding: 8px 10px; font-size: var(--hm-fs-2xs); background: var(--hm-surface); transition: box-shadow .2s, border-color .2s; }
.hit.on { border-color: var(--hm-primary); box-shadow: 0 0 0 3px var(--hm-primary-soft); }
.hh { display: flex; align-items: center; gap: 6px; } .hh .n { background: var(--hm-primary); color: #fff; border-radius: 8px; padding: 0 6px; font-size: 10px; }
.hh .dname { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 1; font-size: var(--hm-fs-xs); }
.hh .pg { color: var(--hm-text-3); } .hh .sc { color: #1d7a3e; font-weight: 600; white-space: nowrap; }
.hit .sec { color: var(--hm-text-3); margin: 3px 0; } .hit .tx { color: var(--hm-text-2); white-space: pre-wrap; max-height: 92px; overflow: hidden; line-height: 1.55; }
.trace { margin-top: 8px; }
.tg { border: none; background: none; cursor: pointer; color: var(--hm-text-2); font: inherit; font-size: var(--hm-fs-xs); display: inline-flex; align-items: center; gap: 4px; padding: 2px 0; }
.tg .tm { color: var(--hm-text-3); margin-left: 8px; }
.tb { margin-top: 6px; padding: 10px; border-radius: var(--hm-r-md); background: var(--hm-bg, #f7f7f8); font-size: var(--hm-fs-2xs); }
.qt { display: flex; flex-wrap: wrap; gap: 5px; align-items: center; margin-bottom: 8px; } .qt .lab { color: var(--hm-text-3); margin-right: 4px; }
.term { background: var(--hm-primary); color: #fff; border-radius: 4px; padding: 1px 6px; } .term small { opacity: .8; }
.tt { width: 100%; border-collapse: collapse; margin-bottom: 6px; } .tt th, .tt td { border-bottom: 1px solid var(--hm-border); padding: 4px 6px; text-align: left; white-space: nowrap; }
.tt td.cl { white-space: nowrap; max-width: 320px; overflow: hidden; text-overflow: ellipsis; }
.inp { display: flex; gap: 8px; align-items: flex-end; padding: 10px 12px; border-top: 1px solid var(--hm-border); }
.ck { border-bottom: 1px solid var(--hm-border); padding: 8px 0; } .ckh { display: flex; gap: 10px; font-size: var(--hm-fs-2xs); margin-bottom: 3px; }
.ck .tx { white-space: pre-wrap; font-size: var(--hm-fs-xs); line-height: 1.6; color: var(--hm-text-2); }
.mdraw { white-space: pre-wrap; font-size: 12px; line-height: 1.6; }
.muted { color: var(--hm-text-3); } .small { font-size: var(--hm-fs-2xs); }
</style>
