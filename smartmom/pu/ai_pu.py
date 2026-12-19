"""采购的 AI 分析（规则版 + 大模型版）：准入材料与进度、证照风险、冻结影响、黑名单证据、询价供应商范围、报价与比价评分建议、调价影响、
合同交付风险、变更影响、到货风险、付款核查、评估结论、调级依据、绩效下滑原因。
AI 功能开关“采购 AI 分析”（pu_ai）开启并配置了大模型时改写成建议，否则给规则版；只返回文字，不改数据。"""
import json

from .. import db
from ..i18n import _tr
from ..schema import TABLES
from . import common as K

FEATURE = ('pu_ai', '采购 AI 分析', '准入 / 证照 / 冻结 / 黑名单 / 询价 / 报价 / 比价 / 价目表 / 合同 / 变更 / 到货 / 付款 / 评估 / 调级 / 记分卡页面上的 AI 分析与起草（关闭时用规则版）')


def _llm(task, facts, rule_text):
    try:
        from ..services import ai_switch
        from ..services.ai import chat_once, llm_available
        if not ai_switch.enabled('pu_ai') or not llm_available():
            return None
        from ..i18n import llm_instruction
        return chat_once(task + '\n\n' + _tr('事实：') + json.dumps(facts, ensure_ascii=False, default=str) + '\n\n' + _tr('规则分析：') + rule_text + '\n\n' + llm_instruction(),
                         system=_tr('你是制造企业的采购与供应商质量经理（寻源、准入、合同、交付、结算、绩效、风险）。只用给出的事实，不编造数字；用 3~6 条简洁的要点回答，最后给出建议动作。'))
    except Exception:   # noqa: BLE001
        return None


def _out(task, facts, lines_):
    rule = '\n'.join(x for x in lines_ if x)
    return _llm(task, facts, rule) or rule


def _alts(c, supplier):
    """同品类的替代货源（有效的品类认可）。"""
    t = TABLES['pu_cat_supply']
    cats = [x['category'] for x in db.rows(c, 'pu_cat_supply', t.c.supplier == supplier)]
    return sorted({K.sup_label(c, x['supplier']) for x in db.rows(c, 'pu_cat_supply', t.c.category.in_(cats or [-1]), t.c.supplier != supplier, t.c.status.in_(('valid', 'expiring')))})


def onboard(c, o):
    items = K.lines(c, 'pu_onboard_item', 'onboard', o['id'])
    miss = [x for x in items if x.get('must') and x['result'] not in ('ok', 'na')]
    out = [_tr('{n}（{t}）：阶段“{s}”，资料完整度 {d}%，必检完成率 {m}%。', n=o['target_name'], t=K.enum_label('pu_onboard', 'otype', o['otype']), s=K.enum_label('pu_onboard', 'stage', o['stage']),
               d=o.get('doc_pct') or 0, m=o.get('must_pct') or 0)]
    if miss:
        out.append(_tr('还差的必检资料：{v}。', v=_tr('、').join(_tr('{i}（{d}）', i=x['item'], d=x.get('doc_req') or '') for x in miss[:6])))
    if o.get('n_block'):
        out.append(_tr('有 {n} 个阻断项不通过：不能出准入结论，先整改或驳回。', n=o['n_block']))
    if o.get('need_audit') and not o.get('audit'):
        out.append(_tr('需要现场稽核但还没安排：建议两周内安排准入稽核。'))
    out.append(_tr('推进判据：{v}', v=o.get('basis_text') or ''))
    return _out(_tr('给出这份准入申请的材料缺口和推进建议。'), {'onboard': dict(o), 'items': items}, out)


