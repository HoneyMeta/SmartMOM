<template>
  <div class="page" data-test="iot-products">
    <!-- list -->
    <template v-if="!id">
      <HmPageHead :title="$t('iotNav.products')" :sub="$t('iot.prodSub')">
        <el-button type="primary" data-test="iot-prod-new" @click="openEdit(null)"><el-icon><Plus /></el-icon>{{ $t('iot.newProduct') }}</el-button>
        <el-button data-test="iot-prod-import-new" @click="pickFile('new')"><el-icon><Upload /></el-icon>{{ $t('iot.importProduct') }}</el-button>
      </HmPageHead>
      <HmCard flush>
        <el-table :data="list" size="small" v-loading="busy" data-test="iot-prod-list" @row-click="(r: any) => router.push(`/iot/products/${r.id}`)">
          <el-table-column prop="code" :label="$t('iot.code')" width="110"><template #default="{ row }"><span class="hm-mono">{{ row.code }}</span></template></el-table-column>
          <el-table-column prop="name" :label="$t('iot.name')" min-width="160" />
          <el-table-column :label="$t('iot.protocol')" width="130"><template #default="{ row }"><HmTag :tone="PROTO_TONE[row.protocol] || 'neutral'">{{ protoLab(row.protocol) }}</HmTag></template></el-table-column>
          <el-table-column :label="$t('iot.nodeType')" width="100"><template #default="{ row }">{{ enumLab('thing_product', 'node_type', row.node_type) }}</template></el-table-column>
          <el-table-column :label="$t('iot.deviceType')" width="120"><template #default="{ row }">{{ row.template__label || '—' }}</template></el-table-column>
          <el-table-column :label="$t('iot.tslCounts')" width="170"><template #default="{ row }">{{ $t('iot.tslCountsV', [row.props || 0, row.services || 0, row.events || 0]) }}</template></el-table-column>
          <el-table-column prop="devices" :label="$t('iot.devices')" width="80" align="right" />
          <el-table-column :label="$t('iot.status')" width="90"><template #default="{ row }"><HmTag :tone="row.status === 'published' ? 'ok' : 'neutral'">{{ enumLab('thing_product', 'status', row.status) }}</HmTag></template></el-table-column>
        </el-table>
        <HmEmpty v-if="!busy && !list.length" plain :title="$t('iot.noProducts')" :desc="$t('iot.noProductsDesc')" />
      </HmCard>
    </template>

    <!-- detail -->
    <template v-else-if="p">
      <HmPageHead :title="p.name" :sub="`${p.code} · ${enumLab('thing_product', 'protocol', p.protocol)} · ${enumLab('thing_product', 'node_type', p.node_type)}`">
        <template #meta><HmTag :tone="p.status === 'published' ? 'ok' : 'neutral'" data-test="iot-prod-status">{{ enumLab('thing_product', 'status', p.status) }}</HmTag>
          <span class="small t3 ml">{{ $t('iot.tslVersion', [p.tsl_version || 0]) }}</span></template>
        <el-button v-if="p.status !== 'published'" type="primary" data-test="iot-prod-publish" @click="doAct('publish')">{{ $t('iot.publish') }}</el-button>
        <el-button v-else data-test="iot-prod-unpublish" @click="doAct('unpublish')">{{ $t('iot.unpublish') }}</el-button>
        <el-button @click="openEdit(p)">{{ $t('iot.editBasic') }}</el-button>
        <el-button data-test="iot-prod-export" @click="exportJson"><el-icon><Download /></el-icon>{{ $t('iot.exportJson') }}</el-button>
        <el-button :disabled="locked" @click="pickFile('merge')">{{ $t('iot.importMerge') }}</el-button>
        <el-button :disabled="locked" @click="pickFile('replace')">{{ $t('iot.importReplace') }}</el-button>
        <el-button @click="router.push('/iot/products')">{{ $t('iot.backList') }}</el-button>
      </HmPageHead>
      <el-alert v-if="locked" type="info" :closable="false" show-icon :title="$t('iot.lockedTip')" class="mb" />
      <el-tabs v-model="tab" data-test="iot-prod-tabs">
        <el-tab-pane :label="$t('iot.tabTsl')" name="tsl">
          <HmToolbar>
            <span class="small t3">{{ $t('iot.tslHelp') }}</span>
            <template #right>
              <el-button v-if="dirty" type="primary" size="small" :loading="saving" data-test="iot-tsl-save" @click="saveTsl">{{ $t('iot.saveTsl') }}</el-button>
              <el-button v-if="dirty" size="small" @click="load">{{ $t('iot.discard') }}</el-button>
            </template>
          </HmToolbar>
          <HmCard :title="$t('iot.properties')" flush class="mt-s">
            <template #actions><el-button size="small" :disabled="locked" data-test="iot-prop-add" @click="editItem('properties', null)"><el-icon><Plus /></el-icon>{{ $t('iot.addProp') }}</el-button></template>
            <el-table :data="tsl.properties" size="small" data-test="iot-props">
              <el-table-column :label="$t('iot.ident')" width="140"><template #default="{ row }"><span class="hm-mono">{{ row.id }}</span></template></el-table-column>
              <el-table-column prop="name" :label="$t('iot.name')" min-width="110" />
              <el-table-column :label="$t('iot.dtype')" width="80"><template #default="{ row }">{{ dtypes[row.type] || row.type }}</template></el-table-column>
              <el-table-column :label="$t('iot.unitRange')" width="150"><template #default="{ row }">{{ rangeText(row) }}</template></el-table-column>
              <el-table-column :label="$t('iot.access')" width="96"><template #default="{ row }"><HmTag :tone="row.access === 'rw' ? 'primary' : 'neutral'">{{ row.access === 'rw' ? $t('iot.rw') : $t('iot.ro') }}</HmTag></template></el-table-column>
              <el-table-column :label="$t('iot.tag')" min-width="150"><template #default="{ row }"><span class="hm-mono small">{{ row.tag || '—' }}</span></template></el-table-column>
              <el-table-column :label="$t('iot.role')" width="90"><template #default="{ row }">{{ row.role || '—' }}</template></el-table-column>
              <el-table-column width="110" fixed="right"><template #default="{ row, $index }">
                <el-button link type="primary" size="small" :disabled="locked" @click="editItem('properties', $index)">{{ $t('iot.edit') }}</el-button>
                <el-button link type="danger" size="small" :disabled="locked" @click="removeItem('properties', $index)">{{ $t('iot.del') }}</el-button></template></el-table-column>
            </el-table>
          </HmCard>
          <div class="grid split mt">
            <HmCard :title="$t('iot.services')" flush>
              <template #actions><el-button size="small" :disabled="locked" data-test="iot-svc-add" @click="editItem('services', null)"><el-icon><Plus /></el-icon>{{ $t('iot.addSvc') }}</el-button></template>
              <el-table :data="tsl.services" size="small" data-test="iot-svcs">
                <el-table-column :label="$t('iot.ident')" width="130"><template #default="{ row }"><span class="hm-mono">{{ row.id }}</span></template></el-table-column>
                <el-table-column :label="$t('iot.name')" min-width="110"><template #default="{ row }">{{ row.name }} <HmTag v-if="row.danger" tone="bad">{{ $t('iot.danger') }}</HmTag></template></el-table-column>
                <el-table-column :label="$t('iot.inputs')" min-width="120"><template #default="{ row }">{{ (row.input || []).map((x: any) => x.name).join(', ') || '—' }}</template></el-table-column>
                <el-table-column width="110"><template #default="{ row, $index }">
                  <el-button link type="primary" size="small" :disabled="locked" @click="editItem('services', $index)">{{ $t('iot.edit') }}</el-button>
                  <el-button link type="danger" size="small" :disabled="locked" @click="removeItem('services', $index)">{{ $t('iot.del') }}</el-button></template></el-table-column>
              </el-table>
            </HmCard>
            <HmCard :title="$t('iot.events')" flush>
              <template #actions><el-button size="small" :disabled="locked" data-test="iot-ev-add" @click="editItem('events', null)"><el-icon><Plus /></el-icon>{{ $t('iot.addEv') }}</el-button></template>
              <el-table :data="tsl.events" size="small" data-test="iot-evs">
                <el-table-column :label="$t('iot.ident')" width="130"><template #default="{ row }"><span class="hm-mono">{{ row.id }}</span></template></el-table-column>
                <el-table-column prop="name" :label="$t('iot.name')" min-width="110" />
                <el-table-column :label="$t('iot.level')" width="80"><template #default="{ row }"><HmTag :tone="LEVEL_TONE[row.level] || 'neutral'">{{ levelLab(row.level) }}</HmTag></template></el-table-column>
                <el-table-column width="110"><template #default="{ row, $index }">
                  <el-button link type="primary" size="small" :disabled="locked" @click="editItem('events', $index)">{{ $t('iot.edit') }}</el-button>
                  <el-button link type="danger" size="small" :disabled="locked" @click="removeItem('events', $index)">{{ $t('iot.del') }}</el-button></template></el-table-column>
              </el-table>
            </HmCard>
          </div>
        </el-tab-pane>

        <el-tab-pane :label="$t('iot.tabMapping')" name="map">
          <HmToolbar>
            <div class="rs"><RefSelect v-model="mapEq" entity="equipment" /></div>
            <span class="small t3">{{ $t('iot.mapHelp') }}</span>
            <template #right><el-button size="small" :disabled="locked" data-test="iot-map-auto" @click="autoMap">{{ $t('iot.autoMap') }}</el-button></template>
          </HmToolbar>
          <HmCard flush class="mt-s">
            <el-table :data="mapping?.rows || []" size="small" data-test="iot-mapping">
              <el-table-column :label="$t('iot.property')" min-width="140"><template #default="{ row }">{{ row.name }} <span class="hm-mono small t3">{{ row.id }}</span></template></el-table-column>
              <el-table-column :label="$t('iot.tag')" min-width="170"><template #default="{ row }">
                <span v-if="row.tag" class="hm-mono">{{ row.tag }}</span><span v-else-if="row.suggest" class="t3">{{ $t('iot.suggestIs', [row.suggest]) }}</span><span v-else>—</span></template></el-table-column>
              <el-table-column :label="$t('iot.onEquip')" width="150"><template #default="{ row }">
                <HmTag v-if="row.exists" tone="ok">{{ row.protocol || $t('iot.exists') }}</HmTag><HmTag v-else tone="neutral">{{ $t('iot.noPoint') }}</HmTag></template></el-table-column>
              <el-table-column :label="$t('iot.latest')" min-width="140"><template #default="{ row }">{{ row.latest ? `${row.latest.v} · ${short(row.latest.t)}` : '—' }}</template></el-table-column>
            </el-table>
          </HmCard>
          <p class="small t3">{{ $t('iot.mapNote') }}</p>
        </el-tab-pane>

        <el-tab-pane :label="$t('iot.tabDevices', [devs.length])" name="devs">
          <HmToolbar>
            <el-button size="small" type="primary" data-test="iot-from-eq" :disabled="!p.template" @click="fromEquipment">{{ $t('iot.fromEquip') }}</el-button>
            <span class="small t3">{{ p.template ? $t('iot.fromEquipHelp', [p.template__label]) : $t('iot.fromEquipNoTpl') }}</span>
          </HmToolbar>
          <HmCard flush class="mt-s">
            <el-table :data="devs" size="small" @row-click="(r: any) => router.push(`/iot/devices/${r.id}`)">
              <el-table-column prop="code" :label="$t('iot.code')" width="130" />
              <el-table-column prop="name" :label="$t('iot.name')" min-width="150" />
              <el-table-column :label="$t('iot.equipment')" min-width="130"><template #default="{ row }">{{ row.equipment__label || '—' }}</template></el-table-column>
              <el-table-column :label="$t('iot.state')" width="90"><template #default="{ row }"><HmTag :tone="STATE_TONE[row.state] || 'neutral'">{{ enumLab('thing_device', 'state', row.state) }}</HmTag></template></el-table-column>
              <el-table-column prop="fw_version" :label="$t('iot.fw')" width="90" />
            </el-table>
          </HmCard>
        </el-tab-pane>
        <el-tab-pane :label="$t('iot.tabFirmware', [fws.length])" name="fw">
          <HmCard flush>
            <el-table :data="fws" size="small">
              <el-table-column prop="code" :label="$t('iot.code')" width="90" />
              <el-table-column prop="version" :label="$t('iot.version')" width="100" />
              <el-table-column prop="name" :label="$t('iot.name')" min-width="160" />
              <el-table-column :label="$t('iot.status')" width="90"><template #default="{ row }">{{ enumLab('thing_firmware', 'status', row.status) }}</template></el-table-column>
              <el-table-column prop="file_name" :label="$t('iot.file')" min-width="140" />
            </el-table>
          </HmCard>
          <el-button class="mt-s" size="small" @click="router.push('/iot/ota')">{{ $t('iotNav.ota') }}</el-button>
        </el-tab-pane>
      </el-tabs>
    </template>
    <el-skeleton v-else :rows="6" animated />

    <input ref="fileIn" type="file" accept=".json,application/json" style="display: none" @change="onFile" />

    <!-- product basic info -->
    <el-dialog v-model="showEdit" :title="ef.id ? $t('iot.editBasic') : $t('iot.newProduct')" width="560px" data-test="iot-prod-dlg">
      <el-form label-width="110px" size="small">
        <el-form-item :label="$t('iot.code')"><el-input v-model="ef.code" :disabled="!!ef.id" data-test="iot-prod-code" /></el-form-item>
        <el-form-item :label="$t('iot.name')"><el-input v-model="ef.name" data-test="iot-prod-name" /></el-form-item>
        <el-form-item :label="$t('iot.protocol')"><el-select v-model="ef.protocol" style="width: 100%" data-test="iot-prod-proto">
          <el-option v-for="o in enumOpts('thing_product', 'protocol')" :key="o.value" :label="o.label" :value="o.value" /></el-select></el-form-item>
        <el-form-item :label="$t('iot.nodeType')"><el-select v-model="ef.node_type" style="width: 100%">
          <el-option v-for="o in enumOpts('thing_product', 'node_type')" :key="o.value" :label="o.label" :value="o.value" /></el-select></el-form-item>
        <el-form-item :label="$t('iot.deviceType')"><RefSelect v-model="ef.template" entity="device_template" :label="ef.template__label" /></el-form-item>
        <el-form-item :label="$t('iot.vendorModel')"><el-input v-model="ef.vendor" class="half" /><el-input v-model="ef.model" class="half" /></el-form-item>
        <el-form-item :label="$t('iot.offlineS')"><el-input-number v-model="ef.offline_s" :min="10" :max="86400" /></el-form-item>
        <el-form-item :label="$t('iot.desc')"><el-input v-model="ef.description" type="textarea" :rows="2" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="showEdit = false">{{ $t('iot.cancel') }}</el-button>
        <el-button type="primary" :disabled="!ef.code || !ef.name" data-test="iot-prod-save" @click="saveProduct">{{ $t('iot.save') }}</el-button></template>
    </el-dialog>

    <!-- thing model item -->
    <el-dialog v-model="showItem" :title="itemTitle" width="640px" data-test="iot-item-dlg">
      <el-form v-if="it" label-width="100px" size="small">
        <el-form-item :label="$t('iot.ident')"><el-input v-model="it.id" class="hm-mono" placeholder="spindle_temp" data-test="iot-item-id" /></el-form-item>
        <el-form-item :label="$t('iot.name')"><el-input v-model="it.name" data-test="iot-item-name" /></el-form-item>
        <template v-if="itemKind === 'properties'">
          <el-form-item :label="$t('iot.dtype')"><el-radio-group v-model="it.type"><el-radio-button v-for="(lab, k) in dtypes" :key="k" :value="k">{{ lab }}</el-radio-button></el-radio-group></el-form-item>
          <el-form-item v-if="it.type === 'int' || it.type === 'float'" :label="$t('iot.unitRange')">
            <el-input v-model="it.unit" :placeholder="$t('iot.unit')" class="q" />
            <el-input-number v-model="it.min" controls-position="right" class="q" :placeholder="$t('iot.min')" />
            <el-input-number v-model="it.max" controls-position="right" class="q" :placeholder="$t('iot.max')" />
            <el-input-number v-model="it.step" controls-position="right" class="q" :placeholder="$t('iot.step')" /></el-form-item>
          <el-form-item v-if="it.type === 'enum' || it.type === 'bool'" :label="$t('iot.enumVals')"><el-input v-model="it._enum" type="textarea" :rows="3" :placeholder="it.type === 'bool' ? 'true=On\nfalse=Off' : '0=Stop\n1=Run'" /></el-form-item>
          <el-form-item :label="$t('iot.access')"><el-radio-group v-model="it.access"><el-radio-button value="r">{{ $t('iot.ro') }}</el-radio-button><el-radio-button value="rw">{{ $t('iot.rw') }}</el-radio-button></el-radio-group></el-form-item>
          <el-form-item :label="$t('iot.tag')"><el-select v-model="it.tag" filterable allow-create clearable style="width: 100%" :placeholder="$t('iot.tagPh')">
            <el-option v-for="t in tagChoices" :key="t.name" :label="t.name + (t.role ? ` · ${t.role}` : '')" :value="t.name" /></el-select></el-form-item>
          <el-form-item v-if="it.access === 'rw'" :label="$t('iot.wtag')"><el-input v-model="it.wtag" :placeholder="$t('iot.wtagPh')" /></el-form-item>
          <el-form-item :label="$t('iot.role')"><el-select v-model="it.role" clearable style="width: 200px"><el-option v-for="r in roles" :key="r" :label="r" :value="r" /></el-select>
            <el-checkbox v-model="it.history" class="ml">{{ $t('iot.history') }}</el-checkbox></el-form-item>
        </template>
        <template v-if="itemKind === 'services'">
          <el-form-item :label="$t('iot.call')"><el-radio-group v-model="it.call"><el-radio-button value="async">{{ $t('iot.async') }}</el-radio-button><el-radio-button value="sync">{{ $t('iot.sync') }}</el-radio-button></el-radio-group>
            <el-checkbox v-model="it.danger" class="ml">{{ $t('iot.dangerQ') }}</el-checkbox></el-form-item>
          <el-form-item :label="$t('iot.inputs')"><ParamRows v-model="it.input" /></el-form-item>
          <el-form-item :label="$t('iot.outputs')"><ParamRows v-model="it.output" /></el-form-item>
          <el-form-item v-if="p?.protocol === 'tags'" :label="$t('iot.svcTag')"><el-input v-model="it.tag" class="half" :placeholder="$t('iot.tag')" /><el-input v-model="it.value" class="half" :placeholder="$t('iot.svcValue')" /></el-form-item>
        </template>
        <template v-if="itemKind === 'events'">
          <el-form-item :label="$t('iot.level')"><el-radio-group v-model="it.level"><el-radio-button v-for="l in ['info', 'warn', 'fault']" :key="l" :value="l">{{ levelLab(l) }}</el-radio-button></el-radio-group></el-form-item>
          <el-form-item :label="$t('iot.outputs')"><ParamRows v-model="it.output" /></el-form-item>
        </template>
        <el-form-item :label="$t('iot.desc')"><el-input v-model="it.desc" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="showItem = false">{{ $t('iot.cancel') }}</el-button>
        <el-button type="primary" :disabled="!it?.id" data-test="iot-item-ok" @click="applyItem">{{ $t('iot.ok') }}</el-button></template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
