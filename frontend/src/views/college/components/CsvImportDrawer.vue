<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { collegeApi, type CsvImportResponse } from '@/api/college'
import { errorMessageText, formatFileSize } from '../collegeUi'

const props = defineProps<{
  modelValue: boolean
}>()

const emit = defineEmits<{
  (event: 'update:modelValue', value: boolean): void
  (event: 'imported', result: CsvImportResponse): void
}>()

const router = useRouter()
const fileInput = ref<HTMLInputElement | null>(null)
const selectedFile = ref<File | null>(null)
const importing = ref(false)
const progress = ref(0)
const importResult = ref<CsvImportResponse | null>(null)
const importError = ref('')

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

const requiredColumns = [
  { field: 'graduation_year', label: '毕业届别' },
  { field: 'discipline_category', label: '学科门类' },
  { field: 'major', label: '专业' },
  { field: 'class_name', label: '班级' },
  { field: 'student_name', label: '学生姓名' },
  { field: 'student_no', label: '学号' },
  { field: 'supervisor', label: '指导教师' },
  { field: 'title', label: '题目' },
]

watch(
  () => props.modelValue,
  (open) => {
    if (!open && !importing.value) {
      selectedFile.value = null
      importResult.value = null
      importError.value = ''
      progress.value = 0
    }
  },
)

function chooseFile() {
  if (importing.value) return
  fileInput.value?.click()
}

function handleFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0] ?? null
  input.value = ''
  if (!file) return
  selectedFile.value = file
  importResult.value = null
  importError.value = ''
}

function clearSelectedFile() {
  if (importing.value) return
  selectedFile.value = null
  importResult.value = null
  importError.value = ''
}

async function handleImport() {
  if (importing.value) return
  if (!selectedFile.value) {
    importError.value = '请先选择 UTF-8 编码的 CSV 文件。'
    return
  }

  importing.value = true
  progress.value = 0
  importResult.value = null
  importError.value = ''
  const importingFile = selectedFile.value

  try {
    const result = await collegeApi.importCsv(importingFile, (percent) => {
      progress.value = Math.min(100, Math.max(0, Math.round(percent)))
    })
    progress.value = 100
    importResult.value = result
    selectedFile.value = null
    if (result.failed_rows.length > 0) {
      ElMessage.warning(
        `导入完成：成功 ${result.imported_count} 条，未导入 ${result.failed_rows.length} 条`,
      )
    } else {
      ElMessage.success(`导入成功，共创建 ${result.imported_count} 篇草稿`)
    }
    emit('imported', result)
  } catch (error) {
    importError.value = errorMessageText(
      error,
      '导入失败，请检查文件是否为 UTF-8 编码且包含 8 个必填列后重试。',
    )
  } finally {
    importing.value = false
    progress.value = 0
  }
}

