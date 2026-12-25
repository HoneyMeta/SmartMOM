"""右下角 AI 助手：

- 会话按用户存库，可改名、删除；每条消息带当前页面和选中的记录。
- 过程用 SSE 推送：progress / tool / navigate / confirm / card / wrote / answer / error / done，界面只显示人话，不显示工具名。
- 只读工具（查库、指标、知识库、MES 查询）+ 带你去看（go_to_page，按角色白名单）+ 已发布且允许聊天调用的智能体（run_agent_<id>）。
- 写操作一律"先起草 → 给人看改动 → 审批后执行"：模型只能调用 propose_*，服务端校验后生成一张动作草稿（services/ai_drafts.py，
  显示改动前后对比，进审批中心），用户 通过 / 改一下再通过 / 驳回；通过时再校验一次、数据被改过就要求重新起草。没有权限的角色拿不到写工具。
  （旧的确认卡 + /api/assistant/commit 仍然保留，历史会话里的卡片可用。）
- 回答 = 文字 + 结构化块（图表、表格、指标卡、单据标签、数据来源），协议见 services/ai_blocks.py；SSE 多一个 blocks 事件和 draft 事件。
- 回答里出现的数字（含图表 / 表格里的）必须能在查询结果里找到，否则让模型重查或去掉；块里对不上的数字标"未核实"。

1.5.0：
- "几乎什么都能做"：通用工具按 schema 元数据——describe_entity / query_records / get_record（读），propose_create / propose_update /
  propose_action / propose_batch（写，任何实体 / 任何登记的动作；走权限、守卫、草稿审批，见 ai_generic.py）。
- 附件：上传后按会话保存（assistant_files.py），模型用 read_attachment / map_attachment / propose_import，不把整份文件发给模型。
- 多轮：会话工作集（assistant_ws.py，"刚才那批 / 上面那张单"）、update_plan 计划步骤、审批回执进上下文，批完接着聊。
- 菜单问答：find_page + pack_changes（assistant_nav.py）；没有大模型时（AI 关、没配置、额度用完、演示回放没录制）照样回答菜单问题，
  不再拿规则版指标冒充回答；POST /api/assistant/nav 在 AI 总开关关着时也能用。
- SSE 多了 plan（计划步骤）、pages（可点的页面）、suggest（可点的问题）事件。
"""
from ..i18n import _tr
from .. import i18n as _i18n
import base64
import hashlib
import hmac
import json
import re
import time
from datetime import datetime

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import StreamingResponse

from .. import auth, db, secretfields
from ..auth import current_user
from ..crud import attach_labels, out
from ..db import clock
from ..schema import BY_NAME, ENTITIES, audit_t, message_t, thread_t
from .ai_budget import AiRefused
from . import ai, ai_demo, ops
from . import ai_generic, assistant_files  # noqa: F401  登记通用写操作和"导入附件"操作（ops.OPS）

router = APIRouter()
router.include_router(assistant_files.router)          # 附件接口 /api/assistant/files…（app 只登记 assistant.router）

# ---------------- 页面白名单 ----------------
PAGES = {'/': '工作台', '/screen': '车间大屏', '/production/gantt': '排产与进度', '/trace': '质量追溯', '/quality': '质量概览', '/quality/spc': 'SPC 分析',
         '/equipment/monitor': '设备实时监控', '/equipment/oee': 'OEE 分析', '/equipment/maint': '点检保养', '/warehouse': '库存', '/energy': '能耗分析',
         '/foundry/heats': '炉次分析', '/foundry/charge': '配料优化', '/machining/tools': '刀具监测', '/machining/defects': '机加不良统计',
         '/cross/backtrace': '缺陷回溯', '/cross/coplan': '铸机协同排产', '/ai/daily': '日报', '/ai/chat': '问数助手（整页）', '/ai/watch': 'AI 值守', '/ai/automations': '一句话自动化', '/agents': '智能体',
         '/approvals': '审批中心', '/andon': '安灯看板', '/system': '系统状态'}
ADMIN_ONLY = {'/system', '/e/sys_user', '/e/datasource', '/e/setting'}


def page_allowed(user, path, nav=None):
    """nav: the menu the browser sent (nav_search.clean_catalog) — every page in it is a real route the user can see."""
    base = path.split('?')[0].rstrip('/') or '/'
    if base in ADMIN_ONLY and 'admin' not in user['role_list']:
        return None, _tr('这个页面只有管理员能看')
    from .. import perms
    if not perms.can(user, perms.page_perm(base)):
        return None, _tr('你没有这个页面的权限')
    hit = next((e for e in nav or [] if e['path'] == base), None)
    if hit:
        return hit['label'], None
    if base in PAGES:
        return PAGES[base], None
    m = re.fullmatch(r'/e/(\w+)', base)
    if m and m.group(1) in BY_NAME:
        return BY_NAME[m.group(1)].label, None
    m = re.fullmatch(r'/agents/(\d+)', base)
    if m:
        return _tr('智能体编辑'), None
    return None, _tr('没有这个页面')


def page_catalog(user, nav=None):
    """Pages the assistant can look up: the browser's menu when sent, otherwise the built-in list + entity pages the user may read."""
    if nav:
        return nav
    out = [{'path': p, 'label': lab, 'group': '', 'kw': ''} for p, lab in PAGES.items()]
    out += [{'path': f'/e/{n}', 'label': e.label, 'group': '', 'kw': n} for n, e in BY_NAME.items()]
    return [e for e in out if page_allowed(user, e['path'])[0]]


def find_pages(user, q, nav=None, synonyms=None, limit=6):
    from . import nav_search
    return [{'path': e['path'], 'title': e['label'], 'menu': nav_search.menu_path(e), 'score': e.get('score')}
            for e in nav_search.search(q, page_catalog(user, nav), synonyms, limit=limit)]


# ---------------- 令牌 ----------------
def _sign(body: str) -> str:
    return hmac.new(auth.secret(), ('assist|' + body).encode(), hashlib.sha256).hexdigest()[:40]


def make_token(user, op, payload, state, thread):
    body = base64.urlsafe_b64encode(json.dumps({'u': user['username'], 'op': op, 'fp': ops.fingerprint(payload), 'st': state, 'exp': int(time.time()) + 1800,
                                                'th': thread}).encode()).decode()
    return body + '.' + _sign(body)


def read_token(tok):
    try:
        body, sig = tok.split('.')
        if not hmac.compare_digest(_sign(body), sig):
            return None
        return json.loads(base64.urlsafe_b64decode(body))
    except Exception:
        return None


WRITE_OPS = ['repair_order', 'ncr', 'andon_raise', 'andon_close', 'material_request', 'schedule_proposal', 'schedule_change', 'param_adjust']


def _prop_schema(op):
    props, req = {}, []
    for k, lab, t, r in ops.OPS[op]['fields']:
        js = {'str': 'string', 'text': 'string', 'int': 'integer', 'float': 'number', 'bool': 'boolean', 'json': 'array'}[t]
        props[k] = {'type': js, 'description': lab}
        if t == 'json':
            props[k]['items'] = {'type': 'object'}
        if r:
            req.append(k)
    return {'type': 'object', 'properties': props, 'required': req}


