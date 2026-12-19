"""2.0.2 修复回归测试（设置里写了、但以前不生效的几项）：不需要启动服务、不需要大模型。

    python tests/fix202_check.py

A 停用的班次不参与排产（日历的班次清单里写了也不排）
B 排班计划的班次顺序认全角逗号、顿号，保存时检查编码
C 账号角色串认全角逗号、顿号
D 告警人员的“接收安灯类型”和“通信渠道”在安灯路由里生效
E 连接器操作的幂等键（同一个键成功提交过就跳过，记进运行记录）；请求体模板不是合法 JSON 时报错，不再发空请求体
F 员工的岗位、技能从岗位档案和工序里选，工种、技能等级是选项（能在「字典」里加）；以前手填的文字照样保留
G 车间大屏（/screen）有暗色开关（D 键、?dark=1），不改主界面存的主题；高对比优先（前端，静态检查）
H 行业模板：预览标题和应用记录的“新增”一样（系统参数另算）；套件菜单“模板带来的数据”按记录数（检验模板按模板数、不按导入行数），
  删了就少；导入的检验模板“检测项数”算对，迁移 0889 修好已有的库
"""
import json
import os
import sys
import tempfile
import threading
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix='hm_fix202_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ['MOM_LANG'] = 'zh'
URL = 'sqlite:///' + os.path.join(TMP, 'mes.db').replace('\\', '/')

from fastapi import HTTPException  # noqa: E402

from smartmom import db, seed  # noqa: E402

results = []


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, str(detail)[:300])


def tx_raises(fn, code=400):
    """在自己的事务里跑 fn(c)；抛 HTTPException 时整个事务回滚。返回 (是否按预期报错, 原因)。"""
    try:
        with db.engine.begin() as c:
            fn(c)
    except HTTPException as ex:
        return ex.status_code == code, ex.detail
    return False, 'no error'


def raises(fn, code=400):
    try:
        fn()
    except HTTPException as ex:
        return ex.status_code == code, ex.detail
    return False, 'no error'


db.init(URL)
from smartmom.app import build_app  # noqa: E402
APP = build_app()
from smartmom import auth, crud  # noqa: E402

with db.engine.begin() as c:
    seed.ensure_users(c, only_admin=True)
    ADMIN = dict(db.get(c, 'sys_user', username='admin'))
ADMIN.update({'role': 'admin', 'role_list': ['admin']})

# ── A 停用的班次不参与排产 ──
from smartmom.mdm import calendar as mcal  # noqa: E402
from smartmom.services import scheduling  # noqa: E402
with db.engine.begin() as c:
    db.insert(c, 'shift', {'code': 'S1', 'name': '早班', 'start': '06:00', 'end': '14:00', 'active': True, 'break_min': 0}, raw=True)
    db.insert(c, 'shift', {'code': 'S2', 'name': '中班', 'start': '14:00', 'end': '22:00', 'active': False, 'break_min': 0}, raw=True)
    db.insert(c, 'factory_calendar', {'code': 'CAL-A', 'name': '默认日历', 'workdays': '1,2,3,4,5,6,7', 'shifts': 'S1,S2', 'is_default': True}, raw=True)
mcal.invalidate()
with db.engine.connect() as c:
    cal_codes = {w[2] for w in (mcal.windows(c, datetime.now(), 3) or [])}
    sch_codes = {w[2] for w in scheduling.load_context(c, datetime.now())['windows']}
ok('A1 日历的班次清单写了停用的班次：日历本身照样给出它的时段', {'S1', 'S2'} <= cal_codes, cal_codes)
ok('A2 排产去掉停用班次的时段，启用的照排', 'S1' in sch_codes and 'S2' not in sch_codes, sch_codes)

