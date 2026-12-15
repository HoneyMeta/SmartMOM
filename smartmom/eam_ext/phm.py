"""PHM 预测性维护（统计模型，不训练神经网络）：

  特征        按设备测点（点位路径或用途）在窗口内算：均值 / 均方根 / 最大 / 最小 / 标准差 / 峰峰值 / 峭度 / 峰值因子 / 斜率 / 超限次数 / 末值 / 变化量 / 自定义公式
              （窗口 ≤ 48 h 用原始值，否则用时序库的小时汇总 + 还没汇总的原始值）
  模型 / 实例  模型 = 算法类型 + 特征（权重、基准、失效值）+ 时域；实例 = 模型落到某台设备（测点自动解析），审批后才运行
  运行        每天一个点的特征序列 → 归一化退化量 → 健康指数 HI（0 新 ～ 1 失效）→ 按算法：线性 / 指数退化拟合外推到 HI = 1 得 RUL，斜率标准误给 P10～P90；
              健康指数只给健康分；阈值给告警；Z 分数找异常；威布尔按同型号设备的故障间隔算条件失效概率
              → 触发条件满足就生成 / 更新预测结果（风险、预计失效、建议维护窗口、可执行窗口（停机计划）、备件就绪、完整率、置信度）
  设备健康    健康分 = min(模型健康分, 100 − 健康评分规则扣分 − 报警 / 逾期 / 待处理故障扣分)，等级，风险 = 可能性 × 关键度；每小时快照
  分析接口    健康评估、劣化分析、风险分析、数据健康、模型评估（按历史事件回测）、备件需求预测、价值追踪
"""
from ..i18n import _tr
import math
import statistics
from collections import defaultdict
from datetime import datetime, timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException

from .. import db, perms
from ..crud import action, attach_labels, out
from ..schema import TABLES
from .common import deleted, fnum, llm_json, need, notify, now, saved, state, tick, who

router = APIRouter()
P_VIEW = 'page.phm'
ROLE_WORDS = {'temp': ('temp', 'tmp'), 'vib': ('vib',), 'current': ('current', 'amp'), 'pressure': ('press',), 'load': ('load',), 'power': ('power', 'kw'), 'count': ('count',)}
NUMERIC = '数值'
BUILTIN_ALGOS = [
    # 编码, 名称, 实现, 分类, 输出, 最少输入, 历史要求, 能力, 场景
    ('ALG-THR', '阈值判定', 'threshold', 'rule', 'alarm', 1, '最新值即可', '超预警值 / 失效值告警', '规则明确的单测点超限；不能给剩余寿命'),
    ('ALG-LIN', '线性退化', 'linear', 'degradation', 'rul', 1, '回看期每天至少 1 个点，≥ 7 天', '剩余寿命 + P10～P90 区间', '磨损、结垢等近似匀速劣化；突发故障无效'),
    ('ALG-EXP', '指数退化', 'exponential', 'degradation', 'rul', 1, '回看期每天至少 1 个点，≥ 10 天', '剩余寿命 + 区间', '轴承、齿轮等后期加速劣化'),
    ('ALG-HI', '健康指数', 'health', 'statistical', 'health', 1, '回看期 ≥ 7 天', '0～100 健康分', '多特征加权综合评价；不外推'),
    ('ALG-WBL', '威布尔可靠性', 'weibull', 'reliability', 'probability', 0, '同型号设备 ≥ 3 次故障记录', '时域内的故障概率、中位剩余寿命', '没有在线测点的设备；按故障间隔统计'),
    ('ALG-ZS', 'Z 分数异常', 'zscore', 'statistical', 'alarm', 1, '回看期 ≥ 7 天', '异常程度（|z| ≥ 3 告警）', '找偏离常态的突变；不给寿命'),
]


# ───────────────────────── 测点与数据 ─────────────────────────
def eq_points(c, eid) -> dict:
    """设备的时序测点：{点位路径: {key, unit, role}}。"""
    from ..schema import ts_point_t
    roles = {t['name']: t.get('role') for t in db.rows(c, 'tag_point', equipment=eid)}
    out_ = {}
    for key, name, unit in c.execute(sa.select(ts_point_t.c.key, ts_point_t.c.name, ts_point_t.c.unit).where(ts_point_t.c.equipment == eid)).all():
        out_[name] = {'key': key, 'unit': unit, 'role': roles.get(name)}
    return out_


def resolve(pts: dict, point=None, role=None) -> str | None:
    """测点：先按点位路径（可只写最后一段），再按用途（采集点的用途，或路径里的关键字）。返回路径。"""
    if point:
        p = point.strip().lower()
        for k in pts:
            if k.lower() == p or k.lower().endswith('/' + p):
                return k
        for k in pts:
            if p in k.lower():
                return k
        return None
    if role:
        hit = [k for k, v in pts.items() if v.get('role') == role]
        if hit:
            return sorted(hit)[0]
        words = ROLE_WORDS.get(role, (role,))
        hit = [k for k in pts if any(w in k.lower() for w in words)]
        return sorted(hit)[0] if hit else None
    return None


def _raw(c, key, s, e, limit=50000) -> list:
    """原始值（走调用方的连接：演示数据还没提交时也能读到）。"""
    from ..schema import ts_point_t, ts_raw_t
    pid = c.execute(sa.select(ts_point_t.c.id).where(ts_point_t.c.key == key)).scalar()
    if not pid:
        return []
    r = ts_raw_t
    return [(db.parse_dt(t_), v) for t_, v in c.execute(sa.select(r.c.ts, r.c.value).where(r.c.point == pid, r.c.ts >= s, r.c.ts < e, r.c.value.isnot(None))
                                                        .order_by(r.c.ts).limit(limit)).all()]


def hourly(c, key, s, e) -> list[tuple]:
    """[(小时, 平均, 最小, 最大, 个数)]：时序库小时汇总 + 还没汇总的小时（用原始值现算）。"""
    from ..schema import ts_1h_t, ts_point_t
    pid = c.execute(sa.select(ts_point_t.c.id).where(ts_point_t.c.key == key)).scalar()
    if not pid:
        return []
    t = ts_1h_t
    out_ = {}
    for b, avg, mn, mx, n in c.execute(sa.select(t.c.bucket, t.c.vavg, t.c.vmin, t.c.vmax, t.c.n).where(t.c.point == pid, t.c.bucket >= s, t.c.bucket < e)).all():
        if avg is not None:
            out_[db.parse_dt(b)] = (avg, mn, mx, n)
    by = defaultdict(list)
    for ts_, v in _raw(c, key, max(s, e - timedelta(days=3)), e):
        h = ts_.replace(minute=0, second=0, microsecond=0)
        if h not in out_:
            by[h].append(v)
    for h, v in by.items():
        out_[h] = (sum(v) / len(v), min(v), max(v), len(v))
    return sorted((h, *v) for h, v in out_.items())


def window_values(c, key, s, e):
    """窗口内的值：≤ 48 h 用原始值（没有就用小时均值），否则用小时均值。返回 (值列表, 小时汇总)。"""
    hrs = hourly(c, key, s, e)
    if (e - s) <= timedelta(hours=48):
        raw = [v for _, v in _raw(c, key, s, e)]
        if len(raw) >= 3:
            return raw, hrs
    return [h[1] for h in hrs], hrs


def calc(feature, vals, hrs, threshold=None):
    if not vals:
        return None
    n = len(vals)
    mean = sum(vals) / n
    mx = max(max(vals), max((h[3] for h in hrs), default=-1e18))
    mn = min(min(vals), min((h[2] for h in hrs), default=1e18))
    std = statistics.pstdev(vals) if n > 1 else 0.0
    rms = math.sqrt(sum(v * v for v in vals) / n)
    k = feature.get('calc') or 'mean'
    if k == 'mean':
        return mean
    if k == 'rms':
        return rms
    if k == 'max':
        return mx
    if k == 'min':
        return mn
    if k == 'std':
        return std
    if k == 'p2p':
        return mx - mn
    if k == 'kurtosis':
        return (sum((v - mean) ** 4 for v in vals) / n) / (std ** 4) if std > 0 else 0.0
    if k == 'crest':
        return mx / rms if rms else None
    if k == 'slope':
        if len(hrs) < 3:
            return None
        t0 = hrs[0][0]
        lr = linreg([(h[0] - t0).total_seconds() / 86400 for h in hrs], [h[1] for h in hrs])
        return lr[1] if lr else None
    if k == 'over':
        th = fnum(feature.get('threshold'), mean)
        return float(sum(1 for v in vals if v > th))
    if k == 'last':
        return vals[-1]
    if k == 'delta':
        return vals[-1] - vals[0]
    if k == 'formula' and feature.get('formula'):
        from ..rules import formula
        try:
            return fnum(formula.evaluate(feature['formula'], vars={'mean': mean, 'max': mx, 'min': mn, 'std': std, 'rms': rms, 'last': vals[-1], 'first': vals[0], 'n': n},
                                         rec={}), None)
        except Exception:      # noqa: BLE001
            return None
    return mean


def feature_value(c, feature, eid, end=None, pts=None):
    """一个特征在设备上的当前值：(值, 测点路径, 数据点数)。"""
    pts = pts if pts is not None else eq_points(c, eid)
    name = resolve(pts, feature.get('input_point'), feature.get('input_role'))
    if not name:
        return None, None, 0
    e = end or now()
    s = e - timedelta(hours=fnum(feature.get('window_h'), 24) or 24)
    vals, hrs = window_values(c, pts[name]['key'], s, e)
    return calc(feature, vals, hrs), name, len(vals)


