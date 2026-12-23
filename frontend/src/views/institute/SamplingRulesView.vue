<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import PageHeader from '@/components/PageHeader.vue'
import StatusTag from '@/components/StatusTag.vue'
import { ApiRequestError } from '@/utils/http'
import {
  instituteApi,
  type BatchThesisItem,
  type GenerateBatchResult,
  type SamplingBatchItem,
  type SamplingRuleDetail,
} from '@/api/institute'
import { CITY_LABEL_MAP, SICHUAN_CITIES, formatDateTime } from './constants'
import InstituteState from './components/InstituteState.vue'

/* ---------- 抽检规则 ---------- */
const ruleLoading = ref(false)
const ruleForbidden = ref(false)
const ruleError = ref('')
const ruleSaving = ref(false)
const rule = ref<SamplingRuleDetail | null>(null)
const ruleForm = reactive({
  rule_name: '',
  sample_ratio: 10 as number | undefined,
  region_filter: '',
  school_filter: '',
  major_filter: '',
})

/* ---------- 生成批次 ---------- */
const graduationYear = ref<number | undefined>(new Date().getFullYear())
const generating = ref(false)
const generateError = ref('')
const generateResult = ref<GenerateBatchResult | null>(null)

/* ---------- 批次列表 ---------- */
const batchesLoading = ref(false)
const batchesError = ref('')
const batches = ref<SamplingBatchItem[]>([])
const batchesTotal = ref(0)
const batchPage = ref(1)
const batchPageSize = ref(10)
const batchQuery = reactive<{ graduation_year: number | undefined; status: string }>({
  graduation_year: undefined,
  status: '',
})

/* ---------- 批次明细抽屉 ---------- */
const drawerVisible = ref(false)
const activeBatch = ref<SamplingBatchItem | null>(null)
const drawerItems = ref<BatchThesisItem[]>([])
const drawerTotal = ref(0)
const drawerPage = ref(1)
const drawerPageSize = ref(10)
const drawerOutcome = ref('')
const drawerLoading = ref(false)
const drawerError = ref('')

/* ---------- 作废弹窗 ---------- */
const voidVisible = ref(false)
const voidTarget = ref<SamplingBatchItem | null>(null)
const voidReason = ref('')
const voidSubmitting = ref(false)
const voidError = ref('')

const closingId = ref<number | null>(null)

function isForbiddenError(err: unknown): boolean {
  return err instanceof ApiRequestError && (err.code === 40300 || err.httpStatus === 403)
}

function batchStatusLabel(status: string): string {
  if (status === 'active') return '进行中'
  if (status === 'closed') return '已结批'
  if (status === 'voided') return '已作废'
  return status
}

function batchStatusType(status: string): 'primary' | 'success' | 'info' | 'danger' | 'warning' {
  if (status === 'active') return 'primary'
  if (status === 'closed') return 'success'
  if (status === 'voided') return 'danger'
  return 'info'
}

function outcomeLabel(outcome: string): string {
  return outcome === 'sampled' ? '已抽中' : outcome === 'not_sampled' ? '未抽中' : outcome
}

function thesisTitle(row: BatchThesisItem): string {
  return row.title || row.thesis_title || '—'
}

/* ---------- 规则加载与保存 ---------- */
function populateRuleForm(detail: SamplingRuleDetail | null): void {
  ruleForm.rule_name = detail?.rule_name ?? ''
  ruleForm.sample_ratio = detail ? Number(detail.sample_ratio) : 10
  ruleForm.region_filter = detail?.region_filter ?? ''
  ruleForm.school_filter = detail?.school_filter ?? ''
  ruleForm.major_filter = detail?.major_filter ?? ''
}

async function fetchRule(): Promise<void> {
  ruleLoading.value = true
  ruleError.value = ''
  try {
    const detail = await instituteApi.getSamplingRule()
    rule.value = detail
    populateRuleForm(detail)
    ruleForbidden.value = false
  } catch (err) {
    if (isForbiddenError(err)) {
      ruleForbidden.value = true
      return
    }
    ruleError.value = err instanceof Error ? err.message : '抽检规则加载失败'
  } finally {
    ruleLoading.value = false
  }
}

