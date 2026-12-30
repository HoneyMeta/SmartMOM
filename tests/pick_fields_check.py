"""Pick lists for text fields with master data behind them (schema.PICKS): python tests/pick_fields_check.py — offline, SQLite, no model.

1 every field in PICKS is a plain text field that the generic form shows; /api/meta carries pick / many, untranslated
2 GET /api/pick/uom | currency: any signed-in user (no read permission on units needed), codes + names, inactive units left out
3 role fields: lists and details get <field>__label with role names; the stored value is unchanged
4 values that are not in the lists (typed by hand before 1.5.0) are kept as they are
"""
import os
import sys
import tempfile

sys.stdout.reconfigure(encoding='utf-8')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix='mom_pick_')
os.environ['MOM_DATA'] = TMP
os.environ['MOM_LANG'] = 'zh'

from fastapi import HTTPException  # noqa: E402

from smartmom import db, seed  # noqa: E402

results = []


def ok(name, cond, detail=''):
    results.append(bool(cond))
    print(('PASS ' if cond else 'FAIL ') + name, '' if cond else str(detail)[:300])


db.init('sqlite:///' + os.path.join(TMP, 'mes.db').replace('\\', '/'))
from smartmom.app import build_app  # noqa: E402
APP = build_app()
from smartmom import crud, i18n  # noqa: E402
from smartmom.schema import BY_NAME, PICKS, TABLES, spec_json  # noqa: E402

with db.engine.begin() as c:
    seed.ensure_users(c, only_admin=True)
    ADMIN = dict(db.get(c, 'sys_user', username='admin'))
    for code, name, active in (('PICKA', '盘', True), ('PICKB', '旧单位', False)):
        db.insert(c, 'uom', {'code': code, 'name': name, **({'active': active} if 'active' in TABLES['uom'].c else {})}, raw=True)
ADMIN.update({'role': 'admin', 'role_list': ['admin']})
NOBODY = {'id': 0, 'username': 'x', 'name': 'x', 'roles': '', 'role_list': []}


def fld(ent, name):
    return next(f for f in BY_NAME[ent].fields if f.name == name)


names = [(k, m, *n.split('.')) for (k, m), ns in PICKS.items() for n in ns]
bad = [n for n in names if fld(n[2], n[3]).t != 'str' or fld(n[2], n[3]).ro or (BY_NAME[n[2]].internal and n[0] != 'lot')]      # 批次：明细表（internal）在主单的表单里填，也算
ok('1a PICKS 里都是表单能填的文本字段', not bad, bad)
ok('1b 单位 / 币别 / 角色 / 岗位 / 工序（员工技能，2.0.2）/ 人名 / 检验类型 / 物料 ABC 分类（2.0.3）/ 客户 / 供应商 / 部门 / 渠道 / 工号 / 期间（2.0.4）/ 批次 / 实体 / 状态 / 数据集（2.0.6）/ 全部对象 / 审批流程 / 物料类型 / 结算方式（2.0.8）/ 排产设备 / 所选对象的字段和动作（2.0.9）都有', {k for k, *_ in names} == {'uom', 'currency', 'role', 'post', 'process', 'person', 'insp_type', 'enum:material.abc',
   'customer', 'supplier', 'dept', 'channel', 'empcode', 'period', 'period:month', 'lot', 'entity', 'status', 'dataset', 'dsfield', 'dsnum',
   'entity:all', 'flow', 'flowname', 'machine', 'field', 'act', 'enum:material.mtype', 'enum:customer.pay_type'}, sorted({k for k, *_ in names}))
meta = {e['name']: {f['name']: f for f in e['fields']} for e in i18n.tr_meta(spec_json())}
ok('1c /api/meta 带 pick 和 many', meta['material']['unit'].get('pick') == 'uom' and meta['sys_user']['roles'].get('pick') == 'role' and meta['sys_user']['roles'].get('many'),
   (meta['material']['unit'], meta['sys_user']['roles']))
