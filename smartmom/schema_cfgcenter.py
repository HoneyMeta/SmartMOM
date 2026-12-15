"""业务配置中心（编码与标准 / 界面配置）的实体：编码规则与编码段类型、打印模板与印章、字典（选项扩展）、列表视图、统一身份认证。
schema.py 在建表之前调用 extend(ENTITIES)。代码在 smartmom/cfgcenter；迁移 migrations/v0812_cfgcenter.py。
"""
from .i18n import _tr  # noqa: F401
from .schema import B, CODE, DT, E, EN, I, J, N, NAME, S, T  # noqa: F401  （schema 正在初始化：这里只取它已定义的辅助函数）

M = '配置中心'
ST = {'active': '启用', 'disabled': '停用'}
PAPER = {'A4': 'A4', 'A5': 'A5', 'letter': 'Letter', '80mm': '80 mm 小票'}
ORIENT = {'portrait': '纵向', 'landscape': '横向'}
SSO_T = {'oidc': 'OpenID Connect（OIDC）'}

ENTITIES_CFGCENTER = [
    E('code_seg_type', '编码段类型', M, [
        S('code', '类型', req=True, unique=True), NAME('名称'), S('params', '参数'), S('example', '示例'), S('description', '说明', list=False),
        B('builtin', '内置', ro=True)], order='code'),
    E('code_rule', '编码规则', M, [
        S('entity', '适用单据', req=True, unique=True, hint=_tr('实体名，如 purchase_order；每种单据一条')), NAME('规则名称'),
        J('segments', '编码段', hint=_tr('[{"type":"const","value":"PO"},{"type":"date","format":"yyMMdd"},{"type":"seq","width":3}]')),
        S('pattern_text', '规则预览', ro=True), S('sample', '示例单号', ro=True), S('reset', '流水归零', ro=True), EN('status', '状态', ST, default='active')],
      order='entity'),
    E('print_template', '打印模板', M, [
        S('entity', '单据', req=True, hint=_tr('实体名，如 purchase_order')), NAME('模板名称'), EN('paper', '纸张', PAPER, default='A4'),
        EN('orientation', '方向', ORIENT, default='portrait'), T('html', '模板', hint=_tr('{{字段}}、{{字段__label}}、{{#lines}}…{{/lines}} 明细循环、{{company}}、{{today}}')),
        T('css', '样式'), J('stamp', '印章'), EN('stamp_pos', '印章位置', {'br': '右下', 'bl': '左下', 'tr': '右上'}, default='br'), B('is_default', '默认', default=False),
        EN('status', '状态', ST, default='active')], order='entity'),
    E('dict_item', '字典项', M, [
        S('path', '字典', req=True, search=True, hint=_tr('实体.字段，如 ncr.disposition')), S('key', '编码', req=True), S('label', '名称', req=True), I('sort', '排序', default=0),
        B('active', '启用', default=True), S('remark', '说明', list=False)], order='path'),
    E('list_view', '列表视图', M, [
        S('entity', '实体', req=True), NAME('视图名称'), S('owner', '创建人', ro=True), B('shared', '共享给所有人', default=False), B('is_default', '默认视图', default=False),
        J('config', '配置', hint=_tr('{"cols": [...], "filters": {...}, "sort": "-id", "q": ""}'))], order='entity'),
    E('sso_provider', '统一身份认证', M, [
        CODE('编码'), NAME('名称'), EN('ptype', '协议', SSO_T, default='oidc'), S('issuer', '签发方（Issuer）', req=True, hint=_tr('如 https://login.example.com/realms/acme')),
        S('client_id', 'Client ID', req=True), S('client_secret', 'Client Secret', list=False), S('scopes', 'Scopes', default='openid profile email', list=False),
        S('username_claim', '账号字段', default='preferred_username', list=False), S('name_claim', '姓名字段', default='name', list=False),
        B('auto_create', '自动建账号', default=False), S('default_roles', '新账号角色', default='operator', list=False),
        B('link_existing', '关联同名账号', default=False, list=False,
          hint=_tr('首次登录时把外部身份关联到系统里已有的同名账号。只在 IdP 的账号名由管理员统一分配（如 AD 域账号、Entra ID 的 UPN）时打开；'
                   '用户能自己改账号名的 IdP 不要打开，否则谁把账号名改成 admin 就能登成管理员')),
        EN('status', '状态', ST, default='active')],
      order='code'),
]


def extend(entities: list):
    entities.extend(ENTITIES_CFGCENTER)
