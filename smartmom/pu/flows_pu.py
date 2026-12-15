"""采购与供应商的单据转换规则（smartmom/docflow）：通用单据页详情里出现“下推 / 选单 / 关联单据”，服务里也用同一套规则（控量、反写、单据关系）。

  PU-PR-RFQ   请购单 → 询价单（请购单自己当“行”：pu_head = 本单 id；反写已询价数量）
  PU-RFQ-QT   询价单 → 供应商报价（整单：一询多答，报价单建好后带出询价明细）
  PU-RFQ-CMP  询价单 → 询比价（整单，一张询价单一张比价单）
  PU-QT-PO    供应商报价 → 采购订单（BOTP-38，反写报价行已下单数量）
  PU-QT-CT    供应商报价（中标）→ 采购合同（从定标下推，反写已转合同数量）
  PU-CT-PO    采购合同 → 采购订单（合同价，反写合同行已下单数量）
  PU-PO-ASN   采购订单 → 到货通知（BOTP-05，反写订单行已通知到货）
  PU-ASN-RCV  到货通知 → 采购收货（BOTP-06，收货单“收货送检”时反写到货明细已收货）
  PU-INV-PAY  采购发票 → 付款申请（BOTP-22，按发票明细金额控量，反写已申请付款）
"""
from datetime import timedelta

from ..i18n import _tr

try:
    from .. import docflow
except ImportError:          # docflow 合入前
    docflow = None


def _today(_s=None):
    from . import common as K
    return K.today()


def _days(n):
    return lambda _s: _today() + timedelta(days=n)


def _net(ln):
    tr = float(ln.get('tax_rate') or 13)
    return round(float(ln.get('price') or 0) / (1 + tr / 100), 4)


def _tier_incl(ln):
    if not ln.get('tier1_price'):
        return None
    return round(float(ln['tier1_price']) * (1 + float(ln.get('tax_rate') or 13) / 100), 4)


