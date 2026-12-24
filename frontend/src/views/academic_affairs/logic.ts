export type OnboardingRequiredType =
  | 'change_password'
  | 'school_profile'
  | 'expert_onboarding'
  | null
  | undefined

export const STUDENT_COUNT_MIN = 1
export const STUDENT_COUNT_MAX = 2_147_483_647

/**
 * 学校信息页的模式只看服务端/会话初始档案状态，路由 meta.allowFirstLogin 仅用于守卫放行。
 * onboarding_required_type === 'school_profile' 表示首登待补全；profile_completed === false
 * 是等价的服务端初始档案状态。已完成档案后再次进入一律为原地维护模式。
 */
export function resolveSchoolProfileFirstLogin(
  onboardingRequiredType: OnboardingRequiredType,
  profileCompleted?: boolean | null,
): boolean {
  // 服务端档案状态已返回时以它为准；尚未加载时回退到会话 onboarding 状态。
  if (profileCompleted === true) return false
  if (profileCompleted === false) return true
  return onboardingRequiredType === 'school_profile'
}

export function isValidStudentCount(value: unknown): value is number {
  return (
    typeof value === 'number' &&
    Number.isInteger(value) &&
    value >= STUDENT_COUNT_MIN &&
    value <= STUDENT_COUNT_MAX
  )
}

export interface PreviewableMaterial {
  file_role: string
  version?: number | null
  is_current?: boolean
  original_name?: string | null
  mime_type?: string | null
}

export interface RectificationVersionBrief {
  status: string
  submit_version: number
}

export function isPdfMaterial(file: Pick<PreviewableMaterial, 'original_name'>): boolean {
  return typeof file.original_name === 'string' && file.original_name.trim().toLowerCase().endsWith('.pdf')
}

/**
 * 对齐 service.preview_pdf 的准入条件：
 * - 仅 PENDING_SCHOOL 可预览当前主稿/查重报告（附件不可预览）；
 * - 仅 RECTIFIED 且最新整改单为 submitted、文件版本等于 submit_version 时可预览当前整改稿；
 * - 关闭/退回/其他状态一律不显示预览入口。
 */
export function canPreviewResultFile(
  thesisStatus: string,
  file: PreviewableMaterial,
  rectifications: RectificationVersionBrief[] = [],
): boolean {
  if (!file.is_current || !isPdfMaterial(file)) return false
  if (thesisStatus === 'PENDING_SCHOOL') {
    return file.file_role === 'main_thesis' || file.file_role === 'plagiarism_report'
  }
  if (thesisStatus === 'RECTIFIED' && file.file_role === 'rectification_thesis') {
    const latest = rectifications[rectifications.length - 1]
    return Boolean(
      latest &&
        latest.status === 'submitted' &&
        latest.submit_version > 0 &&
        file.version === latest.submit_version,
    )
  }
  return false
}

/** 整改列表仅 submitted 可预览当前整改稿；pending 无稿，closed 已归档只读。 */
export function canPreviewRectification(status: string): boolean {
  return status === 'submitted'
}

/** 退回答复 409 时清空勾选并按服务端刷新，其它错误不强制刷新。 */
export function shouldRefreshAfterConflict(httpStatus: number | null | undefined): boolean {
  return httpStatus === 409
}
