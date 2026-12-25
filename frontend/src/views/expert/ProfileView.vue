<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import PageHeader from '@/components/PageHeader.vue'
import { useAuthStore } from '@/stores/auth'
import { UserRole } from '@/types/enums'
import {
  expertApi,
  type BindContactPayload,
  type ExpertProfile,
  type ExpertProfilePayload,
} from '@/api/expert'

const authStore = useAuthStore()
const isLeader = computed(() => authStore.userRole === UserRole.EXPERT_LEADER)
const loading = ref(false)
const saving = ref(false)
const profile = ref<ExpertProfile | null>(null)
const loadError = ref('')

const form = reactive({
  real_name: '',
  organization: '',
  title: '',
  major_field: '',
  bank_card: '',
  bank_name: '',
  id_card: '',
})

const bindVisible = ref(false)
const codeSending = ref(false)
const binding = ref(false)
const countdown = ref(0)
let timer: number | undefined
const bindForm = reactive<BindContactPayload>({
  channel: 'email',
  target: '',
  code: '',
})

function fillForm(data: ExpertProfile): void {
  form.real_name = data.real_name || ''
  form.organization = data.organization || ''
  form.title = data.title || ''
  form.major_field = data.major_field || ''
  form.bank_name = data.bank_name || ''
  form.bank_card = ''
  form.id_card = ''
}

async function loadProfile(): Promise<void> {
  loading.value = true
  loadError.value = ''
  try {
    profile.value = await expertApi.getProfile()
    fillForm(profile.value)
  } catch (error) {
    loadError.value = error instanceof Error ? error.message : '档案加载失败'
  } finally {
    loading.value = false
  }
}

function buildPayload(): ExpertProfilePayload {
  const payload: ExpertProfilePayload = {
    real_name: form.real_name.trim(),
    organization: form.organization.trim(),
    title: form.title.trim(),
    major_field: form.major_field.trim(),
  }
  // 组长端绝不采集和提交结算三项。
  if (!isLeader.value) {
    if (form.bank_card.trim()) payload.bank_card = form.bank_card.trim()
    if (form.bank_name.trim()) payload.bank_name = form.bank_name.trim()
    if (form.id_card.trim()) payload.id_card = form.id_card.trim().toUpperCase()
  }
  return payload
}

async function saveProfile(): Promise<void> {
  if (!form.real_name.trim() || !form.organization.trim() || !form.title.trim() || !form.major_field.trim()) {
    ElMessage.warning('请完整填写姓名、所属组织、职称与专业领域')
    return
  }
  if (
    !isLeader.value &&
    !profile.value?.profile_completed &&
    (!form.bank_card.trim() || !form.bank_name.trim() || !form.id_card.trim())
  ) {
    ElMessage.warning('普通评审专家首次建档必须填写银行卡、开户行与身份证')
    return
  }
  saving.value = true
  try {
    const payload = buildPayload()
    profile.value = profile.value?.profile_completed
      ? await expertApi.updateProfile(payload)
      : await expertApi.completeOnboarding(payload)
    fillForm(profile.value)
    if (authStore.user) {
      authStore.setUser({
        ...authStore.user,
        real_name: profile.value.real_name,
        onboarding_required_type: null,
      })
    }
    ElMessage.success('专家档案已保存')
  } finally {
    saving.value = false
  }
}

function openBind(channel: 'sms' | 'email'): void {
  bindForm.channel = channel
  bindForm.target = ''
  bindForm.code = ''
  countdown.value = 0
  bindVisible.value = true
}

function startCountdown(): void {
  countdown.value = 60
  window.clearInterval(timer)
  timer = window.setInterval(() => {
    countdown.value -= 1
    if (countdown.value <= 0) {
      window.clearInterval(timer)
      timer = undefined
    }
  }, 1000)
}

