"""Assistant attachments (C1): python tests/assistant_files_check.py — offline, no model needed.

A a messy customer Excel (title row, merged two-row header, English + Chinese column names, totals row, footer note, a second
  "instructions" sheet) is read correctly: header / group rows, 6 data rows, totals and footer skipped, column types and samples.
B read_attachment: structure + a page of rows (no whole file), paging.
C map_attachment: English / Chinese headers → customer fields with confidence; validation report: bad option, bad number, in-file
  duplicate, unknown reference; the model can correct the mapping.
D propose_import: refused while there are errors (unless the user agrees to skip them) → draft with counts and sample rows →
  approved → rows created in one transaction, import job committed, audited; the conversation's working set has the new records.
E a messy material CSV (GB18030, title row, totals row) → material importer (aliases 料号 / 品名), new + existing rows → approved.
F Word (headings + table), PDF (text), text file, image without OCR / vision (asks the user), size / type limits, deleting.
"""
import base64
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from assistant_testlib import as_, asgi, customer_xlsx, db, finish, ok, section, switches, user  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from smartmom.schema import audit_t  # noqa: E402
from smartmom.services import ai_drafts, assistant, assistant_files as AF, assistant_ws  # noqa: E402

switches(**{'global': True})
ADMIN = as_('admin')


def b64(data):
    return base64.b64encode(data).decode()


def upload(name, data, tid=None, who='admin'):
    as_(who)
    try:
        return AF.upload({'filename': name, 'data': b64(data), 'thread_id': tid}, user(who)), None
    except HTTPException as ex:
        return None, ex


def tool(tid, fn, args):
    as_('admin')
    return assistant._call(ADMIN, tid, fn, args, [], [], {})


section('A messy Excel is read correctly')
f, err = upload('客户清单原始.xlsx', customer_xlsx())
ok('upload ok (creates a conversation)', f and f.get('thread_id'), err)
tid = f['thread_id']
t = next((x for x in f['tables'] if x['sheet'] == '客户清单'), None)
ok('main sheet found', t is not None, f['tables'])
ok('header on row 4, group header on row 3 (title row ignored)', t['header_row'] == 4 and t['group_row'] == 3 and t['title'], t)
ok('6 data rows (totals row and footer note skipped)', t['n_rows'] == 6 and t['totals_skipped'] == 1 and t['footers'], t)
cols = {c['header']: c for c in t['columns']}
ok('two-row header: "联系方式" group over 电话 / Address', cols.get('电话', {}).get('group') == '联系方式' and 'Address' in cols, list(cols))
ok('column types and samples', cols['信用额度 元']['type'] in ('number', 'mixed') and cols['Customer Code']['samples'][0] == 'CU-001', cols['信用额度 元'])
ok('one-line summary for the model', '客户清单' in f['summary'] and '6 行' in f['summary'], f['summary'])
ok('second sheet listed too', any(x['sheet'] == '填写说明' for x in f['tables']) or len(f['tables']) == 1, f['tables'])

section('B read_attachment')
res, _ = tool(tid, 'read_attachment', {})
ok('structure + rows (Excel row numbers first)', res.get('rows') and res['rows'][0][0] == 5 and res['rows'][0][1] == 'CU-001' and res['table']['header_row'] == 4, str(res)[:400])
ok('columns use group/header names', '联系方式/电话' in res['columns'], res['columns'])
res2, _ = tool(tid, 'read_attachment', {'offset': 4, 'limit': 2})
ok('paging', len(res2['rows']) == 2 and res2['rows'][0][0] == 9 and res2['more'] is False, res2.get('rows'))
ok('prompt line lists the attachment (no contents)', '客户清单原始.xlsx' in AF.prompt_lines(tid) and '苏州精密机械' not in AF.prompt_lines(tid), AF.prompt_lines(tid))

section('C map_attachment')
res, _ = tool(tid, 'map_attachment', {'entity': 'customer'})
m = {x['header']: x for x in res.get('mapping') or []}
ok('English header Customer Code → code', (m.get('Customer Code') or {}).get('field') == 'code', m.get('Customer Code'))
ok('English header Customer Name → name', (m.get('Customer Name') or {}).get('field') == 'name', m.get('Customer Name'))
ok('grouped header 联系方式/电话 → phone, Address → address', (m.get('联系方式/电话') or {}).get('field') == 'phone' and (m.get('联系方式/Address') or {}).get('field') == 'address', m)
ok('结算方式 → pay_type, 信用额度 元 → credit_limit, 账期 天 → terms_days',
   [(m.get(k) or {}).get('field') for k in ('结算方式', '信用额度 元', '账期 天')] == ['pay_type', 'credit_limit', 'terms_days'], m)
