"""生产执行（mes）：排班 / 技能 / 计件 / 交接、生产计划 / 暂停 / 工单变更 / 工序流转 / 生产批次 / 用料清单 / 入库退料申请 / 批次档案、
现场消息 / 协同日志、样品 / 客户遏制、开工预检 / 上料防错 / 防错装置与旁路、联系组 / 告警人员 / 安灯路由 / 通知、编号规则、料箱、物料分类 / 工站类别 /
工装类型、作业指导推送 / 阅读确认 / 工艺参数包、终端 / 激活码 / 版本 / 工牌 / 人脸库 / 登录记录、环境监测。

新表按 schema_mes_ext.py 建；给班组 / 车间 / 产线 / 工位 / 物料 / 模具 / 人员技能 / 工单工序 / 知识库补列；内置角色补上新模块的写权限。
"""
from datetime import datetime

import sqlalchemy as sa

TITLE = '生产执行：排班交接 / 派工流转批次 / 防错 / 安灯路由 / 料箱 / 终端 / 环境监测'

ADD_COLS = {
    'team': ['category', 'line', 'headcount', 'remark'],
    'workshop': ['area', 'manager', 'sort', 'enabled', 'remark'],
    'line': ['icon', 'sort', 'remark'],
    'workstation': ['workshop', 'category', 'limit_time', 'limit_min', 'tags'],
    'material': ['category'],
    'tooling': ['tooling_type', 'brand', 'model', 'stock_qty', 'avail_qty', 'next_maint_date'],
    'skill': ['cert_name', 'cert_no', 'cert_date', 'issuer', 'iatf', 'training', 'training_date'],
    'wo_op': ['dispatch', 'workstation', 'shift', 'tooling', 'sent_at', 'accepted_at', 'accepted_by', 'reject_reason', 'qty_terminated', 'inserted'],
    'kb_doc': ['esop_no', 'steps', 'language', 'esop_status', 'updated_by'],
}


def up(op):
    from ..schema_mes_ext import ENTITIES_MES
    for e in ENTITIES_MES:
        op.create_table(e.name)
    for t, cols in ADD_COLS.items():
        for col in cols:
            op.add_column(t, col)
    op.create_index('ix_shift_roster_day_team', 'shift_roster', ['day', 'team'])
    op.create_index('ix_feed_check_station_time', 'feed_check', ['station', 'time'])
    op.create_index('ix_env_reading_point_t', 'env_reading', ['point', 't'])
    op.run(_grant, '内置角色补上生产执行覆盖模块的写权限')


def _grant(conn):
    from ..schema import role_t
    from ..schema_mes_ext import ROLE_GRANTS
    now = datetime.now().replace(microsecond=0)
    for code, add in ROLE_GRANTS.items():
        r = conn.execute(sa.select(role_t.c.id, role_t.c.perms, role_t.c.builtin).where(role_t.c.code == code)).first()
        if r is None or not r.builtin:
            continue
        cur = list(r.perms or [])
        new = cur + [p for p in add if p not in cur]
        if new != cur:
            conn.execute(role_t.update().where(role_t.c.id == r.id).values(perms=new, updated_at=now))
