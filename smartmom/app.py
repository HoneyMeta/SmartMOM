"""应用入口：登录、元数据、各业务接口、前端静态文件、采集启动。"""
from .i18n import _tr
import logging
import os

from fastapi import Body, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, audit, auth, context, crud, db, perms
from .auth import current_user
from .collector import COLLECTOR
from .db import clock
from .schema import ROLES, spec_json
from .agent import api as agent_api
from .services import ai, ai_demo, ai_switch, assistant, cross, equipment, foundry, machining, ops, production, quality, shell, views, warehouse
from .services import home, home_feed      # 工作台驾驶舱 / 车间大屏数据 + 提醒与 AI 值守信息流（provider 接口见 home_feed.py）

WEB = os.path.join(db.ROOT, 'web', 'dist')
log = logging.getLogger('mes')


async def _backup_loop():
    """定时备份（系统参数 backup_time / backup_enabled），每 30 秒看一次。"""
    import asyncio
    from . import backup
    await asyncio.sleep(30)
    while True:
        wait = 30
        try:
            if await asyncio.to_thread(backup.due_now):
                await asyncio.to_thread(backup.create, 'scheduled', _tr('每日定时备份'), 'system:schedule')
        except Exception:
            log.exception(_tr('定时备份失败'))
            wait = 30 * 60          # 失败后 30 分钟再试（以前每 30 秒重试一次，磁盘满时反复拷整个库）
        await asyncio.sleep(wait)


