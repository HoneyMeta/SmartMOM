"""业务配置中心：编码段类型、编码规则、打印模板、字典项、列表视图、统一身份认证。表按 schema_cfgcenter.py 建。"""
TITLE = '业务配置中心：编码规则 / 打印模板 / 字典 / 列表视图 / 统一身份认证'


def up(op):
    from ..schema_cfgcenter import ENTITIES_CFGCENTER
    for e in ENTITIES_CFGCENTER:
        op.create_table(e.name)
