"""质量体系（qms）一期：检验标准基础档案、抽样方案 / 宽严转换 / 跳检、严重度规则、缺陷原因 / 后果、处理方式、问题分类、时限与通知规则、
让步会签路由与让步接收、保修、经验教训、审核与不符合项、管理评审、质量指标 / 目标、质量成本、记分卡、检验业务组 / 计划、预警规则、测量触发、
录入位置、4M 变更类型、NPI 阶段、PPAP 等级、记录控制、培训、过程能力、防错、应急计划、风险、产品安全、召回、法规符合性、CSR 文件、供应商绩效。

新表按 schema_qms_ext.ENTITIES_QMS 建；已有实体（检验模板 / 项目 / 记录、不合格品、缺陷代码、8D、SCAR、ECN、分层审核、PFMEA、控制计划、CSR、
人员技能、供应商、4M 变更）按 schema_qms_ext.EXT 补列；内置角色补上 qms 模块的写权限。
"""
from datetime import datetime

import sqlalchemy as sa

TITLE = '质量体系一期：检验标准 / 抽样 / 规则 / 让步 / 审核 / 培训 / 指标 / 成本 / 测量触发'


def up(op):
    from ..schema_qms_ext import ENTITIES_QMS, EXT
    for e in ENTITIES_QMS:
        op.create_table(e.name)
    for t, fields in EXT.items():
        for f in fields:
            op.add_column(t, f.name)
    op.create_index('ix_measure_trigger_log_rule_t', 'measure_trigger_log', ['rule', 't'])
    op.run(_grant, '内置角色补上质量体系（qms）的写权限')


def _grant(conn):
    from ..schema import role_t
    from ..schema_qms_ext import ROLE_GRANTS
    now = datetime.now().replace(microsecond=0)
    for code, add in ROLE_GRANTS.items():
        r = conn.execute(sa.select(role_t.c.id, role_t.c.perms, role_t.c.builtin).where(role_t.c.code == code)).first()
        if r is None or not r.builtin:
            continue
        cur = list(r.perms or [])
        new = cur + [p for p in add if p not in cur]
        if new != cur:
            conn.execute(role_t.update().where(role_t.c.id == r.id).values(perms=new, updated_at=now))
