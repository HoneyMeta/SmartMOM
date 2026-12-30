"""公式：类 Excel 的表达式语言（约 90 个函数），给校验规则、字段默认值、预警规则、运行时单据的计算字段用。

语法（解析成 Python AST 后逐节点白名单求值，不用 eval）：
  数字 / "文本" / TRUE FALSE NULL；+ - * / % ^（乘方）；= == <> != > >= < <=；and or not（也可写 AND() OR() NOT()）；& 连接文本
  字段：qty、due_date；引用字段取对方的字段：material.code；明细列：lines.qty（得到列表，给 SUM / AVG / COUNTIF 用）
  引用已保存的公式：F("FX001")；当前记录之外：LOOKUP("material", "price", "code", "M01")
函数目录 FUNCS：名称 → (分类, 签名, 说明, 示例, 实现)。说明是中文原文（_tr 翻译）。
"""
import ast
import math
import re
from datetime import date, datetime, timedelta

from ..i18n import _tr


class FormulaError(Exception):
    pass


# ───────────────────────── 值的转换 ─────────────────────────
def _num(v, default=None):
    if v is None or v == '':
        return default
    if isinstance(v, bool):
        return 1 if v else 0
    if isinstance(v, (int, float)):
        return v
    try:
        s = str(v).strip().replace(',', '')
        return float(s) if ('.' in s or 'e' in s.lower()) else int(s)
    except (TypeError, ValueError):
        raise FormulaError(_tr('不是数字：{v}', v=v))


def _str(v):
    if v is None:
        return ''
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, (date, datetime)):
        return v.strftime('%Y-%m-%d %H:%M:%S') if isinstance(v, datetime) else v.isoformat()
    return str(v)


def _dt(v):
    if v is None or v == '':
        return None
    if isinstance(v, datetime):
        return v
    if isinstance(v, date):
        return datetime(v.year, v.month, v.day)
    s = str(v).strip().replace('/', '-').replace('T', ' ')
    for f in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(s[:19], f)
        except ValueError:
            pass
    raise FormulaError(_tr('不是日期：{v}', v=v))


def _day(v):
    """参加加减的日期：日期，或者 2026-12-24 这样的文字（表单、试算传来的是文字）；不是日期 → None。"""
    if isinstance(v, (date, datetime)):
        return v
    if isinstance(v, str) and re.match(r'\d{4}-\d{1,2}-\d{1,2}([ T]|$)', v.strip()):
        try:
            return _dt(v)
        except FormulaError:
            return None
    return None


def _bool(v):
    if isinstance(v, str):
        return v.strip().lower() not in ('', '0', 'false', 'no', 'n', 'off', '否', '假')
    return bool(v)


def _list(v):
    if v is None:
        return []
    if isinstance(v, (list, tuple)):
        out = []
        for x in v:
            out.extend(_list(x) if isinstance(x, (list, tuple)) else [x])
        return out
    return [v]


def _nums(*args):
    return [_num(x) for x in _list(list(args)) if x is not None and x != '']


def _cmp(a, op, b):
    if isinstance(a, (date, datetime)) or isinstance(b, (date, datetime)):
        a, b = _dt(a), _dt(b)
    elif isinstance(a, (int, float)) and not isinstance(b, (int, float)) and b is not None:
        try:
            b = _num(b)
        except FormulaError:
            a = _str(a)
    elif isinstance(b, (int, float)) and not isinstance(a, (int, float)) and a is not None:
        try:
            a = _num(a)
        except FormulaError:
            b = _str(b)
    if op in ('=', '=='):
        return a == b
    if op in ('!=', '<>'):
        return a != b
    if a is None or b is None:
        return False
    return {'>': a > b, '>=': a >= b, '<': a < b, '<=': a <= b}[op]


def _today():
    from .. import db
    return db.clock.now().date()


def _now():
    from .. import db
    return db.clock.now()


def _add_months(d, n):
    d = _dt(d)
    m = d.month - 1 + int(n)
    y = d.year + m // 12
    m = m % 12 + 1
    last = [31, 29 if (y % 4 == 0 and (y % 100 or y % 400 == 0)) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1]
    return d.replace(year=y, month=m, day=min(d.day, last))


WORKDAY_HOOKS: list = []      # fn(日期) -> True 工作日 / False 休息 / None 不知道（主数据中心的工厂日历挂在这里，smartmom/mdm/calendar.py）


def _workday(d) -> bool:
    for h in WORKDAY_HOOKS:
        try:
            r = h(d)
        except Exception:      # noqa: BLE001
            r = None
        if r is not None:
            return bool(r)
    return d.weekday() < 5


def _networkdays(a, b):
    a, b = _dt(a).date(), _dt(b).date()
    sign = 1
    if b < a:
        a, b, sign = b, a, -1
    n = 0
    d = a
    while d <= b:
        if _workday(d):
            n += 1
        d += timedelta(days=1)
    return n * sign


