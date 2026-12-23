import type { RouteRecordRaw } from 'vue-router'
import { UserRole } from '@/types/enums'

/** Track 3（学校二级学院全栈线）独占路由模块 */
const collegeRoutes: RouteRecordRaw[] = [
  {
    path: '/college/results',
    name: 'CollegeResults',
    component: () => import('@/views/college/ResultsView.vue'),
    meta: { title: '查询结果', roles: [UserRole.COLLEGE], track: 'Track 3 二级学院线' },
  },
  {
    path: '/college/upload',
    name: 'CollegeUpload',
    component: () => import('@/views/college/UploadMaterialView.vue'),
    meta: { title: '上传材料', roles: [UserRole.COLLEGE], track: 'Track 3 二级学院线' },
  },
  {
    path: '/college/rectifications',
    name: 'CollegeRectifications',
    component: () => import('@/views/college/RectificationsView.vue'),
    meta: { title: '整改通知', roles: [UserRole.COLLEGE], track: 'Track 3 二级学院线' },
  },
]

export default collegeRoutes
