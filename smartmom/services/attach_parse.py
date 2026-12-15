"""助手附件的解析：把"不规整"的客户文件读成干净的表格 / 文字（不需要大模型）。

表格（.xlsx / .xlsm / .xls / .csv）：
  - 每个工作表单独分析；合并单元格先填满（横向合并的分组表头、纵向合并的分类都能对上）；
  - 表头不一定在第 1 行：在前 30 行里找"不同文字最多"的一行当表头（标题行合并后只有一个值，不会被当成表头）；
  - 多行表头：表头上面紧挨着的一行如果也是文字（分组表头，如"联系方式"跨两列），合成"分组 / 列名"，对列时两种都认；
  - 合计 / 小计 / 总计 / Total / Tổng cộng 行、表格中间重复出现的表头、末尾的"制表人：…"之类说明行不算数据；
  - 列：表头、推断的类型（数字 / 日期 / 文字）、填写率、样例值。
Word（.docx）：段落（标题层级）+ 表格（同上分析）。PDF：每页文字（前 100 页），能识别出的表格也按表格分析；文字很少时当扫描件。
文本（.txt / .md / .json / .log）：文字。图片：尺寸；配置了 OCR（环境变量 MOM_OCR_URL）时识别文字。

结果：{kind, tables: [...], text, outline, pages, image, notes}；表格里的 rows 是全部数据行（存在 parsed.json，不进模型），
给模型的只有结构和样例（assistant_files.read_attachment）。
"""
from ..env import get as env_get
from ..i18n import _tr
import base64
import csv
import io
import json
import re
import threading
import urllib.request
from datetime import date, datetime, time as dtime

MAX_ROWS = 20000
MAX_COLS = 120
HEAD_SCAN = 30
TOTAL_RX = re.compile(r'^\s*(合\s*计|总\s*计|小\s*计|共\s*计|总\s*数|累\s*计|total|sub\s*-?total|grand\s*total|sum|tổng\s*cộng|tổng\s*số|tổng|cộng)\s*[:：]?\s*$', re.I)
FOOTER_RX = re.compile(r'^\s*(制表|制单|审核|批准|备注|说明|注[:：]|填表|prepared|approved|checked|note|người lập|ghi chú)', re.I)
EXCEL = ('.xlsx', '.xlsm', '.xls')
TEXT = ('.txt', '.md', '.json', '.log', '.tsv')
IMAGES = ('.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp')


class ParseError(ValueError):
    pass


def kind_of(name: str) -> str:
    low = (name or '').lower()
    if low.endswith(EXCEL):
        return 'excel'
    if low.endswith('.csv'):
        return 'csv'
    if low.endswith('.docx'):
        return 'word'
    if low.endswith('.pdf'):
        return 'pdf'
    if low.endswith(TEXT):
        return 'text'
    if low.endswith(IMAGES):
        return 'image'
    return ''


# ───────────────────────── 单元格 ─────────────────────────
def _cell(v):
    if isinstance(v, str):
        v = v.replace('　', ' ').strip()
        return v or None
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        return int(v)
    if isinstance(v, dtime):
        return v.strftime('%H:%M:%S')
    return v


def _js(v):
    if isinstance(v, datetime):
        return v.strftime('%Y-%m-%d %H:%M:%S') if (v.hour or v.minute or v.second) else v.strftime('%Y-%m-%d')
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, (int, float, str, bool)) or v is None:
        return v
    return str(v)


_NUM = re.compile(r'^[+-]?\d{1,3}(,\d{3})*(\.\d+)?$|^[+-]?\d+(\.\d+)?%?$')
_DATE = re.compile(r'^\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?(\s+\d{1,2}:\d{2}(:\d{2})?)?$|^\d{1,2}/\d{1,2}/\d{4}$')


