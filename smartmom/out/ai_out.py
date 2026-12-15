"""委外的 AI 分析（规则版 + 大模型版）：回货异常判定、供应商库存差异核对、异常损耗、超耗原因、返工处置建议、催货通知、结算差异核对、
委外需求解释、缺料与可开工建议、完工预测、资格临期、调价提示、不良处置建议、退货索赔方案、订单变更影响分析。

AI 功能开关“委外 AI 分析”（out_ai）开启并配置了大模型时，把规则版的事实和结论交给大模型改写成建议；否则（或调用失败）直接给规则版。
只返回文字，不改数据（写操作仍走单据动作）。"""
import json

from .. import db
from ..i18n import _tr
from . import common as K

FEATURE = ('out_ai', '委外 AI 分析', '委外回货 / 库存 / 损耗 / 结算 / 催货 / 齐套 / 变更等页面上的 AI 分析与起草（关闭时用规则版）')
KINDS = {'os_receipt': 'receipt', 'os_stock': 'stock', 'os_loss': 'loss', 'os_deduct': 'deduct', 'os_rework': 'rework', 'os_chase': 'chase', 'os_settle': 'settle',
         'os_kit': 'kit', 'os_progress': 'progress', 'os_qualify': 'qualify', 'os_price': 'price', 'os_dispose': 'dispose', 'os_return': 'return', 'os_change': 'change'}


def _llm(task, facts, rule_text):
    try:
        from ..services import ai_switch
        from ..services.ai import chat_once, llm_available
        if not ai_switch.enabled('out_ai') or not llm_available():
            return None
        from ..i18n import llm_instruction
        prompt = (task + '\n\n' + _tr('事实：') + json.dumps(facts, ensure_ascii=False, default=str) + '\n\n' + _tr('规则分析：') + rule_text + '\n\n' + llm_instruction())
        return chat_once(prompt, system=_tr('你是制造企业的委外管理专家（金蝶 / SAP 委外流程熟悉）。只用给出的事实，不编造数字；用 3~6 条简洁的要点回答，最后给出建议动作。'))
    except Exception:   # noqa: BLE001 —— 大模型失败退回规则版
        return None


def _m(c, mid):
    return K._mat(c, mid)


def _out(task, facts, lines_):
    rule = '\n'.join(x for x in lines_ if x)
    return _llm(task, facts, rule) or rule


# ───────────────────────── 各单据 ─────────────────────────
def receipt(c, r):
    o = db.get(c, 'outsource_order', r['order']) or {}
    uses = K.lines(c, 'os_receipt_use', 'receipt', r['id'])
    over = [u for u in uses if (u['act_qty'] or 0) > (u['std_qty'] or 0) * 1.0001]
    ng_rate = (r['qty_ng'] or 0) / r['qty'] * 100 if r['qty'] else 0
    ls = [_tr('回货 {q:g}：合格 {a:g}、不合格 {b:g}（不良率 {p:.1f}%），延误 {d} 天。', q=r['qty'] or 0, a=r['qty_ok'] or 0, b=r['qty_ng'] or 0, p=ng_rate, d=r['delay_days'] or 0)]
    if ng_rate >= 5:
        ls.append(_tr('不良率偏高：建议加严检验（下一批按加严抽样）、开 SCAR 让供应商做 8D，不良品先“退回供应商返工”，费用由供应商承担。'))
    elif ng_rate > 0:
        ls.append(_tr('有少量不良：建议按处置单“退回 / 让步 / 报废”分配，记供应商责任。'))
    for u in over:
        ls.append(_tr('组件 {m} 实耗 {a:g} 高于标准 {s:g}（多 {d:g}）：入库后看损耗台账，超过容差的开超损耗扣款单。', m=_m(c, u['material']), a=u['act_qty'] or 0, s=u['std_qty'] or 0,
                      d=(u['act_qty'] or 0) - (u['std_qty'] or 0)))
    if r['bf_status'] == 'diff':
        ls.append(_tr('倒冲有差异：供应商库存账面不够扣，先发起供应商库存对账，核对发料和退料。'))
    if not over and not r['qty_ng']:
        ls.append(_tr('回货正常，可以确认入库。'))
    return _out(_tr('判断这张委外回货有没有异常，给出处置建议。'), {'receipt': r['code'], 'supplier': r['supplier'], 'order': o.get('code'), 'qty': r['qty'], 'ok': r['qty_ok'],
                                                         'ng': r['qty_ng'], 'delay': r['delay_days'], 'uses': uses, 'bf': r['bf_status']}, ls)


