<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import PageHeader from '@/components/PageHeader.vue'
import { expertApi, type ExpertProfile, type ExpertProfilePayload } from '@/api/expert'
import { useAuthStore } from '@/stores/auth'
import { UserRole } from '@/types/enums'

const authStore = useAuthStore()
const router = useRouter()
const loading = ref(true)
const saving = ref(false)
const profile = ref<ExpertProfile | null>(null)
const bindVisible = ref(false)
const bindSending = ref(false)

const form = reactive({
  real_name: '',
  organization: '',
  title: '',
  major_field: '',
  bank_card: '',
  bank_name: '',
  id_card: '',
})

const bindForm = reactive<{
  channel: 'sms' | 'email'
  target: string
  code: string
}>({
  channel: 'email',
  target: '',
  code: '',
})

const isLeader = computed(() => authStore.userRole === UserRole.EXPERT_LEADER)
const isOnboarding = computed(() => !profile.value?.profile_completed)
const schoolSummary = computed(() => {
  if (!profile.value) return ''
  if (profile.value.is_external) return '校外专家（由评估院核定）'
  return profile.value.school_name || '未绑定高校'
})

function fillForm(next: ExpertProfile): void {
  form.real_name = next.real_name
  form.organization = next.organization
  form.title = next.title
  form.major_field = next.major_field
  form.bank_card = ''
  form.bank_name = ''
  form.id_card = ''
}

async function loadProfile(): Promise<void> {
  loading.value = true
  try {
    const next = await expertApi.getProfile()
    profile.value = next
    fillForm(next)
  } finally {
    loading.value = false
  }
}

async function submitProfile(): Promise<void> {
  if (!form.real_name.trim() || !form.organization.trim() || !form.title.trim() || !form.major_field.trim()) {
    ElMessage.warning('请完整填写姓名、所属组织、职称和专业领域')
    return
  }
  const payload: ExpertProfilePayload = {
    real_name: form.real_name.trim(),
    organization: form.organization.trim(),
    title: form.title.trim(),
    major_field: form.major_field.trim(),
  }
  if (!isLeader.value) {
    const hasSettlementInput = Boolean(form.bank_card.trim() || form.bank_name.trim() || form.id_card.trim())
    if (isOnboarding.value && (!form.bank_card.trim() || !form.bank_name.trim() || !form.id_card.trim())) {
      ElMessage.warning('普通评审专家首次初始化必须填写银行卡、开户行和身份证号')
      return
    }
    if (hasSettlementInput) {
      if (form.bank_card.trim()) payload.bank_card = form.bank_card.trim()
      if (form.bank_name.trim()) payload.bank_name = form.bank_name.trim()
      if (form.id_card.trim()) payload.id_card = form.id_card.trim()
    }
  }

  saving.value = true
  try {
    const wasOnboarding = isOnboarding.value
    if (wasOnboarding) {
      await expertApi.completeOnboarding(payload)
    } else {
      await expertApi.updateProfile(payload)
    }
    await loadProfile()
    if (wasOnboarding) {
      authStore.setUser(null)
      await authStore.restoreSession()
      ElMessage.success('档案初始化完成')
      await router.replace(authStore.defaultHomePath)
    } else {
      ElMessage.success('档案已更新')
    }
  } finally {
    saving.value = false
  }
}

function openBindDialog(): void {
  bindForm.channel = 'email'
  bindForm.target = ''
  bindForm.code = ''
  bindVisible.value = true
}

async function sendBindCode(): Promise<void> {
  if (!bindForm.target.trim()) {
    ElMessage.warning('请先输入新手机号或邮箱')
    return
  }
  bindSending.value = true
  try {
    const result = await expertApi.sendBindCode({
      channel: bindForm.channel,
      target: bindForm.target.trim(),
    })
    ElMessage.success(`验证码已发送，${Math.floor(result.ttl_seconds / 60)} 分钟内有效`)
  } finally {
    bindSending.value = false
  }
}

async function bindContact(): Promise<void> {
  if (!bindForm.target.trim() || !bindForm.code.trim()) {
    ElMessage.warning('请填写新联系方式与验证码')
    return
  }
  bindSending.value = true
  try {
    await expertApi.bindContact({
      channel: bindForm.channel,
      target: bindForm.target.trim(),
      code: bindForm.code.trim(),
    })
    ElMessage.success('联系方式已换绑')
    bindVisible.value = false
    await loadProfile()
  } finally {
    bindSending.value = false
  }
}

onMounted(loadProfile)
</script>

