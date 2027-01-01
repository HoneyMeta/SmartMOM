<div align="center">

<img src="docs/images/banner-zh.gif" alt="蜂元智能 MOM（SmartMOM）：面向离散制造的开源 MOM / MES" width="100%" />

<h3>面向离散制造的开源智能 MOM / MES</h3>

<p>
  <a href="https://www.honeymeta.com/smartmom/trial/">在线体验</a> ·
  <a href="#让工厂生产管理更透明更高效">核心价值</a> ·
  <a href="#界面预览">界面预览</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#系统架构">系统架构</a> ·
  <a href="docs/getting-started.md">文档</a> ·
  <a href="https://github.com/HoneyMeta/SimFactory">SimFactory</a>
</p>

<p>
  <a href="https://github.com/HoneyMeta/SmartMOM/stargazers"><img src="https://img.shields.io/github/stars/HoneyMeta/SmartMOM?style=flat-square&logo=github&color=yellow" alt="Stars" /></a>
  <a href="https://github.com/HoneyMeta/SmartMOM/releases"><img src="https://img.shields.io/github/v/release/HoneyMeta/SmartMOM?style=flat-square&color=blue" alt="Release" /></a>
  <a href="https://github.com/HoneyMeta/SmartMOM/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/HoneyMeta/SmartMOM/ci.yml?branch=main&style=flat-square&label=CI" alt="CI" /></a>
  <a href="https://github.com/HoneyMeta/SmartMOM/pkgs/container/smartmom"><img src="https://img.shields.io/badge/image-ghcr.io%2Fhoneymeta%2Fsmartmom-2496ED?style=flat-square&logo=docker&logoColor=white" alt="Docker" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/HoneyMeta/SmartMOM?style=flat-square" alt="License" /></a>
</p>

<p>
  <a href="README.md"><img src="https://img.shields.io/badge/简体中文-155EEF?style=flat-square" alt="简体中文" /></a>
  <a href="README.en.md"><img src="https://img.shields.io/badge/English-d9d9d9?style=flat-square" alt="English" /></a>
</p>

<a href="https://www.honeymeta.com/smartmom/"><img src="https://img.shields.io/badge/%E8%8E%B7%E5%8F%96%E5%95%86%E4%B8%9A%E7%89%88-%E5%9C%A8%E7%BA%BF%E4%BD%93%E9%AA%8C%20%C2%B7%20%E6%8A%A5%E4%BB%B7%20%C2%B7%20%E8%81%94%E7%B3%BB%E6%88%91%E4%BB%AC-D9822B?style=for-the-badge" alt="获取商业版：在线体验 · 报价 · 联系我们" /></a>

</div>

**蜂元智能 MOM（SmartMOM）** 是一套面向离散制造企业的开源 MOM / MES 系统，覆盖铸造、机加工、注塑、装配等多种车间场景。我们深度探索 AI 与工业制造的结合，把 AI 应用到生产的每一根毛细血管，为工厂数字化与智能化升级提供统一的生产管理平台。

蜂元智能 MOM 已在多家工厂落地使用。系统直接装在工厂自己的服务器上，数据留在自己手里。不管你是想先跑通一套免费的开源车间系统，还是准备评估商业版行业方案，往下看两分钟就能摸清它能帮你做什么。

<p align="center">
  <img src="docs/images/architecture-zh.webp" alt="蜂元智能 MOM 全景架构" width="100%" />
</p>

---

## 让工厂生产管理更透明、更高效

很多离散工厂上数字化最怕两件事：系统买回来太重用不起来，或者各部门各用各的表，账和现场对不上。

**本体 + 行业包 + AI 二开，从通用流程一直覆盖到每家工厂的个性需求**

系统本体覆盖离散制造的通用业务，接单、计划、排产、报工、质量、设备、库存到成本，部署后即可使用。行业包叠加在本体之上，补齐特定行业的工序、设备类型、缺陷代码、检验模板和报表：开源版内置铸造、机加工、注塑、装配四个行业模板，商业版另有压铸、汽车零部件（IATF 16949）、电子 SMT 等行业包及扩展套件。本体和行业包之外的个性化需求，在商业版里可以直接用自然语言交给 AI，由 AI 在系统内完成二次开发，经沙箱测试后发布上线，再偏、再细的现场场景也能补上。

<p align="center">
  <img src="docs/images/coverage-layers-zh.webp" alt="本体、行业包、AI 二开三层覆盖示意图" width="88%" />
