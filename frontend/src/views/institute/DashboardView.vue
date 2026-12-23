<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import * as echarts from 'echarts'
import PageHeader from '@/components/PageHeader.vue'
import { ApiRequestError } from '@/utils/http'
import {
  instituteApi,
  type DashboardOverview,
  type DashboardRecord,
  type SamplingBatchItem,
} from '@/api/institute'
import { SC_SCREEN_BASE_OPTION, SC_SCREEN_CHART_COLORS } from '@/assets/echarts-theme'
import { formatDateTime, formatNumber, pickValue } from './constants'
import InstituteState from './components/InstituteState.vue'

/**
 * 系统使用数据大屏（深色科技政务风）。
 * 说明：打开大屏的 dashboard_open 访问打点由 LayoutShell 监听「非大屏 -> 大屏」路由切换统一上报，
 * 本页不重复上报，避免同一访问被计数两次。
 */

const loading = ref(false)
const forbidden = ref(false)
const loadError = ref('')
const data = ref<DashboardOverview | null>(null)

const currentYear = new Date().getFullYear()
const yearOptions = Array.from({ length: 8 }, (_, index) => currentYear - 5 + index)
const gradYearOptions = Array.from({ length: 12 }, (_, index) => currentYear - 4 + index)

const graduationYear = ref<number | undefined>(undefined)
const naturalYear = ref<number | undefined>(currentYear)

/* ==================== 通用取值辅助 ==================== */

function toNumber(value: unknown): number {
  const n = Number(value)
  return Number.isFinite(n) ? n : 0
}

function asRecords(value: unknown): DashboardRecord[] {
  return Array.isArray(value) ? (value as DashboardRecord[]) : []
}

function isPrimitive(value: unknown): boolean {
  return value === null || ['string', 'number', 'boolean'].includes(typeof value)
}

/* ==================== KPI ==================== */

interface KpiDefinition {
  label: string
  keys: string[]
  kind?: 'rate' | 'score'
}

const KPI_DEFINITIONS: KpiDefinition[] = [
  { label: '论文总数', keys: ['total_theses', 'theses_total', 'total_thesis', 'thesis_total'] },
  { label: '抽中论文数', keys: ['sampled_count', 'total_sampled', 'sampled_total', 'sampled_theses'] },
  { label: '通过率', keys: ['pass_rate', 'pass_rate_percent', 'pass_ratio'], kind: 'rate' },
  { label: '合格论文数', keys: ['passed_count', 'pass_count', 'passed_total', 'passed_theses'] },
  { label: '不合格论文数', keys: ['failed_count', 'fail_count', 'failed_total', 'failed_theses'] },
  { label: '评审中论文数', keys: ['reviewing_count', 'in_review_count', 'reviewing_total'] },
  { label: '整改验收关闭', keys: ['rectified_closed_count', 'rectified_count', 'rectified_total'] },
  { label: '参检高校数', keys: ['school_count', 'total_schools', 'schools_count'] },
  { label: '专家总数', keys: ['expert_count', 'total_experts', 'experts_count'] },
  { label: '复审申请数', keys: ['recheck_count', 'total_rechecks', 'recheck_total'] },
  { label: '平均分', keys: ['avg_score', 'average_score'], kind: 'score' },
  { label: '平均查重率', keys: ['avg_plagiarism_rate', 'plagiarism_avg', 'average_plagiarism_rate'], kind: 'rate' },
]

function formatKpiValue(key: string, raw: unknown, kind?: KpiDefinition['kind']): string {
  if (raw === null || raw === undefined || raw === '') return '—'
  if (typeof raw === 'boolean') return raw ? '是' : '否'
  if (typeof raw === 'object') return JSON.stringify(raw)
  const n = Number(raw)
  if (!Number.isFinite(n)) return String(raw)
  if (kind === 'rate' || /rate|ratio|percent/i.test(key)) {
    return `${n.toFixed(1)}%`
  }
  if (kind === 'score') return n.toFixed(2)
  return formatNumber(n)
}