async function saveRule(): Promise<void> {
  const ratio = Number(ruleForm.sample_ratio)
  if (ruleForm.sample_ratio === undefined || ruleForm.sample_ratio === null || !Number.isFinite(ratio)) {
    ElMessage.warning('请填写抽取比例 sample_ratio')
    return
  }
  if (ratio < 1 || ratio > 100) {
    ElMessage.warning('抽取比例必须在 1~100 之间')
    return
  }
  ruleSaving.value = true
  try {
    const detail = await instituteApi.updateSamplingRule({
      rule_name: ruleForm.rule_name.trim() || undefined,
      sample_ratio: ratio,
      region_filter: ruleForm.region_filter || null,
      school_filter: ruleForm.school_filter.trim() || null,
      major_filter: ruleForm.major_filter.trim() || null,
    })
    rule.value = detail
    populateRuleForm(detail)
    ruleError.value = ''
    ElMessage.success('抽检规则已保存')
  } catch (err) {
    if (isForbiddenError(err)) ruleForbidden.value = true
  } finally {
    ruleSaving.value = false
  }
}

/* ---------- 生成批次 ---------- */
async function generateBatch(): Promise<void> {
  if (!graduationYear.value || !Number.isInteger(Number(graduationYear.value))) {
    ElMessage.warning('请选择/填写毕业届别 graduation_year')
    return
  }
  generating.value = true
  generateError.value = ''
  generateResult.value = null
  try {
    const result = await instituteApi.generateSamplingBatch({
      graduation_year: Number(graduationYear.value),
      rule_id: rule.value && rule.value.id > 0 ? rule.value.id : undefined,
    })
    generateResult.value = result
    ElMessage.success(`已生成批次 ${result.batch_code}：抽中 ${result.sampled_count} 篇 / 未抽中 ${result.not_sampled_count} 篇`)
    batchQuery.graduation_year = Number(graduationYear.value)
    batchPage.value = 1
    await fetchBatches()
  } catch (err) {
    if (isForbiddenError(err)) ruleForbidden.value = true
    generateError.value = err instanceof Error ? err.message : '批次生成失败，请稍后重试'
  } finally {
    generating.value = false
  }
}

/* ---------- 批次列表 ---------- */
async function fetchBatches(): Promise<void> {
  batchesLoading.value = true
  batchesError.value = ''
  try {
    const res = await instituteApi.listSamplingBatches({
      graduation_year: batchQuery.graduation_year,
      status: batchQuery.status || undefined,
      page: batchPage.value,
      page_size: batchPageSize.value,
    })
    batches.value = res.items ?? []
    batchesTotal.value = res.total ?? 0
  } catch (err) {
    if (isForbiddenError(err)) {
      ruleForbidden.value = true
      return
    }
    batchesError.value = err instanceof Error ? err.message : '批次列表加载失败'
    batches.value = []
    batchesTotal.value = 0
  } finally {
    batchesLoading.value = false
  }
}

function searchBatches(): void {
  batchPage.value = 1
  void fetchBatches()
}

function resetBatchQuery(): void {
  batchQuery.graduation_year = undefined
  batchQuery.status = ''
  batchPage.value = 1
  void fetchBatches()
}

function handleBatchPageChange(next: number): void {
  batchPage.value = next
  void fetchBatches()
}

function handleBatchPageSizeChange(size: number): void {
  batchPageSize.value = size
  batchPage.value = 1
  void fetchBatches()
}

