"""集成服务中心：连接器（REST / 文件 / 数据库只读 / Webhook）与操作、证书到期、标准模型 / 对象映射 / 转换规则、集成作业（导出 / 导入 / 调用 / 编排）、
增量位点、去重、失败重试（退避）与转人工、自动对账、消息追踪（取样、截断）、失败原因分析。"""
import base64
import csv
import hashlib
import io
import json
import logging
import os
import re
import ssl
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..i18n import _tr
from ..secretfields import scrub

log = logging.getLogger('mes.integ')
BACKOFF_MIN = [1, 5, 30, 120, 720]
TPL = re.compile(r'\{\{\s*([\w.]+)\s*\}\}')


def _j(v, default=None):
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return default
    return v if v is not None else default


def render(tpl, vars_):
    """{{a.b}} 模板：取变量（点号取下一级）。整个模板就是一个变量时保留原类型。"""
    if not isinstance(tpl, str):
        return tpl

    def get(path):
        cur = vars_
        for k in path.split('.'):
            cur = cur.get(k) if isinstance(cur, dict) else None
        return cur
    m = TPL.fullmatch(tpl.strip())
    if m:
        return get(m.group(1))
    return TPL.sub(lambda x: '' if get(x.group(1)) is None else str(get(x.group(1))), tpl)


def _deep(obj, vars_):
    if isinstance(obj, dict):
        return {k: _deep(v, vars_) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_deep(v, vars_) for v in obj]
    return render(obj, vars_)


_buf = threading.local()


def _trace(c, job, run, conn, direction, method, url, status, ms, req, resp):
    pct = float(db.setting(c, 'int_trace_pct') or 100)
    import random
    if status and status < 400 and random.random() * 100 >= pct:
        return
    cut = int(db.setting(c, 'int_trace_max') or 4000)
    url, req, resp = scrub(url), scrub(req), scrub(resp)          # 追踪里不留密码、令牌（登录请求、地址里的 key=）
    row = {'job': job, 'run': run, 'connector': conn, 'direction': direction, 'method': method, 'url': (url or '')[:190], 'status': status,
           'ms': int(ms), 'request': (req or '')[:cut], 'response': (resp or '')[:cut], 'time': db.clock.now()}
    if getattr(_buf, 'rows', None) is not None:
        _buf.rows.append(row)
    else:
        db.insert(c, 'int_message', row, raw=True)


# ───────────────────────── 连接器 / 操作 ─────────────────────────
def _ssl_ctx(c, conn):
    if not conn.get('cert'):
        return None
    cert = db.get(c, 'int_cert', conn['cert'])
    if not cert or not cert.get('pem'):
        return None
    ctx = ssl.create_default_context()
    with tempfile.NamedTemporaryFile('w', suffix='.pem', delete=False) as f:
        f.write(cert['pem'])
    try:
        ctx.load_cert_chain(f.name)
    finally:
        os.unlink(f.name)
    return ctx


def _http(c, conn, method, path, query=None, body=None, timeout=15, headers=None):
    cfg, sec = _j(conn.get('config'), {}), _j(conn.get('secret'), {})
    url = (cfg.get('base_url') or cfg.get('url') or '').rstrip('/') + ('/' + path.lstrip('/') if path else '')
    if query:
        url += ('&' if '?' in url else '?') + urllib.parse.urlencode(query)
    h = {'Accept': 'application/json', **(cfg.get('headers') or {}), **(headers or {})}
    auth_t = cfg.get('auth') or 'none'
    if auth_t == 'basic':
        h['Authorization'] = 'Basic ' + base64.b64encode(f"{sec.get('user', '')}:{sec.get('password', '')}".encode()).decode()
    elif auth_t == 'bearer':
        h['Authorization'] = 'Bearer ' + str(sec.get('token') or '')
    elif auth_t == 'header':
        h[sec.get('header') or 'X-API-Key'] = str(sec.get('value') or '')
    data = None
    if body is not None:
        data = (body if isinstance(body, str) else json.dumps(body, ensure_ascii=False, default=str)).encode('utf-8')
        h['Content-Type'] = 'application/json; charset=utf-8'
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_ctx(c, conn)) as r:   # noqa: S310  （地址由管理员配置）
            raw = r.read(5_000_000).decode('utf-8', 'replace')
            return r.status, raw, (time.time() - t0) * 1000, url
    except urllib.error.HTTPError as ex:
        return ex.code, ex.read(20000).decode('utf-8', 'replace'), (time.time() - t0) * 1000, url


