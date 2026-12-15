"""仓储 AI 分析（规则版 + 大模型版）：波次缺货与补货建议、拣货短拣处置、上架库位推荐理由、盘点差异 / 疑似错盘、差异报告解读、呆滞料处置、在途超期跟催、
报废原因与责任、收货异常、调整异常、缺料清单、临期处置、搬运超时。

AI 功能开关“仓储 AI 分析”（wm_ai）开启并配置了大模型时，把规则版的事实和结论交给大模型改写成建议；否则（或调用失败）直接给规则版。只返回文字，不改数据。"""
import json

from .. import db
from ..i18n import _tr
from . import common as K, stockops as S, strategy

FEATURE = ('wm_ai', '仓储 AI 分析', '波次 / 拣货 / 上架 / 盘点 / 呆滞 / 在途 / 报废 / 收货 / 调整 / 可用库存 / 效期 / 搬运等页面上的 AI 分析（关闭时用规则版）')


def _llm(task, facts, rule_text):
    try:
        from ..services import ai_switch
        from ..services.ai import chat_once, llm_available
        if not ai_switch.enabled('wm_ai') or not llm_available():
            return None
        from ..i18n import llm_instruction
        prompt = task + '\n\n' + _tr('事实：') + json.dumps(facts, ensure_ascii=False, default=str) + '\n\n' + _tr('规则分析：') + rule_text + '\n\n' + llm_instruction()
        return chat_once(prompt, system=_tr('你是制造企业的仓储物流专家（WMS 作业、库存控制、盘点与批次追溯）。只用给出的事实，不编造数字；用 3~6 条简洁的要点回答，最后给出建议动作。'))
    except Exception:   # noqa: BLE001 —— 大模型失败退回规则版
        return None


def _out(task, facts, ls):
    rule = '\n'.join(x for x in ls if x)
    return _llm(task, facts, rule) or rule


def wave(c, w):
    ls = K.lines(c, 'wm_wave_line', 'wave', w['id'])
    short = [x for x in ls if float(x.get('qty_short') or 0) > 1e-9]
    out = [_tr('波次 {c}：{d} 张出库单、{n} 行，分配结果“{a}”。', c=w['code'], d=w.get('doc_n') or 0, n=len(ls), a=w.get('alloc') or '-')]
    for x in short[:8]:
        av = sum(r['avail'] for r in strategy.candidates(c, x['material'], w['warehouse']))
        other = S.stock_rows(c, x['material'], w['warehouse'])
        out.append(_tr('{m} 缺 {s:g}（可分配 {a:g}，库位行 {r} 个）：查有没有待检 / 冻结库存可以放行，或从别的仓调拨；有补货规则的已按需生成补货任务。',
                       m=K.mat_label(c, x['material']), s=float(x['qty_short']), a=av, r=len(other)))
    if not short:
        out.append(_tr('没有缺货，可以按库位顺序下发拣货。'))
    return _out(_tr('分析这个波次的缺货并给出处理建议。'), {'wave': w['code'], 'lines': ls}, out)


def pick(c, p):
    out = [_tr('拣货 {c}：应拣 {a:g}，实拣 {b:g}，短拣 {s:g}。', c=p['code'], a=float(p['qty_plan'] or 0), b=float(p['qty_act'] or 0), s=float(p.get('qty_short') or 0))]
    if float(p.get('qty_short') or 0) > 1e-9:
        alt = strategy.candidates(c, p['material'], p['warehouse'])
        out.append(_tr('其他可拣库位：{l}。建议“生成补拣任务”，库位实物和账面不符的开移库 / 盘点核对。', l=', '.join(f"{K.code_of(c, 'location', r['location'])}×{r['avail']:g}" for r in alt[:5]) or '—'))
    if p.get('loc_diff'):
        out.append(_tr('实际取货库位和建议不一致：检查是否放错库位（原因：{r}）。', r=p.get('diff_reason') or '-'))
    return _out(_tr('分析这个拣货任务的短拣 / 库位差异。'), dict(p), out)


