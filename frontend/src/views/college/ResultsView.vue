<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import PageHeader from '@/components/PageHeader.vue'
import StatusTag from '@/components/StatusTag.vue'
import {
  collegeApi,
  type CollegeThesisDetail,
  type CollegeThesisItem,
  type ResultSummary,
} from '@/api/college'
import { ApiRequestError } from '@/utils/http'
import FeedbackCard from './components/FeedbackCard.vue'
import ThesisMetadataFields from './components/ThesisMetadataFields.vue'
import FileManager from './components/FileManager.vue'
import {
  QUICK_GROUP_OPTIONS,
  THESIS_STATUS_OPTIONS,
  buildThesisPayload,
  describeSubmitError,
  emptyThesisForm,
  errorMessageText,
  fileRoleLabel,
  fileStateLabel,
  formatDateTime,
  formatFileSize,
  formatRate,
  formatScore,
  formFromDetail,
  rectificationStatusLabel,
  rectificationStatusTagType,
  reviewTypeLabel,
  statusLabel,
  type ThesisFormModel,
  type UiErrorContext,
} from './collegeUi'

const router = useRouter()

const summary = ref<ResultSummary | null>(null)
const loadingSummary = ref(false)
const items = ref<CollegeThesisItem[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const loadingList = ref(false)
const listError = ref('')
const keyword = ref('')
const exactStatus = ref('')
const activeQuickGroup = ref('all')
const exportingThesisId = ref<number | null>(null)
const deletingThesisId = ref<number | null>(null)

const detailVisible = ref(false)
const detailLoading = ref(false)
const detailError = ref('')
const detail = ref<CollegeThesisDetail | null>(null)
const detailThesisId = ref<number | null>(null)
let detailSeq = 0

const editVisible = ref(false)
const editLoading = ref(false)
const editSaving = ref(false)
const editSubmitting = ref(false)
const editFileBusy = ref(false)
const editError = ref<UiErrorContext | null>(null)
const editDetail = ref<CollegeThesisDetail | null>(null)
const editStatus = ref('RETURNED')
const editThesisId = ref<number | null>(null)
const editForm = reactive<ThesisFormModel>(emptyThesisForm())
let editSeq = 0

const summaryItems = computed(() => [
  {
    key: 'draft_total',
    label: '草稿数',
    value: summary.value?.draft_total,
    hint: '状态为草稿的本院未删除论文数量',
  },
  {
    key: 'submitted_to_school_total',
    label: '已提交总数',
    value: summary.value?.submitted_to_school_total,
    hint: '全部非草稿且已提交的本院论文数量，与教务处同名指标口径一致',
  },
  {
    key: 'sampled_total',
    label: '已抽中',
    value: summary.value?.sampled_total,
    hint: '已抽中及后续评审、整改流程中的本院论文数量',
  },
  {
    key: 'not_sampled_total',
    label: '未抽中',
    value: summary.value?.not_sampled_total,
    hint: '状态为未抽中的本院论文数量',
  },
  {
    key: 'reviewed_total',
    label: '已评审总数',
    value: summary.value?.reviewed_total,
    hint: '存在已发布评议反馈快照的本院论文数量，复审期间不倒退',
  },
  {
    key: 'rechecking_total',
    label: '复审进行中',
    value: summary.value?.rechecking_total,
    hint: '复审类型且处于已抽中、评审中或待组长反馈的本院论文数量',
  },
])

const currentStatusParam = computed(() => {
  if (exactStatus.value) return exactStatus.value
  return activeQuickGroup.value !== 'all' ? activeQuickGroup.value : undefined
})

const editActionsDisabled = computed(
  () => editSaving.value || editSubmitting.value || editFileBusy.value,
)

async function loadSummary(): Promise<boolean> {
  loadingSummary.value = true
  try {
    summary.value = await collegeApi.getResultSummary({}, { silentError: true })
    return true
  } catch {
    return false
  } finally {
    loadingSummary.value = false
  }
}

async function loadList(): Promise<boolean> {
  loadingList.value = true
  listError.value = ''
  try {
    const response = await collegeApi.listResults(
      {
        keyword: keyword.value.trim() || undefined,
        status: currentStatusParam.value,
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
    listError.value = '列表加载失败，请检查网络后点击“刷新”重试。'
    return false
  } finally {
    loadingList.value = false
  }
}

async function refreshAll() {
  const [summaryOk, listOk] = await Promise.all([loadSummary(), loadList()])
  if (!summaryOk && listOk) {
    listError.value = '统计概览加载失败，请点击“刷新”重试。'
  } else if (!summaryOk && !listOk) {
    listError.value = '数据加载失败，请检查网络后点击“刷新”重试。'
  }
}

function handleQuickGroup(value: string) {
  activeQuickGroup.value = value
  exactStatus.value = ''
  page.value = 1
  void loadList()
}

function handleExactStatusChange() {
  page.value = 1
  if (exactStatus.value) {
    activeQuickGroup.value = 'custom'
  } else if (activeQuickGroup.value === 'custom') {
    activeQuickGroup.value = 'all'
  }
  void loadList()
}

function handleSearch() {
  page.value = 1
  void loadList()
}

function handleReset() {
  keyword.value = ''
  exactStatus.value = ''
  activeQuickGroup.value = 'all'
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

function goUpload(thesisId: number) {
  void router.push({ path: '/college/upload', query: { thesis_id: String(thesisId) } })
}

async function handleDeleteThesis(row: CollegeThesisItem) {
  if (deletingThesisId.value !== null) return
  try {
    await ElMessageBox.confirm(
      row.status === 'DRAFT'
        ? `确认删除草稿「${row.title || row.thesis_code}」？删除后该草稿将不再出现在常规列表中。`
        : `「${row.title || row.thesis_code}」当前不是未提交草稿，系统将校验删除条件；退回修改或已上报论文不允许删除。`,
      '删除论文',
      {
        type: 'warning',
        confirmButtonText: '确认删除',
        cancelButtonText: '取消',
      },
    )
  } catch {
    return
  }

  deletingThesisId.value = row.id
  try {
    await collegeApi.deleteThesis(row.id)
    ElMessage.success('草稿删除成功')
    if (items.value.length === 1 && page.value > 1) page.value -= 1
    await refreshAll()
  } catch {
    // 统一 HTTP 拦截器已展示后端拒绝原因（如 40901）
  } finally {
    deletingThesisId.value = null
  }
}

async function handleExport(thesisId: number) {
  if (exportingThesisId.value !== null) return
  exportingThesisId.value = thesisId
  try {
    const { blob, filename } = await collegeApi.exportResultPdf(thesisId)
    const objectUrl = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = objectUrl
    anchor.download = filename || `thesis_${thesisId}_report.pdf`
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000)
    ElMessage.success('PDF 报告已开始下载')
  } catch (error) {
    if (error instanceof ApiRequestError && error.code === 40901) {
      ElMessage.warning('首次反馈发布前暂不可导出 PDF，请等待反馈发布后再试')
    } else if (error instanceof ApiRequestError) {
      ElMessage.error(error.message || 'PDF 导出失败，请稍后重试')
    } else {
      ElMessage.error('PDF 导出失败，请稍后重试')
    }
  } finally {
    exportingThesisId.value = null
  }
}

async function openDetail(row: CollegeThesisItem) {
  detailVisible.value = true
  detail.value = null
  detailError.value = ''
  detailThesisId.value = row.id
  await loadDetail(row.id)
}

async function loadDetail(thesisId: number) {
  const seq = ++detailSeq
  detailLoading.value = true
  detailError.value = ''
  try {
    const fresh = await collegeApi.getResultDetail(thesisId, { silentError: true })
    if (seq !== detailSeq) return
    detail.value = fresh
  } catch (error) {
    if (seq !== detailSeq) return
    detailError.value = errorMessageText(error, '论文详情加载失败，请检查网络后重试。')
  } finally {
    if (seq === detailSeq) detailLoading.value = false
  }
}

function retryDetail() {
  if (detailThesisId.value !== null) void loadDetail(detailThesisId.value)
}

function handleDetailClosed() {
  detailSeq += 1
  detail.value = null
  detailError.value = ''
  detailLoading.value = false
}

function handleDetailExport() {
  if (!detail.value) return
  void handleExport(detail.value.id)
}

async function openEdit(row: CollegeThesisItem) {
  const seq = ++editSeq
  editVisible.value = true
  editLoading.value = true
  editError.value = null
  editDetail.value = null
  editThesisId.value = row.id
  editStatus.value = 'RETURNED'
  Object.assign(editForm, emptyThesisForm())
  try {
    const fresh = await collegeApi.getResultDetail(row.id, { silentError: true })
    if (seq !== editSeq) return
    editDetail.value = fresh
    editStatus.value = fresh.status
    Object.assign(editForm, formFromDetail(fresh))
    if (fresh.status !== 'RETURNED') {
      editError.value = {
        title: '当前论文不可重报',
        message: `当前状态为“${statusLabel(fresh.status)}”，仅退回修改的论文可在此修改并重报。`,
        fields: [],
      }
    }
  } catch (error) {
    if (seq !== editSeq) return
    editError.value = {
      title: '加载论文失败',
      message: errorMessageText(error, '论文信息加载失败，请检查网络后重试。'),
      fields: [],
    }
  } finally {
    if (seq === editSeq) editLoading.value = false
  }
}

function handleEditMainUploaded() {
  editForm.blindConfirmed = false
}

async function handleEditFilesChanged(thesisId: number) {
  try {
    const fresh = await collegeApi.getResultDetail(thesisId, { silentError: true })
    editDetail.value = fresh
    editStatus.value = fresh.status
  } catch {
    editError.value = {
      title: '刷新材料失败',
      message: '材料变更已提交，但刷新文件列表失败，请关闭弹窗后重试。',
      fields: [],
    }
  }
}

async function persistEdit(showToast = true): Promise<CollegeThesisDetail | null> {
  const thesisId = editThesisId.value ?? editDetail.value?.id ?? null
  if (thesisId === null || editStatus.value !== 'RETURNED') return null
  editSaving.value = true
  try {
    const detail = await collegeApi.updateThesis(thesisId, buildThesisPayload(editForm))
    editDetail.value = detail
    editStatus.value = detail.status
    Object.assign(editForm, formFromDetail(detail))
    if (showToast) {
      ElMessage.success('修改已保存，论文仍处于退回修改状态')
      void loadList()
    }
    return detail
  } catch {
    return null
  } finally {
    editSaving.value = false
  }
}

async function handleEditSave() {
  if (editActionsDisabled.value || editStatus.value !== 'RETURNED') return
  editError.value = null
  const saved = await persistEdit(true)
  if (!saved) {
    editError.value = {
      title: '保存修改失败',
      message: '当前修改未能保存，请根据页面提示检查论文信息后重试。',
      fields: [],
    }
  }
}

async function handleEditResubmit() {
  if (editActionsDisabled.value || editStatus.value !== 'RETURNED') return
  editError.value = null
  editSubmitting.value = true
  try {
    const saved = await persistEdit(false)
    if (!saved) {
      editError.value = {
        title: '无法重新提交校审',
        message: '当前修改保存未成功，请根据页面提示修正后再重新提交校审。',
        fields: [],
      }
      return
    }
    const result = await collegeApi.submitThesis(saved.id)
    ElMessage.success(`重新提交校审成功（送审版本 v${result.submission_version}）`)
    editVisible.value = false
    if (items.value.length === 1 && page.value > 1) page.value -= 1
    await refreshAll()
  } catch (error) {
    editError.value = describeSubmitError(error)
  } finally {
    editSubmitting.value = false
  }
}

function handleEditBeforeClose(done: () => void) {
  if (editActionsDisabled.value) return
  done()
}

function handleEditDialogClosed() {
  editSeq += 1
  editDetail.value = null
  editError.value = null
  editLoading.value = false
}

onMounted(() => {
  void refreshAll()
})
</script>

<template>
  <div class="college-results-page">
    <PageHeader
      title="查询结果"
      subtitle="查看本院论文抽检进度、已发布评议反馈与中文 PDF 报告。"
    >
      <template #extra>
        <el-button :loading="loadingSummary || loadingList" @click="refreshAll">刷新</el-button>
      </template>
    </PageHeader>

    <div class="sc-stat-strip" aria-label="本院统计概览">
      <div
        v-for="item in summaryItems"
        :key="item.key"
        class="sc-stat-item"
        :data-metric="item.key"
        :title="item.hint"
      >
        <span>{{ item.label }}</span>
        <span class="sc-stat-value">{{ item.value ?? '—' }}</span>
      </div>
    </div>

    <div class="quick-groups" role="group" aria-label="快捷分组">
      <button
        type="button"
        class="group-pill"
        data-group="all"
        :class="{ active: !exactStatus && activeQuickGroup === 'all' }"
        :aria-pressed="!exactStatus && activeQuickGroup === 'all'"
        @click="handleQuickGroup('all')"
      >
        全部论文
      </button>
      <button
        v-for="group in QUICK_GROUP_OPTIONS"
        :key="group.value"
        type="button"
        class="group-pill"
        :data-group="group.value"
        :class="{ active: !exactStatus && activeQuickGroup === group.value }"
        :aria-pressed="!exactStatus && activeQuickGroup === group.value"
        @click="handleQuickGroup(group.value)"
      >
        {{ group.label }}
      </button>
    </div>

    <div class="sc-filter-bar">
      <el-input
        v-model="keyword"
        class="keyword-input"
        clearable
        placeholder="搜索题目 / 学生姓名 / 学号 / 专业 / 论文编号"
        @keyup.enter="handleSearch"
        @clear="handleSearch"
      />
      <el-select
        v-model="exactStatus"
        class="status-select"
        clearable
        placeholder="精确状态筛选"
        @change="handleExactStatusChange"
      >
        <el-option
          v-for="status in THESIS_STATUS_OPTIONS"
          :key="status.value"
          :label="status.label"
          :value="status.value"
        />
      </el-select>
      <div class="sc-filter-actions">
        <el-button type="primary" @click="handleSearch">查询</el-button>
        <el-button @click="handleReset">重置</el-button>
      </div>
    </div>

    <el-alert
      v-if="listError"
      class="list-alert"
      type="error"
      show-icon
      :closable="false"
      :title="listError"
    >
      <el-button type="primary" link @click="refreshAll">立即重试</el-button>
    </el-alert>

    <el-table
      v-loading="loadingList"
      :data="items"
      class="sc-table sc-table--striped"
      row-key="id"
      stripe
      style="width: 100%"
    >
      <el-table-column label="论文题目" min-width="230">
        <template #default="{ row }">
          <div class="thesis-title-cell">
            <span class="thesis-title">{{ row.title || '（未填写题目）' }}</span>
            <span class="sub-text">{{ row.thesis_code }}</span>
          </div>
        </template>
      </el-table-column>

      <el-table-column label="学生信息" min-width="150">
        <template #default="{ row }">
          <div class="stack-cell">
            <span>{{ row.student_name || '—' }}</span>
            <span class="sub-text">{{ row.student_no || '—' }}</span>
          </div>
        </template>
      </el-table-column>

      <el-table-column label="专业与届别" min-width="170">
        <template #default="{ row }">
          <div class="stack-cell">
            <span>{{ row.major || '—' }}</span>
            <span class="sub-text">
              {{ row.graduation_year >= 1900 ? `${row.graduation_year} 届` : '—' }}
            </span>
          </div>
        </template>
      </el-table-column>

      <el-table-column label="状态" width="132">
        <template #default="{ row }">
          <StatusTag :status="row.status" />
        </template>
      </el-table-column>

      <el-table-column label="评审结果" min-width="165">
        <template #default="{ row }">
          <div v-if="row.latest_feedback_round_no !== null" class="result-cell">
            <span class="result-score">{{ formatScore(row.avg_score) }} 分</span>
            <span class="sub-text">
              第 {{ row.latest_feedback_round_no }} 轮 ·
              {{ row.grade_label || row.grade || '—' }}
            </span>
            <el-tag
              v-if="row.is_passed === true"
              size="small"
              type="success"
              effect="plain"
            >
              通过
            </el-tag>
            <el-tag
              v-else-if="row.is_passed === false"
              size="small"
              type="danger"
              effect="plain"
            >
              未通过
            </el-tag>
          </div>
          <span v-else class="sub-text">暂无已发布反馈</span>
        </template>
      </el-table-column>

      <el-table-column label="更新时间" width="150">
        <template #default="{ row }">
          <span class="time-cell">{{ formatDateTime(row.updated_at) }}</span>
        </template>
      </el-table-column>

      <el-table-column label="操作" width="280" fixed="right">
        <template #default="{ row }">
          <div class="row-actions">
            <el-button type="primary" link @click="openDetail(row)">查看详情</el-button>
            <el-button
              type="primary"
              link
              :loading="exportingThesisId === row.id"
              :disabled="exportingThesisId !== null && exportingThesisId !== row.id"
              @click="handleExport(row.id)"
            >
              导出 PDF
            </el-button>
            <el-button
              v-if="row.status === 'RETURNED'"
              type="primary"
              link
              @click="openEdit(row)"
            >
              修改并重报
            </el-button>
            <el-button
              v-if="row.status === 'DRAFT'"
              type="primary"
              link
              @click="goUpload(row.id)"
            >
              继续编辑
            </el-button>
            <el-button
              type="danger"
              link
              :loading="deletingThesisId === row.id"
              :disabled="deletingThesisId !== null && deletingThesisId !== row.id"
              @click="handleDeleteThesis(row)"
            >
              删除
            </el-button>
          </div>
        </template>
      </el-table-column>

      <template #empty>
        <div class="table-empty">
          <el-empty
            :description="listError ? '数据加载失败，请点击刷新重试' : '暂无符合条件的论文'"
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

    <el-drawer
      v-model="detailVisible"
      size="min(780px, 96vw)"
      destroy-on-close
      @closed="handleDetailClosed"
    >
      <template #header>
        <div class="detail-drawer-header">
          <div>
            <h3 class="detail-drawer-title">论文详情</h3>
            <span v-if="detail" class="detail-code">{{ detail.thesis_code }}</span>
          </div>
          <StatusTag v-if="detail" :status="detail.status" />
        </div>
      </template>

      <div v-loading="detailLoading" class="detail-body">
        <el-alert
          v-if="detailError && !detail"
          type="error"
          show-icon
          :closable="false"
          :title="detailError"
        >
          <el-button type="primary" link @click="retryDetail">重试加载</el-button>
        </el-alert>

        <template v-if="detail">
          <section class="detail-section">
            <h4 class="detail-section-title">基本信息</h4>
            <div class="detail-headline">
              <h3 class="detail-thesis-title">{{ detail.title || '（未填写题目）' }}</h3>
              <div class="detail-badges">
                <StatusTag :status="detail.status" />
                <el-tag effect="plain">{{ reviewTypeLabel(detail.review_type) }}评审</el-tag>
                <el-tag
                  v-if="detail.latest_feedback_round_no !== null"
                  type="success"
                  effect="plain"
                >
                  已发布第 {{ detail.latest_feedback_round_no }} 轮反馈
                </el-tag>
              </div>
            </div>

            <el-alert
              v-if="detail.school_review_comment"
              class="review-comment"
              type="warning"
              show-icon
              :closable="false"
              title="教务处审核意见"
              :description="detail.school_review_comment"
            />

            <el-descriptions :column="2" border size="small">
              <el-descriptions-item label="学生姓名">
                {{ detail.student_name || '—' }}
              </el-descriptions-item>
              <el-descriptions-item label="学号">{{ detail.student_no || '—' }}</el-descriptions-item>
              <el-descriptions-item label="毕业届别">
                {{ detail.graduation_year >= 1900 ? `${detail.graduation_year} 届` : '—' }}
              </el-descriptions-item>
              <el-descriptions-item label="论文类型">
                {{ detail.thesis_type || '—' }}
              </el-descriptions-item>
              <el-descriptions-item label="学科门类">
                {{ detail.discipline_category || '—' }}
              </el-descriptions-item>
              <el-descriptions-item label="院系">{{ detail.department || '—' }}</el-descriptions-item>
              <el-descriptions-item label="专业">{{ detail.major || '—' }}</el-descriptions-item>
              <el-descriptions-item label="班级">{{ detail.class_name || '—' }}</el-descriptions-item>
              <el-descriptions-item label="指导教师">
                {{ detail.supervisor || '—' }}
              </el-descriptions-item>
              <el-descriptions-item label="查重率">
                {{ formatRate(detail.plagiarism_rate) }}
              </el-descriptions-item>
              <el-descriptions-item label="送审版本">
                v{{ detail.submission_version }}
              </el-descriptions-item>
              <el-descriptions-item label="提交时间">
                {{ formatDateTime(detail.submitted_at) }}
              </el-descriptions-item>
              <el-descriptions-item label="论文简介" :span="2">
                <span class="pre-wrap">{{ detail.abstract || '—' }}</span>
              </el-descriptions-item>
            </el-descriptions>
          </section>

          <section class="detail-section">
            <div class="detail-section-head">
              <h4 class="detail-section-title">已发布评议反馈</h4>
              <span class="section-note">仅展示最新已发布快照</span>
            </div>
            <FeedbackCard
              v-if="detail.latest_feedback"
              :feedback="detail.latest_feedback"
              tone="latest"
            />
            <el-empty v-else description="暂无已发布评议反馈" :image-size="64" />
          </section>

          <section v-if="detail.published_feedback_history.length" class="detail-section">
            <div class="detail-section-head">
              <h4 class="detail-section-title">历史已发布轮次</h4>
              <span class="section-note">只读留档，不包含最新一轮</span>
            </div>
            <div class="history-feedback-list">
              <FeedbackCard
                v-for="feedback in detail.published_feedback_history"
                :key="`history-${feedback.round_no}`"
                :feedback="feedback"
                tone="history"
              />
            </div>
          </section>

          <section class="detail-section">
            <div class="detail-section-head">
              <h4 class="detail-section-title">文件版本记录</h4>
              <span class="section-note">包含当前版本、历史原件与已移除附件留痕</span>
            </div>
            <div v-if="!detail.files.length" class="detail-empty">暂无文件记录</div>
            <el-table v-else :data="detail.files" class="sc-table" size="small" border>
              <el-table-column label="文件角色" width="122">
                <template #default="{ row }">{{ fileRoleLabel(row.file_role) }}</template>
              </el-table-column>
              <el-table-column label="文件名" min-width="170">
                <template #default="{ row }">
                  <span class="file-name-cell">{{ row.original_name }}</span>
                </template>
              </el-table-column>
              <el-table-column label="版本" width="66" align="center">
                <template #default="{ row }">v{{ row.version }}</template>
              </el-table-column>
              <el-table-column label="状态" width="132">
                <template #default="{ row }">
                  <el-tag
                    size="small"
                    :type="row.is_current ? 'success' : 'info'"
                    effect="plain"
                  >
                    {{ fileStateLabel(row) }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column label="大小" width="88">
                <template #default="{ row }">{{ formatFileSize(row.file_size) }}</template>
              </el-table-column>
              <el-table-column label="上传时间" width="138">
                <template #default="{ row }">{{ formatDateTime(row.created_at) }}</template>
              </el-table-column>
            </el-table>
          </section>

          <section v-if="detail.rectifications.length" class="detail-section">
            <h4 class="detail-section-title">整改记录</h4>
            <div class="rectification-list">
              <article
                v-for="rectification in detail.rectifications"
                :key="rectification.id"
                class="rectification-item"
              >
                <div class="rectification-head">
                  <span class="rectification-id">整改单 #{{ rectification.id }}</span>
                  <el-tag
                    size="small"
                    :type="rectificationStatusTagType(rectification.status)"
                    effect="light"
                  >
                    {{ rectificationStatusLabel(rectification.status) }}
                  </el-tag>
                  <span class="section-note">提交版本 v{{ rectification.submit_version }}</span>
                </div>
                <p class="rectification-line">
                  <strong>整改要求：</strong>{{ rectification.issue_note || '—' }}
                </p>
                <p v-if="rectification.response_note" class="rectification-line">
                  <strong>整改说明：</strong>{{ rectification.response_note }}
                </p>
                <p v-if="rectification.verify_comment" class="rectification-line">
                  <strong>验收意见：</strong>{{ rectification.verify_comment }}
                </p>
                <div class="rectification-meta">
                  下发：{{ formatDateTime(rectification.created_at) }}
                  <template v-if="rectification.submitted_at">
                    · 提交：{{ formatDateTime(rectification.submitted_at) }}
                  </template>
                  <template v-if="rectification.closed_at">
                    · 关闭：{{ formatDateTime(rectification.closed_at) }}
                  </template>
                </div>
              </article>
            </div>
          </section>
        </template>
      </div>

      <template #footer>
        <div class="detail-footer">
          <el-button @click="detailVisible = false">关闭</el-button>
          <el-button
            v-if="detail"
            type="primary"
            :loading="exportingThesisId === detail.id"
            :disabled="exportingThesisId !== null && exportingThesisId !== detail.id"
            @click="handleDetailExport"
          >
            导出 PDF
          </el-button>
        </div>
      </template>
    </el-drawer>

    <el-dialog
      v-model="editVisible"
      title="退回原地修改重报"
      width="min(900px, 96vw)"
      :close-on-click-modal="false"
      :before-close="handleEditBeforeClose"
      destroy-on-close
      @closed="handleEditDialogClosed"
    >
      <div v-loading="editLoading" class="edit-dialog-body">
        <el-alert
          v-if="editError"
          class="edit-alert"
          type="error"
          show-icon
          :closable="false"
          :title="editError.title"
        >
          <div class="error-body">
            <p>{{ editError.message }}</p>
            <div v-if="editError.fields.length" class="field-tags">
              <el-tag v-for="field in editError.fields" :key="field" type="danger" effect="plain">
                {{ field }}
              </el-tag>
            </div>
          </div>
        </el-alert>

        <template v-if="editDetail">
          <el-alert
            class="edit-alert"
            type="warning"
            show-icon
            :closable="false"
            title="退回论文原地修改重报说明"
            description="保存修改或上传新版材料后，论文仍保持“退回修改”；点击“重新提交校审”后才会进入“待教务处审核”。若更换盲审主文档，请同步上传新版查重报告并重新勾选盲审匿名合规确认。"
          />

          <div class="edit-meta">
            <span>论文编号：{{ editDetail.thesis_code }}</span>
            <StatusTag :status="editStatus" />
            <span v-if="editDetail.school_review_comment" class="edit-review-comment">
              退回原因：{{ editDetail.school_review_comment }}
            </span>
          </div>

          <el-form class="paper-form" label-position="top" @submit.prevent>
            <ThesisMetadataFields :form="editForm" :disabled="editActionsDisabled" />
          </el-form>

          <FileManager
            :thesis-id="editDetail.id"
            :files="editDetail.files"
            :editable="editStatus === 'RETURNED' && !editSaving && !editSubmitting"
            @main-uploaded="handleEditMainUploaded"
            @changed="handleEditFilesChanged"
            @busy-change="editFileBusy = $event"
          />
        </template>
      </div>

      <template #footer>
        <div class="dialog-footer">
          <el-button :disabled="editActionsDisabled" @click="editVisible = false">取消</el-button>
          <el-button
            v-if="editStatus === 'RETURNED'"
            :loading="editSaving"
            :disabled="editActionsDisabled && !editSaving"
            @click="handleEditSave"
          >
            保存修改
          </el-button>
          <el-button
            v-if="editStatus === 'RETURNED'"
            type="primary"
            :loading="editSubmitting"
            :disabled="editActionsDisabled && !editSubmitting"
            @click="handleEditResubmit"
          >
            重新提交校审
          </el-button>
        </div>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.college-results-page {
  width: 100%;
}

.quick-groups {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sc-space-xs);
  margin-bottom: var(--sc-space-md);
}

.group-pill {
  padding: 6px 14px;
  border: 1px solid var(--sc-border-strong);
  border-radius: 999px;
  background-color: var(--sc-bg-card);
  color: var(--sc-text-regular);
  font-size: 13px;
  line-height: 1.5;
  cursor: pointer;
  transition: background-color 0.2s, border-color 0.2s, color 0.2s;
}

.group-pill:hover {
  border-color: var(--sc-primary);
  color: var(--sc-primary);
}

.group-pill.active {
  border-color: var(--sc-primary);
  background-color: var(--sc-primary);
  color: var(--sc-text-inverse);
  font-weight: 600;
}

.group-pill:focus-visible {
  outline: 2px solid var(--sc-primary-active);
  outline-offset: 2px;
}

.keyword-input {
  width: min(360px, 100%);
}

.status-select {
  width: 180px;
}

.list-alert {
  margin-bottom: var(--sc-space-md);
}

.thesis-title-cell,
.stack-cell,
.result-cell {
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

.result-score {
  font-size: 14px;
  font-weight: 600;
  color: var(--sc-primary);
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

.detail-drawer-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sc-space-md);
  width: 100%;
}

.detail-drawer-title {
  margin: 0;
  font-size: 17px;
  font-weight: 600;
  color: var(--sc-text-primary);
}

.detail-code {
  display: block;
  margin-top: 2px;
  font-size: 12px;
  color: var(--sc-text-secondary);
}

.detail-body {
  min-height: 180px;
  display: flex;
  flex-direction: column;
  gap: var(--sc-space-lg);
}

.detail-section {
  min-width: 0;
}

.detail-section-head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--sc-space-xs);
}

.detail-section-title {
  margin: 0 0 var(--sc-space-sm);
  font-size: 15px;
  font-weight: 600;
  color: var(--sc-text-primary);
}

.detail-section-head .detail-section-title {
  margin-bottom: var(--sc-space-sm);
}

.section-note {
  font-size: 12px;
  color: var(--sc-text-secondary);
}

.detail-headline {
  display: flex;
  flex-direction: column;
  gap: var(--sc-space-xs);
  margin-bottom: var(--sc-space-sm);
}

.detail-thesis-title {
  margin: 0;
  font-size: 17px;
  line-height: 1.5;
  color: var(--sc-text-primary);
}

.detail-badges {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sc-space-xs);
}

