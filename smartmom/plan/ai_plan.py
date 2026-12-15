"""计划的 AI 分析（规则版 + 大模型版）：主计划编排建议、方案对比、瓶颈与加班建议、交期承诺风险、例外处置、预测消耗偏差、计划订单原因、供需失衡原因、变更影响。
AI 功能开关“计划 AI 分析”（plan_ai）开启并配置了大模型时改写成建议，否则给规则版；只返回文字，不改数据。"""
import json

from .. import db
from ..i18n import _tr
from . import common as K

FEATURE = ('plan_ai', '计划 AI 分析', '主计划 / 模拟 / 负荷 / 可承诺 / 例外 / 预测消耗 / 计划订单页面上的 AI 分析与起草（关闭时用规则版）')


def _llm(task, facts, rule_text):
    try:
        from ..services import ai_switch
        from ..services.ai import chat_once, llm_available
        if not ai_switch.enabled('plan_ai') or not llm_available():
            return None
        from ..i18n import llm_instruction
        return chat_once(task + '\n\n' + _tr('事实：') + json.dumps(facts, ensure_ascii=False, default=str) + '\n\n' + _tr('规则分析：') + rule_text + '\n\n' + llm_instruction(),
                         system=_tr('你是制造企业的计划经理（MPS / MRP / 产能计划）。只用给出的事实，不编造数字；用 3~6 条简洁的要点回答，最后给出建议动作。'))
    except Exception:   # noqa: BLE001
        return None


def _out(task, facts, lines_):
    rule = '\n'.join(x for x in lines_ if x)
    return _llm(task, facts, rule) or rule


def _m(c, mid):
    m = db.get(c, 'material', mid) if mid else None
    return f"{(m or {}).get('code') or ''} {(m or {}).get('name') or ''}".strip() or '—'


def mps(c, m):
    ls = K.lines(c, 'mps_line', 'mps', m['id'])
    over = [x for x in ls if (x['load_pct'] or 0) > 100]
    neg = [x for x in ls if (x['pab'] or 0) < (m['safety'] or 0) - 1e-9]
    out = [_tr('{m}：{p}，毛需求 {g:g}（订单 {s:g} + 预测 {f:g}），计划产出 {q:g}，已下达 {r:g}，ATP {a:g}。', m=_m(c, m['material']), p=m['period'] or '—', g=m['gross'] or 0,
               s=m['so_qty'] or 0, f=m['fc_qty'] or 0, q=m['plan_qty'] or 0, r=m['released'] or 0, a=m['atp'] or 0)]
    if over:
        out.append(_tr('{n} 周超负荷（{w}）：把超出的量前移到负荷低的周、加班，或转委外（先跑“模拟运算”对比）。', n=len(over), w=', '.join(x['week'] for x in over[:4])))
    if neg:
        out.append(_tr('{n} 周预计可用量低于安全库存（{w}）：重算或人工加量。', n=len(neg), w=', '.join(x['week'] for x in neg[:4])))
    if not over and not neg:
        out.append(_tr('产能和库存都在安全范围内，可以确认并下达计划时界内的周。'))
    return _out(_tr('评估这张主生产计划并给出编排建议。'), {k: m[k] for k in ('code', 'period', 'gross', 'plan_qty', 'released', 'atp', 'load_pct', 'cap_status')}, out)


def sim_rule(c, s, over_weeks=0):
    parts = [_tr('交付达成 {a:g}%，延期 {b} 单，平均负荷 {l}，库存占用 {i:,.2f}，额外成本 {e:,.2f}。', a=s['ontime_pct'] or 0, b=s['late_orders'] or 0,
                 l=(str(s['load_pct']) + '%') if s['load_pct'] is not None else '—', i=s['stock_amt'] or 0, e=s['extra_cost'] or 0)]
    if over_weeks:
        parts.append(_tr('有 {n} 周超负荷。', n=over_weeks))
    if (s['ontime_pct'] or 0) >= 98 and not over_weeks:
        parts.append(_tr('方案可行。'))
    elif (s['ontime_pct'] or 0) < 90:
        parts.append(_tr('交付风险大：试试加班或转委外。'))
    return ' '.join(parts)


