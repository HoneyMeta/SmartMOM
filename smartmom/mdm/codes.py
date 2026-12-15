"""业务代码与客商：停机原因代码树（同步 MES = 从暂停 / 停机记录收集还没编码的原因；AI 归类 = 关键词规则 + 大模型）、文档类型（受控文件带出
类型 / 密级、审批时编制人和批准人不能是同一人、作废后按保留期算保留至）、变更类型（扩展 4M 变更类型：默认生效方式）、客户 / 供应商分类树、
客商统一（同一家公司既是客户又是供应商：按税号 / 名称识别，提示或自动关联对应客商）、"同步补录"（集成中心作业）。

  GET  /api/mdm/downtime/classify?text=      停机说明 → 最可能的停机原因（规则版；配了大模型时由大模型在候选里挑）
  POST /api/mdm/tool/downtime_reason/sync_mes   同步 MES
"""
from ..i18n import _tr
import hashlib
import re
from collections import Counter
from datetime import timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException

from .. import db, perms
from ..crud import action, label_of
from ..schema import TABLES
from .common import quiet, acted, count, counter, need, notify, now, saved, tick, today, tool, tree_saved

router = APIRouter()
SPLIT = re.compile(r'[,\uff0c;\uff1b\u3001\s]+')

# ───────────────────────── 停机原因 ─────────────────────────
tree_saved('downtime_reason')
PAUSE_TO_LOSS = {'plan_change': 'setup', 'plan_maint': 'plan', 'wait_mat': 'material', 'people': 'people', 'abn_eq': 'breakdown', 'abn_q': 'quality'}


def _norm(s):
    return re.sub(r'\s+', '', str(s or '')).lower()


def classify(c, text, category=None) -> dict | None:
    """按关键词 / 名称 / 示例匹配停机原因（末级优先）；暂停类别能对上损失类型的加分。配了大模型时在前 5 个候选里让大模型挑。"""
    t = _norm(text)
    if not t and not category:
        return None
    cands = []
    for r in db.rows(c, 'downtime_reason'):
        if r.get('md_status') in ('frozen', 'archived'):
            continue
        score = 0.0
        for kw in [r['name'], r.get('example') or ''] + SPLIT.split(r.get('keywords') or ''):
            k = _norm(kw)
            if k and k in t:
                score += 1 + len(k) / 10 + (0.5 if k == _norm(r['name']) else 0)
        if category and PAUSE_TO_LOSS.get(category) == r.get('loss'):
            score += 0.8
        if score > 0:
            cands.append((score, r))
    if not cands:
        return None
    cands.sort(key=lambda x: (-x[0], -(x[1].get('level') or 1)))
    best = cands[0][1]
    by = 'rule'
    if len(cands) > 1 and text:
        try:
            from ..services.ai import chat_once, llm_available
            if llm_available():
                opts = '\n'.join(f"{r['code']} {r['name']} ({r.get('example') or ''})" for _, r in cands[:5])
                ans = chat_once(_tr('下面是一条设备停机说明，请只回答最合适的停机原因编码，不要解释。\n停机说明：{t}\n候选：\n{o}', t=text, o=opts)) or ''
                hit = next((r for _, r in cands[:5] if r['code'] in ans), None)
                if hit:
                    best, by = hit, 'ai'
        except Exception:      # noqa: BLE001
            pass
    return {'id': best['id'], 'code': best['code'], 'name': best['name'], 'oee': best.get('oee'), 'loss': best.get('loss'), 'score': round(cands[0][0], 2), 'by': by}


@router.get('/api/mdm/downtime/classify')
def api_classify(text: str = '', category: str = '', user=Depends(perms.require('mdm.downtime_reason.read'))):
    with db.engine.connect() as c:
        return {'match': classify(c, text, category or None)}


@saved('op_pause')
def _pause_saved(c, rid, user, op):
    p = db.get(c, 'op_pause', rid)
    if not p.get('reason_code'):
        m = classify(c, p.get('reason'), p.get('category'))
        if m:
            quiet(c, 'op_pause', rid, {'reason_code': m['id']})


@action('op_pause', 'classify')
def _pause_classify(c, p, body, user):
    m = classify(c, p.get('reason'), p.get('category'))
    need(m, _tr('没找到匹配的停机原因：请先在"停机原因"里维护关键词'))
    db.update(c, 'op_pause', p['id'], {'reason_code': m['id']}, raw=True)
    return {'msg': _tr('归类为 {v}（{by}）', v=f"{m['code']} {m['name']}", by=_tr('大模型') if m['by'] == 'ai' else _tr('规则'))}


