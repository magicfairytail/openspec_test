# Spec Delta

## Purpose

定义四川省评估院管理员配置本科论文抽检规则、按规则对已上报论文生成抽查批次名单，以及审批高校教务处复审申请并驱动复审轮次流转的业务规范。

## ADDED Requirements

### Requirement: 抽检规则配置与修改
系统 SHALL 仅允许 `institute_admin` 查看并修改当前生效抽检规则；规则中 `sample_ratio`（抽取比例，范围 `1~100`）为必填项，`region_filter`（抽取地区）、`school_filter`（抽取院校）与 `major_filter`（抽取专业）均为可选项，留空表示不限条件。

#### Scenario: 评估院管理员仅填写抽取比例修改抽检规则成功
- **GIVEN** 当前登录用户为 `institute_admin`
- **WHEN** 管理员在“更改规则”中仅提交 `sample_ratio = 5`，地区/院校/专业均留空
- **THEN** 系统更新当前生效抽检规则并持久化，返回最新规则详情供页面展示

#### Scenario: 缺失抽取比例或比例超出 1-100 范围被拒绝
- **GIVEN** `institute_admin` 提交 `sample_ratio = 0`、`120` 或未传 `sample_ratio`
- **WHEN** 服务端校验抽检规则请求体
- **THEN** 系统 MUST 返回 HTTP `422`（`code = 42200`）且原生效规则保持不变

### Requirement: 按规则生成论文抽查名单与批次留痕
系统 SHALL 允许 `institute_admin` 基于当前生效规则对全省范围内处于 `SUBMITTED` 状态（已通过教务处校审上报）的论文执行随机抽检：按 `ceil(候选总数 * sample_ratio / 100)` 抽取至少 1 篇（当候选数 > 0），写入 `sampling_batches` 批次快照并将抽中论文状态流转至 `SAMPLED`。

#### Scenario: 按当前规则从已上报论文中生成抽查批次成功
- **GIVEN** 数据库中存在 20 篇符合地区/院校/专业筛选条件且状态为 `SUBMITTED` 的论文，且当前生效抽取比例为 `10%`
- **WHEN** `institute_admin` 触发“生成抽查名单”
- **THEN** 系统新建 1 条 `sampling_batches` 记录（`total_candidates = 20, sampled_count = 2`），随机选中 2 篇论文绑定 `sampling_batch_id` 并通过状态机将其状态更新为 `SAMPLED`，处于 `DRAFT`/`PENDING_SCHOOL` 状态的论文绝对不会被抽中

#### Scenario: 无符合条件候选论文时返回明确提示且不生成空批次
- **GIVEN** 当前筛选条件下不存在状态为 `SUBMITTED` 的候选论文
- **WHEN** `institute_admin` 触发“生成抽查名单”
- **THEN** 系统返回 HTTP `400`（`code = 40000`，“当前规则下无符合条件的已上报待抽检论文”），不产生脏批次记录

### Requirement: 高校复审申请审批与复审状态流转
系统 SHALL 仅允许 `institute_admin` 查看全省高校教务处提交的复审申请（`recheck_requests`）并执行批准或驳回；批准复审时 MUST 将论文状态从 `RECHECK_APPLIED` 流转回 `SAMPLED`、置 `review_type = "recheck"`、重置 `feedback_pushed = false` 并递增 `feedback_version`，使专家组组长可重新推送与再次反馈。

#### Scenario: 评估院批准复审申请并重新进入待派发池
- **GIVEN** 某篇论文状态为 `RECHECK_APPLIED`，存在一条 `status = "pending"` 的复审申请
- **WHEN** `institute_admin` 填写审批意见并执行批准复审
- **THEN** 复审申请变为 `approved`，论文状态变为 `SAMPLED`、`review_type` 变为 `recheck`、`feedback_pushed` 重置为 `false`、`feedback_version` 加 1

#### Scenario: 评估院驳回复审申请恢复未通过状态
- **GIVEN** 某篇论文状态为 `RECHECK_APPLIED`，存在一条 `status = "pending"` 的复审申请
- **WHEN** `institute_admin` 填写驳回理由并执行驳回
- **THEN** 复审申请变为 `rejected`，论文状态通过状态机恢复为 `FAILED`，原反馈状态保持不变

#### Scenario: 对已审批复审单重复审批被幂等拒绝
- **GIVEN** 目标复审申请状态已为 `approved` 或 `rejected`
- **WHEN** `institute_admin` 再次尝试审批该复审单
- **THEN** 系统 MUST 返回 HTTP `409`（`code = 40901`）拒绝重复操作
