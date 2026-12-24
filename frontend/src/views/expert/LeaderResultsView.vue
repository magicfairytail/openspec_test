<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import PageHeader from '@/components/PageHeader.vue'
import StatusTag from '@/components/StatusTag.vue'
import {
  expertApi,
  type AvailableExpert,
  type LeaderExpertDetail,
  type LeaderResultDetail,
  type LeaderResultItem,
} from '@/api/expert'

const loading = ref(false)
const error = ref('')
const items = ref<LeaderResultItem[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(10)
const filters = reactive({
  title: '',
  status: '',
  review_type: '',
  discipline_category: '',
})

const detailVisible = ref(false)
const detailLoading = ref(false)
const selected = ref<LeaderResultDetail | null>(null)
const downloading = ref(false)
const urgingId = ref<number | null>(null)

const reassignVisible = ref(false)
const reassigning = ref(false)
const expertsLoading = ref(false)
const reassignTarget = ref<LeaderExpertDetail | null>(null)
const reassignExperts = ref<AvailableExpert[]>([])
const reassignForm = reactive({
  new_expert_user_id: undefined as number | undefined,
  reason: '',
  due_days: 7,
})

const feedbackVisible = ref(false)
const feedbackSubmitting = ref(false)
const customSanitized = ref(false)
const feedbackForm = reactive({
  summary_comment: '',
})
const customOpinions = ref<
  Array<{ expert_alias: string; comment: string; veto_reason: string }>
>([])

const feedbackBlocked = computed(() => {
  if (!selected.value) return true
  return selected.value.status !== 'REVIEWED_PENDING' || selected.value.feedback_pushed
})

function formatTime(value: string | null): string {
  return value ? value.replace('T', ' ').slice(0, 16) : '—'
}

function statusText(value: string): string {
  return (
    {
      pending: '待评审',
      draft: '草稿',
      submitted: '已提交',
      cancelled: '已收回',
    }[value] || value
  )
}

async function loadResults(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const result = await expertApi.listLeaderResults({
      title: filters.title.trim() || undefined,
      status: filters.status || undefined,
      review_type: filters.review_type || undefined,
      discipline_category: filters.discipline_category.trim() || undefined,
      page: page.value,
      page_size: pageSize.value,
    })
    items.value = result.items
    total.value = result.total
  } catch (err) {
    error.value = err instanceof Error ? err.message : '评审结果加载失败'
    items.value = []
  } finally {
    loading.value = false
  }
}

function search(): void {
  page.value = 1
  void loadResults()
}

function reset(): void {
  filters.title = ''
  filters.status = ''
  filters.review_type = ''
  filters.discipline_category = ''
  search()
}

async function refreshSelected(): Promise<void> {
  if (!selected.value) return
  selected.value = await expertApi.getLeaderResult(selected.value.thesis_id)
}

async function openDetail(row: LeaderResultItem): Promise<void> {
  detailVisible.value = true
  detailLoading.value = true
  try {
    selected.value = await expertApi.getLeaderResult(row.thesis_id)
  } catch (err) {
    selected.value = null
    error.value = err instanceof Error ? err.message : '结果详情加载失败'
  } finally {
    detailLoading.value = false
  }
}

