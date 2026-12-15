<template>
  <div class="page" data-test="pu-workbench">
    <HmPageHead :title="$t('puWb.title')" :sub="$t('puWb.sub')">
      <el-button :loading="busy === 'jobs'" @click="runJobs">{{ $t('puWb.runJobs') }}</el-button>
      <el-button :loading="busy === 'cards'" @click="genCards">{{ $t('puWb.genCards') }}</el-button>
      <el-button v-if="REPORT_TABS.includes(tab)" @click="exportCsv">{{ $t('puWb.export') }}</el-button>
      <el-button v-if="REPORT_TABS.includes(tab)" @click="pushReport">{{ $t('puWb.push') }}</el-button>
    </HmPageHead>
    <el-tabs v-model="tab" @tab-change="load">
      <el-tab-pane v-for="t in TABS" :key="t" :label="$t(`puWb.tab_${t}`)" :name="t" />
    </el-tabs>

    <template v-if="tab === 'overview'">
      <div class="kpis">
        <HmKpi :label="$t('puWb.kTodo')" :value="ov.kpi?.todo ?? 0" to="/approvals" />
        <HmKpi :label="$t('puWb.kSuppliers')" :value="ov.kpi?.suppliers ?? 0" to="/e/supplier" />
        <HmKpi :label="$t('puWb.kFrozen')" :value="ov.kpi?.frozen ?? 0" to="/e/pu_freeze" />
        <HmKpi :label="$t('puWb.kCert')" :value="ov.kpi?.cert_warn ?? 0" to="/e/pu_cert" />
        <HmKpi :label="$t('puWb.kScar')" :value="ov.kpi?.scar_open ?? 0" to="/e/scar" />
        <HmKpi :label="$t('puWb.kBlack')" :value="ov.kpi?.black ?? 0" to="/e/pu_blacklist" />
      </div>
      <div class="flow" data-test="pu-flow">
        <div v-for="st in STAGES" :key="st" class="col">
          <div class="col-head">{{ $t(`puWb.stage_${st}`) }}</div>
          <button v-for="n in (ov.flow || []).filter((x: any) => x.stage === st)" :key="n.key" type="button" class="node" :data-test="'pu-node-' + n.key" @click="router.push(n.link)">
            <span>{{ n.label }}</span><b>{{ n.n }}</b>
          </button>
        </div>
      </div>
      <div class="grid2">
        <HmCard :title="$t('puWb.certDue')" flush>
          <HmEmpty v-if="!ov.certs?.length" :title="$t('puWb.none')" />
          <table v-else class="hm-table dense"><thead><tr><th>{{ $t('puWb.supplier') }}</th><th>{{ $t('puWb.certType') }}</th><th>{{ $t('puWb.certNo') }}</th>
            <th>{{ $t('puWb.validTo') }}</th><th class="num">{{ $t('puWb.daysLeft') }}</th></tr></thead>
            <tbody><tr v-for="c in ov.certs" :key="c.id"><td>{{ c.supplier__label }}</td><td>{{ c.ctype__label }}</td>
              <td><a class="lnk" :href="'/e/pu_cert?id=' + c.id" @click.prevent="router.push('/e/pu_cert?id=' + c.id)">{{ c.cert_no }}</a></td><td>{{ c.valid_to }}</td>
              <td class="num"><HmTag :tone="(c.days_left ?? 0) < 0 ? 'bad' : 'warn'">{{ c.days_left }}</HmTag></td></tr></tbody></table>
        </HmCard>
        <HmCard :title="$t('puWb.freezes')" flush>
          <HmEmpty v-if="!ov.freezes?.length" :title="$t('puWb.none')" />
          <table v-else class="hm-table dense"><thead><tr><th>{{ $t('puWb.code') }}</th><th>{{ $t('puWb.supplier') }}</th><th>{{ $t('puWb.scope') }}</th><th>{{ $t('puWb.status') }}</th></tr></thead>
            <tbody><tr v-for="f in ov.freezes" :key="f.id"><td><a class="lnk" :href="'/e/pu_freeze?id=' + f.id" @click.prevent="router.push('/e/pu_freeze?id=' + f.id)">{{ f.code }}</a></td>
              <td>{{ f.supplier__label }}</td><td>{{ FSCOPE[f.scope] || f.scope }}</td><td><HmTag :tone="f.status === 'frozen' ? 'bad' : 'warn'">{{ FST[f.status] || f.status }}</HmTag></td></tr></tbody></table>
        </HmCard>
      </div>
    </template>

    <template v-else-if="REPORT_TABS.includes(tab)">
      <div class="bar">
        <el-select v-if="tab === 'spend'" v-model="dim" size="small" style="width: 150px" @change="load">
          <el-option v-for="d in DIMS" :key="d" :value="d" :label="$t(`puWb.dim_${d}`)" />
        </el-select>
        <el-select v-if="['spend', 'variance', 'delivery'].includes(tab)" v-model="days" size="small" style="width: 120px" @change="load">
          <el-option v-for="d in [30, 90, 180, 365]" :key="d" :value="d" :label="$t('puWb.lastDays0', [d])" />
        </el-select>
        <el-select v-if="tab === 'trend'" v-model="months" size="small" style="width: 120px" @change="load">
          <el-option v-for="m in [3, 6, 12]" :key="m" :value="m" :label="$t('puWb.lastMonths0', [m])" />
        </el-select>
        <el-checkbox v-if="tab === 'tracking'" v-model="openOnly" @change="load">{{ $t('puWb.openOnly') }}</el-checkbox>
        <el-radio-group v-model="sub" size="small">
          <el-radio-button v-for="f in FILTERS[tab]" :key="f" :value="f">{{ $t(`puWb.f_${f}`) }}</el-radio-button>
        </el-radio-group>
        <el-button v-if="tab === 'compliance'" size="small" :loading="busy === 'remind'" @click="remindAll">{{ $t('puWb.remindAll') }}</el-button>
        <span class="muted small">{{ $t('puWb.rows0', [shown.length]) }}</span>
      </div>
      <HmEmpty v-if="!shown.length" :title="$t('puWb.none')" />
      <div v-else class="tbl"><table class="hm-table dense" :data-test="'pu-' + tab">
        <thead><tr><th v-for="c in COLS[tab]" :key="c.k" :class="{ num: c.t && c.t !== 'tag' && c.t !== 'text' }">{{ c.l }}</th><th v-if="tab === 'compliance'" /></tr></thead>
        <tbody><tr v-for="(r, i) in shown" :key="i">
          <td v-for="c in COLS[tab]" :key="c.k" :class="{ num: c.t && c.t !== 'tag' && c.t !== 'text', bad: c.bad && c.bad(r) }">
            <HmTag v-if="c.t === 'tag' && cell(r, c) !== '—'" :tone="c.tone ? c.tone(r) : 'info'">{{ cell(r, c) }}</HmTag>
            <a v-else-if="c.link" class="lnk" :href="c.link(r)" @click.prevent="router.push(c.link(r))">{{ cell(r, c) }}</a>
            <template v-else>{{ cell(r, c) }}</template>
          </td>
          <td v-if="tab === 'compliance'"><el-button link size="small" type="primary" @click="evidence(r)">{{ $t('puWb.evidence') }}</el-button></td>
        </tr></tbody></table></div>
    </template>

    <template v-else-if="tab === 'reports'">
      <p class="muted small">{{ $t('puWb.reportsHint') }} <el-button link type="primary" @click="router.push('/impl/reports')">{{ $t('puWb.customReport') }}</el-button>
        <el-button link type="primary" @click="router.push('/e/pu_report_sub')">{{ $t('puWb.subs') }}</el-button></p>
      <table class="hm-table dense" data-test="pu-reports"><thead><tr><th>{{ $t('puWb.rName') }}</th><th>{{ $t('puWb.rTheme') }}</th><th>{{ $t('puWb.rType') }}</th>
        <th>{{ $t('puWb.rSource') }}</th><th>{{ $t('puWb.rLast') }}</th><th class="num">{{ $t('puWb.rMs') }}</th><th class="num">{{ $t('puWb.rRows') }}</th>
        <th class="num">{{ $t('puWb.rSubs') }}</th><th>{{ $t('puWb.rChannels') }}</th><th /></tr></thead>
        <tbody><tr v-for="r in rows" :key="r.key"><td>{{ r.name }}</td><td>{{ r.theme }}</td><td>{{ $t(`puWb.rt_${r.type}`) }}</td><td class="hm-mono small">{{ r.source }}</td>
          <td class="small">{{ r.last_run || '—' }}</td><td class="num">{{ r.ms ?? '—' }}</td><td class="num">{{ r.rows ?? '—' }}</td><td class="num">{{ r.subs }}</td>
          <td class="small">{{ r.channels || '' }}</td>
          <td><el-button v-if="!r.custom" link size="small" type="primary" @click="tab = r.key; load()">{{ $t('puWb.open') }}</el-button>
            <el-button v-else link size="small" type="primary" @click="router.push('/impl/reports')">{{ $t('puWb.design') }}</el-button></td></tr></tbody></table>
    </template>

    <template v-else-if="tab === 'terms'">
      <p class="muted small">{{ $t('puWb.termsHint') }}</p>
      <div class="bar"><el-radio-group v-model="sub" size="small"><el-radio-button v-for="f in ['all', 'pay', 'delivery']" :key="f" :value="f">{{ $t(`puWb.f_${f}`) }}</el-radio-button></el-radio-group>
        <el-button size="small" @click="exportCsv">{{ $t('puWb.export') }}</el-button></div>
      <table class="hm-table dense" data-test="pu-terms"><thead><tr><th v-for="c in COLS.terms" :key="c.k">{{ c.l }}</th></tr></thead>
        <tbody><tr v-for="(r, i) in shown" :key="i"><td v-for="c in COLS.terms" :key="c.k">{{ cell(r, c) }}</td></tr></tbody></table>
    </template>

    <template v-else-if="tab === 'params'">
      <div class="grid">
        <HmCard v-for="g in groups" :key="g.key" :title="g.label">
          <div v-for="p in g.items" :key="p.key" class="param"><div class="lbl">{{ p.label }}
            <span class="small muted">{{ $t('puWb.pDefault0', [p.default]) }}<template v-if="p.updated_at"> · {{ p.updated_at }}</template></span></div>
            <div class="val"><el-switch v-if="p.type === 'switch'" v-model="vals[p.key]" active-value="1" inactive-value="0" @change="dirty = true" />
              <el-input v-else v-model="vals[p.key]" size="small" :placeholder="p.default" @input="dirty = true" /><span class="hm-mono small muted">{{ p.key }}</span></div></div>
        </HmCard>
        <HmCard :title="$t('puWb.priceTry')">
          <div class="try"><RefSelect v-model="tryQ.supplier" entity="supplier" :placeholder="$t('puWb.supplier')" />
            <RefSelect v-model="tryQ.material" entity="material" :placeholder="$t('puWb.material')" />
            <el-input-number v-model="tryQ.qty" :min="0" size="small" />
            <el-button size="small" type="primary" :disabled="!tryQ.supplier || !tryQ.material" @click="tryPrice">{{ $t('puWb.tryIt') }}</el-button></div>
          <p v-if="tried" class="small">{{ $t('puWb.priceResult0', [tried.price, tried.tax_rate ?? '—', tried.source]) }}</p>
          <p v-if="tried && Object.keys(tried.frozen || {}).length" class="small bad">{{ $t('puWb.frozenSteps0', [Object.values(tried.frozen).join(', ')]) }}</p>
        </HmCard>
      </div>
      <div class="bar"><el-button type="primary" :disabled="!dirty" @click="saveParams">{{ $t('common.save') }}</el-button>
        <el-button link type="primary" @click="router.push('/e/pu_tolerance')">{{ $t('puWb.tolerance') }}</el-button>
        <el-button link type="primary" @click="router.push('/e/pu_kpi')">{{ $t('puWb.kpis') }}</el-button>
        <el-button link type="primary" @click="router.push('/e/pu_eval_tpl')">{{ $t('puWb.evalTpl') }}</el-button>
        <el-button link type="primary" @click="router.push('/config/code-rules')">{{ $t('puWb.codeRules') }}</el-button>
        <el-button link type="primary" @click="router.push('/config/dicts')">{{ $t('puWb.dicts') }}</el-button></div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// Purchasing workbench: overview (supplier lifecycle flow + dashboard KPIs), compliance board, spend / price variance / delivery performance /
