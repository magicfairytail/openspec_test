<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import PageHeader from '@/components/PageHeader.vue'
import { ApiRequestError } from '@/utils/http'
import {
  expertApi,
  type AvailableExpert,
  type DispatchPoolItem,
  type DispatchPoolQuery,
} from '@/api/expert'

const loading = ref(false)
const error = ref('')
const items = ref<DispatchPoolItem[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(10)
const filters = reactive<DispatchPoolQuery>({
  title: '',
  major: '',
  discipline_category: '',
})

const dialogVisible = ref(false)
const dispatching = ref(false)
const currentThesis = ref<DispatchPoolItem | null>(null)
const dispatchForm = reactive<{
  dispatch_mode: 'auto' | 'manual'
  auto_count: number
  due_days: number
  expert_user_ids: number[]
}>({
  dispatch_mode: 'auto',
  auto_count: 2,
  due_days: 14,
  expert_user_ids: [],
})
const manualCrossMajor = ref(true)
const expertsLoading = ref(false)
const availableExperts = ref<AvailableExpert[]>([])
const fallbackVisible = ref(false)
const fallbackMessage = ref('')
const fallbackAvailableCount = ref(0)

const availableCount = computed(() => {
  if (dispatchForm.dispatch_mode === 'manual') return dispatchForm.expert_user_ids.length
  return dispatchForm.auto_count
})

function formatTime(value: string | null): string {
  return value ? value.replace('T', ' ').slice(0, 16) : '—'
}

async function loadPool(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const result = await expertApi.listDispatchPool({
      ...filters,
      page: page.value,
      page_size: pageSize.value,
    })
    items.value = result.items
    total.value = result.total
  } catch (err) {
    error.value = err instanceof Error ? err.message : '待派发池加载失败'
    items.value = []
  } finally {
    loading.value = false
  }
}

function search(): void {
  page.value = 1
  void loadPool()
}

function reset(): void {
  filters.title = ''
  filters.major = ''
  filters.discipline_category = ''
  search()
}

function openDispatch(row: DispatchPoolItem): void {
  currentThesis.value = row
  dispatchForm.dispatch_mode = 'auto'
  dispatchForm.auto_count = 2
  dispatchForm.due_days = 14
  dispatchForm.expert_user_ids = []
  manualCrossMajor.value = true
  fallbackVisible.value = false
  fallbackMessage.value = ''
  availableExperts.value = []
  dialogVisible.value = true
}

async function loadExperts(): Promise<void> {
  if (!currentThesis.value) return
  expertsLoading.value = true
  try {
    const result = await expertApi.listAvailableExperts({
      thesis_id: currentThesis.value.thesis_id,
      major: manualCrossMajor.value ? undefined : currentThesis.value.major,
      cross_major: manualCrossMajor.value,
      page: 1,
      page_size: 100,
    })
    availableExperts.value = result.items
  } finally {
    expertsLoading.value = false
  }
}

async function switchToManualCrossMajor(): Promise<void> {
  dispatchForm.dispatch_mode = 'manual'
  manualCrossMajor.value = true
  fallbackVisible.value = false
  dispatchForm.expert_user_ids = []
  await loadExperts()
  ElMessage.info('已切换为手动跨专业选择：已排除同校与未绑校的校内专家')
}

function onModeChange(mode: string | number | boolean | undefined): void {
  if (mode === 'manual') {
    void loadExperts()
  }
}

async function submitDispatch(): Promise<void> {
  if (!currentThesis.value) return
  if (dispatchForm.dispatch_mode === 'manual' && !dispatchForm.expert_user_ids.length) {
    ElMessage.warning('请至少选择一位可用专家')
    return
  }
  dispatching.value = true
  fallbackVisible.value = false
  try {
    const result = await expertApi.dispatchThesis({
      thesis_id: currentThesis.value.thesis_id,
      dispatch_mode: dispatchForm.dispatch_mode,
      auto_count: dispatchForm.dispatch_mode === 'auto' ? dispatchForm.auto_count : undefined,
      expert_user_ids:
        dispatchForm.dispatch_mode === 'manual'
          ? dispatchForm.expert_user_ids
          : undefined,
      due_days: dispatchForm.due_days,
    })
    ElMessage.success(
      `派发成功：第 ${result.round_no} 轮，共 ${result.target_expert_count} 位专家，截止 ${formatTime(result.due_at)}`,
    )
    dialogVisible.value = false
    await loadPool()
  } catch (err) {
    if (err instanceof ApiRequestError && err.httpStatus === 400) {
      const data = (err.data || {}) as {
        available_count?: number
        fallback_mode?: string
      }
      fallbackVisible.value = true
      fallbackAvailableCount.value = data.available_count ?? 0
      fallbackMessage.value = err.message
    }
  } finally {
    dispatching.value = false
  }
}

onMounted(() => {
  void loadPool()
})
</script>