const kpiCards = computed<Array<{ key: string; label: string; value: string }>>(() => {
  const kpi = (data.value?.kpi ?? {}) as DashboardRecord
  const used = new Set<string>()
  const cards: Array<{ key: string; label: string; value: string }> = []
  for (const def of KPI_DEFINITIONS) {
    const foundKey = def.keys.find((key) => key in kpi && kpi[key] !== null && kpi[key] !== undefined)
    if (!foundKey) continue
    def.keys.forEach((key) => used.add(key))
    cards.push({
      key: foundKey,
      label: def.label,
      value: formatKpiValue(foundKey, kpi[foundKey], def.kind),
    })
  }
  for (const [key, raw] of Object.entries(kpi)) {
    if (used.has(key) || !isPrimitive(raw)) continue
    if (raw === null || raw === undefined) continue
    cards.push({ key, label: key, value: formatKpiValue(key, raw) })
  }
  return cards
})

/* ==================== 访问 PV / UV ==================== */

const trafficRecord = computed<DashboardRecord>(() => {
  const raw = data.value?.traffic_stats
  return raw && typeof raw === 'object' ? (raw as DashboardRecord) : {}
})

const PV_KEYS = ['pv', 'total_pv', 'pv_total', 'page_views', 'page_view_count']
const UV_KEYS = ['uv', 'total_uv', 'uv_total', 'unique_visitors', 'unique_visitor_count', 'dau']

const trafficPv = computed(() => toNumber(pickValue(trafficRecord.value, PV_KEYS)))
const trafficUv = computed(() => toNumber(pickValue(trafficRecord.value, UV_KEYS)))

const TRAFFIC_LABELS: Record<string, string> = {
  login_count: '登录次数',
  workspace_open_count: '工作台访问 PV',
  dashboard_open_count: '大屏访问 PV',
  today_pv: '今日 PV',
  today_uv: '今日 UV',
  pv_today: '今日 PV',
  uv_today: '今日 UV',
  pv_rate: 'PV 环比',
  uv_rate: 'UV 环比',
  window_start: '统计开始时间',
  window_end: '统计结束时间',
  hours: '按小时统计',
  daily: '按日统计',
}

const trafficExtraChips = computed<Array<{ label: string; value: string }>>(() => {
  const record = trafficRecord.value
  const excluded = new Set([...PV_KEYS, ...UV_KEYS])
  const chips: Array<{ label: string; value: string }> = []
  for (const [key, raw] of Object.entries(record)) {
    if (excluded.has(key) || !isPrimitive(raw) || raw === null || raw === undefined) continue
    const label = TRAFFIC_LABELS[key] ?? key
    const value = typeof raw === 'number' ? formatNumber(raw, Number.isInteger(raw) ? 0 : 1) : String(raw)
    chips.push({ label, value })
  }
  return chips
})

/* ==================== 图表数据归一化 ==================== */

const monthlyTrend = computed(() => asRecords(data.value?.monthly_trend))
const schoolRanking = computed(() => asRecords(data.value?.school_ranking))
const plagiarismDistribution = computed(() => asRecords(data.value?.plagiarism_distribution))
const gradeDistribution = computed(() => asRecords(data.value?.grade_distribution))
const recentBatches = computed<SamplingBatchItem[]>(() => {
  const raw = data.value?.recent_batches
  return Array.isArray(raw) ? (raw as SamplingBatchItem[]) : []
})

const hasAnyData = computed(
  () =>
    kpiCards.value.length > 0 ||
    trafficPv.value > 0 ||
    trafficUv.value > 0 ||
    trafficExtraChips.value.length > 0 ||
    monthlyTrend.value.length > 0 ||
    schoolRanking.value.length > 0 ||
    plagiarismDistribution.value.length > 0 ||
    gradeDistribution.value.length > 0 ||
    recentBatches.value.length > 0,
)

