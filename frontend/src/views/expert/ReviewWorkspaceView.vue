<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import PageHeader from '@/components/PageHeader.vue'
import {
  expertApi,
  type AssignmentDetail,
  type ReviewSubmitPayload,
} from '@/api/expert'

const route = useRoute()
const router = useRouter()
const assignmentId = computed(() => Number(route.params.assignmentId))
const loading = ref(false)
const saving = ref(false)
const submitting = ref(false)
const error = ref('')
const detail = ref<AssignmentDetail | null>(null)
const pdfUrl = ref('')
const pdfLoading = ref(false)
const downloading = ref(false)

const form = reactive({
  veto_political: false,
  veto_academic: false,
  veto_reason: '',
  comment: '',
})
const scoreMap = reactive<Record<number, number | undefined>>({})
const remarkMap = reactive<Record<number, string>>({})

const readOnly = computed(() => detail.value?.status === 'submitted')
const vetoTriggered = computed(() => form.veto_political || form.veto_academic)
const commentLength = computed(() => form.comment.trim().length)

function formatTime(value: string | null | undefined): string {
  return value ? value.replace('T', ' ').slice(0, 16) : '—'
}

function releasePdfUrl(): void {
  if (pdfUrl.value) {
    URL.revokeObjectURL(pdfUrl.value)
    pdfUrl.value = ''
  }
}

async function loadPreview(): Promise<void> {
  if (!detail.value?.has_main_thesis) return
  pdfLoading.value = true
  try {
    const file = await expertApi.getAssignmentPreview(assignmentId.value)
    releasePdfUrl()
    pdfUrl.value = URL.createObjectURL(file.blob)
  } finally {
    pdfLoading.value = false
  }
}

async function loadDetail(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const data = await expertApi.getAssignment(assignmentId.value)
    detail.value = data
    form.veto_political = data.draft.veto_political
    form.veto_academic = data.draft.veto_academic
    form.veto_reason = data.draft.veto_reason || ''
    form.comment = data.draft.comment || ''
    for (const key of Object.keys(scoreMap)) delete scoreMap[Number(key)]
    for (const key of Object.keys(remarkMap)) delete remarkMap[Number(key)]
    for (const score of data.draft.item_scores) {
      scoreMap[score.rubric_item_id] = Number(score.score)
      remarkMap[score.rubric_item_id] = score.remark || ''
    }
    await loadPreview()
  } catch (err) {
    error.value = err instanceof Error ? err.message : '评审任务加载失败'
  } finally {
    loading.value = false
  }
}

function buildPayload(): ReviewSubmitPayload {
  const itemScores = (detail.value?.rubric?.items || [])
    .filter((item) => scoreMap[item.id] !== undefined && scoreMap[item.id] !== null)
    .map((item) => ({
      rubric_item_id: item.id,
      score: Number(scoreMap[item.id]),
      remark: (remarkMap[item.id] || '').trim(),
    }))
  return {
    veto_political: form.veto_political,
    veto_academic: form.veto_academic,
    veto_reason: form.veto_reason.trim() || null,
    comment: form.comment.trim(),
    item_scores: itemScores,
  }
}

function validateDraft(): boolean {
  if (!detail.value?.rubric) {
    ElMessage.error('任务未锁定评分模板')
    return false
  }
  for (const item of detail.value.rubric.items) {
    const value = scoreMap[item.id]
    if (value === undefined || value === null) continue
    if (value < 0 || value > item.max_score) {
      ElMessage.warning(`“${item.level2_name}”评分必须在 0 至 ${item.max_score} 之间`)
      return false
    }
  }
  return true
}

function validateSubmit(): boolean {
  if (!detail.value?.rubric) {
    ElMessage.error('任务未锁定评分模板')
    return false
  }
  if (commentLength.value < 20) {
    ElMessage.warning('正式提交评语不能少于 20 字')
    return false
  }
  if (vetoTriggered.value && !form.veto_reason.trim()) {
    ElMessage.warning('勾选一票否决时必须填写否决原因')
    return false
  }
  if (!vetoTriggered.value) {
    const missing = detail.value.rubric.items.filter(
      (item) => scoreMap[item.id] === undefined || scoreMap[item.id] === null,
    )
    if (missing.length) {
      ElMessage.warning(`未勾选一票否决时须完整填写全部二级要素，尚缺 ${missing.length} 项`)
      return false
    }
  }
  return validateDraft()
}