// price trend analyses, order tracking, reconciliation and invoicing status, report center (catalog + subscriptions), payment and delivery terms, parameters and price check.
import { ElMessage } from 'element-plus';
import { computed, reactive, ref, onMounted } from 'vue';
import { useRouter, useRoute } from 'vue-router';
import { get, post, put, session, tok } from '../api';
import RefSelect from '../components/RefSelect.vue';

const router = useRouter(), route = useRoute();
const TABS = ['overview', 'compliance', 'spend', 'variance', 'delivery', 'trend', 'tracking', 'recon', 'reports', 'terms', 'params'];
const REPORT_TABS = ['compliance', 'spend', 'variance', 'delivery', 'trend', 'tracking', 'recon'];
const STAGES = ['admit', 'coop', 'settle', 'perf', 'exit'];
const DIMS = ['supplier', 'category', 'org', 'month'];
const tab = ref(String(route.query.tab || 'overview')), busy = ref(''), sub = ref('all');
const ov = ref<any>({}), rows = ref<any[]>([]), labels = ref<string[]>([]), params = ref<any[]>([]), vals = reactive<Record<string, string>>({}), dirty = ref(false);
const dim = ref('supplier'), days = ref(365), months = ref(6), openOnly = ref(true);
const tryQ = reactive<any>({ supplier: null, material: null, qty: 1 }), tried = ref<any>(null);
const enumOf = (e: string, f: string) => (session.meta?.entities || []).find((x: any) => x.name === e)?.fields?.find((x: any) => x.name === f)?.enum || {};
const FSCOPE = enumOf('pu_freeze', 'scope'), FST = enumOf('pu_freeze', 'status'), GRADE = enumOf('supplier', 'strategy'), LIFE = enumOf('supplier', 'pu_stage');
const SFREEZE = enumOf('supplier', 'pu_freeze'), STST = enumOf('supplier_statement', 'status'), PAYST = enumOf('pu_pay_req', 'pay_status');
const num = (v: any) => (v === null || v === undefined || v === '' ? '—' : Number(v).toLocaleString(undefined, { maximumFractionDigits: 2 }));
const money = (v: any) => (v === null || v === undefined || v === '' ? '—' : Number(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
const pctv = (v: any) => (v === null || v === undefined || v === '' ? '—' : Number(v).toFixed(1) + '%');
const rt = (k: string) => $t(`puWb.rating_${k || 'none'}`);
const toneR = (k: string) => (k === 'warn' ? 'bad' : k === 'watch' ? 'warn' : 'ok');
type Col = { k: string; l: string; t?: string; f?: (r: any) => any; tone?: (r: any) => string; link?: (r: any) => string; bad?: (r: any) => boolean };
const c = (k: string, l: string, t = 'text', extra: Partial<Col> = {}): Col => ({ k, l: $t('puWb.' + l), t, ...extra });
const COLS = computed<Record<string, Col[]>>(() => ({
  compliance: [c('code', 'supCode'), c('name', 'supName'), c('category', 'category'), c('grade', 'grade', 'text', { f: (r) => GRADE[r.grade] || r.grade || '—' }),
    c('stage', 'lifecycle', 'text', { f: (r) => LIFE[r.stage] || r.stage || '—' }), c('complete_pct', 'completePct', 'pct'), c('need', 'need', 'num'), c('filed', 'filed', 'num'),
    c('missing', 'missing', 'text', { f: (r) => (r.missing || []).join(', ') || '—', bad: (r) => (r.missing || []).length > 0 }), c('nearest', 'nearest'), c('nearest_date', 'nearestDate'),
    c('nearest_left', 'daysLeft', 'num'), c('soon', 'soon30', 'num'), c('expired', 'expired', 'num', { bad: (r) => r.expired > 0 }), c('pending', 'pending', 'num'), c('failed', 'failed', 'num'),
    c('promise', 'promise', 'tag', { f: (r) => $t(`puWb.prom_${r.promise}`), tone: (r) => (r.promise === 'signed' ? 'ok' : r.promise === 'expiring' ? 'warn' : 'bad') }),
    c('audit_score', 'auditScore', 'num'), c('gap', 'gap', 'tag', { f: (r) => String(r.gap), tone: (r) => (r.gap >= 30 ? 'bad' : r.gap > 0 ? 'warn' : 'ok') }),
    c('block', 'block', 'text', { f: (r) => (r.block || []).join(', ') || '—' }), c('freeze', 'freeze', 'text', { f: (r) => SFREEZE[r.freeze] || r.freeze }), c('risk', 'risk', 'num'),
    c('spend_12m', 'spend12m', 'money'), c('advice', 'advice')],
  spend: [c('rank', 'rank', 'num'), c('label', 'dimValue'), c('spend', 'spend', 'money'), c('qty', 'qty', 'num'), c('orders', 'orders', 'num'), c('lines', 'lines', 'num'),
    c('avg_order', 'avgOrder', 'money'), c('share', 'share', 'pct'), c('cum_share', 'cumShare', 'pct'), c('prev', 'prevSpend', 'money'), c('mom', 'mom', 'pct'), c('yoy', 'yoy', 'pct'),
    c('rating', 'rating', 'tag', { f: (r) => rt(r.rating), tone: (r) => toneR(r.rating) }), c('top_material', 'topMaterial'), c('top_share', 'topShare', 'pct'), c('suppliers', 'suppliers', 'num')],
  variance: [c('rank', 'rank', 'num'), c('code', 'matCode'), c('name', 'matName'), c('category', 'category'), c('unit', 'unit'), c('std', 'stdPrice', 'money'), c('actual', 'actualAvg', 'money'),
    c('prev', 'prevAvg', 'money'), c('unit_var', 'unitVar', 'money'), c('var_pct', 'varPct', 'pct'), c('qty', 'qty', 'num'), c('amount', 'amount', 'money'),
    c('var_amt', 'varAmt', 'money', { bad: (r) => (r.var_amt || 0) > 0 }), c('adverse_share', 'adverseShare', 'pct'),
    c('direction', 'direction', 'tag', { f: (r) => $t(`puWb.dir_${r.direction || 'flat'}`), tone: (r) => (r.direction === 'adverse' ? 'bad' : r.direction === 'favorable' ? 'ok' : 'info') }),
    c('mom', 'mom', 'pct'), c('yoy', 'yoy', 'pct'), c('rating', 'rating', 'tag', { f: (r) => rt(r.rating), tone: (r) => toneR(r.rating) }), c('main_supplier', 'mainSupplier'), c('buyer', 'buyer')],
  delivery: [c('code', 'supCode'), c('name', 'supName'), c('batches', 'batches', 'num'), c('receipts', 'receipts', 'num'), c('ontime', 'ontime', 'num'), c('late', 'late', 'num'),
    c('early', 'early', 'num'), c('otd', 'otd', 'pct'), c('avg_delay', 'avgDelay', 'num'), c('max_delay', 'maxDelay', 'num'), c('freight', 'freight', 'num'), c('ok', 'okBatches', 'num'),
    c('ng', 'ngBatches', 'num', { bad: (r) => r.ng > 0 }), c('pass_rate', 'passRate', 'pct'), c('ng_qty', 'ngQty', 'num'), c('returns', 'returns', 'num'), c('amount', 'amount', 'money'),
    c('orders', 'orders', 'num'), c('contracts', 'contracts', 'num'), c('score', 'score', 'num'), c('prev_score', 'prevScore', 'num'),
    c('rating', 'rating', 'tag', { f: (r) => rt(r.rating), tone: (r) => toneR(r.rating) })],
  trend: [c('code', 'matCode'), c('name', 'matName'), c('main_supplier', 'mainSupplier'),
    ...labels.value.map((lb, i) => ({ k: 's' + i, l: lb, t: 'money', f: (r: any) => r.series[i] })),
    c('current', 'current', 'money'), c('avg', 'avg6', 'money'), c('max', 'max', 'money'), c('min', 'min', 'money'), c('amplitude', 'amplitude', 'pct'), c('volatility', 'volatility', 'pct'),
    c('mom', 'mom', 'pct'), c('cum', 'cum', 'pct'), c('shape', 'shape', 'tag', { f: (r) => $t(`puWb.shape_${r.shape}`), tone: (r) => (r.shape === 'up' || r.shape === 'volatile' ? 'warn' : 'info') }),
    c('market', 'market', 'money'), c('deviation', 'deviation', 'pct'), c('next_ref', 'nextRef', 'money'), c('alert', 'alert', 'tag', { f: (r) => rt(r.alert), tone: (r) => toneR(r.alert) })],
  tracking: [c('po', 'po', 'text', { link: (r) => '/purchase/orders?id=' + r.po_id }), c('seq', 'seq', 'num'), c('order_date', 'orderDate'),
    c('stage', 'stage', 'tag', { f: (r) => $t(`puWb.ts_${r.stage}`), tone: (r) => (r.stage === 'invoiced' ? 'ok' : r.late ? 'bad' : 'info') }), c('sup_name', 'supName'), c('mat_code', 'matCode'),
    c('mat_name', 'matName'), c('unit', 'unit'), c('qty', 'qty', 'num'), c('shipped', 'shipped', 'num'), c('transit', 'transit', 'num'), c('received', 'received', 'num'), c('stocked', 'stocked', 'num'),
    c('invoiced', 'invoicedQty', 'num'), c('open', 'openQty', 'num'), c('recv_pct', 'recvPct', 'pct'), c('inv_pct', 'invPct', 'pct'), c('progress', 'progress', 'pct'), c('due', 'due'), c('eta', 'eta'),
    c('late_days', 'lateDays', 'num', { bad: (r) => r.late }), c('asns', 'asns'), c('receipts', 'receiptNos'), c('invoices', 'invoiceNos'), c('last_event', 'lastEvent'),
    c('amount', 'lineAmount', 'money'), c('buyer', 'buyer')],
  recon: [c('po', 'po', 'text', { link: (r) => '/purchase/orders?id=' + r.po_id }), c('sup_code', 'supCode'), c('sup_name', 'supName'), c('received', 'receivedAmt', 'money'),
    c('statements', 'statements'), c('st_status', 'stStatus', 'text', { f: (r) => STST[r.st_status] || r.st_status || '—' }), c('invoices', 'invoiceNos'), c('inv_amount', 'invAmount', 'money'),
    c('inv_date', 'invDate'), c('inv_status', 'invStatus', 'text', { f: (r) => (r.inv_status ? $t(`puWb.is_${r.inv_status}`) : '—') }), c('pay_reqs', 'payReqs'),
    c('pay_status', 'payStatus', 'text', { f: (r) => PAYST[r.pay_status] || r.pay_status || '—' }), c('due', 'due'), c('paid', 'paid', 'money'), c('unpaid', 'unpaid', 'money', { bad: (r) => r.unpaid > 0.005 }),
    c('diff', 'diff', 'text', { f: (r) => (r.diff || []).map((d: string) => $t(`puWb.diff_${d}`)).join(', ') || '—', bad: (r) => (r.diff || []).length > 0 })],
  terms: [c('code', 'termCode'), c('kind', 'termKind', 'text', { f: (r) => $t(`puWb.f_${r.kind}`) }), c('name', 'termName'), c('days', 'termDays', 'num'), c('installments', 'installments'),
    c('cash_disc', 'cashDisc'), c('risk_point', 'riskPoint'), c('cost_rule', 'costRule'), c('status', 'status'), c('version', 'version', 'num'), c('eff', 'eff'), c('source', 'source')],
}));
const FILTERS: Record<string, string[]> = {
  compliance: ['all', 'd30', 'expired', 'missing', 'verify', 'promise'], spend: ['all', 'attention'], variance: ['all', 'adverse', 'favorable', 'warn'],
  delivery: ['all', 'ok', 'improve', 'late', 'ng'], trend: ['all', 'up', 'down', 'volatile', 'deviate'], tracking: ['all', 'notfull', 'overdue', 'toinvoice'],
  recon: ['all', 'toinvoice', 'diff', 'unpaid'],
};
const PRED: Record<string, (r: any) => boolean> = {
  d30: (r) => r.soon > 0, expired: (r) => r.expired > 0, missing: (r) => (r.missing || []).length > 0, verify: (r) => r.pending + r.failed > 0, promise: (r) => r.promise !== 'signed',
  attention: (r) => r.rating !== 'ok', adverse: (r) => r.direction === 'adverse', favorable: (r) => r.direction === 'favorable', warn: (r) => r.rating === 'warn',
  ok: (r) => r.rating === 'ok', improve: (r) => r.rating && r.rating !== 'ok', late: (r) => r.late > 0, ng: (r) => r.ng > 0, up: (r) => (r.mom || 0) > 0, down: (r) => (r.mom || 0) < 0,
  volatile: (r) => r.volatility >= 8, deviate: (r) => Math.abs(r.deviation || 0) >= 5, notfull: (r) => r.received < r.qty, overdue: (r) => r.late, toinvoice: (r) => (tab.value === 'recon' ? (r.diff || []).includes('uninvoiced') : r.stage === 'to_invoice'),
  diff: (r) => (r.diff || []).length > 0, unpaid: (r) => r.unpaid > 0.005, pay: (r) => r.kind === 'pay', delivery: (r) => r.kind === 'delivery',
};
const shown = computed(() => (sub.value === 'all' || !PRED[sub.value] ? rows.value : rows.value.filter(PRED[sub.value])));
function cell(r: any, col: Col) {
  const v = col.f ? col.f(r) : r[col.k];
  if (col.t === 'num') return num(v);
  if (col.t === 'money') return money(v);
  if (col.t === 'pct') return pctv(v);
  return v === null || v === undefined || v === '' ? '—' : v;
}
const groups = computed(() => { const out: any[] = []; for (const p of params.value) { let g = out.find((x) => x.key === p.group); if (!g) out.push((g = { key: p.group, label: p.group_label, items: [] })); g.items.push(p); } return out; });

async function load() {
  router.replace({ query: { ...route.query, tab: tab.value } });
  const t = tab.value;
  if (!(FILTERS[t] || ['all', 'pay', 'delivery']).includes(sub.value)) sub.value = 'all';
  if (t === 'overview') ov.value = await get('/api/pu/overview');
  else if (t === 'compliance') rows.value = await get('/api/pu/compliance');
  else if (t === 'spend') rows.value = await get(`/api/pu/spend?dim=${dim.value}&days=${days.value}`);
  else if (t === 'variance') rows.value = await get(`/api/pu/variance?days=${days.value}`);
  else if (t === 'delivery') rows.value = await get(`/api/pu/delivery?days=${days.value}`);
  else if (t === 'trend') { const r = await get(`/api/pu/trend?months=${months.value}`); labels.value = r.labels; rows.value = r.rows; }
  else if (t === 'tracking') rows.value = await get(`/api/pu/tracking?open_only=${openOnly.value}`);
  else if (t === 'recon') rows.value = await get('/api/pu/recon');
  else if (t === 'reports') rows.value = await get('/api/pu/reports');
  else if (t === 'terms') rows.value = await get('/api/pu/terms');
  else if (t === 'params') { params.value = await get('/api/pu/params'); for (const p of params.value) vals[p.key] = p.value; dirty.value = false; }
}
function exportCsv() {
  const cols = COLS.value[tab.value] || [];
  const esc = (s: any) => '"' + String(s ?? '').replace(/"/g, '""') + '"';
  const lines = [cols.map((x) => esc(x.l)).join(','), ...shown.value.map((r) => cols.map((x) => esc(cell(r, x))).join(','))];
  const blob = new Blob(['﻿' + lines.join('\n')], { type: 'text/csv;charset=utf-8' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob); a.download = `purchase-${tab.value}.csv`; a.click(); URL.revokeObjectURL(a.href);
}
async function pushReport() { ElMessage.success((await post(`/api/pu/reports/${tab.value}/push`, {})).msg); }
async function remindAll() { busy.value = 'remind'; try { ElMessage.success((await post('/api/pu/compliance/remind', {})).msg); await load(); } finally { busy.value = ''; } }
function evidence(r: any) { window.open(`/api/pu/compliance/evidence/${r.supplier}?token=${tok()}`, '_blank'); }
async function runJobs() { busy.value = 'jobs'; try { ElMessage.success((await post('/api/pu/jobs/run', {})).msg); await load(); } finally { busy.value = ''; } }
async function genCards() { busy.value = 'cards'; try { ElMessage.success((await post('/api/pu/scorecards', {})).msg); } finally { busy.value = ''; } }
async function tryPrice() { tried.value = await get(`/api/pu/price?supplier=${tryQ.supplier}&material=${tryQ.material}&qty=${tryQ.qty || 0}`); }
async function saveParams() {
  const body: Record<string, string> = {};
  for (const p of params.value) if (vals[p.key] !== p.value) body[p.key] = vals[p.key];
  ElMessage.success((await put('/api/pu/params', body)).msg); await load();
}
onMounted(load);
</script>

<style scoped>
.kpis { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: var(--hm-gap); margin-bottom: 10px; } @media (max-width: 1100px) { .kpis { grid-template-columns: repeat(3, 1fr); } }
.flow { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; margin-bottom: var(--hm-gap); } @media (max-width: 1000px) { .flow { grid-template-columns: repeat(2, 1fr); } }
.col { background: var(--hm-surface-2, rgba(148, 163, 184, .08)); border-radius: 8px; padding: 8px; display: flex; flex-direction: column; gap: 6px; position: relative; }
.col:not(:last-child)::after { content: '→'; position: absolute; right: -10px; top: 8px; color: var(--hm-text-3); }
.col-head { font-weight: 600; font-size: 13px; margin-bottom: 2px; }
.node { display: flex; justify-content: space-between; align-items: center; border: 1px solid var(--hm-border); background: var(--hm-surface, #fff); border-radius: 6px; padding: 6px 8px; cursor: pointer; font-size: 12px; color: inherit; }
.node:hover { border-color: var(--hm-primary); } .node b { color: var(--hm-primary); }
.grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: var(--hm-gap); } @media (max-width: 1000px) { .grid2 { grid-template-columns: 1fr; } }
.bar { display: flex; gap: 10px; align-items: center; margin: 8px 0; flex-wrap: wrap; }
.tbl { overflow-x: auto; } .bad { color: #dc2626; }
.grid { display: grid; grid-template-columns: 1fr 1fr; gap: var(--hm-gap); } @media (max-width: 1000px) { .grid { grid-template-columns: 1fr; } }
.param { display: grid; grid-template-columns: 1fr 220px; gap: 10px; padding: 6px 0; border-bottom: 1px dashed var(--hm-border); } .param:last-child { border-bottom: 0; }
.lbl { font-size: 13px; display: flex; flex-direction: column; gap: 2px; } .val { display: flex; flex-direction: column; gap: 2px; }
.try { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
</style>
