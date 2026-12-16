<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'

const route = useRoute()
const pageTitle = computed(() => (route.meta?.title as string) || '功能模块')
const trackName = computed(() => (route.meta?.track as string) || 'Wave 1')
</script>

<template>
  <el-result icon="info" :title="pageTitle" :sub-title="`该页面归属 ${trackName} 并行轨道（Wave 0 路由外壳占位已就绪）`" />
</template>