def daily_series(c, feature, eid, days=30, end=None, pts=None):
    """每天一个特征值（窗口截止到每天的这个时刻）：[(日期时间, 值)]。用一次查询的小时汇总在内存里滚动算。"""
    pts = pts if pts is not None else eq_points(c, eid)
    name = resolve(pts, feature.get('input_point'), feature.get('input_role'))
    if not name:
        return [], None
    e = (end or now()).replace(minute=0, second=0, microsecond=0)
    win = timedelta(hours=fnum(feature.get('window_h'), 24) or 24)
    hrs = hourly(c, pts[name]['key'], e - timedelta(days=days) - win, e + timedelta(hours=1))
    out_ = []
    for d in range(days, -1, -1):
        t1 = e - timedelta(days=d)
        part = [h for h in hrs if t1 - win <= h[0] < t1]
        if not part or len(part) < 0.5 * win.total_seconds() / 3600:      # 窗口不到一半有数据（如序列开头）不算，避免半截窗口的假值
            continue
        v = calc(feature, [h[1] for h in part], part)
        if v is not None:
            out_.append((t1, v))
    return out_, name


def linreg(xs, ys):
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx <= 0:
        return None
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    a = my - b * mx
    sse = sum((y - a - b * x) ** 2 for x, y in zip(xs, ys))
    syy = sum((y - my) ** 2 for y in ys)
    r2 = 1 - sse / syy if syy > 0 else 0.0
    se = math.sqrt(sse / (n - 2) / sxx) if n > 2 and sse > 0 else 0.0
    return a, b, max(0.0, min(1.0, r2)), se


# ───────────────────────── 算法类型（内置） ─────────────────────────
def ensure_algos(c):
    for code, name, impl, cat, outp, mins, hist, cap, scen in BUILTIN_ALGOS:
        if not db.get(c, 'phm_algo', code=code):
            db.insert(c, 'phm_algo', {'code': code, 'name': name, 'impl': impl, 'category': cat, 'output': outp, 'min_inputs': mins, 'history_req': hist,
                                      'capability': cap, 'scenario': scen, 'input_types': NUMERIC, 'trigger': 'schedule', 'status': 'active', 'source': 'builtin',
                                      'description': scen})


@action('phm_algo', 'restore')
def _algo_restore(c, r, body, user):
    """恢复内置：内置算法类型改回出厂定义；缺的内置类型补回来。"""
    n = 0
    for code, name, impl, cat, outp, mins, hist, cap, scen in BUILTIN_ALGOS:
        cur = db.get(c, 'phm_algo', code=code)
        vals = {'name': name, 'impl': impl, 'category': cat, 'output': outp, 'min_inputs': mins, 'history_req': hist, 'capability': cap, 'scenario': scen,
                'status': 'active', 'source': 'builtin'}
        if cur:
            db.update(c, 'phm_algo', cur['id'], vals, raw=True)
        else:
            db.insert(c, 'phm_algo', {'code': code, **vals, 'trigger': 'schedule', 'input_types': NUMERIC}, raw=True)
        n += 1
    return {'msg': _tr('已恢复 {n} 个内置算法类型', n=n)}


# ───────────────────────── 特征 ─────────────────────────
FEATURE_WORDS = [('峰峰', 'p2p'), ('均方根', 'rms'), ('rms', 'rms'), ('峭度', 'kurtosis'), ('峰值因子', 'crest'), ('标准差', 'std'), ('波动', 'std'), ('斜率', 'slope'),
                 ('趋势', 'slope'), ('超限', 'over'), ('最大', 'max'), ('峰值', 'max'), ('最小', 'min'), ('平均', 'mean'), ('均值', 'mean'), ('变化', 'delta'),
                 ('peak-to-peak', 'p2p'), ('kurtosis', 'kurtosis'), ('crest', 'crest'), ('std', 'std'), ('slope', 'slope'), ('trend', 'slope'), ('exceed', 'over'),
                 ('max', 'max'), ('peak', 'max'), ('min', 'min'), ('average', 'mean'), ('mean', 'mean'), ('change', 'delta')]
ROLE_HINT = [('温', 'temp'), ('振', 'vib'), ('电流', 'current'), ('压力', 'pressure'), ('负载', 'load'), ('功率', 'power'),
             ('temp', 'temp'), ('vib', 'vib'), ('current', 'current'), ('pressure', 'pressure'), ('load', 'load'), ('power', 'power')]


@action('phm_feature', 'ai_formula')
def _feat_ai(c, r, body, user):
    import re
    text = (body.get('text') or '').strip()
    need(text, _tr('请用一句话描述特征'))
    js = llm_json(_tr('把这句话转成设备特征定义：“{t}”。输出 JSON：{{"calc":"mean|rms|max|min|std|p2p|kurtosis|crest|slope|over|last|delta|formula","formula":"公式（calc=formula 时）",'
                      '"input_role":"temp|vib|current|pressure|load|power|other","window_h":小时,"threshold":数字或null,"unit":""}}', t=text))
    by = 'llm'
    if not isinstance(js, dict) or js.get('calc') not in ('mean', 'rms', 'max', 'min', 'std', 'p2p', 'kurtosis', 'crest', 'slope', 'over', 'last', 'delta', 'formula'):
        by = 'rule'
        low = text.lower()
        js = {'calc': next((k for w, k in FEATURE_WORDS if w in low), 'mean'), 'input_role': next((k for w, k in ROLE_HINT if w in low), r.get('input_role') or 'other')}
        m = re.search(r'(\d+(?:\.\d+)?)\s*(小时|hours?|h|天|days?|d)', low)
        if m:
            js['window_h'] = float(m.group(1)) * (24 if m.group(2)[0] in ('天', 'd') else 1)
        m = re.search(r'(?:超过|大于|above|over|>)\s*(-?\d+(?:\.\d+)?)', low)
        if m:
            js['threshold'] = float(m.group(1))
    vals = {k: js[k] for k in ('calc', 'formula', 'input_role', 'window_h', 'threshold', 'unit') if js.get(k) not in (None, '')}
    db.update(c, 'phm_feature', r['id'], vals)
    return {'msg': (_tr('大模型') if by == 'llm' else _tr('规则')) + _tr('：计算式 {c}，测点类型 {r}', c=vals.get('calc'), r=vals.get('input_role') or '—'), 'by': by}


@action('phm_feature', 'revise')
def _feat_revise(c, r, body, user):
    from .inspect import _bump
    keys = ('name', 'category', 'calc', 'formula', 'input_role', 'input_point', 'window_h', 'threshold', 'unit', 'part_type')
    ver = _bump(r.get('version') or 'V1')
    nid = db.insert(c, 'phm_feature', {**{k: r[k] for k in keys}, 'version': ver, 'status': 'draft'})
    db.update(c, 'phm_feature', r['id'], {'status': 'obsolete'}, raw=True)
    return {'msg': _tr('已建新版本 {v}（草稿），旧版本作废', v=ver), 'id': nid}


# ───────────────────────── 预测模型 / 实例 ─────────────────────────
def model_summary(c, m) -> dict:
    fs = db.rows(c, 'phm_model_feature', model=m['id'])
    names = []
    for x in fs:
        f = db.get(c, 'phm_feature', x['feature'])
        if f:
            names.append(f"{f['code']}×{fnum(x['weight'], 1):g}")
    algo = db.get(c, 'phm_algo', m['algo']) if m.get('algo') else None
    params = _tr('时域 {h} 天，回看 {l} 天，预警 HI {w}', h=m.get('horizon_days') or 60, l=m.get('lookback_days') or 30, w=f"{fnum(m.get('warn_hi'), 0.6):g}")
    return {'input_req': (_tr('、').join(names) or '—')[:190], 'params_text': ((algo or {}).get('name', '') + ' · ' + params)[:190]}


@saved('phm_model')
def _model_saved(c, rid, user, op):
    m = db.get(c, 'phm_model', rid)
    db.update(c, 'phm_model', rid, model_summary(c, m), raw=True)


@saved('phm_model_feature')
def _mf_saved(c, rid, user, op):
    x = db.get(c, 'phm_model_feature', rid)
    if x.get('baseline') is not None and fnum(x['fail_value']) == fnum(x['baseline']):
        raise HTTPException(400, _tr('失效值不能等于基准值'))
    _model_saved(c, x['model'], user, 'update')


@deleted('phm_model_feature')
def _mf_deleted(c, row):
    _model_saved(c, row['model'], None, 'update')


@action('phm_model', 'publish')
def _model_publish(c, r, body, user):
    algo = db.get(c, 'phm_algo', r['algo'])
    fs = db.rows(c, 'phm_model_feature', model=r['id'])
    need(algo, _tr('请选模型类型'))
    if algo.get('impl') != 'weibull':
        need(len(fs) >= max(1, int(algo.get('min_inputs') or 1)), _tr('{a}至少要 {n} 个特征', a=algo['name'], n=algo.get('min_inputs') or 1))
    db.update(c, 'phm_model', r['id'], {'status': 'published'}, raw=True)


@action('phm_model', 'retire')
def _model_retire(c, r, body, user):
    db.update(c, 'phm_model', r['id'], {'status': 'retired'}, raw=True)
    for i in db.rows(c, 'phm_instance', model=r['id']):
        db.update(c, 'phm_instance', i['id'], {'status': 'disabled'}, raw=True)


@action('phm_model', 'batch_instances')
def _model_batch(c, r, body, user):
    """按设备模型批量建实例（产品 Pdm 模型覆盖设备）：该模型的设备每台一个，已有的跳过；建好是“已批准”（批量上线人就是审批人）。"""
    from .settings import equipment_of_template
    state(r, 'published')
    eqs = equipment_of_template(c, r.get('template')) if r.get('template') else []
    if not eqs and r.get('category'):
        eqs = db.rows(c, 'equipment', category=r['category'])
    need(eqs, _tr('没有适用的设备：给模型填设备模型 / 设备类型'))
    n = 0
    for e in eqs:
        if db.get(c, 'phm_instance', model=r['id'], equipment=e['id']):
            continue
        iid = db.insert(c, 'phm_instance', {'name': f"{r['name']} · {e['code']}", 'model': r['id'], 'equipment': e['id'], 'part': r.get('part_type'), 'status': 'enabled',
                                            'approval': 'approved', 'env': 'prod'})
        _inst_saved(c, iid, user, 'create')
        n += 1
    return {'msg': _tr('已建 {n} 个模型实例', n=n)}