def putaway(c, t):
    loc, area, sname, basis = strategy.recommend(c, t['material'], float(t['qty']), t['warehouse'], t.get('lot'), t.get('state') or 'good')
    out = [_tr('按上架策略“{s}”推荐 {l}（{b}）。', s=sname, l=K.code_of(c, 'location', loc) or '—', b=basis)]
    if t.get('sug_loc') and loc != t['sug_loc']:
        out.append(_tr('和任务上的建议库位 {o} 不同：库位占用变了，可以点“重新推荐库位”。', o=K.code_of(c, 'location', t['sug_loc'])))
    return _out(_tr('解释上架库位推荐。'), dict(t), out)


def count(c, h):
    ls = K.lines(c, 'wm_count_line', 'doc', h['id'])
    diff = [x for x in ls if abs(float(x.get('diff_qty') or 0)) > 1e-9]
    out = [_tr('盘点 {c}：{n} 行，差异 {d} 行，准确率 {a}%。', c=h['code'], n=len(ls), d=len(diff), a=h.get('accuracy') or '-')]
    pairs = {}
    for x in diff:
        pairs.setdefault((x['material'], x.get('lot')), []).append(x)
    for (m, lot), xs in pairs.items():
        if len(xs) > 1 and abs(sum(float(x['diff_qty']) for x in xs)) < 1e-6:
            out.append(_tr('{m} 批次 {l} 在 {n} 个库位一盈一亏且合计为 0：疑似放错库位（不是丢失），做移库而不是盘盈盘亏。', m=K.mat_label(c, m), l=lot or '-', n=len(xs)))
    big = sorted(diff, key=lambda x: -abs(float(x.get('diff_amount') or 0)))[:3]
    for x in big:
        out.append(_tr('{m} 差异 {d:g}（{p}%）金额 {a}：复盘确认，原因“{r}”。', m=K.mat_label(c, x['material']), d=float(x['diff_qty']), p=x.get('diff_pct'),
                       a=x.get('diff_amount'), r=x.get('reason') or _tr('未填')))
    if not diff:
        out.append(_tr('账实相符。'))
    return _out(_tr('识别盘点差异与疑似错盘，给出处理建议。'), {'count': h['code'], 'diff': diff[:30]}, out)


def count_report(c, r):
    out = [_tr('账实相符率 {a}%（目标 {t}%），主要原因：{m}。', a=r.get('accuracy'), t=r.get('target'), m=r.get('top_reason') or '-'), r.get('suggest') or '']
    return _out(_tr('解读这份盘点差异报告。'), dict(r), out)


def stale(c, r):
    sug = {'scrap': _tr('报废（开报废单，金额定档审批）'), 'transfer': _tr('调拨到在用的仓库'), 'discount': _tr('降价处理 / 内部消化'), 'return': _tr('和供应商协商退货'),
           'watch': _tr('继续观察，下调补货参数')}
    out = [_tr('{m} 在 {w} 无动销 {d} 天、库龄 {a} 天、年周转 {t}，命中“{h}”。', m=K.mat_label(c, r['material']), w=K.code_of(c, 'warehouse', r['warehouse']), d=r.get('idle_days'),
               a=r.get('age_days'), t=r.get('turnover'), h=r.get('rule_hit')), _tr('建议：{s}；同时把安全库存 / 再订货点调低，避免继续补货。', s=sug.get(r.get('suggest'), '-'))]
    return _out(_tr('识别呆滞原因并起草处置建议。'), dict(r), out)


def transit(c, r):
    out = [_tr('在途 {c}：发出 {o:g}，已收 {i:g}，在途 {t:g}，在途 {d} 天（超期 {x} 天）。', c=r['code'], o=float(r['qty_out'] or 0), i=float(r['qty_in'] or 0),
               t=float(r['qty_transit'] or 0), d=r.get('transit_days') or 0, x=r.get('overdue_days') or 0)]
    if (r.get('overdue_days') or 0) > 0:
        out.append(_tr('已超期：联系承运商 {c} 确认位置（“催货提醒”），超过 7 天按责任方登记在途差异。', c=r.get('carrier') or '-'))
    return _out(_tr('分析在途超期并起草跟催。'), dict(r), out)


