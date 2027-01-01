<template>
  <div class="page" data-test="nowhere">
    <HmEmpty icon="search" :title="$t('forbidden.nowhere')" :desc="$t('forbidden.nowhereText')" />
    <div class="acts"><el-button type="primary" @click="router.push('/')">{{ $t('featureOff.backToHome') }}</el-button></div>
  </div>
</template>

<script setup lang="ts">
// An address that belongs to no page (typed wrong, an old bookmark): say so instead of an empty main area
import { useRouter } from 'vue-router';

const router = useRouter();
</script>

<style scoped>
.page { padding-top: 60px; }
.acts { display: flex; justify-content: center; margin-top: 16px; }
</style>