def _round(v, n=0, mode='half'):
    v, n = _num(v, 0), int(_num(n, 0))
    f = 10 ** n
    if mode == 'half':
        from decimal import ROUND_HALF_UP, Decimal
        q = Decimal(1).scaleb(-n) if n > 0 else Decimal(10) ** (-n) if n < 0 else Decimal(1)
        d = Decimal(format(float(v), '.15g'))          # 15 位有效数字（和 Excel 一样），20.904999999999998 → 20.905
        r = d.quantize(q, rounding=ROUND_HALF_UP) if n >= 0 else (d / q).quantize(Decimal(1), rounding=ROUND_HALF_UP) * q
        return int(r) if n <= 0 else float(r)
    if mode == 'up':
        return math.ceil(v * f) / f if v >= 0 else math.floor(v * f) / f
    if mode == 'down':
        return math.floor(v * f) / f if v >= 0 else math.ceil(v * f) / f
    r = math.floor(abs(v) * f + 0.5) / f
    r = r if v >= 0 else -r
    return int(r) if n <= 0 else r


def _text(v, fmt=''):
    if fmt and isinstance(v, (date, datetime)):
        return _dt(v).strftime(str(fmt).replace('yyyy', '%Y').replace('MM', '%m').replace('dd', '%d').replace('HH', '%H').replace('mm', '%M').replace('ss', '%S'))
    if fmt and v is not None and v != '':
        m = re.match(r'^0(?:\.(0+))?(%?)$', str(fmt))
        if m:
            x = _num(v) * (100 if m.group(2) else 1)
            return ('%.' + str(len(m.group(1) or '')) + 'f') % x + m.group(2)
    return _str(v)


def _countif(lst, op, x):
    return sum(1 for v in _list(lst) if _cmp(v, op, x))


def _sumif(lst, op, x, vals=None):
    lst = _list(lst)
    vals = _list(vals) if vals is not None else lst
    return sum(_num(vals[i], 0) for i, v in enumerate(lst) if i < len(vals) and _cmp(v, op, x))


def _ifs(*a):
    for i in range(0, len(a) - 1, 2):
        if _bool(a[i]):
            return a[i + 1]
    return a[-1] if len(a) % 2 else None


def _switch(v, *a):
    for i in range(0, len(a) - 1, 2):
        if v == a[i] or _str(v) == _str(a[i]):
            return a[i + 1]
    return a[-1] if len(a) % 2 else None


def _split_part(s, sep, n):
    parts = _str(s).split(_str(sep))
    n = int(_num(n, 1))
    return parts[n - 1] if 1 <= n <= len(parts) else ''


# 惰性函数：参数先不求值（IF / IFERROR / AND / OR 短路），实现收到 (ev, nodes)
LAZY = {'IF', 'IFERROR', 'AND', 'OR', 'IFS', 'COALESCE'}

# 名称 → (分类, 签名, 说明, 示例, 实现)
FUNCS: dict = {}


def _f(name, cat, sig, desc, ex, fn):
    FUNCS[name] = (cat, sig, desc, ex, fn)


