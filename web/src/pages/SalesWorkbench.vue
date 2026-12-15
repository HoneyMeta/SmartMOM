<template>
  <div class="page" data-test="sales-workbench">
    <HmPageHead :title="$t('sdWb.title')" :sub="$t('sdWb.sub')">
      <el-button :loading="busy === 'ev'" @click="post2('/api/sd/evaluate', 'ev')">{{ $t('sdWb.evaluate') }}</el-button>
      <el-button :loading="busy === 'cr'" @click="post2('/api/sd/credit/recalc', 'cr')">{{ $t('sdWb.recalcCredit') }}</el-button>
      <el-button type="primary" :loading="busy === 'dn'" @click="post2('/api/sd/dunning/run', 'dn')">{{ $t('sdWb.runDunning') }}</el-button>
    </HmPageHead>
    <el-tabs v-model="tab" @tab-change="load">
      <el-tab-pane :label="$t('sdWb.tabOverview')" name="overview" />
      <el-tab-pane :label="$t('sdWb.tab360')" name="c360" />
      <el-tab-pane :label="$t('sdWb.tabCredit')" name="credit" />
      <el-tab-pane :label="$t('sdWb.tabTracking')" name="tracking" />
      <el-tab-pane :label="$t('sdWb.tabAnalysis')" name="analysis" />
      <el-tab-pane :label="$t('sdWb.tabPerf')" name="perf" />
      <el-tab-pane :label="$t('sdWb.tabFunnel')" name="funnel" />
      <el-tab-pane :label="$t('sdWb.tabAr')" name="ar" />
      <el-tab-pane :label="$t('sdWb.tabReserve')" name="reserve" />
      <el-tab-pane :label="$t('sdWb.tabPrice')" name="price" />
      <el-tab-pane :label="$t('sdWb.tabParams')" name="params" />
    </el-tabs>

    <template v-if="tab === 'overview'">
      <div class="kpis">
        <HmKpi :label="$t('sdWb.kCust')" :value="ov.kpi?.customers ?? 0" to="/e/sd_cust_profile" />
        <HmKpi :label="$t('sdWb.kHold')" :value="ov.kpi?.credit_hold ?? 0" to="/sales/orders" />
        <HmKpi :label="$t('sdWb.kCreditWarn')" :value="(ov.kpi?.credit_warn ?? 0) + ' / ' + (ov.kpi?.credit_frozen ?? 0)" to="/e/sd_credit" />
        <HmKpi :label="$t('sdWb.kInquiry')" :value="ov.kpi?.inquiry_open ?? 0" to="/e/sd_inquiry" />
        <HmKpi :label="$t('sdWb.kQuotes')" :value="ov.kpi?.quotes_sent ?? 0" to="/sales/quotes" />
        <HmKpi :label="$t('sdWb.kContracts')" :value="ov.kpi?.contracts ?? 0" to="/e/sd_contract" />
        <HmKpi :label="$t('sdWb.kReserves')" :value="ov.kpi?.reserves ?? 0" to="/e/sd_reserve" />
        <HmKpi :label="$t('sdWb.kPod')" :value="ov.kpi?.pod_pending ?? 0" to="/e/sd_pod" />
        <HmKpi :label="$t('sdWb.kChanges')" :value="ov.kpi?.changes ?? 0" to="/e/sd_order_change" />
        <HmKpi :label="$t('sdWb.kDunning')" :value="ov.kpi?.dunning_open ?? 0" to="/e/sd_dunning_log" />
        <HmKpi :label="$t('sdWb.kComplaint')" :value="ov.kpi?.complaint_overdue ?? 0" to="/iatf/complaints" />
        <HmKpi :label="$t('sdWb.kCert')" :value="ov.kpi?.cert_alert ?? 0" to="/e/sd_cust_cert" />
      </div>
      <div class="chips">
        <span class="muted small">{{ $t('sdWb.stage') }}:</span><HmTag v-for="(n, k) in ov.kpi?.stage || {}" :key="k">{{ STAGE[k] || k }} {{ n }}</HmTag>
        <span class="muted small sep">{{ $t('sdWb.grade') }}:</span><HmTag v-for="(n, k) in ov.kpi?.grade || {}" :key="k" :tone="k === 'A' ? 'ok' : k === 'D' ? 'warn' : undefined">{{ k }} {{ n }}</HmTag>
      </div>
      <div class="grid">
        <HmCard :title="$t('sdWb.topCustomers')" flush>
          <table class="hm-table dense"><thead><tr><th>{{ $t('sdWb.customer') }}</th><th>{{ $t('sdWb.grade') }}</th><th>{{ $t('sdWb.stage') }}</th><th class="num">{{ $t('sdWb.revenue12') }}</th>
            <th class="num">{{ $t('sdWb.overdue') }}</th><th class="num">{{ $t('sdWb.ontime') }}</th></tr></thead>
            <tbody><tr v-for="p in ov.top || []" :key="p.id"><td><a class="lnk" href="#" @click.prevent="open360(p.customer)">{{ p.customer__label }}</a></td><td>{{ p.grade }}</td>
              <td><HmTag>{{ STAGE[p.stage] || p.stage }}</HmTag></td><td class="num">{{ money(p.revenue_12m) }}</td><td class="num" :class="{ bad: p.overdue_amt > 0 }">{{ money(p.overdue_amt) }}</td>
              <td class="num">{{ pct(p.ontime_pct) }}</td></tr></tbody></table>
        </HmCard>
        <HmCard :title="$t('sdWb.dueWarn')" flush>
          <HmEmpty v-if="!ov.due?.length" :title="$t('sdWb.noDue')" />
          <table v-else class="hm-table dense"><thead><tr><th>{{ $t('sdWb.so') }}</th><th>{{ $t('sdWb.material') }}</th><th>{{ $t('sdWb.due') }}</th><th class="num">{{ $t('sdWb.left') }}</th>
            <th class="num">{{ $t('sdWb.have') }}</th></tr></thead>
            <tbody><tr v-for="(d, i) in ov.due" :key="i"><td>{{ d.code }} #{{ d.seq }}</td><td>{{ d.material_label }}</td><td :class="{ bad: d.late }">{{ d.due }}</td><td class="num">{{ num(d.left) }}</td>
              <td class="num">{{ num(d.have) }}</td></tr></tbody></table>
        </HmCard>
      </div>
    </template>

    <template v-else-if="tab === 'c360'">
      <div class="bar"><div style="width: 320px"><RefSelect v-model="cust" entity="customer" /></div><el-button type="primary" :disabled="!cust" @click="load">{{ $t('sdWb.show') }}</el-button></div>
      <HmEmpty v-if="!c360.customer" :title="$t('sdWb.pickCustomer')" />
      <template v-else>
        <div class="kpis">
          <HmKpi :label="$t('sdWb.grade') + ' / ' + $t('sdWb.stage')" :value="(c360.profile?.grade || '—') + ' / ' + (STAGE[c360.profile?.stage] || '—')" />
          <HmKpi :label="$t('sdWb.revenue12')" :value="money(c360.profile?.revenue_12m)" />
          <HmKpi :label="$t('sdWb.limit')" :value="money(c360.credit?.limit)" />
          <HmKpi :label="$t('sdWb.exposure')" :value="money(c360.credit?.exposure)" />
          <HmKpi :label="$t('sdWb.available')" :value="money(c360.credit?.available)" />
          <HmKpi :label="$t('sdWb.overdue')" :value="money(c360.credit?.overdue_amt) + (c360.credit?.overdue_days ? ' · ' + c360.credit.overdue_days + 'd' : '')" />
        </div>
        <p v-if="c360.blacklist" class="bad">{{ $t('sdWb.onBlacklist0', [c360.blacklist.code, c360.blacklist.reason || '']) }}</p>
        <div class="grid">
          <HmCard v-for="sec in SECTIONS" :key="sec.key" :title="sec.label" flush>
            <HmEmpty v-if="!(c360[sec.key] || []).length" :title="$t('sdWb.none')" />
            <table v-else class="hm-table dense"><tbody><tr v-for="r in c360[sec.key]" :key="r.id">
              <td><a class="lnk" href="#" @click.prevent="router.push(sec.to + '?id=' + r.id)">{{ r.code || r.name || r.cert_no || ('#' + r.id) }}</a></td>
              <td class="small">{{ sec.line(r) }}</td></tr></tbody></table>
          </HmCard>
        </div>
      </template>
    </template>

    <template v-else-if="tab === 'credit'">
      <table class="hm-table dense" data-test="sd-credit"><thead><tr><th>{{ $t('sdWb.customer') }}</th><th class="num">{{ $t('sdWb.limit') }}</th><th class="num">{{ $t('sdWb.receivable') }}</th>
        <th class="num">{{ $t('sdWb.openOrders') }}</th><th class="num">{{ $t('sdWb.exposure') }}</th><th class="num">{{ $t('sdWb.available') }}</th><th>{{ $t('sdWb.use') }}</th>
        <th class="num">{{ $t('sdWb.overdue') }}</th><th>{{ $t('sdWb.status') }}</th></tr></thead>
        <tbody><tr v-for="r in rows" :key="r.customer"><td><a class="lnk" href="#" @click.prevent="open360(r.customer)">{{ r.customer_label }}</a> <span class="muted small">{{ r.limit_src }}</span></td>
          <td class="num">{{ money(r.limit) }}</td><td class="num">{{ money(r.receivable) }}</td><td class="num">{{ money(r.open_orders) }}</td><td class="num">{{ money(r.exposure) }}</td>
          <td class="num">{{ money(r.available) }}</td><td><div class="meter"><i :style="{ width: Math.min(100, r.use_pct || 0) + '%' }" :class="{ hot: (r.use_pct || 0) > 90 }" /></div></td>
          <td class="num" :class="{ bad: r.overdue_amt > 0 }">{{ money(r.overdue_amt) }}<span v-if="r.overdue_days" class="muted small"> · {{ r.overdue_days }}d</span></td>
          <td><HmTag :tone="r.status === 'frozen' ? 'bad' : r.status === 'warn' ? 'warn' : 'ok'">{{ CST[r.status] || r.status }}</HmTag></td></tr></tbody></table>
    </template>

    <template v-else-if="tab === 'tracking'">
      <div class="bar"><div style="width: 280px"><RefSelect v-model="cust" entity="customer" /></div><el-checkbox v-model="openOnly" @change="load">{{ $t('sdWb.openOnly') }}</el-checkbox>
        <el-button @click="load">{{ $t('sdWb.show') }}</el-button></div>
      <table class="hm-table dense" data-test="sd-tracking"><thead><tr><th>{{ $t('sdWb.so') }}</th><th>{{ $t('sdWb.customer') }}</th><th>{{ $t('sdWb.material') }}</th><th class="num">{{ $t('sdWb.qty') }}</th>
        <th class="num">{{ $t('sdWb.reserved') }}</th><th>{{ $t('sdWb.wo') }}</th><th class="num">{{ $t('sdWb.shipped') }}</th><th>{{ $t('sdWb.pod') }}</th><th class="num">{{ $t('sdWb.invoiced') }}</th>
        <th>{{ $t('sdWb.due') }}</th><th>{{ $t('sdWb.stageNow') }}</th></tr></thead>
        <tbody><tr v-for="r in rows" :key="r.line"><td><a class="lnk" href="#" @click.prevent="router.push('/sales/orders?id=' + r.so)">{{ r.so_code }}</a> #{{ r.seq }}</td><td>{{ r.customer_label }}</td>
          <td>{{ r.material_label }}</td><td class="num">{{ num(r.qty) }}</td><td class="num">{{ num(r.reserved) }}</td><td class="small">{{ r.wo ? r.wo + ' · ' + (WOST[r.wo_status] || r.wo_status) : '—' }}</td>
          <td class="num">{{ num(r.shipped) }}</td><td class="small">{{ r.pods ? r.pods_signed + '/' + r.pods : '—' }}</td><td class="num">{{ money(r.invoiced) }}</td>
          <td :class="{ bad: r.late }">{{ r.due }}</td><td><HmTag :tone="STONE[r.stage]">{{ STG[r.stage] || r.stage }}</HmTag></td></tr></tbody></table>
    </template>

    <template v-else-if="tab === 'analysis'">
      <div class="bar"><el-radio-group v-model="dim" @change="load"><el-radio-button v-for="(l, k) in DIM" :key="k" :value="k">{{ l }}</el-radio-button></el-radio-group>
        <el-select v-model="days" style="width: 130px" @change="load"><el-option v-for="d in [90, 180, 365, 730]" :key="d" :value="d" :label="$t('sdWb.lastDays0', [d])" /></el-select></div>
      <table class="hm-table dense" data-test="sd-analysis"><thead><tr><th v-if="dim !== 'month'">#</th><th>{{ DIM[dim] }}</th><th class="num">{{ $t('sdWb.orders') }}</th><th class="num">{{ $t('sdWb.qty') }}</th>
        <th class="num">{{ $t('sdWb.amount') }}</th><th class="num">{{ $t('sdWb.total') }}</th><th>{{ $t('sdWb.share') }}</th><th v-if="dim !== 'month'">ABC</th>
        <th class="num">{{ $t('sdWb.ontime') }}</th><th class="num">{{ $t('sdWb.lateQty') }}</th></tr></thead>
        <tbody><tr v-for="r in rows" :key="String(r.key)"><td v-if="dim !== 'month'">{{ r.rank }}</td><td>{{ r.name }}</td><td class="num">{{ r.orders }}</td><td class="num">{{ num(r.qty) }}</td>
          <td class="num">{{ money(r.amount) }}</td><td class="num">{{ money(r.total) }}</td><td><div class="meter"><i :style="{ width: Math.min(100, r.share) + '%' }" /></div> <span class="small">{{ pct(r.share) }}</span></td>
          <td v-if="dim !== 'month'"><HmTag :tone="r.abc === 'A' ? 'ok' : undefined">{{ r.abc }}</HmTag></td>
          <td class="num" :class="{ bad: r.ontime_pct !== null && r.ontime_pct < 90 }">{{ pct(r.ontime_pct) }} <span class="muted small">{{ r.due_n ? r.ontime_n + '/' + r.due_n : '' }}</span></td>
          <td class="num">{{ num(r.late_qty) }}</td></tr></tbody></table>
    </template>

    <template v-else-if="tab === 'perf'">
      <div class="bar"><el-radio-group v-model="by" @change="load"><el-radio-button v-for="(l, k) in BY" :key="k" :value="k">{{ l }}</el-radio-button></el-radio-group></div>
      <table class="hm-table dense"><thead><tr><th>{{ BY[by] }}</th><th class="num">{{ $t('sdWb.orders') }}</th><th class="num">{{ $t('sdWb.customers') }}</th><th class="num">{{ $t('sdWb.total') }}</th>
        <th class="num">{{ $t('sdWb.target') }}</th><th>{{ $t('sdWb.rate') }}</th></tr></thead>
        <tbody><tr v-for="r in rows" :key="String(r.key)"><td>{{ r.name }}</td><td class="num">{{ r.orders }}</td><td class="num">{{ r.customers }}</td><td class="num">{{ money(r.amount) }}</td>
          <td class="num">{{ money(r.target) }}</td><td><div v-if="r.rate !== null" class="meter"><i :style="{ width: Math.min(100, r.rate) + '%' }" /></div> <span class="small">{{ pct(r.rate) }}</span></td></tr></tbody></table>
    </template>

    <template v-else-if="tab === 'funnel'">
      <div class="kpis">
        <HmKpi :label="$t('sdWb.fInquiry')" :value="fn.inquiries ?? 0" to="/e/sd_inquiry" />
        <HmKpi :label="$t('sdWb.fQuotes')" :value="fn.quotes ?? 0" to="/sales/quotes" />
        <HmKpi :label="$t('sdWb.fVersions')" :value="fn.versions ?? 0" />
        <HmKpi :label="$t('sdWb.fOrders')" :value="fn.orders ?? 0" to="/sales/orders" />
        <HmKpi :label="$t('sdWb.fWin')" :value="pct(fn.win_rate)" />
      </div>
      <div class="grid">
        <HmCard :title="$t('sdWb.fQuoteStatus')"><HmTag v-for="(n, k) in fn.quote_status || {}" :key="k" class="mr">{{ QST[k] || k }} {{ n }}</HmTag></HmCard>
        <HmCard :title="$t('sdWb.fLost')"><HmEmpty v-if="!Object.keys(fn.lost_reasons || {}).length" :title="$t('sdWb.none')" />
          <div v-for="(n, k) in fn.lost_reasons || {}" :key="k" class="small">{{ k }} · {{ n }}</div></HmCard>
      </div>
    </template>

    <template v-else-if="tab === 'ar'">
      <p class="muted small">{{ $t('sdWb.arHint0', [arData.as_of || '']) }}</p>
      <table class="hm-table dense" data-test="sd-ar"><thead><tr><th>{{ $t('sdWb.customer') }}</th><th v-for="b in arData.buckets || []" :key="b.key" class="num">{{ b.label }}</th>
        <th class="num">{{ $t('sdWb.arTotal') }}</th><th class="num">{{ $t('sdWb.overdue') }}</th><th class="num">{{ $t('sdWb.received90') }}</th><th class="num">{{ $t('sdWb.collect') }}</th>
        <th class="num">DSO</th><th class="num">{{ $t('sdWb.dunning') }}</th></tr></thead>
        <tbody><tr v-for="r in arData.rows || []" :key="r.partner"><td><a class="lnk" href="#" @click.prevent="open360(r.partner)">{{ r.name }}</a></td>
          <td v-for="b in arData.buckets || []" :key="b.key" class="num" :class="{ bad: b.key !== 'current' && r[b.key] > 0 }">{{ money(r[b.key]) }}</td>
          <td class="num">{{ money(r.total) }}</td><td class="num" :class="{ bad: r.overdue > 0 }">{{ money(r.overdue) }}</td><td class="num">{{ money(r.received) }}</td>
          <td class="num">{{ pct(r.collect_pct) }}</td><td class="num">{{ num(r.dso) }}</td><td class="num">{{ r.dunning }}</td></tr></tbody></table>
    </template>

    <template v-else-if="tab === 'reserve'">
      <table class="hm-table dense"><thead><tr><th>{{ $t('sdWb.material') }}</th><th class="num">{{ $t('sdWb.onhand') }}</th><th class="num">{{ $t('sdWb.reserved') }}</th>
        <th class="num">{{ $t('sdWb.free') }}</th><th class="num">{{ $t('sdWb.orders') }}</th><th /></tr></thead>
        <tbody><tr v-for="r in rows" :key="r.material"><td>{{ r.material_label }}</td><td class="num">{{ num(r.onhand) }}</td><td class="num">{{ num(r.reserved) }}</td>
          <td class="num" :class="{ bad: r.free < 0 }">{{ num(r.free) }}</td><td class="num">{{ r.orders }}</td>
          <td><el-button link size="small" type="primary" @click="router.push('/e/sd_reserve?f_material=' + r.material)">{{ $t('sdWb.detail') }}</el-button></td></tr></tbody></table>
    </template>

    <template v-else-if="tab === 'price'">
      <HmCard :title="$t('sdWb.priceTitle')">
        <div class="form3">
          <label>{{ $t('sdWb.customer') }}<RefSelect v-model="pq.customer" entity="customer" /></label>
          <label>{{ $t('sdWb.material') }}<RefSelect v-model="pq.material" entity="material" /></label>
          <label>{{ $t('sdWb.qty') }}<el-input-number v-model="pq.qty" :min="0" style="width: 100%" /></label>
        </div>
        <el-button type="primary" :disabled="!pq.customer || !pq.material" class="mt" @click="calcPrice">{{ $t('sdWb.calc') }}</el-button>
        <div v-if="pr" class="kpis mt">
          <HmKpi :label="$t('sdWb.price')" :value="num(pr.price)" />
          <HmKpi :label="$t('sdWb.minPrice')" :value="num(pr.min_price)" />
          <HmKpi :label="$t('sdWb.unitCost')" :value="num(pr.unit_cost)" />
          <HmKpi :label="$t('sdWb.margin')" :value="pct(pr.margin_pct)" />
        </div>
        <p v-if="pr" class="muted small">{{ pr.source }}<span v-if="pr.rules?.length"> · {{ pr.rules.join(', ') }}</span> · {{ pr.cost_src }}</p>
      </HmCard>
    </template>

    <template v-else-if="tab === 'params'">
      <div class="grid">
        <HmCard v-for="g in groups" :key="g.key" :title="g.label">
          <div v-for="p in g.items" :key="p.key" class="param"><div class="lbl">{{ p.label }}</div>
            <div class="val"><el-input v-model="vals[p.key]" size="small" @input="dirty = true" /><span class="muted small">{{ p.key }} · {{ $t('sdWb.default0', [p.default]) }}</span></div></div>
        </HmCard>
      </div>
      <el-button type="primary" :disabled="!dirty" class="mt" @click="saveParams">{{ $t('sdWb.save') }}</el-button>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue';
