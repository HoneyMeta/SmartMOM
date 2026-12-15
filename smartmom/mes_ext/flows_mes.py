"""单据转换规则（smartmom/docflow）：
  PP-WO   生产计划 → 生产工单（整单，可多次：一张计划分批下达；计划的"已下达数量"按单据关系里的工单数量汇总）
  WO-GR   生产工单 → 入库申请（整单，可多次；数量按末道工序合格数减已申请自动带出，见 floor._wms_saved）
"""
from ..i18n import _tr
from datetime import datetime

import sqlalchemy as sa

from .. import db
from .common import tick

try:
    from .. import docflow
except ImportError:          # docflow 还没合进来时：规则不登记，生产计划走直接生成
    docflow = None


L_PP_WO = '生产计划 → 生产工单'
L_WO_GR = '生产工单 → 生产入库申请'


def _due(p):
    d = p.get('due')
    return datetime(d.year, d.month, d.day, 17, 0) if d else None


def register():
    if docflow is None:
        return
    docflow.rule('PP-WO', L_PP_WO, source='production_plan', target='work_order',
                 head={'product': 'product', 'qty': lambda p: int(max(0, (p.get('qty') or 0) - (p.get('qty_wo') or 0))) or None, 'due': _due,
                       'customer': 'so_code', 'priority': ('=', 5), 'status': ('=', 'draft'), 'remark': lambda p: _tr('生产计划 {code}', code=p.get('code'))},
                 multi=True)
    docflow.rule('WO-GR', L_WO_GR, source='work_order', target='wms_request',
                 head={'work_order': '@id', 'material': 'product', 'kind': ('=', 'gr'), 'wms_status': ('=', 'draft')}, multi=True)


def push(c, code, source_id, user=None):
    """服务内部下推；docflow 不可用时返回 None（调用方自己生成）。"""
    if docflow is None or code not in getattr(docflow, 'RULES', {}):
        return None
    return docflow.push(c, code, source_id, user=user)


def sync_plan(c, plan_id):
    """生产计划的已下达数量 = 单据关系里由它生成的工单数量合计（取消的不算）。"""
    if docflow is None:
        return
    from ..schema import TABLES
    lt = TABLES.get('doc_link')
    if lt is None:
        return
    p = db.get(c, 'production_plan', plan_id)
    if not p or p['status'] in ('draft', 'closed'):
        return
    ids = [r[0] for r in c.execute(sa.select(lt.c.tgt_id).where((lt.c.rule == 'PP-WO') & (lt.c.src_id == plan_id))).all()]
    if not ids:
        return
    wos = [w for w in db.rows(c, 'work_order', TABLES['work_order'].c.id.in_(ids)) if w['status'] != 'cancelled']
    q = sum(w['qty'] or 0 for w in wos)
    codes = ','.join(w['code'] for w in wos)[:190]
    st = 'released' if q >= (p['qty'] or 0) - 1e-9 else 'partial' if q > 0 else p['status']
    if abs(q - (p['qty_wo'] or 0)) > 1e-9 or codes != (p['wo_codes'] or '') or st != p['status']:
        db.update(c, 'production_plan', plan_id, {'qty_wo': q, 'wo_codes': codes, 'status': st}, raw=True)


@tick(60, 'plan_sync')
def _sync_all():
    with db.engine.begin() as c:
        from ..schema import TABLES
        for p in db.rows(c, 'production_plan', TABLES['production_plan'].c.status.in_(('confirmed', 'partial', 'released'))):
            sync_plan(c, p['id'])
