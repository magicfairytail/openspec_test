<script setup lang="ts">
/**
 * 评估院端统一状态占位：加载态 / 异常态 / 无权限态 / 空态。
 * 页面主体数据区域按状态切换使用，保证四类非正常态均有明确反馈与重试入口。
 */
withDefaults(
  defineProps<{
    state: 'loading' | 'error' | 'forbidden' | 'empty'
    title?: string
    message?: string
    description?: string
  }>(),
  {},
)

defineEmits<{
  (e: 'retry'): void
}>()
</script>

<template>
  <div v-if="state === 'loading'" class="institute-state" role="status" aria-live="polite">
    <el-skeleton :rows="4" animated />
    <p class="state-hint">{{ message || '数据加载中，请稍候…' }}</p>
  </div>
  <div v-else-if="state === 'forbidden'" class="institute-state">
    <el-result
      icon="warning"
      :title="title || '403 无权访问'"
      :sub-title="message || '仅四川省评估院管理员可访问该功能，当前账号角色无权查看或操作。'"
    />
  </div>
  <div v-else-if="state === 'error'" class="institute-state">
    <el-result icon="error" :title="title || '加载失败'" :sub-title="message || '请求未成功，请检查网络连接后重试。'">
      <template #extra>
        <el-button type="primary" @click="$emit('retry')">重新加载</el-button>
      </template>
    </el-result>
  </div>
  <div v-else class="institute-state">
    <el-empty :description="description || '暂无数据'" />
  </div>
</template>

<style scoped>
.institute-state {
  padding: var(--sc-space-lg) 0;
}

.state-hint {
  margin-top: var(--sc-space-sm);
  font-size: 13px;
  color: var(--sc-text-secondary);
  text-align: center;
}
</style>
