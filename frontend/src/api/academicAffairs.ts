import { ElMessage } from 'element-plus'
import type { AxiosResponse } from 'axios'
import { http } from '@/utils/http'
import type { PageData, ThesisStatus } from '@/types/enums'
import {
  createBrowserPdfAdapter,
  downloadBlob,
  prepareInlineViewer,
  showBlobInViewer,
  withPdfExtension,
} from '@/views/academic_affairs/pdf'

const BASE = '/academic-affairs'

export interface SchoolProfile {
  id: number
  school_code: string
  school_name: string
  province: string
  city_code: string
  city_address: string
  student_count: number
  profile_completed: boolean
}
export type SchoolProfileUpdate = Pick<SchoolProfile, 'school_name' | 'province' | 'city_code' | 'city_address' | 'student_count'>

export interface CollegeItem {
  id: number
  school_id: number
  college_code: string
  college_name: string
  contact_name: string
  contact_phone: string
  status: number
}
export interface CollegeCreatePayload {
  college_code: string
  college_name: string
  contact_name?: string
  contact_phone?: string
}
export type CollegeUpdatePayload = Partial<Pick<CollegeItem, 'college_name' | 'contact_name' | 'contact_phone' | 'status'>>

export interface CollegeAccountItem {
  id: number
  username: string
  real_name: string
  role: string
  school_id: number | null
  college_id: number | null
  college_name: string | null
  status: number
  must_change_password: boolean
  initial_password_expires_at: string | null
  phone_masked: string | null
  email_masked: string | null
  last_login_at: string | null
  locked_until: string | null
}
export interface CollegeAccountCreated extends CollegeAccountItem {
  temp_password: string
}
export interface CollegeAccountCreatePayload {
  username: string
  real_name: string
  college_id: number
  phone?: string
  email?: string
}
export type CollegeAccountUpdatePayload = Partial<Pick<CollegeAccountItem, 'real_name' | 'status'>>
export interface ResetPasswordResult {
  reset: boolean
  user_id: number
  temp_password: string
  initial_password_expires_at: string
  token_version: number
}
export interface ForceLogoutResult {
  user_id: number
  token_version: number
}

