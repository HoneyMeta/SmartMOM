"""Assistant navigation answers (C1): python tests/assistant_nav_check.py — offline, fake model.

Regression: "新增的行业模板中的装配都在哪些菜单中" got nothing useful, and in demo replay any unrecorded question was
answered with an unrelated rule-based KPI line ("今天浇注 0、入库 0…").
A rule answers (no model): the assembly template has no menus of its own → its data is listed with the existing menus it lands in;
  a template with menus (foundry) lists them; "X 在哪个菜单"; "应用行业模板后哪些菜单变了" without naming one; English question.
B AI off: the chat answers navigation questions from the menu and says AI is off (no KPI filler, no model call).
C AI on, model not configured: navigation still answered; KPI questions get the rule KPIs with the reason; anything else says what works.
D demo replay: unrecorded question → "not recorded" + the recorded questions as clickable suggestions (never the KPI line);
  recorded question replays; navigation questions are answered live; /api/ai/ask in demo mode the same.
E AI on: the model gets find_page / pack_changes and the answer carries the right menu locations; pack_changes sends page chips.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from assistant_testlib import FAKE, ai, ai_switch, as_, asgi, chat, finish, ok, section, switches, tool_results, user  # noqa: E402

from smartmom import i18n  # noqa: E402
from smartmom.services import ai_demo, assistant, assistant_nav  # noqa: E402

NAV = [
    {'path': '/impl/packs', 'label': '行业模板', 'group': '系统', 'kw': 'hymb pack 行业 模板'},
    {'path': '/impl/reports', 'label': '报表设计器', 'group': '系统', 'kw': 'report 报表'},
    {'path': '/e/process', 'label': '工序', 'group': '主数据', 'kw': 'gx process'},
    {'path': '/e/workshop', 'label': '车间', 'group': '主数据', 'kw': 'cj'},
    {'path': '/e/equipment', 'label': '设备台账', 'group': '设备', 'kw': 'sb'},
    {'path': '/e/device_template', 'label': '设备型号', 'group': '设备', 'kw': ''},
    {'path': '/e/maint_plan', 'label': '点检保养计划', 'group': '设备', 'kw': ''},
    {'path': '/e/defect_code', 'label': '缺陷代码', 'group': '质量', 'kw': 'qxdm'},
    {'path': '/e/insp_template', 'label': '检验模板', 'group': '质量', 'kw': 'jymb'},
    {'path': '/e/kb_doc', 'label': '知识库', 'group': '智能', 'kw': 'sop'},
    {'path': '/quality/spc', 'label': 'SPC 分析', 'group': '质量', 'kw': 'spc cpk'},
    {'path': '/e/work_order', 'label': '工单', 'group': '生产', 'kw': 'gd'},
]
MODULES = {'foundry': [{'path': '/foundry/heats', 'label': '炉次分析', 'group': '质量'}, {'path': '/e/heat', 'label': '炉次', 'group': '质量'}]}
BODY = {'nav': NAV, 'nav_synonyms': [['行业模板', '行业包', '行业套件']], 'nav_modules': MODULES}
NAVX = assistant_nav.navx_of(BODY)
ADMIN = user('admin')
Q_ASM = '新增的行业模板中的装配都在哪些菜单中'

section('A rule answers')
r = assistant_nav.answer(ADMIN, Q_ASM, NAVX)
t = r['text']
ok('assembly question → pack answer for "assembly"', r['kind'] == 'pack' and r['packs'][0]['code'] == 'assembly', (r['kind'], [p['code'] for p in r['packs']]))
ok('says the template has no menus of its own', '自带菜单：没有' in t, t[:300])
for need in ('工序 8 条', '主数据 › 工序', '缺陷代码', '质量 › 缺陷代码', '质量 › 检验模板', '智能 › 知识库', '系统 › 报表设计器', '设备 › 设备台账'):
    ok(f'assembly answer mentions {need}', need in t, t)
ok('assembly answer lists the new option values (e.g. 压装机)', '压装机' in t or '装配工位' in t, t)
ok('assembly answer lists its reports and KPIs', '装配缺陷排列' in t and 'FTT' in t, t)
r = assistant_nav.answer(ADMIN, '应用铸造模板后多了哪些菜单', NAVX)
ok('foundry → its own menus', r['kind'] == 'pack' and '质量 › 炉次分析' in r['text'] and any(p['path'] == '/foundry/heats' for p in r['pages']), r['text'][:300])
r = assistant_nav.answer(ADMIN, 'SPC 在哪个菜单', NAVX)
ok('"SPC 在哪个菜单" → 质量 › SPC 分析', r['kind'] == 'nav' and r['pages'][0]['path'] == '/quality/spc', r)
r = assistant_nav.answer(ADMIN, '应用行业模板后哪些菜单变了', NAVX)
ok('no template named → summary of the applied ones (demo plant: foundry + machining)', r['kind'] == 'packs' and '铸造' in r['text'], r['text'][:300])
with i18n.use('en'):
    r = assistant_nav.answer(ADMIN, 'Which menus does the assembly template add?', NAVX)
ok('English question finds the template', r['kind'] == 'pack' and r['packs'][0]['code'] == 'assembly', r['kind'])
r = assistant_nav.answer(ADMIN, '天气预报', NAVX)
ok('unrelated words → no menu', r['kind'] == 'none', r)
r = assistant_nav.answer(ADMIN, '行业模板在哪个菜单', NAVX)
ok('"行业模板在哪个菜单" is a page question (not the change summary) → 系统 › 行业模板', r['kind'] == 'nav' and r['pages'][0]['path'] == '/impl/packs', (r['kind'], r['pages'][:2]))
big = assistant_nav.navx_of({**BODY, 'nav': [{'path': f'/x/{i}', 'label': f'页面{i}', 'group': '其它', 'kw': ''} for i in range(700)] + NAV})
r = assistant_nav.answer(ADMIN, '行业模板在哪个菜单', big)
ok('the whole menu is kept (≈670 entries; the old cap of 600 dropped System › Industry Templates)', r['pages'] and r['pages'][0]['path'] == '/impl/packs', r['pages'][:2])

section('B AI off: chat answers navigation from the menu')
switches(**{'global': False})
n0 = len(FAKE.calls)
ev = chat('admin', Q_ASM, **BODY)
ans = next((d['text'] for e, d in ev if e == 'answer'), '')
ok('AI off: assembly answered from the menu', '主数据 › 工序' in ans, ans[:300])
ok('AI off: says AI is off', 'AI 总开关没有打开' in ans, ans[-200:])
ok('AI off: no KPI filler', '今天浇注' not in ans, ans)
ok('AI off: no model call', len(FAKE.calls) == n0)
ok('AI off: done event', any(e == 'done' for e, _ in ev))
st, j = asgi('POST', '/api/assistant/nav', {'text': Q_ASM, **BODY})
ok('/api/assistant/nav (AI off) gives the same answer', st == 200 and j['kind'] == 'pack' and '主数据 › 工序' in j['text'], (st, str(j)[:300]))

section('C AI on, model not configured')
switches(**{'global': True})
key = os.environ.pop('MOM_LLM_API_KEY')
try:
    ev = chat('admin', '行业模板在哪个菜单', **BODY)
    ans = next((d['text'] for e, d in ev if e == 'answer'), '')
    ok('not configured: navigation still answered', '系统 › 行业模板' in ans and '没有配置大模型' in ans, ans)
    ok('not configured: page chips', any(e == 'pages' and d['items'][0]['path'] == '/impl/packs' for e, d in ev), ev)
    ev = chat('admin', '今天产量怎么样', **BODY)
    ans = next((d['text'] for e, d in ev if e == 'answer'), '')
    ok('not configured: KPI question → rule KPIs + reason', '浇注' in ans and '没有配置大模型' in ans, ans)
    ev = chat('admin', '帮我写一首诗', **BODY)
    ans = next((d['text'] for e, d in ev if e == 'answer'), '')
    ok('not configured: other questions → says what works, no KPI filler', '今天浇注' not in ans and '菜单' in ans, ans)
    ok('…with clickable suggestions', any(e == 'suggest' and d['items'] for e, d in ev), ev)
finally:
    os.environ['MOM_LLM_API_KEY'] = key

section('D demo replay')
REC_Q = '今天产量和废品率怎么样'
ai_demo.save('ask', 'chat', {'text': REC_Q, 'context': [], 'action': ''}, [['progress', {'text': '…'}], ['answer', {'text': '录制的回答：产量正常。'}]])
switches(demo=True)
n0 = len(FAKE.calls)
ev = chat('admin', '今天天气怎么样', **BODY)
ans = next((d['text'] for e, d in ev if e == 'answer'), '')
ok('demo, unrecorded: says it is not recorded', '没有录制' in ans, ans)
ok('demo, unrecorded: never the KPI line', '今天浇注' not in ans and '入库' not in ans, ans)
ok('demo, unrecorded: recorded questions as suggestions', any(e == 'suggest' and REC_Q in d['items'] for e, d in ev), ev)
ev = chat('admin', REC_Q, **BODY)
ok('demo, recorded: replayed', any(e == 'answer' and '录制的回答' in d['text'] for e, d in ev), ev)
ev = chat('admin', Q_ASM, **BODY)
ans = next((d['text'] for e, d in ev if e == 'answer'), '')
ok('demo: navigation answered live', '主数据 › 工序' in ans and '实时查的' in ans, ans[-300:])
ok('demo: no model call at all', len(FAKE.calls) == n0)
st, j = asgi('POST', '/api/ai/ask', {'q': '今天天气怎么样'})
ok('/api/ai/ask in demo: not recorded + suggestions, no KPI line', st == 200 and j.get('demo_miss') and REC_Q in j.get('suggestions', []) and '今天浇注' not in j['answer'], (st, j))
switches(demo=False)

section('E AI on: tools')
as_('admin')
tl, _allowed, _agents = assistant.tools_for(ADMIN)
names = {x['function']['name'] for x in tl}
ok('assistant tools include find_page + pack_changes + generic tools', {'find_page', 'pack_changes', 'describe_entity', 'query_records', 'propose_create', 'read_attachment'} <= names,
   sorted(names))
res, evs = assistant._call(ADMIN, None, 'pack_changes', {'pack': '铸造'}, [], [], NAVX)
ok('pack_changes tool: structured result + text', res.get('code') == 'foundry' and '炉次分析' in res.get('text', ''), str(res)[:300])
ok('pack_changes tool: page chips event', evs and evs[0][0] == 'pages' and evs[0][1]['items'][0]['path'] == '/foundry/heats', evs)
res, _ = assistant._call(ADMIN, None, 'pack_changes', {}, [], [], NAVX)
ok('pack_changes without a name lists all templates', len(res.get('packs') or []) >= 5, res)


def answer_from_tool(body):
    tr = tool_results(body)
    return {'content': (tr[-1].get('text') if tr else '') or 'no tool result', 'tokens': 30}


FAKE.script = [{'tools': [('pack_changes', {'pack': '装配'})], 'tokens': 40}, answer_from_tool]
ev = chat('admin', Q_ASM, **BODY)
ans = next((d['text'] for e, d in ev if e == 'answer'), '')
ok('AI on: model used pack_changes and the answer has the menu locations', '主数据 › 工序' in ans and '自带菜单：没有' in ans, ans[:300])
ok('AI on: system prompt tells the model to use pack_changes', 'pack_changes' in FAKE.calls[-1]['messages'][0]['content'])
FAKE.script = [{'tools': [('find_page', {'q': 'SPC'})], 'tokens': 40}, {'content': 'SPC 在 质量 › SPC 分析。', 'tokens': 20}]
ev = chat('admin', 'SPC 在哪', **BODY)
tr = tool_results(FAKE.calls[-1])
ok('AI on: find_page returns the real menu', tr and tr[-1]['pages'][0]['menu'] == '质量 › SPC 分析', tr)
_ = ai, ai_switch
finish()
