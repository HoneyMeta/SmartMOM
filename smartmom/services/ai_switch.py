"""AI 功能开关：一个总开关 + 每个智能化功能一个开关 + 每日上限 + 演示模式（回放录制好的 AI 回答）。

成本控制（1.1.0，"AI 只在有人用时花钱"）：
- 总开关默认关闭；管理员在"系统 → AI 功能"打开。
- 功能分三类（KIND）：
    demand      按需：有人点了 / 问了才调用大模型（助手、日报的"生成"、各页面的 AI 解读…）。总开关打开后默认可用。
    background  后台定时：没有人操作也会调用大模型（AI 值守巡检、定时日报、自动化 / 智能体自动运行、技能定时运行、
                其它后台任务）。
                默认关闭，界面标"后台定时运行，会持续消耗额度"；旧库升级时（policy < 2）一律先关掉。
    local       不调用大模型（本地计算 / 对外接口），只是功能开关。
- 每日上限（budget）：每天最多调用次数 / token 数（默认 300 次 / 40 万 token），到了就拒绝并说明原因，见 services/ai_budget.py。
  所有模型调用都经过 services/ai.py 的 _send()：在那里统一检查后台开关和上限、计数。

开关存在 setting 表（key = ai_switches，JSON）。关闭的功能：接口统一返回 403 {"detail": "<功能>已关闭（系统设置 → AI 功能可开启）",
"code": "ai_disabled", "feature": "<key>"}，前端据 GET /api/ai/switches 隐藏或置灰入口。

用法（后端）：
    from .ai_switch import enabled, require
    if enabled('tool_wear'): ...          # 功能是否开启（总开关 && 功能开关）
    require('daily')                      # 没开启就抛 403（接口里用）

新功能：在 FEATURES 里加一行（模块里 append 也行：key, 名称, 说明），后台定时的写进 KIND；接口前缀写进 ROUTES 由中间件统一拦截（或在接口里调用 require）。
"""
from ..env import get as env_get
from ..i18n import _tr
import json
import re
import threading
import time

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from .. import db
from ..auth import current_user

router = APIRouter()

# key, 名称, 说明（三元组：别的模块 append 自己的功能）
FEATURES = [
    ('ask', '问数助手', '右侧 AI 助手对话、问数整页、页面上的"问 AI"、设备异常解释、8D 的 AI 起草'),
    ('daily', 'AI 日报', '点"生成日报"时写 AI 解读（只在有人点的时候调用；定时生成另有开关）'),
    ('kb', '知识库问答', '按知识库 / SOP 回答问题'),
    ('agents', '智能体编排', '智能体画布、调试运行、聊天里调用智能体、审批中心（按事件 / 定时自动运行见"自动化"）'),
    ('backtrace', '缺陷回溯 AI 解读', '缺陷回溯页的 AI 根因解读（统计本身不需要 AI）'),
    ('coplan', '协同排产 AI 建议', '铸机协同排产页的 AI 排产建议（排产计算本身不需要 AI）'),
    ('onboard', '接入辅助', '接入中心：点表对列、AI 补全点位含义 / 单位 / 设备 / 用途、读 PLC 程序生成采集点草稿（关闭时只能人工核对）'),
    ('impl', '实施助手', '数据导入时 AI 建议客户表格的列对到哪个字段（导入、校验本身不需要 AI）'),
    ('cycle', '节拍分析 AI', '动作级节拍分析的 AI 解释、动作模型建议、节拍漂移值守（节拍统计本身不需要 AI）'),
    ('skills', 'AI 技能', '把问答保存为技能、改参数、手动运行（定时运行另有开关）'),
    ('quality_plus', 'AI 质量助手', '按历史不良起草 PFMEA 条目、解释客诉影响范围、建议控制计划反应计划（都先成草稿，人确认后才写入）'),
    ('erp', 'ERP 助手', '解释 MRP 为什么建议这个、找出有交期风险的订单、起草采购订单（草稿要人审批后才建单；MRP / 订单看板本身不需要 AI）'),
    ('tool_wear', '刀具寿命估计', '读主轴负载估计刀具磨损（关闭时只按寿命计数）'),
    ('charge_opt', '配料优化', '最低成本配料（线性规划）'),
    ('mcp', 'MCP 数据接口', '让外部 AI 工具（Claude、Cursor、Dify…）用 API 密钥通过 MCP 只读查询 MES 和设备数据（/mcp）'),
    ('watch', 'AI 值守', '每分钟在后台巡检质量 / 设备 / 排程 / 物料，发现苗头时调用大模型写解读、起草处理动作'),
    ('automation', '自动化', '一句话自动化规则（历史回放、启用 / 暂停）；智能体按事件 / 定时 / Webhook 自动运行（还需开启"智能体编排"）'),
    ('daily_auto', '定时 AI 日报', '按"报表 → 生产日报"里设的时间每天自动生成日报，并调用大模型写解读'),
    ('skills_schedule', '技能定时运行', '定时运行的技能写结论时调用大模型'),
    ('bg_jobs', '其它后台 AI', '其它后台定时任务（设备预测维护、主数据治理、委外 / 计划 / 采购的定时分析等）里调用大模型写说明'),
]
LABEL = {k: n for k, n, _ in FEATURES}
# 没写的 = demand（按需）
KIND = {'watch': 'background', 'automation': 'background', 'daily_auto': 'background', 'skills_schedule': 'background', 'bg_jobs': 'background',
        'tool_wear': 'local', 'charge_opt': 'local', 'mcp': 'local'}
