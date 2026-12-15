"""特性开关、系统公告、应用中心、翻译管理（覆盖译文）、日程、企业信息、行业标准对照（种子）、配置引用分析。"""
import hashlib
import io
import json
import os
from datetime import timedelta

import sqlalchemy as sa

from .. import db
from ..i18n import _tr

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _set(v):
    return {x.strip() for x in str(v or '').replace('，', ',').split(',') if x.strip()}


# ───────────────────────── 特性开关 ─────────────────────────
def flag_on(f: dict, user: dict) -> bool:
    if not f.get('enabled'):
        return False
    tg = _set(f.get('targets'))
    if f.get('scope') == 'roles' and not (tg & set(user.get('role_list') or [])):
        return False
    if f.get('scope') == 'users' and user.get('username') not in tg:
        return False
    pct = int(f.get('rollout') if f.get('rollout') is not None else 100)
    if pct >= 100:
        return True
    h = int(hashlib.sha1(f"{f['key']}:{user.get('username')}".encode()).hexdigest()[:8], 16) % 100
    return h < pct


def flags_for(c, user) -> dict:
    return {f['key']: flag_on(f, user) for f in db.rows(c, 'feature_flag')}


# ───────────────────────── 系统公告 ─────────────────────────
def active_announcements(c, user) -> list:
    now = db.clock.now()
    roles = set(user.get('role_list') or [])
    out = []
    for a in db.rows(c, 'announcement'):
        if not a.get('active'):
            continue
        st, en = a.get('start'), a.get('end')
        ahead = timedelta(hours=float(db.setting(c, 'maint_notice_h') or 24)) if a.get('level') == 'maint' else timedelta(0)
        if (st and st - ahead > now) or (en and en < now):
            continue
        rs = _set(a.get('roles'))
        if rs and not (rs & roles) and 'admin' not in roles:
            continue
        out.append({'id': a['id'], 'title': a['title'], 'content': a.get('content') or '', 'level': a.get('level'), 'start': db.jsonable(st), 'end': db.jsonable(en),
                    'upcoming': bool(st and st > now)})
    return out


# ───────────────────────── 应用中心 ─────────────────────────
CATS = [('ops', '运营执行', 1), ('scm', '供应链', 2), ('eng', '研发与主数据', 3), ('intel', '智能', 4), ('platform', '平台与集成', 5)]
APPS = [('prod', '生产运营', 'ops', 'prod', '/production/gantt', 'Operation'), ('quality', '质量运营', 'ops', 'quality', '/quality', 'CircleCheck'),
        ('maint', '设备运维', 'ops', 'maint', '/e/equipment', 'Monitor'), ('inventory', '仓储物流', 'scm', 'inventory', '/warehouse', 'Box'),
        ('sales', '客户与销售', 'scm', 'sales', '/sales/board', 'Sell'), ('purchase', '采购与供应商', 'scm', 'purchase', '/purchase/board', 'ShoppingCart'),
        ('plan', '计划', 'scm', 'plan', '/mrp', 'Calendar'), ('finance', '财务', 'scm', 'finance', '/finance/arap', 'Money'),
        ('plm', '研发与工艺', 'eng', 'plm', '/e/bom', 'Files'), ('model', '工厂模型与主数据', 'eng', 'model', '/onboard', 'Cpu'),
        ('ai', '智能', 'intel', 'ai', '/ai/chat', 'MagicStick'), ('platform', '开放与集成', 'platform', 'platform', '/system/erp', 'Connection'),
        ('system', '系统', 'platform', 'system', '/system', 'Setting')]


def seed_apps(c):
    if db.rows(c, 'app_category'):
        return
    cid = {}
    for code, name, sort in CATS:
        cid[code] = db.insert(c, 'app_category', {'code': code, 'name': name, 'sort': sort}, raw=True)
    for i, (code, name, cat, nav, entry, icon) in enumerate(APPS):
        db.insert(c, 'app_def', {'code': code, 'name': name, 'category': cid[cat], 'nav_key': nav, 'entry': entry, 'icon': icon, 'enabled': True, 'sort': i + 1}, raw=True)


def apps(c) -> dict:
    cats = {r['id']: r for r in db.rows(c, 'app_category')}
    items = [{**{k: r.get(k) for k in ('id', 'code', 'name', 'nav_key', 'entry', 'icon', 'enabled', 'sort', 'description', 'version')},
              'category': (cats.get(r.get('category')) or {}).get('name') or ''} for r in sorted(db.rows(c, 'app_def'), key=lambda x: x.get('sort') or 0)]
    return {'items': items, 'disabled_nav': sorted({i['nav_key'] for i in items if not i['enabled'] and i.get('nav_key')} - {'system'})}


