import { http } from '@/utils/http'
import type { PageData } from '@/types/enums'

export interface ExpertProfile {
  user_id: number
  username: string
  role: string
  real_name: string
  organization: string
  school_id: number | null
  school_name: string | null
  is_external: boolean
  title: string
  major_field: string
  bank_card_masked: string | null
  bank_name: string | null
  id_card_masked: string | null
  phone_masked: string | null
  email_masked: string | null
  profile_completed: boolean
}

export interface ExpertProfilePayload {
  real_name: string
  organization: string
  title: string
  major_field: string
  bank_card?: string
  bank_name?: string
  id_card?: string
}

export interface ExpertAssignmentItem {
  assignment_id: number
  thesis_id: number
  thesis_code: string
  title: string
  major: string
  discipline_category: string
  status: 'pending' | 'draft' | 'submitted'
  review_type: 'initial' | 'recheck'
  round_no: number
  assigned_at: string | null
  due_at: string | null
}

export interface RubricItem {
  rubric_item_id: number
  level1_name: string
  level1_weight: string
  level2_name: string
  level2_description: string
  max_score: string
  sort_order: number
}

export interface ExpertRubric {
  rubric_id: number
  rubric_name: string
  discipline_category: string
  version: number
  max_score: string
  pass_score: string
  grade_thresholds: Record<string, string>
  items: RubricItem[]
}

export interface ReviewItemScore {
  rubric_item_id: number
  score: string
  remark: string
  max_score_snapshot: string
  weight_snapshot: string
}

export interface ExpertReviewRecord {
  veto_political: boolean
  veto_academic: boolean
  veto_reason: string | null
  comment: string
  item_scores: ReviewItemScore[]
  submitted_at: string | null
  total_score: string | null
  grade: string | null
  is_draft: boolean
}

export interface ExpertAssignmentDetail {
  assignment: ExpertAssignmentItem
  rubric: ExpertRubric
  record: ExpertReviewRecord
}

export interface ReviewSubmissionPayload {
  veto_political: boolean
  veto_academic: boolean
  veto_reason?: string
  comment: string
  item_scores: Array<{
    rubric_item_id: number
    score: number
    remark?: string
  }>
}

export interface DispatchPoolItem {
  thesis_id: number
  thesis_code: string
  title: string
  major: string
  discipline_category: string
  school_id: number
  school_name: string
  college_id: number
  college_name: string
  status: string
  review_type: string
  round_no: number
}

export interface AvailableExpert {
  user_id: number
  username: string
  real_name: string
  organization: string
  major_field: string
  school_id: number | null
  is_external: boolean
}

export interface LeaderResultItem {
  thesis_id: number
  thesis_code: string
  title: string
  major: string
  discipline_category: string
  status: string
  review_type: string
  round_no: number
  avg_score: string | null
  final_grade: string | null
  feedback_pushed: boolean
}

export interface LeaderResultExpert {
  assignment_id: number
  expert_user_id: number
  username: string
  real_name: string
  organization: string
  phone_masked: string | null
  status: string
  due_at: string | null
  record: ExpertReviewRecord
}

export interface LeaderResultDetail {
  thesis: {
    thesis_id: number
    thesis_code: string
    title: string
    major: string
    discipline_category: string
    school_id: number
    school_name: string
    college_id: number
    status: string
    review_type: string
    round_no: number
    avg_score: string | null
    final_grade: string | null
    feedback_pushed: boolean
    feedback_version: number
    current_round_target_experts: number
  }
  experts: LeaderResultExpert[]
  files: Array<{
    file_id: number
    file_role: string
    original_name: string
    mime_type: string
    file_size: number
  }>
}

type QueryValue = string | number | boolean | undefined | null

function compactParams(params: Record<string, QueryValue>): Record<string, string | number | boolean> {
  return Object.fromEntries(
    Object.entries(params).filter(([, value]) => value !== undefined && value !== null && value !== ''),
  ) as Record<string, string | number | boolean>
}

async function requestBlob(path: string): Promise<Blob> {
  const response = await http.raw.get<Blob>(path, { responseType: 'blob' })
  return response.data
}

export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

