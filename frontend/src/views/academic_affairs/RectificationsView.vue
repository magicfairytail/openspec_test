<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { academicAffairsApi, type CollegeItem, type RectificationItem } from '@/api/academicAffairs'
import { ApiRequestError } from '@/utils/http'
import { formatDateTime } from './format'
import { canPreviewRectification } from './logic'

const loading = ref(false)
const colleges = ref<CollegeItem[]>([])
const rows = ref<RectificationItem[]>([])
const total = ref(0)
const query = reactive({
  page: 1,
  page_size: 10,
  status: '' as '' | 'pending' | 'submitted' | 'closed',
  college_id: '' as number | string,
  graduation_year: '' as number | string,
})

const statusLabels: Record<string, string> = { pending: '待学院提交', submitted: '待教务处验收', closed: '验收通过' }
function statusType(status: string): 'success' | 'warning' | 'info' {
  if (status === 'closed') return 'success'
  if (status === 'submitted') return 'warning'
  return 'info'
}

const detailVisible = ref(false)
const detail = ref<RectificationItem | null>(null)
const previewingId = ref<number | null>(null)

const verifyVisible = ref(false)
const verifyTarget = ref<RectificationItem | null>(null)
const verifyForm = reactive({ decision: 'approved' as 'approved' | 'returned', verify_comment: '' })
const verifying = ref(false)

async function loadColleges(): Promise<void> {
  try {
    colleges.value = (await academicAffairsApi.listColleges({ page: 1, page_size: 100 })).items
  } catch { /* 全局提示 */ }
}
async function load(): Promise<void> {
  loading.value = true
  try {
    const data = await academicAffairsApi.rectifications({ ...query })
    rows.value = data.items
    total.value = data.total
  } catch { /* 全局提示 */ } finally { loading.value = false }
}
function search(): void { query.page = 1; void load() }
function resetFilters(): void {
  Object.assign(query, { page: 1, status: '', college_id: '', graduation_year: '' })
  search()
}
function openDetail(row: RectificationItem): void {
  detail.value = row
  detailVisible.value = true
}
async function preview(row: RectificationItem): Promise<void> {
  if (!canPreviewRectification(row.status)) {
    ElMessage.warning(row.status === 'closed' ? '验收已关闭并归档，仅可查看记录' : '学院尚未提交整改论文，暂无可预览的整改稿')
    return
  }
  previewingId.value = row.rectification_id
  try {
    await academicAffairsApi.previewPdf(row.thesis_id, 'rectification_thesis', `整改论文-${row.thesis_code}.pdf`)
  } catch { /* API 已提示缺失或非 PDF */ } finally { previewingId.value = null }
}
function syncDetail(rectificationId: number): void {
  if (!detailVisible.value || detail.value?.rectification_id !== rectificationId) return
  const latest = rows.value.find((item) => item.rectification_id === rectificationId)
  if (latest) detail.value = latest
  else detailVisible.value = false
}
function openVerify(row: RectificationItem): void {
  if (row.status !== 'submitted') return
  verifyTarget.value = row
  Object.assign(verifyForm, { decision: 'approved', verify_comment: '' })
  verifyVisible.value = true
}
async function submitVerify(): Promise<void> {
  const target = verifyTarget.value
  if (!target || verifying.value) return
  const comment = verifyForm.verify_comment.trim()
  if (!comment) {
    ElMessage.warning('请填写验收意见')
    return
  }
  verifying.value = true
  const decision = verifyForm.decision
  try {
    await academicAffairsApi.verifyRectification(target.rectification_id, {
      decision,
      expected_submit_version: target.submit_version,
      verify_comment: comment,
    })
    ElMessage.success(decision === 'approved' ? '整改验收已通过' : '整改已退回学院继续修改')
    verifyVisible.value = false
    await load()
    syncDetail(target.rectification_id)
  } catch (error) {
    // 版本或状态冲突：不自动重试，关闭弹窗并刷新到服务端最新记录。
    if (error instanceof ApiRequestError && error.httpStatus === 409) {
      verifyVisible.value = false
      await load()
      syncDetail(target.rectification_id)
    }
  } finally { verifying.value = false }
}

