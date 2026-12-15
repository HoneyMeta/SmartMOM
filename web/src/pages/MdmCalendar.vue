<template>
  <div class="page">
    <HmPageHead :title="$t('mdmCal.title')" :sub="$t('mdmCal.sub')">
      <el-select v-model="scope" filterable clearable :placeholder="$t('mdmCal.defaultScope')" style="width: 240px" data-test="cal-scope" @change="load">
        <el-option-group v-for="g in groups" :key="g.level" :label="LV[g.level]">
          <el-option v-for="s in g.items" :key="s.key" :label="s.label + (s.calendar ? ' · ' + s.calendar : '')" :value="s.key" />
        </el-option-group>
      </el-select>
      <el-button :aria-label="$t('mdmCal.prev')" @click="shift(-1)"><el-icon><ArrowLeft /></el-icon></el-button>
      <el-date-picker v-model="month" type="month" value-format="YYYY-MM" style="width: 130px" :clearable="false" @change="load" />
      <el-button :aria-label="$t('mdmCal.next')" @click="shift(1)"><el-icon><ArrowRight /></el-icon></el-button>
      <el-button @click="router.push('/e/calendar_exception')">{{ $t('mdmCal.exceptions') }}</el-button>
    </HmPageHead>
    <HmEmpty v-if="m && !m.calendar" :title="$t('mdmCal.noCalendar')" :desc="$t('mdmCal.noCalendarDesc')" />
    <template v-if="m && m.calendar">
      <div class="grid g5 csum" data-test="cal-sum">
        <HmKpi :label="$t('mdmCal.calendar')" :value="m.calendar_name || m.calendar" :hint="m.pattern ? $t('mdmCal.pattern', [m.pattern]) : ''" />
        <HmKpi :label="$t('mdmCal.workdays')" :value="m.workdays" format="int" :hint="$t('mdmCal.halfdays', [m.halfdays])" />
        <HmKpi :label="$t('mdmCal.hours')" :value="m.hours" :digits="1" unit="h" />
        <HmKpi :label="$t('mdmCal.holidays')" :value="m.holidays" format="int" />
        <HmKpi :label="$t('mdmCal.exceptionDays')" :value="m.exceptions" format="int" />
      </div>
      <div class="legend"><span v-for="(v, k) in KIND" :key="k" :class="'k k-' + k">{{ v }}</span></div>
      <div class="cal hm-card" data-test="cal-grid">
        <div v-for="w in WEEK" :key="w" class="wh">{{ w }}</div>
        <div v-for="(d, i) in cells" :key="i" class="day" :class="[d ? 'k-' + d.kind : 'out', { today: d && d.date === todayIso, off: d && !d.workday }]" :title="d ? tip(d) : ''">
          <template v-if="d">
            <div class="top"><span class="dn hm-num">{{ Number(d.date.slice(8)) }}</span><span v-if="d.workday" class="h hm-num">{{ d.hours }}h</span></div>
            <div class="rs">{{ dayText(d) }}</div>
            <div v-if="d.shifts.length" class="sh"><span v-for="s in d.shifts" :key="s.code" class="chip">{{ s.code }}</span></div>
            <div v-if="d.maint.length" class="mt muted small">{{ $t('mdmCal.maint') }} {{ d.maint.join(' ') }}</div>
            <div v-if="d.exception" class="ex small">{{ d.exception }}</div>
          </template>
        </div>
      </div>
      <HmCard class="mt" :title="$t('mdmCal.calc')" :sub="$t('mdmCal.calcSub')">
        <div class="calc">
          <el-date-picker v-model="calc.range" type="daterange" value-format="YYYY-MM-DD" :start-placeholder="$t('mdmCal.start')" :end-placeholder="$t('mdmCal.end')" data-test="cal-range" />
          <el-button data-test="cal-calc" @click="doCalc">{{ $t('mdmCal.compute') }}</el-button>
          <span v-if="calc.res" class="hm-num" data-test="cal-calc-res">{{ $t('mdmCal.calcRes', [calc.res.workdays, calc.res.hours]) }}</span>
          <span class="sep" />
          <el-date-picker v-model="calc.from" type="date" value-format="YYYY-MM-DD" style="width: 150px" />
          <el-input-number v-model="calc.n" :min="-366" :max="366" style="width: 110px" />
          <el-button @click="doAdd">{{ $t('mdmCal.addDays') }}</el-button>
          <span v-if="calc.date" class="hm-num">{{ calc.date }}</span>
        </div>
      </HmCard>
    </template>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { computed, onMounted, reactive, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { get, post, session } from '../api';

const router = useRouter(), route = useRoute();
const todayIso = String(session.now || new Date().toISOString()).slice(0, 10);
const month = ref(String(route.query.ym || todayIso.slice(0, 7))), scope = ref(String(route.query.scope || '')), m = ref<any>(null), scopes = ref<any[]>([]);
const calc = reactive<any>({ range: null, res: null, from: todayIso, n: 5, date: '' });
const WEEK = [$t('mdmCal.wMon'), $t('mdmCal.wTue'), $t('mdmCal.wWed'), $t('mdmCal.wThu'), $t('mdmCal.wFri'), $t('mdmCal.wSat'), $t('mdmCal.wSun')];
const LV: Record<string, string> = { plant: $t('mdmCal.lvPlant'), workshop: $t('mdmCal.lvWorkshop'), line: $t('mdmCal.lvLine'), work_center: $t('mdmCal.lvWc') };
const KIND: Record<string, string> = { work: $t('mdmCal.kWork'), half: $t('mdmCal.kHalf'), rest: $t('mdmCal.kRest'), holiday: $t('mdmCal.kHoliday'), makeup: $t('mdmCal.kMakeup'),
  dayoff: $t('mdmCal.kDayoff'), exc_off: $t('mdmCal.kExcOff'), exc_work: $t('mdmCal.kExcWork'), exc_shift: $t('mdmCal.kExcShift'), exc_hours: $t('mdmCal.kExcHours'),
  exc_maint: $t('mdmCal.kExcMaint'), pattern_rest: $t('mdmCal.kPatternRest'), no_shift: $t('mdmCal.kNoShift') };
const groups = computed(() => ['plant', 'workshop', 'line', 'work_center'].map((level) => ({ level, items: scopes.value.filter((s) => s.level === level) })).filter((g) => g.items.length));
const cells = computed(() => {
  if (!m.value) return [];
  const first = new Date(m.value.days[0].date + 'T00:00:00Z');
  const pad = (first.getUTCDay() + 6) % 7;
  const out: any[] = Array(pad).fill(null).concat(m.value.days);
  while (out.length % 7) out.push(null);
  return out;
});
// label of the day kind (only on non-working / half days) + the reason when it says something more
function dayText(d: any) {
  const lab = d.workday ? (d.half ? $t('mdmCal.half') : '') : (KIND[d.kind] || '');
  return [lab, d.reason && d.reason !== lab ? d.reason : ''].filter(Boolean).join(' · ');
}
const tip = (d: any) => [d.date, KIND[d.kind] || d.kind, d.reason, d.shifts.map((s: any) => `${s.code} ${s.start}-${s.end} ${s.hours}h`).join(', '), d.exception].filter(Boolean).join('\n');
async function load() {
  const qs = new URLSearchParams({ ym: month.value });
  if (scope.value) qs.set('scope', scope.value);
  m.value = await get('/api/mdm/calendar/month?' + qs);
  router.replace({ query: { ...route.query, ym: month.value, scope: scope.value || undefined } });
}
function shift(n: number) {
  const [y, mm] = month.value.split('-').map(Number), d = new Date(Date.UTC(y, mm - 1 + n, 1));
  month.value = d.toISOString().slice(0, 7); load();
}
async function doCalc() {
  if (!calc.range) return;
  calc.res = await post('/api/mdm/calendar/workdays', { start: calc.range[0], end: calc.range[1], scope: scope.value || null });
}
async function doAdd() { calc.date = (await post('/api/mdm/calendar/workdays', { start: calc.from, n: calc.n, scope: scope.value || null })).date || ''; }
onMounted(async () => {
  const s = await get('/api/mdm/calendar/scopes');
  scopes.value = s.scopes;
  if (!scope.value && !s.default) scope.value = (s.scopes.find((x: any) => x.level === 'plant' && x.calendar) || {}).key || '';     // no default calendar: start from a plant that has one
  load();
});
</script>

<style scoped>
.csum { grid-template-columns: repeat(5, minmax(0, 1fr)); }
@media (max-width: 1023px) { .csum { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.cal { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); padding: 0; overflow: hidden; margin-top: 8px; }
.wh { padding: 6px 8px; font-weight: 600; background: var(--hm-surface-2); border-bottom: 1px solid var(--hm-border); font-size: var(--hm-fs-xs); }
.day { min-height: 96px; border-right: 1px solid var(--hm-hairline); border-bottom: 1px solid var(--hm-hairline); padding: 4px 6px; overflow: hidden; font-size: 12px; }
.day.out { background: var(--hm-surface-2); } .day.off { background: var(--hm-surface-2); color: var(--hm-text-2); }
.day.today .dn { color: var(--hm-setup); font-weight: 700; }
.top { display: flex; justify-content: space-between; } .h { color: var(--hm-text-2); }
.rs { min-height: 16px; color: var(--hm-text-2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.sh { display: flex; flex-wrap: wrap; gap: 3px; margin-top: 2px; } .chip { padding: 0 5px; border-radius: 4px; background: var(--hm-run-soft); color: var(--hm-run-ink); font-size: 11px; }
.ex { color: var(--hm-setup-ink); margin-top: 2px; }
.k-holiday, .k-exc_off, .k-dayoff { background: var(--hm-fault-soft) !important; } .k-makeup, .k-exc_work { background: var(--hm-setup-soft) !important; }
.k-half, .k-exc_hours, .k-exc_shift, .k-exc_maint { background: var(--hm-idle-soft) !important; }
.legend { display: flex; flex-wrap: wrap; gap: 6px; margin-top: var(--hm-gap); } .legend .k { font-size: 11px; padding: 1px 6px; border-radius: 4px; border: 1px solid var(--hm-hairline); }
.calc { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; } .sep { width: 18px; }
@media (max-width: 700px) { .day { min-height: 64px; } .sh, .mt, .ex { display: none; } }
</style>