def sync_mes(c, days=90) -> dict:
    """同步 MES：近 N 天暂停记录 / 设备状态里的停机说明，能归到已有原因的统计次数，归不了的按出现次数建草稿原因（来源 MES）。"""
    t0 = now() - timedelta(days=days)
    texts = Counter()
    pt = TABLES['op_pause']
    for r in c.execute(sa.select(pt.c.reason, pt.c.category).where(pt.c.start >= t0)).all():
        if r.reason:
            texts[(r.reason.strip()[:60], r.category)] += 1
    et = TABLES['equip_state']
    for r in c.execute(sa.select(et.c.reason, sa.func.count()).where((et.c.start >= t0) & et.c.reason.isnot(None) & (et.c.state == 'down')).group_by(et.c.reason)).all():
        if r[0]:
            texts[(str(r[0]).strip()[:60], None)] += r[1]
    hits, made = Counter(), 0
    for (txt, cat), n in texts.items():
        m = classify(c, txt, cat)
        if m:
            hits[m['id']] += n
            continue
        code = 'MES-' + hashlib.md5(txt.encode('utf-8')).hexdigest()[:6].upper()
        if not db.get(c, 'downtime_reason', code=code):
            db.insert(c, 'downtime_reason', {'code': code, 'name': txt, 'example': txt, 'oee': 'avail', 'loss': PAUSE_TO_LOSS.get(cat) or 'breakdown', 'keywords': txt,
                                             'md_status': 'draft', 'md_source': 'mes', 'md_version': 1}, raw=True)
            made += 1
    for r in db.rows(c, 'downtime_reason'):
        if (r.get('hits') or 0) != hits.get(r['id'], 0):
            db.update(c, 'downtime_reason', r['id'], {'hits': hits.get(r['id'], 0)}, raw=True)
    return {'texts': len(texts), 'matched': sum(1 for k in texts if classify(c, k[0], k[1])), 'created': made}


@tool('downtime_reason', 'sync_mes', '同步 MES')
def _sync_tool(body, user):
    with db.engine.begin() as c:
        r = sync_mes(c)
    return {'msg': _tr('收集到 {a} 种停机说明：{b} 种归到已有原因，新建草稿 {n} 个', a=r['texts'], b=r['matched'], n=r['created']), **r}


# ───────────────────────── 文档类型 ─────────────────────────
@saved('ctrl_doc')
def _doc_saved(c, rid, user, op):
    d = db.get(c, 'ctrl_doc', rid)
    if not d.get('doc_type'):
        return
    t = db.get(c, 'doc_type', d['doc_type'])
    need(t, _tr('文档类型不存在'))
    need(t.get('md_status') not in ('frozen', 'archived'), _tr('文档类型 {v} 已冻结', v=t['code']))
    vals = {}
    from ..schema import BY_NAME
    dt_enum = next(f.enum for f in BY_NAME['ctrl_doc'].fields if f.name == 'dtype')
    if t.get('ctrl_dtype') in dt_enum and d.get('dtype') != t['ctrl_dtype']:
        vals['dtype'] = t['ctrl_dtype']
    if not d.get('secrecy'):
        vals['secrecy'] = t.get('secrecy')
    if vals:
        quiet(c, 'ctrl_doc', rid, vals)


@acted('ctrl_doc_rev', 'approve')
def _rev_approved(c, row, body, user, res):
    """文档类型要求审批时：批准人不能是编制人（两人原则）。"""
    r = db.get(c, 'ctrl_doc_rev', row['id'])
    d = db.get(c, 'ctrl_doc', r['doc'])
    t = db.get(c, 'doc_type', d['doc_type']) if d.get('doc_type') else None
    if t and t.get('need_approval') and r.get('author') and r.get('approved_by') and r['author'] == r['approved_by']:
        raise HTTPException(400, _tr('文档类型 {v} 需审批：批准人不能是编制人', v=t['name']))


@acted('ctrl_doc_rev', 'obsolete')
def _rev_obsolete(c, row, body, user, res):
    r = db.get(c, 'ctrl_doc_rev', row['id'])
    d = db.get(c, 'ctrl_doc', r['doc'])
    t = db.get(c, 'doc_type', d['doc_type']) if d.get('doc_type') else None
    if t and t.get('retention_years'):
        base = (r.get('obsolete_at') or now()).date()
        db.update(c, 'ctrl_doc', d['id'], {'keep_until': base.replace(year=base.year + int(t['retention_years']))}, raw=True)


