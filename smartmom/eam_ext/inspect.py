"""点检 / 巡检 / 保养（同一套：kind = spot / patrol / maint）。

  检查项（check_item）       判定规则摘要、结果判定（数字上下限 / 判断型 / 单选 / 多选 / 文本 / 拍照 / 备注）、一句话生成判定规则
  检查模板（check_template）  检查项组合、作业要求（防护 / 环境 / 注意事项）、启用 / 停用 / 复制新版本、按 SOP 起草检查项
  巡检点 / 巡检路线           关联设备 × 模板、点位顺序、汇总数、AI 优化巡检顺序（按设备坐标就近）
  计划（maint_plan 扩展）     频率 → 下次生成时间；后台到点生成工单（按设备 / 按路线），有效期到了标“已到期”
  工单（maint_record 扩展）   逐项结果（check_result）、开始 / 提交 / 复核 / 驳回 / 作废 / 取消、逾期；异常按检查项的“异常动作”生成整改 / 故障申报 / 通知；
                             记录状态（正常归档 / 异常待闭环 / 异常已闭环）随整改关闭变化；补录记录、批量补录
  整改（rectification）       开始 / 完成待复核 / 复核通过 / 驳回 / 作废 / 取消、超期；AI 起草整改措施
接口：/api/eam/work/*（执行页用）。
"""
from ..i18n import _tr
import calendar
import math
import re
from datetime import date, datetime, timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, HTTPException

from .. import crud, db, perms
from ..auth import current_user
from ..crud import action, attach_labels, out
from ..schema import TABLES
from ..schema_eam_ext import DTYPE, KIND
from .common import (at_time, code_for, deleted, fnum, jload, llm_json, need, notify, notify_employee, now, saved, split_list, state, tick, to_date, who)

router = APIRouter()
P_EXEC = perms.declare('eam.work.execute', '执行点检 / 巡检 / 保养工单（录入结果）', '设备运维')
PREFIX = {'spot': 'DJ{d}{n:03}', 'patrol': 'XJ{d}{n:03}', 'maint': 'BY{d}{n:03}'}
OK_WORDS = {'是', '正常', '合格', '有', '良好', '无异常', 'ok', 'yes', 'y', 'true', '1', 'pass', 'normal'}
BAD_WORDS = {'否', '异常', '不合格', '无', '损坏', '泄漏', 'ng', 'no', 'n', 'false', '0', 'fail', 'abnormal'}
OPEN = ('pending', 'doing', 'overdue')


# ───────────────────────── 检查项：规则摘要与判定 ─────────────────────────
def rule_text(it) -> str:
    dt, u = it.get('dtype') or 'judge', it.get('unit') or ''
    lo, hi = it.get('lo'), it.get('hi')
    if dt == 'number':
        if lo is not None and hi is not None:
            s = _tr('{lo}～{hi}{u}', lo=f'{lo:g}', hi=f'{hi:g}', u=u)
        elif lo is not None:
            s = f'≥ {lo:g}{u}'
        elif hi is not None:
            s = f'≤ {hi:g}{u}'
        else:
            s = _tr('记录数值')
        return s
    if dt == 'judge':
        return _tr('正常 = {v}', v=it.get('std') or _tr('是'))
    if dt in ('single', 'multi'):
        opts = split_list(it.get('options'))
        good = split_list(it.get('normal_opts'))
        return _tr('选项：{o}；正常：{g}', o='/'.join(opts) or '—', g='/'.join(good) or _tr('全部'))
    return {'text': _tr('文本记录'), 'photo': _tr('拍照留存'), 'remark': _tr('备注')}.get(dt, '')


@saved('check_item')
def _item_saved(c, rid, user, op):
    it = db.get(c, 'check_item', rid)
    if it.get('dtype') == 'number' and it.get('lo') is not None and it.get('hi') is not None and it['lo'] > it['hi']:
        raise HTTPException(400, _tr('下限不能大于上限'))
    if it.get('dtype') in ('single', 'multi') and not split_list(it.get('options')):
        raise HTTPException(400, _tr('单选 / 多选要填选项'))
    db.update(c, 'check_item', rid, {'rule_text': rule_text(it)[:190]}, raw=True)


def judge(it, value=None, text=None) -> str | None:
    """一项结果是否正常：'ok' / 'abnormal'；还没填返回 None。it = 检查项（或结果行里的快照：dtype / lo / hi / std / options / normal_opts）。"""
    dt = (it or {}).get('dtype') or 'judge'
    t = (str(text).strip() if text is not None else '')
    if t.lower() in ('abnormal', 'ng') or t == _tr('异常'):
        return 'abnormal'
    if dt == 'number':
        if value is None or value == '':
            m = re.search(r'-?\d+(\.\d+)?', t)
            if not m:
                return None
            value = float(m.group(0))
        v = fnum(value, None)
        if v is None:
            return None
        lo, hi = (it or {}).get('lo'), (it or {}).get('hi')
        return 'abnormal' if (lo is not None and v < lo) or (hi is not None and v > hi) else 'ok'
    if not t:
        return None
    if dt == 'judge':
        good = {x.lower() for x in split_list((it or {}).get('std'))} or OK_WORDS
        if t.lower() in good or t.lower() in OK_WORDS and not split_list((it or {}).get('std')):
            return 'ok'
        return 'abnormal' if t.lower() in BAD_WORDS or good else 'ok'
    if dt in ('single', 'multi'):
        good = set(split_list((it or {}).get('normal_opts')))
        if not good:
            return 'ok'
        picked = set(split_list(t))
        return 'ok' if picked and picked <= good else 'abnormal'
    return 'ok'


def parse_rule_sentence(text: str) -> dict:
    """一句话 → 检查项字段（规则版）。例：“油位在 1/3 到 2/3 之间，低于 1/3 转维修”、“主轴温度不超过 60℃”、“皮带无裂纹，拍照”。"""
    s = str(text or '')
    out = {}

    def num(x):
        x = x.strip()
        if '/' in x:
            a, b = x.split('/', 1)
            return round(float(a) / float(b), 4)
        return float(x)
    n = r'(-?\d+(?:\.\d+)?(?:/\d+)?)'
    m = re.search(n + r'\s*(?:到|至|~|～|-|—)\s*' + n, s)
    unit = re.search(r'(℃|°C|MPa|bar|kPa|Pa|mm/s|mm|A|V|kW|%|rpm|Hz|L|h|分钟|秒)', s)
    if m:
        out.update(dtype='number', lo=num(m.group(1)), hi=num(m.group(2)))
    else:
        m1 = re.search(r'(?:不超过|不高于|低于|小于|≤|<=|<|不大于|最高)\s*' + n, s)
        m2 = re.search(r'(?:不低于|不少于|高于|大于|≥|>=|>|至少|最低)\s*' + n, s)
        if m1 or m2:
            out['dtype'] = 'number'
            if m1:
                out['hi'] = num(m1.group(1))
            if m2:
                out['lo'] = num(m2.group(1))
    if unit and out.get('dtype') == 'number':
        out['unit'] = unit.group(1)
    if 'dtype' not in out:
        if re.search(r'拍照|照片|拍摄', s):
            out['dtype'] = 'photo'
        elif re.search(r'选项|单选|多选', s):
            out['dtype'] = 'single'
        else:
            out['dtype'] = 'judge'
            out['std'] = _tr('正常')
    if re.search(r'转维修|报修|维修', s):
        out['abn_action'] = 'repair'
    elif re.search(r'通知|上报', s):
        out['abn_action'] = 'notify'
    elif re.search(r'整改', s) or out.get('dtype') != 'photo':
        out['abn_action'] = 'rectify'
    name = re.split(r'[，,。；;（(]', s.strip())[0]
    name = re.sub(r'(在|应|需|要|不超过|不高于|低于|高于|不低于).*$', '', name).strip() or s[:20]
    out['name'] = name[:60]
    return out


