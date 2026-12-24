<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { academicAffairsApi, type BatchApproveItem, type CollegeItem, type ThesisAuditItem } from '@/api/academicAffairs'
import { ApiRequestError } from '@/utils/http'
import { formatDateTime } from './format'
import { shouldRefreshAfterConflict } from './logic'

const loading = ref(false)
const items = ref<ThesisAuditItem[]>([])
const total = ref(0)
const colleges = ref<CollegeItem[]>([])
const selectedRows = ref<ThesisAuditItem[]>([])
const tableRef = ref<{ clearSelection: () => void }>()
const query = reactive({ page: 1, page_size: 10, graduation_year: '' as number | string, college_id: '' as number | string, discipline_category: '', keyword: '' })
const approveVisible = ref(false)
const anonymityVerified = ref(false)
const submitting = ref(false)
const batchErrors = ref<string[]>([])

async function load(): Promise<void> {
  loading.value = true
  try {
    const data = await academicAffairsApi.auditQueue(query)
    items.value = data.items
    total.value = data.total
  } catch { items.value = [] } finally { loading.value = false }
}
function search(): void { query.page = 1; clearSelection(); void load() }
function resetFilters(): void {
  Object.assign(query, { page: 1, graduation_year: '', college_id: '', discipline_category: '', keyword: '' })
  search()
}
function onSelectionChange(rows: ThesisAuditItem[]): void { selectedRows.value = rows }
function clearSelection(): void {
  selectedRows.value = []
  tableRef.value?.clearSelection()
}
function openApprove(): void {
  if (selectedRows.value.length === 0) return
  anonymityVerified.value = false
  batchErrors.value = []
  approveVisible.value = true
}
async function approveSelected(): Promise<void> {
  if (submitting.value || selectedRows.value.length === 0) return
  if (!anonymityVerified.value) { ElMessage.warning('请先逐项确认匿名合规'); return }
  const payload: BatchApproveItem[] = selectedRows.value.map((row) => ({ thesis_id: row.thesis_id, expected_submission_version: row.submission_version }))
  submitting.value = true
  batchErrors.value = []
  try {
    const result = await academicAffairsApi.batchApprove(payload, true)
    ElMessage.success(`已通过 ${result.approved_count} 篇论文，已上报评估院并通知评估院管理员`)
    approveVisible.value = false
    clearSelection()
    await load()
  } catch (error) {
    const message = error instanceof Error ? error.message : '批量通过失败，请稍后重试'
    batchErrors.value = [message]
    const detail = (error as { data?: unknown }).data
    if (Array.isArray(detail)) batchErrors.value = detail.map((item) => typeof item === 'string' ? item : JSON.stringify(item))
    // 整批失败不产生部分成功，但本地列表可能已过期：立即按服务端刷新，清空勾选，禁止用旧版本自动重试。
    batchErrors.value.push('本批次未通过（整批不生效）；列表已按服务端刷新，请关闭后重新核对最新状态与提交版本。')
    anonymityVerified.value = false
    clearSelection()
    await load()
  } finally { submitting.value = false }
}
async function returnThesis(row: ThesisAuditItem): Promise<void> {
  let reason: string
  try {
    const result = await ElMessageBox.prompt('退回后将通知论文上传者，可修改材料后重新提交。请填写明确的退回原因。', `退回论文 ${row.thesis_code}`, {
      confirmButtonText: '确认退回', cancelButtonText: '取消', inputType: 'textarea', inputPlaceholder: '填写退回原因',
      inputPattern: /\S/, inputErrorMessage: '退回原因不能为空',
    })
    reason = result.value.trim()
  } catch { return /* 用户取消弹窗 */ }
  try {
    await academicAffairsApi.returnThesis(row.thesis_id, reason)
    ElMessage.success('论文已退回学院')
    clearSelection()
    await load()
  } catch (error) {
    // 并发退回/批通过后到者返回 409：禁止自动重试；清空勾选并按服务端刷新真实队列。
    if (error instanceof ApiRequestError && shouldRefreshAfterConflict(error.httpStatus)) {
      clearSelection()
      await load()
    }
    // 其它错误由全局拦截器提示，保持当前列表等待用户处理。
  }
}
async function preview(row: ThesisAuditItem, role: 'main_thesis' | 'plagiarism_report'): Promise<void> {
  const label = role === 'main_thesis' ? '论文正文' : '查重报告'
  try { await academicAffairsApi.previewPdf(row.thesis_id, role, `${row.thesis_code}-${label}.pdf`) } catch { /* API 已提示 */ }
}
async function download(row: ThesisAuditItem): Promise<void> {
  try { await academicAffairsApi.downloadBundle(row.thesis_id, `校审材料-${row.thesis_code}.zip`) } catch { /* API 已提示 */ }
}

onMounted(async () => {
  // 学院筛选包含已停用学院，避免停用后无法查看其历史待审/记录。
  try { colleges.value = (await academicAffairsApi.listColleges({ page: 1, page_size: 100 })).items } catch { /* 全局提示 */ }
  await load()
})
</script>