def sim(c, s):
    rows = [x for x in db.rows(c, 'pl_sim', mps=s['mps'])]
    best = max(rows, key=lambda x: ((x['ontime_pct'] or 0), -(x['extra_cost'] or 0))) if rows else s
    out = [s['summary'] or sim_rule(c, s), _tr('同一主计划共 {n} 个方案，交付最好的是 {c}（{a:g}%，额外成本 {e:,.2f}）。', n=len(rows), c=best['code'], a=best['ontime_pct'] or 0,
                                               e=best['extra_cost'] or 0)]
    return _out(_tr('比较这些计划方案的影响，推荐一个。'), {'this': {k: s[k] for k in ('code', 'adjust', 'ontime_pct', 'late_orders', 'load_pct', 'extra_cost', 'stock_amt')},
                                                       'all': [{k: x[k] for k in ('code', 'adjust', 'ontime_pct', 'extra_cost')} for x in rows]}, out)


def load_rule(c, r):
    if r['judge'] == 'over':
        t = _tr('超负荷 {h:g} 工时（约 {s:g} 个班）。', h=r['over_h'] or 0, s=r['over_shifts'] or 0)
        if (r['ot_h'] or 0) >= (r['over_h'] or 0):
            t += _tr('加班可覆盖（可增 {a:g} 工时）。', a=r['ot_h'] or 0)
        elif (r['os_h'] or 0) > 0:
            t += _tr('加班不够，可转委外 {a:g} 工时。', a=r['os_h'] or 0)
        else:
            t += _tr('加班也不够：把部分计划移到下周，或和销售协调交期。')
        return t + (_tr('这是本周瓶颈。') if r['bottleneck'] else '')
    if r['judge'] == 'tight':
        return _tr('负荷偏紧，留意插单。') + (_tr('这是本周瓶颈。') if r['bottleneck'] else '')
    if r['judge'] == 'low':
        return _tr('负荷不足，可以接插单或提前做下周的量。')
    return _tr('负荷正常。')


def load(c, r):
    return _out(_tr('识别瓶颈并起草加班 / 外协建议。'), dict(r), [load_rule(c, r)])


def ctp(c, x):
    out = [_tr('{m} × {q:g}，期望 {d}：ATP {a:g}，CTP {b:g}（满足率 {p:g}%），承诺 {pd}。', m=_m(c, x['material']), q=x['qty'] or 0, d=x['want_date'], a=x['atp_qty'] or 0,
               b=x['ctp_qty'] or 0, p=x['fill_pct'] or 0, pd=x['promise_date'] or '—')]
    con = x['constraint'] or 'none'
    if con == 'capacity':
        out.append(_tr('受产能约束（关键资源 {g}）：要按期需要加班或插单优先；否则按 {d} 承诺。', g=x['key_res'] or '—', d=x['promise_date'] or '—'))
    elif con == 'stock':
        out.append(_tr('受库存 / 在途约束：可以先发现货 {a:g}，其余分批。', a=x['stock_avail'] or 0))
    elif con == 'both':
        out.append(_tr('库存和产能都不够：计划期内排不下，建议和客户协商分批或延期。'))
    else:
        out.append(_tr('没有约束，可以按期全量承诺。'))
    return _out(_tr('解释这次交期承诺的风险。'), dict(x), out)


def exception_advice(c, x):
    adv = {'shortage': _tr('补货：下推计划订单（采购 / 生产 / 委外），或加急在途。'), 'lead_short': _tr('提前期不够：立刻下单并加急，必要时和需求方协调交期。'),
           'below_safety': _tr('低于安全库存：补一笔到安全库存，或复核安全库存设得是否过高。'), 'overdue_transit': _tr('在途逾期：催供应商给新交期，评估对下游的影响。'),
           'no_source': _tr('没有货源：在供货清单维护供应商和价格，或在计划参数里设默认供应商。'), 'no_bom': _tr('BOM 缺失：工程维护 BOM，或把计划参数改为外购。'),
           'overload': _tr('产能超载：加班、转委外或把计划移到负荷低的周（看产能负荷）。'), 'expedite': _tr('按 MRP 建议提前在途单据的交期。'),
           'defer': _tr('通知供应商 / 车间延后，减少库存占用。'), 'cancel': _tr('没有需求了：评估取消或减少数量。'), 'lot_up': _tr('批量放大：确认最小批量是否合理，多出的会进库存。'),
           'excess': _tr('供应过剩：减少或延后后续供应。')}
    return adv.get(x['etype'], _tr('按例外说明处理。'))