const trendChartOption = computed<Record<string, unknown>>(() => {
  const records = monthlyTrend.value
  const labels = records.map((record, index) => {
    const label = pickValue(record, ['month', 'period', 'label', 'date', 'ym', 'year_month'])
    return label !== undefined ? String(label) : `第 ${index + 1} 期`
  })
  const axisTextColor = SC_SCREEN_BASE_OPTION.textStyle.color
  const axisLineColor = SC_SCREEN_BASE_OPTION.tooltip.borderColor
  const hasPvUv = records.some((record) => 'pv' in record || 'uv' in record)
  const hasBusiness = records.some(
    (record) =>
      'theses' in record ||
      'submitted_count' in record ||
      'sampled_count' in record ||
      'reviewed_count' in record,
  )
  const series: Array<Record<string, unknown>> = []

  if (hasBusiness) {
    series.push(
      {
        name: '提交论文',
        type: 'bar',
        yAxisIndex: 0,
        barMaxWidth: 16,
        data: records.map((record) => toNumber(pickValue(record, ['theses', 'submitted_count']))),
      },
      {
        name: '抽中论文',
        type: 'bar',
        yAxisIndex: 0,
        barMaxWidth: 16,
        data: records.map((record) => toNumber(record.sampled_count)),
      },
      {
        name: '已评审论文',
        type: 'line',
        yAxisIndex: 0,
        smooth: true,
        symbolSize: 6,
        data: records.map((record) => toNumber(record.reviewed_count)),
      },
    )
  }

  if (hasPvUv) {
    const pvAxisIndex = hasBusiness ? 1 : 0
    series.push(
      {
        name: 'PV',
        type: 'line',
        yAxisIndex: pvAxisIndex,
        smooth: true,
        symbolSize: 6,
        data: records.map((record) => toNumber(pickValue(record, ['pv', 'page_views', 'count', 'value']))),
      },
      {
        name: 'UV',
        type: 'line',
        yAxisIndex: pvAxisIndex,
        smooth: true,
        symbolSize: 6,
        data: records.map((record) => toNumber(pickValue(record, ['uv', 'unique_visitors', 'dau']))),
      },
    )
  }

  if (!series.length) {
    series.push({
      name: '趋势',
      type: 'line',
      yAxisIndex: 0,
      smooth: true,
      symbolSize: 6,
      data: records.map((record) =>
        toNumber(pickValue(record, ['count', 'value', 'total', 'theses', 'sampled_count', 'reviewed_count', 'num'])),
      ),
    })
  }

  const businessAxis = {
    type: 'value',
    name: '抽检业务',
    nameTextStyle: { color: axisTextColor },
    splitLine: { lineStyle: { color: axisLineColor } },
    axisLabel: { color: axisTextColor },
  }
  const trafficAxis = {
    type: 'value',
    name: 'PV / UV',
    nameTextStyle: { color: axisTextColor },
    splitLine: { show: false },
    axisLabel: { color: axisTextColor },
  }
  const yAxis = hasBusiness && hasPvUv ? [businessAxis, trafficAxis] : businessAxis
  const hasBarSeries = series.some((item) => item.type === 'bar')

  return {
    ...SC_SCREEN_BASE_OPTION,
    color: [...SC_SCREEN_CHART_COLORS],
    grid: { ...SC_SCREEN_BASE_OPTION.grid, top: 56 },
    legend: {
      top: 4,
      type: 'scroll',
      textStyle: { color: axisTextColor },
    },
    xAxis: {
      type: 'category',
      boundaryGap: hasBarSeries,
      data: labels,
      axisLine: { lineStyle: { color: axisLineColor } },
      axisLabel: { color: axisTextColor },
    },
    yAxis,
    series,
  }
})

const rankingChartOption = computed<Record<string, unknown>>(() => {
  const records = schoolRanking.value.slice(0, 10)
  const names = records.map((record, index) => {
    const name = pickValue(record, ['school_name', 'name', 'label', 'school'])
    return name !== undefined ? String(name) : `高校 ${index + 1}`
  })
  const values = records.map((record) =>
    toNumber(pickValue(record, ['count', 'value', 'total', 'sampled_count', 'theses', 'num'])),
  )
  return {
    ...SC_SCREEN_BASE_OPTION,
    grid: { ...SC_SCREEN_BASE_OPTION.grid, left: 8, right: 32, containLabel: true },
    xAxis: {
      type: 'value',
      splitLine: { lineStyle: { color: SC_SCREEN_BASE_OPTION.tooltip.borderColor } },
      axisLabel: { color: SC_SCREEN_BASE_OPTION.textStyle.color },
    },
    yAxis: {
      type: 'category',
      inverse: true,
      data: names,
      axisLine: { lineStyle: { color: SC_SCREEN_BASE_OPTION.tooltip.borderColor } },
      axisLabel: { color: SC_SCREEN_BASE_OPTION.textStyle.color },
    },
    series: [
      {
        name: '高校排行',
        type: 'bar',
        barMaxWidth: 18,
        data: values,
        label: { show: true, position: 'right' },
      },
    ],
  }
})

