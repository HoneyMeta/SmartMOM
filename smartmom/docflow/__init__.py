"""单据转换：选单 / 下推、控量、反写、全部转完自动关闭、自动生单与生单异常、行级单据关系。说明见 docs/dev/docflow.md。

各业务包在导入时登记规则：

    from smartmom import docflow
    docflow.rule('PO-RCV', '采购订单 → 收货单', source='purchase_order', target='purchase_receipt',
                 lines=('po_line', 'receipt_line'), fk=('purchase_order', 'purchase_receipt'),
                 head={'supplier': 'supplier', 'purchase_order': '@id'}, line={'po_line': '@id', 'material': 'material', 'qty': '@remain'},
                 qty=('qty', 'qty'), done='qty_received', on='create')

- 控量以单据关系（doc_link）为准：源行剩余 = 源行数量 − 这条规则已转出的数量（占用 + 已反写），超出 over（比例）就拒绝。
- 反写：目标单到了 on 指定的时点（'create' = 生成时；否则是目标单的动作名，如 'approve'）时，关系从“已占用”变成“已反写”，
  源行的 done 字段 = 已反写的数量合计。目标单 / 目标行删除时撤销占用和反写；目标行改数量时同步。
- close=(字段, 关闭值, [允许关闭的原值]) ：源单所有行都转完时把源单表头改成关闭值；撤销后退回原值。
- auto='action:<动作>'：源单做了这个动作后自动生成目标单；失败不影响源单，记一条“单据生成异常”（可重试 / 转人工 / 忽略）。
- 每条规则的启用、允许超额、自动关闭、去重、自动生单可以在“单据转换参数”（doc_rule_cfg）里按编码覆盖。
服务内部：push(c, 规则, 源单 id, lines=None, user=None) → 目标单 id；pull(c, 规则, [{id, qty}], target_id=None, user=None)。
"""
import logging
from dataclasses import dataclass, field

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..i18n import _tr

log = logging.getLogger('mes.docflow')


@dataclass
class Rule:
    code: str
    label: str
    source: str
    target: str
    lines: tuple | None = None          # (源明细实体, 目标明细实体)
    fk: tuple = ('parent', 'parent')    # 明细 → 表头的字段（源, 目标）
    head: dict = field(default_factory=dict)
    line: dict = field(default_factory=dict)
    qty: tuple | None = ('qty', 'qty')
    done: str | None = None
    on: str = 'create'
    over: float = 0.0
    close: tuple | None = None
    auto: str | None = None
    botp: str = ''
    match: dict = field(default_factory=dict)   # 选单时目标表头字段 = 源表头字段（如供应商一致）
    multi: bool = True                  # 整单（没有明细）的规则：一张源单能不能生成多张目标单


RULES: dict = {}


def rule(code, label, source, target, lines=None, fk=('parent', 'parent'), head=None, line=None, qty=('qty', 'qty'), done=None, on='create',
         over=0.0, close=None, auto=None, botp='', match=None, multi=None):
    """登记一条转换规则（同编码再登记 = 替换）。实体名在启动后校验（check()）。"""
    if isinstance(fk, str):
        fk = (fk, fk)
    r = Rule(code=code, label=label, source=source, target=target, lines=tuple(lines) if lines else None, fk=tuple(fk), head=dict(head or {}),
             line=dict(line or {}), qty=tuple(qty) if (qty and lines) else None, done=done if lines else None, on=on or 'create', over=float(over or 0),
             close=tuple(close) if close else None, auto=auto, botp=botp or '', match=dict(match or {}), multi=(multi if multi is not None else bool(lines)))
    RULES[code] = r
    return r


def check() -> list:
    """启动后：规则里的实体 / 字段都要存在。返回问题列表（也写日志），有问题的规则停用。"""
    from ..schema import BY_NAME
    bad = []
    for code, r in list(RULES.items()):
        probs = []
        for e in (r.source, r.target) + (r.lines or ()):
            if e not in BY_NAME:
                probs.append(_tr('实体 {e} 不存在', e=e))
        if not probs and r.lines:
            sl, tl = (BY_NAME[x] for x in r.lines)
            sf, tf = {f.name for f in sl.fields}, {f.name for f in tl.fields}
            if r.fk[0] not in sf or r.fk[1] not in tf:
                probs.append(_tr('明细外键 {fk} 不存在', fk='/'.join(r.fk)))
            if r.qty and (r.qty[0] not in sf or r.qty[1] not in tf):
                probs.append(_tr('数量字段 {q} 不存在', q='/'.join(r.qty)))
            if r.done and r.done not in sf:
                probs.append(_tr('反写字段 {f} 不存在', f=r.done))
        if probs:
            bad.append((code, probs))
            log.warning('docflow rule %s disabled: %s', code, probs)
            r.broken = _tr('；').join(probs)
    return bad