def _vtype(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return 'bool'
    if isinstance(v, (int, float)):
        return 'number'
    if isinstance(v, (datetime, date)):
        return 'date'
    s = str(v)
    if _NUM.match(s):
        return 'number'
    if _DATE.match(s):
        return 'date'
    return 'text'


def _is_texty(v):
    return isinstance(v, str) and _vtype(v) == 'text'


# ───────────────────────── 表格分析 ─────────────────────────
def analyze_grid(grid, name='', merged=0) -> dict | None:
    """一个已填好合并单元格的网格（行列表）→ 表格结构；没有数据返回 None。"""
    grid = [[_cell(v) for v in r[:MAX_COLS]] for r in grid[:MAX_ROWS + HEAD_SCAN]]
    while grid and not any(v is not None for v in grid[-1]):
        grid.pop()
    if not grid:
        return None
    width = max((len(r) for r in grid), default=0)
    grid = [r + [None] * (width - len(r)) for r in grid]
    # 表头：前 30 行里"不同文字"够多（≥ 最多那行的 80%）的第一行；标题行（合并后只有一个值）不算；下面要有数据
    cand = []
    for i, r in enumerate(grid[:HEAD_SCAN]):
        texts = {str(v) for v in r if _is_texty(v)}
        nonempty = sum(1 for v in r if v is not None)
        if len(texts) < 2 or len(texts) < 0.5 * nonempty:
            continue
        if any(sum(1 for v in rr if v is not None) >= 2 for rr in grid[i + 1:i + 6]):
            cand.append((i, len(texts)))
    hi = None
    if cand:
        top = max(d for _, d in cand)
        hi = next(i for i, d in cand if d >= 0.8 * top)
        # 两行表头：选中的这行有横向合并（相邻两格同值 = 分组表头），下一行也全是文字 → 下一行才是列名
        nxt = grid[hi + 1] if hi + 1 < len(grid) else []
        nt = [v for v in nxt if v is not None]
        if nt and all(_is_texty(v) for v in nt) and len({str(v) for v in nt}) >= 2 and _adj_dup(grid[hi]) and not _adj_dup(nxt) \
                and any(sum(1 for v in rr if v is not None) >= 2 for rr in grid[hi + 2:hi + 7]):
            hi += 1
    if hi is None:                  # 没有文字表头：第一行有值的当表头
        hi = next((i for i, r in enumerate(grid) if sum(1 for v in r if v is not None) >= 1), 0)
    head = grid[hi]
    group = [None] * width
    title = []
    gi = None
    if hi > 0:
        up = grid[hi - 1]
        ut = [v for v in up if v is not None]
        distinct = {str(v) for v in ut}
        # 分组表头：紧挨在上面、全是文字，至少两个不同的值，或者一个短的值横向合并在一部分列上（"联系方式"跨两列）；
        # 只有一个没合并的值 / 合并占满整行的，是标题
        if ut and all(_is_texty(v) for v in ut) and (len(distinct) >= 2 or (_adj_dup(up) and len(ut) < 0.8 * width and len(str(ut[0])) <= 16)):
            group = [str(v) if v is not None else None for v in up]
            gi = hi - 1
    for r in grid[:gi if gi is not None else hi]:
        vals = [str(v) for v in r if v is not None]
        if vals:
            t = ' '.join(dict.fromkeys(vals))
            if t not in title:
                title.append(t[:200])
    cols, keep = [], []
    for j in range(width):
        h = str(head[j]).strip() if head[j] is not None else ''
        g = group[j].strip() if group[j] else ''
        if g == h:
            g = ''
        has = any(r[j] is not None for r in grid[hi + 1:])
        if not h and not g and not has:
            continue
        keep.append(j)
        cols.append({'idx': len(cols), 'col': _colname(j), 'header': h or g or _tr('第{n}列', n=j + 1), 'group': g, 'full': f'{g}/{h}' if g and h else (h or g)})
    hdr_norm = [str(head[j]) if head[j] is not None else '' for j in keep]
    rows, totals, skipped, footers = [], [], 0, []
    data = grid[hi + 1:]
    blank_run = 0
    for i, r in enumerate(data):
        n_excel = hi + 2 + i
        vals = [r[j] for j in keep]
        filled = [v for v in vals if v is not None]
        if not filled:
            skipped += 1
            blank_run += 1
            continue
        if [str(v) if v is not None else '' for v in vals] == hdr_norm:      # 分页打印时重复的表头
            skipped += 1
            continue
        first = next((v for v in vals if v is not None), None)
        if any(isinstance(v, str) and TOTAL_RX.match(v) for v in vals[:4]) or (isinstance(first, str) and TOTAL_RX.match(first)):
            totals.append(n_excel)
            continue
        if len(filled) == 1 and isinstance(first, str) and (FOOTER_RX.match(first) or (blank_run and i > len(data) - 6)):
            footers.append(first[:120])
            continue
        blank_run = 0
        rows.append({'n': n_excel, 'v': [_js(v) for v in vals]})
        if len(rows) >= MAX_ROWS:
            break
    if not rows and not any(c['header'] for c in cols):
        return None
    for k, c in enumerate(cols):
        vals = [r['v'][k] for r in rows if r['v'][k] not in (None, '')]
        types = [_vtype(v) for v in vals]
        kinds = {t for t in types if t}
        c['type'] = (kinds.pop() if len(kinds) == 1 else 'mixed') if kinds else 'empty'
        c['filled'] = round(len(vals) / len(rows), 3) if rows else 0
        c['samples'] = [str(v)[:60] for v in list(dict.fromkeys(vals))[:3]]
        c['distinct'] = len(set(map(str, vals)))
    return {'name': name, 'header_row': hi + 1, 'group_row': gi + 1 if gi is not None else None, 'title': title[:5], 'columns': cols,
            'rows': rows, 'n_rows': len(rows), 'totals': totals[:20], 'skipped': skipped, 'footers': footers[:5], 'merged': merged}


def _adj_dup(r):
    return any(r[j] is not None and r[j] == r[j + 1] for j in range(len(r) - 1))


def _colname(j):
    s = ''
    j += 1
    while j:
        j, r = divmod(j - 1, 26)
        s = chr(65 + r) + s
    return s


# ───────────────────────── 各种文件 ─────────────────────────
def _xlsx(data):
    import openpyxl
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    except Exception as ex:
        raise ParseError(_tr('打不开这个 Excel：{ex}', ex=ex))
    out = []
    for ws in wb.worksheets:
        if ws.sheet_state != 'visible':
            continue
        nrow = min(ws.max_row or 0, MAX_ROWS + HEAD_SCAN)
        ncol = min(ws.max_column or 0, MAX_COLS)
        if not nrow or not ncol:
            continue
        grid = [list(r) for r in ws.iter_rows(min_row=1, max_row=nrow, max_col=ncol, values_only=True)]
        merged = 0
        for rg in ws.merged_cells.ranges:
            merged += 1
            v = ws.cell(rg.min_row, rg.min_col).value
            for rr in range(rg.min_row, min(rg.max_row, nrow) + 1):
                for cc in range(rg.min_col, min(rg.max_col, ncol) + 1):
                    grid[rr - 1][cc - 1] = v
        t = analyze_grid(grid, ws.title, merged)
        if t:
            out.append(t)
    return out


def _xls(data):
    try:
        import xlrd
    except ImportError:
        raise ParseError(_tr('读不了老格式 .xls（服务器没装 xlrd）：请另存为 .xlsx 再上传'))
    try:
        wb = xlrd.open_workbook(file_contents=data, formatting_info=True)
    except Exception:
        try:
            wb = xlrd.open_workbook(file_contents=data)
        except Exception as ex:
            raise ParseError(_tr('打不开这个 Excel：{ex}', ex=ex))
    out = []
    for sh in wb.sheets():
        if getattr(sh, 'visibility', 0):
            continue
        nrow, ncol = min(sh.nrows, MAX_ROWS + HEAD_SCAN), min(sh.ncols, MAX_COLS)
        grid = []
        for r in range(nrow):
            row = []
            for c in range(ncol):
                cell = sh.cell(r, c)
                v = cell.value
                if cell.ctype == xlrd.XL_CELL_DATE:
                    try:
                        v = xlrd.xldate_as_datetime(v, wb.datemode)
                    except Exception:
                        pass
                elif cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                    v = None
                row.append(v)
            grid.append(row)
        merged = 0
        for rlo, rhi, clo, chi in getattr(sh, 'merged_cells', []) or []:
            merged += 1
            if rlo >= nrow or clo >= ncol:
                continue
            v = grid[rlo][clo]
            for rr in range(rlo, min(rhi, nrow)):
                for cc in range(clo, min(chi, ncol)):
                    grid[rr][cc] = v
        t = analyze_grid(grid, sh.name, merged)
        if t:
            out.append(t)
    return out


def decode_text(data: bytes) -> str:
    for enc in ('utf-8-sig', 'gb18030', 'cp1258', 'latin-1'):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode('utf-8', 'replace')


def _csv(data, name='CSV'):
    text = decode_text(data)
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=',;\t|')
    except csv.Error:
        dialect = csv.excel
    grid = [r for r in csv.reader(io.StringIO(text), dialect)][:MAX_ROWS + HEAD_SCAN]
    t = analyze_grid(grid, name)
    return [t] if t else []


