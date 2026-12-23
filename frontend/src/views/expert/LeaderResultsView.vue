<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import PageHeader from '@/components/PageHeader.vue'
import {
  expertApi,
  saveBlob,
  type AvailableExpert,
  type LeaderResultDetail,
  type LeaderResultExpert,
  type LeaderResultItem,
} from '@/api/expert'

const loading = ref(false)
const detailLoading = ref(false)
const feedbackSaving = ref(false)
const bundleLoading = ref(false)
const urgeLoadingId = ref<number | null>(null)
const detailVisible = ref(false)
const reassignVisible = ref(false)
const reassignSaving = ref(false)
const reassignExperts = ref<AvailableExpert[]>([])
const items = ref<LeaderResultItem[]>([])
const total = ref(0)
const detail = ref<LeaderResultDetail | null>(null)
const summaryComment = ref('')
const reassignAssignmentId = ref<number | null>(null)

const filters = reactive({
  status: '',
  title: '',
  page: 1,
  page_size: 20,
})

const reassignForm = reactive<{
  new_expert_user_id: number | undefined
  reason: string
  due_days: number
}>({
  new_expert_user_id: undefined,
  reason: '',
  due_days: 7,
})

const feedbackEligible = computed(
  () => detail.value?.thesis.status === 'REVIEWED_PENDING' && !detail.value.thesis.feedback_pushed,
)
const summaryLength = computed(() => summaryComment.value.trim().length)

const statusOptions = [
  { label: '评审中', value: 'REVIEWING' },
  { label: '待组长反馈', value: 'REVIEWED_PENDING' },
  { label: '已通过', value: 'PASSED' },
  { label: '未通过', value: 'FAILED' },
]

function formatTime(value: string | null | undefined): string {
  if (!value) return '-'
  return value.replace('T', ' ').slice(0, 16)
}

function statusLabel(status: string): string {
  return statusOptions.find((item) => item.value === status)?.label || status
}

function assignmentStatusLabel(status: string): string {
  if (status === 'submitted') return '已提交'
  if (status === 'draft') return '草稿中'
  return '待评审'
}

function assignmentStatusType(status: string): 'success' | 'warning' | 'info' {
  if (status === 'submitted') return 'success'
  if (status === 'draft') return 'warning'
  return 'info'
}

function gradeType(grade: string | null): 'success' | 'warning' | 'danger' | 'info' {
  if (grade === 'A' || grade === 'B' || grade === 'C') return 'success'
  if (grade === 'D') return 'danger'
  return 'info'
}

async function loadResults(): Promise<void> {
  loading.value = true
  try {
    const data = await expertApi.listLeaderResults(filters)
    items.value = data.items
    total.value = data.total
  } finally {
    loading.value = false
  }
}

function search(): void {
  filters.page = 1
  loadResults()
}

function reset(): void {
  filters.status = ''
  filters.title = ''
  filters.page = 1
  loadResults()
}

async function loadDetail(thesisId: number): Promise<void> {
  detailLoading.value = true
  try {
    detail.value = await expertApi.getLeaderResult(thesisId)
  } finally {
    detailLoading.value = false
  }
}

async function openDetail(row: LeaderResultItem): Promise<void> {
  summaryComment.value = ''
  detailVisible.value = true
  await loadDetail(row.thesis_id)
}

async function downloadBundle(): Promise<void> {
  if (!detail.value) return
  bundleLoading.value = true
  try {
    const blob = await expertApi.downloadLeaderBundle(detail.value.thesis.thesis_id)
    saveBlob(blob, `${detail.value.thesis.thesis_code}-review.zip`)
    ElMessage.success('论文打包已开始下载')
  } finally {
    bundleLoading.value = false
  }
}

async function urgeExpert(expert: LeaderResultExpert): Promise<void> {
  urgeLoadingId.value = expert.assignment_id
  try {
    await expertApi.urge(expert.assignment_id)
    ElMessage.success(`已向 ${expert.real_name} 发送催办通知`)
  } finally {
    urgeLoadingId.value = null
  }
}

async function openReassign(expert: LeaderResultExpert): Promise<void> {
  if (!detail.value) return
  reassignAssignmentId.value = expert.assignment_id
  reassignForm.new_expert_user_id = undefined
  reassignForm.reason = ''
  reassignForm.due_days = 7
  reassignExperts.value = []
  reassignVisible.value = true
  const data = await expertApi.listAvailableExperts({
    thesis_id: detail.value.thesis.thesis_id,
    cross_major: true,
    page_size: 100,
  })
  const activeIds = new Set(detail.value.experts.map((item) => item.expert_user_id))
  reassignExperts.value = data.items.filter((item) => !activeIds.has(item.user_id))
}