def tools_for(user):
    from ..agent import tools as T
    from . import ai_tools               # 5.0 M6：统一工具层（时序、节拍分析、追溯、技能……，MCP 用同一份）；没有对应查看权限的不给
    tl = T.tool_schemas(['query_sql', 'day_kpi', 'kb_search', 'mes_query'] + [t.name for t in ai_tools.available(user, False) if t.name in ai_tools.ASSISTANT_TOOLS])
    tl.append({'type': 'function', 'function': {'name': 'go_to_page', 'description': _tr('带用户去看某个页面（会在界面上打开它）。path 例：/equipment/oee、/e/repair_order?id=12、/e/ncr?f_status=open、/agents、/approvals、/andon。'),
                                                'parameters': {'type': 'object', 'properties': {'path': {'type': 'string'}, 'reason': {'type': 'string'}}, 'required': ['path']}}})
    tl.append({'type': 'function', 'function': {'name': 'find_page', 'description': _tr('按名称、用途或用户自己的说法查找系统里的页面（认同义词，比如“行业套件”“行业包”能找到“行业模板”），返回地址和左侧菜单位置。不确定页面地址、或用户问“某某在哪里”时先调用它，不要猜地址。'),
                                                'parameters': {'type': 'object', 'properties': {'q': {'type': 'string', 'description': _tr('用户对页面的说法或功能关键词')}}, 'required': ['q']}}})
    from .ai_switch import enabled
    if enabled('agents'):
        tl.append({'type': 'function', 'function': {'name': 'list_approvals', 'description': _tr('列出当前用户可以处理的待审批事项（智能体提交的）。'), 'parameters': {'type': 'object', 'properties': {}}}})
    allowed = []
    for op in WRITE_OPS:
        if auth.can_write(user, ops.OPS[op]['entity']):
            allowed.append(op)
            tl.append({'type': 'function', 'function': {'name': f'propose_{op}', 'description': _tr('提议{label}：服务端先检查，再生成一张动作草稿（显示改动前后对比），用户审批通过后才真正执行。调用后不要说"已完成"，要说"已起草，请审批"。', label=ops.OPS[op]['label']), 'parameters': _prop_schema(op)}})
    agents = chat_agents() if enabled('agents') else []
    for a in agents:
        tl.append({'type': 'function', 'function': {'name': f"run_agent_{a['id']}", 'description': _tr('运行智能体「{name}」：{v}', name=a['name'], v=a['description'] or '')[:900],
                                                    'parameters': {'type': 'object', 'properties': {'query': {'type': 'string', 'description': _tr('交给智能体的问题或任务')}}, 'required': ['query']}}})
    tl += extra_tools()
    return tl, allowed, agents


def _fn(name, desc, props, req=()):
    return {'type': 'function', 'function': {'name': name, 'description': desc, 'parameters': {'type': 'object', 'properties': props, **({'required': list(req)} if req else {})}}}


def extra_tools():
    """1.5.0 的工具：通用写（任何实体）、附件、行业模板变化、计划步骤。权限在执行时按人检查（没有权限的会被拒并说明）。"""
    S, O, A = {'type': 'string'}, {'type': 'object'}, {'type': 'array', 'items': {'type': 'object'}}
    reason = {'type': 'string', 'description': _tr('为什么要这样改（给审批人看）')}
    rec = {'type': 'string', 'description': _tr('记录的编号或 id')}
    return [
        _fn('propose_create', _tr('起草新建记录（任何数据；先用 describe_entity 查字段）：values 是一条 {字段: 值}，rows 是多条（批量）。下拉字段可填中文，引用字段可填编号 / 名称。'
                                  '服务端校验后生成草稿，用户审批后才写入；调用后说"已起草，请审批"。'),
            {'entity': S, 'values': O, 'rows': A, 'reason': reason}, ['entity']),
        _fn('propose_update', _tr('起草修改记录：record 是一条（编号或 id），records 是多条（批量，同样的改动）；values 只放要改的字段。审批后才执行。'),
            {'entity': S, 'record': rec, 'records': {'type': 'array', 'items': {'type': 'string'}}, 'values': O, 'reason': reason}, ['entity', 'values']),
        _fn('propose_action', _tr('起草对记录执行动作（审核、发布、关闭、下达…，动作名用 describe_entity 返回的 actions 里的 key）：record 一条或 records 多条，params 是动作参数。审批后才执行。'),
            {'entity': S, 'record': rec, 'records': {'type': 'array', 'items': {'type': 'string'}}, 'action': S, 'params': O, 'reason': reason}, ['entity', 'action']),
        _fn('propose_batch', _tr('起草一批混合操作（最多 50 项，一个事务，任何一项失败整批不执行）：items 每项 {kind: create|update|action, entity, record?, values?, action?, params?}。'),
            {'items': A, 'reason': reason}, ['items']),
        _fn('read_attachment', _tr('读用户上传的附件：表格给结构（表头行、分组表头、列类型、样例）和一页数据行（offset / limit，最多 50 行）；文档给一段文字（每次 4000 字，offset 翻页）。file 是附件号或文件名，不给 = 最新的一个。'),
            {'file': S, 'sheet': S, 'offset': {'type': 'integer'}, 'limit': {'type': 'integer'}, 'part': {'type': 'string', 'enum': ['table', 'text']}}),
        _fn('map_attachment', _tr('把附件里的表格对到系统数据的字段并试校验（不写库）：返回每列对到哪个字段和置信度、新增 / 更新 / 错误多少、找不到的引用、重复、类型不对。'
                                  'entity 是目标数据（如 customer、material），不给就自动猜；mapping = {表头或列序号: 字段键或 null} 改对列。'),
            {'file': S, 'sheet': S, 'entity': S, 'importer': S, 'mapping': O, 'mode': {'type': 'string', 'enum': ['upsert', 'create', 'update']}}),
        _fn('propose_import', _tr('起草把附件表格导入系统（用 map_attachment 确认过的对列）：生成一张导入草稿，用户审批后一次写入（任何一行失败整批回滚）。有错误行时要用户同意后带 skip_errors=true。'),
            {'file': S, 'sheet': S, 'entity': S, 'importer': S, 'mapping': O, 'mode': {'type': 'string', 'enum': ['upsert', 'create', 'update']},
             'skip_errors': {'type': 'boolean'}, 'reason': reason}),
        _fn('pack_changes', _tr('查一个行业模板（如 装配、注塑、机加、铸造）应用后带来什么、分别在左侧哪个菜单：新菜单、基础数据（工序、缺陷代码、检验模板…）、下拉选项、报表、KPI、设备模板、演示数据，以及是否已应用。不给 pack 时列出全部模板。'),
            {'pack': {'type': 'string', 'description': _tr('模板名称或编码')}}),
        _fn('update_plan', _tr('多步请求的计划：开始时列出全部步骤（每步一句，status=todo），每完成一步把它改成 done（进行中 doing、跳过 skipped、失败 failed）再调用一次。'),
            {'steps': {'type': 'array', 'items': {'type': 'object', 'properties': {'text': S, 'status': {'type': 'string', 'enum': ['todo', 'doing', 'done', 'skipped', 'failed']}}}}},
            ['steps']),
    ]


GENERIC = {'propose_create': 'create', 'propose_update': 'update', 'propose_action': 'action', 'propose_batch': 'batch'}