# ───────────────────────── 参数、取数 ─────────────────────────
def _get(code) -> Rule:
    r = RULES.get(code)
    if not r or getattr(r, 'broken', None):
        raise HTTPException(404, _tr('没有这条单据转换规则：{c}', c=code))
    return r


def cfg(c, r: Rule) -> dict:
    """规则参数：doc_rule_cfg 里有就用它，没有用规则自带的。"""
    row = db.get(c, 'doc_rule_cfg', rule=r.code) or {}
    return {'enabled': row.get('enabled', True) is not False, 'over': (row['over_pct'] / 100.0) if row.get('over_pct') is not None else r.over,
            'auto_close': row.get('auto_close', True) is not False, 'dedupe': row.get('dedupe', True) is not False, 'auto_on': row.get('auto_on', True) is not False}


def _code(row):
    return (row or {}).get('code') or ('#%s' % (row or {}).get('id', ''))


def _lines_of(c, entity, fk, parent_id):
    from ..schema import TABLES
    t = TABLES[entity]
    order = [t.c.seq, t.c.id] if 'seq' in t.c else [t.c.id]
    return [dict(x) for x in c.execute(sa.select(t).where(t.c[fk] == parent_id).order_by(*order)).mappings()]


def _link_t():
    from ..schema import TABLES
    return TABLES['doc_link']


def used(c, r: Rule, src_line_id) -> float:
    """这条规则从源行已转出的数量（占用 + 已反写）。"""
    lt = _link_t()
    return float(c.execute(sa.select(sa.func.coalesce(sa.func.sum(lt.c.qty), 0)).where(
        (lt.c.rule == r.code) & (lt.c.src_entity == r.lines[0]) & (lt.c.src_line == src_line_id))).scalar() or 0)


def remain(c, r: Rule, src_line: dict) -> float:
    q = float(src_line.get(r.qty[0]) or 0) if r.qty else 0.0
    return round(q - used(c, r, src_line['id']), 6)


def _val(spec, src, extra):
    if callable(spec):
        return spec(src)
    if isinstance(spec, tuple) and len(spec) == 2 and spec[0] == '=':
        return spec[1]
    if isinstance(spec, str) and spec.startswith('@'):
        return extra.get(spec[1:])
    return src.get(spec)


def _map(mapping, src, extra):
    return {k: _val(v, src, extra) for k, v in mapping.items()}


def _after_save(c, entity, rid, user):
    """和通用接口新建 / 修改一样跑保存钩子（计算字段、过账钩子等）。"""
    from .. import crud
    h = crud.HOOKS.get((entity, 'after_save'))
    if h:
        h(c, rid, user or {'username': 'system', 'name': _tr('系统'), 'role': 'admin', 'role_list': ['admin']})
    for h in crud.SAVE_HOOKS:
        h(c, entity, rid, user, 'create')


def _who(user):
    return (user or {}).get('name') or (user or {}).get('username') or _tr('系统')


