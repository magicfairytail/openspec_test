import type {
  CollegeThesisDetail,
  ThesisCreatePayload,
  ThesisFileItem,
} from '@/api/college'
import { ApiRequestError } from '@/utils/http'
import { ThesisStatus } from '@/types/enums'

export interface ThesisFormModel {
  graduationYear: number | null
  thesisType: string
  disciplineCategory: string
  department: string
  major: string
  className: string
  studentName: string
  studentNo: string
  supervisor: string
  title: string
  abstract: string
  plagiarismRate: number | null
  blindConfirmed: boolean
}

export interface UiErrorContext {
  title: string
  message: string
  fields: string[]
}

export interface SelectOption {
  value: string
  label: string
}

export const THESIS_STATUS_OPTIONS: SelectOption[] = [
  { value: ThesisStatus.DRAFT, label: '草稿' },
  { value: ThesisStatus.PENDING_SCHOOL, label: '待教务处审核' },
  { value: ThesisStatus.RETURNED, label: '退回修改' },
  { value: ThesisStatus.SUBMITTED, label: '已上报评估院' },
  { value: ThesisStatus.NOT_SAMPLED, label: '未抽中' },
  { value: ThesisStatus.SAMPLED, label: '已抽中待派发' },
  { value: ThesisStatus.REVIEWING, label: '评审中' },
  { value: ThesisStatus.REVIEWED_PENDING, label: '待组长反馈' },
  { value: ThesisStatus.PASSED, label: '已通过' },
  { value: ThesisStatus.FAILED, label: '未通过' },
  { value: ThesisStatus.RECHECK_APPLIED, label: '复审申请中' },
  { value: ThesisStatus.RECTIFYING, label: '整改中' },
  { value: ThesisStatus.RECTIFIED, label: '整改已完成' },
  { value: ThesisStatus.RECTIFIED_CLOSED, label: '整改验收关闭' },
]

export const QUICK_GROUP_OPTIONS: SelectOption[] = [
  { value: 'group:reviewing', label: '评审中' },
  { value: 'group:reviewed', label: '已评审' },
  { value: 'group:failed', label: '未通过/整改' },
  { value: 'group:not_sampled', label: '未抽中' },
]

const THESIS_STATUS_LABELS: Record<string, string> = Object.fromEntries(
  THESIS_STATUS_OPTIONS.map((item) => [item.value, item.label]),
)

export const REQUIRED_FIELD_LABELS: Record<string, string> = {
  graduation_year: '毕业届别',
  thesis_type: '论文类型',
  discipline_category: '学科门类',
  department: '院系',
  major: '专业',
  class_name: '班级',
  student_name: '学生姓名',
  student_no: '学号',
  supervisor: '指导教师',
  title: '论文题目',
  abstract: '论文简介',
  plagiarism_rate: '查重率',
  blind_confirmed: '盲审匿名合规确认',
  response_note: '整改说明',
}

export const FILE_ROLE_LABELS: Record<string, string> = {
  main_thesis: '盲审主文档',
  plagiarism_report: '查重报告',
  attachment: '补充附件',
  rectification_thesis: '新版整改论文',
  rectification_attachment: '整改佐证附件',
}

export const FILE_SLOT_MISSING_LABELS: Record<string, string> = {
  main_thesis: '盲审主文档 PDF',
  plagiarism_report: '查重报告 PDF',
}

export function emptyThesisForm(): ThesisFormModel {
  return {
    graduationYear: null,
    thesisType: '毕业论文',
    disciplineCategory: '',
    department: '',
    major: '',
    className: '',
    studentName: '',
    studentNo: '',
    supervisor: '',
    title: '',
    abstract: '',
    plagiarismRate: null,
    blindConfirmed: false,
  }
}

