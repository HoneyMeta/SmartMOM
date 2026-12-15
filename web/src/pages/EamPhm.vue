<template>
  <div class="page" data-test="eam-phm">
    <HmPageHead :title="$t('eamPhm.title')" :sub="$t('eamPhm.sub')">
      <el-button @click="router.push('/e/phm_prediction')"><el-icon><TrendCharts /></el-icon>{{ $t('eamPhm.predictions') }}</el-button>
      <el-button @click="router.push('/e/phm_case')"><el-icon><Warning /></el-icon>{{ $t('eamPhm.cases') }}</el-button>
      <el-button @click="load"><el-icon><Refresh /></el-icon></el-button>
    </HmPageHead>
    <el-tabs v-model="tab" data-test="phm-tabs" @tab-change="onTab">
      <!-- health assessment -->
      <el-tab-pane name="health" :label="$t('eamPhm.tHealth')">
        <div class="grid g5">
          <HmKpi v-for="g in GRADES" :key="g" :label="$t(`eamPhm.g_${g}`)" :value="d.health ? d.health.counts[g] || 0 : null" format="int" :status="gradeTone(g)" :loading="!d.health" />
        </div>
        <HmToolbar class="mt-s"><el-input v-model="q" size="small" clearable style="width: 220px" :placeholder="$t('eamPhm.search')" @change="load" /></HmToolbar>
        <HmCard flush class="mt-s">
          <el-table :data="d.health?.items || []" size="small" v-loading="busy" data-test="phm-health" @row-click="openDetail">
            <el-table-column prop="code" :label="$t('eamPhm.code')" width="90" />
            <el-table-column prop="name" :label="$t('eamPhm.name')" min-width="130" />
            <el-table-column prop="workshop" :label="$t('eamPhm.workshop')" width="110" />
            <el-table-column :label="$t('eamPhm.score')" width="80" align="right"><template #default="{ row }"><b class="hm-num" :class="'g-' + row.grade">{{ fmtNum(row.score, 1) }}</b></template></el-table-column>
            <el-table-column :label="$t('eamPhm.grade')" width="80"><template #default="{ row }"><HmTag :tone="gradeTone(row.grade)">{{ $t(`eamPhm.g_${row.grade}`) }}</HmTag></template></el-table-column>
            <el-table-column :label="$t('eamPhm.risk')" width="70"><template #default="{ row }"><HmTag :tone="riskTone(row.risk)">{{ $t(`eamPhm.r_${row.risk}`) }}</HmTag></template></el-table-column>
            <el-table-column prop="criticality" :label="$t('eamPhm.crit')" width="70" align="center" />
            <el-table-column :label="$t('eamPhm.rul')" width="90" align="right"><template #default="{ row }"><span class="hm-num">{{ fmtNum(row.rul_days, 1) }}</span></template></el-table-column>
            <el-table-column prop="predictions" :label="$t('eamPhm.predN')" width="70" align="right" />
            <el-table-column prop="cases" :label="$t('eamPhm.caseN')" width="70" align="right" />
            <el-table-column :label="$t('eamPhm.trend')" width="110"><template #default="{ row }"><svg v-if="row.trend.length > 1" class="spark" viewBox="0 0 100 24" preserveAspectRatio="none"><polyline :points="spark(row.trend)" /></svg></template></el-table-column>
            <el-table-column :label="$t('eamPhm.deduct')" min-width="200" show-overflow-tooltip><template #default="{ row }">{{ row.deduct.map((x: any) => x.text).join('; ') }}</template></el-table-column>
            <el-table-column label="" width="90"><template #default="{ row }"><el-button link type="primary" size="small" @click.stop="toDegr(row.id)">{{ $t('eamPhm.degr') }}</el-button></template></el-table-column>
          </el-table>
        </HmCard>
        <p class="t3 small">{{ $t('eamPhm.healthNote') }}</p>
      </el-tab-pane>
      <!-- degradation analysis -->
      <el-tab-pane name="degradation" :label="$t('eamPhm.tDegr')">
        <HmToolbar>
          <el-select v-model="eq" size="small" filterable style="width: 240px" :placeholder="$t('eamPhm.pickEq')" data-test="phm-degr-eq" @change="load">
            <el-option v-for="e in eqList" :key="e.id" :label="`${e.code} ${e.name}`" :value="e.id" /></el-select>
          <el-segmented v-model="period" :options="[1, 7, 15, 30].map((x) => ({ label: x === 1 ? $t('eamPhm.today') : $t('eamPhm.lastDays', [x]), value: x }))" @change="load" />
        </HmToolbar>
        <HmCard flush class="mt-s">
          <el-table :data="d.degradation?.rows || []" size="small" v-loading="busy" highlight-current-row data-test="phm-degr" @current-change="(r: any) => (degRow = r)">
            <el-table-column prop="name" :label="$t('eamPhm.feature')" min-width="140" />
            <el-table-column prop="point" :label="$t('eamPhm.point')" width="150" />
            <el-table-column prop="unit" :label="$t('eamPhm.unit')" width="70" />
            <el-table-column :label="$t('eamPhm.current')" width="90" align="right"><template #default="{ row }"><span class="hm-num">{{ fmtNum(row.current, 3) }}</span></template></el-table-column>
            <el-table-column :label="$t('eamPhm.baseline')" width="90" align="right"><template #default="{ row }"><span class="hm-num">{{ fmtNum(row.baseline, 3) }}</span></template></el-table-column>
            <el-table-column :label="$t('eamPhm.deviation')" width="90" align="right"><template #default="{ row }"><span class="hm-num">{{ (row.deviation >= 0 ? '+' : '') + fmtPct(row.deviation) }}</span></template></el-table-column>
            <el-table-column :label="$t('eamPhm.judge')" width="90"><template #default="{ row }"><HmTag :tone="judgeTone(row.judge)">{{ $t(`eamPhm.j_${row.judge}`) }}</HmTag></template></el-table-column>
            <el-table-column prop="advice" :label="$t('eamPhm.advice')" min-width="200" />
          </el-table>
          <HmEmpty v-if="d.degradation && !d.degradation.rows.length" compact :title="$t('eamPhm.noDegr')" />
        </HmCard>
        <HmCard v-if="degRow" :title="`${degRow.name} · ${degRow.point}`" class="mt">
          <Chart :option="degOpt" :height="260" :ai="degRow.name" />
        </HmCard>
      </el-tab-pane>
      <!-- risk analysis -->
      <el-tab-pane name="risk" :label="$t('eamPhm.tRisk')">
        <div class="grid split">
          <HmCard :title="$t('eamPhm.matrix')" flush>
            <el-table :data="d.risk?.matrix || []" size="small" data-test="phm-matrix">
              <el-table-column prop="workshop" :label="$t('eamPhm.workshop')" min-width="120" />
              <el-table-column v-for="k in ['high', 'mid', 'low']" :key="k" :label="$t(`eamPhm.r_${k}`)" width="80" align="right">
                <template #default="{ row }"><span class="cell" :class="'c-' + k + (row[k] ? '' : ' z')">{{ row[k] }}</span></template></el-table-column>
            </el-table>
            <p class="t3 small pad">{{ $t('eamPhm.riskNote') }}</p>
          </HmCard>
          <HmCard flush>
            <el-table :data="d.risk?.rows || []" size="small" v-loading="busy" max-height="560" data-test="phm-risk" @row-click="openDetail">
              <el-table-column prop="code" :label="$t('eamPhm.code')" width="90" />
              <el-table-column prop="name" :label="$t('eamPhm.name')" min-width="130" />
              <el-table-column prop="workshop" :label="$t('eamPhm.workshop')" width="110" />
              <el-table-column prop="criticality" :label="$t('eamPhm.crit')" width="70" align="center" />
              <el-table-column :label="$t('eamPhm.score')" width="80" align="right"><template #default="{ row }"><span class="hm-num">{{ fmtNum(row.score, 1) }}</span></template></el-table-column>
              <el-table-column :label="$t('eamPhm.risk')" width="70"><template #default="{ row }"><HmTag :tone="riskTone(row.risk)">{{ $t(`eamPhm.r_${row.risk}`) }}</HmTag></template></el-table-column>
              <el-table-column prop="cases" :label="$t('eamPhm.caseN')" width="70" align="right" />
              <el-table-column prop="predictions" :label="$t('eamPhm.predN')" width="70" align="right" />
            </el-table>
          </HmCard>
        </div>
      </el-tab-pane>
      <!-- data health -->
      <el-tab-pane name="data" :label="$t('eamPhm.tData')">
        <HmToolbar>
          <el-select v-model="dEq" size="small" clearable filterable style="width: 220px" :placeholder="$t('eamPhm.allEq')" @change="load">
            <el-option v-for="e in eqList" :key="e.id" :label="`${e.code} ${e.name}`" :value="e.id" /></el-select>
          <el-segmented v-model="hours" :options="[24, 72, 168].map((x) => ({ label: $t('eamPhm.lastHours', [x]), value: x }))" @change="load" />
          <span v-for="k in ['good', 'warn', 'bad']" :key="k" class="small"><HmTag :tone="k === 'good' ? 'ok' : k === 'warn' ? 'warn' : 'bad'">{{ $t(`eamPhm.d_${k}`) }} {{ d.data?.counts?.[k] || 0 }}</HmTag></span>
        </HmToolbar>
        <HmCard flush class="mt-s">
          <el-table :data="d.data?.rows || []" size="small" v-loading="busy" max-height="600" data-test="phm-data">
            <el-table-column prop="equipment" :label="$t('eamPhm.code')" width="90" />
            <el-table-column prop="point" :label="$t('eamPhm.point')" min-width="150" show-overflow-tooltip />
            <el-table-column :label="$t('eamPhm.period')" width="80" align="right"><template #default="{ row }">{{ fmtNum(row.period_s, 1) }}</template></el-table-column>
            <el-table-column :label="$t('eamPhm.expected')" width="80" align="right"><template #default="{ row }">{{ row.expected ?? '—' }}</template></el-table-column>
            <el-table-column prop="received" :label="$t('eamPhm.received')" width="80" align="right" />
            <el-table-column :label="$t('eamPhm.completeness')" width="90" align="right"><template #default="{ row }"><span class="hm-num">{{ fmtPct(row.completeness) }}</span></template></el-table-column>
            <el-table-column :label="$t('eamPhm.maxGap')" width="90" align="right"><template #default="{ row }">{{ fmtNum(row.max_gap_s, 0) }}</template></el-table-column>
            <el-table-column :label="$t('eamPhm.skew')" width="80" align="right"><template #default="{ row }">{{ fmtNum(row.skew_s, 1) }}</template></el-table-column>
            <el-table-column :label="$t('eamPhm.last')" width="140"><template #default="{ row }">{{ String(row.last || '—').slice(0, 16) }}</template></el-table-column>
            <el-table-column :label="$t('eamPhm.quality')" width="80"><template #default="{ row }"><HmTag :tone="row.status === 'good' ? 'ok' : row.status === 'warn' ? 'warn' : 'bad'">{{ $t(`eamPhm.d_${row.status}`) }}</HmTag></template></el-table-column>
            <el-table-column :label="$t('eamPhm.usable')" width="80"><template #default="{ row }">{{ row.usable ? $t('eamPhm.yes') : $t('eamPhm.no') }}</template></el-table-column>
            <el-table-column :label="$t('eamPhm.issues')" min-width="180" show-overflow-tooltip><template #default="{ row }">{{ row.issues.join('; ') }}</template></el-table-column>
          </el-table>
        </HmCard>
        <p v-if="d.data?.rows?.length" class="t3 small">{{ d.data.rows[0].scoring }}</p>
      </el-tab-pane>
      <!-- model evaluation (backtest) -->
      <el-tab-pane name="evaluation" :label="$t('eamPhm.tEval')">
        <HmToolbar><el-segmented v-model="months" :options="[3, 6, 12].map((x) => ({ label: $t('eamPhm.lastMonths', [x]), value: x }))" @change="load" /></HmToolbar>
        <HmCard flush class="mt-s">
          <el-table :data="d.evaluation?.rows || []" size="small" v-loading="busy" data-test="phm-eval">
            <el-table-column prop="code" :label="$t('eamPhm.code')" width="90" />
            <el-table-column prop="name" :label="$t('eamPhm.model')" min-width="160" />
            <el-table-column prop="version" :label="$t('eamPhm.version')" width="60" />
            <el-table-column prop="algo" :label="$t('eamPhm.algo')" width="110" />
            <el-table-column prop="instances" :label="$t('eamPhm.instances')" width="70" align="right" />
            <el-table-column prop="events" :label="$t('eamPhm.events')" width="70" align="right" />
            <el-table-column prop="hit" :label="$t('eamPhm.hit')" width="60" align="right" />
            <el-table-column prop="false" :label="$t('eamPhm.falseN')" width="60" align="right" />
            <el-table-column prop="miss" :label="$t('eamPhm.miss')" width="60" align="right" />
            <el-table-column prop="pending" :label="$t('eamPhm.pending')" width="60" align="right" />
            <el-table-column :label="$t('eamPhm.precision')" width="80" align="right"><template #default="{ row }">{{ fmtPct(row.precision) }}</template></el-table-column>
            <el-table-column :label="$t('eamPhm.recall')" width="80" align="right"><template #default="{ row }">{{ fmtPct(row.recall) }}</template></el-table-column>
            <el-table-column :label="$t('eamPhm.lead')" width="90" align="right"><template #default="{ row }">{{ fmtNum(row.lead_days, 1) }}</template></el-table-column>
            <el-table-column :label="$t('eamPhm.verdict')" width="100"><template #default="{ row }"><HmTag :tone="row.verdict === 'pass' ? 'ok' : row.verdict === 'fail' ? 'bad' : 'neutral'">{{ $t(`eamPhm.v_${row.verdict}`) }}</HmTag></template></el-table-column>
          </el-table>
        </HmCard>
        <HmCard v-if="d.evaluation" :title="$t('eamPhm.report')" class="mt"><pre class="report" data-test="phm-eval-report">{{ d.evaluation.report }}</pre></HmCard>
      </el-tab-pane>
      <!-- spare demand forecast -->
      <el-tab-pane name="spares" :label="$t('eamPhm.tSpares')">
        <HmToolbar>
          <el-segmented v-model="days" :options="[30, 60, 90, 180].map((x) => ({ label: $t('eamPhm.nextDays', [x]), value: x }))" @change="load" />
          <el-button size="small" type="primary" data-test="phm-push" @click="act('/api/phm/spares/push')">{{ $t('eamPhm.push') }}</el-button>
          <el-button size="small" @click="act('/api/phm/spares/notify')">{{ $t('eamPhm.notify') }}</el-button>
        </HmToolbar>
        <HmCard flush class="mt-s">
          <el-table :data="d.spares?.rows || []" size="small" v-loading="busy" data-test="phm-spares">
            <el-table-column :label="$t('eamPhm.spare')" min-width="150"><template #default="{ row }">{{ row.spare }} <span class="t3 hm-mono small">{{ row.spare_code || '' }}</span></template></el-table-column>
            <el-table-column :label="$t('eamPhm.source')" width="90"><template #default="{ row }">{{ $t(`eamPhm.s_${row.source}`) }}</template></el-table-column>
            <el-table-column prop="source_no" :label="$t('eamPhm.sourceNo')" width="120" />
            <el-table-column prop="equipment" :label="$t('eamPhm.code')" width="80" />
            <el-table-column prop="part" :label="$t('eamPhm.part')" width="110" />
            <el-table-column :label="$t('eamPhm.rul')" width="80" align="right"><template #default="{ row }">{{ fmtNum(row.rul_days, 1) }}</template></el-table-column>
            <el-table-column prop="need_at" :label="$t('eamPhm.needAt')" width="100" />
            <el-table-column prop="cum" :label="$t('eamPhm.cum')" width="70" align="right" />
            <el-table-column prop="stock" :label="$t('eamPhm.stock')" width="70" align="right" />
            <el-table-column prop="safety" :label="$t('eamPhm.safety')" width="70" align="right" />
            <el-table-column prop="lead_days" :label="$t('eamPhm.leadDays')" width="80" align="right" />
            <el-table-column :label="$t('eamPhm.risk')" width="70"><template #default="{ row }"><HmTag :tone="riskTone(row.risk)">{{ $t(`eamPhm.r_${row.risk}`) }}</HmTag></template></el-table-column>
            <el-table-column prop="suggestion" :label="$t('eamPhm.suggestion')" min-width="220" />
          </el-table>
          <HmEmpty v-if="d.spares && !d.spares.rows.length" compact :title="$t('eamPhm.noSpares')" />
        </HmCard>
        <p class="t3 small">{{ $t('eamPhm.sparesNote') }}</p>
      </el-tab-pane>
      <!-- value tracking -->
      <el-tab-pane name="value" :label="$t('eamPhm.tValue')">
        <HmToolbar><el-segmented v-model="months" :options="[3, 6, 12].map((x) => ({ label: $t('eamPhm.lastMonths', [x]), value: x }))" @change="load" /></HmToolbar>
        <div class="grid g4 mt-s">
          <HmKpi :label="$t('eamPhm.closedCases')" :value="d.value?.total.cases" format="int" :loading="!d.value" />
          <HmKpi :label="$t('eamPhm.avoidedCases')" :value="d.value?.total.avoided_cases" format="int" status="ok" :loading="!d.value" />
          <HmKpi :label="$t('eamPhm.avoidedH')" :value="d.value?.total.hours" :digits="1" unit="h" :loading="!d.value" />
          <HmKpi :label="$t('eamPhm.avoidedLoss')" :value="d.value?.total.loss" :digits="0" :loading="!d.value" />
        </div>
        <div class="grid half mt">
          <HmCard :title="$t('eamPhm.strategy')" flush>
            <el-table :data="strategyRows" size="small" data-test="phm-strategy">
              <el-table-column :label="$t('eamPhm.strategyKind')" min-width="150"><template #default="{ row }">{{ $t(`eamPhm.st_${row.k}`) }}</template></el-table-column>
              <el-table-column prop="count" :label="$t('eamPhm.orders')" width="70" align="right" />
              <el-table-column :label="$t('eamPhm.avgDown')" width="100" align="right"><template #default="{ row }">{{ fmtNum(row.avg_downtime_h, 2) }}</template></el-table-column>
              <el-table-column :label="$t('eamPhm.avgCost')" width="90" align="right"><template #default="{ row }">{{ fmtNum(row.avg_cost, 0) }}</template></el-table-column>
              <el-table-column :label="$t('eamPhm.totalCost')" width="90" align="right"><template #default="{ row }">{{ fmtNum(row.total_cost, 0) }}</template></el-table-column>
            </el-table>
          </HmCard>
          <HmCard :title="$t('eamPhm.byEq')" flush>
            <el-table :data="d.value?.by_equipment || []" size="small">
              <el-table-column prop="equipment" :label="$t('eamPhm.code')" min-width="90" />
              <el-table-column prop="cases" :label="$t('eamPhm.caseN')" width="70" align="right" />
              <el-table-column prop="hours" :label="$t('eamPhm.avoidedH')" width="110" align="right" />
              <el-table-column :label="$t('eamPhm.avoidedLoss')" width="120" align="right"><template #default="{ row }">{{ fmtNum(row.loss, 0) }}</template></el-table-column>
            </el-table>
          </HmCard>
        </div>
        <HmCard :title="$t('eamPhm.caseList')" flush class="mt">
          <el-table :data="d.value?.cases || []" size="small" data-test="phm-value-cases">
            <el-table-column prop="code" :label="$t('eamPhm.caseNo')" width="120"><template #default="{ row }"><el-button link type="primary" size="small" @click="router.push(`/e/phm_case?id=${row.id}`)">{{ row.code }}</el-button></template></el-table-column>
            <el-table-column prop="equipment" :label="$t('eamPhm.code')" width="80" />
            <el-table-column :label="$t('eamPhm.conclusion')" width="150"><template #default="{ row }">{{ $t(`eamPhm.c_${row.conclusion || 'watch'}`) }}</template></el-table-column>
            <el-table-column prop="hours" :label="$t('eamPhm.avoidedH')" width="100" align="right" />
            <el-table-column :label="$t('eamPhm.rate')" width="100" align="right"><template #default="{ row }">{{ fmtNum(row.rate, 0) }}</template></el-table-column>
            <el-table-column prop="rate_src" :label="$t('eamPhm.rateSrc')" min-width="150" show-overflow-tooltip />
            <el-table-column :label="$t('eamPhm.avoidedLoss')" width="110" align="right"><template #default="{ row }">{{ fmtNum(row.loss_avoided, 0) }}</template></el-table-column>
            <el-table-column prop="suggestion" :label="$t('eamPhm.sugNo')" width="120" />
            <el-table-column :label="$t('eamPhm.closedAt')" width="110"><template #default="{ row }">{{ String(row.closed_at || '').slice(0, 10) }}</template></el-table-column>
          </el-table>
        </HmCard>
        <p class="t3 small">{{ $t('eamPhm.valueNote') }}</p>
      </el-tab-pane>
    </el-tabs>

    <!-- single equipment health detail -->
    <el-drawer v-model="showDetail" size="760px" :title="det ? `${det.equipment.code} ${det.equipment.name}` : ''" data-test="phm-detail">
      <template v-if="det">
        <div class="grid g4">
          <HmKpi :label="$t('eamPhm.score')" :value="det.score" :digits="1" :status="gradeTone(det.grade)" :badge="$t(`eamPhm.g_${det.grade}`)" />
          <div class="tc" :class="'t-' + riskTone(det.risk)"><span class="t3 small">{{ $t('eamPhm.risk') }}</span><b>{{ $t(`eamPhm.r_${det.risk}`) }}</b></div>
          <div class="tc"><span class="t3 small">{{ $t('eamPhm.crit') }}</span><b>{{ det.criticality || '—' }}</b></div>
          <HmKpi :label="$t('eamPhm.rul')" :value="det.rul_days" :digits="1" :unit="$t('eamPhm.daysU')" />
        </div>
        <HmCard :title="$t('eamPhm.deduct')" class="mt" flush>
          <el-table :data="det.contributors" size="small">
            <el-table-column :label="$t('eamPhm.kind')" width="90"><template #default="{ row }">{{ $t(`eamPhm.dk_${row.kind}`) }}</template></el-table-column>
            <el-table-column prop="text" :label="$t('eamPhm.detail')" min-width="220" />
            <el-table-column prop="deduct" :label="$t('eamPhm.deductPts')" width="80" align="right" />
          </el-table>
        </HmCard>
        <HmCard v-if="det.trend.length > 1" :title="$t('eamPhm.trend30')" class="mt"><Chart :option="trendOpt" :height="200" :ai="$t('eamPhm.trend30')" /></HmCard>
        <HmCard :title="$t('eamPhm.instancesT')" class="mt" flush>
          <el-table :data="det.instances" size="small">
            <el-table-column prop="code" :label="$t('eamPhm.instNo')" width="80" />
            <el-table-column prop="model__label" :label="$t('eamPhm.model')" min-width="140" />
            <el-table-column prop="last_health" :label="$t('eamPhm.score')" width="70" align="right" />
            <el-table-column prop="last_rul_days" :label="$t('eamPhm.rul')" width="80" align="right" />
            <el-table-column prop="last_result" :label="$t('eamPhm.result')" min-width="200" show-overflow-tooltip />
          </el-table>
        </HmCard>
        <HmCard :title="$t('eamPhm.points')" class="mt" flush>
          <el-table :data="det.points" size="small" max-height="240">
            <el-table-column prop="name" :label="$t('eamPhm.point')" min-width="150" />
            <el-table-column :label="$t('eamPhm.value')" width="100" align="right"><template #default="{ row }"><span class="hm-num">{{ typeof row.value === 'number' ? fmtNum(row.value, 3) : row.value }}</span></template></el-table-column>
            <el-table-column prop="unit" :label="$t('eamPhm.unit')" width="70" />
            <el-table-column :label="$t('eamPhm.last')" width="130"><template #default="{ row }">{{ String(row.ts || '').slice(5, 19) }}</template></el-table-column>
          </el-table>
        </HmCard>
        <HmCard :title="$t('eamPhm.history')" class="mt" flush>
          <el-table :data="det.history" size="small" max-height="300">
            <el-table-column :label="$t('eamPhm.time')" width="110"><template #default="{ row }">{{ String(row.t || '').slice(0, 16) }}</template></el-table-column>
            <el-table-column :label="$t('eamPhm.kind')" width="80"><template #default="{ row }">{{ $t(`eamPhm.hk_${row.kind}`) }}</template></el-table-column>
            <el-table-column :label="$t('eamPhm.docNo')" width="120"><template #default="{ row }"><el-button v-if="row.code" link type="primary" size="small" @click="router.push(row.link)">{{ row.code }}</el-button></template></el-table-column>
            <el-table-column prop="text" :label="$t('eamPhm.detail')" min-width="200" show-overflow-tooltip />
          </el-table>
        </HmCard>
      </template>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { $t } from '../i18n';
