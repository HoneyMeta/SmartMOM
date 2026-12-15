"""质量体系的单据转换规则（smartmom/docflow）：通用单据页详情里出现"下推 / 选单 / 关联单据"。"""
from ..i18n import _tr

try:
    from .. import docflow
except ImportError:          # docflow 合入前
    docflow = None

SEV = {'critical': 'critical', 'major': 'major', 'minor': 'minor'}


# 导入本模块即登记（在模块层登记：规则名称是消息 id，界面按语言翻译）
if docflow is not None:
    r = docflow.rule
    r('QMS-NCR-CON', '不合格品 → 让步接收', source='ncr', target='concession_req',
      head={'ncr': '@id', 'material': 'material', 'qty': 'qty', 'deviation': lambda s: (s.get('root_cause') or s.get('code') or '')[:190], 'status': ('=', 'draft')})
    r('QMS-NCR-8D', '不合格品 → 8D（CAPA）', source='ncr', target='report_8d',
      head={'ncr': '@id', 'defect': 'defect', 'title': lambda s: _tr('不合格品 {code}', code=s.get('code')), 'source': ('=', 'ncr'), 'source_ref': '@code',
            'status': ('=', 'draft')})
    r('QMS-FD-8D', '不符合项 → 8D（CAPA）', source='audit_finding', target='report_8d',
      head={'title': lambda s: _tr('审核不符合项 {code}：{d}', code=s.get('code'), d=s.get('description') or '')[:190], 'source': ('=', 'audit'), 'source_ref': '@code',
            'owner': 'owner', 'status': ('=', 'draft')})
    r('QMS-8D-LL', '8D → 经验教训', source='report_8d', target='lesson_learned',
      head={'report_8d': '@id', 'source': ('=', '8d'), 'source_ref': '@code', 'failure_mode': lambda s: (s.get('title') or '')[:190], 'root_cause': 'd4', 'action': 'd5'})
    r('QMS-WC-8D', '保修 → 8D（CAPA）', source='warranty_claim', target='report_8d',
      head={'title': lambda s: _tr('保修失效：{v}（{code}）', v=s.get('failure_mode') or '', code=s.get('code'))[:190], 'source': ('=', 'warranty'), 'source_ref': '@code',
            'complaint': 'complaint', 'status': ('=', 'draft')})
    r('QMS-CM-RC', '客户投诉 → 召回事件', source='complaint', target='recall_event',
      head={'complaint': '@id', 'material': 'material', 'lots': 'lots', 'sns': 'sns', 'etype': ('=', 'complaint'),
            'title': lambda s: _tr('客诉 {code}：{v}', code=s.get('code'), v=(s.get('description') or '')[:80]), 'severity': lambda s: SEV.get(s.get('severity'), 'major'),
            'status': ('=', 'open')})
    r('QMS-TR-TP', '培训申请 → 培训计划', source='training_request', target='training_plan',
      head={'topic': 'reason', 'post': 'post', 'process': 'process', 'request': '@id', 'plan_date': 'expect', 'ttype': ('=', 'skill'), 'status': ('=', 'planned')})
    r('QMS-FMEA-ECN', 'FMEA → 变更申请（ECN）', source='pfmea', target='ecn',
      head={'title': lambda s: _tr('FMEA {code} 变更：{t}', code=s.get('code'), t=s.get('title') or '')[:190], 'product': 'product', 'ctype': ('=', 'process'),
            'reason': lambda s: _tr('FMEA {code} 需更新', code=s.get('code'))})
    r('QMS-CP-ECN', '控制计划 → 变更申请（ECN）', source='control_plan', target='ecn',
      head={'title': lambda s: _tr('控制计划 {code} 变更：{t}', code=s.get('code'), t=s.get('title') or '')[:190], 'product': 'product', 'ctype': ('=', 'cp'),
            'reason': lambda s: _tr('控制计划 {code} 需更新', code=s.get('code'))})
    r('QMS-LAB-NCR', '实验室报告 → 不合格品', source='lab_test', target='ncr',
      head={'material': 'material', 'lot': 'lot', 'qty': ('=', 1), 'station': ('=', '实验室'), 'source': ('=', 'manual'), 'disposition': ('=', 'pending'), 'status': ('=', 'open'),
            'root_cause': lambda s: _tr('实验室报告 {code} 不合格：{v}', code=s.get('code'), v=s.get('items') or '')})