ok('confidence reported', all(x['confidence'] > 0 for x in res['mapping'] if x['field']), res['mapping'])
s = res.get('summary') or {}
ok('validation: 2 rows can be created, 4 have errors', s.get('create') == 2 and s.get('error') == 4, s)
k = res.get('issue_kinds') or {}
ok('issue kinds: bad type, duplicate', k.get('bad_type', 0) >= 3 and k.get('duplicate', 0) >= 1, k)
res_o, _ = tool(tid, 'map_attachment', {'entity': 'customer', 'mapping': {'账期 天': None}})
ok('model can override the mapping (drop 账期 天)', not any(x['field'] == 'terms_days' for x in res_o['mapping']) and res_o['summary']['error'] == 3, res_o['summary'])
res_g, _ = tool(tid, 'map_attachment', {})
ok('target guessed when not given (customer)', res_g.get('entity') == 'customer' and res_g.get('guessed_target'), (res_g.get('entity'), res_g.get('error')))

section('D propose_import → draft → approve')
res, evs = tool(tid, 'propose_import', {'entity': 'customer'})
ok('errors present → refused, report returned, nothing drafted', 'refused' in res and not evs and res['report']['summary']['error'] == 4, res)
res, evs = tool(tid, 'propose_import', {'entity': 'customer', 'skip_errors': True, 'reason': '用户同意跳过有错的 4 行'})
p = next((d for e, d in evs if e == 'propose'), None)
ok('skip_errors → propose import draft', res.get('ok') and p and p['op'] == 'import_attachment', res)
dr = ai_drafts.create(ADMIN, p['op'], p['payload'], source='assistant', thread=tid)
ch = {c['key']: c for c in dr['changes']}
ok('draft shows target, counts and sample rows', ch['target']['after'] == '客户' and ch['create']['after'] == '2' and ch['error']['after'] == '4' and any(x.startswith('row') for x in ch),
   dr['changes'])
with db.engine.connect() as c:
    ok('nothing imported before approval', db.get(c, 'customer', code='CU-001') is None)
as_('admin')
out = ai_drafts.decide(dr['id'], 'approve', None, '', ADMIN)
with db.engine.connect() as c:
    a, b = db.get(c, 'customer', code='CU-001'), db.get(c, 'customer', code='CU-002')
    job = c.execute(sa.text("SELECT status FROM import_job WHERE id = :i"), {'i': p['payload']['job']}).scalar()
    kinds = [r[0] for r in c.execute(sa.select(audit_t.c.kind).order_by(audit_t.c.id.desc()).limit(40))]
ok('approved → 2 customers created with converted values', a and b and a['pay_type'] == 'net' and b['pay_type'] == 'cash' and a['credit_limit'] == 500000 and a['address'] == '苏州市',
   (a, b))
ok('import job committed', job == 'committed', job)
ok('audited (import + draft approve)', 'import' in kinds and 'ai_draft_approve' in kinds, kinds[:10])
ok('receipt says what was imported', '新增 2' in (out.get('receipt') or {}).get('text', ''), out.get('receipt'))
ws_txt = assistant_ws.prompt_text(tid)
ok('working set has the imported batch with ids', '导入' in ws_txt and str(a['id']) in ws_txt, ws_txt)

section('E messy material CSV')
with db.engine.connect() as c:
    old = db.rows(c, 'material', limit=1)[0]