function buildPieOption(
  records: DashboardRecord[],
  labelKeys: string[],
  seriesName: string,
): Record<string, unknown> {
  return {
    ...SC_SCREEN_BASE_OPTION,
    legend: {
      bottom: 0,
      textStyle: { color: SC_SCREEN_BASE_OPTION.textStyle.color },
    },
    grid: { ...SC_SCREEN_BASE_OPTION.grid, top: 16, bottom: 36 },
    series: [
      {
        name: seriesName,
        type: 'pie',
        radius: ['38%', '64%'],
        center: ['50%', '44%'],
        avoidLabelOverlap: true,
        itemStyle: { borderRadius: 6, borderColor: SC_SCREEN_BASE_OPTION.tooltip.backgroundColor, borderWidth: 2 },
        label: { show: false },
        emphasis: { label: { show: true, fontSize: 14, fontWeight: 'bold' } },
        data: records.map((record, index) => {
          const label = pickValue(record, labelKeys)
          return {
            name: label !== undefined ? String(label) : `分类 ${index + 1}`,
            value: toNumber(pickValue(record, ['count', 'value', 'total', 'num', 'theses'])),
          }
        }),
      },
    ],
  }
}

const plagiarismChartOption = computed<Record<string, unknown>>(() =>
  buildPieOption(
    plagiarismDistribution.value,
    ['range', 'label', 'bucket', 'name', 'interval', 'plagiarism_range'],
    '查重率分布',
  ),
)

const gradeChartOption = computed<Record<string, unknown>>(() =>
  buildPieOption(gradeDistribution.value, ['grade', 'label', 'name', 'level', 'grade_label'], '等级分布'),
)

/* ==================== ECharts 实例管理 ==================== */

const trendEl = ref<HTMLDivElement | null>(null)
const rankingEl = ref<HTMLDivElement | null>(null)
const plagiarismEl = ref<HTMLDivElement | null>(null)
const gradeEl = ref<HTMLDivElement | null>(null)

let trendChart: echarts.ECharts | null = null
let rankingChart: echarts.ECharts | null = null
let plagiarismChart: echarts.ECharts | null = null
let gradeChart: echarts.ECharts | null = null

function ensureChart(el: HTMLElement | null, current: echarts.ECharts | null): echarts.ECharts | null {
  if (!el) return current
  if (current && !current.isDisposed()) return current
  return echarts.init(el)
}

function renderCharts(): void {
  if (!data.value || forbidden.value) return
  if (trendEl.value) {
    trendChart = ensureChart(trendEl.value, trendChart)
    trendChart?.setOption(trendChartOption.value as echarts.EChartsOption, true)
  }
  if (rankingEl.value) {
    rankingChart = ensureChart(rankingEl.value, rankingChart)
    rankingChart?.setOption(rankingChartOption.value as echarts.EChartsOption, true)
  }
  if (plagiarismEl.value) {
    plagiarismChart = ensureChart(plagiarismEl.value, plagiarismChart)
    plagiarismChart?.setOption(plagiarismChartOption.value as echarts.EChartsOption, true)
  }
  if (gradeEl.value) {
    gradeChart = ensureChart(gradeEl.value, gradeChart)
    gradeChart?.setOption(gradeChartOption.value as echarts.EChartsOption, true)
  }
}

function resizeCharts(): void {
  trendChart?.resize()
  rankingChart?.resize()
  plagiarismChart?.resize()
  gradeChart?.resize()
}

function disposeCharts(): void {
  trendChart?.dispose()
  rankingChart?.dispose()
  plagiarismChart?.dispose()
  gradeChart?.dispose()
  trendChart = null
  rankingChart = null
  plagiarismChart = null
  gradeChart = null
}

/* ==================== 数据加载 ==================== */

