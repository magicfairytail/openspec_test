<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import PageHeader from '@/components/PageHeader.vue'
import { ApiRequestError } from '@/utils/http'
import { instituteApi, type RubricDetail, type RubricItem, type RubricSavePayload } from '@/api/institute'
import {
  CLINICAL_CATEGORIES,
  DISCIPLINE_CATEGORIES,
  GRADE_PRESETS,
  formatDateTime,
  parseThresholds,
  validateRubricItems,
  validateRubricThresholds,
  type GradePreset,
} from './constants'
import InstituteState from './components/InstituteState.vue'

interface RubricFormState {
  id: number | null
  version: number
  rubric_name: string
  discipline_category: string
  max_score: number
  pass_score: number
  A: number
  B: number
  C: number
  D: number
  is_default: boolean
  items: RubricItem[]
}

const loading = ref(false)
const forbidden = ref(false)
const loadError = ref('')
const items = ref<RubricDetail[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(10)

const query = reactive<{ discipline_category: string; status: number | undefined }>({
  discipline_category: '',
  status: undefined,
})

const formVisible = ref(false)
const formSubmitting = ref(false)
const formError = ref('')

function createDefaultForm(): RubricFormState {
  const preset = GRADE_PRESETS[0]
  return {
    id: null,
    version: 1,
    rubric_name: '',
    discipline_category: '通用本科类',
    max_score: preset.max_score,
    pass_score: preset.pass_score,
    A: preset.thresholds.A,
    B: preset.thresholds.B,
    C: preset.thresholds.C,
    D: preset.thresholds.D,
    is_default: false,
    items: [
      {
        level1_name: '',
        level1_weight: 0,
        level2_name: '',
        level2_description: '',
        max_score: 0,
        sort_order: 0,
      },
    ],
  }
}

const form = reactive<RubricFormState>(createDefaultForm())
const isEdit = computed(() => form.id !== null)
const thresholdsView = computed(() => ({ A: form.A, B: form.B, C: form.C, D: form.D }))
const thresholdCheckMessage = computed(() =>
  validateRubricThresholds({
    max_score: Number(form.max_score),
    pass_score: Number(form.pass_score),
    thresholds: thresholdsView.value,
  }),
)
const itemsCheckMessage = computed(() => validateRubricItems(Number(form.max_score), form.items))
const itemsTotal = computed(() =>
  form.items.reduce((sum, item) => sum + (Number.isFinite(Number(item.max_score)) ? Number(item.max_score) : 0), 0),
)

function thresholdSummary(rubric: RubricDetail): string {
  const parsed = parseThresholds(rubric.grade_thresholds_json)
  if (!parsed) return '未配置'
  return `A ${parsed.A} / B ${parsed.B} / C ${parsed.C} / D ${parsed.D}`
}

function handleLoadError(err: unknown): void {
  if (err instanceof ApiRequestError && (err.code === 40300 || err.httpStatus === 403)) {
    forbidden.value = true
    return
  }
  loadError.value = err instanceof Error ? err.message : '评审模板加载失败'
}

async function fetchRubrics(): Promise<void> {
  loading.value = true
  loadError.value = ''
  try {
    const res = await instituteApi.listRubrics({
      discipline_category: query.discipline_category || undefined,
      status: query.status,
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
  void fetchRubrics()
}

function handleReset(): void {
  query.discipline_category = ''
  query.status = undefined
  page.value = 1
  void fetchRubrics()
}

function handlePageChange(next: number): void {
  page.value = next
  void fetchRubrics()
}

function handlePageSizeChange(size: number): void {
  pageSize.value = size
  page.value = 1
  void fetchRubrics()
}

function applyPreset(preset: GradePreset): void {
  form.max_score = preset.max_score
  form.pass_score = preset.pass_score
  form.A = preset.thresholds.A
  form.B = preset.thresholds.B
  form.C = preset.thresholds.C
  form.D = preset.thresholds.D
}

function syncPassScoreFromC(): void {
  form.pass_score = form.C
}

function openCreate(): void {
  Object.assign(form, createDefaultForm())
  formError.value = ''
  formVisible.value = true
}

function openEdit(row: RubricDetail): void {
  if (row.status !== 1) {
    ElMessage.warning('历史版本只读，请基于当前生效版本修改')
    return
  }
  const parsed = parseThresholds(row.grade_thresholds_json)
  Object.assign(form, {
    id: row.id,
    version: row.version ?? 1,
    rubric_name: row.rubric_name ?? '',
    discipline_category: row.discipline_category ?? '通用本科类',
    max_score: Number(row.max_score),
    pass_score: Number(row.pass_score),
    A: parsed?.A ?? 0,
    B: parsed?.B ?? 0,
    C: parsed?.C ?? 0,
    D: parsed?.D ?? 0,
    is_default: Boolean(row.is_default),
    items: (row.items ?? []).map((item, index) => ({
      level1_name: item.level1_name ?? '',
      level1_weight: Number(item.level1_weight),
      level2_name: item.level2_name ?? '',
      level2_description: item.level2_description ?? '',
      max_score: Number(item.max_score),
      sort_order: item.sort_order ?? index,
    })),
  })
  formError.value = ''
  formVisible.value = true
}

function addItem(): void {
  const last = form.items[form.items.length - 1]
  form.items.push({
    level1_name: last?.level1_name ?? '',
    level1_weight: last?.level1_weight ?? 0,
    level2_name: '',
    level2_description: '',
    max_score: 0,
    sort_order: form.items.length,
  })
}

function removeItem(index: number): void {
  form.items.splice(index, 1)
}

function buildPayload(): RubricSavePayload {
  return {
    rubric_name: form.rubric_name.trim(),
    discipline_category: form.discipline_category,
    max_score: Number(form.max_score),
    pass_score: Number(form.pass_score),
    grade_thresholds_json: {
      A: Number(form.A),
      B: Number(form.B),
      C: Number(form.C),
      D: Number(form.D),
    },
    is_default: form.is_default,
    items: form.items.map((item, index) => ({
      level1_name: item.level1_name.trim(),
      level1_weight: Number(item.level1_weight),
      level2_name: item.level2_name.trim(),
      level2_description: (item.level2_description ?? '').trim(),
      max_score: Number(item.max_score),
      sort_order: index,
    })),
  }
}

async function submitForm(): Promise<void> {
  formError.value = ''
  if (!form.rubric_name.trim()) {
    formError.value = '请填写模板名称'
    return
  }
  if (!form.discipline_category) {
    formError.value = '请选择适用学科门类'
    return
  }
  const thresholdError = validateRubricThresholds({
    max_score: Number(form.max_score),
    pass_score: Number(form.pass_score),
    thresholds: thresholdsView.value,
  })
  if (thresholdError) {
    formError.value = thresholdError
    return
  }
  const itemError = validateRubricItems(Number(form.max_score), form.items)
  if (itemError) {
    formError.value = itemError
    return
  }
  formSubmitting.value = true
  try {
    if (isEdit.value && form.id !== null) {
      const previousVersion = form.version
      const res = await instituteApi.updateRubric(form.id, buildPayload())
      if (res && Number(res.version) > previousVersion) {
        ElMessage.success(`模板已被引用，已自动生成新版本 v${res.version}，原 v${previousVersion} 保留只读`)
      } else {
        ElMessage.success('评审模板已更新')
      }
    } else {
      await instituteApi.createRubric(buildPayload())
      ElMessage.success('评审模板创建成功')
    }
    formVisible.value = false
    await fetchRubrics()
  } catch (err) {
    formError.value = err instanceof Error ? err.message : '模板保存失败，请稍后重试'
  } finally {
    formSubmitting.value = false
  }
}

onMounted(() => {
  void fetchRubrics()
})
</script>

<template>
  <div class="rubrics-view">
    <PageHeader title="评审指标管理" subtitle="不可变版本化评审模板：动态及格线、标准等级阈值与一二级权重校验">
      <template #extra>
        <el-button type="primary" :disabled="forbidden" @click="openCreate">新建评审模板</el-button>
      </template>
    </PageHeader>

    <InstituteState v-if="forbidden" state="forbidden" />

    <template v-else>
      <div class="sc-stat-strip">
        <div class="sc-stat-item">
          <span>模板总数</span>
          <span class="sc-stat-value">{{ total }}</span>
        </div>
        <div class="sc-stat-item">
          <span>及格线约束</span>
          <span class="sc-stat-value">max ≥ A &gt; B &gt; C = pass &gt; D = 0</span>
        </div>
        <div class="sc-stat-item">
          <span>临床医学预设</span>
          <span class="sc-stat-value">9/8/7/5 分制（阈值 9/8/7/0，及格 7）</span>
        </div>
      </div>

      <div class="sc-filter-bar">
        <el-select
          v-model="query.discipline_category"
          placeholder="全部学科门类"
          clearable
          filterable
          class="filter-discipline"
          @change="handleSearch"
        >
          <el-option v-for="category in DISCIPLINE_CATEGORIES" :key="category" :label="category" :value="category" />
        </el-select>
        <el-select v-model="query.status" placeholder="全部状态" clearable class="filter-status" @change="handleSearch">
          <el-option label="启用" :value="1" />
          <el-option label="停用（历史只读）" :value="0" />
        </el-select>
        <div class="sc-filter-actions">
          <el-button type="primary" @click="handleSearch">查询</el-button>
          <el-button @click="handleReset">重置</el-button>
        </div>
      </div>

      <InstituteState v-if="loading && !items.length" state="loading" message="正在加载评审模板…" />
      <InstituteState
        v-else-if="loadError && !items.length"
        state="error"
        title="评审模板加载失败"
        :message="loadError"
        @retry="fetchRubrics"
      />
      <InstituteState v-else-if="!loading && !items.length" state="empty" description="暂无评审模板，请新建模板并配置指标" />

      <template v-else>
        <el-table v-loading="loading" :data="items" class="sc-table sc-table--striped" border row-key="id">
          <el-table-column prop="rubric_name" label="模板名称" min-width="170" show-overflow-tooltip />
          <el-table-column prop="discipline_category" label="适用学科" min-width="120" show-overflow-tooltip />
          <el-table-column label="版本" width="90">
            <template #default="{ row }">
              <el-tag type="primary" effect="light" round>v{{ row.version }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="总分" width="90">
            <template #default="{ row }">{{ row.max_score }}</template>
          </el-table-column>
          <el-table-column label="及格线 pass_score" width="140">
            <template #default="{ row }">
              <span class="pass-score">{{ row.pass_score }}</span>
            </template>
          </el-table-column>
          <el-table-column label="grade_thresholds_json" min-width="210">
            <template #default="{ row }">{{ thresholdSummary(row) }}</template>
          </el-table-column>
          <el-table-column label="指标项" width="90">
            <template #default="{ row }">{{ row.items?.length ?? 0 }} 项</template>
          </el-table-column>
          <el-table-column label="默认/状态" width="180">
            <template #default="{ row }">
              <el-tag v-if="row.is_default" type="primary" effect="light" round class="mr-tag">默认</el-tag>
              <el-tag :type="row.status === 1 ? 'success' : 'info'" effect="light" round>
                {{ row.status === 1 ? '启用' : '历史停用（只读）' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="更新时间" min-width="150">
            <template #default="{ row }">{{ formatDateTime(row.updated_at || row.created_at) }}</template>
          </el-table-column>
          <el-table-column label="操作" width="120" fixed="right">
            <template #default="{ row }">
              <el-tooltip
                :disabled="row.status === 1"
                content="历史版本只读，请基于当前生效版本修改"
                placement="top"
              >
                <span>
                  <el-button link type="primary" :disabled="row.status !== 1" @click="openEdit(row)">
                    {{ row.status === 1 ? '配置 / 编辑' : '历史只读' }}
                  </el-button>
                </span>
              </el-tooltip>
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

    <el-dialog
      v-model="formVisible"
      :title="isEdit ? `编辑评审模板（当前 v${form.version}）` : '新建评审模板'"
      width="900px"
      top="5vh"
      destroy-on-close
      :close-on-click-modal="false"
    >
      <el-alert
        v-if="isEdit"
        type="info"
        :closable="false"
        show-icon
        class="dialog-alert"
        title="已被历史评审任务引用的模板保存修改时，将自动克隆为 version + 1 新版本（新版本默认生效；未修改“默认模板”时继承旧版默认设置）并停用旧版本，保留旧版本只读证据"
      />
      <el-alert v-if="formError" type="error" :closable="false" show-icon :title="formError" class="dialog-alert" />

      <el-form label-width="130px">
        <div class="form-grid">
          <el-form-item label="模板名称" required>
            <el-input v-model="form.rubric_name" maxlength="128" placeholder="如：本科毕业论文通用评议指标" />
          </el-form-item>
          <el-form-item label="适用学科门类" required>
            <el-select v-model="form.discipline_category" filterable allow-create class="full-width">
              <el-option v-for="category in DISCIPLINE_CATEGORIES" :key="category" :label="category" :value="category" />
              <el-option v-for="category in CLINICAL_CATEGORIES" :key="category" :label="category" :value="category" />
            </el-select>
          </el-form-item>
          <el-form-item label="默认模板">
            <el-switch v-model="form.is_default" />
          </el-form-item>
        </div>

        <el-form-item label="分值预设">
          <div class="preset-row">
            <el-button
              v-for="preset in GRADE_PRESETS"
              :key="preset.key"
              :type="form.A === preset.thresholds.A && form.max_score === preset.max_score ? 'primary' : 'default'"
              plain
              @click="applyPreset(preset)"
            >
              {{ preset.label }}
            </el-button>
            <span
              v-if="CLINICAL_CATEGORIES.includes(form.discipline_category) || form.discipline_category === '医学'"
              class="field-hint"
            >
              当前学科支持临床医学/护理学 9/8/7/5 分制（阈值 9/8/7/0、及格线 7）
            </span>
          </div>
        </el-form-item>

        <div class="form-grid threshold-grid">
          <el-form-item label="模板总分 max_score" required>
            <el-input-number v-model="form.max_score" :min="1" :precision="2" :step="1" controls-position="right" />
          </el-form-item>
          <el-form-item label="A 等级阈值" required>
            <el-input-number v-model="form.A" :min="0" :precision="2" controls-position="right" />
          </el-form-item>
          <el-form-item label="B 等级阈值" required>
            <el-input-number v-model="form.B" :min="0" :precision="2" controls-position="right" />
          </el-form-item>
          <el-form-item label="C 等级阈值" required>
            <el-input-number
              v-model="form.C"
              :min="0"
              :precision="2"
              controls-position="right"
              @change="syncPassScoreFromC"
            />
          </el-form-item>
          <el-form-item label="D 等级阈值" required>
            <el-input-number v-model="form.D" :min="0" :precision="2" controls-position="right" />
          </el-form-item>
          <el-form-item label="及格线 pass_score" required>
            <el-input :model-value="String(form.pass_score)" disabled />
            <span class="field-hint">等于 C 等级阈值</span>
          </el-form-item>
        </div>
        <el-alert
          v-if="thresholdCheckMessage"
          type="warning"
          :closable="false"
          show-icon
          class="inline-alert"
          :title="thresholdCheckMessage"
        />

        <el-divider content-position="left">一级 / 二级评审指标（一级权重 = 下属二级满分之和）</el-divider>
        <el-alert
          v-if="itemsCheckMessage"
          type="warning"
          :closable="false"
          show-icon
          class="inline-alert"
          :title="itemsCheckMessage"
        />
        <el-table :data="form.items" class="sc-table items-table" border size="small">
          <el-table-column label="一级指标名称" min-width="140">
            <template #default="{ row }">
              <el-input v-model="row.level1_name" placeholder="如：选题与综述" />
            </template>
          </el-table-column>
          <el-table-column label="一级权重" width="120">
            <template #default="{ row }">
              <el-input-number v-model="row.level1_weight" :min="0" :precision="2" :controls="false" class="full-width" />
            </template>
          </el-table-column>
          <el-table-column label="二级指标（评议要素）" min-width="170">
            <template #default="{ row }">
              <el-input v-model="row.level2_name" placeholder="如：选题价值" />
            </template>
          </el-table-column>
          <el-table-column label="要素说明" min-width="190">
            <template #default="{ row }">
              <el-input v-model="row.level2_description" placeholder="评议要素说明（可选）" />
            </template>
          </el-table-column>
          <el-table-column label="二级满分" width="120">
            <template #default="{ row }">
              <el-input-number v-model="row.max_score" :min="0" :precision="2" :controls="false" class="full-width" />
            </template>
          </el-table-column>
          <el-table-column label="操作" width="76" fixed="right">
            <template #default="{ $index }">
              <el-button link type="danger" :disabled="form.items.length <= 1" @click="removeItem($index)">
                删除
              </el-button>
            </template>
          </el-table-column>
        </el-table>
        <div class="items-footer">
          <el-button type="primary" plain size="small" @click="addItem">新增二级指标</el-button>
          <span class="items-summary">
            当前二级满分合计 {{ itemsTotal.toFixed(2) }} / 模板总分 {{ Number(form.max_score).toFixed(2) }}
          </span>
        </div>
      </el-form>

      <template #footer>
        <el-button @click="formVisible = false">取消</el-button>
        <el-button type="primary" :loading="formSubmitting" @click="submitForm">
          {{ isEdit ? '保存（引用后自动升版）' : '创建模板' }}
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.filter-discipline {
  width: 200px;
}

.filter-status {
  width: 180px;
}

.pass-score {
  color: var(--sc-primary);
  font-weight: 600;
}

.mr-tag {
  margin-right: var(--sc-space-xs);
}

.dialog-alert {
  margin-bottom: var(--sc-space-md);
}

.inline-alert {
  margin-bottom: var(--sc-space-md);
}

.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  column-gap: var(--sc-space-lg);
}

.threshold-grid {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.preset-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sc-space-sm);
}

.full-width {
  width: 100%;
}

.field-hint {
  margin-left: var(--sc-space-xs);
  font-size: 12px;
  color: var(--sc-text-secondary);
}

.items-table {
  margin-top: var(--sc-space-xs);
}

.items-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: var(--sc-space-sm);
}

.items-summary {
  font-size: 13px;
  color: var(--sc-text-secondary);
}
</style>