# ───────────────────────── 翻译管理 ─────────────────────────
def load_overrides(c=None):
    """后端 / 数据范围的覆盖译文并进运行时标签表（启动时和保存后）。"""
    from .. import i18n
    own = c is None
    if own:
        c = db.engine.connect()
    try:
        if not sa.inspect(c).has_table('translation_override'):
            return 0
        fresh = {k: {} for k in i18n.OVERRIDES}
        for r in db.rows(c, 'translation_override', scope='backend'):
            if r['lang'] in fresh and r.get('source') and r.get('text'):
                fresh[r['lang']][r['source']] = r['text']
        for k, v in fresh.items():          # 整体替换：删掉的覆盖也随之失效
            i18n.OVERRIDES[k].clear()
            i18n.OVERRIDES[k].update(v)
        return sum(len(v) for v in fresh.values())
    finally:
        if own:
            c.close()


def web_overrides(c, lang) -> dict:
    """界面范围的覆盖：{"page.key": "文字"} → 嵌套结构给 vue-i18n 合并。"""
    out: dict = {}
    for r in db.rows(c, 'translation_override', scope='web', lang=lang):
        k = (r.get('source') or '').strip()
        if '.' not in k:
            continue
        sec, key = k.split('.', 1)
        out.setdefault(sec, {})[key] = r['text']
    return out


