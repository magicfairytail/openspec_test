<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import PageHeader from '@/components/PageHeader.vue'
import StatusTag from '@/components/StatusTag.vue'
import { collegeApi, type RectificationItem } from '@/api/college'
import {
  describeRectificationError,
  formatDateTime,
  formatFileSize,
  rectificationStatusLabel,
  rectificationStatusTagType,
  type UiErrorContext,
} from './collegeUi'

const statusFilter = ref('')
const page = ref(1)
const pageSize = ref(20)
const total = ref(0)
const items = ref<RectificationItem[]>([])
const loading = ref(false)
const loadError = ref('')

const responseVisible = ref(false)
const activeTask = ref<RectificationItem | null>(null)
const responseNote = ref('')
const selectedThesis = ref<File | null>(null)
const selectedAttachments = ref<File[]>([])
const responseError = ref<UiErrorContext | null>(null)
const submitting = ref(false)
const uploadProgress = ref(0)
const thesisInput = ref<HTMLInputElement | null>(null)
const attachmentInput = ref<HTMLInputElement | null>(null)

const viewVisible = ref(false)
const viewTask = ref<RectificationItem | null>(null)

const isRedo = computed(() => (activeTask.value?.submit_version ?? 0) > 0)
const responseTitle = computed(() => (isRedo.value ? '重新提交整改材料' : '提交整改材料'))
const responseSubmitText = computed(() => (isRedo.value ? '重新提交整改' : '提交整改'))

async function loadList(): Promise<boolean> {
  loading.value = true
  loadError.value = ''
  try {
    const response = await collegeApi.listRectifications(
      {
        status: statusFilter.value || undefined,
        page: page.value,
        page_size: pageSize.value,
      },
      { silentError: true },
    )
    items.value = response.items
    total.value = response.total
    page.value = response.page || page.value
    return true
  } catch {
    loadError.value = '整改任务加载失败，请检查网络后点击“刷新”重试。'
    return false
  } finally {
    loading.value = false
  }
}

function handleRefresh() {
  void loadList()
}

function handleFilterChange() {
  page.value = 1
  void loadList()
}

function handlePageChange(nextPage: number) {
  page.value = nextPage
  void loadList()
}

function handlePageSizeChange(nextSize: number) {
  pageSize.value = nextSize
  page.value = 1
  void loadList()
}

function openResponse(task: RectificationItem) {
  activeTask.value = task
  responseNote.value = task.response_note || ''
  selectedThesis.value = null
  selectedAttachments.value = []
  responseError.value = null
  uploadProgress.value = 0
  responseVisible.value = true
}

function openView(task: RectificationItem) {
  viewTask.value = task
  viewVisible.value = true
}

function chooseThesis() {
  if (submitting.value) return
  thesisInput.value?.click()
}

function chooseAttachments() {
  if (submitting.value) return
  attachmentInput.value?.click()
}

function handleThesisInputChange(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0] ?? null
  input.value = ''
  if (!file) return
  selectedThesis.value = file
  responseError.value = null
}

function sameFile(left: File, right: File): boolean {
  return (
    left.name === right.name &&
    left.size === right.size &&
    left.lastModified === right.lastModified
  )
}

function handleAttachmentInputChange(event: Event) {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files ?? [])
  input.value = ''
  if (!files.length) return
  for (const file of files) {
    if (!selectedAttachments.value.some((existing) => sameFile(existing, file))) {
      selectedAttachments.value.push(file)
    }
  }
  responseError.value = null
}

function removeThesis() {
  if (submitting.value) return
  selectedThesis.value = null
}

function removeAttachment(index: number) {
  if (submitting.value) return
  selectedAttachments.value.splice(index, 1)
}

async function handleResponseSubmit() {
  if (submitting.value || !activeTask.value) return
  responseError.value = null

  if (!selectedThesis.value) {
    responseError.value = {
      title: '无法提交整改：缺少新版整改论文',
      message: '请先上传新版整改论文 PDF（必传），再填写整改说明并提交整改。',
      fields: ['新版整改论文 PDF'],
    }
    ElMessage.warning('请先上传新版整改论文 PDF')
    return
  }

  submitting.value = true
  uploadProgress.value = 0
  try {
    const response = await collegeApi.respondRectification(
      activeTask.value.id,
      {
        responseNote: responseNote.value,
        rectificationThesis: selectedThesis.value,
        rectificationAttachments: selectedAttachments.value,
      },
      (percent) => {
        uploadProgress.value = Math.min(100, Math.max(0, Math.round(percent)))
      },
    )
    ElMessage.success(
      `整改材料提交成功，提交版本已更新为 v${response.submit_version}，等待教务处验收`,
    )
    responseVisible.value = false
    if (items.value.length === 1 && page.value > 1) page.value -= 1
    await loadList()
  } catch (error) {
    responseError.value = describeRectificationError(error)
  } finally {
    submitting.value = false
    uploadProgress.value = 0
  }
}