M, T_, D, L, A, K, C = '数学', '文本', '日期时间', '逻辑', '汇总', '查找与环境', '转换'
# 数学
_f('ABS', M, 'ABS(x)', '绝对值', 'ABS(-3) → 3', lambda x: abs(_num(x, 0)))
_f('ROUND', M, 'ROUND(x, 位数)', '四舍五入', 'ROUND(2.345, 2) → 2.35', lambda x, n=0: _round(x, n))
_f('ROUNDUP', M, 'ROUNDUP(x, 位数)', '向上舍入（远离 0）', 'ROUNDUP(2.341, 2) → 2.35', lambda x, n=0: _round(x, n, 'up'))
_f('ROUNDDOWN', M, 'ROUNDDOWN(x, 位数)', '向下舍入（趋近 0）', 'ROUNDDOWN(2.349, 2) → 2.34', lambda x, n=0: _round(x, n, 'down'))
_f('CEILING', M, 'CEILING(x, 倍数)', '向上取到倍数（如按整箱）', 'CEILING(23, 10) → 30', lambda x, s=1: math.ceil(_num(x, 0) / (_num(s, 1) or 1)) * (_num(s, 1) or 1))
_f('FLOOR', M, 'FLOOR(x, 倍数)', '向下取到倍数', 'FLOOR(23, 10) → 20', lambda x, s=1: math.floor(_num(x, 0) / (_num(s, 1) or 1)) * (_num(s, 1) or 1))
_f('INT', M, 'INT(x)', '取整（向下）', 'INT(3.7) → 3', lambda x: math.floor(_num(x, 0)))
_f('MOD', M, 'MOD(a, b)', '余数', 'MOD(10, 3) → 1', lambda a, b: _num(a, 0) % _num(b, 1))
_f('POWER', M, 'POWER(x, n)', '乘方', 'POWER(2, 10) → 1024', lambda a, b: _num(a, 0) ** _num(b, 1))
_f('SQRT', M, 'SQRT(x)', '平方根', 'SQRT(16) → 4', lambda x: math.sqrt(_num(x, 0)))
_f('EXP', M, 'EXP(x)', 'e 的 x 次方', 'EXP(1) → 2.718…', lambda x: math.exp(_num(x, 0)))
_f('LN', M, 'LN(x)', '自然对数', 'LN(EXP(2)) → 2', lambda x: math.log(_num(x)))
_f('LOG10', M, 'LOG10(x)', '常用对数', 'LOG10(1000) → 3', lambda x: math.log10(_num(x)))
_f('SIGN', M, 'SIGN(x)', '符号：1 / 0 / -1', 'SIGN(-5) → -1', lambda x: (_num(x, 0) > 0) - (_num(x, 0) < 0))
_f('PI', M, 'PI()', '圆周率', 'PI() → 3.14159…', lambda: math.pi)
_f('DIVIDE', M, 'DIVIDE(a, b, 除零时)', '安全除法：b 为 0 或空时返回第三个参数', 'DIVIDE(ng, total, 0)', lambda a, b, d=None: d if not _num(b, 0) else _num(a, 0) / _num(b))
_f('PERCENT', M, 'PERCENT(a, b, 位数)', 'a 占 b 的百分比', 'PERCENT(3, 200, 1) → 1.5', lambda a, b, n=2: 0 if not _num(b, 0) else _round(_num(a, 0) * 100 / _num(b), n))
_f('CLAMP', M, 'CLAMP(x, 下限, 上限)', '限制在区间内', 'CLAMP(120, 0, 100) → 100', lambda x, lo, hi: max(_num(lo), min(_num(hi), _num(x, 0))))
_f('MAX', M, 'MAX(a, b, …)', '最大值（可传列表）', 'MAX(lines.qty)', lambda *a: max(_nums(*a)) if _nums(*a) else None)
_f('MIN', M, 'MIN(a, b, …)', '最小值（可传列表）', 'MIN(3, 7) → 3', lambda *a: min(_nums(*a)) if _nums(*a) else None)
_f('PRODUCT', M, 'PRODUCT(a, b, …)', '乘积', 'PRODUCT(qty, price)', lambda *a: math.prod(_nums(*a)) if _nums(*a) else 0)
# 汇总（列表 / 明细列）
_f('SUM', A, 'SUM(列表 或 a, b, …)', '求和', 'SUM(lines.qty)', lambda *a: sum(_nums(*a)))
_f('AVG', A, 'AVG(列表)', '平均值', 'AVG(lines.price)', lambda *a: (sum(_nums(*a)) / len(_nums(*a))) if _nums(*a) else None)
_f('AVERAGE', A, 'AVERAGE(列表)', '同 AVG', 'AVERAGE(1, 2, 3) → 2', lambda *a: (sum(_nums(*a)) / len(_nums(*a))) if _nums(*a) else None)
_f('COUNT', A, 'COUNT(列表)', '非空个数', 'COUNT(lines.material)', lambda *a: len([x for x in _list(list(a)) if x not in (None, '')]))
_f('COUNTIF', A, 'COUNTIF(列表, 比较, 值)', '满足条件的个数', 'COUNTIF(lines.qty, ">", 0)', _countif)
_f('SUMIF', A, 'SUMIF(列表, 比较, 值, 求和列表)', '满足条件的求和（不给求和列表就对自身求和）', 'SUMIF(lines.type, "=", "A", lines.qty)', _sumif)
_f('DISTINCT', A, 'DISTINCT(列表)', '不同值的个数', 'DISTINCT(lines.material)', lambda lst: len({_str(x) for x in _list(lst) if x not in (None, '')}))
_f('FIRST', A, 'FIRST(列表)', '第一个值', 'FIRST(lines.material)', lambda lst: (_list(lst) or [None])[0])
_f('LAST', A, 'LAST(列表)', '最后一个值', 'LAST(lines.material)', lambda lst: (_list(lst) or [None])[-1])
_f('STDEV', A, 'STDEV(列表)', '样本标准差', 'STDEV(lines.value)', lambda *a: (lambda v: math.sqrt(sum((x - sum(v) / len(v)) ** 2 for x in v) / (len(v) - 1)) if len(v) > 1 else None)(_nums(*a)))
# 文本
_f('CONCAT', T_, 'CONCAT(a, b, …)', '连接文本', 'CONCAT(code, "-", seq)', lambda *a: ''.join(_str(x) for x in a))
_f('LEN', T_, 'LEN(文本)', '长度', 'LEN("ABC") → 3', lambda s: len(_str(s)))
_f('LEFT', T_, 'LEFT(文本, n)', '左边 n 个字符', 'LEFT(code, 2)', lambda s, n=1: _str(s)[:int(_num(n, 1))])
_f('RIGHT', T_, 'RIGHT(文本, n)', '右边 n 个字符', 'RIGHT(code, 3)', lambda s, n=1: _str(s)[-int(_num(n, 1)):] if int(_num(n, 1)) else '')
_f('MID', T_, 'MID(文本, 起点, 长度)', '从第几个字符起取几个（从 1 数）', 'MID("ABCDEF", 2, 3) → "BCD"', lambda s, a, n: _str(s)[int(_num(a, 1)) - 1:int(_num(a, 1)) - 1 + int(_num(n, 0))])
_f('UPPER', T_, 'UPPER(文本)', '转大写', 'UPPER("ab") → "AB"', lambda s: _str(s).upper())
_f('LOWER', T_, 'LOWER(文本)', '转小写', 'LOWER("AB") → "ab"', lambda s: _str(s).lower())
_f('TRIM', T_, 'TRIM(文本)', '去掉首尾空白', 'TRIM(" a ") → "a"', lambda s: _str(s).strip())
_f('REPLACE', T_, 'REPLACE(文本, 起点, 长度, 新文本)', '按位置替换', 'REPLACE("ABCDEF", 2, 2, "x") → "AxDEF"', lambda s, a, n, t: _str(s)[:int(_num(a, 1)) - 1] + _str(t) + _str(s)[int(_num(a, 1)) - 1 + int(_num(n, 0)):])
_f('SUBSTITUTE', T_, 'SUBSTITUTE(文本, 旧, 新)', '按内容替换', 'SUBSTITUTE(code, "-", "")', lambda s, a, b: _str(s).replace(_str(a), _str(b)))
_f('FIND', T_, 'FIND(要找的, 文本)', '位置（从 1 数，找不到 0）', 'FIND("-", code)', lambda a, s: _str(s).find(_str(a)) + 1)
_f('CONTAINS', T_, 'CONTAINS(文本, 片段)', '是否包含', 'CONTAINS(remark, "urgent")', lambda s, a: _str(a) in _str(s))
_f('STARTSWITH', T_, 'STARTSWITH(文本, 前缀)', '是否以…开头', 'STARTSWITH(code, "PO")', lambda s, a: _str(s).startswith(_str(a)))
_f('ENDSWITH', T_, 'ENDSWITH(文本, 后缀)', '是否以…结尾', 'ENDSWITH(file, ".pdf")', lambda s, a: _str(s).endswith(_str(a)))
_f('TEXT', T_, 'TEXT(值, 格式)', '格式化：数字 "0.00" / "0%"，日期 "yyyy-MM-dd"', 'TEXT(0.256, "0.0%") → "25.6%"', _text)
_f('LPAD', T_, 'LPAD(文本, 长度, 补位)', '左补齐', 'LPAD(7, 3, "0") → "007"', lambda s, n, c='0': _str(s).rjust(int(_num(n, 0)), (_str(c) or '0')[0]))
_f('RPAD', T_, 'RPAD(文本, 长度, 补位)', '右补齐', 'RPAD("A", 3, "_") → "A__"', lambda s, n, c=' ': _str(s).ljust(int(_num(n, 0)), (_str(c) or ' ')[0]))
_f('REGEX', T_, 'REGEX(文本, 正则)', '是否匹配正则表达式', 'REGEX(code, "^[A-Z]{2}\\d+$")', lambda s, p: bool(re.search(_str(p), _str(s))))
_f('SPLIT_PART', T_, 'SPLIT_PART(文本, 分隔符, 第几段)', '按分隔符取第 n 段', 'SPLIT_PART("A-B-C", "-", 2) → "B"', _split_part)
_f('JOIN', T_, 'JOIN(列表, 分隔符)', '把列表连成文本', 'JOIN(lines.lot, ",")', lambda lst, sep=',': _str(sep).join(_str(x) for x in _list(lst) if x not in (None, '')))
_f('REPT', T_, 'REPT(文本, 次数)', '重复', 'REPT("*", 3) → "***"', lambda s, n: _str(s) * int(_num(n, 0)))
# 日期时间
_f('TODAY', D, 'TODAY()', '今天', 'DAYS(due_date, TODAY())', _today)
_f('NOW', D, 'NOW()', '现在', 'HOURS(NOW(), created_at)', _now)
_f('DATE', D, 'DATE(年, 月, 日)', '组成日期', 'DATE(2026, 12, 31)', lambda y, m, d: date(int(_num(y)), int(_num(m)), int(_num(d))))
_f('DATEVALUE', D, 'DATEVALUE(文本)', '文本转日期', 'DATEVALUE("2026-12-31")', lambda s: _dt(s).date() if _dt(s) else None)
_f('YEAR', D, 'YEAR(日期)', '年', 'YEAR(TODAY())', lambda d: _dt(d).year if _dt(d) else None)
_f('MONTH', D, 'MONTH(日期)', '月', 'MONTH(due_date)', lambda d: _dt(d).month if _dt(d) else None)
_f('DAY', D, 'DAY(日期)', '日', 'DAY(due_date)', lambda d: _dt(d).day if _dt(d) else None)
_f('HOUR', D, 'HOUR(时间)', '小时', 'HOUR(created_at)', lambda d: _dt(d).hour if _dt(d) else None)
_f('MINUTE', D, 'MINUTE(时间)', '分钟', 'MINUTE(created_at)', lambda d: _dt(d).minute if _dt(d) else None)
_f('WEEKDAY', D, 'WEEKDAY(日期)', '星期几（1 = 周一 … 7 = 周日）', 'WEEKDAY(TODAY())', lambda d: _dt(d).isoweekday() if _dt(d) else None)
_f('WEEKNUM', D, 'WEEKNUM(日期)', 'ISO 周数', 'WEEKNUM(due_date)', lambda d: _dt(d).isocalendar()[1] if _dt(d) else None)
_f('DAYS', D, 'DAYS(结束, 开始)', '相差天数（结束 − 开始）', 'DAYS(due_date, TODAY())', lambda a, b: (_dt(a).date() - _dt(b).date()).days if _dt(a) and _dt(b) else None)
_f('HOURS', D, 'HOURS(结束, 开始)', '相差小时', 'HOURS(NOW(), created_at)', lambda a, b: round((_dt(a) - _dt(b)).total_seconds() / 3600, 4) if _dt(a) and _dt(b) else None)
_f('MINUTES', D, 'MINUTES(结束, 开始)', '相差分钟', 'MINUTES(end, start)', lambda a, b: round((_dt(a) - _dt(b)).total_seconds() / 60, 2) if _dt(a) and _dt(b) else None)
_f('ADDDAYS', D, 'ADDDAYS(日期, 天数)', '加减天数', 'ADDDAYS(TODAY(), 30)', lambda d, n: (_dt(d) + timedelta(days=_num(n, 0))) if _dt(d) else None)
_f('ADDHOURS', D, 'ADDHOURS(时间, 小时)', '加减小时', 'ADDHOURS(NOW(), -24)', lambda d, n: (_dt(d) + timedelta(hours=_num(n, 0))) if _dt(d) else None)
_f('ADDMONTHS', D, 'ADDMONTHS(日期, 月数)', '加减月数（月底对齐）', 'ADDMONTHS(DATE(2026, 1, 31), 1) → 2026-02-28', lambda d, n: _add_months(d, n) if _dt(d) else None)
_f('EOMONTH', D, 'EOMONTH(日期, 月数)', '几个月后的月底', 'EOMONTH(TODAY(), 0)', lambda d, n=0: (_add_months(_dt(d).replace(day=1), int(_num(n, 0)) + 1) - timedelta(days=1)).date() if _dt(d) else None)
_f('DATEFORMAT', D, 'DATEFORMAT(日期, 格式)', '日期转文本（yyyy MM dd HH mm ss）', 'DATEFORMAT(TODAY(), "yyyyMMdd")', lambda d, f='yyyy-MM-dd': _text(_dt(d), f) if _dt(d) else '')
_f('NETWORKDAYS', D, 'NETWORKDAYS(开始, 结束)', '两日期间的工作日数（有工厂日历时按日历，否则周一到周五）', 'NETWORKDAYS(start, due_date)', _networkdays)
_f('ISWORKDAY', D, 'ISWORKDAY(日期)', '是否工作日（有工厂日历时按日历，否则周一到周五）', 'ISWORKDAY(TODAY())', lambda d: _workday(_dt(d).date()) if _dt(d) else False)
# 逻辑
_f('IF', L, 'IF(条件, 是, 否)', '条件判断', 'IF(qty > 100, "big", "small")', None)
_f('IFS', L, 'IFS(条件1, 值1, 条件2, 值2, …, 否则)', '多条件', 'IFS(score >= 90, "A", score >= 80, "B", "C")', None)
_f('SWITCH', L, 'SWITCH(值, 情况1, 结果1, …, 否则)', '按值选择', 'SWITCH(level, "high", 3, "mid", 2, 1)', _switch)
_f('AND', L, 'AND(a, b, …)', '全部为真', 'AND(qty > 0, price > 0)', None)
_f('OR', L, 'OR(a, b, …)', '任一为真', 'OR(status = "open", status = "draft")', None)
_f('NOT', L, 'NOT(a)', '取反', 'NOT(ISBLANK(remark))', lambda a: not _bool(a))
_f('XOR', L, 'XOR(a, b)', '恰好一个为真', 'XOR(a, b)', lambda a, b: _bool(a) != _bool(b))
_f('ISBLANK', L, 'ISBLANK(值)', '是否为空', 'ISBLANK(lot)', lambda v: v is None or (isinstance(v, str) and not v.strip()) or (isinstance(v, (list, tuple)) and not v))
_f('ISNUMBER', L, 'ISNUMBER(值)', '是否数字', 'ISNUMBER(qty)', lambda v: isinstance(v, (int, float)) and not isinstance(v, bool))
_f('ISTEXT', L, 'ISTEXT(值)', '是否文本', 'ISTEXT(code)', lambda v: isinstance(v, str))
_f('COALESCE', L, 'COALESCE(a, b, …)', '第一个非空值', 'COALESCE(actual_qty, plan_qty, 0)', None)
_f('IFERROR', L, 'IFERROR(值, 出错时)', '计算出错时返回第二个参数', 'IFERROR(a / b, 0)', None)
_f('IN', L, 'IN(值, 候选1, 候选2, …)', '是否在候选里（候选可以是列表）', 'IN(status, "open", "partial")', lambda v, *a: _str(v) in {_str(x) for x in _list(list(a))})
_f('BETWEEN', L, 'BETWEEN(值, 下限, 上限)', '是否在区间内（含端点）', 'BETWEEN(temp, 650, 720)', lambda v, lo, hi: v is not None and _cmp(v, '>=', lo) and _cmp(v, '<=', hi))
# 转换
_f('NUMBER', C, 'NUMBER(值, 默认)', '转数字（转不了用默认）', 'NUMBER("12.5") → 12.5', lambda v, d=0: (lambda: _num(v, d))() if _is_num(v) else d)
_f('STRING', C, 'STRING(值)', '转文本', 'STRING(qty)', _str)
_f('BOOL', C, 'BOOL(值)', '转是 / 否', 'BOOL("yes") → TRUE', _bool)
_f('VALUE', C, 'VALUE(文本)', '文本转数字', 'VALUE("1,200") → 1200', lambda v: _num(v))
# 查找与环境（需要数据库 / 当前用户，在 Ctx 里实现）
for _n, _sig, _d, _e in (
        ('LOOKUP', 'LOOKUP(实体, 取哪个字段, 按哪个字段, 值)', '从别的表查一个值', 'LOOKUP("material", "price", "code", "M01")'),
        ('EXISTS', 'EXISTS(实体, 字段, 值)', '是否存在这样的记录', 'EXISTS("supplier", "code", supplier_code)'),
        ('COUNTOF', 'COUNTOF(实体, 字段, 值)', '有多少条这样的记录', 'COUNTOF("ncr", "material", material)'),
        ('SETTING', 'SETTING(参数名, 默认)', '系统参数的值', 'SETTING("over_pct", 0)'),
        ('USER', 'USER()', '当前用户账号', 'USER() = created_by'),
        ('HASROLE', 'HASROLE(角色)', '当前用户是否有这个角色', 'HASROLE("qc")'),
        ('ENUMLABEL', 'ENUMLABEL("字段")', '选项字段的显示名', 'ENUMLABEL("status")'),
        ('F', 'F(公式号)', '引用已保存的公式', 'F("FX001") > 0')):
    _f(_n, K, _sig, _d, _e, None)


