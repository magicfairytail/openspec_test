<script setup lang="ts">
/**
 * 统一页面/区块标题组件（左侧政务蓝竖条装饰，对齐原型图风格）。
 * 四条业务线的所有主页面顶部均应使用本组件保持视觉一致。
 */
defineProps<{
  title: string
  subtitle?: string
}>()
</script>

<template>
  <div class="sc-page-header">
    <div class="sc-page-header-left">
      <span class="sc-page-header-bar" aria-hidden="true" />
      <div class="sc-page-header-text">
        <h2 class="sc-page-title">{{ title }}</h2>
        <p v-if="subtitle" class="sc-page-subtitle">{{ subtitle }}</p>
      </div>
    </div>
    <div v-if="$slots.extra" class="sc-page-header-extra">
      <slot name="extra" />
    </div>
  </div>
</template>

<style scoped>
.sc-page-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sc-space-md);
  padding-bottom: var(--sc-space-md);
  margin-bottom: var(--sc-space-lg);
  border-bottom: 1px solid var(--sc-border);
}

.sc-page-header-left {
  display: flex;
  align-items: center;
  gap: 10px;
}

.sc-page-header-bar {
  width: 4px;
  height: 20px;
  border-radius: 2px;
  background-color: var(--sc-primary);
  flex-shrink: 0;
}

.sc-page-title {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
  color: var(--sc-text-primary);
  line-height: 1.3;
}

.sc-page-subtitle {
  margin: 4px 0 0;
  font-size: 13px;
  color: var(--sc-text-secondary);
}

.sc-page-header-extra {
  display: flex;
  align-items: center;
  gap: var(--sc-space-xs);
}
</style>