# ── B 排班计划班次顺序 ──
from smartmom.mes_ext import roster  # noqa: E402
with db.engine.begin() as c:
    db.insert(c, 'shift', {'code': 'D', 'name': '白班', 'start': '08:00', 'end': '16:00', 'active': True, 'break_min': 0}, raw=True)
    db.insert(c, 'shift', {'code': 'N', 'name': '夜班', 'start': '20:00', 'end': '04:00', 'active': True, 'break_min': 0}, raw=True)
    sp = db.insert(c, 'shift_plan', {'code': 'PB1', 'name': '排班', 'start_date': date(2027, 3, 1), 'end_date': date(2027, 3, 31), 'shift_order': 'N、D'}, raw=True)
    roster._plan_saved(c, sp, ADMIN, 'update')
    order = [s['code'] for s in roster._shifts(c, db.get(c, 'shift_plan', sp))]
rr, det = tx_raises(lambda c: (db.update(c, 'shift_plan', sp, {'shift_order': 'D，X9'}, raw=True), roster._plan_saved(c, sp, ADMIN, 'update')))
ok('B1 班次顺序认顿号 / 全角逗号；编码不存在保存报错', order == ['N', 'D'] and roster.order_codes('A，B、C,D') == ['A', 'B', 'C', 'D'] and rr and 'X9' in str(det), (order, det))

# ── C 角色串 ──
with db.engine.begin() as c:
    db.insert(c, 'sys_user', {'username': 'u20', 'name': '二十', 'roles': 'qc，admin、leader', 'password_hash': auth.hash_pw('x' * 10), 'active': True}, raw=True)
u20 = auth.user_by_name('u20')
ok('C1 账号角色串认全角逗号、顿号', auth.split_roles('qc，leader、admin, x') == ['qc', 'leader', 'admin', 'x'] and u20['role_list'] == ['qc', 'admin', 'leader'],
   u20['role_list'])
from smartmom.sysadmin import security  # noqa: E402
with db.engine.connect() as c:
    needs = seed.needs_admin(c)
ok('C2 角色判断都走同一个拆分（安全策略按角色、是否已有管理员）', security._roles_of({'roles': 'qc、leader'}) == {'qc', 'leader'} and not needs, needs)

# ── D 告警人员的接收类型和渠道 ──
from smartmom.mes_ext import andon_route  # noqa: E402
with db.engine.begin() as c:
    emp = db.insert(c, 'employee', {'code': 'E1', 'name': '张三'}, raw=True)
    grp = db.insert(c, 'contact_group', {'name': '设备组'}, raw=True)
    db.insert(c, 'contact_member', {'group': grp, 'employee': emp, 'seq': 1}, raw=True)
    db.insert(c, 'alert_person', {'employee': emp, 'channels': 'sms', 'atypes': 'quality', 'enabled': True}, raw=True)
    rt = db.insert(c, 'andon_route', {'name': 'R1', 'enabled': True}, raw=True)
    a1 = db.insert(c, 'andon', {'code': 'AD1', 'atype': 'equipment', 'description': '停机', 'status': 'open', 'raised_at': db.clock.now()}, raw=True)
    a2 = db.insert(c, 'andon', {'code': 'AD2', 'atype': 'quality', 'description': '尺寸', 'status': 'open', 'raised_at': db.clock.now()}, raw=True)
    step = {'group': grp, 'roles': '', 'channels': 'inbox,voice'}
    n_eq = andon_route.send_step(c, db.get(c, 'andon', a1), db.get(c, 'andon_route', rt), 1, 1, step, 0)
    n_q = andon_route.send_step(c, db.get(c, 'andon', a2), db.get(c, 'andon_route', rt), 1, 1, step, 0)
    chs = [x['channel'] for x in db.rows(c, 'andon_notify', andon=a2)]
ok('D1 告警人员“接收安灯类型”：别的类型不发给他', n_eq == 0, n_eq)
ok('D2 告警人员列了外部渠道：路由的外部渠道只走他列的（voice 不发，站内照发）', n_q == 1 and chs == ['inbox'], (n_q, chs))