def _is_num(v):
    try:
        _num(v)
        return True
    except FormulaError:
        return False


# ───────────────────────── 解析 ─────────────────────────
_ALLOWED = (ast.Expression, ast.BoolOp, ast.BinOp, ast.UnaryOp, ast.Compare, ast.Call, ast.Name, ast.Attribute, ast.Constant, ast.List, ast.Tuple,
            ast.IfExp, ast.Load, ast.And, ast.Or, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod, ast.Pow, ast.FloorDiv, ast.USub, ast.UAdd, ast.Not,
            ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.BitAnd)
_CACHE: dict = {}


def _prep(src: str) -> str:
    """Excel 写法 → Python 写法：= → ==、<> → !=、^ → **、& → 连接（保留成 BitAnd 节点）、TRUE/FALSE/NULL；字符串里的不动。"""
    out, i, s = [], 0, src or ''
    while i < len(s):
        ch = s[i]
        if ch in '"\'':
            j = i + 1
            while j < len(s) and s[j] != ch:
                j += 2 if s[j] == '\\' else 1
            out.append(s[i:j + 1])
            i = j + 1
            continue
        two = s[i:i + 2]
        if two in ('==', '>=', '<=', '!='):
            out.append(two)
            i += 2
            continue
        if two == '<>':
            out.append('!=')
            i += 2
            continue
        if ch == '=':
            out.append('==')
        elif ch == '^':
            out.append('**')
        else:
            out.append(ch)
        i += 1
    p = ''.join(out)
    p = re.sub(r'\bTRUE\b', 'True', p)
    p = re.sub(r'\bFALSE\b', 'False', p)
    p = re.sub(r'\bNULL\b', 'None', p)
    p = re.sub(r'\bAND\b(?!\s*\()', 'and', p)
    p = re.sub(r'\bOR\b(?!\s*\()', 'or', p)
    p = re.sub(r'\bNOT\b(?!\s*\()', 'not', p)
    return p.strip()