def stock(c, s):
    ls = [_tr('{s} 处 {m}：账面结存 {b:g}（{a:,.2f} 元），账龄 {d} 天。', s=s['supplier'], m=_m(c, s['material']), b=s['balance'] or 0, a=s['amount'] or 0, d=s['age_days'] or 0)]
    if s['recon_diff'] not in (None, 0):
        ls.append(_tr('对账差异 {d:g}：先核对最近的发料 / 补料 / 退料流水和回货倒冲（实耗报多或报少都会造成差异）；差异是供应商损耗的，补报超耗并开扣款单。', d=s['recon_diff']))
    if (s['age_days'] or 0) > K.pf(c, 'os_age_warn_days'):
        ls.append(_tr('账龄超过 {n} 天：长时间未耗用，建议退料或确认是否呆滞。', n=int(K.pf(c, 'os_age_warn_days'))))
    if (s['balance'] or 0) < 0:
        ls.append(_tr('结存为负：倒冲多于发料，可能漏开发料单，或者供应商用了自备料。'))
    if len(ls) == 1:
        ls.append(_tr('账面正常，按对账周期发起对账即可。'))
    return _out(_tr('核对这条供应商库存的差异原因。'), dict(s), ls)


def loss(c, lo):
    ls = [_tr('{m}：合格回货 {g:g}，理论净用量 {n:g}，标准耗用 {s:g}，实际耗用 {a:g}；标准损耗 {sp:g}%，实际 {ap:g}%。', m=_m(c, lo['component']), g=lo['qty_good'] or 0,
              n=lo['net_use'] or 0, s=lo['std_use'] or 0, a=lo['act_use'] or 0, sp=lo['std_loss_pct'] or 0, ap=lo['act_loss_pct'] or 0)]
    if (lo['over_qty'] or 0) > 0:
        ls.append(_tr('超耗 {q:g}（{a:,.2f} 元），{b} 个回货批次里有 {k} 个超耗。', q=lo['over_qty'], a=lo['over_amt'] or 0, b=lo['batches'] or 0, k=lo['over_batches'] or 0))
        ls.append(_tr('建议：超耗集中在少数批次 → 查那几批的工艺 / 来料；每批都超 → 标准损耗率可能偏低，做“标准损耗率复核”。供应商责任的开超损耗扣款单。'))
    else:
        ls.append(_tr('损耗在标准内。'))
    return _out(_tr('分析这一项委外损耗是否异常、原因和处理。'), dict(lo), ls)


def deduct(c, d):
    ls = [_tr('{s} · {m}：超耗 {q:g}，应扣 {a:,.2f} 元（{r}）。', s=d['supplier'], m=_m(c, d['component']) or '—', q=d['over_qty'] or 0, a=d['amount_apply'] or 0,
              r=_tr({'supplier': '供应商责任', 'our_material': '本方来料不良', 'process': '工艺方案问题', 'ours': '本方责任', 'force': '不可抗力'}.get(d['resp'], '')))]
    ls.append(_tr('超耗原因（起草）：供应商加工过程损耗超出约定的标准损耗率，超出容差部分按组件标准成本扣款；附损耗台账批次明细作为依据。'))
    if d['resp'] in ('our_material', 'process', 'ours'):
        ls.append(_tr('责任在本方：不应扣供应商，建议驳回或改为本方承担。'))
    return _out(_tr('起草超耗扣款的原因说明。'), dict(d), ls)


def rework(c, f):
    ls = [_tr('返工 {q:g} 件，已回 {b:g}，合格 {k:g}，二次不良 {n:g}；返工单价 {p:g}，本方应付 {a:,.2f}。', q=f['qty'] or 0, b=f['qty_back'] or 0, k=f['qty_ok'] or 0,
              n=f['qty_ng2'] or 0, p=f['rework_price'] or 0, a=f['our_payable'] or 0)]
    if f['resp'] == 'supplier' and f['bearer'] != 'supplier':
        ls.append(_tr('供应商责任的返工应由供应商免费返工（费用承担方改为供应商承担）。'))
    if (f['qty_ng2'] or 0) > 0:
        ls.append(_tr('出现二次不良：建议改派其它供应商，并向原供应商索赔返工费。'))
    if (f['delay_days'] or 0) > 0:
        ls.append(_tr('返工已延误 {d} 天，催供应商。', d=f['delay_days']))
    return _out(_tr('给出返工委外的处置建议。'), dict(f), ls)


def chase_text(c, ch):
    o = db.get(c, 'outsource_order', ch['order']) if ch['order'] else None
    when = ch['plan_finish']
    txt = _tr('{s} 您好：委外单 {c}（{m}）计划 {d} 完工，目前还有 {n:g} 未交（完工 {p:g}%{op}）。', s=ch['supplier'], c=(o or {}).get('code') or '', m=_m(c, ch['material']),
              d=when or '—', n=ch['qty_left'] or 0, p=ch['pct'] or 0, op=(_tr('，当前在 {x}', x=ch['current_op']) if ch['current_op'] else ''))
    if ch['wtype'] == 'overdue':
        txt += _tr('已逾期 {k} 天，请今天回复最晚交货日期并安排加急。', k=ch['late_days'] or 0)
    elif ch['wtype'] == 'predicted':
        txt += _tr('按目前进度预计晚 {k} 天，请确认能否追回，或分批先交。', k=ch['late_days'] or 0)
    else:
        txt += _tr('临近交期，请确认能按时交货。')
    return _llm(_tr('把这条催货通知改写得礼貌、具体（一段话）。'), dict(ch), txt) or txt