@saved('phm_instance')
def _inst_saved(c, rid, user, op):
    i = db.get(c, 'phm_instance', rid)
    m = db.get(c, 'phm_model', i['model'])
    pts = eq_points(c, i['equipment'])
    names = []
    for mf in db.rows(c, 'phm_model_feature', model=m['id']):
        f = db.get(c, 'phm_feature', mf['feature'])
        n_ = resolve(pts, f.get('input_point'), f.get('input_role')) if f else None
        names.append(n_ or _tr('{f}：找不到测点', f=(f or {}).get('code', '?')))
    trig = _tr('RUL < {d} 天 或 健康分 < {h}', d=f"{fnum(i.get('rul_trigger_days'), 30):g}", h=f"{fnum(i.get('health_trigger'), 60):g}")
    fv = ','.join(sorted({(db.get(c, 'phm_feature', x['feature']) or {}).get('version', '') for x in db.rows(c, 'phm_model_feature', model=m['id'])}))
    db.update(c, 'phm_instance', rid, {'template': m.get('template'), 'points': _tr('、').join(names)[:190] or None, 'trigger': trig, 'featureset_ver': (m['version'] + ' / ' + fv)[:60],
                                       'next_eval': i.get('next_eval') or now()}, raw=True)


@action('phm_instance', 'submit')
def _inst_submit(c, r, body, user):
    db.update(c, 'phm_instance', r['id'], {'approval': 'pending'}, raw=True)
    notify(c, _tr('模型实例 {code} 待审批上线', code=r['code']), role='engineer', link=f"/e/phm_instance?id={r['id']}")


@action('phm_instance', 'approve')
def _inst_approve(c, r, body, user):
    state(r, 'pending', field='approval')
    db.update(c, 'phm_instance', r['id'], {'approval': 'approved', 'next_eval': now()}, raw=True)


@action('phm_instance', 'reject')
def _inst_reject(c, r, body, user):
    state(r, 'pending', field='approval')
    db.update(c, 'phm_instance', r['id'], {'approval': 'rejected', 'last_result': (body.get('note') or '')[:190] or None}, raw=True)


@action('phm_instance', 'run')
def _inst_run(c, r, body, user):
    res = run_instance(c, r)
    return {'msg': res['text'], **{k: v for k, v in res.items() if k != 'series'}}


def _criticality(c, eid):
    e = db.get(c, 'equipment', eid) or {}
    return e.get('criticality') or e.get('grade') or 'B'


def risk_of(rul_days, horizon, health, crit) -> str:
    """风险：可能性（RUL 占时域比例 / 健康分）× 后果（关键度 A / B / C）。"""
    lik = 0
    if rul_days is not None:
        r = rul_days / max(1, horizon or 60)
        lik = 3 if rul_days <= 7 or r <= 0.25 else 2 if r <= 0.5 else 1
    if health is not None:
        lik = max(lik, 3 if health < 60 else 2 if health < 75 else 1)
    cons = {'A': 3, 'B': 2, 'C': 1}.get(crit or 'B', 2)
    s = lik * cons
    return 'high' if s >= 6 else 'mid' if s >= 3 else 'low'


def spares_ready(c, eid, part_type=None):
    st = db.get(c, 'equip_struct', equipment=eid)
    if not st:
        return 'na'
    lines = [x for x in db.rows(c, 'equip_struct_line', struct=st['id']) if x.get('spare') and x.get('status') != 'removed'
             and (not part_type or (x.get('part_type') or '') == part_type or part_type in (x.get('part_name') or ''))]
    if not lines:
        return 'na'
    for ln in lines:
        sp = db.get(c, 'spare_part', ln['spare'])
        if fnum((sp or {}).get('qty'), 0) < fnum(ln.get('qty'), 1):
            return 'short'
    return 'yes'


def exec_window(c, eid, start, end):
    dt = TABLES['downtime_plan']
    plans = db.rows(c, 'downtime_plan', dt.c.equipment == eid, dt.c.start >= start, dt.c.start <= end, order=dt.c.start, limit=1)
    if plans:
        p = plans[0]
        return _tr('停机计划 {s} ～ {e}', s=db.jsonable(p['start'])[:16], e=db.jsonable(p['end'])[:16])
    return _tr('无停机计划，需另排')


def health_index(c, m, eid, pts=None):
    """模型特征 → 每天的健康指数 HI 序列：[(时间, HI, {特征: 归一化值})]，以及完整率。"""
    pts = pts if pts is not None else eq_points(c, eid)
    look = int(m.get('lookback_days') or 30)
    per_day = defaultdict(dict)
    weights, used = {}, 0
    for mf in db.rows(c, 'phm_model_feature', model=m['id']):
        f = db.get(c, 'phm_feature', mf['feature'])
        if not f:
            continue
        ser, name = daily_series(c, f, eid, look, pts=pts)
        if not ser:
            continue
        used += 1
        base = mf.get('baseline')
        if base is None:
            first = [v for _, v in ser[:7]]
            base = sum(first) / len(first)
        fail = fnum(mf['fail_value'])
        span = fail - base if abs(fail - base) > 1e-9 else 1e-9
        w = fnum(mf.get('weight'), 1) or 1
        weights[f['code']] = w
        for t, v in ser:
            per_day[t][f['code']] = max(0.0, min(1.5, (v - base) / span))
    seq = []
    for t in sorted(per_day):
        d = per_day[t]
        sw = sum(weights[k] for k in d)
        if sw:
            seq.append((t, sum(weights[k] * d[k] for k in d) / sw, d))
    complete = round(len(seq) / (look + 1), 3) if look else 0
    return seq, complete, used


def run_instance(c, inst) -> dict:
    """运行一个模型实例，写实例的最近结果；满足触发条件就生成 / 更新预测结果。"""
    m = db.get(c, 'phm_model', inst['model'])
    algo = db.get(c, 'phm_algo', m['algo']) if m and m.get('algo') else None
    impl = (algo or {}).get('impl') or 'linear'
    t = now()
    eid = inst['equipment']
    horizon = int(m.get('horizon_days') or 60)
    res = {'impl': impl, 'health': None, 'rul_days': None, 'p10': None, 'p90': None, 'confidence': None, 'completeness': None, 'series': [], 'trigger': False, 'text': ''}
    if impl == 'weibull':
        res.update(weibull_rul(c, eid, m))
    else:
        seq, complete, used = health_index(c, m, eid)
        res['completeness'] = complete
        if len(seq) < 3:
            res['text'] = _tr('数据不足：回看期只有 {n} 天有数据', n=len(seq))
        else:
            xs = [(s[0] - seq[0][0]).total_seconds() / 86400 for s in seq]
            hi = [s[1] for s in seq]
            hi_now = hi[-1]
            res['health'] = round(max(0.0, 100 * (1 - min(1.0, hi_now))), 1)
            res['series'] = [{'t': db.jsonable(s[0])[:10], 'hi': round(s[1], 4)} for s in seq]
            if impl in ('linear', 'exponential'):
                if impl == 'linear':
                    lr = linreg(xs, hi)
                    if lr and lr[1] > 1e-5:
                        a, b, r2, se = lr
                        fit_now = a + b * xs[-1]
                        rul = max(0.0, (1 - fit_now) / b)
                        res.update(rul_days=round(rul, 1), confidence=round(r2 * complete, 3),
                                   p10=round(max(0.0, (1 - fit_now) / (b + 1.28 * se)), 1),
                                   p90=round((1 - fit_now) / max(b - 1.28 * se, b * 0.2), 1))
                        for s in res['series']:
                            s['fit'] = round(a + b * ((db.parse_dt(s['t']) - seq[0][0].replace(hour=0, minute=0, second=0)).total_seconds() / 86400), 4)
                else:
                    lr = linreg(xs, [math.log(max(1e-3, h) + 0.05) for h in hi])
                    if lr and lr[1] > 1e-5:
                        a, b, r2, se = lr
                        tf = (math.log(1.05) - a) / b
                        rul = max(0.0, tf - xs[-1])
                        res.update(rul_days=round(rul, 1), confidence=round(r2 * complete, 3),
                                   p10=round(max(0.0, (math.log(1.05) - a) / (b + 1.28 * se) - xs[-1]), 1),
                                   p90=round(max(0.0, (math.log(1.05) - a) / max(b - 1.28 * se, b * 0.2) - xs[-1]), 1))
                        for s, x in zip(res['series'], xs):
                            s['fit'] = round(math.exp(a + b * x) - 0.05, 4)
                cap = max(365, horizon * 6)
                if res['rul_days'] is not None and res['rul_days'] > cap:
                    res.update(rul_days=None, p10=None, p90=None)
                    res['text'] = _tr('健康指数基本平稳（按当前斜率超过 {n} 天才到失效），暂不外推剩余寿命', n=cap)
                elif res['rul_days'] is None:
                    res['text'] = _tr('健康指数没有上升趋势，暂不外推剩余寿命')
            elif impl == 'zscore':
                base = hi[:-1]
                mu, sd = statistics.mean(base), statistics.pstdev(base) or 1e-9
                z = (hi_now - mu) / sd
                res['z'] = round(z, 2)
                res['trigger'] = abs(z) >= 3
                res['confidence'] = complete
            elif impl == 'threshold':
                res['trigger'] = hi_now >= fnum(m.get('warn_hi'), 0.6)
                res['confidence'] = complete
            else:
                res['confidence'] = complete
    if res['rul_days'] is not None and res['rul_days'] <= fnum(inst.get('rul_trigger_days'), 30):
        res['trigger'] = True
    if res['health'] is not None and res['health'] < fnum(inst.get('health_trigger'), 60):
        res['trigger'] = True
    if not res['text']:
        res['text'] = _tr('健康分 {h}，剩余寿命 {r}', h=res['health'] if res['health'] is not None else '—',
                          r=_tr('{d} 天', d=res['rul_days']) if res['rul_days'] is not None else '—')
    db.update(c, 'phm_instance', inst['id'], {'last_run': t, 'next_eval': t + timedelta(hours=24), 'last_health': res['health'], 'last_rul_days': res['rul_days'],
                                              'last_result': res['text'][:190], 'dataset_ver': t.strftime('DS%y%m%d')}, raw=True)
    if res['trigger']:
        res['prediction'] = upsert_prediction(c, inst, m, res, horizon)
    return res