export function formFromDetail(detail: CollegeThesisDetail): ThesisFormModel {
  return {
    graduationYear:
      detail.graduation_year >= 1900 && detail.graduation_year <= 2100
        ? detail.graduation_year
        : null,
    thesisType: detail.thesis_type || '',
    disciplineCategory: detail.discipline_category || '',
    department: detail.department || '',
    major: detail.major || '',
    className: detail.class_name || '',
    studentName: detail.student_name || '',
    studentNo: detail.student_no || '',
    supervisor: detail.supervisor || '',
    title: detail.title || '',
    abstract: detail.abstract || '',
    plagiarismRate: typeof detail.plagiarism_rate === 'number' ? detail.plagiarism_rate : null,
    blindConfirmed: Boolean(detail.blind_confirmed),
  }
}

export function normalizeYear(value: number | null | undefined): number | null {
  if (typeof value !== 'number' || !Number.isFinite(value)) return null
  const year = Math.trunc(value)
  return year >= 1900 && year <= 2100 ? year : null
}

export function normalizeRate(value: number | null | undefined): number | null {
  if (typeof value !== 'number' || !Number.isFinite(value)) return null
  if (value < 0 || value > 100) return null
  return Number(value.toFixed(2))
}

export function buildThesisPayload(form: ThesisFormModel): ThesisCreatePayload {
  return {
    graduation_year: normalizeYear(form.graduationYear),
    thesis_type: (form.thesisType ?? '').trim(),
    discipline_category: form.disciplineCategory || null,
    department: (form.department ?? '').trim(),
    major: (form.major ?? '').trim(),
    class_name: (form.className ?? '').trim(),
    student_name: (form.studentName ?? '').trim(),
    student_no: (form.studentNo ?? '').trim(),
    supervisor: (form.supervisor ?? '').trim(),
    title: (form.title ?? '').trim(),
    abstract: (form.abstract ?? '').trim(),
    plagiarism_rate: normalizeRate(form.plagiarismRate),
    blind_confirmed: Boolean(form.blindConfirmed),
  }
}

export function statusLabel(status: string | null | undefined): string {
  if (!status) return '—'
  return THESIS_STATUS_LABELS[status] ?? status
}

export function fileRoleLabel(role: string): string {
  return FILE_ROLE_LABELS[role] ?? role
}

export function fileStateLabel(file: ThesisFileItem): string {
  if (file.is_current) return '当前生效'
  if (file.file_role === 'attachment' || file.file_role === 'rectification_attachment') {
    return '已移除（留痕）'
  }
  return '历史版本'
}

export function rectificationStatusLabel(status: string): string {
  if (status === 'pending') return '待提交整改'
  if (status === 'submitted') return '已提交待验收'
  if (status === 'closed') return '已验收关闭'
  return status || '—'
}

export function rectificationStatusTagType(
  status: string,
): 'primary' | 'success' | 'warning' | 'danger' | 'info' {
  if (status === 'pending') return 'warning'
  if (status === 'submitted') return 'primary'
  if (status === 'closed') return 'success'
  return 'info'
}