def chase(c, ch):
    return chase_text(c, ch)


def settle(c, s):
    ls = [_tr('{s} 结算：加工费 {f:,.2f} − 超耗扣款 {l:,.2f} − 其他扣款 {o:,.2f} = 应付净额 {n:,.2f}（价税合计 {t:,.2f}）。', s=s['supplier'], f=s['fee'] or 0, l=s['loss_deduct'] or 0,
              o=s['other_deduct'] or 0, n=s['net'] or 0, t=s['total'] or 0)]
    for x in K.lines(c, 'os_settle_line', 'settle', s['id']):
        if x['kind'] == 'fee' and x['receipt']:
            got = K.price_for(c, s['supplier_id'], x['material'], x['process'], x['qty'] or 0, x['receipt_date'])
            if got and abs((x['price'] or 0) - got[0]) > 0.0001:
                ls.append(_tr('第 {n} 行单价 {a:g} 和价目 {p}（{b:g}）不一致。', n=x['seq'], a=x['price'] or 0, p=got[2], b=got[0]))
    if s['recon'] == 'disputed':
        ls.append(_tr('供应商有异议：{n}', n=s['dispute_note'] or ''))
    if len(ls) == 1:
        ls.append(_tr('回货、单价和扣款都对得上。'))
    return _out(_tr('核对这张委外结算单的回货、单价、扣款有没有差异。'), dict(s), ls)


def kit_rule(c, k):
    if k['kit_status'] == 'ok':
        return _tr('已齐套，可以按全部数量下达发料。')
    ls = []
    if (k['kit_sets'] or 0) > 0:
        ls.append(_tr('先按可开工 {n:g} 套下达，其余等料。', n=k['kit_sets']))
    if k['short_count']:
        ls.append(_tr('缺料 {n} 件（{l}），缺口金额 {a:,.2f}。', n=k['short_count'], l=k['short_list'] or '', a=k['short_amount'] or 0))
    if k['earliest']:
        ls.append(_tr('在途能补齐，最早 {d} 可全部开工。', d=k['earliest']))
    else:
        ls.append(_tr('缺口没有足够在途：生成缺料清单（请购）并通知采购催料。'))
    return ' '.join(ls)


def kit(c, k):
    return _out(_tr('给出缺料与可开工建议。'), dict(k), [kit_rule(c, k)])


def progress(c, p):
    ls = [_tr('完工 {pct:g}%（{d:g}/{q:g}），在制 {w:g}，当前工序 {op}。', pct=p['pct'] or 0, d=p['qty_done'] or 0, q=p['qty'] or 0, w=p['qty_wip'] or 0, op=p['current_op'] or '—')]
    if p['est_finish'] and p['plan_finish']:
        if (p['delay_days'] or 0) > 0:
            ls.append(_tr('按目前日均产出预计 {e} 完工，比计划晚 {d} 天：建议催货、分批交货或加派供应商。', e=p['est_finish'], d=p['delay_days']))
        else:
            ls.append(_tr('预计 {e} 完工，能按计划交货。', e=p['est_finish']))
    return _out(_tr('预测这张委外单的完工时间并给出建议。'), dict(p), ls)


def qualify(c, q):
    ls = []
    if q['days_left'] is not None and q['days_left'] <= 30:
        ls.append(_tr('资格还有 {d} 天到期：发起续期评审（复核首件、近 3 个月回货质量和交付）。', d=q['days_left']))
    if not q['fa_pass']:
        ls.append(_tr('首件还没通过：先做首件确认再认可。'))
    if not q['alt_count']:
        ls.append(_tr('只有一个合格供应商：建议开发备选供应商降低断供风险。'))
    return _out(_tr('提示这条可委外物料资格的风险。'), dict(q), ls or [_tr('资格有效，没有风险提示。')])