# ───────────────────────── 下推 / 选单 ─────────────────────────
def push(c, code, source_id, lines=None, user=None, target_id=None, _auto=False) -> int:
    """按规则从源单生成目标单（target_id 给了就追加到这张目标单）。lines = [{id, qty}]（不给 = 全部有剩余的行按剩余数量）。返回目标单 id。"""
    from ..schema import BY_NAME
    r = _get(code)
    cf = cfg(c, r)
    if not cf['enabled']:
        raise HTTPException(400, _tr('单据转换规则“{l}”已停用', l=_tr(r.label)))
    src = db.get(c, r.source, int(source_id))
    if not src:
        raise HTTPException(404, _tr('源单不存在'))
    lt = _link_t()
    if not r.lines and cf['dedupe'] and not r.multi and target_id is None:
        hit = c.execute(sa.select(lt.c.tgt_code).where((lt.c.rule == r.code) & (lt.c.src_entity == r.source) & (lt.c.src_id == src['id'])).limit(1)).scalar()
        if hit:
            raise HTTPException(400, _tr('源单 {s} 已经生成过 {t}（{c}），不能重复生成', s=_code(src), t=_tr(BY_NAME[r.target].label), c=hit))
    picks = []
    if r.lines:
        src_lines = {x['id']: x for x in _lines_of(c, r.lines[0], r.fk[0], src['id'])}
        if lines:
            for it in lines:
                sl = src_lines.get(int(it.get('id') or 0))
                if not sl:
                    raise HTTPException(400, _tr('源单行 {i} 不在源单 {s} 上', i=it.get('id'), s=_code(src)))
                q = float(it['qty']) if it.get('qty') not in (None, '') else remain(c, r, sl)
                picks.append((sl, q))
        else:
            picks = [(sl, remain(c, r, sl)) for sl in src_lines.values()]
            picks = [(sl, q) for sl, q in picks if q > 1e-9]
        if not picks:
            raise HTTPException(400, _tr('源单 {s} 没有可转的数量（已全部转完）', s=_code(src)))
        for sl, q in picks:
            if q <= 0:
                raise HTTPException(400, _tr('数量要大于 0'))
            rem = remain(c, r, sl)
            cap = float(sl.get(r.qty[0]) or 0) * (1 + cf['over']) - (float(sl.get(r.qty[0]) or 0) - rem)
            if q > cap + 1e-9:
                raise HTTPException(400, _tr('源单 {s} 第 {n} 行超出可转数量：本次 {q}，最多 {m}', s=_code(src), n=sl.get('seq') or sl['id'], q=round(q, 4), m=round(max(cap, 0), 4)))
    extra = {'id': src['id'], 'code': src.get('code')}
    if target_id is None:
        hd = {k: v for k, v in _map(r.head, src, extra).items() if v is not None}
        tid = db.insert(c, r.target, hd)
        _after_save(c, r.target, tid, user)
    else:
        tid = int(target_id)
        if not db.get(c, r.target, tid):
            raise HTTPException(404, _tr('目标单不存在'))
        if r.match:
            tgt = db.get(c, r.target, tid)
            for tf, sf in r.match.items():
                if tgt.get(tf) not in (None, '') and src.get(sf) not in (None, '') and tgt.get(tf) != src.get(sf):
                    raise HTTPException(400, _tr('源单 {s} 的{f}和目标单不一致，不能选到同一张单上', s=_code(src), f=_flabel(r.target, tf)))
    tgt = db.get(c, r.target, tid)
    state = 'effective' if r.on == 'create' else 'pending'
    now = db.clock.now()
    if r.lines:
        have = _lines_of(c, r.lines[1], r.fk[1], tid)
        seq = max([x.get('seq') or 0 for x in have] or [0])
        has_seq = 'seq' in {f.name for f in BY_NAME[r.lines[1]].fields}
        for sl, q in picks:
            ex = {**extra, 'remain': q, 'line_id': sl['id'], 'qty': q}
            data = {k: v for k, v in _map(r.line, sl, ex).items() if v is not None}
            data[r.fk[1]] = tid
            data[r.qty[1]] = q
            if has_seq and not data.get('seq'):
                seq += 10 if seq >= 10 else 1
                data['seq'] = seq
            tl = db.insert(c, r.lines[1], data)
            _after_save(c, r.lines[1], tl, user)
            db.insert(c, 'doc_link', {'rule': r.code, 'src_entity': r.lines[0], 'src_id': src['id'], 'src_code': _code(src), 'src_line': sl['id'],
                                      'tgt_entity': r.lines[1], 'tgt_id': tid, 'tgt_code': _code(tgt), 'tgt_line': tl, 'qty': q, 'state': state,
                                      'created_by': _who(user), 'time': now}, raw=True)
        if state == 'effective':
            _writeback(c, r, [sl['id'] for sl, _ in picks])
    else:
        db.insert(c, 'doc_link', {'rule': r.code, 'src_entity': r.source, 'src_id': src['id'], 'src_code': _code(src), 'tgt_entity': r.target, 'tgt_id': tid,
                                  'tgt_code': _code(tgt), 'qty': None, 'state': state, 'created_by': _who(user), 'time': now}, raw=True)
    _close(c, r, src['id'])
    return tid


