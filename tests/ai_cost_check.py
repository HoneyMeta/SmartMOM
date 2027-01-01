"""AI cost control (1.1.0): python tests/ai_cost_check.py — offline, in-process, fake model, no network.

A defaults: master switch off; on-demand features default on, background (scheduled) features default off, MCP off; daily budget 300 / 400k;
  every feature has a kind.
B upgrade: an old switch record (no policy marker) with AI watch / automation on comes back with all background features off;
  saving writes the marker so the admin's later choice sticks.
C master off: no model call, AiRefused('off'), nothing counted.
D on-demand call (user scope): counted once with usage.total_tokens under its feature; LLM_CALLS also counts; usage stored in ai_usage.
E background: labelled calls (watch, scheduled daily report, scheduled skills, automation) go out only while that background
  feature is on, unlabelled ones only while bg_jobs is on; the background loop makes no model call while they are off.
F budget: calls limit and token limit refuse further calls with a clear message, llm_available() turns false, the admin gets one inbox
  notice, usage shows exceeded; raising the limit resumes; values are clamped.
G HTTP: a real request through the middleware counts as on-demand; /api/ai/usage; equipment explanations follow "ask";
  only admins change switches; the budget can be set over HTTP.
H no model call inside a write transaction (shift handover, start check, master-data exception): others can save while the model is thinking.
"""
import asyncio
import json
import os
import sys
import tempfile

sys.stdout.reconfigure(encoding='utf-8')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix='mom_aicost_')
for k in ('MOM_LLM_BASE_URL', 'MOM_LLM_API_KEY', 'MOM_LLM_MODEL', 'MES_LLM_BASE_URL', 'MES_LLM_API_KEY', 'MES_LLM_MODEL', 'MOM_DB', 'MES_DB', 'HM_DATA'):
    os.environ.pop(k, None)
os.environ.update({'MOM_DATA': TMP, 'MOM_DEMO': '1', 'MOM_DEMO_LANG': 'zh', 'MOM_LANG': 'zh', 'MOM_AI_FIXTURES': os.path.join(TMP, 'fixtures'),
                   # a configured (fake) model: nothing is ever sent anywhere (FakeLLM replaces ai._transport)
                   'MOM_LLM_BASE_URL': 'http://fake-llm.invalid/v1', 'MOM_LLM_API_KEY': 'test-key', 'MOM_LLM_MODEL': 'fake-model'})

from smartmom import auth, context, db, seed  # noqa: E402

db.init('sqlite:///' + os.path.join(TMP, 'mes.db').replace('\\', '/'))
seed.run()
from smartmom.app import build_app  # noqa: E402

APP = build_app()
import sqlalchemy as sa  # noqa: E402

from smartmom.services import ai, ai_budget, ai_switch  # noqa: E402

results = []


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, (str(detail)[:400] if (not cond and detail not in (None, '')) else ''), flush=True)
    return bool(cond)


def section(t):
    print('=====', t, flush=True)


def as_(name):
    """Act like a request from this user (AI scope = on-demand)."""
    context._ctx.set({'actor': auth.user_by_name(name), 'source': 'ui', 'ip': '127.0.0.1'})


def background():
    context._ctx.set({'source': 'system'})


def switches(**kw):
    ai_switch.save(kw)
    ai_switch._cache['v'] = None
    ai_budget.reset_cache()


class FakeLLM:
    """OpenAI-compatible fake: each call takes the next scripted step {'content': text, 'tokens': n} (default 'OK', 100 tokens)."""

    def __init__(self):
        self.calls, self.script, self.default = [], [], None          # default: fn(body) -> step

    def __call__(self, url, body, headers, timeout):
        self.calls.append(body)
        step = self.script.pop(0) if self.script else self.default(body) if self.default else {'content': 'OK'}
        return {'choices': [{'message': {'role': 'assistant', 'content': step.get('content') or ''}}],
                'usage': {'total_tokens': step.get('tokens', 100), 'prompt_tokens': 80, 'completion_tokens': 20}}


