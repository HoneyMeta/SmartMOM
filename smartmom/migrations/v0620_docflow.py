"""单据转换：单据关系（doc_link）、单据生成异常（doc_exception）、转换规则参数（doc_rule_cfg）。表按 schema_docflow.py 建。"""
TITLE = '单据转换：单据关系 / 生单异常 / 转换规则参数'


def up(op):
    from ..schema_docflow import ENTITIES_DOCFLOW
    for e in ENTITIES_DOCFLOW:
        op.create_table(e.name)
    op.create_index('ix_doc_link_src', 'doc_link', ['src_entity', 'src_id'])
    op.create_index('ix_doc_link_tgt', 'doc_link', ['tgt_entity', 'tgt_id'])
    op.create_index('ix_doc_link_src_line', 'doc_link', ['rule', 'src_line'])
