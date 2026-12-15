"""助手会话的工作集和计划步骤（多轮对话）。

工作集 = 这次会话里提到 / 查到 / 新建 / 改过的对象（最新的在前，最多 30 个），存在 assistant_thread.state['ws']；
每轮对话把最近的十几个压成几行放进模型的上下文，用户说"刚才那批""上面那张单""它"时模型按这里解析，不用再查一遍。
来源：读一条记录（viewed）、按条件查（queried，记下 id 列表）、起草（proposed，草稿号）、审批通过的回执（created / updated / batch / imported，
ai_drafts.decide 调 add_receipt）、上传的附件（file）。

计划步骤 = 多步请求的简短计划（模型调用 update_plan 工具），存在 state['plan']，界面上显示为带进度的清单。
"""
from ..i18n import _tr
from datetime import datetime

import sqlalchemy as sa

from .. import db
from ..schema import BY_NAME, thread_t

MAX = 30
HOW = {'created': '新建', 'updated': '修改', 'viewed': '查看', 'queried': '查询', 'proposed': '草稿待审批', 'file': '附件', 'imported': '导入', 'batch': '批量执行'}


def get_state(tid) -> dict:
    if not tid:
        return {}
    with db.engine.connect() as c:
        st = c.execute(sa.select(thread_t.c.state).where(thread_t.c.id == int(tid))).scalar()
    return dict(st or {})


def _save(tid, st):
    with db.engine.begin() as c:
        c.execute(thread_t.update().where(thread_t.c.id == int(tid)).values(state=st))


def add(tid, items):
    """加进工作集（同一对象 / 同一批再出现时挪到最前面）。"""
    if not tid or not items:
        return
    st = get_state(tid)
    ws = list(st.get('ws') or [])
    now = datetime.now().strftime('%H:%M')
    for it in items:
        it = {**it, 'at': now}
        key = (it.get('k'), it.get('entity'), tuple(it.get('ids') or []), it.get('file'), it.get('draft'))
        ws = [x for x in ws if (x.get('k'), x.get('entity'), tuple(x.get('ids') or []), x.get('file'), x.get('draft')) != key]
        ws.insert(0, it)
    st['ws'] = ws[:MAX]
    _save(tid, st)


def _codes(c, ent, ids, n=8):
    if ent not in BY_NAME or not ids:
        return []
    t = BY_NAME[ent]
    from ..schema import TABLES
    tb = TABLES[ent]
    col = next((x for x in ('code', 'sn', 'name', 'title') if x in tb.c), None)
    if not col:
        return []
    rows = c.execute(sa.select(tb.c.id, tb.c[col]).where(tb.c.id.in_(list(ids)[:n]))).all()
    _ = t
    return [str(r[1]) for r in rows if r[1]]


def add_receipt(tid, rec, draft_id=None):
    """审批通过后的回执 → 工作集（新建 / 修改的对象，批量的整批 id）。"""
    if not rec:
        return
    ent = rec.get('entity')
    ids = [i for i in (rec.get('ids') or ([rec['id']] if rec.get('id') else [])) if i]
    how = rec.get('how') or ('created' if rec.get('op', '').endswith('create') else 'updated')
    items = []
    if ent in BY_NAME and ids:
        with db.engine.connect() as c:
            codes = _codes(c, ent, ids)
        items.append({'k': 'batch' if len(ids) > 1 else 'record', 'entity': ent, 'ids': ids[:200], 'codes': codes, 'how': how, 'label': (rec.get('text') or '')[:120],
                      'draft': draft_id})
    for x in rec.get('extra') or []:
        if x.get('entity') in BY_NAME and x.get('id') and x.get('entity') != ent:
            items.append({'k': 'record', 'entity': x['entity'], 'ids': [x['id']], 'codes': [x.get('code')] if x.get('code') else [], 'how': x.get('how') or how,
                          'label': (x.get('text') or '')[:120]})
    add(tid, items)


