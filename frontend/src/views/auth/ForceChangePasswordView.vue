<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, type FormInstance, type FormRules } from 'element-plus'
import PageHeader from '@/components/PageHeader.vue'
import { useAuthStore } from '@/stores/auth'
import { USER_ROLE_LABELS } from '@/types/enums'

const MAX_PASSWORD_LENGTH = 64
const MIN_PASSWORD_LENGTH = 8
const MAX_PASSWORD_BYTES = 72

const router = useRouter()
const authStore = useAuthStore()

const formRef = ref<FormInstance>()
const submitting = ref(false)
const form = reactive({
  old_password: '',
  new_password: '',
  confirm_password: '',
})

const identityText = computed(() => {
  const current = authStore.user
  if (!current) return ''
  const name = current.real_name || current.username
  return `${name}（${USER_ROLE_LABELS[current.role]}）`
})

function utf8ByteLength(value: string): number {
  return new TextEncoder().encode(value).length
}

const passwordStrength = computed(() => {
  const pwd = form.new_password
  if (!pwd) return { level: 'none' as const, label: '', passed: false }
  const length = Array.from(pwd).length
  const bytes = utf8ByteLength(pwd)
  const categories = [
    /[a-z]/.test(pwd),
    /[A-Z]/.test(pwd),
    /\d/.test(pwd),
    /[^a-zA-Z0-9]/.test(pwd),
  ].filter(Boolean).length

  if (length < MIN_PASSWORD_LENGTH || categories <= 1 || bytes > MAX_PASSWORD_BYTES) {
    return {
      level: 'low' as const,
      label: bytes > MAX_PASSWORD_BYTES ? '超过 72 字节上限' : '低（需提升至中及以上）',
      passed: false,
    }
  }
  if (length > MAX_PASSWORD_LENGTH) {
    return { level: 'low' as const, label: '超过 64 位上限', passed: false }
  }
  if ((length >= 10 && categories >= 3) || (length >= MIN_PASSWORD_LENGTH && categories === 4)) {
    return { level: 'high' as const, label: '高', passed: true }
  }
  return { level: 'medium' as const, label: '中', passed: true }
})

const rules: FormRules = {
  old_password: [{ required: true, message: '请输入初始临时密码', trigger: 'blur' }],
  new_password: [
    { required: true, message: '请输入新密码', trigger: 'blur' },
    {
      validator: (_rule, val: string, cb) => {
        if (!val) {
          cb()
          return
        }
        const length = Array.from(val).length
        const bytes = utf8ByteLength(val)
        if (length < MIN_PASSWORD_LENGTH || !passwordStrength.value.passed) {
          if (length > MAX_PASSWORD_LENGTH) {
            cb(new Error('密码长度不能超过 64 位'))
          } else if (bytes > MAX_PASSWORD_BYTES) {
            cb(new Error('密码 UTF-8 编码长度不能超过 72 字节'))
          } else {
            cb(new Error('密码强度为低，需包含字母、数字或符号组合且达到中及以上强度'))
          }
        } else if (bytes > MAX_PASSWORD_BYTES) {
          cb(new Error('密码 UTF-8 编码长度不能超过 72 字节'))
        } else if (val === form.old_password) {
          cb(new Error('新密码不能与初始临时密码相同'))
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
      validator: (_rule, val: string, cb) => {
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

async function handleSubmit() {
  if (!formRef.value) return
  const valid = await formRef.value.validate().catch(() => false)
  if (!valid) return

  submitting.value = true
  try {
    await authStore.changePassword({
      old_password: form.old_password,
      new_password: form.new_password,
      confirm_password: form.confirm_password,
    })
    ElMessage.success('密码修改成功，请使用新密码重新登录')
    await router.replace('/login')
  } finally {
    submitting.value = false
  }
}

async function handleLogout() {
  await authStore.logout()
  await router.replace('/login')
}
</script>

<template>
  <div class="force-change-page">
    <el-card class="force-change-card" shadow="hover">
      <PageHeader
        title="首次修改密码"
        subtitle="为确保账号安全，请先修改初始临时密码后使用新密码重新登录"
      />

      <el-alert
        class="force-tip"
        type="warning"
        :closable="false"
        show-icon
        title="首次登录或管理员重置密码后，须先修改临时密码。"
        description="临时密码有效期为 72 小时，过期后请联系上级管理员重新补发；新密码须为 8-64 位且 UTF-8 编码不超过 72 字节。"
      />

      <p v-if="identityText" class="identity-line">当前账号：{{ identityText }}</p>

      <el-form
        ref="formRef"
        :model="form"
        :rules="rules"
        label-position="top"
        @keyup.enter="handleSubmit"
      >
        <el-form-item label="初始临时密码" prop="old_password">
          <el-input
            v-model="form.old_password"
            type="password"
            show-password
            autocomplete="current-password"
            placeholder="请输入管理员发放的初始临时密码"
          />
        </el-form-item>

        <el-form-item label="新密码" prop="new_password">
          <el-input
            v-model="form.new_password"
            type="password"
            show-password
            autocomplete="new-password"
            placeholder="8-64 位，含字母、数字、符号中至少 2 类"
          />
          <div class="strength-bar">
            <span class="strength-label">密码强度：</span>
            <span class="bar-seg" :class="{ red: passwordStrength.level !== 'none' }" />
            <span
              class="bar-seg"
              :class="{ orange: passwordStrength.level === 'medium' || passwordStrength.level === 'high' }"
            />
            <span class="bar-seg" :class="{ green: passwordStrength.level === 'high' }" />
            <span class="strength-text">{{ passwordStrength.label }}</span>
          </div>
        </el-form-item>

        <el-form-item label="确认新密码" prop="confirm_password">
          <el-input
            v-model="form.confirm_password"
            type="password"
            show-password
            autocomplete="new-password"
            placeholder="请再次输入新密码"
          />
        </el-form-item>

        <div class="form-actions">
          <el-button type="primary" :loading="submitting" @click="handleSubmit">
            确认修改并重新登录
          </el-button>
          <el-button :disabled="submitting" @click="handleLogout">退出登录</el-button>
        </div>
      </el-form>
    </el-card>
  </div>
</template>

<style scoped>
.force-change-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: var(--sc-space-xl);
  background: linear-gradient(
    180deg,
    var(--sc-primary) 0%,
    var(--sc-primary) 24%,
    var(--sc-bg-page) 24%,
    var(--sc-bg-page) 100%
  );
}

.force-change-card {
  width: min(560px, 100%);
  border-radius: var(--sc-radius-xl);
  box-shadow: var(--sc-shadow-dialog);
}

.force-tip {
  margin-bottom: var(--sc-space-md);
}

.identity-line {
  margin: 0 0 var(--sc-space-md);
  font-size: 13px;
  color: var(--sc-text-regular);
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

.form-actions {
  display: flex;
  gap: var(--sc-space-sm);
  margin-top: var(--sc-space-lg);
}

.form-actions .el-button {
  flex: 1;
}
</style>
