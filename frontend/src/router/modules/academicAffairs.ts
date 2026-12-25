import type { RouteRecordRaw } from 'vue-router'
import { UserRole } from '@/types/enums'

/** Track 2（学校教务处全栈线）独占路由模块 */
const academicAffairsRoutes: RouteRecordRaw[] = [
  {
    path: '/academic-affairs/review-queue',
    name: 'AcademicAffairsReviewQueue',
    component: () => import('@/views/common/PlaceholderView.vue'),
    meta: { title: '校级论文审核', roles: [UserRole.ACADEMIC_AFFAIRS], track: 'Track 2 教务处线' },
  },
  {
    path: '/academic-affairs/results',
    name: 'AcademicAffairsResults',
    component: () => import('@/views/common/PlaceholderView.vue'),
    meta: { title: '全校抽检结果', roles: [UserRole.ACADEMIC_AFFAIRS], track: 'Track 2 教务处线' },
  },
  {
    path: '/academic-affairs/colleges',
    name: 'AcademicAffairsColleges',
    component: () => import('@/views/common/PlaceholderView.vue'),
    meta: { title: '二级学院管理', roles: [UserRole.ACADEMIC_AFFAIRS], track: 'Track 2 教务处线' },
  },
  {
    path: '/academic-affairs/school-info',
    name: 'AcademicAffairsSchoolInfo',
    component: () => import('@/views/common/PlaceholderView.vue'),
    meta: {
      title: '学校信息',
      roles: [UserRole.ACADEMIC_AFFAIRS],
      allowFirstLogin: true,
      track: 'Track 2 教务处线',
    },
  },
]

export default academicAffairsRoutes
