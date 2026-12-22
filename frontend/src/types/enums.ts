/** 跨轨道冻结枚举与统一 API 契约类型（与 backend/app/core/enums.py 1:1 对齐）。 */

export enum UserRole {
  INSTITUTE_ADMIN = 'institute_admin',
  ACADEMIC_AFFAIRS = 'academic_affairs',
  COLLEGE = 'college',
  EXPERT_LEADER = 'expert_leader',
  EXPERT = 'expert',
}

export enum ThesisStatus {
  DRAFT = 'DRAFT',
  PENDING_SCHOOL = 'PENDING_SCHOOL',
  RETURNED = 'RETURNED',
  SUBMITTED = 'SUBMITTED',
  NOT_SAMPLED = 'NOT_SAMPLED',
  SAMPLED = 'SAMPLED',
  REVIEWING = 'REVIEWING',
  REVIEWED_PENDING = 'REVIEWED_PENDING',
  PASSED = 'PASSED',
  FAILED = 'FAILED',
  RECHECK_APPLIED = 'RECHECK_APPLIED',
  RECTIFYING = 'RECTIFYING',
  RECTIFIED = 'RECTIFIED',
  RECTIFIED_CLOSED = 'RECTIFIED_CLOSED',
}

export enum ReviewType {
  INITIAL = 'initial',
  RECHECK = 'recheck',
}

export enum DispatchMode {
  AUTO = 'auto',
  MANUAL = 'manual',
}

export enum ReviewGrade {
  A = 'A',
  B = 'B',
  C = 'C',
  D = 'D',
}

export type OnboardingType =
  | 'change_password'
  | 'school_profile'
  | 'expert_onboarding'
  | null

export interface UserContext {
  id: number
  username: string
  real_name: string
  role: UserRole
  school_id: number | null
  school_name: string | null
  college_id: number | null
  college_name: string | null
  phone_masked: string | null
  email_masked: string | null
  is_first_login: boolean
  must_change_password: boolean
  onboarding_required_type: OnboardingType
}

export interface ApiResponse<T = unknown> {
  code: number
  message: string
  data: T
}

export interface PageData<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}

export const USER_ROLE_LABELS: Record<UserRole, string> = {
  [UserRole.INSTITUTE_ADMIN]: '四川省评估院管理员',
  [UserRole.ACADEMIC_AFFAIRS]: '学校教务处',
  [UserRole.COLLEGE]: '学校二级学院',
  [UserRole.EXPERT_LEADER]: '专家组组长',
  [UserRole.EXPERT]: '普通评审专家',
}

export const ROLE_DEFAULT_HOME: Record<UserRole, string> = {
  [UserRole.INSTITUTE_ADMIN]: '/institute/dashboard',
  [UserRole.ACADEMIC_AFFAIRS]: '/academic-affairs/review-queue',
  [UserRole.COLLEGE]: '/college/results',
  [UserRole.EXPERT_LEADER]: '/expert/leader/results',
  [UserRole.EXPERT]: '/expert/reviews',
}