KIND_LABEL = {'demand': '按需（有人使用时才调用大模型）', 'background': '后台定时（没有人操作也会调用大模型）', 'local': '不调用大模型'}
BG_WARN = '后台定时运行，会持续消耗额度'
POLICY = 2                     # 2 = 1.1.0 成本控制（后台定时默认关、每日上限）；存的值低于它时，后台定时功能按关闭处理
BUDGET_DEFAULT = {'calls': 300, 'tokens': 400000}
BUDGET_RANGE = {'calls': (1, 100000), 'tokens': (1000, 200_000_000)}

# 接口 → 功能（按顺序匹配，先写更具体的）。method 为 None 表示所有方法；功能为空元组 = 不拦（如助手的菜单问答，AI 关着也能用）。
ROUTES = [
    (None, re.compile(r'^/api/assistant/nav$'), ()),
    (None, re.compile(r'^/api/agents/\d+/webhook$'), ('automation', 'agents')),
    (None, re.compile(r'^/api/agents(/|$)'), ('agents',)),          # 审批中心不整体拦：审批流程（M3）不依赖 AI；智能体 / AI 草稿的审批在 agent/api.py 里按开关过滤
    ('POST', re.compile(r'^/api/impl/import/jobs/\d+/ai_map$'), ('impl',)),
    (None, re.compile(r'^/api/assistant/'), ('ask',)),
    ('POST', re.compile(r'^/api/ai/ask$'), ('ask',)),
    ('POST', re.compile(r'^/api/ai/daily$'), ('daily',)),
    (None, re.compile(r'^/api/ai/explain(/|$)'), ('ask',)),         # 设备异常解释：有人点了才调用 → 按需（原来跟 AI 值守一个开关）
    (None, re.compile(r'^/api/ai/watch(/|$)'), ('watch',)),
    (None, re.compile(r'^/api/ai/automations(/|$)'), ('automation',)),
    (None, re.compile(r'^/api/ai/drafts(/|$)'), ('ask',)),
    (None, re.compile(r'^/api/ai/backtrace(/|$)'), ('backtrace',)),
    (None, re.compile(r'^/api/ai/coplan(/|$)'), ('coplan',)),
    ('POST', re.compile(r'^/api/onboard/ai/(draft|plc|columns)$'), ('onboard',)),
    (None, re.compile(r'^/api/skills(/|$)'), ('skills',)),
    ('POST', re.compile(r'^/api/cycle/explain$'), ('cycle',)),
    (None, re.compile(r'^/api/ai/kb_ask$'), ('kb',)),
    (None, re.compile(r'^/api/iatf/ai/'), ('quality_plus',)),
    (None, re.compile(r'^/api/erp/ai/'), ('erp',)),
    (None, re.compile(r'^/api/foundry/optimize$'), ('charge_opt',)),
    ('POST', re.compile(r'^/api/e/report_8d/\d+/do/ai_draft$'), ('ask',)),
]

_lock = threading.Lock()
_cache = {'v': None, 't': 0.0}


def kind_of(feature: str | None) -> str:
    return KIND.get(feature or '', 'demand')


def default_on(feature: str) -> bool:
    """总开关打开后的默认：按需的开、后台定时的关、MCP 对外接口关、其它本地计算的开。"""
    k = kind_of(feature)
    return k == 'demand' or (k == 'local' and feature != 'mcp')


def _keys():
    return [k for k, _, _ in FEATURES]


def _clean_budget(b, cur=None) -> dict:
    out = dict(cur or BUDGET_DEFAULT)
    for k, (lo, hi) in BUDGET_RANGE.items():
        if isinstance(b, dict) and b.get(k) not in (None, ''):
            try:
                out[k] = max(lo, min(hi, int(float(b[k]))))
            except (TypeError, ValueError):
                pass
    return out


def _load():
    with db.engine.connect() as c:
        raw = db.setting(c, 'ai_switches')
    v = {'global': False, 'features': {k: default_on(k) for k in _keys()}, 'demo': False, 'record': False, 'budget': dict(BUDGET_DEFAULT), 'policy': POLICY}
    if raw:
        try:
            d = json.loads(raw)
        except ValueError:
            d = {}
        v['global'] = bool(d.get('global'))
        v['demo'] = bool(d.get('demo'))
        v['record'] = bool(d.get('record'))
        stored = d.get('features') or {}
        old = int(d.get('policy') or 0) < POLICY
        for k in v['features']:
            if old and kind_of(k) == 'background':
                v['features'][k] = False            # 升级到成本控制：后台定时的 AI 先全部关掉（管理员确认后再开）
            elif k in stored:
                v['features'][k] = bool(stored[k])
        v['budget'] = _clean_budget(d.get('budget'))
    return v