<template>
  <div>
    <PageHeader
      :title="isOnboarding ? '完善专家档案' : '个人档案'"
      :subtitle="isOnboarding ? '首次使用需补充基本信息，完成后即可进入工作台' : '敏感字段仅展示脱敏结果'"
    />

    <div v-loading="loading" class="profile-layout">
      <div class="sc-panel-card profile-card">
        <div class="profile-card-head">
          <div>
            <h3>{{ isLeader ? '专家组组长档案' : '评审专家档案' }}</h3>
            <p>账号：{{ profile?.username || '-' }}</p>
          </div>
          <el-tag :type="isLeader ? 'warning' : 'primary'" effect="light" round>
            {{ isLeader ? '专家组组长' : '普通评审专家' }}
          </el-tag>
        </div>

        <el-form label-position="top" class="profile-form">
          <div class="form-grid">
            <el-form-item label="姓名" required>
              <el-input v-model="form.real_name" maxlength="64" placeholder="请输入真实姓名" />
            </el-form-item>
            <el-form-item label="所属组织 / 单位" required>
              <el-input v-model="form.organization" maxlength="128" placeholder="请输入所在单位" />
            </el-form-item>
            <el-form-item label="职称" required>
              <el-input v-model="form.title" maxlength="64" placeholder="如：教授" />
            </el-form-item>
            <el-form-item label="评审专业领域" required>
              <el-input v-model="form.major_field" maxlength="128" placeholder="请输入主要专业领域" />
            </el-form-item>
          </div>

          <div class="readonly-school">
            <span class="readonly-label">归属高校 / 回避范围</span>
            <strong>{{ schoolSummary }}</strong>
            <small>该字段由评估院建号时核定，本人不可修改。</small>
          </div>

          <template v-if="!isLeader">
            <div class="section-title">评审费结算信息</div>
            <div class="form-grid">
              <el-form-item label="银行卡号" :required="isOnboarding">
                <el-input
                  v-model="form.bank_card"
                  maxlength="32"
                  :placeholder="profile?.bank_card_masked || '请输入银行卡号'"
                />
              </el-form-item>
              <el-form-item label="开户行" :required="isOnboarding">
                <el-input
                  v-model="form.bank_name"
                  maxlength="128"
                  :placeholder="profile?.bank_name || '请输入开户行'"
                />
              </el-form-item>
              <el-form-item label="身份证号" :required="isOnboarding">
                <el-input
                  v-model="form.id_card"
                  maxlength="32"
                  :placeholder="profile?.id_card_masked || '请输入身份证号'"
                />
              </el-form-item>
            </div>
          </template>
        </el-form>

        <div class="profile-actions">
          <el-button type="primary" :loading="saving" @click="submitProfile">
            {{ isOnboarding ? '完成初始化' : '保存修改' }}
          </el-button>
        </div>
      </div>

      <aside class="sc-panel-card contact-card">
        <h3>联系方式</h3>
        <div class="contact-row">
          <span>手机号</span>
          <strong>{{ profile?.phone_masked || '未绑定' }}</strong>
        </div>
        <div class="contact-row">
          <span>邮箱</span>
          <strong>{{ profile?.email_masked || '未绑定' }}</strong>
        </div>
        <el-button plain @click="openBindDialog">换绑手机或邮箱</el-button>
        <p class="contact-tip">换绑手机号必须通过短信验证码；短信网关不可用时不会降级为邮件绑定。</p>
      </aside>
    </div>

    <el-dialog v-model="bindVisible" title="换绑联系方式" width="460px">
      <el-form label-position="top">
        <el-form-item label="验证方式">
          <el-radio-group v-model="bindForm.channel">
            <el-radio value="email">邮箱</el-radio>
            <el-radio value="sms">手机短信</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item :label="bindForm.channel === 'email' ? '新邮箱' : '新手机号'">
          <el-input v-model="bindForm.target" maxlength="254" placeholder="请输入新联系方式" />
        </el-form-item>
        <el-form-item label="验证码">
          <div class="code-row">
            <el-input v-model="bindForm.code" maxlength="16" placeholder="请输入验证码" />
            <el-button :loading="bindSending" @click="sendBindCode">发送验证码</el-button>
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="bindVisible = false">取消</el-button>
        <el-button type="primary" :loading="bindSending" @click="bindContact">确认换绑</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.profile-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  gap: var(--sc-space-lg);
  align-items: start;
}

.profile-card-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: var(--sc-space-lg);
}

.profile-card-head h3,
.contact-card h3 {
  margin: 0 0 6px;
  font-size: 16px;
}

.profile-card-head p {
  margin: 0;
  color: var(--sc-text-secondary);
  font-size: 13px;
}

.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 var(--sc-space-md);
}

.readonly-school {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 12px 14px;
  margin-bottom: var(--sc-space-lg);
  background: var(--sc-bg-table-header);
  border-radius: var(--sc-radius-md);
}

.readonly-label {
  color: var(--sc-text-secondary);
  font-size: 12px;
}

.readonly-school small {
  color: var(--sc-text-secondary);
}

.section-title {
  margin: 4px 0 var(--sc-space-md);
  padding-left: 10px;
  border-left: 3px solid var(--sc-primary);
  font-weight: 600;
}

.profile-actions {
  display: flex;
  justify-content: flex-end;
  gap: var(--sc-space-sm);
  padding-top: var(--sc-space-sm);
  border-top: 1px solid var(--sc-border);
}

.contact-card {
  display: flex;
  flex-direction: column;
  gap: var(--sc-space-md);
}

.contact-row {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  padding-bottom: 10px;
  border-bottom: 1px dashed var(--sc-border);
}

.contact-row span {
  color: var(--sc-text-secondary);
}

.contact-tip {
  margin: 0;
  color: var(--sc-text-secondary);
  font-size: 12px;
  line-height: 1.6;
}

.code-row {
  display: flex;
  width: 100%;
  gap: var(--sc-space-sm);
}

@media (max-width: 900px) {
  .profile-layout,
  .form-grid {
    grid-template-columns: 1fr;
  }
}
</style>
