"""主数据分发与同步：

分发（发布 / 修改已发布 / 冻结 / 手工全量下发时）：
  订阅 mdm_subscription（主数据域 = 实体、订阅方、方式：实时推送 / 定时批量 / 手工）→ 每次入队建一个分发批次 mdm_dist，每条档案一行 mdm_dist_item；
  后台每 15 秒发送：Webhook = POST JSON（X-HM-Signature 签名，和 ERP Webhook 同一算法）；集成作业 = 运行订阅里的导出作业；ERP 事件 = 写 ERP 事件队列。
  对方 2xx 且响应 {"ack": true, "ext_id": …} = 已回执（同时记交叉引用）；只 2xx = 已发送、等回执（POST /api/mdm/dist/receipt）；
  失败按分发策略重试（间隔 × 2^(n-1)），次数用完 = 已放弃 + 例外处理；发送后超过回执等待 = 批次超时并告警。
交叉引用 mdm_xref：同一档案在各系统的编码（回执、从 ERP 编码映射同步、手工维护），键映射页也用它。
从 ERP / PLM / EAM 同步：用集成中心里 类型 = 导入、本地对象 = 该实体 的作业（连接器 + 操作 + 对象映射），按 ERP 对接 的冲突策略写入。

  POST /api/mdm/dist/receipt {item, ok, ext_id, error}   下游系统回执（API 密钥 mdm.dist.receipt）
  POST /api/mdm/dist/run                                立即发送待发送的（测试 / 运维）
"""
from ..i18n import _tr
import json
import secrets
import time
import urllib.error
import urllib.request
from datetime import timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException

from .. import db, perms
from ..crud import action, label_of
from ..schema import BY_NAME, TABLES
from .common import quiet, need, notify, now, saved, tick, tool, who

router = APIRouter()
perms.declare('mdm.dist.receipt', '主数据分发回执（下游系统调用）', '数据治理')
SENDERS: dict = {}          # 订阅方类型 → fn(c, 订阅, [明细行]) -> {明细 id: (状态, 响应码, 错误, 对方编码)}；测试可以换


def subscriptions(c, entity, mode=None) -> list:
    st = TABLES['mdm_subscription']
    rows = db.rows(c, 'mdm_subscription', (st.c.domain == entity) & (st.c.status == 'active'))
    return [s for s in rows if not mode or s['mode'] == mode]


def _payload(c, entity, r, reason):
    from .. import secretfields
    from ..crud import attach_labels
    item = attach_labels(c, entity, [dict(r)])[0]
    data = {k: db.jsonable(v) for k, v in secretfields.public(entity, item).items() if k != 'ext'}
    return {'event': f'mdm.{entity}.{reason}', 'entity': entity, 'id': r['id'], 'code': r.get('code'), 'version': r.get('md_version'), 'status': r.get('md_status'),
            'data': data}


def _match(c, sub, r) -> bool:
    if not sub.get('filter'):
        return True
    from ..rules import formula as FX
    try:
        return FX._bool(FX.evaluate(sub['filter'], rec=r, entity=sub['domain'], c=c))
    except Exception:      # noqa: BLE001
        return False


def enqueue(c, entity, ids, reason, user=None, force=False, only=None) -> int:
    """把这些档案排进订阅的分发（同一事务）。reason：publish / change / freeze / manual / struct。返回涉及的订阅数。"""
    subs = [s for s in subscriptions(c, entity) if (force or s['mode'] == 'push') and (s.get('on_change') is not False or reason != 'change')
            and (not only or s['id'] in only)]
    n = 0
    for s in subs:
        rows = [r for r in (db.get(c, entity, i) for i in ids) if r and _match(c, s, r)]
        if not rows:
            continue
        bid = db.insert(c, 'mdm_dist', {'domain': entity, 'subscription': s['id'], 'subscriber': s['subscriber'], 'total': len(rows), 'ok': 0, 'failed': 0, 'waiting': 0,
                                        'receipt': 'queued', 'time': now(), 'reason': reason, 'by': who(user)}, raw=True)
        for r in rows:
            db.insert(c, 'mdm_dist_item', {'batch': bid, 'entity': entity, 'record_id': r['id'], 'record_code': r.get('code') or label_of(r), 'version': r.get('md_version'),
                                           'status': 'queued', 'attempts': 0, 'next_try': now(), 'payload': _payload(c, entity, r, reason)}, raw=True)
        db.update(c, 'mdm_subscription', s['id'], {'last_dist': now()}, raw=True)
        n += 1
    return n