async function fetchOverview(): Promise<void> {
  loading.value = true
  loadError.value = ''
  try {
    const result = await instituteApi.getDashboardOverview({
      graduation_year: graduationYear.value,
      year: naturalYear.value,
    })
    data.value = result
    forbidden.value = false
    loading.value = false
    await nextTick()
    renderCharts()
  } catch (err) {
    loading.value = false
    if (err instanceof ApiRequestError && (err.code === 40300 || err.httpStatus === 403)) {
      forbidden.value = true
      return
    }
    loadError.value = err instanceof Error ? err.message : '数据大屏加载失败'
    if (!data.value) {
      disposeCharts()
    }
  }
}

function handleFilterChange(): void {
  void fetchOverview()
}

function handleResetFilters(): void {
  graduationYear.value = undefined
  naturalYear.value = currentYear
  void fetchOverview()
}

function batchStatusLabel(status: string): string {
  if (status === 'active') return '进行中'
  if (status === 'closed') return '已结批'
  if (status === 'voided') return '已作废'
  return status
}

onMounted(() => {
  window.addEventListener('resize', resizeCharts)
  void fetchOverview()
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', resizeCharts)
  disposeCharts()
})
</script>

<template>
  <div class="dashboard-view">
    <div class="dashboard-screen">
      <div class="screen-header">
        <PageHeader title="系统使用数据大屏" subtitle="基于独立访问日志 access_logs 的 PV/UV 与全省抽检业务实时聚合">
          <template #extra>
            <div class="screen-filters">
              <el-select
                v-model="graduationYear"
                placeholder="全部毕业届别"
                clearable
                size="small"
                class="screen-filter"
                @change="handleFilterChange"
              >
                <el-option v-for="year in gradYearOptions" :key="`g-${year}`" :label="`${year} 届`" :value="year" />
              </el-select>
              <el-select
                v-model="naturalYear"
                placeholder="全部自然年"
                clearable
                size="small"
                class="screen-filter"
                @change="handleFilterChange"
              >
                <el-option v-for="year in yearOptions" :key="`y-${year}`" :label="`${year} 年`" :value="year" />
              </el-select>
              <el-button size="small" type="primary" :loading="loading" @click="fetchOverview">刷新数据</el-button>
              <el-button size="small" @click="handleResetFilters">重置筛选</el-button>
            </div>
          </template>
        </PageHeader>
      </div>

      <InstituteState v-if="forbidden" state="forbidden" />

      <InstituteState v-else-if="loading && !data" state="loading" message="正在加载大屏统计数据…" />

      <InstituteState
        v-else-if="loadError && !data"
        state="error"
        title="数据大屏加载失败"
        :message="loadError"
        @retry="fetchOverview"
      />

      <div v-else-if="data" v-loading="loading" class="screen-body">
        <div v-if="loadError" class="screen-error-banner" role="alert">
          <span>刷新失败：{{ loadError }}</span>
          <el-button size="small" type="primary" @click="fetchOverview">重试</el-button>
        </div>
        <div v-if="!hasAnyData" class="screen-empty-hint">当前筛选条件下暂无访问记录与业务数据，所有指标安全返回 0。</div>

        <!-- KPI 指标卡 -->
        <section class="screen-panel">
          <div class="panel-title">
            <span class="panel-bar" aria-hidden="true" />
            <h3>核心业务指标</h3>
            <span class="panel-subtitle">已排除软删除与草稿论文，按唯一论文编号去重</span>
          </div>
          <div v-if="kpiCards.length" class="kpi-grid">
            <div v-for="card in kpiCards" :key="card.key" class="kpi-card">
              <span class="kpi-label">{{ card.label }}</span>
              <strong class="kpi-value">{{ card.value }}</strong>
            </div>
          </div>
          <div v-else class="chart-empty">暂无业务指标数据</div>
        </section>

        <!-- 访问流量 PV / UV -->
        <section class="screen-panel">
          <div class="panel-title">
            <span class="panel-bar" aria-hidden="true" />
            <h3>系统访问流量（PV / UV）</h3>
            <span class="panel-subtitle">来源：access_logs 独立访问日志</span>
          </div>
          <div class="traffic-grid">
            <div class="traffic-card">
              <span class="kpi-label">PV 页面访问量</span>
              <strong class="kpi-value kpi-value--accent">{{ formatNumber(trafficPv) }}</strong>
            </div>
            <div class="traffic-card">
              <span class="kpi-label">UV 独立访客数</span>
              <strong class="kpi-value kpi-value--highlight">{{ formatNumber(trafficUv) }}</strong>
            </div>
            <div v-for="chip in trafficExtraChips" :key="chip.label" class="traffic-card traffic-card--compact">
              <span class="kpi-label">{{ chip.label }}</span>
              <strong class="kpi-value">{{ chip.value }}</strong>
            </div>
          </div>
        </section>

        <!-- 月度趋势 -->
        <section class="screen-panel">
          <div class="panel-title">
            <span class="panel-bar" aria-hidden="true" />
            <h3>月度趋势</h3>
            <span class="panel-subtitle">抽检业务（提交 / 抽中 / 已评审）与访问量（PV / UV）月度变化</span>
          </div>
          <div v-if="monthlyTrend.length" ref="trendEl" class="chart-container chart-container--wide" />
          <div v-else class="chart-empty">暂无月度趋势数据</div>
        </section>

        <div class="chart-row">
          <!-- 高校排名 -->
          <section class="screen-panel">
            <div class="panel-title">
              <span class="panel-bar" aria-hidden="true" />
              <h3>高校排名 Top 10</h3>
            </div>
            <div v-if="schoolRanking.length" ref="rankingEl" class="chart-container" />
            <div v-else class="chart-empty">暂无高校排名数据</div>
          </section>

          <!-- 查重率分布 -->
          <section class="screen-panel">
            <div class="panel-title">
              <span class="panel-bar" aria-hidden="true" />
              <h3>查重率分布</h3>
            </div>
            <div v-if="plagiarismDistribution.length" ref="plagiarismEl" class="chart-container" />
            <div v-else class="chart-empty">暂无查重率分布数据</div>
          </section>

          <!-- 等级分布 -->
          <section class="screen-panel">
            <div class="panel-title">
              <span class="panel-bar" aria-hidden="true" />
              <h3>评审等级分布</h3>
            </div>
            <div v-if="gradeDistribution.length" ref="gradeEl" class="chart-container" />
            <div v-else class="chart-empty">暂无等级分布数据</div>
          </section>
        </div>

        <!-- 最近抽检批次 -->
        <section class="screen-panel">
          <div class="panel-title">
            <span class="panel-bar" aria-hidden="true" />
            <h3>最近抽检批次</h3>
            <router-link class="screen-link" to="/institute/sampling-rules">前往批次管理 →</router-link>
          </div>
          <div v-if="recentBatches.length" class="recent-list">
            <div class="recent-row recent-row--head">
              <span>批次号</span>
              <span>毕业届别</span>
              <span>状态</span>
              <span>抽中 / 候选</span>
              <span>生成时间</span>
            </div>
            <div v-for="batch in recentBatches" :key="batch.id" class="recent-row">
              <span class="recent-code">{{ batch.batch_code }}</span>
              <span>{{ batch.graduation_year }} 届</span>
              <span>
                <span class="batch-status" :class="`batch-status--${batch.status}`">
                  {{ batchStatusLabel(batch.status) }}
                </span>
              </span>
              <span>{{ batch.sampled_count ?? 0 }} / {{ batch.total_candidates ?? 0 }}</span>
              <span>{{ formatDateTime(batch.created_at) }}</span>
            </div>
          </div>
          <div v-else class="chart-empty">暂无抽检批次记录</div>
        </section>
      </div>
    </div>
  </div>
