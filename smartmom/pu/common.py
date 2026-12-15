"""采购与供应商覆盖的公共部分：参数、取数小工具、保存钩子登记、通知（站内 + 供应商联系人）、供应商的冻结状态（冻结单 / 黑名单 / 主数据冻结）。"""
from datetime import date, datetime, timedelta

import sqlalchemy as sa
from fastapi import HTTPException

from .. import db
from ..db import clock
from ..i18n import _tr
from ..schema import BY_NAME, TABLES

# 参数：键 → (默认值, 分组, 说明)。界面：采购工作台 › 参数（/api/pu/params）
PARAMS = {
    'pu_cert_warn_days': ('30', 'cert', '证照到期前这些天进入“即将到期”（证照类型 / 证照上填了预警天数的优先）'),
    'pu_cert_auto_freeze': ('1', 'cert', '强制证照过期后自动冻结供应商：1 = 是'),
    'pu_cert_freeze_scope': ('order', 'cert', '证照过期自动冻结的范围：order 禁止下单 / delivery / invoice / payment / posting / all'),
    'pu_cert_remind_role': ('buyer', 'cert', '换证提醒的接收角色（另发给换证责任人和供应商的质量联系人）'),
    'pu_onboard_required': ('0', 'freeze', '供应商必须有“已准入”的准入申请才能下单：1 = 是'),
    'pu_freeze_md': ('1', 'freeze', '全面冻结 / 黑名单生效时同时冻结主数据档案（主数据的引用拦截随之生效）：1 = 是'),
    'pu_freeze_po_hold': ('0', 'freeze', '执行冻结（禁止下单 / 全面冻结）时把该供应商的草稿订单取消：1 = 是'),
    'pu_grade_block': ('1', 'freeze', '分级档位“不允许下新单”时拦截下单：1 = 是'),
    'pu_cat_block': ('1', 'freeze', '供货品类认可暂停 / 撤销 / 过期时拦截下单：1 = 是'),
    'pu_cert_block': ('1', 'freeze', '缺少“缺失时阻断下单”的证照（或已过期）时拦截下单：1 = 是'),
    'pu_audit_deduct': ('10,3,0', 'audit', '现场稽核发现项默认扣分：严重, 一般, 观察（发现项没填扣分时用）'),
    'pu_audit_veto': ('1', 'audit', '有严重不符合时稽核结论 = “否决项触发”：1 = 是'),
    'pu_tol_on': ('1', 'tol', '收货按容差策略检查（有启用的策略时优先于 ERP 参数“超收比例”）：1 = 是'),
    'pu_tol_dates': ('1', 'tol', '检查提前 / 延迟到货：1 = 是'),
    'pu_inv_tol_pct': ('1', 'settle', '发票与收货金额差异容差 %：付款申请提交时超出就拦下'),
    'pu_pay_need_verified': ('1', 'settle', '付款申请的收款账户必须已核验、没有付款冻结：1 = 是'),
    'pu_pay_need_statement': ('0', 'settle', '付款前供应商当期对账单必须已确认：1 = 是'),
    'pu_pay_manual': ('1', 'settle', '允许“手工登记实付（仅作记录）”：1 = 允许；0 = 只能由系统付款单 / ERP 回传'),
    'pu_kpi_grade': ('A:90,B:80,C:70', 'kpi', '记分卡等级线（综合得分）'),
    'pu_kpi_scar_below': ('70', 'kpi', '综合得分低于这个分数时建议发 SCAR'),
    'pu_kpi_down_level': ('D', 'kpi', '绩效等级为这一级时触发降级建议'),
    'pu_limit_check': ('1', 'general', '审批时按“采购员与职责”的审批限额检查（申请 / 订单 / 合同）：1 = 是'),
    'pu_contract_warn_days': ('30', 'general', '合同到期前这些天标“即将到期”'),
    'pu_price_hist_days': ('365', 'general', '取价：历史价往前找多少天的订单'),
    'pu_rfq_min_reply': ('3', 'general', '询价应答不足：已回复家数低于这个数'),
    'pu_eval_apply': ('change', 'general', '评估审核后分级变化：change = 起草调级单；direct = 直接改供应商分级；off = 不处理'),
    'pu_jobs': ('1', 'general', '后台作业（证照到期、自动冻结 / 解冻、合同 / 价目表到期、付款逾期、调级生效、订阅推送）：0 = 关闭'),
}
GROUPS = {'cert': '资质预警', 'freeze': '准入冻结策略', 'audit': '现场稽核', 'tol': '容差策略', 'settle': '结算策略', 'kpi': '绩效指标', 'general': '采购参数'}
STEP_LABEL = {'order': '下单', 'delivery': '收货', 'invoice': '开票', 'payment': '付款', 'posting': '记账'}
SCOPE_STEPS = {'order': ['order'], 'delivery': ['delivery'], 'invoice': ['invoice'], 'payment': ['payment'], 'posting': ['posting'],
               'all': ['order', 'delivery', 'invoice', 'payment', 'posting']}
