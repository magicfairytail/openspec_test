<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { academicAffairsApi, type CollegeAccountItem, type CollegeItem } from '@/api/academicAffairs'
import { formatDateTime } from './format'

const activeTab = ref('colleges')
const loading = ref(false)
const saving = ref(false)
const colleges = ref<CollegeItem[]>([])
const collegeTotal = ref(0)
const accounts = ref<CollegeAccountItem[]>([])
const accountTotal = ref(0)
const collegeOptions = ref<CollegeItem[]>([])
const collegeQuery = reactive({ page: 1, page_size: 10, keyword: '', status: '' as number | string })
const accountQuery = reactive({ page: 1, page_size: 10, keyword: '', college_id: '' as number | string, status: '' as number | string })

const collegeDialog = ref(false)
const editingCollegeId = ref<number | null>(null)
const collegeForm = reactive({ college_code: '', college_name: '', contact_name: '', contact_phone: '' })
const accountDialog = ref(false)
const editingAccountId = ref<number | null>(null)
const accountForm = reactive({ username: '', real_name: '', college_id: null as number | null, phone: '', email: '', status: 1 })
const enabledCollegeOptions = computed(() => collegeOptions.value.filter((item) => item.status === 1))
const accountDialogCollegeOptions = computed(() => editingAccountId.value === null ? enabledCollegeOptions.value : collegeOptions.value)
const credentials = ref<{ title: string; username: string; password: string; expires: string } | null>(null)

async function loadColleges(): Promise<void> {
  loading.value = true
  try {
    const data = await academicAffairsApi.listColleges(collegeQuery)
    colleges.value = data.items
    collegeTotal.value = data.total
  } catch { /* 全局提示 */ } finally { loading.value = false }
}
async function loadAllCollegeOptions(): Promise<void> {
  // 筛选必须包含已停用学院；新建账号下拉再单独只保留启用学院。
  try { collegeOptions.value = (await academicAffairsApi.listColleges({ page: 1, page_size: 100 })).items } catch { /* 全局提示 */ }
}
async function loadAccounts(): Promise<void> {
  loading.value = true
  try {
    const data = await academicAffairsApi.listAccounts(accountQuery)
    accounts.value = data.items
    accountTotal.value = data.total
  } catch { /* 全局提示 */ } finally { loading.value = false }
}
function searchColleges(): void { collegeQuery.page = 1; void loadColleges() }
function searchAccounts(): void { accountQuery.page = 1; void loadAccounts() }

function openCollege(row?: CollegeItem): void {
  editingCollegeId.value = row?.id ?? null
  Object.assign(collegeForm, row
    ? { college_code: row.college_code, college_name: row.college_name, contact_name: row.contact_name, contact_phone: row.contact_phone }
    : { college_code: '', college_name: '', contact_name: '', contact_phone: '' })
  collegeDialog.value = true
}
async function saveCollege(): Promise<void> {
  if (!collegeForm.college_code.trim() || !collegeForm.college_name.trim()) { ElMessage.warning('请填写学院代码和名称'); return }
  saving.value = true
  try {
    if (editingCollegeId.value === null) await academicAffairsApi.createCollege({ ...collegeForm })
    else await academicAffairsApi.updateCollege(editingCollegeId.value, { college_name: collegeForm.college_name, contact_name: collegeForm.contact_name, contact_phone: collegeForm.contact_phone })
    ElMessage.success(editingCollegeId.value === null ? '学院已创建' : '学院信息已更新')
    collegeDialog.value = false
    await Promise.all([loadColleges(), loadAllCollegeOptions()])
  } catch { /* 全局提示 */ } finally { saving.value = false }
}
async function toggleCollege(row: CollegeItem): Promise<void> {
  const next = row.status === 1 ? 0 : 1
  try {
    await ElMessageBox.confirm(next === 0 ? '停用后，该学院启用中的账号会同时停用并退出登录，是否继续？' : '启用学院不会自动恢复已停用的账号。是否继续？', '变更学院状态', { type: 'warning' })
    await academicAffairsApi.updateCollege(row.id, { status: next })
    ElMessage.success(next === 0 ? '学院已停用' : '学院已启用')
    await Promise.all([loadColleges(), loadAllCollegeOptions(), loadAccounts()])
  } catch { /* 取消或全局提示 */ }
}

