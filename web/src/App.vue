<template><router-view /><PresentPanel /></template>

<script setup lang="ts">
// Presentation mode: the presenter panel lives outside the shell so it also stays on the full-screen pages
import PresentPanel from './tour/present/PresentPanel.vue';
</script>
