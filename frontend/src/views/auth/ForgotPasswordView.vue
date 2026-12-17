<script setup lang="ts">
import { computed, onUnmounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, type FormInstance, type FormRules } from 'element-plus'
import { authApi } from '@/api/auth'

const router = useRouter()
const formRef = ref<FormInstance>()
const sendingCode = ref(false)
const submitting = ref(false)
const countdown = ref(0)
let timer: number | null = null

const form = reactive({
  channel: 'sms' as 'sms' | 'email',
  target: '',
  code: '',
  new_password: '',
  confirm_password: '',
})

const passwordStrength = computed(() => {
  const pwd = form.new_password
  if (!pwd) return { level: 'none' as const, label: '', passed: false }
  const categories = [
    /[a-z]/.test(pwd),
    /[A-Z]/.test(pwd),
    /\d/.test(pwd),
    /[^a-zA-Z0-9]/.test(pwd),
  ].filter(Boolean).length
  if (pwd.length < 8 || categories <= 1) {
    return { level: 'low' as const, label: '低（需提升至中及以上）', passed: false }
  }
  if ((pwd.length >= 10 && categories >= 3) || (pwd.length >= 8 && categories === 4)) {
    return { level: 'high' as const, label: '高', passed: true }
  }
  return { level: 'medium' as const, label: '中', passed: true }
})

const rules: FormRules = {
  target: [{ required: true, message: '请输入已绑定的手机号或邮箱', trigger: 'blur' }],
  code: [{ required: true, message: '请输入验证码', trigger: 'blur' }],
  new_password: [
    { required: true, message: '请输入新密码', trigger: 'blur' },
    {
      validator: (_rule, _val, cb) => {
        if (!passwordStrength.value.passed) {
          cb(new Error('密码强度为低，需至少 8 位且包含字母、数字、符号中至少 2 种'))
        } else {
          cb()
        }
      },
      trigger: 'blur',
    },
  ],
  confirm_password: [
    { required: true, message: '请再次确认新密码', trigger: 'blur' },
    {
      validator: (_rule, val, cb) => {
        if (val !== form.new_password) {
          cb(new Error('两次输入的密码不一致'))
        } else {
          cb()
        }
      },
      trigger: 'blur',
    },
  ],
}

async function handleSendCode() {
  if (!form.target.trim()) {
    ElMessage.warning('请先输入已绑定的手机号或邮箱')
    return
  }
  sendingCode.value = true
  try {
    await authApi.sendForgotPasswordCode({
      channel: form.channel,
      target: form.target.trim(),
    })
    ElMessage.success('验证码已发送，请注意查收（5 分钟内有效）')
    countdown.value = 60
    timer = window.setInterval(() => {
      countdown.value -= 1
      if (countdown.value <= 0 && timer !== null) {
        window.clearInterval(timer)
        timer = null
      }
    }, 1000)
  } finally {
    sendingCode.value = false
  }
}

async function handleReset() {
  if (!formRef.value) return
  const valid = await formRef.value.validate().catch(() => false)
  if (!valid) return

  submitting.value = true
  try {
    await authApi.resetForgotPassword({
      channel: form.channel,
      target: form.target.trim(),
      code: form.code.trim(),
      new_password: form.new_password,
      confirm_password: form.confirm_password,
    })
    ElMessage.success('密码重置成功，请使用新密码重新登录')
    await router.replace('/login')
  } finally {
    submitting.value = false
  }
}

onUnmounted(() => {
  if (timer !== null) {
    window.clearInterval(timer)
  }
})
</script>

<template>
  <div class="reset-page">
    <el-card class="reset-card" shadow="hover">
      <template #header>
        <div class="card-header">
          <span>找回密码</span>
          <router-link to="/login" class="back-link">返回登录</router-link>
        </div>
      </template>

      <el-form ref="formRef" :model="form" :rules="rules" label-width="96px">
        <el-form-item label="验证方式">
          <el-radio-group v-model="form.channel">
            <el-radio value="sms">安全手机号</el-radio>
            <el-radio value="email">安全邮箱</el-radio>
          </el-radio-group>
        </el-form-item>

        <el-form-item :label="form.channel === 'sms' ? '手机号' : '邮箱'" prop="target">
          <el-input
            v-model="form.target"
            :placeholder="form.channel === 'sms' ? '请输入已绑定手机号' : '请输入已绑定邮箱'"
          />
        </el-form-item>

        <el-form-item label="验证码" prop="code">
          <div class="code-row">
            <el-input v-model="form.code" placeholder="请输入 6 位验证码" />
            <el-button
              :disabled="countdown > 0"
              :loading="sendingCode"
              @click="handleSendCode"
            >
              {{ countdown > 0 ? `${countdown}s 后重试` : '发送验证码' }}
            </el-button>
          </div>
        </el-form-item>

        <el-form-item label="新密码" prop="new_password">
          <el-input v-model="form.new_password" type="password" show-password placeholder="至少 8 位且含两类及以上字符" />
          <div class="strength-bar">
            <span class="strength-label">密码强度：</span>
            <span class="bar-seg" :class="{ red: passwordStrength.level !== 'none' }" />
            <span class="bar-seg" :class="{ orange: passwordStrength.level === 'medium' || passwordStrength.level === 'high' }" />
            <span class="bar-seg" :class="{ green: passwordStrength.level === 'high' }" />
            <span class="strength-text">{{ passwordStrength.label }}</span>
          </div>
        </el-form-item>

        <el-form-item label="确认新密码" prop="confirm_password">
          <el-input v-model="form.confirm_password" type="password" show-password placeholder="请再次输入新密码" />
        </el-form-item>

        <el-form-item>
          <el-button type="primary" :loading="submitting" @click="handleReset">确认重置密码</el-button>
        </el-form-item>
      </el-form>
    </el-card>
  </div>
</template>

<style scoped>
.reset-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background: linear-gradient(180deg, var(--sc-primary) 0%, var(--sc-primary) 36%, var(--sc-bg-page) 36%, var(--sc-bg-page) 100%);
}

.reset-card {
  width: min(520px, 92vw);
}

.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-weight: 600;
}

.back-link {
  color: var(--sc-primary);
  font-size: 13px;
  text-decoration: none;
}

.code-row {
  display: flex;
  gap: 10px;
  width: 100%;
}

.strength-bar {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 6px;
  font-size: 12px;
  color: var(--sc-text-secondary);
}

.bar-seg {
  width: 28px;
  height: 8px;
  border-radius: 3px;
  background: var(--sc-border);
}

.bar-seg.red {
  background: var(--sc-danger);
}

.bar-seg.orange {
  background: var(--sc-warning);
}

.bar-seg.green {
  background: var(--sc-success);
}
</style>
