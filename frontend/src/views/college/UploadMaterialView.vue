<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import PageHeader from '@/components/PageHeader.vue'
import StatusTag from '@/components/StatusTag.vue'
import {
  collegeApi,
  type CollegeThesisDetail,
  type CollegeThesisItem,
} from '@/api/college'
import ThesisMetadataFields from './components/ThesisMetadataFields.vue'
import FileManager from './components/FileManager.vue'
import CsvImportDrawer from './components/CsvImportDrawer.vue'
import {
  buildThesisPayload,
  describeSubmitError,
  emptyThesisForm,
  errorMessageText,
  formFromDetail,
  statusLabel,
  type ThesisFormModel,
  type UiErrorContext,
} from './collegeUi'

const EDITABLE_STATUSES = new Set(['DRAFT', 'RETURNED'])

const route = useRoute()
const router = useRouter()

const form = reactive<ThesisFormModel>(emptyThesisForm())
const currentThesisId = ref<number | null>(null)
const currentThesis = ref<CollegeThesisDetail | null>(null)
const currentStatus = ref('DRAFT')
const loadingDetail = ref(false)
const saving = ref(false)
const submitting = ref(false)
const fileBusy = ref(false)
const editableTheses = ref<CollegeThesisItem[]>([])
const loadingEditable = ref(false)
const selectedEditableId = ref<number | null>(null)
const submitError = ref<UiErrorContext | null>(null)
const successNotice = ref('')
const loadError = ref('')
const csvDrawerVisible = ref(false)

let savePromise: Promise<CollegeThesisDetail | null> | null = null
let detailLoadSeq = 0

const isReturned = computed(() => currentStatus.value === 'RETURNED')
const isEditable = computed(
  () => currentThesisId.value === null || EDITABLE_STATUSES.has(currentStatus.value),
)
const actionsDisabled = computed(
  () => saving.value || submitting.value || fileBusy.value || !isEditable.value,
)
const saveButtonText = computed(() => (isReturned.value ? '保存修改' : '保存草稿'))
const submitButtonText = computed(() => (isReturned.value ? '重新提交校审' : '提交校审'))

const editableOptions = computed<CollegeThesisItem[]>(() => {
  const items = [...editableTheses.value]
  const current = currentThesis.value
  if (
    current &&
    EDITABLE_STATUSES.has(current.status) &&
    !items.some((item) => item.id === current.id)
  ) {
    items.unshift(current)
  }
  return items
})

function paperOptionLabel(item: CollegeThesisItem): string {
  const name = item.student_name || '未填姓名'
  const studentNo = item.student_no || '未填学号'
  const title = item.title || '未填题目'
  return `${name} · ${studentNo} · ${title}（${statusLabel(item.status)}）`
}

function routeThesisId(): number | null {
  const raw = Array.isArray(route.query.thesis_id) ? route.query.thesis_id[0] : route.query.thesis_id
  if (!raw) return null
  const parsed = Number(raw)
  return Number.isFinite(parsed) && parsed > 0 ? parsed : null
}

function syncRouteThesisId(thesisId: number) {
  if (routeThesisId() === thesisId) return
  void router.replace({
    path: route.path,
    query: { ...route.query, thesis_id: String(thesisId) },
  })
}

function clearRouteThesisId() {
  if (!('thesis_id' in route.query)) return
  const nextQuery = { ...route.query }
  delete nextQuery.thesis_id
  void router.replace({ path: route.path, query: nextQuery })
}

function resetNew() {
  detailLoadSeq += 1
  loadingDetail.value = false
  currentThesisId.value = null
  currentThesis.value = null
  currentStatus.value = 'DRAFT'
  selectedEditableId.value = null
  Object.assign(form, emptyThesisForm())
  submitError.value = null
  successNotice.value = ''
  loadError.value = ''
  clearRouteThesisId()
}