left = [f'{e.name}.{f.name}' for e in BY_NAME.values() if not e.internal for f in e.fields if f.t == 'str' and not f.ro and not f.pick and f.name in ('currency', 'roles')]
ok('1d 没有漏掉的币别 / 角色字段', not left, left)

u = crud.pick_options('uom', user=NOBODY)
ok('2a 单位：没有读权限的用户也能取，带名称', {'value': 'PICKA', 'label': 'PICKA 盘'} in u, u[:5])
ok('2b 停用的单位不在下拉里', 'active' not in TABLES['uom'].c or all(x['value'] != 'PICKB' for x in u), u)
with i18n.use('en'):
    ue = crud.pick_options('uom', user=NOBODY)
    d0 = i18n.tr_obj(meta['material']['unit'], i18n.FILTER_SKIP)['default']          # as the response filter sends /api/meta
ok('2b2 英文界面：预置单位给英文写法、不重复，包含字段默认值', [x['value'] for x in ue].count('pcs') == 1 and d0 in [x['value'] for x in ue] and {'value': 'kg', 'label': 'kg Kilogram'} in ue, (d0, ue))
import re  # noqa: E402
ok('2b3 英文界面：预置单位没有中文', not any(re.search('[一-鿿]', x['value'] + x['label']) for x in ue if not x['value'].startswith('PICK')), ue)
cur = crud.pick_options('currency', user=NOBODY)
codes = [x['value'] for x in cur]
ok('2c 币种：CNY 在最前，代码不重复、都是 3 位大写字母', codes[0] == 'CNY' and len(set(codes)) == len(codes) and all(len(x) == 3 and x.isalpha() and x.isupper() for x in codes), codes[:5])
with i18n.use('en'):
    ok('2d 英文界面的币种名称', {'value': 'USD', 'label': 'USD US dollar'} in crud.pick_options('currency', user=NOBODY))
ok('2e 字段默认值在下拉里', all(fld(e, n).default in (None, *codes) for k, _m, e, n in names if k == 'currency'))
try:
    crud.pick_options('sys_user', user=ADMIN)
    ok('2f 其它名字 → 404', False)
except HTTPException as ex:
    ok('2f 其它名字 → 404', ex.status_code == 404, ex.detail)

uid = crud.create('sys_user', {'username': 'pk1', 'name': '甲', 'roles': 'manager,qc'}, user=ADMIN)['id']
it = crud.get_('sys_user', uid, user=ADMIN)['item']
from smartmom import perms  # noqa: E402
want = '、'.join(perms.roles()[x]['name'] for x in ('manager', 'qc'))
ok('3a 详情显示角色名，存的仍是编码', it['roles'] == 'manager,qc' and it['roles__label'] == want, (it['roles'], it.get('roles__label'), want))
uid2 = crud.create('sys_user', {'username': 'pk2', 'name': '乙', 'roles': 'manager,gone_role'}, user=ADMIN)['id']
ok('3b 已删除的角色原样显示', crud.get_('sys_user', uid2, user=ADMIN)['item']['roles__label'].endswith('gone_role'))

m = crud.create('material', {'code': 'M-PICK', 'name': '旧数据', 'unit': '手填单位'}, user=ADMIN)['id']
crud.update_('material', m, {'name': '旧数据 2'}, user=ADMIN)
ok('4a 不在单位表里的旧值照常保存、不丢', crud.get_('material', m, user=ADMIN)['item']['unit'] == '手填单位')
src = open(os.path.join(ROOT, 'web', 'src', 'components', 'PickSelect.vue'), encoding='utf-8').read()
ok('4b 前端：多选用英文逗号连起来（去掉空白和空项）', ".filter(Boolean).join(',')" in src)

print(f'\n{sum(results)}/{len(results)} passed')
sys.exit(0 if all(results) else 1)