export const expertApi = {
  getProfile(): Promise<ExpertProfile> {
    return http.get<ExpertProfile>('/expert/profile')
  },
  completeOnboarding(payload: ExpertProfilePayload): Promise<{ completed: boolean; profile: ExpertProfile }> {
    return http.post<{ completed: boolean; profile: ExpertProfile }>('/expert/onboarding', payload)
  },
  updateProfile(payload: Partial<ExpertProfilePayload>): Promise<ExpertProfile> {
    return http.put<ExpertProfile>('/expert/profile', payload)
  },
  sendBindCode(payload: { channel: 'sms' | 'email'; target: string }): Promise<{ sent: boolean; ttl_seconds: number }> {
    return http.post<{ sent: boolean; ttl_seconds: number }>('/expert/profile/send-bind-code', payload)
  },
  bindContact(payload: { channel: 'sms' | 'email'; target: string; code: string }): Promise<{ channel: string; masked: string }> {
    return http.post<{ channel: string; masked: string }>('/expert/profile/bind-contact', payload)
  },
  listAssignments(params: {
    title?: string
    major?: string
    status?: string
    page?: number
    page_size?: number
  }): Promise<PageData<ExpertAssignmentItem>> {
    return http.get<PageData<ExpertAssignmentItem>>('/expert/assignments', {
      params: compactParams(params),
    })
  },
  getAssignment(assignmentId: number): Promise<ExpertAssignmentDetail> {
    return http.get<ExpertAssignmentDetail>(`/expert/assignments/${assignmentId}`)
  },
  getAssignmentPdfBlob(assignmentId: number): Promise<Blob> {
    return requestBlob(`/expert/assignments/${assignmentId}/preview-pdf`)
  },
  downloadAssignmentBundle(assignmentId: number): Promise<Blob> {
    return requestBlob(`/expert/assignments/${assignmentId}/download-bundle`)
  },
  saveDraft(assignmentId: number, payload: ReviewSubmissionPayload): Promise<{ assignment_status: string; saved: boolean }> {
    return http.post<{ assignment_status: string; saved: boolean }>(
      `/expert/assignments/${assignmentId}/save-draft`,
      payload,
    )
  },
  submitReview(
    assignmentId: number,
    payload: ReviewSubmissionPayload,
  ): Promise<{
    assignment_status: string
    total_score: string
    grade: string
    grade_label: string
    is_passed: boolean
    thesis_status: string
  }> {
    return http.post(`/expert/assignments/${assignmentId}/submit`, payload)
  },
  listDispatchPool(params: {
    title?: string
    major?: string
    discipline_category?: string
    page?: number
    page_size?: number
  }): Promise<PageData<DispatchPoolItem>> {
    return http.get<PageData<DispatchPoolItem>>('/expert/leader/dispatch-pool', {
      params: compactParams(params),
    })
  },
  listAvailableExperts(params: {
    thesis_id: number
    major?: string
    cross_major?: boolean
    page?: number
    page_size?: number
  }): Promise<PageData<AvailableExpert>> {
    return http.get<PageData<AvailableExpert>>('/expert/leader/available-experts', {
      params: compactParams(params),
    })
  },
  dispatch(payload: {
    thesis_id: number
    dispatch_mode: 'auto' | 'manual'
    expert_user_ids?: number[]
    auto_count?: number
    due_days: number
  }): Promise<{
    thesis_id: number
    round_no: number
    rubric_id: number
    due_at: string
    target_expert_count: number
    assigned_expert_ids: number[]
    thesis_status: string
  }> {
    return http.post('/expert/leader/dispatch', payload)
  },
  supplyDispatch(
    thesisId: number,
    payload: { expert_user_ids: number[]; due_days: number },
  ): Promise<{
    added_assignment_ids: number[]
    active_expert_count: number
    target_expert_count: number
    due_at: string
  }> {
    return http.post(`/expert/leader/theses/${thesisId}/supplement-dispatch`, payload)
  },
  urge(assignmentId: number): Promise<{ urged: boolean }> {
    return http.post<{ urged: boolean }>(`/expert/leader/assignments/${assignmentId}/urge`, {})
  },
  reassign(
    assignmentId: number,
    payload: { new_expert_user_id: number; reason?: string; due_days: number },
  ): Promise<{ cancelled_assignment_id: number; new_assignment_id: number; new_expert_user_id: number; due_at: string }> {
    return http.post(`/expert/leader/assignments/${assignmentId}/reassign`, payload)
  },
  listLeaderResults(params: {
    status?: string
    review_type?: string
    discipline_category?: string
    assigned_by?: number
    title?: string
    page?: number
    page_size?: number
  }): Promise<PageData<LeaderResultItem>> {
    return http.get<PageData<LeaderResultItem>>('/expert/leader/results', {
      params: compactParams(params),
    })
  },
  getLeaderResult(thesisId: number): Promise<LeaderResultDetail> {
    return http.get<LeaderResultDetail>(`/expert/leader/results/${thesisId}`)
  },
  downloadLeaderBundle(thesisId: number): Promise<Blob> {
    return requestBlob(`/expert/leader/results/${thesisId}/download-bundle`)
  },
  pushFeedback(
    thesisId: number,
    payload: {
      expected_round_no: number
      summary_comment: string
      sanitized_expert_opinions?: Array<{ expert_alias: string; comment: string; veto_reason?: string }>
    },
  ): Promise<{ feedback_id: number; round_no: number; thesis_status: string; feedback_pushed: boolean }> {
    return http.post(`/expert/leader/results/${thesisId}/feedback`, payload)
  },
}
