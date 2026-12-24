import type { RouteRecordRaw } from 'vue-router'
import { UserRole } from '@/types/enums'

/** Track 4（专家与专家组组长评审全栈线）独占路由模块 */
const expertRoutes: RouteRecordRaw[] = [
  {
    path: '/expert/reviews',
    name: 'ExpertReviews',
    component: () => import('@/views/expert/ReviewHomeView.vue'),
    meta: { title: '评审主页', roles: [UserRole.EXPERT], track: 'Track 4 专家评审线' },
  },
  {
    path: '/expert/reviews/:assignmentId',
    name: 'ExpertReviewWorkspace',
    component: () => import('@/views/expert/ReviewWorkspaceView.vue'),
    meta: {
      title: '匿名评审工作台',
      roles: [UserRole.EXPERT],
      hiddenInMenu: true,
      track: 'Track 4 专家评审线',
    },
  },
  {
    path: '/expert/leader/results',
    name: 'LeaderResults',
    component: () => import('@/views/expert/LeaderResultsView.vue'),
    meta: { title: '评审结果', roles: [UserRole.EXPERT_LEADER], track: 'Track 4 专家评审线' },
  },
  {
    path: '/expert/leader/dispatch',
    name: 'LeaderDispatch',
    component: () => import('@/views/expert/LeaderDispatchView.vue'),
    meta: { title: '抽取论文推送', roles: [UserRole.EXPERT_LEADER], track: 'Track 4 专家评审线' },
  },
  {
    path: '/expert/profile',
    name: 'ExpertProfile',
    component: () => import('@/views/expert/ProfileView.vue'),
    meta: {
      title: '专家信息',
      roles: [UserRole.EXPERT, UserRole.EXPERT_LEADER],
      allowFirstLogin: true,
      track: 'Track 4 专家评审线',
    },
  },
]

export default expertRoutes