if docflow is not None:
    R = docflow.rule
    R('PU-PR-RFQ', '请购单 → 询价单', source='purchase_req', target='pu_rfq', lines=('purchase_req', 'pu_rfq_line'), fk=('pu_head', 'rfq'),
      head={'req': '@id', 'title': lambda s: _tr('询价：{c}', c=s.get('code') or ''), 'rfq_date': _today, 'deadline': _days(7), 'need_date': 'need_date',
            'method': ('=', 'invite'), 'rtype': ('=', 'material'), 'status': ('=', 'draft')},
      line={'material': 'material', 'qty': '@remain', 'need_date': lambda s: s.get('need_date') or _today() + timedelta(days=14), 'req': '@line_id'},
      qty=('qty', 'qty'), done='qty_rfq', botp='BOTP-36')
    R('PU-RFQ-QT', '询价单 → 供应商报价', source='pu_rfq', target='pu_quote',
      head={'rfq': '@id', 'quote_date': _today, 'basis': 'basis', 'status': ('=', 'draft'), 'result': ('=', 'pending'), 'lead_days': ('=', 0)}, multi=True, botp='BOTP-37')
    R('PU-RFQ-CMP', '询价单 → 询比价', source='pu_rfq', target='pu_compare', head={'rfq': '@id', 'title': 'title', 'req': 'req', 'cmp_date': _today, 'status': ('=', 'pending'),
                                                                               'method': ('=', 'weighted')}, multi=False)
    R('PU-QT-PO', '供应商报价 → 采购订单', source='pu_quote', target='purchase_order', lines=('pu_quote_line', 'po_line'), fk=('quote', 'purchase_order'),
      head={'supplier': 'supplier', 'order_date': _today, 'pu_quote': '@id', 'pay_term': 'pay_term', 'incoterm': 'incoterm', 'status': ('=', 'draft')},
      line={'material': 'material', 'qty': '@remain', 'price': 'price_net', 'tax_rate': 'tax_rate'}, qty=('qty', 'qty'), done='qty_ordered', match={'supplier': 'supplier'},
      botp='BOTP-38')
    R('PU-QT-CT', '供应商报价 → 采购合同', source='pu_quote', target='pu_contract', lines=('pu_quote_line', 'pu_contract_line'), fk=('quote', 'contract'),
      head={'supplier': 'supplier', 'name': lambda s: _tr('{c} 定标合同', c=s.get('code') or ''), 'ctype': ('=', 'order'), 'sign_date': _today, 'start': _today, 'end': _days(365),
            'rfq': 'rfq', 'quote': '@id', 'pay_term': 'pay_term', 'incoterm': 'incoterm', 'status': ('=', 'draft')},
      line={'material': 'material', 'qty': '@remain', 'price': 'price', 'tax_rate': 'tax_rate', 'tier_qty': 'tier1_qty', 'tier_price': _tier_incl, 'lead_days': 'lead_days'},
      qty=('qty', 'qty'), done='qty_contract', match={'supplier': 'supplier'}, botp='BOTP-39')
    R('PU-CT-PO', '采购合同 → 采购订单', source='pu_contract', target='purchase_order', lines=('pu_contract_line', 'po_line'), fk=('contract', 'purchase_order'),
      head={'supplier': 'supplier', 'order_date': _today, 'pu_contract': '@id', 'pay_term': 'pay_term', 'incoterm': 'incoterm', 'status': ('=', 'draft')},
      line={'material': 'material', 'qty': '@remain', 'price': _net, 'tax_rate': 'tax_rate', 'pu_cline': '@line_id'}, qty=('qty', 'qty'), done='qty_ordered',
      match={'supplier': 'supplier'}, botp='BOTP-40')
    R('PU-PO-ASN', '采购订单 → 到货通知', source='purchase_order', target='pu_asn', lines=('po_line', 'pu_asn_line'), fk=('purchase_order', 'asn'),
      head={'purchase_order': '@id', 'supplier': 'supplier', 'ship_date': _today, 'eta': lambda s: s.get('due') or _today() + timedelta(days=3), 'status': ('=', 'draft'),
            'transit': ('=', 'pending')},
      line={'po_line': '@line_id', 'material': 'material', 'qty': '@remain', 'promise_date': 'due'}, qty=('qty', 'qty'), done='qty_asn', match={'supplier': 'supplier'},
      botp='BOTP-05')
    R('PU-ASN-RCV', '到货通知 → 采购收货', source='pu_asn', target='purchase_receipt', lines=('pu_asn_line', 'receipt_line'), fk=('asn', 'purchase_receipt'),
      head={'supplier': 'supplier', 'purchase_order': 'purchase_order', 'delivery_note': 'ship_no', 'warehouse': 'warehouse', 'pu_asn': '@id', 'receive_date': _today,
            'status': ('=', 'draft')},
      line={'po_line': 'po_line', 'material': 'material', 'qty': '@remain', 'lot': 'lot', 'warehouse': 'warehouse'}, qty=('qty_net', 'qty'), done='qty_received', on='post',
      match={'supplier': 'supplier'}, botp='BOTP-06')
    R('PU-INV-PAY', '采购发票 → 付款申请', source='ap_invoice', target='pu_pay_req', lines=('ap_invoice_line', 'pu_pay_req_line'), fk=('invoice', 'pay_req'),
      head={'supplier': 'supplier', 'apply_date': _today, 'plan_date': lambda s: s.get('due_date') or _today(), 'src_type': ('=', 'invoice'), 'biz': ('=', 'goods'), 'ptype': ('=', 'normal'),
            'method': ('=', 'bank'), 'status': ('=', 'draft'), 'pay_status': ('=', 'unpaid')},
      line={'inv_line': '@line_id', 'invoice': 'invoice', 'amount': '@remain'}, qty=('total', 'amount'), done='pu_requested', match={'supplier': 'supplier'}, botp='BOTP-22')