def pull(c, code, lines, target_id=None, user=None) -> int:
    """选单：lines = [{id: 源行 id（整单规则 = 源单 id）, qty}]，可以来自多张源单；target_id 不给就新建目标单（表头取第一张源单）。"""
    r = _get(code)
    if not lines:
        raise HTTPException(400, _tr('请选择要转的行'))
    if not r.lines:
        tid = target_id
        for it in lines:
            tid = push(c, code, int(it['id']), user=user, target_id=tid)
        return tid
    by_src: dict = {}
    for it in lines:
        sl = db.get(c, r.lines[0], int(it['id']))
        if not sl:
            raise HTTPException(400, _tr('源单行 {i} 不存在', i=it.get('id')))
        by_src.setdefault(sl[r.fk[0]], []).append({'id': sl['id'], 'qty': it.get('qty')})
    tid = target_id
    for sid, ls in by_src.items():
        tid = push(c, code, sid, lines=ls, user=user, target_id=tid)
    return tid


def candidates(c, code, target_id=None, q=None, limit=200) -> list:
    """选单候选：有剩余数量的源单行（整单规则 = 还没生成过的源单）。目标单给了且规则有 match 时，只列表头一致的源单。"""
    from ..schema import TABLES
    r = _get(code)
    st = TABLES[r.source]
    cond = []
    if target_id and r.match:
        tgt = db.get(c, r.target, int(target_id)) or {}
        for tf, sf in r.match.items():
            if tgt.get(tf) not in (None, ''):
                cond.append(st.c[sf] == tgt[tf])
    if q and 'code' in st.c:
        cond.append(st.c.code.ilike('%' + str(q).strip() + '%'))
    if r.close and r.close[0] in st.c:
        cond.append(sa.or_(st.c[r.close[0]].is_(None), st.c[r.close[0]] != r.close[1]))
    heads = [dict(x) for x in c.execute(sa.select(st).where(*cond).order_by(st.c.id.desc()).limit(limit)).mappings()]
    from ..crud import attach_labels
    out = []
    if not r.lines:
        lt = _link_t()
        for h in heads:
            if not r.multi and c.execute(sa.select(lt.c.id).where((lt.c.rule == r.code) & (lt.c.src_id == h['id'])).limit(1)).first():
                continue
            out.append({'id': h['id'], 'src_id': h['id'], 'src_code': _code(h)})
        return out
    for h in heads:
        ls = attach_labels(c, r.lines[0], _lines_of(c, r.lines[0], r.fk[0], h['id']))
        for sl in ls:
            rem = remain(c, r, sl)
            if rem > 1e-9:
                out.append({'id': sl['id'], 'src_id': h['id'], 'src_code': _code(h), 'seq': sl.get('seq'), 'material': sl.get('material'),
                            'material__label': sl.get('material__label'), 'qty': sl.get(r.qty[0]), 'remain': rem})
        if len(out) >= limit:
            break
    return out[:limit]


def source_lines(c, code, source_id) -> list:
    """下推对话框：源单每一行的数量、已转、剩余。"""
    r = _get(code)
    if not r.lines:
        return []
    from ..crud import attach_labels
    ls = attach_labels(c, r.lines[0], _lines_of(c, r.lines[0], r.fk[0], int(source_id)))
    return [{'id': sl['id'], 'seq': sl.get('seq'), 'material': sl.get('material'), 'material__label': sl.get('material__label'),
             'qty': sl.get(r.qty[0]), 'used': round(float(sl.get(r.qty[0]) or 0) - remain(c, r, sl), 6), 'remain': remain(c, r, sl)} for sl in ls]


def _flabel(entity, f):
    from ..schema import BY_NAME
    for x in BY_NAME[entity].fields:
        if x.name == f:
            return _tr(x.label)
    return f


# ───────────────────────── 反写 / 关闭 / 撤销 ─────────────────────────
def _writeback(c, r: Rule, src_line_ids):
    """源行 done 字段 = 这条规则已反写的数量合计。"""
    if not r.done:
        return
    lt = _link_t()
    for sid in set(src_line_ids):
        n = c.execute(sa.select(sa.func.coalesce(sa.func.sum(lt.c.qty), 0)).where(
            (lt.c.rule == r.code) & (lt.c.src_entity == r.lines[0]) & (lt.c.src_line == sid) & (lt.c.state == 'effective'))).scalar() or 0
        db.update(c, r.lines[0], sid, {r.done: float(n)}, raw=True)


