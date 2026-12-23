import { http } from '@/utils/http'
import type { PageData, UserRole } from '@/types/enums'

/** Track 1（评估院全栈线）REST API 客户端，契约见 openspec/changes/evaluation-institute-portal/design.md */

/* ==================== 账号与权限中心 ==================== */

export interface AccountItem {
  id: number
  username: string
  real_name: string
  role: UserRole | string
  phone_masked?: string | null
  email_masked?: string | null
  school_id?: number | null
  school_code?: string | null
  school_name?: string | null
  city_code?: string | null
  is_external?: boolean
  major_field?: string | null
  status: number
  must_change_password?: boolean
  is_first_login?: boolean
  token_version?: number
  locked_until?: string | null
  last_login_at?: string | null
  created_at?: string
  updated_at?: string
}

export interface AccountListQuery {
  role?: string
  keyword?: string
  status?: number
  page?: number
  page_size?: number
}

export interface CreateAccountPayload {
  username: string
  real_name: string
  role: UserRole
  phone?: string
  email?: string
  school_code?: string
  school_name?: string
  city_code?: string
  school_id?: number
  is_external?: boolean
  major_field?: string
}

export interface UpdateAccountPayload {
  real_name?: string
  role?: UserRole
  status?: number
  school_id?: number | null
  is_external?: boolean
  major_field?: string
}

export interface CreateAccountResult extends AccountItem {
  temp_password?: string
  initial_password_expires_at?: string
  account?: AccountItem
}

export interface UpdateAccountResult extends AccountItem {
  revoked_conflict_assignments?: number
  account?: AccountItem
}

export interface ResetPasswordResult {
  reset: boolean
  temp_password: string
  initial_password_expires_at: string
  must_change_password: boolean
}

export interface ForceLogoutResult {
  user_id: number
  token_version: number
}

/* ==================== 评审指标模板 ==================== */

export interface GradeThresholds {
  A: number
  B: number
  C: number
  D: number
}

export interface RubricItem {
  id?: number
  rubric_id?: number
  level1_name: string
  level1_weight: number
  level2_name: string
  level2_description?: string
  max_score: number
  sort_order?: number
}

export interface RubricDetail {
  id: number
  rubric_name: string
  discipline_category: string
  max_score: number
  pass_score: number
  grade_thresholds_json: GradeThresholds | string | null
  version: number
  parent_rubric_id?: number | null
  is_default: boolean
  status: number
  items: RubricItem[]
  created_at?: string
  updated_at?: string
}

export interface RubricListQuery {
  discipline_category?: string
  status?: number
  page?: number
  page_size?: number
}

export interface RubricSavePayload {
  rubric_name: string
  discipline_category: string
  max_score: number
  pass_score: number
  grade_thresholds_json: GradeThresholds
  is_default: boolean
  status?: number
  items: RubricItem[]
}

/* ==================== 抽检规则与批次 ==================== */

export interface SamplingRuleDetail {
  id: number
  rule_name: string
  sample_ratio: number
  region_filter?: string | null
  school_filter?: string | null
  major_filter?: string | null
  is_active?: boolean
  updated_at?: string
}

export interface UpdateSamplingRulePayload {
  rule_name?: string
  sample_ratio: number
  region_filter?: string | null
  school_filter?: string | null
  major_filter?: string | null
}

export interface GenerateBatchPayload {
  graduation_year: number
  rule_id?: number
}

export interface GenerateBatchResult {
  batch_id: number
  batch_code: string
  graduation_year: number
  total_candidates: number
  sampled_count: number
  not_sampled_count: number
}

export interface SamplingBatchItem {
  id: number
  batch_code: string
  rule_id?: number
  graduation_year: number
  status: 'active' | 'closed' | 'voided' | string
  sample_ratio?: number
  total_candidates?: number
  sampled_count?: number
  not_sampled_count?: number
  created_at?: string
  closed_at?: string | null
  voided_at?: string | null
  void_reason?: string | null
}

export interface BatchListQuery {
  graduation_year?: number
  status?: string
  page?: number
  page_size?: number
}

export interface BatchThesisItem {
  id?: number
  thesis_id: number
  thesis_code?: string
  title?: string
  thesis_title?: string
  student_name?: string
  school_id?: number
  school_name?: string
  major?: string
  outcome: 'sampled' | 'not_sampled' | string
  status?: string
}

export interface BatchItemQuery {
  outcome?: string
  page?: number
  page_size?: number
}

export interface VoidBatchResult {
  batch_id: number
  status: string
  reverted_count: number
}

export interface CloseBatchResult {
  batch_id: number
  status: string
  closed_at: string
}

/* ==================== 复审审批 ==================== */

