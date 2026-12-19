"""设计 BOM（EBOM）与物料版本：发布前检查（子件已发布版本、优选等级、图纸生效、ECN、物质合规、层数 / 循环）、发布（同产品旧版本作废）、
转制造 BOM（mdm 的 mbom 草稿，记录来源 EBOM）、新建版本、与上一版本比较、从现有 BOM 带出；物料版本发布（旧版本作废、回写物料当前版本）。"""
from fastapi import HTTPException

from .. import db
from ..crud import action
from ..i18n import _tr
from ..schema import TABLES
from . import common as K
from .common import on_save


def _released_version(c, mid):
    t = TABLES['plm_mat_version']
    r = db.rows(c, 'plm_mat_version', t.c.material == mid, t.c.status == 'released', order=t.c.id.desc(), limit=1)
    return r[0] if r else None


def _doc_ok(c, doc_id):
    d = db.get(c, 'ctrl_doc', doc_id) if doc_id else None
    return (not d) or d.get('status') == 'effective'


def _ecn_problem(c, ecn_id, need_ecn):
    if not ecn_id:
        return _tr('已有发布版本，新版本要关联 ECN') if need_ecn else None
    e = db.get(c, 'ecn', ecn_id)
    if not e:
        return _tr('ECN 不存在')
    if K.p(c, 'plm_chg_ecn_effective') == '1' and e['status'] != 'effective':
        return _tr('ECN {c} 还没生效（{s}）', c=e['code'], s=e['status'])
    return None


# ───────────────────────── 物料版本 ─────────────────────────
@on_save('plm_mat_version')
def _mv_saved(c, rid, user, op):
    v = db.get(c, 'plm_mat_version', rid)
    t = TABLES['plm_mat_version']
    dup = db.rows(c, 'plm_mat_version', t.c.material == v['material'], t.c.version == v['version'], t.c.id != rid, limit=1)
    K.need(not dup, _tr('这个物料已经有版本 {v} 了', v=v['version']), 409)
    if op == 'create' and not v['prev']:
        prev = _released_version(c, v['material'])
        if prev:
            db.update(c, 'plm_mat_version', rid, {'prev': prev['id']}, raw=True)


@action('plm_mat_version', 'release')
def _mv_release(c, v, body, user):
    m = db.get(c, 'material', v['material'])
    probs = []
    if K.p(c, 'plm_mat_need_category') == '1' and not m.get('category'):
        probs.append(_tr('物料还没有分类'))
    if K.p(c, 'plm_mat_need_drawing') == '1' and not v['drawing']:
        probs.append(_tr('没有关联图纸'))
    if v['drawing'] and K.p(c, 'plm_doc_need_effective') == '1' and not _doc_ok(c, v['drawing']):
        probs.append(_tr('图纸不是生效的受控文件'))
    prev = _released_version(c, v['material'])
    e = _ecn_problem(c, v['ecn'], bool(prev) and K.p(c, 'plm_chg_need_ecn') == '1')
    if e:
        probs.append(e)
    if probs:
        raise HTTPException(409, _tr('不能发布：') + _tr('；').join(probs))
    if prev and prev['id'] != v['id']:
        db.update(c, 'plm_mat_version', prev['id'], {'status': 'obsolete'}, raw=True)
    db.update(c, 'plm_mat_version', v['id'], {'status': 'released', 'released_by': K.who(user), 'released_at': K.today(), 'effective': v['effective'] or K.today(),
                                              'prev': v['prev'] or (prev or {}).get('id')}, raw=True)
    db.update(c, 'material', v['material'], {'plm_rev': v['version']}, raw=True)
    return {'msg': _tr('物料 {m} 版本 {v} 已发布', m=m['code'], v=v['version']) + (_tr('，旧版本 {o} 作废', o=prev['version']) if prev else '')}


@action('plm_mat_version', 'obsolete')
def _mv_obsolete(c, v, body, user):
    db.update(c, 'plm_mat_version', v['id'], {'status': 'obsolete'}, raw=True)
    if v['status'] == 'released':
        db.update(c, 'material', v['material'], {'plm_rev': None}, raw=True)
    return {'msg': _tr('已作废')}