def upsert_prediction(c, inst, m, res, horizon) -> int:
    t = now()
    eid = inst['equipment']
    pt = TABLES['phm_prediction']
    cur = db.rows(c, 'phm_prediction', pt.c.instance == inst['id'], pt.c.status.in_(('pending', 'suggested')), order=pt.c.id.desc(), limit=1)   # 还开着的就更新，不重复出
    rul = res.get('rul_days')
    fail_at = t + timedelta(days=rul) if rul is not None else None
    risk = risk_of(rul, horizon, res.get('health'), _criticality(c, eid))
    vals = {'equipment': eid, 'template': m.get('template'), 'part': inst.get('part') or m.get('part_type'), 'instance': inst['id'], 'model': m['id'],
            'rul_days': rul, 'fail_at': fail_at, 'risk': risk, 'rul_p10': res.get('p10'), 'rul_p90': res.get('p90'), 'horizon_days': horizon,
            'valid_cond': _tr('工况与回看期一致；换部件后重新评估'), 'confidence': res.get('confidence'), 'completeness': res.get('completeness'),
            'health': res.get('health'), 'dataset_ver': f"{inst.get('dataset_ver') or ''} / {inst.get('featureset_ver') or ''}"[:190],
            'risk_coef': round((1 - (res.get('health') or 100) / 100) * {'A': 1.5, 'B': 1.0, 'C': 0.6}.get(_criticality(c, eid), 1.0), 3),
            'spares_ready': spares_ready(c, eid, m.get('part_type')), 'series': res.get('series') or None}
    if fail_at:
        win_end = fail_at - timedelta(days=max(1.0, rul * 0.2))
        win_start = max(t, win_end - timedelta(days=3))
        vals.update(win_start=win_start, win_end=max(win_start, win_end), exec_window=exec_window(c, eid, t, fail_at))
    if cur:
        db.update(c, 'phm_prediction', cur[0]['id'], vals, raw=True)
        return cur[0]['id']
    pid = db.insert(c, 'phm_prediction', {**vals, 'status': 'pending', 'outcome': 'pending'})
    p = db.get(c, 'phm_prediction', pid)
    eq = db.get(c, 'equipment', eid)
    notify(c, _tr('预测结果 {code}：{e} 剩余寿命 {r}，风险 {k}', code=p['code'], e=(eq or {}).get('code') or '', r=_tr('{d} 天', d=rul) if rul is not None else '—',
                  k=_tr(RISK_L.get(risk, risk))), role='maint', level='warn' if risk != 'low' else 'info', link=f'/e/phm_prediction?id={pid}')
    return pid


RISK_L = {'high': '高', 'mid': '中', 'low': '低'}


def weibull_rul(c, eid, m) -> dict:
    """同型号设备的故障间隔（维修工单报修时间）→ 威布尔（中位秩回归，≥ 3 个间隔；不够就按指数分布 / MTBF）：
    从上次故障到现在 t0，时域 H 内的条件失效概率 1 − R(t0+H)/R(t0)，中位剩余寿命。"""
    from .settings import equipment_of_template
    eqs = equipment_of_template(c, m.get('template')) if m.get('template') else [db.get(c, 'equipment', eid)]
    rt = TABLES['repair_order']
    gaps = []
    last_fail = None
    for e in eqs:
        ts_ = sorted(r['reported_at'] for r in db.rows(c, 'repair_order', rt.c.equipment == e['id'], rt.c.reported_at.isnot(None)))
        gaps += [(b - a).total_seconds() / 86400 for a, b in zip(ts_, ts_[1:]) if (b - a).total_seconds() > 3600]
        if e['id'] == eid and ts_:
            last_fail = ts_[-1]
    t0 = (now() - last_fail).total_seconds() / 86400 if last_fail else 30.0
    H = float(m.get('horizon_days') or 60)
    out_ = {'confidence': None, 'completeness': None}
    if len(gaps) >= 3:
        g = sorted(gaps)
        n = len(g)
        xs = [math.log(x) for x in g]
        ys = [math.log(-math.log(1 - (i + 1 - 0.3) / (n + 0.4))) for i in range(n)]
        lr = linreg(xs, ys)
        if lr and lr[1] > 0:
            a, beta, r2, _ = lr
            eta = math.exp(-a / beta)
            R = lambda t: math.exp(-((max(t, 0) / eta) ** beta))   # noqa: E731
            p = 1 - R(t0 + H) / max(R(t0), 1e-12)
            med = eta * (math.log(2) + (t0 / eta) ** beta) ** (1 / beta) - t0
            out_.update(rul_days=round(max(0.0, med), 1), prob=round(p, 3), beta=round(beta, 2), eta=round(eta, 1), confidence=round(r2, 3), completeness=1.0)
            out_['text'] = _tr('威布尔 β={b} η={e} 天：{h} 天内故障概率 {p:.0%}，中位剩余寿命 {r} 天', b=out_['beta'], e=out_['eta'], h=int(H), p=p, r=out_['rul_days'])
            return out_
    if gaps:
        mtbf = sum(gaps) / len(gaps)
        p = 1 - math.exp(-H / mtbf)
        out_.update(rul_days=round(mtbf * math.log(2), 1), prob=round(p, 3), confidence=0.3, completeness=1.0,
                    text=_tr('故障记录不足 3 次，按 MTBF {m} 天的指数分布：{h} 天内故障概率 {p:.0%}', m=round(mtbf, 1), h=int(H), p=p))
    elif m.get('preset_rul_h'):
        out_.update(rul_days=round(fnum(m['preset_rul_h']) / 24 - t0, 1), confidence=0.2, completeness=0.0, text=_tr('没有故障记录，用预设 RUL'))
    else:
        out_['text'] = _tr('没有故障记录，也没有预设 RUL')
    return out_


@tick(900, 'eam_phm_run')
def phm_tick():
    """到点运行模型实例（已批准、运行中、下次评估到了的）。"""
    it = TABLES['phm_instance']
    with db.engine.connect() as c:
        ids = [r['id'] for r in db.rows(c, 'phm_instance', it.c.status == 'enabled', it.c.approval == 'approved',
                                        sa.or_(it.c.next_eval.is_(None), it.c.next_eval <= now()), limit=50)]
    for i in ids:
        with db.engine.begin() as c:
            inst = db.get(c, 'phm_instance', i)
            m = db.get(c, 'phm_model', inst['model'])
            if m and m['status'] == 'published':
                run_instance(c, inst)


# ───────────────────────── 预测结果处置 ─────────────────────────
@action('phm_prediction', 'ignore')
def _pred_ignore(c, r, body, user):
    state(r, 'pending')
    need(body.get('reason'), _tr('请选处置原因'))
    db.update(c, 'phm_prediction', r['id'], {'status': 'ignored', 'reason': int(body['reason']), 'handler': who(user), 'handled_at': now(),
                                             'result': body.get('note') or None}, raw=True)


@action('phm_prediction', 'false_alarm')
def _pred_false(c, r, body, user):
    state(r, 'pending', 'suggested')
    need(body.get('reason'), _tr('请选处置原因'))
    db.update(c, 'phm_prediction', r['id'], {'status': 'false', 'outcome': 'false', 'reason': int(body['reason']), 'handler': who(user), 'handled_at': now(),
                                             'result': body.get('note') or None}, raw=True)


@action('phm_prediction', 'to_suggestion')
def _pred_sug(c, r, body, user):
    state(r, 'pending')
    m = db.get(c, 'phm_model', r['model']) if r.get('model') else None
    fm = db.get(c, 'fault_mode', m['fault_mode']) if m and m.get('fault_mode') else None
    st = body.get('stype') or 'replace'
    txt = _tr('{p}：预计 {d} 前失效（剩余 {r} 天，P10～P90 {a}～{b} 天）。{h}', p=r.get('part') or _tr('设备'), d=db.jsonable(r.get('fail_at'))[:10] if r.get('fail_at') else '—',
              r=r.get('rul_days') if r.get('rul_days') is not None else '—', a=r.get('rul_p10') if r.get('rul_p10') is not None else '—',
              b=r.get('rul_p90') if r.get('rul_p90') is not None else '—', h=(fm or {}).get('handling') or _tr('在建议维护窗口内安排检查 / 更换'))
    sid = db.insert(c, 'maint_suggestion', {'stype': st, 'source': 'prediction', 'source_no': r['code'], 'prediction': r['id'], 'equipment': r['equipment'], 'action': txt,
                                            'priority': 'urgent' if r.get('risk') == 'high' else 'important' if r.get('risk') == 'mid' else 'normal',
                                            'due': r.get('win_end') or r.get('fail_at'), 'status': 'pending', 'submitted_at': now()})
    db.update(c, 'phm_prediction', r['id'], {'status': 'suggested', 'suggestion': sid, 'handler': who(user), 'handled_at': now()}, raw=True)
    s = db.get(c, 'maint_suggestion', sid)
    notify(c, _tr('维护建议 {code} 待审核', code=s['code']), role='maint', link=f'/e/maint_suggestion?id={sid}')
    return {'msg': _tr('已转维护建议 {code}', code=s['code']), 'id': sid, 'url': f'/e/maint_suggestion?id={sid}'}