def add_tool_result(tid, fn, args, res):
    """工具结果里提到的对象 → 工作集。"""
    if not tid or not isinstance(res, dict) or res.get('error') or res.get('refused'):
        return
    d = res.get('data') or {}
    if fn == 'get_record' and d.get('entity') in BY_NAME and d.get('id'):
        add(tid, [{'k': 'record', 'entity': d['entity'], 'ids': [d['id']], 'codes': [d.get('code')] if d.get('code') else [], 'how': 'viewed',
                   'label': (res.get('summary') or '')[:100]}])
    elif fn == 'query_records' and d.get('entity') in BY_NAME and d.get('ids'):
        codes = [str(r.get('code') or r.get('sn') or r.get('name') or '') for r in (res.get('rows') or [])[:8]]
        add(tid, [{'k': 'batch', 'entity': d['entity'], 'ids': d['ids'][:100], 'codes': [x for x in codes if x], 'how': 'queried',
                   'label': (res.get('summary') or '')[:120], 'filters': args.get('filters') or {}}])


def add_draft(tid, draft):
    if tid and draft:
        add(tid, [{'k': 'draft', 'draft': draft.get('id'), 'entity': (draft.get('target') or {}).get('entity'), 'how': 'proposed',
                   'label': (draft.get('title') or '')[:120]}])


def add_file(tid, f):
    if tid and f:
        add(tid, [{'k': 'file', 'file': f.get('id'), 'how': 'file', 'label': f.get('name') or '', 'summary': (f.get('summary') or '')[:160]}])


def set_plan(tid, steps):
    st = get_state(tid)
    st['plan'] = {'steps': steps, 'at': datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
    _save(tid, st)


def clean_plan(steps) -> list:
    out = []
    for s in (steps or [])[:12] if isinstance(steps, list) else []:
        if isinstance(s, str):
            s = {'text': s}
        if not isinstance(s, dict) or not str(s.get('text') or '').strip():
            continue
        st = s.get('status') if s.get('status') in ('todo', 'doing', 'done', 'skipped', 'failed') else 'todo'
        out.append({'text': str(s['text']).strip()[:120], 'status': st})
    return out


def prompt_text(tid, n=12) -> str:
    """给模型的几行：本会话涉及的对象（新的在前）+ 进行中的计划。"""
    st = get_state(tid)
    ws = (st.get('ws') or [])[:n]
    lines = []
    for i, x in enumerate(ws, 1):
        how = _tr(HOW.get(x.get('how'), x.get('how') or ''))
        if x.get('k') == 'file':
            lines.append(_tr('{i}. [{how} #{id}] {label}', i=i, how=how, id=x.get('file'), label=x.get('label') or '') + ((' — ' + x['summary']) if x.get('summary') else ''))
            continue
        if x.get('k') == 'draft':
            lines.append(_tr('{i}. [{how} #{id}] {label}', i=i, how=how, id=x.get('draft'), label=x.get('label') or ''))
            continue
        ent = x.get('entity')
        elab = BY_NAME[ent].label if ent in BY_NAME else (ent or '')
        ids = x.get('ids') or []
        codes = _tr('、').join((x.get('codes') or [])[:6])
        lines.append(_tr('{i}. [{how}] {elab}（{ent}）{n} 条', i=i, how=how, elab=elab, ent=ent, n=len(ids)) + (_tr('：{codes}', codes=codes) if codes else '')
                     + f" ids={ids[:20]}" + (_tr('…等 {n} 条', n=len(ids)) if len(ids) > 20 else ''))
    plan = (st.get('plan') or {}).get('steps') or []
    out = ''
    if lines:
        out += _tr('本会话涉及的对象（新的在前；用户说"刚才那批 / 上面那张单 / 它"时按这里对应，用里面的 id 直接操作，不用再查）：') + '\n' + '\n'.join(lines)
    if plan and any(s['status'] in ('todo', 'doing') for s in plan):
        out += ('\n' if out else '') + _tr('进行中的计划：') + ' ' + ' → '.join(f"[{s['status']}] {s['text']}" for s in plan)
    return out