/* ---------- 批次明细 ---------- */
async function fetchDrawerItems(): Promise<void> {
  if (!activeBatch.value) return
  drawerLoading.value = true
  drawerError.value = ''
  try {
    const res = await instituteApi.listBatchItems(activeBatch.value.id, {
      outcome: drawerOutcome.value || undefined,
      page: drawerPage.value,
      page_size: drawerPageSize.value,
    })
    drawerItems.value = res.items ?? []
    drawerTotal.value = res.total ?? 0
  } catch (err) {
    drawerError.value = err instanceof Error ? err.message : '批次明细加载失败'
    drawerItems.value = []
    drawerTotal.value = 0
  } finally {
    drawerLoading.value = false
  }
}

function openDrawer(batch: SamplingBatchItem): void {
  activeBatch.value = batch
  drawerOutcome.value = ''
  drawerPage.value = 1
  drawerItems.value = []
  drawerTotal.value = 0
  drawerVisible.value = true
  void fetchDrawerItems()
}

function handleDrawerOutcomeChange(): void {
  drawerPage.value = 1
  void fetchDrawerItems()
}

function handleDrawerPageChange(next: number): void {
  drawerPage.value = next
  void fetchDrawerItems()
}

/* ---------- 结批 ---------- */
async function closeBatch(batch: SamplingBatchItem): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确认对批次「${batch.batch_code}」执行正常结批？仅当本批原抽中论文全部处于「已通过」或「整改验收关闭」终态时允许结批。`,
      '正常结批',
      { type: 'warning', confirmButtonText: '确认结批', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  closingId.value = batch.id
  try {
    const res = await instituteApi.closeSamplingBatch(batch.id)
    ElMessage.success(`批次 ${batch.batch_code} 已结批（${formatDateTime(res.closed_at)}）`)
    await fetchBatches()
  } catch (err) {
    if (isForbiddenError(err)) ruleForbidden.value = true
  } finally {
    closingId.value = null
  }
}

/* ---------- 作废 ---------- */
function openVoidDialog(batch: SamplingBatchItem): void {
  voidTarget.value = batch
  voidReason.value = ''
  voidError.value = ''
  voidVisible.value = true
}

async function submitVoid(): Promise<void> {
  if (!voidTarget.value) return
  if (!voidReason.value.trim()) {
    voidError.value = '请填写作废原因'
    return
  }
  voidSubmitting.value = true
  voidError.value = ''
  try {
    const res = await instituteApi.voidSamplingBatch(voidTarget.value.id, voidReason.value.trim())
    ElMessage.success(`批次已作废，${res.reverted_count} 篇论文已原子回退为「已上报评估院」`)
    voidVisible.value = false
    await fetchBatches()
  } catch (err) {
    voidError.value = err instanceof Error ? err.message : '批次作废失败'
  } finally {
    voidSubmitting.value = false
  }
}

onMounted(() => {
  void fetchRule()
  void fetchBatches()
})
</script>

<template>
  <div class="sampling-view">
    <PageHeader title="抽取规则与名单" subtitle="按四川省 21 市州编码配置抽检规则，绑定毕业届别生成抽查/补抽批次，支持正常结批与未派发批次作废" />

    <InstituteState v-if="ruleForbidden" state="forbidden" />

    <template v-else>
      <div class="sc-panel-card rule-card">
        <div class="section-title">
          <h3>当前生效抽检规则</h3>
          <span v-if="rule" class="section-meta">最近更新：{{ formatDateTime(rule.updated_at) }}</span>
        </div>
        <InstituteState v-if="ruleLoading && !rule" state="loading" message="正在加载抽检规则…" />
        <InstituteState
          v-else-if="ruleError && !rule"
          state="error"
          title="抽检规则加载失败"
          :message="ruleError"
          @retry="fetchRule"
        />
        <el-form v-else label-width="120px" class="rule-form">
          <div class="form-grid">
            <el-form-item label="规则名称">
              <el-input v-model="ruleForm.rule_name" maxlength="128" placeholder="默认抽检规则" />
            </el-form-item>
            <el-form-item label="抽取比例 (%)" required>
              <el-input-number
                v-model="ruleForm.sample_ratio"
                :min="1"
                :max="100"
                :precision="2"
                controls-position="right"
                class="full-width"
              />
            </el-form-item>
            <el-form-item label="市州编码筛选">
              <el-select v-model="ruleForm.region_filter" clearable filterable placeholder="四川省 21 市州（可选）" class="full-width">
                <el-option
                  v-for="city in SICHUAN_CITIES"
                  :key="city.value"
                  :label="`${city.label}（${city.value}）`"
                  :value="city.value"
                />
              </el-select>
            </el-form-item>
            <el-form-item label="院校筛选">
              <el-input v-model="ruleForm.school_filter" maxlength="128" placeholder="高校代码 / ID（可选）" />
            </el-form-item>
            <el-form-item label="专业筛选">
              <el-input v-model="ruleForm.major_filter" maxlength="128" placeholder="学科 / 专业（可选）" />
            </el-form-item>
          </div>
          <div class="rule-actions">
            <span v-if="ruleForm.region_filter" class="field-hint">
              当前按 {{ CITY_LABEL_MAP[ruleForm.region_filter] ?? ruleForm.region_filter }} 筛选抽检
            </span>
            <el-button type="primary" :loading="ruleSaving" @click="saveRule">保存抽检规则</el-button>
          </div>
        </el-form>
      </div>

      <div class="sc-panel-card generate-card">
        <div class="section-title">
          <h3>生成抽查 / 补抽名单</h3>
          <span class="section-meta">同届逾期补报论文可再次生成补充抽检批次</span>
        </div>
        <div class="generate-row">
          <span class="generate-label">毕业届别 graduation_year</span>
          <el-input-number
            v-model="graduationYear"
            :min="2000"
            :max="2100"
            :step="1"
            :precision="0"
            controls-position="right"
          />
          <el-button type="primary" :loading="generating" @click="generateBatch">生成抽查名单</el-button>
          <span class="field-hint">
            抽取篇数 = min(候选数, max(1, ceil(候选数 × 比例%)))；系统在事务行锁内按随机数抽检，不会重复抽中
          </span>
        </div>
        <el-alert v-if="generateError" type="error" :closable="false" show-icon :title="generateError" class="inline-alert" />
        <div v-if="generateResult" class="generate-result">
          <el-tag type="success" effect="light" round>批次 {{ generateResult.batch_code }}</el-tag>
          <span>届别：{{ generateResult.graduation_year }} 届</span>
          <span>候选总数：{{ generateResult.total_candidates }}</span>
          <span>抽中：{{ generateResult.sampled_count }}</span>
          <span>未抽中：{{ generateResult.not_sampled_count }}</span>
        </div>
      </div>

      <div class="section-header">
        <h3>抽检批次</h3>
      </div>
      <div class="sc-filter-bar">
        <el-input-number
          v-model="batchQuery.graduation_year"
          :min="2000"
          :max="2100"
          :precision="0"
          controls-position="right"
          placeholder="届别"
          class="filter-year"
        />
        <el-select v-model="batchQuery.status" placeholder="全部状态" clearable class="filter-status" @change="searchBatches">
          <el-option label="进行中" value="active" />
          <el-option label="已结批" value="closed" />
          <el-option label="已作废" value="voided" />
        </el-select>
        <div class="sc-filter-actions">
          <el-button type="primary" @click="searchBatches">查询</el-button>
          <el-button @click="resetBatchQuery">重置</el-button>
        </div>
      </div>

      <InstituteState v-if="batchesLoading && !batches.length" state="loading" message="正在加载抽检批次…" />
      <InstituteState
        v-else-if="batchesError && !batches.length"
        state="error"
        title="抽检批次加载失败"
        :message="batchesError"
        @retry="fetchBatches"
      />
      <InstituteState v-else-if="!batchesLoading && !batches.length" state="empty" description="暂无抽检批次，请选择毕业届别后生成抽查名单" />

      <template v-else>
        <el-table v-loading="batchesLoading" :data="batches" class="sc-table sc-table--striped" border row-key="id">
          <el-table-column prop="batch_code" label="批次号" min-width="160" show-overflow-tooltip />
          <el-table-column prop="graduation_year" label="毕业届别" width="100" />
          <el-table-column label="状态" width="100">
            <template #default="{ row }">
              <el-tag :type="batchStatusType(row.status)" effect="light" round>{{ batchStatusLabel(row.status) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="抽取比例" width="100">
            <template #default="{ row }">{{ row.sample_ratio != null ? `${row.sample_ratio}%` : '—' }}</template>
          </el-table-column>
          <el-table-column label="候选数" width="90">
            <template #default="{ row }">{{ row.total_candidates ?? '—' }}</template>
          </el-table-column>
          <el-table-column label="抽中数" width="90">
            <template #default="{ row }">{{ row.sampled_count ?? '—' }}</template>
          </el-table-column>
          <el-table-column label="生成时间" min-width="150">
            <template #default="{ row }">{{ formatDateTime(row.created_at) }}</template>
          </el-table-column>
          <el-table-column label="结批/作废时间" min-width="160">
            <template #default="{ row }">{{ formatDateTime(row.closed_at || row.voided_at) }}</template>
          </el-table-column>
          <el-table-column label="操作" width="260" fixed="right">
            <template #default="{ row }">
              <div class="row-actions">
                <el-button link type="primary" @click="openDrawer(row)">查看明细</el-button>
                <el-button
                  v-if="row.status === 'active'"
                  link
                  type="success"
                  :loading="closingId === row.id"
                  @click="closeBatch(row)"
                >
                  正常结批
                </el-button>
                <el-button v-if="row.status === 'active'" link type="danger" @click="openVoidDialog(row)">
                  作废批次
                </el-button>
              </div>
            </template>
          </el-table-column>
        </el-table>

        <div class="sc-pagination-bar">
          <el-pagination
            :current-page="batchPage"
            :page-size="batchPageSize"
            :page-sizes="[10, 20, 50]"
            :total="batchesTotal"
            layout="total, sizes, prev, pager, next, jumper"
            @current-change="handleBatchPageChange"
            @size-change="handleBatchPageSizeChange"
          />
        </div>
      </template>
    </template>

    <el-drawer v-model="drawerVisible" size="62%" :title="`批次明细 · ${activeBatch?.batch_code ?? ''}`" destroy-on-close>
      <div v-if="activeBatch" class="drawer-head">
        <el-tag :type="batchStatusType(activeBatch.status)" effect="light" round>
          {{ batchStatusLabel(activeBatch.status) }}
        </el-tag>
        <span>{{ activeBatch.graduation_year }} 届</span>
        <span>候选 {{ activeBatch.total_candidates ?? 0 }} 篇</span>
        <span>抽中 {{ activeBatch.sampled_count ?? 0 }} 篇</span>
        <el-select v-model="drawerOutcome" clearable placeholder="全部结果" class="drawer-filter" @change="handleDrawerOutcomeChange">
          <el-option label="已抽中" value="sampled" />
          <el-option label="未抽中" value="not_sampled" />
        </el-select>
      </div>
      <InstituteState v-if="drawerLoading && !drawerItems.length" state="loading" message="正在加载批次明细…" />
      <InstituteState
        v-else-if="drawerError && !drawerItems.length"
        state="error"
        title="批次明细加载失败"
        :message="drawerError"
        @retry="fetchDrawerItems"
      />
      <InstituteState v-else-if="!drawerLoading && !drawerItems.length" state="empty" description="当前筛选条件下暂无批文明细" />
      <template v-else>
        <el-table v-loading="drawerLoading" :data="drawerItems" class="sc-table sc-table--striped" border row-key="thesis_id">
          <el-table-column label="论文编号" min-width="130">
            <template #default="{ row }">{{ row.thesis_code || `#${row.thesis_id}` }}</template>
          </el-table-column>
          <el-table-column label="论文题目" min-width="200" show-overflow-tooltip>
            <template #default="{ row }">{{ thesisTitle(row) }}</template>
          </el-table-column>
          <el-table-column prop="student_name" label="学生" width="100">
            <template #default="{ row }">{{ row.student_name || '—' }}</template>
          </el-table-column>
          <el-table-column prop="school_name" label="高校" min-width="150" show-overflow-tooltip>
            <template #default="{ row }">{{ row.school_name || '—' }}</template>
          </el-table-column>
          <el-table-column label="抽检结果" width="100">
            <template #default="{ row }">
              <el-tag :type="row.outcome === 'sampled' ? 'primary' : 'info'" effect="light" round>
                {{ outcomeLabel(row.outcome) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="论文状态" width="150">
            <template #default="{ row }">
              <StatusTag v-if="row.status" :status="row.status" />
              <span v-else>—</span>
            </template>
          </el-table-column>
        </el-table>
        <div class="sc-pagination-bar">
          <el-pagination
            :current-page="drawerPage"
            :page-size="drawerPageSize"
            :total="drawerTotal"
            layout="total, prev, pager, next"
            @current-change="handleDrawerPageChange"
          />
        </div>
      </template>
    </el-drawer>

    <el-dialog v-model="voidVisible" title="作废未派发批次" width="520px" :close-on-click-modal="false">
      <el-alert
        type="warning"
        :closable="false"
        show-icon
        class="dialog-alert"
        title="仅本批抽中论文均处于「已抽中待派发」且从未派发过任何专家任务时允许作废；作废后论文原子回退为「已上报评估院」，旧明细保留"
      />
      <p v-if="voidTarget" class="void-target">
        目标批次：<strong>{{ voidTarget.batch_code }}</strong>（{{ voidTarget.graduation_year }} 届，抽中 {{ voidTarget.sampled_count ?? 0 }} 篇）
      </p>
      <el-alert v-if="voidError" type="error" :closable="false" show-icon :title="voidError" class="dialog-alert" />
      <el-form label-width="90px">
        <el-form-item label="作废原因" required>
          <el-input v-model="voidReason" type="textarea" :rows="3" maxlength="500" show-word-limit placeholder="请填写作废原因" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="voidVisible = false">取消</el-button>
        <el-button type="danger" :loading="voidSubmitting" @click="submitVoid">确认作废</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.rule-card,
.generate-card {
  margin-bottom: var(--sc-space-lg);
}

.section-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sc-space-md);
  margin-bottom: var(--sc-space-md);
}