# ───────────────────────── 设计 BOM ─────────────────────────
def _count(c, eid):
    db.update(c, 'plm_ebom', eid, {'lines_n': len(K.lines(c, 'plm_ebom_line', 'ebom', eid))}, raw=True)


@on_save('plm_ebom')
def _ebom_saved(c, rid, user, op):
    b = db.get(c, 'plm_ebom', rid)
    t = TABLES['plm_ebom']
    dup = db.rows(c, 'plm_ebom', t.c.product == b['product'], t.c.version == b['version'], t.c.id != rid, limit=1)
    K.need(not dup, _tr('这个产品已经有设计 BOM 版本 {v} 了', v=b['version']), 409)
    if op == 'create' and not b['prev']:
        old = db.rows(c, 'plm_ebom', t.c.product == b['product'], t.c.status == 'released', t.c.id != rid, order=t.c.id.desc(), limit=1)
        if old:
            db.update(c, 'plm_ebom', rid, {'prev': old[0]['id']}, raw=True)


@on_save('plm_ebom_line')
def _ebl_saved(c, rid, user, op):
    ln = db.get(c, 'plm_ebom_line', rid)
    b = db.get(c, 'plm_ebom', ln['ebom'])
    K.need(b['status'] in ('draft', 'review'), _tr('设计 BOM 已{s}，不能再改明细（新建版本）', s=b['status']), 409)
    K.need(ln['component'] != b['product'], _tr('子件不能是产品自己'))
    K.need((ln['qty'] or 0) > 0, _tr('用量要大于 0'))
    if not ln['unit']:
        db.update(c, 'plm_ebom_line', rid, {'unit': (db.get(c, 'material', ln['component']) or {}).get('unit')}, raw=True)
    if not ln['seq']:
        db.update(c, 'plm_ebom_line', rid, {'seq': len(K.lines(c, 'plm_ebom_line', 'ebom', b['id'])) * 10}, raw=True)
    _count(c, b['id'])


def check(c, b):
    """发布前检查：[(级别 block / warn, 说明)]。"""
    out = []
    ls = K.lines(c, 'plm_ebom_line', 'ebom', b['id'])
    if not ls:
        return [('block', _tr('还没有明细'))]
    bad_grade = {x.strip().upper() for x in K.p(c, 'plm_mat_block_grade').split(',') if x.strip()}
    need_rel = K.p(c, 'plm_bom_need_released') == '1'
    vt = TABLES['plm_mat_version']
    for ln in ls:
        m = db.get(c, 'material', ln['component']) or {}
        lab = K.mat_label(c, ln['component'])
        if bad_grade and (m.get('pref_grade') or '').upper() in bad_grade:
            out.append(('block', _tr('{m}：优选等级 {g}（{r}）', m=lab, g=m.get('pref_grade'), r=m.get('ban_reason') or _tr('禁用'))))
        if m.get('lifecycle') == 'obsolete':
            out.append(('block', _tr('{m}：物料已停产', m=lab)))
        elif m.get('lifecycle') == 'phase_out':
            out.append(('warn', _tr('{m}：物料逐步停产中', m=lab)))
        if need_rel and db.rows(c, 'plm_mat_version', vt.c.material == ln['component'], limit=1) and not _released_version(c, ln['component']):
            out.append(('block', _tr('{m}：没有已发布的物料版本', m=lab)))
        if ln['drawing'] and K.p(c, 'plm_doc_need_effective') == '1' and not _doc_ok(c, ln['drawing']):
            out.append(('block', _tr('{m}：子件图纸不是生效的受控文件', m=lab)))
    if b['drawing'] and K.p(c, 'plm_doc_need_effective') == '1' and not _doc_ok(c, b['drawing']):
        out.append(('block', _tr('产品图纸不是生效的受控文件')))
    if b['prev'] and K.p(c, 'plm_chg_need_ecn') == '1':
        mv = db.get(c, 'plm_mat_version', b['mat_version']) if b['mat_version'] else None
        if not (mv and mv['ecn']):
            out.append(('block', _tr('已有发布版本：新版本要关联带 ECN 的物料版本')))
    mode = K.p(c, 'plm_bom_compliance')
    if mode != 'off':
        from .comply import check_parts
        res = check_parts(c, [ln['component'] for ln in ls])
        for v in res['violations'][:10]:
            out.append(('block' if mode == 'block' else 'warn', _tr('{m}：{s} {p:g} ppm 超过 {lim:g}（{r}）', m=v['material_label'], s=v['substance'], p=v['ppm'], lim=v['limit'], r=v['reg'])))
        if res['missing'] and mode == 'block':
            out.append(('warn', _tr('{n} 个子件没有材料成分申报', n=len(res['missing']))))
    return out


