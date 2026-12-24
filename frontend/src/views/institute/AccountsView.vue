<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import PageHeader from '@/components/PageHeader.vue'
import { useAuthStore } from '@/stores/auth'
import { ApiRequestError } from '@/utils/http'
import { instituteApi, type AccountItem, type CreateAccountPayload, type UpdateAccountPayload } from '@/api/institute'
import { UserRole } from '@/types/enums'
import {
  ACCOUNT_ROLE_OPTIONS,
  CITY_LABEL_MAP,
  ROLE_LABEL_MAP,
  SICHUAN_CITIES,
  formatDateTime,
  isExpertRole,
} from './constants'
import InstituteState from './components/InstituteState.vue'

interface AccountFormState {
  id: number | null
  username: string
  real_name: string
  role: UserRole
  phone: string
  email: string
  school_code: string
  school_name: string
  city_code: string
  school_id: number | undefined
  is_external: boolean
  major_field: string
  status: number
}

interface OneTimePassword {
  username: string
  password: string
  expiresAt: string
  kind: 'create' | 'reset'
}

const authStore = useAuthStore()

const loading = ref(false)
const forbidden = ref(false)
const loadError = ref('')
const items = ref<AccountItem[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(10)

const query = reactive<{ role: string; keyword: string; status: number | undefined }>({
  role: '',
  keyword: '',
  status: undefined,
})

function createDefaultForm(): AccountFormState {
  return {
    id: null,
    username: '',
    real_name: '',
    role: UserRole.ACADEMIC_AFFAIRS,
    phone: '',
    email: '',
    school_code: '',
    school_name: '',
    city_code: '',
    school_id: undefined,
    is_external: false,
    major_field: '',
    status: 1,
  }
}

const form = reactive<AccountFormState>(createDefaultForm())
const formVisible = ref(false)
const formSubmitting = ref(false)
const formError = ref('')
const isEdit = computed(() => form.id !== null)
const formIsExpert = computed(() => isExpertRole(form.role))
const formIsAcademicAffairs = computed(() => form.role === UserRole.ACADEMIC_AFFAIRS)

const passwordVisible = ref(false)
const oneTimePassword = ref<OneTimePassword | null>(null)
const passwordCopied = ref(false)

const resettingId = ref<number | null>(null)
const loggingOutId = ref<number | null>(null)

function roleLabel(role: string): string {
  return ROLE_LABEL_MAP[role] ?? role
}

function roleTagType(role: string): 'primary' | 'success' | 'warning' | 'info' | 'danger' {
  if (role === UserRole.INSTITUTE_ADMIN) return 'danger'
  if (role === UserRole.ACADEMIC_AFFAIRS) return 'primary'
  if (role === UserRole.EXPERT_LEADER) return 'warning'
  return 'success'
}

function orgSummary(row: AccountItem): string {
  if (row.school_name) return row.school_name
  if (row.city_code) return `${CITY_LABEL_MAP[row.city_code] ?? row.city_code}（${row.city_code}）`
  if (row.is_external) return '校外专家'
  return '—'
}

function contactSummary(row: AccountItem): string {
  const parts = [row.phone_masked, row.email_masked].filter(Boolean)
  return parts.length ? parts.join(' / ') : '未登记'
}

function isSelf(row: AccountItem): boolean {
  return authStore.user?.id === row.id
}

function handleLoadError(err: unknown): void {
  if (err instanceof ApiRequestError && (err.code === 40300 || err.httpStatus === 403)) {
    forbidden.value = true
    return
  }
  loadError.value = err instanceof Error ? err.message : '账号列表加载失败'
}

async function fetchAccounts(): Promise<void> {
  loading.value = true
  loadError.value = ''
  try {
    const res = await instituteApi.listAccounts({
      role: query.role || undefined,
      keyword: query.keyword.trim() || undefined,
      status: query.status,
      page: page.value,
      page_size: pageSize.value,
    })
    items.value = res.items ?? []
    total.value = res.total ?? 0
    forbidden.value = false
  } catch (err) {
    handleLoadError(err)
    items.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
}

function handleSearch(): void {
  page.value = 1
  void fetchAccounts()
}

function handleReset(): void {
  query.role = ''
  query.keyword = ''
  query.status = undefined
  page.value = 1
  void fetchAccounts()
}

function handlePageChange(next: number): void {
  page.value = next
  void fetchAccounts()
}

function handlePageSizeChange(size: number): void {
  pageSize.value = size
  page.value = 1
  void fetchAccounts()
}

function openCreate(): void {
  Object.assign(form, createDefaultForm())
  formError.value = ''
  formVisible.value = true
}

function openEdit(row: AccountItem): void {
  Object.assign(form, {
    id: row.id,
    username: row.username,
    real_name: row.real_name ?? '',
    role: (row.role as UserRole) ?? UserRole.EXPERT,
    phone: '',
    email: '',
    school_code: row.school_code ?? '',
    school_name: row.school_name ?? '',
    city_code: row.city_code ?? '',
    school_id: row.school_id ?? undefined,
    is_external: Boolean(row.is_external),
    major_field: row.major_field ?? '',
    status: row.status,
  })
  formError.value = ''
  formVisible.value = true
}

function showOneTimePassword(payload: OneTimePassword): void {
  oneTimePassword.value = payload
  passwordCopied.value = false
  passwordVisible.value = true
}

async function copyPassword(): Promise<void> {
  const pwd = oneTimePassword.value?.password
  if (!pwd) return
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(pwd)
    } else {
      const input = document.createElement('textarea')
      input.value = pwd
      document.body.appendChild(input)
      input.select()
      document.execCommand('copy')
      document.body.removeChild(input)
    }
    passwordCopied.value = true
    ElMessage.success('临时密码已复制')
  } catch {
    ElMessage.warning('复制失败，请手动选中并复制临时密码')
  }
}