def test_connector(c, conn) -> tuple:
    cfg = _j(conn.get('config'), {})
    t = conn.get('ctype')
    try:
        if t in ('rest', 'webhook'):
            st, _, ms, url = _http(c, conn, 'GET' if t == 'rest' else 'POST', cfg.get('test_path') or '', body=None if t == 'rest' else {'event': 'ping'}, timeout=8)
            return st < 500, _tr('HTTP {s}，{m} ms', s=st, m=int(ms))
        if t == 'file':
            d = cfg.get('dir') or ''
            if not os.path.isdir(d):
                return False, _tr('目录不存在：{d}', d=d)
            p = os.path.join(d, '.mom_write_test')
            open(p, 'w').write('ok')
            os.remove(p)
            return True, _tr('目录可读写：{n} 个文件', n=len(os.listdir(d)))
        if t == 'db':
            eng = sa.create_engine(cfg['url'], pool_pre_ping=True)
            with eng.connect() as x:
                x.execute(sa.text('SELECT 1'))
            eng.dispose()
            return True, _tr('数据库连通')
    except Exception as ex:   # noqa: BLE001
        return False, str(ex)[:300]
    return False, _tr('不支持的连接器类型')


def body_of(op, vars_=None):
    """请求体模板 → 请求体（值里的 {{变量}} 替换掉）；模板不是合法 JSON 时抛 RuntimeError（不再静默发空请求体）。"""
    tpl = op.get('body_tpl')
    if isinstance(tpl, str):
        if not tpl.strip():
            return None
        try:
            tpl = json.loads(tpl)
        except ValueError as ex:
            raise RuntimeError(_tr('请求体模板不是合法 JSON：{e}', e=str(ex)[:120]))
    return _deep(tpl, vars_ or {})


# ── 幂等键：渲染后的键成功提交过一次，以后同一个键不再提交（记在 int_sent，job = idem:操作编码） ──
_READS = ('GET', 'SQL', 'READ')


def idem_key(op, vars_) -> str:
    if not op.get('idem_key') or (op.get('method') or 'GET') in _READS:
        return ''
    v = render(str(op['idem_key']), vars_ or {})
    return '' if v is None else str(v).strip()[:500]


def _idem_job(op):
    return ('idem:' + str(op.get('code') or op.get('id')))[:60]


def _idem_done(c, op, key) -> bool:
    st = _sent_t()
    h = hashlib.sha256(key.encode('utf-8')).hexdigest()
    return c.execute(sa.select(st.c.id).where((st.c.job == _idem_job(op)) & (st.c.hash == h)).limit(1)).first() is not None


def _idem_mark(c, op, key, result):
    if result == 'sent':
        st = _sent_t()
        c.execute(st.insert().values(job=_idem_job(op), rid=op.get('id'), hash=hashlib.sha256(key.encode('utf-8')).hexdigest(), sent_at=db.clock.now()))
    if getattr(_buf, 'idem', None) is not None:          # 作业运行记录的明细里带上（detail.idem）
        _buf.idem.append({'op': op.get('code'), 'key': key, 'result': result})