import { ElMessage } from 'element-plus';
import { useRoute, useRouter } from 'vue-router';
import { get, post, put, session } from '../api';
import { $t } from '../i18n';
import RefSelect from '../components/RefSelect.vue';

const router = useRouter(), route = useRoute();
const tab = ref(String(route.query.tab || 'overview')), busy = ref('');
const ov = ref<any>({}), rows = ref<any[]>([]), c360 = ref<any>({}), fn = ref<any>({}), arData = ref<any>({}), pr = ref<any>(null);
const cust = ref<any>(route.query.customer ? Number(route.query.customer) : null), openOnly = ref(true), dim = ref('month'), days = ref(365), by = ref('rep');
const pq = reactive<any>({ customer: null, material: null, qty: 1 });
const params = ref<any[]>([]), vals = reactive<Record<string, string>>({}), dirty = ref(false);
const enumOf = (e: string, f: string) => (session.meta?.entities || []).find((x: any) => x.name === e)?.fields?.find((x: any) => x.name === f)?.enum || {};
const STAGE = enumOf('sd_cust_profile', 'stage'), CST = enumOf('sd_credit', 'status'), WOST = enumOf('work_order', 'status'), QST = enumOf('quotation', 'status');
const SOST = enumOf('sales_order', 'status'), CTST = enumOf('sd_contract', 'status'), DNST = enumOf('sd_dunning_log', 'status'), CMST = enumOf('complaint', 'status');
const STG: Record<string, string> = { credit_hold: $t('sdWb.sCreditHold'), to_make: $t('sdWb.sToMake'), making: $t('sdWb.sMaking'), to_stock: $t('sdWb.sToStock'), ready: $t('sdWb.sReady'),
  partial: $t('sdWb.sPartial'), to_sign: $t('sdWb.sToSign'), disputed: $t('sdWb.sDisputed'), to_invoice: $t('sdWb.sToInvoice'), invoiced: $t('sdWb.sInvoiced') };