# ───────────────────────── 发送 ─────────────────────────
def _send_webhook(c, sub, items):
    from ..erp.integration import sign
    if not sub.get('secret'):
        sub['secret'] = secrets.token_hex(16)
        db.update(c, 'mdm_subscription', sub['id'], {'secret': sub['secret']}, raw=True)
    out = {}
    for it in items:
        body = json.dumps({**(it['payload'] or {}), 'delivery': it['id']}, ensure_ascii=False, default=str).encode('utf-8')
        ts = str(int(time.time()))
        req = urllib.request.Request(sub['url'], data=body, method='POST', headers={
            'Content-Type': 'application/json; charset=utf-8', 'User-Agent': 'SmartMOM-MDM/1.0', 'X-HM-Event': (it['payload'] or {}).get('event', ''),
            'X-HM-Delivery': str(it['id']), 'X-HM-Timestamp': ts, 'X-HM-Signature': sign(sub['secret'], ts, body)})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                code, raw = r.status, r.read(2000).decode('utf-8', 'replace')
        except urllib.error.HTTPError as ex:
            code, raw = ex.code, ex.read(500).decode('utf-8', 'replace')
        except Exception as ex:      # noqa: BLE001
            out[it['id']] = ('failed', None, str(ex)[:300], None)
            continue
        if 200 <= code < 300:
            try:
                j = json.loads(raw) if raw else {}
            except ValueError:
                j = {}
            out[it['id']] = ('acked' if isinstance(j, dict) and j.get('ack') else 'sent', code, None, (j or {}).get('ext_id') if isinstance(j, dict) else None)
        else:
            out[it['id']] = ('failed', code, raw[:300], None)
    return out


def _send_job(c, sub, items):
    """集成作业：运行订阅里配的导出作业（作业自己按增量 / 去重推送整个对象），作业成功 = 这批全部已回执。"""
    from ..openplat import integ
    need(sub.get('job'), _tr('订阅没有选集成作业'))
    res = integ.run_job(sub['job'])
    st = 'acked' if res['status'] == 'ok' else 'failed'
    return {it['id']: (st, 200 if st == 'acked' else None, res.get('error'), None) for it in items}


def _send_erp(c, sub, items):
    from ..erp import integration
    out = {}
    for it in items:
        p = it['payload'] or {}
        integration.EVENTS.setdefault(p.get('event') or 'mdm.change', (None, p.get('event') or 'mdm.change'))
        integration.emit(c, p.get('event') or 'mdm.change', it['entity'], it['record_code'], p, key=f"mdm:{it['id']}")
        out[it['id']] = ('acked', 200, None, None)
    return out


SENDERS.update({'webhook': _send_webhook, 'job': _send_job, 'erp': _send_erp})


def run_once(limit=200) -> dict:
    """发送到期的待发送 / 待重试明细；刷新批次统计；回执超时的批次告警。"""
    from . import settings
    res = {'sent': 0, 'acked': 0, 'failed': 0, 'dead': 0}
    it, bt = TABLES['mdm_dist_item'], TABLES['mdm_dist']
    with db.engine.connect() as c:
        due = [dict(r) for r in c.execute(sa.select(it).where(it.c.status.in_(('queued', 'failed')) & (it.c.next_try <= now())).order_by(it.c.id).limit(limit)).mappings()]
    by_batch = {}
    for r in due:
        by_batch.setdefault(r['batch'], []).append(r)
    for bid, items in by_batch.items():
        with db.engine.begin() as c:
            b = db.get(c, 'mdm_dist', bid)
            sub = db.get(c, 'mdm_subscription', b['subscription']) if b else None
            if not sub or sub.get('status') != 'active':
                continue
            retries = int(settings.number(c, 'dist.retries', default=3))
            gap = settings.number(c, 'dist.retry_min', default=5)
            try:
                got = SENDERS.get(sub.get('stype') or 'webhook', _send_webhook)(c, sub, items)
            except HTTPException as ex:
                got = {x['id']: ('failed', None, str(ex.detail), None) for x in items}
            except Exception as ex:      # noqa: BLE001
                got = {x['id']: ('failed', None, str(ex)[:300], None) for x in items}
            for x in items:
                st, code, err, ext = got.get(x['id'], ('failed', None, _tr('没有结果'), None))
                att = (x['attempts'] or 0) + 1
                vals = {'attempts': att, 'http_code': code, 'error': err}
                if st in ('sent', 'acked'):
                    vals.update(status=st, sent_at=now(), next_try=None, **({'acked_at': now()} if st == 'acked' else {}), **({'ext_id': str(ext)[:120]} if ext else {}))
                    res[st] += 1
                    if ext:
                        upsert_xref(c, x['entity'], x['record_id'], sub['subscriber'], str(ext))
                elif att > retries:
                    vals.update(status='dead', next_try=None)
                    res['dead'] += 1
                    _dead_exception(c, sub, x, err)
                else:
                    vals.update(status='failed', next_try=now() + timedelta(minutes=gap * 2 ** (att - 1)))
                    res['failed'] += 1
                db.update(c, 'mdm_dist_item', x['id'], vals, raw=True)
                if 'dist_result' in TABLES[x['entity']].c and vals.get('status') in ('sent', 'acked', 'dead'):      # 仓库的"下发结果"
                    quiet(c, x['entity'], x['record_id'], {'dist_result': 'fail' if vals['status'] == 'dead' else 'ok'})
            refresh_batch(c, bid)
    check_timeouts()
    return res


