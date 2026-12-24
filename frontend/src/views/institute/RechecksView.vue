<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import PageHeader from '@/components/PageHeader.vue'
import StatusTag from '@/components/StatusTag.vue'
import { ApiRequestError } from '@/utils/http'
import { instituteApi, type DecideRecheckResult, type RecheckItem } from '@/api/institute'
import { formatDateTime } from './constants'
import InstituteState from './components/InstituteState.vue'

const loading = ref(false)
const forbidden = ref(false)
const loadError = ref('')
const items = ref<RecheckItem[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(10)

const query = reactive<{ status: string; keyword: string; school_id: number | undefined }>({
  status: '',
  keyword: '',
  school_id: undefined,
})

const decideVisible = ref(false)
const activeRecheck = ref<RecheckItem | null>(null)
const decision = ref<'approved' | 'rejected'>('approved')
const decisionComment = ref('')
const decideSubmitting = ref(false)
const decideError = ref('')

function recheckStatusLabel(status: string): string {
  if (status === 'pending') return '待审批'
  if (status === 'approved') return '已批准'
  if (status === 'rejected') return '已驳回'
  return status
}

function recheckStatusType(status: string): 'warning' | 'success' | 'danger' | 'info' {
  if (status === 'pending') return 'warning'
  if (status === 'approved') return 'success'
  if (status === 'rejected') return 'danger'
  return 'info'
}

function reviewTypeLabel(type: string | undefined): string {
  if (type === 'recheck') return '复审'
  if (type === 'initial') return '初审'
  return '—'
}

function thesisTitle(row: RecheckItem): string {
  return row.thesis_title || row.title || '—'
}

function handleLoadError(err: unknown): void {
  if (err instanceof ApiRequestError && (err.code === 40300 || err.httpStatus === 403)) {
    forbidden.value = true
    return
  }
  loadError.value = err instanceof Error ? err.message : '复审申请加载失败'
}

async function fetchRechecks(): Promise<void> {
  loading.value = true
  loadError.value = ''
  try {
    const res = await instituteApi.listRechecks({
      status: query.status || undefined,
      keyword: query.keyword.trim() || undefined,
      school_id: query.school_id ? Number(query.school_id) : undefined,
      page: page.value,
      page_size: pageSize.value,
    })
    items.value = res.items ?? []
    total.value = res.total ?? 0
    forbidden.value = false
  } catch (err) {
    handleLoadError(err)
    items.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
}

function handleSearch(): void {
  page.value = 1
  void fetchRechecks()
}

function handleReset(): void {
  query.status = ''
  query.keyword = ''
  query.school_id = undefined
  page.value = 1
  void fetchRechecks()
}

function handlePageChange(next: number): void {
  page.value = next
  void fetchRechecks()
}

function handlePageSizeChange(size: number): void {
  pageSize.value = size
  page.value = 1
  void fetchRechecks()
}

function openDecide(row: RecheckItem): void {
  activeRecheck.value = row
  decision.value = 'approved'
  decisionComment.value = ''
  decideError.value = ''
  decideVisible.value = true
}

async function submitDecision(): Promise<void> {
  if (!activeRecheck.value) return
  if (!decisionComment.value.trim()) {
    decideError.value = '请填写审批意见 decision_comment'
    return
  }
  decideSubmitting.value = true
  decideError.value = ''
  try {
    const res: DecideRecheckResult = await instituteApi.decideRecheck(activeRecheck.value.id, {
      decision: decision.value,
      decision_comment: decisionComment.value.trim(),
    })
    const actionLabel = res.status === 'approved' ? '已批准复审' : '已驳回复审'
    ElMessage.success(
      `${actionLabel}：论文状态 ${res.thesis_status}，评审类型 ${reviewTypeLabel(res.review_type)}，累计复审次数 ${res.recheck_count}`,
    )
    decideVisible.value = false
    await fetchRechecks()
  } catch (err) {
    decideError.value = err instanceof Error ? err.message : '复审审批提交失败，请稍后重试'
  } finally {
    decideSubmitting.value = false
  }
}

onMounted(() => {
  void fetchRechecks()
})
</script>

<template>
  <div class="rechecks-view">
    <PageHeader title="复审审批管理" subtitle="审批高校教务处提交的复审申请：批准保持已发布轮次不变并进入复审，驳回不退还申请额度" />

    <InstituteState v-if="forbidden" state="forbidden" />

    <template v-else>
      <div class="sc-stat-strip">
        <div class="sc-stat-item">
          <span>复审申请总数</span>
          <span class="sc-stat-value">{{ total }}</span>
        </div>
        <div class="sc-stat-item">
          <span>复审额度规则</span>
          <span class="sc-stat-value">每篇限申 1 次</span>
        </div>
        <div class="sc-stat-item">
          <span>驳回处理</span>
          <span class="sc-stat-value">不退还额度 · 恢复未通过</span>
        </div>
      </div>

      <div class="sc-filter-bar">
        <el-select v-model="query.status" placeholder="全部审批状态" clearable class="filter-status" @change="handleSearch">
          <el-option label="待审批" value="pending" />
          <el-option label="已批准" value="approved" />
          <el-option label="已驳回" value="rejected" />
        </el-select>
        <el-input
          v-model="query.keyword"
          placeholder="论文编号 / 题目 / 高校关键词"
          clearable
          class="filter-keyword"
          @keyup.enter="handleSearch"
        />
        <el-input-number
          v-model="query.school_id"
          :min="1"
          :precision="0"
          :controls="false"
          placeholder="高校 ID"
          class="filter-school"
        />
        <div class="sc-filter-actions">
          <el-button type="primary" @click="handleSearch">查询</el-button>
          <el-button @click="handleReset">重置</el-button>
        </div>
      </div>

      <InstituteState v-if="loading && !items.length" state="loading" message="正在加载复审申请…" />
      <InstituteState
        v-else-if="loadError && !items.length"
        state="error"
        title="复审申请加载失败"
        :message="loadError"
        @retry="fetchRechecks"
      />
      <InstituteState v-else-if="!loading && !items.length" state="empty" description="暂无符合条件的复审申请" />

      <template v-else>
        <el-table v-loading="loading" :data="items" class="sc-table sc-table--striped" border row-key="id">
          <el-table-column prop="id" label="复审单号" width="100" />
          <el-table-column label="论文编号" min-width="130">
            <template #default="{ row }">{{ row.thesis_code || `#${row.thesis_id}` }}</template>
          </el-table-column>
          <el-table-column label="论文题目" min-width="200" show-overflow-tooltip>
            <template #default="{ row }">{{ thesisTitle(row) }}</template>
          </el-table-column>
          <el-table-column prop="school_name" label="申请高校" min-width="150" show-overflow-tooltip>
            <template #default="{ row }">{{ row.school_name || '—' }}</template>
          </el-table-column>
          <el-table-column prop="reason" label="申请理由" min-width="200" show-overflow-tooltip>
            <template #default="{ row }">{{ row.reason }}</template>
          </el-table-column>
          <el-table-column label="已用复审次数" width="120">
            <template #default="{ row }">{{ row.recheck_count ?? '—' }}</template>
          </el-table-column>
          <el-table-column label="当前论文状态" width="150">
            <template #default="{ row }">
              <StatusTag v-if="row.thesis_status" :status="row.thesis_status" />
              <span v-else>—</span>
            </template>
          </el-table-column>
          <el-table-column label="审批状态" width="100">
            <template #default="{ row }">
              <el-tag :type="recheckStatusType(row.status)" effect="light" round>
                {{ recheckStatusLabel(row.status) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="申请时间" min-width="150">
            <template #default="{ row }">{{ formatDateTime(row.created_at) }}</template>
          </el-table-column>
          <el-table-column label="操作" width="110" fixed="right">
            <template #default="{ row }">
              <el-button v-if="row.status === 'pending'" link type="primary" @click="openDecide(row)">
                审批
              </el-button>
              <span v-else class="decided-text">{{ formatDateTime(row.decided_at) }}</span>
            </template>
          </el-table-column>
        </el-table>

        <div class="sc-pagination-bar">
          <el-pagination
            :current-page="page"
            :page-size="pageSize"
            :page-sizes="[10, 20, 50]"
            :total="total"
            layout="total, sizes, prev, pager, next, jumper"
            @current-change="handlePageChange"
            @size-change="handlePageSizeChange"
          />
        </div>
      </template>
    </template>

    <el-dialog v-model="decideVisible" title="复审申请审批" width="640px" :close-on-click-modal="false">
      <template v-if="activeRecheck">
        <div class="detail-card">
          <div class="detail-row">
            <span class="detail-label">论文</span>
            <span class="detail-value">
              {{ activeRecheck.thesis_code || `#${activeRecheck.thesis_id}` }} · {{ thesisTitle(activeRecheck) }}
            </span>
          </div>
          <div class="detail-row">
            <span class="detail-label">申请高校</span>
            <span class="detail-value">{{ activeRecheck.school_name || '—' }}</span>
          </div>
          <div class="detail-row">
            <span class="detail-label">申请理由</span>
            <span class="detail-value">{{ activeRecheck.reason }}</span>
          </div>
          <div class="detail-row">
            <span class="detail-label">已用次数</span>
            <span class="detail-value">{{ activeRecheck.recheck_count ?? '—' }} 次（驳回不退还）</span>
          </div>
        </div>

        <el-alert v-if="decideError" type="error" :closable="false" show-icon :title="decideError" class="dialog-alert" />
        <el-form label-width="96px" class="decide-form">
          <el-form-item label="审批结论" required>
            <el-radio-group v-model="decision">
              <el-radio value="approved">批准复审</el-radio>
              <el-radio value="rejected">驳回复审</el-radio>
            </el-radio-group>
          </el-form-item>
          <el-form-item label="审批说明">
            <ul class="rule-list">
              <li v-if="decision === 'approved'">
                保持 feedback_version 不变（复审统一使用 round_no = feedback_version + 1），review_type 置为复审、feedback_pushed 重置为 false，论文回到「已抽中待派发」并通知教务处与专家组组长。
              </li>
              <li v-else>
                论文恢复为「未通过」，保持 recheck_count 不变（不退还申请额度），并通知教务处转入整改。
              </li>
            </ul>
          </el-form-item>
          <el-form-item label="审批意见" required>
            <el-input
              v-model="decisionComment"
              type="textarea"
              :rows="4"
              maxlength="500"
              show-word-limit
              placeholder="请填写审批意见，将同步给申请高校"
            />
          </el-form-item>
        </el-form>
      </template>
      <template #footer>
        <el-button @click="decideVisible = false">取消</el-button>
        <el-button type="primary" :loading="decideSubmitting" @click="submitDecision">
          {{ decision === 'approved' ? '确认批准' : '确认驳回' }}
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.filter-status {
  width: 170px;
}

.filter-keyword {
  width: 240px;
}

.filter-school {
  width: 130px;
}

.decided-text {
  font-size: 12px;
  color: var(--sc-text-secondary);
}

.detail-card {
  padding: var(--sc-space-md);
  margin-bottom: var(--sc-space-md);
  background-color: var(--sc-bg-subtle);
  border: 1px solid var(--sc-border);
  border-radius: var(--sc-radius-lg);
}

.detail-row {
  display: flex;
  gap: var(--sc-space-sm);
  padding: 4px 0;
  font-size: 14px;
  line-height: 1.6;
}

.detail-label {
  flex-shrink: 0;
  width: 72px;
  color: var(--sc-text-secondary);
}

.detail-value {
  color: var(--sc-text-primary);
  word-break: break-word;
}

.dialog-alert {
  margin-bottom: var(--sc-space-md);
}

.rule-list {
  margin: 0;
  padding-left: 18px;
  font-size: 13px;
  line-height: 1.7;
  color: var(--sc-text-regular);
}
</style>
