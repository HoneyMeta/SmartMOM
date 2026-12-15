"""研发的 AI 分析（规则版 + 大模型版）：设计 BOM 发布风险、设计特殊特性的控制覆盖、试模问题、物质合规、变体、需求、模具成本。
AI 功能开关“研发 AI 分析”（plm_ai）开启并配置了大模型时改写成建议，否则给规则版；只返回文字，不改数据。"""
import json

from .. import db
from ..i18n import _tr
from . import common as K

FEATURE = ('plm_ai', '研发 AI 分析', '设计 BOM / 设计特性 / 试模 / 物质合规 / 变体 / 需求 / 模具成本页面上的 AI 分析与起草（关闭时用规则版）')


def _llm(task, facts, rule_text):
    try:
        from ..services import ai_switch
        from ..services.ai import chat_once, llm_available
        if not ai_switch.enabled('plm_ai') or not llm_available():
            return None
        from ..i18n import llm_instruction
        return chat_once(task + '\n\n' + _tr('事实：') + json.dumps(facts, ensure_ascii=False, default=str) + '\n\n' + _tr('规则分析：') + rule_text + '\n\n' + llm_instruction(),
                         system=_tr('你是制造企业的研发与工艺工程师（BOM、特殊特性、模具开发、物质合规、产品配置）。只用给出的事实，不编造数字；用 3~6 条简洁的要点回答，最后给出建议动作。'))
    except Exception:   # noqa: BLE001
        return None


def _out(task, facts, lines_):
    rule = '\n'.join(x for x in lines_ if x)
    return _llm(task, facts, rule) or rule


def ebom(c, b):
    from .bom import check
    res = check(c, b) if b['status'] in ('draft', 'review') else []
    out = [_tr('{m} 设计 BOM {v}（{s}），{n} 行。', m=K.mat_label(c, b['product']), v=b['version'], s=b['status'], n=b['lines_n'] or 0)]
    out += [('✗ ' if a == 'block' else '! ') + m for a, m in res[:8]]
    if b['status'] == 'released' and not b['mbom']:
        out.append(_tr('已发布但还没转制造 BOM：工艺补损耗、供料方式和工序后生效。'))
    if not res and b['status'] in ('draft', 'review'):
        out.append(_tr('检查都通过，可以发布。'))
    return _out(_tr('评估这张设计 BOM 的发布风险。'), dict(b), out)


def design_char(c, x):
    out = [_tr('{n}（{cls}）：{lo} ~ {hi} {u}。', n=x['name'], cls=x['cls'], lo=x['lo'], hi=x['hi'], u=x['unit'] or '')]
    if not x['pfmea']:
        out.append(_tr('还没进 FMEA：点“推到 FMEA”，评估失效模式与严重度。'))
    if not x['in_cp']:
        out.append(_tr('控制计划里没有：关键 / 重要特性要在控制计划里写测量方法、频次和反应计划。'))
    if x['cls'] == 'CC':
        out.append(_tr('关键特性：建议 100% 检验或 SPC（Cpk ≥ 1.67），首件和换型确认。'))
    return _out(_tr('评估这个设计特殊特性的控制覆盖。'), dict(x), out)


def mold_trial(c, t):
    issues = K.lines(c, 'plm_mold_issue', 'trial', t['id'])
    out = [_tr('第 {r} 轮试模：样件 {s}，合格 {o}（{y}），未关问题 {n}。', r=t['round'] or 1, s=t['sample_qty'] or 0, o=t['ok_qty'] or 0,
               y='—' if t['yield_pct'] is None else f"{t['yield_pct']:g}%", n=t['issues_open'] or 0)]
    major = [i for i in issues if i['severity'] == 'major' and i['status'] != 'closed']
    if major:
        out.append(_tr('严重问题：{s}，先整改再验收。', s=_tr('、').join(i['issue'] for i in major[:4])))
    if (t['yield_pct'] or 0) < 95 and t['sample_qty']:
        out.append(_tr('合格率低于 95%：排查工艺参数窗口，必要时修模。'))
    return _out(_tr('分析这次试模并给出验收建议。'), dict(t), out)


def comp_check(c, x):
    d = x['detail'] or {}
    out = [x['summary'] or _tr('还没运行校验。')]
    for v in (d.get('violations') or [])[:5]:
        out.append(_tr('{m}：{s} {p:g} ppm（限值 {l:g}，{r}）', m=v['material_label'], s=v['substance'], p=v['ppm'], l=v['limit'], r=v['reg']))
    if d.get('missing'):
        out.append(_tr('缺申报 {n} 个：向供应商要 FMD / IPC-1752A 或第三方检测报告。', n=len(d['missing'])))
    return _out(_tr('解读物质合规校验结果，给出整改建议。'), {k: x[k] for k in ('code', 'result', 'summary')}, out)


def variant(c, v):
    out = [_tr('变体 {c}：{t}；展开 {n} 行。', c=v['code'], t=v['choice_text'] or '—', n=v['lines_n'] or 0)]
    if v['status'] == 'generated':
        out.append(_tr('变体物料和设计 BOM 已生成：发布设计 BOM 后转制造 BOM。'))
    return _out(_tr('说明这个产品变体。'), dict(v), out)


def requirement(c, r):
    out = [_tr('{t}（{p}，{s}）。', t=r['title'], p=r['priority'], s=r['status'])]
    if not r['acceptance']:
        out.append(_tr('没有验收标准：写成可测量的指标。'))
    if r['status'] in ('accepted',) and not (r['design_char'] or r['ebom']):
        out.append(_tr('已接受但还没对应设计：关联设计特性或设计 BOM 便于追溯。'))
    return _out(_tr('评估这条需求的完整性和追溯。'), dict(r), out)


def mold_cost(c, m):
    out = [_tr('合计 {t:,.2f}，单件摊销 {p}，预算 {b}。', t=m['total'] or 0, p='—' if m['per_piece'] is None else f"{m['per_piece']:.4f}",
               b='—' if m['budget'] is None else f"{m['budget']:,.2f}")]
    if (m['variance'] or 0) > 0:
        out.append(_tr('超预算 {v:,.2f}：查修模 / 改模费用的原因，客户承担部分及时开票。', v=m['variance']))
    return _out(_tr('分析这副模具的成本。'), dict(m), out)


FN = {'plm_ebom': ebom, 'plm_design_char': design_char, 'plm_mold_trial': mold_trial, 'plm_comp_check': comp_check, 'plm_variant': variant, 'plm_requirement': requirement,
      'plm_mold_cost': mold_cost}


def analyze(c, entity, row):
    return FN[entity](c, row)