def _close(c, r: Rule, src_id):
    """源单所有行都转完 → 表头改成关闭值（参数里关了自动关闭就不改）；撤销后有剩余 → 退回原值（只退回 docflow 关的）。"""
    if not r.close or not r.lines:
        return
    if not cfg(c, r)['auto_close']:
        return
    fld, closed, allowed = r.close[0], r.close[1], list(r.close[2]) if len(r.close) > 2 else []
    src = db.get(c, r.source, src_id)
    if not src or fld not in src:
        return
    ls = _lines_of(c, r.lines[0], r.fk[0], src_id)
    all_done = bool(ls) and all(remain(c, r, sl) <= 1e-9 for sl in ls)
    if all_done and src.get(fld) != closed and (not allowed or src.get(fld) in allowed):
        db.update(c, r.source, src_id, {fld: closed}, raw=True)
        db.set_setting(c, 'docflow_closed:%s:%s' % (r.source, src_id), str(src.get(fld) or ''), _tr('单据转换自动关闭前的状态'))
    elif not all_done and src.get(fld) == closed:
        prev = db.setting(c, 'docflow_closed:%s:%s' % (r.source, src_id))
        if prev is not None:
            db.update(c, r.source, src_id, {fld: prev or (allowed[0] if allowed else None)}, raw=True)


def _rules_for_target(entity):
    return [r for r in RULES.values() if not getattr(r, 'broken', None) and (r.target == entity or (r.lines and r.lines[1] == entity))]


def effective(c, entity, rid):
    """目标单到了反写时点：本单的“已占用”关系变“已反写”并反写源行。"""
    lt = _link_t()
    for r in _rules_for_target(entity):
        if r.target != entity:
            continue
        te = r.lines[1] if r.lines else r.target
        ids = [x.src_line for x in c.execute(sa.select(lt.c.src_line).where((lt.c.rule == r.code) & (lt.c.tgt_entity == te) & (lt.c.tgt_id == rid)
                                                                          & (lt.c.state == 'pending')))]
        if not ids:
            continue
        c.execute(lt.update().where((lt.c.rule == r.code) & (lt.c.tgt_id == rid) & (lt.c.state == 'pending')
                                    & (lt.c.tgt_entity == (r.lines[1] if r.lines else r.target))).values(state='effective'))
        if r.lines:
            _writeback(c, r, [i for i in ids if i])


def release(c, entity, rid):
    """目标单 / 目标行删除：撤销它的占用和反写，源单有剩余就退回关闭前的状态。"""
    lt = _link_t()
    for r in _rules_for_target(entity):
        if r.lines and entity == r.lines[1]:
            cond = (lt.c.rule == r.code) & (lt.c.tgt_entity == entity) & (lt.c.tgt_line == rid)
        elif entity == r.target:
            cond = (lt.c.rule == r.code) & (lt.c.tgt_entity == (r.lines[1] if r.lines else r.target)) & (lt.c.tgt_id == rid)
        else:
            continue
        hit = [dict(x) for x in c.execute(sa.select(lt).where(cond)).mappings()]
        if not hit:
            continue
        c.execute(lt.delete().where(cond))
        if r.lines:
            _writeback(c, r, [h['src_line'] for h in hit if h['src_line']])
        for sid in {h['src_id'] for h in hit}:
            _close(c, r, sid)