# ───────────────────────── 设备健康 ─────────────────────────
GRADES = [(90, 'excellent'), (80, 'good'), (70, 'attention'), (60, 'poor'), (-1, 'danger')]


def grade_of(score):
    return next(g for th, g in GRADES if score >= th)


def health_of(c, e) -> dict:
    """设备健康分 + 扣分明细。"""
    from . import alarm as AL
    t = now()
    contrib = []
    score = 100.0
    it, pt = TABLES['phm_instance'], TABLES['phm_prediction']
    inst = [i for i in db.rows(c, 'phm_instance', it.c.equipment == e['id'], it.c.status == 'enabled') if i.get('last_health') is not None]
    if inst:
        mh = min(i['last_health'] for i in inst)
        if mh < 100:
            contrib.append({'kind': 'model', 'text': _tr('预测模型健康分 {h}', h=mh), 'deduct': round(100 - mh, 1)})
        score = min(score, mh)
    rules = [r for r in db.rows(c, 'eval_rule', obj='health', status='active') if e['id'] in {x['id'] for x in AL.targets(c, r)}]
    pts = AL.points_of(c, e['id']) if rules else {}
    ded = 0.0
    for r in rules:
        x = AL.evaluate(c, r, e, pts=pts)
        if x['ok']:
            d = fnum(r.get('deduct'), 10) * (fnum(r.get('weight'), 1) or 1)
            ded += d
            contrib.append({'kind': 'rule', 'text': _tr('{c} {n}：{d}', c=r['code'], n=r['name'], d=x['detail'])[:160], 'deduct': round(d, 1)})
    al = TABLES['alarm']
    n_al = c.execute(sa.select(sa.func.count()).select_from(al).where(al.c.equipment == e['id'], al.c.end.is_(None))).scalar() or 0
    if n_al:
        d = min(20, 5 * n_al)
        ded += d
        contrib.append({'kind': 'alarm', 'text': _tr('未关报警 {n} 条', n=n_al), 'deduct': d})
    mt = TABLES['maint_record']
    n_od = c.execute(sa.select(sa.func.count()).select_from(mt).where(mt.c.equipment == e['id'], mt.c.status == 'overdue')).scalar() or 0
    if n_od:
        d = min(15, 5 * n_od)
        ded += d
        contrib.append({'kind': 'overdue', 'text': _tr('逾期点检 / 保养 {n} 张', n=n_od), 'deduct': d})
    ft = TABLES['fault_report']
    n_fr = c.execute(sa.select(sa.func.count()).select_from(ft).where(ft.c.equipment == e['id'], ft.c.status == 'pending')).scalar() or 0
    if n_fr:
        d = min(15, 5 * n_fr)
        ded += d
        contrib.append({'kind': 'fault', 'text': _tr('待处理故障申报 {n} 张', n=n_fr), 'deduct': d})
    score = round(max(0.0, min(score, 100 - ded)), 1)
    preds = db.rows(c, 'phm_prediction', pt.c.equipment == e['id'], pt.c.status.in_(('pending', 'suggested')))
    rul = min((p['rul_days'] for p in preds if p.get('rul_days') is not None), default=None)
    crit = e.get('criticality') or e.get('grade') or 'B'
    return {'score': score, 'grade': grade_of(score), 'risk': risk_of(rul, 60, score, crit), 'criticality': crit, 'contributors': contrib, 'rul_days': rul,
            'predictions': len(preds), 't': t}


@tick(3600, 'eam_health')
def health_tick():
    with db.engine.begin() as c:
        for e in db.rows(c, 'equipment'):
            if e.get('status') == 'scrapped':
                continue
            h = health_of(c, e)
            db.insert(c, 'health_snapshot', {'equipment': e['id'], 't': h['t'], 'score': h['score'], 'grade': h['grade'], 'risk': h['risk'], 'criticality': h['criticality'],
                                             'contributors': h['contributors']}, raw=True)
            if (e.get('health_score'), e.get('health_grade')) != (h['score'], h['grade']):
                db.update(c, 'equipment', e['id'], {'health_score': h['score'], 'health_grade': h['grade']}, raw=True)


def latest_scores(c, eids) -> dict:
    return {e['id']: e['health_score'] for e in db.rows(c, 'equipment', TABLES['equipment'].c.id.in_(list(eids) or [-1])) if e.get('health_score') is not None}


def top_risk(c, eids, n=8) -> list:
    rows = []
    for e in db.rows(c, 'equipment', TABLES['equipment'].c.id.in_(list(eids) or [-1]), TABLES['equipment'].c.health_score.isnot(None)):
        crit = e.get('criticality') or e.get('grade') or 'B'
        rk = risk_of(None, 60, e['health_score'], crit)
        rows.append({'id': e['id'], 'code': e['code'], 'name': e['name'], 'score': e['health_score'], 'risk': rk, 'risk_label': _tr(RISK_L[rk])})
    rows.sort(key=lambda r: ({'high': 0, 'mid': 1, 'low': 2}[r['risk']], r['score']))
    return [r for r in rows if r['risk'] != 'low'][:n]


def _scoped(c, user):
    sc = perms.scope_cond(user, 'equipment')
    return db.rows(c, 'equipment', *([sc] if sc is not None else []), order=TABLES['equipment'].c.code)


def _workshop(c, e, cache):
    from .reports import workshop_of
    w = workshop_of(c, e, cache)
    if w and ('w', w) not in cache:
        cache[('w', w)] = (db.get(c, 'workshop', w) or {}).get('name')
    return cache.get(('w', w)) if w else None


@router.get('/api/phm/health')
def health_list(q: str = '', user=Depends(perms.require(P_VIEW))):
    hs = TABLES['health_snapshot']
    with db.engine.connect() as c:
        cache = {}
        rows = []
        cnt = defaultdict(int)
        for e in _scoped(c, user):
            if q and q.lower() not in f"{e['code']} {e['name']}".lower():
                continue
            if e.get('etype') in ('buffer', 'sink', 'cell', 'plc', 'gateway', 'switch', 'mes', 'crew'):
                continue
            h = health_of(c, e)
            trend = [s for s, in c.execute(sa.select(hs.c.score).where(hs.c.equipment == e['id']).order_by(hs.c.t.desc()).limit(24)).all()][::-1]
            rows.append({'id': e['id'], 'code': e['code'], 'name': e['name'], 'workshop': _workshop(c, e, cache), 'score': h['score'], 'grade': h['grade'], 'risk': h['risk'],
                         'criticality': h['criticality'], 'rul_days': h['rul_days'], 'predictions': h['predictions'], 'trend': trend,
                         'deduct': h['contributors'][:3], 'cases': len(db.rows(c, 'phm_case', TABLES['phm_case'].c.equipment == e['id'],
                                                                               TABLES['phm_case'].c.status.in_(('investigating', 'suggested'))))})
            cnt[h['grade']] += 1
    rows.sort(key=lambda r: r['score'])
    return {'items': rows, 'counts': dict(cnt)}


@router.get('/api/phm/health/{eid}')
def health_detail(eid: int, user=Depends(perms.require(P_VIEW))):
    """单台设备：健康分与扣分、测点实时值、设备履历（维修 / 点检保养 / 报警 / 案例 / 预测，近 90 天）、健康趋势（30 天快照）。"""
    t = now()
    with db.engine.connect() as c:
        e = db.get(c, 'equipment', eid)
        need(e, _tr('记录不存在'), 404)
        if not perms.in_scope(user, 'equipment', e):
            raise HTTPException(404, _tr('记录不存在'))
        h = health_of(c, e)
        tl = db.metadata.tables['tag_latest']
        roles = {x['name']: (x.get('role'), x.get('unit'), x.get('desc')) for x in db.rows(c, 'tag_point', equipment=eid)}
        pts = [{'name': r[0], 'ident': r[0].split('/')[-1], 'value': r[1] if r[1] is not None else r[2], 'unit': (roles.get(r[0]) or (None, None, None))[1],
                'role': (roles.get(r[0]) or (None,))[0], 'desc': (roles.get(r[0]) or (None, None, None))[2], 'ts': db.jsonable(r[3])}
               for r in c.execute(sa.select(tl.c.name, tl.c.num, tl.c.value, tl.c.ts).where(tl.c.equipment == eid).order_by(tl.c.name)).all()]
        since = t - timedelta(days=90)
        hist = []
        rt, mt, al = TABLES['repair_order'], TABLES['maint_record'], TABLES['alarm']
        for r in db.rows(c, 'repair_order', rt.c.equipment == eid, rt.c.reported_at >= since):
            hist.append({'t': db.jsonable(r['reported_at']), 'kind': 'repair', 'code': r['code'], 'text': r['fault'], 'status': r['status'], 'link': f"/e/repair_order?id={r['id']}"})
        for r in db.rows(c, 'maint_record', mt.c.equipment == eid, sa.or_(mt.c.plan_time >= since, mt.c.time >= since)):
            hist.append({'t': db.jsonable(r.get('end_time') or r.get('plan_time') or r.get('time')), 'kind': r.get('kind') or 'spot', 'code': r['code'],
                         'text': _tr('异常 {n} 项', n=r.get('abnormal') or 0), 'status': r.get('status'), 'link': f"/e/maint_record?id={r['id']}"})
        for r in db.rows(c, 'alarm', al.c.equipment == eid, al.c.start >= since, order=al.c.start.desc(), limit=50):
            hist.append({'t': db.jsonable(r['start']), 'kind': 'alarm', 'code': '', 'text': r['msg'], 'status': 'open' if not r.get('end') else 'closed', 'link': f"/e/alarm?id={r['id']}"})
        for r in db.rows(c, 'phm_case', equipment=eid):
            hist.append({'t': db.jsonable(r['opened_at']), 'kind': 'case', 'code': r['code'], 'text': r['title'], 'status': r['status'], 'link': f"/e/phm_case?id={r['id']}"})
        for r in db.rows(c, 'phm_prediction', equipment=eid):
            hist.append({'t': db.jsonable(r['created_at']), 'kind': 'prediction', 'code': r['code'], 'text': _tr('剩余寿命 {d} 天', d=r['rul_days']) if r.get('rul_days') is not None else '',
                         'status': r['status'], 'link': f"/e/phm_prediction?id={r['id']}"})
        hist.sort(key=lambda x: x['t'] or '', reverse=True)
        hs = TABLES['health_snapshot']
        trend = [{'t': db.jsonable(a), 's': b} for a, b in c.execute(sa.select(hs.c.t, hs.c.score).where(hs.c.equipment == eid, hs.c.t >= t - timedelta(days=30)).order_by(hs.c.t)).all()]
        inst = attach_labels(c, 'phm_instance', db.rows(c, 'phm_instance', equipment=eid))
    return {'equipment': out([e])[0], **{k: v for k, v in h.items() if k != 't'}, 'points': pts, 'history': hist[:120], 'trend': trend, 'instances': out(inst)}