# ───────────────────────── 变更类型 ─────────────────────────
@saved('change_type_4m')
def _ctype_saved(c, rid, user, op):
    r = db.get(c, 'change_type_4m', rid)
    if not r.get('name'):
        quiet(c, 'change_type_4m', rid, {'name': r.get('subclass')})
    if r.get('flow'):
        from ..schema_impl import T
        ft = T['approval_flow']
        need(c.execute(sa.select(ft.c.id).where(ft.c.code == r['flow'])).first(), _tr('没有这个审批流程：{v}', v=r['flow']))


@acted('change_4m', 'approve')
def _c4_effect(c, row, body, user, res):
    """4M 变更批准后：变更类型的默认生效方式 = 批准即生效 → 没填生效日期的填今天。"""
    r = db.get(c, 'change_4m', row['id'])
    t = db.get(c, 'change_type_4m', r['ctype']) if r.get('ctype') else None
    if t and (t.get('effect') or 'immediate') == 'immediate' and not r.get('effective'):
        db.update(c, 'change_4m', r['id'], {'effective': today()}, raw=True)


# ───────────────────────── 客户 / 供应商分类 ─────────────────────────
tree_saved('partner_category', leaf_field='is_leaf')


@saved('partner_category')
def _pcat_saved(c, rid, user, op):
    r = db.get(c, 'partner_category', rid)
    if r.get('parent'):
        p = db.get(c, 'partner_category', r['parent'])
        need(p and p['kind'] == r['kind'], _tr('上级分类要是同一类（客户 / 供应商）'))
    ent = 'customer' if r['kind'] == 'customer' else 'supplier'
    quiet(c, 'partner_category', rid, {'items_n': count(c, ent, TABLES[ent].c.category_ref == rid)})


counter('partner_category', 'items_n', 'customer', 'category_ref')
counter('partner_category', 'items_n', 'supplier', 'category_ref')


def _norm_name(s):
    from .govern import norm
    return norm(s)


def counterpart(c, ent, r):
    other = 'supplier' if ent == 'customer' else 'customer'
    from . import settings
    mode = settings.get(c, 'partner.match')
    if r.get('tax_no'):
        hit = db.get(c, other, tax_no=r['tax_no'])
        if hit:
            return hit
    if mode != 'tax' and r.get('name'):
        key = _norm_name(r['name'])
        for x in db.rows(c, other):
            if key and _norm_name(x['name']) == key:
                return x
    return None


def _partner_saved(ent):
    def fn(c, rid, user, op):
        from . import settings
        r = db.get(c, ent, rid)
        if r.get('category_ref'):
            cat = db.get(c, 'partner_category', r['category_ref'])
            need(cat and cat['kind'] == ent, _tr('分类要选{v}分类', v=_tr('客户') if ent == 'customer' else _tr('供应商')))
        mode = settings.get(c, 'partner.unify', ent)
        if mode == 'off' or r.get('counterpart'):
            return
        hit = counterpart(c, ent, r)
        if not hit:
            return
        other = 'supplier' if ent == 'customer' else 'customer'
        if mode == 'link':
            quiet(c, ent, rid, {'counterpart': hit['id']})
            if not hit.get('counterpart'):
                quiet(c, other, hit['id'], {'counterpart': rid})
            return
        tt = TABLES['mdm_task']
        if not db.rows(c, 'mdm_task', (tt.c.ttype == 'partner') & (tt.c.entity == ent) & (tt.c.record_id == rid) & (tt.c.status.in_(('todo', 'doing')))):
            lab = (_tr('客户') if ent == 'customer' else _tr('供应商'))
            db.insert(c, 'mdm_task', {'ttype': 'partner', 'entity': ent, 'record_id': rid, 'target': f"{lab} {label_of(r)} ↔ {label_of(hit)}"[:190], 'priority': 'low',
                                      'status': 'todo', 'link': f'/e/{ent}?id={rid}', 'due': now() + timedelta(hours=settings.number(c, 'govern.task_sla_h', default=48)),
                                      'note': _tr('疑似同一家公司：请确认后在"对应客商"里关联')})
            notify(c, _tr('客商统一：{a} 和 {b} 疑似同一家公司', a=label_of(r), b=label_of(hit)), role='manager', link='/e/mdm_task?f_ttype=partner')
    return fn


saved('customer')(_partner_saved('customer'))
saved('supplier')(_partner_saved('supplier'))

for _e in ('customer', 'supplier', 'cost_center'):
    def _mk(e):
        def fn(body, user):
            from . import dist
            return dist.sync_from_erp(e, user)
        return fn
    tool(_e, 'sync_erp', '同步补录（从 ERP）' if _e != 'cost_center' else '从 ERP 同步')(_mk(_e))


@tick(86400, 'mdm_dt_hits')
def _dt_tick():
    with db.engine.begin() as c:
        if db.rows(c, 'downtime_reason', limit=1):
            sync_mes(c, days=30)
