<script setup lang="ts">
import { computed } from 'vue'
import { ThesisStatus } from '@/types/enums'

/**
 * 统一 14 态论文生命周期状态徽章组件。
 * 四条业务线统一使用本组件展示状态，避免各轨道颜色语义不一致。
 */
const props = defineProps<{
  status: ThesisStatus | string
}>()

type TagType = 'primary' | 'success' | 'warning' | 'danger' | 'info'

const STATUS_META: Record<string, { label: string; type: TagType }> = {
  [ThesisStatus.DRAFT]: { label: '草稿', type: 'info' },
  [ThesisStatus.PENDING_SCHOOL]: { label: '待教务处审核', type: 'warning' },
  [ThesisStatus.RETURNED]: { label: '退回修改', type: 'danger' },
  [ThesisStatus.SUBMITTED]: { label: '已上报评估院', type: 'primary' },
  [ThesisStatus.NOT_SAMPLED]: { label: '未抽中', type: 'info' },
  [ThesisStatus.SAMPLED]: { label: '已抽中待派发', type: 'primary' },
  [ThesisStatus.REVIEWING]: { label: '评审中', type: 'primary' },
  [ThesisStatus.REVIEWED_PENDING]: { label: '待组长反馈', type: 'warning' },
  [ThesisStatus.PASSED]: { label: '已通过', type: 'success' },
  [ThesisStatus.FAILED]: { label: '未通过', type: 'danger' },
  [ThesisStatus.RECHECK_APPLIED]: { label: '复审申请中', type: 'warning' },
  [ThesisStatus.RECTIFYING]: { label: '整改中', type: 'warning' },
  [ThesisStatus.RECTIFIED]: { label: '整改已完成', type: 'success' },
  [ThesisStatus.RECTIFIED_CLOSED]: { label: '整改验收关闭', type: 'success' },
}

const meta = computed(() => STATUS_META[props.status] ?? { label: props.status, type: 'info' as TagType })
</script>

<template>
  <el-tag :type="meta.type" effect="light" round>{{ meta.label }}</el-tag>
</template>