def cert(c, x):
    ct = db.get(c, 'pu_cert_type', x['ctype']) or {}
    out = [_tr('{s} 的“{t}”（{n}）：{w}，剩余 {d} 天，核验“{v}”。', s=K.sup_label(c, x['supplier']), t=ct.get('name', ''), n=x['cert_no'], w=K.enum_label('pu_cert', 'warn', x['warn']),
               d=x.get('days_left'), v=K.enum_label('pu_cert', 'verify', x['verify']))]
    if x['warn'] in ('expiring', 'expired') and not x.get('reminded'):
        out.append(_tr('还没发换证提醒：先发提醒并指定换证责任人。'))
    if x['warn'] == 'expired' and ct.get('required'):
        out.append(_tr('强制证照已过期：按准入冻结策略会自动冻结，补证前不要下新单。'))
    if x['verify'] == 'pending':
        out.append(_tr('还没核验：对照原件或官网查询结果核验。'))
    if x.get('impact'):
        out.append(_tr('失效影响：{v}', v=x['impact']))
    return _out(_tr('分析这张证照的风险并给出处理建议。'), {'cert': dict(x), 'type': ct}, out)


def freeze(c, f):
    out = [_tr('{s} 冻结“{sc}”（{st}）：原因 {r}。', s=K.sup_label(c, f['supplier']), sc=K.enum_label('pu_freeze', 'scope', f['scope']), st=K.enum_label('pu_freeze', 'status', f['status']),
               r=f.get('reason') or ''),
           _tr('影响在途订单 {n} 张、金额 {a:,.2f}；受阻环节：{b}；受影响品类：{k}。', n=f.get('open_po') or 0, a=f.get('open_amt') or 0, b=f.get('blocked_text') or '—', k=f.get('cats_text') or '—')]
    alts = _alts(c, f['supplier'])
    out.append(_tr('同品类替代货源：{v}。', v=_tr('、').join(alts[:5])) if alts else _tr('没有同品类替代货源：冻结前评估断供风险。'))
    out.append(_tr('解冻条件：{v}', v=f.get('release_cond') or ''))
    return _out(_tr('分析这张冻结单的影响范围，并起草冻结 / 解冻建议。'), {'freeze': dict(f), 'alternatives': alts}, out)


def blacklist(c, b):
    out = [_tr('{s}：{t}，原因“{r}”，依据 {d}（{bt}），涉及金额 {a:,.2f}。', s=K.sup_label(c, b['supplier']), t=K.enum_label('pu_blacklist', 'ltype', b['ltype']), r=b.get('reason') or '',
               d=b.get('basis_doc') or '', bt=K.enum_label('pu_blacklist', 'basis_type', b.get('basis_type')), a=b.get('amount') or 0),
           _tr('关联 SCAR {n} 张（未闭环 {o}）；在途订单 {p} 张、金额 {m:,.2f}。', n=b.get('n_scar') or 0, o=b.get('n_scar_open') or 0, p=b.get('open_po') or 0, m=b.get('open_amt') or 0)]
    alts = _alts(c, b['supplier'])
    out.append(_tr('替代货源：{v}。', v=_tr('、').join(alts[:5])) if alts else _tr('没有替代货源：列入前先完成寻源。'))
    return _out(_tr('汇总失信证据并起草列入意见。'), {'blacklist': dict(b), 'alternatives': alts}, out)


def rfq(c, r):
    ls = K.lines(c, 'pu_rfq_line', 'rfq', r['id'])
    invited = {x['supplier'] for x in K.lines(c, 'pu_rfq_sup', 'rfq', r['id'])}
    sm = TABLES['supplier_material']
    cand = set()
    for ln in ls:
        for x in db.rows(c, 'supplier_material', sm.c.material == ln['material'], sm.c.approved.is_(True)):
            if x['supplier'] not in invited:
                cand.add(x['supplier'])
    out = [_tr('{c}：{n} 行，邀请 {i} 家，已回复 {r} 家（应答率 {p}%）。', c=r['code'], n=len(ls), i=r.get('n_invited') or 0, r=r.get('n_replied') or 0, p=r.get('reply_pct') or 0)]
    if cand:
        out.append(_tr('建议补充邀请（合格供方清单里有这些物料）：{v}。', v=_tr('、').join(K.sup_label(c, s) for s in sorted(cand)[:6])))
    if r.get('budget') and r.get('lowest_amt'):
        out.append(_tr('预算 {b:,.2f}，最低报价 {l:,.2f}，预计节约 {s:,.2f}。', b=r['budget'], l=r['lowest_amt'], s=r.get('saving') or 0))
    if (r.get('n_replied') or 0) < K.pf(c, 'pu_rfq_min_reply') and r['status'] in ('sent', 'quoting'):
        out.append(_tr('应答不足：截止前催报或延长截止日期。'))
    return _out(_tr('起草询价的供应商范围和推进建议。'), {'rfq': dict(r), 'lines': ls}, out)