def generic_payload(fn, a):
    """propose_create / update / action / batch 的参数 → (操作, 内容)；rows / records 变成批量。"""
    kind = GENERIC[fn]
    ent, reason = a.get('entity'), a.get('reason') or ''
    if kind == 'batch':
        items = [{'kind': it.get('kind'), 'entity': it.get('entity') or ent, 'id': it.get('record') or it.get('id'), 'values': it.get('values'),
                  'action': it.get('action'), 'params': it.get('params')} for it in (a.get('items') or []) if isinstance(it, dict)]
        return 'entity_batch', {'items': items, 'reason': reason}
    if kind == 'create':
        if isinstance(a.get('rows'), list) and a['rows']:
            return 'entity_batch', {'items': [{'kind': 'create', 'entity': ent, 'values': r} for r in a['rows']], 'reason': reason}
        return 'entity_create', {'entity': ent, 'values': a.get('values'), 'reason': reason}
    recs = a.get('records') if isinstance(a.get('records'), list) and a.get('records') else None
    if kind == 'update':
        if recs:
            return 'entity_batch', {'items': [{'kind': 'update', 'entity': ent, 'id': r, 'values': a.get('values')} for r in recs], 'reason': reason}
        return 'entity_update', {'entity': ent, 'id': a.get('record') or a.get('id'), 'values': a.get('values'), 'reason': reason}
    if recs:
        return 'entity_batch', {'items': [{'kind': 'action', 'entity': ent, 'id': r, 'action': a.get('action'), 'params': a.get('params')} for r in recs], 'reason': reason}
    return 'entity_action', {'entity': ent, 'id': a.get('record') or a.get('id'), 'action': a.get('action'), 'params': a.get('params'), 'reason': reason}


def chat_agents():
    from ..schema import agent_t, agent_version_t
    with db.engine.connect() as c:
        rows = [dict(r) for r in c.execute(sa.select(agent_t).where(agent_t.c.chat_callable.is_(True) & agent_t.c.enabled.is_(True)
                                                                    & agent_t.c.published_version.isnot(None))).mappings()]
        out_ = []
        for a in rows:
            v = c.execute(sa.select(agent_version_t).where(agent_version_t.c.id == a['published_version'])).mappings().first()
            if v:
                out_.append({**a, 'version': dict(v)})
    return out_


# ---------------- 会话 ----------------
def _thread(c, tid, user):
    t = c.execute(sa.select(thread_t).where(thread_t.c.id == tid)).mappings().first()
    if not t or t['user'] != user['username']:
        raise HTTPException(404, _tr('会话不存在'))
    return dict(t)


@router.get('/api/assistant/threads')
def threads(user=Depends(current_user)):
    with db.engine.connect() as c:
        rows = c.execute(sa.select(thread_t).where(thread_t.c.user == user['username']).order_by(thread_t.c.updated_at.desc()).limit(100)).mappings().all()
    return [{k: db.jsonable(v) for k, v in dict(r).items()} for r in rows]


@router.post('/api/assistant/threads')
def new_thread(body: dict = Body(default={}), user=Depends(current_user)):
    n = datetime.now().replace(microsecond=0)
    with db.engine.begin() as c:
        tid = c.execute(thread_t.insert().values(user=user['username'], title=(body.get('title') or _tr('新对话'))[:190], created_at=n, updated_at=n)).inserted_primary_key[0]
    return {'id': tid, 'title': body.get('title') or _tr('新对话')}


@router.patch('/api/assistant/threads/{tid}')
def rename_thread(tid: int, body: dict = Body(...), user=Depends(current_user)):
    with db.engine.begin() as c:
        _thread(c, tid, user)
        c.execute(thread_t.update().where(thread_t.c.id == tid).values(title=(body.get('title') or _tr('未命名'))[:190]))
    return {'ok': True}


@router.delete('/api/assistant/threads/{tid}')
def delete_thread(tid: int, user=Depends(current_user)):
    with db.engine.begin() as c:
        _thread(c, tid, user)
        c.execute(message_t.delete().where(message_t.c.thread == tid))
        assistant_files.drop_rows(c, tid)
        c.execute(thread_t.delete().where(thread_t.c.id == tid))
    assistant_files.drop_dir(tid)
    return {'ok': True}


@router.get('/api/assistant/threads/{tid}')
def thread_messages(tid: int, user=Depends(current_user)):
    with db.engine.connect() as c:
        t = _thread(c, tid, user)
        msgs = c.execute(sa.select(message_t).where(message_t.c.thread == tid).order_by(message_t.c.id)).mappings().all()
    return {'thread': {k: db.jsonable(v) for k, v in t.items()}, 'messages': [{k: db.jsonable(v) for k, v in dict(m).items()} for m in msgs]}


def _save_msg(tid, role, content, page=None, record=None, steps=None, receipts=None, cards=None):
    n = datetime.now().replace(microsecond=0)
    with db.engine.begin() as c:
        mid = c.execute(message_t.insert().values(thread=tid, role=role, content=content, page=page, record=record, steps=steps, receipts=receipts, cards=cards,
                                                  created_at=n)).inserted_primary_key[0]
        c.execute(thread_t.update().where(thread_t.c.id == tid).values(updated_at=n))
    return mid


# ---------------- 页面上下文 ----------------
def record_context(rec):
    """选中的记录：取出主要字段给模型（也作为数字的依据）。"""
    if not rec or rec.get('entity') not in BY_NAME or not rec.get('id'):
        return None
    with db.engine.connect() as c:
        r = db.get(c, rec['entity'], int(rec['id']))
        if not r:
            return None
        attach_labels(c, rec['entity'], [r])
    e = BY_NAME[rec['entity']]
    d = {}
    for f in e.fields:
        if f.name in secretfields.every(rec['entity']):
            continue
        v = r.get(f.name + '__label', r.get(f.name))
        if v not in (None, ''):
            d[f.label] = (f.enum or {}).get(v, db.jsonable(v)) if f.t == 'enum' else db.jsonable(v)
    return {'entity': e.label, 'id': r['id'], 'data': d}


def context_text(items):
    """页面上 Ctrl+点击 / 右键选中交给 AI 的元素（v-ai）：[{kind, id, label, data}] → 给模型的一段说明。"""
    if not items:
        return ''
    KIND = {'kpi': _tr('指标'), 'chart-point': _tr('图表数据点'), 'row': _tr('表格行'), 'device': _tr('设备'), 'record': _tr('记录'), 'field': _tr('字段'), 'alert': _tr('报警/提醒'),
            'text': _tr('选中的文字'), 'page': _tr('页面')}
    lines = [_tr('用户在页面上选中了这些内容交给你（以此为准，数字可直接引用）：')]
    for i, it in enumerate(items[:12], 1):
        if not isinstance(it, dict):
            continue
        d = it.get('data')
        lines.append(f"{i}. [{KIND.get(it.get('kind'), it.get('kind') or _tr('元素'))}] {it.get('label') or ''}"
                     + (_tr('（id {id}）', id=it['id']) if it.get('id') not in (None, '') else '')
                     + ((_tr('：') + json.dumps(d, ensure_ascii=False, default=str)[:900]) if d not in (None, '', {}) else ''))
    return '\n'.join(lines)


