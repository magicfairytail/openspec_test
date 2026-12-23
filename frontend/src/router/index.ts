import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'
import LayoutShell from '@/components/LayoutShell.vue'
import { allDomainRoutes } from './modules'
import { setupRouterGuards } from './guard'

const routes: RouteRecordRaw[] = [
  {
    path: '/login',
    name: 'Login',
    component: () => import('@/views/auth/LoginView.vue'),
    meta: { public: true, title: '登录' },
  },
  {
    path: '/forgot-password',
    name: 'ForgotPassword',
    component: () => import('@/views/auth/ForgotPasswordView.vue'),
    meta: { public: true, title: '找回密码' },
  },
  {
    path: '/force-change-password',
    name: 'ForceChangePassword',
    component: () => import('@/views/auth/ForceChangePasswordView.vue'),
    meta: { title: '首次修改密码', allowForceChangePassword: true, allowFirstLogin: true },
  },
  {
    path: '/403',
    name: 'Forbidden',
    component: () => import('@/views/common/ForbiddenView.vue'),
    meta: { public: true, title: '无权访问' },
  },
  {
    path: '/',
    component: LayoutShell,
    redirect: '/login',
    children: allDomainRoutes,
  },
  {
    path: '/:pathMatch(.*)*',
    redirect: '/403',
  },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

setupRouterGuards(router)

export default router
