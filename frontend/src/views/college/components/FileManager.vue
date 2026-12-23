<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { collegeApi, type ThesisFileItem } from '@/api/college'
import { fileRoleLabel, formatDateTime, formatFileSize } from '../collegeUi'

type UploadRole = 'main_thesis' | 'plagiarism_report' | 'attachment'

const props = defineProps<{
  thesisId: number | null
  files: ThesisFileItem[]
  editable: boolean
  ensureThesisId?: () => Promise<number | null>
}>()

const emit = defineEmits<{
  (event: 'changed', thesisId: number): void
  (event: 'main-uploaded', thesisId: number): void
  (event: 'busy-change', busy: boolean): void
}>()

const mainInput = ref<HTMLInputElement | null>(null)
const reportInput = ref<HTMLInputElement | null>(null)
const attachmentInput = ref<HTMLInputElement | null>(null)

const uploadingRole = ref<UploadRole | null>(null)
const uploadingLabel = ref('')
const uploadPercent = ref(0)
const uploadError = ref('')

const isUploading = computed(() => uploadingRole.value !== null)

watch(isUploading, (busy) => {
  emit('busy-change', busy)
})

function filesForRole(role: string): ThesisFileItem[] {
  return props.files
    .filter((file) => file.file_role === role)
    .slice()
    .sort((left, right) => right.version - left.version || right.id - left.id)
}

const mainFiles = computed(() => filesForRole('main_thesis'))
const reportFiles = computed(() => filesForRole('plagiarism_report'))
const currentMain = computed(() => mainFiles.value.find((file) => file.is_current) ?? null)
const currentReport = computed(() => reportFiles.value.find((file) => file.is_current) ?? null)
const mainHistory = computed(() => mainFiles.value.filter((file) => !file.is_current))
const reportHistory = computed(() => reportFiles.value.filter((file) => !file.is_current))
const currentAttachments = computed(() =>
  filesForRole('attachment').filter((file) => file.is_current),
)

function openPicker(role: UploadRole) {
  if (!props.editable || isUploading.value) return
  if (role === 'main_thesis') mainInput.value?.click()
  else if (role === 'plagiarism_report') reportInput.value?.click()
  else attachmentInput.value?.click()
}

function handleInputChange(event: Event, role: UploadRole) {
  const input = event.target as HTMLInputElement
  const selected = Array.from(input.files ?? [])
  input.value = ''
  if (!selected.length) return
  void uploadFiles(role, selected)
}

async function uploadFiles(role: UploadRole, selected: File[]) {
  if (!props.editable || isUploading.value || !selected.length) return
  uploadError.value = ''

  let targetId = props.thesisId
  if (targetId === null) {
    if (!props.ensureThesisId) {
      uploadError.value = '请先保存论文草稿，再上传材料。'
      return
    }
    try {
      targetId = await props.ensureThesisId()
    } catch {
      targetId = null
    }
    if (targetId === null) {
      uploadError.value = '保存草稿未成功，暂时无法上传材料，请根据页面提示修正后重试。'
      return
    }
  }

  uploadingRole.value = role
  uploadPercent.value = 0
  const succeeded: string[] = []
  const failed: string[] = []

  try {
    for (let index = 0; index < selected.length; index += 1) {
      const file = selected[index]
      uploadingLabel.value =
        selected.length > 1
          ? `正在上传（${index + 1}/${selected.length}）：${file.name}`
          : `正在上传：${file.name}`
      uploadPercent.value = Math.round((index / selected.length) * 100)
      try {
        await collegeApi.uploadThesisFile(targetId, role, file, (percent) => {
          uploadPercent.value = Math.min(
            100,
            Math.round(((index + percent / 100) / selected.length) * 100),
          )
        })
        succeeded.push(file.name)
      } catch {
        failed.push(file.name)
      }
    }

    uploadPercent.value = 100
    if (succeeded.length > 0) {
      if (role === 'attachment') {
        ElMessage.success(
          succeeded.length > 1
            ? `已上传 ${succeeded.length} 份补充附件`
            : `补充附件「${succeeded[0]}」上传成功`,
        )
      } else {
        ElMessage.success(`${fileRoleLabel(role)}「${succeeded[succeeded.length - 1]}」上传成功`)
      }
      if (role === 'main_thesis') {
        emit('main-uploaded', targetId)
      }
      emit('changed', targetId)
    }

    if (failed.length > 0) {
      uploadError.value = `以下文件未上传成功：${failed.join('、')}。请根据页面提示检查文件格式或安全校验要求后重试。`
    }
  } finally {
    uploadingRole.value = null
    uploadingLabel.value = ''
    uploadPercent.value = 0
  }
}

async function handleDeleteAttachment(file: ThesisFileItem) {
  if (!props.editable || props.thesisId === null || isUploading.value) return
  try {
    await ElMessageBox.confirm(
      `确认删除附件「${file.original_name}」？删除后该附件不再作为当前附件展示，原件与记录将保留审计。`,
      '删除误传附件',
      {
        type: 'warning',
        confirmButtonText: '确认删除',
        cancelButtonText: '取消',
      },
    )
  } catch {
    return
  }

  try {
    await collegeApi.deleteThesisFile(props.thesisId, file.id)
    ElMessage.success('附件删除成功')
    emit('changed', props.thesisId)
  } catch {
    // 统一 HTTP 拦截器已展示服务端错误信息
  }
}
</script>

