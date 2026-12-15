<template>
  <el-table :data="rows" size="small" data-test="iot-cmd-table">
    <el-table-column :label="$t('iot.cmdCode')" width="140"><template #default="{ row }"><span class="hm-mono">{{ row.code }}</span></template></el-table-column>
    <el-table-column :label="$t('iot.time')" width="120"><template #default="{ row }">{{ short(row.sent_at || row.created_at) }}</template></el-table-column>
    <el-table-column v-if="showDevice" :label="$t('iot.device')" min-width="130"><template #default="{ row }">{{ row.device__label }}</template></el-table-column>
    <el-table-column prop="summary" :label="$t('iot.cmdContent')" min-width="170" show-overflow-tooltip />
    <el-table-column :label="$t('iot.channel')" width="110"><template #default="{ row }">{{ enumLab('thing_cmd', 'channel', row.channel) }}</template></el-table-column>
    <el-table-column :label="$t('iot.status')" width="90"><template #default="{ row }"><HmTag :tone="CMD_TONE[row.status] || 'neutral'">{{ enumLab('thing_cmd', 'status', row.status) }}</HmTag></template></el-table-column>
    <el-table-column :label="$t('iot.source')" width="90"><template #default="{ row }">{{ enumLab('thing_cmd', 'source', row.source) }}</template></el-table-column>
    <el-table-column prop="user" :label="$t('iot.operator')" width="100" />
    <el-table-column :label="$t('iot.reply')" min-width="150"><template #default="{ row }">
      <span v-if="row.error" class="err small">{{ row.error }}</span><span v-else-if="row.result" class="hm-mono small">{{ JSON.stringify(row.result) }}</span></template></el-table-column>
  </el-table>
</template>

<script setup lang="ts">
// Command records table (device detail, command page).
import { CMD_TONE, enumLab, short } from './common';

withDefaults(defineProps<{ rows: any[]; showDevice?: boolean }>(), { showDevice: false });
</script>

<style scoped>
.err { color: var(--hm-fault-ink); }
</style>