FAKE = FakeLLM()
ai._transport = FAKE


def asgi(method, path, body=None, who='admin'):
    """A real HTTP request through the whole middleware stack (no network): → (status, parsed body or text)."""
    hdrs = [(b'content-type', b'application/json'), (b'host', b'test'), (b'x-lang', b'zh-CN')]
    if who:
        hdrs.append((b'authorization', ('Bearer ' + auth.make_token(auth.user_by_name(who))).encode()))
    data = json.dumps(body).encode() if body is not None else b''
    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': method, 'scheme': 'http', 'path': path, 'raw_path': path.encode(),
             'query_string': b'', 'root_path': '', 'headers': hdrs, 'client': ('127.0.0.1', 50000), 'server': ('test', 80)}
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


section('A defaults')
ai_switch._cache['v'] = None
v = ai_switch.get()
ok('master switch off by default', v['global'] is False, v)
ok('on-demand features on by default (ask, daily, kb, agents, skills)', all(v['features'][k] for k in ('ask', 'daily', 'kb', 'agents', 'skills')), v['features'])
bg = [k for k, _, _ in ai_switch.FEATURES if ai_switch.kind_of(k) == 'background']
ok('background features: watch / automation / daily_auto / skills_schedule / bg_jobs',
   set(bg) == {'watch', 'automation', 'daily_auto', 'skills_schedule', 'bg_jobs'}, bg)
ok('background features off by default', not any(v['features'][k] for k in bg), {k: v['features'][k] for k in bg})
ok('MCP off by default', v['features']['mcp'] is False)
ok('daily budget defaults 300 calls / 400k tokens', v['budget'] == {'calls': 300, 'tokens': 400000}, v['budget'])
st = ai_switch.status()
ok('status: every feature labelled with a kind', all(x['kind'] in ('demand', 'background', 'local') for x in st['labels']), st['labels'][:3])
ok('status: background warning text', '持续消耗额度' in st['bg_warning'], st['bg_warning'])
ok('status: usage block', set(st['usage']) >= {'calls', 'tokens', 'limits', 'exceeded', 'reason'}, st['usage'])

section('B upgrade of an old switch record')
with db.engine.begin() as c:
    db.set_setting(c, 'ai_switches', json.dumps({'global': True, 'features': {'ask': True, 'watch': True, 'automation': True, 'daily': False}}))
ai_switch._cache['v'] = None
v = ai_switch.get()
ok('old record: background features forced off', not v['features']['watch'] and not v['features']['automation'], v['features'])
ok('old record: on-demand choices kept (ask on, daily off)', v['features']['ask'] and not v['features']['daily'])
switches(features={'watch': True, 'daily': True})
v = ai_switch.get()
ok('after saving: policy marker written, admin choice sticks', v['features']['watch'] is True and v['policy'] == 2, v)
switches(features={'watch': False})

section('C master off')
switches(**{'global': False})
as_('admin')
n0 = len(FAKE.calls)
ok('llm_available() false with the master switch off', not ai.llm_available())
try:
    ai.llm_chat([{'role': 'user', 'content': 'hi'}])
    ok('master off refuses', False)
except ai_budget.AiRefused as ex:
    ok('master off refuses with code off', ex.code == 'off', ex)
ok('master off: no model call, nothing counted', len(FAKE.calls) == n0 and ai_budget.usage()['calls'] == 0, ai_budget.usage())

section('D on-demand call is counted')
switches(**{'global': True})
u0 = ai_budget.usage()
calls0 = ai.LLM_CALLS['n']
FAKE.script = [{'content': 'hello', 'tokens': 321}]
with ai.scope('user', 'kb'):
    msg, tk = ai.llm_chat([{'role': 'user', 'content': 'hi'}])