async function submitReassign(): Promise<void> {
  if (!reassignAssignmentId.value || !reassignForm.new_expert_user_id) {
    ElMessage.warning('请选择新的评审专家')
    return
  }
  reassignSaving.value = true
  try {
    await expertApi.reassign(reassignAssignmentId.value, {
      new_expert_user_id: reassignForm.new_expert_user_id,
      reason: reassignForm.reason.trim() || undefined,
      due_days: reassignForm.due_days,
    })
    ElMessage.success('任务已收回并改派')
    reassignVisible.value = false
    if (detail.value) await loadDetail(detail.value.thesis.thesis_id)
    await loadResults()
  } finally {
    reassignSaving.value = false
  }
}

async function submitFeedback(): Promise<void> {
  if (!detail.value) return
  if (!summaryComment.value.trim()) {
    ElMessage.warning('请填写总结反馈')
    return
  }
  feedbackSaving.value = true
  try {
    const result = await expertApi.pushFeedback(detail.value.thesis.thesis_id, {
      expected_round_no: detail.value.thesis.round_no,
      summary_comment: summaryComment.value.trim(),
    })
    ElMessage.success(`反馈已发布，论文结论：${result.thesis_status === 'PASSED' ? '通过' : '未通过'}`)
    summaryComment.value = ''
    await loadDetail(detail.value.thesis.thesis_id)
    await loadResults()
  } finally {
    feedbackSaving.value = false
  }
}

onMounted(loadResults)
</script>

