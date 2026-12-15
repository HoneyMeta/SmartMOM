"""幂等键（请求头 Idempotency-Key，参考 IETF draft-ietf-httpapi-idempotency-key-header）：带数量的仓储写操作在网络重试、重复提交时只记一次账。

  客户端（web/src/api.ts）：按 /api/meta 的 idem 清单，每次提交生成一个键；网络失败（或网关 502 / 503 / 504）重试时沿用同一个键。
  服务端：在业务写入的同一个事务里第一步登记 “键 + 用户 + 请求摘要（方法、路径、请求体）”，执行完把结果存上，一起提交：
    同键同内容  → 不再执行，直接返回第一次的结果（响应头 Idempotent-Replayed: true）
    同键不同内容 → 409
    第一次执行失败（4xx / 异常）→ 事务回滚，登记也撤了，可以用同一个键再试
    同一个键的两个请求同时到：后到的在登记这一步等先到的提交（主键冲突），再按“同键同内容”返回第一次的结果
  不带键的请求照旧执行（老客户端、脚本、接口调用方）。登记保留 KEEP_DAYS 天，系统管理的后台循环每小时清一次过期的。

报工的幂等（services/gates.py：键放在请求体 idem_key，存在报工记录 report.idem_key 上）是“一次提交新建一条业务记录”，键跟着记录走；
这里的写操作多数不新建记录（上架确认、调入、领料改的是已有的任务 / 单据），有的一次写好几张表，所以另用一张表 idem_request 存键和结果。

清单（ACTIONS / CREATES / ROUTES）= 带数量的仓储写接口（审计见各项注释）：不管单据状态挡不挡得住顺序重复都加上 ——
状态挡得住的，重试拿到第一次的结果而不是“当前状态不能执行”；部分数量的（上架、调入、领料、扫码清点…）状态挡不住，只能靠键；
状态检查没有行锁，PostgreSQL 上同一请求的两次并发（客户端超时重试时第一次还在执行）会都通过，键把它们串起来。
"""
import hashlib
import json
import re
from datetime import timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from . import compat, db
from .i18n import _tr

HEADER = 'Idempotency-Key'
KEEP_DAYS = 7

# 实体动作 POST /api/e/<实体>/<id>/do/<动作>
ACTIONS = {
    # 仓储单据过账（执行状态挡住顺序重复，见 wm/docs.once_of）、红冲（原单记红冲单号挡住）、初始库存单审核
    *((e, 'post') for e in ('wm_prod_in', 'wm_misc_in', 'wm_misc_out', 'wm_scrap', 'wm_move', 'wm_adjust', 'wm_status_conv', 'wm_assembly', 'wm_attr_change',
                            'wm_count_adj')),
    ('wm_misc_in', 'red'), ('wm_misc_out', 'red'), ('wm_transfer', 'red'), ('wm_init', 'approve'),
    # 调拨：调出（在途进度挡住）；调入 / 在途损耗 / 在途差异可以部分数量，状态挡不住
    ('wm_transfer', 'out'), ('wm_transfer', 'in'), ('wm_transfer', 'loss'), ('wm_transit', 'diff'),
    # 作业：收货扫码清点（清点数量累加，挡不住）、收货完成、上架确认（可以部分上架，挡不住）、拣货确认、发货复核 / 装箱 / 发运、补货确认、搬运人工完成
    ('wm_rcv_task', 'scan'), ('wm_rcv_task', 'finish'), ('wm_putaway', 'confirm'), ('wm_pick', 'confirm'), ('wm_ship_task', 'check'), ('wm_ship_task', 'pack'),
    ('wm_ship_task', 'ship'), ('wm_replen', 'confirm'), ('wm_carry', 'manual_done'),
    # 寄售消耗结算（部分数量，挡不住）
    ('wm_special', 'consume_settle'),
    # 内置 ERP：采购收货过账、退供出库、销售发货过账、销售退货入库
    ('purchase_receipt', 'post'), ('supplier_return', 'ship'), ('supplier_return', 'wm_ship_lot'), ('delivery_order', 'post'), ('sales_return', 'receive'),
    ('sales_return', 'wm_inspect'), ('sales_return', 'wm_judge'),
    # 生产执行：用料清单领料（部分数量，挡不住）、物料申请发料、入库 / 退料申请执行、装车发运
    ('wo_bom', 'issue'), ('material_request', 'issue'), ('wms_request', 'execute'), ('ship_load', 'ship'),
    # 委外：委外单发出 / 收回（分批，挡不住）、发料单过账、回货入库、不良处置、退货出库、返工委外收货（分批，挡不住）
    ('outsource_order', 'send'), ('outsource_order', 'receive'), ('os_issue', 'post'), ('os_receipt', 'post'), ('os_dispose', 'execute'), ('os_return', 'ship'),
    ('os_return', 'wm_ship_lot'), ('os_rework', 'receive'),
}
# 新建即过账的记录 POST /api/e/<实体>：手工出入库记录、备件出入库（每次新建都记一笔，挡不住）
CREATES = {'stock_txn', 'spare_txn'}
# 专用接口（* = 一段路径参数）：按 BOM 领料、采购订单生成收货单、销售订单生成发货单、备件领用（都挡不住）；成品出库（零件状态挡住）
ROUTES = ('POST /api/production/issue_bom', 'POST /api/purchase/orders/*/receipt', 'POST /api/sales/orders/*/delivery', 'POST /api/spare/issue',
          'POST /api/warehouse/outbound')