u1 = ai_budget.usage()
ok('on-demand call goes through', msg['content'] == 'hello' and tk == 321, (msg, tk))
ok('counted once with total_tokens', u1['calls'] == u0['calls'] + 1 and u1['tokens'] == u0['tokens'] + 321, (u0, u1))
ok('counted under its feature', (u1['by'].get('kb') or {}).get('tokens', 0) >= 321, u1['by'])
ok('LLM_CALLS counter too', ai.LLM_CALLS['n'] == calls0 + 1)
FAKE.script = [{'content': 'x', 'tokens': 10}]
r = ai.chat_once('hi')                     # the other entry point (_post) goes through the same place
ok('chat_once counted too (request context = on-demand "ask")', ai_budget.usage()['calls'] == u1['calls'] + 1 and r == 'x'
   and (ai_budget.usage()['by'].get('ask') or {}).get('calls') == 1, ai_budget.usage())
with db.engine.connect() as c:
    row = c.execute(sa.text('SELECT calls, tokens FROM ai_usage')).first()
ok('usage persisted in ai_usage', row is not None and row[0] >= 2 and row[1] >= 331, row)

section('E background calls')
background()
n0 = len(FAKE.calls)
ok('unlabelled background code: llm_available() false', not ai.llm_available())
try:
    ai.chat_once('from a loop')
    ok('unlabelled background call refused', False)
except ai_budget.AiRefused as ex:
    ok('unlabelled background call refused (code background)', ex.code == 'background', ex)
switches(features={'bg_jobs': True})
ok('unlabelled background code: allowed while bg_jobs is on', ai.llm_available())
with ai.scope('background', 'watch'):
    ok('bg_jobs does not open a labelled feature (watch stays refused)', not ai.llm_available())
switches(features={'bg_jobs': False})
ok('unlabelled background code refused again after switching bg_jobs off', not ai.llm_available())
with ai.scope('background', 'watch'):
    ok('AI watch scope with watch off: refused', not ai.llm_available())
switches(features={'watch': True})
with ai.scope('background', 'watch'):
    ok('AI watch scope with watch on: allowed', ai.llm_available())
    FAKE.script = [{'content': 'watch note', 'tokens': 50}]
    ok('background call goes through when its feature is on', ai.chat_once('x') == 'watch note')
ok('background usage counted under watch', (ai_budget.usage()['by'].get('watch') or {}).get('calls') == 1, ai_budget.usage()['by'])
switches(features={'watch': False})
ok('only the one allowed background call reached the model', len(FAKE.calls) == n0 + 1)
with ai.scope('background', 'skills_schedule'):
    ok('scheduled skills refused while skills_schedule is off', not ai.llm_available())
with ai.scope('background', 'automation'):
    ok('automatic agent / automation runs refused while automation is off', not ai.llm_available())
from smartmom.services import ai_daily, ai_plus  # noqa: E402
with db.engine.begin() as c:
    db.set_setting(c, 'daily_schedule', json.dumps({'enabled': True, 'time': '00:00', 'target': 'today'}))
n0 = len(FAKE.calls)
ai_plus._state.update(auto=0.0, watch=0.0, daily=0.0)
ai_plus._bg_once()                        # automation tick + (watch off) + scheduled daily report
ok('background loop with background AI off: no model call', len(FAKE.calls) == n0, len(FAKE.calls) - n0)
with db.engine.connect() as c:
    sched = json.loads(db.setting(c, 'daily_schedule') or '{}')
ok('scheduled daily report still ran (rule-based, no model)', bool(sched.get('last_run')), sched)