def sync_qty(c, entity, rid):
    """目标行改了数量：关系里的数量跟着改（超出可转数量就拒绝）。"""
    lt = _link_t()
    for r in _rules_for_target(entity):
        if not r.lines or entity != r.lines[1]:
            continue
        lk = c.execute(sa.select(lt).where((lt.c.rule == r.code) & (lt.c.tgt_entity == entity) & (lt.c.tgt_line == rid)).limit(1)).mappings().first()
        if not lk:
            continue
        row = db.get(c, entity, rid)
        q = float(row.get(r.qty[1]) or 0)
        if abs(q - float(lk['qty'] or 0)) < 1e-9:
            continue
        sl = db.get(c, r.lines[0], lk['src_line'])
        others = used(c, r, sl['id']) - float(lk['qty'] or 0)
        cap = float(sl.get(r.qty[0]) or 0) * (1 + cfg(c, r)['over']) - others
        if q > cap + 1e-9:
            raise HTTPException(400, _tr('超出源单 {s} 的可转数量：最多 {m}', s=lk['src_code'], m=round(max(cap, 0), 4)))
        c.execute(lt.update().where(lt.c.id == lk['id']).values(qty=q))
        _writeback(c, r, [sl['id']])
        _close(c, r, lk['src_id'])


# ───────────────────────── 自动生单 ─────────────────────────
def on_source_action(c, entity, row, act, user):
    for r in list(RULES.values()):
        if getattr(r, 'broken', None) or r.source != entity or r.auto != 'action:' + act:
            continue
        cf = cfg(c, r)
        if not cf['enabled'] or not cf['auto_on']:
            continue
        try:
            with c.begin_nested():
                tid = push(c, r.code, row['id'], user=user, _auto=True)
            log.info('docflow auto %s %s → %s', r.code, row['id'], tid)
        except Exception as ex:   # noqa: BLE001  生单失败不影响源单：记异常，人工处理
            msg = ex.detail if isinstance(ex, HTTPException) else str(ex)
            db.insert(c, 'doc_exception', {'rule': r.code, 'src_entity': entity, 'src_id': row['id'], 'src_code': _code(row), 'error': str(msg)[:2000],
                                           'tries': 0, 'status': 'open', 'time': db.clock.now()}, raw=True)


def retry(c, exc_id, user=None) -> dict:
    e = db.get(c, 'doc_exception', exc_id)
    if not e:
        raise HTTPException(404, _tr('记录不存在'))
    if e['status'] == 'done':
        raise HTTPException(400, _tr('已经生成过了'))
    try:
        with c.begin_nested():
            tid = push(c, e['rule'], e['src_id'], user=user)
    except Exception as ex:   # noqa: BLE001
        msg = ex.detail if isinstance(ex, HTTPException) else str(ex)
        db.update(c, 'doc_exception', exc_id, {'tries': (e['tries'] or 0) + 1, 'error': str(msg)[:2000]}, raw=True)
        return {'ok': False, 'msg': _tr('重试仍然失败：{m}', m=msg)}
    db.update(c, 'doc_exception', exc_id, {'tries': (e['tries'] or 0) + 1, 'status': 'done', 'tgt_id': tid, 'handler': _who(user), 'resolved_at': db.clock.now()}, raw=True)
    return {'ok': True, 'msg': _tr('已生成目标单'), 'target_id': tid}


# ───────────────────────── 单据关系 ─────────────────────────
def _doc_label(entity):
    from ..schema import BY_NAME
    e = BY_NAME.get(entity)
    return _tr(e.label) if e else entity


def _head_of(c, entity, rid):
    """明细行 → (表头实体, 表头 id)；表头本身原样返回。"""
    from ..schema import BY_NAME
    for e in BY_NAME.values():
        for ch in e.children:
            if ch[0] == entity:
                row = db.get(c, entity, rid)
                if row and row.get(ch[1]):
                    return e.name, row[ch[1]]
    return entity, rid