function handleResponseBeforeClose(done: () => void) {
  if (submitting.value) return
  done()
}

function handleResponseClosed() {
  activeTask.value = null
  responseNote.value = ''
  selectedThesis.value = null
  selectedAttachments.value = []
  responseError.value = null
  uploadProgress.value = 0
}

onMounted(() => {
  void loadList()
})
</script>

<template>
  <div class="college-rectifications-page">
    <PageHeader
      title="整改通知"
      subtitle="查看本院整改任务，按要求上传新版整改论文 PDF 与整改说明，提交教务处验收。"
    >
      <template #extra>
        <el-button :loading="loading" @click="handleRefresh">刷新</el-button>
      </template>
    </PageHeader>

    <div class="rect-toolbar">
      <el-radio-group v-model="statusFilter" @change="handleFilterChange">
        <el-radio-button value="">全部任务</el-radio-button>
        <el-radio-button value="pending">待提交整改</el-radio-button>
        <el-radio-button value="submitted">已提交待验收</el-radio-button>
        <el-radio-button value="closed">已验收关闭</el-radio-button>
      </el-radio-group>
    </div>

    <el-alert
      v-if="loadError"
      class="list-alert"
      type="error"
      show-icon
      :closable="false"
      :title="loadError"
    >
      <el-button type="primary" link @click="handleRefresh">立即重试</el-button>
    </el-alert>

    <el-table
      v-loading="loading"
      :data="items"
      class="sc-table sc-table--striped"
      row-key="id"
      stripe
      style="width: 100%"
    >
      <el-table-column label="论文题目" min-width="220">
        <template #default="{ row }">
          <div class="thesis-title-cell">
            <span class="thesis-title">{{ row.title || '（未填写题目）' }}</span>
            <span class="sub-text">{{ row.thesis_code }}</span>
          </div>
        </template>
      </el-table-column>

      <el-table-column label="学生信息" min-width="145">
        <template #default="{ row }">
          <div class="stack-cell">
            <span>{{ row.student_name || '—' }}</span>
            <span class="sub-text">{{ row.student_no || '—' }}</span>
          </div>
        </template>
      </el-table-column>

      <el-table-column label="专业与届别" min-width="160">
        <template #default="{ row }">
          <div class="stack-cell">
            <span>{{ row.major || '—' }}</span>
            <span class="sub-text">
              {{ row.graduation_year >= 1900 ? `${row.graduation_year} 届` : '—' }}
            </span>
          </div>
        </template>
      </el-table-column>

      <el-table-column label="论文状态" width="126">
        <template #default="{ row }">
          <StatusTag :status="row.thesis_status" />
        </template>
      </el-table-column>

      <el-table-column label="整改状态" width="136">
        <template #default="{ row }">
          <el-tag
            :type="rectificationStatusTagType(row.status)"
            effect="light"
            size="small"
          >
            {{ rectificationStatusLabel(row.status) }}
          </el-tag>
        </template>
      </el-table-column>

      <el-table-column label="提交版本" width="88" align="center">
        <template #default="{ row }">v{{ row.submit_version }}</template>
      </el-table-column>

      <el-table-column label="下发时间" width="152">
        <template #default="{ row }">
          <span class="time-cell">{{ formatDateTime(row.created_at) }}</span>
        </template>
      </el-table-column>

      <el-table-column label="操作" width="168" fixed="right">
        <template #default="{ row }">
          <div class="row-actions">
            <el-button
              v-if="row.status === 'pending' && row.thesis_status === 'RECTIFYING'"
              type="primary"
              link
              @click="openResponse(row)"
            >
              {{ row.submit_version > 0 ? '重新提交整改' : '提交整改' }}
            </el-button>
            <el-button type="primary" link @click="openView(row)">查看</el-button>
          </div>
        </template>
      </el-table-column>

      <template #empty>
        <div class="table-empty">
          <el-empty
            :description="loadError ? '数据加载失败，请点击刷新重试' : '暂无整改任务'"
            :image-size="72"
          />
        </div>
      </template>
    </el-table>

    <div v-if="total > 0" class="sc-pagination-bar">
      <el-pagination
        :current-page="page"
        :page-size="pageSize"
        :page-sizes="[10, 20, 50]"
        :total="total"
        background
        layout="total, sizes, prev, pager, next"
        @current-change="handlePageChange"
        @size-change="handlePageSizeChange"
      />
    </div>

    <el-dialog
      v-model="responseVisible"
      :title="responseTitle"
      width="min(760px, 96vw)"
      :close-on-click-modal="false"
      :before-close="handleResponseBeforeClose"
      destroy-on-close
      @closed="handleResponseClosed"
    >
      <div v-if="activeTask" class="response-form-body">
        <section class="task-info-card">
          <div class="task-info-head">
            <div>
              <h4 class="task-title">{{ activeTask.title || '（未填写题目）' }}</h4>
              <span class="task-code">{{ activeTask.thesis_code }}</span>
            </div>
            <div class="task-tags">
              <StatusTag :status="activeTask.thesis_status" />
              <el-tag :type="rectificationStatusTagType(activeTask.status)" size="small">
                {{ rectificationStatusLabel(activeTask.status) }}
              </el-tag>
            </div>
          </div>
          <div class="task-facts">
            <span>学生：{{ activeTask.student_name || '—' }}（{{ activeTask.student_no || '—' }}）</span>
            <span>专业：{{ activeTask.major || '—' }}</span>
            <span>
              届别：
              {{ activeTask.graduation_year >= 1900 ? `${activeTask.graduation_year} 届` : '—' }}
            </span>
            <span>
              当前提交版本：v{{ activeTask.submit_version }}（本次提交后递增为 v{{ activeTask.submit_version + 1 }}）
            </span>
          </div>
          <div class="issue-note">
            <span class="issue-note-label">整改要求</span>
            <p>{{ activeTask.issue_note || '—' }}</p>
          </div>
        </section>

        <el-alert
          type="warning"
          show-icon
          :closable="false"
          title="提交前请确认"
          description="必须上传新版整改论文 PDF（独立整改槽，不会使原盲审主文档失效）；整改佐证附件可选，可多份并存；整改说明不能为空。"
        />

        <el-alert
          v-if="responseError"
          type="error"
          show-icon
          :closable="false"
          :title="responseError.title"
        >
          <div class="error-body">
            <p>{{ responseError.message }}</p>
            <div v-if="responseError.fields.length" class="field-tags">
              <el-tag
                v-for="field in responseError.fields"
                :key="field"
                type="danger"
                effect="plain"
              >
                {{ field }}
              </el-tag>
            </div>
          </div>
        </el-alert>

        <el-form class="response-form" label-position="top" @submit.prevent>
          <el-form-item label="新版整改论文 PDF" required data-field="rectification_thesis">
            <div class="upload-box">
              <div v-if="selectedThesis" class="selected-file-row">
                <div class="selected-file-info">
                  <span class="file-name">{{ selectedThesis.name }}</span>
                  <span class="file-meta">{{ formatFileSize(selectedThesis.size) }} · 待提交</span>
                </div>
                <div class="file-actions">
                  <el-button type="primary" link :disabled="submitting" @click="chooseThesis">
                    更换
                  </el-button>
                  <el-button type="danger" link :disabled="submitting" @click="removeThesis">
                    移除
                  </el-button>
                </div>
              </div>
              <div v-else class="empty-upload">
                <el-button type="primary" plain :disabled="submitting" @click="chooseThesis">
                  选择整改论文 PDF
                </el-button>
                <span class="upload-hint">必传 · 仅支持 .pdf</span>
              </div>
            </div>
            <input
              ref="thesisInput"
              class="native-file-input"
              type="file"
              accept=".pdf,application/pdf"
              tabindex="-1"
              aria-hidden="true"
              @change="handleThesisInputChange"
            />
          </el-form-item>

          <el-form-item label="整改佐证附件（可选，可多份）" data-field="rectification_attachments">
            <div class="upload-box">
              <div v-if="selectedAttachments.length" class="attachments-selected">
                <div
                  v-for="(file, index) in selectedAttachments"
                  :key="`${file.name}-${file.size}-${file.lastModified}`"
                  class="selected-file-row"
                >
                  <div class="selected-file-info">
                    <span class="file-name">{{ file.name }}</span>
                    <span class="file-meta">{{ formatFileSize(file.size) }} · 待提交</span>
                  </div>
                  <el-button
                    type="danger"
                    link
                    :disabled="submitting"
                    @click="removeAttachment(index)"
                  >
                    移除
                  </el-button>
                </div>
                <div class="attachment-add-row">
                  <el-button
                    type="primary"
                    plain
                    size="small"
                    :disabled="submitting"
                    @click="chooseAttachments"
                  >
                    继续添加附件
                  </el-button>
                  <span class="upload-hint">支持 PDF / DOC / DOCX / ZIP，可多选</span>
                </div>
              </div>
              <div v-else class="empty-upload">
                <el-button type="primary" plain :disabled="submitting" @click="chooseAttachments">
                  选择佐证附件
                </el-button>
                <span class="upload-hint">可选 · 支持 PDF / DOC / DOCX / ZIP，可多选</span>
              </div>
            </div>
            <input
              ref="attachmentInput"
              class="native-file-input"
              type="file"
              accept=".pdf,.doc,.docx,.zip"
              multiple
              tabindex="-1"
              aria-hidden="true"
              @change="handleAttachmentInputChange"
            />
          </el-form-item>

          <el-form-item label="整改说明" required data-field="response_note">
            <el-input
              v-model="responseNote"
              type="textarea"
              :rows="4"
              :disabled="submitting"
              resize="vertical"
              placeholder="请说明针对整改要求的具体修改内容（不能为空）"
            />
          </el-form-item>
        </el-form>

        <div v-if="submitting" class="upload-progress" aria-live="polite">
          <span>正在提交整改材料，请稍候…</span>
          <el-progress :percentage="uploadProgress" :stroke-width="8" />
        </div>
      </div>

      <template #footer>
        <div class="dialog-footer">
          <el-button :disabled="submitting" @click="responseVisible = false">取消</el-button>
          <el-button
            v-if="activeTask"
            type="primary"
            :loading="submitting"
            @click="handleResponseSubmit"
          >
            {{ responseSubmitText }}
          </el-button>
        </div>
      </template>
    </el-dialog>

    <el-dialog v-model="viewVisible" title="整改任务详情" width="min(720px, 96vw)">
      <div v-if="viewTask" class="view-body">
        <el-descriptions :column="2" border size="small">
          <el-descriptions-item label="论文题目" :span="2">
            {{ viewTask.title || '—' }}
          </el-descriptions-item>
          <el-descriptions-item label="论文编号">{{ viewTask.thesis_code }}</el-descriptions-item>
          <el-descriptions-item label="论文状态">
            <StatusTag :status="viewTask.thesis_status" />
          </el-descriptions-item>
          <el-descriptions-item label="学生姓名">
            {{ viewTask.student_name || '—' }}
          </el-descriptions-item>
          <el-descriptions-item label="学号">{{ viewTask.student_no || '—' }}</el-descriptions-item>
          <el-descriptions-item label="专业">{{ viewTask.major || '—' }}</el-descriptions-item>
          <el-descriptions-item label="毕业届别">
            {{ viewTask.graduation_year >= 1900 ? `${viewTask.graduation_year} 届` : '—' }}
          </el-descriptions-item>
          <el-descriptions-item label="整改状态">
            <el-tag :type="rectificationStatusTagType(viewTask.status)" size="small">
              {{ rectificationStatusLabel(viewTask.status) }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="提交版本">v{{ viewTask.submit_version }}</el-descriptions-item>
          <el-descriptions-item label="下发时间">
            {{ formatDateTime(viewTask.created_at) }}
          </el-descriptions-item>
          <el-descriptions-item label="提交时间">
            {{ formatDateTime(viewTask.submitted_at) }}
          </el-descriptions-item>
          <el-descriptions-item label="整改要求" :span="2">
            <span class="pre-wrap">{{ viewTask.issue_note || '—' }}</span>
          </el-descriptions-item>
          <el-descriptions-item label="整改说明" :span="2">
            <span class="pre-wrap">{{ viewTask.response_note || '—' }}</span>
          </el-descriptions-item>
          <el-descriptions-item v-if="viewTask.verify_comment" label="验收意见" :span="2">
            <span class="pre-wrap">{{ viewTask.verify_comment }}</span>
          </el-descriptions-item>
        </el-descriptions>
      </div>
      <template #footer>
        <el-button @click="viewVisible = false">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.college-rectifications-page {
  width: 100%;
}

.rect-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--sc-space-sm);
  margin-bottom: var(--sc-space-md);
}

