import { http } from '@/utils/http'
import type { PageData } from '@/types/enums'

/** Track 4（专家与专家组组长端）REST API 客户端。 */

export interface ExpertProfile {
  id: number
  username_masked: string
  role: string
  real_name: string
  organization: string
  title: string
  major_field: string
  school_id: number | null
  school_name: string | null
  is_external: boolean
  bank_name: string | null
  bank_card_masked: string | null
  id_card_masked: string | null
  phone_masked: string | null
  email_masked: string | null
  profile_completed: boolean
}

export interface ExpertProfilePayload {
  real_name?: string
  organization?: string
  title?: string
  major_field?: string
  bank_card?: string
  bank_name?: string
  id_card?: string
}

export interface BindCodePayload {
  channel: 'sms' | 'email'
  target: string
}

export interface BindContactPayload extends BindCodePayload {
  code: string
}

export interface BindContactResult {
  bound: boolean
  channel: 'sms' | 'email'
  phone_masked: string | null
  email_masked: string | null
}

export interface ExpertAssignmentItem {
  assignment_id: number
  anonymous_code: string
  title: string
  major: string
  discipline_category: string
  review_type: string
  status: 'pending' | 'draft' | 'submitted' | 'cancelled' | string
  rubric_id: number | null
  assigned_at: string | null
  due_at: string | null
  submitted_at: string | null
  total_score: number | null
  grade: string | null
  is_submitted: boolean
}

export interface AssignmentListQuery {
  title?: string
  major?: string
  status?: string
  page?: number
  page_size?: number
}

export interface RubricItemDetail {
  id: number
  level1_name: string
  level1_weight: number
  level2_name: string
  level2_description: string
  max_score: number
  sort_order: number
}

export interface RubricDetail {
  id: number
  rubric_name: string
  discipline_category: string
  version: number
  max_score: number
  pass_score: number
  grade_thresholds: Record<string, number>
  items: RubricItemDetail[]
}

export interface ReviewItemScore {
  rubric_item_id: number
  score: number
  remark: string
}

export interface ReviewDraft {
  veto_political: boolean
  veto_academic: boolean
  veto_reason: string | null
  comment: string
  item_scores: ReviewItemScore[]
  is_draft: boolean
  submitted_at: string | null
  total_score: number | null
  grade: string | null
}

export interface AssignmentDetail {
  assignment_id: number
  anonymous_code: string
  title: string
  major: string
  discipline_category: string
  thesis_type: string
  review_type: string
  status: string
  assigned_at: string | null
  due_at: string | null
  rubric_id: number | null
  rubric: RubricDetail | null
  has_main_thesis: boolean
  draft: ReviewDraft
}

export interface ReviewSubmitPayload {
  veto_political: boolean
  veto_academic: boolean
  veto_reason?: string | null
  comment: string
  item_scores: ReviewItemScore[]
}

export interface ReviewSubmitResult {
  assignment_status: 'submitted'
  total_score: number
  grade: string
  is_passed: boolean
  thesis_status: string
  avg_score: number | null
  final_grade: string | null
}

export interface DispatchPoolItem {
  thesis_id: number
  thesis_code: string
  title: string
  school_id: number
  school_name: string | null
  major: string
  discipline_category: string
  review_type: string
  round_no: number
  submitted_at: string | null
}

export interface DispatchPoolQuery {
  title?: string
  major?: string
  discipline_category?: string
  page?: number
  page_size?: number
}

export interface AvailableExpert {
  user_id: number
  real_name: string
  organization: string
  title: string
  major_field: string
  school_id: number | null
  school_name: string | null
  is_external: boolean
}

export interface AvailableExpertQuery {
  thesis_id: number
  major?: string
  cross_major?: boolean
  page?: number
  page_size?: number
}

export interface DispatchPayload {
  thesis_id: number
  dispatch_mode: 'auto' | 'manual'
  expert_user_ids?: number[]
  auto_count?: number
  due_days?: number
}

