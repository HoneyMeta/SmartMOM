"""ERP 对接器共用的部分：HTTP 调用、错误类型、仓库映射、事件分发。金蝶在 kingdee.py，用友 U8 / YonSuite 在 connectors.py。"""
import http.cookiejar
import json
import time
import urllib.error
import urllib.request

import sqlalchemy as sa

from .. import db
from ..i18n import _tr
from ..schema import TABLES


class ConnError(Exception):
    """对方系统明确拒绝，或者数据对不上：要人处理。"""


class ConnDown(ConnError):
    """连不上、超时、对方系统内部出错：不是数据的问题，等对方恢复后自动再试，不算进失败次数。"""


class Base:
    kind = ''
    ENDPOINTS: dict = {}
    OPTIONAL_PUSH: list = []              # 除默认的四种以外，还能回传哪些事件
    PULL: list = []                       # 默认拉哪些（空 = 用公共默认）
    MARKS = False                         # 增量拉取按 ERP 自己的时间往后接（pull 之后把看到的最大修改时间放在 self.mark）
    mark = None

    def __init__(self, row):
        self.row = row
        self.code = row['code']
        self.base = (row.get('base_url') or '').rstrip('/')
        self.cfg = row.get('config') or {}
        self.sec = row.get('secret') or {}
        self.timeout = float(self.cfg.get('timeout') or 60)
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.calls = []

    def ep(self, key):
        return (self.cfg.get('endpoints') or {}).get(key) or self.ENDPOINTS[key]

    def http(self, method, url, body=None, headers=None, timeout=None):
        data = json.dumps(body, ensure_ascii=False).encode('utf-8') if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={'Content-Type': 'application/json;charset=utf-8', **(headers or {})})
        t0 = time.time()
        try:
            with self.opener.open(req, timeout=timeout or self.timeout) as r:
                raw = r.read()
                code = r.status
        except urllib.error.HTTPError as ex:
            raw, code = ex.read(), ex.code
        except OSError as ex:
            raise ConnDown(_tr('连不上 {v}：{ex}', v=url.split("?")[0], ex=ex))
        self.calls.append({'url': url.split('?')[0], 'method': method, 'status': code, 'ms': int((time.time() - t0) * 1000)})
        try:
            j = json.loads(raw or b'null')
        except ValueError:
            cls = ConnDown if code >= 500 else ConnError
            raise cls(_tr('{v} 返回的不是 JSON（HTTP {code}）：{v2!r}', v=url.split("?")[0], code=code, v2=raw[:200]))
        if code >= 400:
            raise (ConnDown if code >= 500 else ConnError)(_tr('HTTP {code}：{v}', code=code, v=str(j)[:300]))
        return j

    def wh(self, mes_code):
        """MES 仓库 → ERP 仓库编码：对接配置的 wh_map 优先，其次仓库档案的「ERP 编码」，都没有就用 MES 的编码。"""
        m = self.cfg.get('wh_map') or {}
        if mes_code in m:
            return m[mes_code]
        t = TABLES['warehouse']
        if mes_code and 'erp_code' in t.c:
            with db.engine.connect() as c:
                e = c.execute(sa.select(t.c.erp_code).where(t.c.code == mes_code)).scalar()
            if e and str(e).strip():
                return str(e).strip()
        return mes_code

    def push(self, ev):
        fn = getattr(self, {'wo.completion': 'push_completion', 'wo.stocked': 'push_completion', 'delivery.posted': 'push_delivery', 'receipt.posted': 'push_receipt', 'stock.changed': 'push_stock',
                            'material.issued': 'push_issue', 'return.received': 'push_return', 'supplier_return.shipped': 'push_supplier_return'}.get(ev['event'], ''), None)
        if not fn:
            return {'skipped': ev['event']}
        return fn(ev['payload'] or {}, ev)