def _docx(data):
    import docx
    try:
        d = docx.Document(io.BytesIO(data))
    except Exception as ex:
        raise ParseError(_tr('打不开这个 Word 文件：{ex}', ex=ex))
    paras, outline = [], []
    for p in d.paragraphs:
        t = (p.text or '').strip()
        if not t:
            continue
        st = (p.style.name if p.style is not None else '') or ''
        m = re.match(r'(?i)(heading|标题)\s*(\d)', st)
        if m:
            outline.append({'level': int(m.group(2)), 'text': t[:120]})
            paras.append('#' * int(m.group(2)) + ' ' + t)
        else:
            paras.append(t)
    tables = []
    for k, tb in enumerate(d.tables, 1):
        grid = [[c.text for c in r.cells] for r in tb.rows][:MAX_ROWS]
        t = analyze_grid(grid, _tr('表格 {n}', n=k))
        if t:
            tables.append(t)
    return '\n'.join(paras), outline, tables


_PDFIUM_LOCK = threading.Lock()     # PDFium 不是线程安全的：同一时间只能有一个线程调用它（哪怕是不同的文档）
PDF_TEXT_PAGES, PDF_TABLE_PAGES = 100, 20


def _pdf(data):
    """文字：pypdfium2（PDFium）按页取文字层，顺序与文件里的绘制顺序一致；表格：pdfplumber 按框线找表格（前 20 页里画了线的页）。"""
    try:
        import pypdfium2 as pdfium
    except ImportError:
        raise ParseError(_tr('读不了 PDF（服务器没装 pypdfium2）：请把内容复制成文字或另存为 Word 再上传'))
    texts, lined, chars = [], [], 0
    with _PDFIUM_LOCK:
        try:
            doc = pdfium.PdfDocument(data)
        except Exception as ex:      # 损坏 / 不是 PDF / 要密码
            raise ParseError(_tr('打不开这个 PDF：{ex}', ex=ex))
        try:
            n_pages = len(doc)
            for i in range(min(n_pages, PDF_TEXT_PAGES)):
                page = doc[i]
                try:
                    tp = page.get_textpage()
                    # PDFium 把行尾断词的连字符返回成 \x02，还原成 '-'
                    pt = (tp.get_text_bounded() or '').replace('\r\n', '\n').replace('\r', '\n').replace('\x02', '-').strip()
                    tp.close()
                except Exception:
                    pt = ''
                if i < PDF_TABLE_PAGES:     # 找表格只看画了线的页（按框线找，没有线条就不会有表格；pdfplumber 是纯 Python，慢）
                    try:
                        if next(page.get_objects(filter=(pdfium.raw.FPDF_PAGEOBJ_PATH,)), None) is not None:
                            lined.append(i)
                    except Exception:
                        lined.append(i)
                page.close()
                chars += len(re.sub(r'\s+', '', pt))
                texts.append(_tr('【第 {n} 页】', n=i + 1) + '\n' + pt)
        finally:
            doc.close()
    return '\n\n'.join(texts), n_pages, _pdf_tables(data, lined), chars


