"""密钥类字段：哪些字段不出接口、哪些只写不读、哪些只给能改这条记录的人看。

- HASH_FIELDS  哈希：谁都不给，整列去掉。
- WRITE_ONLY   明文凭据：谁读都是 MASK（只告诉有没有设置），改的时候重新填。
- 系统参数    按参数名判断（setting_secret）：口令、密码类参数的值谁读都是 MASK；别的参数里如果是带密码的连接地址，只遮密码那一段。
- EDITOR_ONLY  里面可能带密码、又要给维护的人看的：没有这个实体修改权限的人读出来是遮住的；给 AI 模型看的一律遮住，不管是谁在问。
- ADDRESS      EDITOR_ONLY 里的地址：只遮密码、令牌那一段，主机和端口照常显示。
- TEXTS        系统记下的报文、报错：谁读都把里面的密码、令牌遮掉（写入时也过一遍，见 scrub）。
保存时把遮住的值原样带回来 = 不改（keep）。
通用接口（列表、详情、导出、筛选、排序）、AI 只读 SQL 和查询工具、统计报表、分发和事件载荷、审计都用这里的定义。新增带密钥的字段时在这里登记。
"""
from .i18n import _tr
import re

MASK = '******'
HASH_FIELDS = frozenset(('password_hash', 'key_hash', 'token_hash', 'pin_hash', 'secret_hash'))
WRITE_ONLY = {'sso_provider': ('client_secret',), 'int_connector': ('secret',), 'int_cert': ('pem',), 'iot_platform': ('password', 'token')}
EDITOR_ONLY = {'datasource': ('endpoint', 'options'), 'int_connector': ('config',), 'msg_channel': ('config',), 'open_subscription': ('secret', 'url'),
               'mdm_subscription': ('secret', 'url'), 'thing_ota_item': ('token',), 'qms_alert_rule': ('webhook',), 'iot_platform': ('base_url',),
               'scada_view': ('share_token',)}
ADDRESS = frozenset(('endpoint', 'url', 'base_url'))
TEXTS = {'int_message': ('url', 'request', 'response'), 'api_call_log': ('path', 'error', 'req_sample', 'resp_sample'), 'int_run': ('error',),
         'int_connector': ('last_result',), 'msg_channel': ('last_result',)}
_SETTING = re.compile(r'(token|password|passwd|pwd|secret|api_?key|app_?key)$')
_KEYS = r'(?:[a-z_]*(?:password|passwd|pwd|secret|token)|api_?key|app_?key|access_?key|odbc_connect)'
# 连接串里的密码：scheme://账号:密码@主机；?password=…；PWD=…;；"password": "…"；机器人地址 ?key=…
_IN_TEXT = ((re.compile(r'(://[^:/@\s"\']*:)(?:[^\s"\'/]*@|[^\s"\'@]*@)'), r'\1' + MASK + '@'),
            (re.compile(rf'(?i)(\b{_KEYS}\s*=\s*)[^&;\s"\']+'), r'\1' + MASK),
            (re.compile(r'(?i)([?&]key=)[^&;\s"\']+'), r'\1' + MASK),
            (re.compile(rf'(?i)("{_KEYS}"\s*:\s*")(?:\\.|[^"\\])*'), r'\1' + MASK),
            (re.compile(rf'(?i)(\\"{_KEYS}\\"\s*:\s*\\")[^"\\]*'), r'\1' + MASK),          # 报文里再套一层 JSON 字符串
            (re.compile(r'(?i)("[a-z_]*(?:password|passwd|pwd)"\s*:\s*)-?\d+'), r'\1"' + MASK + '"'))
_BARE = re.compile(r'^([^:/@\s]+:)[^\s/]*@')          # 没写 scheme 的 账号:密码@主机


def setting_secret(key) -> bool:
    """这个系统参数（setting.key）的值是不是口令 / 密码。"""
    return bool(_SETTING.search(str(key or '').lower()))


