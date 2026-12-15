"""销售的 AI 分析（规则版 + 大模型版）：客户画像与经营建议、信用风险、黑名单、询价应答、价格 BOM 成本结构、模拟报价、合同执行、订单变更影响、签收差异、催收话术、证照。
AI 功能开关“销售 AI 分析”（sd_ai）开启并配置了大模型时改写成建议，否则给规则版；只返回文字，不改数据。"""
import json

from .. import db
from ..i18n import _tr
from . import common as K

FEATURE = ('sd_ai', '销售 AI 分析', '客户档案 / 信用 / 询价 / 价格 BOM / 模拟报价 / 合同 / 订单变更 / 签收 / 催收页面上的 AI 分析与起草（关闭时用规则版）')


def _llm(task, facts, rule_text):
    try:
        from ..services import ai_switch
        from ..services.ai import chat_once, llm_available
        if not ai_switch.enabled('sd_ai') or not llm_available():
            return None
        from ..i18n import llm_instruction
        return chat_once(task + '\n\n' + _tr('事实：') + json.dumps(facts, ensure_ascii=False, default=str) + '\n\n' + _tr('规则分析：') + rule_text + '\n\n' + llm_instruction(),
                         system=_tr('你是制造企业的销售与客户经理（信用、报价、合同、交付、回款）。只用给出的事实，不编造数字；用 3~6 条简洁的要点回答，最后给出建议动作。'))
    except Exception:   # noqa: BLE001
        return None


def _out(task, facts, lines_):
    rule = '\n'.join(x for x in lines_ if x)
    return _llm(task, facts, rule) or rule


def profile(c, p):
    from .credit import credit_of
    cr = credit_of(c, p['customer'])
    out = [_tr('{cu}：{g} 级，生命周期“{s}”；近 12 月 {n} 单、销售额 {r:,.2f}；准时交付 {o}。', cu=K.cust_label(c, p['customer']), g=p['grade'] or '—', s=p['stage'], n=p['orders_12m'] or 0,
               r=p['revenue_12m'] or 0, o='—' if p['ontime_pct'] is None else f"{p['ontime_pct']:g}%")]
    if cr['overdue_amt']:
        out.append(_tr('逾期 {a:,.2f}（最长 {d} 天）：先催收，再放新单。', a=cr['overdue_amt'], d=cr['overdue_days']))
    if cr['limit'] and cr['available'] is not None and cr['available'] < cr['limit'] * 0.1:
        out.append(_tr('信用可用额度只剩 {a:,.2f}：评估是否调额或要求预付。', a=cr['available']))
    if p['stage'] in ('dormant', 'lost'):
        out.append(_tr('很久没下单：安排回访，了解是否转给竞争对手。'))
    if p['grade'] in ('A', 'B') and (p['ontime_pct'] or 100) < 90:
        out.append(_tr('重点客户准时交付偏低：优先保交期、考虑预留库存。'))
    return _out(_tr('给出这个客户的画像和经营建议。'), {'profile': dict(p), 'credit': cr}, out)


def credit(c, x):
    from .credit import credit_of, decide
    cr = credit_of(c, x['customer'])
    res = decide(c, x['customer'], 'order')
    out = [_tr('额度 {l:,.2f}，占用 {e:,.2f}，可用 {a}；逾期 {o:,.2f}（{d} 天）。', l=cr['limit'], e=cr['exposure'], a='—' if cr['available'] is None else f"{cr['available']:,.2f}",
               o=cr['overdue_amt'], d=cr['overdue_days'])]
    out += [_tr('规则命中：{a} {m}', a=a, m=m) for a, m in res] or [_tr('当前没有命中信用规则，新订单可以正常确认。')]
    return _out(_tr('评估这个客户的信用风险。'), cr, out)


def blacklist(c, b):
    return _out(_tr('说明黑名单管控的影响。'), dict(b), [_tr('{n}：{l}，原因：{r}。', n=b['name'] or K.cust_label(c, b['customer']), l=b['level'], r=b['reason'] or '—'),
                                                         _tr('生效期间订单确认、发货都会检查；解除需要写原因并留痕。')])


def inquiry(c, iq):
    from .quote import cost_of
    out = [_tr('询价 {c}：{m}，数量档 {q}，目标价 {t}。', c=iq['code'], m=K.mat_label(c, iq['material']) or iq['item_desc'] or '—', q=iq['qty_tiers'] or '—', t=iq['target_price'] or '—')]
    if iq['material']:
        uc, src = cost_of(c, iq['material'])
        out.append(_tr('单件成本 {u:,.4f}（{s}）。', u=uc, s=src))
        if iq['target_price']:
            m = (iq['target_price'] - uc) / iq['target_price'] * 100
            out.append(_tr('按目标价毛利 {m:.1f}%：', m=m) + (_tr('可以接。') if m >= 15 else _tr('偏低，建议按数量档阶梯报价或谈材料联动。')))
    else:
        out.append(_tr('新品：先建物料和价格 BOM（材料 + 工艺 + 费率）再报价。'))
    return _out(_tr('起草这次询价的报价策略。'), dict(iq), out)