def _pdf_tables(data, pages) -> list:
    """pdfplumber（MIT）按框线找表格，默认参数与以前 PyMuPDF 的 find_tables 一样（它就是照 pdfplumber 的算法写的）。"""
    if not pages:
        return []
    try:
        import pdfplumber
    except ImportError:          # 没装就只是少了表格识别，文字照常
        return []
    tables = []
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            for i in pages:
                try:
                    k = 0
                    for tb in pdf.pages[i].find_tables():
                        grid = tb.extract()
                        if len(grid) < 2 or max(len(r) for r in grid) < 2:     # 只有一行或一列的框（提示框等）不算表格，与以前一样
                            continue
                        k += 1
                        t = analyze_grid(grid, _tr('第 {p} 页表格 {n}', p=i + 1, n=k))
                        if t and t['n_rows']:
                            tables.append(t)
                except Exception:
                    pass
    except Exception:
        pass
    return tables


def ocr_url() -> str:
    return str(env_get('MOM_OCR_URL') or '').strip()


def ocr(name, data) -> str | None:
    """配置了 OCR 服务（MOM_OCR_URL：POST {name, data(base64)} → {text}）时识别图片文字；没配置或失败返回 None。"""
    url = ocr_url()
    if not url:
        return None
    try:
        req = urllib.request.Request(url, data=json.dumps({'name': name, 'data': base64.b64encode(data).decode()}).encode(),
                                     headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=60) as r:
            return str(json.loads(r.read()).get('text') or '').strip() or None
    except Exception:
        return None