function validateForm(): string | null {
  if (!form.real_name.trim()) return '请填写真实姓名'
  if (!isEdit.value && !form.username.trim()) return '请填写登录账号'
  if (formIsAcademicAffairs.value && !form.city_code) {
    return '教务处账号必须选择四川省 21 市州编码，以自动创建学校空壳'
  }
  if (formIsExpert.value && !form.is_external && !form.school_id) {
    return '校内专家必须指定所属高校以保障同校回避（校外专家请勾选“校外专家”）'
  }
  if (form.phone.trim() && !/^1[3-9]\d{9}$/.test(form.phone.trim())) {
    return '手机号格式不正确'
  }
  if (form.email.trim() && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(form.email.trim())) {
    return '邮箱格式不正确'
  }
  return null
}

function buildCreatePayload(): CreateAccountPayload {
  const payload: CreateAccountPayload = {
    username: form.username.trim(),
    real_name: form.real_name.trim(),
    role: form.role,
  }
  if (form.phone.trim()) payload.phone = form.phone.trim()
  if (form.email.trim()) payload.email = form.email.trim()
  if (formIsAcademicAffairs.value) {
    payload.city_code = form.city_code
    if (form.school_name.trim()) payload.school_name = form.school_name.trim()
    if (form.school_code.trim()) payload.school_code = form.school_code.trim()
  }
  if (formIsExpert.value) {
    if (form.school_id) payload.school_id = Number(form.school_id)
    payload.is_external = form.is_external
    if (form.major_field.trim()) payload.major_field = form.major_field.trim()
  }
  return payload
}

function buildUpdatePayload(): UpdateAccountPayload {
  const payload: UpdateAccountPayload = {
    real_name: form.real_name.trim(),
    role: form.role,
    status: form.status,
  }
  if (formIsExpert.value) {
    payload.school_id = form.school_id ? Number(form.school_id) : null
    payload.is_external = form.is_external
    payload.major_field = form.major_field.trim()
  }
  return payload
}

async function submitForm(): Promise<void> {
  const validation = validateForm()
  if (validation) {
    formError.value = validation
    return
  }
  formSubmitting.value = true
  formError.value = ''
  try {
    if (isEdit.value && form.id !== null) {
      const result = await instituteApi.updateAccount(form.id, buildUpdatePayload())
      const revoked = result.revoked_conflict_assignments ?? 0
      if (revoked > 0) {
        ElMessage.warning(`专家所属高校已变更，自动撤回 ${revoked} 条在途同校冲突任务并已通知组长补派`)
      } else {
        ElMessage.success('账号信息已更新')
      }
    } else {
      const result = await instituteApi.createAccount(buildCreatePayload())
      formVisible.value = false
      if (result.temp_password) {
        showOneTimePassword({
          username: result.username || form.username.trim(),
          password: result.temp_password,
          expiresAt: result.initial_password_expires_at || '',
          kind: 'create',
        })
      } else {
        ElMessage.success('账号创建成功')
      }
      await fetchAccounts()
      return
    }
    formVisible.value = false
    await fetchAccounts()
  } catch (err) {
    formError.value = err instanceof Error ? err.message : '保存失败，请稍后重试'
  } finally {
    formSubmitting.value = false
  }
}

