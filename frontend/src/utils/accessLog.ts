import { accessApi, type AccessEventType } from '@/api/access'

const reportedWorkspaceKeys = new Set<string>()

function normalizePath(path: string): string {
  const withoutQuery = path.split(/[?#]/, 1)[0] || '/'
  return withoutQuery.slice(0, 255)
}

function send(eventType: AccessEventType, path: string, onFailure?: () => void): void {
  void accessApi
    .ping({ event_type: eventType, path })
    .catch(() => {
      // 失败静默降级不阻塞界面；401 由 http 拦截器按既有鉴权流程处理。
      // 回滚去重标记，允许后续访问重试上报。
      onFailure?.()
    })
}

/**
 * 上报工作台打开事件（workspace_open）。
 * 按「会话（access token）+ 路径」去重，避免路由切换或重复挂载导致的刷屏式重复上报；
 * 重新登录后 token 变化，会重新记录一次。
 */
export function reportWorkspaceOpen(path: string, sessionKey: string | null = null): void {
  const normalized = normalizePath(path)
  const dedupeKey = `${sessionKey ?? 'anonymous'}|${normalized}`
  if (reportedWorkspaceKeys.has(dedupeKey)) return
  reportedWorkspaceKeys.add(dedupeKey)
  send('workspace_open', normalized, () => {
    reportedWorkspaceKeys.delete(dedupeKey)
  })
}

/**
 * 上报评估院数据大屏打开事件（dashboard_open）。
 * 由调用方仅在「非大屏 -> 大屏」路由切换时触发，避免同一大屏内的路由/重复挂载重复上报。
 */
export function reportDashboardOpen(path: string): void {
  send('dashboard_open', normalizePath(path))
}