def parse(name: str, data: bytes) -> dict:
    """解析一个附件。不认识的格式抛 ParseError。"""
    k = kind_of(name)
    out = {'kind': k, 'tables': [], 'text': '', 'outline': [], 'pages': None, 'image': None, 'notes': []}
    if k == 'excel':
        out['tables'] = _xls(data) if name.lower().endswith('.xls') else _xlsx(data)
    elif k == 'csv':
        out['tables'] = _csv(data, name)
    elif k == 'word':
        out['text'], out['outline'], out['tables'] = _docx(data)
    elif k == 'pdf':
        out['text'], out['pages'], out['tables'], chars = _pdf(data)
        if chars < 20 * max(1, min(out['pages'] or 1, 100)):         # 几乎没有文字层：扫描件
            out['notes'].append('scanned')
    elif k == 'text':
        out['text'] = decode_text(data)
        if name.lower().endswith('.tsv'):
            out['tables'] = _csv(data, name)
    elif k == 'image':
        try:
            from PIL import Image
            im = Image.open(io.BytesIO(data))
            out['image'] = {'width': im.width, 'height': im.height, 'format': im.format}
        except Exception as ex:
            raise ParseError(_tr('打不开这张图片：{ex}', ex=ex))
        t = ocr(name, data)
        if t:
            out['text'] = t
            out['notes'].append('ocr')
    else:
        raise ParseError(_tr('不支持这种文件：{name}（支持 Excel、CSV、Word、PDF、文本和图片）', name=name))
    out['text'] = (out['text'] or '')[:400000]
    return out


def table_brief(t, k=None) -> dict:
    """表格结构（不含数据行），给界面和模型看。"""
    return {'sheet': t['name'], 'index': k, 'header_row': t['header_row'], 'group_row': t.get('group_row'), 'title': t.get('title') or [],
            'n_rows': t['n_rows'], 'totals_skipped': len(t.get('totals') or []), 'blank_or_repeated_skipped': t.get('skipped') or 0,
            'merged_cells': t.get('merged') or 0, 'footers': t.get('footers') or [],
            'columns': [{k2: c[k2] for k2 in ('idx', 'col', 'header', 'group', 'type', 'filled', 'samples') if c.get(k2) not in (None, '', [])} for c in t['columns']]}


def image_for_model(data: bytes, max_side=1024) -> str | None:
    """图片缩到 1024 像素以内转成 JPEG data URL（只在模型支持看图时发一次）。"""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        im.thumbnail((max_side, max_side))
        if im.mode not in ('RGB', 'L'):
            im = im.convert('RGB')
        buf = io.BytesIO()
        im.save(buf, 'JPEG', quality=82)
        return 'data:image/jpeg;base64,' + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return None
