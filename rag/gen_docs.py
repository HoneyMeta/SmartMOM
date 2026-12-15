"""演示用的三份工厂文档：一份扫描件（图片 PDF，必须靠 OCR）、一份带表格的标准、一份作业指导书。

HTML → PDF 用无头 Chrome / Edge 打印（环境变量 MOM_PDF_BROWSER 可指定浏览器），扫描件的页面图像用 pypdfium2 渲染。
"""
import os
import random
import shutil
import subprocess
import sys
import tempfile

OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(tempfile.gettempdir(), 'smartmom_demo_docs')
os.makedirs(OUT, exist_ok=True)
CSS = """
@page { size: A4; margin: 56pt; }
* { font-family: sans-serif; }
body { font-size: 10.5pt; line-height: 1.6; color: #111; }
h1 { font-size: 17pt; text-align: center; margin: 0 0 4pt 0; }
.sub { text-align: center; font-size: 9pt; color: #333; margin-bottom: 10pt; }
h2 { font-size: 12.5pt; margin: 12pt 0 4pt 0; }
h3 { font-size: 11pt; margin: 8pt 0 3pt 0; }
table { border-collapse: collapse; width: 100%; margin: 4pt 0; }
td, th { border: 1px solid #333; padding: 3pt 4pt; font-size: 9.5pt; vertical-align: top; }
th { background: #e8e8e8; }
p { margin: 2pt 0; }
"""

DOC1 = """
<h1>CNC 加工中心气动 / 液压夹具维护保养手册</h1>
<div class="sub">文件编号：HM-EQ-WI-031　版本：B/2　适用设备：CNC1～CNC6 卧式加工中心　编制：设备部　批准：生产副总</div>
<h2>1　目的与范围</h2>
<p>本手册规定壳体类铸件机加工序所用气动夹紧缸、液压夹具及到位检测开关的日常点检、定期保养和常见故障处理方法，适用于机加车间 CNC1～CNC6 及其上下料工位。</p>
<h2>2　关键参数</h2>
<table>
<tr><th>项目</th><th>标准值</th><th>报警 / 停机界限</th></tr>
<tr><td>气源压力（夹具入口）</td><td>0.55～0.65 MPa</td><td>&lt;0.50 MPa 报警；&lt;0.45 MPa 禁止启动</td></tr>
<tr><td>夹紧缸动作时间（伸出到位）</td><td>0.8～1.2 s</td><td>&gt;1.5 s 预警；&gt;2.0 s 判定为夹紧异常</td></tr>
<tr><td>液压夹具保压压力</td><td>6.0±0.3 MPa</td><td>5 min 内压降 &gt;0.5 MPa 判定内泄</td></tr>
<tr><td>到位开关响应</td><td>≤50 ms</td><td>连续 3 次未到位即停机</td></tr>
</table>
<h2>3　日常点检（每班开班前）</h2>
<p>（1）检查气源三联件：放水、油雾器油位在 1/3～2/3 之间，压力表读数符合第 2 章要求。</p>
<p>（2）手动夹紧、松开各 3 次，观察动作是否平稳、有无爬行和异响，记录夹紧时间。</p>
<p>（3）用肥皂水检查气管接头、电磁阀排气口有无持续漏气。</p>
<p>（4）清理定位销、支承面上的铁屑和切削液，定位面不得有毛刺。</p>
<h2>4　常见故障与处理</h2>
<h3>4.1　夹紧缸动作变慢 / 夹紧时间超标</h3>
<p>现象：节拍分析中“夹紧”动作时间由约 1.0 s 增加到 1.5 s 以上，伴随工序节拍变长。</p>
<p>可能原因及处理顺序（由易到难）：</p>
<p>（1）气源压力不足：检查空压站出口和车间主管压力，确认三联件滤芯未堵塞，必要时更换滤芯（型号 AF30-03）。</p>
<p>（2）气缸密封圈磨损导致内泄漏（气缸漏气）：拆下进气管，在活塞伸出到位后向另一腔通气，若排气口持续排气即判定密封失效，更换活塞密封组件（备件号 SP-CYL-063-K），更换后进行 20 次空载动作试验。</p>
<p>（3）调速阀被误调或节流口堵塞：按铭牌刻度复位，清洗节流口。</p>
<p>（4）电磁阀换向迟缓：测量线圈电压（DC 24 V±10%），清洗或更换阀芯。</p>
<p>处理完成后在 MOM 系统维修工单中填写原因代码 M-PNE-02（气动元件泄漏）和更换的备件，并由班组长确认节拍恢复到 1.2 s 以内后关闭工单。</p>
<h3>4.2　夹紧不到位报警</h3>
<p>先检查工件定位面是否有铁屑和毛刺，再检查到位开关感应距离（标准 2±0.5 mm）与安装支架是否松动；连续报警 3 次必须停机通知设备员，禁止屏蔽开关继续生产。</p>
<h3>4.3　液压夹具压力下降</h3>
<p>检查蓄能器预充压力（标准 3.5 MPa）、管路接头渗油情况；保压试验不合格时更换夹具油缸密封，并对该时段加工的零件做首件复检。</p>
<h2>5　定期保养</h2>
<table>
<tr><th>周期</th><th>保养内容</th><th>责任人</th></tr>
<tr><td>每周</td><td>清洗三联件滤芯；检查气管有无老化、压扁</td><td>操作工</td></tr>
<tr><td>每月</td><td>测量各夹紧缸动作时间并录入 MOM 点检记录；检查到位开关</td><td>设备员</td></tr>
<tr><td>每季度</td><td>更换油雾器润滑油（ISO VG32）；液压夹具保压试验</td><td>设备员</td></tr>
<tr><td>每年</td><td>夹紧缸密封件预防性更换；电磁阀解体清洗</td><td>设备部</td></tr>
</table>
<h2>6　安全要求</h2>
<p>维修前必须执行挂牌上锁（LOTO）：关闭气源和液压站，释放残余压力，确认压力表归零后方可拆卸。禁止在夹具带压状态下松开任何接头。</p>
"""