<template>
  <div>
    <PageHeader
      title="抽取论文推送"
      subtitle="所有启用组长共享待派发池；派发自动锁定学科模板版本、截止期并强制同校回避"
    />

    <div class="sc-stat-strip">
      <div class="sc-stat-item">
        <span>待派发论文</span>
        <span class="sc-stat-value">{{ total }}</span>
      </div>
      <div class="sc-stat-item">
        <span>默认目标</span>
        <strong>2 位专家</strong>
      </div>
      <div class="sc-stat-item">
        <span>默认截止</span>
        <strong>14 天</strong>
      </div>
    </div>

    <div class="sc-filter-bar">
      <el-input v-model="filters.title" clearable placeholder="论文题目" class="filter-title" @keyup.enter="search" />
      <el-input v-model="filters.major" clearable placeholder="专业" class="filter-major" @keyup.enter="search" />
      <el-input
        v-model="filters.discipline_category"
        clearable
        placeholder="学科门类"
        class="filter-category"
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
      <el-table-column prop="title" label="论文题目" min-width="250" show-overflow-tooltip />
      <el-table-column prop="school_name" label="高校" min-width="170" show-overflow-tooltip />
      <el-table-column prop="major" label="专业" min-width="140" show-overflow-tooltip />
      <el-table-column prop="discipline_category" label="学科门类" width="120" />
      <el-table-column label="轮次 / 类型" width="120">
        <template #default="{ row }">
          第 {{ row.round_no }} 轮 · {{ row.review_type === 'recheck' ? '复审' : '初审' }}
        </template>
      </el-table-column>
      <el-table-column label="上报时间" min-width="150">
        <template #default="{ row }">{{ formatTime(row.submitted_at) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="130" fixed="right">
        <template #default="{ row }">
          <el-button type="primary" link @click="openDispatch(row)">推送专家</el-button>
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
        @current-change="loadPool"
        @size-change="search"
      />
    </div>

    <el-dialog
      v-model="dialogVisible"
      title="抽取论文推送"
      width="720px"
      :close-on-click-modal="false"
      destroy-on-close
    >
      <template v-if="currentThesis">
        <el-descriptions :column="2" border class="thesis-summary">
          <el-descriptions-item label="论文">{{ currentThesis.title }}</el-descriptions-item>
          <el-descriptions-item label="高校">{{ currentThesis.school_name }}</el-descriptions-item>
          <el-descriptions-item label="专业">{{ currentThesis.major }}</el-descriptions-item>
          <el-descriptions-item label="学科门类">{{ currentThesis.discipline_category }}</el-descriptions-item>
        </el-descriptions>

        <el-alert
          v-if="fallbackVisible"
          type="warning"
          :closable="false"
          show-icon
          :title="`自动推送专家不足：${fallbackMessage}`"
          :description="`同专业且非同校仅 ${fallbackAvailableCount} 人。可切换为手动跨专业选择，同校回避仍强制生效。`"
          class="section-gap"
        >
          <template #default>
            <el-button type="warning" plain size="small" @click="switchToManualCrossMajor">
              一键切换手动跨专业派发
            </el-button>
          </template>
        </el-alert>

        <el-form label-width="110px">
          <el-form-item label="推送方式">
            <el-radio-group v-model="dispatchForm.dispatch_mode" @change="onModeChange">
              <el-radio-button value="auto">自动匹配</el-radio-button>
              <el-radio-button value="manual">手动选择</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <el-form-item v-if="dispatchForm.dispatch_mode === 'auto'" label="目标人数">
            <el-input-number v-model="dispatchForm.auto_count" :min="1" :max="20" />
            <span class="field-hint">按专业匹配，过滤同校与未绑校的校内专家</span>
          </el-form-item>
          <el-form-item label="截止天数">
            <el-input-number v-model="dispatchForm.due_days" :min="1" :max="180" />
            <span class="field-hint">到期后可在评审结果页催办或收回改派</span>
          </el-form-item>
          <template v-if="dispatchForm.dispatch_mode === 'manual'">
            <el-form-item label="跨专业选择">
              <el-switch
                v-model="manualCrossMajor"
                active-text="允许跨专业（仍强制同校回避）"
                inactive-text="仅同专业"
                @change="loadExperts"
              />
            </el-form-item>
            <el-form-item label="选择专家" required>
              <el-select
                v-model="dispatchForm.expert_user_ids"
                multiple
                filterable
                collapse-tags
                collapse-tags-tooltip
                :loading="expertsLoading"
                placeholder="请选择非同校专家"
                class="full-width"
              >
                <el-option
                  v-for="item in availableExperts"
                  :key="item.user_id"
                  :value="item.user_id"
                  :label="`${item.real_name} · ${item.major_field} · ${item.organization || item.school_name || '校外'}`"
                />
              </el-select>
              <div class="field-hint">候选 {{ availableExperts.length }} 人；同校或未绑定高校的校内专家已自动过滤。</div>
            </el-form-item>
          </template>
        </el-form>
      </template>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="dispatching" @click="submitDispatch">
          确认派发 {{ availableCount }} 人
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.filter-title {
  width: 240px;
}

.filter-major,
.filter-category {
  width: 160px;
}

.section-gap {
  margin-bottom: var(--sc-space-md);
}

.thesis-summary {
  margin-bottom: var(--sc-space-lg);
}

.field-hint {
  margin-left: var(--sc-space-sm);
  color: var(--sc-text-secondary);
  font-size: 12px;
}

.full-width {
  width: 100%;
}
</style>
