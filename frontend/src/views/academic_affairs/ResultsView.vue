<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { academicAffairsApi, type CollegeItem, type ResultSummary, type SchoolThesisResultDetail, type SchoolThesisResultItem } from '@/api/academicAffairs'
import { ThesisStatus } from '@/types/enums'
import { formatBooleanFlag, formatDateTime, formatNullable, formatPassed, thesisStatusLabel } from './format'
import { canPreviewResultFile } from './logic'

const loading = ref(false)
const detailLoading = ref(false)
const colleges = ref<CollegeItem[]>([])
const results = ref<SchoolThesisResultItem[]>([])
const total = ref(0)
const summary = ref<ResultSummary | null>(null)
const query = reactive({ page: 1, page_size: 10, graduation_year: '' as number | string, college_id: '' as number | string, discipline_category: '', status: '' as ThesisStatus | '', keyword: '' })
const detailVisible = ref(false)
const detail = ref<SchoolThesisResultDetail | null>(null)
// 完整 14 态筛选，文案复用后端权威枚举口径。
const statusOptions: Array<{ value: ThesisStatus; label: string }> = Object.values(ThesisStatus)
  .map((value) => ({ value, label: thesisStatusLabel(value) }))
const statusColors: Record<string, 'success' | 'warning' | 'danger' | 'info' | 'primary'> = {
  PASSED: 'success', RECTIFIED_CLOSED: 'success', FAILED: 'danger', RECTIFYING: 'warning',
  RECHECK_APPLIED: 'warning', RECTIFIED: 'primary', REVIEWING: 'primary', SAMPLED: 'primary',
}
const rectificationLabels: Record<string, string> = { pending: '待学院提交', submitted: '待教务处验收', closed: '验收通过' }

function filterParams(): { graduation_year?: number | string; college_id?: number | string; discipline_category?: string } {
  return { graduation_year: query.graduation_year, college_id: query.college_id, discipline_category: query.discipline_category }
}
async function loadSummary(): Promise<void> {
  try { summary.value = await academicAffairsApi.summary(filterParams()) } catch { /* 全局提示 */ }
}
async function loadResults(): Promise<void> {
  loading.value = true
  try {
    const data = await academicAffairsApi.results({ ...query })
    results.value = data.items
    total.value = data.total
  } catch { /* 全局提示 */ } finally { loading.value = false }
}
function search(): void { query.page = 1; void Promise.all([loadSummary(), loadResults()]) }
function resetFilters(): void {
  Object.assign(query, { page: 1, graduation_year: '', college_id: '', discipline_category: '', status: '', keyword: '' })
  search()
}
async function openDetail(id: number): Promise<void> {
  detailVisible.value = true
  detailLoading.value = true
  detail.value = null
  try { detail.value = await academicAffairsApi.detail(id) } catch { detailVisible.value = false } finally { detailLoading.value = false }
}
async function refreshDetailAndList(): Promise<void> {
  await Promise.all([loadSummary(), loadResults()])
  if (detail.value) await openDetail(detail.value.thesis_id)
}
async function exportPdf(item: SchoolThesisResultItem | SchoolThesisResultDetail): Promise<void> {
  try { await academicAffairsApi.exportPdf(item.thesis_id, `评议报告-${item.thesis_code}.pdf`); ElMessage.success('评议报告已导出') } catch { /* API 已提示 */ }
}
async function previewFile(id: number, role: string, name: string): Promise<void> {
  // 文件名由 API 统一保证只带一个 .pdf 后缀，已存在 .pdf 时不再重复拼接。
  try { await academicAffairsApi.previewPdf(id, role, name) } catch { /* API 已提示 */ }
}
async function requestRecheck(item: SchoolThesisResultItem | SchoolThesisResultDetail): Promise<void> {
  try {
    const result = await ElMessageBox.prompt('每篇论文仅可申请一次复审；提交后将进入省评估院审批。请填写申请理由。', '申请复审', {
      confirmButtonText: '提交复审申请', cancelButtonText: '取消', inputPlaceholder: '填写需要复审的具体理由', inputPattern: /\S/, inputErrorMessage: '申请理由不能为空',
    })
    await academicAffairsApi.requestRecheck(item.thesis_id, result.value.trim())
    ElMessage.success('复审申请已提交')
    await refreshDetailAndList()
  } catch { /* 取消或全局提示 */ }
}
async function issueRectification(item: SchoolThesisResultItem | SchoolThesisResultDetail): Promise<void> {
  try {
    const result = await ElMessageBox.prompt('下发后学院端将收到整改通知，并需提交整改材料。请写明需要整改的问题。', '下发整改通知', {
      confirmButtonText: '确认下发', cancelButtonText: '取消', inputType: 'textarea', inputPlaceholder: '填写具体整改问题及要求', inputPattern: /\S/, inputErrorMessage: '整改要求不能为空',
    })
    await academicAffairsApi.issueRectification(item.thesis_id, result.value.trim())
    ElMessage.success('整改通知已下发')
    await refreshDetailAndList()
  } catch { /* 取消或全局提示 */ }
}
onMounted(async () => {
  // 学院筛选包含已停用学院，便于回溯其历史抽检结果。
  try { colleges.value = (await academicAffairsApi.listColleges({ page: 1, page_size: 100 })).items } catch { /* 全局提示 */ }
  await Promise.all([loadSummary(), loadResults()])
})
</script>