// Products and thing models (/iot/products, /iot/products/:id): product list; thing model editor (properties / services / events, saved as one JSON with a
// version), JSON export / import (merge or replace), property → point-table tag mapping (suggested from the device-type template and the equipment's
// points), devices of the product (create from the equipment register), firmware. Published products are locked (unpublish to edit).
import { computed, onMounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { ElMessage } from 'element-plus';
import { $t } from '../i18n';
import { get, post, put, session, tok } from '../api';
import RefSelect from '../components/RefSelect.vue';
import ParamRows from '../iot/ParamRows.vue';
import { LEVEL_TONE, PROTO_TONE, STATE_TONE, enumLab, enumOpts, enumText, parseEnum, protoLab, short } from '../iot/common';

const route = useRoute(), router = useRouter();
const id = computed(() => (route.params.id ? +route.params.id : 0));
const list = ref<any[]>([]), busy = ref(false);
const p = ref<any>(null), tsl = ref<any>({ properties: [], services: [], events: [] }), devs = ref<any[]>([]), fws = ref<any[]>([]), tplPts = ref<any[]>([]);
const dtypes = ref<Record<string, string>>({}), roles = ref<string[]>([]), tab = ref('tsl'), dirty = ref(false), saving = ref(false);
const locked = computed(() => p.value?.status === 'published');
const levelLab = (l: string) => ({ info: $t('iot.lvInfo'), warn: $t('iot.lvWarn'), fault: $t('iot.lvFault') } as any)[l] || l;
const rangeText = (r: any) => [r.unit, r.min !== undefined || r.max !== undefined ? `[${r.min ?? '—'}, ${r.max ?? '—'}]` : '', r.enum ? Object.values(r.enum).join('/') : '']
  .filter(Boolean).join(' ') || '—';

async function loadList() {
  busy.value = true;
  try { list.value = (await get('/api/e/thing_product?size=500')).items; } finally { busy.value = false; }
}
async function load() {
  const r = await get(`/api/iot/products/${id.value}`);
  p.value = r.item; tsl.value = JSON.parse(JSON.stringify(r.tsl)); devs.value = r.devices; fws.value = r.firmware; tplPts.value = r.template_points;
  dtypes.value = r.dtypes; roles.value = r.roles; dirty.value = false;
  loadMapping();
}
watch(id, (v) => { if (v) load(); else loadList(); });
onMounted(() => { if (id.value) load(); else loadList(); });

// product basic info
const showEdit = ref(false), ef = ref<any>({});
function openEdit(row: any) {
  ef.value = row ? { ...row } : { code: '', name: '', protocol: 'mqtt', node_type: 'direct', offline_s: 120 };
  showEdit.value = true;
}
async function saveProduct() {
  const b = { code: ef.value.code, name: ef.value.name, protocol: ef.value.protocol, node_type: ef.value.node_type, template: ef.value.template || null,
    vendor: ef.value.vendor, model: ef.value.model, offline_s: ef.value.offline_s, description: ef.value.description };
  if (ef.value.id) { await put(`/api/e/thing_product/${ef.value.id}`, b); showEdit.value = false; load(); }
  else { const r = await post('/api/e/thing_product', b); showEdit.value = false; router.push(`/iot/products/${r.id}`); }
}
async function doAct(a: string) { const r = await post(`/api/e/thing_product/${id.value}/do/${a}`, {}); if (r.msg) ElMessage.success(r.msg); load(); }

// thing model items
const showItem = ref(false), it = ref<any>(null), itemKind = ref<'properties' | 'services' | 'events'>('properties'), itemIdx = ref<number | null>(null);
const itemTitle = computed(() => ({ properties: $t('iot.prop'), services: $t('iot.svc'), events: $t('iot.ev') } as any)[itemKind.value]);
const tagChoices = computed(() => { const s = new Map<string, any>(); for (const t of tplPts.value) s.set(t.name, t); for (const n of mapping.value?.equipment_points || []) if (!s.has(n)) s.set(n, { name: n }); return [...s.values()]; });
function editItem(kind: 'properties' | 'services' | 'events', idx: number | null) {
  itemKind.value = kind; itemIdx.value = idx;
  const base: any = kind === 'properties' ? { id: '', name: '', type: 'float', access: 'r', history: true } : kind === 'services' ? { id: '', name: '', call: 'async', input: [], output: [] }
    : { id: '', name: '', level: 'info', output: [] };
  const cur = idx === null ? base : JSON.parse(JSON.stringify(tsl.value[kind][idx]));
  it.value = { ...base, ...cur, _enum: enumText(cur.enum) };
  showItem.value = true;
}
function applyItem() {
  const x = { ...it.value };
  if (itemKind.value === 'properties') {
    if (x.type === 'enum' || x.type === 'bool') x.enum = parseEnum(x._enum); else delete x.enum;
    if (!x.tag) delete x.tag;
    if (!x.wtag || x.access !== 'rw') delete x.wtag;
    for (const k of ['min', 'max', 'step']) if (x[k] === null || x[k] === undefined || x.type === 'bool' || x.type === 'enum' || x.type === 'text') delete x[k];
  }
  delete x._enum;
  const arr = tsl.value[itemKind.value];
  if (arr.some((y: any, i: number) => y.id === x.id && i !== itemIdx.value)) { ElMessage.error($t('iot.dupIdent', [x.id])); return; }
  if (itemIdx.value === null) arr.push(x); else arr[itemIdx.value] = x;
  showItem.value = false; dirty.value = true;
}
function removeItem(kind: string, idx: number) { tsl.value[kind].splice(idx, 1); dirty.value = true; }
async function saveTsl() {
  saving.value = true;
  try { const r = await put(`/api/iot/products/${id.value}/tsl`, { tsl: tsl.value }); ElMessage.success(r.msg); await load(); } finally { saving.value = false; }
}

// export / import
function exportJson() { window.open(`/api/iot/products/${id.value}/export?token=${tok()}`, '_blank'); }
const fileIn = ref<HTMLInputElement>(), fileMode = ref('merge');
function pickFile(mode: string) { fileMode.value = mode; if (fileIn.value) { fileIn.value.value = ''; fileIn.value.click(); } }
async function onFile(ev: Event) {
  const f = (ev.target as HTMLInputElement).files?.[0];
  if (!f) return;
  const text = await f.text();
  if (fileMode.value === 'new') { const r = await post('/api/iot/products/import', { doc: text }); ElMessage.success(r.msg); router.push(`/iot/products/${r.id}`); return; }
  const r = await post(`/api/iot/products/${id.value}/import`, { doc: text, mode: fileMode.value });
  ElMessage.success(r.msg); load();
}

// mapping
const mapEq = ref<any>(null), mapping = ref<any>(null);
async function loadMapping() {
  mapping.value = await get(`/api/iot/products/${id.value}/mapping` + (mapEq.value ? `?equipment=${mapEq.value}` : ''), true).catch(() => null);
  if (!mapEq.value && mapping.value?.equipment) mapEq.value = mapping.value.equipment.id;
}
watch(mapEq, (v, o) => { if (o !== undefined && v !== o && id.value) loadMapping(); });
async function autoMap() { const r = await post(`/api/iot/products/${id.value}/mapping/auto`, { equipment: mapEq.value }); ElMessage.success(r.msg); load(); }
async function fromEquipment() { const r = await post(`/api/iot/products/${id.value}/devices/from_equipment`, {}); ElMessage.success(r.msg); load(); }
void session;
</script>

<style scoped>
.ml { margin-left: 8px; }
.mb { margin-bottom: 10px; }
.rs { width: 240px; }
.half { width: 48%; margin-right: 2%; }
.q { width: 23%; margin-right: 2%; }
</style>