DOC2 = """
<h1>壳体铸件外观与内部缺陷判定标准</h1>
<div class="sub">标准编号：Q/HM-QA-012-2026　适用产品：变速箱壳体 HS-200、电机壳 MH-150（球墨铸铁 QT450-10）</div>
<h2>1　判定原则</h2>
<p>铸件按区域分为 A 区（密封面、轴承孔、螺纹孔周边 10 mm 内）、B 区（其他加工面）、C 区（非加工面）。同一铸件出现不同等级缺陷时按最严重的判定。判定结果录入 MOM 检验记录，不合格品必须开具不合格品单（NCR）。</p>
<h2>2　缺陷判定表</h2>
<table>
<tr><th>缺陷</th><th>A 区</th><th>B 区</th><th>C 区</th><th>处置</th></tr>
<tr><td>气孔</td><td>不允许</td><td>单个直径 ≤1.0 mm，深度 ≤1.0 mm，每 100 cm² 不超过 2 个</td><td>直径 ≤2.0 mm，间距 ≥20 mm</td><td>超标报废；B 区可申请让步</td></tr>
<tr><td>缩孔 / 缩松</td><td>不允许</td><td>不允许</td><td>面积 ≤10 mm²，不贯穿</td><td>报废，并追溯同炉次</td></tr>
<tr><td>砂眼 / 夹渣</td><td>不允许</td><td>直径 ≤1.5 mm，每件 ≤3 处</td><td>直径 ≤3.0 mm</td><td>可补焊（非 A 区）后复检</td></tr>
<tr><td>冷隔</td><td>不允许</td><td>不允许</td><td>长度 ≤5 mm，不在受力部位</td><td>报废</td></tr>
<tr><td>裂纹</td><td>不允许</td><td>不允许</td><td>不允许</td><td>报废，整炉隔离并做磁粉探伤</td></tr>
<tr><td>飞边毛刺</td><td>≤0.3 mm</td><td>≤0.5 mm</td><td>≤1.0 mm</td><td>返修打磨</td></tr>
</table>
<h2>3　材质与金相要求</h2>
<p>（1）抗拉强度 ≥450 MPa，伸长率 ≥10%，硬度 160～210 HBW。</p>
<p>（2）球化率 ≥85%（球化等级 1～3 级），石墨大小 5～7 级；球化率低于 80% 的炉次整炉判定不合格并冻结。</p>
<p>（3）化学成分（终成分）：C 3.6～3.8%，Si 2.4～2.8%，Mn ≤0.4%，P ≤0.05%，S ≤0.02%，残余 Mg 0.035～0.055%。</p>
<h2>4　批次处理规定</h2>
<p>同一炉次在 X 射线或解剖检查中发现 2 件及以上缩孔、裂纹，或球化率不合格时，质量工程师应在 MOM 中对该炉次执行“整炉冻结”，冻结范围包括已加工、在制和已入库零件；解冻前须完成 100% 复检或评审结论。</p>
<h2>5　让步接收</h2>
<p>B 区气孔、砂眼超标但不影响装配和密封的，可由质量部发起让步申请，经客户书面同意后放行，让步数量单批不超过 50 件，并在追溯记录中标注“让步”。</p>
"""