@action('plm_ebom', 'check')
def _check(c, b, body, user):
    res = check(c, b)
    txt = '\n'.join(('✗ ' if a == 'block' else '! ') + m for a, m in res) or _tr('检查通过，可以发布')
    db.update(c, 'plm_ebom', b['id'], {'check_note': txt[:4000]}, raw=True)
    return {'msg': _tr('{n} 项不能发布、{w} 项提醒', n=sum(1 for a, _ in res if a == 'block'), w=sum(1 for a, _ in res if a == 'warn')) if res else _tr('检查通过'), 'text': txt}


@action('plm_ebom', 'release')
def _release(c, b, body, user):
    res = check(c, b)
    blocks = [m for a, m in res if a == 'block']
    if blocks:
        db.update(c, 'plm_ebom', b['id'], {'check_note': '\n'.join('✗ ' + m for m in blocks)[:4000]}, raw=True)
        raise HTTPException(409, _tr('不能发布：') + _tr('；').join(blocks[:5]))
    t = TABLES['plm_ebom']
    old = db.rows(c, 'plm_ebom', t.c.product == b['product'], t.c.status == 'released', t.c.id != b['id'])
    for o in old:
        db.update(c, 'plm_ebom', o['id'], {'status': 'obsolete'}, raw=True)
    db.update(c, 'plm_ebom', b['id'], {'status': 'released', 'released_at': K.today(), 'released_by': K.who(user),
                                       'check_note': '\n'.join('! ' + m for a, m in res) or _tr('检查通过')}, raw=True)
    K.notify(c, _tr('设计 BOM 已发布：{c} {m} {v}', c=b['code'], m=K.mat_label(c, b['product']), v=b['version']), _tr('工艺可以转制造 BOM'), role='engineer', link='/e/plm_ebom')
    return {'msg': _tr('已发布') + (_tr('（{n} 项提醒）', n=len(res)) if res else '') + (_tr('，旧版本作废 {n} 个', n=len(old)) if old else '')}


@action('plm_ebom', 'to_mbom')
def _to_mbom(c, b, body, user):
    from ..mdm.material import _next_version
    ls = K.lines(c, 'plm_ebom_line', 'ebom', b['id'])
    v = _next_version(c, b['product'], 'prod')
    mid = db.insert(c, 'mbom', {'product': b['product'], 'base_qty': b['base_qty'] or 1, 'version': v, 'vstatus': 'draft', 'usage': 'prod', 'ebom': f"{b['code']} {b['version']}",
                                'btype': 'std', 'md_status': 'draft', 'md_source': 'plm', 'md_version': 1})
    for i, ln in enumerate(ls):
        db.insert(c, 'mbom_line', {'mbom': mid, 'seq': ln['seq'] or (i + 1) * 10, 'component': ln['component'], 'qty': ln['qty'], 'per_qty': 1, 'unit': ln['unit'], 'loss_pct': 0,
                                   'supply': 'phantom' if ln['phantom'] else 'pick', 'phantom': bool(ln['phantom'])}, raw=True)
    db.update(c, 'mbom', mid, {'lines_n': len(ls)}, raw=True)
    db.update(c, 'plm_ebom', b['id'], {'mbom': mid}, raw=True)
    return {'msg': _tr('已生成制造 BOM {c} {v}（草稿，工艺补损耗 / 供料方式 / 工序后生效）', c=K.code_of(c, 'mbom', mid), v=v), 'id': mid}


def _next_letter(v):
    v = (v or 'A').strip()
    if len(v) == 1 and v.isalpha():
        return chr(ord(v.upper()) + 1) if v.upper() != 'Z' else 'AA'
    if v[1:].isdigit() and v[:1].isalpha():
        return v[0] + str(int(v[1:]) + 1)
    return v + '.1'


