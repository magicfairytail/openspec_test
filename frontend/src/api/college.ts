import type { AxiosProgressEvent } from 'axios'
import { ApiRequestError, http } from '@/utils/http'
import type { PageData } from '@/types/enums'

const BASE = '/college'
const UPLOAD_TIMEOUT_MS = 120000

export interface RequestOptions {
  silentError?: boolean
}

export interface ThesisCreatePayload {
  graduation_year: number | null
  thesis_type: string
  discipline_category: string | null
  department: string
  major: string
  class_name: string
  student_name: string
  student_no: string
  supervisor: string
  title: string
  abstract: string
  plagiarism_rate: number | null
  blind_confirmed: boolean
}

export type ThesisUpdatePayload = ThesisCreatePayload

export interface ThesisFileItem {
  id: number
  thesis_id: number
  file_role: string
  original_name: string
  mime_type: string
  file_size: number
  sha256: string
  uploaded_by: number
  version: number
  is_current: boolean
  replaced_by_id: number | null
  created_at: string
}

export interface ExpertOpinionItem {
  expert_alias: string
  total_score: number | null
  grade: string | null
  grade_label: string | null
  is_passed: boolean | null
  veto_triggered: boolean
  veto_reason: string | null
  comment: string
}

export interface PublishedFeedbackItem {
  round_no: number
  summary_comment: string
  avg_score: number | null
  grade: string | null
  grade_label: string | null
  is_passed: boolean | null
  status_snapshot: string
  expert_opinions: ExpertOpinionItem[]
  pushed_at: string
}

export interface RectificationItem {
  id: number
  thesis_id: number
  thesis_code: string
  title: string
  student_name: string
  student_no: string
  major: string
  graduation_year: number
  thesis_status: string
  school_id: number
  college_id: number
  issue_note: string
  status: string
  response_note: string | null
  submit_version: number
  submitted_by: number | null
  submitted_at: string | null
  closed_by: number | null
  closed_at: string | null
  verify_comment: string | null
  created_at: string
  updated_at: string
}

export interface CollegeThesisItem {
  id: number
  thesis_code: string
  title: string
  graduation_year: number
  thesis_type: string
  discipline_category: string
  department: string
  major: string
  class_name: string
  student_name: string
  student_no: string
  supervisor: string
  plagiarism_rate: number | null
  status: string
  status_label: string
  review_type: string
  submission_version: number
  avg_score: number | null
  grade: string | null
  grade_label: string | null
  is_passed: boolean | null
  latest_feedback_round_no: number | null
  created_at: string
  updated_at: string
}

export interface CollegeThesisDetail extends CollegeThesisItem {
  abstract: string
  blind_confirmed: boolean
  school_review_comment: string | null
  last_submitted_main_file_id: number | null
  last_submitted_plagiarism_file_id: number | null
  submitted_at: string | null
  files: ThesisFileItem[]
  latest_feedback: PublishedFeedbackItem | null
  published_feedback_history: PublishedFeedbackItem[]
  rectifications: RectificationItem[]
}

export interface SubmissionResponse {
  thesis_id: number
  submission_version: number
  status: string
}

export interface CsvFailedRow {
  row_no: number
  reason: string
}

export interface CsvImportResponse {
  imported_count: number
  failed_rows: CsvFailedRow[]
}

export interface ResultSummary {
  draft_total: number
  submitted_to_school_total: number
  sampled_total: number
  not_sampled_total: number
  reviewed_total: number
  rechecking_total: number
  returned_total: number
  rectifying_total: number
}

export interface RectificationListQuery {
  status?: string
  page?: number
  page_size?: number
}

export interface ResultListQuery {
  graduation_year?: number
  keyword?: string
  status?: string
  page?: number
  page_size?: number
}

export interface RectificationRespondResponse {
  rectification_id: number
  submit_version: number
  status: string
  thesis_status: string
}

export interface RectificationRespondInput {
  responseNote: string
  rectificationThesis: File | null
  rectificationAttachments?: File[]
}

function compactParams(params: Record<string, unknown>): Record<string, string | number> {
  const result: Record<string, string | number> = {}
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue
    if (typeof value === 'string' || typeof value === 'number') {
      result[key] = value
    }
  }
  return result
}

function progressHandler(
  onProgress?: (percent: number) => void,
): ((event: AxiosProgressEvent) => void) | undefined {
  if (!onProgress) return undefined
  return (event: AxiosProgressEvent) => {
    if (!event.total) return
    const percent = Math.min(100, Math.max(0, Math.round((event.loaded / event.total) * 100)))
    onProgress(percent)
  }
}

function decodeFilename(raw: string): string {
  try {
    return decodeURIComponent(raw)
  } catch {
    return raw
  }
}

export const DISCIPLINE_CATEGORIES: string[] = [
  '通用本科类',
  '哲学',
  '经济学',
  '法学',
  '教育学',
  '文学',
  '历史学',
  '理学',
  '工学',
  '农学',
  '医学',
  '军事学',
  '管理学',
  '艺术学',
  '交叉学科',
]

