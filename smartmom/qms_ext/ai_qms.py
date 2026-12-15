"""质量体系的 AI 起草（规则版 + 大模型版）：让步申请说明、保修失效分析与索赔结论、从 8D 提炼经验教训、审核检查表补充、管理评审决议与行动项、
风险描述与缓解措施、抽样方案推荐说明、满意度调研摘要。

AI 功能开关"质量体系 AI 起草"（qms_ai）开启并配置了大模型时调用大模型，否则（或调用失败）用规则版。起草的内容只写进草稿字段，
由人核对后再提交 / 发布（写操作仍走单据动作）。"""
from ..i18n import _tr
import json
import re

from .. import db
from . import common as K

CC_TXT = {'safety': '安全特性', 'critical': '关键特性', 'major': '重要特性', 'general': '一般特性'}
SEP = re.compile('[' + chr(0x3002) + '\n;' + chr(0xff1b) + ']')
FEATURE = ('qms_ai', '质量体系 AI 起草', '让步申请、失效分析、经验教训提炼、审核检查表、管理评审决议、风险措施、抽样推荐的大模型起草（关闭时用规则版）')


def _llm(prompt, facts, system=None):
    try:
        from ..services import ai_switch
        from ..services.ai import chat_once, llm_available
        if not ai_switch.enabled('qms_ai') or not llm_available():
            return None
        from ..i18n import llm_instruction
        return chat_once(prompt + '\n\n' + json.dumps(facts, ensure_ascii=False, default=str) + '\n\n' + llm_instruction(),
                         system=system or _tr('你是汽车零部件企业的资深质量工程师（IATF 16949）。只用给出的事实，不编造数字；用简洁的条目回答。'))
    except Exception:       # noqa: BLE001 —— 大模型失败退回规则版
        return None