# ── E 连接器操作：幂等键、请求体模板 ──
from smartmom.openplat import integ  # noqa: E402
GOT = []


class H(BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        GOT.append({'key': self.headers.get('Idempotency-Key'), 'body': json.loads(self.rfile.read(n).decode() or 'null')})
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(b'{"ok": true}')

    def log_message(self, *a):
        pass


srv = HTTPServer(('127.0.0.1', 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
with db.engine.begin() as c:
    cn = db.insert(c, 'int_connector', {'code': 'LOC', 'name': '本机', 'ctype': 'rest', 'config': {'base_url': f'http://127.0.0.1:{srv.server_port}'}, 'status': 'active'}, raw=True)
    op1 = db.insert(c, 'int_operation', {'code': 'OP1', 'name': '下单', 'connector': cn, 'method': 'POST', 'path': '/orders', 'body_tpl': '{"code": "{{code}}"}',
                                         'idem_key': '{{code}}', 'retries': 1}, raw=True)
    op2 = db.insert(c, 'int_operation', {'code': 'OP2', 'name': '作业调用', 'connector': cn, 'method': 'POST', 'path': '/job', 'body_tpl': '{"job": "{{job}}"}',
                                         'idem_key': 'run-{{job}}', 'retries': 1}, raw=True)
    op3 = db.insert(c, 'int_operation', {'code': 'OP3', 'name': '坏模板', 'connector': cn, 'method': 'POST', 'path': '/bad', 'body_tpl': '{"a": ', 'retries': 1}, raw=True)
    job = db.insert(c, 'int_job', {'code': 'J1', 'name': '调用', 'kind': 'call', 'operation': op2, 'retries': 0}, raw=True)
with db.engine.begin() as c:
    o1 = db.get(c, 'int_operation', op1)
    a = integ.call_op(c, o1, {'code': 'A1'})
    b = integ.call_op(c, o1, {'code': 'A1'})
    d = integ.call_op(c, o1, {'code': 'A2'})
ok('E1 同一个幂等键只提交一次（第二次跳过）', len(GOT) == 2 and isinstance(b, dict) and b.get('skipped') and b.get('idem_key') == 'A1', (len(GOT), b))
ok('E2 请求头带 Idempotency-Key，换了键照常提交', [g['key'] for g in GOT] == ['A1', 'A2'] and GOT[0]['body'] == {'code': 'A1'}, GOT)
r1 = integ.run_job(job, ADMIN)
r2 = integ.run_job(job, ADMIN)
with db.engine.connect() as c:
    d1, d2 = db.get(c, 'int_run', r1['run'])['detail'], db.get(c, 'int_run', r2['run'])['detail']
ok('E3 作业运行记录里记幂等键（第一次 sent，第二次 skipped）', (d1 or {}).get('idem', [{}])[0].get('result') == 'sent' and (d2 or {}).get('idem', [{}])[0].get('result') == 'skipped'
   and (d2 or {}).get('idem', [{}])[0].get('key') == 'run-J1', (d1, d2))
with db.engine.begin() as c:
    try:
        integ.call_op(c, db.get(c, 'int_operation', op3), {})
        bad = None
    except RuntimeError as ex:
        bad = str(ex)
ok('E4 请求体模板不是合法 JSON：调用报错（不再发空请求体）', bad and '不是合法 JSON' in bad and not any(g['body'] is None for g in GOT), bad)
rr, det = raises(lambda: crud.update_('int_operation', op1, {'body_tpl': '{"x": 1,}'}, user=ADMIN))
ok('E5 通用接口保存不合法的请求体模板：400', rr and '不是合法 JSON' in str(det), det)
srv.shutdown()

# ── F 员工档案下拉 ──
from smartmom.cfgcenter import core as CFG  # noqa: E402
from smartmom.schema import BY_NAME  # noqa: E402
EF = {f.name: f for f in BY_NAME['employee'].fields}
ok('F1 岗位、技能是下拉（技能多选）', EF['post'].pick == 'post' and not EF['post'].many and EF['skills'].pick == 'process' and EF['skills'].many)
ok('F2 工种、技能等级是选项字段', EF['work_type'].t == 'enum' and 'welder' in EF['work_type'].enum and EF['skill_level'].t == 'enum' and len(EF['skill_level'].enum) == 8)
with db.engine.begin() as c:
    db.insert(c, 'job_post', {'code': 'JP1', 'name': '炉前工'}, raw=True)
    db.insert(c, 'job_post', {'code': 'JP2', 'name': '炉前工 '}, raw=True)
    db.insert(c, 'process', {'code': 'P10', 'name': 'CNC'}, raw=True)
    db.insert(c, 'process', {'code': 'P20', 'name': '首检'}, raw=True)
posts, procs = crud.pick_options('post', user=ADMIN), crud.pick_options('process', user=ADMIN)
ok('F3 岗位来自岗位档案、技能来自工序，存名称，同名只列一次', [x['value'] for x in posts] == ['炉前工'] and [x['value'] for x in procs] == ['CNC', '首检'], (posts, procs))
emp2 = crud.create('employee', {'code': 'E2', 'name': '测试员工', 'post': '炉前工', 'work_type': '老手工文字', 'skill_level': '三级', 'skills': 'CNC、首检'}, user=ADMIN)['id']
crud.update_('employee', emp2, {'phone': '1'}, user=ADMIN)
with db.engine.connect() as c:
    e2 = db.get(c, 'employee', emp2)
ok('F4 以前手填的内容不丢', (e2['post'], e2['work_type'], e2['skill_level'], e2['skills']) == ('炉前工', '老手工文字', '三级', 'CNC、首检'), e2)
crud.create('dict_item', {'path': 'employee.work_type', 'key': 'painter', 'label': '喷涂工', 'sort': 1, 'active': True}, user=ADMIN)
CFG.apply_dict()
with db.engine.connect() as c:
    paths = {d['path'] for d in CFG.dictionaries(c)}
ok('F5 工种能在「字典」里加选项，两个字段都在「字典」页', EF['work_type'].enum.get('painter') == '喷涂工' and {'employee.work_type', 'employee.skill_level'} <= paths, paths)

# ── G 车间大屏暗色开关（静态检查） ──
def src(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as fh:
        return fh.read()


scr, theme = src('web/src/pages/Screen.vue'), src('web/src/design/theme.ts')
ok('G1 控制条有暗色开关，D 键切换，?dark=1 打开', 'data-test="screen-dark"' in scr and "e.key.toLowerCase() === 'd'" in scr and "q.dark === '1'" in scr)
ok('G2 只显示、不存主题；离开大屏回到存的主题', 'export function showDark(' in theme and 'watch(darkOn, showDark' in scr and 'initTheme(); });' in scr)
ok('G3 高对比优先于暗色', 'const darkOn = computed(() => dark.value && !hc.value);' in scr)
locs = {lg: json.loads(src(f'web/src/locales/{lg}.json')) for lg in ('zh-CN', 'zh-TW', 'en', 'vi')}
ok('G4 四种语言都有「暗色模式（D）」', all(l.get('screen', {}).get('darkModeD') for l in locs.values()), {k: v.get('screen', {}).get('darkModeD') for k, v in locs.items()})

# ── H 行业模板的条数 ──
import sqlalchemy as sa  # noqa: E402
from smartmom import migrations as MG  # noqa: E402
from smartmom.impl import packs  # noqa: E402
from smartmom.schema import TABLES  # noqa: E402
PACK = 'injection'
pv = packs.preview([PACK], user=ADMIN)
ch = pv.get('changes') or {}
tot = ch.get('totals') or {}
data_create = sum(s.get('create') or 0 for s in ch.get('data') or [])
steps_create = sum(s.get('create') or 0 for s in pv.get('steps') or [])
ok('H1 预览：变化清单带合计，新增 = 清单里的数据行', tot and tot.get('create') == data_create, (tot, data_create))
ok('H2 预览：数据行 + 系统参数 = 这次建的全部', (tot.get('create') or 0) + (tot.get('settings') or 0) == steps_create, (tot, steps_create))
packs.apply([PACK], user=ADMIN)
with db.engine.connect() as c:
    recs = [dict(r) for r in c.execute(sa.select(packs.T()).order_by(packs.T().c.id)).mappings()]
rec = next((r['summary'].get('changes') for r in recs if (r.get('summary') or {}).get('changes')), None) or {}
ok('H3 应用记录的合计和预览一样', rec.get('totals') == tot, (rec.get('totals'), tot))
step = next(st for st in packs.get(PACK).get('config') or [] if st.get('import') == 'insp_template')
codes = sorted({r['tpl_code'] for r in step['rows']})
nav = packs.nav_content([PACK]).get(PACK) or []
it_nav = next((x for x in nav if x.get('entity') == 'insp_template'), {})
ok('H4 套件菜单：检验模板按模板数（不是导入行数）', it_nav.get('count') == it_nav.get('tpl_count') == len(codes) < len(step['rows']), (it_nav, codes, len(step['rows'])))
tt, ti = TABLES['insp_template'], TABLES['insp_item']
with db.engine.connect() as c:
    tpls = [dict(r) for r in c.execute(sa.select(tt).where(tt.c.code.in_(codes))).mappings()]
    items = {}
    for r in c.execute(sa.select(ti.c.template)).mappings():
        items[r['template']] = items.get(r['template'], 0) + 1
ok('H5 导入的检验模板：检测项数 = 模板里的项目数', len(tpls) == len(codes) and all((t.get('n_items') or 0) == items.get(t['id'], 0) > 0 for t in tpls),
   [(t['code'], t.get('n_items'), items.get(t['id'])) for t in tpls])
m = dict(MG.versions()).get('0889')
with db.engine.begin() as c:
    c.execute(tt.update().values(n_items=0))
    m.up(MG.Op(c))
with db.engine.connect() as c:
    after = {r['id']: r['n_items'] for r in c.execute(sa.select(tt.c.id, tt.c.n_items)).mappings()}
with db.engine.begin() as c:
    m.up(MG.Op(c))
with db.engine.connect() as c:
    again = {r['id']: r['n_items'] for r in c.execute(sa.select(tt.c.id, tt.c.n_items)).mappings()}
ok('H6 迁移 0889 把检测项数重算对，跑两次结果一样', all(after[t['id']] == items.get(t['id'], 0) for t in tpls) and again == after, after)
with db.engine.begin() as c:
    c.execute(ti.delete().where(ti.c.template == tpls[0]['id']))
    c.execute(tt.delete().where(tt.c.id == tpls[0]['id']))
it2 = next((x for x in packs.nav_content([PACK], user=ADMIN).get(PACK) or [] if x.get('entity') == 'insp_template'), {})
ok('H7 删掉一个模板，菜单上的数就少一个；tpl_count 还是模板建的数', it2.get('count') == len(codes) - 1 and it2.get('tpl_count') == len(codes), it2)
with open(os.path.join(ROOT, 'web/src/pages/EntityPage.vue'), encoding='utf-8') as fh:
    ep = fh.read()
ok('H8 列表页新建 / 删除后重新取菜单上的数（前端，静态检查）', "import { kitDataChanged } from '../impl/state';" in ep and ep.count('kitDataChanged(') == 3, ep.count('kitDataChanged('))

n = sum(1 for _, x in results if x)
print(f'\n{n}/{len(results)} passed')
sys.exit(0 if n == len(results) else 1)