_RX = [(r.split(' ', 1)[0], re.compile('^' + re.escape(r.split(' ', 1)[1]).replace(r'\*', '[^/]+') + '$')) for r in ROUTES]


def meta() -> dict:
    """给前端：哪些请求要带键（/api/meta 的 idem）。"""
    return {'header': HEADER, 'actions': sorted(f'{e}.{a}' for e, a in ACTIONS), 'creates': sorted(CREATES), 'routes': list(ROUTES)}


def covers_route(method, path) -> bool:
    return any(m == method.upper() and rx.match(path) for m, rx in _RX)


def key_of(request) -> str | None:
    if request is None:
        return None
    k = (request.headers.get(HEADER) or '').strip()
    if len(k) > 120:
        raise HTTPException(400, _tr('{h} 太长（最多 120 个字符）', h=HEADER))
    return k or None


def _who(user) -> str:
    return str((user or {}).get('username') or (user or {}).get('id') or '')[:80]


def fingerprint(method, path, body) -> str:
    return hashlib.sha256(json.dumps([method.upper(), path, body], ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


class Claim:
    """一次带键的提交：claim() 登记后返回；replay 不是 None = 重复的请求，直接返回它。"""

    def __init__(self, key, who, fp, replay=None):
        self.key, self.who, self.fp, self.replay = key, who, fp, replay

    def save(self, c, result):
        """执行成功：把结果存在登记上（和业务写入同一个事务）。返回 result。"""
        from .schema import idem_t
        c.execute(idem_t.update().where((idem_t.c.key == self.key) & (idem_t.c.username == self.who)).values(
            result=json.loads(json.dumps(result, ensure_ascii=False, default=lambda v: str(db.jsonable(v))))))
        return result


def claim(c, key, user, method, path, body) -> Claim | None:
    """业务事务里第一步调。没有键 → None（照旧执行）。第一次 → Claim（执行完调 .save）；重复 → Claim.replay = 第一次的结果。同键不同内容 → 409。"""
    if not key:
        return None
    from .schema import idem_t
    who, fp = _who(user), fingerprint(method, path, body)
    row = {'key': key, 'username': who, 'fp': fp, 'method': method.upper()[:10], 'path': path[:300], 'result': None, 'at': db.clock_wall()}
    if compat.insert_ignore(c, idem_t, [row], keys=['key', 'username']):
        return Claim(key, who, fp)
    r = c.execute(sa.select(idem_t.c.fp, idem_t.c.result).where((idem_t.c.key == key) & (idem_t.c.username == who))).first()
    if r is None:                   # 刚好被清理掉：当第一次（再登记一次）
        compat.insert_ignore(c, idem_t, [row], keys=['key', 'username'])
        return Claim(key, who, fp)
    if r[0] != fp:
        raise HTTPException(409, _tr('这个 {h} 已经用于另一个内容不同的请求，重新提交请换一个新的键', h=HEADER), headers={'X-Gate': 'idempotency'})
    return Claim(key, who, fp, replay=dict(r[1]) if isinstance(r[1], dict) else {'ok': True})


def route_claim(c, request, user, body) -> Claim | None:
    """专用接口（ROUTES）在业务事务里第一步调；请求不在清单里或没带键 → None。"""
    if request is None or not covers_route(request.method, request.url.path):
        return None
    return claim(c, key_of(request), user, request.method, request.url.path, body)


def done(c, ik, result):
    """执行成功：有登记就把结果存上。返回 result。"""
    return ik.save(c, result) if ik else result


def replayed(response):
    if response is not None:
        response.headers['Idempotent-Replayed'] = 'true'


def purge(days=KEEP_DAYS) -> int:
    from .schema import idem_t
    with db.engine.begin() as c:
        return c.execute(idem_t.delete().where(idem_t.c.at < db.clock_wall() - timedelta(days=days))).rowcount or 0