def system_prompt(user, page, page_title, rec_ctx, allowed_writes, agents, ctx_items=None, tid=None):
    roles = _tr('、').join(ai_role(r) for r in user['role_list'])
    lines = [_tr('你是"智能 MOM"右下角的 AI 助手，服务于一家铸造 + 机加工厂。当前用户：{v}（角色：{roles}）。', v=user["name"] or user["username"], roles=roles),
             _tr('当前数据时钟：{now:%Y-%m-%d %H:%M}（"今天""昨天"按这个算）。', now=clock.now()),
             _tr('用户当前所在页面：{v}（{v2}）。', v=page_title or "", v2=page or "/") + (_tr('页面上选中的记录：{entity} #{id}：{v}', entity=rec_ctx["entity"], id=rec_ctx["id"], v=json.dumps(rec_ctx["data"], ensure_ascii=False)[:2500]) if rec_ctx else ''),
             _tr('规则：'),
             _tr('1. 涉及数字（产量、OEE、件数、时长、金额等）必须先用工具查，回答里的数字只能来自工具结果或上面给出的记录；查不到就说查不到，不要估计。'),
             _tr('2. 回答用简洁中文，先结论后依据；适合时用 Markdown 列表或表格。'),
             _tr('3. 用户想看某个页面或你想让他看依据时，用 go_to_page 带他去。'),
             _tr('3.1 不确定页面地址、或用户问某个功能在哪里时，先用 find_page 按用户的说法查（它认同义词），用查到的地址打开，不要自己编地址；只有 find_page 也找不到时才说系统里没有。带用户去页面时说出左侧菜单位置（例如“系统 › 行业模板”）。'),
             (_tr('4. 需要新建或修改数据时，只能调用 propose_* 工具提议，系统会给用户一张确认卡；用户确认前不要说"已完成"。当前用户的角色可以提议：')
              + _tr('、').join(ops.OPS[o]['label'] for o in allowed_writes) + _tr('。') if allowed_writes else _tr('4. 当前用户的角色没有写权限：只能查询和解释，不要承诺去修改数据。'))
             + (_tr('其它写操作（') + _tr('、').join(ops.OPS[o]['label'] for o in WRITE_OPS if o not in allowed_writes) + _tr('）当前角色没有权限，用户要求时直接说明"你的角色没有这个权限"，并建议找有权限的人（如设备员、质检员、计划员、仓管员、班组长）处理。')
                if len(allowed_writes) < len(WRITE_OPS) else ''),
             _tr('5. 不替人做签字类决定（审批、发布排程、改真实设备参数），只给建议。'),
             _tr('6. 任何数据都能查和改：先用 describe_entity 看字段和动作；查记录优先用 query_records（按字段筛选），复杂统计再用 query_sql；'
                 '新增 / 修改 / 执行动作用 propose_create / propose_update / propose_action（多条用 rows / records，混合的用 propose_batch）起草，'
                 '系统按用户的权限和业务规则校验，生成带改动对比的草稿，用户审批后才执行。检查没通过时按提示改正再试，或如实告诉用户原因。'),
             _tr('7. 用户发了附件：先 read_attachment 看结构和样例（不要让用户再发一遍）；要导入就 map_attachment 看对列和校验问题'
                 '（对不上的列可以带 mapping 再试），把问题讲清楚，用户同意后 propose_import 起草导入。'),
             _tr('8. 一个请求需要 3 步以上时，先用 update_plan 列出简短计划，每完成一步更新一次状态，最后总结。'),
             _tr('9. 问某个行业模板应用后多了哪些菜单 / 数据时用 pack_changes，并说清每样东西在左侧哪个菜单里；模板没有自带菜单时也要说明它的内容在哪些已有菜单里。')]
    if tid:
        from . import assistant_files, assistant_ws
        extra = '\n'.join(x for x in (assistant_ws.prompt_text(tid), assistant_files.prompt_lines(tid)) if x)
        if extra:
            lines.insert(3, extra)
    if ctx_items:
        lines.insert(3, context_text(ctx_items))
    if agents:
        lines.append(_tr('10. 可以调用这些已发布的智能体（run_agent_<id>）：') + _tr('；').join(f"{a['id']}={a['name']}" for a in agents) + _tr('。智能体的结果会以卡片显示。'))
    from .ai_blocks import PROMPT
    lines.append(PROMPT)
    lines.append(_tr('查数据库时：') + ai.dialect_hint() + _tr('\n只能查你（提问人）有权限的表和数据范围内的数据。数据表：\n') + ai.schema_brief(user)
                 + '\n' + _tr('（上面只列了表名，字段名、类型、下拉选项用 describe_entity 按需查，不要猜字段名。）'))
    return '\n'.join(lines)


def ai_role(r):
    from ..schema import ROLES
    return ROLES.get(r, r)


# ---------------- 数字核对 ----------------
NUM = re.compile(r'(?<![\w.])(\d{1,3}(?:,\d{3})+(?!\d)(?:\.\d+)?|\d+(?:\.\d+)?)')          # 143,433.50 是一个数
UNIT = {'万': 1e4, '亿': 1e8}


def _nums(text):
    out_ = []
    for m in NUM.finditer(text or ''):
        try:
            out_.append(float(m.group(1).replace(',', '')))
        except ValueError:
            pass
    return out_


def known_nums(corpus):
    """查询结果里的数。结果是紧凑的 JSON，[101,102] 和 143,433.50 分不清，两种读法都算。"""
    t = corpus or ''
    return _nums(t) + (_nums(t.replace(',', ' ')) if ',' in t else [])


def _derived(n, tol, pct, good, near=(), tot=()):
    """由查到过的数算出来的：同一行和前面几行（near）里两个数的和、差；写明百分号的还认同一行里两个数的占比 / 涨跌幅，以及占某列合计的比例。"""
    xs = [*near, *good]
    if any(abs(a + b - n) <= tol or abs(abs(a - b) - n) <= tol for i, a in enumerate(xs) for b in xs[i + 1:]):
        return True
    return pct and any(b and a is not b and (abs(a / b * 100 - n) <= tol + 0.01 or abs(abs(a - b) / b * 100 - n) <= tol + 0.01) for a in good for b in [*good, *(abs(t) for t, _ in tot)])


def _totals(text):
    """回答里每个表格每一列的合计（Markdown 表格的列、界面块里同名的键）→ [(合计, 行数)]。"""
    cols, res = {}, []

    def flush():
        res.extend((sum(v), len(v)) for v in cols.values() if len(v) > 1)
        cols.clear()
    for ln in (text or '').split('\n'):
        if ln.strip().startswith('|'):
            for i, cell in enumerate(ln.strip().strip('|').split('|')):
                m = re.search(r'(-?)' + NUM.pattern[len(r'(?<![\w.])'):], cell)
                if m and not re.search(_tr('合计') + '|' + _tr('总计'), ln):
                    cols.setdefault(i, []).append(float(m.group(2).replace(',', '')) * (-1 if m.group(1) else 1))
        elif cols:
            flush()
    flush()
    for k, v in re.findall(r'"(\w+)"\s*:\s*(-?\d+(?:\.\d+)?)', text or ''):
        cols.setdefault(k, []).append(float(v))
    flush()
    return res


def ungrounded(answer, corpus):
    """回答里找不到依据的数字（最多 6 个）。算有依据：查询结果里有（含单位换算、取整），或者能由同一行、同一列里查到的数直接算出来。"""
    have = known_nums(corpus)
    hs, bad, tot, near = set(have), [], None, []
    text = re.sub(r'\d{4}-\d{2}-\d{2}( \d{2}:\d{2}(:\d{2})?)?|\d{1,2}:\d{2}', ' ', answer or '')

    def ok(n, s):
        return n in hs or s in corpus or any(abs(c - n) <= max(0.011 * abs(n), 0.051) or abs(c * 100 - n) <= 0.6 or abs(c / 60 - n) <= 0.6 or abs(c / 3600 - n) <= 0.06 for c in have)
    for ln in text.split('\n'):
        good, left = [], []
        for m in NUM.finditer(ln):
            s, tail = m.group(1), ln[m.end():].lstrip()[:1]
            n, dec, k = float(s.replace(',', '')), len(s.partition('.')[2]), UNIT.get(tail, 1)
            if (ok(n * k, f'{n * k:.0f}') or n in hs and dec) if k > 1 else ok(n, s) or ',' in s and all(ok(float(x), x) for x in s.split(',')):
                good.append(n * k)
            elif n * k > 10 or dec:
                left.append((s + (tail if k > 1 else ''), n * k, k * (1 if k > 1 else 0.5) * 10 ** -dec + 0.006, tail in ('%', '％')))
        for s, n, tol, pct in left:
            tot = _totals(answer) if tot is None else tot
            if _derived(n, tol, pct, good[:40], near[-10:], tot):
                continue
            if any(abs(abs(t) - n) <= tol + 0.006 * c for t, c in tot):
                continue
            bad.append(s)
        near += good
    return bad[:6]