CHECKPOINT = {'order': '采购订单保存 / 审批 / 下发、请购转订单', 'delivery': '到货通知、收货送检', 'invoice': '采购发票登记', 'payment': '付款申请、登记付款',
              'posting': '凭证生成（入库 / 退供 / 付款）'}


def p(c, key):
    v = db.setting(c, key)
    return PARAMS[key][0] if v in (None, '') else str(v)


def pf(c, key) -> float:
    try:
        return float(p(c, key))
    except ValueError:
        return float(PARAMS[key][0])


def on(c, key) -> bool:
    return p(c, key) == '1'


def today() -> date:
    return clock.now().date()


def as_date(v):
    if v in (None, ''):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise HTTPException(400, _tr('日期格式不对：{v}（应为 YYYY-MM-DD）', v=v))


def num(v, d=0.0) -> float:
    try:
        return float(v) if v not in (None, '') else d
    except (TypeError, ValueError):
        return d


def r2(v) -> float:
    return round(float(v or 0) + 1e-9, 2)


def r4(v) -> float:
    return round(float(v or 0), 4)


def who(user) -> str:
    return (user or {}).get('name') or (user or {}).get('username') or _tr('系统')


def need(cond, msg, code=400):
    if not cond:
        raise HTTPException(code, msg)


def label(c, entity, rid) -> str:
    if not rid:
        return ''
    r = db.get(c, entity, int(rid))
    if not r:
        return f'#{rid}'
    from ..crud import label_of
    return label_of(r)


def sup_label(c, sid) -> str:
    return label(c, 'supplier', sid)


def mat_label(c, mid) -> str:
    return label(c, 'material', mid)


def enum_label(entity, field, value) -> str:
    f = next((x for x in BY_NAME[entity].fields if x.name == field), None)
    return _tr((f.enum or {}).get(value, value)) if f is not None and f.enum and value is not None else (value or '')


def lines(c, entity, fk, pid) -> list[dict]:
    t = TABLES[entity]
    order = [t.c.seq, t.c.id] if 'seq' in t.c else [t.c.id]
    return db.rows(c, entity, t.c[fk] == pid, order=order)


def quiet(c, entity, rid, vals):
    """只改变了的字段（避免无谓的审计和递归）。"""
    cur = db.get(c, entity, rid)
    if not cur:
        return
    ch = {k: v for k, v in vals.items() if cur.get(k) != v}
    if ch:
        db.update(c, entity, rid, ch, raw=True)


def split_list(text) -> list[str]:
    """逗号 / 分号 / 空白分隔的列表。"""
    import re
    return [x for x in re.split(r'[,;\s\uff0c\uff1b\u3001]+', text or '') if x]


def count(c, entity, *conds) -> int:
    t = TABLES[entity]
    q = sa.select(sa.func.count()).select_from(t)
    if conds:
        q = q.where(sa.and_(*conds))
    return int(c.execute(q).scalar() or 0)


def next_seq(c, entity, fk, pid) -> int:
    t = TABLES[entity]
    return int(c.execute(sa.select(sa.func.coalesce(sa.func.max(t.c.seq), 0)).where(t.c[fk] == pid)).scalar() or 0) + 10


# ───────── 保存钩子登记（pu/__init__._on_save 分发） ─────────
ON_SAVE: dict = {}


def saved(*entities):
    def deco(fn):
        for e in entities:
            ON_SAVE.setdefault(e, []).append(fn)
        return fn
    return deco


# ───────── 通知 ─────────
def notify(c, title, content='', role='buyer', user=None, link=None, level='info'):
    """站内通知（走系统管理的消息通道：站内 + 按通道配置转发）。"""
    try:
        from ..sysadmin import channels
        channels.send(c, 'inbox', title, content, role=role, user=user, link=link, level=level)
    except Exception:   # noqa: BLE001 —— 通道不可用时直接写站内信
        db.insert(c, 'notice', {'title': (title or '')[:190], 'content': content, 'to_role': role, 'to_user': user, 'channel': 'inbox', 'level': level, 'link': link,
                                'source': _tr('采购'), 'read': False, 'time': clock.now()}, raw=True)


def contacts_for(c, supplier, kind=None) -> list[dict]:
    """供应商的有效联系人（接收通知类型包含 kind 的；主联系人在前）。"""
    t = TABLES['pu_contact']
    out = []
    for x in db.rows(c, 'pu_contact', t.c.supplier == int(supplier), order=(t.c.is_primary.desc(), t.c.id)):
        if x.get('active') is False or x.get('md_status') in ('frozen', 'archived'):
            continue
        kinds = split_list(x.get('notify_types'))
        if kind and kinds and kind not in kinds:
            continue
        out.append(x)
    return out


