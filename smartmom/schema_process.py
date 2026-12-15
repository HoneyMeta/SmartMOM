"""过程管理引擎（扫码工位）和看板的表结构。schema.py 在两处调用这里：

- extend(ENTITIES)：过程定义 / 步骤 / 行为 / 工位绑定 / 执行记录和看板定义——走通用增删改查，
  菜单在 制造运营基础平台 › 过程管理引擎维护（按业务域：生产 › 过程管理引擎）；
- define_tables(metadata)：不走通用增删改查的表：扫码会话（ps_session）。
"""
from .i18n import _tr
import sqlalchemy as sa

PS_TEMPLATE = {'scan_station': '扫码工位', 'custom': '自定义'}
PS_STATUS = {'active': '启用', 'inactive': '停用'}
PS_ON_NG = {'stay': '停在本步重扫', 'restart': '回到第一步', 'goto': '跳到指定步骤'}
PS_BEHAVIOR = {'find': '查找记录', 'check': '校验', 'create': '新建记录', 'update': '修改记录', 'notify': '通知', 'ng': '判 NG', 'composite': '组合'}
PS_RESULT = {'ok': 'OK', 'ng': 'NG', 'next': '下一步'}
BOARD_PERIOD = {'today': '今天', '7d': '近 7 天', '30d': '近 30 天', 'all': '全部'}


def extend(ENTITIES):
    from .schema import CODE, NAME, B, DT, E, EN, I, J, R, S, T
    M = _tr('主数据')
    ENTITIES += [
        # 过程定义：一个扫码工位（或别的过程页面）= 一串步骤；页面 /ps/run/<编码>（手机 / PDA：/m/ps/<编码>）
        E('ps_process', _tr('过程定义'), M, [CODE(_tr('过程编码')), NAME(_tr('过程名称')), EN('template', _tr('页面模板'), PS_TEMPLATE, default='scan_station'),
                                       EN('status', _tr('状态'), PS_STATUS, default='active'), S('loop_to', _tr('完成后回到'), hint=_tr('步骤键，空 = 第一步')),
                                       B('counters', _tr('显示计数'), default=True), B('sounds', _tr('声音提示'), default=True),
                                       J('display', _tr('信息栏')), J('on_ng', _tr('任一步 NG 时')), S('source', _tr('来源'), ro=True),
                                       T('desc', _tr('说明'))],
          children=[('ps_step', 'process'), ('ps_binding', 'process')], order='code'),
        E('ps_step', _tr('过程步骤'), M, [R('process', _tr('过程'), 'ps_process', req=True), I('seq', _tr('顺序'), default=1), S('key', _tr('步骤键'), req=True),
                                    S('name', _tr('步骤名称'), req=True), S('prompt', _tr('提示'), hint=_tr('可用 {变量.字段}，如 请上 {slot.material__label}')),
                                    R('behavior', _tr('行为'), 'ps_behavior', hint=_tr('先执行行为，再执行本步的动作')), J('ops', _tr('动作')), J('on_ng', _tr('NG 时')),
                                    EN('ng_policy', _tr('NG 后'), PS_ON_NG, default='stay'), S('ng_goto', _tr('NG 跳到'), list=False),
                                    S('next', _tr('下一步'), hint=_tr('步骤键，空 = 按顺序')), S('ok_text', _tr('OK 提示'), list=False), B('count', _tr('计数'), default=False)],
          order='seq', menu=False),
        E('ps_behavior', _tr('行为定义'), M, [CODE(_tr('行为编码')), NAME(_tr('行为名称')), EN('kind', _tr('类型'), PS_BEHAVIOR, default='composite'), J('ops', _tr('动作')),
                                        S('source', _tr('来源'), ro=True), T('desc', _tr('说明'))], order='code'),
        E('ps_binding', _tr('工位过程绑定'), M, [R('workstation', _tr('工位'), 'workstation'), R('process', _tr('过程'), 'ps_process', req=True), R('line', _tr('产线'), 'line'),
                                          B('active', _tr('启用'), default=True), S('remark', _tr('备注'))], order='-id'),
        E('ps_log', _tr('过程执行记录'), M, [R('process', _tr('过程'), 'ps_process'), R('workstation', _tr('工位'), 'workstation'), I('session', _tr('会话'), list=False),
                                       S('step', _tr('步骤')), S('value', _tr('扫码值'), search=True), EN('result', _tr('结果'), PS_RESULT), S('message', _tr('提示')),
                                       S('user', _tr('操作人')), DT('time', _tr('时间'))], internal=True, order='-id'),
        # 看板：KPI 指标卡 + 图表（都是报表数据集上的查询），定时刷新；页面 /board/<编码>
        E('board_def', _tr('看板定义'), M, [CODE(_tr('看板编码')), NAME(_tr('看板名称')), I('refresh_s', _tr('刷新间隔 s'), default=30),
                                       EN('period', _tr('默认时间范围'), BOARD_PERIOD, default='today'),
                                       J('tiles', _tr('指标卡')), J('charts', _tr('图表')), EN('status', _tr('状态'), PS_STATUS, default='active'),
                                       S('source', _tr('来源'), ro=True), T('desc', _tr('说明'))], order='code'),
    ]


T: dict[str, sa.Table] = {}


def define_tables(metadata):
    def t(name, *cols):
        T[name] = sa.Table(name, metadata, sa.Column('id', sa.Integer, primary_key=True, autoincrement=True), *cols)
    # 扫码会话（impl/procengine.py）：当前步骤、已解析的记录（变量）、计数
    t('ps_session', sa.Column('process', sa.Integer, index=True), sa.Column('workstation', sa.Integer), sa.Column('user', sa.String(80)),
      sa.Column('step', sa.String(40)), sa.Column('vars', sa.JSON), sa.Column('ok', sa.Integer), sa.Column('ng', sa.Integer),
      sa.Column('created_at', sa.DateTime), sa.Column('updated_at', sa.DateTime))
    return T