def quote(c, q):
    out = [_tr('{s} 报价 {c}：含税 {a:,.2f}，排名 {r}，较最低价 +{p}%，交期 {d} 天，阶梯价 {t} 档。', s=K.sup_label(c, q['supplier']), c=q['code'], a=q.get('amount') or 0, r=q.get('rank') or '—',
               p=q.get('vs_low_pct') or 0, d=q.get('lead_days') or 0, t=q.get('n_tiers') or 0)]
    r = db.get(c, 'pu_rfq', q['rfq']) if q.get('rfq') else None
    if r and r.get('need_date') and q.get('avail_date') and q['avail_date'] > r['need_date']:
        out.append(_tr('可交付日期 {a} 晚于需求日期 {b}：要求供应商压缩交期或分批交付。', a=q['avail_date'], b=r['need_date']))
    if q.get('valid_to') and q['valid_to'] < K.today():
        out.append(_tr('报价已过有效期：定标前请供应商确认。'))
    return _out(_tr('抽取这份报价的要点，横向比较并给出建议。'), {'quote': dict(q)}, out)


def compare(c, cm):
    ls = K.lines(c, 'pu_compare_line', 'cmp', cm['id'])
    out = [_tr('有效报价 {n} 家，最高较最低价差 {s}%；系统推荐 {r}（{v} 分）。', n=cm.get('n_valid') or 0, s=cm.get('spread_pct') or 0, r=K.sup_label(c, cm.get('rec_sup')) or '—',
               v=cm.get('rec_score') or 0)]
    dash = lambda v: '—' if v is None else v      # noqa: E731 —— 没有交期 / 质量 / 服务数据的不打分
    for x in ls[:5]:
        out.append(_tr('- {s}：价格 {p} / 交期 {d} / 质量 {q} / 服务 {v} → {t}', s=K.sup_label(c, x['supplier']), p=x['s_price'], d=dash(x['s_delivery']), q=dash(x['s_quality']),
                       v=dash(x['s_service']), t=x['total']))
    if (cm.get('spread_pct') or 0) >= 15:
        out.append(_tr('价差 ≥ 15%：核对规格与报价口径是否一致，必要时二轮议价。'))
    if cm.get('win_sup') and cm.get('win_sup') != cm.get('rec_sup'):
        out.append(_tr('中标与系统推荐不同：定标理由要写清楚。'))
    return _out(_tr('给出比价评分建议和定标意见。'), {'compare': dict(cm), 'lines': ls}, out)


def price_list(c, pl):
    ls = K.lines(c, 'pu_price_line', 'pl', pl['id'])
    up = sorted([x for x in ls if (x.get('impact') or 0) > 0], key=lambda x: -x['impact'])
    out = [_tr('{c}：{n} 行，平均调幅 {p}%，调价年化影响 {i:,.2f}，距失效 {d} 天。', c=pl['code'], n=len(ls), p=pl.get('avg_adj_pct') or 0, i=pl.get('annual_impact') or 0,
               d=pl.get('days_left'))]
    for x in up[:3]:
        out.append(_tr('涨价最多：{m} +{p}%（年化 {i:,.2f}），建议比价或谈判。', m=K.mat_label(c, x['material']), p=x.get('adj_pct') or 0, i=x['impact']))
    return _out(_tr('测算这张价目表的调价影响。'), {'price_list': dict(pl), 'lines': ls}, out)