def call_op(c, op, vars_, job='', run=None) -> object:
    """执行一个连接器操作，返回结果（REST：按 resp_path 取出；SQL：行列表；读文件：记录列表；写文件：文件名）。失败抛 RuntimeError。
    写操作配了幂等键：同一个键已经成功提交过就不再提交，返回 {skipped: True, idem_key}；请求头带 Idempotency-Key。"""
    conn = db.get(c, 'int_connector', op['connector'])
    if not conn or conn.get('status') != 'active':
        raise RuntimeError(_tr('连接器不可用'))
    m = op.get('method') or 'GET'
    path = render(op.get('path') or '', vars_)
    cfg = _j(conn.get('config'), {})
    t0 = time.time()
    ik = idem_key(op, vars_)
    if ik and _idem_done(c, op, ik):
        _trace(c, job, run, conn['code'], 'out', m, str(path or ''), None, 0, _tr('幂等键 {k} 已成功提交过，跳过', k=ik), '')
        _idem_mark(c, op, ik, 'skipped')
        return {'skipped': True, 'idem_key': ik}
    if m == 'SQL':
        sql = str(path).strip()
        if not re.match(r'(?is)^\s*(select|with)\b', sql) or ';' in sql.rstrip(';'):
            raise RuntimeError(_tr('数据库连接器只允许单条 SELECT 查询'))
        eng = sa.create_engine(cfg['url'])
        try:
            with eng.connect() as x:
                rows = [dict(r) for r in x.execute(sa.text(sql), {k: v for k, v in (vars_ or {}).items() if isinstance(v, (str, int, float))}).mappings()]
        finally:
            eng.dispose()
        _trace(c, job, run, conn['code'], 'in', 'SQL', sql, 200, (time.time() - t0) * 1000, sql, json.dumps(rows[:20], default=str, ensure_ascii=False))
        return rows
    if m in ('READ', 'WRITE'):
        d = cfg.get('dir') or ''
        if m == 'WRITE':
            name = str(path or 'export-{{now}}.json')
            name = render(name, {**vars_, 'now': db.clock.now().strftime('%Y%m%d-%H%M%S')})
            fp = os.path.join(d, os.path.basename(name))
            data = vars_.get('records') or []
            if fp.lower().endswith('.csv'):
                cols = sorted({k for r in data for k in r})
                with open(fp, 'w', encoding='utf-8-sig', newline='') as f:
                    w = csv.DictWriter(f, fieldnames=cols)
                    w.writeheader()
                    w.writerows(data)
            else:
                with open(fp, 'w', encoding='utf-8') as f:
                    json.dump(data, f, ensure_ascii=False, default=str, indent=1)
            _trace(c, job, run, conn['code'], 'out', 'WRITE', fp, 200, (time.time() - t0) * 1000, json.dumps(data[:5], default=str, ensure_ascii=False), fp)
            if ik:
                _idem_mark(c, op, ik, 'sent')
            return fp
        pat = str(path or '*.json')
        rx = re.compile('^' + re.escape(pat).replace(r'\*', '.*') + '$', re.I)
        files = sorted(f for f in os.listdir(d) if rx.match(f))
        out = []
        done = os.path.join(d, 'processed')
        os.makedirs(done, exist_ok=True)
        for fn in files:
            fp = os.path.join(d, fn)
            if fn.lower().endswith('.csv'):
                with open(fp, encoding='utf-8-sig') as f:
                    out += list(csv.DictReader(f))
            else:
                with open(fp, encoding='utf-8') as f:
                    v = json.load(f)
                out += v if isinstance(v, list) else [v]
            os.replace(fp, os.path.join(done, fn))
        _trace(c, job, run, conn['code'], 'in', 'READ', d, 200, (time.time() - t0) * 1000, ', '.join(files), json.dumps(out[:5], default=str, ensure_ascii=False))
        return out
    body = body_of(op, vars_) if op.get('body_tpl') else (vars_.get('records') if m in ('POST', 'PUT', 'PATCH') and 'records' in vars_ else None)
    q = _deep(_j(op.get('query'), {}), vars_)
    tries = max(1, int(op.get('retries') or 1))
    last = None
    for i in range(tries):
        st, raw, ms, url = _http(c, conn, m, path, q, body, timeout=int(op.get('timeout_s') or 15), headers={'Idempotency-Key': ik} if ik else None)
        _trace(c, job, run, conn['code'], 'out', m, url, st, ms, json.dumps(body, default=str, ensure_ascii=False) if body is not None else '', raw)
        if st < 500:
            break
        last = st
        time.sleep(min(2 ** i, 4))
    if st >= 400:
        raise RuntimeError(_tr('HTTP {s}：{b}', s=st if last is None else last, b=raw[:300]))
    if ik:
        _idem_mark(c, op, ik, 'sent')
    try:
        res = json.loads(raw) if raw else None
    except ValueError:
        res = raw
    for k in [x for x in (op.get('resp_path') or '').split('.') if x]:
        res = res.get(k) if isinstance(res, dict) else None
    return res