def _dead_exception(c, sub, x, err):
    db.insert(c, 'mdm_exception', {'etype': 'dist', 'entity': x['entity'], 'record_id': x['record_id'],
                                   'target': f"{BY_NAME[x['entity']].label} {x['record_code']} → {sub['subscriber']}"[:190],
                                   'reason': _tr('分发失败已放弃（{n} 次）：{e}', n=x['attempts'] + 1, e=err or ''), 'status': 'open', 'time': now(),
                                   'suggest': _tr('检查订阅方地址 / 网络后在分发监控里"重试失败"'), 'data': {'item': x['id'], 'subscription': sub['id']}})


def refresh_batch(c, bid):
    it = TABLES['mdm_dist_item']
    cnt = dict(c.execute(sa.select(it.c.status, sa.func.count()).where(it.c.batch == bid).group_by(it.c.status)).all())
    tot = sum(cnt.values())
    ok, bad, wait, q = cnt.get('acked', 0), cnt.get('failed', 0) + cnt.get('dead', 0), cnt.get('sent', 0), cnt.get('queued', 0)
    b = db.get(c, 'mdm_dist', bid)
    rec = 'queued' if q == tot else 'ok' if ok == tot else ('failed' if bad == tot else 'partial') if bad and not q and not wait else 'waiting' if wait else 'queued'
    if b.get('receipt') == 'timeout' and wait:
        rec = 'timeout'
    vals = {'ok': ok, 'failed': bad, 'waiting': wait, 'receipt': rec}
    if rec in ('ok', 'failed', 'partial') and not b.get('done_at'):
        vals['done_at'] = now()
    db.update(c, 'mdm_dist', bid, vals, raw=True)


def check_timeouts():
    from . import settings
    it, bt = TABLES['mdm_dist_item'], TABLES['mdm_dist']
    with db.engine.begin() as c:
        wait = settings.number(c, 'dist.receipt_min', default=30)
        cut = now() - timedelta(minutes=wait)
        late = {r.batch for r in c.execute(sa.select(it.c.batch).where((it.c.status == 'sent') & (it.c.sent_at < cut))).all()}
        for bid in late:
            b = db.get(c, 'mdm_dist', bid)
            if b and b['receipt'] != 'timeout':
                db.update(c, 'mdm_dist', bid, {'receipt': 'timeout'}, raw=True)
                notify(c, _tr('主数据分发回执超时：{b}（{s}）', b=b['code'], s=b['subscriber']), _tr('发送后超过 {m} 分钟没有回执', m=int(wait)),
                       role=settings.get(c, 'dist.alert_role') or 'admin', level='warn', link=f"/e/mdm_dist?id={bid}")


@tick(15, 'mdm_dist_send')
def _dist_tick():
    run_once()


def retry_batch(c, bid) -> int:
    it = TABLES['mdm_dist_item']
    n = c.execute(it.update().where((it.c.batch == bid) & it.c.status.in_(('failed', 'dead'))).values(status='queued', next_try=now(), attempts=0)).rowcount
    refresh_batch(c, bid)
    return n


@action('mdm_dist', 'retry')
def _retry(c, b, body, user):
    n = retry_batch(c, b['id'])
    return {'msg': _tr('已重新排队 {n} 条', n=n)}


