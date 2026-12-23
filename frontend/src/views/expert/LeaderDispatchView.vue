<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import PageHeader from '@/components/PageHeader.vue'
import { expertApi, type AvailableExpert, type DispatchPoolItem } from '@/api/expert'
import { ApiRequestError } from '@/utils/http'

const loading = ref(false)
const expertLoading = ref(false)
const dispatching = ref(false)
const dialogVisible = ref(false)
const items = ref<DispatchPoolItem[]>([])
const total = ref(0)
const experts = ref<AvailableExpert[]>([])
const selectedThesis = ref<DispatchPoolItem | null>(null)

const filters = reactive({
  title: '',
  major: '',
  discipline_category: '',
  page: 1,
  page_size: 20,
})

const dispatchForm = reactive<{
  mode: 'auto' | 'manual'
  due_days: number
  auto_count: number
  cross_major: boolean
  expert_user_ids: number[]
}>({
  mode: 'auto',
  due_days: 14,
  auto_count: 2,
  cross_major: false,
  expert_user_ids: [],
})

async function loadPool(): Promise<void> {
  loading.value = true
  try {
    const data = await expertApi.listDispatchPool(filters)
    items.value = data.items
    total.value = data.total
  } finally {
    loading.value = false
  }
}

function search(): void {
  filters.page = 1
  loadPool()
}

function reset(): void {
  filters.title = ''
  filters.major = ''
  filters.discipline_category = ''
  filters.page = 1
  loadPool()
}

async function loadExperts(): Promise<void> {
  if (!selectedThesis.value) return
  expertLoading.value = true
  try {
    const data = await expertApi.listAvailableExperts({
      thesis_id: selectedThesis.value.thesis_id,
      major: selectedThesis.value.major,
      cross_major: dispatchForm.cross_major,
      page_size: 100,
    })
    experts.value = data.items
  } finally {
    expertLoading.value = false
  }
}

async function openDispatch(row: DispatchPoolItem): Promise<void> {
  selectedThesis.value = row
  dispatchForm.mode = 'auto'
  dispatchForm.due_days = 14
  dispatchForm.auto_count = 2
  dispatchForm.cross_major = false
  dispatchForm.expert_user_ids = []
  experts.value = []
  dialogVisible.value = true
  await loadExperts()
}

async function submitDispatch(): Promise<void> {
  if (!selectedThesis.value) return
  if (dispatchForm.mode === 'manual' && dispatchForm.expert_user_ids.length === 0) {
    ElMessage.warning('请至少选择一名评审专家')
    return
  }
  dispatching.value = true
  try {
    const payload =
      dispatchForm.mode === 'auto'
        ? {
            thesis_id: selectedThesis.value.thesis_id,
            dispatch_mode: 'auto' as const,
            auto_count: dispatchForm.auto_count,
            due_days: dispatchForm.due_days,
          }
        : {
            thesis_id: selectedThesis.value.thesis_id,
            dispatch_mode: 'manual' as const,
            expert_user_ids: dispatchForm.expert_user_ids,
            due_days: dispatchForm.due_days,
          }
    const result = await expertApi.dispatch(payload)
    ElMessage.success(`已派发 ${result.target_expert_count} 名专家，截止 ${result.due_at.replace('T', ' ').slice(0, 16)}`)
    dialogVisible.value = false
    await loadPool()
  } catch (error) {
    if (error instanceof ApiRequestError && error.code === 40000 && dispatchForm.mode === 'auto') {
      dispatchForm.mode = 'manual'
      dispatchForm.cross_major = true
      dispatchForm.expert_user_ids = []
      await loadExperts()
      ElMessage.warning('同专业可派专家不足，已切换为手动跨专业选择')
    }
  } finally {
    dispatching.value = false
  }
}

function reviewTypeLabel(value: string): string {
  return value === 'recheck' ? '复审' : '初审'
}

onMounted(loadPool)
</script>