def notify_supplier(c, supplier, kind, title, content='', link=None) -> int:
    """通知供应商：发给接收这类通知的联系人（有邮箱且配置了邮件通道时外发），同时给采购员站内留底。返回联系人数。"""
    from ..sysadmin import channels
    n = 0
    for x in contacts_for(c, supplier, kind):
        if x.get('email'):
            try:
                channels.send(c, 'email', title, content, to=x['email'])
            except Exception:   # noqa: BLE001
                pass
        n += 1
    notify(c, title, content + ('\n' + _tr('已通知供应商联系人 {n} 人', n=n) if n else '\n' + _tr('供应商没有登记接收这类通知的联系人')), role='buyer', link=link)
    return n


# ───────── 供应商冻结状态 ─────────
def frozen_steps(c, supplier) -> dict:
    """供应商当前受阻的业务环节：{环节: 原因}。来源：冻结中的冻结单、生效中的黑名单、主数据档案已冻结 / 已归档。"""
    if not supplier:
        return {}
    out: dict = {}
    s = db.get(c, 'supplier', int(supplier)) or {}
    ft = TABLES['pu_freeze']
    for f in db.rows(c, 'pu_freeze', ft.c.supplier == int(supplier), ft.c.status == 'frozen'):
        for st in SCOPE_STEPS.get(f['scope'], []):
            out.setdefault(st, _tr('冻结单 {c}', c=f['code']))
    bt = TABLES['pu_blacklist']
    bl = db.rows(c, 'pu_blacklist', bt.c.supplier == int(supplier), bt.c.stage.in_(('active', 'lifting')), limit=1)
    if bl:
        for st in SCOPE_STEPS['all']:
            out.setdefault(st, _tr('黑名单 {c}', c=bl[0]['code']))
    if s.get('md_status') in ('frozen', 'archived'):
        for st in SCOPE_STEPS['all']:
            out.setdefault(st, _tr('主数据档案已冻结'))
    return out


def check_step(c, supplier, step):
    """环节受阻 → 409（X-Gate: pu_freeze）。"""
    fs = frozen_steps(c, supplier)
    if step in fs:
        raise HTTPException(409, _tr('供应商 {s} 已冻结“{st}”（{why}），不能继续', s=sup_label(c, supplier), st=_tr(STEP_LABEL[step]), why=fs[step]),
                            headers={'X-Gate': 'pu_freeze'})


def refresh_supplier(c, supplier):
    """供应商主档上的采购侧显示字段：采购冻结 / 受阻环节 / 黑名单 / 生命周期。"""
    if not supplier:
        return
    s = db.get(c, 'supplier', int(supplier))
    if not s:
        return
    fs = frozen_steps(c, supplier)
    steps = [k for k in SCOPE_STEPS['all'] if k in fs]
    top = 'none' if not steps else 'all' if len(steps) == 5 else steps[0]
    bt = TABLES['pu_blacklist']
    black = bool(db.rows(c, 'pu_blacklist', bt.c.supplier == int(supplier), bt.c.stage.in_(('active', 'lifting')), limit=1))
    stage = 'black' if black else 'draft' if s.get('md_status') == 'draft' else 'review' if s.get('md_status') == 'review' else \
        'disabled' if (s.get('active') is False or s.get('md_status') == 'archived') else 'strategic' if s.get('strategy') == 'strategic' else \
        'qualified' if (s.get('qual') in (None, 'approved') and _onboarded(c, supplier)) or s.get('strategy') in ('preferred', 'approved') else 'potential'
    quiet(c, 'supplier', s['id'], {'pu_freeze': top, 'pu_freeze_text': _tr('、').join(_tr(STEP_LABEL[k]) for k in steps), 'pu_black': black, 'pu_stage': stage})


def _onboarded(c, supplier) -> bool:
    t = TABLES['pu_onboard']
    return bool(db.rows(c, 'pu_onboard', t.c.supplier == int(supplier), t.c.status == 'approved', limit=1))


def open_pos(c, supplier) -> list[dict]:
    """在途订单：没关闭 / 取消、还有未到的。"""
    t = TABLES['purchase_order']
    return db.rows(c, 'purchase_order', t.c.supplier == int(supplier), t.c.status.in_(('draft', 'approved', 'sent', 'partial')))


def spend(c, supplier=None, days=365, material=None) -> float:
    """近 days 天采购额（已入库收货的价税合计）。"""
    r = TABLES['purchase_receipt']
    q = sa.select(sa.func.coalesce(sa.func.sum(r.c.total), 0)).where((r.c.status == 'done') & (r.c.receive_date >= today() - timedelta(days=days)))
    if supplier:
        q = q.where(r.c.supplier == int(supplier))
    return r2(c.execute(q).scalar())


