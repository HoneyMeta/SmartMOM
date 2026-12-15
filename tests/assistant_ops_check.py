"""Assistant generic tools (C1 "execute almost everything"): python tests/assistant_ops_check.py — offline, no model needed.

A read: describe_entity (fields, required, options, refs, actions, what this user may do; lookup by wording), query_records (filters by
  field with operators, option labels, references by code, sort / limit, data scope), unknown field → error that lists the fields.
B write → draft → approve: propose_create / propose_update / propose_action through the assistant's tool layer produce drafts with a
  before/after diff; approval executes with the approver's permissions; everything is audited (draft create / approve + the record change).
C batch variants: rows / records / propose_batch (one transaction; an invalid item rejects the whole batch with its index).
D guards: no permission → refused at drafting; record changed after drafting → 409 at approval; an approval flow on the entity
  (crud guard) turns the approved draft into "submitted for approval" instead of writing; a guard / uniqueness error at execution → 400,
  draft stays pending.
E the old fixed write tools (propose_repair_order …) are reachable again (they were dead code after a misplaced return).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from assistant_testlib import as_, asgi, db, finish, ok, section, switches, user  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from smartmom.schema import audit_t  # noqa: E402
from smartmom.services import ai_drafts, assistant  # noqa: E402

switches(**{'global': True})
ADMIN = as_('admin')


def tool(fn, args, who='admin'):
    as_(who)
    return assistant._call(user(who), None, fn, args, assistant.tools_for(user(who))[1], [], {})


def draft_from(evs, who='admin'):
    """The assistant turns a 'propose' event into a draft (assistant._demo_wrap does this in a chat)."""
    p = next((d for e, d in evs if e == 'propose'), None)
    if not p:
        return None
    as_(who)
    return ai_drafts.create(user(who), p['op'], p['payload'], source='assistant', summary=p.get('summary') or '')


def decide(d, who='admin', decision='approve'):
    as_(who)
    try:
        return ai_drafts.decide(d['id'], decision, None, '', user(who)), None
    except HTTPException as ex:
        return None, ex


section('A read tools')
res, _ = tool('describe_entity', {'entity': 'customer'})
d = res.get('data') or {}
f = {x['name']: x for x in d.get('fields') or []}
ok('describe_entity customer: fields with required / options / refs', f.get('code', {}).get('required') and 'options' in f.get('pay_type', {}) and f.get('credit_limit', {}).get('type') == 'float',
   str(res)[:300])
d2 = tool('describe_entity', {'entity': 'work_order'})[0].get('data') or {}
ok('describe_entity: actions + references + what I can do', any(a['key'] == 'release' for a in d2.get('actions') or []) and any(x.get('ref') == 'material' for x in d2.get('fields') or [])
   and d.get('can', {}).get('create'), (d2.get('actions'), d.get('can')))
res, _ = tool('describe_entity', {'q': '客户'})
ok('describe_entity by wording finds customer', any(h['entity'] == 'customer' for h in res.get('rows') or []) or (res.get('data') or {}).get('entity') == 'customer', str(res)[:300])
res, _ = tool('query_records', {'entity': 'customer', 'limit': 3, 'sort': 'code'})
ok('query_records: rows + total', res.get('total', 0) >= 1 and 1 <= len(res.get('rows') or []) <= 3, str(res)[:300])
with db.engine.connect() as c:
    cu = db.rows(c, 'customer', limit=1)[0]
    so = db.rows(c, 'sales_order', limit=1)
res, _ = tool('query_records', {'entity': 'customer', 'filters': {'code': cu['code']}})
ok('query_records: equality filter', res.get('total') == 1 and res['rows'][0]['id'] == cu['id'], str(res)[:300])
res, _ = tool('query_records', {'entity': 'customer', 'filters': {'code': {'like': cu['code'][:2]}, 'id': {'gte': 1}}, 'limit': 50})
ok('query_records: operators like / gte', res.get('total', 0) >= 1, str(res)[:300])
if so and so[0].get('customer'):
    with db.engine.connect() as c:
        cc = db.get(c, 'customer', so[0]['customer'])
    res, _ = tool('query_records', {'entity': 'sales_order', 'filters': {'customer': cc['code']}})
    ok('query_records: reference filter by code; refs come back as names', res.get('total', 0) >= 1 and isinstance(res['rows'][0].get('customer'), str), str(res)[:300])
res, _ = tool('query_records', {'entity': 'customer', 'filters': {'pay_type': '月结'}, 'limit': 5})
ok('query_records: option label (中文) accepted', 'error' not in res, str(res)[:200])
res, _ = tool('query_records', {'entity': 'customer', 'filters': {'no_such_field': 1}})
ok('query_records: unknown field → error listing the fields', 'error' in res and 'code' in res['error'], res)
res, _ = tool('query_records', {'entity': 'sys_user'})
ok('query_records: system tables are not exposed', 'error' in res, res)

section('B create / update / action → draft → approve')
n_audit0 = 0
with db.engine.connect() as c:
    n_audit0 = c.execute(sa.select(sa.func.count()).select_from(audit_t)).scalar()
res, evs = tool('propose_create', {'entity': 'customer', 'values': {'code': 'C-AI-1', 'name': '苏州测试客户', 'pay_type': '月结', 'phone': '0901'}, 'reason': '测试'})
ok('propose_create: ok + propose event', res.get('ok') and any(e == 'propose' for e, _ in evs), res)
dr = draft_from(evs)
ok('draft: create mode with after values (option shown as label)', dr['mode'] == 'create' and any(ch['after'] == '月结' and ch['before'] is None for ch in dr['changes']), dr['changes'])
ok('draft title names the record', 'C-AI-1' in dr['title'], dr['title'])
with db.engine.connect() as c:
    ok('nothing written before approval', db.get(c, 'customer', code='C-AI-1') is None)
out, err = decide(dr)
with db.engine.connect() as c:
    new = db.get(c, 'customer', code='C-AI-1')
ok('approved → customer created', out and out['status'] == 'approved' and new and new['pay_type'] == 'net', (out, err))
ok('receipt text', out and '已新建' in (out.get('receipt') or {}).get('text', ''), out and out.get('receipt'))
res, evs = tool('propose_update', {'entity': 'customer', 'record': 'C-AI-1', 'values': {'phone': '0902', 'pay_type': '现款'}})
dr = draft_from(evs)
ch = {c['key']: c for c in dr['changes']}
ok('update draft: before → after', ch['phone']['before'] == '0901' and ch['phone']['after'] == '0902' and ch['pay_type']['after'] == '现款', dr['changes'])
out, err = decide(dr)
with db.engine.connect() as c:
    new = db.get(c, 'customer', code='C-AI-1')
ok('approved → updated', new['phone'] == '0902' and new['pay_type'] == 'cash', new)
with db.engine.begin() as c:
    mat = db.rows(c, 'material', limit=1)[0]
    wid = db.insert(c, 'work_order', {'code': 'WO-AI-1', 'product': mat['id'], 'qty': 5, 'status': 'draft'}, raw=True)
res, evs = tool('propose_action', {'entity': 'work_order', 'record': 'WO-AI-1', 'action': 'cancel'})
ok('propose_action cancel ok', res.get('ok'), res)
dr = draft_from(evs)
ok('action draft shows the action', any(c['key'] == '__action' and c['after'] for c in dr['changes']), dr['changes'])
out, err = decide(dr)
with db.engine.connect() as c:
    st1 = db.get(c, 'work_order', wid)['status']
ok('approved → action executed (cancelled)', out and st1 == 'cancelled', (st1, err))
res, evs = tool('propose_action', {'entity': 'work_order', 'record': 'WO-AI-1', 'action': 'release'})
out, err = decide(draft_from(evs))
ok('action guard: releasing a cancelled work order is refused at approval (400)', err is not None and err.status_code == 400, (out, err))
res, _ = tool('propose_action', {'entity': 'work_order', 'record': 'WO-AI-1', 'action': 'fly'})
ok('unknown action → error listing the actions', 'error' in res and 'release' in res['error'], res)
with db.engine.connect() as c:
    kinds = [r[0] for r in c.execute(sa.select(audit_t.c.kind).where(audit_t.c.id > 0).order_by(audit_t.c.id.desc()).limit(200))]
    n_audit1 = c.execute(sa.select(sa.func.count()).select_from(audit_t)).scalar()
ok('audited: draft create / approve + record changes', 'ai_draft_create' in kinds and 'ai_draft_approve' in kinds and n_audit1 > n_audit0 + 5, kinds[:12])

section('C batch variants')
res, evs = tool('propose_create', {'entity': 'customer', 'rows': [{'code': 'C-AI-2', 'name': '批量一'}, {'code': 'C-AI-3', 'name': '批量二'}]})
dr = draft_from(evs)
ok('rows → one batch draft', dr and dr['op'] == 'entity_batch' and dr['mode'] == 'create', dr and dr['op'])
out, err = decide(dr)
with db.engine.connect() as c:
    ok('batch create approved → both created', db.get(c, 'customer', code='C-AI-2') and db.get(c, 'customer', code='C-AI-3'), err)
ok('batch receipt lists ids', out and len((out.get('receipt') or {}).get('ids') or []) == 2, out and out.get('receipt'))
res, evs = tool('propose_update', {'entity': 'customer', 'records': ['C-AI-2', 'C-AI-3'], 'values': {'remark': 'AI 批量'}})
out, err = decide(draft_from(evs))
with db.engine.connect() as c:
    ok('records → batch update applied to all', all(db.get(c, 'customer', code=k)['remark'] == 'AI 批量' for k in ('C-AI-2', 'C-AI-3')), err)
res, evs = tool('propose_batch', {'items': [{'kind': 'update', 'entity': 'customer', 'record': 'C-AI-2', 'values': {'remark': 'x'}},
                                            {'kind': 'create', 'entity': 'customer', 'values': {'name': '没有编码'}}]})
ok('invalid batch item → whole batch rejected with its index', 'error' in res and '第 2 项' in res['error'], res)
res, evs = tool('propose_create', {'entity': 'customer', 'rows': [{'code': 'C-AI-9', 'name': 'a'}, {'code': 'C-AI-9', 'name': 'b'}]})
ok('duplicate codes inside a batch rejected', 'error' in res and '重复' in res['error'], res)

section('D permissions, stale drafts, guards')
res, evs = tool('propose_create', {'entity': 'customer', 'values': {'code': 'C-OP', 'name': 'x'}}, who='operator')
ok('operator cannot draft a customer', ('refused' in res or 'error' in res) and not evs, res)
res, evs = tool('propose_update', {'entity': 'customer', 'record': 'C-AI-2', 'values': {'phone': '1'}})
dr = draft_from(evs)
with db.engine.begin() as c:
    db.update(c, 'customer', db.get(c, 'customer', code='C-AI-2')['id'], {'phone': '9'}, raw=True)
out, err = decide(dr)
ok('record changed after drafting → 409, nothing applied', err is not None and err.status_code == 409, err)
st, fl = asgi('POST', '/api/impl/flows', {'name': '新建供应商审批（测试）', 'entity': 'supplier', 'action': 'create', 'steps': [{'name': '厂长', 'type': 'role', 'approver': 'manager'}]})
ok('approval flow configured on supplier create', st == 200, (st, fl))
res, evs = tool('propose_create', {'entity': 'supplier', 'values': {'code': 'S-AI-1', 'name': '温州供应商'}})
out, err = decide(draft_from(evs))
with db.engine.connect() as c:
    ok('approval-flow guard: approved draft is submitted for approval, not written', out and '审批' in (out.get('receipt') or {}).get('text', '') and db.get(c, 'supplier', code='S-AI-1') is None,
       (out and out.get('receipt'), err))
res, evs = tool('propose_create', {'entity': 'customer', 'values': {'code': 'C-AI-DUP', 'name': 'x'}})
dr = draft_from(evs)
with db.engine.begin() as c:
    db.insert(c, 'customer', {'code': 'C-AI-DUP', 'name': 'someone else'}, raw=True)
out, err = decide(dr)
ok('uniqueness found at execution → 400, draft stays pending', err is not None and err.status_code in (400, 409), err)
with db.engine.connect() as c:
    ok('…still pending', c.execute(sa.text('SELECT status FROM approval WHERE id = :i'), {'i': dr['id']}).scalar() == 'pending')

section('E fixed write tools reachable again')
with db.engine.connect() as c:
    eq = db.rows(c, 'equipment', limit=1)[0]
res, evs = tool('propose_repair_order', {'equipment': eq['code'], 'fault': '主轴异响', 'level': 'normal'})
ok('propose_repair_order → draft event', res.get('ok') and any(e == 'propose' for e, _ in evs), res)
finish()