<template>
  <section class="file-manager" aria-label="论文材料">
    <div class="section-heading">
      <div>
        <h3 class="section-title">论文材料</h3>
        <p class="section-hint">
          盲审主文档与查重报告均为必传 PDF；同一槽位重新上传会生成新版本并保留历史原件。
        </p>
      </div>
      <span class="required-tip">* 为提交校审必传</span>
    </div>

    <el-alert
      v-if="uploadError"
      class="upload-alert"
      type="error"
      show-icon
      :closable="true"
      :title="uploadError"
      @close="uploadError = ''"
    />

    <div v-if="isUploading" class="upload-progress" aria-live="polite">
      <div class="progress-label">{{ uploadingLabel }}</div>
      <el-progress :percentage="uploadPercent" :stroke-width="8" />
    </div>

    <div class="slot-grid">
      <article class="slot-card" data-role="main_thesis">
        <header class="slot-head">
          <div class="slot-heading">
            <h4 class="slot-title">
              盲审主文档 <span class="required-mark">*</span>
            </h4>
            <span class="slot-tag">PDF · 单槽多版本</span>
          </div>
          <el-button
            v-if="editable"
            type="primary"
            link
            :disabled="isUploading"
            @click="openPicker('main_thesis')"
          >
            {{ currentMain ? '上传新版本' : '上传主文档' }}
          </el-button>
        </header>

        <div v-if="currentMain" class="current-file">
          <div class="file-name-row">
            <span class="file-name">{{ currentMain.original_name }}</span>
            <el-tag size="small" type="primary" effect="light">v{{ currentMain.version }}</el-tag>
            <el-tag size="small" type="success" effect="plain">当前生效</el-tag>
          </div>
          <div class="file-meta">
            {{ formatFileSize(currentMain.file_size) }} · 上传于
            {{ formatDateTime(currentMain.created_at) }}
          </div>
        </div>
        <div v-else class="empty-slot">尚未上传盲审主文档（仅支持 PDF）</div>

        <div v-if="mainHistory.length" class="version-history">
          <div class="history-title">历史版本</div>
          <div v-for="file in mainHistory" :key="file.id" class="history-row">
            <span class="history-name">v{{ file.version }} · {{ file.original_name }}</span>
            <span class="history-meta">
              {{ formatFileSize(file.file_size) }} · {{ formatDateTime(file.created_at) }}
            </span>
          </div>
        </div>

        <input
          ref="mainInput"
          class="native-file-input"
          type="file"
          accept=".pdf,application/pdf"
          tabindex="-1"
          aria-hidden="true"
          @change="handleInputChange($event, 'main_thesis')"
        />
      </article>

      <article class="slot-card" data-role="plagiarism_report">
        <header class="slot-head">
          <div class="slot-heading">
            <h4 class="slot-title">
              查重报告 <span class="required-mark">*</span>
            </h4>
            <span class="slot-tag">PDF · 单槽多版本</span>
          </div>
          <el-button
            v-if="editable"
            type="primary"
            link
            :disabled="isUploading"
            @click="openPicker('plagiarism_report')"
          >
            {{ currentReport ? '上传新版本' : '上传查重报告' }}
          </el-button>
        </header>

        <div v-if="currentReport" class="current-file">
          <div class="file-name-row">
            <span class="file-name">{{ currentReport.original_name }}</span>
            <el-tag size="small" type="primary" effect="light">v{{ currentReport.version }}</el-tag>
            <el-tag size="small" type="success" effect="plain">当前生效</el-tag>
          </div>
          <div class="file-meta">
            {{ formatFileSize(currentReport.file_size) }} · 上传于
            {{ formatDateTime(currentReport.created_at) }}
          </div>
        </div>
        <div v-else class="empty-slot">尚未上传查重报告（仅支持 PDF）</div>

        <div v-if="reportHistory.length" class="version-history">
          <div class="history-title">历史版本</div>
          <div v-for="file in reportHistory" :key="file.id" class="history-row">
            <span class="history-name">v{{ file.version }} · {{ file.original_name }}</span>
            <span class="history-meta">
              {{ formatFileSize(file.file_size) }} · {{ formatDateTime(file.created_at) }}
            </span>
          </div>
        </div>

        <input
          ref="reportInput"
          class="native-file-input"
          type="file"
          accept=".pdf,application/pdf"
          tabindex="-1"
          aria-hidden="true"
          @change="handleInputChange($event, 'plagiarism_report')"
        />
      </article>
    </div>

    <article class="attachments-card">
      <header class="slot-head">
        <div class="slot-heading">
          <h4 class="slot-title">补充附件</h4>
          <span class="slot-tag">可选 · 多份并存</span>
        </div>
        <el-button
          v-if="editable"
          type="primary"
          plain
          size="small"
          :disabled="isUploading"
          @click="openPicker('attachment')"
        >
          上传附件
        </el-button>
      </header>
      <p class="attachment-hint">
        支持 PDF、DOC、DOCX、ZIP，可一次选择多份；误传的补充附件可在当前状态下单独删除。
      </p>

      <div v-if="!currentAttachments.length" class="empty-slot">
        暂无补充附件，可按需上传多份佐证材料。
      </div>
      <ul v-else class="attachment-list">
        <li v-for="file in currentAttachments" :key="file.id" class="attachment-item">
          <div class="attachment-info">
            <span class="file-name">{{ file.original_name }}</span>
            <span class="file-meta">
              {{ fileRoleLabel(file.file_role) }} · {{ formatFileSize(file.file_size) }} · 上传于
              {{ formatDateTime(file.created_at) }}
            </span>
          </div>
          <el-button
            v-if="editable"
            type="danger"
            link
            :disabled="isUploading"
            @click="handleDeleteAttachment(file)"
          >
            删除
          </el-button>
        </li>
      </ul>

      <input
        ref="attachmentInput"
        class="native-file-input"
        type="file"
        accept=".pdf,.doc,.docx,.zip"
        multiple
        tabindex="-1"
        aria-hidden="true"
        @change="handleInputChange($event, 'attachment')"
      />
    </article>
  </section>
