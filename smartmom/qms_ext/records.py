"""分层审核、4M 变更的状态动作（实体在 schema_quality.py；提交 / 实施之后的联动在 process.py，SCAR 的动作在 improve.py）。"""
from ..i18n import _tr
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..db import clock


@action('lpa_audit', 'finish')
def _lpa_finish(c, a, body, user):
    items = a['items'] or []
    ng = [i for i in items if isinstance(i, dict) and i.get('ok') is False]
    db.update(c, 'lpa_audit', a['id'], {'n_items': len(items), 'n_ng': len(ng), 'result': 'ng' if ng else 'ok', 'status': 'done',
                                        'audit_date': a['audit_date'] or clock.now().date(), 'auditor': a['auditor'] or user.get('name') or user['username']}, raw=True)
    return {'msg': _tr('审核完成：{n} 项，不符合 {k} 项', n=len(items), k=len(ng))}


def _4m(st_from, st_to, msg):
    def fn(c, r, body, user):
        if r['status'] not in st_from:
            raise HTTPException(400, _tr('当前状态不能做这一步'))
        vals = {'status': st_to}
        if st_to == 'approved':
            vals['approved_by'] = user.get('name') or user['username']
        if st_to == 'implemented' and not r['effective']:
            vals['effective'] = clock.now().date()
        db.update(c, 'change_4m', r['id'], vals, raw=True)
        out = {'msg': _tr(msg)}
        if st_to == 'implemented' and r['ppap_required']:
            out['msg'] += _tr('；这项变更需要重新提交 PPAP')
        return out
    return fn


action('change_4m', 'submit')(_4m(('draft',), 'review', '已提交评审'))
action('change_4m', 'approve')(_4m(('review',), 'approved', '已批准'))
action('change_4m', 'implement')(_4m(('approved',), 'implemented', '已实施；变更后首件请在首检放行里登记'))
action('change_4m', 'close')(_4m(('implemented',), 'closed', '已关闭'))
