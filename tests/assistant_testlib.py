"""Shared setup for the offline AI checks (ai_cost_check, assistant_*_check): a throwaway demo database, the app, a fake model.

Import this module first (it sets the environment before smartmom is imported). No network: the model is replaced by FakeLLM through
smartmom.services.ai._transport — the only place that does HTTP to a model — so the real policy / budget / counting code still runs.
"""
import asyncio
import json
import os
import sys
import tempfile

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix='hm_c1_')
os.environ['MOM_DATA'] = TMP
os.environ['MOM_DEMO'] = '1'
os.environ['MOM_DEMO_LANG'] = 'zh'
os.environ['MOM_LANG'] = 'zh'
os.environ['MOM_AI_FIXTURES'] = os.path.join(TMP, 'fixtures')
for k in ('MOM_LLM_BASE_URL', 'MOM_LLM_API_KEY', 'MOM_LLM_MODEL', 'MOM_DB', 'MOM_AI_DEMO_UI', 'MOM_LLM_VISION', 'MOM_OCR_URL', 'HM_DATA', 'MES_DB'):
    os.environ.pop(k, None)
# a configured (fake) model: llm_cfg reads these; nothing is ever sent anywhere (FakeLLM replaces the transport)
os.environ['MOM_LLM_BASE_URL'] = 'http://fake-llm.invalid/v1'
os.environ['MOM_LLM_API_KEY'] = 'test-key'
os.environ['MOM_LLM_MODEL'] = 'fake-model'

from smartmom import auth, context, db, seed  # noqa: E402

db.init('sqlite:///' + os.path.join(TMP, 'mes.db').replace('\\', '/'))
seed.run()
from smartmom.app import build_app  # noqa: E402

APP = build_app()
from smartmom.services import ai, ai_budget, ai_switch  # noqa: E402

results = []


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, (str(detail)[:500] if (not cond and detail not in (None, '')) else ''), flush=True)
    return bool(cond)


def section(t):
    print('=====', t, flush=True)


def finish():
    bad = [n for n, c in results if not c]
    print(('FAILED ' + str(len(bad)) + ': ' + '; '.join(bad[:10])) if bad else f'ALL PASS {len(results)}')
    sys.exit(1 if bad else 0)


USERS = {}


def user(name):
    if name not in USERS:
        USERS[name] = auth.user_by_name(name)
    return USERS[name]


def as_(name):
    """Act like a request from this user (audit / permission checks / AI scope = on-demand)."""
    context._ctx.set({'actor': user(name), 'source': 'ui', 'ip': '127.0.0.1'})
    return user(name)


def background():
    context._ctx.set({'source': 'system'})


def switches(**kw):
    ai_switch.save(kw)
    ai_switch._cache['v'] = None
    ai_budget.reset_cache()


class FakeLLM:
    """OpenAI-compatible fake: each call takes the next scripted step (dict or fn(body) -> dict):
    {'content': text} or {'tools': [(name, args), ...]}; 'tokens' = usage.total_tokens (default 100)."""

    def __init__(self):
        self.calls, self.script, self.default = [], [], {'content': 'OK'}

    def __call__(self, url, body, headers, timeout):
        self.calls.append(body)
        step = self.script.pop(0) if self.script else self.default
        if callable(step):
            step = step(body)
        msg = {'role': 'assistant', 'content': step.get('content') or ''}
        if step.get('tools'):
            msg['tool_calls'] = [{'id': f'call{len(self.calls)}_{i}', 'type': 'function', 'function': {'name': n, 'arguments': json.dumps(a, ensure_ascii=False)}}
                                 for i, (n, a) in enumerate(step['tools'])]
        return {'choices': [{'message': msg}], 'usage': {'total_tokens': step.get('tokens', 100), 'prompt_tokens': 80, 'completion_tokens': 20}}

    def last_messages(self):
        return self.calls[-1]['messages'] if self.calls else []


FAKE = FakeLLM()
ai._transport = FAKE


def tool_results(body):
    """Tool messages in a model request: [(name-less) content dicts], newest last."""
    out = []
    for m in body.get('messages') or []:
        if m.get('role') == 'tool':
            try:
                out.append(json.loads(m['content']))
            except ValueError:
                out.append({'raw': m['content']})
    return out


