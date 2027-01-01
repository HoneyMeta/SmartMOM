<template>
  <div class="page" v-if="E">
    <HmPageHead :title="navTitle || E.label" :sub="`${E.module_label || E.module}${E.internal ? $t('entityPage.recordedAutomatically') : ''}`">
      <template #meta><HmTag tone="neutral" class="hm-num" data-test="ent-total">{{ $t('entityPage.n0Records', [total]) }}</HmTag></template>
    </HmPageHead>
    <HmToolbar data-tour="ent-toolbar">
      <el-input v-model="q" :placeholder="$t('entityPage.searchNoName')" clearable class="ent-q" data-tour="ent-search" @change="load(1)"><template #prefix><el-icon><Search /></el-icon></template></el-input>
      <el-select v-for="f in enumFilters" :key="f.name" v-model="filters[f.name]" :placeholder="f.label" clearable class="ent-f" data-tour="ent-filters" @change="load(1)">
        <el-option v-for="[k, v] in enumOpts(f, filters[f.name])" :key="k" :label="v" :value="k" />
      </el-select>
      <el-button v-if="hasFilter" link type="primary" @click="clearFilters">{{ $t('entityPage.clearFilters') }}</el-button>
      <template #right>
        <el-tooltip :content="$t('common.refresh')" placement="bottom"><el-button :aria-label="$t('common.refresh')" @click="load()"><el-icon><Refresh /></el-icon></el-button></el-tooltip>
        <el-dropdown trigger="click" data-test="ent-views" @command="onView">
          <el-button>{{ curView ? curView.name : $t('entityPage.views') }}<el-icon class="el-icon--right"><ArrowDown /></el-icon></el-button>
          <template #dropdown><el-dropdown-menu>
            <el-dropdown-item v-for="v in views" :key="v.id" :command="v">{{ v.name }}<span v-if="v.shared" class="muted small"> · {{ $t('entityPage.shared') }}</span></el-dropdown-item>
            <el-dropdown-item :divided="!!views.length" command="__save">{{ $t('entityPage.saveView') }}</el-dropdown-item>
            <el-dropdown-item v-if="curView" command="__clear">{{ $t('entityPage.clearView') }}</el-dropdown-item>
            <el-dropdown-item v-if="curView" command="__delete">{{ $t('entityPage.deleteView') }}</el-dropdown-item>
            <el-dropdown-item divided command="__widths" data-test="ent-reset-widths">{{ $t('entityPage.resetWidths') }}</el-dropdown-item>
          </el-dropdown-menu></template>
        </el-dropdown>
        <template v-if="!sysScheme">
          <el-button v-if="!E.internal && canDo('update') && picked.length" data-test="ent-batch" @click="openBatch">{{ $t('entityPage.batchEdit0', [picked.length]) }}</el-button>
          <el-button v-for="t in tools" :key="t.key" :data-test="'ent-tool-' + t.key" @click="runTool(t)">{{ t.label }}</el-button>
          <el-button data-tour="ent-export" @click="exportCsv"><el-icon><Download /></el-icon>{{ $t('common.export') }}</el-button>
          <el-button v-if="!E.internal && canDo('create')" type="primary" data-tour="ent-add" @click="openForm()"><el-icon><Plus /></el-icon>{{ $t('entityPage.new') }}</el-button>
        </template>
        <!-- "By system" scheme: its own toolbar order (query / add / copy / edit / delete / import / export / print), acting on the ticked rows -->
        <template v-else>
          <el-button data-test="ent-sys-query" @click="load(1)"><el-icon><Search /></el-icon>{{ $t('docWord.query') }}</el-button>
          <el-button v-if="!E.internal && canDo('create')" type="primary" data-tour="ent-add" data-test="ent-sys-add" @click="openForm()"><el-icon><Plus /></el-icon>{{ $t('docWord.add') }}</el-button>
          <el-button v-if="!E.internal && canDo('create')" :disabled="picked.length !== 1" data-test="ent-sys-copy" @click="copyRow(picked[0])">{{ $t('docWord.copy') }}</el-button>
          <el-button v-if="!E.internal && canDo('update')" :disabled="picked.length !== 1" data-test="ent-sys-edit" @click="openForm(picked[0])"><el-icon><Edit /></el-icon>{{ $t('docWord.edit') }}</el-button>
          <el-button v-if="!E.internal && canDo('delete')" :disabled="!picked.length" data-test="ent-sys-delete" @click="removePicked"><el-icon><Delete /></el-icon>{{ $t('docWord.delete') }}</el-button>
          <el-button v-if="importer" data-test="ent-sys-import" @click="router.push('/impl/import?importer=' + importer)">{{ $t('docWord.import') }}</el-button>
          <el-button data-tour="ent-export" data-test="ent-sys-export" @click="exportCsv"><el-icon><Download /></el-icon>{{ $t('docWord.export') }}</el-button>
          <el-button v-if="!E.internal" :disabled="picked.length !== 1" data-test="ent-sys-print" @click="printRow(picked[0])"><el-icon><Printer /></el-icon>{{ $t('docWord.print') }}</el-button>
          <el-button v-if="!E.internal && canDo('update') && picked.length > 1" data-test="ent-batch" @click="openBatch">{{ $t('entityPage.batchEdit0', [picked.length]) }}</el-button>
          <el-button v-for="t in tools" :key="t.key" :data-test="'ent-tool-' + t.key" @click="runTool(t)">{{ t.label }}</el-button>
        </template>
      </template>
    </HmToolbar>
    <div v-if="E.tabs?.length" class="ent-tabs" role="tablist" data-test="ent-tabs">
      <button v-for="t in E.tabs" :key="t.key" type="button" role="tab" :aria-selected="tab === t.key" :class="{ on: tab === t.key }" :data-test="'ent-tab-' + t.key"
        @click="pickTab(t.key)">{{ t.label }}<span v-if="tabN[t.key] !== undefined" class="n hm-num">{{ tabN[t.key] }}</span></button>
    </div>
    <div class="hm-card ent-card" data-tour="ent-table">
      <el-table :key="tableN" :data="rows" v-loading="loading" v-ai-rows="aiRows" stripe highlight-current-row @row-click="openDetail" @sort-change="onSort" @selection-change="(v: any[]) => (picked = v)" style="width:100%" :height="tableH">
        <el-table-column v-if="!E.internal && (canDo('update') || sysScheme)" type="selection" width="38" fixed="left" />
        <template #empty><HmEmpty compact :icon="hasFilter ? 'search' : 'data'" :title="hasFilter ? $t('adminAudit.noMatchingRecords') : $t('entityPage.no0Yet', [E.label])" :desc="hasFilter ? $t('entityPage.tryAnotherKeywordOrClear') : (!E.internal && canDo('create') ? $t('entityPage.clickNewAtTheTop') : '')" /></template>
        <el-table-column v-for="f in cols" :key="f.name" :prop="f.name" :label="f.label" :sortable="'custom'" :min-width="colWidth(f)" :align="f.t === 'int' || f.t === 'float' ? 'right' : undefined"
          :class-name="f.t === 'int' || f.t === 'float' ? 'is-num' : ''" :show-overflow-tooltip="f.t === 'str' || f.t === 'ref' || f.t === undefined || (f.t === 'enum' && !isPill(f))">
          <template #default="{ row }"><Cell :f="f" :row="row" /></template>
        </el-table-column>
      </el-table>
      <div class="ent-pg">
        <el-pagination v-model:current-page="page" v-model:page-size="size" :total="total" :page-sizes="[20, 50, 100, 200]" layout="total, sizes, prev, pager, next"
          @current-change="load()" @size-change="load(1)" />
      </div>
    </div>

    <!-- Detail -->
    <el-drawer v-model="drawer" :size="drawerSize" :title="detailTitle" destroy-on-close>
      <template v-if="detail">
        <div class="acts" data-tour="ent-actions">
          <el-button v-for="(lab, a) in acts(E.name, detail.item)" :key="a" type="primary" plain size="small" @click="doAction(E.name, detail.item, a as string, lab)" :disabled="!can(actPerm(E.name, a as string))">{{ lab }}</el-button>
          <el-button v-if="E.name === 'insp_record' && canDo('update')" size="small" type="primary" plain data-tour="ent-insp-values" @click="openValues">{{ $t('entityPage.enterInspectionValues') }}</el-button>
          <el-button v-if="E.name === 'part' || (detail.item?.sn && E.name !== 'part')" size="small" @click="router.push('/trace?sn=' + detail.item?.sn)">{{ $t('common.traceability') }}</el-button>
          <el-button v-if="E.name === 'work_order'" size="small" @click="router.push('/production/gantt')">{{ $t('entityPage.schedulingGantt') }}</el-button>
          <el-button v-if="E.name === 'equipment'" size="small" @click="router.push('/equipment/oee?eid=' + detail.item.id)">OEE</el-button>
          <el-button v-if="aiOn('ask')" size="small" @click="askAI" data-test="ask-ai"><el-icon><MagicStick /></el-icon>{{ $t('entityPage.askAi') }}</el-button>
          <DocFlow v-if="!E.internal" :entity="E.name" :id="detail.item.id" @changed="refreshDetail" />
          <el-dropdown trigger="click" data-test="ent-print" @command="(t: any) => printIt(t)">
            <el-button size="small"><el-icon><Printer /></el-icon>{{ $t('entityPage.print') }}</el-button>
            <template #dropdown><el-dropdown-menu>
              <el-dropdown-item v-for="t in printTpls" :key="t.id" :command="t">{{ t.name }}<span v-if="t.is_default" class="muted small"> · {{ $t('entityPage.default') }}</span></el-dropdown-item>
              <el-dropdown-item :divided="!!printTpls.length" :command="null">{{ $t('entityPage.printPlain') }}</el-dropdown-item>
            </el-dropdown-menu></template>
          </el-dropdown>
          <RecordHistory v-if="!E.internal" :entity="E.name" :id="detail.item.id" :title="labelOf(detail.item)" />
          <span class="grow" />
          <el-button v-if="!E.internal && canDo('create')" size="small" data-test="ent-copy" @click="copyRow(detail.item)"><el-icon><CopyDocument /></el-icon>{{ $t('common.copy') }}</el-button>
          <el-button v-if="!E.internal && canDo('update')" size="small" @click="openForm(detail.item)"><el-icon><Edit /></el-icon>{{ $t('entityPage.edit') }}</el-button>
          <el-popconfirm v-if="!E.internal && canDo('delete')" :title="$t('entityPage.deleteThisRecord')" @confirm="remove(detail.item)">
            <template #reference><el-button size="small" type="danger" plain><el-icon><Delete /></el-icon></el-button></template>
          </el-popconfirm>
        </div>
        <el-descriptions :column="descCols" border size="small">
          <el-descriptions-item v-for="f in detailFields" :key="f.name" :label="f.label" :span="f.t === 'text' || f.t === 'json' ? descCols : 1">
            <Cell :f="f" :row="detail.item" full />
          </el-descriptions-item>
        </el-descriptions>
        <p v-if="detail.item.created_at || detail.item.created_by" class="ent-stamp small muted" data-test="ent-stamp">
          {{ $t('entityPage.createdBy', [stampWho(detail.item, 'created_by'), detail.item.created_at || '']) }}
          <template v-if="detail.item.updated_at || detail.item.updated_by"> · {{ $t('entityPage.updatedBy', [stampWho(detail.item, 'updated_by'), detail.item.updated_at || '']) }}</template>
        </p>
        <div data-tour="ent-children"><template v-for="(items, child) in detail.children" :key="child">
          <h4 class="child-h">{{ ent(child as string)?.label }} <small>{{ $t('common.n03', [items.length]) }}</small>
            <el-button v-if="child !== 'report' && !ent(child as string)?.internal && can(entPerm(child as string, 'create'))" size="small" link type="primary" @click="addChild(child as string)">{{ $t('entityPage.new2') }}</el-button>
            <el-button v-if="kidLink(child as string)" size="small" link type="primary" :data-test="'kid-link-' + child" @click="router.push(kidLink(child as string)!.to)">{{ kidLink(child as string)!.label }}</el-button></h4>
          <p v-if="kidLink(child as string)?.note" class="small muted kid-note">{{ kidLink(child as string)!.note }}</p>
          <el-table :data="items" size="small" border max-height="360" :class="{ 'kid-open': child === 'report' }" @row-click="(r: any) => kidOpen(child as string, r)">
            <el-table-column v-for="f in childCols(child as string)" :key="f.name" :label="f.label" :min-width="KID_WIDE[child + '.' + f.name] || colWidth(f)" :class-name="KID_WIDE[child + '.' + f.name] ? 'ent-wrap' : ''">
              <template #default="{ row }"><Cell :f="f" :row="row" /></template>
            </el-table-column>
            <el-table-column v-if="child === 'report'" label="" width="80" fixed="right"><template #default="{ row }">
              <el-button link type="primary" size="small" data-test="kid-report-open" @click.stop="kidOpen('report', row)">{{ $t('common.details2') }}</el-button></template></el-table-column>
            <el-table-column v-else-if="Object.keys(ent(child as string)?.actions || {}).length || !ent(child as string)?.internal" label="" :width="kidActW(child as string)" fixed="right">
              <template #default="{ row }">
                <!-- At most two action buttons in the row; the rest go into "More", so Edit / Delete never get pushed out of the cell -->
                <el-button v-for="[a, lab] in kidActs(child as string, row).main" :key="a" link type="primary" size="small" :data-test="'kid-act-' + a" @click="doAction(child as string, row, a, lab)">{{ lab }}</el-button>
                <el-dropdown v-if="kidActs(child as string, row).more.length" trigger="click" :data-test="'kid-more-' + child" @command="(a: string) => doAction(child as string, row, a, kidActs(child as string, row).labels[a])">
                  <el-button link type="primary" size="small" class="kid-more">{{ $t('entityPage.moreActs') }}<el-icon class="el-icon--right"><ArrowDown /></el-icon></el-button>
                  <template #dropdown><el-dropdown-menu>
                    <el-dropdown-item v-for="[a, lab] in kidActs(child as string, row).more" :key="a" :command="a" :data-test="'kid-act-' + a">{{ lab }}</el-dropdown-item>
                  </el-dropdown-menu></template>
                </el-dropdown>
                <el-button v-if="!ent(child as string)?.internal && can(entPerm(child as string, 'update'))" link size="small" :data-test="'child-edit-' + child" @click="openForm(row, child as string)">{{ $t('common.edit') }}</el-button>
                <el-popconfirm v-if="!ent(child as string)?.internal && can(entPerm(child as string, 'delete'))" :title="$t('entityPage.deleteThisRecord')" @confirm="removeChild(child as string, row)">
                  <template #reference><el-button link type="danger" size="small" :data-test="'child-del-' + child">{{ $t('common.delete') }}</el-button></template>
                </el-popconfirm>
              </template>
            </el-table-column>
          </el-table>
        </template></div>
      </template>
    </el-drawer>

    <!-- Form -->
    <el-dialog v-model="formOpen" :title="(form.id ? $t('common.edit') : $t('common.add')) + (ent(formEntity)?.label || '')" width="min(720px, 96vw)" destroy-on-close>
      <el-form label-width="110px" :model="form">
        <template v-for="g in formGroups" :key="g.title"><div v-if="g.title && formGroups.length > 1" class="form-group-t">{{ g.title }}</div><div class="form-grid" :class="{ dense: g.fields.some(isLongPick) }">
          <el-form-item v-for="f in g.fields" :key="f.name" :label="f.label" :required="f.req" :class="{ wide: f.t === 'text' || f.t === 'json' || isRuleExpr(f) || isLongPick(f) }" :data-field="f.name" :title="f.t === 'int' || f.t === 'float' ? f.hint || undefined : undefined">
            <el-input v-if="f.auto && !form.id" disabled :placeholder="$t('entityPage.autoGenerated')" />
            <span v-else-if="f.roRole" class="muted">{{ form[f.name + '__label'] || form[f.name] || '—' }}</span>
            <el-select v-else-if="f.t === 'enum'" :model-value="form[f.name]" clearable style="width:100%" @update:model-value="(v: any) => setField(f, v)"><el-option v-for="[k, v] in enumOpts(f, form[f.name])" :key="k" :label="v" :value="k" /></el-select>
            <RefSelect v-else-if="f.t === 'ref'" :model-value="form[f.name]" :entity="f.ref" :label="form[f.name + '__label']" :filter="refFilter(f, form)" :view="productView(formEntity, f)" :data-test="'ref-' + f.name"
              @update:model-value="(v: any) => setField(f, v)" />
            <PickSelect v-else-if="f.pick" :model-value="form[f.name]" :kind="f.pick" :many="f.many" :path="formEntity + '.' + f.name" :ctx="byCtx(f, form)" :data-test="'pick-' + f.name"
              @update:model-value="(v: any) => setField(f, v)" />
            <RefSelect v-else-if="f.ref_from && form[f.ref_from] && ent(form[f.ref_from])" :model-value="form[f.name]" :entity="form[f.ref_from]" :label="form[f.name + '__label'] || form[Object.keys(f.fills || {})[0]]" :data-test="'ref-' + f.name"
              @update:model-value="(v: any) => setField(f, v)" />
            <el-input-number v-else-if="f.t === 'int' || f.t === 'float'" v-model="form[f.name]" :step="f.t === 'int' ? 1 : 0.01" :controls="false" style="width:100%" />
            <el-switch v-else-if="f.t === 'bool'" v-model="form[f.name]" />
            <el-date-picker v-else-if="f.t === 'date'" v-model="form[f.name]" type="date" value-format="YYYY-MM-DD" style="width:100%" />
            <el-date-picker v-else-if="f.t === 'datetime'" v-model="form[f.name]" type="datetime" value-format="YYYY-MM-DD HH:mm:ss" style="width:100%" />
            <RuleBuilder v-else-if="isRuleExpr(f)" v-model="form[f.name]" :entity="form.entity || ''" :lines="form.trigger !== 'save'" />
            <el-input v-else-if="f.t === 'text' || f.t === 'json'" v-model="form[f.name]" type="textarea" :rows="3" />
            <CfFile v-else-if="f.t === 'file'" v-model="form[f.name]" />
            <el-input v-else v-model="form[f.name]" :placeholder="f.hint" />
          </el-form-item>
        </div></template>
      </el-form>
      <template #footer><el-button @click="formOpen = false">{{ $t('common.cancel') }}</el-button><el-button type="primary" :loading="saving" @click="save">{{ $t('common.save') }}</el-button></template>
    </el-dialog>

    <!-- Batch edit: one field for all selected rows (each goes through the normal update: permissions, validation rules, approval flows, audit) -->
    <el-dialog v-model="batchOpen" :title="$t('entityPage.batchEdit0', [picked.length])" width="min(480px, 96vw)" destroy-on-close>
      <el-form label-width="96px">
        <el-form-item :label="$t('entityPage.field')"><el-select v-model="batch.field" filterable style="width:100%"><el-option v-for="f in batchFields" :key="f.name" :label="f.label" :value="f.name" /></el-select></el-form-item>
        <el-form-item v-if="batchF" :label="$t('entityPage.newValue')">
          <el-select v-if="batchF.t === 'enum'" v-model="batch.value" clearable style="width:100%"><el-option v-for="[k, v] in enumOpts(batchF)" :key="k" :label="v" :value="k" /></el-select>
          <RefSelect v-else-if="batchF.t === 'ref'" v-model="batch.value" :entity="batchF.ref" :view="productView(E.name, batchF)" />
          <el-input-number v-else-if="batchF.t === 'int' || batchF.t === 'float'" v-model="batch.value" :controls="false" style="width:100%" />
          <el-switch v-else-if="batchF.t === 'bool'" v-model="batch.value" />
          <el-date-picker v-else-if="batchF.t === 'date'" v-model="batch.value" type="date" value-format="YYYY-MM-DD" style="width:100%" />
          <el-input v-else v-model="batch.value" />
        </el-form-item>
      </el-form>
      <template #footer><el-button @click="batchOpen = false">{{ $t('common.cancel') }}</el-button><el-button type="primary" :loading="batch.busy" :disabled="!batch.field" data-test="ent-batch-ok" @click="runBatch">{{ $t('common.ok') }}</el-button></template>
    </el-dialog>

    <!-- Action parameters -->
    <el-dialog v-model="actOpen" :title="act.label" width="min(480px, 96vw)">
      <el-form label-width="96px">
        <el-form-item v-for="f in act.fields" :key="f.name" :label="f.label">
          <RefSelect v-if="f.t === 'ref'" v-model="act.body[f.name]" :entity="f.ref" :label="act.labels?.[f.name]" :data-test="'act-' + f.name" />
          <el-select v-else-if="f.t === 'enum'" v-model="act.body[f.name]" style="width:100%"><el-option v-for="(v, k) in f.enum" :key="k" :label="v" :value="k" /></el-select>
          <el-date-picker v-else-if="f.t === 'date'" v-model="act.body[f.name]" type="date" value-format="YYYY-MM-DD" :placeholder="f.hint" style="width:100%" :data-test="'act-' + f.name" />
          <el-date-picker v-else-if="f.t === 'datetime'" v-model="act.body[f.name]" type="datetime" value-format="YYYY-MM-DD HH:mm:ss" :placeholder="f.hint" style="width:100%" />
          <el-switch v-else-if="f.t === 'bool'" v-model="act.body[f.name]" />
          <PickSelect v-else-if="f.pick" v-model="act.body[f.name]" :kind="f.pick" :many="f.many" />
          <el-input v-else v-model="act.body[f.name]" :type="f.t === 'text' ? 'textarea' : 'text'" :placeholder="f.hint" :data-test="'act-' + f.name" />
          <div v-if="f.note" class="act-note">{{ f.note }}</div>
        </el-form-item>
      </el-form>
      <template #footer><el-button @click="actOpen = false">{{ $t('common.cancel') }}</el-button><el-button type="primary" :loading="act.busy" @click="runAction">{{ $t('common.ok') }}</el-button></template>
    </el-dialog>

    <!-- Inspection value entry -->
    <el-dialog v-model="valOpen" :title="$t('entityPage.enterInspectionValuesJudgedAutomatic')" width="min(1000px, 96vw)">
      <el-table :data="valItems" size="small" data-test="val-table">
        <el-table-column prop="name" :label="$t('common.item')" width="120" /><el-table-column prop="std" :label="$t('common.standard')" min-width="320" class-name="ent-wrap" />
        <el-table-column :label="$t('entityPage.measured')" width="160"><template #default="{ row }">
          <el-input-number v-if="row.lo != null || row.hi != null" v-model="row.value" :controls="false" style="width:130px" :data-test="'val-' + row.id" />
          <el-select v-else v-model="row.ok" style="width:130px" :placeholder="$t('entityPage.pickResult')" :data-test="'ok-' + row.id"><el-option :value="true" :label="$t('common.good')" /><el-option :value="false" :label="$t('common.ng')" /></el-select>
        </template></el-table-column>
        <el-table-column :label="$t('common.gauge')" width="220"><template #default="{ row }">
          <InspGaugeSelect v-if="row.gauge_type || row.lo != null || row.hi != null" v-model="row.gauge" :item="row" size="small" />
        </template></el-table-column>
      </el-table>
      <template #footer><el-button type="primary" data-test="val-save" @click="saveValues">{{ $t('common.saveJudge') }}</el-button></template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { kitDataChanged } from '../impl/state';
