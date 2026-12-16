<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter, type RouteRecordRaw } from 'vue-router'
import { SwitchButton } from '@element-plus/icons-vue'
import { useAuthStore } from '@/stores/auth'
import { USER_ROLE_LABELS, type UserRole } from '@/types/enums'
import { allDomainRoutes } from '@/router/modules'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()

interface MenuItem {
  path: string
  title: string
}

const visibleMenus = computed<MenuItem[]>(() => {
  const role = authStore.userRole
  if (!role) return []
  const items: MenuItem[] = []
  const collect = (routes: RouteRecordRaw[], parentPath = '') => {
    for (const r of routes) {
      const fullPath = r.path.startsWith('/') ? r.path : `${parentPath}/${r.path}`.replace(/\/+/g, '/')
      const allowedRoles = r.meta?.roles as UserRole[] | undefined
      const hidden = Boolean(r.meta?.hiddenInMenu)
      const title = r.meta?.title as string | undefined
      const roleMatched = !allowedRoles || allowedRoles.includes(role)
      if (roleMatched && !hidden && title && !r.children?.length) {
        items.push({ path: fullPath, title })
      }
      if (r.children?.length && roleMatched) {
        collect(r.children, fullPath)
      }
    }
  }
  collect(allDomainRoutes)
  return items
})

const systemTitle = computed(() => {
  const role = authStore.userRole
  if (role === 'expert' || role === 'expert_leader') {
    return '论文评审系统专家组'
  }
  if (role === 'institute_admin') {
    return '四川省评估院本科论文抽检系统（评估院端）'
  }
  if (role === 'academic_affairs') {
    return '本科论文抽检系统（教务处端）'
  }
  if (role === 'college') {
    return '本科论文抽检系统（二级学院端）'
  }
  return '四川省评估院本科论文抽检系统'
})

const identitySummary = computed(() => {
  const u = authStore.user
  if (!u) return ''
  const roleLabel = USER_ROLE_LABELS[u.role]
  const orgPart = u.college_name || u.school_name || '四川省教育评估院'
  return `${u.real_name || u.username} · ${orgPart} (${roleLabel})`
})

async function handleLogout() {
  await authStore.logout()
  await router.replace('/login')
}
</script>

<template>
  <div class="shell-root">
    <header class="shell-header">
      <div class="shell-brand">{{ systemTitle }}</div>
      <div class="shell-actions">
        <span v-if="identitySummary" class="shell-user">{{ identitySummary }}</span>
        <el-button link class="logout-btn" @click="handleLogout">
          <span>退出登录</span>
          <el-icon class="logout-icon"><SwitchButton /></el-icon>
        </el-button>
      </div>
    </header>

    <div class="shell-body">
      <aside class="shell-sidebar">
        <nav class="menu-list">
          <router-link
            v-for="item in visibleMenus"
            :key="item.path"
            :to="item.path"
            class="menu-item"
            :class="{ active: route.path === item.path }"
          >
            {{ item.title }}
          </router-link>
        </nav>
      </aside>

      <main class="shell-content">
        <div class="content-card">
          <router-view />
        </div>
      </main>
    </div>
  </div>
</template>

<style scoped>
.shell-root {
  display: flex;
  flex-direction: column;
  height: 100vh;
  overflow: hidden;
}

.shell-header {
  height: 56px;
  flex-shrink: 0;
  background: linear-gradient(90deg, #1677ff 0%, #2563eb 100%);
  color: #ffffff;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 24px;
  box-shadow: 0 2px 8px rgba(22, 119, 255, 0.18);
  z-index: 20;
}

.shell-brand {
  font-size: 18px;
  font-weight: 600;
  letter-spacing: 0.5px;
}

.shell-actions {
  display: flex;
  align-items: center;
  gap: 20px;
}

.shell-user {
  font-size: 13px;
  opacity: 0.92;
}

.logout-btn {
  color: #ffffff !important;
  font-size: 14px;
}

.logout-icon {
  margin-left: 6px;
}

.shell-body {
  display: flex;
  flex: 1;
  min-height: 0;
}

.shell-sidebar {
  width: 210px;
  flex-shrink: 0;
  background: linear-gradient(180deg, #3b82f6 0%, #1d4ed8 100%);
  padding-top: 8px;
  overflow-y: auto;
}

.menu-list {
  display: flex;
  flex-direction: column;
}

.menu-item {
  display: block;
  padding: 14px 20px;
  color: #ffffff;
  text-decoration: none;
  font-size: 15px;
  text-align: center;
  transition: background-color 0.2s, color 0.2s;
}

.menu-item:hover {
  background-color: rgba(255, 255, 255, 0.16);
}

.menu-item.active {
  background-color: #ffffff;
  color: #1677ff;
  font-weight: 600;
}

.shell-content {
  flex: 1;
  overflow-y: auto;
  padding: 20px;
  background-color: #f3f5f8;
}

.content-card {
  min-height: calc(100vh - 96px);
  background-color: #ffffff;
  border-radius: 8px;
  padding: 24px;
  box-shadow: 0 2px 12px rgba(15, 23, 42, 0.05);
}
</style>
