# Spec Delta

## Purpose

定义专家组组长查看待派发抽检论文、通过自动或手动方式推送给多名普通评审专家（含同校回避）、查看多专家评议明细以及撰写组长总结定向反馈高校（含推送后禁用与复审重激活）的规范。

## ADDED Requirements

### Requirement: 专家组组长自动与手动推送抽检论文
系统 SHALL 仅允许 `expert_leader` 查看处于 `SAMPLED` 状态的待派发论文（支持按论文标题和专业筛选）并执行推送；推送支持 `auto`（按专业领域匹配并排除同校专家自动分配）与 `manual`（手动选择目标专家列表，仍强制校验同校回避且同轮次不重复指派），推送成功后创建 `review_assignments` 并将论文状态推进至 `REVIEWING`。

#### Scenario: 专家组组长手动推送论文给多名非同校专家成功
- **GIVEN** 存在 1 篇处于 `SAMPLED` 状态、归属 `school_id = 1` 的论文，以及 2 位 `school_id != 1` 的已启用普通专家
- **WHEN** `expert_leader` 选择 `dispatch_mode = "manual"` 并选中这 2 位专家确认推送
- **THEN** 系统创建 2 条 `round_no = feedback_version + 1` 的 `review_assignments` 记录，并将论文状态经状态机推进至 `REVIEWING`

#### Scenario: 手动推送误选论文所属同校专家被回避规则拒绝
- **GIVEN** 目标论文归属 `school_id = 1`，所选专家的 `expert_profiles.school_id = 1`
- **WHEN** `expert_leader` 提交手动推送请求
- **THEN** 系统 MUST 返回 HTTP `400`（`code = 40000`，“存在同校回避冲突，禁止向论文所属高校专家派发”）且不创建指派记录

#### Scenario: 普通专家越权访问推送接口被拒绝
- **GIVEN** 当前登录用户为普通评审专家（`role = expert`）
- **WHEN** 其尝试调用待派发论文列表或推送接口
- **THEN** 系统 MUST 返回 HTTP `403`（`code = 40300`）

### Requirement: 组长多专家评议结果聚合查看与定向反馈高校
系统 SHALL 允许 `expert_leader` 按评审状态、评审类型（初审/复审）与论文名称筛选所有已进入评审的论文，查看汇总平均分、评分等级及每位普通专家的姓名、所属机构、脱敏账号、评审分数、等级与评审意见；当论文处于 `REVIEWED_PENDING` 且 `feedback_pushed = false` 时，组长填写总结并点击“反馈高校”将结果定向推送至对应高校，推送后置 `feedback_pushed = true` 禁用重复推送，直至复审重置状态后方可再次推送。

#### Scenario: 组长填写总结反馈高校并锁定反馈按钮
- **GIVEN** 1 篇论文已由全部指派专家提交评议（状态为 `REVIEWED_PENDING`，平均分 `82.5`，`feedback_pushed = false`）
- **WHEN** `expert_leader` 查看多专家明细后填写总结并提交“反馈高校”
- **THEN** 系统写入 `school_feedbacks` 快照记录，将论文状态推进至 `PASSED`（或不合格/触发一票否决时推进至 `FAILED`），置 `feedback_pushed = true`

#### Scenario: 已反馈论文重复点击反馈高校被幂等拒绝
- **GIVEN** 目标论文 `feedback_pushed = true`（已反馈高校且尚未进入复审新轮次）
- **WHEN** `expert_leader` 再次尝试调用反馈高校接口
- **THEN** 系统 MUST 返回 HTTP `409`（`code = 40901`，“该轮评议结果已反馈高校，状态变更后方可再次推送”）

#### Scenario: 评估院批准复审并完成新一轮评议后允许再次反馈高校
- **GIVEN** 原已反馈为 `FAILED` 的论文经评估院批准复审（`feedback_pushed` 重置为 `false`，`feedback_version` 递增）并由复审专家重新评议进入 `REVIEWED_PENDING`
- **WHEN** `expert_leader` 再次填写复审总结提交反馈高校
- **THEN** 系统允许再次反馈并生成新轮次 `school_feedbacks` 记录，高校端可看到最新复审反馈结果