export interface RecheckItem {
  id: number
  thesis_id: number
  thesis_code?: string
  thesis_title?: string
  title?: string
  school_id?: number
  school_name?: string
  applicant_name?: string
  reason: string
  status: 'pending' | 'approved' | 'rejected' | string
  decision_comment?: string | null
  decided_at?: string | null
  created_at?: string
  thesis_status?: string
  recheck_count?: number
  review_type?: string
}

export interface RecheckListQuery {
  status?: string
  school_id?: number
  keyword?: string
  page?: number
  page_size?: number
}

export interface DecideRecheckPayload {
  decision: 'approved' | 'rejected'
  decision_comment: string
}

export interface DecideRecheckResult {
  recheck_id: number
  status: string
  thesis_status: string
  review_type: string
  recheck_count: number
}

/* ==================== 系统使用数据大屏 ==================== */

export type DashboardRecord = Record<string, unknown>

export interface DashboardOverview {
  kpi: DashboardRecord
  traffic_stats: DashboardRecord
  monthly_trend: DashboardRecord[]
  school_ranking: DashboardRecord[]
  plagiarism_distribution: DashboardRecord[]
  grade_distribution: DashboardRecord[]
  recent_batches: SamplingBatchItem[]
}

export interface DashboardQuery {
  graduation_year?: number
  year?: number
}

const BASE = '/institute'

export const instituteApi = {
  listAccounts(query: AccountListQuery = {}): Promise<PageData<AccountItem>> {
    return http.get<PageData<AccountItem>>(`${BASE}/accounts`, { params: query })
  },
  createAccount(payload: CreateAccountPayload): Promise<CreateAccountResult> {
    return http.post<CreateAccountResult>(`${BASE}/accounts`, payload)
  },
  updateAccount(userId: number, payload: UpdateAccountPayload): Promise<UpdateAccountResult> {
    return http.put<UpdateAccountResult>(`${BASE}/accounts/${userId}`, payload)
  },
  resetAccountPassword(userId: number): Promise<ResetPasswordResult> {
    return http.post<ResetPasswordResult>(`${BASE}/accounts/${userId}/reset-password`, {})
  },
  forceLogoutAccount(userId: number): Promise<ForceLogoutResult> {
    return http.post<ForceLogoutResult>(`${BASE}/accounts/${userId}/force-logout`, {})
  },

  listRubrics(query: RubricListQuery = {}): Promise<PageData<RubricDetail>> {
    return http.get<PageData<RubricDetail>>(`${BASE}/rubrics`, { params: query })
  },
  createRubric(payload: RubricSavePayload): Promise<RubricDetail> {
    return http.post<RubricDetail>(`${BASE}/rubrics`, payload)
  },
  updateRubric(rubricId: number, payload: RubricSavePayload): Promise<RubricDetail> {
    return http.put<RubricDetail>(`${BASE}/rubrics/${rubricId}`, payload)
  },

  getSamplingRule(): Promise<SamplingRuleDetail> {
    return http.get<SamplingRuleDetail>(`${BASE}/sampling-rule`)
  },
  updateSamplingRule(payload: UpdateSamplingRulePayload): Promise<SamplingRuleDetail> {
    return http.put<SamplingRuleDetail>(`${BASE}/sampling-rule`, payload)
  },
  generateSamplingBatch(payload: GenerateBatchPayload): Promise<GenerateBatchResult> {
    return http.post<GenerateBatchResult>(`${BASE}/sampling-batches/generate`, payload)
  },
  listSamplingBatches(query: BatchListQuery = {}): Promise<PageData<SamplingBatchItem>> {
    return http.get<PageData<SamplingBatchItem>>(`${BASE}/sampling-batches`, { params: query })
  },
  listBatchItems(batchId: number, query: BatchItemQuery = {}): Promise<PageData<BatchThesisItem>> {
    return http.get<PageData<BatchThesisItem>>(`${BASE}/sampling-batches/${batchId}/items`, { params: query })
  },
  voidSamplingBatch(batchId: number, reason: string): Promise<VoidBatchResult> {
    return http.post<VoidBatchResult>(`${BASE}/sampling-batches/${batchId}/void`, { reason })
  },
  closeSamplingBatch(batchId: number): Promise<CloseBatchResult> {
    return http.post<CloseBatchResult>(`${BASE}/sampling-batches/${batchId}/close`, {})
  },

  listRechecks(query: RecheckListQuery = {}): Promise<PageData<RecheckItem>> {
    return http.get<PageData<RecheckItem>>(`${BASE}/rechecks`, { params: query })
  },
  decideRecheck(recheckId: number, payload: DecideRecheckPayload): Promise<DecideRecheckResult> {
    return http.post<DecideRecheckResult>(`${BASE}/rechecks/${recheckId}/decide`, payload)
  },

  getDashboardOverview(query: DashboardQuery = {}): Promise<DashboardOverview> {
    return http.get<DashboardOverview>(`${BASE}/dashboard/overview`, { params: query })
  },
}