@action('check_item', 'ai_rule')
def _item_ai(c, r, body, user):
    text = (body.get('text') or '').strip()
    need(text, _tr('请写一句话描述判定规则'))
    js = llm_json(_tr('把这句点检 / 巡检 / 保养要求转成检查项判定规则：“{t}”。输出 JSON：{{"dtype":"number|judge|single|multi|text|photo|remark","lo":数字或null,'
                      '"hi":数字或null,"unit":"","std":"判断型的正常结果","options":"逗号分隔","normal_opts":"逗号分隔","abn_action":"none|rectify|repair|notify"}}', t=text))
    by = 'llm'
    if not isinstance(js, dict) or js.get('dtype') not in DTYPE:
        js, by = parse_rule_sentence(text), 'rule'
    vals = {k: js.get(k) for k in ('dtype', 'lo', 'hi', 'unit', 'std', 'options', 'normal_opts', 'abn_action') if js.get(k) not in (None, '')}
    if vals.get('abn_action') not in (None, 'none', 'rectify', 'repair', 'notify'):
        vals.pop('abn_action')
    db.update(c, 'check_item', r['id'], vals)
    it = db.get(c, 'check_item', r['id'])
    db.update(c, 'check_item', r['id'], {'rule_text': rule_text(it)[:190]}, raw=True)
    return {'msg': (_tr('大模型') if by == 'llm' else _tr('规则')) + _tr('：已生成判定规则：{v}', v=rule_text(it)), 'by': by}


# ───────────────────────── 检查模板 ─────────────────────────
def tpl_counts(c, tid):
    items = db.rows(c, 'check_template_item', tpl=tid)
    mp = TABLES['maint_plan']
    plans = c.execute(sa.select(sa.func.count()).select_from(mp).where(mp.c.tpl == tid)).scalar() or 0
    db.update(c, 'check_template', tid, {'items': len(items), 'plans': plans}, raw=True)


@saved('check_template')
def _tpl_saved(c, rid, user, op):
    t = db.get(c, 'check_template', rid)
    req = []
    for f, ent in (('ppe', 'ppe_requirement'), ('env', 'env_requirement'), ('note', 'safety_note')):
        if t.get(f):
            x = db.get(c, ent, t[f])
            if x:
                req.append(x['name'])
    if t.get('std_minutes') and not t.get('std_hours'):
        db.update(c, 'check_template', rid, {'std_hours': round(t['std_minutes'] / 60, 2)}, raw=True)
    db.update(c, 'check_template', rid, {'requirement': _tr('；').join(req)[:190] or None}, raw=True)
    tpl_counts(c, rid)


@saved('check_template_item')
def _ti_saved(c, rid, user, op):
    ti = db.get(c, 'check_template_item', rid)
    t = db.get(c, 'check_template', ti['tpl'])
    it = db.get(c, 'check_item', ti['item'])
    if t and it and it.get('kind') and t.get('kind') and it['kind'] != t['kind']:
        raise HTTPException(400, _tr('检查项“{n}”是{k}项，不能加到{t}模板里', n=it['name'], k=_tr(KIND.get(it['kind'], it['kind'])), t=_tr(KIND.get(t['kind'], t['kind']))))
    if not ti.get('seq'):
        mx = max([x.get('seq') or 0 for x in db.rows(c, 'check_template_item', tpl=ti['tpl'])] or [0])
        db.update(c, 'check_template_item', rid, {'seq': mx + 10}, raw=True)
    tpl_counts(c, ti['tpl'])


@deleted('check_template_item')
def _ti_deleted(c, row):
    tpl_counts(c, row['tpl'])


@action('check_template', 'activate')
def _tpl_activate(c, r, body, user):
    state(r, 'draft', 'disabled')
    need(db.rows(c, 'check_template_item', tpl=r['id'], limit=1), _tr('模板还没有检查项'))
    db.update(c, 'check_template', r['id'], {'status': 'active'}, raw=True)


@action('check_template', 'disable')
def _tpl_disable(c, r, body, user):
    db.update(c, 'check_template', r['id'], {'status': 'disabled'}, raw=True)


def _bump(v):
    m = re.match(r'^[Vv]?(\d+)(?:\.(\d+))?$', str(v or 'V1.0'))
    if not m:
        return (v or 'V1') + '.1'
    return f'V{m.group(1)}.{int(m.group(2) or 0) + 1}'


@action('check_template', 'copy')
def _tpl_copy(c, r, body, user):
    keys = ('name', 'kind', 'template', 'category', 'level', 'std_minutes', 'std_hours', 'ppe', 'env', 'note', 'materials', 'tools')
    nid = db.insert(c, 'check_template', {**{k: r[k] for k in keys}, 'version': _bump(r.get('version')), 'status': 'draft'}, raw=False)
    for ti in db.rows(c, 'check_template_item', tpl=r['id'], order=TABLES['check_template_item'].c.seq):
        db.insert(c, 'check_template_item', {'tpl': nid, 'seq': ti['seq'], 'item': ti['item'], 'required': ti['required'], 'remark': ti['remark']}, raw=True)
    _tpl_saved(c, nid, user, 'create')
    n = db.get(c, 'check_template', nid)
    return {'msg': _tr('已复制为 {code} {v}（草稿）', code=n['code'], v=n['version']), 'id': nid}


def sop_items(text: str) -> list[dict]:
    """SOP 正文 → 检查项（规则版）：按行 / 句拆，每条用一句话解析器判定数据类型和上下限。"""
    out = []
    for line in re.split(r'[\n。；;]+', str(text or '')):
        line = re.sub(r'^\s*(\d+[.、)）]|[-*•·]|（\d+）|\(\d+\))\s*', '', line).strip()
        if len(line) < 3 or len(line) > 120 or re.match(r'^(目的|范围|职责|注意|说明|备注|工具|物料)[:：]?$', line):
            continue
        it = parse_rule_sentence(line)
        it['name'] = it['name'] or line[:40]
        out.append(it)
    return out[:40]


