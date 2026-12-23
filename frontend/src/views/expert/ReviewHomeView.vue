<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import PageHeader from '@/components/PageHeader.vue'
import { expertApi, type ExpertAssignmentItem } from '@/api/expert'

const router = useRouter()
const loading = ref(false)
const items = ref<ExpertAssignmentItem[]>([])
const total = ref(0)
const filters = reactive({
  title: '',
  major: '',
  status: '',
  page: 1,
  page_size: 20,
})

const statusMeta: Record<string, { label: string; type: 'info' | 'warning' | 'success' }> = {
  pending: { label: '待评审', type: 'info' },
  draft: { label: '草稿中', type: 'warning' },
  submitted: { label: '已提交', type: 'success' },
}

function statusLabel(value: string): string {
  return statusMeta[value]?.label || value
}

function statusType(value: string): 'info' | 'warning' | 'success' {
  return statusMeta[value]?.type || 'info'
}

function formatTime(value: string | null): string {
  if (!value) return '-'
  return value.replace('T', ' ').slice(0, 16)
}

function reviewTypeLabel(value: string): string {
  return value === 'recheck' ? '复审' : '初审'
}

async function loadAssignments(): Promise<void> {
  loading.value = true
  try {
    const data = await expertApi.listAssignments(filters)
    items.value = data.items
    total.value = data.total
  } finally {
    loading.value = false
  }
}

function search(): void {
  filters.page = 1
  loadAssignments()
}

function reset(): void {
  filters.title = ''
  filters.major = ''
  filters.status = ''
  filters.page = 1
  loadAssignments()
}

function openWorkspace(row: ExpertAssignmentItem): void {
  router.push(`/expert/reviews/${row.assignment_id}`)
}

onMounted(loadAssignments)
</script>

<template>
  <div>
    <PageHeader title="评审主页" subtitle="仅展示本人当前有效任务，双盲任务不显示学校、学院、学生与导师信息">
      <template #extra>
        <el-button @click="loadAssignments">刷新</el-button>
      </template>
    </PageHeader>

    <div class="sc-filter-bar">
      <el-input v-model="filters.title" clearable placeholder="论文题目" style="width: 220px" @keyup.enter="search" />
      <el-input v-model="filters.major" clearable placeholder="专业" style="width: 170px" @keyup.enter="search" />
      <el-select v-model="filters.status" clearable placeholder="任务状态" style="width: 150px">
        <el-option label="待评审" value="pending" />
        <el-option label="草稿中" value="draft" />
        <el-option label="已提交" value="submitted" />
      </el-select>
      <div class="sc-filter-actions">
        <el-button type="primary" @click="search">查询</el-button>
        <el-button @click="reset">重置</el-button>
      </div>
    </div>

    <el-table v-loading="loading" :data="items" class="sc-table sc-table--striped" stripe>
      <el-table-column prop="thesis_code" label="论文编号" min-width="140" />
      <el-table-column prop="title" label="论文题目" min-width="260" show-overflow-tooltip />
      <el-table-column prop="major" label="专业" min-width="140" />
      <el-table-column label="轮次" width="100">
        <template #default="{ row }">{{ reviewTypeLabel(row.review_type) }} · 第 {{ row.round_no }} 轮</template>
      </el-table-column>
      <el-table-column label="状态" width="100">
        <template #default="{ row }">
          <el-tag :type="statusType(row.status)" effect="light" round>{{ statusLabel(row.status) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="截止时间" min-width="150">
        <template #default="{ row }">{{ formatTime(row.due_at) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="120" fixed="right">
        <template #default="{ row }">
          <el-button type="primary" link @click="openWorkspace(row)">
            {{ row.status === 'submitted' ? '查看' : '进入评审' }}
          </el-button>
        </template>
      </el-table-column>
      <template #empty>
        <el-empty description="暂无评审任务" />
      </template>
    </el-table>

    <div class="sc-pagination-bar">
      <el-pagination
        v-model:current-page="filters.page"
        v-model:page-size="filters.page_size"
        :total="total"
        layout="total, prev, pager, next"
        @current-change="loadAssignments"
      />
    </div>
  </div>
</template>
