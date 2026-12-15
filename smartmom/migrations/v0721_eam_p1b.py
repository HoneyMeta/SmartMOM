"""设备运维与健康（一期补充）：标准作业库——知识库的作业指导书补作业类型、适用设备模型、标准工时、备件定额、安全要求、检查项。"""
TITLE = '设备运维与健康（一期补充）：标准作业库字段'

ADD_COLS = {'kb_doc': ['sop_type', 'sop_template', 'std_hours', 'spare_quota', 'safety_req', 'check_items']}


def up(op):
    for t, cols in ADD_COLS.items():
        for col in cols:
            op.add_column(t, col)
