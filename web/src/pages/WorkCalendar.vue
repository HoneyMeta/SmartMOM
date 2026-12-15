<template>
  <div class="page" data-test="work-calendar">
    <HmPageHead :title="$t('workCal.title')" :sub="$t('workCal.sub')">
      <el-button type="primary" data-test="cal-new" @click="router.push('/e/cal_event?new=1')"><el-icon><Plus /></el-icon>{{ $t('workCal.new') }}</el-button>
    </HmPageHead>
    <div class="grid">
      <HmCard flush>
        <el-calendar v-model="day" data-test="cal-month">
          <template #date-cell="{ data }">
            <div class="dc"><div class="dn">{{ data.day.slice(8) }}</div>
              <div v-for="e in byDay[data.day] || []" :key="e.kind + e.id" class="ev" :class="e.kind" :title="e.title">{{ e.title }}</div></div>
          </template>
        </el-calendar>
      </HmCard>
      <HmCard :title="dayLabel">
        <HmEmpty v-if="!(byDay[dayKey] || []).length" compact :title="$t('workCal.free')" />
        <div v-for="e in byDay[dayKey] || []" :key="e.kind + e.id" class="li" @click="router.push(e.link)">
          <HmTag :tone="e.kind === 'event' ? 'primary' : e.kind === 'approval' ? 'amber' : 'bad'">{{ KIND[e.kind] }}</HmTag>
          <div><b>{{ e.title }}</b><div class="small muted">{{ e.all_day ? $t('workCal.allDay') : (e.start || '').slice(11, 16) + (e.end ? ' – ' + e.end.slice(11, 16) : '') }} {{ e.location }}</div></div>
        </div>
      </HmCard>
    </div>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
// Personal calendar: my events and invitations, approvals waiting for me (due), maintenance windows.
import { computed, ref, watch } from 'vue';
import { useRouter } from 'vue-router';
import { get } from '../api';

const router = useRouter();
const day = ref(new Date()), items = ref<any[]>([]);
const KIND: Record<string, string> = { event: $t('workCal.event'), approval: $t('workCal.approval'), maint: $t('workCal.maint') };
const pad = (n: number) => String(n).padStart(2, '0');
const key = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const dayKey = computed(() => key(day.value));
const dayLabel = computed(() => dayKey.value);
const byDay = computed(() => {
  const m: Record<string, any[]> = {};
  for (const e of items.value) (m[(e.start || '').slice(0, 10)] ||= []).push(e);
  return m;
});
async function load() {
  const d = day.value, s = new Date(d.getFullYear(), d.getMonth() - 1, 20), e = new Date(d.getFullYear(), d.getMonth() + 1, 12);
  items.value = (await get(`/api/sysadmin/calendar?start=${key(s)}&end=${key(e)}`)).items;
}
let lastMonth = '';
watch(day, (d) => { const m = key(d).slice(0, 7); if (m !== lastMonth) { lastMonth = m; load(); } }, { immediate: true });
</script>

<style scoped>
.grid { display: grid; grid-template-columns: minmax(0, 2fr) minmax(260px, 1fr); gap: var(--hm-gap); align-items: start; }
@media (max-width: 1000px) { .grid { grid-template-columns: 1fr; } }
.dc { height: 100%; overflow: hidden; } .dn { font-size: var(--hm-fs-xs); color: var(--hm-text-3); }
.ev { font-size: 11px; line-height: 16px; border-radius: 3px; padding: 0 4px; margin-top: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; background: var(--hm-primary-soft); }
.ev.approval { background: rgba(217, 130, 43, .15); } .ev.maint { background: rgba(220, 38, 38, .12); }
.li { display: flex; gap: 8px; align-items: flex-start; padding: 6px 0; border-top: 1px solid var(--hm-hairline); cursor: pointer; }
</style>