</p>

**几千个页面不必逐一培训，日常操作可以交给 AI**

MOM 这类系统通常有几千个页面、几千个业务场景，操作复杂，培训和实施的投入往往不亚于软件本身。蜂元智能 MOM 从两方面降低这部分成本。一是功能分类清晰：菜单按仓库、质量、生产执行、设备资产等业务系统分组，各岗位登录后只看到自己权限内的功能，上手快。二是日常操作交给 AI：要查的数据直接问，AI 按提问人的权限从系统里查出来并给出分析；开维修工单、提不合格品、发安灯、调整排程这类操作由 AI 起草，相关人员确认后执行；需要长期盯着的指标，一句话就能设成自动预警。实施和运维人员不用再逐页讲解，培训与维护成本大幅降低。

<p align="center">
  <img src="docs/images/ai-task-zh.gif" alt="AI 执行任务实录：一句话交代任务，AI 起草，人确认后执行" width="88%" />
</p>

蜂元智能 MOM 把工厂日常运转最核心的环节串成一条线：
* **订单和排产不再靠拍脑袋**：从销售接单、采购备料、MRP 算缺口，到车间有限产能排产和派工，缺料、停机、缺模具、操作工技能不匹配都会提前标出来，心里有数再开工。
* **实时掌握生产进度与设备效率**：直接连机床和现场设备采数，哪台设备在干活、哪台报警停机，在 2D/3D 工厂地图和实时大屏上一眼看清。设备综合效率（OEE）按真实状态和产出自动算出来，不靠统计员估，也不用人工填表。
* **规范生产报工，实现全流程质量追溯**：电脑、工位屏、手机扫码都能报工，系统自动拦住重复报工、超报、跳工序和没过首检的活，被冻结的批次直接报不了工。来料、过程、首件、出货检验到不合格品返修和 8D 报告全程留档，客户投诉时能快速锁定在库受影响批次。
* **打通生产、库存与成本管理**：出入库、盘点、领料齐套、AGV 搬运和生产工单联动，月底不用全厂熬夜对账，工单实际成本、标准成本差异和财务凭证都能自动核算导出。


## 我们在哪些地方做得不一样？

### 1. 通用本体打底，行业包和 AI 二开按需叠加
市面上很多 MES 要么只管到通用的“派单—报工”，要么只针对单一行业，换一类车间就水土不服。蜂元智能 MOM 采用分层设计：本体覆盖各行业通用的生产管理，行业包把特定行业的关键工艺直接做进系统，两者之外的个性化需求由 AI 二开补齐。铸造、机加工、注塑、装配、压铸、汽车零部件、电子等不同类型的工厂，都可以在同一套系统上管起来。

以铸造和机加工为例：铸造端管熔炼炉次成分、温度、电耗、球化记录，还能按线性规划算最低成本配料；机加端管 NC 程序审批下发、刀具台账寿命，并按主轴负载估算刀具磨损。零件在机加工环节才暴露出缺陷时，系统能顺着一件一码一路倒查回铸造车间的具体炉次、浇包、浇注温度、残镁和型砂参数，并用卡方检验找出最可疑的参数，减少跨车间质量问题的排查与沟通成本。

行业包也覆盖不到的需求，在商业版中可以直接交给 AI：用自然语言描述需求，AI 整理出开发方案，生成功能并在沙箱中测试，确认无误后发布上线。商业版试用环境中的“SMT 上料防错”套件，就是由 AI 二开生成的示例。

### 2. 内置 ERP，兼容企业现有系统
中小工厂还没有 ERP 时，可以直接用系统自带的销售、采购、MRP、成本核算与应收应付，一套软件管全厂。如果厂里已经跑着成熟的 ERP，也能切成外部 ERP 模式，通过标准接口与现有 ERP 同步业务数据，不折腾现有财务和业务流程。金蝶云星空有现成的对接器，见 [对接金蝶云星空](docs/对接金蝶云星空.md)。

### 3. AI 干活有边界，好用又不添乱
我们不是在界面角落塞一个聊天框了事，而是把 AI 放进了日常管理的各个环节：每个页面旁边都有懂业务的 AI 助手，能按岗位权限直接查现场数据；系统还能自动生成带分析的生产日报、全天盯防质量和交期异常，甚至按可视化流程编排工业智能体。