def contract(c, k):
    out = [_tr('{c}：{n}，执行率 {p}%（已下单 {o:,.2f} / 合同 {a:,.2f}），{s}，到期 {e}。', c=k['code'], n=k['name'], p=k.get('exec_pct') or 0, o=k.get('ordered') or 0, a=k.get('amount') or 0,
               s=K.enum_label('pu_contract', 'status', k['status']), e=k.get('end'))]
    if k.get('start') and k.get('end') and k['end'] > k['start']:
        el = max(0.0, min(1.0, (K.today() - k['start']).days / (k['end'] - k['start']).days)) * 100
        if (k.get('exec_pct') or 0) + 20 < el:
            out.append(_tr('时间过去 {t:.0f}%，执行只有 {p}%：执行滞后，确认需求或调整约定数量。', t=el, p=k.get('exec_pct') or 0))
    if not (k.get('penalty') or '').strip():
        out.append(_tr('没有违约条款：补充逾期交货 / 质量违约责任。'))
    if (k.get('warranty_amt') or 0) > 0 and not k.get('warranty_back') and k['status'] in ('expired', 'terminated'):
        out.append(_tr('质保金 {a:,.2f} 还没退：到期日 {d}。', a=k['warranty_amt'], d=k.get('warranty_return')))
    if k['status'] == 'expiring':
        out.append(_tr('即将到期：评估续签或重新寻源。'))
    return _out(_tr('审阅这份采购合同的交付与履约风险。'), {'contract': dict(k)}, out)


def change(c, x):
    ls = K.lines(c, 'pu_change_line', 'chg', x['id'])
    out = [_tr('{c} 变更 {d}：{i}，{n} 行，金额影响 {a:,.2f}。', c=x['code'], d=x.get('doc_code') or '', i=x['item'], n=len(ls), a=x.get('amt_impact') or 0)]
    for ln in ls[:6]:
        out.append(f"- #{ln.get('src_seq') or '-'} {K.enum_label('pu_change_line', 'field', ln['field'])}: {ln.get('before') or ''} → {ln['after']} {ln.get('diff') or ''}")
    if x['doc_kind'] == 'purchase_order' and x.get('po'):
        if db.rows(c, 'pu_asn', purchase_order=x['po'], status='confirmed'):
            out.append(_tr('这张订单有在途的到货通知：改数量 / 交期前和供应商、仓库确认。'))
    if x.get('need_confirm'):
        out.append(_tr('需要供应商确认：审批后发确认，确认后才反写。'))
    return _out(_tr('起草这张变更的影响分析。'), {'change': dict(x), 'lines': ls}, out)


def asn(c, a):
    out = [_tr('{c}：{t}，预计 {e} 到货，预告 {q:g}，已收 {r:g}，拒收 {j:g}。', c=a['code'], t=K.enum_label('pu_asn', 'transit', a['transit']), e=a.get('eta'), q=a.get('qty_total') or 0,
               r=a.get('qty_received') or 0, j=a.get('qty_rejected') or 0)]
    late = [ln for ln in K.lines(c, 'pu_asn_line', 'asn', a['id']) if ln.get('promise_date') and a.get('eta') and a['eta'] > ln['promise_date']]
    if late:
        out.append(_tr('{n} 行预计到货晚于订单承诺交期：提前通知计划。', n=len(late)))
    if a['transit'] == 'arrived' and not a.get('receipt'):
        out.append(_tr('已到货还没收货：下推采购入库。'))
    return _out(_tr('分析这张到货通知的风险。'), {'asn': dict(a)}, out)


def pay_req(c, r):
    from . import master
    okp, why = master.payable_account(c, r.get('bank_account'))
    out = [_tr('{c}：{s} 申请 {a:,.2f}，已付 {p:,.2f}，计划 {d} 付款，{st}。', c=r['code'], s=K.sup_label(c, r['supplier']), a=r.get('net') or 0, p=r.get('paid') or 0, d=r.get('plan_date'),
               st=K.enum_label('pu_pay_req', 'pay_status', r['pay_status'])),
           _tr('收款账户：{v}。', v=_tr('可以付款') if okp else why)]
    fs = K.frozen_steps(c, r['supplier'])
    if 'payment' in fs:
        out.append(_tr('供应商付款冻结（{v}）：不能付款。', v=fs['payment']))
    if r['pay_status'] == 'overdue':
        out.append(_tr('已逾期 {d} 天：尽快安排付款，避免影响交付。', d=r.get('overdue_days') or 0))
    return _out(_tr('核查这张付款申请能不能付。'), {'pay_req': dict(r)}, out)


