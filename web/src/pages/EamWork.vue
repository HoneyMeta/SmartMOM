<template>
  <div class="page ew" data-test="eam-work">
    <HmPageHead :title="title" :sub="records ? $t('eamWork.subRecords') : $t('eamWork.subOrders')">
      <el-button v-if="!records" v-perm:disable="'equipment.maint_record.create'" data-test="ew-new" @click="openNew(false)"><el-icon><Plus /></el-icon>{{ $t('eamWork.newNoPlan') }}</el-button>
      <el-button v-perm:disable="'equipment.maint_record.create'" data-test="ew-makeup" @click="openNew(true)"><el-icon><EditPen /></el-icon>{{ $t('eamWork.makeup') }}</el-button>
      <el-button @click="router.push(`/e/maint_plan?f_mtype=${kind}`)"><el-icon><Calendar /></el-icon>{{ $t('eamWork.plans') }}</el-button>
      <el-button @click="router.push(`/e/check_template?f_kind=${kind}`)"><el-icon><Tickets /></el-icon>{{ $t('eamWork.templates') }}</el-button>
      <el-button @click="router.push(`/e/rectification?f_kind=${kind}`)"><el-icon><Finished /></el-icon>{{ $t('eamWork.rects') }}</el-button>
    </HmPageHead>

    <div class="grid g5" data-test="ew-kpis">
      <HmKpi :label="stLabel('pending')" :value="sum.status?.pending || 0" format="int" />
      <HmKpi :label="stLabel('doing')" :value="sum.status?.doing || 0" format="int" />
      <HmKpi :label="stLabel('review')" :value="sum.status?.review || 0" format="int" :status="sum.status?.review ? 'warn' : ''" />
      <HmKpi :label="stLabel('overdue')" :value="sum.status?.overdue || 0" format="int" :status="sum.status?.overdue ? 'bad' : 'ok'" />
      <HmKpi :label="$t('eamWork.openAbnormal')" :value="sum.record?.open || 0" format="int" :status="sum.record?.open ? 'warn' : ''" :hint="$t('eamWork.today0', [sum.today || 0])" />
    </div>

    <HmToolbar class="mt">
      <el-segmented v-if="!records" v-model="status" :options="statusOpts" size="small" data-test="ew-status" @change="load(1)" />
      <el-segmented v-else v-model="recStatus" :options="recOpts" size="small" data-test="ew-recstatus" @change="load(1)" />
      <div class="rs"><RefSelect v-model="fEquip" entity="equipment" /></div>
      <el-input v-model="q" size="small" clearable :placeholder="$t('eamWork.searchCode')" style="width: 180px" @change="load(1)" />
      <template #right><el-button size="small" @click="load()"><el-icon><Refresh /></el-icon></el-button></template>
    </HmToolbar>

    <HmCard flush class="mt-s">
      <el-table :data="rows" size="small" v-loading="loading" data-test="ew-table" @row-click="open"
        v-ai-rows="{ entity: 'maint_record', rows: () => rows, label: (r: any) => `${title} ${r.code}`, data: (r: any) => ({ [$t('eamWork.code')]: r.code, [$t('eamWork.equipmentRoute')]: r.equipment__label || r.route__label, [$t('eamWork.status')]: stLabel(r.status), [$t('eamWork.abnormal')]: r.abnormal }) }">
        <el-table-column :label="$t('eamWork.code')" width="130"><template #default="{ row }"><span class="hm-mono">{{ row.code }}</span></template></el-table-column>
        <el-table-column :label="$t('eamWork.source')" width="96"><template #default="{ row }">{{ enumLab('source', row.source) }}</template></el-table-column>
        <el-table-column :label="$t('eamWork.plan')" min-width="130" show-overflow-tooltip><template #default="{ row }">{{ row.plan__label || '—' }}</template></el-table-column>
        <el-table-column :label="kind === 'patrol' ? $t('eamWork.route') : $t('eamWork.equipment')" min-width="140" show-overflow-tooltip>
          <template #default="{ row }">{{ (kind === 'patrol' ? row.route__label : row.equipment__label) || row.equipment__label || '—' }}</template></el-table-column>
        <el-table-column v-if="kind === 'maint'" :label="$t('eamWork.level')" width="90"><template #default="{ row }">{{ enumLab('level', row.level) }}</template></el-table-column>
        <el-table-column :label="$t('eamWork.executor')" width="90"><template #default="{ row }">{{ row.executor__label ? String(row.executor__label).split(' ').pop() : '—' }}</template></el-table-column>
        <el-table-column :label="$t('eamWork.planTime')" width="120"><template #default="{ row }"><span class="hm-num">{{ fmtTime(row.plan_time) }}</span></template></el-table-column>
        <el-table-column :label="$t('eamWork.endTime')" width="120"><template #default="{ row }"><span class="hm-num">{{ fmtTime(row.end_time) }}</span></template></el-table-column>
        <el-table-column :label="kind === 'patrol' ? $t('eamWork.routeProgress') : $t('eamWork.progress')" width="90" align="center"><template #default="{ row }"><span class="hm-num">{{ row.progress || '—' }}</span></template></el-table-column>
        <el-table-column v-if="kind === 'patrol'" :label="$t('eamWork.covered')" width="80" align="right"><template #default="{ row }"><span class="hm-num">{{ row.equip_count ?? '—' }}</span></template></el-table-column>
        <el-table-column :label="$t('eamWork.abnormal')" width="70" align="right"><template #default="{ row }"><span class="hm-num" :class="{ bad: row.abnormal }">{{ row.abnormal ?? 0 }}</span></template></el-table-column>
        <el-table-column :label="records ? $t('eamWork.recordStatus') : $t('eamWork.status')" width="110">
          <template #default="{ row }"><span class="tag-st" :class="'st-' + stCls(records ? row.record_status : row.status)">{{ records ? enumLab('record_status', row.record_status) : stLabel(row.status) }}</span></template></el-table-column>
        <el-table-column label="" width="120" fixed="right"><template #default="{ row }">
          <el-button v-if="['pending', 'doing', 'overdue'].includes(row.status)" link type="primary" size="small" data-test="ew-exec" @click.stop="open(row)">{{ $t('eamWork.execute') }}</el-button>
          <el-button v-else-if="row.status === 'review'" link type="primary" size="small" @click.stop="open(row)">{{ $t('eamWork.review') }}</el-button>
          <el-button v-else link size="small" @click.stop="open(row)">{{ $t('eamWork.view') }}</el-button>
        </template></el-table-column>
      </el-table>
      <div class="pg"><el-pagination v-model:current-page="page" :page-size="size" :total="total" layout="total, prev, pager, next" small @current-change="load()" /></div>
      <HmEmpty v-if="!rows.length && !loading" plain :title="$t('eamWork.empty')" />
    </HmCard>

    <!-- execution / review drawer -->
    <el-drawer v-model="drawer" :size="drawerSize" :title="d ? `${title} ${d.order.code}` : ''" destroy-on-close data-test="ew-drawer">
      <template v-if="d">
        <el-descriptions :column="descCols" size="small" border>
          <el-descriptions-item :label="kind === 'patrol' ? $t('eamWork.route') : $t('eamWork.equipment')">{{ d.order.route__label || d.order.equipment__label || '—' }}</el-descriptions-item>
          <el-descriptions-item :label="$t('eamWork.status')"><span class="tag-st" :class="'st-' + stCls(d.order.status)">{{ stLabel(d.order.status) }}</span>
            <span v-if="d.order.record_status" class="tag-st ml" :class="'st-' + stCls(d.order.record_status)">{{ enumLab('record_status', d.order.record_status) }}</span></el-descriptions-item>
          <el-descriptions-item :label="$t('eamWork.planTime')">{{ d.order.plan_time || '—' }}</el-descriptions-item>
          <el-descriptions-item :label="$t('eamWork.dueTime')">{{ d.order.due_time || '—' }}</el-descriptions-item>
          <el-descriptions-item :label="$t('eamWork.executor')">{{ d.order.executor__label || '—' }}</el-descriptions-item>
          <el-descriptions-item :label="$t('eamWork.template')">{{ d.order.tpl__label || '—' }}</el-descriptions-item>
          <el-descriptions-item v-if="d.order.reviewer" :label="$t('eamWork.reviewer')">{{ d.order.reviewer }} · {{ d.order.review_note || '' }}</el-descriptions-item>
        </el-descriptions>
        <div v-if="d.req && Object.keys(d.req).length" class="req" data-test="ew-req">
          <div v-for="k in ['ppe', 'env', 'note']" :key="k">
            <template v-if="d.req[k]"><b>{{ $t(`eamWork.req_${k}`) }}</b>: <span class="t2">{{ d.req[k].text }}</span></template></div>
          <div v-if="d.req.materials"><b>{{ $t('eamWork.materials') }}</b>: <span class="t2">{{ d.req.materials }}</span></div>
          <div v-if="d.req.tools"><b>{{ $t('eamWork.tools') }}</b>: <span class="t2">{{ d.req.tools }}</span></div>
        </div>

        <div v-for="g in groups" :key="g.key" class="grp">
          <h4 v-if="g.title">{{ g.title }}</h4>
          <el-table :data="g.lines" size="small" class="lines" :data-test="'ew-lines'">
            <el-table-column type="index" width="40" />
            <el-table-column :label="$t('eamWork.item')" min-width="170"><template #default="{ row }">
              <div>{{ row.item_name }}<span v-if="row.required" class="req-star">*</span></div>
              <div class="t3 small">{{ d.items[row.item]?.rule_text || '' }}</div></template></el-table-column>
            <el-table-column v-if="kind === 'patrol'" :label="$t('eamWork.equipment')" width="120"><template #default="{ row }">{{ row.equipment__label || '—' }}</template></el-table-column>
            <el-table-column :label="$t('eamWork.result')" min-width="220"><template #default="{ row }">
              <template v-if="editable">
                <el-input-number v-if="dt(row) === 'number'" v-model="form[row.id].value" size="small" :controls="false" :placeholder="d.items[row.item]?.unit || ''" style="width: 120px" @change="mark(row)" />
                <el-radio-group v-else-if="dt(row) === 'judge'" v-model="form[row.id].text" size="small" @change="mark(row)">
                  <el-radio-button :value="okWord(row)">{{ okWord(row) }}</el-radio-button><el-radio-button :value="'__bad'">{{ $t('eamWork.abnormalWord') }}</el-radio-button></el-radio-group>
                <el-select v-else-if="dt(row) === 'single'" v-model="form[row.id].text" size="small" style="width: 160px" @change="mark(row)">
                  <el-option v-for="o in opts(row)" :key="o" :label="o" :value="o" /></el-select>
                <el-select v-else-if="dt(row) === 'multi'" v-model="form[row.id].multi" multiple size="small" style="width: 200px" @change="mark(row)">
                  <el-option v-for="o in opts(row)" :key="o" :label="o" :value="o" /></el-select>
                <CfFile v-else-if="dt(row) === 'photo'" v-model="form[row.id].photoObj" @update:model-value="mark(row)" />
                <el-input v-else v-model="form[row.id].text" size="small" @change="mark(row)" />
                <span class="unit t3">{{ dt(row) === 'number' ? d.items[row.item]?.unit || '' : '' }}</span>
              </template>
              <template v-else>
                <span>{{ row.text || (row.value ?? '') }}</span>
                <a v-if="row.photo" class="lnk ml" :href="photoHref(row.photo)" target="_blank">{{ $t('eamWork.photo') }}</a>
              </template>
            </template></el-table-column>
            <el-table-column :label="$t('eamWork.judge')" width="86"><template #default="{ row }">
              <span v-if="row.result" class="tag-st" :class="row.result === 'abnormal' ? 'st-down' : 'st-ok'">{{ enumLab('result', row.result, 'check_result') }}</span>
              <span v-else class="t3">—</span></template></el-table-column>
            <el-table-column :label="$t('eamWork.note')" min-width="140"><template #default="{ row }">
              <el-input v-if="editable" v-model="form[row.id].note" size="small" />
              <span v-else class="t2">{{ row.note || '' }}<template v-if="row.rect__label"> · {{ row.rect__label }}</template></span></template></el-table-column>
          </el-table>
        </div>

        <div v-if="editable" class="acts">
          <el-input-number v-model="workHours" size="small" :min="0" :step="0.5" :controls="false" style="width: 90px" :placeholder="$t('eamWork.hours')" />
          <span class="t3 small">{{ $t('eamWork.hoursHint') }}</span>
          <span class="sp" />
          <el-button :loading="busy" data-test="ew-save" @click="saveResults(false)">{{ $t('eamWork.save') }}</el-button>
          <el-button type="primary" :loading="busy" data-test="ew-submit" @click="saveResults(true)">{{ $t('eamWork.submit') }}</el-button>
        </div>
        <div class="acts">
          <el-button v-if="d.order.status === 'pending' || d.order.status === 'overdue'" size="small" @click="act('start')">{{ $t('eamWork.start') }}</el-button>
          <template v-if="d.order.status === 'review'">
            <el-button v-perm:disable="'equipment.maint_record.review'" type="success" size="small" data-test="ew-review" @click="act('review', true)">{{ $t('eamWork.passReview') }}</el-button>
            <el-button v-perm:disable="'equipment.maint_record.reject'" size="small" @click="act('reject', true)">{{ $t('eamWork.rejectReview') }}</el-button>
          </template>
          <el-button v-if="['pending', 'doing', 'overdue'].includes(d.order.status)" size="small" @click="act('void', true)">{{ $t('eamWork.void') }}</el-button>
          <el-button v-if="d.order.equipment" size="small" @click="act('to_spare')">{{ $t('eamWork.toSpare') }}</el-button>
          <el-button v-if="d.order.equipment && d.order.abnormal" size="small" @click="act('to_fault')">{{ $t('eamWork.toFault') }}</el-button>
          <el-button size="small" link @click="router.push(`/e/maint_record?id=${d.order.id}`)">{{ $t('eamWork.fullRecord') }}</el-button>
        </div>

        <HmCard v-if="d.rects.length" :title="$t('eamWork.rectsOfOrder')" flush class="mt">
          <el-table :data="d.rects" size="small" @row-click="(r: any) => router.push(`/e/rectification?id=${r.id}`)">
            <el-table-column prop="code" :label="$t('eamWork.code')" width="130" />
            <el-table-column prop="content" :label="$t('eamWork.rectItem')" min-width="180" show-overflow-tooltip />
            <el-table-column :label="$t('eamWork.owner')" width="100"><template #default="{ row }">{{ row.owner__label || '—' }}</template></el-table-column>
            <el-table-column :label="$t('eamWork.deadline')" width="120"><template #default="{ row }">{{ fmtTime(row.deadline) }}</template></el-table-column>
            <el-table-column :label="$t('eamWork.status')" width="90"><template #default="{ row }"><span class="tag-st" :class="'st-' + stCls(row.status)">{{ enumLab('status', row.status, 'rectification') }}</span></template></el-table-column>
          </el-table>
        </HmCard>
        <HmCard v-if="d.spares.length" :title="$t('eamWork.materialUse')" flush class="mt">
          <el-table :data="d.spares" size="small">
            <el-table-column prop="code" :label="$t('eamWork.code')" width="130" />
            <el-table-column :label="$t('eamWork.spare')" min-width="160"><template #default="{ row }">{{ row.spare__label }}</template></el-table-column>
            <el-table-column prop="qty" :label="$t('eamWork.qty')" width="70" align="right" />
          </el-table>
        </HmCard>
      </template>
    </el-drawer>

    <!-- new / makeup -->
    <el-dialog v-model="nf.open" :title="nf.makeup ? $t('eamWork.makeup') : $t('eamWork.newNoPlan')" width="min(560px, 96vw)" append-to-body destroy-on-close>
      <el-form label-width="110px" data-test="ew-new-form">
        <el-form-item v-if="kind === 'patrol'" :label="$t('eamWork.route')" required><RefSelect v-model="nf.route" entity="patrol_route" /></el-form-item>
        <template v-else>
          <el-form-item :label="$t('eamWork.equipment')" required>
            <el-select v-model="nf.equipments" multiple filterable remote :remote-method="searchEq" style="width: 100%" :placeholder="$t('eamWork.pickEquip')">
              <el-option v-for="o in eqOpts" :key="o.id" :label="o.label" :value="o.id" /></el-select></el-form-item>
        </template>
        <el-form-item :label="$t('eamWork.template')" :required="kind !== 'patrol'"><RefSelect v-model="nf.tpl" entity="check_template" /></el-form-item>
        <el-form-item :label="nf.makeup ? $t('eamWork.execTime') : $t('eamWork.planTime')"><el-date-picker v-model="nf.plan_time" type="datetime" value-format="YYYY-MM-DD HH:mm:ss" /></el-form-item>
        <el-form-item :label="$t('eamWork.executor')"><RefSelect v-model="nf.executor" entity="employee" /></el-form-item>
        <el-form-item v-if="nf.makeup"><el-checkbox v-model="nf.all_ok">{{ $t('eamWork.allOk') }}</el-checkbox></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="nf.open = false">{{ $t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="busy" data-test="ew-new-save" @click="createNew">{{ $t('common.confirm') }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage, ElMessageBox } from 'element-plus';
import { computed, onMounted, reactive, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { ent, get, post, put, tok } from '../api';
import RefSelect from '../components/RefSelect.vue';
import CfFile from '../impl/CfFile.vue';
import { fmtTime } from '../design/format';
import './aiActions';

const route = useRoute(), router = useRouter();
const kind = computed(() => String(route.params.kind || 'spot'));
const records = computed(() => route.meta.mode === 'records');
const title = computed(() => $t(`eamWork.t_${kind.value}_${records.value ? 'records' : 'orders'}`));
const rows = ref<any[]>([]), total = ref(0), page = ref(1), size = 30, loading = ref(false), q = ref('');
const status = ref('open'), recStatus = ref(''), fEquip = ref<any>(null);
const sum = ref<any>({}), drawer = ref(false), d = ref<any>(null), busy = ref(false), workHours = ref<any>(null);
const form = reactive<Record<number, any>>({});
const drawerSize = innerWidth < 900 ? '100%' : '72%';
const descCols = innerWidth < 800 ? 1 : 2;

const field = (name: string, entity = 'maint_record') => (ent(entity)?.fields || []).find((f: any) => f.name === name);
const enumLab = (name: string, v: any, entity = 'maint_record') => (v ? field(name, entity)?.enum?.[v] || v : '—');
const stLabel = (v: any) => enumLab('status', v);
const stCls = (v: string) => ({ pending: 'pending', doing: 'in_progress', review: 'reviewing', overdue: 'down', closed: 'closed', void: 'offline', cancelled: 'offline',
  normal: 'ok', open: 'warn', ok: 'ok' } as any)[v] || v;
const statusOpts = computed(() => [{ label: $t('eamWork.allOpen'), value: 'open' }, ...['pending', 'doing', 'review', 'overdue', 'closed', 'void', 'cancelled'].map((s) => ({ label: stLabel(s), value: s })),
  { label: $t('eamWork.all'), value: '' }]);
const recOpts = computed(() => [{ label: $t('eamWork.all'), value: '' }, ...['normal', 'open', 'closed'].map((s) => ({ label: enumLab('record_status', s), value: s }))]);
const editable = computed(() => d.value && ['pending', 'doing', 'overdue'].includes(d.value.order.status));
const dt = (row: any) => d.value?.items[row.item]?.dtype || row.dtype || 'judge';
const SEP = new RegExp('[,;' + String.fromCharCode(0xff0c, 0x3001, 0xff1b) + ']');   // also full-width comma / enumeration comma / semicolon
const opts = (row: any) => String(d.value?.items[row.item]?.options || '').split(SEP).map((s) => s.trim()).filter(Boolean);
const okWord = (row: any) => String(d.value?.items[row.item]?.std || $t('eamWork.okWord')).split(SEP)[0].trim();
const photoHref = (p: string) => `/api/impl/files/${String(p).split(':')[0]}?token=${tok()}`;
const groups = computed(() => {
  const lines = d.value?.lines || [];
  if (kind.value !== 'patrol') return [{ key: 'all', title: '', lines }];
  const out: any[] = [];
  for (const ln of lines) {
    const k = ln.point || 0;
    let g = out.find((x) => x.key === k);
    if (!g) { g = { key: k, title: ln.point__label || '', lines: [] }; out.push(g); }
    g.lines.push(ln);
  }
  return out;
});

async function load(p?: number) {
  if (p) page.value = p;
  loading.value = true;
  const qs = new URLSearchParams({ page: String(page.value), size: String(size), f_kind: kind.value, sort: '-plan_time', q: q.value });
  if (records.value) { qs.set('view', 'records'); if (recStatus.value) qs.set('f_record_status', recStatus.value); }
  else if (status.value === 'open') qs.set('view', 'open');
  else if (status.value) qs.set('f_status', status.value);
  if (fEquip.value) qs.set('f_equipment', fEquip.value);
  try {
    const r = await get(`/api/e/maint_record?${qs}`);
    rows.value = r.items; total.value = r.total;
    sum.value = await get(`/api/eam/work/summary?kind=${kind.value}`, true);
  } finally { loading.value = false; }
}
function fill() {
  for (const k of Object.keys(form)) delete form[+k];
  for (const ln of d.value.lines) {
    const it = d.value.items[ln.item] || {};
    const multi = it.dtype === 'multi' ? String(ln.text || '').split(',').filter(Boolean) : [];
    const ph = ln.photo ? { token: String(ln.photo).split(':')[0], name: String(ln.photo).split(':').slice(1).join(':') || 'photo' } : null;
    form[ln.id] = { value: ln.value, text: ln.result === 'abnormal' && it.dtype === 'judge' ? '__bad' : ln.text, multi, note: ln.note, photoObj: ph, dirty: false };
  }
  workHours.value = d.value.order.work_hours;
}
async function open(row: any) {
  d.value = await get(`/api/eam/work/${row.id}`); fill(); drawer.value = true;
}
function mark(row: any) { form[row.id].dirty = true; }
function linePayload() {
  return d.value.lines.filter((ln: any) => form[ln.id]?.dirty).map((ln: any) => {
    const f = form[ln.id], t = dt(ln);
    if (t === 'judge') return { id: ln.id, text: f.text === '__bad' ? $t('eamWork.abnormalWord') : f.text, result: f.text === '__bad' ? 'abnormal' : undefined, note: f.note };
    if (t === 'multi') return { id: ln.id, text: f.multi, note: f.note };
    if (t === 'photo') return { id: ln.id, photo: f.photoObj ? `${f.photoObj.token}:${f.photoObj.name}` : null, text: f.photoObj?.name, note: f.note };
    return { id: ln.id, value: f.value, text: t === 'number' ? undefined : f.text, note: f.note };
  });
}
async function saveResults(submit: boolean) {
  busy.value = true;
  try {
    for (const ln of d.value.lines) if (form[ln.id] && form[ln.id].note !== ln.note) form[ln.id].dirty = true;
    const r = await put(`/api/eam/work/${d.value.order.id}/results`, { lines: linePayload(), work_hours: workHours.value });
    d.value = r; fill();
    if (submit) {
      const s = await post(`/api/e/maint_record/${d.value.order.id}/do/submit`, {});
      ElMessage.success(s.msg || $t('common.completed'));
      d.value = await get(`/api/eam/work/${d.value.order.id}`); fill();
    } else ElMessage.success($t('common.saved'));
    load();
  } finally { busy.value = false; }
}
async function act(name: string, withNote = false) {
  let body: any = {};
  if (withNote) {
    const { value } = await ElMessageBox.prompt($t('eamWork.noteFor0', [name === 'review' ? $t('eamWork.passReview') : name === 'reject' ? $t('eamWork.rejectReview') : $t('eamWork.void')]), d.value.order.code,
      { inputValue: name === 'review' ? $t('eamWork.okWord') : '' });
    body = { note: value };
  }
  const r = await post(`/api/e/maint_record/${d.value.order.id}/do/${name}`, body);
  ElMessage.success(r.msg || $t('common.completed'));
  if (r.url) { router.push(r.url); return; }
  d.value = await get(`/api/eam/work/${d.value.order.id}`); fill(); load();
}

// new order / makeup
const nf = reactive<any>({ open: false, makeup: false, route: null, equipments: [], tpl: null, plan_time: '', executor: null, all_ok: false });
const eqOpts = ref<any[]>([]);
async function searchEq(s: string) { eqOpts.value = (await get(`/api/e/equipment?size=50&q=${encodeURIComponent(s || '')}`, true)).items.map((r: any) => ({ id: r.id, label: `${r.code} ${r.name}` })); }
function openNew(makeup: boolean) { Object.assign(nf, { open: true, makeup, route: null, equipments: [], tpl: null, plan_time: '', executor: null, all_ok: false }); searchEq(''); }
async function createNew() {
  busy.value = true;
  try {
    const r = await post('/api/eam/work/new', { kind: kind.value, makeup: nf.makeup, route: nf.route, equipments: nf.equipments, tpl: nf.tpl, plan_time: nf.plan_time || undefined,
      executor: nf.executor, all_ok: nf.all_ok });
    ElMessage.success(r.msg); nf.open = false; await load(1);
    if (r.ids?.length === 1 && !nf.all_ok) open({ id: r.ids[0] });
  } finally { busy.value = false; }
}

watch(() => [route.params.kind, route.meta.mode], () => { status.value = 'open'; recStatus.value = ''; load(1); });
watch(fEquip, () => load(1));
onMounted(async () => { await load(1); if (route.query.id) open({ id: +route.query.id }); });
</script>

<style scoped>
.g5 { grid-template-columns: repeat(5, minmax(0, 1fr)); }
@media (max-width: 900px) { .g5 { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.rs { width: 220px; }
.pg { display: flex; justify-content: flex-end; padding: 8px; }
.bad { color: var(--hm-fault); font-weight: 600; }
.req { margin: var(--hm-sp-3) 0; padding: 8px 12px; border-radius: 8px; background: var(--hm-surface-2); font-size: 13px; display: grid; gap: 4px; }
.grp h4 { margin: var(--hm-sp-3) 0 6px; font-size: 13px; }
.req-star { color: var(--hm-fault); margin-left: 2px; }
.unit { margin-left: 6px; }
.acts { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; margin-top: var(--hm-sp-3); }
.acts .sp { flex: 1; }
.ml { margin-left: 6px; }
.lnk { color: var(--hm-primary); }
</style>