</template>

<style scoped>
.dashboard-view {
  margin: calc(var(--sc-space-xl) * -1);
}

.dashboard-screen {
  min-height: calc(100vh - 96px);
  padding: var(--sc-space-xl);
  background-color: var(--sc-screen-bg);
  color: var(--sc-screen-text);
  border-radius: var(--sc-radius-lg);
}

.screen-header {
  margin-bottom: var(--sc-space-lg);
}

.screen-header :deep(.sc-page-header) {
  border-bottom-color: var(--sc-screen-panel-border);
}

.screen-header :deep(.sc-page-title) {
  color: var(--sc-screen-text);
}

.screen-header :deep(.sc-page-subtitle) {
  color: var(--sc-screen-text-muted);
}

.screen-header :deep(.sc-page-header-bar) {
  background-color: var(--sc-screen-accent);
}

.screen-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sc-space-xs);
}

.screen-filter {
  width: 140px;
}

.screen-body {
  display: flex;
  flex-direction: column;
  gap: var(--sc-space-lg);
}

.screen-error-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sc-space-md);
  padding: var(--sc-space-sm) var(--sc-space-md);
  border: 1px solid var(--sc-danger);
  border-radius: var(--sc-radius-md);
  color: var(--sc-danger);
  font-size: 13px;
}