function openAccount(row?: CollegeAccountItem): void {
  editingAccountId.value = row?.id ?? null
  Object.assign(accountForm, row
    ? { username: row.username, real_name: row.real_name, college_id: row.college_id, phone: '', email: '', status: row.status }
    : { username: '', real_name: '', college_id: enabledCollegeOptions.value[0]?.id ?? null, phone: '', email: '', status: 1 })
  accountDialog.value = true
}
async function saveAccount(): Promise<void> {
  if (editingAccountId.value === null) {
    if (!accountForm.username.trim() || !accountForm.real_name.trim() || !accountForm.college_id) { ElMessage.warning('请填写账号、姓名并选择学院'); return }
    saving.value = true
    try {
      const created = await academicAffairsApi.createAccount({
        username: accountForm.username.trim(), real_name: accountForm.real_name.trim(), college_id: accountForm.college_id,
        phone: accountForm.phone.trim() || undefined, email: accountForm.email.trim() || undefined,
      })
      accountDialog.value = false
      credentials.value = { title: '学院账号创建成功，临时密码仅展示本次', username: created.username, password: created.temp_password, expires: created.initial_password_expires_at ?? '' }
      await loadAccounts()
    } catch { /* 全局提示 */ } finally { saving.value = false }
  } else {
    if (!accountForm.real_name.trim()) { ElMessage.warning('请填写姓名'); return }
    saving.value = true
    try {
      await academicAffairsApi.updateAccount(editingAccountId.value, { real_name: accountForm.real_name.trim(), status: accountForm.status })
      ElMessage.success('账号信息已更新')
      accountDialog.value = false
      await loadAccounts()
    } catch { /* 全局提示 */ } finally { saving.value = false }
  }
}
async function toggleAccount(row: CollegeAccountItem): Promise<void> {
  const next = row.status === 1 ? 0 : 1
  try {
    await ElMessageBox.confirm(next === 0 ? '停用后该账号会立即退出登录，是否继续？' : '启用后该账号仍须使用原临时密码首次登录并改密，是否继续？', '变更账号状态', { type: 'warning' })
    await academicAffairsApi.updateAccount(row.id, { status: next })
    ElMessage.success(next === 1 ? '账号已启用' : '账号已停用')
    await loadAccounts()
  } catch { /* 取消或全局提示 */ }
}
async function resetPassword(row: CollegeAccountItem): Promise<void> {
  try {
    await ElMessageBox.confirm('重置后旧临时密码和现有登录会话立即失效，系统将生成新的 72 小时临时密码。', '重置临时密码', { type: 'warning' })
    const result = await academicAffairsApi.resetPassword(row.id)
    credentials.value = { title: '临时密码已重置，仅展示本次', username: row.username, password: result.temp_password, expires: result.initial_password_expires_at }
    await loadAccounts()
  } catch { /* 取消或全局提示 */ }
}
async function forceLogout(row: CollegeAccountItem): Promise<void> {
  try {
    await ElMessageBox.confirm('强制下线会立即使该账号的全部登录会话失效，不改密码、不改变启停状态。', '强制下线', { type: 'warning' })
    await academicAffairsApi.forceLogout(row.id)
    ElMessage.success('已强制下线')
    await loadAccounts()
  } catch { /* 取消或全局提示 */ }
}
async function copyCredentials(): Promise<void> {
  if (!credentials.value) return
  try {
    await navigator.clipboard.writeText(`账号：${credentials.value.username}\n临时密码：${credentials.value.password}`)
    ElMessage.success('账号和临时密码已复制')
  } catch { ElMessage.info('请手动选择并复制临时密码') }
}
function date(value: string | null): string { return formatDateTime(value) }

watch(activeTab, (tab) => { if (tab === 'accounts') { void loadAccounts(); void loadAllCollegeOptions() } else void loadColleges() })
onMounted(() => { void loadColleges(); void loadAllCollegeOptions() })
</script>

