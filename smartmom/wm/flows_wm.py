"""仓储的单据转换规则（smartmom/docflow；通用单据页详情里自动出现“下推 / 选单 / 关联单据”）：

  WM-RPT-PIN   报工记录 → 生产入库单（BOTP-16，整单；明细按报工合格数带出）
  WM-REQ-PIN   生产入库申请 → 生产入库单（整单；可在单据转换规则里开“自动生单”= 申请提交即生成）
  WM-TFR       调拨申请单 → 直接调拨单（BOTP-10，按批准数量控量，反写已下推数量，全部下推后申请单关闭）
  WM-CNT-ADJ   盘点单 → 盘盈 / 盘亏单（BOTP-34，按差异数量控量，反写盘点行“已开调账”）
  WM-CADJ-ADJ  盘盈 / 盘亏单 → 库存调整单（BOTP-35，下推 / 选单共用；调整单过账 = 盘盈盘亏单调账完成，两边只能过一边）
  WM-INSP-CONV 检验记录 → 状态转换单（BOTP-20，整单；检验判定后待检库存转良品 / 不良）
  WM-MO-MI     其他出库单 → 其他入库单（BOTP-36：借出归还）
  WM-RO-MO     维修工单 → 其他出库单（BOTP-39：设备备件领用，回写维修工单的更换备件）
  WM-DLV-RET   发货单 → 销售退货（BOTP-04）、WM-RCV-SRET 采购收货 → 退供应商（BOTP-13）：别的模块没登记这两条时才登记
"""
from ..i18n import _tr

try:
    from .. import docflow
except ImportError:          # 没有单据转换模块时只是没有“下推 / 选单”
    docflow = None

L_RPT = '报工记录 → 生产入库单'
L_REQ = '生产入库申请 → 生产入库单'
L_TFR = '调拨申请单 → 直接调拨单'
L_CNT = '盘点单 → 盘盈 / 盘亏单'
L_CADJ = '盘盈 / 盘亏单 → 库存调整单'
L_INSP = '检验记录 → 状态转换单'
L_MO = '其他出库单（借出）→ 其他入库单（归还）'
L_RO = '维修工单 → 其他出库单（设备备件领用）'
L_DLV = '发货单 → 销售退货'
L_SRET = '采购收货 → 退供应商'


def register():
    if docflow is None:
        return
    R = docflow.rule
    R('WM-RPT-PIN', L_RPT, source='report', target='wm_prod_in', head={'work_order': 'work_order', 'report': '@id', 'doc_type': ('=', 'normal')}, multi=False, botp='BOTP-16')
    R('WM-REQ-PIN', L_REQ, source='wms_request', target='wm_prod_in', head={'work_order': 'work_order', 'wms_request': '@id', 'warehouse': 'warehouse',
                                                                            'doc_type': ('=', 'normal')}, multi=False)
    R('WM-TFR', L_TFR, source='wm_transfer_req', target='wm_transfer', lines=('wm_transfer_req_line', 'wm_transfer_line'), fk=('doc', 'doc'),
      head={'from_wh': 'from_wh', 'to_wh': 'to_wh', 'req': '@id', 'owner_type': 'owner_type', 'eta': 'need_date', 'doc_type': ('=', 'one')},
      line={'material': 'material', 'lot': 'lot', 'state': 'state', 'unit_cost': 'unit_cost', 'req_line': '@line_id'}, qty=('qty_approved', 'qty'), done='qty_pushed',
      close=('close_status', 'closed', ['open']), match={'from_wh': 'from_wh', 'to_wh': 'to_wh'}, botp='BOTP-10')
    R('WM-CNT-ADJ', L_CNT, source='wm_count', target='wm_count_adj', lines=('wm_count_line', 'wm_count_adj_line'), fk=('doc', 'doc'),
      head={'count': '@id', 'warehouse': 'warehouse', 'inv_org': 'inv_org'},
      line={'material': 'material', 'warehouse': 'warehouse', 'area': 'area', 'location': 'location', 'lot': 'lot', 'state': 'state', 'count_line': '@line_id',
            'book_qty': 'book_qty', 'count_qty': 'count_qty', 'unit_cost': 'unit_cost'}, qty=('diff_abs', 'qty'), done='qty_adj', botp='BOTP-34')
    R('WM-CADJ-ADJ', L_CADJ, source='wm_count_adj', target='wm_adjust', lines=('wm_count_adj_line', 'wm_adjust_line'), fk=('doc', 'doc'),
      head={'warehouse': 'warehouse', 'inv_org': 'inv_org', 'count_adj': '@id', 'doc_type': ('=', 'qty'), 'evidence': 'code',
            'reason': lambda s: _tr('盘点调账：{code}', code=s.get('code'))},
      line={'material': 'material', 'warehouse': 'warehouse', 'area': 'area', 'location': 'location', 'lot': 'lot', 'state': 'state', 'unit_cost': 'unit_cost',
            'count_adj_line': '@line_id'}, qty=('qty', 'qty'), done='qty_adj', match={'warehouse': 'warehouse'}, botp='BOTP-35')
    R('WM-INSP-CONV', L_INSP, source='insp_record', target='wm_status_conv', head={'insp_record': '@id', 'source': ('=', 'qms'), 'from_state': ('=', 'qc'),
                                                                                    'to_state': lambda s: 'good' if s.get('result') == 'OK' else 'ng'}, multi=False, botp='BOTP-20')
    R('WM-MO-MI', L_MO, source='wm_misc_out', target='wm_misc_in', lines=('wm_misc_out_line', 'wm_misc_in_line'), fk=('doc', 'doc'),
      head={'warehouse': 'warehouse', 'doc_type': ('=', 'borrow_back'), 'src_code': '@code', 'from_unit': 'to_unit', 'handover': 'receiver'},
      line={'material': 'material', 'lot': 'lot', 'location': 'location', 'state': 'state', 'unit_cost': 'unit_cost'}, qty=('qty', 'qty'), botp='BOTP-36')
    R('WM-RO-MO', L_RO, source='repair_order', target='wm_misc_out', head={'repair_order': '@id', 'equipment': 'equipment', 'doc_type': ('=', 'spare'),
                                                                           'purpose': lambda s: _tr('维修 {code}', code=s.get('code')), 'src_code': '@code'},
      multi=True, botp='BOTP-39')
    have = {(r.source, r.target) for r in docflow.RULES.values() if not r.code.startswith('WM-')}
    if ('delivery_order', 'sales_return') not in have:
        R('WM-DLV-RET', L_DLV, source='delivery_order', target='sales_return', lines=('delivery_line', 'return_line'), fk=('delivery_order', 'sales_return'),
          head={'customer': 'customer', 'sales_order': 'sales_order', 'delivery_order': '@id', 'warehouse': 'warehouse'},
          line={'delivery_line': '@line_id', 'material': 'material', 'lot': 'lot', 'price': 'price', 'tax_rate': 'tax_rate'}, qty=('qty', 'qty'), botp='BOTP-04')
    if ('purchase_receipt', 'supplier_return') not in have:
        R('WM-RCV-SRET', L_SRET, source='purchase_receipt', target='supplier_return', lines=('receipt_line', 'supplier_return_line'),
          fk=('purchase_receipt', 'supplier_return'), head={'supplier': 'supplier', 'purchase_receipt': '@id', 'purchase_order': 'purchase_order', 'warehouse': 'warehouse',
                                                             'kind': ('=', 'stock')},
          line={'receipt_line': '@line_id', 'material': 'material', 'lot': 'lot', 'price': 'price', 'tax_rate': 'tax_rate'}, qty=('qty_accepted', 'qty'), botp='BOTP-13')
