const SHANGHAI_OFFSET_MS = 8 * 60 * 60 * 1000
const NAIVE_UTC_DATETIME = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,9}))?)?$/

/**
 * 后端以无时区的 UTC 时间落库并序列化（如 2026-12-25T09:00:00）。
 * 无偏移输入统一按 UTC 解析，再固定换算为四川本地时间（UTC+8）展示，避免浏览器本地时区造成 8 小时偏差。
 */
export function parseServerDateTime(value: string | null | undefined): Date | null {
  if (!value) return null
  const trimmed = value.trim()
  if (!trimmed) return null
  let normalized = trimmed
  const naive = NAIVE_UTC_DATETIME.exec(trimmed)
  if (naive) {
    const [, year, month, day, hour, minute, second = '00', fraction = ''] = naive
    const millis = fraction ? `.${fraction.slice(0, 3).padEnd(3, '0')}` : ''
    normalized = `${year}-${month}-${day}T${hour}:${minute}:${second}${millis}Z`
  }
  const date = new Date(normalized)
  return Number.isNaN(date.getTime()) ? null : date
}

export function formatDateTime(value: string | null | undefined): string {
  const date = parseServerDateTime(value)
  if (!date) return '—'
  const shanghai = new Date(date.getTime() + SHANGHAI_OFFSET_MS)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${shanghai.getUTCFullYear()}-${pad(shanghai.getUTCMonth() + 1)}-${pad(shanghai.getUTCDate())} ${pad(shanghai.getUTCHours())}:${pad(shanghai.getUTCMinutes())}`
}

/** 与 backend/app/core/enums.py::THESIS_STATUS_LABELS 保持逐字一致。 */
export const THESIS_STATUS_LABELS = {
  DRAFT: '草稿',
  PENDING_SCHOOL: '待教务处审核',
  RETURNED: '教务处退回修改',
  SUBMITTED: '已上报评估院',
  NOT_SAMPLED: '未抽中',
  SAMPLED: '已抽中待派发',
  REVIEWING: '专家评审中',
  REVIEWED_PENDING: '评审完成待组长反馈',
  PASSED: '已通过',
  FAILED: '未通过',
  RECHECK_APPLIED: '复审申请中',
  RECTIFYING: '学院整改中',
  RECTIFIED: '整改已完成',
  RECTIFIED_CLOSED: '整改验收已关闭',
} as const

export type ThesisStatusValue = keyof typeof THESIS_STATUS_LABELS
export const THESIS_STATUS_VALUES = Object.keys(THESIS_STATUS_LABELS) as ThesisStatusValue[]

/** 兼容既有调用方；仍导出同义别名。 */
export const thesisStatusLabels: Record<string, string> = THESIS_STATUS_LABELS

export function thesisStatusLabel(value: string): string {
  return THESIS_STATUS_LABELS[value as ThesisStatusValue] ?? value
}

export function formatPassed(value: boolean | null | undefined): string {
  if (value === true) return '通过'
  if (value === false) return '未通过'
  return '未提供'
}

export function formatBooleanFlag(value: boolean | null | undefined): string {
  if (value === true) return '是'
  if (value === false) return '否'
  return '未提供'
}

export function formatNullable(value: string | number | null | undefined, fallback = '—'): string {
  if (value === null || value === undefined || value === '') return fallback
  return String(value)
}