async function resetPassword(row: AccountItem): Promise<void> {
  if (isSelf(row)) {
    ElMessage.warning('不能对当前登录的本人账号重置临时密码')
    return
  }
  try {
    await ElMessageBox.confirm(
      `确认重置账号「${row.username}」的临时密码？重置后原密码立即失效、旧令牌被踢下线，新临时密码 72 小时内有效。`,
      '重置临时密码',
      { type: 'warning', confirmButtonText: '确认重置', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  resettingId.value = row.id
  try {
    const res = await instituteApi.resetAccountPassword(row.id)
    showOneTimePassword({
      username: row.username,
      password: res.temp_password,
      expiresAt: res.initial_password_expires_at,
      kind: 'reset',
    })
    await fetchAccounts()
  } catch {
    // 错误提示由 http 拦截器统一展示
  } finally {
    resettingId.value = null
  }
}

async function forceLogout(row: AccountItem): Promise<void> {
  if (isSelf(row)) {
    ElMessage.warning('不能对当前登录的本人账号执行强制下线')
    return
  }
  try {
    await ElMessageBox.confirm(
      `确认强制下线账号「${row.username}」？该账号的访问/刷新令牌将立即失效，须重新登录；原密码与档案保持不变。`,
      '一键强制下线',
      { type: 'warning', confirmButtonText: '确认下线', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  loggingOutId.value = row.id
  try {
    const res = await instituteApi.forceLogoutAccount(row.id)
    ElMessage.success(`已强制下线「${row.username}」（令牌版本 v${res.token_version}）`)
    await fetchAccounts()
  } catch {
    // 错误提示由 http 拦截器统一展示
  } finally {
    loggingOutId.value = null
  }
}

onMounted(() => {
  void fetchAccounts()
})
</script>

<template>
  <div class="accounts-view">
    <PageHeader title="账号与权限中心" subtitle="统一管理教务处（市州编码空壳建校）、专家/组长与管理员账号">
      <template #extra>
        <el-button type="primary" :disabled="forbidden" @click="openCreate">新建账号</el-button>
      </template>
    </PageHeader>

    <InstituteState v-if="forbidden" state="forbidden" />

    <template v-else>
      <div class="sc-stat-strip">
        <div class="sc-stat-item">
          <span>账号总数</span>
          <span class="sc-stat-value">{{ total }}</span>
        </div>
        <div class="sc-stat-item">
          <span>当前筛选</span>
          <span class="sc-stat-value">{{ query.role ? roleLabel(query.role) : '全部角色' }}</span>
        </div>
        <div class="sc-stat-item">
          <span>临时密码有效期</span>
          <span class="sc-stat-value">72h</span>
        </div>
      </div>

      <div class="sc-filter-bar">
        <el-select v-model="query.role" placeholder="全部角色" clearable class="filter-role" @change="handleSearch">
          <el-option v-for="opt in ACCOUNT_ROLE_OPTIONS" :key="opt.value" :label="opt.label" :value="opt.value" />
        </el-select>
        <el-input
          v-model="query.keyword"
          placeholder="账号 / 姓名 / 高校关键词"
          clearable
          class="filter-keyword"
          @keyup.enter="handleSearch"
        />
        <el-select v-model="query.status" placeholder="全部状态" clearable class="filter-status" @change="handleSearch">
          <el-option label="启用" :value="1" />
          <el-option label="禁用" :value="0" />
        </el-select>
        <div class="sc-filter-actions">
          <el-button type="primary" @click="handleSearch">查询</el-button>
          <el-button @click="handleReset">重置</el-button>
        </div>
      </div>

      <InstituteState v-if="loading && !items.length" state="loading" message="正在加载账号列表…" />
      <InstituteState
        v-else-if="loadError && !items.length"
        state="error"
        :message="loadError"
        title="账号列表加载失败"
        @retry="fetchAccounts"
      />
      <InstituteState v-else-if="!loading && !items.length" state="empty" description="暂无符合条件的账号，可调整筛选条件或新建账号" />

      <template v-else>
        <el-table v-loading="loading" :data="items" class="sc-table sc-table--striped" border row-key="id">
          <el-table-column prop="username" label="登录账号" min-width="130" show-overflow-tooltip />
          <el-table-column prop="real_name" label="姓名" min-width="100" show-overflow-tooltip />
          <el-table-column label="角色" min-width="130">
            <template #default="{ row }">
              <el-tag :type="roleTagType(row.role)" effect="light" round>{{ roleLabel(row.role) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="所属高校 / 市州" min-width="180" show-overflow-tooltip>
            <template #default="{ row }">
              <span>{{ orgSummary(row) }}</span>
              <el-tag v-if="isExpertRole(row.role) && row.is_external" type="info" size="small" class="ml-tag">
                校外专家
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="联系方式（脱敏）" min-width="190" show-overflow-tooltip>
            <template #default="{ row }">{{ contactSummary(row) }}</template>
          </el-table-column>
          <el-table-column label="状态" width="90">
            <template #default="{ row }">
              <el-tag :type="row.status === 1 ? 'success' : 'info'" effect="light" round>
                {{ row.status === 1 ? '启用' : '禁用' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="最近登录" min-width="150">
            <template #default="{ row }">{{ formatDateTime(row.last_login_at) }}</template>
          </el-table-column>
          <el-table-column label="操作" width="270" fixed="right">
            <template #default="{ row }">
              <div class="row-actions">
                <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
                <el-tooltip :disabled="!isSelf(row)" content="不能对本人账号重置临时密码" placement="top">
                  <span>
                    <el-button
                      link
                      type="primary"
                      :disabled="isSelf(row)"
                      :loading="resettingId === row.id"
                      @click="resetPassword(row)"
                    >
                      重置临时密码
                    </el-button>
                  </span>
                </el-tooltip>
                <el-tooltip :disabled="!isSelf(row)" content="不能对本人账号执行强制下线" placement="top">
                  <span>
                    <el-button
                      link
                      type="danger"
                      :disabled="isSelf(row)"
                      :loading="loggingOutId === row.id"
                      @click="forceLogout(row)"
                    >
                      强制下线
                    </el-button>
                  </span>
                </el-tooltip>
              </div>
            </template>
          </el-table-column>
        </el-table>

        <div class="sc-pagination-bar">
          <el-pagination
            :current-page="page"
            :page-size="pageSize"
            :page-sizes="[10, 20, 50]"
            :total="total"
            layout="total, sizes, prev, pager, next, jumper"
            @current-change="handlePageChange"
            @size-change="handlePageSizeChange"
          />
        </div>
      </template>
    </template>

    <el-dialog
      v-model="formVisible"
      :title="isEdit ? '编辑账号' : '新建账号'"
      width="620px"
      destroy-on-close
      :close-on-click-modal="false"
    >
      <el-alert v-if="formError" type="error" :closable="false" show-icon :title="formError" class="dialog-alert" />
      <el-form label-width="110px" class="account-form">
        <el-form-item v-if="!isEdit" label="登录账号" required>
          <el-input v-model="form.username" maxlength="64" placeholder="请输入登录账号" />
        </el-form-item>
        <el-form-item label="真实姓名" required>
          <el-input v-model="form.real_name" maxlength="64" placeholder="请输入真实姓名" />
        </el-form-item>
        <el-form-item label="角色" required>
          <el-select v-model="form.role" class="full-width" :disabled="isEdit">
            <el-option v-for="opt in ACCOUNT_ROLE_OPTIONS" :key="opt.value" :label="opt.label" :value="opt.value" />
          </el-select>
        </el-form-item>

        <template v-if="formIsAcademicAffairs && !isEdit">
          <el-form-item label="所属市州" required>
            <el-select v-model="form.city_code" class="full-width" filterable placeholder="请选择四川省 21 市州编码">
              <el-option
                v-for="city in SICHUAN_CITIES"
                :key="city.value"
                :label="`${city.label}（${city.value}）`"
                :value="city.value"
              />
            </el-select>
          </el-form-item>
          <el-form-item label="学校名称">
            <el-input v-model="form.school_name" maxlength="128" placeholder="可留空，由学校后续补全" />
          </el-form-item>
          <el-form-item label="学校代码">
            <el-input v-model="form.school_code" maxlength="64" placeholder="可留空，由学校后续补全" />
          </el-form-item>
        </template>

        <template v-if="formIsExpert">
          <el-form-item label="校外专家">
            <el-switch v-model="form.is_external" active-text="校外（无需所属高校）" inactive-text="校内" />
          </el-form-item>
          <el-form-item label="所属高校" :required="!form.is_external">
            <el-input-number v-model="form.school_id" :min="1" :controls="false" placeholder="请填写高校 ID" />
            <span class="field-hint">校内专家必填，用于同校回避；变更后将自动撤回冲突在途任务</span>
          </el-form-item>
          <el-form-item label="评审专业领域">
            <el-input v-model="form.major_field" maxlength="128" placeholder="如：计算机科学与技术" />
          </el-form-item>
        </template>

        <template v-if="!isEdit">
          <el-form-item label="手机号">
            <el-input v-model="form.phone" maxlength="11" placeholder="可选，加密落库并脱敏展示" />
          </el-form-item>
          <el-form-item label="邮箱">
            <el-input v-model="form.email" maxlength="128" placeholder="可选，加密落库并脱敏展示" />
          </el-form-item>
        </template>

        <el-form-item v-if="isEdit" label="账号状态">
          <el-radio-group v-model="form.status">
            <el-radio :value="1">启用</el-radio>
            <el-radio :value="0">禁用</el-radio>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="formVisible = false">取消</el-button>
        <el-button type="primary" :loading="formSubmitting" @click="submitForm">
          {{ isEdit ? '保存修改' : '创建账号' }}
        </el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="passwordVisible" title="一次性临时密码" width="520px" :close-on-click-modal="false">
      <template v-if="oneTimePassword">
        <el-alert
          type="warning"
          :closable="false"
          show-icon
          title="临时密码仅本次展示，请立即通过安全渠道交付给账号使用人"
          description="临时密码 72 小时内有效，首次登录后必须修改密码；逾期或遗失请重新重置。"
        />
        <div class="password-box">
          <div class="password-row">
            <span class="password-label">账号</span>
            <span class="password-value">{{ oneTimePassword.username }}</span>
          </div>
          <div class="password-row">
            <span class="password-label">临时密码</span>
            <code class="password-code">{{ oneTimePassword.password }}</code>
            <el-button size="small" type="primary" plain @click="copyPassword">
              {{ passwordCopied ? '已复制' : '复制' }}
            </el-button>
          </div>
          <div v-if="oneTimePassword.expiresAt" class="password-row">
            <span class="password-label">失效时间</span>
            <span class="password-value">{{ formatDateTime(oneTimePassword.expiresAt) }}</span>
          </div>
        </div>
      </template>
      <template #footer>
        <el-button type="primary" @click="passwordVisible = false">我已妥善记录</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.filter-role {
  width: 180px;
}

.filter-keyword {
  width: 240px;
}

.filter-status {
  width: 140px;
}

.ml-tag {
  margin-left: var(--sc-space-xs);
}

.row-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
}

.dialog-alert {
  margin-bottom: var(--sc-space-md);
}

.full-width {
  width: 100%;
}

.field-hint {
  margin-left: var(--sc-space-sm);
  font-size: 12px;
  color: var(--sc-text-secondary);
}

.password-box {
  margin-top: var(--sc-space-lg);
  padding: var(--sc-space-md);
  background-color: var(--sc-bg-subtle);
  border: 1px dashed var(--sc-border-strong);
  border-radius: var(--sc-radius-lg);
}

.password-row {
  display: flex;
  align-items: center;
  gap: var(--sc-space-sm);
  padding: 6px 0;
}

.password-label {
  width: 84px;
  color: var(--sc-text-secondary);
  font-size: 13px;
}

.password-value {
  color: var(--sc-text-primary);
  font-size: 14px;
}

.password-code {
  padding: 4px 10px;
  background-color: var(--sc-bg-card);
  border: 1px solid var(--sc-border-strong);
  border-radius: var(--sc-radius-sm);
  color: var(--sc-primary);
  font-size: 16px;
  font-weight: 600;
  letter-spacing: 1px;
}
</style>
