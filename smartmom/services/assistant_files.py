"""助手对话里的附件：上传（Excel / CSV / Word / PDF / 文本 / 图片）、按会话保存、解析，以及给模型用的三个工具。

接口（AI 功能"问数助手"开着时可用，权限 = 会话本人）：
  POST   /api/assistant/files {thread_id?, filename, data(base64 或 dataURL)}   上传（没有会话就新建一个），返回解析出的结构摘要
  GET    /api/assistant/threads/{tid}/files                                  这个会话的附件
  DELETE /api/assistant/files/{id}
限制：单个文件 15 MB（图片 8 MB），每个会话最多 20 个。文件在 <数据目录>/assistant_files/<会话>/<id>/，解析结果 parsed.json 放旁边。

不把整份文件发给模型：系统提示里只有每个附件一行摘要；模型用工具按需读——
  read_attachment   结构（工作表、表头所在行、分组表头、列类型 / 填写率 / 样例）+ 一页数据行（最多 50 行，单元格截到 80 字）；
                    文档给一段文字（每次最多 4000 字，可翻页）；图片给 OCR 文字，或说明这轮已经把图发给能看图的模型，或请用户描述
  map_attachment    列 → 目标数据的字段（规则：中文名 / 英文 / 越南语名 / 别名精确匹配，再按相似度；模型可以给 mapping 改），
                    再按导入框架真跑一遍校验（不写库）：新增 / 更新 / 跳过 / 错误多少，找不到的引用、类型不对、文件内重复、库里已有
  propose_import    建一个导入任务 + 一张"导入"草稿（改动对比里是新增 / 更新多少和样例），用户审批通过后在同一个事务里按导入框架写入
                    （任何一行失败整批回滚；审计来源 AI；导入任务记录在"数据导入"里也能看到）
"""
from ..i18n import _tr
from .. import i18n as _i18n
import base64
import json
import os
import re
import shutil
import threading
import unicodedata
from datetime import datetime

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException

from .. import audit, context, db, perms
from ..auth import current_user
from ..schema import BY_NAME, assistant_file_t as ft, thread_t
from . import attach_parse as AP
from . import ops

router = APIRouter()
MAX_FILE = 15 * 1024 * 1024
MAX_IMAGE = 8 * 1024 * 1024
MAX_PER_THREAD = 20
KIND_LABEL = {'excel': 'Excel', 'csv': 'CSV', 'word': 'Word', 'pdf': 'PDF', 'text': '文本', 'image': '图片'}
_lock = threading.Lock()
_parsed: dict = {}


def root():
    return os.path.join(db.DATA, 'assistant_files')


def _thread(c, tid, user):
    from .assistant import _thread as th
    return th(c, int(tid), user)


def vision_on() -> bool:
    """配置的模型能看图吗（llm.local.json 里 "vision": true，或环境变量 MOM_LLM_VISION=1）。"""
    from ..env import get as env_get
    from .ai import llm_cfg
    v = env_get('MOM_LLM_VISION')
    if v not in (None, ''):
        return str(v).strip().lower() in ('1', 'true', 'yes', 'on')
    return bool(llm_cfg(raw=True).get('vision'))


def _summary(name, p) -> str:
    k = _tr(KIND_LABEL.get(p['kind'], p['kind']))
    if p['tables']:
        ts = _tr('、').join(_tr('{sheet}（{n} 行 × {m} 列）', sheet=t['name'], n=t['n_rows'], m=len(t['columns'])) for t in p['tables'][:6])
        s = _tr('{k}，{n} 个表：{ts}', k=k, n=len(p['tables']), ts=ts)
        if p['text']:
            s += _tr('；文字 {n} 字', n=len(p['text']))
        return s
    if p['kind'] == 'image':
        im = p.get('image') or {}
        return _tr('图片 {w}×{h}', w=im.get('width'), h=im.get('height')) + (_tr('，已识别文字 {n} 字', n=len(p['text'])) if p['text'] else _tr('，没有识别文字'))
    if p['kind'] == 'pdf':
        return _tr('PDF {n} 页，文字 {c} 字', n=p.get('pages') or 0, c=len(p['text'])) + (_tr('（像是扫描件，几乎没有文字层）') if 'scanned' in p['notes'] else '')
    return _tr('{k}，文字 {n} 字', k=k, n=len(p['text']))


