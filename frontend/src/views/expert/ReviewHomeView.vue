<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import PageHeader from '@/components/PageHeader.vue'
import { expertApi, type ExpertAssignmentItem } from '@/api/expert'

const router = useRouter()
const loading = ref(false)
const error = ref('')
const items = ref<ExpertAssignmentItem[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(10)
const query = reactive({
  title: '',
  major: '',
  status: '',
})

function formatTime(value: string | null): string {
  return value ? value.replace('T', ' ').slice(0, 16) : '—'
}

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const result = await expertApi.listAssignments({
      title: query.title.trim() || undefined,
      major: query.major.trim() || undefined,
      status: query.status || undefined,
      page: page.value,
      page_size: pageSize.value,
    })
    items.value = result.items
    total.value = result.total
  } catch (err) {
    error.value = err instanceof Error ? err.message : '评审任务加载失败'
    items.value = []
  } finally {
    loading.value = false
  }
}

function search(): void {
  page.value = 1
  void load()
}

function reset(): void {
  query.title = ''
  query.major = ''
  query.status = ''
  search()
}

function openWorkspace(row: ExpertAssignmentItem): void {
  if (row.status === 'submitted') {
    ElMessage.info('该任务已正式提交，仅可查看审阅结果')
  }
  void router.push({
    name: 'ExpertReviewWorkspace',
    params: { assignmentId: row.assignment_id },
  })
}

onMounted(() => {
  void load()
})
</script>

<template>
  <div>
    <PageHeader
      title="评审主页"
      subtitle="仅展示本人当前有效任务；高校、学院、学生姓名、学号、导师与查重报告均已隔离"
    />

    <div class="sc-stat-strip">
      <div class="sc-stat-item">
        <span>有效任务</span>
        <span class="sc-stat-value">{{ total }}</span>
      </div>
      <div class="sc-stat-item">
        <span>评审模式</span>
        <strong>匿名双盲</strong>
      </div>
      <div class="sc-stat-item">
        <span>材料范围</span>
        <strong>去元数据主文档 + 盲审附件</strong>
      </div>
    </div>

    <div class="sc-filter-bar">
      <el-input v-model="query.title" clearable placeholder="匿名论文题目" class="filter-title" @keyup.enter="search" />
      <el-input v-model="query.major" clearable placeholder="专业名称" class="filter-major" @keyup.enter="search" />
      <el-select v-model="query.status" clearable placeholder="任务状态" class="filter-status" @change="search">
        <el-option label="待评审" value="pending" />
        <el-option label="已暂存草稿" value="draft" />
        <el-option label="已提交" value="submitted" />
      </el-select>
      <div class="sc-filter-actions">
        <el-button type="primary" @click="search">查询</el-button>
        <el-button @click="reset">重置</el-button>
      </div>
    </div>

    <el-alert v-if="error" type="error" :closable="false" show-icon :title="error" class="section-gap" />

    <el-table v-loading="loading" :data="items" class="sc-table sc-table--striped" border row-key="assignment_id">
      <el-table-column prop="anonymous_code" label="匿名编号" min-width="130" />
      <el-table-column prop="title" label="论文题目" min-width="250" show-overflow-tooltip />
      <el-table-column prop="major" label="评审专业" min-width="140" show-overflow-tooltip />
      <el-table-column prop="discipline_category" label="学科门类" width="120" />
      <el-table-column label="评审类型" width="90">
        <template #default="{ row }">{{ row.review_type === 'recheck' ? '复审' : '初审' }}</template>
      </el-table-column>
      <el-table-column label="任务状态" width="110">
        <template #default="{ row }">
          <el-tag
            :type="row.status === 'submitted' ? 'success' : row.status === 'draft' ? 'warning' : 'primary'"
            effect="light"
            round
          >
            {{ row.status === 'submitted' ? '已提交' : row.status === 'draft' ? '草稿' : '待评审' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="截止时间" min-width="150">
        <template #default="{ row }">{{ formatTime(row.due_at) }}</template>
      </el-table-column>
      <el-table-column label="提交时间" min-width="150">
        <template #default="{ row }">{{ formatTime(row.submitted_at) }}</template>
      </el-table-column>
      <el-table-column label="评分 / 等级" width="130">
        <template #default="{ row }">
          {{ row.is_submitted ? `${row.total_score ?? '—'} / ${row.grade ?? '—'}` : '未提交' }}
        </template>
      </el-table-column>
      <el-table-column label="操作" width="120" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openWorkspace(row)">
            {{ row.status === 'submitted' ? '查看' : '进入评审' }}
          </el-button>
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
        @current-change="load"
        @size-change="search"
      />
    </div>
  </div>
</template>

<style scoped>
.filter-title {
  width: 250px;
}

.filter-major {
  width: 180px;
}

.filter-status {
  width: 140px;
}

.section-gap {
  margin-bottom: var(--sc-space-md);
}
</style>
