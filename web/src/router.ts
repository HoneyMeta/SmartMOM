import { createRouter, createWebHistory } from 'vue-router';
import { loadSession, session } from './api';
import { can, pagePerm } from './perm';
import Layout from './layout/Layout.vue';
import { MENU } from './layout/nav';
import { loadImplState } from './impl/state';          // M3: Setup Wizard state, optional modules

const P = (n: string) => () => import(`./pages/${n}.vue`);

// Menus are defined in layout/nav.ts; MENU export kept here for legacy code
export { MENU };

// meta.feature: required AI feature; when off, the shell shows the "Disabled" page (layout/FeatureOff.vue) without loading the page
export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', component: P('Login'), meta: { public: true } },
    { path: '/scada/share/:token', component: P('ScadaRun'), meta: { public: true } },          // SCADA / big-screen share link (read-only, no sign-in)
    { path: '/screen', component: P('Screen') },
    { path: '/m', component: P('Mobile') },
    { path: '/m/ps/:code?', component: P('ScanStation'), props: { mobile: true } },          // Scan station on a phone / PDA (process engine)
    { path: '/station', component: P('Station') },          // Workstation Terminal (full-screen shop-floor PC, large touch buttons)
    {
      path: '/', component: Layout, children: [
        { path: '', component: P('Home') },
        // These entities have dedicated pages (static paths take precedence over e/:entity)
        { path: 'e/report', component: P('Reports') },
        { path: 'e/ncr', component: P('Ncr') },
        { path: 'e/rework', redirect: '/quality/rework' },
        { path: 'e/schedule_proposal', component: P('ScheduleAdjust') },
        { path: 'e/kb_doc', component: P('Knowledge') },
        { path: 'quality/fai', component: P('QualityGates'), meta: { tab: 'fai' } },
        { path: 'quality/hold', component: P('QualityGates'), meta: { tab: 'hold' } },
        { path: 'quality/rework', component: P('QualityGates'), meta: { tab: 'rework' } },
        { path: 'trace/recon', component: P('TraceRecon') },
        { path: 'labor/daily', component: P('LaborDaily') },
        { path: 'labor/hours', component: P('LaborDaily') },
        { path: 'e/:entity', component: P('EntityPage'), props: true },
        { path: 'production/gantt', component: P('Gantt') },
        { path: 'trace', component: P('Trace') },
        { path: 'quality', component: P('Quality') },
        { path: 'quality/spc', component: P('Spc') },
        { path: 'equipment/monitor', component: P('Monitor') },
        { path: 'equipment/oee', component: P('Oee') },
        { path: 'equipment/maint', component: P('Maint') },
        { path: 'warehouse', component: P('Stock') },
        { path: 'energy', component: P('Energy') },
        { path: 'foundry/heats', component: P('Heats') },
        { path: 'foundry/charge', component: P('Charge'), meta: { feature: 'charge_opt' } },
        { path: 'machining/tools', component: P('Tools') },
        { path: 'machining/defects', component: P('MachDefects') },
        { path: 'cross/backtrace', component: P('Backtrace') },
        { path: 'cross/coplan', component: P('Coplan') },
        { path: 'ai/chat', component: P('Chat'), meta: { feature: 'ask' } },
        { path: 'ai/rag', component: P('Rag'), meta: { perm: 'ai.kb_doc.read' } },          // Knowledge-base Q&A (RAG service: PaddleOCR → bge-m3 → Milvus hybrid → rerank)
        { path: 'ai/daily', component: P('Daily') },          // Viewable with AI off (rule-based); only AI insight needs "AI Daily Report"
        { path: 'ai/automations', component: P('Automations'), meta: { feature: 'automation' } },
        { path: 'ai/watch', component: P('Watch'), meta: { feature: 'watch' } },
        { path: 'cycle', component: P('Cycle'), meta: { perm: 'cycle.view' } },                       // 5.0 M6: motion-level cycle time analysis
        { path: 'ai/skills', component: P('Skills'), meta: { feature: 'skills', perm: 'skill.use' } },  // 5.0 M6: AI skill library
        { path: 'system/mcp', component: P('McpSetup'), meta: { perm: 'system.apikey.manage' } },     // 5.0 M6: MCP connectivity
        { path: 'system', component: P('System') },
        { path: 'system/roles', component: P('AdminRoles'), meta: { perm: 'system.role.manage' } },
        { path: 'system/audit', component: P('AdminAudit'), meta: { perm: 'system.audit.view' } },
        { path: 'system/apikeys', component: P('AdminApiKeys'), meta: { perm: 'system.apikey.manage' } },
        { path: 'system/backups', component: P('AdminBackups'), meta: { perm: 'system.backup.view' } },
        { path: 'forbidden', component: P('Forbidden'), meta: { public: true } },
        { path: 'system/ai', component: P('AiSettings') },
        { path: 'agents', component: P('Agents'), meta: { feature: 'agents' } },
        { path: 'agents/:id', component: P('AgentEditor'), props: true, meta: { feature: 'agents' } },
        { path: 'approvals', component: P('Approvals') },          // Approval workflows (M3) don't depend on AI: with AI off only workflow approvals are shown
        // 5.0 implementation tools & configurability (M3)
        { path: 'impl', component: P('ImplHome'), meta: { perm: 'impl.impl_task.read' } },
        { path: 'impl/setup', component: P('ImplSetup'), meta: { perm: 'impl.setup.run' } },
        { path: 'impl/import', component: P('ImplImport'), meta: { perm: 'impl.import.run' } },
        { path: 'impl/import/history', component: P('ImplImport'), meta: { perm: 'impl.import.run', tab: 'history' } },
        { path: 'impl/packs', component: P('ImplPacks'), meta: { perm: 'impl.pack.view' } },
        { path: 'impl/fields', component: P('ImplFields'), meta: { perm: 'config.field.manage' } },
        { path: 'impl/forms', component: P('ImplForms'), meta: { perm: 'config.form.manage' } },
        { path: 'impl/flows', component: P('ImplFlows'), meta: { perm: 'config.flow.manage' } },
        { path: 'impl/reports', component: P('ImplReports') },
        { path: 'system/files', component: P('SystemFiles'), meta: { perm: 'system.admin.ops' } },          // system administration
        { path: 'system/health', component: P('SystemHealth'), meta: { perm: 'system.admin.ops' } },
        { path: 'system/jobs', component: P('SystemJobs'), meta: { perm: 'system.admin.ops' } },
        { path: 'system/translations', component: P('Translations'), meta: { perm: 'system.admin.ops' } },
        { path: 'system/nav-scheme', component: P('SystemNavScheme'), meta: { perm: 'system.admin.ops' } },          // menu scheme: by domain / by system
        { path: 'system/present', component: P('SystemPresent') },          // presentation mode, per user
        { path: 'system/apps', component: P('AppCenter') },
        { path: 'system/effective-perms', component: P('EffectivePerms'), meta: { perm: 'system.role.manage' } },
        { path: 'open/apis', component: P('OpenPortal') },          // open platform & integration
        { path: 'open/monitor', component: P('OpenMonitor') },
        { path: 'int', component: P('IntegrationCenter') },
        { path: 'out', component: P('OutWorkbench') },
        { path: 'out/settings', component: P('OutSettings') },
        { path: 'plan', component: P('PlanWorkbench') },
        { path: 'sales/workbench', component: P('SalesWorkbench'), meta: { perm: 'sales.sales_order.read' } },
        { path: 'plm', component: P('PlmWorkbench'), meta: { perm: 'plm.plm_ebom.read' } },
        { path: 'purchase/workbench', component: P('PurchaseWorkbench') },
        { path: 'config/code-rules', component: P('CodeRules') },
        { path: 'config/dicts', component: P('Dictionaries') },
        { path: 'config/esign', component: P('EsignPolicy') },
        { path: 'config/refs', component: P('ConfigRefs') },
        { path: 'workbench/calendar', component: P('WorkCalendar') },
        { path: 'config/rules', component: P('RuleCatalog') },          // rule catalog / formula editor / lifecycles
        { path: 'config/formulas', component: P('FormulaEditor') },
        { path: 'config/lifecycles', component: P('Lifecycles') },
        { path: 'system/docflow', component: P('DocflowRules') },          // document conversion rules
        // Production execution coverage (smartmom/mes_ext): dispatch, floor command, collaboration, rosters, error-proofing, boards, terminals
        { path: 'mes/board/:kind', component: P('MesBoard') },
        { path: 'mes/roster', component: P('MesRoster') },
        { path: 'mes/dispatch', component: P('MesDispatch') },
        { path: 'mes/command', component: P('MesCommand') },
        { path: 'mes/collab', component: P('MesCollab') },
        { path: 'mes/precheck', component: P('MesPrecheck') },
        { path: 'mes/feeding', component: P('MesFeeding') },
        { path: 'mes/errorproof', component: P('MesErrorproof') },
        { path: 'mes/esop', component: P('MesEsop') },
        { path: 'mes/terminals', component: P('MesTerminals') },
        { path: 'mes/login-policy', component: P('MesLoginPolicy') },
        { path: 'mes/settings', component: P('MesSettings') },
        { path: 'mes/report-rules', component: P('ReportRules') },
        { path: 'mes/lots', component: P('MesLots') },
        { path: 'mes/materials', component: P('MesMaterials') },
        { path: 'bp/q/:qkey', component: P('BpQuery'), props: true },          // base-platform report queries (smartmom/bp/queries.py)
        { path: 'ps', component: P('ScanStation') },                    // Process engine: scan stations (launcher) and one station
        { path: 'ps/run/:code', component: P('ScanStation') },
        { path: 'board', component: P('Board') },                       // Boards (page template): list and one board
        { path: 'board/:code', component: P('Board') },
        { path: 'andon', component: P('Andon') },
        // 5.0 M2 Connectivity Center (plant model & connectivity): one page, tabs by meta.tab
        { path: 'onboard', component: P('Onboard'), meta: { tab: 'overview' } },
        { path: 'onboard/check', component: P('Onboard'), meta: { tab: 'check' } },
        { path: 'onboard/discover', component: P('Onboard'), meta: { tab: 'discover' } },
        { path: 'onboard/model', component: P('Onboard'), meta: { tab: 'model' } },
        { path: 'onboard/twin', component: P('Onboard'), meta: { tab: 'twin' } },
        { path: 'onboard/ai', component: P('Onboard'), meta: { tab: 'ai' } },
        // 5.0 shop-floor execution & quality compliance (M5)
        { path: 'exec/labels', component: P('LabelDesigner') },
        { path: 'exec/pack', component: P('PackStation'), meta: { tab: 'station' } },
        { path: 'exec/ship', component: P('PackStation'), meta: { tab: 'ship' } },
        { path: 'exec/outsource', component: P('Outsource') },
        { path: 'exec/spares', component: P('Spares') },
        { path: 'exec/docs', component: P('DocControl') },
        { path: 'exec/ecn', component: P('Ecn') },
        { path: 'iatf/gauges', component: P('Gauges') },
        { path: 'iatf/pfmea', component: P('Pfmea') },
        { path: 'iatf/msa', component: P('Msa') },
        { path: 'iatf/complaints', component: P('Complaints') },
        // 5.0 M4 built-in ERP: document pages share ErpDocs (meta.kind = document type)
        { path: 'sales/board', component: P('ErpSalesBoard'), meta: { perm: 'sales.sales_order.read' } },
        { path: 'sales/orders', component: P('ErpDocs'), meta: { kind: 'sales_order', perm: 'sales.sales_order.read' } },
        { path: 'sales/quotes', component: P('ErpDocs'), meta: { kind: 'quotation', perm: 'sales.quotation.read' } },
        { path: 'sales/deliveries', component: P('ErpDocs'), meta: { kind: 'delivery_order', perm: 'sales.delivery_order.read' } },
        { path: 'sales/returns', component: P('ErpDocs'), meta: { kind: 'sales_return', perm: 'sales.sales_return.read' } },
        { path: 'purchase/board', component: P('ErpPurchaseBoard'), meta: { perm: 'purchase.purchase_order.read' } },
        { path: 'purchase/orders', component: P('ErpDocs'), meta: { kind: 'purchase_order', perm: 'purchase.purchase_order.read' } },
        { path: 'purchase/receipts', component: P('ErpDocs'), meta: { kind: 'purchase_receipt', perm: 'purchase.purchase_receipt.read' } },
        { path: 'purchase/returns', component: P('ErpDocs'), meta: { kind: 'supplier_return', perm: 'purchase.supplier_return.read' } },
        { path: 'mrp', component: P('ErpMrp'), meta: { perm: 'mrp.mrp_suggestion.read' } },
        { path: 'finance/cost', component: P('ErpCost'), meta: { perm: 'cost.wo_cost.read' } },
        { path: 'finance/arap', component: P('ErpArAp'), meta: { perm: 'finance.ar_invoice.read' } },
        { path: 'finance/ar_invoices', component: P('ErpDocs'), meta: { kind: 'ar_invoice', perm: 'finance.ar_invoice.read' } },
        { path: 'finance/ap_invoices', component: P('ErpDocs'), meta: { kind: 'ap_invoice', perm: 'finance.ap_invoice.read' } },
        { path: 'finance/vouchers', component: P('ErpVoucher'), meta: { perm: 'finance.voucher.read' } },
        { path: 'system/erp', component: P('ErpIntegration'), meta: { perm: 'erp.monitor.view' } },
        // QMS coverage (smartmom/qms_ext): dashboard, sampling calculator, rule simulator, risk matrix, COPQ, qualification matrix, audit calendar
        { path: 'qms', component: P('QmsDashboard') },
        { path: 'qms/sampling', component: P('QmsSampling') },
        { path: 'qms/rules', component: P('QmsRules') },
        { path: 'qms/risk', component: P('QmsRisk'), meta: { perm: 'qms.risk_item.read' } },
        { path: 'qms/copq', component: P('QmsCopq'), meta: { perm: 'qms.copq_entry.read' } },
        { path: 'qms/training', component: P('QmsTraining'), meta: { perm: 'master.skill.read' } },
        { path: 'qms/calendar', component: P('QmsCalendar') },
        // Master data center (smartmom/mdm): dashboard, factory calendar month view, duplicate check & merge workbench, BOM version compare
        { path: 'mdm', component: P('MdmHome') },
        { path: 'mdm/calendar', component: P('MdmCalendar'), meta: { perm: 'calendar.factory_calendar.read' } },
        { path: 'mdm/dedup', component: P('MdmDedup'), meta: { perm: 'mdg.mdm_dup.read' } },
        { path: 'mdm/bom-compare', component: P('MdmBomCompare'), meta: { perm: 'mdm.mbom.read' } },
        // Warehouse coverage (smartmom/wm): overview with business flow and KPIs, parameter pages
        { path: 'wm', component: P('WmOverview'), meta: { perm: 'warehouse.stock.read' } },
        { path: 'wm/settings', component: P('WmSettings'), meta: { perm: 'warehouse.stock.read' } },
        // EAM coverage (smartmom/eam_ext): check / patrol / maintenance orders and records, mold life, analytics, IoT monitor / history, cockpit, asset reconciliation, alert rules
        { path: 'eam/work/:kind', component: P('EamWork'), meta: { mode: 'orders' } },
        { path: 'eam/records/:kind', component: P('EamWork'), meta: { mode: 'records' } },
        { path: 'eam/tooling/life', component: P('EamToolingLife') },
        { path: 'eam/analysis', component: P('EamAnalysis') },
        { path: 'eam/iot/monitor', component: P('EamIot'), meta: { tab: 'monitor', perm: 'iot.iot_device.read' } },
        { path: 'eam/iot/history', component: P('EamIot'), meta: { tab: 'history', perm: 'equipment.ts.read' } },
        { path: 'eam/cockpit', component: P('EamCockpit') },
        { path: 'eam/asset', component: P('EamAssetRecon'), meta: { perm: 'asset.asset_ledger.read' } },
        { path: 'eam/rules', component: P('EamRules'), meta: { perm: 'phm.eval_rule.read' } },
        { path: 'eam/sop', component: P('EntityPage'), props: { entity: 'kb_doc' }, meta: { perm: 'ai.kb_doc.read' } },          // standard work library: the generic list over the knowledge base
        // EAM phase 2: equipment health (PHM: health / degradation / risk / data health / model evaluation / spare forecast / value) and SCADA screens (list, runner, designer)
        { path: 'phm', component: P('EamPhm') },
        { path: 'eam/scada', component: P('EamScada'), meta: { perm: 'iot.scada_view.read' } },
        { path: 'eam/scada/:id', component: P('ScadaRun'), meta: { perm: 'iot.scada_view.read' } },
        { path: 'eam/scada/:id/edit', component: P('EamScadaEdit'), meta: { perm: 'iot.scada_view.update' } },
        // IoT platform (smartmom/iot)
        { path: 'iot', component: P('IotOverview'), meta: { perm: 'iot.thing_device.read' } },
        { path: 'iot/products', component: P('IotProducts'), meta: { perm: 'iot.thing_product.read' } },
        { path: 'iot/products/:id', component: P('IotProducts'), meta: { perm: 'iot.thing_product.read' } },
        { path: 'iot/devices', component: P('IotDevices'), meta: { perm: 'iot.thing_device.read' } },
        { path: 'iot/devices/:id', component: P('IotDevices'), meta: { perm: 'iot.thing_device.read' } },
        { path: 'iot/commands', component: P('IotCommands'), meta: { perm: 'iot.thing_cmd.read' } },
        { path: 'iot/ota', component: P('IotOta'), meta: { perm: 'iot.thing_ota.read' } },
        { path: 'iot/linkage', component: P('IotLinkage'), meta: { perm: 'phm.eval_rule.read' } },
        { path: 'iot/video', component: P('IotVideo'), meta: { perm: 'iot.thing_video.read' } },
        { path: 'iot/access', component: P('IotAccess'), meta: { perm: 'iot.thing_device.read' } },
        { path: 'iot/external', component: P('IotExternal'), meta: { perm: 'iot.iot_platform.read' } },
        { path: ':rest(.*)*', name: 'nowhere', component: P('NotFound') },
      ],
    },
  ],
});

router.beforeEach(async (to) => {
  if (to.meta.public) return true;
  if (!session.user && !(await loadSession())) return '/login?next=' + encodeURIComponent(to.fullPath);
  if (to.name === 'nowhere') return true;
  // Route guard: meta.perm first, otherwise infer page permission from the path (/e/<entity> → entity read). No permission → 403 page (no redirect to login).
  const perm = (to.meta.perm as string) || pagePerm(to.path);
  if (!can(perm)) return { path: '/forbidden', query: { from: to.fullPath, perm } };
  // M3: on a blank install with the Setup Wizard unfinished, authorized users go to the wizard first (implementation pages remain accessible)
  const st = await loadImplState();
  if (st.pending && st.can_setup && !to.path.startsWith('/impl')) return '/impl/setup';
  return true;
});