@action('check_template', 'ai_items')
def _tpl_ai(c, r, body, user):
    text = (body.get('text') or '').strip()
    need(text, _tr('请贴 SOP / 作业指导书正文'))
    js = llm_json(_tr('从这份{k}作业指导书里提取检查项，输出 JSON：{{"items":[{{"name":"检查项","dtype":"number|judge|single|multi|text|photo|remark","lo":null,"hi":null,'
                      '"unit":"","std":"","options":"","normal_opts":"","abn_action":"rectify|repair|notify|none"}}]}}。正文：\n{t}', k=_tr(KIND.get(r['kind'], '')), t=text[:6000]))
    items, by = None, 'llm'
    if isinstance(js, dict) and isinstance(js.get('items'), list):
        items = [x for x in js['items'] if isinstance(x, dict) and x.get('name') and x.get('dtype') in DTYPE]
    if not items:
        items, by = sop_items(text), 'rule'
    need(items, _tr('没有识别出检查项'))
    have = {db.get(c, 'check_item', x['item'])['name'] for x in db.rows(c, 'check_template_item', tpl=r['id']) if db.get(c, 'check_item', x['item'])}
    seq = max([x.get('seq') or 0 for x in db.rows(c, 'check_template_item', tpl=r['id'])] or [0])
    n = 0
    for x in items:
        name = str(x['name'])[:60]
        if name in have:
            continue
        it = db.get(c, 'check_item', name=name, kind=r['kind'])
        if not it:
            iid = db.insert(c, 'check_item', {'name': name, 'kind': r['kind'], 'dtype': x.get('dtype') or 'judge', 'lo': x.get('lo'), 'hi': x.get('hi'),
                                              'unit': x.get('unit') or None, 'std': x.get('std') or None, 'options': x.get('options') or None,
                                              'normal_opts': x.get('normal_opts') or None, 'abn_action': x.get('abn_action') or 'rectify', 'status': 'active'})
            _item_saved(c, iid, user, 'create')
        else:
            iid = it['id']
        seq += 10
        db.insert(c, 'check_template_item', {'tpl': r['id'], 'seq': seq, 'item': iid, 'required': True}, raw=True)
        have.add(name)
        n += 1
    tpl_counts(c, r['id'])
    return {'msg': (_tr('大模型') if by == 'llm' else _tr('规则')) + _tr('：已起草 {n} 个检查项，请核对后启用模板', n=n), 'by': by}


def tpl_items(c, tid) -> list[dict]:
    if not tid:
        return []
    out = []
    for ti in db.rows(c, 'check_template_item', tpl=tid, order=TABLES['check_template_item'].c.seq):
        it = db.get(c, 'check_item', ti['item'])
        if it and it.get('status') != 'disabled':
            out.append({**it, 'required': ti['required'] if ti['required'] is not None else True})
    return out


# ───────────────────────── 巡检点 / 巡检路线 ─────────────────────────
def point_counts(c, pid):
    eqs = db.rows(c, 'patrol_point_eq', point=pid)
    tps = sorted({db.get(c, 'check_template', x['tpl'])['code'] for x in eqs if x.get('tpl') and db.get(c, 'check_template', x['tpl'])})
    rp = TABLES['patrol_route_point']
    routes = c.execute(sa.select(sa.func.count(sa.distinct(rp.c.route))).where(rp.c.point == pid)).scalar() or 0
    db.update(c, 'patrol_point', pid, {'equipments': len({x['equipment'] for x in eqs}), 'templates': ', '.join(tps)[:190] or None, 'routes': routes}, raw=True)


def route_counts(c, rid):
    pts = db.rows(c, 'patrol_route_point', route=rid)
    eqs, tps = set(), set()
    for p in pts:
        for x in db.rows(c, 'patrol_point_eq', point=p['point']):
            eqs.add(x['equipment'])
            if x.get('tpl'):
                tps.add(x['tpl'])
    db.update(c, 'patrol_route', rid, {'points': len(pts), 'equipments': len(eqs), 'templates': len(tps)}, raw=True)


@saved('patrol_point_eq')
def _ppe_saved(c, rid, user, op):
    x = db.get(c, 'patrol_point_eq', rid)
    if x.get('tpl'):
        t = db.get(c, 'check_template', x['tpl'])
        if t and t.get('kind') != 'patrol':
            raise HTTPException(400, _tr('巡检点只能用巡检模板'))
    point_counts(c, x['point'])
    for rp in db.rows(c, 'patrol_route_point', point=x['point']):
        route_counts(c, rp['route'])


@deleted('patrol_point_eq')
def _ppe_deleted(c, row):
    point_counts(c, row['point'])
    for rp in db.rows(c, 'patrol_route_point', point=row['point']):
        route_counts(c, rp['route'])


@saved('patrol_route_point')
def _rp_saved(c, rid, user, op):
    x = db.get(c, 'patrol_route_point', rid)
    if not x.get('seq'):
        mx = max([y.get('seq') or 0 for y in db.rows(c, 'patrol_route_point', route=x['route'])] or [0])
        db.update(c, 'patrol_route_point', rid, {'seq': mx + 10}, raw=True)
    route_counts(c, x['route'])
    point_counts(c, x['point'])


@deleted('patrol_route_point')
def _rp_deleted(c, row):
    route_counts(c, row['route'])
    point_counts(c, row['point'])


def _point_xy(c, pid):
    xs = []
    for x in db.rows(c, 'patrol_point_eq', point=pid):
        e = db.get(c, 'equipment', x['equipment'])
        if e and e.get('x') is not None and e.get('y') is not None:
            xs.append((e['x'], e['y']))
    return (sum(a for a, _ in xs) / len(xs), sum(b for _, b in xs) / len(xs)) if xs else None


@action('patrol_route', 'ai_order')
def _route_order(c, r, body, user):
    """巡检顺序（规则版）：按巡检点关联设备的平均坐标，从第一个点开始最近邻走一遍；没有坐标的按车间 / 区域 / 编码排在后面。"""
    pts = db.rows(c, 'patrol_route_point', route=r['id'], order=TABLES['patrol_route_point'].c.seq)
    need(len(pts) >= 2, _tr('路线至少要两个巡检点'))
    xy = {p['id']: _point_xy(c, p['point']) for p in pts}
    have = [p for p in pts if xy[p['id']]]
    rest = [p for p in pts if not xy[p['id']]]
    order = []
    if have:
        cur = have.pop(0)
        order.append(cur)
        while have:
            cx, cy = xy[cur['id']]
            nxt = min(have, key=lambda p: math.hypot(xy[p['id']][0] - cx, xy[p['id']][1] - cy))
            have.remove(nxt)
            order.append(nxt)
            cur = nxt

    def key(p):
        pt = db.get(c, 'patrol_point', p['point']) or {}
        return (pt.get('workshop') or 0, pt.get('area') or '', pt.get('code') or '')
    order += sorted(rest, key=key)
    dist = 0.0
    for a, b in zip(order, order[1:]):
        if xy[a['id']] and xy[b['id']]:
            dist += math.hypot(xy[a['id']][0] - xy[b['id']][0], xy[a['id']][1] - xy[b['id']][1])
    for i, p in enumerate(order):
        db.update(c, 'patrol_route_point', p['id'], {'seq': (i + 1) * 10}, raw=True)
    return {'msg': _tr('已按就近原则重排 {n} 个巡检点，路线全长约 {d:.0f} m', n=len(order), d=dist)}