export interface ThesisAuditItem {
  thesis_id: number
  thesis_code: string
  title: string
  school_id: number
  college_id: number
  college_name: string
  graduation_year: number
  discipline_category: string
  department: string
  major: string
  student_name: string
  student_no: string
  supervisor: string
  plagiarism_rate: number | null
  submission_version: number
  submitted_at: string | null
  last_submitted_main_file_id: number | null
  last_submitted_plagiarism_file_id: number | null
}
export interface PageQuery {
  page?: number
  page_size?: number
}
export interface AuditQuery extends PageQuery {
  graduation_year?: number | string
  college_id?: number | string
  discipline_category?: string
  keyword?: string
}
export interface ResultQuery extends PageQuery {
  graduation_year?: number | string
  college_id?: number | string
  discipline_category?: string
  status?: ThesisStatus | ''
  keyword?: string
}
export interface ResultSummary {
  draft_total: number
  submitted_to_school_total: number
  submitted_to_institute_total: number
  sampled_total: number
  not_sampled_total: number
  reviewed_total: number
  rechecking_total: number
}
export interface FeedbackSummary {
  round_no: number
  avg_score: number | null
  grade: string | null
  grade_label: string | null
  is_passed: boolean | null
  published_at: string
}
export interface AllowedExpertOpinion {
  expert_alias: string | null
  total_score: number | null
  grade: string | null
  grade_label: string | null
  is_passed: boolean | null
  veto_triggered: boolean | null
  veto_reason: string | null
  comment: string | null
}
export interface PublishedFeedback {
  round_no: number
  summary_comment: string
  avg_score: number | null
  grade: string | null
  grade_label: string | null
  is_passed: boolean | null
  published_at: string
  expert_opinions: AllowedExpertOpinion[]
}
export interface SchoolThesisResultItem {
  thesis_id: number
  thesis_code: string
  title: string
  school_id: number
  college_id: number
  college_name: string
  graduation_year: number
  discipline_category: string
  major: string
  student_name: string
  student_no: string
  supervisor: string
  status: ThesisStatus
  review_type: string
  submission_version: number
  submitted_at: string | null
  latest_feedback: FeedbackSummary | null
}
export interface ThesisFileItem {
  id: number
  file_role: string
  original_name: string
  mime_type: string
  file_size: number
  version: number
  is_current: boolean
  created_at: string
}
export interface RecheckItem {
  id: number
  reason: string
  status: string
  decision_comment: string | null
  decided_at: string | null
  created_at: string
}
export interface RectificationBrief {
  id: number
  status: string
  issue_note: string
  response_note: string | null
  submitted_at: string | null
  submit_version: number
  closed_at: string | null
  verify_comment: string | null
  created_at: string
}
export interface SchoolThesisResultDetail extends Omit<SchoolThesisResultItem, 'latest_feedback'> {
  files: ThesisFileItem[]
  latest_feedback: PublishedFeedback | null
  published_feedback_history: PublishedFeedback[]
  recheck_requests: RecheckItem[]
  rectifications: RectificationBrief[]
}
export interface RectificationItem {
  rectification_id: number
  thesis_id: number
  thesis_code: string
  title: string
  college_id: number
  college_name: string
  graduation_year: number
  student_name: string
  student_no: string
  status: 'pending' | 'submitted' | 'closed'
  issue_note: string
  response_note: string | null
  submitted_at: string | null
  submit_version: number
  verify_comment: string | null
  closed_at: string | null
  created_at: string
}
export interface RectificationQuery extends PageQuery {
  status?: 'pending' | 'submitted' | 'closed' | ''
  college_id?: number | string
  graduation_year?: number | string
}
export interface BatchApproveItem {
  thesis_id: number
  expected_submission_version: number
}
export interface BatchApproveResult {
  approved_count: number
  thesis_ids: number[]
}
export interface StatusResult {
  thesis_id: number
  status: ThesisStatus
}
export interface RecheckResult {
  recheck_id: number
  thesis_status: ThesisStatus
}
export interface RectificationResult {
  rectification_id: number
  thesis_status: ThesisStatus
}
export interface VerifyResult {
  rectification_id: number
  status: string
  thesis_status: ThesisStatus
  submit_version: number
}

function clean(params: object): Record<string, string | number> {
  const result: Record<string, string | number> = {}
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') result[key] = value
  }
  return result
}

async function blobRequest(path: string, filename: string, inline = false): Promise<void> {
  const adapter = createBrowserPdfAdapter()
  let viewer: Window | null = null
  if (inline) {
    // 必须在首个 await 之前同步开窗，避免异步回调被弹窗策略拦截。
    viewer = prepareInlineViewer(adapter)
    if (!viewer) {
      ElMessage.warning('浏览器拦截了 PDF 预览窗口，请允许本站弹出窗口后重试。')
      return
    }
  }
  let response: AxiosResponse<Blob>
  try {
    response = await http.raw.get<Blob>(path, {
      responseType: 'blob',
      timeout: 120000,
      silentError: true,
    })
  } catch (error) {
    viewer?.close()
    let message = '文件获取失败，请稍后重试'
    const data = (error as { response?: { data?: unknown } }).response?.data
    if (data instanceof Blob) {
      try {
        const parsed = JSON.parse(await data.text()) as { message?: string }
        if (parsed.message) message = parsed.message
      } catch {
        // 非 JSON 错误体沿用统一兜底提示。
      }
    }
    ElMessage.error(message)
    throw error
  }
  if (inline && viewer) {
    // 浏览器内联查看：直接导航到完整 PDF Blob URL，不伪造下载链接。
    if (!showBlobInViewer(response.data, viewer, adapter)) {
      viewer.close()
      ElMessage.warning('PDF 预览窗口已关闭，请重新点击预览。')
    }
    return
  }
  // 附件导出/材料包下载才设置 download 并触发下载。
  downloadBlob(response.data, filename, adapter)
}

