import { UserRole, USER_ROLE_LABELS } from '@/types/enums'
import type { GradeThresholds, RubricItem } from '@/api/institute'

/** 四川省 21 个市（州）行政区划标准编码（与 backend/app/core/enums.py SICHUAN_CITIES 1:1 对齐） */
export const SICHUAN_CITIES: Array<{ value: string; label: string }> = [
  { value: '510100', label: '成都市' },
  { value: '510300', label: '自贡市' },
  { value: '510400', label: '攀枝花市' },
  { value: '510500', label: '泸州市' },
  { value: '510600', label: '德阳市' },
  { value: '510700', label: '绵阳市' },
  { value: '510800', label: '广元市' },
  { value: '510900', label: '遂宁市' },
  { value: '511000', label: '内江市' },
  { value: '511100', label: '乐山市' },
  { value: '511300', label: '南充市' },
  { value: '511400', label: '眉山市' },
  { value: '511500', label: '宜宾市' },
  { value: '511600', label: '广安市' },
  { value: '511700', label: '达州市' },
  { value: '511800', label: '雅安市' },
  { value: '511900', label: '巴中市' },
  { value: '512000', label: '资阳市' },
  { value: '513200', label: '阿坝藏族羌族自治州' },
  { value: '513300', label: '甘孜藏族自治州' },
  { value: '513400', label: '凉山彝族自治州' },
]

export const CITY_LABEL_MAP: Record<string, string> = Object.fromEntries(
  SICHUAN_CITIES.map((item) => [item.value, item.label]),
)

/** 学科门类字典（与 backend/app/core/enums.py DISCIPLINE_CATEGORIES 对齐） */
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

/** 临床医学/护理学特殊分制常用学科名称，触发 9/8/7/0 预设置顶提示 */
export const CLINICAL_CATEGORIES: string[] = ['临床医学', '护理学']

export interface GradePreset {
  key: 'general' | 'clinical'
  label: string
  max_score: number
  pass_score: number
  thresholds: GradeThresholds
}

export const GRADE_PRESETS: GradePreset[] = [
  {
    key: 'general',
    label: '通用百分制（A90 / B75 / C60 / D0）',
    max_score: 100,
    pass_score: 60,
    thresholds: { A: 90, B: 75, C: 60, D: 0 },
  },
  {
    key: 'clinical',
    label: '临床医学/护理学 9/8/7/5 分制（阈值 A9 / B8 / C7 / D0，及格 7）',
    max_score: 9,
    pass_score: 7,
    thresholds: { A: 9, B: 8, C: 7, D: 0 },
  },
]

/** 账号中心可创建的账号角色（二级学院账号由所在高校教务处创建） */
export const ACCOUNT_ROLE_OPTIONS: Array<{ value: UserRole; label: string }> = [
  { value: UserRole.ACADEMIC_AFFAIRS, label: USER_ROLE_LABELS[UserRole.ACADEMIC_AFFAIRS] },
  { value: UserRole.EXPERT_LEADER, label: USER_ROLE_LABELS[UserRole.EXPERT_LEADER] },
  { value: UserRole.EXPERT, label: USER_ROLE_LABELS[UserRole.EXPERT] },
  { value: UserRole.INSTITUTE_ADMIN, label: USER_ROLE_LABELS[UserRole.INSTITUTE_ADMIN] },
]

export const ROLE_LABEL_MAP: Record<string, string> = {
  ...USER_ROLE_LABELS,
}

export function isExpertRole(role: string | undefined | null): boolean {
  return role === UserRole.EXPERT || role === UserRole.EXPERT_LEADER
}