def links(c, entity, rid) -> dict:
    """上查（来源）/ 下查（去向）：docflow 关系 + 引用字段推出的关系（如发货单 → 销售订单）。按单据合并，带数量。"""
    from ..schema import BY_NAME, TABLES
    lt = _link_t()
    up, down = {}, {}

    def add(bag, ent, i, code, rule='', qty=None):
        k = (ent, i)
        it = bag.setdefault(k, {'entity': ent, 'label': _doc_label(ent), 'id': i, 'code': code, 'rules': set(), 'qty': 0.0, 'lines': 0})
        if rule:
            it['rules'].add(rule)
        if qty is not None:
            it['qty'] += float(qty)
            it['lines'] += 1
    names = {entity} | {ch[0] for ch in BY_NAME[entity].children}
    for x in c.execute(sa.select(lt).where(lt.c.tgt_entity.in_(names) & (lt.c.tgt_id == rid))).mappings():
        r = RULES.get(x['rule'])
        add(up, r.source if r else x['src_entity'], x['src_id'], x['src_code'], x['rule'], x['qty'])
    for x in c.execute(sa.select(lt).where(lt.c.src_entity.in_(names) & (lt.c.src_id == rid))).mappings():
        r = RULES.get(x['rule'])
        add(down, r.target if r else x['tgt_entity'], x['tgt_id'], x['tgt_code'], x['rule'], x['qty'])
    # 引用字段推出的关系：本单（及明细）引用的单据 = 上游；引用本单（或本单明细）的单据 = 下游。只看“单据”（有编号、不是档案的）
    me = db.get(c, entity, rid) or {}
    for f in BY_NAME[entity].fields:
        if f.t == 'ref' and f.ref in BY_NAME and me.get(f.name) and _is_doc(f.ref):
            r2 = db.get(c, f.ref, me[f.name])
            if r2:
                add(up, f.ref, r2['id'], _code(r2))
    for e in BY_NAME.values():
        if e.name in names or e.internal:
            continue
        for f in e.fields:
            if f.t != 'ref' or f.ref not in names or e.name not in TABLES:
                continue
            t = TABLES[e.name]
            if f.ref == entity:
                ids = [x.id for x in c.execute(sa.select(t.c.id).where(t.c[f.name] == rid).limit(50))]
            else:
                ct = TABLES[f.ref]
                fkn = next((ch[1] for ch in BY_NAME[entity].children if ch[0] == f.ref), None)
                if not fkn:
                    continue
                ids = [x.id for x in c.execute(sa.select(t.c.id).where(t.c[f.name].in_(sa.select(ct.c.id).where(ct.c[fkn] == rid))).limit(50))]
            for i in ids:
                he, hid = _head_of(c, e.name, i)
                if he in names or not _is_doc(he):
                    continue
                r2 = db.get(c, he, hid)
                if r2:
                    add(down, he, hid, _code(r2))
    fin = lambda bag: [{**v, 'rules': sorted(v['rules'])} for v in bag.values()]  # noqa: E731
    return {'up': fin(up), 'down': fin(down)}


_DOC_CACHE: dict = {}


def _is_doc(entity) -> bool:
    """单据 = 有自动编号（或有明细 / 状态）的实体；档案（物料、客户、设备……）不算。"""
    if entity in _DOC_CACHE:
        return _DOC_CACHE[entity]
    from ..schema import BY_NAME
    e = BY_NAME.get(entity)
    ok = bool(e) and not e.internal and (any(f.auto for f in e.fields) or (bool(e.children) and any(f.name == 'status' for f in e.fields)))
    _DOC_CACHE[entity] = ok
    return ok


# ───────────────────────── 钩子 ─────────────────────────
def _on_action(c, entity, row, act, body, user, res):
    for r in _rules_for_target(entity):
        if r.target == entity and r.on == act:
            effective(c, entity, row['id'])
            break
    on_source_action(c, entity, row, act, user)


def _on_delete(c, entity, row):
    if _rules_for_target(entity):
        release(c, entity, row['id'])


def _on_save(c, entity, rid, user, op):
    if op == 'update' and _rules_for_target(entity):
        sync_qty(c, entity, rid)


def install(app):
    from .. import crud
    from . import api
    app.include_router(api.router)
    for lst, fn in ((crud.ACTION_HOOKS, _on_action), (crud.DELETE_HOOKS, _on_delete), (crud.SAVE_HOOKS, _on_save)):
        if fn not in lst:
            lst.append(fn)
    crud.ACTIONS[('doc_exception', 'retry')] = lambda c, row, body, user: retry(c, row['id'], user)
    crud.ACTIONS[('doc_exception', 'manual')] = lambda c, row, body, user: (db.update(c, 'doc_exception', row['id'], {'status': 'manual', 'handler': _who(user)}, raw=True)
                                                                           or {'msg': _tr('已转人工')})
    crud.ACTIONS[('doc_exception', 'ignore')] = lambda c, row, body, user: (db.update(c, 'doc_exception', row['id'], {'status': 'ignored', 'handler': _who(user),
                                                                                                                       'resolved_at': db.clock.now()}, raw=True)
                                                                           or {'msg': _tr('已忽略')})

    @app.on_event('startup')
    async def _docflow_check():
        check()