def system_text(body):
    return '\n'.join(m['content'] for m in body.get('messages') or [] if m.get('role') == 'system' and isinstance(m.get('content'), str))


def sse_events(chunks):
    """SSE text chunks → [(event, data)]."""
    out = []
    for ch in chunks:
        for block in ch.split('\n\n'):
            ev, data = None, None
            for line in block.splitlines():
                if line.startswith('event: '):
                    ev = line[7:]
                elif line.startswith('data: '):
                    data = json.loads(line[6:])
            if ev:
                out.append((ev, data))
    return out


def chat(name, text, **body):
    """One assistant turn as `name` (offline, through chat_events): → [(event, data)]."""
    from smartmom.services import assistant
    as_(name)
    with ai.scope('user', 'ask'):
        return sse_events(list(assistant.chat_events({'text': text, **body}, user(name))))


def asgi(method, path, body=None, who='admin', query=''):
    """A real HTTP request through the whole middleware stack (no network, no httpx): → (status, parsed body or text)."""
    hdrs = [(b'content-type', b'application/json'), (b'host', b'test'), (b'x-lang', b'zh-CN')]
    if who:
        hdrs.append((b'authorization', ('Bearer ' + auth.make_token(user(who))).encode()))
    data = json.dumps(body).encode() if body is not None else b''
    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': method, 'scheme': 'http', 'path': path, 'raw_path': path.encode(),
             'query_string': query.encode(), 'root_path': '', 'headers': hdrs, 'client': ('127.0.0.1', 50000), 'server': ('test', 80)}
    out = {'status': None, 'body': b''}
    state = {'sent': False}

    async def receive():
        if not state['sent']:
            state['sent'] = True
            return {'type': 'http.request', 'body': data, 'more_body': False}
        await asyncio.sleep(3600)
        return {'type': 'http.disconnect'}

    async def send(msg):
        if msg['type'] == 'http.response.start':
            out['status'] = msg['status']
        elif msg['type'] == 'http.response.body':
            out['body'] += msg.get('body', b'')

    asyncio.run(APP(scope, receive, send))
    txt = out['body'].decode('utf-8', 'replace')
    try:
        return out['status'], json.loads(txt)
    except ValueError:
        return out['status'], txt


def customer_xlsx():
    """A messy customer list: title row, merged two-row header (English + Chinese), 6 rows (4 with problems), totals row, footer note, 2nd sheet."""
    import io
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = '客户清单'
    ws['A1'] = '华东区客户清单（2026 年 11 月）'
    ws.merge_cells('A1:G1')
    for cell, v, rng in (('A3', 'Customer Code', 'A3:A4'), ('B3', 'Customer Name', 'B3:B4'), ('C3', '联系方式', 'C3:D3'), ('E3', '结算方式', 'E3:E4'),
                         ('F3', '信用额度 元', 'F3:F4'), ('G3', '账期 天', 'G3:G4')):
        ws[cell] = v
        ws.merge_cells(rng)
    ws['C4'], ws['D4'] = '电话', 'Address'
    rows = [('CU-001', '苏州精密机械', '0912000001', '苏州市', '月结', 500000, None),
            ('CU-002', 'Bright Metal Co., Ltd.', '0912000002', 'Ningbo', '现款', 200000, None),
            ('CU-003', '宁波汽配', '0912000003', '宁波', '季结', 100000, None),
            ('CU-004', '温州五金', '0912000004', '温州', '月结', 'abc', None),
            ('CU-001', '重复的一行', '0912000009', '苏州市', '月结', 1, None),
            ('CU-005', '昆山注塑', '0912000005', '昆山市', '月结', 300000, '一个月')]
    for i, r in enumerate(rows, 5):
        for j, v in enumerate(r, 1):
            ws.cell(i, j, v)
    ws.cell(11, 1, '合计')
    ws.cell(11, 6, 1100001)
    ws.cell(13, 1, '制表人：王工')
    ws2 = wb.create_sheet('填写说明')
    ws2['A1'] = '结算方式填 月结 / 现款'
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