def scrap(c, h):
    ls = K.lines(c, 'wm_scrap_line', 'doc', h['id'])
    out = [_tr('报废 {c}：{n} 行，金额 {a}，审批 {l} 级（{ch}）。', c=h['code'], n=len(ls), a=h.get('amount'), l=h.get('appr_level') or 1, ch=h.get('appr_chain') or '-')]
    if h.get('recoverable'):
        out.append(_tr('可追偿：关联供应商开索赔（SCAR / 扣款）。'))
    if not h.get('ncr') and h.get('reason') == 'quality':
        out.append(_tr('质量报废建议关联 NCR，做原因分析和纠正措施。'))
    return _out(_tr('起草报废原因与责任分析。'), {'scrap': h['code'], 'lines': ls}, out)


def rcv(c, t):
    out = [_tr('收货 {c}：通知 {n:g}，已扫 {s:g}，差异 {d:g}（{p}%）。', c=t['code'], n=float(t['qty_notice'] or 0), s=float(t['qty_scan'] or 0), d=float(t.get('qty_diff') or 0),
               p=t.get('diff_pct') or 0)]
    if abs(float(t.get('qty_diff') or 0)) > 1e-9:
        out.append(_tr('有差异：拍照留证、和来源方（{p}）确认，短收按实收入库、超收按超收容差处理。', p=t.get('partner') or '-'))
    if not t.get('lot'):
        out.append(_tr('批次还没录。'))
    return _out(_tr('提示收货异常。'), dict(t), out)


def adjust(c, h):
    ls = K.lines(c, 'wm_adjust_line', 'doc', h['id'])
    out = [_tr('调整 {c}：数量净变动 {q:g}、金额 {a}，原因“{r}”。', c=h['code'], q=float(h.get('qty_net') or 0), a=h.get('amount_net'), r=h.get('reason'))]
    big = [x for x in ls if abs(float(x.get('qty') or 0)) > max(10.0, abs(float(x.get('qty_before') or 0)) * 0.2)]
    if big:
        out.append(_tr('{n} 行调整幅度超过 20%：要有证据单号（盘点单 / 检验单），审批时重点核对。', n=len(big)))
    return _out(_tr('识别异常库存调整。'), {'adjust': h['code'], 'lines': ls}, out)


def avail(c, r):
    out = [_tr('{m}：现存 {o:g}，可用 {a:g}，已预留 {r:g}（硬 {h:g} / 软 {s:g}），安全库存 {sf}，缺口 {g:g}。', m=K.mat_label(c, r['material']), o=float(r['onhand'] or 0),
               a=float(r['avail'] or 0), r=float(r['reserved'] or 0), h=float(r['alloc'] or 0), s=float(r['soft'] or 0), sf=r.get('safety') or '-', g=float(r['gap'] or 0))]
    if float(r['gap'] or 0) > 0:
        out.append(_tr('缺料：待检 {q:g} 可以加急检验放行；在途 {t:g}；不够的发起请购 / 调拨申请。', q=float(r['qc'] or 0), t=float(r['transit'] or 0)))
    return _out(_tr('起草缺料说明。'), dict(r), out)


def expiry(c, r):
    out = [_tr('批次 {l}（{m}）{d} 天后到期（{e}），FEFO 顺位 {f}，建议：{s}。', l=r['lot'], m=K.mat_label(c, r['material']), d=r['days_left'], e=r['expiry'], f=r.get('fefo_rank'),
               s=r.get('suggest'))]
    return _out(_tr('给出临期批次处置建议。'), dict(r), out)


def carry(c, t):
    out = [_tr('搬运 {c}：{s}，最近回报“{r}”。', c=t['code'], s=t.get('carry_status'), r=t.get('last_report') or '-')]
    if t.get('carry_status') in ('error', 'manual'):
        out.append(_tr('异常：{e}。查接口日志里的报文；终点不一致的到现场核对后“人工完成”。', e=t.get('err_msg') or t.get('manual_reason') or '-'))
    return _out(_tr('识别搬运超时 / 异常并起草处置。'), dict(t), out)


FN = {'wm_wave': wave, 'wm_pick': pick, 'wm_putaway': putaway, 'wm_count': count, 'wm_count_report': count_report, 'wm_rpt_stale': stale, 'wm_transit': transit,
      'wm_scrap': scrap, 'wm_rcv_task': rcv, 'wm_adjust': adjust, 'wm_avail': avail, 'wm_expiry': expiry, 'wm_carry': carry}


def analyze(c, entity, row):
    return FN[entity](c, row)