# ---------------- 对话 ----------------
def sse(kind, data):
    return f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


@router.post('/api/assistant/chat')
def chat(body: dict = Body(...), user=Depends(current_user)):
    return StreamingResponse(chat_events(body, user), media_type='text/event-stream', headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})


def chat_events(body: dict, user):
    """一轮对话 → SSE 文本的生成器（测试直接调用它）。"""
    text = (body.get('text') or '').strip()
    if not text:
        raise HTTPException(400, _tr('请输入内容'))
    tid = body.get('thread_id')
    with db.engine.begin() as c:
        if tid:
            t = _thread(c, int(tid), user)
        else:
            n = datetime.now().replace(microsecond=0)
            tid = c.execute(thread_t.insert().values(user=user['username'], title=text[:30], created_at=n, updated_at=n)).inserted_primary_key[0]
            t = {'id': tid, 'title': text[:30]}
        if t.get('title') in (None, '', *_i18n.variants('新对话')):
            c.execute(thread_t.update().where(thread_t.c.id == tid).values(title=text[:30]))
            t['title'] = text[:30]
        hist = [dict(m) for m in c.execute(sa.select(message_t.c.role, message_t.c.content).where(message_t.c.thread == tid).order_by(message_t.c.id.desc()).limit(16)).mappings()]
    hist.reverse()
    page, page_title, rec = body.get('page') or '/', body.get('page_title') or '', body.get('record')
    ctx_items = [x for x in (body.get('context') or []) if isinstance(x, dict)][:12]
    if not rec:              # 选中的第一条记录（kind=record/row/device 且带 entity）也当作"选中的记录"
        rec = next(({'entity': x['entity'], 'id': x['id'], 'label': x.get('label')} for x in ctx_items if x.get('entity') and x.get('id')), None)
    files = [int(x) for x in (body.get('files') or []) if str(x).isdigit()][:10]       # 这一轮新附上的附件
    record = {**(rec or {}), 'context': ctx_items} if ctx_items else rec
    if files:
        record = {**(record or {}), 'files': files}
    _save_msg(tid, 'user', text, page=page, record=record)
    demo_key = {'text': text, 'context': [x.get('label') for x in ctx_items], 'action': body.get('action') or ''}
    # 演示回放的相似匹配：带了页面元素（解释 / 为什么变化 / 对比…）时，录制里必须是同样的指标 / 对象（去掉数字比较），否则回放别的指标的解释就错了
    want = sorted(_ctx_name(x) for x in demo_key['context'])
    accept = (lambda req: sorted(_ctx_name(x) for x in (req.get('context') or [])) == want) if want else None
    from . import assistant_nav
    navx = assistant_nav.navx_of(body)
    gen = ai_demo.run_stream('ask', 'chat', demo_key, lambda: _run(user, tid, t['title'], text, page, page_title, rec, hist, ctx_items, navx, files),
                             fallback_gen=lambda: _demo_miss(user, tid, t['title'], text, navx), delay=0.35, accept=accept)
    return _demo_wrap(gen, tid, t['title'], user, ctx_items)


@router.post('/api/assistant/nav')
def nav_answer(body: dict = Body(...), user=Depends(current_user)):
    """菜单问答（不需要大模型；AI 总开关关着也能用）：{text, nav, nav_synonyms, nav_modules} → {kind, text, pages, packs, note}。"""
    from . import assistant_nav
    text = (body.get('text') or '').strip()
    if not text:
        raise HTTPException(400, _tr('请输入内容'))
    r = assistant_nav.answer(user, text, assistant_nav.navx_of(body))
    r['packs'] = [{'code': d['code'], 'name': d['name'], 'applied': d['applied']} for d in r.get('packs') or []]
    r['note'] = '' if ai.llm_available() else ai.offline_note()
    return r


def _ctx_name(label):
    return re.sub(r'[\d.,，%％+\-−×/]+', '', str(label or '')).replace(' ', '')


SSE_DISPLAY = frozenset({'answer', 'blocks', 'progress', 'tool', 'note', 'error', 'plan', 'pages', 'suggest'})


def _finish(tid, title, answer, cards=None, steps=None, extra=None):
    """存回答 → done 事件（离线回答、演示没录制时用）。"""
    mid = _save_msg(tid, 'assistant', answer, steps=steps or None, cards=cards or None)
    return 'done', {'message_id': mid, 'thread_id': tid, 'title': title, 'steps': steps or [], **(extra or {})}


def _offline(user, tid, title, text, navx):
    """没有大模型可用（AI 关、没配置、今日额度用完、后台拒绝）：菜单问题照样答；常见指标用规则版；别的如实说明，不拿指标冒充回答。"""
    from . import assistant_nav
    note = ai.offline_note()
    cards = []
    nav = assistant_nav.answer(user, text, navx)
    strong = bool(nav['pages']) and (nav['pages'][0].get('score') or 0) >= 60          # 问题里直接说了某个页面的名字
    if nav['kind'] != 'none' and (assistant_nav.is_nav(text) or assistant_nav.is_pack_question(text) or (strong and not ai.kpi_question(text))):
        ans = nav['text'] + '\n\n' + note
        if nav['pages']:
            cards.append({'kind': 'pages', 'items': nav['pages']})
            yield 'pages', {'items': nav['pages']}
        yield 'answer', {'text': ans}
        yield _finish(tid, title, ans, cards)
        return
    if ai.kpi_question(text):
        ans = ai.rule_answer(text)
        yield 'answer', {'text': ans}
        k = ai.day_kpi()
        blk = [{'id': 'b1', 'type': 'kpis', 'items': [{'label': _tr('浇注 / 来料'), 'value': k['production']['castings'], 'format': 'int', 'unit': '件'},
                                                   {'label': _tr('机加'), 'value': k['production']['machined'], 'format': 'int', 'unit': '件'},
                                                   {'label': _tr('入库'), 'value': k['production']['stored'], 'format': 'int', 'unit': '件'},
                                                   {'label': _tr('废品率'), 'value': k['quality']['scrap_rate'], 'format': 'pct', 'good': 'down'}]},
               {'id': 'b2', 'type': 'sources', 'items': [{'id': 'q1', 'kind': 'kpi', 'label': _tr('{day} 汇总指标（规则统计，未用大模型）', day=k['day'])}]}]
        yield 'blocks', {'blocks': blk, 'refs': []}
        yield _finish(tid, title, ans, [{'kind': 'blocks', 'blocks': blk, 'refs': []}])
        return
    ans = note + '\n\n' + _tr('不用大模型时我能回答：某个功能在哪个菜单、应用某个行业模板后多了哪些菜单和数据，以及今天的产量、质量、设备、能耗等常见指标。')
    sug = [_tr('行业模板在哪个菜单？'), _tr('应用装配模板后哪些菜单变了？'), _tr('今天产量怎么样？')]
    yield 'suggest', {'items': sug}
    yield 'answer', {'text': ans}
    yield _finish(tid, title, ans, [{'kind': 'suggest', 'items': sug}])