.review-comment,
.edit-alert {
  margin-bottom: var(--sc-space-sm);
}

.pre-wrap {
  white-space: pre-wrap;
  word-break: break-word;
  line-height: 1.7;
}

.history-feedback-list {
  display: flex;
  flex-direction: column;
  gap: var(--sc-space-sm);
}

.detail-empty {
  padding: var(--sc-space-md);
  border: 1px dashed var(--sc-border);
  border-radius: var(--sc-radius-md);
  color: var(--sc-text-secondary);
  font-size: 13px;
  text-align: center;
}

.file-name-cell {
  word-break: break-all;
}

.rectification-list {
  display: flex;
  flex-direction: column;
  gap: var(--sc-space-sm);
}

.rectification-item {
  padding: var(--sc-space-sm) var(--sc-space-md);
  border: 1px solid var(--sc-border);
  border-radius: var(--sc-radius-md);
  background-color: var(--sc-bg-stripe);
}

.rectification-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sc-space-xs);
  margin-bottom: var(--sc-space-xs);
}

.rectification-id {
  font-size: 13px;
  font-weight: 600;
  color: var(--sc-text-primary);
}

.rectification-line {
  margin: 4px 0;
  font-size: 13px;
  line-height: 1.7;
  color: var(--sc-text-regular);
  white-space: pre-wrap;
  word-break: break-word;
}

.rectification-meta {
  margin-top: 6px;
  font-size: 12px;
  color: var(--sc-text-secondary);
}

.detail-footer,
.dialog-footer {
  display: flex;
  justify-content: flex-end;
  gap: var(--sc-space-xs);
}

.edit-dialog-body {
  min-height: 160px;
}

.edit-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sc-space-xs);
  margin-bottom: var(--sc-space-md);
  padding: var(--sc-space-xs) var(--sc-space-sm);
  border-radius: var(--sc-radius-md);
  background-color: var(--sc-bg-stripe);
  font-size: 13px;
  color: var(--sc-text-regular);
}

.edit-review-comment {
  color: var(--sc-danger);
}

.paper-form :deep(.el-form-item) {
  margin-bottom: var(--sc-space-md);
}

.paper-form :deep(.el-form-item__label) {
  font-size: 13px;
  font-weight: 500;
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

@media (max-width: 768px) {
  .keyword-input,
  .status-select {
    width: 100%;
  }

  .sc-filter-bar .sc-filter-actions {
    margin-left: 0;
  }
}
</style>