import { computed, onMounted, reactive, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { ElMessage } from 'element-plus';
import { get, post } from '../api';
import Chart from '../components/Chart.vue';
import { CH } from '../design/chart';
import { fmtNum, fmtPct } from '../design/format';
import './aiActions';

const route = useRoute(), router = useRouter();
const GRADES = ['excellent', 'good', 'attention', 'poor', 'danger'];
const tab = ref(String(route.query.tab || 'health')), busy = ref(false), q = ref('');
const eq = ref<number | null>(route.query.equipment ? +route.query.equipment : null), dEq = ref<number | null>(null);
const period = ref(7), hours = ref(24), months = ref(12), days = ref(90);
const d = reactive<Record<string, any>>({});
const eqList = ref<any[]>([]);
const degRow = ref<any>(null), showDetail = ref(false), det = ref<any>(null);

const gradeTone = (g: string) => (g === 'excellent' || g === 'good' ? 'ok' : g === 'attention' ? 'warn' : g ? 'bad' : 'neutral') as any;
const riskTone = (r: string) => (r === 'high' ? 'bad' : r === 'mid' ? 'warn' : 'ok') as any;
const judgeTone = (j: string) => (j === 'normal' ? 'ok' : j === 'attention' ? 'neutral' : j === 'degrading' ? 'warn' : 'bad') as any;
function spark(vals: number[]) {
  const lo = Math.min(...vals, 0), hi = Math.max(...vals, 100), n = vals.length - 1;
  return vals.map((v, i) => `${(i / n) * 100},${24 - ((v - lo) / (hi - lo || 1)) * 22 - 1}`).join(' ');
}
async function ensureEq() {
  if (eqList.value.length) return;
  const h = d.health || (await get('/api/phm/health'));
  d.health = h;
  eqList.value = h.items;
  if (!eq.value) eq.value = (h.items.find((x: any) => x.predictions) || h.items[0])?.id ?? null;
}
async function load() {
  busy.value = true;
  try {
    const t = tab.value;
    if (t === 'health') { d.health = await get('/api/phm/health' + (q.value ? '?q=' + encodeURIComponent(q.value) : '')); if (!q.value) eqList.value = d.health.items; }
    else if (t === 'degradation') {
      await ensureEq();
      if (eq.value) { d.degradation = await get(`/api/phm/degradation?equipment=${eq.value}&period=${period.value}`); degRow.value = d.degradation.rows[0] || null; }
    } else if (t === 'risk') d.risk = await get('/api/phm/risk');
    else if (t === 'data') { await ensureEq(); d.data = await get(`/api/phm/data_health?hours=${hours.value}${dEq.value ? '&equipment=' + dEq.value : ''}`); }
    else if (t === 'evaluation') d.evaluation = await get(`/api/phm/evaluation?months=${months.value}`);
    else if (t === 'spares') d.spares = await get(`/api/phm/spares?days=${days.value}`);
    else if (t === 'value') d.value = await get(`/api/phm/value?months=${months.value}`);
  } finally { busy.value = false; }
}
function onTab() { router.replace({ query: { ...route.query, tab: tab.value } }); load(); }
watch(() => route.query.tab, (v) => { if (v && v !== tab.value) { tab.value = String(v); load(); } });
function toDegr(id: number) { eq.value = id; tab.value = 'degradation'; onTab(); }
async function openDetail(row: any) {
  det.value = await get(`/api/phm/health/${row.id}`);
  showDetail.value = true;
}
async function act(url: string) {
  const r = await post(url, { days: days.value });
  ElMessage.success(r.msg);
}
const strategyRows = computed(() => (d.value ? ['predictive', 'corrective'].map((k) => ({ k, ...d.value.strategy[k] })) : []));
const degOpt = computed(() => {
  const r = degRow.value; if (!r) return {};
  return {
    tooltip: { trigger: 'axis' }, xAxis: { type: 'category', data: r.series.map((x: any) => x.t.slice(5)) }, yAxis: { type: 'value', scale: true, name: r.unit || '' },
    series: [{ type: 'line', name: r.name, data: r.series.map((x: any) => x.v), smooth: true, showSymbol: false,
      markLine: { symbol: 'none', data: [{ yAxis: r.baseline, name: $t('eamPhm.baseline'), lineStyle: { color: CH.ref, type: 'dashed' }, label: { formatter: $t('eamPhm.baseline') } }] } }],
  };
});
const trendOpt = computed(() => {
  const t = det.value?.trend || [];
  return { tooltip: { trigger: 'axis' }, xAxis: { type: 'category', data: t.map((x: any) => String(x.t).slice(5, 16)) }, yAxis: { type: 'value', min: 0, max: 100 },
    series: [{ type: 'line', name: $t('eamPhm.score'), data: t.map((x: any) => x.s), showSymbol: false, areaStyle: { opacity: 0.08 } }] };
});
onMounted(load);
</script>

<style scoped>
.g5 { grid-template-columns: repeat(5, minmax(0, 1fr)); }
.g4 { grid-template-columns: repeat(4, minmax(0, 1fr)); }
@media (max-width: 1000px) { .g5, .g4 { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.split { grid-template-columns: minmax(0, 1fr) minmax(0, 1.6fr); align-items: start; }
@media (max-width: 1279px) { .split { grid-template-columns: minmax(0, 1fr); } }
.spark { width: 96px; height: 24px; }
.spark polyline { fill: none; stroke: var(--hm-primary, #1463d6); stroke-width: 1.4; vector-effect: non-scaling-stroke; }
.g-poor, .g-danger { color: var(--hm-fault); }
.g-attention { color: var(--hm-idle); }
.cell { display: inline-block; min-width: 34px; padding: 2px 8px; border-radius: 6px; text-align: center; font-weight: 600; }
.c-high { background: rgba(220, 43, 43, .14); color: var(--hm-fault); }
.c-mid { background: rgba(217, 154, 22, .16); color: #9a6a00; }
.c-low { background: rgba(21, 163, 74, .12); color: #0f7a37; }
.cell.z { background: transparent; color: var(--hm-text-3); font-weight: 400; }
.pad { padding: 0 12px 8px; }
.half { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); align-items: start; }
@media (max-width: 1279px) { .half { grid-template-columns: minmax(0, 1fr); } }
.tc { display: flex; flex-direction: column; justify-content: space-between; gap: 8px; padding: 14px 16px; border-radius: 10px; background: var(--hm-surface, #fff);
  border: 1px solid var(--hm-border, #e5e9f0); }
.tc b { font-size: 28px; line-height: 1.1; }
.tc.t-bad b { color: var(--hm-fault); } .tc.t-warn b { color: #b07a00; } .tc.t-ok b { color: #0f7a37; }
.report { white-space: pre-wrap; margin: 0; font-family: inherit; font-size: 13px; line-height: 1.7; }
</style>