import { $t } from '../i18n';
import { ElMessage, ElMessageBox } from 'element-plus';
import { computed, defineComponent, h, onMounted, reactive, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { aiOn } from '../ai';
import { askAssistant, canWrite, del, ent, get, post, put, session, setAssistantRecord, tok } from '../api';
import { actPerm, can, entPerm, pagePerm } from '../perm';
import { resetWidths } from '../tableResize';
import { density, pillPx, widest } from '../tableWidth';
import RefSelect from '../components/RefSelect.vue';
import PickSelect from '../components/PickSelect.vue';   // text fields with master data behind them (units, currencies, roles, job posts, operations): pick, don't type
import { decText } from '../decimal';
import { enumOpts } from '../enumOpts';                 // option fields: options switched off in Dictionaries are not listed
import RuleBuilder from '../components/RuleBuilder.vue';     // validation rules: conditions picked from lists
import { parse as parseRule, words as ruleWords } from '../components/ruleExpr';
import { byCtx as byCtxOf, filterQs, refFilter as refFilterOf } from '../components/cascade';     // cascading fields: a child lists only what belongs to the chosen parent
import CfFile from '../impl/CfFile.vue';                    // M3: file type for custom fields
import { hiddenFor, layoutGroups, missingRequired } from '../impl/forms';    // M3: form config (groups, role-based required / hidden / read-only)
import InspGaugeSelect from '../components/exec/InspGaugeSelect.vue';
import RecordHistory from '../components/RecordHistory.vue';          // change history of the record and its lines (operation log)
import DocFlow from '../components/DocFlow.vue';          // document conversion: push / pull / upstream-downstream links (smartmom/docflow)
import { ALL_NAV, bySystem } from '../layout/nav';
import { worded } from '../layout/docWording';          // "by system" scheme: document wording (drafting → submit → approve → close order / return)
import './aiActions';

const props = defineProps<{ entity: string }>();
const route = useRoute(), router = useRouter();
const E = computed(() => worded(ent(props.entity)));
const sysScheme = computed(() => bySystem());
const navTitle = computed(() => (route.fullPath.includes('?') ? ALL_NAV.find((x) => x.path === route.fullPath.split('&id=')[0].split('&new=')[0])?.label : '') || '');   // filtered menu links (/e/check_item?f_kind=spot) show the menu label
const writable = computed(() => E.value && canWrite(E.value.module));
// 5.0: show buttons by entity permission (create / edit / delete / each action), consistent with backend crud checks
const canDo = (op: string) => !!E.value && can(entPerm(E.value.name, op));
const rows = ref<any[]>([]), total = ref(0), page = ref(1), size = ref(20), loading = ref(false), q = ref(String(route.query.q || ''));   // ?q= deep links (industry template data)
const filters = reactive<Record<string, any>>({}), sort = ref('');
const drawer = ref(false), detail = ref<any>(null);
const formOpen = ref(false), form = reactive<any>({}), formEntity = ref('');
// A line form opened from a document's drawer: a parent field the line does not have, or leaves empty, is taken from the header (cascade.ts head)
const isLongPick = (f: any) => f.pick === 'machine' && f.many;          // a dozen machines need the whole width of the form
const isRuleExpr = (f: any) => formEntity.value === 'validation_rule' && f.name === 'expression';
const formHead = computed(() => (formEntity.value && formEntity.value !== props.entity ? detail.value?.item : undefined));
const refFilter = (f: any, row: any) => refFilterOf(f, row, formHead.value), byCtx = (f: any, row: any) => byCtxOf(f, row, formHead.value);
const actOpen = ref(false), act = reactive<any>({ fields: [], body: {}, label: '', entity: '', row: null, name: '', tool: '', busy: false });
const valOpen = ref(false), valItems = ref<any[]>([]);
const drawerSize = innerWidth < 800 ? '100%' : '62%';
// Table fills the remaining height (shell + page header + toolbar + pagination, varies with density --hm-scale)
const tableH = 'max(320px, calc(100vh - 318px * var(--hm-scale)))';
const hasFilter = computed(() => !!q.value || Object.values(filters).some((v) => v !== '' && v !== null && v !== undefined));
function clearFilters() { q.value = ''; for (const k of Object.keys(filters)) filters[k] = ''; load(1); }
const descCols = innerWidth < 800 ? 1 : 2;

const STATUS_NAMES = ['status', 'result', 'disposition', 'state'];
// Every table row can be handed to AI via Ctrl+click / right-click / hover toolbar (see design/MIGRATION.md)
const aiRows = computed(() => ({
  entity: props.entity, rows: () => rows.value,
  item: (r: any) => ({ kind: 'row', entity: props.entity, id: r.id, label: `${E.value?.label || ''} ${labelOf(r)}`, sn: r.sn || undefined,
    heat: props.entity === 'heat' ? r.code : undefined, link: `/e/${props.entity}?id=${r.id}`,
    data: { ...Object.fromEntries(cols.value.map((f: any) => [f.label, f.t === 'ref' ? r[f.name + '__label'] : f.t === 'enum' ? (f.enum?.[r[f.name]] ?? r[f.name]) : r[f.name]])),
      id: r.id, ...(props.entity === 'equipment' ? { equipment_id: r.id } : r.equipment ? { equipment_id: r.equipment } : {}), ...(r.part ? { part: r.part } : {}) } }),
}));
// Fields the form config hides from this user's roles: left out of the form, the list columns, the filters, batch edit and the detail drawer
const hid = computed(() => hiddenFor(E.value));
const shownFields = computed(() => (E.value?.fields || []).filter((f: any) => !hid.value.has(f.name)));
const cols = computed(() => {        // At most 12 system field columns + 6 custom field columns (those shown in the list)
  const fs = shownFields.value, ok = (f: any) => f.list !== false && !['text', 'json', 'file'].includes(f.t);
  return [...fs.filter((f: any) => !f.cf && ok(f)).slice(0, 12), ...fs.filter((f: any) => f.cf && ok(f)).slice(0, 6)];
});
const enumFilters = computed(() => [...shownFields.value.filter((f: any) => f.t === 'enum' && !f.cf).sort((a: any, b: any) => +STATUS_NAMES.includes(b.name) - +STATUS_NAMES.includes(a.name)).slice(0, 3),
  ...shownFields.value.filter((f: any) => f.cf && f.filter && f.t === 'enum')]);
const detailFields = computed(() => shownFields.value.filter((f: any) => f.name !== 'password_hash'));
const formFields = computed(() => (ent(formEntity.value)?.fields || []).filter((f: any) => !f.ro));
const formGroups = computed(() => layoutGroups(ent(formEntity.value), formFields.value));
const detailTitle = computed(() => detail.value?.item ? $t('common.n012', [E.value?.label || '', labelOf(detail.value.item)]) : '');
// Who created / last changed the record (account names; crud.attach_labels adds the person's name)
const stampWho = (r: any, k: string) => r?.[k + '__label'] || r?.[k] || '\u2014';
const labelOf = (r: any) => !r ? '' : r.code ? `${r.code}${r.name ? ' ' + r.name : ''}` : r.sn || r.name || r.title || r.username || '#' + r.id;
// Column width: by field type, widened for long header labels (Vietnamese / English) so the label and the sort caret fit
const labelPx = (s: string) => Array.from(String(s || '')).reduce((w, c) => w + (c.charCodeAt(0) >= 0x2e80 ? 13 : 7.2), 0) * density();
// Option columns: wide enough for the longest option, so that a status pill never gets an ellipsis (it looked like a button)
const isPill = (f: any) => f.t === 'enum' && (STATUS_NAMES.includes(f.name) || f.name === 'level');
const enumW = (f: any) => { const ls = Object.values(f.enum || {}); return f.t !== 'enum' || !ls.length ? 0 : isPill(f) ? Math.min(300, pillPx(ls) + 26) : Math.min(200, Math.ceil(widest(ls, 13)) + 26); };
const colWidth = (f: any) => Math.max(f.t === 'datetime' ? 150 : f.t === 'ref' ? 140 : f.name === 'code' || f.name === 'sn' ? 130 : f.t === 'enum' || f.t === 'bool' ? 90 : 110,
  Math.min(200, Math.ceil(labelPx(f.label)) + 46), enumW(f));
// Detail tables whose most useful columns are not the first ten list columns (work order operations: workstation, mold, dispatch state)
const CHILD_COLS: Record<string, string[]> = {
  wo_op: ['seq', 'process', 'station_group', 'workstation', 'tooling', 'qty_plan', 'qty_good', 'status', 'dispatch', 'assignee', 'plan_start'],
};
// Columns that hold sentences: wider, and the text wraps instead of being cut
const KID_WIDE: Record<string, number> = { 'insp_value.text': 320 };
const childCols = (c: string) => {
  const fk = (E.value?.children || []).find((x: any) => x[0] === c)?.[1], h = hiddenFor(ent(c));
  const fs = (worded(ent(c))?.fields || []).filter((f: any) => f.list !== false && !['text', 'json'].includes(f.t) && f.name !== fk && !h.has(f.name));
  const pick = CHILD_COLS[c];
  if (pick) return pick.map((n) => fs.find((f: any) => f.name === n)).filter(Boolean);
  return fs.slice(0, 10);
};
// Row actions in a detail table: available + permitted ones; two fit in the cell, more than two → the first one plus a "More" menu
function kidActs(child: string, row: any) {
  if (KID_PLACE.has(child)) return { main: [], more: [], labels: {} as Record<string, string> };
  const all = Object.entries(acts(child, row)).filter(([a]) => can(actPerm(child, a))) as [string, string][];
  const n = all.length <= 2 ? all.length : 1;
  return { main: all.slice(0, n), more: all.slice(n), labels: Object.fromEntries(all) };
}
const kidActW = (child: string) => (Object.keys(ent(child)?.actions || {}).length && !KID_PLACE.has(child) ? 210 : 120);
// Work order detail: the operations are dispatched on the dispatch page and worked at the workstation or on the phone; reports are looked up here, corrected on the
// production report page (quantity + reason). So these lines carry no work buttons of their own, only the way to the page that does.
const KID_PLACE = new Set(['wo_op', 'report']);
function kidLink(child: string): { to: string; label: string; note?: string } | null {
  if (props.entity !== 'work_order') return null;
  const code = encodeURIComponent(detail.value?.item?.code || '');
  if (child === 'wo_op' && can(pagePerm('/mes/dispatch'))) return { to: '/mes/dispatch?q=' + code, label: $t('entityPage.goDispatch'), note: $t('entityPage.dispatchNote') };
  if (child === 'report' && can(pagePerm('/e/report'))) return { to: '/e/report?mode=list&f_work_order=' + detail.value?.item?.id, label: $t('entityPage.goReports'), note: $t('entityPage.reportNote') };
  return null;
}
function kidOpen(child: string, row: any) { if (child === 'report') router.push('/e/report?id=' + row.id); }

const Cell = defineComponent({
  props: { f: Object, row: Object, full: Boolean },
  setup(p: any) {
    return () => {
      const f = p.f, v = p.row[f.name];
      if (v === null || v === undefined || v === '') return h('span', { class: 'muted' }, '—');
      if (f.t === 'ref') return h('span', p.row[f.name + '__label'] || '#' + v);
      if (f.pick && p.row[f.name + '__label']) return h('span', { title: String(v) }, p.row[f.name + '__label']);     // accounts / roles: names, codes on hover
      if (f.t === 'enum') return isPill(f) ? h('span', { class: 'tag-st st-' + v }, f.enum?.[v] || v) : h('span', f.enum?.[v] || v);
      if (f.name === 'ok' && v === false) return h('span', { class: 'bad' }, '✗');          // inspection values: "not OK" must not look like "nothing entered"
      if (f.t === 'bool') return h('span', { class: v ? 'ok' : 'muted' }, v ? '✓' : '—');
      if (f.t === 'float' && f.dec != null) return h('span', { class: 'mono' }, decText(v, f.dec));     // dec 0 (BOM usage): every decimal there is
      if (f.t === 'float') return h('span', { class: 'mono' }, Math.abs(v) >= 100 ? (+v).toFixed(1) : (+v).toFixed(Math.abs(v) < 1 ? 4 : 2).replace(/0+$/, '').replace(/\.$/, ''));
      if (f.t === 'datetime') return h('span', { class: 'mono' }, p.full ? v : String(v).slice(5, 16));
      if (f.t === 'file') return v?.token ? h('a', { href: `/api/impl/files/${v.token}?token=${tok()}`, target: '_blank', class: 'lnk', onClick: (ev: Event) => ev.stopPropagation() }, v.name) : h('span', { class: 'muted' }, '—');
      // A flat object (process parameters…) reads as "name: value" lines; anything else stays JSON
      if (f.t === 'json' && typeof v === 'object' && !Array.isArray(v) && Object.keys(v).length && Object.values(v).every((x) => x === null || typeof x !== 'object'))
        return h('div', Object.entries(v).map(([k, x]) => h('div', $t('common.n012', [k, x ?? '—']))));
      if (f.t === 'json') return h('pre', { style: 'margin:0;white-space:pre-wrap;font-size:12px' }, JSON.stringify(v, null, 1));
      if (p.full && f.name === 'expression' && p.row.entity && props.entity === 'validation_rule') {          // the rule in words, the formula itself under it
        const r = parseRule(String(v), p.row.entity);
        if (r?.conds.length) return h('div', [h('div', ruleWords(r, p.row.entity)), h('div', { class: 'muted small mono' }, String(v))]);
      }
      if (f.t === 'text') return h('div', { class: 'md' }, String(v));
      return h('span', String(v));
    };
  },
});

// Tabs (/api/meta tabs: [{key, label, filter?, view?}]): a tab adds its filter / named view to the list query; counts per tab
const tab = ref(String(route.query.tab || 'all')), tabN = reactive<Record<string, number>>({});
const tabDef = (k: string) => (E.value?.tabs || []).find((t: any) => t.key === k);
function tabQuery(qs: URLSearchParams, k: string) {
  const t = tabDef(k);
  if (!t) return qs;
  for (const [f, v] of Object.entries(t.filter || {})) qs.set('f_' + f, String(v));
  if (t.view) qs.set('view', t.view);
  return qs;
}
function baseQuery(qs: URLSearchParams) {
  for (const [k, v] of Object.entries(filters)) if (v !== '' && v !== null && v !== undefined) qs.set('f_' + k, v);
  for (const [k, v] of Object.entries(route.query)) if (k.startsWith('f_') && !qs.has(k)) qs.set(k, String(v));
  return finished(qs);
}
// Work orders "completed": also the ones that reached the planned quantity by manual reports and wait to be closed ("Production complete")
function finished(qs: URLSearchParams) {
  if (props.entity === 'work_order' && qs.get('f_status') === 'completed') { qs.delete('f_status'); qs.set('view', 'finished'); }
  return qs;
}
async function loadCounts() {
  if (!E.value?.tabs?.length) return;
  await Promise.all(E.value.tabs.map(async (t: any) => {
    const qs = tabQuery(baseQuery(new URLSearchParams({ page: '1', size: '1', q: q.value })), t.key);
    try { tabN[t.key] = (await get(`/api/e/${props.entity}?${qs}`, true)).total; } catch { /* the tab still works without its count */ }
  }));
}
function pickTab(k: string) { tab.value = k; load(1); }
async function load(p?: number) {
  if (p) page.value = p;
  loading.value = true;
  const qs = tabQuery(baseQuery(new URLSearchParams({ page: String(page.value), size: String(size.value), q: q.value, sort: sort.value })), tab.value);
  if (route.query.view && !qs.has('view')) qs.set('view', String(route.query.view));          // named views (crud.view) from a menu link, e.g. /e/repair_order?view=requests
  try { const r = await get(`/api/e/${props.entity}?${qs}`); rows.value = r.items; total.value = r.total; } finally { loading.value = false; }
  if (p) loadCounts();
}
// List tools (/api/meta tools: [{key, label, form, perm}]) -> POST /api/mdm/tool/<entity>/<key>
const tools = computed(() => (E.value?.tools || []).filter((t: any) => can(t.perm)));
async function runTool(t: any) {
  Object.assign(act, { entity: props.entity, row: null, name: '', tool: t.key, label: t.label, fields: t.form || [], body: {}, busy: false });
  for (const f of t.form || []) if (f.default) act.body[f.name] = f.default; else if (f.fill) act.body[f.name] = fillValue(f.fill);
  if (t.form?.length) { actOpen.value = true; return; }
  await ElMessageBox.confirm($t('entityPage.confirm0', [t.label]), E.value.label);
  await runAction();
}
function onSort({ prop, order }: any) { sort.value = order ? (order === 'descending' ? '-' : '') + prop : ''; load(1); }
async function openDetail(row: any) {
  detail.value = await get(`/api/e/${props.entity}/${row.id}`); drawer.value = true;
  setAssistantRecord({ entity: props.entity, id: detail.value.item.id, label: `${E.value.label} ${labelOf(detail.value.item)}` });
}
// New records start with the reporter / applicant = the signed-in user and the report time / date = now / today (schema F.fill; can be changed)
const pad = (n: number) => String(n).padStart(2, '0');
function fillValue(kind: string) {
  const d = new Date(), day = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  return kind === 'me' ? session.user?.name || session.user?.username || '' : kind === 'now' ? `${day} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
    : kind === 'today' ? day : undefined;
}
// A field changed by the user: fields that follow it (F.by) and no longer fit are emptied; a source document fills in its number and party (F.fills)
async function setField(f: any, v: any) {
  form[f.name] = v;
  const fields = ent(formEntity.value)?.fields || [];
  if (f.fills && v && form[f.ref_from]) {
    try {
      const it = (await get(`/api/e/${form[f.ref_from]}/${v}`, true)).item || {};
      for (const [k, keys] of Object.entries(f.fills as Record<string, string[]>)) { const x = keys.map((s) => it[s]).find((s) => s !== null && s !== undefined && s !== ''); if (x !== undefined) form[k] = String(x); }
    } catch { /* the number can still be typed */ }
  }
  for (const d of fields) {
    if (d.name === f.name || !(d.by || []).some((b: string[]) => b[0] === f.name) || form[d.name] === null || form[d.name] === undefined || form[d.name] === '') continue;
    let fits = false;
    if (d.t === 'ref' && v !== null && v !== undefined && v !== '') {
      try { fits = (await get(`/api/e/${d.ref}?size=1&f_id=${form[d.name]}` + filterQs(refFilter(d, form)), true)).items.length > 0; } catch { fits = true; }
    }
    if (!fits) await setField(d, null);
  }
  for (const d of fields) if (d.ref_from === f.name && form[d.name]) { form[d.name] = null; delete form[d.name + '__label']; }
}
// Work orders are opened for semi-finished and finished products only
const productView = (entity: string, field: any) => entity === 'work_order' && field.name === 'product' ? 'work_products' : undefined;
function openForm(row?: any, entity?: string) {
  formEntity.value = entity || props.entity;
  copyFrom.value = null;
  for (const k of Object.keys(form)) delete form[k];
  const fe = ent(formEntity.value);
  if (row) Object.assign(form, row);
  else for (const f of fe.fields) if (f.default !== undefined) form[f.name] = f.default; else if (f.fill) form[f.name] = fillValue(f.fill);
  if (!row && !entity) for (const [k, v] of Object.entries(route.query)) if (k.startsWith('f_') && fe.fields.some((f: any) => f.name === k.slice(2))) form[k.slice(2)] = v;   // new record from a filtered menu link (/e/check_item?f_kind=spot) starts with that value
  for (const k of Object.keys(jsonOrig)) delete jsonOrig[k];
  for (const f of fe.fields) if (f.t === 'json' && !f.ro && form[f.name] != null) { jsonOrig[f.name] = form[f.name]; form[f.name] = jsonToText(form[f.name]); }
  formOpen.value = true;
}
// JSON fields in the form: a flat object (process parameters…) is edited as "name: value" lines, anything else as JSON text
// (before, the form showed "[object Object]"). jsonOrig: the values as loaded, so a value that was text stays text when saved
const jsonOrig: Record<string, any> = {};
const flatObj = (v: any) => v && typeof v === 'object' && !Array.isArray(v) && Object.keys(v).length
  && Object.values(v).every((x) => x === null || (typeof x !== 'object' && !String(x).includes('\n')));
const jsonToText = (v: any) => (typeof v === 'string' ? v : flatObj(v) ? Object.entries(v).map(([k, x]) => `${k}: ${x ?? ''}`).join('\n') : JSON.stringify(v, null, 1));
function textToJson(s: any, orig?: any) {
  if (typeof s !== 'string' || !s.trim() || /^\s*[[{"]/.test(s)) return s;          // empty or JSON text: the server parses and checks it
  const lines = s.split('\n').map((l) => l.trim()).filter(Boolean);
  if (!lines.every((l) => /[:\uff1a]/.test(l))) return s;          // ":" or the full-width colon
  const o = orig && typeof orig === 'object' ? orig : {};
  return Object.fromEntries(lines.map((l) => {
    const i = l.search(/[:\uff1a]/), k = l.slice(0, i).trim(), x = l.slice(i + 1).trim();
    return [k, x === '' ? null : typeof o[k] === 'string' ? x : /^-?\d+(\.\d+)?$/.test(x) ? Number(x) : x === 'true' ? true : x === 'false' ? false : x];
  }));
}
function addChild(child: string) {
  const ch = E.value.children.find((c: any) => c[0] === child);
  openForm(undefined, child);
  form[ch[1]] = ch[2] ? detail.value.item[ch[2]] : detail.value.item.id;
  form[ch[1] + '__label'] = labelOf(detail.value.item);
  // Line number / order: continue after the last line in the list's own step (10, 20, 30... or 1, 2, 3...), so a new line does not clash with line 10
  const fe = ent(child);
  if (fe?.fields?.some((f: any) => f.name === 'seq' && f.t === 'int' && !f.ro)) {
    const seqs = (detail.value.children?.[child] || []).map((r: any) => Number(r.seq)).filter((n: number) => n > 0) as number[];
    if (seqs.length) form.seq = Math.max(...seqs) + (seqs.every((n) => n % 10 === 0) ? 10 : 1);
  }
}
const saving = ref(false);          // a second click while the first request runs would save the record twice
async function save() {
  if (saving.value) return;
  saving.value = true;
  try { await saveForm(); } finally { saving.value = false; }
}
async function saveForm() {
  const e = formEntity.value;
  const miss = missingRequired(formGroups.value, form);          // Required by role in the form config
  if (miss.length) { ElMessage.warning($t('common.required') + miss.join($t('common.k42'))); return; }
  const body = { ...form };
  // A cleared dropdown / date picker sets its field to undefined, which JSON.stringify drops, so the old value stayed.
  // On edit, send null for those fields. Only fields the form actually holds are sent, so untouched fields keep their values;
  // on create an emptied field is left out as before, so the field's default still applies.
  if (form.id) for (const k of Object.keys(body)) if (body[k] === undefined) body[k] = null;
  for (const f of ent(e)?.fields || []) if (f.t === 'json' && !f.ro) body[f.name] = textToJson(body[f.name], jsonOrig[f.name]);
  // A copy also copies the record's detail lines (inspection items, route steps, order lines…) on the server, in the same transaction
  const src = !form.id && e === props.entity ? copyFrom.value : null;
  const r = form.id ? await put(`/api/e/${e}/${form.id}`, body) : await post(`/api/e/${e}${src ? '?copy_from=' + src : ''}`, body);
  if (r?.pending_approval) ElMessage.warning(r.msg);          // Approval workflow: submitted for approval, takes effect only once approved
  else ElMessage.success(src && r?.copied ? $t('entityPage.copiedWithLines', [r.copied]) : $t('common.saved'));
  formOpen.value = false; load(); if (!form.id) kitDataChanged(e);
  if (src && r?.id) { copyFrom.value = null; openDetail({ id: r.id }); return; }          // show the new copy with its lines
  if (drawer.value && detail.value) detail.value = await get(`/api/e/${props.entity}/${detail.value.item.id}`);
}
// Print: templates of this document type; "plain" = generated from the fields
const printTpls = ref<any[]>([]);
watch(() => drawer.value, async (v) => { if (v && E.value) { try { printTpls.value = (await get('/api/cfg/print/templates?entity=' + E.value.name, true)).items; } catch { printTpls.value = []; } } });
function printIt(t: any) { window.open(`/api/cfg/print/${props.entity}/${detail.value.item.id}?${t ? 'tpl=' + t.id : 'plain=1'}&token=${tok()}`, '_blank'); }
// Batch edit
const tableN = ref(0);          // drawn again after the column widths were reset
const picked = ref<any[]>([]), batchOpen = ref(false), batch = reactive<any>({ field: '', value: null, busy: false });
const batchFields = computed(() => (E.value?.fields || []).filter((f: any) => !f.ro && !f.auto && f.name !== 'code' && !['json', 'file', 'text'].includes(f.t)));
const batchF = computed(() => batchFields.value.find((f: any) => f.name === batch.field));
function openBatch() { Object.assign(batch, { field: '', value: null, busy: false }); batchOpen.value = true; }
async function runBatch() {
  batch.busy = true;
  try {
    const r = await post('/api/cfg/batch/' + props.entity, { ids: picked.value.map((x) => x.id), values: { [batch.field]: batch.value } });
    (r.failed?.length ? ElMessage.warning : ElMessage.success)(r.msg + (r.failed?.length ? ': ' + r.failed.map((f: any) => f.error).slice(0, 3).join('; ') : ''));
    batchOpen.value = false; load();
  } finally { batch.busy = false; }
}
// Saved list views (filters, sort, keyword; personal or shared)
const views = ref<any[]>([]), curView = ref<any>(null);
async function loadViews() { try { views.value = (await get('/api/cfg/views?entity=' + props.entity, true)).items; } catch { views.value = []; } }
async function onView(cmd: any) {
  if (cmd === '__widths') { resetWidths(); tableN.value++; return; }
  if (cmd === '__clear') { curView.value = null; clearFilters(); return; }
  if (cmd === '__delete') { await del('/api/cfg/views/' + curView.value.id); curView.value = null; loadViews(); return; }
  if (cmd === '__save') {
    const { value } = await ElMessageBox.prompt($t('entityPage.viewName'), $t('entityPage.saveView'));
    if (!value) return;
    await post('/api/cfg/views', { entity: props.entity, name: value, config: { filters: { ...filters }, sort: sort.value, q: q.value } });
    ElMessage.success($t('common.saved')); loadViews(); return;
  }
  curView.value = cmd;
  const c = cmd.config || {};
  for (const k of Object.keys(filters)) filters[k] = '';
  Object.assign(filters, c.filters || {}); sort.value = c.sort || ''; q.value = c.q || ''; load(1);
}
async function refreshDetail() {
  load();
  if (detail.value) detail.value = await get(`/api/e/${props.entity}/${detail.value.item.id}`);
}
// Copy a record into a new form: no id, code, unique, read-only or generated fields; status / result start from their defaults (a copy of an approved or closed record is new).
// copyFrom: the record being copied; saving the form copies its detail lines too (crud.copy_children)
const copyFrom = ref<number | null>(null);
function copyRow(row: any) {
  openForm();
  copyFrom.value = row.id;
  for (const f of E.value.fields) {
    if (f.ro || f.auto || f.unique || f.name === 'code' || row[f.name] === undefined) continue;
    if (f.t === 'enum' && (['status', 'result'].includes(f.name) || f.default === 'pending')) continue;
    if (f.t === 'json' && row[f.name] != null) { jsonOrig[f.name] = row[f.name]; form[f.name] = jsonToText(row[f.name]); } else form[f.name] = row[f.name];
    if (row[f.name + '__label']) form[f.name + '__label'] = row[f.name + '__label'];
  }
}
// System scheme toolbar: print / delete the ticked rows, import through the data import wizard when there is an importer for this entity.
function printRow(row: any) { if (row) window.open(`/api/cfg/print/${props.entity}/${row.id}?token=${tok()}`, '_blank'); }
async function removePicked() {
  await ElMessageBox.confirm($t('docWord.deleteN', [picked.value.length]), E.value.label, { type: 'warning' });
  for (const r of picked.value) await del(`/api/e/${props.entity}/${r.id}`);
  ElMessage.success($t('common.deleted')); load(); kitDataChanged(props.entity);
}
const importer = ref('');
watch(() => [sysScheme.value, props.entity], async () => {
  importer.value = '';
  if (!sysScheme.value) return;
  try { const l = await get('/api/impl/importers', true); importer.value = (l.items || l || []).find((i: any) => i.key === props.entity || i.entity === props.entity)?.key || ''; } catch { /* no import button */ }
}, { immediate: true });
async function remove(row: any) {
  await del(`/api/e/${props.entity}/${row.id}`); ElMessage.success($t('common.deleted')); drawer.value = false; load(); kitDataChanged(props.entity);
}
// Delete one detail line in the drawer (inspection item, route step…); the server refuses lines still referenced elsewhere
async function removeChild(child: string, row: any) {
  const r = await del(`/api/e/${child}/${row.id}`);
  if (r?.pending_approval) ElMessage.warning(r.msg); else ElMessage.success($t('common.deleted'));
  load();
  if (detail.value) detail.value = await get(`/api/e/${props.entity}/${detail.value.item.id}`);
}

const going = (r: any) => !!r.act_start || r.status === 'running';
// States in which an action is available (actions not in the table are always available)
const ACTION_WHEN: Record<string, (r: any) => boolean> = {
  'work_order.release': (r) => r.status === 'draft', 'work_order.cancel': (r) => ['draft', 'released'].includes(r.status),
  'work_order.close': (r) => ['in_progress', 'completed', 'released'].includes(r.status),
  // work order operations: assign only while not yet sent (or after a rejection / a recall), a machine may have started it; recall before the start;
  // "send" is the same as "dispatch" here (dispatch = assign and send), so it is not shown twice. Same rule on the server (mes_ext/floor.assign_block)
  'wo_op.dispatch': (r) => r.status !== 'done' && (r.dispatch === 'rejected' || (['', 'pending'].includes(r.dispatch || '') && !(r.assignee && going(r))) || (r.dispatch === 'accepted' && !r.assignee)),
  'wo_op.send': () => false,
  'wo_op.reassign': (r) => r.status !== 'done' && !!r.assignee && (['sent', 'accepted', 'paused'].includes(r.dispatch) || (['', 'pending'].includes(r.dispatch || '') && going(r))),
  'wo_op.start': (r) => !['done', 'running'].includes(r.status) && !['paused', 'rejected', 'terminated'].includes(r.dispatch),
  'wo_op.accept': (r) => r.dispatch === 'sent' && !r.act_start && !['running', 'done'].includes(r.status),
  'wo_op.reject': (r) => r.dispatch === 'sent' && !r.act_start && !['running', 'done'].includes(r.status),
  'wo_op.pause': (r) => r.status !== 'done' && !['paused', 'terminated'].includes(r.dispatch),
  'wo_op.resume': (r) => r.dispatch === 'paused' && r.status !== 'done',
  'wo_op.terminate': (r) => r.status !== 'done' && r.dispatch !== 'terminated',
  'wo_op.recall': (r) => !['done', 'running'].includes(r.status) && !r.act_start && ['sent', 'accepted'].includes(r.dispatch),
  'ncr.rework': (r) => r.status !== 'closed', 'ncr.scrap': (r) => r.status !== 'closed', 'ncr.concession': (r) => r.status !== 'closed', 'ncr.close': (r) => r.status !== 'closed',
  'repair_order.assign': (r) => r.status === 'reported', 'repair_order.start': (r) => ['reported', 'assigned'].includes(r.status),
  'repair_order.finish': (r) => r.status === 'repairing', 'repair_order.verify': (r) => r.status === 'done',
  'nc_program.approve': (r) => r.status === 'draft', 'nc_program.release': (r) => r.status === 'approved', 'nc_program.obsolete': (r) => r.status !== 'obsolete',
  'alarm.ack': (r) => !r.ack_by, 'report_8d.ai_draft': (r) => r.status === 'draft',
  'andon.respond': (r) => r.status === 'open', 'andon.close': (r) => r.status !== 'closed',
  'material_request.issue': (r) => r.status === 'submitted', 'material_request.reject': (r) => r.status === 'submitted',
  'schedule_proposal.accept': (r) => r.status === 'pending', 'schedule_proposal.reject': (r) => r.status === 'pending',
  // base platform (smartmom/bp): start production from released; exception pre-close / reopen; downtime confirmation
  'work_order.start': (r) => r.status === 'released', 'work_order.bp_reqs': (r) => ['draft', 'released', 'in_progress'].includes(r.status),
  'work_order.fqc': (r) => ['in_progress', 'completed'].includes(r.status), 'work_order.to_prod_in': (r) => ['in_progress', 'completed'].includes(r.status),
  'andon.pre_close': (r) => ['open', 'responding'].includes(r.status), 'andon.reopen': (r) => r.status === 'pre_closed', 'op_pause.confirm': (r) => !r.confirmed,
};
function acts(entity: string, row: any) {
  const e = worded(ent(entity)), all = e?.actions || {}, lc = e?.lifecycle;
  // warehouse documents keep the status "Approved" after posting: Post / Transfer out are hidden by the execution state the backend names in "also"
  const done = (a: string) => Object.entries(lc?.actions?.[a]?.also || {}).some(([k, v]: [string, any]) => !v.includes(row[k] ?? null));
  const when = (a: string) => ACTION_WHEN[`${entity}.${a}`] || (() => true);
  return Object.fromEntries(Object.entries(all).filter(([a]) => when(a)(row) && !done(a)));
}
const ACTION_FORM: Record<string, any[]> = {
  'wo_op.dispatch': [{ name: 'assignee', label: $t('entityPage.assignTo'), t: 'ref', ref: 'employee', fromRow: true }],
  'repair_order.assign': [{ name: 'assignee', label: $t('entityPage.repairedBy'), t: 'ref', ref: 'employee' }],
  'mbom.copy': [{ name: 'version', label: $t('entityPage.newVersion') }],
  'repair_order.finish': [{ name: 'cause', label: $t('entityPage.failureCause'), t: 'text' }, { name: 'solution', label: $t('entityPage.fixApplied'), t: 'text' }],
  'ncr.rework': [{ name: 'remark', label: $t('entityPage.reworkInstructions') }], 'ncr.scrap': [{ name: 'remark', label: $t('entityPage.scrapNote') }], 'ncr.concession': [{ name: 'remark', label: $t('entityPage.concessionNote') }],
  'maint_plan.execute': [{ name: 'result', label: $t('common.result'), t: 'enum', enum: { ok: $t('common.normal'), abnormal: $t('common.abnormal') } }, { name: 'notes', label: $t('common.description'), t: 'text' }],
  'alarm.ack': [{ name: 'note', label: $t('entityPage.resolutionNote') }],
  'sys_user.reset_pw': [{ name: 'password', label: $t('entityPage.newPassword'), default: session.meta?.demo ? 'honey123' : '' }],
  'datasource.discover': [{ name: 'minutes', label: $t('entityPage.detectionLeadTimeMin'), default: '5' }],
  'andon.close': [{ name: 'note', label: $t('common.resolution'), default: $t('common.resolved') }], 'material_request.reject': [{ name: 'note', label: $t('docControl.reasonForReturn') }],
  'tool.change': [{ name: 'reason', label: $t('common.reason'), t: 'enum', enum: { manual: $t('common.manual2'), ai: $t('entityPage.aiEarlyWarning'), broken: $t('entityPage.toolBreakage') }, default: 'manual' }],
};
async function doAction(entity: string, row: any, name: string, label: any) {
  const fields = ACTION_FORM[`${entity}.${name}`] || ent(entity)?.action_forms?.[name];          // action_forms: parameter forms declared by backend packages in /api/meta
  Object.assign(act, { entity, row, name, tool: '', label: $t('common.n012', [label, labelOf(row)]), fields: fields || [], body: {}, labels: {}, busy: false });
  for (const f of fields || []) {
    if (f.fromRow && row?.[f.name] != null) { act.body[f.name] = row[f.name]; act.labels[f.name] = row[f.name + '__label']; }          // e.g. dispatch: the person already planned
    else if (f.default) act.body[f.name] = f.default; else if (f.fill) act.body[f.name] = fillValue(f.fill);
  }
  if (entity === 'mbom' && name === 'copy') await suggestVersion(row);
  if (fields) { actOpen.value = true; return; }
  await ElMessageBox.confirm($t('entityPage.confirm0', [label]), labelOf(row));
  await runAction();
}
// Copy a manufacturing BOM as a new version: the new version number is typed by the user (V3, or a minor version such as V2.1);
// suggested = the copied version plus one, or after the highest one if that is taken. The server refuses a number the product already has.
function bumpVersion(v: string) {
  const m = /^([A-Za-z]*)(\d+)(?:\.(\d+))?$/.exec((v || '').trim());
  if (m) return m[3] !== undefined ? `${m[1]}${m[2]}.${Number(m[3]) + 1}` : `${m[1]}${Number(m[2]) + 1}`;
  return /^[A-Ya-y]$/.test((v || '').trim()) ? String.fromCharCode(v.trim().charCodeAt(0) + 1) : '';
}
async function suggestVersion(row: any) {
  let have: string[] = [];
  try {
    const qs = new URLSearchParams({ size: '200', f_product: String(row.product ?? '') });
    if (row.usage) qs.set('f_usage', row.usage);
    have = ((await get('/api/e/mbom?' + qs, true)).items || []).filter((r: any) => (r.plant || 0) === (row.plant || 0)).map((r: any) => String(r.version || '').trim());
  } catch { /* suggestion only */ }
  const taken = new Set(have.map((v) => v.toUpperCase()));
  let v = bumpVersion(row.version);
  if (!v || taken.has(v.toUpperCase())) {
    const nums = have.map((x) => /^V(\d+)(?:\.\d+)?$/i.exec(x)).filter(Boolean).map((m: any) => Number(m[1]));
    let n = (nums.length ? Math.max(...nums) : have.length) + 1;
    while (taken.has(`V${n}`)) n++;
    v = `V${n}`;
  }
  act.body.version = v;
  act.fields = [{ name: 'version', label: $t('entityPage.newVersion'), note: $t('entityPage.newVersionHint', [have.join(', ') || '-']) }];
}
async function runAction() {
  act.busy = true;
  try {
    const r = act.tool ? await post(`/api/mdm/tool/${act.entity}/${act.tool}`, act.body) : await post(`/api/e/${act.entity}/${act.row.id}/do/${act.name}`, act.body);
    if (r.secret) ElMessageBox.alert(r.msg, $t('entityPage.secretOnce'), { type: 'warning' });          // shown once (open platform client secret)
    else if (r.text) ElMessageBox.alert(h('div', { style: 'white-space: pre-wrap; line-height: 1.6' }, r.text), act.label);          // long text results (AI analysis, checks)
    else (r.pending_approval ? ElMessage.warning : ElMessage.success)(r.msg || $t('common.completed'));
    actOpen.value = false; load(); loadCounts();
    const page = r.url || r.open;          // actions that produce a page to open (labels, cards, printable reports)
    if (page) window.open(page + (page.includes('?') ? '&' : '?') + 'token=' + tok(), '_blank');
    if (detail.value && !act.tool) detail.value = await get(`/api/e/${props.entity}/${detail.value.item.id}`);
  } finally { act.busy = false; }
}
async function openValues() {
  const rec = detail.value.item;
  if (!rec.template) { ElMessage.warning($t('entityPage.thisInspectionHasNoTemplate')); return; }
  const t = await get(`/api/e/insp_template/${rec.template}`);
  const old = Object.fromEntries((detail.value.children.insp_value || []).map((v: any) => [v.item, v]));
  valItems.value = (t.children.insp_item || []).map((i: any) => ({ ...i, value: old[i.id]?.value ?? null, ok: old[i.id]?.ok ?? null, gauge: old[i.id]?.gauge ?? null }));
  valOpen.value = true;
}
async function saveValues() {
  const r = await post(`/api/quality/record/${detail.value.item.id}/values`, { values: valItems.value.map((i) => ({ item: i.id, value: i.value, ok: i.lo != null || i.hi != null ? null : i.ok, gauge: i.gauge || null })) });
  const res = $t('entityPage.result') + (r.record === 'OK' ? $t('common.good') : $t('common.ng'));
  if (r.record === 'pending') ElMessage.warning($t('entityPage.savedNotFilled', [r.left]));
  else if (r.left) ElMessage.warning($t('entityPage.judgedNotFilled', [res, r.left]));
  else ElMessage({ type: r.record === 'OK' ? 'success' : 'warning', message: res });
  valOpen.value = false;
  detail.value = await get(`/api/e/insp_record/${detail.value.item.id}`); load();
}
function exportCsv() {
  const qs = new URLSearchParams({ q: q.value, token: tok() });
  for (const [k, v] of Object.entries(filters)) if (v) qs.set('f_' + k, v);
  finished(qs);
  window.open(`/api/e/${props.entity}.csv?${decodeURIComponent(qs.toString())}`);
}
let keepCtx = false;
watch(drawer, (v) => { if (!v && !keepCtx) setAssistantRecord(null); keepCtx = false; });
function askAI() {
  const it = detail.value.item;
  const what = `${E.value.label} ${labelOf(it)}`;
  const prompt = props.entity === 'repair_order' ? $t('entityPage.analyzeRepairOrder0This', [labelOf(it)])
    : props.entity === 'ncr' ? $t('entityPage.analyzeNonconformance0HowOften', [labelOf(it)])
      : props.entity === 'alarm' ? $t('entityPage.whatIsThisAlarm0', [labelOf(it)])
        : props.entity === 'work_order' ? $t('entityPage.howIsWorkOrder0', [labelOf(it)])
          : props.entity === 'equipment' ? $t('entityPage.howWereOeeDowntimeAnd', [labelOf(it)])
            : $t('entityPage.reviewThis0ForMe', [what]);
  keepCtx = true;
  drawer.value = false;      // Close the detail drawer so it doesn't cover the assistant; the selected record is still passed to it
  askAssistant(prompt, { entity: props.entity, id: it.id, label: what });
}
onMounted(() => {
  loadViews();
  for (const [k, v] of Object.entries(route.query)) if (k.startsWith('f_') && enumFilters.value.some((f: any) => 'f_' + f.name === k)) filters[k.slice(2)] = v;
  load(); loadCounts();
  if (route.query.id) openDetail({ id: route.query.id });
  // Create a linked document: /e/<entity>?new=1&d_<field>=<value> (used by right-click actions like "Request Repair", "Start 8D")
  if (route.query.new && !E.value?.internal && canDo('create')) {
    openForm();
    for (const [k, v] of Object.entries(route.query)) if (k.startsWith('d_') && v !== '') { const f = E.value.fields.find((x: any) => x.name === k.slice(2)); if (f) form[f.name] = f.t === 'ref' || f.t === 'int' ? Number(v) : v; }
  }
});
</script>

<style scoped>
.acts { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 12px; align-items: center; } .grow { flex: 1; }
.ent-stamp { margin: 8px 2px 0; }
.kid-note { margin: -2px 0 6px; } .kid-open :deep(tbody tr) { cursor: pointer; }
.child-h { margin: 18px 0 6px; font-size: var(--hm-fs-md); display: flex; align-items: center; gap: 8px; } .child-h small { color: var(--hm-text-3); font-weight: 400; font-size: var(--hm-fs-xs); }
.ent-q { width: calc(220px * var(--hm-scale)); } .ent-f { width: calc(132px * var(--hm-scale)); }
.ent-card { margin-top: var(--hm-gap); padding: 0; overflow: hidden; }
.ent-tabs { display: flex; flex-wrap: wrap; gap: 4px; margin-top: var(--hm-gap); }
.ent-tabs button { border: 1px solid var(--hm-border); background: var(--hm-surface); color: var(--hm-text-2); border-radius: 999px; padding: 3px 12px; font: inherit; font-size: var(--hm-fs-sm); cursor: pointer; }
.ent-tabs button.on { background: var(--hm-text); color: var(--hm-surface); border-color: var(--hm-text); }
.ent-tabs .n { margin-left: 6px; opacity: .75; }
.ent-card :deep(.el-table) { --el-table-border-color: var(--hm-border); }
.ent-card :deep(.el-table__inner-wrapper::before) { display: none; }
.ent-card :deep(td.is-num .cell) { font-family: var(--hm-font-num); font-variant-numeric: tabular-nums; }
.ent-pg { padding: 8px 12px; display: flex; justify-content: flex-end; border-top: 1px solid var(--hm-border); background: var(--hm-surface-2); }
.form-grid { display: grid; grid-template-columns: 1fr 1fr; column-gap: 12px; align-items: start; } .form-grid.dense { grid-auto-flow: row dense; } .form-grid .wide { grid-column: 1 / -1; }
.form-group-t { font-weight: 600; color: var(--hm-text-2); margin: 6px 0 8px; padding-bottom: 4px; border-bottom: 1px solid var(--hm-hairline); }
@media (max-width: 700px) { .form-grid { grid-template-columns: 1fr; } }
:deep(td.ent-wrap .cell) { white-space: normal; word-break: break-word; line-height: 1.5; }
.act-note { width: 100%; margin-top: 4px; font-size: var(--hm-fs-xs); line-height: 1.5; color: var(--hm-text-3); }
</style>