section('F daily budget')
as_('admin')
cur = ai_budget.usage()
switches(budget={'calls': cur['calls'] + 2, 'tokens': 400000})
FAKE.script = [{'content': 'a', 'tokens': 5}, {'content': 'b', 'tokens': 5}]
with ai.scope('user', 'ask'):
    ai.chat_once('1')
    ai.chat_once('2')
    ok('at the limit: llm_available() false', not ai.llm_available())
    n0 = len(FAKE.calls)
    try:
        ai.chat_once('3')
        ok('over the call limit refused', False)
    except ai_budget.BudgetExceeded as ex:
        ok('over the call limit: clear message', '上限' in str(ex) and '明天自动恢复' in str(ex), ex)
    try:
        ai.chat_once('4')
    except ai_budget.BudgetExceeded:
        pass
    ok('refused calls never reach the model', len(FAKE.calls) == n0)
    ok('rule-based answers say why there is no AI', '上限' in ai.rule_answer('今天产量多少'), ai.rule_answer('今天产量多少')[-120:])
u = ai_budget.usage()
ok('usage shows exceeded + reason + refused count', u['exceeded'] and u['reason'] and u['refused'] >= 2, u)
with db.engine.connect() as c:
    notes = db.rows(c, 'notice', to_role='admin')
ok('admin gets exactly one inbox notice for the day', len([n for n in notes if '额度' in (n['title'] or '')]) == 1, [n['title'] for n in notes][-3:])
switches(budget={'calls': 100000, 'tokens': u['tokens'] + 1000})
FAKE.script = [{'content': 'big', 'tokens': 1500}]
with ai.scope('user', 'ask'):
    ok('raising the call limit resumes', ai.llm_available())
    ai.chat_once('5')
    ok('token limit reached after a big call', not ai.llm_available() and 'token' in (ai_budget.exceeded_reason() or ''), ai_budget.exceeded_reason())
switches(budget={'calls': 0, 'tokens': 5})
ok('budget values are clamped', ai_switch.budget() == {'calls': 1, 'tokens': 1000}, ai_switch.budget())
switches(budget={'calls': 100000, 'tokens': 200000000})

section('G HTTP')
switches(**{'global': True})
FAKE.script = [{'content': '今天一切正常。', 'tokens': 77}]
before = (ai_budget.usage()['by'].get('ask') or {}).get('calls', 0)
st, j = asgi('POST', '/api/ai/ask', {'q': '今天怎么样'})
ok('POST /api/ai/ask through the middleware works', st == 200 and j.get('llm') is True, (st, j))
ok('...and is counted as on-demand "ask"', (ai_budget.usage()['by'].get('ask') or {}).get('calls', 0) == before + 1, ai_budget.usage()['by'])
st, j = asgi('GET', '/api/ai/usage')
ok('GET /api/ai/usage', st == 200 and 'today' in j and isinstance(j['history'], list) and j['history'], (st, j))
st, j = asgi('GET', '/api/ai/switches')
ok('GET /api/ai/switches shows usage and budget', st == 200 and 'usage' in j and j['budget']['calls'] == 100000, (st, j))
ok('equipment explanations follow the on-demand "ask" switch', ai_switch.route_features('GET', '/api/ai/explain/1') == ('ask',)
   and ai_switch.route_features('GET', '/api/ai/watch/findings') == ('watch',))
st, j = asgi('PUT', '/api/ai/switches', {'global': True}, who='operator')
ok('only admins change switches', st == 403, (st, j))
st, j = asgi('PUT', '/api/ai/switches', {'budget': {'calls': 123}})
ok('admin sets the daily budget over HTTP', st == 200 and j['budget']['calls'] == 123, (st, j.get('budget') if isinstance(j, dict) else j))
switches(**{'global': False})
st, j = asgi('POST', '/api/ai/ask', {'q': '今天怎么样'})
ok('master switch off: the ask API answers 403 ai_disabled', st == 403 and j.get('code') == 'ai_disabled', (st, j))

section('H nobody waits for the model with the database locked')
import sqlite3  # noqa: E402
import time  # noqa: E402
from smartmom import crud  # noqa: E402
from smartmom.mes_ext import floor, people  # noqa: E402
switches(**{'global': True}, budget={'calls': 100000, 'tokens': 200_000_000})
adm, free = as_('admin'), []