export interface DispatchResult {
  thesis_id: number
  round_no: number
  rubric_id: number
  due_at: string
  target_expert_count: number
  assigned_expert_ids: number[]
  thesis_status: string
}

export interface SupplementDispatchPayload {
  expert_user_ids: number[]
  due_days?: number
}

export interface SupplementDispatchResult {
  thesis_id: number
  added_assignment_ids: number[]
  active_expert_count: number
  target_expert_count: number
  due_at: string
}

export interface ReassignPayload {
  new_expert_user_id: number
  reason?: string
  due_days?: number
}

export interface LeaderResultItem {
  thesis_id: number
  thesis_code: string
  title: string
  school_id: number
  school_name: string | null
  major: string
  discipline_category: string
  status: string
  review_type: string
  avg_score: number | null
  final_grade: string | null
  feedback_pushed: boolean
  feedback_version: number
  round_no: number
  target_expert_count: number
  active_expert_count: number
  submitted_expert_count: number
  due_at: string | null
}

export interface LeaderResultQuery {
  status?: string
  review_type?: string
  discipline_category?: string
  assigned_by?: number
  title?: string
  page?: number
  page_size?: number
}

export interface LeaderExpertDetail {
  assignment_id: number
  expert_user_id: number
  expert_name: string
  organization: string
  username_masked: string
  assignment_status: string
  due_at: string | null
  submitted_at: string | null
  veto_political: boolean
  veto_academic: boolean
  veto_reason: string | null
  comment: string
  total_score: number | null
  grade: string | null
  result: 'PASSED' | 'FAILED' | null
  item_scores: Array<{
    rubric_item_id: number
    score: number
    max_score_snapshot: number
    remark: string
  }>
}

export interface LeaderResultDetail {
  thesis_id: number
  thesis_code: string
  title: string
  school_id: number
  school_name: string | null
  college_id: number
  major: string
  discipline_category: string
  review_type: string
  status: string
  avg_score: number | null
  final_grade: string | null
  feedback_pushed: boolean
  feedback_version: number
  current_round_no: number
  target_expert_count: number
  experts: LeaderExpertDetail[]
  files: Array<{
    id: number
    file_role: string
    original_name: string
    mime_type: string
    file_size: number
    version: number
    is_current: boolean
  }>
}

export interface FeedbackPayload {
  expected_round_no: number
  summary_comment: string
  sanitized_expert_opinions?: Array<{
    expert_alias: string
    comment: string
    veto_reason?: string | null
  }>
}

export interface FeedbackResult {
  feedback_id: number
  round_no: number
  thesis_status: 'PASSED' | 'FAILED'
  feedback_pushed: boolean
}

export interface BlobDownload {
  blob: Blob
  filename: string
}

function filenameFromDisposition(value: string | undefined, fallback: string): string {
  if (!value) return fallback
  const utf8 = /filename\*=UTF-8''([^;]+)/i.exec(value)
  if (utf8?.[1]) {
    try {
      return decodeURIComponent(utf8[1])
    } catch {
      return fallback
    }
  }
  const plain = /filename="?([^";]+)"?/i.exec(value)
  return plain?.[1] || fallback
}

async function download(url: string, fallback: string): Promise<BlobDownload> {
  const response = await http.raw.get<Blob>(url, { responseType: 'blob' })
  return {
    blob: response.data,
    filename: filenameFromDisposition(response.headers['content-disposition'], fallback),
  }
}

const BASE = '/expert'