# ───────────────────────── 计划：下次生成时间 ─────────────────────────
def next_time(c, p, after: datetime) -> datetime | None:
    """计划在 after 之后的下一个生成时刻；不在有效期里返回 None。"""
    f = p.get('freq')
    if not f:
        return None
    vf, vt = to_date(p.get('valid_from')), to_date(p.get('valid_to'))
    start = max(after, datetime.combine(vf, datetime.min.time())) if vf else after
    d = start.date()
    cand = None
    if f == 'shift':
        shifts = [s for s in db.rows(c, 'shift') if s.get('active') is not False and s.get('start')]
        times = sorted({s['start'] for s in shifts}) or [p.get('exec_time') or '08:00']
        for k in range(0, 3):
            for s in times:
                t = at_time(d + timedelta(days=k), s)
                if t > start:
                    cand = t
                    break
            if cand:
                break
    elif f == 'daily':
        t = at_time(d, p.get('exec_time'))
        cand = t if t > start else t + timedelta(days=1)
    elif f == 'weekly':
        wd = int(p.get('weekday') or 1)
        for k in range(0, 8):
            day = d + timedelta(days=k)
            t = at_time(day, p.get('exec_time'))
            if day.isoweekday() == wd and t > start:
                cand = t
                break
    elif f == 'monthly':
        md = int(p.get('monthday') or 1)
        y, m = d.year, d.month
        for _ in range(0, 3):
            day = date(y, m, min(md, calendar.monthrange(y, m)[1]))
            t = at_time(day, p.get('exec_time'))
            if t > start:
                cand = t
                break
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    elif f == 'cycle':
        n = max(1, int(p.get('cycle_days') or 1))
        base = p.get('next_gen') or (datetime.combine(to_date(p.get('last_done')), datetime.min.time()) if p.get('last_done') else None)
        t = at_time((base or start).date(), p.get('exec_time'))
        while t <= start:
            t += timedelta(days=n)
        cand = t
    if cand and vt and cand.date() > vt:
        return None
    return cand


def plan_kind(p) -> str:
    return {'spot': 'spot', 'patrol': 'patrol', 'maint': 'maint', 'lube': 'maint'}.get(p.get('mtype') or 'spot', 'spot')


def plan_equipment(c, p) -> list[int]:
    ids = [x['equipment'] for x in db.rows(c, 'maint_plan_eq', plan=p['id'])]
    if p.get('equipment') and p['equipment'] not in ids:
        ids.insert(0, p['equipment'])
    return ids


@saved('maint_plan')
def _plan_saved(c, rid, user, op):
    p = db.get(c, 'maint_plan', rid)
    vals = {}
    k = plan_kind(p)
    if p.get('freq'):
        if k == 'patrol':
            need(p.get('route'), _tr('巡检计划要绑定巡检路线'))
            if p.get('gen_rule') != 'by_route':
                vals['gen_rule'] = 'by_route'
        else:
            need(plan_equipment(c, p), _tr('请选择点检 / 保养的设备（表头设备或计划设备明细）'))
        if p.get('tpl'):
            t = db.get(c, 'check_template', p['tpl'])
            if t and t.get('kind') != k:
                raise HTTPException(400, _tr('模板类型和计划类型不一致'))
        if (p.get('status') or 'active') == 'active':
            vals['next_gen'] = next_time(c, p, max(now(), p['next_gen'] - timedelta(seconds=1)) if p.get('next_gen') and p['next_gen'] > now() else now())
    if vals:
        db.update(c, 'maint_plan', rid, vals, raw=True)
    if p.get('tpl'):
        tpl_counts(c, p['tpl'])


@saved('maint_plan_eq')
def _pe_saved(c, rid, user, op):
    x = db.get(c, 'maint_plan_eq', rid)
    _plan_saved(c, x['plan'], user, 'update')


@action('maint_plan', 'enable')
def _plan_enable(c, r, body, user):
    db.update(c, 'maint_plan', r['id'], {'status': 'active'}, raw=True)
    _plan_saved(c, r['id'], user, 'update')
    p = db.get(c, 'maint_plan', r['id'])
    return {'msg': _tr('已启用，下次生成：{t}', t=db.jsonable(p.get('next_gen')) or '—')}


@action('maint_plan', 'disable')
def _plan_disable(c, r, body, user):
    db.update(c, 'maint_plan', r['id'], {'status': 'disabled', 'next_gen': None}, raw=True)


@action('maint_plan', 'generate')
def _plan_generate(c, r, body, user):
    ids = generate(c, r, now(), source='manual' if body.get('manual') else 'plan', user=user)
    return {'msg': _tr('已生成 {n} 张工单', n=len(ids)) if ids else _tr('这个时间点的工单已经生成过了'), 'ids': ids}


# ───────────────────────── 生成工单 ─────────────────────────
def _line(it, seq, equipment=None, point=None, required=True):
    return {'seq': seq, 'equipment': equipment, 'point': point, 'item': it.get('id'), 'item_name': it.get('name'), 'dtype': it.get('dtype') or 'judge',
            'required': bool(required)}


def new_order(c, kind, *, source='manual', plan=None, equipment=None, route=None, tpl=None, plan_time=None, due_hours=None, executor=None, team=None,
              level=None, user=None) -> int:
    """建一张点检 / 巡检 / 保养工单并按模板 / 路线铺好逐项结果行。"""
    plan_time = plan_time or now()
    code = code_for(c, 'maint_record', PREFIX.get(kind, PREFIX['spot']))
    oid = db.insert(c, 'maint_record', {'code': code, 'kind': kind, 'source': source, 'status': 'pending', 'plan': plan['id'] if plan else None,
                                        'equipment': equipment, 'route': route, 'tpl': tpl, 'level': level, 'plan_time': plan_time,
                                        'due_time': plan_time + timedelta(hours=float(due_hours or 8)), 'executor': executor, 'team': team,
                                        'items_total': 0, 'abnormal': 0, 'record_status': None}, raw=True)
    lines = []
    seq = 0
    if kind == 'patrol' and route:
        for rp in db.rows(c, 'patrol_route_point', route=route, order=TABLES['patrol_route_point'].c.seq):
            pes = db.rows(c, 'patrol_point_eq', point=rp['point'])
            if not pes:
                for it in tpl_items(c, tpl):
                    seq += 1
                    lines.append(_line(it, seq, None, rp['point'], it['required']))
            for pe in pes:
                for it in tpl_items(c, pe.get('tpl') or tpl):
                    seq += 1
                    lines.append(_line(it, seq, pe['equipment'], rp['point'], it['required']))
    else:
        items = tpl_items(c, tpl)
        if not items and plan and plan.get('items'):           # 老计划：内容是文本，每行一项（判断型）
            items = [{'id': None, 'name': x[:100], 'dtype': 'judge', 'required': True} for x in split_list(plan['items'])]
        for it in items:
            seq += 1
            lines.append(_line(it, seq, equipment, None, it.get('required', True)))
    for ln in lines:
        db.insert(c, 'check_result', {**ln, 'wo': oid}, raw=True)
    recount(c, oid)
    return oid


