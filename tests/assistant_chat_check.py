"""Assistant multi-turn conversation (C1): python tests/assistant_chat_check.py — offline, scripted fake model.

A turn 1 with an attachment: the model sees a one-line summary (never the file), plans the work (update_plan → plan event), reads the
  table, maps it, drafts the import (draft event); the turn is counted in the usage.
B the user approves the draft → the receipt is saved in the conversation and the working set has the imported customers.
C turn 2 "把刚才那批客户的结算方式都改成现款": the model context carries the working set (ids) and the approval receipt, the model drafts a
  batch update on exactly those records → approved → applied.
D images: with a vision model the attached image goes to the model once, as an image part; without vision the model is told to ask.
E budget reached mid-conversation: the turn ends with a clear "daily limit" message (error event code budget), no model call.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from assistant_testlib import (FAKE, ai_budget, as_, chat, customer_xlsx, db, finish, ok, section, switches, system_text, tool_results,  # noqa: E402
                               user)

import base64  # noqa: E402
import io  # noqa: E402

from smartmom.services import ai_drafts, assistant_files as AF, assistant_ws  # noqa: E402

switches(**{'global': True}, budget={'calls': 100000, 'tokens': 200000000})
ADMIN = as_('admin')
f = AF.upload({'filename': '客户清单原始.xlsx', 'data': base64.b64encode(customer_xlsx()).decode()}, ADMIN)
tid, fid = f['thread_id'], f['id']

section('A turn 1: attachment → plan → read → map → draft import')
PLAN = [{'text': '读附件', 'status': 'doing'}, {'text': '对列并校验', 'status': 'todo'}, {'text': '起草导入', 'status': 'todo'}]
FAKE.script = [
    {'tools': [('update_plan', {'steps': PLAN})]},
    {'tools': [('read_attachment', {})]},
    {'tools': [('map_attachment', {'entity': 'customer'})]},
    {'tools': [('propose_import', {'entity': 'customer', 'skip_errors': True, 'reason': '用户要求导入'}),
               ('update_plan', {'steps': [dict(s, status='done') for s in PLAN]})]},
    {'content': '已起草导入草稿：新增 2 个客户，4 行有问题已跳过，请审批。'},
]
n0, u0 = len(FAKE.calls), ai_budget.usage()['calls']
ev = chat('admin', '把这个表里的客户导进系统', thread_id=tid, files=[fid])
kinds = [e for e, _ in ev]
first = FAKE.calls[n0]
sysmsg = system_text(first)
umsg = [m for m in first['messages'] if m['role'] == 'user'][-1]['content']
ok('model sees the attachment summary line', '客户清单原始.xlsx' in sysmsg and 'read_attachment' in sysmsg, sysmsg[-600:])
ok('…but never the file contents', '苏州精密机械' not in json.dumps(first, ensure_ascii=False), '')
ok('user turn mentions the attached file', '客户清单原始.xlsx' in umsg, umsg)
ok('plan event with steps', any(e == 'plan' and len(d['steps']) == 3 for e, d in ev), [d for e, d in ev if e == 'plan'])
ok('progress phrases for the tools', any(e == 'tool' and '附件' in d['text'] for e, d in ev), [d for e, d in ev if e == 'tool'])
tr = tool_results(FAKE.calls[n0 + 2])
ok('read_attachment result reached the model (rows, columns)', tr and tr[-1].get('rows') and tr[-1].get('columns'), str(tr)[:300])
dr = next((d for e, d in ev if e == 'draft'), None)
ok('draft event: import draft', dr and dr['op'] == 'import_attachment' and dr['status'] == 'pending', dr)
ok('answer + done', 'answer' in kinds and kinds[-1] == 'done', kinds)
ok('5 model calls counted for this turn', ai_budget.usage()['calls'] == u0 + 5, (u0, ai_budget.usage()['calls']))
st = assistant_ws.get_state(tid)
ok('plan saved on the conversation (all done)', all(s['status'] == 'done' for s in (st.get('plan') or {}).get('steps') or []) and st.get('plan'), st.get('plan'))

section('B approve → receipt in the conversation, working set updated')
as_('admin')
out = ai_drafts.decide(dr['id'], 'approve', None, '', ADMIN)
ok('approved', out['status'] == 'approved', out)
with db.engine.connect() as c:
    a, b = db.get(c, 'customer', code='CU-001'), db.get(c, 'customer', code='CU-002')
    rec = db.rows(c, 'assistant_message', thread=tid, role='receipt') if 'assistant_message' in db.TABLES else None
ok('customers created', a and b)
ws = assistant_ws.prompt_text(tid)
ok('working set: imported batch with both ids', f'{a["id"]}' in ws and f'{b["id"]}' in ws and '导入' in ws, ws)

section('C turn 2: "刚才那批" → batch update on exactly those ids')


def update_from_ws(body):
    s = system_text(body)
    m = re.search(r'\[导入\][^\n]*ids=\[([\d, ]+)\]', s)
    ids = [x.strip() for x in m.group(1).split(',')] if m else []
    return {'tools': [('propose_update', {'entity': 'customer', 'records': ids, 'values': {'pay_type': '现款'}, 'reason': '用户要求'})]}


FAKE.script = [update_from_ws, {'content': '已起草：把这 2 个客户的结算方式改成现款，请审批。'}]
n0 = len(FAKE.calls)
ev = chat('admin', '把刚才那批客户的结算方式都改成现款', thread_id=tid)
body = FAKE.calls[n0]
ok('context has the working set', 'ids=' in system_text(body) and '刚才那批' in system_text(body) or 'ids=' in system_text(body), system_text(body)[:400])
ok('context has the approval receipt from turn 1', '已审批' in system_text(body) and '新增 2' in system_text(body), system_text(body)[-500:])
ok('context has the earlier turn', any(m['role'] == 'user' and '导进系统' in (m['content'] if isinstance(m['content'], str) else '') for m in body['messages']))
dr2 = next((d for e, d in ev if e == 'draft'), None)
ok('batch update draft on the 2 imported customers', dr2 and dr2['op'] == 'entity_batch' and len(dr2['payload']['items']) == 2, dr2)
ai_drafts.decide(dr2['id'], 'approve', None, '', ADMIN)
with db.engine.connect() as c:
    ok('approved → both changed to cash', db.get(c, 'customer', code='CU-001')['pay_type'] == 'cash' and db.get(c, 'customer', code='CU-002')['pay_type'] == 'cash')

section('D images')
from PIL import Image  # noqa: E402
buf = io.BytesIO()
Image.new('RGB', (1600, 900), (20, 120, 200)).save(buf, 'PNG')
img = AF.upload({'filename': '铭牌.png', 'data': base64.b64encode(buf.getvalue()).decode(), 'thread_id': tid}, ADMIN)
os.environ['MOM_LLM_VISION'] = '1'
FAKE.script = [{'content': '图上是一块蓝色的牌子。'}]
n0 = len(FAKE.calls)
chat('admin', '图上写的什么', thread_id=tid, files=[img['id']])
u = [m for m in FAKE.calls[n0]['messages'] if m['role'] == 'user'][-1]['content']
ok('vision model: image sent once as an image part (downscaled JPEG)', isinstance(u, list) and any(p.get('type') == 'image_url' and p['image_url']['url'].startswith('data:image/jpeg')
                                                                                                    for p in u), str(u)[:200])
FAKE.script = [{'content': '好的'}]
n0 = len(FAKE.calls)
chat('admin', '继续', thread_id=tid)
u = [m for m in FAKE.calls[n0]['messages'] if m['role'] == 'user'][-1]['content']
ok('…not sent again in later turns', isinstance(u, str), str(u)[:200])
os.environ['MOM_LLM_VISION'] = '0'
FAKE.script = [{'tools': [('read_attachment', {'file': img['id']})]}, {'content': '请描述一下图片。'}]
n0 = len(FAKE.calls)
chat('admin', '看看这张图', thread_id=tid, files=[img['id']])
tr = tool_results(FAKE.calls[n0 + 1])
ok('no vision, no OCR: tool tells the model to ask the user', tr and 'OCR' in (tr[-1].get('note') or ''), tr)
os.environ.pop('MOM_LLM_VISION', None)

section('D2 through HTTP (SSE): the model call counts as on-demand')
from assistant_testlib import asgi, sse_events  # noqa: E402
before = dict(ai_budget.usage()['by'])
FAKE.script = [{'content': '你好，我在。', 'tokens': 33}]
st, txt = asgi('POST', '/api/assistant/chat', {'text': '你好', 'nav': [], 'nav_modules': {}})
evs = sse_events([txt]) if isinstance(txt, str) else []
ok('POST /api/assistant/chat streams an answer', st == 200 and any(e == 'answer' and '你好' in d['text'] for e, d in evs), (st, str(txt)[:300]))
after = ai_budget.usage()['by']
ok('…counted under "ask" (scope survives the streaming response), not refused as background',
   (after.get('ask') or {}).get('calls', 0) == (before.get('ask') or {}).get('calls', 0) + 1, (before, after, [(e, str(d)[:120]) for e, d in evs]))

section('E budget reached mid-conversation')
switches(budget={'calls': ai_budget.usage()['calls']})
n0 = len(FAKE.calls)
ev = chat('admin', '再查一下今天的产量', thread_id=tid)
err = next((d for e, d in ev if e == 'error'), {})
ans = next((d['text'] for e, d in ev if e == 'answer'), '')
ok('budget: offline answer says the daily limit is reached', '上限' in ans and len(FAKE.calls) == n0, (ans, err))
switches(budget={'calls': 100000})
_ = user
finish()
