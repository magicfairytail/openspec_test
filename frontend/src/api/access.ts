import { http } from '@/utils/http'

export type AccessEventType = 'workspace_open' | 'dashboard_open'

export interface AccessPingPayload {
  event_type: AccessEventType
  path: string
}

export interface AccessPingResult {
  recorded: boolean
}

export const accessApi = {
  /**
   * 记录工作台/大屏访问事件（POST /api/v1/access/ping）。
   * 失败静默降级不打断界面；401 仍由 http 拦截器按既有鉴权流程处理。
   */
  ping(payload: AccessPingPayload): Promise<AccessPingResult> {
    return http.post<AccessPingResult>('/access/ping', payload, { silentError: true })
  },
}