def exception(c, x):
    return _out(_tr('给出这条计划例外的处置建议。'), dict(x), [x['text'] or '', exception_advice(c, x)])


def fc(c, r):
    out = [_tr('{m} 预测 {f:g}（{d}），窗口内订单 {s:g}，已消耗 {u:g}，剩余 {l:g}（消耗率 {p:g}%）。', m=_m(c, r['material']), f=r['fc_qty'] or 0, d=r['fc_date'], s=r['so_qty'] or 0,
               u=r['consumed'] or 0, l=r['remaining'] or 0, p=r['rate'] or 0)]
    if r['over']:
        out.append(_tr('超销 {q:g}：订单多于预测，预测偏低，建议上调下期预测。', q=r['over_qty'] or 0))
    elif (r['rate'] or 0) < 50 and r['fc_date'] and r['fc_date'] < K.today():
        out.append(_tr('预测期已过但只消耗了 {p:g}%：预测偏高，剩余 {l:g} 会继续驱动 MRP，建议下调或清零。', p=r['rate'] or 0, l=r['remaining'] or 0))
    else:
        out.append(_tr('预测与订单基本吻合。'))
    return _out(_tr('分析这条预测的消耗偏差。'), dict(r), out)


def sugg(c, s):
    return _out(_tr('解释为什么建议这张计划订单。'), {k: s[k] for k in ('kind', 'qty', 'need_date', 'release_date', 'reason')}, [s['reason'] or ''])


def balance(c, b):
    out = [_tr('{m} {p}：期初 {o:g} + 供应 {s:g} + 计划订单 {pl:g} − 需求 {d:g} = 期末 {cl:g}。', m=_m(c, b['material']), p=b['period'], o=b['opening'] or 0, s=b['supply'] or 0,
               pl=b['planned'] or 0, d=b['demand'] or 0, cl=b['closing'] or 0)]
    if b['judge'] == 'short':
        out.append(_tr('缺口 {q:g}：现有供应不够，靠计划订单补（看供需明细里的需求来源）。', q=b['shortage'] or 0))
    elif b['judge'] == 'excess':
        out.append(_tr('供应过剩：期末可用 {d} 天，后续供应可以延后或减少。', d=b['cover_days'] or '—'))
    else:
        out.append(_tr('供需平衡。'))
    return _out(_tr('解释这一时段的供需失衡原因。'), dict(b), out)


def change_impact(c, ch):
    m = db.get(c, 'mps', ch['mps'])
    x = db.get(c, 'mps_line', ch['line']) if ch['line'] else None
    d = (ch['new_qty'] or 0) - ((x or {}).get('plan_qty') or 0)
    out = [_tr('{w}：计划产出 {a:g} → {b:g}（{d:+g}）。', w=(x or {}).get('week') or '—', a=(x or {}).get('plan_qty') or 0, b=ch['new_qty'] or 0, d=d)]
    if x and x['frozen']:
        out.append(_tr('这一周在计划时界内（已冻结），改动会影响已排产 / 已备料，需要车间和采购确认。'))
    if d > 0:
        out.append(_tr('增加：工时 +{h:g}，看产能负荷是否超；下游 MRP 会多出物料需求。', h=K.r2(d * sum(K.unit_hours(c, m['material']).values()))))
    elif d < 0:
        out.append(_tr('减少：已下达 {r:g} 不能低于；多余的物料需求会变成“建议取消 / 延后”例外。', r=(x or {}).get('released') or 0))
    return _out(_tr('起草主计划变更的影响分析。'), {'mps': m['code'], 'change': dict(ch)}, out)


FN = {'mps': mps, 'pl_sim': sim, 'pl_load': load, 'pl_ctp': ctp, 'pl_exception': exception, 'pl_fc_consume': fc, 'mrp_suggestion': sugg, 'pl_balance': balance,
      'mps_change': change_impact}


def analyze(c, entity, row):
    return FN[entity](c, row)