@action('plm_ebom', 'new_version')
def _new_version(c, b, body, user):
    t = TABLES['plm_ebom']
    v = (body.get('version') or '').strip() or _next_letter(b['version'])
    while db.rows(c, 'plm_ebom', t.c.product == b['product'], t.c.version == v, limit=1):
        v = _next_letter(v)
    nid = db.insert(c, 'plm_ebom', {'product': b['product'], 'version': v, 'base_qty': b['base_qty'], 'drawing': b['drawing'], 'project': b['project'], 'status': 'draft',
                                    'prev': b['id'], 'remark': b['remark']})
    for ln in K.lines(c, 'plm_ebom_line', 'ebom', b['id']):
        db.insert(c, 'plm_ebom_line', {k: ln[k] for k in ('seq', 'component', 'qty', 'unit', 'position', 'drawing', 'special', 'phantom', 'remark')} | {'ebom': nid}, raw=True)
    _count(c, nid)
    return {'msg': _tr('已建版本 {v}（草稿）', v=v), 'id': nid}


def compare(c, a_id, b_id):
    """两个 EBOM 版本的差异：[{kind: add / del / chg, material, old, new}]。"""
    def idx(eid):
        return {ln['component']: ln for ln in K.lines(c, 'plm_ebom_line', 'ebom', eid)}
    A, B = idx(a_id), idx(b_id)
    out = []
    for m in sorted(set(A) | set(B)):
        x, y = A.get(m), B.get(m)
        if x and not y:
            out.append({'kind': 'del', 'material': m, 'label': K.mat_label(c, m), 'old': x['qty'], 'new': None})
        elif y and not x:
            out.append({'kind': 'add', 'material': m, 'label': K.mat_label(c, m), 'old': None, 'new': y['qty']})
        elif abs((x['qty'] or 0) - (y['qty'] or 0)) > 1e-9 or (x['special'] or 'none') != (y['special'] or 'none'):
            out.append({'kind': 'chg', 'material': m, 'label': K.mat_label(c, m), 'old': x['qty'], 'new': y['qty'], 'special': [x['special'], y['special']]})
    return out


@action('plm_ebom', 'compare')
def _compare(c, b, body, user):
    K.need(b['prev'], _tr('没有上一版本'))
    d = compare(c, b['prev'], b['id'])
    if not d:
        return {'msg': _tr('和上一版本没有差异'), 'rows': []}
    lab = {'add': _tr('新增'), 'del': _tr('删除'), 'chg': _tr('变化')}
    txt = '\n'.join(_tr('{k} {m}：{a} → {b}', k=lab[x['kind']], m=x['label'], a='' if x['old'] is None else format(x['old'], 'g'),
                        b='' if x['new'] is None else format(x['new'], 'g')) for x in d)
    return {'msg': _tr('{n} 处差异', n=len(d)), 'text': txt, 'rows': d}


@action('plm_ebom', 'from_bom')
def _from_bom(c, b, body, user):
    ch = K.bom_children(c, b['product'])
    K.need(ch, _tr('这个产品还没有 BOM'), 409)
    lt = TABLES['plm_ebom_line']
    c.execute(lt.delete().where(lt.c.ebom == b['id']))
    for i, (m, q) in enumerate(ch):
        db.insert(c, 'plm_ebom_line', {'ebom': b['id'], 'seq': (i + 1) * 10, 'component': m, 'qty': q * (b['base_qty'] or 1), 'unit': (db.get(c, 'material', m) or {}).get('unit'),
                                       'special': 'none'}, raw=True)
    _count(c, b['id'])
    return {'msg': _tr('已带出 {n} 行', n=len(ch))}


@action('plm_ebom', 'obsolete')
def _obsolete(c, b, body, user):
    db.update(c, 'plm_ebom', b['id'], {'status': 'obsolete', 'remark': ((b['remark'] or '') + (_tr('\n作废：{r}', r=body['reason']) if body.get('reason') else '')).strip()}, raw=True)
    return {'msg': _tr('已作废')}
