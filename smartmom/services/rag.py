"""知识库问答（RAG）：MOM 这一侧只做权限、转发和与已有知识库的衔接，检索和向量化在独立的 RAG 服务里（rag/server.py，GPU 机器）。

GET    /api/rag/status            RAG 服务、Milvus、模型、OCR 状态
GET    /api/rag/docs              已入库文档（含流水线阶段：upload → ocr → chunk → embed → index → done）
GET    /api/rag/docs/{id}         文档解析出的 Markdown
GET    /api/rag/docs/{id}/chunks  切分后的片段
POST   /api/rag/upload            {name, data(base64/dataURL)} 上传 PDF / 图片 / Markdown
POST   /api/rag/docs/{id}/reindex 重新解析入库
DELETE /api/rag/docs/{id}
POST   /api/rag/sync_kb           把 MOM 知识库（作业指导书、标准）里的正文同步进向量库
POST   /api/rag/ask               {q, history} → 回答 + 引用 + 检索过程（两路召回、RRF、重排、耗时）
POST   /api/rag/search            {q, k} → 只检索

服务地址：环境变量 MOM_RAG_URL（默认 http://127.0.0.1:8960）。服务不在时，聊天助手和智能体的"知识库检索"自动退回原来的关键词检索。
"""
import json
import urllib.error
import urllib.request

from fastapi import APIRouter, Body, Depends, HTTPException

from .. import db
from ..auth import current_user, require_write
from ..env import get as env_get
from ..i18n import _tr

router = APIRouter()


def base():
    return (env_get('MOM_RAG_URL') or 'http://127.0.0.1:8960').rstrip('/')


def _call(method, path, body=None, timeout=30):
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    req = urllib.request.Request(base() + path, data=data, method=method, headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get('detail')
        except Exception:
            msg = str(e)
        raise HTTPException(e.code, msg or _tr('RAG 服务出错'))
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
        raise HTTPException(503, _tr('RAG 服务未启动（rag/server.py）'))
    except ValueError:             # 地址填错（指到了别的网站 / 代理页面）：返回的不是 JSON
        raise HTTPException(503, _tr('RAG 服务地址返回的不是知识库数据，请检查 MOM_RAG_URL'))


def available():
    try:
        return bool(_call('GET', '/health', timeout=3).get('milvus'))
    except Exception:
        return False


def search_refs(q, k=4):
    """给聊天助手 / 智能体用：混合检索 + 重排后的片段（对应 MOM 知识库条目的带上 id，可以点开）。服务不在时返回 None。"""
    try:
        r = _call('POST', '/search', {'q': q, 'k': k}, timeout=20)
    except Exception:
        return None
    docs = {d['id']: d for d in _call('GET', '/doc/list', timeout=5)['items']}
    out = []
    for h in r.get('hits') or []:
        d = docs.get(h['doc_id']) or {}
        ref = {'title': h['doc_name'] + (_tr('（第{page}页）', page=h['page']) if h.get('page') and d.get('source') == 'upload' else ''),
               'section': h.get('section') or '', 'snippet': h['text'][:700], 'score': h.get('rerank', h.get('rrf')), 'source': _tr('RAG 知识库')}
        key = d.get('ext_key') or ''
        if key.startswith('kb_doc:'):
            ref['id'] = int(key.split(':')[1])
        out.append(ref)
    return out


@router.get('/api/rag/status')
def status(user=Depends(current_user)):
    try:
        return {'up': True, **_call('GET', '/health', timeout=5)}
    except HTTPException as e:
        return {'up': False, 'error': e.detail}


@router.get('/api/rag/docs')
def docs(user=Depends(current_user)):
    return _call('GET', '/doc/list')


@router.get('/api/rag/docs/{i}')
def doc(i: int, user=Depends(current_user)):
    return _call('GET', f'/doc/{i}')


@router.get('/api/rag/docs/{i}/chunks')
def chunks(i: int, user=Depends(current_user)):
    return _call('GET', f'/doc/{i}/chunks')


@router.post('/api/rag/upload')
def upload(body: dict = Body(...), user=Depends(current_user)):
    require_write(user, 'kb_doc', 'create')
    return _call('POST', '/upload', {'name': body.get('name'), 'data': body.get('data'), 'kind': body.get('kind') or 'manual'}, timeout=120)


@router.post('/api/rag/docs/{i}/reindex')
def reindex(i: int, user=Depends(current_user)):
    require_write(user, 'kb_doc', 'update')
    return _call('POST', f'/doc/{i}/reindex', {})


@router.delete('/api/rag/docs/{i}')
def remove(i: int, user=Depends(current_user)):
    require_write(user, 'kb_doc', 'delete')
    return _call('DELETE', f'/doc/{i}')


@router.post('/api/rag/sync_kb')
def sync_kb(user=Depends(current_user)):
    require_write(user, 'kb_doc', 'update')
    with db.engine.connect() as c:
        rows = db.rows(c, 'kb_doc')
    n = 0
    for d in rows:
        text = (d.get('content') or '').strip()
        if len(text) < 20:
            continue
        _call('POST', '/ingest_text', {'ext_key': f'kb_doc:{d["id"]}', 'name': d['title'], 'kind': d.get('kind') or 'sop', 'text': f'# {d["title"]}\n\n{text}'})
        n += 1
    return {'synced': n}


@router.post('/api/rag/search')
def search(body: dict = Body(...), user=Depends(current_user)):
    return _call('POST', '/search', {'q': body.get('q') or '', 'k': body.get('k'), 'debug': True}, timeout=30)


@router.post('/api/rag/ask')
def ask(body: dict = Body(...), user=Depends(current_user)):
    q = (body.get('q') or '').strip()
    if not q:
        raise HTTPException(400, _tr('请输入问题'))
    from . import ai_budget          # RAG 服务自己调用大模型写回答：也计入每日用量、受每日上限约束（成本策略）
    try:
        ai_budget.check()
    except ai_budget.BudgetExceeded as ex:
        raise HTTPException(429, str(ex))
    r = _call('POST', '/ask', {'q': q, 'history': body.get('history') or [], 'k': body.get('k')}, timeout=180)
    ai_budget.record('kb', int(((r or {}).get('usage') or {}).get('total_tokens') or 0) if isinstance(r, dict) else 0)
    return r
