"""单据转换规则（smartmom/docflow）：

  FR-WX   故障申报 → 维修工单（整单、一张申报一张工单；生成即把申报改成“已转维修工单”）
  WO-FR   点检 / 巡检 / 保养工单 → 故障申报（整单，可多次）
  RO-SR   维修工单 → 领用申请（整单，可多次）
  WO-SR   保养 / 点检工单 → 领用申请（整单，可多次）
  AA-FA   资产入库验收 → 资产卡片（整单，一张验收一张卡片；验收转固时生成）
  MS-WX   维护建议 → 维修工单（二期 PHM：审核通过后下推）
  MS-BY   维护建议 → 保养工单（二期 PHM）
"""
from ..i18n import _tr

from .. import db
from ..db import clock

L = {'FR-WX': '故障申报 → 维修工单', 'WO-FR': '点检 / 巡检 / 保养工单 → 故障申报', 'RO-SR': '维修工单 → 领用申请', 'WO-SR': '点检 / 保养工单 → 领用申请',
     'AA-FA': '资产入库验收 → 资产卡片', 'MS-WX': '维护建议 → 维修工单', 'MS-BY': '维护建议 → 保养工单'}


def _fault_text(fr):
    parts = []
    if fr.get('symptom'):
        with db.engine.connect() as c:
            s = db.get(c, 'fault_code', fr['symptom'])
        if s:
            parts.append(f"[{s['code']}] {s['name']}")
    parts.append(fr.get('description') or fr.get('abnormal_item') or '')
    return ' '.join(p for p in parts if p)[:190] or _tr('故障申报 {code}', code=fr.get('code'))


def _wo_text(o):
    return _tr('{code} 检查异常：{n} 项', code=o.get('code'), n=o.get('abnormal') or 0)


def register():
    from .. import docflow
    docflow.rule('FR-WX', L['FR-WX'], source='fault_report', target='repair_order',
                 head={'equipment': 'equipment', 'fault': _fault_text, 'reported_by': 'reporter', 'reported_at': lambda r: r.get('reported_at') or clock.now(),
                       'level': lambda r: 'urgent' if r.get('severity') in ('urgent', 'important') else 'normal', 'status': ('=', 'reported'),
                       'src_biz': ('=', 'fault'), 'fault_report': '@id', 'src_wo': 'wo', 'symptom': 'symptom'},
                 close=('status', 'converted', ['pending']), multi=False)
    docflow.rule('WO-FR', L['WO-FR'], source='maint_record', target='fault_report',
                 head={'source': lambda o: o.get('kind') or 'spot', 'wo': '@id', 'equipment': 'equipment', 'severity': ('=', 'normal'),
                       'reported_at': lambda o: clock.now(), 'description': _wo_text, 'status': ('=', 'pending')}, multi=True)
    docflow.rule('RO-SR', L['RO-SR'], source='repair_order', target='spare_request',
                 head={'source': ('=', 'repair'), 'repair_order': '@id', 'equipment': 'equipment', 'purpose': lambda r: (r.get('fault') or '')[:190],
                       'priority': lambda r: 'urgent' if r.get('level') == 'urgent' else 'normal', 'status': ('=', 'pending')}, multi=True)
    docflow.rule('WO-SR', L['WO-SR'], source='maint_record', target='spare_request',
                 head={'source': ('=', 'maint'), 'wo': '@id', 'equipment': 'equipment', 'purpose': lambda o: _tr('{code} 物料消耗', code=o.get('code')),
                       'status': ('=', 'pending')}, multi=True)
    docflow.rule('AA-FA', L['AA-FA'], source='asset_accept', target='fixed_asset',
                 head={'code': lambda a: a.get('asset_no') or None, 'name': 'name', 'category': 'category', 'equipment': 'equipment', 'acquire': 'acquire',
                       'source_doc': lambda a: a.get('source_doc') or a.get('code'), 'qty': 'qty', 'original': 'original', 'acq_date': lambda a: clock.now().date(),
                       'life_months': 'life_months', 'dept': 'dept', 'custodian': 'custodian', 'location': 'location', 'net': 'original', 'accum_depr': ('=', 0),
                       'status': ('=', 'in_use')}, multi=False)
