import type { RouteRecordRaw } from 'vue-router'
import { UserRole } from '@/types/enums'

/** Track 1（评估院全栈线）独占路由模块 */
const instituteRoutes: RouteRecordRaw[] = [
  {
    path: '/institute/dashboard',
    name: 'InstituteDashboard',
    component: () => import('@/views/institute/DashboardView.vue'),
    meta: { title: '系统数据大屏', roles: [UserRole.INSTITUTE_ADMIN], track: 'Track 1 评估院线' },
  },
  {
    path: '/institute/accounts',
    name: 'InstituteAccounts',
    component: () => import('@/views/institute/AccountsView.vue'),
    meta: { title: '账号与权限中心', roles: [UserRole.INSTITUTE_ADMIN], track: 'Track 1 评估院线' },
  },
  {
    path: '/institute/rubrics',
    name: 'InstituteRubrics',
    component: () => import('@/views/institute/RubricsView.vue'),
    meta: { title: '评审指标管理', roles: [UserRole.INSTITUTE_ADMIN], track: 'Track 1 评估院线' },
  },
  {
    path: '/institute/sampling-rules',
    name: 'InstituteSamplingRules',
    component: () => import('@/views/institute/SamplingRulesView.vue'),
    meta: { title: '抽取规则与名单', roles: [UserRole.INSTITUTE_ADMIN], track: 'Track 1 评估院线' },
  },
  {
    path: '/institute/rechecks',
    name: 'InstituteRechecks',
    component: () => import('@/views/institute/RechecksView.vue'),
    meta: { title: '复审审批管理', roles: [UserRole.INSTITUTE_ADMIN], track: 'Track 1 评估院线' },
  },
]

export default instituteRoutes
