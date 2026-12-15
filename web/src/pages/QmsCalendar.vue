<template>
  <div class="page">
    <HmPageHead :title="$t('qms.calTitle')" :sub="$t('qms.calSub')">
      <el-button :aria-label="$t('qms.calPrev')" @click="shift(-1)"><el-icon><ArrowLeft /></el-icon></el-button>
      <el-date-picker v-model="month" type="month" value-format="YYYY-MM" style="width: 130px" :clearable="false" @change="load" />
      <el-button :aria-label="$t('qms.calNext')" @click="shift(1)"><el-icon><ArrowRight /></el-icon></el-button>
      <el-button v-if="can('quality.lpa_audit.create')" type="primary" :loading="busy" data-test="lpa-plan" @click="planLpa"><el-icon><Calendar /></el-icon>{{ $t('qms.calLpa') }}</el-button>
    </HmPageHead>
    <div class="legend"><span v-for="(v, k) in KIND" :key="k" :class="'ev k-' + k">{{ v }}</span></div>
    <div class="cal hm-card" data-test="qms-calendar">
      <div v-for="w in WEEK" :key="w" class="wh">{{ w }}</div>
      <div v-for="(d, i) in days" :key="i" class="day" :class="{ out: !d.inMonth, today: d.iso === todayIso }">
        <div class="dn hm-num">{{ d.n }}</div>
        <div v-for="(e, j) in (byDay[d.iso] || []).slice(0, 5)" :key="j" :class="'ev k-' + e.kind" :title="e.title" role="button" tabindex="0" @click="router.push(e.link)" @keyup.enter="router.push(e.link)">{{ e.title }}</div>
        <div v-if="(byDay[d.iso] || []).length > 5" class="more muted small">{{ $t('qms.calMore', [(byDay[d.iso] || []).length - 5]) }}</div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { ElMessage } from 'element-plus';
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get, post, session } from '../api';
import { can } from '../perm';

const router = useRouter();
const base = String(session.now || new Date().toISOString()).slice(0, 10);
const todayIso = base;
const month = ref(base.slice(0, 7)), events = ref<any[]>([]), busy = ref(false);
const WEEK = [$t('qms.wMon'), $t('qms.wTue'), $t('qms.wWed'), $t('qms.wThu'), $t('qms.wFri'), $t('qms.wSat'), $t('qms.wSun')];
const KIND: Record<string, string> = { lpa: 'LPA', audit: $t('qms.evAudit'), drill: $t('qms.evDrill'), gauge: $t('qms.evGauge'), training: $t('qms.evTraining'),
  review: $t('qms.evReview'), sample: $t('qms.evSample'), compliance: $t('qms.evCompliance') };
const days = computed(() => {
  const [y, m] = month.value.split('-').map(Number);
  const first = new Date(Date.UTC(y, m - 1, 1)), start = new Date(first);
  start.setUTCDate(1 - ((first.getUTCDay() + 6) % 7));
  return Array.from({ length: 42 }, (_, i) => {
    const d = new Date(start); d.setUTCDate(start.getUTCDate() + i);
    return { iso: d.toISOString().slice(0, 10), n: d.getUTCDate(), inMonth: d.getUTCMonth() === m - 1 };
  });
});
const byDay = computed(() => events.value.reduce((a: any, e: any) => { (a[e.date] ||= []).push(e); return a; }, {}));
async function load() { events.value = (await get('/api/qms/calendar?month=' + month.value)).events; }
function shift(n: number) {
  const [y, m] = month.value.split('-').map(Number), d = new Date(Date.UTC(y, m - 1 + n, 1));
  month.value = d.toISOString().slice(0, 7); load();
}
async function planLpa() {
  busy.value = true;
  try { const r = await post('/api/qms/lpa/plan', { month: month.value }); ElMessage.success($t('qms.calLpaDone', [r.created, r.lines])); await load(); } finally { busy.value = false; }
}
onMounted(load);
</script>

<style scoped>
.cal { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); padding: 0; overflow: hidden; margin-top: 8px; }
.wh { padding: 6px 8px; font-weight: 600; background: var(--hm-surface-2); border-bottom: 1px solid var(--hm-border); font-size: var(--hm-fs-xs); }
.day { min-height: 104px; border-right: 1px solid var(--hm-hairline); border-bottom: 1px solid var(--hm-hairline); padding: 4px; overflow: hidden; }
.day.out { background: var(--hm-surface-2); opacity: .6; } .day.today .dn { color: var(--hm-setup); font-weight: 700; }
.dn { font-size: var(--hm-fs-xs); margin-bottom: 2px; }
.ev { font-size: 11px; padding: 1px 5px; margin: 1px 0; border-radius: 4px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; cursor: pointer; }
.legend { display: flex; flex-wrap: wrap; gap: 6px; } .legend .ev { cursor: default; }
.k-lpa { background: var(--hm-setup-soft); color: var(--hm-setup-ink); } .k-audit { background: #efe7fd; color: #5b3cc4; }
.k-drill { background: var(--hm-fault-soft); color: var(--hm-fault-ink); } .k-gauge { background: var(--hm-idle-soft); color: var(--hm-idle-ink); }
.k-training { background: var(--hm-run-soft); color: var(--hm-run-ink); } .k-review { background: #e0f2f1; color: #00695c; }
.k-sample { background: var(--hm-offline-soft); color: var(--hm-offline-ink); } .k-compliance { background: #fff3e0; color: #b45309; }
@media (max-width: 700px) { .day { min-height: 64px; } .ev { font-size: 10px; } }
</style>