def evaluation(c, e):
    ls = K.lines(c, 'pu_eval_line', 'eval', e['id'])
    low = sorted([x for x in ls if x.get('full')], key=lambda x: K.num(x['score']) / K.num(x['full']))[:3]
    out = [_tr('{s}：得分率 {r}%，等级 {l}，结论“{c}”，建议分级“{g}”。', s=K.sup_label(c, e['supplier']), r=e.get('rate') or 0, l=e.get('level') or '—',
               c=K.enum_label('pu_eval', 'conclusion', e.get('conclusion')), g=K.enum_label('pu_eval', 'grade_after', e.get('grade_after')))]
    for x in low:
        out.append(_tr('弱项：{i} {s:g}/{f:g}', i=x['item'], s=x['score'], f=x['full']))
    if e.get('veto'):
        out.append(_tr('否决项触发：结论只能是“否决”，建议进入淘汰流程或限期整改后复评。'))
    return _out(_tr('辅助评估评分并起草结论。'), {'eval': dict(e), 'lines': ls}, out)


def grade_change(c, g):
    ls = K.lines(c, 'pu_grade_change_line', 'gc', g['id'])
    out = [_tr('{s}：{a} → {b}（{d}），依据 {n}，绩效得分 {p}。', s=K.sup_label(c, g['supplier']), a=K.enum_label('pu_grade_change', 'cur_grade', g.get('cur_grade')),
               b=K.enum_label('pu_grade_change', 'new_grade', g['new_grade']), d=K.enum_label('pu_grade_change', 'direction', g.get('direction')), n=g.get('basis_no') or '', p=g.get('perf_score'))]
    down = [x for x in ls if x.get('delta') is not None and x['delta'] < 0]
    for x in down[:3]:
        out.append(_tr('环比下降：{i} {d:+}', i=x['item'], d=x['delta']))
    if g.get('worst'):
        out.append(_tr('最低分项：{v}', v=g['worst']))
    return _out(_tr('给出调级建议并起草审批意见。'), {'grade_change': dict(g), 'lines': ls}, out)


def perf(c, p):
    ls = K.lines(c, 'pu_perf_line', 'perf', p['id'])
    out = [_tr('{s} {per}：综合得分 {v}，等级 {l}，环比 {d}。', s=K.sup_label(c, p['supplier']), per=p['period'],
               v=p['pu_score6'] if p.get('pu_score6') is not None else _tr('数据不足'), l=p.get('pu_level6') or '—', d=p.get('pu_delta') if p.get('pu_delta') is not None else '—')]
    for x in sorted((z for z in ls if z.get('score') is not None), key=lambda z: z['score'])[:3]:     # 无数据的指标不打分，不算失分
        out.append(_tr('失分：{n} 实测 {a}（目标 {t}）→ {s} 分', n=x['name'], a=x.get('actual'), t=x.get('target'), s=x.get('score')))
    if p.get('pu_trig_scar'):
        out.append(_tr('低于 SCAR 线：发 SCAR 要求 8D 整改。'))
    return _out(_tr('分析这张记分卡的绩效下滑原因。'), {'perf': dict(p), 'lines': ls}, out)


FN = {'pu_onboard': onboard, 'pu_cert': cert, 'pu_freeze': freeze, 'pu_blacklist': blacklist, 'pu_rfq': rfq, 'pu_quote': quote, 'pu_compare': compare, 'pu_price_list': price_list,
      'pu_contract': contract, 'pu_change': change, 'pu_asn': asn, 'pu_pay_req': pay_req, 'pu_eval': evaluation, 'pu_grade_change': grade_change, 'supplier_perf': perf}


def analyze(c, entity, row) -> str:
    fn = FN.get(entity)
    return fn(c, row) if fn else _tr('没有这类分析')