</template>

<style scoped>
.file-manager {
  margin-top: var(--sc-space-xl);
}

.section-heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--sc-space-md);
  margin-bottom: var(--sc-space-sm);
}

.section-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: var(--sc-text-primary);
}

.section-hint,
.attachment-hint {
  margin: 4px 0 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--sc-text-secondary);
}

.required-tip {
  flex-shrink: 0;
  font-size: 12px;
  color: var(--sc-danger);
}

.upload-alert,
.upload-progress {
  margin-bottom: var(--sc-space-sm);
}

.upload-progress {
  padding: var(--sc-space-sm) var(--sc-space-md);
  border: 1px solid var(--sc-primary-border);
  border-radius: var(--sc-radius-lg);
  background-color: var(--sc-primary-soft);
}

.progress-label {
  margin-bottom: 6px;
  font-size: 13px;
  color: var(--sc-text-regular);
  word-break: break-all;
}

.slot-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--sc-space-md);
  margin-bottom: var(--sc-space-md);
}

.slot-card,
.attachments-card {
  padding: var(--sc-space-md);
  border: 1px solid var(--sc-border);
  border-radius: var(--sc-radius-lg);
  background-color: var(--sc-bg-card);
}

.attachments-card {
  background-color: var(--sc-bg-stripe);
}

.slot-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sc-space-sm);
  margin-bottom: var(--sc-space-sm);
}

.slot-heading {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sc-space-xs);
}

.slot-title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--sc-text-primary);
}

.required-mark {
  color: var(--sc-danger);
}

.slot-tag {
  padding: 2px 8px;
  border-radius: 999px;
  background-color: var(--sc-bg-subtle);
  color: var(--sc-text-secondary);
  font-size: 12px;
}

.current-file {
  padding: var(--sc-space-sm);
  border: 1px solid var(--sc-primary-border);
  border-radius: var(--sc-radius-md);
  background-color: var(--sc-primary-soft);
}

.file-name-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.file-name {
  font-size: 13px;
  font-weight: 500;
  color: var(--sc-text-primary);
  word-break: break-all;
}

.file-meta {
  display: block;
  margin-top: 4px;
  font-size: 12px;
  line-height: 1.5;
  color: var(--sc-text-secondary);
}

.empty-slot {
  padding: var(--sc-space-md);
  border: 1px dashed var(--sc-border-strong);
  border-radius: var(--sc-radius-md);
  background-color: var(--sc-bg-stripe);
  color: var(--sc-text-secondary);
  font-size: 13px;
  text-align: center;
}

.version-history {
  margin-top: var(--sc-space-sm);
  padding-top: var(--sc-space-xs);
  border-top: 1px dashed var(--sc-border);
}

.history-title {
  margin-bottom: 4px;
  font-size: 12px;
  font-weight: 600;
  color: var(--sc-text-regular);
}

.history-row {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 4px var(--sc-space-sm);
  padding: 3px 0;
  font-size: 12px;
  color: var(--sc-text-secondary);
}

.history-name {
  color: var(--sc-text-regular);
  word-break: break-all;
}

.attachment-hint {
  margin-bottom: var(--sc-space-sm);
}

.attachment-list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: var(--sc-space-xs);
}

.attachment-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sc-space-sm);
  padding: var(--sc-space-xs) var(--sc-space-sm);
  border: 1px solid var(--sc-border);
  border-radius: var(--sc-radius-md);
  background-color: var(--sc-bg-card);
}

.attachment-info {
  min-width: 0;
}

.native-file-input {
  display: none;
}

@media (max-width: 820px) {
  .slot-grid {
    grid-template-columns: 1fr;
  }

  .section-heading {
    flex-direction: column;
  }
}
</style>