def _demo_miss(user, tid, title, text, navx):
    """演示回放里没有录制这个问题：菜单问题照样实时答（不需要大模型）；别的如实说没录制，列出录制过的问题让用户点。"""
    from . import assistant_nav
    if assistant_nav.is_nav(text) or assistant_nav.is_pack_question(text):
        nav = assistant_nav.answer(user, text, navx)
        if nav['kind'] != 'none':
            ans = nav['text'] + '\n\n' + _tr('（演示模式：菜单位置是实时查的，不需要大模型。）')
            cards = [{'kind': 'pages', 'items': nav['pages']}] if nav['pages'] else []
            if nav['pages']:
                yield 'pages', {'items': nav['pages']}
            yield 'answer', {'text': ans}
            yield _finish(tid, title, ans, cards, extra={'demo': True})
            return
    sug = ai_demo.recorded_texts('ask', ('chat',))
    ans = ai_demo.miss_text(sug)
    if sug:
        yield 'suggest', {'items': sug}
    yield 'answer', {'text': ans}
    yield _finish(tid, title, ans, [{'kind': 'suggest', 'items': sug}] if sug else None, extra={'demo': True, 'demo_miss': True})


def _demo_wrap(gen, tid, title, user=None, ctx_items=None):
    """(event, data) → SSE 文本；回放的录制没有 done 事件，这里补上（并把回答存进会话）。
    propose 事件（模型提议的写操作）在这里变成一张真正的动作草稿（draft 事件）——录制和回放都走这里，所以回放时也会生成草稿。
    回放时单据引用按编号重新在当前库里找（录制环境的 id 不一定对得上）。"""
    from . import ai_blocks, ai_drafts
    answer, done, drafts, blocks_ev = '', False, [], None
    for ev, data in gen:
        if ev == 'answer':
            answer = (data or {}).get('text') or ''
        if ev == 'done':
            done = True
            if drafts and (data or {}).get('message_id'):
                _add_cards(data['message_id'], [{'kind': 'draft', 'draft': d} for d in drafts])
        if ev == 'propose':
            try:
                d = ai_drafts.create(user, data['op'], data.get('payload') or {}, source='assistant', thread=tid, context=ctx_items,
                                     summary=(data.get('summary') or '')[:1000])
                drafts.append(d)
                try:
                    from . import assistant_ws
                    assistant_ws.add_draft(tid, d)
                except Exception:
                    pass
                yield sse('draft', d)
            except Exception as ex:
                yield sse('error', {'text': _tr('起草没成功：{ex}', ex=ex)})
            continue
        if ev == 'blocks' and not done and data is not None:
            blocks_ev = data
            if data.get('replay'):
                data = {**data, 'refs': ai_blocks.find_refs(answer)}
                for b in data.get('blocks') or []:
                    if b.get('type') == 'refs':
                        with db.engine.connect() as c:
                            b['items'] = [r for r in (ai_blocks.resolve_ref(c, x.get('entity'), x.get('code')) for x in b['items']) if r]
                data['blocks'] = ai_blocks.enrich([b for b in data.get('blocks') or [] if b.get('type') != 'refs' or b.get('items')])
                blocks_ev = data
        if ev in SSE_DISPLAY and _i18n.lang() in _i18n.FILTER_LANGS:     # SSE is not JSON-filtered: labels / units / replayed texts in the UI language
            data = _i18n.tr_obj(data, _i18n.FILTER_SKIP)
        yield sse(ev, data)
    if not done:
        cards = ([{'kind': 'blocks', 'blocks': blocks_ev.get('blocks') or [], 'refs': blocks_ev.get('refs') or []}] if blocks_ev else []) + [{'kind': 'draft', 'draft': d} for d in drafts]
        mid = _save_msg(tid, 'assistant', answer + _tr('\n\n（演示模式：录制的回答）'), cards=cards or None)
        yield sse('done', {'message_id': mid, 'thread_id': tid, 'title': title, 'steps': [], 'demo': True})


def _add_cards(mid, extra):
    with db.engine.begin() as c:
        cur = c.execute(sa.select(message_t.c.cards).where(message_t.c.id == mid)).scalar() or []
        c.execute(message_t.update().where(message_t.c.id == mid).values(cards=list(cur) + extra))