.list-alert {
  margin-bottom: var(--sc-space-md);
}

.thesis-title-cell,
.stack-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
  min-width: 0;
}

.thesis-title {
  font-size: 14px;
  font-weight: 500;
  line-height: 1.5;
  color: var(--sc-text-primary);
  word-break: break-word;
}

.sub-text {
  font-size: 12px;
  line-height: 1.5;
  color: var(--sc-text-secondary);
}

.time-cell {
  font-size: 12px;
  color: var(--sc-text-regular);
}

.row-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 2px 8px;
}

.row-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.table-empty {
  padding: var(--sc-space-lg) 0;
}

.response-form-body {
  display: flex;
  flex-direction: column;
  gap: var(--sc-space-md);
}

.task-info-card {
  padding: var(--sc-space-md);
  border: 1px solid var(--sc-border);
  border-radius: var(--sc-radius-lg);
  background-color: var(--sc-bg-stripe);
}

.task-info-head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--sc-space-sm);
}

.task-title {
  margin: 0 0 2px;
  font-size: 15px;
  font-weight: 600;
  line-height: 1.5;
  color: var(--sc-text-primary);
}

.task-code {
  font-size: 12px;
  color: var(--sc-text-secondary);
}

.task-tags {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sc-space-xs);
}

.task-facts {
  display: flex;
  flex-wrap: wrap;
  gap: 6px var(--sc-space-md);
  margin-top: var(--sc-space-sm);
  font-size: 12px;
  color: var(--sc-text-regular);
}