<template>
  <div>
    <PageHeader title="抽取论文派发" subtitle="多组长共享待派发池，自动匹配不足时可切换手动跨专业派发">
      <template #extra>
        <el-button @click="loadPool">刷新</el-button>
      </template>
    </PageHeader>

    <div class="sc-filter-bar">
      <el-input v-model="filters.title" clearable placeholder="论文题目" style="width: 220px" @keyup.enter="search" />
      <el-input v-model="filters.major" clearable placeholder="专业" style="width: 160px" @keyup.enter="search" />
      <el-input
        v-model="filters.discipline_category"
        clearable
        placeholder="学科门类"
        style="width: 160px"
        @keyup.enter="search"
      />
      <div class="sc-filter-actions">
        <el-button type="primary" @click="search">查询</el-button>
        <el-button @click="reset">重置</el-button>
      </div>
    </div>

    <el-table v-loading="loading" :data="items" class="sc-table sc-table--striped" stripe>
      <el-table-column prop="thesis_code" label="论文编号" min-width="140" />
      <el-table-column prop="title" label="论文题目" min-width="260" show-overflow-tooltip />
      <el-table-column prop="school_name" label="高校" min-width="150" />
      <el-table-column prop="college_name" label="学院" min-width="150" />
      <el-table-column prop="major" label="专业" min-width="140" />
      <el-table-column prop="discipline_category" label="学科门类" min-width="120" />
      <el-table-column label="轮次" width="120">
        <template #default="{ row }">{{ reviewTypeLabel(row.review_type) }} · 第 {{ row.round_no }} 轮</template>
      </el-table-column>
      <el-table-column label="操作" width="100" fixed="right">
        <template #default="{ row }">
          <el-button type="primary" link @click="openDispatch(row)">派发</el-button>
        </template>
      </el-table-column>
      <template #empty>
        <el-empty description="暂无待派发论文" />
      </template>
    </el-table>

    <div class="sc-pagination-bar">
      <el-pagination
        v-model:current-page="filters.page"
        v-model:page-size="filters.page_size"
        :total="total"
        layout="total, prev, pager, next"
        @current-change="loadPool"
      />
    </div>

    <el-dialog v-model="dialogVisible" title="派发评审任务" width="860px">
      <div v-if="selectedThesis" class="thesis-summary">
        <div>
          <strong>{{ selectedThesis.title }}</strong>
          <span>{{ selectedThesis.thesis_code }} · {{ selectedThesis.school_name }} · {{ selectedThesis.major }}</span>
        </div>
        <el-tag effect="light" round>{{ selectedThesis.discipline_category }}</el-tag>
      </div>

      <el-form label-position="top">
        <div class="dispatch-settings">
          <el-form-item label="派发方式">
            <el-radio-group v-model="dispatchForm.mode">
              <el-radio-button value="auto">自动匹配</el-radio-button>
              <el-radio-button value="manual">手动选择</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <el-form-item v-if="dispatchForm.mode === 'auto'" label="匹配人数">
            <el-input-number v-model="dispatchForm.auto_count" :min="1" :max="10" />
          </el-form-item>
          <el-form-item label="截止天数">
            <el-input-number v-model="dispatchForm.due_days" :min="1" :max="90" />
          </el-form-item>
          <el-form-item v-if="dispatchForm.mode === 'manual'" label="跨专业选择">
            <el-switch v-model="dispatchForm.cross_major" @change="loadExperts" />
          </el-form-item>
        </div>
      </el-form>

      <div class="available-head">
        <strong>{{ dispatchForm.mode === 'auto' ? '同专业候补专家' : '可选专家（已排除同校与未绑校校内专家）' }}</strong>
        <span v-if="dispatchForm.mode === 'manual'">已选 {{ dispatchForm.expert_user_ids.length }} 人</span>
      </div>
      <el-table v-loading="expertLoading" :data="experts" max-height="320" class="sc-table">
        <el-table-column v-if="dispatchForm.mode === 'manual'" width="52">
          <template #default="{ row }">
            <el-checkbox v-model="dispatchForm.expert_user_ids" :value="row.user_id" />
          </template>
        </el-table-column>
        <el-table-column prop="real_name" label="姓名" width="110" />
        <el-table-column prop="organization" label="所属单位" min-width="180" />
        <el-table-column prop="major_field" label="专业领域" min-width="170" />
        <el-table-column label="类型" width="90">
          <template #default="{ row }">
            <el-tag :type="row.is_external ? 'warning' : 'info'" effect="light" round>
              {{ row.is_external ? '校外' : '校内' }}
            </el-tag>
          </template>
        </el-table-column>
        <template #empty>
          <el-empty :description="dispatchForm.mode === 'auto' ? '暂无同专业候补专家，请切换手动跨专业' : '暂无可用专家'" />
        </template>
      </el-table>

      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="dispatching" @click="submitDispatch">确认派发</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.thesis-summary {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--sc-space-md);
  padding: 14px;
  margin-bottom: var(--sc-space-md);
  background: var(--sc-bg-table-header);
  border-radius: var(--sc-radius-md);
}

.thesis-summary strong,
.thesis-summary span {
  display: block;
}

.thesis-summary span {
  margin-top: 4px;
  color: var(--sc-text-secondary);
  font-size: 13px;
}

.dispatch-settings {
  display: flex;
  flex-wrap: wrap;
  gap: 0 var(--sc-space-lg);
}

.available-head {
  display: flex;
  justify-content: space-between;
  margin-bottom: 8px;
  color: var(--sc-text-secondary);
}
</style>
