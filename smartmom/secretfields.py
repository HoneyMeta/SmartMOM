"""密钥类字段：哪些字段不出接口、哪些只写不读、哪些只给能改这条记录的人看。

- HASH_FIELDS  哈希：谁都不给，整列去掉。
- WRITE_ONLY   明文凭据：读出来是 MASK（只告诉有没有设置）；保存时原样带回 MASK = 不改。
- 系统参数    按参数名判断（setting_secret）：口令、密码类参数的值谁读都是 MASK。
- EDITOR_ONLY  里面可能带密码、又要给维护的人看的：没有这个实体修改权限的人读出来是 MASK（网址只遮密码那一段）；给 AI 模型看的一律遮住，不管是谁在问。
通用接口（列表、详情、导出、筛选、排序）、AI 只读 SQL、统计报表、分发和事件载荷、审计都用这里的定义。新增带密钥的字段时在这里登记。
"""
import re

MASK = '******'
HASH_FIELDS = frozenset(('password_hash', 'key_hash', 'token_hash', 'pin_hash', 'secret_hash'))
WRITE_ONLY = {'sso_provider': ('client_secret',), 'int_connector': ('secret',), 'int_cert': ('pem',), 'iot_platform': ('password', 'token')}
EDITOR_ONLY = {'int_connector': ('config',), 'msg_channel': ('config',), 'open_subscription': ('secret',), 'mdm_subscription': ('secret',),
               'thing_ota_item': ('token',), 'datasource': ('endpoint', 'options')}
_SETTING = re.compile(r'(token|password|passwd|pwd|secret|api_?key|app_?key)$')
_URL_PW = re.compile(r'(://[^:/@\s]*:)[^@\s]+@')


def setting_secret(key) -> bool:
    """这个系统参数（setting.key）的值是不是口令 / 密码。"""
    return bool(_SETTING.search(str(key or '').lower()))


def keep(entity: str, field: str, v) -> bool:
    """保存时原样带回来的 MASK（或密码被遮住的网址）：这个字段不改。"""
    if not isinstance(v, str) or MASK not in v:
        return False
    if entity == 'setting' and field == 'value' or field in WRITE_ONLY.get(entity, ()):
        return v == MASK
    return field in EDITOR_ONLY.get(entity, ()) and (v == MASK or f':{MASK}@' in v)


def masked(entity: str, user) -> set:
    """这个用户读 entity 时要遮的字段（不含哈希列）。user=None 按没有修改权限处理。"""
    s = set(WRITE_ONLY.get(entity, ()))
    if entity in EDITOR_ONLY:
        from . import context, perms
        if user is None or context.get().get('to_model') or not perms.can(user, perms.entity_perm(entity, 'update')):
            s |= set(EDITOR_ONLY[entity])
    return s


def every(entity: str) -> set:
    """entity 的全部密钥类字段（给不看是谁、一律不带的地方用：统计维度、分发和事件载荷、审计）。"""
    return set(HASH_FIELDS) | set(WRITE_ONLY.get(entity, ())) | set(EDITOR_ONLY.get(entity, ()))


def value(v):
    """遮住的值：空的还是空；带账号密码的网址只遮密码；没有密码的网址照给；其余给 MASK。"""
    if v in (None, '', {}, []):
        return v
    if isinstance(v, str) and '://' in v and not v.lstrip().startswith('{'):
        return _URL_PW.sub(r'\1' + MASK + '@', v)
    return MASK


def mask_rows(entity: str, rows, user):
    """列表 / 详情 / 导出出去之前：去掉哈希列，遮住这个用户不该看到的密钥。原地改。"""
    hide = masked(entity, user) if rows else ()
    wo = WRITE_ONLY.get(entity, ())
    for r in rows:
        if entity == 'setting' and r.get('value') and setting_secret(r.get('key')):
            r['value'] = MASK
        for k in HASH_FIELDS & r.keys():
            del r[k]
        for k in hide:
            if k in r:
                r[k] = (MASK if r[k] else '') if k in wo else value(r[k])
    return rows


def public(entity: str, row: dict) -> dict:
    """发给别的系统的数据（事件、主数据分发）：密钥类字段整个不带。"""
    drop = every(entity)
    return {k: v for k, v in row.items() if k not in drop}