def file_out(r) -> dict:
    m = r.get('meta') or {}
    return {'id': r['id'], 'thread': r['thread'], 'name': r['name'], 'kind': r['kind'], 'size': r['size'], 'created_at': db.jsonable(r['created_at']),
            'summary': m.get('summary') or '', 'tables': m.get('tables') or [], 'pages': m.get('pages'), 'image': m.get('image'), 'notes': m.get('notes') or []}


def _decode(data):
    s = str(data or '')
    if s.startswith('data:') and ',' in s:
        s = s.split(',', 1)[1]
    try:
        return base64.b64decode(s, validate=False)
    except Exception:
        raise HTTPException(400, _tr('文件内容不对（要 base64）'))


def _safe(name):
    n = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', '_', os.path.basename(str(name or 'file')))[:120]
    return n or 'file'


@router.post('/api/assistant/files')
def upload(body: dict = Body(...), user=Depends(current_user)):
    name = _safe(body.get('filename') or body.get('name'))
    kind = AP.kind_of(name)
    if not kind:
        raise HTTPException(400, _tr('不支持这种文件：{name}（支持 Excel、CSV、Word、PDF、文本和图片）', name=name))
    data = _decode(body.get('data'))
    lim = MAX_IMAGE if kind == 'image' else MAX_FILE
    if not data:
        raise HTTPException(400, _tr('文件是空的'))
    if len(data) > lim:
        raise HTTPException(400, _tr('文件太大：{n} MB（{kind}最多 {lim} MB）', n=round(len(data) / 1048576, 1), kind=_tr(KIND_LABEL[kind]), lim=lim // 1048576))
    try:
        p = AP.parse(name, data)
    except AP.ParseError as ex:
        raise HTTPException(400, str(ex))
    now = datetime.now().replace(microsecond=0)
    with db.engine.begin() as c:
        tid = body.get('thread_id')
        if tid:
            _thread(c, tid, user)
        else:
            tid = c.execute(thread_t.insert().values(user=user['username'], title=name[:30], created_at=now, updated_at=now)).inserted_primary_key[0]
        n = c.execute(sa.select(sa.func.count()).select_from(ft).where(ft.c.thread == int(tid))).scalar() or 0
        if n >= MAX_PER_THREAD:
            raise HTTPException(400, _tr('一个会话最多 {n} 个附件，请新开一个对话', n=MAX_PER_THREAD))
        meta = {'summary': _summary(name, p), 'tables': [AP.table_brief(t, k) for k, t in enumerate(p['tables'])], 'pages': p.get('pages'),
                'image': p.get('image'), 'notes': p.get('notes') or [], 'text_chars': len(p['text'] or ''), 'outline': (p.get('outline') or [])[:40]}
        fid = c.execute(ft.insert().values(thread=int(tid), user=user['username'], name=name, mime=str(body.get('mime') or '')[:100], size=len(data), kind=kind,
                                           path='', meta=meta, created_at=now)).inserted_primary_key[0]
        d = os.path.join(root(), str(int(tid)), str(fid))
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, name), 'wb') as fh:
            fh.write(data)
        with open(os.path.join(d, 'parsed.json'), 'w', encoding='utf-8') as fh:
            json.dump(p, fh, ensure_ascii=False, default=str)
        c.execute(ft.update().where(ft.c.id == fid).values(path=os.path.relpath(os.path.join(d, name), db.DATA)))
        c.execute(thread_t.update().where(thread_t.c.id == int(tid)).values(updated_at=now))
        audit.audit(c, 'assistant_file', 'assistant_file', fid, detail={'thread': int(tid), 'name': name, 'size': len(data), 'kind': kind}, user=user['username'])
        row = dict(c.execute(sa.select(ft).where(ft.c.id == fid)).mappings().first())
    from . import assistant_ws
    out = file_out(row)
    assistant_ws.add_file(int(tid), out)
    return {**out, 'thread_id': int(tid)}