def parse(src: str):
    src = (src or '').strip()
    if src.startswith('='):
        src = src[1:]
    if src in _CACHE:
        return _CACHE[src]
    if not src:
        raise FormulaError(_tr('公式是空的'))
    try:
        tree = ast.parse(_prep(src), mode='eval')
    except SyntaxError as ex:
        raise FormulaError(_tr('公式写法不对（第 {c} 个字符附近）', c=(ex.offset or 0)))
    for n in ast.walk(tree):
        if not isinstance(n, _ALLOWED):
            raise FormulaError(_tr('公式里不能用：{n}', n=type(n).__name__))
        if isinstance(n, ast.Call):
            if not isinstance(n.func, ast.Name) or n.func.id.upper() not in FUNCS:
                raise FormulaError(_tr('没有这个函数：{f}', f=getattr(n.func, 'id', '?')))
            if n.keywords:
                raise FormulaError(_tr('函数参数不能写成 名字=值'))
    if len(_CACHE) > 2000:
        _CACHE.clear()
    _CACHE[src] = tree
    return tree


def refs(src: str) -> dict:
    """公式用到的函数、字段、引用的公式号（编辑器显示“引用函数”，规则目录算“被引用”）。"""
    try:
        tree = parse(src)
    except FormulaError:
        return {'funcs': [], 'fields': [], 'formulas': []}
    funcs, fields, fx = set(), set(), set()
    calls = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
            nm = n.func.id.upper()
            funcs.add(nm)
            calls.add(id(n.func))
            if nm == 'F' and n.args and isinstance(n.args[0], ast.Constant):
                fx.add(str(n.args[0].value))
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
            fields.add(n.value.id + '.' + n.attr)
            calls.add(id(n.value))
        elif isinstance(n, ast.Name) and id(n) not in calls and n.id not in ('True', 'False', 'None'):
            fields.add(n.id)
    return {'funcs': sorted(funcs), 'fields': sorted(fields), 'formulas': sorted(fx)}


