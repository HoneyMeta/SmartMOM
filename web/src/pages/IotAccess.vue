<template>
  <div class="page" data-test="iot-access">
    <HmPageHead :title="$t('iotNav.access')" :sub="$t('iot.accSub')" />
    <div class="grid split">
      <HmCard :title="$t('iot.accSettings')">
        <el-form v-if="a" label-width="150px" size="small" :disabled="!a.can_manage">
          <div class="sec">{{ $t('iot.accBuiltin') }}</div>
          <el-form-item :label="$t('iot.brokerPort')"><el-input v-model="s.iot_broker_port" placeholder="1883" style="width: 120px" data-test="iot-acc-port" />
            <span class="small t3 ml">{{ $t('iot.brokerPortHelp') }}</span></el-form-item>
          <el-form-item :label="$t('iot.brokerBind')"><el-input v-model="s.iot_broker_bind" :placeholder="a.defaults.iot_broker_bind" style="width: 160px" /></el-form-item>
          <div class="sec">{{ $t('iot.accExternal') }}</div>
          <el-form-item :label="$t('iot.brokerUrl')"><el-input v-model="s.iot_mqtt_url" placeholder="mqtt://emqx.local:1883" /></el-form-item>
          <el-form-item :label="$t('iot.serviceUser')"><el-input v-model="s.iot_mqtt_user" class="half" :placeholder="$t('iot.username')" />
            <el-input v-model="s.iot_mqtt_password" class="half" type="password" show-password :placeholder="$t('iot.password')" /></el-form-item>
          <el-form-item :label="$t('iot.hookToken')"><el-input v-model="s.iot_hook_token" type="password" show-password /></el-form-item>
          <div class="sec">{{ $t('iot.accGeneral') }}</div>
          <el-form-item :label="$t('iot.topicPrefix')"><el-input v-model="s.iot_topic_prefix" :placeholder="a.defaults.iot_topic_prefix" style="width: 160px" /></el-form-item>
          <el-form-item :label="$t('iot.publicUrl')"><el-input v-model="s.iot_public_url" placeholder="http://mom.factory.local:8900" /></el-form-item>
          <el-form-item :label="$t('iot.liveWrite')"><el-switch v-model="live" data-test="iot-acc-live" /><span class="small t3 ml">{{ $t('iot.liveWriteHelp') }}</span></el-form-item>
          <el-form-item :label="$t('iot.playerScripts')"><el-input v-model="s.iot_hls_js" :placeholder="a.defaults.iot_hls_js" /><el-input v-model="s.iot_flv_js" :placeholder="a.defaults.iot_flv_js" class="mt-xs" /></el-form-item>
          <el-form-item><el-button type="primary" data-test="iot-acc-save" @click="save">{{ $t('iot.save') }}</el-button></el-form-item>
        </el-form>
        <p v-if="a && !a.can_manage" class="small t3">{{ $t('iot.accNoPerm') }}</p>
      </HmCard>
      <div class="col">
        <HmCard :title="$t('iot.linkStatus')">
          <div v-if="a" class="st" data-test="iot-acc-link">
            <HmTag :tone="a.link.connected ? 'ok' : 'warn'">{{ a.link.connected ? $t('iot.connected') : $t('iot.notConnected') }}</HmTag>
            <span class="hm-mono small">{{ a.link.url || a.link.status }}</span>
          </div>
          <p v-if="a" class="small t3">{{ $t('iot.linkStats', [a.link.rx, a.link.tx, a.link.errors, a.devices, a.credentials]) }}</p>
        </HmCard>
        <HmCard :title="$t('iot.topicsTitle')" class="mt">
          <table v-if="a" class="tp">
            <tr><th colspan="2">{{ $t('iot.upTopics') }}</th></tr>
            <tr v-for="(t, k) in a.topics.up" :key="'u' + k"><td>{{ topicLab(String(k)) }}</td><td class="hm-mono">{{ t }}</td></tr>
            <tr><th colspan="2">{{ $t('iot.downTopics') }}</th></tr>
            <tr v-for="(t, k) in a.topics.down" :key="'d' + k"><td>{{ topicLab(String(k)) }}</td><td class="hm-mono">{{ t }}</td></tr>
          </table>
          <p class="small t3">{{ $t('iot.topicNote') }}</p>
        </HmCard>
        <HmCard :title="$t('iot.hooksTitle')" class="mt">
          <dl v-if="a" class="hk"><dt>{{ $t('iot.hookAuth') }}</dt><dd class="hm-mono">POST {{ a.hooks.auth }}</dd><dt>{{ $t('iot.hookAcl') }}</dt><dd class="hm-mono">POST {{ a.hooks.acl }}</dd></dl>
          <p class="small t3">{{ $t('iot.hooksNote') }}</p>
        </HmCard>
        <HmCard :title="$t('iot.stepsTitle')" class="mt">
          <ol class="steps small"><li>{{ $t('iot.step1') }}</li><li>{{ $t('iot.step2') }}</li><li>{{ $t('iot.step3') }}</li><li>{{ $t('iot.step4') }}</li></ol>
        </HmCard>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
// Device access (/iot/access): built-in MQTT broker (port / bind) or an external broker (URL + platform service account + HTTP auth / ACL hooks with a
// token), topic prefix, public URL for OTA downloads, the "write to real protocols" switch, player script URLs; link status; topic reference.
import { computed, onMounted, ref } from 'vue';
import { ElMessage } from 'element-plus';
import { $t } from '../i18n';
import { get, put } from '../api';

const a = ref<any>(null), s = ref<any>({});
const live = computed({ get: () => (s.value.iot_live_write || '1') !== '0', set: (v: boolean) => { s.value.iot_live_write = v ? '1' : '0'; } });
const TL: Record<string, string> = { props: 'iot.tProps', event: 'iot.tEvent', ack: 'iot.tAck', status: 'iot.tStatus', 'ota/progress': 'iot.tOtaProgress', cmd: 'iot.tCmd', ota: 'iot.tOta' };
const topicLab = (k: string) => (TL[k] ? $t(TL[k]) : k);
async function load() { a.value = await get('/api/iot/access'); s.value = { ...a.value.settings }; }
async function save() { const r = await put('/api/iot/access', s.value); ElMessage.success(r.msg); setTimeout(load, 1500); }
onMounted(load);
</script>

<style scoped>
.sec { font-weight: 600; margin: 10px 0 6px; color: var(--hm-text-2); }
.ml { margin-left: 8px; }
.half { width: 48%; margin-right: 2%; }
.mt-xs { margin-top: 6px; }
.col { min-width: 0; }
.st { display: flex; gap: 10px; align-items: center; }
.tp { border-collapse: collapse; width: 100%; }
.tp th { text-align: left; font-size: 12px; color: var(--hm-text-3); padding: 6px 0 2px; }
.tp td { padding: 3px 10px 3px 0; font-size: 12px; }
.hk { display: grid; grid-template-columns: 90px 1fr; gap: 4px 10px; margin: 0; font-size: 12px; }
.hk dd { margin: 0; word-break: break-all; }
.steps { padding-left: 18px; margin: 0; display: flex; flex-direction: column; gap: 4px; }
</style>