async function loadEditableTheses() {
  loadingEditable.value = true
  try {
    const [draftResult, returnedResult] = await Promise.allSettled([
      collegeApi.listResults(
        { status: 'DRAFT', page: 1, page_size: 100 },
        { silentError: true },
      ),
      collegeApi.listResults(
        { status: 'RETURNED', page: 1, page_size: 100 },
        { silentError: true },
      ),
    ])
    const items: CollegeThesisItem[] = []
    if (draftResult.status === 'fulfilled') items.push(...draftResult.value.items)
    if (returnedResult.status === 'fulfilled') items.push(...returnedResult.value.items)
    editableTheses.value = items
    if (currentThesisId.value !== null && EDITABLE_STATUSES.has(currentStatus.value)) {
      selectedEditableId.value = currentThesisId.value
    }
  } finally {
    loadingEditable.value = false
  }
}

async function openThesis(thesisId: number, updateRoute: boolean) {
  const seq = ++detailLoadSeq
  loadingDetail.value = true
  loadError.value = ''
  submitError.value = null
  successNotice.value = ''
  try {
    const detail = await collegeApi.getResultDetail(thesisId, { silentError: true })
    if (seq !== detailLoadSeq) return
    currentThesisId.value = detail.id
    currentThesis.value = detail
    currentStatus.value = detail.status
    Object.assign(form, formFromDetail(detail))
    selectedEditableId.value = EDITABLE_STATUSES.has(detail.status) ? detail.id : null
    if (updateRoute) syncRouteThesisId(detail.id)
  } catch (error) {
    if (seq !== detailLoadSeq) return
    loadError.value = errorMessageText(error, '论文信息加载失败，请检查网络后重试。')
  } finally {
    if (seq === detailLoadSeq) loadingDetail.value = false
  }
}

function retryLoad() {
  const thesisId = routeThesisId()
  if (thesisId !== null) {
    void openThesis(thesisId, false)
  } else {
    resetNew()
  }
}

function handleSelectEditable(value: unknown) {
  if (value === null || value === undefined || value === '') {
    resetNew()
    return
  }
  const thesisId = Number(value)
  if (Number.isFinite(thesisId) && thesisId > 0) {
    void openThesis(thesisId, true)
  }
}

function persistDraft(showToast = true): Promise<CollegeThesisDetail | null> {
  if (!isEditable.value) return Promise.resolve(null)
  if (savePromise) return savePromise

  savePromise = (async () => {
    saving.value = true
    const wasReturned = isReturned.value
    const editingId = currentThesisId.value
    try {
      const payload = buildThesisPayload(form)
      const detail = editingId
        ? await collegeApi.updateThesis(editingId, payload)
        : await collegeApi.createThesis(payload)
      currentThesisId.value = detail.id
      currentThesis.value = detail
      currentStatus.value = detail.status
      Object.assign(form, formFromDetail(detail))
      selectedEditableId.value = EDITABLE_STATUSES.has(detail.status) ? detail.id : null
      syncRouteThesisId(detail.id)
      loadError.value = ''
      if (showToast) {
        if (wasReturned) {
          ElMessage.success('修改已保存，论文仍处于退回修改状态')
        } else if (editingId) {
          ElMessage.success('草稿已保存')
        } else {
          ElMessage.success('草稿保存成功')
        }
      }
      void loadEditableTheses()
      return detail
    } catch {
      return null
    } finally {
      saving.value = false
      savePromise = null
    }
  })()

  return savePromise
}

async function handleSave() {
  if (actionsDisabled.value) return
  submitError.value = null
  successNotice.value = ''
  await persistDraft(true)
}

async function ensureThesisForUpload(): Promise<number | null> {
  if (currentThesisId.value !== null) return currentThesisId.value
  const detail = await persistDraft(false)
  return detail ? detail.id : null
}

function handleMainUploaded() {
  form.blindConfirmed = false
}

async function handleFilesChanged(thesisId: number) {
  try {
    const fresh = await collegeApi.getResultDetail(thesisId, { silentError: true })
    currentThesisId.value = fresh.id
    currentThesis.value = fresh
    currentStatus.value = fresh.status
    void loadEditableTheses()
  } catch {
    loadError.value = '材料变更已保存，但文件列表刷新失败，请刷新页面后查看最新材料。'
  }
}