def generate(c, p, slot: datetime, source='plan', user=None) -> list[int]:
    """按计划生成一个时间点的工单（同一计划同一时间点同一设备只生成一次）。"""
    k = plan_kind(p)
    mt = TABLES['maint_record']
    exist = {(r[0] or 0) for r in c.execute(sa.select(mt.c.equipment).where((mt.c.plan == p['id']) & (mt.c.plan_time == slot))).all()}
    ids = []
    base = dict(source=source, plan=p, tpl=p.get('tpl'), plan_time=slot, due_hours=p.get('due_hours') or 8, executor=p.get('owner'), team=p.get('team'),
                level=p.get('level'), user=user)
    if k == 'patrol':
        if 0 not in exist and None not in exist and p.get('route'):
            ids.append(new_order(c, 'patrol', route=p['route'], **base))
    else:
        for eid in plan_equipment(c, p):
            if eid in exist:
                continue
            ids.append(new_order(c, k, equipment=eid, **base))
    if ids:
        db.update(c, 'maint_plan', p['id'], {'orders': (p.get('orders') or 0) + len(ids)}, raw=True)
        for oid in ids:
            o = db.get(c, 'maint_record', oid)
            if o.get('executor'):
                notify_employee(c, o['executor'], _tr('新的{k}工单 {code}', k=_tr(KIND[k]), code=o['code']), _tr('计划时间 {t}，截止 {d}', t=db.jsonable(slot),
                                d=db.jsonable(o['due_time'])), link=f'/eam/work/{k}?id={oid}')
    return ids


@tick(120, 'eam_plans')
def plan_tick():
    """到点生成工单；有效期过了的计划标“已到期”。"""
    t = now()
    mp = TABLES['maint_plan']
    with db.engine.begin() as c:
        for p in db.rows(c, 'maint_plan', mp.c.freq.isnot(None), mp.c.status == 'active'):
            if p.get('valid_to') and to_date(p['valid_to']) < t.date():
                db.update(c, 'maint_plan', p['id'], {'status': 'expired', 'next_gen': None}, raw=True)
                continue
            ng = p.get('next_gen') or next_time(c, p, t - timedelta(minutes=1))
            guard = 0
            while ng and ng <= t and guard < 31:          # 停机多天后补生成最近的（最多 31 个时间点）
                guard += 1
                if t - ng <= timedelta(days=2):
                    generate(c, db.get(c, 'maint_plan', p['id']), ng)
                ng = next_time(c, p, ng)
            if ng != p.get('next_gen'):
                db.update(c, 'maint_plan', p['id'], {'next_gen': ng}, raw=True)


# ───────────────────────── 工单：结果、计数、状态流转 ─────────────────────────
def recount(c, oid):
    o = db.get(c, 'maint_record', oid)
    lines = db.rows(c, 'check_result', wo=oid)
    abn = sum(1 for x in lines if x.get('result') == 'abnormal')
    vals = {'items_total': len(lines), 'abnormal': abn, 'equip_count': len({x['equipment'] for x in lines if x.get('equipment')}) or (1 if o.get('equipment') else 0)}
    if o.get('kind') == 'patrol':
        pts = {x['point'] for x in lines if x.get('point')}
        done = {p for p in pts if all(x.get('result') for x in lines if x.get('point') == p and x.get('required'))}
        vals['progress'] = f'{len(done)}/{len(pts)}'
    else:
        vals['progress'] = f"{sum(1 for x in lines if x.get('result'))}/{len(lines)}"
    db.update(c, 'maint_record', oid, vals, raw=True)


def save_results(c, o, lines, user=None) -> dict:
    """录入结果：lines = [{id, value?, text?, result?, note?, photo?}]；按检查项判定正常 / 异常（result 给了就以它为准）。"""
    state(o, 'pending', 'doing', 'overdue', msg=_tr('工单已提交，不能再改结果'))
    if o.get('status') in ('pending', 'overdue'):
        db.update(c, 'maint_record', o['id'], {'status': 'doing', 'start_time': o.get('start_time') or now()}, raw=True)
    n = 0
    for ln in lines or []:
        r = db.get(c, 'check_result', int(ln.get('id') or 0))
        if not r or r['wo'] != o['id']:
            continue
        it = db.get(c, 'check_item', r['item']) if r.get('item') else {'dtype': r.get('dtype')}
        value = ln.get('value')
        value = fnum(value, None) if value not in (None, '') else None
        text = ln.get('text')
        if isinstance(text, list):
            text = ','.join(str(x) for x in text)
        res = ln.get('result') if ln.get('result') in ('ok', 'abnormal', 'na') else judge(it, value, text)
        if res is None and (r.get('dtype') in ('photo', 'remark', 'text')) and (ln.get('photo') or text):
            res = 'ok'
        db.update(c, 'check_result', r['id'], {'value': value, 'text': (str(text)[:190] if text not in (None, '') else (f'{value:g}' if value is not None else None)),
                                               'result': res, 'note': (ln.get('note') or None), 'photo': ln.get('photo') or r.get('photo'),
                                               'done_at': now() if res else None}, raw=True)
        n += 1
    recount(c, o['id'])
    return {'saved': n}


@saved('check_result')
def _cr_saved(c, rid, user, op):
    r = db.get(c, 'check_result', rid)
    if op == 'update' and r.get('result') is None:
        it = db.get(c, 'check_item', r['item']) if r.get('item') else {'dtype': r.get('dtype')}
        res = judge(it, r.get('value'), r.get('text'))
        if res:
            db.update(c, 'check_result', rid, {'result': res, 'done_at': now()}, raw=True)
    recount(c, r['wo'])


@action('maint_record', 'start')
def _wo_start(c, r, body, user):
    state(r, 'pending', 'overdue')
    vals = {'status': 'doing', 'start_time': now()}
    if not r.get('executor') and (user or {}).get('employee'):
        vals['executor'] = user['employee']
    db.update(c, 'maint_record', r['id'], vals, raw=True)


def _abn_text(ln):
    v = ln.get('text') or (f"{ln['value']:g}" if ln.get('value') is not None else '')
    t = _tr('{n}：{v}', n=ln.get('item_name') or '', v=v or _tr('异常'))
    return _tr('{t}（{n}）', t=t, n=ln['note']) if ln.get('note') else t


