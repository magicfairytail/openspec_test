import { http } from '@/utils/http'
import type { UserContext } from '@/types/enums'

export interface LoginPayload {
  account: string
  password: string
  remember_me: boolean
}

export interface LoginResult {
  access_token: string
  refresh_token: string
  token_type: string
  expires_in: number
  user: UserContext
}

export interface PasswordStrengthResult {
  level: 'low' | 'medium' | 'high'
  passed: boolean
  hints: string[]
}

export interface ChangePasswordPayload {
  old_password: string
  new_password: string
  confirm_password: string
}

export interface ChangePasswordResult {
  relogin_required: boolean
}

export const authApi = {
  login(payload: LoginPayload): Promise<LoginResult> {
    return http.post<LoginResult>('/auth/login', payload)
  },
  refresh(refreshToken: string): Promise<{ access_token: string; expires_in: number }> {
    return http.post<{ access_token: string; expires_in: number }>('/auth/refresh', {
      refresh_token: refreshToken,
    })
  },
  logout(): Promise<{ logged_out: boolean }> {
    return http.post<{ logged_out: boolean }>('/auth/logout', {})
  },
  me(): Promise<UserContext> {
    return http.get<UserContext>('/auth/me')
  },
  checkPasswordStrength(password: string): Promise<PasswordStrengthResult> {
    return http.post<PasswordStrengthResult>('/auth/password/strength', { password })
  },
  changePassword(payload: ChangePasswordPayload): Promise<ChangePasswordResult> {
    return http.post<ChangePasswordResult>('/auth/change-password', payload)
  },
  sendForgotPasswordCode(payload: {
    channel: 'sms' | 'email'
    target: string
  }): Promise<{ sent: boolean; ttl_seconds: number }> {
    return http.post<{ sent: boolean; ttl_seconds: number }>('/auth/forgot-password/send-code', payload)
  },
  resetForgotPassword(payload: {
    channel: 'sms' | 'email'
    target: string
    code: string
    new_password: string
    confirm_password: string
  }): Promise<{ reset: boolean }> {
    return http.post<{ reset: boolean }>('/auth/forgot-password/reset', payload)
  },
}