async function handleSubmit() {
  if (actionsDisabled.value) return
  submitError.value = null
  successNotice.value = ''
  submitting.value = true
  try {
    const saved = await persistDraft(false)
    if (!saved) {
      submitError.value = {
        title: '无法提交校审',
        message: '当前信息保存未成功，请根据页面提示修正后再提交校审。',
        fields: [],
      }
      return
    }

    const result = await collegeApi.submitThesis(saved.id)
    successNotice.value = `论文已提交校审（送审版本 v${result.submission_version}），当前状态：${statusLabel(result.status)}。教务处将收到待审核通知。`
    ElMessage.success('提交校审成功')

    try {
      const fresh = await collegeApi.getResultDetail(saved.id, { silentError: true })
      currentThesisId.value = fresh.id
      currentThesis.value = fresh
      currentStatus.value = fresh.status
      Object.assign(form, formFromDetail(fresh))
      selectedEditableId.value = null
    } catch {
      currentStatus.value = result.status
      if (currentThesis.value) {
        currentThesis.value = {
          ...currentThesis.value,
          status: result.status,
          submission_version: result.submission_version,
        }
      }
      selectedEditableId.value = null
    }
    void loadEditableTheses()
  } catch (error) {
    submitError.value = describeSubmitError(error)
  } finally {
    submitting.value = false
  }
}

function handleCsvImported() {
  void loadEditableTheses()
}

function goResults() {
  void router.push('/college/results')
}

onMounted(() => {
  void loadEditableTheses()
  const thesisId = routeThesisId()
  if (thesisId !== null) {
    void openThesis(thesisId, false)
  }
})

watch(
  () => route.query.thesis_id,
  () => {
    const thesisId = routeThesisId()
    if (thesisId !== null) {
      if (thesisId !== currentThesisId.value) void openThesis(thesisId, false)
    } else if (currentThesisId.value !== null) {
      resetNew()
    }
  },
)
</script>

<template>
  <div class="college-upload-page">
    <PageHeader
      title="上传材料"
      subtitle="填报论文信息并上传盲审主文档、查重报告与补充附件；正式提交前请确认 13 项必填信息齐备。"
    >
      <template #extra>
        <el-button @click="csvDrawerVisible = true">CSV 批量导入</el-button>
        <el-button type="primary" plain @click="resetNew">新建论文</el-button>
      </template>
    </PageHeader>

    <section class="paper-bar" aria-label="论文选择">
      <div class="paper-bar-main">
        <span class="paper-bar-label">继续编辑已有论文</span>
        <el-select
          :model-value="selectedEditableId"
          class="paper-select"
          :loading="loadingEditable"
          filterable
          clearable
          placeholder="选择草稿或退回修改的论文"
          @change="handleSelectEditable"
        >
          <el-option
            v-for="item in editableOptions"
            :key="item.id"
            :label="paperOptionLabel(item)"
            :value="item.id"
          />
        </el-select>
        <span v-if="!editableOptions.length && !loadingEditable" class="paper-empty-hint">
          暂无草稿或退回论文，可直接填写下方新论文。
        </span>
      </div>
      <div v-if="currentThesis" class="paper-current">
        <span class="paper-code">论文编号：{{ currentThesis.thesis_code || '保存后生成' }}</span>
        <StatusTag :status="currentStatus" />
      </div>
    </section>

    <el-alert
      v-if="loadError"
      class="page-alert"
      type="error"
      show-icon
      :closable="false"
      :title="loadError"
    >
      <el-button type="primary" link @click="retryLoad">重试加载</el-button>
    </el-alert>

    <el-alert
      v-if="currentThesisId && !isEditable"
      class="page-alert"
      type="info"
      show-icon
      :closable="false"
      title="当前论文已提交或进入后续流程，如需查看完整进度与已发布反馈，请前往查询结果。"
    />

    <el-alert
      v-if="successNotice"
      class="page-alert"
      type="success"
      show-icon
      :closable="false"
      title="提交校审成功"
    >
      <div class="success-body">
        <p>{{ successNotice }}</p>
        <div class="success-actions">
          <el-button type="primary" @click="goResults">查看查询结果</el-button>
          <el-button @click="resetNew">新建下一篇</el-button>
        </div>
      </div>
    </el-alert>

    <el-alert
      v-if="submitError"
      class="page-alert"
      type="error"
      show-icon
      :closable="false"
      :title="submitError.title"
    >
      <div class="error-body">
        <p>{{ submitError.message }}</p>
        <div v-if="submitError.fields.length" class="field-tags">
          <el-tag v-for="field in submitError.fields" :key="field" type="danger" effect="plain">
            {{ field }}
          </el-tag>
        </div>
      </div>
    </el-alert>

    <div v-loading="loadingDetail" class="upload-workspace">
      <section class="form-panel">
        <div class="panel-heading">
          <div>
            <h3 class="panel-title">论文基本信息</h3>
            <p class="panel-hint">草稿阶段可按需暂存；标有 * 的 13 项为正式提交校审的必填内容。</p>
          </div>
        </div>
        <el-form class="paper-form" label-position="top" @submit.prevent>
          <ThesisMetadataFields :form="form" :disabled="!isEditable" />
        </el-form>
      </section>

      <FileManager
        :thesis-id="currentThesisId"
        :files="currentThesis?.files ?? []"
        :editable="isEditable"
        :ensure-thesis-id="ensureThesisForUpload"
        @main-uploaded="handleMainUploaded"
        @changed="handleFilesChanged"
        @busy-change="fileBusy = $event"
      />

      <div v-if="isEditable" class="form-actions">
        <el-button
          size="large"
          :loading="saving"
          :disabled="actionsDisabled && !saving"
          @click="handleSave"
        >
          {{ saveButtonText }}
        </el-button>
        <el-button
          type="primary"
          size="large"
          :loading="submitting"
          :disabled="actionsDisabled && !submitting"
          @click="handleSubmit"
        >
          {{ submitButtonText }}
        </el-button>
      </div>
      <p v-if="isEditable" class="submit-hint">
        提交校审后论文将进入“待教务处审核”，教务处将收到通知；提交前可随时保存草稿继续修改。
      </p>
    </div>

    <CsvImportDrawer v-model="csvDrawerVisible" @imported="handleCsvImported" />
  </div>
