<script setup lang="ts">
import { useId } from 'vue'
import { DISCIPLINE_CATEGORIES } from '@/api/college'
import type { ThesisFormModel } from '../collegeUi'

const props = defineProps<{
  form: ThesisFormModel
  disabled?: boolean
}>()

const form = props.form
const hintsId = useId()
</script>

<template>
  <div class="thesis-metadata-fields">
    <div class="form-grid">
      <el-form-item label="毕业届别" required data-field="graduation_year">
        <el-input-number
          v-model="form.graduationYear"
          class="full-width-number"
          :disabled="disabled"
          :min="1900"
          :max="2100"
          :step="1"
          :precision="0"
          controls-position="right"
          placeholder="如 2026"
        />
      </el-form-item>

      <el-form-item label="论文类型" required data-field="thesis_type">
        <el-input
          v-model="form.thesisType"
          :disabled="disabled"
          maxlength="32"
          placeholder="如：毕业论文"
        />
      </el-form-item>

      <el-form-item label="学科门类" required data-field="discipline_category">
        <el-select
          v-model="form.disciplineCategory"
          class="full-width-select"
          :disabled="disabled"
          clearable
          filterable
          placeholder="请选择学科门类"
        >
          <el-option
            v-for="category in DISCIPLINE_CATEGORIES"
            :key="category"
            :label="category"
            :value="category"
          />
        </el-select>
      </el-form-item>

      <el-form-item label="院系" required data-field="department">
        <el-input
          v-model="form.department"
          :disabled="disabled"
          maxlength="128"
          placeholder="请输入院系名称"
        />
      </el-form-item>

      <el-form-item label="专业" required data-field="major">
        <el-input
          v-model="form.major"
          :disabled="disabled"
          maxlength="128"
          placeholder="请输入专业名称"
        />
      </el-form-item>

      <el-form-item label="班级" required data-field="class_name">
        <el-input
          v-model="form.className"
          :disabled="disabled"
          maxlength="64"
          placeholder="请输入班级"
        />
      </el-form-item>

      <el-form-item label="学生姓名" required data-field="student_name">
        <el-input
          v-model="form.studentName"
          :disabled="disabled"
          maxlength="64"
          placeholder="请输入学生姓名"
        />
      </el-form-item>

      <el-form-item label="学号" required data-field="student_no">
        <el-input
          v-model="form.studentNo"
          :disabled="disabled"
          maxlength="64"
          placeholder="请输入学号"
        />
      </el-form-item>

      <el-form-item label="指导教师" required data-field="supervisor">
        <el-input
          v-model="form.supervisor"
          :disabled="disabled"
          maxlength="64"
          placeholder="请输入指导教师姓名"
        />
      </el-form-item>

      <el-form-item label="查重率（%）" required data-field="plagiarism_rate">
        <div class="rate-field">
          <el-input-number
            v-model="form.plagiarismRate"
            class="full-width-number"
            :disabled="disabled"
            :min="0"
            :max="100"
            :step="0.1"
            :precision="2"
            controls-position="right"
            placeholder="0.00 ~ 100.00"
          />
          <span class="rate-unit">%</span>
        </div>
      </el-form-item>

      <el-form-item
        label="论文题目"
        required
        data-field="title"
        class="form-item-full"
      >
        <el-input
          v-model="form.title"
          :disabled="disabled"
          maxlength="255"
          placeholder="请输入论文题目"
        />
      </el-form-item>

      <el-form-item
        label="论文简介"
        required
        data-field="abstract"
        class="form-item-full"
      >
        <el-input
          v-model="form.abstract"
          type="textarea"
          :rows="4"
          :disabled="disabled"
          resize="vertical"
          placeholder="请输入论文摘要或简介"
        />
      </el-form-item>

      <el-form-item
        label="盲审匿名合规确认"
        required
        data-field="blind_confirmed"
        class="form-item-full"
      >
        <div class="blind-card" :class="{ 'is-disabled': disabled }">
          <el-checkbox
            v-model="form.blindConfirmed"
            :disabled="disabled"
            :aria-describedby="hintsId"
            class="blind-checkbox"
          >
            我已确认盲审主文档 PDF 已去除作者、学校、致谢等身份信息，并同意以匿名版本提交校审
          </el-checkbox>
          <ul :id="hintsId" class="blind-hints">
            <li>盲审主文档与查重报告均须为 PDF；重新上传盲审主文档后，原匿名确认会自动失效，需重新勾选。</li>
            <li>补充附件支持 PDF、DOC、DOCX、ZIP；系统会自动剥离文档属性并拦截含身份信息的压缩包文件名。</li>
          </ul>
        </div>
      </el-form-item>
    </div>
  </div>
</template>

<style scoped>
.thesis-metadata-fields {
  width: 100%;
}

.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  column-gap: var(--sc-space-lg);
  row-gap: 2px;
}

.form-item-full {
  grid-column: 1 / -1;
}

.full-width-number,
.full-width-select {
  width: 100%;
}

.rate-field {
  position: relative;
  width: 100%;
}

.rate-field :deep(.el-input__wrapper) {
  padding-right: 28px;
}

.rate-unit {
  position: absolute;
  right: 34px;
  top: 50%;
  transform: translateY(-50%);
  font-size: 13px;
  color: var(--sc-text-secondary);
  pointer-events: none;
}

.blind-card {
  width: 100%;
  padding: var(--sc-space-sm) var(--sc-space-md);
  border: 1px solid var(--sc-primary-border);
  border-radius: var(--sc-radius-lg);
  background-color: var(--sc-primary-soft);
}

.blind-card.is-disabled {
  background-color: var(--sc-bg-subtle);
  border-color: var(--sc-border);
}

.blind-checkbox {
  height: auto;
  align-items: flex-start;
  white-space: normal;
}

.blind-checkbox :deep(.el-checkbox__input) {
  margin-top: 2px;
}

.blind-checkbox :deep(.el-checkbox__label) {
  white-space: normal;
  line-height: 1.6;
  color: var(--sc-text-primary);
  font-weight: 500;
}

.blind-hints {
  margin: var(--sc-space-xs) 0 0 24px;
  padding: 0;
  list-style: disc;
  font-size: 12px;
  line-height: 1.7;
  color: var(--sc-text-regular);
}

@media (max-width: 720px) {
  .form-grid {
    grid-template-columns: 1fr;
  }
}
</style>