const STONE: Record<string, string> = { credit_hold: 'bad', disputed: 'bad', to_stock: 'warn', to_make: 'warn', to_sign: 'warn', to_invoice: 'warn', invoiced: 'ok', ready: 'ok' };
const DIM: Record<string, string> = { month: $t('sdWb.dMonth'), customer: $t('sdWb.dCustomer'), product: $t('sdWb.dProduct'), rep: $t('sdWb.dRep'), region: $t('sdWb.dRegion'),
  channel: $t('sdWb.dChannel'), grade: $t('sdWb.dGrade') };
const BY: Record<string, string> = { rep: $t('sdWb.dRep'), team: $t('sdWb.dTeam'), region: $t('sdWb.dRegion'), channel: $t('sdWb.dChannel'), grade: $t('sdWb.dGrade') };
const num = (v: any) => (v === null || v === undefined || v === '' ? '—' : Number(v).toLocaleString(undefined, { maximumFractionDigits: 4 }));
const money = (v: any) => (v === null || v === undefined ? '—' : Number(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
const pct = (v: any) => (v === null || v === undefined ? '—' : Number(v).toFixed(1) + '%');
const SECTIONS = [
  { key: 'orders', label: $t('sdWb.secOrders'), to: '/sales/orders', line: (r: any) => `${r.order_date || ''} · ${SOST[r.status] || r.status} · ${money(r.total)}` },
  { key: 'quotes', label: $t('sdWb.secQuotes'), to: '/sales/quotes', line: (r: any) => `${r.quote_date || ''} · ${QST[r.status] || r.status} · ${money(r.total)}` },
  { key: 'inquiries', label: $t('sdWb.secInquiries'), to: '/e/sd_inquiry', line: (r: any) => `${r.inquiry_date || ''} · ${r.material__label || r.item_desc || ''}` },
  { key: 'contracts', label: $t('sdWb.secContracts'), to: '/e/sd_contract', line: (r: any) => `${CTST[r.status] || r.status} · ${money(r.amount)} · ${pct(r.exec_pct)}` },
  { key: 'addresses', label: $t('sdWb.secAddresses'), to: '/e/sd_address', line: (r: any) => `${r.name || ''} ${r.address || ''} ${r.contact || ''}` },
  { key: 'partners', label: $t('sdWb.secPartners'), to: '/e/sd_partner_fn', line: (r: any) => `${r.func__label || r.func} → ${r.partner__label || ''}` },
  { key: 'certs', label: $t('sdWb.secCerts'), to: '/e/sd_cust_cert', line: (r: any) => `${r.valid_to || ''} · ${r.status__label || r.status}` },
  { key: 'dunning', label: $t('sdWb.secDunning'), to: '/e/sd_dunning_log', line: (r: any) => `${r.days}d · ${money(r.amount)} · ${DNST[r.status] || r.status}` },
  { key: 'complaints', label: $t('sdWb.secComplaints'), to: '/iatf/complaints', line: (r: any) => `${r.severity || ''} · ${CMST[r.status] || r.status} · ${(r.description || '').slice(0, 30)}` },
];
const groups = computed(() => { const out: any[] = []; for (const p of params.value) { let g = out.find((x) => x.key === p.group); if (!g) out.push((g = { key: p.group, label: p.group_label, items: [] })); g.items.push(p); } return out; });

async function load() {
  router.replace({ query: { ...route.query, tab: tab.value, ...(cust.value ? { customer: String(cust.value) } : {}) } });
  const t = tab.value;
  if (t === 'overview') ov.value = await get('/api/sd/overview');
  else if (t === 'c360') c360.value = cust.value ? await get('/api/sd/customer/' + cust.value) : {};
  else if (t === 'credit') rows.value = await get('/api/sd/credit');
  else if (t === 'tracking') rows.value = await get('/api/sd/tracking?open_only=' + openOnly.value + (cust.value ? '&customer=' + cust.value : ''));
  else if (t === 'analysis') rows.value = await get(`/api/sd/analysis?dim=${dim.value}&days=${days.value}`);
  else if (t === 'perf') rows.value = await get('/api/sd/performance?by=' + by.value);
  else if (t === 'funnel') fn.value = await get('/api/sd/funnel');
  else if (t === 'ar') arData.value = await get('/api/sd/ar');
  else if (t === 'reserve') rows.value = await get('/api/sd/reserves');
  else if (t === 'params') { params.value = await get('/api/sd/params'); for (const p of params.value) vals[p.key] = p.value; dirty.value = false; }
}
function open360(id: number) { cust.value = id; tab.value = 'c360'; load(); }
async function post2(url: string, key: string) { busy.value = key; try { ElMessage.success((await post(url, {})).msg); await load(); } finally { busy.value = ''; } }
async function calcPrice() { pr.value = await get(`/api/sd/price?customer=${pq.customer}&material=${pq.material}&qty=${pq.qty || 0}`); }
async function saveParams() {
  const body: Record<string, string> = {};
  for (const p of params.value) if (vals[p.key] !== p.value) body[p.key] = vals[p.key];
  ElMessage.success((await put('/api/sd/params', body)).msg); await load();
}
onMounted(load);
</script>

<style scoped>
.kpis { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: var(--hm-gap); margin-bottom: 8px; } @media (max-width: 1100px) { .kpis { grid-template-columns: repeat(3, 1fr); } }
.chips { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin: 6px 0 12px; } .sep { margin-left: 16px; }
.grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--hm-gap); } .grid > * { overflow-x: auto; } @media (max-width: 1000px) { .grid { grid-template-columns: minmax(0, 1fr); } }
.bar { display: flex; gap: 12px; align-items: center; margin: 8px 0; flex-wrap: wrap; } .mt { margin-top: var(--hm-gap); } .mr { margin-right: 6px; } .bad { color: #dc2626; }
.meter { display: inline-block; width: 90px; height: 6px; border-radius: 3px; background: rgba(148, 163, 184, .25); vertical-align: middle; overflow: hidden; }
.meter i { display: block; height: 100%; background: var(--hm-primary); } .meter i.hot { background: #dc2626; }
.form3 { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; } .form3 label { display: flex; flex-direction: column; gap: 4px; font-size: 13px; }
.param { display: grid; grid-template-columns: 1fr 200px; gap: 10px; padding: 6px 0; border-bottom: 1px dashed var(--hm-border); } .param:last-child { border-bottom: 0; }
.lbl { font-size: 13px; } .val { display: flex; flex-direction: column; gap: 2px; }
</style>