def price(c, pr):
    ls = [_tr('{m} 基准单价 {p:g}（含税 {t:g}）。', m=_m(c, pr['material']), p=pr['base_price'] or 0, t=pr['price_tax'] or 0)]
    if pr['adj_pct'] not in (None, 0):
        ls.append(_tr('较上一版 {a:+.2f}%：{r}', a=pr['adj_pct'], r=pr['adj_reason'] or _tr('没写调价原因')))
        if abs(pr['adj_pct']) >= 10:
            ls.append(_tr('调价幅度超过 10%，建议比价或要求供应商提供成本构成。'))
    if pr['days_left'] is not None and pr['days_left'] <= 30:
        ls.append(_tr('价目 {d} 天后失效，提前谈下一期价格。', d=pr['days_left']))
    return _out(_tr('提示这条委外价目的调价风险。'), dict(pr), ls)


def dispose(c, d):
    rate = d['ng_rate'] or 0
    ls = [_tr('不合格 {n:g} 件（不良率 {r:g}%）。', n=d['qty_ng'] or 0, r=rate)]
    if rate >= 10 or d['severity'] == 'critical':
        ls.append(_tr('建议：全部退回供应商返工（供应商承担），开 SCAR 要求 8D；下一批加严检验。'))
    elif d['severity'] == 'minor':
        ls.append(_tr('轻微缺陷：评估后可以让步接收（走让步审批），或挑选后入库。'))
    else:
        ls.append(_tr('建议：能返工的退回返工，不能返工的报废并向供应商索赔（组件成本 + 加工费）。'))
    return _out(_tr('给出委外不良品的处置建议。'), dict(d), ls)


def ret(c, rt):
    amt = (rt['fee_cut'] or 0)
    ls = [_tr('退回 {n:g} 件，冲减加工费 {a:,.2f}。', n=rt['qty_return'] or 0, a=amt)]
    if rt['resp'] == 'supplier':
        ls.append(_tr('索赔方案（起草）：供应商承担返工 / 换货费用；报废部分按组件标准成本 + 已付加工费索赔，在下次结算扣回。'))
    return _out(_tr('起草委外退货的索赔方案。'), dict(rt), ls)


def change_impact(c, ch):
    o = K.order_of(c, ch['order'])
    ls = []
    if ch['new_qty'] not in (None, ''):
        d = ch['new_qty'] - (o['qty'] or 0)
        ls.append(_tr('数量 {a:g} → {b:g}（{d:+g}）：用料清单应发数量随之重算；', a=o['qty'] or 0, b=ch['new_qty'], d=d) +
                  (_tr('减少后已发出的料可能多出，需要退料。') if d < 0 else _tr('增加后要补发料，先做齐套分析。')))
    if ch['new_due']:
        ls.append(_tr('交期改到 {d}：进度单计划完工、催货预警同步调整；影响下游工单 / 销售订单交期需要通知计划员。', d=ch['new_due']))
    if ch['new_price'] not in (None, ''):
        ls.append(_tr('单价 {a:g} → {b:g}：未结算的回货按新价结算，应同时在委外价目表登记调价。', a=o.get('unit_price') or 0, b=ch['new_price']))
    if ch['new_supplier']:
        ls.append(_tr('换供应商 {a} → {b}：新供应商要有委外资格；已发的料要先退回。', a=o['supplier'], b=ch['new_supplier']))
    rcp = len([r for r in K.by_order(c, 'os_receipt', o['id']) if r['status'] == 'posted'])
    iss = len([i for i in K.by_order(c, 'os_issue', o['id']) if i['status'] == 'posted'])
    ls.append(_tr('已有发料单 {a} 张、回货单 {b} 张；已回货 {q:g}。', a=iss, b=rcp, q=o['qty_back'] or 0))
    return _out(_tr('起草这张委外订单变更的影响分析。'), {'order': o['code'], 'change': dict(ch)}, ls)


def demand_explain(c, sid):
    s = db.get(c, 'mrp_suggestion', sid)
    if not s:
        return ''
    peg = s['pegging'] or []
    src = ', '.join(str(x.get('ref') or x.get('doc') or x) for x in (peg if isinstance(peg, list) else [peg])[:5])
    ls = [_tr('{m}：{d} 需要 {q:g}，建议 {r} 下达。', m=_m(c, s['material']), d=s['need_date'] or '—', q=s['qty_adj'] if s['qty_adj'] is not None else s['qty'] or 0,
              r=s['date_adj'] or s['release_date'] or '—'), _tr('需求来源：{s}', s=src or (s['reason'] or '—')),
          _tr('这个物料有委外资格，按默认供应商转委外单（有标准 BOM 的走发料委外，否则买断委外）。')]
    return _out(_tr('解释这条委外需求的来源。'), dict(s), ls)


FN = {'receipt': receipt, 'stock': stock, 'loss': loss, 'deduct': deduct, 'rework': rework, 'chase': chase, 'settle': settle, 'kit': kit, 'progress': progress,
      'qualify': qualify, 'price': price, 'dispose': dispose, 'return': ret}


def analyze(c, entity, row):
    if entity == 'os_change':
        return change_impact(c, row)
    return FN[KINDS[entity]](c, row)