@router.get('/api/assistant/threads/{tid}/files')
def list_files(tid: int, user=Depends(current_user)):
    with db.engine.connect() as c:
        _thread(c, tid, user)
        return [file_out(dict(r)) for r in c.execute(sa.select(ft).where(ft.c.thread == tid).order_by(ft.c.id)).mappings()]


@router.delete('/api/assistant/files/{fid}')
def delete_file(fid: int, user=Depends(current_user)):
    with db.engine.begin() as c:
        r = c.execute(sa.select(ft).where(ft.c.id == fid)).mappings().first()
        if not r or r['user'] != user['username']:
            raise HTTPException(404, _tr('附件不存在'))
        c.execute(ft.delete().where(ft.c.id == fid))
    shutil.rmtree(os.path.join(root(), str(r['thread']), str(fid)), ignore_errors=True)
    _parsed.pop(fid, None)
    return {'ok': True}


def drop_rows(c, tid):
    """删会话时一起删附件记录（文件在提交之后由 drop_dir 删）。"""
    for fid in c.execute(sa.select(ft.c.id).where(ft.c.thread == int(tid))).scalars().all():
        _parsed.pop(fid, None)
    c.execute(ft.delete().where(ft.c.thread == int(tid)))


def drop_dir(tid):
    shutil.rmtree(os.path.join(root(), str(int(tid))), ignore_errors=True)


def thread_files(tid) -> list:
    if not tid:
        return []
    with db.engine.connect() as c:
        return [dict(r) for r in c.execute(sa.select(ft).where(ft.c.thread == int(tid)).order_by(ft.c.id)).mappings()]


def parsed(r) -> dict:
    with _lock:
        if r['id'] in _parsed:
            return _parsed[r['id']]
    p = os.path.join(root(), str(r['thread']), str(r['id']), 'parsed.json')
    try:
        with open(p, encoding='utf-8') as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        raise ValueError(_tr('附件 {name} 的解析结果找不到了，请重新上传', name=r['name']))
    with _lock:
        if len(_parsed) > 20:
            _parsed.clear()
        _parsed[r['id']] = d
    return d


def raw_bytes(r) -> bytes | None:
    try:
        with open(os.path.join(db.DATA, r['path']), 'rb') as fh:
            return fh.read()
    except OSError:
        return None


def prompt_lines(tid) -> str:
    """系统提示里的附件清单（每个一行，不含内容）。"""
    fs = thread_files(tid)
    if not fs:
        return ''
    lines = [_tr('本会话的附件（内容用 read_attachment 按需读，不要让用户再发一遍；导入数据用 map_attachment → propose_import）：')]
    for r in fs[-10:]:
        lines.append(f"- #{r['id']} {r['name']}: {(r.get('meta') or {}).get('summary') or ''}")
    return '\n'.join(lines)


def _pick_file(tid, key):
    fs = thread_files(tid)
    if not fs:
        raise ValueError(_tr('这个会话里没有附件，请用户先上传文件'))
    if key in (None, ''):
        return fs[-1]
    s = str(key).strip().lstrip('#')
    for r in fs:
        if str(r['id']) == s or r['name'] == str(key).strip():
            return r
    hit = [r for r in fs if s.lower() in r['name'].lower()]
    if len(hit) == 1:
        return hit[0]
    raise ValueError(_tr('没有这个附件：{v}（可用：{have}）', v=key, have=_tr('、').join(f"#{r['id']} {r['name']}" for r in fs)))


def _pick_table(p, sheet):
    ts = p.get('tables') or []
    if not ts:
        return None
    if sheet not in (None, ''):
        s = str(sheet).strip()
        for k, t in enumerate(ts):
            if t['name'] == s or str(k) == s or str(k + 1) == s:
                return t
        raise ValueError(_tr('没有工作表 {s}（有：{have}）', s=sheet, have=_tr('、').join(t['name'] for t in ts)))
    return max(ts, key=lambda t: t['n_rows'])