def build_app():
    app = FastAPI(title=_tr('智能 MOM'), version=__version__)
    routers = [crud.router, production.router, quality.router, equipment.router, warehouse.router, foundry.router, machining.router, views.router, ops.router,
               cross.router, ai.router, ai_demo.router, agent_api.router, assistant.router, shell.router]
    for r in routers:
        app.include_router(r)
    from .services import admin
    app.include_router(admin.router)       # 5.0 数据底座：角色权限 / 审计 / API 密钥 / 备份 / 数据库状态 / 时序接口（services/admin.py）
    from . import i18n
    i18n.install(app)                      # request language: X-Lang / ?lang= / Accept-Language (smartmom/i18n.py)
    context.install(app)                   # 请求上下文：谁、来源、IP（审计和 AI 工具用）
    app.include_router(home.router)
    app.include_router(home_feed.router)
    # 4.7 业务深化：质量/报工闸门、带约束排产、报工记录与工位终端与工人日报、追溯对账、知识库图纸（gates 要在 warehouse 之后导入，它包住出入库钩子）
    from .services import drawings, gates, rag, report_rules, scheduling, shopfloor, trace_recon
    for r in (gates.router, report_rules.router, scheduling.router, shopfloor.router, trace_recon.router, drawings.router, rag.router):   # rag：知识库问答（独立 RAG 服务的转发层）
        app.include_router(r)
    from .services import exec as exec_m5
    exec_m5.install(app)     # 5.0 现场执行与质量合规：标签 / 包装发运 / 委外 / 备件 / 文件受控 ECN / 量检具 / PFMEA 控制计划 / MSA / 客诉 / 电子签名
    ai_switch.install(app)   # AI 功能开关：/api/ai/switches + 关闭的功能统一返回"已关闭"（见 services/ai_switch.py）
    from .services import ai_plus
    ai_plus.install(app)
    from .factory import api as factory_api, assist as factory_assist
    app.include_router(factory_api.router)     # 5.0 M2 工厂模型与接入中心（/api/factory/…、/api/onboard/…）
    factory_assist.register_ops()              # 接入 AI 草稿的两个操作：补全采集点、按 PLC 程序新建采集点     # 4.7 AI 体验：块协议/钉到工作台、动作草稿、一句话自动化、AI 值守、日报、跨工段 AI 解读（见 services/ai_plus.py）
    from .services import ai50
    ai50.install(app)        # 5.0 M6：MCP 数据接口（/mcp）、动作级节拍分析、保存为技能（见 services/ai50.py）
    from . import impl
    impl.install(app)        # 5.0 实施工具与可配置（M3）：导入、行业模板、自定义字段、表单、审批流程、报表设计器（smartmom/impl）
    from . import erp
    erp.install(app)         # 5.0 内置 ERP（M4）：销售 / 采购 / MRP / 成本 / 应收应付 / 凭证 / 外部 ERP 集成（smartmom/erp）
    from . import docflow
    docflow.install(app)     # 单据转换：规则登记、下推 / 选单 / 反写 / 自动生单 / 单据关系（smartmom/docflow）
    from . import rules
    rules.install(app)       # 业务配置中心 · 流程与规则：公式、校验规则、默认值矩阵、SLA、预警、代理与委托（smartmom/rules）
    from . import openplat
    openplat.install(app)    # 开放服务中心 + 集成服务中心：开放应用 / OAuth2 / 网关 / API 目录 / SDK / 监控；连接器 / 作业 / 重试 / 追踪
    from . import cfgcenter
    cfgcenter.install(app)   # 业务配置中心：编码规则、打印模板与印章、字典、批量修改、列表视图、统一身份认证 OIDC（smartmom/cfgcenter）
    from . import sysadmin
    sysadmin.install(app)    # 系统管理中心：消息通道、特性开关、公告、会话 / 终端、角色互斥、权限交接、脱敏、留存、健康检查、应用中心、翻译、日程
    from . import mes_ext
    mes_ext.install(app)     # 生产执行：排班 / 交接 / 派工 / 流转 / 防错 / 安灯路由 / 终端 / 报表看板…（smartmom/mes_ext）
    from . import qms_ext
    qms_ext.install(app)     # 质量体系（qms）：抽样 AQL、规则引擎、让步会签、审核、培训、指标 / 成本、测量触发（smartmom/qms_ext）
    from . import eam_ext
    eam_ext.install(app)     # 设备运维与健康：点检 / 巡检 / 保养、故障与领用、模具、安全作业、资产、FastBee、告警规则、PHM（smartmom/eam_ext）
    from . import out
    out.install(app)         # 委外管理：用料清单 / 发料补料 / 供应商库存 / 回货倒冲 / 损耗扣款 / 结算 / 进度催货 / 齐套（smartmom/out）
    from . import plan
    plan.install(app)        # 计划管理：主生产计划 / 模拟 / 下达冻结 / 产能负荷 / 可承诺 / 供需明细与平衡 / 例外 / 预测消耗（smartmom/plan）
    from . import mdm
    mdm.install(app)         # 主数据中心（mdm）：档案生命周期 / 应用设置 / 工厂日历与班制 / 组织 / 工作中心 / 库区 / 制造 BOM / 参考数据 / 分发 / 数据治理（smartmom/mdm）
    from . import wm
    wm.install(app)          # 仓储物流（wms）：入库 / 出库 / 调拨调整 / 盘点 / 收货上架拣货发货补货 / 策略 / 设备作业 / 序列号 / 查询报表（smartmom/wm）
    from . import sd
    sd.install(app)          # 客户与销售：经营档案 / 信用 / 黑名单 / 价格策略 / 询价与价格 BOM / 合同 / 预留 / 签收 / 补发 / 变更 / 催收（smartmom/sd）
    from . import plm
    plm.install(app)         # 研发与工艺：设计 BOM / 物料版本 / 特殊特性 / 模具开发 / 产品配置 / 物质合规 / 研发项目（smartmom/plm）
    from . import pu
    pu.install(app)          # 采购与供应商：供应商库 / 准入 / 证照 / 寻源比价 / 合同 / 变更 / 到货通知 / 付款申请 / 绩效 / 冻结 / 黑名单（smartmom/pu）
    from . import bp
    bp.install(app)          # 制造运营基础平台补齐：产前准备 / 标签与 LPN / 异常维护 / 工艺段策略 / 品质维护 / SPC 基础 / 报表查询（smartmom/bp）
    from . import present
    present.install(app)     # 讲解模式（Step 模式）：每个用户的讲解状态、主线 / 完整讲解的讲解词（smartmom/present）
    from . import iot
    iot.install(app)         # 物联网平台（自有）：产品与物模型 / 设备与影子 / 指令下发 / OTA / 场景联动 / 视频通道 / 自带 MQTT broker（smartmom/iot）

    @app.on_event('startup')
    async def _start():
        import asyncio
        from .agent import engine as agent_engine
        from .agent.runtime import RT
        from .schema import agent_run_t
        with db.engine.begin() as c:     # 上次进程退出时还在跑的运行：标为中断（等待审批的保留，批完能接着跑）
            c.execute(agent_run_t.update().where(agent_run_t.c.status.in_(('queued', 'running'))).values(
                status='failed', error=_tr('服务重启，运行被中断'), ended_at=agent_engine.now()))
        await COLLECTOR.start()
        asyncio.create_task(RT.loop())
        asyncio.create_task(_backup_loop())
        from .services import demo_autopilot
        asyncio.create_task(demo_autopilot.loop())   # 只对演示库：按虚拟工厂产量自动下达工单

    @app.post('/api/login')
    def login(request: Request, body: dict = Body(...)):
        from . import login_guard
        name = (body.get('username') or '').strip()
        ip = context.client_ip(request.scope)
        login_guard.precheck(name, ip)          # 账号或 IP 失败太多次 → 429，先不核对密码（smartmom/login_guard.py）
        with db.engine.connect() as c:
            u = auth.login_user(c, name)
        if not u or not u['active'] or not auth.check_pw(body.get('password') or '', u['password_hash']):
            locked = login_guard.failed(name, ip)
            with db.engine.begin() as c:
                audit.audit(c, 'login_fail', 'sys_user', u['id'] if u else None, target=f'login:{name[:60]}', user=name[:80] or '?',
                            detail={'locked': True} if locked else None)
            for h in auth.LOGIN_HOOKS:
                h(u, body, request, False, _tr('账号或密码不对'))
            raise HTTPException(401, _tr('账号或密码不对'))
        login_guard.succeeded(name)
        for h in auth.LOGIN_CHECKS:          # 登录终端安全等：拦下时记一条登录日志
            try:
                h(u, body, request)
            except HTTPException as ex:
                for hk in auth.LOGIN_HOOKS:
                    hk(u, body, request, False, str(ex.detail))
                raise
        with db.engine.begin() as c:
            audit.audit(c, 'login', 'sys_user', u['id'], target=f"login:{u['username']}", user=u['username'])
        extra = {}
        for h in auth.LOGIN_HOOKS:
            extra.update(h(u, body, request, True, '') or {})
        tok = auth.make_token(u, extra=extra)
        return {'token': tok, 'user': {'username': u['username'], 'name': u['name'], 'roles': u['roles']}}

    @app.get('/api/setup/admin')
    def setup_admin_state():
        """First start of a production install: is the administrator account still to be created? (no login needed)"""
        from . import i18n, seed
        with db.engine.connect() as c:
            return {'needed': seed.needs_admin(c), 'demo': i18n.demo_mode(), 'lang': i18n.lang()}

    @app.post('/api/setup/admin')
    def setup_admin(body: dict = Body(...)):
        """Create the first administrator (only while none exists), then log in. Afterwards the set-up wizard runs."""
        from . import seed
        try:
            with db.engine.begin() as c:
                seed.create_admin(c, body.get('username'), body.get('password'), body.get('name') or '')
                u = db.get(c, 'sys_user', username=(body.get('username') or '').strip())
                audit.audit(c, 'create_admin', 'sys_user', u['id'], target='setup:admin', user=u['username'])
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {'token': auth.make_token(u), 'user': {'username': u['username'], 'name': u['name'], 'roles': u['roles']}}

    @app.get('/api/me')
    def me(user=Depends(current_user)):
        with db.engine.connect() as c:
            company = db.setting(c, 'company', '')
        sc = perms.user_scope(user)
        from . import i18n
        names = {**ROLES, **{k: v['name'] for k, v in perms.roles().items()}}
        codes = user.get('role_list') or auth.split_roles(user.get('roles'))
        return {**{k: db.jsonable(v) for k, v in user.items() if not k.startswith('_')}, 'company': company, 'now': db.jsonable(clock.now()),
                'role_labels': i18n.tr_obj([names.get(r, r) for r in codes]),          # 角色显示名
                'writable': sorted({e['module'] for e in spec_json() if auth.can_write(user, e['name'])}),
                'perms': perms.effective_perms(user), 'scope': sc, 'scope_label': perms.scope_label(sc)}

    @app.post('/api/me/password')
    def change_pw(body: dict = Body(...), user=Depends(current_user)):
        with db.engine.begin() as c:
            u = db.get(c, 'sys_user', username=user['username'])
            if not auth.check_pw(body.get('old') or '', u['password_hash']):
                raise HTTPException(400, _tr('原密码不对'))
            if len(body.get('new') or '') < 6:
                raise HTTPException(400, _tr('新密码至少 6 位'))
            db.update(c, 'sys_user', u['id'], {'password_hash': auth.hash_pw(body['new'])}, raw=True)
        return {'ok': True}

    @crud.action('sys_user', 'reset_pw')
    def reset_pw(c, u, body, user):
        from . import i18n
        pw = body.get('password') or ('honey123' if i18n.demo_mode() else '')
        if len(pw) < 8 and not i18n.demo_mode():
            raise HTTPException(400, _tr('新密码至少 8 位'))
        db.update(c, 'sys_user', u['id'], {'password_hash': auth.hash_pw(pw)}, raw=True)
        return {'msg': _tr('密码已重置为 {pw}', pw=pw) if i18n.demo_mode() else _tr('密码已重置')}

    @app.get('/api/meta')
    def meta(user=Depends(current_user)):
        ents = spec_json()
        for e in ents:
            e['mkey'] = perms.MODULE_KEYS.get(e['module'])
        from . import i18n, idem
        return {'entities': i18n.tr_meta(ents), 'roles': i18n.tr_obj({**ROLES, **{k: v['name'] for k, v in perms.roles().items()}}),
                'lang': i18n.lang(), 'langs': list(i18n.LANGS), 'demo': i18n.demo_mode(), 'idem': idem.meta()}          # idem：要带 Idempotency-Key 的写操作

    @app.get('/api/clock')
    def clk():
        return {'now': db.jsonable(clock.now()), 'data': clock.seen or clock.data_now is not None}

    @app.get('/api/collector')
    def coll(user=Depends(current_user)):
        from . import ts
        from .ingest import GATE, ING
        return {'status': {str(k): v for k, v in COLLECTOR.status.items()}, 'codes': {str(k): v for k, v in COLLECTOR.status.codes().items()}, 'stats': dict(ING.stats), 'now': db.jsonable(clock.now()),
                'gate': GATE.status(), 'ts': {**dict(ts.STATS), 'pending': ts.pending(), 'mode': ts.mode()}}

    if os.path.isdir(WEB):
        app.mount('/assets', StaticFiles(directory=os.path.join(WEB, 'assets')), name='assets')

        fresh = {'Cache-Control': 'no-cache'}          # 首页每次都要问一下服务器：不然升级后浏览器还拿旧首页，去找已经不存在的脚本

        @app.get('/{path:path}')
        def spa(path: str):
            if path.startswith('api/'):
                raise HTTPException(404, _tr('没有这个接口'))
            f = os.path.join(WEB, path)
            if path and os.path.isfile(f) and os.path.abspath(f).startswith(os.path.abspath(WEB)):
                return FileResponse(f, headers=fresh if f.endswith(('.html', 'sw.js')) else None)
            return FileResponse(os.path.join(WEB, 'index.html'), headers=fresh)
    return app