@tool('mdm_dist', 'retry_all', '重试失败')
def _retry_all(body, user):
    bt = TABLES['mdm_dist']
    with db.engine.begin() as c:
        n = sum(retry_batch(c, r.id) for r in c.execute(sa.select(bt.c.id).where(bt.c.failed > 0)).all())
    res = run_once()
    return {'msg': _tr('已重试 {n} 条：成功 {a}、仍失败 {b}', n=n, a=res['sent'] + res['acked'], b=res['failed'] + res['dead'])}


@router.post('/api/mdm/dist/receipt')
def api_receipt(body: dict = Body(...), user=Depends(perms.require('mdm.dist.receipt'))):
    with db.engine.begin() as c:
        x = db.get(c, 'mdm_dist_item', int(body.get('item') or 0))
        need(x, _tr('分发明细不存在'), 404)
        if body.get('ok', True):
            db.update(c, 'mdm_dist_item', x['id'], {'status': 'acked', 'acked_at': now(), **({'ext_id': str(body['ext_id'])[:120]} if body.get('ext_id') else {})}, raw=True)
            if body.get('ext_id'):
                b = db.get(c, 'mdm_dist', x['batch'])
                upsert_xref(c, x['entity'], x['record_id'], b['subscriber'], str(body['ext_id']))
        else:
            db.update(c, 'mdm_dist_item', x['id'], {'status': 'failed', 'error': str(body.get('error') or '')[:300], 'next_try': now()}, raw=True)
        refresh_batch(c, x['batch'])
    return {'ok': True}


@router.post('/api/mdm/dist/run')
def api_run(user=Depends(perms.require('mdg.mdm_subscription.update'))):
    return run_once()


@action('mdm_subscription', 'push_all')
def _push_all(c, s, body, user):
    t = TABLES[s['domain']]
    conds = [t.c.md_status == 'published'] if 'md_status' in t.c else []
    ids = [r.id for r in c.execute(sa.select(t.c.id).where(*conds)).all()]
    n = enqueue(c, s['domain'], ids, 'manual', user, force=True, only=[s['id']])
    return {'msg': _tr('已排入 {k} 条档案', k=len(ids)) if n else _tr('没有符合筛选条件的档案')}


@saved('mdm_subscription')
def _sub_saved(c, rid, user, op):
    s = db.get(c, 'mdm_subscription', rid)
    need(s['domain'] in BY_NAME, _tr('没有这个主数据域：{v}', v=s['domain']))
    st = s.get('stype') or 'webhook'
    need(st != 'webhook' or str(s.get('url') or '').startswith(('http://', 'https://')), _tr('Webhook 要填 http(s) 回调地址'))
    need(st != 'job' or s.get('job'), _tr('订阅方类型是集成作业时要选作业'))
    vals = {'domain_label': BY_NAME[s['domain']].label}
    if not s.get('secret'):
        vals['secret'] = secrets.token_hex(16)
    quiet(c, 'mdm_subscription', rid, vals)


@tick(60, 'mdm_dist_batch')
def _batch_tick():
    """定时批量的订阅：按间隔把这段时间里改过的已发布档案打成一批。"""
    with db.engine.begin() as c:
        for s in db.rows(c, 'mdm_subscription', mode='batch', status='active'):
            every = max(1, int(s.get('every_min') or 60))
            if s.get('last_dist') and now() - s['last_dist'] < timedelta(minutes=every):
                continue
            t = TABLES[s['domain']]
            since = s.get('last_dist') or now() - timedelta(minutes=every)
            conds = [t.c.updated_at >= since] + ([t.c.md_status == 'published'] if 'md_status' in t.c else [])
            ids = [r.id for r in c.execute(sa.select(t.c.id).where(*conds)).all()]
            if ids:
                enqueue(c, s['domain'], ids, 'batch', None, force=True, only=[s['id']])
            else:
                db.update(c, 'mdm_subscription', s['id'], {'last_dist': now()}, raw=True)


# ───────────────────────── 交叉引用 ─────────────────────────
def upsert_xref(c, entity, local_id, system, ext_code, ext_id=None):
    r = db.get(c, entity, local_id) if entity in BY_NAME else None
    code = (r or {}).get('code') or str(local_id)
    xt = TABLES['mdm_xref']
    cur = c.execute(sa.select(xt).where((xt.c.entity == entity) & (xt.c.local_code == code) & (xt.c.system == system)).limit(1)).mappings().first()
    vals = {'entity': entity, 'local_id': local_id, 'local_code': code, 'system': system, 'ext_code': ext_code, 'ext_id': ext_id or ext_code, 'gid': f'{entity}:{code}',
            'status': 'active'}
    if cur:
        db.update(c, 'mdm_xref', cur['id'], vals, raw=True)
        return cur['id']
    return db.insert(c, 'mdm_xref', vals, raw=True)