# ───────────────────────── 求值 ─────────────────────────
class Ctx:
    """求值上下文：当前记录（rec）、明细（lines，列表）、额外变量（vars）、数据库连接（c，查引用 / LOOKUP 用）、当前用户、实体名。"""

    def __init__(self, rec=None, entity=None, lines=None, vars=None, c=None, user=None, depth=0):
        self.rec = dict(rec or {})
        self.entity = entity
        self.lines = lines
        self.vars = dict(vars or {})
        self.c = c
        self.user = user or {}
        self.depth = depth
        self._x = None              # 自定义字段的值（x_…），用到才读

    # 字段
    def name(self, n):
        if n in self.vars:
            return self.vars[n]
        if n in self.rec:
            return self.rec[n]
        if n == 'lines':
            return self._lines()
        lo = n.lower()
        if lo in self.rec:
            return self.rec[lo]
        if self.entity and self._custom(n):
            return self._ext().get(n)
        if self.entity and self._has_field(n):
            return None
        raise FormulaError(_tr('没有这个字段：{f}', f=n))

    def _custom(self, n):
        """自定义字段的定义；不是自定义字段返回 None。"""
        if not str(n).startswith('x_'):
            return None
        from ..impl import cf
        return cf.field(self.entity, n)

    def _ext(self):
        if self._x is None:
            self._x = {}
            if self.c is not None and self.rec.get('id'):
                from ..impl import cf
                self._x = cf.read_one(self.c, self.entity, self.rec['id'])
        return self._x

    def _has_field(self, n):
        from ..schema import BY_NAME
        e = BY_NAME.get(self.entity)
        return bool(e) and any(f.name == n for f in e.fields)

    def _lines(self):
        if self.lines is None and self.c is not None and self.entity and self.rec.get('id'):
            from ..schema import BY_NAME, TABLES
            import sqlalchemy as sa
            e = BY_NAME.get(self.entity)
            self.lines = []
            if e and e.children:
                ch, fk = e.children[0][0], e.children[0][1]
                t = TABLES[ch]
                self.lines = [dict(x) for x in self.c.execute(sa.select(t).where(t.c[fk] == self.rec['id']).limit(2000)).mappings()]
                from ..impl import cf
                if self.lines and cf.fields(ch):          # 明细上的自定义字段：lines.x_…
                    ext = cf.read_many(self.c, ch, [x['id'] for x in self.lines])
                    self.lines = [{**x, **ext.get(x['id'], {})} for x in self.lines]
        return self.lines or []

    def attr(self, base, name):
        if base == 'lines':
            return [ln.get(name) for ln in self._lines()]
        v = self.name(base)
        if isinstance(v, dict):
            return v.get(name)
        if v is None:
            return None
        # 引用字段：取被引用记录的字段
        from ..schema import BY_NAME
        e = BY_NAME.get(self.entity) if self.entity else None
        f = next((x for x in (e.fields if e else []) if x.name == base), None)
        if f is not None and f.t == 'ref' and self.c is not None:
            from .. import db
            r = db.get(self.c, f.ref, int(v))
            return (r or {}).get(name)
        d = self._custom(base) if self.entity else None
        if d and d.get('ftype') == 'ref' and self.c is not None:
            from .. import db
            return (db.get(self.c, d['ref'], int(v)) or {}).get(name)
        raise FormulaError(_tr('{b} 不是引用字段，不能取 .{n}', b=base, n=name))

    def call(self, nm, args):
        if nm == 'LOOKUP':
            return self._lookup(*args)
        if nm in ('EXISTS', 'COUNTOF'):
            n = self._count(*args)
            return n > 0 if nm == 'EXISTS' else n
        if nm == 'SETTING':
            from .. import db
            if self.c is None:
                return args[1] if len(args) > 1 else None
            v = db.setting(self.c, _str(args[0]))
            return v if v is not None else (args[1] if len(args) > 1 else None)
        if nm == 'USER':
            return self.user.get('username')
        if nm == 'HASROLE':
            return _str(args[0]) in (self.user.get('role_list') or [])
        if nm == 'ENUMLABEL':
            from ..schema import BY_NAME
            e = BY_NAME.get(self.entity)
            f = next((x for x in (e.fields if e else []) if x.name == _str(args[0])), None)
            d = self._custom(_str(args[0])) if self.entity and not f else None
            if d:
                from ..impl import cf
                v = self.name(_str(args[0]))
                return cf.enum_of(d).get(str(v), v) if d.get('ftype') == 'enum' else v
            v = self.rec.get(_str(args[0]))
            return _tr((f.enum or {}).get(v, v)) if f and f.enum else v
        if nm == 'F':
            return self._formula(_str(args[0]))
        raise FormulaError(_tr('没有这个函数：{f}', f=nm))

    def _lookup(self, entity, field, key_field, value):
        from ..schema import TABLES
        import sqlalchemy as sa
        if self.c is None or _str(entity) not in TABLES:
            raise FormulaError(_tr('LOOKUP 查不到实体 {e}', e=entity))
        t = TABLES[_str(entity)]
        for x in (field, key_field):
            if _str(x) not in t.c:
                raise FormulaError(_tr('{e} 没有字段 {f}', e=entity, f=x))
        return self.c.execute(sa.select(t.c[_str(field)]).where(t.c[_str(key_field)] == value).limit(1)).scalar()

    def _count(self, entity, field, value):
        from ..schema import TABLES
        import sqlalchemy as sa
        if self.c is None or _str(entity) not in TABLES or _str(field) not in TABLES[_str(entity)].c:
            raise FormulaError(_tr('{e} 没有字段 {f}', e=entity, f=field))
        t = TABLES[_str(entity)]
        return int(self.c.execute(sa.select(sa.func.count()).select_from(t).where(t.c[_str(field)] == value)).scalar() or 0)

    def _formula(self, code):
        if self.depth > 8:
            raise FormulaError(_tr('公式互相引用太深（循环引用？）'))
        from .. import db
        if self.c is None:
            raise FormulaError(_tr('引用公式 {c} 需要数据库', c=code))
        f = db.get(self.c, 'formula_def', code=code)
        if not f:
            raise FormulaError(_tr('没有公式 {c}', c=code))
        sub = Ctx(self.rec, self.entity, self.lines, self.vars, self.c, self.user, self.depth + 1)
        return evaluate(f['expression'], sub)