def _json(text):
    if not text:
        return None
    m = re.search(r'\{.*\}|\[.*\]', text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except ValueError:
        return None


def _lab(c, ent, rid, f='name'):
    r = db.get(c, ent, rid) if rid else None
    return (f"{r.get('code') or ''} {r.get(f) or ''}".strip() if r else '')


# ───────────────────────── 让步申请 ─────────────────────────
def concession_text(c, r):
    n = db.get(c, 'ncr', r['ncr']) if r.get('ncr') else None
    d = db.get(c, 'defect_code', n['defect']) if n and n.get('defect') else None
    facts = {'material': _lab(c, 'material', r.get('material')), 'qty': r.get('qty'), 'deviation': r.get('deviation'), 'content': r.get('content'),
             'char_class': r.get('char_class'), 'ncr': (n or {}).get('code'), 'defect': (d or {}).get('name'), 'root_cause': (n or {}).get('root_cause'),
             'customer': r.get('customer'), 'conditions': r.get('conditions')}
    rule = '\n'.join([
        _tr('一、偏离情况：{m} 共 {q} 件，{dev}。', m=facts['material'] or '—', q=r.get('qty') or '—', dev=r.get('deviation') or ''),
        _tr('二、原因：{v}', v=(n or {}).get('root_cause') or _tr('见 NCR {code} 原因分析', code=(n or {}).get('code') or '—')),
        _tr('三、影响评估：偏离项为{cc}，不影响装配和功能（需开发 / 品保会签确认）；不涉及安全特性。', cc=_tr(CC_TXT.get(r.get('char_class') or 'general', ''))),
        _tr('四、实施条件：{v}；让步品单独标识、优先使用，追溯到批次。', v=r.get('conditions') or _tr('100% 全检挑选、贴特殊标签')),
        _tr('五、纠正措施：按 8D 处理，有效期内完成永久措施。')])
    if r.get('char_class') == 'safety':
        rule += '\n' + _tr('注意：涉及安全特性，原则上不允许让步，须客户书面批准。')
    t = _llm(_tr('起草一份不合格品让步（特采）申请说明，分 偏离情况 / 原因 / 影响评估 / 实施条件 / 纠正措施 五段，不超过 300 字：'), facts)
    return (t, 'ai') if t else (rule, 'rule')


# ───────────────────────── 保修失效分析 ─────────────────────────
def warranty_text(c, r):
    from ..schema import TABLES
    wt = TABLES['warranty_claim']
    same = db.rows(c, 'warranty_claim', wt.c.failure_mode == r['failure_mode'], wt.c.id != r['id'])
    ntf = sum(1 for x in same if x.get('conclusion') == 'ntf')
    facts = {'part': _lab(c, 'material', r.get('material')), 'customer': _lab(c, 'customer', r.get('customer')), 'failure_mode': r['failure_mode'],
             'fail_date': r.get('fail_date'), 'mileage': r.get('mileage'), 'qty': r.get('qty'), 'claim': r.get('claim_amount'),
             'history_same_mode': len(same), 'history_ntf': ntf, 'history_true': sum(1 for x in same if x.get('conclusion') == 'true')}
    lines = [_tr('失效模式：{v}（同类历史 {n} 单，其中 NTF {k} 单）', v=r['failure_mode'], n=len(same), k=ntf),
             _tr('分析步骤：1) 外观 / 尺寸复测；2) 台架复现（按失效工况）；3) 剖切或金相查原因；4) 追溯同批次生产记录、工艺参数和来料。')]
    if same and ntf / len(same) >= 0.5:
        lines.append(_tr('初步判断：同类件多为未复现（NTF），建议先做台架复现，复现不了按 NTF 与客户协商，不予理赔或只承担分析费用。'))
    else:
        lines.append(_tr('初步判断：若复现，按真失效处理，发起 8D；按责任比例理赔，外购件追偿供应商。'))
    if r.get('claim_amount'):
        lines.append(_tr('索赔金额 {v:.2f} 元：真失效且我方责任全额，共同责任按比例，NTF / 使用不当不赔。', v=float(r['claim_amount'])))
    t = _llm(_tr('起草保修件失效分析和索赔结论：说明分析步骤、初步结论（真失效 / NTF / 使用不当）和理赔建议，不超过 250 字：'), facts)
    return (t, 'ai') if t else ('\n'.join(lines), 'rule')


# ───────────────────────── 经验教训提炼 ─────────────────────────
def _first_line(s):
    s = (s or '').strip()
    return SEP.split(s)[0][:120] if s else ''


def lesson_extract(c, r8):
    rule = {'failure_mode': _first_line(r8.get('d2')) or r8.get('title') or '', 'root_cause': (r8.get('d4') or '').strip(),
            'action': '\n'.join(x for x in ((r8.get('d5') or '').strip(), (r8.get('d7') or '').strip()) if x)}
    facts = {k: r8.get(k) for k in ('title', 'd2', 'd3', 'd4', 'd5', 'd6', 'd7')}
    t = _llm(_tr('从这份 8D 提炼一条可推广的经验教训，输出 JSON：{"failure_mode": 一句话失效模式, "root_cause": 根因（去掉具体批号）, '
                 '"action": 可横向展开到同类产品 / 产线的措施（条目）}'), facts)
    j = _json(t)
    if isinstance(j, dict) and j.get('failure_mode'):
        return {'failure_mode': str(j['failure_mode']), 'root_cause': str(j.get('root_cause') or rule['root_cause']), 'action': str(j.get('action') or rule['action'])}, 'ai'
    return rule, 'rule'


# ───────────────────────── 审核检查表 ─────────────────────────
def audit_checklist(c, a, base):
    items = [{'clause': cl, 'q': _tr(q), 'ok': None, 'note': ''} for cl, q in base]
    if a.get('supplier'):
        sp = db.get(c, 'supplier', a['supplier']) or {}
        items.append({'clause': _tr('绩效'), 'q': _tr('{s} 近期来料问题（SCAR / 拒收）的纠正措施是否有效', s=sp.get('name') or ''), 'ok': None, 'note': ''})
    facts = {'type': a.get('atype'), 'standard': a.get('standard'), 'scope': a.get('scope'), 'existing': [x['q'] for x in items]}
    t = _llm(_tr('按审核类型、标准和范围，补充 3–6 条针对性的检查项（不重复已有的），输出 JSON 数组 [{"clause": 条款, "q": 检查问题}]：'), facts)
    j = _json(t)
    if isinstance(j, list):
        extra = [{'clause': str(x.get('clause') or ''), 'q': str(x.get('q') or ''), 'ok': None, 'note': ''} for x in j if isinstance(x, dict) and x.get('q')]
        if extra:
            return items + extra[:6], 'ai'
    return items, 'rule'


# ───────────────────────── 管理评审决议 ─────────────────────────
def review_resolution(c, r):
    ins = K.jl(r.get('inputs')) or []
    acts = []
    lines = [_tr('管理评审决议（草稿）— {t}', t=r['title'])]
    for x in ins:
        v = str(x.get('value') or '')
        lines.append(_tr('· {n}：{v}', n=x.get('name'), v=v))
        k = x.get('key')
        if k == 'objectives' and x.get('flag'):
            acts.append({'item': _tr('未达标的质量目标逐项制定改善计划，下季度复评'), 'owner': _tr('质量部'), 'days': 90})
        if k == 'nc' and x.get('flag'):
            acts.append({'item': _tr('清理超期未关闭的 8D，建立周例会跟踪'), 'owner': _tr('质量部'), 'days': 30})
        if k == 'supplier' and x.get('flag'):
            acts.append({'item': _tr('C 级及以下供方制定辅导 / 替代计划，必要时发起二方审核'), 'owner': _tr('采购部'), 'days': 60})
        if k == 'resource' and x.get('flag'):
            acts.append({'item': _tr('资质将到期 / 已过期人员安排复训，复训前不得独立上岗'), 'owner': _tr('人事部'), 'days': 30})
        if k == 'context' and x.get('flag'):
            acts.append({'item': _tr('高风险项逐项确认缓解措施和应急预案，季度复评'), 'owner': _tr('管理者代表'), 'days': 90})
    if not acts:
        acts.append({'item': _tr('保持现有质量管理体系运行，下次评审关注持续改进项目'), 'owner': _tr('管理者代表'), 'days': 180})
    lines.append(_tr('结论：质量管理体系总体适宜、充分、有效；以下事项需改进：'))
    lines += [_tr('{i}. {item}（{owner}，{days} 天）', i=i, item=a['item'], owner=a['owner'], days=a['days']) for i, a in enumerate(acts, 1)]
    t = _llm(_tr('根据管理评审输入起草评审结论和决议（体系的适宜性、充分性、有效性；改进机会；资源需求），列出行动项，不超过 400 字：'), {'inputs': ins})
    return (t, acts, 'ai') if t else ('\n'.join(lines), acts, 'rule')


# ───────────────────────── 风险 ─────────────────────────
MITIGATION = {'supply': '建立第二供方 / 安全库存；关键物料周度交付评审；签订供货保障协议', 'equipment': '关键设备备件储备、预防性维护计划、替代设备 / 委外预案',
              'people': '关键岗位多能工培养（每岗至少 2 人持证）、岗位资质矩阵月度复核', 'compliance': '法规清单定期更新，供方材料符合性报告到期前 60 天提醒',
              'quality': '控制计划加严、首件 / 巡检频次提高，SPC 监控关键特性', 'it': '数据每日备份并做恢复演练，关键系统断网应急流程',
              'env': '环境因素识别与监测，应急物资和演练', 'finance': '关键客户信用评估，质量成本月度分析'}


def risk_text(c, r):
    rule = {'title': r.get('title'), 'mitigation': _tr(MITIGATION.get(r.get('category') or 'quality', MITIGATION['quality']))}
    t = _llm(_tr('为这条风险写一句完整的风险描述（原因 → 事件 → 后果）和 3 条缓解措施，输出 JSON {"title": 描述, "mitigation": 措施（换行分隔）}：'),
             {'title': r.get('title'), 'category': r.get('category'), 'likelihood': r.get('likelihood'), 'impact': r.get('impact')})
    j = _json(t)
    if isinstance(j, dict) and j.get('mitigation'):
        return {'title': str(j.get('title') or r.get('title')), 'mitigation': str(j['mitigation'])}, 'ai'
    return rule, 'rule'


# ───────────────────────── 抽样推荐 / 满意度 ─────────────────────────
def sampling_explain(rec):
    t = _llm(_tr('根据来料历史给出抽样方案建议（GB/T 2828.1），说明理由和转移规则，不超过 150 字：'), rec)
    return (t, 'ai') if t else (rec['recommend']['why'], 'rule')


def survey_summary(c, s, complaints):
    parts = [(_tr('产品质量'), s.get('quality')), (_tr('交付及时'), s.get('delivery')), (_tr('服务响应'), s.get('service'))]
    low = [k for k, v in parts if v is not None and v < 80]
    rule = _tr('综合 {o} 分。', o=s.get('overall') if s.get('overall') is not None else '—') + (_tr('低于 80 分的项：{v}，需制定改进措施。', v=_tr('、').join(low)) if low else _tr('各项均不低于 80 分。')) \
        + _tr('期间客诉 {n} 次。', n=complaints) + ((_tr('客户意见：') + s['comments']) if s.get('comments') else '')
    t = _llm(_tr('总结这份客户满意度调研：得分、薄弱项、和期间客诉的关系、改进建议，不超过 150 字：'), {**{k: s.get(k) for k in ('quality', 'delivery', 'service', 'overall', 'comments')},
                                                                         'complaints': complaints})
    return (t, 'ai') if t else (rule, 'rule')