.issue-note {
  margin-top: var(--sc-space-sm);
  padding: var(--sc-space-sm);
  border-left: 3px solid var(--sc-warning);
  border-radius: var(--sc-radius-md);
  background-color: var(--sc-warning-soft);
}

.issue-note-label {
  display: block;
  margin-bottom: 4px;
  font-size: 12px;
  font-weight: 600;
  color: var(--sc-warning);
}

.issue-note p {
  margin: 0;
  font-size: 13px;
  line-height: 1.7;
  color: var(--sc-text-primary);
  white-space: pre-wrap;
  word-break: break-word;
}

.response-form :deep(.el-form-item) {
  margin-bottom: 0;
}

.response-form :deep(.el-form-item__label) {
  font-size: 13px;
  font-weight: 500;
  color: var(--sc-text-regular);
}

.upload-box {
  width: 100%;
  padding: var(--sc-space-sm);
  border: 1px dashed var(--sc-border-strong);
  border-radius: var(--sc-radius-md);
  background-color: var(--sc-bg-stripe);
}

.empty-upload {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  padding: var(--sc-space-xs);
}

.upload-hint {
  font-size: 12px;
  line-height: 1.5;
  color: var(--sc-text-secondary);
}

.attachments-selected {
  display: flex;
  flex-direction: column;
  gap: var(--sc-space-xs);
}