# ───────────────────────── 证书 ─────────────────────────
def parse_cert(pem: str) -> dict:
    with tempfile.NamedTemporaryFile('w', suffix='.pem', delete=False) as f:
        f.write(pem)
    try:
        info = ssl._ssl._test_decode_cert(f.name)   # noqa: SLF001
    finally:
        os.unlink(f.name)
    flat = lambda seq: ', '.join(f'{k}={v}' for part in seq for k, v in part)  # noqa: E731
    from email.utils import parsedate_to_datetime
    na = parsedate_to_datetime(info['notAfter'].replace('GMT', '+0000')) if info.get('notAfter') else None
    return {'subject': flat(info.get('subject') or ())[:190], 'issuer': flat(info.get('issuer') or ())[:190], 'not_after': na.replace(tzinfo=None) if na else None}


def cert_remind() -> int:
    n = 0
    with db.engine.begin() as c:
        now = db.clock.now()
        for r in db.rows(c, 'int_cert'):
            if r.get('status') != 'active' or not r.get('not_after'):
                continue
            left = (r['not_after'] - now).days
            if left > int(r.get('remind_days') or 30) or (r.get('reminded_at') and (now - r['reminded_at']).days < 7):
                continue
            db.insert(c, 'notice', {'title': _tr('证书“{n}”{d}', n=r['name'], d=_tr('已过期') if left < 0 else _tr('还有 {k} 天到期', k=left))[:190], 'content': r.get('subject') or '',
                                    'to_role': r.get('owner_role') or 'admin', 'channel': 'inbox', 'level': 'error' if left < 7 else 'warn', 'link': '/e/int_cert',
                                    'source': _tr('集成中心'), 'read': False, 'time': now}, raw=True)
            db.update(c, 'int_cert', r['id'], {'reminded_at': now}, raw=True)
            n += 1
    return n


# ───────────────────────── 映射 / 转换 ─────────────────────────
def apply_transform(c, code, value, rec):
    from ..rules import formula as FX
    t = db.get(c, 'int_transform', code=code)
    if not t:
        raise RuntimeError(_tr('没有转换规则 {c}', c=code))
    cfg = _j(t.get('config'), {})
    if t['kind'] == 'map':
        m = cfg.get('map') or {}
        return m.get(str(value), cfg.get('default', value))
    if t['kind'] == 'unit':
        return None if value in (None, '') else float(value) * float(cfg.get('factor') or 1)
    return FX.evaluate(cfg.get('expr') or 'value', rec=rec, vars={'value': value}, c=c)


def map_record(c, mapping, rec):
    """按对象映射把一条记录转成目标结构；没有映射 = 原样（去掉内部列）。"""
    from ..rules import formula as FX
    if not mapping:
        return {k: db.jsonable(v) for k, v in rec.items() if k not in ('ext',)}
    out = {}
    for f in _j(mapping.get('fields'), []) or []:
        dst = f.get('dst')
        if not dst:
            continue
        if f.get('expr'):
            v = FX.evaluate(f['expr'], rec=rec, c=c)
        else:
            v = rec.get(f.get('src'))
        if f.get('transform'):
            v = apply_transform(c, f['transform'], v, rec)
        cur = out
        ks = dst.split('.')
        for k in ks[:-1]:
            cur = cur.setdefault(k, {})
        cur[ks[-1]] = db.jsonable(v)
    return out


# ───────────────────────── 作业 ─────────────────────────
ERP_UPSERT = ('material', 'customer', 'supplier', 'bom', 'sales_order', 'purchase_order', 'work_order')


