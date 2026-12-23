<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import PageHeader from '@/components/PageHeader.vue'
import {
  expertApi,
  saveBlob,
  type ExpertAssignmentDetail,
  type ReviewSubmissionPayload,
} from '@/api/expert'

const route = useRoute()
const router = useRouter()
const assignmentId = Number(route.params.id)
const loading = ref(true)
const saving = ref(false)
const submitting = ref(false)
const downloading = ref(false)
const detail = ref<ExpertAssignmentDetail | null>(null)
const previewUrl = ref('')
const previewError = ref('')
const vetoPolitical = ref(false)
const vetoAcademic = ref(false)
const vetoReason = ref('')
const comment = ref('')
const scores = reactive<Record<number, number>>({})
const remarks = reactive<Record<number, string>>({})
const touched = reactive<Record<number, boolean>>({})

const vetoTriggered = computed(() => vetoPolitical.value || vetoAcademic.value)
const canReview = computed(() => detail.value?.assignment.status !== 'submitted')
const commentLength = computed(() => comment.value.trim().length)
const filledCount = computed(() => {
  if (!detail.value) return 0
  return detail.value.rubric.items.filter(
    (item) => touched[item.rubric_item_id] || scores[item.rubric_item_id] !== 0 || remarks[item.rubric_item_id],
  ).length
})
const scoreTotal = computed(() => {
  if (!detail.value) return 0
  return detail.value.rubric.items.reduce((sum, item) => sum + Number(scores[item.rubric_item_id] || 0), 0)
})

function formatTime(value: string | null | undefined): string {
  if (!value) return '-'
  return value.replace('T', ' ').slice(0, 16)
}

function statusLabel(status: string | undefined): string {
  if (status === 'submitted') return '已提交'
  if (status === 'draft') return '草稿中'
  return '待评审'
}

function markTouched(itemId: number): void {
  touched[itemId] = true
}

function loadRecordState(): void {
  if (!detail.value) return
  const { rubric, record } = detail.value
  vetoPolitical.value = record.veto_political
  vetoAcademic.value = record.veto_academic
  vetoReason.value = record.veto_reason || ''
  comment.value = record.comment || ''
  for (const item of rubric.items) {
    const id = item.rubric_item_id
    scores[id] = 0
    remarks[id] = ''
    touched[id] = false
  }
  for (const entry of record.item_scores) {
    scores[entry.rubric_item_id] = Number(entry.score)
    remarks[entry.rubric_item_id] = entry.remark
    touched[entry.rubric_item_id] = true
  }
}

async function loadDetail(): Promise<void> {
  loading.value = true
  try {
    detail.value = await expertApi.getAssignment(assignmentId)
    loadRecordState()
  } finally {
    loading.value = false
  }
}

async function loadPdfPreview(): Promise<void> {
  previewError.value = ''
  try {
    const blob = await expertApi.getAssignmentPdfBlob(assignmentId)
    if (previewUrl.value) URL.revokeObjectURL(previewUrl.value)
    previewUrl.value = URL.createObjectURL(blob)
  } catch {
    previewError.value = 'PDF 预览加载失败，可尝试下载匿名打包文件。'
  }
}

function buildPayload(mode: 'draft' | 'submit'): ReviewSubmissionPayload {
  if (!detail.value) {
    return { veto_political: false, veto_academic: false, comment: '', item_scores: [] }
  }
  const includeAll = mode === 'submit' && !vetoTriggered.value
  const itemScores = detail.value.rubric.items
    .filter((item) => includeAll || touched[item.rubric_item_id] || scores[item.rubric_item_id] !== 0 || remarks[item.rubric_item_id])
    .map((item) => ({
      rubric_item_id: item.rubric_item_id,
      score: Number(scores[item.rubric_item_id] || 0),
      remark: remarks[item.rubric_item_id] || '',
    }))
  return {
    veto_political: vetoPolitical.value,
    veto_academic: vetoAcademic.value,
    veto_reason: vetoReason.value.trim() || undefined,
    comment: comment.value.trim(),
    item_scores: itemScores,
  }
}