# ───────────────────────── 工具：读 ─────────────────────────
def read_attachment(tid, args, fresh=()) -> dict:
    r = _pick_file(tid, args.get('file'))
    p = parsed(r)
    off = max(0, int(args.get('offset') or 0))
    out = {'file': r['id'], 'name': r['name'], 'kind': r['kind'], 'summary': (r.get('meta') or {}).get('summary') or ''}
    t = None if args.get('part') == 'text' else _pick_table(p, args.get('sheet'))
    if t:
        lim = max(1, min(50, int(args.get('limit') or 20)))
        out['sheets'] = [{'sheet': x['name'], 'rows': x['n_rows'], 'columns': len(x['columns'])} for x in p['tables']]
        out['table'] = AP.table_brief(t)
        out['columns'] = [c['full'] for c in t['columns']]
        out['rows'] = [[x['n']] + [('' if v is None else str(v)[:80]) for v in x['v']] for x in t['rows'][off:off + lim]]
        out['rows_note'] = _tr('每行第一个数是 Excel 行号，后面按 columns 的顺序')
        out['offset'], out['more'] = off, off + lim < t['n_rows']
        if p.get('text'):
            out['text_chars'] = len(p['text'])
        return out
    if r['kind'] == 'image' and not p.get('text'):
        if r['id'] in fresh:
            out['note'] = _tr('这张图片已经在这一轮发给你看了，直接根据图片内容回答。')
        elif vision_on():
            out['note'] = _tr('这张图片是之前的轮次发的；需要再看图请让用户重新发一次。')
        else:
            out['note'] = _tr('图片里的文字识别不了（没有配置 OCR，当前模型也不能看图）：请让用户描述图片内容，或把文字粘贴进来。')
        return out
    text = p.get('text') or ''
    out['outline'] = (p.get('outline') or [])[:40]
    out['text'] = text[off:off + 4000]
    out['offset'], out['chars'], out['more'] = off, len(text), off + 4000 < len(text)
    if 'scanned' in (p.get('notes') or []):
        out['note'] = _tr('这个 PDF 几乎没有文字层（扫描件），识别不了内容：请让用户提供原文或可复制文字的版本。')
    return out


# ───────────────────────── 工具：对列 + 校验 ─────────────────────────
def _deaccent(s):
    s = unicodedata.normalize('NFKD', str(s or '')).replace('đ', 'd').replace('Đ', 'D')
    return ''.join(ch for ch in s if not unicodedata.combining(ch))


def _norm(s):
    from ..impl.importer import norm_header
    return norm_header(_deaccent(s))


def importer_for(entity=None, key=None):
    """目标导入器：给了导入器 key 就用它；给了实体就找这个实体登记的导入器，没有就按实体字段临时建一个（_ai_<实体>）。"""
    from ..impl import importer as I
    I._load_builtin()
    if key:
        try:
            return I.get(key)
        except HTTPException:
            raise ValueError(_tr('没有导入器 {key}', key=key))
    if entity not in BY_NAME:
        raise ValueError(_tr('没有这种数据：{ent}（先用 describe_entity 查实体名）', ent=entity))
    e = BY_NAME[entity]
    if e.internal:
        raise ValueError(_tr('{label}由系统自动记录，不能导入', label=e.label))
    imps = [x for x in I.all_importers() if x.entity == entity]
    imp = next((x for x in imps if x.key == entity), None) or (imps[0] if imps else None)
    if imp:
        return imp
    k = '_ai_' + entity
    if k not in I.REGISTRY:
        I.register(I.Importer(key=k, label=e.label, entity=entity, keys=(I.ref_key_of(entity),) if I.ref_key_of(entity) != 'id' else ()))
    return I.REGISTRY[k]


def _col_names(col):
    names = [col.label, col.key, *col.aliases]
    if ' ' in col.label.strip():
        names.append(col.label.strip().rsplit(' ', 1)[0])
    for lang in ('en', 'vi'):
        t = _i18n._lookup(col.label, lang)
        if t:
            names.append(t)
            if ' (' in t:
                names.append(t.split(' (')[0])
    return [n for n in names if n]