export const academicAffairsApi = {
  getSchoolProfile: () => http.get<SchoolProfile>(`${BASE}/school-profile`),
  updateSchoolProfile: (payload: SchoolProfileUpdate) => http.put<SchoolProfile>(`${BASE}/school-profile`, payload),
  listColleges: (params: PageQuery & { keyword?: string; status?: number | string }) =>
    http.get<PageData<CollegeItem>>(`${BASE}/colleges`, { params: clean(params) }),
  createCollege: (payload: CollegeCreatePayload) => http.post<CollegeItem>(`${BASE}/colleges`, payload),
  updateCollege: (id: number, payload: CollegeUpdatePayload) => http.put<CollegeItem>(`${BASE}/colleges/${id}`, payload),
  listAccounts: (params: PageQuery & { college_id?: number | string; status?: number | string; keyword?: string }) =>
    http.get<PageData<CollegeAccountItem>>(`${BASE}/college-accounts`, { params: clean(params) }),
  createAccount: (payload: CollegeAccountCreatePayload) => http.post<CollegeAccountCreated>(`${BASE}/college-accounts`, payload),
  updateAccount: (id: number, payload: CollegeAccountUpdatePayload) => http.put<CollegeAccountItem>(`${BASE}/college-accounts/${id}`, payload),
  resetPassword: (id: number) => http.post<ResetPasswordResult>(`${BASE}/college-accounts/${id}/reset-password`),
  forceLogout: (id: number) => http.post<ForceLogoutResult>(`${BASE}/college-accounts/${id}/force-logout`),
  auditQueue: (params: AuditQuery) => http.get<PageData<ThesisAuditItem>>(`${BASE}/theses/audit-queue`, { params: clean(params) }),
  batchApprove: (items: BatchApproveItem[], anonymityVerified: boolean) =>
    http.post<BatchApproveResult>(`${BASE}/theses/batch-approve`, { items, anonymity_verified: anonymityVerified }, { silentError: true }),
  returnThesis: (id: number, reason: string) => http.post<StatusResult>(`${BASE}/theses/${id}/return`, { reason }),
  previewPdf: (id: number, fileRole: string, name = '论文预览.pdf') =>
    blobRequest(`${BASE}/theses/${id}/preview-pdf?file_role=${encodeURIComponent(fileRole)}`, withPdfExtension(name), true),
  downloadBundle: (id: number, name = `校审材料-${id}.zip`) => blobRequest(`${BASE}/theses/${id}/download-bundle`, name),
  summary: (params: { graduation_year?: number | string; college_id?: number | string; discipline_category?: string } = {}) =>
    http.get<ResultSummary>(`${BASE}/results/summary`, { params: clean(params) }),
  results: (params: ResultQuery) => http.get<PageData<SchoolThesisResultItem>>(`${BASE}/results`, { params: clean(params) }),
  detail: (id: number) => http.get<SchoolThesisResultDetail>(`${BASE}/results/${id}`),
  exportPdf: (id: number, name = `评议报告-${id}.pdf`) => blobRequest(`${BASE}/results/${id}/export-pdf`, name),
  requestRecheck: (id: number, reason: string) => http.post<RecheckResult>(`${BASE}/theses/${id}/recheck`, { reason }),
  issueRectification: (id: number, issueNote: string) =>
    http.post<RectificationResult>(`${BASE}/theses/${id}/rectify`, { issue_note: issueNote }),
  rectifications: (params: RectificationQuery = {}) =>
    http.get<PageData<RectificationItem>>(`${BASE}/rectifications`, { params: clean(params) }),
  verifyRectification: (id: number, payload: { decision: 'approved' | 'returned'; expected_submit_version: number; verify_comment: string }) =>
    http.post<VerifyResult>(`${BASE}/rectifications/${id}/verify`, payload),
}