async function saveDraft(): Promise<void> {
  if (readOnly.value || !validateDraft()) return
  saving.value = true
  try {
    await expertApi.saveDraft(assignmentId.value, buildPayload())
    ElMessage.success('草稿已保存，可在重新进入任务时恢复')
    await loadDetail()
  } finally {
    saving.value = false
  }
}

async function submit(): Promise<void> {
  if (readOnly.value || !validateSubmit()) return
  await ElMessageBox.confirm(
    vetoTriggered.value
      ? '勾选一票否决后将直接记 0 分并判 D，确认立即提交？'
      : '正式提交后评分与评语不可修改，确认立即提交？',
    '确认提交评审',
    { type: 'warning', confirmButtonText: '立即提交', cancelButtonText: '再检查一下' },
  )
  submitting.value = true
  try {
    const result = await expertApi.submitReview(assignmentId.value, buildPayload())
    ElMessage.success(`提交成功：${result.total_score.toFixed(2)} 分，等级 ${result.grade}`)
    await loadDetail()
  } finally {
    submitting.value = false
  }
}

async function downloadBundle(): Promise<void> {
  downloading.value = true
  try {
    const file = await expertApi.downloadAssignmentBundle(assignmentId.value)
    const link = document.createElement('a')
    const url = URL.createObjectURL(file.blob)
    link.href = url
    link.download = file.filename
    document.body.appendChild(link)
    link.click()
    link.remove()
    URL.revokeObjectURL(url)
  } finally {
    downloading.value = false
  }
}

function backToList(): void {
  void router.push({ name: 'ExpertReviews' })
}

onMounted(() => {
  void loadDetail()
})
onBeforeUnmount(releasePdfUrl)
</script>

<template>
  <div v-loading="loading">
    <PageHeader
      :title="detail ? `匿名评审工作台 · ${detail.anonymous_code}` : '匿名评审工作台'"
      :subtitle="detail ? `${detail.title} · 截止 ${formatTime(detail.due_at)}` : '去元数据原生 PDF 预览与左右分栏双盲评议'"
    >
      <template #extra>
        <el-button @click="backToList">返回评审主页</el-button>
      </template>
    </PageHeader>

    <el-alert v-if="error" type="error" :closable="false" show-icon :title="error" class="section-gap" />
    <el-alert
      v-if="readOnly"
      type="success"
      :closable="false"
      show-icon
      :title="`已提交：${detail?.draft.total_score?.toFixed(2)} 分 / ${detail?.draft.grade}，原始记录不可修改`"
      class="section-gap"
    />

    <div v-if="detail" class="sc-split-workspace">
      <section class="sc-panel-card">
        <div class="panel-heading">
          <div>
            <h3>匿名主文档预览</h3>
            <p>PDF 元数据已剥离；查重报告不会向普通专家开放。</p>
          </div>
          <el-button type="primary" plain :loading="downloading" @click="downloadBundle">匿名 ZIP 下载</el-button>
        </div>
        <div v-if="pdfLoading" class="preview-empty">正在加载原生 PDF…</div>
        <iframe v-else-if="pdfUrl" :src="pdfUrl" class="pdf-frame" title="匿名论文 PDF 预览" />
        <div v-else class="preview-empty">当前版本暂无可预览主文档</div>
      </section>

      <section class="sc-panel-card">
        <div class="panel-heading">
          <div>
            <h3>{{ detail.rubric?.rubric_name || '评分模板' }}</h3>
            <p>
              版本 {{ detail.rubric?.version }} · 满分 {{ detail.rubric?.max_score }} · 及格线
              {{ detail.rubric?.pass_score }}
            </p>
          </div>
        </div>

        <el-alert
          type="warning"
          :closable="false"
          show-icon
          title="评语与否决原因不得出现本人姓名、所属机构、高校或原始账号；提交前服务端会再次拦截。"
          class="section-gap"
        />

        <el-form label-position="top">
          <el-form-item label="一票否决">
            <el-checkbox v-model="form.veto_political" :disabled="readOnly">政治方向问题</el-checkbox>
            <el-checkbox v-model="form.veto_academic" :disabled="readOnly">学术诚信问题</el-checkbox>
          </el-form-item>
          <el-form-item v-if="vetoTriggered" label="否决原因" required>
            <el-input
              v-model="form.veto_reason"
              type="textarea"
              :rows="3"
              maxlength="4000"
              :disabled="readOnly"
              placeholder="请具体说明一票否决原因，并保持匿名"
            />
          </el-form-item>

          <div v-if="!vetoTriggered" class="rubric-list">
            <article v-for="item in detail.rubric?.items || []" :key="item.id" class="rubric-item">
              <div class="rubric-head">
                <div>
                  <strong>{{ item.level2_name }}</strong>
                  <span class="rubric-parent">{{ item.level1_name }}</span>
                </div>
                <span class="rubric-max">满分 {{ item.max_score }}</span>
              </div>
              <p class="rubric-desc">{{ item.level2_description || '请结合论文质量客观评分' }}</p>
              <div class="score-row">
                <el-input-number
                  v-model="scoreMap[item.id]"
                  :min="0"
                  :max="item.max_score"
                  :precision="2"
                  :step="0.5"
                  :disabled="readOnly"
                  controls-position="right"
                  placeholder="0.00"
                />
                <el-input
                  v-model="remarkMap[item.id]"
                  :disabled="readOnly"
                  maxlength="500"
                  placeholder="该要素评语（可选）"
                />
              </div>
            </article>
          </div>

          <el-form-item label="总体评议意见" required>
            <el-input
              v-model="form.comment"
              type="textarea"
              :rows="5"
              maxlength="4000"
              show-word-limit
              :disabled="readOnly"
              placeholder="不少于 20 字，请勿填写专家本人或所属机构信息"
            />
            <div class="comment-hint" :class="{ invalid: commentLength < 20 }">
              当前 {{ commentLength }} 字，正式提交至少 20 字
            </div>
          </el-form-item>
        </el-form>

        <div v-if="!readOnly" class="workspace-actions">
          <el-button :loading="saving" @click="saveDraft">保存草稿</el-button>
          <el-button type="primary" :loading="submitting" @click="submit">立即提交</el-button>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.section-gap {
  margin-bottom: var(--sc-space-md);
}