def lookup_po_line(c, po_id, seq):
    t = TABLES['po_line']
    return db.get(c, 'po_line', purchase_order=int(po_id), seq=int(seq)) if seq not in (None, '') else None


def employee_of(c, user):
    """当前用户对应的员工（账号上关联了员工，或员工姓名 = 用户姓名）。"""
    if not user:
        return None
    if user.get('employee'):
        return db.get(c, 'employee', int(user['employee']))
    if user.get('name'):
        return db.get(c, 'employee', name=user['name'])
    return None


def buyer_of(c, user):
    """当前用户的“采购员与职责”（按登录账号，或按员工；只取有效期内、有效的）。"""
    if not user:
        return None
    t = TABLES['pu_buyer']
    d = today()
    cand = db.rows(c, 'pu_buyer', t.c.active.is_(True), t.c.username == user.get('username')) if user.get('username') else []
    if not cand:
        emp = employee_of(c, user)
        cand = db.rows(c, 'pu_buyer', t.c.active.is_(True), t.c.employee == emp['id']) if emp else []
    cand = [x for x in cand if (not x.get('valid_from') or x['valid_from'] <= d) and (not x.get('valid_to') or x['valid_to'] >= d)]
    if not cand:
        return None
    return max(cand, key=lambda x: (num(x.get('lim_po')), num(x.get('lim_req')), num(x.get('lim_contract'))))


def check_limit(c, user, kind, amount, what):
    """审批限额：kind = req / po / contract。参数 pu_limit_check 关闭、或当前用户没有“采购员与职责”记录时不检查。"""
    if not on(c, 'pu_limit_check') or user is None or (user.get('role') == 'admin' and not buyer_of(c, user)):
        return
    b = buyer_of(c, user)
    if not b:
        return
    lim = num(b.get({'req': 'lim_req', 'po': 'lim_po', 'contract': 'lim_contract'}[kind]))
    if lim and amount > lim + 0.005:
        raise HTTPException(409, _tr('{what} 金额 {a:,.2f} 超出你的审批限额 {l:,.2f}（{c}），请转有权限的人审批', what=what, a=amount, l=lim, c=b['code']),
                            headers={'X-Gate': 'pu_limit'})


def period_bounds(period: str):
    """'2026-10' / '2026Q3' / '2026H1' / '2026' → [开始, 结束)。"""
    s = (period or '').strip().upper()
    try:
        if 'Q' in s:
            y, q = int(s[:4]), int(s.split('Q')[1])
            st = date(y, 3 * q - 2, 1)
            en = date(y + (q == 4), (3 * q) % 12 + 1, 1)
        elif 'H' in s:
            y, h = int(s[:4]), int(s.split('H')[1])
            st, en = date(y, 1 if h == 1 else 7, 1), date(y + (h == 2), 7 if h == 1 else 1, 1)
        elif len(s) >= 7:
            y, m = int(s[:4]), int(s[5:7])
            st, en = date(y, m, 1), date(y + (m == 12), m % 12 + 1, 1)
        else:
            y = int(s[:4])
            st, en = date(y, 1, 1), date(y + 1, 1, 1)
    except (ValueError, IndexError):
        raise HTTPException(400, _tr('期间格式不对：{p}（如 2026-10、2026Q3、2026H1、2026）', p=period))
    return st, en


def prev_period(period: str) -> str:
    s = (period or '').strip().upper()
    if 'Q' in s:
        y, q = int(s[:4]), int(s.split('Q')[1])
        return f'{y - 1}Q4' if q == 1 else f'{y}Q{q - 1}'
    if 'H' in s:
        y, h = int(s[:4]), int(s.split('H')[1])
        return f'{y - 1}H2' if h == 1 else f'{y}H1'
    if len(s) >= 7:
        y, m = int(s[:4]), int(s[5:7])
        return f'{y - 1}-12' if m == 1 else f'{y}-{m - 1:02d}'
    return str(int(s[:4]) - 1)


def cur_quarter() -> str:
    d = today()
    return f'{d.year}Q{(d.month - 1) // 3 + 1}'


def parse_grade_lines(text, default='A:90,B:80,C:70'):
    """'A:90,B:80,C:70' → [('A', 90), ('B', 80), ('C', 70)]（从高到低），其余为 D。"""
    out = []
    for part in split_list(text or default):
        if ':' in part:
            k, v = part.split(':', 1)
            try:
                out.append((k.strip().upper(), float(v)))
            except ValueError:
                pass
    return sorted(out, key=lambda x: -x[1]) or parse_grade_lines(default)


def level_of(score, text) -> str | None:
    if score is None:
        return None
    for g, mn in parse_grade_lines(text):
        if score >= mn:
            return g
    return 'D'
