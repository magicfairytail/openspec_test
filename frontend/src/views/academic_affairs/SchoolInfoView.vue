<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, type FormInstance, type FormRules } from 'element-plus'
import { academicAffairsApi, type SchoolProfile, type SchoolProfileUpdate } from '@/api/academicAffairs'
import { authApi } from '@/api/auth'
import { useAuthStore } from '@/stores/auth'
import { isValidStudentCount, resolveSchoolProfileFirstLogin } from './logic'

const router = useRouter()
const authStore = useAuthStore()
const formRef = ref<FormInstance>()
const loading = ref(false)
const saving = ref(false)
const profileCompleted = ref<boolean | null>(null)
// 与后端 app/core/enums.py SICHUAN_CITIES 保持一致的四川省 21 个市州。
const sichuanCities: Array<{ value: string; label: string }> = [
  { value: '510100', label: '成都市' }, { value: '510300', label: '自贡市' },
  { value: '510400', label: '攀枝花市' }, { value: '510500', label: '泸州市' },
  { value: '510600', label: '德阳市' }, { value: '510700', label: '绵阳市' },
  { value: '510800', label: '广元市' }, { value: '510900', label: '遂宁市' },
  { value: '511000', label: '内江市' }, { value: '511100', label: '乐山市' },
  { value: '511300', label: '南充市' }, { value: '511400', label: '眉山市' },
  { value: '511500', label: '宜宾市' }, { value: '511600', label: '广安市' },
  { value: '511700', label: '达州市' }, { value: '511800', label: '雅安市' },
  { value: '511900', label: '巴中市' }, { value: '512000', label: '资阳市' },
  { value: '513200', label: '阿坝藏族羌族自治州' }, { value: '513300', label: '甘孜藏族自治州' },
  { value: '513400', label: '凉山彝族自治州' },
]
const profile = reactive<SchoolProfileUpdate & { school_code?: string }>({
  school_name: '', province: '四川省', city_code: '', city_address: '', student_count: 1,
})
// 仅按服务端 onboarding 状态或服务端返回的初始档案完成状态判断首登；路由 meta 只供守卫放行。
const firstLoginMode = computed(() =>
  resolveSchoolProfileFirstLogin(authStore.user?.onboarding_required_type, profileCompleted.value),
)
const rules: FormRules = {
  school_name: [{ required: true, message: '请填写学校名称', trigger: 'blur' }],
  province: [{ required: true, message: '请填写省份', trigger: 'blur' }],
  city_code: [{ required: true, message: '请选择学校所在市州', trigger: 'change' }],
  city_address: [{ required: true, message: '请填写学校地址', trigger: 'blur' }],
  student_count: [{
    trigger: 'change',
    validator: (_rule, value, callback) => {
      if (isValidStudentCount(value)) callback()
      else callback(new Error('在校学生规模须为 1 至 2147483647 的整数'))
    },
  }],
}

function applyProfile(data: SchoolProfile): void {
  profileCompleted.value = Boolean(data.profile_completed)
  Object.assign(profile, {
    school_code: data.school_code, school_name: data.school_name, province: data.province,
    city_code: data.city_code, city_address: data.city_address, student_count: data.student_count,
  })
}

async function load(): Promise<void> {
  loading.value = true
  try {
    applyProfile(await academicAffairsApi.getSchoolProfile())
  } catch { /* 拦截器已展示错误 */ } finally { loading.value = false }
}

async function save(): Promise<void> {
  const valid = await formRef.value?.validate().catch(() => false)
  if (!valid) return
  const wasFirstLogin = firstLoginMode.value
  saving.value = true
  try {
    const updated = await academicAffairsApi.updateSchoolProfile({
      school_name: profile.school_name, province: profile.province, city_code: profile.city_code,
      city_address: profile.city_address, student_count: Number(profile.student_count),
    })
    applyProfile(updated)
    ElMessage.success(wasFirstLogin ? '学校档案已补全' : '学校档案已保存')
    if (wasFirstLogin) {
      // 刷新会话解锁教务工作台；me 失败也不回滚已成功的档案保存。
      try { authStore.setUser(await authApi.me()) } catch { /* 拦截器已展示错误 */ }
      await router.replace('/academic-affairs/review-queue')
    } else {
      // 后续维护留在当前页原地刷新，不再被迫跳转。
      await load()
    }
  } catch { /* 拦截器已展示错误 */ } finally { saving.value = false }
}

onMounted(load)
</script>

<template>
  <section v-loading="loading" class="aa-page" aria-label="学校信息维护">
    <header class="aa-heading">
      <div>
        <p class="aa-eyebrow">ACADEMIC AFFAIRS · SCHOOL PROFILE</p>
        <h1>学校信息</h1>
        <p>核对并维护学校基础档案。首次登录须先补全带 * 的信息，保存后进入教务处工作台；已完成初始化的用户可在此直接修改并原地保存。</p>
      </div>
      <el-tag v-if="!firstLoginMode" type="success" effect="plain">已完成初始化</el-tag>
    </header>
    <el-alert v-if="firstLoginMode" title="首次登录引导：请确认学校名称、所在地、地址与学生规模。" type="info" :closable="false" show-icon class="aa-alert" />
    <el-card shadow="never" class="aa-card">
      <el-form ref="formRef" :model="profile" :rules="rules" label-position="top" class="aa-form-grid">
        <el-form-item label="学校标识码（只读）">
          <el-input :model-value="profile.school_code || '—'" disabled />
        </el-form-item>
        <el-form-item label="学校名称" prop="school_name">
          <el-input v-model="profile.school_name" maxlength="128" show-word-limit placeholder="请输入学校全称" />
        </el-form-item>
        <el-form-item label="所属省份" prop="province">
          <el-input v-model="profile.province" maxlength="32" />
        </el-form-item>
        <el-form-item label="所在市州" prop="city_code">
          <el-select v-model="profile.city_code" filterable placeholder="请选择四川省市州" style="width: 100%">
            <el-option v-for="city in sichuanCities" :key="city.value" :label="`${city.label}（${city.value}）`" :value="city.value" />
          </el-select>
        </el-form-item>
        <el-form-item label="学校地址" prop="city_address" class="aa-span-2">
          <el-input v-model="profile.city_address" maxlength="255" show-word-limit placeholder="请输入详细地址" />
        </el-form-item>
        <el-form-item label="在校学生规模（人）" prop="student_count">
          <el-input-number v-model="profile.student_count" :min="1" :max="2147483647" :step="100" :precision="0" controls-position="right" style="width: 100%" />
        </el-form-item>
      </el-form>
      <div class="aa-actions">
        <el-button type="primary" :loading="saving" @click="save">{{ firstLoginMode ? '保存并进入工作台' : '保存修改' }}</el-button>
        <el-button v-if="!firstLoginMode" :disabled="saving" @click="load">重新加载</el-button>
      </div>
    </el-card>
  </section>
</template>