# ───────────────────────── 劣化分析 ─────────────────────────
def judge_dev(dev):
    a = abs(dev)
    return 'severe' if a >= 0.5 else 'degrading' if a >= 0.25 else 'attention' if a >= 0.1 else 'normal'


ADVICE = {'normal': '保持当前点检 / 保养周期', 'attention': '缩短点检周期，关注趋势', 'degrading': '安排检查，准备备件',
          'severe': '尽快停机检查，必要时开诊断案例 / 维护建议'}


@router.get('/api/phm/degradation')
def degradation(equipment: int, period: int = 7, user=Depends(perms.require(P_VIEW))):
    """特征指标：本周期值（最近 period 天）、基准值（30 天前那周 / 模型基准）、偏离比例、技术判断、建议动作 + 每天曲线。"""
    t = now()
    with db.engine.connect() as c:
        e = db.get(c, 'equipment', equipment)
        need(e, _tr('记录不存在'), 404)
        pts = eq_points(c, equipment)
        feats = [f for f in db.rows(c, 'phm_feature', status='active', order=TABLES['phm_feature'].c.code)]
        base_of = {}
        for i in db.rows(c, 'phm_instance', equipment=equipment):
            for mf in db.rows(c, 'phm_model_feature', model=i['model']):
                if mf.get('baseline') is not None:
                    base_of[mf['feature']] = mf['baseline']
        rows = []
        for f in feats:
            ser, name = daily_series(c, f, equipment, 30, pts=pts)
            if len(ser) < 2:
                continue
            cur_part = [v for d, v in ser if d >= t - timedelta(days=max(1, period))]
            base = base_of.get(f['id'])
            if base is None and f.get('calc') in ('slope', 'delta'):      # 趋势类特征没给模型基准时，基准 = 0（不上升）；用开头几天的斜率当基准会把早期的故障波动带进来
                base = 0.0
            if base is None:
                bpart = [v for _, v in ser[:7]]
                base = sum(bpart) / len(bpart)
            curv = sum(cur_part) / len(cur_part) if cur_part else ser[-1][1]
            # 偏离比例：相对基准；基准接近 0（斜率、变化量类特征）时改用序列波动做分母，避免小基准放大噪声
            spread = 2 * statistics.pstdev([v for _, v in ser]) if len(ser) > 2 else 0.0
            den = max(abs(base), spread)
            if f.get('calc') in ('slope', 'delta'):      # 平稳信号的斜率波动极小，只拿波动做分母会把每天 0.03 ℃ 判成严重：一个窗口内升高正常水平的 10% 才算偏离 1
                lv = [v for _, v in daily_series(c, {**f, 'calc': 'mean'}, equipment, 30, pts=pts)[0]]
                rise = 0.1 * abs(sum(lv) / len(lv)) if lv else 0.0
                den = max(den, rise / max((fnum(f.get('window_h'), 24) or 24) / 24, 1e-9) if f['calc'] == 'slope' else rise)
            dev = (curv - base) / den if den > 1e-9 else 0.0
            j = judge_dev(max(0.0, dev) if f.get('calc') in ('slope', 'delta') else dev)     # 趋势类特征只有上升才算劣化
            rows.append({'feature': f['code'], 'name': f['name'], 'point': name, 'ident': name.split('/')[-1] if name else '', 'unit': f.get('unit') or (pts.get(name) or {}).get('unit'),
                         'current': round(curv, 4), 'baseline': round(base, 4), 'deviation': round(dev, 4), 'judge': j, 'advice': _tr(ADVICE[j]),
                         'series': [{'t': db.jsonable(d)[:10], 'v': round(v, 4)} for d, v in ser]})
    rows.sort(key=lambda r: -abs(r['deviation']))
    return {'equipment': {'id': e['id'], 'code': e['code'], 'name': e['name']}, 'period': period, 'rows': rows}


# ───────────────────────── 风险分析 ─────────────────────────
@router.get('/api/phm/risk')
def risk_analysis(user=Depends(perms.require(P_VIEW))):
    with db.engine.connect() as c:
        cache = {}
        rows, matrix = [], defaultdict(lambda: {'high': 0, 'mid': 0, 'low': 0})
        ct, pt = TABLES['phm_case'], TABLES['phm_prediction']
        for e in _scoped(c, user):
            if e.get('etype') in ('buffer', 'sink', 'cell', 'plc', 'gateway', 'switch', 'mes', 'crew'):
                continue
            h = health_of(c, e)
            ws = _workshop(c, e, cache) or _tr('未分配车间')
            rows.append({'id': e['id'], 'code': e['code'], 'name': e['name'], 'etype': e.get('etype'), 'workshop': ws, 'grade': e.get('grade'),
                         'criticality': h['criticality'], 'score': h['score'], 'risk': h['risk'],
                         'cases': c.execute(sa.select(sa.func.count()).select_from(ct).where(ct.c.equipment == e['id'], ct.c.status.in_(('investigating', 'suggested')))).scalar(),
                         'predictions': h['predictions']})
            matrix[ws][h['risk']] += 1
    rows.sort(key=lambda r: ({'high': 0, 'mid': 1, 'low': 2}[r['risk']], r['score']))
    return {'rows': rows, 'matrix': [{'workshop': k, **v} for k, v in matrix.items()]}


# ───────────────────────── 数据健康 ─────────────────────────
@router.get('/api/phm/data_health')
def data_health(equipment: int = 0, hours: int = 24, user=Depends(perms.require(P_VIEW))):
    """测点数据质量：采样周期（采集点设的或按时间间隔中位数估）、应采 / 实收、完整率、最大缺失、时钟偏差（时间戳超前数据时钟）、
    最近上报、坏质量比例、卡死（窗口内值不变）、跳变（相邻差 > 6σ），质量状态与模型可用。"""
    from ..schema import ts_point_t, ts_raw_t
    t = now()
    s = t - timedelta(hours=hours)
    with db.engine.connect() as c:
        eqs = {e['id']: e for e in _scoped(c, user)}
        conds = [ts_point_t.c.equipment.isnot(None)]
        if equipment:
            conds.append(ts_point_t.c.equipment == equipment)
        pts = c.execute(sa.select(ts_point_t).where(*conds).order_by(ts_point_t.c.equipment, ts_point_t.c.name).limit(600)).mappings().all()
        periods = {(x['equipment'], x['name']): x.get('period_ms') for x in db.rows(c, 'tag_point') if x.get('equipment')}
        rows, cache = [], {}
        for p in pts:
            e = eqs.get(p['equipment'])
            if not e or p['dtype'] != 'num':
                continue
            raw = c.execute(sa.select(ts_raw_t.c.ts, ts_raw_t.c.value, ts_raw_t.c.q).where(ts_raw_t.c.point == p['id'], ts_raw_t.c.ts >= s, ts_raw_t.c.ts < t)
                            .order_by(ts_raw_t.c.ts).limit(20000)).all()
            tss = [r[0] for r in raw]
            gaps = [(b - a).total_seconds() for a, b in zip(tss, tss[1:])]
            per = (periods.get((p['equipment'], p['name'])) or 0) / 1000 or (statistics.median(gaps) if gaps else None)
            exp_n = int(hours * 3600 / per) if per else None
            n = len(raw)
            first_gap = (tss[0] - s).total_seconds() if tss else hours * 3600
            last_gap = (t - tss[-1]).total_seconds() if tss else hours * 3600
            max_gap = max(gaps + [first_gap, last_gap]) if per else None
            vals = [r[1] for r in raw if r[1] is not None]
            sd = statistics.pstdev(vals) if len(vals) > 2 else 0
            stuck = len(vals) >= 10 and sd == 0
            jumps = sum(1 for a, b in zip(vals, vals[1:]) if sd and abs(b - a) > 6 * sd)
            bad = sum(1 for r in raw if (r[2] or 0) == 2)
            comp = round(min(1.0, n / exp_n), 4) if exp_n else (1.0 if n else 0.0)
            skew = round(((p.get('last_ts') or t) - t).total_seconds(), 1)
            latency = round((t - p['last_ts']).total_seconds(), 1) if p.get('last_ts') else None
            issues = []
            if comp < 0.95:
                issues.append(_tr('完整率 {v:.0%}', v=comp))
            if stuck:
                issues.append(_tr('值卡死不变'))
            if jumps:
                issues.append(_tr('跳变 {n} 次', n=jumps))
            if bad:
                issues.append(_tr('坏质量 {n} 条', n=bad))
            if skew > 60:
                issues.append(_tr('时间戳超前 {s} 秒', s=skew))
            if latency is not None and per and latency > max(300, 5 * per):
                issues.append(_tr('超过 {m} 分钟没上报', m=round(latency / 60)))
            st = 'bad' if comp < 0.8 or stuck or not n else 'warn' if issues else 'good'
            rows.append({'equipment_id': e['id'], 'equipment': e['code'], 'name': e['name'], 'workshop': _workshop(c, e, cache), 'point': p['name'], 'ident': p['name'].split('/')[-1],
                         'key': p['key'], 'unit': p.get('unit'), 'period_s': round(per, 1) if per else None, 'expected': exp_n, 'received': n, 'completeness': comp,
                         'max_gap_s': round(max_gap, 1) if max_gap is not None else None, 'skew_s': skew, 'last': db.jsonable(p.get('last_ts')), 'latency_s': latency,
                         'status': st, 'issues': issues, 'usable': comp >= 0.8 and not stuck, 'scoring': _tr('完整率 ≥ 95% 且无卡死 / 跳变 / 坏质量 = 良好；完整率 < 80% 或卡死 = 差')})
    cnt = defaultdict(int)
    for r in rows:
        cnt[r['status']] += 1
    rows.sort(key=lambda r: ({'bad': 0, 'warn': 1, 'good': 2}[r['status']], r['completeness']))
    return {'hours': hours, 'rows': rows, 'counts': dict(cnt)}