.section-title h3,
.section-header h3 {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: var(--sc-text-primary);
}

.section-meta {
  font-size: 12px;
  color: var(--sc-text-secondary);
}

.section-header {
  margin-bottom: var(--sc-space-sm);
}

.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  column-gap: var(--sc-space-lg);
}

.rule-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: var(--sc-space-md);
}

.generate-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sc-space-sm);
}

.generate-label {
  font-size: 14px;
  color: var(--sc-text-regular);
}

.generate-result {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sc-space-md);
  margin-top: var(--sc-space-md);
  padding: var(--sc-space-sm) var(--sc-space-md);
  background-color: var(--sc-success-soft);
  border: 1px solid var(--sc-border);
  border-radius: var(--sc-radius-md);
  font-size: 14px;
  color: var(--sc-text-regular);
}

.inline-alert,
.dialog-alert {
  margin-top: var(--sc-space-sm);
  margin-bottom: var(--sc-space-sm);
}

.filter-year {
  width: 150px;
}

.filter-status {
  width: 160px;
}

.full-width {
  width: 100%;
}

.field-hint {
  font-size: 12px;
  color: var(--sc-text-secondary);
}

.row-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
}

.drawer-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sc-space-md);
  margin-bottom: var(--sc-space-md);
  font-size: 14px;
  color: var(--sc-text-regular);
}

.drawer-filter {
  width: 150px;
  margin-left: auto;
}

.void-target {
  margin: 0 0 var(--sc-space-md);
  font-size: 14px;
  color: var(--sc-text-regular);
}
</style>