DOC3 = """
<h1>球化处理作业指导书</h1>
<div class="sub">文件编号：HM-FD-SOP-007　版本：A/3　工序：熔炼 → 球化处理 → 孕育 → 浇注　适用：1 t 中频感应电炉</div>
<h2>1　准备</h2>
<p>（1）球化剂 FeSiMg8RE3 加入量为铁水重量的 1.2～1.4%，孕育剂 FeSi75 加入量 0.4～0.6%，使用前在 200 ℃ 以上烘烤 2 h。</p>
<p>（2）球化包预热至暗红色（≥600 ℃），堤坝式包底加入球化剂并用铁屑覆盖压实。</p>
<h2>2　操作步骤</h2>
<p>（1）出铁温度 1500～1530 ℃，出铁前取样快速分析碳硅，原铁水 S ≤0.025%。</p>
<p>（2）铁水冲入球化包的对侧，冲入量为包容量的 60% 时开始反应，反应时间控制在 60～90 s；反应过于剧烈时立即停止出铁。</p>
<p>（3）反应结束后补足铁水并随流加入孕育剂，扒渣两次，覆盖集渣剂。</p>
<p>（4）球化处理后到浇注完毕不超过 12 min（防止球化衰退），浇注温度 1380～1420 ℃。</p>
<h2>3　检验与记录</h2>
<p>每包取三角试块和金相试样；炉前三角试块断口呈银灰色、有缩凹即为球化良好。在 MOM “球化记录”中录入球化剂批号、加入量、反应时间、温度和检验结果；球化不合格时系统自动提示整炉冻结。</p>
<h2>4　安全</h2>
<p>操作人员穿戴阻燃服、面罩和高温手套；球化包和浇包必须干燥，严禁潮湿工具接触铁水。</p>
"""


def browser():
    cand = [os.environ.get('MOM_PDF_BROWSER') or '']
    for n in ('chrome', 'google-chrome', 'chromium', 'chromium-browser', 'msedge', 'microsoft-edge'):
        cand.append(shutil.which(n) or '')
    cand += [r'C:\Program Files\Google\Chrome\Application\chrome.exe', r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
             r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe', r'C:\Program Files\Microsoft\Edge\Application\msedge.exe']
    exe = next((p for p in cand if p and os.path.isfile(p)), None)
    if not exe:
        sys.exit('need Chrome / Edge (or set MOM_PDF_BROWSER) to print the HTML to PDF')
    return exe


def html_pdf(html, path):
    """A4，页边距 56 pt；无头浏览器打印成 PDF（矢量文字 + 文字层）。"""
    d = tempfile.mkdtemp(prefix='gen_docs_')
    try:
        src = os.path.join(d, 'doc.html')
        with open(src, 'w', encoding='utf-8') as f:
            f.write(f'<!doctype html><html><head><meta charset="utf-8"><style>{CSS}</style></head><body>{html}</body></html>')
        subprocess.run([browser(), '--headless=new', '--disable-gpu', '--no-sandbox', '--no-first-run', '--no-pdf-header-footer',
                        f'--user-data-dir={os.path.join(d, "u")}', f'--print-to-pdf={os.path.abspath(path)}', 'file:///' + src.replace('\\', '/')],
                       timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        if not os.path.isfile(path):
            sys.exit(f'printing {path} failed')
    finally:
        shutil.rmtree(d, ignore_errors=True)


def scanned(src, dst, seed=7):
    """把矢量 PDF 渲染成 150 dpi 灰度图片，轻微倾斜 + 噪点，再拼成纯图片 PDF（模拟扫描件，没有文字层）。"""
    import pypdfium2 as pdfium
    from PIL import Image, ImageFilter
    rnd = random.Random(seed)
    s = pdfium.PdfDocument(src)
    imgs = []
    for i in range(len(s)):
        im = s[i].render(scale=150 / 72, grayscale=True).to_pil().convert('L')
        im = im.rotate(rnd.uniform(-0.8, 0.8), resample=Image.BICUBIC, expand=False, fillcolor=255)
        px = im.load()
        for _ in range(im.width * im.height // 900):
            x, y = rnd.randrange(im.width), rnd.randrange(im.height)
            px[x, y] = rnd.choice((90, 140, 200))
        im = im.filter(ImageFilter.GaussianBlur(0.35)).point(lambda v: 245 if v > 235 else v)
        imgs.append(im.convert('RGB'))
    s.close()
    imgs[0].save(dst, save_all=True, append_images=imgs[1:], resolution=150)


tmp = os.path.join(OUT, '_vec1.pdf')
html_pdf(DOC1, tmp)
scanned(tmp, os.path.join(OUT, 'CNC加工中心夹具维护保养手册（扫描件）.pdf'))
os.remove(tmp)
html_pdf(DOC2, os.path.join(OUT, '壳体铸件缺陷判定标准 Q-HM-QA-012.pdf'))
html_pdf(DOC3, os.path.join(OUT, '球化处理作业指导书 HM-FD-SOP-007.pdf'))
for f in os.listdir(OUT):
    print(f, os.path.getsize(os.path.join(OUT, f)))
