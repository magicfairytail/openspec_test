import type { RouteRecordRaw } from 'vue-router'
import instituteRoutes from './institute'
import academicAffairsRoutes from './academicAffairs'
import collegeRoutes from './college'
import expertRoutes from './expert'

/** 聚合四条全栈并行业务线路由模块（Wave 1 仅在各自模块文件内扩展） */
export const allDomainRoutes: RouteRecordRaw[] = [
  ...instituteRoutes,
  ...academicAffairsRoutes,
  ...collegeRoutes,
  ...expertRoutes,
]
