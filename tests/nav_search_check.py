"""Assistant page lookup (find_page, go_to_page suggestions): python tests/nav_search_check.py

Regression: "帮我打开行业包设置" made the assistant guess /settings/industry-package three times and give up,
although the page exists (系统 › 行业模板, /impl/packs). No database or model needed.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from smartmom.services import assistant as AS  # noqa: E402
from smartmom.services import nav_search as NS  # noqa: E402

fails = 0


def ok(name, cond, detail=''):
    global fails
    print(('PASS ' if cond else 'FAIL ') + name + ('' if cond else f'  -> {detail}'))
    fails += 0 if cond else 1


ADMIN = {'username': 'admin', 'name': 'admin', 'role_list': ['admin']}
NAV = NS.clean_catalog([
    {'path': '/impl/packs', 'label': '行业模板', 'group': '系统', 'kw': 'hymb pack 行业 模板 注塑 装配 铸造 机加'},
    {'path': '/impl/forms', 'label': '表单配置', 'group': '系统', 'kw': '表单 必填 隐藏 分组 布局'},
    {'path': '/system/ai', 'label': 'AI 功能', 'group': '智能', 'kw': 'AI 开关 设置'},
    {'path': '/e/kb_doc', 'label': '知识库', 'group': '智能', 'kw': 'sop 知识库 文档'},
    {'path': '/e/work_order', 'label': '工单', 'group': '生产', 'kw': 'gd work order'},
    {'path': '/foundry/heats', 'label': '炉次分析', 'group': '质量', 'kw': '炉次 熔炼 铸造'},
    {'path': '/impl/packs/x', 'label': 'Industry Templates', 'group': 'System', 'kw': 'pack industry template'},
    {'path': '//evil.example', 'label': 'x'}, {'path': 'javascript:alert(1)', 'label': 'x'}, 'junk',
])
SYN = NS.clean_synonyms([['行业模板', '行业套件', '行业包', '套件'], ['industry templates', 'industry kit', 'industry pack'], ['x'], 'junk'])
NAVX = {'nav': NAV, 'synonyms': SYN}

ok('clean_catalog keeps only app routes', [e['path'] for e in NAV] == ['/impl/packs', '/impl/forms', '/system/ai', '/e/kb_doc', '/e/work_order', '/foundry/heats', '/impl/packs/x'], NAV)
ok('clean_synonyms drops one-word groups and junk', len(SYN) == 2, SYN)


def top(q, syn=SYN):
    h = AS.find_pages(ADMIN, q, NAV, syn)
    return h[0]['path'] if h else None


for q in ['行业套件', '帮我打开行业包设置', '行业模板', '机加、注塑、铸造这几个在哪里设置', '套件在哪']:
    ok(f'find_page「{q}」→ /impl/packs', top(q) == '/impl/packs', AS.find_pages(ADMIN, q, NAV, SYN))
ok('find_page English synonym', top('where is the industry kit') == '/impl/packs/x', AS.find_pages(ADMIN, 'where is the industry kit', NAV, SYN))
ok('find_page page name inside a sentence', top('帮我打开工单') == '/e/work_order')
ok('find_page knowledge base', top('知识库') == '/e/kb_doc')
ok('find_page nothing for unrelated words', AS.find_pages(ADMIN, '天气预报', NAV, SYN) == [])

res, ev = AS._call(ADMIN, 1, 'find_page', {'q': '行业套件'}, [], [], NAVX)
ok('find_page tool returns path + menu location', res.get('pages') and res['pages'][0]['menu'] == '系统 › 行业模板', res)

res, ev = AS._call(ADMIN, 1, 'go_to_page', {'path': '/settings/industry-package', 'reason': '打开行业包设置页面'}, [], [], NAVX)
ok('guessed path is refused but comes with suggestions', 'refused' in res and res.get('suggestions') and res['suggestions'][0]['path'] == '/impl/packs' and not ev, res)

res, ev = AS._call(ADMIN, 1, 'go_to_page', {'path': '/impl/packs'}, [], [], NAVX)
ok('menu page (not in the old whitelist) opens', ev and ev[0][0] == 'navigate' and res.get('menu') == '系统 › 行业模板', res)

res, ev = AS._call(ADMIN, 1, 'go_to_page', {'path': '/equipment/oee?eid=3'}, [], [])
ok('old clients (no menu sent) still use the built-in list', ev and ev[0][0] == 'navigate', res)
ok('without a menu, find_page falls back to built-in pages + entities', AS.find_pages(ADMIN, 'OEE 分析') and AS.find_pages(ADMIN, 'OEE 分析')[0]['path'] == '/equipment/oee')

from smartmom.services import ai_drafts, ai_switch, ai_tools  # noqa: E402,F401  (ai_drafts registers the schedule_change op)
ai_switch.enabled = lambda k: False          # no database here: skip the switch lookup and agent / unified-tool listing
ai_tools.available = lambda u, mcp: []
names = {t['function']['name'] for t in AS.tools_for(ADMIN)[0]}
ok('assistant has the find_page tool', 'find_page' in names)

print('FAILED' if fails else 'ALL PASS', fails)
sys.exit(1 if fails else 0)
