<script setup lang="ts">
import { computed, onMounted, watch } from 'vue'
import { useRoute, useRouter, type RouteRecordRaw } from 'vue-router'
import { SwitchButton } from '@element-plus/icons-vue'
import { useAuthStore } from '@/stores/auth'
import { USER_ROLE_LABELS, type UserRole } from '@/types/enums'
import { allDomainRoutes } from '@/router/modules'
import NotificationBell from '@/components/NotificationBell.vue'
import { reportDashboardOpen, reportWorkspaceOpen } from '@/utils/accessLog'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()

const DASHBOARD_ROUTE_NAME = 'InstituteDashboard'
const DASHBOARD_PATH_PREFIX = '/institute/dashboard'

function isDashboardRoute(path: string, routeName: string | symbol | null | undefined): boolean {
  return (
    routeName === DASHBOARD_ROUTE_NAME ||
    path === DASHBOARD_PATH_PREFIX ||
    path.startsWith(`${DASHBOARD_PATH_PREFIX}/`)
  )
}

let onDashboard = false

function trackDashboardOpen(path: string, routeName: string | symbol | null | undefined): void {
  const nextOnDashboard = isDashboardRoute(path, routeName)
  if (nextOnDashboard && !onDashboard) {
    reportDashboardOpen(path)
  }
  onDashboard = nextOnDashboard
}

onMounted(() => {
  reportWorkspaceOpen(route.path, authStore.accessToken)
  trackDashboardOpen(route.path, route.name)
})

watch(
  () => route.path,
  (path) => {
    trackDashboardOpen(path, route.name)
  },
)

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
        <NotificationBell />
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
  height: var(--sc-header-height);
  flex-shrink: 0;
  background: var(--sc-header-gradient);
  color: var(--sc-text-inverse);
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 var(--sc-space-xl);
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
  gap: var(--sc-space-lg);
}

.shell-user {
  font-size: 13px;
  opacity: 0.92;
}

.logout-btn {
  color: var(--sc-text-inverse) !important;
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
  width: var(--sc-sidebar-width);
  flex-shrink: 0;
  background: var(--sc-sidebar-gradient);
  padding-top: var(--sc-space-xs);
  overflow-y: auto;
}

.menu-list {
  display: flex;
  flex-direction: column;
}

.menu-item {
  display: block;
  padding: 14px var(--sc-space-lg);
  color: var(--sc-text-inverse);
  text-decoration: none;
  font-size: 15px;
  text-align: center;
  transition: background-color 0.2s, color 0.2s;
}

.menu-item:hover {
  background-color: rgba(255, 255, 255, 0.16);
}

.menu-item.active {
  background-color: var(--sc-bg-card);
  color: var(--sc-primary);
  font-weight: 600;
}

.shell-content {
  flex: 1;
  overflow-y: auto;
  padding: var(--sc-space-lg);
  background-color: var(--sc-bg-page);
}

.content-card {
  min-height: calc(100vh - 96px);
  background-color: var(--sc-bg-card);
  border-radius: var(--sc-radius-lg);
  padding: var(--sc-space-xl);
  box-shadow: var(--sc-shadow-card);
}
</style>