async function saveDraft(): Promise<void> {
  saving.value = true
  try {
    await expertApi.saveDraft(assignmentId, buildPayload('draft'))
    ElMessage.success('草稿已保存，可稍后继续填写')
    await loadDetail()
  } finally {
    saving.value = false
  }
}

async function submitReview(): Promise<void> {
  if (commentLength.value < 20) {
    ElMessage.warning('评议意见不少于 20 个字')
    return
  }
  if (vetoTriggered.value && !vetoReason.value.trim()) {
    ElMessage.warning('勾选一票否决时必须填写否决原因')
    return
  }
  const itemCount = detail.value?.rubric.items.length || 0
  if (!vetoTriggered.value && filledCount.value < itemCount) {
    ElMessage.warning('未勾选一票否决时必须完整填写全部二级评分项')
    return
  }
  submitting.value = true
  try {
    const result = await expertApi.submitReview(assignmentId, buildPayload('submit'))
    ElMessage.success(`评审已提交：${result.total_score} 分，等级 ${result.grade}`)
    await router.replace('/expert/reviews')
  } finally {
    submitting.value = false
  }
}

async function downloadBundle(): Promise<void> {
  if (!detail.value) return
  downloading.value = true
  try {
    const blob = await expertApi.downloadAssignmentBundle(assignmentId)
    saveBlob(blob, `${detail.value.assignment.thesis_code}-blind.zip`)
    ElMessage.success('匿名评审打包已开始下载')
  } finally {
    downloading.value = false
  }
}

function goBack(): void {
  router.push('/expert/reviews')
}

onMounted(async () => {
  await loadDetail()
  await loadPdfPreview()
})

onBeforeUnmount(() => {
  if (previewUrl.value) URL.revokeObjectURL(previewUrl.value)
})
</script>

<template>
  <div v-loading="loading">
    <PageHeader
      :title="detail?.assignment.title || '评审工作台'"
      :subtitle="detail ? `${detail.assignment.thesis_code} · ${detail.assignment.major} · 第 ${detail.assignment.round_no} 轮` : ''"
    >
      <template #extra>
        <el-tag effect="light" round>{{ statusLabel(detail?.assignment.status) }}</el-tag>
        <el-button @click="goBack">返回列表</el-button>
        <el-button :loading="downloading" @click="downloadBundle">下载匿名打包</el-button>
      </template>
    </PageHeader>

    <div v-if="detail" class="sc-split-workspace">
      <section class="sc-panel-card preview-panel">
        <div class="panel-title">
          <strong>论文预览</strong>
          <span>截止时间：{{ formatTime(detail.assignment.due_at) }}</span>
        </div>
        <iframe v-if="previewUrl" :src="previewUrl" class="pdf-frame" title="盲审论文 PDF 预览" />
        <el-empty v-else :description="previewError || '正在加载 PDF 预览…'" />
      </section>

      <section class="sc-panel-card review-panel">
        <div class="panel-title">
          <strong>{{ detail.rubric.rubric_name }}（v{{ detail.rubric.version }}）</strong>
          <span>总分上限 {{ detail.rubric.max_score }} · 合格线 {{ detail.rubric.pass_score }}</span>
        </div>

        <div class="veto-row">
          <span class="field-label">一票否决</span>
          <el-checkbox v-model="vetoPolitical" :disabled="!canReview">政治方向问题</el-checkbox>
          <el-checkbox v-model="vetoAcademic" :disabled="!canReview">学术诚信问题</el-checkbox>
        </div>
        <el-input
          v-if="vetoTriggered"
          v-model="vetoReason"
          type="textarea"
          :rows="2"
          :disabled="!canReview"
          maxlength="2000"
          placeholder="请详细说明一票否决原因"
        />

        <div class="rubric-list">
          <div v-for="item in detail.rubric.items" :key="item.rubric_item_id" class="rubric-item">
            <div class="rubric-item-head">
              <div>
                <strong>{{ item.level2_name }}</strong>
                <span>{{ item.level1_name }} · 满分 {{ item.max_score }} 分</span>
                <p>{{ item.level2_description }}</p>
              </div>
              <el-input-number
                v-model="scores[item.rubric_item_id]"
                :min="0"
                :max="Number(item.max_score)"
                :step="0.5"
                :precision="2"
                :disabled="!canReview || vetoTriggered"
                controls-position="right"
                @change="markTouched(item.rubric_item_id)"
              />
            </div>
            <el-input
              v-model="remarks[item.rubric_item_id]"
              :disabled="!canReview || vetoTriggered"
              maxlength="500"
              placeholder="本项评语（可选）"
              @input="markTouched(item.rubric_item_id)"
            />
          </div>
        </div>

        <div class="score-summary">
          <span>已填写 {{ filledCount }} / {{ detail.rubric.items.length }} 项</span>
          <strong>当前合计 {{ scoreTotal.toFixed(2) }} 分</strong>
        </div>

        <div class="comment-block">
          <div class="comment-label">
            <span class="field-label">评议意见</span>
            <span :class="{ invalid: commentLength < 20 }">不少于 20 字，当前 {{ commentLength }} 字</span>
          </div>
          <el-input
            v-model="comment"
            type="textarea"
            :rows="5"
            :disabled="!canReview"
            maxlength="5000"
            show-word-limit
            placeholder="请从选题、论证、创新性、写作规范等方面给出具体意见。请勿填写本人姓名或所属机构。"
          />
        </div>

        <div v-if="canReview" class="review-actions">
          <el-button :loading="saving" @click="saveDraft">保存草稿</el-button>
          <el-button type="primary" :loading="submitting" @click="submitReview">提交评审</el-button>
        </div>
        <el-alert
          v-else
          type="success"
          :closable="false"
          show-icon
          :title="`已提交：${detail.record.total_score || '-'} 分，等级 ${detail.record.grade || '-'}`"
        />
      </section>
    </div>
  </div>
