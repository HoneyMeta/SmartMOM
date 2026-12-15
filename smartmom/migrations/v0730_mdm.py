"""主数据中心（mdm）：应用设置、班制 / 节假日 / 工厂日历 / 休息日 / 日历例外、组织 / 岗位 / 成本中心、工作中心、库区、制造 BOM / 替代方案 /
标准工时、检具 / 刀具类型与分类、停机原因、文档类型、客商分类、参考数据（国家 / 区划 / 证件 / 行业 / 时区 / 语言 / 海关编码 / 币种 / 汇率 / 税率 / 结算方式 /
付款条件 / 金融机构 / 银行账户 / 项目 / 事件载荷版本）、分发订阅 / 批次 / 明细、交叉引用、同步日志、结构同步、治理任务 / 例外 / 查重 / 合并 / 完整性检查。

新表按 schema_mdm.py 建；给已有档案补公共分组（md_*，已有记录回填 已发布 / 版本 1）和各自的扩展字段（有默认值的回填默认值）；内置角色补上新模块的写权限。
"""
from datetime import datetime

import sqlalchemy as sa

TITLE = '主数据中心：档案生命周期 / 应用设置 / 工厂日历与班制 / 组织岗位 / 工作中心库区 / 制造 BOM / 参考数据 / 分发同步 / 数据治理'


def up(op):
    from ..schema_mdm import ENTITIES_MDM, ENTITIES_REF, LC_EXISTING, _ext_fields, md_fields
    for e in ENTITIES_MDM + ENTITIES_REF:
        op.create_table(e.name)
    adds = {t: list(fs) for t, fs in _ext_fields().items()}
    for t in LC_EXISTING:
        adds.setdefault(t, []).extend(md_fields())
    for t, fs in adds.items():
        if not op.has_table(t):          # 号段在 v0810 / v0813 之前：那时才建的表（校验规则、事件目录）由它们按当前 schema 建，已含这些列
            continue
        for f in fs:
            op.add_column(t, f.name, backfill=f.default if f.default is not None else None)
    op.create_index('ix_mdm_dist_item_status_next', 'mdm_dist_item', ['status', 'next_try'])
    op.create_index('ix_mdm_xref_entity_system', 'mdm_xref', ['entity', 'system', 'ext_code'])
    op.create_index('ix_holiday_country_start', 'holiday', ['country', 'start'])
    op.run(_grant, '内置角色补上主数据中心模块的写权限')


def _grant(conn):
    from ..schema import role_t
    from ..schema_mdm import ROLE_GRANTS
    now = datetime.now().replace(microsecond=0)
    for code, add in ROLE_GRANTS.items():
        r = conn.execute(sa.select(role_t.c.id, role_t.c.perms, role_t.c.builtin).where(role_t.c.code == code)).first()
        if r is None or not r.builtin:
            continue
        cur = list(r.perms or [])
        new = cur + [p for p in add if p not in cur]
        if new != cur:
            conn.execute(role_t.update().where(role_t.c.id == r.id).values(perms=new, updated_at=now))
