<script setup lang="ts">
import { reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, type FormInstance, type FormRules } from 'element-plus'
import { useAuthStore } from '@/stores/auth'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()

const formRef = ref<FormInstance>()
const submitting = ref(false)
const form = reactive({
  account: '',
  password: '',
  remember_me: false,
})

const rules: FormRules = {
  account: [{ required: true, message: '请输入手机号、邮箱或昵称', trigger: 'blur' }],
  password: [{ required: true, message: '请输入密码', trigger: 'blur' }],
}

async function handleSubmit() {
  if (!formRef.value) return
  const valid = await formRef.value.validate().catch(() => false)
  if (!valid) return

  submitting.value = true
  try {
    await authStore.login({
      account: form.account.trim(),
      password: form.password,
      remember_me: form.remember_me,
    })
    ElMessage.success('登录成功')
    const redirect = typeof route.query.redirect === 'string' ? route.query.redirect : ''
    if (redirect && redirect !== '/login' && !authStore.user?.onboarding_required_type) {
      await router.replace(redirect)
    } else {
      await router.replace(authStore.defaultHomePath)
    }
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="login-page">
    <div class="login-banner">
      <div class="banner-title">四川省评估院本科论文抽检系统</div>
    </div>

    <div class="login-card">
      <div class="card-left">
        <div class="hero-badge">省 · 校 · 院 三级协同 &amp; 专家评审</div>
        <h2>本科毕业论文抽检平台</h2>
        <p>面向四川省教育评估院、高校教务处、二级学院与评审专家的一体化抽检评议与质量监管工作台。</p>
      </div>

      <div class="card-right">
        <h3 class="form-title">账号登录</h3>
        <el-form ref="formRef" :model="form" :rules="rules" size="large" @keyup.enter="handleSubmit">
          <el-form-item prop="account">
            <el-input
              v-model="form.account"
              placeholder="账号：手机号 / 邮箱 / 昵称"
              clearable
            />
          </el-form-item>

          <el-form-item prop="password">
            <el-input
              v-model="form.password"
              type="password"
              placeholder="密码：请输入您的密码"
              show-password
            />
          </el-form-item>

          <div class="form-options">
            <el-checkbox v-model="form.remember_me">记住密码</el-checkbox>
            <router-link to="/forgot-password" class="forgot-link">忘记密码？</router-link>
          </div>

          <el-button
            type="primary"
            class="submit-btn"
            :loading="submitting"
            @click="handleSubmit"
          >
            登录
          </el-button>
        </el-form>
      </div>
    </div>
  </div>
</template>

<style scoped>
.login-page {
  min-height: 100vh;
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  background-color: var(--sc-bg-page);
}

.login-banner {
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  height: 44vh;
  background: var(--sc-login-banner-gradient);
  padding: 28px 48px;
}

.banner-title {
  color: var(--sc-text-inverse);
  font-size: 24px;
  font-weight: 600;
  letter-spacing: 1px;
}

.login-card {
  position: relative;
  z-index: 2;
  width: min(860px, 92vw);
  min-height: 420px;
  background: var(--sc-bg-card);
  border-radius: var(--sc-radius-xl);
  box-shadow: var(--sc-shadow-dialog);
  display: grid;
  grid-template-columns: 1fr 1fr;
  overflow: hidden;
}

.card-left {
  padding: 48px 40px;
  background: linear-gradient(160deg, var(--sc-primary-soft) 0%, var(--sc-bg-card) 100%);
  border-right: 1px dashed var(--sc-primary-border);
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 14px;
}

.hero-badge {
  display: inline-block;
  align-self: flex-start;
  padding: 4px 12px;
  border-radius: 999px;
  background: var(--sc-bg-table-header);
  color: var(--sc-primary-active);
  font-size: 12px;
  font-weight: 600;
}

.card-left h2 {
  margin: 0;
  font-size: 24px;
  color: var(--sc-primary-active);
}

.card-left p {
  margin: 0;
  line-height: 1.7;
  color: var(--sc-text-regular);
  font-size: 14px;
}

.card-right {
  padding: 48px 44px;
  display: flex;
  flex-direction: column;
  justify-content: center;
}

.form-title {
  margin: 0 0 var(--sc-space-xl);
  font-size: 20px;
  color: var(--sc-text-primary);
}

.form-options {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 22px;
}

.forgot-link {
  color: var(--sc-primary);
  font-size: 14px;
  text-decoration: none;
}

.forgot-link:hover {
  text-decoration: underline;
}

.submit-btn {
  width: 100%;
  height: 44px;
  font-size: 16px;
}
</style>