def auto_mapping(imp, t, override=None) -> list:
    """附件的列 → 导入字段：[{idx, header, field, field_label, confidence, by}]。override = {表头或序号: 字段键 / null}（模型给的）。"""
    from .ai_demo import similarity
    cols = imp.cols()
    by_key = {c.key: c for c in cols}
    exact = {}
    for c in cols:
        for n in _col_names(c):
            exact.setdefault(_norm(n), c.key)
    lab2key = {_norm(c.label): c.key for c in cols}
    out, used = [], set()
    ov = {}
    for k, v in (override or {}).items():
        ov[_norm(k)] = v
        ov[str(k)] = v
    for col in t['columns']:
        m = {'idx': col['idx'], 'col': col.get('col'), 'header': col['full'], 'field': None, 'field_label': None, 'confidence': 0.0, 'by': None}
        hit = None
        for key in (str(col['idx']), col.get('col') or '', _norm(col['full']), _norm(col['header'])):
            if key and key in ov:
                v = ov[key]
                v = lab2key.get(_norm(v), v) if v else v
                hit = ('none', None, 1.0) if not v else (('model', v, 0.9) if v in by_key else None)
                break
        if not hit:
            for h in (col['header'], col['full'], (col.get('group') or '') + col['header']):
                k = exact.get(_norm(h))
                if k and k not in used:
                    hit = ('exact', k, 1.0)
                    break
        if hit and hit[0] == 'none':           # 模型说这一列不导
            m['by'] = 'none'
            out.append(m)
            continue
        if hit and hit[1] not in used:
            m.update(field=hit[1], field_label=by_key[hit[1]].label, confidence=hit[2], by=hit[0])
            used.add(hit[1])
        out.append(m)
    for m in out:                      # 剩下的按相似度（≥ 0.75）
        if m['field'] or m['by'] is not None:
            continue
        nh = _norm(m['header'].split('/')[-1])
        best, score = None, 0.0
        for n, k in exact.items():
            if k in used:
                continue
            s = similarity(nh, n)
            if s > score:
                best, score = k, s
        if best and score >= 0.75:
            m.update(field=best, field_label=by_key[best].label, confidence=round(score, 2), by='similar')
            used.add(best)
    return out


def _records(t, mapping):
    idx = {m['idx']: m['field'] for m in mapping if m['field']}
    return [{'__n': r['n'], **{f: r['v'][i] for i, f in idx.items() if i < len(r['v'])}} for r in t['rows']]


ERR_KINDS = (('unknown_ref', '{label}：找不到{label2}「{v}」'), ('duplicate', '和第 {v} 行重复（{join}相同）'), ('required', '{label}必填'),
             ('bad_type', '{label}格式不对：{v}（要{get}）'), ('bad_type', '{label}只能是：{join}（填的是 {s}）'), ('bad_type', '{label}要填整数：{v}'),
             ('bad_type', '{label}只能填 是 / 否：{v}'), ('scope', '不在你的数据范围内（工厂 / 车间 / 产线）'))


def _err_kind(msg):
    for k, tpl in ERR_KINDS:
        if _i18n.matches(msg, tpl):
            return k
    return 'other'


def validate(imp, t, mapping, mode='upsert', user=None) -> dict:
    """按导入框架真跑一遍校验（回滚，不写库）：汇总 + 问题清单 + 找不到的引用值。"""
    from ..impl import importer as I
    recs = _records(t, mapping)
    with db.engine.connect() as c:
        ctx = I.Ctx(c, imp, mode, user)
        rows = I.validate(ctx, [dict(r) for r in recs])
        unknown = {}
        cols = {x.key: x for x in imp.cols()}
        for m in mapping:
            col = cols.get(m['field'])
            if col and col.t == 'ref':
                bad = sorted({str(r[m['field']]) for r in recs if r.get(m['field']) not in (None, '') and ctx.ref(col.ref, r[m['field']], col.ref_key) is None})
                if bad:
                    unknown[col.label] = bad[:30]
        c.rollback()
    s = I.summary(rows)
    kinds: dict = {}
    issues = []
    for r in rows:
        for e in r.errors:
            k = _err_kind(e['msg'])
            kinds[k] = kinds.get(k, 0) + 1
            if len(issues) < 25:
                issues.append({'row': r.n, 'kind': k, 'msg': e['msg']})
    missing = [{'field': x.key, 'label': x.label} for x in imp.cols() if x.req and x.key not in {m['field'] for m in mapping if m['field']}]
    return {'summary': s, 'issue_kinds': kinds, 'issues': issues, 'unknown_refs': unknown, 'missing_required': missing,
            'existing': s.get('update', 0) + (s.get('skip', 0) if mode == 'create' else 0)}