def handle_abnormal(c, o, user=None) -> dict:
    """提交后：每条异常按检查项的“异常动作”处理（生成整改单 / 故障申报 / 通知）。已经处理过的行（有整改单）跳过。"""
    made = {'rect': 0, 'fault': 0, 'notify': 0}
    plan = db.get(c, 'maint_plan', o['plan']) if o.get('plan') else None
    hours = fnum(db.setting(c, 'eam_rect_hours', 24), 24)
    fault_lines = []
    for ln in db.rows(c, 'check_result', wo=o['id'], order=TABLES['check_result'].c.seq):
        if ln.get('result') != 'abnormal' or ln.get('rect'):
            continue
        it = db.get(c, 'check_item', ln['item']) if ln.get('item') else None
        act = (it or {}).get('abn_action') or 'rectify'
        eq = ln.get('equipment') or o.get('equipment')
        if act == 'rectify':
            rid = db.insert(c, 'rectification', {'kind': o.get('kind') or 'spot', 'source': 'abnormal', 'wo': o['id'], 'route': o.get('route'), 'point': ln.get('point'),
                                                 'equipment': eq, 'item': ln.get('item'), 'result_line': ln['id'], 'content': _abn_text(ln)[:190],
                                                 'owner': o.get('executor') or (plan or {}).get('owner'), 'acceptor': (plan or {}).get('executors') or None,
                                                 'deadline': now() + timedelta(hours=hours), 'status': 'pending'})
            db.update(c, 'check_result', ln['id'], {'rect': rid}, raw=True)
            r = db.get(c, 'rectification', rid)
            if r.get('owner'):
                notify_employee(c, r['owner'], _tr('整改单 {code}：{t}', code=r['code'], t=r['content']), link=f'/e/rectification?id={rid}', level='warn')
            made['rect'] += 1
        elif act == 'repair':
            fault_lines.append((ln, eq))
        elif act == 'notify':
            notify(c, _tr('{k}异常：{code} {t}', k=_tr(KIND.get(o.get('kind') or 'spot', '')), code=o['code'], t=_abn_text(ln)), role='maint', level='warn',
                   link=f"/eam/work/{o.get('kind') or 'spot'}?id={o['id']}")
            made['notify'] += 1
    # 同一台设备的“转维修”异常合成一张故障申报
    by_eq = {}
    for ln, eq in fault_lines:
        by_eq.setdefault(eq, []).append(ln)
    for eq, lns in by_eq.items():
        if not eq:
            continue
        fid = db.insert(c, 'fault_report', {'source': o.get('kind') or 'spot', 'wo': o['id'], 'equipment': eq, 'severity': 'normal', 'reporter': who(user),
                                            'reported_at': now(), 'abnormal_item': _tr('、').join(x.get('item_name') or '' for x in lns)[:190],
                                            'description': '\n'.join(_abn_text(x) for x in lns), 'status': 'pending'})
        if not o.get('fault_report'):
            db.update(c, 'maint_record', o['id'], {'fault_report': fid}, raw=True)
        notify(c, _tr('故障申报 {code}：{e}', code=db.get(c, 'fault_report', fid)['code'], e=db.get(c, 'equipment', eq)['code']), role='maint', level='warn',
               link=f'/e/fault_report?id={fid}')
        made['fault'] += 1
    return made


def refresh_record_status(c, oid):
    o = db.get(c, 'maint_record', oid)
    if o.get('status') not in ('review', 'closed'):
        return
    if not (o.get('abnormal') or 0):
        st = 'normal'
    else:
        rs = db.rows(c, 'rectification', wo=oid)
        open_ = [x for x in rs if x['status'] not in ('closed', 'void', 'cancelled')]
        fr = db.get(c, 'fault_report', o['fault_report']) if o.get('fault_report') else None
        fr_open = fr is not None and fr['status'] == 'pending'
        if fr and fr.get('repair_order'):
            ro = db.get(c, 'repair_order', fr['repair_order'])
            fr_open = fr_open or bool(ro and ro['status'] not in ('done', 'verified'))
        st = 'open' if open_ or fr_open else 'closed'
    if st != o.get('record_status'):
        db.update(c, 'maint_record', oid, {'record_status': st}, raw=True)


@action('maint_record', 'submit')
def _wo_submit(c, r, body, user):
    state(r, 'doing', 'pending', 'overdue')
    if body.get('lines'):
        save_results(c, r, body['lines'], user)
    lines = db.rows(c, 'check_result', wo=r['id'])
    miss = [x for x in lines if x.get('required') and not x.get('result')]
    if miss:
        raise HTTPException(400, _tr('还有 {n} 项必填没录：{v}', n=len(miss), v=_tr('、').join((x.get('item_name') or '') for x in miss[:5])))
    t = now()
    st = r.get('start_time') or t
    abn = sum(1 for x in lines if x.get('result') == 'abnormal')
    makeup = r.get('source') == 'makeup'
    vals = {'status': 'closed' if makeup else 'review', 'end_time': t, 'time': t, 'result': 'abnormal' if abn else 'ok', 'start_time': st,
            'work_hours': r.get('work_hours') or round(max(0.0, (t - st).total_seconds()) / 3600, 2), 'record_status': 'open' if abn else 'normal'}
    if not r.get('executor') and (user or {}).get('employee'):
        vals['executor'] = user['employee']
    db.update(c, 'maint_record', r['id'], vals, raw=True)
    o = db.get(c, 'maint_record', r['id'])
    made = handle_abnormal(c, o, user)
    if o.get('plan'):                                 # 老字段：上次完成 / 下次到期（点检保养页、首页提醒用）
        p = db.get(c, 'maint_plan', o['plan'])
        if p:
            db.update(c, 'maint_plan', p['id'], {'last_done': t.date(), 'next_due': t.date() + timedelta(days=int(p.get('cycle_days') or 1))}, raw=True)
    refresh_record_status(c, r['id'])
    msg = _tr('已提交：{n} 项，异常 {a} 项', n=len(lines), a=abn)
    if made['rect'] or made['fault']:
        msg += _tr('；生成整改单 {r} 张、故障申报 {f} 张', r=made['rect'], f=made['fault'])
    return {'msg': msg, **made}


@action('maint_record', 'review')
def _wo_review(c, r, body, user):
    state(r, 'review')
    db.update(c, 'maint_record', r['id'], {'status': 'closed', 'reviewer': who(user), 'reviewed_at': now(), 'review_note': body.get('note') or r.get('review_note')}, raw=True)
    refresh_record_status(c, r['id'])


@action('maint_record', 'reject')
def _wo_reject(c, r, body, user):
    state(r, 'review')
    need(body.get('note'), _tr('请写驳回原因'))
    db.update(c, 'maint_record', r['id'], {'status': 'doing', 'review_note': body['note'], 'reviewer': who(user), 'reviewed_at': now()}, raw=True)
    if r.get('executor'):
        notify_employee(c, r['executor'], _tr('工单 {code} 被驳回：{n}', code=r['code'], n=body['note']), link=f"/eam/work/{r.get('kind') or 'spot'}?id={r['id']}", level='warn')


@action('maint_record', 'void')
def _wo_void(c, r, body, user):
    state(r, 'pending', 'doing', 'overdue')
    db.update(c, 'maint_record', r['id'], {'status': 'void', 'review_note': body.get('note') or r.get('review_note')}, raw=True)


@action('maint_record', 'cancel')
def _wo_cancel(c, r, body, user):
    state(r, 'pending')
    db.update(c, 'maint_record', r['id'], {'status': 'cancelled'}, raw=True)