</template>

<style scoped>
.college-upload-page {
  width: 100%;
}

.paper-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--sc-space-sm);
  padding: var(--sc-space-sm) var(--sc-space-md);
  margin-bottom: var(--sc-space-md);
  border: 1px solid var(--sc-border);
  border-radius: var(--sc-radius-lg);
  background-color: var(--sc-bg-stripe);
}

.paper-bar-main {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sc-space-sm);
  flex: 1;
  min-width: 260px;
}

.paper-bar-label {
  flex-shrink: 0;
  font-size: 13px;
  font-weight: 600;
  color: var(--sc-text-regular);
}

.paper-select {
  width: min(460px, 100%);
}

.paper-empty-hint {
  font-size: 12px;
  color: var(--sc-text-secondary);
}

.paper-current {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sc-space-xs);
}

.paper-code {
  font-size: 13px;
  color: var(--sc-text-regular);
}

.page-alert {
  margin-bottom: var(--sc-space-md);
}

.success-body p,
.error-body p {
  margin: 0 0 var(--sc-space-xs);
  line-height: 1.6;
}

.success-actions,
.field-tags {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sc-space-xs);
}

.upload-workspace {
  max-width: 980px;
  margin: 0 auto;
}

.form-panel {
  padding: var(--sc-space-lg);
  border: 1px solid var(--sc-border);
  border-radius: var(--sc-radius-lg);
  background-color: var(--sc-bg-card);
}

.panel-heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--sc-space-md);
  margin-bottom: var(--sc-space-md);
}

.panel-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: var(--sc-text-primary);
}

.panel-hint {
  margin: 4px 0 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--sc-text-secondary);
}

.paper-form :deep(.el-form-item) {
  margin-bottom: var(--sc-space-md);
}

.paper-form :deep(.el-form-item__label) {
  font-size: 13px;
  font-weight: 500;
  color: var(--sc-text-regular);
}

.form-actions {
  display: flex;
  justify-content: center;
  gap: var(--sc-space-md);
  margin-top: var(--sc-space-xl);
  padding-top: var(--sc-space-lg);
  border-top: 1px solid var(--sc-border);
}

.submit-hint {
  margin: var(--sc-space-sm) 0 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--sc-text-secondary);
  text-align: center;
}

@media (max-width: 720px) {
  .paper-bar {
    align-items: flex-start;
    flex-direction: column;
  }

  .paper-select {
    width: 100%;
  }

  .form-panel {
    padding: var(--sc-space-md);
  }

  .form-actions {
    flex-direction: column;
  }
}
</style>