function validateTarget(): boolean {
  const target = bindForm.target.trim()
  if (bindForm.channel === 'sms' && !/^1[3-9]\d{9}$/.test(target)) {
    ElMessage.warning('请输入正确的 11 位手机号')
    return false
  }
  if (bindForm.channel === 'email' && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(target)) {
    ElMessage.warning('请输入正确的邮箱地址')
    return false
  }
  return true
}

async function sendCode(): Promise<void> {
  if (!validateTarget() || countdown.value > 0) return
  codeSending.value = true
  try {
    await expertApi.sendBindCode({
      channel: bindForm.channel,
      target: bindForm.target.trim(),
    })
    startCountdown()
    ElMessage.success('验证码已发送，5 分钟内有效')
  } finally {
    codeSending.value = false
  }
}

async function submitBind(): Promise<void> {
  if (!validateTarget() || !bindForm.code.trim()) {
    ElMessage.warning('请输入收到的验证码')
    return
  }
  binding.value = true
  try {
    await expertApi.bindContact({
      channel: bindForm.channel,
      target: bindForm.target.trim(),
      code: bindForm.code.trim(),
    })
    bindVisible.value = false
    await loadProfile()
    ElMessage.success('联系方式已换绑')
  } finally {
    binding.value = false
  }
}

onMounted(() => {
  void loadProfile()
})
onBeforeUnmount(() => {
  window.clearInterval(timer)
})
</script>