@saved('mdm_xref')
def _xref_saved(c, rid, user, op):
    x = db.get(c, 'mdm_xref', rid)
    need(x['entity'] in BY_NAME, _tr('没有这个实体：{v}', v=x['entity']))
    r = db.get(c, x['entity'], code=x['local_code']) if 'code' in TABLES[x['entity']].c else None
    need(r or x.get('local_id'), _tr('{e}里没有编码 {v}', e=BY_NAME[x['entity']].label, v=x['local_code']))
    quiet(c, 'mdm_xref', rid, {'local_id': (r or {}).get('id') or x.get('local_id'), 'gid': f"{x['entity']}:{x['local_code']}"})
    t = TABLES['mdm_xref']
    dup = c.execute(sa.select(t.c.id).where((t.c.entity == x['entity']) & (t.c.system == x['system']) & (t.c.ext_code == x['ext_code']) & (t.c.id != rid)
                                             & (t.c.status == 'active')).limit(1)).first()
    need(dup is None or not x.get('ext_code'), _tr('{s} 的编码 {v} 已经对应了别的档案', s=x['system'], v=x['ext_code']))


def lookup(c, entity, system, ext_code):
    """外部编码 → 本地记录 id（交叉引用）。"""
    xt = TABLES['mdm_xref']
    x = c.execute(sa.select(xt).where((xt.c.entity == entity) & (xt.c.system == system) & (xt.c.ext_code == ext_code) & (xt.c.status == 'active')).limit(1)).mappings().first()
    return x['local_id'] if x else None


@tool('mdm_xref', 'from_erp', '从 ERP 编码映射同步')
def _xref_from_erp(body, user):
    from ..schema_erp import T_
    lt = T_['erp_link']
    n = 0
    with db.engine.begin() as c:
        for r in c.execute(sa.select(lt)).mappings():
            if r['entity'] in BY_NAME and r['local_id']:
                upsert_xref(c, r['entity'], r['local_id'], r['system'] or 'ERP', r['ext_code'] or r['ext_id'], r['ext_id'])
                n += 1
    return {'msg': _tr('已同步 {n} 条外部编码映射', n=n)}


# ───────────────────────── 从 ERP / PLM / EAM 同步 ─────────────────────────
def import_job(c, entity, system=None):
    jt = TABLES['int_job']
    jobs = db.rows(c, 'int_job', (jt.c.kind == 'import') & (jt.c.entity == entity) & (jt.c.status == 'active'), order=jt.c.id)
    if system:
        pref = [j for j in jobs if system.lower() in (j['code'] + j['name']).lower()]
        jobs = pref or jobs
    return jobs[0] if jobs else None