def _json(p):
    try:
        with io.open(p, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def search_texts(q: str, limit=200) -> list:
    """在后端消息目录和界面词条里找原文 / 键：返回 [{scope, source, zh, en, vi}]。"""
    q = (q or '').strip()
    if not q:
        return []
    out = []
    loc = os.path.join(ROOT, 'smartmom', 'locale')
    en, vi = _json(os.path.join(loc, 'en.json')), _json(os.path.join(loc, 'vi.json'))
    den, dvi = _json(os.path.join(loc, 'data-en.json')), _json(os.path.join(loc, 'data-vi.json'))
    for src, tr in list(en.items()) + list(den.items()):
        if q in src or q.lower() in str(tr).lower():
            out.append({'scope': 'backend', 'source': src, 'zh': src, 'en': tr, 'vi': vi.get(src) or dvi.get(src) or ''})
            if len(out) >= limit // 2:
                break
    web = os.path.join(ROOT, 'web', 'src', 'locales')
    wz, we, wv = (_json(os.path.join(web, f + '.json')) for f in ('zh-CN', 'en', 'vi'))
    for sec, kv in wz.items():
        if not isinstance(kv, dict):
            continue
        for k, v in kv.items():
            key = f'{sec}.{k}'
            e = (we.get(sec) or {}).get(k, '')
            if q in str(v) or q.lower() in key.lower() or q.lower() in str(e).lower():
                out.append({'scope': 'web', 'source': key, 'zh': v, 'en': e, 'vi': (wv.get(sec) or {}).get(k, '')})
                if len(out) >= limit:
                    return out
    return out


# ───────────────────────── 日程 ─────────────────────────
def calendar_feed(c, user, start, end) -> list:
    """我的日程：自己建的 / 被邀请的日程、待我审批（截止按创建后 24 小时）、维护窗口公告。"""
    from ..schema import TABLES, approval_t
    t = TABLES['cal_event']
    me = user.get('username')
    out = []
    for e in c.execute(sa.select(t).where((t.c.start < end) & (sa.func.coalesce(t.c.end, t.c.start) >= start))).mappings():
        if e.get('owner') == me or me in _set(e.get('participants')):
            out.append({'kind': 'event', 'id': e['id'], 'title': e['title'], 'start': db.jsonable(e['start']), 'end': db.jsonable(e.get('end')), 'all_day': bool(e.get('all_day')),
                        'location': e.get('location') or '', 'link': f"/e/cal_event?id={e['id']}"})
    from .. import auth
    for a in c.execute(sa.select(approval_t).where(approval_t.c.status == 'pending').order_by(approval_t.c.created_at.desc()).limit(200)).mappings():
        if not auth.has_role(user, a['assignee_role']) and a['assignee_role'] != 'user:' + me:
            continue
        due = (a.get('due_at') or (a['created_at'] + timedelta(hours=24))) if a.get('created_at') else None
        if due and start <= due < end:
            out.append({'kind': 'approval', 'id': a['id'], 'title': a.get('title') or '', 'start': db.jsonable(due), 'end': None, 'all_day': False, 'link': '/approvals'})
    for a in db.rows(c, 'announcement', level='maint'):
        if a.get('active') and a.get('start') and start <= a['start'] < end:
            out.append({'kind': 'maint', 'id': a['id'], 'title': a['title'], 'start': db.jsonable(a['start']), 'end': db.jsonable(a.get('end')), 'all_day': False, 'link': '/'})
    return sorted(out, key=lambda x: x['start'] or '')


# ───────────────────────── 行业标准对照（种子） ─────────────────────────
STD = [
    ('IATF 16949:2016', '8.3', '产品和服务的设计和开发', 'APQP 项目 / PFMEA'),
    ('IATF 16949:2016', '8.5.1.1', '控制计划', 'PFMEA / 控制计划'),
    ('IATF 16949:2016', '8.5.6.1', '变更控制', '4M 变更 / 工程变更 ECN'),
    ('IATF 16949:2016', '8.7', '不合格输出的控制', '不合格品 / 批次冻结 / 返修复检'),
    ('IATF 16949:2016', '9.1.1.1', '制造过程的监视和测量', 'SPC / 首检放行'),
    ('IATF 16949:2016', '7.1.5.1.1', '测量系统分析', 'MSA'),
    ('IATF 16949:2016', '7.1.5.2', '测量溯源', '量检具'),
    ('IATF 16949:2016', '8.4.2.4', '供应商监视', '供应商 / SCAR'),
    ('IATF 16949:2016', '9.2.2.3', '制造过程审核', '分层审核 LPA'),
    ('IATF 16949:2016', '10.2.3', '问题解决', '8D 报告'),
    ('IATF 16949:2016', '8.5.2.1', '标识和可追溯性', '质量追溯 / 一件一码'),
    ('IATF 16949:2016', '8.5.1.5', '全面生产维护', '点检保养 / OEE'),
    ('ISO 9001:2015', '7.5', '成文信息', '受控文件'),
    ('ISO 9001:2015', '9.3', '管理评审', '质量概览 / AI 日报'),
    ('GB/T 2828.1-2012', '—', '计数抽样检验程序', '检验模板 / 抽样方案'),
    ('GB/T 43555-2023', '—', '智能服务 预测性维护', '设备健康 / 预测维护'),
    ('ISA-95 (IEC 62264)', '—', '企业与控制系统集成', '工厂模型 / ERP 集成'),
    ('IEC 62541 (OPC UA)', '—', 'OPC 统一架构', '数据源与采集点'),
]


def seed_std(c):
    if db.rows(c, 'std_mapping'):
        return
    for s, cl, ti, tg in STD:
        db.insert(c, 'std_mapping', {'standard': s, 'clause': cl, 'title': ti, 'target': tg, 'status': 'active'})


# ───────────────────────── 配置引用分析 ─────────────────────────
def config_refs(c, entity=None) -> list:
    """每个对象被哪些配置用到：自定义字段、表单、审批流程、报表、校验 / 默认值 / 预警 / SLA / 脱敏 / 留存规则、单据转换、AI 开发台单据规则。"""
    from .. import docflow
    from ..impl import flows
    from ..schema import BY_NAME
    out = []

    def add(ent, kind, name, detail, link):
        if entity and ent != entity:
            return
        e = BY_NAME.get(ent)
        out.append({'entity': ent, 'label': _tr(e.label) if e else ent, 'kind': kind, 'name': name, 'detail': detail, 'link': link})
    try:
        from ..impl import cf
        for ent in BY_NAME:
            for d in cf.fields(ent):
                add(ent, _tr('自定义字段'), d.get('label') or d['key'], d['key'], '/impl/fields')
    except Exception:   # noqa: BLE001
        pass
    try:
        from ..schema_impl import T as IT
        for r in c.execute(sa.select(IT['form_layout'])).mappings():
            add(r['entity'], _tr('表单配置'), r.get('entity'), '', '/impl/forms')
    except Exception:   # noqa: BLE001
        pass
    for r in c.execute(sa.select(flows.T('approval_flow'))).mappings():
        add(r['entity'], _tr('审批流程'), r['name'], r.get('action') or '', '/impl/flows')
    try:
        from ..impl.reports import T as RT, get_ds
        for r in c.execute(sa.select(RT())).mappings():
            try:
                ent = get_ds(r['dataset']).entity
            except Exception:   # noqa: BLE001
                continue
            add(ent, _tr('报表'), r['name'], r['dataset'], '/impl/reports')
    except Exception:   # noqa: BLE001
        pass
    for ent_name, kind, label_f, detail_f, link in (('validation_rule', _tr('校验规则'), 'name', 'expression', '/e/validation_rule'),
                                                     ('default_matrix', _tr('字段默认值'), 'name', 'field', '/e/default_matrix'),
                                                     ('mask_rule', _tr('脱敏'), 'field', 'method', '/e/mask_rule'),
                                                     ('retention_policy', _tr('数据留存'), 'name', 'keep_days', '/e/retention_policy'),
                                                     ('sla_rule', 'SLA', 'name', 'limit_h', '/e/sla_rule')):
        for r in db.rows(c, ent_name):
            if r.get('entity'):
                add(r['entity'], kind, r.get(label_f) or '', str(r.get(detail_f) or '')[:120], link)
    try:
        from ..impl.reports import get_ds
        for r in db.rows(c, 'alert_rule'):
            try:
                add(get_ds(r['dataset']).entity, _tr('预警规则'), r['name'], r.get('measure') or '', '/e/alert_rule')
            except Exception:   # noqa: BLE001
                pass
    except Exception:   # noqa: BLE001
        pass
    for r in docflow.RULES.values():
        add(r.source, _tr('单据转换（源）'), _tr(r.label), r.code, '/system/docflow')
        add(r.target, _tr('单据转换（目标）'), _tr(r.label), r.code, '/system/docflow')
    return out