onMounted(() => { void Promise.all([loadColleges(), load()]) })
</script>

<template>
  <section class="aa-page" aria-label="整改验收管理">
    <header class="aa-heading">
      <div>
        <p class="aa-eyebrow">ACADEMIC AFFAIRS · RECTIFICATION</p>
        <h1>整改验收管理</h1>
        <p>查看学院整改回复与提交版本，核验当前整改论文；验收通过或退回均须填写意见。已关闭记录只读。</p>
      </div>
    </header>

    <el-card shadow="never" class="aa-card">
      <div class="aa-toolbar aa-toolbar-wrap">
        <el-select v-model="query.status" clearable placeholder="全部整改状态" style="width: 170px" @change="search">
          <el-option label="待学院提交" value="pending" />
          <el-option label="待教务处验收" value="submitted" />
          <el-option label="验收通过" value="closed" />
        </el-select>
        <el-select v-model="query.college_id" clearable filterable placeholder="全部学院" style="width: 190px" @change="search">
          <el-option v-for="item in colleges" :key="item.id" :label="item.college_name" :value="item.id" />
        </el-select>
        <el-input v-model.number="query.graduation_year" clearable type="number" placeholder="毕业年份" style="width: 120px" @keyup.enter="search" />
        <el-button type="primary" @click="search">查询</el-button>
        <el-button @click="resetFilters">重置</el-button>
      </div>

      <el-table v-loading="loading" :data="rows" empty-text="当前筛选条件下暂无整改记录" border>
        <el-table-column prop="thesis_code" label="论文编号" width="150" />
        <el-table-column prop="title" label="论文题目" min-width="200" show-overflow-tooltip />
        <el-table-column prop="college_name" label="学院" min-width="140" />
        <el-table-column prop="graduation_year" label="届别" width="76" />
        <el-table-column prop="student_name" label="学生" width="86" />
        <el-table-column label="整改状态" width="130">
          <template #default="{ row }">
            <el-tag :type="statusType(row.status)" effect="plain">{{ statusLabels[row.status] ?? row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="issue_note" label="整改要求" min-width="190" show-overflow-tooltip />
        <el-table-column label="学院回复" min-width="200">
          <template #default="{ row }">
            <span>{{ row.response_note || '—' }}</span>
            <span v-if="row.submitted_at" class="aa-sub">{{ formatDateTime(row.submitted_at) }} · 第 {{ row.submit_version }} 次提交</span>
          </template>
        </el-table-column>
        <el-table-column label="验收意见" min-width="170" show-overflow-tooltip>
          <template #default="{ row }">{{ row.verify_comment || '—' }}</template>
        </el-table-column>
        <el-table-column label="操作" width="220" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openDetail(row)">查看</el-button>
            <el-button v-if="canPreviewRectification(row.status)" link type="primary" :loading="previewingId === row.rectification_id" @click="preview(row)">预览整改稿</el-button>
            <el-button v-if="row.status === 'submitted'" link type="warning" @click="openVerify(row)">验收</el-button>
            <el-tooltip v-else-if="row.status === 'closed'" content="验收已关闭，仅可查看" placement="top">
              <span class="aa-sub" style="display: inline">已归档（只读）</span>
            </el-tooltip>
            <span v-else class="aa-sub" style="display: inline">待学院提交</span>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination
        v-model:current-page="query.page"
        v-model:page-size="query.page_size"
        :total="total"
        layout="total, prev, pager, next"
        class="aa-pagination"
        @current-change="load"
      />
    </el-card>

    <el-drawer v-model="detailVisible" title="整改记录详情" size="720px">
      <div v-if="detail" class="aa-drawer-body">
        <div class="aa-toolbar aa-toolbar-wrap">
          <el-button v-if="canPreviewRectification(detail.status)" type="primary" plain :loading="previewingId === detail.rectification_id" @click="preview(detail)">预览学院当前整改论文</el-button>
          <el-button v-if="detail.status === 'submitted'" type="warning" @click="openVerify(detail)">验收</el-button>
          <span v-if="detail.status === 'pending'" class="aa-sub">学院尚未提交整改稿，提交后才能预览与验收。</span>
          <span v-else-if="detail.status === 'closed'" class="aa-sub">验收已关闭并归档，记录只读，不再提供整改稿预览与验收操作。</span>
        </div>
        <el-descriptions :column="2" border>
          <el-descriptions-item label="论文题目" :span="2">{{ detail.title }}</el-descriptions-item>
          <el-descriptions-item label="论文编号">{{ detail.thesis_code }}</el-descriptions-item>
          <el-descriptions-item label="整改状态">
            <el-tag :type="statusType(detail.status)" effect="plain">{{ statusLabels[detail.status] ?? detail.status }}</el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="学院">{{ detail.college_name }}</el-descriptions-item>
          <el-descriptions-item label="届别 / 学生">{{ detail.graduation_year }} · {{ detail.student_name }}（{{ detail.student_no }}）</el-descriptions-item>
          <el-descriptions-item label="整改要求" :span="2">{{ detail.issue_note }}</el-descriptions-item>
          <el-descriptions-item label="学院回复" :span="2">{{ detail.response_note || '学院尚未填写回复说明' }}</el-descriptions-item>
          <el-descriptions-item label="发起时间">{{ formatDateTime(detail.created_at) }}</el-descriptions-item>
          <el-descriptions-item label="最近提交">{{ formatDateTime(detail.submitted_at) }} · 第 {{ detail.submit_version }} 次提交</el-descriptions-item>
          <el-descriptions-item label="验收意见" :span="2">{{ detail.verify_comment || '尚未填写验收意见' }}</el-descriptions-item>
          <el-descriptions-item label="关闭时间">{{ formatDateTime(detail.closed_at) }}</el-descriptions-item>
        </el-descriptions>
        <el-alert class="aa-alert" type="info" :closable="false" show-icon title="整改稿为学院提交的整改材料，仅供核验，不会替换论文主文档；历史版本不能在此验收。" />
      </div>
    </el-drawer>

    <el-dialog v-model="verifyVisible" title="整改验收" width="540px" :close-on-click-modal="false">
      <template v-if="verifyTarget">
        <el-alert
          :title="`${verifyTarget.thesis_code} · 第 ${verifyTarget.submit_version} 次提交`"
          :description="verifyTarget.response_note || '学院未填写回复说明'"
          type="info"
          :closable="false"
          show-icon
          class="aa-alert"
        />
        <el-descriptions :column="1" border class="aa-alert">
          <el-descriptions-item label="整改要求">{{ verifyTarget.issue_note }}</el-descriptions-item>
          <el-descriptions-item label="提交时间">{{ formatDateTime(verifyTarget.submitted_at) }}</el-descriptions-item>
        </el-descriptions>
        <el-form label-position="top">
          <el-form-item label="验收结论">
            <el-radio-group v-model="verifyForm.decision" :disabled="verifying">
              <el-radio value="approved">通过验收</el-radio>
              <el-radio value="returned">退回继续整改</el-radio>
            </el-radio-group>
          </el-form-item>
          <el-form-item label="验收意见 *">
            <el-input v-model="verifyForm.verify_comment" type="textarea" :rows="4" maxlength="1000" show-word-limit :disabled="verifying" placeholder="通过或退回均须说明依据；退回时请写明需继续整改的问题" />
          </el-form-item>
        </el-form>
        <p class="aa-sub">提交时按当前记录的第 {{ verifyTarget.submit_version }} 次提交版本校验；若学院已重提或记录已被处理，将提示冲突并刷新，不会自动重试。</p>
      </template>
      <template #footer>
        <el-button :disabled="verifying" @click="verifyVisible = false">取消</el-button>
        <el-button type="primary" :loading="verifying" @click="submitVerify">提交验收结论</el-button>
      </template>
    </el-dialog>
  </section>
</template>