csv_txt = '物料清单（二号仓）\n料号,品名,规格,单位,单价 元\nM-AI-1,铝锭 ADC12,25kg/块,kg,18.5\nM-AI-2,脱模剂,20L/桶,桶,320\n' + f'{old["code"]},{old["name"]},新规格,{old["unit"] or "件"},1.5\n合计,,,,340\n'
f2, err = upload('物料.csv', csv_txt.encode('gb18030'), tid)
ok('GB18030 CSV with a title row parsed', f2 and f2['tables'][0]['header_row'] == 2 and f2['tables'][0]['n_rows'] == 3, (f2 or {}).get('tables') or err)
res, _ = tool(tid, 'map_attachment', {'file': f2['id']})
m = {x['header']: x['field'] for x in res.get('mapping') or []}
ok('material importer guessed; 料号 / 品名 / 单价 元 mapped', res.get('entity') == 'material' and m.get('料号') == 'code' and m.get('品名') == 'name' and m.get('单价 元') == 'price', (res.get('entity'), m))
ok('one existing material → update, two new', res['summary'].get('create') == 2 and res['summary'].get('update') == 1, res['summary'])
res, evs = tool(tid, 'propose_import', {'file': f2['id']})
p = next((d for e, d in evs if e == 'propose'), None)
dr = ai_drafts.create(ADMIN, p['op'], p['payload'], source='assistant', thread=tid)
ai_drafts.decide(dr['id'], 'approve', None, '', ADMIN)
with db.engine.connect() as c:
    ok('materials created / updated', db.get(c, 'material', code='M-AI-1')['price'] == 18.5 and db.get(c, 'material', id=old['id'])['spec'] == '新规格')

f3, err = upload('客户零件号.csv', '客户,物料,客户零件号\nCU-001,M-AI-1,P-1\nCU-001,NO-SUCH-MAT,P-2\n'.encode(), tid)
res, _ = tool(tid, 'map_attachment', {'file': f3['id'], 'entity': 'customer_part'})
ok('unknown reference reported with its value', (res.get('issue_kinds') or {}).get('unknown_ref') == 1 and 'NO-SUCH-MAT' in str(res.get('unknown_refs')), str(res)[:300])

section('F other files and limits')
import docx  # noqa: E402
d = docx.Document()
d.add_heading('进料检验规范', 1)
d.add_paragraph('铝锭每批抽 5 块，测化学成分。')
tb = d.add_table(rows=3, cols=2)
for i, (a1, b1) in enumerate([('项目', '要求'), ('Si', '9.6~12.0%'), ('Fe', '≤1.3%')]):
    tb.cell(i, 0).text, tb.cell(i, 1).text = a1, b1
buf = io.BytesIO()
d.save(buf)
f3, err = upload('检验规范.docx', buf.getvalue(), tid)
ok('Word: headings + table', f3 and f3['tables'] and f3['tables'][0]['n_rows'] == 2, (f3, err))
res, _ = tool(tid, 'read_attachment', {'file': f3['id'], 'part': 'text'})
ok('Word text with heading marker', '# 进料检验规范' in res.get('text', '') and res.get('outline'), res)
from smartmom import labelrender  # noqa: E402  (writes PDFs without a PDF library: test files for the PDF reader)


def a4_pdf(elements, pages=1):
    return labelrender.render_pdf({'width_mm': 210, 'height_mm': 297, 'elements': elements}, [{}] * pages)


f4, err = upload('report.pdf', a4_pdf([{'type': 'text', 'x': 25, 'y': 25, 'h': 4, 'text': 'Inspection report: lot L-2611 passed.'},
                                        {'type': 'text', 'x': 25, 'y': 32, 'h': 4, 'text': '结论：合格，准予入库。'}]), tid)
res, _ = tool(tid, 'read_attachment', {'file': f4['id']})
ok('PDF text (English + Chinese, in order)', f4 and 'L-2611' in res.get('text', '') and res['text'].find('L-2611') < res['text'].find('准予入库'), (f4, err, res))
# a ruled table (3 columns × 4 rows, drawn with lines) → read as a table, header row + 3 data rows
cells = [('项目', '要求', '量具'), ('Si', '9.6~12.0%', '光谱仪'), ('Fe', '≤1.3%', '光谱仪'), ('硬度', '≥80 HB', '布氏硬度计')]
els = [{'type': 'text', 'x': 20, 'y': 20, 'h': 5, 'text': '进料检验规范 IQC-07', 'bold': True}]
els += [{'type': 'line', 'x': 20, 'y': 35 + 9 * i, 'x2': 170, 'y2': 35 + 9 * i, 't': 0.3} for i in range(len(cells) + 1)]
els += [{'type': 'line', 'x': 20 + 50 * j, 'y': 35, 'x2': 20 + 50 * j, 'y2': 35 + 9 * len(cells), 't': 0.3} for j in range(4)]
els += [{'type': 'text', 'x': 22 + 50 * j, 'y': 37.5 + 9 * i, 'h': 3.5, 'text': v} for i, r in enumerate(cells) for j, v in enumerate(r)]
f7, err = upload('检验规范.pdf', a4_pdf(els), tid)
t7 = (f7 or {}).get('tables') or [{}]
ok('PDF ruled table → table: header 项目 / 要求 / 量具, 3 data rows', len((f7 or {}).get('tables') or []) == 1 and t7[0].get('n_rows') == 3
   and [c.get('header') for c in t7[0].get('columns', [])] == ['项目', '要求', '量具'], (f7, err))