def _run(user, tid, title, text, page, page_title, rec, hist, ctx_items=None, navx=None, files=None):
    from ..agent import engine as E
    from ..agent import tools as T

    def sse(kind, data):                 # 这里产出 (事件, 数据)，由 chat() 里的 _demo_wrap 转成 SSE 文本（演示模式要录制/回放）
        return kind, data
    from . import assistant_files, assistant_ws
    from .ai_budget import AiRefused
    steps, receipts, cards = [], [], []
    answer = ''
    plan = None
    try:
        if not ai.llm_available():
            yield from _offline(user, tid, title, text, navx)
            return
        yield sse('progress', {'text': _tr('正在理解你的问题…')})
        rec_ctx = record_context(rec)
        tl, allowed, agents = tools_for(user)
        msgs = [{'role': 'system', 'content': system_prompt(user, page, page_title, rec_ctx, allowed, agents, ctx_items, tid=tid)}]
        for m in hist[:-1] if hist and hist[-1]['role'] == 'user' and hist[-1]['content'] == text else hist:    # 历史（这一轮的提问已经存了，不重复）
            if m['role'] in ('user', 'assistant') and m['content']:
                msgs.append({'role': m['role'], 'content': m['content']})
            elif m['role'] == 'receipt' and m['content']:          # 审批通过的回执：接着聊时模型知道已经做了什么
                msgs.append({'role': 'system', 'content': _tr('（系统记录：用户已审批，已执行）{text}', text=m['content'])})
        msgs = msgs[:1] + msgs[1:][-12:]
        from .ai_blocks import REMIND
        msgs.append({'role': 'system', 'content': REMIND})
        fresh = set()
        content = text
        if files:
            imgs = []
            for r in assistant_files.thread_files(tid):
                if r['id'] in files and r['kind'] == 'image' and not (r.get('meta') or {}).get('notes') and assistant_files.vision_on() and len(imgs) < 3:
                    from .attach_parse import image_for_model
                    raw = assistant_files.raw_bytes(r)
                    url = image_for_model(raw) if raw else None
                    if url:
                        imgs.append({'type': 'image_url', 'image_url': {'url': url}})
                        fresh.add(r['id'])
            names = [f"#{r['id']} {r['name']}" for r in assistant_files.thread_files(tid) if r['id'] in files]
            content = text + '\n\n' + _tr('（这次附上了：{names}）', names=_tr('、').join(names)) if names else text
            if imgs:
                content = [{'type': 'text', 'text': content}] + imgs           # 能看图的模型：图片只在附上的这一轮发（缩到 1024 像素）
        msgs.append({'role': 'user', 'content': content})
        corpus = [text, json.dumps(rec_ctx, ensure_ascii=False) if rec_ctx else '', context_text(ctx_items)] + [m['content'] or '' for m in hist]
        nudged = False
        for rnd in range(10):
            try:
                m, _tk = ai.llm_chat(msgs, tools=tl)
            except AiRefused:              # 成本控制拒绝（今日额度用完…）：不重试，原因在下面的 error 事件里
                raise
            except Exception:
                yield sse('progress', {'text': _tr('大模型响应慢，正在重试…')})
                time.sleep(2)
                m, _tk = ai.llm_chat(msgs, tools=tl)
            calls = m.get('tool_calls') or []
            if not calls:
                answer = m.get('content') or ''
                bad = ungrounded(answer, '\n'.join(corpus))
                if bad and not nudged and rnd < 7:
                    nudged = True
                    yield sse('progress', {'text': _tr('正在核对回答里的数字…')})
                    msgs.append({'role': 'assistant', 'content': answer})
                    msgs.append({'role': 'user', 'content': _tr('（系统检查）你的回答里这些数字在查询结果里找不到依据：{join}。请先调用工具查到再回答，或者去掉这些数字。不要提到这条检查。', join=_tr('、').join(bad))})
                    continue
                if bad:
                    answer += _tr('\n\n> 提示：回答里个别数字（') + _tr('、').join(bad) + _tr('）没有在查询结果里找到依据，请以页面数据为准。')
                break
            msgs.append({'role': 'assistant', 'content': m.get('content') or '', 'tool_calls': calls})
            for tc in calls:
                fn = tc['function']['name']
                try:
                    args = json.loads(tc['function'].get('arguments') or '{}')
                except ValueError:
                    args = {}
                ph = T.phrase(fn, args)
                if fn.startswith('run_agent_'):
                    a = next((x for x in agents if f"run_agent_{x['id']}" == fn), None)
                    ph = _tr('正在运行智能体「{name}」…', name=a['name']) if a else ph
                if fn != 'update_plan':
                    yield sse('tool', {'text': ph})
                t0 = time.time()
                res, events = _call(user, tid, fn, args, allowed, agents, navx, fresh)
                for ev in events:
                    if ev[0] == 'card':
                        cards.append(ev[1])
                    if ev[0] == 'wrote':
                        receipts.append(ev[1])
                    if ev[0] == 'plan':
                        plan = ev[1]
                    yield sse(*ev)
                try:
                    assistant_ws.add_tool_result(tid, fn, args, res)
                except Exception:
                    pass
                content = T.dumps(res)
                corpus.append(content)
                steps.append({'tool': fn, 'phrase': ph, 'args': args, 'result': content[:3000], 'ms': int((time.time() - t0) * 1000),
                              'status': 'failed' if isinstance(res, dict) and (res.get('error') or res.get('refused')) else 'done'})
                msgs.append({'role': 'tool', 'tool_call_id': tc['id'], 'content': content})
        else:
            answer = answer or _tr('查询步骤太多，没能得出结论，请把问题问得具体一些。')
        from . import ai_blocks
        comp = ai_blocks.compose(answer, steps, '\n'.join(corpus), ctx_items)
        answer = comp['text']
        yield sse('answer', {'text': answer})
        if comp['blocks'] or comp['refs']:
            yield sse('blocks', {'blocks': comp['blocks'], 'refs': comp['refs'], 'replay': True})
            cards.append({'kind': 'blocks', 'blocks': comp['blocks'], 'refs': comp['refs']})
    except AiRefused as ex:              # 成本策略拒绝（今日额度用完…）：说清楚原因，菜单问题照样答
        from . import assistant_nav
        nav = assistant_nav.answer(user, text, navx) if (assistant_nav.is_nav(text) or assistant_nav.is_pack_question(text)) else {'kind': 'none'}
        answer = (answer + '\n\n' if answer else '') + str(ex) + ('\n\n' + nav['text'] if nav['kind'] != 'none' else '')
        yield sse('error', {'text': str(ex), 'code': ex.code})
        yield sse('answer', {'text': answer})
        if nav.get('pages'):
            yield sse('pages', {'items': nav['pages']})
            cards.append({'kind': 'pages', 'items': nav['pages']})
    except Exception as ex:
        answer = answer or _tr('出错了：{ex}', ex=ex)
        yield sse('error', {'text': _tr('大模型或查询出错：{ex}', ex=ex)})
    if plan:
        cards.append({'kind': 'plan', 'steps': plan.get('steps') or []})
    mid = _save_msg(tid, 'assistant', answer, steps=steps or None, receipts=receipts or None, cards=cards or None)
    with db.engine.begin() as c:
        db.insert(c, 'ai_log', {'user': user['username'], 'question': text, 'answer': answer,
                                'sqls': '\n'.join(s['args'].get('sql', '') for s in steps if s['tool'] == 'query_sql'), 'time': clock.now()}, raw=True)
    yield sse('done', {'message_id': mid, 'thread_id': tid, 'title': title, 'steps': steps})


