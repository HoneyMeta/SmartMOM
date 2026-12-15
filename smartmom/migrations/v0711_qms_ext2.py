"""质量体系（qms）二期：样品类型、样品管理（留样 / 复审）、实验室检测能力 / 资质 / 委托试验、客户满意度调研。"""
TITLE = '质量体系二期：样品 / 实验室 / 客户满意度'


def up(op):
    from ..schema_qms_ext import ENTITIES_QMS2
    for e in ENTITIES_QMS2:
        op.create_table(e.name)