def _ev(n, cx: Ctx):
    if isinstance(n, ast.Expression):
        return _ev(n.body, cx)
    if isinstance(n, ast.Constant):
        return n.value
    if isinstance(n, ast.Name):
        if n.id in ('True', 'False', 'None'):
            return {'True': True, 'False': False, 'None': None}[n.id]
        return cx.name(n.id)
    if isinstance(n, ast.Attribute):
        if not isinstance(n.value, ast.Name):
            raise FormulaError(_tr('只支持一层：字段.字段'))
        return cx.attr(n.value.id, n.attr)
    if isinstance(n, (ast.List, ast.Tuple)):
        return [_ev(x, cx) for x in n.elts]
    if isinstance(n, ast.BoolOp):
        if isinstance(n.op, ast.And):
            v = True
            for x in n.values:
                v = _ev(x, cx)
                if not _bool(v):
                    return False
            return True
        for x in n.values:
            if _bool(_ev(x, cx)):
                return True
        return False
    if isinstance(n, ast.UnaryOp):
        v = _ev(n.operand, cx)
        if isinstance(n.op, ast.Not):
            return not _bool(v)
        return -_num(v, 0) if isinstance(n.op, ast.USub) else _num(v, 0)
    if isinstance(n, ast.BinOp):
        a, b = _ev(n.left, cx), _ev(n.right, cx)
        if isinstance(n.op, ast.BitAnd):
            return _str(a) + _str(b)
        if isinstance(n.op, ast.Add):
            if _day(a) and isinstance(b, (int, float)):
                return _day(a) + timedelta(days=b)
            if isinstance(a, str) or isinstance(b, str):
                if not (_is_num(a) and _is_num(b)):
                    return _str(a) + _str(b)
            return _num(a, 0) + _num(b, 0)
        if isinstance(n.op, ast.Sub):
            if _day(a) and _day(b):
                return (_dt(a) - _dt(b)).total_seconds() / 86400
            if _day(a) and isinstance(b, (int, float)):
                return _day(a) - timedelta(days=b)
            return _num(a, 0) - _num(b, 0)
        if isinstance(n.op, ast.Mult):
            return _num(a, 0) * _num(b, 0)
        if isinstance(n.op, (ast.Div, ast.FloorDiv)):
            if not _num(b, 0):
                raise FormulaError(_tr('除数是 0'))
            return _num(a, 0) / _num(b) if isinstance(n.op, ast.Div) else _num(a, 0) // _num(b)
        if isinstance(n.op, ast.Mod):
            return _num(a, 0) % _num(b, 1)
        if isinstance(n.op, ast.Pow):
            return _num(a, 0) ** _num(b, 1)
    if isinstance(n, ast.Compare):
        left = _ev(n.left, cx)
        for op, r in zip(n.ops, n.comparators):
            right = _ev(r, cx)
            sym = {ast.Eq: '=', ast.NotEq: '!=', ast.Gt: '>', ast.GtE: '>=', ast.Lt: '<', ast.LtE: '<='}[type(op)]
            if not _cmp(left, sym, right):
                return False
            left = right
        return True
    if isinstance(n, ast.IfExp):
        return _ev(n.body, cx) if _bool(_ev(n.test, cx)) else _ev(n.orelse, cx)
    if isinstance(n, ast.Call):
        nm = n.func.id.upper()
        if nm == 'IF':
            if len(n.args) < 2:
                raise FormulaError(_tr('IF 至少要两个参数'))
            return _ev(n.args[1], cx) if _bool(_ev(n.args[0], cx)) else (_ev(n.args[2], cx) if len(n.args) > 2 else None)
        if nm == 'IFS':
            a = n.args
            for i in range(0, len(a) - 1, 2):
                if _bool(_ev(a[i], cx)):
                    return _ev(a[i + 1], cx)
            return _ev(a[-1], cx) if len(a) % 2 else None
        if nm == 'AND':
            return all(_bool(_ev(x, cx)) for x in n.args)
        if nm == 'OR':
            return any(_bool(_ev(x, cx)) for x in n.args)
        if nm == 'COALESCE':
            for x in n.args:
                v = _ev(x, cx)
                if v not in (None, ''):
                    return v
            return None
        if nm == 'IFERROR':
            try:
                return _ev(n.args[0], cx)
            except (FormulaError, ArithmeticError, ValueError, TypeError):
                return _ev(n.args[1], cx) if len(n.args) > 1 else None
        args = [_ev(x, cx) for x in n.args]
        impl = FUNCS[nm][4]
        if impl is None:
            return cx.call(nm, args)
        try:
            return impl(*args)
        except FormulaError:
            raise
        except TypeError:
            raise FormulaError(_tr('{f} 的参数个数不对：{sig}', f=nm, sig=FUNCS[nm][1]))
        except (ArithmeticError, ValueError) as ex:
            raise FormulaError(_tr('{f} 计算出错：{e}', f=nm, e=ex))
    raise FormulaError(_tr('公式里不能用：{n}', n=type(n).__name__))


def evaluate(src, ctx: Ctx | None = None, **kw):
    """求值。ctx 或关键字参数（rec / entity / lines / vars / c / user）。出错抛 FormulaError（中文原因）。"""
    cx = ctx or Ctx(**kw)
    return _ev(parse(src), cx)


def catalog() -> list:
    """函数目录（给编辑器）：按分类。"""
    out = []
    for nm, (cat, sig, desc, ex, _) in FUNCS.items():
        out.append({'name': nm, 'cat': _tr(cat), 'sig': sig, 'desc': _tr(desc), 'example': ex})
    return out