def sync_from_erp(entity, user=None, system='ERP') -> dict:
    """按集成中心的导入作业从外部系统取数，按"ERP 对接 › 同步冲突处理"写入：本地改过（来源不是外部系统或改得比上次同步晚）且内容不同时 →
    ERP 为准 = 覆盖；主数据为准 = 跳过；进例外处理 = 记一条例外由人处置。写入的档案来源 = 外部系统，记同步时间和交叉引用。"""
    from ..openplat import integ
    from . import settings
    with db.engine.connect() as c:
        job = import_job(c, entity, system)
    if not job:
        raise HTTPException(400, _tr('还没有配置{e}的导入作业：请在 开放与集成 › 集成作业 里建一个 类型 = 导入、本地对象 = {k} 的作业（连接器指向 {s}）',
                                     e=BY_NAME[entity].label, k=entity, s=system))
    e = BY_NAME[entity]
    names = {f.name for f in e.fields}
    src = {'ERP': 'erp', 'PLM': 'plm', 'EAM': 'eam', 'MES': 'mes'}.get(system.upper(), 'erp')
    scol = 'synced_at' if 'synced_at' in names else ('md_synced' if 'md_synced' in names else None)
    stat = {'created': 0, 'updated': 0, 'skipped': 0, 'conflict': 0, 'failed': 0}
    t = TABLES[entity]
    with db.engine.begin() as c:
        def stamp(rid):          # 同步时间 = 这次写入的修改时间；修改人 = 外部系统：之后本地有人改，修改人就变成那个人
            vals = {scol: t.c.updated_at} if scol else {}
            if 'md_by' in names:
                vals['md_by'] = system
            if vals:
                c.execute(t.update().where(t.c.id == rid).values(**vals))
        rid = db.insert(c, 'int_run', {'job': job['code'], 'kind': 'import', 'started': now(), 'status': 'running', 'attempt': 1, 'by': (user or {}).get('username') or 'system',
                                       'total': 0, 'ok': 0, 'failed': 0}, raw=True)
        policy = settings.get(c, 'erp.conflict', entity)
        op = db.get(c, 'int_operation', job['operation']) if job.get('operation') else None
        mapping = db.get(c, 'int_mapping', job['mapping']) if job.get('mapping') else None
        try:
            need(op, _tr('导入作业没有选操作'))
            recs = integ.call_op(c, op, {'job': job['code'], 'watermark': job.get('watermark')}, job['code'], rid) or []
        except HTTPException:
            raise
        except Exception as ex:      # noqa: BLE001
            db.update(c, 'int_run', rid, {'ended': now(), 'status': 'fail', 'error': str(ex)[:1000]}, raw=True)
            raise HTTPException(502, _tr('从 {s} 取数失败：{e}', s=system, e=ex))
        recs = [recs] if isinstance(recs, dict) else list(recs)
        for rec in recs:
            data = integ.map_record(c, mapping, rec) if mapping else dict(rec)
            row = {k: v for k, v in data.items() if k in names and k not in ('id', 'created_at', 'updated_at')}
            code = row.get('code')
            if not code:
                stat['failed'] += 1
                continue
            try:
                row = db.coerce(entity, row)
            except ValueError:
                stat['failed'] += 1
                continue
            cur = db.get(c, entity, code=code)
            if not cur:
                nid = db.insert(c, entity, {**row, **({'md_source': src} if 'md_source' in names else {}),
                                            **({'md_status': 'published', 'md_version': 1} if 'md_status' in names else {})}, raw=True)
                stamp(nid)
                stat['created'] += 1
                continue
            changed = {k: v for k, v in row.items() if cur.get(k) != v}
            if not changed:
                stat['skipped'] += 1
                continue
            last = cur.get(scol) if scol else None
            if 'md_by' in names:
                local_edit = bool(cur.get('md_by')) and cur['md_by'] != system and (cur.get('md_source') != 'preset' or last is not None)
            else:
                local_edit = (last is not None and cur.get('updated_at') and cur['updated_at'] > last) or (last is None and cur.get('md_source') in ('manual', 'import', 'api'))
            if local_edit and policy != 'erp':
                stat['conflict'] += 1
                if policy == 'manual':
                    db.insert(c, 'mdm_exception', {'etype': 'sync', 'entity': entity, 'record_id': cur['id'], 'target': f'{e.label} {code} ← {system}',
                                                   'reason': _tr('本地改过，{s} 也改了：{f}', s=system, f=', '.join(sorted(changed))), 'status': 'open', 'time': now(),
                                                   'suggest': _tr('核对两边的值，确认后在档案上修改或忽略'),
                                                   'data': {'incoming': {k: db.jsonable(v) for k, v in changed.items()}, 'local': {k: db.jsonable(cur.get(k)) for k in changed}}})
                continue
            db.update(c, entity, cur['id'], {**changed, **({'md_source': src} if 'md_source' in names else {})}, raw=True)
            stamp(cur['id'])
            stat['updated'] += 1
        ok_n = stat['created'] + stat['updated'] + stat['skipped']
        db.update(c, 'int_run', rid, {'ended': now(), 'status': 'ok' if not stat['failed'] else 'partial', 'total': len(recs), 'ok': ok_n, 'failed': stat['failed'],
                                      'detail': stat}, raw=True)
        db.insert(c, 'mdm_recon', {'time': now(), 'obj': 'erp', 'direction': 'sys_mdm', 'result': 'diff' if stat['conflict'] or stat['failed'] else 'ok', 'n_checked': len(recs),
                                   'n_diff': stat['conflict'] + stat['failed'], 'detail': [{'entity': entity, 'system': system, **stat}], 'by': who(user)}, raw=True)
    return {'msg': _tr('从 {s} 同步{e}：新增 {a}、更新 {b}、无变化 {k}、冲突 {x}、失败 {f}', s=system, e=e.label, a=stat['created'], b=stat['updated'], k=stat['skipped'],
                       x=stat['conflict'], f=stat['failed']), **stat}