# ───────────────────────── 模型评估（回测） ─────────────────────────
def evaluate_models(c, months=12, tol=0.3) -> list:
    """按历史事件评估每个预测模型：
      命中 = 预测之后、预计失效 +（时域 × tol）之前这台设备真的报修了（或案例确认 / 建议已完成）；误报 = 过了这个期限没报修、或人工标了误报；待判定 = 还没到期限；
      漏报 = 模型实例覆盖的设备报修了，但前一个时域内没有任何预测。精确率 = 命中 /（命中 + 误报），召回率 = 命中 /（命中 + 漏报），提前期 = 报修时间 − 预测时间。"""
    t = now()
    since = t - timedelta(days=30 * months)
    rt, pt = TABLES['repair_order'], TABLES['phm_prediction']
    target_p = fnum(db.setting(c, 'phm_eval_precision', 0.7), 0.7)
    target_r = fnum(db.setting(c, 'phm_eval_recall', 0.6), 0.6)
    out_ = []
    for m in db.rows(c, 'phm_model', order=TABLES['phm_model'].c.code):
        horizon = int(m.get('horizon_days') or 60)
        insts = db.rows(c, 'phm_instance', model=m['id'])
        eqs = {i['equipment'] for i in insts}
        preds = db.rows(c, 'phm_prediction', pt.c.model == m['id'], pt.c.created_at >= since)
        fails = {e: sorted(r['reported_at'] for r in db.rows(c, 'repair_order', rt.c.equipment == e, rt.c.reported_at >= since, rt.c.reported_at.isnot(None))
                           if r.get('src_biz') != 'phm') for e in eqs}
        hit = false = pend = 0
        leads = []
        used = set()
        for p in preds:
            deadline = (p.get('fail_at') or p['created_at'] + timedelta(days=horizon)) + timedelta(days=horizon * tol)
            f = next((x for x in fails.get(p['equipment'], []) if p['created_at'] <= x <= deadline), None)
            if p.get('status') == 'false' or p.get('outcome') == 'false':
                false += 1
                oc = 'false'
            elif f is not None:
                hit += 1
                leads.append((f - p['created_at']).total_seconds() / 86400)
                used.add((p['equipment'], f))
                oc = 'hit'
            elif deadline < t:
                false += 1
                oc = 'false'
            else:
                pend += 1
                oc = 'pending'
            if p.get('outcome') != oc:
                db.update(c, 'phm_prediction', p['id'], {'outcome': oc, 'actual_fail_at': f}, raw=True)
        miss = 0
        for e, fl in fails.items():
            for f in fl:
                if (e, f) in used:
                    continue
                if not any(p['equipment'] == e and f - timedelta(days=horizon) <= p['created_at'] <= f and p.get('status') != 'false' for p in preds):
                    miss += 1
        prec = hit / (hit + false) if hit + false else None
        rec = hit / (hit + miss) if hit + miss else None
        ok_ = prec is not None and rec is not None and prec >= target_p and rec >= target_r
        algo = db.get(c, 'phm_algo', m['algo']) if m.get('algo') else None
        out_.append({'id': m['id'], 'code': m['code'], 'name': m['name'], 'version': m['version'], 'output': m.get('output'), 'algo': (algo or {}).get('name'),
                     'instances': len(insts), 'events': len(preds), 'pending': pend, 'hit': hit, 'false': false, 'miss': miss,
                     'precision': round(prec, 3) if prec is not None else None, 'recall': round(rec, 3) if rec is not None else None,
                     'lead_days': round(sum(leads) / len(leads), 1) if leads else None,
                     'verdict': 'pass' if ok_ else ('insufficient' if prec is None or rec is None else 'fail'), 'targets': [target_p, target_r]})
    return out_


@router.get('/api/phm/evaluation')
def evaluation(months: int = 12, user=Depends(perms.require(P_VIEW))):
    with db.engine.begin() as c:
        rows = evaluate_models(c, months)
    t = now()
    lines = [_tr('评价周期：{a} ～ {b}（近 {m} 个月），口径参照 GB/T 43555-2023：精确率 = 命中 /（命中 + 误报），召回率 = 命中 /（命中 + 漏报），提前期 = 实际故障 − 预测时间。',
                 a=(t - timedelta(days=30 * months)).strftime('%Y-%m'), b=t.strftime('%Y-%m'), m=months)]
    for r in rows:
        v = {'pass': _tr('达标'), 'fail': _tr('未达标'), 'insufficient': _tr('事件不足，暂不判定')}[r['verdict']]
        lines.append(_tr('{c} {n}：{i} 个实例、{e} 个预测事件，命中 {h} / 误报 {f} / 漏报 {m} / 待判定 {p}，精确率 {pr}，召回率 {rc}，平均提前 {ld} 天 → {v}',
                         c=r['code'], n=r['name'], i=r['instances'], e=r['events'], h=r['hit'], f=r['false'], m=r['miss'], p=r['pending'],
                         pr=f"{r['precision']:.0%}" if r['precision'] is not None else '—', rc=f"{r['recall']:.0%}" if r['recall'] is not None else '—',
                         ld=r['lead_days'] if r['lead_days'] is not None else '—', v=v))
    return {'months': months, 'rows': rows, 'report': '\n'.join(lines)}


# ───────────────────────── 备件需求预测 ─────────────────────────
def spare_demand(c, days=90) -> list:
    """备件需求：① 预测结果（预计失效前要换的部件 → 设备结构里对应的备件）② 结构部件按运行小时到设计寿命的日期 ③ 保养计划下次工单要用的领用（近 90 天同计划领用均值）。
    逐项比较“需求时间前（含采购提前期）的累计需求”和当前库存 / 安全库存，给风险与建议。"""
    t = now()
    rows = []
    pt = TABLES['phm_prediction']
    for p in db.rows(c, 'phm_prediction', pt.c.status.in_(('pending', 'suggested')), pt.c.fail_at.isnot(None), pt.c.fail_at <= t + timedelta(days=days)):
        st = db.get(c, 'equip_struct', equipment=p['equipment'])
        lines = [x for x in (db.rows(c, 'equip_struct_line', struct=st['id']) if st else []) if x.get('status') != 'removed'
                 and (not p.get('part') or (x.get('part_type') or '') == p['part'] or p['part'] in (x.get('part_name') or '') or (x.get('part_type') or '') in p['part'])]
        lines = [x for x in lines if x.get('spare')] or lines[:1]       # 有备件的部件优先；都没有就只报一条“没有对应备件”
        for ln in lines or [None]:
            rows.append({'source': 'prediction', 'source_no': p['code'], 'equipment': p['equipment'], 'part': (ln or {}).get('part_name') or p.get('part'),
                         'spare': (ln or {}).get('spare'), 'qty': fnum((ln or {}).get('qty'), 1), 'need_at': p.get('win_start') or p['fail_at'], 'rul_days': p.get('rul_days')})
    for st in db.rows(c, 'equip_struct'):
        e = db.get(c, 'equipment', st['equipment'])
        if not e:
            continue
        per_day = max(1.0, fnum(db.setting(c, 'phm_run_hours_per_day', 16), 16))
        for ln in db.rows(c, 'equip_struct_line', struct=st['id']):
            if not ln.get('life_hours') or ln.get('status') == 'removed':
                continue
            left_h = fnum(ln['life_hours']) - fnum(ln.get('run_hours'), 0)
            d = left_h / per_day
            if d <= days:
                rows.append({'source': 'life', 'source_no': st['code'], 'equipment': e['id'], 'part': ln['part_name'], 'spare': ln.get('spare'), 'qty': fnum(ln.get('qty'), 1),
                             'need_at': t + timedelta(days=max(0.0, d)), 'rul_days': round(d, 1)})
    tt, mp = TABLES['spare_txn'], TABLES['maint_plan']
    for p in db.rows(c, 'maint_plan', mp.c.status == 'active', mp.c.next_gen.isnot(None), mp.c.next_gen <= t + timedelta(days=days)):
        used = defaultdict(float)
        for x in c.execute(sa.select(tt.c.spare, tt.c.qty).join(TABLES['maint_record'], TABLES['maint_record'].c.id == tt.c.maint_record)
                           .where(TABLES['maint_record'].c.plan == p['id'], tt.c.kind == 'issue', tt.c.time >= t - timedelta(days=90))).all():
            used[x[0]] += x[1] or 0
        n_orders = max(1, len(db.rows(c, 'maint_record', plan=p['id'], limit=50)))
        for sp, q in used.items():
            rows.append({'source': 'plan', 'source_no': p['code'], 'equipment': p.get('equipment'), 'part': '', 'spare': sp, 'qty': round(q / n_orders, 2),
                         'need_at': p['next_gen'], 'rul_days': None})
    # 汇总到备件：按需求时间排序累计，和库存比
    by = defaultdict(list)
    for r in rows:
        by[r['spare']].append(r)
    out_ = []
    for sp_id, lst in by.items():
        lst.sort(key=lambda r: r['need_at'])
        sp = db.get(c, 'spare_part', sp_id) if sp_id else None
        stock = fnum((sp or {}).get('qty'), 0)
        safety = fnum((sp or {}).get('min_qty'), 0)
        lead = int((sp or {}).get('lead_days') or 7)
        cum = 0.0
        for r in lst:
            cum += r['qty']
            e = db.get(c, 'equipment', r['equipment']) if r.get('equipment') else None
            days_to = (r['need_at'] - t).total_seconds() / 86400
            gap = cum + safety - stock
            if not sp:
                risk, sug = 'high', _tr('设备结构里没有对应备件：通知建备件档案')
            elif cum > stock and days_to <= lead:
                risk, sug = 'high', _tr('库存不够且采购提前期 {l} 天已来不及：紧急采购 {q:g}', l=lead, q=max(cum - stock, 0))
            elif gap > 0:
                risk, sug = 'mid', _tr('建议在 {d} 前采购 {q:g}', d=(r['need_at'] - timedelta(days=lead)).strftime('%m-%d'), q=gap)
            else:
                risk, sug = 'low', _tr('库存充足')
            out_.append({'spare_id': sp_id, 'spare': (sp or {}).get('name') or r['part'] or '—', 'spare_code': (sp or {}).get('code'), 'source': r['source'],
                         'source_no': r['source_no'], 'equipment': (e or {}).get('code'), 'part': r['part'], 'rul_days': r['rul_days'],
                         'need_at': db.jsonable(r['need_at'])[:10], 'qty': r['qty'], 'cum': round(cum, 2), 'stock': stock, 'safety': safety, 'lead_days': lead,
                         'risk': risk, 'gap': round(max(0.0, gap), 2), 'suggestion': sug})
    out_.sort(key=lambda r: ({'high': 0, 'mid': 1, 'low': 2}[r['risk']], r['need_at']))
    return out_


