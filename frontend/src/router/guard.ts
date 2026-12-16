import type { Router } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import type { UserRole } from '@/types/enums'

/**
 * 前端认证、五角色 RBAC 与首次登录强引导拦截守卫。
 */
export function setupRouterGuards(router: Router): void {
  router.beforeEach(async (to) => {
    const authStore = useAuthStore()
    const isPublic = Boolean(to.meta?.public)

    if (authStore.isAuthenticated && !authStore.user) {
      await authStore.restoreSession()
    }

    if (isPublic) {
      if (to.path === '/login' && authStore.user) {
        return { path: authStore.defaultHomePath }
      }
      return true
    }

    if (!authStore.user) {
      return { path: '/login', query: { redirect: to.fullPath } }
    }

    // 首次登录强引导拦截（教务处未完善学校信息 / 专家未完善档案并改密）
    const onboarding = authStore.user.onboarding_required_type
    if (onboarding && !to.meta?.allowFirstLogin) {
      return { path: authStore.defaultHomePath }
    }

    const allowedRoles = to.meta?.roles as UserRole[] | undefined
    if (allowedRoles?.length && !allowedRoles.includes(authStore.user.role)) {
      return { path: '/403' }
    }

    return true
  })
}