def get():
    """当前开关（带 2 秒缓存；本进程写入时立即失效）。模块后加的功能（FEATURES.append）也在里面。"""
    with _lock:
        if _cache['v'] is None or time.time() - _cache['t'] > 2 or set(_cache['v']['features']) != set(_keys()):
            _cache['v'], _cache['t'] = _load(), time.time()
        return json.loads(json.dumps(_cache['v']))


def save(v: dict):
    cur = get()
    if 'global' in v:
        cur['global'] = bool(v['global'])
    for k in ('demo', 'record'):
        if k in v:
            cur[k] = bool(v[k])
    for k, val in (v.get('features') or {}).items():
        if k in cur['features']:
            cur['features'][k] = bool(val)
    if isinstance(v.get('budget'), dict):
        cur['budget'] = _clean_budget(v['budget'], cur.get('budget'))
    cur['policy'] = POLICY
    with db.engine.begin() as c:
        db.set_setting(c, 'ai_switches', json.dumps(cur, ensure_ascii=False), _tr('AI 功能开关（系统 → AI 功能）'))
    with _lock:
        _cache['v'], _cache['t'] = cur, time.time()
    return cur


def enabled(feature: str | None = None) -> bool:
    v = get()
    if not v['global']:
        return False
    return True if feature is None else bool(v['features'].get(feature))


def budget() -> dict:
    return get().get('budget') or dict(BUDGET_DEFAULT)


def demo() -> bool:
    """演示模式：AI 调用回放录制好的回答，不花 token。"""
    v = get()
    return v['global'] and v['demo']


def recording() -> bool:
    v = get()
    return v['global'] and v['record'] and not v['demo']


def off_message(feature: str | None) -> str:
    if feature is None or not get()['global']:
        name = LABEL.get(feature, 'AI 功能') if feature else _tr('AI 功能')
        return _tr('{name}已关闭：AI 总开关未开启（系统设置 → AI 功能可开启）', name=name)
    return _tr('{get}已关闭（系统设置 → AI 功能可开启）', get=LABEL.get(feature, feature))


class AiDisabled(HTTPException):
    def __init__(self, feature):
        super().__init__(403, off_message(feature))
        self.feature = feature


def require(*features):
    for f in features:
        if not enabled(f):
            raise AiDisabled(f)


def off_response(feature):
    return JSONResponse({'detail': off_message(feature), 'code': 'ai_disabled', 'feature': feature}, status_code=403)


def route_features(method: str, path: str):
    for m, rx, feats in ROUTES:
        if (m is None or m == method) and rx.match(path):
            return feats
    return ()


def status():
    from . import ai_budget
    from .ai import llm_cfg, llm_configured
    v = get()
    cfg = llm_cfg(raw=True)
    eff = {k: v['global'] and on for k, on in v['features'].items()}
    return {**v, 'effective': eff,
            'labels': [{'key': k, 'label': n, 'desc': d, 'kind': kind_of(k)} for k, n, d in FEATURES],
            'kinds': [{'key': k, 'label': lab} for k, lab in KIND_LABEL.items()], 'bg_warning': BG_WARN,
            'llm_configured': llm_configured(cfg), 'model': cfg.get('model'), 'usage': ai_budget.usage(),
            'mode': 'off' if not v['global'] else 'demo' if v['demo'] else 'record' if v['record'] else 'live'}


# ---------------- 接口 ----------------
@router.get('/api/ai/switches')
def get_switches(user=Depends(current_user)):
    return status()


@router.put('/api/ai/switches')
def put_switches(body: dict = Body(...), user=Depends(current_user)):
    from .. import perms
    perms.check(user, 'system.ai.manage', _tr('只有管理员可以修改 AI 功能开关'))
    save(body)
    from .ops import audit
    with db.engine.begin() as c:
        audit(c, user['username'], 'ai_switches', 'setting:ai_switches', body)
    return status()


@router.get('/api/ai/usage')
def get_usage(days: int = 14, user=Depends(current_user)):
    """今天和最近几天的大模型用量（次数 / token / 被拒次数 / 按功能），以及每日上限。"""
    from . import ai_budget
    return {'today': ai_budget.usage(), 'history': ai_budget.history(max(1, min(90, days)))}


def install(app):
    app.include_router(router)

    @app.middleware('http')
    async def ai_switch_mw(request: Request, call_next):
        p = request.url.path
        if not p.startswith('/api/'):
            return await call_next(request)
        feats = route_features(request.method, p)
        for f in feats:
            if not enabled(f):
                return off_response(f)
        from .ai import _SCOPE
        tok = _SCOPE.set({'trigger': 'user', 'feature': feats[0] if feats else None})     # 有人发起的请求：模型调用按"按需"计（见 ai._send）
        try:
            return await call_next(request)
        finally:
            _SCOPE.reset(tok)

    @app.exception_handler(AiDisabled)
    async def _off(request, exc: AiDisabled):
        return off_response(exc.feature)