@router.get('/api/phm/spares')
def spares(days: int = 90, user=Depends(perms.require(P_VIEW))):
    with db.engine.connect() as c:
        rows = spare_demand(c, days)
    return {'days': days, 'rows': rows, 'shortage': [r for r in rows if r['risk'] != 'low']}


@router.post('/api/phm/spares/push')
def spares_push(body: dict = Body(default={}), user=Depends(perms.require('spare.spare_part.update'))):
    """推送备件清单 → 请购单（内置 ERP）；没有内置 ERP 时发站内信给采购 / 计划。"""
    from ..services.exec_erp import has, spare_material, supplier_id
    with db.engine.begin() as c:
        rows = [r for r in spare_demand(c, int(body.get('days') or 90)) if r['risk'] != 'low' and r['spare_id']]
        if body.get('spares'):
            rows = [r for r in rows if r['spare_id'] in set(body['spares'])]
        need_by = {}
        for r in rows:
            need_by.setdefault(r['spare_id'], r)
            need_by[r['spare_id']] = max(need_by[r['spare_id']], r, key=lambda x: x['gap'])
        need(need_by, _tr('没有需要采购的备件'))
        codes = []
        if has('purchase_req'):
            for sid, r in need_by.items():
                sp = db.get(c, 'spare_part', sid)
                rid = db.insert(c, 'purchase_req', {'material': spare_material(c, sp), 'qty': max(1.0, r['gap']), 'need_date': db.parse_dt(r['need_at']).date(),
                                                    'supplier': supplier_id(c, sp['supplier']), 'requester': who(user), 'source': 'spare', 'status': 'submitted',
                                                    'reason': _tr('备件需求预测：{s} 在 {d} 前需要 {q:g}（来源 {src}）', s=sp['name'], d=r['need_at'], q=r['cum'], src=r['source_no'])})
                codes.append(db.get(c, 'purchase_req', rid)['code'])
        else:
            notify(c, _tr('备件需求预测：{n} 项需要采购', n=len(need_by)), '\n'.join(f"{r['spare']} × {r['gap']:g}" for r in need_by.values()), role='buyer', level='warn',
                   link='/phm?tab=spares')
    return {'ok': True, 'codes': codes, 'msg': _tr('已生成请购单 {v}', v=_tr('、').join(codes)) if codes else _tr('已通知采购')}


@router.post('/api/phm/spares/notify')
def spares_notify(body: dict = Body(default={}), user=Depends(perms.require(P_VIEW))):
    """没有备件档案的部件：通知设备员建档。"""
    with db.engine.begin() as c:
        parts = sorted({f"{r['equipment']} {r['part']}" for r in spare_demand(c, int(body.get('days') or 90)) if not r['spare_id']})
        if parts:
            notify(c, _tr('{n} 个部件还没有备件档案', n=len(parts)), '\n'.join(parts), role='maint', level='warn', link='/e/spare_part')
    return {'ok': True, 'msg': _tr('已通知设备员给 {n} 个部件建备件档案', n=len(parts)) if parts else _tr('部件都已有备件档案')}


# ───────────────────────── 价值追踪 ─────────────────────────
def downtime_rate(c, e) -> tuple:
    """每小时停机损失：设备 > 产线 > 车间 > 工厂（费率类型“停机损失”，取最新生效的）；返回 (费率, 来源)。"""
    ct = TABLES['cost_rate']
    rates = db.rows(c, 'cost_rate', ct.c.kind == 'downtime', order=(ct.c.valid_from.desc(), ct.c.id.desc()))
    ws = None
    if e.get('line'):
        ln = db.get(c, 'line', e['line'])
        ws = (ln or {}).get('workshop')
    ws = e.get('workshop') or ws
    for lvl, test in (('equipment', lambda r: r.get('equipment') == e['id']), ('line', lambda r: e.get('line') and r.get('line') == e['line']),
                      ('workshop', lambda r: ws and r.get('workshop') == ws), ('plant', lambda r: r.get('level') == 'plant' or not (r.get('equipment') or r.get('line') or r.get('workshop')))):
        hit = next((r for r in rates if test(r)), None)
        if hit:
            return fnum(hit['rate'], 0), f"{hit['code']} {hit['name']}"
    return fnum(db.setting(c, 'phm_downtime_rate', 0), 0), _tr('系统默认')


@router.get('/api/phm/value')
def value_tracking(months: int = 12, user=Depends(perms.require(P_VIEW))):
    t = now()
    since = t - timedelta(days=30 * months)
    ct, rt = TABLES['phm_case'], TABLES['repair_order']
    with db.engine.connect() as c:
        cases = []
        for k in db.rows(c, 'phm_case', ct.c.status == 'closed', ct.c.closed_at >= since, order=ct.c.closed_at.desc()):
            e = db.get(c, 'equipment', k['equipment']) or {}
            fm = db.get(c, 'fault_mode', k['fault_mode']) if k.get('fault_mode') else None
            avoided = k['conclusion'] in ('avoided', 'confirmed')
            hrs = fnum(k.get('avoided_h'), 0) or (fnum((fm or {}).get('downtime_h'), 0) if avoided else 0)
            rate, src = downtime_rate(c, e)
            sug = db.get(c, 'maint_suggestion', k['suggestion']) if k.get('suggestion') else None
            cases.append({'id': k['id'], 'code': k['code'], 'equipment': e.get('code'), 'etype': e.get('etype'), 'conclusion': k['conclusion'], 'avoided': avoided,
                          'hours': round(hrs, 1), 'rate': rate, 'rate_src': src, 'loss_avoided': round(hrs * rate, 2), 'suggestion': (sug or {}).get('code'),
                          'closed_at': db.jsonable(k['closed_at'])})
        by_eq = defaultdict(lambda: {'cases': 0, 'hours': 0.0, 'loss': 0.0})
        for x in cases:
            b = by_eq[x['equipment']]
            b['cases'] += 1
            b['hours'] += x['hours']
            b['loss'] += x['loss_avoided']
        reps = db.rows(c, 'repair_order', rt.c.reported_at >= since)
        pred = [r for r in reps if r.get('src_biz') == 'phm' or r.get('suggestion')]
        corr = [r for r in reps if r not in pred]

        def stat(lst):
            dts = [fnum(r.get('downtime_min'), 0) / 60 for r in lst if r.get('downtime_min')]
            cost = [fnum(r.get('total_cost'), 0) for r in lst]
            return {'count': len(lst), 'avg_downtime_h': round(sum(dts) / len(dts), 2) if dts else None, 'avg_cost': round(sum(cost) / len(cost), 2) if cost else None,
                    'total_cost': round(sum(cost), 2)}
        strategy = {'predictive': stat(pred), 'corrective': stat(corr)}
    total = {'cases': len(cases), 'avoided_cases': sum(1 for x in cases if x['avoided']), 'hours': round(sum(x['hours'] for x in cases), 1),
             'loss': round(sum(x['loss_avoided'] for x in cases), 2)}
    return {'months': months, 'cases': cases, 'by_equipment': [{'equipment': k, **{kk: round(vv, 2) if isinstance(vv, float) else vv for kk, vv in v.items()}}
                                                                for k, v in sorted(by_eq.items(), key=lambda kv: -kv[1]['loss'])],
            'strategy': strategy, 'total': total}