.screen-empty-hint {
  padding: var(--sc-space-sm) var(--sc-space-md);
  border: 1px dashed var(--sc-screen-panel-border);
  border-radius: var(--sc-radius-md);
  color: var(--sc-screen-text-muted);
  font-size: 13px;
}

.screen-panel {
  padding: var(--sc-space-lg);
  background-color: var(--sc-screen-panel-bg);
  border: 1px solid var(--sc-screen-panel-border);
  border-radius: var(--sc-radius-lg);
}

.panel-title {
  display: flex;
  align-items: center;
  gap: var(--sc-space-xs);
  margin-bottom: var(--sc-space-md);
}

.panel-title h3 {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: var(--sc-screen-text);
}

.panel-bar {
  width: 4px;
  height: 16px;
  border-radius: 2px;
  background-color: var(--sc-screen-accent);
}

.panel-subtitle {
  margin-left: var(--sc-space-xs);
  font-size: 12px;
  color: var(--sc-screen-text-muted);
}

.screen-link {
  margin-left: auto;
  font-size: 13px;
  color: var(--sc-screen-accent);
  text-decoration: none;
}

.screen-link:hover {
  text-decoration: underline;
}

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(170px, 1fr));
  gap: var(--sc-space-md);
}

.kpi-card,
.traffic-card {
  display: flex;
  flex-direction: column;
  gap: var(--sc-space-xs);
  padding: var(--sc-space-md);
  background-color: var(--sc-screen-bg);
  border: 1px solid var(--sc-screen-panel-border);
  border-radius: var(--sc-radius-md);
}

.kpi-label {
  font-size: 13px;
  color: var(--sc-screen-text-muted);
}

.kpi-value {
  font-size: 24px;
  font-weight: 700;
  color: var(--sc-screen-text);
  line-height: 1.2;
}

.kpi-value--accent {
  color: var(--sc-screen-accent);
}

.kpi-value--highlight {
  color: var(--sc-screen-highlight);
}

.traffic-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: var(--sc-space-md);
}

.traffic-card--compact .kpi-value {
  font-size: 18px;
}

.chart-row {
  display: grid;
  grid-template-columns: 1.3fr 1fr 1fr;
  gap: var(--sc-space-lg);
}

.chart-container {
  width: 100%;
  height: 300px;
}

.chart-container--wide {
  height: 320px;
}

.chart-empty {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 160px;
  font-size: 13px;
  color: var(--sc-screen-text-muted);
  border: 1px dashed var(--sc-screen-panel-border);
  border-radius: var(--sc-radius-md);
}

.recent-list {
  display: flex;
  flex-direction: column;
}

.recent-row {
  display: grid;
  grid-template-columns: 1.4fr 0.8fr 0.8fr 1fr 1.2fr;
  gap: var(--sc-space-sm);
  padding: 10px var(--sc-space-sm);
  font-size: 13px;
  color: var(--sc-screen-text);
  border-bottom: 1px solid var(--sc-screen-panel-border);
}

.recent-row--head {
  color: var(--sc-screen-text-muted);
  font-weight: 600;
}

.recent-code {
  color: var(--sc-screen-accent);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.batch-status {
  display: inline-block;
  padding: 2px 10px;
  border-radius: 999px;
  font-size: 12px;
  border: 1px solid var(--sc-screen-panel-border);
}

.batch-status--active {
  color: var(--sc-screen-accent);
  border-color: var(--sc-screen-accent);
}

.batch-status--closed {
  color: var(--sc-success);
  border-color: var(--sc-success);
}

.batch-status--voided {
  color: var(--sc-danger);
  border-color: var(--sc-danger);
}

@media (max-width: 1200px) {
  .chart-row {
    grid-template-columns: 1fr;
  }
}
</style>
