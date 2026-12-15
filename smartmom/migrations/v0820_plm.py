"""研发与工艺（plm）：设计 BOM、物料版本、特殊特性库与设计特殊特性、工艺分类、工序资源、开模申请、模具成本、试模验收与问题、
特性库与特性值、配置 BOM、产品变体、受限物质、材料成分申报、物质合规校验、标准法规、认证资料、项目阶段模板、项目阶段与任务、需求管理。

新表按 schema_plm.py 建；工序补工艺分类、物料补当前版本、项目补阶段模板 / 进度 / 当前阶段；内置角色补权限。
"""
from datetime import datetime

import sqlalchemy as sa

TITLE = '研发与工艺：设计 BOM / 物料版本 / 特殊特性 / 工序资源 / 模具开发 / 产品配置 / 物质合规 / 认证 / 研发项目与需求'

ADD_COLS = {
    'process': ['proc_category'],
    'material': ['plm_rev'],
    'project': ['stage_tpl', 'progress', 'cur_stage'],
}


def up(op):
    from ..schema_plm import ENTITIES_PLM
    for e in ENTITIES_PLM:
        op.create_table(e.name)
    for t, cols in ADD_COLS.items():
        for col in cols:
            op.add_column(t, col)
    op.create_index('ix_plm_decl_mat', 'plm_declaration', ['material', 'status'])
    op.run(_grant, '内置角色补上研发与工艺覆盖的权限')


def _grant(conn):
    from ..schema import role_t
    from ..schema_plm import ROLE_GRANTS
    now = datetime.now().replace(microsecond=0)
    for code, add in ROLE_GRANTS.items():
        r = conn.execute(sa.select(role_t.c.id, role_t.c.perms, role_t.c.builtin).where(role_t.c.code == code)).first()
        if r is None or not r.builtin:
            continue
        cur = list(r.perms or [])
        new = cur + [p for p in add if p not in cur]
        if new != cur:
            conn.execute(role_t.update().where(role_t.c.id == r.id).values(perms=new, updated_at=now))