def generic_upsert(c, entity, data):
    """别的对象：按编码（code）有就改、没有就建；只写实体里有的字段。"""
    from ..schema import BY_NAME
    e = BY_NAME.get(entity)
    if not e:
        raise RuntimeError(_tr('没有这个实体：{e}', e=entity))
    names = {f.name for f in e.fields}
    row = {k: v for k, v in data.items() if k in names and k not in ('id', 'created_at', 'updated_at')}
    code = row.get('code')
    cur = db.get(c, entity, code=code) if code and 'code' in names else None
    if cur:
        db.update(c, entity, cur['id'], row)
        return 'updated', cur['id']
    return 'created', db.insert(c, entity, row)

def _hash(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()


def _sent_t():
    from ..schema import metadata
    return metadata.tables['int_sent']


def _rows_for_export(c, job):
    from ..rules import formula as FX
    from ..schema import TABLES
    ent = job.get('entity')
    if ent not in TABLES:
        raise RuntimeError(_tr('没有这个实体：{e}', e=ent))
    t = TABLES[ent]
    q = sa.select(t)
    wf = job.get('watermark_field') or 'updated_at'
    if job.get('incremental') and job.get('watermark') and wf in t.c:
        wm = db.parse_dt(job['watermark']) if isinstance(t.c[wf].type, (sa.DateTime, sa.Date)) else job['watermark']
        q = q.where(t.c[wf] >= wm)          # 同一秒里的改动不漏；没变的靠内容摘要去重
    rows = [dict(r) for r in c.execute(q.order_by(t.c[wf] if wf in t.c else t.c.id, t.c.id).limit(int(job.get('batch') or 200) * 20)).mappings()]
    if job.get('filter'):
        rows = [r for r in rows if FX._bool(FX.evaluate(job['filter'], rec=r, entity=ent, c=c))]
    return rows, wf


def run_job(job_id, user=None, attempt=1) -> dict:
    """运行一次作业（在自己的事务里），记运行记录；失败按退避安排重试，次数用完转人工并通知。"""
    with db.engine.begin() as c:
        job = db.get(c, 'int_job', job_id)
        rid = db.insert(c, 'int_run', {'job': job['code'], 'kind': job['kind'], 'started': db.clock.now(), 'status': 'running', 'attempt': attempt,
                                       'by': (user or {}).get('username') or 'system', 'total': 0, 'ok': 0, 'failed': 0}, raw=True)
    detail, total, ok_n, failed, err, new_wm = {}, 0, 0, 0, '', None
    _buf.rows, _buf.idem = [], []
    try:
        with db.engine.begin() as c:
            job = db.get(c, 'int_job', job_id)
            mapping = db.get(c, 'int_mapping', job['mapping']) if job.get('mapping') else None
            op = db.get(c, 'int_operation', job['operation']) if job.get('operation') else None
            if job['kind'] == 'export':
                rows, wf = _rows_for_export(c, job)
                st = _sent_t()
                sent = {r.rid: r.hash for r in c.execute(sa.select(st.c.rid, st.c.hash).where(st.c.job == job['code']))}
                todo = []
                for r in rows:
                    payload = map_record(c, mapping, r)
                    h = _hash(payload)
                    if sent.get(r['id']) == h:            # 去重：内容没变就不再推
                        continue
                    todo.append((r, payload, h))
                total = len(todo)
                bs = max(1, int(job.get('batch') or 200))
                for i in range(0, len(todo), bs):
                    chunk = todo[i:i + bs]
                    try:
                        call_op(c, op, {'records': [p for _, p, _ in chunk], 'job': job['code']}, job['code'], rid)
                        for r, _, h in chunk:
                            c.execute(st.delete().where((st.c.job == job['code']) & (st.c.rid == r['id'])))
                            c.execute(st.insert().values(job=job['code'], rid=r['id'], hash=h, sent_at=db.clock.now()))
                        ok_n += len(chunk)
                    except Exception as ex:   # noqa: BLE001
                        failed += len(chunk)
                        err = str(ex)[:1000]
                if rows and wf in rows[-1] and not failed:
                    new_wm = db.jsonable(max(r[wf] for r in rows if r.get(wf) is not None)) if any(r.get(wf) for r in rows) else None
                if job.get('reconcile_op') and not failed:
                    rop = db.get(c, 'int_operation', code=job['reconcile_op'])
                    tgt = call_op(c, rop, {'job': job['code']}, job['code'], rid) if rop else None
                    from ..schema import TABLES
                    src_n = c.execute(sa.select(sa.func.count()).select_from(TABLES[job['entity']])).scalar() or 0
                    tgt_n = int(tgt if isinstance(tgt, (int, float)) else (tgt or {}).get('count', 0) if isinstance(tgt, dict) else len(tgt or []))
                    diff = abs(src_n - tgt_n) * 100 / max(src_n, 1)
                    detail['reconcile'] = {'source': src_n, 'target': tgt_n, 'diff_pct': round(diff, 2)}
                    if diff > float(job.get('tolerance') or 0):
                        err = _tr('对账不平：本地 {a} 条，目标 {b} 条（差 {d}%）', a=src_n, b=tgt_n, d=round(diff, 2))
                        failed = failed or 1
            elif job['kind'] == 'import':
                recs = call_op(c, op, {'job': job['code'], 'watermark': job.get('watermark')}, job['code'], rid) or []
                if isinstance(recs, dict):
                    recs = [recs]
                total = len(recs)
                from ..erp import integration
                errs = []
                for rec in recs[: max(1, int(job.get('batch') or 200)) * 50]:
                    data = map_record(c, mapping, rec) if mapping else dict(rec)
                    try:
                        with c.begin_nested():
                            if job['entity'] in ERP_UPSERT:
                                integration.upsert(c, job['entity'], data, system='int:' + job['code'], user=user)
                            else:
                                generic_upsert(c, job['entity'], data)
                        ok_n += 1
                    except Exception as ex:   # noqa: BLE001
                        failed += 1
                        errs.append({'record': {k: data.get(k) for k in list(data)[:6]}, 'error': str(getattr(ex, 'detail', ex))[:300]})
                detail['errors'] = errs[:100]
                err = errs[0]['error'] if errs else ''
                wf = job.get('watermark_field')
                if wf and recs and any(wf in r for r in recs):
                    new_wm = str(max(str(r.get(wf)) for r in recs if r.get(wf) is not None))
            elif job['kind'] == 'call':
                res = call_op(c, op, {'job': job['code']}, job['code'], rid)
                total = ok_n = 1
                detail['result'] = res if isinstance(res, (dict, list, str, int, float)) else str(res)
            elif job['kind'] == 'flow':
                fl = db.get(c, 'int_flow', job['flow'])
                res = run_flow(c, fl, {}, job['code'], rid)
                total = ok_n = 1
                detail['result'] = res
    except Exception as ex:   # noqa: BLE001
        err = str(getattr(ex, 'detail', ex))[:1000]
        failed = failed or max(total, 1)
    if getattr(_buf, 'idem', None):
        detail['idem'] = _buf.idem[:100]          # 本次用到的幂等键：sent 已提交 / skipped 提交过、跳过
    _buf.idem = None
    status = 'ok' if not failed else ('partial' if ok_n else 'fail')
    with db.engine.begin() as c:
        job = db.get(c, 'int_job', job_id)
        upd = {'ended': db.clock.now(), 'total': total, 'ok': ok_n, 'failed': failed, 'status': status, 'error': err or None, 'detail': detail}
        if status != 'ok':
            if attempt < int(job.get('retries') or 0) + 1:
                upd.update(status='retrying', next_retry=db.clock.now() + timedelta(minutes=BACKOFF_MIN[min(attempt - 1, len(BACKOFF_MIN) - 1)]))
            else:
                upd['status'] = 'manual'
                db.insert(c, 'notice', {'title': _tr('集成作业“{n}”失败，已转人工：{e}', n=job['name'], e=(err or '')[:80])[:190], 'content': err or '',
                                        'to_role': job.get('notify_role') or 'admin', 'channel': 'inbox', 'level': 'error', 'link': '/e/int_run?f_status=manual',
                                        'source': _tr('集成中心'), 'read': False, 'time': db.clock.now()}, raw=True)
        db.update(c, 'int_run', rid, upd, raw=True)
        for m in _buf.rows or []:
            db.insert(c, 'int_message', m, raw=True)
        _buf.rows = None
        jupd = {'last_run': db.clock.now(), 'last_status': upd['status']}
        if new_wm is not None and status == 'ok':
            jupd['watermark'] = str(new_wm)
        db.update(c, 'int_job', job_id, jupd, raw=True)
    return {'run': rid, 'status': upd['status'], 'total': total, 'ok': ok_n, 'failed': failed, 'error': err}


def run_flow(c, fl, vars_, job='', run=None):
    """API 编排：按步骤调用操作；input 里以 = 开头的值按公式算（可引用前面步骤保存的结果：a.id）。"""
    from ..rules import formula as FX
    ctx = {**(_j(fl.get('vars'), {}) or {}), **(vars_ or {})}
    out = None
    for i, st in enumerate(_j(fl.get('steps'), []) or [], 1):
        op = db.get(c, 'int_operation', code=st.get('op'))
        if not op:
            raise RuntimeError(_tr('第 {i} 步：没有操作 {o}', i=i, o=st.get('op')))
        inp = {}
        for k, v in (st.get('input') or {}).items():
            inp[k] = FX.evaluate(v[1:], vars={**ctx, 'vars': ctx}, c=c) if isinstance(v, str) and v.startswith('=') else render(v, ctx)
        out = call_op(c, op, {**ctx, **inp}, job, run)
        if st.get('save'):
            ctx[st['save']] = out
    return out


def due_jobs() -> int:
    """后台：到点的作业、到点的重试。"""
    now = db.clock.now()
    todo = []
    with db.engine.connect() as c:
        for j in db.rows(c, 'int_job'):
            if j.get('status') != 'active' or not int(j.get('every_min') or 0):
                continue
            if not j.get('last_run') or (now - j['last_run']).total_seconds() >= int(j['every_min']) * 60:
                todo.append((j['id'], 1))
        from ..schema import TABLES
        rt = TABLES['int_run']
        for r in c.execute(sa.select(rt).where((rt.c.status == 'retrying') & (rt.c.next_retry <= now))).mappings():
            j = db.get(c, 'int_job', code=r['job'])
            if j:
                todo.append((j['id'], (r['attempt'] or 1) + 1, r['id']))
    for t in todo:
        if len(t) == 3:
            with db.engine.begin() as c:
                db.update(c, 'int_run', t[2], {'status': 'resolved', 'error': _tr('已重试（见下一条记录）')}, raw=True)
        run_job(t[0], attempt=t[1])
    return len(todo)


def retry_run(c, row, user):
    j = db.get(c, 'int_job', code=row['job'])
    if not j:
        raise HTTPException(404, _tr('作业不存在'))
    db.update(c, 'int_run', row['id'], {'status': 'resolved'}, raw=True)
    return j['id']


# ───────────────────────── 失败原因分析 ─────────────────────────
def failure_analysis(c, days=30) -> dict:
    from ..schema import TABLES
    rt, at = TABLES['int_run'], TABLES['api_call_log']
    since = db.clock.now() - timedelta(days=days)
    sig = lambda s: re.sub(r'\d+', '#', re.sub(r'["\'][^"\']{0,80}["\']', '"…"', (s or '').strip()))[:120]  # noqa: E731
    groups, trend = Counter(), defaultdict(Counter)
    for r in c.execute(sa.select(rt.c.job, rt.c.error, rt.c.started).where((rt.c.started >= since) & rt.c.status.in_(('fail', 'partial', 'manual', 'retrying')))):
        k = ('job', r.job, sig(r.error))
        groups[k] += 1
        trend[r.started.strftime('%m-%d')][k[0]] += 1
    for r in c.execute(sa.select(at.c.app, at.c.path, at.c.status, at.c.error, at.c.time).where((at.c.time >= since) & (at.c.status >= 400))):
        k = ('api', r.app, f'{r.status} {sig(r.error)}')
        groups[k] += 1
        trend[r.time.strftime('%m-%d')]['api'] += 1
    return {'groups': [{'source': k[0], 'who': k[1], 'reason': k[2], 'count': n} for k, n in groups.most_common(50)],
            'trend': [{'day': d, 'job': v.get('job', 0), 'api': v.get('api', 0)} for d, v in sorted(trend.items())]}