/** 解析后端可能以对象或 JSON 字符串返回的 grade_thresholds_json */
export function parseThresholds(raw: unknown): GradeThresholds | null {
  if (!raw) return null
  let value: unknown = raw
  if (typeof raw === 'string') {
    try {
      value = JSON.parse(raw)
    } catch {
      return null
    }
  }
  if (typeof value !== 'object' || value === null) return null
  const record = value as Record<string, unknown>
  const keys: Array<keyof GradeThresholds> = ['A', 'B', 'C', 'D']
  if (!keys.every((key) => key in record)) return null
  const parsed = {
    A: Number(record.A),
    B: Number(record.B),
    C: Number(record.C),
    D: Number(record.D),
  }
  if (keys.some((key) => Number.isNaN(parsed[key]))) return null
  return parsed
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return '—'
  return value.replace('T', ' ').replace(/\.\d+Z?$/, '').replace(/Z$/, '')
}

export function formatNumber(value: unknown, digits = 0): string {
  const num = Number(value)
  if (!Number.isFinite(num)) return '0'
  return digits > 0 ? num.toFixed(digits) : String(Math.round(num))
}

export function formatPercent(value: unknown, digits = 1): string {
  const num = Number(value)
  if (!Number.isFinite(num)) return '0%'
  const scaled = num > 0 && num <= 1 ? num * 100 : num
  return `${scaled.toFixed(digits)}%`
}

/** 校验模板阈值配置：max_score >= A > B > C == pass_score > D == 0 */
export function validateRubricThresholds(input: {
  max_score: number
  pass_score: number
  thresholds: GradeThresholds
}): string | null {
  const { max_score: maxScore, pass_score: passScore, thresholds } = input
  const { A, B, C, D } = thresholds
  const values = [maxScore, passScore, A, B, C, D]
  if (values.some((v) => !Number.isFinite(v))) {
    return '总分、及格线与 A/B/C/D 阈值必须为合法数值'
  }
  if (D !== 0) return 'D 等级阈值必须为 0，确保零分及以上区间无缝兜底'
  if (C !== passScore) return 'C 等级阈值必须等于及格线 pass_score'
  if (!(maxScore >= A && A > B && B > C && C > D)) {
    return '等级阈值必须满足 max_score >= A > B > C == pass_score > D == 0'
  }
  if (maxScore <= 0) return '总分上限必须大于 0'
  return null
}

/** 校验指标项权重：一级权重 = 下属二级满分之和，且一级权重之和 = max_score */
export function validateRubricItems(maxScore: number, items: RubricItem[]): string | null {
  if (!items.length) return '至少需要配置一条二级评审指标'
  const level1Totals = new Map<string, number>()
  const level1Weights = new Map<string, number>()
  for (const item of items) {
    const key = (item.level1_name || '').trim()
    if (!key) return '一级指标名称不能为空'
    if (!(item.level2_name || '').trim()) return '二级指标名称不能为空'
    if (!Number.isFinite(Number(item.level1_weight)) || Number(item.level1_weight) <= 0) {
      return '一级指标权重必须大于 0'
    }
    if (!Number.isFinite(Number(item.max_score)) || Number(item.max_score) <= 0) {
      return '二级指标满分必须大于 0'
    }
    const weight = Number(item.level1_weight)
    const prevWeight = level1Weights.get(key)
    if (prevWeight !== undefined && prevWeight !== weight) {
      return `一级指标「${key}」下各二级要素的一级权重必须一致`
    }
    level1Weights.set(key, weight)
    level1Totals.set(key, (level1Totals.get(key) ?? 0) + Number(item.max_score))
  }
  let weightSum = 0
  for (const [name, weight] of level1Weights) {
    const total = level1Totals.get(name) ?? 0
    if (Math.abs(total - weight) > 1e-6) {
      return `一级指标「${name}」权重 ${weight} 与下属二级指标满分之和 ${total} 不一致`
    }
    weightSum += weight
  }
  if (Math.abs(weightSum - maxScore) > 1e-6) {
    return `一级指标权重之和 ${weightSum} 必须等于模板总分 ${maxScore}`
  }
  return null
}

/** 从对象中按候选键名提取首个非空值 */
export function pickValue(record: Record<string, unknown> | null | undefined, keys: string[]): unknown {
  if (!record) return undefined
  for (const key of keys) {
    const value = record[key]
    if (value !== undefined && value !== null && value !== '') return value
  }
  return undefined
}