export const collegeApi = {
  createThesis(payload: ThesisCreatePayload): Promise<CollegeThesisDetail> {
    return http.post<CollegeThesisDetail>(`${BASE}/theses`, payload)
  },

  updateThesis(thesisId: number, payload: ThesisUpdatePayload): Promise<CollegeThesisDetail> {
    return http.put<CollegeThesisDetail>(`${BASE}/theses/${thesisId}`, payload)
  },

  deleteThesis(thesisId: number): Promise<{ deleted: boolean }> {
    return http.delete<{ deleted: boolean }>(`${BASE}/theses/${thesisId}`)
  },

  uploadThesisFile(
    thesisId: number,
    fileRole: 'main_thesis' | 'plagiarism_report' | 'attachment',
    file: File,
    onProgress?: (percent: number) => void,
  ): Promise<ThesisFileItem> {
    const form = new FormData()
    form.append('file_role', fileRole)
    form.append('file', file)
    return http.post<ThesisFileItem>(`${BASE}/theses/${thesisId}/files`, form, {
      timeout: UPLOAD_TIMEOUT_MS,
      onUploadProgress: progressHandler(onProgress),
    })
  },

  deleteThesisFile(thesisId: number, fileId: number): Promise<{ deleted: boolean }> {
    return http.delete<{ deleted: boolean }>(`${BASE}/theses/${thesisId}/files/${fileId}`)
  },

  submitThesis(thesisId: number): Promise<SubmissionResponse> {
    return http.post<SubmissionResponse>(`${BASE}/theses/${thesisId}/submit`, {})
  },

  importCsv(
    file: File,
    onProgress?: (percent: number) => void,
  ): Promise<CsvImportResponse> {
    const form = new FormData()
    form.append('file', file)
    return http.post<CsvImportResponse>(`${BASE}/theses/import-csv`, form, {
      timeout: UPLOAD_TIMEOUT_MS,
      onUploadProgress: progressHandler(onProgress),
    })
  },

  getResultSummary(
    query: { graduation_year?: number } = {},
    options: RequestOptions = {},
  ): Promise<ResultSummary> {
    return http.get<ResultSummary>(`${BASE}/results/summary`, {
      params: compactParams(query),
      silentError: options.silentError,
    })
  },

  listResults(
    query: ResultListQuery = {},
    options: RequestOptions = {},
  ): Promise<PageData<CollegeThesisItem>> {
    return http.get<PageData<CollegeThesisItem>>(`${BASE}/results`, {
      params: compactParams({ ...query }),
      silentError: options.silentError,
    })
  },

  getResultDetail(
    thesisId: number,
    options: RequestOptions = {},
  ): Promise<CollegeThesisDetail> {
    return http.get<CollegeThesisDetail>(`${BASE}/results/${thesisId}`, {
      silentError: options.silentError,
    })
  },

  async exportResultPdf(thesisId: number): Promise<{ blob: Blob; filename: string }> {
    try {
      const response = await http.raw.get<Blob>(`${BASE}/results/${thesisId}/export-pdf`, {
        responseType: 'blob',
        silentError: true,
      })
      const disposition = String(response.headers['content-disposition'] ?? '')
      const match = /filename="?([^";]+)"?/i.exec(disposition)
      return {
        blob: response.data,
        filename: match?.[1] ? decodeFilename(match[1]) : `thesis_${thesisId}_report.pdf`,
      }
    } catch (error) {
      if (error instanceof ApiRequestError) {
        if (error.httpStatus === 409) {
          throw new ApiRequestError(
            '首次反馈发布前暂不可导出 PDF，请等待反馈发布后再试',
            40901,
            error.httpStatus,
            error.data,
          )
        }
        if (error.httpStatus === 403) {
          throw new ApiRequestError(
            '无权导出该论文报告',
            40300,
            error.httpStatus,
            error.data,
          )
        }
        if (error.httpStatus === 404) {
          throw new ApiRequestError(
            '论文不存在或已删除',
            40400,
            error.httpStatus,
            error.data,
          )
        }
      }
      throw error
    }
  },

  listRectifications(
    query: RectificationListQuery = {},
    options: RequestOptions = {},
  ): Promise<PageData<RectificationItem>> {
    return http.get<PageData<RectificationItem>>(`${BASE}/rectifications`, {
      params: compactParams({ ...query }),
      silentError: options.silentError,
    })
  },

  respondRectification(
    rectificationId: number,
    input: RectificationRespondInput,
    onProgress?: (percent: number) => void,
  ): Promise<RectificationRespondResponse> {
    const form = new FormData()
    form.append('response_note', input.responseNote)
    if (input.rectificationThesis) {
      form.append('rectification_thesis', input.rectificationThesis)
    }
    for (const attachment of input.rectificationAttachments ?? []) {
      form.append('rectification_attachments', attachment)
    }
    return http.post<RectificationRespondResponse>(
      `${BASE}/rectifications/${rectificationId}/respond`,
      form,
      {
        timeout: UPLOAD_TIMEOUT_MS,
        onUploadProgress: progressHandler(onProgress),
      },
    )
  },
}