def map_attachment(user, tid, args) -> dict:
    r = _pick_file(tid, args.get('file'))
    p = parsed(r)
    t = _pick_table(p, args.get('sheet'))
    if not t:
        raise ValueError(_tr('附件 {name} 里没有表格', name=r['name']))
    ent = str(args.get('entity') or '').strip() or None
    imp = None
    guessed = False
    if not ent and not args.get('importer'):
        imp, guessed = guess_importer(t, user), True
        if not imp:
            raise ValueError(_tr('看不出这张表要导到哪种数据：请告诉我（如 客户 / 物料 / 供应商），或给 entity'))
    imp = imp or importer_for(ent, args.get('importer'))
    if imp.entity:
        perms.check(user, perms.entity_perm(imp.entity, 'read'))
    mapping = auto_mapping(imp, t, args.get('mapping'))
    mode = args.get('mode') if args.get('mode') in ('upsert', 'create', 'update') else 'upsert'
    rep = validate(imp, t, mapping, mode, user)
    cols = {c.key: c for c in imp.cols()}
    return {'file': r['id'], 'name': r['name'], 'sheet': t['name'], 'rows': t['n_rows'], 'importer': imp.key, 'entity': imp.entity,
            'entity_label': BY_NAME[imp.entity].label if imp.entity in BY_NAME else imp.label, 'guessed_target': guessed, 'mode': mode,
            'mapping': [{k: m[k] for k in ('idx', 'col', 'header', 'field', 'field_label', 'confidence', 'by')} for m in mapping],
            'unmapped_headers': [m['header'] for m in mapping if not m['field']],
            'unmapped_fields': [{'field': k, 'label': c.label, 'required': c.req} for k, c in cols.items() if k not in {m['field'] for m in mapping if m['field']}][:40],
            **rep,
            'hint': _tr('confidence：1 = 名称完全对上，0.75~1 = 相似，0.9 = 你给的。对不上的列如果有对应字段，带上 mapping {表头: 字段键} 再调一次；没有错误或用户同意跳过错误行后，再用 propose_import 起草导入。')}


def guess_importer(t, user):
    """没说导到哪：在用户能导的导入器里挑"必填列都对上、对上列数最多"的。"""
    from ..impl import importer as I
    best, score = None, 0
    for imp in I.all_importers():
        if not imp.entity or imp.key.startswith('_'):
            continue
        try:
            if user is not None and not all(perms.can(user, p) for p in imp.need_perms()):
                continue
            m = auto_mapping(imp, t)
        except Exception:
            continue
        hit = [x for x in m if x['field']]
        req = [c.key for c in imp.cols() if c.req]
        if any(k not in {x['field'] for x in hit} for k in req):
            continue
        s = len(hit) + sum(x['confidence'] for x in hit) * 0.1
        if s > score:
            best, score = imp, s
    return best if score >= 2 else None