def _call(user, tid, fn, args, allowed, agents, navx=None, fresh=()):
    """执行一个工具调用：返回 (给模型的结果, [界面事件])。拒绝和错误都作为结果返回给模型，不抛 500。
    navx = {'nav': 浏览器发来的菜单, 'synonyms': 同义词组, 'modules': 行业模板模块的菜单}（find_page / go_to_page / pack_changes 用，见 services/nav_search.py、assistant_nav.py）。
    fresh = 这一轮已经把图片发给模型看了的附件号。"""
    from ..agent import tools as T
    from . import ai_drafts, assistant_files, assistant_nav, assistant_ws, nav_search
    nav, syn = (navx or {}).get('nav') or None, (navx or {}).get('synonyms') or None
    try:
        if fn in T.DATA_TOOLS:
            return T.call(fn, args), []
        if fn in GENERIC:          # 通用写：任何实体 / 任何登记的动作 → 草稿（ai_generic.py）
            op, payload = generic_payload(fn, args)
            with db.engine.connect() as c:
                try:
                    p = ops.validate(c, op, payload)
                except ops.OpError as ex:
                    return {'error': _tr('检查没通过：{ex}', ex=ex), 'hint': _tr('按提示改正后再调用；字段名 / 动作名用 describe_entity 查。')}, []
            if not ai_drafts._can_request(user, op, p):
                return {'refused': _tr('当前角色没有这项操作的权限（{label}）。请告诉用户需要找有权限的人处理。', label=ops.OPS[op]['label'])}, []
            return {'ok': True, 'status': _tr('已生成动作草稿，等待用户审批（通过 / 修改后通过 / 驳回）；在用户通过之前不要说已经完成。'),
                    'draft_title': ops.OPS[op]['title'](p)}, [('propose', {'op': op, 'payload': p, 'summary': str(args.get('reason') or '')[:300]})]
        if fn == 'read_attachment':
            return assistant_files.read_attachment(tid, args, fresh), []
        if fn == 'map_attachment':
            return assistant_files.map_attachment(user, tid, args), []
        if fn == 'propose_import':
            r = assistant_files.propose_import(user, tid, args)
            if 'refused' in r:
                return r, []
            rep = r['report']
            return {'ok': True, 'status': _tr('已生成导入草稿，等待用户审批；审批通过才写入。'), 'summary': rep['summary'], 'target': rep['entity_label'],
                    'mapping': [f"{m['header']} -> {m['field_label']}" for m in rep['mapping'] if m['field']]}, \
                [('propose', {'op': 'import_attachment', 'payload': r['payload'], 'summary': str(args.get('reason') or '')[:300]})]
        if fn == 'pack_changes':
            from ..impl import packs
            q = str(args.get('pack') or '').strip()
            codes = [q] if q in packs.load_all() else assistant_nav.match_packs(q) if q else []
            if not codes:
                return {'note': _tr('没有点名模板或没有找到：下面是全部行业模板（applied = 已应用）'),
                        'packs': [{'code': k, 'name': packs.get(k).get('name'), 'applied': k in packs.applied_codes()} for k in packs.load_all()]}, []
            d = assistant_nav.pack_changes(codes[0], navx, user)
            pages = [{'path': m['path'], 'title': m['title'], 'menu': m['menu']} for m in d['module_menus']]
            return {**d, 'text': assistant_nav.pack_text(d)}, ([('pages', {'items': pages})] if pages else [])
        if fn == 'update_plan':
            steps = assistant_ws.clean_plan(args.get('steps'))
            if not steps:
                return {'error': _tr('steps 要是 [{text, status}] 列表')}, []
            assistant_ws.set_plan(tid, steps)
            return {'ok': True, 'steps': len(steps)}, [('plan', {'steps': steps})]
        if fn == 'find_page':
            hits = find_pages(user, str(args.get('q') or ''), nav, syn)
            if not hits:
                return {'count': 0, 'note': _tr('没有找到相关页面：如实告诉用户系统里没有这个页面，可以换个说法再查一次。')}, []
            return {'count': len(hits), 'pages': hits}, []
        if fn == 'go_to_page':
            path = str(args.get('path') or '/')
            label, err = page_allowed(user, path, nav)
            if err:
                # 地址是猜的：按地址和理由里的词找候选页面，让模型改用真实地址再开（演示时问“行业包设置”猜了 3 次 /settings/… 都失败）
                sugg = find_pages(user, ' '.join([str(args.get('reason') or ''), re.sub(r'[/_\-?=&]+', ' ', path)]), nav, syn, limit=4)
                return ({'refused': err, 'suggestions': sugg, 'hint': _tr('用 suggestions 里的 path 重新调用 go_to_page，不要再猜地址。')} if sugg else {'refused': err}), []
            ent = next((e for e in nav or [] if e['path'] == path.split('?')[0].rstrip('/')), None)
            menu = nav_search.menu_path(ent) if ent else label
            return {'ok': True, 'opened': label, 'menu': menu}, [('navigate', {'path': path, 'label': label, 'reason': args.get('reason') or ''})]
        if fn == 'list_approvals':
            from ..agent.api import approvals
            rows = approvals(status='pending', limit=20, run=0, user=user)
            return {'count': len(rows), 'items': [{'id': r['id'], 'title': r['title'], 'agent': r['agent_name'], 'role': r['role_label'], 'can_decide': r['can_decide']}
                                                  for r in rows]}, ([('card', {'kind': 'approvals', 'count': len(rows)})] if rows else [])
        if fn.startswith('propose_'):
            op = fn[len('propose_'):]
            if op not in ops.OPS:
                return {'refused': _tr('没有这个操作')}, []
            if op not in allowed or not auth.can_write(user, ops.OPS[op]['entity']):
                return {'refused': _tr('当前角色没有“{label}”的权限。请告诉用户需要找有权限的人处理。', label=ops.OPS[op]['label'])}, []
            with db.engine.connect() as c:
                try:
                    p = ops.validate(c, op, args)
                except ops.OpError as ex:
                    return {'error': _tr('检查没通过：{ex}', ex=ex)}, []
                st = ops.state_of(c, op, p)
            # 生成动作草稿（在 _demo_wrap 里落库，回放录制时也能生成）：显示改动前后对比，审批通过后才执行
            return {'ok': True, 'status': _tr('已生成动作草稿，等待用户审批（通过 / 修改后通过 / 驳回）；在用户通过之前不要说已经完成。'), 'preview': ops.preview(op, p)}, \
                [('propose', {'op': op, 'payload': p, 'summary': str(args.get('reason') or args.get('cause') or args.get('description') or '')[:300]})]
        if fn.startswith('run_agent_'):
            a = next((x for x in agents if f"run_agent_{x['id']}" == fn), None)
            if not a:
                return {'refused': _tr('这个智能体没有发布或不允许在聊天里调用')}, []
            return _run_agent(user, a, args)
        return {'error': _tr('没有这个工具：{fn}', fn=fn)}, []
    except Exception as ex:
        return {'error': str(ex)}, []


def _run_agent(user, a, args):
    from ..agent import engine as E
    from ..agent.api import run_detail
    v = a['version']
    inputs = {'query': args.get('query') or ''}
    rid = E.start_run(a['id'], v['dsl'], version=v['id'], mode='live', trigger='chat', inputs=inputs, user=user['username'], run_as=v['published_by'] or 'admin',
                      wait=120)
    d = run_detail(rid, user)
    reply = (d['output'] or {}).get('reply') or ''
    recs = (d['output'] or {}).get('receipts') or []
    pend = [x for x in d['approvals'] if x['status'] == 'pending']
    card = {'kind': 'agent_run', 'run_id': rid, 'agent_id': a['id'], 'agent_name': a['name'], 'status': d['status'], 'reply': reply[:4000], 'receipts': recs,
            'approval': {'id': pend[0]['id'], 'title': pend[0]['title']} if pend else None, 'error': d['error']}
    evs = [('card', card)] + [('wrote', r) for r in recs]
    res = {'status': d['status'], 'reply': reply[:6000], 'receipts': [r.get('text') for r in recs], 'error': d['error'],
           'waiting_approval': pend[0]['title'] if pend else None}
    if d['status'] in ('queued', 'running'):
        res['note'] = _tr('智能体还在运行，结果会显示在卡片里')
    return res, evs


# ---------------- 提交 ----------------
@router.post('/api/assistant/commit')
def commit(body: dict = Body(...), user=Depends(current_user)):
    tok = body.get('token') or ''
    t = read_token(tok)
    if not t:
        raise HTTPException(400, _tr('确认令牌无效'))
    if t['u'] != user['username']:
        raise HTTPException(403, _tr('这张确认卡不是你的'))
    if t['exp'] < time.time():
        raise HTTPException(400, _tr('确认卡已过期，请让助手重新检查'))
    op = t['op']
    if not auth.can_write(user, ops.OPS[op]['entity']):
        raise HTTPException(403, _tr('当前角色没有“{label}”的权限', label=ops.OPS[op]['label']))
    sig = tok.split('.')[-1]
    with db.engine.begin() as c:
        if c.execute(sa.select(audit_t.c.id).where((audit_t.c.kind == 'assistant_commit') & (audit_t.c.target == sig))).first():
            raise HTTPException(400, _tr('这张确认卡已经提交过了'))
        try:
            p = ops.validate(c, op, body.get('payload') or {})
        except ops.OpError as ex:
            raise HTTPException(400, str(ex))
        if ops.fingerprint(p) != t['fp']:
            raise HTTPException(409, _tr('提交的内容和检查过的不一致，请让助手重新检查'))
        if ops.state_of(c, op, p) != t['st']:
            raise HTTPException(409, _tr('相关数据在检查之后被改过了，请让助手重新检查'))
        from .. import context
        with context.source('ai'):                # AI 起草、用户确认后提交：审计来源记"AI"
            rec = ops.execute(c, op, p, user['name'] or user['username'], 'assistant')
        rec['op'] = op
        ops.audit(c, user['username'], 'assistant_commit', sig, {'op': op, 'payload': p, 'receipt': rec, 'thread': t.get('th')})
    if t.get('th'):
        try:
            _save_msg(int(t['th']), 'receipt', rec['text'], receipts=[rec] + (rec.get('extra') or []))
        except Exception:
            pass
    return {'ok': True, 'receipt': rec}