@tick(300, 'eam_overdue')
def overdue_tick():
    """逾期：工单过了截止时间还没提交、整改过了截止时间还没完成。"""
    t = now()
    mt, rt = TABLES['maint_record'], TABLES['rectification']
    with db.engine.begin() as c:
        for o in db.rows(c, 'maint_record', mt.c.status.in_(('pending', 'doing')), mt.c.due_time.isnot(None), mt.c.due_time < t):
            db.update(c, 'maint_record', o['id'], {'status': 'overdue'}, raw=True)
            if o.get('executor'):
                notify_employee(c, o['executor'], _tr('工单 {code} 已逾期', code=o['code']), link=f"/eam/work/{o.get('kind') or 'spot'}?id={o['id']}", level='warn')
        for r in db.rows(c, 'rectification', rt.c.status.in_(('pending', 'doing')), rt.c.deadline.isnot(None), rt.c.deadline < t):
            db.update(c, 'rectification', r['id'], {'status': 'overdue'}, raw=True)
            notify(c, _tr('整改单 {code} 已超期：{t}', code=r['code'], t=r['content']), role='maint', level='warn', link=f"/e/rectification?id={r['id']}")


# ───────────────────────── 整改 ─────────────────────────
@saved('rectification')
def _rect_saved(c, rid, user, op):
    r = db.get(c, 'rectification', rid)
    if op == 'create' and r.get('wo'):
        o = db.get(c, 'maint_record', r['wo'])
        vals = {}
        if o and not r.get('equipment') and o.get('equipment'):
            vals['equipment'] = o['equipment']
        if o and o.get('kind') and r.get('kind') != o['kind']:
            vals['kind'] = o['kind']
        if o and not r.get('route') and o.get('route'):
            vals['route'] = o['route']
        if vals:
            db.update(c, 'rectification', rid, vals, raw=True)


@action('rectification', 'start')
def _rect_start(c, r, body, user):
    state(r, 'pending', 'overdue')
    db.update(c, 'rectification', r['id'], {'status': 'doing'}, raw=True)


@action('rectification', 'submit')
def _rect_submit(c, r, body, user):
    state(r, 'pending', 'doing', 'overdue')
    note = body.get('done_note') or r.get('done_note')
    need(note, _tr('请写整改结果'))
    db.update(c, 'rectification', r['id'], {'status': 'review', 'done_note': note, 'done_at': now()}, raw=True)


@action('rectification', 'accept')
def _rect_accept(c, r, body, user):
    state(r, 'review')
    db.update(c, 'rectification', r['id'], {'status': 'closed', 'reviewed_by': who(user), 'reviewed_at': now(), 'review_note': body.get('note') or None}, raw=True)
    if r.get('wo'):
        refresh_record_status(c, r['wo'])


@action('rectification', 'reject')
def _rect_reject(c, r, body, user):
    state(r, 'review')
    need(body.get('note'), _tr('请写驳回原因'))
    db.update(c, 'rectification', r['id'], {'status': 'doing', 'review_note': body['note'], 'reviewed_by': who(user), 'reviewed_at': now()}, raw=True)


@action('rectification', 'void')
def _rect_void(c, r, body, user):
    state(r, 'pending', 'doing', 'overdue')
    db.update(c, 'rectification', r['id'], {'status': 'void'}, raw=True)
    if r.get('wo'):
        refresh_record_status(c, r['wo'])


@action('rectification', 'cancel')
def _rect_cancel(c, r, body, user):
    state(r, 'pending')
    db.update(c, 'rectification', r['id'], {'status': 'cancelled'}, raw=True)
    if r.get('wo'):
        refresh_record_status(c, r['wo'])


MEASURES = [(r'油|润滑|油位|油压', '补充 / 更换规定牌号的润滑油，清理油路，确认油位回到正常范围后复查'),
            (r'温度|温升|过热|℃', '停机冷却，检查冷却 / 散热系统和负载，清理散热片，复测温度在标准内'),
            (r'振动|异响|噪', '检查紧固件、轴承和联轴器对中，必要时更换轴承，复测振动值'),
            (r'泄漏|漏|渗', '查明泄漏点，更换密封件 / 紧固接头，清理现场并观察 24 小时'),
            (r'压力|气压|液压', '检查调压阀、泵和管路，调整到标准压力，记录调整值'),
            (r'皮带|链条|张紧', '调整张紧度，磨损超限的更换，复查跑偏'),
            (r'清洁|粉尘|积屑|卫生', '按 5S 标准清理，制定清扫频次'),
            (r'安全|防护|急停|护罩', '立即恢复防护装置 / 急停功能，未恢复前设备挂牌停用')]


@action('rectification', 'ai_measure')
def _rect_ai(c, r, body, user):
    eq = db.get(c, 'equipment', r['equipment']) if r.get('equipment') else None
    js = llm_json(_tr('设备“{e}”检查发现异常：{t}。请给出简洁可执行的整改措施（3～5 条）。输出 JSON：{{"measure":"…"}}', e=(eq or {}).get('name') or '', t=r['content']))
    if isinstance(js, dict) and js.get('measure'):
        m, by = str(js['measure'])[:2000], 'llm'
    else:
        hit = next((_tr(m) for p, m in MEASURES if re.search(p, r['content'] or '')), _tr('查明异常原因，按检查标准恢复，复查合格后关闭'))
        m, by = _tr('针对“{t}”：{m}', t=r['content'], m=hit), 'rule'
    db.update(c, 'rectification', r['id'], {'measure': m}, raw=True)
    return {'msg': (_tr('大模型') if by == 'llm' else _tr('规则')) + _tr('：已起草整改措施'), 'by': by}


# ───────────────────────── 视图：记录 ─────────────────────────
@crud.view('maint_record', 'orders', '工单')
def _v_orders(t):
    return t.c.status.isnot(None)


@crud.view('maint_record', 'open', '未完成')
def _v_open(t):
    return t.c.status.in_(('pending', 'doing', 'review', 'overdue'))


@crud.view('maint_record', 'records', '记录')
def _v_records(t):
    return t.c.status.in_(('review', 'closed'))


# ───────────────────────── 执行页接口 ─────────────────────────
def _order_detail(c, oid, user):
    o = db.get(c, 'maint_record', oid)
    if not o:
        raise HTTPException(404, _tr('记录不存在'))
    if not perms.in_scope(user, 'maint_record', o):
        raise HTTPException(404, _tr('记录不存在'))
    attach_labels(c, 'maint_record', [o])
    lines = db.rows(c, 'check_result', wo=oid, order=TABLES['check_result'].c.seq)
    attach_labels(c, 'check_result', lines)
    items = {}
    for ln in lines:
        if ln.get('item') and ln['item'] not in items:
            it = db.get(c, 'check_item', ln['item'])
            if it:
                items[ln['item']] = {k: it[k] for k in ('id', 'code', 'name', 'dtype', 'unit', 'lo', 'hi', 'std', 'options', 'normal_opts', 'rule_text', 'abn_action', 'method')}
    tpl = db.get(c, 'check_template', o['tpl']) if o.get('tpl') else None
    req = {}
    if tpl:
        for f, ent in (('ppe', 'ppe_requirement'), ('env', 'env_requirement'), ('note', 'safety_note')):
            if tpl.get(f):
                x = db.get(c, ent, tpl[f])
                if x:
                    req[f] = {'name': x['name'], 'text': x.get('ppe') or x.get('standard') or x.get('content')}
        req['materials'], req['tools'] = tpl.get('materials'), tpl.get('tools')
    rects = attach_labels(c, 'rectification', db.rows(c, 'rectification', wo=oid))
    spares = attach_labels(c, 'spare_txn', db.rows(c, 'spare_txn', maint_record=oid))
    return {'order': out([o])[0], 'lines': out(lines), 'items': items, 'req': req, 'rects': out(rects), 'spares': out(spares)}