# ───────────────────────── 工具：起草导入 ─────────────────────────
def propose_import(user, tid, args) -> dict:
    """建导入任务 + 返回给草稿用的 payload（真正起草在 assistant._demo_wrap 里，和别的 propose_* 一样）。"""
    from ..impl import importer as I
    rep = map_attachment(user, tid, args)
    imp = I.get(rep['importer'])
    I.check_perms(imp, user)
    s = rep['summary']
    if rep['missing_required']:
        raise ValueError(_tr('必填字段没有对应的列：{v}', v=_tr('、').join(x['label'] for x in rep['missing_required'])))
    ok_rows = s.get('create', 0) + s.get('update', 0)
    if not ok_rows:
        raise ValueError(_tr('没有可以导入的行（新增 0、更新 0；错误 {e}、跳过 {k}）', e=s.get('error', 0), k=s.get('skip', 0)))
    skip_errors = bool(args.get('skip_errors'))
    if s.get('error') and not skip_errors:
        return {'refused': _tr('有 {n} 行有错误：先让用户决定是改文件、补基础数据，还是跳过这些行（同意跳过时带 skip_errors=true 再调用）。', n=s['error']),
                'report': {k: rep[k] for k in ('summary', 'issue_kinds', 'issues', 'unknown_refs')}}
    r = _pick_file(tid, args.get('file'))
    t = _pick_table(parsed(r), args.get('sheet'))
    mapping = {str(m['idx']): m['field'] for m in rep['mapping'] if m['field']}
    now = db.clock_wall()
    with db.engine.begin() as c:
        jid = c.execute(I.jt().insert().values(importer=imp.key, filename=r['name'][:300], sheet=t['name'], status='validated', mode=rep['mode'],
                                               headers=[col['full'] for col in t['columns']], mapping=mapping, rows=[x['v'] for x in t['rows']],
                                               n_rows=t['n_rows'], created_by=user['username'], created_at=now, summary=s)).inserted_primary_key[0]
    payload = {'job': jid, 'importer': imp.key, 'entity': imp.entity, 'file': r['id'], 'file_name': r['name'], 'sheet': t['name'], 'mode': rep['mode'],
               'skip_errors': skip_errors, 'rows_n': [x['n'] for x in t['rows']], 'reason': str(args.get('reason') or '')[:300]}
    return {'payload': payload, 'report': rep}


def _job(c, jid):
    from ..impl import importer as I
    j = c.execute(sa.select(I.jt()).where(I.jt().c.id == int(jid))).mappings().first()
    if not j:
        raise ops.OpError(_tr('导入任务不存在：{jid}', jid=jid))
    return dict(j)


def _job_records(j, rows_n):
    out = []
    for i, row in enumerate(j['rows'] or []):
        rec = {'__n': rows_n[i] if rows_n and i < len(rows_n) else i + 2}
        for idx, key in (j['mapping'] or {}).items():
            ii = int(idx)
            if key and ii < len(row):
                rec[key] = row[ii]
        out.append(rec)
    return out


def v_import(c, p):
    from ..impl import importer as I
    j = _job(c, p.get('job'))
    if j['status'] == 'committed':
        raise ops.OpError(_tr('这批已经导入了'))
    key = str(j.get('importer') or '')
    try:
        imp = I.get(key)
    except HTTPException:            # 临时导入器（_ai_<实体>）重启后要重新建
        try:
            imp = importer_for(p.get('entity') or (key[4:] if key.startswith('_ai_') else None))
        except ValueError as ex:
            raise ops.OpError(str(ex))
    return {'job': j['id'], 'importer': imp.key, 'entity': imp.entity, 'file': p.get('file'), 'file_name': p.get('file_name') or j['filename'],
            'sheet': p.get('sheet') or j['sheet'], 'mode': j['mode'] or 'upsert', 'skip_errors': bool(p.get('skip_errors')), 'rows_n': p.get('rows_n') or [],
            'reason': ops._txt(p.get('reason'), 300)}


def s_import(c, p):
    j = _job(c, p['job'])
    return f"{j['id']}:{j['status']}:{j['n_rows']}"