<template>
  <section class="aa-page" aria-label="全校抽检结果">
    <header class="aa-heading">
      <div><p class="aa-eyebrow">ACADEMIC AFFAIRS · OUTCOMES</p><h1>全校抽检结果</h1><p>按当前筛选范围汇总；进入详情可查看已发布评议、复审记录与整改历史。</p></div>
    </header>
        <div class="aa-summary-grid" aria-label="结果统计">
          <div class="aa-stat"><span>草稿</span><strong>{{ summary?.draft_total ?? '—' }}</strong></div>
          <div class="aa-stat"><span>已提交（非草稿）</span><strong>{{ summary?.submitted_to_school_total ?? '—' }}</strong></div>
          <div class="aa-stat"><span>已上报评估院</span><strong>{{ summary?.submitted_to_institute_total ?? '—' }}</strong></div>
          <div class="aa-stat"><span>已抽中</span><strong>{{ summary?.sampled_total ?? '—' }}</strong></div>
          <div class="aa-stat"><span>未抽中</span><strong>{{ summary?.not_sampled_total ?? '—' }}</strong></div>
          <div class="aa-stat"><span>已发布评审结果</span><strong>{{ summary?.reviewed_total ?? '—' }}</strong></div>
          <div class="aa-stat"><span>复审进行中</span><strong>{{ summary?.rechecking_total ?? '—' }}</strong></div>
        </div>
        <el-card shadow="never" class="aa-card">
          <div class="aa-toolbar aa-toolbar-wrap">
            <el-input v-model.number="query.graduation_year" clearable type="number" placeholder="毕业年份" style="width: 120px" @keyup.enter="search" />
            <el-select v-model="query.college_id" clearable filterable placeholder="全部学院" style="width: 190px" @change="search"><el-option v-for="item in colleges" :key="item.id" :label="item.college_name" :value="item.id" /></el-select>
            <el-select v-model="query.status" clearable placeholder="全部状态" style="width: 160px" @change="search"><el-option v-for="item in statusOptions" :key="item.value" :label="item.label" :value="item.value" /></el-select>
            <el-input v-model="query.discipline_category" clearable placeholder="学科门类" style="width: 140px" @keyup.enter="search" />
            <el-input v-model="query.keyword" clearable placeholder="论文编号 / 标题 / 学生" style="width: 220px" @keyup.enter="search" />
            <el-button type="primary" @click="search">查询</el-button><el-button @click="resetFilters">重置</el-button>
          </div>
          <el-table v-loading="loading" :data="results" empty-text="当前筛选条件下无论文" border>
            <el-table-column prop="thesis_code" label="论文编号" width="150" />
            <el-table-column label="论文题目" min-width="230"><template #default="{ row }"><el-button link type="primary" class="aa-title-link" @click="openDetail(row.thesis_id)">{{ row.title }}</el-button></template></el-table-column>
            <el-table-column prop="college_name" label="学院" min-width="140" />
            <el-table-column prop="graduation_year" label="届别" width="78" />
            <el-table-column prop="student_name" label="学生" width="90" />
            <el-table-column label="状态" width="140"><template #default="{ row }"><el-tag :type="statusColors[row.status] ?? 'info'" effect="plain">{{ thesisStatusLabel(row.status) }}</el-tag></template></el-table-column>
            <el-table-column label="最近评议" min-width="150"><template #default="{ row }"><template v-if="row.latest_feedback"><span>{{ row.latest_feedback.grade_label || row.latest_feedback.grade || '—' }}</span><span class="aa-sub">均分 {{ row.latest_feedback.avg_score ?? '—' }} · 第 {{ row.latest_feedback.round_no }} 轮</span></template><span v-else class="aa-sub">尚未发布</span></template></el-table-column>
            <el-table-column label="操作" width="160" fixed="right"><template #default="{ row }"><el-button link type="primary" @click="openDetail(row.thesis_id)">查看详情</el-button><el-button v-if="row.latest_feedback" link type="primary" @click="exportPdf(row)">导出报告</el-button></template></el-table-column>
          </el-table>
          <el-pagination v-model:current-page="query.page" v-model:page-size="query.page_size" :total="total" layout="total, prev, pager, next" class="aa-pagination" @current-change="loadResults" />
        </el-card>
    <el-drawer v-model="detailVisible" title="论文评议与过程档案" size="760px">
      <div v-loading="detailLoading" class="aa-drawer-body">
        <template v-if="detail">
          <div class="aa-toolbar aa-toolbar-wrap">
            <el-button v-if="detail.latest_feedback" type="primary" @click="exportPdf(detail)">导出评议报告 PDF</el-button>
            <el-button v-if="detail.status === 'FAILED' && detail.recheck_requests.length === 0" type="warning" plain @click="requestRecheck(detail)">申请复审</el-button>
            <el-button v-if="detail.status === 'FAILED'" type="danger" plain @click="issueRectification(detail)">下发整改通知</el-button>
          </div>
          <el-descriptions :column="2" border class="aa-alert">
            <el-descriptions-item label="论文题目" :span="2">{{ detail.title }}</el-descriptions-item>
            <el-descriptions-item label="论文编号">{{ detail.thesis_code }}</el-descriptions-item>
            <el-descriptions-item label="当前状态"><el-tag :type="statusColors[detail.status] ?? 'info'">{{ thesisStatusLabel(detail.status) }}</el-tag></el-descriptions-item>
            <el-descriptions-item label="学院">{{ detail.college_name }}</el-descriptions-item>
            <el-descriptions-item label="届别 / 学科门类">{{ detail.graduation_year }} · {{ detail.discipline_category }}</el-descriptions-item>
            <el-descriptions-item label="专业">{{ detail.major }}</el-descriptions-item>
            <el-descriptions-item label="学生 / 学号">{{ detail.student_name }} · {{ detail.student_no }}</el-descriptions-item>
            <el-descriptions-item label="指导教师">{{ detail.supervisor }}</el-descriptions-item>
            <el-descriptions-item label="评审类型 / 提交版本">{{ detail.review_type === 'recheck' ? '复审评审' : '初次评审' }} · v{{ detail.submission_version }}</el-descriptions-item>
          </el-descriptions>

          <h3>最新已发布评议</h3>
          <el-empty v-if="!detail.latest_feedback" description="当前没有已发布的评议结果" :image-size="64" />
          <template v-else>
            <el-card shadow="never" class="aa-feedback-card">
              <p class="aa-feedback-comment">{{ detail.latest_feedback.summary_comment || '本次评议未填写综合意见' }}</p>
              <p class="aa-sub">第 {{ detail.latest_feedback.round_no }} 轮 · 均分 {{ detail.latest_feedback.avg_score ?? '—' }} · {{ detail.latest_feedback.grade_label || detail.latest_feedback.grade || '未评级' }} · 结论 {{ formatPassed(detail.latest_feedback.is_passed) }} · 发布时间 {{ formatDateTime(detail.latest_feedback.published_at) }}</p>
            </el-card>
            <div v-for="(opinion, index) in detail.latest_feedback.expert_opinions" :key="index" class="aa-opinion">
              <el-descriptions :title="opinion.expert_alias || `匿名专家 ${index + 1}`" :column="2" border size="small" class="aa-opinion-fields">
                <el-descriptions-item label="专家匿名标识">{{ formatNullable(opinion.expert_alias) }}</el-descriptions-item>
                <el-descriptions-item label="总分">{{ formatNullable(opinion.total_score) }}</el-descriptions-item>
                <el-descriptions-item label="等级代码">{{ formatNullable(opinion.grade) }}</el-descriptions-item>
                <el-descriptions-item label="等级说明">{{ formatNullable(opinion.grade_label) }}</el-descriptions-item>
                <el-descriptions-item label="是否通过">{{ formatPassed(opinion.is_passed) }}</el-descriptions-item>
                <el-descriptions-item label="一票否决">{{ formatBooleanFlag(opinion.veto_triggered) }}</el-descriptions-item>
                <el-descriptions-item label="否决原因" :span="2">{{ formatNullable(opinion.veto_reason, '—') }}</el-descriptions-item>
                <el-descriptions-item label="专家评语" :span="2">{{ formatNullable(opinion.comment, '未填写评语') }}</el-descriptions-item>
              </el-descriptions>
            </div>
          </template>

          <h3>材料文件</h3>
          <el-table :data="detail.files" size="small" border empty-text="暂无文件记录">
            <el-table-column prop="original_name" label="文件名" min-width="190" />
            <el-table-column prop="file_role" label="材料角色" width="130" />
            <el-table-column prop="version" label="版本" width="70" />
            <el-table-column label="操作" width="100"><template #default="{ row }"><el-button v-if="canPreviewResultFile(detail.status, row, detail.rectifications)" link type="primary" @click="previewFile(detail.thesis_id, row.file_role, row.original_name)">预览</el-button></template></el-table-column>
          </el-table>
          <p class="aa-sub">在线预览仅开放后端允许的送审锚定材料：待教务处审核的当前主稿/查重报告，或待验收的当前整改稿；其余文件与已归档状态只读查看。</p>

          <h3>已发布历史与复审</h3>
          <el-empty v-if="detail.published_feedback_history.length === 0 && detail.recheck_requests.length === 0" description="暂无历史评议或复审申请" :image-size="56" />
          <div v-for="feedback in detail.published_feedback_history" :key="`fb-${feedback.round_no}`" class="aa-history-item"><strong>第 {{ feedback.round_no }} 轮已发布评议</strong><span>{{ formatDateTime(feedback.published_at) }} · 均分 {{ feedback.avg_score ?? '—' }} · {{ feedback.grade_label || feedback.grade || '—' }}</span></div>
          <div v-for="item in detail.recheck_requests" :key="`rc-${item.id}`" class="aa-history-item"><strong>复审申请 · {{ item.status }}</strong><span>{{ formatDateTime(item.created_at) }} · 理由：{{ item.reason }}</span><span v-if="item.decision_comment" class="aa-sub">决定：{{ item.decision_comment }}</span></div>

          <h3>整改记录</h3>
          <el-empty v-if="detail.rectifications.length === 0" description="暂无整改记录" :image-size="56" />
          <div v-for="item in detail.rectifications" :key="`rt-${item.id}`" class="aa-history-item">
            <strong>{{ rectificationLabels[item.status] ?? item.status }} · 提交 v{{ item.submit_version }}</strong>
            <span>问题：{{ item.issue_note }}</span><span v-if="item.response_note">学院反馈：{{ item.response_note }}</span><span v-if="item.verify_comment" class="aa-sub">验收意见：{{ item.verify_comment }}</span>
          </div>
        </template>
      </div>
    </el-drawer>

  </section>
</template>