同时把安全红线划得很死：AI 查数严格遵守员工自己的权限范围；只要涉及开维修单、提不合格品、发安灯或改排程，AI 只能先写草稿，必须由人点确认才会真正执行，关键流程还能加人工审批节点。大模型既能接云端服务，也能用工厂自己部署的本地模型，默认关闭，想开再开。

### 4. 无需接入真实设备，即可体验完整生产流程
选系统最怕光听销售讲、没法真上手看看。你可以直接[申请在线试用](https://www.honeymeta.com/smartmom/trial/)，体验包含压铸、汽车零部件、SMT 等更多行业包的商业版。想在自己电脑上跑开源版也一样方便，仓库里已经自带了一座示范铸造厂 24 小时的完整运行数据，还能联动实时仿真工厂模拟停机和故障，不用接一台真实机床，就能把整套车间流程跑起来看明白。

---

## 界面预览

以下动图录自开源版的示范铸造厂（中文演示数据，默认的“按系统”菜单）：

| | |
|---|---|
| ![工作台：所有系统一览，顶栏切换系统](docs/images/home-zh.gif) | ![任务派工与工位终端报工](docs/images/production-zh.gif) |
| **工作台**：所有系统一屏可见，顶栏一键切换系统 | **派工与报工**：按技能和班次推荐派工，工位终端报工 |
| ![有限产能排产](docs/images/scheduling-zh.gif) | ![设备实时监控与 OEE](docs/images/equipment-zh.gif) |
| **有限产能排产**：按优先级与交期排程，标出约束冲突 | **设备监控与 OEE**：全厂机台实时状态，OEE 自动计算 |
| ![质量概览与 SPC](docs/images/quality-zh.gif) | ![仓储总览与即时库存](docs/images/warehouse-zh.gif) |
| **质量概览与 SPC**：缺陷帕累托、不合格品处置、控制图 | **仓储**：入库、库内作业、库存账到出库一张图 |

<p align="center">
  <img src="docs/images/screen-zh.gif" alt="车间大屏：生产执行、设备状态、质量与保养轮播" width="100%" />
  <br /><b>车间大屏</b>：生产执行、设备状态、质量与保养三屏轮播，安灯实时滚动
</p>

**移动端 App（商业版独有）**：扫码报工、我的任务、设备报修、AI 助手。App 不开源，不在本仓库中。

<p align="center">
  <img src="docs/images/app-screens.webp" alt="移动端 App（商业版独有）：扫码报工、我的任务、设备报修、AI 助手" width="88%" />
</p>

---

## 快速开始

### Docker 一键演示

需安装 Docker 与 Compose v2。仓库内置示范铸造厂 24 小时录播数据，执行以下命令即可在本地跑通完整功能：

```bash
git clone https://github.com/HoneyMeta/SmartMOM.git
cd SmartMOM
echo "MOM_DEMO_LANG=zh" >> .env   # 使用中文演示数据，需在首次启动前设置
docker compose up
```

> 国内访问 GitHub 较慢可使用自动同步的 Gitee 镜像：`git clone https://gitee.com/honeymeta/SmartMOM.git`
>
> Windows PowerShell 中请把第三行换成 `Set-Content .env MOM_DEMO_LANG=zh`，否则生成的 `.env` 文件编码 Docker 无法读取。

命令会启动三个容器：`mom`（SmartMOM 与前端）、`db`（PostgreSQL 17）和 `replayer`（数据回放器）。首次构建镜像需几分钟，启动约 1 分钟后驾驶舱、工厂地图与 OEE 即可出数。

- **访问地址**：`http://localhost:8900`
- **管理员账号**：`admin` / `honey123`
- **其他角色账号**：`manager`、`planner`、`leader`、`operator`、`qc`、`maint`、`wh`、`engineer`（密码同为 `honey123`）
- **演示数据语言**：上面第三行设置了中文演示数据，去掉这一行则为英文。语言在首次建库时确定，之后要更换需先执行 `docker compose down -v` 清空数据再重新启动

### 联动实时仿真工厂（SimFactory）

需 Docker Compose 2.20 及以上版本。加上 `--profile factory` 可将数据源切换为 [SimFactory](https://github.com/HoneyMeta/SimFactory) 实时仿真，支持随时调速、注入故障与停机：

```bash
docker compose --profile factory up
```

SimFactory 控制台位于 `http://localhost:8800`（`admin` / `honey123`），启动后自动接管演示端口（MQTT `1883`、OPC UA `4840`、Modbus TCP `5020`），无需修改 SmartMOM 数据源配置。

<details>
<summary><b>展开查看：生产环境部署与本地源码开发</b></summary>

#### 生产部署（Docker）
无演示数据，首次访问时引导创建管理员账号。备份与升级方案见 [docs/deployment.md](docs/deployment.md)：

```bash
cp docker/env.example .env        # 填写 POSTGRES_PASSWORD、TZ 等配置
docker compose -f docker-compose.yml -f docker/compose.production.yml up -d
```

#### 本地源码开发
需 Python 3.12 与 Node.js 20 及以上版本：

```bash
python -m venv .venv
source .venv/bin/activate         # Windows: .venv\Scripts\activate
pip install -r requirements.txt -r replayer/requirements.txt
cd web && npm ci && npm run build && cd ..

# 终端 1：启动数据回放（也可在同机以演示模式运行 SimFactory）
python -m replayer

# 终端 2：演示模式启动后端（默认使用 SQLite：data/mes.db）
MOM_DEMO=1 python -m smartmom serve
```

前端开发热更新可在 `web/` 目录下执行 `npm run dev`（Vite 端口 `5190`，`/api` 代理至 `8900`）。不设置 `MOM_DEMO=1` 即为纯净生产库，可在浏览器或通过 `python -m smartmom create-admin --username admin` 创建管理员。更多细节见 [docs/getting-started.md](docs/getting-started.md)。

</details>

---

## 完整功能清单

按 ISA-95（IEC 62264）活动领域分组。网页左侧菜单默认“按系统”分组（上方动图用的就是这一种），也可以在 **工软技术平台 → 界面配置 → 菜单方案** 换成与本清单结构相同的“按业务域”菜单。

<details>
<summary><b>展开查看全部七大模块功能矩阵</b></summary>

| 运营域 | 核心功能模块 |
|---|---|
| **生产运营** | • **基础建模**：工厂、车间、产线、工位、物料、BOM、工艺路线、班次班组<br>• **排产与报工**：有限产能排产（标出缺料/停机/技能/模具/换型冲突与假设分析）、派工；PC / 工位终端（`/station`）/ 手机扫码 PWA（`/m`）报工及防重/防超/防跳序/首检/冻结拦截闸门<br>• **追溯与现场**：一件一码与批次双向追溯及对账、安灯、考勤工时、班组长日报审批、设备动作级节拍基线与漂移检测<br>• **现场执行**：工艺参数包与电子作业指导、上料防错、线边物料、转序与批次谱系、交接班与花名册、计件工资、开工前准备检查、扫码工位过程引擎（`/ps`）<br>• **铸造与机加**：熔炼炉次与球化记录、线性规划最低成本配料、NC 程序审批下发、刀具寿命与主轴负载磨损估算、铸造—机加缺陷回溯与协同排产<br>• **包装发运**：ZPL/TSPL/SVG/PDF 标签与激光打码、装箱组托、JSON/Excel/平面文件/EDIFACT 发运通知、委外加工；原材料与产出品标签规则、标签池 |
| **质量运营** | • 来料、过程、首件、出货检验模板；不合格品处置、返修复检、8D 报告、SPC 与过程能力<br>• AIAG-VDA 2019 PFMEA → 控制计划 → 检验模板；量检具校准（电子签名放行）与 MSA（GR&R、偏倚、线性）<br>• 受控文件、工程变更（ECN）影响分析、客诉处理、在库影响品冻结与召回模拟<br>• 抽样方案与转移规则、跳检、让步接收；体系 / 过程 / 产品审核、管理评审、质量目标与质量成本；实验室与留样、培训与资质、风险与产品安全、保修索赔与满意度 |
| **维护与库存** | • 设备台账、实时监控与报警、点检保养计划、维修工单、备件领用、小时能耗<br>• 出入库、盘点、批次冻结/解冻、物料申请与齐套、AGV 搬运任务<br>• **仓储**：收货与上架任务、调拨与移库、循环盘点与复盘、波次拣货、补货规则、库存状态与属性转换、批次台账与效期、库龄 / 周转 / ABC 报表、RCS 对接<br>• **设备资产**：点检 / 巡检 / 保养作业台与整改、工装模具台账与寿命、固定资产、作业安全（作业票、挂牌上锁、特种设备）、设备健康评估与预测性维护 |
| **计划与经营**<br>*(内置 ERP)* | • 销售（价格表、交货计划、信用检查、报价、退货、对账单）；采购（合格供方、请购、订单、收货质检、供应商绩效）<br>• 多层 BOM 净算 MRP（粗能力核算、一键下达工单/采购单）；成本核算（移动平均/实际/标准卷积/差异/结账）、应收应付、记账凭证<br>• 需求预测、主计划、产能负荷、可承诺量与假设分析；客户信用、询报价、合同与催款；供应商准入、询比价、合同、催交、绩效与付款申请；委外发料、进度、收货、损耗与结算<br>• 研发与工艺：设计 BOM 与变型、特殊特性、模具申请与试模、有害物质与法规符合、研发项目与阶段<br>• 外部 ERP 模式：REST API、带签名与重试的 Webhook、中间库同步 |
| **设备接入** | • MQTT（UNS）、Sparkplug B、OPC UA（订阅/轮询与地址空间浏览）、Modbus TCP、HTTP 推送、中间库<br>• 交付包导入（`points.xlsx` 点表、`layout.dxf` 平面图、`*.glb` 三维模型）：校验预览、逐点核对与验收报告<br>• 全点位时序（原始值与 1m/1h 汇总，自动启用 TimescaleDB）、断库本地缓存续传、2D/3D 实时工厂地图<br>• 物联网平台：物模型、设备接入、远程指令与授权、固件升级、场景联动、视频通道、组态画面 |
| **工业 AI** | • 侧边栏权限受控助手、AI 日报点评、质量/设备/排程/物料异常值守、一句话自动化、知识库问答、AI 辅助建点与读 PLC<br>• 可视化智能体编排（聊天/定时/事件/Webhook 触发、人工审批节点、逐节点调试、动作白名单）、`/mcp` 接口、每日调用/Token 上限控制 |
| **平台底座** | • 页面/按钮/API 细粒度权限与工厂/车间/产线数据范围、哈希链审计日志、带到期与 IP 白名单的 API 密钥<br>• 版本化迁移、定时/手动备份与恢复演练；自定义字段、表单、审批流、报表设计器、Excel 导入框架、四大行业模板（铸造/机加/注塑/装配）；界面支持简体中文、英语、越南语、繁体中文<br>• 主数据治理与分发、单据转换（选单 / 下推 / 控量 / 反写）、业务规则与公式、生命周期、时限与预警规则、电子签名、编码规则、打印模板<br>• 开放平台（应用、事件订阅、接口监控）与集成平台（连接器、作业、映射、消息流）、单点登录（OIDC）、数据脱敏、讲解模式 |

</details>

---

## 系统架构

业务时间就是服务器的时间。接仿真器或录播、以高于真实时间的倍率回放时会自动识别，业务时间跟着仿真时间走，各项统计报表依然准确（`MOM_DATA_CLOCK`，见 [docs/configuration.md](docs/configuration.md)）：

* `smartmom/schema*.py`：核心实体定义，一份定义同时生成数据库表、通用 REST 接口（`/api/e/<实体>`）及前端列表与表单页面。
* `smartmom/services/`、`erp/`、`factory/`、`impl/`、`agent/`：业务服务、内置 ERP、工厂模型与接入、配置工具及智能体引擎。
* `smartmom/collector.py`、`ingest.py`、`ts.py`：协议连接器、点位到业务记录的映射及全点位时序存储。
* `smartmom/migrations/`、`web/`、`replayer/`、`tests/`：版本化自动迁移、Vue 3 单页前端、录播回放器及自动化测试集。

<details>
<summary><b>展开查看：环境变量与 AI 配置说明</b></summary>

启动时读取环境变量（兼容旧版 `MES_*` / `HM_*` 前缀，同时存在时以 `MOM_*` 为准）：

| 变量名 | 默认值 | 说明 |
|---|---|---|
| `MOM_DEMO` | 关 | `1` 启用演示账号（`honey123`）与示范工厂数据；不设为正式安装 |
| `MOM_DEMO_LANG` | `en` | 首次建库时的演示数据语言（`en`、`zh` 或 `vi`） |
| `MOM_LANG` | 同演示语言，否则 `en` | 请求未指定语言及后台生成文本的默认语言 |
| `MOM_DB` | `sqlite:///<数据目录>/mes.db` | 数据库地址（如 `postgresql+psycopg://user:pass@host:5432/smartmom`） |
| `MOM_DATA` / `MOM_BACKUP_DIR` | `./data` / `<数据目录>/backups` | 数据目录与备份目录 |
| `MOM_LLM_BASE_URL` / `API_KEY` / `MODEL` | – | OpenAI 兼容大模型接口参数（亦可写入 `config/llm.local.json`） |
| `MOM_ADMIN_PASSWORD` | – | `python -m smartmom create-admin` 非交互模式密码 |
| `MOM_LOGIN_MAX_FAILS` / `LOCK_MINUTES` | `5` / `15` | 账号登录失败锁定阈值与时长（IP 限制 `MOM_LOGIN_IP_MAX_FAILS` 默认 `30`，设 `0` 不锁） |

配置上述 LLM 参数后，由管理员在 **系统 → AI 功能** 打开总开关即可启用（支持每日调用次数与 Token 上限控制，默认 300 次 / 40 万）。完整配置见 [docs/configuration.md](docs/configuration.md) 与 [docs/ai.md](docs/ai.md)。

</details>

<details>
<summary><b>最新版本 v2.0.11（2027-01-01）更新摘要</b></summary>

- 保存不再等大模型：提交换班交接、解释开工检查、分派主数据例外时，先存按规则生成的文字，大模型随后再润色。以前用 SQLite 时，这几秒里其他人的保存都要跟着等。
- 系统时间用服务器的时间，不再受设备时钟影响：设备停机、断线或时钟不准时，到期日、计划和提醒照常。接智能仿真工厂、录播回放器加速运行时自动识别，仍跟着仿真时间走；也可以用 `MOM_DATA_CLOCK` 固定。
- 物料申请发料按仓库的出库规则分批次、分库位，每个批次一笔流水，并计入工单领料。以前出库不带批次，批次库存没有减少，可用数会偏大。
- 采购收货的批次自动建立批次档案（供应商、合格数量、效期）；一行收货只记一个批次；少收以后，剩下的还能再转收货。
- 检验录入不再预先填好“合格”和中间值，没填完的保持待判，首检每一项都要填。**通过接口录入的，没带 `value` 和 `ok` 的项目不再算合格。**
- 角色里勾一个权限，不再把整个模块的“查看”一起放开；数据范围以外的单据不能再通过地址打印。
- 有两个很小的数据库迁移，首次启动时自动执行，升级前请先备份。没有新的依赖包。完整记录见 [CHANGELOG.md](CHANGELOG.md)。

</details>

---

## 开源版与商业版

| 对比项 | 开源版 | 商业版 |
|---|---|---|
| 版本 | 2.x，基于 AGPL-3.0 免费使用 | 领先开源版至少 3 个版本 |
| 行业包 | 内置铸造、机加工、注塑、装配四个行业模板 | 另含独有的行业包及扩展套件 |
| 移动端 App | 暂未开放 | 提供 |
| 服务 | 社区支持（GitHub Issue） | 技术支持、实施、维护、定制等服务（实施、维护、定制依需求定价） |

## 使用方式

- **在线体验**：[申请商业版在线试用账号](https://www.honeymeta.com/smartmom/trial/)，审核通过后开通（含压铸、汽车零部件、SMT 等行业扩展包，内置虚构工厂数据）。
- **开源自托管**：按上方 [快速开始](#快速开始) 部署本仓库代码，基于 AGPL-3.0 协议在本地服务器运行。
- **商业版与授权**：如需集成至闭源产品、提供托管服务以豁免 AGPL 义务，或需要 SLA 技术支持与行业扩展包，请查看 [COMMERCIAL-LICENSE.md](COMMERCIAL-LICENSE.md)、[官网介绍页](https://www.honeymeta.com/smartmom/) 或联系 `dev@honeymeta.com`。

## 路线图与贡献

- **路线图**：持续扩展行业模板与设备模板、增加多语言支持、提供 Kubernetes Helm Chart 与官方 TimescaleDB 镜像、在 `replayer` 中支持 OPC UA 历史与报警事件回放、在 CI 中运行 Playwright 浏览器走查。
- **参与贡献**：提交 Issue、修复、翻译或模板前请先阅读 [CONTRIBUTING.md](CONTRIBUTING.md) 与[行为准则](CODE_OF_CONDUCT.md)；首次提交 PR 需签署 [CLA](CLA.md)；安全漏洞请按 [SECURITY.md](SECURITY.md) 私下报告。

## 许可证

Copyright (C) 2026 蜂元科技（郑州）有限责任公司（HoneyMeta Technology (Zhengzhou) Co., Ltd.）

SmartMOM 采用 **GNU Affero 通用公共许可证 v3.0 或更高版本**（[LICENSE](LICENSE)）。第三方组件与致谢见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)。