<template>
  <section class="aa-page" aria-label="二级学院与账号管理">
    <header class="aa-heading">
      <div><p class="aa-eyebrow">ACADEMIC AFFAIRS · ORGANIZATION</p><h1>二级学院管理</h1><p>维护本院组织与学院教学秘书账号。账号停用、密码重置与强制下线均独立记录审计日志。</p></div>
    </header>
    <el-tabs v-model="activeTab" class="aa-tabs">
      <el-tab-pane label="学院列表" name="colleges">
        <el-card shadow="never" class="aa-card">
          <div class="aa-toolbar">
            <el-input v-model="collegeQuery.keyword" clearable placeholder="按学院代码 / 名称搜索" style="width: 240px" @keyup.enter="searchColleges" @clear="searchColleges" />
            <el-select v-model="collegeQuery.status" clearable placeholder="全部状态" style="width: 130px" @change="searchColleges"><el-option label="启用" :value="1" /><el-option label="停用" :value="0" /></el-select>
            <el-button type="primary" plain @click="searchColleges">查询</el-button>
            <span class="aa-spacer" />
            <el-button type="primary" @click="openCollege()">新增学院</el-button>
          </div>
          <el-table v-loading="loading" :data="colleges" empty-text="暂无学院" border>
            <el-table-column prop="college_code" label="学院代码" width="120" />
            <el-table-column prop="college_name" label="学院名称" min-width="180" />
            <el-table-column prop="contact_name" label="联系人" width="110" />
            <el-table-column prop="contact_phone" label="联系电话" width="150" />
            <el-table-column label="状态" width="90"><template #default="{ row }"><el-tag :type="row.status === 1 ? 'success' : 'info'" effect="light">{{ row.status === 1 ? '启用' : '停用' }}</el-tag></template></el-table-column>
            <el-table-column label="操作" width="180" fixed="right"><template #default="{ row }"><el-button link type="primary" @click="openCollege(row)">编辑</el-button><el-button link :type="row.status === 1 ? 'danger' : 'success'" @click="toggleCollege(row)">{{ row.status === 1 ? '停用' : '启用' }}</el-button></template></el-table-column>
          </el-table>
          <el-pagination v-model:current-page="collegeQuery.page" v-model:page-size="collegeQuery.page_size" :total="collegeTotal" layout="total, prev, pager, next" class="aa-pagination" @current-change="loadColleges" />
        </el-card>
      </el-tab-pane>
      <el-tab-pane label="学院账号" name="accounts">
        <el-card shadow="never" class="aa-card">
          <div class="aa-toolbar">
            <el-input v-model="accountQuery.keyword" clearable placeholder="按账号 / 姓名搜索" style="width: 210px" @keyup.enter="searchAccounts" @clear="searchAccounts" />
            <el-select v-model="accountQuery.college_id" clearable filterable placeholder="全部学院" style="width: 200px" @change="searchAccounts"><el-option v-for="item in collegeOptions" :key="item.id" :label="item.college_name" :value="item.id" /></el-select>
            <el-select v-model="accountQuery.status" clearable placeholder="全部状态" style="width: 120px" @change="searchAccounts"><el-option label="启用" :value="1" /><el-option label="停用" :value="0" /></el-select>
            <el-button type="primary" plain @click="searchAccounts">查询</el-button>
            <span class="aa-spacer" />
            <el-button type="primary" @click="openAccount()">新增账号</el-button>
          </div>
          <el-table v-loading="loading" :data="accounts" empty-text="暂无学院账号" border>
            <el-table-column prop="username" label="登录账号" min-width="130" />
            <el-table-column prop="real_name" label="姓名" width="100" />
            <el-table-column prop="college_name" label="所属学院" min-width="150" />
            <el-table-column label="脱敏手机号" width="135"><template #default="{ row }">{{ row.phone_masked || '—' }}</template></el-table-column>
            <el-table-column label="首次改密 / 有效期" min-width="210"><template #default="{ row }"><el-tag size="small" :type="row.must_change_password ? 'warning' : 'success'" effect="plain">{{ row.must_change_password ? '待改密' : '已激活' }}</el-tag><span class="aa-sub">{{ date(row.initial_password_expires_at) }}</span></template></el-table-column>
            <el-table-column label="最近登录 / 锁定至" min-width="170"><template #default="{ row }"><span class="aa-sub">{{ date(row.last_login_at) }}</span><span v-if="row.locked_until" class="aa-danger">锁定至 {{ date(row.locked_until) }}</span></template></el-table-column>
            <el-table-column label="状态" width="85"><template #default="{ row }"><el-tag :type="row.status === 1 ? 'success' : 'info'">{{ row.status === 1 ? '启用' : '停用' }}</el-tag></template></el-table-column>
            <el-table-column label="操作" width="300" fixed="right"><template #default="{ row }"><el-button link type="primary" @click="openAccount(row)">编辑</el-button><el-button link type="primary" @click="resetPassword(row)">重置密码</el-button><el-button link type="warning" @click="forceLogout(row)">强制下线</el-button><el-button link :type="row.status === 1 ? 'danger' : 'success'" @click="toggleAccount(row)">{{ row.status === 1 ? '停用' : '启用' }}</el-button></template></el-table-column>
          </el-table>
          <el-pagination v-model:current-page="accountQuery.page" v-model:page-size="accountQuery.page_size" :total="accountTotal" layout="total, prev, pager, next" class="aa-pagination" @current-change="loadAccounts" />
        </el-card>
      </el-tab-pane>
    </el-tabs>

    <el-dialog v-model="collegeDialog" :title="editingCollegeId === null ? '新增学院' : '编辑学院'" width="520px">
      <el-form label-position="top">
        <el-form-item label="学院代码 *"><el-input v-model="collegeForm.college_code" :disabled="editingCollegeId !== null" maxlength="64" placeholder="如 CS01" /></el-form-item>
        <el-form-item label="学院名称 *"><el-input v-model="collegeForm.college_name" maxlength="128" /></el-form-item>
        <el-form-item label="联系人"><el-input v-model="collegeForm.contact_name" maxlength="64" /></el-form-item>
        <el-form-item label="联系电话"><el-input v-model="collegeForm.contact_phone" maxlength="64" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="collegeDialog = false">取消</el-button><el-button type="primary" :loading="saving" @click="saveCollege">保存</el-button></template>
    </el-dialog>

    <el-dialog v-model="accountDialog" :title="editingAccountId === null ? '新增学院账号' : '编辑学院账号'" width="540px">
      <el-form label-position="top">
        <el-form-item label="登录账号 *"><el-input v-model="accountForm.username" :disabled="editingAccountId !== null" maxlength="64" placeholder="字母、数字或下划线" /></el-form-item>
        <el-form-item label="姓名 *"><el-input v-model="accountForm.real_name" maxlength="64" /></el-form-item>
        <el-form-item label="所属学院 *"><el-select v-model="accountForm.college_id" :disabled="editingAccountId !== null" filterable placeholder="选择学院" style="width: 100%"><el-option v-for="item in accountDialogCollegeOptions" :key="item.id" :label="item.college_name" :value="item.id" /></el-select></el-form-item>
        <template v-if="editingAccountId === null">
          <el-form-item label="手机号（选填）"><el-input v-model="accountForm.phone" maxlength="11" placeholder="11 位中国大陆手机号" /></el-form-item>
          <el-form-item label="邮箱（选填）"><el-input v-model="accountForm.email" maxlength="254" placeholder="用于登录与通知" /></el-form-item>
          <el-alert title="创建成功后仅展示一次 72 小时临时密码；账号首次登录必须改密。" type="info" :closable="false" show-icon />
        </template>
        <el-form-item v-else label="账号状态"><el-radio-group v-model="accountForm.status"><el-radio :value="1">启用</el-radio><el-radio :value="0">停用</el-radio></el-radio-group></el-form-item>
      </el-form>
      <template #footer><el-button @click="accountDialog = false">取消</el-button><el-button type="primary" :loading="saving" @click="saveAccount">保存</el-button></template>
    </el-dialog>

    <el-dialog :model-value="credentials !== null" :title="credentials?.title" width="500px" :close-on-click-modal="false" @update:model-value="credentials = null">
      <el-alert title="临时密码只在当前窗口显示一次，请立即通过可靠渠道交给使用人。" type="warning" :closable="false" show-icon class="aa-alert" />
      <el-descriptions v-if="credentials" :column="1" border>
        <el-descriptions-item label="登录账号">{{ credentials.username }}</el-descriptions-item>
        <el-descriptions-item label="临时密码"><code class="aa-secret">{{ credentials.password }}</code></el-descriptions-item>
        <el-descriptions-item label="有效期至">{{ date(credentials.expires) }}</el-descriptions-item>
      </el-descriptions>
      <template #footer><el-button type="primary" plain @click="copyCredentials">复制账号与密码</el-button><el-button @click="credentials = null">我已保存，关闭</el-button></template>
    </el-dialog>
  </section>
</template>