async function downloadBundle(): Promise<void> {
  if (!selected.value) return
  downloading.value = true
  try {
    const file = await expertApi.downloadLeaderBundle(selected.value.thesis_id)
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

async function urge(expert: LeaderExpertDetail): Promise<void> {
  urgingId.value = expert.assignment_id
  try {
    await expertApi.urgeAssignment(expert.assignment_id)
    ElMessage.success(`已向 ${expert.expert_name} 发送催办通知`)
  } finally {
    urgingId.value = null
  }
}

async function openReassign(expert: LeaderExpertDetail): Promise<void> {
  if (!selected.value) return
  reassignTarget.value = expert
  reassignForm.new_expert_user_id = undefined
  reassignForm.reason = ''
  reassignForm.due_days = 7
  reassignVisible.value = true
  expertsLoading.value = true
  try {
    const result = await expertApi.listAvailableExperts({
      thesis_id: selected.value.thesis_id,
      cross_major: true,
      page: 1,
      page_size: 100,
    })
    reassignExperts.value = result.items.filter(
      (item) => item.user_id !== expert.expert_user_id,
    )
  } finally {
    expertsLoading.value = false
  }
}

async function submitReassign(): Promise<void> {
  if (!reassignTarget.value || !reassignForm.new_expert_user_id) {
    ElMessage.warning('请选择新专家')
    return
  }
  reassigning.value = true
  try {
    await expertApi.reassignAssignment(reassignTarget.value.assignment_id, {
      new_expert_user_id: reassignForm.new_expert_user_id,
      reason: reassignForm.reason.trim() || undefined,
      due_days: reassignForm.due_days,
    })
    reassignVisible.value = false
    ElMessage.success('任务已收回并改派，原专家立即失去访问权限')
    await Promise.all([refreshSelected(), loadResults()])
  } finally {
    reassigning.value = false
  }
}

function openFeedback(): void {
  if (!selected.value) return
  feedbackForm.summary_comment = ''
  customSanitized.value = false
  customOpinions.value = selected.value.experts
    .filter((item) => item.assignment_status === 'submitted')
    .map((item, index) => ({
      expert_alias: `专家${index + 1}`,
      comment: item.comment || '',
      veto_reason: item.veto_reason || '',
    }))
  feedbackVisible.value = true
}

async function submitFeedback(): Promise<void> {
  if (!selected.value) return
  if (!feedbackForm.summary_comment.trim()) {
    ElMessage.warning('请填写组长总结反馈')
    return
  }
  await ElMessageBox.confirm(
    '发布后将冻结匿名专家评语快照、更新反馈版本并通知教务处与学院，确认发布？',
    '确认反馈高校',
    { type: 'warning', confirmButtonText: '确认发布', cancelButtonText: '取消' },
  )
  feedbackSubmitting.value = true
  try {
    const result = await expertApi.publishFeedback(selected.value.thesis_id, {
      expected_round_no: selected.value.current_round_no,
      summary_comment: feedbackForm.summary_comment.trim(),
      sanitized_expert_opinions: customSanitized.value
        ? customOpinions.value.map((item) => ({
            expert_alias: item.expert_alias,
            comment: item.comment,
            veto_reason: item.veto_reason.trim() || null,
          }))
        : undefined,
    })
    feedbackVisible.value = false
    ElMessage.success(`反馈已发布，论文结论：${result.thesis_status}`)
    await Promise.all([refreshSelected(), loadResults()])
  } finally {
    feedbackSubmitting.value = false
  }
}

onMounted(() => {
  void loadResults()
})
</script>

<template>
  <div>
    <PageHeader
      title="评审结果"
      subtitle="多组长共享协同查看；原始评语保持不可变，对外仅发布脱敏匿名快照"
    />

    <div class="sc-filter-bar">
      <el-input v-model="filters.title" clearable placeholder="论文题目" class="filter-title" @keyup.enter="search" />
      <el-select v-model="filters.status" clearable placeholder="评审状态" class="filter-select" @change="search">
        <el-option label="专家评审中" value="REVIEWING" />
        <el-option label="待组长反馈" value="REVIEWED_PENDING" />
        <el-option label="已通过" value="PASSED" />
        <el-option label="未通过" value="FAILED" />
      </el-select>
      <el-select v-model="filters.review_type" clearable placeholder="评审类型" class="filter-small" @change="search">
        <el-option label="初审" value="initial" />
        <el-option label="复审" value="recheck" />
      </el-select>
      <el-input
        v-model="filters.discipline_category"
        clearable
        placeholder="学科门类"
        class="filter-small"
        @keyup.enter="search"
      />
      <div class="sc-filter-actions">
        <el-button type="primary" @click="search">查询</el-button>
        <el-button @click="reset">重置</el-button>
      </div>
    </div>

    <el-alert v-if="error" type="error" :closable="false" show-icon :title="error" class="section-gap" />

    <el-table v-loading="loading" :data="items" class="sc-table sc-table--striped" border row-key="thesis_id">
      <el-table-column prop="thesis_code" label="论文编号" min-width="130" />
      <el-table-column prop="title" label="论文题目" min-width="240" show-overflow-tooltip />
      <el-table-column prop="school_name" label="高校" min-width="160" show-overflow-tooltip />
      <el-table-column prop="major" label="专业" min-width="130" show-overflow-tooltip />
      <el-table-column label="状态" width="120">
        <template #default="{ row }"><StatusTag :status="row.status" /></template>
      </el-table-column>
      <el-table-column label="提交进度" width="110">
        <template #default="{ row }">
          {{ row.submitted_expert_count }} / {{ row.target_expert_count }}
        </template>
      </el-table-column>
      <el-table-column label="平均分 / 等级" width="130">
        <template #default="{ row }">
          {{ row.avg_score !== null ? row.avg_score.toFixed(2) : '—' }} / {{ row.final_grade || '—' }}
        </template>
      </el-table-column>
      <el-table-column label="截止时间" min-width="150">
        <template #default="{ row }">{{ formatTime(row.due_at) }}</template>
      </el-table-column>
      <el-table-column label="反馈" width="90">
        <template #default="{ row }">
          <el-tag :type="row.feedback_pushed ? 'success' : 'info'" effect="light" round>
            {{ row.feedback_pushed ? `已发布 v${row.feedback_version}` : '未发布' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="100" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openDetail(row)">查看明细</el-button>
        </template>
      </el-table-column>
    </el-table>

    <div class="sc-pagination-bar">
      <el-pagination
        v-model:current-page="page"
        v-model:page-size="pageSize"
        :total="total"
        :page-sizes="[10, 20, 50]"
        layout="total, sizes, prev, pager, next"
        @current-change="loadResults"
        @size-change="search"
      />
    </div>

    <el-drawer
      v-model="detailVisible"
      :title="selected ? `${selected.thesis_code} · 评审结果明细` : '评审结果明细'"
      size="78%"
      destroy-on-close
    >
      <div v-loading="detailLoading" class="drawer-body">
        <template v-if="selected">
          <el-descriptions :column="3" border class="detail-summary">
            <el-descriptions-item label="论文题目" :span="2">{{ selected.title }}</el-descriptions-item>
            <el-descriptions-item label="状态"><StatusTag :status="selected.status" /></el-descriptions-item>
            <el-descriptions-item label="高校">{{ selected.school_name }}</el-descriptions-item>
            <el-descriptions-item label="专业 / 学科">{{ selected.major }} / {{ selected.discipline_category }}</el-descriptions-item>
            <el-descriptions-item label="当前轮次">第 {{ selected.current_round_no }} 轮</el-descriptions-item>
            <el-descriptions-item label="平均分">
              {{ selected.avg_score !== null ? selected.avg_score.toFixed(2) : '—' }}
            </el-descriptions-item>
            <el-descriptions-item label="最终等级">{{ selected.final_grade || '—' }}</el-descriptions-item>
            <el-descriptions-item label="反馈版本">
              {{ selected.feedback_pushed ? `v${selected.feedback_version}（已发布）` : '未发布' }}
            </el-descriptions-item>
          </el-descriptions>

          <div class="detail-actions">
            <el-button type="primary" plain :loading="downloading" @click="downloadBundle">论文与材料 ZIP 下载</el-button>
            <el-button type="success" :disabled="feedbackBlocked" @click="openFeedback">
              {{ selected.feedback_pushed ? '已反馈高校（禁用）' : '发布反馈高校' }}
            </el-button>
          </div>

          <h3 class="sub-title">当轮专家实名明细</h3>
          <el-alert
            type="info"
            :closable="false"
            show-icon
            title="仅展示评审管理必需的姓名、机构、脱敏账号、评分、等级与评语；不返回原始登录账号或证件、银行卡、联系方式明文。"
            class="section-gap"
          />
          <el-table :data="selected.experts" class="sc-table" border>
            <el-table-column prop="expert_name" label="专家姓名" min-width="100" />
            <el-table-column prop="organization" label="所属机构" min-width="170" show-overflow-tooltip />
            <el-table-column prop="username_masked" label="脱敏账号" min-width="110" />
            <el-table-column label="任务状态" width="100">
              <template #default="{ row }">{{ statusText(row.assignment_status) }}</template>
            </el-table-column>
            <el-table-column label="评分 / 等级" width="110">
              <template #default="{ row }">
                {{ row.total_score !== null ? row.total_score.toFixed(2) : '—' }} / {{ row.grade || '—' }}
              </template>
            </el-table-column>
            <el-table-column label="结果" width="90">
              <template #default="{ row }">
                <el-tag
                  v-if="row.result"
                  :type="row.result === 'PASSED' ? 'success' : 'danger'"
                  effect="light"
                  round
                >
                  {{ row.result === 'PASSED' ? '通过' : '未通过' }}
                </el-tag>
                <span v-else>—</span>
              </template>
            </el-table-column>
            <el-table-column prop="comment" label="评语" min-width="220" show-overflow-tooltip />
            <el-table-column label="截止时间" min-width="145">
              <template #default="{ row }">{{ formatTime(row.due_at) }}</template>
            </el-table-column>
            <el-table-column label="操作" width="145" fixed="right">
              <template #default="{ row }">
                <div v-if="row.assignment_status === 'pending' || row.assignment_status === 'draft'">
                  <el-button
                    link
                    type="primary"
                    :loading="urgingId === row.assignment_id"
                    @click="urge(row)"
                  >
                    催办
                  </el-button>
                  <el-button link type="danger" @click="openReassign(row)">收回改派</el-button>
                </div>
                <span v-else>—</span>
              </template>
            </el-table-column>
          </el-table>

          <h3 class="sub-title">当前版本文件</h3>
          <el-table :data="selected.files" class="sc-table" border>
            <el-table-column prop="original_name" label="文件名" min-width="240" show-overflow-tooltip />
            <el-table-column prop="file_role" label="材料角色" min-width="150" />
            <el-table-column prop="version" label="版本" width="80" />
            <el-table-column label="大小" width="110">
              <template #default="{ row }">{{ (row.file_size / 1024).toFixed(1) }} KB</template>
            </el-table-column>
          </el-table>
        </template>
      </div>
    </el-drawer>

    <el-dialog v-model="reassignVisible" title="收回并改派" width="560px" :close-on-click-modal="false">
      <el-alert
        v-if="reassignTarget"
        type="warning"
        :closable="false"
        show-icon
        :title="`将收回 ${reassignTarget.expert_name} 的未交任务；收回后该专家继续访问将返回 40300。`"
        class="section-gap"
      />
      <el-form label-width="110px">
        <el-form-item label="新专家" required>
          <el-select
            v-model="reassignForm.new_expert_user_id"
            filterable
            :loading="expertsLoading"
            placeholder="请选择新专家"
            class="full-width"
          >
            <el-option
              v-for="item in reassignExperts"
              :key="item.user_id"
              :value="item.user_id"
              :label="`${item.real_name} · ${item.major_field} · ${item.organization || item.school_name || '校外'}`"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="续期天数">
          <el-input-number v-model="reassignForm.due_days" :min="1" :max="180" />
          <span class="field-hint">新截止期取本轮最大截止期与当前时间加续期天数中的较晚者</span>
        </el-form-item>
        <el-form-item label="收回原因">
          <el-input v-model="reassignForm.reason" maxlength="255" placeholder="可选，记录改派原因" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="reassignVisible = false">取消</el-button>
        <el-button type="danger" :loading="reassigning" @click="submitReassign">确认收回改派</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="feedbackVisible" title="发布反馈高校" width="680px" :close-on-click-modal="false">
      <template v-if="selected">
        <el-alert
          type="warning"
          :closable="false"
          show-icon
          :title="`跨轮锁定：expected_round_no = ${selected.current_round_no}；总结与每条专家意见均会再次检查是否含专家实名、机构或原始账号。`"
          class="section-gap"
        />
        <el-form label-position="top">
          <el-form-item label="组长总结反馈" required>
            <el-input
              v-model="feedbackForm.summary_comment"
              type="textarea"
              :rows="5"
              maxlength="8000"
              show-word-limit
              placeholder="写给高校的总结意见，不得出现当轮专家姓名、所属机构、高校或原始账号"
            />
          </el-form-item>
          <el-form-item>
            <el-switch
              v-model="customSanitized"
              active-text="提交人工脱敏副本"
              inactive-text="由服务端自动脱敏"
            />
          </el-form-item>
          <template v-if="customSanitized">
            <article v-for="(opinion, index) in customOpinions" :key="index" class="opinion-editor">
              <el-input v-model="opinion.expert_alias" maxlength="64" placeholder="匿名别名，如 专家A" />
              <el-input
                v-model="opinion.comment"
                type="textarea"
                :rows="2"
                placeholder="脱敏后的专家评语（不得含专家姓名、机构、账号）"
              />
              <el-input
                v-model="opinion.veto_reason"
                placeholder="脱敏后的否决原因（可选）"
              />
            </article>
          </template>
        </el-form>
      </template>
      <template #footer>
        <el-button @click="feedbackVisible = false">取消</el-button>
        <el-button type="primary" :loading="feedbackSubmitting" @click="submitFeedback">
          原子发布反馈
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.filter-title {
  width: 230px;
}

.filter-select,
.filter-small {
  width: 150px;
}

.section-gap {
  margin-bottom: var(--sc-space-md);
}

.drawer-body {
  min-height: 320px;
}

.detail-summary {
  margin-bottom: var(--sc-space-lg);
}

.detail-actions {
  display: flex;
  justify-content: flex-end;
  gap: var(--sc-space-sm);
  margin-bottom: var(--sc-space-lg);
}

.sub-title {
  margin: 24px 0 12px;
  font-size: 15px;
  color: var(--sc-text-primary);
}

.full-width {
  width: 100%;
}

.field-hint {
  margin-left: var(--sc-space-sm);
  color: var(--sc-text-secondary);
  font-size: 12px;
}

.opinion-editor {
  display: grid;
  gap: var(--sc-space-sm);
  padding: var(--sc-space-md);
  margin-bottom: var(--sc-space-sm);
  border: 1px solid var(--sc-border);
  border-radius: var(--sc-radius-md);
  background: var(--sc-bg-subtle);
}
</style>