.panel-heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--sc-space-md);
  margin-bottom: var(--sc-space-md);
}

.panel-heading h3 {
  margin: 0;
  font-size: 16px;
}

.panel-heading p {
  margin: 5px 0 0;
  color: var(--sc-text-secondary);
  font-size: 12px;
}

.pdf-frame {
  width: 100%;
  height: 72vh;
  border: 1px solid var(--sc-border);
  border-radius: var(--sc-radius-md);
  background: #fff;
}

.preview-empty {
  display: grid;
  height: 420px;
  place-items: center;
  color: var(--sc-text-secondary);
  border: 1px dashed var(--sc-border-strong);
  border-radius: var(--sc-radius-md);
}

.rubric-list {
  display: flex;
  flex-direction: column;
  gap: var(--sc-space-sm);
  margin-bottom: var(--sc-space-md);
}

.rubric-item {
  padding: var(--sc-space-md);
  border: 1px solid var(--sc-border);
  border-radius: var(--sc-radius-md);
  background: var(--sc-bg-subtle);
}

.rubric-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sc-space-sm);
}

.rubric-parent,
.rubric-max {
  margin-left: var(--sc-space-sm);
  color: var(--sc-text-secondary);
  font-size: 12px;
}

.rubric-desc {
  margin: 6px 0 10px;
  color: var(--sc-text-secondary);
  font-size: 12px;
  line-height: 1.5;
}

.score-row {
  display: grid;
  grid-template-columns: 150px 1fr;
  gap: var(--sc-space-sm);
}

.comment-hint {
  margin-top: 4px;
  color: var(--sc-text-secondary);
  font-size: 12px;
}

.comment-hint.invalid {
  color: var(--sc-danger);
}

.workspace-actions {
  display: flex;
  justify-content: flex-end;
  gap: var(--sc-space-sm);
  padding-top: var(--sc-space-md);
  border-top: 1px solid var(--sc-border);
}
</style>