<template>
  <div>
    <PageHeader
      title="专家信息"
      :subtitle="isLeader ? '专家组组长按最小必要原则建档，无需采集结算信息' : '维护本人评审档案与加密脱敏联系方式'"
    />

    <el-alert
      v-if="loadError"
      type="error"
      :closable="false"
      show-icon
      :title="loadError"
      class="section-gap"
    />

    <div v-loading="loading" class="profile-grid">
      <section class="sc-panel-card">
        <h3 class="section-title">基本档案</h3>
        <el-form label-width="116px">
          <el-form-item label="登录账号">
            <el-input :model-value="profile?.username_masked || '***'" disabled />
          </el-form-item>
          <el-form-item label="真实姓名" required>
            <el-input v-model="form.real_name" maxlength="64" />
          </el-form-item>
          <el-form-item label="所属组织" required>
            <el-input v-model="form.organization" maxlength="128" />
          </el-form-item>
          <el-form-item label="职称" required>
            <el-input v-model="form.title" maxlength="64" />
          </el-form-item>
          <el-form-item label="专业领域" required>
            <el-input v-model="form.major_field" maxlength="128" />
          </el-form-item>
          <el-form-item label="归属高校">
            <el-input
              :model-value="profile?.is_external ? '校外专家/组长（免绑高校）' : profile?.school_name || '未绑定'"
              disabled
            />
            <div class="field-hint">归属高校与校内外属性由评估院建号设定，本人只读核对，不可自行修改。</div>
          </el-form-item>
        </el-form>
      </section>

      <section class="sc-panel-card">
        <h3 class="section-title">{{ isLeader ? '联系方式与安全' : '结算信息与安全' }}</h3>

        <template v-if="!isLeader">
          <el-alert
            type="info"
            :closable="false"
            show-icon
            title="结算信息仅普通专家采集，并加密存储、脱敏展示"
            class="section-gap"
          />
          <el-form label-width="116px">
            <el-form-item label="已绑定银行卡">
              <el-input :model-value="profile?.bank_card_masked || '未登记'" disabled />
            </el-form-item>
            <el-form-item label="开户行" :required="!profile?.profile_completed">
              <el-input v-model="form.bank_name" maxlength="128" placeholder="填写开户行；修改时请保持与结算卡一致" />
            </el-form-item>
            <el-form-item label="新银行卡号">
              <el-input v-model="form.bank_card" maxlength="64" placeholder="留空则保留原卡号" />
            </el-form-item>
            <el-form-item label="已绑定身份证">
              <el-input :model-value="profile?.id_card_masked || '未登记'" disabled />
            </el-form-item>
            <el-form-item label="新身份证号">
              <el-input v-model="form.id_card" maxlength="32" placeholder="留空则保留原证件；身份证唯一校验" />
            </el-form-item>
          </el-form>
        </template>

        <el-alert
          v-else
          type="success"
          :closable="false"
          show-icon
          title="按最小必要原则，组长页面与接口均不采集银行卡、开户行和身份证信息"
          class="section-gap"
        />

        <div class="contact-block">
          <div class="contact-row">
            <span class="contact-label">手机号（脱敏）</span>
            <span class="contact-value">{{ profile?.phone_masked || '未登记' }}</span>
            <el-button link type="primary" @click="openBind('sms')">换绑手机号</el-button>
          </div>
          <div class="contact-row">
            <span class="contact-label">邮箱（脱敏）</span>
            <span class="contact-value">{{ profile?.email_masked || '未登记' }}</span>
            <el-button link type="primary" @click="openBind('email')">换绑邮箱</el-button>
          </div>
          <p class="field-hint">验证码 5 分钟有效、60 秒冷却、核销即焚；手机号换绑仅通过短信验证码，不降级到邮件。</p>
        </div>
      </section>
    </div>

    <div class="form-actions">
      <el-button type="primary" :loading="saving" @click="saveProfile">
        {{ profile?.profile_completed ? '保存档案' : '完成首次建档' }}
      </el-button>
    </div>

    <el-dialog v-model="bindVisible" :title="bindForm.channel === 'sms' ? '换绑手机号' : '换绑邮箱'" width="480px">
      <el-alert
        v-if="bindForm.channel === 'sms'"
        type="warning"
        :closable="false"
        show-icon
        title="短信网关不可用时将拒绝发码并完整保留原手机号，不会降级为邮件或站内信。"
        class="section-gap"
      />
      <el-form label-width="90px">
        <el-form-item :label="bindForm.channel === 'sms' ? '新手机号' : '新邮箱'" required>
          <el-input
            v-model="bindForm.target"
            :maxlength="bindForm.channel === 'sms' ? 11 : 254"
            :placeholder="bindForm.channel === 'sms' ? '请输入新手机号' : '请输入新邮箱'"
          />
        </el-form-item>
        <el-form-item label="验证码" required>
          <div class="code-row">
            <el-input v-model="bindForm.code" maxlength="6" placeholder="6 位验证码" />
            <el-button :disabled="countdown > 0" :loading="codeSending" @click="sendCode">
              {{ countdown > 0 ? `${countdown}s` : '发送验证码' }}
            </el-button>
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="bindVisible = false">取消</el-button>
        <el-button type="primary" :loading="binding" @click="submitBind">确认换绑</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.profile-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--sc-space-lg);
}

.section-title {
  margin: 0 0 var(--sc-space-lg);
  font-size: 16px;
  color: var(--sc-text-primary);
}

.section-gap {
  margin-bottom: var(--sc-space-md);
}

.field-hint {
  margin-top: 6px;
  color: var(--sc-text-secondary);
  font-size: 12px;
  line-height: 1.5;
}

.contact-block {
  margin-top: var(--sc-space-lg);
  padding-top: var(--sc-space-md);
  border-top: 1px solid var(--sc-border);
}

.contact-row {
  display: grid;
  grid-template-columns: 120px 1fr auto;
  align-items: center;
  gap: var(--sc-space-sm);
  min-height: 44px;
}

.contact-label {
  color: var(--sc-text-secondary);
}

.contact-value {
  color: var(--sc-text-primary);
}

.form-actions {
  display: flex;
  justify-content: flex-end;
  margin-top: var(--sc-space-lg);
}

.code-row {
  display: flex;
  width: 100%;
  gap: var(--sc-space-sm);
}

@media (max-width: 1000px) {
  .profile-grid {
    grid-template-columns: 1fr;
  }
}
</style>