res, _ = tool(tid, 'read_attachment', {'file': f7['id']}) if f7 else ({}, None)
ok('PDF table rows readable', [r[1:] for r in res.get('rows', [])] == [list(r) for r in cells[1:]], res)
ok('PDF text layer kept next to the table', f7 and '进料检验规范' in AF.parsed(AF._pick_file(tid, f7['id'])).get('text', ''), f7)
# image-only PDF (a scan): flagged, the model is told to ask for a text version
from PIL import Image, ImageDraw  # noqa: E402
buf = io.BytesIO()
im = Image.new('RGB', (600, 300), 'white')
ImageDraw.Draw(im).text((20, 20), 'SCANNED PAGE L-2612', fill='black')
im.save(buf, 'PNG')
f8, err = upload('扫描件.pdf', a4_pdf([{'type': 'image', 'x': 10, 'y': 10, 'w': 190, 'h': 95, 'src': 'data:image/png;base64,' + b64(buf.getvalue())}], pages=2), tid)
res, _ = tool(tid, 'read_attachment', {'file': f8['id']}) if f8 else ({}, None)
ok('image-only PDF → "scanned" (2 pages), the model is told so', f8 and f8['pages'] == 2 and 'scanned' in f8['notes'] and '扫描件' in f8['summary']
   and '扫描件' in (res.get('note') or ''), (f8, err, res))
_, err = upload('broken.pdf', b'%PDF-1.7\nnot really a pdf', tid)
ok('broken PDF → clear 400', err is not None and err.status_code == 400 and 'PDF' in str(err.detail), err)
f5, err = upload('notes.txt', '第一行\n第二行'.encode('utf-8'), tid)
ok('text file', f5 and '文字' in f5['summary'], (f5, err))
from PIL import Image  # noqa: E402
buf = io.BytesIO()
Image.new('RGB', (40, 20), (200, 30, 30)).save(buf, 'PNG')
f6, err = upload('现场照片.png', buf.getvalue(), tid)
res, _ = tool(tid, 'read_attachment', {'file': f6['id']})
ok('image without OCR / vision: asks the user to describe it', f6 and 'OCR' in (res.get('note') or ''), res)
_, err = upload('big.csv', b'a,b\n' + b'1,2\n' * (8 * 1024 * 1024), tid)
ok('size limit (15 MB)', err is not None and err.status_code == 400 and 'MB' in str(err.detail), err)
_, err = upload('virus.exe', b'MZ', tid)
ok('unsupported type refused', err is not None and err.status_code == 400, err)
_, err = upload('x.xlsx', b'not a workbook', tid)
ok('broken Excel → clear 400', err is not None and err.status_code == 400 and 'Excel' in str(err.detail), err)
_, err = upload('notes2.txt', b'x', tid, who='operator')
ok("someone else's conversation → 404", err is not None and err.status_code == 404, err)
as_('admin')
AF.delete_file(f5['id'], ADMIN)
ok('delete attachment', all(x['id'] != f5['id'] for x in AF.list_files(tid, ADMIN)))
st, j = asgi('POST', '/api/assistant/files', {'filename': 'http.csv', 'data': b64('料号,品名\nM-H-1,经接口上传\n'.encode()), 'thread_id': tid})
ok('upload over HTTP (route registered, AI on)', st == 200 and j.get('id') and j.get('thread_id') == tid, (st, j))
st, j = asgi('GET', f'/api/assistant/threads/{tid}/files')
ok('list attachments over HTTP', st == 200 and any(x['name'] == 'http.csv' for x in j), (st, str(j)[:200]))
d = os.path.join(AF.root(), str(tid))
had = os.path.isdir(d)
st, j = asgi('DELETE', f'/api/assistant/threads/{tid}')
with db.engine.connect() as c:
    left = c.execute(sa.text('SELECT count(*) FROM assistant_file WHERE thread = :t'), {'t': tid}).scalar()
ok('deleting the conversation removes its attachments (rows and files)', st == 200 and had and left == 0 and not os.path.exists(d), (st, j, had, left))
finish()
