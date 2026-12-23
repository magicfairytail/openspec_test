<script setup lang="ts">
import type { PublishedFeedbackItem } from '@/api/college'
import StatusTag from '@/components/StatusTag.vue'
import { formatDateTime, formatScore } from '../collegeUi'

withDefaults(
  defineProps<{
    feedback: PublishedFeedbackItem
    tone?: 'latest' | 'history'
  }>(),
  {
    tone: 'latest',
  },
)
</script>

<template>
  <article class="feedback-card" :class="{ 'is-history': tone === 'history' }">
    <header class="feedback-head">
      <div class="feedback-head-left">
        <span class="round-chip">第 {{ feedback.round_no }} 轮</span>
        <span v-if="tone === 'history'" class="snapshot-badge history">历史快照 · 只读</span>
        <span v-else class="snapshot-badge latest">最新已发布</span>
        <span class="pushed-at">发布于 {{ formatDateTime(feedback.pushed_at) }}</span>
      </div>
      <div class="feedback-summary-row">
        <StatusTag :status="feedback.status_snapshot" />
        <el-tag v-if="feedback.is_passed === true" type="success" effect="light">通过</el-tag>
        <el-tag v-else-if="feedback.is_passed === false" type="danger" effect="light">未通过</el-tag>
        <span class="summary-metric">
          平均分 <strong>{{ formatScore(feedback.avg_score) }}</strong>
        </span>
        <span class="summary-metric">
          等级 <strong>{{ feedback.grade_label || feedback.grade || '—' }}</strong>
          <template v-if="feedback.grade && feedback.grade_label">（{{ feedback.grade }}）</template>
        </span>
      </div>
    </header>

    <section class="summary-block">
      <div class="block-label">组长反馈总结</div>
      <p class="summary-text">{{ feedback.summary_comment || '暂无组长总结' }}</p>
    </section>

    <section class="opinions-section">
      <div class="opinions-heading">
        <span>匿名专家评语明细</span>
        <span class="opinion-count">{{ feedback.expert_opinions.length }} 位专家</span>
      </div>

      <div v-if="!feedback.expert_opinions.length" class="no-opinions">暂无专家明细</div>
      <div v-else class="opinion-list">
        <article
          v-for="(opinion, index) in feedback.expert_opinions"
          :key="`${feedback.round_no}-${opinion.expert_alias}-${index}`"
          class="opinion-card"
        >
          <header class="opinion-head">
            <span class="expert-alias">{{ opinion.expert_alias || `匿名专家 ${index + 1}` }}</span>
            <span class="opinion-metric">总分 {{ formatScore(opinion.total_score) }}</span>
            <span class="opinion-metric">
              等级 {{ opinion.grade_label || opinion.grade || '—' }}
              <template v-if="opinion.grade && opinion.grade_label">（{{ opinion.grade }}）</template>
            </span>
            <el-tag v-if="opinion.is_passed === true" type="success" size="small" effect="plain">
              通过
            </el-tag>
            <el-tag v-else-if="opinion.is_passed === false" type="danger" size="small" effect="plain">
              未通过
            </el-tag>
            <el-tag v-if="opinion.veto_triggered" type="danger" size="small" effect="dark">
              一票否决
            </el-tag>
          </header>
          <p v-if="opinion.veto_triggered && opinion.veto_reason" class="veto-reason">
            否决原因：{{ opinion.veto_reason }}
          </p>
          <p class="opinion-comment">{{ opinion.comment || '（无评语）' }}</p>
        </article>
      </div>
    </section>
  </article>
</template>

<style scoped>
.feedback-card {
  padding: var(--sc-space-md);
  border: 1px solid var(--sc-primary-border);
  border-radius: var(--sc-radius-lg);
  background-color: var(--sc-bg-card);
}

.feedback-card.is-history {
  border-color: var(--sc-border);
  background-color: var(--sc-bg-stripe);
}

.feedback-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--sc-space-sm);
  padding-bottom: var(--sc-space-sm);
  border-bottom: 1px solid var(--sc-border);
}

.feedback-head-left {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sc-space-xs);
}

.round-chip {
  padding: 3px 10px;
  border-radius: 999px;
  background-color: var(--sc-primary);
  color: var(--sc-text-inverse);
  font-size: 12px;
  font-weight: 600;
}

.is-history .round-chip {
  background-color: var(--sc-neutral);
}

.snapshot-badge {
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 12px;
}

.snapshot-badge.latest {
  background-color: var(--sc-success-soft);
  color: var(--sc-success);
}

.snapshot-badge.history {
  background-color: var(--sc-neutral-soft);
  color: var(--sc-neutral);
}

.pushed-at {
  font-size: 12px;
  color: var(--sc-text-secondary);
}

.feedback-summary-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sc-space-xs);
}

.summary-metric {
  font-size: 13px;
  color: var(--sc-text-regular);
}

.summary-metric strong {
  color: var(--sc-text-primary);
  font-weight: 600;
}

.summary-block {
  margin-top: var(--sc-space-sm);
  padding: var(--sc-space-sm);
  border-radius: var(--sc-radius-md);
  background-color: var(--sc-primary-soft);
}

.is-history .summary-block {
  background-color: var(--sc-neutral-soft);
}

.block-label {
  margin-bottom: 4px;
  font-size: 12px;
  font-weight: 600;
  color: var(--sc-primary-active);
}

.is-history .block-label {
  color: var(--sc-text-regular);
}

.summary-text {
  margin: 0;
  font-size: 14px;
  line-height: 1.8;
  color: var(--sc-text-primary);
  white-space: pre-wrap;
  word-break: break-word;
}

.opinions-section {
  margin-top: var(--sc-space-md);
}

.opinions-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: var(--sc-space-xs);
  font-size: 13px;
  font-weight: 600;
  color: var(--sc-text-primary);
}

.opinion-count {
  font-size: 12px;
  font-weight: 400;
  color: var(--sc-text-secondary);
}

.no-opinions {
  padding: var(--sc-space-sm);
  border: 1px dashed var(--sc-border);
  border-radius: var(--sc-radius-md);
  font-size: 13px;
  color: var(--sc-text-secondary);
  text-align: center;
}

.opinion-list {
  display: flex;
  flex-direction: column;
  gap: var(--sc-space-sm);
}

.opinion-card {
  padding: var(--sc-space-sm);
  border: 1px solid var(--sc-border);
  border-radius: var(--sc-radius-md);
  background-color: var(--sc-bg-card);
}

.opinion-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sc-space-xs);
}

.expert-alias {
  font-size: 13px;
  font-weight: 600;
  color: var(--sc-primary-active);
}

.opinion-metric {
  font-size: 12px;
  color: var(--sc-text-regular);
}

.veto-reason {
  margin: 6px 0 0;
  padding: 6px 8px;
  border-left: 3px solid var(--sc-danger);
  background-color: var(--sc-danger-soft);
  font-size: 12px;
  line-height: 1.6;
  color: var(--sc-danger);
}

.opinion-comment {
  margin: var(--sc-space-xs) 0 0;
  font-size: 13px;
  line-height: 1.8;
  color: var(--sc-text-regular);
  white-space: pre-wrap;
  word-break: break-word;
}
</style>
