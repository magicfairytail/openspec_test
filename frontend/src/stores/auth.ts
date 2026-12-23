import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import {
  authApi,
  type ChangePasswordPayload,
  type ChangePasswordResult,
  type LoginPayload,
} from '@/api/auth'
import { ROLE_DEFAULT_HOME, UserRole, type UserContext } from '@/types/enums'

const ACCESS_TOKEN_KEY = 'sc_thesis_access_token'
const REFRESH_TOKEN_KEY = 'sc_thesis_refresh_token'
const REMEMBER_ME_KEY = 'sc_thesis_remember_me'

function readStoredToken(key: string): string | null {
  return localStorage.getItem(key) || sessionStorage.getItem(key)
}

export const useAuthStore = defineStore('auth', () => {
  const accessToken = ref<string | null>(readStoredToken(ACCESS_TOKEN_KEY))
  const refreshToken = ref<string | null>(readStoredToken(REFRESH_TOKEN_KEY))
  const user = ref<UserContext | null>(null)
  const loadingUser = ref(false)

  const isAuthenticated = computed(() => Boolean(accessToken.value || refreshToken.value))
  const userRole = computed<UserRole | null>(() => user.value?.role ?? null)
  const mustChangePassword = computed(() => {
    const current = user.value
    if (!current) return false
    return Boolean(current.must_change_password) || current.onboarding_required_type === 'change_password'
  })
  const defaultHomePath = computed(() => {
    if (!user.value) return '/login'
    if (mustChangePassword.value) {
      return '/force-change-password'
    }
    if (user.value.onboarding_required_type === 'school_profile') {
      return '/academic-affairs/school-info'
    }
    if (user.value.onboarding_required_type === 'expert_onboarding') {
      return '/expert/profile'
    }
    return ROLE_DEFAULT_HOME[user.value.role]
  })

  function clearStorageKeys() {
    localStorage.removeItem(ACCESS_TOKEN_KEY)
    localStorage.removeItem(REFRESH_TOKEN_KEY)
    localStorage.removeItem(REMEMBER_ME_KEY)
    sessionStorage.removeItem(ACCESS_TOKEN_KEY)
    sessionStorage.removeItem(REFRESH_TOKEN_KEY)
  }

  function setTokens(access: string, refresh: string | null, rememberMe: boolean) {
    accessToken.value = access
    refreshToken.value = refresh
    clearStorageKeys()
    const targetStorage = rememberMe ? localStorage : sessionStorage
    targetStorage.setItem(ACCESS_TOKEN_KEY, access)
    if (refresh) {
      targetStorage.setItem(REFRESH_TOKEN_KEY, refresh)
    }
    if (rememberMe) {
      localStorage.setItem(REMEMBER_ME_KEY, '1')
    }
  }

  function setUser(nextUser: UserContext | null) {
    user.value = nextUser
  }

  async function login(payload: LoginPayload): Promise<UserContext> {
    const res = await authApi.login(payload)
    setTokens(res.access_token, res.refresh_token, payload.remember_me)
    user.value = res.user
    return res.user
  }

  async function restoreSession(): Promise<UserContext | null> {
    if (user.value) return user.value
    if (!accessToken.value && !refreshToken.value) return null
    if (loadingUser.value) return user.value

    loadingUser.value = true
    try {
      if (!accessToken.value && refreshToken.value) {
        const refreshed = await authApi.refresh(refreshToken.value)
        const remembered = localStorage.getItem(REMEMBER_ME_KEY) === '1'
        setTokens(refreshed.access_token, refreshToken.value, remembered)
      }
      const me = await authApi.me()
      user.value = me
      return me
    } catch {
      clearSession()
      return null
    } finally {
      loadingUser.value = false
    }
  }

  async function changePassword(payload: ChangePasswordPayload): Promise<ChangePasswordResult> {
    const result = await authApi.changePassword(payload)
    // 修改密码成功后服务端会使旧令牌失效，前端同步清理会话并引导重新登录
    clearSession()
    return result
  }

  async function logout(): Promise<void> {
    try {
      if (accessToken.value) {
        await authApi.logout()
      }
    } catch {
      // 忽略网络错误，始终清理本地登录态
    } finally {
      clearSession()
    }
  }

  function clearSession() {
    accessToken.value = null
    refreshToken.value = null
    user.value = null
    clearStorageKeys()
  }

  return {
    accessToken,
    refreshToken,
    user,
    isAuthenticated,
    userRole,
    mustChangePassword,
    defaultHomePath,
    setTokens,
    setUser,
    login,
    restoreSession,
    changePassword,
    logout,
    clearSession,
  }
})