function downloadTemplate() {
  const header = requiredColumns.map((item) => item.field).join(',')
  const blob = new Blob([`\uFEFF${header}\r\n`], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = 'YYY-20-CSV-8列导入模板.csv'
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  ElMessage.success('CSV 模板已开始下载')
}

function goResults() {
  visible.value = false
  void router.push('/college/results')
}
</script>

<template>
  <el-drawer
    v-model="visible"
    title="CSV 批量导入"
    size="min(560px, 96vw)"
    :close-on-click-modal="!importing"
    :close-on-press-escape="!importing"
    :show-close="!importing"
  >
    <div class="csv-drawer">
      <el-alert
        type="info"
        :closable="false"
        show-icon
        title="CSV 导入仅创建草稿（DRAFT）"
        description="导入只保证 8 个必填列；院系、论文简介、查重率、盲审匿名合规确认，以及盲审主文档与查重报告 PDF 仍需逐篇补齐后才能提交校审。"
      />

      <section class="drawer-section">
        <div class="section-line">
          <h4>必需列（8 列）</h4>
          <el-button type="primary" link @click="downloadTemplate">下载 8 列模板</el-button>
        </div>
        <ul class="column-list">
          <li v-for="column in requiredColumns" :key="column.field">
            <code>{{ column.field }}</code>
            <span>{{ column.label }}</span>
          </li>
        </ul>
        <p class="optional-note">
          可选列：<code>thesis_type</code>（默认“毕业论文”）、<code>department</code>、<code>abstract</code>、<code>plagiarism_rate</code>。文件须为 UTF-8（可带 BOM）编码的 <code>.csv</code>。
        </p>
      </section>

      <section class="drawer-section">
        <h4>选择 CSV 文件</h4>
        <div class="file-picker-card">
          <div v-if="selectedFile" class="selected-file">
            <div class="selected-file-info">
              <span class="selected-file-name">{{ selectedFile.name }}</span>
              <span class="selected-file-meta">{{ formatFileSize(selectedFile.size) }}</span>
            </div>
            <el-button type="primary" link :disabled="importing" @click="chooseFile">
              重新选择
            </el-button>
            <el-button type="danger" link :disabled="importing" @click="clearSelectedFile">
              移除
            </el-button>
          </div>
          <div v-else class="empty-picker">
            <el-button type="primary" plain :disabled="importing" @click="chooseFile">
              选择 CSV 文件
            </el-button>
            <span class="picker-hint">仅支持 .csv 文件</span>
          </div>
          <input
            ref="fileInput"
            class="native-file-input"
            type="file"
            accept=".csv,text/csv"
            tabindex="-1"
            aria-hidden="true"
            @change="handleFileChange"
          />
        </div>

        <div v-if="importing" class="import-progress" aria-live="polite">
          <span>正在导入，请稍候…</span>
          <el-progress :percentage="progress" :stroke-width="8" />
        </div>

        <el-alert
          v-if="importError"
          class="import-alert"
          type="error"
          show-icon
          :closable="true"
          :title="importError"
          @close="importError = ''"
        />

        <div class="import-actions">
          <el-button
            type="primary"
            :loading="importing"
            :disabled="!selectedFile || importing"
            @click="handleImport"
          >
            开始导入
          </el-button>
        </div>
      </section>

      <section v-if="importResult" class="drawer-section result-section" aria-live="polite">
        <el-alert
          :type="importResult.failed_rows.length > 0 ? 'warning' : 'success'"
          :closable="false"
          show-icon
          :title="`导入完成：成功创建 ${importResult.imported_count} 篇草稿，未导入 ${importResult.failed_rows.length} 行`"
        />

        <template v-if="importResult.failed_rows.length > 0">
          <h4 class="failed-title">未导入行明细</h4>
          <el-table :data="importResult.failed_rows" class="sc-table" size="small" border>
            <el-table-column prop="row_no" label="CSV 行号" width="96" align="center" />
            <el-table-column prop="reason" label="原因" min-width="220" />
          </el-table>
        </template>

        <div v-if="importResult.imported_count > 0" class="result-actions">
          <span class="result-tip">已导入的草稿可在上传页的“继续编辑已有论文”中逐篇补齐材料。</span>
          <el-button type="primary" @click="goResults">前往查询结果</el-button>
        </div>
      </section>
    </div>
  </el-drawer>
</template>

<style scoped>
.csv-drawer {
  display: flex;
  flex-direction: column;
  gap: var(--sc-space-lg);
}

.drawer-section {
  padding: var(--sc-space-md);
  border: 1px solid var(--sc-border);
  border-radius: var(--sc-radius-lg);
  background-color: var(--sc-bg-card);
}

.drawer-section h4 {
  margin: 0 0 var(--sc-space-xs);
  font-size: 14px;
  font-weight: 600;
  color: var(--sc-text-primary);
}

.section-line {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sc-space-sm);
  margin-bottom: var(--sc-space-xs);
}

.section-line h4 {
  margin: 0;
}

.column-list {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px var(--sc-space-sm);
  margin: var(--sc-space-xs) 0 var(--sc-space-sm);
  padding: 0;
  list-style: none;
}

.column-list li {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--sc-text-regular);
}

code {
  padding: 1px 5px;
  border-radius: var(--sc-radius-sm);
  background-color: var(--sc-bg-subtle);
  color: var(--sc-primary-active);
  font-size: 12px;
}

.optional-note {
  margin: 0;
  font-size: 12px;
  line-height: 1.7;
  color: var(--sc-text-secondary);
}

.file-picker-card {
  padding: var(--sc-space-sm);
  border: 1px dashed var(--sc-border-strong);
  border-radius: var(--sc-radius-md);
  background-color: var(--sc-bg-stripe);
}

.empty-picker {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--sc-space-xs);
  padding: var(--sc-space-sm);
}

.picker-hint {
  font-size: 12px;
  color: var(--sc-text-secondary);
}

.selected-file {
  display: flex;
  align-items: center;
  gap: var(--sc-space-xs);
}

.selected-file-info {
  flex: 1;
  min-width: 0;
}

.selected-file-name {
  display: block;
  font-size: 13px;
  font-weight: 500;
  color: var(--sc-text-primary);
  word-break: break-all;
}

.selected-file-meta {
  display: block;
  margin-top: 2px;
  font-size: 12px;
  color: var(--sc-text-secondary);
}

.native-file-input {
  display: none;
}

.import-progress {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: var(--sc-space-sm);
  font-size: 12px;
  color: var(--sc-text-regular);
}

.import-alert {
  margin-top: var(--sc-space-sm);
}

.import-actions {
  display: flex;
  justify-content: flex-end;
  margin-top: var(--sc-space-md);
}

.failed-title {
  margin-top: var(--sc-space-md) !important;
}

.result-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sc-space-sm);
  margin-top: var(--sc-space-md);
}

.result-tip {
  font-size: 12px;
  line-height: 1.6;
  color: var(--sc-text-secondary);
}

@media (max-width: 520px) {
  .column-list {
    grid-template-columns: 1fr;
  }
}
</style>