.selected-file-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sc-space-sm);
  padding: var(--sc-space-xs) var(--sc-space-sm);
  border: 1px solid var(--sc-border);
  border-radius: var(--sc-radius-md);
  background-color: var(--sc-bg-card);
}

.selected-file-info {
  min-width: 0;
}

.file-name {
  display: block;
  font-size: 13px;
  font-weight: 500;
  color: var(--sc-text-primary);
  word-break: break-all;
}

.file-meta {
  display: block;
  margin-top: 2px;
  font-size: 12px;
  color: var(--sc-text-secondary);
}

.file-actions {
  display: flex;
  flex-shrink: 0;
  align-items: center;
  gap: var(--sc-space-xs);
}

.attachment-add-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sc-space-xs);
  padding-top: 2px;
}

.native-file-input {
  display: none;
}

.upload-progress {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: var(--sc-space-sm) var(--sc-space-md);
  border: 1px solid var(--sc-primary-border);
  border-radius: var(--sc-radius-lg);
  background-color: var(--sc-primary-soft);
  font-size: 12px;
  color: var(--sc-text-regular);
}

.error-body p {
  margin: 0 0 var(--sc-space-xs);
  line-height: 1.6;
}

.field-tags {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sc-space-xs);
}

.dialog-footer {
  display: flex;
  justify-content: flex-end;
  gap: var(--sc-space-xs);
}

.pre-wrap {
  white-space: pre-wrap;
  word-break: break-word;
  line-height: 1.7;
}
</style>
