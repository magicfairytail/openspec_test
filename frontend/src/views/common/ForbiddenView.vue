<script setup lang="ts">
import { useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'

const router = useRouter()
const authStore = useAuthStore()

function goHome() {
  router.replace(authStore.defaultHomePath)
}
</script>

<template>
  <div class="forbidden-wrap">
    <el-result
      icon="warning"
      title="403 无权访问"
      sub-title="您当前登录的角色或组织层级无权访问该页面。"
    >
      <template #extra>
        <el-button type="primary" @click="goHome">返回我的工作台</el-button>
      </template>
    </el-result>
  </div>
</template>

<style scoped>
.forbidden-wrap {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background-color: var(--sc-bg-page);
}
</style>