def scrub(v):
    """文字里的密码、令牌遮掉，其余不动（连接地址、报文、报错信息）。"""
    if not isinstance(v, str):
        return v
    for rx, to in _IN_TEXT:
        v = rx.sub(to, v)
    return v


def address(v):
    """连接地址：只遮密码那一段。"""
    return scrub(_BARE.sub(r'\1' + MASK + '@', v)) if isinstance(v, str) else v


def shown(field: str, v, entity: str = ''):
    """密钥类字段遮住之后的样子：空的还是空，地址只遮密码，其余给 MASK。"""
    if v in (None, '', {}, []):
        return v
    return address(v) if field in ADDRESS and field not in WRITE_ONLY.get(entity, ()) else MASK


def setting_value(key, v):
    """系统参数的值给人看的样子。"""
    return v if not v else MASK if setting_secret(key) else scrub(v)


def keep(entity: str, field: str, v, cur=None) -> bool:
    """保存时带回来的遮盖值：True = 这个字段不改。cur = 现在存着的值。
    改了地址、密码那一段却还是 ****** → ValueError（不能把 ****** 当密码存进去，也不能悄悄丢掉这次修改）。"""
    if not isinstance(v, str) or MASK not in v:
        return False
    if field in WRITE_ONLY.get(entity, ()):
        return v.strip() == MASK
    st = entity == 'setting' and field == 'value'
    if not st and field not in EDITOR_ONLY.get(entity, ()):
        return False
    if v == MASK or cur is not None and v == (scrub(cur) if st else address(cur)):
        return True
    if st or field in ADDRESS:
        raise ValueError(_tr('地址里的密码是遮住的（******）：改地址时请把密码重新填上；不改就保持原样'))
    return False


def drop_masked(entity: str, body: dict, cur=None) -> dict:
    """保存前：去掉原样带回来的遮盖值（keep）。可能抛 ValueError。"""
    return {k: v for k, v in body.items() if not keep(entity, k, v, (cur or {}).get(k))}


def masked(entity: str, user) -> set:
    """这个用户读 entity 时要遮的字段（不含哈希列）。user=None 按没有修改权限处理。"""
    s = set(WRITE_ONLY.get(entity, ()))
    if entity in EDITOR_ONLY:
        from . import context, perms
        if user is None or context.get().get('to_model') or not perms.can(user, perms.entity_perm(entity, 'update')):
            s |= set(EDITOR_ONLY[entity])
    return s


def unsearchable(entity: str, user) -> set:
    """不能拿来筛选、排序、搜索的字段：自己看不到的，否则能一位一位试出来。"""
    return set(HASH_FIELDS) | masked(entity, user) | set(TEXTS.get(entity, ())) | ({'value'} if entity == 'setting' else set())


def every(entity: str) -> set:
    """entity 的全部密钥类字段（给不看是谁、一律不带的地方用：统计维度、AI、分发和事件载荷、审计）。"""
    return set(HASH_FIELDS) | set(WRITE_ONLY.get(entity, ())) | set(EDITOR_ONLY.get(entity, ()))


def mask_rows(entity: str, rows, user):
    """列表 / 详情 / 导出出去之前：去掉哈希列，遮住这个用户不该看到的密钥。原地改。"""
    hide = masked(entity, user) if rows else ()
    texts = TEXTS.get(entity, ())
    for r in rows:
        if entity == 'setting' and 'value' in r:
            r['value'] = setting_value(r.get('key'), r['value'])
        for k in HASH_FIELDS & r.keys():
            del r[k]
        for k in hide:
            if k in r:
                r[k] = shown(k, r[k], entity)
        for k in texts:
            if r.get(k):
                r[k] = scrub(r[k])
    return rows


def public(entity: str, row: dict) -> dict:
    """发给别的系统的数据（事件、主数据分发）：密钥类字段整个不带。"""
    drop = every(entity)
    out = {k: v for k, v in row.items() if k not in drop}
    if entity == 'setting' and 'value' in out:
        out['value'] = setting_value(row.get('key'), out['value'])
    for k in TEXTS.get(entity, ()):
        if out.get(k):
            out[k] = scrub(out[k])
    return out