<template>
  <section class="aa-page" aria-label="校级论文审核">
    <header class="aa-heading">
      <div><p class="aa-eyebrow">ACADEMIC AFFAIRS · QUALITY GATE</p><h1>校级论文审核</h1><p>审核学院提交的论文材料。通过前须逐篇核对匿名合规；版本冲突时整批不通过。</p></div>
    </header>
    <el-card shadow="never" class="aa-card">
      <div class="aa-toolbar aa-toolbar-wrap">
        <el-input v-model.number="query.graduation_year" clearable type="number" placeholder="毕业年份" style="width: 120px" @keyup.enter="search" />
        <el-select v-model="query.college_id" clearable filterable placeholder="全部学院" style="width: 190px" @change="search"><el-option v-for="item in colleges" :key="item.id" :label="item.college_name" :value="item.id" /></el-select>
        <el-input v-model="query.discipline_category" clearable placeholder="学科门类" style="width: 140px" @keyup.enter="search" />
        <el-input v-model="query.keyword" clearable placeholder="论文编号 / 标题 / 学生" style="width: 220px" @keyup.enter="search" />
        <el-button type="primary" @click="search">查询</el-button><el-button @click="resetFilters">重置</el-button>
        <span class="aa-spacer" />
        <el-button type="success" :disabled="selectedRows.length === 0" @click="openApprove">批量通过（{{ selectedRows.length }}）</el-button>
      </div>
      <el-alert title="批量操作只作用于本页已勾选的论文；翻页或重新查询后需重新选择。提交时会校验每篇论文的提交版本。" type="info" :closable="false" show-icon class="aa-alert" />
      <el-table ref="tableRef" v-loading="loading" :data="items" row-key="thesis_id" empty-text="暂无待审核论文" border @selection-change="onSelectionChange">
        <el-table-column type="selection" width="46" />
        <el-table-column prop="thesis_code" label="论文编号" width="150" />
        <el-table-column prop="title" label="论文题目" min-width="205" show-overflow-tooltip />
        <el-table-column prop="college_name" label="学院" min-width="130" />
        <el-table-column prop="graduation_year" label="届别" width="74" />
        <el-table-column label="学生 / 学号" width="150"><template #default="{ row }">{{ row.student_name }}<span class="aa-sub">{{ row.student_no }}</span></template></el-table-column>
        <el-table-column prop="supervisor" label="指导教师" width="100" />
        <el-table-column label="查重率" width="88"><template #default="{ row }">{{ row.plagiarism_rate === null ? '—' : `${row.plagiarism_rate}%` }}</template></el-table-column>
        <el-table-column label="提交" width="150"><template #default="{ row }">v{{ row.submission_version }}<span class="aa-sub">{{ formatDateTime(row.submitted_at) }}</span></template></el-table-column>
        <el-table-column label="材料" width="190"><template #default="{ row }">
          <el-button v-if="row.last_submitted_main_file_id" link type="primary" @click="preview(row, 'main_thesis')">正文预览</el-button>
          <el-button v-if="row.last_submitted_plagiarism_file_id" link type="primary" @click="preview(row, 'plagiarism_report')">查重预览</el-button>
          <el-button v-if="row.last_submitted_main_file_id && row.last_submitted_plagiarism_file_id" link type="primary" @click="download(row)">下载材料包</el-button>
        </template></el-table-column>
        <el-table-column label="操作" width="90" fixed="right"><template #default="{ row }"><el-button link type="danger" @click="returnThesis(row)">退回</el-button></template></el-table-column>
      </el-table>
      <el-pagination v-model:current-page="query.page" v-model:page-size="query.page_size" :total="total" layout="total, prev, pager, next" class="aa-pagination" @current-change="load" />
    </el-card>

    <el-dialog v-model="approveVisible" title="确认批量通过" width="640px" :close-on-click-modal="false">
      <el-alert title="通过后，所辖范围内的论文将提交至省评估院；无法在此处撤销。" type="warning" :closable="false" show-icon class="aa-alert" />
      <el-table :data="selectedRows" size="small" border max-height="280">
        <el-table-column prop="thesis_code" label="论文编号" width="140" />
        <el-table-column prop="title" label="论文题目" min-width="190" show-overflow-tooltip />
        <el-table-column prop="college_name" label="学院" min-width="120" />
        <el-table-column label="提交版本" width="88"><template #default="{ row }">v{{ row.submission_version }}</template></el-table-column>
      </el-table>
      <el-checkbox v-model="anonymityVerified" class="aa-alert">我已逐篇核对：论文正文、查重报告及附件中的作者、导师、学校等身份信息均已按要求匿名处理。</el-checkbox>
      <el-alert v-for="(message, index) in batchErrors" :key="index" :title="message" type="error" :closable="false" show-icon class="aa-alert" />
      <template #footer>
        <el-button @click="approveVisible = false">取消</el-button>
        <el-button type="success" :loading="submitting" :disabled="!anonymityVerified || selectedRows.length === 0" @click="approveSelected">确认通过 {{ selectedRows.length }} 篇</el-button>
      </template>
    </el-dialog>
  </section>
</template>
