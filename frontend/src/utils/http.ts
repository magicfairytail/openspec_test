import axios, { AxiosError, type AxiosInstance, type AxiosRequestConfig } from 'axios'
import { ElMessage } from 'element-plus'
import type { ApiResponse } from '@/types/enums'

declare module 'axios' {
  export interface AxiosRequestConfig {
    /** 为 true 时，非 401 错误不弹出全局错误提示，由调用方静默降级处理 */
    silentError?: boolean
  }
}

export class ApiRequestError extends Error {
  code: number
  httpStatus: number
  data: unknown

  constructor(message: string, code: number, httpStatus: number, data: unknown = null) {
    super(message)
    this.name = 'ApiRequestError'
    this.code = code
    this.httpStatus = httpStatus
    this.data = data
  }
}

type UnauthorizedHandler = () => void

let unauthorizedHandler: UnauthorizedHandler | null = null
let unauthorizedNotifying = false

export function registerUnauthorizedHandler(handler: UnauthorizedHandler): void {
  unauthorizedHandler = handler
}

function getBearerToken(): string | null {
  return (
    localStorage.getItem('sc_thesis_access_token') ||
    sessionStorage.getItem('sc_thesis_access_token')
  )
}

const rawClient: AxiosInstance = axios.create({
  baseURL: '/api/v1',
  timeout: 30000,
})

rawClient.interceptors.request.use((config) => {
  const token = getBearerToken()
  if (token) {
    config.headers = config.headers ?? {}
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

rawClient.interceptors.response.use(
  (response) => {
    const payload = response.data as ApiResponse<unknown> | Blob
    if (payload instanceof Blob) {
      return response
    }
    if (payload && typeof payload === 'object' && 'code' in payload && payload.code !== 0) {
      const msg = payload.message || '请求处理失败'
      if (!response.config.silentError) {
        ElMessage.error(msg)
      }
      return Promise.reject(new ApiRequestError(msg, payload.code, response.status, payload.data))
    }
    return response
  },
  (error: AxiosError<ApiResponse<unknown>>) => {
    const status = error.response?.status ?? 0
    const body = error.response?.data
    const code = body?.code ?? (status ? status * 100 : 50000)
    const message = body?.message || (status === 401 ? '登录状态已过期，请重新登录' : '网络请求异常，请稍后重试')

    if (status === 401) {
      if (!unauthorizedNotifying) {
        unauthorizedNotifying = true
        ElMessage.warning(message)
        unauthorizedHandler?.()
        window.setTimeout(() => {
          unauthorizedNotifying = false
        }, 1200)
      }
    } else if (!error.config?.silentError) {
      ElMessage.error(message)
    }

    return Promise.reject(new ApiRequestError(message, code, status, body?.data ?? null))
  },
)

export const http = {
  async get<T>(url: string, config?: AxiosRequestConfig): Promise<T> {
    const res = await rawClient.get<ApiResponse<T>>(url, config)
    return res.data.data
  },
  async post<T>(url: string, data?: unknown, config?: AxiosRequestConfig): Promise<T> {
    const res = await rawClient.post<ApiResponse<T>>(url, data, config)
    return res.data.data
  },
  async put<T>(url: string, data?: unknown, config?: AxiosRequestConfig): Promise<T> {
    const res = await rawClient.put<ApiResponse<T>>(url, data, config)
    return res.data.data
  },
  async delete<T>(url: string, config?: AxiosRequestConfig): Promise<T> {
    const res = await rawClient.delete<ApiResponse<T>>(url, config)
    return res.data.data
  },
  raw: rawClient,
}
