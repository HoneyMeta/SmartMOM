"""SmartMOM 知识库 RAG 服务（独立进程，跑在有 GPU 的机器上，MOM 通过 HTTP 调用）。

流水线：文档上传 → PaddleOCR-VL 版面解析（PDF/扫描件/图片 → Markdown）→ 按标题 + 递归字符切分
      → bge-m3 同时出稠密向量和稀疏（词权重）向量 → 写入 Milvus（HNSW + SPARSE_INVERTED_INDEX）
检索：稠密 ANN + 稀疏检索两路召回 → RRFRanker 融合 → bge-reranker-v2-m3 交叉编码器重排 → Top-K
生成：LangChain ChatOpenAI（OpenAI 兼容网关）+ 提示词模板，要求只依据资料作答并用 [n] 标注出处。

配置：config/rag.local.json（不入库）或环境变量 RAG_*；大模型配置复用 MOM 的 config/llm.local.json。
启动：pip install -r rag/requirements.txt，然后 python rag/server.py   （默认 127.0.0.1:8960；说明见 docs/ai.md）
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import sqlite3
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import httpx
from fastapi import Body, FastAPI, HTTPException

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
log = logging.getLogger('rag')
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')


def _load_json(p):
    try:
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


CFG = {
    'paddle_url': 'https://paddleocr.aistudio-app.com/api/v2/ocr/jobs',
    'paddle_model': 'PaddleOCR-VL-1.5',
    'paddle_token': '',
    'milvus_uri': 'http://127.0.0.1:19530',
    'collection': 'mom_kb_chunks',
    'embed_model': 'BAAI/bge-m3',
    'rerank_model': 'BAAI/bge-reranker-v2-m3',          # Hugging Face 名称或本地目录；留空 = 不重排
    'data_dir': os.path.join(ROOT, 'data', 'rag'),
    'chunk_size': 450, 'chunk_overlap': 60,
    'recall_k': 20, 'top_k': 5,
    'port': 8960,
    'llm_config': os.path.join(ROOT, 'config', 'llm.local.json'),
}
CFG.update(_load_json(os.path.join(ROOT, 'config', 'rag.local.json')))
for k in list(CFG):
    v = os.environ.get('RAG_' + k.upper())
    if v:
        CFG[k] = type(CFG[k])(v) if isinstance(CFG[k], int) else v
os.makedirs(os.path.join(CFG['data_dir'], 'files'), exist_ok=True)
os.makedirs(os.path.join(CFG['data_dir'], 'md'), exist_ok=True)


def llm_cfg():
    c = _load_json(CFG['llm_config'])
    for k in ('base_url', 'api_key', 'model'):
        v = os.environ.get('MOM_LLM_' + k.upper())
        if v:
            c[k] = v
    return c


# ---------------------------------------------------------------- 文档元数据（SQLite）
DB = os.path.join(CFG['data_dir'], 'rag.db')
_dblock = threading.Lock()


def q(sql, args=(), one=False):
    with _dblock:
        con = sqlite3.connect(DB)
        con.row_factory = sqlite3.Row
        try:
            cur = con.execute(sql, args)
            con.commit()
            rows = [dict(r) for r in cur.fetchall()]
            return (rows[0] if rows else None) if one else (rows if cur.description else cur.lastrowid)
        finally:
            con.close()


q('''create table if not exists doc (id integer primary key autoincrement, name text, kind text, source text, size integer,
     status text, stage text, pages integer default 0, chunks integer default 0, chars integer default 0, error text,
     t_ocr real, t_embed real, created text, updated text, ext_key text)''')
STAGES = ['upload', 'ocr', 'chunk', 'embed', 'index', 'done']


def now():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def set_doc(i, **kw):
    kw['updated'] = now()
    q('update doc set ' + ','.join(f'{k}=?' for k in kw) + ' where id=?', (*kw.values(), i))


# ---------------------------------------------------------------- 模型（GPU，懒加载）
def has_reranker():
    """配了重排模型：本地目录要有权重文件，Hugging Face 名称首次使用时自动下载。"""
    m = CFG['rerank_model']
    return bool(m) and (os.path.exists(os.path.join(m, 'model.safetensors')) or not os.path.isabs(m))


_models = {}
_mlock = threading.Lock()


def embedder():
    with _mlock:
        if 'emb' not in _models:
            from FlagEmbedding import BGEM3FlagModel
            t = time.time()
            _models['emb'] = BGEM3FlagModel(CFG['embed_model'], use_fp16=True, devices=['cuda:0'])
            log.info('bge-m3 loaded in %.1fs', time.time() - t)
        return _models['emb']


def reranker():
    with _mlock:
        if 'rr' not in _models:
            if not has_reranker():
                _models['rr'] = None
            else:
                from FlagEmbedding import FlagReranker
                t = time.time()
                _models['rr'] = FlagReranker(CFG['rerank_model'], use_fp16=True, devices=['cuda:0'])
                log.info('bge-reranker-v2-m3 loaded in %.1fs', time.time() - t)
        return _models['rr']


def embed(texts, batch=16):
    out = embedder().encode(texts, batch_size=batch, max_length=1024, return_dense=True, return_sparse=True, return_colbert_vecs=False)
    dense = [v.tolist() for v in out['dense_vecs']]
    sparse = [{int(k): float(w) for k, w in lw.items() if float(w) > 0} or {0: 1e-6} for lw in out['lexical_weights']]
    return dense, sparse


# ---------------------------------------------------------------- Milvus
_mc = None


def milvus():
    global _mc
    if _mc is None:
        from pymilvus import DataType, MilvusClient
        c = MilvusClient(uri=CFG['milvus_uri'])
        name = CFG['collection']
        if not c.has_collection(name):
            s = MilvusClient.create_schema(auto_id=True, enable_dynamic_field=False)
            s.add_field('id', DataType.INT64, is_primary=True)
            s.add_field('doc_id', DataType.INT64)
            s.add_field('doc_name', DataType.VARCHAR, max_length=512)
            s.add_field('page', DataType.INT64)
            s.add_field('section', DataType.VARCHAR, max_length=1024)
            s.add_field('text', DataType.VARCHAR, max_length=8192)
            s.add_field('dense', DataType.FLOAT_VECTOR, dim=1024)
            s.add_field('sparse', DataType.SPARSE_FLOAT_VECTOR)
            ix = c.prepare_index_params()
            ix.add_index('dense', index_type='HNSW', metric_type='COSINE', params={'M': 16, 'efConstruction': 200})
            ix.add_index('sparse', index_type='SPARSE_INVERTED_INDEX', metric_type='IP', params={'drop_ratio_build': 0.2})
            ix.add_index('doc_id', index_type='STL_SORT')
            c.create_collection(name, schema=s, index_params=ix)
            log.info('created collection %s', name)
        c.load_collection(name)
        _mc = c
    return _mc


# ---------------------------------------------------------------- 解析：PaddleOCR-VL 异步任务
def paddle_ocr(path, name):
    """提交版面解析任务 → 轮询 → 下载 JSONL，每行一页（或一批），取 layoutParsingResults[].markdown.text。返回 [(页码, markdown)]。"""
    tok = CFG['paddle_token']
    if not tok:
        raise RuntimeError('未配置 PaddleOCR token（config/rag.local.json 的 paddle_token）')
    h = {'Authorization': 'bearer ' + tok}
    with httpx.Client(timeout=120) as cl:
        with open(path, 'rb') as f:
            r = cl.post(CFG['paddle_url'], headers=h, files={'file': (name, f)},
                        data={'model': CFG['paddle_model'], 'optionalPayload': json.dumps({'useDocOrientationClassify': False, 'useDocUnwarping': False, 'useChartRecognition': True})})
        r.raise_for_status()
        job = (r.json().get('data') or {}).get('jobId')
        if not job:
            raise RuntimeError('PaddleOCR 没有返回 jobId：' + r.text[:200])
        t0 = time.time()
        while True:
            s = cl.get(CFG['paddle_url'] + '/' + job, headers=h).json().get('data') or {}
            if s.get('state') == 'done':
                url = s.get('jsonUrl') or (s.get('resultUrl') or {}).get('jsonUrl')
                break
            if s.get('state') == 'failed':
                raise RuntimeError('PaddleOCR 解析失败：' + str(s.get('errorMsg')))
            if time.time() - t0 > 600:
                raise RuntimeError('PaddleOCR 超时')
            time.sleep(2)
        txt = cl.get(url).text
    pages, n = [], 0
    for line in txt.splitlines():
        if not line.strip():
            continue
        j = json.loads(line)
        for lr in ((j.get('result') or {}).get('layoutParsingResults') or []):
            n += 1
            md = ((lr.get('markdown') or {}).get('text') or '').strip()
            if md:
                pages.append((n, md))
    return pages


def clean_md(md):
    md = re.sub(r'<img[^>]*>', '', md)
    md = re.sub(r'<div[^>]*>|</div>', '', md)
    return re.sub(r'\n{3,}', '\n\n', md).strip()


# ---------------------------------------------------------------- 切分
def split(pages):
    """先按 Markdown 标题切成小节（保留标题路径作上下文），再按中文标点递归切到 chunk_size。表格整块保留。"""
    from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter
    hs = MarkdownHeaderTextSplitter([('#', 'h1'), ('##', 'h2'), ('###', 'h3')], strip_headers=False)
    rs = RecursiveCharacterTextSplitter(chunk_size=CFG['chunk_size'], chunk_overlap=CFG['chunk_overlap'],
                                        separators=['\n\n', '\n', '。', '；', '！', '？', '，', ' ', ''], keep_separator='end')
    out, last_sec = [], ''
    for page, md in pages:
        for d in hs.split_text(clean_md(md)):
            sec = ' > '.join(v for k, v in sorted(d.metadata.items())) or last_sec
            last_sec = sec
            body = d.page_content.strip()
            parts = [body] if ('<table' in body and len(body) < 4000) else rs.split_text(body)
            for p in parts:
                p = p.strip()
                if len(p) >= 8:
                    out.append({'page': page, 'section': sec[:1000], 'text': p[:8000]})
    return out


# ---------------------------------------------------------------- 入库流水线（后台线程）
POOL = ThreadPoolExecutor(max_workers=2)


def ingest(doc_id, path=None, name='', text=None):
    try:
        t0 = time.time()
        if text is not None:
            pages = [(1, text)]
        elif name.lower().endswith(('.md', '.txt')):
            with open(path, encoding='utf-8', errors='ignore') as f:
                pages = [(1, f.read())]
        else:
            set_doc(doc_id, status='running', stage='ocr')
            pages = paddle_ocr(path, name)
        md_all = '\n\n'.join(f'<!-- page {p} -->\n{m}' for p, m in pages)
        with open(os.path.join(CFG['data_dir'], 'md', f'{doc_id}.md'), 'w', encoding='utf-8') as f:
            f.write(md_all)
        t_ocr = time.time() - t0
        set_doc(doc_id, status='running', stage='chunk', pages=len(pages), chars=len(md_all), t_ocr=round(t_ocr, 1))
        chunks = split(pages)
        if not chunks:
            raise RuntimeError('没有解析出文字')
        set_doc(doc_id, stage='embed', chunks=len(chunks))
        t1 = time.time()
        dense, sparse = embed([(c['section'] + '\n' + c['text']) if c['section'] else c['text'] for c in chunks])
        set_doc(doc_id, stage='index')
        mc = milvus()
        mc.delete(CFG['collection'], filter=f'doc_id == {doc_id}')
        d = q('select name from doc where id=?', (doc_id,), one=True)
        rows = [{'doc_id': doc_id, 'doc_name': d['name'][:500], 'page': c['page'], 'section': c['section'], 'text': c['text'], 'dense': dv, 'sparse': sv}
                for c, dv, sv in zip(chunks, dense, sparse)]
        for i in range(0, len(rows), 128):
            mc.insert(CFG['collection'], rows[i:i + 128])
        mc.flush(CFG['collection'])
        set_doc(doc_id, status='done', stage='done', t_embed=round(time.time() - t1, 1), error=None)
        log.info('doc %s indexed: %d pages, %d chunks', doc_id, len(pages), len(chunks))
    except Exception as e:
        log.error('ingest %s failed: %s', doc_id, traceback.format_exc())
        set_doc(doc_id, status='failed', error=str(e)[:500])


# ---------------------------------------------------------------- 检索
def search(query, k=None, debug=False, doc_ids=None):
    from pymilvus import AnnSearchRequest, RRFRanker
    k = k or CFG['top_k']
    R = CFG['recall_k']
    t = {}
    t0 = time.time()
    dv, sv = embed([query])
    t['embed_ms'] = round((time.time() - t0) * 1000)
    mc = milvus()
    flt = f'doc_id in {list(doc_ids)}' if doc_ids else ''
    fields = ['doc_id', 'doc_name', 'page', 'section', 'text']
    t0 = time.time()
    reqs = [AnnSearchRequest(data=dv, anns_field='dense', param={'metric_type': 'COSINE', 'params': {'ef': 64}}, limit=R, expr=flt or None),
            AnnSearchRequest(data=[sv[0]], anns_field='sparse', param={'metric_type': 'IP', 'params': {'drop_ratio_search': 0.2}}, limit=R, expr=flt or None)]
    fused = mc.hybrid_search(CFG['collection'], reqs, ranker=RRFRanker(60), limit=R, output_fields=fields)[0]
    t['hybrid_ms'] = round((time.time() - t0) * 1000)
    dbg = {}
    if debug:      # 两路各自的召回（只为展示检索过程）
        dd = mc.search(CFG['collection'], data=dv, anns_field='dense', search_params={'metric_type': 'COSINE', 'params': {'ef': 64}}, limit=R, filter=flt, output_fields=['doc_name', 'page'])[0]
        ss = mc.search(CFG['collection'], data=[sv[0]], anns_field='sparse', search_params={'metric_type': 'IP'}, limit=R, filter=flt, output_fields=['doc_name', 'page'])[0]
        dbg['dense_rank'] = {h['id']: (i + 1, round(h['distance'], 4)) for i, h in enumerate(dd)}
        dbg['sparse_rank'] = {h['id']: (i + 1, round(h['distance'], 4)) for i, h in enumerate(ss)}
        tok = embedder().tokenizer
        dbg['query_terms'] = sorted(((tok.decode([int(i)]).strip(), round(w, 3)) for i, w in sv[0].items()), key=lambda x: -x[1])[:12]
    hits = []
    for i, h in enumerate(fused):
        e = h['entity']
        hits.append({'id': h['id'], 'doc_id': e['doc_id'], 'doc_name': e['doc_name'], 'page': e['page'], 'section': e['section'], 'text': e['text'],
                     'rrf': round(h['distance'], 5), 'rrf_rank': i + 1,
                     'dense': dbg.get('dense_rank', {}).get(h['id']), 'sparse': dbg.get('sparse_rank', {}).get(h['id'])})
    rr = reranker()
    if rr and hits:
        t0 = time.time()
        sc = rr.compute_score([[query, x['section'] + '\n' + x['text']] for x in hits], normalize=True, batch_size=32, max_length=1024)
        sc = sc if isinstance(sc, list) else [sc]
        for x, s in zip(hits, sc):
            x['rerank'] = round(float(s), 4)
        hits.sort(key=lambda x: -x['rerank'])
        t['rerank_ms'] = round((time.time() - t0) * 1000)
    res = {'hits': hits[:k], 'timing': t, 'recall': len(hits), 'reranked': bool(rr)}
    if debug:
        res['query_terms'] = dbg['query_terms']
    return res


PROMPT_SYS = ('你是制造企业的知识库助手。只依据给出的【资料】回答问题；每个关键结论后用 [编号] 标注出处，编号对应资料编号；'
              '资料里没有的内容直接说"知识库中没有找到相关依据"，不要编造。回答条理清晰，步骤用编号列表，数值和标准要原样引用。')


def answer(query, k=None, history=None):
    from langchain_core.messages import AIMessage, HumanMessage
    from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
    from langchain_openai import ChatOpenAI
    r = search(query, k=k, debug=True)
    hits = r['hits']
    ctx = '\n\n'.join(f'[{i + 1}]《{h["doc_name"]}》第{h["page"]}页 {h["section"]}\n{h["text"]}' for i, h in enumerate(hits))
    c = llm_cfg()
    if not (c.get('base_url') and c.get('api_key') and c.get('model')):
        r['answer'] = '（未配置大模型，只返回检索结果）'
        return r
    llm = ChatOpenAI(base_url=c['base_url'], api_key=c['api_key'], model=c['model'], temperature=0.1, timeout=120, max_retries=2)
    prompt = ChatPromptTemplate.from_messages([('system', PROMPT_SYS), MessagesPlaceholder('history'),
                                               ('human', '【资料】\n{context}\n\n【问题】{question}')])
    hist = []
    for m in (history or [])[-6:]:
        hist.append(HumanMessage(m['content']) if m.get('role') == 'user' else AIMessage(m['content']))
    t0 = time.time()
    out = (prompt | llm).invoke({'context': ctx or '（无）', 'question': query, 'history': hist})
    r['timing']['llm_ms'] = round((time.time() - t0) * 1000)
    r['answer'] = out.content
    r['model'] = c['model']
    return r


# ---------------------------------------------------------------- HTTP 接口
app = FastAPI(title='SmartMOM RAG', docs_url=None, redoc_url=None)


@app.get('/health')
def health():
    info = {'ok': True, 'milvus': False, 'embed_loaded': 'emb' in _models, 'rerank': has_reranker(),
            'ocr': bool(CFG['paddle_token']), 'paddle_model': CFG['paddle_model'], 'collection': CFG['collection'], 'llm': bool(llm_cfg().get('api_key'))}
    try:
        st = milvus().get_collection_stats(CFG['collection'])
        info['milvus'] = True
        info['vectors'] = int(st.get('row_count', 0))
    except Exception as e:
        info['milvus_error'] = str(e)[:200]
    return info


@app.get('/doc/list')
def doc_list():
    return {'items': q('select * from doc order by id desc')}


@app.get('/doc/{i}')
def doc_get(i: int):
    d = q('select * from doc where id=?', (i,), one=True)
    if not d:
        raise HTTPException(404, 'no such doc')
    p = os.path.join(CFG['data_dir'], 'md', f'{i}.md')
    d['markdown'] = open(p, encoding='utf-8').read()[:60000] if os.path.exists(p) else ''
    return d


@app.get('/doc/{i}/chunks')
def doc_chunks(i: int, limit: int = 200):
    rows = milvus().query(CFG['collection'], filter=f'doc_id == {i}', output_fields=['id', 'page', 'section', 'text'], limit=limit)
    return {'items': sorted(rows, key=lambda r: r['id'])}


@app.post('/upload')
def upload(body: dict = Body(...)):
    """{name, data: base64 或 dataURL, kind}"""
    name = os.path.basename(body.get('name') or 'doc')
    data = body.get('data') or ''
    if ',' in data[:100]:
        data = data.split(',', 1)[1]
    raw = base64.b64decode(data)
    if len(raw) > 50 * 1024 * 1024:
        raise HTTPException(400, '文件超过 50 MB')
    i = q('insert into doc (name, kind, source, size, status, stage, created, updated) values (?,?,?,?,?,?,?,?)',
          (name, body.get('kind') or 'manual', 'upload', len(raw), 'queued', 'upload', now(), now()))
    ext = os.path.splitext(name)[1].lower() or '.bin'
    path = os.path.join(CFG['data_dir'], 'files', f'{i}{ext}')
    with open(path, 'wb') as f:
        f.write(raw)
    POOL.submit(ingest, i, path, name)
    return {'id': i}


@app.post('/ingest_text')
def ingest_text(body: dict = Body(...)):
    """MOM 已有的知识库条目（作业指导书/标准的正文）直接入库；ext_key 相同的覆盖。"""
    key = body.get('ext_key') or ''
    old = q('select id from doc where ext_key=?', (key,), one=True) if key else None
    if old:
        i = old['id']
        set_doc(i, name=body.get('name') or 'doc', status='queued', stage='chunk')
    else:
        i = q('insert into doc (name, kind, source, size, status, stage, created, updated, ext_key) values (?,?,?,?,?,?,?,?,?)',
              (body.get('name') or 'doc', body.get('kind') or 'sop', 'mom', len(body.get('text') or ''), 'queued', 'chunk', now(), now(), key))
    POOL.submit(ingest, i, None, body.get('name') or '', body.get('text') or '')
    return {'id': i}


@app.post('/doc/{i}/reindex')
def reindex(i: int):
    d = q('select * from doc where id=?', (i,), one=True)
    if not d:
        raise HTTPException(404, 'no such doc')
    files = [f for f in os.listdir(os.path.join(CFG['data_dir'], 'files')) if f.startswith(f'{i}.')]
    if not files:
        raise HTTPException(400, '原文件不在了')
    set_doc(i, status='queued', stage='upload', error=None)
    POOL.submit(ingest, i, os.path.join(CFG['data_dir'], 'files', files[0]), d['name'])
    return {'ok': True}


@app.delete('/doc/{i}')
def doc_del(i: int):
    milvus().delete(CFG['collection'], filter=f'doc_id == {i}')
    q('delete from doc where id=?', (i,))
    return {'ok': True}


@app.post('/search')
def http_search(body: dict = Body(...)):
    return search(body.get('q') or '', k=body.get('k'), debug=bool(body.get('debug')))


@app.post('/ask')
def http_ask(body: dict = Body(...)):
    try:
        return answer(body.get('q') or '', k=body.get('k'), history=body.get('history'))
    except Exception as e:
        log.error('ask failed: %s', traceback.format_exc())
        raise HTTPException(500, str(e)[:300])


if __name__ == '__main__':
    import uvicorn

    def _warm():
        try:
            milvus(); embedder(); reranker(); embed(['预热'])
            log.info('warm-up done')
        except Exception:
            log.error('warm-up failed: %s', traceback.format_exc())
    threading.Thread(target=_warm, daemon=True).start()
    uvicorn.run(app, host='127.0.0.1', port=int(CFG['port']), log_level='warning')