<template>
  <div>
    <PageHeader title="评审结果与反馈" subtitle="多组长协同查看本轮实名明细；对外反馈由服务端生成匿名快照">
      <template #extra>
        <el-button @click="loadResults">刷新</el-button>
      </template>
    </PageHeader>

    <div class="sc-filter-bar">
      <el-input v-model="filters.title" clearable placeholder="论文题目" style="width: 240px" @keyup.enter="search" />
      <el-select v-model="filters.status" clearable placeholder="论文状态" style="width: 160px">
        <el-option v-for="item in statusOptions" :key="item.value" :label="item.label" :value="item.value" />
      </el-select>
      <div class="sc-filter-actions">
        <el-button type="primary" @click="search">查询</el-button>
        <el-button @click="reset">重置</el-button>
      </div>
    </div>

    <el-table v-loading="loading" :data="items" class="sc-table sc-table--striped" stripe>
      <el-table-column prop="thesis_code" label="论文编号" min-width="140" />
      <el-table-column prop="title" label="论文题目" min-width="250" show-overflow-tooltip />
      <el-table-column prop="major" label="专业" min-width="140" />
      <el-table-column label="轮次" width="100">
        <template #default="{ row }">第 {{ row.round_no }} 轮</template>
      </el-table-column>
      <el-table-column label="状态" width="130">
        <template #default="{ row }">
          <el-tag effect="light" round>{{ statusLabel(row.status) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="平均分" width="100">
        <template #default="{ row }">{{ row.avg_score ?? '-' }}</template>
      </el-table-column>
      <el-table-column label="等级" width="90">
        <template #default="{ row }">
          <el-tag v-if="row.final_grade" :type="gradeType(row.final_grade)" effect="light" round>
            {{ row.final_grade }}
          </el-tag>
          <span v-else>-</span>
        </template>
      </el-table-column>
      <el-table-column label="反馈" width="100">
        <template #default="{ row }">
          <el-tag :type="row.feedback_pushed ? 'success' : 'info'" effect="plain" round>
            {{ row.feedback_pushed ? '已发布' : '未发布' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="110" fixed="right">
        <template #default="{ row }">
          <el-button type="primary" link @click="openDetail(row)">查看反馈</el-button>
        </template>
      </el-table-column>
      <template #empty>
        <el-empty description="暂无评审结果" />
      </template>
    </el-table>

    <div class="sc-pagination-bar">
      <el-pagination
        v-model:current-page="filters.page"
        v-model:page-size="filters.page_size"
        :total="total"
        layout="total, prev, pager, next"
        @current-change="loadResults"
      />
    </div>

    <el-dialog v-model="detailVisible" title="本轮评审明细与反馈" width="1040px">
      <div v-loading="detailLoading">
        <template v-if="detail">
          <div class="result-summary">
            <div>
              <strong>{{ detail.thesis.title }}</strong>
              <span>{{ detail.thesis.thesis_code }} · {{ detail.thesis.school_name }} · {{ detail.thesis.major }}</span>
            </div>
            <div class="summary-metrics">
              <el-tag effect="light" round>{{ statusLabel(detail.thesis.status) }}</el-tag>
              <span>平均分 <b>{{ detail.thesis.avg_score ?? '-' }}</b></span>
              <span>等级 <b>{{ detail.thesis.final_grade ?? '-' }}</b></span>
              <span>第 {{ detail.thesis.round_no }} 轮</span>
            </div>
          </div>

          <el-table :data="detail.experts" class="sc-table" max-height="320">
            <el-table-column prop="real_name" label="专家" width="100" />
            <el-table-column prop="organization" label="所属机构" min-width="160" />
            <el-table-column label="账号" min-width="150">
              <template #default="{ row }">
                <div>{{ row.username }}</div>
                <small class="muted">{{ row.phone_masked || '-' }}</small>
              </template>
            </el-table-column>
            <el-table-column label="任务状态" width="100">
              <template #default="{ row }">
                <el-tag :type="assignmentStatusType(row.status)" effect="light" round>
                  {{ assignmentStatusLabel(row.status) }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="评分" width="80">
              <template #default="{ row }">{{ row.record.total_score ?? '-' }}</template>
            </el-table-column>
            <el-table-column label="等级" width="80">
              <template #default="{ row }">{{ row.record.grade ?? '-' }}</template>
            </el-table-column>
            <el-table-column label="评语 / 否决" min-width="210">
              <template #default="{ row }">
                <span v-if="row.record.veto_political || row.record.veto_academic" class="veto-text">
                  {{ row.record.veto_reason || '已一票否决' }}
                </span>
                <span v-else>{{ row.record.comment || '-' }}</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="130" fixed="right">
              <template #default="{ row }">
                <template v-if="row.status !== 'submitted'">
                  <el-button
                    type="primary"
                    link
                    :loading="urgeLoadingId === row.assignment_id"
                    @click="urgeExpert(row)"
                  >
                    催办
                  </el-button>
                  <el-button type="danger" link @click="openReassign(row)">改派</el-button>
                </template>
                <span v-else class="muted">{{ formatTime(row.record.submitted_at) }}</span>
              </template>
            </el-table-column>
          </el-table>

          <div class="feedback-section">
            <div class="section-head">
              <div>
                <strong>定向反馈高校</strong>
                <span>原始评语保持不变，服务端自动脱敏生成匿名专家意见快照。</span>
              </div>
              <el-button :loading="bundleLoading" @click="downloadBundle">下载论文打包</el-button>
            </div>

            <template v-if="feedbackEligible">
              <el-input
                v-model="summaryComment"
                type="textarea"
                :rows="4"
                maxlength="5000"
                show-word-limit
                placeholder="请输入总结反馈。请勿包含当轮专家实名或所属机构。"
              />
              <div class="feedback-actions">
                <span :class="{ invalid: summaryLength === 0 }">当前 {{ summaryLength }} 字</span>
                <el-button type="primary" :loading="feedbackSaving" @click="submitFeedback">发布反馈</el-button>
              </div>
            </template>
            <el-alert
              v-else-if="detail.thesis.feedback_pushed"
              type="success"
              :closable="false"
              show-icon
              title="本轮反馈已发布，原始评审记录与匿名快照已保存。"
            />
            <el-alert
              v-else
              type="info"
              :closable="false"
              show-icon
              title="本轮专家全部提交后，方可发布反馈。"
            />
          </div>
        </template>
      </div>
    </el-dialog>

    <el-dialog v-model="reassignVisible" title="收回并改派" width="520px">
      <el-form label-position="top">
        <el-form-item label="新评审专家">
          <el-select v-model="reassignForm.new_expert_user_id" filterable placeholder="请选择专家" style="width: 100%">
            <el-option
              v-for="item in reassignExperts"
              :key="item.user_id"
              :label="`${item.real_name} · ${item.organization} · ${item.major_field}`"
              :value="item.user_id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="改派原因">
          <el-input v-model="reassignForm.reason" maxlength="255" placeholder="如：原专家超期未提交" />
        </el-form-item>
        <el-form-item label="新截止天数">
          <el-input-number v-model="reassignForm.due_days" :min="1" :max="90" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="reassignVisible = false">取消</el-button>
        <el-button type="primary" :loading="reassignSaving" @click="submitReassign">确认改派</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.result-summary {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--sc-space-md);
  padding: 14px 16px;
  margin-bottom: var(--sc-space-md);
  background: var(--sc-bg-table-header);
  border-radius: var(--sc-radius-md);
}

.result-summary strong,
.result-summary span {
  display: block;
}

.result-summary > div:first-child span {
  margin-top: 4px;
  color: var(--sc-text-secondary);
  font-size: 13px;
}

.summary-metrics {
  display: flex;
  align-items: center;
  gap: var(--sc-space-md);
  white-space: nowrap;
}

.summary-metrics span {
  display: inline;
  color: var(--sc-text-secondary);
  font-size: 13px;
}

.summary-metrics b {
  color: var(--sc-primary);
}

.muted {
  color: var(--sc-text-secondary);
}

.veto-text {
  color: var(--el-color-danger);
}

.feedback-section {
  padding-top: var(--sc-space-lg);
  margin-top: var(--sc-space-lg);
  border-top: 1px solid var(--sc-border);
}

.section-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--sc-space-md);
  margin-bottom: var(--sc-space-md);
}

.section-head strong,
.section-head span {
  display: block;
}

.section-head span {
  margin-top: 4px;
  color: var(--sc-text-secondary);
  font-size: 12px;
}

.feedback-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: var(--sc-space-sm);
  color: var(--sc-text-secondary);
  font-size: 12px;
}

.feedback-actions .invalid {
  color: var(--el-color-danger);
}
</style>
