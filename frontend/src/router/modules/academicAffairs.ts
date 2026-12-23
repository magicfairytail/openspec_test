import type { RouteRecordRaw } from 'vue-router'
import { UserRole } from '@/types/enums'
import '@/views/academic_affairs/academicAffairs.css'

/** Track 2（学校教务处全栈线）独占路由模块 */
const academicAffairsRoutes: RouteRecordRaw[] = [
  {
    path: '/academic-affairs/review-queue',
    name: 'AcademicAffairsReviewQueue',
    component: () => import('@/views/academic_affairs/ReviewQueueView.vue'),
    meta: { title: '校级论文审核', roles: [UserRole.ACADEMIC_AFFAIRS], track: 'Track 2 教务处线' },
  },
  {
    path: '/academic-affairs/results',
    name: 'AcademicAffairsResults',
    component: () => import('@/views/academic_affairs/ResultsView.vue'),
    meta: { title: '全校抽检结果', roles: [UserRole.ACADEMIC_AFFAIRS], track: 'Track 2 教务处线' },
  },
  {
    path: '/academic-affairs/rectifications',
    name: 'AcademicAffairsRectifications',
    component: () => import('@/views/academic_affairs/RectificationsView.vue'),
    meta: { title: '整改验收管理', roles: [UserRole.ACADEMIC_AFFAIRS], track: 'Track 2 教务处线' },
  },
  {
    path: '/academic-affairs/colleges',
    name: 'AcademicAffairsColleges',
    component: () => import('@/views/academic_affairs/CollegesView.vue'),
    meta: { title: '二级学院管理', roles: [UserRole.ACADEMIC_AFFAIRS], track: 'Track 2 教务处线' },
  },
  {
    path: '/academic-affairs/school-info',
    name: 'AcademicAffairsSchoolInfo',
    component: () => import('@/views/academic_affairs/SchoolInfoView.vue'),
    meta: {
      title: '学校信息',
      roles: [UserRole.ACADEMIC_AFFAIRS],
      // allowFirstLogin 仅供共享路由守卫放行首登引导；页面模式由服务端 onboarding 状态决定。
      allowFirstLogin: true,
      track: 'Track 2 教务处线',
    },
  },
]

export default academicAffairsRoutes