def x_import(c, p, who, source):
    from ..impl import importer as I
    user = context.actor()
    j = _job(c, p['job'])
    imp = I.get(p['importer'])
    if user is not None:
        I.check_perms(imp, user)
    ctx = I.Ctx(c, imp, j['mode'] or 'upsert', user)
    rows = I.validate(ctx, _job_records(j, p.get('rows_n')))
    s = I.summary(rows)
    if s['error'] and not p.get('skip_errors'):
        raise ops.OpError(_tr('有 {error} 行错误，先改好（或选"只导入没有错误的行"）再导入', error=s['error']))
    try:
        done = I.write_rows(ctx, rows)
    except I.RowError as ex:
        raise ops.OpError(str(ex))
    c.execute(I.jt().update().where(I.jt().c.id == j['id']).values(status='committed', summary={**s, 'done': done}, committed_at=db.clock_wall()))
    audit.audit(c, 'import', imp.entity, None, detail={'job': j['id'], 'importer': imp.key, 'file': j['filename'], 'mode': j['mode'], 'done': done,
                                                       'errors_skipped': s['error'] if p.get('skip_errors') else 0, 'via': 'assistant'},
                target=f"import:{j['id']}", user=(user or {}).get('username') or who)
    if imp.entity == 'equipment':
        try:
            from ..impl import packs
            packs.after_equipment(c)
        except Exception:
            pass
    ids = list(dict.fromkeys(ctx.created.values()))
    lab = BY_NAME[imp.entity].label if imp.entity in BY_NAME else imp.label
    return {'entity': imp.entity, 'id': ids[0] if ids else None, 'code': '', 'link': f'/e/{imp.entity}' if imp.entity else '/impl/import', 'ids': ids, 'how': 'imported',
            'text': _tr('已导入{label}：新增 {a}、更新 {b}、跳过 {k}', label=lab, a=done.get('create', 0), b=done.get('update', 0), k=done.get('skip', 0))
            + (_tr('（{e} 行有错误没有导入）', e=s['error']) if s['error'] else '')}


def d_import(c, p):
    from ..impl import importer as I
    j = _job(c, p['job'])
    imp = I.get(p['importer'])
    ctx_conn = c
    ctx = I.Ctx(ctx_conn, imp, j['mode'] or 'upsert', context.actor())
    rows = I.validate(ctx, _job_records(j, p.get('rows_n')))
    s = I.summary(rows)
    lab = BY_NAME[imp.entity].label if imp.entity in BY_NAME else imp.label
    ch = [{'key': 'target', 'label': _tr('导入到'), 'before': None, 'after': lab},
          {'key': 'file', 'label': _tr('文件'), 'before': None, 'after': f"{p.get('file_name') or j['filename']} · {p.get('sheet') or j['sheet']}"},
          {'key': 'create', 'label': _tr('新增'), 'before': None, 'after': str(s.get('create', 0))},
          {'key': 'update', 'label': _tr('更新已有的'), 'before': None, 'after': str(s.get('update', 0))},
          {'key': 'skip', 'label': _tr('跳过'), 'before': None, 'after': str(s.get('skip', 0))}]
    if s.get('error'):
        ch.append({'key': 'error', 'label': _tr('有错误不导入'), 'before': None, 'after': str(s['error'])})
    cols = {x.key: x for x in imp.cols()}
    show = [k for k in ('code', 'name', 'title', 'sn') if k in cols][:2] or list(cols)[:2]
    for r in [x for x in rows if not x.errors and x.action in ('create', 'update')][:5]:
        ch.append({'key': f'row{r.n}', 'label': _tr('第 {n} 行（{act}）', n=r.n, act=_tr('新增') if r.action == 'create' else _tr('更新')), 'before': None,
                   'after': ' '.join(str(r.values.get(k) or '') for k in show).strip() or '—'})
    return 'create', {'entity': imp.entity, 'id': None, 'label': _tr('导入 {n} 行{label}', n=s.get('create', 0) + s.get('update', 0), label=lab), 'kind': lab}, ch


def _can_import(user, p):
    from ..impl import importer as I
    try:
        imp = I.get(p.get('importer'))
    except HTTPException:
        return False
    return perms.can(user, 'impl.import.run') and all(perms.can(user, x) for x in imp.need_perms())


IMPORT_LABEL = '导入附件数据'


def register():
    ops.OPS.setdefault('import_attachment', dict(label=IMPORT_LABEL, entity='*', risk='high', dynamic=True, fields=[], v=v_import, x=x_import, s=s_import,
                                                 diff=d_import, can=_can_import,
                                                 title=lambda p: _tr('导入{label}：{file}', label=BY_NAME[p['entity']].label if p.get('entity') in BY_NAME else '',
                                                                     file=p.get('file_name') or '')))


register()