@router.get('/api/eam/work/summary')
def work_summary(kind: str = 'spot', user=Depends(current_user)):
    """执行页顶部：各状态数、今天到期、逾期、异常待闭环。"""
    mt = TABLES['maint_record']
    with db.engine.connect() as c:
        conds = [mt.c.kind == kind]
        sc = perms.scope_cond(user, 'maint_record', mt)
        if sc is not None:
            conds.append(sc)
        by = dict(c.execute(sa.select(mt.c.status, sa.func.count()).where(*conds).group_by(mt.c.status)).all())
        rec = dict(c.execute(sa.select(mt.c.record_status, sa.func.count()).where(*conds, mt.c.record_status.isnot(None)).group_by(mt.c.record_status)).all())
        d0 = datetime.combine(now().date(), datetime.min.time())
        today_n = c.execute(sa.select(sa.func.count()).select_from(mt).where(*conds, mt.c.plan_time >= d0, mt.c.plan_time < d0 + timedelta(days=1))).scalar()
    return {'status': by, 'record': rec, 'today': today_n}


@router.get('/api/eam/work/{oid}')
def work_get(oid: int, user=Depends(perms.require('equipment.maint_record.read'))):
    with db.engine.connect() as c:
        return _order_detail(c, oid, user)


@router.put('/api/eam/work/{oid}/results')
def work_results(oid: int, body: dict = Body(...), user=Depends(perms.require(P_EXEC))):
    with db.engine.begin() as c:
        o = db.get(c, 'maint_record', oid)
        need(o, _tr('记录不存在'), 404)
        if not perms.in_scope(user, 'maint_record', o):
            raise HTTPException(403, _tr('不在你的数据范围内'))
        r = save_results(c, o, body.get('lines') or [], user)
        if body.get('work_hours') not in (None, ''):
            db.update(c, 'maint_record', oid, {'work_hours': fnum(body['work_hours'], 0)}, raw=True)
        return {'ok': True, **r, **_order_detail(c, oid, user)}


@router.post('/api/eam/work/new')
def work_new(body: dict = Body(...), user=Depends(perms.require('equipment.maint_record.create'))):
    """人工创建 / 补录：{kind, equipment? | equipments?: [], route?, tpl?, plan?, plan_time?, makeup?: bool, all_ok?: bool（批量补录：全部按正常）}"""
    kind = body.get('kind') or 'spot'
    need(kind in KIND, _tr('类型不对'))
    makeup = bool(body.get('makeup'))
    ids = []
    with db.engine.begin() as c:
        plan = db.get(c, 'maint_plan', int(body['plan'])) if body.get('plan') else None
        tpl = int(body['tpl']) if body.get('tpl') else (plan or {}).get('tpl')
        t = db.parse_dt(body.get('plan_time')) or now()
        if kind == 'patrol':
            route = int(body.get('route') or (plan or {}).get('route') or 0)
            need(route, _tr('请选择巡检路线'))
            targets = [None]
        else:
            route = None
            targets = [int(x) for x in (body.get('equipments') or ([body['equipment']] if body.get('equipment') else []))]
            need(targets, _tr('请选择设备'))
        emp = int(body['executor']) if body.get('executor') else (user or {}).get('employee')
        for eid in targets:
            oid = new_order(c, kind, source='makeup' if makeup else 'manual', plan=plan, equipment=eid, route=route, tpl=tpl, plan_time=t,
                            due_hours=(plan or {}).get('due_hours') or 8, executor=emp, team=(plan or {}).get('team'), level=body.get('level') or (plan or {}).get('level'),
                            user=user)
            if makeup:
                db.update(c, 'maint_record', oid, {'status': 'doing', 'start_time': t}, raw=True)
                if body.get('all_ok'):
                    o = db.get(c, 'maint_record', oid)
                    lines = [{'id': x['id'], 'result': 'ok', 'text': _tr('正常')} for x in db.rows(c, 'check_result', wo=oid)]
                    save_results(c, o, lines, user)
                    crud.run_action(c, 'maint_record', db.get(c, 'maint_record', oid), 'submit', {}, user)
            ids.append(oid)
    return {'ok': True, 'ids': ids, 'msg': _tr('已建 {n} 张工单', n=len(ids))}


# ───────────────────────── 标准作业库（知识库的作业指导书） ─────────────────────────
@action('kb_doc', 'sop_copy')
def _sop_copy(c, r, body, user):
    keys = ('title', 'tags', 'content', 'kind', 'product', 'process', 'sop_type', 'sop_template', 'std_hours', 'spare_quota', 'safety_req', 'check_items')
    ver = _bump(r.get('version') or 'V1.0')
    nid = db.insert(c, 'kb_doc', {**{k: r.get(k) for k in keys if k in r}, 'version': ver, 'esop_status': 'draft', 'updated': now()}, raw=True)
    return {'msg': _tr('已复制为 {v}（草稿）', v=ver), 'id': nid, 'url': f'/eam/sop?id={nid}'}


@action('kb_doc', 'sop_to_template')
def _sop_to_template(c, r, body, user):
    """按作业指导书生成检查模板：检查项来自 SOP 的“检查项”（没有就用正文），按 SOP 起草检查项（规则版 / 大模型版）。"""
    kind = body.get('kind') if body.get('kind') in KIND else ({'spot': 'spot', 'patrol': 'patrol'}.get(r.get('sop_type') or '', 'maint'))
    text = r.get('check_items') or r.get('content') or ''
    need(text.strip(), _tr('作业指导书没有检查项也没有正文'))
    tid = db.insert(c, 'check_template', {'name': r['title'][:60], 'kind': kind, 'template': r.get('sop_template'), 'std_hours': r.get('std_hours'),
                                          'std_minutes': round(r['std_hours'] * 60) if r.get('std_hours') else None, 'materials': r.get('spare_quota'),
                                          'status': 'draft', 'version': 'V1.0'})
    _tpl_saved(c, tid, user, 'create')
    res = crud.run_action(c, 'check_template', db.get(c, 'check_template', tid), 'ai_items', {'text': text}, user)
    t = db.get(c, 'check_template', tid)
    return {'msg': _tr('已生成检查模板 {code}（{n} 项，草稿）', code=t['code'], n=t['items']) + ' · ' + (res or {}).get('msg', ''), 'id': tid,
            'url': f'/e/check_template?id={tid}'}