def _slow(body):
    k = sqlite3.connect(db.engine.url.database, timeout=0.2)          # can somebody else save something while the model is thinking?
    try:
        k.execute('BEGIN IMMEDIATE')
        k.rollback()
        free.append(True)
    except sqlite3.OperationalError:
        free.append(False)
    finally:
        k.close()
    return {'content': '润色后的摘要'}


def row(ent, rid):
    with db.engine.connect() as c:
        return db.get(c, ent, rid)


def until(fn, sec=6):
    t = time.time()
    while time.time() - t < sec:
        if fn():
            return True
        time.sleep(.1)


FAKE.script, FAKE.default = [], _slow
with db.engine.connect() as c:
    e1, e2 = [x['id'] for x in db.rows(c, 'employee')[:2]]
new = lambda **k: people.handover_create({'workstations': 'WS-CNC1', 'from_emp': e1, 'to_emp': e2, 'submit': True, 'prefill': False, 'items': [{'kind': 'task', 'content': '接着做'}], **k}, adm)['id']
h = new()
ok('handover submit answers at once with the rule text', '接着做' in row('shift_handover', h)['summary'] and not free, row('shift_handover', h)['summary'])
ok('the model rewrites it afterwards, nothing locked meanwhile', until(lambda: row('shift_handover', h)['summary'] == '润色后的摘要') and free == [True], (row('shift_handover', h)['summary'], free))
h = new()
with db.engine.begin() as c:
    db.update(c, 'shift_handover', h, {'summary': '人改过的'}, raw=True)
ok('a text somebody changed in between is kept', until(lambda: len(free) == 2) and (time.sleep(.5) or row('shift_handover', h)['summary'] == '人改过的'), row('shift_handover', h)['summary'])
h = new(summary='触摸屏写好的')
ok('a ready summary is used as it is, no model call', row('shift_handover', h)['summary'] == '触摸屏写好的' and (time.sleep(1.5) or len(free) == 2), free)
r = people.handover_summary(h, adm)
ok('rewrite on request: the model answers, nothing locked', r == {'summary': '润色后的摘要', 'by': 'ai'} and free[-1] and len(free) == 3 and row('shift_handover', h)['summary'] == '润色后的摘要', (r, free))
with db.engine.begin() as c:
    sc = db.insert(c, 'start_check', {'station': 'WS-CNC1', 'time': db.clock.now(), 'result': 'fail', 'items': [{'key': 'people', 'name': '人员', 'status': 'fail', 'detail': '没有资质'}]}, raw=True)
    x = db.insert(c, 'mdm_exception', {'etype': 'other', 'target': 'T', 'reason': 'r', 'status': 'open'}, raw=True)
r = floor.precheck_explain(sc, adm)
ok('start check explanation: nothing locked', r['by'] == 'ai' and free == [True] * 4 and row('start_check', sc)['explain'] == '润色后的摘要', (r, free))
crud.do_action('mdm_exception', x, 'assign', body={}, user=adm)
ok('exception assign: rule hint first, rewritten afterwards', row('mdm_exception', x)['suggest'] != '润色后的摘要' and until(lambda: row('mdm_exception', x)['suggest'] == '润色后的摘要') and all(free), (row('mdm_exception', x), free))
k = sqlite3.connect(db.engine.url.database, timeout=0.2)
k.execute('BEGIN IMMEDIATE')
import threading  # noqa: E402
threading.Thread(target=ai_budget._bump, args=(1, 1), daemon=True).start()
time.sleep(.3)
t = time.time()
ai_budget.usage()
ok('asking for today\'s usage does not queue behind a waiting writer', time.time() - t < 1, time.time() - t)
k.rollback()
k.close()

bad = [n for n, c in results if not c]
print(('FAILED ' + str(len(bad)) + ': ' + '; '.join(bad[:10])) if bad else f'ALL PASS {len(results)}')
sys.exit(1 if bad else 0)
