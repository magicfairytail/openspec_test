# Spec Delta

## Purpose

定义四川省评估院管理员按标准市州编码配置抽检规则、生成含抽中与未抽中明细的抽查批次、作废未派发批次以及审批高校复审申请的业务规范。

## ADDED Requirements

### Requirement: 抽检规则配置（含四川省市州编码精确过滤）
系统 SHALL 仅允许 `institute_admin` 查看并修改当前生效抽检规则：`sample_ratio`（`1~100`）必填，`region_filter`（四川省 21 市州标准行政编码 `city_code`）、`school_filter`（高校代码/ID）与 `major_filter`（学科/专业）为可选项。

#### Scenario: 评估院管理员按市州编码与抽取比例更新规则成功
- **GIVEN** 当前登录用户为 `institute_admin`
- **WHEN** 管理员提交 `sample_ratio = 10`、`region_filter = "510100"`（成都市），院校与专业留空
- **THEN** 系统持久化当前生效规则并返回最新详情；若 `sample_ratio` 缺失或超出 `1~100` 则返回 HTTP `422`

### Requirement: 绑定届别并发锁抽检、正常结批与无历史派发批次作废
系统 SHALL 要求生成抽查批次必填 `graduation_year`，在事务内按 `id ASC` 对 `SUBMITTED` 候选行加 `FOR UPDATE` 锁后按 `sampled_count = min(N, max(1, ceil(N * sample_ratio / 100)))` 抽取，写入 `sampling_batch_items` 并通知组长；仅当本批 `outcome=sampled` 论文全部处于 `SAMPLED` 且在 `review_assignments` 中无任何历史派发记录时允许作废；全部原抽中论文均达终态时允许结批。

#### Scenario: 绑定届别按 ceil 向上取整并发安全生成抽查批次并通知组长
- **GIVEN** `2026` 届在当前筛选条件下有 `7` 篇 `SUBMITTED` 候选论文，生效抽取比例为 `20%`
- **WHEN** `institute_admin` 指定 `graduation_year = 2026` 触发“生成抽查名单”（或两请求并发触发）
- **THEN** 事务先锁候选行再按 `ceil(7 * 20 / 100) = 2` 生成 1 个有效批次（2 篇 `SAMPLED`、5 篇 `NOT_SAMPLED`、7 条明细并通知组长），并发第二请求绝不将同一论文抽入两个有效批次

#### Scenario: 仅未曾派发过专家的批次允许作废，曾派发后因复审回到 SAMPLED 仍阻止作废
- **GIVEN** 批次 B 关联的抽中论文均从未在 `review_assignments` 生成过任务，而批次 E 中有论文虽因复审获批当前回到 `SAMPLED` 但已有初审派发记录
- **WHEN** `institute_admin` 分别对批次 B 与批次 E 执行“作废批次”
- **THEN** 批次 B 变为 `voided`（保留旧 `sampling_batch_items` 历史明细）、关联论文原子回退 `SUBMITTED` 可重新参抽；批次 E MUST 被拒绝并返回 HTTP `409`（`code = 40901`）

#### Scenario: 批次内原抽中名单全部达终态时允许正常结批，否则拦截
- **GIVEN** 批次 C 的全部 `outcome = sampled` 原名单论文均已进入 `PASSED` 或 `RECTIFIED_CLOSED`，而批次 D 尚有原抽中论文处于 `REVIEWING` 或 `RECTIFYING`
- **WHEN** `institute_admin` 分别对批次 C 与批次 D 执行“正常结批”
- **THEN** 批次 C 状态更新为 `closed` 并记录 `closed_by` 与 `closed_at`；批次 D 被拒绝并返回 HTTP `409`（`code = 40901`，“批次内尚有未达终态的抽中论文，暂不可结批”）

### Requirement: 高校复审申请审批与统一轮次映射流转
系统 SHALL 仅允许 `institute_admin` 审批 `pending` 状态的复审申请（1 次额度在教务处提交时已扣减，驳回不退还）；批准时 MUST 保持已发布轮次 `feedback_version` 不变（供复审统一使用 `round_no = feedback_version + 1`）、置 `review_type = "recheck"`、`feedback_pushed = false` 并流转回 `SAMPLED`，驳回恢复 `FAILED` 并通知教务处。

#### Scenario: 评估院批准复审申请保持已发布轮次不变并通知组长与教务处
- **GIVEN** 某篇论文初审已发布（`feedback_version = 1`），复审单为 `pending` 且状态为 `RECHECK_APPLIED`
- **WHEN** `institute_admin` 批准该复审单
- **THEN** 复审单变为 `approved`，论文保持 `feedback_version = 1`（下游复审轮次精准对应 `round_no = 2`）、`review_type = "recheck"`、`feedback_pushed = false`、状态变为 `SAMPLED`，并通知教务处与专家组组长

#### Scenario: 驳回复审不退还申请次数且重复审批被拒绝
- **GIVEN** 复审单处于 `pending` 或已处于 `approved`/`rejected`
- **WHEN** `institute_admin` 驳回 `pending` 复审单，或对已审批复审单再次提交审批
- **THEN** 驳回将论文恢复为 `FAILED`、保持 `recheck_count = 1`（教务处不得无限重申）并通知教务处转入整改；重复审批 MUST 返回 HTTP `409`（`code = 40901`）