export function reviewTypeLabel(value: string | null | undefined): string {
  if (value === 'recheck') return '复审'
  if (value === 'initial') return '初审'
  return value || '—'
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  const pad = (num: number) => String(num).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

export function formatFileSize(bytes: number | null | undefined): string {
  if (typeof bytes !== 'number' || !Number.isFinite(bytes) || bytes < 0) return '—'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

export function formatRate(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—'
  return `${value.toFixed(2)}%`
}

export function formatScore(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—'
  return value.toFixed(2)
}

function asRecord(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === 'object' ? (value as Record<string, unknown>) : {}
}

function isGenericMessage(message: string): boolean {
  return (
    !message ||
    message.includes('网络请求异常') ||
    message.includes('Network Error') ||
    message.includes('timeout')
  )
}

export function describeSubmitError(error: unknown): UiErrorContext {
  if (!(error instanceof ApiRequestError)) {
    return {
      title: '提交校审失败',
      message: '网络请求异常，请检查网络连接后重试。',
      fields: [],
    }
  }

  const data = asRecord(error.data)
  if (error.code === 42200 && Array.isArray(data.missing_fields)) {
    const fields = data.missing_fields
      .filter((item): item is string => typeof item === 'string')
      .map((field) => REQUIRED_FIELD_LABELS[field] ?? field)
    return {
      title: '暂不能提交校审：必填信息不完整',
      message: '请补全以下必填项后再提交校审，已填写的内容已保留。',
      fields,
    }
  }

  if (error.code === 40000) {
    if (Array.isArray(data.missing_files)) {
      const fields = data.missing_files
        .filter((item): item is string => typeof item === 'string')
        .map((field) => FILE_SLOT_MISSING_LABELS[field] ?? field)
      return {
        title: '暂不能提交校审：材料尚未齐备',
        message: '请先上传盲审主文档 PDF 与查重报告 PDF 后再提交校审。',
        fields,
      }
    }
    if (data.reason === 'main_thesis_changed_requires_new_plagiarism_report') {
      return {
        title: '更换正文后需上传新版查重报告',
        message:
          '盲审主文档已更换，原查重报告不可继续沿用。请上传与新版正文配对的查重报告，并重新勾选盲审匿名合规确认后再提交校审。',
        fields: ['新版查重报告 PDF', '盲审匿名合规确认'],
      }
    }
    return {
      title: '暂不能提交校审',
      message: isGenericMessage(error.message)
        ? '提交信息校验未通过，请检查材料后重试。'
        : error.message,
      fields: [],
    }
  }

  if (error.code === 40002) {
    return {
      title: '提交校审失败：附件未通过安全校验',
      message:
        '当前生效的 .zip 补充附件未通过提交前的匿名安全复扫（压缩包内文件名可能包含学生姓名、学号、导师、学院或学校等身份信息）。请删除或更换该附件后重新提交校审。',
      fields: ['补充附件（.zip 安全复检）'],
    }
  }

  if (error.code === 40901) {
    return {
      title: '当前状态不可提交',
      message: isGenericMessage(error.message)
        ? '论文状态已发生变化，请刷新页面后重试。'
        : error.message,
      fields: [],
    }
  }

  return {
    title: '提交校审失败',
    message: isGenericMessage(error.message) ? '操作未完成，请稍后重试。' : error.message,
    fields: [],
  }
}

export function describeRectificationError(error: unknown): UiErrorContext {
  if (!(error instanceof ApiRequestError)) {
    return {
      title: '提交整改失败',
      message: '网络请求异常，请检查网络连接后重试。',
      fields: [],
    }
  }

  const data = asRecord(error.data)
  if (error.code === 42200) {
    const rawFields = Array.isArray(data.missing_fields)
      ? data.missing_fields.filter((item): item is string => typeof item === 'string')
      : []
    const fields = rawFields.map((field) => REQUIRED_FIELD_LABELS[field] ?? field)
    if (rawFields.includes('response_note')) {
      return {
        title: '暂不能提交整改：整改说明为空',
        message: '请填写整改说明后再提交整改材料。',
        fields,
      }
    }
    return {
      title: '提交整改失败',
      message: isGenericMessage(error.message) ? '请检查填写的整改信息后重试。' : error.message,
      fields,
    }
  }

  if (error.code === 40002) {
    return {
      title: '整改材料不符合要求',
      message:
        '新版整改论文必须为 PDF 文件；整改佐证附件仅支持 PDF、DOC、DOCX、ZIP，且压缩包内文件名不得包含学生姓名、学号、导师等身份信息。',
      fields: [],
    }
  }

  if (error.code === 40901) {
    return {
      title: '当前整改任务不可提交',
      message: isGenericMessage(error.message)
        ? '整改任务状态已发生变化，请刷新列表后重试。'
        : error.message,
      fields: [],
    }
  }

  if (error.code === 40300) {
    return {
      title: '无权提交整改',
      message: '仅可提交本学院的整改任务，请确认登录账号的学院范围。',
      fields: [],
    }
  }

  return {
    title: '提交整改失败',
    message: isGenericMessage(error.message) ? '操作未完成，请稍后重试。' : error.message,
    fields: [],
  }
}

export function errorMessageText(error: unknown, fallback: string): string {
  if (error instanceof ApiRequestError) {
    return isGenericMessage(error.message) ? fallback : error.message
  }
  return fallback
}