</template>

<style scoped>
.panel-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding-bottom: 12px;
  margin-bottom: var(--sc-space-md);
  border-bottom: 1px solid var(--sc-border);
}

.panel-title span {
  color: var(--sc-text-secondary);
  font-size: 13px;
}

.pdf-frame {
  width: 100%;
  height: 72vh;
  border: 1px solid var(--sc-border);
  border-radius: var(--sc-radius-md);
  background: #f5f7fa;
}

.review-panel {
  max-height: calc(100vh - 190px);
  overflow-y: auto;
}

.veto-row {
  display: flex;
  align-items: center;
  gap: var(--sc-space-md);
  margin-bottom: var(--sc-space-md);
}

.field-label {
  font-weight: 600;
  color: var(--sc-text-primary);
}

.rubric-list {
  display: flex;
  flex-direction: column;
  gap: var(--sc-space-md);
  margin-top: var(--sc-space-md);
}

.rubric-item {
  padding: 14px;
  border: 1px solid var(--sc-border);
  border-radius: var(--sc-radius-md);
  background: var(--sc-bg-table-header);
}

.rubric-item-head {
  display: flex;
  justify-content: space-between;
  gap: var(--sc-space-md);
  margin-bottom: 10px;
}

.rubric-item-head strong,
.rubric-item-head span {
  display: block;
}

.rubric-item-head span,
.rubric-item-head p {
  margin-top: 4px;
  color: var(--sc-text-secondary);
  font-size: 12px;
}

.rubric-item-head p {
  margin-bottom: 0;
}

.score-summary {
  display: flex;
  justify-content: space-between;
  padding: 12px 0;
  margin-top: var(--sc-space-sm);
  border-top: 1px dashed var(--sc-border);
  color: var(--sc-text-secondary);
}

.score-summary strong {
  color: var(--sc-primary);
}

.comment-block {
  margin-top: var(--sc-space-md);
}

.comment-label {
  display: flex;
  justify-content: space-between;
  margin-bottom: 8px;
  color: var(--sc-text-secondary);
  font-size: 12px;
}

.comment-label .invalid {
  color: var(--el-color-danger);
}

.review-actions {
  display: flex;
  justify-content: flex-end;
  gap: var(--sc-space-sm);
  margin-top: var(--sc-space-lg);
  padding-top: var(--sc-space-md);
  border-top: 1px solid var(--sc-border);
}

@media (max-width: 1100px) {
  .sc-split-workspace {
    grid-template-columns: 1fr;
  }

  .pdf-frame {
    height: 55vh;
  }
}
</style>