export const expertApi = {
  getProfile(): Promise<ExpertProfile> {
    return http.get<ExpertProfile>(`${BASE}/profile`)
  },
  completeOnboarding(payload: ExpertProfilePayload): Promise<ExpertProfile> {
    return http.post<ExpertProfile>(`${BASE}/onboarding`, payload)
  },
  updateProfile(payload: ExpertProfilePayload): Promise<ExpertProfile> {
    return http.put<ExpertProfile>(`${BASE}/profile`, payload)
  },
  sendBindCode(payload: BindCodePayload): Promise<{ sent: boolean; ttl_seconds: number }> {
    return http.post(`${BASE}/profile/send-bind-code`, payload)
  },
  bindContact(payload: BindContactPayload): Promise<BindContactResult> {
    return http.post<BindContactResult>(`${BASE}/profile/bind-contact`, payload)
  },

  listAssignments(query: AssignmentListQuery = {}): Promise<PageData<ExpertAssignmentItem>> {
    return http.get<PageData<ExpertAssignmentItem>>(`${BASE}/assignments`, { params: query })
  },
  getAssignment(assignmentId: number): Promise<AssignmentDetail> {
    return http.get<AssignmentDetail>(`${BASE}/assignments/${assignmentId}`)
  },
  getAssignmentPreview(
    assignmentId: number,
  ): Promise<{ blob: Blob; filename: string }> {
    return download(
      `${BASE}/assignments/${assignmentId}/preview-pdf`,
      `anonymous_${assignmentId}_main.pdf`,
    )
  },
  downloadAssignmentBundle(assignmentId: number): Promise<BlobDownload> {
    return download(
      `${BASE}/assignments/${assignmentId}/download-bundle`,
      `anonymous_${assignmentId}_blind_bundle.zip`,
    )
  },
  saveDraft(assignmentId: number, payload: ReviewSubmitPayload): Promise<{ saved: boolean }> {
    return http.post(`${BASE}/assignments/${assignmentId}/save-draft`, payload)
  },
  submitReview(
    assignmentId: number,
    payload: ReviewSubmitPayload,
  ): Promise<ReviewSubmitResult> {
    return http.post<ReviewSubmitResult>(`${BASE}/assignments/${assignmentId}/submit`, payload)
  },

  listDispatchPool(query: DispatchPoolQuery = {}): Promise<PageData<DispatchPoolItem>> {
    return http.get<PageData<DispatchPoolItem>>(`${BASE}/leader/dispatch-pool`, { params: query })
  },
  listAvailableExperts(
    query: AvailableExpertQuery,
  ): Promise<PageData<AvailableExpert>> {
    return http.get<PageData<AvailableExpert>>(`${BASE}/leader/available-experts`, {
      params: query,
    })
  },
  dispatchThesis(payload: DispatchPayload): Promise<DispatchResult> {
    return http.post<DispatchResult>(`${BASE}/leader/dispatch`, payload)
  },
  supplementDispatch(
    thesisId: number,
    payload: SupplementDispatchPayload,
  ): Promise<SupplementDispatchResult> {
    return http.post<SupplementDispatchResult>(
      `${BASE}/leader/theses/${thesisId}/supplement-dispatch`,
      payload,
    )
  },
  urgeAssignment(assignmentId: number): Promise<{ urged: boolean }> {
    return http.post(`${BASE}/leader/assignments/${assignmentId}/urge`, {})
  },
  reassignAssignment(
    assignmentId: number,
    payload: ReassignPayload,
  ): Promise<{
    cancelled_assignment_id: number
    new_assignment_id: number
    new_expert_user_id: number
    due_at: string
  }> {
    return http.post(`${BASE}/leader/assignments/${assignmentId}/reassign`, payload)
  },

  listLeaderResults(query: LeaderResultQuery = {}): Promise<PageData<LeaderResultItem>> {
    return http.get<PageData<LeaderResultItem>>(`${BASE}/leader/results`, { params: query })
  },
  getLeaderResult(thesisId: number): Promise<LeaderResultDetail> {
    return http.get<LeaderResultDetail>(`${BASE}/leader/results/${thesisId}`)
  },
  downloadLeaderBundle(thesisId: number): Promise<BlobDownload> {
    return download(
      `${BASE}/leader/results/${thesisId}/download-bundle`,
      `thesis_${thesisId}_review_bundle.zip`,
    )
  },
  publishFeedback(thesisId: number, payload: FeedbackPayload): Promise<FeedbackResult> {
    return http.post<FeedbackResult>(
      `${BASE}/leader/results/${thesisId}/feedback`,
      payload,
    )
  },
}
