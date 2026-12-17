/**
 * ECharts 5 统一图表主题配色（覆盖常规浅色统计图与评估院深色数据大屏）
 * 供 Track 1 DashboardView 及后续统计模块统一引入，禁止各页面自定义冲突配色。
 */

/** 常规浅色管理后台图表配色序列 */
export const SC_LIGHT_CHART_COLORS = [
  '#1677ff', // 政务主蓝
  '#16a34a', // 通过绿
  '#d97706', // 预警橙
  '#dc2626', // 未通过红
  '#6366f1', // 辅助靛蓝
  '#0891b2', // 辅助青蓝
] as const

/** 系统使用数据大屏（深色科技政务风）图表配色序列 */
export const SC_SCREEN_CHART_COLORS = [
  '#22d3ee', // 霓虹青（主柱/趋势）
  '#f59e0b', // 琥珀金（折线/同比）
  '#3b82f6', // 科技蓝
  '#10b981', // 翠绿
  '#f43f5e', // 告警红
  '#a855f7', // 扩展紫
] as const

/** 大屏通用坐标轴与提示框基础配置 */
export const SC_SCREEN_BASE_OPTION = {
  color: [...SC_SCREEN_CHART_COLORS],
  textStyle: {
    color: '#e2e8f0',
    fontFamily: "-apple-system, BlinkMacSystemFont, 'PingFang SC', 'Microsoft YaHei', sans-serif",
  },
  tooltip: {
    backgroundColor: 'rgba(7, 20, 38, 0.94)',
    borderColor: 'rgba(34, 211, 238, 0.45)',
    textStyle: { color: '#f8fafc' },
  },
  grid: {
    top: 36,
    right: 20,
    bottom: 28,
    left: 44,
    containLabel: true,
  },
} as const