def price_bom(c, pb):
    tot = (pb['mat_cost'] or 0) + (pb['proc_cost'] or 0) + (pb['post_cost'] or 0) + (pb['other_cost'] or 0)
    out = [_tr('单件成本 {u:,.4f}，建议报价 {p:,.4f}（毛利 {m:g}%）。', u=pb['unit_cost'] or 0, p=pb['price'] or 0, m=pb['margin_pct'] or 0)]
    if tot:
        out.append(_tr('构成：材料 {a:.0f}% · 加工 {b:.0f}% · 后加工 {d:.0f}% · 其它 {e:.0f}%。', a=(pb['mat_cost'] or 0) / tot * 100, b=(pb['proc_cost'] or 0) / tot * 100,
                       d=(pb['post_cost'] or 0) / tot * 100, e=(pb['other_cost'] or 0) / tot * 100))
        if (pb['mat_cost'] or 0) / tot > 0.6:
            out.append(_tr('材料占比高：报价里写材料价格联动条款。'))
    return _out(_tr('分析这个产品的成本结构和报价空间。'), dict(pb), out)


def quote_sim(c, s):
    rs = s['result'] or []
    out = [s['summary'] or _tr('还没运行模拟。')]
    if len(rs) >= 2:
        out.append(_tr('数量从 {a:g} 到 {b:g}，单价下降 {d:.1f}%（一次性费用摊薄）。', a=rs[0]['qty'], b=rs[-1]['qty'], d=(1 - rs[-1]['price'] / rs[0]['price']) * 100 if rs[0]['price'] else 0))
    return _out(_tr('解读模拟报价结果，给出阶梯报价建议。'), dict(s), out)


def contract(c, k):
    out = [_tr('合同 {c}：金额 {a:,.2f}，已下单 {o:,.2f}（{p}），已回款 {r:,.2f}。', c=k['code'], a=k['amount'] or 0, o=k['ordered'] or 0,
               p='—' if k['exec_pct'] is None else f"{k['exec_pct']:g}%", r=k['received'] or 0)]
    late = [p for p in K.lines(c, 'sd_pay_plan', 'contract', k['id']) if p['status'] == 'overdue']
    if late:
        out.append(_tr('{n} 期回款逾期：{s}。', n=len(late), s=_tr('、').join(f"{p['stage'] or p['seq']} ({p['due']})" for p in late)))
    if k['end'] and k['status'] == 'active' and (k['end'] - K.today()).days < 30 and (k['exec_pct'] or 0) < 80:
        out.append(_tr('合同 30 天内到期但执行不到 80%：和客户确认剩余量，考虑续签。'))
    return _out(_tr('评估合同执行情况。'), dict(k), out)


def order_change(c, ch):
    from .orders import _impact
    return _out(_tr('起草订单变更的影响分析。'), dict(ch), [_impact(c, ch)])


def pod(c, p):
    out = [_tr('发货 {a:g}，签收 {b}，差异 {d}。', a=p['qty_shipped'] or 0, b='—' if p['qty_signed'] is None else f"{p['qty_signed']:g}", d=p['qty_diff'] or 0)]
    if p['status'] == 'disputed':
        out.append(_tr('有差异：核对装箱单和承运记录；少发 / 破损可以补发，错发要退换。'))
    return _out(_tr('分析签收差异的处理办法。'), dict(p), out)


def dunning(c, lg):
    out = [_tr('{cu} 逾期 {d} 天，金额 {a:,.2f}。', cu=K.cust_label(c, lg['customer']), d=lg['days'] or 0, a=lg['amount'] or 0)]
    if (lg['days'] or 0) > 60:
        out.append(_tr('超过 60 天：冻结信用、暂停发货，经理出面沟通。'))
    elif (lg['days'] or 0) > 30:
        out.append(_tr('30 天以上：发正式催款函，约定付款日。'))
    else:
        out.append(_tr('业务员电话提醒，确认对方付款流程。'))
    return _out(_tr('起草催收话术和下一步动作。'), dict(lg), out)


def cert(c, x):
    return _out(_tr('说明证照到期的影响。'), dict(x), [_tr('{t} {n}：有效期至 {d}（剩 {k} 天），状态 {s}。', t=x['ctype'], n=x['cert_no'] or '', d=x['valid_to'] or '—', k=x['days_left'] if x['days_left'] is not None else '—', s=x['status']),
                                                      _tr('过期后') + (_tr('会拦截下单') if x['block'] else _tr('只提醒')) + _tr('；请业务员提前向客户索取新证照。')])


FN = {'sd_cust_profile': profile, 'sd_credit': credit, 'sd_blacklist': blacklist, 'sd_inquiry': inquiry, 'sd_price_bom': price_bom, 'sd_quote_sim': quote_sim,
      'sd_contract': contract, 'sd_order_change': order_change, 'sd_pod': pod, 'sd_dunning_log': dunning, 'sd_cust_cert': cert}


def analyze(c, entity, row):
    return FN[entity](c, row)
